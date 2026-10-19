package com.github.kagkarlsson.scheduler;

import com.github.kagkarlsson.scheduler.task.TaskInstanceId;

/** selftest 전용 스텁 (실제 jar 아님). createdAt 은 스텁 Scheduler 가 "실행 중 → 완료(행 삭제)" 를 흉내 낼 때 쓴다. */
public class ScheduledExecution<D> {
    private final TaskInstanceId taskInstance;
    private final int consecutiveFailures;
    final long createdAt = System.currentTimeMillis();

    public ScheduledExecution(TaskInstanceId taskInstance, int consecutiveFailures) { this.taskInstance = taskInstance; this.consecutiveFailures = consecutiveFailures; }

    public TaskInstanceId getTaskInstance() { return taskInstance; }

    public int getConsecutiveFailures() { return consecutiveFailures; }
}
