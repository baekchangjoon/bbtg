package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class MultiTopic {
    @KafkaListener(topics = {"m1", "m2"}, groupId = "g-m")
    public void onMulti(String message) {
    }
}
