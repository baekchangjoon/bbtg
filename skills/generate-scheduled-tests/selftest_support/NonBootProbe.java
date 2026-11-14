package bbtg.selftest;

import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

/** 4b 비 Boot·Boot F7 경로의 ScheduledLauncher·QuartzMeta 를 가짜 docker + H2 로 검증하는 자식 JVM 진입점 (ResidentProbe 와 같은 방식).
 *  NonBootProbe <scenario> <batch-map.json|agent.json|-> [extraArgs…] — 결과 "R <key>=<value>" (줄바꿈은 '|'로).
 *  시나리오: start · effect · dbready · nudge · leak · bootagent · qm0 · qm2 · qmsched · serialize · fire · signal · guard · coexparse (4c Task 11).
 *  sys prop probe.tid(기본 T1) — 다른 그룹과 동시에 도는 묶음이 run record·agent cfg·overlay 를 겹치지 않게. */
public class NonBootProbe {
    static void r(String key, Object value) { System.out.println("R " + key + "=" + String.valueOf(value).replace("\r", "").replace("\n", "|")); System.out.flush(); }

    static String first(Throwable e) { return e.getClass().getSimpleName() + ": " + String.valueOf(e.getMessage()).split("\n")[0]; }

    static SchemaDb h2(String tag) throws Exception {
        SchemaDb db = new SchemaDb("jdbc:h2:mem:nb" + tag + System.nanoTime() + ";DB_CLOSE_DELAY=-1", "sa", "");
        db.execute("CREATE TABLE heartbeat (id INT)");
        db.execute("CREATE TABLE QRTZ_TRIGGERS (SCHED_NAME VARCHAR(120), TRIGGER_NAME VARCHAR(190), TRIGGER_GROUP VARCHAR(190), TRIGGER_STATE VARCHAR(16), NEXT_FIRE_TIME BIGINT)");
        db.execute("CREATE TABLE QRTZ_FIRED_TRIGGERS (SCHED_NAME VARCHAR(120), TRIGGER_NAME VARCHAR(190))");
        return db;
    }

    static void later(long ms, SchemaDb db, String sql) {
        Thread t = new Thread(() -> {
            try {
                Thread.sleep(ms);
                db.execute(sql);
                String flag = System.getProperty("probe.exitFlag");                       // 4c Task 17: 효과 직후 SUT 종료 흉내 (FakeDocker FAKE_DOCKER_EXIT_FLAG)
                if (flag != null) J8.writeString(Paths.get(flag), "exited");
            } catch (Exception e) {
                throw new RuntimeException(e);
            }
        });
        t.setDaemon(true);
        t.start();
    }

    static String fileOrNone(Path p) throws Exception { return p != null && Files.isRegularFile(p) ? J8.readString(p) : "none"; }

    static String tid() { return System.getProperty("probe.tid", "T1"); }

    /** conf 안의 ${NOW_MS+<n>} → 지금(epoch ms) + n — 가짜 agent 로그의 fire_real_ms 를 시나리오 시작 시각 기준으로 만든다 (4c Task 11). */
    static String nowTokens(String conf) {
        java.util.regex.Matcher m = java.util.regex.Pattern.compile("\\$\\{NOW_MS\\+(\\d+)\\}").matcher(conf);
        StringBuffer sb = new StringBuffer();                                     // Matcher.appendReplacement(StringBuilder) 는 Java 9+ (4d: --release 8)
        long now = System.currentTimeMillis();
        while (m.find()) m.appendReplacement(sb, String.valueOf(now + Long.parseLong(m.group(1))));
        return m.appendTail(sb).toString();
    }

    public static void main(String[] a) throws Exception {
        if ("batch".equals(a[0])) { batch(Paths.get(a[1])); return; }
        scenario(a);
    }

