---
name: assess-mutation
description: >
  프로덕션 코드에 고의로 결함(뮤턴트)을 주입해 생성된 블랙박스 테스트가 실제로 실패하는지
  검증하는 충분성 게이트입니다. 커버리지가 "테스트가 코드를 실행했는가"만 보는 것과 달리,
  "코드를 망가뜨리면 테스트가 빨개지는가"를 봅니다. 커버리지 게이트 통과 후 보완 단계로 실행합니다.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Java, JUnit, RestAssured, Docker"
---

# Mutation-Based Sufficiency Gate

## 왜 필요한가

4개 실제 프로젝트 감사에서 확인된 사실:

| 프로젝트 | 커버리지 | 주입한 결함 | 결과 |
|---|---|---|---|
| graph-rag order-service | 93.1% | 재고 이행모드 `switch` 전체 삭제 | 9/9 통과 (미검출) |
| tainted-spring-diary | event 패키지 100% | Kafka 이벤트 발행 제거 | 15/15 통과 (미검출) |
| spring-petclinic | 대상 메서드 100% | `validateToken()` → `return true` | 33/33 통과 (미검출) |
| tainted-spring-community | 100% | (분기 0개라 happy path 1건으로 100% 달성) | 나머지 18건이 지표를 못 올림 |

구문 커버리지는 "그 줄이 실행되었는가"만 측정하고 "그 줄의 결과가 단언되었는가"는 측정하지 않는다.
부수효과를 단언하지 않는 테스트는 그 줄을 100% 커버하면서도 줄이 통째로 사라진 것을 감지하지 못한다.

설계 근거 전문: `docs/design/mutation-score-gate.md`

> **PIT(pitest)를 쓰지 않는 이유**: PIT는 테스트와 대상 코드가 같은 JVM에 있다는 전제로
> 바이트코드를 minion JVM에 주입한다. bbtg의 테스트는 Docker로 띄운 별도 SUT JVM을 HTTP로
> 때리는 out-of-process 구조라, PIT를 그대로 돌리면 변형된 클래스를 아무도 사용하지 않아
> 모든 뮤턴트가 무정보(NO_COVERAGE/SURVIVED)로 나온다. 자세한 대안 비교는 설계 문서 3절 참조.

## ⚠️ tree-sitter 의존성 — 없으면 게이트가 퇴화한다

이 스킬은 `tree_sitter_java` 로 AST를 파싱한다. **설치되어 있지 않으면 정규식 폴백으로 내려가며,
게이트의 검출력이 실질적으로 무너진다.** `pip install -r requirements.txt` 로 반드시 설치하라.

| | tree-sitter 있음 | 정규식 폴백 |
|---|---|---|
| 생성 가능한 연산자 | 15종 전부 | `REMOVE_CALL`, `RETURN_TRUE`, `RETURN_FALSE`, `NEGATE_CONDITIONAL`, `REMOVE_ANNOTATION` 5종 |
| 감사 사례 대응 | 전부 | `SWITCH_COLLAPSE`·`CONDITION_FALSE`·`REMOVE_CALL_ASSIGN`·`LITERAL`·`BOUNDARY`·`SWAP_ARGS` **생성 불가** |
| `selftest.py` 결과 | 77/77 (Docker 포함) | 60/60 — 단, 축소된 기준으로만 검증 |
| 실제 게이트 판정 | PASS/FAIL 판정 | 유효 뮤턴트가 3개 미만이 되기 쉬워 **UNDETERMINED(exit 2)로 퇴화** |

폴백 사용 시 `plan`/`run` 출력과 산출물의 `engine` 필드에 `regex-fallback` 이 표시된다.
그 상태의 결과는 "게이트를 통과했다"가 아니라 "게이트를 제대로 돌리지 못했다"로 읽어야 한다.
어느 엔진이든 **후보를 만들지 못한 연산자는 `uncovered_operators` 로 보고**되므로, 리포트에서
그 목록을 먼저 확인하라 — 거기 있는 결함 유형은 이번 게이트로 전혀 검증되지 않은 것이다.

정규식 폴백은 **줄 시작에 오는 호출문만** 매칭한다(수식·비수식 호출 모두 지원). 한 줄에 여러
문장이 있거나 여러 줄에 걸친 호출은 놓친다.

## 전제 조건

