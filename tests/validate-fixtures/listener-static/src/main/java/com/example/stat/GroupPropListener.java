package com.example.stat;

import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.stereotype.Component;

@Component
public class GroupPropListener {
    @KafkaListener(topics = "attr-t", groupId = "g-attr", properties = "group.id=g-prop")
    public void onAttr(String message) {
    }
}
