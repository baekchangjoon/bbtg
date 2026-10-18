package com.example.stat;

import org.jobrunr.jobs.annotations.Job;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
class PrefixJobs {
    @Recurring(id = "pfx", cron = "0 2 * * *")
    public void run() { }
}
