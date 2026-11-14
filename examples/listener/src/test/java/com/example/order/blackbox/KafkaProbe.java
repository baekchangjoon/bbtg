package com.example.order.blackbox;
// bbtg-support-version: 4d

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Properties;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Predicate;
import java.util.stream.Collectors;
import org.apache.kafka.clients.admin.Admin;
import org.apache.kafka.clients.admin.AdminClientConfig;
import org.apache.kafka.clients.admin.ConsumerGroupDescription;
import org.apache.kafka.clients.admin.NewTopic;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.clients.consumer.OffsetAndMetadata;
import org.apache.kafka.clients.producer.KafkaProducer;
import org.apache.kafka.clients.producer.ProducerConfig;
import org.apache.kafka.clients.producer.ProducerRecord;
import org.apache.kafka.clients.producer.RecordMetadata;
import org.apache.kafka.common.PartitionInfo;
import org.apache.kafka.common.TopicPartition;
import org.apache.kafka.common.errors.TopicExistsException;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.apache.kafka.common.serialization.StringSerializer;

/** Kafka 발행·완료 장벽·수신 관측 (bbtg generate-listener-tests 템플릿, spec §2.1·§2.2·§4.3). 내부 클래스 import 없음.
 *  모든 레코드에 헤더 bbtg-tid 를 붙인다. 구독은 group 없이 assign 하므로 consumer group 을 만들지 않는다(누수 대상 아님). */
final class KafkaProbe implements AutoCloseable {
    static final String TID_HEADER = "bbtg-tid";
    static final String TYPE_HEADER = "__TypeId__";

    static final class Sent {
        private final String topic;
        private final int partition;
        private final long offset;

        Sent(String topic, int partition, long offset) {
            this.topic = topic;
            this.partition = partition;
            this.offset = offset;
        }

