package com.example.settle;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.web.client.RestTemplate;

@SpringBootApplication
public class SettleApplication {
    public static void main(String[] args) {
        System.exit(SpringApplication.exit(SpringApplication.run(SettleApplication.class, args)));
    }

    @Bean
    public RestTemplate restTemplate() { return new RestTemplate(); }
}
