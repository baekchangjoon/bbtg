package com.example.settle.blackbox;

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

/**
 * fullScanJob 블랙박스 테스트 — 파티션 키 없이 ORDERS 전체의 PENDING 을 EXPIRED 로 바꾼다.
 * batch-map: parallel_safety=shared_scan → ORDERS READ_WRITE 락 (ORDERS 를 쓰는 다른 Job 테스트와 직렬화), identity_param=bbtg.tid(주입).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)          // 전역 락: Runner·테이블 미상 진입점(READ_WRITE)과 직렬화
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ_WRITE)
class FullScanJobBatchBlackBoxTest {
    private static final String JOB = "fullScanJob";
    private static final String STEP = "expireStep";

    private static long orders(String partnerId, String status) throws Exception {
        return Db.count("SELECT COUNT(*) FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = ?", partnerId, status);
    }

    @Test
    void happyPath_pendingExpired() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(Db.resource("sql/full-scan-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.names=" + JOB, "bbtg.tid=" + tid), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            BatchMeta.Step step = exec.step(STEP);
            assertEquals(3, step.readCount());                  // ORDERS READ_WRITE 락으로 다른 테스트의 PENDING 행이 끼어들지 않는다
            assertEquals(3, step.writeCount());
            assertEquals(3, orders(partnerId, "EXPIRED"));
            assertEquals(0, orders(partnerId, "PENDING"));
            assertEquals(1, orders(partnerId, "PAID"));          // 다른 상태는 불변
            assertEquals(1, orders(partnerId, "CANCELLED"));
        } finally {
            Db.execute(Db.resource("sql/full-scan-job-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }

    @Test
    void happyPath_noPending_zeroWrite() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(Db.resource("sql/full-scan-job-setup-no-pending.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.names=" + JOB, "bbtg.tid=" + tid), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(0, exec.step(STEP).readCount());
            assertEquals(0, exec.step(STEP).writeCount());
            assertEquals(0, orders(partnerId, "EXPIRED"));
            assertEquals(1, orders(partnerId, "PAID"));
            assertEquals(1, orders(partnerId, "CANCELLED"));
        } finally {
            Db.execute(Db.resource("sql/full-scan-job-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }
}
