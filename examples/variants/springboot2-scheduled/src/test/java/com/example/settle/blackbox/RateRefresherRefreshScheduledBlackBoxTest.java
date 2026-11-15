package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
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
 * RateRefresher#refresh 블랙박스 테스트 (bbtg generate-scheduled-tests).
 * batch-map: trigger=scheduled.externalized(fixedDelay ${app.rate.delay}, initialDelay ${app.rate.initial}) → 결정표 (a):
 * initialDelay = allowance(${FIRE_INITIAL_DELAY}), delay = PT1H. external_isolation=url_prefix(settlement.rate-url) →
 * 실행 인자 --settlement.rate-url=http://wiremock:8080/t/&lt;tid&gt;, 스텁은 /t/${TID}/ 프리픽스.
 * noTarget 은 만들지 않는다 — 대상이 읽는 테이블이 없다(RATE_CACHE insert 전용, plan-tests 계획에 없음).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class RateRefresherRefreshScheduledBlackBoxTest {
    private static final String TARGET = "com.example.settle.schedule.RateRefresher#refresh";

    @Test
    void happyPath_refresh_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            String stubId = WireMockStubs.register(Db.resource("wiremock/rate-refresher-refresh-rate-success.json").replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                        J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(), "--settlement.rate-url=http://wiremock:8080/t/" + tid),
                        Duration.ofMinutes(2));
                assertTrue(r.invoke().ok(), r.stderr());
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));
                assertEquals(new BigDecimal("1350.0000"), s.db().decimal("SELECT rate FROM RATE_CACHE WHERE currency = 'USD'"));
                WireMockStubs.verifyCount(1, "/t/" + tid + "/rates/USD");
            } finally {
                WireMockStubs.remove(stubId);
            }
        }
    }

    @Test
    void happyPath_refresh_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            String stubId = WireMockStubs.register(Db.resource("wiremock/rate-refresher-refresh-rate-success.json").replace("${TID}", tid));
            try {
                try (ScheduledLauncher app = ScheduledLauncher.start(tid, "rate-refresher-refresh",
                        J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(),
                                "--app.rate.delay=PT1H",
                                "--app.rate.initial=${FIRE_INITIAL_DELAY}",
                                "--spring.batch.job.enabled=false",
                                "--app.report.cron=-",
                                "--app.settle.cron=-",
                                "--spring.quartz.auto-startup=false",
                                "--settlement.rate-url=http://wiremock:8080/t/" + tid),
                        Duration.ofSeconds(10))) {
                    app.awaitDb(s.db(), "SELECT COUNT(*) FROM RATE_CACHE WHERE currency = 'USD'", 1, Duration.ofSeconds(60));
                    assertEquals(new BigDecimal("1350.0000"), s.db().decimal("SELECT rate FROM RATE_CACHE WHERE currency = 'USD'"));
                    WireMockStubs.verifyCount(1, "/t/" + tid + "/rates/USD");                                  // delay=PT1H — 관측 창 안 재발화 없음
                }
            } finally {
                WireMockStubs.remove(stubId);
            }
        }
    }

    @Test
    void errorPath_refresh_rate() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            String stubId = WireMockStubs.register(Db.resource("wiremock/rate-refresher-refresh-rate-unavailable.json").replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                        J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(), "--settlement.rate-url=http://wiremock:8080/t/" + tid),
                        Duration.ofMinutes(2));
                assertTrue(r.invoke().error(), r.stdout());
                assertEquals("com.example.settle.external.RateUnavailableException", r.invoke().exceptionFqn());
                assertEquals(1, r.exitCode());
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));
                WireMockStubs.verifyCount(1, "/t/" + tid + "/rates/USD");
            } finally {
                WireMockStubs.remove(stubId);
            }
        }
    }

    @Test
    void noInterference_refresh() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));          // PENDING 3건 = settleDaily 가 돌면 정산될 행
            String stubId = WireMockStubs.register(Db.resource("wiremock/rate-refresher-refresh-rate-success.json").replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                        J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(), "--settlement.rate-url=http://wiremock:8080/t/" + tid),
                        Duration.ofMinutes(2));
                assertTrue(r.invoke().ok(), r.stderr());
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE WHERE currency = 'PING'"));        // health.ping 미실행
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));                              // SettleScheduler#settleDaily 미실행
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT"));                                  // ReportMailer#sendAsync · settle.nightly 미실행
            } finally {
                WireMockStubs.remove(stubId);
            }
        }
    }
}
