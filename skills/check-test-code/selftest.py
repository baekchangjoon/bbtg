#!/usr/bin/env python3
"""check-test-code 단위 셀프테스트 (외부 의존 없음).

실행: python3 skills/check-test-code/selftest.py
"""
from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("ctc_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ctc_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


ctc = _load()
_results = []


def check(name, actual, expected):
    ok = actual == expected
    _results.append((name, ok, actual, expected))
    return ok


def _sql_issues(files: dict) -> list:
    """{filename: content} 를 임시 디렉토리에 쓰고 validate_sql_scope 결과를 반환."""
    with tempfile.TemporaryDirectory() as d:
        for fname, content in files.items():
            Path(d, fname).write_text(content, encoding="utf-8")
        return ctc.validate_sql_scope(d)


# ---------------------------------------------------------------------------
# B1: 괄호 안의 OR은 상위 AND로 이미 한정되어 있으므로 과대범위가 아니다
# ---------------------------------------------------------------------------
issues = _sql_issues({
    "x-teardown.sql":
        "DELETE FROM ORDERS WHERE ORDER_ID = '${ORDER_ID}' AND (status='A' OR status='B');\n",
})
check("B1 괄호 내부 OR은 오탐 아님", issues, [])

# 최상위 OR + 플레이스홀더 없는 항 → 위반
issues = _sql_issues({
    "y-teardown.sql":
        "DELETE FROM DIARY WHERE user_id = '${USER_ID}' OR primary_emotion = 'CALM';\n",
})
check("B1 최상위 OR 과대범위 탐지", len(issues), 1)
check("B1 메시지에 미한정 항 포함",
      "primary_emotion" in (issues[0] if issues else ""), True)

# ---------------------------------------------------------------------------
# B2: 서브쿼리의 WHERE가 아니라 바깥 WHERE를 검사해야 한다
# ---------------------------------------------------------------------------
issues = _sql_issues({
    "sub-teardown.sql":
        "DELETE FROM ORDER_ITEM WHERE order_id IN "
        "(SELECT id FROM ORDERS WHERE cust_id = 'X' OR status = 'DONE') "
        "AND item_id = '${ITEM_ID}';\n",
})
check("B2 서브쿼리 내부 OR은 바깥 조건으로 한정됨 → 오탐 아님", issues, [])

# 바깥 WHERE 자체가 없으면 서브쿼리가 있어도 위반
issues = _sql_issues({
    "sub2-teardown.sql":
        "DELETE FROM ORDER_ITEM;\n",
})
check("B2 WHERE 없는 DELETE 탐지", len(issues), 1)

# ---------------------------------------------------------------------------
# B3: 탭/개행 앞 WHERE도 인식해야 한다
# ---------------------------------------------------------------------------
issues = _sql_issues({
    "tab-teardown.sql": "DELETE FROM ORDERS\n\tWHERE\tORDER_ID = '${ORDER_ID}';\n",
})
check("B3 탭 구분 WHERE 인식 (오탐 없음)", issues, [])

issues = _sql_issues({
    "tab2-teardown.sql": "DELETE\tFROM\tORDERS;\n",
})
check("B3 탭 구분 WHERE 없음 탐지", len(issues), 1)

# 문자열 리터럴 안의 세미콜론이 문장을 쪼개지 않아야 한다
issues = _sql_issues({
    "semi-teardown.sql":
        "DELETE FROM LOGS WHERE msg = 'a;b' AND log_id = '${LOG_ID}';\n",
})
check("문자열 내 세미콜론 무시", issues, [])

# TRUNCATE 금지
issues = _sql_issues({"t-teardown.sql": "TRUNCATE TABLE ORDERS;\n"})
check("TRUNCATE 탐지", len(issues) >= 1, True)

# setup에 INSERT가 없으면 위반, 있으면 통과
issues = _sql_issues({"a-setup.sql": "DELETE FROM ORDERS WHERE ID = '${ID}';\n"})
check("INSERT 없는 setup 탐지", len(issues), 1)
issues = _sql_issues({
    "b-setup.sql": "DELETE FROM ORDERS WHERE ID = '${ID}';\n"
                   "INSERT INTO ORDERS (ID) VALUES ('${ID}');\n"})
check("INSERT 있는 setup 통과", issues, [])

# ---------------------------------------------------------------------------
# A1: assertFalse(rs.next()) 오탐 — 위반이 아니라 경고여야 한다
# ---------------------------------------------------------------------------
legit_cardinality = """
class T {
  void t() throws Exception {
    ResultSet rs = ps.executeQuery();
    assertTrue(rs.next());
    assertEquals("COMPLETED", rs.getString("status"));
    assertFalse(rs.next());
  }
}
"""
check("A1 정당한 cardinality 단언은 위반 아님",
      ctc._find_always_true_assertions(legit_cardinality), [])
check("A1 정당한 cardinality 단언은 경고로 안내",
      len(ctc._find_assertion_warnings(legit_cardinality)), 1)

deletion_check = """
class T {
  void t() throws Exception {
    ResultSet rs = ps.executeQuery();
    assertFalse(rs.next());
  }
}
"""
check("A1 삭제 검증(선행 next 없음)은 위반 아님",
      ctc._find_always_true_assertions(deletion_check), [])
check("A1 삭제 검증은 경고도 없음",
      ctc._find_assertion_warnings(deletion_check), [])

# 진짜 항상 참인 단언은 여전히 위반
check("항상 참 size()>=0 탐지",
      len(ctc._find_always_true_assertions("assertTrue(list.size() >= 0);")), 1)
check("항상 참 리터럴 단언 탐지",
      len(ctc._find_always_true_assertions("assertTrue(true);")), 1)

# ---------------------------------------------------------------------------
# validate_java_file 3-튜플 계약
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory() as d:
    jf = Path(d, "T.java")
    jf.write_text(legit_cardinality, encoding="utf-8")
    ret = ctc.validate_java_file(str(jf))
    check("validate_java_file은 (valid, violations, warnings) 3-튜플", len(ret), 3)
    check("정당한 테스트는 valid=True", ret[0], True)
    # 파일 없음 경로도 동일한 3-튜플 계약을 지켜야 한다 (호출부 언패킹 크래시 방지)
    missing = ctc.validate_java_file(str(Path(d, "NoSuchFile.java")))
    check("파일 없음도 3-튜플", (len(missing), missing[0], missing[2]), (3, False, []))


# ===========================================================================
# R2 감사 재현 케이스 (B1/B2/B4/B7/B8)
#
# 아래 Java 스니펫은 **실제 4개 프로젝트 산출물에서 그대로 가져온** 코드다.
# 나쁜 코드(탐지되어야 함)와 정상 코드(탐지되면 안 됨)를 짝으로 고정한다.
# ===========================================================================

def _violations(src: str, tag: str) -> list:
    v, _ = ctc.analyze_test_quality(src)
    return [x for x in v if x.startswith(f"[{tag}]")]


def _warnings(src: str, tag: str) -> list:
    _, w = ctc.analyze_test_quality(src)
    return [x for x in w if x.startswith(f"[warn][{tag}]")]


# ---------------------------------------------------------------------------
# B2 — 실패 경로의 "행 미생성" 단언이 요청에 담긴 값을 키로 쓰는가
# ---------------------------------------------------------------------------

# 나쁜 코드 (graph-rag order-service, 실측): 요청 본문에 userId 를 null 로 보내놓고
# 행 미생성은 픽스처 키 `id` 로 센다 → 그 키의 행은 애초에 만들어질 수 없어 항상 참.
B2_BAD = """
class CreateOrderBlackBoxTest {
    private String testId(TestInfo info) {
        return String.format("T%09d",
            Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000_000);
    }

    @Test
    void invalidInput_userId_NULL(TestInfo info) throws Exception {
        String id = testId(info);
        given().log().all()
            .baseUri(BASE_URL)
            .contentType(ContentType.JSON)
            .body("{\\"userId\\":null,\\"amount\\":100,\\"type\\":\\"NORMAL\\"}")
        .when()
            .post("/api/orders")
        .then().log().all()
            .statusCode(400);

        verifyNoOrdersCreated(id);
    }

    private void verifyNoOrdersCreated(String userId) throws Exception {
        try (Connection conn = getDbConnection();
             PreparedStatement ps = conn.prepareStatement(
                 "SELECT COUNT(*) FROM orders WHERE user_id = ?")) {
            ps.setString(1, userId);
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next());
            assertEquals(0, rs.getInt(1));
        }
    }
}
"""

# 정상 코드 (같은 파일의 다른 케이스): 요청 본문에 실제로 id 를 실어 보내고 그 키로 센다.
B2_GOOD_IN_BODY = """
class CreateOrderBlackBoxTest {
    private String testId(TestInfo info) { return "T" + info.hashCode(); }

    @Test
    void invalidInput_amount_NULL(TestInfo info) throws Exception {
        String id = testId(info);
        given().baseUri(BASE_URL)
            .contentType(ContentType.JSON)
            .body(String.format("{\\"userId\\":\\"%s\\",\\"amount\\":null,\\"type\\":\\"NORMAL\\"}", id))
        .when()
            .post("/api/orders")
        .then()
            .statusCode(400);

        verifyNoOrdersCreated(id);
    }

    private void verifyNoOrdersCreated(String userId) throws Exception {
        try (Connection conn = getDbConnection();
             PreparedStatement ps = conn.prepareStatement(
                 "SELECT COUNT(*) FROM orders WHERE user_id = ?")) {
            ps.setString(1, userId);
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next());
            assertEquals(0, rs.getInt(1));
        }
    }
}
"""

# 정상 코드 (petclinic 실측): 요청 체인을 **다른 파일의 지원 클래스** 헬퍼(authenticated())가
# 시작한다. 체인 시작 이름만 보고 판단하면 `.body(...)`를 통째로 놓쳐 오탐이 난다.
B2_GOOD_INHERITED_CHAIN = """
class ApiOwnersCreateBlackBoxIT extends ApiBlackBoxTestSupport {
    @Test
    void invalidInput_api_badHeader(TestInfo info) throws Exception {
        Fixture f = setUpFixture(info);
        try {
            authenticated().contentType("application/x-www-form-urlencoded")
                .body("lastName=" + f.lastName + "&firstName=Bbtg")
                .when()
                .post(OWNERS_PATH)
                .then()
                .statusCode(415)
                .body("status", equalTo(415));

            assertEquals(0, countOwnersByLastName(f.lastName), "a rejected request must not create a row");
        }
        finally {
            tearDownFixture(f);
        }
    }
}
"""

# 정상 코드 (petclinic 실측): 요청 본문이 지역변수를 거쳐 조립되고, 요청 자체는 헬퍼가 보낸다.
B2_GOOD_LOCAL_VAR = """
class ApiOwnersCreateBlackBoxIT {
    @Test
    void errorPath_code400(TestInfo info) throws Exception {
        Fixture f = setUpFixture(info);
        try {
            String malformed = "{\\"firstName\\":\\"Bbtg\\",\\"lastName\\":\\"" + f.lastName + "\\"";
            postJsonExpectingError(malformed, 400, ERR_BAD_REQUEST);

            assertEquals(0, countOwnersByLastName(f.lastName), "a rejected request must not create a row");
        }
        finally {
            tearDownFixture(f);
        }
    }

    private void postJsonExpectingError(String body, int status, String error) {
        authenticated().body(body)
            .when()
            .post(OWNERS_PATH)
            .then()
            .statusCode(status)
            .body("status", equalTo(status))
            .body("error", equalTo(error));
    }
}
"""

# 정상 코드 (petclinic 실측): 성공 경로에서 setup 이 심은 행이 **갱신되어 사라졌음**을 세는
# count=0 단언. 요청에 그 키가 없어도 공허하지 않다 → 위반이 아니라 경고여야 한다.
B2_SEEDED_ROW_COUNT_ZERO = """
class ApiOwnersCreateBlackBoxIT {
    @Test
    void happyPath_createOwner_explicitIdUpdatesExistingRow(TestInfo info) throws Exception {
        Fixture f = setUpFixture(info);
        authenticated()
            .body(ownerJson(f.sentinelId, "Overwritten", f.lastName, "2 Replaced Rd", "Newtown", "0102030405"))
            .when()
            .post(OWNERS_PATH)
            .then()
            .statusCode(201)
            .body("id", equalTo(f.sentinelId));

        assertEquals(0, countOwnersByLastName(f.sentinelLastName), "the row must have been updated, not duplicated");
    }
}
"""

check("B2 나쁜 코드 탐지 (요청에 없는 키로 행 미생성 단언)",
      len(_violations(B2_BAD, "B2")), 1)
check("B2 나쁜 코드 메시지에 메서드명·키 포함",
      "invalidInput_userId_NULL" in _violations(B2_BAD, "B2")[0]
      and "`id`" in _violations(B2_BAD, "B2")[0], True)
check("B2 정상 코드 오탐 없음 (요청 본문에 키가 실림)",
      _violations(B2_GOOD_IN_BODY, "B2"), [])
check("B2 정상 코드 오탐 없음 (상속 지원클래스가 요청 체인을 시작)",
      _violations(B2_GOOD_INHERITED_CHAIN, "B2"), [])
check("B2 정상 코드 오탐 없음 (요청 본문이 지역변수를 거쳐 조립)",
      _violations(B2_GOOD_LOCAL_VAR, "B2"), [])
check("B2 성공 경로의 시드행 count=0 은 위반이 아니라 경고",
      (_violations(B2_SEEDED_ROW_COUNT_ZERO, "B2"),
       len(_warnings(B2_SEEDED_ROW_COUNT_ZERO, "B2")) >= 1),
      ([], True))

# ---------------------------------------------------------------------------
# B1 — 음성(이벤트 미발행) 단언에 관측 장치 생존 센티널이 있는가
# ---------------------------------------------------------------------------

# 나쁜 코드 (tainted-spring-diary 실측): Kafka bootstrap 포트를 엉뚱하게 바꿔 컨슈머를
# 죽여도 이 단언은 전부 GREEN 이었다.
B1_BAD = """
class InternalDiariesBlackBoxTest {
    private static void assertNoEventForUser(KafkaConsumer<String, String> consumer, String userId) {
        String needle = "\\"userId\\":\\"" + userId + "\\"";
        List<String> unexpected = new ArrayList<>();
        long deadline = System.currentTimeMillis() + NO_EVENT_WINDOW_MS;
        while (System.currentTimeMillis() < deadline) {
            ConsumerRecords<String, String> records = consumer.poll(Duration.ofMillis(300));
            Iterator<ConsumerRecord<String, String>> it = records.iterator();
            while (it.hasNext()) {
                String value = it.next().value();
                if (value != null && value.contains(needle)) {
                    unexpected.add(value);
                }
            }
        }
        assertTrue(unexpected.isEmpty(), "실패 경로인데 diary.created 이벤트가 발행되었다: " + unexpected);
    }
}
"""

# 정상 코드: 관측 창 종료 후 알려진 센티널을 직접 발행·수신해 컨슈머 생존을 증명한다.
B1_GOOD = """
class InternalDiariesBlackBoxTest {
    private static void assertNoEventForUser(KafkaConsumer<String, String> consumer, String userId) {
        String needle = "\\"userId\\":\\"" + userId + "\\"";
        List<String> unexpected = new ArrayList<>();
        long deadline = System.currentTimeMillis() + NO_EVENT_WINDOW_MS;
        while (System.currentTimeMillis() < deadline) {
            ConsumerRecords<String, String> records = consumer.poll(Duration.ofMillis(300));
            for (ConsumerRecord<String, String> rec : records) {
                if (rec.value() != null && rec.value().contains(needle)) {
                    unexpected.add(rec.value());
                }
            }
        }
        assertTrue(unexpected.isEmpty(), "실패 경로인데 diary.created 이벤트가 발행되었다: " + unexpected);
        assertObserverAlive(consumer, userId);
    }

    /** 관측 창이 끝난 뒤 센티널을 직접 발행하고 수신한다 — 못 받으면 컨슈머가 죽은 것이다. */
    private static void assertObserverAlive(KafkaConsumer<String, String> consumer, String userId) {
        String sentinelKey = "bbtg-sentinel-" + userId;
        try (KafkaProducer<String, String> producer = new KafkaProducer<>(producerProps())) {
            producer.send(new ProducerRecord<>(TOPIC, sentinelKey, "{}"));
            producer.flush();
        }
        long deadline = System.currentTimeMillis() + EVENT_WAIT_MS;
        while (System.currentTimeMillis() < deadline) {
            for (ConsumerRecord<String, String> rec : consumer.poll(Duration.ofMillis(300))) {
                if (sentinelKey.equals(rec.key())) {
                    return;
                }
            }
        }
        fail("센티널을 수신하지 못했다 — '이벤트가 없다'가 아니라 '관측 장치가 죽었다'이다");
    }
}
"""

# 이벤트를 다루지 않는 평범한 테스트는 B1 대상이 아니다
B1_NOT_APPLICABLE = """
class OwnerApiBlackBoxIT {
    @Test
    void listOwners() {
        given().when().get("/api/owners").then().statusCode(200).body("size()", equalTo(2));
    }
}
"""

check("B1 나쁜 코드 탐지 (센티널 없는 이벤트 미발행 단언)",
      len(_violations(B1_BAD, "B1")), 1)
check("B1 나쁜 코드 메시지에 대상 단언 메서드명 포함",
      "assertNoEventForUser" in _violations(B1_BAD, "B1")[0], True)
check("B1 정상 코드 오탐 없음 (센티널 발행·수신 있음)",
      _violations(B1_GOOD, "B1"), [])
check("B1 이벤트 미사용 테스트는 대상 아님",
      _violations(B1_NOT_APPLICABLE, "B1"), [])

# ---------------------------------------------------------------------------
# B4 — 같은 엔드포인트·같은 상태코드 케이스가 둘 이상인데 본문 구분 단언이 없는가
# ---------------------------------------------------------------------------

# 나쁜 코드 (order-service 실측): 3개 409 케이스가 서로 다른 message 를 반환하는데 status 만 단언
B4_BAD = """
class CreateOrderBlackBoxTest {
    @Test
    void errorPath_backordered(TestInfo info) throws Exception {
        given().baseUri(BASE_URL).contentType(ContentType.JSON).body(body(info))
        .when().post("/api/orders")
        .then().statusCode(409);
    }

    @Test
    void errorPath_expressOnlyStockDepleted(TestInfo info) throws Exception {
        given().baseUri(BASE_URL).contentType(ContentType.JSON).body(body(info))
        .when().post("/api/orders")
        .then().statusCode(409);
    }

    @Test
    void errorPath_insufficientStock(TestInfo info) throws Exception {
        given().baseUri(BASE_URL).contentType(ContentType.JSON).body(body(info))
        .when().post("/api/orders")
        .then().statusCode(409);
    }
}
"""

# 정상 코드: 같은 409 라도 분기별 message 를 단언해 어느 arm 을 탔는지 구분한다
B4_GOOD_DISCRIMINATED = """
class CreateOrderBlackBoxTest {
    @Test
    void errorPath_backordered(TestInfo info) throws Exception {
        given().baseUri(BASE_URL).contentType(ContentType.JSON).body(body(info))
        .when().post("/api/orders")
        .then().statusCode(409).body("message", equalTo("backordered"));
    }

    @Test
    void errorPath_insufficientStock(TestInfo info) throws Exception {
        given().baseUri(BASE_URL).contentType(ContentType.JSON).body(body(info))
        .when().post("/api/orders")
        .then().statusCode(409).body("message", equalTo("insufficient stock"));
    }
}
"""

# 정상 코드 (petclinic 실측): 같은 404 라도 **엔드포인트가 다르면** 요청 자체가 케이스를
# 구분하므로 본문 구분 단언을 강요하지 않는다.
B4_GOOD_DIFFERENT_ENDPOINTS = """
class OwnerApiBlackBoxIT {
    @Test
    void getMissingOwnerReturns404() {
        authenticated().when().get("/api/owners/{id}", 99999).then().statusCode(404);
    }

    @Test
    void updateMissingOwnerReturns404() {
        authenticated().body(ownerJson())
            .when()
            .put("/api/owners/{id}", 99999)
            .then()
            .statusCode(404);
    }
}
"""

# 정상 코드 (diary 실측): 상태코드 단언이 헬퍼에 위임되어 리터럴이 아님 → 판단 보류
B4_GOOD_DELEGATED = """
class InternalDiariesBlackBoxTest {
    @Test
    void invalidInput_userId_EMPTY(TestInfo info) throws Exception {
        assertRejectedWithoutSideEffect(info, ContentType.JSON, jsonBody("", "제목"), 400, "Bad Request");
    }

    @Test
    void invalidInput_content_EMPTY(TestInfo info) throws Exception {
        assertRejectedWithoutSideEffect(info, ContentType.JSON, jsonBody("u", ""), 400, "Bad Request");
    }

    private void assertRejectedWithoutSideEffect(TestInfo info, ContentType contentType,
                                                 String requestBody, int expectedStatus,
                                                 String expectedProblemTitle) throws Exception {
        given().baseUri(BASE_URL).contentType(contentType).body(requestBody)
            .when().post(API_PATH)
            .then()
            .statusCode(expectedStatus)
            .body("status", equalTo(expectedStatus))
            .body("title", equalTo(expectedProblemTitle));
    }
}
"""

check("B4 나쁜 코드 탐지 (같은 엔드포인트 409 3건, 본문 미단언)",
      len(_violations(B4_BAD, "B4")), 1)
check("B4 나쁜 코드 메시지에 3건 케이스 모두 포함",
      all(n in _violations(B4_BAD, "B4")[0] for n in
          ("errorPath_backordered", "errorPath_expressOnlyStockDepleted",
           "errorPath_insufficientStock")), True)
check("B4 정상 코드 오탐 없음 (분기별 message 단언)",
      _violations(B4_GOOD_DISCRIMINATED, "B4"), [])
check("B4 정상 코드 오탐 없음 (엔드포인트가 다르면 묶지 않음)",
      _violations(B4_GOOD_DIFFERENT_ENDPOINTS, "B4"), [])
check("B4 정상 코드 오탐 없음 (상태코드가 헬퍼 파라미터라 판단 보류)",
      _violations(B4_GOOD_DELEGATED, "B4"), [])

# ---------------------------------------------------------------------------
# B8 — @BeforeAll 이 셋업 실패를 삼키고 더미값으로 진행하는가
# ---------------------------------------------------------------------------

# 나쁜 코드 (order-service 실측): 로그인 실패 시 dummy-token 으로 진행 → 403 폭탄으로 위장
B8_BAD = """
class CreateOrderBlackBoxTest {
    private static String adminToken;

    @BeforeAll
    static void login() {
        Response resp = given()
                .baseUri(BASE_URL)
                .contentType(ContentType.JSON)
                .body("{\\"username\\":\\"admin\\",\\"password\\":\\"password\\"}")
            .when()
                .post("/api/auth/login");

        if (resp.statusCode() == 200) {
            adminToken = resp.jsonPath().getString("token");
        } else {
            adminToken = "dummy-token";
        }
    }
}
"""

# 정상 코드: 셋업 실패를 그 자리에서 실패시킨다
B8_GOOD_FAIL_FAST = """
class CreateOrderBlackBoxTest {
    private static String adminToken;

    @BeforeAll
    static void login() {
        Response resp = given()
                .baseUri(BASE_URL)
                .contentType(ContentType.JSON)
                .body("{\\"username\\":\\"admin\\",\\"password\\":\\"password\\"}")
            .when()
                .post("/api/auth/login");

        assertEquals(200, resp.statusCode(), "셋업 로그인 실패 — 이후 테스트는 의미가 없다");
        adminToken = resp.jsonPath().getString("token");
    }
}
"""

# 정상 코드 (valid 픽스처): HTTP 호출 없이 인프라만 초기화한다
B8_GOOD_INFRA_ONLY = """
class OrderBlackBoxTest {
    @BeforeAll
    static void setup() throws Exception {
        dbConnection = DriverManager.getConnection(
            System.getProperty("test.db.url", "jdbc:mysql://localhost:3306/orderdb"),
            System.getProperty("test.db.user", "test"),
            System.getProperty("test.db.password", "test")
        );
    }
}
"""

# 오탐 반례: 주석/Javadoc 안에서 dummy-token 을 **설명만** 하는 경우 (D3 류 오탐 방지)
B8_GOOD_COMMENT_ONLY = """
class CreateOrderBlackBoxTest {
    /**
     * 과거 이 셋업은 로그인 실패 시 adminToken = "dummy-token" 으로 폴백했다.
     * 지금은 즉시 실패시킨다.
     */
    @BeforeAll
    static void login() {
        // adminToken = "dummy-token"; ← 이렇게 하면 안 된다
        Response resp = given().baseUri(BASE_URL).when().post("/api/auth/login");
        assertEquals(200, resp.statusCode());
        adminToken = resp.jsonPath().getString("token");
    }
}
"""

check("B8 나쁜 코드 탐지 (더미 토큰 폴백)",
      len(_violations(B8_BAD, "B8")) >= 1, True)
check("B8 나쁜 코드 메시지에 셋업 메서드명 포함",
      all("login()" in v for v in _violations(B8_BAD, "B8")), True)
check("B8 정상 코드 오탐 없음 (fail-fast 셋업)",
      _violations(B8_GOOD_FAIL_FAST, "B8"), [])
check("B8 정상 코드 오탐 없음 (인프라 초기화만)",
      _violations(B8_GOOD_INFRA_ONLY, "B8"), [])
check("B8 주석 속 더미 토큰 언급은 오탐 아님 (리터럴/주석 마스킹)",
      _violations(B8_GOOD_COMMENT_ONLY, "B8"), [])

# ---------------------------------------------------------------------------
# B7 — testId 결정성 (경고)
# ---------------------------------------------------------------------------

B7_DETERMINISTIC = """
class XxxBlackBoxTest {
    private String testId(TestInfo info) {
        return String.format("T%09d",
            Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000_000);
    }
}
"""

B7_RUN_SCOPED = """
class XxxBlackBoxTest {
    private static final String RUN_ID = System.getProperty("test.run.id",
            Long.toHexString(java.util.UUID.randomUUID().getMostSignificantBits() & 0xFFFFFFL));

    private String testId(TestInfo info) {
        return String.format("T%s%06d", RUN_ID,
            Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000);
    }
}
"""

check("B7 결정적 testId 경고", len(_warnings(B7_DETERMINISTIC, "B7")), 1)
check("B7 실행 단위 난수 접두어가 있으면 경고 없음", _warnings(B7_RUN_SCOPED, "B7"), [])

# ---------------------------------------------------------------------------
# SQLSPLIT — SQL 실행 문맥의 naive `.split(";")` 금지 (독푸딩 실측 결함)
#
# 생성 테스트의 executeSqlTemplate 이 따옴표를 무시하고 `;` 로 문장을 잘라,
# SPECIAL_CHAR 변조값('a;b') 리터럴에서 teardown 이 부분 실행 → 다른 테스트의
# 행 삭제까지 실측됐다. 따옴표 인지 분할 헬퍼(splitSqlStatements)를 안내한다.
# ---------------------------------------------------------------------------

# 나쁜 코드 (order-api 독푸딩 실측): SQL 템플릿을 읽어 `;` 로 naive 분할 후 실행
SQLSPLIT_BAD_TEMPLATE_HELPER = """
class OrderDetailGetBlackBoxTest {
    private static void executeSqlTemplate(String resourcePath, Map<String, String> params) {
        try (Connection conn = getDbConnection();
             InputStream is = OrderDetailGetBlackBoxTest.class.getClassLoader().getResourceAsStream(resourcePath);
             Statement stmt = conn.createStatement()) {
            String sql = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            for (Map.Entry<String, String> entry : params.entrySet()) {
                sql = sql.replace("${" + entry.getKey() + "}", entry.getValue());
            }
            String withoutComments = java.util.Arrays.stream(sql.split("\\n"))
                    .filter(line -> !line.trim().startsWith("--"))
                    .collect(java.util.stream.Collectors.joining("\\n"));
            for (String statement : withoutComments.split(";")) {
                String trimmed = statement.trim();
                if (!trimmed.isEmpty()) stmt.execute(trimmed);
            }
        } catch (Exception e) {
            throw new RuntimeException("SQL template execution failed: " + resourcePath, e);
        }
    }
}
"""

# 나쁜 코드 (정규식 변형): `split("\\s*;\\s*")` 도 따옴표를 모르는 건 마찬가지다
SQLSPLIT_BAD_REGEX_VARIANT = """
class OrderBlackBoxTest {
    private void runSql(Connection conn, String sql) throws Exception {
        try (Statement st = conn.createStatement()) {
            for (String stmt : sql.split("\\\\s*;\\\\s*")) {
                if (!stmt.trim().isEmpty()) {
                    st.executeUpdate(stmt);
                }
            }
        }
    }
}
"""

# 정상 코드: SQL 실행 문맥이 아닌 일반 문자열 split 은 잡지 않는다 (오탐 방지)
SQLSPLIT_GOOD_PLAIN_STRING = """
class OrderBlackBoxTest {
    @Test
    void happyPath_contentNegotiation() {
        String header = "application/json;charset=UTF-8";
        String[] parts = header.split(";");
        given().accept(parts[0]).when().get("/api/orders").then().statusCode(200);
    }
}
"""

# 정상 코드: 같은 메서드에 JDBC 실행이 있어도, SQL 이 아닌 헤더 split 은 잡지 않는다
SQLSPLIT_GOOD_HEADER_WITH_JDBC = """
class OrderBlackBoxTest {
    @Test
    void happyPath_lookupByHeader(TestInfo info) throws Exception {
        String acceptHeader = "application/json;charset=UTF-8";
        String[] parts = acceptHeader.split(";");
        try (PreparedStatement ps = conn.prepareStatement("SELECT COUNT(*) FROM orders WHERE id = ?")) {
            ps.setString(1, parts[0]);
            ResultSet rs = ps.executeQuery();
            assertTrue(rs.next());
        }
    }
}
"""

# 정상 코드: 세미콜론이 아닌 구분자 split 은 대상이 아니다
SQLSPLIT_GOOD_NEWLINE_SPLIT = """
class OrderBlackBoxTest {
    private void runSql(Connection conn, String sql) throws Exception {
        try (Statement st = conn.createStatement()) {
            for (String line : sql.split("\\n")) {
                if (!line.trim().isEmpty()) {
                    st.execute(line.trim());
                }
            }
        }
    }
}
"""

# 정상 코드: 주석 속 `.split(";")` 언급은 위반이 아니다
SQLSPLIT_GOOD_COMMENT_ONLY = """
class OrderBlackBoxTest {
    private void runSql(Connection conn, String sql) throws Exception {
        // 과거에는 sql.split(";") 로 나눴지만 지금은 따옴표 인지 분할을 쓴다
        try (Statement st = conn.createStatement()) {
            for (String stmt : splitSqlStatements(sql)) {
                st.execute(stmt);
            }
        }
    }
}
"""

check("SQLSPLIT 나쁜 코드 탐지 (SQL 템플릿 헬퍼의 naive split)",
      len(_violations(SQLSPLIT_BAD_TEMPLATE_HELPER, "SQLSPLIT")), 1)
_sqlsplit_first = (_violations(SQLSPLIT_BAD_TEMPLATE_HELPER, "SQLSPLIT") or [""])[0]
check("SQLSPLIT 나쁜 코드 메시지에 메서드명·헬퍼명 포함",
      "executeSqlTemplate" in _sqlsplit_first and "splitSqlStatements" in _sqlsplit_first,
      True)
check("SQLSPLIT 정규식 변형(\\\\s*;\\\\s*)도 탐지",
      len(_violations(SQLSPLIT_BAD_REGEX_VARIANT, "SQLSPLIT")), 1)
check("SQLSPLIT SQL 문맥 아닌 일반 split 오탐 없음",
      _violations(SQLSPLIT_GOOD_PLAIN_STRING, "SQLSPLIT"), [])
check("SQLSPLIT JDBC 있어도 헤더 split 은 오탐 없음",
      _violations(SQLSPLIT_GOOD_HEADER_WITH_JDBC, "SQLSPLIT"), [])
check("SQLSPLIT 세미콜론 아닌 구분자는 대상 아님",
      _violations(SQLSPLIT_GOOD_NEWLINE_SPLIT, "SQLSPLIT"), [])
check("SQLSPLIT 주석 속 언급은 오탐 없음",
      _violations(SQLSPLIT_GOOD_COMMENT_ONLY, "SQLSPLIT"), [])

# 오탐 (Claude 재현): SQL 실행 + .sql 리소스 읽기가 있는 메서드 안의 "무관한" 체인 split —
# 수신자 체인(contentType.trim())이 SQL 과 무관한데도 체인이라는 이유만으로 위반 판정됐다
SQLSPLIT_GOOD_UNRELATED_CHAIN_WITH_SQL_RESOURCE = """
class OrderBlackBoxTest {
    private void setupFromScript(Connection conn) throws Exception {
        InputStream is = getClass().getClassLoader().getResourceAsStream("sql/test-setup.sql");
        String ddl = new String(is.readAllBytes(), StandardCharsets.UTF_8);
        try (Statement st = conn.createStatement()) {
            st.execute(ddl);
        }
        String contentType = "application/json;charset=UTF-8";
        String mime = contentType.trim().split(";")[0];
    }
}
"""

# 진짜 위반: 체인 호출이어도 기저 식별자가 SQL 계열이면 잡아야 한다 (좁힘의 회귀 방지)
SQLSPLIT_BAD_SQLISH_CHAIN = """
class OrderBlackBoxTest {
    private void runSql(Connection conn, String sqlText) throws Exception {
        try (Statement st = conn.createStatement()) {
            for (String stmt : sqlText.trim().split(";")) {
                if (!stmt.trim().isEmpty()) st.execute(stmt);
            }
        }
    }
}
"""

# 진짜 위반: 기저 식별자 이름이 SQL 계열이 아니어도 체인이 .sql 리소스 읽기에서 나오면 잡는다
SQLSPLIT_BAD_RESOURCE_READ_CHAIN = """
class OrderBlackBoxTest {
    private void runScript(Connection conn, String resourcePath) throws Exception {
        InputStream is = getClass().getClassLoader().getResourceAsStream(resourcePath);
        try (Statement st = conn.createStatement()) {
            for (String stmt : new String(is.readAllBytes(), StandardCharsets.UTF_8).split(";")) {
                if (!stmt.trim().isEmpty()) st.execute(stmt);
            }
        }
    }
}
"""

check("SQLSPLIT [FP] .sql 리소스 읽는 메서드의 무관한 체인 split 은 오탐 없음",
      _violations(SQLSPLIT_GOOD_UNRELATED_CHAIN_WITH_SQL_RESOURCE, "SQLSPLIT"), [])
check("SQLSPLIT SQL 계열 기저 식별자의 체인 split 은 여전히 위반",
      len(_violations(SQLSPLIT_BAD_SQLISH_CHAIN, "SQLSPLIT")), 1)
check("SQLSPLIT 리소스 읽기 체인의 split 도 여전히 위반",
      len(_violations(SQLSPLIT_BAD_RESOURCE_READ_CHAIN, "SQLSPLIT")), 1)

# ---------------------------------------------------------------------------
# 마스킹 계약 — 리터럴/주석 내용은 구조 스캔에서 제외되고 오프셋은 보존된다
# ---------------------------------------------------------------------------

_masked = ctc._mask_java('class A { /* @Test */ String s = "a;b\\"c"; }')
check("마스킹 후에도 길이(오프셋) 보존",
      len(_masked), len('class A { /* @Test */ String s = "a;b\\"c"; }'))
check("주석 속 애노테이션 제거", "@Test" in _masked, False)
check("문자열 내용 제거(구분자는 유지)", '"' in _masked and "a;b" not in _masked, True)

# ---------------------------------------------------------------------------
# D3: 주석/Javadoc 안의 금지 키워드는 위반이 아니다.
#     Step 0.5는 "기존 자산이 in-process(@SpringBootTest / MockMvc)라 재사용하지 않는다"는
#     판정 근거를 Javadoc에 남기라고 요구한다 — 그 설명이 exit 1을 내면 두 지침이 충돌한다.
# ---------------------------------------------------------------------------
def _validate(source: str):
    with tempfile.TemporaryDirectory() as d:
        jf = Path(d, "T.java")
        jf.write_text(source, encoding="utf-8")
        return ctc.validate_java_file(str(jf))


javadoc_only = '''
/**
 * Black-Box API Integration Test
 *
 * Existing coverage 판정: 기존 테스트는 in-process(@SpringBootTest / MockMvc)이므로
 * 재사용하지 않는다. @MockBean, @Autowired, stubFor( 를 쓰는 자산은 블랙박스가 아니다.
 */
class T {
    // 아래 주석은 설명일 뿐이다: mockStatic, MockedConstruction, org.mockito. 금지
    @Test
    void happyPath() {
        given().get("/api/x").then().statusCode(200);
    }
}
'''
valid, violations, _ = _validate(javadoc_only)
check("D3 Javadoc/주석 속 금지 키워드는 위반 아님", violations, [])
check("D3 주석만 있는 파일은 valid", valid, True)

real_violation = '''
/** 이 주석은 무해하다: @MockBean */
class T {
    @MockBean
    private FooService foo;
}
'''
valid, violations, _ = _validate(real_violation)
check("D3 실제 코드의 금지 키워드는 여전히 위반", valid, False)
check("D3 위반 1건만 보고(주석 중복 계상 없음)",
      [v for v in violations if "@MockBean" in v], ["금지 키워드 발견: @MockBean"])

commented_import = '''
class T {
    // import com.example.demo.service.FooService;  ← 예전에 쓰던 방식
}
'''
pat = ctc._build_internal_import_pattern([r'com\.example\.demo\.'])
with tempfile.TemporaryDirectory() as d:
    jf = Path(d, "T.java")
    jf.write_text(commented_import, encoding="utf-8")
    check("D3 주석 내부 import 무시", ctc.validate_java_file(str(jf), pat)[1], [])
    jf.write_text("import com.example.demo.service.FooService;\nclass T {}\n",
                  encoding="utf-8")
    check("D3 실제 내부 import는 위반",
          len(ctc.validate_java_file(str(jf), pat)[1]), 1)

# 문자열 리터럴은 보존해야 한다 — 리터럴 속 '//'를 주석으로 오인하면 뒤의 진짜 위반을 놓친다
literal_then_violation = '''
class T {
    String url = "http://localhost:8080/api";
    @MockBean private Foo foo;
}
'''
check("D3 문자열 속 '//' 뒤의 실제 위반을 놓치지 않음",
      _validate(literal_then_violation)[0], False)

block_comment_then_violation = '''
class T {
    String s = "/* not a comment */";
    @Autowired private Foo foo;
}
'''
check("D3 문자열 속 블록 주석 기호 뒤의 위반도 탐지",
      _validate(block_comment_then_violation)[0], False)

check("D3 strip_java_comments는 줄 수를 보존",
      ctc.strip_java_comments("a\n// x\n/* y\n z */\nb").count("\n"),
      "a\n// x\n/* y\n z */\nb".count("\n"))


# REQ-016/019/020/023/049: batch 프로파일 규칙
# 기존 selftest 는 모듈을 `ctc` 로 로드한다. 메서드 파서는 기존 `_parse_methods(java_code) -> list[_JavaMethod]` 를 그대로 쓴다.
def _bb(code, bm=None, wiremock_dir=None):
    masked = ctc._mask_java(code)
    methods = ctc._parse_methods(code)
    return ctc.analyze_batch_rules(code, masked, methods, bm, wiremock_dir)

_OK = '''import org.junit.jupiter.api.Test; import java.time.Duration; import java.util.List;
@org.junit.jupiter.api.parallel.ResourceLock(value = "batch:global", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)
@org.junit.jupiter.api.parallel.ResourceLock(value = "table:ORDERS", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)
class T { @Test void happyPath_x() throws Exception {
  BatchLauncher.Result r = BatchLauncher.launch("T1", List.of("--spring.batch.job.name=settlementJob"), Duration.ofMinutes(3));
  BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1");
  org.junit.jupiter.api.Assertions.assertEquals("COMPLETED", e.status()); org.junit.jupiter.api.Assertions.assertEquals(0, r.exitCode()); } }'''
_BM = {"parallel_safety": {"verdict": "partitioned", "tables": [{"name": "ORDERS", "access": "read"}]}, "external_isolation": {"mode": "url_prefix"}, "exit_code": {"generator": "none"}, "kind": "batch_job"}
v, w = _bb(_OK, _BM)
check("REQ-016: 정상 배치 테스트 위반 0", v, [])

_BB1 = _OK.replace("import java.util.List;", "import java.util.List; import org.springframework.batch.test.JobLauncherTestUtils;")
check("REQ-016: BB1 JobLauncherTestUtils import", any(x.startswith("[BB1]") for x in _bb(_BB1, _BM)[0]), True)
_BB2 = _OK.replace('BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1");\n  org.junit.jupiter.api.Assertions.assertEquals("COMPLETED", e.status()); ', "")
check("REQ-019: BB2 exit code 단독 단언", any(x.startswith("[BB2]") for x in _bb(_BB2, _BM)[0]), True)
check("REQ-016: BB3 Duration 누락", any(x.startswith("[BB3]") for x in _bb(_OK.replace(", Duration.ofMinutes(3)", ""), _BM)[0]), True)
check("REQ-016: BB3 11분 초과", any(x.startswith("[BB3]") for x in _bb(_OK.replace("Duration.ofMinutes(3)", "Duration.ofMinutes(11)"), _BM)[0]), True)
check("REQ-016: BB3 10분은 허용", any(x.startswith("[BB3]") for x in _bb(_OK.replace("Duration.ofMinutes(3)", "Duration.ofMinutes(10)"), _BM)[0]), False)
_NOLOCK = _OK.replace('@org.junit.jupiter.api.parallel.ResourceLock(value = "table:ORDERS", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)\n', "")
check("REQ-020: BB4 락 누락", any(x.startswith("[BB4]") for x in _bb(_NOLOCK, _BM)[0]), True)
_WRONGMODE = {"parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "ORDERS", "access": "read_write"}]}, "external_isolation": {"mode": "none"}, "exit_code": {"generator": "none"}, "kind": "batch_job"}
check("REQ-020: BB4 read_write 테이블에 READ 락", any(x.startswith("[BB4]") for x in _bb(_OK, _WRONGMODE)[0]), True)
_LOCKMAP = {"parallel_safety": {"verdict": "partitioned", "tables": [{"name": "ORDERS", "access": "read"}]}, "external_isolation": {"mode": "lock", "externals": ["RateClient"]}, "exit_code": {"generator": "none"}, "kind": "batch_job"}
check("REQ-049: lock 모드인데 wiremock 락 없음 → BB4", any(x.startswith("[BB4]") and "wiremock:RateClient" in x for x in _bb(_OK, _LOCKMAP)[0]), True)
_WITHWM = _OK.replace("class T {", '@org.junit.jupiter.api.parallel.ResourceLock(value = "wiremock:RateClient", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ_WRITE)\nclass T {')
check("REQ-049: wiremock 락 있으면 통과", any(x.startswith("[BB4]") for x in _bb(_WITHWM, _LOCKMAP)[0]), False)
import tempfile as _tf, json as _js, os as _os  # noqa: E402
_wm = _tf.mkdtemp(); _os.makedirs(_wm, exist_ok=True)
open(_os.path.join(_wm, "bad.json"), "w").write(_js.dumps({"request": {"method": "GET", "urlPathPattern": "/rates/.*"}, "response": {"status": 200}}))
check("REQ-016: BB5 프리픽스 없는 스텁", any(x.startswith("[BB5]") for x in _bb(_OK, _BM, _wm)[0]), True)
open(_os.path.join(_wm, "bad.json"), "w").write(_js.dumps({"request": {"method": "GET", "urlPathPattern": "/t/${TID}/rates/.*"}, "response": {"status": 200}}))
check("REQ-016: BB5 프리픽스 있으면 통과", any(x.startswith("[BB5]") for x in _bb(_OK, _BM, _wm)[0]), False)
_LOG = _OK.replace("assertEquals(0, r.exitCode());", 'assertEquals(0, r.exitCode()); org.junit.jupiter.api.Assertions.assertTrue(r.stdout().contains("NullPointerException"));')
check("REQ-016: BB6 로그 문구 단언 경고", any(x.startswith("[BB6]") for x in _bb(_LOG, _BM)[1]), True)
_RUNMAP = {"kind": "runner", "parallel_safety": {"verdict": "shared_scan", "tables": []}, "external_isolation": {"mode": "none"}, "exit_code": {"generator": "none"}}
_RUN = _OK.replace("assertEquals(0, r.exitCode());", "assertEquals(2, r.exitCode());").replace('@org.junit.jupiter.api.parallel.ResourceLock(value = "table:ORDERS", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)\n', "")
check("REQ-023: BB7 generator none 에 비0 exit 기대 경고", any(x.startswith("[BB7]") for x in _bb(_RUN, _RUNMAP)[1]), True)


# Fix round 1: verdict 기준 락 모드 / Javadoc 속 "class" / Millis 가중
_INS = {"parallel_safety": {"verdict": "partitioned", "tables": [{"name": "SETTLEMENT", "access": "insert"}]}, "external_isolation": {"mode": "none"}, "exit_code": {"generator": "none"}, "kind": "batch_job"}
_SET_R = _OK.replace("table:ORDERS", "table:SETTLEMENT")
_SET_RW = _SET_R.replace("ResourceAccessMode.READ)", "ResourceAccessMode.READ_WRITE)")
check("REQ-020: partitioned + insert + READ 락 → BB4 없음", any(x.startswith("[BB4]") for x in _bb(_SET_R, _INS)[0]), False)
check("REQ-020: partitioned + insert + READ_WRITE 락 → BB4 없음", any(x.startswith("[BB4]") for x in _bb(_SET_RW, _INS)[0]), False)
check("REQ-020: BB4 Javadoc 속 class 단어 오탐 없음", any(x.startswith("[BB4]") for x in _bb("/** This class verifies the batch. */\n" + _OK, _BM)[0]), False)
check("REQ-016: BB3 ofMillis(900000) 초과", any(x.startswith("[BB3]") for x in _bb(_OK.replace("Duration.ofMinutes(3)", "Duration.ofMillis(900000)"), _BM)[0]), True)


# final fix round: B1 전역 락 / B2 BB5 Job 범위 / B3 테스트 어노테이션·assert 필수 / H2 BB2 마커는 단언 인자 안에서만
_A = "org.junit.jupiter.api.Assertions."
_SETUP_ONLY = '''import org.junit.jupiter.api.Test; import java.time.Duration; import java.util.List;
class T { @Test void happyPath_x() throws Exception {
  Db.execute(Db.resource("sql/x-setup.sql"), java.util.Map.of("TID", "T1"));
  BatchLauncher.Result r = BatchLauncher.launch("T1", List.of("--spring.batch.job.name=settlementJob"), Duration.ofMinutes(3));
  %sassertEquals(0, r.exitCode()); } }''' % _A
check("REQ-019: H2 Db.execute 셋업 + exitCode 만 단언 → BB2", any(x.startswith("[BB2]") for x in _bb(_SETUP_ONLY)[0]), True)
_STATUS_ONLY = _SETUP_ONLY.replace("assertEquals(0, r.exitCode());", 'assertEquals(0, r.exitCode()); String s = r.status();')
check("REQ-019: H2 `.status()` 문자열만으로는 BB2 통과 안 됨", any(x.startswith("[BB2]") for x in _bb(_STATUS_ONLY)[0]), True)
_META_NO_ASSERT = _SETUP_ONLY.replace("%sassertEquals(0, r.exitCode());" % _A,
                                      'BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1"); System.out.println(e);')
check("REQ-019: B3 BatchMeta 조회만 하고 assert 없음 → BB2", any(x.startswith("[BB2]") for x in _bb(_META_NO_ASSERT)[0]), True)
_DB_ASSERT = _SETUP_ONLY.replace("assertEquals(0, r.exitCode());", 'assertEquals(3, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE PARTNER_ID = ?", "P1"));')
check("REQ-019: H2 Db.count 결과를 assert 인자로 → BB2 통과", any(x.startswith("[BB2]") for x in _bb(_DB_ASSERT)[0]), False)
_DERIVED = _OK.replace('e.status()); ', 'e.status()); ').replace('BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1");\n  org.junit.jupiter.api.Assertions.assertEquals("COMPLETED", e.status()); ',
                                                             'BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1");\n  BatchMeta.Step st = e.step("s");\n  org.junit.jupiter.api.Assertions.assertEquals(3, st.writeCount()); ')
check("REQ-019: H2 BatchMeta 파생 변수(exec→step) 단언 → BB2 통과", any(x.startswith("[BB2]") for x in _bb(_DERIVED)[0]), False)
_HELPER = _SETUP_ONLY.replace("class T {", 'class T { private static long rows(String p) throws Exception { return Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE PARTNER_ID = ?", p); }\n') \
                     .replace("assertEquals(0, r.exitCode());", 'assertEquals(0, rows("P1"));')
check("REQ-019: H2 조회 헬퍼 호출을 assert 인자로 → BB2 통과", any(x.startswith("[BB2]") for x in _bb(_HELPER)[0]), False)
check("REQ-019: B3 @ParameterizedTest 도 BB2 대상", any(x.startswith("[BB2]") for x in _bb(_SETUP_ONLY.replace("@Test", "@org.junit.jupiter.params.ParameterizedTest"))[0]), True)
check("REQ-016: B3 @RepeatedTest 도 BB3 대상", any(x.startswith("[BB3]") for x in _bb(_OK.replace("@Test", "@org.junit.jupiter.api.RepeatedTest(2)").replace(", Duration.ofMinutes(3)", ""), _BM)[0]), True)

# final polish: C2 모든 launch 호출의 Duration / C3 assert 인자의 문자열 리터럴은 관측 근거가 아님
_TWO = _OK.replace('Duration.ofMinutes(3));', 'Duration.ofMinutes(3));\n  BatchLauncher.Result r2 = BatchLauncher.launch("T2", List.of("--spring.batch.job.name=settlementJob"));', 1)
check("REQ-016: C2 두 번째 launch 에 Duration 없음 → BB3", any(x.startswith("[BB3]") and "2번째" in x for x in _bb(_TWO, _BM)[0]), True)
_TWO_LONG = _TWO.replace('List.of("--spring.batch.job.name=settlementJob"));', 'List.of("--spring.batch.job.name=settlementJob"), Duration.ofMinutes(60));')
check("REQ-016: C2 두 번째 launch 가 60분 → BB3", any(x.startswith("[BB3]") and "2번째" in x for x in _bb(_TWO_LONG, _BM)[0]), True)
_TWO_OK = _TWO.replace('List.of("--spring.batch.job.name=settlementJob"));', 'List.of("--spring.batch.job.name=settlementJob"), Duration.ofSeconds(90));')
check("REQ-016: C2 두 launch 모두 Duration ≤10분 → BB3 없음", any(x.startswith("[BB3]") for x in _bb(_TWO_OK, _BM)[0]), False)
_MSG_BYPASS = _SETUP_ONLY.replace("assertEquals(0, r.exitCode());", 'assertEquals(0, r.exitCode(), "BatchMeta.status expected");')
check("REQ-019: C3 assert 메시지 리터럴 속 BatchMeta. 는 BB2 통과 근거 아님", any(x.startswith("[BB2]") for x in _bb(_MSG_BYPASS)[0]), True)
_MSG_BYPASS2 = _SETUP_ONLY.replace("assertEquals(0, r.exitCode());", 'assertTrue(r.exitCode() == 0, "Db.count(x) BATCH_JOB_EXECUTION");')
check("REQ-019: C3 리터럴 속 Db.count / BATCH_JOB_EXECUTION 도 근거 아님", any(x.startswith("[BB2]") for x in _bb(_MSG_BYPASS2)[0]), True)

_VAR_BYPASS = _SETUP_ONLY.replace("assertEquals(0, r.exitCode());", 'String note = "BatchMeta.status"; assertEquals("BatchMeta.status", note);')
check("REQ-019: C3 리터럴을 담은 변수 단언도 BB2 통과 근거 아님", any(x.startswith("[BB2]") for x in _bb(_VAR_BYPASS)[0]), True)

_GLOBAL = {"kind": "runner", "file_stem": "PurgeRunner", "parallel_safety": {"verdict": "shared_scan", "tables": []}, "external_isolation": {"mode": "none"}, "exit_code": {"generator": "ExitCodeGenerator"}}
_NOLOCK_RUN = _NOLOCK
check("REQ-020: B1 tables 빈 shared_scan → batch:global 락 필수", any(x.startswith("[BB4]") and "batch:global" in x for x in _bb(_NOLOCK_RUN, _GLOBAL)[0]), True)
_WITH_GLOBAL = _NOLOCK.replace("ResourceLock(value = \"batch:global\", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)",
                               "ResourceLock(value = \"batch:global\", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ_WRITE)")
check("REQ-020: B1 batch:global READ_WRITE 있으면 통과", any(x.startswith("[BB4]") for x in _bb(_WITH_GLOBAL, _GLOBAL)[0]), False)
check("REQ-020: B1 빈 tables 진입점의 batch:global READ 는 거부", any(x.startswith("[BB4]") and "batch:global" in x for x in _bb(_NOLOCK, _GLOBAL)[0]), True)
_NOGLOBAL = _OK.replace('@org.junit.jupiter.api.parallel.ResourceLock(value = "batch:global", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)\n', "")
check("REQ-020: Round2 테이블 락만 있고 batch:global 없음 → BB4", any(x.startswith("[BB4]") and "batch:global" in x for x in _bb(_NOGLOBAL, _BM)[0]), True)
check("REQ-020: Round2 batch-map 없어도 launch 하는 클래스는 batch:global 필수", any("batch:global" in x for x in _bb(_NOGLOBAL)[0]), True)
_STRICT = _OK.replace('"batch:global", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)', '"batch:global", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ_WRITE)')
check("REQ-020: Round2 partitioned 클래스의 batch:global READ_WRITE(더 강한 모드) 허용", any(x.startswith("[BB4]") for x in _bb(_STRICT, _BM)[0]), False)
_UNK_EMPTY = dict(_GLOBAL, kind="batch_job", parallel_safety={"verdict": "unknown", "tables": []})
check("REQ-020: B1 tables 빈 unknown Job 도 batch:global 필수", any("batch:global" in x for x in _bb(_NOLOCK, _UNK_EMPTY)[0]), True)

_wm2 = _tf.mkdtemp()
open(_os.path.join(_wm2, "other-job-rate.json"), "w").write(_js.dumps({"request": {"method": "GET", "urlPathPattern": "/rates/.*"}, "response": {"status": 200}}))
open(_os.path.join(_wm2, "settlement-job-rate-success.json"), "w").write(_js.dumps({"request": {"method": "GET", "urlPathPattern": "/t/${TID}/rates/.*"}, "response": {"status": 200}}))
_BM_STEM = dict(_BM, file_stem="settlementJob")
check("REQ-016: B2 다른 Job 매핑이 섞인 디렉터리 → BB5 미위반", any(x.startswith("[BB5]") for x in _bb(_OK, _BM_STEM, _wm2)[0]), False)
open(_os.path.join(_wm2, "settlement-job-rate-bad.json"), "w").write(_js.dumps({"request": {"method": "GET", "urlPathPattern": "/rates/.*"}, "response": {"status": 200}}))
check("REQ-016: B2 이 Job 매핑의 프리픽스 누락은 BB5", [x for x in _bb(_OK, _BM_STEM, _wm2)[0] if x.startswith("[BB5]")],
      ["[BB5] settlement-job-rate-bad.json: WireMock 스텁 경로가 /t/${TID}/ 프리픽스로 시작하지 않습니다 (external_isolation=url_prefix)"])
check("REQ-016: B2 job-kebab 변환", (ctc._job_kebab("settlementJob"), ctc._job_kebab("daily-settlement.v2"), ctc._job_kebab("PurgeRunner")),
      ("settlement-job", "daily-settlement-v2", "purge-runner"))


# REQ-137~142/169: scheduled 프로파일 규칙 SB1~SB7
def _sb(code, bm=None):
    masked = ctc._mask_java(code)
    methods = ctc._parse_methods(code)
    return ctc.analyze_scheduled_rules(code, masked, methods, bm)

_SHEAD = """@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleSchedulerSettleDailyScheduledBlackBoxTest {
"""
_SOK = _SHEAD + """
    @Test
    void happyPath_settleDaily_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid,
                    "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()),
                    Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
        }
    }
}
"""
_SPROP = _SHEAD + """
    @Test
    void happyPath_settleDaily_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher app = ScheduledLauncher.start(tid,
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl(),
                            "--app.settle.cron=${FIRE_CRON}"),
                    Duration.ofSeconds(20))) {
                app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'", 3, Duration.ofSeconds(60));
                assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));
            }                                                                                           // stop() → docker stop/rm
        }
    }
}
"""
_SPROP_SETUP_AFTER = _SPROP.replace(
    '            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));\n', '').replace(
    '                app.awaitDb(', '                s.db().executeFile("sql/late.sql", Map.of("TID", tid));\n                app.awaitDb(')
_SNOTARGET = _SHEAD + """
    @Test
    void noTarget_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#nope",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertFalse(r.invoke().ok());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }
}
"""
_BM_SCHED = {"kind": "scheduled_method", "isolation": {"mode": "db_per_test"}, "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "ORDERS", "access": "read_write"}]}}
_sbv = lambda code, bm=_BM_SCHED: _sb(code, bm)[0]
_has = lambda tag, code, bm=_BM_SCHED: any(v.startswith(tag) for v in _sbv(code, bm))
check("REQ-142: 기준 코드 통과", _sbv(_SOK), [])
check("REQ-142: property 코드 통과", _sbv(_SPROP), [])
check("REQ-141b: noTarget 코드 통과", _sbv(_SNOTARGET), [])
check("REQ-137: @SpringBootTest → SB1", _has("[SB1]", "@SpringBootTest\n" + _SOK), True)
check("REQ-137: SpringApplication.run → SB1", _has("[SB1]", _SOK.replace("InvokeLauncher.Result r =", "SpringApplication.run(App.class); InvokeLauncher.Result r =")), True)
check("REQ-137: new SettleScheduler → SB1", _has("[SB1]", _SOK.replace("String tid =", "new SettleScheduler(null, null); String tid =")), True)
check("REQ-169: stdout 단언 → SB6", _has("[SB6]", _SOK.replace('assertTrue(r.invoke().ok(), r.stderr());', 'assertTrue(r.invoke().ok(), r.stderr()); assertTrue(r.stdout().contains("done"));')), True)
check("REQ-169: 메시지 인자 r.stderr() 는 허용", _has("[SB6]", _SOK), False)
_only_ok = _SOK.replace('assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = \'DONE\'"));', '').replace('assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = \'PENDING\'"));', '')
check("REQ-138a: invoke().ok() 만 → SB2", _has("[SB2]", _only_ok), True)
check("REQ-138c: 문자열 안 Db. 는 무시", _has("[SB2]", _only_ok.replace('r.stderr()', '"Db.count expected"')), True)
check("REQ-138b: 대상 호출 + s.db().count 단언 → SB2 없음", _has("[SB2]", _SOK), False)
_only_start = _SPROP.replace('                app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = \'DONE\'", 3, Duration.ofSeconds(60));\n', '').replace('                assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));\n', '                assertTrue(true);\n')
_only_await = _SPROP.replace('ScheduledLauncher app = ScheduledLauncher.start(', 'ScheduledLauncher app = open(').replace('                assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));\n', '                assertTrue(true);\n').replace('app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = \'DONE\'"', 'app.awaitDb(null, "x"')
check("REQ-138d: ScheduledLauncher.start( 가 대상 호출로 인식 → 단언 없으면 SB2", _has("[SB2]", _only_start), True)
check("REQ-138d: .awaitDb( 가 대상 호출로 인식 → 단언 없으면 SB2", _has("[SB2]", _only_await), True)
check("REQ-138d: InvokeLauncher.launch( 가 대상 호출로 인식 → 단언 없으면 SB2", _has("[SB2]", _only_ok), True)
check("REQ-138d: ScheduledLauncher.start( + DB 단언 → SB2 없음", _has("[SB2]", _SPROP), False)
check("REQ-139: 두 번째 awaitDb Duration 누락 → SB3", _has("[SB3]", _SPROP.replace('app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = \'DONE\'", 3, Duration.ofSeconds(60));', 'app.awaitDb(s.db(), "SELECT 1", 1, Duration.ofSeconds(5)); app.awaitDb(s.db(), "SELECT 2", 1, TIMEOUT);')), True)
check("REQ-139: 11분 → SB3", _has("[SB3]", _SOK.replace("Duration.ofMinutes(2)", "Duration.ofMinutes(11)")), True)
check("REQ-139: 10분은 허용", _has("[SB3]", _SOK.replace("Duration.ofMinutes(2)", "Duration.ofMinutes(10)")), False)
check("REQ-140a: TestSchema 없이 DB 접근 → SB4", _has("[SB4]", _SOK.replace("try (TestSchema s = TestSchema.create(tid)) {", "{ Object s = null;").replace("s.db()", "Db")), True)
check("REQ-140a: create 후 close 없음 → SB4", _has("[SB4]", _SOK.replace("try (TestSchema s = TestSchema.create(tid)) {", "TestSchema s = TestSchema.create(tid); {")), True)
check("REQ-140b: lock 모드 테이블 락 누락 → SB4", any("table:ORDERS" in v for v in _sbv(_SOK, {**_BM_SCHED, "isolation": {"mode": "lock"}})), True)
check("REQ-141a: start 뒤 executeFile → SB5", _has("[SB5]", _SPROP_SETUP_AFTER), True)
check("REQ-141b: setup 없는 noTarget 은 SB5 없음", _has("[SB5]", _SNOTARGET), False)
check("REQ-141c: ScheduledLauncher try/finally 없음 → SB5", _has("[SB5]", _SPROP.replace("try (ScheduledLauncher app = ScheduledLauncher.start(", "ScheduledLauncher app = ScheduledLauncher.start(").replace("}                                                                                           // stop() → docker stop/rm", "")), True)
check("REQ-142: batch:global 누락 → SB7", _has("[SB7]", _SOK.replace('@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)', '')), True)
check("REQ-142: READ_WRITE 허용", _has("[SB7]", _SOK.replace("ResourceAccessMode.READ)", "ResourceAccessMode.READ_WRITE)")), False)
check("REQ-137: 1차 batch 프로파일은 s.db() 조회를 BB2 근거로 인정", ctc._BB_QUERY.search("s.db().count(x)") is not None, True)


check("SB6: assertEquals 값 인자 stdout → SB6", _has("[SB6]", _SOK.replace('assertTrue(r.invoke().ok(), r.stderr());', 'assertEquals("settle done", r.stdout());')), True)
check("SB6: assertEquals 값 인자 stderr().trim() → SB6", _has("[SB6]", _SOK.replace('assertTrue(r.invoke().ok(), r.stderr());', 'assertEquals("", r.stderr().trim());')), True)
check("SB6: assertEquals 3번째 메시지 stderr 는 허용", _has("[SB6]", _SOK.replace('assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = \'PENDING\'"));', 'assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = \'PENDING\'"), r.stderr());')), False)
_MULTI = _SPROP.replace("try (ScheduledLauncher app = ScheduledLauncher.start(", "try (Closeable c = open(); ScheduledLauncher app = ScheduledLauncher.start(")
check("SB5: 다중 자원 try 의 ScheduledLauncher 인정", _has("[SB5]", _MULTI), False)
check("SB4: 앞선 자원 뒤의 TestSchema 인정", _has("[SB4]", _SOK.replace("try (TestSchema s = TestSchema.create(tid)) {", "try (Closeable c = open(); TestSchema s = TestSchema.create(tid)) {")), False)
check("SB5: finally 안 중첩 블록 뒤 stop()", _has("[SB5]", _SPROP.replace("try (ScheduledLauncher app = ScheduledLauncher.start(", "ScheduledLauncher app = ScheduledLauncher.start(").replace("}                                                                                           // stop() → docker stop/rm", "} finally { if (a) { b(); } app.stop(); }")), False)
check("SB1: FQN new → SB1", _has("[SB1]", _SOK.replace("String tid =", "new com.example.settle.schedule.SettleScheduler(null); String tid =")), True)
check("SB1: quartz job_class → SB1", _has("[SB1]", _SOK.replace("String tid =", "new SettleJob(); String tid =").replace("SettleScheduler#settleDaily", "x#y"), {**_BM_SCHED, "kind": "quartz_job", "quartz": {"job_class": "com.example.settle.SettleJob"}}), True)

with tempfile.TemporaryDirectory() as _d:
    Path(_d, "settle-scheduler-settle-daily-setup.sql").write_text("INSERT INTO ORDERS (order_id) VALUES (${TID});\n", encoding="utf-8")
    check("SB4: scheduled db_per_test → teardown SQL 불필요(스키마 DROP), 그 외 프로파일·lock 모드는 요구",
          (ctc.validate_sql_files(_d, require_teardown=False), ctc.validate_sql_files(_d)), ([], ["teardown SQL 파일이 없습니다"]))

# CLI 결정 경로(main): db_per_test 가 batch-map 에 명시될 때만 teardown 면제 — lock 모드·batch-map 없음은 요구
import subprocess as _sp, json as _json2
def _cli_teardown(bm):
    with tempfile.TemporaryDirectory() as _d:
        Path(_d, "sql").mkdir()
        Path(_d, "sql", "x-setup.sql").write_text("INSERT INTO ORDERS (order_id) VALUES (${TID});\n", encoding="utf-8")
        Path(_d, "T.java").write_text(_SOK, encoding="utf-8")
        args = [sys.executable, str(_SKILL_DIR / "cli.py"), "--profile", "scheduled", "--java-file", str(Path(_d, "T.java")), "--sql-dir", str(Path(_d, "sql"))]
        if bm is not None:
            Path(_d, "bm.json").write_text(_json2.dumps(bm), encoding="utf-8")
            args += ["--batch-map", str(Path(_d, "bm.json"))]
        r = _sp.run(args, capture_output=True, text=True)
        return "teardown SQL 파일이 없습니다" in _json2.loads(r.stdout[:r.stdout.rindex("}") + 1])["violations"]
check("SB4(CLI): db_per_test batch-map → teardown 면제, lock 모드 → 요구, batch-map 없음 → 요구",
      (_cli_teardown(_BM_SCHED), _cli_teardown({**_BM_SCHED, "isolation": {"mode": "lock"}}), _cli_teardown(None)), (False, True, True))


# REQ-240~247: listener 프로파일 규칙 LB1~LB8 (3a차)
def _lb(code, bm=None, base="com.example.order"):
    return ctc.analyze_listener_rules(code, ctc._mask_java(code), ctc._parse_methods(code), bm, base_package=base)[0]

_BM_L = {"kind": "message_listener", "start_method": {"class": "com.example.order.listener.OrderEventListener", "method": "onOrderCreated"},
         "destination": {"name": "orders"}, "isolation": {"mode": "shared_correlated"}, "completion": {"mode": "offset_commit"}}
_lbm = lambda **kw: {**_BM_L, **{k: {**_BM_L[k], **v} for k, v in kw.items()}}
_LHEAD = """package com.example.order.blackbox;

import java.time.Duration;
import java.util.Map;

@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:orders", mode = ResourceAccessMode.READ)
class OrderEventListenerOnOrderCreatedListenerBlackBoxTest {
"""
_LOK = _LHEAD + """
    @Test
    void happyPath_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = \"\"\"
                {"orderId":"%s-1","amount":1200.00}\"\"\".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
        }
    }
}
"""
_LNEG = _LHEAD + """
    @Test
    void invalid_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("orders.DLT")) {
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", "{}", Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
        }
    }
}
"""
_lhas = lambda tag, code, bm=_BM_L: any(v.startswith(tag) for v in _lb(code, bm))
check("REQ-240/246: 기준 코드 통과", _lb(_LOK, _BM_L), [])
check("REQ-240/246: batch-map 없이도 기준 코드 통과", _lb(_LOK, None), [])
check("REQ-240a: @SpringBootTest → LB1", _lhas("[LB1]", "@SpringBootTest\n" + _LOK), True)
check("REQ-240a: @EmbeddedKafka → LB1", _lhas("[LB1]", "@EmbeddedKafka\n" + _LOK), True)
check("REQ-240a: @SpringRabbitTest → LB1", _lhas("[LB1]", "@SpringRabbitTest\n" + _LOK), True)
check("REQ-240a: @KafkaListener → LB1", _lhas("[LB1]", _LOK.replace("    @Test", "    @KafkaListener(topics = \"x\")\n    @Test", 1)), True)
check("REQ-240a: @RabbitListener → LB1", _lhas("[LB1]", _LOK.replace("    @Test", "    @RabbitListener(queues = \"x\")\n    @Test", 1)), True)
check("REQ-240a: SpringApplication.run → LB1", _lhas("[LB1]", _LOK.replace("String tid =", "SpringApplication.run(A.class); String tid =")), True)
check("REQ-240a: new 대상 리스너 → LB1", _lhas("[LB1]", _LOK.replace("String tid =", "new OrderEventListener(null); String tid =")), True)
check("REQ-240b: SUT 패키지 DTO import → LB1", _lhas("[LB1]", _LOK.replace("import java.util.Map;", "import java.util.Map;\nimport com.example.order.listener.OrderCreated;")), True)
check("REQ-240b: 지원 클래스(같은 패키지) import → LB1 없음", _lhas("[LB1]", _LOK.replace("import java.util.Map;", "import java.util.Map;\nimport com.example.order.blackbox.KafkaProbe.Sent;")), False)
check("REQ-240b: base-package 미지정 시 batch-map 리스너 패키지 기준", any(v.startswith("[LB1]") for v in _lb(_LOK.replace("import java.util.Map;", "import java.util.Map;\nimport com.example.order.listener.OrderCreated;"), _BM_L, None)), True)
_Lsent = _LOK.replace('''            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));''', "            assertNotNull(sent);")
check("REQ-241a: Sent 만 단언 → LB2", _lhas("[LB2]", _Lsent), True)
check("REQ-241a: DB 조회 단언 → LB2 없음", _lhas("[LB2]", _LOK), False)
_Lprobe = _Lsent.replace("assertNotNull(sent);", 'KafkaProbe.Rec r = kafka.subscribe("out").awaitRecord(x -> true, Duration.ofSeconds(5));\n            assertTrue(r.value().contains("a"));')
check("REQ-241a: 프로브 수신 변수 단언 → LB2 없음", _lhas("[LB2]", _Lprobe), False)
check("REQ-242a: Duration 리터럴 없음 → LB3", _lhas("[LB3]", _LOK.replace("Duration.ofSeconds(30)", "timeout")), True)
check("REQ-242a: 11분 → LB3", _lhas("[LB3]", _LOK.replace("Duration.ofSeconds(30)", "Duration.ofMinutes(11)")), True)
check("REQ-242a: 10분 허용", _lhas("[LB3]", _LOK.replace("Duration.ofSeconds(30)", "Duration.ofMinutes(10)")), False)
check("REQ-243a: send 인자에 tid 없음 → LB4", _lhas("[LB4]", _LOK.replace('tid + "-1", body', '"fixed-1", "{}"')), True)
check("REQ-243a: 페이로드 변수 정의에 tid(.formatted(tid)) → LB4 없음", _lhas("[LB4]", _LOK.replace('tid + "-1", body', '"k", body')), False)
check("REQ-243b: DB 단언 SQL/바인딩에 tid 없음 → LB4", _lhas("[LB4]", _LOK.replace('"SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"', '"SELECT COUNT(*) FROM ORDER_LEDGER"')), True)
check("REQ-243b: SQL 문자열 안의 tid 도 인정", _lhas("[LB4]", _LOK.replace('"SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"', '"SELECT COUNT(*) FROM ORDER_LEDGER WHERE tid = 1"')), False)
_BM_SER = _lbm(isolation={"mode": "serialized"})
_LSER_BAD = _LOK.replace("@ResourceLock(value = \"listener:orders\", mode = ResourceAccessMode.READ)", "@ResourceLock(value = \"listener:orders\", mode = ResourceAccessMode.READ_WRITE)")
check("REQ-243c: serialized 기준선 없이 절대값 → LB4", _lhas("[LB4]", _LSER_BAD, _BM_SER), True)
_LSER_OK = _LSER_BAD.replace("            String body", "            long before = ListenerEnv.sharedDb().count(\"SELECT COUNT(*) FROM ORDER_LEDGER\");\n            String body").replace(
    'assertEquals(1, ListenerEnv.sharedDb().count(\n                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));',
    'assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER") - before);')
check("REQ-243c: serialized 기준선 대비 증분 → 위반 없음", _lb(_LSER_OK, _BM_SER), [])
check("REQ-244a: offset_commit 장벽 없는 부정 단언 → LB5", _lhas("[LB5]", _LNEG.replace("            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));\n", "")), True)
check("REQ-244a: offset_commit awaitProcessed 선행 → LB5 없음", _lhas("[LB5]", _LNEG), False)
_BM_TT = _lbm(completion={"mode": "terminal_topic"})
check("REQ-244b: terminal_topic + awaitProcessed 만 → LB5", _lhas("[LB5]", _LNEG, _BM_TT), True)
check("REQ-244b: terminal_topic + awaitRecord 종단 관측 → LB5 없음", _lhas("[LB5]", _LNEG.replace("            assertEquals(0,", '            dlt.awaitRecord(r -> true, Duration.ofSeconds(30));\n            assertEquals(0,'), _BM_TT), False)
check("REQ-244b: terminal_topic + awaitDb 종단 관측 → LB5 없음", _lhas("[LB5]", _LNEG.replace("            assertEquals(0,", '            app.awaitDb(ListenerEnv.sharedDb(), "SELECT 1", 1, Duration.ofSeconds(30));\n            assertEquals(0,'), _BM_TT), False)
_BM_PO = _lbm(completion={"mode": "poll_only"})
check("REQ-244c: poll_only 부정 단언 → LB5", _lhas("[LB5]", _LNEG, _BM_PO), True)
check("REQ-244c: poll_only 긍정 단언은 LB5 없음", _lhas("[LB5]", _LOK, _BM_PO), False)
check("REQ-244: assertFalse/isEmpty 도 부정 단언", _lhas("[LB5]", _LOK.replace("assertEquals(1, ListenerEnv.sharedDb().count(", "assertFalse(ListenerEnv.sharedDb().list(").replace('"-1"));', '"-1").isEmpty());'), _BM_PO), True)
check("REQ-245a: KafkaProbe 를 try 밖에서 open → LB6", _lhas("[LB6]", _LOK.replace("try (KafkaProbe kafka = KafkaProbe.open(tid)) {", "KafkaProbe kafka = KafkaProbe.open(tid);\n        {")), True)
check("REQ-245a: finally close() 인정", _lhas("[LB6]", _LOK.replace("try (KafkaProbe kafka = KafkaProbe.open(tid)) {", "KafkaProbe kafka = KafkaProbe.open(tid);\n        try {").replace("        }\n    }\n}", "        } finally { kafka.close(); }\n    }\n}")), False)
check("REQ-245a: TestSchema.create try 밖 → LB6", _lhas("[LB6]", _LOK.replace("String tid =", "TestSchema s = TestSchema.create(tid); String tid =")), True)
check("REQ-246a: batch:global 락 없음 → LB7", _lhas("[LB7]", _LOK.replace('@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)\n', "")), True)
check("REQ-246a: shared_correlated 에 listener:<dest> READ 없음 → LB7", _lhas("[LB7]", _LOK.replace('@ResourceLock(value = "listener:orders", mode = ResourceAccessMode.READ)\n', "")), True)
check("REQ-246a: shared_correlated 에 READ_WRITE → LB7", _lhas("[LB7]", _LSER_BAD), True)
check("REQ-246a: serialized 에 READ 만 → LB7", _lhas("[LB7]", _LOK, _BM_SER), True)
check("REQ-246a: serialized + READ_WRITE → LB7 없음", _lhas("[LB7]", _LSER_BAD, _BM_SER), False)
_BM_ISO = _lbm(isolation={"mode": "isolated_instance"})
check("REQ-246a: isolated_instance 는 listener 락 불필요", _lhas("[LB7]", _LOK.replace('@ResourceLock(value = "listener:orders", mode = ResourceAccessMode.READ)\n', ""), _BM_ISO), False)
check("REQ-247a: stdout() assert 인자 → LB8", _lhas("[LB8]", _LOK.replace("assertEquals(1, ListenerEnv", "assertTrue(app.stdout().contains(\"ok\"));\n            assertEquals(1, ListenerEnv")), True)
check("REQ-247a: 메시지 인자 stderr() 는 허용", _lhas("[LB8]", _LOK.replace("assertEquals(1, ListenerEnv", "assertTrue(true, app.stderr());\n            assertEquals(1, ListenerEnv")), False)

# 최종 리뷰 I1(b): 공유 모드(shared_correlated/serialized)에서 1차 정적 Db 는 base 스키마를 볼 수 있다 → ListenerEnv.sharedDb() 강제
_LDB_SETUP = _LOK.replace("            String body", '            Db.execute(Db.resource("sql/order-setup.sql"), Map.of("TID", tid));\n            String body')
check("I1b: shared_correlated + Db.execute(setup) → LB4 (sharedDb 안내)",
      [v for v in _lb(_LDB_SETUP) if v.startswith("[LB4]") and "ListenerEnv.sharedDb()" in v and "Db.execute(" in v] != [], True)
_LDB_COUNT = _LOK.replace("assertEquals(1, ListenerEnv.sharedDb().count(", "assertEquals(1, Db.count(")
check("I1b: shared_correlated + Db.count 단언 → LB4", any(v.startswith("[LB4]") and "Db.count(" in v for v in _lb(_LDB_COUNT)), True)
check("I1b: serialized + Db.update → LB4", any(v.startswith("[LB4]") and "Db.update(" in v for v in _lb(_LSER_OK.replace("            String body", '            Db.update("DELETE FROM ORDER_LEDGER WHERE order_id = ?", tid);\n            String body'), _BM_SER)), True)
check("I1b: isolated_instance 는 Db.* 규칙 대상 아님 (TestSchema.db() 안내만 해당)", any("Db.execute(" in v for v in _lb(_LDB_SETUP, _BM_ISO)), False)
check("I1b: Db.resource(...) 는 리소스 읽기 — 위반 아님", any("Db.resource" in v for v in _lb(_LDB_SETUP.replace('Db.execute(Db.resource("sql/order-setup.sql"), Map.of("TID", tid));', 'String sql = Db.resource("sql/order-setup.sql");'))), False)
check("I1b: 주석·문자열 속 Db.count 는 무시", _lb(_LOK.replace("            String body", '            // Db.count("x") 대신 sharedDb()\n            String body')), [])

# D84: LB5 부정 단언 형태 확장 (poll_only 면 어떤 부정 단언이든 LB5)
_LCNT = 'ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1")'
_LPOS = 'assertEquals(1, ListenerEnv.sharedDb().count(\n                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));'
_neg = lambda stmt: _lhas("[LB5]", _LOK.replace(_LPOS, stmt), _BM_PO)
check("D84: assertThat(..).isZero() / isEqualTo(0) / isEqualTo(0L) / isEmpty() / hasSize(0) → 부정 단언",
      [_neg("assertThat(%s).isZero();" % _LCNT), _neg("assertThat(%s).isEqualTo(0);" % _LCNT), _neg("assertThat(%s).isEqualTo(0L);" % _LCNT),
       _neg('assertThat(ListenerEnv.sharedDb().list("SELECT order_id FROM ORDER_LEDGER WHERE order_id = ?", tid)).isEmpty();'),
       _neg('assertThat(ListenerEnv.sharedDb().list("SELECT order_id FROM ORDER_LEDGER WHERE order_id = ?", tid)).hasSize(0);')],
      [True, True, True, True, True])
check("D84: 역순 assertEquals(<expr>, 0) / assertTrue(<expr> == 0) / assertNull(..) → 부정 단언",
      [_neg("assertEquals(%s, 0);" % _LCNT), _neg("assertEquals(%s, 0L);" % _LCNT), _neg("assertTrue(%s == 0);" % _LCNT), _neg("assertTrue(0 == %s);" % _LCNT),
       _neg('assertNull(ListenerEnv.sharedDb().string("SELECT order_id FROM ORDER_LEDGER WHERE order_id = ?", tid));')],
      [True, True, True, True, True])
check("D84: 긍정 대조 — isEqualTo(1)·isEqualTo(10)·assertEquals(<expr>, 10)·assertTrue(<expr> == 1)·assertEquals(1, <expr>, \"0\") 는 부정 아님",
      [_neg("assertThat(%s).isEqualTo(1);" % _LCNT), _neg("assertThat(%s).isEqualTo(10);" % _LCNT), _neg("assertEquals(%s, 10);" % _LCNT),
       _neg("assertTrue(%s == 1);" % _LCNT), _neg('assertEquals(1, %s, "0");' % _LCNT), _neg("assertTrue(%s == 0.5);" % _LCNT)],
      [False, False, False, False, False, False])
check("D84: offset_commit 에서 assertThat(..).isZero() 앞 장벽 없으면 LB5, 있으면 없음",
      (_lhas("[LB5]", _LOK.replace(_LPOS, "assertThat(%s).isZero();" % _LCNT).replace("            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));\n", "")),
       _lhas("[LB5]", _LOK.replace(_LPOS, "assertThat(%s).isZero();" % _LCNT))), (True, False))

# D84: LB4(b) 별칭 DB 수신자 (sharedDb()/db()/TestSchema.db() 를 담은 변수)
_LALIAS = _LOK.replace(_LPOS, 'SchemaDb sdb = ListenerEnv.sharedDb();\n            assertEquals(1, sdb.count("SELECT COUNT(*) FROM ORDER_LEDGER"));')
check("D84: 별칭 sdb = sharedDb() 의 count SQL 에 tid 없음 → LB4", _lhas("[LB4]", _LALIAS), True)
check("D84: 별칭 수신자 + tid 바인딩 → LB4 없음", _lhas("[LB4]", _LALIAS.replace('FROM ORDER_LEDGER"));', 'FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));')), False)
check("D84: 별칭 d = s.db() (TestSchema) 의 string SQL 에 tid 없음 → LB4",
      _lhas("[LB4]", _LOK.replace(_LPOS, 'SchemaDb d = s.db();\n            assertEquals("1", d.string("SELECT order_id FROM ORDER_LEDGER"));')), True)

# REQ-252b/c: scheduled SB2/SB5 프로브 확장
_SPUB = _SHEAD + """
    @Test
    void scheduledPublish_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription out = kafka.subscribe("settle.out")) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            try (ScheduledLauncher app = ScheduledLauncher.start(tid, List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(20))) {
                KafkaProbe.Rec rec = out.awaitRecord(r -> true, Duration.ofSeconds(60));
                assertTrue(rec.value().contains("DONE"));
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            }
        }
    }
}
"""
check("REQ-252b: 프로브 수신값 + DB 단언 → SB2 없음", _has("[SB2]", _SPUB), False)
_SPUB_PROBE_ONLY = _SPUB.replace("                assertEquals(3, s.db().count(\"SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'\"));\n", "")
check("REQ-252b: 프로브 수신값만(DB 단언 0) → SB2 유지", _has("[SB2]", _SPUB_PROBE_ONLY), True)
check("REQ-252c: subscribe 가 런처 start 앞 → SB5 없음", _has("[SB5]", _SPUB), False)
_SPUB_LATE = _SPUB.replace('             KafkaProbe.Subscription out = kafka.subscribe("settle.out")) {', '             KafkaProbe.Subscription unused = null) {').replace(
    "                KafkaProbe.Rec rec", '                KafkaProbe.Subscription out = kafka.subscribe("settle.out");\n                KafkaProbe.Rec rec')
check("REQ-252c: subscribe 가 런처 start 뒤 → SB5", _has("[SB5]", _SPUB_LATE), True)


# ---------------------------------------------------------------------------
# REQ-403c: 기존 프로필(http·batch·scheduled·listener) 출력 골든 — dbjob 추가가 기존 출력을 바꾸지 않는다.
# 입력은 커밋된 파일만 쓴다(tests/validate-fixtures + selftest_support/golden_batch_maps 사본).
# 골든 재생성: python3 skills/check-test-code/selftest.py --write-golden (기존 프로필 동작을 일부러 바꿀 때만)
# ---------------------------------------------------------------------------
import json
import subprocess

_SUP = _SKILL_DIR / "selftest_support"
_ROOT = _SKILL_DIR.parent.parent
_VF = _ROOT / "tests" / "validate-fixtures"
_GBM = _SUP / "golden_batch_maps"


def _golden_cases() -> dict:
    return {
        "http-valid": ["--java-file", str(_VF / "valid-test/OrderBlackBoxTest.java"), "--sql-dir", str(_VF / "valid-test/sql"),
                       "--internal-package", "com.example.order"],
        "http-invalid": ["--java-file", str(_VF / "invalid-test/BadBlackBoxTest.java"), "--internal-package", "com.example.order"],
        "batch-valid": ["--profile", "batch", "--batch-map", str(_VF / "batch-valid/batch-map.json"),
                        "--java-file", str(_VF / "batch-valid/SettlementJobBatchBlackBoxTest.java"),
                        "--wiremock-dir", str(_VF / "batch-valid/wiremock"), "--sql-dir", str(_VF / "batch-valid/sql"),
                        "--internal-package", "com.example.settle"],
        "batch-invalid": ["--profile", "batch", "--batch-map", str(_VF / "batch-invalid/batch-map.json"),
                          "--java-file", str(_VF / "batch-invalid/BadBatchBlackBoxTest.java"),
                          "--wiremock-dir", str(_VF / "batch-invalid/wiremock"), "--internal-package", "com.example.settle"],
        "scheduled-valid": ["--profile", "scheduled", "--batch-map", str(_GBM / "settle-scheduler-settle-daily.json"),
                            "--java-file", str(_VF / "scheduled-valid/SettleSchedulerSettleDailyScheduledBlackBoxTest.java"),
                            "--internal-package", "com.example.settle"],
        "scheduled-invalid": ["--profile", "scheduled", "--batch-map", str(_GBM / "settle-scheduler-settle-daily.json"),
                              "--java-file", str(_VF / "scheduled-invalid/BadScheduledBlackBoxTest.java"),
                              "--internal-package", "com.example.settle"],
        "listener-valid": ["--profile", "listener", "--batch-map", str(_GBM / "order-event-listener-on-order-created.json"),
                           "--java-file", str(_VF / "listener-valid/OrderEventListenerOnOrderCreatedListenerBlackBoxTest.java"),
                           "--internal-package", "com.example.order"],
        "listener-invalid": ["--profile", "listener", "--batch-map", str(_GBM / "order-event-listener-on-order-created.json"),
                             "--java-file", str(_VF / "listener-invalid/BadListenerBlackBoxTest.java"),
                             "--internal-package", "com.example.order"],
    }


def _ctc_run(argv: list):
    r = subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py")] + argv, capture_output=True, text=True, timeout=60)
    return r


def _all_profiles_now() -> dict:
    """기존 프로필 케이스의 (위반 정렬, 경고 정렬, exit code). java 경로는 저장소 상대 경로가 아니라 케이스 이름으로 키잉한다."""
    out = {}
    for name, argv in _golden_cases().items():
        r = _ctc_run(argv)
        data = json.loads(r.stdout[:r.stdout.rindex("}") + 1])
        out[name] = {"exit": r.returncode, "violations": sorted(data["violations"]), "warnings": sorted(data["warnings"])}
    return out


def _strip_paths(obj):
    """위반 메시지에 절대 경로가 섞이면 저장소 루트를 떼어 환경 무관하게 만든다."""
    return json.loads(json.dumps(obj, ensure_ascii=False).replace(str(_ROOT) + os.sep, ""))


if "--write-golden" in sys.argv:
    (_SUP / "golden_profiles.json").write_text(json.dumps(_strip_paths(_all_profiles_now()), ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print("golden_profiles.json 갱신")
check("REQ-403c: 기존 프로필(http·batch·scheduled·listener) 출력 골든 동일",
      _strip_paths(_all_profiles_now()), json.loads((_SUP / "golden_profiles.json").read_text(encoding="utf-8")))


# ---------------------------------------------------------------------------
# REQ-357~363: dbjob 프로필 규칙 DB1~DB7 (3b차, 정본: 설계 spec §6.6)
# ---------------------------------------------------------------------------
def _gbm(stem):
    return json.loads((_GBM / (stem + ".json")).read_text(encoding="utf-8"))


_BM_NOTIFY, _BM_SETTLE, _BM_MAIL = _gbm("dbscheduler-notify-user"), _gbm("jobrunr-settle-daily"), _gbm("dbscheduler-send-mail")
_DV = _VF / "dbjob-valid"
_DOK = (_DV / "DbschedulerNotifyUserDbJobBlackBoxTest.java").read_text(encoding="utf-8")
_DSET = (_DV / "JobrunrSettleDailyDbJobBlackBoxTest.java").read_text(encoding="utf-8")
_DMAIL = (_DV / "DbschedulerSendMailDbJobBlackBoxTest.java").read_text(encoding="utf-8")


def _db(code, bm=None, base="com.example.dbjob", sql_dir=None):
    return ctc.analyze_dbjob_rules(code, ctc._mask_java(code), ctc._parse_methods(code), bm, base, sql_dir)[0]


def _dhas(rule, code, bm=_BM_NOTIFY, **kw):
    return any(x.startswith(rule) for x in _db(ctc.strip_java_comments(code), bm, **kw))


def _bm_with_tasks(name):
    bm = json.loads(json.dumps(_BM_NOTIFY))
    bm["meta"]["tables"]["tasks"] = name
    return bm


def _ctc_parse(r):
    return json.loads(r.stdout[:r.stdout.rindex("}") + 1])


def _ctc_src(src, bm, name="XDbJobBlackBoxTest.java"):
    """소스를 임시 파일로 쓰고 CLI(--profile dbjob)를 돌려 JSON 결과를 돌려준다."""
    with tempfile.TemporaryDirectory() as d:
        jf, bf = Path(d) / name, Path(d) / "bm.json"
        jf.write_text(src, encoding="utf-8")
        bf.write_text(json.dumps(bm), encoding="utf-8")
        return _ctc_parse(_ctc_run(["--profile", "dbjob", "--batch-map", str(bf), "--java-file", str(jf), "--internal-package", "com.example.dbjob"]))


def _ctc_dbjob(rel, bm):
    with tempfile.TemporaryDirectory() as d:
        bf = Path(d) / "bm.json"
        bf.write_text(json.dumps(bm), encoding="utf-8")
        return _ctc_parse(_ctc_run(["--profile", "dbjob", "--batch-map", str(bf), "--java-file", str(_VF / rel), "--internal-package", "com.example.dbjob"]))


def _ctc_rc(argv):
    return _ctc_run(argv).returncode


_AW = "DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));"
_AS_C = "assertTrue(c.succeeded(), c.toString());"
_AS_DB = 'assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1"));'
_INS = 'DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", JavaSerial.of(tid + "-u1"));'

for _frag in (_AW, _AS_C, _AS_DB, _INS):
    assert _frag in _DOK, _frag

# 전체 fixture: 3개 valid 통과, invalid 는 7규칙 모두 (하네스 #9·#10)
for _name, _bm, _src in (("notify", _BM_NOTIFY, _DOK), ("settle", _BM_SETTLE, _DSET), ("mail", _BM_MAIL, _DMAIL)):
    check("dbjob-valid(%s): 위반 0" % _name, _db(ctc.strip_java_comments(_src), _bm), [])
_v = _ctc_dbjob("dbjob-invalid/BadDbJobBlackBoxTest.java", _BM_NOTIFY)
for _rule in ("DB1", "DB2", "DB3", "DB4", "DB5", "DB6", "DB7"):
    check("REQ-3%02d: [%s] 위반 검출 (dbjob-invalid)" % (56 + int(_rule[2]), _rule), any(x.startswith("[%s]" % _rule) for x in _v["violations"]), True)

# DB1 — 인프로세스·SUT 결합 금지 (REQ-357)
check("REQ-357: @SpringBootTest → DB1", _dhas("[DB1]", _DOK.replace("class Dbscheduler", "@SpringBootTest\nclass Dbscheduler")), True)
check("REQ-357: SpringApplication.run → DB1", _dhas("[DB1]", _DOK.replace(_INS, "SpringApplication.run(Object.class);\n        " + _INS)), True)
check("REQ-357: @EnableScheduling → DB1", _dhas("[DB1]", _DOK.replace("class Dbscheduler", "@EnableScheduling\nclass Dbscheduler")), True)
check("REQ-357: SUT 패키지 import → DB1", _dhas("[DB1]", _DOK.replace("import java.time.Duration;", "import com.example.dbjob.mail.MailRequest;\nimport java.time.Duration;")), True)
check("REQ-357: org.jobrunr. import → DB1", _dhas("[DB1]", _DOK.replace("import java.time.Duration;", "import org.jobrunr.jobs.Job;\nimport java.time.Duration;")), True)
check("REQ-357: com.github.kagkarlsson. import → DB1", _dhas("[DB1]", _DOK.replace("import java.time.Duration;", "import com.github.kagkarlsson.scheduler.Scheduler;\nimport java.time.Duration;")), True)
check("REQ-357: JavaSerial.of(new SUT타입) → DB1", _dhas("[DB1]", _DOK.replace('JavaSerial.of(tid + "-u1")', 'JavaSerial.of(new MailRequest(tid))')), True)
check("REQ-357: JavaSerial.of(new java.util.ArrayList) → 통과", _dhas("[DB1]", _DOK.replace('JavaSerial.of(tid + "-u1")', 'JavaSerial.of(new java.util.ArrayList<String>())')), False)
check("REQ-357: JavaSerial.of(new ArrayList) + java.util import → 통과",
      _dhas("[DB1]", _DOK.replace("import java.time.Duration;", "import java.time.Duration;\nimport java.util.ArrayList;").replace('JavaSerial.of(tid + "-u1")', 'JavaSerial.of(new ArrayList<String>())')), False)
check("REQ-357: 같은 패키지(지원 클래스)·리터럴 데이터 → DB1 없음", _dhas("[DB1]", _DOK), False)
check("REQ-357: 테스트 패키지 하위 import 는 SUT 가 아님", _dhas("[DB1]", _DOK.replace("import java.time.Duration;", "import com.example.dbjob.blackbox.Support;\nimport java.time.Duration;")), False)

# DB2 — 관측 단언 (REQ-358)
check("REQ-358: 완료 결과 단언 없음 → DB2", _dhas("[DB2]", _DOK.replace(_AS_C, "")), True)
check("REQ-358: 업무 DB 단언 없음 → DB2", _dhas("[DB2]", _DOK.replace(_AS_DB, "")), True)
check("REQ-358: 둘 다 있음 → DB2 없음", _dhas("[DB2]", _DOK), False)
check("REQ-358: 로그 단언(stdout) → DB2", _dhas("[DB2]", _DOK.replace(_AS_C, _AS_C + '\n            assertTrue(app.stdout().contains("done"));')), True)
check("REQ-358: docker logs 문자열 단언 → DB2", _dhas("[DB2]", _DOK.replace(_AS_C, _AS_C + '\n            assertTrue(sh("docker logs x").contains("ok"));')), True)
check("REQ-358: 주입 invoke().ok() + DB 단언 → DB2 없음", _dhas("[DB2]", _DMAIL, _BM_MAIL), False)
check("REQ-358: 주입 invoke().ok() 없음 → DB2", _dhas("[DB2]", _DMAIL.replace("assertTrue(r.invoke().ok(), r.invoke().toString());", ""), _BM_MAIL), True)
check("REQ-358: 변수 경유 DB 값 단언 → DB2 없음", _dhas("[DB2]", _DOK.replace(_AS_DB, 'int n = db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1");\n            assertEquals(1, n);')), False)
check("REQ-358: 인라인 awaitCompletion(...).succeeded() 단언 → DB2 없음",
      _dhas("[DB2]", _DOK.replace(_AW, "").replace(_AS_C, "assertTrue(DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30)).succeeded());")), False)

# DB3 — 완료 장벽 선행 (REQ-359)
_NEG = 'assertEquals(0, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-x"));'
_D3_BAD = _DOK.replace("        try {\n            " + _AW, "        " + _NEG + "\n        try {\n            " + _AW)
check("REQ-359: 장벽 없는 부정 단언 → DB3", _dhas("[DB3]", _D3_BAD), True)
check("REQ-359: awaitCompletion 뒤 부정 단언 → DB3 없음", _dhas("[DB3]", _DOK.replace(_AS_DB, _NEG + "\n            " + _AS_DB)), False)
check("REQ-359: AssertJ isZero() 체인도 부정 → DB3", _dhas("[DB3]", _D3_BAD.replace(_NEG, 'assertThat(db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-x")).isZero();')), True)
check("REQ-359: assertFalse 도 부정 → DB3", _dhas("[DB3]", _D3_BAD.replace(_NEG, "assertFalse(db.count(\"SELECT COUNT(*) FROM NOTIFICATION\") > 0);")), True)
check("REQ-359: invoke 뒤 부정 단언 → DB3 없음",
      _dhas("[DB3]", _DMAIL.replace("assertTrue(r.invoke().ok()", 'assertEquals(0, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE status = \'FAILED\'"));\n            assertTrue(r.invoke().ok()'), _BM_MAIL), False)
check("REQ-359: invoke 앞 부정 단언 → DB3",
      _dhas("[DB3]", _DMAIL.replace("InvokeLauncher.Result r", 'assertEquals(0, s.db().count("SELECT COUNT(*) FROM MAIL_LOG"));\n            InvokeLauncher.Result r'), _BM_MAIL), True)

# DB4 — setup 선행·수명 (REQ-360)
_SETUP = 's.db().executeFile("sql/dbscheduler-send-mail-setup.sql", Map.of("TID", tid));'
check("REQ-360: 트리거 뒤 setup(sharedDb update) → DB4", _dhas("[DB4]", _DOK.replace("        try {\n            " + _AW, "        try {\n            " + _AW + '\n            db.update("INSERT INTO NOTIFICATION_SEED VALUES (1)");')), True)
check("REQ-360: finally 안 teardown update → DB4 없음", _dhas("[DB4]", _DOK), False)
check("REQ-360: invoke 뒤 executeFile → DB4",
      _dhas("[DB4]", _DMAIL.replace("assertTrue(r.invoke().ok()", _SETUP + "\n            assertTrue(r.invoke().ok()"), _BM_MAIL), True)
check("REQ-360: WireMockStubs.register 가 invoke 앞 → DB4 없음", _dhas("[DB4]", _DMAIL, _BM_MAIL), False)
check("REQ-360: startInstance 뒤 execute → DB4", _dhas("[DB4]", _DSET.replace("DbJobEnv.Handle h = app.trigger();", 'DbJobEnv.Handle h = app.trigger();\n                s.db().execute("DELETE FROM X");'), _BM_SETTLE), True)
check("REQ-360: startInstance 앞 executeFile → DB4 없음", _dhas("[DB4]", _DSET, _BM_SETTLE), False)
check("REQ-360: TestSchema 를 try 밖에서 생성·close 없음 → DB4",
      _dhas("[DB4]", _DSET.replace("try (TestSchema s = TestSchema.create(tid)) {", "TestSchema s = TestSchema.create(tid);\n        {"), _BM_SETTLE), True)
_FIN = _DSET.replace("try (TestSchema s = TestSchema.create(tid)) {", "TestSchema s = TestSchema.create(tid);\n        try {").replace(
    "                assertEquals(3, s.db().count(\"SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'\"));\n            }\n        }",
    "                assertEquals(3, s.db().count(\"SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'\"));\n            }\n        } finally { s.close(); }")
check("REQ-360: TestSchema finally close → DB4 없음", _dhas("[DB4]", _FIN, _BM_SETTLE), False)
check("REQ-360: Instance 를 try 밖 startInstance·close 없음 → DB4",
      _dhas("[DB4]", _DSET.replace("try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(40))) {",
                                   "DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), Duration.ofSeconds(40));\n            {"), _BM_SETTLE), True)
check("REQ-360: insertOneTime 핸들 cleanup 없음 → DB4", _dhas("[DB4]", _DOK.replace("DbJobEnv.cleanup(db, h);", "")), True)
check("REQ-360: insertOneTime 핸들 finally cleanup → DB4 없음", _dhas("[DB4]", _DOK), False)

# DB5 — 모드별 락·스코프 (REQ-361)
_L_GLOBAL = '@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)\n'
_L_JOB = '@ResourceLock(value = "dbjob:dbscheduler:notify-user", mode = ResourceAccessMode.READ)\n'
_L_TBL = '@ResourceLock(value = "table:NOTIFICATION", mode = ResourceAccessMode.READ)\n'
_RW = lambda x: x.replace("READ)", "READ_WRITE)")
check("REQ-361: batch:global 없음 → DB5", _dhas("[DB5]", _DOK.replace(_L_GLOBAL, "")), True)
check("REQ-361: dbjob 락 없음(shared) → DB5", _dhas("[DB5]", _DOK.replace(_L_JOB, "")), True)
check("REQ-361: table 락 없음(shared) → DB5", _dhas("[DB5]", _DOK.replace(_L_TBL, "")), True)
check("REQ-361: dbjob 락이 READ_WRITE(shared 는 READ) → DB5", _dhas("[DB5]", _DOK.replace(_L_JOB, _RW(_L_JOB))), True)
check("REQ-361: shared 정상 락 → DB5 없음", _dhas("[DB5]", _DOK), False)
check("REQ-361: insertOneTime 인스턴스 인자에 tid 없음 → DB5", _dhas("[DB5]", _DOK.replace('tid + "-1"', '"fixed-1"')), True)
check("REQ-361: DB 단언 SQL·바인딩에 tid 없음 → DB5", _dhas("[DB5]", _DOK.replace(_AS_DB, 'assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION"));')), True)
check("REQ-361: 공유 모드 정적 Db. 사용 → DB5", _dhas("[DB5]", _DOK.replace(_AS_DB, 'assertEquals(1, Db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid));')), True)
_BM_SER = json.loads(json.dumps(_BM_NOTIFY))
_BM_SER["isolation"]["mode"] = "serialized"
_SER = _DOK.replace(_L_JOB, _RW(_L_JOB)).replace(_L_TBL, _RW(_L_TBL)).replace(
    "        SchemaDb db = DbJobEnv.sharedDb();\n", "        SchemaDb db = DbJobEnv.sharedDb();\n        int before = db.count(\"SELECT COUNT(*) FROM NOTIFICATION\");\n").replace(
    _AS_DB, 'assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION") - before);')
check("REQ-361: serialized 정상(READ_WRITE 락 + 기준선) → DB5 없음", _dhas("[DB5]", _SER, _BM_SER), False)
check("REQ-361: serialized 인데 dbjob 락 READ → DB5", _dhas("[DB5]", _SER.replace(_RW(_L_JOB), _L_JOB), _BM_SER), True)
check("REQ-361: serialized 인데 table 락 READ → DB5", _dhas("[DB5]", _SER.replace(_RW(_L_TBL), _L_TBL), _BM_SER), True)
check("REQ-361: serialized 기준선 변수 없음 → DB5", _dhas("[DB5]", _SER.replace(" - before", ""), _BM_SER), True)
check("REQ-361: isolated_instance TestSchema.create 없음 → DB5", _dhas("[DB5]", _DSET.replace("TestSchema.create(tid)", "TestSchema.open(tid)"), _BM_SETTLE), True)
check("REQ-361: isolated_instance 정상(batch:global + TestSchema.create) → DB5 없음", _dhas("[DB5]", _DSET, _BM_SETTLE), False)

# DB6 — 메타 SQL 은 어댑터 경유만 (REQ-362)
_Q = 'String q = "SELECT * FROM scheduled_tasks";'
check("REQ-362: 메타 테이블 리터럴 → DB6", _dhas("[DB6]", _DOK.replace(_INS, _Q + "\n        " + _INS)), True)
check("REQ-362: 대소문자 무시", _dhas("[DB6]", _DOK.replace(_INS, 'String q = "select * from SCHEDULED_TASKS";\n        ' + _INS)), True)
check("REQ-362: 텍스트 블록 안 리터럴 → DB6", _dhas("[DB6]", _DOK.replace(_INS, 'String q = """\n            SELECT * FROM scheduled_tasks\n            """;\n        ' + _INS)), True)
check("REQ-362: 단어 경계 — scheduled_tasks_archive 는 다른 이름 → 통과", _dhas("[DB6]", _DOK.replace(_INS, 'String q = "SELECT * FROM scheduled_tasks_archive";\n        ' + _INS)), False)
check("REQ-362: 식별자(문자열 아님)에 이름 → 통과", _dhas("[DB6]", _DOK.replace(_INS, "int scheduled_tasks = 0;\n        " + _INS)), False)
check("REQ-362c: my_tasks 위반", any("[DB6]" in x for x in _ctc_src(_DOK.replace(_INS, 'String q = "SELECT * FROM my_tasks";\n        ' + _INS), _bm_with_tasks("my_tasks"))["violations"]), True)
check("REQ-362c: scheduled_tasks 는 이 batch-map 에선 통과", any("[DB6]" in x for x in _ctc_src(_DOK.replace(_INS, _Q + "\n        " + _INS), _bm_with_tasks("my_tasks"))["violations"]), False)
check("REQ-362: JobRunr 계열 테이블도 batch-map 에서 읽는다", _dhas("[DB6]", _DSET.replace("String tid", 'String q = "SELECT * FROM jobrunr_jobs";\n        String tid', 1), _BM_SETTLE), True)
with tempfile.TemporaryDirectory() as _sd:
    Path(_sd, "dbscheduler-notify-user-setup.sql").write_text("-- seed\nINSERT INTO scheduled_tasks VALUES (1);\n", encoding="utf-8")
    Path(_sd, "other-setup.sql").write_text("INSERT INTO scheduled_tasks VALUES (1);\n", encoding="utf-8")
    check("REQ-362: 같은 진입점 sql/{file_stem}-*.sql 의 메타 테이블 → DB6", _dhas("[DB6]", _DOK, sql_dir=_sd), True)
with tempfile.TemporaryDirectory() as _sd:
    Path(_sd, "other-setup.sql").write_text("INSERT INTO scheduled_tasks VALUES (1);\n", encoding="utf-8")
    Path(_sd, "dbscheduler-notify-user-setup.sql").write_text("INSERT INTO NOTIFICATION VALUES (1);\n", encoding="utf-8")
    check("REQ-362: 다른 진입점 SQL 이나 업무 테이블만 → DB6 없음", _dhas("[DB6]", _DOK, sql_dir=_sd), False)
check("REQ-362d: batch-map 없음 exit 2", _ctc_rc(["--profile", "dbjob", "--java-file", str(_DV / "DbschedulerNotifyUserDbJobBlackBoxTest.java")]), 2)
check("REQ-362d: batch-map 읽기 실패 exit 2", _ctc_rc(["--profile", "dbjob", "--batch-map", "/nonexistent/bm.json", "--java-file", str(_DV / "DbschedulerNotifyUserDbJobBlackBoxTest.java")]), 2)

# DB7 — 대기 시한 리터럴·상한 (REQ-363)
check("REQ-363: 상수 Duration → DB7", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "Duration.ofSeconds(TIMEOUT)")), True)
check("REQ-363: 계산식 → DB7", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "Duration.ofSeconds(10 * 6)")), True)
check("REQ-363: 변수 Duration → DB7", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "limit")), True)
check("REQ-363: 11분 → DB7", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "Duration.ofMinutes(11)")), True)
check("REQ-363: 601초 → DB7", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "Duration.ofSeconds(601)")), True)
check("REQ-363: 10분 정확히 → 통과", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "Duration.ofMinutes(10)")), False)
check("REQ-363: Millis 리터럴 → 통과", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "Duration.ofMillis(5000)")), False)
check("REQ-363: ofHours → DB7", _dhas("[DB7]", _DOK.replace("Duration.ofSeconds(30)", "Duration.ofHours(1)")), True)
check("REQ-363: 리터럴 → DB7 없음", _dhas("[DB7]", _DOK), False)
_BAD_D = "Duration.ofSeconds(TIMEOUT)"
_GOOD_D = "Duration.ofSeconds(20)"
_D7 = {
    "startInstance": "DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, List.of(), %s);",
    "trigger": "app.trigger(null, %s);",
    "awaitCompletion(static)": "DbJobEnv.awaitCompletion(db, h, %s);",
    "awaitCompletion(instance)": "app.awaitCompletion(h, %s);",
    "insertOneTime": 'DbJobEnv.insertOneTime(db, STEM, tid + "-9", JavaSerial.of(tid), %s);',
    "nudge": "DbJobEnv.nudge(db, STEM, %s);",
    "invoke": 'DbJobEnv.invoke(tid, "x", s, "{}", %s);',
    "awaitJobsDone": 'DbJobEnv.awaitJobsDone(db, STEM, "sig", %s);',
}
for _m, _tpl in _D7.items():
    _wrap = lambda d, t=_tpl: ("package p;\nclass T {\n @Test void t() throws Exception {\n String tid = BatchLauncher.nextTid();\n  %s\n }\n}\n" % (t % d))
    check("REQ-363c: %s 상수 Duration → DB7" % _m, any(x.startswith("[DB7]") for x in _db(_wrap(_BAD_D), _BM_NOTIFY)), True)
    check("REQ-363c: %s 리터럴 Duration → DB7 없음" % _m, any(x.startswith("[DB7]") for x in _db(_wrap(_GOOD_D), _BM_NOTIFY)), False)
