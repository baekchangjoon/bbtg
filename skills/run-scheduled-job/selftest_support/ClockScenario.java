// bbtg agent 4c 시계 이동 selftest 시나리오 프로그램 (패키지 없음, REQ-537a·537b·537c). selftest.py 가 javac 로 컴파일해
// `-javaagent:bbtg-agent.jar=<cfg>`(clock.scope=ClockScenario — 이 파일의 ClockScenario* 클래스만 범위 안)와 함께 실행한다.
// 스파이크 ClockApp 14변형(범위 안 13 + 범위 밖 1)을 인자로 받는다: <variant> <target HH:mm:ss>.
//   범위 안: lt ltz ldt instant zdt millis calendar date clock-stored methodref dateref inner nested
//   범위 밖: realhelper — 시각을 범위 밖 클래스(RealHelper)에서 읽으므로 이동되지 않아 TIMEOUT 이어야 한다.
// 그 밖 모드: now(이동량·존·로케일 보존 관측), quiet(범위 안 시각 읽기 없음 + 사전 필터 대상 ClockScenario$NoTime 적재 + 접두만 같은 형제 ClockScenarioSibling 적재),
//   optref(JDK 가 메서드 참조를 호출 — first_read 호출자는 첫 앱 프레임), threads8(8스레드 동시 첫 읽기 — first_read 1회).
// 출력: stdout 에 `RESULT <key>=<value>` 한 줄씩. 모든 변형은 10초 안에 끝난다(발화 대기 상한 8초).
import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.ZonedDateTime;
import java.util.Calendar;
import java.util.Date;
import java.util.Locale;
import java.util.Optional;
import java.util.TimeZone;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.CyclicBarrier;
import java.util.function.BooleanSupplier;
import java.util.function.Function;
import java.util.function.Supplier;

public class ClockScenario {
    static final long WAIT_NANOS = 8_000_000_000L;
    static LocalTime target;

    static void result(String key, Object value) {
        System.out.println("RESULT " + key + "=" + value);
    }

    /** 변형별로만 적재되는 정적 시각 원천(클래스 초기화 시 1회 — 저장된 Clock·메서드 참조·생성자 참조). */
    static final class Refs {
        static final Clock STORED = Clock.systemDefaultZone();
        static final Supplier<LocalTime> REF = LocalTime::now;
        static final Supplier<Date> DATE_REF = Date::new;
    }

    /** 범위 안(ClockScenario 의 중첩 클래스 — `$` 경계)이지만 상수 풀에 시각 관련 UTF8 이 없다 → 사전 필터가 ByteBuddy 에 넘기지 않는다. */
    static final class NoTime {
        private NoTime() {
        }

        static int compute(int value) {
            return value * 2;
        }
    }

    static final class Nested {
        static boolean due() {
            return ClockScenario.due(LocalTime.now());
        }
    }

    static LocalTime ofMillis(long ms) {
        return Instant.ofEpochMilli(ms).atZone(ZoneId.systemDefault()).toLocalTime();
    }

    /** 이동된 시각이 [target, target+30s) 안이면 true — 자정을 넘는 창도 하루 나머지로 계산한다. */
    static boolean due(LocalTime now) {
        return Math.floorMod(now.toSecondOfDay() - target.toSecondOfDay(), 86_400) < 30;
    }

