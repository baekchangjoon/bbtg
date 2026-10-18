package com.example.stat;

import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.PlainScheduleAndData;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTaskWithPersistentSchedule;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTask;
import com.github.kagkarlsson.scheduler.task.helper.Tasks;
import com.github.kagkarlsson.scheduler.task.schedule.Schedules;
import java.time.Duration;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;

@Configuration
class CoexistTasks {
    @Bean
    OneTimeTask<String> notify3(JdbcTemplate jdbc) {
        return Tasks.oneTime("notify3", String.class)
                .execute((inst, ctx) -> jdbc.update("INSERT INTO NOTIFY3 (user_id) VALUES (?)", inst.getData()));
    }

    @Bean
    RecurringTaskWithPersistentSchedule<PlainScheduleAndData> psSweep(JdbcTemplate jdbc) {
        return Tasks.recurringWithPersistentSchedule("ps-sweep", PlainScheduleAndData.class)
                .execute((inst, ctx) -> jdbc.update("DELETE FROM NOTIFY3"));
    }
}
