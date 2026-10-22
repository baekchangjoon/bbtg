package com.example.mix;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class CleanupJob {
    private final JdbcTemplate jdbcTemplate;

    public CleanupJob(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Scheduled(cron = "0 */1 * * * *")
    public void purge() {
        jdbcTemplate.update("DELETE FROM mix_cleanup WHERE created_at < NOW(3)");
    }
}
