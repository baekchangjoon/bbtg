package com.example.fake;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/**
 * 가상 라이브러리 fakesched 의 정적 소스(가짜 어댑터 fake_v1·fake_v2·fake_v3 의 짝). 컴파일하지 않는다 — inspect-batch 정적 탐지 전용.
 * f1: recurring(3600초 주기), o1: one-time(테스트가 만들 수 없는 데이터 "custom").
 */
@Component
public class FakeJobs {

    private final JdbcTemplate jdbc;

    public FakeJobs(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @FakeRecurring(value = "f1", every = "3600")
    public void tick() {
        jdbc.update("INSERT INTO FAKE_T (id) VALUES (UUID())");
    }

    @FakeOneTime(value = "o1", data = "custom")
    public void once(String payload) {
        jdbc.update("INSERT INTO FAKE_LOG (payload) VALUES (?)", payload);
    }
}
