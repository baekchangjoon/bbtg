package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * jobrunr:weekly-report — 하드코딩 cron(0 3 * * MON) + @Job(retries=2), 파트너 HTTP(WireMock, /t/{tid}/report).
 * batch-map: isolation.mode=isolated_instance, trigger.mode=nudge. 실패는 재시도 대기(state=SCHEDULED + 히스토리의 FailedState)로
 * 관측된다 — 재시도 간격은 SUT 인자 retry-back-off-time-seed=3600 이라 관측 창 밖이다(spec §2.4).
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class JobrunrWeeklyReportDbJobBlackBoxTest {

    private static final String STEM = "jobrunr-weekly-report";

    @Test
    void success_jobrunrWeeklyReport() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-weekly-report-setup.sql", Map.of("TID", tid));
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/jobrunr-weekly-report-partner-ok.json")).replace("${TID}", tid));
            try {
                try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                    DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));
                    assertTrue(c.succeeded(), c.toString());
                    assertEquals("WREF-" + tid, s.db().string("SELECT partner_ref FROM REPORT_LOG WHERE id = ?", tid + "-w1"));
                    assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/report"));
                    assertEquals(0, s.db().count("SELECT COUNT(*) FROM HEARTBEAT"), "비대상 heartbeat 이 주차 뒤 실행됨");
                    assertEquals(0, s.db().count("SELECT COUNT(*) FROM CHAIN_LOG"), "비대상 chain-kickoff 이 주차 뒤 실행됨");
                }
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }

    @Test
    void noTarget_jobrunrWeeklyReport() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-weekly-report-setup-no-target.sql", Map.of("TID", tid));
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));   // DB3: 부정 단언 전 완료 장벽
                assertTrue(c.succeeded(), c.toString());
                assertEquals("PREV-REF", s.db().string("SELECT partner_ref FROM REPORT_LOG WHERE id = ?", tid + "-w9"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM REPORT_LOG WHERE partner_ref IS NULL"));
                assertEquals(0, WireMockStubs.count("POST", "/t/" + tid + "/report"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM HEARTBEAT"), "비대상 heartbeat 이 주차 뒤 실행됨");
            }
        }
    }

    @Test
    void externalDependencyError_jobrunrWeeklyReport_partner() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-weekly-report-setup.sql", Map.of("TID", tid));
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/jobrunr-weekly-report-partner-unavailable.json")).replace("${TID}", tid));
            try {
                try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                    DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));
                    assertTrue(c.failed(), c.toString());
                    // 첫 실패 관측(@Job(retries=2)): 종단 FAILED 가 아니라 재시도 대기 SCHEDULED + 히스토리 FailedState (REQ-331f)
                    assertEquals("SCHEDULED", String.valueOf(c.row().get("state")), "첫 실패 뒤 재시도 대기 상태여야 한다: " + c);
                    assertEquals(1, s.db().count("SELECT COUNT(*) FROM REPORT_LOG WHERE id = ? AND partner_ref IS NULL", tid + "-w1"), "실패한 보고는 미완료로 남는다");
                    assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/report") >= 1, "파트너 호출 1회 이상(재시도 잡 — 정확한 수는 단언하지 않는다)");
                    assertEquals(0, s.db().count("SELECT COUNT(*) FROM HEARTBEAT"), "비대상 heartbeat 이 주차 뒤 실행됨");
                }
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }
}
