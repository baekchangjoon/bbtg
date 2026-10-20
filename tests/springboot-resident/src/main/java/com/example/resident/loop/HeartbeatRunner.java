package com.example.resident.loop;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class HeartbeatRunner implements ApplicationRunner {
    private final JdbcTemplate jdbcTemplate;

    @Value("${app.heartbeat.period-ms:120000}")
    private long periodMs;

    @Value("${app.node-name:node-1}")
    private String nodeName;

    public HeartbeatRunner(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void run(ApplicationArguments args) {
        Thread worker = new Thread(this::beat, "heartbeat");
        worker.start();
    }

    private void beat() {
        while (!Thread.currentThread().isInterrupted()) {
            jdbcTemplate.update("INSERT INTO heartbeat (node_name, beat_at) VALUES (?, NOW(3))", nodeName);
            try {
                Thread.sleep(periodMs);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
    }
}
