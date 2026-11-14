package io.bbtg.agent.impl;

import java.lang.reflect.Constructor;
import java.lang.reflect.Method;
import java.time.Duration;
import java.time.ZonedDateTime;
import java.util.ArrayList;
import java.util.Collections;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.WeakHashMap;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ConcurrentLinkedQueue;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Function;

/**
 * cron 라이브러리 처리기(4c spec §5.1). 라이브러리 타입에 컴파일 의존하지 않고 리플렉션으로 부른다(클래스는 대상 객체의 로더에서 찾는다).
 * <ul>
 *   <li>{@code cron4j_suppress}: {@code Scheduler.schedule(SchedulingPattern, Task)} 진입에서 Task 를 no-op {@code RunnableTask}로 바꾼다
 *       — 패턴·id 는 앱이 기대하는 그대로이고 {@code deschedule}은 부르지 않는다(스파이크: NPE·JVM 미종료).</li>
 *   <li>{@code cron4j_fire}: {@code schedule} 종료에서 그 Scheduler 의 대기열에 넣고, 이미 {@code start()}가 끝났으면 바로,
 *       아니면 {@code start()} 종료에서 {@code launch(task)} — 작업마다 정확히 한 번({@code AtomicBoolean launched} CAS).
 *       넣은 뒤 started 를 다시 확인하므로 등록과 시작이 겹쳐도 잃거나 두 번 발사하지 않는다. {@code period_ms}가 있으면 그 주기로 반복.</li>
 *   <li>{@code cronutils_*}: {@code ExecutionTime.forCron} 종료에서 인스턴스 → {@code Cron}(약한 참조) 을 기억하고,
 *       {@code SingleExecutionTime.timeToNextExecution}·{@code nextExecution} 종료에서 직접 호출자 프레임이 사이트와 같고 식이 일치하면
 *       반환을 덮어쓴다 — fire 는 (식, 호출 지점)별 첫 호출만 {@link #CRONUTILS_FIRE_LEAD_MS} 뒤(CAS), {@code period_ms}가 있으면 이후 매 호출
 *       그 주기, 없으면 원래 계산; suppress 는 매 호출 36500일. 라이브러리 내부 호출(ttn → nextExecution)은 건너뛴다.
 *       식 일치 = {@code asString()} 공백 정규화가 같음 또는 같은 {@code CronDefinition}으로 cfg 식을 다시 파싱한 Cron 과 {@code equivalent}.</li>
 * </ul>
 * 신호: 사이트별 첫 적용 {@code applied site=<id> action=<action>}, 이후 {@code count=<k>}(4b SiteMatcher 형식).
 */
final class CronControl implements Function<Object[], Object> {
    /** R-3: Python agent_plan.CRONUTILS_FIRE_LEAD_MS 와 같아야 한다(selftest 원문 대조). */
    static final long CRONUTILS_FIRE_LEAD_MS = 2000L;
    static final long SUPPRESS_DAYS = SiteMatcher.SUPPRESS_DAYS;
    /**
     * selftest 전용: 값이 이벤트 종류(예: {@code c4j-pre}, {@code cu-timeToNextExecution})와 같으면 그 이벤트 처리 중 예외를 던진다
     * ({@code error=cron} fail-closed 신호 경로 검증). JVM {@code -D}로만 켜진다 — launcher 는 이 접두({@code bbtg.agent.test.})의
     * 재정의 키를 넘기지 않는다(common_lib config_sources.checked_via 가 jvm_sysprop 재정의에서 거부, validate_jvm_props 도 거부).
     */
    static final String FAIL_CRON_PROPERTY = "bbtg.agent.test.fail-cron";
    /**
     * selftest 전용 seam(같은 패키지 probe 만 설정 — 설정 파일·프로퍼티로는 켤 수 없다): drain 이 빈 대기열을 확인한 직후 실행된다.
     * schedule 이 "start 의 drain 과 started 표시 사이"에 끼어드는 교차를 결정적으로 재현해 잃어버린 깨움을 검사한다.
     */
    static volatile Runnable testDrainEmptyHook;
    private static final String C4J = "it.sauronsoftware.";
    private static final String CU = "com.cronutils.";
    private static final String AGENT = "io.bbtg.agent.";

    /** cron4j 사이트: frameKey → 사이트(같은 프레임은 AgentConfig 가 이미 거부). */
    private final Map<String, AgentConfig.Site> c4jByFrame = new HashMap<>();
    /** cron-utils 사이트: frameKey → 사이트 목록(같은 줄 공용 헬퍼의 식 여러 개). */
    private final Map<String, List<AgentConfig.Site>> cuByFrame = new HashMap<>();
    private final Map<String, AtomicInteger> applied = new ConcurrentHashMap<>();
    private final ThreadLocal<Boolean> busy = ThreadLocal.withInitial(() -> Boolean.FALSE);

