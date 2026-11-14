package com.example.dbjob.blackbox;
// bbtg-support-version: 4d

import java.io.FileDescriptor;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.ObjectInputStream;
import java.io.PrintStream;
import java.io.Serializable;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.util.*;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicLong;
import java.util.function.Consumer;
import java.util.function.IntSupplier;
import java.util.function.LongSupplier;
import java.util.stream.Collectors;
import java.util.stream.Stream;

/**
 * DB 저장 잡 블랙박스 테스트 지원(bbtg generate-dbjob-tests 템플릿, spec §2·§3.3·§6.3).
 * batch-map 을 읽어 어댑터(adapter_java_class)에 모든 버전 고유 사실(SQL·컬럼·상태 값·진단 문구 값)을 위임하고,
 * 어댑터 capabilities(kind).trigger_steps 를 순서대로 실행하는 작은 해석기다. 이 파일에는 테이블·컬럼·상태 문자열,
 * 프로퍼티 키, kind 리터럴, 어댑터·라이브러리 이름이 없다(격리 lint, spec §4.5). 분기는 능력값으로만 한다.
 * 부수효과 경계(Store = DB, Ops = docker, 시계)를 두어 selftest 가 같은 순서 코드를 가짜 응답으로 돈다(--simulate).
 * 내부 클래스 import 없음.
 */
final class DbJobEnv {
    /** 관측 창 W — 2차 OBS_WINDOW_SECONDS(10 + 600 + 30) 와 같다(spec §2.5). */
    static final Duration OBS_WINDOW = Duration.ofSeconds(640);
    static final long POLL_MS = 500;
    static final long RETRY_MS = 1_000;
    static final long READY_POLL_MS = 1_000;
    static final int NUDGE_RETRIES = 5;
    static final String OVERRIDE_PKG = "io.bbtg.override.";
    private static final Map<String, Map<String, Object>> ENTRIES = new ConcurrentHashMap<>();

    private DbJobEnv() {}

    /** 트리거 핸들. tid·started 는 run record(G2) 용 — 공유 SUT 경로는 tid = 인스턴스 접두(nudge 는 새 tid). */
    static final class Handle {
        private final String stem;
        private final String kind;
        private final Object rowKey;
        private final Map<String, Object> baseline;
        private final Instant parkEpoch;
        private final Map<String, Map<String, Object>> nonTargetSnapshot;
        private final String instance;
        private final String tid;
        private final Instant started;

        Handle(String stem, String kind, Object rowKey, Map<String, Object> baseline, Instant parkEpoch,
               Map<String, Map<String, Object>> nonTargetSnapshot, String instance, String tid, Instant started) {
            this.stem = stem;
            this.kind = kind;
            this.rowKey = rowKey;
            this.baseline = baseline;
            this.parkEpoch = parkEpoch;
            this.nonTargetSnapshot = nonTargetSnapshot;
            this.instance = instance;
            this.tid = tid;
            this.started = started;
        }

