package bbtg.selftest;

import java.io.BufferedReader;
import java.io.PipedReader;
import java.io.PipedWriter;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** selftest 하네스: 지원 클래스의 순수 함수·sys prop 접근을 시나리오별로 호출해 "=== <name>" / "R key=value" 줄로 찍는다 (Python 이 파싱). */
public class ListenerProbe {
    static void r(String k, Object v) { System.out.println("R " + k + "=" + v); }

    static String err(Runnable body) {
        try {
            body.run();
            return "none";
        } catch (Throwable t) {
            return t.getClass().getSimpleName() + ": " + t.getMessage();
        }
    }

    static String errName(Runnable body) { return err(body).split(":")[0]; }

    static List<long[]> s(long[]... rows) { List<long[]> l = new ArrayList<>(); for (long[] x : rows) l.add(x); return l; }

    public static void main(String[] args) throws Exception {
        for (String sc : args) {
            System.out.println("=== " + sc);
            switch (sc) {
                case "drained": drained(); break;
                case "numericId": numericId(); break;
                case "kafkaMsg": kafkaMsg(); break;
                case "rabbitPure": rabbitPure(); break;
                case "awaitReady": awaitReady(); break;
                case "env": env(); break;
                case "registry": registry(); break;
                case "awaitDb": awaitDb(); break;
                case "runRecord": runRecord(); break;
                default: break;
            }
        }
    }

    static void drained() {
        long t0 = 1000, iv = 500;
        r("delayed", RabbitProbe.drained(s(new long[]{1000, 0, 0}, new long[]{1200, 0, 0}, new long[]{1400, 0, 0}), t0, iv));
        r("consecutive", RabbitProbe.drained(s(new long[]{1500, 0, 0}, new long[]{2000, 0, 0}), t0, iv));
        r("reset", RabbitProbe.drained(s(new long[]{1500, 0, 0}, new long[]{1700, 0, 1}, new long[]{2000, 0, 0}), t0, iv));
        r("resetThenOk", RabbitProbe.drained(s(new long[]{1500, 0, 0}, new long[]{1700, 0, 1}, new long[]{2000, 0, 0}, new long[]{2500, 0, 0}), t0, iv));
        r("beforeT0", RabbitProbe.drained(s(new long[]{900, 0, 0}, new long[]{1500, 0, 0}), t0, iv));
        r("beforeT0Ready", RabbitProbe.drained(s(new long[]{800, 3, 0}, new long[]{1500, 0, 0}, new long[]{2000, 0, 0}), t0, iv));
        r("shortGap", RabbitProbe.drained(s(new long[]{1500, 0, 0}, new long[]{1700, 0, 0}, new long[]{1900, 0, 0}), t0, iv));
    }

    static void numericId() {
        String tid = "TR1A0B10001";
        r("tid", tid);
        r("n0", ListenerEnv.numericId(tid, 0));
        r("n999", ListenerEnv.numericId(tid, 999));
        String neg = "negative-hash-zz";                 // hashCode < 0 인 문자열을 고른다
        for (int i = 0; neg.hashCode() >= 0; i++) neg = "negative-hash-" + i;
        r("negTid", neg);
        r("negHash", ListenerEnv.numericId(neg, 7));
        r("negHashSign", ListenerEnv.numericId(neg, 7) > 0);
        r("errNeg", errName(() -> ListenerEnv.numericId(tid, -1)));
        r("err1000", errName(() -> ListenerEnv.numericId(tid, 1000)));
        r("lt1e12", ListenerEnv.numericId(neg, 999) < 1_000_000_000_000L && ListenerEnv.numericId(tid, 999) < 1_000_000_000_000L);
    }

    static void kafkaMsg() {
        r("timeout", KafkaProbe.timeoutMessage(new KafkaProbe.Sent("orders", 0, 41), 40, "order-svc", "Stable", 1, "exited 137 true"));
        System.clearProperty("test.listener.shared.container");
        r("containerNoProp", ListenerEnv.sharedContainerState());
        r("miss", KafkaProbe.missMessage("orders.DLT", "tid-filter", 3));
        r("hasTid.header", KafkaProbe.hasTid(new KafkaProbe.Rec("k", "{}", Map.of("bbtg-tid", "T9"), 0), "T9"));
        r("hasTid.value", KafkaProbe.hasTid(new KafkaProbe.Rec("k", "{\"orderId\":\"T9-1\"}", Map.of(), 0), "T9"));
        r("hasTid.none", KafkaProbe.hasTid(new KafkaProbe.Rec("k", "{\"orderId\":\"T8-1\"}", Map.of("bbtg-tid", "T8"), 0), "T9"));
        r("committed.eq", KafkaProbe.committedReached(41, 41));
        r("committed.next", KafkaProbe.committedReached(42, 41));
        r("committed.gt", KafkaProbe.committedReached(43, 41));
        r("committed.none", KafkaProbe.committedReached(-1, 0));
    }

