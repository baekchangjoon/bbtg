package ${PACKAGE};

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.TimeUnit;

/** sys prop·batch-map 접근 (bbtg generate-listener-tests 템플릿, spec §4.3, plan 부록 A.2). 내부 클래스 import 없음. */
final class ListenerEnv {
    private ListenerEnv() {}

    /** batch-map 진입점 파일(<test.listener.batch-map-dir>/<entryStem>.json). */
    static Map<String, Object> entry(String entryStem) throws IOException {
        Path p = Path.of(System.getProperty("test.listener.batch-map-dir", ".bbtg/artifacts/batch-map"), entryStem + ".json");
        return MiniJson.parse(Files.readString(p, StandardCharsets.UTF_8));
    }

    /** Kafka consumer group (`group.id`). Rabbit 진입점이면 null. */
    static String group(String entryStem) throws IOException {
        return MiniJson.str(MiniJson.map(entry(entryStem).get("group")).get("id"));
    }

    /** 대표 목적지(Kafka 토픽 / Rabbit 큐) — `destination.name`. */
    static String destination(String entryStem) throws IOException {
        return MiniJson.str(MiniJson.map(entry(entryStem).get("destination")).get("name"));
    }

    /** `serialization.type_header`(DTO FQN) — KafkaProbe.send 의 __TypeId__ 헤더 값. 없으면 null. */
    static String typeHeader(String entryStem) throws IOException {
        return MiniJson.str(MiniJson.map(entry(entryStem).get("serialization")).get("type_header"));
    }

    /** `rabbit.routes.<which>` → Route. which ∈ input|dlq|reply. batch-map 에 그 route 가 없으면 AssertionError. */
    static RabbitProbe.Route route(String entryStem, String which) throws IOException {
        if (!"input".equals(which) && !"dlq".equals(which) && !"reply".equals(which))
            throw new IllegalArgumentException("route which 는 input|dlq|reply: " + which);
        Map<String, Object> r = MiniJson.map(MiniJson.map(MiniJson.map(entry(entryStem).get("rabbit")).get("routes")).get(which));
        if (r.isEmpty()) throw new AssertionError("batch-map rabbit.routes." + which + " 없음: " + entryStem);
        return routeOf(r);
    }

    static RabbitProbe.Route routeOf(Map<String, Object> r) {
        Map<String, Object> args = new LinkedHashMap<>(MiniJson.map(r.get("binding_arguments")));
        String vhost = MiniJson.str(r.get("vhost"));
        return new RabbitProbe.Route(vhost == null ? "/" : vhost, nz(MiniJson.str(r.get("exchange"))), nz(MiniJson.str(r.get("exchange_type"))),
                nz(MiniJson.str(r.get("routing_key"))), MiniJson.str(r.get("queue")), args);
    }

    private static String nz(String s) { return s == null ? "" : s; }

    /** 공유 SUT 의 run 스키마 (run-listener-tests 가 test.listener.shared.db-url 로 넘긴다). */
    static SchemaDb sharedDb() {
        String url = System.getProperty("test.listener.shared.db-url", "");
        if (url.isEmpty()) throw new AssertionError("공유 SUT 미기동 — run-listener-tests 로 실행 (sys prop test.listener.shared.db-url 없음)");
        return new SchemaDb(url, System.getProperty("test.db.user"), System.getProperty("test.db.password"));
    }

    /** 숫자 상관 (spec §2.4): floorMod(tid.hashCode(), 1e9) * 1000 + n, 0 ≤ n < 1000. 결과 < 10^12 (Long/BIGINT 전용). */
    static long numericId(String tid, int n) {
        if (n < 0 || n >= 1000) throw new IllegalArgumentException("numericId n 은 0 ≤ n < 1000: " + n);
        return Math.floorMod((long) tid.hashCode(), 1_000_000_000L) * 1000 + n;
    }

    static String kafkaBootstrap() { return System.getProperty("test.kafka.bootstrap", "localhost:19092"); }
    static String rabbitUri() { return System.getProperty("test.broker.url", "amqp://guest:guest@localhost:5673"); }
    static String rabbitMgmtUri() { return System.getProperty("test.rabbit.mgmt-url", "http://localhost:15673"); }
    static long rabbitStatsIntervalMs() { return Long.getLong("test.rabbit.stats-interval-ms", 500L); }

    /** 진단용: 공유 SUT 컨테이너의 docker inspect State("Status ExitCode OOMKilled"). sys prop 이 없으면 "-". */
    static String sharedContainerState() {
        String name = System.getProperty("test.listener.shared.container", "");
        if (name.isEmpty()) return "-";
        try {
            Process p = new ProcessBuilder(BatchLauncher.dockerBinary(), "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}", name)
                    .redirectErrorStream(true).start();
            BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
            if (!p.waitFor(10, TimeUnit.SECONDS)) {
                p.destroyForcibly();
                return "inspect 10초 초과";
            }
            String text = out.joinTail().trim();
            return p.exitValue() == 0 ? text : "inspect 실패(exit " + p.exitValue() + "): " + text;
        } catch (IOException e) {
            return "inspect 실행 실패: " + e;
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return "inspect 인터럽트";
        }
    }
}
