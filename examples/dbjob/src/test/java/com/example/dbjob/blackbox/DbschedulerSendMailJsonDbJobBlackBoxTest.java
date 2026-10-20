package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.DisplayName;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * dbscheduler:send-mail 의 json 프로필 판정(inspect-batch --spring-profile json): JacksonSerializer → data.encoding=json,
 * isolation.mode=shared_correlated(mailId → MAIL_LOG.mail_id), trigger.mode=insert. 테스트가 MailRequest 필드 이름 그대로의 JSON 리터럴로
 * one-time 행을 넣는다(주입 없음 — 참 블랙박스). 계획은 json 판정 batch-map 의 plan-tests 결과(.bbtg/artifacts/test-plan/dbscheduler-send-mail-json.md)다.
 * 기본 프로필(java_custom → 주입 경로)은 DbschedulerSendMailDbJobBlackBoxTest 가 맡는다. 이 클래스는 json 판정 + 공유 SUT 가
 * spring.profiles.active=json 일 때만 의미가 있다(E2E-D6) — 기본 판정에서는 DbJobEnv.data 가 java_custom 을 거부한다.
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "dbjob:dbscheduler:send-mail", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:MAIL_LOG", mode = ResourceAccessMode.READ)
class DbschedulerSendMailJsonDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-send-mail";

    @Test
    @DisplayName("REQ-375b: send-mail json 프로필 — shared_correlated INSERT 경로 success")
    void success_dbschedulerSendMail() throws Exception {
        String tid = BatchLauncher.nextTid();
        String mailId = tid + "-j1";
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-send-mail-setup.sql", Map.of("TID", tid));
        String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-ok.json")).replace("${TID}", tid));
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", DbJobEnv.data(STEM,
                """
                {"mailId":"%s","to":"j@example.com","template":"WELCOME"}""".formatted(mailId), null));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());
            assertEquals(1, db.count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", mailId));
            assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/mail"));
        } finally {
            DbJobEnv.cleanup(db, h);
            db.executeFile("sql/dbscheduler-send-mail-teardown.sql", Map.of("TID", tid));
            WireMockStubs.remove(stub);
        }
    }

    @Test
    @DisplayName("REQ-375b: send-mail json 프로필 — 파트너 5xx 면 실패, MAIL_LOG 불변")
    void externalDependencyError_dbschedulerSendMail_partner() throws Exception {
        String tid = BatchLauncher.nextTid();
        String mailId = tid + "-j2";
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-send-mail-setup.sql", Map.of("TID", tid));
        String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-unavailable.json")).replace("${TID}", tid));
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-2", DbJobEnv.data(STEM,
                """
                {"mailId":"%s","to":"k@example.com","template":"WELCOME"}""".formatted(mailId), null));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.failed(), c.toString());
            assertEquals(0, db.count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ?", mailId));
            assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/mail") >= 1, "파트너 호출 1회 이상");
        } finally {
            DbJobEnv.cleanup(db, h);
            db.executeFile("sql/dbscheduler-send-mail-teardown.sql", Map.of("TID", tid));
            WireMockStubs.remove(stub);
        }
    }

    @Test
    @DisplayName("REQ-375b: send-mail json 프로필 — null 필드(to) 데이터도 정상 발송")
    void dataVariant_dbschedulerSendMail_nullField() throws Exception {
        String tid = BatchLauncher.nextTid();
        String mailId = tid + "-j3";
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-send-mail-setup.sql", Map.of("TID", tid));
        String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-ok.json")).replace("${TID}", tid));
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-3", DbJobEnv.data(STEM,
                """
                {"mailId":"%s","to":null,"template":"WELCOME"}""".formatted(mailId), null));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());                                                     // MailService 는 mailId 만 쓴다
            assertEquals(1, db.count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", mailId));
        } finally {
            DbJobEnv.cleanup(db, h);
            db.executeFile("sql/dbscheduler-send-mail-teardown.sql", Map.of("TID", tid));
            WireMockStubs.remove(stub);
        }
    }

    @Test
    @DisplayName("REQ-375b: send-mail json 프로필 — mailId 최대 길이(MAIL_LOG.mail_id VARCHAR(64))")
    void dataVariant_dbschedulerSendMail_maxLength() throws Exception {
        String tid = BatchLauncher.nextTid();
        String mailId = (tid + "-j4-" + "x".repeat(64)).substring(0, 64);
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-send-mail-setup.sql", Map.of("TID", tid));
        String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-ok.json")).replace("${TID}", tid));
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-4", DbJobEnv.data(STEM,
                """
                {"mailId":"%s","to":"m@example.com","template":"WELCOME"}""".formatted(mailId), null));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());
            assertEquals(mailId, db.string("SELECT mail_id FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", mailId));
        } finally {
            DbJobEnv.cleanup(db, h);
            db.executeFile("sql/dbscheduler-send-mail-teardown.sql", Map.of("TID", tid));
            WireMockStubs.remove(stub);
        }
    }
}
