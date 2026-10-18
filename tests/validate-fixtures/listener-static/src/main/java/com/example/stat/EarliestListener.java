package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class EarliestListener {
    @KafkaListener(topics = "early-t", groupId = "g-early", properties = "auto.offset.reset=earliest")
    public void onEarly(String message) {
    }
}
