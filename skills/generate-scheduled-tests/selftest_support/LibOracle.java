package bbtg.selftest;

import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.Paths;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.TimeZone;

/** cron 교차 검증 표의 unix·cron4j 행을 실제 라이브러리로 대조하는 자식 JVM 진입점 (REQ-534a).
 *  unix 행 = cron-utils 9.2.1 CronType.UNIX ExecutionTime.nextExecution, cron4j 행 = cron4j 2.2.5 SchedulingPattern.match (분 단위 스캔, 366일 상한).
 *  출력 "R lib.<k>=<UTC ISO | NONE | ERROR …>" — k 는 FIRE 를 뺀 표 행 번호(전 방언). spring·quartz 행은 "SKIP". cron-utils·cron4j jar 가 classpath 에 있어야 컴파일된다. */
public final class LibOracle {
    private LibOracle() {}

    public static void main(String[] a) throws Exception {
        int k = 0;
        com.cronutils.parser.CronParser unixParser = new com.cronutils.parser.CronParser(
                com.cronutils.model.definition.CronDefinitionBuilder.instanceDefinitionFor(com.cronutils.model.CronType.UNIX));
        for (String line : Files.readAllLines(Paths.get(a[0]), StandardCharsets.UTF_8)) {
            if (J8.isBlank(line) || line.startsWith("#") || line.startsWith("FIRE|")) continue;
            String[] f = line.split("\\|");
            String cron = f[0].replace("{PIPE}", "|");
            Instant now = Instant.parse(f[2]);
            ZoneId zone = ZoneId.of(f[3]);
            String out;
            try {
                if ("unix".equals(f[1])) {
                    ZonedDateTime n = com.cronutils.model.time.ExecutionTime.forCron(unixParser.parse(cron)).nextExecution(now.atZone(zone)).orElse(null);
                    out = n == null || n.toInstant().isAfter(now.plusSeconds(366L * 86400)) ? "NONE" : n.toInstant().toString();
                } else if ("cron4j".equals(f[1])) {
                    it.sauronsoftware.cron4j.SchedulingPattern p = new it.sauronsoftware.cron4j.SchedulingPattern(cron);
                    TimeZone tz = TimeZone.getTimeZone(zone);
                    long t = (now.getEpochSecond() / 60 + 1) * 60 * 1000L, end = now.plusSeconds(366L * 86400).toEpochMilli();
                    out = "NONE";
                    for (; t <= end; t += 60_000L) if (p.match(tz, t)) { out = Instant.ofEpochMilli(t).toString(); break; }
                } else {
                    out = "SKIP";
                }
            } catch (Throwable e) {
                out = "ERROR " + e.getClass().getSimpleName();
            }
            System.out.println("R lib." + (k++) + "=" + out);
        }
        System.out.println("=== END");
    }
}
