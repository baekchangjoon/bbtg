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
 * 타임아웃 정리 경로 진단 (기본 실행에서 제외: run-batch-job 이 -DexcludedGroups=diagnostic 을 넘긴다. --include-tags diagnostic 일 때만 실행).
 * 환율 스텁이 10초 지연하는 동안 5초 타임아웃으로 launch → BatchLauncher 가 "batch timeout" AssertionError 를 던지고 컨테이너를 이름으로 제거해야 한다.
 * 컨테이너 부재를 테스트 안에서 확인한 뒤 원래 AssertionError 를 다시 던져, 타임아웃이 실제 실패(red)로 보고되는지 run-batch-job·E2E-B9 가 관측하게 한다.
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)          // 전역 락: Runner·테이블 미상 진입점(READ_WRITE)과 직렬화
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:PARTNER", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:SETTLEMENT", mode = ResourceAccessMode.READ)
class TimeoutDiagnosticTest {

    private static String containersNamed(String name) throws Exception {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "ps", "-aq", "--filter", "name=^/" + name + "$").redirectErrorStream(true).start();
        String out = new String(J8.readAllBytes(p.getInputStream()), StandardCharsets.UTF_8).trim();
        assertTrue(p.waitFor(30, TimeUnit.SECONDS), "docker ps 시간 초과");
        assertEquals(0, p.exitValue(), "docker ps 실패: " + out);
        return out;
    }

    @Test
    void timeout_slowRate_containerRemoved() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(Db.resource("sql/settlement-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        String stubId = WireMockStubs.register(Db.resource("wiremock/settlement-job-rate-slow.json").replace("${TID}", tid));
        try {
            AssertionError timeout = assertThrows(AssertionError.class, () -> BatchLauncher.launch(tid, J8.listOf(
                    "--spring.batch.job.names=settlementJob", "partnerId=" + partnerId, "bbtg.tid=" + tid,
                    "--settlement.rate-url=http://wiremock:8080/t/" + tid), Duration.ofSeconds(5)));
            assertTrue(timeout.getMessage().contains("batch timeout"), timeout.getMessage());
            assertEquals("", containersNamed(BatchLauncher.containerName(tid)), "타임아웃 후 컨테이너가 남아 있다");
            assertEquals(0, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE PARTNER_ID = ?", partnerId));
            throw timeout;                                   // 진단 목적: 타임아웃 경로를 실패로 보고한다
        } finally {
            WireMockStubs.remove(stubId);
            Db.execute(Db.resource("sql/settlement-job-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }
}
