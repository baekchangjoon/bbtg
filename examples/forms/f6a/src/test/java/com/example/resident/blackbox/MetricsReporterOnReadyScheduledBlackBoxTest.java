package com.example.resident.blackbox;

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

/** MetricsReporter(F6a, Ready 리스너 안 inline 루프) — 대상 = metrics_snapshot INSERT. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MetricsReporterOnReadyScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("metrics_snapshot", null);

    @Test
    void happyPath_onReady_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM metrics_snapshot");
        try (TestSchema schema = TestSchema.create(tid);
             ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "metrics-reporter-on-ready", schema, TARGET,
                     List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
            long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
            assertTrue(seen - sut.baseline() >= 1, "snapshot 증가분");
            assertTrue(schema.db().count("SELECT COUNT(*) FROM metrics_snapshot WHERE heap_used > 0") >= 1, "효과 행 내용");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM metrics_snapshot"), "override not effective: 기본 스키마 행 수 변화");
    }
}