- `tree_sitter_java` 설치 (위 표 참조)
- `run-tests` 스킬의 커버리지 게이트가 **먼저** 통과한 상태 (실행조차 안 된 코드의 뮤턴트는 당연히 살아남는다)
- 블랙박스 스위트가 **GREEN** 상태 (RED면 모든 뮤턴트가 KILLED로 오분류된다 — 게이트가 자동으로 막는다)
- SUT를 재빌드·재기동하는 커맨드를 알고 있을 것

## 사용법

### 0) targets — 어떤 클래스에 뮤턴트를 넣을지 정한다 (**먼저 실행**)

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py targets \
  --controller-file src/main/java/com/example/owner/OwnerRestController.java \
  --src-root src/main/java
```

`dependency-map` 마크다운과 `inspect-auth` JSON 산출물을 읽어 **요청 경로의 인증·암호 클래스를
T0(필수) 대상으로 승격**한다. 산출물이 없으면 클래스명 패턴으로 안전망을 편다.
자세한 규칙과 근거는 아래 [대상 선정](#대상-선정--컨트롤러-하나만-보면-게이트가-비껴간다) 절.

### 1) plan — 뮤턴트 후보 생성 (정적, 초 단위)

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py plan \
  --file src/main/java/com/example/order/service/OrderService.java \
  --method createOrder \
  --max-mutants 8
```

### 2) run — 게이트 실행

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
  --file src/main/java/com/example/order/service/OrderService.java \
  --method createOrder \
  --max-mutants 8 \
  --build-cmd  './mvnw -q -o compile' \
  --restart-cmd './docker/mutation-restart.sh' \
  --reset-state-cmd 'curl -s -X DELETE http://localhost:9090/__admin/requests' \
  --test-cmd   './mvnw -q test -Dtest=OrderBlackBoxTest -Dtest.server.url=http://localhost:8080' \
  --report-glob '**/target/surefire-reports/TEST-*.xml' \
  --threshold 80
```

> ⚠️ **`--test-cmd` 는 반드시 이번에 생성한 테스트만 고르도록 좁혀라** (`-Dtest=` / `--tests`).
> 아래 [테스트 범위](#--test-cmd-범위--kill의-귀속-a2) 절 참조. 넓은 test-cmd 로 얻은 KILLED 는
> 신규 테스트의 성과가 아닐 수 있고, 게이트는 이 경우 산출물과 콘솔에 경고를 남긴다.

### 3) restore — 크래시 후 소스 강제 복원

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py restore
```

## Arguments

### plan / run 공통

| 인자 | 필수 | 설명 |
|------|------|------|
| `--file` | ✅ | 대상 Java 소스 파일 |
| `--method` | ❌ | 대상 메서드명 (미지정 시 파일 전체) |
| `--max-mutants` | ❌ | 샘플 뮤턴트 수 (기본: 8) |
| `--operators` | ❌ | 사용할 연산자 (쉼표 구분, 기본: 전체) |
| `--exclude` | ❌ | 제외할 연산자 또는 `OPERATOR:line` — 등가 뮤턴트 제외용 |
| `--artifact-dir` | ❌ | 산출물 디렉토리 (기본: `.bbtg/artifacts/mutation`) |

### run 전용

| 인자 | 필수 | 설명 |
|------|------|------|
| `--build-cmd` | ✅ | 변형된 소스를 컴파일하는 커맨드 |
| `--restart-cmd` | ✅ | SUT 재기동 + health 대기 커맨드 |
| `--test-cmd` | ✅ | 블랙박스 스위트 실행. **종료코드 ≠ 0 이면 KILLED** |
| `--reset-state-cmd` | ❌ | 뮤턴트마다 공유 상태 초기화 (WireMock journal, 테스트 데이터). **강력 권장** |
| `--kill-pattern` | ❌ | KILLED로 인정할 정규식. 미일치 시 인프라 실패로 보고 ERROR 처리 |
| `--threshold` | ❌ | 게이트 임계값 % (기본: 80) |
| `--plan` | ❌ | plan 산출물 JSON 재사용 |
| `--timeout` | ❌ | 커맨드별 타임아웃 초 (기본: 900) |
| `--work-dir` | ❌ | 커맨드 실행 디렉토리 |
| `--baseline-runs` | ❌ | 베이스라인 반복 실행 횟수 (flaky 탐지, 기본: 1) |
| `--skip-baseline` | ❌ | 베이스라인 확인 생략 (비권장 — GREEN 증거가 사라진다) |
| `--allow-dirty` | ❌ | 대상 파일이 git dirty여도 진행 |
| `--allow-high-risk-survivors` | ❌ | 최고 위험 뮤턴트 생존을 비율 판정에만 반영 (비권장) |
| `--error-retries` | ❌ | ERROR(기동/상태초기화 실패, 타임아웃) 재시도 횟수 (기본: 1) |
| `--report-glob` | ❌ | JUnit XML 리포트 glob (쉼표 구분). 미지정 시 surefire/failsafe/gradle 표준 경로 |
| `--no-report-parse` | ❌ | JUnit 리포트 파싱 생략 (KILLED 근거가 종료코드뿐이 된다) |
| `--allow-partial` | ❌ | 미실행 뮤턴트가 있어도 비율로 판정 (기본은 UNDETERMINED) |

