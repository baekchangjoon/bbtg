package com.example.mm.cron.blackbox;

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
 * com.example.mm.cron.Cron4jMain#run@2 (F9, cron4j 하드코딩 매분 크론, 람다) — agent 가 첫 발화만 당긴다.
 * 동거 execute@0·run@1 은 agent 가 억제한다. 실패 케이스 없음(표식 테이블 없음 — plan notes).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class Cron4jMainRun2ScheduledBlackBoxTest {
    private static final String ENTRY = "cron4j-main-run-2";                                        // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("c4j_audit_log", null);

    @Test
    void cronAgent_run() throws Exception {                                                          // trigger.kind = cron4j.hardcoded: 테스트는 agent 를 모른다
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM c4j_audit_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, J8.listOf())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "c4j_audit_log 증가분 (첫 발화만 당김)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM c4j_audit_log") >= 1, "c4j_audit_log 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_attempt"), "com.example.mm.cron.Cron4jMain#execute@0 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "com.example.mm.cron.Cron4jMain#run@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM c4j_audit_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