    static void rabbitPure() {
        r("bind.topic", RabbitProbe.bindingFor(new RabbitProbe.Route("/", "inventory", "topic", "stock.*", "stock.q", Map.of())));
        Map<String, Object> h = new LinkedHashMap<>();
        h.put("type", "a");
        r("bind.headers", RabbitProbe.bindingFor(new RabbitProbe.Route("/", "hx", "headers", "ignored", "hq", h)));
        Map<String, Object> any = new LinkedHashMap<>();
        any.put("x-match", "any");
        any.put("type", "a");
        r("bind.headersAny", RabbitProbe.bindingFor(new RabbitProbe.Route("/", "hx", "headers", "", "hq", any)));
        r("bind.default", err(() -> RabbitProbe.bindingFor(new RabbitProbe.Route("/", "", "direct", "tally.q", "tally.q", Map.of()))));
        r("timeout0", RabbitProbe.timeoutMessage("q", 0, 0));
        r("timeout1", RabbitProbe.timeoutMessage("q", 1, 2));
        System.clearProperty("test.rabbit.stats-interval-ms");
        r("stats.default", ListenerEnv.rabbitStatsIntervalMs());
        System.setProperty("test.rabbit.stats-interval-ms", "1234");
        r("stats.set", ListenerEnv.rabbitStatsIntervalMs());
        System.clearProperty("test.rabbit.stats-interval-ms");
    }

    static void awaitReady() throws Exception {
        String ok = "Starting app\nBBTG_LISTENER_WARN x\nBBTG_LISTENER_READY target=x.Y#on group=g.T1 assigned=1\nmore\n";
        r("ready", err(() -> ListenerLauncher.awaitReady(new BufferedReader(new StringReader(ok)), Duration.ofSeconds(5))).equals("none") ? "OK" : "FAIL");
        String nf = "boot\nBBTG_LISTENER_READY target=nope result=ERROR exception=ListenerNotFound candidates=[a(x.Y#on)]\n";
        r("notfound", err(() -> ListenerLauncher.awaitReady(new BufferedReader(new StringReader(nf)), Duration.ofSeconds(5))).replaceFirst("^AssertionError: ", ""));
        PipedWriter neverWritten = new PipedWriter();
        BufferedReader blocking = new BufferedReader(new PipedReader(neverWritten));
        long t = System.nanoTime();
        String msg = err(() -> ListenerLauncher.awaitReady(blocking, Duration.ofSeconds(1)));
        r("timeoutMs", (System.nanoTime() - t) / 1_000_000);
        r("timeout", msg.replaceFirst("^AssertionError: ", ""));
        t = System.nanoTime();
        msg = err(() -> ListenerLauncher.awaitReady(new BufferedReader(new StringReader("Started\nshutting down\n")), Duration.ofSeconds(30)));
        r("eofMs", (System.nanoTime() - t) / 1_000_000);
        r("eof", msg.replaceFirst("^AssertionError: ", ""));
    }

    /** recordProbeRun: run-dir 없으면 무기록, 있으면 state=PROBE 1건, 같은 tid 기록이 이미 있으면(폴백 런처·호출기) 덮지 않는다. */
    static void runRecord() throws Exception {
        System.clearProperty("test.batch.run-dir");
        ListenerEnv.recordProbeRun("TRR0001", java.time.Instant.now());
        Path dir = Files.createTempDirectory("bbtg-runrec");
        r("noDir", Files.list(dir).count());
        System.setProperty("test.batch.run-dir", dir.toString());
        java.time.Instant opened = java.time.Instant.now().minusSeconds(3);
        ListenerEnv.recordProbeRun("TRR0001", opened);
        String rec = Files.readString(dir.resolve("TRR0001.json"));
        r("state", rec.contains("\"state\":\"PROBE\""));
        r("startedAt", rec.contains("\"started_at\":\"" + opened.truncatedTo(java.time.temporal.ChronoUnit.MILLIS) + "\""));
        Files.writeString(dir.resolve("TRR0002.json"), "{\"tid\":\"TRR0002\",\"state\":\"STOPPED\"}");
        ListenerEnv.recordProbeRun("TRR0002", opened);
        r("keepExisting", Files.readString(dir.resolve("TRR0002.json")).contains("STOPPED"));
        r("wmPost", WireMockStubs.countBody("POST", "/t/T1/approve"));
        r("wmGet", WireMockStubs.countBody("GET", "/t/T1/rates"));
        String ctlOut = "Timeout: 60.0 seconds ...\nname\tmessages_ready\tmessages_unacknowledged\tconsumers\nslow.q\t0\t1\t1\nslow.q.dlq\t4\t0\t0\nbbtg-probe-T1-1\t0\t0\t1\n";
        r("ctl.slow", java.util.Arrays.toString(RabbitProbe.parseCtlQueue(ctlOut, "slow.q")));
        r("ctl.missing", java.util.Arrays.toString(RabbitProbe.parseCtlQueue(ctlOut, "nope.q")));
        System.clearProperty("test.rabbit.ctl-argv");
        r("ctl.argvNone", RabbitProbe.ctlArgv());
        System.setProperty("test.rabbit.ctl-argv", "[\"docker\",\"compose\",\"-p\",\"p1\",\"exec\",\"-T\",\"rabbitmq\",\"rabbitmqctl\"]");
        r("ctl.argv", RabbitProbe.ctlArgv());
        System.clearProperty("test.rabbit.ctl-argv");
        // 장벽 판정: 실시간 소스(interval 0)는 0/0 연속 2회면 소진, 중간 unacked 1 은 리셋
        r("ctl.drained2", RabbitProbe.drained(s(new long[]{1000, 0, 1}, new long[]{1200, 0, 0}, new long[]{1400, 0, 0}), 1000, 0));
        r("ctl.drained1", RabbitProbe.drained(s(new long[]{1000, 0, 1}, new long[]{1200, 0, 1}, new long[]{1400, 0, 0}), 1000, 0));
        System.clearProperty("test.batch.run-dir");
    }