check("REQ-363c: r.invoke().ok() 접근자는 대상 호출이 아니다", any(x.startswith("[DB7]") for x in _db(_DMAIL, _BM_MAIL)), False)

# SQL 디렉터리: isolated_instance 는 스키마째 버려지므로 teardown 면제, 공유 모드는 요구
def _dsql_teardown_required(java_name, stem, bm):
    with tempfile.TemporaryDirectory() as d:
        Path(d, stem + "-setup.sql").write_text("INSERT INTO T_X VALUES (1);\n", encoding="utf-8")
        bf = Path(d, "bm.json")
        bf.write_text(json.dumps(bm), encoding="utf-8")
        r = _ctc_run(["--profile", "dbjob", "--batch-map", str(bf), "--java-file", str(_DV / java_name), "--sql-dir", d, "--internal-package", "com.example.dbjob"])
        return "teardown SQL 파일이 없습니다" in _ctc_parse(r)["violations"]
check("REQ-362: SQL 디렉터리 — isolated_instance 는 teardown 면제, shared 는 요구",
      (_dsql_teardown_required("JobrunrSettleDailyDbJobBlackBoxTest.java", "jobrunr-settle-daily", _BM_SETTLE),
       _dsql_teardown_required("DbschedulerNotifyUserDbJobBlackBoxTest.java", "dbscheduler-notify-user", _BM_NOTIFY)), (False, True))

