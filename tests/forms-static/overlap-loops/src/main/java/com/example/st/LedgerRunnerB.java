package com.example.st;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class LedgerRunnerB implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    public LedgerRunnerB(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) {
        new Thread(this::loop, "ledger-b").start();
    }

    private void loop() {
        while (true) {
            jdbcTemplate.update("INSERT INTO ledger (source, at) VALUES ('B', NOW(3))");
            try {
                Thread.sleep(1000);
            } catch (InterruptedException e) {
                return;
            }
        }
    }
}
