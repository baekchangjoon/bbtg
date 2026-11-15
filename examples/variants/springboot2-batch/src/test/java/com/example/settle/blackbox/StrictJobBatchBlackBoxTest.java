package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * strictJob 블랙박스 테스트 — 미지정 키를 거부하는 validator(required=asOfDate, optional=dryRun) 때문에 실행 식별 키를 주입할 수 없다.
 * batch-map: identity_param=asOfDate(injected=false) → 테스트마다 고유한 기준일로 실행을 식별한다. parallel_safety=shared_scan → LEDGER READ_WRITE 락.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)          // 전역 락: Runner·테이블 미상 진입점(READ_WRITE)과 직렬화
@ResourceLock(value = "table:LEDGER", mode = ResourceAccessMode.READ_WRITE)
class StrictJobBatchBlackBoxTest {
    private static final String JOB = "strictJob";
    private static final String STEP = "closeLedgerStep";
    /** 같은 DB 에 메타 이력이 남은 채 run-batch-job 을 다시 돌려도(E2E 반복·assess-mutation) 기준일이 겹치지 않도록 JVM 기동 시각을 섞는다. */
    private static final long JVM_EPOCH_SECOND = Instant.now().getEpochSecond();

    /** 테스트별 고유 기준일: (JVM 기동 초 mod 80000) × 32 + (tid 일련번호 mod 32) 일 — 한 JVM 안의 실행이 32회 미만인 동안 충돌 없음. */
    private static String uniqueAsOfDate(String tid) {
        int seq = Integer.parseInt(tid.substring(tid.length() - 4));
        long day = Math.floorMod(JVM_EPOCH_SECOND, 80_000L) * 32 + (seq % 32);
        return LocalDate.of(1100, 1, 1).plusDays(day).toString();
    }

    private static long ledgers(String asOfDate, String closed) throws Exception {
        return Db.count("SELECT COUNT(*) FROM LEDGER WHERE AS_OF = ? AND CLOSED = ?", asOfDate, closed);
    }

    @Test
    void happyPath_closesOpenLedgers() throws Exception {
        String tid = BatchLauncher.nextTid();
        String asOfDate = uniqueAsOfDate(tid);
        Db.execute(Db.resource("sql/strict-job-setup.sql"), J8.mapOf("AS_OF", asOfDate, "TID", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.names=" + JOB, "asOfDate=" + asOfDate), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam("strictJob", "asOfDate", asOfDate);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, exec.step(STEP).readCount());        // CLOSED='N' 2건만 읽는다
            assertEquals(2, exec.step(STEP).writeCount());
            assertEquals(3, ledgers(asOfDate, "Y"));
            assertEquals(0, ledgers(asOfDate, "N"));
        } finally {
            Db.execute(Db.resource("sql/strict-job-teardown.sql"), J8.mapOf("AS_OF", asOfDate));
        }
    }

    @Test
    void errorPath_negativeBalance_fails() throws Exception {
        String tid = BatchLauncher.nextTid();
        String asOfDate = uniqueAsOfDate(tid);
        Db.execute(Db.resource("sql/strict-job-setup-negative.sql"), J8.mapOf("AS_OF", asOfDate, "TID", tid));
        try {
            BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.names=" + JOB, "asOfDate=" + asOfDate), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam("strictJob", "asOfDate", asOfDate);
            assertEquals("FAILED", exec.status());
            assertEquals(0, exec.step(STEP).writeCount());
            assertEquals(2, ledgers(asOfDate, "N"));               // 청크 롤백 — 양수 잔액 행도 마감되지 않는다
            assertEquals(0, ledgers(asOfDate, "Y"));
        } finally {
            Db.execute(Db.resource("sql/strict-job-teardown.sql"), J8.mapOf("AS_OF", asOfDate));
        }
    }

    @Test
    void invalidInput_missingAsOfDate() throws Exception {
        String tid = BatchLauncher.nextTid();
        String asOfDate = uniqueAsOfDate(tid);
        String dryRunToken = "D" + tid;                             // 허용 키(dryRun)에 고유 값을 실어 이 launch 를 식별한다
        Db.execute(Db.resource("sql/strict-job-setup.sql"), J8.mapOf("AS_OF", asOfDate, "TID", tid));
        try {
            AssertionError e = assertThrows(AssertionError.class, () -> {
                // validator(required=asOfDate)가 launch 전에 거부한다 — launch 반환값(exit code)은 단언하지 않는다
                BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.names=" + JOB, "dryRun=" + dryRunToken), Duration.ofMinutes(3));
                BatchMeta.findExecutionByParam("strictJob", "dryRun", dryRunToken);
            });
            assertTrue(e.getMessage().contains("메타 미기록"), e.getMessage());
            assertEquals(2, ledgers(asOfDate, "N"));               // 원장 불변
            assertEquals(1, ledgers(asOfDate, "Y"));
        } finally {
            Db.execute(Db.resource("sql/strict-job-teardown.sql"), J8.mapOf("AS_OF", asOfDate));
        }
    }
}
