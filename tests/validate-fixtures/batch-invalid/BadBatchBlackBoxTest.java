package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.batch.test.JobLauncherTestUtils;

class BadBatchBlackBoxTest {

    @Test
    void exitCodeOnly() throws Exception {
        BatchLauncher.Result result = BatchLauncher.launch("T1", List.of("--x=1"), Duration.ofMinutes(3));
        assertEquals(0, result.exitCode());
    }

    @Test
    void noTimeout() throws Exception {
        BatchLauncher.Result result = BatchLauncher.launch("T2", List.of("--x=1"));
        BatchMeta.Execution execution = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T2");
        assertEquals("COMPLETED", execution.status());
    }

    @Test
    void logTextAssertion() throws Exception {
        BatchLauncher.Result result = BatchLauncher.launch("T3", List.of("--x=1"), Duration.ofMinutes(3));
        BatchMeta.Execution execution = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T3");
        assertEquals("COMPLETED", execution.status());
        assertTrue(result.stdout().contains("NullPointerException"));
    }

    @Test
    void nonZeroExitWithoutGenerator() throws Exception {
        BatchLauncher.Result result = BatchLauncher.launch("T4", List.of("--x=1"), Duration.ofMinutes(3));
        BatchMeta.Execution execution = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T4");
        assertEquals("FAILED", execution.status());
        assertEquals(2, result.exitCode());
    }
}
