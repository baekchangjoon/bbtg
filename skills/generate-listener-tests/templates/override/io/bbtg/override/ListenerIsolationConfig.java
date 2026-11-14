package io.bbtg.override;
// bbtg-support-version: 4d

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Properties;
import org.springframework.context.ApplicationContext;
import org.springframework.context.ApplicationContextAware;
import org.springframework.context.SmartLifecycle;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

/** bbtg 폴백 인스턴스 전용 (spec §3.4): 비대상 리스너 컨테이너 기동 차단 + 대상 group 고유화 + 준비 신호.
 *  레지스트리(Kafka MAX-100, Rabbit MAX)보다 먼저 시작하는 SmartLifecycle. Kafka/Rabbit 은 리플렉션으로만 참조한다.
 *  --build-override 는 2차 오버라이드와 함께 javac --release <SUT java.version>(MIN_RELEASE 17 이상 — 2차 오버라이드의 Spring 6/Boot 3 전제)로
 *  묶어 컴파일한다. 이 파일 자체는 Java 8 문법만 써서(패턴 매칭 instanceof·record·var 금지) --release 8 단독 컴파일도 되게 둔다
 *  (selftest REQ-228c o8 — 이식성 여유이며 Boot 2 지원을 뜻하지 않는다). */
@Configuration
public class ListenerIsolationConfig implements SmartLifecycle, ApplicationContextAware {
    static final int PHASE = Integer.MAX_VALUE - 1000;
    static final String[] REGISTRIES = {
            "org.springframework.kafka.config.KafkaListenerEndpointRegistry",
            "org.springframework.amqp.rabbit.listener.RabbitListenerEndpointRegistry" };
    static final String[] CONTAINER_TYPES = {
            "org.springframework.kafka.listener.MessageListenerContainer",
            "org.springframework.amqp.rabbit.listener.MessageListenerContainer" };
    /** selftest 가 System.exit 대신 코드만 캡처하도록 바꿀 수 있는 종료 훅. */
    public static volatile java.util.function.IntConsumer EXIT_HOOK = new java.util.function.IntConsumer() {
        @Override public void accept(int code) { System.exit(code); }
    };
    public static volatile java.io.PrintStream OUT = System.out;

    private ApplicationContext ctx;
    private volatile boolean running;
    private static volatile boolean reflectionWarned;

    @Override public void setApplicationContext(ApplicationContext c) { this.ctx = c; }
    @Override public int getPhase() { return PHASE; }
    @Override public boolean isAutoStartup() { return true; }
    @Override public boolean isRunning() { return running; }
    @Override public void stop() { running = false; }

    @Override
    public void start() {
        running = true;
        Environment env = ctx.getEnvironment();
        String target = env.getProperty("bbtg.listener.target", "");
        String suffix = env.getProperty("bbtg.listener.group-suffix", "");
        List<Object> matched = new ArrayList<Object>();
        List<String> candidates = new ArrayList<String>();
        List<Object> all = containers();
        for (Object c : all) {
            candidates.add(describe(c));
            if (matches(c, target)) matched.add(c);               // @RetryableTopic 재시도 컨테이너도 같은 메서드 → 대상
        }
        List<Object> siblings = new ArrayList<Object>();
        for (Object c : all) {
            if (!matched.contains(c) && isRetrySibling(c, matched)) siblings.add(c);
        }
        matched.addAll(siblings);                                 // DLT 컨테이너는 기본/@DltHandler 메서드라 id(<주 id>-dlt)로 묶는다
        for (Object c : all) {
            if (!matched.contains(c)) invoke(c, "setAutoStartup", new Class<?>[]{boolean.class}, Boolean.FALSE);
        }
        if (matched.isEmpty()) { notFound(target, candidates); return; }
        for (Object m : matched) {
            if (!suffix.isEmpty()) applyKafkaGroupSuffix(m, suffix);
            forceEarliest(m);
        }
        watchReady(matched.get(0), target);                       // 1차(주) 컨테이너 = 등록 순서상 첫 매치
    }

