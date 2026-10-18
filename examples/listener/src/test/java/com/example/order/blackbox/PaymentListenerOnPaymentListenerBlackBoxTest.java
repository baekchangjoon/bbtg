package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * PaymentListener#onPayment 블랙박스 테스트 (bbtg generate-listener-tests).
 * batch-map: broker=kafka, destination=payments(하드코딩), group=payment-svc(latest), JSON + ErrorHandlingDeserializer,
 * DefaultErrorHandler(FixedBackOff 200ms×2 → max_attempts=3, DLT payments.DLT), reply=payment-results(@SendTo),
 * external_calls=[partner] (external_isolation=url_prefix app.partner.base-url → compose 가 http://wiremock:8080 으로 둔다;
 * PartnerClient 는 paymentId 의 tid 부분으로 /t/{tid}/approve 를 부르므로 스텁이 tid 범위다),
 * correlation=payload_field(paymentId → PAYMENT.payment_id), completion=offset_commit, isolation=shared_correlated.
 * 계획(test-plan): happyPath, poisonMessage, retryThenDlt_partner, retryRecovers_partner, reply.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:payments", mode = ResourceAccessMode.READ)
class PaymentListenerOnPaymentListenerBlackBoxTest {

    private static final String STEM = "payment-listener-on-payment";
    private static final String TEARDOWN = "sql/payment-listener-on-payment-teardown.sql";

    private static List<String> stubs(String tid, String... resources) throws Exception {
        List<String> ids = new ArrayList<>();
        for (String r : resources) ids.add(WireMockStubs.register(Db.resource(r).replace("${TID}", tid)));
        return ids;
    }

    private static void removeStubs(List<String> ids) throws Exception {
        for (String id : ids) WireMockStubs.remove(id);
    }

    @Test
    void happyPath_onPayment() throws Exception {
        String tid = BatchLauncher.nextTid();
        List<String> ids = stubs(tid, "wiremock/payment-listener-on-payment-partner-success.json");
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"paymentId":"%s-1","amount":5000.00}""".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM PAYMENT WHERE payment_id = ? AND status = 'APPROVED' AND partner_ref = ?", tid + "-1", "REF-" + tid));
            assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/approve"));
        } finally {
            removeStubs(ids);
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void poisonMessage_onPayment() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("payments.DLT")) {                  // 발행 전에 구독
            String body = "garbage-%s-1".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM PAYMENT WHERE payment_id LIKE CONCAT(?, '%')", tid));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertEquals(body, dead.value());
            assertEquals(0, WireMockStubs.count("POST", "/t/" + tid + "/approve"));          // 역직렬화 실패 — 파트너 호출 없음
        } finally {
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void retryThenDlt_onPayment_partner() throws Exception {
        String tid = BatchLauncher.nextTid();
        List<String> ids = stubs(tid, "wiremock/payment-listener-on-payment-partner-unavailable.json");
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("payments.DLT")) {
            String body = """
                {"paymentId":"%s-1","amount":7000.00}""".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));      // 3회 시도 → DLT 발행 → 커밋
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM PAYMENT WHERE payment_id = ?", tid + "-1"));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertTrue(dead.value().contains(tid + "-1"), dead.value());
            assertEquals(3, WireMockStubs.count("POST", "/t/" + tid + "/approve"));          // max_attempts = 3
        } finally {
            removeStubs(ids);
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void retryRecovers_onPayment_partner() throws Exception {
        String tid = BatchLauncher.nextTid();
        List<String> ids = stubs(tid, "wiremock/payment-listener-on-payment-partner-flaky-first.json",
                "wiremock/payment-listener-on-payment-partner-flaky-then.json");
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = """
                {"paymentId":"%s-1","amount":3000.00}""".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM PAYMENT WHERE payment_id = ? AND status = 'APPROVED' AND partner_ref = ?", tid + "-1", "REF-" + tid));
            assertEquals(2, WireMockStubs.count("POST", "/t/" + tid + "/approve"));          // 1회 503 후 200
        } finally {
            removeStubs(ids);
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }

    @Test
    void reply_onPayment() throws Exception {
        String tid = BatchLauncher.nextTid();
        List<String> ids = stubs(tid, "wiremock/payment-listener-on-payment-partner-success.json");
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription reply = kafka.subscribe("payment-results")) {              // 회신 구독은 발행 전에
            String body = """
                {"paymentId":"%s-1","amount":5000.00}""".formatted(tid);
            kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            KafkaProbe.Rec rec = reply.awaitRecord(r -> r.value() != null && r.value().contains(tid + "-1"), Duration.ofSeconds(30));
            assertTrue(rec.value().contains("\"paymentId\":\"" + tid + "-1\""), rec.value());
            assertTrue(rec.value().contains("\"status\":\"APPROVED\""), rec.value());
            assertTrue(rec.value().contains("\"ref\":\"REF-" + tid + "\""), rec.value());
            assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM PAYMENT WHERE payment_id = ?", tid + "-1"));
        } finally {
            removeStubs(ids);
            ListenerEnv.sharedDb().executeFile(TEARDOWN, Map.of("TID", tid));
        }
    }
}
