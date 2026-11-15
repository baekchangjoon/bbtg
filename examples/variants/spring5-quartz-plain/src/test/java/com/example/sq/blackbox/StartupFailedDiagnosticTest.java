package com.example.sq.blackbox;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/**
 * E2E-F3 음성 2: 앱 사용자가 접근할 수 없는 DB 를 가리키는 JDBC URL 로 기동한다 → JDBC JobStore 스케줄러(archiveSched·schedA·schedB)
 * 초기화가 접속 거부로 실패해 컨텍스트가 뜨지 않고 JVM 이 끝난다 → 준비 대기가 "SUT startup failed (exit <code>)" 로 실패해야 한다.
 * 비 Boot 테스트는 DB 키를 extraArgs 로 줄 수 없으므로(런처가 거부) 컨테이너 JDBC URL 인자를 직접 넘기는 startResident 를 쓴다.
 */
@Tag("diagnostic")
class StartupFailedDiagnosticTest {
    @Test
    void deniedDatabase_startupFailed() throws Exception {
        String tid = BatchLauncher.nextTid();
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("settle_result", null);
        try (TestSchema schema = TestSchema.create(tid);
             ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "settle-settle-job-settle-scheduler", schema.db(),
                     "jdbc:mysql://db:3306/bbtg_no_such_db?connectionTimeZone=UTC", target, J8.listOf())) {
            sut.awaitEffect(target, 1, Duration.ofSeconds(30));
        }
    }
}
