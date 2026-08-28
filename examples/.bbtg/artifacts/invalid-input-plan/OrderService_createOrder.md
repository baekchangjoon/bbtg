# OrderService.createOrder Invalid Input Mutation Test Plan

> Generated: 2026-08-28 19:03:36
> Source: mutate-red-params

## 적용된 실측 계약 (Contract)

- 인증 헤더: Api-Id, Access-Key, Service-Id _(source: .bbtg/artifacts/inspect-auth/order_create.json)_
- 실패 응답 엔벨로프: ❓ **미확인** — 응답 body 단언을 생성하지 않았습니다. 실측 후 `--envelope-field`/`--failure-value`로 주입하세요.
- 에러코드 필드: ❓ 미확인 (단언 생략)
- 실패 상태코드: ❓ 미확인 (`.statusCode(...)` 생략)

## RED Parameter Mutations

| # | Param | Mutation | Mutated Value | Expected Error | Reason |
|---|-------|----------|---------------|----------------|--------|
| 1 | amount | NULL | (omitted) | UNKNOWN | RED 전체: 거의 항상 분기 존재 |
| 2 | amount | NEGATIVE | `"-1"` | UNKNOWN | 숫자형(int): 음수 경계값 |
| 3 | amount | ZERO | `"0"` | UNKNOWN | 숫자형(int): 0 경계값 |
| 4 | amount | OVERFLOW | `"2147483648"` | UNKNOWN | 숫자형(int): 타입 최대값 초과(오버플로) |
| 5 | amount | INVALID_FORMAT | `"NOT_A_NUMBER"` | UNKNOWN | 숫자형(int): 숫자가 아닌 값(타입 불일치) |
| 6 | giftNo | NULL | (omitted) | UNKNOWN | RED 전체: 거의 항상 분기 존재 |
| 7 | giftNo | EMPTY | `""` | UNKNOWN | RED 전체: isEmpty 체크 보편적 |
| 8 | giftNo | WHITE_SPACE | `"   "` | UNKNOWN | DB_WHERE: trim 누락 버그 탐지 |
| 9 | giftNo | SPECIAL_CHAR | `"'; DROP TABLE --"` | UNKNOWN | DB_WHERE: SQL injection 방어 검증 |
| 10 | giftNo | LENGTH_EXCEEDED | `"AAAAAAAAAAAAAAAAAAAAAAAAAAA..."` | UNKNOWN | 길이 제약: 20자 초과 |
| 11 | giftNo | LENGTH_SHRUNK | `"A"` | UNKNOWN | 길이 제약: 최소값 테스트 |
| 12 | phone | NULL | (omitted) | 3010 | RED 전체: 거의 항상 분기 존재 |
| 13 | phone | EMPTY | `""` | 3010 | RED 전체: isEmpty 체크 보편적 |
| 14 | phone | WHITE_SPACE | `"   "` | 3010 | DB_WHERE: trim 누락 버그 탐지 |
| 15 | phone | SPECIAL_CHAR | `"'; DROP TABLE --"` | 3010 | DB_WHERE: SQL injection 방어 검증 |
| 16 | phone | LENGTH_EXCEEDED | `"AAAAAAAAAAAAAAAAAAAAAA"` | 3010 | 길이 제약: 12자 초과 |
| 17 | phone | LENGTH_SHRUNK | `"A"` | 3010 | 길이 제약: 최소값 테스트 |

## API-Level Tampering Tests

| # | Pattern | Description | Expected |
|---|---------|-------------|----------|
| 1 | EMPTY_BODY | 요청 body 없이/빈 body 전송 | validation error |
| 2 | OVERFLOW | 정상보다 훨씬 큰 데이터 전송 (10KB+ 반복 파라미터) | 400 or validation error |
| 3 | XSS_INJECTION | XSS/SQL injection 공격 문자열 전송 | validation error or sanitized |
| 4 | BAD_HEADER | 잘못된 Content-Type 전송 (application/x-www-form-urlencoded) | 415 or validation error |
| 5 | STRUCTURE_TAMPER | 필드 타입 변경 / 추가 필드 삽입 | validation error |
| 6 | WRONG_METHOD | 잘못된 HTTP 메서드 전송 (GET instead of POST) | 405 Method Not Allowed |

