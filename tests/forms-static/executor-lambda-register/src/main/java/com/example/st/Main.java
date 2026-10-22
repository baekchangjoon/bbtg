package com.example.st;

import java.sql.Connection;
import java.sql.DriverManager;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

public class Main {
    public static void main(String[] args) {
        ScheduledExecutorService bootstrap = Executors.newSingleThreadScheduledExecutor();
        ScheduledExecutorService scheduler = Executors.newSingleThreadScheduledExecutor();
        bootstrap.execute(() -> scheduler.scheduleAtFixedRate(Main::tick, 600000L, 600000L, TimeUnit.MILLISECONDS));
        System.out.println("lambda executor app started");
    }

    static void tick() {
        try (Connection connection = DriverManager.getConnection(System.getProperty("db.url"))) {
            connection.createStatement().executeUpdate("INSERT INTO lambda_log (at) VALUES (NOW(3))");
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
