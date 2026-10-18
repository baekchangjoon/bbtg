package com.example.stat;

import org.springframework.kafka.annotation.KafkaHandler;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
@KafkaListener(topics = "multi", groupId = "g-multi")
public class MultiHandler {
    @KafkaHandler
    public void onString(String message) {
    }

    @KafkaHandler
    public void onInteger(Integer number) {
    }
}
