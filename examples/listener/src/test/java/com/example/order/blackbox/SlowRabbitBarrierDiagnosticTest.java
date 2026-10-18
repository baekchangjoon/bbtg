package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * RabbitMQ 완료 장벽(큐 소진) 정확성 진단 (E2E-L11, REQ-223c — 수작성 진단, SKILL 생성 대상 아님. --include-tags diagnostic 일 때만 실행).
 * SlowRabbitListener 는 3초 sleep 뒤 SLOW_MARK 에 쓴다 (ack 는 반환 후). 발행 직후 즉시 조회는 0건,
 * 큐 소진 장벽(ready·unacked 0 이 통계 간격 이상 연속) 통과 직후에는 1건이어야 한다.
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:slow.q", mode = ResourceAccessMode.READ)
class SlowRabbitBarrierDiagnosticTest {

    private static final String STEM = "slow-rabbit-listener-on-slow";

    @Test
    void barrier_marksAfterSlowProcessing() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (RabbitProbe rabbit = RabbitProbe.open(tid)) {
            RabbitProbe.Route in = RabbitProbe.route(STEM, "input");
            rabbit.publish(in, """
                {"id":"%s-1"}""".formatted(tid), Map.of());
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM SLOW_MARK WHERE id = ?", tid + "-1"));   // 장벽 전: 아직 처리 전
            rabbit.awaitProcessed(in.queue(), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM SLOW_MARK WHERE id = ?", tid + "-1"));   // 장벽 직후: 처리 완료
        } finally {
            ListenerEnv.sharedDb().executeFile("sql/slow-listener-on-slow-teardown.sql", Map.of("TID", tid));
        }
    }
}
