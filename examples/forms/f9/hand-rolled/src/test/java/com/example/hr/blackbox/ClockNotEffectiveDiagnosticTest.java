package com.example.hr.blackbox;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/**
 * E2E-F9-HR 음성(REQ-537c): E2E 가 hr batch-map 사본(file_stem hr-main-close-diag)의 agent.clock.scope 를 앱 밖 패키지
 * (com.example.nothing)로 바꿔 둔 뒤 실행한다 → 시계 이동이 앱의 시각 읽기에 닿지 않아 효과 0 + first_read 신호 없음 →
 * "clock shift not effective: no app-scope time read (scope=com.example.nothing)" 로 실패해야 한다.
 */
@Tag("diagnostic")
class ClockNotEffectiveDiagnosticTest {
    @Test
    void scopeOutsideApp_clockNotEffective() throws Exception {
        String tid = BatchLauncher.nextTid();
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("hr_attempt", null);
        try (TestSchema schema = TestSchema.create(tid);
             ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "hr-main-close-diag", schema, target, List.of())) {
            sut.awaitEffect(target, 1, Duration.ofSeconds(40));
        }
    }
}
