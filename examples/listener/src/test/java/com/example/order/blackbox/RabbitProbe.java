package com.example.order.blackbox;
// bbtg-support-version: 4d

import com.rabbitmq.client.AMQP;
import com.rabbitmq.client.Channel;
import com.rabbitmq.client.Connection;
import com.rabbitmq.client.ConnectionFactory;
import com.rabbitmq.client.DeliverCallback;
import com.rabbitmq.client.ReturnCallback;
import com.rabbitmq.client.ReturnListener;
import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Base64;
import java.util.Collections;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.LinkedBlockingQueue;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import java.util.function.Predicate;

/** RabbitMQ 발행(mandatory + publisher confirm)·완료 장벽(큐 소진)·복제 바인딩 관측 (bbtg generate-listener-tests 템플릿, spec §2.3·§4.3).
 *  내부 클래스 import 없음. 발행 content_type 은 application/json (SUT 의 Jackson2JsonMessageConverter 가 이 값을 요구한다).
 *  vhost 마다 연결 1개를 지연 생성한다(open 은 route 기본 vhost "/" 를 즉시 연다). */
final class RabbitProbe implements AutoCloseable {
    static final String TID_HEADER = "bbtg-tid";

    static final class Route {
        private final String vhost;
        private final String exchange;
        private final String exchangeType;
        private final String routingKey;
        private final String queue;
        private final Map<String, Object> bindingArguments;

        Route(String vhost, String exchange, String exchangeType, String routingKey, String queue, Map<String, Object> bindingArguments) {
            this.vhost = vhost;
            this.exchange = exchange;
            this.exchangeType = exchangeType;
            this.routingKey = routingKey;
            this.queue = queue;
            this.bindingArguments = bindingArguments;
        }

