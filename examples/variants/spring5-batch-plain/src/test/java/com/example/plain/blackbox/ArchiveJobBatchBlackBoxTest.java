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

/** archiveJob(F2, XML + CommandLineJobRunner) — 같은 batch 서비스로 다른 main 을 실행한다. 실패 시나리오는 exit 1 + STATUS=FAILED. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:ARCHIVE_SOURCE", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:ARCHIVE_TARGET", mode = ResourceAccessMode.READ_WRITE)
class ArchiveJobBatchBlackBoxTest {
    private static final String RUNNER = "org.springframework.batch.core.launch.support.CommandLineJobRunner";

    @Test
    void happyPath_archiveJob_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/archive-job-setup.sql"), J8.mapOf("BATCH_KEY", batchKey));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf(RUNNER, "jobs/archive-job.xml", "archiveJob", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("archiveJob", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM archive_target WHERE batch_key = ?", batchKey));
        } finally {
            Db.execute(Db.resource("sql/archive-job-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
        }
    }

    @Test
    void errorPath_archiveJob_badRow_failed() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/archive-job-bad-setup.sql"), J8.mapOf("BATCH_KEY", batchKey));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf(RUNNER, "jobs/archive-job.xml", "archiveJob", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("archiveJob", tid, r);
            assertEquals("FAILED", exec.status());
            assertEquals(1, r.exitCode());
            assertEquals(0, Db.count("SELECT COUNT(*) FROM archive_target WHERE batch_key = ?", batchKey), "BAD 행에서 롤백");
        } finally {
            Db.execute(Db.resource("sql/archive-job-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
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
