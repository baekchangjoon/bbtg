package bbtg.selftest;

import java.lang.reflect.Method;
import java.time.Duration;
import java.time.Instant;
import java.util.Date;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.concurrent.ScheduledFuture;
import java.util.concurrent.atomic.AtomicBoolean;
import org.springframework.core.SpringVersion;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.Trigger;

/** 4d REQ-586d: NoopTaskScheduler 를 TaskScheduler 인터페이스로 11개 메서드(Spring 6 Instant·Duration 6 + Spring 5.3 Date·long 5) 모두 호출 —
 *  결과가 Never(취소됨, 미완료)이고 작업이 실행되지 않음을 출력한다. 같은 소스를 Spring 5.3·6.1 classpath 양쪽에서 --release 8 로 컴파일한다. */
public final class NoopSchedulerProbe {
    private NoopSchedulerProbe() {}

    @SuppressWarnings("deprecation")
    public static void main(String[] args) throws Exception {
        TaskScheduler scheduler = new io.bbtg.override.NoopTaskScheduler();
        final AtomicBoolean ran = new AtomicBoolean(false);
        Runnable task = () -> ran.set(true);
        Trigger trigger = context -> null;
        Date date = new Date();
        Instant instant = Instant.now();
        Duration period = Duration.ofMillis(10);
        Map<String, ScheduledFuture<?>> futures = new LinkedHashMap<>();
        futures.put("schedule(Runnable,Trigger)", scheduler.schedule(task, trigger));
        futures.put("schedule(Runnable,Instant)", scheduler.schedule(task, instant));
        futures.put("scheduleAtFixedRate(Runnable,Instant,Duration)", scheduler.scheduleAtFixedRate(task, instant, period));
        futures.put("scheduleAtFixedRate(Runnable,Duration)", scheduler.scheduleAtFixedRate(task, period));
        futures.put("scheduleWithFixedDelay(Runnable,Instant,Duration)", scheduler.scheduleWithFixedDelay(task, instant, period));
        futures.put("scheduleWithFixedDelay(Runnable,Duration)", scheduler.scheduleWithFixedDelay(task, period));
        futures.put("schedule(Runnable,Date)", scheduler.schedule(task, date));
        futures.put("scheduleAtFixedRate(Runnable,Date,long)", scheduler.scheduleAtFixedRate(task, date, 10L));
        futures.put("scheduleAtFixedRate(Runnable,long)", scheduler.scheduleAtFixedRate(task, 10L));
        futures.put("scheduleWithFixedDelay(Runnable,Date,long)", scheduler.scheduleWithFixedDelay(task, date, 10L));
        futures.put("scheduleWithFixedDelay(Runnable,long)", scheduler.scheduleWithFixedDelay(task, 10L));
        Thread.sleep(200);
        for (Map.Entry<String, ScheduledFuture<?>> e : futures.entrySet()) {
            ScheduledFuture<?> f = e.getValue();
            System.out.println(e.getKey() + "=" + f.getClass().getSimpleName() + " cancelled=" + f.isCancelled() + " done=" + f.isDone());
        }
        int declared = 0;                                          // 기본 메서드 위임이 아니라 NoopTaskScheduler 가 11개를 직접 선언했는지
        for (Method m : io.bbtg.override.NoopTaskScheduler.class.getDeclaredMethods()) {
            if (m.getName().startsWith("schedule") && !m.isSynthetic() && !m.isBridge()) declared++;
        }
        System.out.println("declared=" + declared);
        System.out.println("ran=" + ran.get());
        System.out.println("spring=" + SpringVersion.getVersion());
    }
}
