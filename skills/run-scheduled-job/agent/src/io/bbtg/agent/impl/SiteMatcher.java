package io.bbtg.agent.impl;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.function.Function;

/**
 * STPE·Timer 등록 처리기(spec §4.1·§4.3). 등록 순간의 스택에 설정 사이트(class, method, line)와 같은 프레임이 있으면
 * fire(첫 실행 지연 0, period_ms 적용) 또는 suppress(첫 실행 36500일 뒤)로 인자를 재작성한다. 일치하는 모든 등록에 적용하고,
 * 신호는 사이트별 첫 일치에 {@code applied}, 이후 {@code count=<k>}.
 */
final class SiteMatcher implements Function<long[], long[]> {
    static final long SUPPRESS_DAYS = 36500L;
    static final long SUPPRESS_MILLIS = SUPPRESS_DAYS * 86_400_000L;
    private static final long KIND_STPE = 1L;
    private static final long ONCE = -1L;

    private final Map<String, AgentConfig.Site> byFrame = new HashMap<>();
    private final Map<String, AtomicInteger> applied = new HashMap<>();
    private final StackWalker walker = StackWalker.getInstance();
    /** 처리기 안(로그 출력 등)에서 다시 등록이 일어나도 재작성·재귀하지 않는다 — 사이트 프레임은 스택에 남아 있다. */
    private final ThreadLocal<Boolean> busy = ThreadLocal.withInitial(() -> Boolean.FALSE);

    SiteMatcher(List<AgentConfig.Site> sites) {
        for (AgentConfig.Site site : sites) {
            if (!site.executorSite()) {                     // cron 액션(4c)은 CronControl 몫 — STPE·Timer 등록을 재작성하지 않는다
                continue;
            }
            byFrame.putIfAbsent(site.frameKey(), site);
            applied.putIfAbsent(site.id, new AtomicInteger());
        }
    }

    @Override
    public long[] apply(long[] args) {
        if (busy.get()) {
            return null;
        }
        busy.set(Boolean.TRUE);
        try {
            if (byFrame.isEmpty() || (args[0] == KIND_STPE && args[3] < 0)) {     // unit null 은 STPE 가 NPE 로 거절하게 둔다
                return null;
            }
            Optional<AgentConfig.Site> match = walker.walk(frames -> frames
                    .map(frame -> byFrame.get(frame.getClassName() + "#" + frame.getMethodName() + ":" + frame.getLineNumber()))
                    .filter(site -> site != null)
                    .findFirst());
            if (match.isEmpty()) {
                return null;
            }
            AgentConfig.Site site = match.get();
            long[] rewritten = args[0] == KIND_STPE ? rewriteExecutor(site, args) : rewriteTimer(site, args);
            int count = applied.get(site.id).incrementAndGet();
            String action = site.fire ? "fire" : "suppress";
            Log.signal("applied site=" + site.id + " action=" + action + (count >= 2 ? " count=" + count : ""));
            return rewritten;
        } catch (Throwable failure) {
            Log.signal("error=site matcher " + Log.describe(failure));
            return null;
        } finally {
            busy.set(Boolean.FALSE);
        }
    }

    /** args = {1, delay, period(once 면 -1), unitOrdinal} → {delay, period, unitOrdinal}. */
    private static long[] rewriteExecutor(AgentConfig.Site site, long[] args) {
        long period = args[2];
        long unit = args[3];
        if (!site.fire) {
            return new long[]{SUPPRESS_DAYS, period, TimeUnit.DAYS.ordinal()};
        }
        if (period != ONCE && site.periodMs > 0) {
            return new long[]{0L, site.periodMs, TimeUnit.MILLISECONDS.ordinal()};
        }
        return new long[]{0L, period, unit};
    }

    /** args = {2, time, period(음수 = fixed-delay), -1} → {time, period}. */
    private static long[] rewriteTimer(AgentConfig.Site site, long[] args) {
        long now = System.currentTimeMillis();
        long period = args[2];
        if (!site.fire) {
            return new long[]{now + SUPPRESS_MILLIS, period};
        }
        if (period != 0 && site.periodMs > 0) {
            period = Long.signum(period) * site.periodMs;
        }
        return new long[]{now, period};
    }
}
