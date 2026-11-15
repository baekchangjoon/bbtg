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
 * com.example.eclipse.OneShotMain#oneShot@0 (F9 1회 실행형, Spring 런타임 앱 안의 plain main, Eclipse · Java 8) — 테스트별 스키마(db_per_test)에서 main 을
 * 한 번 실행하고 종료 코드·업무 테이블·WireMock 요청 수를 본다. 실패 시나리오: oneshot_marker 행이 있으면 롤백 후 System.exit(2), 외부 호출 0.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class OneShotMainOneShotBatchBlackBoxTest {
    private static final String ENTRY = "one-shot-main-one-shot";                                  // batch-map file_stem

    @Test
    void oneShot_oneShot() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM oneshot_result");
        String stubId = WireMockStubs.register(Db.resource("wiremock/one-shot-partner-ok.json").replace("${TID}", tid));
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/one-shot-main-one-shot-setup.sql", J8.mapOf("TID", tid));    // oneshot_input 한 행
            BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, ENTRY, schema, J8.<String, String>mapOf(), Duration.ofMinutes(5));
            assertEquals(0, r.exitCode(), "exit_code.mapping: 0 = success");
            assertEquals(1, schema.db().count("SELECT COUNT(*) FROM oneshot_result WHERE payload = 'bbtg-payload'"), "내보낸 값 = oneshot_input 첫 행");
            assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/export"), "partner 호출 1회");
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM oneshot_result"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void oneShotFailure_oneShot() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM oneshot_result");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/one-shot-main-one-shot-setup.sql", J8.mapOf("TID", tid));
            schema.db().execute("INSERT INTO oneshot_marker (created_at) VALUES (NOW())");          // 표식 → 롤백 + System.exit(2)
            BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, ENTRY, schema, J8.<String, String>mapOf(), Duration.ofMinutes(5));
            assertEquals(2, r.exitCode(), "exit_code: System.exit(2)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM oneshot_result"), "대상 불변(롤백)");
            assertEquals(0, WireMockStubs.count("POST", "/t/" + tid + "/export"), "외부 호출 0");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM oneshot_result"), "override not effective: 기본 스키마 행 수 변화");
    }
}
