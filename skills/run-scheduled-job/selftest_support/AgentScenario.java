// bbtg agent selftest 시나리오 프로그램 (패키지 없음). selftest.py 가 javac 로 컴파일해 -javaagent 와 함께 실행한다.
// `// SITE:<x>` 표식이 붙은 줄이 정적 사이트 줄이다(등록 메서드명 토큰이 있는 줄). selftest 는 이 표식으로 cfg 의 line 을 계산한다.
// 출력: stdout 에 `RESULT <key>=<value>` 한 줄씩.
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.Timer;
import java.util.TimerTask;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import org.quartz.CronScheduleBuilder;
import org.quartz.Job;
import org.quartz.JobBuilder;
import org.quartz.JobExecutionContext;
import org.quartz.JobExecutionException;
import org.quartz.Scheduler;
import org.quartz.SchedulerException;
import org.quartz.TriggerBuilder;
import org.quartz.impl.StdSchedulerFactory;

public class AgentScenario {
    static final Map<String, AtomicInteger> COUNTS = new ConcurrentHashMap<>();
    static final Map<String, List<Long>> TIMES = new ConcurrentHashMap<>();

    static void hit(String key) {
        COUNTS.computeIfAbsent(key, k -> new AtomicInteger()).incrementAndGet();
    }

    static int count(String key) {
        AtomicInteger counter = COUNTS.get(key);
        return counter == null ? 0 : counter.get();
    }

    static TimerTask stampTask(String key) {
        return new TimerTask() {
            @Override
            public void run() {
                TIMES.computeIfAbsent(key, k -> Collections.synchronizedList(new ArrayList<>())).add(System.nanoTime());
                hit(key);
            }
        };
    }

    /** 두 번째 실행 - 첫 실행 간격(ms). 실행이 2회 미만이면 -1. */
    static long periodMillis(String key) {
        List<Long> stamps = TIMES.get(key);
        if (stamps == null || stamps.size() < 2) {
            return -1;
        }
        return (stamps.get(1) - stamps.get(0)) / 1_000_000L;
    }

    public static class CountJob implements Job {
        @Override
        public void execute(JobExecutionContext context) throws JobExecutionException {
            try {
                hit(context.getScheduler().getSchedulerName() + "." + context.getJobDetail().getKey().getName());
            } catch (SchedulerException e) {
                throw new JobExecutionException(e);
            }
        }
    }

    static Scheduler quartz(String instanceName) throws SchedulerException {
        Properties props = new Properties();
        props.setProperty("org.quartz.scheduler.instanceName", instanceName);
        props.setProperty("org.quartz.scheduler.skipUpdateCheck", "true");
        props.setProperty("org.quartz.threadPool.threadCount", "2");
        props.setProperty("org.quartz.jobStore.class", "org.quartz.simpl.RAMJobStore");
        return new StdSchedulerFactory(props).getScheduler();
    }

    static void scheduleCron(Scheduler scheduler, String group, String name, String cron) throws SchedulerException {
        scheduler.scheduleJob(
                JobBuilder.newJob(CountJob.class).withIdentity(name, group).build(),
                TriggerBuilder.newTrigger().withIdentity(name + "Trigger", group)
                        .withSchedule(CronScheduleBuilder.cronSchedule(cron)).build());
    }

    /** (g) 16 스레드가 동시에 부르는 헬퍼 — 이 메서드의 등록 줄이 헬퍼 사이트다. */
    static ScheduledFuture<?> helperSchedule(ScheduledExecutorService executor, Runnable task) {
        return executor.scheduleAtFixedRate(task, 60, 600, TimeUnit.SECONDS); // SITE:g
    }

    static void mainSites() throws Exception {
        ScheduledExecutorService exec = Executors.newSingleThreadScheduledExecutor();
        ScheduledExecutorService helperPool = Executors.newScheduledThreadPool(4);
        ExecutorService callers = Executors.newFixedThreadPool(16);
        Timer timerRate = new Timer("bbtg-timer-rate", true);
        Timer timerDelay = new Timer("bbtg-timer-delay", true);
        Scheduler schedulerA = null;
        Scheduler schedulerB = null;
        try {
            exec.scheduleAtFixedRate(() -> hit("r1"), 60, 600, TimeUnit.SECONDS); // SITE:a
            exec.schedule(() -> hit("r2"), 60, TimeUnit.SECONDS);
            exec
                .scheduleWithFixedDelay(() -> hit("r3"), // SITE:c
                    60, 600, TimeUnit.MINUTES);
            timerRate.scheduleAtFixedRate(stampTask("t1"), 60000, 600000); // SITE:d
            timerDelay.schedule(stampTask("t2"), 60000, 600000); // SITE:e
            exec.schedule(() -> hit("r4"), 1, TimeUnit.SECONDS); // SITE:f

            CountDownLatch startGate = new CountDownLatch(1);
            List<Future<ScheduledFuture<?>>> registrations = new ArrayList<>();
            for (int i = 0; i < 16; i++) {
                registrations.add(callers.submit(() -> {
                    startGate.await();
                    return helperSchedule(helperPool, () -> hit("helper"));
                }));
            }
            startGate.countDown();
            for (Future<ScheduledFuture<?>> registration : registrations) {
                registration.get(10, TimeUnit.SECONDS);
            }

            schedulerA = quartz("qa");
            scheduleCron(schedulerA, "g", "pauseMe", "*/1 * * * * ?");
            schedulerA.start();
            scheduleCron(schedulerA, "g", "fireMe", "0 0 3 * * ?");
            schedulerB = quartz("qb");
            scheduleCron(schedulerB, "g", "fireMe", "0 0 3 * * ?");
            schedulerB.start();

            Thread.sleep(3000);
            Map<String, Object> results = new TreeMap<>();
            for (String key : new String[]{"r1", "r2", "r3", "r4", "t1", "t2", "helper", "qa.fireMe", "qb.fireMe", "qa.pauseMe"}) {
                results.put(key, count(key));
            }
            results.put("t1_period_ms", periodMillis("t1"));
            results.put("t2_period_ms", periodMillis("t2"));
            for (Map.Entry<String, Object> entry : results.entrySet()) {
                System.out.println("RESULT " + entry.getKey() + "=" + entry.getValue());
            }
            System.out.flush();
        } finally {
            timerRate.cancel();
            timerDelay.cancel();
            for (ExecutorService service : new ExecutorService[]{exec, helperPool, callers}) {
                service.shutdownNow();
                service.awaitTermination(5, TimeUnit.SECONDS);
            }
            if (schedulerA != null) {
                schedulerA.shutdown(false);
            }
            if (schedulerB != null) {
                schedulerB.shutdown(false);
            }
        }
    }

    public static void main(String[] args) throws Exception {
        String scenario = args.length > 0 ? args[0] : "main-sites";
        if ("bad-config".equals(scenario)) {
            System.out.println("RESULT started=1");     // agent 설정이 잘못되면 JVM 이 여기까지 오면 안 된다
        } else {
            mainSites();
        }
        System.exit(0);
    }
}
