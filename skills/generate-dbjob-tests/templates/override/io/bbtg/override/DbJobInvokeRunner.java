package io.bbtg.override;
// bbtg-support-version: 4d

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.TreeSet;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.function.IntConsumer;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ApplicationListener;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.env.Environment;

/** bbtg 주입 러너 — db-scheduler one-time task (데이터가 SUT 고유 Java 직렬화 클래스) 를 JSON 지시서로 1회 실행한다 (spec §2.3 1~7).
 *  db-scheduler·Jackson API 는 리플렉션으로만 참조한다 (SUT classpath 에 없어도 이 클래스는 컴파일·적재된다 — REQ-341a).
 *  완료 라인 `BBTG_INVOKE target=dbscheduler:<name> …` 과 종료는 이 빈이 단독 소유한다 (BbtgOverrideConfig 는 bbtg.invoke.mode=block-only).
 *  프로퍼티: bbtg.dbjob.task, .instance, .data-b64, .timeout-ms(60000), .far-future(2099-01-01T00:00:00Z 또는 SQL 리터럴 TIMESTAMP '…'), .probe(json). */
public class DbJobInvokeRunner implements ApplicationListener<ApplicationReadyEvent> {

    /** selftest 가 System.exit 대신 코드만 캡처하도록 바꿀 수 있는 종료 훅 (BbtgOverrideConfig.EXIT_HOOK 과 같은 관례). */
    public static volatile IntConsumer EXIT_HOOK = System::exit;

    static final String PKG = "com.github.kagkarlsson.scheduler.";
    static final String OBJECT_MAPPER = "com.fasterxml.jackson.databind.ObjectMapper";
    static final long START_WAIT_MAX_MS = 30_000;
    static final long START_POLL_MS = 100;
    static final long DONE_POLL_MS = 200;
    static final long PARK_MAX_MS = 5_000;
    static final long PARK_POLL_MS = 100;
    static final String DEFAULT_FAR_FUTURE = "2099-01-01T00:00:00Z";
    /** DbJobEnv 는 meta.far_future 의 SQL 리터럴(예: TIMESTAMP '2099-01-01 00:00:00')을 그대로 넘긴다. 세션 TZ 는 -e TZ=UTC 로 고정돼 UTC 로 해석한다. */
    static final Pattern SQL_TIMESTAMP = Pattern.compile("(?:(?:TIMESTAMP|DATETIME|DATE)\\s*)?'?(\\d{4})-(\\d{2})-(\\d{2})(?:[ T](\\d{2}):(\\d{2})(?::(\\d{2})(?:\\.(\\d{1,9}))?)?)?'?",
            Pattern.CASE_INSENSITIVE);                                                      // matches() 로 전체 일치만 — +09:00·Z·Asia/Seoul 같은 오프셋·존이 붙은 리터럴은 거부

    private final AtomicBoolean done = new AtomicBoolean();

    @Override
    public void onApplicationEvent(ApplicationReadyEvent event) {
        if (!done.compareAndSet(false, true)) return;
        ConfigurableApplicationContext ctx = event.getApplicationContext();
        Environment env = ctx.getEnvironment();
        String task = env.getProperty("bbtg.dbjob.task", "").trim();
        long t0 = System.currentTimeMillis();
        Result r;
        try {
            r = run(ctx, env, task, t0);
        } catch (Throwable t) {                                                              // 어떤 실패도 1줄 ERROR 로 — 조용히 삼키지 않는다
            r = Result.error(t.getClass().getName(), t.getMessage(), null);
        }
        System.out.println(r.line(task, System.currentTimeMillis() - t0));
        System.out.flush();
        int code = r.ok ? 0 : 1;
        int exitCode = code;
        try {
            exitCode = SpringApplication.exit(ctx, () -> code);                              // 컨텍스트 close 가 던져도
        } catch (Throwable t) {
            System.err.println("DbJobInvokeRunner: SpringApplication.exit 실패: " + t);
        } finally {
            EXIT_HOOK.accept(exitCode);                                                      // 줄을 찍은 뒤에는 반드시 프로세스를 끝낸다
        }
    }

