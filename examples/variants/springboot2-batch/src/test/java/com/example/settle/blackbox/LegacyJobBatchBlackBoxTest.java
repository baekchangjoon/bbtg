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
 * legacyJob 블랙박스 테스트 — 커스텀 Reader(LegacyOrderReader)라 SQL 을 정적으로 확정할 수 없어 원 판정은 unknown 이었다.
 * inspect-batch --parallel-override shared_scan 으로 사람이 확정(batch-map parallel_safety.override) → ORDERS READ_WRITE 락.
 * Error Path: plan-tests 의 errorPath_code400 은 HTTP 범용 시나리오로, 이 Job 에는 입력으로 유발할 실패 분기가 없어 생성하지 않았다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)          // 전역 락: Runner·테이블 미상 진입점(READ_WRITE)과 직렬화
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ_WRITE)
class LegacyJobBatchBlackBoxTest {
    private static final String JOB = "legacyJob";

    @Test
    void happyPath_legacyMigrated() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(Db.resource("sql/legacy-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.names=" + JOB, "bbtg.tid=" + tid), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, exec.step("migrateStep").readCount());
            assertEquals(2, exec.step("migrateStep").writeCount());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'MIGRATED'", partnerId));
            assertEquals(0, Db.count("SELECT COUNT(*) FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'LEGACY'", partnerId));
            assertEquals("PAID", Db.string("SELECT STATUS FROM ORDERS WHERE ORDER_ID = ?", tid + "-03"));   // LEGACY 가 아닌 행은 불변
        } finally {
            Db.execute(Db.resource("sql/legacy-job-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }
}
