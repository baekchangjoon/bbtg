// bbtg agent 4c cron 액션 selftest 시나리오 프로그램 (패키지 없음, REQ-534b·542a·516f). selftest.py 가 cron4j·cron-utils·slf4j-api 를
// classpath 에 두고 javac 로 컴파일해 -javaagent 와 함께 실행한다. `// SITE:<x>` 표식 줄이 정적 사이트 줄이다(selftest 가 cfg line 을 계산).
// 출력: stdout 에 `RESULT <key>=<value>` 한 줄씩. 끝에서 만든 Scheduler 를 모두 stop() 한 뒤 System.exit(0) — 25초 감시 스레드가 상한.
import com.cronutils.model.Cron;
import com.cronutils.model.CronType;
import com.cronutils.model.definition.CronDefinitionBuilder;
import com.cronutils.model.time.ExecutionTime;
import com.cronutils.parser.CronParser;
import it.sauronsoftware.cron4j.Scheduler;
import java.lang.reflect.Method;
import java.time.Duration;
import java.time.ZoneOffset;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TreeMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.atomic.AtomicInteger;

public class CronScenario {
    /** cron4j fire 대상 패턴(1월 1일 0시 — 시험 중 실제 시각으로 발화할 일이 없다)과 같은 사이트의 다른 패턴. */
    static final String C4J_PATTERN = "0 0 1 1 *";
    static final String C4J_OTHER = "0 0 2 1 *";
    static final List<Scheduler> SCHEDULERS = new CopyOnWriteArrayList<>();
    static final Map<String, String> RESULTS = new TreeMap<>();

    static void result(String key, Object value) {
        RESULTS.put(key, String.valueOf(value));
    }

    static Runnable counter(AtomicInteger count) {
        return count::incrementAndGet;
    }

    // ─── 사이트(정적 줄) ───
    static String c4jRegister(Scheduler scheduler, String pattern, Runnable task) {
        return scheduler.schedule(pattern, task); // SITE:c4j
    }

    static long cuWait(ExecutionTime executionTime) {
        Optional<Duration> next = executionTime.timeToNextExecution(ZonedDateTime.now(ZoneOffset.UTC)); // SITE:cu
        return next.map(Duration::toMillis).orElse(-1L);
    }

    static long cuLogNext(ExecutionTime executionTime) {
        Optional<Duration> next = executionTime.timeToNextExecution(ZonedDateTime.now(ZoneOffset.UTC)); // SITE:culog
        return next.map(Duration::toMillis).orElse(-1L);
    }

    static long cuNext(ExecutionTime executionTime) {
        ZonedDateTime now = ZonedDateTime.now(ZoneOffset.UTC);
        Optional<ZonedDateTime> next = executionTime.nextExecution(now); // SITE:cunext
        return next.map(at -> Duration.between(now, at).toMillis()).orElse(-1L);
    }

    static ExecutionTime cron(CronType type, String expr) {
        Cron cron = new CronParser(CronDefinitionBuilder.instanceDefinitionFor(type)).parse(expr);
        return ExecutionTime.forCron(cron);
    }

    static Scheduler scheduler() {
        Scheduler scheduler = new Scheduler();
        SCHEDULERS.add(scheduler);
        return scheduler;
    }

    /** count 가 want 이상이 될 때까지(최대 timeoutMs) 기다린 뒤 settleMs 더 기다려 중복을 본다. */
    static int settle(AtomicInteger count, int want, long timeoutMs, long settleMs) throws InterruptedException {
        long end = System.currentTimeMillis() + timeoutMs;
        while (count.get() < want && System.currentTimeMillis() < end) {
            Thread.sleep(5);
        }
        Thread.sleep(settleMs);
        return count.get();
    }

    // ─── cron4j ───
    static void c4jFireAfterStart() throws Exception {
        Scheduler scheduler = scheduler();
        scheduler.start();
        AtomicInteger fired = new AtomicInteger();
        AtomicInteger other = new AtomicInteger();
        String id = c4jRegister(scheduler, C4J_PATTERN, counter(fired));
        c4jRegister(scheduler, C4J_OTHER, counter(other));
        result("fired", settle(fired, 1, 3000, 500));
        result("other", other.get());
        result("pattern", scheduler.getSchedulingPattern(id));
    }

