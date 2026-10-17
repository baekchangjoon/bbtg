package bbtg.selftest;

import java.time.Instant;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Async;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

/** @Async 호출 대상 — 드레인 검증 (REQ-123). DB 쓰기는 임베디드 H2(JdbcTemplate). */
public class AsyncTarget implements InitializingBean {
    static final AtomicInteger INSERTED = new AtomicInteger();
    static final AtomicInteger CHAINED = new AtomicInteger();
    static final AtomicInteger FUTURES = new AtomicInteger();
    private final JdbcTemplate jdbc;
    private final ObjectProvider<ThreadPoolTaskScheduler> scheduler;

    public AsyncTarget(JdbcTemplate jdbc, ObjectProvider<ThreadPoolTaskScheduler> scheduler) {
        this.jdbc = jdbc;
        this.scheduler = scheduler;
    }

    @Override
    public void afterPropertiesSet() {
        jdbc.execute("CREATE TABLE IF NOT EXISTS ASYNC_LOG (ID INT)");
    }

    /** 500ms 뒤 DB INSERT (REQ-123a). */
    @Async
    public void send() throws InterruptedException {
        Thread.sleep(500);
        jdbc.update("INSERT INTO ASYNC_LOG (ID) VALUES (1)");
        if (jdbc.queryForObject("SELECT COUNT(*) FROM ASYNC_LOG", Integer.class) > 0) INSERTED.incrementAndGet();
    }

    /** timeout-ms 보다 긴 작업 (REQ-123b). */
    @Async
    public void slow() throws InterruptedException {
        Thread.sleep(3_000);
    }

    /** ThreadPoolTaskExecutor 에서 돌다가 ThreadPoolTaskScheduler 에 후속 작업을 맡긴다 — 두 실행기 모두 드레인돼야 한다 (REQ-123c). */
    @Async
    public void chain() throws InterruptedException {
        Thread.sleep(200);
        scheduler.getObject().schedule(() -> {
            try {
                Thread.sleep(200);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
            CHAINED.incrementAndGet();
        }, Instant.now().plusMillis(300));
    }

    /** Future 반환 @Async — Future.get 으로 대기 (REQ-123d). */
    @Async
    public CompletableFuture<String> future() throws InterruptedException {
        Thread.sleep(500);
        FUTURES.incrementAndGet();
        return CompletableFuture.completedFuture("done");
    }

    static void reset() {
        INSERTED.set(0);
        CHAINED.set(0);
        FUTURES.set(0);
    }
}
