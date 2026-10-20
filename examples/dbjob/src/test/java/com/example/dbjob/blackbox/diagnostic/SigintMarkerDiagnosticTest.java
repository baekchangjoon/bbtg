package com.example.dbjob.blackbox.diagnostic;

import com.example.dbjob.blackbox.DiagnosticSupport;
import java.time.Duration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/**
 * E2E-D12 진단(REQ-351c, 수작성 — 생성 산출물 아님): 테스트별 스키마를 만들고 settle-daily 인스턴스가 running(준비·주차 완료)이 된 뒤
 * `BBTG_E2E_MARK ready`를 찍고 60초 기다린다. E2E 스크립트가 이 줄을 본 뒤 실행기에 SIGINT 를 보내 정리(exit 130, 잔존 0)를 확인한다.
 * 태그 sigint-diagnostic 으로 선택한다(diagnostic 도 함께 달아 기본 실행에서는 제외된다).
 */
@Tag("diagnostic")
@Tag("sigint-diagnostic")
class SigintMarkerDiagnosticTest {

    @Test
    void markReadyThenWait() throws Exception {
        String tid = DiagnosticSupport.nextTid();
        try (AutoCloseable schema = DiagnosticSupport.createSchema(tid);
             AutoCloseable app = DiagnosticSupport.startInstance(tid, "jobrunr-settle-daily", schema, Duration.ofSeconds(10))) {
            System.out.println("BBTG_E2E_MARK ready");
            System.out.flush();
            Thread.sleep(60_000);
        }
    }
}
