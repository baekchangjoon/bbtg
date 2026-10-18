package com.example.dbjob.tasks;

import com.example.dbjob.mapper.ExpiringMapper;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import com.github.kagkarlsson.scheduler.task.schedule.Schedules;
import java.time.LocalTime;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class PurgeTaskConfig {

    @Bean
    RecurringTask<Void> purgeExpired(ExpiringMapper expiringMapper) {
        return Tasks.recurring("purge-expired", Schedules.daily(LocalTime.of(4, 0)))
                .execute((inst, ctx) -> expiringMapper.deleteExpired());
    }
}
