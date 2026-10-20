package com.example.resident.blackbox;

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

@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class HeartbeatRunnerRunScheduledBlackBoxTest {
    private static final String ENTRY = "heartbeat-runner-run";
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("heartbeat", null);

    @Test
    void happyPath_run_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM heartbeat");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/heartbeat-runner-run-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "heartbeat 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat WHERE node_name = 'node-1'") >= 1, "효과 행 내용");
            }
            assertEquals(2, schema.db().count("SELECT COUNT(*) FROM purge_queue"), "CleanupScheduler 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM heartbeat"), "기본 스키마 행 수 불변");
    }
}
