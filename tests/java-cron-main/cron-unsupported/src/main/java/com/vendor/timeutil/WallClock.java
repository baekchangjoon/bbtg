package com.vendor.timeutil;

import java.time.LocalTime;

/** 앱 범위 밖 유틸(R-9): 이 클래스가 LocalTime.now()를 부른다. */
public final class WallClock {
    private WallClock() {
    }

    public static LocalTime now() {
        return LocalTime.now();
    }
}
