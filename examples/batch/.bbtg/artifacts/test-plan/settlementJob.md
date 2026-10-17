# SettlementProcessor.process 필수 테스트 케이스 매핑

> 생성 시각: 2026-10-17 08:10:16
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|
| `amount` | 🔴 RED | - | 값에 따라 다른 코드 경로 → Happy Path 변형 필요 |
| `currency` | 🔴 RED | - | DB 조회 조건 → 존재/미존재 데이터 케이스 |
| `orderId` | 🔴 RED | - | DB 조회 조건 → 존재/미존재 데이터 케이스 |
| `partnerId` | 🔴 RED | - | 값에 따라 다른 코드 경로 → Happy Path 변형 필요 | equals 비교 → 일치/불일치 케이스 |
| `partnerId` | 🔴 RED | - | equals 비교 → 일치/불일치 케이스 | DB 조회 조건 → 존재/미존재 데이터 케이스 |

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 1건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_branch_process_4` | `(from scenarios)` | Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가) | job_status=COMPLETED, 분기 진입: Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가) | collect-test-scenarios (business_branch in process) |

### Invalid Input (입력 검증) — 1건

| # | ID | 파라미터 | Invalid Input Rule | 조건 | 기대 결과 | 출처 |
|---|-----|---------|----------|------|----------|------|
| 1 | `invalidInput_partnerId_missing` | `partnerId` | missing | JobParameter `partnerId` 누락 또는 공란 | job_status=NOT_LAUNCHED, validator 가 필수 파라미터 부재를 launch 전에 거부 — 메타 행 없음 ('메타 미기록' 실패를 기대) | collect-key-params (job_parameter) |

### Error Path (예외·인증 실패) — 4건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `errorPath_currency_noData` | `currency` | DB에 currency 조건에 맞는 데이터 없음 (rateClient.getRate) | job_status=FAILED, 데이터 미존재 시 예외 또는 빈 응답 | collect-key-params (DB_WHERE) |
| 2 | `errorPath_orderId_noData` | `orderId` | DB에 orderId 조건에 맞는 데이터 없음 (rateClient.getRate) | job_status=FAILED, 데이터 미존재 시 예외 또는 빈 응답 | collect-key-params (DB_WHERE) |
| 3 | `errorPath_partnerId_noData` | `partnerId` | DB에 partnerId 조건에 맞는 데이터 없음 (partnerMapper.findFeeRate) | job_status=FAILED, 데이터 미존재 시 예외 또는 빈 응답 | collect-key-params (DB_WHERE) |
| 4 | `errorPath_code400` | `(from scenarios)` | General Bad Request (400) | job_status=FAILED,  code=400 | collect-test-scenarios (exception_paths) |

### Skip Path (fault tolerance) — 2건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `skipPath_RateUnavailableException_withinLimit` | `-` | RateUnavailableException 1건 발생 (skipLimit=10 이내) | job_status=COMPLETED, step_counts={"process_skip_count": 1} | batch-map fault_tolerance.skip |
| 2 | `skipPath_RateUnavailableException_overLimit` | `-` | RateUnavailableException 11건 발생 (skipLimit 초과) | job_status=FAILED, step_counts={"rollback_count_min": 1} | batch-map fault_tolerance.skip_limit |

## 요약

- Happy Path: 1건
- Invalid Input: 1건
- Error Path: 4건
- Skip Path: 2건
- **총 8건 필수**

## ⚠️ Cross-Check Warnings

다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.

### 외부 연동 전략

- RateClient.getRate: 외부 HTTP 연동 → WireMock 대상 URL 프로퍼티: settlement.rate-url _(source: find-external-calls)_

### Bean Validation

- Bean Validation 미적용 — 배치 입력은 JobParameters/프로그램 인자/테이블 상태로 주입된다 _(source: plan-tests)_

## 테스트 코드 생성 시 체크리스트

- [ ] `errorPath_currency_noData`: DB에 currency 조건에 맞는 데이터 없음 (rateClient.getRate) → job_status=FAILED, 데이터 미존재 시 예외 또는 빈 응답
- [ ] `errorPath_orderId_noData`: DB에 orderId 조건에 맞는 데이터 없음 (rateClient.getRate) → job_status=FAILED, 데이터 미존재 시 예외 또는 빈 응답
- [ ] `errorPath_partnerId_noData`: DB에 partnerId 조건에 맞는 데이터 없음 (partnerMapper.findFeeRate) → job_status=FAILED, 데이터 미존재 시 예외 또는 빈 응답
- [ ] `errorPath_code400`: General Bad Request (400) → job_status=FAILED,  code=400
- [ ] `happyPath_branch_process_4`: Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가) → job_status=COMPLETED, 분기 진입: Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가)
- [ ] `invalidInput_partnerId_missing`: JobParameter `partnerId` 누락 또는 공란 → job_status=NOT_LAUNCHED, validator 가 필수 파라미터 부재를 launch 전에 거부 — 메타 행 없음 ('메타 미기록' 실패를 기대)
- [ ] `skipPath_RateUnavailableException_withinLimit`: RateUnavailableException 1건 발생 (skipLimit=10 이내) → job_status=COMPLETED, step_counts={"process_skip_count": 1}
- [ ] `skipPath_RateUnavailableException_overLimit`: RateUnavailableException 11건 발생 (skipLimit 초과) → job_status=FAILED, step_counts={"rollback_count_min": 1}