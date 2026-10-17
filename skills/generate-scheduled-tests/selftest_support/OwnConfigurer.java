package bbtg.selftest.scan;

import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.SchedulingConfigurer;
import org.springframework.scheduling.concurrent.ConcurrentTaskScheduler;
import org.springframework.scheduling.config.ScheduledTaskRegistrar;

/** SUT 의 SchedulingConfigurer 흉내 (@Order 없음 = LOWEST_PRECEDENCE 동률) — 자기 스케줄러를 설정한다 (REQ-120c). */
@Configuration
public class OwnConfigurer implements SchedulingConfigurer {
    public static final AtomicInteger CALLS = new AtomicInteger();

    @Override
    public void configureTasks(ScheduledTaskRegistrar registrar) {
        CALLS.incrementAndGet();
        registrar.setScheduler(new ConcurrentTaskScheduler(Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "sut-own-scheduler");
            t.setDaemon(true);
            return t;
        })));
    }
}
