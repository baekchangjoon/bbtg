package io.bbtg.agent.impl;

import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.Consumer;

/**
 * Quartz RAM 처리기(spec §4.1 quartz_fire·quartz_pause). Quartz 타입에 컴파일 의존하지 않고 {@code QuartzScheduler}의 공개 메서드를
 * 리플렉션으로 부른다. 스케줄러 이름({@code getSchedulerName()})이 설정 {@code quartz.<n>.sched}와 같을 때만 동작한다.
 * <ul>
 *   <li>start-enter: pause 대상 Job {@code pauseJob}, 이미 있는 fire 대상 Job 의 트리거 {@code pauseTrigger}</li>
 *   <li>start-exit·added: 시작된 스케줄러에서 fire 대상이 있고 아직 안 쐈으면 트리거 {@code pauseTrigger} 뒤 {@code triggerJob(key, null)}
 *       — (스케줄러, JobKey)마다 정확히 한 번; pause 대상이 있으면 {@code pauseJob}</li>
 * </ul>
 */
final class QuartzControl implements Consumer<Object[]> {
    static final String START_ENTER = "start-enter";

    private final List<AgentConfig.Quartz> targets;
    private final Map<String, AtomicBoolean> fired = new ConcurrentHashMap<>();
    private final Map<String, Boolean> paused = new ConcurrentHashMap<>();
    /** 오류 보고는 (sched, key, action)마다 한 번 — 이벤트마다 같은 줄이 반복되지 않게 한다. */
    private final Map<String, Boolean> errorReported = new ConcurrentHashMap<>();
    private final ThreadLocal<Boolean> busy = ThreadLocal.withInitial(() -> Boolean.FALSE);

    QuartzControl(List<AgentConfig.Quartz> targets) {
        this.targets = targets;
    }

    @Override
    public void accept(Object[] event) {
        if (targets.isEmpty() || busy.get()) {
            return;
        }
        busy.set(Boolean.TRUE);
        try {
            String phase = (String) event[0];
            Object scheduler = event[1];
            String name = String.valueOf(call(scheduler, "getSchedulerName"));
            for (AgentConfig.Quartz target : targets) {
                if (target.sched.equals(name)) {
                    handle(target, phase, new Api(scheduler));
                }
            }
        } catch (Throwable failure) {
            Log.signal("error=quartz " + Log.describe(failure));
        } finally {
            busy.set(Boolean.FALSE);
        }
    }

    private void handle(AgentConfig.Quartz target, String phase, Api api) {
        pauseCohabitants(target, api);
        boolean enter = START_ENTER.equals(phase);
        List<String> firedNow = new ArrayList<>();
        List<String> failedKeys = new ArrayList<>();
        String error = null;
        for (String key : target.fire) {
            try {
                if (!api.exists(key)) {
                    continue;
                }
                AtomicBoolean done = fired.computeIfAbsent(target.sched + "/" + key, k -> new AtomicBoolean());
                if (enter) {
                    if (!done.get()) {
                        api.pauseTriggersOf(key);           // 스케줄러 스레드가 돌기 전 원래 트리거를 멈춘다
                    }
                } else if (api.started() && done.compareAndSet(false, true)) {
                    firedNow.add(key);
                    api.pauseTriggersOf(key);
                    api.triggerJob(key);
                }
            } catch (Throwable failure) {
                error = error == null ? Log.describe(failure) : error;
                if (!firedNow.contains(key) && errorReported.putIfAbsent(target.sched + "/" + key + "/fire", Boolean.TRUE) == null) {
                    failedKeys.add(key);
                }
            }
        }
        if (!firedNow.isEmpty()) {
            report(target.sched, "fire", firedNow, error);
        } else if (!failedKeys.isEmpty()) {
            report(target.sched, "fire", failedKeys, error);
        }
    }

    private void pauseCohabitants(AgentConfig.Quartz target, Api api) {
        List<String> newlyPaused = new ArrayList<>();
        String error = null;
        for (String key : target.pause) {
            try {
                if (api.exists(key)) {
                    api.pauseJob(key);                       // 멱등: 새 트리거가 붙었어도 다시 멈춘다
                    if (paused.putIfAbsent(target.sched + "/" + key, Boolean.TRUE) == null) {
                        newlyPaused.add(key);
                    }
                }
            } catch (Throwable failure) {
                error = error == null ? Log.describe(failure) : error;
                if (errorReported.putIfAbsent(target.sched + "/" + key + "/pause", Boolean.TRUE) == null) {
                    newlyPaused.add(key);
                }
            }
        }
        if (!newlyPaused.isEmpty()) {
            report(target.sched, "pause", newlyPaused, error);
        }
    }

    private static void report(String sched, String action, List<String> keys, String error) {
        Log.signal("quartz sched=" + sched + " action=" + action + " keys=" + String.join(",", keys)
                + " result=" + (error == null ? "ok" : "error:" + error));
    }

    static Object call(Object target, String method) throws ReflectiveOperationException {
        return target.getClass().getMethod(method).invoke(target);
    }

    /** QuartzScheduler 리플렉션 래퍼. Quartz 클래스는 스케줄러의 로더에서 찾는다. */
    private static final class Api {
        private final Object scheduler;
        private final ClassLoader loader;

        Api(Object scheduler) {
            this.scheduler = scheduler;
            this.loader = scheduler.getClass().getClassLoader();
        }

        private Class<?> type(String name) throws ClassNotFoundException {
            return Class.forName(name, false, loader);
        }

        private Object jobKey(String key) throws ReflectiveOperationException {
            int dot = key.indexOf('.');
            return type("org.quartz.JobKey").getConstructor(String.class, String.class)
                    .newInstance(key.substring(dot + 1), key.substring(0, dot));
        }

        private Method method(String name, Class<?>... params) throws NoSuchMethodException {
            return scheduler.getClass().getMethod(name, params);
        }

        boolean exists(String key) throws ReflectiveOperationException {
            return Boolean.TRUE.equals(method("checkExists", type("org.quartz.JobKey")).invoke(scheduler, jobKey(key)));
        }

        boolean started() throws ReflectiveOperationException {
            try {
                return Boolean.TRUE.equals(method("isStarted").invoke(scheduler));
            } catch (NoSuchMethodException absent) {
                boolean running = method("runningSince").invoke(scheduler) != null;
                boolean standby = Boolean.TRUE.equals(method("isInStandbyMode").invoke(scheduler));
                boolean shutdown = Boolean.TRUE.equals(method("isShutdown").invoke(scheduler));
                return running && !standby && !shutdown;
            }
        }

        void pauseTriggersOf(String key) throws ReflectiveOperationException {
            Object triggers = method("getTriggersOfJob", type("org.quartz.JobKey")).invoke(scheduler, jobKey(key));
            Method getKey = type("org.quartz.Trigger").getMethod("getKey");
            Method pauseTrigger = method("pauseTrigger", type("org.quartz.TriggerKey"));
            for (Object trigger : (Iterable<?>) triggers) {
                pauseTrigger.invoke(scheduler, getKey.invoke(trigger));
            }
        }

        void pauseJob(String key) throws ReflectiveOperationException {
            method("pauseJob", type("org.quartz.JobKey")).invoke(scheduler, jobKey(key));
        }

        void triggerJob(String key) throws ReflectiveOperationException {
            method("triggerJob", type("org.quartz.JobKey"), type("org.quartz.JobDataMap")).invoke(scheduler, jobKey(key), null);
        }
    }
}
