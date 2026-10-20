package com.example.resident.blackbox;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 프로퍼티 경로: 1회 발화 값으로 장기 실행 컨테이너를 띄우고 업무 DB 폴링으로 발화를 관측한 뒤 stop/rm 한다
 *  (bbtg generate-scheduled-tests 템플릿, spec §2.2). BatchLauncher 의 static 헬퍼를 조립한다 (final 이라 상속 불가). 내부 클래스 import 없음. */
final class ScheduledLauncher implements AutoCloseable {
    private static final Pattern STARTED = Pattern.compile("Started \\S+ in ([0-9.]+) seconds");
    private final String tid, name;
    private final Instant started, fireAt;
    private final Duration allowance;
    private final List<String> args;
    private boolean stopped;
    private SchemaDb effectDb;
    private long baseline;
    private boolean forced;

    /** 상주형(F6a) 관측 대상 — batch-map observe.target 을 옮긴다 (spec §6.3·§8.2). */
    record Effect(String kind, String table, String predicate, String method, String pathSuffix) {
        private static final Pattern TABLE_ID = Pattern.compile("^[A-Za-z_][A-Za-z0-9_$.]*$");

        /** db_write 는 표 식별자·predicate 형식을 생성 시점에 검사한다 — 잘못된 batch-map 이 다른 문장으로 번지지 않게 (fail closed). */
        Effect {
            if ("db_write".equals(kind)) {
                if (table == null || !TABLE_ID.matcher(table).matches())
                    throw new IllegalArgumentException("Effect db_write 표 식별자 형식 오류: '" + table + "' (허용 ^[A-Za-z_][A-Za-z0-9_$.]*$)");
                if (predicate != null && (predicate.contains(";") || predicate.contains("--") || predicate.contains("/*")))
                    throw new IllegalArgumentException("Effect db_write predicate 에 ';'·'--'·'/*' 는 허용하지 않는다: '" + predicate + "'");
            }
        }

        static Effect dbWrite(String table, String predicate) { return new Effect("db_write", table, predicate, null, null); }
        static Effect wiremock(String method, String pathSuffix) { return new Effect("wiremock", null, null, method, pathSuffix); }
        String countSql() { return "SELECT COUNT(*) FROM " + table + (predicate == null || predicate.isBlank() ? "" : " WHERE " + predicate); }

        /** WireMock urlPathPattern: /t/<tid>/ 접두, path_suffix 가 있으면 접미까지 (리터럴은 정규식 이스케이프, {var} → [^/]+) — spec §18 E-17. */
        String urlPathPattern(String tid) {
            if (pathSuffix == null || pathSuffix.isBlank()) return "/t/" + tid + "/.*";
            StringBuilder rx = new StringBuilder("/t/").append(tid).append("(/.*)?");
            Matcher v = Pattern.compile("\\{[^/{}]+\\}").matcher(pathSuffix);
            int at = 0;
            while (v.find()) {
                rx.append(escapeRegex(pathSuffix.substring(at, v.start()))).append("[^/]+");
                at = v.end();
            }
            return rx.append(escapeRegex(pathSuffix.substring(at))).toString();
        }

        private static String escapeRegex(String literal) {
            StringBuilder b = new StringBuilder();
            for (char c : literal.toCharArray()) {
                if ("\\.[]{}()*+?^$|".indexOf(c) >= 0) b.append('\\');
                b.append(c);
            }
            return b.toString();
        }
    }

    private long observeWindow = 60;

    private ScheduledLauncher(String tid, Instant started, Instant fireAt, Duration allowance, List<String> args) {
        this.tid = tid; this.name = BatchLauncher.containerName(tid); this.started = started; this.fireAt = fireAt; this.allowance = allowance; this.args = args;
    }

    /** batch-map 진입점 파일(<batch-map-dir>/<entryStem>.json). */
    static Map<String, Object> entry(String entryStem) throws IOException {
        Path p = Path.of(System.getProperty("test.scheduled.batch-map-dir", ".bbtg/artifacts/batch-map"), entryStem + ".json");
        return MiniJson.parse(Files.readString(p));
    }

    /** 현재 시각 — BBTG_NOW(ISO-8601) 가 있으면 그 값 (selftest·재현용). */
    static Instant now() {
        String f = System.getenv("BBTG_NOW");
        return f == null || f.isEmpty() ? Instant.now() : Instant.parse(f);
    }

