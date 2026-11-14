package net.bytebuddy;

/**
 * 4d Task 11 fix round 1: 앱 classpath 에 둔 가짜 ByteBuddy. agent 격리 로더가 앱 classpath 를 (부모 우선으로) 보면 이 클래스가 agent 의
 * byte-buddy 1.14.19 를 가린다 — 정적 초기화에서 신호를 찍고 실패시킨다.
 */
public class ByteBuddy {
    static {
        System.err.println("BBTG_SHADOW net.bytebuddy.ByteBuddy loaded from app classpath");
        System.err.flush();
        if (true) {
            throw new IllegalStateException("shadow ByteBuddy from app classpath");
        }
    }
}
