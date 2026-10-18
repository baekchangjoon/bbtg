package com.example.stat;

import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import com.github.kagkarlsson.scheduler.task.schedule.Schedules;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.jobrunr.jobs.annotations.Recurring;
import org.springframework.stereotype.Component;

@Configuration
class CronFastTasks {
    @Bean
    RecurringTask<Void> cronfast() {
        return Tasks.recurring("cronfast", Schedules.cron("0 */5 * * * *"))
                .execute((inst, ctx) -> { });
    }
}

@Component
class JobrunrFast {
    @Recurring(id = "jrfast", cron = "*/10 * * * *")
    public void fast() { }

    @Recurring(id = "jrint", interval = "PT5M")
    public void interval() { }
}
