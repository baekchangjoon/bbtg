package com.example.stat;

import org.jobrunr.jobs.annotations.Job;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
class ZoneJobs {
    @Recurring(id = "z1", cron = "${app.z1}")
    public void target() { }

    @Recurring(id = "z-hard", cron = "0 3 * * *", zoneId = "Asia/Seoul")
    public void hard() { }
}
