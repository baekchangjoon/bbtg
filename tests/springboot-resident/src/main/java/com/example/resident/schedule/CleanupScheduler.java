package com.example.resident.schedule;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class CleanupScheduler {
    private final JdbcTemplate jdbcTemplate;

    public CleanupScheduler(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Scheduled(cron = "${app.cleanup.cron}")
    public void purge() {
        jdbcTemplate.update("DELETE FROM purge_queue WHERE created_at < NOW() - INTERVAL 1 DAY");
    }
}
