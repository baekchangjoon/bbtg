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
 * StatsListener#onPageView 블랙박스 테스트 (bbtg generate-listener-tests).
 * batch-map: broker=kafka, destination=page-views(app.kafka.pageview-topic, 외부화), group=stats-svc, 집계(view_count = view_count + 1)
 * → correlation=none → isolation=isolated_instance (listener-startup.json isolation_ok=true).
 * 테스트마다 TestSchema + 폴백 인스턴스(listener-isolated, 토픽 page-views.<tid>, group stats-svc.<tid>). 집계값은 정확 일치로 단언한다.
 * allowance 리터럴 20초 = listener-startup.json recommended_allowance_seconds.
 * 계획(test-plan): isolatedHappyPath, poisonMessage(→ page-views.<tid>.DLT), duplicateDelivery.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class StatsListenerOnPageViewListenerBlackBoxTest {

    private static final String STEM = "stats-listener-on-page-view";

    @Test
    void isolatedHappyPath_onPageView() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM,
                     List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(20));
             KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"day":"2026-10-18"}""";
            kafka.send(app.destination(), tid + "-1", body, Map.of());
            kafka.send(app.destination(), tid + "-2", body, Map.of());
            KafkaProbe.Sent last = kafka.send(app.destination(), tid + "-3", body, Map.of());
            kafka.awaitProcessed(last, app.group(), Duration.ofSeconds(30));
            assertEquals(3, s.db().count("SELECT view_count FROM PAGE_STATS WHERE day = '2026-10-18'"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM PAGE_STATS"));
        }
    }

    @Test
    void poisonMessage_onPageView() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM,
                     List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(20));
             KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe(app.destination() + ".DLT")) {       // 기본 DLPR 규칙: <폴백 토픽>.DLT (발행 전에 구독)
            KafkaProbe.Sent sent = kafka.send(app.destination(), tid + "-1", "not-json-" + tid, Map.of());
            kafka.awaitProcessed(sent, app.group(), Duration.ofSeconds(30));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM PAGE_STATS"));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertEquals("not-json-" + tid, dead.value());
        }
    }

    @Test
    void duplicateDelivery_onPageView() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM,
                     List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(20));
             KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"day":"2026-10-19"}""";
            kafka.send(app.destination(), tid + "-1", body, Map.of());
            KafkaProbe.Sent second = kafka.send(app.destination(), tid + "-1", body, Map.of());
            kafka.awaitProcessed(second, app.group(), Duration.ofSeconds(30));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM PAGE_STATS WHERE day = '2026-10-19'"));     // 같은 day 는 1행
            assertEquals(2, s.db().count("SELECT view_count FROM PAGE_STATS WHERE day = '2026-10-19'"));   // 집계형 — 중복 전달도 1씩 센다
        }
    }
}