    static void c4jFireBeforeStart() throws Exception {
        Scheduler scheduler = scheduler();
        AtomicInteger fired = new AtomicInteger();
        String id = c4jRegister(scheduler, C4J_PATTERN, counter(fired));
        Thread.sleep(300);
        result("before_start", fired.get());
        scheduler.start();
        result("fired", settle(fired, 1, 3000, 500));
        result("pattern", scheduler.getSchedulingPattern(id));
    }

    static void c4jSuppress() throws Exception {
        AtomicInteger deschedules = new AtomicInteger();
        Scheduler scheduler = new Scheduler() {
            @Override
            public void deschedule(String id) {
                deschedules.incrementAndGet();
                super.deschedule(id);
            }

            @Override
            public void deschedule(Object id) {
                deschedules.incrementAndGet();
                super.deschedule(id);
            }
        };
        SCHEDULERS.add(scheduler);
        AtomicInteger original = new AtomicInteger();
        Runnable task = counter(original);
        String id = c4jRegister(scheduler, "* * * * *", task);
        scheduler.start();
        Object registered = scheduler.getTask(id);
        Method getRunnable = registered.getClass().getMethod("getRunnable");
        getRunnable.setAccessible(true);
        scheduler.launch(scheduler.getTask(id));            // 등록된(교체된) 작업을 직접 실행해도 원래 작업은 돌지 않는다
        Thread.sleep(500);
        result("id", id != null);
        result("pattern", scheduler.getSchedulingPattern(id));
        result("original", original.get());
        result("task_replaced", getRunnable.invoke(registered) != task);
        result("deschedule", deschedules.get());
    }

    static void c4jPeriod() throws Exception {
        Scheduler scheduler = scheduler();
        AtomicInteger fired = new AtomicInteger();
        c4jRegister(scheduler, C4J_PATTERN, counter(fired));
        scheduler.start();
        result("fired", settle(fired, 3, 3000, 0));
    }

    /** period 반복 중 앱이 stop() — 반복 스레드는 신호 없이 끝나야 한다(launch 실패를 오류로 내면 launcher 가 실패로 본다). */
    static void c4jPeriodStop() throws Exception {
        Scheduler scheduler = scheduler();
        AtomicInteger fired = new AtomicInteger();
        c4jRegister(scheduler, C4J_PATTERN, counter(fired));
        scheduler.start();
        result("fired", settle(fired, 2, 3000, 0));
        scheduler.stop();
        Thread.sleep(1000);                                  // 반복 주기(300ms)를 여러 번 지나 stop 뒤 launch 시도가 일어나게 한다
        result("after_stop", fired.get());
    }

    static void c4jRace() throws Exception {
        int lost = 0;
        int duplicate = 0;
        for (int round = 0; round < 100; round++) {
            Scheduler scheduler = new Scheduler();
            AtomicInteger fired = new AtomicInteger();
            CyclicBarrier barrier = new CyclicBarrier(2);
            Thread register = new Thread(() -> {
                await(barrier);
                c4jRegister(scheduler, C4J_PATTERN, counter(fired));
            });
            Thread start = new Thread(() -> {
                await(barrier);
                scheduler.start();
            });
            register.start();
            start.start();
            register.join();
            start.join();
            int count = settle(fired, 1, 2000, 20);
            if (count == 0) {
                lost++;
            } else if (count > 1) {
                duplicate++;
            }
            scheduler.stop();
        }
        result("lost", lost);
        result("duplicate", duplicate);
    }

