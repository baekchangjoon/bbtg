package com.example.dbjob.tasks;

import com.example.dbjob.service.NotifyService;
import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class NotifyTaskConfig {

    @Bean
    OneTimeTask<String> notifyUser(NotifyService notifyService) {
        return Tasks.oneTime("notify-user", String.class)
                .execute((inst, ctx) -> notifyService.notify(inst.getData()));
    }
}
