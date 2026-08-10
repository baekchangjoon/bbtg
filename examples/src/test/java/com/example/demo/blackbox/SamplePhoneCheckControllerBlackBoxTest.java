/**
 * Black-Box API Integration Test
 *
 * @target-controller SamplePhoneCheckController
 *   (src/main/java/com/example/demo/domain/demo/controller/SamplePhoneCheckController.java)
 * @target-api POST /user/phone/check
 */
package com.example.demo.blackbox;

import io.restassured.RestAssured;
import io.restassured.http.ContentType;
import org.junit.jupiter.api.*;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;

import javax.crypto.Cipher;
import javax.crypto.spec.SecretKeySpec;
import java.io.InputStream;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.sql.*;
import java.util.Base64;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import static org.hamcrest.Matchers.equalTo;
import static org.junit.jupiter.api.Assertions.*;

@TestInstance(TestInstance.Lifecycle.PER_METHOD)
@Execution(ExecutionMode.CONCURRENT)
class SamplePhoneCheckControllerBlackBoxTest {

    private static final String BASE_URL = System.getProperty("test.server.url", "http://localhost:8080/DemoOpenApi");
    private static final String WIREMOCK_ADMIN = System.getProperty("test.wiremock.url", "http://localhost:9090") + "/__admin";

    // AES256 암호화 키 (32바이트)
    private static final String ENC_KEY = "01234567890123456789012345678901";

    private static final String DB_URL = System.getProperty("test.db.url", "jdbc:mysql://localhost:13306/DEMO?allowPublicKeyRetrieval=true&useSSL=false");
    private static final String DB_USER = System.getProperty("test.db.user", "demo");
    private static final String DB_PASSWORD = System.getProperty("test.db.password", "test1234");
    private static final HttpClient httpClient = HttpClient.newHttpClient();

    private static Connection getDbConnection() throws Exception {
        return DriverManager.getConnection(DB_URL, DB_USER, DB_PASSWORD);
    }

    // 병렬 안전: resetAll() 사용 금지 — 각 메서드가 개별 stub을 등록/삭제

    // 메서드별 고유 ID 생성 (결정적 — 메서드명 기반)
    private String testId(TestInfo info) {
        return String.format("T%09d",
            Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000_000);
    }

    // 테스트별 고유 파라미터 맵 생성
    private Map<String, String> testParams(TestInfo info) {
        String id = testId(info);
        return Map.of(
            "PARTNER_SEQ", id,
            "CP_ID", "CP" + id,
            "ADMIN_ID", "ADM" + id,
            "API_ID", "API" + id,
            "ACCESS_KEY", "AK" + id,
            "SERVICE_ID", "SVC" + id,
            "PLAN_CODE_1", "P1" + id.substring(0, 8),
            "PLAN_CODE_2", "P2" + id.substring(0, 8)
        );
    }

    // ==================== Happy Path: Happy Path ====================

