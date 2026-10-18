package com.example.stat;

import org.jobrunr.jobs.annotations.Job;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
class OffJobs {
    @Recurring(id = "off", cron = "-")
    public void run() { }
}
