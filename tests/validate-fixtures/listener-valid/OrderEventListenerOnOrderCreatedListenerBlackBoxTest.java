package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:orders", mode = ResourceAccessMode.READ)
class OrderEventListenerOnOrderCreatedListenerBlackBoxTest {

    private static final String STEM = "order-event-listener-on-order-created";

    @Test
    void happyPath_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"orderId":"%s-1","amount":1200.00}""".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ? AND amount = 1200.00", tid + "-1"));
        }
    }

    @Test
    void invalidPayload_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("orders.DLT")) {                    // 발행 전에 구독
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1",
                    """
                    {"orderId":"%s-1","amount":-5}""".formatted(tid), Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));      // LB5: 부정 단언 전 장벽
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertTrue(dead.value().contains("\"amount\":-5"));
        }
    }

    @Test
    void duplicateDelivery_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"orderId":"%s-1","amount":1200.00}""".formatted(tid);
            KafkaProbe.Sent first = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            KafkaProbe.Sent second = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(first, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            kafka.awaitProcessed(second, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
        }
    }
}
