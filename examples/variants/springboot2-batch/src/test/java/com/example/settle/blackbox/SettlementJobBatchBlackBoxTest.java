package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.math.BigDecimal;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * settlementJob 블랙박스 테스트 — 배치를 별도 컨테이너로 1회씩 실행하고 메타테이블(O2)·업무 테이블(O3)·WireMock(O4)으로 단언한다.
 * batch-map: parallel_safety=partitioned(partnerId) → 접근 테이블 모두 READ 락, identity_param=bbtg.tid(주입),
 * external_isolation=url_prefix(settlement.rate-url) → 실행 args 로 http://wiremock:8080/t/&lt;tid&gt; 를 넘긴다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)          // 전역 락: Runner·테이블 미상 진입점(READ_WRITE)과 직렬화
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:PARTNER", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:SETTLEMENT", mode = ResourceAccessMode.READ)
class SettlementJobBatchBlackBoxTest {
    private static final String JOB = "settlementJob";
    private static final String STEP = "settleStep";

    /** 실행 args: Job 이름 + identity(bbtg.tid) + URL 프리픽스 오버라이드 + 케이스별 JobParameter. */
    private static List<String> jobArgs(String tid, String... jobParams) {
        List<String> args = new ArrayList<>(J8.listOf("--spring.batch.job.names=" + JOB, "bbtg.tid=" + tid,
                "--settlement.rate-url=http://wiremock:8080/t/" + tid));
        args.addAll(J8.listOf(jobParams));
        return args;
    }

    private static String stub(String file, String tid) throws Exception {
        return WireMockStubs.register(Db.resource("wiremock/" + file).replace("${TID}", tid));
    }

    private static String unavailableStub(String tid, String orderId) throws Exception {
        return WireMockStubs.register(Db.resource("wiremock/settlement-job-rate-unavailable.json")
                .replace("${TID}", tid).replace("${ORDER_ID}", orderId));
    }

    private static void insertOrder(String orderId, String partnerId, int amount, String status) throws Exception {
        Db.update("INSERT INTO ORDERS (ORDER_ID, PARTNER_ID, AMOUNT, CURRENCY, STATUS) VALUES (?, ?, ?, 'USD', ?)", orderId, partnerId, amount, status);
    }

