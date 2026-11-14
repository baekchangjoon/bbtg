package com.example.settle.quartz;

import java.sql.Timestamp;
import java.time.Instant;
import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

public class HealthPingJob implements Job {
    @Autowired
    private JdbcTemplate jdbc;

    @Override
    public void execute(JobExecutionContext ctx) {
        jdbc.update("INSERT INTO RATE_CACHE(currency, rate, refreshed_at) VALUES ('PING', 1, ?) "
                + "ON DUPLICATE KEY UPDATE refreshed_at = VALUES(refreshed_at)", Timestamp.from(Instant.now()));
    }
}
