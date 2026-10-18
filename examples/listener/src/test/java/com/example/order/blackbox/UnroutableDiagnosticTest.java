package com.example.order.blackbox;

import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * RabbitMQ 미라우팅 발행 진단 (E2E-L18, REQ-222b — 수작성 진단, SKILL 생성 대상 아님. --include-tags diagnostic 일 때만 실행).
 * 존재하지 않는 routing key 로 inventory exchange 에 발행하면 mandatory + ReturnListener 로 publish 자체가
 * AssertionError("unroutable: …") 를 던져야 한다 — 장벽·DB 단언에 도달하기 전에 실패해 "처리 안 됨" 으로 오판하지 않는다.
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class UnroutableDiagnosticTest {

    private static final String STEM = "inventory-listener-on-stock";

    @Test
    void publish_unroutableKey_failsBeforeBarrier() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (RabbitProbe rabbit = RabbitProbe.open(tid)) {
            RabbitProbe.Route in = RabbitProbe.route(STEM, "input");
            RabbitProbe.Route wrong = new RabbitProbe.Route(in.vhost(), in.exchange(), in.exchangeType(), "no.such.key." + tid, in.queue(), Map.of());
            AssertionError e = assertThrows(AssertionError.class, () -> rabbit.publish(wrong, """
                {"sku":"%s-1","qty":1}""".formatted(tid), Map.of()));
            System.out.println("UNROUTABLE_DIAGNOSTIC " + e.getMessage());
            assertTrue(e.getMessage().startsWith("unroutable:"), e.getMessage());
            assertTrue(e.getMessage().contains("no.such.key." + tid), e.getMessage());
        }
    }
}
