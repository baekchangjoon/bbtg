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
 * PurgeRunner(ApplicationRunner + ExitCodeGenerator) 블랙박스 테스트 — Spring Batch 메타가 없으므로 업무 테이블(O3)과 exit code(보조)로 판정한다.
 * Runner 는 STATUS='EXPIRED' 전체를 지우므로(파티션 키 없음) ORDERS READ_WRITE 락으로 ORDERS 를 쓰는 Job 테스트와 직렬화한다.
 * batch-map 의 parallel_safety.tables 가 비어 있으므로(Runner) batch:global READ_WRITE 전역 락도 함께 단다.
 * 여러 Job 이 등록돼 있어 spring.batch.job.enabled=false 로 Job 자동 실행을 끈다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ_WRITE)   // batch-map tables=[] (Runner 는 테이블을 정적으로 판정하지 않음) → 전역 락 (BB4)
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ_WRITE)
class PurgeRunnerRunBlackBoxTest {

    private static long orders(String partnerId, String status) throws Exception {
        return Db.count("SELECT COUNT(*) FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = ?", partnerId, status);
    }

    @Test
    void happyPath_purge_deletesExpired() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(Db.resource("sql/purge-runner-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.enabled=false", "--mode=purge"), Duration.ofMinutes(3));

            assertEquals(0, orders(partnerId, "EXPIRED"));      // 삭제 행수 2 = 시드 EXPIRED 2건이 모두 사라짐
            assertEquals(1, orders(partnerId, "PAID"));         // EXPIRED 가 아닌 행은 보존
            assertEquals(0, r.exitCode());
        } finally {
            Db.execute(Db.resource("sql/purge-runner-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }

    @Test
    void happyPath_dryRun_deletesNothing() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(Db.resource("sql/purge-runner-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.enabled=false", "--mode=dry-run"), Duration.ofMinutes(3));

            assertEquals(2, orders(partnerId, "EXPIRED"));
            assertEquals(1, orders(partnerId, "PAID"));
            assertEquals(0, r.exitCode());
        } finally {
            Db.execute(Db.resource("sql/purge-runner-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }

    @Test
    void errorPath_unknownMode_exit2_ordersUnchanged() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(Db.resource("sql/purge-runner-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            long totalBefore = Db.count("SELECT COUNT(*) FROM ORDERS");

            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("--spring.batch.job.enabled=false", "--mode=archive"), Duration.ofMinutes(3));

            assertEquals(2, r.exitCode());                       // exit_code.generator=ExitCodeGenerator → 알 수 없는 mode 는 2
            assertEquals(totalBefore, Db.count("SELECT COUNT(*) FROM ORDERS"));   // ORDERS READ_WRITE 락 아래라 전체 건수 비교가 유효
            assertEquals(2, orders(partnerId, "EXPIRED"));
        } finally {
            Db.execute(Db.resource("sql/purge-runner-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }
}
