package ${PACKAGE};

import java.time.Instant;
import java.util.*;

/** selftest 전용 가짜 어댑터(Python fake_v1 짝, spec §4.5) — 가상 라이브러리 fakesched. 실 라이브러리 문자열이 없다.
 *  DbJobEnv 가 이 클래스를 batch-map adapter_java_class 로 디스패치해 수정 없이 동작함을 보인다(REQ-305d). */
public final class FakeAdapter implements DbJobAdapter {
    private static final String RECURRING = "fakesched.recurring";
    private static final String ONETIME = "fakesched.onetime";

    @Override public String id() { return "fake_v1"; }
    @Override public List<String> triggerKinds() { return List.of(RECURRING, ONETIME); }
    @Override public List<String> requiredTables(Meta m) { return List.of(m.tables().get("runs")); }

    @Override public Map<String, Sql> sqlTemplates(Meta m, List<String> keep) {
        DbJobAdapter.checkTables(m);
        String t = m.tables().get("runs");
        Map<String, String> s = m.states();
        Object[] notIn = DbJobAdapter.notIn("run_name", keep);
        String ni = (String) notIn[0];
        @SuppressWarnings("unchecked") List<Param> niParams = (List<Param>) notIn[1];
        Param name = new Param("string", "$name");
        Param inst = new Param("string", "$instance");
        List<Param> niEpoch = new ArrayList<>(niParams);
        niEpoch.add(new Param("timestamp", "$epoch"));
        Map<String, Sql> sql = new TreeMap<>();
        sql.put("targetRow", new Sql("SELECT run_instance, run_at FROM " + t + " WHERE run_name = ? AND state = '" + s.get("scheduled") + "'", List.of(name)));
        sql.put("nudge", new Sql("UPDATE " + t + " SET run_at = " + m.farPast() + " WHERE run_name = ? AND state = '" + s.get("scheduled") + "'", List.of(name)));
        sql.put("park", new Sql("UPDATE " + t + " SET run_at = " + m.farFuture() + " WHERE state = '" + s.get("scheduled") + "'" + ni, niParams));
        sql.put("unparkedCount", new Sql("SELECT COUNT(*) FROM " + t + " WHERE state = '" + s.get("scheduled") + "'" + ni + " AND run_at <> " + m.farFuture(), niParams));
        sql.put("completionProbe", new Sql("SELECT state FROM " + t + " WHERE run_name = ? AND run_instance = ?", List.of(name, inst)));
        sql.put("insertOneTime", new Sql("INSERT INTO " + t + " (run_name, run_instance, run_data, run_at, state) VALUES (?, ?, ?, " + m.farPast() + ", '"
                + s.get("scheduled") + "')", List.of(name, inst, new Param("bytes", "$data"))));
        sql.put("cleanupOneTime", new Sql("DELETE FROM " + t + " WHERE run_name = ? AND run_instance = ?", List.of(name, inst)));
        sql.put("recurringRows", new Sql("SELECT DISTINCT run_name FROM " + t + " WHERE state = '" + s.get("scheduled") + "'", List.of()));
        sql.put("nonTargetActivity", new Sql("SELECT COUNT(*) FROM " + t + " WHERE state IN ('" + s.get("done") + "','" + s.get("err") + "')" + ni
                + " AND run_at > ?", niEpoch));
        return sql;
    }

    @Override public Completion interpret(String kind, Map<String, Object> row, Map<String, Object> baseline) {
        boolean recurring = "recurring".equals(capabilities(kind).schedule());
        if (DbJobAdapter.isEmpty(row)) return recurring ? Completion.GONE : Completion.DONE_OK;
        String state = String.valueOf(DbJobAdapter.lookup(row, "state"));
        if (state.equals("DONE")) return Completion.DONE_OK;
        if (state.equals("ERR")) return Completion.DONE_ERR;
        return Completion.PENDING;
    }

    @Override public Optional<Instant> originalScheduledAt(Map<String, Object> row) { return Optional.empty(); }

    @Override public Capabilities capabilities(String kind) {
        if (RECURRING.equals(kind)) {
            return new Capabilities("recurring", false, false, Map.of(), List.of("await_row", "guard_original", "nudge"), "none", null, true);
        }
        if (ONETIME.equals(kind)) {
            Map<String, Boolean> writable = new TreeMap<>();
            writable.put("void", true);
            writable.put("json", true);
            writable.put("custom", false);
            return new Capabilities("onetime", true, true, writable, List.of("insert"), "none", null, true);
        }
        throw new IllegalArgumentException("fake_v1 는 trigger.kind '" + kind + "' 를 지원하지 않음");
    }

    @Override public Map<String, String> hints() {
        return Map.of("server_flag", "fake.scheduler.enabled", "row_state", "SCHED", "lib_label", "fakesched");
    }
}
