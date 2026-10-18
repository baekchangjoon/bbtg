package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import com.example.dbjob.mail.MailRequest;                                           // DB1: 대상 SUT 클래스 import
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;

// DB5: batch-map(notify-user, shared_correlated) 기준 batch:global·dbjob:…·table:NOTIFICATION 락 모두 없음
@Execution(CONCURRENT)
class BadDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-notify-user";
    private static final int TIMEOUT = 30;

    @Test
    void db1_db2_sutImportAndNoCompletionAssert() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        MailRequest request = new MailRequest(tid + "-m1", "a@example.com", "WELCOME");     // DB1
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", JavaSerial.of(new MailRequest(tid, "a", "b")));   // DB1: JDK 타입이 아닌 데이터
        DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
        // DB2: 완료 결과 단언(c.succeeded())이 없다 — 업무 DB 단언만
        assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1"));
    }

    @Test
    void db3_negativeWithoutBarrier() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        assertEquals(0, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1"));   // DB3: 장벽 없는 부정 단언
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", JavaSerial.of(tid + "-u1"));
        DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
        assertTrue(c.succeeded(), c.toString());
    }

    @Test
    void db4_setupAfterTrigger() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(40))) {
            DbJobEnv.Handle h = app.trigger();
            s.db().executeFile("sql/dbscheduler-notify-user-setup.sql", Map.of("TID", tid));   // DB4: 트리거 뒤 setup
            DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));
            assertTrue(c.succeeded(), c.toString());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM NOTIFICATION"));
        }
    }

    @Test
    void db6_metaTableLiteral() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        int pending = db.count("SELECT COUNT(*) FROM scheduled_tasks WHERE task_name = 'notify-user'");   // DB6: 메타 테이블 리터럴
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", JavaSerial.of(tid + "-u1"));
        DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
        assertTrue(c.succeeded(), c.toString());
        assertEquals(pending + 1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1"));
    }

    @Test
    void db7_timeoutConstant() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", JavaSerial.of(tid + "-u1"));
        DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(TIMEOUT));                                         // DB7
        assertTrue(c.succeeded(), c.toString());
        assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1"));
    }
}
