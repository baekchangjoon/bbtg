import java.time.Duration;
import java.util.Map;

public class OneShotProbe {
    /** H2 로 TestSchema 를 만들고 BatchLauncher.launchPlainMain 을 1회 부른다 (4c Task 12). 인자: <tid> <entryStem> <timeoutSec>. */
    public static void main(String[] a) throws Exception {
        try (TestSchema s = TestSchema.create(a[0])) {
            BatchLauncher.Result r = BatchLauncher.launchPlainMain(a[0], a[1], s, Map.of(), Duration.ofSeconds(Long.parseLong(a[2])));
            System.out.println("EXIT=" + r.exitCode());
            System.out.println("SCHEMA=" + s.name());
            System.out.println("CONTAINER_URL=" + s.containerJdbcUrl());
            System.out.println("STDOUT_BEGIN");
            System.out.println(r.stdout());
            System.out.println("STDOUT_END");
        }
    }
}
