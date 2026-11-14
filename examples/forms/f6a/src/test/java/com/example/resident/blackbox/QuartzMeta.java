package com.example.resident.blackbox;
// bbtg-support-version: 4d
// bbtg support class — copied by generate-scheduled-tests

import java.sql.SQLException;
import java.time.Duration;
import java.time.Instant;
import java.util.List;

/** Quartz JDBC JobStore 관측·트리거 조정 (spec §2.4). 단언 근거는 업무 DB — FIRED_TRIGGERS 는 보조. */
final class QuartzMeta {
    private QuartzMeta() {}

    static String[] key(String triggerKey) { int d = triggerKey.indexOf('.'); return new String[]{triggerKey.substring(0, d), triggerKey.substring(d + 1)}; }

    static void awaitTriggerRow(SchemaDb db, String prefix, String triggerKey, Duration timeout) throws SQLException, InterruptedException {
        String[] k = key(triggerKey); Instant deadline = Instant.now().plus(timeout);
        while (Instant.now().isBefore(deadline)) {
            String state = db.string("SELECT TRIGGER_STATE FROM " + prefix(prefix) + "TRIGGERS WHERE TRIGGER_GROUP = ? AND TRIGGER_NAME = ?", k[0], k[1]);
            if ("WAITING".equals(state)) return;
            Thread.sleep(500);
        }
        throw new AssertionError("QRTZ_TRIGGERS 에 " + triggerKey + " 행 없음(또는 WAITING 아님) — 트리거 빈/프리픽스(" + prefix + ") 확인");
    }

    /** NEXT_FIRE_TIME 을 now 로 당긴다. WAITING 행이 0건이면 1초 뒤 재시도(최대 5회). 갱신 행 수 반환. */
    static int nudgeTrigger(SchemaDb db, String prefix, String triggerKey) throws SQLException, InterruptedException {
        String[] k = key(triggerKey);
        for (int attempt = 1; attempt <= 5; attempt++) {
            int n = db.update("UPDATE " + prefix(prefix) + "TRIGGERS SET NEXT_FIRE_TIME = ? WHERE TRIGGER_GROUP = ? AND TRIGGER_NAME = ? AND TRIGGER_STATE = 'WAITING'", System.currentTimeMillis(), k[0], k[1]);
            if (n > 0) return n;
            Thread.sleep(1_000);
        }
        return 0;
    }

    static List<String> firedTriggers(SchemaDb db, String prefix) throws SQLException, InterruptedException { return db.strings("SELECT TRIGGER_NAME FROM " + prefix(prefix) + "FIRED_TRIGGERS"); }

    // ── 4b: SCHED_NAME 오버로드 (spec §8.2) — 공유 JobStore 에서 다른 스케줄러의 같은 (group, name) 행을 건드리지 않는다 ──
    private static final java.util.regex.Pattern PREFIX = java.util.regex.Pattern.compile("[A-Za-z_][A-Za-z0-9_]*");
    /** 0행이면 1초 간격으로 다시 시도하는 횟수 (첫 시도 + NUDGE_RETRIES). */
    static final int NUDGE_RETRIES = 5;

    /** 테이블 접두는 SQL 문장에 그대로 들어가므로 식별자 형식만 허용한다 (fail closed). */
    static String prefix(String prefix) {
        if (prefix == null || !PREFIX.matcher(prefix).matches())
            throw new IllegalArgumentException("Quartz 테이블 접두 형식 오류: '" + prefix + "' (허용 [A-Za-z_][A-Za-z0-9_]*)");
        return prefix;
    }

