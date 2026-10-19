package com.github.kagkarlsson.scheduler.task;

/** selftest 전용 스텁 (실제 jar 아님) — 실제 db-scheduler 의 Task 인터페이스와 같은 메서드 시그니처. */
public interface Task<T> {
    String getName();

    Class<T> getDataClass();

    TaskInstance<T> instance(String id);

    TaskInstance<T> instance(String id, T data);
}
