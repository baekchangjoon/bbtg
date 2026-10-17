package bbtg.selftest;

import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionSynchronizationManager;

/** selftest 호출 대상 빈: 실 스케줄(@Scheduled fixedDelay=100) 카운터와 직접 호출용 비-public 메서드. */
public class ScheduledTarget {
    static final AtomicInteger TICKS = new AtomicInteger();
    static final AtomicInteger WORK = new AtomicInteger();
    static volatile long workAt;

    /** 비-public @Scheduled — no-op 스케줄러가 차단해야 한다 (REQ-120a), 직접 호출은 허용 (REQ-121b). */
    @Scheduled(fixedDelay = 100)
    void tick() {
        TICKS.incrementAndGet();
    }

    void work() {
        WORK.incrementAndGet();
        workAt = System.currentTimeMillis();
    }

    void boom() {
        throw new IllegalStateException("boom");
    }

    static void reset() {
        TICKS.set(0);
        WORK.set(0);
        workAt = 0;
    }
}

/** 존재하지만 빈이 아닌 클래스 — NoSuchBeanDefinitionException 경로 (REQ-121e). */
class NotABean {
    void run() { }
}

/** @Transactional CGLIB 프록시 대상 (REQ-121a·f). */
class TxTarget {
    static final AtomicInteger TX_RUNS = new AtomicInteger();
    static final AtomicInteger RUNS = new AtomicInteger();
    static final AtomicInteger HIDDEN_RUNS = new AtomicInteger();
    static final AtomicInteger HIDDEN_TX = new AtomicInteger();

    @Transactional
    public void run() {
        RUNS.incrementAndGet();
        if (TransactionSynchronizationManager.isActualTransactionActive()) TX_RUNS.incrementAndGet();
    }

    @Transactional
    void hidden() {                                    // 비공개 — 프록시를 거치지 못하므로 대상 객체에 직접 (어드바이스 미실행)
        HIDDEN_RUNS.incrementAndGet();
        if (TransactionSynchronizationManager.isActualTransactionActive()) HIDDEN_TX.incrementAndGet();
    }

    static void reset() {
        TX_RUNS.set(0);
        RUNS.set(0);
        HIDDEN_RUNS.set(0);
        HIDDEN_TX.set(0);
    }
}

/** JDK 동적 프록시 대상 인터페이스 (REQ-121c·g). */
interface Greeter {
    String greet();
}

class GreeterImpl implements Greeter {
    static final AtomicInteger GREETS = new AtomicInteger();
    static final AtomicInteger SECRETS = new AtomicInteger();

    @Override
    public String greet() {
        GREETS.incrementAndGet();
        return "hi";
    }

    public void secret() {                            // 인터페이스에 없는 메서드 — JDK 프록시로는 호출 불가
        SECRETS.incrementAndGet();
    }
}
