package com.example.settle.blackbox;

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

/** 배치를 별도 컨테이너로 1회 실행한다 (bbtg generate-batch-tests 템플릿, Docker 전략). 내부 클래스 import 없음. */
final class BatchLauncher {
    static final int TAIL_LINES = 200;

    record Result(int exitCode, String stdout, String stderr, Duration elapsed) {}

    private BatchLauncher() {}

    static String runId() { return System.getProperty("test.run.id", "local"); }

    /** JVM 전역 일련번호 — 동시에 도는 여러 테스트 클래스가 같은 tid 를 만들지 않도록 BatchLauncher(공유 클래스)가 발급한다. */
    private static final java.util.concurrent.atomic.AtomicInteger SEQ = new java.util.concurrent.atomic.AtomicInteger();

    /** JVM 기동 시각(초, base36 4자리 — 약 19일 주기). 같은 RUN_ID 로 run-batch-job 을 여러 번 돌려도(E2E 반복·assess-mutation)
     *  DB 메타에 남은 이전 JVM 의 실행과 tid(=identity 값) 가 겹치지 않게 한다 — 겹치면 JobInstanceAlreadyComplete·식별 중복이 난다. */
    static final String JVM_NONCE = jvmNonce(System.currentTimeMillis() / 1000);

    static String jvmNonce(long epochSecond) {
        String b36 = Long.toString(Math.floorMod(epochSecond, 36L * 36 * 36 * 36), 36).toUpperCase();
        return "0000".substring(b36.length()) + b36;
    }

    static String nextTid() { return "T" + runId() + JVM_NONCE + String.format("%04d", SEQ.incrementAndGet()); }

    static String containerName(String tid) { return "bbtg-" + runId() + "-" + tid; }

    /** 명령 조립 (순수 함수). argv 는 JSON 배열 문자열 — 공백 포함 경로 안전. */
    static List<String> buildCommand(String tid, List<String> appArgs) {
        List<String> cmd = new ArrayList<>(parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(List.of("--name", containerName(tid), "--label", "bbtg.run=" + runId(), "-e", "JAVA_TOOL_OPTIONS=" + jacoco, "batch"));
        cmd.addAll(appArgs);
        return cmd;
    }

    static Result launch(String tid, List<String> appArgs, Duration timeout) throws IOException, InterruptedException {
        List<String> cmd = buildCommand(tid, appArgs);
        Instant started = Instant.now();
        Process p = new ProcessBuilder(cmd).start();
        TailDrain out = TailDrain.start(p.getInputStream());
        TailDrain err = TailDrain.start(p.getErrorStream());
        if (!p.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS)) {
            p.destroyForcibly();                              // 호스트의 docker compose 클라이언트만 죽는다
            dockerRemove(containerName(tid));                 // 컨테이너는 이름으로 직접 제거 (spec §4.3)
            AssertionError timeoutError = new AssertionError("batch timeout after " + timeout + ": " + appArgs + " (container " + containerName(tid) + " removed)");
            try {
                writeRunRecord(tid, appArgs, -1, started, Instant.now(), out.joinTail(), "TIMEOUT");
            } catch (IOException | RuntimeException recordFailure) {
                timeoutError.addSuppressed(recordFailure);        // 기록 실패가 타임아웃 원인을 가리지 않는다
            }
            throw timeoutError;
        }
        Result r = new Result(p.exitValue(), out.joinTail(), err.joinTail(), Duration.between(started, Instant.now()));
        writeRunRecord(tid, appArgs, r.exitCode(), started, Instant.now(), r.stdout(), "EXITED");
        return r;
    }

    /** 실행 기록 — run-batch-job 이 summary.json(실행 수·시간·max_concurrency) 을 집계한다. 기록 실패는 조용히 넘기지 않는다. */
    static void writeRunRecord(String tid, List<String> appArgs, int exitCode, Instant started, Instant ended, String stdoutTail, String state) throws IOException {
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
        for (int i = 0; i < appArgs.size(); i++) { if (i > 0) sb.append(','); sb.append(jsonStr(appArgs.get(i))); }
        sb.append("],\"exit_code\":").append(exitCode)
          .append(",\"started_at\":").append(jsonStr(started.truncatedTo(java.time.temporal.ChronoUnit.MILLIS).toString()))   // 밀리초로 고정 — Python 3.9 fromisoformat 은 9자리 나노초를 거부
          .append(",\"ended_at\":").append(jsonStr(ended.truncatedTo(java.time.temporal.ChronoUnit.MILLIS).toString()))
          .append(",\"stdout_tail\":").append(jsonStr(stdoutTail)).append(",\"exec_bytes\":").append(execBytes)
          .append(",\"container\":").append(jsonStr(containerName(tid))).append(",\"state\":").append(jsonStr(state)).append('}');
        java.nio.file.Path tmp = d.resolve(tid + ".json.tmp");
        java.nio.file.Files.writeString(tmp, sb.toString(), StandardCharsets.UTF_8);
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

    static void dockerRemove(String name) throws IOException, InterruptedException {
        new ProcessBuilder(dockerBinary(), "rm", "-f", name).redirectErrorStream(true).start().waitFor(30, TimeUnit.SECONDS);
    }

    static String dockerBinary() { return System.getProperty("test.batch.docker-bin", "docker"); }

    /** 꼬리 TAIL_LINES 줄만 유지하며 드레인 — 생산자 속도와 무관하게 메모리 상수.
     *  readLine 이 한 줄을 읽을 때마다 같은 synchronized 블록 안에서 addLast 와 removeFirst 가 함께 일어나므로
     *  deque 길이는 어떤 순간에도 TAIL_LINES+1 을 넘지 않는다 (줄 하나의 최대 길이만 메모리에 비례). */
    static final class TailDrain extends Thread {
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

        String joinTail() throws InterruptedException { super.join(); synchronized (tail) { return String.join("\n", tail); } }
    }

    static List<String> parseJsonArray(String json) {
        // 의존성 없는 최소 파서: ["a","b"] 형식만 (이스케이프 \" 와 \\ 지원)
        List<String> out = new ArrayList<>();
        StringBuilder cur = null;
        for (int i = 0; i < json.length(); i++) {
            char c = json.charAt(i);
            if (cur == null) { if (c == '"') cur = new StringBuilder(); continue; }
            if (c == '\\' && i + 1 < json.length()) { cur.append(json.charAt(++i)); continue; }
            if (c == '"') { out.add(cur.toString()); cur = null; continue; }
            cur.append(c);
        }
        return out;
    }

    /** selftest 전용: --dry-run <tid> <args…> 는 조립된 명령을 한 줄에 하나씩 출력한다. */
    public static void main(String[] args) throws Exception {
        if (args.length > 1 && "--dry-run".equals(args[0])) {
            for (String tok : buildCommand(args[1], Arrays.asList(args).subList(2, args.length))) System.out.println(tok);
            return;
        }
        if (args.length > 2 && "--launch".equals(args[0])) {
            Result r = launch(args[1], Arrays.asList(args).subList(3, args.length), Duration.ofSeconds(Long.parseLong(args[2])));
            System.out.println("EXIT=" + r.exitCode());
        }
    }
}
