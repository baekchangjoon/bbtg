package com.example.stat;

import org.apache.kafka.streams.StreamsBuilder;
import org.apache.kafka.streams.kstream.KStream;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.kafka.annotation.EnableKafkaStreams;

@Configuration
@EnableKafkaStreams
public class StreamsConfig {
    @Bean
    public KStream<String, String> upperStream(StreamsBuilder builder) {
        KStream<String, String> stream = builder.stream("streams-in");
        stream.mapValues(String::toUpperCase).to("streams-out");
        return stream;
    }
}
