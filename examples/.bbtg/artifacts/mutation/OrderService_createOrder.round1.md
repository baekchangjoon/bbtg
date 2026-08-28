# 뮤테이션 검증 리포트 — OrderService.createOrder

- 대상 파일: `/private/tmp/claude-501/-Users-changjoonbaek-workspace-claude-code/988d4c95-f32a-434b-9853-4b5f7a018f1e/scratchpad/pipeline-run/order-api/src/main/java/com/example/order/service/OrderService.java`
- 샘플 뮤테이션 스코어: **75.0%** (임계값 80%) → **FAIL**
- KILLED 6 / SURVIVED 2 / INVALID 0 / ERROR 0 / NOT_RUN 0 (분모 8, 계획 8)
- 계획 대비 실행률: 8/8 (100.0%)
- 소요: 135.2초 (뮤턴트당 평균 16.9초)
- 최고 위험 뮤턴트 생존: 없음

> 분모 8 = KILLED 6 + SURVIVED 2. 계획 8개 중 INVALID 0 / ERROR 0 / NOT_RUN 0 건이 분모에서 제외됨 (excluded_from_denominator 참조).

> 이 값은 전수 mutation score가 아니라 고위험 뮤턴트 표본의 검출률이다. 다른 도구·프로젝트의 mutation score와 절대값 비교를 하지 말 것. uncovered_operators 에 있는 결함 유형은 전혀 검증되지 않았다.

## 실행 조건 (재현·귀속 근거)

| 항목 | 값 |
|------|-----|
| `--test-cmd` | `mvn -q -o test -Dtest=OrderCreatePostBlackBoxTest -Dtest.server.url=http://localhost:8080 -Dtest.db.url=jdbc:mysql://localhost:13306/orderdb -Dtest.db.user=order_user -Dtest.db.password=order_pass -Dtest.wiremock.url=http://localhost:9090` |
| test-cmd 범위 | targeted (선택자: -Dtest=) |
| `--build-cmd` | `mvn -q -o compile` |
| `--restart-cmd` | `./docker/mutation-restart.sh` |
| `--reset-state-cmd` | `curl -s -X DELETE http://localhost:9090/__admin/requests` |
| `--kill-pattern` | `(없음)` |
| work-dir | `/private/tmp/claude-501/-Users-changjoonbaek-workspace-claude-code/988d4c95-f32a-434b-9853-4b5f7a018f1e/scratchpad/pipeline-run/order-api` |
| plan 출처 | `/private/tmp/claude-501/-Users-changjoonbaek-workspace-claude-code/988d4c95-f32a-434b-9853-4b5f7a018f1e/scratchpad/pipeline-run/order-api/.bbtg/artifacts/mutation/OrderService_createOrder.plan.json` |

## 베이스라인 (게이트 시작 시점 증거)

- 상태: **GREEN** (1회 연속)
- 리포트: tests=45 failures=0 errors=0 skipped=0
- 보존 위치: `/private/tmp/claude-501/-Users-changjoonbaek-workspace-claude-code/988d4c95-f32a-434b-9853-4b5f7a018f1e/scratchpad/pipeline-run/order-api/.bbtg/artifacts/mutation/baseline/OrderService_createOrder` (1건)

## 후보를 만들지 못한 연산자 (이번 게이트로 **검증되지 않은** 결함 유형)

| 연산자 | 단언 종류 | 가중치 | 사유 |
|--------|-----------|--------|------|
| REMOVE_CALL_ASSIGN | DB 부수효과·외부 호출·이벤트 발행 단언 | 10 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| RETURN_TRUE | 상태코드/분기 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| SWITCH_COLLAPSE | 응답 본문 필드·계산값 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| REMOVE_ANNOTATION | 계약·보안 어노테이션(트랜잭션/검증/인가) 단언 | 9 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| REMOVE_SWITCH_CASE | 응답 본문 필드·계산값 단언 | 7 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| BOUNDARY | 상태코드/분기 단언 | 7 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| RETURN_FALSE | 상태코드/분기 단언 | 6 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| SWAP_ARGS | 응답 본문 필드·계산값 단언 | 6 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |
| MATH | 응답 본문 필드·계산값 단언 | 3 | 대상 범위에서 적용 가능한 구문을 찾지 못함 |

