package com.example.resident.blackbox;

import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** R-F1 음성 — 양성(HeartbeatRunnerRunScheduledBlackBoxTest)과 같고 정지만 다르다: startResident 결과를 지역 변수로 받고
 *  stop() 을 finally 밖에서 부른다(예외·타임아웃이면 컨테이너가 남는다). R-F1 만 위반해야 한다 — SB 규칙은 통과(S-I13). */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class BadResidentScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("heartbeat", null);

    @Test
    void happyPath_run_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "heartbeat-runner-run", schema, TARGET, List.of());
            long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
            assertTrue(seen - sut.baseline() >= 1, "heartbeat 증가분");
            assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat WHERE node_name = 'node-1'") >= 1, "효과 행 내용");
            sut.stop();
        }
    }
}
