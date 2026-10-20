package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * jobrunr:settle-daily — 외부화 cron(@Recurring cron="${app.jobs.settle-cron}") recurring.
 * batch-map: isolation.mode=isolated_instance(테스트별 SUT + 테스트별 스키마), trigger.path=db, trigger.mode=nudge.
 * 비대상 heartbeat(하드코딩 interval PT30S)은 기동 후 주차된다 — 주기(30초) 이상 관측한 뒤 HEARTBEAT 0행을 단언한다(REQ-372a).
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class JobrunrSettleDailyDbJobBlackBoxTest {

    private static final String STEM = "jobrunr-settle-daily";

    /** 비대상 heartbeat 의 주기(30초)를 넘기는 관측 창 — 인스턴스 기동 시각부터 잰다. */
    private static final Duration OBSERVATION = Duration.ofSeconds(35);

    @Test
    void success_jobrunrSettleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-settle-daily-setup.sql", Map.of("TID", tid));                // DB4: 기동 전 setup
            Instant startedAt = Instant.now();
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                holdUntil(startedAt.plus(OBSERVATION));                                                  // 주차 뒤 관측 창(완료 시 nonTargetActivity 사후 검사가 이 구간을 덮는다)
                DbJobEnv.Handle h = app.trigger();                                                       // SCHEDULED 행 대기 → 원래 scheduledAt 가드 → nudge
                DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));
                assertTrue(c.succeeded(), c.toString());
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE req_id LIKE ? AND status = 'DONE'", tid + "-r%"));
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE id = ? AND req_id = ?", "S-" + tid + "-r1", tid + "-r1"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLE_REQ WHERE status = 'PENDING'"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE req_id = ?", tid + "-r9"), "이미 DONE 인 요청은 정산하지 않는다");
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM HEARTBEAT"), "비대상 heartbeat 이 주차 뒤 실행됨");
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG"), "비대상 chain-kickoff 이 주차 뒤 실행됨");
            }
        }
    }

    @Test
    void noTarget_jobrunrSettleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-settle-daily-setup-no-target.sql", Map.of("TID", tid));      // PENDING 0행
            Instant startedAt = Instant.now();
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                holdUntil(startedAt.plus(OBSERVATION));
                DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));       // DB3: 부정 단언 전 완료 장벽
                assertTrue(c.succeeded(), c.toString());
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM SETTLE_REQ WHERE id = ? AND status = 'DONE'", tid + "-r9"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM HEARTBEAT"), "비대상 heartbeat 이 주차 뒤 실행됨");
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG"), "비대상 chain-kickoff 이 주차 뒤 실행됨");
            }
        }
    }

    private static void holdUntil(Instant until) throws InterruptedException {
        long ms = Duration.between(Instant.now(), until).toMillis();
        if (ms > 0) Thread.sleep(ms);
    }
}
