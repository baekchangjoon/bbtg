package com.example.hr.blackbox;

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

/** R-F4 음성(시계 이동) — 테스트가 시계 이동 설정(--bbtg.clock.target)을 직접 넘긴다. R-F4 만 위반해야 한다. */
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class HrMainCloseScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("hr_close", null);

    @Test
    void clockShift_close() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/hr-main-close-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "hr-main-close", schema, TARGET, List.of("--bbtg.clock.target=02:00"))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(120));
                assertTrue(seen - sut.baseline() >= 1, "hr_close 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM hr_close") >= 1, "효과 행 수");
            }
        }
    }
}
