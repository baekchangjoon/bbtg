package bbtg.selftest;

import io.bbtg.override.ListenerIsolationConfig;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import org.springframework.amqp.rabbit.annotation.EnableRabbit;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.amqp.rabbit.config.SimpleRabbitListenerContainerFactory;
import org.springframework.amqp.rabbit.connection.CachingConnectionFactory;
import org.springframework.amqp.rabbit.connection.ConnectionFactory;
import org.springframework.amqp.rabbit.listener.AbstractMessageListenerContainer;
import org.springframework.amqp.rabbit.listener.MessageListenerContainer;
import org.springframework.amqp.rabbit.listener.RabbitListenerEndpointRegistry;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.MapPropertySource;

/** REQ-228 최소 Spring 컨텍스트 (Rabbit): @EnableRabbit + CachingConnectionFactory("localhost", 1) + 리스너 빈 2개 + ListenerIsolationConfig. */
public class IsolationRabbit {
    @Configuration
    @EnableRabbit
    static class Cfg {
        @Bean
        ConnectionFactory connectionFactory() { return new CachingConnectionFactory("localhost", 1); }

        @Bean
        SimpleRabbitListenerContainerFactory rabbitListenerContainerFactory(ConnectionFactory cf) {
            SimpleRabbitListenerContainerFactory f = new SimpleRabbitListenerContainerFactory();
            f.setConnectionFactory(cf);
            f.setRecoveryInterval(60_000L);
            return f;
        }
    }

    public static void main(String[] args) {
        for (String sc : args) {
            System.out.println("=== " + sc);
            String target;
            switch (sc) {
                case "byMethod": target = "bbtg.selftest.R2#on"; break;
                case "byId": target = "ra"; break;
                default: continue;
            }
            AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext();
            Map<String, Object> props = new HashMap<>();
            props.put("bbtg.listener.target", target);
            props.put("bbtg.listener.group-suffix", ".T1");
            ctx.getEnvironment().getPropertySources().addFirst(new MapPropertySource("bbtg-selftest", props));
            ctx.register(Cfg.class, R1.class, R2.class, ListenerIsolationConfig.class);
            ctx.refresh();
            try {
                List<MessageListenerContainer> cs = new ArrayList<>(ctx.getBean(RabbitListenerEndpointRegistry.class).getListenerContainers());
                cs.sort(Comparator.comparing(c -> String.join(",", ((AbstractMessageListenerContainer) c).getQueueNames())));
                for (MessageListenerContainer c : cs) {
                    AbstractMessageListenerContainer a = (AbstractMessageListenerContainer) c;
                    System.out.println("C id=" + a.getListenerId() + " auto=" + a.isAutoStartup() + " queues=" + String.join(",", a.getQueueNames()));
                }
            } finally {
                ctx.close();
            }
        }
        System.out.flush();
        Runtime.getRuntime().halt(0);
    }
}

class R1 {
    @RabbitListener(id = "ra", queues = "q1")
    public void on(String m) { }
}

class R2 {
    @RabbitListener(queues = "q2")
    public void on(String m) { }
}
