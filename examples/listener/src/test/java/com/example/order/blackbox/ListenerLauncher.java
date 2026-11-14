package com.example.order.blackbox;
// bbtg-support-version: 4d

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.channels.FileChannel;
import java.nio.channels.FileLock;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.BlockingQueue;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.locks.ReentrantLock;
import java.util.regex.Pattern;

/** 폴백 인스턴스 (isolated_instance, spec §3.3): 테스트마다 listener-isolated 서비스를 띄워 목적지 <원래>.<tid>·group <원래>.<tid> 로
 *  대상 리스너만 기동한다 (bbtg generate-listener-tests 템플릿). 테스트별 스키마는 바깥 try 의 TestSchema 가 맡는다 (LB6).
 *  브로커 자원은 생성 전에 run 레지스트리(test.listener.resources)에 '+' 로 예약하고, close 에서 지운 뒤 '-' 로 해제한다. 내부 클래스 import 없음. */
final class ListenerLauncher implements AutoCloseable {
    private static final ReentrantLock REG_LOCK = new ReentrantLock();
    static final String READY = "BBTG_LISTENER_READY";
    static final String SERVICE = "listener-isolated";
    static final String SOURCES = "--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.ListenerIsolationConfig";
    static final int GROUP_DELETE_ATTEMPTS = 20;
    static final long GROUP_DELETE_INTERVAL_MS = 500;

    /** 순수 계획 — batch-map + tid + extraArgs 로 정해지는 모든 값. sharedNames 는 tid 범위가 아닌(지우면 안 되는) 원래·하드코딩 목적지. */
    static final class Plan {
        private final String tid;
        private final String broker;
        private final String original;
        private final String destination;
        private final String originalGroup;
        private final String group;
        private final String vhost;
        private final Map<String, Object> queueArguments;
        private final List<String> reservations;
        private final List<String> appArgs;
        private final List<String> sharedNames;

        Plan(String tid, String broker, String original, String destination, String originalGroup, String group,
             String vhost, Map<String, Object> queueArguments, List<String> reservations, List<String> appArgs, List<String> sharedNames) {
            this.tid = tid;
            this.broker = broker;
            this.original = original;
            this.destination = destination;
            this.originalGroup = originalGroup;
            this.group = group;
            this.vhost = vhost;
            this.queueArguments = queueArguments;
            this.reservations = reservations;
            this.appArgs = appArgs;
            this.sharedNames = sharedNames;
        }

        String tid() { return tid; }
        String broker() { return broker; }
        String original() { return original; }
        String destination() { return destination; }
        String originalGroup() { return originalGroup; }
        String group() { return group; }
        String vhost() { return vhost; }
        Map<String, Object> queueArguments() { return queueArguments; }
        List<String> reservations() { return reservations; }
        List<String> appArgs() { return appArgs; }
        List<String> sharedNames() { return sharedNames; }

