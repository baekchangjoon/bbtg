# SamplePhoneCheckController - Black-Box API Integration Test 보고서

> 생성일: 2026-04-03
> 대상 API: `POST /user/phone/check` (고객 PHONE 인증)
> 테스트 클래스: `SamplePhoneCheckControllerBlackBoxTest`

---

## 1. API 개요

| 항목 | 내용 |
|------|------|
| Controller | `SamplePhoneCheckController` |
| HTTP Method | POST |
| URL Path | `/user/phone/check` |
| Content-Type | `application/x-www-form-urlencoded` |
| 인증 | `Api-Id`, `Access-Key`, `Service-Id` 헤더 (InterceptorDemo) |
| 요청 파라미터 | `phone` (AES256 암호화 + Base64 인코딩) |
| 외부 연동 | ExtAuth (`ExtAuthClient.requestByPHONE`) — HTTP POST |
| DB 조회 | PARTNER, ALLOWED_PLAN, API_CREDENTIAL |

---

## 2. 테스트 실행 결과

| 항목 | 값 |
|------|-----|
| 전체 테스트 수 | 10 |
| 성공 | 10 |
| 실패 | 0 |
| 실행 결과 | ✅ ALL GREEN |

---

## 3. 테스트 케이스 상세

### 3.1 Happy Path (Happy Path) — 3건

| # | 메서드명 | 시나리오 | HTTP 상태 | ResultCode | 결과 |
|---|---------|---------|-----------|------------|------|
| 1 | `happyPath_phoneCheck_success_01` | 정상 PHONE 인증 - LTE 요금제 (01012345678) | 200 | 0000 | ✅ PASS |
| 2 | `happyPath_phoneCheck_success_02` | 정상 PHONE 인증 - 5G 요금제 (01098765432) | 200 | 0000 | ✅ PASS |
| 3 | `happyPath_phoneCheck_success_03` | 정상 PHONE 인증 - 다른 번호 (01011112222) | 200 | 0000 | ✅ PASS |

### 3.2 Invalid Input (Validation) — 2건

| # | 메서드명 | 시나리오 | HTTP 상태 | ResultCode | 결과 |
|---|---------|---------|-----------|------------|------|
| 1 | `invalidInput_phoneCheck_code3026` | PHONE 복호화 실패 (잘못된 암호문) | 200 | 6026 | ✅ PASS |
| 2 | `invalidInput_phoneCheck_code3001` | PHONE이 전화번호 형식이 아닌 경우 | 200 | 6001 | ✅ PASS |

### 3.3 Error Path (Exception Path) — 5건

| # | 메서드명 | 시나리오 | HTTP 상태 | ResultCode | 결과 |
|---|---------|---------|-----------|------------|------|
| 1 | `errorPath_phoneCheck_code3202` | ExtAuth 응답코드 75 (타사 번호) | 200 | 6202 | ✅ PASS |
| 2 | `errorPath_phoneCheck_code3107` | 이용 불가 부가서비스 가입 (IS_SVC_AUTH=Y) | 200 | 6107 | ✅ PASS |
| 3 | `errorPath_phoneCheck_code3019` | 이용 불가 요금제 (DB에 없는 요금제) | 200 | 6019 | ✅ PASS |
| 4 | `errorPath_phoneCheck_authMissingHeaders` | 인증 헤더 누락 | 401 | 4002 | ✅ PASS |
| 5 | `errorPath_phoneCheck_authInvalidKey` | 잘못된 인증키 | 401 | 4003 | ✅ PASS |

---

## 4. JaCoCo 커버리지 결과

| 클래스 | Instruction 커버리지 | 판정 (≥70%) |
|--------|---------------------|-------------|
| SamplePhoneCheckController | 503/695 (72.4%) | ✅ PASS |
| PartnerService | 5/5 (100.0%) | ✅ PASS |
| PossiblePlanService | 5/5 (100.0%) | ✅ PASS |
| ExtAuthClient (전체) | 473/912 (51.9%) | ❌ FAIL |

> ExtAuthClient는 `requestByMemberNo`, `requestTeenagerAuth`, `buildMockResponse` 등
> 이 API에서 호출하지 않는 메서드가 포함되어 전체 커버리지가 낮습니다.
> `phoneCheck`가 실제 호출하는 메서드 경로만 보면 아래와 같습니다:

| ExtAuthClient 메서드 | 커버리지 | 비고 |
|-------------------|----------|------|
| convertResponse | 196/209 (93.8%) | 응답 변환 |
| isRoadRunner | 9/11 (81.8%) | 목업 판별 |
| lambda$callExtAuth$0 | 54/67 (80.6%) | HTTP 응답 핸들러 |
| buildVasAuthList | 27/37 (73.0%) | VAS 목록 생성 |
| requestByPHONE | 51/81 (63.0%) | PHONE 인증 요청 |
| callWithRetry | 44/71 (62.0%) | 재시도 로직 |
| callExtAuth | 80/173 (46.2%) | 실제 HTTP 호출 |

