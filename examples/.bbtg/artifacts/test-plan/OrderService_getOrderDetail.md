# OrderService.getOrderDetail 필수 테스트 케이스 매핑

> 생성 시각: 2026-08-28 19:03:36
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|
| `orderId` | 🔴 RED | null/empty | 에러 트리거: 2010 | 빈값/null → Invalid Input 에러 케이스 | DB 조회 조건 → 존재/미존재 데이터 케이스 |

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 1건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_branch_getOrderDetail_1` | `(from scenarios)` | Happy Path (GET — 상태코드 실측 필요, 코드에서 확정 불가) | 분기 진입: Happy Path (GET — 상태코드 실측 필요, 코드에서 확정 불가) | collect-test-scenarios (business_branch in getOrderDetail) |

### Invalid Input (입력 검증) — 1건

| # | ID | 파라미터 | Invalid Input Rule | 조건 | 기대 결과 | 출처 |
|---|-----|---------|----------|------|----------|------|
| 1 | `invalidInput_missing_orderId` | `orderId` | - | orderId = null/empty | IllegalArgumentException code=2010 | collect-key-params (BRANCH_CONDITION + ERROR_TRIGGER) |

## 요약

- Happy Path: 1건
- Invalid Input: 1건
- Error Path: 0건
- **총 2건 필수**

## 테스트 코드 생성 시 체크리스트

- [ ] `invalidInput_missing_orderId`: orderId = null/empty → IllegalArgumentException code=2010
- [ ] `happyPath_branch_getOrderDetail_1`: Happy Path (GET — 상태코드 실측 필요, 코드에서 확정 불가) → 분기 진입: Happy Path (GET — 상태코드 실측 필요, 코드에서 확정 불가)