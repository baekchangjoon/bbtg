package com.example.order.listener;

import com.example.order.mapper.OrderLedgerMapper;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

@Component
public class OrderEventListener {

    private final OrderLedgerMapper mapper;

    public OrderEventListener(OrderLedgerMapper mapper) {
        this.mapper = mapper;
    }

    @KafkaListener(topics = "${app.kafka.order-topic}", groupId = "order-svc",
            properties = "spring.json.value.default.type=com.example.order.listener.OrderCreated")
    @Transactional
    public void onOrderCreated(OrderCreated event) {
        if (event.amount() == null || event.amount().signum() < 0) {
            throw new InvalidOrderException(event.orderId());
        }
        mapper.upsert(event.orderId(), event.amount());   // 멱등: ON DUPLICATE KEY UPDATE
    }
}
