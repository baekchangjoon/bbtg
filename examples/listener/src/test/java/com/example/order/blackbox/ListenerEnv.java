package com.example.order.blackbox;
// bbtg-support-version: 4d

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.util.List;
import java.util.Map;
import java.time.Duration;
import java.time.Instant;
import java.util.concurrent.TimeUnit;

/** sys prop·batch-map 접근 (bbtg generate-listener-tests 템플릿, spec §4.3, plan 부록 A.2). 내부 클래스 import 없음. Kafka/Rabbit 클라이언트 jar 없이 컴파일된다(Rabbit route 는 RabbitProbe.route). */
final class ListenerEnv {
    private ListenerEnv() {}

    /** batch-map 진입점 파일(<test.listener.batch-map-dir>/<entryStem>.json). */
    static Map<String, Object> entry(String entryStem) throws IOException {
        Path p = Paths.get(System.getProperty("test.listener.batch-map-dir", ".bbtg/artifacts/batch-map"), entryStem + ".json");
        return MiniJson.parse(J8.readString(p, StandardCharsets.UTF_8));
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

    /** 공유 SUT 의 run 스키마 (run-listener-tests 가 test.listener.shared.db-url 로 넘긴다). */
    static SchemaDb sharedDb() {
        String url = System.getProperty("test.listener.shared.db-url", "");
        if (url.isEmpty()) throw new AssertionError("공유 SUT 미기동 — run-listener-tests 로 실행 (sys prop test.listener.shared.db-url 없음)");
        return new SchemaDb(url, System.getProperty("test.db.user"), System.getProperty("test.db.password", System.getenv("BBTG_DB_PASSWORD")));
    }

    /** DB 종단 상태 폴링(200ms): `countSql` 결과가 expected 와 같아질 때까지. terminal_topic·poll_only 진입점의 종단 관측용. */
    static void awaitDb(SchemaDb db, String countSql, long expected, Duration timeout, Object... args) throws Exception {
        awaitDb(() -> db.count(countSql, args), expected, timeout, countSql);
    }

    /** 함수형 오버로드(SchemaDb 없이 검증 가능). 타임아웃이면 AssertionError("DB 종단 상태 미도달: sql=… expected=… last=…"). */
    static void awaitDb(LongSupplierEx count, long expected, Duration timeout, String desc) throws Exception {
        long deadline = System.nanoTime() + timeout.toNanos();
        long last = Long.MIN_VALUE;
        while (true) {
            last = count.getAsLong();
            if (last == expected) return;
            if (System.nanoTime() >= deadline) throw new AssertionError("DB 종단 상태 미도달: sql=" + desc + " expected=" + expected + " last=" + last);
            Thread.sleep(200);
        }
    }

    @FunctionalInterface
    interface LongSupplierEx { long getAsLong() throws Exception; }

    /** 공유 모드 테스트의 실행 구간 기록 (run record state=PROBE, 구간 = 프로브 open~close = 발행→장벽→단언).
     *  KafkaProbe/RabbitProbe.close 가 부른다. 같은 tid 기록이 이미 있으면(폴백 ListenerLauncher·2차 호출기가 쓴 기록) 덮지 않는다.
     *  run-dir(test.batch.run-dir)이 없으면(IDE 단독 실행) 기록하지 않는다. E2E-L8(serialized 비중첩)·L9(max_concurrency)의 근거. */
    static void recordProbeRun(String tid, Instant opened) {
        String dir = System.getProperty("test.batch.run-dir", "");
        if (dir.isEmpty() || Files.exists(Paths.get(dir, tid + ".json"))) return;
        try {
            BatchLauncher.writeRunRecord(tid, J8.<String>listOf(), 0, opened, Instant.now(), "", "PROBE");
        } catch (IOException e) {
            throw new AssertionError("run record 기록 실패: " + tid + " — " + e, e);
        }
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
