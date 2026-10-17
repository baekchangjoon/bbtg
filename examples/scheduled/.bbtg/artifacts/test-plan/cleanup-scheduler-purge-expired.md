# CleanupSchedulerPurgeExpired.purgeExpired 필수 테스트 케이스 매핑

> 생성 시각: 2026-10-18 04:15:48
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 3건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_purgeExpired_invoke` | `-` | 대상 행 n건 setup 후 InvokeLauncher.launch(…#purgeExpired) | invoke_ok=True, db_assertions=['ORDERS'] | batch-map (scheduled) |
| 2 | `noTarget_purgeExpired` | `-` | 대상 0행 | invoke_ok=True, db_unchanged=['ORDERS'] | batch-map (scheduled) |
| 3 | `noInterference_purgeExpired` | `-` | 주입 경로 호출 (동거 외부화 작업: com.example.settle.schedule.RateRefresher#refresh, com.example.settle.schedule.ReportMailer#sendAsync, com.example.settle.schedule.SettleScheduler#settleDaily, settle.nightly) | invoke_ok=True, coexisting_unchanged=['com.example.settle.schedule.RateRefresher#refresh', 'com.example.settle.schedule.ReportMailer#sendAsync', 'com.example.settle.schedule.SettleScheduler#settleDaily', 'settle.nightly'], 동거 작업이 쓰는 테이블 불변 (no-op 스케줄러·Quartz 일시정지 확인) | batch-map (scheduled) |

## 요약

- Happy Path: 3건
- Invalid Input: 0건
- Error Path: 0건
- **총 3건 필수**

## ⚠️ Cross-Check Warnings

다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.

### Bean Validation

- Bean Validation 미적용 — 스케줄 진입점은 인자가 없고 입력은 테이블 상태로 주입된다 _(source: plan-tests)_

## 테스트 코드 생성 시 체크리스트

- [ ] `happyPath_purgeExpired_invoke`: 대상 행 n건 setup 후 InvokeLauncher.launch(…#purgeExpired) → invoke_ok=True, db_assertions=['ORDERS']
- [ ] `noTarget_purgeExpired`: 대상 0행 → invoke_ok=True, db_unchanged=['ORDERS']
- [ ] `noInterference_purgeExpired`: 주입 경로 호출 (동거 외부화 작업: com.example.settle.schedule.RateRefresher#refresh, com.example.settle.schedule.ReportMailer#sendAsync, com.example.settle.schedule.SettleScheduler#settleDaily, settle.nightly) → invoke_ok=True, coexisting_unchanged=['com.example.settle.schedule.RateRefresher#refresh', 'com.example.settle.schedule.ReportMailer#sendAsync', 'com.example.settle.schedule.SettleScheduler#settleDaily', 'settle.nightly'], 동거 작업이 쓰는 테이블 불변 (no-op 스케줄러·Quartz 일시정지 확인)