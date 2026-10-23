package com.example.exec.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * com.example.exec.PollService#start@1 (F7 Boot, ScheduledExecutorService fixed delay, 첫 지연·주기 = @Value app.poll.*) — 재정의로 첫 실행을 당긴다.
 * Boot SUT 는 샌드박스 밖이라 partner.base-url 을 테스트가 /t/<tid> 로 넘긴다(R-F3).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class PollServiceStartScheduledBlackBoxTest {
    private static final String ENTRY = "poll-service-start";                                      // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("poll_log", null);

    @Test
    void executorProperty_poll() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM poll_log");
        String stubId = WireMockStubs.register("{\"request\":{\"method\":\"POST\",\"urlPath\":\"/t/" + tid + "/poll\"},\"response\":{\"status\":200}}");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--app.poll.initial-ms=0", "--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false",   // = expected.override_args
                            "--partner.base-url=http://wiremock:8080/t/" + tid))) {                    // R-F3: 대상 effects.url_properties
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "poll_log 증가분");
                sut.assertFiredWithin(sut.startedAt().toEpochMilli() + 0, sut.readyAt().toEpochMilli() + 0 + 300_000);   // 재정의 지연 0, 주기 600000ms(기본)의 50%
                long deadline = System.currentTimeMillis() + 10_000;                             // partner 호출은 poll_log INSERT 뒤에 나간다
                while (WireMockStubs.count("POST", "/t/" + tid + "/poll") < 1 && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                }
                assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/poll") >= 1, "override not effective: partner 호출이 테스트 접두 /t/<tid>/ 로 들어오지 않음");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM poll_log WHERE created_at IS NOT NULL") >= 1, "poll_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.exec.AuditTimer#init@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_log"), "com.example.exec.ReportScheduler#register@1 무력화");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM poll_log"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void periodShrink_poll() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM poll_log");
        String stubId = WireMockStubs.register("{\"request\":{\"method\":\"POST\",\"urlPath\":\"/t/" + tid + "/poll\"},\"response\":{\"status\":200}}");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--app.poll.initial-ms=0", "--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false",
                            "--app.poll.period-ms=7500",                                                  // = expected.override_args
                            "--partner.base-url=http://wiremock:8080/t/" + tid))) {                    // R-F3
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 2, "poll_log 증가분 (주기 7500ms 로 두 번)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM poll_log") >= 2, "poll_log 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.exec.AuditTimer#init@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_log"), "com.example.exec.ReportScheduler#register@1 무력화");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM poll_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
