package com.example.mm.cron;

import com.example.mm.common.Money;
import it.sauronsoftware.cron4j.Scheduler;
import java.math.BigDecimal;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Optional;

/** F9 fixture: cron4j schedule 호출 3개. 등록 순서 @0~@2와 호출당 한 줄은 하네스가 단언하는 계약이다. */
public class Cron4jMain {
    public static void main(String[] args) throws Exception {
        Scheduler s = new Scheduler();
        s.schedule("0 3 * * *", new ArchiveTask());
        s.schedule(Optional.ofNullable(System.getenv("PURGE_CRON")).orElse("0 4 * * *"), new PurgeJob());
        s.schedule("* * * * *", () -> auditInsert());
        s.start();
        System.out.println("money scale " + Money.scale(BigDecimal.ONE));
        System.out.println("cron4j app started");
        Thread.currentThread().join();
    }

    static void auditInsert() {
        try {
            insert("c4j_audit_log");
        } catch (SQLException e) {
            e.printStackTrace();
        }
    }

    static Connection connect() throws SQLException {
        return DriverManager.getConnection(
                System.getProperty("db.url", "jdbc:mysql://localhost:3306/mmdb"),
                System.getProperty("db.user", "mm_user"),
                System.getProperty("db.password", "mm_pass"));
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
