package com.example.dbjob.blackbox.diagnostic;

import static org.junit.jupiter.api.Assertions.assertTrue;

import com.example.dbjob.blackbox.DiagnosticSupport;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/**
 * E2E-D13 진단(REQ-350c, 수작성 — 생성 산출물 아님): 테스트별 스키마를 만들고 close() 를 우회해 남긴다.
 * 실행기 누수 검사가 exit 4 와 스키마 이름을 보고해야 한다(실행기는 지우지 않는다 — E2E 스크립트가 finally 에서 DROP).
 */
@Tag("diagnostic")
class LeakSchemaDiagnosticTest {

    @Test
    void leaveSchemaBehind() throws Exception {
        AutoCloseable schema = DiagnosticSupport.createSchema(DiagnosticSupport.nextTid());   // 의도적으로 close() 하지 않는다
        String name = DiagnosticSupport.schemaName(schema);
        System.out.println("BBTG_E2E_LEAK schema=" + name);
        assertTrue(name.contains("_T"), name);
    }
}
