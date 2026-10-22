package com.example.exec.blackbox;

import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** R-F4 음성 — 테스트가 agent 설정(docker/bbtg-agent-cfg/x.properties)을 직접 쓴다. R-F4 만 위반해야 한다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class PollServiceStartScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("poll_log", null);

    @Test
    void happyPath_start_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/poll-service-start-setup.sql", Map.of("TID", tid));
            Files.writeString(Path.of("docker/bbtg-agent-cfg/x.properties"), "site=com.example.exec.PollService#start\n");
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "poll-service-start", schema, TARGET,
                    List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "poll_log 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM poll_log") >= 1, "효과 행 내용");
            }
        }
    }
}
