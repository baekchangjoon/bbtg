# OrderService.getOrderDetail Invalid Input Mutation Test Plan

> Generated: 2026-08-28 19:03:36
> Source: mutate-red-params

## 적용된 실측 계약 (Contract)

- 인증 헤더: Api-Id, Access-Key, Service-Id _(source: .bbtg/artifacts/inspect-auth/order_detail.json)_
- 실패 응답 엔벨로프: ❓ **미확인** — 응답 body 단언을 생성하지 않았습니다. 실측 후 `--envelope-field`/`--failure-value`로 주입하세요.
- 에러코드 필드: ❓ 미확인 (단언 생략)
- 실패 상태코드: ❓ 미확인 (`.statusCode(...)` 생략)

## RED Parameter Mutations

| # | Param | Mutation | Mutated Value | Expected Error | Reason |
|---|-------|----------|---------------|----------------|--------|
| 1 | orderId | NULL | (omitted) | 2010 | RED 전체: 거의 항상 분기 존재 |
| 2 | orderId | EMPTY | `""` | 2010 | RED 전체: isEmpty 체크 보편적 |
| 3 | orderId | WHITE_SPACE | `"   "` | 2010 | DB_WHERE: trim 누락 버그 탐지 |
| 4 | orderId | SPECIAL_CHAR | `"'; DROP TABLE --"` | 2010 | DB_WHERE: SQL injection 방어 검증 |

## API-Level Tampering Tests

| # | Pattern | Description | Expected |
|---|---------|-------------|----------|
| 1 | EMPTY_BODY | 요청 body 없이/빈 body 전송 | validation error |
| 2 | OVERFLOW | 정상보다 훨씬 큰 데이터 전송 (10KB+ 반복 파라미터) | 400 or validation error |
| 3 | XSS_INJECTION | XSS/SQL injection 공격 문자열 전송 | validation error or sanitized |
| 4 | BAD_HEADER | 잘못된 Content-Type 전송 (application/xml) | 415 or validation error |
| 5 | STRUCTURE_TAMPER | 필드 타입 변경 / 추가 필드 삽입 | validation error |
| 6 | WRONG_METHOD | 잘못된 HTTP 메서드 전송 (POST instead of GET) | 405 Method Not Allowed |

## Java Code Snippets

### invalidInput_orderId_NULL

```java
    @Test
    @Order(10)
    @DisplayName("invalidInput_orderId_NULL - orderId 파라미터 누락(null)")
    void invalidInput_orderId_NULL() throws Exception {
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            // orderId 파라미터 제외 (NULL 테스트)
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 2010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_orderId_EMPTY

```java
    @Test
    @Order(11)
    @DisplayName("invalidInput_orderId_EMPTY - orderId 빈 값 전송")
    void invalidInput_orderId_EMPTY() throws Exception {
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("orderId", "")
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 2010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_orderId_WHITE_SPACE

```java
    @Test
    @Order(12)
    @DisplayName("invalidInput_orderId_WHITE_SPACE - orderId 공백만 전송")
    void invalidInput_orderId_WHITE_SPACE() throws Exception {
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("orderId", "   ")
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 2010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_orderId_SPECIAL_CHAR

```java
    @Test
    @Order(13)
    @DisplayName("invalidInput_orderId_SPECIAL_CHAR - orderId SQL injection 문자열 전송")
    void invalidInput_orderId_SPECIAL_CHAR() throws Exception {
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("orderId", "'; DROP TABLE --")
        .when()
            .post(API_PATH)
        .then().log().all()
            ;
        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤
        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.
        //       실제 응답 body를 확인한 뒤 .body("<필드>", equalTo("<실측값>"))를 추가하세요.
        // 참고: 정적 분석이 추정한 에러코드 = 2010 (에러코드 필드명 미확인 — 실측 후 단언 추가)
    }
```

### invalidInput_api_emptyBody

```java
    @Test
    @Order(14)
    @DisplayName("invalidInput_api_emptyBody - 요청 body 없이 전송")
    void invalidInput_api_emptyBody() throws Exception {
        given().log().all()
            .contentType(ContentType.URLENC)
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
    @Order(15)
    @DisplayName("invalidInput_api_overflow - 과도하게 큰 데이터 전송")
    void invalidInput_api_overflow() throws Exception {
        String oversized = "A".repeat(10240);
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("orderId", oversized)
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
    @Order(16)
    @DisplayName("invalidInput_api_xss - XSS/SQL injection 문자열 전송")
    void invalidInput_api_xss() throws Exception {
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("orderId", "<script>alert('xss')</script>")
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
    @Order(17)
    @DisplayName("invalidInput_api_badHeader - 잘못된 Content-Type 전송")
    void invalidInput_api_badHeader() throws Exception {
        given().log().all()
            .contentType("application/xml")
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
    @Order(18)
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
    @Order(19)
    @DisplayName("invalidInput_api_wrongMethod - 잘못된 HTTP 메서드 (POST) 전송")
    void invalidInput_api_wrongMethod() throws Exception {
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
        .when()
            .post(API_PATH)
        .then().log().all();
        // TODO: 실측 후 확정 — 미지원 메서드에 대한 실제 상태코드(예: 405 또는 200)를
        // 확인한 뒤 .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
    }
```

## Summary

- Parameter cases: 4
- API-level cases: 6
- Total: 10
- By mutation: {"NULL": 1, "EMPTY": 1, "WHITE_SPACE": 1, "SPECIAL_CHAR": 1}