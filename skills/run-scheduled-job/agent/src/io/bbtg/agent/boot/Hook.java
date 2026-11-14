package io.bbtg.agent.boot;

/**
 * 부트스트랩 로더에 덧붙는 의존성 없는 정적 다리(spec §4.2). STPE·Timer(java.base)와 QuartzScheduler·cron4j·cron-utils(앱 로더)에
 * 인라인된 advice 는 이 클래스의 정적 메서드만 부르고, 실제 처리는 격리 로더의 impl 이 설치한 처리기({@code java.util.function})가 한다.
 * <p>시계 이동(4c spec §7.1): {@code clock.scope} 앱 클래스의 시각 읽기 호출 지점이 아래 시각 대체 메서드로 치환된다. 반환은 실제 시각 +
 * {@link #OFFSET}(무인자 계열은 앱 기본 존, 존 인자 계열은 그 존 유지). 첫 치환 호출 1회에 {@code BBTG_AGENT clock first_read class=<FQN>}.
 */
public final class Hook {
    /** kind: 1=STPE, 2=Timer. 반환: {delay, period, unitOrdinal} 재작성 결과(STPE) 또는 {time, period}(Timer). null 이면 원래 값. */
    public static volatile java.util.function.Function<long[], long[]> schedule;
    /** {phase(String: "start-enter"|"start-exit"|"added"), QuartzScheduler}. */
    public static volatile java.util.function.Consumer<Object[]> quartz;
    /** cron 라이브러리(4c spec §5.1): {kind(String), args...} → 대체 값(cron4j Task·cron-utils 반환값) 또는 null(원래 값). */
    public static volatile java.util.function.Function<Object[], Object> lib;

    private Hook() {
    }

    public static long[] onSchedule(long[] args) {
        java.util.function.Function<long[], long[]> handler = schedule;
        return handler == null ? null : handler.apply(args);
    }

    public static void onQuartz(String phase, Object scheduler) {
        java.util.function.Consumer<Object[]> handler = quartz;
        if (handler != null) {
            handler.accept(new Object[]{phase, scheduler});
        }
    }

    public static Object onLib(Object[] args) {
        java.util.function.Function<Object[], Object> handler = lib;
        return handler == null ? null : handler.apply(args);
    }

    // ─── 시계 이동(4c spec §7.1·§7.3) ───
    /** 이동된 시각 = 실제 시각 + OFFSET(ms). premain 에서 앱 클래스 적재 전에 한 번 정한다(impl ClockInstaller). */
    public static volatile long OFFSET;
    private static volatile boolean firstReadDone;
    private static final java.util.concurrent.atomic.AtomicBoolean FIRST_READ = new java.util.concurrent.atomic.AtomicBoolean();

    /**
     * 첫 치환 호출 1회만 호출자 클래스를 신호로 남긴다. 이후 호출은 volatile 읽기 하나. 호출자 = Hook·JDK({@code java.}·{@code javax.}·
     * {@code jdk.}·{@code sun.}) 밖 첫 프레임 — 메서드 참조를 JDK 가 부를 때(예: {@code Optional.orElseGet(LocalTime::now)})에도 앱 클래스를 찍는다.
     * <p>4d(Java 8): {@code StackWalker}(9+) 대신 {@link Thread#getStackTrace()}. 람다 프록시 프레임({@code $$Lambda$})은 StackWalker 기본값처럼
     * 숨겨진 프레임이라 보통 나오지 않지만, {@code -XX:+ShowHiddenFrames} 등으로 나와도 건너뛴다(옛 동작과 같게). 클래스 이름 비교는
     * {@code Class} 참조 대신 이름으로 한다(Hook 은 부트스트랩 로더 하나뿐이라 같다).
     */
    private static void read() {
        if (firstReadDone || !FIRST_READ.compareAndSet(false, true)) {
            return;
        }
        firstReadDone = true;
        String caller = "?";
        for (StackTraceElement frame : Thread.currentThread().getStackTrace()) {
            String name = frame.getClassName();
            if (!name.equals(Hook.class.getName()) && !jdk(name) && !name.contains("$$Lambda")) {
                caller = name;
                break;
            }
        }
        System.err.println("BBTG_AGENT clock first_read class=" + caller);
        System.err.flush();
    }

