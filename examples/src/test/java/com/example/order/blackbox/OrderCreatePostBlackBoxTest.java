package com.example.order.blackbox;

import static io.restassured.RestAssured.given;
import static org.hamcrest.Matchers.equalTo;
import static org.hamcrest.Matchers.matchesPattern;
import static org.hamcrest.Matchers.nullValue;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.restassured.http.ContentType;
import io.restassured.response.Response;
import io.restassured.specification.RequestSpecification;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.Statement;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import javax.crypto.Cipher;
import javax.crypto.spec.SecretKeySpec;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.TestInfo;
import org.junit.jupiter.api.TestInstance;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;
import org.junit.jupiter.api.parallel.ResourceLock;

/**
 * Black-Box API Integration Test
 *
 * @target-controller OrderController (src/main/java/com/example/order/controller/OrderController.java)
 * @target-api POST /order/create
 *
 * 생성 근거 산출물:
 *   .bbtg/artifacts/test-plan/OrderService_createOrder.md (필수 5건)
 *   .bbtg/artifacts/invalid-input-plan/OrderService_createOrder.md (RED 파라미터 변조 17건 + API 레벨 6건)
 *   .bbtg/artifacts/inspect-auth/order_create.json (헤더 Api-Id/Access-Key/Service-Id, throw 1002~1006)
 *   .bbtg/artifacts/find-external-calls/OrderController_createOrder.json (PaymentClient → WireMock, SmsAdapter → best-effort)
 *
 * Existing coverage: (없음 — scan-test-assets 결과 test_classes=[] , conventions.blackbox=null)
 *
 * 실측 계약 (2026-08-28, Docker 환경):
 *   - 성공: 200 {"Result":"success","ResultCode":"0000","OrderId":"<AUTO_INCREMENT>"}
 *   - 결제 실패: 200 {"Result":"fail","ResultCode":"3001"} — 단, 주문 행은 이미 INSERT 되어 남는다 (롤백 없음)
 *   - 인증 실패(1002~1006)/서비스 예외(1010, 3010, 3011, 3012)/복호화 실패: 모두 500 Spring 기본 에러 본문
 *     {"status":500,"error":"Internal Server Error","path":"/OrderApi/order/create"} — 에러 코드가 본문에 없어
 *     분기를 응답으로 구분할 수 없다 (⚠️ 결함 보고: 커스텀 예외 핸들러 부재).
 *   - PaymentClient 는 타임아웃 설정이 없어(payment.api.timeout 미사용) 지연 응답도 그대로 기다린다.
 *
 * 외부 연동 처리:
 *   - PaymentClient (RestTemplate, payment.api.url → http://wiremock:8080/api/v1): WireMock 스텁, baggage tid 로 메서드별 격리
 *   - SmsAdapter (하드코딩 https://sms.example.com/send, 예외 삼킴): 스텁 불가, best-effort 라 응답/DB 에 영향 없음 → 검증 대상 제외
 */
@TestInstance(TestInstance.Lifecycle.PER_METHOD)
@Execution(ExecutionMode.CONCURRENT)
class OrderCreatePostBlackBoxTest {

    private static final String BASE_URL = System.getProperty("test.server.url", "http://localhost:8080");
    private static final String CONTEXT_PATH = "/OrderApi";
    private static final String API_PATH = CONTEXT_PATH + "/order/create";

    private static final String DB_URL = System.getProperty("test.db.url", "jdbc:mysql://localhost:13306/orderdb");
    private static final String DB_USER = System.getProperty("test.db.user", "order_user");
    private static final String DB_PASSWORD = System.getProperty("test.db.password", "order_pass");

    private static final String WIREMOCK_URL = System.getProperty("test.wiremock.url", "http://localhost:9090");
    private static final String PAYMENT_STUB_PATH = "/api/v1/pay";

    private static final String SETUP_SQL = "sql/order-create-post-setup.sql";
    private static final String TEARDOWN_SQL = "sql/order-create-post-teardown.sql";

    private static final String ERROR_500 = "Internal Server Error";
    private static final String ERROR_400 = "Bad Request";

    /**
     * 실행 단위 난수 접두어 — 같은 스위트를 동시에 2회 실행해도 서로의 데이터를 지우지 않는다.
     * CI에서 재현이 필요하면 -Dtest.run.id=<값> 으로 고정할 수 있다.
     */
    private static final String RUN_ID = System.getProperty("test.run.id",
            String.format("%06x", java.util.UUID.randomUUID().getMostSignificantBits() & 0xFFFFFFL));
    // ⚠️ Long.toHexString 은 선행 0 을 버려 RUN_ID 가 6자 미만이 될 수 있다 → 길이 경계 픽스처가 어긋난다 (실측 1건 실패). %06x 로 고정.

