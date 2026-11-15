package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * 프로퍼티 경로 미발화 진단 (E2E-S8용 수작성 진단 — SKILL 생성 대상 아님. 기본 실행에서 제외: run-scheduled-job 이
 * -DexcludedGroups=diagnostic 을 넘긴다. --include-tags diagnostic 일 때만 실행).
 * startExact(allowance 1초) 로 띄우면 발화 시각이 기동 완료보다 앞서 1회 발화 cron 이 지나가 버린다 → awaitDb(8초) 가
 * "스케줄 미발화 … 실측 기동 …" AssertionError 로 실패하고 컨테이너를 stop/rm 해야 한다. 메시지는 stdout 으로 echo 해 E2E 가 확인한다.
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class TimeoutDiagnosticTest {

    private static String containersNamed(String name) throws Exception {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "ps", "-aq", "--filter", "name=^/" + name + "$").redirectErrorStream(true).start();
        String out = new String(J8.readAllBytes(p.getInputStream()), StandardCharsets.UTF_8).trim();
        assertTrue(p.waitFor(30, TimeUnit.SECONDS), "docker ps 시간 초과");
        assertEquals(0, p.exitValue(), "docker ps 실패: " + out);
        return out;
    }

    @Test
    void propertyPath_timesOut() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
            try (ScheduledLauncher app = ScheduledLauncher.startExact(tid, "settle-scheduler-settle-daily",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(1))) {
                AssertionError timeout = assertThrows(AssertionError.class,
                        () -> app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'", 3, Duration.ofSeconds(8)));
                System.out.println("TIMEOUT_DIAGNOSTIC " + timeout.getMessage());
                assertTrue(timeout.getMessage().contains("스케줄 미발화"), timeout.getMessage());
                assertEquals("", containersNamed(app.containerName()), "미발화 타임아웃 후 컨테이너가 남아 있다");
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
            }
        }
    }
}
