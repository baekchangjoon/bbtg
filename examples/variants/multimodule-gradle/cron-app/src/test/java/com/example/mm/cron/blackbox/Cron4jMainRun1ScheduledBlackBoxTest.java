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
 * com.example.mm.cron.Cron4jMain#run@1 (F9, cron4j 크론을 환경변수 PURGE_CRON 으로 정함, PurgeJob) — 설정값 크론을 1회 발화 값으로 재정의한다
 * (런처가 overrides[].via = env 로 넘긴다). 동거 execute@0·run@2 는 agent 가 억제한다. 실패 케이스 없음(externalized — plan notes).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class Cron4jMainRun1ScheduledBlackBoxTest {
    private static final String ENTRY = "cron4j-main-run-1";                                        // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("purge_log", null);

    @Test
    void cronProperty_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM purge_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    J8.listOf("--PURGE_CRON=${FIRE_CRON_UNIX}"))) {                                   // = expected.override_args, placeholder 그대로
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(100));
                assertTrue(seen - sut.baseline() >= 1, "purge_log 증가분");
                sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1_000, sut.fireAt().toEpochMilli() + 30_000);
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM purge_log") >= 1, "purge_log 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_attempt"), "com.example.mm.cron.Cron4jMain#execute@0 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM c4j_audit_log"), "com.example.mm.cron.Cron4jMain#run@2 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM purge_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