    // 메서드별 고유 ID 생성 (실행 단위 난수 + 메서드명 해시) — 13자
    private String testId(TestInfo info) {
        return String.format("T%s%06d", RUN_ID,
                Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000);
    }

    // 병렬 안전: 각 SQL 실행마다 독립 Connection 을 사용
    private static Connection getDbConnection() throws Exception {
        return DriverManager.getConnection(DB_URL, DB_USER, DB_PASSWORD);
    }

    // ------------------------------------------------------------------
    // Fixture: 메서드별 고유 데이터 세트 (DDL 컬럼 길이 준수)
    // ------------------------------------------------------------------
    private static final class Fixture {
        final String id;             // T + 6hex + 6digits = 13자
        final long seq;              // PARTNER_SEQ / SEED_ORDER_ID (bigint)
        final String phone;          // varchar(12): "010" + 8자리 = 11자
        final String giftNo;         // varchar(20): "G" + id = 14자
        final String seedGiftNo;     // varchar(20): "S" + id = 14자
        final String encKey;         // varchar(32): 정확히 32자 (AES-256)
        final String apiId;          // varchar(20): "API" + id = 16자
        final String accessKey;      // varchar(64): "AK" + id = 15자
        final String serviceId;      // varchar(20): "SVC" + id = 16자
        final String cpId;           // varchar(20): "CP" + id = 15자

        Fixture(String id) {
            this.id = id;
            long runNumber = Long.parseLong(RUN_ID, 16);              // <= 0xFFFFFF
            int methodHash = Integer.parseInt(id.substring(id.length() - 6));
            this.seq = runNumber * 1_000_000L + methodHash;             // <= 1.7e13, bigint OK
            this.phone = "010" + String.format("%08d", (runNumber % 100) * 1_000_000L + methodHash);
            this.giftNo = "G" + id;
            this.seedGiftNo = "S" + id;
            this.encKey = (id + "0123456789ABCDEFGHIJKLMNOPQRSTU").substring(0, 32);
            this.apiId = "API" + id;
            this.accessKey = "AK" + id;
            this.serviceId = "SVC" + id;
            this.cpId = "CP" + id;
        }

        /** setup/teardown SQL 플레이스홀더 — 인증 상태값은 케이스별로 바꾼다 */
        Map<String, String> sqlParams(String useYn, String keyType, String partnerStatus) {
            Map<String, String> params = new HashMap<>();
            params.put("ID", id);
            params.put("PARTNER_SEQ", Long.toString(seq));
            params.put("SEED_ORDER_ID", Long.toString(seq));
            params.put("SEED_PHONE", phone);
            params.put("SEED_GIFT_NO", seedGiftNo);
            params.put("CP_ID", cpId);
            params.put("ENC_KEY", encKey);
            params.put("API_ID", apiId);
            params.put("ACCESS_KEY", accessKey);
            params.put("SERVICE_ID", serviceId);
            params.put("USE_YN", useYn);
            params.put("KEY_TYPE", keyType);
            params.put("PARTNER_STATUS", partnerStatus);
            params.put("GIFT_NO", giftNo);
            params.put("PHONE", phone);
            return params;
        }

        Map<String, String> sqlParams() {
            return sqlParams("Y", "S", "P");
        }

        /** 서버(AES256Api.decrypt: Cipher "AES" = AES/ECB/PKCS5Padding, Base64)가 복호화할 수 있는 암호문 */
        String encrypt(String plainText) {
            try {
                SecretKeySpec spec = new SecretKeySpec(encKey.getBytes(StandardCharsets.UTF_8), "AES");
                Cipher cipher = Cipher.getInstance("AES");
                cipher.init(Cipher.ENCRYPT_MODE, spec);
                return Base64.getEncoder().encodeToString(cipher.doFinal(plainText.getBytes(StandardCharsets.UTF_8)));
            } catch (Exception e) {
                throw new RuntimeException("test-side AES encrypt failed", e);
            }
        }

        String encryptedPhone() {
            return encrypt(phone);
        }
    }

    private static Fixture prepare(TestInfo info, String useYn, String keyType, String partnerStatus) {
        Fixture fixture = new Fixture(String.format("T%s%06d", RUN_ID,
                Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000));
        // 방어적 teardown → setup (멱등성 보장)
        executeSqlTemplate(TEARDOWN_SQL, fixture.sqlParams(useYn, keyType, partnerStatus));
        executeSqlTemplate(SETUP_SQL, fixture.sqlParams(useYn, keyType, partnerStatus));
        return fixture;
    }

