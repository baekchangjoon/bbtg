package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * 스키마 누수 진단 (E2E-S14용 수작성 진단 — SKILL 생성 대상 아님. --include-tags diagnostic 일 때만 실행).
 * TestSchema 를 만들고 drop()/close() 를 의도적으로 생략한다 → run-scheduled-job 이 exit 4 로 잔존 스키마 이름을 출력하고 삭제하지 않아야 한다.
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class LeakDiagnosticTest {

    @Test
    void schemaLeft_whenDropOmitted() throws Exception {
        String tid = BatchLauncher.nextTid();
        TestSchema s = TestSchema.create(tid);                                   // 의도적 누수: try-with-resources·drop() 없음
        assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS"));
        System.out.println("LEAK_DIAGNOSTIC left " + s.name());
    }
}
