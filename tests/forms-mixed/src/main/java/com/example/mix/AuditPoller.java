package com.example.mix;

import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** F7 동거 음성 대조: 첫 지연 0초라 기동 즉시 mix_audit 에 쓴다 — agent 가 suppress 하지 않으면 다른 대상의 "무력화" 효과 0 단언이 실패한다. */
@Component
public class AuditPoller {
    private final JdbcTemplate jdbcTemplate;
    private final ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor();

    public AuditPoller(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void start() {
        scheduler.scheduleWithFixedDelay(this::audit, 0, 600, TimeUnit.SECONDS);
    }

    public void audit() {
        jdbcTemplate.update("INSERT INTO mix_audit (created_at) VALUES (NOW(3))");
    }

    @PreDestroy
    public void stop() {
        scheduler.shutdownNow();
    }
}
