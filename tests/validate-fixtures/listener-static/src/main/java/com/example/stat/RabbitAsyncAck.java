package com.example.stat;

import com.rabbitmq.client.Channel;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.amqp.support.AmqpHeaders;
import org.springframework.messaging.handler.annotation.Header;
import org.springframework.stereotype.Component;

@Component
public class RabbitAsyncAck {
    private final ExecutorService executor = Executors.newFixedThreadPool(2);

    @RabbitListener(queues = "ack.q", ackMode = "MANUAL")
    public void onAck(String message, Channel channel, @Header(AmqpHeaders.DELIVERY_TAG) long tag) {
        executor.submit(() -> channel.basicAck(tag, false));
    }
}
