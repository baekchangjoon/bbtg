package com.example.stat;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.annotation.KafkaListener;
import org.springframework.kafka.config.ConcurrentKafkaListenerContainerFactory;
import org.springframework.kafka.core.ConsumerFactory;
import org.springframework.kafka.listener.ContainerProperties.AckMode;

@Configuration
public class TimeAck {
    @Bean
    public ConcurrentKafkaListenerContainerFactory<String, String> timeFactory(ConsumerFactory<String, String> consumerFactory) {
        ConcurrentKafkaListenerContainerFactory<String, String> factory = new ConcurrentKafkaListenerContainerFactory<>();
        factory.setConsumerFactory(consumerFactory);
        factory.getContainerProperties().setAckMode(AckMode.TIME);
        return factory;
    }

    @KafkaListener(topics = "ack-time", groupId = "g-ack-time", containerFactory = "timeFactory")
    public void onTime(String message) {
    }
}
