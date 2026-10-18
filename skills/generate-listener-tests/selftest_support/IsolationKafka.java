package bbtg.selftest;

import io.bbtg.override.ListenerIsolationConfig;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.MapPropertySource;
import org.springframework.kafka.annotation.EnableKafka;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.config.KafkaListenerEndpointRegistry;
import org.springframework.kafka.core.ConsumerFactory;
import org.springframework.kafka.core.DefaultKafkaConsumerFactory;
import org.springframework.kafka.listener.MessageListenerContainer;

/** REQ-228/229 최소 Spring 컨텍스트 (Kafka): @EnableKafka + 도달 불가 bootstrap(localhost:1) + 리스너 빈 4개 + ListenerIsolationConfig.
 *  브로커 없이 refresh 하고 레지스트리 컨테이너별 autoStartup·group·auto.offset.reset 을 "C …" 줄로 찍는다. 대상 컨테이너는 기동을 시도하므로
 *  연결 실패 로그가 나와도 된다 — 판정은 isAutoStartup·group 값만 본다. */
public class IsolationKafka {
    static final AtomicInteger EXIT = new AtomicInteger(-1);

    @Configuration
    @EnableKafka
    static class Cfg {
        @Bean
        ConsumerFactory<String, String> consumerFactory() {
            Map<String, Object> p = new HashMap<>();
            p.put(ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, "localhost:1");
            p.put(ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class);
            p.put(ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class);
            return new DefaultKafkaConsumerFactory<>(p);
        }

        @Bean
        ConcurrentKafkaListenerContainerFactory<String, String> kafkaListenerContainerFactory(ConsumerFactory<String, String> cf) {
            ConcurrentKafkaListenerContainerFactory<String, String> f = new ConcurrentKafkaListenerContainerFactory<>();
            f.setConsumerFactory(cf);
            return f;
        }

        /** RecordFilterStrategy → 리스너가 FilteringMessageListenerAdapter(delegate) 로 감싸진다. */
        @Bean
        ConcurrentKafkaListenerContainerFactory<String, String> filteringFactory(ConsumerFactory<String, String> cf) {
            ConcurrentKafkaListenerContainerFactory<String, String> f = new ConcurrentKafkaListenerContainerFactory<>();
            f.setConsumerFactory(cf);
            f.setRecordFilterStrategy(rec -> false);
            return f;
        }
    }

    static AnnotationConfigApplicationContext boot(String target) {
        AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext();
        Map<String, Object> props = new HashMap<>();
        props.put("bbtg.listener.target", target);
        props.put("bbtg.listener.group-suffix", ".T1");
        ctx.getEnvironment().getPropertySources().addFirst(new MapPropertySource("bbtg-selftest", props));
        ctx.register(Cfg.class, L1.class, L2.class, L3.class, L4.class, ListenerIsolationConfig.class);
        ctx.refresh();
        return ctx;
    }

    static void dump(AnnotationConfigApplicationContext ctx) {
        List<MessageListenerContainer> cs = new ArrayList<>(ctx.getBean(KafkaListenerEndpointRegistry.class).getListenerContainers());
        cs.sort(Comparator.comparing(c -> String.valueOf(c.getGroupId()) + "|" + String.join(",", c.getContainerProperties().getTopics())));
        for (MessageListenerContainer c : cs) {
            Object listener = c.getContainerProperties().getMessageListener();
            System.out.println("C id=" + c.getListenerId() + " auto=" + c.isAutoStartup() + " running=" + c.isRunning() + " group=" + c.getGroupId()
                    + " reset=" + c.getContainerProperties().getKafkaConsumerProperties().getProperty("auto.offset.reset", "-")
                    + " topics=" + String.join(",", c.getContainerProperties().getTopics())
                    + " listener=" + (listener == null ? "-" : listener.getClass().getSimpleName()));
        }
    }

    public static void main(String[] args) throws Exception {
        ListenerIsolationConfig.EXIT_HOOK = code -> EXIT.set(code);
        for (String sc : args) {
            System.out.println("=== " + sc);
            String target;
            switch (sc) {
                case "byMethod": target = "bbtg.selftest.L2#on"; break;
                case "byId": target = "a"; break;
                case "retryTopics": target = "bbtg.selftest.L3#on"; break;
                case "filtering": target = "bbtg.selftest.L4#on"; break;
                case "notFound": target = "nope"; System.setProperty("bbtg.listener.notfound-ms", "500"); break;
                default: continue;
            }
            AnnotationConfigApplicationContext ctx = boot(target);
            try {
                if ("byMethod".equals(sc)) System.out.println("R phase=" + new ListenerIsolationConfig().getPhase());
                if ("notFound".equals(sc)) {
                    long deadline = System.currentTimeMillis() + 5000;
                    while (EXIT.get() < 0 && System.currentTimeMillis() < deadline) TimeUnit.MILLISECONDS.sleep(50);
                    System.out.println("R exit=" + EXIT.get());
                }
                dump(ctx);
            } finally {
                ctx.close();
            }
        }
        System.out.flush();
        Runtime.getRuntime().halt(0);                     // Kafka 클라이언트 잔여 스레드를 기다리지 않는다
    }
}

class L1 {
    @KafkaListener(id = "a", topics = "t1", groupId = "g1")
    public void on(String m) { }
}

class L2 {
    @KafkaListener(topics = "t2", groupId = "g2", properties = "auto.offset.reset=latest")
    public void on(String m) { }
}

/** @RetryableTopic 처럼 같은 메서드를 쓰는 컨테이너 2개. */
class L3 {
    @KafkaListener(topics = "t3", groupId = "g3")
    @KafkaListener(topics = "t3-retry", groupId = "g3")
    public void on(String m) { }
}

class L4 {
    @KafkaListener(topics = "t4", groupId = "g4", containerFactory = "filteringFactory")
    public void on(String m) { }
}