        String vhost() { return vhost; }
        String exchange() { return exchange; }
        String exchangeType() { return exchangeType; }
        String routingKey() { return routingKey; }
        String queue() { return queue; }
        Map<String, Object> bindingArguments() { return bindingArguments; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Route)) return false;
            Route other = (Route) o;
            return java.util.Objects.equals(vhost, other.vhost)
                && java.util.Objects.equals(exchange, other.exchange)
                && java.util.Objects.equals(exchangeType, other.exchangeType)
                && java.util.Objects.equals(routingKey, other.routingKey)
                && java.util.Objects.equals(queue, other.queue)
                && java.util.Objects.equals(bindingArguments, other.bindingArguments);
        }

        @Override public int hashCode() { return java.util.Objects.hash(vhost, exchange, exchangeType, routingKey, queue, bindingArguments); }

        @Override public String toString() { return "Route[vhost=" + vhost + ", exchange=" + exchange + ", exchangeType=" + exchangeType + ", routingKey=" + routingKey + ", queue=" + queue + ", bindingArguments=" + bindingArguments + "]"; }
    }

    static final class Msg {
        private final String body;
        private final Map<String, String> headers;

        Msg(String body, Map<String, String> headers) {
            this.body = body;
            this.headers = headers;
        }

        String body() { return body; }
        Map<String, String> headers() { return headers; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Msg)) return false;
            Msg other = (Msg) o;
            return java.util.Objects.equals(body, other.body)
                && java.util.Objects.equals(headers, other.headers);
        }

        @Override public int hashCode() { return java.util.Objects.hash(body, headers); }

        @Override public String toString() { return "Msg[body=" + body + ", headers=" + headers + "]"; }
    }

    /** `rabbit.routes.<which>` → Route. which ∈ input|dlq|reply. batch-map 에 그 route 가 없으면 AssertionError. */
    static Route route(String entryStem, String which) throws IOException {
        if (!"input".equals(which) && !"dlq".equals(which) && !"reply".equals(which))
            throw new IllegalArgumentException("route which 는 input|dlq|reply: " + which);
        Map<String, Object> r = MiniJson.map(MiniJson.map(MiniJson.map(ListenerEnv.entry(entryStem).get("rabbit")).get("routes")).get(which));
        if (r.isEmpty()) throw new AssertionError("batch-map rabbit.routes." + which + " 없음: " + entryStem);
        return routeOf(r);
    }

    static Route routeOf(Map<String, Object> r) {
        Map<String, Object> args = new LinkedHashMap<>(MiniJson.map(r.get("binding_arguments")));
        String vhost = MiniJson.str(r.get("vhost"));
        return new Route(vhost == null ? "/" : vhost, nz(MiniJson.str(r.get("exchange"))), nz(MiniJson.str(r.get("exchange_type"))),
                nz(MiniJson.str(r.get("routing_key"))), MiniJson.str(r.get("queue")), args);
    }

    private static String nz(String s) { return s == null ? "" : s; }

    private final String tid;
    private final Map<String, Connection> connections = new HashMap<>();
    private final Map<String, Channel> channels = new HashMap<>();
    private final List<Subscription> subscriptions = new ArrayList<>();
    private final AtomicInteger subSeq = new AtomicInteger();
    private volatile long lastConfirmAt;
    private volatile String lastVhost = "/";
    private final java.time.Instant openedAt = java.time.Instant.now();
    private boolean closed;

    private RabbitProbe(String tid) { this.tid = tid; }

    static RabbitProbe open(String tid) {
        RabbitProbe p = new RabbitProbe(tid);
        p.channel("/");
        return p;
    }

    /** vhost 의 confirm 채널 (지연 생성). 채널이 닫혔으면(passive declare 404 등) 새로 연다. */
    private synchronized Channel channel(String vhost) {
        String v = vhost == null || vhost.isEmpty() ? "/" : vhost;
        Channel ch = channels.get(v);
        if (ch != null && ch.isOpen()) return ch;
        try {
            Connection c = connections.get(v);
            if (c == null || !c.isOpen()) {
                ConnectionFactory f = new ConnectionFactory();
                f.setUri(ListenerEnv.rabbitUri());
                f.setVirtualHost(v);
                c = f.newConnection("bbtg-probe-" + tid);
                connections.put(v, c);
            }
            ch = c.createChannel();
            ch.confirmSelect();
            channels.put(v, ch);
            return ch;
        } catch (Exception e) {
            throw new AssertionError("Rabbit 연결 실패: " + BatchLauncher.redact(ListenerEnv.rabbitUri()) + " vhost=" + v + " — " + e, e);
        }
    }

    // ------------------------------------------------------------------ 발행 (REQ-222)

    /** 발행 속성 (순수 함수): content_type application/json, 영속(2), 사용자 헤더 + bbtg-tid(덮어씀). */
    static AMQP.BasicProperties properties(String tid, Map<String, String> headers) {
        Map<String, Object> h = new LinkedHashMap<>(headers);
        h.put(TID_HEADER, tid);
        return new AMQP.BasicProperties.Builder().contentType("application/json").headers(h).deliveryMode(2).build();
    }

    /** mandatory=true + ReturnListener + confirm. 라우팅되지 않으면 confirm 전에 basic.return 이 오므로 AssertionError("unroutable: …"). */
    void publish(Route r, String body, Map<String, String> headers) {
        Channel ch = channel(r.vhost());
        AtomicReference<String> returned = new AtomicReference<>();
        ReturnListener rl = ch.addReturnListener((ReturnCallback) ret -> returned.set(
                "exchange=" + ret.getExchange() + " routingKey=" + ret.getRoutingKey() + " replyText=" + ret.getReplyText()));
        try {
            AMQP.BasicProperties p = properties(tid, headers);
            ch.basicPublish(r.exchange(), r.routingKey(), true, p, body.getBytes(StandardCharsets.UTF_8));
            ch.waitForConfirmsOrDie(10_000);
            if (returned.get() != null) throw new AssertionError("unroutable: " + returned.get());
            lastConfirmAt = System.currentTimeMillis();
            lastVhost = r.vhost() == null || r.vhost().isEmpty() ? "/" : r.vhost();
        } catch (IOException | InterruptedException | TimeoutException e) {
            if (e instanceof InterruptedException) Thread.currentThread().interrupt();
            throw new AssertionError("Rabbit 발행 실패: exchange=" + r.exchange() + " routingKey=" + r.routingKey() + " — " + e, e);
        } finally {
            ch.removeReturnListener(rl);
        }
    }

    // ------------------------------------------------------------------ 완료 장벽 (REQ-223, spec §2.3)

    /** RabbitProbe.drained — 순수 판정 함수 (REQ-223a). management 응답에는 통계 갱신 시각이 없으므로 표본 시각 = 클라이언트 수신 시각. */
    static boolean drained(List<long[]> s, long t0, long interval) {
        // s[i] = {clientTimeMs, ready(passive declare, 지연 없음), unacked(management, 최대 interval 지연)}
        int ok = 0; long lastOk = Long.MIN_VALUE;
        for (long[] x : s) {
            if (x[0] < t0 + interval) { if (x[0] >= t0 && x[1] != 0) ok = 0; continue; }   // 아직 t0 이후 갱신이 보장되지 않은 표본
            if (x[1] == 0 && x[2] == 0) {
                if (ok == 0 || x[0] >= lastOk + interval) { ok++; lastOk = x[0]; }
                if (ok >= 2) return true;
            } else { ok = 0; }
        }
        return false;
    }

    static String timeoutMessage(String queue, int consumers, long unacked) {
        return "처리 미완료: queue=" + queue + " consumers=" + consumers + " messages_unacknowledged=" + unacked
                + (consumers == 0 ? " — 리스너 미기동 (큐 소비자 0)" : " — 예외 루프/ack 미호출/통계 지연 확인");
    }

    /** 완료 장벽. 실시간 소스(test.rabbit.ctl-argv → rabbitmqctl list_queues: ready·unacked 를 큐 프로세스에서 직접)가 있으면
     *  200ms 마다 {시각, ready, unacked} 표본 → 0/0 이 연속 2회면 소진이다. 없으면(IDE 단독 실행) 마지막 publish confirm 후 최소 1초 →
     *  ready(passive declare) + unacked(management, 통계 간격만큼 지연) 표본 → drained(interval) 판정.
     *  management 의 messages_unacknowledged 는 5초 표본 집계라 collect_statistics_interval=500ms 여도 수 초 늦게 보인다 (Task 11 실측:
     *  3초 처리 중인 메시지를 0 으로 보고 → E2E-L11 장벽 오판 7/10). vhost 는 마지막 publish 의 route vhost(없으면 "/"). */
    void awaitProcessed(String queue, Duration timeout) {
        List<String> ctl = ctlArgv();
        long interval = ctl != null ? 0 : ListenerEnv.rabbitStatsIntervalMs();
        long started = System.currentTimeMillis();
        long deadline = started + timeout.toMillis();
        String vhost = lastVhost;
        List<long[]> samples = new ArrayList<>();
        long t0 = -1, ready = -1, unacked = -1;
        int consumers = -1;
        try {
            long wait = lastConfirmAt + 1000 - System.currentTimeMillis();
            if (ctl == null && wait > 0) Thread.sleep(Math.min(wait, Math.max(0, deadline - System.currentTimeMillis())));
            while (System.currentTimeMillis() < deadline) {
                if (ctl != null) {
                    long[] st = ctlQueueState(ctl, vhost, queue);
                    ready = st[0];
                    unacked = st[1];
                    consumers = (int) st[2];
                } else {
                    AMQP.Queue.DeclareOk ok = channel(vhost).queueDeclarePassive(queue);
                    ready = ok.getMessageCount();
                    consumers = ok.getConsumerCount();
                    unacked = managementUnacked(vhost, queue);
                }
                long now = System.currentTimeMillis();
                if (t0 < 0 && ready == 0) t0 = now;
                samples.add(new long[]{now, ready, unacked});
                if (t0 >= 0 && drained(samples, t0, interval)) {
                    System.out.printf("bbtg RabbitProbe 장벽 대기 %.1f초 queue=%s source=%s%n", (System.currentTimeMillis() - started) / 1000.0, queue,
                            ctl != null ? "rabbitmqctl" : "management");   // E2E-L9 장벽 대기 최대값 근거 (진단 출력, 단언 대상 아님)
                    return;
                }
                Thread.sleep(200);
            }
        } catch (IOException e) {
            throw new AssertionError("완료 장벽 조회 실패: queue=" + queue + " vhost=" + vhost + " — " + e, e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AssertionError("완료 장벽 인터럽트: queue=" + queue, e);
        }
        throw new AssertionError(timeoutMessage(queue, consumers, unacked) + " ready=" + ready + " timeout=" + timeout.getSeconds() + "s");
    }

    /** sys prop test.rabbit.ctl-argv(JSON 배열, 예: ["docker","compose","-f",…,"-p",…,"exec","-T","rabbitmq","rabbitmqctl"]). 없으면 null. */
    static List<String> ctlArgv() {
        String v = System.getProperty("test.rabbit.ctl-argv", "");
        if (J8.isBlank(v)) return null;
        List<String> a = BatchLauncher.parseJsonArray(v);
        return a.isEmpty() ? null : a;
    }

    /** rabbitmqctl list_queues 출력에서 queue 행 → {ready, unacked, consumers} (순수 함수). 행이 없으면 null. */
    static long[] parseCtlQueue(String out, String queue) {
        for (String line : out.split("\\R")) {
            String[] t = line.trim().split("\\s+");
            if (t.length >= 4 && t[0].equals(queue) && t[1].matches("\\d+") && t[2].matches("\\d+") && t[3].matches("\\d+"))
                return new long[]{Long.parseLong(t[1]), Long.parseLong(t[2]), Long.parseLong(t[3])};
        }
        return null;
    }

    /** rabbitmqctl list_queues -q -p <vhost> name messages_ready messages_unacknowledged consumers — 큐 프로세스에서 직접 읽는다(통계 지연 없음). */
    static long[] ctlQueueState(List<String> argv, String vhost, String queue) throws IOException, InterruptedException {
        List<String> cmd = new ArrayList<>(argv);
        cmd.addAll(J8.listOf("list_queues", "-q", "-p", vhost == null || vhost.isEmpty() ? "/" : vhost, "name", "messages_ready", "messages_unacknowledged", "consumers"));
        Process p = new ProcessBuilder(cmd).redirectErrorStream(true).start();
        BatchLauncher.TailDrain out = BatchLauncher.TailDrain.start(p.getInputStream());
        if (!p.waitFor(30, TimeUnit.SECONDS)) {
            p.destroyForcibly();
            throw new IOException("rabbitmqctl list_queues 30초 초과");
        }
        String text = out.joinTail();
        if (p.exitValue() != 0) throw new IOException("rabbitmqctl list_queues 실패(exit " + p.exitValue() + "): " + text);
        long[] st = parseCtlQueue(text, queue);
        if (st == null) throw new IOException("rabbitmqctl list_queues 에 큐 없음: " + queue + " (vhost " + vhost + ")");
        return st;
    }

    /** management GET /api/queues/<vhost>/<queue>?columns=messages_unacknowledged — 필드가 아직 없으면 -1 (소진으로 보지 않는다). */
    static long managementUnacked(String vhost, String queue) throws IOException, InterruptedException {
        Map<String, Object> m = MiniJson.parse(managementGet("/api/queues/" + enc(vhost) + "/" + enc(queue) + "?columns=messages_unacknowledged,consumers"));
        Object v = m.get("messages_unacknowledged");
        return v instanceof Number ? ((Number) v).longValue() : -1;
    }

    /** management API GET (자격은 test.broker.url 의 userinfo, 없으면 guest:guest). */
    static String managementGet(String path) throws IOException, InterruptedException {
        String user = "guest:guest";
        String info = URI.create(ListenerEnv.rabbitUri()).getRawUserInfo();
        if (info != null && !info.isEmpty()) user = java.net.URLDecoder.decode(info, "UTF-8");
        Map<String, String> auth = new LinkedHashMap<>();
        auth.put("Authorization", "Basic " + Base64.getEncoder().encodeToString(user.getBytes(StandardCharsets.UTF_8)));
        J8Http.Response res = J8Http.send("GET", URI.create(ListenerEnv.rabbitMgmtUri() + path).toString(), auth, null, Duration.ofSeconds(10));
        if (res.status != 200) throw new IOException("management " + path + " → HTTP " + res.status);
        return res.body;
    }

    static String enc(String s) {
        try {
            return URLEncoder.encode(s == null || s.isEmpty() ? "/" : s, "UTF-8").replace("+", "%20");
        } catch (java.io.UnsupportedEncodingException e) {
            throw new IllegalStateException(e);                                    // UTF-8 은 항상 지원된다
        }
    }

    // ------------------------------------------------------------------ 관측 (REQ-224)

    /** 임시 큐 바인딩 (순수 함수): {exchange, routing_key, arguments}. headers exchange 는 routing key 를 비우고 x-match(기본 all)를 둔다.
     *  기본 exchange("")는 바인딩할 수 없으므로 IllegalStateException. */
    static Map<String, Object> bindingFor(Route r) {
        if (r.exchange() == null || r.exchange().isEmpty())
            throw new IllegalStateException("기본 exchange 출력 관측 미지원: queue=" + r.queue() + " — 이번 릴리스는 기본 exchange 로 큐에 직접 보내는 출력을 관측하지 않는다");
        Map<String, Object> args = new LinkedHashMap<>(r.bindingArguments() == null ? J8.<String, Object>mapOf() : r.bindingArguments());
        String type = r.exchangeType() == null ? "" : r.exchangeType();
        String key = r.routingKey() == null ? "" : r.routingKey();
        if ("headers".equals(type)) {
            args.putIfAbsent("x-match", "all");
            key = "";
        } else if ("fanout".equals(type)) {
            key = "";
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("exchange", r.exchange());
        out.put("routing_key", key);
        out.put("arguments", args);
        return out;
    }

    /** route exchange 에 같은 routing key·바인딩 인자로 임시 큐 bbtg-probe-<tid>-<n>(exclusive, autoDelete)를 바인딩해 복제본을 받는다.
     *  원본 큐의 경쟁 소비자가 되지 않는다. 발행 전에 연다. 기본 exchange route 는 채널을 열기 전에 IllegalStateException. */
    @SuppressWarnings("unchecked")
    Subscription subscribe(Route route) {
        Map<String, Object> b = bindingFor(route);                                   // 채널 없이 먼저 검사 (REQ-224b)
        Channel ch = channel(route.vhost());
        String q = "bbtg-probe-" + tid + "-" + subSeq.incrementAndGet();
        try {
            ch.queueDeclare(q, false, true, true, null);
            ch.queueBind(q, route.exchange(), (String) b.get("routing_key"), (Map<String, Object>) b.get("arguments"));
            Subscription s = new Subscription(route, ch, q);
            DeliverCallback cb = (tag, d) -> {
                Map<String, String> h = new LinkedHashMap<>();
                Map<String, Object> raw = d.getProperties().getHeaders();
                if (raw != null) for (Map.Entry<String, Object> e : raw.entrySet()) h.put(e.getKey(), e.getValue() == null ? null : e.getValue().toString());
                s.inbox.add(new Msg(new String(d.getBody(), StandardCharsets.UTF_8), Collections.unmodifiableMap(h)));
            };
            s.tag = ch.basicConsume(q, true, cb, tag -> { });
            subscriptions.add(s);
            return s;
        } catch (IOException e) {
            throw new AssertionError("Rabbit 구독 실패: exchange=" + route.exchange() + " routingKey=" + b.get("routing_key") + " — " + e, e);
        }
    }

    final class Subscription implements AutoCloseable {
        private final Route route;
        private final Channel ch;
        private final String queue;
        private final LinkedBlockingQueue<Msg> inbox = new LinkedBlockingQueue<>();
        private final List<Msg> seen = new ArrayList<>();
        private volatile String tag;
        private boolean closed;

        private Subscription(Route route, Channel ch, String queue) { this.route = route; this.ch = ch; this.queue = queue; }

        String queue() { return queue; }

        private int drain(long waitMs) throws InterruptedException {
            Msg m = inbox.poll(waitMs, TimeUnit.MILLISECONDS);
            if (m == null) return 0;
            seen.add(m);
            return 1 + inbox.drainTo(seen);
        }

        /** 조건에 맞는 첫 메시지(이전 호출에서 받은 것 포함). 타임아웃이면 AssertionError("메시지 미수신: …"). */
        Msg awaitMessage(Predicate<Msg> f, Duration t) {
            long deadline = System.nanoTime() + t.toNanos();
            int scanned = 0;
            try {
                while (true) {
                    for (; scanned < seen.size(); scanned++) if (f.test(seen.get(scanned))) return seen.get(scanned);
                    long left = (deadline - System.nanoTime()) / 1_000_000;
                    if (left <= 0) throw new AssertionError("메시지 미수신: exchange=" + route.exchange() + " routingKey=" + route.routingKey()
                            + " filter=" + f + " seen=" + seen.size());
                    drain(Math.min(left, 200));
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new AssertionError("수신 대기 인터럽트", e);
            }
        }

        /** quiet 동안 새 메시지가 없을 때까지 받은 뒤 tid 메시지(헤더 bbtg-tid 또는 본문 포함)만 반환. 상한 quiet×5 + 10초. */
        List<Msg> messagesWithTid(Duration quiet) {
            long hardStop = System.nanoTime() + quiet.multipliedBy(5).plusSeconds(10).toNanos();
            long lastNew = System.nanoTime();
            try {
                while (System.nanoTime() - lastNew < quiet.toNanos() && System.nanoTime() < hardStop) {
                    if (drain(200) > 0) lastNew = System.nanoTime();
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            List<Msg> out = new ArrayList<>();
            for (Msg m : seen) if (tid.equals(m.headers().get(TID_HEADER)) || m.body().contains(tid)) out.add(m);
            return out;
        }

        @Override public void close() {
            if (closed) return;
            closed = true;
            try {
                if (ch.isOpen()) {
                    if (tag != null) ch.basicCancel(tag);
                    ch.queueDelete(queue);
                }
            } catch (IOException ignored) { /* exclusive·autoDelete 큐 — 연결 종료 시 브로커가 지운다 */ }
        }
    }

    @Override public void close() {
        if (closed) return;
        closed = true;
        try {
            for (Subscription s : subscriptions) s.close();
            for (Connection c : connections.values()) {
                try { if (c.isOpen()) c.close(5_000); } catch (IOException ignored) { /* 이미 닫힘 */ }
            }
        } finally {
            ListenerEnv.recordProbeRun(tid, openedAt);                                  // 공유 모드 테스트 실행 구간 (L8·L9)
        }
    }

    /** selftest: --dry-run-publish <tid> <exchange> <routingKey> <body> [k=v…] — 발행 속성(브로커 미접속).
     *  --dry-run-subscribe <tid> <exchange> <type> <routingKey> <queue> — 연결 없이 subscribe 검사 경로. */
    public static void main(String[] a) {
        if (a.length >= 5 && "--dry-run-publish".equals(a[0])) {
            Map<String, String> headers = new LinkedHashMap<>();
            for (String kv : Arrays.asList(a).subList(5, a.length)) {
                int eq = kv.indexOf('=');
                if (eq > 0) headers.put(kv.substring(0, eq), kv.substring(eq + 1));
            }
            AMQP.BasicProperties p = properties(a[1], headers);
            System.out.println("exchange=" + a[2]);
            System.out.println("routingKey=" + a[3]);
            System.out.println("mandatory=true");
            System.out.println("contentType=" + p.getContentType());
            System.out.println("deliveryMode=" + p.getDeliveryMode());
            for (Map.Entry<String, Object> h : p.getHeaders().entrySet()) System.out.println("header " + h.getKey() + "=" + h.getValue());
        } else if (a.length >= 6 && "--dry-run-subscribe".equals(a[0])) {
            RabbitProbe probe = new RabbitProbe(a[1]);                            // 연결 없음 — 검사가 채널보다 먼저여야 통과한다
            try {
                probe.subscribe(new Route("/", a[2], a[3], a[4], a[5], J8.<String, Object>mapOf()));
                System.out.println("subscribe=OK");
            } catch (RuntimeException | AssertionError e) {
                System.out.println("subscribe=" + e.getClass().getSimpleName() + ": " + e.getMessage());
            }
        }
    }
}
