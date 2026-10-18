package com.example.stat;

import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import com.github.kagkarlsson.scheduler.task.schedule.Schedules;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;

@Configuration
class CatalogTasks {
    @Bean
    OneTimeTask<String> catalogTask(JdbcTemplate jdbc) {
        return Tasks.oneTime("catalog", String.class)
                .execute((inst, ctx) -> jdbc.update("INSERT INTO CATALOG_T (id) VALUES (?)", inst.getData()));
    }
}
