package io.bbtg.agent.impl;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * agent 설정(spec §4.3, 스케줄러별 {@code quartz.<n>.*} — ledger Ruling). premain 에서 한 번 읽는 불변 객체다.
 * 키 {@code [A-Za-z0-9._]+}, 값 {@code [A-Za-z0-9._$#:,-]*} 밖이거나 형식이 틀리면 {@link IllegalArgumentException}.
 */
public final class AgentConfig {
    static final Pattern KEY = Pattern.compile("[A-Za-z0-9._]+");
    static final Pattern VALUE = Pattern.compile("[A-Za-z0-9._$#:,-]*");
    private static final Pattern SITE_KEY = Pattern.compile("site\\.([1-9][0-9]{0,5})\\.(id|class|method|line|action|period_ms)");
    private static final Pattern QUARTZ_KEY = Pattern.compile("quartz\\.([1-9][0-9]{0,5})\\.(sched|fire|pause)");

    /** 등록 호출 위치 하나. periodMs 는 없으면 -1. */
    public static final class Site {
        public final String id;
        public final String className;
        public final String method;
        public final int line;
        public final boolean fire;
        public final long periodMs;

        Site(String id, String className, String method, int line, boolean fire, long periodMs) {
            this.id = id;
            this.className = className;
            this.method = method;
            this.line = line;
            this.fire = fire;
            this.periodMs = periodMs;
        }

        String frameKey() {
            return className + "#" + method + ":" + line;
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

    public final List<Site> sites;
    public final List<Quartz> quartz;

    private AgentConfig(List<Site> sites, List<Quartz> quartz) {
        this.sites = Collections.unmodifiableList(sites);
        this.quartz = Collections.unmodifiableList(quartz);
    }

    public static AgentConfig parse(Properties props) {
        Map<Integer, Map<String, String>> siteFields = new TreeMap<>();
        Map<Integer, Map<String, String>> quartzFields = new TreeMap<>();
        String version = null;
        for (String key : props.stringPropertyNames()) {
            String value = props.getProperty(key);
            if (!KEY.matcher(key).matches()) {
                throw new IllegalArgumentException("agent config key outside [A-Za-z0-9._]+: " + key);
            }
            if (!VALUE.matcher(value).matches()) {
                throw new IllegalArgumentException("agent config value outside [A-Za-z0-9._$#:,-]*: " + key);
            }
            Matcher site = SITE_KEY.matcher(key);
            Matcher quartz = QUARTZ_KEY.matcher(key);
            if ("version".equals(key)) {
                version = value;
            } else if (site.matches()) {
                siteFields.computeIfAbsent(Integer.valueOf(site.group(1)), n -> new TreeMap<>()).put(site.group(2), value);
            } else if (quartz.matches()) {
                quartzFields.computeIfAbsent(Integer.valueOf(quartz.group(1)), n -> new TreeMap<>()).put(quartz.group(2), value);
            } else {
                throw new IllegalArgumentException("unknown agent config key: " + key);
            }
        }
        if (!"1".equals(version)) {
            throw new IllegalArgumentException("agent config version must be 1 (got " + version + ")");
        }
        List<Site> sites = new ArrayList<>();
        java.util.Set<String> frames = new java.util.HashSet<>();
        for (Map.Entry<Integer, Map<String, String>> entry : siteFields.entrySet()) {
            Site site = site(entry.getKey(), entry.getValue());
            if (!frames.add(site.frameKey())) {                          // SiteMatcher 는 프레임으로만 가린다 — 뒤 사이트를 조용히 버리지 않고 fail closed
                throw new IllegalArgumentException("duplicate site " + site.frameKey() + " (site." + entry.getKey()
                        + ") — two sites on one (class, method, line) cannot be told apart");
            }
            sites.add(site);
        }
        List<Quartz> quartz = new ArrayList<>();
        for (Map.Entry<Integer, Map<String, String>> entry : quartzFields.entrySet()) {
            quartz.add(quartz(entry.getKey(), entry.getValue()));
        }
        return new AgentConfig(sites, quartz);
    }

    private static String required(String prefix, Map<String, String> fields, String name) {
        String value = fields.get(name);
        if (value == null || value.isEmpty()) {
            throw new IllegalArgumentException(prefix + name + " is required");
        }
        return value;
    }

    private static Site site(int index, Map<String, String> fields) {
        String prefix = "site." + index + ".";
        String id = required(prefix, fields, "id");
        String className = required(prefix, fields, "class");
        String method = required(prefix, fields, "method");
        int line;
        try {
            line = Integer.parseInt(required(prefix, fields, "line"));
        } catch (NumberFormatException e) {
            throw new IllegalArgumentException(prefix + "line must be a positive integer");
        }
        if (line <= 0) {
            throw new IllegalArgumentException(prefix + "line must be a positive integer");
        }
        String action = required(prefix, fields, "action");
        if (!"fire".equals(action) && !"suppress".equals(action)) {
            throw new IllegalArgumentException(prefix + "action must be fire|suppress (got " + action + ")");
        }
        long periodMs = -1;
        String period = fields.getOrDefault("period_ms", "");
        if (!period.isEmpty()) {
            try {
                periodMs = Long.parseLong(period);
            } catch (NumberFormatException e) {
                throw new IllegalArgumentException(prefix + "period_ms must be a positive integer");
            }
            if (periodMs <= 0) {
                throw new IllegalArgumentException(prefix + "period_ms must be a positive integer");
            }
        }
        return new Site(id, className, method, line, "fire".equals(action), periodMs);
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
}
