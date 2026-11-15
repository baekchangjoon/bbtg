package io.bbtg.override;
// bbtg-support-version: 4d

import java.util.*;
import java.util.concurrent.*;
import org.quartz.*;
import org.quartz.impl.matchers.GroupMatcher;
import org.quartz.impl.matchers.KeyMatcher;
import org.quartz.listeners.JobListenerSupport;
import org.springframework.context.ConfigurableApplicationContext;

/** Quartz Job 1회 실행: NORMAL 트리거만 개별 pause → start → triggerJob → jobWasExecuted 대기 → 자기가 멈춘 트리거만 resume (spec §2.3 규칙 2·6). */
public final class QuartzTriggerRunner {
    private QuartzTriggerRunner() {}

    public static InvokeRunner.Outcome run(ConfigurableApplicationContext ctx, String jobKeyStr, long timeoutMs) {
        long t0 = System.currentTimeMillis();
        String target = "quartz:" + jobKeyStr;
        int d = jobKeyStr.indexOf('.');
        if (d <= 0 || d == jobKeyStr.length() - 1) return InvokeRunner.Outcome.error(target, "InvalidJobKey", "<group>.<name> 형식이 아님: " + jobKeyStr, 0);
        JobKey jobKey = new JobKey(jobKeyStr.substring(d + 1), jobKeyStr.substring(0, d));
        List<TriggerKey> paused = new ArrayList<>();
        Scheduler s;
        try { s = ctx.getBean(Scheduler.class); } catch (Exception e) { return InvokeRunner.Outcome.error(target, e.getClass().getName(), e.getMessage(), 0); }
        String listenerName = "bbtg-" + System.nanoTime();
        Runnable restore = () -> {
            try { if (s.isStarted() && !s.isShutdown()) s.standby(); } catch (SchedulerException ignored) { }   // 복원한 트리거가 종료 전에 발화하지 않게 먼저 standby
            for (TriggerKey k : paused) { try { s.resumeTrigger(k); } catch (SchedulerException ignored) { } }
        };
        Thread hook = new Thread(restore, "bbtg-quartz-restore");
        try {
            for (TriggerKey k : s.getTriggerKeys(GroupMatcher.anyTriggerGroup())) {
                if (s.getTriggerState(k) == Trigger.TriggerState.NORMAL) { s.pauseTrigger(k); paused.add(k); }     // 사전 PAUSED 는 그대로 (REQ-124c)
            }
            Runtime.getRuntime().addShutdownHook(hook);
            if (!s.isStarted()) s.start();
            if (!s.isStarted()) return InvokeRunner.Outcome.error(target, "SchedulerNotStarted", "scheduler.start() 후에도 isStarted()=false", System.currentTimeMillis() - t0);
            CountDownLatch latch = new CountDownLatch(1);
            JobExecutionException[] failure = new JobExecutionException[1];
            s.getListenerManager().addJobListener(new JobListenerSupport() {
                @Override public String getName() { return listenerName; }
                @Override public void jobWasExecuted(JobExecutionContext c, JobExecutionException e) { failure[0] = e; latch.countDown(); }
            }, KeyMatcher.keyEquals(jobKey));
            s.triggerJob(jobKey);
            if (!latch.await(timeoutMs, TimeUnit.MILLISECONDS)) return InvokeRunner.Outcome.error(target, "QuartzListenerTimeout", "jobWasExecuted 미도달 " + timeoutMs + "ms", System.currentTimeMillis() - t0);
            if (failure[0] != null) { Throwable c = failure[0].getCause() == null ? failure[0] : failure[0].getCause(); return InvokeRunner.Outcome.error(target, "org.quartz.JobExecutionException", c.getClass().getSimpleName() + ": " + c.getMessage(), System.currentTimeMillis() - t0); }
            return InvokeRunner.Outcome.ok(target, System.currentTimeMillis() - t0, false, 0);
        } catch (Exception e) {
            return InvokeRunner.Outcome.error(target, e.getClass().getName(), e.getMessage(), System.currentTimeMillis() - t0);
        } finally {
            try { s.getListenerManager().removeJobListener(listenerName); } catch (SchedulerException ignored) { }   // 등록한 리스너 제거
            restore.run();                                                                  // 성공·예외·타임아웃 모두 복원 (REQ-124c·d)
            try { Runtime.getRuntime().removeShutdownHook(hook); } catch (IllegalStateException ignored) { }
        }
    }
}
