package com.example.legacy;

import it.sauronsoftware.cron4j.Scheduler;
import it.sauronsoftware.cron4j.Task;
import it.sauronsoftware.cron4j.TaskExecutionContext;
import java.io.IOException;
import java.io.InputStream;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.util.Properties;

/** F9 fixture(cron4j): 하드코딩 크론 "0 3 * * *" 와, 같은 JVM 에 동거하는 매분 작업. */
public class CronMain {
    public static void main(String[] args) throws Exception {
        Scheduler scheduler = new Scheduler();
        scheduler.schedule("0 3 * * *", new NightlyTask());
        scheduler.schedule("* * * * *", new AuditTask());
        scheduler.start();
        System.out.println("legacy cron app started");
        Thread.currentThread().join();
    }

    static void insert(String table) throws SQLException, IOException {
        Properties props = new Properties();
        try (InputStream in = CronMain.class.getClassLoader().getResourceAsStream("app.properties")) {
            props.load(in);
        }
        try (Connection connection = DriverManager.getConnection(
                System.getProperty("db.url", props.getProperty("db.url")),
                System.getProperty("db.user", props.getProperty("db.user")),
                System.getProperty("db.password", props.getProperty("db.password")));
             PreparedStatement statement = connection.prepareStatement("INSERT INTO " + table + " (created_at) VALUES (NOW())")) {
            statement.executeUpdate();
        }
    }

    static class NightlyTask extends Task {
        @Override
        public void execute(TaskExecutionContext context) throws RuntimeException {
            try {
                insert("legacy_nightly_log");
            } catch (SQLException e) {
                throw new IllegalStateException(e);
            } catch (IOException e) {
                throw new IllegalStateException(e);
            }
        }
    }

    static class AuditTask extends Task {
        @Override
        public void execute(TaskExecutionContext context) throws RuntimeException {
            try {
                insert("legacy_audit_log");
            } catch (SQLException e) {
                e.printStackTrace();
            } catch (IOException e) {
                e.printStackTrace();
            }
        }
    }
}
