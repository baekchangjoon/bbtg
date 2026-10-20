package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * dbscheduler:rebuild-cache — Tasks.oneTime("rebuild-cache")(void), UPDATE CACHE_STATS SET rebuilds = rebuilds + 1 (집계, tid 상관 없음).
 * batch-map: inspect-batch --dbjob-isolation serialized 강제 → isolation.mode=serialized(공유 SUT, WRITE 락으로 직렬, 기준선 차분 단언).
 * 기본 판정(isolated_instance)의 집계 정확값 테스트는 DbschedulerRebuildCacheIsolatedDbJobBlackBoxTest 로 나눈다(진입점당 isolation 이 하나).
 * serializedDelta_…_burst 는 계획(plan-tests) 3케이스에 더한 E2E-D8 용 사례다(동시 3건 INSERT → 차분 3, 4개 테스트 비중첩 판정).
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "dbjob:dbscheduler:rebuild-cache", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:CACHE_STATS", mode = ResourceAccessMode.READ_WRITE)
class DbschedulerRebuildCacheDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-rebuild-cache";

    @Test
    void success_dbschedulerRebuildCache() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-rebuild-cache-setup.sql", Map.of("TID", tid));                    // 집계 대상 행 보장
        long before = db.count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", null);                         // void 데이터
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());
            long after = db.count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
            assertEquals(1, after - before);
        } finally {
            DbJobEnv.cleanup(db, h);
        }
    }

    @Test
    void noTarget_dbschedulerRebuildCache() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-rebuild-cache-setup.sql", Map.of("TID", tid));
        long saved = db.count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
        db.update("DELETE FROM CACHE_STATS WHERE id = 1");                                               // 대상 0행 (WRITE 락 안에서만)
        long before = db.count("SELECT COUNT(*) FROM CACHE_STATS");
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", null);
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));            // DB3: 부정 단언 전 완료 장벽
            assertTrue(c.succeeded(), c.toString());
            long after = db.count("SELECT COUNT(*) FROM CACHE_STATS");
            assertEquals(0, after - before, "대상 행이 없으면 갱신 0");
        } finally {
            DbJobEnv.cleanup(db, h);
            db.update("INSERT INTO CACHE_STATS (id, rebuilds) SELECT 1, ? FROM DUAL WHERE NOT EXISTS (SELECT 1 FROM CACHE_STATS WHERE id = 1)", saved);
            db.executeFile("sql/dbscheduler-rebuild-cache-teardown.sql", Map.of("TID", tid));
        }
    }

    @Test
    void serializedDelta_dbschedulerRebuildCache() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-rebuild-cache-setup.sql", Map.of("TID", tid));                    // 집계 대상 행 보장
        long before = db.count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
        DbJobEnv.Handle h1 = DbJobEnv.insertOneTime(db, STEM, tid + "-1", null);
        DbJobEnv.Handle h2 = null;
        try {
            DbJobEnv.Completion c1 = DbJobEnv.awaitCompletion(db, h1, Duration.ofSeconds(30));
            assertTrue(c1.succeeded(), c1.toString());
            h2 = DbJobEnv.insertOneTime(db, STEM, tid + "-2", null);                                    // 연속 2회 — 차분이 실행 수와 같다
            DbJobEnv.Completion c2 = DbJobEnv.awaitCompletion(db, h2, Duration.ofSeconds(30));
            assertTrue(c2.succeeded(), c2.toString());
            long after = db.count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
            assertEquals(2, after - before);
        } finally {
            DbJobEnv.cleanup(db, h1);
            if (h2 != null) DbJobEnv.cleanup(db, h2);
        }
    }

    @Test
    void serializedDelta_dbschedulerRebuildCache_burst() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        db.executeFile("sql/dbscheduler-rebuild-cache-setup.sql", Map.of("TID", tid));                    // 집계 대상 행 보장
        long before = db.count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
        DbJobEnv.Handle h1 = DbJobEnv.insertOneTime(db, STEM, tid + "-1", null);                        // 동시 3건 — 집계 갱신이 서로를 덮지 않는다
        DbJobEnv.Handle h2 = DbJobEnv.insertOneTime(db, STEM, tid + "-2", null);
        DbJobEnv.Handle h3 = DbJobEnv.insertOneTime(db, STEM, tid + "-3", null);
        try {
            assertTrue(DbJobEnv.awaitCompletion(db, h1, Duration.ofSeconds(30)).succeeded());
            assertTrue(DbJobEnv.awaitCompletion(db, h2, Duration.ofSeconds(30)).succeeded());
            assertTrue(DbJobEnv.awaitCompletion(db, h3, Duration.ofSeconds(30)).succeeded());
            long after = db.count("SELECT rebuilds FROM CACHE_STATS WHERE id = 1");
            assertEquals(3, after - before);
        } finally {
            DbJobEnv.cleanup(db, h1);
            DbJobEnv.cleanup(db, h2);
            DbJobEnv.cleanup(db, h3);
        }
    }
}
