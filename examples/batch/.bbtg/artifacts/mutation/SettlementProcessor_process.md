# 뮤테이션 검증 리포트 — SettlementProcessor.process

- 대상 파일: `${WORK_DIR}/bbtg-ex/src/main/java/com/example/settle/batch/SettlementProcessor.java`
- 샘플 뮤테이션 스코어: **85.7%** (임계값 80%) → **PASS**
- KILLED 6 / SURVIVED 1 / INVALID 1 / ERROR 0 / NOT_RUN 0 (분모 7, 계획 8)
- 계획 대비 실행률: 8/8 (100.0%)
- 소요: 235.3초 (뮤턴트당 평균 29.4초)
- 최고 위험 뮤턴트 생존: 없음

> 분모 7 = KILLED 6 + SURVIVED 1. 계획 8개 중 INVALID 1 / ERROR 0 / NOT_RUN 0 건이 분모에서 제외됨 (excluded_from_denominator 참조).

> 이 값은 전수 mutation score가 아니라 고위험 뮤턴트 표본의 검출률이다. 다른 도구·프로젝트의 mutation score와 절대값 비교를 하지 말 것. uncovered_operators 에 있는 결함 유형은 전혀 검증되지 않았다.

## 실행 조건 (재현·귀속 근거)

| 항목 | 값 |
|------|-----|
| `--test-cmd` | `python3 ${HOME}/workspace_claude-code/bbtg/.claude/worktrees/batch-blackbox-support/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-ex --test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package com.example.settle --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password settle_pass --wiremock-url http://localhost:9091` |
| test-cmd 범위 | unrestricted  |
| `--build-cmd` | `mvn -q -DskipTests package` |
| `--restart-cmd` | `docker compose -f docker/docker-compose.yml -p bbtg-ex build batch` |
| `--reset-state-cmd` | `(없음)` |
| `--kill-pattern` | `(없음)` |
| work-dir | `${WORK_DIR}/bbtg-ex` |
| plan 출처 | `run 내부 생성` |

> ⚠️ **귀속 주의**: 테스트 선택 플래그가 없습니다 — 기존 테스트가 함께 실행되면 KILLED 를 신규 테스트의 성과로 귀속할 수 없습니다. 기존 테스트가 함께 실행되었다면 KILLED 는 신규 테스트의 성과가 아닐 수 있습니다. 대상 테스트만 고르는 `-Dtest=`/`--tests` 를 쓰고 다시 측정하세요.

## 베이스라인 (게이트 시작 시점 증거)

- 상태: **GREEN** (1회 연속)
- 리포트: tests=10 failures=0 errors=0 skipped=0
- 보존 위치: `${WORK_DIR}/bbtg-ex/.bbtg/artifacts/mutation/baseline/SettlementProcessor_process` (1건)

## 후보를 만들지 못한 연산자 (이번 게이트로 **검증되지 않은** 결함 유형)

| 연산자 | 단언 종류 | 가중치 | 사유 |
|--------|-----------|--------|------|
| RETURN_TRUE | 상태코드/분기 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| SWITCH_COLLAPSE | 응답 본문 필드·계산값 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| REMOVE_ANNOTATION | 계약·보안 어노테이션(트랜잭션/검증/인가) 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| REMOVE_SWITCH_CASE | 응답 본문 필드·계산값 단언 | 7 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| RETURN_FALSE | 상태코드/분기 단언 | 6 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| SWAP_ARGS | 응답 본문 필드·계산값 단언 | 6 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| MATH | 응답 본문 필드·계산값 단언 | 3 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |

## 분모에서 제외된 뮤턴트 (미판정)

| ID | 연산자 | 가중치 | 상태 | 사유 |
|----|--------|--------|------|------|
| M01 | REMOVE_CALL_ASSIGN | 10 | INVALID | 빌드 실패 (rc=1) — 컴파일 불가 뮤턴트, 분모에서 제외 |

> ⛔ 위 중 최고 위험 뮤턴트 1건(M01)이 **판정되지 않았습니다**. 생존 여부를 모르는 상태이므로 이 결과를 통과로 읽으면 안 됩니다.

## 뮤턴트별 결과

| ID | 지문 | 연산자 | 라인 | 상태 | 죽인 테스트 | 변형 내용 |
|----|------|--------|------|------|-------------|-----------|
| M01 | `fce4a6bc3a114ae8` | REMOVE_CALL_ASSIGN | 39 | INVALID | - | 대입문 RHS 호출 제거: partnerMapper.findFeeRate(partnerId) -> partnerId |
| M02 | `fb1703f2a21b163f` | REMOVE_CALL | 47 | KILLED | SettlementJobBatchBlackBoxTest#skipPath_rateUnavailable_withinLimit, SettlementJobBatchBlackBoxTest#happyPath_paidOrders_settled, SettlementJobBatchBlackBoxTest#happyPath_highAmount_feeApplied | 호출문 삭제: s.setOrderId(item.getOrderId()) |
| M03 | `de1d5d69a147d195` | REMOVE_CALL | 48 | KILLED | SettlementJobBatchBlackBoxTest#happyPath_highAmount_feeApplied, SettlementJobBatchBlackBoxTest#skipPath_rateUnavailable_withinLimit, SettlementJobBatchBlackBoxTest#happyPath_paidOrders_settled | 호출문 삭제: s.setPartnerId(partnerId) |
| M04 | `a72458874d9f8c5c` | CONDITION_FALSE | 33 | KILLED | SettlementJobBatchBlackBoxTest#happyPath_otherPartnerFiltered | if 가드 무력화: if (!partnerId.equals(item.getPartnerId())) -> if (false) |
| M05 | `194ef669e2782a59` | BOUNDARY | 41 | KILLED | SettlementJobBatchBlackBoxTest#happyPath_highAmount_feeApplied | 경계 이동: >= -> > (off-by-one) |
| M06 | `1123260b93ceb883` | NEGATE_CONDITIONAL | 41 | KILLED | SettlementJobBatchBlackBoxTest#errorPath_partnerNotRegistered_highAmount_jobFails, SettlementJobBatchBlackBoxTest#happyPath_paidOrders_settled, SettlementJobBatchBlackBoxTest#happyPath_highAmount_feeApplied | 비교 연산자 반전: >= -> < (line 41) |
| M07 | `f62feb4adaf1e7cc` | LITERAL | 38 | SURVIVED | - | 정수 리터럴 변조: 2 -> 3 |
| M08 | `a42ead3ce0ce1848` | RETURN_NULL | 52 | KILLED | SettlementJobBatchBlackBoxTest#skipPath_rateUnavailable_withinLimit, SettlementJobBatchBlackBoxTest#happyPath_paidOrders_settled, SettlementJobBatchBlackBoxTest#happyPath_highAmount_feeApplied | 참조형 반환 무력화: return s -> return null |

## 살아남은 뮤턴트 — 보강해야 할 단언

### M07 `LITERAL` (L38)

- 변형: 정수 리터럴 변조: 2 -> 3
- 보강 힌트: 리터럴 값을 바꿔도 통과한다. 그 값이 흘러가는 응답 필드·상태코드·저장 값을 단언하라.

