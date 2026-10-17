package bbtg.selftest;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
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

    public static void main(String[] a) throws Exception {
        int k = 0;
        for (String line : Files.readAllLines(Path.of(a[0]), StandardCharsets.UTF_8)) {
            if (line.isBlank() || line.startsWith("#")) continue;
            String[] f = line.split("\\|");
            Instant now = Instant.parse(f[2]);
            ZoneId zone = ZoneId.of(f[3]);
            String out;
            try {
                Instant next;
                if ("quartz".equals(f[1])) {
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
