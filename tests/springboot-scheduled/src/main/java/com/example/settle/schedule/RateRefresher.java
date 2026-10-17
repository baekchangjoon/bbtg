package com.example.settle.schedule;

import java.math.BigDecimal;
import java.sql.Timestamp;
import java.time.Instant;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import com.example.settle.external.RateClient;

@Component
public class RateRefresher {
    private final RateClient rateClient;
    private final JdbcTemplate jdbc;

    public RateRefresher(RateClient rateClient, JdbcTemplate jdbc) {
        this.rateClient = rateClient;
        this.jdbc = jdbc;
    }

    @Scheduled(fixedDelayString = "${app.rate.delay}", initialDelayString = "${app.rate.initial}")
    public void refresh() {
        BigDecimal rate = rateClient.getRate("USD");
        Timestamp now = Timestamp.from(Instant.now());
        jdbc.update("INSERT INTO RATE_CACHE(currency, rate, refreshed_at) VALUES ('USD', ?, ?) "
                + "ON DUPLICATE KEY UPDATE rate = VALUES(rate), refreshed_at = VALUES(refreshed_at)", rate, now);
    }
}
