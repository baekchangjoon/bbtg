package com.example.hr;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Timestamp;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.temporal.ChronoUnit;

/** F9 fixture: 시각 비교 루프(hand_rolled). 기동 하트비트는 앱 시계 원복 관측용(spec 7.4). */
public class HrMain {
    private static final LocalTime TARGET = LocalTime.of(2, 0);

    public static void main(String[] args) throws Exception {
        heartbeat();
        System.out.println("hand-rolled app started");
        LocalDate lastRun = null;
        while (true) {
            LocalTime now = LocalTime.now();
            if (now.truncatedTo(ChronoUnit.MINUTES).equals(TARGET) && !LocalDate.now().equals(lastRun)) {
                lastRun = LocalDate.now();
                close();
            }
            Thread.sleep(1000);
        }
    }

    static void heartbeat() throws SQLException {
        try (Connection connection = connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO hr_heartbeat (started_at) VALUES (?)")) {
            statement.setTimestamp(1, Timestamp.valueOf(LocalDateTime.now()));
            statement.executeUpdate();
        }
    }

    static void close() throws SQLException {
        insert("hr_attempt");
        if (exists("hr_marker")) {
            throw new IllegalStateException("close failed");
        }
        insert("hr_close");
    }

    static Connection connect() throws SQLException {
        return DriverManager.getConnection(
                System.getProperty("db.url", "jdbc:mysql://localhost:3306/app"),
                System.getProperty("db.user", "app"),
                System.getProperty("db.password", "app"));
    }

    static void insert(String table) throws SQLException {
        try (Connection connection = connect();
             PreparedStatement statement = connection.prepareStatement("INSERT INTO " + table + " (created_at) VALUES (NOW())")) {
            statement.executeUpdate();
        }
    }

    static boolean exists(String table) throws SQLException {
        try (Connection connection = connect();
             PreparedStatement statement = connection.prepareStatement("SELECT 1 FROM " + table + " LIMIT 1");
             ResultSet resultSet = statement.executeQuery()) {
            return resultSet.next();
        }
    }
}
