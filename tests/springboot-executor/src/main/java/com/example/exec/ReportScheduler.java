package com.example.exec;

import jakarta.annotation.PostConstruct;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.support.CronTrigger;
import org.springframework.stereotype.Component;

@Component
public class ReportScheduler {
    @Autowired
    private TaskScheduler taskScheduler;

    @Autowired
    private JdbcTemplate jdbcTemplate;

    @PostConstruct
    public void register() {
        taskScheduler.schedule(this::report, new CronTrigger("0 0 2 * * *"));
    }

    public void report() {
        jdbcTemplate.update("INSERT INTO report_log (created_at) VALUES (NOW(3))");
    }
}
