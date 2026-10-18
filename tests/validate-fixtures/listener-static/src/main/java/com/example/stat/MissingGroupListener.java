package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class MissingGroupListener {
    @KafkaListener(topics = "missing-g", groupId = "${missing.group}")
    public void onMissing(String message) {
    }
}
