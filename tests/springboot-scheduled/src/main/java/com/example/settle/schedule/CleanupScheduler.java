package com.example.settle.schedule;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class CleanupScheduler {
    private final JdbcTemplate jdbc;

    public CleanupScheduler(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Scheduled(cron = "0 0 3 * * *")
    public void purgeExpired() {
        jdbc.update("DELETE FROM ORDERS WHERE status = 'EXPIRED'");
    }
}