# 기존 프로필 비교란
check("REQ-403c: dbjob 규칙은 http 프로필에서 실행되지 않는다",
      any(x.startswith("[DB") for x in ctc.validate_java_file(str(_DV / "DbschedulerNotifyUserDbJobBlackBoxTest.java"), profile="http")[1]), False)

# ─── 4a R-F1·R-F2 (REQ-552) ───
import json as _cj  # noqa: E402
_RES_BM = {"kind": "resident_loop", "isolation": {"mode": "db_per_test"}, "parallel_safety": {"tables": []},
           "start_method": {"class": "com.example.resident.loop.HeartbeatRunner", "method": "run"}}
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "resident-valid/HeartbeatRunnerRunScheduledBlackBoxTest.java"), profile="scheduled", batch_map=_RES_BM)
check("REQ-552a: R-F1 양성 — startResident 가 try-with-resources 자원 (SB 위반도 없음)", (_ok, [v for v in _vio if v.startswith(("[R-F1]", "[SB"))]), (True, []))
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "resident-invalid/BadResidentScheduledBlackBoxTest.java"), profile="scheduled", batch_map=_RES_BM)
check("REQ-552a: R-F1 음성 — 지역 변수 + finally 밖 stop() 은 R-F1 만 위반 (S-I13)", (_ok, sorted({v.split("]")[0] + "]" for v in _vio})), (False, ["[R-F1]"]))
_fin = Path(tempfile.mkdtemp()) / "FinallyResidentScheduledBlackBoxTest.java"
_fin.write_text((_VF / "resident-invalid/BadResidentScheduledBlackBoxTest.java").read_text(encoding="utf-8")
                .replace("class BadResidentScheduledBlackBoxTest", "class FinallyResidentScheduledBlackBoxTest")
                .replace("            long seen = sut.awaitEffect", "            try {\n            long seen = sut.awaitEffect")
                .replace("            sut.stop();\n", "            } finally {\n                sut.close();\n            }\n"), encoding="utf-8")
