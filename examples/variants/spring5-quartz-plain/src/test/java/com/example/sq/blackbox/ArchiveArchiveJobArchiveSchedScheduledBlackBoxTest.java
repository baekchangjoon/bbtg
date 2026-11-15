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

/** archiveSched/archive.archiveJob (F3, XML + configLocation + dataSource → JDBC JobStore, 하드코딩 크론) — 런처가 준비(QRTZ_TRIGGERS 행) 뒤 nudge. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ArchiveArchiveJobArchiveSchedScheduledBlackBoxTest {
    private static final String ENTRY = "archive-archive-job-archive-sched";                       // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("archive_log", null);
    private static final List<String> ARGS = J8.listOf("--quartz.settle.cron=0 0 0 1 1 ? 2099");       // = expected.override_args

    @Test
    void quartzNudge_archiveJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM archive_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "archive_log 증가분");
                List<String> fired = QuartzMeta.firedTriggers(schema.db(), "QRTZ_", "archiveSched");
                assertTrue(fired.stream().allMatch("archiveTrigger"::equals), "archiveSched 의 다른 트리거가 발화함: " + fired);
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM archive_log WHERE created_at IS NOT NULL") >= 1, "archive_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeScheduler/purge.purgeJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_a"), "schedA/report.dailyReport 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_b"), "schedB/report.dailyReport 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_result") + schema.db().count("SELECT COUNT(*) FROM settle_error"),
                    "settleScheduler/settle.settleJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM archive_log"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void sharedStoreIsolation_archiveJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM archive_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "archive_log 증가분");
                assertTrue(QuartzMeta.firedTriggers(schema.db(), "QRTZ_", "schedA").isEmpty(), "schedA 트리거 발화 0");
                assertTrue(QuartzMeta.firedTriggers(schema.db(), "QRTZ_", "schedB").isEmpty(), "schedB 트리거 발화 0");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_a"), "schedA 스케줄러 Job 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_b"), "schedB 스케줄러 Job 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeScheduler/purge.purgeJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_result") + schema.db().count("SELECT COUNT(*) FROM settle_error"),
                    "settleScheduler/settle.settleJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM archive_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
