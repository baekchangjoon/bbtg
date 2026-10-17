# StrictJobConfig.negativeBalanceGuard 필수 테스트 케이스 매핑

> 생성 시각: 2026-10-17 08:10:16
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 1건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_branch_negativeBalanceGuard_1` | `(from scenarios)` | Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가) | job_status=COMPLETED, 분기 진입: Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가) | collect-test-scenarios (business_branch in negativeBalanceGuard) |

### Error Path (예외·인증 실패) — 1건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `errorPath_code400` | `(from scenarios)` | balance.signum() < 0 | job_status=FAILED, IllegalStateException code=400 | collect-test-scenarios (exception_paths) |

## 요약

- Happy Path: 1건
- Invalid Input: 0건
- Error Path: 1건
- **총 2건 필수**

## ⚠️ Cross-Check Warnings

다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.

### Bean Validation

- Bean Validation 미적용 — 배치 입력은 JobParameters/프로그램 인자/테이블 상태로 주입된다 _(source: plan-tests)_

## 테스트 코드 생성 시 체크리스트

- [ ] `errorPath_code400`: balance.signum() < 0 → job_status=FAILED, IllegalStateException code=400
- [ ] `happyPath_branch_negativeBalanceGuard_1`: Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가) → job_status=COMPLETED, 분기 진입: Happy Path (BATCH — 상태코드 실측 필요, 코드에서 확정 불가)