package com.example.stat;

import java.util.List;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class BatchListener {
    @KafkaListener(topics = "batch-t", groupId = "g-batch")
    public void onBatch(List<String> messages) {
    }
}
