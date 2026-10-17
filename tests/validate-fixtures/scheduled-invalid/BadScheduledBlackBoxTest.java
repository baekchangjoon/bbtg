package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.context.SpringBootTest;

// SB7: batch:global 락 누락 / SB1: 화이트박스 어노테이션
@SpringBootTest
class BadScheduledBlackBoxTest {

    static final Duration TIMEOUT = Duration.ofMinutes(2);

    @Test
    void sb2_onlyInvokeOk() throws Exception {                          // SB2: 관측 단언 없음, SB3: 상수 타임아웃
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), TIMEOUT);
            assertTrue(r.invoke().ok());
        }
    }

    @Test
    void sb4_noTestSchema() throws Exception {                          // SB4: TestSchema 없이 static Db 접근
        String tid = BatchLauncher.nextTid();
        InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                List.of(), Duration.ofMinutes(2));
        assertEquals(3, Db.count("SELECT COUNT(*) FROM SETTLEMENT"));
    }

    @Test
    void sb5_setupAfterStart() throws Exception {                       // SB5: 런처 호출 뒤 setup
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }

    @Test
    void sb6_assertsStdout() throws Exception {                         // SB6: 로그 단언
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.stdout().contains("settle done"));
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }
}
