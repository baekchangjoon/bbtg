package com.example.stat;

import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

@Component
public class RabbitCompetingA {
    @RabbitListener(queues = "shared.q")
    public void onShared(String message) {
    }
}
