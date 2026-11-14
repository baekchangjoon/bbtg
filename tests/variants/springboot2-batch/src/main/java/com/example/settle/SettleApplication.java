package com.example.settle;

import org.springframework.batch.core.configuration.annotation.EnableBatchProcessing;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.web.client.RestTemplate;

@SpringBootApplication
@EnableBatchProcessing
public class SettleApplication {
    public static void main(String[] args) {
        System.exit(SpringApplication.exit(SpringApplication.run(SettleApplication.class, args)));
    }

    @Bean
    public RestTemplate restTemplate() { return new RestTemplate(); }
}
