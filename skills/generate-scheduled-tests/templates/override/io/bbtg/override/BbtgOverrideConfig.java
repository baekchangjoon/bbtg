package io.bbtg.override;
// bbtg-support-version: 4d

import org.springframework.beans.factory.config.ConfigurableListableBeanFactory;
import org.springframework.beans.factory.support.BeanDefinitionRegistry;
import org.springframework.beans.factory.support.BeanDefinitionRegistryPostProcessor;
import org.springframework.beans.factory.support.RootBeanDefinition;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.event.ApplicationReadyEvent;
import org.springframework.context.ApplicationListener;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.core.env.Environment;
import org.springframework.scheduling.annotation.SchedulingConfigurer;
import org.springframework.scheduling.config.ScheduledTaskRegistrar;

/** bbtg 주입 오버라이드 (spec §2.3): 실 @Scheduled 를 no-op 스케줄러로 차단하고 READY 후 대상을 1회 호출해 결과 1줄을 찍고 종료한다.
 *  TaskScheduler 빈은 등록하지 않는다 (SUT 자체 TaskScheduler 와의 타입 비고유 충돌 방지). Quartz 는 리플렉션으로만 참조한다. */
@Configuration
@Order(Ordered.LOWEST_PRECEDENCE)
public class BbtgOverrideConfig implements SchedulingConfigurer, ApplicationListener<ApplicationReadyEvent> {

    /** selftest 가 System.exit 대신 코드만 캡처하도록 바꿀 수 있는 종료 훅 (부록 B.7). */
    public static volatile java.util.function.IntConsumer EXIT_HOOK = System::exit;

    /** bbtg.invoke.mode: invoke(기본, 2차 동작) | block-only (3b — 스케줄러 차단만, BBTG_INVOKE 라인·종료는 다른 빈(DbJobInvokeRunner)이 단독 소유). */
    @org.springframework.beans.factory.annotation.Value("${bbtg.invoke.mode:invoke}")
    String mode;

    static final String LAST_CONFIGURER_BEAN = "bbtgLastSchedulingConfigurer";

    @Override
    public void configureTasks(ScheduledTaskRegistrar registrar) {
        registrar.setScheduler(new NoopTaskScheduler());
    }

    /** @Order(LOWEST_PRECEDENCE) 만으로는 "마지막"이 보장되지 않는다 — @Order 가 없는 SUT SchedulingConfigurer 도 LOWEST_PRECEDENCE 로 동률이고,
     *  동률은 빈 정의 등록 순서(getBeansOfType)로 정렬되는데 spring.main.sources 로 적재된 이 클래스는 컴포넌트 스캔된 SUT 설정보다 먼저 등록된다.
     *  그래서 모든 설정 클래스 파싱(스캔·자동 구성 포함)이 끝난 뒤 실행되는 BeanDefinitionRegistryPostProcessor 로 no-op 설정자를 가장 늦게 등록한다 (REQ-120c). */
    @Bean
    static BeanDefinitionRegistryPostProcessor bbtgLastSchedulingConfigurerRegistrar() {
        return new BeanDefinitionRegistryPostProcessor() {
            @Override
            public void postProcessBeanDefinitionRegistry(BeanDefinitionRegistry registry) {
                if (!registry.containsBeanDefinition(LAST_CONFIGURER_BEAN))
                    registry.registerBeanDefinition(LAST_CONFIGURER_BEAN, new RootBeanDefinition(LastSchedulingConfigurer.class));
            }

            @Override
            public void postProcessBeanFactory(ConfigurableListableBeanFactory beanFactory) { }
        };
    }

    /** 동률 정렬에서 맨 뒤에 오는 no-op 설정자 — SUT 설정자가 setScheduler 를 불러도 마지막에 덮어쓴다. */
    @Order(Ordered.LOWEST_PRECEDENCE)
    public static final class LastSchedulingConfigurer implements SchedulingConfigurer {
        @Override
        public void configureTasks(ScheduledTaskRegistrar registrar) {
            registrar.setScheduler(new NoopTaskScheduler());
        }
    }