    static void await(CyclicBarrier barrier) {
        try {
            barrier.await();
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }

    // ─── cron-utils ───
    static void cuFire() {
        ExecutionTime executionTime = cron(CronType.UNIX, "0 0 1 1 *");
        result("first", cuWait(executionTime));
        result("second", cuWait(executionTime));
        result("third", cuWait(executionTime));
        ExecutionTime viaNext = cron(CronType.UNIX, "0 0 1 1 *");
        result("next_first", cuNext(viaNext));
        result("next_second", cuNext(viaNext));
    }

    static void cuPeriod() {
        ExecutionTime executionTime = cron(CronType.UNIX, "0 0 1 1 *");
        result("first", cuWait(executionTime));
        result("second", cuWait(executionTime));
        result("third", cuWait(executionTime));
    }

    static void cuSuppress() {
        ExecutionTime executionTime = cron(CronType.UNIX, "*/5 * * * *");
        result("first", cuWait(executionTime));
        result("second", cuWait(executionTime));
        result("next", cuNext(cron(CronType.UNIX, "*/5 * * * *")));
    }

    static void cuTtn8Threads() throws Exception {
        ExecutionTime executionTime = cron(CronType.UNIX, "0 0 1 1 *");
        CyclicBarrier barrier = new CyclicBarrier(8);
        List<Long> values = new CopyOnWriteArrayList<>();
        List<Thread> threads = new ArrayList<>();
        for (int i = 0; i < 8; i++) {
            Thread thread = new Thread(() -> {
                await(barrier);
                values.add(cuWait(executionTime));
            });
            threads.add(thread);
            thread.start();
        }
        for (Thread thread : threads) {
            thread.join();
        }
        result("calls", values.size());
        result("lead", values.stream().filter(v -> v == 2000L).count());
        result("original", values.stream().filter(v -> v > 86_400_000L).count());
    }

    static void cuAsStringDiffers() {
        String[][] cases = {{"UNIX", "*/5 * * * *", "unix"}, {"QUARTZ", "0 0 2 ? * *", "quartz"}, {"SPRING", "0 0 2 * * MON-FRI", "spring"}};
        for (String[] c : cases) {
            Cron parsed = new CronParser(CronDefinitionBuilder.instanceDefinitionFor(CronType.valueOf(c[0]))).parse(c[1]);
            result(c[2] + ".asString", parsed.asString().replace(' ', '_'));
            result(c[2] + ".first", cuWait(ExecutionTime.forCron(parsed)));
        }
    }

    static void cuHelperTwoExprs() {
        ExecutionTime fire = cron(CronType.UNIX, "0 0 1 1 *");
        ExecutionTime suppress = cron(CronType.UNIX, "0 0 2 1 *");
        result("fire_first", cuWait(fire));
        result("suppress_first", cuWait(suppress));
        result("fire_second", cuWait(fire));
        result("suppress_second", cuWait(suppress));
    }

    static void cuLoggingCallFirst() {
        ExecutionTime executionTime = cron(CronType.UNIX, "0 0 1 1 *");
        result("log", cuLogNext(executionTime));
        result("wait", cuWait(executionTime));
    }

    public static void main(String[] args) throws Exception {
        Thread watchdog = new Thread(() -> {
            try {
                Thread.sleep(25_000);
                System.out.println("RESULT timeout=1");
                System.out.flush();
                Runtime.getRuntime().halt(3);
            } catch (InterruptedException ignored) {
                Thread.currentThread().interrupt();
            }
        }, "scenario-watchdog");
        watchdog.setDaemon(true);
        watchdog.start();
        String scenario = args.length > 0 ? args[0] : "noop";
        result("started", 1);
        switch (scenario) {
            case "noop": break;
            case "c4j-fire-after-start": c4jFireAfterStart(); break;
            case "c4j-fire-before-start": c4jFireBeforeStart(); break;
            case "c4j-suppress": c4jSuppress(); break;
            case "c4j-period": c4jPeriod(); break;
            case "c4j-race": c4jRace(); break;
            case "c4j-period-stop": c4jPeriodStop(); break;
            case "cu-fire": cuFire(); break;
            case "cu-period": cuPeriod(); break;
            case "cu-suppress": cuSuppress(); break;
            case "cu-ttn-8threads": cuTtn8Threads(); break;
            case "cu-asstring-differs": cuAsStringDiffers(); break;
            case "cu-helper-two-exprs": cuHelperTwoExprs(); break;
            case "cu-logging-call-first": cuLoggingCallFirst(); break;
            default: throw new IllegalArgumentException("unknown scenario " + scenario);
        }
        for (Scheduler scheduler : SCHEDULERS) {
            if (scheduler.isStarted()) {
                scheduler.stop();
            }
        }
        for (Map.Entry<String, String> entry : RESULTS.entrySet()) {
            System.out.println("RESULT " + entry.getKey() + "=" + entry.getValue());
        }
        System.out.flush();
        System.exit(0);
    }
}
