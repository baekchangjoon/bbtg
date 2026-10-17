package bbtg.selftest;

import io.bbtg.override.BbtgOverrideConfig;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import org.aopalliance.intercept.MethodInterceptor;
import org.springframework.aop.framework.ProxyFactory;
import org.springframework.boot.Banner;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.SpringBootConfiguration;
import org.springframework.boot.autoconfigure.EnableAutoConfiguration;
import org.springframework.boot.context.event.ApplicationStartedEvent;
import org.springframework.context.ApplicationListener;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.ComponentScan;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.Import;
import org.springframework.scheduling.TaskScheduler;
import org.springframework.scheduling.annotation.EnableAsync;
import org.springframework.scheduling.annotation.EnableScheduling;
import org.springframework.scheduling.concurrent.ThreadPoolTaskScheduler;

/** selftest 최소 Boot 앱: SpringApplication.run 으로 띄워 spring.main.sources 적재·SchedulingConfigurer 순서·ApplicationReadyEvent 경로를 실제로 검증한다.
 *  main(scenario…) 은 시나리오마다 "=== <name>" 머리줄과 "R <key>=<value>" 결과 줄을 찍는다 (Python selftest 가 파싱). */
@SpringBootConfiguration
@EnableAutoConfiguration(excludeName = {
        "org.springframework.boot.autoconfigure.quartz.QuartzAutoConfiguration",
        "org.mybatis.spring.boot.autoconfigure.MybatisAutoConfiguration",
        "org.mybatis.spring.boot.autoconfigure.MybatisLanguageDriverAutoConfiguration"})
@EnableScheduling
@EnableAsync
@Import({ScheduledTarget.class, TxTarget.class, AsyncTarget.class, MinimalApp.GreeterConfig.Holder.class})
public class MinimalApp {
    static final AtomicInteger EXIT = new AtomicInteger(-1);
    static volatile long startedAt;

    /** JDK 동적 프록시(인터페이스 기반) 빈 + 어드바이스 카운터. member class 로 자동 등록되지 않게 Holder 를 통해 import. */
    static final class GreeterConfig {
        static final AtomicInteger ADVICE = new AtomicInteger();

        @Configuration
        static class Holder {
            @Bean
            Greeter greeter() {
                ProxyFactory pf = new ProxyFactory(new GreeterImpl());
                pf.addAdvice((MethodInterceptor) inv -> {
                    ADVICE.incrementAndGet();
                    return inv.proceed();
                });
                return (Greeter) pf.getProxy();
            }
        }
    }

    static ConfigurableApplicationContext boot(String name, List<Class<?>> extra, String... args) {
        List<Class<?>> sources = new ArrayList<>();
        sources.add(MinimalApp.class);
        sources.addAll(extra);
        SpringApplication app = new SpringApplication(sources.toArray(new Class<?>[0]));
        app.setBannerMode(Banner.Mode.OFF);
        app.setLogStartupInfo(false);
        app.addListeners(new ApplicationListener<ApplicationStartedEvent>() {
            @Override public void onApplicationEvent(ApplicationStartedEvent e) { startedAt = System.currentTimeMillis(); }
        });
        List<String> a = new ArrayList<>(List.of("--spring.main.sources=io.bbtg.override.BbtgOverrideConfig", "--spring.main.web-application-type=none",
                "--logging.level.root=WARN", "--spring.application.name=" + name, "--spring.datasource.generate-unique-name=true"));
        a.addAll(Arrays.asList(args));
        return app.run(a.toArray(new String[0]));
    }

    static void reset() {
        EXIT.set(-1);
        startedAt = 0;
        ScheduledTarget.reset();
        TxTarget.reset();
        AsyncTarget.reset();
        GreeterImpl.GREETS.set(0);
        GreeterImpl.SECRETS.set(0);
        GreeterConfig.ADVICE.set(0);
    }

    static void header(String name) {
        reset();
        System.out.println("=== " + name);
        System.out.flush();
    }

    static void r(String key, Object value) {
        System.out.println("R " + key + "=" + value);
        System.out.flush();
    }

    static void closeQuietly(ConfigurableApplicationContext ctx) {
        if (ctx != null && ctx.isActive()) ctx.close();
    }

    /** exit=true 로 호출하고 EXIT_HOOK 이 캡처한 코드를 기록한다. */
    static void invoke(String name, String target, List<Class<?>> extra, String... more) {
        header(name);
        List<String> a = new ArrayList<>(List.of("--bbtg.invoke.target=" + target, "--bbtg.invoke.exit=true"));
        a.addAll(Arrays.asList(more));
        ConfigurableApplicationContext ctx = boot(name, extra, a.toArray(new String[0]));
        r("exit", EXIT.get());
        r("closed", !ctx.isActive());
        closeQuietly(ctx);
    }

