package com.example.mix;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

/** E2E-F10 혼합 fixture: F6c @Scheduled + F7 Executor 둘 + F6a threaded 루프가 한 JVM 에 동거한다. */
@SpringBootApplication
@EnableScheduling
public class MixApplication {
    public static void main(String[] args) {
        SpringApplication.run(MixApplication.class, args);
    }
}
