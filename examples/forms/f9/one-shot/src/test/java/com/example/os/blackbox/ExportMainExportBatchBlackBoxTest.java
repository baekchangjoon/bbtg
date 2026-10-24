package com.example.os.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * com.example.os.ExportMain#export@0 (F9 1회 실행형, terminating) — 테스트별 스키마(db_per_test)에서 main 을 한 번 실행하고 종료 코드·업무 테이블·
 * WireMock 요청 수를 본다. 실패 시나리오(536d): export_marker 행이 있으면 롤백 후 System.exit(2), 외부 호출 0.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ExportMainExportBatchBlackBoxTest {
    private static final String ENTRY = "export-main-export";                                       // batch-map file_stem

    @Test
    void oneShot_export() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM export_result");
        String stubId = WireMockStubs.register(Db.resource("wiremock/export-partner-ok.json").replace("${TID}", tid));
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/export-main-export-setup.sql", Map.of("TID", tid));        // export_input 한 행
            BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, ENTRY, schema, Map.of(), Duration.ofMinutes(5));
            assertEquals(0, r.exitCode(), "exit_code.mapping: 0 = success");
            assertEquals(1, schema.db().count("SELECT COUNT(*) FROM export_result"), "내보낸 행 수");
            assertEquals(1, schema.db().count("SELECT COUNT(*) FROM export_result WHERE payload = 'bbtg-payload'"), "내보낸 값 = export_input 첫 행");
            assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/export"), "partner 호출 1회");   // HTTP effects (partner.base-url, POST — verifyCount 는 GET 만 센다)
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM export_result"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void oneShotFailure_export() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM export_result");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/export-main-export-setup.sql", Map.of("TID", tid));
            schema.db().execute("INSERT INTO export_marker (created_at) VALUES (NOW())");          // expected.marker_table 표식
            long before = schema.db().count("SELECT COUNT(*) FROM export_result");
            BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, ENTRY, schema, Map.of(), Duration.ofMinutes(5));
            assertEquals(2, r.exitCode(), "exit_code: System.exit(2)");
            assertEquals(before, schema.db().count("SELECT COUNT(*) FROM export_result"), "대상 불변(롤백)");
            assertEquals(0, WireMockStubs.count("POST", "/t/" + tid + "/export"), "외부 호출 0");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM export_result"), "override not effective: 기본 스키마 행 수 변화");
    }
}
