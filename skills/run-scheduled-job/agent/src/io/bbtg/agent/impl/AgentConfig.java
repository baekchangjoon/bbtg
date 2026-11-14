package io.bbtg.agent.impl;

import java.time.DateTimeException;
import java.time.ZoneId;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Set;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * agent 설정(4b spec §4.3 version 1, 4c spec §5.3 version 2 — 스케줄러별 {@code quartz.<n>.*}·{@code clock.*}). premain 에서 한 번 읽는
 * 불변 객체다. 키 {@code [A-Za-z0-9._]+}, 값은 키별 문자 집합(Python {@code agent_plan} 상수와 같은 문자열 — selftest 가 원문 대조)이고,
 * 밖이거나 형식이 틀리면 {@link IllegalArgumentException}(→ premain {@code BBTG_AGENT error=…}, JVM 기동 실패).
 * <ul>
 *   <li>{@code site.N.id} {@link #ID}, {@code site.N.expr} {@link #EXPR}(앞뒤 공백 없음), {@code clock.target} {@link #CLOCK_TARGET},
 *       {@code clock.zone} {@link #CLOCK_ZONE}, 그 밖 {@link #VALUE}.</li>
 *   <li>중복: {@code cronutils_*} 는 {@code frameKey|정규화 expr}, 그 밖은 {@code frameKey}. 사이트 id 도 겹치면 안 된다.</li>
 *   <li>version 1 에는 v2 키(cron 액션·expr·clock)가 없어야 한다(R-1).</li>
 * </ul>
 */
public final class AgentConfig {
    static final Pattern KEY = Pattern.compile("[A-Za-z0-9._]+");
    static final Pattern VALUE = Pattern.compile("[A-Za-z0-9._$#:,-]*");
    static final Pattern ID = Pattern.compile("[A-Za-z0-9._$#:,@-]{1,200}");
    static final Pattern EXPR = Pattern.compile("[0-9A-Za-z*/,?#\\- ]{1,120}");
    static final Pattern CLOCK_TARGET = Pattern.compile("([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?");
    static final Pattern CLOCK_ZONE = Pattern.compile("[A-Za-z0-9_+\\-]+(/[A-Za-z0-9_+\\-]+)*");
    private static final Pattern SITE_KEY = Pattern.compile("site\\.([1-9][0-9]{0,5})\\.(id|class|method|line|action|expr|period_ms)");
    private static final Pattern QUARTZ_KEY = Pattern.compile("quartz\\.([1-9][0-9]{0,5})\\.(sched|fire|pause)");
    private static final Pattern CLOCK_KEY = Pattern.compile("clock\\.(scope|target|zone|lead_ms)");
    /** Python agent_plan.ACTIONS 와 같은 순서·값(selftest 대조). */
    static final List<String> ACTIONS = Collections.unmodifiableList(Arrays.asList("fire", "suppress", "cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress"));
    static final List<String> CRON_ACTIONS = Collections.unmodifiableList(Arrays.asList("cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress"));
    /** Python agent_plan.SCOPE_FORBIDDEN 과 같다 — JDK·agent 자신·cron 라이브러리 클래스는 시계 치환 대상이 아니다. */
    static final List<String> SCOPE_FORBIDDEN = Collections.unmodifiableList(Arrays.asList("java.", "javax.", "jdk.", "sun.", "io.bbtg.", "com.cronutils.", "it.sauronsoftware."));
    private static final List<String> CLOCK_FIELDS = Collections.unmodifiableList(Arrays.asList("scope", "target", "zone", "lead_ms"));

    /** 등록(또는 ttn 대기) 호출 위치 하나. periodMs 는 없으면 -1, expr 는 cron 액션에만(아니면 null). */
    public static final class Site {
        public final String id;
        public final String className;
        public final String method;
        public final int line;
        public final String action;
        public final String expr;
        public final boolean fire;
        public final long periodMs;

        Site(String id, String className, String method, int line, String action, String expr, long periodMs) {
            this.id = id;
            this.className = className;
            this.method = method;
            this.line = line;
            this.action = action;
            this.expr = expr;
            this.fire = action.endsWith("fire");
            this.periodMs = periodMs;
        }

        String frameKey() {
            return className + "#" + method + ":" + line;
        }

        /** 중복 판정 키 — cron-utils 는 같은 줄의 서로 다른 식을 구분한다(4c spec §5.3, S-I3). */
        String duplicateKey() {
            return action.startsWith("cronutils_") ? frameKey() + "|" + normalizeExpr(expr) : frameKey();
        }

        /** 4b STPE·Timer 사이트(fire·suppress). */
        boolean executorSite() {
            return "fire".equals(action) || "suppress".equals(action);
        }
    }

    /** 스케줄러 하나의 Quartz 동작. JobKey 는 "group.name"(첫 '.' 기준). */
    public static final class Quartz {
        public final String sched;
        public final List<String> fire;
        public final List<String> pause;

        Quartz(String sched, List<String> fire, List<String> pause) {
            this.sched = sched;
            this.fire = fire;
            this.pause = pause;
        }
    }

    /** 시계 이동 블록(4c spec §7). 네 키가 전부 있거나 전부 없다. */
    public static final class Clock {
        public final List<String> scope;
        public final String target;
        public final String zone;
        public final long leadMs;

        Clock(List<String> scope, String target, String zone, long leadMs) {
            this.scope = scope;
            this.target = target;
            this.zone = zone;
            this.leadMs = leadMs;
        }
    }

    public final int version;
    public final List<Site> sites;
    public final List<Quartz> quartz;
    /** 없으면 null. */
    public final Clock clock;

    private AgentConfig(int version, List<Site> sites, List<Quartz> quartz, Clock clock) {
        this.version = version;
        this.sites = Collections.unmodifiableList(sites);
        this.quartz = Collections.unmodifiableList(quartz);
        this.clock = clock;
    }

    /** 식 원문 공백 정규화(앞뒤 제거 + 연속 공백류 → 공백 하나) — Python agent_plan.normalize_expr 와 같다. */
    static String normalizeExpr(String expr) {
        String trimmed = expr == null ? "" : expr.trim();
        return trimmed.isEmpty() ? "" : String.join(" ", trimmed.split("\\s+"));
    }

    private static Pattern valuePattern(String key) {
        if (key.startsWith("site.") && key.endsWith(".id")) {
            return ID;
        }
        if (key.startsWith("site.") && key.endsWith(".expr")) {
            return EXPR;
        }
        if ("clock.target".equals(key)) {
            return CLOCK_TARGET;
        }
        if ("clock.zone".equals(key)) {
            return CLOCK_ZONE;
        }
        return VALUE;
    }

    public static AgentConfig parse(Properties props) {
        Map<Integer, Map<String, String>> siteFields = new TreeMap<>();
        Map<Integer, Map<String, String>> quartzFields = new TreeMap<>();
        Map<String, String> clockFields = new TreeMap<>();
        String version = null;
        for (String key : props.stringPropertyNames()) {
            String value = props.getProperty(key);
            if (!KEY.matcher(key).matches()) {
                throw new IllegalArgumentException("agent config key outside [A-Za-z0-9._]+: " + key);
            }
            Pattern pattern = valuePattern(key);
            if (!pattern.matcher(value).matches() || (pattern == EXPR && !value.equals(value.trim()))) {
                throw new IllegalArgumentException("agent config value outside "
                        + (pattern == VALUE ? "[A-Za-z0-9._$#:,-]*" : pattern.pattern()) + ": " + key);
            }
            Matcher site = SITE_KEY.matcher(key);
            Matcher quartz = QUARTZ_KEY.matcher(key);
            Matcher clock = CLOCK_KEY.matcher(key);
            if ("version".equals(key)) {
                version = value;
            } else if (site.matches()) {
                siteFields.computeIfAbsent(Integer.valueOf(site.group(1)), n -> new TreeMap<>()).put(site.group(2), value);
            } else if (quartz.matches()) {
                quartzFields.computeIfAbsent(Integer.valueOf(quartz.group(1)), n -> new TreeMap<>()).put(quartz.group(2), value);
            } else if (clock.matches()) {
                clockFields.put(clock.group(1), value);
            } else {
                throw new IllegalArgumentException("unknown agent config key: " + key);
            }
        }
        if (!"1".equals(version) && !"2".equals(version)) {
            throw new IllegalArgumentException("agent config version must be 1 or 2 (got " + version + ")");
        }
        int ver = Integer.parseInt(version);
        List<Site> sites = new ArrayList<>();
        Set<String> keys = new HashSet<>();
        Set<String> ids = new HashSet<>();
        for (Map.Entry<Integer, Map<String, String>> entry : siteFields.entrySet()) {
            Site site = site(entry.getKey(), entry.getValue());
            if (ver == 1 && (site.expr != null || CRON_ACTIONS.contains(site.action))) {
                throw new IllegalArgumentException("site." + entry.getKey() + " uses version 2 keys (cron action / expr) in a version=1 config");
            }
            if (!keys.add(site.duplicateKey())) {                        // SiteMatcher·CronControl 은 프레임(+식)으로만 가린다 — 조용히 버리지 않고 fail closed
                throw new IllegalArgumentException(site.action.startsWith("cronutils_")
                        ? "duplicate site " + site.frameKey() + " expr '" + normalizeExpr(site.expr) + "' (site." + entry.getKey()
                        + ") — cron-utils site ambiguous: same (class, method, line, expr)"
                        : "duplicate site " + site.frameKey() + " (site." + entry.getKey()
                        + ") — two sites on one (class, method, line) cannot be told apart");
            }
            if (!ids.add(site.id)) {
                throw new IllegalArgumentException("duplicate site id " + site.id + " (site." + entry.getKey() + ")");
            }
            sites.add(site);
        }
        List<Quartz> quartz = new ArrayList<>();
        for (Map.Entry<Integer, Map<String, String>> entry : quartzFields.entrySet()) {
            quartz.add(quartz(entry.getKey(), entry.getValue()));
        }
        Clock clock = clock(clockFields);
        if (ver == 1 && clock != null) {
            throw new IllegalArgumentException("clock.* keys need version=2");
        }
        return new AgentConfig(ver, sites, quartz, clock);
    }

    private static String required(String prefix, Map<String, String> fields, String name) {
        String value = fields.get(name);
        if (value == null || value.isEmpty()) {
            throw new IllegalArgumentException(prefix + name + " is required");
        }
        return value;
    }

    private static long positive(String key, String value) {
        long parsed;
        try {
            parsed = Long.parseLong(value);
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException(key + " must be a positive integer");
        }
        if (parsed <= 0) {
            throw new IllegalArgumentException(key + " must be a positive integer");
        }
        return parsed;
    }

    private static Site site(int index, Map<String, String> fields) {
        String prefix = "site." + index + ".";
        String id = required(prefix, fields, "id");
        String className = required(prefix, fields, "class");
        String method = required(prefix, fields, "method");
        long line = positive(prefix + "line", required(prefix, fields, "line"));
        if (line > Integer.MAX_VALUE) {
            throw new IllegalArgumentException(prefix + "line must be a positive integer");
        }
        String action = required(prefix, fields, "action");
        if (!ACTIONS.contains(action)) {
            throw new IllegalArgumentException(prefix + "action must be " + String.join("|", ACTIONS) + " (got " + action + ")");
        }
        String expr = fields.get("expr");
        if (CRON_ACTIONS.contains(action)) {
            if (expr == null || expr.isEmpty()) {
                throw new IllegalArgumentException(prefix + "expr is required for cron action " + action);
            }
        } else if (expr != null) {
            throw new IllegalArgumentException(prefix + "expr is only for cron actions (action " + action + ")");
        }
        long periodMs = -1;
        String period = fields.getOrDefault("period_ms", "");
        if (!period.isEmpty()) {
            periodMs = positive(prefix + "period_ms", period);
        }
        return new Site(id, className, method, (int) line, action, expr, periodMs);
    }

    private static Quartz quartz(int index, Map<String, String> fields) {
        String prefix = "quartz." + index + ".";
        String sched = required(prefix, fields, "sched");
        return new Quartz(sched, jobKeys(prefix + "fire", fields.getOrDefault("fire", "")),
                jobKeys(prefix + "pause", fields.getOrDefault("pause", "")));
    }

    private static List<String> jobKeys(String key, String value) {
        List<String> keys = new ArrayList<>();
        if (value.isEmpty()) {
            return Collections.unmodifiableList(keys);
        }
        for (String jobKey : value.split(",", -1)) {
            int dot = jobKey.indexOf('.');
            if (dot <= 0 || dot == jobKey.length() - 1) {
                throw new IllegalArgumentException(key + " entries must be group.name (got " + jobKey + ")");
            }
            keys.add(jobKey);
        }
        return Collections.unmodifiableList(keys);
    }

    /** 금지 접두로 시작하거나 금지 접두를 덮는 더 넓은 접두(`com`·`it`·`java`·`j`)면 true — Python agent_plan._scope_forbidden 과 같다. */
    static boolean scopeForbidden(String prefix) {
        for (String forbidden : SCOPE_FORBIDDEN) {
            if (prefix.startsWith(forbidden) || forbidden.startsWith(prefix)) {
                return true;
            }
        }
        return false;
    }

    private static Clock clock(Map<String, String> fields) {
        if (fields.isEmpty()) {
            return null;
        }
        List<String> missing = new ArrayList<>();
        for (String field : CLOCK_FIELDS) {
            if (fields.getOrDefault(field, "").isEmpty()) {
                missing.add("clock." + field);
            }
        }
        if (!missing.isEmpty()) {
            throw new IllegalArgumentException("clock block needs all of clock.scope, clock.target, clock.zone, clock.lead_ms (missing "
                    + String.join(", ", missing) + ")");
        }
        List<String> scope = Arrays.asList(fields.get("scope").split(",", -1));
        for (String prefix : scope) {
            if (prefix.isEmpty() || scopeForbidden(prefix)) {
                throw new IllegalArgumentException("clock.scope entry empty or with a forbidden prefix (" + String.join(" ", SCOPE_FORBIDDEN)
                        + "): '" + prefix + "'");
            }
        }
        String zone = fields.get("zone");
        try {
            ZoneId.of(zone);
        } catch (DateTimeException e) {
            throw new IllegalArgumentException("clock.zone not a valid ZoneId: " + zone);
        }
        return new Clock(Collections.unmodifiableList(scope), fields.get("target"), zone, positive("clock.lead_ms", fields.get("lead_ms")));
    }
}
