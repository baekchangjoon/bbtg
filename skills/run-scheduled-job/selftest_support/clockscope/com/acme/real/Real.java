package com.acme.real;

/** 범위 밖 기준 시각(변환되지 않음). */
public final class Real {
    private Real() {
    }

    public static long millis() {
        return System.currentTimeMillis();
    }
}
