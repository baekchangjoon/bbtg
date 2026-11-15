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

/** com.example.jx.Main#main@3 (F8, ScheduledExecutorService 두 줄 체인, 첫 지연·주기 = app.properties) — via overlay_file 재정의(런처가 overlay app.properties 를 앞 classpath 에 둔다). */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MainMain3ScheduledBlackBoxTest {
    private static final String ENTRY = "main-main-3";                                             // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("export_log", null);

    @Test
    void executorProperty_export() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM export_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--export.initial.ms=0", "--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "export_log 증가분");
                sut.assertFiredWithin(sut.startedAt().toEpochMilli() + 0, sut.readyAt().toEpochMilli() + 0 + 300_000);   // 재정의 지연 0, 주기 600000ms(app.properties)의 50%
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM export_log WHERE created_at IS NOT NULL") >= 1, "export_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM export_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
