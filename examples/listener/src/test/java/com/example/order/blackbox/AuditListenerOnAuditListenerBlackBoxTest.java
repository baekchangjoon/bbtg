package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * AuditListener#onAudit 블랙박스 테스트 (bbtg generate-listener-tests).
 * batch-map: broker=kafka, destination=audit(하드코딩), group=audit-svc, 집계(AUDIT_COUNTER.total = total + 1)
 * → correlation=none + 목적지 하드코딩 → isolation=serialized (공유 SUT, listener:audit READ_WRITE 로 직렬화, 기준선 차분 단언).
 * 계획(test-plan): serializedDelta, poisonMessage. 각 케이스를 메시지 1건/여러 건 변형으로 둘씩 둔다
 * (E2E-L8: 같은 목적지 테스트 4개의 실행 구간이 WRITE 락으로 겹치지 않음을 run record 로 확인).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:audit", mode = ResourceAccessMode.READ_WRITE)
class AuditListenerOnAuditListenerBlackBoxTest {

    private static final String STEM = "audit-listener-on-audit";
    private static final String TOTAL = "SELECT total FROM AUDIT_COUNTER WHERE id = 1";

    @Test
    void serializedDelta_onAudit() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            long before = ListenerEnv.sharedDb().count(TOTAL);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid, """
                {"actor":"%s","action":"login"}""".formatted(tid), Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            long after = ListenerEnv.sharedDb().count(TOTAL);
            assertEquals(1, after - before);
        }
    }

    @Test
    void serializedDelta_onAudit_threeEvents() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            long before = ListenerEnv.sharedDb().count(TOTAL);
            kafka.send(ListenerEnv.destination(STEM), tid, "{\"actor\":\"" + tid + "\",\"action\":\"login\"}", Map.of());
            kafka.send(ListenerEnv.destination(STEM), tid, "{\"actor\":\"" + tid + "\",\"action\":\"view\"}", Map.of());
            KafkaProbe.Sent last = kafka.send(ListenerEnv.destination(STEM), tid, "{\"actor\":\"" + tid + "\",\"action\":\"logout\"}", Map.of());
            kafka.awaitProcessed(last, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            long after = ListenerEnv.sharedDb().count(TOTAL);
            assertEquals(3, after - before);
        }
    }

    @Test
    void poisonMessage_onAudit() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("audit.DLT")) {                     // 발행 전에 구독
            long before = ListenerEnv.sharedDb().count(TOTAL);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid, "not-json-" + tid, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));      // LB5: 부정 단언 전 장벽
            long after = ListenerEnv.sharedDb().count(TOTAL);
            assertEquals(0, after - before);
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertEquals("not-json-" + tid, dead.value());
        }
    }

    @Test
    void poisonMessage_onAudit_thenValid() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("audit.DLT")) {
            long before = ListenerEnv.sharedDb().count(TOTAL);
            kafka.send(ListenerEnv.destination(STEM), tid, "not-json-" + tid, Map.of());
            KafkaProbe.Sent valid = kafka.send(ListenerEnv.destination(STEM), tid, "{\"actor\":\"" + tid + "\",\"action\":\"after-poison\"}", Map.of());
            kafka.awaitProcessed(valid, ListenerEnv.group(STEM), Duration.ofSeconds(30));     // 독성 메시지 뒤 레코드도 처리된다 (컨슈머 정체 없음)
            long after = ListenerEnv.sharedDb().count(TOTAL);
            assertEquals(1, after - before);
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertEquals("not-json-" + tid, dead.value());
        }
    }
}
