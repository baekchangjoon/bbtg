import java.nio.file.Files;
import java.nio.file.Path;
import java.time.Duration;
import java.util.ArrayList;
import java.util.List;

/**
 * F2 메타 생성 게이트 (Task 18 + final review): 가짜 앱(meta_gate_app.py)은 시작 시각을 적고 0.6초 뒤 "메타 기록" 표식을 만든 뒤
 * 0.6초 더 돌고 끝난다. metaProbe 는 <dir>/<tid>.meta 존재로 판정한다(실제 구현은 BATCH_JOB_EXECUTION_PARAMS 조회).
 * args: <dir> [mode]
 *   (없음)       동시 launch 3개 → EXITS=a,b,c
 *   fail-probe   위와 같되 metaProbe 가 SQLException
 *   missing      첫 launch 는 없는 실행 파일(시작 실패) → 다른 스레드의 둘째 launch 가 막히지 않아야 한다 → MISSING=<first>;SECOND=<second>
 *   hangfirst    TG0(메타를 쓰지 않고 오래 돎, 시한 2초) 뒤 TG1(시한 30초) → GATE_TIMEOUT=<TG0 결과>;SECOND=<TG1 결과>
 *   bounded      TG0(메타 없이 오래 돎, 시한 6초)이 게이트를 쥔 동안 TG1(시한 1초) → BOUNDED=<TG1 결과>
 */
public class MetaGateProbe {
    public static void main(String[] a) throws Exception {
        Path dir = Path.of(a[0]);
        String mode = a.length > 1 ? a[1] : "";
        boolean failProbe = "fail-probe".equals(mode);
        BatchLauncher.metaProbe = tid -> {
            if (failProbe) throw new java.sql.SQLException("probe down");
            return Files.exists(dir.resolve(tid + ".meta"));
        };
        switch (mode) {
            case "missing": {
                String good = System.getProperty("test.batch.launch-argv");
                System.setProperty("test.batch.launch-argv", "[\"" + dir.resolve("no-such-binary") + "\"]");
                String first = outcome("TG0", Duration.ofSeconds(5));
                System.setProperty("test.batch.launch-argv", good);
                String[] second = new String[1];
                Thread t = new Thread(() -> second[0] = outcome("TG1", Duration.ofSeconds(5)));
                t.start();
                t.join(30_000);
                System.out.println("MISSING=" + first + ";SECOND=" + second[0]);
                return;
            }
            case "hangfirst":
            case "bounded": {
                long firstTimeout = "hangfirst".equals(mode) ? 2 : 6;
                long secondTimeout = "hangfirst".equals(mode) ? 30 : 1;
                String[] r = new String[2];
                Thread t0 = new Thread(() -> r[0] = outcome("TG0", Duration.ofSeconds(firstTimeout)));
                t0.start();
                Thread.sleep(300);
                Thread t1 = new Thread(() -> r[1] = outcome("TG1", Duration.ofSeconds(secondTimeout)));
                t1.start();
                t0.join(60_000);
                t1.join(60_000);
                System.out.println(("hangfirst".equals(mode) ? "GATE_TIMEOUT=" + r[0] + ";SECOND=" : "BOUNDED=") + r[1]);
                return;
            }
            default:
        }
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

    /** exit:<n> 또는 예외 단순명:메시지 첫 120자. */
    static String outcome(String tid, Duration timeout) {
        try {
            return "exit:" + BatchLauncher.launch(tid, List.of("job", "bbtg.tid=" + tid), timeout).exitCode();
        } catch (Throwable e) {
            String m = String.valueOf(e.getMessage());
            return e.getClass().getSimpleName() + ":" + m.substring(0, Math.min(120, m.length()));
        }
    }
}
