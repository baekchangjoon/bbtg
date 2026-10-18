package com.example.order.config;

import com.example.order.listener.InvalidOrderException;
import java.util.LinkedHashMap;
import java.util.Map;
import org.apache.kafka.common.serialization.ByteArraySerializer;
import org.springframework.boot.autoconfigure.kafka.KafkaProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.core.DefaultKafkaProducerFactory;
import org.springframework.kafka.core.KafkaOperations;
import org.springframework.kafka.core.KafkaTemplate;
import org.springframework.kafka.listener.DeadLetterPublishingRecoverer;
import org.springframework.kafka.listener.DefaultErrorHandler;
import org.springframework.util.backoff.FixedBackOff;

@Configuration
public class KafkaErrorConfig {

    @Bean
    public DefaultErrorHandler kafkaErrorHandler(KafkaTemplate<Object, Object> template, KafkaProperties properties) {
        // 역직렬화 실패 레코드는 원본 byte[] 로 DLT 에 보낸다
        Map<String, Object> bytesConfig = new LinkedHashMap<>(properties.buildProducerProperties(null));
        bytesConfig.put("value.serializer", ByteArraySerializer.class);
        KafkaTemplate<Object, Object> bytesTemplate = new KafkaTemplate<>(new DefaultKafkaProducerFactory<>(bytesConfig));
        Map<Class<?>, KafkaOperations<?, ?>> templates = new LinkedHashMap<>();
        templates.put(byte[].class, bytesTemplate);
        templates.put(Object.class, template);
        DefaultErrorHandler handler = new DefaultErrorHandler(
                new DeadLetterPublishingRecoverer(templates), new FixedBackOff(200L, 2L));
        handler.addNotRetryableExceptions(InvalidOrderException.class);
        return handler;
    }
}
