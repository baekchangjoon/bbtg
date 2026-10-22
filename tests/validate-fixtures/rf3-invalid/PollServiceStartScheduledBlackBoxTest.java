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

/** R-F3 음성 — rf3-valid 에서 `--partner.base-url=…` 인자만 뺀 것(외부 호출이 실제 외부로 샌다). R-F3 만 위반해야 한다. */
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
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "poll-service-start", schema, TARGET,
                    List.of())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "poll_log 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM poll_log") >= 1, "효과 행 내용");
            }
        }
    }
}