    List<Object> containers() {
        List<Object> out = new ArrayList<Object>();
        for (String reg : REGISTRIES) {
            Class<?> rc = load(reg);
            if (rc == null) continue;
            for (String name : ctx.getBeanNamesForType(rc, false, false)) {
                Object list = invoke(ctx.getBean(name), "getListenerContainers", new Class<?>[0]);
                if (list instanceof Collection) {
                    for (Object c : (Collection<?>) list) if (!out.contains(c)) out.add(c);
                }
            }
        }
        for (String t : CONTAINER_TYPES) {
            Class<?> ct = load(t);
            if (ct == null) continue;
            for (String name : ctx.getBeanNamesForType(ct, false, false)) {
                Object b = ctx.getBean(name);
                if (!out.contains(b)) out.add(b);
            }
        }
        return out;
    }

    /** target 은 리스너 id 또는 "FQN#method". id 비교 → handler method 비교 순. */
    static boolean matches(Object container, String target) {
        Object id = invoke(container, "getListenerId", new Class<?>[0]);
        if (target.equals(id)) return true;
        Method m = handlerMethod(container);
        return m != null && target.equals(m.getDeclaringClass().getName() + "#" + m.getName());
    }

    /** spring-kafka 3.1.4 RetryTopicConfigurer: 재시도·DLT 엔드포인트 id = <주 id> + "-retry…" / "-dlt". DLT 컨테이너는 handler 가
     *  기본 로깅 DLT 핸들러나 @DltHandler 라 메서드 비교로는 잡히지 않으므로 매칭된 컨테이너의 id 파생형이면 함께 대상으로 본다. */
    static boolean isRetrySibling(Object container, List<Object> matched) {
        Object id = invoke(container, "getListenerId", new Class<?>[0]);
        if (id == null) return false;
        String s = String.valueOf(id);
        for (Object m : matched) {
            Object mid = invoke(m, "getListenerId", new Class<?>[0]);
            if (mid == null) continue;
            String base = String.valueOf(mid);
            if (s.equals(base + "-dlt") || s.startsWith(base + "-retry")) return true;
        }
        return false;
    }

    /** 리스너 어댑터에서 handler Method 를 찾는다. Filtering/Retrying 등 데코레이터는 delegate 필드로 벗긴다.
     *  Kafka 3.1.4: MessagingMessageListenerAdapter.handlerMethod(HandlerAdapter).invokerHandlerMethod(InvocableHandlerMethod).getMethod()
     *  Rabbit 3.1.4: MessagingMessageListenerAdapter.handlerAdapter(HandlerAdapter).invokerHandlerMethod.getMethod() — selftest 가 실제 jar 로 검증. */
    static Method handlerMethod(Object container) {
        Object listener = invoke(invoke(container, "getContainerProperties", new Class<?>[0]), "getMessageListener", new Class<?>[0]);
        if (listener == null) listener = invoke(container, "getMessageListener", new Class<?>[0]);
        for (int depth = 0; listener != null && depth < 6; depth++) {
            Object delegate = field(listener, "delegate");
            if (delegate != null && delegate != listener) { listener = delegate; continue; }
            Object adapter = field(listener, "handlerMethod");
            if (adapter == null) adapter = field(listener, "handlerAdapter");
            if (adapter == null) return null;
            Object direct = invoke(adapter, "getMethod", new Class<?>[0]);
            if (direct instanceof Method) return (Method) direct;
            Object invocable = field(adapter, "invokerHandlerMethod");
            Object viaInvocable = invoke(invocable, "getMethod", new Class<?>[0]);
            if (viaInvocable instanceof Method) return (Method) viaInvocable;
            listener = adapter;
        }
        return null;
    }

    static void applyKafkaGroupSuffix(Object container, String suffix) {
        Object props = invoke(container, "getContainerProperties", new Class<?>[0]);
        Object group = invoke(container, "getGroupId", new Class<?>[0]);
        if (props != null && group != null && !String.valueOf(group).endsWith(suffix))
            invoke(props, "setGroupId", new Class<?>[]{String.class}, group + suffix);
    }

