package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * dbscheduler:purge-expired — 하드코딩 Schedules.daily(04:00) recurring. batch-map: isolation.mode=isolated_instance, trigger.mode=nudge.
 * 완료 뒤 DbJobEnv 가 대상 행을 far_future 로 다시 주차한다(parkTarget). 완료 결과 행(completionProbe)의 execution_time 으로
 * 재주차를 양성 단언하고, 3 × 3초 동안 last_success 가 다시 바뀌지 않음을 관찰한다(REQ-373c·d).
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class DbschedulerPurgeExpiredDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-purge-expired";

    /** batch-map meta.far_future (프로브 실측 time_type=datetime → TIMESTAMP '2099-01-01 00:00:00', UTC). */
    private static final Instant FAR_FUTURE = Instant.parse("2099-01-01T00:00:00Z");

    @Test
    void success_dbschedulerPurgeExpired() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/dbscheduler-purge-expired-setup.sql", Map.of("TID", tid));
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                DbJobEnv.Handle h = app.trigger();                                                      // 기준선 저장 → nudge(execution_time = far_past)
                DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));
                assertTrue(c.succeeded(), c.toString());
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM EXPIRING_ITEM"));
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM EXPIRING_ITEM WHERE id = ?", tid + "-f1"));
                for (int i = 1; i <= 3; i++) {                                                           // 3 × 3초 관찰
                    Thread.sleep(3_000);
                    DbJobEnv.Completion again = app.awaitCompletion(h, Duration.ofSeconds(10));
                    assertTrue(again.succeeded(), again.toString());
                    assertEquals(FAR_FUTURE, utc(again.row().get("execution_time")), "완료 뒤 대상 행 재주차(far_future): " + again);
                    assertEquals(c.row().get("last_success"), again.row().get("last_success"), "관찰 " + i + "회차: last_success 재변화(재실행)");
                }
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM EXPIRING_ITEM WHERE id = ?", tid + "-f1"));
            }
        }
    }

    @Test
    void noTarget_dbschedulerPurgeExpired() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/dbscheduler-purge-expired-setup-no-target.sql", Map.of("TID", tid));
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                DbJobEnv.Handle h = app.trigger();
                DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));                 // DB3: 부정 단언 전 완료 장벽
                assertTrue(c.succeeded(), c.toString());
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM EXPIRING_ITEM WHERE id = ?", tid + "-f1"));
                DbJobEnv.Completion again = app.awaitCompletion(h, Duration.ofSeconds(10));
                assertEquals(FAR_FUTURE, utc(again.row().get("execution_time")), "완료 뒤 대상 행 재주차(far_future): " + again);
                assertEquals(c.row().get("last_success"), again.row().get("last_success"));
            }
        }
    }

    /** DATETIME 컬럼 값(드라이버에 따라 LocalDateTime/Timestamp) → UTC Instant. 세션 TZ 는 UTC(connectionTimeZone=UTC). */
    private static Instant utc(Object v) {
        if (v instanceof LocalDateTime l) return l.toInstant(ZoneOffset.UTC);
        if (v instanceof Timestamp t) return t.toInstant();
        return LocalDateTime.parse(String.valueOf(v).replace(' ', 'T')).toInstant(ZoneOffset.UTC);
    }
}
