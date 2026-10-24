package com.example.cu.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.Duration;
import java.util.List;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * com.example.cu.ReportMain#report@0 (F9, cron-utils 설정 크론 report.cron) — 설정값 크론을 1회 발화 값으로 재정의한다.
 * 같은 main 의 audit@1·settle@2 크론 루프는 agent 가 억제한다. 실패 케이스 없음(externalized 엔트리는 1회 발화라 지속을 볼 수 없다 — plan notes).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ReportMainReportScheduledBlackBoxTest {
    private static final String ENTRY = "report-main-report";                                       // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("report_attempt", null);   // observe.target

    @Test
    void cronProperty_report() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM report_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--report.cron=${FIRE_CRON_UNIX}"))) {                                 // = expected.override_args, placeholder 그대로
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(100));
                assertTrue(seen - sut.baseline() >= 1, "report_attempt 증가분");
                sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1_000, sut.fireAt().toEpochMilli() + 30_000);
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM report_log") >= 1, "report_log 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "com.example.cu.ReportMain#audit@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_attempt"), "com.example.cu.ReportMain#settle@2 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM report_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }
}
