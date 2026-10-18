package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * OrderEventListener#onOrderCreated 블랙박스 테스트 (bbtg generate-listener-tests).
 * batch-map: broker=kafka, destination=orders(app.kafka.order-topic), group=order-svc(latest), JSON + ErrorHandlingDeserializer,
 * DefaultErrorHandler(FixedBackOff 200ms×2 = 3회, DLT orders.DLT, InvalidOrderException non-retryable),
 * correlation=payload_field(orderId → ORDER_LEDGER.order_id), completion=offset_commit, isolation=shared_correlated.
 * 계획(test-plan): happyPath, invalidPayload, poisonMessage, duplicateDelivery. + 뮤테이션 보강 happyPath_onOrderCreated_zeroAmount(경계값).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:orders", mode = ResourceAccessMode.READ)
class OrderEventListenerOnOrderCreatedListenerBlackBoxTest {

    private static final String STEM = "order-event-listener-on-order-created";
    private static final String TEARDOWN = "sql/order-event-listener-on-order-created-teardown.sql";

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
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    /** 뮤테이션 보강 (assess-mutation M05 `< → <=`, M07 `0 → 1` 생존): 경계값 amount = 0 은 거부 대상이 아니다. */
    @Test
    void happyPath_onOrderCreated_zeroAmount() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"orderId":"%s-1","amount":0}""".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ? AND amount = 0.00", tid + "-1"));
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void invalidPayload_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("orders.DLT")) {                    // 발행 전에 구독
            String body = """
                {"orderId":"%s-1","amount":-5}""".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));      // LB5: 부정 단언 전 장벽
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertTrue(dead.value().contains("\"amount\":-5"), dead.value());
            assertTrue(dead.value().contains(tid + "-1"), dead.value());
            List<KafkaProbe.Rec> mine = dlt.recordsWithTid(Duration.ofSeconds(2));
            assertEquals(1, mine.size(), "DLT 레코드는 non-retryable 1건");
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void poisonMessage_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("orders.DLT")) {
            String body = "not-json {orderId=%s-1".formatted(tid);                              // ErrorHandlingDeserializer → DLT(원본 byte[])
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id LIKE CONCAT(?, '%')", tid));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertEquals(body, dead.value());
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void duplicateDelivery_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"orderId":"%s-1","amount":1200.00}""".formatted(tid);
            kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            KafkaProbe.Sent second = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(second, ListenerEnv.group(STEM), Duration.ofSeconds(30));    // 파티션 1개 — 두 번째 커밋 = 둘 다 처리
            assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ? AND amount = 1200.00", tid + "-1"));
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }
}
