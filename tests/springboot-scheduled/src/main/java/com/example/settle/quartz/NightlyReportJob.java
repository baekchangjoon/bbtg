package com.example.settle.quartz;

import java.sql.Timestamp;
import java.time.Instant;
import org.quartz.JobExecutionContext;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.quartz.QuartzJobBean;

public class NightlyReportJob extends QuartzJobBean {
    @Autowired
    private JdbcTemplate jdbc;

    @Override
    protected void executeInternal(JobExecutionContext ctx) {
        jdbc.update("INSERT INTO REPORT(kind, body, created_at) VALUES ('nightly', 'ok', ?)", Timestamp.from(Instant.now()));
    }
}
