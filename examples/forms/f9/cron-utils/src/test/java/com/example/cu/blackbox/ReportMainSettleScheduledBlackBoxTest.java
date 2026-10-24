package com.example.cu.blackbox;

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
 * com.example.cu.ReportMain#settle@2 (F9, cron-utils 하드코딩 "0 2 * * *", main 스레드 루프) — agent 가 첫 발화만 당긴다.
 * 실패 시나리오(536d, propagates): settle_marker 행이 있으면 settle() 예외가 main 을 끝내 JVM 이 비0 으로 종료한다.
 * 대조군은 같은 구성(agent 주기 2초)에서 표식만 없다. 동거 report@0·audit@1 은 agent 가 억제한다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ReportMainSettleScheduledBlackBoxTest {
    private static final String ENTRY = "report-main-settle";                                       // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("settle_attempt", null);
    private static final List<String> FAIL_ARGS = List.of("--bbtg.agent.period-ms=2000");           // = expected.override_args (failure* 두 케이스 동일)

    @Test
    void cronAgent_settle() throws Exception {                                                       // trigger.kind = cronutils.hardcoded: 테스트는 agent 를 모른다
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM settle_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "settle_attempt 증가분 (첫 발화만 당김)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM settle_result") >= 1, "settle_result 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_attempt"), "com.example.cu.ReportMain#report@0 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.cu.ReportMain#audit@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM settle_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureStops_settle() throws Exception {                                                    // cron-utils propagates
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM settle_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/report-main-settle-setup.sql", Map.of("TID", tid));        // settle_marker 표식 행
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, FAIL_ARGS)) {
                sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                long attempts = schema.db().count("SELECT COUNT(*) FROM settle_attempt");
                Thread.sleep(6_000);                                                                 // expected.quiet_s = 3 × 2초
                assertEquals(attempts, schema.db().count("SELECT COUNT(*) FROM settle_attempt"), "추가 시도 0 (예외로 루프 중단)");
                String state = sut.containerState();
                assertTrue(state.startsWith("exited") && !state.endsWith(" 0"), "컨테이너 종료·종료 코드 ≠ 0: " + state);
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_result"), "표식이 있으면 settle_result 없음");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_attempt"), "com.example.cu.ReportMain#report@0 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.cu.ReportMain#audit@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM settle_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureControl_settle() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM settle_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {                                          // 표식 행 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, FAIL_ARGS)) {
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 2, "대조군: 표식 없으면 계속 실행");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM settle_attempt") >= 2, "시도 기록 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_attempt"), "com.example.cu.ReportMain#report@0 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.cu.ReportMain#audit@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM settle_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }
}
