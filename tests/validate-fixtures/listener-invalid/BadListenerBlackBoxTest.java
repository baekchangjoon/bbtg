package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import com.example.order.listener.OrderCreated;                                   // LB1: 대상 DTO import
import java.math.BigDecimal;
import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;

// LB7: listener:orders 락 없음(batch:global 도 없음)
@Execution(CONCURRENT)
class BadListenerBlackBoxTest {

    private static final String STEM = "order-event-listener-on-order-created";

    @Test
    void lb4_noTidInPayload() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            OrderCreated event = new OrderCreated("fixed-1", BigDecimal.TEN);    // LB1
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), "fixed-1",   // LB4: tid 없는 페이로드
                    """
                    {"orderId":"fixed-1","amount":10}""", Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = 'fixed-1'"));
        }
    }

    @Test
    void lb5_negativeWithoutBarrier() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            kafka.send(ListenerEnv.destination(STEM), tid + "-1",
                    """
                    {"orderId":"%s-1","amount":-5}""".formatted(tid), Map.of());
            assertEquals(0, ListenerEnv.sharedDb().count(                         // LB5: 장벽 없이 부정 단언
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
        }
    }
}
