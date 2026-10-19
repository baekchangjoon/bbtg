package bbtg.selftest;

import java.util.Arrays;
import java.util.TreeSet;
import org.springframework.boot.Banner;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.event.ApplicationStartedEvent;
import org.springframework.context.annotation.Configuration;

/** 최소 Boot 컨텍스트를 args 그대로 띄워 io.bbtg.override 패키지 클래스의 빈 이름을 정렬해 "BEAN <name>" 으로 찍는다 (REQ-341h, 사전 점검 #23).
 *  ApplicationStartedEvent(refresh 직후, READY 이전)에서 찍으므로 DbJobInvokeRunner 의 READY 동작과 무관하다. 종료 훅은 있으면 무력화한다. */
public class BeansProbe {
    @Configuration
    static class App {
    }

    public static void main(String[] args) throws Exception {
        for (String hook : new String[] {"io.bbtg.override.BbtgOverrideConfig", "io.bbtg.override.DbJobInvokeRunner"}) {
            try {
                Class.forName(hook).getField("EXIT_HOOK").set(null, (java.util.function.IntConsumer) code -> { });
            } catch (ClassNotFoundException ignored) {
                // 해당 클래스가 sources 에 없으면 건너뜀
            }
        }
        SpringApplication app = new SpringApplication(App.class);
        app.setBannerMode(Banner.Mode.OFF);
        app.setLogStartupInfo(false);
        app.addListeners((org.springframework.context.ApplicationListener<ApplicationStartedEvent>) e -> {
            var ctx = e.getApplicationContext();
            TreeSet<String> names = new TreeSet<>();
            for (String name : ctx.getBeanDefinitionNames()) {
                Class<?> type = ctx.getType(name);
                if (type != null && type.getPackageName().equals("io.bbtg.override")) names.add(name);
            }
            names.forEach(n -> System.out.println("BEAN " + n));
            System.out.flush();
        });
        String[] all = Arrays.copyOf(args, args.length + 3);
        all[args.length] = "--spring.main.web-application-type=none";
        all[args.length + 1] = "--logging.level.root=WARN";
        all[args.length + 2] = "--spring.main.banner-mode=off";
        app.run(all).close();
        System.exit(0);
    }
}
