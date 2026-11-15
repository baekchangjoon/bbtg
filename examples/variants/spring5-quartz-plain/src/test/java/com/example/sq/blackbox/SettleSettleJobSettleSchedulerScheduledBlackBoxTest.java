package com.example.sq.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** settleScheduler/settle.settleJob (F3, JavaConfig RAM, 크론 = quartz.settle.cron) — 재정의 크론 1회 발화 → settle_result INSERT + partner POST /settle. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleSettleJobSettleSchedulerScheduledBlackBoxTest {
    private static final String ENTRY = "settle-settle-job-settle-scheduler";                      // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("settle_result", null);
    private static final List<String> ARGS = J8.listOf("--quartz.settle.cron=${FIRE_CRON_QUARTZ}");   // = expected.override_args

    @Test
    void quartzProperty_settleJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM settle_result");
        String stubId = WireMockStubs.register(SchemaDb.resource("wiremock/settle-settle-job-settle-scheduler-partner-ok.json").replace("${TID}", tid));
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/settle-settle-job-settle-scheduler-setup.sql", J8.mapOf("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "settle_result 증가분");
                sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1_000, sut.fireAt().toEpochMilli() + 30_000);
                assertEquals(1, schema.db().count("SELECT COUNT(*) FROM settle_result WHERE tid = ? AND status = 'DONE'", tid), "settle_input 행이 DONE 으로 옮겨짐");
                long deadline = System.currentTimeMillis() + 10_000;                             // partner 호출은 업무 트랜잭션 커밋 뒤에 나간다
                while (WireMockStubs.count("POST", "/t/" + tid + "/settle") < 1 && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                }
                assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/settle"), "override not effective: partner 호출이 테스트 접두 /t/<tid>/ 로 들어오지 않음");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_error"), "정상 경로 오류 기록 0");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_log"), "archiveSched/archive.archiveJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeScheduler/purge.purgeJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_a"), "schedA/report.dailyReport 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_b"), "schedB/report.dailyReport 무력화");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM settle_result"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void jobFailure_settleJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM settle_error");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/settle-settle-job-settle-scheduler-setup.sql", J8.mapOf("TID", tid));
            schema.db().execute("INSERT INTO settle_input (tid, amount, error_flag) VALUES (?, 1.00, 1)", tid + "-err");   // 오류 표식 행 (error_flag = 1)
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long deadline = System.currentTimeMillis() + 30_000;                             // expected.window_s
                while (schema.db().count("SELECT COUNT(*) FROM settle_error") < 1 && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                }
                assertEquals(1, schema.db().count("SELECT COUNT(*) FROM settle_error WHERE tid = ?", tid + "-err"), "오류 기록 1건 (별도 트랜잭션)");
                assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_result"), "업무 트랜잭션 롤백 — settle_result 불변");
                assertEquals(0, WireMockStubs.count("POST", "/t/" + tid + "/settle"), "실패 시 partner 호출 0");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_log"), "archiveSched/archive.archiveJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeScheduler/purge.purgeJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_a"), "schedA/report.dailyReport 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM report_b"), "schedB/report.dailyReport 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM settle_error"), "override not effective: 기본 스키마 행 수 변화");
    }
}
