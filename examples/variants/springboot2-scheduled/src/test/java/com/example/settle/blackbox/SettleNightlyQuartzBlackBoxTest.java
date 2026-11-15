package com.example.settle.blackbox;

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
 * Quartz Job settle.nightly(NightlyReportJob) 블랙박스 테스트 (bbtg generate-scheduled-tests).
 * batch-map: trigger=quartz.jdbc(cron ${app.quartz.cron}), paths=[inject, property, jdbc_nudge], quartz.trigger_key=settle.nightlyTrigger,
 * table_prefix=QRTZ_. 주입 경로는 "quartz:settle.nightly"(triggerJob), 프로퍼티 경로는 ${FIRE_CRON_QUARTZ}.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleNightlyQuartzBlackBoxTest {
    private static final String TARGET = "quartz:settle.nightly";
    private static final String PREFIX = "QRTZ_";
    private static final String TRIGGER_STATES = "SELECT CONCAT(TRIGGER_NAME,':',TRIGGER_STATE) FROM " + PREFIX + "TRIGGERS ORDER BY TRIGGER_NAME";

    @Test
    void quartzHappyPath_nightly_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'nightly' AND body = 'ok'"));
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT"));
            assertEquals(J8.listOf("nightlyTrigger:WAITING", "pingTrigger:WAITING"), s.db().strings(TRIGGER_STATES));   // 일시정지한 트리거 복원
        }
    }

    @Test
    void triggerStateRestored_nightly() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            // 빈 스키마에는 트리거 행이 없다 — 1회 호출로 job store 를 채운 뒤 스냅샷을 찍는다 (plan-tests note)
            InvokeLauncher.Result first = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(first.invoke().ok(), first.stderr());
            String before = String.join(",", s.db().strings(TRIGGER_STATES));
            assertEquals("nightlyTrigger:WAITING,pingTrigger:WAITING", before);
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(before, String.join(",", s.db().strings(TRIGGER_STATES)));
            assertEquals(2, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'nightly'"));                  // 호출 1회당 1행
        }
    }

    @Test
    void quartzHappyPath_nightly_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            try (ScheduledLauncher app = ScheduledLauncher.start(tid, "settle-nightly",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(),
                            "--app.quartz.cron=${FIRE_CRON_QUARTZ}",
                            "--spring.batch.job.enabled=false",
                            "--app.rate.delay=PT24H",
                            "--app.rate.initial=PT24H",
                            "--app.report.cron=-",
                            "--app.settle.cron=-"),
                    Duration.ofSeconds(10))) {
                app.awaitDb(s.db(), "SELECT COUNT(*) FROM REPORT WHERE kind = 'nightly'", 1, Duration.ofSeconds(60));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'mail'"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));
            }
        }
    }

    /** best-effort(Should): 대상 자신의 cron 키를 먼 미래(2099)로 덮어(SKILL 규칙 9 — ${FIRE_CRON_QUARTZ} 키라 테스트 값이 이긴다) NEXT_FIRE_TIME 을 now 로 당겨 발화시킨다.
     *  E2E-S5 가 5회 반복으로 flake 율을 잰다. QuartzMeta 인자는 트리거 키(batch-map quartz.trigger_key). */
    @Test
    @Tag("nudge")
    @Tag("diagnostic")
    void quartzJdbcNudge_nightly() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            try (ScheduledLauncher app = ScheduledLauncher.start(tid, "settle-nightly",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(),
                            "--app.quartz.cron=0 0 0 1 1 ? 2099",
                            "--spring.quartz.properties.org.quartz.scheduler.idleWaitTime=1000"),
                    Duration.ofSeconds(10))) {
                QuartzMeta.awaitTriggerRow(s.db(), PREFIX, "settle.nightlyTrigger", Duration.ofSeconds(60));
                assertEquals(1, QuartzMeta.nudgeTrigger(s.db(), PREFIX, "settle.nightlyTrigger"));
                app.awaitDb(s.db(), "SELECT COUNT(*) FROM REPORT WHERE kind = 'nightly'", 1, Duration.ofSeconds(60));
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT"));
            }
        }
    }

    @Test
    void noInterference_nightly() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));          // PENDING 3건 = settleDaily 가 돌면 정산될 행
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'nightly'"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM RATE_CACHE"));                                  // health.ping(같은 스케줄러) · RateRefresher#refresh 미실행
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT WHERE kind = 'mail'"));                   // ReportMailer#sendAsync 미실행
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));                                  // SettleScheduler#settleDaily 미실행
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
        }
    }
}
