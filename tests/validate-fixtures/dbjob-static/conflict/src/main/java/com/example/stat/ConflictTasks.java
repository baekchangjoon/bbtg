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
class ConflictTasks {
    @Bean
    OneTimeTask<String> notify2(JdbcTemplate jdbc) {
        return Tasks.oneTime("notify2", String.class)
                .execute((inst, ctx) -> jdbc.update("INSERT INTO NOTIFY2 (user_id) VALUES (?)", inst.getData()));
    }

    @Bean
    RecurringTask<Void> sweeper(JdbcTemplate jdbc) {
        return Tasks.recurring("sweeper", Schedules.fixedDelay(Duration.ofSeconds(30)))
                .execute((inst, ctx) -> jdbc.update("DELETE FROM NOTIFY2"));
    }
}
