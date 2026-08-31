package com.example.order.blackbox;

import static io.restassured.RestAssured.given;
import static org.hamcrest.Matchers.equalTo;
import static org.hamcrest.Matchers.nullValue;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.restassured.http.ContentType;
import io.restassured.specification.RequestSpecification;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.HashMap;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInfo;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;

/**
 * Black-Box API Integration Test
 *
 * @target-controller OrderController (src/main/java/com/example/order/controller/OrderController.java)
 * @target-api GET /order/detail  (query: order_id, format(미사용))
 *
 * 생성 근거 산출물:
 *   .bbtg/artifacts/test-plan/OrderService_getOrderDetail.md (필수 2건)
 *   .bbtg/artifacts/invalid-input-plan/OrderService_getOrderDetail.md (RED orderId 변조 4건 + API 레벨 6건)
 *   .bbtg/artifacts/inspect-auth/order_detail.json (헤더 Api-Id/Access-Key/Service-Id, throw 1002~1006)
 *   .bbtg/artifacts/find-external-calls/OrderController_getOrderDetail.json (외부 연동 없음 → WireMock 불필요)
 *
 * Existing coverage: (없음 — scan-test-assets 결과 test_classes=[] , conventions.blackbox=null)
 *
 * 실측 계약 (2026-08-28, Docker 환경):
 *   - 성공: 200 {"Result":"success","ResultCode":"0000","OrderId":"<id>","Status":"PENDING","Amount":<int>}
 *   - 주문 없음 / STATUS=CANCELLED / STATUS=DELETED(mapper 에서 제외) / 숫자가 아닌 order_id: 200 {"Result":"fail","ResultCode":"2001"}
 *   - order_id 파라미터 자체가 없음 → IllegalArgumentException("2010") → 500 Spring 기본 에러 본문
 *   - 인증 실패(1002~1006) → 500 Spring 기본 에러 본문 (에러 코드 미포함 — ⚠️ 결함 보고: 분기 구분 불가)
 *   - order_id 가 10KB 이상이면 Tomcat 이 요청 자체를 400 으로 거절
 *
 * plan-tests 가 놓친 분기(수동 보강): "CANCELLED" → null → 2001, mapper 의 STATUS != 'DELETED' 필터
 */
@TestInstance(TestInstance.Lifecycle.PER_METHOD)
@Execution(ExecutionMode.CONCURRENT)
class OrderDetailGetBlackBoxTest {

    private static final String BASE_URL = System.getProperty("test.server.url", "http://localhost:8080");
    private static final String CONTEXT_PATH = "/OrderApi";
    private static final String API_PATH = CONTEXT_PATH + "/order/detail";

    private static final String DB_URL = System.getProperty("test.db.url", "jdbc:mysql://localhost:13306/orderdb");
    private static final String DB_USER = System.getProperty("test.db.user", "order_user");
    private static final String DB_PASSWORD = System.getProperty("test.db.password", "order_pass");

    private static final String SETUP_SQL = "sql/order-detail-get-setup.sql";
    private static final String TEARDOWN_SQL = "sql/order-detail-get-teardown.sql";

    private static final String ERROR_500 = "Internal Server Error";

    /**
     * 실행 단위 난수 접두어 — 같은 스위트를 동시에 2회 실행해도 서로의 데이터를 지우지 않는다.
     * CI에서 재현이 필요하면 -Dtest.run.id=<값> 으로 고정할 수 있다.
     */
    private static final String RUN_ID = System.getProperty("test.run.id",
            String.format("%06x", java.util.UUID.randomUUID().getMostSignificantBits() & 0xFFFFFFL));
    // ⚠️ Long.toHexString 은 선행 0 을 버려 RUN_ID 가 6자 미만이 될 수 있다 → 길이 경계 픽스처가 어긋난다 (실측 1건 실패). %06x 로 고정.

    // 메서드별 고유 ID 생성 (실행 단위 난수 + 메서드명 해시)
    private String testId(TestInfo info) {
        return String.format("T%s%06d", RUN_ID,
                Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000);
    }

    // 병렬 안전: 각 SQL 실행마다 독립 Connection 을 사용
    private static Connection getDbConnection() throws Exception {
        return DriverManager.getConnection(DB_URL, DB_USER, DB_PASSWORD);
    }