    /** Scheduler → 대기열 상태(약한 키 — Scheduler 는 equals 를 재정의하지 않는다). */
    private final Map<Object, C4jState> schedulers = Collections.synchronizedMap(new WeakHashMap<>());
    /** 우리가 만든 no-op RunnableTask(종료 advice 에서 fire 판정 대상이 아님). */
    private final Set<Object> noops = Collections.synchronizedSet(Collections.newSetFromMap(new WeakHashMap<>()));
    /** ExecutionTime → Cron (약한 키). */
    private final Map<Object, Object> cronOf = Collections.synchronizedMap(new WeakHashMap<>());
    /** ExecutionTime → (site id → 식 일치 여부) 캐시. */
    private final Map<Object, Map<String, Boolean>> matchCache = Collections.synchronizedMap(new WeakHashMap<>());
    /** (정규화 식 @ 호출 지점) → 첫 호출 소비 여부. */
    private final Map<String, AtomicBoolean> firstCall = new ConcurrentHashMap<>();
    private final Set<String> errorReported = ConcurrentHashMap.newKeySet();
    private final String failKind = System.getProperty(FAIL_CRON_PROPERTY);

    private static final class C4jState {
        final ConcurrentLinkedQueue<Pending> queue = new ConcurrentLinkedQueue<>();
        final AtomicBoolean started = new AtomicBoolean();
    }

    private static final class Pending {
        final Object task;
        final AgentConfig.Site site;
        final AtomicBoolean launched = new AtomicBoolean();

        Pending(Object task, AgentConfig.Site site) {
            this.task = task;
            this.site = site;
        }
    }

    CronControl(List<AgentConfig.Site> sites) {
        for (AgentConfig.Site site : sites) {
            if (site.action.startsWith("cron4j_")) {
                c4jByFrame.putIfAbsent(site.frameKey(), site);
            } else if (site.action.startsWith("cronutils_")) {
                cuByFrame.computeIfAbsent(site.frameKey(), k -> new ArrayList<>()).add(site);
            } else {
                continue;
            }
            applied.putIfAbsent(site.id, new AtomicInteger());
        }
    }

    boolean hasCron4j() {
        return !c4jByFrame.isEmpty();
    }

    boolean hasCronUtils() {
        return !cuByFrame.isEmpty();
    }

    @Override
    public Object apply(Object[] event) {
        if (busy.get()) {
            return null;
        }
        busy.set(Boolean.TRUE);
        try {
            if (failKind != null && failKind.equals(event[0])) {
                throw new IllegalStateException("injected cron failure (" + FAIL_CRON_PROPERTY + ")");
            }
            switch ((String) event[0]) {
                case "c4j-pre":
                    return c4jPre(event[1], String.valueOf(event[2]), event[3]);
                case "c4j-sched":
                    c4jScheduled(event[1], String.valueOf(event[2]), event[3]);
                    return null;
                case "c4j-start":
                    c4jStarted(event[1]);
                    return null;
                case "cu-for":
                    if (event[1] != null && event[2] != null) {
                        cronOf.put(event[1], event[2]);
                    }
                    return null;
                case "cu-timeToNextExecution":
                case "cu-nextExecution":
                    return cronUtils("cu-timeToNextExecution".equals(event[0]), event[1], event[2]);
                default:
                    return null;
            }
        } catch (Throwable failure) {
            reportOnce("lib " + event[0], failure);
            return null;
        } finally {
            busy.set(Boolean.FALSE);
        }
    }

    private void reportOnce(String what, Throwable failure) {
        String text = what + " " + Log.describe(failure);
        if (errorReported.add(text)) {
            Log.signal("error=cron " + text);
        }
    }

    private void signal(AgentConfig.Site site) {
        int count = applied.get(site.id).incrementAndGet();
        Log.signal("applied site=" + site.id + " action=" + site.action + (count >= 2 ? " count=" + count : ""));
    }

    /**
     * 현재 스레드 스택(4d Java 8: StackWalker 대신 {@link Thread#getStackTrace()}). StackWalker 기본값과 같은 프레임 열이 되도록
     * ① 맨 위 {@code java.lang.Thread.getStackTrace} 프레임을 떼고(StackWalker 는 호출 프레임부터 시작) ② 리플렉션 프레임
     * ({@code Method.invoke}·{@code Constructor.newInstance}·{@code sun.reflect.*}·{@code jdk.internal.reflect.*} — StackWalker 는
     * SHOW_REFLECT_FRAMES 없이 숨긴다)을 뺀다. 숨겨진 프레임(람다 프록시·LambdaForm)은 두 API 모두 기본값으로 숨긴다.
     */
    private static List<StackTraceElement> frames() {
        StackTraceElement[] all = Thread.currentThread().getStackTrace();
        List<StackTraceElement> out = new ArrayList<>(all.length);
        for (int i = 0; i < all.length; i++) {
            StackTraceElement f = all[i];
            if (i == 0 && "java.lang.Thread".equals(f.getClassName()) && "getStackTrace".equals(f.getMethodName())) {
                continue;
            }
            if (!reflectFrame(f)) {
                out.add(f);
            }
        }
        return out;
    }

