# OrderService.createOrder 필수 테스트 케이스 매핑

> 생성 시각: 2026-08-28 19:02:17
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|
| `amount` | 🔴 RED | - | DB 조회 조건 → 존재/미존재 데이터 케이스 |
| `giftNo` | 🔴 RED | - | DB 조회 조건 → 존재/미존재 데이터 케이스 |
| `phone` | 🔴 RED | null/empty | 에러 트리거: 3010 | 빈값/null → Invalid Input 에러 케이스 | DB 조회 조건 → 존재/미존재 데이터 케이스 |

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 1건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_branch_createOrder_4` | `(from scenarios)` | Happy Path (POST — 상태코드 실측 필요, 코드에서 확정 불가) | 분기 진입: Happy Path (POST — 상태코드 실측 필요, 코드에서 확정 불가) | collect-test-scenarios (business_branch in createOrder) |

### Invalid Input (입력 검증) — 1건

| # | ID | 파라미터 | Invalid Input Rule | 조건 | 기대 결과 | 출처 |
|---|-----|---------|----------|------|----------|------|
| 1 | `invalidInput_missing_phone` | `phone` | - | phone = null/empty | IllegalArgumentException code=3010 | collect-key-params (BRANCH_CONDITION + ERROR_TRIGGER) |

### Error Path (예외·인증 실패) — 3건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `errorPath_giftNo_noData` | `giftNo` | DB에 giftNo 조건에 맞는 데이터 없음 (orderMapper.findByGiftNo) | 데이터 미존재 시 예외 또는 빈 응답 | collect-key-params (DB_WHERE) |
| 2 | `errorPath_code3011` | `(from scenarios)` | existing != null | RuntimeException code=3011 | collect-test-scenarios (exception_paths) |
| 3 | `errorPath_code3012` | `(from scenarios)` | catch(Exception) → RuntimeException (code=3012) | RuntimeException code=3012 | collect-test-scenarios (exception_paths) |

## 요약

- Happy Path: 1건
- Invalid Input: 1건
- Error Path: 3건
- **총 5건 필수**

## 테스트 코드 생성 시 체크리스트

- [ ] `errorPath_giftNo_noData`: DB에 giftNo 조건에 맞는 데이터 없음 (orderMapper.findByGiftNo) → 데이터 미존재 시 예외 또는 빈 응답
- [ ] `invalidInput_missing_phone`: phone = null/empty → IllegalArgumentException code=3010
- [ ] `errorPath_code3011`: existing != null → RuntimeException code=3011
- [ ] `errorPath_code3012`: catch(Exception) → RuntimeException (code=3012) → RuntimeException code=3012
- [ ] `happyPath_branch_createOrder_4`: Happy Path (POST — 상태코드 실측 필요, 코드에서 확정 불가) → 분기 진입: Happy Path (POST — 상태코드 실측 필요, 코드에서 확정 불가)