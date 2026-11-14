package com.example.legacy;

import java.io.IOException;
import java.io.InputStream;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.util.Properties;
import java.util.Timer;
import java.util.TimerTask;

/** F8 fixture(Timer): 상주형. java.util.Timer 에 TimerTask 하나를 고정 주기로 등록한다. */
public class TimerMain {
    public static void main(String[] args) throws Exception {
        Timer timer = new Timer("legacy-timer");
        timer.scheduleAtFixedRate(new ExportTask(), 1800000L, 1800000L);
        System.out.println("legacy timer app started");
        Thread.currentThread().join();
    }

    static Connection connect() throws SQLException, IOException {
        Properties props = new Properties();
        try (InputStream in = TimerMain.class.getClassLoader().getResourceAsStream("app.properties")) {
            props.load(in);
        }
        return DriverManager.getConnection(
                System.getProperty("db.url", props.getProperty("db.url")),
                System.getProperty("db.user", props.getProperty("db.user")),
                System.getProperty("db.password", props.getProperty("db.password")));
    }

    static class ExportTask extends TimerTask {
        @Override
        public void run() {
            try (Connection connection = connect();
                 PreparedStatement statement = connection.prepareStatement("INSERT INTO legacy_timer_log (created_at) VALUES (NOW())")) {
                statement.executeUpdate();
            } catch (SQLException e) {
                e.printStackTrace();
            } catch (IOException e) {
                e.printStackTrace();
            }
        }
    }
}
