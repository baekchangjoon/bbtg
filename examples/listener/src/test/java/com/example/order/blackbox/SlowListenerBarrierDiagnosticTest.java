package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.RepeatedTest;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * Kafka 완료 장벽 정확성 진단 (E2E-L11, REQ-220c — 수작성 진단, SKILL 생성 대상 아님. --include-tags diagnostic 일 때만 실행).
 * SlowListener 는 3초 sleep 뒤 SLOW_MARK 에 쓴다. 발행 직후 즉시 조회는 0건이어야 하고(장벽 없이는 처리 전),
 * 커밋 오프셋 장벽 통과 직후에는 1건이어야 한다(장벽이 처리 완료를 정확히 뜻함).
 */
@Tag("diagnostic")
@Execution(ExecutionMode.SAME_THREAD)                                          // 반복을 순차로 — 서로의 메시지가 장벽 판정에 섞이지 않게
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:slow", mode = ResourceAccessMode.READ_WRITE)
class SlowListenerBarrierDiagnosticTest {

    private static final String STEM = "slow-listener-on-slow";

    @RepeatedTest(10)                                                              // E2E-L11: 한 실행기 호출 안에서 10회 (반복마다 새 tid)
    void barrier_marksAfterSlowProcessing() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", """
                {"id":"%s-1"}""".formatted(tid), Map.of());
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM SLOW_MARK WHERE id = ?", tid + "-1"));   // 장벽 전: 아직 처리 전
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM SLOW_MARK WHERE id = ?", tid + "-1"));   // 장벽 직후: 처리 완료
        } finally {
            ListenerEnv.sharedDb().executeFile("sql/slow-listener-on-slow-teardown.sql", Map.of("TID", tid));
        }
    }
}
