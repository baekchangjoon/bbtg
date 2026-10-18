package com.example.stat;

import java.util.Map;
import org.springframework.stereotype.Component;
import reactor.kafka.receiver.KafkaReceiver;
import reactor.kafka.receiver.ReceiverOptions;

@Component
public class ReactorRx {
    public void start(Map<String, Object> props) {
        ReceiverOptions<String, String> options = ReceiverOptions.<String, String>create(props).subscription(java.util.List.of("rx-t"));
        KafkaReceiver.create(options).receive().subscribe(record -> { });
    }
}
