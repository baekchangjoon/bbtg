package com.example.resident.blackbox;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/** E2E-F6 음성 2: 잘못된 DB 자격으로 기동 → Ready 리스너의 첫 INSERT 가 실패해 SUT 가 끝난다 → "SUT exited before effect" 로 실패해야 한다. */
@Tag("diagnostic")
class ResidentExitDiagnosticTest {
    @Test
    void badCredentials_exitsBeforeEffect() throws Exception {
        String tid = BatchLauncher.nextTid();
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        try (TestSchema schema = TestSchema.create(tid);
             ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "heartbeat-runner-run", schema, target,
                     List.of("--spring.datasource.username=no_such_user"))) {
            sut.awaitEffect(target, 1, Duration.ofSeconds(60));
        }
    }
}
