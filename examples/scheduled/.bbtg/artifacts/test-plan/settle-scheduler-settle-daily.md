# SettleSchedulerSettleDaily.settleDaily 필수 테스트 케이스 매핑

> 생성 시각: 2026-10-18 04:15:48
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 4건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_settleDaily_invoke` | `-` | 대상 행 n건 setup 후 InvokeLauncher.launch(…#settleDaily) | invoke_ok=True, db_assertions=['SETTLEMENT', 'ORDERS'] | batch-map (scheduled) |
| 2 | `happyPath_settleDaily_property` | `-` | setup → ScheduledLauncher.start(overrides) → awaitDb → 1회 처리 흔적 | await_db=['SETTLEMENT', 'ORDERS'], exactly-once 는 주기 1회분 추가 대기 후 측정; 흔적 컬럼 없으면 note | batch-map (scheduled) |
| 3 | `noTarget_settleDaily` | `-` | 대상 0행 | invoke_ok=True, db_unchanged=['SETTLEMENT', 'ORDERS'] | batch-map (scheduled) |
| 4 | `noInterference_settleDaily` | `-` | 주입 경로 호출 (동거 외부화 작업: com.example.settle.schedule.RateRefresher#refresh, com.example.settle.schedule.ReportMailer#sendAsync, settle.nightly) | invoke_ok=True, coexisting_unchanged=['com.example.settle.schedule.RateRefresher#refresh', 'com.example.settle.schedule.ReportMailer#sendAsync', 'settle.nightly'], 동거 작업이 쓰는 테이블 불변 (no-op 스케줄러·Quartz 일시정지 확인) | batch-map (scheduled) |

### Lock Held (ShedLock 선점) — 1건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `lockHeld_settleDaily` | `-` | INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('settleDaily', UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE, UTC_TIMESTAMP(3), 'other-node') 선점 후 InvokeLauncher | invoke_ok=True, lock_row_unchanged=True, db_unchanged=['SETTLEMENT', 'ORDERS'], ShedLock skip 은 예외가 아님 — DB 불변으로 판정 (주입 경로 전용) | batch-map (scheduled) |

## 요약

- Happy Path: 4건
- Invalid Input: 0건
- Error Path: 0건
- Lock Held: 1건
- **총 5건 필수**

## ⚠️ Cross-Check Warnings

다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.

### Bean Validation

- Bean Validation 미적용 — 스케줄 진입점은 인자가 없고 입력은 테이블 상태로 주입된다 _(source: plan-tests)_

## 테스트 코드 생성 시 체크리스트

- [ ] `happyPath_settleDaily_invoke`: 대상 행 n건 setup 후 InvokeLauncher.launch(…#settleDaily) → invoke_ok=True, db_assertions=['SETTLEMENT', 'ORDERS']
- [ ] `happyPath_settleDaily_property`: setup → ScheduledLauncher.start(overrides) → awaitDb → 1회 처리 흔적 → await_db=['SETTLEMENT', 'ORDERS'], exactly-once 는 주기 1회분 추가 대기 후 측정; 흔적 컬럼 없으면 note
- [ ] `noTarget_settleDaily`: 대상 0행 → invoke_ok=True, db_unchanged=['SETTLEMENT', 'ORDERS']
- [ ] `lockHeld_settleDaily`: INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('settleDaily', UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE, UTC_TIMESTAMP(3), 'other-node') 선점 후 InvokeLauncher → invoke_ok=True, lock_row_unchanged=True, db_unchanged=['SETTLEMENT', 'ORDERS'], ShedLock skip 은 예외가 아님 — DB 불변으로 판정 (주입 경로 전용)
- [ ] `noInterference_settleDaily`: 주입 경로 호출 (동거 외부화 작업: com.example.settle.schedule.RateRefresher#refresh, com.example.settle.schedule.ReportMailer#sendAsync, settle.nightly) → invoke_ok=True, coexisting_unchanged=['com.example.settle.schedule.RateRefresher#refresh', 'com.example.settle.schedule.ReportMailer#sendAsync', 'settle.nightly'], 동거 작업이 쓰는 테이블 불변 (no-op 스케줄러·Quartz 일시정지 확인)