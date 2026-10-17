# SettleNightly.executeInternal 필수 테스트 케이스 매핑

> 생성 시각: 2026-10-18 04:15:48
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 5건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `quartzHappyPath_nightly_invoke` | `-` | 대상 행 setup 후 InvokeLauncher(bbtg.quartz.trigger=settle.nightly) | invoke_ok=True, db_assertions=['REPORT'], trigger_state_restored=True | batch-map (scheduled) |
| 2 | `triggerStateRestored_nightly` | `-` | 호출 전 QRTZ_TRIGGERS 상태 스냅샷 후 InvokeLauncher(bbtg.quartz.trigger=settle.nightly) | invoke_ok=True, trigger_state_restored=True, 빈 스키마는 트리거 행이 없다 — 1회 호출로 job store 를 채운 뒤 스냅샷 (pause/resume 복원 확인) | batch-map (scheduled) |
| 3 | `quartzHappyPath_nightly_property` | `-` | setup → ScheduledLauncher.start(${FIRE_CRON_QUARTZ}) → awaitDb | await_db=['REPORT'] | batch-map (scheduled) |
| 4 | `quartzJdbcNudge_nightly` | `-` | start → QuartzMeta.awaitTriggerRow → nudgeTrigger → awaitDb (Should, best-effort) | await_db=['REPORT'], 5회 중 ≥4회 green 허용 — flake 율 기록 | batch-map (scheduled) |
| 5 | `noInterference_nightly` | `-` | 주입 경로 호출 (동거 외부화 작업: com.example.settle.schedule.RateRefresher#refresh, com.example.settle.schedule.ReportMailer#sendAsync, com.example.settle.schedule.SettleScheduler#settleDaily) | invoke_ok=True, coexisting_unchanged=['com.example.settle.schedule.RateRefresher#refresh', 'com.example.settle.schedule.ReportMailer#sendAsync', 'com.example.settle.schedule.SettleScheduler#settleDaily'], 동거 작업이 쓰는 테이블 불변 (no-op 스케줄러·Quartz 일시정지 확인) | batch-map (scheduled) |

## 요약

- Happy Path: 5건
- Invalid Input: 0건
- Error Path: 0건
- **총 5건 필수**

## ⚠️ Cross-Check Warnings

다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.

### Bean Validation

- Bean Validation 미적용 — 스케줄 진입점은 인자가 없고 입력은 테이블 상태로 주입된다 _(source: plan-tests)_

## 테스트 코드 생성 시 체크리스트

- [ ] `quartzHappyPath_nightly_invoke`: 대상 행 setup 후 InvokeLauncher(bbtg.quartz.trigger=settle.nightly) → invoke_ok=True, db_assertions=['REPORT'], trigger_state_restored=True
- [ ] `triggerStateRestored_nightly`: 호출 전 QRTZ_TRIGGERS 상태 스냅샷 후 InvokeLauncher(bbtg.quartz.trigger=settle.nightly) → invoke_ok=True, trigger_state_restored=True, 빈 스키마는 트리거 행이 없다 — 1회 호출로 job store 를 채운 뒤 스냅샷 (pause/resume 복원 확인)
- [ ] `quartzHappyPath_nightly_property`: setup → ScheduledLauncher.start(${FIRE_CRON_QUARTZ}) → awaitDb → await_db=['REPORT']
- [ ] `quartzJdbcNudge_nightly`: start → QuartzMeta.awaitTriggerRow → nudgeTrigger → awaitDb (Should, best-effort) → await_db=['REPORT'], 5회 중 ≥4회 green 허용 — flake 율 기록
- [ ] `noInterference_nightly`: 주입 경로 호출 (동거 외부화 작업: com.example.settle.schedule.RateRefresher#refresh, com.example.settle.schedule.ReportMailer#sendAsync, com.example.settle.schedule.SettleScheduler#settleDaily) → invoke_ok=True, coexisting_unchanged=['com.example.settle.schedule.RateRefresher#refresh', 'com.example.settle.schedule.ReportMailer#sendAsync', 'com.example.settle.schedule.SettleScheduler#settleDaily'], 동거 작업이 쓰는 테이블 불변 (no-op 스케줄러·Quartz 일시정지 확인)