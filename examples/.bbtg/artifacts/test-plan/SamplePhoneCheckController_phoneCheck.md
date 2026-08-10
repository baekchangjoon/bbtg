# SamplePhoneCheckController.phoneCheck 필수 테스트 케이스 매핑

> 생성 시각: 2026-04-03 17:07:22
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|
| `paramMap` | 🔴 RED | - | 값에 따라 다른 코드 경로 → Happy Path 변형 필요 | DB 조회 조건 → 존재/미존재 데이터 케이스 |
| `request.getAttribute("PARTNER_SEQ")` | 🔴 RED | - | 빈값/null → Invalid Input 에러 케이스 | equals 비교 → 일치/불일치 케이스 | DB 조회 조건 → 존재/미존재 데이터 케이스 |

### 내부 변환 파라미터 (via_internal_transform)

| 파라미터 | 영향도 | 비고 |
|---------|--------|------|
| `enc_key` | 🔴 RED | setup SQL에서 맞춰야 함 |

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (Happy Path) — 1건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_branch_phoneCheck_17` | `(from scenarios)` | 이용 가능한 휴대폰번호입니다. | 분기 진입: 이용 가능한 휴대폰번호입니다. | collect-test-scenarios (business_branch in phoneCheck) |

### Invalid Input (Validation) — 4건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `invalidInput_code1013` | `(from scenarios)` | StringUtils.isEmpty(partner_seq) || !partner_seq.equals(partnerModel.getPartner_seq()) | AuthException code=4013 | collect-test-scenarios (exception_paths) |
| 2 | `invalidInput_code1012` | `(from scenarios)` | StringUtils.isEmpty(enc_key) | AuthException code=4012 | collect-test-scenarios (exception_paths) |
| 3 | `invalidInput_code3001` | `(from scenarios)` | !OnmUtil.isPhoneNumber(phone) | ApiException code=6001 | collect-test-scenarios (exception_paths) |
| 4 | `invalidInput_codeEXTAUTH_ERR` | `(from scenarios)` | lgtPhone == null || lgtPhone.trim().length() < 12 | DemoException code=EXTAUTH_ERR | collect-test-scenarios (exception_paths) [phoneCheck → ExtAuthClient.requestByPHONE] |

### Error Path (Exception) — 13건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `errorPath_paramMap_noData` | `paramMap` | DB에 paramMap 조건에 맞는 데이터 없음 | 데이터 미존재 시 예외 또는 빈 응답 | collect-key-params (DB_WHERE) |
| 2 | `errorPath_request.getAttribute("PARTNER_SEQ")_noData` | `request.getAttribute("PARTNER_SEQ")` | DB에 request.getAttribute("PARTNER_SEQ") 조건에 맞는 데이터 없음 | 데이터 미존재 시 예외 또는 빈 응답 | collect-key-params (DB_WHERE) |
| 3 | `errorPath_code500` | `(from scenarios)` | StringUtil.spaceCheck(phone) || StringUtil.specialCheck(phone) | Exception code=500 | collect-test-scenarios (exception_paths) |
| 4 | `errorPath_code3201` | `(from scenarios)` | !cas_resp_code.equals("00") || !phone_stus_code.equals("A") | ApiException code=6201 | collect-test-scenarios (exception_paths) |
| 5 | `errorPath_code3107` | `(from scenarios)` | "Y".equals(is_svc_auth) | ApiException code=6107 | collect-test-scenarios (exception_paths) |
| 6 | `errorPath_code3019` | `(from scenarios)` | planmodel == null || planmodel.equals("") | ApiException code=6019 | collect-test-scenarios (exception_paths) |
| 7 | `errorPath_code200` | `(from scenarios)` | !resultCode.equals("0000") | ApiException code=200 | collect-test-scenarios (exception_paths) |
| 8 | `errorPath_code2002` | `(from scenarios)` | catch(Exception) → DbException (code=5002) | DbException code=5002 | collect-test-scenarios (exception_paths) |
| 9 | `errorPath_code3026` | `(from scenarios)` | catch(Exception) → ApiException (code=6026) | ApiException code=6026 | collect-test-scenarios (exception_paths) |
| 10 | `errorPath_code3021` | `(from scenarios)` | catch(DemoException) → ApiException (code=6021) | ApiException code=6021 | collect-test-scenarios (exception_paths) |
| 11 | `errorPath_code2100` | `(from scenarios)` | catch(Exception) → DbException (code=5100) | DbException code=5100 | collect-test-scenarios (exception_paths) |
| 12 | `errorPath_code500` | `(from scenarios)` | catch(AuthException) →  (code=unknown) |  code=500 | collect-test-scenarios (exception_paths) |
| 13 | `errorPath_code9999` | `(from scenarios)` | catch(Exception) →  (code=9999) |  code=9999 | collect-test-scenarios (exception_paths) |

## 요약

- Happy Path: 1건
- Invalid Input: 4건
- Error Path: 13건
- **총 18건 필수**

## ⚠️ Cross-Check Warnings

다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.

### 인증 헤더

- 필수 인증 헤더: Api-Id, Access-Key, Service-Id. RestAssured 요청에 반드시 포함해야 합니다. _(source: inspect-auth)_

### 인증 데이터 필수 조건

- 인터셉터 통과 조건 (이 값이면 에러 발생): apiAuth.key_type != 'T'; apiAuth.life_alive_yn != 'N'; apiAuth.use_yn != 'N'; apiAuth.status != 'P'; apiAuth.status != 'D'; .sslUseYn != 'Y'; .httpScheme != 'https'; .useYn != 'Y'; .req_method != 'list'; .req_method != 'issue'; .req_method != 'issuecancel'; .req_method != 'reg'; .req_method != 'regcancel'; .req_method != 'verify' _(source: inspect-auth)_
- 인터셉터 DB 의존 테이블: API_CREDENTIAL(ACCESS_KEY, API_ID, CP_ID, KEY_TYPE, SERVICE_ID, SERVICE_LIFE, USE_YN), PARTNER(PARTNER_NAME, PARTNER_SEQ, STATUS). setup SQL에 INSERT 필수. _(source: inspect-auth)_

## 테스트 코드 생성 시 체크리스트

- [ ] `errorPath_paramMap_noData`: DB에 paramMap 조건에 맞는 데이터 없음 → 데이터 미존재 시 예외 또는 빈 응답
- [ ] `errorPath_request.getAttribute("PARTNER_SEQ")_noData`: DB에 request.getAttribute("PARTNER_SEQ") 조건에 맞는 데이터 없음 → 데이터 미존재 시 예외 또는 빈 응답
- [ ] `invalidInput_code1013`: StringUtils.isEmpty(partner_seq) || !partner_seq.equals(partnerModel.getPartner_seq()) → AuthException code=4013
- [ ] `invalidInput_code1012`: StringUtils.isEmpty(enc_key) → AuthException code=4012
- [ ] `errorPath_code500`: StringUtil.spaceCheck(phone) || StringUtil.specialCheck(phone) → Exception code=500
- [ ] `invalidInput_code3001`: !OnmUtil.isPhoneNumber(phone) → ApiException code=6001
- [ ] `errorPath_code3201`: !cas_resp_code.equals("00") || !phone_stus_code.equals("A") → ApiException code=6201
- [ ] `errorPath_code3107`: "Y".equals(is_svc_auth) → ApiException code=6107
- [ ] `errorPath_code3019`: planmodel == null || planmodel.equals("") → ApiException code=6019
- [ ] `errorPath_code200`: !resultCode.equals("0000") → ApiException code=200
- [ ] `errorPath_code2002`: catch(Exception) → DbException (code=5002) → DbException code=5002
- [ ] `errorPath_code3026`: catch(Exception) → ApiException (code=6026) → ApiException code=6026
- [ ] `errorPath_code3021`: catch(DemoException) → ApiException (code=6021) → ApiException code=6021
- [ ] `errorPath_code2100`: catch(Exception) → DbException (code=5100) → DbException code=5100
- [ ] `errorPath_code500`: catch(AuthException) →  (code=unknown) →  code=500
- [ ] `errorPath_code9999`: catch(Exception) →  (code=9999) →  code=9999
- [ ] `invalidInput_codeEXTAUTH_ERR`: lgtPhone == null || lgtPhone.trim().length() < 12 → DemoException code=EXTAUTH_ERR
- [ ] `happyPath_branch_phoneCheck_17`: 이용 가능한 휴대폰번호입니다. → 분기 진입: 이용 가능한 휴대폰번호입니다.