package com.example.resident.blackbox;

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

/** OutboxPoller(F6a, 초기화 메서드 + executor 루프) — 대상 = outbox status='SENT' UPDATE, 외부 partner 호출은 /t/<tid>/ 로만. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class OutboxPollerStartScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("outbox", "status = 'SENT'");

    @Test
    void happyPath_start_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaSent = Db.count("SELECT COUNT(*) FROM outbox WHERE status = 'SENT'");
        String stubId = WireMockStubs.register(SchemaDb.resource("wiremock/outbox-poller-start-notify-ok.json").replace("${TID}", tid));
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/outbox-poller-start-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "outbox-poller-start", schema, TARGET,
                    List.of("--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "SENT 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM outbox WHERE status = 'SENT' AND sent_at IS NOT NULL") >= 1, "sent_at 기록");
            }
            assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/notify") >= 1, "override not effective: 외부 호출이 테스트 접두 /t/<tid>/ 로 들어오지 않음");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaSent, Db.count("SELECT COUNT(*) FROM outbox WHERE status = 'SENT'"), "override not effective: 기본 스키마 행 수 변화");
    }
}
