package com.example.resident.blackbox;
// bbtg-support-version: 4d

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** 프로퍼티 경로: 1회 발화 값으로 장기 실행 컨테이너를 띄우고 업무 DB 폴링으로 발화를 관측한 뒤 stop/rm 한다
 *  (bbtg generate-scheduled-tests 템플릿, spec §2.2). BatchLauncher 의 static 헬퍼를 조립한다 (final 이라 상속 불가). 내부 클래스 import 없음. */
final class ScheduledLauncher implements AutoCloseable {
    private static final Pattern STARTED = Pattern.compile("Started \\S+ in ([0-9.]+) seconds");
    private final String tid, name;
    private final Instant started;
    /** 발화 예정 시각 — 재정의 placeholder 면 기동 전에, 시계 이동(4c)이면 준비 뒤 agent shift 신호의 fire_real_ms 로 정한다. */
    private Instant fireAt;
    // ── 4c: 시계 이동 (spec §7.3·§7.6) — clockScope != null 이면 이 실행은 agent clock 블록을 붙였다 ──
    private String clockScope;
    private final Duration allowance;
    private final List<String> args;
    private boolean stopped;
    private SchemaDb effectDb;
    private long baseline;
    private boolean forced;
    // ── 4b: 비 Boot 상주형·agent (spec §4.3·§7.2·§8) ──
    private Instant readyAt, firstEffectAt, bootStartedSeenAt;
    private Path agentCfg, overlayTidDir;
    private String bootAgentSignal, nudgeNote, entryStem;
    private boolean agentApplied, filesCleaned, bootAgent, bootAgentErrorsChecked;
    /** 기동 인자 중 schedule 역할 주기 키 재정의(periodShrink — trigger.period_override·loop.period.source.key) (원장 2026-10-23). 없으면 빈 목록. */
    private List<String> periodOverride = J8.<String>listOf();
    private Map<String, Object> entryMap;
    private long nudgeGuardS;

    /** 상주형(F6a) 관측 대상 — batch-map observe.target 을 옮긴다 (spec §6.3·§8.2). */
    /*  4d: record → final class (Java 8) — 접근자 이름·생성 시 검사·record 형식 equals/hashCode/toString 유지. */
    static final class Effect {
        private static final Pattern TABLE_ID = Pattern.compile("^[A-Za-z_][A-Za-z0-9_$.]*$");
        private final String kind;
        private final String table;
        private final String predicate;
        private final String method;
        private final String pathSuffix;

        /** db_write 는 표 식별자·predicate 형식을 생성 시점에 검사한다 — 잘못된 batch-map 이 다른 문장으로 번지지 않게 (fail closed). */
        Effect(String kind, String table, String predicate, String method, String pathSuffix) {
            if ("db_write".equals(kind)) {
                if (table == null || !TABLE_ID.matcher(table).matches())
                    throw new IllegalArgumentException("Effect db_write 표 식별자 형식 오류: '" + table + "' (허용 ^[A-Za-z_][A-Za-z0-9_$.]*$)");
                if (predicate != null && (predicate.contains(";") || predicate.contains("--") || predicate.contains("/*")))
                    throw new IllegalArgumentException("Effect db_write predicate 에 ';'·'--'·'/*' 는 허용하지 않는다: '" + predicate + "'");
            }
            this.kind = kind; this.table = table; this.predicate = predicate; this.method = method; this.pathSuffix = pathSuffix;
        }

