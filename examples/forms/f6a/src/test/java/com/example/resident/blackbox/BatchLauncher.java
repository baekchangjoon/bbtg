package com.example.resident.blackbox;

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
        return java.util.Map.of("JAVA_TOOL_OPTIONS", (jacoco + jvmProps(tid)).trim());      // -D 는 JVM 옵션 자리 — 앱 인자에 넣지 않는다 (REQ-523a)
    }

    /** 명령 조립 (순수 함수). argv 는 JSON 배열 문자열 — 공백 포함 경로 안전. JAVA_TOOL_OPTIONS 는 이름만(값은 buildEnv). */
    static List<String> buildCommand(String tid, List<String> appArgs) {
        List<String> cmd = new ArrayList<>(parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        buildEnv(tid);                                                            // 허용 문자 검사(fail closed)는 명령 조립 시점에 한다
        cmd.addAll(List.of("--name", containerName(tid), "--label", "bbtg.run=" + runId(), "-e", "JAVA_TOOL_OPTIONS"));
        java.nio.file.Path ov = overlayDir(tid);
        if (ov != null && java.nio.file.Files.isDirectory(ov)) cmd.addAll(List.of("-v", ov + ":/bbtg-overlay:ro"));
        cmd.add("batch");
        cmd.addAll(appArgs);
        return cmd;
    }

    static Result launch(String tid, List<String> appArgs, Duration timeout) throws IOException, InterruptedException {
        List<String> cmd = buildCommand(tid, appArgs);
        Instant started = Instant.now();
        ProcessBuilder pb = new ProcessBuilder(cmd);
        pb.environment().putAll(buildEnv(tid));
        Process p = pb.start();
        TailDrain out = TailDrain.start(p.getInputStream());
        TailDrain err = TailDrain.start(p.getErrorStream());
        boolean exited = false;
        String rmProblem = null;
        try {
            exited = p.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS);
        } finally {
            if (!exited) {                                    // 타임아웃이든 InterruptedException 이든 어떤 경로에서도 정리한다
                p.destroyForcibly();                          // 호스트의 docker compose 클라이언트만 죽는다
                rmProblem = dockerRemove(containerName(tid)); // 컨테이너는 이름으로 직접 제거 (spec §4.3)
            }
        }
        if (!exited) {
            AssertionError timeoutError = new AssertionError("batch timeout after " + timeout + ": " + redact(String.valueOf(appArgs))
                    + " (container " + containerName(tid) + (rmProblem == null ? " removed)" : " rm failed)"));
            if (rmProblem != null) {
                timeoutError.addSuppressed(new IOException(rmProblem));   // 정리 실패를 숨기지 않는다 — 누수 게이트가 잔존을 다시 확인한다
            }
            try {
                writeRunRecord(tid, appArgs, -1, started, Instant.now(), out.joinTail(), "TIMEOUT", true, false);   // forced: 타임아웃으로 강제 종료
            } catch (IOException | RuntimeException recordFailure) {
                timeoutError.addSuppressed(recordFailure);        // 기록 실패가 타임아웃 원인을 가리지 않는다
            }
            throw timeoutError;
        }
        Result r = new Result(p.exitValue(), out.joinTail(), err.joinTail(), Duration.between(started, Instant.now()));
        writeRunRecord(tid, appArgs, r.exitCode(), started, Instant.now(), r.stdout(), "EXITED");
        return r;
    }

    private static final java.util.regex.Pattern JVM_KEY = java.util.regex.Pattern.compile("[A-Za-z0-9._-]+");
    private static final java.util.regex.Pattern JVM_VALUE = java.util.regex.Pattern.compile("[A-Za-z0-9._:/?&=%@+,-]+");
    private static final java.util.regex.Pattern SECRET_KEY = java.util.regex.Pattern.compile("(?i).*(password|passwd|pwd|secret|token|credential).*");

    /** 마지막 실행 기록 — removeOverlay 실패 시 같은 기록을 leak:true 로 다시 쓴다 (spec §11). */
    private record Rec(List<String> args, int exitCode, Instant started, Instant ended, String tail, String state, boolean forced) {}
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
        return jvmPropsOf(parseJsonObject(requiredSetting("test.batch.jvm-props", "{}")), tid, java.util.Set.of());
    }

    /** {키: 값} → " -Dk=v…" — jvmProps 와 같은 허용 문자 검사·문구. extraSecretKeys 의 값은 거부 메시지에서 가린다 (4b ScheduledLauncher 비 Boot 주입이 함께 쓴다). */
    static String jvmPropsOf(java.util.Map<String, String> props, String tid, java.util.Set<String> extraSecretKeys) {
        StringBuilder sb = new StringBuilder();
        for (java.util.Map.Entry<String, String> e : props.entrySet()) {
            String key = e.getKey(), value = e.getValue().replace("${TID}", tid);
            if (!JVM_KEY.matcher(key).matches()) throw new IllegalArgumentException("JAVA_TOOL_OPTIONS 키 허용 문자 밖: " + key);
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
        java.nio.file.Files.writeString(target, content.replace("${TID}", tid), StandardCharsets.UTF_8);
        return target;
    }

    /** overlay 디렉터리 삭제. 실패하면 경고 + run record leak:true 를 남기고 false — 누수 게이트가 잔존을 다시 본다 (spec §11, REQ-524a). */
    static boolean removeOverlay(String tid) {
        java.nio.file.Path dir = overlayDir(tid);
        if (dir == null || !java.nio.file.Files.exists(dir)) return true;
        try (java.util.stream.Stream<java.nio.file.Path> walk = java.nio.file.Files.walk(dir)) {
            for (java.nio.file.Path p : walk.sorted(java.util.Comparator.reverseOrder()).toList()) java.nio.file.Files.delete(p);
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
            writeRunRecord(tid, r.args(), r.exitCode(), r.started(), r.ended(), r.tail(), r.state(), r.forced(), true);
            return;
        }
        String dir = System.getProperty("test.batch.run-dir", "");
        if (dir.isEmpty()) return;                            // run-batch-job 밖(IDE 단독 실행)에서는 기록하지 않는다
        java.nio.file.Path d = java.nio.file.Paths.get(dir);
        java.nio.file.Files.createDirectories(d);
        java.nio.file.Path tmp = d.resolve(tid + ".leak.tmp");
        java.nio.file.Files.writeString(tmp, "{\"tid\":" + jsonStr(tid) + ",\"leak\":true}", StandardCharsets.UTF_8);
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
        LAST.put(tid, new Rec(List.copyOf(appArgs), exitCode, started, ended, stdoutTail, state, forced));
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
          .append(",\"forced\":").append(forced).append(",\"leak\":").append(leak).append('}');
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
        if (args.length > 2 && "--launch".equals(args[0])) {
            Result r = launch(args[1], Arrays.asList(args).subList(3, args.length), Duration.ofSeconds(Long.parseLong(args[2])));
            System.out.println("EXIT=" + r.exitCode());
        }
    }
}
