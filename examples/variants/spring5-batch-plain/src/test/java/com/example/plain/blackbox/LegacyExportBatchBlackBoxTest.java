package com.example.plain.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;

import java.nio.file.Files;
import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:LEGACY_EXPORT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:LEGACY_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class LegacyExportBatchBlackBoxTest {
    @Test
    void happyPath_legacyExport_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/legacy-export-setup.sql"), J8.mapOf("BATCH_KEY", batchKey));
        try {
            BatchLauncher.writeOverlay(tid, "legacy-db.properties");
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("com.example.plain.LegacyMain", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("legacyExport", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM legacy_export WHERE batch_key = ?", batchKey));
        } finally {
            BatchLauncher.removeOverlay(tid);
            Db.execute(Db.resource("sql/legacy-export-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
        }
        assertFalse(Files.exists(BatchLauncher.overlayDir(tid)), "overlay 디렉터리 삭제");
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
