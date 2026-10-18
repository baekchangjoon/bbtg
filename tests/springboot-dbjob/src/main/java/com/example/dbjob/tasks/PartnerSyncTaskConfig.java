package com.example.dbjob.tasks;

import com.example.dbjob.mapper.PartnerSyncMapper;
import com.example.dbjob.service.PartnerClient;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import com.github.kagkarlsson.scheduler.task.schedule.Schedules;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class PartnerSyncTaskConfig {

    @Bean
    RecurringTask<Void> partnerSync(@Value("${app.dbs.sync-schedule}") String schedule,
                                    PartnerClient partnerClient, PartnerSyncMapper partnerSyncMapper) {
        return Tasks.recurring("partner-sync", Schedules.parseSchedule(schedule))
                .execute((inst, ctx) -> partnerClient.sync(partnerSyncMapper));
    }
}
