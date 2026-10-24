package com.example.hrc;

import java.io.InputStream;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.LocalDate;
import java.time.LocalTime;
import java.time.format.DateTimeFormatter;
import java.util.Properties;

/** F9 fixture: 설정(close.time)으로 정한 시각을 비교하는 루프. 예외는 잡아 오류 행을 남긴다. */
public class HrcMain {
    private static Properties props = new Properties();

    public static void main(String[] args) throws Exception {
        try (InputStream in = HrcMain.class.getClassLoader().getResourceAsStream("app.properties")) {
            props.load(in);
        }
        String closeTime = props.getProperty("close.time");
        System.out.println("hand-rolled-config app started");
        LocalDate lastRun = null;
        while (true) {
            String t = LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm"));
            if (t.equals(closeTime) && !LocalDate.now().equals(lastRun)) {
                lastRun = LocalDate.now();
                try {
                    close();
                } catch (Exception e) {
                    insert("hrc_error");
                }
            }
            Thread.sleep(1000);
        }
    }

    static void close() throws SQLException {
        if (exists("hrc_marker")) {
            throw new IllegalStateException("close failed");
        }
        insert("hrc_close");
    }

    static Connection connect() throws SQLException {
        return DriverManager.getConnection(props.getProperty("db.url"), props.getProperty("db.user"), props.getProperty("db.password"));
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
