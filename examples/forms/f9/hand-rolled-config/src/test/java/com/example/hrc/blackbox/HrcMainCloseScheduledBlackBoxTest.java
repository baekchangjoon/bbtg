package com.example.hrc.blackbox;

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
 * com.example.hrc.HrcMain#close@0 (F9, hand_rolled — 설정 close.time(HH:mm) 과 비교) — 설정값을 1회 발화 시각으로 재정의한다
 * (런처가 overrides[].via = overlay_file 로 app.properties 사본에 넣는다). 실패 케이스 없음(예외를 잡는 루프 — plan notes).
 */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class HrcMainCloseScheduledBlackBoxTest {
    private static final String ENTRY = "hrc-main-close";                                           // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("hrc_close", null);

    @Test
    void clockProperty_close() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM hrc_close");
        try (TestSchema schema = TestSchema.create(tid)) {
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    List.of("--close.time=${FIRE_TIME}"))) {                                        // = expected.override_args, placeholder 그대로
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(100));
                assertTrue(seen - sut.baseline() >= 1, "hrc_close 증가분");
                sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1_000, sut.fireAt().toEpochMilli() + 30_000);
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM hrc_close") >= 1, "hrc_close 효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM hrc_error"), "표식 없음 → 오류 행 0");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM hrc_close"), "override not effective: 기본 스키마 행 수 변화");
    }
}
