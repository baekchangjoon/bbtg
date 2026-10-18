package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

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
 * TallyListener#onTally 블랙박스 테스트 (bbtg generate-listener-tests).
 * batch-map: broker=rabbitmq, queuesToDeclare tally.q(app.rabbit.tally-queue, 외부화), 기본 exchange 직접 라우팅, 집계(cnt = cnt + 1)
 * → correlation=none → isolation=isolated_instance. 테스트마다 TestSchema + 폴백 인스턴스(큐 tally.q.<tid>).
 * 발행은 기본 exchange("") + routing key = 폴백 큐 이름이다 (batch-map rabbit.routes.input 과 같은 형태, 큐 이름만 <tid> 범위).
 * allowance 리터럴 20초 = listener-startup.json recommended_allowance_seconds.
 * 계획(test-plan): isolatedHappyPath, duplicateDelivery.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class TallyListenerOnTallyListenerBlackBoxTest {

    private static final String STEM = "tally-listener-on-tally";

    private static RabbitProbe.Route isolatedRoute(ListenerLauncher app) {
        return new RabbitProbe.Route("/", "", "direct", app.destination(), app.destination(), Map.of());
    }

    @Test
    void isolatedHappyPath_onTally() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM,
                     List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(20));
             RabbitProbe rabbit = RabbitProbe.open(tid)) {
            RabbitProbe.Route in = isolatedRoute(app);
            rabbit.publish(in, """
                {"name":"clicks"}""", Map.of());
            rabbit.publish(in, """
                {"name":"clicks"}""", Map.of());
            rabbit.publish(in, """
                {"name":"views"}""", Map.of());
            rabbit.awaitProcessed(in.queue(), Duration.ofSeconds(30));
            assertEquals(2, s.db().count("SELECT cnt FROM TALLY WHERE name = 'clicks'"));
            assertEquals(1, s.db().count("SELECT cnt FROM TALLY WHERE name = 'views'"));
            assertEquals(2, s.db().count("SELECT COUNT(*) FROM TALLY"));
        }
    }

    @Test
    void duplicateDelivery_onTally() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM,
                     List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(20));
             RabbitProbe rabbit = RabbitProbe.open(tid)) {
            RabbitProbe.Route in = isolatedRoute(app);
            String body = """
                {"name":"dup"}""";
            rabbit.publish(in, body, Map.of());
            rabbit.publish(in, body, Map.of());
            rabbit.awaitProcessed(in.queue(), Duration.ofSeconds(30));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM TALLY WHERE name = 'dup'"));   // 같은 name 은 1행
            assertEquals(2, s.db().count("SELECT cnt FROM TALLY WHERE name = 'dup'"));        // 집계형 — 중복 전달도 1씩 센다
        }
    }
}
