package ${PACKAGE};

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.*;

/** selftest 전용: {"cases":[{adapter, op, ...}]} 를 평가해 케이스당 JSON 한 줄을 출력한다(어댑터 행위 검사). */
public final class DbJobProbe {
    public static void main(String[] args) throws Exception {
        String json = new String(Files.readAllBytes(Path.of(args[0])), StandardCharsets.UTF_8);
        java.io.PrintStream out = new java.io.PrintStream(System.out, false, StandardCharsets.UTF_8);
        for (Object caseObject : MiniJson.list(MiniJson.parse(json).get("cases"))) {
            Map<String, Object> c = MiniJson.map(caseObject);
            DbJobAdapter adapter = "JobRunr9Adapter".equals(c.get("adapter")) ? new JobRunr9Adapter() : new DbScheduler16Adapter();
            Object result;
            try {
                result = evaluate(adapter, c);
            } catch (IllegalArgumentException e) {
                result = "IAE";
            }
            out.print(DbJobAdapter.toJson(result));
            out.print('\n');
        }
        out.flush();
    }

    private static Object evaluate(DbJobAdapter adapter, Map<String, Object> c) {
        switch (String.valueOf(c.get("op"))) {
            case "interpret":
                return adapter.interpret(MiniJson.str(c.get("kind")), row(c.get("row")), row(c.get("baseline"))).name();
            case "originalScheduledAt":
                return adapter.originalScheduledAt(row(c.get("row"))).map(Object::toString).orElse(null);
            case "startup":
                return adapter.startupFiresImmediately(MiniJson.str(c.get("schedule")));
            case "triggerSteps":
                return adapter.triggerSteps(MiniJson.str(c.get("kind")), MiniJson.str(c.get("schedule")));
            case "hints":
                return adapter.hints();
            case "requiredTables":
                return adapter.requiredTables(DbJobAdapter.metaFrom(MiniJson.map(c.get("meta"))));
            case "capabilities":
                return adapter.capabilities(MiniJson.str(c.get("kind"))).triggerSteps();
            default:
                throw new IllegalStateException("op?");
        }
    }

    /** null → null. {"$ts": 밀리초} 값은 java.sql.Timestamp 로 바꾼다. */
    private static Map<String, Object> row(Object o) {
        if (o == null) return null;
        Map<String, Object> map = new LinkedHashMap<>();
        MiniJson.map(o).forEach((k, v) -> {
            Map<String, Object> inner = v instanceof Map ? MiniJson.map(v) : null;
            map.put(k, inner != null && inner.containsKey("$ts") ? new java.sql.Timestamp(((Number) inner.get("$ts")).longValue()) : v);
        });
        return map;
    }
}
