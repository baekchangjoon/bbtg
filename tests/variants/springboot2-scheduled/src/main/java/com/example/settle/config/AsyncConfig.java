package com.example.settle.config;

import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableAsync;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;

@Configuration
@EnableAsync
public class AsyncConfig {
    // "taskExecutor" 별칭: @EnableScheduling 이 taskScheduler(ThreadPoolTaskScheduler, TaskExecutor 이기도 함)를 함께 등록하므로
    // 이름이 없으면 @Async 가 "More than one TaskExecutor" 로 SimpleAsyncTaskExecutor 에 폴백한다 — 이 풀을 @Async 기본 실행기로 고정한다.
    @Bean(name = {"applicationTaskExecutor", "taskExecutor"})
    ThreadPoolTaskExecutor applicationTaskExecutor() {
        ThreadPoolTaskExecutor executor = new ThreadPoolTaskExecutor();
        executor.setCorePoolSize(2);
        executor.setMaxPoolSize(4);
        executor.setThreadNamePrefix("settle-async-");
        return executor;
    }
}
