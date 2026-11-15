package com.example.eclipse.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * exportJob(F2, Eclipse 프로젝트 · Spring 5 + Batch 4 XML(jobs.xml) · Java 8) — CommandLineJobRunner 로 실행하고 메타(Batch 4 방언)·업무 테이블로 단언한다.
 * batch-map: launch.runtime_main = CommandLineJobRunner "<xml> <jobId> k=v...", DB 재정의 = db.*(jvm_sysprop, property-placeholder app.properties).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:ECLIPSE_EXPORT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:ECLIPSE_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class ExportJobBatchBlackBoxTest {
    private static final String RUNNER = "org.springframework.batch.core.launch.support.CommandLineJobRunner";

    @Test
    void happyPath_exportJob_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/export-job-setup.sql"), J8.mapOf("BATCH_KEY", batchKey));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf(RUNNER, "jobs.xml", "exportJob", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("exportJob", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM eclipse_export WHERE batch_key = ?", batchKey));
            assertEquals(1, Db.count("SELECT COUNT(*) FROM eclipse_export WHERE batch_key = ? AND name = 'beta'", batchKey));
        } finally {
            Db.execute(Db.resource("sql/export-job-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
        }
    }

    @Test
    void happyPath_exportJob_noSourceRows_completesEmpty() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "E" + tid;                                                                    // 입력 행 없음 → 0건, 성공 종료
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf(RUNNER, "jobs.xml", "exportJob", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("exportJob", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(0, Db.count("SELECT COUNT(*) FROM eclipse_export WHERE batch_key = ?", batchKey));
        } finally {
            Db.execute(Db.resource("sql/export-job-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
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
