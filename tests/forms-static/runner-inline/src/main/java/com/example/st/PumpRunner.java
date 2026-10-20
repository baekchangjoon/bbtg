package com.example.st;

import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.annotation.Order;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
@Order(1)
public class PumpRunner implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    public PumpRunner(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) throws InterruptedException {
        while (true) {
            jdbcTemplate.update("INSERT INTO pump_log (at) VALUES (NOW(3))");
            Thread.sleep(1000);
        }
    }
}
