package com.acme.job;

import com.acme.jobs2.Sibling;
import com.acme.real.Real;

/**
 * clock.scope 접두 경계 (final review #1): scope=com.acme.job 이면 com.acme.job.* 와 그 중첩 클래스만 이동하고,
 * 이름만 접두가 같은 형제 패키지 com.acme.jobs2.* 는 실제 시각 그대로여야 한다(탐지기 D8 의 `p + "."` 경계와 같다).
 */
public class JobMain {
    static final class Inner {
        static long millis() {
            return System.currentTimeMillis();
        }
    }

    public static void main(String[] args) {
        long real = Real.millis();
        System.out.println("RESULT job_minus_real_ms=" + (System.currentTimeMillis() - real));
        System.out.println("RESULT inner_minus_real_ms=" + (Inner.millis() - Real.millis()));
        System.out.println("RESULT sibling_minus_real_ms=" + (Sibling.millis() - Real.millis()));
    }
}
