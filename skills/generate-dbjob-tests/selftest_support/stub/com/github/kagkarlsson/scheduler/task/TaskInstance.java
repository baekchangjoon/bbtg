package com.github.kagkarlsson.scheduler.task;

/** selftest 전용 스텁 (실제 jar 아님). */
public class TaskInstance<T> implements TaskInstanceId {
    private final String taskName, id;
    private final T data;

    public TaskInstance(String taskName, String id, T data) { this.taskName = taskName; this.id = id; this.data = data; }

    @Override public String getTaskName() { return taskName; }

    @Override public String getId() { return id; }

    public T getData() { return data; }
}