    // ------------------------------------------------------------------
    // Fixture (POST 테스트와 ID 범위 분리: PARTNER_SEQ/ORDER_ID 에 +100_000_000_000_000 오프셋)
    // ------------------------------------------------------------------
    private static final class Fixture {
        final String id;
        final long seq;          // PARTNER_SEQ
        final long orderId;      // ORDERS.ORDER_ID (명시 PK)
        final String phone;      // varchar(12)
        final String giftNo;     // varchar(20)
        final String apiId;
        final String accessKey;
        final String serviceId;
        final String cpId;
        final int amount;

        Fixture(String id, int amount) {
            this.id = id;
            long runNumber = Long.parseLong(RUN_ID, 16);
            int methodHash = Integer.parseInt(id.substring(id.length() - 6));
            this.seq = 100_000_000_000_000L + runNumber * 1_000_000L + methodHash;
            this.orderId = this.seq;
            this.phone = "010" + String.format("%08d", (runNumber % 100) * 1_000_000L + methodHash);
            this.giftNo = "G" + id;
            this.apiId = "API" + id;
            this.accessKey = "AK" + id;
            this.serviceId = "SVC" + id;
            this.cpId = "CP" + id;
            this.amount = amount;
        }

        Map<String, String> sqlParams(String orderStatus, String useYn, String keyType, String partnerStatus) {
            Map<String, String> params = new HashMap<>();
            params.put("ID", id);
            params.put("PARTNER_SEQ", Long.toString(seq));
            params.put("ORDER_ID", Long.toString(orderId));
            params.put("PHONE", phone);
            params.put("GIFT_NO", giftNo);
            params.put("AMOUNT", Integer.toString(amount));
            params.put("ORDER_STATUS", orderStatus);
            params.put("CP_ID", cpId);
            params.put("API_ID", apiId);
            params.put("ACCESS_KEY", accessKey);
            params.put("SERVICE_ID", serviceId);
            params.put("USE_YN", useYn);
            params.put("KEY_TYPE", keyType);
            params.put("PARTNER_STATUS", partnerStatus);
            return params;
        }
    }

    /** 방어적 teardown → setup. 주문 STATUS/AMOUNT 와 인증 상태값을 케이스별로 지정 */
    private static Fixture prepare(TestInfo info, int amount, String orderStatus,
                                   String useYn, String keyType, String partnerStatus) {
        Fixture fixture = new Fixture(String.format("T%s%06d", RUN_ID,
                Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000), amount);
        executeSqlTemplate(TEARDOWN_SQL, fixture.sqlParams(orderStatus, useYn, keyType, partnerStatus));
        executeSqlTemplate(SETUP_SQL, fixture.sqlParams(orderStatus, useYn, keyType, partnerStatus));
        return fixture;
    }

    private static Fixture prepare(TestInfo info, int amount, String orderStatus) {
        return prepare(info, amount, orderStatus, "Y", "S", "P");
    }

    private static void cleanup(Fixture fixture) {
        executeSqlTemplate(TEARDOWN_SQL, fixture.sqlParams("PENDING", "Y", "S", "P"));
    }

    private static RequestSpecification authed(Fixture fixture) {
        return given().log().ifValidationFails()
                .baseUri(BASE_URL)
                .header("Api-Id", fixture.apiId)
                .header("Access-Key", fixture.accessKey)
                .header("Service-Id", fixture.serviceId);
    }