### targets 전용

| 인자 | 필수 | 설명 |
|------|------|------|
| `--controller-file` | ❌ | 요청 진입점 컨트롤러 (T2 대상으로 포함) |
| `--src-root` | ❌ | Java 소스 루트 (클래스명 → 파일 경로 해석). 미지정 시 `src/main/java` 추정 |
| `--auth-artifact` | ❌ | inspect-auth JSON (쉼표 구분). 미지정 시 `.bbtg/artifacts/inspect-auth/*.json` |
| `--dependency-map` | ❌ | dependency-map 마크다운 (쉼표 구분). 미지정 시 `.bbtg/artifacts/dependency-map/*.md` |

## 뮤테이션 연산자

가중치 9 이상은 **최고 위험**이다. 하나라도 생존하면 스코어와 무관하게 게이트가 FAIL한다.
"단언 종류"는 **이 뮤턴트를 죽이려면 어떤 종류의 단언이 필요한가**이며, 표본 배분의 단위다.

| 연산자 | 변형 | 가중치 | 단언 종류 | 대응 감사 사례 |
|---|---|---|---|---|
| `REMOVE_CALL` | 반환값 미사용 호출문 삭제 | 10 | 부수효과 | Kafka 이벤트 발행 / SMS 발송 제거 |
| `REMOVE_CALL_ASSIGN` | 대입문 RHS 호출을 인자 통과로 치환 | 10 | 부수효과 | `Owner s = repo.save(owner)` → `Owner s = owner` (DB 쓰기 소멸) |
| `RETURN_TRUE` | boolean 반환을 `true`로 고정 | 9 | 상태코드 | `validateToken()` → `return true` (인증 우회) |
| `SWITCH_COLLAPSE` | 문장 위치 `switch` 전체 삭제 | 9 | 응답 본문 | 재고 이행모드 switch 삭제 |
| `REMOVE_ANNOTATION` | 행위 어노테이션 제거 | 7~9 | 계약·보안 | `@Transactional` 제거(dual-write 롤백 소멸), `@Valid`/`@PreAuthorize` 제거 |
| `CONDITION_FALSE` | `if` 조건을 `false`로 고정 | 8 | 상태코드 | 유효성 검증 가드 무력화 |
| `NEGATE_CONDITIONAL` | 비교 연산자 반전 | 7 | 상태코드 | 분기 검증 부실 |
| `REMOVE_SWITCH_CASE` | `case` 본문을 `break;`로 치환 | 7 | 응답 본문 | 분기별 동작 미검증 |
| `BOUNDARY` | 경계 이동 (`<` ↔ `<=`) | 7 | 상태코드 | 경계 동치 픽스처 부재 (off-by-one 생존) |
| `RETURN_FALSE` | boolean 반환을 `false`로 고정 | 6 | 상태코드 | 인가 always-deny |
| `SWAP_ARGS` | 같은 종류의 앞 두 인자 스왑 | 6 | 응답 본문 | 인자가 어디로 흘러가는지 미검증 |
| `SWAP_STATEMENTS` ⚙️ | 인접 호출문 순서 교환 | 6 | 부수효과 | dual-write 순서 미검증 |
| `LITERAL` | 정수/문자열 리터럴 변조 | 5 | 응답 본문 | 상수·기본값 미단언 |
| `RETURN_NULL` | 참조형 반환을 `null`로 고정 | 4 | 응답 본문 | 응답 본문 미검증 |
| `MATH` | 산술 연산자 치환 | 3 | 응답 본문 | 금액·수량 계산 미검증 |

