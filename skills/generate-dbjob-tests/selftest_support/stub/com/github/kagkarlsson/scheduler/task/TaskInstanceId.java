package com.github.kagkarlsson.scheduler.task;

/** selftest 전용 스텁 — 실제 db-scheduler jar 가 아니라 DbJobInvokeRunner 가 리플렉션으로 부르는 이름·시그니처만 같다. */
public interface TaskInstanceId {
    String getTaskName();

    String getId();

    static TaskInstanceId of(String taskName, String id) {
        return new TaskInstanceId() {
            @Override public String getTaskName() { return taskName; }
            @Override public String getId() { return id; }
        };
    }
}
