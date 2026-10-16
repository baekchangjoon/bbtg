package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ)
@ResourceLock(value = "wiremock:RateClient", mode = ResourceAccessMode.READ_WRITE)
class LockBatchBlackBoxTest {

    @Test
    void happyPath_lockedExternal_completes() throws Exception {
        String tid = "T-" + System.nanoTime();
        BatchLauncher.Result result = BatchLauncher.launch(tid,
                List.of("--spring.batch.job.name=settlementJob"), Duration.ofMinutes(3));
        BatchMeta.Execution execution = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", tid);
        assertEquals("COMPLETED", execution.status());
        assertEquals(0, result.exitCode());
    }
}
