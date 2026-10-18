package com.example.stat;

import org.jobrunr.jobs.annotations.Job;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
class SepJobs {
    @Recurring(id = "sep", cron = "0 2 * * *")
    public void run() { }
}
