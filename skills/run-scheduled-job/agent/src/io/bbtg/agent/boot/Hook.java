package io.bbtg.agent.boot;

/**
 * 부트스트랩 로더에 덧붙는 의존성 없는 정적 다리(spec §4.2). STPE·Timer(java.base)와 QuartzScheduler·cron4j·cron-utils(앱 로더)에
 * 인라인된 advice 는 이 클래스의 정적 메서드만 부르고, 실제 처리는 격리 로더의 impl 이 설치한 처리기({@code java.util.function})가 한다.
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
}
