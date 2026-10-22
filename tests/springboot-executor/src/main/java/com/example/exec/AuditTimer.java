package com.example.exec;

import jakarta.annotation.PostConstruct;
import java.util.Timer;
import java.util.TimerTask;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class AuditTimer {
    private final JdbcTemplate jdbcTemplate;

    public AuditTimer(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void init() {
        TimerTask task = new TimerTask() {
            @Override
            public void run() {
                jdbcTemplate.update("INSERT INTO audit_log (created_at) VALUES (NOW(3))");
            }
        };
        new Timer("audit", true).scheduleAtFixedRate(task, 600000L, 600000L);
    }
}
