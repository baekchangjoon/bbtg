package com.acme.jobs2;

/** 형제 패키지(이름이 com.acme.job 으로 시작하지만 com.acme.job. 아래가 아님) — 이동되면 안 된다. */
public final class Sibling {
    private Sibling() {
    }

    public static long millis() {
        return System.currentTimeMillis();
    }
}