    static void awaitDb() throws Exception {
        int[] calls = {0};
        ListenerEnv.awaitDb(() -> ++calls[0] >= 3 ? 5L : 0L, 5, Duration.ofSeconds(10), "SELECT 1");
        r("reached", calls[0]);
        r("timeout", err(() -> { try { ListenerEnv.awaitDb(() -> 2L, 5, Duration.ofMillis(300), "SELECT COUNT(*) FROM T"); } catch (Exception x) { throw new RuntimeException(x); } }));
    }

    static void env() throws Exception {
        Path dir = Path.of(System.getProperty("test.listener.batch-map-dir", ""));
        if (!Files.exists(dir.resolve("stats-listener-on-page-view.json"))) {
            r("skip", "batch-map 없음");
        } else {
            Map<String, Object> e = ListenerEnv.entry("stats-listener-on-page-view");
            r("kind", e.get("kind"));
            r("group", ListenerEnv.group("stats-listener-on-page-view"));
            r("destination", ListenerEnv.destination("stats-listener-on-page-view"));
            r("typeHeader", ListenerEnv.typeHeader("stats-listener-on-page-view"));
            r("route.input", RabbitProbe.route("inventory-listener-on-stock", "input"));
            r("route.dlq", RabbitProbe.route("inventory-listener-on-stock", "dlq"));
            r("route.reply", err(() -> { try { RabbitProbe.route("inventory-listener-on-stock", "reply"); } catch (java.io.IOException x) { throw new RuntimeException(x); } }));
            r("route.bad", err(() -> { try { RabbitProbe.route("inventory-listener-on-stock", "output"); } catch (java.io.IOException x) { throw new RuntimeException(x); } }));
        }
        System.clearProperty("test.listener.shared.db-url");
        r("sharedDb", err(ListenerEnv::sharedDb).replaceFirst("^AssertionError: ", ""));
        System.setProperty("test.listener.shared.db-url", "jdbc:mysql://localhost:13307/orderdb_TR1shr");
        r("sharedDbUrl", ListenerEnv.sharedDb().url());
        System.clearProperty("test.listener.shared.db-url");
        for (String k : new String[]{"test.kafka.bootstrap", "test.broker.url", "test.rabbit.mgmt-url"}) System.clearProperty(k);
        r("kafka.default", ListenerEnv.kafkaBootstrap());
        r("rabbit.default", ListenerEnv.rabbitUri());
        r("mgmt.default", ListenerEnv.rabbitMgmtUri());
        System.setProperty("test.kafka.bootstrap", "k:1");
        System.setProperty("test.broker.url", "amqp://u:p@r:1");
        System.setProperty("test.rabbit.mgmt-url", "http://m:2");
        r("kafka.set", ListenerEnv.kafkaBootstrap());
        r("rabbit.set", ListenerEnv.rabbitUri());
        r("mgmt.set", ListenerEnv.rabbitMgmtUri());
    }

    static void registry() throws Exception {
        System.clearProperty("test.listener.resources");
        ListenerLauncher.registry("+kafka-topic:ignored.T1");
        r("noProp", "ok");
        Path p = Path.of(System.getProperty("bbtg.selftest.registry"));
        System.setProperty("test.listener.resources", p.toString());
        ListenerLauncher.registry("+kafka-topic:a.T1");
        ListenerLauncher.registry("-kafka-topic:a.T1");
        System.clearProperty("test.listener.resources");
        r("withProp", String.join("|", Files.readAllLines(p, StandardCharsets.UTF_8)));
    }
}
