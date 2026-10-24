package com.example.cx;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalTime;

/** F9 fixture: 앱 범위 밖 패키지(com.vendor.timeutil)에서 시각을 읽는 hand_rolled 루프(trigger_unavailable). */
public class VendorClockMain {
    public static void main(String[] args) throws Exception {
        System.out.println("cron-unsupported vendor-clock app started");
        while (true) {
            LocalTime now = com.vendor.timeutil.WallClock.now();
            if (now.equals(LocalTime.of(2, 0))) {
                close();
            }
            Thread.sleep(1000);
        }
    }

    static void close() throws SQLException {
        try (Connection connection = DriverManager.getConnection(
                System.getProperty("db.url", "jdbc:mysql://localhost:3306/app"),
                System.getProperty("db.user", "app"),
                System.getProperty("db.password", "app"));
             PreparedStatement statement = connection.prepareStatement("INSERT INTO cx_close (created_at) VALUES (NOW())")) {
            statement.executeUpdate();
        }
    }
}
