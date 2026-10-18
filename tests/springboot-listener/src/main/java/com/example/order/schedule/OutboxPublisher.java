package com.example.order.schedule;

import com.example.order.mapper.OutboxMapper;
import com.example.order.mapper.OutboxMapper.Outbox;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class OutboxPublisher {

    private final OutboxMapper mapper;
    private final KafkaTemplate<String, Object> kafka;

    public OutboxPublisher(OutboxMapper mapper, KafkaTemplate<String, Object> kafka) {
        this.mapper = mapper;
        this.kafka = kafka;
    }

    @Scheduled(cron = "${app.outbox.cron}")
    public void publishPending() {
        for (Outbox outbox : mapper.findNew()) {
            kafka.send("outbox-events", outbox.id(), outbox.payload()).join();
            mapper.markSent(outbox.id());
        }
    }
}
