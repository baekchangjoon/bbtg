package com.example.mix.blackbox;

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
 * com.example.mix.StatsPoller#start@1 (F7 Boot, @PostConstruct STPE scheduleWithFixedDelay 600초 하드코딩) — 런처가 agent 로 첫 실행만 당긴다.
 * 무력화할 수 없는 동거 작업(CleanupJob#purge·LedgerLoop#init — cohabitants_uncontrolled)은 효과 테이블이 대상과 겹치지 않으므로
 * 대상 효과를 기동 직전 기준값 대비 증가분으로 단언한다. LedgerPoller(agent suppress)의 mix_ledger 는 LedgerLoop 도 쓰므로
 * plan-tests 가 coexisting_effect_zero 에서 뺐다(단언하지 않음). AuditPoller(agent suppress, 첫 지연 0초)의 mix_audit 은 0 을 단언한다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class StatsPollerStartScheduledBlackBoxTest {
    private static final String ENTRY = "stats-poller-start";                                      // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("mix_stats", null);

    @Test
    void executorAgent_collect() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM mix_stats");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "mix_stats 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM mix_stats WHERE created_at IS NOT NULL") >= 1, "mix_stats 효과 행");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM mix_audit"), "com.example.mix.AuditPoller#start@1 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM mix_stats"), "override not effective: 기본 스키마 행 수 변화");
    }
}
