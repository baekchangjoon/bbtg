package com.example.stat;

import com.github.kagkarlsson.scheduler.task.ExecutionContext;
import com.github.kagkarlsson.scheduler.task.TaskInstance;
import com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;
import com.github.kagkarlsson.scheduler.task.helper.RecurringTask;
import com.github.kagkarlsson.scheduler.task.schedule.Schedules;
import org.springframework.stereotype.Component;

@Component
class Nightly extends RecurringTask<Void> {
    Nightly() {
        super("nightly", Schedules.daily(java.time.LocalTime.of(1, 0)), Void.class);
    }

    @Override
    public void executeRecurringly(TaskInstance<Void> taskInstance, ExecutionContext executionContext) {
    }
}

@Component
class Once extends OneTimeTask<String> {
    Once() {
        super("once", String.class);
    }

    @Override
    public void executeOnce(TaskInstance<String> taskInstance, ExecutionContext executionContext) {
    }
}
