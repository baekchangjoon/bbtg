package com.example.jx;

import java.io.IOException;
import java.io.InputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Optional;
import java.util.Properties;
import java.util.Timer;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;

/** F8 fixture: main 안에 등록 사이트 7개(@1~@7). 사이트 순서와 줄은 하네스가 단언하는 계약이다. */
public class Main {
    public static void main(String[] args) throws Exception {
        ScheduledExecutorService exec = Executors.newScheduledThreadPool(4);
        long tickInitialMs = Long.parseLong(System.getProperty("tick.initial.ms", "600000"));
        long tickPeriodMs = Long.parseLong(System.getProperty("tick.period.ms", "600000"));
        exec.scheduleAtFixedRate(Main::tick, tickInitialMs, tickPeriodMs, TimeUnit.MILLISECONDS);
        long syncInitialMs = Long.parseLong(Optional.ofNullable(System.getenv("SYNC_INITIAL_MS")).orElse("600000"));
        long syncPeriodMs = Long.parseLong(Optional.ofNullable(System.getenv("SYNC_PERIOD_MS")).orElse("600000"));
        exec.scheduleAtFixedRate(Main::sync, syncInitialMs, syncPeriodMs, TimeUnit.MILLISECONDS);
        Properties appProps = new Properties();
        try (InputStream in = Main.class.getClassLoader().getResourceAsStream("app.properties")) {
            appProps.load(in);
        }
        long exportInitialMs = Long.parseLong(appProps.getProperty("export.initial.ms"));
        long exportPeriodMs = Long.parseLong(appProps.getProperty("export.period.ms"));
        exec
        .scheduleAtFixedRate(Main::export, exportInitialMs, exportPeriodMs, TimeUnit.MILLISECONDS);
        new Timer("cleanup", true).scheduleAtFixedRate(new CleanupTask(), 1800000L, 1800000L);
        Runnable failTask = Main::runFailTask;
        exec.scheduleAtFixedRate(failTask, 600, 600, TimeUnit.SECONDS);
        Timer timer = new Timer("pair");
        timer.scheduleAtFixedRate(new PairTaskA(), 1800000L, 1800000L);
        timer.scheduleAtFixedRate(new PairTaskB(), 1800000L, 1800000L);
        System.out.println("executor app started");
        Thread.currentThread().join();
    }

    static Connection connect() throws SQLException {
        return DriverManager.getConnection(
                System.getProperty("db.url", "jdbc:mysql://localhost:3306/app"),
                System.getProperty("db.user", "app"),
                System.getProperty("db.password", "app"));
    }

    static void tick() {
        try (Connection connection = connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO tick_log (created_at) VALUES (NOW(3))")) {
            statement.executeUpdate();
        } catch (SQLException e) {
            e.printStackTrace();
        }
    }

    static void sync() {
        String baseUrl = System.getenv("PARTNER_URL");
        try (Connection connection = connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO sync_log (created_at) VALUES (NOW(3))")) {
            statement.executeUpdate();
        } catch (SQLException e) {
            e.printStackTrace();
        }
        if (baseUrl == null) {
            return;
        }
        try {
            HttpClient.newHttpClient().send(HttpRequest.newBuilder(URI.create(baseUrl + "/sync"))
                    .POST(HttpRequest.BodyPublishers.ofString("{}")).build(), HttpResponse.BodyHandlers.discarding());
        } catch (IOException e) {
            e.printStackTrace();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
        }
    }

    static void export() {
        try (Connection connection = connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO export_log (created_at) VALUES (NOW(3))")) {
            statement.executeUpdate();
        } catch (SQLException e) {
            e.printStackTrace();
        }
    }

    /** 536b: 매 실행 시도 기록을 쓰고, 오류 표식 행이 있으면 예외 — STPE 는 이 작업의 이후 실행을 멈춘다. */
    static void runFailTask() {
        boolean marked;
        try (Connection connection = connect()) {
            try (PreparedStatement attempt = connection.prepareStatement("INSERT INTO fail_attempt (created_at) VALUES (NOW(3))")) {
                attempt.executeUpdate();
            }
            try (PreparedStatement marker = connection.prepareStatement("SELECT 1 FROM fail_marker LIMIT 1");
                 ResultSet rows = marker.executeQuery()) {
                marked = rows.next();
            }
        } catch (SQLException e) {
            throw new IllegalStateException(e);
        }
        if (marked) {
            throw new IllegalStateException("fail_marker present");
        }
    }
}
