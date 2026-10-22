import java.time.Instant;
import java.util.List;

/** BatchLauncher.markLeak 재현 (4a 후속 15): unknown = 기록 없는 tid, known = 같은 JVM 에서 실행 기록을 쓴 뒤 markLeak. */
public class LeakProbe {
    public static void main(String[] args) throws Exception {
        if ("known".equals(args[0])) BatchLauncher.writeRunRecord(args[1], List.of("x=1"), 0, Instant.now(), Instant.now(), "", "EXITED");
        BatchLauncher.markLeak(args[1]);
    }
}
