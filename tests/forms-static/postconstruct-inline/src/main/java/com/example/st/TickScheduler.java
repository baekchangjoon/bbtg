package com.example.st;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
@EnableScheduling
public class TickScheduler {
    private final JdbcTemplate jdbcTemplate;

    public TickScheduler(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Scheduled(fixedDelayString = "${app.delay}")
    public void tick() {
        jdbcTemplate.update("INSERT INTO tick_log (at) VALUES (NOW(3))");
    }
}
