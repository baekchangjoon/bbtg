package bbtg.selftest;

import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;

/** 4b 비 Boot·Boot F7 경로의 ScheduledLauncher·QuartzMeta 를 가짜 docker + H2 로 검증하는 자식 JVM 진입점 (ResidentProbe 와 같은 방식).
 *  NonBootProbe <scenario> <batch-map.json|agent.json|-> [extraArgs…] — 결과 "R <key>=<value>" (줄바꿈은 '|'로).
 *  시나리오: start · effect · dbready · nudge · leak · bootagent · qm0 · qm2 · qmsched · serialize. */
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
            } catch (Exception e) {
                throw new RuntimeException(e);
            }
        });
        t.setDaemon(true);
        t.start();
    }

    static String fileOrNone(Path p) throws Exception { return p != null && Files.isRegularFile(p) ? Files.readString(p) : "none"; }

    public static void main(String[] a) throws Exception {
        if ("batch".equals(a[0])) { batch(Path.of(a[1])); return; }
        scenario(a);
    }

    /** 한 JVM 에서 시나리오 여러 개 (selftest 시간 단축): plan = [{id, args:[scenario, path, extra…], props:{k:v}, conf:"<FakeDocker 셸 대입문>"}].
     *  시나리오마다 conf 를 env FAKE_DOCKER_CONF 경로에 쓰고, 앞 시나리오의 props 를 지운 뒤 이번 props 를 건다. 출력은 "=== <id>" 머리줄 + R 줄
     *  (+ R record=<run-dir/T1.json>). */
    static void batch(Path plan) throws Exception {
        String confPath = System.getenv("FAKE_DOCKER_CONF");
        java.util.Set<String> prev = new java.util.HashSet<>();
        for (Object o : MiniJson.list(MiniJson.parse("{\"p\":" + Files.readString(plan) + "}").get("p"))) {
            Map<String, Object> item = MiniJson.map(o);
            for (String k : prev) System.clearProperty(k);
            prev.clear();
            for (Map.Entry<String, Object> e : MiniJson.map(item.get("props")).entrySet()) {
                System.setProperty(e.getKey(), MiniJson.str(e.getValue()));
                prev.add(e.getKey());
            }
            if (confPath != null) Files.writeString(Path.of(confPath), MiniJson.str(item.getOrDefault("conf", "")));
            Path rec = Path.of(System.getProperty("test.batch.run-dir", "."), "T1.json");
            Files.deleteIfExists(rec);
            System.out.println("=== " + MiniJson.str(item.get("id")));
            List<String> args = new java.util.ArrayList<>();
            for (Object x : MiniJson.list(item.get("args"))) args.add(MiniJson.str(x));
            try {
                scenario(args.toArray(new String[0]));
            } catch (Throwable t) {
                r("probeError", first(t));
            }
            r("record", Files.exists(rec) ? Files.readString(rec) : "{}");
        }
        System.out.println("=== END");
    }

    static void scenario(String[] a) throws Exception {
        String sc = a[0];
        if ("serialize".equals(sc)) { serialize(a); return; }
        if ("overlay".equals(sc)) { overlay(a); return; }
        if (sc.startsWith("qm")) { quartzMeta(sc); return; }
        Path bm = Path.of(a[1]);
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
        Path cfg = cfgDir.isEmpty() ? null : Path.of(cfgDir, "T1.properties");
        Path ov = ovBase.isEmpty() ? null : Path.of(ovBase, "T1", "app.properties");
        Instant t0 = Instant.now();
        r("t0", t0.toEpochMilli());
        ScheduledLauncher sut = null;
        try {
            sut = ScheduledLauncher.startResident("T1", stem, db, "jdbc:mysql://db:3306/t_T1", target, extra);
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
        Map<String, Object> c = MiniJson.parse(Files.readString(Path.of(a[1])));
        Map<String, String> kv = new java.util.LinkedHashMap<>();
        for (Map.Entry<String, Object> e : MiniJson.map(c.get("kv")).entrySet()) kv.put(e.getKey(), MiniJson.str(e.getValue()));
        r("out", ScheduledLauncher.overlayContent(MiniJson.str(c.get("src")), kv));
        r("end", "ok");
    }

    /** agent.json 의 batch-map agent 를 직렬화 — serialize <agent.json> <periodMs|-> [fireSite…]. */
    static void serialize(String[] a) throws Exception {
        Map<String, Object> agent = MiniJson.parse(Files.readString(Path.of(a[1])));
        Long period = "-".equals(a[2]) ? null : Long.parseLong(a[2]);
        try {
            r("ser", ScheduledLauncher.serializeAgent(agent, period, new LinkedHashSet<>(Arrays.asList(a).subList(3, a.length))));
        } catch (RuntimeException e) {
            r("ser", first(e));
        }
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
