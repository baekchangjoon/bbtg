# OutboxPublisherPublishPending.publishPending 필수 테스트 케이스 매핑

> 생성 시각: 2026-10-18 12:56:57
> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)

## 파라미터 영향도 요약

| 파라미터 | 영향도 | 분기값 | 테스트 제안 |
|---------|--------|-------|-----------|

## 필수 테스트 케이스 목록

아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.

### Happy Path (정상 흐름) — 4건

| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |
|---|-----|---------|------|----------|------|
| 1 | `happyPath_publishPending_invoke` | `-` | 대상 행 n건 setup 후 InvokeLauncher.launch(…#publishPending) | invoke_ok=True, db_assertions=['OUTBOX'] | batch-map (scheduled) |
| 2 | `happyPath_publishPending_property` | `-` | setup → ScheduledLauncher.start(overrides) → awaitDb → 1회 처리 흔적 | await_db=['OUTBOX'], exactly-once 는 주기 1회분 추가 대기 후 측정; 흔적 컬럼 없으면 note | batch-map (scheduled) |
| 3 | `noTarget_publishPending` | `-` | 대상 0행 | invoke_ok=True, db_unchanged=['OUTBOX'] | batch-map (scheduled) |
| 4 | `scheduledPublish_publishPending` | `-` | subscribe(outbox-events) → 주입 호출(InvokeLauncher) → awaitRecord(tid 범위 setup 값 포함) | invoke_ok=True, published_to=outbox-events, probe=KafkaProbe, db_assertions=['OUTBOX'], 페이로드 단언 + DB 상태 단언(SB2) 병행 | batch-map (scheduled) |

## 요약

- Happy Path: 4건
- Invalid Input: 0건
- Error Path: 0건
- **총 4건 필수**

## ⚠️ Cross-Check Warnings

다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.

### Bean Validation

- Bean Validation 미적용 — 스케줄 진입점은 인자가 없고 입력은 테이블 상태로 주입된다 _(source: plan-tests)_

## 테스트 코드 생성 시 체크리스트

- [ ] `happyPath_publishPending_invoke`: 대상 행 n건 setup 후 InvokeLauncher.launch(…#publishPending) → invoke_ok=True, db_assertions=['OUTBOX']
- [ ] `happyPath_publishPending_property`: setup → ScheduledLauncher.start(overrides) → awaitDb → 1회 처리 흔적 → await_db=['OUTBOX'], exactly-once 는 주기 1회분 추가 대기 후 측정; 흔적 컬럼 없으면 note
- [ ] `noTarget_publishPending`: 대상 0행 → invoke_ok=True, db_unchanged=['OUTBOX']
- [ ] `scheduledPublish_publishPending`: subscribe(outbox-events) → 주입 호출(InvokeLauncher) → awaitRecord(tid 범위 setup 값 포함) → invoke_ok=True, published_to=outbox-events, probe=KafkaProbe, db_assertions=['OUTBOX'], 페이로드 단언 + DB 상태 단언(SB2) 병행