package com.example.resident.blackbox;
// bbtg-support-version: 4d

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.concurrent.TimeUnit;
import java.util.stream.Collectors;

/** 주입 경로: scheduled-inject 서비스로 SUT 를 1회 띄워 bbtg 오버라이드가 대상을 호출하고 종료하게 한다
 *  (bbtg generate-scheduled-tests 템플릿, spec §2.3). BatchLauncher 의 static 헬퍼를 조립한다 (final 이라 상속 불가). 내부 클래스 import 없음. */
final class InvokeLauncher {
    /** BBTG_INVOKE 결과 (4d: record → final class, Java 8 — 접근자 이름·record 형식 equals/hashCode/toString 유지). */
    static final class Invoke {
        private final boolean ok;
        private final String exceptionFqn;
        private final String message;
        private final long durationMs;
        private final boolean async;
        private final long drainedMs;

        Invoke(boolean ok, String exceptionFqn, String message, long durationMs, boolean async, long drainedMs) {
            this.ok = ok; this.exceptionFqn = exceptionFqn; this.message = message; this.durationMs = durationMs; this.async = async; this.drainedMs = drainedMs;
        }

        boolean ok() { return ok; }
        String exceptionFqn() { return exceptionFqn; }
        String message() { return message; }
        long durationMs() { return durationMs; }
        boolean async() { return async; }
        long drainedMs() { return drainedMs; }
        boolean error() { return !ok; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Invoke)) return false;
            Invoke x = (Invoke) o;
            return ok == x.ok && durationMs == x.durationMs && async == x.async && drainedMs == x.drainedMs
                    && Objects.equals(exceptionFqn, x.exceptionFqn) && Objects.equals(message, x.message);
        }
        @Override public int hashCode() { return Objects.hash(ok, exceptionFqn, message, durationMs, async, drainedMs); }
        @Override public String toString() {
            return "Invoke[ok=" + ok + ", exceptionFqn=" + exceptionFqn + ", message=" + message + ", durationMs=" + durationMs + ", async=" + async
                    + ", drainedMs=" + drainedMs + "]";
        }
    }

    /** 주입 실행 결과 (4d: record → final class). */
    static final class Result {
        private final int exitCode;
        private final String stdout;
        private final String stderr;
        private final Duration elapsed;
        private final Invoke invoke;

        Result(int exitCode, String stdout, String stderr, Duration elapsed, Invoke invoke) {
            this.exitCode = exitCode; this.stdout = stdout; this.stderr = stderr; this.elapsed = elapsed; this.invoke = invoke;
        }

        int exitCode() { return exitCode; }
        String stdout() { return stdout; }
        String stderr() { return stderr; }
        Duration elapsed() { return elapsed; }
        Invoke invoke() { return invoke; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Result)) return false;
            Result x = (Result) o;
            return exitCode == x.exitCode && Objects.equals(stdout, x.stdout) && Objects.equals(stderr, x.stderr) && Objects.equals(elapsed, x.elapsed)
                    && Objects.equals(invoke, x.invoke);
        }
        @Override public int hashCode() { return Objects.hash(exitCode, stdout, stderr, elapsed, invoke); }
        @Override public String toString() {
            return "Result[exitCode=" + exitCode + ", stdout=" + stdout + ", stderr=" + stderr + ", elapsed=" + elapsed + ", invoke=" + invoke + "]";
        }
    }

    /** bbtg agent 부착 — cfg(이 tid 의 설정 파일, 실행 뒤 삭제), mounts(서비스 이름 앞 -v 들), javaOpt(-javaagent:…). (4d: record → final class) */
    static final class AgentAttach {
        private final Path cfg;
        private final List<String> mounts;
        private final String javaOpt;

        AgentAttach(Path cfg, List<String> mounts, String javaOpt) { this.cfg = cfg; this.mounts = mounts; this.javaOpt = javaOpt; }

        Path cfg() { return cfg; }
        List<String> mounts() { return mounts; }
        String javaOpt() { return javaOpt; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof AgentAttach)) return false;
            AgentAttach x = (AgentAttach) o;
            return Objects.equals(cfg, x.cfg) && Objects.equals(mounts, x.mounts) && Objects.equals(javaOpt, x.javaOpt);
        }
        @Override public int hashCode() { return Objects.hash(cfg, mounts, javaOpt); }
        @Override public String toString() { return "AgentAttach[cfg=" + cfg + ", mounts=" + mounts + ", javaOpt=" + javaOpt + "]"; }
    }

    private InvokeLauncher() {}

    /** 주입 호출 명세 — 서비스·소스·공통 인자·대상 인자·파싱 접두. 2차(scheduledSpec)와 3b(dbjob-isolated) 가 같은 조립/실행 경로를 쓴다.
     *  argv 순서: [launch-argv… --name… 서비스] sources commonArgs targetArgs extra-args extraArgs.
     *  parsePrefix: 결과 라인 "BBTG_INVOKE target=" 뒤에 요구하는 접두 (null = 첫 BBTG_INVOKE 라인). */
    static final class Spec {
        private final String service;
        private final String sources;
        private final List<String> targetArgs;
        private final List<String> commonArgs;
        private final String parsePrefix;

        Spec(String service, String sources, List<String> targetArgs, List<String> commonArgs, String parsePrefix) {
            this.service = service; this.sources = sources; this.targetArgs = targetArgs; this.commonArgs = commonArgs; this.parsePrefix = parsePrefix;
        }

        String service() { return service; }
        String sources() { return sources; }
        List<String> targetArgs() { return targetArgs; }
        List<String> commonArgs() { return commonArgs; }
        String parsePrefix() { return parsePrefix; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Spec)) return false;
            Spec x = (Spec) o;
            return Objects.equals(service, x.service) && Objects.equals(sources, x.sources) && Objects.equals(targetArgs, x.targetArgs)
                    && Objects.equals(commonArgs, x.commonArgs) && Objects.equals(parsePrefix, x.parsePrefix);
        }
        @Override public int hashCode() { return Objects.hash(service, sources, targetArgs, commonArgs, parsePrefix); }
        @Override public String toString() {
            return "Spec[service=" + service + ", sources=" + sources + ", targetArgs=" + targetArgs + ", commonArgs=" + commonArgs + ", parsePrefix=" + parsePrefix + "]";
        }
    }

    /** 2차 명세. target = "FQN#method" 또는 "quartz:<group>.<name>". 값은 기존 buildCommand 가 넣던 것 그대로다. */
    static Spec scheduledSpec(String target) {
        List<String> common = new ArrayList<>();
        common.add("--spring.batch.job.enabled=false");                                                // REQ-125: 모든 대상
        if (Boolean.parseBoolean(System.getProperty("test.scheduled.quartz-on-classpath", "true")))
            common.add("--spring.quartz.auto-startup=false");                                           // REQ-124a: 모든 대상
        List<String> targetArgs = new ArrayList<>();
        if (target.startsWith("quartz:")) targetArgs.add("--bbtg.quartz.trigger=" + target.substring(7));
        else targetArgs.add("--bbtg.invoke.target=" + target);
        targetArgs.add("--bbtg.invoke.exit=true");
        return new Spec(System.getProperty("test.scheduled.inject-service", "scheduled-inject"), "io.bbtg.override.BbtgOverrideConfig",
                targetArgs, common, null);
    }

    static List<String> buildCommand(String tid, String target, List<String> extraArgs) {
        return buildCommand(tid, scheduledSpec(target), extraArgs);
    }

    static List<String> buildCommand(String tid, Spec spec, List<String> extraArgs) {
        return buildCommand(tid, spec, extraArgs, null);
    }

    /** agent != null 이면 Boot F7 경로(ScheduledLauncher.dockerCommand)와 같은 순서: JAVA_TOOL_OPTIONS = <jacoco> <-javaagent…>, mounts 는 서비스 이름 앞.
     *  agent == null 이면 기존 argv 와 바이트 단위로 같다 (invoke_argv_golden). */
    static List<String> buildCommand(String tid, Spec spec, List<String> extraArgs, AgentAttach agent) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(J8.listOf("--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC",
                "-e", "JAVA_TOOL_OPTIONS=" + (agent == null ? jacoco : (jacoco + " " + agent.javaOpt()).trim())));
        if (agent != null) cmd.addAll(agent.mounts());
        cmd.add(spec.service());
        cmd.add("--spring.main.sources=" + spec.sources());
        cmd.addAll(spec.commonArgs());
        cmd.addAll(spec.targetArgs());
        String extra = System.getProperty("test.scheduled.extra-args", "");                            // 3a REQ-253c: 실행기가 넘기는 공통 인자(리스너 자동 기동 차단)
        if (!J8.isBlank(extra)) for (String x : extra.split(",")) if (!J8.isBlank(x)) cmd.add(x.trim());
        cmd.addAll(extraArgs);
        return cmd;
    }

    /** 2차 주입 경로. batch-map 의 이 대상 진입점이 injection.mode=agent(F6c 대상 + F7 동거 suppress, spec §9.1·원장 2026-10-23)이면
     *  bbtg agent 를 붙이고, 이 tid 의 agent 설정 파일은 성공·실패·타임아웃 모든 경로에서 지운다. */
    static Result launch(String tid, String target, List<String> extraArgs, Duration timeout) throws IOException, InterruptedException {
        Map<String, Object> entry = scheduledEntry(target);
        AgentAttach agent = entry != null && "agent".equals(MiniJson.str(MiniJson.map(entry.get("injection")).get("mode"))) ? attachAgent(tid, entry) : null;
        try {
            return launch(tid, scheduledSpec(target), target, extraArgs, timeout, agent);
        } finally {
            if (agent != null) deleteQuietly(agent.cfg(), tid);                                         // 삭제 실패가 Result·원래 예외를 가리지 않는다 (final review #2)
        }
    }

    /** agent 설정 삭제 — ScheduledLauncher.deleteQuietly 와 같은 동작: 실패하면 경고 + run record leak:true (spec §12), 예외는 삼킨다. */
    private static void deleteQuietly(Path cfg, String tid) {
        try {
            Files.deleteIfExists(cfg);
        } catch (IOException | RuntimeException e) {
            System.err.println("WARN agent 설정 삭제 실패 " + cfg + ": " + e);
            try {
                BatchLauncher.markLeak(tid);
            } catch (IOException | RuntimeException f) {
                System.err.println("WARN leak 기록 실패: " + f);
            }
        }
    }

    /** 출력 꼬리 읽기 (공용 TailDrain 과 AgentDrain 공통). */
    @FunctionalInterface
    private interface Drain { String joinTail() throws InterruptedException; }

    /** agent 부착 실행 전용 drain — 공용 TailDrain 과 같은 꼬리(TAIL_LINES)·유계 join 에 더해, 꼬리에서 밀려나도 남는 첫 agent 오류 신호 줄(sticky).
     *  공용 BatchLauncher.TailDrain 은 건드리지 않는다(1차·3b 사본 바이트 불변). */
    private static final class AgentDrain extends Thread {
        private final java.io.InputStream in;
        private final java.util.ArrayDeque<String> tail = new java.util.ArrayDeque<>();
        private volatile String firstMatch;

        private AgentDrain(java.io.InputStream in) { this.in = in; setDaemon(true); }

        static AgentDrain start(java.io.InputStream in) { AgentDrain d = new AgentDrain(in); d.start(); return d; }

        @Override public void run() {
            try (java.io.BufferedReader r = new java.io.BufferedReader(new java.io.InputStreamReader(in, java.nio.charset.StandardCharsets.UTF_8))) {
                for (String line; (line = r.readLine()) != null; ) {
                    if (firstMatch == null && isAgentErrorLine(line)) firstMatch = line;
                    synchronized (tail) { tail.addLast(line); if (tail.size() > BatchLauncher.TAIL_LINES) tail.removeFirst(); }
                }
            } catch (IOException ignored) { /* 프로세스 종료 시 스트림이 닫힌다 */ }
        }

        String joinTail() throws InterruptedException { super.join(BatchLauncher.TailDrain.JOIN_MILLIS); synchronized (tail) { return String.join("\n", tail); } }

        String firstMatch() { return firstMatch; }
    }

    /** agent 오류 신호 줄 — ScheduledLauncher.isAgentErrorLine 과 같은 규칙 (InvokeLauncher 만 복사하는 3b 사본도 컴파일되게 따로 둔다). */
    static boolean isAgentErrorLine(String line) {
        return line.contains("BBTG_AGENT error=") || (line.contains("BBTG_AGENT quartz ") && line.contains(" result=error:"));
    }

    static Result launch(String tid, Spec spec, List<String> extraArgs, Duration timeout) throws IOException, InterruptedException {
        return launch(tid, spec, String.join(" ", spec.targetArgs()), extraArgs, timeout, null);
    }

    /** batch-map 디렉터리(test.scheduled.batch-map-dir)에서 kind=scheduled_method·name=target 인 진입점. 항목이 없으면 null(2차 batch-map 과 같은 동작).
     *  프로퍼티를 지정하지 않았고 기본 디렉터리(.bbtg/artifacts/batch-map)도 없으면 null(batch-map 미구성 — agent 없이 2차 argv 그대로).
     *  fail closed (IllegalStateException, docker 실행 전): 프로퍼티로 지정한 디렉터리가 없음, index.json 이 아닌 .json 을 파싱할 수 없음
     *  (agent 가 필요한 F6c 대상을 조용히 agent 없이 띄우지 않는다), 같은 대상 진입점이 둘 이상. */
    static Map<String, Object> scheduledEntry(String target) throws IOException {
        String configured = System.getProperty("test.scheduled.batch-map-dir");
        Path dir = Paths.get(configured != null ? configured : ".bbtg/artifacts/batch-map");
        if (target.startsWith("quartz:")) return null;
        if (!Files.isDirectory(dir)) {
            if (configured != null) throw new IllegalStateException("test.scheduled.batch-map-dir 디렉터리가 없다: " + dir + " (inspect-batch 산출 경로 확인)");
            return null;
        }
        List<Path> files;
        try (java.util.stream.Stream<Path> s = Files.list(dir)) {
            files = s.filter(f -> f.getFileName().toString().endsWith(".json") && !"index.json".equals(f.getFileName().toString())).sorted().collect(Collectors.toList());
        }
        Map<String, Object> found = null;
        Path foundFile = null;
        for (Path f : files) {
            Map<String, Object> e;
            try {
                e = MiniJson.parse(J8.readString(f));
            } catch (RuntimeException unreadable) {                                    // 대상 진입점일 수 있다 — 건너뛰면 agent 없이 띄우는 fail-open
                throw new IllegalStateException("batch-map 파일을 파싱할 수 없다: " + f + " (" + unreadable.getMessage() + ")", unreadable);
            }
            if (!"scheduled_method".equals(MiniJson.str(e.get("kind"))) || !target.equals(MiniJson.str(e.get("name")))) continue;
            if (found != null) throw new IllegalStateException("batch-map 에 " + target + " 진입점이 둘 이상: " + foundFile + ", " + f);
            found = e;
            foundFile = f;
        }
        return found;
    }

    /** agent 설정 쓰기·마운트는 ScheduledLauncher 와 같은 코드(serializeAgent·writeAgentConfig·agentMounts)를 쓴다. InvokeLauncher 만 복사하는 프로젝트(3b dbjob)도
     *  컴파일되도록 직접 참조 대신 같은 패키지의 ScheduledLauncher 를 이름으로 찾는다 — 없으면 fail closed. */
    static AgentAttach attachAgent(String tid, Map<String, Object> entry) throws IOException {
        Object[] r;
        try {
            String self = InvokeLauncher.class.getName();                                    // Class.getPackageName 대응 (Java 8) — 기본 패키지면 ""
            String pkg = self.lastIndexOf('.') < 0 ? "" : self.substring(0, self.lastIndexOf('.'));
            java.lang.reflect.Method m = Class.forName(pkg + ".ScheduledLauncher")
                    .getDeclaredMethod("invokeAgent", String.class, Map.class);
            r = (Object[]) m.invoke(null, tid, entry);
        } catch (java.lang.reflect.InvocationTargetException e) {
            if (e.getCause() instanceof IOException) throw (IOException) e.getCause();
            if (e.getCause() instanceof RuntimeException) throw (RuntimeException) e.getCause();
            throw new IllegalStateException(e.getCause());
        } catch (ReflectiveOperationException e) {
            throw new IllegalStateException("injection.mode=agent 진입점인데 ScheduledLauncher 지원 클래스가 없다 (generate-scheduled-tests 템플릿 복사 확인): " + e);
        }
        @SuppressWarnings("unchecked") List<String> mounts = (List<String>) r[1];
        return new AgentAttach((Path) r[0], mounts, (String) r[2]);
    }

    /** label: 타임아웃 메시지에 쓰는 대상 표기 (redact 대상). */
    private static Result launch(String tid, Spec spec, String target, List<String> extraArgs, Duration timeout, AgentAttach agent)
            throws IOException, InterruptedException {
        List<String> cmd = buildCommand(tid, spec, extraArgs, agent);
        Instant started = Instant.now();
        Process p = new ProcessBuilder(cmd).start();
        Drain out, err;
        AgentDrain agentOut = null, agentErr = null;
        if (agent == null) {                                                     // agent 없음: 기존 공용 TailDrain 그대로 (2차·3b 동작 불변)
            BatchLauncher.TailDrain o = BatchLauncher.TailDrain.start(p.getInputStream()), e = BatchLauncher.TailDrain.start(p.getErrorStream());
            out = o::joinTail;
            err = e::joinTail;
        } else {                                                                 // agent 부착: 꼬리와 무관하게 첫 오류 신호 줄을 붙잡는다 (final re-review a)
            agentOut = AgentDrain.start(p.getInputStream());
            agentErr = AgentDrain.start(p.getErrorStream());
            out = agentOut::joinTail;
            err = agentErr::joinTail;
        }
        boolean exited = false;
        String rmProblem = null;
        try {
            exited = p.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } finally {
            if (!exited) {                                                       // 타임아웃이든 인터럽트든 정리한다 (1차 경로와 동일)
                p.destroyForcibly();
                rmProblem = BatchLauncher.dockerRemove(BatchLauncher.containerName(tid));
            }
        }
        if (!exited) {
            AssertionError e = new AssertionError("batch timeout after " + timeout + ": " + BatchLauncher.redact(target)
                    + " (container " + BatchLauncher.containerName(tid) + (rmProblem == null ? " removed)" : " rm failed)"));
            if (rmProblem != null) e.addSuppressed(new IOException(rmProblem));
            try {
                BatchLauncher.writeRunRecord(tid, cmd, -1, started, Instant.now(), out.joinTail(), "TIMEOUT");
            } catch (IOException | RuntimeException f) {
                e.addSuppressed(f);
            }
            throw e;
        }
        String so = out.joinTail(), se = err.joinTail();
        Invoke inv = parseInvoke(so, spec.parsePrefix());
        BatchLauncher.writeRunRecord(tid, cmd, p.exitValue(), started, Instant.now(), so, "EXITED");
        if (agent != null) {                                                     // 실행 뒤: 무력화(suppress·pause) 실패도 fail closed (final review #1). 컨테이너는 --rm 으로 이미 없다
            String hit = agentErr.firstMatch() != null ? agentErr.firstMatch() : agentOut.firstMatch();   // agent 신호는 stderr — stdout(TTY 병합)도 본다
            if (hit != null) throw new AssertionError("agent neutralization failed: " + BatchLauncher.redact(hit));
        }
        if (inv == null) throw notStarted(p.exitValue(), spec.parsePrefix(), se);
        return new Result(p.exitValue(), so, se, Duration.between(started, Instant.now()), inv);
    }

    /** 주입 경로 완료 판정(@Async 대상 — 호출기가 드레인하지 못하는 실행기 대비, spec §4.6 asyncPath): countSql 결과가 expected 가 될 때까지 500ms 폴링.
     *  컨테이너는 이미 종료됐으므로 정리할 것이 없다. 타임아웃이면 AssertionError("비동기 미완료: …"). */
    static void awaitDb(SchemaDb db, String countSql, long expected, Duration timeout) throws Exception {
        Instant deadline = Instant.now().plus(timeout);
        long last = -1;
        while (Instant.now().isBefore(deadline)) {
            last = db.count(countSql);
            if (last == expected) return;
            Thread.sleep(500);
        }
        throw new AssertionError("비동기 미완료: " + countSql + " = " + last + " (기대 " + expected + ", timeout=" + timeout.getSeconds()
                + "s) — @Async 실행기가 Spring 풀이 아니면 호출기가 드레인하지 못한다 (inspect-batch 경고 확인)");
    }

    /** REQ-340b: 접두 일치 BBTG_INVOKE 라인이 없을 때의 오류. */
    static AssertionError notStarted(int exit, String prefix, String stderr) {
        return new AssertionError("호출기 미기동: BBTG_INVOKE 라인 없음" + (prefix == null ? "" : " (target=" + prefix + "…)") + " (exit " + exit
                + ") — spring.main.sources/loader.path 적용 여부, injection.supported 확인\n" + BatchLauncher.redact(stderr));
    }

    static Invoke parseInvoke(String stdout) {
        return parseInvoke(stdout, null);
    }

    /** stdout 의 BBTG_INVOKE 라인을 파싱한다. targetPrefix 가 null 이면 첫 라인, 아니면 "BBTG_INVOKE target=" + prefix 로 시작하는 첫 라인
     *  (없으면 null). message 는 공백을 포함할 수 있다 (다음 "키=" 앞에서만 끊는다). */
    static Invoke parseInvoke(String stdout, String targetPrefix) {
        String wanted = targetPrefix == null ? "BBTG_INVOKE " : "BBTG_INVOKE target=" + targetPrefix;
        for (String line : stdout.split("\n")) {
            if (!line.startsWith(wanted)) continue;
            Map<String, String> kv = new HashMap<>();
            for (String tok : line.substring(12).split(" (?=\\w+=)")) {
                int i = tok.indexOf('=');
                if (i > 0) kv.put(tok.substring(0, i), tok.substring(i + 1));
            }
            return new Invoke("OK".equals(kv.get("result")), kv.get("exception"), kv.get("message"),
                    Long.parseLong(kv.getOrDefault("durationMs", "0")), "true".equals(kv.get("async")), Long.parseLong(kv.getOrDefault("drainedMs", "0")));
        }
        return null;
    }

    /** selftest: --dry-run <tid> <target> <extraArgs…> | --launch <tid> <target> <timeoutSec> <extraArgs…>
     *  | --parse-invoke <prefix|-> (stdin → "ok=<bool> exception=<값|null>", 접두 일치 줄 없으면 stderr 메시지 + exit 1) */
    public static void main(String[] a) throws Exception {
        if (a.length == 2 && "--parse-invoke".equals(a[0])) {
            String in = new String(J8.readAllBytes(System.in), java.nio.charset.StandardCharsets.UTF_8);
            String prefix = "-".equals(a[1]) ? null : a[1];
            Invoke inv = parseInvoke(in, prefix);
            if (inv == null) {
                System.err.println(notStarted(0, prefix, "").getMessage());
                System.exit(1);
            }
            System.out.println("ok=" + inv.ok() + " exception=" + inv.exceptionFqn());
            return;
        }
        if (a.length >= 3 && "--dry-run".equals(a[0])) {
            for (String tok : buildCommand(a[1], a[2], Arrays.asList(a).subList(3, a.length))) System.out.println(tok);
            return;
        }
        if (a.length >= 4 && "--launch".equals(a[0])) {
            Result r = launch(a[1], a[2], Arrays.asList(a).subList(4, a.length), Duration.ofSeconds(Long.parseLong(a[3])));
            System.out.println("EXIT=" + r.exitCode() + " OK=" + r.invoke().ok());
        }
    }
}