    /** 한 JVM 에서 시나리오 여러 개 (selftest 시간 단축): plan = [{id, args:[scenario, path, extra…], props:{k:v}, conf:"<FakeDocker 셸 대입문>"}].
     *  시나리오마다 conf 를 env FAKE_DOCKER_CONF 경로에 쓰고, 앞 시나리오의 props 를 지운 뒤 이번 props 를 건다. 출력은 "=== <id>" 머리줄 + R 줄
     *  (+ R record=<run-dir/T1.json>). */
    static void batch(Path plan) throws Exception {
        String confPath = System.getenv("FAKE_DOCKER_CONF");
        java.util.Set<String> prev = new java.util.HashSet<>();
        for (Object o : MiniJson.list(MiniJson.parse("{\"p\":" + J8.readString(plan) + "}").get("p"))) {
            Map<String, Object> item = MiniJson.map(o);
            for (String k : prev) System.clearProperty(k);
            prev.clear();
            for (Map.Entry<String, Object> e : MiniJson.map(item.get("props")).entrySet()) {
                System.setProperty(e.getKey(), MiniJson.str(e.getValue()));
                prev.add(e.getKey());
            }
            if (confPath != null) J8.writeString(Paths.get(confPath), nowTokens(MiniJson.str(item.getOrDefault("conf", ""))));
            Path rec = Paths.get(System.getProperty("test.batch.run-dir", "."), tid() + ".json");
            Files.deleteIfExists(rec);
            System.out.println("=== " + MiniJson.str(item.get("id")));
            List<String> args = new java.util.ArrayList<>();
            for (Object x : MiniJson.list(item.get("args"))) args.add(MiniJson.str(x));
            try {
                scenario(args.toArray(new String[0]));
            } catch (Throwable t) {
                r("probeError", first(t));
            }
            r("record", Files.exists(rec) ? J8.readString(rec) : "{}");
        }
        System.out.println("=== END");
    }

