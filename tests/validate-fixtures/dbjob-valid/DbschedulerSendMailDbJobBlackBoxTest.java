package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class DbschedulerSendMailDbJobBlackBoxTest {

    @Test
    void injectSuccess_sendMail() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-ok.json"))
                    .replace("${TID}", tid));                                                       // 2차 API: register(String mappingJson)
            InvokeLauncher.Result r = DbJobEnv.invoke(tid, "dbscheduler-send-mail", s,
                    """
                    {"mailId":"%s-m1","to":"a@example.com","template":"WELCOME"}""".formatted(tid), Duration.ofSeconds(90));
            assertTrue(r.invoke().ok(), r.invoke().toString());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", tid + "-m1"));
        }
    }
}
