package com.example.plain.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/** settle(F2, 자체 main + 직접 컨텍스트) — NEW 2행을 정산하고 행마다 partner notify 를 /t/<tid>/ 로 보낸다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:SETTLE_RESULT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:SETTLE_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class SettleBatchBlackBoxTest {
    @Test
    void happyPath_settle_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/settle-setup.sql"), J8.mapOf("BATCH_KEY", batchKey));
        String stubId = WireMockStubs.register(Db.resource("wiremock/settle-partner-notify-ok.json").replace("${TID}", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("com.example.plain.SettleMain", "settle", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("settle", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM settle_result WHERE batch_key = ?", batchKey));
            assertEquals(2, WireMockStubs.count("POST", "/t/" + tid + "/notify"));
        } finally {
            WireMockStubs.remove(stubId);
            Db.execute(Db.resource("sql/settle-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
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
