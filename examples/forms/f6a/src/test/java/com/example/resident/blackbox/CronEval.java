package com.example.resident.blackbox;
// bbtg-support-version: 4d
// bbtg support class — copied by generate-scheduled-tests

import java.time.*;
import java.util.*;

/** Spring 6필드(초 분 시 일 월 요일) / Quartz 6~7필드(마지막 연도 선택, 요일 1=SUN) / unix·cron4j 5필드(분 시 일 월 요일, 초 0 접두) cron 의 다음 발화 시각. 미지원 문법(L W # 등) → Unsupported.
 *  unix·cron4j: 요일 0·7 = SUN(별표·별표 step 은 0 부터), `?`·cron4j `|` 다중 패턴 미지원. 일·요일이 둘 다 제한(`*` 로 시작하지 않음)이면 unix 는 vixie cron 의미론(OR, cron-utils UNIX 와 같음),
 *  cron4j(SchedulingPattern.match)·spring·quartz 는 AND.
 *  Python common_lib/cron_eval.py 와 같은 알고리즘 — 두 구현은 skills/common_lib/cron_parity_cases.txt 표로 교차 검증된다. */
final class CronEval {
    static final class Unsupported extends IllegalArgumentException { Unsupported(String m) { super(m); } }
    private static final Map<String, Integer> DOW = J8.mapOf("SUN", 0, "MON", 1, "TUE", 2, "WED", 3, "THU", 4, "FRI", 5, "SAT", 6);
    private static final Map<String, Integer> QDOW = J8.mapOf("SUN", 1, "MON", 2, "TUE", 3, "WED", 4, "THU", 5, "FRI", 6, "SAT", 7);   // Quartz 1=SUN..7=SAT
    private static final List<String> MON = J8.listOf("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC");
    private static final int[][] RANGES = {{0, 59}, {0, 59}, {0, 23}, {1, 31}, {1, 12}, {0, 7}};

    private CronEval() {}

    static Instant nextFire(String cron, Instant now, ZoneId zone) { return nextFire(cron, now, zone, "spring"); }

    /** dialect: "spring" | "quartz" | "unix" | "cron4j". Quartz 는 7번째 연도 필드를 허용하고 요일 1..7 = SUN..SAT. 반환 null = 1년 안에 없음. */
    static Instant nextFire(String cron, Instant now, ZoneId zone, String dialect) {
        boolean unix = "unix".equals(dialect) || "cron4j".equals(dialect);
        boolean useOr = false;
        if (unix) {
            if (cron.contains("|")) throw new Unsupported("다중 패턴 미지원: " + cron);
            if (cron.contains("?")) throw new Unsupported("unix·cron4j 는 ? 미지원: " + cron);
            String[] five = cron.trim().split("\\s+");
            if (five.length != 5) throw new Unsupported("5필드 cron 이 아님: " + cron);
            useOr = "unix".equals(dialect) && !five[2].startsWith("*") && !five[4].startsWith("*");
            cron = "0 " + String.join(" ", five);
        }
        String[] f = cron.trim().split("\\s+");
        boolean quartz = "quartz".equals(dialect);
        Set<Integer> years = null;
        if (quartz && f.length == 7) { years = expand(f[6], 1970, 2099, J8.<String, Integer>mapOf(), null); f = Arrays.copyOf(f, 6); }
        if (f.length != 6) throw new Unsupported("6필드 cron 이 아님: " + cron);
        List<Set<Integer>> sets = new ArrayList<>();
        for (int k = 0; k < 5; k++) sets.add(expand(f[k], RANGES[k][0], RANGES[k][1], k == 4 ? monthNames() : J8.<String, Integer>mapOf(), null));
        sets.add(quartz ? expand(f[5], 1, 7, QDOW, "quartz") : expand(f[5], 0, 7, DOW, unix ? "unix" : "spring"));   // 요일: 결과는 항상 0=SUN..6=SAT
        ZonedDateTime t = now.atZone(zone).plusSeconds(1).withNano(0), end = t.plusDays(366);
        while (t.isBefore(end)) {
            if (years != null && !years.contains(t.getYear())) { t = t.withDayOfYear(1).plusYears(1).truncatedTo(java.time.temporal.ChronoUnit.DAYS); continue; }
            if (!sets.get(4).contains(t.getMonthValue())) { t = t.withDayOfMonth(1).plusMonths(1).truncatedTo(java.time.temporal.ChronoUnit.DAYS); continue; }
            boolean dayOk = sets.get(3).contains(t.getDayOfMonth()), dowOk = sets.get(5).contains(t.getDayOfWeek().getValue() % 7);
            if (!(useOr ? dayOk || dowOk : dayOk && dowOk)) { t = t.plusDays(1).truncatedTo(java.time.temporal.ChronoUnit.DAYS); continue; }
            if (!sets.get(2).contains(t.getHour())) { t = t.plusHours(1).truncatedTo(java.time.temporal.ChronoUnit.HOURS); continue; }
            if (!sets.get(1).contains(t.getMinute())) { t = t.plusMinutes(1).truncatedTo(java.time.temporal.ChronoUnit.MINUTES); continue; }
            if (!sets.get(0).contains(t.getSecond())) { t = t.plusSeconds(1); continue; }
            return t.toInstant();
        }
        return null;
    }

