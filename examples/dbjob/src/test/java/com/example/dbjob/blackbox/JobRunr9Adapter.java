package com.example.dbjob.blackbox;
// bbtg-support-version: 4d

import java.sql.Timestamp;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.*;

/** JobRunr 9.x 어댑터(Python jobrunr_v9 와 SQL·능력 parity). 테이블·상태 값·SQL 은 여기에만 둔다 (bbtg 지원 클래스 — generate-dbjob-tests 가 복사). */
public final class JobRunr9Adapter implements DbJobAdapter {
    private static final String KIND = "jobrunr.recurring";
    private static final String FIRST_FAILURE_MARKER = "FailedState";

    public static void main(String[] args) throws Exception { DbJobAdapter.dumpMain(new JobRunr9Adapter(), args); }

    @Override public String id() { return "jobrunr_v9"; }
    @Override public List<String> triggerKinds() { return J8.listOf(KIND); }

    @Override public List<String> requiredTables(Meta m) {
        return J8.listOf(m.tables().get("jobs"), m.tables().get("recurring"), m.tables().get("servers"));
    }

    @Override public Map<String, Sql> sqlTemplates(Meta m, List<String> keep) {
        DbJobAdapter.checkTables(m);
        String jobs = m.tables().get("jobs");
        Map<String, String> s = m.states();
        Object[] notIn = DbJobAdapter.notIn("recurringJobId", keep);
        String ni = (String) notIn[0];
        @SuppressWarnings("unchecked") List<Param> niParams = (List<Param>) notIn[1];
        Map<String, Sql> sql = new TreeMap<>();
        sql.put("targetRow", new Sql("SELECT id, scheduledAt FROM " + jobs + " WHERE recurringJobId = ? AND state = '" + s.get("scheduled") + "'",
                J8.listOf(new Param("string", "$id"))));
        sql.put("nudge", new Sql("UPDATE " + jobs + " SET scheduledAt = " + m.farPast() + " WHERE id = ? AND state = '" + s.get("scheduled") + "'",
                J8.listOf(new Param("string", "$row"))));
        sql.put("park", new Sql("UPDATE " + jobs + " SET scheduledAt = " + m.farFuture() + " WHERE state = '" + s.get("scheduled")
                + "' AND recurringJobId IS NOT NULL" + ni, niParams));
        sql.put("unparkedCount", new Sql("SELECT COUNT(*) FROM " + jobs + " WHERE state IN ('" + s.get("scheduled") + "','" + s.get("enqueued") + "','"
                + s.get("processing") + "') AND recurringJobId IS NOT NULL" + ni + " AND scheduledAt <> " + m.farFuture(), niParams));
        sql.put("completionProbe", new Sql("SELECT state, CASE WHEN jobAsJson LIKE '%" + FIRST_FAILURE_MARKER + "%' THEN 1 ELSE 0 END AS failed_once FROM "
                + jobs + " WHERE id = ?", J8.listOf(new Param("string", "$row"))));
        sql.put("recurringRows", new Sql("SELECT DISTINCT recurringJobId FROM " + jobs + " WHERE recurringJobId IS NOT NULL AND state = '" + s.get("scheduled") + "'",
                J8.<Param>listOf()));
        sql.put("drainProbe", new Sql("SELECT state, COUNT(*) FROM " + jobs + " WHERE jobSignature LIKE ? AND recurringJobId IS NULL GROUP BY state",
                J8.listOf(new Param("string", "$sig"))));
        // 행 목록(id, recurringJobId, state) — DbJobEnv 가 주차 시 스냅샷과 비교(새 행·상태 변화 = 위반, Task 9 리뷰 판정 I-1)
        sql.put("nonTargetActivity", new Sql("SELECT id, recurringJobId, state FROM " + jobs + " WHERE recurringJobId IS NOT NULL" + ni, niParams));
        return sql;
    }

    /** SUCCEEDED → DONE_OK, FAILED → DONE_ERR, SCHEDULED + failed_once=1 → DONE_ERR(재시도 대기), DELETED·행 없음 → GONE, 그 밖 → PENDING. */
    @Override public Completion interpret(String kind, Map<String, Object> row, Map<String, Object> baseline) {
        capabilities(kind);                                  // 지원하지 않는 kind 는 IllegalArgumentException
        if (DbJobAdapter.isEmpty(row)) return Completion.GONE;
        String state = String.valueOf(DbJobAdapter.lookup(row, "state"));
        switch (state) {
            case "SUCCEEDED": return Completion.DONE_OK;
            case "FAILED": return Completion.DONE_ERR;
            case "DELETED": return Completion.GONE;
            case "SCHEDULED": return DbJobAdapter.truthy(DbJobAdapter.lookup(row, "failed_once")) ? Completion.DONE_ERR : Completion.PENDING;
            default: return Completion.PENDING;
        }
    }

    /** targetRow 의 scheduledAt 컬럼(UTC 로 저장) → Instant. 없으면 empty. */
    @Override public Optional<Instant> originalScheduledAt(Map<String, Object> row) {
        Object value = DbJobAdapter.lookup(row, "scheduledAt");
        if (value == null) return Optional.empty();
        if (value instanceof Timestamp) return Optional.of(((Timestamp) value).toInstant());
        if (value instanceof Instant) return Optional.of((Instant) value);
        if (value instanceof LocalDateTime) return Optional.of(((LocalDateTime) value).toInstant(ZoneOffset.UTC));
        if (value instanceof java.util.Date) return Optional.of(((java.util.Date) value).toInstant());
        String text = String.valueOf(value).trim();
        try {
            return Optional.of(Instant.parse(text));
        } catch (RuntimeException ignored) {
            // 다음 형식(공백 구분 UTC 로컬 시각) 시도
        }
        return Optional.of(LocalDateTime.parse(text.replace(' ', 'T')).toInstant(ZoneOffset.UTC));
    }

    @Override public Capabilities capabilities(String kind) {
        if (!KIND.equals(kind)) throw new IllegalArgumentException("어댑터 jobrunr_v9 는 trigger.kind '" + kind + "' 를 지원하지 않음 (지원: " + KIND + ")");
        return new Capabilities("recurring", false, false, J8.<String, Boolean>mapOf(), J8.listOf("await_row", "guard_original", "nudge"),
                "none", FIRST_FAILURE_MARKER, true);
    }

    @Override public Map<String, String> hints() {
        // activity_name_column: nonTargetActivity 행에서 보고할 recurring 이름 컬럼(첫 컬럼은 행 id)
        return J8.mapOf("server_flag", "jobrunr.background-job-server.enabled", "row_state", "SCHEDULED", "lib_label", "JobRunr",
                "activity_name_column", "recurringJobId");
    }
}
