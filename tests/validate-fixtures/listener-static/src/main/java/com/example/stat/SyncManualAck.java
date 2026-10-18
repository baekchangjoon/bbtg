package com.example.stat;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.core.ConsumerFactory;
import org.springframework.kafka.listener.ContainerProperties.AckMode;
import org.springframework.kafka.support.Acknowledgment;

@Configuration
public class SyncManualAck {
    @Bean
    public ConcurrentKafkaListenerContainerFactory<String, String> manualFactory(ConsumerFactory<String, String> consumerFactory) {
        ConcurrentKafkaListenerContainerFactory<String, String> factory = new ConcurrentKafkaListenerContainerFactory<>();
        factory.setConsumerFactory(consumerFactory);
        factory.getContainerProperties().setAckMode(AckMode.MANUAL);
        return factory;
    }

    @KafkaListener(topics = "ack-sync", groupId = "g-ack-sync", containerFactory = "manualFactory")
    public void onAck(String message, Acknowledgment ack) {
        ack.acknowledge();
    }
}
