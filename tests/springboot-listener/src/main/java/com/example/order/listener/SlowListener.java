package com.example.order.listener;

import com.example.order.mapper.SlowMapper;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class SlowListener {

    private final SlowMapper mapper;

    public SlowListener(SlowMapper mapper) {
        this.mapper = mapper;
    }

    @KafkaListener(topics = "slow", groupId = "slow-svc",
            properties = "spring.json.value.default.type=com.example.order.listener.SlowEvent")
    public void onSlow(SlowEvent event) throws InterruptedException {
        Thread.sleep(3000);
        mapper.mark(event.id());
    }
}
