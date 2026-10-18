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
 * InventoryListener#onStock 블랙박스 테스트 (bbtg generate-listener-tests).
 * batch-map: broker=rabbitmq, @QueueBinding stock.q(app.rabbit.stock-queue) ← exchange inventory(topic) key stock.updated,
 * DLX inventory.dlx/stock.dead → stock.dlq, retryingFactory(stateless 3회 + RejectAndDontRequeueRecoverer), Jackson2JsonMessageConverter,
 * correlation=payload_field(sku → STOCK.sku), completion=큐 소진 장벽, isolation=shared_correlated.
 * 계획(test-plan): happyPath, invalidPayload(→ DLQ), duplicateDelivery.
 * @Tag("parallel-rabbit"): E2E-L9 는 이 클래스와 사본 3개(같은 큐)를 병렬도 4로 함께 돌린다.
 */
@Tag("blackbox")
@Tag("parallel-rabbit")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:stock.q", mode = ResourceAccessMode.READ)
class InventoryListenerOnStockListenerBlackBoxTest {

    private static final String STEM = "inventory-listener-on-stock";
    private static final String TEARDOWN = "sql/inventory-listener-on-stock-teardown.sql";

    @Test
    void happyPath_onStock() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (RabbitProbe rabbit = RabbitProbe.open(tid)) {
            RabbitProbe.Route in = RabbitProbe.route(STEM, "input");
            rabbit.publish(in, """
                {"sku":"%s-1","qty":3}""".formatted(tid), Map.of());
            rabbit.awaitProcessed(in.queue(), Duration.ofSeconds(30));
            assertEquals(3, ListenerEnv.sharedDb().count("SELECT qty FROM STOCK WHERE sku = ?", tid + "-1"));
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void invalidPayload_onStock() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (RabbitProbe rabbit = RabbitProbe.open(tid);
             RabbitProbe.Subscription dlq = rabbit.subscribe(RabbitProbe.route(STEM, "dlq"))) {   // 발행 전에 구독 (DLX 복제 바인딩)
            RabbitProbe.Route in = RabbitProbe.route(STEM, "input");
            rabbit.publish(in, """
                {"sku":"%s-1","qty":-1}""".formatted(tid), Map.of());
            rabbit.awaitProcessed(in.queue(), Duration.ofSeconds(30));                        // LB5: 부정 단언 전 장벽 (재시도 3회 후 reject → DLX)
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM STOCK WHERE sku = ?", tid + "-1"));
            RabbitProbe.Msg dead = dlq.awaitMessage(m -> tid.equals(m.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertTrue(dead.body().contains("\"qty\":-1"), dead.body());
            List<RabbitProbe.Msg> mine = dlq.messagesWithTid(Duration.ofSeconds(2));
            assertEquals(1, mine.size(), "DLQ 메시지는 1건 (재시도는 컨테이너 안에서 소진)");
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void duplicateDelivery_onStock() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (RabbitProbe rabbit = RabbitProbe.open(tid)) {
            RabbitProbe.Route in = RabbitProbe.route(STEM, "input");
            String body = """
                {"sku":"%s-1","qty":7}""".formatted(tid);
            rabbit.publish(in, body, Map.of());
            rabbit.publish(in, body, Map.of());
            rabbit.awaitProcessed(in.queue(), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM STOCK WHERE sku = ?", tid + "-1"));
            assertEquals(7, ListenerEnv.sharedDb().count("SELECT qty FROM STOCK WHERE sku = ?", tid + "-1"));
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }
}
