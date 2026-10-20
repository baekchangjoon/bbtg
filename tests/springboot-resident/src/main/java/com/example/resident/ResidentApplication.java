package com.example.resident;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
public class ResidentApplication {
    public static void main(String[] args) {
        SpringApplication.run(ResidentApplication.class, args);
    }
}
