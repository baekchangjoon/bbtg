package com.example.jq;

import java.io.IOException;
import java.io.InputStream;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.SQLException;
import java.util.Properties;

/** 업무 JDBC 접속. quartz-jdbc.properties 의 Quartz 데이터소스 키(URL·user·password)를 그대로 읽는다. */
final class LedgerDb {
    private LedgerDb() {
    }

    static Connection connect() throws SQLException {
        Properties props = new Properties();
        try (InputStream in = LedgerDb.class.getClassLoader().getResourceAsStream("quartz-jdbc.properties")) {
            props.load(in);
        } catch (IOException e) {
            throw new SQLException("cannot read quartz-jdbc.properties", e);
        }
        return DriverManager.getConnection(
                props.getProperty("org.quartz.dataSource.main.URL"),
                props.getProperty("org.quartz.dataSource.main.user"),
                props.getProperty("org.quartz.dataSource.main.password"));
    }
}
