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
 * SettleScheduler#settleDaily lock 모드 블랙박스 테스트 (bbtg generate-scheduled-tests 생성 규칙 13).
 * batch-map: `inspect-batch --scheduled … --isolation lock` (isolation.mode=lock) — TestSchema 를 쓰지 않고 1차 static Db(test.db.url)로
 * compose 기본 스키마(settledb)에 접근한다. 앱도 compose 기본 SPRING_DATASOURCE_URL 을 쓴다(datasource 인자 없음).
 * 공유 스키마이므로 접근 테이블마다 READ_WRITE 락으로 직렬화하고, 행은 ${TID} 접두로 구분해 finally 에서 지운다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:SETTLEMENT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ_WRITE)
class SettleSchedulerSettleDailyLockModeScheduledBlackBoxTest {
    private static final String TARGET = "com.example.settle.schedule.SettleScheduler#settleDaily";

    private static void cleanup(String tid) throws Exception {
        Db.execute(Db.resource("sql/settle-scheduler-settle-daily-lock-teardown.sql"), J8.mapOf("TID", tid));
    }

    @Test
    void happyPath_settleDaily_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try {
            Db.execute(Db.resource("sql/settle-scheduler-settle-daily-setup.sql"), J8.mapOf("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET, J8.listOf(), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(3, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE order_id LIKE ? AND status = 'DONE'", tid + "-%"));
            assertEquals(new BigDecimal("13500.00"), Db.decimal("SELECT amount_krw FROM SETTLEMENT WHERE order_id = ?", tid + "-1"));
            assertEquals(0, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE order_id = ?", tid + "-9"));
            assertEquals(0, Db.count("SELECT COUNT(*) FROM ORDERS WHERE order_id LIKE ? AND status = 'PENDING'", tid + "-%"));
        } finally {
            cleanup(tid);
        }
    }

    @Test
    void happyPath_settleDaily_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try {
            Db.execute(Db.resource("sql/settle-scheduler-settle-daily-setup.sql"), J8.mapOf("TID", tid));
            try (ScheduledLauncher app = ScheduledLauncher.start(tid, "settle-scheduler-settle-daily",
                    J8.listOf("--app.settle.cron=${FIRE_CRON}",
                            "--spring.batch.job.enabled=false",
                            "--app.rate.delay=PT24H",
                            "--app.rate.initial=PT24H",
                            "--app.report.cron=-",
                            "--spring.quartz.auto-startup=false"),
                    Duration.ofSeconds(10))) {
                // awaitDb 는 SchemaDb 를 받는다 — lock 모드는 기본 스키마(test.db.url) 위의 SchemaDb 를 쓴다. tid 는 영숫자라 SQL 에 그대로 넣는다
                SchemaDb base = new SchemaDb(System.getProperty("test.db.url"), System.getProperty("test.db.user"), System.getProperty("test.db.password", System.getenv("BBTG_DB_PASSWORD")));
                app.awaitDb(base, "SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE' AND order_id LIKE '" + tid + "-%'", 3, Duration.ofSeconds(60));
                assertEquals(1, Db.count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT WHERE order_id LIKE ?", tid + "-%"));
                assertEquals(0, Db.count("SELECT COUNT(*) FROM ORDERS WHERE order_id LIKE ? AND status = 'PENDING'", tid + "-%"));
            }
        } finally {
            cleanup(tid);
        }
    }

    @Test
    void noTarget_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try {
            Db.execute(Db.resource("sql/settle-scheduler-settle-daily-setup-no-target.sql"), J8.mapOf("TID", tid));
            long settledBefore = Db.count("SELECT COUNT(*) FROM SETTLEMENT");
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET, J8.listOf(), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(settledBefore, Db.count("SELECT COUNT(*) FROM SETTLEMENT"));
            assertEquals(2, Db.count("SELECT COUNT(*) FROM ORDERS WHERE order_id LIKE ? AND processed_at IS NULL", tid + "-%"));
        } finally {
            cleanup(tid);
        }
    }

    @Test
    void noInterference_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try {
            Db.execute(Db.resource("sql/settle-scheduler-settle-daily-setup.sql"), J8.mapOf("TID", tid));
            long rateBefore = Db.count("SELECT COUNT(*) FROM RATE_CACHE");                                      // 공유 스키마 — 절대 0 이 아니라 호출 전후 불변
            long reportBefore = Db.count("SELECT COUNT(*) FROM REPORT");
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET, J8.listOf(), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(3, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE order_id LIKE ? AND status = 'DONE'", tid + "-%"));
            assertEquals(rateBefore, Db.count("SELECT COUNT(*) FROM RATE_CACHE"));                               // RateRefresher#refresh · health.ping 미실행
            assertEquals(reportBefore, Db.count("SELECT COUNT(*) FROM REPORT"));                                 // ReportMailer#sendAsync · settle.nightly 미실행
        } finally {
            cleanup(tid);
        }
    }

    @Test
    void lockHeld_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try {
            Db.update("DELETE FROM shedlock WHERE name = 'settleDaily'");                                       // 공유 스키마: 이전 실행이 남긴 해제된 락 행
            Db.update("INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('settleDaily', UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE, UTC_TIMESTAMP(3), 'other-node')");
            Db.execute(Db.resource("sql/settle-scheduler-settle-daily-setup.sql"), J8.mapOf("TID", tid));
            String lockedAtBefore = Db.string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'");
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET, J8.listOf(), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(lockedAtBefore, Db.string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'"));
            assertEquals("other-node", Db.string("SELECT locked_by FROM shedlock WHERE name = 'settleDaily'"));
            assertEquals(3, Db.count("SELECT COUNT(*) FROM ORDERS WHERE order_id LIKE ? AND status = 'PENDING'", tid + "-%"));
            assertEquals(0, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE order_id LIKE ?", tid + "-%"));
        } finally {
            Db.update("DELETE FROM shedlock WHERE name = 'settleDaily' AND locked_by = 'other-node'");
            cleanup(tid);
        }
    }
}
