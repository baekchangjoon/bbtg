package com.example.exec;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

/** F7 Boot fixture: @EnableScheduling 이 기본 ThreadPoolTaskScheduler 빈을 만든다. */
@SpringBootApplication
@EnableScheduling
public class ExecApplication {
    public static void main(String[] args) {
        SpringApplication.run(ExecApplication.class, args);
    }
}
