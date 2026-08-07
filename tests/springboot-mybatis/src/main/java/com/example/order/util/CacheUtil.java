package com.example.order.util;

import java.util.concurrent.ConcurrentHashMap;

/**
 * 캐시 유틸리티 — static 메서드로 호출하는 외부 연동 패턴.
 * detect-external-calls에서 static_call로 탐지됨.
 */
public class CacheUtil {

    private static final ConcurrentHashMap<String, String> cache = new ConcurrentHashMap<>();

    public static String get(String key) {
        return cache.getOrDefault(key, null);
    }

    public static void put(String key, String value) {
        cache.put(key, value);
    }
}
