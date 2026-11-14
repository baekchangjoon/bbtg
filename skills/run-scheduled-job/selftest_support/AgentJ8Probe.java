import java.time.LocalTime;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/**
 * 4d Task 11 (REQ-588b): bbtg agent 를 JDK 8 JVM 에 붙였을 때 premain·사이트 일치(스택 프레임)·시계 치환이 동작하는지 본다.
 * selftest 가 `--release 8` 로 컴파일해 BBTG_JDK8_HOME/bin/java 와 JDK 17 java 로 같은 바이트코드를 돌린다.
 * 사이트 줄은 `// SITE:fire` 표식으로 selftest 가 계산한다. 출력은 `RESULT k=v`.
 */
public final class AgentJ8Probe {
    private AgentJ8Probe() {
    }

    public static void main(String[] args) throws Exception {
        System.out.println("RESULT java=" + System.getProperty("java.specification.version"));
        ScheduledExecutorService executor = Executors.newSingleThreadScheduledExecutor();
        final CountDownLatch ran = new CountDownLatch(1);
        Runnable task = new Runnable() {
            @Override
            public void run() {
                ran.countDown();
            }
        };
        executor.schedule(task, 1, TimeUnit.DAYS); // SITE:fire
        System.out.println("RESULT fired=" + ran.await(10, TimeUnit.SECONDS));
        LocalTime now = LocalTime.now();
        System.out.println("RESULT lt=" + now);
        executor.shutdownNow();
    }
}