    static boolean reflectFrame(StackTraceElement f) {
        String c = f.getClassName();
        return c.startsWith("sun.reflect.") || c.startsWith("jdk.internal.reflect.")
                || ("java.lang.reflect.Method".equals(c) && "invoke".equals(f.getMethodName()))
                || ("java.lang.reflect.Constructor".equals(c) && "newInstance".equals(f.getMethodName()));
    }

    private static String key(StackTraceElement f) {
        return f.getClassName() + "#" + f.getMethodName() + ":" + f.getLineNumber();
    }

    /** 첫 프레임 중 agent·주어진 라이브러리 밖인 것의 "class#method:line". */
    private String firstOutside(String libPrefix) {
        for (StackTraceElement f : frames()) {
            if (!f.getClassName().startsWith(AGENT) && !f.getClassName().startsWith(libPrefix)) {
                return key(f);
            }
        }
        return "";
    }

    /** advice 가 붙은 메서드의 직접 호출자 프레임(agent 프레임을 뺀 뒤 둘째). */
    private String directCaller() {
        boolean skipped = false;
        for (StackTraceElement f : frames()) {
            if (f.getClassName().startsWith(AGENT)) {
                continue;
            }
            if (!skipped) {
                skipped = true;
                continue;
            }
            return key(f);
        }
        return "";
    }

    // ───────────────────────── cron4j ─────────────────────────

    private AgentConfig.Site c4jMatch(String pattern) {
        AgentConfig.Site site = c4jByFrame.get(firstOutside(C4J));
        if (site == null || !AgentConfig.normalizeExpr(site.expr).equals(AgentConfig.normalizeExpr(pattern))) {
            return null;
        }
        return site;
    }

    private Object c4jPre(Object scheduler, String pattern, Object task) throws ReflectiveOperationException {
        AgentConfig.Site site = c4jMatch(pattern);
        if (site == null || !"cron4j_suppress".equals(site.action)) {
            return null;
        }
        Class<?> runnableTask = Class.forName(C4J + "cron4j.RunnableTask", true, scheduler.getClass().getClassLoader());
        Constructor<?> constructor = runnableTask.getDeclaredConstructor(Runnable.class);
        constructor.setAccessible(true);                    // package-private 클래스 — 격리 로더 안, 이 대상 클래스 한정
        Runnable noop = () -> { };
        Object replacement = constructor.newInstance(noop);
        noops.add(replacement);
        signal(site);
        return replacement;
    }

    private C4jState state(Object scheduler) {
        synchronized (schedulers) {
            return schedulers.computeIfAbsent(scheduler, k -> new C4jState());
        }
    }

    private void c4jScheduled(Object scheduler, String pattern, Object task) {
        if (task == null || noops.contains(task)) {
            return;
        }
        AgentConfig.Site site = c4jMatch(pattern);
        if (site == null || !"cron4j_fire".equals(site.action)) {
            return;
        }
        C4jState state = state(scheduler);
        state.queue.add(new Pending(task, site));
        if (state.started.get()) {                          // 넣은 뒤 다시 확인 — start 종료와 겹쳐도 한쪽이 반드시 비운다
            drain(scheduler, state);
        }
    }

    private void c4jStarted(Object scheduler) {
        C4jState state = state(scheduler);
        state.started.set(true);
        drain(scheduler, state);
    }

    private void drain(Object scheduler, C4jState state) {
        Pending pending;
        while ((pending = state.queue.poll()) != null) {
            // 정확히 1회의 1차 보장은 poll(한 항목은 한 스레드만 꺼낸다)이다. launched CAS 는 같은 항목이 다시 큐에 들어가는
            // 경우(향후 재시도·재큐잉)를 막는 방어선이다 — spec §5.1 문구 유지, 정오표에 "poll 이 1차 보장"을 적는다(Task 18).
            if (pending.launched.compareAndSet(false, true)) {
                try {
                    launch(scheduler, pending.task);
                    signal(pending.site);
                    if (pending.site.periodMs > 0) {
                        repeat(scheduler, pending);
                    }
                } catch (Throwable failure) {
                    reportOnce("cron4j launch " + pending.site.id, failure);
                }
            }
        }
        Runnable hook = testDrainEmptyHook;
        if (hook != null) {
            hook.run();
        }
    }

