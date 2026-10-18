package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Base64;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * CouponListener#onCoupon 블랙박스 테스트 (bbtg generate-listener-tests).
 * batch-map: broker=kafka, destination=coupons(하드코딩), group=coupon-svc, @RetryableTopic(attempts=2, backoff 200ms, DLT coupons-dlt),
 * correlation=payload_field(code → COUPON_USE.code), completion=terminal_topic (원본 오프셋은 즉시 커밋 — awaitProcessed 는 1차 시도 완료만 뜻한다),
 * isolation=shared_correlated. 종단 관측: 성공은 ListenerEnv.awaitDb, 실패는 coupons-dlt awaitRecord 뒤 DB 불변.
 * 계획(test-plan): happyPath, invalidPayload(EXPIRED- → 재시도 토픽 → coupons-dlt), poisonMessage(→ coupons-dlt).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:coupons", mode = ResourceAccessMode.READ)
class CouponListenerOnCouponListenerBlackBoxTest {

    private static final String STEM = "coupon-listener-on-coupon";
    private static final String TEARDOWN = "sql/coupon-listener-on-coupon-teardown.sql";

    @Test
    void happyPath_onCoupon() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            kafka.send(ListenerEnv.destination(STEM), tid + "-1", """
                {"code":"%s-1"}""".formatted(tid), Map.of());
            ListenerEnv.awaitDb(ListenerEnv.sharedDb(), "SELECT COUNT(*) FROM COUPON_USE WHERE code = ?", 1, Duration.ofSeconds(60), tid + "-1");
            assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM COUPON_USE WHERE code = ? AND used_at IS NOT NULL", tid + "-1"));
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void invalidPayload_onCoupon() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("coupons-dlt")) {                   // 발행 전에 구독
            kafka.send(ListenerEnv.destination(STEM), tid + "-1", """
                {"code":"EXPIRED-%s-1"}""".formatted(tid), Map.of());
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(60));   // 종단 관측 (재시도 소진)
            assertTrue(dead.value().contains("EXPIRED-" + tid + "-1"), dead.value());
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM COUPON_USE WHERE code = ?", "EXPIRED-" + tid + "-1"));
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void poisonMessage_onCoupon() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("coupons-dlt")) {
            String body = "not-json-%s-1".formatted(tid);                                       // 역직렬화 실패는 재시도하지 않고 DLT 로
            kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(60));
            // @RetryableTopic 의 DLT 발행은 기본 KafkaTemplate(JsonSerializer)을 쓴다 — 역직렬화 실패 원본 byte[] 가 JSON 문자열(base64)로 실린다 (실측)
            assertEquals("\"" + Base64.getEncoder().encodeToString(body.getBytes(StandardCharsets.UTF_8)) + "\"", dead.value());
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM COUPON_USE WHERE code LIKE CONCAT(?, '%')", tid));
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }
}
