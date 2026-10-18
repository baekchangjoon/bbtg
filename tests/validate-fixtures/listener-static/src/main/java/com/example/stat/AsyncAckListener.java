package com.example.stat;

import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.support.Acknowledgment;
import org.springframework.stereotype.Component;

@Component
public class AsyncAckListener {
    private final ExecutorService executor = Executors.newFixedThreadPool(2);

    @KafkaListener(topics = "ack-async", groupId = "g-ack-async")
    public void onAck(String message, Acknowledgment ack) {
        executor.submit(() -> ack.acknowledge());
    }
}
