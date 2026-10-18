package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class JobrunrSettleDailyDbJobBlackBoxTest {

    private static final String STEM = "jobrunr-settle-daily";

    @Test
    void success_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-settle-daily-setup.sql", Map.of("TID", tid));          // DB4: 기동 전 setup
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(40))) {
                DbJobEnv.Handle h = app.trigger();                                                  // SCHEDULED 행 대기 → 주차 → nudge
                DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));
                assertTrue(c.succeeded(), c.toString());
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            }
        }
    }

    @Test
    void noTarget_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(40))) {
            DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));   // DB3: 부정 단언 전 장벽
            assertTrue(c.succeeded(), c.toString());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }
}
