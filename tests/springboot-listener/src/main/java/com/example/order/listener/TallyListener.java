package com.example.order.listener;

import com.example.order.mapper.TallyMapper;
import org.springframework.amqp.rabbit.annotation.Queue;
import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.stereotype.Component;

@Component
public class TallyListener {

    private final TallyMapper mapper;

    public TallyListener(TallyMapper mapper) {
        this.mapper = mapper;
    }

    @RabbitListener(queuesToDeclare = @Queue("${app.rabbit.tally-queue}"))
    public void onTally(TallyEvent tally) {
        mapper.increment(tally.name());
    }
}