    @Override
    public void onApplicationEvent(ApplicationReadyEvent event) {
        if ("block-only".equals(mode)) return;                                              // 완료 라인·종료는 DbJobInvokeRunner 가 단독 소유
        ConfigurableApplicationContext ctx = event.getApplicationContext();
        Environment env = ctx.getEnvironment();
        String target = env.getProperty("bbtg.invoke.target", "");
        String quartz = env.getProperty("bbtg.quartz.trigger", "");
        boolean exit = Boolean.parseBoolean(env.getProperty("bbtg.invoke.exit", "true"));
        if (target.isEmpty() && quartz.isEmpty()) {
            if (exit) finish(ctx, InvokeRunner.Outcome.error("none", "InvalidTarget", "bbtg.invoke.target 과 bbtg.quartz.trigger 가 모두 비어 있음", 0), true);
            return;                                                                          // exit=false 면 수동 진단용으로 아무것도 하지 않는다
        }
        long delay, timeout, quartzTimeout;
        try {
            delay = Long.parseLong(env.getProperty("bbtg.invoke.delay-ms", "0").trim());
            timeout = Long.parseLong(env.getProperty("bbtg.invoke.timeout-ms", "60000").trim());
            quartzTimeout = Long.parseLong(env.getProperty("bbtg.quartz.timeout-ms", String.valueOf(timeout)).trim());
        } catch (NumberFormatException e) {
            finish(ctx, InvokeRunner.Outcome.error(quartz.isEmpty() ? target : "quartz:" + quartz, "InvalidTimeout", "delay-ms/timeout-ms 가 정수가 아님: " + e.getMessage(), 0), exit);
            return;
        }
        if (delay > 0) {
            try {
                Thread.sleep(delay);
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
            }
        }
        InvokeRunner.Outcome o;
        if (!quartz.isEmpty()) o = runQuartz(ctx, quartz, quartzTimeout);                    // 리플렉션 — Quartz 가 classpath 에 없으면 QuartzTriggerRunner 는 컴파일되지 않는다
        else if ("none".equals(target)) o = InvokeRunner.Outcome.ok("none", 0, false, 0);   // --probe-startup ①
        else o = InvokeRunner.run(ctx, target, timeout);
        finish(ctx, o, exit);
    }

    /** 결과 1줄 출력 후 exit=true 면 0(OK)/1(ERROR) 로 종료. */
    static void finish(ConfigurableApplicationContext ctx, InvokeRunner.Outcome o, boolean exit) {
        System.out.println(o.line());
        System.out.flush();
        if (exit) {
            int code = o.ok ? 0 : 1;
            EXIT_HOOK.accept(SpringApplication.exit(ctx, () -> code));
        }
    }

    static InvokeRunner.Outcome runQuartz(ConfigurableApplicationContext ctx, String jobKey, long timeoutMs) {
        try {
            Class<?> runner = Class.forName("io.bbtg.override.QuartzTriggerRunner");
            return (InvokeRunner.Outcome) runner.getMethod("run", ConfigurableApplicationContext.class, String.class, long.class).invoke(null, ctx, jobKey, timeoutMs);
        } catch (ClassNotFoundException | NoClassDefFoundError e) {
            return InvokeRunner.Outcome.error("quartz:" + jobKey, "QuartzNotOnClasspath", "override.jar 에 QuartzTriggerRunner 없음 — SUT classpath 에 Quartz 가 없다", 0);
        } catch (java.lang.reflect.InvocationTargetException e) {
            Throwable c = e.getCause() == null ? e : e.getCause();                              // 원인 FQN 보고
            return InvokeRunner.Outcome.error("quartz:" + jobKey, c.getClass().getName(), c.getMessage(), 0);
        } catch (ReflectiveOperationException e) {
            return InvokeRunner.Outcome.error("quartz:" + jobKey, e.getClass().getName(), String.valueOf(e.getCause() == null ? e : e.getCause()), 0);
        }
    }
}
