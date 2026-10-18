package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.scheduling.annotation.Async;
import org.springframework.stereotype.Component;

@Component
public class AsyncListener {
    @Async
    @KafkaListener(topics = "a1", groupId = "g-a1")
    public void onA1(String message) {
    }
}
