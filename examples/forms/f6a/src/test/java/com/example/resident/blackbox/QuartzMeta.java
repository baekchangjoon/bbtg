package com.example.resident.blackbox;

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
            String state = db.string("SELECT TRIGGER_STATE FROM " + prefix + "TRIGGERS WHERE TRIGGER_GROUP = ? AND TRIGGER_NAME = ?", k[0], k[1]);
            if ("WAITING".equals(state)) return;
            Thread.sleep(500);
        }
        throw new AssertionError("QRTZ_TRIGGERS 에 " + triggerKey + " 행 없음(또는 WAITING 아님) — 트리거 빈/프리픽스(" + prefix + ") 확인");
    }

    /** NEXT_FIRE_TIME 을 now 로 당긴다. WAITING 행이 0건이면 1초 뒤 재시도(최대 5회). 갱신 행 수 반환. */
    static int nudgeTrigger(SchemaDb db, String prefix, String triggerKey) throws SQLException, InterruptedException {
        String[] k = key(triggerKey);
        for (int attempt = 1; attempt <= 5; attempt++) {
            int n = db.update("UPDATE " + prefix + "TRIGGERS SET NEXT_FIRE_TIME = ? WHERE TRIGGER_GROUP = ? AND TRIGGER_NAME = ? AND TRIGGER_STATE = 'WAITING'", System.currentTimeMillis(), k[0], k[1]);
            if (n > 0) return n;
            Thread.sleep(1_000);
        }
        return 0;
    }

    static List<String> firedTriggers(SchemaDb db, String prefix) throws SQLException, InterruptedException { return db.strings("SELECT TRIGGER_NAME FROM " + prefix + "FIRED_TRIGGERS"); }
}
