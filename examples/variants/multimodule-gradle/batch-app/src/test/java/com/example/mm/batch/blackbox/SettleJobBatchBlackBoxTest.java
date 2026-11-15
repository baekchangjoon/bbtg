package com.example.mm.batch.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.math.BigDecimal;
import java.time.Duration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * settleJob(F2, batch-app 모듈 — 비표준 소스 루트 src/java, Spring 5 + Batch 4, Java 11) — 자체 main(SettleMain) + 직접 컨텍스트.
 * batch-map: launch.runtime_main = com.example.mm.batch.SettleMain "<jobName> k=v...", identity_param = bbtg.tid(주입),
 * DB 재정의 = batch.db.* (jvm_sysprop, PropertySource batch.properties). NEW 행만 Money.scale 로 mm_result 에 옮긴다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:MM_RESULT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:MM_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class SettleJobBatchBlackBoxTest {
    private static final String MAIN = "com.example.mm.batch.SettleMain";

    @Test
    void happyPath_settleJob_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/settle-job-setup.sql"), J8.mapOf("BATCH_KEY", batchKey));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf(MAIN, "settleJob", "batchKey=" + batchKey, "bbtg.tid=" + tid), Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("settleJob", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM mm_result WHERE batch_key = ?", batchKey));      // DONE 행은 옮기지 않는다
            assertEquals(0, new BigDecimal("350.50").compareTo(Db.decimal("SELECT SUM(amount) FROM mm_result WHERE batch_key = ?", batchKey)));
        } finally {
            Db.execute(Db.resource("sql/settle-job-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
        }
    }

    @Test
    void happyPath_settleJob_noNewRows_completesEmpty() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "E" + tid;                                                                    // 입력 행 없음 → 0건 정산, 성공 종료
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf(MAIN, "settleJob", "batchKey=" + batchKey, "bbtg.tid=" + tid), Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("settleJob", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(0, Db.count("SELECT COUNT(*) FROM mm_result WHERE batch_key = ?", batchKey));
        } finally {
            Db.execute(Db.resource("sql/settle-job-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
        }
    }

    static BatchMeta.Execution findOrDiagnose(String job, String tid, BatchLauncher.Result r) throws Exception {
        try {
            return BatchMeta.findExecutionByParam(job, "bbtg.tid", tid);
        } catch (AssertionError e) {
            if (r.exitCode() != 0) throw new AssertionError(e.getMessage() + " — DB override may not be effective (see forms-probe.json)", e);
            throw e;
        }
    }
}
