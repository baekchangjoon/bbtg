package com.example.stat;

import java.util.function.Consumer;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class StreamFn {
    @Bean
    public Consumer<String> ingest() {
        return message -> { };
    }
}
