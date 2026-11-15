package com.example.legacy.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * com.example.legacy.CronMain#execute@0 (F9, Ant 빌드 · Java 8 · cron4j 하드코딩 "0 3 * * *", 중첩 클래스 NightlyTask) — agent 가 첫 발화만 당긴다.
 * 동거 execute@1(매분 AuditTask)은 agent 가 억제한다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class CronMainExecute0ScheduledBlackBoxTest {
    private static final String ENTRY = "cron-main-execute-0";                                     // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("legacy_nightly_log", null);

    @Test
    void cronAgent_execute() throws Exception {                                                      // trigger.kind = cron4j.hardcoded: 테스트는 agent 를 모른다
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM legacy_nightly_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, J8.<String>listOf())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "legacy_nightly_log 증가분 (첫 발화만 당김)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM legacy_nightly_log") >= 1, "효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM legacy_audit_log"), "com.example.legacy.CronMain#execute@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM legacy_nightly_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
