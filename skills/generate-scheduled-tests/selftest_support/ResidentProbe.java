package bbtg.selftest;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Duration;
import java.time.Instant;
import java.util.List;
import java.util.function.Supplier;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** ScheduledLauncher.startResident/awaitEffect 를 가짜 docker + H2 로 검증하는 자식 JVM 진입점.
 *  ResidentProbe <observed|exited|exitedafter|timeout|awaitdb|dupurl|longwindow|partial|partialzero|slow|wiremock|effects> <batch-map.json> — 결과 "R <key>=<value>".
 *  partial·partialzero 는 주기 키 재정의(--app.period.ms=500)를 주고 min_effects=2 로 기다린다(효과 1건·0건). slow 는 재정의 없이 효과 1건·min 2. */
public class ResidentProbe {
    static void r(String key, Object value) { System.out.println("R " + key + "=" + value); System.out.flush(); }

    /** 가짜 docker 로그에 stop 호출이 이미 있는가 — close() 가 대신 정지하기 전에 런처가 스스로 정지했는지 본다. */
    static boolean stopLogged() throws IOException {
        String log = System.getenv("FAKE_DOCKER_LOG");
        if (log == null || !Files.exists(Paths.get(log))) return false;
        return Files.readAllLines(Paths.get(log)).stream().anyMatch(l -> l.startsWith("stop -t 10 "));
    }

    static String err(Supplier<Object> f) {
        try {
            return "ok:" + f.get();
        } catch (RuntimeException e) {
            return e.getClass().getSimpleName();
        }
    }

    public static void main(String[] a) throws Exception {
        if ("wiremock".equals(a[0])) { wiremock(); return; }
        if ("effects".equals(a[0])) { effects(); return; }
        Path bm = Paths.get(a[1]);
        System.setProperty("test.scheduled.batch-map-dir", bm.getParent().toString());
        String stem = bm.getFileName().toString().replaceFirst("\\.json$", "");
        SchemaDb db = new SchemaDb("jdbc:h2:mem:res" + a[0] + System.nanoTime() + ";DB_CLOSE_DELAY=-1", "sa", "");
        db.execute("CREATE TABLE heartbeat (id INT)");
        db.execute("INSERT INTO heartbeat VALUES (1)");                         // 기동 전 1행 → 기준값 1
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        List<String> extra = "dupurl".equals(a[0]) ? J8.listOf("--x=1", "--spring.datasource.url=jdbc:h2:mem:other")
                : "partial".equals(a[0]) || "partialzero".equals(a[0]) ? J8.listOf("--x=1", "--app.period.ms=500") : J8.listOf("--x=1");
        Instant t0 = Instant.now();
        try (ScheduledLauncher sut = ScheduledLauncher.startResident("T1", stem, db, "jdbc:h2:mem:x", target, extra)) {
            r("baseline", sut.baseline());
            r("fireAt", sut.fireAt());
            r("bootReadyDeltaMs", sut.readyAt() == null || sut.startedAt() == null ? "null" : String.valueOf(Duration.between(sut.startedAt(), sut.readyAt()).toMillis()));
            if ("observed".equals(a[0])) {
                new Thread(() -> {
                    try {
                        Thread.sleep(700);
                        db.execute("INSERT INTO heartbeat VALUES (2)");
                    } catch (Exception e) {
                        throw new RuntimeException(e);
                    }
                }).start();
                r("seen", sut.awaitEffect(target, 1, Duration.ofSeconds(10)));
            } else if ("exitedafter".equals(a[0])) {                            // 4c Task 17: 효과를 쓴 직후 SUT 가 끝남(실패 중단 시나리오) — 효과는 관측된 것
                db.execute("INSERT INTO heartbeat VALUES (2)");
                try {
                    r("seen", sut.awaitEffect(target, 1, Duration.ofSeconds(2)));
                    r("error", "none");
                } catch (AssertionError e) {
                    r("error", e.getMessage().split("\n")[0]);
                }
                r("stoppedBeforeClose", stopLogged());
            } else if ("awaitdb".equals(a[0])) {                                // S-I14: fireAt == null 인 런처에서 awaitDb 미발화 메시지가 NPE 없이 나온다
                try {
                    sut.awaitDb(db, "SELECT COUNT(*) FROM heartbeat", 99, Duration.ofSeconds(1));
                    r("error", "none");
                } catch (AssertionError e) {
                    r("error", e.getMessage().split("\n")[0]);
                }
            } else if ("longwindow".equals(a[0])) {                             // 관측 창이 batch-map observe.window_s 를 넘으면 거부 (가드 창 밖 관측 방지)
                try {
                    sut.awaitEffect(target, 1, Duration.ofSeconds(61));
                    r("error", "none");
                } catch (IllegalArgumentException e) {
                    r("error", e.getMessage().split("\n")[0]);
                }
            } else if ("partial".equals(a[0]) || "partialzero".equals(a[0]) || "slow".equals(a[0])) {   // 원장 2026-10-23: 일부 효과 + 주기 재정의 → override not effective
                if (!"partialzero".equals(a[0])) db.execute("INSERT INTO heartbeat VALUES (2)");   // 첫 실행 1건만 (두 번째 실행이 오지 않음)
                try {
                    sut.awaitEffect(target, 2, Duration.ofSeconds(2));
                    r("error", "none");
                } catch (AssertionError e) {
                    r("error", e.getMessage().split("\n")[0]);
                    r("stoppedBeforeClose", stopLogged());
                }
            } else {
                try {
                    sut.awaitEffect(target, 1, Duration.ofSeconds(2));
                    r("error", "none");
                } catch (AssertionError e) {
                    r("error", e.getMessage().split("\n")[0]);
                    r("stoppedBeforeClose", stopLogged());                      // close() 전에 awaitEffect 가 스스로 정지했는가
                }
            }
        } catch (AssertionError | IllegalArgumentException e) {
            r("error", e.getMessage().split("\n")[0]);                           // 가드 실패·인자 거부 등 기동 전 실패
        }
        r("elapsed_ms", Duration.between(t0, Instant.now()).toMillis());
        r("end", "ok");
    }