    private static Fixture prepare(TestInfo info) {
        return prepare(info, "Y", "S", "P");
    }

    private static void cleanup(Fixture fixture, List<String> stubIds) {
        removeStubs(stubIds);
        executeSqlTemplate(TEARDOWN_SQL, fixture.sqlParams());
    }

    // ------------------------------------------------------------------
    // 요청 빌더
    // ------------------------------------------------------------------
    private static RequestSpecification authed(Fixture fixture) {
        return given().log().ifValidationFails()
                .baseUri(BASE_URL)
                .contentType(ContentType.JSON)
                .header("baggage", "tid=" + fixture.id)
                .header("Api-Id", fixture.apiId)
                .header("Access-Key", fixture.accessKey)
                .header("Service-Id", fixture.serviceId);
    }

    private static String body(Object partnerId, String phoneCipher, String giftNo, Object amount) {
        StringBuilder json = new StringBuilder("{");
        List<String> fields = new ArrayList<>();
        if (partnerId != null) {
            fields.add("\"partnerId\":" + (partnerId instanceof String ? "\"" + partnerId + "\"" : partnerId));
        }
        if (phoneCipher != null) {
            fields.add("\"phone\":\"" + phoneCipher + "\"");
        }
        if (giftNo != null) {
            fields.add("\"giftNo\":\"" + giftNo.replace("\\", "\\\\").replace("\"", "\\\"") + "\"");
        }
        if (amount != null) {
            fields.add("\"amount\":" + (amount instanceof String ? "\"" + amount + "\"" : amount));
        }
        json.append(String.join(",", fields)).append("}");
        return json.toString();
    }

