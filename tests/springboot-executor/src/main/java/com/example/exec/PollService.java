package com.example.exec;

import jakarta.annotation.PostConstruct;
import jakarta.annotation.PreDestroy;
import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

@Component
public class PollService {
    private final JdbcTemplate jdbcTemplate;
    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(3)).build();
    private final ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor();

    @Value("${app.poll.initial-ms:600000}")
    private long initialMs;

    @Value("${app.poll.period-ms:600000}")
    private long periodMs;

    @Value("${partner.base-url}")
    private String baseUrl;

    public PollService(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @PostConstruct
    public void start() {
        scheduler.scheduleWithFixedDelay(this::poll, initialMs, periodMs, TimeUnit.MILLISECONDS);
    }

    public void poll() {
        jdbcTemplate.update("INSERT INTO poll_log (created_at) VALUES (NOW(3))");
        try {
            http.send(HttpRequest.newBuilder(URI.create(baseUrl + "/poll")).timeout(Duration.ofSeconds(5))
                    .header("Content-Type", "application/json").POST(HttpRequest.BodyPublishers.ofString("{}")).build(),
                    HttpResponse.BodyHandlers.discarding());
        } catch (IOException e) {
            // 외부 호출 실패는 다음 주기에 다시 시도한다.
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    @PreDestroy
    public void stop() {
        scheduler.shutdownNow();
    }
}
