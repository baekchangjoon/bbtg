package com.example.hr.blackbox;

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
 * com.example.hr.HrMain#close@0 (F9, hand_rolled — LocalTime.of(2, 0) 과 분 단위 비교) — 런처가 batch-map agent.clock 으로 앱 범위 시계를 앞당긴다.
 * 시계 이동 중에는 앱이 쓴 시각 컬럼을 실제 시각과 비교하지 않는다 — 행 수만 단언한다.
 * 실패 시나리오(536d, propagates): hr_marker 행이 있으면 close() 예외가 main 을 끝내 JVM 이 비0 으로 종료한다. 대조군은 표식만 없고 계속 실행 중이다.
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class HrMainCloseScheduledBlackBoxTest {
    private static final String ENTRY = "hr-main-close";                                            // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("hr_attempt", null);

    @Test
    void clockShift_close() throws Exception {                                                       // trigger.kind = clock.hardcoded: 시계 이동은 런처 몫
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM hr_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(40));
                assertTrue(seen - sut.baseline() >= 1, "hr_attempt 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM hr_close") >= 1, "hr_close 행 수만 단언한다 — 시각 컬럼을 실제 시각과 비교하지 않는다");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM hr_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureStops_close() throws Exception {                                                     // hand_rolled propagates
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM hr_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/hr-main-close-setup.sql", Map.of("TID", tid));             // hr_marker 표식 행
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of())) {
                sut.awaitEffect(TARGET, 1, Duration.ofSeconds(40));
                long deadline = System.currentTimeMillis() + 40_000;                                 // window_s 리터럴
                String state = sut.containerState();
                while (!state.startsWith("exited") && System.currentTimeMillis() < deadline) {
                    Thread.sleep(500);
                    state = sut.containerState();
                }
                assertTrue(state.startsWith("exited") && !state.endsWith(" 0"), "컨테이너 종료·종료 코드 ≠ 0: " + state);
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM hr_close"), "표식이 있으면 hr_close 없음");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM hr_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void failureControl_close() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM hr_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {                                          // 표식 행 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(40));
                assertTrue(seen - sut.baseline() >= 1, "대조군: hr_attempt 증가분");
                String state = sut.containerState();
                assertTrue(state.startsWith("running"), "대조군: 표식 없으면 계속 실행 중: " + state);
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM hr_close") >= 1, "hr_close 효과 행 (SB2 DB 단언)");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM hr_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }
}
