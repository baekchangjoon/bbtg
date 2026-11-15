package com.example.mm.cron.blackbox;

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
 * com.example.mm.cron.Cron4jMain#execute@0 (F9, cron4j 하드코딩 "0 3 * * *", ArchiveTask) — agent 가 첫 발화만 당긴다.
 * 실패 시나리오(536d, cron4j continues): archive_marker 행이 있으면 ArchiveTask 가 예외를 던지지만 cron4j 는 다음 발화를 계속한다.
 * 대조군은 같은 구성(agent 주기 2초)에서 표식만 없다. 동거 run@1·run@2 는 agent 가 억제한다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class Cron4jMainExecuteScheduledBlackBoxTest {
    private static final String ENTRY = "cron4j-main-execute";                                      // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("archive_attempt", null);
    private static final List<String> FAIL_ARGS = J8.listOf("--bbtg.agent.period-ms=2000");           // = expected.override_args (failure* 두 케이스 동일)

    @Test
    void cronAgent_execute() throws Exception {                                                      // trigger.kind = cron4j.hardcoded: 테스트는 agent 를 모른다
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM archive_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, J8.listOf())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "archive_attempt 증가분 (첫 발화만 당김)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM archive_log") >= 1, "archive_log 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "com.example.mm.cron.Cron4jMain#run@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM c4j_audit_log"), "com.example.mm.cron.Cron4jMain#run@2 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM archive_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureContinues_execute() throws Exception {                                               // cron4j: Task 예외가 스케줄러를 멈추지 않는다
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM archive_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/cron4j-main-execute-setup.sql", J8.mapOf("TID", tid));       // archive_marker 표식 행
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, FAIL_ARGS)) {
                sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                long attempts = schema.db().count("SELECT COUNT(*) FROM archive_attempt");
                Thread.sleep(6_000);                                                                 // expected.continue_s = 3 × 2초
                assertTrue(schema.db().count("SELECT COUNT(*) FROM archive_attempt") >= attempts + 1, "실패 뒤에도 루프 지속");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_log"), "표식이 있으면 archive_log 없음");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "com.example.mm.cron.Cron4jMain#run@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM c4j_audit_log"), "com.example.mm.cron.Cron4jMain#run@2 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM archive_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureControl_execute() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM archive_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {                                          // 표식 행 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, FAIL_ARGS)) {
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 2, "대조군: 표식 없으면 계속 실행");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM archive_attempt") >= 2, "시도 기록 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "com.example.mm.cron.Cron4jMain#run@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM c4j_audit_log"), "com.example.mm.cron.Cron4jMain#run@2 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM archive_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }
}
