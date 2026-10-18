package com.example.stat;

import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

@Component
public class RabbitCompetingB {
    @RabbitListener(queues = "shared.q")
    public void onShared(String message) {
    }
}
