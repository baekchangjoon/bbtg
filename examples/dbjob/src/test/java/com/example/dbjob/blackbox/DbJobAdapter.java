package com.example.dbjob.blackbox;

import java.time.Instant;
import java.util.*;
import java.util.regex.Pattern;

/**
 * DB 잡 라이브러리 버전 어댑터 계약(Java 쪽). 버전·라이브러리 고유 사실(테이블·상태 값·SQL·프로퍼티 키)은
 * 구현체(어댑터)에만 두고, 호출자(DbJobEnv 등)는 이 계약만 쓴다. Python 어댑터와 {@link #canonicalLines} 로 parity 를 검사한다.
 */
interface DbJobAdapter {
    record Meta(Map<String, String> tables, Map<String, String> states, String instanceRecurring,
                String farPast, String farFuture, int pollSeconds, Map<String, Object> columnFlags) {}
    record Entry(String lib, String id, String kind, String mode) {}
    record Param(String type, Object value) {}
    record Sql(String text, List<Param> params) {}
    record Capabilities(String schedule, boolean retriggerableInSameInstance,
                        boolean supportsInject, Map<String, Boolean> dataWritable, List<String> triggerSteps,
                        String completionBaseline, String firstFailureMarker, boolean nonTargetProbe) {}
    /** 중립 이름 — 어댑터 상태 값(SCHEDULED·picked 등)과 겹치지 않는다. */
    enum Completion { PENDING, DONE_OK, DONE_ERR, GONE }

    String id();
    List<String> triggerKinds();
    List<String> requiredTables(Meta m);
    /** Python sql_templates 와 같은 키·값. 잘못된 테이블 식별자는 IllegalArgumentException. */
    Map<String, Sql> sqlTemplates(Meta m, List<String> keep);
    /**
     * @param kind batch-map 의 trigger.kind 문자열(DbJobEnv 가 그대로 전달). 종류별 해석은 어댑터가 capabilities(kind) 데이터로 가른다.
     * @param baseline 트리거 직전 targetRow 결과. startup 모드 recurring 은 null/빈 맵(새 스키마 — 모든 컬럼이 NULL 이던 것으로 본다).
     *                 행이 없으면(row null/빈 맵) 어댑터 규칙으로 GONE 또는 DONE_OK.
     */
    Completion interpret(String kind, Map<String, Object> row, Map<String, Object> baseline);
    Optional<Instant> originalScheduledAt(Map<String, Object> row);
    Capabilities capabilities(String kind);
    Map<String, String> hints();

    /** 스케줄 문자열이 기동 즉시 첫 발화를 일으키는가(G4). 기본 false. */
    default boolean startupFiresImmediately(String rawSchedule) { return false; }

    /** G4 — recurring 이고 기동 즉시 발화 스케줄이면 startup_wait → repark_after, 아니면 능력의 기본 단계. */
    default List<String> triggerSteps(String kind, String rawSchedule) {
        Capabilities cap = capabilities(kind);
        if ("recurring".equals(cap.schedule()) && rawSchedule != null && startupFiresImmediately(rawSchedule)) {
            return List.of("startup_wait", "repark_after");
        }
        return cap.triggerSteps();
    }

    // ─── 공용 헬퍼 ──────────────────────────────────────────────────────────

    Pattern IDENTIFIER = Pattern.compile("^[A-Za-z0-9_$.]+$");
    Pattern TOKEN = Pattern.compile("^[A-Za-z0-9_]+$");
    Pattern TIMESTAMP_LITERAL = Pattern.compile("^TIMESTAMP '[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}'$");

    /**
     * SQL 에 이어 붙는 meta 값이 규칙 밖이면 IllegalArgumentException(fail-closed). Python base.check_tables 와 같은 규칙:
     * 테이블 ^[A-Za-z0-9_$.]+$, far_past·far_future TIMESTAMP 'yyyy-mm-dd hh:mm:ss', 상태 값·instanceRecurring(null 허용) ^[A-Za-z0-9_]+$.
     * Pattern.matches 는 전체 일치라 후행 개행도 거부한다($ 가 개행 앞에서 끝나지 않는다).
     */
    static void checkTables(Meta m) {
        for (String table : m.tables().values()) {
            if (table == null || !IDENTIFIER.matcher(table).matches()) {
                throw new IllegalArgumentException("잘못된 테이블 식별자 '" + table + "' (허용 ^[A-Za-z0-9_$.]+$)");
            }
        }
        for (String literal : new String[]{m.farPast(), m.farFuture()}) {
            if (literal == null || !TIMESTAMP_LITERAL.matcher(literal).matches()) {
                throw new IllegalArgumentException("잘못된 시각 리터럴 '" + literal + "' (허용 TIMESTAMP 'yyyy-mm-dd hh:mm:ss')");
            }
        }
        for (String state : m.states().values()) {
            if (state == null || !TOKEN.matcher(state).matches()) {
                throw new IllegalArgumentException("잘못된 상태 값 '" + state + "' (허용 ^[A-Za-z0-9_]+$)");
            }
        }
        if (m.instanceRecurring() != null && !TOKEN.matcher(m.instanceRecurring()).matches()) {
            throw new IllegalArgumentException("잘못된 instance_recurring '" + m.instanceRecurring() + "' (허용 ^[A-Za-z0-9_]+$)");
        }
    }

