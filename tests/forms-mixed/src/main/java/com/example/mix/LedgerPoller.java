package com.example.mix;

import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** F7 대상 A: 효과 테이블 mix_ledger 가 LedgerLoop(F6a) 와 겹친다. */
@Component
public class LedgerPoller {
    private final JdbcTemplate jdbcTemplate;
    private final ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor();

    public LedgerPoller(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void start() {
        scheduler.scheduleWithFixedDelay(this::poll, 600, 600, TimeUnit.SECONDS);
    }

    public void poll() {
        jdbcTemplate.update("INSERT INTO mix_ledger (created_at) VALUES (NOW(3))");
    }

    @PreDestroy
    public void stop() {
        scheduler.shutdownNow();
    }
}
