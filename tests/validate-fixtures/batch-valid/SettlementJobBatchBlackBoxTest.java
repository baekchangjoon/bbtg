package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)          // 전역 락: Runner·테이블 미상 진입점(READ_WRITE)과 직렬화
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ)
@org.junit.jupiter.api.parallel.ResourceLock(value = "table:SETTLEMENT", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)
class SettlementJobBatchBlackBoxTest {

    @Test
    void happyPath_settlementJob_completes() throws Exception {
        String tid = "T-" + System.nanoTime();
        BatchLauncher.Result result = BatchLauncher.launch(tid,
                List.of("--spring.batch.job.name=settlementJob", "--partnerId=" + tid),
                Duration.ofMinutes(3));
        BatchMeta.Execution execution = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", tid);
        assertEquals("COMPLETED", execution.status());
        assertEquals(0, result.exitCode());
        assertEquals(2, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE partner_id = ?", tid));
    }

    @Test
    void skipPath_invalidRow_isSkipped() throws Exception {
        String tid = "T-" + System.nanoTime();
        BatchLauncher.Result result = BatchLauncher.launch(tid,
                List.of("--spring.batch.job.name=settlementJob", "--partnerId=" + tid),
                Duration.ofMinutes(3));
        BatchMeta.Execution execution = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", tid);
        assertEquals("COMPLETED", execution.status());
        assertEquals(1, execution.skipCount());
        assertEquals(0, result.exitCode());
    }
}