⚙️ = **옵트인**. `SWAP_STATEMENTS` 는 기본 표본에서 빠지고 `--operators SWAP_STATEMENTS` 로만 켠다.
근거: 서로 독립인 두 문장의 순서 교환은 관측 가능한 차이가 없는 **등가 뮤턴트**가 되기 쉽고,
등가 뮤턴트는 반드시 SURVIVED 로 남아 "테스터가 고칠 수 없는 FAIL"을 만든다. dual-write(저장 →
이벤트 발행) 순서를 의도적으로 감사할 때만 켜라.

`REMOVE_CALL_ASSIGN` 은 인자가 정확히 1개인 단순 참조 호출(`repo.save(owner)`)에만 적용하며,
타입이 맞지 않으면 컴파일 실패로 `INVALID` 가 되고 사유와 함께 산출물에 남는다(분모 제외).

### 표본 배분 규칙 (연산자 쿼터)

가중치 순으로만 뽑으면 후보가 압도적으로 많은 한 연산자가 표본을 독점한다 —
실측에서 petclinic 표본 10건 중 **6건(60%)이 `RETURN_NULL`** 이었다. `RETURN_NULL` 은 상태코드
한 줄만 단언해도 죽는 저변별력 뮤턴트라, 그 표본의 "100%"는 부수효과·계약을 단언한다는 증거가
전혀 되지 못한다. 그래서 샘플링은 연산자가 아니라 **필요한 단언의 종류**로 균등 배분한다.

1. 후보를 단언 종류(부수효과 / 상태코드 / 응답 본문 / 계약·보안)로 묶는다.
2. 각 종류에 `max_mutants ÷ 종류수` 슬롯을 주고, 나머지는 최대 가중치가 높은 종류부터 배분한다.
3. 종류 안에서는 "지금까지 가장 적게 뽑힌 연산자" 우선(동률이면 가중치 높은 쪽)으로 뽑는다.
4. 연산자별 상한 = `max(2, ⌈max_mutants ÷ 후보 있는 연산자 수⌉ + 1)`.
   연산자가 적으면 자동으로 느슨해져 표본이 마르지 않고, 많으면 조여져 독점을 막는다.
5. 상한 때문에 표본이 모자라면 `sampling.shortfall` 로 보고한다. 분모 최소치(3)에 못 미칠 때만
   상한을 푼다.

배분 결과는 `plan.json` / `result.json` 의 `sampling.by_assertion_class` 와
`sampling.max_single_operator_share_pct` 에 기록된다.

## 대상 선정 — 컨트롤러 하나만 보면 게이트가 비껴간다

실측 2건이 같은 원인이었다.

- petclinic: 대상을 `OwnerRestController.java` 하나로 좁혀, 최고위험 연산자로 정의해 둔
  `RETURN_TRUE`(JWT `validateToken` → `true`)를 **한 번도 적용하지 않았다**. 1라운드에서
  지적된 인증 우회 결함이 그대로 생존했다.
- diary: 1라운드 보안 회귀(IV/DEK)가 살아 있던 `EnvelopeCryptoService` 에 뮤턴트가 0건이었다.

컨트롤러는 요청 경로에서 **가장 얇은 층**이다. 대부분 위임 + 상태코드 매핑이라 `RETURN_NULL` 류
저변별력 뮤턴트만 나오고, 정작 사고가 나는 인증·암호·도메인 로직에는 뮤턴트가 도달하지 않는다.

`cli.py targets` 가 아래 규칙으로 대상을 정리한다.

| 티어 | 대상 | 근거 출처 | 기본 연산자 |
|---|---|---|---|
| **T0-auth** (필수) | 인증/인가 경계 | `inspect-auth` 의 인터셉터·필터, 인증 계열 클래스명 | `RETURN_TRUE`, `RETURN_FALSE`, `CONDITION_FALSE`, `NEGATE_CONDITIONAL`, `REMOVE_ANNOTATION` |
| **T0-crypto** (필수) | 암호/기밀 처리 | `dependency-map` 의 암복호화 패턴, 암호 계열 클래스명 | `REMOVE_CALL`, `REMOVE_CALL_ASSIGN`, `LITERAL`, `RETURN_NULL`, `BOUNDARY`, `SWAP_ARGS` |
| **T1-service** (권장) | 요청 경로의 도메인 서비스 | `dependency-map` 의존성 트리 | `REMOVE_CALL`, `REMOVE_CALL_ASSIGN`, `REMOVE_ANNOTATION`, `SWITCH_COLLAPSE`, `CONDITION_FALSE`, `BOUNDARY`, `MATH` |
| **T2-controller** | 요청 진입점 | `--controller-file` | `CONDITION_FALSE`, `NEGATE_CONDITIONAL`, `RETURN_NULL`, `REMOVE_ANNOTATION` |

