package com.example.settle.schedule;

import java.sql.Timestamp;
import java.time.Instant;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Async;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class ReportMailer {
    private final JdbcTemplate jdbc;

    public ReportMailer(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Scheduled(cron = "${app.report.cron}")
    @Async
    public void sendAsync() throws InterruptedException {
        Thread.sleep(500);
        jdbc.update("INSERT INTO REPORT(kind, body, created_at) VALUES ('mail', 'daily', ?)", Timestamp.from(Instant.now()));
    }
}
