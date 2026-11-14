package bbtg.selftest;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.Date;
import java.util.TimeZone;

/** cron 교차 검증 표(skills/common_lib/cron_parity_cases.txt)의 기대값을 실제 라이브러리로 대조하는 자식 JVM 진입점 (REQ-162f).
 *  spring 행 = org.springframework.scheduling.support.CronExpression, quartz 행 = org.quartz.CronExpression.
 *  출력 "R oracle.<k>=<UTC ISO | NONE | ERROR …>" — NONE 은 366일 안에 발화 없음(bbtg 평가기와 같은 상한). Quartz 가 없는 classpath 에서는 컴파일하지 않는다. */
public final class CronOracle {
    private CronOracle() {}

    /** FIRE 행: 분 단위 행의 expectedCron(unix 5필드)을 0 접두 Spring CronExpression 으로 평가해 now 이후 첫 발화가 expectedFireAt 인지 대조 — "R fire.<k>=<ISO | SKIP | ERROR>". */
    static void fire(String[] f, int k) {
        String out;
        try {
            if (!"minute".equals(f[3])) { System.out.println("R fire." + k + "=SKIP"); return; }
            Instant now = Instant.parse(f[1]);
            ZonedDateTime z = org.springframework.scheduling.support.CronExpression.parse("0 " + f[6]).next(now.atZone(ZoneId.of(f[4])));
            out = z == null ? "NONE" : z.toInstant().toString();
        } catch (Exception e) {
            out = "ERROR " + e.getClass().getSimpleName();
        }
        System.out.println("R fire." + k + "=" + out);
    }

    public static void main(String[] a) throws Exception {
        int k = 0, fk = 0;
        for (String line : Files.readAllLines(Paths.get(a[0]), StandardCharsets.UTF_8)) {
            if (J8.isBlank(line) || line.startsWith("#")) continue;
            String[] f = line.split("\\|");
            if ("FIRE".equals(f[0])) { fire(f, fk++); continue; }
            f[0] = f[0].replace("{PIPE}", "|");
            Instant now = Instant.parse(f[2]);
            ZoneId zone = ZoneId.of(f[3]);
            String out;
            try {
                Instant next;
                if ("unix".equals(f[1]) || "cron4j".equals(f[1])) {
                    String[] five = f[0].trim().split("\\s+");
                    if (five.length != 5 || f[0].contains("|")) throw new IllegalArgumentException("not 5 fields");
                    // unix 의 일·요일 둘 다 제한은 vixie OR(Spring 은 AND), 요일 `*/n` 은 0 부터(Spring 은 1 부터) — 의미가 달라 대조하지 않는다. cron4j 는 AND 라 대조한다.
                    boolean orRow = "unix".equals(f[1]) && !five[2].startsWith("*") && !five[4].startsWith("*");
                    if (orRow || (five[4].startsWith("*") && five[4].contains("/"))) { System.out.println("R oracle." + (k++) + "=SKIP"); continue; }
                    ZonedDateTime z = org.springframework.scheduling.support.CronExpression.parse("0 " + f[0]).next(now.atZone(zone));
                    next = z == null ? null : z.toInstant();
                } else if ("quartz".equals(f[1])) {
                    org.quartz.CronExpression q = new org.quartz.CronExpression(f[0]);
                    q.setTimeZone(TimeZone.getTimeZone(zone));
                    Date d = q.getNextValidTimeAfter(Date.from(now));
                    next = d == null ? null : d.toInstant();
                } else {
                    ZonedDateTime z = org.springframework.scheduling.support.CronExpression.parse(f[0]).next(now.atZone(zone));
                    next = z == null ? null : z.toInstant();
                }
                out = next == null || next.isAfter(now.plusSeconds(366L * 86400)) ? "NONE" : next.toString();
            } catch (Exception e) {
                out = "ERROR " + e.getClass().getSimpleName();
            }
            System.out.println("R oracle." + (k++) + "=" + out);
        }
        System.out.println("=== END");
    }
}
