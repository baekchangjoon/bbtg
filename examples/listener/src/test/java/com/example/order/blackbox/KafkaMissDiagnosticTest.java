package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * Kafka 수신 미도착 진단 (E2E-L18, REQ-221c — 수작성 진단, SKILL 생성 대상 아님. --include-tags diagnostic 일 때만 실행).
 * 아무도 보내지 않는 tid 조건으로 orders.DLT 를 2초 기다리면 AssertionError("메시지 미수신: …") 여야 한다.
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class KafkaMissDiagnosticTest {

    @Test
    void awaitRecord_neverSent_failsWithMiss() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("orders.DLT")) {
            long t0 = System.nanoTime();
            AssertionError e = assertThrows(AssertionError.class,
                    () -> dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(2)));
            long waitedMs = (System.nanoTime() - t0) / 1_000_000;
            System.out.println("KAFKA_MISS_DIAGNOSTIC " + e.getMessage() + " waitedMs=" + waitedMs);
            assertTrue(e.getMessage().startsWith("메시지 미수신: topic=orders.DLT"), e.getMessage());
            assertTrue(waitedMs >= 2000, "2초 시한 전에 실패: " + waitedMs + "ms");
        }
    }
}
