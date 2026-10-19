package com.github.kagkarlsson.scheduler;

import com.github.kagkarlsson.scheduler.task.TaskInstance;
import com.github.kagkarlsson.scheduler.task.TaskInstanceId;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.Optional;
import java.util.concurrent.CopyOnWriteArrayList;

/** selftest 전용 스텁 Scheduler (실제 jar 아님). 시스템 프로퍼티 stub.mode 로 행동을 바꾼다:
 *  started(기본: 스케줄 후 300ms 뒤 행 삭제 = 성공) | never-start | no-task(Task 빈 이름 불일치는 하니스가 처리) | fail(consecutive_failures=1) | hang(행이 남음) | park-fail(첫 reschedule 1회만 throw) | park-fail-always(heartbeat reschedule 항상 throw) | bad-json(하니스가 틀린 JSON 을 보냄). */
public class Scheduler implements SchedulerClient {
    /** 호출 기록 — 하니스가 "R log=…" 로 출력해 Python 이 단언한다. */
    public static final List<String> LOG = new CopyOnWriteArrayList<>();
    private static final long RUN_MS = 300;

    private final String mode = System.getProperty("stub.mode", "started");
    private final java.util.concurrent.atomic.AtomicBoolean firstReschedule = new java.util.concurrent.atomic.AtomicBoolean(true);
    private final List<ScheduledExecution<Object>> rows = new CopyOnWriteArrayList<>();

    public Scheduler() {
        rows.add(new ScheduledExecution<>(TaskInstanceId.of("heartbeat", "recurring"), 0));
        rows.add(new ScheduledExecution<>(TaskInstanceId.of("purge-expired", "recurring"), 0));
        rows.add(new ScheduledExecution<>(TaskInstanceId.of("send-mail", "recurring"), 0));
        rows.add(new ScheduledExecution<>(TaskInstanceId.of("other-one-time", "x1"), 0));
    }

    public SchedulerState getSchedulerState() { return () -> !"never-start".equals(mode); }

    @Override public List<ScheduledExecution<Object>> getScheduledExecutions() { return new ArrayList<>(rows); }

    @Override
    public boolean reschedule(TaskInstanceId taskInstance, Instant newExecutionTime) {
        boolean once = "park-fail".equals(mode) && firstReschedule.compareAndSet(true, false);
        if (once || ("park-fail-always".equals(mode) && "heartbeat".equals(taskInstance.getTaskName()))) {
            LOG.add("reschedule-failed=" + taskInstance.getTaskName() + "/" + taskInstance.getId());    // 실제 db-scheduler: 실행 중(picked)이거나 동시에 지워진 행은 reschedule 이 던진다
            throw new IllegalStateException("Failed to reschedule: execution picked or removed");
        }
        LOG.add("reschedule=" + taskInstance.getTaskName() + "/" + taskInstance.getId() + "@" + newExecutionTime);
        return true;
    }

    @Override
    public <T> boolean scheduleIfNotExists(TaskInstance<T> taskInstance, Instant executionTime) {
        LOG.add("schedule=" + taskInstance.getTaskName() + "/" + taskInstance.getId() + " data=" + taskInstance.getData());
        rows.add(new ScheduledExecution<>(taskInstance, "fail".equals(mode) ? 1 : 0));
        return true;
    }

    @Override
    public Optional<ScheduledExecution<Object>> getScheduledExecution(TaskInstanceId key) {
        for (ScheduledExecution<Object> e : rows) {
            TaskInstanceId ti = e.getTaskInstance();
            if (!ti.getTaskName().equals(key.getTaskName()) || !ti.getId().equals(key.getId())) continue;
            boolean finished = !"hang".equals(mode) && !"fail".equals(mode) && System.currentTimeMillis() - e.createdAt >= RUN_MS;
            if (finished) {
                rows.remove(e);
                return Optional.empty();
            }
            return Optional.of(e);
        }
        return Optional.empty();
    }
}
