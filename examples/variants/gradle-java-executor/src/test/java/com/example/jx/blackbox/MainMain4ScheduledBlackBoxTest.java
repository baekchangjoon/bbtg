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

/**
 * com.example.jx.Main#main@4 (F8, java.util.Timer 하드코딩 1800000ms, CleanupTask) — 런처가 agent 로 첫 실행만 당긴다.
 * 하드코딩 외부 URL http://legacy-partner:8080/cleanup 은 샌드박스의 WireMock 별칭으로 간다(접두 없음) — 같은 호스트를 쓰는 테스트는 lock 키로 직렬화.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "bbtg.wiremock.host:legacy-partner:8080", mode = ResourceAccessMode.READ_WRITE)   // batch-map lock_key
class MainMain4ScheduledBlackBoxTest {
    private static final String ENTRY = "main-main-4";                                             // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("cleanup_log", null);   // batch-map observe.target

    @Test
    void executorAgent_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM cleanup_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            String stub = WireMockStubs.register("{\"request\":{\"method\":\"POST\",\"urlPath\":\"/cleanup\"},\"response\":{\"status\":200}}");
            try {
                int before = WireMockStubs.count("POST", "/cleanup");
                try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                        List.of("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647", "--export.initial.ms=2147483647"))) {   // = expected.override_args
                    long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                    assertTrue(seen - sut.baseline() >= 1, "cleanup_log 증가분");
                    long deadline = System.currentTimeMillis() + 10_000;                         // 외부 호출은 cleanup_log INSERT 뒤에 나간다
                    while (WireMockStubs.count("POST", "/cleanup") - before < 1 && System.currentTimeMillis() < deadline) {
                        Thread.sleep(500);
                    }
                }
                assertTrue(schema.db().count("SELECT COUNT(*) FROM cleanup_log") >= 1, "효과 행 (SB2 DB 단언)");
                assertTrue(WireMockStubs.count("POST", "/cleanup") - before >= 1, "WireMock 별칭으로 간 요청");
            } finally {
                WireMockStubs.remove(stub);
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM cleanup_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
