package com.example.stat;

import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import com.github.kagkarlsson.scheduler.task.schedule.Schedules;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.stereotype.Component;

@Component
class MissingJobs {
    @Recurring(id = "mc", cron = "${missing.cron}")
    public void run() { }
}

@Configuration
class MissingTasks {
    @Bean
    RecurringTask<Void> dflt(@Value("${app.x:FIXED_DELAY|60s}") String schedule) {
        return Tasks.recurring("dflt", Schedules.parseSchedule(schedule))
                .execute((inst, ctx) -> { });
    }
}
