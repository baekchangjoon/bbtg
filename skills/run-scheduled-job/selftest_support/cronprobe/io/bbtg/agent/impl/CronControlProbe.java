package io.bbtg.agent.impl;

import bbtgprobe.ProbeSite;
import it.sauronsoftware.cron4j.Scheduler;
import it.sauronsoftware.cron4j.Task;
import it.sauronsoftware.cron4j.TaskExecutionContext;
import java.util.Properties;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * cron4j schedule/start 교차를 결정적으로 재현하는 probe(agent 없이 같은 JVM 에서 CronControl 에 이벤트를 순서대로 주입, REQ-534b).
 * 세 순서: schedule→start, start→schedule, start 의 drain 이 빈 대기열을 본 직후 다른 스레드의 schedule(잃어버린 깨움 창).
 * 출력 `RESULT <order>=<launch 횟수>`. 인자: ProbeSite 사이트 줄 번호.
 */
public final class CronControlProbe {
    private CronControlProbe() {
    }

    static final String PATTERN = "0 0 1 1 *";

    static CronControl control(int line) {
        Properties props = new Properties();
        props.setProperty("version", "2");
        props.setProperty("site.1.id", "cron4j:ProbeSite#schedule:" + line);
        props.setProperty("site.1.class", "bbtgprobe.ProbeSite");
        props.setProperty("site.1.method", "schedule");
        props.setProperty("site.1.line", String.valueOf(line));
        props.setProperty("site.1.action", "cron4j_fire");
        props.setProperty("site.1.expr", PATTERN);
        props.setProperty("site.1.period_ms", "");
        return new CronControl(AgentConfig.parse(props).sites);
    }

    static Task counting(AtomicInteger count) {
        return new Task() {
            @Override
            public void execute(TaskExecutionContext context) {
                count.incrementAndGet();
            }
        };
    }

    static int settle(AtomicInteger count) throws InterruptedException {
        long end = System.currentTimeMillis() + 2000;
        while (count.get() < 1 && System.currentTimeMillis() < end) {
            Thread.sleep(5);
        }
        Thread.sleep(200);
        return count.get();
    }

    static int run(int line, String order) throws Exception {
        CronControl control = control(line);
        Scheduler scheduler = new Scheduler();
        scheduler.start();                                   // 실제 launch 가 가능하도록(agent 없음 — CronControl 의 started 와는 별개)
        AtomicInteger count = new AtomicInteger();
        Task task = counting(count);
        Object[] start = {"c4j-start", scheduler};
        try {
            switch (order) {
                case "schedule_then_start":
                    ProbeSite.schedule(control, scheduler, PATTERN, task);
                    control.apply(start);
                    break;
                case "start_then_schedule":
                    control.apply(start);
                    ProbeSite.schedule(control, scheduler, PATTERN, task);
                    break;
                case "schedule_inside_start":
                    AtomicBoolean once = new AtomicBoolean();
                    CronControl.testDrainEmptyHook = () -> {
                        if (!once.compareAndSet(false, true)) {
                            return;
                        }
                        Thread other = new Thread(() -> ProbeSite.schedule(control, scheduler, PATTERN, task));
                        other.start();
                        try {
                            other.join();
                        } catch (InterruptedException e) {
                            Thread.currentThread().interrupt();
                        }
                    };
                    control.apply(start);
                    break;
                default:
                    throw new IllegalArgumentException(order);
            }
            return settle(count);
        } finally {
            CronControl.testDrainEmptyHook = null;
            scheduler.stop();
        }
    }

    public static void main(String[] args) throws Exception {
        int line = Integer.parseInt(args[0]);
        for (String order : new String[]{"schedule_then_start", "start_then_schedule", "schedule_inside_start"}) {
            System.out.println("RESULT " + order + "=" + run(line, order));
        }
        System.out.flush();
        System.exit(0);
    }
}