    static BooleanSupplier variant(String v) {
        switch (v) {
            case "lt": return () -> due(LocalTime.now());
            case "ltz": return () -> due(LocalTime.now(ZoneId.systemDefault()));
            case "ldt": return () -> due(LocalDateTime.now().toLocalTime());
            case "instant": return () -> due(ofMillis(Instant.now().toEpochMilli()));
            case "zdt": return () -> due(ZonedDateTime.now().toLocalTime());
            case "millis": return () -> due(ofMillis(System.currentTimeMillis()));
            case "calendar": return () -> {
                Calendar c = Calendar.getInstance();
                return due(LocalTime.of(c.get(Calendar.HOUR_OF_DAY), c.get(Calendar.MINUTE), c.get(Calendar.SECOND)));
            };
            case "date": return () -> due(ofMillis(new Date().getTime()));
            case "clock-stored": return () -> due(LocalTime.now(Refs.STORED));
            case "methodref": return () -> due(Refs.REF.get());
            case "dateref": return () -> due(ofMillis(Refs.DATE_REF.get().getTime()));
            case "inner": return new BooleanSupplier() {
                public boolean getAsBoolean() {
                    return due(LocalTime.now());
                }
            };
            case "nested": return Nested::due;
            case "realhelper": return () -> due(RealHelper.localTime());
            default: throw new IllegalArgumentException(v);
        }
    }

    public static void main(String[] args) throws Exception {
        long t0 = System.nanoTime();
        result("main_start_real_ms", RealHelper.millis());
        if ("now".equals(args[0])) {
            now();
        } else if ("quiet".equals(args[0])) {
            quiet();
        } else if ("optref".equals(args[0])) {
            result("optref", Optional.<LocalTime>empty().orElseGet(LocalTime::now) != null);
        } else if ("threads8".equals(args[0])) {
            threads8();
        } else {
            target = LocalTime.parse(args[1]);
            fire(args[0], variant(args[0]), t0);
        }
        System.out.flush();
        System.exit(0);
    }

    /** nanoTime·sleep 경과(이동 무관해야 함) → 발화 대기(100ms 폴링, 8초 상한). */
    static void fire(String v, BooleanSupplier check, long t0) throws InterruptedException {
        long n0 = System.nanoTime();
        long r0 = RealHelper.millis();
        Thread.sleep(300);
        result("sleep_nano_ms", (System.nanoTime() - n0) / 1_000_000);
        result("sleep_real_ms", RealHelper.millis() - r0);
        long inScopeNano = System.nanoTime();
        long realNano = RealHelper.nanoTime();
        result("nano_skew_ms", Math.abs(realNano - inScopeNano) / 1_000_000);
        while (true) {
            if (check.getAsBoolean()) {
                result("fired", 1);
                result("fire_after_ms", (System.nanoTime() - t0) / 1_000_000);
                result("app_ms", System.currentTimeMillis());
                result("real_ms", RealHelper.millis());
                return;
            }
            if (System.nanoTime() - t0 > WAIT_NANOS) {
                result("timeout", 1);
                result("variant", v);
                return;
            }
            Thread.sleep(100);
        }
    }

