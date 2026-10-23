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
 * com.example.exec.AuditTimer#init@1 (F7 Boot, @PostConstruct 안 java.util.Timer 하드코딩 600000ms) — 런처가 agent 로 첫 실행만 당긴다.
 * 무력화할 수 없는 동거 작업(MetricsConfig·TickConfig)은 효과 테이블이 겹치지 않으므로 대상 효과만 증가분으로 단언한다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class AuditTimerInitScheduledBlackBoxTest {
    private static final String ENTRY = "audit-timer-init";                                        // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("audit_log", null);

    @Test
    void executorAgent_init() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM audit_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--spring.batch.job.enabled=false", "--app.poll.initial-ms=2147483647", "--spring.quartz.auto-startup=false"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "audit_log 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM audit_log WHERE created_at IS NOT NULL") >= 1, "audit_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM poll_log"), "com.example.exec.PollService#start@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_log"), "com.example.exec.ReportScheduler#register@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM audit_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
