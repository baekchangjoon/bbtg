package com.example.sq;

import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;

public class ArchiveJob implements Job {
    @Autowired
    private JdbcTemplate jdbcTemplate;

    @Override
    public void execute(JobExecutionContext context) {
        jdbcTemplate.update("INSERT INTO archive_log (created_at) VALUES (NOW())");
    }
}
