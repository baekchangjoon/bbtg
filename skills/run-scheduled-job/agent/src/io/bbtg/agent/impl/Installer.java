package io.bbtg.agent.impl;

import static net.bytebuddy.matcher.ElementMatchers.named;
import static net.bytebuddy.matcher.ElementMatchers.none;
import static net.bytebuddy.matcher.ElementMatchers.takesArguments;

import io.bbtg.agent.boot.Hook;
import java.io.IOException;
import java.io.InputStream;
import java.lang.instrument.Instrumentation;
import java.nio.file.Files;
import java.nio.file.Paths;
import java.util.List;
import java.util.Properties;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicBoolean;
import net.bytebuddy.agent.builder.AgentBuilder;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.description.type.TypeDescription;
import net.bytebuddy.dynamic.DynamicType;
import net.bytebuddy.utility.JavaModule;

/**
 * 격리 로더 안의 설치기(spec §4.2). 설정을 읽어 {@link Hook}에 처리기를 걸고, ByteBuddy {@code AgentBuilder}로 STPE·Timer와
 * QuartzScheduler(앱 로더 — 로드 시 변환)에 advice 를 인라인한다. STPE·Timer 는 premain 시점에 보통 아직 로드되지 않았으므로
 * 설치 전에 강제로 로드해 재변환 경로로 끌어온다 — 그래야 변환 실패가 installOn 안에서 드러나 premain 이
 * {@code BBTG_AGENT error=}를 찍고 JVM 기동을 막는다(fail closed). 설치 뒤의 로드 시 변환 실패는 신호로만 알린다.
 */
public final class Installer {
    static final String STPE = "java.util.concurrent.ScheduledThreadPoolExecutor";
    static final String TIMER = "java.util.Timer";
    static final String QUARTZ = "org.quartz.core.QuartzScheduler";
    /** selftest 전용: 이 이름의 타입 변환을 일부러 실패시킨다(fail-closed 경로 검증). */
    static final String FAIL_TRANSFORM_PROPERTY = "bbtg.agent.test.fail-transform";

    private Installer() {
    }

    public static void install(Instrumentation inst, String args) throws IOException, ClassNotFoundException {
        if (args == null || args.isBlank()) {
            throw new IllegalArgumentException("agent config path missing (-javaagent:bbtg-agent.jar=<config.properties>)");
        }
        Properties props = new Properties();
        try (InputStream in = Files.newInputStream(Paths.get(args.trim()))) {
            props.load(in);
        }
        AgentConfig config = AgentConfig.parse(props);
        Hook.schedule = new SiteMatcher(config.sites);
        Hook.quartz = new QuartzControl(config.quartz);

        // STPE·Timer 를 지금 로드해 둔다: installOn 이 이들을 재변환하므로 실패가 아래 errors 검사·FAIL_FAST 로 잡힌다
        Class.forName(STPE, false, null);
        Class.forName(TIMER, false, null);
        List<String> errors = new CopyOnWriteArrayList<>();
        Set<String> transformed = ConcurrentHashMap.newKeySet();
        AtomicBoolean installed = new AtomicBoolean();
        AgentBuilder.Listener listener = new AgentBuilder.Listener.Adapter() {
            @Override
            public void onTransformation(TypeDescription type, ClassLoader classLoader, JavaModule module, boolean loaded,
                                         DynamicType dynamicType) {
                transformed.add(type.getName());
            }

            @Override
            public void onError(String typeName, ClassLoader classLoader, JavaModule module, boolean loaded, Throwable throwable) {
                errors.add(typeName + ": " + Log.describe(throwable));
                if (installed.get()) {                        // 설치 뒤(로드 시 변환) 실패는 JVM 을 멈출 수 없어 신호로만 알린다
                    Log.signal("error=transform " + typeName + " " + Log.describe(throwable));
                }
            }
        };
        new AgentBuilder.Default()
                .disableClassFormatChanges()
                .with(AgentBuilder.RedefinitionStrategy.RETRANSFORMATION)
                .with(AgentBuilder.RedefinitionStrategy.Listener.ErrorEscalating.FAIL_FAST)
                .with(AgentBuilder.InitializationStrategy.NoOp.INSTANCE)
                .with(AgentBuilder.TypeStrategy.Default.REDEFINE)
                .ignore(none())
                .with(listener)
                .type(named(STPE))
                .transform(Installer::executor)
                .assureReadEdgeTo(inst, Hook.class)
                .type(named(TIMER))
                .transform(Installer::timer)
                .assureReadEdgeTo(inst, Hook.class)
                .type(named(QUARTZ))
                .transform(Installer::quartz)
                .installOn(inst);
        installed.set(true);
        if (!errors.isEmpty()) {
            throw new IllegalStateException("transform failed: " + String.join("; ", errors));
        }
        if (!transformed.contains(STPE) || !transformed.contains(TIMER)) {
            throw new IllegalStateException("transform not applied at premain: " + STPE + "=" + transformed.contains(STPE)
                    + " " + TIMER + "=" + transformed.contains(TIMER));
        }
        Log.signal("ready version=1 sites=" + config.sites.size());
    }

