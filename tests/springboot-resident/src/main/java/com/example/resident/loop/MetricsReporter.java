package com.example.resident.loop;

import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.event.EventListener;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class MetricsReporter {
    private final JdbcTemplate jdbcTemplate;

    public MetricsReporter(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @EventListener(ApplicationReadyEvent.class)
    public void onReady() throws InterruptedException {
        while (true) {
            long used = Runtime.getRuntime().totalMemory() - Runtime.getRuntime().freeMemory();
            jdbcTemplate.update("INSERT INTO metrics_snapshot (taken_at, heap_used) VALUES (NOW(3), ?)", used);
            Thread.sleep(3000);
        }
    }
}
