package com.example.ce;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Duration;
import java.time.LocalDateTime;
import org.springframework.scheduling.support.CronExpression;

/** F9 fixture: spring-context 6.x의 CronExpression으로 직접 계산하는 루프(컨텍스트 없음). 판정은 form unknown. */
public class CeMain {
    public static void main(String[] args) throws Exception {
        CronExpression cron = CronExpression.parse("0 0 2 * * *");
        while (true) {
            LocalDateTime next = cron.next(LocalDateTime.now());
            Thread.sleep(Duration.between(LocalDateTime.now(), next).toMillis());
            purge();
        }
    }

    static void purge() throws SQLException {
        try (Connection connection = DriverManager.getConnection(
                System.getProperty("db.url", "jdbc:mysql://localhost:3306/app"),
                System.getProperty("db.user", "app"),
                System.getProperty("db.password", "app"));
             PreparedStatement statement = connection.prepareStatement("INSERT INTO purge_log (created_at) VALUES (NOW())")) {
            statement.executeUpdate();
        }
    }
}