        String stem() { return stem; }
        String kind() { return kind; }
        Object rowKey() { return rowKey; }
        Map<String, Object> baseline() { return baseline; }
        Instant parkEpoch() { return parkEpoch; }
        Map<String, Map<String, Object>> nonTargetSnapshot() { return nonTargetSnapshot; }
        String instance() { return instance; }
        String tid() { return tid; }
        Instant started() { return started; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Handle)) return false;
            Handle other = (Handle) o;
            return java.util.Objects.equals(stem, other.stem)
                && java.util.Objects.equals(kind, other.kind)
                && java.util.Objects.equals(rowKey, other.rowKey)
                && java.util.Objects.equals(baseline, other.baseline)
                && java.util.Objects.equals(parkEpoch, other.parkEpoch)
                && java.util.Objects.equals(nonTargetSnapshot, other.nonTargetSnapshot)
                && java.util.Objects.equals(instance, other.instance)
                && java.util.Objects.equals(tid, other.tid)
                && java.util.Objects.equals(started, other.started);
        }

        @Override public int hashCode() { return java.util.Objects.hash(stem, kind, rowKey, baseline, parkEpoch, nonTargetSnapshot, instance, tid, started); }

        @Override public String toString() { return "Handle[stem=" + stem + ", kind=" + kind + ", rowKey=" + rowKey + ", baseline=" + baseline + ", parkEpoch=" + parkEpoch + ", nonTargetSnapshot=" + nonTargetSnapshot + ", instance=" + instance + ", tid=" + tid + ", started=" + started + "]"; }
    }

    static final class Completion {
        private final DbJobAdapter.Completion state;
        private final Map<String, Object> row;

        Completion(DbJobAdapter.Completion state, Map<String, Object> row) {
            this.state = state;
            this.row = row;
        }

        DbJobAdapter.Completion state() { return state; }
        Map<String, Object> row() { return row; }

        boolean succeeded() { return state == DbJobAdapter.Completion.DONE_OK; }
        boolean failed() { return state == DbJobAdapter.Completion.DONE_ERR; }
    

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Completion)) return false;
            Completion other = (Completion) o;
            return java.util.Objects.equals(state, other.state)
                && java.util.Objects.equals(row, other.row);
        }

        @Override public int hashCode() { return java.util.Objects.hash(state, row); }

        @Override public String toString() { return "Completion[state=" + state + ", row=" + row + "]"; }
    }

    // ------------------------------------------------------------------ 부수효과 경계

    /** DB 접근 경계. label = 어댑터 클래스 단순 이름, key = sqlTemplates 키(trace·가짜 응답 선택용). */
    interface Store {
        List<Map<String, Object>> query(String label, String key, DbJobAdapter.Sql sql, Map<String, Object> binds) throws SQLException, InterruptedException;
        int update(String label, String key, DbJobAdapter.Sql sql, Map<String, Object> binds) throws SQLException, InterruptedException;
        /** 테이블이 있으면 정상 반환, 없으면 SQLException. */
        void probe(String table) throws SQLException, InterruptedException;
        long count(String table) throws SQLException, InterruptedException;
    }

    /** docker 경계. state = "State.Status/ExitCode"(없으면 "missing/-1"). rm 은 성공 null, 실패 사유. */
    interface Ops {
        void run(List<String> cmd) throws IOException, InterruptedException;
        String state(String name);
        void stop(String name) throws IOException, InterruptedException;
        String logs(String name);
        String rm(String name);
    }

    interface Sleeper { void sleep(long ms) throws InterruptedException; }

    static final class Rt {
        private final LongSupplier clock;
        private final Sleeper sleeper;
        private final Ops ops;
        private final Consumer<String> trace;

        Rt(LongSupplier clock, Sleeper sleeper, Ops ops, Consumer<String> trace) {
            this.clock = clock;
            this.sleeper = sleeper;
            this.ops = ops;
            this.trace = trace;
        }

        LongSupplier clock() { return clock; }
        Sleeper sleeper() { return sleeper; }
        Ops ops() { return ops; }
        Consumer<String> trace() { return trace; }

        Instant now() { return Instant.ofEpochMilli(clock.getAsLong()); }
        void sleep(long ms) throws InterruptedException { sleeper.sleep(ms); }
    

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Rt)) return false;
            Rt other = (Rt) o;
            return java.util.Objects.equals(clock, other.clock)
                && java.util.Objects.equals(sleeper, other.sleeper)
                && java.util.Objects.equals(ops, other.ops)
                && java.util.Objects.equals(trace, other.trace);
        }

        @Override public int hashCode() { return java.util.Objects.hash(clock, sleeper, ops, trace); }

        @Override public String toString() { return "Rt[clock=" + clock + ", sleeper=" + sleeper + ", ops=" + ops + ", trace=" + trace + "]"; }
    }

    static final Rt REAL = new Rt(System::currentTimeMillis, Thread::sleep, new DockerOps(), line -> { });

    /** 준비·완료·행 대기 시한 초과 — 인스턴스·공유 경로가 run record 를 TIMEOUT 으로 남긴다(G2). */
    static final class DeadlineError extends AssertionError {
        DeadlineError(String message) { super(message); }
    }

    // ------------------------------------------------------------------ batch-map·어댑터

    static Path batchMapDir() { return Paths.get(System.getProperty("test.dbjob.batch-map-dir", ".bbtg/artifacts/batch-map")); }

    static Map<String, Object> entry(String stem) { return load(batchMapDir().resolve(stem + ".json")); }

    static Map<String, Object> load(Path file) {
        return ENTRIES.computeIfAbsent(file.toAbsolutePath().normalize().toString(), k -> {
            try {
                return MiniJson.parse(J8.readString(file, StandardCharsets.UTF_8));
            } catch (IOException e) {
                throw new AssertionError("batch-map 없음: " + file + " — inspect-batch --dbjob 을 먼저 실행", e);
            }
        });
    }

    static DbJobAdapter adapter(String stem) { return newAdapter(MiniJson.str(entry(stem).get("adapter_java_class"))); }

    /** 같은 패키지의 어댑터 클래스를 이름으로 얻는다(spec §4.2). */
    static DbJobAdapter newAdapter(String simpleName) {
        if (simpleName == null || J8.isBlank(simpleName)) throw new AssertionError("어댑터 클래스 없음: batch-map 에 adapter_java_class 가 없다");
        String cls = DbJobEnv.class.getName();                                     // Class.getPackageName 은 Java 9 — 같은 값(기본 패키지면 "")
        String pkg = cls.lastIndexOf('.') < 0 ? "" : cls.substring(0, cls.lastIndexOf('.'));
        String fqn = pkg.isEmpty() ? simpleName : pkg + "." + simpleName;
        try {
            Object o = Class.forName(fqn).getDeclaredConstructor().newInstance();
            if (!(o instanceof DbJobAdapter)) throw new AssertionError("어댑터 클래스 없음: " + fqn + " 은 DbJobAdapter 가 아님");
            return (DbJobAdapter) o;
        } catch (ClassNotFoundException e) {
            throw new AssertionError("어댑터 클래스 없음: " + fqn + " — 생성기가 batch-map adapter_java_class 에 해당하는 어댑터를 복사했는지 확인", e);
        } catch (ReflectiveOperationException e) {
            throw new AssertionError("어댑터 클래스 없음: " + fqn + " 생성 실패 " + e, e);
        }
    }

    /** 주차 단위 — 한 라이브러리의 어댑터·meta·keep(주차하지 않을 대상 이름)·준비 판정에 기대하는 recurring 이름. */
    static final class Unit {
        private final DbJobAdapter adapter;
        private final DbJobAdapter.Meta meta;
        private final List<String> keep;
        private final List<String> expected;

        Unit(DbJobAdapter adapter, DbJobAdapter.Meta meta, List<String> keep, List<String> expected) {
            this.adapter = adapter;
            this.meta = meta;
            this.keep = keep;
            this.expected = expected;
        }

        DbJobAdapter adapter() { return adapter; }
        DbJobAdapter.Meta meta() { return meta; }
        List<String> keep() { return keep; }
        List<String> expected() { return expected; }

        Map<String, DbJobAdapter.Sql> sql() { return adapter.sqlTemplates(meta, keep); }
        String label() { return adapter.getClass().getSimpleName(); }
    

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Unit)) return false;
            Unit other = (Unit) o;
            return java.util.Objects.equals(adapter, other.adapter)
                && java.util.Objects.equals(meta, other.meta)
                && java.util.Objects.equals(keep, other.keep)
                && java.util.Objects.equals(expected, other.expected);
        }

        @Override public int hashCode() { return java.util.Objects.hash(adapter, meta, keep, expected); }

        @Override public String toString() { return "Unit[adapter=" + adapter + ", meta=" + meta + ", keep=" + keep + ", expected=" + expected + "]"; }
    }

    static final class Ctx {
        private final String stem;
        private final Map<String, Object> entry;
        private final String lib;
        private final String id;
        private final String kind;
        private final DbJobAdapter.Capabilities cap;
        private final String effective;
        private final List<Unit> units;
        private final List<String> warnings;

        Ctx(String stem, Map<String, Object> entry, String lib, String id, String kind,
            DbJobAdapter.Capabilities cap, String effective, List<Unit> units, List<String> warnings) {
            this.stem = stem;
            this.entry = entry;
            this.lib = lib;
            this.id = id;
            this.kind = kind;
            this.cap = cap;
            this.effective = effective;
            this.units = units;
            this.warnings = warnings;
        }

        String stem() { return stem; }
        Map<String, Object> entry() { return entry; }
        String lib() { return lib; }
        String id() { return id; }
        String kind() { return kind; }
        DbJobAdapter.Capabilities cap() { return cap; }
        String effective() { return effective; }
        List<Unit> units() { return units; }
        List<String> warnings() { return warnings; }

        Unit target() { return units.get(0); }
        DbJobAdapter adapter() { return target().adapter(); }
        DbJobAdapter.Meta meta() { return target().meta(); }
        boolean recurring() { return "recurring".equals(cap.schedule()); }
        List<String> steps() { return adapter().triggerSteps(kind, effective); }
        int pollSeconds() { int p = 0; for (Unit u : units) p = Math.max(p, u.meta().pollSeconds()); return p; }
        Map<String, String> hints() { return adapter().hints(); }
        String label() { return lib + ":" + id; }
    

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Ctx)) return false;
            Ctx other = (Ctx) o;
            return java.util.Objects.equals(stem, other.stem)
                && java.util.Objects.equals(entry, other.entry)
                && java.util.Objects.equals(lib, other.lib)
                && java.util.Objects.equals(id, other.id)
                && java.util.Objects.equals(kind, other.kind)
                && java.util.Objects.equals(cap, other.cap)
                && java.util.Objects.equals(effective, other.effective)
                && java.util.Objects.equals(units, other.units)
                && java.util.Objects.equals(warnings, other.warnings);
        }

        @Override public int hashCode() { return java.util.Objects.hash(stem, entry, lib, id, kind, cap, effective, units, warnings); }

        @Override public String toString() { return "Ctx[stem=" + stem + ", entry=" + entry + ", lib=" + lib + ", id=" + id + ", kind=" + kind + ", cap=" + cap + ", effective=" + effective + ", units=" + units + ", warnings=" + warnings + "]"; }
    }

    static Ctx context(String stem) { return context(stem, entry(stem), batchMapDir()); }

    /** batch-map 한 진입점 → 해석 문맥. 다른 라이브러리의 활성 동거 잡은 같은 디렉터리의 그 라이브러리 batch-map 에서 어댑터·meta 를 얻어 함께 주차한다. */
    static Ctx context(String stem, Map<String, Object> e, Path dir) {
        DbJobAdapter a = newAdapter(MiniJson.str(e.get("adapter_java_class")));
        DbJobAdapter.Meta meta = DbJobAdapter.metaFrom(MiniJson.map(e.get("meta")));
        String name = MiniJson.str(e.get("name"));
        String id = name == null ? stem : name.substring(name.indexOf(':') + 1);
        String lib = MiniJson.str(e.get("lib"));
        Map<String, Object> trigger = MiniJson.map(e.get("trigger"));
        String kind = MiniJson.str(trigger.get("kind"));
        DbJobAdapter.Capabilities cap;
        try {
            cap = a.capabilities(kind);
        } catch (IllegalArgumentException ex) {
            throw new AssertionError("어댑터가 trigger.kind 를 지원하지 않음: " + ex.getMessage(), ex);
        }
        String effective = MiniJson.str(MiniJson.map(trigger.get("schedule")).get("effective"));
        boolean recurring = "recurring".equals(cap.schedule());
        List<Map<String, Object>> active = activeCoexisting(MiniJson.list(e.get("coexisting")));
        List<Unit> units = new ArrayList<>();
        List<String> expected = new ArrayList<>(recurring ? J8.listOf(id) : J8.<String>listOf());
        expected.addAll(ids(active, lib, true));
        units.add(new Unit(a, meta, recurring ? J8.listOf(id) : J8.<String>listOf(), expected));
        List<String> warnings = new ArrayList<>();
        Set<String> others = new TreeSet<>();
        for (Map<String, Object> c : active) {
            String l = MiniJson.str(c.get("lib"));
            if (l != null && !l.equals(lib)) others.add(l);
        }
        for (String l : others) {
            Map<String, Object> sibling = sibling(dir, l);
            if (sibling == null) {
                warnings.add("라이브러리 " + l + " 의 batch-map 이 " + dir + " 에 없어 그 동거 잡을 주차하지 못함(사후 검사 대상 아님)");
                continue;
            }
            units.add(new Unit(newAdapter(MiniJson.str(sibling.get("adapter_java_class"))), DbJobAdapter.metaFrom(MiniJson.map(sibling.get("meta"))),
                    J8.<String>listOf(), ids(active, l, true)));
        }
        return new Ctx(stem, e, lib, id, kind, cap, effective, J8.copyOf(units), J8.copyOf(warnings));
    }

    /** 동거 잡 중 프로퍼티로 비활성화되지 않았고 서버가 켜진 recurring. */
    static List<Map<String, Object>> activeCoexisting(List<Object> coexisting) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Object o : coexisting) {
            Map<String, Object> c = MiniJson.map(o);
            if (Boolean.TRUE.equals(c.get("disabled_by_override")) || Boolean.TRUE.equals(c.get("server_disabled"))) continue;
            Object k = c.get("kind");
            if (k != null && !"recurring".equals(k)) continue;
            out.add(c);
        }
        return out;
    }

    private static List<String> ids(List<Map<String, Object>> active, String lib, boolean parkableOnly) {
        List<String> out = new ArrayList<>();
        for (Map<String, Object> c : active) {
            if (!Objects.equals(lib, MiniJson.str(c.get("lib")))) continue;
            if (parkableOnly && Boolean.FALSE.equals(c.get("parkable"))) continue;
            out.add(MiniJson.str(c.get("id")));
        }
        return out;
    }

    private static Map<String, Object> sibling(Path dir, String lib) {
        try (Stream<Path> files = Files.list(dir)) {
            for (Path f : files.filter(p -> p.getFileName().toString().endsWith(".json")).sorted().collect(Collectors.toList())) {
                Map<String, Object> m;
                try {
                    m = load(f);
                } catch (AssertionError | IllegalArgumentException | StringIndexOutOfBoundsException ignored) {
                    continue;                                                  // batch-map 이 아닌 JSON
                }
                if (lib.equals(MiniJson.str(m.get("lib"))) && m.get("adapter_java_class") != null) return m;
            }
        } catch (IOException ignored) {
            return null;
        }
        return null;
    }

    /** 리터럴 allowance 와 실행기 실측 sys prop(test.dbjob.startup-allowance, 초) 중 큰 값. */
    static Duration effectiveAllowance(Duration literal) {
        long sys = Long.parseLong(System.getProperty("test.dbjob.startup-allowance", "0"));
        return sys > literal.getSeconds() ? Duration.ofSeconds(sys) : literal;
    }

    /** 기동~주차 완료 시한 = allowance + 2 × poll + 10초(spec §2.1·§3.3). */
    static Duration readyWindow(Ctx c, Duration effectiveAllowance) {
        return effectiveAllowance.plusSeconds(2L * c.pollSeconds() + 10);
    }

    // ------------------------------------------------------------------ 순수 함수

    /** spec §2.5 주차 수렴 루프: unparkedCount 가 연속 2회 0 이 될 때까지 park 를 다시 한다. SQL 오류는 "0 아님"으로 센다. */
    static int parkUntilConverged(Runnable park, IntSupplier count, LongSupplier now, long deadlineMs, Runnable sleep) {
        int streak = 0, executed = 0, last = -1;
        while (streak < 2) {
            if (now.getAsLong() > deadlineMs) throw new AssertionError("인스턴스 미준비: 미충족=park:" + last);
            park.run();
            executed++;
            int n;
            try {
                n = count.getAsInt();
            } catch (RuntimeException sqlError) {
                n = -1;
            }
            last = n;
            streak = (n == 0) ? streak + 1 : 0;
            if (streak < 2) sleep.run();
        }
        return executed;
    }

    /** REQ-397: 완료 시한 초과 메시지. */
    static String timeoutMessage(String lib, String id, Duration t, Map<String, Object> lastRow, String state) {
        return "잡 미완료: " + lib + ":" + id + " 시한=" + t.getSeconds() + "s 마지막 행=" + rowText(lastRow) + " 컨테이너=" + state;
    }

    /** REQ-402: one-time 이 시한까지 실행 중 표시를 유지할 때. 표시 이름은 어댑터 hints 값이다. */
    static String stuckMessage(Map<String, String> hints, String task, String instance, String state) {
        String label = hints.getOrDefault("stuck_state", hints.getOrDefault("row_state", "실행 중"));
        return label + " 고착: " + task + "/" + instance + " — 실행 중 또는 dead execution, 컨테이너=" + state;
    }

    /** spec §2.5 런타임 동거 가드: 하드코딩 cron 의 다음 발화가 [now, now + window] 안이면 메시지, 아니면 null. 미지원 cron 문법은 발화 가능으로 본다. */
    static String guardViolation(List<Map<String, Object>> coexisting, Instant now, Duration window) {
        Instant limit = now.plus(window);
        for (Map<String, Object> c : activeCoexisting(new ArrayList<>(coexisting))) {
            String zone = MiniJson.str(c.get("zone"));
            for (Object cron : MiniJson.list(c.get("cron6"))) {
                Instant next;
                try {
                    next = CronEval.nextFire(MiniJson.str(cron), now, zone == null ? ZoneId.of("UTC") : ZoneId.of(zone));
                } catch (IllegalArgumentException unsupported) {
                    return "동거 하드코딩 스케줄 " + c.get("id") + " 이 주차 전에 발화 (계산 불가: " + cron + ", 보수 판정) — 이 시각을 피해 실행";
                }
                if (next != null && !next.isAfter(limit)) {
                    return "동거 하드코딩 스케줄 " + c.get("id") + " 이 주차 전에 발화 (" + next + ") — 이 시각을 피해 실행";
                }
            }
        }
        return null;
    }

    /** spec §2.5 대상 원래 예정 시각 가드: original ≤ now + window 이면 메시지(당기면 원래 시각에 관측 중 다시 발화), 아니면 null. */
    static String guardOriginal(Instant original, Instant now, Duration window) {
        if (original == null || original.isAfter(now.plus(window))) return null;
        return "대상의 원래 예정 시각 " + original + " 이 관측 창(" + window.getSeconds() + "s) 안 — 환경적 — 다른 시각에 재실행";
    }

    /** spec §2.5 대상 하드코딩 cron 가드(nudge 직전): 다음 발화가 관측 창 안이면 메시지. 외부화 스케줄은 대상 오버라이드가 막으므로 보지 않는다. */
    static String guardTargetCron(Ctx c, Instant now) {
        Map<String, Object> schedule = MiniJson.map(MiniJson.map(c.entry().get("trigger")).get("schedule"));
        if (schedule.isEmpty() || Boolean.TRUE.equals(schedule.get("externalized"))) return null;
        Map<String, Object> parsed = MiniJson.map(schedule.get("parsed"));
        String zone = MiniJson.str(schedule.get("zone") != null ? schedule.get("zone") : parsed.get("zone"));
        Instant limit = now.plus(OBS_WINDOW);
        for (Object cron : MiniJson.list(parsed.get("cron6"))) {
            Instant next;
            try {
                next = CronEval.nextFire(MiniJson.str(cron), now, zone == null ? ZoneId.of("UTC") : ZoneId.of(zone));
            } catch (IllegalArgumentException unsupported) {
                return "대상 " + c.id() + " 발화 시각 계산 불가(" + cron + ") — 환경적 — 다른 시각에 재실행";
            }
            if (next != null && !next.isAfter(limit)) {
                return "대상 " + c.id() + " 다음 발화 " + next + " 이 관측 창(" + OBS_WINDOW.getSeconds() + "s) 안 — 환경적 — 다른 시각에 재실행";
            }
        }
        return null;
    }

    /** 기본키 중복만: PostgreSQL unique_violation 23505, MySQL/MariaDB ER_DUP_ENTRY 1062(SQLState 23000 은 NOT NULL 위반 등도 포함하므로 코드로 가른다). */
    static boolean isDuplicate(SQLException e) { return "23505".equals(e.getSQLState()) || e.getErrorCode() == 1062; }

    /** REQ-401: one-time 기본키 중복(isDuplicate)을 감싼다. */
    static AssertionError duplicateInstance(String task, String instance, SQLException e) {
        return new AssertionError("one-time 인스턴스 중복: " + task + "/" + instance + " — tid 재사용 또는 이전 행 미정리 (SQLState "
                + e.getSQLState() + ": " + e.getMessage() + ")", e);
    }

    static String nonTargetMessage(String idAndDetail) {
        int sp = idAndDetail.indexOf(" (");
        String id = sp < 0 ? idAndDetail : idAndDetail.substring(0, sp);
        String detail = sp < 0 ? "" : idAndDetail.substring(sp);
        return "비대상 recurring " + id + " 이 테스트 중 실행됨 — 주차 경쟁; 대상 테이블 단언 신뢰 불가" + detail;
    }

    /** spec §2.5 4. 사후 검사(스냅샷 비교 단일 경로, Task 9 리뷰 I-1). 행의 첫 컬럼이 행 식별자다. 주차 시 스냅샷에 없던 행(주차 뒤 생성)
     *  또는 값이 달라진 행(예: 주차 전 진행 중 → 종료) = 위반. 주차 전에 이미 끝나 변화가 없는 행은 위반이 아니다.
     *  보고 이름은 어댑터 hints 의 activity_name_column 컬럼(없으면 첫 컬럼). */
    static String nonTargetCheck(List<Map<String, Object>> rows, Map<String, Map<String, Object>> snapshot, String prefix, String nameColumn) {
        for (Map<String, Object> row : rows) {
            Map<String, Object> before = snapshot.get(prefix + "|" + first(row));
            if (before == null || !sameRow(before, row)) {
                Object name = nameColumn == null ? null : DbJobAdapter.lookup(row, nameColumn);
                return nonTargetMessage(String.valueOf(name != null ? name : first(row)) + " (행 " + rowText(row) + (before == null ? ", 주차 뒤 생성" : ", 주차 시 " + rowText(before)) + ")");
            }
        }
        return null;
    }

    static Map<String, Map<String, Object>> snapshotOf(List<Map<String, Object>> rows, String prefix) {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        for (Map<String, Object> row : rows) out.put(prefix + "|" + first(row), new LinkedHashMap<>(row));
        return out;
    }

    /** awaitJobsDone 판정: 행(첫 컬럼 = 상태)이 없으면 EMPTY, 어댑터 interpret 가 PENDING 인 상태가 있으면 PENDING, 모두 종단이면 DONE. */
    static String drainVerdict(DbJobAdapter a, String kind, List<Map<String, Object>> rows) {
        if (rows.isEmpty()) return "EMPTY";
        for (Map<String, Object> row : rows) {
            Map.Entry<String, Object> e = row.entrySet().iterator().next();
            Map<String, Object> single = new LinkedHashMap<>();
            single.put(e.getKey(), e.getValue());
            if (a.interpret(kind, single, null) == DbJobAdapter.Completion.PENDING) return "PENDING";
        }
        return "DONE";
    }

    static String drainTimeoutMessage(Map<String, String> hints, String signature, List<Map<String, Object>> rows) {
        StringBuilder sb = new StringBuilder();
        for (Map<String, Object> r : rows) sb.append(sb.length() == 0 ? "" : ", ").append(rowText(r));
        return "잡 완료 대기 시한 초과: 서명 '" + signature + "' 상태=[" + sb + "] — 서버 미기동 가능성(" + hints.get("server_flag") + ")";
    }

    private static long number(Object v) { return v instanceof Number ? ((Number) v).longValue() : Long.parseLong(String.valueOf(v).trim()); }

    private static Object first(Map<String, Object> row) { return row.isEmpty() ? null : row.values().iterator().next(); }

    private static boolean sameRow(Map<String, Object> a, Map<String, Object> b) {
        if (!a.keySet().equals(b.keySet())) return false;
        for (String k : a.keySet()) if (!DbJobAdapter.sameValue(a.get(k), b.get(k))) return false;
        return true;
    }

    static String rowText(Map<String, Object> row) {
        if (row == null || row.isEmpty()) return "(없음)";
        StringBuilder sb = new StringBuilder();
        for (Map.Entry<String, Object> e : row.entrySet()) {
            Object v = e.getValue();
            sb.append(sb.length() == 0 ? "" : ", ").append(e.getKey()).append('=').append(v instanceof byte[] ? "<" + ((byte[]) v).length + " bytes>" : v);
        }
        return sb.toString();
    }

    static byte[] json(String literal) { return literal.getBytes(StandardCharsets.UTF_8); }

    /**
     * 직렬화기가 프로필로 바뀌는 one-time 진입점의 데이터(REQ-375b): batch-map data.encoding 이 json 이면 jsonLiteral 의 UTF-8,
     * java_builtin 이면 JavaSerial.of(jdkValue), void 면 null. 같은 고정 테스트가 기본 프로필(java)과 json 프로필에서 모두 돈다.
     */
    static byte[] data(String stem, String jsonLiteral, Serializable jdkValue) {
        return dataFor(MiniJson.str(MiniJson.map(entry(stem).get("data")).get("encoding")), jsonLiteral, jdkValue);
    }

    static byte[] dataFor(String encoding, String jsonLiteral, Serializable jdkValue) {
        if ("json".equals(encoding)) return json(jsonLiteral);
        if ("java_builtin".equals(encoding)) return JavaSerial.of(jdkValue);
        if ("void".equals(encoding)) return null;
        throw new AssertionError("테스트가 만들 수 없는 데이터 인코딩 '" + encoding + "' — 주입 경로(DbJobEnv.invoke)를 쓰거나 inspect-batch 재판정");
    }

    // ------------------------------------------------------------------ SQL 실행 헬퍼

    private static Map<String, Object> binds(Ctx c, Object rowKey, String instance, byte[] data, Instant epoch) {
        Map<String, Object> b = new HashMap<>();
        b.put("$id", c.id());
        b.put("$name", c.id());
        b.put("$row", rowKey);
        b.put("$instance", instance);
        b.put("$data", data);
        b.put("$epoch", epoch);
        return b;
    }

    private static DbJobAdapter.Sql sql(Unit u, String key) {
        DbJobAdapter.Sql s = u.sql().get(key);
        if (s == null) throw new AssertionError("어댑터 " + u.adapter().id() + " 에 SQL 템플릿 '" + key + "' 가 없음 — trigger_steps 와 sqlTemplates 불일치");
        return s;
    }

    private static List<Map<String, Object>> q(Store st, Unit u, String key, Map<String, Object> b) throws SQLException, InterruptedException {
        return st.query(u.label(), key, sql(u, key), b);
    }

    private static int upd(Store st, Unit u, String key, Map<String, Object> b) throws SQLException, InterruptedException {
        return st.update(u.label(), key, sql(u, key), b);
    }

    static Object bindValue(DbJobAdapter.Param p, Map<String, Object> binds) {
        Object v = p.value();
        if (v instanceof String && ((String) v).startsWith("$")) {
            String s = (String) v;
            if (!binds.containsKey(s)) throw new IllegalArgumentException("SQL 바인딩 값 없음: " + s);
            return binds.get(s);
        }
        return v;
    }

    /** SchemaDb 기반 실제 Store. 파라미터 형: string·bytes·timestamp(Instant, UTC). */
    static final class JdbcStore implements Store {
        private final SchemaDb db;

        JdbcStore(SchemaDb db) { this.db = db; }

        @Override public List<Map<String, Object>> query(String label, String key, DbJobAdapter.Sql sql, Map<String, Object> binds) throws SQLException, InterruptedException {
            try (Connection c = db.connect(); PreparedStatement ps = c.prepareStatement(sql.text())) {
                bind(ps, sql, binds);
                try (ResultSet rs = ps.executeQuery()) { return rows(rs); }
            }
        }

        @Override public int update(String label, String key, DbJobAdapter.Sql sql, Map<String, Object> binds) throws SQLException, InterruptedException {
            try (Connection c = db.connect(); PreparedStatement ps = c.prepareStatement(sql.text())) {
                bind(ps, sql, binds);
                return ps.executeUpdate();
            }
        }

        @Override public void probe(String table) throws SQLException, InterruptedException {
            try (Connection c = db.connect(); PreparedStatement ps = c.prepareStatement("SELECT 1 FROM " + table + " WHERE 1 = 0"); ResultSet rs = ps.executeQuery()) {
                rs.next();
            }
        }

        @Override public long count(String table) throws SQLException, InterruptedException {
            return db.count("SELECT COUNT(*) FROM " + table);
        }

        private static void bind(PreparedStatement ps, DbJobAdapter.Sql sql, Map<String, Object> binds) throws SQLException {
            int i = 1;
            for (DbJobAdapter.Param p : sql.params()) {
                Object v = bindValue(p, binds);
                switch (p.type()) {
                    case "bytes":
                        if (v == null) ps.setNull(i, Types.BINARY);
                        else ps.setBytes(i, (byte[]) v);
                        break;
                    case "timestamp":
                        if (v == null) ps.setNull(i, Types.TIMESTAMP);
                        else ps.setTimestamp(i, Timestamp.from((Instant) v));
                        break;
                    default:
                        if (v == null) ps.setNull(i, Types.VARCHAR);
                        else ps.setString(i, String.valueOf(v));
                }
                i++;
            }
        }

        private static List<Map<String, Object>> rows(ResultSet rs) throws SQLException {
            List<Map<String, Object>> out = new ArrayList<>();
            ResultSetMetaData md = rs.getMetaData();
            while (rs.next()) {
                Map<String, Object> row = new LinkedHashMap<>();
                for (int k = 1; k <= md.getColumnCount(); k++) row.put(md.getColumnLabel(k), rs.getObject(k));
                out.add(row);
            }
            return out;
        }
    }

    /** docker CLI 기반 실제 Ops(BatchLauncher.dockerBinary). */
    static final class DockerOps implements Ops {
        @Override public void run(List<String> cmd) throws IOException, InterruptedException {
            Process p = new ProcessBuilder(cmd).redirectErrorStream(true).start();
            BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
            if (!p.waitFor(180, TimeUnit.SECONDS)) {
                p.destroyForcibly();
                throw new IOException("compose run -d 180초 초과: " + BatchLauncher.redact(out.joinTail()));
            }
            if (p.exitValue() != 0) throw new IOException("compose run -d exit " + p.exitValue() + ": " + BatchLauncher.redact(out.joinTail()));
        }

        @Override public String state(String name) {
            String s = exec(30, BatchLauncher.dockerBinary(), "inspect", "-f", "{{.State.Status}}/{{.State.ExitCode}}", name);
            return s == null || J8.isBlank(s) || s.contains("No such") ? "missing/-1" : s.trim();
        }

        @Override public void stop(String name) throws IOException {
            String s = exec(40, BatchLauncher.dockerBinary(), "stop", "-t", "10", name);
            if (s == null) throw new IOException("docker stop -t 10 " + name + " 실패");
        }

        @Override public String logs(String name) {
            String s = exec(30, BatchLauncher.dockerBinary(), "logs", "--tail", String.valueOf(BatchLauncher.TAIL_LINES), name);
            return s == null ? "" : s;
        }

        @Override public String rm(String name) { return BatchLauncher.dockerRemove(name); }

        /** 출력(합친 stdout+stderr), 실패·시한 초과면 null. 인터럽트 중에도 실행하고 플래그를 되돌린다. */
        private static String exec(long seconds, String... cmd) {
            boolean interrupted = Thread.interrupted();
            try {
                Process p = new ProcessBuilder(cmd).redirectErrorStream(true).start();
                BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
                if (!p.waitFor(seconds, TimeUnit.SECONDS)) {
                    p.destroyForcibly();
                    return null;
                }
                String text = out.joinTail();
                return p.exitValue() == 0 ? text : (text.contains("No such") ? text : null);
            } catch (IOException e) {
                return null;
            } catch (InterruptedException e) {
                interrupted = true;
                return null;
            } finally {
                if (interrupted) Thread.currentThread().interrupt();
            }
        }
    }

    // ------------------------------------------------------------------ run record (G2)

    private static List<String> recordArgs(String stem, List<String> tail) {
        List<String> a = new ArrayList<>();
        a.add("dbjob:" + stem);
        a.addAll(tail);
        return a;
    }

    static void record(Rt rt, String tid, List<String> args, int exit, Instant started, Instant ended, String tail, String state) throws IOException {
        rt.trace().accept("record=" + state);
        BatchLauncher.writeRunRecord(tid, args, exit, started, ended, tail == null ? "" : tail, state);
    }

    /** 공유 SUT 경로 tid: 인스턴스 "<tid>-<n>" 의 접두. */
    static String tidOf(String instance) {
        int i = instance == null ? -1 : instance.lastIndexOf('-');
        return i > 0 && instance.substring(i + 1).matches("\\d+") ? instance.substring(0, i) : instance;
    }

    // ------------------------------------------------------------------ 트리거 단계 해석기

    private static Handle runTrigger(Rt rt, Store st, Ctx c, String tid, String instance, byte[] data, Instant parkEpoch,
                                     Map<String, Map<String, Object>> snapshot, Duration allowance, boolean forceNudge, Instant started) throws Exception {
        Unit u = c.target();
        Map<String, Object> row = null;
        Object rowKey = null;
        Map<String, Object> baseline = J8.<String, Object>mapOf();
        List<String> steps = new ArrayList<>(c.steps());
        if (forceNudge) steps.replaceAll(s -> "startup_wait".equals(s) ? "nudge" : s);   // serialized 공유 SUT 는 항상 nudge(spec §2.2)
        for (String step : steps) {
            switch (step) {
                case "await_row": {
                    Instant deadline = rt.now().plus(readyWindow(c, allowance));
                    while (true) {
                        List<Map<String, Object>> rows = q(st, u, "targetRow", binds(c, null, instance, data, parkEpoch));
                        if (!rows.isEmpty()) {
                            row = rows.get(0);
                            rowKey = first(row);
                            break;
                        }
                        if (rt.now().isAfter(deadline)) throw new DeadlineError(noRowMessage(st, c));
                        rt.sleep(POLL_MS);
                    }
                    break;
                }
                case "guard_original": {
                    if (row == null) {
                        List<Map<String, Object>> rows = q(st, u, "targetRow", binds(c, null, instance, data, parkEpoch));
                        if (rows.isEmpty()) throw new AssertionError(noRowMessage(st, c));
                        row = rows.get(0);
                        rowKey = first(row);
                    }
                    String g = guardOriginal(c.adapter().originalScheduledAt(row).orElse(null), rt.now(), OBS_WINDOW);
                    if (g != null) throw new AssertionError(c.label() + ": " + g);
                    break;
                }
                case "nudge": {
                    String g = guardTargetCron(c, rt.now());
                    if (g != null) throw new AssertionError(g);
                    int n = 0;
                    for (int attempt = 0; ; attempt++) {
                        List<Map<String, Object>> rows = q(st, u, "targetRow", binds(c, null, instance, data, parkEpoch));
                        if (!rows.isEmpty()) {
                            row = rows.get(0);
                            rowKey = first(row);
                            if ("row".equals(c.cap().completionBaseline())) baseline = new LinkedHashMap<>(row);
                        }
                        n = upd(st, u, "nudge", binds(c, rowKey, instance, data, parkEpoch));
                        if (n >= 1 || attempt >= NUDGE_RETRIES) break;
                        rt.sleep(RETRY_MS);
                    }
                    if (n < 1) {
                        throw new AssertionError("nudge 0행: " + c.label() + " — " + c.hints().get("row_state") + " 행이 아님(실행 중·상태 전이 중), "
                                + NUDGE_RETRIES + "회 재시도, 마지막 행=" + rowText(row));
                    }
                    break;
                }
                case "startup_wait":
                    baseline = null;                                           // 새 스키마: 기준선 컬럼이 모두 NULL 이던 것으로 본다(spec §2.2)
                    break;
                case "insert": {
                    int n;
                    try {
                        n = upd(st, u, "insertOneTime", binds(c, null, instance, data, parkEpoch));
                    } catch (SQLException e) {
                        if (isDuplicate(e)) throw duplicateInstance(c.id(), instance, e);
                        throw e;
                    }
                    if (n != 1) throw new AssertionError("one-time INSERT 갱신 " + n + "행: " + c.id() + "/" + instance);
                    break;
                }
                case "repark_after":
                    break;                                                     // 완료 뒤 실행(postSteps)
                default:
                    throw new AssertionError("알 수 없는 trigger step '" + step + "' (어댑터 " + c.adapter().id() + ") — DbJobEnv 해석기에 단계 구현 필요(spec §4.4)");
            }
        }
        rt.trace().accept("baseline=" + DbJobAdapter.toJson(baseline));
        return new Handle(c.stem(), c.kind(), rowKey, baseline, parkEpoch, snapshot, instance, tid, started);
    }

    private static String noRowMessage(Store st, Ctx c) {
        Map<String, String> h = c.hints();
        StringBuilder counts = new StringBuilder();
        for (String t : c.adapter().requiredTables(c.meta())) {
            String n;
            try {
                n = String.valueOf(st.count(t));
            } catch (SQLException | InterruptedException | RuntimeException e) {
                n = "?";
                if (e instanceof InterruptedException) Thread.currentThread().interrupt();
            }
            counts.append(counts.length() == 0 ? "" : ", ").append(t).append('=').append(n);
        }
        return h.get("lib_label") + " " + h.get("row_state") + " 행 미생성: id=" + c.id() + " — 서버 미기동(" + h.get("server_flag")
                + ") 또는 마스터 미선출, 행 수 " + counts;
    }

    /** 완료 폴링(500ms) + 어댑터 interpret. 완료면 postSteps(repark_after) → 사후 검사(주차 epoch 가 있을 때). */
    private static Completion awaitDone(Rt rt, Store st, Ctx c, Handle h, Duration timeout, String container) throws Exception {
        Unit u = c.target();
        Instant deadline = rt.now().plus(timeout);
        Map<String, Object> last = null;
        while (true) {
            List<Map<String, Object>> rows = q(st, u, "completionProbe", binds(c, h.rowKey(), h.instance(), null, h.parkEpoch()));
            last = rows.isEmpty() ? J8.<String, Object>mapOf() : rows.get(0);
            DbJobAdapter.Completion state = c.adapter().interpret(c.kind(), last, h.baseline());
            if (state == DbJobAdapter.Completion.DONE_OK || state == DbJobAdapter.Completion.DONE_ERR) {
                for (String step : c.steps()) {
                    if ("repark_after".equals(step) && u.sql().containsKey("parkTarget")) {
                        upd(st, u, "parkTarget", binds(c, h.rowKey(), h.instance(), null, h.parkEpoch()));   // 대상 다음 발화를 far_future 로(spec §2.5)
                    }
                }
                if (h.parkEpoch() != null) assertNoNonTarget(st, c, h);
                return new Completion(state, last);
            }
            if (state == DbJobAdapter.Completion.GONE) {
                throw new AssertionError("잡 행 소실: " + c.label() + " 마지막 행=" + rowText(last) + " — 행 삭제 또는 삭제 상태(예상 밖 정리·다른 인스턴스 처리)");
            }
            if (!rt.now().isBefore(deadline)) {
                String cs = container == null ? "n/a" : rt.ops().state(container);
                String col = c.hints().get("stuck_column");
                if (!c.recurring() && !last.isEmpty() && col != null && truthySafe(DbJobAdapter.lookup(last, col))) {
                    throw new DeadlineError(stuckMessage(c.hints(), c.id(), h.instance(), cs));
                }
                throw new DeadlineError(timeoutMessage(c.lib(), c.id(), timeout, last, cs));
            }
            rt.sleep(POLL_MS);
        }
    }

    private static boolean truthySafe(Object v) {
        try {
            return DbJobAdapter.truthy(v);
        } catch (IllegalArgumentException e) {
            return false;
        }
    }

    private static Map<String, Map<String, Object>> takeSnapshot(Store st, Ctx c, Instant epoch) throws SQLException, InterruptedException {
        Map<String, Map<String, Object>> out = new LinkedHashMap<>();
        for (Unit u : c.units()) {
            if (!u.sql().containsKey("nonTargetActivity")) continue;
            out.putAll(snapshotOf(q(st, u, "nonTargetActivity", binds(c, null, null, null, epoch)), u.label()));
        }
        return out;
    }

    private static void assertNoNonTarget(Store st, Ctx c, Handle h) throws SQLException, InterruptedException {
        for (Unit u : c.units()) {
            if (!u.sql().containsKey("nonTargetActivity")) continue;
            String v = nonTargetCheck(q(st, u, "nonTargetActivity", binds(c, null, null, null, h.parkEpoch())), h.nonTargetSnapshot(), u.label(),
                    u.adapter().hints().get("activity_name_column"));
            if (v != null) throw new AssertionError(v);
        }
    }

    // ------------------------------------------------------------------ 준비(테스트별 인스턴스)

    private static void awaitReady(Rt rt, Store st, Ctx c, String container, Instant deadline, Duration allowance) throws Exception {
        while (true) {
            String state = rt.ops().state(container);
            if (!state.startsWith("running")) {
                throw new AssertionError("인스턴스 미준비: 미충족=container(" + state + ") allowance=" + allowance.getSeconds() + "s — 컨테이너 종료(docker logs 확인)");
            }
            List<String> unmet = new ArrayList<>();
            for (Unit u : c.units()) {
                for (String t : u.adapter().requiredTables(u.meta())) {
                    try {
                        st.probe(t);
                    } catch (SQLException e) {
                        unmet.add("tables:" + t);
                    }
                }
            }
            if (unmet.isEmpty()) {
                for (Unit u : c.units()) {
                    Set<String> names = new HashSet<>();
                    try {
                        for (Map<String, Object> r : q(st, u, "recurringRows", binds(c, null, null, null, null))) names.add(String.valueOf(first(r)));
                    } catch (SQLException e) {
                        unmet.add("recurring:?(" + e.getMessage() + ")");
                        continue;
                    }
                    for (String e : u.expected()) if (!names.contains(e)) unmet.add("recurring:" + e);
                }
            }
            if (unmet.isEmpty()) break;
            if (rt.now().isAfter(deadline)) {
                boolean rows = unmet.stream().anyMatch(x -> x.startsWith("recurring:"));
                throw new DeadlineError("인스턴스 미준비: 미충족=" + String.join(",", unmet) + " allowance=" + allowance.getSeconds() + "s"
                        + (rows ? " — 서버 미기동(" + c.hints().get("server_flag") + ") 또는 마스터 미선출 가능" : ""));
            }
            rt.sleep(READY_POLL_MS);
        }
        park(rt, st, c, deadline, allowance);
    }

    /** 비대상 recurring 주차(모든 주차 단위) — 연속 2회 unparkedCount 0 까지. */
    private static void park(Rt rt, Store st, Ctx c, Instant deadline, Duration allowance) {
        List<Throwable> parkErrors = new ArrayList<>();
        Runnable park = () -> {
            for (Unit u : c.units()) {
                try {
                    upd(st, u, "park", binds(c, null, null, null, null));
                } catch (SQLException e) {
                    parkErrors.add(e);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                }
            }
        };
        IntSupplier count = () -> {
            long total = 0;
            for (Unit u : c.units()) {
                try {
                    List<Map<String, Object>> rows = q(st, u, "unparkedCount", binds(c, null, null, null, null));
                    total += rows.isEmpty() ? 0 : number(first(rows.get(0)));
                } catch (SQLException e) {
                    throw new IllegalStateException(e);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    throw new IllegalStateException(e);
                }
            }
            return (int) Math.min(total, Integer.MAX_VALUE);
        };
        Runnable sleep = () -> {
            try {
                rt.sleep(RETRY_MS);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new AssertionError("주차 대기 인터럽트", e);
            }
        };
        try {
            parkUntilConverged(park, count, rt.clock(), deadline.toEpochMilli(), sleep);
        } catch (AssertionError e) {
            if (e.getCause() instanceof InterruptedException) throw e;
            DeadlineError d = new DeadlineError(e.getMessage() + " allowance=" + allowance.getSeconds() + "s");
            for (Throwable t : parkErrors.subList(Math.max(0, parkErrors.size() - 3), parkErrors.size())) d.addSuppressed(t);
            throw d;
        }
    }

    // ------------------------------------------------------------------ 테스트별 인스턴스 (spec §3.3)

    static List<String> startCommand(String tid, Ctx c, String containerJdbcUrl, List<String> extraArgs) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        cmd.remove("--rm");                                                    // 장기 실행: close 가 stop/rm 한다
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(J8.listOf("-d", "--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC",
                "-e", "JAVA_TOOL_OPTIONS=" + jacoco, System.getProperty("test.dbjob.service", "dbjob")));
        List<String> app = new ArrayList<>();
        app.add("--spring.datasource.url=" + containerJdbcUrl);
        for (Object o : MiniJson.list(MiniJson.map(c.entry().get("trigger")).get("overrides"))) app.add(MiniJson.str(o));
        for (String e : extraArgs) {                                           // 같은 옵션 키는 테스트 값이 이긴다
            String key = optionKey(e);
            if (key != null) app.removeIf(a -> key.equals(optionKey(a)));
            app.add(e);
        }
        cmd.addAll(app);
        return cmd;
    }

    static String optionKey(String arg) {
        int eq = arg == null ? -1 : arg.indexOf('=');
        return arg != null && arg.startsWith("--") && eq > 2 ? arg.substring(0, eq + 1) : null;
    }

    static Instance startInstance(String tid, String stem, TestSchema s, List<String> extraArgs, Duration allowance) throws Exception {
        return start(REAL, new JdbcStore(s.db()), context(stem), tid, s.containerJdbcUrl(), extraArgs, allowance);
    }

    /** 순서(spec §3.3): 동거 가드(걸리면 기동하지 않음) → compose run -d → run record STARTED → 준비(running·테이블·recurring 행) → 주차 수렴 → 스냅샷. */
    static Instance start(Rt rt, Store st, Ctx c, String tid, String containerJdbcUrl, List<String> extraArgs, Duration allowance) throws Exception {
        Duration eff = effectiveAllowance(allowance);
        Duration window = readyWindow(c, eff);
        String g = guardViolation(rawCoexisting(c), rt.now(), window);
        if (g != null) throw new AssertionError(g);
        for (String w : c.warnings()) System.out.println("bbtg DbJobEnv 경고: " + w);
        List<String> cmd = startCommand(tid, c, containerJdbcUrl, extraArgs);
        Instance inst = new Instance(rt, st, c, tid, cmd, rt.now(), eff);
        try {
            rt.trace().accept("docker=run");
            rt.ops().run(cmd);
        } catch (IOException | InterruptedException | RuntimeException e) {
            String rm = rt.ops().rm(inst.name);                               // 반쯤 만든 컨테이너 정리
            if (rm != null) e.addSuppressed(new IOException(rm));
            inst.closed = true;
            throw e;
        }
        try {
            record(rt, tid, recordArgs(c.stem(), cmd), -1, inst.started, inst.started, "", "STARTED");
            awaitReady(rt, st, c, inst.name, inst.started.plus(window), eff);
            inst.parkEpoch = rt.now();
            rt.trace().accept("park_epoch=" + inst.parkEpoch);
            inst.snapshot = takeSnapshot(st, c, inst.parkEpoch);
        } catch (Throwable failure) {
            if (failure instanceof DeadlineError) inst.timedOut = true;
            try {
                inst.close();
            } catch (RuntimeException | Error cleanup) {
                failure.addSuppressed(cleanup);
            }
            throw failure;
        }
        return inst;
    }

    private static List<Map<String, Object>> rawCoexisting(Ctx c) {
        List<Map<String, Object>> out = new ArrayList<>();
        for (Object o : MiniJson.list(c.entry().get("coexisting"))) out.add(MiniJson.map(o));
        return out;
    }

    /** 테스트별 DB 경로 인스턴스(원래 entrypoint). close 는 멱등: docker stop -t 10 → 로그 tail → rm → run record. */
    static final class Instance implements AutoCloseable {
        private final Rt rt;
        private final Store store;
        private final Ctx ctx;
        private final String tid, name;
        private final List<String> cmd;
        private final Instant started;
        private final Duration allowance;
        private Instant parkEpoch;
        private Map<String, Map<String, Object>> snapshot = J8.<String, Map<String, Object>>mapOf();
        private boolean timedOut, closed;
        private int seq;

        private Instance(Rt rt, Store store, Ctx ctx, String tid, List<String> cmd, Instant started, Duration allowance) {
            this.rt = rt;
            this.store = store;
            this.ctx = ctx;
            this.tid = tid;
            this.name = BatchLauncher.containerName(tid);
            this.cmd = cmd;
            this.started = started;
            this.allowance = allowance;
        }

        String containerName() { return name; }

        Handle trigger() throws Exception { return trigger(null); }

        /** one-time 이면 인스턴스 "<tid>-<n>" 행을 data 로 넣는다(void 데이터는 null). recurring 은 data 를 쓰지 않는다. */
        synchronized Handle trigger(byte[] data) throws Exception {
            String instance = ctx.recurring() ? ctx.meta().instanceRecurring() : tid + "-" + (++seq);
            try {
                return runTrigger(rt, store, ctx, tid, instance, data, parkEpoch, snapshot, allowance, false, started);
            } catch (DeadlineError e) {
                timedOut = true;
                throw e;
            }
        }

        Completion awaitCompletion(Handle h, Duration timeout) throws Exception {
            try {
                return awaitDone(rt, store, ctx, h, timeout, name);
            } catch (DeadlineError e) {
                timedOut = true;
                throw e;
            }
        }

        @Override public synchronized void close() {
            if (closed) return;
            closed = true;
            boolean interrupted = Thread.interrupted();
            List<Throwable> problems = new ArrayList<>();
            try {
                String before = rt.ops().state(name);
                try {
                    rt.trace().accept("docker=stop");
                    rt.ops().stop(name);
                } catch (IOException | InterruptedException | RuntimeException e) {
                    problems.add(e);
                }
                String after = rt.ops().state(name);
                rt.trace().accept("docker=logs");
                String tail = rt.ops().logs(name);
                rt.trace().accept("docker=rm");
                String rm = rt.ops().rm(name);
                if (rm != null) problems.add(new IOException(rm));
                String state = timedOut ? "TIMEOUT" : before.startsWith("running") ? "STOPPED" : "EXITED";
                try {
                    record(rt, tid, recordArgs(ctx.stem(), cmd), exitCode(after), started, rt.now(), tail, state);
                } catch (IOException | RuntimeException e) {
                    problems.add(e);
                }
            } finally {
                if (interrupted) Thread.currentThread().interrupt();
            }
            if (!problems.isEmpty()) {
                AssertionError e = new AssertionError("인스턴스 정리 실패 " + problems.size() + "건 (" + name + "): " + BatchLauncher.redact(String.valueOf(problems.get(0))));
                for (Throwable t : problems) e.addSuppressed(t);
                throw e;
            }
        }
    }

    private static int exitCode(String state) {
        int i = state == null ? -1 : state.lastIndexOf('/');
        try {
            return i < 0 ? -1 : Integer.parseInt(state.substring(i + 1).trim());
        } catch (NumberFormatException e) {
            return -1;
        }
    }

    // ------------------------------------------------------------------ 공유 SUT 경로 (spec §3.2·§3.4)

    static SchemaDb sharedDb() {
        String url = System.getProperty("test.dbjob.shared.db-url");
        if (url == null || J8.isBlank(url)) throw new AssertionError("test.dbjob.shared.db-url 없음 — run-dbjob-tests 로 실행(공유 SUT 모드)");
        return new SchemaDb(url, System.getProperty("test.db.user"), System.getProperty("test.db.password", System.getenv("BBTG_DB_PASSWORD")));
    }

    static Handle insertOneTime(SchemaDb db, String stem, String instance, byte[] data) throws Exception {
        return sharedInsert(REAL, new JdbcStore(db), context(stem), instance, data);
    }

    static Handle sharedInsert(Rt rt, Store st, Ctx c, String instance, byte[] data) throws Exception {
        if (c.recurring()) throw new AssertionError("insertOneTime 은 one-time 진입점 전용: " + c.label());
        Instant started = rt.now();
        String tid = tidOf(instance);
        Handle h = runTrigger(rt, st, c, tid, instance, data, null, J8.<String, Map<String, Object>>mapOf(), effectiveAllowance(Duration.ZERO), false, started);
        record(rt, tid, recordArgs(c.stem(), J8.listOf("insertOneTime", instance)), -1, started, started, "", "STARTED");
        return h;
    }

    static Handle nudge(SchemaDb db, String stem) throws Exception {
        return sharedNudge(REAL, new JdbcStore(db), context(stem));
    }

    static Handle sharedNudge(Rt rt, Store st, Ctx c) throws Exception {
        if (!c.recurring()) throw new AssertionError("nudge 는 recurring 진입점 전용: " + c.label());
        Instant started = rt.now();
        String tid = BatchLauncher.nextTid();
        Handle h = runTrigger(rt, st, c, tid, c.meta().instanceRecurring(), null, null, J8.<String, Map<String, Object>>mapOf(), effectiveAllowance(Duration.ZERO), true, started);
        record(rt, tid, recordArgs(c.stem(), J8.listOf("nudge")), -1, started, started, "", "STARTED");
        return h;
    }

    static Completion awaitCompletion(SchemaDb db, Handle h, Duration timeout) throws Exception {
        return sharedAwait(REAL, new JdbcStore(db), context(h.stem()), h, timeout);
    }

    static Completion sharedAwait(Rt rt, Store st, Ctx c, Handle h, Duration timeout) throws Exception {
        List<String> args = recordArgs(c.stem(), h.instance() == null || c.recurring() ? J8.listOf("nudge") : J8.listOf("insertOneTime", h.instance()));
        try {
            Completion done = awaitDone(rt, st, c, h, timeout, System.getProperty("test.dbjob.shared.container"));
            record(rt, h.tid(), args, -1, h.started(), rt.now(), "", "STOPPED");
            return done;
        } catch (DeadlineError e) {
            try { record(rt, h.tid(), args, -1, h.started(), rt.now(), e.getMessage(), "TIMEOUT"); } catch (IOException | RuntimeException f) { e.addSuppressed(f); }
            throw e;
        } catch (Exception | Error e) {                                       // 어떤 실패든 종단 기록을 남긴다(STARTED 로 남지 않게)
            try { record(rt, h.tid(), args, -1, h.started(), rt.now(), String.valueOf(e.getMessage()), "STOPPED"); } catch (IOException | RuntimeException f) { e.addSuppressed(f); }
            throw e;
        }
    }

    /** one-time 행 정리(어댑터 cleanupOneTime — 실행 중이 아닌 행만). recurring 핸들은 no-op. */
    static void cleanup(SchemaDb db, Handle h) throws Exception {
        cleanup(new JdbcStore(db), context(h.stem()), h);
    }

    static void cleanup(Store st, Ctx c, Handle h) throws Exception {
        if (c.recurring() || !c.target().sql().containsKey("cleanupOneTime")) return;
        upd(st, c.target(), "cleanupOneTime", binds(c, h.rowKey(), h.instance(), null, null));
    }

    static void assertNoNonTargetActivity(SchemaDb db, Handle h) throws Exception {
        if (h.parkEpoch() == null) throw new AssertionError("공유 경로 사후 검사는 실행기 게이트 소유 — 이 핸들(" + h.stem() + ")에는 주차 epoch 가 없다");
        assertNoNonTarget(new JdbcStore(db), context(h.stem()), h);
    }

    // ------------------------------------------------------------------ 주입 폴백 (spec §2.3)

    static InvokeLauncher.Result invoke(String tid, String stem, TestSchema s, String dataJson, Duration timeout) throws Exception {
        InvokeLauncher.Spec spec = invokeSpec(context(stem), tid, s.containerJdbcUrl(), dataJson, timeout, REAL.now());
        return InvokeLauncher.launch(tid, spec, J8.<String>listOf(), timeout);
    }

    /** 주입 명세: 동거 가드(기동 전, C-I11) → dbjob-isolated 서비스, sources = BbtgOverrideConfig + 어댑터 hints inject_runner, block-only, 결과 접두 "<lib>:". */
    static InvokeLauncher.Spec invokeSpec(Ctx c, String tid, String containerJdbcUrl, String dataJson, Duration timeout, Instant now) {
        if (!c.cap().supportsInject()) throw new AssertionError("주입 불가: " + c.label() + " — 어댑터 capabilities.supports_inject=false");
        Duration eff = effectiveAllowance(Duration.ZERO);
        String g = guardViolation(rawCoexisting(c), now, readyWindow(c, eff));
        if (g != null) throw new AssertionError(g);
        long runnerMs = Math.max(5_000, timeout.toMillis() - Math.max(eff.toMillis(), 30_000));
        List<String> common = new ArrayList<>();
        common.add("--spring.datasource.url=" + containerJdbcUrl);
        for (Object o : MiniJson.list(MiniJson.map(c.entry().get("trigger")).get("overrides"))) common.add(MiniJson.str(o));
        List<String> target = J8.listOf("--bbtg.invoke.mode=block-only", "--bbtg.dbjob.task=" + c.id(), "--bbtg.dbjob.instance=" + tid + "-1",
                "--bbtg.dbjob.data-b64=" + Base64.getEncoder().encodeToString(json(dataJson)), "--bbtg.dbjob.timeout-ms=" + runnerMs,
                "--bbtg.dbjob.far-future=" + c.meta().farFuture());
        String runner = c.hints().get("inject_runner");
        if (runner == null || J8.isBlank(runner)) throw new AssertionError("주입 러너 미지정: 어댑터 " + c.adapter().id() + " hints 에 inject_runner 없음");
        String sources = OVERRIDE_PKG + "BbtgOverrideConfig," + OVERRIDE_PKG + runner;
        return new InvokeLauncher.Spec(System.getProperty("test.dbjob.inject-service", "dbjob-isolated"), sources, target, common, c.lib() + ":");
    }

    // ------------------------------------------------------------------ 잡 완료 대기 헬퍼 (spec §6.4)

    static void awaitJobsDone(SchemaDb db, String stem, String signatureContains, Duration timeout) throws Exception {
        Ctx c = context(stem);
        Store st = new JdbcStore(db);
        Instant deadline = REAL.now().plus(timeout);
        Map<String, Object> b = binds(c, null, null, null, null);
        b.put("$sig", "%" + signatureContains + "%");
        while (true) {
            List<Map<String, Object>> rows = q(st, c.target(), "drainProbe", b);
            if ("DONE".equals(drainVerdict(c.adapter(), c.kind(), rows))) return;
            if (!REAL.now().isBefore(deadline)) throw new AssertionError(drainTimeoutMessage(c.hints(), signatureContains, rows));
            Thread.sleep(POLL_MS);
        }
    }

    // ------------------------------------------------------------------ selftest 진입점

    private static final class Custom implements Serializable {
        private static final long serialVersionUID = 1L;
    }

    /** --dry-run <bm> [allowanceSec] | --dry-run-start <bm> <tid> <url> [extra…] | --dry-run-invoke <bm> [now] | --park-seq <counts…>
     *  | --park-seq-deadline <counts…> | --interpret <adapter> <row> <baseline> | --interpret-onetime <adapter> <row> | --guard <now> <bm> [allowanceSec]
     *  | --guard-original <now> <scheduledAt> | --timeout-msg <lib> <id> <sec> <row> <state> | --record-seq <events…> | --record-files <tid>
     *  | --dup <sqlstate> <errorCode> <task> <instance> | --stuck <adapter> <task> <instance> <state> | --nta <id> <count> | --nta-snapshot <before> <after> [nameColumn]
     *  | --javaserial <text> | --javaserial-custom | --javaserial-custom-element | --json <literal>
     *  | --data <bm> <json> <text> | --data-enc <encoding> <json> <text> | --dump-template <adapter> <key> [--bm f] [--keep a,b]
     *  | --drain <adapter> <rows> | --drain-timeout <adapter> <sig> <rows> | --simulate <bm> <scenario>. 실패는 stderr + exit 1. */
    public static void main(String[] a) throws Exception {
        PrintStream out = new PrintStream(new FileOutputStream(FileDescriptor.out), true, "UTF-8");
        PrintStream err = new PrintStream(new FileOutputStream(FileDescriptor.err), true, "UTF-8");
        try {
            int rc = dispatch(a, out, err);
            out.flush();
            err.flush();
            System.exit(rc);
        } catch (AssertionError | IllegalArgumentException | IllegalStateException e) {
            out.flush();
            err.println(e.getMessage());
            err.flush();
            System.exit(1);
        }
    }

    private static int dispatch(String[] a, PrintStream out, PrintStream err) throws Exception {
        String mode = a.length == 0 ? "" : a[0];
        switch (mode) {
            case "--dry-run": {
                Path bm = Paths.get(a[1]);
                Ctx c = context(stemOf(bm), load(bm), bm.toAbsolutePath().getParent());
                Duration allowance = effectiveAllowance(Duration.ofSeconds(a.length > 2 ? Long.parseLong(a[2]) : 0));
                out.println("adapter=" + c.adapter().getClass().getSimpleName());
                out.println("stem=" + c.stem());
                out.println("kind=" + c.kind());
                out.println("schedule=" + c.effective());
                for (String s : c.steps()) out.println("trigger_step=" + s);
                out.println("post_step=await_completion");
                out.println("post_step=non_target_activity");
                out.println("ready_deadline_s=" + readyWindow(c, allowance).getSeconds());
                for (int i = 0; i < c.units().size(); i++) {
                    Unit u = c.units().get(i);
                    String prefix = i == 0 ? "sql." : "unit" + i + ".sql.";
                    out.println("park_unit=" + u.label() + " keep=" + DbJobAdapter.toJson(u.keep()) + " expect=" + DbJobAdapter.toJson(u.expected()));
                    for (Map.Entry<String, DbJobAdapter.Sql> e : new TreeMap<>(u.sql()).entrySet()) out.println(prefix + e.getKey() + "=" + e.getValue().text());
                }
                for (String w : c.warnings()) out.println("warning=" + w);
                return 0;
            }
            case "--dry-run-start": {
                Path bm = Paths.get(a[1]);
                Ctx c = context(stemOf(bm), load(bm), bm.toAbsolutePath().getParent());
                for (String t : startCommand(a[2], c, a[3], Arrays.asList(a).subList(4, a.length))) out.println(t);
                return 0;
            }
            case "--dry-run-invoke": {
                Path bm = Paths.get(a[1]);
                Ctx c = context(stemOf(bm), load(bm), bm.toAbsolutePath().getParent());
                String tid = "T0000000000010001";
                String template = MiniJson.str(MiniJson.map(c.entry().get("isolation")).get("schema_template"));
                String url = "jdbc:mysql://db:3306/" + (template == null ? tid : template.replace("${TID}", tid));
                Instant now = a.length > 2 ? Instant.parse(a[2]) : Instant.parse("2026-01-01T12:00:00Z");
                InvokeLauncher.Spec spec = invokeSpec(c, tid, url, "{\"mailId\":\"m1\"}", Duration.ofSeconds(90), now);
                for (String t : InvokeLauncher.buildCommand(tid, spec, J8.<String>listOf())) out.println(t);
                return 0;
            }
            case "--park-seq":
            case "--park-seq-deadline": {
                List<String> seq = Arrays.asList(a).subList(1, a.length);
                long[] clock = {0};
                int[] i = {0};
                IntSupplier count = () -> {
                    String v = seq.get(Math.min(i[0]++, seq.size() - 1));
                    if ("E".equals(v)) throw new IllegalStateException("fake SQL 오류");
                    return Integer.parseInt(v);
                };
                long deadline = "--park-seq".equals(mode) ? Long.MAX_VALUE : 2_500;
                out.println("executed=" + parkUntilConverged(() -> { }, count, () -> clock[0], deadline, () -> clock[0] += RETRY_MS));
                return 0;
            }
            case "--interpret":
            case "--interpret-onetime": {
                DbJobAdapter ad = newAdapter(a[1]);
                String want = "--interpret".equals(mode) ? "recurring" : "onetime";
                String kind = null;
                for (String k : ad.triggerKinds()) if (kind == null && want.equals(ad.capabilities(k).schedule())) kind = k;
                Map<String, Object> base = "--interpret".equals(mode) ? MiniJson.parse(a[3]) : null;
                out.println(ad.interpret(kind, MiniJson.parse(a[2]), base));
                return 0;
            }
            case "--guard": {
                Path bm = Paths.get(a[2]);
                Ctx c = context(stemOf(bm), load(bm), bm.toAbsolutePath().getParent());
                Duration allowance = effectiveAllowance(Duration.ofSeconds(a.length > 3 ? Long.parseLong(a[3]) : 0));
                String g = guardViolation(rawCoexisting(c), Instant.parse(a[1]), readyWindow(c, allowance));
                if (g != null) throw new AssertionError(g);
                out.println("guard=ok");
                return 0;
            }
            case "--guard-original": {
                String g = guardOriginal(Instant.parse(a[2]), Instant.parse(a[1]), OBS_WINDOW);
                if (g != null) throw new AssertionError(g);
                out.println("guard=ok");
                return 0;
            }
            case "--timeout-msg":
                out.println(timeoutMessage(a[1], a[2], Duration.ofSeconds(Long.parseLong(a[3])), MiniJson.parse(a[4]), a[5]));
                return 0;
            case "--record-seq": {
                String tid = "T0000000000099001";
                Instant t0 = Instant.now();
                for (String ev : Arrays.asList(a).subList(1, a.length)) {
                    String state;
                    switch (ev) {
                        case "start": state = "STARTED"; break;
                        case "stop": state = "STOPPED"; break;
                        case "exited": state = "EXITED"; break;
                        case "timeout": state = "TIMEOUT"; break;
                        default: throw new IllegalArgumentException("알 수 없는 사건: " + ev);
                    }
                    record(REAL, tid, J8.listOf("dbjob:seq"), -1, t0, Instant.now(), "", state);
                    out.println(MiniJson.str(MiniJson.parse(J8.readString(runDir().resolve(tid + ".json"))).get("state")));
                }
                return 0;
            }
            case "--record-files": {
                Instant t0 = Instant.now();
                for (String s : J8.listOf("STARTED", "STOPPED", "STARTED", "STOPPED")) record(REAL, a[1], J8.listOf("dbjob:files"), -1, t0, Instant.now(), "", s);
                try (Stream<Path> files = Files.list(runDir())) {
                    out.println(files.filter(p -> p.getFileName().toString().startsWith(a[1])).count());
                }
                return 0;
            }
            case "--dup": {
                SQLException e = new SQLException("Duplicate entry", a[1], Integer.parseInt(a[2]));
                out.println(isDuplicate(e) ? duplicateInstance(a[3], a[4], e).getMessage() : "not-duplicate");
                return 0;
            }
            case "--stuck":
                throw new AssertionError(stuckMessage(newAdapter(a[1]).hints(), a[2], a[3], a[4]));
            case "--nta": {
                List<Map<String, Object>> rows = new ArrayList<>();                 // 주차 뒤 생긴 <count> 개 행(스냅샷 비어 있음)
                for (int i = 0; i < Integer.parseInt(a[2]); i++) {
                    Map<String, Object> row = new LinkedHashMap<>();
                    row.put("id", "r" + i);
                    row.put("name", a[1]);
                    rows.add(row);
                }
                String v = nonTargetCheck(rows, J8.<String, Map<String, Object>>mapOf(), "x", "name");
                if (v != null) throw new AssertionError(v);
                out.println("nta=ok");
                return 0;
            }
            case "--nta-shared-handle":                                        // 공유 경로 핸들(주차 epoch 없음)
                assertNoNonTargetActivity(null, new Handle(a[1], null, null, J8.<String, Object>mapOf(), null, J8.<String, Map<String, Object>>mapOf(), a[1] + "-1", a[1], Instant.now()));
                return 0;
            case "--nta-snapshot": {
                String v = nonTargetCheck(rowsOf(a[2]), snapshotOf(rowsOf(a[1]), "x"), "x", a.length > 3 ? a[3] : null);
                if (v != null) throw new AssertionError(v);
                out.println("nta=ok");
                return 0;
            }
            case "--javaserial": {
                try (ObjectInputStream in = new ObjectInputStream(new java.io.ByteArrayInputStream(JavaSerial.of(a[1])))) {
                    out.println(in.readObject());
                }
                return 0;
            }
            case "--javaserial-custom":
                JavaSerial.of(new Custom());
                return 0;
            case "--javaserial-custom-element":
                JavaSerial.of(new ArrayList<>(J8.listOf(new Custom())));
                return 0;
            case "--data-enc":
            case "--data": {
                byte[] d = "--data".equals(a[0])
                        ? dataFor(MiniJson.str(MiniJson.map(load(Paths.get(a[1])).get("data")).get("encoding")), a[2], a[3])
                        : dataFor(a[1], a[2], a[3]);
                if (d == null) {
                    out.println("null");
                } else if (d.length > 1 && (d[0] & 0xff) == 0xac && (d[1] & 0xff) == 0xed) {
                    try (ObjectInputStream in = new ObjectInputStream(new java.io.ByteArrayInputStream(d))) {
                        out.println("java:" + in.readObject());
                    }
                } else {
                    StringBuilder hex = new StringBuilder("json:");
                    for (byte b : d) hex.append(String.format("%02x", b));
                    out.println(hex);
                }
                return 0;
            }
            case "--json": {
                StringBuilder hex = new StringBuilder();
                for (byte b : json(a[1])) hex.append(String.format("%02x", b));
                out.println(hex);
                return 0;
            }
            case "--dump-template": {
                DbJobAdapter ad = newAdapter(a[1]);
                DbJobAdapter.Meta meta = symbolicMeta();
                List<String> keep = J8.listOf();
                for (int i = 3; i + 1 < a.length; i += 2) {
                    if ("--bm".equals(a[i])) meta = DbJobAdapter.metaFrom(MiniJson.map(load(Paths.get(a[i + 1])).get("meta")));
                    if ("--keep".equals(a[i])) keep = Arrays.asList(a[i + 1].split(","));
                }
                DbJobAdapter.Sql s = ad.sqlTemplates(meta, keep).get(a[2]);
                if (s == null) throw new AssertionError("템플릿 키 없음: " + a[2]);
                out.println(s.text());
                return 0;
            }
            case "--drain":
                out.println(drainVerdict(newAdapter(a[1]), firstKind(newAdapter(a[1])), rowsOf(a[2])));
                return 0;
            case "--drain-timeout":
                throw new AssertionError(drainTimeoutMessage(newAdapter(a[1]).hints(), a[2], rowsOf(a[3])));
            case "--simulate":
                return simulate(Paths.get(a[1]), MiniJson.parse(J8.readString(Paths.get(a[2]), StandardCharsets.UTF_8)), out, err);
            default:
                err.println("사용법: DbJobEnv --dry-run <batch-map.json> | … (main 주석 참고)");
                return 2;
        }
    }

    private static String stemOf(Path bm) {
        String n = bm.getFileName().toString();
        return n.endsWith(".json") ? n.substring(0, n.length() - 5) : n;
    }

    private static Path runDir() { return Paths.get(System.getProperty("test.batch.run-dir", ".")); }

    private static String firstKind(DbJobAdapter ad) { return ad.triggerKinds().get(0); }

    private static List<Map<String, Object>> rowsOf(String jsonArray) {
        List<Map<String, Object>> rows = new ArrayList<>();
        for (Object o : MiniJson.list(MiniJson.parse("{\"v\":" + jsonArray + "}").get("v"))) rows.add(new LinkedHashMap<>(MiniJson.map(o)));
        return rows;
    }

    /** 테이블·상태 자리를 기호로 둔 meta(--dump-template 기본). 시각 리터럴은 전역 기본값(far_past 2000, far_future 2099).
     *  instance_recurring 기호는 checkTables 토큰 규칙(^[A-Za-z0-9_]+$)을 지키는 INSTANCE_RECURRING 이다. */
    private static DbJobAdapter.Meta symbolicMeta() {
        Map<String, String> tables = new HashMap<String, String>() {
            @Override public String get(Object k) { return "t_" + k; }
        };
        Map<String, String> states = new HashMap<String, String>() {
            @Override public String get(Object k) { return "{states." + k + "}"; }
        };
        return new DbJobAdapter.Meta(tables, states, "INSTANCE_RECURRING", "TIMESTAMP '2000-01-01 00:00:00'", "TIMESTAMP '2099-01-01 00:00:00'",
                1, new HashMap<>());
    }

    // ------------------------------------------------------------------ --simulate (가짜 Store/Ops/시계)

    /** 시나리오 JSON: mode(instance|shared-insert|shared-nudge), now, allowance_s, timeout_s, instance, data_text, cleanup, close_twice,
     *  state[](docker 상태 순서), missing_tables[], q{키 또는 어댑터.키: [행 목록…]}, u{키: [갱신 수…]}, e{키: SQLState}. 응답 목록은 차례로 쓰고 끝나면 마지막을 반복한다. */
    private static int simulate(Path bm, Map<String, Object> scn, PrintStream out, PrintStream err) throws Exception {
        Ctx c = context(stemOf(bm), load(bm), bm.toAbsolutePath().getParent());
        AtomicLong clock = new AtomicLong(Instant.parse(MiniJson.str(scn.getOrDefault("now", "2026-01-01T12:00:00Z"))).toEpochMilli());
        List<String> trace = new ArrayList<>();
        List<Object> states = MiniJson.list(scn.get("state"));
        int[] si = {0};
        Ops ops = new Ops() {
            @Override public void run(List<String> cmd) { }
            @Override public String state(String name) {
                return states.isEmpty() ? "running/0" : MiniJson.str(states.get(Math.min(si[0]++, states.size() - 1)));
            }
            @Override public void stop(String name) { }
            @Override public String logs(String name) { return "fake log"; }
            @Override public String rm(String name) { return null; }
        };
        Rt rt = new Rt(clock::get, ms -> clock.addAndGet(ms), ops, trace::add);
        Store st = new FakeStore(scn, trace);
        String tid = "T0000000000010001";
        Duration timeout = Duration.ofSeconds(number(scn.getOrDefault("timeout_s", 30L)));
        String dataText = MiniJson.str(scn.get("data_text"));
        byte[] data = dataText == null ? null : json(dataText);
        String mode = MiniJson.str(scn.getOrDefault("mode", "instance"));
        String result = null;
        Throwable failure = null;
        try {
            if ("instance".equals(mode)) {
                Instance inst = start(rt, st, c, tid, "jdbc:mysql://db:3306/sim_" + tid, J8.<String>listOf(), Duration.ofSeconds(number(scn.getOrDefault("allowance_s", 40L))));
                try {
                    Handle h = inst.trigger(data);
                    result = "result=" + inst.awaitCompletion(h, timeout).state();
                    if (Boolean.TRUE.equals(scn.get("cleanup"))) cleanup(st, c, h);
                } finally {
                    try {
                        inst.close();
                        if (Boolean.TRUE.equals(scn.get("close_twice"))) inst.close();
                    } catch (RuntimeException | Error e) {
                        if (failure == null) failure = e;
                    }
                }
            } else {
                Handle h = "shared-nudge".equals(mode) ? sharedNudge(rt, st, c) : sharedInsert(rt, st, c, MiniJson.str(scn.get("instance")), data);
                try {
                    result = "result=" + sharedAwait(rt, st, c, h, timeout).state();
                } finally {
                    if (Boolean.TRUE.equals(scn.get("cleanup"))) cleanup(st, c, h);
                }
            }
        } catch (AssertionError | Exception e) {
            failure = e;
        }
        for (String line : trace) out.println(line);
        if (failure != null) {
            err.println(failure.getMessage());
            return 1;
        }
        out.println(result);
        return 0;
    }

    private static final class FakeStore implements Store {
        private final Map<String, Object> q, u, e;
        private final Set<String> missing = new HashSet<>();
        private final Map<String, Integer> idx = new HashMap<>();
        private final List<String> trace;

        FakeStore(Map<String, Object> scn, List<String> trace) {
            this.q = MiniJson.map(scn.get("q"));
            this.u = MiniJson.map(scn.get("u"));
            this.e = MiniJson.map(scn.get("e"));
            for (Object o : MiniJson.list(scn.get("missing_tables"))) missing.add(MiniJson.str(o));
            this.trace = trace;
        }

        private Object next(String kind, Map<String, Object> m, String label, String key) {
            String k = m.containsKey(label + "." + key) ? label + "." + key : key;
            List<Object> seq = MiniJson.list(m.get(k));
            if (seq.isEmpty()) return null;
            int i = idx.merge(kind + k, 1, Integer::sum) - 1;
            return seq.get(Math.min(i, seq.size() - 1));
        }

        private void fail(String label, String key) throws SQLException {
            Object state = e.containsKey(label + "." + key) ? e.get(label + "." + key) : e.get(key);
            if (state != null) {                                              // "SQLState" 또는 "SQLState:errorCode"
                String[] s = MiniJson.str(state).split(":");
                throw new SQLException("fake SQL 오류 " + key, s[0], s.length > 1 ? Integer.parseInt(s[1]) : 0);
            }
        }

        @Override public List<Map<String, Object>> query(String label, String key, DbJobAdapter.Sql sql, Map<String, Object> binds) throws SQLException {
            trace.add("sql=" + key);
            for (DbJobAdapter.Param p : sql.params()) bindValue(p, binds);           // 바인딩 누락은 실제와 같이 실패
            fail(label, key);
            List<Map<String, Object>> rows = new ArrayList<>();
            for (Object o : MiniJson.list(next("q", q, label, key))) rows.add(new LinkedHashMap<>(MiniJson.map(o)));
            return rows;
        }

        @Override public int update(String label, String key, DbJobAdapter.Sql sql, Map<String, Object> binds) throws SQLException {
            trace.add("sql=" + key);
            for (DbJobAdapter.Param p : sql.params()) bindValue(p, binds);
            fail(label, key);
            Object n = next("u", u, label, key);
            return n == null ? 0 : (int) number(n);
        }

        @Override public void probe(String table) throws SQLException {
            if (missing.contains(table)) throw new SQLException("Table '" + table + "' doesn't exist", "42S02");
        }

        @Override public long count(String table) { return 0; }
    }
}
