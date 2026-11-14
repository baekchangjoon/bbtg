package com.example.dbjob.blackbox;
// bbtg-support-version: 4d

import java.time.Instant;
import java.util.*;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** db-scheduler 16.x 어댑터(Python dbscheduler_v16 와 SQL·능력 parity). 테이블·SQL·스케줄 문법은 여기에만 둔다 (bbtg 지원 클래스 — generate-dbjob-tests 가 복사). */
public final class DbScheduler16Adapter implements DbJobAdapter {
    private static final String RECURRING = "dbscheduler.recurring";
    private static final String ONETIME = "dbscheduler.onetime";
    private static final Pattern FIXED = Pattern.compile("^FIXED_DELAY\\|(\\d+)s$");
    private static final Pattern SCHEDULES_CALL = Pattern.compile("^(?:[\\w.]*\\.)?Schedules\\s*\\.\\s*(\\w+)\\s*\\((.*)\\)$");
    private static final Pattern DURATION = Pattern.compile(
            "^(?:java\\.time\\.)?Duration\\s*\\.\\s*of(Millis|Seconds|Minutes|Hours|Days)\\s*\\(\\s*(\\d+)L?\\s*\\)$");

    public static void main(String[] args) throws Exception { DbJobAdapter.dumpMain(new DbScheduler16Adapter(), args); }

    @Override public String id() { return "dbscheduler_v16"; }
    @Override public List<String> triggerKinds() { return J8.listOf(RECURRING, ONETIME); }
    @Override public List<String> requiredTables(Meta m) { return J8.listOf(m.tables().get("tasks")); }

    @Override public Map<String, Sql> sqlTemplates(Meta m, List<String> keep) {
        DbJobAdapter.checkTables(m);
        String tasks = m.tables().get("tasks");
        String recurring = m.instanceRecurring();
        Object[] notIn = DbJobAdapter.notIn("task_name", keep);
        String ni = (String) notIn[0];
        @SuppressWarnings("unchecked") List<Param> niParams = (List<Param>) notIn[1];
        Param name = new Param("string", "$name");
        Param instance = new Param("string", "$instance");
        String cols = "task_name, task_instance, task_data, execution_time, picked, version, consecutive_failures";
        String vals = "?, ?, ?, " + m.farPast() + ", FALSE, 1, 0";
        if (Boolean.TRUE.equals(m.columnFlags().get("priority_not_null"))) {
            cols += ", priority";
            vals += ", 0";
        }
        String recurringKey = " WHERE task_name = ? AND task_instance = '" + recurring + "'";
        Map<String, Sql> sql = new TreeMap<>();
        sql.put("targetRow", new Sql("SELECT picked, last_success, last_failure, consecutive_failures FROM " + tasks + recurringKey, J8.<Param>listOf(name)));
        sql.put("nudge", new Sql("UPDATE " + tasks + " SET execution_time = " + m.farPast() + recurringKey + " AND picked = FALSE", J8.<Param>listOf(name)));
        sql.put("insertOneTime", new Sql("INSERT INTO " + tasks + " (" + cols + ") VALUES (" + vals + ")",
                J8.<Param>listOf(name, instance, new Param("bytes", "$data"))));
        sql.put("park", new Sql("UPDATE " + tasks + " SET execution_time = " + m.farFuture() + " WHERE task_instance = '" + recurring + "'" + ni
                + " AND picked = FALSE", niParams));
        sql.put("unparkedCount", new Sql("SELECT COUNT(*) FROM " + tasks + " WHERE task_instance = '" + recurring + "'" + ni
                + " AND execution_time <> " + m.farFuture(), niParams));
        sql.put("parkTarget", new Sql("UPDATE " + tasks + " SET execution_time = " + m.farFuture() + recurringKey + " AND picked = FALSE", J8.<Param>listOf(name)));
        sql.put("completionProbe", new Sql("SELECT picked, last_success, last_failure, consecutive_failures, execution_time FROM " + tasks
                + " WHERE task_name = ? AND task_instance = ?", J8.<Param>listOf(name, instance)));
        sql.put("cleanupOneTime", new Sql("DELETE FROM " + tasks + " WHERE task_name = ? AND task_instance = ? AND picked = FALSE", J8.<Param>listOf(name, instance)));
        sql.put("recurringRows", new Sql("SELECT task_name FROM " + tasks + " WHERE task_instance = '" + recurring + "'", J8.<Param>listOf()));
        sql.put("nonTargetActivity", new Sql("SELECT task_name, last_success, last_failure FROM " + tasks + " WHERE task_instance = '" + recurring + "'" + ni,
                niParams));
        return sql;
    }

