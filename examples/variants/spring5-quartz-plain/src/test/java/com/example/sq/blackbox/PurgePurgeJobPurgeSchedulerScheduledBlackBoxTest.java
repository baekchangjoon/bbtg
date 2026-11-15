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

/** purgeScheduler/purge.purgeJob (F3, JavaConfig RAM, 하드코딩 크론 0 0 3 * * ?) — 런처가 agent 로 원래 트리거를 멈추고 1회 발화시킨다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class PurgePurgeJobPurgeSchedulerScheduledBlackBoxTest {
    private static final String ENTRY = "purge-purge-job-purge-scheduler";                         // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("purge_log", null);

    @Test
    void quartzAgent_purgeJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM purge_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    J8.listOf("--quartz.settle.cron=0 0 0 1 1 ? 2099"))) {                                // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "purge_log 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM purge_log WHERE created_at IS NOT NULL") >= 1, "purge_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_log"), "archiveSched/archive.archiveJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_a"), "schedA/report.dailyReport 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_b"), "schedB/report.dailyReport 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_result") + schema.db().count("SELECT COUNT(*) FROM settle_error"),
                    "settleScheduler/settle.settleJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM purge_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
