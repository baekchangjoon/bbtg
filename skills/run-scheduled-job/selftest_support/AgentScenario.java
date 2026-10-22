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
import org.quartz.SimpleScheduleBuilder;
import org.quartz.TriggerBuilder;
import org.quartz.TriggerKey;
import org.quartz.listeners.SchedulerListenerSupport;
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
                List<Long> stamps = TIMES.computeIfAbsent(key, k -> Collections.synchronizedList(new ArrayList<>()));
                stamps.add(System.nanoTime());
                hit(key);
                if (stamps.size() == 1) {
                    // java.util.Timer 는 실행 전에 다음 시각을 정한다: fixed-rate = 예정 시각 + period, fixed-delay = 실제 시작 + period.
                    // 첫 실행을 900ms(> period 500) 끌면 두 번째 실행이 늦게(≈900ms) 시작되고, 세 번째까지 간격이
                    // fixed-rate ≈ 100ms(예정 1000ms 로 따라잡기), fixed-delay ≈ 500ms 로 갈린다 — Timer period 부호 보존 검사
                    try {
                        Thread.sleep(900);
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                    }
                }
            }
        };
    }

    /** 세 번째 실행 - 두 번째 실행 간격(ms). 실행이 3회 미만이면 -1. */
    static long periodMillis(String key) {
        List<Long> stamps = TIMES.get(key);
        if (stamps == null || stamps.size() < 3) {
            return -1;
        }
        return (stamps.get(2) - stamps.get(1)) / 1_000_000L;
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

            // (i) qb 를 먼저 등록·시작한다: 이름 검사가 없으면 qb 의 start-exit 에서 g.fireMe 가 발화된다
            schedulerB = quartz("qb");
            scheduleCron(schedulerB, "g", "fireMe", "0 0 3 * * ?");
            schedulerB.start();
            // (j) 동거 Job — start 전에 등록(start-enter pause)
            schedulerA = quartz("qa");
            scheduleCron(schedulerA, "g", "pauseMe", "*/1 * * * * ?");
            // scheduleJob → start 순서의 fire 대상: 원래 트리거는 즉시 due(SimpleTrigger startNow). start() 안의
            // schedulerStarted 알림을 1.5초 붙잡아 스케줄러 스레드가 도는 동안 원래 트리거가 start-enter 에서 멈췄는지 본다
            schedulerA.scheduleJob(
                    JobBuilder.newJob(CountJob.class).withIdentity("fireEarly", "g").build(),
                    TriggerBuilder.newTrigger().withIdentity("fireEarlyTrigger", "g").startNow()
                            .withSchedule(SimpleScheduleBuilder.repeatSecondlyForever(30)).build());
            schedulerA.getListenerManager().addSchedulerListener(new SchedulerListenerSupport() {
                @Override
                public void schedulerStarted() {
                    try {
                        Thread.sleep(1500);
                    } catch (InterruptedException e) {
                        Thread.currentThread().interrupt();
                    }
                }
            });
            schedulerA.start();
            // (h) start 먼저, 그다음 scheduleJob
            scheduleCron(schedulerA, "g", "fireMe", "0 0 3 * * ?");
            // 정확히 한 번: 발화 뒤 qa 에 added 이벤트를 더 만든다
            scheduleCron(schedulerA, "g", "other", "0 0 3 * * ?");
            schedulerA.addJob(JobBuilder.newJob(CountJob.class).withIdentity("durable", "g").storeDurably().build(), true);

            Thread.sleep(3000);
            Map<String, Object> results = new TreeMap<>();
            for (String key : new String[]{"r1", "r2", "r3", "r4", "t1", "t2", "helper", "qa.fireMe", "qa.fireEarly", "qb.fireMe", "qa.pauseMe"}) {
                results.put(key, count(key));
            }
            results.put("qa.fireMe.trigger", schedulerA.getTriggerState(TriggerKey.triggerKey("fireMeTrigger", "g")).name());
            results.put("qa.fireEarly.trigger", schedulerA.getTriggerState(TriggerKey.triggerKey("fireEarlyTrigger", "g")).name());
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
