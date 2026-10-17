package bbtg.selftest;

import io.bbtg.override.BbtgOverrideConfig;
import io.bbtg.override.InvokeRunner;
import io.bbtg.override.QuartzTriggerRunner;
import java.lang.reflect.Proxy;
import java.util.Date;
import java.util.Properties;
import java.util.concurrent.atomic.AtomicInteger;
import org.quartz.Job;
import org.quartz.JobBuilder;
import org.quartz.JobDetail;
import org.quartz.JobExecutionContext;
import org.quartz.JobExecutionException;
import org.quartz.JobKey;
import org.quartz.Scheduler;
import org.quartz.SchedulerException;
import org.quartz.SimpleScheduleBuilder;
import org.quartz.Trigger;
import org.quartz.TriggerBuilder;
import org.quartz.TriggerKey;
import org.quartz.impl.StdSchedulerFactory;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.boot.Banner;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.quartz.SchedulerFactoryBean;

/** RAM Quartz 스케줄러 시나리오 (REQ-124b~e): NORMAL 먼 미래 트리거 + 사전 PAUSED 트리거 + 대상 Job. "R <key>=<value>" 출력. */
public class QuartzProbe {
    static final JobKey TARGET = new JobKey("target", "grp"), OTHER = new JobKey("other", "grp"), FAIL = new JobKey("fail", "grp"), SLEEP = new JobKey("sleep", "grp");
    static final TriggerKey FAR = new TriggerKey("far", "grp"), PRE_PAUSED = new TriggerKey("prePaused", "grp");
    static final AtomicInteger TARGET_RUNS = new AtomicInteger(), OTHER_RUNS = new AtomicInteger();
    static volatile String farStateDuringRun = "?";
    static final AtomicInteger EXIT = new AtomicInteger(-1);
    static final AtomicInteger SEQ = new AtomicInteger();

    public static class TargetJob implements Job {
        @Override public void execute(JobExecutionContext c) throws JobExecutionException {
            TARGET_RUNS.incrementAndGet();
            try { farStateDuringRun = c.getScheduler().getTriggerState(FAR).name(); } catch (SchedulerException e) { farStateDuringRun = "ERR " + e; }
        }
    }

    public static class OtherJob implements Job {
        @Override public void execute(JobExecutionContext c) { OTHER_RUNS.incrementAndGet(); }
    }

    public static class FailJob implements Job {
        @Override public void execute(JobExecutionContext c) throws JobExecutionException { throw new JobExecutionException(new IllegalStateException("job boom")); }
    }

    public static class SleepJob implements Job {
        @Override public void execute(JobExecutionContext c) {
            try { Thread.sleep(3_000); } catch (InterruptedException e) { Thread.currentThread().interrupt(); }
        }
    }

    static Properties quartzProps(String name) {
        Properties p = new Properties();
        p.setProperty("org.quartz.scheduler.instanceName", name);
        p.setProperty("org.quartz.threadPool.threadCount", "3");
        p.setProperty("org.quartz.threadPool.makeThreadsDaemons", "true");
        p.setProperty("org.quartz.jobStore.class", "org.quartz.simpl.RAMJobStore");
        return p;
    }

    static JobDetail durable(Class<? extends Job> type, JobKey key) { return JobBuilder.newJob(type).withIdentity(key).storeDurably().build(); }

    /** SchedulerFactoryBean(autoStartup=false) + 잡 4종 + 트리거 2종(먼 미래 NORMAL, 사전 PAUSED). */
    @Configuration
    static class QuartzCfg {
        @Bean
        SchedulerFactoryBean schedulerFactoryBean() {
            SchedulerFactoryBean f = new SchedulerFactoryBean();
            f.setSchedulerName("bbtg-selftest-" + SEQ.incrementAndGet());
            f.setAutoStartup(false);
            f.setQuartzProperties(quartzProps("bbtg-selftest-" + SEQ.get()));
            JobDetail other = durable(OtherJob.class, OTHER);
            f.setJobDetails(durable(TargetJob.class, TARGET), other, durable(FailJob.class, FAIL), durable(SleepJob.class, SLEEP));
            Trigger far = TriggerBuilder.newTrigger().withIdentity(FAR).forJob(OTHER).startAt(new Date(System.currentTimeMillis() + 100L * 24 * 3600 * 1000)).build();
            Trigger prePaused = TriggerBuilder.newTrigger().withIdentity(PRE_PAUSED).forJob(OTHER).startNow()
                    .withSchedule(SimpleScheduleBuilder.simpleSchedule().withIntervalInMilliseconds(100).repeatForever()).build();
            f.setTriggers(far, prePaused);
            return f;
        }

        @Bean
        InitializingBean prePause(Scheduler s) { return () -> s.pauseTrigger(PRE_PAUSED); }     // 테스트 전부터 PAUSED 인 트리거
    }

