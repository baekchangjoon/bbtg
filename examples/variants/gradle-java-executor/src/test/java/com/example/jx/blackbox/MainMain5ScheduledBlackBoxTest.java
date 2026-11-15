package com.example.jx.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * com.example.jx.Main#main@5 (F8, ScheduledExecutorService 하드코딩 600초, runFailTask) — agent 로 첫 실행을 당긴다.
 * 실패 시나리오(536b): fail_marker 행이 있으면 작업이 예외를 던지고 STPE 가 이후 실행을 멈춘다 — 대조군은 같은 구성(agent 주기 2초)에서 표식만 없다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MainMain5ScheduledBlackBoxTest {
    private static final String ENTRY = "main-main-5";                                             // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("fail_attempt", null);
    private static final List<String> FAIL_ARGS = List.of("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647",
            "--export.initial.ms=2147483647", "--bbtg.agent.period-ms=2000");                       // = expected.override_args (두 케이스 동일)

    @Test
    void executorAgent_runFailTask() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM fail_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647", "--export.initial.ms=2147483647"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "fail_attempt 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM fail_attempt WHERE created_at IS NOT NULL") >= 1, "fail_attempt 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM fail_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureStops_runFailTask() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM fail_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/main-main-5-setup.sql", Map.of("TID", tid));                 // fail_marker 표식 행
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, FAIL_ARGS)) {
                sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                long attempts = schema.db().count("SELECT COUNT(*) FROM fail_attempt");
                Thread.sleep(6_000);                                                                 // expected.quiet_s = 3 × 2초
                assertEquals(attempts, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "추가 시도 0 (예외로 이후 실행 중단)");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM fail_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureControl_runFailTask() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM fail_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {                                          // 표식 행 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, FAIL_ARGS)) {
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 2, "대조군: 표식 없으면 계속 실행");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM fail_attempt") >= 2, "시도 기록 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM pair_attempt"), "com.example.jx.Main#main@6 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM fail_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }
}
