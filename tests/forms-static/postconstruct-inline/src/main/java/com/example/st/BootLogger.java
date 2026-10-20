package com.example.st;

import jakarta.annotation.PostConstruct;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class BootLogger {
    private final JdbcTemplate jdbcTemplate;

    public BootLogger(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void init() throws InterruptedException {
        while (true) {
            jdbcTemplate.update("INSERT INTO boot_log (at) VALUES (NOW(3))");
            Thread.sleep(1000);
        }
    }
}