## 뮤턴트별 결과

| ID | 지문 | 연산자 | 라인 | 상태 | 죽인 테스트 | 변형 내용 |
|----|------|--------|------|------|-------------|-----------|
| M01 | `6df5b3c38492228f` | REMOVE_CALL | 30 | KILLED | OrderCreatePostBlackBoxTest#errorPath_payment_slowResponse_noClientTimeout(TestInfo), OrderCreatePostBlackBoxTest#invalidInput_giftNo_EMPTY(TestInfo), OrderCreatePostBlackBoxTest#errorPath_payment_emptyBody(TestInfo) | 호출문 삭제: orderMapper.insertOrder(phone, request.getGiftNo(), request.getAmount()) |
| M02 | `92f0d0ba4eaa6976` | CONDITION_FALSE | 20 | KILLED | OrderCreatePostBlackBoxTest#invalidInput_missing_phone(TestInfo), OrderCreatePostBlackBoxTest#invalidInput_phone_EMPTY(TestInfo) | if 가드 무력화: if (phone == null || phone.isEmpty()) -> if (false) |
| M03 | `4eef60c69962ab36` | CONDITION_FALSE | 25 | KILLED | OrderCreatePostBlackBoxTest#errorPath_code3011_duplicateGiftNo(TestInfo) | if 가드 무력화: if (existing != null) -> if (false) |
| M04 | `50fc724d6bd16245` | NEGATE_CONDITIONAL | 20 | KILLED | OrderCreatePostBlackBoxTest#errorPath_payment_slowResponse_noClientTimeout(TestInfo), OrderCreatePostBlackBoxTest#invalidInput_giftNo_EMPTY(TestInfo), OrderCreatePostBlackBoxTest#errorPath_payment_emptyBody(TestInfo) | 비교 연산자 반전: == -> != (line 20) |
| M05 | `7bc8832969994273` | NEGATE_CONDITIONAL | 25 | KILLED | OrderCreatePostBlackBoxTest#errorPath_payment_slowResponse_noClientTimeout(TestInfo), OrderCreatePostBlackBoxTest#invalidInput_giftNo_EMPTY(TestInfo), OrderCreatePostBlackBoxTest#errorPath_payment_emptyBody(TestInfo) | 비교 연산자 반전: != -> == (line 25) |
| M06 | `0e38344af45c970b` | LITERAL | 21 | SURVIVED | - | 문자열 리터럴 변조: "3010" -> "" |
| M07 | `da70a8e35eef2c6a` | LITERAL | 26 | SURVIVED | - | 문자열 리터럴 변조: "3011" -> "" |
| M08 | `b95053e18ea3bad9` | RETURN_NULL | 36 | KILLED | OrderCreatePostBlackBoxTest#invalidInput_giftNo_EMPTY(TestInfo), OrderCreatePostBlackBoxTest#errorPath_payment_slowResponse_noClientTimeout(TestInfo), OrderCreatePostBlackBoxTest#invalidInput_giftNo_LENGTH_SHRUNK(TestInfo) | 참조형 반환 무력화: return OrderModel.fromRow(created) -> return null |

## 살아남은 뮤턴트 — 보강해야 할 단언

### M06 `LITERAL` (L21)

- 변형: 문자열 리터럴 변조: "3010" -> ""
- 보강 힌트: 리터럴 값을 바꿔도 통과한다. 그 값이 흘러가는 응답 필드·상태코드·저장 값을 단언하라.

### M07 `LITERAL` (L26)

- 변형: 문자열 리터럴 변조: "3011" -> ""
- 보강 힌트: 리터럴 값을 바꿔도 통과한다. 그 값이 흘러가는 응답 필드·상태코드·저장 값을 단언하라.

