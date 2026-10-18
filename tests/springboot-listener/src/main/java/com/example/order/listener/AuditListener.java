package com.example.order.listener;

import com.example.order.mapper.AuditMapper;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class AuditListener {

    private final AuditMapper mapper;

    public AuditListener(AuditMapper mapper) {
        this.mapper = mapper;
    }

    @KafkaListener(topics = "audit", groupId = "audit-svc",
            properties = "spring.json.value.default.type=com.example.order.listener.AuditEvent")
    public void onAudit(AuditEvent event) {
        mapper.add(1);
    }
}