    private static boolean jdk(String name) {
        return name.startsWith("java.") || name.startsWith("javax.") || name.startsWith("jdk.") || name.startsWith("sun.");
    }

    private static java.time.Clock clock() {
        read();
        return java.time.Clock.offset(java.time.Clock.systemDefaultZone(), java.time.Duration.ofMillis(OFFSET));
    }

    private static java.time.Clock clock(java.time.ZoneId zone) {
        read();
        return java.time.Clock.offset(java.time.Clock.system(zone), java.time.Duration.ofMillis(OFFSET));
    }

    public static long currentTimeMillis() {
        read();
        return System.currentTimeMillis() + OFFSET;
    }

    public static java.time.Instant instantNow() {
        return java.time.Instant.now(clock());
    }

    public static java.time.LocalTime localTimeNow() {
        return java.time.LocalTime.now(clock());
    }

    public static java.time.LocalTime localTimeNow(java.time.ZoneId zone) {
        return java.time.LocalTime.now(clock(zone));
    }

    public static java.time.LocalDate localDateNow() {
        return java.time.LocalDate.now(clock());
    }

    public static java.time.LocalDate localDateNow(java.time.ZoneId zone) {
        return java.time.LocalDate.now(clock(zone));
    }

    public static java.time.LocalDateTime localDateTimeNow() {
        return java.time.LocalDateTime.now(clock());
    }

    public static java.time.LocalDateTime localDateTimeNow(java.time.ZoneId zone) {
        return java.time.LocalDateTime.now(clock(zone));
    }

    public static java.time.ZonedDateTime zonedDateTimeNow() {
        return java.time.ZonedDateTime.now(clock());
    }

    public static java.time.ZonedDateTime zonedDateTimeNow(java.time.ZoneId zone) {
        return java.time.ZonedDateTime.now(clock(zone));
    }

    public static java.time.OffsetDateTime offsetDateTimeNow() {
        return java.time.OffsetDateTime.now(clock());
    }

    public static java.time.OffsetDateTime offsetDateTimeNow(java.time.ZoneId zone) {
        return java.time.OffsetDateTime.now(clock(zone));
    }

    public static java.time.Clock clockSystemDefaultZone() {
        return clock();
    }

    public static java.time.Clock clockSystemUTC() {
        return clock(java.time.ZoneOffset.UTC);
    }

    public static java.time.Clock clockSystem(java.time.ZoneId zone) {
        return clock(zone);
    }

    public static java.util.Date newDate() {
        return new java.util.Date(currentTimeMillis());
    }

    public static java.util.Calendar calendarGetInstance() {
        java.util.Calendar calendar = java.util.Calendar.getInstance();
        calendar.setTimeInMillis(currentTimeMillis());
        return calendar;
    }

    public static java.util.Calendar calendarGetInstance(java.util.TimeZone zone) {
        java.util.Calendar calendar = java.util.Calendar.getInstance(zone);
        calendar.setTimeInMillis(currentTimeMillis());
        return calendar;
    }

    public static java.util.Calendar calendarGetInstance(java.util.Locale locale) {
        java.util.Calendar calendar = java.util.Calendar.getInstance(locale);
        calendar.setTimeInMillis(currentTimeMillis());
        return calendar;
    }

    public static java.util.Calendar calendarGetInstance(java.util.TimeZone zone, java.util.Locale locale) {
        java.util.Calendar calendar = java.util.Calendar.getInstance(zone, locale);
        calendar.setTimeInMillis(currentTimeMillis());
        return calendar;
    }
}