    /** keep 이 비면 절을 생략한다(NOT IN () 문법 오류 방지). 결과: [절, 파라미터 목록]. */
    static Object[] notIn(String column, List<String> keep) {
        if (keep == null || keep.isEmpty()) return new Object[]{"", List.<Param>of()};
        StringBuilder marks = new StringBuilder();
        List<Param> params = new ArrayList<>();
        for (String k : keep) {
            if (marks.length() > 0) marks.append(",");
            marks.append("?");
            params.add(new Param("string", k));
        }
        return new Object[]{" AND " + column + " NOT IN (" + marks + ")", params};
    }

    /** 행 맵에서 대소문자 무시로 값을 찾는다(PostgreSQL 은 컬럼명을 소문자로 돌려준다). */
    static Object lookup(Map<String, Object> row, String column) {
        if (row == null) return null;
        if (row.containsKey(column)) return row.get(column);
        for (Map.Entry<String, Object> e : row.entrySet()) {
            if (e.getKey().equalsIgnoreCase(column)) return e.getValue();
        }
        return null;
    }

    /** 0/1/t/f/true/false(대소문자 무시)·Boolean·Number 를 불리언으로. null → false, 그 밖 → IllegalArgumentException. */
    static boolean truthy(Object value) {
        if (value == null) return false;
        if (value instanceof Boolean b) return b;
        if (value instanceof Number n) return n.doubleValue() != 0;
        String text = String.valueOf(value).trim().toLowerCase(Locale.ROOT);
        if (text.equals("1") || text.equals("t") || text.equals("true")) return true;
        if (text.equals("0") || text.equals("f") || text.equals("false") || text.isEmpty()) return false;
        throw new IllegalArgumentException("불리언으로 해석할 수 없는 값: " + value);
    }

    static boolean sameValue(Object a, Object b) {
        return Objects.equals(a == null ? null : String.valueOf(a), b == null ? null : String.valueOf(b));
    }

    static boolean isEmpty(Map<String, Object> row) { return row == null || row.isEmpty(); }

    // ─── Meta ──────────────────────────────────────────────────────────────

    /** batch-map 의 meta(MiniJson 결과)에서 생성. column_flags 가 없으면 빈 맵. */
    static Meta metaFrom(Map<String, Object> batchMapMeta) {
        Map<String, Object> source = batchMapMeta;
        if (!source.containsKey("tables") && source.get("meta") instanceof Map) source = MiniJson.map(source.get("meta"));
        Map<String, String> tables = new LinkedHashMap<>();
        MiniJson.map(source.get("tables")).forEach((k, v) -> tables.put(k, MiniJson.str(v)));
        Map<String, String> states = new LinkedHashMap<>();
        MiniJson.map(source.get("states")).forEach((k, v) -> states.put(k, MiniJson.str(v)));
        Object poll = source.get("poll_seconds");
        return new Meta(tables, states, MiniJson.str(source.get("instance_recurring")),
                MiniJson.str(source.get("far_past")), MiniJson.str(source.get("far_future")),
                poll instanceof Number n ? n.intValue() : 0, new LinkedHashMap<>(MiniJson.map(source.get("column_flags"))));
    }

    // ─── 정규 덤프(parity) ───────────────────────────────────────────────────
    // Python dump.canonical_lines 와 같은 형식: UTF-8 JSONL, 정렬 키, 구분자 ","·":", ensure_ascii=false.