---

## 5. 테스트 플랜 대조

테스트 플랜 산출물(`.bbtg/artifacts/test-plan/SamplePhoneCheckController_phoneCheck.md`)과의 매핑:

| 플랜 ID | 테스트 메서드 | 상태 |
|---------|-------------|------|
| `happyPath_branch_phoneCheck_17` | `happyPath_phoneCheck_success_01/02/03` | ✅ 구현 (3건) |
| `errorPath_code3026` | `invalidInput_phoneCheck_code3026` | ✅ 구현 |
| `invalidInput_code3001` | `invalidInput_phoneCheck_code3001` | ✅ 구현 |
| `errorPath_code3201` / `errorPath_code3202` | `errorPath_phoneCheck_code3202` | ✅ 구현 (resp75→6202) |
| `errorPath_code3107` | `errorPath_phoneCheck_code3107` | ✅ 구현 |
| `errorPath_code3019` | `errorPath_phoneCheck_code3019` | ✅ 구현 |
| `invalidInput_code1013` | — | ⚠️ 미구현 (인터셉터가 PARTNER_SEQ를 주입하므로 블랙박스에서 직접 제어 불가) |
| `invalidInput_code1012` | — | ⚠️ 미구현 (ENC_KEY 빈값은 DB 데이터 의존, 별도 setup SQL 필요) |
| `errorPath_code2002` | — | ⚠️ 미구현 (DB 예외 유발은 블랙박스에서 제어 어려움) |
| `errorPath_code2100` | — | ⚠️ 미구현 (DB 예외 유발은 블랙박스에서 제어 어려움) |
| `errorPath_code3021` | — | ⚠️ 미구현 (ExtAuth 연결 실패는 WireMock 서버 중단 필요) |
| `errorPath_code9999` | — | ⚠️ 미구현 (예측 불가 예외) |

---

## 6. 생성된 파일 목록

| 유형 | 파일 경로 |
|------|----------|
| 테스트 코드 | `src/test/java/com/example/demo/blackbox/SamplePhoneCheckControllerBlackBoxTest.java` |
| Setup SQL | `src/test/resources/sql/user-phone-check-setup.sql` |
| Teardown SQL | `src/test/resources/sql/user-phone-check-teardown.sql` |
| WireMock Stub | `src/test/resources/wiremock/user-phone-check-extauth-token.json` |
| WireMock Stub | `src/test/resources/wiremock/user-phone-check-extauth-success.json` |
| WireMock Stub | `src/test/resources/wiremock/user-phone-check-extauth-success-5g.json` |
| WireMock Stub | `src/test/resources/wiremock/user-phone-check-extauth-fail-resp75.json` |
| WireMock Stub | `src/test/resources/wiremock/user-phone-check-extauth-svc-auth-y.json` |
| WireMock Stub | `src/test/resources/wiremock/user-phone-check-extauth-noplan.json` |
| JaCoCo HTML | `build/reports/server-coverage/index.html` |
| JaCoCo XML | `build/reports/server-coverage/server-coverage.xml` |

---

## 7. 테스트 환경

| 항목 | 값 |
|------|-----|
| 서버 | Docker (eclipse-temurin:21-jre + JaCoCo agent) |
| DB | MySQL 8.0 (Docker, port 13306) |
| 외부 연동 스텁 | WireMock 3.5.4 (Docker, HTTP 9090 / HTTPS 9443) |
| 시크릿 매니저 | LocalStack 3.4 (Docker, port 4566) |
| 테스트 프레임워크 | JUnit 5 + RestAssured 5.4.0 |
| 빌드 도구 | Gradle 9.3.1 |
| Java | OpenJDK 21.0.10 |

---

## 8. 미구현 케이스 사유

| 케이스 | 사유 |
|--------|------|
| `invalidInput_code1013` (제휴사 불일치) | `PARTNER_SEQ`는 인터셉터가 `request.setAttribute`로 주입하므로 블랙박스 테스트에서 직접 제어 불가. 인터셉터 인증을 통과하면 항상 유효한 PARTNER_SEQ가 설정됨 |
| `invalidInput_code1012` (ENC_KEY 없음) | PARTNER에 ENC_KEY가 NULL인 데이터를 별도 setup SQL로 준비하면 가능하나, 인터셉터 인증과 동일 PARTNER_SEQ를 공유해야 하므로 복잡도 높음 |
| `errorPath_code2002/5100` (DB 예외) | 블랙박스 테스트에서 DB 예외를 의도적으로 유발하기 어려움 (테이블 DROP 등은 다른 테스트에 영향) |
| `errorPath_code3021` (ExtAuth 연결 실패) | WireMock 서버 자체를 중단해야 하며, 다른 테스트에 영향을 줄 수 있음 |
| `errorPath_code9999` (시스템 예외) | 예측 불가능한 런타임 예외로, 블랙박스에서 의도적 유발 불가 |
