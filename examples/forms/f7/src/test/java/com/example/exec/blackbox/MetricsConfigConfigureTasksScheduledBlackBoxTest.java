package com.example.exec.blackbox;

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

/**
 * com.example.exec.MetricsConfig#configureTasks@1 (F7 Boot, SchedulingConfigurer.addFixedRateTask, 주기 = Environment.getProperty("metrics.rate-ms")) —
 * 첫 실행은 등록 직후(지연 없음), 주기 축소는 metrics.rate-ms 재정의로 한다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MetricsConfigConfigureTasksScheduledBlackBoxTest {
    private static final String ENTRY = "metrics-config-configure-tasks";                          // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("metrics_log", null);

    @Test
    void executorProperty_tick() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM metrics_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--spring.batch.job.enabled=false", "--app.poll.initial-ms=2147483647", "--spring.quartz.auto-startup=false"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "metrics_log 증가분");
                sut.assertFiredWithin(sut.startedAt().toEpochMilli() + 0, sut.readyAt().toEpochMilli() + 0 + 300_000);   // 지연 0, 주기 600000ms(기본)의 50%
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM metrics_log WHERE created_at IS NOT NULL") >= 1, "metrics_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.exec.AuditTimer#init@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM poll_log"), "com.example.exec.PollService#start@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_log"), "com.example.exec.ReportScheduler#register@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM metrics_log"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void periodShrink_tick() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM metrics_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--spring.batch.job.enabled=false", "--app.poll.initial-ms=2147483647", "--spring.quartz.auto-startup=false",
                            "--metrics.rate-ms=7500"))) {                                                 // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 2, "metrics_log 증가분 (주기 7500ms 로 두 번)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM metrics_log") >= 2, "metrics_log 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.exec.AuditTimer#init@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM poll_log"), "com.example.exec.PollService#start@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_log"), "com.example.exec.ReportScheduler#register@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM metrics_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