    static String oneShotCron(Instant fireAt, ZoneId zone) {
        ZonedDateTime z = fireAt.atZone(zone);
        return String.format("%d %d %d %d %d *", z.getSecond(), z.getMinute(), z.getHour(), z.getDayOfMonth(), z.getMonthValue());
    }

    static String oneShotQuartzCron(Instant fireAt, ZoneId zone) {
        ZonedDateTime z = fireAt.atZone(zone);
        return String.format("%d %d %d %d %d ? %d", z.getSecond(), z.getMinute(), z.getHour(), z.getDayOfMonth(), z.getMonthValue(), z.getYear());
    }

    /** batch-map coexisting + sys prop test.scheduled.coexisting-crons("<name>=<cron>[@zone][;…]") 병합 → 가드 입력 {name, cron, zone, dialect}.
     *  cron "-"(Spring CRON_DISABLED)는 발화하지 않으므로 가드 대상에서 뺀다. */
    static List<String[]> coexistingCrons(Map<String, Object> entry) {
        List<String[]> out = new ArrayList<>();
        for (Object o : MiniJson.list(entry.get("coexisting"))) {
            Map<String, Object> c = MiniJson.map(o);
            if (c.get("cron") != null && !"-".equals(MiniJson.str(c.get("cron")).trim()) && !String.valueOf(c.get("trigger")).endsWith("externalized"))   // 리터럴 cron = 하드코딩 (quartz.jdbc/ram 의 리터럴 트리거 포함)
                out.add(new String[]{MiniJson.str(c.get("name")), MiniJson.str(c.get("cron")), c.get("zone") == null ? "UTC" : MiniJson.str(c.get("zone")),
                        c.get("cron_dialect") == null ? "spring" : MiniJson.str(c.get("cron_dialect"))});
        }
        for (String item : System.getProperty("test.scheduled.coexisting-crons", "").split(";")) {
            if (item.isBlank()) continue;
            String[] parsed = parseCoexistingItem(item.trim());
            if (parsed != null) out.add(parsed);
        }
        return out;
    }

    /** sys prop 항목 "<name>=<cron>[@zone]" → {name, cron, zone, dialect(7필드 = quartz)}. cron "-" 는 null(가드 대상 아님).
     *  형식 오류(이름·cron 없음, 필드 수 ≠ 6·7, zone 해석 불가)는 항목을 밝힌 AssertionError — 조용히 건너뛰면 가드가 공허해진다. */
    static String[] parseCoexistingItem(String item) {
        String format = " — 형식 <FQN#method 또는 group.name>=<cron 6필드 | Quartz 7필드>[@<zone>], 항목 구분 ';'";
        int eq = item.indexOf('=');
        if (eq <= 0) throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (이름= 없음)" + format);
        String name = item.substring(0, eq).trim(), rest = item.substring(eq + 1).trim();
        int at = rest.lastIndexOf('@');
        String cron = (at >= 0 ? rest.substring(0, at) : rest).trim();
        String zone = at >= 0 ? rest.substring(at + 1).trim() : "UTC";
        if (cron.isEmpty()) throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (cron 없음)" + format);
        if ("-".equals(cron)) return null;
        int fields = cron.split("\\s+").length;
        if (fields != 6 && fields != 7)
            throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (cron 필드 " + fields + "개 — 6 또는 7)" + format);
        try {
            ZoneId.of(zone);
        } catch (java.time.DateTimeException e) {
            throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (zone '" + zone + "' 해석 불가: " + e.getMessage() + ")" + format);
        }
        return new String[]{name, cron, zone, fields == 7 ? "quartz" : "spring"};
    }

    /** 런타임 가드: 동거 하드코딩 cron 이 관측 창 안에 발화하면 컨테이너를 띄우지 않는다 (REQ-162). */
    static void guardCoexisting(Map<String, Object> entry, Instant now, long windowSeconds) {
        for (String[] c : coexistingCrons(entry)) {
            Instant nf;
            try {
                nf = CronEval.nextFire(c[1], now, ZoneId.of(c[2]), c[3]);
            } catch (CronEval.Unsupported u) {
                throw new AssertionError("동거 하드코딩 cron " + c[0] + "=" + c[1] + " 미지원 cron 문법 — 보수적으로 발화 가능으로 처리 (" + u.getMessage() + ")");
            }
            if (nf != null && !nf.isAfter(now.plusSeconds(windowSeconds)))
                throw new AssertionError("동거 하드코딩 cron " + c[0] + "=" + c[1] + " 이 관측 창 안에 발화 (" + nf + ", 창 " + windowSeconds + "s) — 주입 경로를 쓰거나 이 시각을 피해 실행");
        }
    }