    public static void main(String[] args) throws Exception {
        BbtgOverrideConfig.EXIT_HOOK = EXIT::set;                       // System.exit 대신 코드만 캡처 (부록 B.7)
        List<String> want = Arrays.asList(args);
        boolean all = want.contains("all");

        if (all || want.contains("noop")) {                             // REQ-120a, REQ-166c
            header("noop");
            ConfigurableApplicationContext ctx = boot("noop", List.of(), "--bbtg.invoke.target=none", "--bbtg.invoke.exit=false");
            Thread.sleep(3_000);
            r("ticks", ScheduledTarget.TICKS.get());
            r("active", ctx.isActive());
            r("exit", EXIT.get());
            closeQuietly(ctx);
        }
        if (all || want.contains("ownScheduler")) {                     // REQ-120b
            header("ownScheduler");
            ConfigurableApplicationContext ctx = boot("ownScheduler", List.of(OwnSchedulerConfig.class), "--bbtg.invoke.target=none", "--bbtg.invoke.exit=false");
            Thread.sleep(1_500);
            r("schedulers", ctx.getBeansOfType(TaskScheduler.class).size());
            r("ownSchedulerBean", ctx.containsBean("ownTaskScheduler"));
            r("ticks", ScheduledTarget.TICKS.get());
            closeQuietly(ctx);
        }
        if (all || want.contains("ownConfigurer")) {                    // REQ-120c: 스캔된 SUT SchedulingConfigurer 가 자기 스케줄러를 설정
            header("ownConfigurer");
            ConfigurableApplicationContext ctx = boot("ownConfigurer", List.of(ScanApp.class), "--bbtg.invoke.target=none", "--bbtg.invoke.exit=false");
            Thread.sleep(1_500);
            r("configurerCalls", bbtg.selftest.scan.OwnConfigurer.CALLS.get());
            r("ticks", ScheduledTarget.TICKS.get());
            closeQuietly(ctx);
        }
        if (all || want.contains("tick")) {                             // REQ-121b, REQ-122a, REQ-166a
            invoke("tick", "bbtg.selftest.ScheduledTarget#tick", List.of());
            r("ticks", ScheduledTarget.TICKS.get());
        }
        if (all || want.contains("tx")) {                               // REQ-121a
            invoke("tx", "bbtg.selftest.TxTarget#run", List.of());
            r("runs", TxTarget.RUNS.get());
            r("txRuns", TxTarget.TX_RUNS.get());
        }
        if (all || want.contains("jdkProxy")) {                         // REQ-121c
            invoke("jdkProxy", "bbtg.selftest.GreeterImpl#greet", List.of());
            r("greets", GreeterImpl.GREETS.get());
            r("advice", GreeterConfig.ADVICE.get());
        }
        if (all || want.contains("delay")) {                            // REQ-121d
            invoke("delay", "bbtg.selftest.ScheduledTarget#work", List.of(), "--bbtg.invoke.delay-ms=500");
            r("work", ScheduledTarget.WORK.get());
            r("delayMs", ScheduledTarget.workAt - startedAt);
        }
        if (all || want.contains("noBean")) {                           // REQ-121e, REQ-166b
            invoke("noBean", "bbtg.selftest.NotABean#run", List.of());
        }
        if (all || want.contains("noClass")) {                          // 오타 FQN — ClassNotFoundException 그대로
            invoke("noClass", "bbtg.selftest.NoSuchClass#run", List.of());
        }
        if (all || want.contains("cglibHidden")) {                      // REQ-121f
            invoke("cglibHidden", "bbtg.selftest.TxTarget#hidden", List.of());
            r("hiddenRuns", TxTarget.HIDDEN_RUNS.get());
            r("hiddenTx", TxTarget.HIDDEN_TX.get());
        }
        if (all || want.contains("jdkHidden")) {                        // REQ-121g
            invoke("jdkHidden", "bbtg.selftest.GreeterImpl#secret", List.of());
            r("secrets", GreeterImpl.SECRETS.get());
        }
        if (all || want.contains("boom")) {                             // REQ-122b
            invoke("boom", "bbtg.selftest.ScheduledTarget#boom", List.of());
        }
        if (all || want.contains("async")) {                            // REQ-123a, REQ-122c
            invoke("async", "bbtg.selftest.AsyncTarget#send", List.of());
            r("inserted", AsyncTarget.INSERTED.get());
        }
        if (all || want.contains("asyncTimeout")) {                     // REQ-123b
            invoke("asyncTimeout", "bbtg.selftest.AsyncTarget#slow", List.of(), "--bbtg.invoke.timeout-ms=1000");
        }
        if (all || want.contains("asyncChain")) {                       // REQ-123c
            invoke("asyncChain", "bbtg.selftest.AsyncTarget#chain", List.of());
            r("chained", AsyncTarget.CHAINED.get());
        }
        if (all || want.contains("asyncFuture")) {                      // REQ-123d
            invoke("asyncFuture", "bbtg.selftest.AsyncTarget#future", List.of());
            r("futures", AsyncTarget.FUTURES.get());
        }
        if (want.contains("quartzMissing")) {                           // 부록 B.7: QuartzTriggerRunner 없는 override → QuartzNotOnClasspath
            header("quartzMissing");
            ConfigurableApplicationContext ctx = boot("quartzMissing", List.of(), "--bbtg.quartz.trigger=grp.job", "--bbtg.invoke.exit=true");
            r("exit", EXIT.get());
            closeQuietly(ctx);
        }
        System.out.println("=== END");
        System.exit(0);                                                 // 비데몬 스레드가 남아도 JVM 을 끝낸다
    }
}

/** SUT 자체 TaskScheduler 빈 (REQ-120b). */
@Configuration
class OwnSchedulerConfig {
    @Bean
    ThreadPoolTaskScheduler ownTaskScheduler() {
        ThreadPoolTaskScheduler s = new ThreadPoolTaskScheduler();
        s.setPoolSize(2);
        s.setThreadNamePrefix("own-sched-");
        return s;
    }
}

/** SUT 의 SchedulingConfigurer 를 컴포넌트 스캔으로 적재 — 실제 SUT 처럼 오버라이드보다 늦게 등록된다 (REQ-120c). */
@Configuration
@ComponentScan("bbtg.selftest.scan")
class ScanApp {
}
