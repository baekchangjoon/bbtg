package com.example.st;

import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.jdbc.core.JdbcTemplate;

public class SpringExecutorApp {
    public static void main(String[] args) {
        AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(PlainConfig.class);
        JdbcTemplate jdbcTemplate = ctx.getBean(JdbcTemplate.class);
        ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor();
        scheduler.scheduleWithFixedDelay(new Ticker(jdbcTemplate), 600000L, 600000L, TimeUnit.MILLISECONDS);
        System.out.println("spring executor app started");
    }

    static class Ticker implements Runnable {
        private final JdbcTemplate jdbcTemplate;

        Ticker(JdbcTemplate jdbcTemplate) {
            this.jdbcTemplate = jdbcTemplate;
        }

        @Override
        public void run() {
            jdbcTemplate.update("INSERT INTO spring_tick (at) VALUES (NOW(3))");
        }
    }
}