## Java Code Snippets

### invalidInput_amount_NULL

```java
    @Test
    @Order(10)
    @DisplayName("invalidInput_amount_NULL - amount 파라미터 누락(null)")
    void invalidInput_amount_NULL() throws Exception {
        String body = """
{
        "giftNo": "VALID_GIFTNO",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_amount_NEGATIVE

```java
    @Test
    @Order(11)
    @DisplayName("invalidInput_amount_NEGATIVE - amount 음수 값 전송")
    void invalidInput_amount_NEGATIVE() throws Exception {
        String body = """
{
        "amount": -1,
        "giftNo": "VALID_GIFTNO",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_amount_ZERO

```java
    @Test
    @Order(12)
    @DisplayName("invalidInput_amount_ZERO - amount 0 전송")
    void invalidInput_amount_ZERO() throws Exception {
        String body = """
{
        "amount": 0,
        "giftNo": "VALID_GIFTNO",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_amount_OVERFLOW

```java
    @Test
    @Order(13)
    @DisplayName("invalidInput_amount_OVERFLOW - amount 타입 최대값 초과 전송")
    void invalidInput_amount_OVERFLOW() throws Exception {
        String body = """
{
        "amount": 2147483648,
        "giftNo": "VALID_GIFTNO",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_amount_INVALID_FORMAT

```java
    @Test
    @Order(14)
    @DisplayName("invalidInput_amount_INVALID_FORMAT - amount 잘못된 형식 전송")
    void invalidInput_amount_INVALID_FORMAT() throws Exception {
        String body = """
{
        "amount": "NOT_A_NUMBER",
        "giftNo": "VALID_GIFTNO",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_giftNo_NULL

```java
    @Test
    @Order(15)
    @DisplayName("invalidInput_giftNo_NULL - giftNo 파라미터 누락(null)")
    void invalidInput_giftNo_NULL() throws Exception {
        String body = """
{
        "amount": 100,
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_giftNo_EMPTY

```java
    @Test
    @Order(16)
    @DisplayName("invalidInput_giftNo_EMPTY - giftNo 빈 값 전송")
    void invalidInput_giftNo_EMPTY() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_giftNo_WHITE_SPACE

```java
    @Test
    @Order(17)
    @DisplayName("invalidInput_giftNo_WHITE_SPACE - giftNo 공백만 전송")
    void invalidInput_giftNo_WHITE_SPACE() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "   ",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_giftNo_SPECIAL_CHAR

```java
    @Test
    @Order(18)
    @DisplayName("invalidInput_giftNo_SPECIAL_CHAR - giftNo SQL injection 문자열 전송")
    void invalidInput_giftNo_SPECIAL_CHAR() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "'; DROP TABLE --",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_giftNo_LENGTH_EXCEEDED

```java
    @Test
    @Order(19)
    @DisplayName("invalidInput_giftNo_LENGTH_EXCEEDED - giftNo 길이 초과 전송")
    void invalidInput_giftNo_LENGTH_EXCEEDED() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_giftNo_LENGTH_SHRUNK

```java
    @Test
    @Order(20)
    @DisplayName("invalidInput_giftNo_LENGTH_SHRUNK - giftNo 최소 길이 전송")
    void invalidInput_giftNo_LENGTH_SHRUNK() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "A",
        "phone": "VALID_PHONE"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_phone_NULL

```java
    @Test
    @Order(21)
    @DisplayName("invalidInput_phone_NULL - phone 파라미터 누락(null)")
    void invalidInput_phone_NULL() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "VALID_GIFTNO"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 3010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_phone_EMPTY

```java
    @Test
    @Order(22)
    @DisplayName("invalidInput_phone_EMPTY - phone 빈 값 전송")
    void invalidInput_phone_EMPTY() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "VALID_GIFTNO",
        "phone": ""
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 3010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_phone_WHITE_SPACE

```java
    @Test
    @Order(23)
    @DisplayName("invalidInput_phone_WHITE_SPACE - phone 공백만 전송")
    void invalidInput_phone_WHITE_SPACE() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "VALID_GIFTNO",
        "phone": "   "
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 3010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_phone_SPECIAL_CHAR

```java
    @Test
    @Order(24)
    @DisplayName("invalidInput_phone_SPECIAL_CHAR - phone SQL injection 문자열 전송")
    void invalidInput_phone_SPECIAL_CHAR() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "VALID_GIFTNO",
        "phone": "'; DROP TABLE --"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 3010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_phone_LENGTH_EXCEEDED

```java
    @Test
    @Order(25)
    @DisplayName("invalidInput_phone_LENGTH_EXCEEDED - phone 길이 초과 전송")
    void invalidInput_phone_LENGTH_EXCEEDED() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "VALID_GIFTNO",
        "phone": "AAAAAAAAAAAAAAAAAAAAAA"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 3010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_phone_LENGTH_SHRUNK

```java
    @Test
    @Order(26)
    @DisplayName("invalidInput_phone_LENGTH_SHRUNK - phone 최소 길이 전송")
    void invalidInput_phone_LENGTH_SHRUNK() throws Exception {
        String body = """
{
        "amount": 100,
        "giftNo": "VALID_GIFTNO",
        "phone": "A"
}
""";

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 3010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_api_emptyBody

```java
    @Test
    @Order(27)
    @DisplayName("invalidInput_api_emptyBody - 요청 body 없이 전송")
    void invalidInput_api_emptyBody() throws Exception {
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_api_overflow

```java
    @Test
    @Order(28)
    @DisplayName("invalidInput_api_overflow - 과도하게 큰 데이터 전송")
    void invalidInput_api_overflow() throws Exception {
        String oversized = "A".repeat(10240);
        String body = "{\"amount\": \"" + oversized + "\"}";
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_api_xss

```java
    @Test
    @Order(29)
    @DisplayName("invalidInput_api_xss - XSS/SQL injection 문자열 전송")
    void invalidInput_api_xss() throws Exception {
        String body = "{\"amount\": \"<script>alert('xss')</script>\"}";
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_api_badHeader

```java
    @Test
    @Order(30)
    @DisplayName("invalidInput_api_badHeader - 잘못된 Content-Type 전송")
    void invalidInput_api_badHeader() throws Exception {
        given().log().all()
            .contentType("application/x-www-form-urlencoded")
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body("invalid-content")
        .when()
            .post(API_PATH)
        .then().log().all();
        // TODO: 실측 후 확정 — 잘못된 Content-Type에 대한 실제 상태코드(예: 415 또는 200)를
        // 확인한 뒤 .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
    }
```

### invalidInput_api_structureTamper

```java
    @Test
    @Order(31)
    @DisplayName("invalidInput_api_structureTamper - 필드 구조 변조")
    void invalidInput_api_structureTamper() throws Exception {
        String tampered = "{\"__injected__\": true, \"nested\": {\"deep\": 1}}";
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(tampered)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
    }
```

### invalidInput_api_wrongMethod

```java
    @Test
    @Order(32)
    @DisplayName("invalidInput_api_wrongMethod - 잘못된 HTTP 메서드 (GET) 전송")
    void invalidInput_api_wrongMethod() throws Exception {
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
        .when()
            .get(API_PATH)
        .then().log().all();
        // TODO: 실측 후 확정 — 미지원 메서드에 대한 실제 상태코드(예: 405 또는 200)를
        // 확인한 뒤 .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
    }
```

## Summary

- Parameter cases: 17
- API-level cases: 6
- Total: 23
- By mutation: {"NULL": 3, "NEGATIVE": 1, "ZERO": 1, "OVERFLOW": 1, "INVALID_FORMAT": 1, "EMPTY": 2, "WHITE_SPACE": 2, "SPECIAL_CHAR": 2, "LENGTH_EXCEEDED": 2, "LENGTH_SHRUNK": 2}