    /** start() 가 아무것도 하지 않는 스케줄러 (auto-startup=false 상태에서 시작이 막힌 변형 → SchedulerNotStarted). */
    @Configuration
    static class BlockedCfg {
        static Scheduler real;

        @Bean(destroyMethod = "")
        Scheduler scheduler() throws SchedulerException {
            real = new StdSchedulerFactory(quartzProps("bbtg-blocked-" + SEQ.incrementAndGet())).getScheduler();
            real.addJob(durable(TargetJob.class, TARGET), true);
            return (Scheduler) Proxy.newProxyInstance(Scheduler.class.getClassLoader(), new Class<?>[]{Scheduler.class}, (proxy, m, a) -> {
                if (m.getName().equals("start")) return null;
                if (m.getName().equals("isStarted")) return false;
                return m.invoke(real, a);
            });
        }
    }

    static void r(String key, Object value) { System.out.println("R " + key + "=" + value); System.out.flush(); }

    static void reset() { TARGET_RUNS.set(0); OTHER_RUNS.set(0); farStateDuringRun = "?"; EXIT.set(-1); }

    public static void main(String[] args) throws Exception {
        BbtgOverrideConfig.EXIT_HOOK = EXIT::set;

        // Q1: SpringApplication + spring.main.sources + bbtg.quartz.trigger (리플렉션 경로) — 대상 1회, 다른 트리거 미발화, 상태 복원 (REQ-124b·c)
        System.out.println("=== q1");
        reset();
        SpringApplication app = new SpringApplication(QuartzCfg.class);
        app.setBannerMode(Banner.Mode.OFF);
        app.setLogStartupInfo(false);
        ConfigurableApplicationContext ctx = app.run("--spring.main.sources=io.bbtg.override.BbtgOverrideConfig", "--spring.main.web-application-type=none",
                "--logging.level.root=WARN", "--bbtg.quartz.trigger=grp.target", "--bbtg.invoke.exit=false", "--bbtg.quartz.timeout-ms=10000");
        Scheduler s = ctx.getBean(Scheduler.class);
        r("targetRuns", TARGET_RUNS.get());
        r("otherRuns", OTHER_RUNS.get());
        r("farStateDuringRun", farStateDuringRun);
        r("farStateAfter", s.getTriggerState(FAR));
        r("prePausedStateAfter", s.getTriggerState(PRE_PAUSED));
        r("exit", EXIT.get());
        r("bbtgListeners", s.getListenerManager().getJobListeners().stream().filter(l -> l.getName().startsWith("bbtg-")).count());
        r("standby", s.isInStandbyMode());
        ctx.close();

        // Q2: JobExecutionException → ERROR + 복원 (REQ-124d)
        System.out.println("=== q2");
        reset();
        try (AnnotationConfigApplicationContext c2 = new AnnotationConfigApplicationContext(QuartzCfg.class)) {
            InvokeRunner.Outcome o = QuartzTriggerRunner.run(c2, "grp.fail", 10_000);
            System.out.println(o.line());
            Scheduler s2 = c2.getBean(Scheduler.class);
            r("farStateAfter", s2.getTriggerState(FAR));
            r("prePausedStateAfter", s2.getTriggerState(PRE_PAUSED));
        }

        // Q3: jobWasExecuted 미도달 → QuartzListenerTimeout (REQ-124e)
        System.out.println("=== q3");
        reset();
        try (AnnotationConfigApplicationContext c3 = new AnnotationConfigApplicationContext(QuartzCfg.class)) {
            InvokeRunner.Outcome o = QuartzTriggerRunner.run(c3, "grp.sleep", 1_000);
            System.out.println(o.line());
            r("farStateAfter", c3.getBean(Scheduler.class).getTriggerState(FAR));
        }

        // Q4: start() 가 막힌 스케줄러 → SchedulerNotStarted (REQ-124e)
        System.out.println("=== q4");
        reset();
        try (AnnotationConfigApplicationContext c4 = new AnnotationConfigApplicationContext(BlockedCfg.class)) {
            InvokeRunner.Outcome o = QuartzTriggerRunner.run(c4, "grp.target", 2_000);
            System.out.println(o.line());
            r("targetRuns", TARGET_RUNS.get());
        } finally {
            if (BlockedCfg.real != null) BlockedCfg.real.shutdown(false);
        }
        // Q5: '.' 없는 jobKey → InvalidJobKey (StringIndexOutOfBounds 아님)
        System.out.println("=== q5");
        reset();
        try (AnnotationConfigApplicationContext c5 = new AnnotationConfigApplicationContext(QuartzCfg.class)) {
            try {
                System.out.println(QuartzTriggerRunner.run(c5, "nodot", 2_000).line());
            } catch (RuntimeException e) {
                r("thrown", e.getClass().getName());
            }
        }
        System.out.println("=== END");
        System.exit(0);
    }
}