    static void awaitTriggerRow(SchemaDb db, String prefix, String sched, String group, String name, Duration timeout) throws SQLException, InterruptedException {
        String sql = "SELECT TRIGGER_STATE FROM " + prefix(prefix) + "TRIGGERS WHERE SCHED_NAME = ? AND TRIGGER_GROUP = ? AND TRIGGER_NAME = ?";
        Instant deadline = Instant.now().plus(timeout);
        while (Instant.now().isBefore(deadline)) {
            if ("WAITING".equals(db.string(sql, sched, group, name))) return;
            Thread.sleep(500);
        }
        throw new AssertionError("QRTZ_TRIGGERS 에 " + sched + "/" + group + "." + name + " 행 없음(또는 WAITING 아님) — SCHED_NAME·트리거 키·프리픽스(" + prefix
                + ") 확인. 행 목록: " + rows(db, prefix));
    }

    /** NEXT_FIRE_TIME 을 now 로 당긴다 (spec §8.2 행 수 규칙): 1행이면 성공(1 반환). 0행이면 1초 간격 최대 NUDGE_RETRIES 회 재시도 후
     *  AssertionError("quartz nudge updated 0 rows …" + 그 스키마의 (SCHED_NAME, TRIGGER_GROUP, TRIGGER_NAME, TRIGGER_STATE) 목록).
     *  1보다 크면 재시도 없이 즉시 AssertionError("quartz nudge updated <n> rows (expected 1) …"). */
    static int nudgeTrigger(SchemaDb db, String prefix, String sched, String group, String name) throws SQLException, InterruptedException {
        String sql = "UPDATE " + prefix(prefix) + "TRIGGERS SET NEXT_FIRE_TIME = ? WHERE SCHED_NAME = ? AND TRIGGER_GROUP = ? AND TRIGGER_NAME = ? AND TRIGGER_STATE = 'WAITING'";
        String what = sched + "/" + group + "." + name;
        for (int attempt = 0; attempt <= NUDGE_RETRIES; attempt++) {
            if (attempt > 0) Thread.sleep(Long.getLong("test.scheduled.selftest.nudge-interval-ms", 1_000));   // selftest 전용 단축 (기본 1초 불변)
            int n = db.update(sql, System.currentTimeMillis(), sched, group, name);
            if (n == 1) return 1;
            if (n > 1) throw new AssertionError("quartz nudge updated " + n + " rows (expected 1) for " + what + " — 행 목록: " + rows(db, prefix));
        }
        throw new AssertionError("quartz nudge updated 0 rows for " + what + " after " + NUDGE_RETRIES + " retries — 행 목록: " + rows(db, prefix));
    }

    static List<String> firedTriggers(SchemaDb db, String prefix, String sched) throws SQLException, InterruptedException {
        return db.strings("SELECT TRIGGER_NAME FROM " + prefix(prefix) + "FIRED_TRIGGERS WHERE SCHED_NAME = ?", sched);
    }

    /** 진단: 그 스키마의 트리거 행 "(SCHED_NAME, TRIGGER_GROUP, TRIGGER_NAME, TRIGGER_STATE)" 목록. 조회 실패면 사유. */
    static String rows(SchemaDb db, String prefix) {
        try {
            return String.valueOf(db.strings("SELECT CONCAT('(', SCHED_NAME, ', ', TRIGGER_GROUP, ', ', TRIGGER_NAME, ', ', TRIGGER_STATE, ')') FROM "
                    + prefix(prefix) + "TRIGGERS ORDER BY SCHED_NAME, TRIGGER_GROUP, TRIGGER_NAME"));
        } catch (SQLException | RuntimeException e) {
            return "(조회 실패: " + e.getMessage() + ")";
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return "(조회 중 인터럽트)";
        }
    }

    /** 실제 SCHED_NAME 목록 — 정적 SCHED_NAME 이 틀려 준비(db_write)가 시한을 넘길 때의 진단 (spec §12). */
    static List<String> schedNames(SchemaDb db, String prefix) throws SQLException, InterruptedException {
        return db.strings("SELECT DISTINCT SCHED_NAME FROM " + prefix(prefix) + "TRIGGERS ORDER BY SCHED_NAME");
    }
}
