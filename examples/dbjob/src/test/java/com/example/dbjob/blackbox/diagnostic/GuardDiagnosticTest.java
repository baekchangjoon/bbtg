package com.example.dbjob.blackbox.diagnostic;

import static org.junit.jupiter.api.Assertions.fail;

import com.example.dbjob.blackbox.DiagnosticSupport;
import java.time.Duration;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;

/**
 * E2E-D9② 진단(REQ-337f, 수작성 — 생성 산출물 아님): batch-map 사본(test.dbjob.batch-map-dir)의 동거 하드코딩 cron 이 기동~주차 구간 안에
 * 발화하도록 바뀐 상태에서 settle-daily 인스턴스를 띄우려 한다. 런타임 가드가 컨테이너를 띄우지 않고 AssertionError("동거 하드코딩 스케줄 …")를
 * 던져야 하며, 그 메시지를 `BBTG_E2E_GUARD <메시지>`로 남기고 통과한다. 가드가 발동하지 않으면(인스턴스가 기동되면) 실패한다.
 */
@Tag("diagnostic")
class GuardDiagnosticTest {

    @Test
    void coexistingCronGuardBlocksStart() throws Exception {
        String tid = DiagnosticSupport.nextTid();
        try (AutoCloseable schema = DiagnosticSupport.createSchema(tid)) {
            try (AutoCloseable app = DiagnosticSupport.startInstance(tid, "jobrunr-settle-daily", schema, Duration.ofSeconds(10))) {
                fail("동거 가드가 발동하지 않음 — 인스턴스가 기동됨");
            } catch (AssertionError e) {
                if (!String.valueOf(e.getMessage()).contains("동거 하드코딩 스케줄")) throw e;
                System.out.println("BBTG_E2E_GUARD " + e.getMessage());
                System.out.flush();
            }
        }
    }
}
