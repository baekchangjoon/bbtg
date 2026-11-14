package com.example.eclipse;

import java.io.InputStream;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Properties;

/** F9 fixture: 1회 실행형(one_shot). 트랜잭션 안에서 DB 쓰기와 HTTP 1회 호출 후 종료한다. */
public class OneShotMain {
    public static void main(String[] args) throws Exception {
        Properties props = new Properties();
        try (InputStream in = OneShotMain.class.getClassLoader().getResourceAsStream("app.properties")) {
            props.load(in);
        }
        try (Connection connection = DriverManager.getConnection(props.getProperty("db.url"), props.getProperty("db.user"), props.getProperty("db.password"))) {
            connection.setAutoCommit(false);
            if (exists(connection, "oneshot_marker")) {
                connection.rollback();
                System.exit(2);
            }
            String payload = "";
            try (PreparedStatement statement = connection.prepareStatement("SELECT payload FROM oneshot_input ORDER BY id LIMIT 1");
                 ResultSet resultSet = statement.executeQuery()) {
                if (resultSet.next()) {
                    payload = resultSet.getString(1);
                }
            }
            try (PreparedStatement statement = connection.prepareStatement("INSERT INTO oneshot_result (payload) VALUES (?)")) {
                statement.setString(1, payload);
                statement.executeUpdate();
            }
            HttpURLConnection http = (HttpURLConnection) new URL(props.getProperty("partner.base-url") + "/export").openConnection();
            http.setRequestMethod("POST");
            http.setDoOutput(true);
            try (OutputStream out = http.getOutputStream()) {
                out.write(payload.getBytes(StandardCharsets.UTF_8));
            }
            int status = http.getResponseCode();
            if (status >= 300) {
                connection.rollback();
                System.exit(3);
            }
            connection.commit();
        }
        System.out.println(Messages.DONE);
        System.exit(0);
    }

    static boolean exists(Connection connection, String table) throws SQLException {
        try (PreparedStatement statement = connection.prepareStatement("SELECT 1 FROM " + table + " LIMIT 1");
             ResultSet resultSet = statement.executeQuery()) {
            return resultSet.next();
        }
    }
}
