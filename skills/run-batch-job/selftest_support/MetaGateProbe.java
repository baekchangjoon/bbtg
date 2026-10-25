import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

/**
 * F2 메타 생성 게이트 (Task 18): 동시 launch 3개 — 가짜 앱(meta_gate_app.py)은 시작 시각을 적고 0.6초 뒤 "메타 기록" 표식을 만든 뒤
 * 0.6초 더 돌고 끝난다. 게이트가 켜지면 다음 앱의 시작은 앞 앱의 표식 뒤여야 한다(겹침 0). args: <dir> [fail-probe].
 * metaProbe 는 <dir>/<tid>.meta 존재로 판정한다(실제 구현은 BATCH_JOB_EXECUTION_PARAMS 조회).
 */
public class MetaGateProbe {
    public static void main(String[] a) throws Exception {
        Path dir = Path.of(a[0]);
        boolean failProbe = a.length > 1 && "fail-probe".equals(a[1]);
        BatchLauncher.metaProbe = tid -> {
            if (failProbe) throw new java.sql.SQLException("probe down");
            return Files.exists(dir.resolve(tid + ".meta"));
        };
        List<Thread> ts = new ArrayList<>();
        int[] exits = new int[3];
        for (int i = 0; i < 3; i++) {
            final int k = i;
            final String tid = "TG" + i;
            Thread t = new Thread(() -> {
                try {
                    exits[k] = BatchLauncher.launch(tid, List.of("job", "bbtg.tid=" + tid), Duration.ofSeconds(60)).exitCode();
                } catch (Throwable e) {
                    exits[k] = -99;
                    e.printStackTrace();
                }
            });
            ts.add(t);
            t.start();
        }
        for (Thread t : ts) t.join(60_000);
        System.out.println("EXITS=" + exits[0] + "," + exits[1] + "," + exits[2]);
    }
}
