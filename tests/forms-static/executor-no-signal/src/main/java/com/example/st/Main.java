package com.example.st;

import java.sql.Connection;
import java.sql.DriverManager;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class Main {
    public static void main(String[] args) throws Exception {
        ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor();
        scheduler.scheduleAtFixedRate(Main::tick, Long.getLong("tick.period.ms", 600000L), Long.getLong("tick.period.ms", 600000L), TimeUnit.MILLISECONDS);
    }

    static void tick() {
        try (Connection connection = DriverManager.getConnection(System.getProperty("db.url"))) {
            connection.createStatement().executeUpdate("INSERT INTO quiet_log (at) VALUES (NOW(3))");
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