    private static Map<String, Integer> monthNames() { Map<String, Integer> m = new HashMap<>(); for (int k = 0; k < 12; k++) m.put(MON.get(k), k + 1); return m; }

    /** 한 필드를 값 집합으로 펼친다. dow: null | "spring" | "quartz" | "unix" (요일 필드 의미론, 결과는 항상 0=SUN..6=SAT).
     *  spring 요일: 이름 SUN=0..SAT=6, 범위 끝의 SUN 은 7(MON-SUN), `*`/`?` 는 1..7(Spring CronExpression 과 같은 시작값), 7 → 0.
     *  quartz 요일: 1..7(1=SUN) 공간에서 펼친 뒤 −1 — 역순 범위(FRI-MON, MON-SUN)는 감싸기, 이름+step 은 미지원. */
    static Set<Integer> expand(String field, int lo, int hi, Map<String, Integer> names, String dow) {
        Set<Integer> out = new HashSet<>();
        for (String part : field.split(",")) {
            String p = part.trim().toUpperCase();
            if ("spring".equals(dow) || "unix".equals(dow)) p = p.replaceAll("-\\s*SUN\\b", "-7");                      // 범위 끝의 SUN 은 7 (MON-SUN) — 이름 치환보다 먼저
            if ("quartz".equals(dow) && p.contains("/") && p.substring(0, p.indexOf('/')).matches(".*[A-Z].*"))
                throw new Unsupported("quartz 요일 이름 + step 미지원: " + part);
            for (String n : names.keySet()) p = p.replace(n, String.valueOf(names.get(n)));   // 이름 → 숫자 치환 후에 L/W/# 검사 (WED·JUL 오탐 방지)
            if (p.matches(".*[LW#].*")) throw new Unsupported("미지원 cron 문법: " + part);
            int step = 1;
            if (p.contains("/")) { String[] sp = p.split("/", 2); p = sp[0]; step = parseInt(sp[1], part); if (step <= 0) throw new Unsupported("step 0: " + part); }
            int a, b;
            if (p.equals("*") || p.equals("?")) { a = "spring".equals(dow) ? 1 : lo; b = hi; }
            else if (p.contains("-")) { String[] r = p.split("-", 2); a = parseInt(r[0], part); b = parseInt(r[1], part); }
            else { a = parseInt(p, part); b = step > 1 ? hi : a; }
            List<Integer> values = new ArrayList<>();
            if ("quartz".equals(dow) && a > b && step == 1 && lo <= b && a <= hi) {                // Quartz 역순 범위는 주를 감싼다
                for (int v = a; v <= hi; v++) values.add(v);
                for (int v = lo; v <= b; v++) values.add(v);
            } else if (a < lo || b > hi || a > b) {
                throw new Unsupported("범위 밖: " + part);
            } else {
                for (int v = a; v <= b; v += step) values.add(v);
            }
            for (int v : values) out.add("quartz".equals(dow) ? v - 1 : ("spring".equals(dow) || "unix".equals(dow)) && v == 7 ? 0 : v);   // Quartz 1..7 → 0..6, Spring 7 == SUN(0)
        }
        return out;
    }

    private static int parseInt(String tok, String part) { try { return Integer.parseInt(tok); } catch (NumberFormatException e) { throw new Unsupported("미지원 cron 토큰: " + part); } }
}