    private static void launch(Object scheduler, Object task) throws ReflectiveOperationException {
        Class<?> taskType = Class.forName(C4J + "cron4j.Task", false, scheduler.getClass().getClassLoader());
        scheduler.getClass().getMethod("launch", taskType).invoke(scheduler, task);
    }

    /** period_ms(실패 시나리오 전용, spec §9): Scheduler 가 멈출 때까지 그 주기로 다시 launch — 데몬 스레드라 JVM 종료를 막지 않는다. */
    private void repeat(Object scheduler, Pending pending) {
        Thread thread = new Thread(() -> {
            try {
                Method started = scheduler.getClass().getMethod("isStarted");
                while (true) {
                    Thread.sleep(pending.site.periodMs);
                    try {
                        launch(scheduler, pending.task);
                    } catch (Throwable failure) {
                        if (!Boolean.TRUE.equals(started.invoke(scheduler))) {
                            return;                         // 앱이 stop() 한 뒤의 실패는 정상 종료 — 신호 없이 끝낸다
                        }
                        throw failure;
                    }
                }
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            } catch (Throwable failure) {
                reportOnce("cron4j period " + pending.site.id, failure);
            }
        }, "bbtg-cron4j-period-" + pending.site.id);
        thread.setDaemon(true);
        thread.start();
    }

    // ───────────────────────── cron-utils ─────────────────────────

    private Object cronUtils(boolean ttn, Object executionTime, Object date) {
        if (!(date instanceof ZonedDateTime)) {
            return null;
        }
        String caller = directCaller();
        if (caller.startsWith(CU)) {                        // 라이브러리 내부 호출(timeToNextExecution → nextExecution)
            return null;
        }
        List<AgentConfig.Site> candidates = cuByFrame.get(caller);
        if (candidates == null) {
            return null;
        }
        Object cron = cronOf.get(executionTime);
        if (cron == null) {
            return null;
        }
        AgentConfig.Site site = null;
        for (AgentConfig.Site candidate : candidates) {
            if (exprMatches(executionTime, cron, candidate)) {
                site = candidate;
                break;
            }
        }
        if (site == null) {
            return null;
        }
        if ("cronutils_suppress".equals(site.action)) {
            if (firstCall.computeIfAbsent(AgentConfig.normalizeExpr(site.expr) + "@" + caller, k -> new AtomicBoolean()).compareAndSet(false, true)) {
                signal(site);
            }
            return shifted(ttn, (ZonedDateTime) date, Duration.ofDays(SUPPRESS_DAYS));
        }
        AtomicBoolean first = firstCall.computeIfAbsent(AgentConfig.normalizeExpr(site.expr) + "@" + caller, k -> new AtomicBoolean());
        if (first.compareAndSet(false, true)) {
            signal(site);
            return shifted(ttn, (ZonedDateTime) date, Duration.ofMillis(CRONUTILS_FIRE_LEAD_MS));
        }
        if (site.periodMs > 0) {
            return shifted(ttn, (ZonedDateTime) date, Duration.ofMillis(site.periodMs));
        }
        return null;
    }

    private static Object shifted(boolean ttn, ZonedDateTime date, Duration delta) {
        return ttn ? Optional.of(delta) : Optional.of(date.plus(delta));
    }

    private boolean exprMatches(Object executionTime, Object cron, AgentConfig.Site site) {
        Map<String, Boolean> cache;
        synchronized (matchCache) {
            cache = matchCache.computeIfAbsent(executionTime, k -> new ConcurrentHashMap<>());
        }
        return cache.computeIfAbsent(site.id, id -> computeMatch(cron, site));
    }

    private boolean computeMatch(Object cron, AgentConfig.Site site) {
        try {
            ClassLoader loader = cron.getClass().getClassLoader();
            Class<?> cronType = Class.forName(CU + "model.Cron", false, loader);
            String asString = String.valueOf(cronType.getMethod("asString").invoke(cron));
            if (AgentConfig.normalizeExpr(asString).equals(AgentConfig.normalizeExpr(site.expr))) {
                return true;
            }
            Class<?> definitionType = Class.forName(CU + "model.definition.CronDefinition", false, loader);
            Class<?> parserType = Class.forName(CU + "parser.CronParser", false, loader);
            Object definition = cronType.getMethod("getCronDefinition").invoke(cron);
            Object parser = parserType.getConstructor(definitionType).newInstance(definition);
            Object parsed;
            try {
                parsed = parserType.getMethod("parse", String.class).invoke(parser, site.expr);
            } catch (java.lang.reflect.InvocationTargetException invalid) {
                return false;                               // 이 정의로 파싱되지 않는 식 — 다른 방언의 사이트
            }
            return Boolean.TRUE.equals(cronType.getMethod("equivalent", cronType).invoke(parsed, cron));
        } catch (Throwable failure) {
            reportOnce("cron-utils match " + site.id, failure);
            return false;
        }
    }
}
