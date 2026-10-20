package com.example.st;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class WatchRunner implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    public WatchRunner(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) {
        new Thread(this::watch, "watch").start();
    }

    private void watch() {
        while (!Thread.currentThread().isInterrupted()) {
            jdbcTemplate.queryForObject("SELECT COUNT(*) FROM watch_target", Long.class);
            try {
                Thread.sleep(1000);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
    }
}