_ok, _vio, _w = ctc.validate_java_file(str(_fin), profile="scheduled", batch_map=_RES_BM)
check("REQ-552a: R-F1 양성 — finally { sut.close(); } 도 인정, SB 위반 없음", (_ok, [v for v in _vio if v.startswith(("[R-F1]", "[SB"))]), (True, []))
_FB_BM = _cj.loads((_VF / "forms-batch-valid/batch-map.json").read_text(encoding="utf-8"))
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "forms-batch-valid/LegacyExportBatchBlackBoxTest.java"), profile="batch", batch_map=_FB_BM)
check("REQ-552b: R-F2 양성 — finally 에서 removeOverlay", (_ok, [v for v in _vio if v.startswith(("[R-F2]", "[BB"))]), (True, []))
_ok, _vio, _w = ctc.validate_java_file(str(_VF / "forms-batch-invalid/BadOverlayBatchBlackBoxTest.java"), profile="batch", batch_map=_FB_BM)
check("REQ-552b: R-F2 음성 — removeOverlay 없음", (_ok, any(v.startswith("[R-F2]") for v in _vio)), (False, True))
_aft = Path(tempfile.mkdtemp()) / "AfterEachOverlayBatchBlackBoxTest.java"
_aft.write_text((_VF / "forms-batch-invalid/BadOverlayBatchBlackBoxTest.java").read_text(encoding="utf-8").replace(
    "class BadOverlayBatchBlackBoxTest {", "class AfterEachOverlayBatchBlackBoxTest {\n    private String tid;\n"
    "    @AfterEach\n    void cleanup() { BatchLauncher.removeOverlay(tid); }\n"), encoding="utf-8")
