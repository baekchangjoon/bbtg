package bbtg.selftest;

import java.time.Duration;
import java.util.Map;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.config.BeanFactoryPostProcessor;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Lazy;
import org.springframework.context.annotation.Primary;
import org.springframework.context.annotation.Scope;
import org.springframework.scheduling.annotation.Async;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;
import org.springframework.web.context.annotation.RequestScope;

/** findBean 부작용 회귀: @Lazy·prototype·@RequestScope 빈은 대상이 아니면 생성되면 안 된다 (Fix round 1 Critical). */
@Configuration
class SideEffectBeans {
    static final AtomicInteger LAZY = new AtomicInteger(), PROTO = new AtomicInteger(), REQ = new AtomicInteger();

    static class LazyThing { LazyThing() { LAZY.incrementAndGet(); } }

    static class ProtoThing { ProtoThing() { PROTO.incrementAndGet(); } }

    static class RequestThing { RequestThing() { REQ.incrementAndGet(); } }

    @Bean @Lazy
    LazyThing lazyThing() { return new LazyThing(); }

    @Bean @Scope("prototype")
    ProtoThing protoThing() { return new ProtoThing(); }

    @Bean @RequestScope
    RequestThing requestThing() { return new RequestThing(); }

    /** 웹 컨텍스트처럼 request 스코프를 등록 — 요청 밖 접근은 ScopeNotActiveException. */
    @Bean
    static BeanFactoryPostProcessor requestScopeRegistrar() {
        return bf -> bf.registerScope("request", new org.springframework.web.context.request.RequestScope());
    }

    static void reset() { LAZY.set(0); PROTO.set(0); REQ.set(0); }
}

/** 같은 타입 빈 2개 (primary 없음 → 오류, primary 있음 → primary). */
class DupTarget {
    static final Map<String, AtomicInteger> HITS = new ConcurrentHashMap<>();
    private final String name;

    DupTarget(String name) { this.name = name; }

    void hit() { HITS.computeIfAbsent(name, k -> new AtomicInteger()).incrementAndGet(); }
}

@Configuration
class DupBeans {
    @Bean DupTarget dupA() { return new DupTarget("a"); }

    @Bean DupTarget dupB() { return new DupTarget("b"); }
}

@Configuration
class DupPrimaryBeans {
    @Bean DupTarget dupA() { return new DupTarget("a"); }

    @Bean @Primary DupTarget dupB() { return new DupTarget("b"); }
}

/** 인터페이스 기반 @Async 빈 → AsyncAnnotationBeanPostProcessor 가 JDK 프록시를 만든다 (원본 메서드 기준 @Async 판정 회귀). */
interface AsyncIface {
    void send() throws InterruptedException;
}

class AsyncIfaceImpl implements AsyncIface {
    static final AtomicInteger DONE = new AtomicInteger();

    @Async
    @Override
    public void send() throws InterruptedException {
        Thread.sleep(500);
        DONE.incrementAndGet();
    }
}

@Configuration
class AsyncIfaceConfig {
    @Bean AsyncIface asyncIface() { return new AsyncIfaceImpl(); }
}

/** ThreadPoolTaskScheduler 에 주기 작업이 상주 — 드레인이 주기 작업을 무시해야 한다. */
@Configuration
class PeriodicConfig {
    @Bean
    InitializingBean periodicStarter(ObjectProvider<ThreadPoolTaskScheduler> scheduler) {
        return () -> scheduler.getObject().scheduleAtFixedRate(() -> { }, Duration.ofMillis(50));
    }
}
