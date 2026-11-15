package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * CleanupScheduler#purgeExpired 블랙박스 테스트 (bbtg generate-scheduled-tests).
 * batch-map: trigger=scheduled.hardcoded(cron "0 0 3 * * *") → paths=[inject] (property_path=unsupported: 트리거 하드코딩),
 * isolation=db_per_test(TestSchema), coexisting 외부화 작업 → noInterference.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class CleanupSchedulerPurgeExpiredScheduledBlackBoxTest {
    private static final String TARGET = "com.example.settle.schedule.CleanupScheduler#purgeExpired";

    @Test
    void happyPath_purgeExpired_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/cleanup-scheduler-purge-expired-setup.sql", J8.mapOf("TID", tid));        // EXPIRED 2 + PENDING 1
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM ORDERS"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'EXPIRED'"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE order_id = ? AND status = 'PENDING'", tid + "-3"));
        }
    }

    @Test
    void noTarget_purgeExpired() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/cleanup-scheduler-purge-expired-setup-no-target.sql", J8.mapOf("TID", tid));   // 대상(EXPIRED) 0행
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(2, s.db().count("SELECT COUNT(*) FROM ORDERS"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'DONE'"));
        }
    }

    @Test
    void noInterference_purgeExpired() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/cleanup-scheduler-purge-expired-setup.sql", J8.mapOf("TID", tid));        // PENDING 1건 = settleDaily 가 돌면 정산될 행
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'EXPIRED'"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));           // SettleScheduler#settleDaily 미실행
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));                                // RateRefresher#refresh · health.ping 미실행
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT"));                                    // ReportMailer#sendAsync · settle.nightly 미실행
        }
    }
}
