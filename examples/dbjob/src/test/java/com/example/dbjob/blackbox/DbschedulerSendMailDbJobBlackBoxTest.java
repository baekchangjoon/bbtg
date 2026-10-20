package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * dbscheduler:send-mail — Tasks.oneTime("send-mail", MailRequest.class), 데이터가 SUT 고유 Serializable(java_custom)이라 테스트가 행을 만들 수 없다.
 * batch-map: isolation.mode=isolated_instance, trigger.path=inject — dbjob-isolated(오버라이드 jar, 그레이박스)에서 DbJobInvokeRunner 가
 * SchedulerClient 로 직접 스케줄하고 완료를 기다린다. 데이터는 MailRequest 필드 이름 그대로의 JSON 이다(spec §2.3).
 * 파트너 HTTP(WireMock, /t/{tid}/mail) 실패는 TaskFailed(consecutive_failures ≥ 1)로 끝난다.
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class DbschedulerSendMailDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-send-mail";

    @Test
    void success_dbschedulerSendMail() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-ok.json")).replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = DbJobEnv.invoke(tid, STEM, s,
                        """
                        {"mailId":"%s-m1","to":"a@example.com","template":"WELCOME"}""".formatted(tid), Duration.ofSeconds(90));
                assertTrue(r.invoke().ok(), r.invoke().toString());
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", tid + "-m1"));
                assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/mail"));
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }

    @Test
    void externalDependencyError_dbschedulerSendMail_partner() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-unavailable.json")).replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = DbJobEnv.invoke(tid, STEM, s,
                        """
                        {"mailId":"%s-m2","to":"b@example.com","template":"WELCOME"}""".formatted(tid), Duration.ofSeconds(90));
                assertTrue(r.invoke().error(), r.invoke().toString());
                assertEquals("TaskFailed", r.invoke().exceptionFqn(), r.invoke().toString());
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ?", tid + "-m2"));
                assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/mail") >= 1, "파트너 호출 1회 이상");
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }

    @Test
    void injectSuccess_dbschedulerSendMail() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/dbscheduler-send-mail-setup.sql", Map.of("TID", tid));               // 비대상 purge-expired 가 지울 만료 행
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-ok.json")).replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = DbJobEnv.invoke(tid, STEM, s,
                        """
                        {"mailId":"%s-m3","to":"c@example.com","template":"RESET"}""".formatted(tid), Duration.ofSeconds(90));
                assertTrue(r.invoke().ok(), r.invoke().toString());
                assertEquals(0, r.exitCode(), r.stdout());
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", tid + "-m3"));
                assertEquals(1, s.db().count("SELECT COUNT(*) FROM EXPIRING_ITEM WHERE id = ?", tid + "-e1"), "주입 SUT 에서 비대상 recurring(purge-expired)이 실행됨");
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }

    @Test
    void injectFailure_dbschedulerSendMail() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-partner-error.json")).replace("${TID}", tid));
            try {
                InvokeLauncher.Result r = DbJobEnv.invoke(tid, STEM, s,
                        """
                        {"mailId":"%s-m4","to":"d@example.com","template":"WELCOME"}""".formatted(tid), Duration.ofSeconds(90));
                assertTrue(r.invoke().error(), r.invoke().toString());
                assertEquals("TaskFailed", r.invoke().exceptionFqn(), r.invoke().toString());
                assertEquals(1, r.exitCode(), "주입 러너는 실패 시 exit 1");
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ?", tid + "-m4"));
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }
}
