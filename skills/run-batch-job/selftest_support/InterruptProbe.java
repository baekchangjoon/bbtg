import java.time.Duration;
import java.util.List;

/** launch 대기 중 인터럽트 → finally 에서 destroyForcibly + docker rm -f 가 실행되는지 확인 (C2). */
public class InterruptProbe {
    public static void main(String[] a) throws Exception {
        Throwable[] seen = new Throwable[1];
        Thread t = new Thread(() -> {
            try {
                BatchLauncher.launch("T3", List.of("x"), Duration.ofSeconds(60));
            } catch (Throwable e) {
                seen[0] = e;
            }
        });
        t.start();
        Thread.sleep(1500);
        t.interrupt();
        t.join(20_000);
        System.out.println("ALIVE=" + t.isAlive());
        System.out.println("THROWN=" + (seen[0] == null ? "none" : seen[0].getClass().getSimpleName()));
    }
}
