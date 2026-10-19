package com.github.kagkarlsson.scheduler;

import com.github.kagkarlsson.scheduler.task.TaskInstance;
import com.github.kagkarlsson.scheduler.task.TaskInstanceId;
import java.time.Instant;
import java.util.List;
import java.util.Optional;

/** selftest 전용 스텁 (실제 jar 아님) — DbJobInvokeRunner 가 리플렉션으로 부르는 4개 메서드만. */
public interface SchedulerClient {
    List<ScheduledExecution<Object>> getScheduledExecutions();

    boolean reschedule(TaskInstanceId taskInstance, Instant newExecutionTime);

    <T> boolean scheduleIfNotExists(TaskInstance<T> taskInstance, Instant executionTime);

    Optional<ScheduledExecution<Object>> getScheduledExecution(TaskInstanceId taskInstance);
}
