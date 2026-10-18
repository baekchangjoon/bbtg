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
class ComplexTasks {
    @Bean
    OneTimeTask<String> complex(JdbcTemplate jdbc) {
        return Tasks.oneTime("complex", String.class).execute((inst, ctx) -> {
            jdbc.update("INSERT INTO COMPLEX_T (id) VALUES (?)", inst.getData());
            jdbc.update("UPDATE COMPLEX_T SET seen = 1 WHERE id = ?", inst.getData());
        });
    }
}