_ok, _vio, _w = ctc.validate_java_file(str(_aft), profile="batch", batch_map=_FB_BM)
check("REQ-552b: R-F2 — @AfterEach 정리도 인정", any(v.startswith("[R-F2]") for v in _vio), False)

# ─── 4a Fix round 1: R-F1 변수 바인딩, SB5/R-F2 변이 사살 ───
_RES_SRC = (_VF / "resident-valid/HeartbeatRunnerRunScheduledBlackBoxTest.java").read_text(encoding="utf-8")


def _res_variant(name, body):
    """resident-valid 의 테스트 메서드 본문을 body 로 바꾼 임시 파일을 검증해 위반 목록을 돌려준다."""
    head = _RES_SRC[:_RES_SRC.index("    @Test")]
    src = head.replace("HeartbeatRunnerRunScheduledBlackBoxTest", name) + "    @Test\n    void happyPath_run_observed() throws Exception {\n" + body + "    }\n}\n"
    path = Path(tempfile.mkdtemp()) / (name + ".java")
    path.write_text(src, encoding="utf-8")
    return ctc.validate_java_file(str(path), profile="scheduled", batch_map=_RES_BM)[1]


_RES_ASSERT = ('            assertTrue(sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60)) - sut.baseline() >= 1, "증가분");\n'
               '            assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat") >= 1, "행");\n')
