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
import java.util.concurrent.CopyOnWriteArrayList;
import net.bytebuddy.agent.builder.AgentBuilder;
import net.bytebuddy.asm.Advice;
import net.bytebuddy.description.type.TypeDescription;
import net.bytebuddy.dynamic.DynamicType;
import net.bytebuddy.utility.JavaModule;

/**
 * 격리 로더 안의 설치기(spec §4.2). 설정을 읽어 {@link Hook}에 처리기를 걸고, ByteBuddy {@code AgentBuilder}로 STPE·Timer(이미 로드된
 * java.base 클래스 — 재변환)와 QuartzScheduler(앱 로더 — 로드 시 변환)에 advice 를 인라인한다. 실패는 예외로 올려 premain 이
 * {@code BBTG_AGENT error=}를 찍고 JVM 기동을 막게 한다.
 */
public final class Installer {
    static final String STPE = "java.util.concurrent.ScheduledThreadPoolExecutor";
    static final String TIMER = "java.util.Timer";
    static final String QUARTZ = "org.quartz.core.QuartzScheduler";

    private Installer() {
    }

    public static void install(Instrumentation inst, String args) throws IOException {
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

        List<String> errors = new CopyOnWriteArrayList<>();
        AgentBuilder.Listener listener = new AgentBuilder.Listener.Adapter() {
            @Override
            public void onError(String typeName, ClassLoader classLoader, JavaModule module, boolean loaded, Throwable throwable) {
                errors.add(typeName + ": " + Log.describe(throwable));
                if (QUARTZ.equals(typeName)) {                // 로드 시 변환 실패는 premain 이 끝난 뒤라 신호로만 알린다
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
        if (!errors.isEmpty()) {
            throw new IllegalStateException("transform failed: " + String.join("; ", errors));
        }
        Log.signal("ready version=1 sites=" + config.sites.size());
    }

    private static DynamicType.Builder<?> executor(DynamicType.Builder<?> builder, TypeDescription type, ClassLoader loader,
                                                   JavaModule module, java.security.ProtectionDomain domain) {
        return builder
                .visit(Advice.to(StpeRateAdvice.class).on(named("scheduleAtFixedRate").or(named("scheduleWithFixedDelay")).and(takesArguments(4))))
                .visit(Advice.to(StpeOnceAdvice.class).on(named("schedule").and(takesArguments(3))));
    }

    private static DynamicType.Builder<?> timer(DynamicType.Builder<?> builder, TypeDescription type, ClassLoader loader,
                                                JavaModule module, java.security.ProtectionDomain domain) {
        return builder.visit(Advice.to(TimerAdvice.class).on(named("sched").and(takesArguments(3))));
    }

    private static DynamicType.Builder<?> quartz(DynamicType.Builder<?> builder, TypeDescription type, ClassLoader loader,
                                                 JavaModule module, java.security.ProtectionDomain domain) {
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