    @Test
    @DisplayName("happyPath_phoneCheck_success_01: 정상 PHONE 인증 - LTE 요금제")
    void happyPath_phoneCheck_success_01(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        List<String> stubIds = new ArrayList<>();
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-token.json"));
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-success.json"));
            String encPhone = encryptPhone("01012345678", ENC_KEY);

            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", encPhone)
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("success"))
                .body("ResultCode", equalTo("0000"))
                .body("ResultMessage", equalTo("이용 가능한 휴대폰번호입니다."));
        } finally {
            removeWireMockStubs(stubIds);
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    @Test
    @DisplayName("happyPath_phoneCheck_success_02: 정상 PHONE 인증 - 5G 요금제")
    void happyPath_phoneCheck_success_02(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        List<String> stubIds = new ArrayList<>();
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-token.json"));
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-success-5g.json"));
            String encPhone = encryptPhone("01098765432", ENC_KEY);

            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", encPhone)
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("success"))
                .body("ResultCode", equalTo("0000"))
                .body("ResultMessage", equalTo("이용 가능한 휴대폰번호입니다."));
        } finally {
            removeWireMockStubs(stubIds);
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    @Test
    @DisplayName("happyPath_phoneCheck_success_03: 정상 PHONE 인증 - 다른 번호")
    void happyPath_phoneCheck_success_03(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        List<String> stubIds = new ArrayList<>();
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-token.json"));
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-success.json"));
            String encPhone = encryptPhone("01011112222", ENC_KEY);

            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", encPhone)
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("success"))
                .body("ResultCode", equalTo("0000"))
                .body("ResultMessage", equalTo("이용 가능한 휴대폰번호입니다."));
        } finally {
            removeWireMockStubs(stubIds);
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    // ==================== Invalid Input: Validation ====================

    @Test
    @DisplayName("invalidInput_phoneCheck_code3026: PHONE 복호화 실패 (잘못된 암호문)")
    void invalidInput_phoneCheck_code3026(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", "INVALID_ENCRYPTED_PHONE")
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("fail"))
                .body("ResultCode", equalTo("6026"));
        } finally {
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    @Test
    @DisplayName("invalidInput_phoneCheck_code3001: PHONE이 전화번호 형식이 아닌 경우")
    void invalidInput_phoneCheck_code3001(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            String encPhone = encryptPhone("ABCDEFGHIJK", ENC_KEY);

            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", encPhone)
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("fail"))
                .body("ResultCode", equalTo("6001"));
        } finally {
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    // ==================== Error Path: Exception Path ====================

    @Test
    @DisplayName("errorPath_phoneCheck_code3202: ExtAuth 응답코드 75 (타사 번호)")
    void errorPath_phoneCheck_code3202(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        List<String> stubIds = new ArrayList<>();
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-token.json"));
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-fail-resp75.json"));
            String encPhone = encryptPhone("01012345678", ENC_KEY);

            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", encPhone)
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("fail"))
                .body("ResultCode", equalTo("6202"));
        } finally {
            removeWireMockStubs(stubIds);
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    @Test
    @DisplayName("errorPath_phoneCheck_code3107: 이용 불가 부가서비스 가입 (IS_SVC_AUTH=Y)")
    void errorPath_phoneCheck_code3107(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        List<String> stubIds = new ArrayList<>();
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-token.json"));
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-svc-auth-y.json"));
            String encPhone = encryptPhone("01012345678", ENC_KEY);

            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", encPhone)
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("fail"))
                .body("ResultCode", equalTo("6107"));
        } finally {
            removeWireMockStubs(stubIds);
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    @Test
    @DisplayName("errorPath_phoneCheck_code3019: 이용 불가 요금제 (DB에 없는 요금제)")
    void errorPath_phoneCheck_code3019(TestInfo info) throws Exception {
        Map<String, String> params = testParams(info);
        List<String> stubIds = new ArrayList<>();
        executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        executeSqlTemplate("sql/user-phone-check-setup.sql", params);
        try {
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-token.json"));
            stubIds.add(registerWireMockStub("wiremock/user-phone-check-extauth-noplan.json"));
            String encPhone = encryptPhone("01012345678", ENC_KEY);

            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .contentType(ContentType.URLENC)
                .header("Api-Id", params.get("API_ID"))
                .header("Access-Key", params.get("ACCESS_KEY"))
                .header("Service-Id", params.get("SERVICE_ID"))
                .formParam("phone", encPhone)
            .when()
                .post("/user/phone/check")
            .then().log().all()
                .statusCode(200)
                .body("Result", equalTo("fail"))
                .body("ResultCode", equalTo("6019"));
        } finally {
            removeWireMockStubs(stubIds);
            executeSqlTemplate("sql/user-phone-check-teardown.sql", params);
        }
    }

    @Test
    @DisplayName("errorPath_phoneCheck_authMissingHeaders: 인증 헤더 누락 시 4002")
    void errorPath_phoneCheck_authMissingHeaders() {
        // 인증 헤더가 없으므로 DB 데이터 불필요 — 병렬 안전
        RestAssured.given().log().all()
            .baseUri(BASE_URL)
            .contentType(ContentType.URLENC)
            .formParam("phone", "dummy")
        .when()
            .post("/user/phone/check")
        .then().log().all()
            .statusCode(401)
            .body("Result", equalTo("fail"))
            .body("ResultCode", equalTo("4002"));
    }

    @Test
    @DisplayName("errorPath_phoneCheck_authInvalidKey: 잘못된 인증키 시 4003")
    void errorPath_phoneCheck_authInvalidKey() {
        // 존재하지 않는 인증키 사용 — DB 데이터 불필요, 병렬 안전
        RestAssured.given().log().all()
            .baseUri(BASE_URL)
            .contentType(ContentType.URLENC)
            .header("Api-Id", "INVALID_API")
            .header("Access-Key", "INVALID_KEY")
            .header("Service-Id", "INVALID_SVC")
            .formParam("phone", "dummy")
        .when()
            .post("/user/phone/check")
        .then().log().all()
            .statusCode(401)
            .body("Result", equalTo("fail"))
            .body("ResultCode", equalTo("4003"));
    }

    // ==================== Utility Methods ====================

    private static String encryptPhone(String plainPhone, String key) throws Exception {
        byte[] keyBytes = key.getBytes(StandardCharsets.UTF_8);
        SecretKeySpec spec = new SecretKeySpec(keyBytes, "AES");
        Cipher cipher = Cipher.getInstance("AES");
        cipher.init(Cipher.ENCRYPT_MODE, spec);
        byte[] encrypted = cipher.doFinal(plainPhone.getBytes(StandardCharsets.UTF_8));
        String aesEncrypted = Base64.getEncoder().encodeToString(encrypted);
        return Base64.getEncoder().encodeToString(aesEncrypted.getBytes(StandardCharsets.UTF_8));
    }

    private static void executeSqlTemplate(String resourcePath, Map<String, String> params) {
        try (Connection conn = getDbConnection();
             InputStream is = SamplePhoneCheckControllerBlackBoxTest.class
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

    private static String registerWireMockStub(String resourcePath) throws Exception {
        try (InputStream is = SamplePhoneCheckControllerBlackBoxTest.class
                .getClassLoader().getResourceAsStream(resourcePath)) {
            String json = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            HttpResponse<String> resp = httpClient.send(
                HttpRequest.newBuilder()
                    .uri(URI.create(WIREMOCK_ADMIN + "/mappings"))
                    .header("Content-Type", "application/json")
                    .POST(HttpRequest.BodyPublishers.ofString(json))
                    .build(),
                HttpResponse.BodyHandlers.ofString()
            );
            // WireMock returns {"id":"<uuid>",...}
            String body = resp.body();
            int idx = body.indexOf("\"id\"");
            if (idx >= 0) {
                int start = body.indexOf("\"", idx + 4) + 1;
                int end = body.indexOf("\"", start);
                return body.substring(start, end);
            }
            return null;
        }
    }

    private static void removeWireMockStubs(List<String> stubIds) {
        for (String id : stubIds) {
            if (id == null) continue;
            try {
                httpClient.send(
                    HttpRequest.newBuilder()
                        .uri(URI.create(WIREMOCK_ADMIN + "/mappings/" + id))
                        .DELETE().build(),
                    HttpResponse.BodyHandlers.ofString()
                );
            } catch (Exception ignored) {}
        }
    }
}