**T0 는 필수다.** 요청 경로에 인증/암호 클래스가 있는데 게이트를 돌리지 않으면, 인증 우회·키
하드코딩 결함이 "뮤테이션 100%" 아래에서 그대로 생존한다. `targets` 산출물의 T0 항목마다
`run` 을 한 번씩 돌린 뒤에야 이 게이트를 통과했다고 말할 수 있다.

## `--test-cmd` 범위 — kill의 귀속 (A2)

petclinic 실측: 뮤테이션을 **기존 테스트가 포함된** test-cmd 로 돌리고 "9 KILLED"를 신규 23건의
성과로 보고했다. 잔존 surefire 리포트가 반증했다 — 마지막 뮤턴트 실행 시 신규 스위트는
`tests=23 failures=0`(전원 GREEN)이었고, 죽인 주체는 기존 테스트였다. 분모 9 중 8이 신규
테스트가 한 줄도 실행하지 않는 메서드의 뮤턴트였다.

- `--test-cmd` 는 **이번에 검증하려는 스위트만** 고르도록 좁혀라: `-Dtest=OrderApiBlackBoxIT`,
  `--tests '*OrderApiBlackBoxIT'`, `-Dit.test=...`.
- 선택 플래그가 없으면 게이트가 `test_scope: unrestricted` 로 판정하고 콘솔·산출물에 경고를
  남긴다. 그 결과의 KILLED 는 신규 테스트의 성과로 귀속할 수 없다.
- `--test-cmd` 를 포함한 모든 실행 커맨드는 `result.json` 의 `commands` 와 마크다운 리포트의
  "실행 조건" 표에 **필수 기록**된다. 기록이 없으면 사후 감사가 불가능하다.
- JUnit XML 리포트를 찾으면 뮤턴트별로 **어떤 테스트가 죽였는지**(`kill_evidence.failing_tests`)
  를 남긴다. 리포트에 실패한 테스트가 하나도 없는데 종료코드만 비영이면 컴파일·인프라 실패로
  보고 `ERROR` 로 분류한다(KILLED 오판 방지).

## 판정 기준

- **샘플 뮤테이션 스코어 = KILLED / (KILLED + SURVIVED)**. 아래는 분모에서 제외되며, **제외된
  뮤턴트는 전부 사유와 함께** `excluded_from_denominator` 에 남는다.
  - `INVALID` — 컴파일 실패 (타입이 안 맞는 뮤턴트)
  - `ERROR` — 기동 실패·상태 초기화 실패·타임아웃. **최소 1회 재시도**(`--error-retries`) 후에도
    실패한 경우만이며, 실패 로그는 `logs/` 에 보존된다.
  - `NOT_RUN` — 계획에 있었으나 실행되지 않음 (루프 중단, `--max-mutants` 절삭 등)
- 기본 임계값 **80%**. 추가로 **최고 위험 뮤턴트가 하나라도 생존하면 무조건 FAIL**이다.
- 분모가 3 미만이면 **판정 불가(UNDETERMINED)**.
- **`NOT_RUN` 이 하나라도 있으면 PASS 를 주지 않는다(UNDETERMINED).** 실행하지 않은 뮤턴트가
  생존했는지 아닌지를 모르기 때문이다. 사유를 확인하고 감수하겠다면 `--allow-partial`.

> **왜 이 규칙이 생겼나 (A1 실측)**: order-service 에서 `plan.json` 은 `selected_total: 8`,
> `excluded: []` 였는데 `result.json` 은 3건만 실행하고 `invalid: 0, error: 0` 이었다.
> 5건 미실행이 어디에도 기록되지 않았고, result 가 ID를 재부여(plan M02 → result M01)해 누락의
> 흔적까지 지웠다. 분모가 조용히 8 → 3 으로 줄어 "100%"가 산출됐다.
> 지금은 (1) 미실행 뮤턴트가 사유와 함께 `NOT_RUN` 으로 남고, (2) plan 의 ID와 `fingerprint` 가
> result 에 그대로 보존되며, (3) `denominator_note` 와 `plan_coverage` 로 분모 축소가 명시되고,
> (4) `run` 이 실제로 사용한 plan 을 항상 산출물로 남긴다.