    static final class Result {
        final boolean ok; final String exception, message, json;
        Result(boolean ok, String exception, String message, String json) { this.ok = ok; this.exception = exception; this.message = message; this.json = json; }
        static Result ok(String json) { return new Result(true, null, null, json); }
        static Result error(String exception, String message, String json) { return new Result(false, exception, message, json); }
        String line(String task, long ms) {
            StringBuilder b = new StringBuilder("BBTG_INVOKE target=dbscheduler:").append(task).append(" result=").append(ok ? "OK" : "ERROR").append(" durationMs=").append(ms);
            if (!ok) b.append(" exception=").append(exception).append(" message=").append(oneLine(message));
            if (json != null) b.append(" json=").append(json);
            return b.toString();
        }
        static String oneLine(String m) { return m == null ? "" : m.replaceAll("[\\r\\n=]+", " ").trim(); }
    }

    static Result run(ConfigurableApplicationContext ctx, Environment env, String task, long t0) throws Throwable {
        if (task.isEmpty()) return Result.error("InvalidArgument", "bbtg.dbjob.task 가 비어 있음", null);
        long timeoutMs;
        try {
            timeoutMs = Long.parseLong(env.getProperty("bbtg.dbjob.timeout-ms", "60000").trim());
        } catch (NumberFormatException e) {
            return Result.error("InvalidTimeout", "bbtg.dbjob.timeout-ms 가 정수가 아님: " + e.getMessage(), null);
        }
        ClassLoader cl = ctx.getClassLoader() != null ? ctx.getClassLoader() : DbJobInvokeRunner.class.getClassLoader();
        String b64 = env.getProperty("bbtg.dbjob.data-b64", "").trim();

        if ("json".equals(env.getProperty("bbtg.dbjob.probe", "").trim())) {                  // 프로브 ⑤: 바인딩 능력만 보고 (스케줄러 무관)
            Mapper m = mapper(ctx, cl);
            return m == null ? Result.error("JacksonMissing", "com.fasterxml.jackson.databind.ObjectMapper 를 찾을 수 없음", null) : Result.ok(m.kind);
        }
        String instanceId = env.getProperty("bbtg.dbjob.instance", "").trim();
        if (instanceId.isEmpty()) return Result.error("InvalidArgument", "bbtg.dbjob.instance 가 비어 있음", null);
        Instant farFuture = parseFarFuture(env.getProperty("bbtg.dbjob.far-future", DEFAULT_FAR_FUTURE));
        if (farFuture == null) return Result.error("InvalidFarFuture", "bbtg.dbjob.far-future 를 시각으로 해석할 수 없음: " + env.getProperty("bbtg.dbjob.far-future"), null);

        Class<?> schedulerClass, clientClass, taskClass, instanceIdClass, taskInstanceClass;
        try {
            schedulerClass = Class.forName(PKG + "Scheduler", false, cl);
            clientClass = Class.forName(PKG + "SchedulerClient", false, cl);
            taskClass = Class.forName(PKG + "task.Task", false, cl);
            instanceIdClass = Class.forName(PKG + "task.TaskInstanceId", false, cl);
            taskInstanceClass = Class.forName(PKG + "task.TaskInstance", false, cl);
        } catch (ClassNotFoundException | NoClassDefFoundError e) {
            return Result.error("SchedulerNotFound", "db-scheduler 클래스가 classpath 에 없음: " + e.getMessage(), null);
        }
        Map<String, ?> schedulers = ctx.getBeansOfType(schedulerClass);
        if (schedulers.isEmpty()) return Result.error("SchedulerNotFound", "Scheduler 빈이 없음", null);
        Object scheduler = schedulers.values().iterator().next();                             // Scheduler 는 SchedulerClient 를 구현한다

        // 1. 스케줄러 기동 대기 (100ms 간격, 최대 30초 — timeout-ms 가 더 작으면 그 값)
        Method isStarted = Class.forName(PKG + "SchedulerState", false, cl).getMethod("isStarted");
        long startDeadline = System.currentTimeMillis() + Math.min(START_WAIT_MAX_MS, Math.max(0, timeoutMs));
        while (!(Boolean) call(isStarted, call(schedulerClass.getMethod("getSchedulerState"), scheduler))) {
            if (System.currentTimeMillis() >= startDeadline) return Result.error("SchedulerNotStarted", "Scheduler 가 시한 안에 시작되지 않음", null);
            Thread.sleep(START_POLL_MS);
        }

        // 2. 비대상 recurring 주차 (task_instance == "recurring" 이고 task_name != 대상). reschedule 은 행이 picked 이거나 동시에 지워지면 던진다
        //    (예: 기동 직후 실행되는 비대상 FixedDelay) → 행마다 잡고 패스를 반복해 모두 주차되거나 행이 사라질 때까지 수렴시킨다 (spec §2.5 수렴 취지).
        Method getExecutions = clientClass.getMethod("getScheduledExecutions");
        Method reschedule = clientClass.getMethod("reschedule", instanceIdClass, Instant.class);
        Method idOf = instanceIdClass.getMethod("of", String.class, String.class);
        Method getTaskInstance = Class.forName(PKG + "ScheduledExecution", false, cl).getMethod("getTaskInstance");
        Method getTaskName = instanceIdClass.getMethod("getTaskName");
        Method getId = instanceIdClass.getMethod("getId");
        long parkBudget;
        try {
            parkBudget = Long.parseLong(env.getProperty("bbtg.dbjob.park-timeout-ms", String.valueOf(PARK_MAX_MS)).trim());
        } catch (NumberFormatException e) {
            return Result.error("InvalidTimeout", "bbtg.dbjob.park-timeout-ms 가 정수가 아님: " + e.getMessage(), null);
        }
        long parkDeadline = System.currentTimeMillis() + parkBudget;
        java.util.Set<String> parked = new java.util.HashSet<>();
        while (true) {
            List<String> failed = new ArrayList<>();
            Throwable lastCause = null;
            for (Object exec : (List<?>) call(getExecutions, scheduler)) {
                Object ti = call(getTaskInstance, exec);
                String name = (String) call(getTaskName, ti);
                String id = (String) call(getId, ti);
                if (!"recurring".equals(id) || task.equals(name) || parked.contains(name)) continue;   // 이미 주차한 이름은 건너뜀
                try {
                    call(reschedule, scheduler, call(idOf, null, name, id), farFuture);
                    parked.add(name);
                } catch (Throwable t) {
                    failed.add(name);
                    lastCause = t;
                }
            }
            if (failed.isEmpty()) break;
            if (System.currentTimeMillis() >= parkDeadline)
                return Result.error("ParkFailed", "비대상 recurring 주차 실패 " + failed + " (" + parkBudget + "ms 재시도 후) 마지막 원인: " + lastCause.getClass().getName() + " " + lastCause.getMessage(), null);
            Thread.sleep(PARK_POLL_MS);
        }

        // 3. 대상 Task 빈
        Object target = null;
        List<String> names = new ArrayList<>();
        Method getName = taskClass.getMethod("getName");
        for (Object t : ctx.getBeansOfType(taskClass).values()) {
            String n = (String) call(getName, t);
            names.add(n);
            if (task.equals(n) && target == null) target = t;
        }
        if (target == null) return Result.error("TaskNotFound", "Task 빈 '" + task + "' 없음 candidates: " + new TreeSet<>(names), null);

        // 4. 데이터: JSON → task.getDataClass()
        Object data = null;
        String jsonKind = null;
        if (!b64.isEmpty()) {
            Mapper m = mapper(ctx, cl);
            if (m == null) return Result.error("JacksonMissing", "Jackson ObjectMapper 를 찾을 수 없음 — JSON 데이터를 바인딩할 수 없다", null);
            jsonKind = m.kind;
            byte[] json = Base64.getDecoder().decode(b64);
            Class<?> dataClass = (Class<?>) call(taskClass.getMethod("getDataClass"), target);
            data = call(m.object.getClass().getMethod("readValue", byte[].class, Class.class), m.object, json, dataClass);   // 실패 시 Jackson 예외 FQN
        }

        // 5. 인스턴스 생성 + 즉시 스케줄
        Object instance = call(taskClass.getMethod("instance", String.class, Object.class), target, instanceId, data);
        Method schedule = clientClass.getMethod("scheduleIfNotExists", taskInstanceClass, Instant.class);
        if (Boolean.FALSE.equals(call(schedule, scheduler, instance, Instant.now())))
            return Result.error("InstanceExists", "task_instance 가 이미 있음: " + task + "/" + instanceId, jsonKind);

        // 6. 완료 폴링: 행이 사라지면 OK, consecutive_failures >= 1 이면 TaskFailed, 시한 초과 InvokeTimeout
        Method getOne = clientClass.getMethod("getScheduledExecution", instanceIdClass);
        Object key = call(idOf, null, task, instanceId);
        long deadline = System.currentTimeMillis() + timeoutMs;
        while (true) {
            Optional<?> row = (Optional<?>) call(getOne, scheduler, key);
            if (!row.isPresent()) return Result.ok(jsonKind);                     // Optional.isEmpty 는 Java 11
            int failures = ((Number) call(row.get().getClass().getMethod("getConsecutiveFailures"), row.get())).intValue();
            if (failures >= 1) return Result.error("TaskFailed", "Task '" + task + "' 실행 실패 consecutiveFailures=" + failures, jsonKind);
            if (System.currentTimeMillis() >= deadline) return Result.error("InvokeTimeout", timeoutMs + "ms 안에 Task '" + task + "' 가 끝나지 않음", jsonKind);
            Thread.sleep(DONE_POLL_MS);
        }
    }

