package com.example.cu;

import com.cronutils.model.CronType;
import com.cronutils.model.definition.CronDefinition;
import com.cronutils.model.definition.CronDefinitionBuilder;
import com.cronutils.model.time.ExecutionTime;
import com.cronutils.parser.CronParser;
import java.io.InputStream;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Duration;
import java.time.ZonedDateTime;
import java.util.Properties;

/** F9 fixture: cron-utils 루프 3개. 등록 순서 report@0, audit@1, settle@2는 하네스가 단언하는 계약이다. */
public class ReportMain {
    private static Properties props = new Properties();

    public static void main(String[] args) throws Exception {
        try (InputStream in = ReportMain.class.getClassLoader().getResourceAsStream("app.properties")) {
            props.load(in);
        }
        connect().close();
        CronDefinition definition = CronDefinitionBuilder.instanceDefinitionFor(CronType.UNIX);
        CronParser parser = new CronParser(definition);
        startDaemon("report", () -> reportLoop(parser, props.getProperty("report.cron")));
        startDaemon("audit", () -> auditLoop(parser));
        System.out.println("cron-utils app started");
        settleLoop(parser);
    }

    static void startDaemon(String name, Runnable body) {
        Thread thread = new Thread(body, name);
        thread.setDaemon(true);
        thread.start();
    }

    static void reportLoop(CronParser parser, String expression) {
        try {
            ExecutionTime et = ExecutionTime.forCron(parser.parse(expression));
            while (true) {
                Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow();
                Thread.sleep(d.toMillis());
                try {
                    report();
                } catch (Exception e) {
                    insert("report_error");
                }
            }
        } catch (Exception e) {
            e.printStackTrace();
        }
    }

    static void report() throws SQLException {
        insert("report_attempt");
        if (exists("report_marker")) {
            throw new IllegalStateException("report failed");
        }
        insert("report_log");
    }

    static void settleLoop(CronParser parser) throws Exception {
        ExecutionTime et = ExecutionTime.forCron(parser.parse("0 2 * * *"));
        while (true) {
            Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow();
            Thread.sleep(d.toMillis());
            settle();
        }
    }

    static void settle() throws SQLException {
        insert("settle_attempt");
        if (exists("settle_marker")) {
            throw new IllegalStateException("settle failed");
        }
        insert("settle_result");
    }

    static void auditLoop(CronParser parser) {
        try {
            ExecutionTime et = ExecutionTime.forCron(parser.parse("* * * * *"));
            while (true) {
                Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow();
                Thread.sleep(d.toMillis());
                try {
                    insert("audit_log");
                } catch (Exception e) {
                    e.printStackTrace();
                }
            }
        } catch (Exception e) {
            e.printStackTrace();
        }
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
