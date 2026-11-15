package com.example.mm.batch.blackbox;
// bbtg-support-version: 4d

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Deque;
import java.util.List;
import java.util.concurrent.TimeUnit;

/** 배치를 별도 컨테이너로 1회 실행한다 (bbtg generate-batch-tests 템플릿, Docker 전략). 내부 클래스 import 없음.
 *  Java 8 소스 수준(4d) — JDK 9+ API 는 같은 패키지의 J8 헬퍼로 부른다(J8.java 를 함께 복사). */
final class BatchLauncher {
    static final int TAIL_LINES = 200;

    /** 실행 결과 (Java 8 — record 대신 불변 클래스; 접근자 이름·equals·hashCode·toString 형식은 record 와 같다). */
    static final class Result {
        private final int exitCode;
        private final String stdout, stderr;
        private final Duration elapsed;

        Result(int exitCode, String stdout, String stderr, Duration elapsed) {
            this.exitCode = exitCode; this.stdout = stdout; this.stderr = stderr; this.elapsed = elapsed;
        }

        int exitCode() { return exitCode; }
        String stdout() { return stdout; }
        String stderr() { return stderr; }
        Duration elapsed() { return elapsed; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Result)) return false;
            Result x = (Result) o;
            return exitCode == x.exitCode && java.util.Objects.equals(stdout, x.stdout) && java.util.Objects.equals(stderr, x.stderr)
                    && java.util.Objects.equals(elapsed, x.elapsed);
        }

        @Override public int hashCode() { return java.util.Objects.hash(exitCode, stdout, stderr, elapsed); }

        @Override public String toString() { return "Result[exitCode=" + exitCode + ", stdout=" + stdout + ", stderr=" + stderr + ", elapsed=" + elapsed + "]"; }
    }

    private BatchLauncher() {}

    static String runId() { return System.getProperty("test.run.id", "local"); }

    /** JVM 전역 일련번호 — 동시에 도는 여러 테스트 클래스가 같은 tid 를 만들지 않도록 BatchLauncher(공유 클래스)가 발급한다. */
    private static final java.util.concurrent.atomic.AtomicInteger SEQ = new java.util.concurrent.atomic.AtomicInteger();

    /** JVM 마다 뽑는 난수(SecureRandom, base36 4자리 — 36^4 ≈ 168만 가지). 같은 RUN_ID 로 run-batch-job 을 여러 번 돌리거나
     *  (E2E 반복·assess-mutation) surefire forkCount>1 로 여러 JVM 이 같은 순간에 떠도 tid(=identity 값)·컨테이너 이름이
     *  DB 메타에 남은 다른 JVM 의 실행과 겹치지 않게 한다 — 겹치면 JobInstanceAlreadyComplete·식별 중복이 난다. 길이는 4자로 고정. */
    static final String JVM_NONCE = jvmNonce(new java.security.SecureRandom().nextInt(36 * 36 * 36 * 36));

    static String jvmNonce(long value) {
        String b36 = Long.toString(Math.floorMod(value, 36L * 36 * 36 * 36), 36).toUpperCase();
        return "0000".substring(b36.length()) + b36;
    }

    static String nextTid() { return "T" + runId() + JVM_NONCE + String.format("%04d", SEQ.incrementAndGet()); }

    static String containerName(String tid) { return "bbtg-" + runId() + "-" + tid; }

    /** 설정값: -D{name} sys prop, 없으면 env BBTG_BATCH_{NAME}(test.batch. 뒤를 대문자·'_'로) — 비밀이 든 값(jvm-props·overlay-files·secret-values)은
     *  run-batch-job 이 호스트 argv 대신 env 로 넘긴다 (spec §18 E-20). */
    static String setting(String name, String def) {
        String v = System.getProperty(name);
        if (v != null) return v;
        String envName = "BBTG_BATCH_" + name.substring(name.lastIndexOf('.') + 1).toUpperCase().replace('-', '_');
        String env = System.getenv(envName);
        return env != null ? env : def;
    }

    /** setting() 과 같지만, run-batch-job 이 비 Boot 주입을 했다는 표식(-Dtest.batch.forms=required)이 있는데 값이 없으면 fail closed —
     *  테스트 JVM 이 env 를 상속하지 못해 jvm-props 가 조용히 {} 가 되면 앱이 원래 설정으로 뜬다 (재리뷰 N2, spec §18 E-20). */
    static String requiredSetting(String name, String def) {
        String v = setting(name, null);
        if (v != null) return v;
        if ("required".equals(System.getProperty("test.batch.forms"))) {
            String envName = "BBTG_BATCH_" + name.substring(name.lastIndexOf('.') + 1).toUpperCase().replace('-', '_');
            throw new IllegalStateException(envName + " 없음 — run-batch-job 이 env 로 넘긴 비 Boot 설정을 테스트 JVM 이 상속하지 못했다"
                    + " (test.batch.forms=required). surefire excludedEnvironmentVariables·environmentVariables 설정이나 --test-cmd 가 env 를 지우지 않는지 확인하세요");
        }
        return def;
    }

    /** 자식 프로세스 env — JAVA_TOOL_OPTIONS 값은 argv 가 아니라 여기로 (compose 는 -e JAVA_TOOL_OPTIONS 이름만 받는다). */
    static java.util.Map<String, String> buildEnv(String tid) {
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        return J8.mapOf("JAVA_TOOL_OPTIONS", (jacoco + jvmProps(tid)).trim());      // -D 는 JVM 옵션 자리 — 앱 인자에 넣지 않는다 (REQ-523a)
    }

    /** 명령 조립 (순수 함수). argv 는 JSON 배열 문자열 — 공백 포함 경로 안전. JAVA_TOOL_OPTIONS 는 이름만(값은 buildEnv). */
    static List<String> buildCommand(String tid, List<String> appArgs) {
        List<String> cmd = new ArrayList<>(parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        buildEnv(tid);                                                            // 허용 문자 검사(fail closed)는 명령 조립 시점에 한다
        cmd.addAll(J8.listOf("--name", containerName(tid), "--label", "bbtg.run=" + runId(), "-e", "JAVA_TOOL_OPTIONS"));
        java.nio.file.Path ov = overlayDir(tid);
        if (ov != null && java.nio.file.Files.isDirectory(ov)) cmd.addAll(J8.listOf("-v", ov + ":/bbtg-overlay:ro"));
        cmd.add("batch");
        cmd.addAll(appArgs);
        return cmd;
    }

    /** 메타 기록 판정 — 이음새(selftest 가 바꾼다). 기본은 BATCH_JOB_EXECUTION_PARAMS 에 bbtg.tid 행이 있는지. */
    interface MetaProbe { boolean recorded(String tid) throws Exception; }
    static volatile MetaProbe metaProbe = BatchLauncher::metaRecorded;
    /** F2 동시 실행의 JobRepository 생성 직렬화 (Task 18). Spring Batch 기본 isolationLevelForCreate = SERIALIZABLE 이라 MySQL 에서
     *  동시 createJobInstance 가 BATCH_JOB_INSTANCE 의 gap lock(빈 테이블이면 supremum)에서 교착하고, 진 쪽 컨테이너는 메타 없이 exit 1 로 끝난다.
     *  게이트는 컨테이너 시작부터 그 실행의 메타 행이 보이거나(생성 트랜잭션 커밋) 프로세스가 끝날 때까지만 잡는다 — Job 본문은 병렬 그대로. */
    private static final java.util.concurrent.locks.ReentrantLock META_GATE = new java.util.concurrent.locks.ReentrantLock(true);
    static final long META_GATE_MAX_MS = 60_000;
    static final long META_POLL_MS = 100;

    /** 게이트 사용 여부: -Dtest.batch.meta-gate=on|off, 없으면 run-batch-job 비 Boot 표식(test.batch.forms=required)일 때만. bbtg.tid 인자가 있는 실행만. */
    static boolean metaGateOn(String tid, List<String> appArgs) {
        String v = System.getProperty("test.batch.meta-gate");
        boolean on = v == null ? "required".equals(System.getProperty("test.batch.forms")) : "on".equals(v);
        return on && appArgs.contains("bbtg.tid=" + tid);
    }

    /** BATCH_JOB_EXECUTION_PARAMS 에 이 실행의 bbtg.tid 행이 있는가 (방언은 BatchMeta.dialect 와 같은 규칙 — 5.x·6.x PARAMETER_NAME/PARAMETER_VALUE, 4.x KEY_NAME/STRING_VAL). */
    static boolean metaRecorded(String tid) throws java.sql.SQLException {
        // BatchMeta·Db 에 기대지 않는다 — 2차·3a·3b 생성기는 BatchLauncher 를 BatchMeta 없이 복사한다 (연결 속성은 BatchMeta.connect 와 같다)
        try (java.sql.Connection c = java.sql.DriverManager.getConnection(System.getProperty("test.db.url"), System.getProperty("test.db.user"),
                     System.getProperty("test.db.password", System.getenv("BBTG_DB_PASSWORD")));
             java.sql.PreparedStatement ps = c.prepareStatement(metaRecordedSql(c))) {
            ps.setString(1, tid);
            try (java.sql.ResultSet rs = ps.executeQuery()) { return rs.next() && rs.getLong(1) > 0; }
        }
    }

    /** 방언별 조회 SQL — BatchMeta 에 기대지 않는 같은 판정(컬럼 이름 대문자 정규화). 컬럼이 없으면 테이블 부재 — 5.x 조회로 SQLException 을 내 게이트가 fail open 한다. */
    static String metaRecordedSql(java.sql.Connection c) throws java.sql.SQLException {
        java.util.Set<String> cols = new java.util.HashSet<>();
        for (String t : new String[] {"BATCH_JOB_EXECUTION_PARAMS", "batch_job_execution_params"}) {
            try (java.sql.ResultSet rs = c.getMetaData().getColumns(null, null, t, null)) {
                while (rs.next()) cols.add(rs.getString("COLUMN_NAME").toUpperCase());
            }
        }
        if (cols.contains("KEY_NAME") && !cols.contains("PARAMETER_NAME")) {
            return "SELECT COUNT(*) FROM BATCH_JOB_EXECUTION_PARAMS WHERE KEY_NAME = 'bbtg.tid' AND STRING_VAL = ?";
        }
        if (!cols.isEmpty() && !cols.contains("PARAMETER_NAME")) {
            throw new java.sql.SQLException("batch meta schema unrecognized: " + cols);
        }
        return "SELECT COUNT(*) FROM BATCH_JOB_EXECUTION_PARAMS WHERE PARAMETER_NAME = 'bbtg.tid' AND PARAMETER_VALUE = ?";
    }

    /** 게이트를 놓을 때인가: 메타가 보이거나, 조회가 실패하면(fail open — 게이트는 교착 회피용이지 판정이 아니다) true. */
    private static boolean metaVisible(String tid) {
        try {
            return metaProbe.recorded(tid);
        } catch (Exception e) {
            if (META_GATE_WARNED.compareAndSet(false, true)) {          // 조용한 보호 소실을 남긴다 — JVM 당 1회 (final review #2)
                System.err.println("[bbtg] batch meta gate disabled: " + e);
            }
            return true;
        }
    }
    private static final java.util.concurrent.atomic.AtomicBoolean META_GATE_WARNED = new java.util.concurrent.atomic.AtomicBoolean();

    static Result launch(String tid, List<String> appArgs, Duration timeout) throws IOException, InterruptedException {
        List<String> cmd = buildCommand(tid, appArgs);
        java.util.Map<String, String> env = buildEnv(tid);                       // 게이트를 잡기 전에 — 여기서 실패해도 게이트가 남지 않는다
        java.util.concurrent.locks.ReentrantLock gate = metaGateOn(tid, appArgs) ? META_GATE : null;
        Duration runTimeout = timeout;
        if (gate != null) {                                                       // 대기도 launch 시한 안 — 무한 대기 금지 (Task 18 리뷰 #2)
            long waitStart = System.nanoTime();
            if (!gate.tryLock(timeout.toNanos(), TimeUnit.NANOSECONDS)) {
                throw new AssertionError("batch meta gate wait timed out after " + timeout + " (tid=" + tid
                        + ") — 같은 JVM 의 다른 F2 실행이 JobRepository 생성 게이트를 쥐고 있다. 그 실행의 메타가 기록되지 않거나 끝나지 않는지 확인하세요");
            }
            runTimeout = timeout.minusNanos(System.nanoTime() - waitStart);
            if (runTimeout.isNegative() || runTimeout.isZero()) runTimeout = Duration.ofMillis(1);
        }
        Exec x = exec(tid, cmd, env, runTimeout, gate);
        if (!x.exited()) {
            AssertionError timeoutError = new AssertionError("batch timeout after " + timeout + ": " + redact(String.valueOf(appArgs))
                    + " (container " + containerName(tid) + (x.rmProblem() == null ? " removed)" : " rm failed)"));
            if (x.rmProblem() != null) {
                timeoutError.addSuppressed(new IOException(x.rmProblem()));   // 정리 실패를 숨기지 않는다 — 누수 게이트가 잔존을 다시 확인한다
            }
            try {
                writeRunRecord(tid, appArgs, -1, x.started(), x.ended(), x.stdout(), "TIMEOUT", true, false);   // forced: 타임아웃으로 강제 종료
            } catch (IOException | RuntimeException recordFailure) {
                timeoutError.addSuppressed(recordFailure);        // 기록 실패가 타임아웃 원인을 가리지 않는다
            }
            throw timeoutError;
        }
        Result r = new Result(x.exitCode(), x.stdout(), x.stderr(), Duration.between(x.started(), x.ended()));
        writeRunRecord(tid, appArgs, r.exitCode(), x.started(), Instant.now(), r.stdout(), "EXITED");
        return r;
    }

    /** 프로세스 1회 실행 결과. exited=false 면 이미 destroyForcibly + 이름으로 docker rm 을 했다(rmProblem = 정리 실패 사유, 성공이면 null). */
    private static final class Exec {
        private final boolean exited;
        private final int exitCode;
        private final String stdout, stderr, rmProblem;
        private final Instant started, ended;

        Exec(boolean exited, int exitCode, String stdout, String stderr, Instant started, Instant ended, String rmProblem) {
            this.exited = exited; this.exitCode = exitCode; this.stdout = stdout; this.stderr = stderr; this.started = started; this.ended = ended;
            this.rmProblem = rmProblem;
        }

        boolean exited() { return exited; }
        int exitCode() { return exitCode; }
        String stdout() { return stdout; }
        String stderr() { return stderr; }
        Instant started() { return started; }
        Instant ended() { return ended; }
        String rmProblem() { return rmProblem; }
    }

    /** launch·launchPlainMain 공통: 시한 안에 끝나기를 기다리고, 타임아웃이든 InterruptedException 이든 어떤 경로에서도 정리한다. */
    private static Exec exec(String tid, List<String> cmd, java.util.Map<String, String> env, Duration timeout) throws IOException, InterruptedException {
        return exec(tid, cmd, env, timeout, null);
    }

    /** gate != null 이면 호출자가 잡은 메타 게이트를 메타가 보이거나·프로세스가 끝나거나·META_GATE_MAX_MS 가 지나면 놓는다(어떤 경로에서도 놓는다). */
    private static Exec exec(String tid, List<String> cmd, java.util.Map<String, String> env, Duration timeout,
                             java.util.concurrent.locks.ReentrantLock gate) throws IOException, InterruptedException {
        Instant started = Instant.now();
        boolean exited = false;
        String rmProblem = null;
        Process p;
        TailDrain out;
        TailDrain err;
        try {
            ProcessBuilder pb = new ProcessBuilder(cmd);
            pb.environment().putAll(env);
            p = pb.start();
            out = TailDrain.start(p.getInputStream());
            err = TailDrain.start(p.getErrorStream());
        } catch (IOException | RuntimeException e) {
            if (gate != null && gate.isHeldByCurrentThread()) gate.unlock();
            throw e;
        }
        long deadline = System.nanoTime() + timeout.toNanos();
        try {
            if (gate != null) {
                try {
                    long gateEnd = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(META_GATE_MAX_MS);
                    while (!(exited = p.waitFor(META_POLL_MS, TimeUnit.MILLISECONDS))
                            && System.nanoTime() < Math.min(gateEnd, deadline) && !metaVisible(tid)) {
                        // 메타 생성 트랜잭션이 커밋될 때까지 다른 F2 실행의 시작을 막는다
                    }
                } finally {
                    gate.unlock();
                }
            }
            if (!exited) exited = p.waitFor(Math.max(0L, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
        } finally {
            if (!exited) {
                p.destroyForcibly();                          // 호스트의 docker compose 클라이언트만 죽는다
                rmProblem = dockerRemove(containerName(tid)); // 컨테이너는 이름으로 직접 제거 (spec §4.3)
            }
        }
        String outTail = out.joinTail();
        return new Exec(exited, exited ? p.exitValue() : -1, outTail, exited ? err.joinTail() : "", started, Instant.now(), rmProblem);
    }

    private static final java.util.regex.Pattern JVM_KEY = java.util.regex.Pattern.compile("[A-Za-z0-9._-]+");
    private static final java.util.regex.Pattern JVM_VALUE = java.util.regex.Pattern.compile("[A-Za-z0-9._:/?&=%@+,-]+");
    private static final java.util.regex.Pattern SECRET_KEY = java.util.regex.Pattern.compile("(?i).*(password|passwd|pwd|secret|token|credential).*");
    /** agent selftest 전용 스위치 접두 — Python config_sources.AGENT_TEST_PROP_PREFIX 와 같다 (selftest 가 대조). */
    static final String AGENT_TEST_PREFIX = "bbtg.agent.test.";

    /** 마지막 실행 기록 — removeOverlay 실패 시 같은 기록을 leak:true 로 다시 쓴다 (spec §11). schema·schemaTables 는 1회 실행형(4c)만. */
    private static final class Rec {
        private final List<String> args, schemaTables;
        private final int exitCode;
        private final Instant started, ended;
        private final String tail, state, schema;
        private final boolean forced;

        Rec(List<String> args, int exitCode, Instant started, Instant ended, String tail, String state, boolean forced, String schema, List<String> schemaTables) {
            this.args = args; this.exitCode = exitCode; this.started = started; this.ended = ended; this.tail = tail; this.state = state; this.forced = forced;
            this.schema = schema; this.schemaTables = schemaTables;
        }

        List<String> args() { return args; }
        int exitCode() { return exitCode; }
        Instant started() { return started; }
        Instant ended() { return ended; }
        String tail() { return tail; }
        String state() { return state; }
        boolean forced() { return forced; }
        String schema() { return schema; }
        List<String> schemaTables() { return schemaTables; }
    }
    private static final java.util.concurrent.ConcurrentHashMap<String, Rec> LAST = new java.util.concurrent.ConcurrentHashMap<>();

    /** JSON 객체(문자열 값만) → 삽입 순서 Map. 엄격하다: 최상위가 {…} 가 아니거나, 구분자(: ,)가 틀리거나, 값이 문자열이 아니면 IllegalArgumentException (fail closed, 오파싱 금지). */
    static java.util.Map<String, String> parseJsonObject(String json) {
        String s = json == null ? "" : json.trim();
        if (s.length() < 2 || s.charAt(0) != '{' || s.charAt(s.length() - 1) != '}') throw new IllegalArgumentException("JSON 객체 형식 오류: {…} 가 아님");
        java.util.Map<String, String> out = new java.util.LinkedHashMap<>();
        int[] pos = {1};
        skipWs(s, pos);
        if (s.charAt(pos[0]) == '}') return out;
        while (true) {
            skipWs(s, pos);
            String key = readJsonString(s, pos);
            skipWs(s, pos);
            if (pos[0] >= s.length() || s.charAt(pos[0]++) != ':') throw new IllegalArgumentException("JSON 객체 형식 오류: ':' 필요");
            skipWs(s, pos);
            String value = readJsonString(s, pos);
            out.put(key, value);
            skipWs(s, pos);
            if (pos[0] >= s.length()) throw new IllegalArgumentException("JSON 객체 형식 오류: 끝 없음");
            char c = s.charAt(pos[0]++);
            if (c == '}') break;
            if (c != ',') throw new IllegalArgumentException("JSON 객체 형식 오류: ',' 또는 '}' 필요");
        }
        skipWs(s, pos);
        if (pos[0] != s.length()) throw new IllegalArgumentException("JSON 객체 형식 오류: 뒤에 남은 내용");
        return out;
    }

    private static void skipWs(String s, int[] pos) {
        while (pos[0] < s.length() && Character.isWhitespace(s.charAt(pos[0]))) pos[0]++;
    }

    /** pos 의 JSON 문자열 하나를 읽는다 (문자열이 아니면 — 숫자·true·객체 등 — IllegalArgumentException). */
    private static String readJsonString(String s, int[] pos) {
        if (pos[0] >= s.length() || s.charAt(pos[0]) != '"') throw new IllegalArgumentException("JSON 객체 형식 오류: 문자열 값만 허용");
        StringBuilder cur = new StringBuilder();
        for (int i = pos[0] + 1; i < s.length(); i++) {
            char c = s.charAt(i);
            if (c == '"') { pos[0] = i + 1; return cur.toString(); }
            if (c == '\\' && i + 1 < s.length()) {
                char e = s.charAt(++i);
                switch (e) {
                    case 'u':
                        if (i + 4 >= s.length()) throw new IllegalArgumentException("JSON 객체 형식 오류: \\u 이스케이프");
                        cur.append((char) Integer.parseInt(s.substring(i + 1, i + 5), 16));
                        i += 4;
                        break;
                    case 'b': cur.append('\b'); break;
                    case 'f': cur.append('\f'); break;
                    case 'n': cur.append('\n'); break;
                    case 'r': cur.append('\r'); break;
                    case 't': cur.append('\t'); break;
                    default: cur.append(e);
                }
                continue;
            }
            cur.append(c);
        }
        throw new IllegalArgumentException("JSON 객체 형식 오류: 닫히지 않은 문자열");
    }

    /** test.batch.secret-keys(JSON 배열) — role=db_password 등 키 이름 패턴 밖의 비밀 키. 거부 메시지에서 값을 가린다. */
    private static boolean secretKey(String key) {
        return SECRET_KEY.matcher(key).matches() || parseJsonArray(setting("test.batch.secret-keys", "[]")).contains(key);
    }

    /** test.batch.jvm-props → " -Dk=v…" (${TID} 치환 후 허용 문자 검사 — 밖이면 IllegalArgumentException, fail closed, spec §9.2). */
    static String jvmProps(String tid) {
        return jvmPropsOf(parseJsonObject(requiredSetting("test.batch.jvm-props", "{}")), tid, J8.<String>setOf());
    }

    /** {키: 값} → " -Dk=v…" — jvmProps 와 같은 허용 문자 검사·문구. extraSecretKeys 의 값은 거부 메시지에서 가린다 (4b ScheduledLauncher 비 Boot 주입이 함께 쓴다). */
    static String jvmPropsOf(java.util.Map<String, String> props, String tid, java.util.Set<String> extraSecretKeys) {
        StringBuilder sb = new StringBuilder();
        for (java.util.Map.Entry<String, String> e : props.entrySet()) {
            String key = e.getKey(), value = e.getValue().replace("${TID}", tid);
            if (!JVM_KEY.matcher(key).matches()) throw new IllegalArgumentException("JAVA_TOOL_OPTIONS 키 허용 문자 밖: " + key);
            if (key.toLowerCase(java.util.Locale.ROOT).startsWith(AGENT_TEST_PREFIX))           // agent 시험 스위치는 -D 재정의로 켜지 못한다 (4c T9-c, Python is_jvm_prop_key_allowed)
                throw new IllegalArgumentException("JAVA_TOOL_OPTIONS key not allowed (agent test switch prefix " + AGENT_TEST_PREFIX + "): " + key);
            if (!JVM_VALUE.matcher(value).matches())
                throw new IllegalArgumentException("JAVA_TOOL_OPTIONS 값 허용 문자 밖: " + key + "=" + (secretKey(key) || extraSecretKeys.contains(key) ? "***" : value));
            sb.append(" -D").append(key).append('=').append(value);
        }
        return sb.toString();
    }

    /** overlay_file 주입 디렉터리 <test.batch.overlay-dir>/<tid> (미설정이면 null). */
    static java.nio.file.Path overlayDir(String tid) {
        String base = System.getProperty("test.batch.overlay-dir", "");
        return base.isEmpty() ? null : java.nio.file.Paths.get(base, tid).toAbsolutePath();
    }

    /** test.batch.overlay-files 의 file 내용(${TID} 치환)을 overlay 디렉터리에 쓴다 — launch 가 /bbtg-overlay 로 마운트한다(classpath 맨 앞). */
    static java.nio.file.Path writeOverlay(String tid, String file) throws IOException {
        java.nio.file.Path dir = overlayDir(tid);
        if (dir == null) throw new IllegalStateException("test.batch.overlay-dir 미설정 — run-batch-job 으로 실행하세요");
        String content = parseJsonObject(requiredSetting("test.batch.overlay-files", "{}")).get(file);
        if (content == null) throw new IllegalStateException("test.batch.overlay-files 에 " + file + " 없음");
        java.nio.file.Path target = dir.resolve(file).normalize();
        if (!target.startsWith(dir)) throw new IllegalArgumentException("overlay 경로가 디렉터리 밖: " + file);
        java.nio.file.Files.createDirectories(target.getParent());
        J8.writeString(target, content.replace("${TID}", tid));
        return target;
    }

    /** overlay 디렉터리 삭제. 실패하면 경고 + run record leak:true 를 남기고 false — 누수 게이트가 잔존을 다시 본다 (spec §11, REQ-524a). */
    static boolean removeOverlay(String tid) {
        java.nio.file.Path dir = overlayDir(tid);
        if (dir == null || !java.nio.file.Files.exists(dir)) return true;
        try (java.util.stream.Stream<java.nio.file.Path> walk = java.nio.file.Files.walk(dir)) {
            for (java.nio.file.Path p : walk.sorted(java.util.Comparator.reverseOrder()).collect(java.util.stream.Collectors.toList())) java.nio.file.Files.delete(p);
            return true;
        } catch (IOException | RuntimeException e) {
            System.err.println("WARN overlay 삭제 실패 " + dir + ": " + e);
            try {
                markLeak(tid);
            } catch (IOException recordFailure) {
                System.err.println("WARN leak 기록 실패: " + recordFailure);
            }
            return false;
        }
    }

    /** 잔존 표시. 실행 기록이 있는 tid 는 그 기록을 leak:true 로 다시 쓰고, 기록이 없는 tid 는 실행 기록(<tid>.json — summary 의 runs 집계 대상)
     *  대신 누수 표식 <run-dir>/<tid>.leak 만 쓴다 (4a 후속 15: 실행하지 않은 tid 가 runs 를 늘리지 않게). 실행기의 record_leaks 가 둘 다 읽는다. */
    static void markLeak(String tid) throws IOException {
        Rec r = LAST.get(tid);
        if (r != null) {
            writeRunRecord(tid, r.args(), r.exitCode(), r.started(), r.ended(), r.tail(), r.state(), r.forced(), true, r.schema(), r.schemaTables());
            return;
        }
        String dir = System.getProperty("test.batch.run-dir", "");
        if (dir.isEmpty()) return;                            // run-batch-job 밖(IDE 단독 실행)에서는 기록하지 않는다
        java.nio.file.Path d = java.nio.file.Paths.get(dir);
        java.nio.file.Files.createDirectories(d);
        java.nio.file.Path tmp = d.resolve(tid + ".leak.tmp");
        J8.writeString(tmp, "{\"tid\":" + jsonStr(tid) + ",\"leak\":true}");
        java.nio.file.Files.move(tmp, d.resolve(tid + ".leak"), java.nio.file.StandardCopyOption.ATOMIC_MOVE, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
    }

    private static final java.util.regex.Pattern SECRET = java.util.regex.Pattern.compile("(?i)(password|passwd|pwd|secret|token|credential)=\\S+");

    /** 실행 기록·메시지에 남기기 전 비밀값 마스킹 ({@code password=x} → {@code password=***}). 테스트에 돌려주는 Result 는 원문 그대로. */
    static String redact(String text) {
        if (text == null) return null;
        String masked = text;
        for (String secret : parseJsonArray(setting("test.batch.secret-values", "[]"))) {   // container_db.password 같은 비밀 리터럴 — 키 이름과 무관하게 어디서든 (spec §18). 최소 길이 규칙은 run-batch-job(secret_literals)이 걸러서 넘긴다
            if (!secret.isEmpty()) masked = masked.replace(secret, "***");
        }
        for (String key : parseJsonArray(setting("test.batch.secret-keys", "[]"))) {        // role=db_password 등 키 이름 패턴 밖의 비밀 키의 -D 값
            masked = masked.replaceAll("(-D" + java.util.regex.Pattern.quote(key) + ")=\\S+", "$1=***");
        }
        return SECRET.matcher(masked).replaceAll("$1=***");
    }

    /** 실행 기록 — run-batch-job 이 summary.json(실행 수·시간·max_concurrency) 을 집계한다. 기록 실패는 조용히 넘기지 않는다. */
    static void writeRunRecord(String tid, List<String> appArgs, int exitCode, Instant started, Instant ended, String stdoutTail, String state) throws IOException {
        writeRunRecord(tid, appArgs, exitCode, started, ended, stdoutTail, state, false, false);
    }

    /** forced = 강제 종료(타임아웃 등)한 실행, leak = overlay 디렉터리 삭제 실패 등 잔존이 남은 실행 (spec §11). */
    static void writeRunRecord(String tid, List<String> appArgs, int exitCode, Instant started, Instant ended, String stdoutTail, String state,
                               boolean forced, boolean leak) throws IOException {
        writeRunRecord(tid, appArgs, exitCode, started, ended, stdoutTail, state, forced, leak, null, null);
    }

    /** schema != null(1회 실행형 4c)이면 "schema"·"schema_tables"(스키마 DROP 전에 본 테이블 목록, 조회 실패면 null)를 덧붙인다 — 그 밖 기록은 4a 형식 그대로. */
    static void writeRunRecord(String tid, List<String> appArgs, int exitCode, Instant started, Instant ended, String stdoutTail, String state,
                               boolean forced, boolean leak, String schema, List<String> schemaTables) throws IOException {
        LAST.put(tid, new Rec(J8.copyOf(appArgs), exitCode, started, ended, stdoutTail, state, forced, schema,
                schemaTables == null ? null : J8.copyOf(schemaTables)));
        String dir = System.getProperty("test.batch.run-dir", "");
        if (dir.isEmpty()) return;                            // run-batch-job 밖(IDE 단독 실행)에서는 기록하지 않는다
        java.nio.file.Path d = java.nio.file.Paths.get(dir);
        java.nio.file.Files.createDirectories(d);
        long execBytes = 0;
        String execDir = System.getProperty("test.batch.jacoco-output-dir", "");
        if (!execDir.isEmpty()) {
            java.nio.file.Path exec = java.nio.file.Paths.get(execDir, "batch-" + tid + ".exec");
            if (java.nio.file.Files.exists(exec)) execBytes = java.nio.file.Files.size(exec);
        }
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"tid\":").append(jsonStr(tid)).append(",\"args\":[");
        for (int i = 0; i < appArgs.size(); i++) { if (i > 0) sb.append(','); sb.append(jsonStr(redact(appArgs.get(i)))); }
        sb.append("],\"exit_code\":").append(exitCode)
          .append(",\"started_at\":").append(jsonStr(started.truncatedTo(java.time.temporal.ChronoUnit.MILLIS).toString()))   // 밀리초로 고정 — Python 3.9 fromisoformat 은 9자리 나노초를 거부
          .append(",\"ended_at\":").append(jsonStr(ended.truncatedTo(java.time.temporal.ChronoUnit.MILLIS).toString()))
          .append(",\"stdout_tail\":").append(jsonStr(redact(stdoutTail))).append(",\"exec_bytes\":").append(execBytes)
          .append(",\"container\":").append(jsonStr(containerName(tid))).append(",\"state\":").append(jsonStr(state))
          .append(",\"forced\":").append(forced).append(",\"leak\":").append(leak);
        if (schema != null) {
            sb.append(",\"schema\":").append(jsonStr(schema)).append(",\"schema_tables\":");
            if (schemaTables == null) {
                sb.append("null");
            } else {
                sb.append('[');
                for (int i = 0; i < schemaTables.size(); i++) { if (i > 0) sb.append(','); sb.append(jsonStr(schemaTables.get(i))); }
                sb.append(']');
            }
        }
        sb.append('}');
        java.nio.file.Path tmp = d.resolve(tid + ".json.tmp");
        J8.writeString(tmp, sb.toString());
        java.nio.file.Files.move(tmp, d.resolve(tid + ".json"), java.nio.file.StandardCopyOption.ATOMIC_MOVE, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
    }

    static String jsonStr(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"': b.append("\\\""); break;
                case '\\': b.append("\\\\"); break;
                case '\n': b.append("\\n"); break;
                case '\r': b.append("\\r"); break;
                case '\t': b.append("\\t"); break;
                default: if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c);
            }
        }
        return b.append('"').toString();
    }

    /** 컨테이너를 이름으로 강제 제거한다. 성공(없는 컨테이너 포함 — {@code rm -f} 는 0)이면 null, 실패면 사유(exit code·타임아웃·IO).
     *  인터럽트 중에 불려도 정리를 시도하도록 플래그를 잠시 내렸다가 되돌린다. */
    static String dockerRemove(String name) {
        boolean interrupted = Thread.interrupted();
        try {
            Process rm = new ProcessBuilder(dockerBinary(), "rm", "-f", name).redirectErrorStream(true).start();
            TailDrain rmOut = TailDrain.start(rm.getInputStream());
            if (!rm.waitFor(30, TimeUnit.SECONDS)) {
                rm.destroyForcibly();
                return "docker rm -f " + name + " 30초 초과";
            }
            if (rm.exitValue() != 0) {
                return "docker rm -f " + name + " exit " + rm.exitValue() + ": " + rmOut.joinTail();
            }
            return null;
        } catch (IOException e) {
            return "docker rm -f " + name + " 실행 실패: " + e;
        } catch (InterruptedException e) {
            interrupted = true;
            return "docker rm -f " + name + " 대기 중 인터럽트";
        } finally {
            if (interrupted) Thread.currentThread().interrupt();
        }
    }

    static String dockerBinary() { return System.getProperty("test.batch.docker-bin", "docker"); }

    /** 꼬리 TAIL_LINES 줄만 유지하며 드레인 — 생산자 속도와 무관하게 메모리 상수.
     *  readLine 이 한 줄을 읽을 때마다 같은 synchronized 블록 안에서 addLast 와 removeFirst 가 함께 일어나므로
     *  deque 길이는 어떤 순간에도 TAIL_LINES+1 을 넘지 않는다 (줄 하나의 최대 길이만 메모리에 비례). */
    static final class TailDrain extends Thread {
        static final long JOIN_MILLIS = 5_000;
        private final InputStream in;
        private final Deque<String> tail = new ArrayDeque<>();

        private TailDrain(InputStream in) { this.in = in; setDaemon(true); }

        static TailDrain start(InputStream in) { TailDrain d = new TailDrain(in); d.start(); return d; }

        @Override public void run() {
            try (BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
                String line;
                while ((line = r.readLine()) != null) {
                    synchronized (tail) { tail.addLast(line); if (tail.size() > TAIL_LINES) tail.removeFirst(); }
                }
            } catch (IOException ignored) { /* 프로세스 종료 시 스트림이 닫힌다 */ }
        }

        /** 유계 join(5초) — docker CLI 의 자식(compose 플러그인)이 파이프를 쥐고 있어도 launch 가 타임아웃을 넘겨 멈추지 않는다. */
        String joinTail() throws InterruptedException { super.join(JOIN_MILLIS); synchronized (tail) { return String.join("\n", tail); } }
    }

    static List<String> parseJsonArray(String json) {
        // 의존성 없는 최소 파서: ["a","b"] 형식만. JSON 문자열 이스케이프(따옴표·역슬래시·슬래시, b f n r t,
        // 그리고 역슬래시+u+16진 4자리 = 비ASCII 문자)를 해석한다. 서로게이트 쌍은 두 번에 나눠 붙어 그대로 복원된다.
        List<String> out = new ArrayList<>();
        StringBuilder cur = null;
        for (int i = 0; i < json.length(); i++) {
            char c = json.charAt(i);
            if (cur == null) { if (c == '"') cur = new StringBuilder(); continue; }
            if (c == '\\' && i + 1 < json.length()) {
                char e = json.charAt(++i);
                switch (e) {
                    case 'u':
                        if (i + 4 < json.length()) {
                            cur.append((char) Integer.parseInt(json.substring(i + 1, i + 5), 16));
                            i += 4;
                        } else {
                            cur.append(e);
                        }
                        break;
                    case 'b': cur.append('\b'); break;
                    case 'f': cur.append('\f'); break;
                    case 'n': cur.append('\n'); break;
                    case 'r': cur.append('\r'); break;
                    case 't': cur.append('\t'); break;
                    default: cur.append(e);
                }
                continue;
            }
            if (c == '"') { out.add(cur.toString()); cur = null; continue; }
            cur.append(c);
        }
        return out;
    }

    // ── 4c: 1회 실행형 F9 (spec §8.1·§8.2, plan R-5) ──

    /** launchPlainMain 시한 상한 — 기존 launch 와 같은 10분 (check-test-code BB3). */
    static final Duration PLAIN_MAX_TIMEOUT = Duration.ofMinutes(10);
    private static final java.util.regex.Pattern ENTRY_STEM = java.util.regex.Pattern.compile("[A-Za-z0-9][A-Za-z0-9._-]*");
    private static final java.util.regex.Pattern ENV_KEY = java.util.regex.Pattern.compile("[A-Z_][A-Z0-9_]*");
    /** 호스트 docker CLI 환경에 들어가는 env override 키 금지 목록 — Python config_sources.ENV_KEY_DENY_* 와 같아야 한다(selftest 가 대조). */
    static final String[] ENV_KEY_DENY_PREFIXES = {"DOCKER_", "COMPOSE_", "LD_", "DYLD_", "BUILDKIT_", "PYTHON", "NODE_", "JAVA_", "JDK_", "_JAVA_", "BBTG_",
            "GO", "XDG_", "GIT_", "SSH_", "CONTAINERS_", "MALLOC_", "AWS_", "GOOGLE_", "AZURE_", "RES_"};
    static final java.util.Set<String> ENV_KEY_DENY_NAMES = J8.setOf("PATH", "HOME", "USER", "SHELL", "TMPDIR", "BASH_ENV", "ENV", "IFS", "PS4", "PROMPT_COMMAND",
            "NODE_OPTIONS", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH", "TZ",
            "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "KUBECONFIG",
            "SSH_AUTH_SOCK", "CONTAINER_HOST", "DOCKER_CONFIG", "GLIBC_TUNABLES",
            "LOCALDOMAIN", "HOSTALIASES", "PERL5OPT", "RUBYOPT", "ZDOTDIR");
    private static final java.util.Set<String> DB_ROLES = J8.setOf("db_url", "db_user", "db_password");

    /** env override 키 허용 여부 — 문자 집합 [A-Z_][A-Z0-9_]* + 금지 이름·접두(대소문자 무시). Python config_sources.is_env_key_allowed 와 같은 규칙. */
    static boolean envKeyAllowed(String key) {
        if (key == null || !ENV_KEY.matcher(key).matches()) return false;
        String up = key.toUpperCase(java.util.Locale.ROOT);
        return !ENV_KEY_DENY_NAMES.contains(up) && java.util.Arrays.stream(ENV_KEY_DENY_PREFIXES).noneMatch(up::startsWith);
    }

    /** 1회 실행 계획(docker 호출 없음): 명령, 자식 env(JAVA_TOOL_OPTIONS·env override 값), overlay(파일 → {키: 값}), 실행 기록 인자([main]). */
    static final class PlainPlan {
        private final List<String> command, recordArgs;
        private final java.util.Map<String, String> env;
        private final java.util.Map<String, java.util.Map<String, String>> overlay;

        PlainPlan(List<String> command, java.util.Map<String, String> env, java.util.Map<String, java.util.Map<String, String>> overlay, List<String> recordArgs) {
            this.command = command; this.env = env; this.overlay = overlay; this.recordArgs = recordArgs;
        }

        List<String> command() { return command; }
        java.util.Map<String, String> env() { return env; }
        java.util.Map<String, java.util.Map<String, String>> overlay() { return overlay; }
        List<String> recordArgs() { return recordArgs; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof PlainPlan)) return false;
            PlainPlan x = (PlainPlan) o;
            return java.util.Objects.equals(command, x.command) && java.util.Objects.equals(env, x.env) && java.util.Objects.equals(overlay, x.overlay)
                    && java.util.Objects.equals(recordArgs, x.recordArgs);
        }

        @Override public int hashCode() { return java.util.Objects.hash(command, env, overlay, recordArgs); }

        @Override public String toString() { return "PlainPlan[command=" + command + ", env=" + env + ", overlay=" + overlay + ", recordArgs=" + recordArgs + "]"; }
    }

    /** 스키마 테이블 목록 조회 seam — launchPlainMain 은 TestSchema 관리자 접속으로 information_schema 를 본다. */
    interface TableLister { List<String> list(String schema) throws Exception; }

    /** 1회 실행형 F9 를 batch 서비스로 1회 실행한다 (R-5). schema 는 batch-map 에 DB effects 가 없으면 null.
     *  역할 재정의: db_url → schema.containerJdbcUrl(), db_user·db_password → runtime.json container_db, base_url → http://wiremock:8080/t/<tid>.
     *  overrides 는 batch-map overrides[] 의 DB 아닌 키만. timeout 은 0 초과 10분 이하. 실행 기록에는 schema·schema_tables(DROP 전 테이블 목록)를 남긴다. */
    static Result launchPlainMain(String tid, String entryStem, TestSchema schema, java.util.Map<String, String> overrides, Duration timeout)
            throws IOException, InterruptedException {
        return launchPlain(tid, entryStem, schema == null ? null : schema.name(), schema == null ? null : schema.containerJdbcUrl(), overrides, timeout,
                BatchLauncher::schemaTables);
    }

    static void checkPlainTimeout(Duration timeout) {
        if (timeout == null || timeout.isZero() || timeout.isNegative() || timeout.compareTo(PLAIN_MAX_TIMEOUT) > 0)
            throw new IllegalArgumentException("launchPlainMain timeout must be > 0 and <= " + PLAIN_MAX_TIMEOUT.toMinutes() + " minutes: " + timeout);
    }

    /** launchPlainMain 본체 (selftest 는 schemaName·containerJdbcUrl·lister 를 직접 준다). overlay 는 실행 뒤 어떤 경로에서도 지우고, 못 지우면 markLeak. */
    static Result launchPlain(String tid, String entryStem, String schemaName, String containerJdbcUrl, java.util.Map<String, String> overrides, Duration timeout,
                              TableLister lister) throws IOException, InterruptedException {
        checkPlainTimeout(timeout);
        PlainPlan plan = plainPlan(tid, entryStem, containerJdbcUrl, overrides == null ? J8.<String, String>mapOf() : overrides);
        boolean overlayWritten = false;
        try {
            if (!plan.overlay().isEmpty()) {
                overlayWritten = true;
                writePlainOverlay(tid, plan.overlay());
            }
            Exec x = exec(tid, plan.command(), plan.env(), timeout);
            List<String> tables = schemaName == null ? null                                     // 테스트가 스키마를 DROP 하기 전 (Task 2 계약)
                    : captureTables(lister, schemaName, x.exited() ? null : PLAIN_TIMEOUT_TABLES_LIMIT);   // 타임아웃 보고는 ≤10초만 더 늦춘다
            if (!x.exited()) {
                AssertionError timeoutError = new AssertionError("one-shot timeout after " + timeout + ": " + plan.recordArgs()
                        + " (container " + containerName(tid) + (x.rmProblem() == null ? " removed)" : " rm failed)"));
                if (x.rmProblem() != null) timeoutError.addSuppressed(new IOException(x.rmProblem()));
                try {
                    writeRunRecord(tid, plan.recordArgs(), -1, x.started(), x.ended(), x.stdout(), "TIMEOUT", true, false, schemaName, tables);
                    if (x.rmProblem() != null) markLeak(tid);     // 컨테이너가 남았을 수 있다 — 기록을 leak:true 로 (REQ-595a)
                } catch (IOException | RuntimeException recordFailure) {
                    timeoutError.addSuppressed(recordFailure);
                }
                throw timeoutError;
            }
            Result r = new Result(x.exitCode(), x.stdout(), x.stderr(), Duration.between(x.started(), x.ended()));
            writeRunRecord(tid, plan.recordArgs(), r.exitCode(), x.started(), Instant.now(), r.stdout(), "EXITED", false, false, schemaName, tables);
            return r;
        } finally {
            if (overlayWritten) removeOverlay(tid);               // overlay 에는 테스트 DB 비밀번호가 있다 — 실패하면 removeOverlay 가 markLeak
        }
    }

    /** 타임아웃 경로의 schema_tables 조회 상한 — DB 가 응답하지 않아도(adminConnection 재시도 최대 120초) 타임아웃 보고를 10초 넘게 늦추지 않는다. */
    static final Duration PLAIN_TIMEOUT_TABLES_LIMIT = Duration.ofSeconds(10);

    /** limit 이 null 이면 그대로 조회, 아니면 데몬 스레드에서 limit 까지만 기다리고 넘으면 null(schema_tables:null). */
    private static List<String> captureTables(TableLister lister, String schema, Duration limit) {
        if (lister == null) return null;
        java.util.concurrent.FutureTask<List<String>> task = new java.util.concurrent.FutureTask<>(() -> lister.list(schema));
        try {
            if (limit == null) {
                task.run();
                return task.get();
            }
            Thread worker = new Thread(task, "bbtg-schema-tables");
            worker.setDaemon(true);
            worker.start();
            return task.get(limit.toMillis(), TimeUnit.MILLISECONDS);
        } catch (java.util.concurrent.TimeoutException e) {
            task.cancel(true);
            System.err.println("WARN schema_tables 조회가 " + limit + " 안에 끝나지 않음 " + schema + " — schema_tables:null");
            return null;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return null;
        } catch (java.util.concurrent.ExecutionException e) {
            System.err.println("WARN schema_tables 조회 실패 " + schema + ": " + e.getCause());   // 기록은 schema_tables:null — 판정(E2E)이 드러낸다
            return null;
        }
    }

    /** 테스트 스키마의 테이블 이름 (information_schema, 이름순) — TestSchema 관리자 접속. */
    static List<String> schemaTables(String schema) throws java.sql.SQLException, InterruptedException {
        List<String> out = new ArrayList<>();
        try (java.sql.Connection c = TestSchema.adminConnection();
             java.sql.PreparedStatement ps = c.prepareStatement("SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = ? ORDER BY TABLE_NAME")) {
            ps.setString(1, schema);
            try (java.sql.ResultSet rs = ps.executeQuery()) {
                while (rs.next()) out.add(rs.getString(1));
            }
        }
        return out;
    }

    /** batch-map <test.batch.batch-map-dir>/<entryStem>.json + runtime.json(test.batch.runtime-json) → 실행 계획. 형식·키 오류는 docker 호출 전에 실패한다. */
    static PlainPlan plainPlan(String tid, String entryStem, String containerJdbcUrl, java.util.Map<String, String> overrides) throws IOException {
        if (entryStem == null || !ENTRY_STEM.matcher(entryStem).matches()) throw new IllegalArgumentException("entryStem 형식 오류(batch-map file_stem): " + entryStem);
        java.util.Map<String, Object> entry = jsonFile(java.nio.file.Paths.get(System.getProperty("test.batch.batch-map-dir", ".bbtg/artifacts/batch-map"), entryStem + ".json"),
                "batch-map", "inspect-batch --cron-main <main FQN>#<method>@<k> 를 다시 실행하세요");
        java.util.Map<String, Object> runtime = jsonFile(java.nio.file.Paths.get(System.getProperty("test.batch.runtime-json", ".bbtg/artifacts/test-env/runtime.json")),
                "runtime.json", "prepare-test-env 를 다시 실행하세요");
        String main = Json.str(Json.map(Json.map(entry.get("launch")).get("runtime_main")).get("main"));
        if (main == null) throw new IllegalStateException("batch-map " + entryStem + " has no launch.runtime_main.main — inspect-batch --cron-main <main FQN>#<method>@<k> 를 다시 실행하세요");
        boolean dbEffects = !Json.list(Json.map(entry.get("effects")).get("tables")).isEmpty();
        if (dbEffects && containerJdbcUrl == null)
            throw new IllegalStateException("batch-map " + entryStem + " has DB effects but schema is null — TestSchema.create(tid) 로 만든 스키마를 넘기세요");
        java.util.Map<String, java.util.Map<String, Object>> byKey = new java.util.LinkedHashMap<>();
        for (Object o : Json.list(entry.get("overrides"))) {
            java.util.Map<String, Object> ov = Json.map(o);
            if (Json.str(ov.get("key")) != null) byKey.put(Json.str(ov.get("key")), ov);
        }
        for (String key : overrides.keySet()) {                                                  // 호출자 인자는 batch-map overrides[] 의 DB 아닌 키만 (spec §8.1)
            java.util.Map<String, Object> ov = byKey.get(key);
            if (ov == null) throw new IllegalArgumentException("unknown override key " + key + " (batch-map overrides[] 에 없음: " + byKey.keySet() + ")");
            if (DB_ROLES.contains(Json.str(ov.get("role"))))
                throw new IllegalArgumentException("launchPlainMain overrides 에 DB 키 " + key + " 를 주지 않는다 (런처가 테스트 스키마 URL·runtime.json container_db 로 넣는다)");
        }
        java.util.Map<String, Object> cdb = Json.map(runtime.get("container_db"));
        boolean lock = "lock".equals(Json.str(Json.map(entry.get("external_isolation")).get("mode")));
        java.util.Map<String, String> values = new java.util.LinkedHashMap<>();
        java.util.Set<String> secretKeys = new java.util.HashSet<>();
        for (java.util.Map<String, Object> ov : byKey.values()) {
            String key = Json.str(ov.get("key")), role = Json.str(ov.get("role"));
            if ("db_url".equals(role) && containerJdbcUrl != null) values.put(key, containerJdbcUrl);
            else if ("db_user".equals(role) && containerJdbcUrl != null) values.put(key, requiredDb(cdb, "user"));
            else if ("db_password".equals(role) && containerJdbcUrl != null) { values.put(key, requiredDb(cdb, "password")); secretKeys.add(key); }
            else if ("base_url".equals(role) && !lock) values.put(key, "http://wiremock:8080/t/" + tid);   // lock(하드코딩 호스트 별칭)은 접두 없는 경로 (4b REQ-541b)
        }
        if (dbEffects && byKey.values().stream().noneMatch(ov -> "db_url".equals(Json.str(ov.get("role")))))
            throw new IllegalStateException("one-shot entry " + entryStem + " has DB effects but no db_url override (batch-map overrides[]) — 테스트 스키마로 격리할 수 없다");
        values.putAll(overrides);
        // ── via 별 전달 (4b spec §8.1 표와 같음) ──
        java.util.Map<String, String> jvm = new java.util.LinkedHashMap<>(), env = new java.util.LinkedHashMap<>();
        java.util.Map<String, java.util.Map<String, String>> overlay = new java.util.LinkedHashMap<>();
        for (java.util.Map<String, Object> ov : byKey.values()) {
            String key = Json.str(ov.get("key")), via = Json.str(ov.get("via"));
            if (!values.containsKey(key)) continue;
            String value = values.get(key);
            if ("jvm_sysprop".equals(via)) jvm.put(key, value);
            else if ("env".equals(via)) {
                if (!envKeyAllowed(key)) throw new IllegalArgumentException("env override key not allowed: " + key);   // fail closed — 호스트 docker 환경 오염 방지
                env.put(key, value);
            } else if ("overlay_file".equals(via)) {
                String file = Json.str(Json.map(ov.get("source")).get("file"));
                if (file == null) throw new IllegalArgumentException("overlay_file override " + key + " 에 source.file 없음");
                overlay.computeIfAbsent(file, f -> new java.util.LinkedHashMap<>()).put(key, value);
            } else throw new IllegalArgumentException("override " + key + " via " + via + " 는 1회 실행형 실행기가 적용할 수 없다 (jvm_sysprop·env·overlay_file)");
        }
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        env.put("JAVA_TOOL_OPTIONS", (jacoco + jvmPropsOf(jvm, tid, secretKeys)).trim());         // -D 는 JVM 옵션 자리 — 앱 인자에 넣지 않는다 (REQ-523a)
        List<String> cmd = new ArrayList<>(parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        cmd.addAll(J8.listOf("--name", containerName(tid), "--label", "bbtg.run=" + runId()));
        for (String k : env.keySet()) cmd.addAll(J8.listOf("-e", k));                              // 값은 자식 env 로만 (4a E-20)
        if (!overlay.isEmpty()) {
            java.nio.file.Path ov = overlayDir(tid);
            if (ov == null) throw new IllegalStateException("test.batch.overlay-dir 미설정 — run-batch-job 으로 실행하세요 (overlay_file override 가 있다)");
            cmd.addAll(J8.listOf("-v", ov + ":/bbtg-overlay:ro"));
        }
        cmd.add("batch");
        cmd.add(main);
        return new PlainPlan(J8.copyOf(cmd), java.util.Collections.unmodifiableMap(env), overlay, J8.listOf(main));
    }

    private static String requiredDb(java.util.Map<String, Object> cdb, String field) {
        String v = Json.str(cdb.get(field));
        if (v == null) throw new IllegalStateException("runtime.json container_db." + field + " 없음 — prepare-test-env 를 다시 실행하세요");
        return v;
    }

    private static java.util.Map<String, Object> jsonFile(java.nio.file.Path p, String what, String hint) throws IOException {
        if (!java.nio.file.Files.isRegularFile(p)) throw new IllegalStateException(what + " 없음: " + p + " — " + hint);
        return Json.parse(J8.readString(p));
    }

    /** <overlay-dir>/<tid>/<file> 에 원본(<test.batch.project-dir>/<리소스 루트>/<file>, ISO-8859-1) 기반 overlay 를 쓴다. 리소스 루트는 J8.resourceRoots
     *  (-Dbbtg.resource.roots, 없으면 src/main/resources — 4d §5.6). 원본이 없으면 IllegalStateException
     *  (일부 키만 든 overlay 가 원본을 가리지 않게 — 4a override_unverified 와 같은 이유). 규칙은 config_sources.overlay_content 와 같다. */
    static java.nio.file.Path writePlainOverlay(String tid, java.util.Map<String, java.util.Map<String, String>> byFile) throws IOException {
        java.nio.file.Path dir = overlayDir(tid);
        if (dir == null) throw new IllegalStateException("test.batch.overlay-dir 미설정 — run-batch-job 으로 실행하세요");
        java.nio.file.Path base = java.nio.file.Paths.get(System.getProperty("test.batch.project-dir", ".")).toAbsolutePath().normalize();
        List<java.nio.file.Path> roots = J8.resourceRoots(base);
        for (java.util.Map.Entry<String, java.util.Map<String, String>> e : byFile.entrySet()) {
            java.nio.file.Path src = J8.findResource(roots, e.getKey());
            if (src == null)
                throw new IllegalStateException("override_unverified: original " + e.getKey() + " not found under " + J8.rootsLabel(base, roots) + " (cannot build a full overlay)");
            java.nio.file.Path out = dir.resolve(e.getKey()).normalize();
            if (!out.startsWith(dir)) throw new IllegalArgumentException("overlay 경로가 디렉터리 밖: " + e.getKey());
            java.nio.file.Files.createDirectories(out.getParent());
            String original = new String(java.nio.file.Files.readAllBytes(src), StandardCharsets.ISO_8859_1);
            J8.writeString(out, overlayContent(original, e.getValue()), StandardCharsets.ISO_8859_1);
        }
        return dir;
    }

    private static final java.util.regex.Pattern LINE_KEY = java.util.regex.Pattern.compile("\\s*([^\\s=:#!][^\\s=:]*)");

    /** config_sources.overlay_content 와 같은 규칙: 원본 줄을 모두 보존하고 kv 키의 논리 줄(연속 줄 포함)만 교체, 없는 키는 끝에 덧붙인다. 출력은 ASCII. */
    static String overlayContent(String srcText, java.util.Map<String, String> kv) {
        String[] lines = srcText == null || srcText.isEmpty() ? new String[0] : srcText.split("\\r\\n|\\r|\\n", -1);
        int count = lines.length;
        if (count > 0 && lines[count - 1].isEmpty()) count--;                                    // splitlines 와 같게 끝 빈 줄 제거
        List<String> out = new ArrayList<>();
        java.util.Set<String> seen = new java.util.HashSet<>();
        int i = 0;
        while (i < count) {
            String line = lines[i];
            String stripped = J8.stripLeading(line);
            java.util.regex.Matcher m = stripped.startsWith("#") || stripped.startsWith("!") ? null : LINE_KEY.matcher(line);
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
        for (java.util.Map.Entry<String, String> e : kv.entrySet())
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

    /** 의존성 없는 최소 JSON 파서 (batch-map·runtime.json 읽기 전용) — 객체/배열/문자열/숫자/불리언/null. 형식 오류는 IllegalArgumentException (fail closed). */
    static final class Json {
        private final String s;
        private int i;

        private Json(String s) { this.s = s; }

        static java.util.Map<String, Object> parse(String json) {
            Json p = new Json(json == null ? "" : json);
            Object v;
            try {
                v = p.value();
                p.ws();
            } catch (IndexOutOfBoundsException | NumberFormatException e) {
                throw new IllegalArgumentException("JSON 구문 오류: " + e.getMessage());
            }
            if (!(v instanceof java.util.Map) || p.i != p.s.length()) throw new IllegalArgumentException("JSON 객체가 아님");
            return map(v);
        }

        @SuppressWarnings("unchecked") static java.util.Map<String, Object> map(Object o) { return o instanceof java.util.Map ? (java.util.Map<String, Object>) o : java.util.Collections.emptyMap(); }
        @SuppressWarnings("unchecked") static List<Object> list(Object o) { return o instanceof List ? (List<Object>) o : java.util.Collections.emptyList(); }
        static String str(Object o) { return o == null ? null : String.valueOf(o); }

        private void ws() { while (i < s.length() && Character.isWhitespace(s.charAt(i))) i++; }

        private Object value() {
            ws();
            char c = s.charAt(i);
            if (c == '{') {
                i++;
                java.util.Map<String, Object> m = new java.util.LinkedHashMap<>();
                ws();
                if (s.charAt(i) == '}') { i++; return m; }
                while (true) {
                    ws(); String k = string(); expect(':'); m.put(k, value()); ws();
                    if (s.charAt(i) == ',') { i++; continue; }
                    expect('}');
                    return m;
                }
            }
            if (c == '[') {
                i++;
                List<Object> l = new ArrayList<>();
                ws();
                if (s.charAt(i) == ']') { i++; return l; }
                while (true) {
                    l.add(value()); ws();
                    if (s.charAt(i) == ',') { i++; continue; }
                    expect(']');
                    return l;
                }
            }
            if (c == '"') return string();
            if (s.startsWith("true", i)) { i += 4; return Boolean.TRUE; }
            if (s.startsWith("false", i)) { i += 5; return Boolean.FALSE; }
            if (s.startsWith("null", i)) { i += 4; return null; }
            int st = i;
            while (i < s.length() && "+-0123456789.eE".indexOf(s.charAt(i)) >= 0) i++;
            String num = s.substring(st, i);
            if (num.isEmpty()) throw new IllegalArgumentException("JSON 구문 오류 @" + st + ": 값 기대");
            return num.contains(".") || num.contains("e") || num.contains("E") ? (Object) Double.parseDouble(num) : (Object) Long.parseLong(num);
        }

        private String string() {
            expect('"');
            StringBuilder b = new StringBuilder();
            while (true) {
                char c = s.charAt(i++);
                if (c == '"') return b.toString();
                if (c != '\\') { b.append(c); continue; }
                char e = s.charAt(i++);
                switch (e) {
                    case 'n': b.append('\n'); break;
                    case 't': b.append('\t'); break;
                    case 'r': b.append('\r'); break;
                    case 'b': b.append('\b'); break;
                    case 'f': b.append('\f'); break;
                    case 'u': b.append((char) Integer.parseInt(s.substring(i, i + 4), 16)); i += 4; break;
                    default: b.append(e);
                }
            }
        }

        private void expect(char c) {
            ws();
            if (s.charAt(i) != c) throw new IllegalArgumentException("JSON 구문 오류 @" + i + ": '" + c + "' 기대, '" + s.charAt(i) + "'");
            i++;
        }
    }

    private static java.util.Map<String, String> kvArgs(String[] args, int from) {
        java.util.Map<String, String> out = new java.util.LinkedHashMap<>();
        for (int i = from; i < args.length; i++) {
            int eq = args[i].indexOf('=');
            if (eq <= 0) throw new IllegalArgumentException("k=v 형식이 아님: " + args[i]);
            out.put(args[i].substring(0, eq), args[i].substring(eq + 1));
        }
        return out;
    }

    /** selftest 전용: --dry-run <tid> <args…> 는 조립된 명령을 한 줄에 하나씩, --next-tid 는 이 JVM 의 첫 tid 를 출력한다. */
    public static void main(String[] args) throws Exception {
        if (args.length == 1 && "--next-tid".equals(args[0])) {
            System.out.println(nextTid());
            return;
        }
        if (args.length == 3 && "--overlay".equals(args[0])) {
            System.out.println(writeOverlay(args[1], args[2]));
            return;
        }
        if (args.length == 2 && "--remove-overlay".equals(args[0])) {
            System.out.println("REMOVED=" + removeOverlay(args[1]));
            return;
        }
        if (args.length > 1 && "--dry-run".equals(args[0])) {               // env 줄(ENV NAME=<마스킹한 값>)을 먼저, 그다음 argv 토큰 — 비밀은 출력하지 않는다 (E-20)
            List<String> cmd = buildCommand(args[1], Arrays.asList(args).subList(2, args.length));
            for (java.util.Map.Entry<String, String> e : buildEnv(args[1]).entrySet()) System.out.println("ENV " + e.getKey() + "=" + redact(e.getValue()));
            for (String tok : cmd) System.out.println(tok);
            return;
        }
        if (args.length >= 4 && "--plain-dry-run".equals(args[0])) {        // <tid> <entryStem> <containerJdbcUrl|-> [k=v…] — env·overlay(마스킹)·argv 토큰
            PlainPlan plan = plainPlan(args[1], args[2], "-".equals(args[3]) ? null : args[3], kvArgs(args, 4));
            for (java.util.Map.Entry<String, String> e : plan.env().entrySet()) System.out.println(redact("ENV " + e.getKey() + "=" + e.getValue()));
            for (java.util.Map.Entry<String, java.util.Map<String, String>> f : plan.overlay().entrySet())
                for (java.util.Map.Entry<String, String> e : f.getValue().entrySet()) System.out.println(redact("OVERLAY " + f.getKey() + " " + e.getKey() + "=" + e.getValue()));   // 키 이름 패턴(password 등)으로 값까지 가린다
            for (String tok : plan.command()) System.out.println(tok);
            return;
        }
        if (args.length >= 4 && "--plain-launch".equals(args[0])) {         // <tid> <entryStem> <timeoutSec> [k=v…] — schema 없음(HTTP 전용 진입점)
            long tablesSleep = Long.getLong("bbtg.selftest.tables-sleep-ms", -1L);              // selftest: 응답하지 않는 DB 흉내(스키마 이름 S_<tid>)
            TableLister slow = tablesSleep < 0 ? null : s -> { Thread.sleep(tablesSleep); return J8.listOf("SLOW"); };
            Result r = launchPlain(args[1], args[2], slow == null ? null : "S_" + args[1], null, kvArgs(args, 4), Duration.ofSeconds(Long.parseLong(args[3])), slow);
            System.out.println("EXIT=" + r.exitCode());
            return;
        }
        if (args.length > 2 && "--launch".equals(args[0])) {
            Result r = launch(args[1], Arrays.asList(args).subList(3, args.length), Duration.ofSeconds(Long.parseLong(args[2])));
            System.out.println("EXIT=" + r.exitCode());
        }
    }
}
