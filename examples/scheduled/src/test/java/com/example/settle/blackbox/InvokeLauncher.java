package com.example.settle.blackbox;

import java.io.IOException;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/** 주입 경로: scheduled-inject 서비스로 SUT 를 1회 띄워 bbtg 오버라이드가 대상을 호출하고 종료하게 한다
 *  (bbtg generate-scheduled-tests 템플릿, spec §2.3). BatchLauncher 의 static 헬퍼를 조립한다 (final 이라 상속 불가). 내부 클래스 import 없음. */
final class InvokeLauncher {
    record Invoke(boolean ok, String exceptionFqn, String message, long durationMs, boolean async, long drainedMs) {
        boolean error() { return !ok; }
    }

    record Result(int exitCode, String stdout, String stderr, Duration elapsed, Invoke invoke) {}

    private InvokeLauncher() {}

    /** target = "FQN#method" 또는 "quartz:<group>.<name>". */
    static List<String> buildCommand(String tid, String target, List<String> extraArgs) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(List.of("--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC",
                "-e", "JAVA_TOOL_OPTIONS=" + jacoco, System.getProperty("test.scheduled.inject-service", "scheduled-inject")));
        cmd.add("--spring.main.sources=io.bbtg.override.BbtgOverrideConfig");
        cmd.add("--spring.batch.job.enabled=false");                                                   // REQ-125: 모든 대상
        if (Boolean.parseBoolean(System.getProperty("test.scheduled.quartz-on-classpath", "true")))
            cmd.add("--spring.quartz.auto-startup=false");                                              // REQ-124a: 모든 대상
        if (target.startsWith("quartz:")) cmd.add("--bbtg.quartz.trigger=" + target.substring(7));
        else cmd.add("--bbtg.invoke.target=" + target);
        cmd.add("--bbtg.invoke.exit=true");
        String extra = System.getProperty("test.scheduled.extra-args", "");                            // 3a REQ-253c: 실행기가 넘기는 공통 인자(리스너 자동 기동 차단)
        if (!extra.isBlank()) for (String x : extra.split(",")) if (!x.isBlank()) cmd.add(x.trim());
        cmd.addAll(extraArgs);
        return cmd;
    }

    static Result launch(String tid, String target, List<String> extraArgs, Duration timeout) throws IOException, InterruptedException {
        List<String> cmd = buildCommand(tid, target, extraArgs);
        Instant started = Instant.now();
        Process p = new ProcessBuilder(cmd).start();
        BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
        BatchLauncher.TailDrain err = BatchLauncher.TailDrain.start(p.getErrorStream());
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
        Invoke inv = parseInvoke(so);
        BatchLauncher.writeRunRecord(tid, cmd, p.exitValue(), started, Instant.now(), so, "EXITED");
        if (inv == null)
            throw new AssertionError("호출기 미기동: BBTG_INVOKE 라인 없음 (exit " + p.exitValue() + ") — spring.main.sources/loader.path 적용 여부, injection.supported 확인\n" + BatchLauncher.redact(se));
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
        throw new AssertionError("비동기 미완료: " + countSql + " = " + last + " (기대 " + expected + ", timeout=" + timeout.toSeconds()
                + "s) — @Async 실행기가 Spring 풀이 아니면 호출기가 드레인하지 못한다 (inspect-batch 경고 확인)");
    }

    /** stdout 의 첫 BBTG_INVOKE 라인을 파싱한다. message 는 공백을 포함할 수 있다 (다음 "키=" 앞에서만 끊는다). */
    static Invoke parseInvoke(String stdout) {
        for (String line : stdout.split("\n")) {
            if (!line.startsWith("BBTG_INVOKE ")) continue;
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

    /** selftest: --dry-run <tid> <target> <extraArgs…> | --launch <tid> <target> <timeoutSec> <extraArgs…> */
    public static void main(String[] a) throws Exception {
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
