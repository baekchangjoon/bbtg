package com.example.resident.blackbox;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/** E2E-F6 음성 1: 관측 대상 테이블을 SUT 가 쓸 수 없는 모양으로 바꾼다 → "resident effect not observed within" 로 실패해야 한다. */
@Tag("diagnostic")
class ResidentNotObservedDiagnosticTest {
    @Test
    void heartbeatTableReplaced_notObserved() throws Exception {
        String tid = BatchLauncher.nextTid();
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().execute("DROP TABLE heartbeat");
            schema.db().execute("CREATE TABLE heartbeat (id BIGINT PRIMARY KEY)");          // INSERT(node_name, beat_at) 실패 → 효과 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "heartbeat-runner-run", schema, target, List.of())) {
                sut.awaitEffect(target, 1, Duration.ofSeconds(20));
            }
        }
    }
}
