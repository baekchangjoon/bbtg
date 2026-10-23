package com.example.mix.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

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
 * com.example.mix.CleanupJob#purge (F6c Boot, @Scheduled 매분 cron 하드코딩) — 주입 경로(scheduled-inject)로 1회 호출한다.
 * 동거 F7 작업(AuditPoller 첫 지연 0초·LedgerPoller·StatsPoller 600초, STPE 하드코딩)은 batch-map 에서 agent suppress 대상이다(injection.mode = agent) —
 * InvokeLauncher 가 bbtg agent 를 붙여 주입 컨테이너 안에서도 막는다. 사후 단언은 plan expected.coexisting_effect_zero(AuditPoller·StatsPoller)를 따른다 —
 * LedgerPoller 효과 테이블 mix_ledger 는 무력화 불가 동거 LedgerLoop(F6a, cohabitants_uncontrolled)도 쓰므로 plan 이 뺐다.
 * AuditPoller 는 기동 즉시 mix_audit 에 쓰므로 agent 가 붙지 않으면 mix_audit 0 단언이 실패한다(음성 대조).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class CleanupJobPurgeScheduledBlackBoxTest {
    private static final String TARGET = "com.example.mix.CleanupJob#purge";

    @Test
    void happyPath_purge_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/cleanup-job-purge-setup.sql", Map.of("TID", tid));                // 지난 행 2건 + 미래 행 1건
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM mix_cleanup"), "지난 행만 삭제");
            assertEquals(1, s.db().count("SELECT COUNT(*) FROM mix_cleanup WHERE created_at > NOW(3)"), "미래 행은 남음");
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM mix_audit"), "com.example.mix.AuditPoller#start@1 무력화");
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM mix_stats"), "com.example.mix.StatsPoller#start@1 무력화");
        }
    }

    @Test
    void noTarget_purge() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {                                                  // 대상 0행: setup 없음
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, TARGET,
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());                                                   // 변경 0, OK
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM mix_cleanup"), "대상 0행 그대로");
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM mix_audit"), "com.example.mix.AuditPoller#start@1 무력화");
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM mix_stats"), "com.example.mix.StatsPoller#start@1 무력화");
        }
    }
}