    /**
     * 같은 completionProbe 행을 종류(capabilities(kind).schedule)별로 해석한다.
     * recurring: 행 없음 = GONE, picked 해제 후 last_success 가 기준선과 다르면 DONE_OK(기준선이 없으면 NULL 로 본다 — NULL → 값 포함),
     * last_failure 가 다르면 DONE_ERR; 값 동일성만 비교하고 시각 대소는 보지 않는다.
     * onetime: 행 없음 = 실행 후 삭제 = DONE_OK, consecutive_failures &gt; 0 = DONE_ERR, 그 밖 = PENDING.
     */
    @Override public Completion interpret(String kind, Map<String, Object> row, Map<String, Object> baseline) {
        boolean recurring = "recurring".equals(capabilities(kind).schedule());
        if (DbJobAdapter.isEmpty(row)) return recurring ? Completion.GONE : Completion.DONE_OK;
        if (DbJobAdapter.truthy(DbJobAdapter.lookup(row, "picked"))) return Completion.PENDING;
        if (recurring) {
            if (!DbJobAdapter.sameValue(DbJobAdapter.lookup(row, "last_success"), DbJobAdapter.lookup(baseline, "last_success"))) return Completion.DONE_OK;
            if (!DbJobAdapter.sameValue(DbJobAdapter.lookup(row, "last_failure"), DbJobAdapter.lookup(baseline, "last_failure"))) return Completion.DONE_ERR;
            return Completion.PENDING;
        }
        Object failures = DbJobAdapter.lookup(row, "consecutive_failures");
        return failures != null && Double.parseDouble(String.valueOf(failures)) > 0 ? Completion.DONE_ERR : Completion.PENDING;
    }

    /** db-scheduler 는 원래 예정 시각 가드가 없다. */
    @Override public Optional<Instant> originalScheduledAt(Map<String, Object> row) { return Optional.empty(); }

    @Override public Capabilities capabilities(String kind) {
        if (RECURRING.equals(kind)) {
            return new Capabilities("recurring", true, false, J8.<String, Boolean>mapOf(), J8.listOf("nudge", "repark_after"), "row", null, true);
        }
        if (ONETIME.equals(kind)) {
            Map<String, Boolean> writable = new TreeMap<>();
            writable.put("void", true);
            writable.put("json", true);
            writable.put("java_builtin", true);
            writable.put("java_custom", false);
            return new Capabilities("onetime", true, true, writable, J8.listOf("insert"), "none", null, true);
        }
        throw new IllegalArgumentException("어댑터 dbscheduler_v16 는 trigger.kind '" + kind + "' 를 지원하지 않음 (지원: " + RECURRING + ", " + ONETIME + ")");
    }

    /** FixedDelay 는 기동 즉시 첫 실행한다. DAILY·cron·해석 불가는 즉시 발화하지 않는 것으로 본다(Python parse_schedule 과 같은 규칙). */
    @Override public boolean startupFiresImmediately(String rawSchedule) {
        String text = (rawSchedule == null ? "" : rawSchedule.trim()).replaceAll("\\s+", " ");
        if (FIXED.matcher(text).matches()) return true;
        Matcher call = SCHEDULES_CALL.matcher(text);
        if (!call.matches()) return false;
        String function = call.group(1);
        String args = call.group(2);
        if (function.equals("parseSchedule")) {
            String literal = stringLiteral(args);
            return literal != null && startupFiresImmediately(literal);
        }
        if (function.equals("fixedDelay")) {
            Matcher duration = DURATION.matcher(args.trim());
            return duration.matches() && durationSeconds(duration.group(1), Long.parseLong(duration.group(2))) != 0;
        }
        return false;
    }

    private static long durationSeconds(String unit, long amount) {
        switch (unit) {
            case "Millis": return amount / 1000;
            case "Seconds": return amount;
            case "Minutes": return amount * 60;
            case "Hours": return amount * 3600;
            default: return amount * 86400;
        }
    }

    private static String stringLiteral(String text) {
        String t = text.trim();
        if (t.length() >= 2 && t.charAt(0) == '"' && t.charAt(t.length() - 1) == '"') {
            return t.substring(1, t.length() - 1).replace("\\\"", "\"").replace("\\\\", "\\");
        }
        return null;
    }

    @Override public Map<String, String> hints() {
        // stuck_column/stuck_state: one-time 이 시한까지 실행 중 표시를 유지할 때의 진단(DbJobEnv REQ-402 — 컬럼 이름은 어댑터만 안다)
        return J8.mapOf("server_flag", "db-scheduler.enabled", "row_state", "picked=0", "lib_label", "db-scheduler",
                "stuck_column", "picked", "stuck_state", "picked=1", "inject_runner", "DbJobInvokeRunner");   // Python inject_runner 와 같은 값
    }
}