| exit code | 의미 | 파이프라인 처리 |
|---|---|---|
| `0` | PASS | 다음 단계로 진행 |
| `1` | FAIL — 단언 보강 필요 | SURVIVED 뮤턴트별 힌트를 보고 테스트 추가 후 재실행 |
| `2` | 실행 불가 (베이스라인 RED, 표본 부족, 미실행 뮤턴트, 복원 실패) | **블로킹이 아닌 경고**로 처리하되 원인을 보고 |

> ⚠️ **이 숫자는 전수 mutation score가 아니다.** 고위험 뮤턴트로 의도적으로 편향된 표본의
> 검출률이다. 다른 도구·프로젝트의 mutation score와 절대값 비교를 하지 말 것.
> "고의로 어렵게 고른 N개 중 몇 개를 잡았는가"로만 읽어야 한다.
> 그리고 `uncovered_operators` 에 있는 결함 유형은 **아예 시도되지 않았다** — 100%는 그 유형에
> 대해 아무 정보도 주지 않는다.

## 안전 계약 — 프로덕션 소스 임시 변경

이 게이트는 소스를 **가역적으로, 실행 중에만** 변형한다. `run-tests` 스킬의 "소스코드 수정 금지"는
**영구적 수정 금지**를 뜻하며, 아래 계약을 지키는 임시 변형은 예외로 허용된다.

1. 변형 전 원본을 `.bbtg/artifacts/mutation/.backup/` 에 **파일 경로 해시를 붙여** 백업한다(동시 실행 충돌 방지).
2. 대상 파일별 **배타 잠금**(`.lock`)으로 두 run이 같은 파일을 동시에 변형하는 것을 막는다.
3. 복원은 `try/finally` + `SIGINT`/`SIGTERM` 핸들러 + `atexit` 3중 경로에서 수행하며, 항상
   **백업 파일에서** 복원한다(`git checkout` 금지 — 미커밋 변경을 덮어쓴다).
4. 복원 후 sha256을 재검증하고 불일치 시 종료 코드 2와 함께 경고한다.
5. 뮤턴트 주입 직전 파일 해시를 재확인한다(IDE 포매터 등 외부 변경 감지 시 중단).
6. 시작 시 대상 파일이 git clean인지 확인한다. git 저장소가 아니면 **경고만 하고 진행**한다.
7. 루프 종료 후 원본 소스로 **재빌드·재기동**하여 SUT에 뮤턴트 바이트코드가 남지 않게 한다.
8. 크래시 후에는 `cli.py restore` 로 언제든 복원한다(단, `.class`와 SUT는 재빌드·재기동 필요).

## SUT에 뮤턴트를 반영하는 방법 (`--restart-cmd` 레시피)

**핵심 제약**: fat/executable JAR(`java -jar app.jar`)로 기동하는 컨테이너에는 `docker cp`로
낱개 `.class`를 넣어도 classpath에 없어 반영되지 않는다. 아래 중 하나를 써야 한다.

### 레시피 A — exploded classpath (권장, 검증됨)

컨테이너를 `java -cp /app/classes ...` 로 기동하도록 두고, 클래스 **디렉토리 전체**를 복사한다.
디렉토리째 복사해야 내부/익명 클래스(`Target$1.class`, `Target$Inner.class`)까지 함께 갱신된다.

```bash
#!/bin/bash
set -euo pipefail
P=bbtg-mutation
CID=$(docker compose -p "$P" ps -q app)
docker cp ./target/classes/. "$CID":/app/classes     # 디렉토리째 (내부 클래스 포함)
docker compose -p "$P" restart app > /dev/null
for i in $(seq 1 60); do
  curl -sf http://localhost:8080/health > /dev/null && exit 0
  sleep 0.5
done
echo "health check failed"; docker compose -p "$P" logs --tail 30 app; exit 1
```

### 레시피 B — fat JAR 엔트리 패치

