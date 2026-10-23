package com.example.jx.blackbox;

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
 * 진단(음성) — com.example.jx.IgnoreMain#main@1. 정적으로는 Main#main@1 과 같은 재정의 경로로 지원되지만, 앱이 시작할 때
 * {@code System.setProperty("tick.period.ms", "3600000")} 로 주기 재정의를 덮어쓴다. 첫 지연 재정의(executorProperty_tick)는 먹으므로 통과하고,
 * 주기 축소(periodShrink_tick)는 두 번째 실행이 창 안에 오지 않아 "override not effective" 로 실패해야 한다.
 * 기본 실행에서 빠지고 E2E-F8 이 {@code --include-tags diagnostic} 으로 실행해 실패 메시지를 확인한다.
 */
@Tag("diagnostic")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class IgnoreMainMainScheduledBlackBoxTest {
    private static final String ENTRY = "ignore-main-main";                                        // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("tick_log", null);

    @Test
    void executorProperty_tick() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM tick_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of("--tick.initial.ms=0"))) {   // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "tick_log 증가분");
                sut.assertFiredWithin(sut.startedAt().toEpochMilli() + 0, sut.readyAt().toEpochMilli() + 0 + 300_000);   // 재정의 지연 0, 주기 600000ms(기본)의 50%
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM tick_log WHERE created_at IS NOT NULL") >= 1, "tick_log 효과 행");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM tick_log"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void periodShrink_tick() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM tick_log");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--tick.initial.ms=0", "--tick.period.ms=7500"))) {                       // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));                         // 첫 실행(지연 0)은 재정의가 먹는다
                assertTrue(seen - sut.baseline() >= 1, "tick_log 첫 실행");
                long deadline = System.currentTimeMillis() + 30_000;                                 // expected.window_s — 주기 7500ms 면 이 안에 두 번 이상
                while (schema.db().count("SELECT COUNT(*) FROM tick_log") - sut.baseline() < 2 && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                }
                assertTrue(schema.db().count("SELECT COUNT(*) FROM tick_log") - sut.baseline() >= 2,
                        "override not effective: --tick.period.ms=7500 인데 30초 안에 두 번째 실행이 없음 (앱이 주기 키를 덮어씀)");
            }
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM tick_log"), "override not effective: 기본 스키마 행 수 변화");
    }
}