        boolean kafka() { return "kafka".equals(broker); }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Plan)) return false;
            Plan other = (Plan) o;
            return java.util.Objects.equals(tid, other.tid)
                && java.util.Objects.equals(broker, other.broker)
                && java.util.Objects.equals(original, other.original)
                && java.util.Objects.equals(destination, other.destination)
                && java.util.Objects.equals(originalGroup, other.originalGroup)
                && java.util.Objects.equals(group, other.group)
                && java.util.Objects.equals(vhost, other.vhost)
                && java.util.Objects.equals(queueArguments, other.queueArguments)
                && java.util.Objects.equals(reservations, other.reservations)
                && java.util.Objects.equals(appArgs, other.appArgs)
                && java.util.Objects.equals(sharedNames, other.sharedNames);
        }

        @Override public int hashCode() { return java.util.Objects.hash(tid, broker, original, destination, originalGroup, group, vhost, queueArguments, reservations, appArgs, sharedNames); }

        @Override public String toString() { return "Plan[tid=" + tid + ", broker=" + broker + ", original=" + original + ", destination=" + destination + ", originalGroup=" + originalGroup + ", group=" + group + ", vhost=" + vhost + ", queueArguments=" + queueArguments + ", reservations=" + reservations + ", appArgs=" + appArgs + ", sharedNames=" + sharedNames + "]"; }
    }

    /** 부수효과 경계 — 실제 실행(RealOps)과 selftest dry-run(DryOps)이 같은 순서 코드를 탄다. */
    interface Ops {
        void registry(String line) throws IOException;
        void createDestination(Plan p) throws IOException, InterruptedException;
        void run(List<String> cmd, String name) throws IOException, InterruptedException;
        void awaitReady(String name, Duration allowance) throws IOException, InterruptedException;
        void record(Plan p, String state, Instant started, String tail) throws IOException;
        void dockerStop(String name) throws IOException, InterruptedException;
        String dockerRm(String name);
        Collection<String> listDestinations(Plan p) throws IOException, InterruptedException;
        void deleteDestination(Plan p, String name) throws IOException, InterruptedException;
        /** Kafka consumer group 목록 — @RetryableTopic 재시도·DLT 컨테이너의 파생 group(<g>-retry….<tid>, <g>-dlt.<tid>)까지 찾으려고 쓴다. */
        Collection<String> listGroups(Plan p) throws IOException, InterruptedException;
        boolean deleteGroup(String group) throws InterruptedException;
        void closeClients();
    }

    private final Plan plan;
    private final Ops ops;
    private final String name;
    private final List<String> reserved = new ArrayList<>();
    private Instant started = Instant.now();
    private boolean closed;

    private ListenerLauncher(Plan plan, Ops ops) { this.plan = plan; this.ops = ops; this.name = BatchLauncher.containerName(plan.tid()); }

    String destination() { return plan.destination(); }
    /** Kafka consumer group <원래>.<tid> (Rabbit 이면 null). */
    String group() { return plan.group(); }
    String containerName() { return name; }

    // ------------------------------------------------------------------ 계획 (순수)

    static Plan plan(String tid, Map<String, Object> entry, List<String> extraArgs) {
        String broker = MiniJson.str(entry.get("broker"));
        Map<String, Object> dest = MiniJson.map(entry.get("destination"));
        String original = MiniJson.str(dest.get("name"));
        String property = MiniJson.str(dest.get("property"));
        if (original == null || property == null || !Boolean.TRUE.equals(dest.get("externalized")))
            throw new AssertionError("목적지 비외부화 — isolated_instance 폴백 불가: " + original + " (batch-map destination.property 없음) — serialized 로 생성");
        String destination = original + "." + tid;
        List<String> reservations = new ArrayList<>();
        List<String> shared = new ArrayList<>();
        shared.add(original);
        String originalGroup = null, group = null, vhost = "/";
        Map<String, Object> queueArgs = new LinkedHashMap<>();
        if ("kafka".equals(broker)) {
            originalGroup = MiniJson.str(MiniJson.map(entry.get("group")).get("id"));
            if (originalGroup == null || originalGroup.isEmpty() || "unknown".equals(originalGroup))
                throw new AssertionError("consumer group 미해석 — isolated_instance 폴백 불가: " + entry.get("name"));
            group = originalGroup + "." + tid;
            reservations.add("+kafka-topic:" + destination);
            String dlt = MiniJson.str(MiniJson.map(MiniJson.map(entry.get("error_handling")).get("dlt")).get("topic"));
            if (dlt != null) {
                if ((original + ".DLT").equals(dlt)) reservations.add("+kafka-topic:" + destination + ".DLT");   // 기본 DeadLetterPublishingRecoverer 규칙만 파생
                shared.add(dlt);
            }
            reservations.add("+kafka-group:" + group);
        } else if ("rabbitmq".equals(broker)) {
            Map<String, Object> rabbit = MiniJson.map(entry.get("rabbit"));
            Map<String, Object> routes = MiniJson.map(rabbit.get("routes"));
            String v = MiniJson.str(MiniJson.map(routes.get("input")).get("vhost"));
            if (v != null && !v.isEmpty()) vhost = v;
            queueArgs.putAll(MiniJson.map(rabbit.get("queue_arguments")));
            for (String w : new String[]{"dlq", "reply"}) {
                String q = MiniJson.str(MiniJson.map(routes.get(w)).get("queue"));
                if (q != null) shared.add(q);
            }
            reservations.add("+rabbit-queue:" + destination);
        } else {
            throw new AssertionError("지원하지 않는 broker: " + broker + " (" + entry.get("name") + ")");
        }
        String replyDest = MiniJson.str(MiniJson.map(entry.get("reply")).get("destination"));
        if (replyDest != null) shared.add(replyDest);
        Map<String, Object> container = MiniJson.map(entry.get("container"));
        String target = container.get("id") != null ? MiniJson.str(container.get("id")) : MiniJson.str(entry.get("name"));
        List<String> args = new ArrayList<>(J8.listOf(SOURCES, "--bbtg.invoke.target=none", "--bbtg.invoke.exit=false",
                "--bbtg.listener.target=" + target, "--bbtg.listener.group-suffix=." + tid, "--" + property + "=" + destination));
        for (Object o : MiniJson.list(entry.get("shared_overrides"))) args.add(MiniJson.str(o));   // 동거 작업 무력화 (2차 §2.2)
        if ("kafka".equals(broker)) args.add("--spring.kafka.consumer.auto-offset-reset=earliest");
        for (String e : extraArgs) {                                                             // 같은 옵션 키는 테스트 값이 이긴다
            String key = optionKey(e);
            if (key != null) args.removeIf(a -> key.equals(optionKey(a)));
            args.add(e);
        }
        return new Plan(tid, broker, original, destination, originalGroup, group, vhost, queueArgs, J8.copyOf(reservations), J8.copyOf(args), J8.copyOf(shared));
    }

    /** "--key=value" → "--key=" (옵션 키). 그 밖의 형식은 null. */
    static String optionKey(String arg) {
        int eq = arg == null ? -1 : arg.indexOf('=');
        return arg != null && arg.startsWith("--") && eq > 2 ? arg.substring(0, eq + 1) : null;
    }

    /** 이름에 .<tid> 가 들어간 목적지만 (뒤가 끝·'.'·'-'·'_'). 하드코딩 공유 목적지는 제외된다 (REQ-227d). */
    static List<String> tidScoped(Collection<String> names, String tid) {
        Pattern p = Pattern.compile("\\." + Pattern.quote(tid) + "($|[.\\-_])");
        List<String> out = new ArrayList<>();
        for (String n : names) if (n != null && p.matcher(n).find() && !out.contains(n)) out.add(n);
        out.sort(null);
        return out;
    }

    /** 리터럴 allowance 와 run-listener-tests 의 실측 기반 sys prop(test.listener.startup-allowance) 중 큰 값. */
    static Duration effectiveAllowance(Duration literal) {
        long sys = Long.parseLong(System.getProperty("test.listener.startup-allowance", "0"));
        return sys > literal.getSeconds() ? Duration.ofSeconds(sys) : literal;
    }

    static List<String> dockerCommand(String tid, List<String> appArgs) {
        List<String> cmd = new ArrayList<>(BatchLauncher.parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\"]")));
        cmd.remove("--rm");                                                                    // 장기 실행: close 가 stop/rm
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(J8.listOf("-d", "--name", BatchLauncher.containerName(tid), "--label", "bbtg.run=" + BatchLauncher.runId(), "-e", "TZ=UTC",
                "-e", "JAVA_TOOL_OPTIONS=" + jacoco, SERVICE));
        cmd.addAll(appArgs);
        return cmd;
    }

    // ------------------------------------------------------------------ 기동

    static ListenerLauncher startIsolated(String tid, String entryStem, List<String> extraArgs, Duration startupAllowance) throws IOException, InterruptedException {
        return start(tid, ListenerEnv.entry(entryStem), extraArgs, effectiveAllowance(startupAllowance), new RealOps());
    }

    /** 공통 순서 (REQ-226): 예약(+) → 목적지 생성 → compose run -d → 준비 대기 → run record STARTED. 기동 이후 실패는 close 경로로 정리 후 전파. */
    static ListenerLauncher start(String tid, Map<String, Object> entry, List<String> extraArgs, Duration allowance, Ops ops) throws IOException, InterruptedException {
        Plan p = plan(tid, entry, extraArgs);
        ListenerLauncher l = new ListenerLauncher(p, ops);
        try {
            for (String r : p.reservations()) {
                ops.registry(r);                                                               // 생성 전 예약 — 중단 창 없음 (REQ-226a)
                l.reserved.add(r);
            }
            ops.createDestination(p);
        } catch (IOException | InterruptedException | RuntimeException | Error failure) {
            for (String r : l.reserved) {                                                      // 생성 실패: 예약 보상
                try { ops.registry("-" + r.substring(1)); } catch (IOException e) { failure.addSuppressed(e); }
            }
            l.closed = true;
            ops.closeClients();
            throw failure;
        }
        l.started = Instant.now();
        try {
            ops.run(dockerCommand(tid, p.appArgs()), l.name);
            ops.awaitReady(l.name, allowance);
            ops.record(p, "STARTED", l.started, "");
        } catch (IOException | InterruptedException | RuntimeException | Error failure) {
            try { l.close(); } catch (RuntimeException | Error cleanup) { failure.addSuppressed(cleanup); }
            throw failure;
        }
        return l;
    }

    /** 준비 대기 (REQ-226d): READY … assigned=n → 반환, result=ERROR(ListenerNotFound) → "폴백 대상 미매칭", allowance 초과·로그 종료 → "폴백 인스턴스 미준비".
     *  읽기는 데몬 스레드가 하므로 막힌 스트림에서도 시한을 지킨다. */
    static void awaitReady(BufferedReader log, Duration allowance) {
        Object eof = new Object();
        BlockingQueue<Object> lines = new LinkedBlockingQueue<>();
        Thread reader = new Thread(() -> {
            try {
                String line;
                while ((line = log.readLine()) != null) lines.add(line);
            } catch (IOException ignored) {
                /* 스트림 종료 */
            } finally {
                lines.add(eof);
            }
        }, "bbtg-listener-ready-reader");
        reader.setDaemon(true);
        reader.start();
        long t0 = System.nanoTime();
        long deadline = t0 + allowance.toNanos();
        try {
            while (true) {
                long left = deadline - System.nanoTime();
                Object o = left <= 0 ? null : lines.poll(left, TimeUnit.NANOSECONDS);
                long elapsed = (System.nanoTime() - t0) / 1_000_000_000L;
                if (o == null) throw new AssertionError("폴백 인스턴스 미준비: allowance=" + allowance.getSeconds() + "s 실측>" + elapsed + "s — "
                        + READY + " 줄 없음 (기동 지연이면 allowance 를 늘리거나 run-listener-tests 의 실측 allowance 사용)");
                if (o == eof) throw new AssertionError("폴백 인스턴스 미준비: allowance=" + allowance.getSeconds() + "s 실측=" + elapsed
                        + "s — 로그가 " + READY + " 전에 끝남 (컨테이너 종료 — docker logs 확인)");
                String line = (String) o;
                int i = line.indexOf(READY);
                if (i < 0) continue;
                String rest = line.substring(i + READY.length()).trim();
                if (rest.contains("result=ERROR")) throw new AssertionError("폴백 대상 미매칭: " + rest);
                if (rest.contains("assigned=")) {
                    System.out.println("bbtg ListenerLauncher " + line.substring(i).trim() + " (" + elapsed + "s)");   // 준비 근거를 실행기 출력에 남긴다 (진단, 단언 대상 아님)
                    return;
                }
            }
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AssertionError("폴백 인스턴스 준비 대기 인터럽트", e);
        }
    }

    // ------------------------------------------------------------------ 정리 (REQ-227)

    /** close 와 같다 (컨테이너만 멈추는 별도 단계는 없다 — 멈춘 폴백 인스턴스는 다시 쓰지 않는다). */
    void stop() { close(); }

    /** docker stop -t 10 → rm → 이름에 .<tid> 가 든 토픽·큐 삭제 → 이름에 .<tid> 가 든 group 전부 삭제(파생 재시도·DLT group 포함, 500ms × 20) → 레지스트리 '-' → run record STOPPED. 멱등.
     *  지우지 못한 자원은 '-' 를 쓰지 않아 누수 게이트(exit 4)가 드러내고, 여기서는 AssertionError 로 알린다. 인터럽트 중에도 정리를 끝까지 시도한다. */
    @Override public void close() {
        if (closed) return;
        closed = true;
        boolean interrupted = Thread.interrupted();
        List<Throwable> problems = new ArrayList<>();
        Set<String> gone = new LinkedHashSet<>();
        Set<String> leaked = new LinkedHashSet<>();
        try {
            try { ops.dockerStop(name); } catch (IOException | InterruptedException | RuntimeException e) { problems.add(e); }
            String rm = ops.dockerRm(name);
            if (rm != null) problems.add(new IOException(rm));
            try {
                Collection<String> existing = ops.listDestinations(plan);
                for (String r : reserved) {
                    String n = r.substring(r.indexOf(':') + 1);
                    if (!r.startsWith("+kafka-group:") && !existing.contains(n)) gone.add(n);         // 생성되지 않았거나 이미 없음
                }
                for (String n : tidScoped(existing, plan.tid())) {
                    try {
                        ops.deleteDestination(plan, n);
                        gone.add(n);
                    } catch (IOException | InterruptedException | RuntimeException e) {
                        leaked.add(n);
                        problems.add(e);
                    }
                }
            } catch (IOException | InterruptedException | RuntimeException e) {
                problems.add(e);                                                                 // 목록 조회 실패: 예약은 '+' 로 남긴다
            }
            if (plan.kafka()) {
                // spring-kafka 3.1.4 EndpointCustomizerFactory: 재시도·DLT 엔드포인트 group = <g>-retry…/<g>-dlt (Suffixer.maybeAddTo),
                // ListenerIsolationConfig 가 그 뒤에 .<tid> 를 붙인다 → 예약한 <g>.<tid> 외 파생 group 도 tid 범위로 찾아 지운다.
                Set<String> groups = new LinkedHashSet<>();
                groups.add(plan.group());
                try {
                    groups.addAll(ops.listGroups(plan));
                } catch (IOException | InterruptedException | RuntimeException e) {
                    problems.add(e);                                                             // 목록 실패여도 예약 group 은 지운다
                }
                for (String g : tidScoped(groups, plan.tid())) {
                    try {
                        if (ops.deleteGroup(g)) gone.add(g);
                        else problems.add(new IOException("consumer group 삭제 실패 (" + GROUP_DELETE_ATTEMPTS + "회): " + g));
                    } catch (InterruptedException | RuntimeException e) { problems.add(e); }
                }
            }
            for (String r : reserved) {
                String n = r.substring(r.indexOf(':') + 1);
                if (gone.contains(n) && !leaked.contains(n)) {
                    try { ops.registry("-" + r.substring(1)); } catch (IOException e) { problems.add(e); }
                }
            }
            StringBuilder tail = new StringBuilder();
            for (Throwable t : problems) tail.append(t).append('\n');
            try { ops.record(plan, "STOPPED", started, BatchLauncher.redact(tail.toString())); } catch (IOException | RuntimeException e) { problems.add(e); }
        } finally {
            ops.closeClients();
            if (interrupted) Thread.currentThread().interrupt();
        }
        if (!problems.isEmpty()) {
            AssertionError e = new AssertionError("폴백 인스턴스 정리 실패 " + problems.size() + "건 (" + name + "): " + BatchLauncher.redact(String.valueOf(problems.get(0))));
            for (Throwable t : problems) e.addSuppressed(t);
            throw e;
        }
    }

    // ------------------------------------------------------------------ 레지스트리 (REQ-226e, 2차 TestSchema 와 같은 규칙)

    /** append-only 레지스트리 test.listener.resources — sys prop 이 없으면(IDE 단독 실행) 기록하지 않는다. */
    static void registry(String line) throws IOException {
        String path = System.getProperty("test.listener.resources", "");
        if (path.isEmpty()) return;
        registry(Paths.get(path), line);
    }

    /** JVM 전역 락 + FileChannel.lock (포크된 JVM 간) — 줄 단위라 찢어지지 않는다. selftest 가 경로를 직접 준다. */
    static void registry(Path path, String line) throws IOException {
        REG_LOCK.lock();
        try (FileChannel ch = FileChannel.open(path, StandardOpenOption.CREATE, StandardOpenOption.WRITE, StandardOpenOption.APPEND)) {
            try (FileLock lock = ch.lock()) { ch.write(StandardCharsets.UTF_8.encode(line + "\n")); }
        } finally { REG_LOCK.unlock(); }
    }

    // ------------------------------------------------------------------ 실제 실행

    static final class RealOps implements Ops {
        private KafkaSide kafka;
        private RabbitSide rabbit;
        private String tail = "";

        private KafkaSide kafka() { if (kafka == null) kafka = new KafkaSide(); return kafka; }
        private RabbitSide rabbit(Plan p) { if (rabbit == null) rabbit = new RabbitSide(p.vhost()); return rabbit; }

        @Override public void registry(String line) throws IOException { ListenerLauncher.registry(line); }

        @Override public void createDestination(Plan p) throws IOException, InterruptedException {
            if (p.kafka()) kafka().create(p.destination());
            else rabbit(p).declare(p.destination(), p.queueArguments());
        }

        @Override public void run(List<String> cmd, String name) throws IOException, InterruptedException {
            Process p = new ProcessBuilder(cmd).redirectErrorStream(true).start();
            BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
            boolean exited = p.waitFor(60, TimeUnit.SECONDS);
            if (!exited || p.exitValue() != 0) {
                p.destroyForcibly();
                throw new AssertionError("listener-isolated 컨테이너 기동 실패" + (exited ? " (exit " + p.exitValue() + ")" : " (60s 초과)") + ": "
                        + BatchLauncher.redact(out.joinTail()));
            }
            tail = out.joinTail();
        }

        @Override public void awaitReady(String name, Duration allowance) throws IOException, InterruptedException {
            Process logs = new ProcessBuilder(BatchLauncher.dockerBinary(), "logs", "-f", name).redirectErrorStream(true).start();
            try {
                ListenerLauncher.awaitReady(new BufferedReader(new InputStreamReader(logs.getInputStream(), StandardCharsets.UTF_8)), allowance);
            } finally {
                logs.destroyForcibly();                                                         // 리더 스레드는 EOF 로 끝난다
                logs.waitFor(5, TimeUnit.SECONDS);
            }
        }

        @Override public void record(Plan p, String state, Instant started, String text) throws IOException {
            BatchLauncher.writeRunRecord(p.tid(), p.appArgs(), "STARTED".equals(state) ? -1 : 0, started, Instant.now(),
                    BatchLauncher.redact(text.isEmpty() ? tail : text), state);
        }

        @Override public void dockerStop(String name) throws IOException, InterruptedException {
            Process s = new ProcessBuilder(BatchLauncher.dockerBinary(), "stop", "-t", "10", name).redirectErrorStream(true).start();
            BatchLauncher.TailDrain sd = BatchLauncher.TailDrain.start(s.getInputStream());
            if (!s.waitFor(40, TimeUnit.SECONDS)) s.destroyForcibly();
            sd.joinTail();
        }

        @Override public String dockerRm(String name) { return BatchLauncher.dockerRemove(name); }

        @Override public Collection<String> listDestinations(Plan p) throws IOException, InterruptedException {
            return p.kafka() ? kafka().list() : rabbit(p).list();
        }

        @Override public void deleteDestination(Plan p, String n) throws IOException, InterruptedException {
            if (p.kafka()) kafka().delete(n);
            else rabbit(p).delete(n);
        }

        @Override public Collection<String> listGroups(Plan p) throws IOException, InterruptedException { return kafka().groups(); }

        @Override public boolean deleteGroup(String group) throws InterruptedException { return kafka().deleteGroup(group); }

        @Override public void closeClients() {
            if (kafka != null) kafka.close();
            if (rabbit != null) rabbit.close();
            kafka = null;
            rabbit = null;
        }
    }

    /** Kafka AdminClient 조작 — Rabbit 전용 SUT 에서는 로드되지 않는다. */
    static final class KafkaSide {
        private final org.apache.kafka.clients.admin.Admin admin;

        KafkaSide() {
            java.util.Properties ap = new java.util.Properties();
            ap.put(org.apache.kafka.clients.admin.AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, ListenerEnv.kafkaBootstrap());
            admin = org.apache.kafka.clients.admin.Admin.create(ap);
        }

        void create(String topic) throws IOException, InterruptedException {
            try {
                admin.createTopics(J8.listOf(new org.apache.kafka.clients.admin.NewTopic(topic, 1, (short) 1))).all().get(30, TimeUnit.SECONDS);
            } catch (ExecutionException e) {
                if (!(e.getCause() instanceof org.apache.kafka.common.errors.TopicExistsException)) throw new IOException("토픽 생성 실패: " + topic, e.getCause());
            } catch (TimeoutException e) {
                throw new IOException("토픽 생성 30초 초과: " + topic, e);
            }
        }

        Collection<String> list() throws IOException, InterruptedException {
            try {
                return admin.listTopics().names().get(10, TimeUnit.SECONDS);
            } catch (ExecutionException | TimeoutException e) {
                throw new IOException("토픽 목록 조회 실패", e);
            }
        }

        void delete(String topic) throws IOException, InterruptedException {
            try {
                admin.deleteTopics(J8.listOf(topic)).all().get(30, TimeUnit.SECONDS);
            } catch (ExecutionException e) {
                if (!(e.getCause() instanceof org.apache.kafka.common.errors.UnknownTopicOrPartitionException)) throw new IOException("토픽 삭제 실패: " + topic, e.getCause());
            } catch (TimeoutException e) {
                throw new IOException("토픽 삭제 30초 초과: " + topic, e);
            }
        }

        Collection<String> groups() throws IOException, InterruptedException {
            try {
                List<String> out = new ArrayList<>();
                for (org.apache.kafka.clients.admin.ConsumerGroupListing g : admin.listConsumerGroups().all().get(10, TimeUnit.SECONDS)) out.add(g.groupId());
                return out;
            } catch (ExecutionException | TimeoutException e) {
                throw new IOException("consumer group 목록 조회 실패", e);
            }
        }

        /** 멤버 이탈 처리 전에는 GroupNotEmptyException — 500ms 간격 최대 20회. GroupIdNotFoundException 은 이미 없음(성공). */
        boolean deleteGroup(String group) throws InterruptedException {
            for (int i = 0; i < GROUP_DELETE_ATTEMPTS; i++) {
                try {
                    admin.deleteConsumerGroups(J8.listOf(group)).all().get(10, TimeUnit.SECONDS);
                    return true;
                } catch (ExecutionException e) {
                    if (e.getCause() instanceof org.apache.kafka.common.errors.GroupIdNotFoundException) return true;
                } catch (TimeoutException e) {
                    /* 재시도 */
                }
                Thread.sleep(GROUP_DELETE_INTERVAL_MS);
            }
            return false;
        }

        void close() { admin.close(Duration.ofSeconds(5)); }
    }

    /** Rabbit 큐 조작 (AMQP + management API) — Kafka 전용 SUT 에서는 로드되지 않는다. */
    static final class RabbitSide {
        private final String vhost;
        private final com.rabbitmq.client.Connection conn;

        RabbitSide(String vhost) {
            this.vhost = vhost;
            try {
                com.rabbitmq.client.ConnectionFactory f = new com.rabbitmq.client.ConnectionFactory();
                f.setUri(ListenerEnv.rabbitUri());
                f.setVirtualHost(vhost);
                conn = f.newConnection("bbtg-launcher");
            } catch (Exception e) {
                throw new AssertionError("Rabbit 연결 실패: " + BatchLauncher.redact(ListenerEnv.rabbitUri()) + " vhost=" + vhost + " — " + e, e);
            }
        }

        void declare(String queue, Map<String, Object> args) throws IOException {
            try (com.rabbitmq.client.Channel ch = conn.createChannel()) {
                ch.queueDeclare(queue, true, false, false, args.isEmpty() ? null : args);       // 원래 큐의 DLX 등 인자 그대로 (REQ-226b)
            } catch (TimeoutException e) {
                throw new IOException("채널 닫기 초과", e);
            }
        }

        Collection<String> list() throws IOException, InterruptedException {
            Object arr = MiniJson.parse("{\"q\":" + RabbitProbe.managementGet("/api/queues/" + RabbitProbe.enc(vhost) + "?columns=name") + "}").get("q");
            List<String> out = new ArrayList<>();
            for (Object o : MiniJson.list(arr)) out.add(MiniJson.str(MiniJson.map(o).get("name")));
            return out;
        }

        void delete(String queue) throws IOException {
            try (com.rabbitmq.client.Channel ch = conn.createChannel()) {
                ch.queueDelete(queue);
            } catch (TimeoutException e) {
                throw new IOException("채널 닫기 초과", e);
            }
        }

        void close() {
            try { if (conn.isOpen()) conn.close(5_000); } catch (IOException ignored) { /* 이미 닫힘 */ }
        }
    }

    // ------------------------------------------------------------------ selftest dry-run

    /** docker·브로커 미호출 — 각 단계를 한 줄로 찍는다. listDestinations 는 계획의 공유·예약 이름 + sys prop bbtg.dry-run.destinations(쉼표),
     *  listGroups 는 예약 group + sys prop bbtg.dry-run.groups(쉼표). */
    static final class DryOps implements Ops {
        @Override public void registry(String line) { System.out.println("registry " + line); }

        @Override public void createDestination(Plan p) {
            if (p.kafka()) System.out.println("create kafka-topic " + p.destination() + " partitions=1 rf=1");
            else System.out.println("create rabbit-queue " + p.destination() + " vhost=" + p.vhost() + " durable=true exclusive=false autoDelete=false args=" + p.queueArguments());
        }

        @Override public void run(List<String> cmd, String name) { for (String t : cmd) System.out.println("cmd " + t); }
        @Override public void awaitReady(String name, Duration allowance) { System.out.println("await-ready " + name + " allowance=" + allowance.getSeconds() + "s"); }
        @Override public void record(Plan p, String state, Instant started, String tail) { System.out.println("record " + state); }
        @Override public void dockerStop(String name) { System.out.println("docker stop -t 10 " + name); }
        @Override public String dockerRm(String name) { System.out.println("docker rm -f " + name); return null; }

        @Override public Collection<String> listDestinations(Plan p) {
            List<String> names = new ArrayList<>(p.sharedNames());
            for (String r : p.reservations()) if (!r.startsWith("+kafka-group:")) names.add(r.substring(r.indexOf(':') + 1));
            for (String extra : System.getProperty("bbtg.dry-run.destinations", "").split(",")) if (!J8.isBlank(extra)) names.add(extra.trim());
            return names;
        }

        @Override public void deleteDestination(Plan p, String n) { System.out.println((p.kafka() ? "delete-topic " : "delete-queue ") + n); }

        /** 예약 group + sys prop bbtg.dry-run.groups(쉼표). */
        @Override public Collection<String> listGroups(Plan p) {
            List<String> names = new ArrayList<>();
            names.add(p.group());
            for (String extra : System.getProperty("bbtg.dry-run.groups", "").split(",")) if (!J8.isBlank(extra)) names.add(extra.trim());
            return names;
        }

        @Override public boolean deleteGroup(String group) {
            System.out.println("delete-group " + group + " retry=" + GROUP_DELETE_INTERVAL_MS + "msx" + GROUP_DELETE_ATTEMPTS);
            return true;
        }

        @Override public void closeClients() { }
    }

    /** selftest: --dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…> — 계획·기동 순서·close 2회(두 번째는 0줄)를 출력한다. */
    public static void main(String[] a) throws Exception {
        if (a.length >= 4 && "--dry-run".equals(a[0])) {
            Map<String, Object> entry = MiniJson.parse(J8.readString(Paths.get(a[2]), StandardCharsets.UTF_8));
            Duration allowance = effectiveAllowance(Duration.ofSeconds(Long.parseLong(a[3])));
            List<String> extra = Arrays.asList(a).subList(4, a.length);
            System.out.println("allowance=" + allowance.getSeconds());
            Plan p;
            try {
                p = plan(a[1], entry, extra);
            } catch (AssertionError e) {
                System.out.println("error=AssertionError: " + e.getMessage());
                return;
            }
            System.out.println("broker=" + p.broker());
            System.out.println("destination=" + p.destination());
            System.out.println("group=" + (p.group() == null ? "-" : p.group()));
            ListenerLauncher l = start(a[1], entry, extra, allowance, new DryOps());
            System.out.println("--- close");
            l.close();
            System.out.println("--- close#2");
            l.close();
            System.out.println("--- end");
        }
    }
}