        String topic() { return topic; }
        int partition() { return partition; }
        long offset() { return offset; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Sent)) return false;
            Sent other = (Sent) o;
            return java.util.Objects.equals(topic, other.topic)
                && partition == other.partition
                && offset == other.offset;
        }

        @Override public int hashCode() { return java.util.Objects.hash(topic, partition, offset); }

        @Override public String toString() { return "Sent[topic=" + topic + ", partition=" + partition + ", offset=" + offset + "]"; }
    }

    static final class Rec {
        private final String key;
        private final String value;
        private final Map<String, String> headers;
        private final long offset;

        Rec(String key, String value, Map<String, String> headers, long offset) {
            this.key = key;
            this.value = value;
            this.headers = headers;
            this.offset = offset;
        }

        String key() { return key; }
        String value() { return value; }
        Map<String, String> headers() { return headers; }
        long offset() { return offset; }

        @Override public boolean equals(Object o) {
            if (this == o) return true;
            if (!(o instanceof Rec)) return false;
            Rec other = (Rec) o;
            return java.util.Objects.equals(key, other.key)
                && java.util.Objects.equals(value, other.value)
                && java.util.Objects.equals(headers, other.headers)
                && offset == other.offset;
        }

        @Override public int hashCode() { return java.util.Objects.hash(key, value, headers, offset); }

        @Override public String toString() { return "Rec[key=" + key + ", value=" + value + ", headers=" + headers + ", offset=" + offset + "]"; }
    }

    private final String tid;
    private final KafkaProducer<String, String> producer;
    private final Admin admin;
    private final List<Subscription> subscriptions = new ArrayList<>();
    private final AtomicInteger subSeq = new AtomicInteger();
    private final java.time.Instant openedAt = java.time.Instant.now();
    private boolean closed;

    private KafkaProbe(String tid, KafkaProducer<String, String> producer, Admin admin) { this.tid = tid; this.producer = producer; this.admin = admin; }

    /** 프로듀서(acks=all) + AdminClient 1개씩. 소비는 subscribe 로 연다. */
    static KafkaProbe open(String tid) {
        Properties pp = new Properties();
        pp.put(ProducerConfig.BOOTSTRAP_SERVERS_CONFIG, ListenerEnv.kafkaBootstrap());
        pp.put(ProducerConfig.ACKS_CONFIG, "all");
        pp.put(ProducerConfig.KEY_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        pp.put(ProducerConfig.VALUE_SERIALIZER_CLASS_CONFIG, StringSerializer.class.getName());
        pp.put(ProducerConfig.CLIENT_ID_CONFIG, "bbtg-probe-" + tid);
        Properties ap = new Properties();
        ap.put(AdminClientConfig.BOOTSTRAP_SERVERS_CONFIG, ListenerEnv.kafkaBootstrap());
        return new KafkaProbe(tid, new KafkaProducer<>(pp), Admin.create(ap));
    }

    // ------------------------------------------------------------------ 발행 (REQ-219)

    /** 레코드 조립 (순수 함수): 사용자 헤더 + bbtg-tid(덮어씀) + typeHeader 가 있으면 __TypeId__. */
    static ProducerRecord<String, String> record(String tid, String topic, String key, String value, Map<String, String> headers, String typeHeader) {
        ProducerRecord<String, String> r = new ProducerRecord<>(topic, key, value);
        for (Map.Entry<String, String> h : headers.entrySet()) {
            if (TID_HEADER.equals(h.getKey())) continue;
            r.headers().add(h.getKey(), h.getValue() == null ? null : h.getValue().getBytes(StandardCharsets.UTF_8));
        }
        r.headers().add(TID_HEADER, tid.getBytes(StandardCharsets.UTF_8));
        if (typeHeader != null && !typeHeader.isEmpty() && !headers.containsKey(TYPE_HEADER))
            r.headers().add(TYPE_HEADER, typeHeader.getBytes(StandardCharsets.UTF_8));
        return r;
    }

    Sent send(String topic, String key, String value, Map<String, String> headers) {
        return send(topic, key, value, headers, null);
    }

    /** typeHeader = ListenerEnv.typeHeader(entryStem) (batch-map serialization.type_header, 없으면 null). 동기 전송 get(10s). */
    Sent send(String topic, String key, String value, Map<String, String> headers, String typeHeader) {
        try {
            RecordMetadata md = producer.send(record(tid, topic, key, value, headers, typeHeader)).get(10, TimeUnit.SECONDS);
            return new Sent(md.topic(), md.partition(), md.offset());
        } catch (ExecutionException | TimeoutException e) {
            throw new AssertionError("Kafka 발행 실패: topic=" + topic + " — " + e, e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AssertionError("Kafka 발행 인터럽트: topic=" + topic, e);
        }
    }

    // ------------------------------------------------------------------ 완료 장벽 (REQ-220, spec §2.2)

    /** 커밋 오프셋이 sent.offset + 1 이상이면 리스너가 그 레코드를 반환한 뒤다 (순수 함수). */
    static boolean committedReached(long committed, long offset) { return committed >= offset + 1; }

    static String timeoutMessage(Sent s, long committed, String group, String state, int members, String containerState) {
        return "처리 미완료: topic=" + s.topic() + " partition=" + s.partition() + " offset=" + s.offset() + " committed=" + committed
                + " group=" + group + " state=" + state + " members=" + members + " container=" + containerState
                + " — 리스너 미할당/예외 루프/ack 미호출 확인";
    }

    /** group 의 커밋 오프셋이 sent.offset + 1 이상이 될 때까지 200ms 폴링. 타임아웃이면 group 상태·멤버 수·공유 SUT 컨테이너 State 를 담은 AssertionError. */
    void awaitProcessed(Sent sent, String group, Duration timeout) {
        try {
            awaitProcessedChecked(sent, group, timeout);
        } catch (ExecutionException | TimeoutException e) {
            throw new AssertionError("완료 장벽 조회 실패: group=" + group + " topic=" + sent.topic() + " — " + e, e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AssertionError("완료 장벽 인터럽트: group=" + group, e);
        }
    }

    private void awaitProcessedChecked(Sent sent, String group, Duration timeout) throws ExecutionException, InterruptedException, TimeoutException {
        TopicPartition tp = new TopicPartition(sent.topic(), sent.partition());
        long deadline = System.nanoTime() + timeout.toNanos();
        long committed = -1;
        while (System.nanoTime() < deadline) {
            Map<TopicPartition, OffsetAndMetadata> offs = admin.listConsumerGroupOffsets(group)
                    .partitionsToOffsetAndMetadata().get(5, TimeUnit.SECONDS);
            OffsetAndMetadata om = offs.get(tp);
            committed = om == null ? -1 : om.offset();
            if (committedReached(committed, sent.offset())) return;
            Thread.sleep(200);
        }
        ConsumerGroupDescription d = admin.describeConsumerGroups(J8.listOf(group)).all().get(5, TimeUnit.SECONDS).get(group);
        throw new AssertionError(timeoutMessage(sent, committed, group, String.valueOf(d.state()), d.members().size(),
                ListenerEnv.sharedContainerState()));               // REQ-220b: 공유 SUT 컨테이너 State 포함
    }

    // ------------------------------------------------------------------ 수신 관측 (REQ-221)

    static String missMessage(String topic, String filter, int seen) { return "메시지 미수신: topic=" + topic + " filter=" + filter + " seen=" + seen; }

    /** 헤더 bbtg-tid 가 tid 이거나 값에 tid 가 들어 있다 (순수 함수). */
    static boolean hasTid(Rec r, String tid) {
        return tid.equals(r.headers().get(TID_HEADER)) || (r.value() != null && r.value().contains(tid));
    }

    private Properties consumerProps() {
        Properties p = new Properties();
        p.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, ListenerEnv.kafkaBootstrap());
        p.put(ConsumerConfig.ENABLE_AUTO_COMMIT_CONFIG, "false");                    // group 없이 assign — 커밋하지 않는다
        p.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        p.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class.getName());
        p.put(ConsumerConfig.CLIENT_ID_CONFIG, "bbtg-probe-" + tid + "-" + subSeq.incrementAndGet());
        return p;
    }

    /** 토픽이 없으면 만든다 (DLT·회신 토픽은 첫 발행 때 생긴다). 이미 있으면 무시. */
    private void ensureTopic(String topic) {
        try {
            admin.createTopics(J8.listOf(new NewTopic(topic, Optional.<Integer>empty(), Optional.<Short>empty()))).all().get(10, TimeUnit.SECONDS);
        } catch (ExecutionException e) {
            if (!(e.getCause() instanceof TopicExistsException)) throw new AssertionError("구독 토픽 생성 실패: " + topic + " — " + e.getCause(), e);
        } catch (TimeoutException e) {
            throw new AssertionError("구독 토픽 생성 10초 초과: " + topic, e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new AssertionError("구독 토픽 생성 인터럽트: " + topic, e);
        }
    }

    /** group 없이 assign + endOffsets 즉시 확정 + 명시 seek — 구독 시점 이후 레코드만 본다 (지연 평가 seek 는 첫 poll 전 레코드를 놓친다). 발행 전에 연다. */
    Subscription subscribe(String topic) {
        ensureTopic(topic);                                                       // createTopics, TopicExistsException 무시
        KafkaConsumer<String, String> c = new KafkaConsumer<>(consumerProps());   // group.id 없음, enable.auto.commit=false
        try {
            List<TopicPartition> parts = partitions(c, topic);
            c.assign(parts);
            Map<TopicPartition, Long> end = c.endOffsets(parts, Duration.ofSeconds(10));
            end.forEach(c::seek);
            Subscription s = new Subscription(topic, c, end);
            subscriptions.add(s);
            return s;
        } catch (RuntimeException | Error e) {
            c.close(Duration.ofSeconds(5));
            throw e;
        }
    }

    /** 새로 만든 토픽은 메타데이터 전파 전 partitionsFor 가 비어 있을 수 있다 — 10초까지 재시도. */
    private static List<TopicPartition> partitions(KafkaConsumer<String, String> c, String topic) {
        long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(10);
        while (true) {
            List<PartitionInfo> infos = c.partitionsFor(topic, Duration.ofSeconds(10));
            if (infos != null && !infos.isEmpty())
                return infos.stream().map(p -> new TopicPartition(topic, p.partition())).collect(Collectors.toList());
            if (System.nanoTime() > deadline) throw new AssertionError("토픽 파티션 정보 없음 (10초): " + topic);
            try {
                Thread.sleep(200);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
                throw new AssertionError("파티션 조회 인터럽트: " + topic, e);
            }
        }
    }

    final class Subscription implements AutoCloseable {
        private final String topic;
        private final KafkaConsumer<String, String> consumer;
        private final Map<TopicPartition, Long> start;
        private final List<Rec> seen = new ArrayList<>();
        private boolean closed;

        private Subscription(String topic, KafkaConsumer<String, String> consumer, Map<TopicPartition, Long> start) {
            this.topic = topic; this.consumer = consumer; this.start = start;
        }

        /** 시작 오프셋 이상의 새 레코드를 받아 seen 에 쌓는다. 받은 개수 반환. */
        private int pollOnce(Duration d) {
            int n = 0;
            for (ConsumerRecord<String, String> r : consumer.poll(d)) {
                Long from = start.get(new TopicPartition(r.topic(), r.partition()));
                if (from != null && r.offset() < from) continue;
                Map<String, String> h = new LinkedHashMap<>();
                for (Header x : r.headers()) h.put(x.key(), x.value() == null ? null : new String(x.value(), StandardCharsets.UTF_8));
                seen.add(new Rec(r.key(), r.value(), Collections.unmodifiableMap(h), r.offset()));
                n++;
            }
            return n;
        }

        /** 조건에 맞는 첫 레코드(이전 호출에서 이미 받은 것 포함). 타임아웃이면 AssertionError("메시지 미수신: …"). */
        Rec awaitRecord(Predicate<Rec> filter, Duration timeout) {
            long deadline = System.nanoTime() + timeout.toNanos();
            int scanned = 0;
            while (true) {
                for (; scanned < seen.size(); scanned++) if (filter.test(seen.get(scanned))) return seen.get(scanned);
                if (System.nanoTime() >= deadline) throw new AssertionError(missMessage(topic, String.valueOf(filter), seen.size()));
                pollOnce(Duration.ofMillis(200));
            }
        }

        /** quiet 동안 새 레코드가 없을 때까지 받은 뒤 tid 레코드만 반환 (부정 단언용 — 완료 장벽 뒤에 호출). 상한 quiet×5 + 10초. */
        List<Rec> recordsWithTid(Duration quiet) {
            long hardStop = System.nanoTime() + quiet.multipliedBy(5).plusSeconds(10).toNanos();
            long lastNew = System.nanoTime();
            while (System.nanoTime() - lastNew < quiet.toNanos() && System.nanoTime() < hardStop) {
                if (pollOnce(Duration.ofMillis(200)) > 0) lastNew = System.nanoTime();
            }
            List<Rec> out = new ArrayList<>();
            for (Rec r : seen) if (hasTid(r, tid)) out.add(r);
            return out;
        }

        @Override public void close() {
            if (closed) return;
            closed = true;
            consumer.close(Duration.ofSeconds(5));
        }
    }

    @Override public void close() {
        if (closed) return;
        closed = true;
        try {
            for (Subscription s : subscriptions) s.close();
            producer.close(Duration.ofSeconds(5));
            admin.close(Duration.ofSeconds(5));
        } finally {
            ListenerEnv.recordProbeRun(tid, openedAt);                                  // 공유 모드 테스트 실행 구간 (L8·L9)
        }
    }

    /** selftest: --dry-run-send <tid> <topic> <key> <value> [typeHeader|-] [k=v…] — 조립된 ProducerRecord 의 토픽·키·값·헤더(브로커 미접속). */
    public static void main(String[] a) {
        if (a.length >= 5 && "--dry-run-send".equals(a[0])) {
            String type = a.length > 5 && !"-".equals(a[5]) ? a[5] : null;
            Map<String, String> headers = new LinkedHashMap<>();
            for (String kv : Arrays.asList(a).subList(Math.min(6, a.length), a.length)) {
                int eq = kv.indexOf('=');
                if (eq > 0) headers.put(kv.substring(0, eq), kv.substring(eq + 1));
            }
            ProducerRecord<String, String> r = record(a[1], a[2], a[3], a[4], headers, type);
            System.out.println("topic=" + r.topic());
            System.out.println("key=" + r.key());
            System.out.println("value=" + r.value());
            for (Header h : r.headers()) System.out.println("header " + h.key() + "=" + new String(h.value(), StandardCharsets.UTF_8));
        }
    }
}