    /** 조회 대상 행이 setup 값 그대로인지 확인 — GET 은 부수효과가 없어야 하며, 조회 경로가 살아 있음을 함께 증명 */
    private static void assertFixtureRowUnchanged(Fixture fixture, String expectedStatus) throws Exception {
        try (Connection conn = getDbConnection();
             PreparedStatement ps = conn.prepareStatement(
                     "SELECT PHONE, GIFT_NO, AMOUNT, STATUS, PARTNER_SEQ FROM ORDERS WHERE ORDER_ID = ?")) {
            ps.setLong(1, fixture.orderId);
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next(), "setup 이 심은 주문 행이 없다");
            assertEquals(fixture.phone, rs.getString("PHONE"));
            assertEquals(fixture.giftNo, rs.getString("GIFT_NO"));
            assertEquals(fixture.amount, rs.getInt("AMOUNT"));
            assertEquals(expectedStatus, rs.getString("STATUS"));
            assertEquals(fixture.seq, rs.getLong("PARTNER_SEQ"));
        }
    }

    private static void executeSqlTemplate(String resourcePath, Map<String, String> params) {
        try (Connection conn = getDbConnection();
             InputStream is = OrderDetailGetBlackBoxTest.class.getClassLoader().getResourceAsStream(resourcePath);
             Statement stmt = conn.createStatement()) {
            String sql = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            for (Map.Entry<String, String> entry : params.entrySet()) {
                sql = sql.replace("${" + entry.getKey() + "}", entry.getValue());
            }
            String withoutComments = java.util.Arrays.stream(sql.split("\n"))
                    .filter(line -> !line.trim().startsWith("--"))
                    .collect(java.util.stream.Collectors.joining("\n"));
            for (String statement : withoutComments.split(";")) {
                String trimmed = statement.trim();
                if (!trimmed.isEmpty()) stmt.execute(trimmed);
            }
        } catch (Exception e) {
            throw new RuntimeException("SQL template execution failed: " + resourcePath, e);
        }
    }

    // ==================================================================
    // Happy Path
    // ==================================================================

    /** test-plan: happyPath_branch_getOrderDetail_1 — PENDING 주문 조회 */
    @Test
    void happyPath_getOrderDetail_pendingOrder(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1500, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .body("OrderId", equalTo(Long.toString(f.orderId)))
                    .body("Status", equalTo("PENDING"))
                    .body("Amount", equalTo(1500));

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** COMPLETED 주문 — CANCELLED 분기(2001)와 판별되도록 다른 상태·금액 */
    @Test
    void happyPath_getOrderDetail_completedOrder(TestInfo info) throws Exception {
        Fixture f = prepare(info, 2500, "COMPLETED");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .body("OrderId", equalTo(Long.toString(f.orderId)))
                    .body("Status", equalTo("COMPLETED"))
                    .body("Amount", equalTo(2500));

            assertFixtureRowUnchanged(f, "COMPLETED");
        } finally {
            cleanup(f);
        }
    }

    /** format 파라미터는 읽기만 하고 응답에 영향이 없다 (AMOUNT 0 경계 포함) */
    @Test
    void happyPath_getOrderDetail_withFormatParamAndZeroAmount(TestInfo info) throws Exception {
        Fixture f = prepare(info, 0, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
                    .queryParam("format", "xml")
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .body("OrderId", equalTo(Long.toString(f.orderId)))
                    .body("Status", equalTo("PENDING"))
                    .body("Amount", equalTo(0));

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    // ==================================================================
    // Error Path — 비즈니스 분기 (모두 200 + ResultCode 2001, 분기는 setup 의 STATUS 로 판별)
    // ==================================================================

    /** OrderService.getOrderDetail: STATUS='CANCELLED' → null → 2001 (plan-tests 미검출 분기) */
    @Test
    void errorPath_cancelledOrder_code2001(TestInfo info) throws Exception {
        Fixture f = prepare(info, 3500, "CANCELLED");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue())
                    .body("Status", nullValue());

            assertFixtureRowUnchanged(f, "CANCELLED");   // 행은 그대로 있으나 응답에서 숨겨진다
        } finally {
            cleanup(f);
        }
    }

    /** OrderMapper.findByOrderId: STATUS='DELETED' 는 동적 SQL 로 제외 → null → 2001 */
    @Test
    void errorPath_deletedOrder_code2001(TestInfo info) throws Exception {
        Fixture f = prepare(info, 4500, "DELETED");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "DELETED");
        } finally {
            cleanup(f);
        }
    }

    /** 존재하지 않는 order_id → 2001 */
    @Test
    void errorPath_orderNotFound_code2001(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        long missingOrderId = f.orderId + 500_000_000_000L;
        try {
            authed(f)
                    .queryParam("order_id", missingOrderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    // ==================================================================
    // Error Path — 인증 (AuthInterceptor, 유의미성 규칙 (10))
    // ==================================================================

    /** 헤더 전부 생략 → "1002" → 500 (⚠️ setStatus(401) 이 500 으로 덮인다 — 결함 보고) */
    @Test
    void errorPath_auth_missingHeaders_code1002(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            given().log().ifValidationFails().baseUri(BASE_URL)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** DB 에 없는 Access-Key → "1003" → 500 */
    @Test
    void errorPath_auth_unknownAccessKey_code1003(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            given().log().ifValidationFails().baseUri(BASE_URL)
                    .header("Api-Id", f.apiId)
                    .header("Access-Key", "WRONG" + f.accessKey)
                    .header("Service-Id", f.serviceId)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** USE_YN='N' → "1004" → 500 */
    @Test
    void errorPath_auth_useYnN_code1004(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING", "N", "S", "P");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** KEY_TYPE='T' → "1005" → 500 */
    @Test
    void errorPath_auth_keyTypeT_code1005(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING", "Y", "T", "P");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** PARTNER.STATUS='D'(해지) → "1006" → 500 */
    @Test
    void errorPath_auth_partnerTerminated_code1006(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING", "Y", "S", "D");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    // ==================================================================
    // Invalid Input — orderId (invalid-input-plan: NULL/EMPTY/WHITE_SPACE/SPECIAL_CHAR)
    // ==================================================================

    /** test-plan: invalidInput_missing_orderId / invalid-input-plan: invalidInput_orderId_NULL — 파라미터 생략 → "2010" → 500 */
    @Test
    void invalidInput_orderId_NULL(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** order_id="" → null 이 아니므로 2010 을 타지 않고 조회 → 없음 → 2001 (⚠️ 빈 값 검증 부재) */
    @Test
    void invalidInput_orderId_EMPTY(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", "")
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** order_id="   " → 2001 */
    @Test
    void invalidInput_orderId_WHITE_SPACE(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", "   ")
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** SQL 인젝션 문자열 → 바인딩 파라미터라 조회 실패(2001)로 끝나고 행이 손상되지 않는다 */
    @Test
    void invalidInput_orderId_SPECIAL_CHAR(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", "'; DROP TABLE ORDERS --")
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** 숫자가 아닌 order_id → MySQL 이 bigint 비교에서 0 으로 캐스팅 → 없음 → 2001 (타입 검증 부재) */
    @Test
    void invalidInput_orderId_INVALID_FORMAT(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", "abc")
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    // ==================================================================
    // Invalid Input — API 레벨 변조 (invalid-input-plan API-Level Tampering 6건)
    // ==================================================================

    /** GET 에 빈 JSON body 를 실어도 무시되고 query 로 정상 조회된다 */
    @Test
    void invalidInput_api_emptyBody(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1200, "PENDING");
        try {
            authed(f)
                    .contentType(ContentType.JSON)
                    .body("")
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .body("OrderId", equalTo(Long.toString(f.orderId)))
                    .body("Amount", equalTo(1200));

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** 10KB 길이의 order_id → Tomcat 이 요청(URI 길이)을 400 으로 거절 */
    @Test
    void invalidInput_api_overflow(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", "9".repeat(10_240))
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(400);

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** XSS 문자열 order_id → 2001, 응답에 echo 되지 않는다 */
    @Test
    void invalidInput_api_xss(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", "<script>alert(1)</script>")
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("2001"))
                    .body("OrderId", nullValue());

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** Content-Type: application/x-www-form-urlencoded 는 GET 에서 무시된다 → 정상 조회 */
    @Test
    void invalidInput_api_badHeader(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1300, "PENDING");
        try {
            authed(f)
                    .header("Content-Type", "application/x-www-form-urlencoded")
                    .queryParam("order_id", f.orderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .body("OrderId", equalTo(Long.toString(f.orderId)))
                    .body("Amount", equalTo(1300));

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** order_id 를 두 번 보내면 request.getParameter 는 첫 값을 쓴다 (두 번째는 존재하지 않는 id) */
    @Test
    void invalidInput_api_structureTamper_duplicateParam(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1400, "PENDING");
        long missingOrderId = f.orderId + 500_000_000_000L;
        try {
            authed(f)
                    .queryParam("order_id", f.orderId, missingOrderId)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .body("OrderId", equalTo(Long.toString(f.orderId)))
                    .body("Amount", equalTo(1400));

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }

    /** POST /order/detail → 405 Method Not Allowed */
    @Test
    void invalidInput_api_wrongMethod(TestInfo info) throws Exception {
        Fixture f = prepare(info, 1000, "PENDING");
        try {
            authed(f)
                    .queryParam("order_id", f.orderId)
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(405)
                    .body("status", equalTo(405))
                    .body("error", equalTo("Method Not Allowed"))
                    .body("path", equalTo(API_PATH));

            assertFixtureRowUnchanged(f, "PENDING");
        } finally {
            cleanup(f);
        }
    }
}