```bash
jar --update --file build/libs/app.jar -C build/classes/java/main com/example/...
docker cp build/libs/app.jar "$CID":/app/app.jar
docker compose -p bbtg-mutation restart app
```

### 레시피 C — 전체 이미지 재빌드 (폴백)

증분 컴파일이 안전하지 않은 프로젝트(Lombok/MapStruct/QueryDSL 등 애노테이션 프로세서,
생성 소스 의존)는 `--build-cmd` 를 프로젝트 표준 빌드로 두고 이미지를 재빌드한다.
뮤턴트당 비용이 크게 늘어나므로 `--max-mutants` 를 줄여라.

## 상태 오염 방지

뮤턴트 루프는 같은 인프라(DB, WireMock)를 N회 재사용한다. `run-tests` 스킬이 이미 경고한
**WireMock request journal 누적**과 **테스트 데이터 ID 충돌**이 그대로 재현되며, 이 경우
N번째 뮤턴트의 판정이 뮤턴트가 아니라 잔여 상태 때문에 뒤집힌다. `--reset-state-cmd` 로 막아라.

```bash
--reset-state-cmd 'curl -s -X DELETE http://localhost:9090/__admin/requests'
```

## 산출물

| 경로 | 내용 |
|---|---|
| `.bbtg/artifacts/mutation/{Class}_{method}.plan.json` | 뮤턴트 계획 + `operator_coverage` / `uncovered_operators` / `sampling` |
| `.bbtg/artifacts/mutation/{Class}_{method}.result.json` | 실행 결과 + 스코어 + `commands` / `baseline` / `plan_coverage` / `excluded_from_denominator` |
| `.bbtg/artifacts/mutation/{Class}_{method}.md` | 실행 조건, 베이스라인, 미커버 연산자, 제외 뮤턴트, SURVIVED 보강 힌트 |
| `.bbtg/artifacts/mutation/{Class}.targets.json` | `targets` 서브커맨드의 티어별 대상 목록 |
| `.bbtg/artifacts/mutation/baseline/{Class}_{method}/` | **게이트 시작 시점의 GREEN 리포트 사본** |
| `.bbtg/artifacts/mutation/logs/{Class}_{method}/` | INVALID·ERROR 뮤턴트의 실행 로그 (시도별) |

`run` 은 **실제로 실행한 plan 을 항상** `plan.json` 으로 남긴다. 따로 돌린 `plan` 의 산출물이
남아 있어도 `result.json` 과 짝이 맞지 않는 일이 없다. 두 산출물의 뮤턴트는 `id` 와
`fingerprint`(연산자+바이트범위+치환문의 해시) 양쪽으로 대조할 수 있다.

`baseline/` 보존은 A9 대응이다 — 뮤턴트 루프는 같은 리포트 경로를 N회 덮어쓰므로, 보존하지
않으면 저장소에 남는 유일한 실행 기록이 **마지막 뮤턴트의 RED 리포트**가 되어 "시작 시점에
GREEN 이었다"는 증거가 사라진다(order-service 실측).

## 출력 예시

```
[1/8] M01 REMOVE_CALL (L61)
       호출문 삭제: writeAudit(phone, fulfillment)
       ❌ SURVIVED — 스위트 GREEN — 결함이 검출되지 않음 (3초, 시도 1회)
...
========================================================================
  Mutation Gate Result — OrderApi.handleCreate
========================================================================
  샘플 뮤테이션 스코어: 12.5%  (임계값 80%)  ❌ FAIL
  KILLED 1  SURVIVED 7  INVALID 0  ERROR 0  NOT_RUN 0  (분모 8 / 계획 8)
  test-cmd: ./mvnw -q test -Dtest=OrderApiBlackBoxIT
  ⛔ 최고 위험 뮤턴트 생존: M01, M02, M03 — 비율과 무관하게 FAIL
  ⚠️  후보 0건 연산자 3종 — 이 결함 유형은 검증되지 않았습니다: RETURN_TRUE, BOUNDARY, MATH
  ────────────────────────────────────────────────────────────────────
  살아남은 뮤턴트 — 다음 단언이 누락되어 있습니다:
   ❌ M01 REMOVE_CALL (L61) 호출문 삭제: writeAudit(phone, fulfillment)
      → 이 호출의 부수효과(DB 행 변화, 외부 요청, 이벤트 발행)를 단언하는 테스트가 없다.
        WireMock verify() 또는 DB 조회 단언을 추가하라.
```

