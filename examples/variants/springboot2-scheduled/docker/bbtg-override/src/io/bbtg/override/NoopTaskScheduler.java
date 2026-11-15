package io.bbtg.override;
// bbtg-support-version: 4d

import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.concurrent.CancellationException;
import java.util.concurrent.Delayed;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.TimeUnit;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.Trigger;

/** 어떤 작업도 실행하지 않는 TaskScheduler — ScheduledTaskRegistrar.setScheduler 로만 주입(빈 등록 금지).
 *  Spring 5.3(Date·long 추상) 과 Spring 6(Instant·Duration 추상) 양쪽에서 컴파일되도록 두 시그니처 묶음을 모두 구현한다(4d, Java 8).
 *  양쪽에 공통으로 있는 추상 메서드 schedule(Runnable, Trigger) 에만 @Override 를 붙인다 — 한쪽에만 있는 메서드에 붙이면 다른 쪽에서 컴파일되지 않는다. */
public final class NoopTaskScheduler implements TaskScheduler {
    private static final class Never<V> implements ScheduledFuture<V> {
        public long getDelay(TimeUnit u) { return Long.MAX_VALUE; } public int compareTo(Delayed o) { return 0; }
        public boolean cancel(boolean b) { return true; } public boolean isCancelled() { return true; } public boolean isDone() { return false; }
        public V get() { throw new CancellationException("bbtg no-op scheduler"); } public V get(long t, TimeUnit u) { throw new CancellationException("bbtg no-op scheduler"); }
    }
    @Override public ScheduledFuture<?> schedule(Runnable task, Trigger trigger) { return new Never<>(); }
    // Spring 6 추상 (Spring 5.3 에서는 기본 메서드)
    public ScheduledFuture<?> schedule(Runnable task, Instant startTime) { return new Never<>(); }
    public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, Instant startTime, Duration period) { return new Never<>(); }
    public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, Duration period) { return new Never<>(); }
    public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, Instant startTime, Duration delay) { return new Never<>(); }
    public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, Duration delay) { return new Never<>(); }
    // Spring 5.3 추상 (Spring 6 에서는 deprecated 기본 메서드)
    public ScheduledFuture<?> schedule(Runnable task, Date startTime) { return new Never<>(); }
    public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, Date startTime, long period) { return new Never<>(); }
    public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, long period) { return new Never<>(); }
    public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, Date startTime, long delay) { return new Never<>(); }
    public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, long delay) { return new Never<>(); }
}
