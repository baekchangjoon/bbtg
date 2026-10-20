package com.example.dbjob.blackbox;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Tag;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * dbscheduler:partner-sync — 외부화 Schedules.parseSchedule("${app.dbs.sync-schedule}") recurring, 파트너 HTTP(WireMock, /t/{tid}/sync).
 * batch-map: isolation.mode=isolated_instance, trigger.mode=startup(대상 오버라이드 FIXED_DELAY|86400s — 기동 즉시 1회 실행).
 * setup·스텁은 인스턴스 기동 전에 끝낸다(DB4). 완료 뒤 다음 실행 시각 ≥ 완료 시각 + 86400초를 양성 단언하고 3 × 3초 재실행 없음을 관찰한다(REQ-373c).
 */
@Tag("dbjob")
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class DbschedulerPartnerSyncDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-partner-sync";

    @Test
    void success_dbschedulerPartnerSync() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/dbscheduler-partner-sync-setup.sql", Map.of("TID", tid));
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-partner-sync-partner-ok.json")).replace("${TID}", tid));
            try {
                try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                    DbJobEnv.Handle h = app.trigger();                                                      // startup 모드: 기동 즉시 실행분을 기다리는 핸들
                    DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));
                    assertTrue(c.succeeded(), c.toString());
                    assertEquals(2, s.db().count("SELECT COUNT(*) FROM PARTNER_SYNC WHERE partner_ref = ?", "PREF-" + tid));
                    assertEquals(2, WireMockStubs.count("POST", "/t/" + tid + "/sync"));
                    Instant done = utc(c.row().get("last_success"));
                    Instant next = utc(c.row().get("execution_time"));
                    assertFalse(next.isBefore(done.plusSeconds(86_400)), "다음 실행 " + next + " ≥ 완료 " + done + " + 86400초");
                    for (int i = 1; i <= 3; i++) {                                                           // 3 × 3초 관찰
                        Thread.sleep(3_000);
                        DbJobEnv.Completion again = app.awaitCompletion(h, Duration.ofSeconds(10));
                        assertEquals(c.row().get("last_success"), again.row().get("last_success"), "관찰 " + i + "회차: last_success 재변화(재실행)");
                    }
                    assertEquals(2, WireMockStubs.count("POST", "/t/" + tid + "/sync"));
                }
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }

    @Test
    void noTarget_dbschedulerPartnerSync() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/dbscheduler-partner-sync-setup-no-target.sql", Map.of("TID", tid));
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));     // DB3: 부정 단언 전 완료 장벽
                assertTrue(c.succeeded(), c.toString());
                assertEquals("PREV-REF", s.db().string("SELECT partner_ref FROM PARTNER_SYNC WHERE id = ?", tid + "-p9"));
                assertEquals(0, s.db().count("SELECT COUNT(*) FROM PARTNER_SYNC WHERE partner_ref IS NULL"));
                assertEquals(0, WireMockStubs.count("POST", "/t/" + tid + "/sync"));
            }
        }
    }

    @Test
    void externalDependencyError_dbschedulerPartnerSync_partner() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/dbscheduler-partner-sync-setup.sql", Map.of("TID", tid));
            String stub = WireMockStubs.register(Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-partner-sync-partner-unavailable.json")).replace("${TID}", tid));
            try {
                try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(10))) {
                    DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));
                    assertTrue(c.failed(), c.toString());                                                    // OnFailureReschedule: last_failure 변화
                    assertEquals(2, s.db().count("SELECT COUNT(*) FROM PARTNER_SYNC WHERE partner_ref IS NULL"), "실패한 동기화는 미완료로 남는다");
                    assertTrue(WireMockStubs.count("POST", "/t/" + tid + "/sync") >= 1, "파트너 호출 1회 이상");
                }
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }

    /** DATETIME 컬럼 값(드라이버에 따라 LocalDateTime/Timestamp) → UTC Instant. 세션 TZ 는 UTC(connectionTimeZone=UTC). */
    private static Instant utc(Object v) {
        if (v instanceof LocalDateTime l) return l.toInstant(ZoneOffset.UTC);
        if (v instanceof Timestamp t) return t.toInstant();
        return LocalDateTime.parse(String.valueOf(v).replace(' ', 'T')).toInstant(ZoneOffset.UTC);
    }
}
