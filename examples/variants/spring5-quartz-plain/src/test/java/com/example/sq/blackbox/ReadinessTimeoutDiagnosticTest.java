package com.example.sq.blackbox;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/**
 * E2E-F3 음성 1: E2E 준비 단계가 settleJob 의 준비 신호를
 * {@code inspect-batch --readiness-marker settleScheduler/settle.settleJob=<찍히지 않는 리터럴> --readiness-timeout settleScheduler/settle.settleJob=10}
 * 으로 바꾼 뒤 실행한다 → "SUT readiness timeout after 10s (log_marker)" + 스레드 덤프("Full thread dump")로 실패해야 한다.
 */
@Tag("diagnostic")
class ReadinessTimeoutDiagnosticTest {
    @Test
    void markerNeverPrinted_readinessTimeout() throws Exception {
        String tid = BatchLauncher.nextTid();
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("settle_result", null);
        try (TestSchema schema = TestSchema.create(tid);
             ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "settle-settle-job-settle-scheduler", schema, target, J8.listOf())) {
            sut.awaitEffect(target, 1, Duration.ofSeconds(30));
        }
    }
}
