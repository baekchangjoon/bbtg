package com.example.mix;

import jakarta.annotation.PostConstruct;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** F6a: 스케줄러 없는 threaded 루프. mix_ledger 에 쓰므로 LedgerPoller 와 효과가 겹친다(무력화 불가). */
@Component
public class LedgerLoop {
    private final JdbcTemplate jdbcTemplate;

    public LedgerLoop(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void init() {
        new Thread(() -> {
            while (true) {
                jdbcTemplate.update("INSERT INTO mix_ledger (created_at) VALUES (NOW(3))");
                try {
                    Thread.sleep(60000);
                } catch (InterruptedException e) {
                    Thread.currentThread().interrupt();
                    return;
                }
            }
        }, "ledger-loop").start();
    }
}