    /** 유효 zone: zone_property 가 UTC 로 덮였으면 UTC, 리터럴 zone 이면 그 zone, 없으면 UTC (REQ-112d·e). */
    static ZoneId effectiveZone(Map<String, Object> trig) {
        if (trig.get("zone_property") != null) return ZoneOffset.UTC;
        return trig.get("zone") == null ? ZoneOffset.UTC : ZoneId.of(MiniJson.str(trig.get("zone")));
    }

    static List<String> buildArgs(Map<String, Object> entry, List<String> extraArgs, Instant fireAt, Duration allowance) {
        Map<String, Object> trig = MiniJson.map(entry.get("trigger"));
        ZoneId zone = effectiveZone(trig);
        List<String> out = new ArrayList<>();
        java.util.Map<String, String> extraByKey = new java.util.HashMap<>();
        for (String e : extraArgs) if (optionKey(e) != null) extraByKey.put(optionKey(e), e);
        java.util.Set<String> dropExtra = new java.util.HashSet<>();
        for (Object o : MiniJson.list(trig.get("overrides"))) {
            String ov = MiniJson.str(o);
            String key = optionKey(ov);
            String ex = key == null ? null : extraByKey.get(key);
            if (ex == null) { out.add(ov); continue; }                                         // Spring 은 중복 옵션을 "a,b" 로 합친다 — 같은 키는 하나만 남긴다
            if (ex.equals(ov)) { dropExtra.add(ex); out.add(ov); continue; }                    // 같은 값: 중복 제거
            if (ov.contains("${FIRE_")) continue;                                               // 대상 자신의 트리거 키: 테스트 값이 이긴다
            throw new AssertionError("동거 무력화 인자 " + key + " 를 테스트가 덮어씀 (batch-map " + ov + " ← 테스트 " + ex
                    + ") — 동거 작업이 테스트 스키마를 건드릴 수 있다. 이 인자를 빼거나 batch-map 값을 그대로 쓴다");
        }
        String extra = System.getProperty("test.scheduled.extra-args", "");                            // 3a REQ-253c: 실행기가 넘기는 공통 인자(리스너 자동 기동 차단)
        if (!extra.isBlank()) for (String x : extra.split(",")) if (!x.isBlank()) out.add(x.trim());
        for (String e : extraArgs) if (!dropExtra.contains(e)) out.add(e);
        String initial = "PT" + allowance.toSeconds() + "S";
        for (int i = 0; i < out.size(); i++)
            out.set(i, out.get(i).replace("${FIRE_CRON}", oneShotCron(fireAt, zone)).replace("${FIRE_CRON_QUARTZ}", oneShotQuartzCron(fireAt, zone)).replace("${FIRE_INITIAL_DELAY}", initial));
        return out;
    }

    /** "--key=value" → "--key=" (옵션 키). 그 밖의 형식은 null. */
    static String optionKey(String arg) {
        int eq = arg == null ? -1 : arg.indexOf('=');
        return arg != null && arg.startsWith("--") && eq > 2 ? arg.substring(0, eq + 1) : null;
    }

    /** 리터럴 allowance 와 run-scheduled-job 의 실측 기반 sys prop 중 큰 값 (REQ-117e). */
    static Duration effectiveAllowance(Duration literal) {
        long sys = Long.parseLong(System.getProperty("test.scheduled.startup-allowance", "0"));
        return sys > literal.toSeconds() ? Duration.ofSeconds(sys) : literal;
    }

    static List<String> dockerCommand(String tid, List<String> appArgs) {
        return dockerCommand(tid, appArgs, System.getProperty("test.scheduled.service", "scheduled"));
    }