    private static void injectedFailure(TypeDescription type) {
        if (type.getName().equals(System.getProperty(FAIL_TRANSFORM_PROPERTY))) {
            throw new IllegalStateException("injected transform failure (" + FAIL_TRANSFORM_PROPERTY + ")");
        }
    }

    private static DynamicType.Builder<?> executor(DynamicType.Builder<?> builder, TypeDescription type, ClassLoader loader,
                                                   JavaModule module, java.security.ProtectionDomain domain) {
        injectedFailure(type);
        return builder
                .visit(Advice.to(StpeRateAdvice.class).on(named("scheduleAtFixedRate").or(named("scheduleWithFixedDelay")).and(takesArguments(4))))
                .visit(Advice.to(StpeOnceAdvice.class).on(named("schedule").and(takesArguments(3))));
    }

    private static DynamicType.Builder<?> timer(DynamicType.Builder<?> builder, TypeDescription type, ClassLoader loader,
                                                JavaModule module, java.security.ProtectionDomain domain) {
        injectedFailure(type);
        return builder.visit(Advice.to(TimerAdvice.class).on(named("sched").and(takesArguments(3))));
    }

    private static DynamicType.Builder<?> quartz(DynamicType.Builder<?> builder, TypeDescription type, ClassLoader loader,
                                                 JavaModule module, java.security.ProtectionDomain domain) {
        injectedFailure(type);
        return builder
                .visit(Advice.to(QuartzStartAdvice.class).on(named("start").and(takesArguments(0))))
                .visit(Advice.to(QuartzAddedAdvice.class).on(named("scheduleJob").or(named("scheduleJobs")).or(named("addJob"))));
    }

    /** scheduleAtFixedRate / scheduleWithFixedDelay (Runnable, long, long, TimeUnit). */
    public static class StpeRateAdvice {
        @Advice.OnMethodEnter
        static void enter(@Advice.Argument(value = 1, readOnly = false) long initial,
                          @Advice.Argument(value = 2, readOnly = false) long period,
                          @Advice.Argument(value = 3, readOnly = false) java.util.concurrent.TimeUnit unit) {
            long[] r = io.bbtg.agent.boot.Hook.onSchedule(new long[]{1L, initial, period, unit == null ? -1L : unit.ordinal()});
            if (r != null) {
                initial = r[0];
                period = r[1];
                unit = java.util.concurrent.TimeUnit.values()[(int) r[2]];
            }
        }
    }

    /** schedule(Runnable|Callable, long, TimeUnit). */
    public static class StpeOnceAdvice {
        @Advice.OnMethodEnter
        static void enter(@Advice.Argument(value = 1, readOnly = false) long delay,
                          @Advice.Argument(value = 2, readOnly = false) java.util.concurrent.TimeUnit unit) {
            long[] r = io.bbtg.agent.boot.Hook.onSchedule(new long[]{1L, delay, -1L, unit == null ? -1L : unit.ordinal()});
            if (r != null) {
                delay = r[0];
                unit = java.util.concurrent.TimeUnit.values()[(int) r[2]];
            }
        }
    }

    /** private void sched(TimerTask task, long time, long period) — 모든 Timer.schedule* 가 거친다. */
    public static class TimerAdvice {
        @Advice.OnMethodEnter
        static void enter(@Advice.Argument(value = 1, readOnly = false) long time,
                          @Advice.Argument(value = 2, readOnly = false) long period) {
            long[] r = io.bbtg.agent.boot.Hook.onSchedule(new long[]{2L, time, period, -1L});
            if (r != null) {
                time = r[0];
                period = r[1];
            }
        }
    }

    /** QuartzScheduler.start() 진입·종료. */
    public static class QuartzStartAdvice {
        @Advice.OnMethodEnter
        static void enter(@Advice.This Object self) {
            io.bbtg.agent.boot.Hook.onQuartz("start-enter", self);
        }

        @Advice.OnMethodExit
        static void exit(@Advice.This Object self) {
            io.bbtg.agent.boot.Hook.onQuartz("start-exit", self);
        }
    }

    /** QuartzScheduler.scheduleJob(..)·scheduleJobs(..)·addJob(..) 정상 종료. */
    public static class QuartzAddedAdvice {
        @Advice.OnMethodExit
        static void exit(@Advice.This Object self) {
            io.bbtg.agent.boot.Hook.onQuartz("added", self);
        }
    }
}
