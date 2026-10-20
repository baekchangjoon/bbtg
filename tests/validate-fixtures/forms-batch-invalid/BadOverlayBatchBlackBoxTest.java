package com.example.plain.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Tag("blackbox")
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:LEGACY_EXPORT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:LEGACY_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class BadOverlayBatchBlackBoxTest {
    @Test
    void happyPath_legacyExport_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        BatchLauncher.writeOverlay(tid, "legacy-db.properties");
        BatchLauncher.Result r = BatchLauncher.launch(tid, List.of("com.example.plain.LegacyMain", "bbtg.tid=" + tid), Duration.ofMinutes(3));
        assertEquals("COMPLETED", BatchMeta.findExecutionByParam("legacyExport", "bbtg.tid", tid).status());
        assertEquals(0, r.exitCode());
    }
}
