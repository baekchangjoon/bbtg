package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class PatternListener {
    @KafkaListener(topicPattern = "evt.*", groupId = "g-pattern")
    public void onPattern(String message) {
    }
}