    /** 가짜 WireMock: 기록된 요청 목록에 대해 /__admin/requests/count 의 method·urlPathPattern(전체 일치)을 평가한다. */
    static void wiremock() throws Exception {
        List<String[]> recorded = J8.listOf(new String[]{"POST", "/t/T1/notify"}, new String[]{"GET", "/t/T1/health"},
                new String[]{"POST", "/t/T1/api/orders/42/notify"}, new String[]{"POST", "/t/T2/notify"}, new String[]{"POST", "/t/T1/aXb"});
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/__admin/requests/count", ex -> {
            String body = new String(J8.readAllBytes(ex.getRequestBody()), StandardCharsets.UTF_8);
            String method = jsonField(body, "method"), pattern = jsonField(body, "urlPathPattern");
            long n = recorded.stream().filter(q -> ("ANY".equals(method) || q[0].equals(method)) && Pattern.compile(pattern).matcher(q[1]).matches()).count();
            byte[] out = ("{\"count\":" + n + "}").getBytes(StandardCharsets.UTF_8);
            ex.sendResponseHeaders(200, out.length);
            ex.getResponseBody().write(out);
            ex.close();
        });
        server.start();
        try {
            System.setProperty("test.wiremock.url", "http://127.0.0.1:" + server.getAddress().getPort());
            r("wm.suffix", ScheduledLauncher.countEffect(null, ScheduledLauncher.Effect.wiremock("POST", "/notify"), "T1"));
            r("wm.var", ScheduledLauncher.countEffect(null, ScheduledLauncher.Effect.wiremock("POST", "/orders/{id}/notify"), "T1"));
            r("wm.nomatch", ScheduledLauncher.countEffect(null, ScheduledLauncher.Effect.wiremock("POST", "/other"), "T1"));
            r("wm.escaped", ScheduledLauncher.countEffect(null, ScheduledLauncher.Effect.wiremock("POST", "/a.b"), "T1"));
            r("wm.prefixPost", ScheduledLauncher.countEffect(null, ScheduledLauncher.Effect.wiremock("POST", null), "T1"));
            r("wm.prefixAny", ScheduledLauncher.countEffect(null, ScheduledLauncher.Effect.wiremock(null, ""), "T1"));
        } finally {
            server.stop(0);
        }
        r("end", "ok");
    }

    static String jsonField(String body, String key) {
        Matcher m = Pattern.compile("\"" + key + "\"\\s*:\\s*\"((?:\\\\.|[^\"\\\\])*)\"").matcher(body);
        if (!m.find()) return "";
        return m.group(1).replaceAll("\\\\(.)", "$1");
    }

    /** Effect 검증 — 표 식별자·predicate 형식 (fail closed). */
    static void effects() {
        r("ef.plain", err(() -> ScheduledLauncher.Effect.dbWrite("heartbeat", null).countSql()));
        r("ef.qualified", err(() -> ScheduledLauncher.Effect.dbWrite("app.heartbeat", "id > 0").countSql()));
        r("ef.space", err(() -> ScheduledLauncher.Effect.dbWrite("heart beat", null)));
        r("ef.inject", err(() -> ScheduledLauncher.Effect.dbWrite("t; DROP TABLE y", null)));
        r("ef.nulltable", err(() -> ScheduledLauncher.Effect.dbWrite(null, null)));
        r("ef.semi", err(() -> ScheduledLauncher.Effect.dbWrite("t", "1=1; DROP TABLE t")));
        r("ef.dash", err(() -> ScheduledLauncher.Effect.dbWrite("t", "1=1 -- x")));
        r("ef.block", err(() -> ScheduledLauncher.Effect.dbWrite("t", "1=1 /* x */")));
        r("end", "ok");
    }
}