    /** 무인자·존 인자 시각 읽기의 이동량(앱 시각 − 실제 시각)과 존 보존. */
    static void now() {
        ZoneId kolkata = ZoneId.of("Asia/Kolkata");
        result("app_minus_real_ms", System.currentTimeMillis() - RealHelper.millis());
        result("zdt_minus_real_ms", ZonedDateTime.now().toInstant().toEpochMilli() - RealHelper.millis());
        ZonedDateTime zoned = ZonedDateTime.now(kolkata);
        result("zdt_zone_zone", zoned.getZone());
        result("zdt_zone_minus_real_ms", zoned.toInstant().toEpochMilli() - RealHelper.millis());
        OffsetDateTime offset = OffsetDateTime.now(kolkata);
        result("odt_zone_offset", offset.getOffset());
        result("odt_zone_minus_real_ms", offset.toInstant().toEpochMilli() - RealHelper.millis());
        result("odt_minus_real_ms", OffsetDateTime.now().toInstant().toEpochMilli() - RealHelper.millis());
        Clock system = Clock.system(kolkata);
        result("clock_zone_zone", system.getZone());
        result("clock_zone_minus_real_ms", system.millis() - RealHelper.millis());
        Clock utc = Clock.systemUTC();
        result("clock_utc_zone", utc.getZone());
        result("clock_utc_minus_real_ms", utc.millis() - RealHelper.millis());
        LocalDateTime local = LocalDateTime.now(kolkata);
        result("ldt_zone_minus_real_ms", local.atZone(kolkata).toInstant().toEpochMilli() - RealHelper.millis());
        // Calendar 3 오버로드 — 인자 존·로케일 유지(로케일은 주 시작 요일로 본다: FRANCE=MONDAY 2)
        Calendar calZone = Calendar.getInstance(TimeZone.getTimeZone(kolkata));
        result("cal_tz_id", calZone.getTimeZone().getID());
        result("cal_tz_minus_real_ms", calZone.getTimeInMillis() - RealHelper.millis());
        Calendar calLocale = Calendar.getInstance(Locale.FRANCE);
        result("cal_locale_fdow", calLocale.getFirstDayOfWeek());
        result("cal_locale_minus_real_ms", calLocale.getTimeInMillis() - RealHelper.millis());
        Calendar calBoth = Calendar.getInstance(TimeZone.getTimeZone(kolkata), Locale.FRANCE);
        result("cal_both_id", calBoth.getTimeZone().getID());
        result("cal_both_fdow", calBoth.getFirstDayOfWeek());
        result("cal_both_minus_real_ms", calBoth.getTimeInMillis() - RealHelper.millis());
        // LocalDate.now()·now(zone), 기본 존이 아닌 LocalTime.now(zone) — selftest 가 실제 시각 + offset 으로 기대값을 계산한다
        result("ld_real_ms", RealHelper.millis());
        result("ld_default", LocalDate.now());
        result("ld_zone", LocalDate.now(kolkata));
        result("lt_zone_real_ms", RealHelper.millis());
        result("lt_zone_sod", LocalTime.now(kolkata).toSecondOfDay());
        // ZoneId 오버로드 메서드 참조(indy 핸들)
        Function<ZoneId, ZonedDateTime> zonedRef = ZonedDateTime::now;
        ZonedDateTime viaRef = zonedRef.apply(kolkata);
        result("zref_zone", viaRef.getZone());
        result("zref_minus_real_ms", viaRef.toInstant().toEpochMilli() - RealHelper.millis());
    }

    /** 8스레드가 장벽 뒤 동시에 첫 범위 안 시각 읽기를 한다 — first_read 줄은 정확히 1개여야 한다. */
    static void threads8() throws Exception {
        CyclicBarrier barrier = new CyclicBarrier(8);
        CountDownLatch done = new CountDownLatch(8);
        for (int i = 0; i < 8; i++) {
            new Thread(() -> {
                try {
                    barrier.await();
                    LocalTime.now();
                } catch (Exception e) {
                    result("thread_error", e);
                } finally {
                    done.countDown();
                }
            }).start();
        }
        done.await();
        result("threads", 8);
    }

    /** 범위 안 시각 읽기 없음 — 범위 안이지만 시각 상수가 없는 클래스(사전 필터 대상)와 범위 밖 헬퍼만 부른다. */
    static void quiet() throws InterruptedException {
        result("notime", NoTime.compute(21));
        result("sibling_minus_real_ms", ClockScenarioSibling.millis() - RealHelper.millis());   // 이름만 접두가 같은 형제 — 범위 밖(final review #1)
        long r0 = RealHelper.millis();
        Thread.sleep(100);
        result("slept_real_ms", RealHelper.millis() - r0);
    }
}

/** 이름은 "ClockScenario" 로 시작하지만 scope=ClockScenario 의 클래스·중첩 클래스가 아니다 → 변환·사전 필터 대상이 아니어야 한다(final review #1). */
final class ClockScenarioSibling {
    private ClockScenarioSibling() {
    }

    static long millis() {
        return System.currentTimeMillis();
    }
}

/** 범위 밖 헬퍼(라이브러리·비앱 패키지를 대신한다): 변환되지 않으므로 항상 실제 시각. */
final class RealHelper {
    private RealHelper() {
    }

    static LocalTime localTime() {
        return LocalTime.now();
    }

    static long millis() {
        return System.currentTimeMillis();
    }

    static long nanoTime() {
        return System.nanoTime();
    }
}
