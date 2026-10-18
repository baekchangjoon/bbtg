package com.example.stat;

import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.messaging.handler.annotation.SendTo;
import org.springframework.stereotype.Component;

@Component
public class DefaultExchangeReply {
    @RabbitListener(queues = "r.in")
    @SendTo("replyQueue")
    public String onRequest(String request) {
        return request;
    }
}
