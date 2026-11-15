package com.example.legacy.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * com.example.legacy.TimerMain#main@1 (F8, Ant 빌드 · Java 8 · java.util.Timer 하드코딩 1800000ms, ExportTask) — 런처가 agent 로 첫 실행만 당긴다.
 * DB 재정의 = overlay_file(app.properties, Ant 리소스 루트 src) — db_per_test 스키마로 간다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class TimerMainMainScheduledBlackBoxTest {
    private static final String ENTRY = "timer-main-main";                                         // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("legacy_timer_log", null);   // batch-map observe.target

    @Test
    void executorAgent_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM legacy_timer_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, J8.<String>listOf())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "legacy_timer_log 증가분 (첫 실행만 당김)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM legacy_timer_log") >= 1, "효과 행 (SB2 DB 단언)");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM legacy_timer_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
