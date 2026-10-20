package com.example.dbjob.blackbox.diagnostic;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.fail;

import com.example.dbjob.blackbox.DiagnosticSupport;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/**
 * E2E-D3 진단(REQ-372b, 수작성 — 생성 산출물 아님): settle-daily 인스턴스를 **주차 없이** 원래 명령으로 띄우고,
 * 비대상 heartbeat(@Recurring interval PT30S)의 미리 만든 SCHEDULED 행의 원래 scheduledAt 과 컨테이너 기동 시각(docker State.StartedAt)을 읽어
 * `BBTG_E2E_HEARTBEAT original_scheduled_at=<iso> started_at=<iso>` 한 줄을 남긴다. 판정(≥ 기동 + 20초)은 E2E 스크립트가 한다.
 * 진단 전용이라 JobRunr 테이블 이름을 직접 쓴다(DB6 검증 대상 아님 — blackbox/diagnostic/).
 */
@Tag("diagnostic")
class HeartbeatFirstRunDiagnosticTest {

    private static final String STEM = "jobrunr-settle-daily";

    @Test
    void heartbeatFirstRun() throws Exception {
        String tid = DiagnosticSupport.nextTid();
        try (AutoCloseable schema = DiagnosticSupport.createSchema(tid)) {
            List<String> cmd = DiagnosticSupport.rawStartCommand(tid, STEM, schema);
            String name = DiagnosticSupport.containerName(tid);
            try {
                Path log = Files.createTempFile("bbtg-heartbeat-run-", ".log");                              // 출력은 파일로 — 읽기가 waitFor 를 막지 않게
                try {
                    Process p = new ProcessBuilder(cmd).redirectErrorStream(true).redirectOutput(log.toFile()).start();
                    if (!p.waitFor(180, TimeUnit.SECONDS)) {
                        p.destroyForcibly().waitFor();
                        fail("compose run -d 시한 초과(180초): " + Files.readString(log, StandardCharsets.UTF_8));
                    }
                    assertEquals(0, p.exitValue(), "compose run -d 실패: " + Files.readString(log, StandardCharsets.UTF_8));
                } finally {
                    Files.deleteIfExists(log);
                }
                Instant original = awaitHeartbeatRow(schema, Instant.now().plusSeconds(120));
                assertNotNull(original, "heartbeat SCHEDULED 행이 120초 안에 생기지 않음");
                Instant started = Instant.parse(startedAt(name));
                System.out.println("BBTG_E2E_HEARTBEAT original_scheduled_at=" + original + " started_at=" + started);
                System.out.flush();
            } finally {
                String rm = DiagnosticSupport.dockerStopRemove(name);
                if (rm != null) System.out.println("bbtg diagnostic: 컨테이너 정리 실패 " + rm);
            }
        }
    }

    private static Instant awaitHeartbeatRow(AutoCloseable schema, Instant deadline) throws Exception {
        while (Instant.now().isBefore(deadline)) {
            try (Connection c = DiagnosticSupport.connect(schema);
                 PreparedStatement ps = c.prepareStatement("SELECT scheduledAt FROM jobrunr_jobs WHERE recurringJobId = 'heartbeat' AND state = 'SCHEDULED'");
                 ResultSet rs = ps.executeQuery()) {
                if (rs.next()) return utc(rs.getObject(1));
            } catch (SQLException tableNotYet) {
                // 앱이 JobRunr 테이블을 아직 만들지 않았다
            }
            Thread.sleep(500);
        }
        return null;
    }

    private static String startedAt(String name) throws Exception {
        Process p = new ProcessBuilder(DiagnosticSupport.dockerBinary(), "inspect", "-f", "{{.State.StartedAt}}", name).redirectErrorStream(true).start();
        String out = new String(p.getInputStream().readAllBytes(), StandardCharsets.UTF_8).trim();
        p.waitFor(30, TimeUnit.SECONDS);
        assertEquals(0, p.exitValue(), "docker inspect 실패: " + out);
        return out;
    }

    private static Instant utc(Object v) {
        if (v instanceof LocalDateTime l) return l.toInstant(ZoneOffset.UTC);
        if (v instanceof Timestamp t) return t.toInstant();
        return LocalDateTime.parse(String.valueOf(v).replace(' ', 'T')).toInstant(ZoneOffset.UTC);
    }
}