미실행 뮤턴트가 생긴 경우:

```
  KILLED 3  SURVIVED 0  INVALID 0  ERROR 3  NOT_RUN 5  (분모 3 / 계획 8)
  ⛔ 미실행 뮤턴트 5건 — 분모가 8 → 3 으로 축소되었습니다.
     · M04 REMOVE_CALL (L72) — SUT 기동 실패 3회 연속 — 환경 문제로 루프 중단
  판정 불가: 계획된 뮤턴트 8개 중 5개가 실행되지 않았습니다 (미판정). …
  ⛔ 최고 위험 뮤턴트 6건이 판정되지 않았습니다: M01(ERROR), M04(NOT_RUN), …
```

## 자체 검증

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/selftest.py
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/selftest.py --no-docker   # Docker 케이스 생략
```

JDK 내장 HTTP 서버로 **실제 별도 프로세스 SUT**를 띄우고 out-of-process 테스트로 게이트를
검증한다(Maven·DB 불필요). 검증 항목:

- 약한 스위트에서 `REMOVE_CALL` SURVIVED ↔ 강한 스위트에서 KILLED
- 루프 중간 **SIGTERM** 에도 소스가 바이트 단위 복원되고 SUT가 원본 클래스로 재빌드됨
- 크래시 후 `restore` 복원, 복원 실패 시 비영 종료 + 잠금 유지
- stale `--plan` 거부, 미존재 메서드에 대한 명시적 실패
- **Docker 레시피 A** 로 컨테이너 SUT에 뮤턴트가 실제 반영되는지 (Docker 없으면 자동 skip,
  compose project `bbtg-q2-selftest`, 종료 시 `down -v --remove-orphans` + 잔존 0 확인)

라운드2 감사 결함(A1~A7) 재현 케이스:

| 케이스 | 검증 내용 |
|---|---|
| AC-17 (A1) | 루프 중단 시 나머지 뮤턴트가 `NOT_RUN` + 사유로 남고, `denominator_note` / `plan_coverage` 로 분모 축소가 표기되며 PASS 가 나오지 않는다 |
| AC-18 (A1) | `result.json` 이 `plan.json` 의 ID와 `fingerprint` 를 재부여 없이 보존한다 |
| AC-19 (A2) | `--test-cmd`·`--build-cmd`·`--restart-cmd` 와 test-cmd 범위 판정이 산출물·마크다운에 기록되고, ERROR 로그가 보존된다 |
| AC-20 (A1) | `--max-mutants` 로 잘린 뮤턴트도 사유와 함께 `NOT_RUN` 으로 남는다 |
| AC-21 (A3/A9) | KILLED 판정에 실패 테스트명이 근거로 기록되고, 베이스라인 GREEN 리포트가 별도 경로에 보존된다 |
| AC-22 (A3) | 리포트에 실패한 테스트가 없는 RED 는 `ERROR` 로 분류된다 (KILLED 오판 방지) |
| AC-23 (A6) | 후보를 못 만든 연산자가 사유와 함께 `uncovered_operators` 로 보고된다 |
| AC-24 (A5) | `@Transactional`/`@Valid` 제거, `repo.save(x)` 대입문 호출 제거, `SWAP_STATEMENTS`/`LITERAL`/`SWAP_ARGS`/`BOUNDARY` 후보가 실제 Java 코드에서 생성된다 |
| AC-25 (A8) | `RETURN_NULL` 후보가 압도적인 클래스에서도 최다 연산자 점유율이 40% 이하이고, 부수효과 단언 뮤턴트가 표본에 포함된다 |
| AC-26 (A7) | inspect-auth 인터셉터가 T0-auth, dependency-map 암복호화 클래스가 T0-crypto 로 선정되고 컨트롤러는 T2 에 머문다 |

## 연계 스킬

```
dependency-map / inspect-auth 산출물
        ↓
run-tests Phase 2 (커버리지 PASS)
        ↓
[이 스킬] targets → 티어별 run (T0 필수) → SURVIVED 뮤턴트 기반 단언 보강 → 재실행
```

`assess-coverage` 가 **TAUTOLOGY 경고**(분기 0개 + 100%)를 출력하면 이 게이트는 선택이 아니라
필수다. 그 메서드에서 커버리지는 테스트 충분성에 대해 아무 정보도 주지 않는다.
