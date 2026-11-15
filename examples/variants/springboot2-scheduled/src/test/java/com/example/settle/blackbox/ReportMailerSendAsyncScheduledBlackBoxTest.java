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
 * ReportMailer#sendAsync 블랙박스 테스트 (bbtg generate-scheduled-tests).
 * batch-map: trigger=scheduled.externalized(app.report.cron), start_method.async=true(@Async, applicationTaskExecutor = Spring 풀)
 * → asyncPath: invoke().async() + awaitDb 필수. noTarget 은 만들지 않는다 — 대상이 읽는 테이블이 없다(REPORT insert 전용, plan-tests 계획에 없음).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ReportMailerSendAsyncScheduledBlackBoxTest {
    private static final String TARGET = "com.example.settle.schedule.ReportMailer#sendAsync";

    @Test
    void happyPath_sendAsync_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT"));                                      // 호출기가 Spring 풀을 드레인한 뒤 종료
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'mail' AND body = 'daily'"));
        }
    }

    @Test
    void happyPath_sendAsync_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            try (ScheduledLauncher app = ScheduledLauncher.start(tid, "report-mailer-send-async",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(),
                            "--app.report.cron=${FIRE_CRON}",
                            "--spring.batch.job.enabled=false",
                            "--app.rate.delay=PT24H",
                            "--app.rate.initial=PT24H",
                            "--app.settle.cron=-",
                            "--spring.quartz.auto-startup=false"),
                    Duration.ofSeconds(10))) {
                app.awaitDb(s.db(), "SELECT COUNT(*) FROM REPORT WHERE kind = 'mail'", 1, Duration.ofSeconds(60));
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT"));                                  // 1회 발화 cron — 재발화 없음
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));
            }
        }
    }

    @Test
    void asyncPath_sendAsync() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertTrue(r.invoke().async(), r.stdout());                                                         // @Async — 호출기가 드레인
            InvokeLauncher.awaitDb(s.db(), "SELECT COUNT(*) FROM REPORT WHERE kind = 'mail'", 1, Duration.ofSeconds(30));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'mail' AND body = 'daily'"));
        }
    }

    @Test
    void noInterference_sendAsync() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));          // PENDING 3건 = settleDaily 가 돌면 정산될 행
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'mail'"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'nightly'"));                // settle.nightly 미실행
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));                                  // RateRefresher#refresh · health.ping 미실행
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));                                  // SettleScheduler#settleDaily 미실행
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
        }
    }
}
