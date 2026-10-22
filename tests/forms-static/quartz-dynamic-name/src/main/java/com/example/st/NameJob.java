package com.example.st;

import org.quartz.Job;
import org.quartz.JobExecutionContext;
import org.springframework.jdbc.core.JdbcTemplate;

public class NameJob implements Job {
    @Override
    public void execute(JobExecutionContext context) {
        JdbcTemplate jdbcTemplate = (JdbcTemplate) context.getMergedJobDataMap().get("jdbcTemplate");
        jdbcTemplate.update("INSERT INTO name_log (at) VALUES (NOW(3))");
    }
}