    static final class Mapper {
        final Object object; final String kind;
        Mapper(Object object, String kind) { this.object = object; this.kind = kind; }
    }

    /** 컨텍스트의 ObjectMapper 빈(kind=bean) 우선, 없으면 리플렉션 생성(kind=class), Jackson 이 classpath 에 없으면 null. */
    static Mapper mapper(ConfigurableApplicationContext ctx, ClassLoader cl) throws Throwable {
        Class<?> omClass;
        try {
            omClass = Class.forName(OBJECT_MAPPER, false, cl);
        } catch (ClassNotFoundException | NoClassDefFoundError e) {
            return null;
        }
        Object bean = ctx.getBeanProvider(omClass).getIfUnique();
        if (bean == null) {
            Map<String, ?> all = ctx.getBeansOfType(omClass);
            if (!all.isEmpty()) bean = all.values().iterator().next();
        }
        if (bean != null) return new Mapper(bean, "bean");
        Object created = omClass.getDeclaredConstructor().newInstance();
        call(omClass.getMethod("findAndRegisterModules"), created);                          // jsr310 등 클래스패스 모듈 (SUT 데이터 클래스의 Instant 필드 등)
        return new Mapper(created, "class");
    }

    /** ISO-8601 Instant 또는 SQL 리터럴(TIMESTAMP '2099-01-01 00:00:00', 세션 TZ=UTC 가정) → Instant. 해석 불가면 null. */
    static Instant parseFarFuture(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        try {
            return Instant.parse(s);
        } catch (RuntimeException ignored) { /* SQL 리터럴 경로 */ }
        Matcher m = SQL_TIMESTAMP.matcher(s);
        if (!m.matches()) return null;
        try {
            int nanos = m.group(7) == null ? 0 : Integer.parseInt((m.group(7) + "000000000").substring(0, 9));
            return LocalDateTime.of(Integer.parseInt(m.group(1)), Integer.parseInt(m.group(2)), Integer.parseInt(m.group(3)),
                    m.group(4) == null ? 0 : Integer.parseInt(m.group(4)), m.group(5) == null ? 0 : Integer.parseInt(m.group(5)),
                    m.group(6) == null ? 0 : Integer.parseInt(m.group(6)), nanos).toInstant(ZoneOffset.UTC);
        } catch (RuntimeException e) {
            return null;
        }
    }

    /** 리플렉션 호출 — InvocationTargetException 은 원인으로 풀어 던진다 (원인 FQN 보고). */
    static Object call(Method m, Object target, Object... args) throws Throwable {
        try {
            return m.invoke(target, args);
        } catch (InvocationTargetException e) {
            throw e.getCause() == null ? e : e.getCause();
        }
    }
}
