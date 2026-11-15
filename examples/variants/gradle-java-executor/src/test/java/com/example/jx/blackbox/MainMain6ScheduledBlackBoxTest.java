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
 * com.example.jx.Main#main@6 (F8, Timer "pair" 하드코딩 1800000ms, PairTaskA) — agent 로 첫 실행을 당긴다.
 * 실패 시나리오(536c): 같은 Timer 에 형제 작업 B(@7, timer_b_log)가 있다. pair_marker 행이 있으면 A 의 예외로 Timer 스레드가 죽어
 * B 도 멈춘다 — 대조군은 같은 구성(agent 주기 2초 + 형제 사이트 fire)에서 표식만 없다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class MainMain6ScheduledBlackBoxTest {
    private static final String ENTRY = "main-main-6";                                             // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("pair_attempt", null);
    private static final List<String> SIBLING_ARGS = List.of("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647",
            "--export.initial.ms=2147483647", "--bbtg.agent.period-ms=2000", "--bbtg.agent.fire=timer:Main#main:44");   // = expected.override_args (두 케이스 동일)

    @Test
    void executorAgent_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM pair_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647", "--export.initial.ms=2147483647"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "pair_attempt 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM pair_attempt WHERE created_at IS NOT NULL") >= 1, "pair_attempt 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "com.example.jx.Main#main@7 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM pair_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void timerSiblingStopsOnFailure_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM pair_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/main-main-6-setup.sql", Map.of("TID", tid));                 // pair_marker 표식 행
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, SIBLING_ARGS)) {
                sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                long siblingRows = schema.db().count("SELECT COUNT(*) FROM timer_b_log");
                Thread.sleep(6_000);                                                                 // expected.quiet_s = 3 × 2초
                assertEquals(siblingRows, schema.db().count("SELECT COUNT(*) FROM timer_b_log"), "형제 효과 증가 0 (같은 Timer 스레드가 예외로 죽음)");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM pair_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void timerSiblingControl_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM pair_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {                                          // 표식 행 없음
            long siblingBefore = schema.db().count("SELECT COUNT(*) FROM timer_b_log");
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, SIBLING_ARGS)) {
                long deadline = System.currentTimeMillis() + 30_000;                                 // expected.window_s
                while (schema.db().count("SELECT COUNT(*) FROM timer_b_log") - siblingBefore < 2 && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                }
                assertTrue(schema.db().count("SELECT COUNT(*) FROM timer_b_log") - siblingBefore >= 2, "대조군: 표식 없으면 형제 작업이 계속 실행");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM pair_attempt") >= 1, "대상 시도 기록 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM tick_log"), "com.example.jx.Main#main@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM sync_log"), "com.example.jx.Main#main@2 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM export_log"), "com.example.jx.Main#main@3 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM cleanup_log"), "com.example.jx.Main#main@4 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "com.example.jx.Main#main@5 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM pair_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }
}
