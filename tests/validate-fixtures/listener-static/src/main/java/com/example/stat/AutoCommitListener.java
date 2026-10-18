package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class AutoCommitListener {
    @KafkaListener(topics = "a2", groupId = "g-a2", properties = "enable.auto.commit=true")
    public void onA2(String message) {
    }
}