    static List<String> canonicalLines(DbJobAdapter a, Meta m, List<List<String>> keeps, List<String> schedules) {
        List<String> out = new ArrayList<>();
        for (List<String> keep : keeps) {
            String variant = keep.isEmpty() ? "keep0" : "keep" + keep.size();
            for (Map.Entry<String, Sql> e : new TreeMap<>(a.sqlTemplates(m, keep)).entrySet()) {
                List<Object> params = new ArrayList<>();
                for (Param p : e.getValue().params()) {
                    Map<String, Object> pm = new LinkedHashMap<>();
                    pm.put("type", p.type());
                    pm.put("value", p.value());
                    params.add(pm);
                }
                Map<String, Object> line = new LinkedHashMap<>();
                line.put("key", e.getKey());
                line.put("variant", variant);
                line.put("sql", e.getValue().text());
                line.put("params", params);
                out.add(toJson(line));
            }
        }
        for (String kind : a.triggerKinds()) {
            Capabilities c = a.capabilities(kind);
            Map<String, Object> value = new LinkedHashMap<>();
            value.put("completion_baseline", c.completionBaseline());
            value.put("data_writable", c.dataWritable());
            value.put("first_failure_marker", c.firstFailureMarker());
            value.put("non_target_probe", c.nonTargetProbe());
            value.put("retriggerable_in_same_instance", c.retriggerableInSameInstance());
            value.put("schedule", c.schedule());
            value.put("supports_inject", c.supportsInject());
            value.put("trigger_steps", c.triggerSteps());
            Map<String, Object> line = new LinkedHashMap<>();
            line.put("key", "capabilities:" + kind);
            line.put("value", value);
            out.add(toJson(line));
        }
        for (String raw : schedules) {
            Map<String, Object> line = new LinkedHashMap<>();
            line.put("key", "startup:" + raw);
            line.put("value", Map.of("immediate", a.startupFiresImmediately(raw)));
            out.add(toJson(line));
        }
        return out;
    }

    /** 작은 JSON 직렬화기: Map 은 키 정렬, 문자열은 " \ 와 제어문자만 이스케이프(비ASCII 유지). */
    static String toJson(Object value) {
        StringBuilder sb = new StringBuilder();
        writeJson(sb, value);
        return sb.toString();
    }

    private static void writeJson(StringBuilder sb, Object v) {
        if (v == null) { sb.append("null"); return; }
        if (v instanceof Boolean || v instanceof Integer || v instanceof Long) { sb.append(v); return; }
        if (v instanceof Map<?, ?> map) {
            TreeMap<String, Object> sorted = new TreeMap<>();
            map.forEach((k, val) -> sorted.put(String.valueOf(k), val));
            sb.append('{');
            boolean first = true;
            for (Map.Entry<String, Object> e : sorted.entrySet()) {
                if (!first) sb.append(',');
                first = false;
                writeString(sb, e.getKey());
                sb.append(':');
                writeJson(sb, e.getValue());
            }
            sb.append('}');
            return;
        }
        if (v instanceof List<?> list) {
            sb.append('[');
            for (int i = 0; i < list.size(); i++) {
                if (i > 0) sb.append(',');
                writeJson(sb, list.get(i));
            }
            sb.append(']');
            return;
        }
        writeString(sb, String.valueOf(v));
    }

    private static void writeString(StringBuilder sb, String s) {
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"': sb.append("\\\""); break;
                case '\\': sb.append("\\\\"); break;
                case '\n': sb.append("\\n"); break;
                case '\r': sb.append("\\r"); break;
                case '\t': sb.append("\\t"); break;
                case '\b': sb.append("\\b"); break;
                case '\f': sb.append("\\f"); break;
                default:
                    if (c < 0x20) sb.append(String.format("\\u%04x", (int) c));
                    else sb.append(c);
            }
        }
        sb.append('"');
    }

    /** 어댑터 main 공용: {@code --dump-sql <meta.json> [schedule…]} → 정규 덤프를 줄 단위로 stdout(UTF-8). */
    static void dumpMain(DbJobAdapter adapter, String[] args) throws Exception {
        if (args.length < 2 || !"--dump-sql".equals(args[0])) {
            System.err.println("사용법: --dump-sql <meta.json> [schedule…]");
            System.exit(2);
        }
        String json = new String(java.nio.file.Files.readAllBytes(java.nio.file.Path.of(args[1])), java.nio.charset.StandardCharsets.UTF_8);
        Meta meta = metaFrom(MiniJson.parse(json));
        List<String> schedules = new ArrayList<>(Arrays.asList(args).subList(2, args.length));
        java.io.PrintStream out = new java.io.PrintStream(System.out, false, java.nio.charset.StandardCharsets.UTF_8);
        for (String line : canonicalLines(adapter, meta, List.of(List.of(), List.of("keep-a", "keep-b")), schedules)) {
            out.print(line);
            out.print('\n');
        }
        out.flush();
    }
}
