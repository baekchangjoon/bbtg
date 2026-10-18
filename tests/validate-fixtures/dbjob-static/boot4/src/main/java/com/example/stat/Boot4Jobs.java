package com.example.stat;

import org.jobrunr.jobs.annotations.Job;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
class Boot4Jobs {
    @Recurring(id = "b4", cron = "0 2 * * *")
    public void run() { }
}
