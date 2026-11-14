package io.bbtg.override;
// bbtg-support-version: 4d

import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.util.*;
import java.util.concurrent.*;
import org.springframework.aop.framework.AopProxyUtils;
import org.springframework.aop.scope.ScopedProxyUtils;
import org.springframework.aop.support.AopUtils;
import org.springframework.beans.factory.NoSuchBeanDefinitionException;
import org.springframework.beans.factory.NoUniqueBeanDefinitionException;
import org.springframework.beans.factory.config.ConfigurableListableBeanFactory;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.core.annotation.AnnotatedElementUtils;
import org.springframework.scheduling.annotation.Async;
import org.springframework.scheduling.concurrent.ThreadPoolTaskExecutor;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.util.ClassUtils;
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
        long deadline = t0 + timeoutMs;                                              // Future.get + 드레인이 timeoutMs 하나를 나눠 쓴다
        int hash = target.indexOf('#');
        if (hash < 0) return Outcome.error(target, "InvalidTarget", "FQN#method 형식이 아님", 0);
        String fqn = target.substring(0, hash), methodName = target.substring(hash + 1);
        try {
            Object bean = findBean(ctx, fqn);
            Class<?> targetClass = AopProxyUtils.ultimateTargetClass(bean);
            Method original = ReflectionUtils.findMethod(targetClass, methodName);
            if (original == null) throw new NoSuchMethodException(fqn + "#" + methodName);
            // @Async 판정은 인터페이스 메서드로 바꾸기 전 원본(구현) 메서드·클래스 기준 (메타 애너테이션 포함)
            boolean async = AnnotatedElementUtils.hasAnnotation(original, Async.class) || AnnotatedElementUtils.hasAnnotation(targetClass, Async.class);
            Method m = original;
            Object receiver = bean;
            if (AopUtils.isJdkDynamicProxy(bean)) {                                  // JDK 프록시: 인터페이스 메서드로 호출 (구현 Method 는 프록시에 적용 불가)
                Method ifaceMethod = null;
                for (Class<?> itf : AopProxyUtils.proxiedUserInterfaces(bean)) { ifaceMethod = ReflectionUtils.findMethod(itf, methodName); if (ifaceMethod != null) break; }
                if (ifaceMethod == null) return Outcome.error(target, "MethodNotOnInterface", "JDK 프록시 빈의 비공개 메서드는 호출할 수 없음 — 메서드를 인터페이스에 노출하거나 CGLIB 프록시 사용", System.currentTimeMillis() - t0);
                m = ifaceMethod;
            } else if (!java.lang.reflect.Modifier.isPublic(m.getModifiers()) && AopUtils.isAopProxy(bean)) {
                receiver = AopProxyUtils.getSingletonTarget(bean);                      // 비공개 메서드는 대상 객체에 직접 호출 (어드바이스 미적용)
            }
            ReflectionUtils.makeAccessible(m);
            Object ret = m.invoke(receiver);
            long drained = 0;
            if (async) {
                if (ret instanceof Future) {
                    long left = deadline - System.currentTimeMillis();
                    if (left <= 0) throw new TimeoutException();
                    try {
                        ((Future<?>) ret).get(left, TimeUnit.MILLISECONDS);
                    } catch (ExecutionException ee) {
                        Throwable c = ee.getCause() == null ? ee : ee.getCause();      // 보고 FQN 은 원인
                        return Outcome.error(target, c.getClass().getName(), c.getMessage(), System.currentTimeMillis() - t0);
                    }
                }
                drained = drain(ctx, deadline - System.currentTimeMillis());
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

    /** 대상 빈 찾기 (spec §2.3 규칙 4) — 대상이 아닌 빈은 만들지 않는다 (@Lazy·prototype·request 스코프 등 부작용 금지).
     *  (a) getBean(type) → (b) NoSuchBean/NoUniqueBean 이면 getBeanNamesForType(type, true, false) 후보 (1개 → 그것, 여러 개 → primary, 아니면 이름과 함께 오류)
     *  → (c) 마지막으로 모든 빈 이름을 초기화 없이(getType(name, false)·생성된 싱글톤의 프록시 대상 클래스) FQN 과 비교해 일치하는 것만 getBean. */
    static Object findBean(ConfigurableApplicationContext ctx, String fqn) throws ClassNotFoundException {
        Class<?> type = ClassUtils.forName(fqn, ctx.getClassLoader());
        ConfigurableListableBeanFactory bf = ctx.getBeanFactory();
        NoSuchBeanDefinitionException first;
        try {
            return ctx.getBean(type);
        } catch (NoSuchBeanDefinitionException e) {                                  // NoUniqueBeanDefinitionException 포함
            first = e;
        }
        List<String> candidates = new ArrayList<>();
        for (String name : ctx.getBeanNamesForType(type, true, false)) if (!ScopedProxyUtils.isScopedTarget(name)) candidates.add(name);
        if (candidates.size() == 1) return ctx.getBean(candidates.get(0));
        if (candidates.size() > 1) {
            List<String> primary = new ArrayList<>();
            for (String name : candidates) if (bf.containsBeanDefinition(name) && bf.getMergedBeanDefinition(name).isPrimary()) primary.add(name);
            if (primary.size() == 1) return ctx.getBean(primary.get(0));
            throw new NoUniqueBeanDefinitionException(type, candidates);
        }
        for (String name : ctx.getBeanNamesForType(Object.class, true, false)) {
            if (ScopedProxyUtils.isScopedTarget(name)) continue;
            if (fqn.equals(userClassName(bf, name))) return ctx.getBean(name);
        }
        throw first;
    }

    /** 초기화 없이 빈의 사용자 클래스 이름: 생성된 싱글톤은 프록시 대상 클래스, 아니면 getType(name, false) 또는 병합 정의의 클래스명. */
    static String userClassName(ConfigurableListableBeanFactory bf, String name) {
        try {
            if (bf.containsSingleton(name)) {
                Object singleton = bf.getSingleton(name);
                if (singleton != null) return AopProxyUtils.ultimateTargetClass(singleton).getName();
            }
            Class<?> t = bf.getType(name, false);
            if (t != null) return ClassUtils.getUserClass(t).getName();
            return bf.containsBeanDefinition(name) ? bf.getMergedBeanDefinition(name).getBeanClassName() : null;
        } catch (RuntimeException e) {
            return null;                                                             // 타입을 알 수 없는 정의는 건너뛴다
        }
    }

    /** Spring 실행기 드레인: 미완료(주기 작업 제외) 0 && 큐(주기 작업 제외) 비어 있음이 연속 2회. 상한 timeoutMs (남은 예산). */
    static long drain(ConfigurableApplicationContext ctx, long timeoutMs) throws TimeoutException, InterruptedException {
        long t0 = System.currentTimeMillis(); int quiet = 0;
        List<ThreadPoolExecutor> pools = new ArrayList<>();
        for (ThreadPoolTaskExecutor e : ctx.getBeansOfType(ThreadPoolTaskExecutor.class, false, false).values()) pools.add(e.getThreadPoolExecutor());
        for (ThreadPoolTaskScheduler s : ctx.getBeansOfType(ThreadPoolTaskScheduler.class, false, false).values()) pools.add(s.getScheduledThreadPoolExecutor());
        while (System.currentTimeMillis() - t0 < timeoutMs) {
            boolean idle = true;
            for (ThreadPoolExecutor p : pools) {
                long periodic = 0, oneShot = 0;
                for (Runnable r : p.getQueue().toArray(new Runnable[0])) {
                    if (r instanceof RunnableScheduledFuture && ((RunnableScheduledFuture<?>) r).isPeriodic()) periodic++;
                    else oneShot++;
                }
                // taskCount 는 큐에 다시 들어간 주기 작업을 포함하고 completedTaskCount 는 주기 작업을 세지 않는다 → 큐의 주기 작업 수만큼 뺀다
                if (oneShot > 0 || p.getTaskCount() - p.getCompletedTaskCount() - periodic > 0) idle = false;
            }
            if (idle && ++quiet >= 2) return System.currentTimeMillis() - t0;
            if (!idle) quiet = 0;
            Thread.sleep(100);
        }
        throw new TimeoutException();
    }
}