        String kind() { return kind; }
        String table() { return table; }
        String predicate() { return predicate; }
        String method() { return method; }
        String pathSuffix() { return pathSuffix; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Effect)) return false;
            Effect x = (Effect) o;
            return Objects.equals(kind, x.kind) && Objects.equals(table, x.table) && Objects.equals(predicate, x.predicate) && Objects.equals(method, x.method)
                    && Objects.equals(pathSuffix, x.pathSuffix);
        }
        @Override public int hashCode() { return Objects.hash(kind, table, predicate, method, pathSuffix); }
        @Override public String toString() {
            return "Effect[kind=" + kind + ", table=" + table + ", predicate=" + predicate + ", method=" + method + ", pathSuffix=" + pathSuffix + "]";
        }

        static Effect dbWrite(String table, String predicate) { return new Effect("db_write", table, predicate, null, null); }
        static Effect wiremock(String method, String pathSuffix) { return new Effect("wiremock", null, null, method, pathSuffix); }
        String countSql() { return "SELECT COUNT(*) FROM " + table + (predicate == null || J8.isBlank(predicate) ? "" : " WHERE " + predicate); }

        /** WireMock urlPathPattern: /t/<tid>/ 접두, path_suffix 가 있으면 접미까지 (리터럴은 정규식 이스케이프, {var} → [^/]+) — spec §18 E-17. */
        String urlPathPattern(String tid) {
            if (pathSuffix == null || J8.isBlank(pathSuffix)) return "/t/" + tid + "/.*";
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
        Path p = Paths.get(System.getProperty("test.scheduled.batch-map-dir", ".bbtg/artifacts/batch-map"), entryStem + ".json");
        return MiniJson.parse(J8.readString(p));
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

    /** batch-map coexisting + F9 동거(cohabitants[].expr) + sys prop test.scheduled.coexisting-crons("<name>=<cron>[@zone][;…]") 병합 → 가드 입력 {name, cron, zone, dialect}.
     *  cron "-"(Spring CRON_DISABLED)는 발화하지 않으므로 가드 대상에서 뺀다. 4c: agent *_suppress 로 무력화된 동거(cohabitants[].neutralized_by == "agent")도 뺀다
     *  — 등록은 남지만 발화하지 않는다 (spec §6.3). 방언은 batch-map cron_dialect(spring·quartz·unix·cron4j), F9 동거는 cron4j 이면 cron4j, 아니면 필드 수. */
    static List<String[]> coexistingCrons(Map<String, Object> entry) {
        List<String[]> out = new ArrayList<>();
        java.util.Set<String> neutralized = new java.util.HashSet<>();
        for (Object o : MiniJson.list(entry.get("cohabitants"))) {
            Map<String, Object> c = MiniJson.map(o);
            if ("agent".equals(c.get("neutralized_by"))) neutralized.add(MiniJson.str(c.get("name")));
        }
        for (Object o : MiniJson.list(entry.get("coexisting"))) {
            Map<String, Object> c = MiniJson.map(o);
            if (neutralized.contains(MiniJson.str(c.get("name")))) continue;
            if (c.get("cron") != null && !"-".equals(MiniJson.str(c.get("cron")).trim()) && !String.valueOf(c.get("trigger")).endsWith("externalized"))   // 리터럴 cron = 하드코딩 (quartz.jdbc/ram 의 리터럴 트리거 포함)
                out.add(new String[]{MiniJson.str(c.get("name")), MiniJson.str(c.get("cron")), c.get("zone") == null ? "UTC" : MiniJson.str(c.get("zone")),
                        c.get("cron_dialect") == null ? "spring" : MiniJson.str(c.get("cron_dialect"))});
        }
        for (Object o : MiniJson.list(entry.get("cohabitants"))) {                                 // 4c F9: 무력화되지 않은 cron 라이브러리 동거의 식
            Map<String, Object> c = MiniJson.map(o);
            String expr = MiniJson.str(c.get("expr"));
            if (expr == null || J8.isBlank(expr) || neutralized.contains(MiniJson.str(c.get("name")))) continue;
            String dialect = c.get("cron_dialect") != null ? MiniJson.str(c.get("cron_dialect"))
                    : "cron4j".equals(c.get("scheduler")) ? "cron4j" : dialectOfFields(expr.trim().split("\\s+").length);
            out.add(new String[]{MiniJson.str(c.get("name")), expr.trim(), c.get("zone") == null ? "UTC" : MiniJson.str(c.get("zone")), dialect});
        }
        for (String item : System.getProperty("test.scheduled.coexisting-crons", "").split(";")) {
            if (J8.isBlank(item)) continue;
            String[] parsed = parseCoexistingItem(item.trim());
            if (parsed != null) out.add(parsed);
        }
        return out;
    }

    /** 필드 수 → 방언: 5 = unix(분 단위), 7 = quartz, 그 밖 = spring (6필드). */
    private static String dialectOfFields(int fields) { return fields == 5 ? "unix" : fields == 7 ? "quartz" : "spring"; }

    /** sys prop 항목 "<name>=<cron>[@zone]" → {name, cron, zone, dialect(5필드 = unix, 6 = spring, 7 = quartz)}. cron "-" 는 null(가드 대상 아님).
     *  형식 오류(이름·cron 없음, 필드 수 ∉ {5, 6, 7}, zone 해석 불가)는 항목을 밝힌 AssertionError — 조용히 건너뛰면 가드가 공허해진다. */
    static String[] parseCoexistingItem(String item) {
        String format = " — 형식 <FQN#method 또는 group.name>=<cron unix 5필드 | 6필드 | Quartz 7필드>[@<zone>], 항목 구분 ';'";
        int eq = item.indexOf('=');
        if (eq <= 0) throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (이름= 없음)" + format);
        String name = item.substring(0, eq).trim(), rest = item.substring(eq + 1).trim();
        int at = rest.lastIndexOf('@');
        String cron = (at >= 0 ? rest.substring(0, at) : rest).trim();
        String zone = at >= 0 ? rest.substring(at + 1).trim() : "UTC";
        if (cron.isEmpty()) throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (cron 없음)" + format);
        if ("-".equals(cron)) return null;
        int fields = cron.split("\\s+").length;
        if (fields < 5 || fields > 7)
            throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (cron 필드 " + fields + "개 — 5, 6 또는 7)" + format);
        try {
            ZoneId.of(zone);
        } catch (java.time.DateTimeException e) {
            throw new AssertionError("test.scheduled.coexisting-crons 항목 형식 오류: '" + item + "' (zone '" + zone + "' 해석 불가: " + e.getMessage() + ")" + format);
        }
        return new String[]{name, cron, zone, dialectOfFields(fields)};
    }

    /** 런타임 가드: 동거 하드코딩 cron 이 관측 창 안에 발화하면 컨테이너를 띄우지 않는다 (REQ-162). */
    static void guardCoexisting(Map<String, Object> entry, Instant now, long windowSeconds) {
        java.util.Set<String> uncontrolled = new java.util.HashSet<>();                               // 4a·4b: 효과가 겹치지 않아 실행을 허용한 무력화 불가 동거 — 발화해도 대상 관측과 무관
        for (Object o : MiniJson.list(entry.get("cohabitants_uncontrolled"))) uncontrolled.add(MiniJson.str(o));
        for (String[] c : coexistingCrons(entry)) {
            if (uncontrolled.contains(c[0])) continue;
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
        return buildArgs(entry, extraArgs, fireAt, allowance, true);
    }

    /** sysExtra = test.scheduled.extra-args(3a 리스너 자동 기동 차단 — Boot 인자)를 덧붙일지. 비 Boot 는 앱 인자가 없으므로 false. */
    static List<String> buildArgs(Map<String, Object> entry, List<String> extraArgs, Instant fireAt, Duration allowance, boolean sysExtra) {
        Map<String, Object> trig = MiniJson.map(entry.get("trigger"));
        ZoneId zone = fireZone(entry);
        String granularity = MiniJson.str(MiniJson.map(entry.get("clock")).get("granularity"));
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
        String extra = sysExtra ? System.getProperty("test.scheduled.extra-args", "") : "";            // 3a REQ-253c: 실행기가 넘기는 공통 인자(리스너 자동 기동 차단)
        if (!J8.isBlank(extra)) for (String x : extra.split(",")) if (!J8.isBlank(x)) out.add(x.trim());
        for (String e : extraArgs) if (!dropExtra.contains(e)) out.add(e);
        String initial = "PT" + allowance.getSeconds() + "S";
        for (int i = 0; i < out.size(); i++)
            out.set(i, out.get(i).replace("${FIRE_CRON}", oneShotCron(fireAt, zone)).replace("${FIRE_CRON_QUARTZ}", oneShotQuartzCron(fireAt, zone)).replace("${FIRE_INITIAL_DELAY}", initial)
                    .replace("${FIRE_CRON_UNIX}", oneShotUnixCron(fireAt, zone)).replace("${FIRE_TIME}", fireTime(fireAt, zone, granularity)));   // 4c spec §6.3
        return out;
    }

    /** placeholder 치환 존: trigger.zone·zone_property 가 있으면 4a 규칙(effectiveZone), 없으면 4c cron_main 의 cron.zone·clock.zone(앱이 비교하는 존), 그 밖 UTC. */
    static ZoneId fireZone(Map<String, Object> entry) {
        Map<String, Object> trig = MiniJson.map(entry.get("trigger"));
        if (trig.get("zone") != null || trig.get("zone_property") != null || !"cron_main".equals(entry.get("kind"))) return effectiveZone(trig);
        Object z = MiniJson.map(entry.get("cron")).get("zone");
        if (z == null) z = MiniJson.map(entry.get("clock")).get("zone");
        return z == null ? ZoneOffset.UTC : ZoneId.of(MiniJson.str(z));
    }

    /** 1회 발화 시각 규칙 (spec §6.3): args(trigger.overrides + 호출자 인자)에 ${FIRE_CRON}·${FIRE_CRON_QUARTZ}·${FIRE_CRON_UNIX}·${FIRE_TIME} 중 하나라도 있으면 정한다.
     *  분 단위(${FIRE_CRON_UNIX}, clock.granularity == minute 인 ${FIRE_TIME}) → ceilToMinute(now + lead), 초 단위 → now + lead, 없으면 null.
     *  한 엔트리에 두 단위가 섞이면 IllegalArgumentException (fail closed — 어느 쪽 시각에 맞춰도 다른 쪽은 놓친다). */
    static Instant fireAtFor(Map<String, Object> entry, List<String> args, Instant now, long leadS) {
        boolean minuteTime = "minute".equals(MiniJson.str(MiniJson.map(entry.get("clock")).get("granularity")));
        boolean minute = false, second = false;
        for (String a : args) {
            if (a == null) continue;
            if (a.contains("${FIRE_CRON_UNIX}")) minute = true;
            if (a.contains("${FIRE_TIME}")) { if (minuteTime) minute = true; else second = true; }
            if (a.contains("${FIRE_CRON}") || a.contains("${FIRE_CRON_QUARTZ}")) second = true;
        }
        if (minute && second) throw new IllegalArgumentException("mixed fire placeholder units (minute and second) in one entry");
        if (minute) return ceilToMinute(now.plusSeconds(leadS));
        return second ? now.plusSeconds(leadS) : null;
    }

    /** "--key=value" → "--key=" (옵션 키). 그 밖의 형식은 null. */
    static String optionKey(String arg) {
        int eq = arg == null ? -1 : arg.indexOf('=');
        return arg != null && arg.startsWith("--") && eq > 2 ? arg.substring(0, eq + 1) : null;
    }

    /** 리터럴 allowance 와 run-scheduled-job 의 실측 기반 sys prop 중 큰 값 (REQ-117e). */
    static Duration effectiveAllowance(Duration literal) {
        long sys = Long.parseLong(System.getProperty("test.scheduled.startup-allowance", "0"));
        return sys > literal.getSeconds() ? Duration.ofSeconds(sys) : literal;
    }

    static List<String> dockerCommand(String tid, List<String> appArgs) {
        return dockerCommand(tid, appArgs, System.getProperty("test.scheduled.service", "scheduled"));
    }

    static List<String> dockerCommand(String tid, List<String> appArgs, String service) {
        return dockerCommand(tid, appArgs, service, null, J8.<String>listOf());
    }

    /** Boot 명령. agentOpt != null(Boot F7 agent)이면 JAVA_TOOL_OPTIONS = <jacoco> <agentOpt>, mounts 는 서비스 이름 앞에 둔다.
     *  agentOpt == null·mounts 비어 있음이면 4a 와 바이트 단위로 같다 (REQ-594a). */
    static List<String> dockerCommand(String tid, List<String> appArgs, String service, String agentOpt, List<String> mounts) {
        List<String> cmd = baseRunArgv();
        String jacoco = jacocoOpts(tid);
        cmd.addAll(J8.listOf("-d", "--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC",
                "-e", "JAVA_TOOL_OPTIONS=" + (agentOpt == null ? jacoco : (jacoco + " " + agentOpt).trim())));
        cmd.addAll(mounts);
        cmd.add(service);
        cmd.addAll(appArgs);
        return cmd;
    }

    private static List<String> baseRunArgv() {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\"]")));
        cmd.remove("--rm");                                                                    // 장기 실행: 명시 stop/rm (REQ-116a)
        return cmd;
    }

    private static String jacocoOpts(String tid) { return System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid); }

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
        guardCoexisting(entry, now, allowance.getSeconds() + maxAwait + 30);                    // 실패 시 docker 호출 0회
        Instant fireAt = now.plus(allowance);
        List<String> appArgs = buildArgs(entry, extraArgs, fireAt, allowance);
        return launch(tid, appArgs, fireAt, allowance, System.getProperty("test.scheduled.service", "scheduled"));
    }

    /** 컨테이너 기동 + STARTED 기록 (기록 실패 시 정리 후 전파) — start·startResident 공용. 상주형은 fireAt == null. */
    private static ScheduledLauncher launch(String tid, List<String> appArgs, Instant fireAt, Duration allowance, String service) throws IOException, InterruptedException {
        return launchCmd(tid, dockerCommand(tid, appArgs, service), J8.<String, String>mapOf(), appArgs, fireAt, allowance);
    }

    /** cmd 를 env(자식 프로세스 env — 비 Boot 는 JAVA_TOOL_OPTIONS·env override 값이 여기로만 간다)로 실행한다. recordArgs 는 실행 기록용 인자. */
    private static ScheduledLauncher launchCmd(String tid, List<String> cmd, Map<String, String> env, List<String> recordArgs, Instant fireAt, Duration allowance)
            throws IOException, InterruptedException {
        List<String> appArgs = recordArgs;
        Instant startedAt = Instant.now();
        ProcessBuilder pb = new ProcessBuilder(cmd).redirectErrorStream(true);
        pb.environment().putAll(env);
        Process p = pb.start();
        BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
        boolean exited = p.waitFor(60, TimeUnit.SECONDS);
        if (!exited || p.exitValue() != 0) {
            p.destroyForcibly();
            String rm = BatchLauncher.dockerRemove(BatchLauncher.containerName(tid));
            AssertionError e = new AssertionError("scheduled container start failed" + (exited ? " (exit " + p.exitValue() + ")" : " (60s 초과)") + ": " + redact(out.joinTail()));
            if (rm != null) e.addSuppressed(new IOException(rm));
            throw e;
        }
        ScheduledLauncher l = new ScheduledLauncher(tid, startedAt, fireAt, allowance, appArgs);
        try {
            BatchLauncher.writeRunRecord(tid, appArgs, -1, startedAt, Instant.now(), redact(out.joinTail()), "STARTED");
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
        Map<String, Object> entry = entry(entryStem);
        if (isNonBoot(entry)) return startNonBoot(tid, entryStem, entry, db, containerJdbcUrl, target, extraArgs);   // spec §7.2 (runtime ∈ {spring, plain})
        for (String x : extraArgs)
            if (x != null && x.startsWith("--spring.datasource.url="))                               // Boot 는 중복 옵션을 "a,b" 로 합친다 — URL 은 런처가 한 번만 붙인다
                throw new IllegalArgumentException("startResident extraArgs 에 --spring.datasource.url= 를 주지 않는다 (런처가 containerJdbcUrl 로 붙인다): " + x);
        Map<String, Object> agent = "agent".equals(injectionMode(entry)) ? MiniJson.map(entry.get("agent")) : null;
        AgentTokens tokens = agentTokens(extraArgs, agent);                                      // 런처 전용 토큰은 앱 인자로 넘기지 않는다 (REQ-536b·c)
        Duration allowance = effectiveAllowance(Duration.ofSeconds(10));
        Instant now = now();
        long window = residentWindow(entry);
        guardCoexisting(entry, now, allowance.getSeconds() + window + 30);                       // 실패 시 docker 호출 0회
        long base = countEffect(db, target, tid);
        List<String> extra = new ArrayList<>(tokens.rest());
        extra.add("--spring.datasource.url=" + containerJdbcUrl);
        Object svc = MiniJson.map(entry.get("trigger")).get("service");
        String service = svc == null ? System.getProperty("test.scheduled.service", "scheduled") : MiniJson.str(svc);
        List<String> appArgs = buildArgs(entry, extra, now, allowance);
        ScheduledLauncher l;
        if (agent == null) {
            l = launch(tid, appArgs, null, allowance, service);                                   // injection.mode 없음·none: 4a 와 같은 argv (REQ-594a)
        } else {                                                                                 // Boot F7·forms-mixed: agent 부착 (REQ-533b)
            Path cfg = writeAgentConfig(tid, agent, tokens);
            try {
                l = launchCmd(tid, dockerCommand(tid, appArgs, service, AGENT_OPT, agentMounts(cfg)), J8.<String, String>mapOf(), appArgs, null, allowance);
            } catch (Throwable t) {
                deleteQuietly(cfg, tid);
                throw t;
            }
            l.agentCfg = cfg;
            l.bootAgentSignal = agentSignal(agent);                                              // suppress/pause 전용이면 null — 오류 신호 검사는 그래도 한다 (bootAgent)
            l.bootAgent = true;
        }
        l.effectDb = db;
        l.baseline = base;
        l.observeWindow = window;
        l.periodOverride = periodOverrideArgs(entry, extraArgs);
        l.readyAt = l.started.plus(allowance);                                                   // Boot: 준비 시각 = 기동 + allowance(문서화된 상한) — assertFiredWithin 구간용 (원장 2026-10-23)
        return l;
    }

    // ───────────────────────── 4b: 비 Boot 상주형 (spec §7.2·§8.1·§8.2) ─────────────────────────

    static final String AGENT_OPT = "-javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties";
    static final String PERIOD_TOKEN = "--bbtg.agent.period-ms=", FIRE_TOKEN = "--bbtg.agent.fire=";
    /** Boot F7: 2차 Started 로그 검출 뒤 이 시간 안에 대상 applied 신호가 없으면 실패 (spec §4.3). */
    static final long BOOT_AGENT_DEADLINE_S = 10;

    /** BOOT_AGENT_DEADLINE_S — selftest 만 test.scheduled.selftest.boot-agent-deadline-s 로 줄인다(생성 테스트·실행기는 넘기지 않음). */
    static long bootAgentDeadlineS() { return Long.getLong("test.scheduled.selftest.boot-agent-deadline-s", BOOT_AGENT_DEADLINE_S); }
    /** 재정의 크론 발화 시각과 준비 완료 사이의 최소 여유 (spec §7.2 5). */
    static final long READY_MARGIN_S = 5;

    /** 초·나노가 0이면 그대로, 아니면 다음 분 경계 (spec §6.3 — Python cron_eval.ceil_to_minute 와 같은 값). */
    static Instant ceilToMinute(Instant now) {
        Instant floor = now.truncatedTo(java.time.temporal.ChronoUnit.MINUTES);
        return floor.equals(now) ? now : floor.plusSeconds(60);
    }

    /** fireAt 의 존 로컬 분·시·일·월로 만든 1회 unix 크론 `m h d M *` (Python cron_eval.one_shot_unix_cron). */
    static String oneShotUnixCron(Instant fireAt, ZoneId zone) {
        ZonedDateTime local = fireAt.atZone(zone);
        return local.getMinute() + " " + local.getHour() + " " + local.getDayOfMonth() + " " + local.getMonthValue() + " *";
    }

    /** 존 로컬 `HH:mm`(granularity "minute") 또는 `HH:mm:ss` (Python cron_eval.fire_time). */
    static String fireTime(Instant fireAt, ZoneId zone, String granularity) {
        return fireAt.atZone(zone).format(java.time.format.DateTimeFormatter.ofPattern("minute".equals(granularity) ? "HH:mm" : "HH:mm:ss"));
    }
    private static final Pattern AGENT_KEY = Pattern.compile("[A-Za-z0-9._]+");
    private static final Pattern AGENT_VALUE = Pattern.compile("[A-Za-z0-9._$#:,-]*");
    // ── 4c agent 설정 v2 키별 문자 집합 (spec §5.3, Ruling PF-2) — Python agent_plan ID_RE·EXPR_RE·CLOCK_*·AgentConfig 와 같다 ──
    private static final Pattern AGENT_ID = Pattern.compile("[A-Za-z0-9._$#:,@-]{1,200}");
    private static final Pattern AGENT_EXPR = Pattern.compile("[0-9A-Za-z*/,?#\\- ]{1,120}");
    private static final Pattern CLOCK_TARGET = Pattern.compile("([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?");
    private static final Pattern CLOCK_ZONE = Pattern.compile("[A-Za-z0-9_+\\-]+(/[A-Za-z0-9_+\\-]+)*");
    static final List<String> AGENT_ACTIONS = J8.listOf("fire", "suppress", "cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress");
    static final List<String> FIRE_ACTIONS = J8.listOf("fire", "cron4j_fire", "cronutils_fire");
    static final List<String> CRON_ACTIONS = J8.listOf("cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress");
    /** clock.scope 금지 접두 (Python agent_plan.SCOPE_FORBIDDEN). */
    static final List<String> SCOPE_FORBIDDEN = J8.listOf("java.", "javax.", "jdk.", "sun.", "io.bbtg.", "com.cronutils.", "it.sauronsoftware.");
    static final String CLOCK_SHIFT_SIGNAL = "BBTG_AGENT clock action=shift", CLOCK_FIRST_READ_SIGNAL = "BBTG_AGENT clock first_read";
    /** agent 준비 신호 (Installer: `BBTG_AGENT ready version=… sites=… clock=yes|no`) — 정지 시 run record stdout_tail 에 남긴다 (4d REQ-588b). */
    static final String AGENT_READY_SIGNAL = "BBTG_AGENT ready";
    /** 기록할 준비 신호의 고정 형식 — 그 뒤 꼬리(임의 로그 텍스트)는 남기지 않는다. */
    private static final Pattern AGENT_READY_FORMAT = Pattern.compile("^BBTG_AGENT ready version=\\S+ sites=\\S+ clock=(?:yes|no)");
    private static final Pattern FIRE_REAL_MS = Pattern.compile("\\bfire_real_ms=(\\d+)\\b");
    private static final Pattern ENV_KEY = Pattern.compile("[A-Z_][A-Z0-9_]*");
    /** 호스트 docker CLI 의 환경에 들어가는 env override 키 금지 목록 (보안: DOCKER_HOST·PATH·LD_* 등으로 호스트 docker 를 탈취하지 못하게). Python config_sources.ENV_KEY_DENY_* 와 동일해야 한다(selftest 가 대조). */
    static final String[] ENV_KEY_DENY_PREFIXES = {"DOCKER_", "COMPOSE_", "LD_", "DYLD_", "BUILDKIT_", "PYTHON", "NODE_", "JAVA_", "JDK_", "_JAVA_", "BBTG_",
            "GO", "XDG_", "GIT_", "SSH_", "CONTAINERS_", "MALLOC_", "AWS_", "GOOGLE_", "AZURE_", "RES_"};
    static final java.util.Set<String> ENV_KEY_DENY_NAMES = J8.setOf("PATH", "HOME", "USER", "SHELL", "TMPDIR", "BASH_ENV", "ENV", "IFS", "PS4", "PROMPT_COMMAND",
            "NODE_OPTIONS", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH", "TZ",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "KUBECONFIG",
            "SSH_AUTH_SOCK", "CONTAINER_HOST", "DOCKER_CONFIG", "GLIBC_TUNABLES",
            "LOCALDOMAIN", "HOSTALIASES", "PERL5OPT", "RUBYOPT", "ZDOTDIR");

    /** env override 키 허용 여부 — 문자 집합 [A-Z_][A-Z0-9_]* + 금지 이름·접두(대소문자 무시). Python config_sources.is_env_key_allowed 와 같은 규칙.
     *  넓은 접두(PYTHON·JAVA_·GO 등)는 정당한 앱 키도 막는다 — fail closed. */
    static boolean envKeyAllowed(String key) {
        if (key == null || !ENV_KEY.matcher(key).matches()) return false;
        String up = key.toUpperCase(java.util.Locale.ROOT);
        return !ENV_KEY_DENY_NAMES.contains(up) && java.util.Arrays.stream(ENV_KEY_DENY_PREFIXES).noneMatch(up::startsWith);
    }
    private static final java.util.Set<String> DB_ROLES = J8.setOf("db_url", "db_user", "db_password");
    private static final java.util.Set<String> SECRETS = java.util.concurrent.ConcurrentHashMap.newKeySet();

    static boolean isNonBoot(Map<String, Object> entry) {
        Object rt = entry.get("runtime");
        return "spring".equals(rt) || "plain".equals(rt);
    }

    static String injectionMode(Map<String, Object> entry) { return MiniJson.str(MiniJson.map(entry.get("injection")).get("mode")); }

    Instant startedAt() { return started; }
    Instant readyAt() { return readyAt; }
    Instant firstEffectAt() { return firstEffectAt; }
    /** nudge 를 건너뛴 이유("original fire within window") — 건너뛰지 않았으면 null. */
    String nudgeNote() { return nudgeNote; }

    /** 런처 전용 토큰(--bbtg.agent.period-ms·--bbtg.agent.fire)과 나머지 인자. */
    static final class AgentTokens {                                                           // 4d: record → final class (Java 8)
        private final Long periodMs;
        private final java.util.Set<String> fireSites;
        private final List<String> rest;

        AgentTokens(Long periodMs, java.util.Set<String> fireSites, List<String> rest) { this.periodMs = periodMs; this.fireSites = fireSites; this.rest = rest; }

        Long periodMs() { return periodMs; }
        java.util.Set<String> fireSites() { return fireSites; }
        List<String> rest() { return rest; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof AgentTokens)) return false;
            AgentTokens x = (AgentTokens) o;
            return Objects.equals(periodMs, x.periodMs) && Objects.equals(fireSites, x.fireSites) && Objects.equals(rest, x.rest);
        }
        @Override public int hashCode() { return Objects.hash(periodMs, fireSites, rest); }
        @Override public String toString() { return "AgentTokens[periodMs=" + periodMs + ", fireSites=" + fireSites + ", rest=" + rest + "]"; }
    }

    /** extraArgs 에서 런처 전용 토큰을 걷어낸다 (plan Task 7 주기 축소 채널). agent 가 없는 진입점·허용 문자 밖·없는 siteId·양의 정수가 아닌 주기는 IllegalArgumentException. */
    static AgentTokens agentTokens(List<String> extraArgs, Map<String, Object> agent) {
        Long period = null;
        java.util.Set<String> fire = new java.util.LinkedHashSet<>();
        List<String> rest = new ArrayList<>();
        java.util.Set<String> ids = new java.util.HashSet<>();
        if (agent != null) for (Object o : MiniJson.list(agent.get("sites"))) ids.add(MiniJson.str(MiniJson.map(o).get("id")));
        for (String x : extraArgs) {
            boolean isPeriod = x != null && x.startsWith(PERIOD_TOKEN), isFire = x != null && x.startsWith(FIRE_TOKEN);
            if (!isPeriod && !isFire) { rest.add(x); continue; }
            if (agent == null)
                throw new IllegalArgumentException("런처 전용 토큰 " + x + " 은 injection.mode=agent 인 진입점에서만 쓴다 (batch-map agent 없음)");
            String v = x.substring((isPeriod ? PERIOD_TOKEN : FIRE_TOKEN).length());
            if (isPeriod) {
                if (!v.matches("[1-9][0-9]{0,9}")) throw new IllegalArgumentException("--bbtg.agent.period-ms 는 양의 정수(ms): " + x);
                period = Long.parseLong(v);
            } else {
                if (!AGENT_ID.matcher(v).matches()) throw new IllegalArgumentException("--bbtg.agent.fire siteId 허용 문자 밖 [A-Za-z0-9._$#:,@-]{1,200}: " + x);
                if (!ids.contains(v)) throw new IllegalArgumentException("--bbtg.agent.fire siteId 가 batch-map agent.sites 에 없음: " + v + " (있는 것: " + ids + ")");
                fire.add(v);
            }
        }
        return new AgentTokens(period, fire, rest);
    }

    /** fireSites 로 바꿀 때의 같은 라이브러리 fire 액션 (Python agent_plan._FIRE_OF): suppress → fire, <lib>_suppress → <lib>_fire. */
    static String fireActionOf(String action) {
        if ("suppress".equals(action)) return "fire";
        return action != null && action.endsWith("_suppress") && CRON_ACTIONS.contains(action) ? action.replace("_suppress", "_fire") : action;
    }

    /** batch-map agent → agent 설정 properties (4b spec §4.3·4c spec §5.3). Python agent_plan.serialize 와 같은 바이트, 줄 끝 '\n':
     *  v1(R-1, v2 키가 없을 때 4b 와 바이트 단위로 같다): version → site.<n>.{id,class,method,line,action,period_ms} → quartz.<n>.{sched,fire,pause}.
     *  v2(cron 액션·site.N.expr·clock 이 하나라도 있으면): version=2 → site.<n>.{id,class,method,line,action,expr(cron 액션만),period_ms} → quartz → clock.{scope,target,zone,lead_ms}.
     *  fireSites 의 사이트는 같은 라이브러리의 fire 액션으로 바꿔 쓰고, periodMs 는 (바꾼 뒤) FIRE_ACTIONS 사이트에만 값을 둔다. 검사 실패는 IllegalArgumentException. */
    static String serializeAgent(Map<String, Object> agent, Long periodMs, java.util.Set<String> fireSites) {
        if (periodMs != null && periodMs <= 0) throw new IllegalArgumentException("period_ms must be a positive integer (got " + periodMs + ")");
        List<Object> sites = MiniJson.list(agent == null ? null : agent.get("sites"));
        Map<String, Object> clock = MiniJson.map(agent == null ? null : agent.get("clock"));      // 빈 객체 = 없음 (Python `if clock:`)
        java.util.Set<String> known = new java.util.HashSet<>();
        boolean v2 = !clock.isEmpty();
        for (Object o : sites) {
            Map<String, Object> s = MiniJson.map(o);
            known.add(MiniJson.str(s.get("id")));
            if (CRON_ACTIONS.contains(MiniJson.str(s.get("action"))) || s.containsKey("expr")) v2 = true;
        }
        for (String sid : fireSites) if (!known.contains(sid)) throw new IllegalArgumentException("fire_sites not in agent sites: " + sid);
        StringBuilder out = new StringBuilder(agentLine("version", v2 ? "2" : "1"));
        int n = 0;
        for (Object o : sites) {
            n++;
            Map<String, Object> site = MiniJson.map(o);
            String id = MiniJson.str(site.get("id"));
            String action = fireSites.contains(id) ? fireActionOf(MiniJson.str(site.get("action"))) : MiniJson.str(site.get("action"));
            if (!AGENT_ACTIONS.contains(action)) throw new IllegalArgumentException("site." + n + ".action must be one of " + String.join("|", AGENT_ACTIONS) + " (got " + action + ")");
            Object line = site.get("line");
            if (!(line instanceof Long) || (Long) line <= 0) throw new IllegalArgumentException("site." + n + ".line must be a positive integer (got " + line + ")");
            boolean cron = CRON_ACTIONS.contains(action);
            if (!cron && site.containsKey("expr")) throw new IllegalArgumentException("site." + n + ".expr is only for cron actions (action " + action + ")");
            List<String[]> fields = new ArrayList<>(J8.<String[]>listOf(new String[]{"id", id}, new String[]{"class", MiniJson.str(site.get("class"))},
                    new String[]{"method", MiniJson.str(site.get("method"))}, new String[]{"line", String.valueOf(line)}, new String[]{"action", action}));
            if (cron) fields.add(new String[]{"expr", site.get("expr") instanceof String ? (String) site.get("expr") : null});
            fields.add(new String[]{"period_ms", periodMs != null && FIRE_ACTIONS.contains(action) ? String.valueOf(periodMs) : ""});
            for (String[] f : fields) {
                if (!"period_ms".equals(f[0]) && (f[1] == null || f[1].isEmpty())) throw new IllegalArgumentException("site." + n + "." + f[0] + " is required");
                out.append(agentLine("site." + n + "." + f[0], f[1]));
            }
        }
        n = 0;
        for (Object o : MiniJson.list(agent == null ? null : agent.get("quartz"))) {
            n++;
            Map<String, Object> group = MiniJson.map(o);
            String sched = MiniJson.str(group.get("sched"));
            if (sched == null || sched.isEmpty()) throw new IllegalArgumentException("quartz." + n + ".sched is required");
            out.append(agentLine("quartz." + n + ".sched", sched));
            out.append(agentLine("quartz." + n + ".fire", jobKeys("quartz." + n + ".fire", group.get("fire"))));
            out.append(agentLine("quartz." + n + ".pause", jobKeys("quartz." + n + ".pause", group.get("pause"))));
        }
        if (!clock.isEmpty()) out.append(clockLines(clock));
        return out.toString();
    }

    /** clock.{scope,target,zone,lead_ms} 4줄 (Python agent_plan._clock_lines) — 넷 다 있어야 하고, scope 는 금지 접두 밖의 비지 않은 패키지 접두 목록(쉼표로 잇는다). */
    private static String clockLines(Map<String, Object> clock) {
        List<String> missing = new ArrayList<>();
        for (String f : J8.listOf("scope", "target", "zone", "lead_ms")) if (clock.get(f) == null) missing.add(f);
        if (!missing.isEmpty()) throw new IllegalArgumentException("clock block needs all of scope, target, zone, lead_ms (missing " + String.join(", ", missing) + ")");
        List<String> bad = new ArrayList<>(), scope = new ArrayList<>();
        if (!(clock.get("scope") instanceof List) || MiniJson.list(clock.get("scope")).isEmpty()) bad.add(String.valueOf(clock.get("scope")));
        else for (Object o : MiniJson.list(clock.get("scope"))) {
            String s = o instanceof String ? (String) o : null;
            if (s == null || s.isEmpty() || s.contains(",") || !AGENT_VALUE.matcher(s).matches() || scopeForbidden(s)) bad.add(String.valueOf(o));
            else scope.add(s);
        }
        if (!bad.isEmpty())
            throw new IllegalArgumentException("clock.scope entries must be non-empty package prefixes outside " + String.join(" ", SCOPE_FORBIDDEN) + ": " + String.join(", ", bad));
        Object lead = clock.get("lead_ms");
        if (!(lead instanceof Long) || (Long) lead <= 0) throw new IllegalArgumentException("clock.lead_ms must be a positive integer (got " + lead + ")");
        return agentLine("clock.scope", String.join(",", scope)) + agentLine("clock.target", MiniJson.str(clock.get("target")))
                + agentLine("clock.zone", MiniJson.str(clock.get("zone"))) + agentLine("clock.lead_ms", String.valueOf(lead));
    }

    /** 금지 접두로 시작하거나 금지 접두를 덮는 더 넓은 접두(`com`·`it`·`java`)면 true (Python agent_plan._scope_forbidden·AgentConfig.scopeForbidden). */
    static boolean scopeForbidden(String prefix) {
        for (String f : SCOPE_FORBIDDEN) if (prefix.startsWith(f) || f.startsWith(prefix)) return true;
        return false;
    }

    /** 키별 값 규칙 (spec §5.3): site.N.id = ID, site.N.expr = EXPR + 앞뒤 공백 없음, clock.target·clock.zone 전용, 나머지 VALUE (4b 문구 그대로). */
    private static String agentLine(String key, String value) {
        if (!AGENT_KEY.matcher(key).matches()) throw new IllegalArgumentException("agent config key outside [A-Za-z0-9._]+: " + key);
        boolean site = key.startsWith("site.");
        Pattern p = site && key.endsWith(".id") ? AGENT_ID : site && key.endsWith(".expr") ? AGENT_EXPR
                : "clock.target".equals(key) ? CLOCK_TARGET : "clock.zone".equals(key) ? CLOCK_ZONE : AGENT_VALUE;
        if (p == AGENT_VALUE && !AGENT_VALUE.matcher(value).matches()) throw new IllegalArgumentException("agent config value outside [A-Za-z0-9._$#:,-]*: " + key + "=" + value);
        if (!p.matcher(value).matches() || (p == AGENT_EXPR && !value.equals(J8.strip(value))))
            throw new IllegalArgumentException("agent config value outside " + p.pattern() + (p == AGENT_EXPR ? " without leading/trailing whitespace" : "") + ": " + key + "=" + value);
        return key + "=" + value + "\n";
    }

    private static String jobKeys(String key, Object keys) {
        List<String> out = new ArrayList<>();
        for (Object o : MiniJson.list(keys)) {
            if (!(o instanceof String)) throw new IllegalArgumentException(key + " entries must be strings: " + o);
            String jk = (String) o;
            int dot = jk.indexOf('.');
            if (dot <= 0 || dot == jk.length() - 1 || jk.contains(",")) throw new IllegalArgumentException(key + " entries must be group.name (got " + jk + ")");
            out.add(jk);
        }
        return String.join(",", out);
    }

    /** 대상 발화 신호의 부분 문자열 (Python readiness.agent_signal 과 같은 규칙) — 대상 fire 사이트 우선, 없으면 Quartz fire. 발화 대상이 없으면 null.
     *  4c: 대상 액션(fire·cron4j_fire·cronutils_fire)을 그대로 쓴다 — agent 는 실제 액션 이름으로 applied 줄을 낸다 (Review Focus 1). */
    static String agentSignal(Map<String, Object> agent) {
        for (Object o : MiniJson.list(agent == null ? null : agent.get("sites"))) {
            Map<String, Object> s = MiniJson.map(o);
            String action = MiniJson.str(s.get("action"));
            if ("target".equals(s.get("role")) && FIRE_ACTIONS.contains(action)) return "BBTG_AGENT applied site=" + MiniJson.str(s.get("id")) + " action=" + action;
        }
        for (Object o : MiniJson.list(agent == null ? null : agent.get("quartz"))) {
            Map<String, Object> g = MiniJson.map(o);
            List<Object> fire = MiniJson.list(g.get("fire"));
            if (!fire.isEmpty()) {
                List<String> keys = new ArrayList<>();
                for (Object k : fire) keys.add(MiniJson.str(k));
                return "BBTG_AGENT quartz sched=" + MiniJson.str(g.get("sched")) + " action=fire keys=" + String.join(",", keys) + " result=ok";
            }
        }
        return null;
    }

    private static Path requiredDir(String prop) {
        String v = System.getProperty(prop, "");
        if (v.isEmpty()) throw new IllegalStateException(prop + " 미설정 — run-scheduled-job 으로 실행하세요");
        return Paths.get(v).toAbsolutePath();
    }

    /** <agent-cfg-dir>/<tid>.properties 에 쓴다 (jar 디렉터리와 분리 — --build-agent 의 원자 교체가 실행 중 설정을 건드리지 않게, spec §4.3). */
    static Path writeAgentConfig(String tid, Map<String, Object> agent, AgentTokens tokens) throws IOException {
        String text = serializeAgent(agent, tokens.periodMs(), tokens.fireSites());
        requiredDir("test.scheduled.agent-dir");
        Path dir = requiredDir("test.scheduled.agent-cfg-dir");
        Files.createDirectories(dir);
        Path cfg = dir.resolve(tid + ".properties");
        J8.writeString(cfg, text, java.nio.charset.StandardCharsets.US_ASCII);
        return cfg;
    }

    /** InvokeLauncher(2차 주입 경로, F6c 대상)용 — injection.mode=agent 진입점의 agent 설정을 이 tid 로 쓰고 {cfg, mounts, javaOpt} 를 돌려준다.
     *  런처 전용 토큰은 주입 경로에 없다(빈 토큰). 마운트 준비가 실패하면 쓴 설정을 지우고 전파한다. InvokeLauncher 가 이름으로 부른다(지우지 말 것). */
    static Object[] invokeAgent(String tid, Map<String, Object> entry) throws IOException {
        Map<String, Object> agent = MiniJson.map(entry.get("agent"));
        Path cfg = writeAgentConfig(tid, agent, agentTokens(J8.<String>listOf(), agent));
        try {
            return new Object[]{cfg, agentMounts(cfg), AGENT_OPT};
        } catch (RuntimeException e) {
            deleteQuietly(cfg, tid);
            throw e;
        }
    }

    /** jar 디렉터리와 이 테스트의 설정 파일 하나만 읽기 전용으로 붙인다 (spec §6.2). */
    static List<String> agentMounts(Path cfg) {
        return J8.listOf("-v", requiredDir("test.scheduled.agent-dir") + ":/bbtg-agent:ro", "-v", cfg + ":/bbtg-agent-cfg.properties:ro");
    }

    /** 비밀 마스킹 — env BBTG_SCHED_SECRET_VALUES·runtime.json container_db.password(4자 이상, secret_literals 규칙) 리터럴 → *** 후 BatchLauncher.redact. */
    static String redact(String text) {
        if (text == null) return null;
        String masked = text;
        List<String> secrets = new ArrayList<>(SECRETS);
        secrets.sort((a, b) -> b.length() - a.length());
        for (String s : secrets) masked = masked.replace(s, "***");
        return BatchLauncher.redact(masked);
    }

    private static void addSecret(String value) {
        if (value != null && value.length() >= 4) SECRETS.add(value);                            // 4자 미만은 로그 훼손 — 키 패턴·role 마스킹만 (4a secret_literals)
    }

    static Map<String, Object> runtimeJson() throws IOException {
        Path p = Paths.get(System.getProperty("test.scheduled.runtime-json", ".bbtg/artifacts/test-env/runtime.json"));
        if (!Files.isRegularFile(p)) throw new IllegalStateException("runtime.json 없음: " + p + " — prepare-test-env 를 다시 실행하세요");
        return MiniJson.parse(J8.readString(p));
    }

    private static long readinessLong(Map<String, Object> readiness, String key, long def) {
        Object v = readiness.get(key);
        return v == null ? def : (long) Double.parseDouble(MiniJson.str(v));
    }

    /** 비 Boot 상주형 기동 (spec §7.2 1~6). 실패하면 이 테스트가 만든 컨테이너·agent 설정·overlay 를 모두 정리하고 전파한다. */
    private static ScheduledLauncher startNonBoot(String tid, String entryStem, Map<String, Object> entry, SchemaDb db, String containerJdbcUrl, Effect target, List<String> extraArgs)
            throws Exception {
        String secretsJson = System.getenv("BBTG_SCHED_SECRET_VALUES");
        if ("required".equals(System.getProperty("test.scheduled.forms")) && secretsJson == null)   // fail closed: env 미상속이면 비밀 마스킹이 조용히 빠진다 (4a E-20)
            throw new IllegalStateException("BBTG_SCHED_SECRET_VALUES 없음 — run-scheduled-job 이 env 로 넘긴 비 Boot 설정을 테스트 JVM 이 상속하지 못했다"
                    + " (test.scheduled.forms=required). surefire excludedEnvironmentVariables·environmentVariables 설정이나 --test-cmd 가 env 를 지우지 않는지 확인하세요");
        if (secretsJson != null) for (String s : BatchLauncher.parseJsonArray(secretsJson)) addSecret(s);
        Map<String, Object> runtime = runtimeJson();
        Map<String, Object> cdb = MiniJson.map(runtime.get("container_db"));
        addSecret(MiniJson.str(cdb.get("password")));
        Map<String, Object> trig = MiniJson.map(entry.get("trigger"));
        Object svc = trig.get("service");
        String service = svc == null ? System.getProperty("test.scheduled.service", "scheduled") : MiniJson.str(svc);
        List<Object> services = runtime.containsKey("services") ? MiniJson.list(runtime.get("services")) : J8.<Object>listOf("batch");
        if (!services.contains(service))
            throw new IllegalStateException("compose 에 " + service + " 서비스 없음 (runtime.json services=" + services + ") — prepare-test-env 를 다시 실행하세요");
        Map<String, Object> readiness = MiniJson.map(entry.get("readiness"));
        String kind = MiniJson.str(readiness.get("kind"));
        if (kind == null) throw new IllegalStateException("non-Boot entry has no readiness (readiness_unknown:) — inspect-batch --readiness-marker 로 신호를 지정하세요");
        String main = MiniJson.str(MiniJson.map(MiniJson.map(entry.get("launch")).get("runtime_main")).get("main"));
        if (main == null) throw new IllegalStateException("non-Boot entry has no launch.runtime_main.main");
        Map<String, Object> agent = "agent".equals(injectionMode(entry)) ? MiniJson.map(entry.get("agent")) : null;
        AgentTokens tokens = agentTokens(extraArgs, agent);
        Map<String, Map<String, Object>> byKey = new java.util.LinkedHashMap<>();
        for (Object o : MiniJson.list(entry.get("overrides"))) {
            Map<String, Object> ov = MiniJson.map(o);
            byKey.put(MiniJson.str(ov.get("key")), ov);
        }
        for (String x : tokens.rest()) {                                                          // 호출자 인자는 batch-map overrides[] 의 키만 (spec §8.1)
            String k = optionKey(x);
            if (k == null) throw new IllegalArgumentException("비 Boot startResident extraArgs 는 --<key>=<value> 만: " + x);
            String key = k.substring(2, k.length() - 1);
            Map<String, Object> ov = byKey.get(key);
            if (ov == null) throw new IllegalArgumentException("unknown override key " + key + " (batch-map overrides[] 에 없음: " + byKey.keySet() + ")");
            if (DB_ROLES.contains(MiniJson.str(ov.get("role"))))
                throw new IllegalArgumentException("startResident extraArgs 에 DB 키 " + key + " 를 주지 않는다 (런처가 테스트 스키마 URL·runtime.json container_db 로 넣는다)");
        }
        long timeoutS = readinessLong(readiness, "timeout_s", 120), fireLead = readinessLong(readiness, "fire_lead_s", 30);
        Instant now = now();
        long window = residentWindow(entry);
        guardCoexisting(entry, now, timeoutS + window + 30);                                    // 실패 시 docker 호출 0회
        List<String> unsub = new ArrayList<>();                                                   // 재정의 placeholder 가 있으면 fireAt (4b spec §7.2 2, 4c spec §6.3 분 경계)
        for (Object o : MiniJson.list(trig.get("overrides"))) unsub.add(MiniJson.str(o));
        unsub.addAll(tokens.rest());
        Instant fireAt = fireAtFor(entry, unsub, now, fireLead);
        Map<String, Object> clock = MiniJson.map(agent == null ? null : agent.get("clock"));      // 4c 시계 이동: fireAt 은 준비 뒤 agent shift 신호로 정한다 (spec §7.3)
        List<String> args = buildArgs(entry, tokens.rest(), fireAt == null ? now : fireAt, Duration.ZERO, false);
        // ── 값 결정: 인자(--k=v) + 역할(DB·base URL) ──
        Map<String, String> values = new java.util.LinkedHashMap<>();
        for (String a : args) {
            String k = optionKey(a);
            if (k == null) throw new IllegalArgumentException("batch-map trigger.overrides 형식 오류(--<key>=<value> 아님): " + a);
            String key = k.substring(2, k.length() - 1);
            if (!byKey.containsKey(key)) throw new IllegalArgumentException("unknown override key " + key + " (batch-map trigger.overrides 가 overrides[] 에 없는 키를 씀)");
            values.put(key, a.substring(k.length()));
        }
        boolean lock = "lock".equals(MiniJson.str(MiniJson.map(entry.get("external_isolation")).get("mode")));
        boolean hasDbUrl = false;
        java.util.Set<String> secretKeys = new java.util.HashSet<>();
        for (Map<String, Object> ov : byKey.values()) {
            String key = MiniJson.str(ov.get("key")), role = MiniJson.str(ov.get("role"));
            if ("db_url".equals(role)) { values.put(key, containerJdbcUrl); hasDbUrl = true; }
            else if ("db_user".equals(role)) values.put(key, requiredDb(cdb, "user"));
            else if ("db_password".equals(role)) { values.put(key, requiredDb(cdb, "password")); secretKeys.add(key); }
            else if ("base_url".equals(role) && !lock) values.put(key, "http://wiremock:8080/t/" + tid);   // lock(하드코딩 호스트 별칭)은 접두 없는 경로 (REQ-541b)
        }
        if (!hasDbUrl) throw new IllegalStateException("non-Boot entry has no db_url override (batch-map overrides[] 에 role=db_url 항목 없음) — 테스트 스키마로 격리할 수 없다");
        // ── via 별 전달 (spec §8.1 표) ──
        Map<String, String> jvm = new java.util.LinkedHashMap<>(), envValues = new java.util.LinkedHashMap<>();
        Map<String, Map<String, String>> overlay = new java.util.LinkedHashMap<>();
        for (Map<String, Object> ov : byKey.values()) {
            String key = MiniJson.str(ov.get("key")), via = MiniJson.str(ov.get("via"));
            if (!values.containsKey(key)) continue;
            String value = values.get(key);
            if ("jvm_sysprop".equals(via)) jvm.put(key, value);
            else if ("env".equals(via)) {
                if (!ENV_KEY.matcher(key).matches()) throw new IllegalArgumentException("env override 키 허용 문자 밖 [A-Z_][A-Z0-9_]*: " + key);
                if (!envKeyAllowed(key))
                    throw new IllegalArgumentException("env override key not allowed: " + key);   // fail closed — 호스트 docker 환경 오염 방지
                envValues.put(key, value);
            } else if ("overlay_file".equals(via)) {
                String file = MiniJson.str(MiniJson.map(ov.get("source")).get("file"));
                if (file == null) throw new IllegalArgumentException("overlay_file override " + key + " 에 source.file 없음");
                overlay.computeIfAbsent(file, f -> new java.util.LinkedHashMap<>()).put(key, value);
            } else throw new IllegalArgumentException("override " + key + " via " + via + " 는 비 Boot 실행기가 적용할 수 없다 (jvm_sysprop·env·overlay_file)");
        }
        Map<String, Object> qov = MiniJson.map(MiniJson.map(entry.get("quartz")).get("overlay"));   // Quartz JDBC 폴링 가속(idleWaitTime) — overrides[] 값이 이긴다
        String qovFile = MiniJson.str(qov.get("file"));
        if (qovFile != null)
            for (Map.Entry<String, Object> e : MiniJson.map(qov.get("props")).entrySet())
                overlay.computeIfAbsent(qovFile, f -> new java.util.LinkedHashMap<>()).putIfAbsent(e.getKey(), MiniJson.str(e.getValue()));
        String jto = (jacocoOpts(tid) + (agent != null ? " " + AGENT_OPT : "") + BatchLauncher.jvmPropsOf(jvm, tid, secretKeys)).trim();   // jacoco → agent → -D (REQ-533b)
        long base = countEffect(db, target, tid);                                                // 기동 직전 기준값 (spec §7.2 1)
        // ── 파일(overlay·agent 설정) → 기동 ──
        Path ovDir = null, cfg = null;
        ScheduledLauncher l;
        try {
            if (!overlay.isEmpty()) ovDir = writeOverlays(tid, overlay);
            if (agent != null) cfg = writeAgentConfig(tid, agent, tokens);
            List<String> cmd = baseRunArgv();
            cmd.addAll(J8.listOf("-d", "--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC", "-e", "JAVA_TOOL_OPTIONS"));
            for (String k : envValues.keySet()) cmd.addAll(J8.listOf("-e", k));                    // 값은 자식 env 로만 (4a E-20)
            if (cfg != null) cmd.addAll(agentMounts(cfg));
            if (ovDir != null) cmd.addAll(J8.listOf("-v", ovDir + ":/bbtg-overlay:ro"));
            cmd.add(service);
            cmd.add(main);
            Map<String, String> env = new java.util.HashMap<>(envValues);
            env.put("JAVA_TOOL_OPTIONS", jto);
            List<String> record = new ArrayList<>();
            for (String a : args) record.add(redact(a));
            l = launchCmd(tid, cmd, env, record, fireAt, Duration.ZERO);
        } catch (Throwable t) {
            deleteQuietly(cfg, tid);
            removeTree(ovDir, tid);
            throw t;
        }
        l.agentCfg = cfg;
        l.overlayTidDir = ovDir;
        l.entryStem = entryStem;
        l.effectDb = db;
        l.observeWindow = window;
        l.baseline = base;
        l.periodOverride = periodOverrideArgs(entry, extraArgs);
        if (!clock.isEmpty()) l.clockScope = String.join(",", MiniJson.list(clock.get("scope")).stream().map(MiniJson::str).collect(Collectors.toList()));
        try {
            l.awaitReady(kind, readiness.get("value"), timeoutS, agent == null ? null : agentSignal(agent));
            l.failOnAgentError();                                                                // 준비 뒤: 무력화(suppress·pause) 실패도 fail closed (final review #1)
            if (l.clockScope != null) l.fireAt = l.awaitClockShift(timeoutS);                     // 4c: fireAt = fire_real_ms (premain + clock.lead_ms, spec §7.3)
            if (l.fireAt != null && l.readyAt.plusSeconds(READY_MARGIN_S).isAfter(l.fireAt)) {     // 놓친 1회 발화는 복구가 없다 (spec §7.2 5) — 시계 이동 fireAt 에도 (R-4)
                l.stop();
                throw new AssertionError("SUT ready too close to fire time (ready " + l.readyAt + ", fire " + l.fireAt + "); raise --fire-lead");
            }
            if (agent != null) l.awaitSuppressApplied(entry, agent, tokens.fireSites());          // 4c S-I6: 동거 무력화 적용 확인
            l.entryMap = entry;
            l.nudgeGuardS = timeoutS + window;                                                   // 원래 발화 경쟁 가드 창 = readiness.timeout_s + observe.window_s
            if ("quartz.jdbc".equals(MiniJson.str(trig.get("kind")))) l.nudgeQuartz();
        } catch (Throwable t) {
            try {
                l.close();
            } catch (Exception | AssertionError closeFailure) {                                   // close 의 agent 오류 AssertionError 도 원래 실패를 가리지 않게
                t.addSuppressed(closeFailure);
            }
            throw t;
        }
        return l;
    }

    private static String requiredDb(Map<String, Object> cdb, String field) {
        String v = MiniJson.str(cdb.get(field));
        if (v == null) throw new IllegalStateException("runtime.json container_db." + field + " 없음 — prepare-test-env 를 다시 실행하세요");
        return v;
    }

    static long residentWindow(Map<String, Object> entry) {
        Object w = MiniJson.map(entry.get("observe")).get("window_s");
        return w == null ? 60 : (long) Double.parseDouble(MiniJson.str(w));
    }

    long baseline() { return baseline; }

    /** extraArgs 중 schedule 역할 주기 키 재정의 — 키는 batch-map trigger.period_override(F7·F8)·loop.period.source.key(F6a)에서 온다. */
    static List<String> periodOverrideArgs(Map<String, Object> entry, List<String> extraArgs) {
        java.util.Set<String> keys = new java.util.HashSet<>();
        Object po = MiniJson.map(entry.get("trigger")).get("period_override");
        if (po != null && optionKey(MiniJson.str(po)) != null) keys.add(optionKey(MiniJson.str(po)));
        Object lk = MiniJson.map(MiniJson.map(MiniJson.map(entry.get("loop")).get("period")).get("source")).get("key");
        if (lk != null) keys.add("--" + MiniJson.str(lk) + "=");
        List<String> out = new ArrayList<>();
        for (String x : extraArgs) if (x != null && optionKey(x) != null && keys.contains(optionKey(x))) out.add(x);
        return out;
    }

    long effectCount(Effect target) throws Exception { return countEffect(effectDb, target, tid); }

    static long countEffect(SchemaDb db, Effect t, String tid) throws Exception {
        return "wiremock".equals(t.kind()) ? wiremockCount(t.method() == null ? "ANY" : t.method(), t.urlPathPattern(tid)) : db.count(t.countSql());
    }

    /** WireMock 조회 연결·읽기 타임아웃 (4d: J8Http 는 타임아웃이 필수 — HttpClient 기본값(무제한) 대신 WireMockStubs 와 같은 30초). */
    private static final Duration WIREMOCK_TIMEOUT = Duration.ofSeconds(30);

    /** WireMock /__admin/requests/count (urlPathPattern) — 생성 테스트의 WireMockStubs 에 기대지 않는 자체 구현. */
    static long wiremockCount(String method, String urlPathPattern) throws IOException, InterruptedException {
        String body = "{\"method\":\"" + jsonEscape(method) + "\",\"urlPathPattern\":\"" + jsonEscape(urlPathPattern) + "\"}";
        J8Http.Response r = J8Http.post(System.getProperty("test.wiremock.url", "http://localhost:9091") + "/__admin/requests/count", "application/json", body,
                WIREMOCK_TIMEOUT);                                                                // 4d: java.net.http → J8Http (HttpURLConnection, Java 8)
        Matcher m = Pattern.compile("\"count\"\\s*:\\s*(\\d+)").matcher(r.body);
        if (r.status != 200 || !m.find()) throw new AssertionError("WireMock 요청 수 조회 실패 status=" + r.status);
        return Long.parseLong(m.group(1));
    }

    private static String jsonEscape(String v) { return v.replace("\\", "\\\\").replace("\"", "\\\""); }

    /** 첫 효과 관측 시각을 한 번만 기록하고(주입 실효 확인용, spec §8.5), 시계 이동 진입점이면 창 [fireAt − 1s, fireAt + 30s] 밖을 실패시킨다(4c spec §7.3).
     *  폴링 경로와 종료 뒤 재집계 경로(효과를 쓰고 끝난 SUT)가 같이 쓴다 — 종료 뒤 경로의 시각은 최대 폴링 간격(500ms)만큼 늦을 수 있고 하한 허용 1s 안이다. */
    private void recordFirstEffect() throws IOException, InterruptedException {
        if (firstEffectAt != null) return;
        firstEffectAt = Instant.now();
        if (clockScope != null && fireAt != null && (firstEffectAt.isBefore(fireAt.minusSeconds(1)) || firstEffectAt.isAfter(fireAt.plusSeconds(30)))) {
            stop();
            throw new AssertionError("clock shift fired outside window (fireAt=" + fireAt + ", observed=" + firstEffectAt + ")");
        }
    }

    /** 500ms 마다 컨테이너 상태 → 효과 수. 기준값 + n 이상이면 반환, 컨테이너가 먼저 끝나면 즉시 실패, 시한(allowance + window) 초과도 실패 (spec §8.2). */
    long awaitEffect(Effect target, long minEffects, Duration window) throws Exception {
        if (window.getSeconds() > observeWindow)                                                  // 동거 cron 가드 창(allowance + observe.window_s + 30)이 관측을 덮도록
            throw new IllegalArgumentException("awaitEffect window " + window.getSeconds() + "s > batch-map observe.window_s " + observeWindow + "s — 가드 창 밖 관측은 허용하지 않는다");
        Instant deadline = Instant.now().plus(allowance).plus(window);
        long seen = baseline;
        while (Instant.now().isBefore(deadline)) {
            String state = containerState();
            if (!state.startsWith("running")) {
                long last = countEffect(effectDb, target, tid);                                   // 4c Task 17: 효과를 쓰고 끝난 SUT(실패 중단 시나리오) — 마지막 폴링 뒤 쓴 효과도 본다
                if (last > baseline) recordFirstEffect();
                if (last >= baseline + minEffects) return last;
                String code = state.contains(" ") ? state.substring(state.lastIndexOf(' ') + 1) : "?";
                String tail = logTail(50);
                stop();
                throw new AssertionError("SUT exited before effect (exit " + code + "): " + redact(tail));   // 클래스 redact — 비밀 리터럴 먼저 (4d Task 23 보안 리뷰)
            }
            seen = countEffect(effectDb, target, tid);
            if (seen > baseline) recordFirstEffect();
            if (seen >= baseline + minEffects) return seen;
            checkBootAgentApplied();
            Thread.sleep(500);
        }
        long observed = seen - baseline;
        boolean noAppRead;
        try {
            noAppRead = clockScope != null && observed == 0 && !logsContain(CLOCK_FIRST_READ_SIGNAL);   // 정지(rm) 전에 로그를 본다 (spec §7.6)
        } finally {
            stop();                                                                              // 로그 조회가 실패해도 정지한다
        }
        if (noAppRead) throw new AssertionError("clock shift not effective: no app-scope time read (scope=" + clockScope + ")");
        if (observed >= 1 && observed < minEffects && minEffects >= 2 && !periodOverride.isEmpty())        // 원장 2026-10-23: 주기 재정의를 줬는데 일부만 — 재정의가 무시된 것 (느린 앱 오분류를 막으려 이 조건에서만)
            throw new AssertionError("override not effective: only " + observed + " of " + minEffects + " effects within " + window.getSeconds() + "s (allowance "
                    + allowance.getSeconds() + "s) — period override not applied? (" + String.join(" ", periodOverride) + ")");
        throw new AssertionError("resident effect not observed within " + window.getSeconds() + "s (allowance " + allowance.getSeconds() + "s): observed=" + observed);
    }

    /** agent 오류 신호 줄인가 — 설정·변환·사이트 처리 실패({@code BBTG_AGENT error=}) 또는 Quartz fire/pause 실패({@code BBTG_AGENT quartz … result=error:}) (spec §11.3). */
    static boolean isAgentErrorLine(String line) {
        return line.contains("BBTG_AGENT error=") || (line.contains("BBTG_AGENT quartz ") && line.contains(" result=error:"));
    }

    /** agent 를 붙인 실행이고 로그에 agent 오류 신호가 있으면 정지 후 AssertionError("agent neutralization failed: <그 줄>").
     *  대상 발화 신호가 없는 suppress/pause 전용 역할도 같다 — 무력화가 실패하면 동거 작업이 원래 일정으로 돈다 (final review #1, spec §4.2 fail closed). */
    void failOnAgentError() throws IOException, InterruptedException {
        if (agentCfg == null || stopped) return;
        String line = logsFirstLine(ScheduledLauncher::isAgentErrorLine);
        if (line == null) return;
        stop();
        throw new AssertionError("agent neutralization failed: " + redact(line));
    }

    /** Boot F7: 2차 Started 로그 검출 시점에 agent 오류 신호 검사(1회), 그 뒤 BOOT_AGENT_DEADLINE_S 안에 대상 applied 신호가 없으면 정지 후 실패 (spec §4.3). */
    private void checkBootAgentApplied() throws IOException, InterruptedException {
        if (!bootAgent || (agentApplied && bootAgentErrorsChecked)) return;
        if (bootStartedSeenAt == null && logsAnyLine(l -> STARTED.matcher(l).find())) bootStartedSeenAt = Instant.now();
        if (bootStartedSeenAt != null && !bootAgentErrorsChecked) {
            bootAgentErrorsChecked = true;
            failOnAgentError();
        }
        if (bootAgentSignal == null || agentApplied) return;
        if (logsContain(bootAgentSignal)) { agentApplied = true; return; }
        if (bootStartedSeenAt != null && Instant.now().isAfter(bootStartedSeenAt.plusSeconds(bootAgentDeadlineS()))) {
            String tail = logTail(50);
            stop();
            throw new AssertionError("agent target not registered within " + bootAgentDeadlineS() + "s (after Started; expected '" + bootAgentSignal + "'): " + redact(tail));
        }
    }

    /** 재정의 경로의 실효 확인 (spec §8.5): awaitEffect 가 기록한 첫 효과 시각이 [from, to] 안이어야 한다. */
    void assertFiredWithin(long fromEpochMs, long toEpochMs) {
        Instant from = Instant.ofEpochMilli(fromEpochMs), to = Instant.ofEpochMilli(toEpochMs);
        if (firstEffectAt == null || firstEffectAt.isBefore(from) || firstEffectAt.isAfter(to))
            throw new AssertionError("override not effective: first effect at " + (firstEffectAt == null ? "none (awaitEffect 미관측)" : firstEffectAt)
                    + " expected within [" + from + ", " + to + "]");
    }

    /** 준비 대기 (spec §7.2 4): 500ms 마다 ① 컨테이너가 running 이 아니면 "SUT startup failed" ② 신호 확인. timeoutS 초과면 스레드 덤프(QUIT) 후
     *  "SUT readiness timeout". 신호가 agent 마커가 아니고 agent 가 대상을 발화하면 같은 시한 안에 applied 신호도 기다린다. */
    void awaitReady(String kind, Object value, long timeoutS, String agentSig) throws Exception {
        // 의도된 상한: started(=startedAt)와 fireAt 은 `docker compose run -d` 호출 **전** 시각이다. compose run 자체(네트워크 생성·이미지 확인)
        // 시간도 readiness.timeout_s·fire_lead_s 예산에 들어가므로 느린 환경에서는 "SUT readiness timeout"·"ready too close" 로 드러나고
        // --readiness-timeout·--fire-lead 로 늘린다. fireAt 은 크론 치환(앱 인자) 전에 정해야 하므로 기동 뒤로 옮길 수 없다.
        Instant deadline = started.plusSeconds(timeoutS);
        while (true) {
            failIfExited();
            if (readySignal(kind, value)) {
                readyAt = Instant.now();
                System.err.println("note: SUT ready (readiness=" + kind + ", entry=" + entryStem + ") after " + Duration.between(started, readyAt).toMillis() + "ms — " + name);   // REQ-520a: 쓴 신호를 남긴다
                break;
            }
            if (!Instant.now().isBefore(deadline)) {
                String warn = killQuit();
                Thread.sleep(Long.getLong("test.scheduled.selftest.quit-wait-ms", 2_000));      // 스레드 덤프가 로그에 닿을 시간 (selftest 전용 단축, 기본 2초 불변)
                String tail = logTail(200);
                if (!tail.contains(THREAD_DUMP_HEADER)) {                                       // 덤프가 200줄을 넘으면 머리줄이 꼬리 밖으로 밀린다 — 덤프 구간을 따로 붙인다
                    String dump = threadDump(THREAD_DUMP_MAX_LINES);
                    if (!dump.isEmpty()) tail = dump + "\n… (log tail 200 lines)\n" + tail;
                }
                String diag = "";
                if ("db_write".equals(kind)) {
                    try {
                        diag = " — 실제 SCHED_NAME 목록 " + QuartzMeta.schedNames(effectDb, MiniJson.str(MiniJson.map(value).get("prefix")));
                    } catch (Exception e) {
                        diag = " — SCHED_NAME 목록 조회 실패: " + e.getMessage();
                    }
                }
                stop();
                throw new AssertionError("SUT readiness timeout after " + timeoutS + "s (" + kind + "): " + redact(tail) + diag + (warn == null ? "" : " [" + warn + "]"));
            }
            Thread.sleep(500);
        }
        if (agentSig == null || "agent_marker".equals(kind)) return;
        while (!logsContain(agentSig)) {                                               // 준비 = 신호 관측이므로 agent 등록은 따로 확인 (spec §4.3 대기 시한)
            failIfExited();
            if (!Instant.now().isBefore(deadline)) {
                String tail = logTail(50);
                stop();
                throw new AssertionError("agent target not registered within " + timeoutS + "s (expected '" + agentSig + "'): " + redact(tail));
            }
            Thread.sleep(500);
        }
    }

    /** 4c 시계 이동 (spec §7.3): readiness 시한(started + timeoutS) 안에 `BBTG_AGENT clock action=shift … fire_real_ms=<n>` 줄을 읽어 그 시각을 돌려준다.
     *  없으면(또는 fire_real_ms 를 못 읽으면) 정지 후 AssertionError("clock shift not effective: agent shift signal missing"). */
    Instant awaitClockShift(long timeoutS) throws Exception {
        Instant deadline = started.plusSeconds(timeoutS);
        while (true) {
            failIfExited();
            String line = logsFirstLine(l -> l.contains(CLOCK_SHIFT_SIGNAL) && FIRE_REAL_MS.matcher(l).find());
            if (line != null) {
                Matcher m = FIRE_REAL_MS.matcher(line);
                try {
                    if (m.find()) return Instant.ofEpochMilli(Long.parseLong(m.group(1)));
                } catch (NumberFormatException malformed) {                                     // long 범위 밖 — 시각을 정할 수 없으므로 신호 없음과 같이 fail closed
                    stop();
                    throw new AssertionError("clock shift not effective: agent shift signal missing");
                }
            }
            if (!Instant.now().isBefore(deadline)) {
                stop();
                throw new AssertionError("clock shift not effective: agent shift signal missing");
            }
            Thread.sleep(500);
        }
    }

    /** 4c S-I6: 동거 무력화 사이트(role cohabitant 의 cron4j_suppress·cronutils_suppress, cron_main 엔트리는 4b suppress 도)가 준비 뒤 시한까지
     *  `BBTG_AGENT applied site=<id> action=` 줄을 내야 한다(시한 = 준비 + max(READY_MARGIN_S, observe.window_s)). 아니면 정지 후 AssertionError("agent suppress not applied: <site id>") — 무력화되지 않은 동거가 원래 주기로
     *  돌아 대상 관측을 오염시키지 않게. --bbtg.agent.fire 로 fire 가 된 사이트는 대상이 아니다. 4b 엔트리의 suppress 는 4b 동작 그대로(검사 없음). */
    void awaitSuppressApplied(Map<String, Object> entry, Map<String, Object> agent, java.util.Set<String> fireSites) throws Exception {
        boolean cronMain = "cron_main".equals(entry.get("kind"));
        List<String> pending = new ArrayList<>();
        for (Object o : MiniJson.list(agent.get("sites"))) {
            Map<String, Object> s = MiniJson.map(o);
            String id = MiniJson.str(s.get("id")), action = MiniJson.str(s.get("action"));
            if (!"cohabitant".equals(s.get("role")) || fireSites.contains(id)) continue;
            if ("cron4j_suppress".equals(action) || "cronutils_suppress".equals(action) || (cronMain && "suppress".equals(action))) pending.add(id);
        }
        if (pending.isEmpty()) return;
        Object win = MiniJson.map(entry.get("observe")).get("window_s");          // final review #5: 준비 뒤 늦게 루프에 들어가는 동거(첫 ttn 호출이 늦음)를 거짓 실패시키지 않게
        long waitS = Math.max(READY_MARGIN_S, win instanceof Number ? ((Number) win).longValue() : 0L);
        Instant deadline = readyAt.plusSeconds(waitS);
        while (true) {
            java.util.Set<String> seen = java.util.concurrent.ConcurrentHashMap.newKeySet();
            List<String> snapshot = J8.copyOf(pending);                                         // 읽기 스레드가 볼 고정 목록
            logsFirstLine(line -> {                                                               // 한 번 훑으며 모든 대기 사이트의 applied 줄을 모은다 (false = 끝까지 읽기)
                for (String id : snapshot) if (line.contains("BBTG_AGENT applied site=" + id + " action=")) seen.add(id);
                return false;
            });
            pending.removeIf(seen::contains);
            if (pending.isEmpty()) return;
            failIfExited();
            if (!Instant.now().isBefore(deadline)) {
                stop();
                throw new AssertionError("agent suppress not applied: " + pending.get(0));   // 문구는 spec §13 정본 그대로 (동거 루프가 아직 첫 ttn 을 부르지 않았을 수도 있다)
            }
            Thread.sleep(500);
        }
    }

    private void failIfExited() throws IOException, InterruptedException {
        String state = containerState();
        if (state.startsWith("running")) return;
        String code = state.contains(" ") ? state.substring(state.lastIndexOf(' ') + 1) : "?";
        String tail = logTail(50);
        stop();
        throw new AssertionError("SUT startup failed (exit " + code + "): " + redact(tail));
    }

    private boolean readySignal(String kind, Object value) throws IOException, InterruptedException {
        switch (kind) {
            case "log_marker": case "log_literal": case "agent_marker":
                return logsContain(MiniJson.str(value));
            case "listen_port": {
                long port = (long) Double.parseDouble(MiniJson.str(value));
                Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "exec", name, "bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/" + port).redirectErrorStream(true).start();
                BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
                boolean done = p.waitFor(10, TimeUnit.SECONDS);
                if (!done) p.destroyForcibly();
                d.joinTail();
                return done && p.exitValue() == 0;
            }
            case "db_write": {
                Map<String, Object> v = MiniJson.map(value);
                String sql = "SELECT COUNT(*) FROM " + QuartzMeta.prefix(MiniJson.str(v.get("prefix"))) + "TRIGGERS WHERE SCHED_NAME = ? AND TRIGGER_GROUP = ? AND TRIGGER_NAME = ?";
                try {
                    return effectDb.count(sql, MiniJson.str(v.get("sched")), MiniJson.str(v.get("group")), MiniJson.str(v.get("name"))) >= 1;
                } catch (java.sql.SQLException notYet) {                                         // 스키마 테이블이 아직 없으면 준비 전
                    return false;
                }
            }
            default:
                throw new IllegalStateException("unknown readiness kind: " + kind);
        }
    }

    /** docker kill --signal=QUIT <c> — 스레드 덤프 1회. 실패는 경고만 (spec §12). 성공이면 null, 실패면 경고 문구. */
    private String killQuit() {
        try {
            Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "kill", "--signal=QUIT", name).redirectErrorStream(true).start();
            BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
            if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
            String out = d.joinTail();
            if (p.isAlive() || p.exitValue() != 0) {
                String w = "docker kill --signal=QUIT " + name + " 실패: " + out.trim();
                System.err.println("WARN " + w);
                return w;
            }
            return null;
        } catch (IOException e) {
            System.err.println("WARN docker kill --signal=QUIT 실행 실패: " + e);
            return "docker kill 실행 실패: " + e;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return "docker kill 대기 중 인터럽트";
        }
    }

    /** Quartz JDBC nudge (spec §8.2) — 공개는 진단용, startResident 가 자동으로 부른다. */
    void nudgeQuartz() throws Exception {
        if (entryMap == null) throw new IllegalStateException("nudgeQuartz 는 비 Boot quartz.jdbc 진입점의 startResident 결과에서만 쓴다");
        nudgeQuartz(entryMap, nudgeGuardS);
    }

    private void nudgeQuartz(Map<String, Object> entry, long guardWindowS) throws Exception {
        Map<String, Object> q = MiniJson.map(entry.get("quartz"));
        String sched = MiniJson.str(q.get("sched_name")), key = MiniJson.str(q.get("trigger_key")), prefix = MiniJson.str(q.get("table_prefix"));
        if (sched == null || key == null || key.indexOf('.') <= 0) throw new IllegalStateException("quartz.jdbc entry 에 quartz.sched_name·trigger_key 없음: " + q);
        if (originalFireWithin(entry, guardWindowS)) {
            nudgeNote = "original fire within window";
            System.err.println("note: original fire within window — " + sched + "/" + key + " 의 원래 크론이 " + guardWindowS + "s 안에 발화하므로 nudge 하지 않는다 (spec §8.2)");
            return;
        }
        String[] k = QuartzMeta.key(key);
        try {
            QuartzMeta.nudgeTrigger(effectDb, prefix == null ? "QRTZ_" : prefix, sched, k[0], k[1]);
        } catch (AssertionError e) {
            stop();
            throw e;
        }
    }

    /** 대상의 원래 크론(재정의되지 않은 리터럴)이 창 안에 발화하는가. 해석 불가 크론은 경고 후 false(nudge). */
    private static boolean originalFireWithin(Map<String, Object> entry, long windowS) {
        Map<String, Object> q = MiniJson.map(entry.get("quartz"));
        Map<String, Object> trig = MiniJson.map(entry.get("trigger"));
        String cron = MiniJson.str(q.get("cron")), prop = MiniJson.str(q.get("cron_property"));
        if (cron == null || windowS <= 0) return false;
        if (prop != null)
            for (Object o : MiniJson.list(trig.get("overrides")))
                if (String.valueOf(o).startsWith("--" + prop + "=")) return false;                       // 재정의로 원래 크론을 밀어냈다
        Instant now = now();
        try {
            Instant nf = CronEval.nextFire(cron, now, effectiveZone(trig), "quartz");
            return nf != null && !nf.isAfter(now.plusSeconds(windowS));
        } catch (CronEval.Unsupported u) {
            System.err.println("WARN 원래 크론 " + cron + " 해석 불가 — nudge 로 진행 (" + u.getMessage() + ")");
            return false;
        }
    }

    // ── overlay (spec §8.1 overlay_file — 4a overlay_content 규칙의 Java 이식) ──

    /** <overlay-dir>/<tid>/<file> 에 원본(<project-dir>/<리소스 루트>/<file>, ISO-8859-1) 기반 overlay 를 쓴다. 리소스 루트는 J8.resourceRoots
     *  (-Dbbtg.resource.roots, 없으면 src/main/resources — 4d §5.6). 원본이 없으면 IllegalStateException
     *  (일부 키만 든 overlay 가 원본을 가리지 않게 — 4a override_unverified 와 같은 이유). */
    static Path writeOverlays(String tid, Map<String, Map<String, String>> byFile) throws IOException {
        Path dir = requiredDir("test.scheduled.overlay-dir").resolve(tid);
        Path base = Paths.get(System.getProperty("test.scheduled.project-dir", ".")).toAbsolutePath().normalize();
        List<Path> roots = J8.resourceRoots(base);
        for (Map.Entry<String, Map<String, String>> e : byFile.entrySet()) {
            Path src = J8.findResource(roots, e.getKey());
            if (src == null)
                throw new IllegalStateException("override_unverified: original " + e.getKey() + " not found under " + J8.rootsLabel(base, roots) + " (cannot build a full overlay)");
            Path out = dir.resolve(e.getKey()).normalize();
            if (!out.startsWith(dir)) throw new IllegalArgumentException("overlay 경로가 디렉터리 밖: " + e.getKey());
            Files.createDirectories(out.getParent());
            String original = new String(Files.readAllBytes(src), java.nio.charset.StandardCharsets.ISO_8859_1);
            J8.writeString(out, overlayContent(original, e.getValue()), java.nio.charset.StandardCharsets.ISO_8859_1);
        }
        return dir;
    }

    private static final Pattern LINE_KEY = Pattern.compile("\\s*([^\\s=:#!][^\\s=:]*)");

    /** config_sources.overlay_content 와 같은 규칙: 원본 줄을 모두 보존하고 kv 키의 논리 줄(연속 줄 포함)만 교체, 없는 키는 끝에 덧붙인다. 출력은 ASCII. */
    static String overlayContent(String srcText, Map<String, String> kv) {
        String[] lines = srcText == null || srcText.isEmpty() ? new String[0] : srcText.split("\\r\\n|\\r|\\n", -1);
        int count = lines.length;
        if (count > 0 && lines[count - 1].isEmpty()) count--;                                    // splitlines 와 같게 끝 빈 줄 제거
        List<String> out = new ArrayList<>();
        java.util.Set<String> seen = new java.util.HashSet<>();
        int i = 0;
        while (i < count) {
            String line = lines[i];
            String stripped = J8.stripLeading(line);
            Matcher m = stripped.startsWith("#") || stripped.startsWith("!") ? null : LINE_KEY.matcher(line);
            boolean replaced = m != null && m.lookingAt() && kv.containsKey(m.group(1));
            if (replaced) {
                out.add(propEscape(m.group(1), true) + "=" + propEscape(kv.get(m.group(1)), false));
                seen.add(m.group(1));
            } else {
                out.add(line);
            }
            while (continues(line) && i + 1 < count) {
                i++;
                line = lines[i];
                if (!replaced) out.add(line);
            }
            i++;
        }
        for (Map.Entry<String, String> e : kv.entrySet())
            if (!seen.contains(e.getKey())) out.add(propEscape(e.getKey(), true) + "=" + propEscape(e.getValue(), false));
        StringBuilder sb = new StringBuilder();
        for (char c : (String.join("\n", out) + "\n").toCharArray()) {
            if (c > 0x7e) sb.append(String.format("\\u%04x", (int) c)); else sb.append(c);
        }
        return sb.toString();
    }

    private static boolean continues(String line) {
        int n = 0;
        for (int j = line.length() - 1; j >= 0 && line.charAt(j) == '\\'; j--) n++;
        return n % 2 == 1;
    }

    /** Properties.store 이스케이프 (config_sources._escape 와 같음). */
    private static String propEscape(String text, boolean key) {
        StringBuilder b = new StringBuilder();
        for (int i = 0; i < text.length(); i++) {
            char c = text.charAt(i);
            switch (c) {
                case '\\': b.append("\\\\"); break;
                case '\n': b.append("\\n"); break;
                case '\r': b.append("\\r"); break;
                case '\t': b.append("\\t"); break;
                case '\f': b.append("\\f"); break;
                case '#': case '!': case '=': case ':': b.append('\\').append(c); break;
                case ' ': b.append(key || i == 0 ? "\\ " : " "); break;
                default: if (c > 126 || c < 32) b.append(String.format("\\u%04x", (int) c)); else b.append(c);
            }
        }
        return b.toString();
    }

    /** agent 설정 파일 삭제 — 실패하면 경고 + run record leak:true (spec §12). */
    private static boolean deleteQuietly(Path p, String tid) {
        if (p == null) return true;
        try {
            Files.deleteIfExists(p);
            return true;
        } catch (IOException | RuntimeException e) {
            System.err.println("WARN agent 설정 삭제 실패 " + p + ": " + e);
            leak(tid);
            return false;
        }
    }

    /** overlay 디렉터리(<overlay-dir>/<tid>) 삭제 — 실패하면 경고 + leak:true. */
    private static boolean removeTree(Path dir, String tid) {
        if (dir == null || !Files.exists(dir)) return true;
        try (java.util.stream.Stream<Path> walk = Files.walk(dir)) {
            for (Path p : walk.sorted(java.util.Comparator.reverseOrder()).collect(Collectors.toList())) Files.delete(p);
            return true;
        } catch (IOException | RuntimeException e) {
            System.err.println("WARN overlay 삭제 실패 " + dir + ": " + e);
            leak(tid);
            return false;
        }
    }

    private static void leak(String tid) {
        try {
            BatchLauncher.markLeak(tid);
        } catch (IOException e) {
            System.err.println("WARN leak 기록 실패: " + e);
        }
    }

    /** 이 테스트의 agent 설정·overlay 만 지운다 (두 번째 호출은 아무것도 하지 않는다). */
    private void cleanupFiles() {
        if (filesCleaned) return;
        filesCleaned = true;
        deleteQuietly(agentCfg, tid);
        removeTree(overlayTidDir, tid);
    }

    /** docker inspect → "<Status> <ExitCode>" (예: "running 0", "exited 137"). 조회 실패면 그 출력 그대로. */
    String containerState() throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name).redirectErrorStream(true).start();
        BatchLauncher.TailDrain d = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        return d.joinTail().trim();
    }

    static final String THREAD_DUMP_HEADER = "Full thread dump";
    static final int THREAD_DUMP_MAX_LINES = 400;

    /** 컨테이너 로그에서 마지막 "Full thread dump" 머리줄부터 최대 maxLines 줄 (없으면 ""). 메모리는 maxLines 에 비례한다. */
    String threadDump(int maxLines) throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "logs", name).redirectErrorStream(true).start();
        List<String> dump = new ArrayList<>();
        try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.InputStreamReader(p.getInputStream(), java.nio.charset.StandardCharsets.UTF_8))) {
            for (String line; (line = r.readLine()) != null; ) {
                if (line.contains(THREAD_DUMP_HEADER)) dump.clear();
                if ((!dump.isEmpty() || line.contains(THREAD_DUMP_HEADER)) && dump.size() < maxLines) dump.add(line);
            }
        }
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        return String.join("\n", dump);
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
            checkBootAgentApplied();                                                              // Boot F7: awaitDb 로 기다려도 Started+10s 시한을 같은 문구로 (§11.3 분류)
            Thread.sleep(500);
        }
        String startedLine = startedSeconds();
        stop();
        throw new AssertionError("스케줄 미발화: fireAt=" + (fireAt == null ? "n/a(resident)" : fireAt) + " allowance=" + allowance.getSeconds() + "s timeout=" + timeout.getSeconds() + "s"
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

    /** docker logs 전체를 줄 단위로 훑어 조건에 맞는 줄이 있는가 — 꼬리(200줄)만 보는 dockerLogs 와 달리 처음부터 본다 (spec §7.2: 빠른 앱의 신호를 놓치지 않게). */
    private boolean logsAnyLine(java.util.function.Predicate<String> test) throws IOException, InterruptedException { return logsFirstLine(test) != null; }

    /** logsAnyLine 과 같되 조건에 맞는 첫 줄(없으면 null)을 돌려준다. */
    private String logsFirstLine(java.util.function.Predicate<String> test) throws IOException, InterruptedException {
        Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "logs", name).redirectErrorStream(true).start();
        java.util.concurrent.atomic.AtomicReference<String> found = new java.util.concurrent.atomic.AtomicReference<>();
        Thread reader = new Thread(() -> {
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.InputStreamReader(p.getInputStream(), java.nio.charset.StandardCharsets.UTF_8))) {
                for (String line; (line = r.readLine()) != null; ) if (found.get() == null && test.test(line)) found.set(line);
            } catch (IOException ignored) {                                                       // 프로세스 종료로 스트림이 닫힘
            }
        });
        reader.setDaemon(true);
        reader.start();
        if (!p.waitFor(30, TimeUnit.SECONDS)) p.destroyForcibly();
        reader.join(BatchLauncher.TailDrain.JOIN_MILLIS);
        return found.get();
    }

    private boolean logsContain(String needle) throws IOException, InterruptedException { return logsAnyLine(l -> l.contains(needle)); }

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
        String agentReady = null;
        if (agentCfg != null) {                                                                  // 4d REQ-588b: 컨테이너를 지우기 전에 agent 준비 신호를 남긴다 (Java 8·21 SUT 의 agent 증거)
            try {
                String line = logsFirstLine(l -> l.contains(AGENT_READY_SIGNAL));
                Matcher m = line == null ? null : AGENT_READY_FORMAT.matcher(line.substring(line.indexOf(AGENT_READY_SIGNAL)));
                agentReady = m != null && m.find() ? m.group() : null;
            } catch (IOException e) {
                System.err.println("WARN agent 준비 신호 조회 실패: " + e);
            }
        }
        String rm = BatchLauncher.dockerRemove(name);
        if (rm != null) rm = BatchLauncher.dockerRemove(name);                                  // 1회 재시도 — 그래도 남으면 leak
        String tail = (agentReady == null ? "" : agentReady.trim()) + (rm == null ? "" : (agentReady == null ? "" : "\n") + rm);
        BatchLauncher.writeRunRecord(tid, args, 0, started, Instant.now(), redact(tail), rm == null ? "STOPPED" : "TIMEOUT", forced, rm != null);   // rm 실패는 기록 — 누수 게이트가 잔존을 다시 확인
    }

    /** 정지(stop) 후 이 테스트의 agent 설정·overlay 를 지운다 — stop 이 실패해도 파일 정리는 한다. 삭제 실패는 leak:true (REQ-522a).
     *  실행 끝 검사: agent 를 붙였고 아직 정지 전이면 로그의 agent 오류 신호를 보고, 있으면 정지·정리 뒤 AssertionError (final review #1). */
    @Override public void close() throws IOException, InterruptedException {
        try {
            failOnAgentError();
        } finally {
            try {
                stop();
            } finally {
                cleanupFiles();
            }
        }
    }

    /** selftest: --dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…> — allowance·가드 결과·docker 명령(한 줄에 토큰 하나). */
    public static void main(String[] a) throws Exception {
        if (a.length >= 4 && "--dry-run".equals(a[0])) {
            Map<String, Object> entry = MiniJson.parse(J8.readString(Paths.get(a[2])));
            Duration allowance = effectiveAllowance(Duration.ofSeconds(Long.parseLong(a[3])));
            Instant now = now();
            long maxAwait = Long.parseLong(System.getProperty("test.scheduled.max-await-seconds", "600"));
            System.out.println("allowance=" + allowance.getSeconds());
            try {
                guardCoexisting(entry, now, allowance.getSeconds() + maxAwait + 30);
                System.out.println("guard=OK");
            } catch (AssertionError e) {
                System.out.println("guard=FAIL " + e.getMessage());
                return;
            }
            for (String tok : dockerCommand(a[1], buildArgs(entry, Arrays.asList(a).subList(4, a.length), now.plus(allowance), allowance))) System.out.println(tok);
        }
    }
}
