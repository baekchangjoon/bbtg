package io.bbtg.override;

import java.time.*;
import java.util.concurrent.*;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.Trigger;

/** 어떤 작업도 실행하지 않는 TaskScheduler — ScheduledTaskRegistrar.setScheduler 로만 주입(빈 등록 금지). */
public final class NoopTaskScheduler implements TaskScheduler {
    private static final class Never<V> implements ScheduledFuture<V> {
        public long getDelay(TimeUnit u) { return Long.MAX_VALUE; } public int compareTo(Delayed o) { return 0; }
        public boolean cancel(boolean b) { return true; } public boolean isCancelled() { return true; } public boolean isDone() { return false; }
        public V get() { throw new CancellationException("bbtg no-op scheduler"); } public V get(long t, TimeUnit u) { throw new CancellationException("bbtg no-op scheduler"); }
    }
    @Override public ScheduledFuture<?> schedule(Runnable task, Trigger trigger) { return new Never<>(); }
    @Override public ScheduledFuture<?> schedule(Runnable task, Instant startTime) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, Instant startTime, Duration period) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleAtFixedRate(Runnable task, Duration period) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, Instant startTime, Duration delay) { return new Never<>(); }
    @Override public ScheduledFuture<?> scheduleWithFixedDelay(Runnable task, Duration delay) { return new Never<>(); }
}
