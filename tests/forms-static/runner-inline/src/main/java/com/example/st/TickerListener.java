package com.example.st;

import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class TickerListener {
    private final JdbcTemplate jdbcTemplate;

    public TickerListener(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void onReady() throws InterruptedException {
        while (true) {
            jdbcTemplate.update("INSERT INTO ticker_log (at) VALUES (NOW(3))");
            Thread.sleep(1000);
        }
    }
}
