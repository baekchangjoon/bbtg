package bbtgprobe;

import java.util.function.Function;

/**
 * CronControlProbe 의 "앱 프레임" — CronControl 은 agent 패키지(io.bbtg.agent.) 프레임을 건너뛰므로 사이트 프레임은 그 밖에 있어야 한다.
 * 사이트 표식 주석이 붙은 줄이 cfg 의 line 이다(selftest 가 계산).
 */
public final class ProbeSite {
    private ProbeSite() {
    }

    public static Object schedule(Function<Object[], Object> handler, Object scheduler, String pattern, Object task) {
        return handler.apply(new Object[]{"c4j-sched", scheduler, pattern, task, "probe-id"}); // SITE:probe
    }
}
