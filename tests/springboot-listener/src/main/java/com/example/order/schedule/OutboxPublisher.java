package com.example.order.schedule;

import com.example.order.mapper.OutboxMapper;
import com.example.order.mapper.OutboxMapper.Outbox;
import java.util.LinkedHashMap;
import java.util.Map;
import org.apache.kafka.common.serialization.StringSerializer;
import org.springframework.boot.autoconfigure.kafka.KafkaProperties;
import org.springframework.kafka.core.DefaultKafkaProducerFactory;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class OutboxPublisher {

    private final OutboxMapper mapper;
    private final KafkaTemplate<String, String> kafka;

    /**
     * 전용 StringSerializer 템플릿을 빈이 아닌 필드로 만든다. 두 번째 KafkaTemplate 빈을 등록하면
     * Boot 기본 kafkaTemplate(JsonSerializer, @SendTo 회신용)의 ConditionalOnMissingBean 이 꺼지기 때문이다.
     * payload 가 JSON 문자열로 이중 인코딩되지 않고 원문 그대로 발행된다.
     */
    public OutboxPublisher(OutboxMapper mapper, KafkaProperties properties) {
        this.mapper = mapper;
        Map<String, Object> config = new LinkedHashMap<>(properties.buildProducerProperties(null));
        config.put("key.serializer", StringSerializer.class);
        config.put("value.serializer", StringSerializer.class);
        this.kafka = new KafkaTemplate<>(new DefaultKafkaProducerFactory<String, String>(config));
    }

    @Scheduled(cron = "${app.outbox.cron}")
    public void publishPending() {
        for (Outbox outbox : mapper.findNew()) {
            kafka.send("outbox-events", outbox.id(), outbox.payload()).join();
            mapper.markSent(outbox.id());
        }
    }
}