    private static void cleanup(List<String> stubIds, String partnerId) throws Exception {
        for (String id : stubIds) {
            WireMockStubs.remove(id);
        }
        Db.execute(Db.resource("sql/settlement-job-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
    }

    private static long settlementRows(String partnerId) throws Exception {
        return Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE PARTNER_ID = ?", partnerId);
    }

    private static BigDecimal settled(String column, String orderId) throws Exception {
        return Db.decimal("SELECT " + column + " FROM SETTLEMENT WHERE ORDER_ID = ?", orderId);
    }

    @Test
    void happyPath_paidOrders_settled() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            stubs.add(stub("settlement-job-rate-success.json", tid));

            BatchLauncher.Result r = BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            BatchMeta.Step step = exec.step(STEP);
            assertEquals(3, step.readCount());
            assertEquals(3, step.writeCount());
            assertEquals(0, step.filterCount());
            assertEquals(0, step.processSkipCount());
            assertEquals(3, settlementRows(partnerId));
            assertEquals(0, new BigDecimal("1350000.00").compareTo(settled("AMOUNT_KRW", tid + "-01")));
            assertEquals(0, new BigDecimal("2700000.00").compareTo(settled("AMOUNT_KRW", tid + "-02")));
            assertEquals(0, new BigDecimal("4050000.00").compareTo(settled("AMOUNT_KRW", tid + "-03")));
            assertEquals(0, new BigDecimal("1350.0000").compareTo(settled("RATE", tid + "-01")));
            assertEquals(0, BigDecimal.ZERO.compareTo(Db.decimal("SELECT SUM(FEE_KRW) FROM SETTLEMENT WHERE PARTNER_ID = ?", partnerId)));
            assertEquals(0, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE ORDER_ID = ?", tid + "-04"));   // CANCELLED 는 Reader 조건 밖
            WireMockStubs.verifyCount(3, "/t/" + tid + "/rates/USD");
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void happyPath_highAmount_feeApplied() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup-partner.sql"), J8.mapOf("PARTNER_ID", partnerId));
        try {
            insertOrder(tid + "-01", partnerId, 100000, "PAID");      // 경계값: amount == fee-threshold → 수수료 부과
            insertOrder(tid + "-02", partnerId, 100001, "PAID");      // 수수료 반올림(HALF_UP) 관측: 135001350.00 × 0.0333 = 4495544.955
            stubs.add(stub("settlement-job-rate-success.json", tid));

            BatchLauncher.Result r = BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, exec.step(STEP).writeCount());
            assertEquals(0, new BigDecimal("135000000.00").compareTo(settled("AMOUNT_KRW", tid + "-01")));
            assertEquals(0, new BigDecimal("4495500.00").compareTo(settled("FEE_KRW", tid + "-01")));
            assertEquals(0, new BigDecimal("135001350.00").compareTo(settled("AMOUNT_KRW", tid + "-02")));
            assertEquals(0, new BigDecimal("4495544.96").compareTo(settled("FEE_KRW", tid + "-02")));
            WireMockStubs.verifyCount(2, "/t/" + tid + "/rates/USD");
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void happyPath_lowAmount_noFee() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup-partner.sql"), J8.mapOf("PARTNER_ID", partnerId));
        try {
            insertOrder(tid + "-01", partnerId, 99999, "PAID");       // 경계 바로 아래: 수수료 면제
            stubs.add(stub("settlement-job-rate-success.json", tid));

            BatchLauncher.Result r = BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(1, exec.step(STEP).writeCount());
            assertEquals(0, new BigDecimal("134998650.00").compareTo(settled("AMOUNT_KRW", tid + "-01")));
            assertEquals(0, new BigDecimal("0.00").compareTo(settled("FEE_KRW", tid + "-01")));
            WireMockStubs.verifyCount(1, "/t/" + tid + "/rates/USD");
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void happyPath_otherPartnerFiltered() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        String otherCasePartner = partnerId.toLowerCase();             // utf8mb4_0900_ai_ci: Reader WHERE 는 통과, Processor equals 는 불일치 → 필터
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup-partner.sql"), J8.mapOf("PARTNER_ID", partnerId));
        try {
            insertOrder(tid + "-01", partnerId, 1000, "PAID");
            insertOrder(tid + "-02", partnerId, 2000, "PAID");
            insertOrder(tid + "-03", otherCasePartner, 3000, "PAID");
            stubs.add(stub("settlement-job-rate-success.json", tid));

            BatchLauncher.Result r = BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            BatchMeta.Step step = exec.step(STEP);
            assertEquals(3, step.readCount());
            assertEquals(1, step.filterCount());
            assertEquals(2, step.writeCount());
            assertEquals(0, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE ORDER_ID = ?", tid + "-03"));
            assertEquals(1, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE ORDER_ID = ?", tid + "-01"));
            WireMockStubs.verifyCount(2, "/t/" + tid + "/rates/USD");          // 필터된 행은 환율을 조회하지 않는다
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void skipPath_rateUnavailable_withinLimit() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            stubs.add(stub("settlement-job-rate-success.json", tid));
            stubs.add(unavailableStub(tid, tid + "-02"));               // 1건만 503 → RateUnavailableException → skip

            BatchLauncher.Result r = BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            BatchMeta.Step step = exec.step(STEP);
            assertEquals(3, step.readCount());
            assertEquals(1, step.processSkipCount());
            assertEquals(2, step.writeCount());
            assertEquals(2, settlementRows(partnerId));
            assertEquals(0, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE ORDER_ID = ?", tid + "-02"));
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void skipPath_rateUnavailable_overLimit() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup-partner.sql"), J8.mapOf("PARTNER_ID", partnerId));
        try {
            for (int i = 1; i <= 11; i++) {                               // skipLimit(10) 초과
                String orderId = tid + String.format("-%02d", i);
                insertOrder(orderId, partnerId, 1000, "PAID");
                stubs.add(unavailableStub(tid, orderId));
            }

            BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("FAILED", exec.status());
            assertEquals("FAILED", exec.exitCode());
            assertTrue(exec.step(STEP).rollbackCount() >= 1, "rollbackCount=" + exec.step(STEP).rollbackCount());
            assertEquals(0, settlementRows(partnerId));
            int rateCalls = WireMockStubs.count("/t/" + tid + "/rates/USD");     // 11건 모두 503 — fault-tolerant 재처리로 11회 이상 호출될 수 있다
            assertTrue(rateCalls >= 11, "WireMock 503 호출 수=" + rateCalls);
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void errorPath_missingPartnerId_jobFails() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            stubs.add(stub("settlement-job-rate-success.json", tid));

            AssertionError e = assertThrows(AssertionError.class, () -> {
                // validator(required=partnerId)가 launch 전에 거부한다 — launch 반환값(exit code)은 단언하지 않는다
                BatchLauncher.launch(tid, jobArgs(tid), Duration.ofMinutes(3));
                BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            });
            assertTrue(e.getMessage().contains("메타 미기록"), e.getMessage());
            assertEquals(0, settlementRows(partnerId));
            assertEquals(3, Db.count("SELECT COUNT(*) FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID'", partnerId));
            WireMockStubs.verifyCount(0, "/t/" + tid + "/rates/USD");
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void invalidInput_emptyPartnerId() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            stubs.add(stub("settlement-job-rate-success.json", tid));

            // DefaultJobParametersValidator 는 키 존재만 검사한다(Spring Batch 5.1) → 빈 값은 launch 되고 Reader WHERE PARTNER_ID = '' 가 0행
            BatchLauncher.Result r = BatchLauncher.launch(tid, jobArgs(tid, "partnerId="), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(0, exec.step(STEP).readCount());
            assertEquals(0, exec.step(STEP).writeCount());
            assertEquals(0, settlementRows(partnerId));
            WireMockStubs.verifyCount(0, "/t/" + tid + "/rates/USD");
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void errorPath_partnerNotRegistered_highAmount_jobFails() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        try {
            insertOrder(tid + "-01", partnerId, 150000, "PAID");      // PARTNER 행 없음 → 수수료율 null → 고액 분기에서 실패 (skip 대상 아님)
            stubs.add(stub("settlement-job-rate-success.json", tid));

            BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("FAILED", exec.status());
            assertEquals(0, exec.step(STEP).writeCount());
            assertEquals(0, settlementRows(partnerId));
        } finally {
            cleanup(stubs, partnerId);
        }
    }

    @Test
    void errorPath_rateBadRequest_jobFails() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        List<String> stubs = new ArrayList<>();
        Db.execute(Db.resource("sql/settlement-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        try {
            stubs.add(stub("settlement-job-rate-bad-request.json", tid));   // 4xx 는 RateClient 가 변환하지 않는다 → skip 대상 아님 → Step 실패

            BatchLauncher.launch(tid, jobArgs(tid, "partnerId=" + partnerId), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam(JOB, "bbtg.tid", tid);
            assertEquals("FAILED", exec.status());
            assertEquals(0, exec.step(STEP).processSkipCount());
            assertEquals(0, exec.step(STEP).writeCount());
            assertEquals(0, settlementRows(partnerId));
        } finally {
            cleanup(stubs, partnerId);
        }
    }
}
