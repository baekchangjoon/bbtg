package com.example.order.blackbox;

import io.restassured.RestAssured;
import io.restassured.http.ContentType;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;

import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.Map;

import static org.hamcrest.Matchers.equalTo;
import static org.junit.jupiter.api.Assertions.*;

@TestInstance(TestInstance.Lifecycle.PER_METHOD)
@Execution(ExecutionMode.CONCURRENT)
class OrderBlackBoxTest {

    private static final String BASE_URL = System.getProperty("test.server.url", "http://localhost:8080");
    private static Connection dbConnection;

    @BeforeAll
    static void setup() throws Exception {
        dbConnection = DriverManager.getConnection(
            System.getProperty("test.db.url", "jdbc:mysql://localhost:3306/orderdb"),
            System.getProperty("test.db.user", "test"),
            System.getProperty("test.db.password", "test")
        );
    }

    @AfterAll
    static void cleanup() throws Exception {
        if (dbConnection != null) dbConnection.close();
    }

    // 실행 단위 난수 접두어 — 같은 스위트를 동시에 2회 실행해도 서로의 데이터를 지우지 않는다
    private static final String RUN_ID = System.getProperty("test.run.id",
        Long.toHexString(java.util.UUID.randomUUID().getMostSignificantBits() & 0xFFFFFFL));

    // 메서드별 고유 ID 생성 (실행 단위 난수 + 메서드명 해시)
    private String testId(TestInfo info) {
        return String.format("T%s%06d", RUN_ID,
            Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000);
    }

    @Test
    void happyPath_createOrder_success(TestInfo info) throws Exception {
        String id = testId(info);
        Map<String, String> params = Map.of("ORDER_ID", "ORD" + id, "PHONE", "010" + id.substring(0, 8));

        // 방어적 teardown → setup (멱등성 보장)
        executeSqlTemplate(dbConnection, "sql/order-teardown.sql", params);
        executeSqlTemplate(dbConnection, "sql/order-setup.sql", params);

        try {
            RestAssured.given()
                .baseUri(BASE_URL)
                .contentType(ContentType.JSON)
                .body("{\"orderId\":\"" + params.get("ORDER_ID") + "\",\"giftNo\":\"G001\",\"amount\":1000}")
            .when()
                .post("/order/create")
            .then()
                .statusCode(200)
                .body("ResultCode", equalTo("0000"));
        } finally {
            executeSqlTemplate(dbConnection, "sql/order-teardown.sql", params);
        }
    }

    private static void executeSqlTemplate(Connection conn, String resourcePath, Map<String, String> params) {
        try (InputStream is = OrderBlackBoxTest.class
                .getClassLoader().getResourceAsStream(resourcePath);
             Statement stmt = conn.createStatement()) {
            String sql = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            for (var entry : params.entrySet()) {
                sql = sql.replace("${" + entry.getKey() + "}", entry.getValue());
            }
            for (String line : sql.split("\n")) {
                String trimmed = line.trim();
                if (trimmed.startsWith("--") || trimmed.isEmpty()) continue;
                if (trimmed.endsWith(";")) trimmed = trimmed.substring(0, trimmed.length() - 1);
                if (!trimmed.isEmpty()) stmt.execute(trimmed);
            }
        } catch (Exception e) {
            throw new RuntimeException("SQL template execution failed: " + resourcePath, e);
        }
    }
}
