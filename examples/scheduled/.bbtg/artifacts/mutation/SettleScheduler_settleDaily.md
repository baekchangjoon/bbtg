# 뮤테이션 검증 리포트 — SettleScheduler.settleDaily

- 대상 파일: `${WORK_DIR}/bbtg-gen-sched/src/main/java/com/example/settle/schedule/SettleScheduler.java`
- 샘플 뮤테이션 스코어: **87.5%** (임계값 80%) → **PASS**
- KILLED 7 / SURVIVED 1 / INVALID 0 / ERROR 0 / NOT_RUN 0 (분모 8, 계획 8)
- 계획 대비 실행률: 8/8 (100.0%)
- 소요: 531.1초 (뮤턴트당 평균 66.4초)
- 최고 위험 뮤턴트 생존: 없음

> 분모 8 = KILLED 7 + SURVIVED 1. 계획 8개 중 INVALID 0 / ERROR 0 / NOT_RUN 0 건이 분모에서 제외됨 (excluded_from_denominator 참조).

> 이 값은 전수 mutation score가 아니라 고위험 뮤턴트 표본의 검출률이다. 다른 도구·프로젝트의 mutation score와 절대값 비교를 하지 말 것. uncovered_operators 에 있는 결함 유형은 전혀 검증되지 않았다.

## 실행 조건 (재현·귀속 근거)

| 항목 | 값 |
|------|-----|
| `--test-cmd` | `python3 ${HOME}/workspace_claude-code/bbtg/.claude/worktrees/batch-scheduled-support/skills/run-scheduled-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched --test-classes SettleSchedulerSettleDailyScheduledBlackBoxTest --no-coverage --base-package com.example.settle --db-url jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC --db-user settle_user --db-password settle_pass --db-admin-user root --db-admin-password root_pass --wiremock-url http://localhost:9091` |
| test-cmd 범위 | unrestricted  |
| `--build-cmd` | `mvn -q -DskipTests package` |
| `--restart-cmd` | `docker compose -f docker/docker-compose.yml -p bbtg-gen-sched build scheduled scheduled-inject` |
| `--reset-state-cmd` | `(없음)` |
| `--kill-pattern` | `(없음)` |
| work-dir | `${WORK_DIR}/bbtg-gen-sched` |
| plan 출처 | `run 내부 생성` |

> ⚠️ **귀속 주의**: 테스트 선택 플래그가 없습니다 — 기존 테스트가 함께 실행되면 KILLED 를 신규 테스트의 성과로 귀속할 수 없습니다. 기존 테스트가 함께 실행되었다면 KILLED 는 신규 테스트의 성과가 아닐 수 있습니다. 대상 테스트만 고르는 `-Dtest=`/`--tests` 를 쓰고 다시 측정하세요.

## 베이스라인 (게이트 시작 시점 증거)

- 상태: **GREEN** (1회 연속)
- 리포트: tests=6 failures=0 errors=0 skipped=0
- 보존 위치: `${WORK_DIR}/bbtg-gen-sched/.bbtg/artifacts/mutation/baseline/SettleScheduler_settleDaily` (1건)

## 후보를 만들지 못한 연산자 (이번 게이트로 **검증되지 않은** 결함 유형)

| 연산자 | 단언 종류 | 가중치 | 사유 |
|--------|-----------|--------|------|
| REMOVE_CALL_ASSIGN | DB 부수효과·외부 호출·이벤트 발행 단언 | 10 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| RETURN_TRUE | 상태코드/분기 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| SWITCH_COLLAPSE | 응답 본문 필드·계산값 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| CONDITION_FALSE | 상태코드/분기 단언 | 8 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| NEGATE_CONDITIONAL | 상태코드/분기 단언 | 7 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| REMOVE_SWITCH_CASE | 응답 본문 필드·계산값 단언 | 7 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| BOUNDARY | 상태코드/분기 단언 | 7 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| RETURN_FALSE | 상태코드/분기 단언 | 6 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| SWAP_ARGS | 응답 본문 필드·계산값 단언 | 6 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| RETURN_NULL | 응답 본문 필드·계산값 단언 | 4 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| MATH | 응답 본문 필드·계산값 단언 | 3 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |

## 뮤턴트별 결과

| ID | 지문 | 연산자 | 라인 | 상태 | 죽인 테스트 | 변형 내용 |
|----|------|--------|------|------|-------------|-----------|
| M01 | `92bb6a2f4d639abc` | REMOVE_CALL | 32 | KILLED | SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_invoke, SettleSchedulerSettleDailyScheduledBlackBoxTest#errorPath_settleDaily_overflowRollsBack, SettleSchedulerSettleDailyScheduledBlackBoxTest#noInterference_settleDaily | 호출문 삭제: jdbc.update("INSERT INTO SETTLEMENT(order_id, partner_id, amount_krw, status,... |
| M02 | `4947325bfa8c4499` | REMOVE_CALL | 34 | KILLED | SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_invoke, SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_property | 호출문 삭제: jdbc.update("UPDATE ORDERS SET status = 'DONE', processed_at = ? WHERE order_... |
| M03 | `13e8d3519e583f32` | REMOVE_ANNOTATION | 27 | KILLED | SettleSchedulerSettleDailyScheduledBlackBoxTest#errorPath_settleDaily_overflowRollsBack | 어노테이션 제거: @Transactional |
| M04 | `34b46d6bf1ed202e` | REMOVE_ANNOTATION | 25 | KILLED | SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_property | 어노테이션 제거: @Scheduled |
| M05 | `55e9a53fcd6bbf81` | LITERAL | 31 | KILLED | SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_invoke, SettleSchedulerSettleDailyScheduledBlackBoxTest#errorPath_settleDaily_overflowRollsBack, SettleSchedulerSettleDailyScheduledBlackBoxTest#noInterference_settleDaily | 문자열 리터럴 변조: "1350" -> "" |
| M06 | `26493ac4c21f0c02` | LITERAL | 31 | SURVIVED | - | 정수 리터럴 변조: 2 -> 3 |
| M07 | `08ac746167f5a87b` | LITERAL | 32 | KILLED | SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_invoke, SettleSchedulerSettleDailyScheduledBlackBoxTest#noInterference_settleDaily, SettleSchedulerSettleDailyScheduledBlackBoxTest#errorPath_settleDaily_overflowRollsBack | 문자열 리터럴 변조: "INSERT INTO SETTLEMENT(ord... -> "" |
| M08 | `21694fc3081692ac` | LITERAL | 33 | KILLED | SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_invoke, SettleSchedulerSettleDailyScheduledBlackBoxTest#noInterference_settleDaily, SettleSchedulerSettleDailyScheduledBlackBoxTest#happyPath_settleDaily_property | 문자열 리터럴 변조: "DONE" -> "" |

## 살아남은 뮤턴트 — 보강해야 할 단언

### M06 `LITERAL` (L31)

- 변형: 정수 리터럴 변조: 2 -> 3
- 보강 힌트: 리터럴 값을 바꿔도 통과한다. 그 값이 흘러가는 응답 필드·상태코드·저장 값을 단언하라.

