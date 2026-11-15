package com.example.sq.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** schedB/report.dailyReport (F3, JavaConfig setDataSource → JDBC JobStore) — 같은 QRTZ_ 테이블·같은 JobKey 를 쓰는 schedA 와 SCHED_NAME 으로 구분된다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ReportDailyReportSchedBScheduledBlackBoxTest {
    private static final String ENTRY = "report-daily-report-sched-b";                             // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("report_b", null);
    private static final List<String> ARGS = J8.listOf("--quartz.settle.cron=0 0 0 1 1 ? 2099");       // = expected.override_args

    @Test
    void quartzNudge_dailyReport() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM report_b");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "report_b 증가분");
                List<String> fired = QuartzMeta.firedTriggers(schema.db(), "QRTZ_", "schedB");
                assertTrue(fired.stream().allMatch("dailyReportTrigger"::equals), "schedB 의 다른 트리거가 발화함: " + fired);
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM report_b WHERE created_at IS NOT NULL") >= 1, "report_b 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_log"), "archiveSched/archive.archiveJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeScheduler/purge.purgeJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_a"), "schedA/report.dailyReport 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_result") + schema.db().count("SELECT COUNT(*) FROM settle_error"),
                    "settleScheduler/settle.settleJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM report_b"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void sharedStoreIsolation_dailyReport() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM report_b");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "report_b 증가분");
                assertTrue(QuartzMeta.firedTriggers(schema.db(), "QRTZ_", "archiveSched").isEmpty(), "archiveSched 트리거 발화 0");
                assertTrue(QuartzMeta.firedTriggers(schema.db(), "QRTZ_", "schedA").isEmpty(), "schedA 트리거 발화 0");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_log"), "archiveSched 스케줄러 Job 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_a"), "schedA 스케줄러 Job 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeScheduler/purge.purgeJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_result") + schema.db().count("SELECT COUNT(*) FROM settle_error"),
                    "settleScheduler/settle.settleJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM report_b"), "override not effective: 기본 스키마 행 수 변화");
    }
}
