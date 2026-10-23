package com.example.jq.blackbox;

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

/** QuartzScheduler/ram.heartbeatJob (F5, 순수 Java RAM, start() 뒤 scheduleJob, 하드코딩 크론 0 0 4 * * ?) — 런처가 agent 로 1회 발화시킨다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class RamHeartbeatJobQuartzSchedulerScheduledBlackBoxTest {
    private static final String ENTRY = "ram-heartbeat-job-quartz-scheduler";                      // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("hb_log", null);

    @Test
    void quartzAgent_heartbeatJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM hb_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--ledger.cron=0 0 0 1 1 ? 2099"))) {                                       // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "hb_log 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM hb_log WHERE created_at IS NOT NULL") >= 1, "hb_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM ledger_entry") + schema.db().count("SELECT COUNT(*) FROM ledger_error"),
                    "ledgerSched/jdbc.ledgerJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM hb_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
