package bbtg.selftest;

import com.github.kagkarlsson.scheduler.Scheduler;
import com.github.kagkarlsson.scheduler.task.Task;
import com.github.kagkarlsson.scheduler.task.TaskInstance;
import io.bbtg.override.BbtgOverrideConfig;
import io.bbtg.override.DbJobInvokeRunner;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.boot.Banner;
import org.springframework.boot.SpringApplication;
import org.springframework.context.ConfigurableApplicationContext;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

/** DbJobInvokeRunner selftest 하니스: 스텁 db-scheduler 빈 + 2차 BbtgOverrideConfig(block-only) + 러너를 spring.main.sources 로 적재한 최소 Boot 컨텍스트를 띄운다.
 *  stub.mode(Scheduler 스텁 참고)·stub.mapper=bean(ObjectMapper 빈 등록) 시스템 프로퍼티로 시나리오를 고른다.
 *  종료 코드는 System.exit 대신 EXIT_HOOK 으로 캡처해 "R exit=<n>" 으로, 스텁 호출 기록은 "R log=<…>" 로 찍는다. 러너의 BBTG_INVOKE 줄은 그대로 stdout 에 나온다. */
public class DbJobRunnerHarness {
    /** Jackson 으로 바인딩되는 SUT 고유 데이터 클래스 흉내 (Serializable 이지만 Jackson 은 getter/setter 로 읽는다). */
    public static class MailData implements java.io.Serializable {
        private String mailId;

        public String getMailId() { return mailId; }

        public void setMailId(String mailId) { this.mailId = mailId; }

        @Override public String toString() { return "MailData[mailId=" + mailId + "]"; }
    }

    static final class NamedTask implements Task<MailData> {
        private final String name;

        NamedTask(String name) { this.name = name; }

        @Override public String getName() { return name; }

        @Override public Class<MailData> getDataClass() { return MailData.class; }

        @Override public TaskInstance<MailData> instance(String id) { return new TaskInstance<>(name, id, null); }

        @Override public TaskInstance<MailData> instance(String id, MailData data) { return new TaskInstance<>(name, id, data); }
    }

    @Configuration
    static class StubApp {
        @Bean
        Scheduler scheduler() { return new Scheduler(); }

        @Bean
        Task<MailData> heartbeatTask() { return new NamedTask("heartbeat"); }

        @Bean
        Task<MailData> targetTask() { return new NamedTask("no-task".equals(System.getProperty("stub.mode")) ? "unrelated-task" : "send-mail"); }
    }

    /** ObjectMapper 를 직접 참조하므로 stub.mapper=bean 일 때만 적재한다 (no-jackson 시나리오에서 클래스 로딩이 일어나지 않게). */
    @Configuration
    static class MapperApp {
        @Bean
        com.fasterxml.jackson.databind.ObjectMapper objectMapper() { return new com.fasterxml.jackson.databind.ObjectMapper(); }
    }

    public static void main(String[] args) {
        AtomicInteger exit = new AtomicInteger(-1);
        BbtgOverrideConfig.EXIT_HOOK = exit::set;
        DbJobInvokeRunner.EXIT_HOOK = exit::set;
        List<Class<?>> sources = new ArrayList<>(List.of(StubApp.class));
        if ("bean".equals(System.getProperty("stub.mapper"))) sources.add(MapperApp.class);
        SpringApplication app = new SpringApplication(sources.toArray(new Class<?>[0]));
        app.setBannerMode(Banner.Mode.OFF);
        app.setLogStartupInfo(false);
        List<String> all = new ArrayList<>(List.of("--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.DbJobInvokeRunner",
                "--bbtg.invoke.mode=block-only", "--spring.main.web-application-type=none", "--logging.level.root=WARN"));
        all.addAll(Arrays.asList(args));
        ConfigurableApplicationContext ctx = null;
        try {
            ctx = app.run(all.toArray(new String[0]));
        } catch (RuntimeException e) {
            System.out.println("R bootError=" + e.getClass().getName());
        }
        System.out.println("R exit=" + exit.get());
        for (String entry : Scheduler.LOG) System.out.println("R log=" + entry);
        System.out.flush();
        System.exit(0);
    }
}
