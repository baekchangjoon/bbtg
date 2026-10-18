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
 * OutboxPublisher#publishPending 블랙박스 테스트 (bbtg generate-scheduled-tests — 2차 진입점, §scheduledPublish).
 * batch-map: trigger=scheduled.externalized(app.outbox.cron), paths=[inject, property], isolation=db_per_test(TestSchema).
 * find-external-calls event_publish: KafkaTemplate.send("outbox-events") → scheduledPublish_publishPending (KafkaProbe 로 페이로드 관측).
 * run-scheduled-job 이 test.scheduled.extra-args 로 리스너 자동 기동을 끄므로(REQ-253c) 이 SUT 는 공유 SUT 의 경쟁 소비자가 아니다.
 * 주입 경로가 기본, 프로퍼티 경로는 best-effort (allowance 리터럴 10초 = scheduled-startup.json recommended_allowance_seconds).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class OutboxPublisherPublishScheduledBlackBoxTest {
    private static final String TARGET = "com.example.order.schedule.OutboxPublisher#publishPending";
    private static final String SETUP = "sql/outbox-publisher-publish-pending-setup.sql";

    @Test
    void happyPath_publishPending_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile(SETUP, Map.of("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM OUTBOX WHERE status = 'NEW'"));
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM OUTBOX WHERE status = 'SENT'"));
        }
    }

    @Test
    void happyPath_publishPending_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile(SETUP, Map.of("TID", tid));
            try (ScheduledLauncher app = ScheduledLauncher.start(tid, "outbox-publisher-publish-pending",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl(),
                            "--app.outbox.cron=${FIRE_CRON}",
                            "--spring.batch.job.enabled=false",
                            "--spring.quartz.auto-startup=false"),
                    Duration.ofSeconds(10))) {
                app.awaitDb(s.db(), "SELECT COUNT(*) FROM OUTBOX WHERE status = 'SENT'", 3, Duration.ofSeconds(60));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM OUTBOX WHERE status = 'NEW'"));
            }
        }
    }

    @Test
    void noTarget_publishPending() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/outbox-publisher-publish-pending-setup-no-target.sql", Map.of("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM OUTBOX"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM OUTBOX WHERE status = 'SENT'"));
        }
    }

    @Test
    void scheduledPublish_publishPending() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             KafkaProbe kafka = KafkaProbe.open(tid)) {
            s.db().executeFile(SETUP, Map.of("TID", tid));
            try (KafkaProbe.Subscription out = kafka.subscribe("outbox-events")) {           // 호출 전에 구독 (SB5)
                InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                        List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
                assertTrue(r.invoke().ok(), r.stderr());
                KafkaProbe.Rec first = out.awaitRecord(x -> (tid + "-1").equals(x.key()), Duration.ofSeconds(30));
                assertEquals("{\"orderId\":\"" + tid + "-1\",\"amount\":100.00}", first.value());
                KafkaProbe.Rec second = out.awaitRecord(x -> (tid + "-2").equals(x.key()), Duration.ofSeconds(30));
                assertEquals("{\"orderId\":\"" + tid + "-2\",\"amount\":250.50}", second.value());
                assertEquals(2, out.recordsWithTid(Duration.ofSeconds(2)).size());              // SENT 였던 -9 는 발행하지 않는다
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM OUTBOX WHERE status = 'NEW'"));
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM OUTBOX WHERE status = 'SENT'"));
            }
        }
    }
}