    static List<String> dockerCommand(String tid, List<String> appArgs, String service) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\"]")));
        cmd.remove("--rm");                                                                    // 장기 실행: 명시 stop/rm (REQ-116a)
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(List.of("-d", "--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC",
                "-e", "JAVA_TOOL_OPTIONS=" + jacoco, service));
        cmd.addAll(appArgs);
        return cmd;
    }

    static ScheduledLauncher start(String tid, String entryStem, List<String> extraArgs, Duration allowanceLiteral) throws IOException, InterruptedException {
        return start(tid, entry(entryStem), extraArgs, effectiveAllowance(allowanceLiteral));
    }

    /** 진단 전용(TimeoutDiagnosticTest): 리터럴을 그대로 쓴다 — sys prop 과의 max 규칙 미적용. */
    static ScheduledLauncher startExact(String tid, String entryStem, List<String> extraArgs, Duration allowance) throws IOException, InterruptedException {
        return start(tid, entry(entryStem), extraArgs, allowance);
    }

    /** 공통 기동 — allowance 는 호출자가 정한다(start = max 규칙 적용, startExact = 리터럴). 외부에서 우회하지 못하게 private. */
    private static ScheduledLauncher start(String tid, Map<String, Object> entry, List<String> extraArgs, Duration allowance) throws IOException, InterruptedException {
        long maxAwait = Long.parseLong(System.getProperty("test.scheduled.max-await-seconds", "600"));
        Instant now = now();
        guardCoexisting(entry, now, allowance.toSeconds() + maxAwait + 30);                    // 실패 시 docker 호출 0회
        Instant fireAt = now.plus(allowance);
        List<String> appArgs = buildArgs(entry, extraArgs, fireAt, allowance);
        return launch(tid, appArgs, fireAt, allowance, System.getProperty("test.scheduled.service", "scheduled"));
    }

    /** 컨테이너 기동 + STARTED 기록 (기록 실패 시 정리 후 전파) — start·startResident 공용. 상주형은 fireAt == null. */
    private static ScheduledLauncher launch(String tid, List<String> appArgs, Instant fireAt, Duration allowance, String service) throws IOException, InterruptedException {
        Instant startedAt = Instant.now();
        Process p = new ProcessBuilder(dockerCommand(tid, appArgs, service)).redirectErrorStream(true).start();
        BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
        boolean exited = p.waitFor(60, TimeUnit.SECONDS);
        if (!exited || p.exitValue() != 0) {
            p.destroyForcibly();
            String rm = BatchLauncher.dockerRemove(BatchLauncher.containerName(tid));
            AssertionError e = new AssertionError("scheduled container start failed" + (exited ? " (exit " + p.exitValue() + ")" : " (60s 초과)") + ": " + BatchLauncher.redact(out.joinTail()));
            if (rm != null) e.addSuppressed(new IOException(rm));
            throw e;
        }
        ScheduledLauncher l = new ScheduledLauncher(tid, startedAt, fireAt, allowance, appArgs);
        try {
            BatchLauncher.writeRunRecord(tid, appArgs, -1, startedAt, Instant.now(), BatchLauncher.redact(out.joinTail()), "STARTED");
        } catch (IOException | RuntimeException recordFailure) {                               // 기록 실패로 컨테이너가 고아가 되지 않게 정리 후 전파
            l.stopped = true;
            try {
                Process s = new ProcessBuilder(BatchLauncher.dockerBinary(), "stop", "-t", "10", l.name).redirectErrorStream(true).start();
                BatchLauncher.TailDrain sd = BatchLauncher.TailDrain.start(s.getInputStream());
                if (!s.waitFor(40, TimeUnit.SECONDS)) s.destroyForcibly();
                sd.joinTail();
            } catch (IOException stopFailure) {
                recordFailure.addSuppressed(stopFailure);
            }
            String rm = BatchLauncher.dockerRemove(l.name);
            if (rm != null) recordFailure.addSuppressed(new IOException(rm));
            throw recordFailure;
        }
        return l;
    }

    Instant fireAt() { return fireAt; }
    String containerName() { return name; }

    static ScheduledLauncher startResident(String tid, String entryStem, TestSchema schema, Effect target, List<String> extraArgs) throws Exception {
        return startResident(tid, entryStem, schema.db(), schema.containerJdbcUrl(), target, extraArgs);
    }

    /** 상주형 기동 (spec §8.1·§8.2): 가드 → 기동 직전 기준값 → 원래 진입점 + 테스트 스키마 URL + batch-map 무력화 인자. 발화 시각 없음. */
    static ScheduledLauncher startResident(String tid, String entryStem, SchemaDb db, String containerJdbcUrl, Effect target, List<String> extraArgs) throws Exception {
        for (String x : extraArgs)
            if (x != null && x.startsWith("--spring.datasource.url="))                               // Boot 는 중복 옵션을 "a,b" 로 합친다 — URL 은 런처가 한 번만 붙인다
                throw new IllegalArgumentException("startResident extraArgs 에 --spring.datasource.url= 를 주지 않는다 (런처가 containerJdbcUrl 로 붙인다): " + x);
        Map<String, Object> entry = entry(entryStem);
        Duration allowance = effectiveAllowance(Duration.ofSeconds(10));
        Instant now = now();
        long window = residentWindow(entry);
        guardCoexisting(entry, now, allowance.toSeconds() + window + 30);                       // 실패 시 docker 호출 0회
        long base = countEffect(db, target, tid);
        List<String> extra = new ArrayList<>(extraArgs);
        extra.add("--spring.datasource.url=" + containerJdbcUrl);
        Object svc = MiniJson.map(entry.get("trigger")).get("service");
        ScheduledLauncher l = launch(tid, buildArgs(entry, extra, now, allowance), null, allowance,
                svc == null ? System.getProperty("test.scheduled.service", "scheduled") : MiniJson.str(svc));
        l.effectDb = db;
        l.baseline = base;
        l.observeWindow = window;
        return l;
    }

    static long residentWindow(Map<String, Object> entry) {
        Object w = MiniJson.map(entry.get("observe")).get("window_s");
        return w == null ? 60 : (long) Double.parseDouble(MiniJson.str(w));
    }

    long baseline() { return baseline; }

    long effectCount(Effect target) throws Exception { return countEffect(effectDb, target, tid); }

    static long countEffect(SchemaDb db, Effect t, String tid) throws Exception {
        return "wiremock".equals(t.kind()) ? wiremockCount(t.method() == null ? "ANY" : t.method(), t.urlPathPattern(tid)) : db.count(t.countSql());
    }

    /** WireMock /__admin/requests/count (urlPathPattern) — 생성 테스트의 WireMockStubs 에 기대지 않는 자체 구현. */
    static long wiremockCount(String method, String urlPathPattern) throws IOException, InterruptedException {
        String body = "{\"method\":\"" + jsonEscape(method) + "\",\"urlPathPattern\":\"" + jsonEscape(urlPathPattern) + "\"}";
        java.net.http.HttpResponse<String> r = java.net.http.HttpClient.newHttpClient().send(
                java.net.http.HttpRequest.newBuilder(java.net.URI.create(System.getProperty("test.wiremock.url", "http://localhost:9091") + "/__admin/requests/count"))
                        .header("Content-Type", "application/json").POST(java.net.http.HttpRequest.BodyPublishers.ofString(body)).build(),
                java.net.http.HttpResponse.BodyHandlers.ofString());
        Matcher m = Pattern.compile("\"count\"\\s*:\\s*(\\d+)").matcher(r.body());
        if (r.statusCode() != 200 || !m.find()) throw new AssertionError("WireMock 요청 수 조회 실패 status=" + r.statusCode());
        return Long.parseLong(m.group(1));
    }

    private static String jsonEscape(String v) { return v.replace("\\", "\\\\").replace("\"", "\\\""); }

    /** 500ms 마다 컨테이너 상태 → 효과 수. 기준값 + n 이상이면 반환, 컨테이너가 먼저 끝나면 즉시 실패, 시한(allowance + window) 초과도 실패 (spec §8.2). */
    long awaitEffect(Effect target, long minEffects, Duration window) throws Exception {
        if (window.toSeconds() > observeWindow)                                                  // 동거 cron 가드 창(allowance + observe.window_s + 30)이 관측을 덮도록
            throw new IllegalArgumentException("awaitEffect window " + window.toSeconds() + "s > batch-map observe.window_s " + observeWindow + "s — 가드 창 밖 관측은 허용하지 않는다");
        Instant deadline = Instant.now().plus(allowance).plus(window);
        long seen = baseline;
        while (Instant.now().isBefore(deadline)) {
            String state = containerState();
            if (!state.startsWith("running")) {
                String code = state.contains(" ") ? state.substring(state.lastIndexOf(' ') + 1) : "?";
                String tail = logTail(50);
                stop();
                throw new AssertionError("SUT exited before effect (exit " + code + "): " + BatchLauncher.redact(tail));
            }
            seen = countEffect(effectDb, target, tid);
            if (seen >= baseline + minEffects) return seen;
            Thread.sleep(500);
        }
        stop();
        throw new AssertionError("resident effect not observed within " + window.toSeconds() + "s (allowance " + allowance.toSeconds() + "s): observed=" + (seen - baseline));
    }

    /** docker inspect → "<Status> <ExitCode>" (예: "running 0", "exited 137"). 조회 실패면 그 출력 그대로. */
    String containerState() throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        return d.joinTail().trim();
    }

    String logTail(int lines) throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "logs", "--tail", String.valueOf(lines), name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        return d.joinTail();
    }

    /** countSql 결과가 expected 가 될 때까지 500ms 폴링. 타임아웃이면 stop() 후 미발화 진단 메시지로 실패 (REQ-115). */
    void awaitDb(SchemaDb db, String countSql, long expected, Duration timeout) throws Exception {
        Instant deadline = Instant.now().plus(timeout);
        while (Instant.now().isBefore(deadline)) {
            if (db.count(countSql) == expected) return;
            Thread.sleep(500);
        }
        String startedLine = startedSeconds();
        stop();
        throw new AssertionError("스케줄 미발화: fireAt=" + (fireAt == null ? "n/a(resident)" : fireAt) + " allowance=" + allowance.toSeconds() + "s timeout=" + timeout.toSeconds() + "s"
                + (startedLine == null ? " (기동 로그 없음 — 컨테이너 로그 확인)"
                        : " — 실측 기동 " + startedLine + "s > allowance 이면 allowance 를 ≥ " + (long) Math.ceil(Double.parseDouble(startedLine) * 2) + "s 로")
                + " — 또는 주입 경로를 사용");
    }

    /** docker logs <name> 를 폴링해 첫 매치를 반환 (진단 전용 — 단언 근거로 쓰지 않는다, SB6). 타임아웃이면 null. */
    String awaitLog(Pattern pattern, Duration timeout) throws IOException, InterruptedException {
        Instant deadline = Instant.now().plus(timeout);
        while (Instant.now().isBefore(deadline)) {
            Matcher m = pattern.matcher(dockerLogs());
            if (m.find()) return m.group();
            Thread.sleep(500);
        }
        return null;
    }

    private String dockerLogs() throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "logs", name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        return d.joinTail();
    }

    private String startedSeconds() {
        try {
            Matcher m = STARTED.matcher(dockerLogs());
            return m.find() ? m.group(1) : null;
        } catch (IOException e) {
            return null;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return null;
        }
    }

    /** inspect(정지 전) → docker stop -t 10 → inspect(정지 후, forced 판정) → rm -f(실패 시 1회 재시도, 그래도 남으면 leak). 두 번째 호출은 아무것도 하지 않는다 (REQ-116c). */
    void stop() throws IOException, InterruptedException {
        if (stopped) return;
        stopped = true;
        boolean wasRunning = containerState().startsWith("running");                            // 이미 스스로 끝난 SUT(예: OOM 137)는 forced 가 아니다
        Process s = new ProcessBuilder(BatchLauncher.dockerBinary(), "stop", "-t", "10", name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain sd = BatchLauncher.TailDrain.start(s.getInputStream());
        boolean waitExceeded = !s.waitFor(40, TimeUnit.SECONDS);
        if (waitExceeded) s.destroyForcibly();
        sd.joinTail();
        String after = containerState();
        forced = wasRunning && (waitExceeded || after.startsWith("running") || after.endsWith(" 137"));   // SIGTERM 유예 초과 → SIGKILL 또는 rm -f 가 죽임 (spec §11)
        String rm = BatchLauncher.dockerRemove(name);
        if (rm != null) rm = BatchLauncher.dockerRemove(name);                                  // 1회 재시도 — 그래도 남으면 leak
        BatchLauncher.writeRunRecord(tid, args, 0, started, Instant.now(), BatchLauncher.redact(rm == null ? "" : rm), rm == null ? "STOPPED" : "TIMEOUT", forced, rm != null);   // rm 실패는 기록 — 누수 게이트가 잔존을 다시 확인
    }

    @Override public void close() throws IOException, InterruptedException { stop(); }

    /** selftest: --dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…> — allowance·가드 결과·docker 명령(한 줄에 토큰 하나). */
    public static void main(String[] a) throws Exception {
        if (a.length >= 4 && "--dry-run".equals(a[0])) {
            Map<String, Object> entry = MiniJson.parse(Files.readString(Path.of(a[2])));
            Duration allowance = effectiveAllowance(Duration.ofSeconds(Long.parseLong(a[3])));
            Instant now = now();
            long maxAwait = Long.parseLong(System.getProperty("test.scheduled.max-await-seconds", "600"));
            System.out.println("allowance=" + allowance.toSeconds());
            try {
                guardCoexisting(entry, now, allowance.toSeconds() + maxAwait + 30);
                System.out.println("guard=OK");
            } catch (AssertionError e) {
                System.out.println("guard=FAIL " + e.getMessage());
                return;
            }
            for (String tok : dockerCommand(a[1], buildArgs(entry, Arrays.asList(a).subList(4, a.length), now.plus(allowance), allowance))) System.out.println(tok);
        }
    }
}
