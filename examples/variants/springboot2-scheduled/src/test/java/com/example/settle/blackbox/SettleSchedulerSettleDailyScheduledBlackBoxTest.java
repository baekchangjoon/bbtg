package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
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
 * SettleScheduler#settleDaily 블랙박스 테스트 (bbtg generate-scheduled-tests).
 * batch-map: trigger=scheduled.externalized(app.settle.cron), paths=[inject, property], shedlock=settleDaily(using_db_time=false),
 * isolation=db_per_test(TestSchema), coexisting 외부화 작업(RateRefresher·ReportMailer·settle.nightly) → noInterference.
 * 주입 경로가 기본, 프로퍼티 경로는 best-effort (allowance 리터럴 10초 = scheduled-startup.json recommended_allowance_seconds).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleSchedulerSettleDailyScheduledBlackBoxTest {
    private static final String TARGET = "com.example.settle.schedule.SettleScheduler#settleDaily";

    @Test
    void happyPath_settleDaily_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            assertEquals(new BigDecimal("13500.00"), s.db().decimal("SELECT amount_krw FROM SETTLEMENT WHERE order_id = ?", tid + "-1"));
            assertEquals(new BigDecimal("27675.00"), s.db().decimal("SELECT amount_krw FROM SETTLEMENT WHERE order_id = ?", tid + "-2"));
            assertEquals(new BigDecimal("1660.50"), s.db().decimal("SELECT amount_krw FROM SETTLEMENT WHERE order_id = ?", tid + "-3"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE order_id = ?", tid + "-9"));     // DONE 주문은 대상 아님
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'DONE' AND processed_at IS NOT NULL"));
            assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));               // 1회 실행 흔적
        }
    }

    @Test
    void happyPath_settleDaily_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
            String stubId = WireMockStubs.register(Db.resource("wiremock/rate-refresher-refresh-rate-success.json").replace("${TID}", tid));
            try {
                try (ScheduledLauncher app = ScheduledLauncher.start(tid, "settle-scheduler-settle-daily",
                        J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(),
                                "--app.settle.cron=${FIRE_CRON}",
                                "--spring.batch.job.enabled=false",
                                "--app.rate.delay=PT24H",
                                "--app.rate.initial=PT24H",
                                "--app.report.cron=-",
                                "--spring.quartz.auto-startup=false",
                                "--settlement.rate-url=http://wiremock:8080/t/" + tid),          // 동거 refresh 가 돌면 RATE_CACHE 에 쓰게 해 무간섭을 관측 가능하게
                        Duration.ofSeconds(10))) {
                    app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'", 3, Duration.ofSeconds(60));
                    assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));
                    assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
                    assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));
                    assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT"));
                }
            } finally {
                WireMockStubs.remove(stubId);
            }
        }
    }

    @Test
    void noTarget_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup-no-target.sql", J8.mapOf("TID", tid));   // 대상(PENDING) 0행
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'EXPIRED' AND processed_at IS NULL"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'DONE' AND processed_at IS NULL"));
        }
    }

    @Test
    void lockHeld_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().execute("INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('settleDaily', UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE, UTC_TIMESTAMP(3), 'other-node')");
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
            String lockedAtBefore = s.db().string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'");
            String lockUntilBefore = s.db().string("SELECT lock_until FROM shedlock WHERE name = 'settleDaily'");
            assertNotNull(lockedAtBefore);
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());                                                           // skip 은 예외가 아니다 — 보조 단언
            assertEquals(lockedAtBefore, s.db().string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'"));
            assertEquals(lockUntilBefore, s.db().string("SELECT lock_until FROM shedlock WHERE name = 'settleDaily'"));
            assertEquals("other-node", s.db().string("SELECT locked_by FROM shedlock WHERE name = 'settleDaily'"));
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }

    /** B6 뮤테이션 게이트 보강(M03 @Transactional 제거 생존): 두 번째 주문 INSERT 가 범위 초과로 실패하면 첫 주문 처리까지 롤백돼야 한다. */
    @Test
    void errorPath_settleDaily_overflowRollsBack() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup-overflow.sql", J8.mapOf("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().error(), r.stdout());
            assertEquals("org.springframework.dao.DataIntegrityViolationException", r.invoke().exceptionFqn());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));                                  // '-1' 정산 INSERT 도 롤백
            assertEquals(2, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING' AND processed_at IS NULL"));
        }
    }

    @Test
    void noInterference_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
            String stubId = WireMockStubs.register(Db.resource("wiremock/rate-refresher-refresh-rate-success.json").replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                        J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(), "--settlement.rate-url=http://wiremock:8080/t/" + tid),
                        Duration.ofMinutes(2));
                assertTrue(r.invoke().ok(), r.stderr());
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));                                // RateRefresher#refresh · health.ping 미실행
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT"));                                    // ReportMailer#sendAsync · settle.nightly 미실행
                WireMockStubs.verifyCount(0, "/t/" + tid + "/rates/USD");
            } finally {
                WireMockStubs.remove(stubId);
            }
        }
    }
}