    static void scenario(String[] a) throws Exception {
        String sc = a[0];
        if ("serialize".equals(sc)) { serialize(a); return; }
        if ("overlay".equals(sc)) { overlay(a); return; }
        if ("writeov".equals(sc)) { writeov(a); return; }
        if (sc.startsWith("qm")) { quartzMeta(sc); return; }
        if ("fire".equals(sc)) { fire(a); return; }
        if ("signal".equals(sc)) { signal(a); return; }
        if ("guard".equals(sc)) { guard(a); return; }
        if ("coexparse".equals(sc)) { coexparse(a); return; }
        Path bm = Paths.get(a[1]);
        System.setProperty("test.scheduled.batch-map-dir", bm.getParent().toString());
        String stem = bm.getFileName().toString().replaceFirst("\\.json$", "");
        List<String> extra = Arrays.asList(a).subList(2, a.length);
        SchemaDb db = h2(sc);
        db.execute("INSERT INTO heartbeat VALUES (1)");
        if ("dbready".equals(sc)) later(700, db, "INSERT INTO QRTZ_TRIGGERS VALUES ('sched1', 'trig', 'grp', 'WAITING', 0)");
        if ("nudge".equals(sc)) {
            db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('sched1', 'trig', 'grp', 'WAITING', 0)");
            db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('otherSched', 'trig', 'grp', 'WAITING', 0)");
        }
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        String cfgDir = System.getProperty("test.scheduled.agent-cfg-dir", "");
        String ovBase = System.getProperty("test.scheduled.overlay-dir", "");
        Path cfg = cfgDir.isEmpty() ? null : Paths.get(cfgDir, tid() + ".properties");
        Path ov = ovBase.isEmpty() ? null : Paths.get(ovBase, tid(), "app.properties");
        Instant t0 = Instant.now();
        r("t0", t0.toEpochMilli());
        ScheduledLauncher sut = null;
        try {
            if (System.getProperty("probe.effectDelayMs") != null)                       // 4c: 기동 전 예약 — startResident 가 오래 기다려도 시각이 기동 기준
                later(Long.getLong("probe.effectDelayMs"), db, "INSERT INTO heartbeat VALUES (3)");
            sut = ScheduledLauncher.startResident(tid(), stem, db, "jdbc:mysql://db:3306/t_" + tid(), target, extra);
            r("startedAt", sut.startedAt() == null ? "null" : sut.startedAt().toEpochMilli());
            r("readyAt", sut.readyAt() == null ? "null" : sut.readyAt().toEpochMilli());
            r("fireAt", sut.fireAt() == null ? "null" : sut.fireAt().toString());
            r("note", sut.nudgeNote());
            r("cfg", fileOrNone(cfg));
            r("overlay", fileOrNone(ov));
            r("nft.target", db.count("SELECT COALESCE(MAX(NEXT_FIRE_TIME), 0) FROM QRTZ_TRIGGERS WHERE SCHED_NAME = 'sched1'") > 0 ? "moved" : "zero");
            if ("nudge".equals(sc)) r("nft.other", db.count("SELECT COALESCE(MAX(NEXT_FIRE_TIME), 0) FROM QRTZ_TRIGGERS WHERE SCHED_NAME = 'otherSched'") > 0 ? "moved" : "zero");
            if ("effect".equals(sc) || "bootagent".equals(sc)) {
                if ("effect".equals(sc) || "applied".equals(System.getProperty("probe.effect"))) later(700, db, "INSERT INTO heartbeat VALUES (2)");
                Instant before = Instant.now();
                try {
                    if ("db".equals(System.getProperty("probe.await"))) {              // 리뷰 #5: awaitDb 경로도 Boot F7 applied 시한
                        sut.awaitDb(db, "SELECT COUNT(*) FROM heartbeat", 99, Duration.ofSeconds(30));
                        r("seen", "awaitDb");
                    } else {
                        r("seen", sut.awaitEffect(target, 1, Duration.ofSeconds(30)));
                    }
                } catch (AssertionError e) {
                    r("awaitError", e.getMessage().split("\n")[0]);
                }
                r("awaitMs", Duration.between(before, Instant.now()).toMillis());
                if ("effect".equals(sc)) {
                    long fe = sut.firstEffectAt().toEpochMilli();
                    r("firstEffectDelayMs", fe - before.toEpochMilli());
                    try {
                        sut.assertFiredWithin(fe - 1000, fe + 1000);
                        r("within.pass", "ok");
                    } catch (AssertionError e) {
                        r("within.pass", e.getMessage());
                    }
                    try {
                        sut.assertFiredWithin(fe + 5000, fe + 6000);
                        r("within.fail", "none");
                    } catch (AssertionError e) {
                        r("within.fail", e.getMessage());
                    }
                }
            }
            if ("start".equals(sc) && System.getProperty("probe.awaitS") != null) {
                if (System.getProperty("probe.effectAfterFireMs") != null && sut.fireAt() != null)
                    later(Math.max(0, sut.fireAt().toEpochMilli() + Long.getLong("probe.effectAfterFireMs") - System.currentTimeMillis()), db, "INSERT INTO heartbeat VALUES (4)");
                try {
                    r("seen", sut.awaitEffect(target, 1, Duration.ofSeconds(Long.getLong("probe.awaitS"))));
                } catch (AssertionError e) {
                    r("awaitError", e.getMessage().split("\n")[0]);
                }
                r("firstEffectAt", sut.firstEffectAt() == null ? "null" : sut.firstEffectAt().toEpochMilli());
                if (System.getProperty("probe.within") != null && sut.fireAt() != null) {
                    try {
                        sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1000, sut.fireAt().toEpochMilli() + 30_000);
                        r("within", "ok");
                    } catch (AssertionError e) {
                        r("within", e.getMessage());
                    }
                }
            }
            if ("leak".equals(sc) && cfg != null) cfg.getParent().toFile().setWritable(false);
            sut.close();
            if ("leak".equals(sc) && cfg != null) cfg.getParent().toFile().setWritable(true);
        } catch (Throwable e) {
            r("error", first(e));
            r("errorFull", String.valueOf(e.getMessage()));
        }
        r("cfgAfter", cfg != null && Files.exists(cfg));
        r("overlayAfter", ov != null && Files.exists(ov.getParent()));
        r("elapsed_ms", Duration.between(t0, Instant.now()).toMillis());
        r("end", "ok");
    }

    /** overlay <case.json> — {"src": 원본, "kv": {키: 값}} → ScheduledLauncher.overlayContent 결과 (Python config_sources.overlay_content 대조). */
    static void overlay(String[] a) throws Exception {
        Map<String, Object> c = MiniJson.parse(J8.readString(Paths.get(a[1])));
        Map<String, String> kv = new java.util.LinkedHashMap<>();
        for (Map.Entry<String, Object> e : MiniJson.map(c.get("kv")).entrySet()) kv.put(e.getKey(), MiniJson.str(e.getValue()));
        r("out", ScheduledLauncher.overlayContent(MiniJson.str(c.get("src")), kv));
        r("end", "ok");
    }

    /** writeov <tid> <file> — 4d Task 15: ScheduledLauncher.writeOverlays 가 원본을 bbtg.resource.roots(없으면 src/main/resources)에서 찾는지. */
    static void writeov(String[] a) throws Exception {
        Map<String, Map<String, String>> byFile = new java.util.LinkedHashMap<>();
        byFile.put(a[2], J8.<String, String>mapOf("app.job.cron", "0 0 1 * * ?"));
        try {
            Path dir = ScheduledLauncher.writeOverlays(a[1], byFile);
            r("written", J8.readString(dir.resolve(a[2])));
        } catch (RuntimeException e) {
            r("error", first(e));
        }
        r("end", "ok");
    }

    /** agent.json 의 batch-map agent 를 직렬화 — serialize <agent.json> <periodMs|-> [fireSite…]. */
    static void serialize(String[] a) throws Exception {
        Map<String, Object> agent = MiniJson.parse(J8.readString(Paths.get(a[1])));
        Long period = "-".equals(a[2]) ? null : Long.parseLong(a[2]);
        try {
            r("ser", ScheduledLauncher.serializeAgent(agent, period, new LinkedHashSet<>(Arrays.asList(a).subList(3, a.length))));
        } catch (RuntimeException e) {
            r("ser", first(e));
        }
        r("end", "ok");
    }

    /** fire <batch-map.json> <now ISO> <leadS> — 4c: ScheduledLauncher.fireAtFor(정적, 리플렉션) + buildArgs 치환 결과 (fireAt·args).
     *  리플렉션: 구현 전(red)에도 이 probe 가 컴파일되어 기존 검사가 그대로 돈다. */
    static void fire(String[] a) throws Exception {
        Map<String, Object> entry = MiniJson.parse(J8.readString(Paths.get(a[1])));
        Instant now = Instant.parse(a[2]);
        long lead = Long.parseLong(a[3]);
        List<String> all = new java.util.ArrayList<>();
        for (Object o : MiniJson.list(MiniJson.map(entry.get("trigger")).get("overrides"))) all.add(MiniJson.str(o));
        try {
            java.lang.reflect.Method m = ScheduledLauncher.class.getDeclaredMethod("fireAtFor", Map.class, List.class, Instant.class, long.class);
            m.setAccessible(true);
            Instant fireAt;
            try {
                fireAt = (Instant) m.invoke(null, entry, all, now, lead);
            } catch (java.lang.reflect.InvocationTargetException e) {
                throw e.getCause() instanceof Exception ? (Exception) e.getCause() : new RuntimeException(e.getCause());
            }
            r("fireAt", fireAt == null ? "null" : fireAt.toString());
            r("args", String.join(" ; ", ScheduledLauncher.buildArgs(entry, J8.listOf(), fireAt == null ? now : fireAt, Duration.ZERO, false)));
        } catch (NoSuchMethodException e) {
            r("fireAt", "NoSuchMethod fireAtFor");
        } catch (Exception e) {
            r("fireAt", first(e));
        }
        r("end", "ok");
    }

    /** signal <agent.json> — ScheduledLauncher.agentSignal (Python readiness.agent_signal 대조). */
    static void signal(String[] a) throws Exception {
        r("sig", ScheduledLauncher.agentSignal(MiniJson.parse(J8.readString(Paths.get(a[1])))));
        r("end", "ok");
    }

    /** guard <batch-map.json> <now ISO> <windowS> — ScheduledLauncher.guardCoexisting 결과 (OK | FAIL <메시지 첫 줄>). */
    static void guard(String[] a) throws Exception {
        try {
            ScheduledLauncher.guardCoexisting(MiniJson.parse(J8.readString(Paths.get(a[1]))), Instant.parse(a[2]), Long.parseLong(a[3]));
            r("guard", "OK");
        } catch (AssertionError e) {
            r("guard", "FAIL " + e.getMessage().split("\n")[0]);
        }
        r("end", "ok");
    }

    /** coexparse - <item…> — ScheduledLauncher.parseCoexistingItem 결과 (name|cron|zone|dialect 또는 ERR <메시지>). */
    static void coexparse(String[] a) throws Exception {
        List<String> out = new java.util.ArrayList<>();
        for (String item : Arrays.asList(a).subList(2, a.length)) {
            try {
                String[] p = ScheduledLauncher.parseCoexistingItem(item);
                out.add(p == null ? "null" : String.join("|", p));
            } catch (AssertionError e) {
                out.add("ERR " + e.getMessage());
            }
        }
        r("parsed", String.join(" ;; ", out));
        r("end", "ok");
    }

    /** QuartzMeta SCHED_NAME 오버로드 — qm0(WAITING 아님 → 재시도 후 0행), qm2(2행 → 즉시), qmsched(다른 SCHED_NAME 은 그대로). */
    static void quartzMeta(String sc) throws Exception {
        SchemaDb db = h2(sc);
        if ("qm0".equals(sc)) db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('sched1', 'trig', 'grp', 'ACQUIRED', 0)");
        if ("qm2".equals(sc)) {
            db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('sched1', 'trig', 'grp', 'WAITING', 0)");
            db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('sched1', 'trig', 'grp', 'WAITING', 0)");
        }
        if ("qmsched".equals(sc)) {
            db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('sched1', 'trig', 'grp', 'WAITING', 0)");
            db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('otherSched', 'trig', 'grp', 'WAITING', 0)");
            db.execute("INSERT INTO QRTZ_FIRED_TRIGGERS VALUES ('sched1', 'trig')");
            db.execute("INSERT INTO QRTZ_FIRED_TRIGGERS VALUES ('otherSched', 'otherTrig')");
        }
        Instant t0 = Instant.now();
        try {
            r("updated", QuartzMeta.nudgeTrigger(db, "QRTZ_", "sched1", "grp", "trig"));
        } catch (AssertionError e) {
            r("error", e.getMessage());
        }
        r("elapsed_ms", Duration.between(t0, Instant.now()).toMillis());
        if ("qmsched".equals(sc)) {
            r("nft.target", db.count("SELECT COALESCE(MAX(NEXT_FIRE_TIME), 0) FROM QRTZ_TRIGGERS WHERE SCHED_NAME = 'sched1'") > 0 ? "moved" : "zero");
            r("nft.other", db.count("SELECT COALESCE(MAX(NEXT_FIRE_TIME), 0) FROM QRTZ_TRIGGERS WHERE SCHED_NAME = 'otherSched'") > 0 ? "moved" : "zero");
            r("fired", QuartzMeta.firedTriggers(db, "QRTZ_", "sched1"));
            QuartzMeta.awaitTriggerRow(db, "QRTZ_", "otherSched", "grp", "trig", Duration.ofSeconds(2));
            r("awaitOther", "ok");
            try {
                QuartzMeta.awaitTriggerRow(db, "QRTZ_", "missingSched", "grp", "trig", Duration.ofSeconds(1));
                r("awaitMissing", "none");
            } catch (AssertionError e) {
                r("awaitMissing", e.getMessage().split("\n")[0]);
            }
            try {
                QuartzMeta.nudgeTrigger(db, "QRTZ_; DROP TABLE x; --", "sched1", "grp", "trig");
                r("badPrefix", "none");
            } catch (IllegalArgumentException e) {
                r("badPrefix", "IllegalArgumentException");
            }
            // final review #8: 2차 오버로드(SCHED_NAME 없음)도 접두를 식별자 형식으로 검사한다 — 문장 실행 전 fail closed
            String bad = "QRTZ_; DROP TABLE x; --";
            List<String> legacy = new java.util.ArrayList<>();
            for (int k = 0; k < 3; k++) {
                try {
                    if (k == 0) QuartzMeta.awaitTriggerRow(db, bad, "grp.trig", Duration.ofMillis(10));
                    else if (k == 1) QuartzMeta.nudgeTrigger(db, bad, "grp.trig");
                    else QuartzMeta.firedTriggers(db, bad);
                    legacy.add("none");
                } catch (IllegalArgumentException e) {
                    legacy.add("IAE");
                } catch (Throwable e) {
                    legacy.add(e.getClass().getSimpleName());
                }
            }
            r("legacyBadPrefix", String.join(",", legacy));
            r("legacyOk", QuartzMeta.firedTriggers(db, "QRTZ_"));
        }
        r("end", "ok");
    }
}