_RES_OPEN = ('        String tid = BatchLauncher.nextTid();\n        try (TestSchema schema = TestSchema.create(tid)) {\n'
             '            schema.db().executeFile("sql/a.sql", Map.of("TID", tid));\n')
_two_bare = _res_variant("TwoLauncherBadScheduledBlackBoxTest", _RES_OPEN
    + '            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of())) {\n' + _RES_ASSERT + '            }\n'
    + '            ScheduledLauncher second = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of());\n'
    + '            assertTrue(second.awaitEffect(TARGET, 1, Duration.ofSeconds(60)) >= 1, "두번째");\n        }\n')
check("REQ-552a: R-F1 — 두 번째 launcher 가 정지되지 않는 지역 변수면 위반", any(v.startswith("[R-F1]") for v in _two_bare), True)
_wrong_recv = _res_variant("WrongReceiverScheduledBlackBoxTest", _RES_OPEN
    + '            ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of());\n'
    + '            try {\n' + _RES_ASSERT + '            } finally {\n                schema.close();\n            }\n        }\n')
check("REQ-552a: R-F1 — finally 에서 schema.close() 만 부르면 sut 는 미정지로 위반", any(v.startswith("[R-F1]") for v in _wrong_recv), True)
_both_ok = _res_variant("BothStoppedScheduledBlackBoxTest", _RES_OPEN
    + '            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of())) {\n' + _RES_ASSERT + '            }\n'
    + '            ScheduledLauncher second = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET, List.of());\n'
    + '            try {\n                assertTrue(second.awaitEffect(TARGET, 1, Duration.ofSeconds(60)) >= 1, "두번째");\n'
    + '            } finally {\n                second.stop();\n            }\n        }\n')
check("REQ-552a: R-F1 — 두 launcher 모두 정지되면 R-F1·SB 위반 없음", [v for v in _both_ok if v.startswith(("[R-F1]", "[SB"))], [])
_sb5_after = _res_variant("AfterEffectSetupScheduledBlackBoxTest",
    '        String tid = BatchLauncher.nextTid();\n        try (TestSchema schema = TestSchema.create(tid)) {\n'
    '            ScheduledLauncher sut = helperStart(tid, schema);\n'
    '            assertTrue(sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60)) >= 1, "증가분");\n'
    '            schema.db().executeFile("sql/a.sql", Map.of("TID", tid));\n'
    '            assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat") >= 1, "행");\n        }\n')
check("REQ-552a: SB5 — awaitEffect 는 launch 시작이 아니다 (뒤의 executeFile 은 SB5 아님)", [v for v in _sb5_after if v.startswith("[SB5]")], [])
_od = Path(tempfile.mkdtemp()) / "OverlayDirOnlyBatchBlackBoxTest.java"
_od.write_text((_VF / "forms-batch-invalid/BadOverlayBatchBlackBoxTest.java").read_text(encoding="utf-8")
               .replace("class BadOverlayBatchBlackBoxTest", "class OverlayDirOnlyBatchBlackBoxTest")
               .replace('BatchLauncher.writeOverlay(tid, "legacy-db.properties");', 'System.setProperty("test.batch.overlay-dir", tid);'), encoding="utf-8")
_ok, _vio, _w = ctc.validate_java_file(str(_od), profile="batch", batch_map=_FB_BM)
check("REQ-552b: R-F2 — test.batch.overlay-dir 만 쓰고 removeOverlay 없으면 위반", any(v.startswith("[R-F2]") for v in _vio), True)
_v1 = [v for v in ctc.validate_java_file(str(_VF / "resident-invalid/BadResidentScheduledBlackBoxTest.java"), profile="scheduled", batch_map=_RES_BM)[1] if v.startswith("[R-F1]")]
check("REQ-552a: R-F1 메시지는 호출이 finally 안에 직접 있어야 함을 알린다", ("직접" in _v1[0]) if _v1 else None, True)
_v2 = [v for v in ctc.validate_java_file(str(_VF / "forms-batch-invalid/BadOverlayBatchBlackBoxTest.java"), profile="batch", batch_map=_FB_BM)[1] if v.startswith("[R-F2]")]
check("REQ-552b: R-F2 메시지는 호출이 finally/@AfterEach 안에 직접 있어야 함을 알린다", ("직접" in _v2[0]) if _v2 else None, True)


# ─── SQL1: 바인딩 플레이스홀더를 따옴표로 감싸지 않는다 (batch·scheduled, Task 17 fix round 1) ───
_sq = Path(tempfile.mkdtemp())
(_sq / "settle-setup.sql").write_text("INSERT INTO settle_source (batch_key, amount) VALUES ('${BATCH_KEY}', 1.00);\n", encoding="utf-8")
(_sq / "outbox-setup.sql").write_text("-- 주석의 '${TID}' 는 무시\nINSERT INTO outbox (payload) VALUES ('{\"id\":\"${TID}-1\"}');\n", encoding="utf-8")
(_sq / "ok-setup.sql").write_text("INSERT INTO t (k, p) VALUES (${BATCH_KEY}, CONCAT('{\"id\":\"', ${TID}, '-1\"}'));\n-- '${TID}' 주석\n", encoding="utf-8")
_s1 = ctc.validate_sql_placeholders(str(_sq))
check("REQ-552c: SQL1 음성 — sql/*.sql 의 '${KEY}'·'…${KEY}…' 는 파일마다 위반 (주석 줄 제외)",
      sorted(v.split(":")[0] for v in _s1), ["[SQL1] outbox-setup.sql", "[SQL1] settle-setup.sql"])
check("REQ-552c: SQL1 메시지는 ? 바인딩과 CONCAT 조합을 안내한다", all("CONCAT(" in v and "?" in v for v in _s1), True)
_bad = Path(tempfile.mkdtemp()) / "QuotedSqlBatchBlackBoxTest.java"
_bad.write_text('package x;\nclass QuotedSqlBatchBlackBoxTest {\n  void a() throws Exception {\n'
                '    Db.execute("DELETE FROM t WHERE k = \'${BATCH_KEY}\'", Map.of("BATCH_KEY", "b"));\n  }\n}\n', encoding="utf-8")
for _prof in ("batch", "scheduled"):
    _v = [v for v in ctc.validate_java_file(str(_bad), profile=_prof)[1] if v.startswith("[SQL1]")]
    check("REQ-552c: SQL1 음성 — %s 프로필: 테스트 소스 문자열 리터럴의 '${KEY}' 위반" % _prof, len(_v), 1)
_v = [v for v in ctc.validate_java_file(str(_bad), profile="http")[1] if v.startswith("[SQL1]")]
check("REQ-552c: SQL1 — http 프로필은 대상 아님 (API 파이프라인은 문자열 치환 헬퍼)", _v, [])
_good = Path(tempfile.mkdtemp()) / "BoundSqlBatchBlackBoxTest.java"
_good.write_text('package x;\nclass BoundSqlBatchBlackBoxTest {\n  void a() throws Exception {\n'
                 '    Db.execute("DELETE FROM t WHERE k = ${BATCH_KEY}", Map.of("BATCH_KEY", "b"));\n'
                 '    String s = stub.replace("${TID}", tid); char c = \'$\';\n  }\n}\n', encoding="utf-8")
check("REQ-552c: SQL1 양성 — 따옴표 없는 ${KEY}·replace(\"${TID}\")·char 리터럴은 위반 아님",
      [v for v in ctc.validate_java_file(str(_good), profile="batch")[1] if v.startswith("[SQL1]")], [])
_ex = _ROOT / "examples" / "forms"
check("REQ-552c: SQL1 양성 — 고정 예제 examples/forms/{f2,f6a} sql 위반 0",
      ctc.validate_sql_placeholders(str(_ex / "f2/src/test/resources/sql")) + ctc.validate_sql_placeholders(str(_ex / "f6a/src/test/resources/sql")), [])

# ─── 4b R-F3·R-F4 (REQ-541a·b, 552b) ───
import json as _json4b  # noqa: E402
_VF = _ROOT / "tests" / "validate-fixtures"
_JAVA4B = "PollServiceStartScheduledBlackBoxTest.java"


def _rf(case, mutate_bm=None, mutate_java=None):
    bm = _json4b.loads((_VF / case / "batch-map.json").read_text(encoding="utf-8"))
    if mutate_bm:
        mutate_bm(bm)
    src = (_VF / case / _JAVA4B).read_text(encoding="utf-8")
    if mutate_java:
        src = mutate_java(src)
    d = Path(tempfile.mkdtemp())
    (d / _JAVA4B).write_text(src, encoding="utf-8")
    viol = ctc.validate_java_file(str(d / _JAVA4B), profile="scheduled", batch_map=bm, base_package="com.example.exec")[1]
    return [v for v in viol if v.startswith("[R-F3]") or v.startswith("[R-F4]")]


_v = _rf("rf3-invalid")
check("REQ-541a: R-F3 missing url override → violation (키 이름 나열)", (len(_v), any("partner.base-url" in x for x in _v)), (1, True))
check("REQ-541a: R-F3 present → no violation", _rf("rf3-valid"), [])
check("REQ-541a: R-F3 동거(무력화 불가) url_properties 키도 요구",
      len(_rf("rf3-valid", lambda b: b.update(cohabitants=[{"controllable": False, "effects": {"url_properties": ["other.url"]}}]))), 1)