    static void forceEarliest(Object container) {
        Object props = invoke(container, "getContainerProperties", new Class<?>[0]);
        Object kp = props == null ? null : invoke(props, "getKafkaConsumerProperties", new Class<?>[0]);
        if (kp instanceof Properties) ((Properties) kp).setProperty("auto.offset.reset", "earliest");
    }

    /** Kafka: getAssignedPartitions() 비지 않음. Rabbit Simple: getActiveConsumerCount() ≥ 1.
     *  Rabbit Direct(getActiveConsumerCount 없음): isRunning() 이 true 가 된 뒤 2초 안정화 후 assigned=1 로 본다. */
    void watchReady(final Object container, final String target) {
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                long deadline = System.currentTimeMillis() + 120_000L;
                long runningSince = -1;
                while (running && System.currentTimeMillis() < deadline) {
                    int n = 0;
                    Object parts = invoke(container, "getAssignedPartitions", new Class<?>[0]);
                    Object active = invoke(container, "getActiveConsumerCount", new Class<?>[0]);
                    if (parts instanceof Collection) n = ((Collection<?>) parts).size();
                    else if (active instanceof Integer) n = ((Integer) active).intValue();
                    else if (Boolean.TRUE.equals(invoke(container, "isRunning", new Class<?>[0]))) {
                        if (runningSince < 0) runningSince = System.currentTimeMillis();
                        if (System.currentTimeMillis() - runningSince >= 2000) n = 1;
                    }
                    if (n > 0) {
                        Object g = invoke(container, "getGroupId", new Class<?>[0]);
                        OUT.println("BBTG_LISTENER_READY target=" + target + " group=" + (g == null ? "-" : g) + " assigned=" + n);
                        return;
                    }
                    try { Thread.sleep(200); } catch (InterruptedException e) { return; }
                }
            }
        }, "bbtg-listener-ready");
        t.setDaemon(true);
        t.start();
    }

    void notFound(final String target, final List<String> candidates) {
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                try { Thread.sleep(Long.getLong("bbtg.listener.notfound-ms", 30_000L)); } catch (InterruptedException e) { return; }
                OUT.println("BBTG_LISTENER_READY target=" + target + " result=ERROR exception=ListenerNotFound candidates=" + candidates);
                EXIT_HOOK.accept(3);
            }
        }, "bbtg-listener-notfound");
        t.setDaemon(true);
        t.start();
    }

    static String describe(Object c) {
        Object id = invoke(c, "getListenerId", new Class<?>[0]);
        Method m = handlerMethod(c);
        return (id == null ? "?" : id) + (m == null ? "" : "(" + m.getDeclaringClass().getName() + "#" + m.getName() + ")");
    }

    static Class<?> load(String n) {
        try { return Class.forName(n); } catch (ClassNotFoundException e) { return null; }
    }

    static Object invoke(Object target, String name, Class<?>[] types, Object... args) {
        if (target == null) return null;
        Method m = findMethod(target.getClass(), name, types);
        if (m == null) return null;
        try {
            m.setAccessible(true);
            return m.invoke(target, args);
        } catch (ReflectiveOperationException | RuntimeException e) {
            warnOnce(name, e);
            return null;
        }
    }

    static void warnOnce(String name, Throwable e) {
        if (reflectionWarned) return;
        reflectionWarned = true;
        OUT.println("BBTG_LISTENER_WARN reflection " + name + " failed: " + e);
    }

    static Method findMethod(Class<?> c, String name, Class<?>[] types) {
        for (Class<?> k = c; k != null; k = k.getSuperclass()) {
            try { return k.getDeclaredMethod(name, types); } catch (NoSuchMethodException ignore) { }
        }
        for (Class<?> i : c.getInterfaces()) {
            try { return i.getMethod(name, types); } catch (NoSuchMethodException ignore) { }
        }
        return null;
    }

    static Object field(Object target, String name) {
        if (target == null) return null;
        for (Class<?> k = target.getClass(); k != null; k = k.getSuperclass()) {
            try {
                Field f = k.getDeclaredField(name);
                f.setAccessible(true);
                return f.get(target);
            } catch (NoSuchFieldException ignore) {
            } catch (IllegalAccessException | RuntimeException e) {
                warnOnce(name, e);
                return null;
            }
        }
        return null;
    }
}
