package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * dbscheduler:notify-user — Tasks.oneTime("notify-user", String.class). batch-map: isolation.mode=shared_correlated(데이터 → NOTIFICATION.user_id),
 * trigger.mode=insert. 실행기가 띄운 공유 SUT 의 run 스키마(DbJobEnv.sharedDb())에서 tid 로 상관한다.
 * 데이터 인코딩은 직렬화기 프로필(기본 java_builtin, json 프로필이면 json)을 따르므로 DbJobEnv.data(STEM, JSON 리터럴, JDK 값)로 만든다.
 * "FAIL-" 접두 사용자는 실패한다(기본 OnFailureRetryLater — 행이 남으므로 finally 의 cleanup 이 지운다).
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "dbjob:dbscheduler:notify-user", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:NOTIFICATION", mode = ResourceAccessMode.READ)
class DbschedulerNotifyUserDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-notify-user";

    @Test
    void success_dbschedulerNotifyUser() throws Exception {
        String tid = BatchLauncher.nextTid();
        String user = tid + "-u1";
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-notify-user-setup.sql", Map.of("TID", tid));                       // 대조군(같은 tid 의 다른 사용자)
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", DbJobEnv.data(STEM, "\"" + user + "\"", user));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());
            assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", user));
            assertEquals(2, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id LIKE ?", tid + "-%"), "이 tid 의 행은 대조군 + 1 — 다른 테스트의 실행이 섞이지 않는다");
            assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-ctl"), "대조군 행 불변(교차 오염 0)");
        } finally {
            DbJobEnv.cleanup(db, h);
            db.executeFile("sql/dbscheduler-notify-user-teardown.sql", Map.of("TID", tid));
        }
    }

    @Test
    void failure_dbschedulerNotifyUser() throws Exception {
        String tid = BatchLauncher.nextTid();
        String user = "FAIL-" + tid + "-u2";
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-notify-user-setup.sql", Map.of("TID", tid));
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-2", DbJobEnv.data(STEM, "\"" + user + "\"", user));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.failed(), c.toString());
            assertEquals(1, ((Number) c.row().get("consecutive_failures")).intValue(), "첫 실패만 관측(재시도는 5분 뒤): " + c);
            assertEquals(0, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", user));
            DbJobEnv.cleanup(db, h);                                                                     // 실패 행(picked=false) 정리
            DbJobEnv.Completion gone = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(10));        // one-time 행 없음 = 성공 해석
            assertTrue(gone.succeeded(), "teardown 뒤 그 task_instance 행 0건이어야 한다: " + gone);
            assertEquals(0, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id LIKE ?", "FAIL-" + tid + "%"));
            assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-ctl"), "대조군 행 불변(교차 오염 0)");
        } finally {
            DbJobEnv.cleanup(db, h);
            db.executeFile("sql/dbscheduler-notify-user-teardown.sql", Map.of("TID", tid));
        }
    }

    @Test
    void dataVariant_dbschedulerNotifyUser_empty() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-notify-user-setup.sql", Map.of("TID", tid));
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-3", DbJobEnv.data(STEM, "\"\"", ""));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());                                                     // 빈 문자열은 FAIL- 접두가 아니므로 정상 처리
            // 불변식: 빈 user_id('') 행은 tid 를 담을 수 없어 tid 범위 밖이다 — 이 run(공유 run 스키마는 실행기 호출마다 새로 만든다)에서
            // '' 를 쓰는 테스트는 이 메서드 하나뿐이므로 '' 행 1건은 이 테스트의 결과다. tid 범위 행(대조군)은 따로 센다.
            assertEquals(List.of("", tid + "-ctl"),
                    db.strings("SELECT user_id FROM NOTIFICATION WHERE user_id = '' OR user_id LIKE ? ORDER BY user_id", tid + "-%"),
                    "빈 사용자 id 행 정확히 1건(이 테스트만 만든다) + 이 tid 범위에는 대조군 1건뿐");
            assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-ctl"), "대조군 행 불변(교차 오염 0)");
        } finally {
            DbJobEnv.cleanup(db, h);
            db.update("DELETE FROM NOTIFICATION WHERE user_id = '' LIMIT 1");                          // tid 범위 밖 — 이 테스트가 만든 1건만(위 불변식)
            db.executeFile("sql/dbscheduler-notify-user-teardown.sql", Map.of("TID", tid));
        }
    }

    @Test
    void dataVariant_dbschedulerNotifyUser_maxLength() throws Exception {
        String tid = BatchLauncher.nextTid();
        String user = (tid + "-u4-" + "x".repeat(64)).substring(0, 64);                                  // NOTIFICATION.user_id VARCHAR(64) 최대 길이
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-notify-user-setup.sql", Map.of("TID", tid));
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-4", DbJobEnv.data(STEM, "\"" + user + "\"", user));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());
            assertEquals(user, db.string("SELECT user_id FROM NOTIFICATION WHERE user_id = ?", user));
            assertEquals(64, db.string("SELECT user_id FROM NOTIFICATION WHERE user_id LIKE ? AND user_id <> ?", tid + "-%", tid + "-ctl").length());
            assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-ctl"), "대조군 행 불변(교차 오염 0)");
        } finally {
            DbJobEnv.cleanup(db, h);
            db.executeFile("sql/dbscheduler-notify-user-teardown.sql", Map.of("TID", tid));
        }
    }
}