check("REQ-541a: R-F3 무력화 가능 동거의 키는 요구하지 않음",
      _rf("rf3-valid", lambda b: b.update(cohabitants=[{"controllable": True, "effects": {"url_properties": ["other.url"]}}])), [])
check("REQ-541a: R-F3 tid 없는 접두는 위반",
      len(_rf("rf3-valid", mutate_java=lambda t: t.replace('/t/" + tid', '/t/x"'))), 1)
check("REQ-541a: R-F3 비 Boot 상주형(F6a/F7 아님)은 (a) 대상 아님",
      _rf("rf3-invalid", lambda b: b.update(form="F3", runtime="plain", lifecycle="triggered")), [])


def _lock_bm(b):
    b["external_isolation"] = {"mode": "lock"}
    b["lock_key"] = "bbtg.wiremock.host:partner.example.com:8080"
    b["effects"]["url_properties"] = []


_LOCK_ANN = '@ResourceLock(value = "bbtg.wiremock.host:partner.example.com:8080", mode = ResourceAccessMode.READ_WRITE)\n'
check("REQ-541b: R-F3 lock entry without @ResourceLock key → violation",
      len(_rf("rf3-valid", _lock_bm)), 1)
check("REQ-541b: R-F3 lock 키가 클래스 수준에 있으면 통과",
      _rf("rf3-valid", _lock_bm, lambda t: t.replace("class PollService", _LOCK_ANN + "class PollService", 1)), [])
check("REQ-541b: R-F3 lock 키가 READ 모드면 위반",
      len(_rf("rf3-valid", _lock_bm, lambda t: t.replace("class PollService", _LOCK_ANN.replace("READ_WRITE", "READ") + "class PollService", 1))), 1)
check("REQ-541b: R-F3 다른 호스트 키는 위반",
      len(_rf("rf3-valid", _lock_bm, lambda t: t.replace("class PollService", _LOCK_ANN.replace("partner.example.com", "other.com") + "class PollService", 1))), 1)
check("REQ-541b: R-F3 lock 키가 메서드 수준에 있어도 통과",
      _rf("rf3-valid", _lock_bm, lambda t: t.replace("    @Test", "    " + _LOCK_ANN + "    @Test", 1)), [])
check("REQ-552b: R-F4 agent cfg literal → violation", len(_rf("rf4-invalid")), 1)
check("REQ-552b: R-F4 clean test → no violation", _rf("rf4-valid"), [])
check("REQ-552b: R-F4 주석 속 bbtg-agent 는 위반 아님",
      _rf("rf4-valid", mutate_java=lambda t: t.replace("/** R-F4", "/** bbtg-agent-cfg 설명 R-F4", 1)), [])
check("REQ-552b: R-F4 허용 토큰(--bbtg.agent.period-ms=)은 위반 아님",
      _rf("rf4-valid", mutate_java=lambda t: t.replace("List.of(", 'List.of("--bbtg.agent.period-ms=500", "--bbtg.agent.fire=1", ', 1)), [])
check("REQ-552b: R-F4 docker/bbtg-agent 경로 문자열도 위반",
      len(_rf("rf4-valid", mutate_java=lambda t: t.replace('"poll-service-start", schema', '"docker/bbtg-agent/x.jar", schema', 1))), 1)



# ─── 4c R-F4 시계 이동 키 + BB2/BB3/BB4 1회 실행형 (REQ-552b, REQ-534d) ───
def _rf_clock(case="rf4-clock-valid", mutate_java=None):
    bm = _json4b.loads((_VF / case / "batch-map.json").read_text(encoding="utf-8"))
    jf = "HrMainCloseScheduledBlackBoxTest.java"
    src = (_VF / case / jf).read_text(encoding="utf-8")
    if mutate_java:
        src = mutate_java(src)
    d = Path(tempfile.mkdtemp())
    (d / jf).write_text(src, encoding="utf-8")
    viol = ctc.validate_java_file(str(d / jf), profile="scheduled", batch_map=bm, base_package="com.example.hr")[1]
    return [v for v in viol if v.startswith("[R-F4]")]


_vci = _rf_clock("rf4-clock-invalid")
check("REQ-552b: R-F4 clock key literal → violation",
      (len(_vci), "--bbtg.clock.target=02:00" in _vci[0] if _vci else None, "ScheduledLauncher 전용" in _vci[0] if _vci else None), (1, True, True))
check("REQ-552b: R-F4 clean clock test (startResident only) → no violation", _rf_clock(), [])
check("REQ-552b: R-F4 still allows --bbtg.agent.period-ms/--bbtg.agent.fire tokens",
      _rf_clock(mutate_java=lambda t: t.replace("List.of()", 'List.of("--bbtg.agent.period-ms=500", "--bbtg.agent.fire=1")', 1)), [])
for _lit in ("bbtg.clock.scope", "clock.target=", "--clock.zone=UTC", "bbtg.clock", "docker/bbtg-agent-cfg/t1.properties"):
    check("REQ-552b: R-F4 literal %r → violation" % _lit,
          len(_rf_clock(mutate_java=lambda t, _l=_lit: t.replace('"hr-main-close"', '"%s"' % _l, 1))), 1)
check("REQ-552b: R-F4 중간에 clock. 이 든 평범한 문자열(sql/hr_clock.sql)은 위반 아님",
      _rf_clock(mutate_java=lambda t: t.replace('"hr-main-close"', '"sql/hr_clock.sql"', 1)), [])
check("REQ-552b: R-F4 주석 속 bbtg.clock 은 위반 아님",
      _rf_clock(mutate_java=lambda t: t.replace("/** R-F4", "/** --bbtg.clock.target 설명 R-F4", 1)), [])

_PM_HEAD = '''import org.junit.jupiter.api.Test; import java.time.Duration; import java.util.Map;
%s
class T { @Test void oneShot_x() throws Exception {
  try (TestSchema schema = TestSchema.create("T1")) {
  BatchLauncher.Result r = BatchLauncher.launchPlainMain("T1", "export", schema, Map.of(), %s);
  %s } } }'''
_LOCK_G = '@org.junit.jupiter.api.parallel.ResourceLock(value = "batch:global", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)'
_ASSERT_SCHEMA = 'org.junit.jupiter.api.Assertions.assertEquals(1L, schema.db().count("SELECT COUNT(*) FROM export_result"));'
_ASSERT_WM = 'WireMockStubs.verifyCount(1, "/t/T1/export");'
_ASSERT_EXIT = 'org.junit.jupiter.api.Assertions.assertEquals(0, r.exitCode());'
_BM_DPT = {"kind": "cron_main", "isolation": {"mode": "db_per_test"}, "parallel_safety": {"verdict": "serialized", "tables": [{"name": "export_result", "access": "write"}]},
           "external_isolation": {"mode": "url_prefix"}, "exit_code": {}}
_BM_NONE = {"kind": "cron_main", "isolation": {"mode": "none"}, "parallel_safety": {"verdict": "serialized", "tables": []},
            "external_isolation": {"mode": "url_prefix"}, "exit_code": {}}
_D3 = "Duration.ofMinutes(3)"
check("REQ-534d: BB3 launchPlainMain without Duration → violation",
      any(x.startswith("[BB3]") and "launchPlainMain" in x for x in _bb(_PM_HEAD % ("", "", _ASSERT_SCHEMA), _BM_DPT)[0]), True)
check("REQ-534d: BB3 launchPlainMain 11 minutes → violation",
      any(x.startswith("[BB3]") and "launchPlainMain" in x for x in _bb(_PM_HEAD % ("", "Duration.ofMinutes(11)", _ASSERT_SCHEMA), _BM_DPT)[0]), True)
check("REQ-534d: valid DB one-shot test (schema query assert, db_per_test, no lock) → no BB2/BB4",
      [x for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_SCHEMA), _BM_DPT)[0] if x.startswith(("[BB2]", "[BB3]", "[BB4]"))], [])
check("REQ-534d: valid HTTP-only one-shot test (WireMock count assert) → no BB2/BB4",
      [x for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_WM), _BM_NONE)[0] if x.startswith(("[BB2]", "[BB3]", "[BB4]"))], [])
check("REQ-534d: one-shot test asserting only exit code → BB2 violation",
      any(x.startswith("[BB2]") for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_EXIT), _BM_DPT)[0]), True)
check("REQ-534d: WireMock count 는 assert 인자 안에서도 인정 (launchPlainMain)",
      [x for x in _bb(_PM_HEAD % ("", _D3, 'org.junit.jupiter.api.Assertions.assertEquals(1, WireMockStubs.countRequests("/t/T1/export"));'), _BM_NONE)[0] if x.startswith("[BB2]")], [])
_WM_ONLY_LAUNCH = _OK.replace('BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1");\n  org.junit.jupiter.api.Assertions.assertEquals("COMPLETED", e.status()); ', 'WireMockStubs.verifyCount(1, "/t/T1/x"); ')
check("REQ-534d: WireMock 근거는 launchPlainMain 에만 — 기존 launch 는 여전히 BB2 (green before and after)",
      any(x.startswith("[BB2]") for x in _bb(_WM_ONLY_LAUNCH, _BM)[0]), True)
check("REQ-534d: db_per_test 가 아니면(shared) launchPlainMain 도 batch:global 락 요구 (green before and after)",
      any(x.startswith("[BB4]") for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_SCHEMA), dict(_BM_DPT, isolation={"mode": "shared_correlated"}))[0]), True)
check("REQ-534d: isolation none + launchPlainMain(/t/<tid>/ 격리) → 락 요구 없음, 락이 있어도 위반 아님",
      ([x for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_WM), _BM_NONE)[0] if x.startswith("[BB4]")],
       [x for x in _bb(_PM_HEAD % (_LOCK_G, _D3, _ASSERT_WM), _BM_NONE)[0] if x.startswith("[BB4]")]), ([], []))
check("REQ-534d: 기존 launch 의 BB3 문구는 launch 이름 그대로 (green before and after)",
      [x for x in _bb(_OK.replace(", Duration.ofMinutes(3)", ""), _BM)[0] if x.startswith("[BB3]")],
      ["[BB3] happyPath_x(): BatchLauncher.launch 에 Duration 타임아웃이 없습니다"])
_NOLOCK = "\n".join(l for l in _OK.splitlines() if "ResourceLock" not in l)
check("REQ-534d: db_per_test 여도 기존 launch 테스트는 batch:global 락 요구 (green before and after)",
      any(x.startswith("[BB4]") for x in _bb(_NOLOCK, dict(_BM, isolation={"mode": "db_per_test"}))[0]), True)


# ─── fix round 1: BB2 WireMock 근거 5규칙, 혼용 락, none 면제의 url_prefix 조건 ───
_PM2 = '''import org.junit.jupiter.api.Test; import java.time.Duration; import java.util.Map;
class T { @Test void oneShot_x() throws Exception {
  String tid = "T1";
  %s
  BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, "export", null, Map.of(), Duration.ofMinutes(3));
  %s } }'''
_EXIT_A = "org.junit.jupiter.api.Assertions.assertEquals(0, r.exitCode());"


def _bb2_plain(pre, post):
    return any(x.startswith("[BB2]") for x in _bb(_PM2 % (pre, post), _BM_NONE)[0])


check("REQ-534d: BB2 verifyCount /t/ 경로 + launch 뒤 + 최상위 → 통과", _bb2_plain("", 'WireMockStubs.verifyCount(1, "/t/" + tid + "/export");'), False)
check("REQ-534d: BB2 verifyCount 경로가 tid 변수를 포함하면 통과", _bb2_plain("", 'WireMockStubs.verifyCount(1, base + tid + "/export");'), False)
check("REQ-534d: BB2 verifyCount 경로를 변수로 두고 그 대입식이 /t/ 면 통과", _bb2_plain("", 'String path = "/t/" + tid + "/export"; WireMockStubs.verifyCount(2, path);'), False)
check("REQ-534d: BB2 P1 무관한 경로 verifyCount → 위반", _bb2_plain("", 'WireMockStubs.verifyCount(1, "/other/health");'), True)
check("REQ-534d: BB2 P2 기대 0 verifyCount → 위반", _bb2_plain("", 'WireMockStubs.verifyCount(0, "/t/" + tid + "/never");'), True)
check("REQ-534d: BB2 P3 launch 이전 verifyCount → 위반", _bb2_plain('WireMockStubs.verifyCount(1, "/t/" + tid + "/x");', _EXIT_A), True)
check("REQ-534d: BB2 P4 무관 경로 count + 항진 단언 → 위반",
      _bb2_plain("", 'int n = WireMockStubs.count("/unrelated"); org.junit.jupiter.api.Assertions.assertTrue(n >= 0);'), True)
check("REQ-534d: BB2 P5 if (false) 안의 verifyCount → 위반", _bb2_plain("", 'if (false) { WireMockStubs.verifyCount(1, "/t/" + tid + "/x"); }'), True)
check("REQ-534d: BB2 if 단문 verifyCount → 위반", _bb2_plain("", 'if (r.exitCode() == 99) WireMockStubs.verifyCount(1, "/t/" + tid + "/x");'), True)
check("REQ-534d: BB2 P6 호출되지 않는 람다 안의 verifyCount → 위반", _bb2_plain("", 'Runnable never = () -> WireMockStubs.verifyCount(1, "/t/" + tid + "/x");'), True)
check("REQ-534d: BB2 count 변수가 유효 경로이고 assert 인자로 쓰이면 통과",
      _bb2_plain("", 'long n = WireMockStubs.count("/t/" + tid + "/x"); org.junit.jupiter.api.Assertions.assertEquals(1L, n);'), False)
check("REQ-534d: BB2 count 변수가 유효 경로여도 assert 에 안 쓰이면 위반",
      _bb2_plain("", 'long n = WireMockStubs.count("/t/" + tid + "/x");' + _EXIT_A), True)
check("REQ-534d: BB2 count 가 launch 이전이면 위반",
      _bb2_plain('long n = WireMockStubs.count("/t/" + tid + "/x");', "org.junit.jupiter.api.Assertions.assertEquals(1L, n);"), True)
# Task 18(T17-c): verifyCount 는 GET 전용 — 비 GET 효과는 count("<method>", path) 를 assert 인자로 쓴다. method 인자가 있으면 경로는 둘째 인자.
check("REQ-534d: BB2 count(\"POST\", /t/ 경로)를 assert 인자로 직접 쓰면 통과",
      _bb2_plain("", 'org.junit.jupiter.api.Assertions.assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/x"));'), False)
check("REQ-534d: BB2 count(\"POST\", /t/ 경로) 변수를 assert 인자로 쓰면 통과",
      _bb2_plain("", 'int n = WireMockStubs.count("POST", "/t/" + tid + "/x"); org.junit.jupiter.api.Assertions.assertEquals(1, n);'), False)
check("REQ-534d: BB2 count(\"POST\", 무관한 경로) → 위반 (green before and after)",
      _bb2_plain("", 'org.junit.jupiter.api.Assertions.assertEquals(1, WireMockStubs.count("POST", "/unrelated"));'), True)
check("REQ-534d: BB2 count(\"/t/\" 경로가 첫 인자, 둘째 인자 무관) → 첫 인자를 경로로 본다 (green before and after)",
      _bb2_plain("", 'org.junit.jupiter.api.Assertions.assertEquals(1, WireMockStubs.count("/t/" + tid + "/x"));'), False)
check("REQ-534d(T18 #5): BB2 인자 2개이고 첫 인자가 \"/…\" 경로 리터럴이면 첫 인자를 경로로 본다(둘째 인자 \"POST\" 는 경로 아님)",
      _bb2_plain("", 'org.junit.jupiter.api.Assertions.assertEquals(1, WireMockStubs.count("/t/" + tid + "/x", "POST"));'), False)
_MIXED = _OK.replace("class T {", 'class T { @Test void oneShot_y() throws Exception { BatchLauncher.launchPlainMain("T2", "e", null, Map.of(), Duration.ofMinutes(1)); } ', 1)
_MIXED = "\n".join(l for l in _MIXED.splitlines() if "ResourceLock" not in l).replace("import java.util.List;", "import java.util.List; import java.util.Map;")
check("REQ-534d: launch + launchPlainMain 혼용 클래스(db_per_test, 락 없음) → BB4",
      any(x.startswith("[BB4]") for x in _bb(_MIXED, dict(_BM, isolation={"mode": "db_per_test"}))[0]), True)
_EXT_NONE = dict(_BM_NONE, external_isolation={"mode": "none", "externals": ["rates"]})
check("REQ-534d: isolation none 이라도 HTTP effects 가 있는데 external_isolation 이 url_prefix 가 아니면 락 요구",
      any(x.startswith("[BB4]") for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_WM), _EXT_NONE)[0]), True)
check("REQ-534d: db_per_test 도 HTTP effects + url_prefix 아님이면 락 요구",
      any(x.startswith("[BB4]") for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_SCHEMA), dict(_BM_DPT, external_isolation={"mode": "none", "externals": ["rates"]}))[0]), True)
check("REQ-534d: isolation none + HTTP effects 없음(externals 없음) → 면제 유지",
      [x for x in _bb(_PM_HEAD % ("", _D3, _ASSERT_SCHEMA), dict(_BM_NONE, external_isolation={"mode": "none"}))[0] if x.startswith("[BB4]")], [])


# -*- coding: utf-8 -*-
# ---------------------------------------------------------------------------
# 4d Task 12 (REQ-601c): java-level 금지 토큰·Dockerfile FROM·test_source_root 검사
# ---------------------------------------------------------------------------
sys.path.insert(0, str(_SKILL_DIR.parent))
import json as _jl_json
import subprocess as _jl_sp

_JL_HEAD = "import java.util.*;\nclass T {\n    void m() throws Exception {\n        %s\n    }\n}\n"


def _jl_file(code, name="T.java", sub=None):
    d = tempfile.mkdtemp(prefix="jl_")
    base = Path(d) if sub is None else Path(d, *sub)
    base.mkdir(parents=True, exist_ok=True)
    path = base / name
    path.write_text(code, encoding="utf-8")
    return str(path)


def _jl(code, release=None, **kw):
    ok, violations, warnings = ctc.validate_java_file(_jl_file(code), java_release=release, **kw)
    return [v for v in violations if v.startswith("[JL]")]


def _jl_has(code, label, release):
    return any(("] " in v and (" %s 는 " % label) in v) for v in _jl(code, release))


# (min_release, label, positive snippet 본문 한 줄)
_JL_ROWS = [
    (9, "List.of(", 'List<String> a = List.of("x");'),
    (9, "Set.of(", 'Set<String> a = Set.of("x");'),
    (9, "Map.of(", 'Map<String, String> a = Map.of("k", "v");'),
    (9, "Map.entry(", 'Object e = Map.entry("k", 1);'),
    (9, ".readAllBytes()", 'byte[] b = in.readAllBytes();'),
    (9, ".transferTo(", 'in.transferTo(out);'),
    (9, "Duration.toSeconds()", 'long s = Duration.ofMinutes(1).toSeconds();'),
    (9, "Matcher.appendReplacement/appendTail(StringBuilder)",
     'StringBuilder sb = new StringBuilder(); Matcher m = P.matcher("a"); while (m.find()) { m.appendReplacement(sb, "x"); }'),
    (9, "Class.getPackageName()", 'String p = Foo.class.getPackageName();'),
    (9, "try-with-resources on existing variable", 'try (conn) { conn.hashCode(); }'),
    (9, "anonymous class diamond", 'Comparator<String> c = new Comparator<>() { public int compare(String a, String b) { return 0; } };'),
    (10, "var", 'var x = 1;'),
    (10, "orElseThrow()", 'String s = opt.orElseThrow();'),
    (10, "List.copyOf(", 'List<String> a = List.copyOf(xs);'),
    (10, "Set.copyOf(", 'Set<String> a = Set.copyOf(xs);'),
    (10, "Map.copyOf(", 'Map<String, String> a = Map.copyOf(xs);'),
    (10, "PrintStream(…, Charset)", 'PrintStream ps = new PrintStream(out, true, StandardCharsets.UTF_8);'),
    (10, "URLDecoder.decode(…, Charset)", 'String d = URLDecoder.decode(s, StandardCharsets.UTF_8);'),
    (10, "URLEncoder.encode(…, Charset)", 'String d = URLEncoder.encode(s, StandardCharsets.UTF_8);'),
    (11, "java.net.http.", 'java.net.http.HttpClient c = null;'),
    (11, ".isBlank()", 'boolean b = s.isBlank();'),
    (11, ".strip()", 'String t = s.strip();'),
    (11, ".stripLeading()", 'String t = s.stripLeading();'),
    (11, ".stripTrailing()", 'String t = s.stripTrailing();'),
    (11, ".repeat(", 'String t = s.repeat(3);'),
    (11, ".lines()", 'String s = "a"; Object t = s.lines();'),
    (11, "Files.readString", 'String t = Files.readString(p);'),
    (11, "Files.writeString", 'Files.writeString(p, "x");'),
    (11, "Path.of(", 'Object p = Path.of("a");'),
    (11, "Optional.isEmpty", 'Optional<String> o = Optional.empty(); boolean b = o.isEmpty();'),
    (14, "switch arrow", 'switch (x) { case 1 -> y(); default -> z(); }'),
    (15, "text block", 'String t = """\n            hi\n            """;'),
    (16, "record", 'record P(int a) {}'),
    (16, "instanceof pattern", 'if (o instanceof String str) { str.length(); }'),
    (16, ".toList()", 'Object l = stream.toList();'),
]

