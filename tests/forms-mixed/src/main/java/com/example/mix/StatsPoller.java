package com.example.mix;

import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** F7 대상 B: 효과 테이블 mix_stats 는 다른 동거 작업과 겹치지 않는다. */
@Component
public class StatsPoller {
    private final JdbcTemplate jdbcTemplate;
    private final ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor();

    public StatsPoller(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void start() {
        scheduler.scheduleWithFixedDelay(this::collect, 600, 600, TimeUnit.SECONDS);
    }

    public void collect() {
        jdbcTemplate.update("INSERT INTO mix_stats (created_at) VALUES (NOW(3))");
    }

    @PreDestroy
    public void stop() {
        scheduler.shutdownNow();
    }
}
