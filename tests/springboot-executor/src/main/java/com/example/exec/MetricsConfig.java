package com.example.exec;

import java.time.Duration;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.SchedulingConfigurer;
import org.springframework.scheduling.config.ScheduledTaskRegistrar;

@Configuration
public class MetricsConfig implements SchedulingConfigurer {
    private final Environment env;
    private final JdbcTemplate jdbcTemplate;

    public MetricsConfig(Environment env, JdbcTemplate jdbcTemplate) {
        this.env = env;
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void configureTasks(ScheduledTaskRegistrar registrar) {
        registrar.addFixedRateTask(this::tick, Duration.ofMillis(env.getProperty("metrics.rate-ms", Long.class, 600000L)));
    }

    public void tick() {
        jdbcTemplate.update("INSERT INTO metrics_log (created_at) VALUES (NOW(3))");
    }
}