for _min, _label, _snip in _JL_ROWS:
    _code = _JL_HEAD % _snip
    check("REQ-601c: %s positive (release 8)" % _label, _jl_has(_code, _label, 8), True)
    check("REQ-601c: %s allowed at release %d" % (_label, _min), _jl_has(_code, _label, _min), False)
    _flat = _snip.replace("\n", " ")
    _in_comment = _JL_HEAD % ("// " + _flat) + ""
    _in_block = _JL_HEAD % ("/* " + _flat + " */")
    _in_string = _JL_HEAD % ('String s = "%s";' % _flat.replace('"', '\\"'))
    check("REQ-601c: %s negative in comment/string" % _label,
          (_jl(_in_comment, 8), _jl(_in_block, 8), _jl(_in_string, 8)), ([], [], []))

check("REQ-601c: message format (line number, label, min release, java_release)",
      _jl(_JL_HEAD % 'List<String> a = List.of("x");', 8),
      ["[JL] 4행: List.of( 는 Java 9+ API — 대상 java_release=8 (docs/java-level-compat.md)"])
check("REQ-601c: release 8 flags and release 17 passes a mixed file; .toList() allowed at 17, flagged at 11",
      (len(_jl(_JL_HEAD % 'var a = List.of(1); String t = "x".repeat(2);', 8)),
       _jl(_JL_HEAD % 'Object l = stream.toList();', 17), len(_jl(_JL_HEAD % 'Object l = stream.toList();', 11))), (3, [], 1))
check("REQ-601c: java_release None → no [JL] check at all",
      _jl(_JL_HEAD % 'var a = List.of(1);', None), [])

_VAR_POS = [
    "var x = 1;", "final var x = 1;", "for (var e : xs) { e.hashCode(); }", "for (final var e : xs) { e.hashCode(); }",
    "try (var r = open()) { r.hashCode(); }", "try (final var r = open()) { r.hashCode(); }", "int q = 0; var y = q;",
]
check("REQ-601c: var token — positive (local decl at line start, final var, for-each, try-with-resources)",
      [bool(_jl(_JL_HEAD % s, 8)) for s in _VAR_POS], [True] * len(_VAR_POS))
check("REQ-601c: var token — line-head `var x =` after a previous line (re.M)",
      bool(_jl("class T {\n void m() {\n    int a = 0;\n    var x = a;\n }\n}\n", 8)), True)
_VAR_NEG = ["int variable = 1;", "int varargs = 2;", 'String s = "var x = 1";', "// var x = 1;", "int var = 3;", "String[] vars = null; int n = vars.length;"]
check("REQ-601c: var token — negative (identifier prefix variable/varargs, string, comment)",
      [_jl(_JL_HEAD % s, 8) for s in _VAR_NEG], [[]] * len(_VAR_NEG))

_OPT_FIELD = "class T {\n    Optional<String> opt = Optional.empty();\n    boolean f() { return opt.isEmpty(); }\n}\n"
_OPT_LOCAL = _JL_HEAD % 'Optional<String> o = find(); if (o.isEmpty()) { return; }'
_OPT_PARAM = "class T {\n    boolean f(Optional<String> p) { return p.isEmpty(); }\n}\n"
_OPT_PARAM2 = "class T {\n    boolean f(int a, Optional<String> p, int b) { return p . isEmpty ( ); }\n}\n"
_OPT_CHAIN = _JL_HEAD % 'boolean b = Optional.ofNullable(x).isEmpty();'
check("REQ-601c: Optional.isEmpty positive on Optional<X> variable (field, local, parameter) and Optional.ofNullable(...).isEmpty() chain",
      [_jl_has(c, "Optional.isEmpty", 8) for c in (_OPT_FIELD, _OPT_LOCAL, _OPT_PARAM, _OPT_PARAM2, _OPT_CHAIN)], [True] * 5)
check("REQ-601c: Optional.isEmpty negative on List.isEmpty / map.isEmpty (and allowed at 11)",
      [_jl_has(c, "Optional.isEmpty", 8) for c in (
          _JL_HEAD % 'List<String> l = null; boolean b = l.isEmpty();',
          _JL_HEAD % 'Map<String, String> map = null; boolean b = map.isEmpty() && map.keySet().isEmpty();',
          _JL_HEAD % 'Optional<String> o = null; List<String> l = null; boolean b = l.isEmpty();')]
      + [_jl_has(_OPT_LOCAL, "Optional.isEmpty", 11)], [False] * 4)

# P-2: J8 헬퍼 호출은 수신자 제외
_J8_CALLS = ['J8.repeat("ab", 3)', "J8.transferTo(in, out)", "J8.copyOf(xs)", "J8.isBlank(s)", "J8.lines(s)", "J8.strip(s)",
             "J8.stripLeading(s)", "J8.stripTrailing(s)", "J8.readAllBytes(in)", "J8Http.lines(s)", "J8 . repeat(s, 1)"]
check("REQ-601c: J8 receiver excluded — J8.repeat/transferTo/copyOf/isBlank/lines/strip*/readAllBytes and J8Http.* are not flagged",
      [_jl(_JL_HEAD % ("Object o = %s;" % c), 8) for c in _J8_CALLS], [[]] * len(_J8_CALLS))
check("REQ-601c: J8 receiver exclusion is exact — xJ8.repeat( and s.repeat( still flagged",
      [bool(_jl(_JL_HEAD % ("Object o = %s;" % c), 8)) for c in ('xJ8.repeat("a", 1)', 's.repeat(2)', 'MyJ8Http.strip()')], [True, True, True])
check("REQ-601c: Duration.toSeconds negative — TimeUnit.toSeconds(1) and Matcher.appendReplacement(StringBuffer) not flagged",
      (_jl(_JL_HEAD % 'long s = TimeUnit.MINUTES.toSeconds(1);', 8),
       _jl(_JL_HEAD % 'StringBuffer sb = new StringBuffer(); while (m.find()) { m.appendReplacement(sb, "x"); } m.appendTail(sb);', 8)), ([], []))
check("REQ-601c: Matcher.appendTail(StringBuilder) and appendReplacement(new StringBuilder()) flagged",
      (_jl_has(_JL_HEAD % 'StringBuilder sb = new StringBuilder(); m.appendTail(sb);', "Matcher.appendReplacement/appendTail(StringBuilder)", 8),
       _jl_has(_JL_HEAD % 'm.appendReplacement(new StringBuilder(), "x");', "Matcher.appendReplacement/appendTail(StringBuilder)", 8)), (True, True))
check("REQ-601c: .toList() negative on Collectors.toList(); anonymous diamond negative with nested parens + chained call (`new TreeMap<>(f(a)).entrySet()) {`)",
      (_jl(_JL_HEAD % 'Object l = xs.stream().collect(Collectors.toList());', 8),
       _jl(_JL_HEAD % 'Object l = xs.stream().collect(java.util.stream.Collectors.toList());', 8),
       _jl(_JL_HEAD % 'for (Object e : new TreeMap<>(f(a, b)).entrySet()) { e.hashCode(); }', 8),
       _jl(_JL_HEAD % 'for (Object c : g(new ArrayList<>(xs))) { c.hashCode(); }', 8),
       _jl_has(_JL_HEAD % 'Object o = new Foo<>(f(1, 2)) { };', "anonymous class diamond", 8)), ([], [], [], [], True))
check("REQ-601c: overload negatives — orElseThrow(Supplier), PrintStream(…, \"UTF-8\"), PrintStream(…, X.name()), URLDecoder.decode(s, \"UTF-8\"), try (Foo f = x), new ArrayList<>(xs)",
      [_jl(_JL_HEAD % c, 8) for c in (
          'String s = opt.orElseThrow(IllegalStateException::new);', 'PrintStream p = new PrintStream(out, true, "UTF-8");',
          'PrintStream p = new PrintStream(out, true, StandardCharsets.UTF_8.name());', 'String d = URLDecoder.decode(s, "UTF-8");',
          'try (Foo f = open()) { f.hashCode(); }', 'List<String> l = new ArrayList<>(xs); Object o = new HashMap<>();')], [[]] * 6)

_DF_OK = "FROM eclipse-temurin:8-jre\nCOPY app.jar /app.jar\n"
with tempfile.TemporaryDirectory() as _d:
    _df_ok = Path(_d, "Dockerfile.ok"); _df_ok.write_text("# base\n" + _DF_OK, encoding="utf-8")
    _df_bad = Path(_d, "Dockerfile.bad"); _df_bad.write_text("FROM eclipse-temurin:17-jre\n", encoding="utf-8")
    _df_multi = Path(_d, "Dockerfile.multi"); _df_multi.write_text("FROM maven:3 AS build\nRUN x\nFROM --platform=linux/amd64 eclipse-temurin:8-jre AS run\n", encoding="utf-8")
    _src = _JL_HEAD % "int a = 1;"
    check("REQ-601c: Dockerfile FROM mismatch → ERROR, match → none (last stage, --platform skipped, comments ignored)",
          (_jl(_src, runtime_image="eclipse-temurin:8-jre", dockerfile=str(_df_ok)),
           _jl(_src, runtime_image="eclipse-temurin:8-jre", dockerfile=str(_df_bad)),
           _jl(_src, runtime_image="eclipse-temurin:8-jre", dockerfile=str(_df_multi)),
           _jl(_src, dockerfile=str(_df_bad)), _jl(_src, runtime_image="eclipse-temurin:8-jre")),
          ([], ["[JL] Dockerfile FROM eclipse-temurin:17-jre != runtime_image eclipse-temurin:8-jre"], [], [], []))

with tempfile.TemporaryDirectory() as _d:
    _inside = Path(_d, "proj", "src", "test", "java", "a", "T.java"); _inside.parent.mkdir(parents=True)
    _inside.write_text(_JL_HEAD % "int a = 1;", encoding="utf-8")
    _outside = Path(_d, "proj", "src", "main", "java", "T.java"); _outside.parent.mkdir(parents=True)
    _outside.write_text(_JL_HEAD % "int a = 1;", encoding="utf-8")
    _mod_in = Path(_d, "proj", "batch", "bbtg-test", "java", "T.java"); _mod_in.parent.mkdir(parents=True)
    _mod_in.write_text(_JL_HEAD % "int a = 1;", encoding="utf-8")
    _vi = lambda p, root: [v for v in ctc.validate_java_file(str(p), test_source_root=root)[1] if v.startswith("[JL]")]
    check("REQ-601c: test file outside test_source_root → ERROR (relative and absolute root; inside → none)",
          (_vi(_inside, "src/test/java"), _vi(_outside, "src/test/java"), _vi(_outside, str(Path(_d, "proj", "src", "test", "java"))),
           _vi(_inside, str(Path(_d, "proj", "src", "test", "java"))), _vi(_mod_in, "batch/bbtg-test/java"), _vi(_mod_in, "src/test/java")),
          ([], ["[JL] 테스트 파일이 test_source_root(src/test/java) 밖입니다"], ["[JL] 테스트 파일이 test_source_root(%s) 밖입니다" % Path(_d, "proj", "src", "test", "java")],
           [], [], ["[JL] 테스트 파일이 test_source_root(src/test/java) 밖입니다"]))

    def _cli(*argv):
        proc = _jl_sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), *argv], capture_output=True, text=True)
        body = proc.stdout[:proc.stdout.rfind("}") + 1]
        return proc.returncode, [v for v in _jl_json.loads(body)["violations"] if v.startswith("[JL]")]
    _rt = Path(_d, "runtime.json")
    _mods = [{"path": ".", "name": "root", "source_roots": ["src"], "resource_roots": [], "test_source_root": "bbtg-test/java",
              "test_resource_root": "x", "output_dir": "bin", "java_release": 17, "packaging": "pom"},
             {"path": "batch", "name": "batch", "source_roots": ["src"], "resource_roots": [], "test_source_root": "bbtg-test/java",
              "test_resource_root": "x", "output_dir": "bin", "java_release": 8, "packaging": "jar"}]
    _rt.write_text(_jl_json.dumps({"java_release": 8, "runtime_image": "eclipse-temurin:8-jre", "module": "batch", "modules": _mods}), encoding="utf-8")
    _jf = Path(_d, "proj", "batch", "bbtg-test", "java", "U.java"); _jf.write_text(_JL_HEAD % 'List<String> a = List.of("x");', encoding="utf-8")
    _jf_out = Path(_d, "proj", "batch", "src", "test", "java", "U.java"); _jf_out.parent.mkdir(parents=True); _jf_out.write_text(_JL_HEAD % "int a = 1;", encoding="utf-8")
    _dfm = Path(_d, "Dockerfile"); _dfm.write_text("FROM eclipse-temurin:17-jre\n", encoding="utf-8")
    _c1 = _cli("--java-file", str(_jf), "--runtime-json", str(_rt), "--dockerfile", str(_dfm))
    _c2 = _cli("--java-file", str(_jf_out), "--runtime-json", str(_rt))
    _c3 = _cli("--java-file", str(_jf), "--runtime-json", str(_rt), "--java-release", "17")
    check("REQ-601c: --runtime-json fills java_release/runtime_image/test_source_root (module-aware); --java-release overrides",
          (_c1[0], _c1[1], _c2[1], _c3[1]),
          (1, ["[JL] 4행: List.of( 는 Java 9+ API — 대상 java_release=8 (docs/java-level-compat.md)",
               "[JL] Dockerfile FROM eclipse-temurin:17-jre != runtime_image eclipse-temurin:8-jre"],
           ["[JL] 테스트 파일이 test_source_root(batch/bbtg-test/java) 밖입니다"], []))
    _c4 = _jl_sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--java-file", str(_jf), "--runtime-json", str(Path(_d, "nope.json"))], capture_output=True, text=True).returncode
    check("REQ-601c: unreadable --runtime-json → exit 2", _c4, 2)

# ---- Task 12 fix round 1 ----
_FR = lambda c, label=None, rel=8: (_jl_has(_JL_HEAD % c, label, rel) if label else _jl(_JL_HEAD % c, rel))
check("REQ-601c(fix1): .lines() negative on BufferedReader.lines() (both forms) and unknown receivers; positive on string literal and String variable",
      (_FR('Object o = new BufferedReader(r).lines();'), _FR('long n = reader.lines().count();'),
       _FR('BufferedReader br = null; Object o = br.lines();'), _FR('Object o = getText().lines();'),
       _FR('Object o = "a\\nb".lines();', ".lines()"), _FR('String s = "x"; Object o = s.lines();', ".lines()"),
       _FR('CharSequence cs = "x"; Object o = cs . lines();', ".lines()"), _FR('String s = "x"; Object o = r.lines();', ".lines()")),
      ([], [], [], [], True, True, True, False))
check("REQ-601c(fix2): .repeat( excluded for StringUtils/Strings; .transferTo( excluded for MultipartFile/Path/File receivers, kept for InputStream/unknown",
      (_FR('String t = StringUtils.repeat("a", 2);'), _FR('String t = Strings.repeat("a", 2);'),
       _FR('MultipartFile f = null; f.transferTo(dest);'), _FR('Path src = null; src.transferTo(dest);'), _FR('File f = null; f.transferTo(dest);'),
       _FR('InputStream in = null; in.transferTo(out);', ".transferTo("), _FR('upload.transferTo(out);', ".transferTo("),
       _FR('MultipartFile f = null; InputStream in = null; in.transferTo(out);', ".transferTo(")),
      ([], [], [], [], [], True, True, True))
check("REQ-601c(fix3): Collectors toList with whitespace/newline before the dot is not flagged; stream.toList() still flagged",
      (_FR('Object l = xs.stream().collect(Collectors\n            .toList());'), _FR('Object l = xs.stream().collect(Collectors . toList());'),
       _FR('Object l = xs.stream()\n  .toList();', ".toList()")), ([], [], True))
check("REQ-601c(fix4): Charset overload regex stays within one call's arguments",
      (_FR('String a = URLEncoder.encode(x, "UTF-8") + g(y, StandardCharsets.UTF_8);'),
       _FR('String a = URLDecoder.decode(x, "UTF-8"); h(z, StandardCharsets.UTF_8);'),
       _FR('PrintStream p = new PrintStream(out, true, "UTF-8"); k(StandardCharsets.UTF_8);'),
       _FR('String a = URLEncoder.encode(f(x, y), StandardCharsets.UTF_8);', "URLEncoder.encode(…, Charset)"),
       _FR('PrintStream p = new PrintStream(new File("a"), StandardCharsets.UTF_8);', "PrintStream(…, Charset)")),
      ([], [], [], True, True))

_FR_RT = _jl_file(_JL_HEAD % 'List<String> a = List.of("x");')
with tempfile.TemporaryDirectory() as _d:
    def _rt_cli(data, *extra):
        rt = Path(_d, "rt.json"); rt.write_text(_jl_json.dumps(data), encoding="utf-8")
        proc = _jl_sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--java-file", _FR_RT, "--runtime-json", str(rt), *extra], capture_output=True, text=True)
        out = _jl_json.loads(proc.stdout[:proc.stdout.rfind("}") + 1])
        return [v for v in out["violations"] if v.startswith("[JL]")], [w for w in out["warnings"] if w.startswith("[JL]")]
    _row = lambda path, rel: {"path": path, "name": path, "source_roots": ["src"], "resource_roots": [], "test_source_root": "bbtg-test/java",
                              "test_resource_root": "x", "output_dir": "bin", "java_release": rel, "packaging": "jar"}
    _v_dot = _rt_cli({"module": None, "modules": [_row("a", 17), _row(".", 8)]})[0]
    _v_single = _rt_cli({"module": None, "modules": [_row("only", 8)]})[0]
    _v_multi = _rt_cli({"module": None, "modules": [_row("a", 8), _row("b", 8)]})[0]
    check("REQ-601c(fix6): --runtime-json module None selects path \".\" (or the single module), never a None-keyed row",
          (_v_dot, _v_single, _v_multi),
          (["[JL] 4행: List.of( 는 Java 9+ API — 대상 java_release=8 (docs/java-level-compat.md)", "[JL] 테스트 파일이 test_source_root(bbtg-test/java) 밖입니다"],
           ["[JL] 4행: List.of( 는 Java 9+ API — 대상 java_release=8 (docs/java-level-compat.md)", "[JL] 테스트 파일이 test_source_root(only/bbtg-test/java) 밖입니다"], []))
    _dfa = Path(_d, "Dockerfile.arg"); _dfa.write_text("ARG BASE=eclipse-temurin:8-jre\nFROM ${BASE}\n", encoding="utf-8")
    _dfb = Path(_d, "Dockerfile.argbad"); _dfb.write_text("ARG BASE=eclipse-temurin:17-jre\nFROM $BASE AS x\n", encoding="utf-8")
    _dfu = Path(_d, "Dockerfile.unres"); _dfu.write_text("ARG BASE\nFROM ${BASE}\n", encoding="utf-8")
    _rtd = {"runtime_image": "eclipse-temurin:8-jre", "java_release": 17}
    check("REQ-601c(fix7): Dockerfile FROM ${VAR} resolves from ARG default; unresolved → WARN (not ERROR); --dockerfile without runtime_image → WARN skipped",
          (_rt_cli(_rtd, "--dockerfile", str(_dfa)), _rt_cli(_rtd, "--dockerfile", str(_dfb)), _rt_cli(_rtd, "--dockerfile", str(_dfu)),
           _rt_cli({"java_release": 17}, "--dockerfile", str(_dfa))),
          (([], []), (["[JL] Dockerfile FROM eclipse-temurin:17-jre != runtime_image eclipse-temurin:8-jre"], []),
           ([], ["[JL] Dockerfile FROM ${BASE} 를 해석할 수 없어 runtime_image 비교를 건너뜁니다 (unresolved)"]),
           ([], ["[JL] --dockerfile 은 runtime_image 없이는 비교할 수 없어 건너뜁니다 (runtime_image skipped)"])))


import common_lib.java_level as _jl_mod
check("REQ-601c: every table row of the selftest exists in FORBIDDEN_BY_RELEASE (labels, min release) and nothing else",
      sorted((row[0], row[1]) for row in _jl_mod.FORBIDDEN_BY_RELEASE), sorted((m, l) for m, l, _ in _JL_ROWS))

check("REQ-601c: no input → check-test-code output unchanged (no [JL] without java_release/runtime_image/test_source_root)",
      _jl(_JL_HEAD % 'var a = List.of(1); String t = "x".repeat(2);', None, ), [])



def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\ncheck-test-code selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
