package io.bbtg.override;

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.aop.framework.AopProxyUtils;
import org.springframework.aop.support.AopUtils;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.scheduling.annotation.Async;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.util.ReflectionUtils;

/** 대상 빈의 메서드를 1회 호출하고 결과를 BBTG_INVOKE 한 줄로 만든다 (spec §2.3 규칙 4·5). */
public final class InvokeRunner {
    public static final class Outcome {
        public final boolean ok; final String target, exception, message; final long durationMs, drainedMs; final boolean async;
        Outcome(boolean ok, String target, String exception, String message, long durationMs, boolean async, long drainedMs) { this.ok = ok; this.target = target; this.exception = exception; this.message = message; this.durationMs = durationMs; this.async = async; this.drainedMs = drainedMs; }
        public static Outcome ok(String target, long ms, boolean async, long drained) { return new Outcome(true, target, null, null, ms, async, drained); }
        public static Outcome error(String target, String exception, String message, long ms) { return new Outcome(false, target, exception, message, ms, false, 0); }
        public String line() {
            StringBuilder b = new StringBuilder("BBTG_INVOKE target=").append(target).append(" result=").append(ok ? "OK" : "ERROR").append(" durationMs=").append(durationMs);
            if (!ok) b.append(" exception=").append(exception).append(" message=").append(oneLine(message));
            if (async) b.append(" async=true drainedMs=").append(drainedMs);
            return b.toString();
        }
        static String oneLine(String m) { return m == null ? "" : m.replaceAll("[\\r\\n=]+", " ").trim(); }
    }

    private InvokeRunner() {}

    public static Outcome run(ConfigurableApplicationContext ctx, String target, long timeoutMs) {
        long t0 = System.currentTimeMillis();
        int hash = target.indexOf('#');
        if (hash < 0) return Outcome.error(target, "InvalidTarget", "FQN#method 형식이 아님", 0);
        String fqn = target.substring(0, hash), methodName = target.substring(hash + 1);
        try {
            Object bean = findBean(ctx, fqn);
            Class<?> targetClass = AopProxyUtils.ultimateTargetClass(bean);
            Method m = ReflectionUtils.findMethod(targetClass, methodName);
            if (m == null) throw new NoSuchMethodException(fqn + "#" + methodName);
            Object receiver = bean;
            if (AopUtils.isJdkDynamicProxy(bean)) {                                  // JDK 프록시: 인터페이스 메서드로 호출 (구현 Method 는 프록시에 적용 불가)
                Method ifaceMethod = null;
                for (Class<?> itf : AopProxyUtils.proxiedUserInterfaces(bean)) { ifaceMethod = ReflectionUtils.findMethod(itf, methodName); if (ifaceMethod != null) break; }
                if (ifaceMethod == null) return Outcome.error(target, "MethodNotOnInterface", "JDK 프록시 빈의 비공개 메서드는 호출할 수 없음 — 메서드를 인터페이스에 노출하거나 CGLIB 프록시 사용", System.currentTimeMillis() - t0);
                m = ifaceMethod;
            } else if (!java.lang.reflect.Modifier.isPublic(m.getModifiers()) && AopUtils.isAopProxy(bean)) {
                receiver = AopProxyUtils.getSingletonTarget(bean);                      // 비공개 메서드는 CGLIB 프록시를 거칠 수 없다 — 대상 객체에 직접 (어드바이스 미적용, 라인에 note)
            }
            ReflectionUtils.makeAccessible(m);
            boolean async = m.isAnnotationPresent(Async.class) || targetClass.isAnnotationPresent(Async.class);
            Object ret = m.invoke(receiver);
            long drained = 0;
            if (async) {
                if (ret instanceof Future) { ((Future<?>) ret).get(timeoutMs, TimeUnit.MILLISECONDS); }
                drained = drain(ctx, timeoutMs);
            }
            return Outcome.ok(target, System.currentTimeMillis() - t0, async, drained);
        } catch (InvocationTargetException ite) {
            Throwable c = ite.getCause() == null ? ite : ite.getCause();
            return Outcome.error(target, c.getClass().getName(), c.getMessage(), System.currentTimeMillis() - t0);
        } catch (TimeoutException te) {
            return Outcome.error(target, "AsyncDrainTimeout", "비동기 작업이 " + timeoutMs + "ms 안에 끝나지 않음", System.currentTimeMillis() - t0);
        } catch (Exception e) {
            return Outcome.error(target, e.getClass().getName(), e.getMessage(), System.currentTimeMillis() - t0);
        }
    }

    static Object findBean(ConfigurableApplicationContext ctx, String fqn) throws ClassNotFoundException {
        for (Object bean : ctx.getBeansOfType(Object.class).values())
            if (AopProxyUtils.ultimateTargetClass(bean).getName().equals(fqn)) return bean;      // CGLIB·JDK 프록시 모두 대상 클래스로 식별
        return ctx.getBean(Class.forName(fqn));                                                        // 없으면 NoSuchBeanDefinitionException 그대로
    }

    /** Spring 실행기 드레인: taskCount == completedTaskCount && 큐 비어 있음이 연속 2회 — activeCount 기반의 경쟁(큐에서 뺐지만 아직 active 미표시) 회피. */
    static long drain(ConfigurableApplicationContext ctx, long timeoutMs) throws TimeoutException, InterruptedException {
        long t0 = System.currentTimeMillis(); int quiet = 0;
        List<ThreadPoolExecutor> pools = new ArrayList<>();
        for (ThreadPoolTaskExecutor e : ctx.getBeansOfType(ThreadPoolTaskExecutor.class).values()) pools.add(e.getThreadPoolExecutor());
        for (ThreadPoolTaskScheduler s : ctx.getBeansOfType(ThreadPoolTaskScheduler.class).values()) pools.add(s.getScheduledThreadPoolExecutor());
        while (System.currentTimeMillis() - t0 < timeoutMs) {
            boolean idle = true;
            for (ThreadPoolExecutor p : pools) if (p.getTaskCount() != p.getCompletedTaskCount() || !p.getQueue().isEmpty()) idle = false;
            if (idle && ++quiet >= 2) return System.currentTimeMillis() - t0;
            if (!idle) quiet = 0;
            Thread.sleep(100);
        }
        throw new TimeoutException();
    }
}
