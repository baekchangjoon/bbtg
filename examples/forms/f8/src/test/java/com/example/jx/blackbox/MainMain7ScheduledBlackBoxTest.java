package com.example.jx.blackbox;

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

/** com.example.jx.Main#main@7 (F8, Timer "pair" 하드코딩 1800000ms, PairTaskB) — agent 로 첫 실행을 당기고 같은 Timer 의 A(@6)는 억제한다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MainMain7ScheduledBlackBoxTest {
    private static final String ENTRY = "main-main-7";                                             // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("timer_b_log", null);

    @Test
    void executorAgent_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM timer_b_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647", "--export.initial.ms=2147483647"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "timer_b_log 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM timer_b_log WHERE created_at IS NOT NULL") >= 1, "timer_b_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM timer_b_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
