package com.example.sq;

import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

public class PurgeJob implements Job {
    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Override
    public void execute(JobExecutionContext context) {
        jdbcTemplate.update("INSERT INTO purge_log (created_at) VALUES (NOW())");
    }
}
