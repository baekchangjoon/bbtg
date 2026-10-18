package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class CompetingA {
    @KafkaListener(topics = "shared-t", groupId = "g-shared")
    public void onShared(String message) {
    }
}
