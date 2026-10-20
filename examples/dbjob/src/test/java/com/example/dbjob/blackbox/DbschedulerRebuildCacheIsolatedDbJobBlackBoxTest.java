package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * dbscheduler:rebuild-cache 기본 판정(isolated_instance — 상관 없음 + 스키마 격리 가능)의 집계 테스트.
 * 테스트별 스키마는 CACHE_STATS 초기 행 (1, 0)에서 시작하므로 집계값을 정확히 단언한다(REQ-377c).
 * 고정 batch-map 은 serialized 강제 판정이라(DbschedulerRebuildCacheDbJobBlackBoxTest) 같은 진입점 락을 함께 단다 — 두 클래스는 실행기 호출을 나눈다.
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "dbjob:dbscheduler:rebuild-cache", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:CACHE_STATS", mode = ResourceAccessMode.READ_WRITE)
class DbschedulerRebuildCacheIsolatedDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-rebuild-cache";

    @Test
    void aggregate_rebuildCache() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/dbscheduler-rebuild-cache-setup.sql", Map.of("TID", tid));            // 집계 대상 행 보장(새 스키마는 이미 (1, 0))
            long before = s.db().count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                DbJobEnv.Handle h1 = app.trigger();                                                     // one-time 행 <tid>-1 (void 데이터)
                DbJobEnv.Handle h2 = app.trigger();                                                     // <tid>-2
                DbJobEnv.Handle h3 = app.trigger();                                                     // <tid>-3
                assertTrue(app.awaitCompletion(h1, Duration.ofSeconds(60)).succeeded());
                assertTrue(app.awaitCompletion(h2, Duration.ofSeconds(60)).succeeded());
                assertTrue(app.awaitCompletion(h3, Duration.ofSeconds(60)).succeeded());
                long after = s.db().count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
                assertEquals(3, after - before);
                assertEquals(3, s.db().count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1"), "새 스키마의 집계값은 실행 수와 정확히 같다");
            }
        }
    }
}
