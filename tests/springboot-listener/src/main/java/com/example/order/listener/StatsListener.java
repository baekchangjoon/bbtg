package com.example.order.listener;

import com.example.order.mapper.StatsMapper;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class StatsListener {

    private final StatsMapper mapper;

    public StatsListener(StatsMapper mapper) {
        this.mapper = mapper;
    }

    @KafkaListener(topics = "${app.kafka.pageview-topic}", groupId = "stats-svc",
            properties = "spring.json.value.default.type=com.example.order.listener.PageView")
    public void onPageView(PageView view) {
        mapper.increment(view.day());
    }
}
