package com.example.order.listener;

import com.example.order.mapper.SlowMapper;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

@Component
public class SlowRabbitListener {

    private final SlowMapper mapper;

    public SlowRabbitListener(SlowMapper mapper) {
        this.mapper = mapper;
    }

    @RabbitListener(queues = "slow.q")
    public void onSlow(SlowEvent event) throws InterruptedException {
        Thread.sleep(3000);
        mapper.mark(event.id());
    }
}
