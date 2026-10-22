package com.example.exec;

import java.time.Duration;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.SchedulingConfigurer;
import org.springframework.scheduling.config.ScheduledTaskRegistrar;

/** 하드코딩 주기의 SchedulingConfigurer — 재정의 수단이 없어 trigger_unavailable: 이 기대값(spec §1.5). */
@Configuration
public class TickConfig implements SchedulingConfigurer {
    private final JdbcTemplate jdbcTemplate;

    public TickConfig(JdbcTemplate jdbcTemplate) {
        this.jdbcTemplate = jdbcTemplate;
    }

    @Override
    public void configureTasks(ScheduledTaskRegistrar registrar) {
        registrar.addFixedRateTask(this::tick, Duration.ofMinutes(10));
    }

    public void tick() {
        jdbcTemplate.update("INSERT INTO tick_log (created_at) VALUES (NOW(3))");
    }
}
