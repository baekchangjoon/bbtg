package bbtg.selftest;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.nio.file.StandardOpenOption;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.util.List;
import java.util.regex.Pattern;

/** ScheduledLauncher(가짜 docker + H2)·QuartzMeta·InvokeLauncher.parseInvoke·CronEval 교차 검증용 자식 JVM 진입점.
 *  LauncherProbe <batch-map.json> <cron_parity_cases.txt> — 결과는 "R <key>=<value>", 가짜 docker 로그에는 "## <marker>" 를 남긴다. */
public class LauncherProbe {
    static void r(String key, Object value) { System.out.println("R " + key + "=" + value); System.out.flush(); }

    static void marker(String m) throws Exception {
        String log = System.getenv("FAKE_DOCKER_LOG");
        if (log != null) Files.write(Paths.get(log), ("## " + m + "\n").getBytes(StandardCharsets.UTF_8), StandardOpenOption.CREATE, StandardOpenOption.APPEND);
    }

    /** a[0] = batch-map 파일 — 그 디렉터리를 test.scheduled.batch-map-dir 로, 파일명(확장자 제외)을 entryStem 으로 쓴다. */
    public static void main(String[] a) throws Exception {
        Path bmFile = Paths.get(a[0]);
        System.setProperty("test.scheduled.batch-map-dir", bmFile.getParent().toString());
        String stem = bmFile.getFileName().toString().replaceFirst("\\.json$", "");
        SchemaDb db = new SchemaDb("jdbc:h2:mem:launch;DB_CLOSE_DELAY=-1", "sa", "");
        db.execute("CREATE TABLE EV (ID INT)");

        // REQ-116: start → awaitDb(즉시 충족) → stop → stop(두 번째는 docker 0회)
        marker("cycle");
        ScheduledLauncher l = ScheduledLauncher.start("T1", stem, J8.listOf("--x=1"), Duration.ofSeconds(5));
        r("116.container", l.containerName());
        r("116.awaitLog", l.awaitLog(Pattern.compile("Started \\S+ in [0-9.]+ seconds"), Duration.ofSeconds(3)));
        l.awaitDb(db, "SELECT COUNT(*) FROM EV", 0, Duration.ofSeconds(5));
        l.stop();
        marker("second-stop");
        l.close();
        marker("end-cycle");

        // REQ-115a: 2초 뒤 카운트 변화 → awaitDb 통과
        ScheduledLauncher l2 = ScheduledLauncher.start("T2", stem, J8.listOf(), Duration.ofSeconds(5));
        Thread writer = new Thread(() -> {
            try { Thread.sleep(2_000); db.execute("INSERT INTO EV VALUES (1)"); } catch (Exception e) { throw new RuntimeException(e); }
        });
        long t0 = System.currentTimeMillis();
        writer.start();
        l2.awaitDb(db, "SELECT COUNT(*) FROM EV", 1, Duration.ofSeconds(10));
        r("115a.elapsedMs", System.currentTimeMillis() - t0);
        l2.close();

        // REQ-115b·c: 타임아웃 → stop 후 미발화 진단
        marker("timeout");
        ScheduledLauncher l3 = ScheduledLauncher.start("T3", stem, J8.listOf(), Duration.ofSeconds(5));
        try {
            l3.awaitDb(db, "SELECT COUNT(*) FROM EV", 99, Duration.ofSeconds(1));
            r("115b.message", "none");
        } catch (AssertionError e) {
            r("115b.message", e.getMessage().replace('\n', ' '));
        }
        marker("after-timeout");
        l3.close();                                                      // 이미 stop 됨 → docker 0회
        marker("end-timeout");

        // asyncPath: 주입 경로 정적 InvokeLauncher.awaitDb — 1초 뒤 카운트 변화 통과 / 타임아웃 → 비동기 미완료 (docker 0회)
        marker("invoke-await");
        Thread w2 = new Thread(() -> {
            try { Thread.sleep(1_000); db.execute("INSERT INTO EV VALUES (2)"); } catch (Exception e) { throw new RuntimeException(e); }
        });
        long t1 = System.currentTimeMillis();
        w2.start();
        InvokeLauncher.awaitDb(db, "SELECT COUNT(*) FROM EV", 2, Duration.ofSeconds(10));
        r("asyncAwait.elapsedMs", System.currentTimeMillis() - t1);
        try {
            InvokeLauncher.awaitDb(db, "SELECT COUNT(*) FROM EV", 99, Duration.ofSeconds(1));
            r("asyncAwait.timeout", "none");
        } catch (AssertionError e) {
            r("asyncAwait.timeout", e.getMessage().replace('\n', ' '));
        }
        marker("end-invoke-await");

        // Fix round 1: 컨테이너 기동 뒤 run record 기록 실패 → stop + rm 후 예외
        String runDir = System.getProperty("test.batch.run-dir");
        Path notADir = Paths.get(runDir).resolveSibling("run-dir-is-a-file");
        J8.writeString(notADir, "x");
        System.setProperty("test.batch.run-dir", notADir.toString());
        marker("record-fail");
        try {
            ScheduledLauncher.start("T7", stem, J8.listOf(), Duration.ofSeconds(5));
            r("recordFail", "none");
        } catch (java.io.IOException e) {
            r("recordFail", "IOException");
        }
        marker("end-record-fail");
        System.setProperty("test.batch.run-dir", runDir);

        // REQ-129: QuartzMeta (H2 모의 QRTZ_ 테이블)
        db.execute("CREATE TABLE QRTZ_TRIGGERS (TRIGGER_NAME VARCHAR(80), TRIGGER_GROUP VARCHAR(80), TRIGGER_STATE VARCHAR(16), NEXT_FIRE_TIME BIGINT)");
        db.execute("CREATE TABLE QRTZ_FIRED_TRIGGERS (TRIGGER_NAME VARCHAR(80))");
        db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('nightly', 'reports', 'WAITING', 0)");
        QuartzMeta.awaitTriggerRow(db, "QRTZ_", "reports.nightly", Duration.ofSeconds(3));
        r("129a.found", true);
        try {
            QuartzMeta.awaitTriggerRow(db, "QRTZ_", "reports.missing", Duration.ofSeconds(1));
            r("129a.timeout", "none");
        } catch (AssertionError e) {
            r("129a.timeout", e.getMessage());
        }
        db.execute("INSERT INTO QRTZ_TRIGGERS VALUES ('late', 'reports', 'ACQUIRED', 0)");
        Thread flipper = new Thread(() -> {
            try { Thread.sleep(1_500); db.execute("UPDATE QRTZ_TRIGGERS SET TRIGGER_STATE = 'WAITING' WHERE TRIGGER_NAME = 'late'"); } catch (Exception e) { throw new RuntimeException(e); }
        });
        long n0 = System.currentTimeMillis();
        flipper.start();
        int updated = QuartzMeta.nudgeTrigger(db, "QRTZ_", "reports.late");
        long nudgeMs = System.currentTimeMillis() - n0;
        r("129b.updated", updated);
        r("129b.attempt", nudgeMs / 1000 + 1);                           // 0s·1s·2s 시도 → 3회째 성공이면 3
        r("129b.nextFireSet", db.count("SELECT COUNT(*) FROM QRTZ_TRIGGERS WHERE TRIGGER_NAME = 'late' AND NEXT_FIRE_TIME > 0"));
        db.execute("INSERT INTO QRTZ_FIRED_TRIGGERS VALUES ('nightly')");
        r("129.fired", QuartzMeta.firedTriggers(db, "QRTZ_"));

        // REQ-127a: parseInvoke
        InvokeLauncher.Invoke inv = InvokeLauncher.parseInvoke("noise\nBBTG_INVOKE target=com.x.Y#m result=ERROR durationMs=12 exception=X message=boom\nBBTG_INVOKE target=second result=OK durationMs=1");
        r("127a.error", inv.error());
        r("127a.exception", inv.exceptionFqn());
        r("127a.message", inv.message());
        r("127a.durationMs", inv.durationMs());
        InvokeLauncher.Invoke asy = InvokeLauncher.parseInvoke("BBTG_INVOKE target=a#b result=OK durationMs=3 async=true drainedMs=250");
        r("127a.async", asy.ok() + "," + asy.async() + "," + asy.drainedMs());

        // REQ-162f: CronEval ↔ cron_eval 교차 — 공유 표 skills/common_lib/cron_parity_cases.txt (줄: cron|dialect|nowIso|zone|expected, '#' 주석)
        int k = 0;
        for (String line : Files.readAllLines(Paths.get(a[1]), StandardCharsets.UTF_8)) {
            if (J8.isBlank(line) || line.startsWith("#") || line.startsWith("FIRE|")) continue;     // FIRE 행은 아래에서 따로
            String[] f = line.split("\\|");
            f[0] = f[0].replace("{PIPE}", "|");                                                    // 크론 칸의 '|' 는 {PIPE} (cron4j 다중 패턴)
            String out;
            try {
                Instant nf = CronEval.nextFire(f[0], Instant.parse(f[2]), ZoneId.of(f[3]), f[1]);
                out = nf == null ? "NONE" : nf.toString();
            } catch (CronEval.Unsupported u) {
                out = "UNSUPPORTED";
            }
            r("cron." + (k++), out);
        }

        // REQ-534a: 분 경계 1회 발화값 — FIRE|nowIso|lead_s|unit|zone|… → "<fireAtIso>|<cron>|<time>"
        int fk = 0;
        for (String line : Files.readAllLines(Paths.get(a[1]), StandardCharsets.UTF_8)) {
            if (!line.startsWith("FIRE|")) continue;
            String[] f = line.split("\\|");
            Instant fireAt = Instant.parse(f[1]).plusSeconds(Long.parseLong(f[2]));
            if ("minute".equals(f[3])) fireAt = ScheduledLauncher.ceilToMinute(fireAt);
            ZoneId zone = ZoneId.of(f[4]);
            r("fire." + (fk++), fireAt + "|" + ScheduledLauncher.oneShotUnixCron(fireAt, zone) + "|" + ScheduledLauncher.fireTime(fireAt, zone, f[3]));
        }
        System.out.println("=== END");
    }
}