    // ------------------------------------------------------------------
    // DB 검증 헬퍼 (직접 JDBC)
    // ------------------------------------------------------------------
    private static int countOrdersByGiftNo(String giftNo) throws Exception {
        try (Connection conn = getDbConnection();
             PreparedStatement ps = conn.prepareStatement("SELECT COUNT(*) FROM ORDERS WHERE GIFT_NO = ?")) {
            ps.setString(1, giftNo);
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next());
            return rs.getInt(1);
        }
    }

    private static int countOrdersByPhone(String phone) throws Exception {
        try (Connection conn = getDbConnection();
             PreparedStatement ps = conn.prepareStatement("SELECT COUNT(*) FROM ORDERS WHERE PHONE = ?")) {
            ps.setString(1, phone);
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next());
            return rs.getInt(1);
        }
    }

    /** 생성된 주문 행의 모든 컬럼을 setup/요청 값과 1:1 대조 */
    private static void assertOrderRow(String orderId, String phone, String giftNo, int amount) throws Exception {
        try (Connection conn = getDbConnection();
             PreparedStatement ps = conn.prepareStatement(
                     "SELECT PHONE, GIFT_NO, AMOUNT, STATUS, PARTNER_SEQ, REG_DATE FROM ORDERS WHERE ORDER_ID = ?")) {
            ps.setLong(1, Long.parseLong(orderId));
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next(), "응답 OrderId=" + orderId + " 로 조회되는 ORDERS 행이 없다");
            assertEquals(phone, rs.getString("PHONE"));
            assertEquals(giftNo, rs.getString("GIFT_NO"));
            assertEquals(amount, rs.getInt("AMOUNT"));
            assertEquals("PENDING", rs.getString("STATUS"));      // OrderMapper.insertOrder 고정값
            assertEquals(null, rs.getObject("PARTNER_SEQ"));      // insertOrder 는 PARTNER_SEQ 를 쓰지 않는다
            assertTrue(rs.getTimestamp("REG_DATE") != null, "REG_DATE = NOW() 가 채워져야 한다");
        }
    }

    /** 대조군(setup 이 심은 COMPLETED 주문) 불변 — 실패 경로가 기존 행을 건드리지 않았고 조회 경로가 살아 있음을 증명 */
    private static void assertSeedRowUnchanged(Fixture fixture) throws Exception {
        try (Connection conn = getDbConnection();
             PreparedStatement ps = conn.prepareStatement(
                     "SELECT PHONE, GIFT_NO, AMOUNT, STATUS, PARTNER_SEQ FROM ORDERS WHERE ORDER_ID = ?")) {
            ps.setLong(1, fixture.seq);
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next(), "대조군 주문 행이 사라졌다");
            assertEquals(fixture.phone, rs.getString("PHONE"));
            assertEquals(fixture.seedGiftNo, rs.getString("GIFT_NO"));
            assertEquals(777, rs.getInt("AMOUNT"));
            assertEquals("COMPLETED", rs.getString("STATUS"));
            assertEquals(fixture.seq, rs.getLong("PARTNER_SEQ"));
        }
    }

    // ------------------------------------------------------------------
    // WireMock 헬퍼 (Docker WireMock admin API, stub JSON 외부화 + ${TID} 치환)
    // ------------------------------------------------------------------
    private static String registerStub(String resourcePath, String tid) {
        try (InputStream is = OrderCreatePostBlackBoxTest.class.getClassLoader().getResourceAsStream(resourcePath)) {
            String json = new String(is.readAllBytes(), StandardCharsets.UTF_8).replace("${TID}", tid);
            Response resp = given().baseUri(WIREMOCK_URL).contentType(ContentType.JSON).body(json)
                    .when().post("/__admin/mappings");
            assertEquals(201, resp.statusCode(), "WireMock stub 등록 실패: " + resp.asString());
            return resp.jsonPath().getString("id");
        } catch (Exception e) {
            throw new RuntimeException("WireMock stub registration failed: " + resourcePath, e);
        }
    }

    private static void removeStubs(List<String> stubIds) {
        for (String id : stubIds) {
            if (id == null) continue;
            try { given().baseUri(WIREMOCK_URL).delete("/__admin/mappings/" + id); }
            catch (Exception ignored) {}
        }
    }

    /** 이 tid 로 결제 API 가 호출된 횟수 (OTEL baggage 전파 검증 겸 부수효과 단언) */
    private static int paymentCallCount(String tid) {
        Response resp = given().baseUri(WIREMOCK_URL).contentType(ContentType.JSON)
                .body("{\"method\":\"POST\",\"urlPath\":\"" + PAYMENT_STUB_PATH + "\","
                        + "\"headers\":{\"baggage\":{\"contains\":\"tid=" + tid + "\"}}}")
                .when().post("/__admin/requests/count");
        assertEquals(200, resp.statusCode(), "WireMock request count 조회 실패");
        return resp.jsonPath().getInt("count");
    }

    private static void executeSqlTemplate(String resourcePath, Map<String, String> params) {
        try (Connection conn = getDbConnection();
             InputStream is = OrderCreatePostBlackBoxTest.class.getClassLoader().getResourceAsStream(resourcePath);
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

    /** test-plan: happyPath_branch_createOrder_4 — 정상 주문 생성 (결제 SUCCESS) */
    @Test
    void happyPath_createOrder_success(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .body("OrderId", matchesPattern("\\d+"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, f.giftNo, 1000);
            assertEquals(1, countOrdersByGiftNo(f.giftNo));
            assertEquals(1, paymentCallCount(f.id), "PaymentClient 가 정확히 1회 호출되어야 한다");
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 경계값: PHONE varchar(12) 에 정확히 12자 + AMOUNT 0 (NOT NULL DEFAULT 0 경계) */
    @Test
    void happyPath_createOrder_phone12CharsAndZeroAmount(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String phone12 = "0" + f.phone;                           // 12자
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encrypt(phone12), f.giftNo, 0))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, phone12, f.giftNo, 0);
            assertEquals(1, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);   // 12자 phone 으로 만든 행은 GIFT_NO 로 정리된다
        }
    }

    /** 경계값: GIFT_NO varchar(20) 에 정확히 20자 (21자는 errorPath_code3012 로 실패) */
    @Test
    void happyPath_createOrder_giftNo20CharsBoundary(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String giftNo20 = (f.giftNo + "XXXXXXXXXX").substring(0, 20);   // 20자
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), giftNo20, 2500))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, giftNo20, 2500);
            assertEquals(1, countOrdersByPhone(f.phone) - 1, "대조군 1건 외에 이 요청의 행 1건만 있어야 한다");
        } finally {
            cleanup(f, stubIds);   // 20자 giftNo 행은 PHONE 으로 정리
        }
    }

    /** test-plan: errorPath_giftNo_noData — giftNo 에 해당하는 기존 주문이 없으면(중복 아님) 신규 생성 경로로 진행된다 */
    @Test
    void errorPath_giftNo_noData(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));
            assertEquals(0, countOrdersByGiftNo(f.giftNo), "전제: 이 giftNo 의 기존 주문이 없어야 한다");

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 300))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"));

            assertEquals(1, countOrdersByGiftNo(f.giftNo));
        } finally {
            cleanup(f, stubIds);
        }
    }

    // ==================================================================
    // Error Path — 서비스 예외 (모두 500 + Spring 기본 에러 본문)
    // ==================================================================

    /** test-plan: errorPath_code3011 — 같은 GIFT_NO 의 주문이 이미 존재 → RuntimeException("3011") */
    @Test
    void errorPath_code3011_duplicateGiftNo(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));
            String duplicateGiftNo = f.seedGiftNo;                 // setup 이 심은 대조군 주문의 GIFT_NO

            // ⚠️ 이 응답은 Spring 기본 에러 본문으로 판정됨 — 에러코드(3011)가 본문에 없어 3010/3012/인증 실패와 구분 불가. 개발팀 확인 필요.
            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), duplicateGiftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(1, countOrdersByGiftNo(duplicateGiftNo), "중복 giftNo 로 행이 추가되면 안 된다 (setup 1건 그대로)");
            assertSeedRowUnchanged(f);
            assertEquals(0, paymentCallCount(f.id), "결제 API 는 호출되지 않아야 한다");
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** test-plan: errorPath_code3012 — insertOrder 실패(PHONE varchar(12) 초과, 13자) → RuntimeException("3012") */
    @Test
    void errorPath_code3012_insertFails_phone13Chars(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String phone13 = "01" + f.phone;                          // 13자 → Data too long
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encrypt(phone13), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
            assertEquals(0, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** PartnerService.getPartner: 존재하지 않는 partnerId → RuntimeException("1010") */
    @Test
    void errorPath_partnerNotFound_code1010(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        long unknownPartnerId = f.seq + 500_000_000_000L;           // 어떤 fixture 범위에도 없는 값
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            authed(f)
                    .body(body(unknownPartnerId, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** PartnerService.getPartner: PARTNER.STATUS='S' 인 제휴사는 getPartner 쿼리(STATUS='P')에서 제외 → 1010 — 단, 인터셉터가 먼저 1006 으로 막는다 */
    @Test
    void errorPath_auth_partnerStatusSuspended_code1006(TestInfo info) throws Exception {
        Fixture f = prepare(info, "Y", "S", "S");
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, stubIds);
        }
    }

    // ==================================================================
    // Error Path — 인증 (AuthInterceptor, 유의미성 규칙 (10))
    // ==================================================================

    /** 헤더 전부 생략 → RuntimeException("1002"). ⚠️ response.setStatus(401) 이 예외 처리로 덮여 500 으로 응답한다 (결함 보고) */
    @Test
    void errorPath_auth_missingHeaders_code1002(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            given().log().ifValidationFails().baseUri(BASE_URL).contentType(ContentType.JSON)
                    .header("baggage", "tid=" + f.id)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** Access-Key 형식은 맞지만 DB 에 없는 값 → authModel null → "1003" */
    @Test
    void errorPath_auth_unknownAccessKey_code1003(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            given().log().ifValidationFails().baseUri(BASE_URL).contentType(ContentType.JSON)
                    .header("baggage", "tid=" + f.id)
                    .header("Api-Id", f.apiId)
                    .header("Access-Key", "WRONG" + f.accessKey)
                    .header("Service-Id", f.serviceId)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** Service-Id 만 생략 — 인터셉터 null 체크 대상이 아니라 DB 조회(SERVICE_ID = NULL)로 흘러가 "1003" */
    @Test
    void errorPath_auth_missingServiceId_code1003(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            given().log().ifValidationFails().baseUri(BASE_URL).contentType(ContentType.JSON)
                    .header("baggage", "tid=" + f.id)
                    .header("Api-Id", f.apiId)
                    .header("Access-Key", f.accessKey)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** API_CREDENTIAL.USE_YN='N' → "1004" */
    @Test
    void errorPath_auth_useYnN_code1004(TestInfo info) throws Exception {
        Fixture f = prepare(info, "N", "S", "P");
        try {
            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** API_CREDENTIAL.KEY_TYPE='T'(테스트 키) → "1005" */
    @Test
    void errorPath_auth_keyTypeT_code1005(TestInfo info) throws Exception {
        Fixture f = prepare(info, "Y", "T", "P");
        try {
            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    // ==================================================================
    // Error Path — 외부 결제 연동 (유의미성 규칙 (11))
    // ==================================================================

    /** 결제 응답 status != SUCCESS → 200 {"Result":"fail","ResultCode":"3001"}. ⚠️ 주문 행은 이미 INSERT 되어 남는다 (롤백 없음 — 결함 보고) */
    @Test
    void errorPath_payment_fail_code3001(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-fail.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("3001"))
                    .body("OrderId", nullValue());

            // 실측 동작: 결제 실패에도 PENDING 주문이 남는다
            assertEquals(1, countOrdersByGiftNo(f.giftNo), "실측: 결제 실패 시에도 주문 행이 남는다 (롤백 없음)");
            assertEquals(1, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 결제 응답에 status 필드 없음(계약 위반) → status null → 3001 */
    @Test
    void errorPath_payment_missingStatusField_code3001(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-missing-status.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("fail"))
                    .body("ResultCode", equalTo("3001"));

            assertEquals(1, countOrdersByGiftNo(f.giftNo));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 결제 서버 5xx → RestTemplate HttpServerErrorException → 500 (회복력 없음 — 결함 보고). 주문 행은 남는다 */
    @Test
    void errorPath_payment_5xx(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-5xx.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(1, countOrdersByGiftNo(f.giftNo), "실측: 결제 5xx 에도 주문 행이 남는다");
            assertEquals(1, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 결제 서버가 빈 body 로 200 → response.getBody() null → NPE → 500 */
    @Test
    void errorPath_payment_emptyBody(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-empty-body.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(1, countOrdersByGiftNo(f.giftNo));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 스텁 없음(결제 서버 404) → HttpClientErrorException → 500 */
    @Test
    void errorPath_payment_notFound404(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(1, countOrdersByGiftNo(f.giftNo));
            assertEquals(1, paymentCallCount(f.id));
        } finally {
            cleanup(f, List.of());
        }
    }

    /** 결제 응답 3초 지연 — PaymentClient 에 타임아웃이 없어(payment.api.timeout 미사용) 그대로 기다린 뒤 성공한다 (회복력 부재 — 결함 보고) */
    @Test
    void errorPath_payment_slowResponse_noClientTimeout(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-delay.json", f.id));
            long startedAt = System.currentTimeMillis();

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"));

            assertTrue(System.currentTimeMillis() - startedAt >= 3000, "지연 스텁(3초)을 기다리지 않고 응답했다");
            assertEquals(1, countOrdersByGiftNo(f.giftNo));
        } finally {
            cleanup(f, stubIds);
        }
    }

    // ==================================================================
    // Invalid Input — phone (invalid-input-plan: phone NULL/EMPTY/WHITE_SPACE/SPECIAL_CHAR/LENGTH_EXCEEDED/LENGTH_SHRUNK)
    // API 의 phone 은 AES 암호문이므로 NULL/EMPTY 는 암호문 자체를, 나머지 룰은 복호화 결과(평문)에 적용한다
    // ==================================================================

    /** phone 필드 생략 → AES256Api.decrypt(null) 실패 → 500 */
    @Test
    void invalidInput_phone_NULL(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body(body(f.seq, null, f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** phone = "" (빈 암호문) → decrypt 실패 → 500 */
    @Test
    void invalidInput_phone_EMPTY(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body(body(f.seq, "", f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** test-plan: invalidInput_missing_phone — 복호화 결과가 빈 문자열 → OrderService IllegalArgumentException("3010") → 500 */
    @Test
    void invalidInput_missing_phone(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encrypt(""), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
            assertEquals(0, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 복호화 결과가 공백 3자 — isEmpty() 만 검사하고 trim 하지 않아 그대로 저장된다 (⚠️ 결함 보고: PHONE='   ' 주문 생성) */
    @Test
    void invalidInput_phone_WHITE_SPACE(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String whitespacePhone = "   ";
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encrypt(whitespacePhone), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, whitespacePhone, f.giftNo, 1000);
        } finally {
            cleanup(f, stubIds);   // GIFT_NO 로 정리
        }
    }

    /** 복호화 결과에 SQL 특수문자 — PreparedStatement 바인딩이라 그대로 저장되고 인젝션은 일어나지 않는다 */
    @Test
    void invalidInput_phone_SPECIAL_CHAR(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String injectionPhone = "';" + f.phone.substring(3);      // 2 + 8 = 10자 (<= 12)
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encrypt(injectionPhone), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, injectionPhone, f.giftNo, 1000);
            assertSeedRowUnchanged(f);   // 인젝션으로 다른 행이 손상되지 않았다
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 복호화 결과 13자 (varchar(12) 초과) → insertOrder 실패 → "3012" → 500. errorPath_code3012 와 같은 경로를 phone 관점에서 고정 */
    @Test
    void invalidInput_phone_LENGTH_EXCEEDED(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String phone13 = "99" + f.phone;
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encrypt(phone13), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertEquals(0, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 복호화 결과 1자 — 최소 길이 검증이 없어 저장된다 */
    @Test
    void invalidInput_phone_LENGTH_SHRUNK(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String phone1 = f.phone.substring(f.phone.length() - 1);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encrypt(phone1), f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, phone1, f.giftNo, 1000);
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** 평문(암호화 안 된) phone → Base64 디코딩/복호화 실패 → 500 */
    @Test
    void invalidInput_phone_INVALID_FORMAT_plaintext(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body(body(f.seq, f.phone, f.giftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    // ==================================================================
    // Invalid Input — giftNo
    // ==================================================================

    /** giftNo 생략 → GIFT_NO NULL 로 INSERT 된 뒤 findByGiftNo(null) 이 못 찾아 NPE → 500 (⚠️ 결함 보고: 500 인데 주문 행이 남는다) */
    @Test
    void invalidInput_giftNo_NULL(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), null, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            // 실측: 대조군 1건 + GIFT_NO NULL 인 신규 행 1건
            assertEquals(2, countOrdersByPhone(f.phone), "실측: giftNo 없이도 주문 행이 INSERT 된다");
            assertEquals(0, paymentCallCount(f.id));
        } finally {
            cleanup(f, List.of());   // PHONE 으로 정리
        }
    }

    /** giftNo = "" → 저장된다 (검증 없음). GIFT_NO '' 는 고유화할 수 없어 공백 계열 케이스끼리 직렬화한다 (utf8mb4 PAD SPACE: '' = '   ') */
    @Test
    @ResourceLock("ORDERS.GIFT_NO.blank")
    void invalidInput_giftNo_EMPTY(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), "", 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, "", 1000);
        } finally {
            cleanup(f, stubIds);   // PHONE 으로 정리
        }
    }

    /** giftNo = "   " → trim 없이 저장된다 */
    @Test
    @ResourceLock("ORDERS.GIFT_NO.blank")
    void invalidInput_giftNo_WHITE_SPACE(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), "   ", 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, "   ", 1000);
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** giftNo 에 SQL 인젝션 문자열 — 바인딩 파라미터라 문자열 그대로 저장, 다른 행 손상 없음 */
    @Test
    void invalidInput_giftNo_SPECIAL_CHAR(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String injectionGiftNo = "';DROP-" + f.id;                // 7 + 13 = 20자
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), injectionGiftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, injectionGiftNo, 1000);
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, stubIds);   // PHONE 으로 정리
        }
    }

    /** giftNo 21자 (varchar(20) 초과) → insertOrder 실패 → "3012" → 500 */
    @Test
    void invalidInput_giftNo_LENGTH_EXCEEDED(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String giftNo21 = (f.giftNo + "XXXXXXXXXX").substring(0, 21);   // 정확히 21자
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), giftNo21, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(giftNo21));
            assertEquals(1, countOrdersByPhone(f.phone), "대조군 1건 외 신규 행이 없어야 한다");
            assertEquals(0, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** giftNo 1자 — 최소 길이 검증 없음 → 저장. 1자 값은 고유화할 수 없어 공백 계열과 함께 직렬화 */
    @Test
    @ResourceLock("ORDERS.GIFT_NO.blank")
    void invalidInput_giftNo_LENGTH_SHRUNK(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String giftNo1 = f.id.substring(f.id.length() - 1);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), giftNo1, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, giftNo1, 1000);
        } finally {
            cleanup(f, stubIds);
        }
    }

    // ==================================================================
    // Invalid Input — amount (int)
    // ==================================================================

    /** amount 생략 → int 기본값 0 으로 저장 (검증 없음) */
    @Test
    void invalidInput_amount_NULL(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, null))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, f.giftNo, 0);
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** amount = -1 → 음수 검증이 없어 그대로 저장된다 (⚠️ 결함 보고) */
    @Test
    void invalidInput_amount_NEGATIVE(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, -1))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, f.giftNo, -1);
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** amount = 0 (경계) → 저장 */
    @Test
    void invalidInput_amount_ZERO(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 0))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, f.giftNo, 0);
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** amount = 2147483648 (int 최대값 초과) → Jackson 역직렬화 실패 → 400 */
    @Test
    void invalidInput_amount_OVERFLOW(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, 2147483648L))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(400)
                    .body("status", equalTo(400))
                    .body("error", equalTo(ERROR_400))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** amount = "NOT_A_NUMBER" → 400 */
    @Test
    void invalidInput_amount_INVALID_FORMAT(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), f.giftNo, "NOT_A_NUMBER"))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(400)
                    .body("status", equalTo(400))
                    .body("error", equalTo(ERROR_400))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    // ==================================================================
    // Invalid Input — API 레벨 변조 (invalid-input-plan API-Level Tampering 6건)
    // ==================================================================

    /** 빈 body → HttpMessageNotReadableException → 400. 요청에 식별자가 없으므로 대조군 불변 + PHONE 기준 행수로 검증 */
    @Test
    void invalidInput_api_emptyBody(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body("")
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(400)
                    .body("status", equalTo(400))
                    .body("error", equalTo(ERROR_400))
                    .body("path", equalTo(API_PATH));

            assertSeedRowUnchanged(f);
            assertEquals(1, countOrdersByPhone(f.phone), "대조군 1건 외 행이 생기면 안 된다");
        } finally {
            cleanup(f, List.of());
        }
    }

    /** 깨진 JSON → 400 (상태코드 + 대조군 불변 검증) */
    @Test
    void invalidInput_api_structureTamper_brokenJson(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
                    .body("{\"partnerId\":")
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(400)
                    .body("status", equalTo(400))
                    .body("error", equalTo(ERROR_400))
                    .body("path", equalTo(API_PATH));

            assertSeedRowUnchanged(f);
            assertEquals(1, countOrdersByPhone(f.phone));
        } finally {
            cleanup(f, List.of());
        }
    }

    /** 10KB giftNo → 파싱은 되지만 INSERT 에서 Data too long → "3012" → 500 */
    @Test
    void invalidInput_api_overflow(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String hugeGiftNo = f.giftNo + "X".repeat(10_240);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            authed(f)
                    .body(body(f.seq, f.encryptedPhone(), hugeGiftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(500)
                    .body("status", equalTo(500))
                    .body("error", equalTo(ERROR_500))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(hugeGiftNo));
            assertEquals(1, countOrdersByPhone(f.phone));
            assertEquals(0, paymentCallCount(f.id));
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** XSS 문자열 giftNo → sanitize 없이 그대로 저장된다 (응답에는 echo 되지 않음) */
    @Test
    void invalidInput_api_xss(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        String xssGiftNo = "<b>" + f.id + "</b>";                 // 3 + 13 + 4 = 20자
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body(body(f.seq, f.encryptedPhone(), xssGiftNo, 1000))
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, xssGiftNo, 1000);
        } finally {
            cleanup(f, stubIds);   // PHONE 으로 정리
        }
    }

    /** Content-Type: application/x-www-form-urlencoded → @RequestBody 미지원 → 415 */
    @Test
    void invalidInput_api_badHeader(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            given().log().ifValidationFails().baseUri(BASE_URL)
                    .contentType(ContentType.URLENC)
                    .header("baggage", "tid=" + f.id)
                    .header("Api-Id", f.apiId)
                    .header("Access-Key", f.accessKey)
                    .header("Service-Id", f.serviceId)
                    .formParam("partnerId", f.seq)
                    .formParam("giftNo", f.giftNo)
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(415)
                    .body("status", equalTo(415))
                    .body("error", equalTo("Unsupported Media Type"))
                    .body("path", equalTo(API_PATH));

            assertEquals(0, countOrdersByGiftNo(f.giftNo));
            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }

    /** 필드 타입 변경(partnerId 문자열) + 미지 필드 추가 → Jackson 이 관대하게 받아들여 정상 처리된다 */
    @Test
    void invalidInput_api_structureTamper(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        List<String> stubIds = new ArrayList<>();
        try {
            stubIds.add(registerStub("wiremock/order-create-post-payment-success.json", f.id));

            String orderId = authed(f)
                    .body("{\"partnerId\":\"" + f.seq + "\",\"phone\":\"" + f.encryptedPhone() + "\","
                            + "\"giftNo\":\"" + f.giftNo + "\",\"amount\":1000,\"unknownField\":\"x\"}")
            .when()
                    .post(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(200)
                    .body("Result", equalTo("success"))
                    .body("ResultCode", equalTo("0000"))
                    .extract().jsonPath().getString("OrderId");

            assertOrderRow(orderId, f.phone, f.giftNo, 1000);
        } finally {
            cleanup(f, stubIds);
        }
    }

    /** GET /order/create → 405 Method Not Allowed */
    @Test
    void invalidInput_api_wrongMethod(TestInfo info) throws Exception {
        Fixture f = prepare(info);
        try {
            authed(f)
            .when()
                    .get(API_PATH)
            .then().log().ifValidationFails()
                    .statusCode(405)
                    .body("status", equalTo(405))
                    .body("error", equalTo("Method Not Allowed"))
                    .body("path", equalTo(API_PATH));

            assertSeedRowUnchanged(f);
        } finally {
            cleanup(f, List.of());
        }
    }
}
