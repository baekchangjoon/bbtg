package com.example.jq.blackbox;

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

/** ledgerSched/jdbc.ledgerJob (F5, 순수 Java JDBC JobStore, quartz-jdbc.properties) — 접속·크론은 overlay 파일로 바꾸고, 준비 뒤 런처가 nudge 한다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class JdbcLedgerJobLedgerSchedScheduledBlackBoxTest {
    private static final String ENTRY = "jdbc-ledger-job-ledger-sched";                            // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("ledger_entry", null);
    private static final List<String> ARGS = List.of("--ledger.cron=0 0 0 1 1 ? 2099");              // = expected.override_args

    @Test
    void quartzNudge_ledgerJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM ledger_entry");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/jdbc-ledger-job-ledger-sched-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "ledger_entry 증가분");
                List<String> fired = QuartzMeta.firedTriggers(schema.db(), "QRTZ_", "ledgerSched");
                assertTrue(fired.stream().allMatch("ledgerTrigger"::equals), "ledgerSched 의 다른 트리거가 발화함: " + fired);
            }
            assertEquals(1, schema.db().count("SELECT COUNT(*) FROM ledger_entry WHERE tid = ? AND amount = 250.00", tid), "ledger_input 행이 ledger_entry 로 옮겨짐");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM ledger_error"), "정상 경로 오류 기록 0");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM hb_log"), "QuartzScheduler/ram.heartbeatJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM ledger_entry"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void jobFailure_ledgerJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM ledger_error");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/jdbc-ledger-job-ledger-sched-setup.sql", Map.of("TID", tid));
            schema.db().execute("INSERT INTO ledger_input (tid, amount, error_flag) VALUES (?, 1.00, 1)", tid + "-err");   // 오류 표식 행 (error_flag = 1)
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, ARGS)) {
                long deadline = System.currentTimeMillis() + 30_000;                             // expected.window_s
                while (schema.db().count("SELECT COUNT(*) FROM ledger_error") < 1 && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                }
                assertEquals(1, schema.db().count("SELECT COUNT(*) FROM ledger_error WHERE tid = ?", tid + "-err"), "오류 기록 1건 (별도 커넥션)");
                assertEquals(0, schema.db().count("SELECT COUNT(*) FROM ledger_entry"), "업무 트랜잭션 롤백 — ledger_entry 불변");
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM hb_log"), "QuartzScheduler/ram.heartbeatJob 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM ledger_error"), "override not effective: 기본 스키마 행 수 변화");
    }
}
