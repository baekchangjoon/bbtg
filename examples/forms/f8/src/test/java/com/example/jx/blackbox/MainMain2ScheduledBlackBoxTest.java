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

/** com.example.jx.Main#main@2 (F8, ScheduledExecutorService, 첫 지연·주기 = System.getenv) — via env 재정의, 외부 호출 PARTNER_URL 은 런처가 /t/<tid> 로 넣는다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MainMain2ScheduledBlackBoxTest {
    private static final String ENTRY = "main-main-2";                                             // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("sync_log", null);

    @Test
    void executorProperty_sync() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM sync_log");
        String stubId = WireMockStubs.register("{\"request\":{\"method\":\"POST\",\"urlPath\":\"/t/" + tid + "/sync\"},\"response\":{\"status\":200}}");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--SYNC_INITIAL_MS=0", "--tick.initial.ms=2147483647", "--export.initial.ms=2147483647"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "sync_log 증가분");
                sut.assertFiredWithin(sut.startedAt().toEpochMilli() + 0, sut.readyAt().toEpochMilli() + 0 + 300_000);   // 재정의 지연 0, 주기 600000ms(기본)의 50%
                long deadline = System.currentTimeMillis() + 10_000;                             // partner 호출은 sync_log INSERT 뒤에 나간다
                while (WireMockStubs.count("POST", "/t/" + tid + "/sync") < 1 && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                }
                assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/sync") >= 1, "override not effective: partner 호출이 테스트 접두 /t/<tid>/ 로 들어오지 않음");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM sync_log WHERE created_at IS NOT NULL") >= 1, "sync_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM sync_log"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void periodShrink_sync() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM sync_log");
        String stubId = WireMockStubs.register("{\"request\":{\"method\":\"POST\",\"urlPath\":\"/t/" + tid + "/sync\"},\"response\":{\"status\":200}}");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--SYNC_INITIAL_MS=0", "--tick.initial.ms=2147483647", "--export.initial.ms=2147483647", "--SYNC_PERIOD_MS=7500"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 2, "sync_log 증가분 (주기 7500ms 로 두 번)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM sync_log") >= 2, "sync_log 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM sync_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
