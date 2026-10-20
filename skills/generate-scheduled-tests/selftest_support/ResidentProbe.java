package bbtg.selftest;

import java.nio.file.Path;
import java.time.Duration;
import java.time.Instant;
import java.util.List;

/** ScheduledLauncher.startResident/awaitEffect 를 가짜 docker + H2 로 검증하는 자식 JVM 진입점.
 *  ResidentProbe <observed|exited|timeout|awaitdb> <batch-map.json> — 결과 "R <key>=<value>". */
public class ResidentProbe {
    static void r(String key, Object value) { System.out.println("R " + key + "=" + value); System.out.flush(); }

    public static void main(String[] a) throws Exception {
        Path bm = Path.of(a[1]);
        System.setProperty("test.scheduled.batch-map-dir", bm.getParent().toString());
        String stem = bm.getFileName().toString().replaceFirst("\\.json$", "");
        SchemaDb db = new SchemaDb("jdbc:h2:mem:res" + a[0] + System.nanoTime() + ";DB_CLOSE_DELAY=-1", "sa", "");
        db.execute("CREATE TABLE heartbeat (id INT)");
        db.execute("INSERT INTO heartbeat VALUES (1)");                         // 기동 전 1행 → 기준값 1
        ScheduledLauncher.Effect target = ScheduledLauncher.Effect.dbWrite("heartbeat", null);
        Instant t0 = Instant.now();
        try (ScheduledLauncher sut = ScheduledLauncher.startResident("T1", stem, db, "jdbc:h2:mem:x", target, List.of("--x=1"))) {
            r("baseline", sut.baseline());
            r("fireAt", sut.fireAt());
            if ("observed".equals(a[0])) {
                new Thread(() -> {
                    try {
                        Thread.sleep(700);
                        db.execute("INSERT INTO heartbeat VALUES (2)");
                    } catch (Exception e) {
                        throw new RuntimeException(e);
                    }
                }).start();
                r("seen", sut.awaitEffect(target, 1, Duration.ofSeconds(10)));
            } else if ("awaitdb".equals(a[0])) {                                // S-I14: fireAt == null 인 런처에서 awaitDb 미발화 메시지가 NPE 없이 나온다
                try {
                    sut.awaitDb(db, "SELECT COUNT(*) FROM heartbeat", 99, Duration.ofSeconds(1));
                    r("error", "none");
                } catch (AssertionError e) {
                    r("error", e.getMessage().split("\n")[0]);
                }
            } else {
                try {
                    sut.awaitEffect(target, 1, Duration.ofSeconds(2));
                    r("error", "none");
                } catch (AssertionError e) {
                    r("error", e.getMessage().split("\n")[0]);
                }
            }
        } catch (AssertionError e) {
            r("error", e.getMessage().split("\n")[0]);                           // 가드 실패 등 기동 전 실패
        }
        r("elapsed_ms", Duration.between(t0, Instant.now()).toMillis());
        r("end", "ok");
    }
}
