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
| 생성 가능한 연산자 | 9종 전부 | `REMOVE_CALL`, `RETURN_TRUE`, `RETURN_FALSE`, `NEGATE_CONDITIONAL` 4종 |
| 감사 사례 대응 | 4종 모두 | `SWITCH_COLLAPSE`(switch 삭제), `CONDITION_FALSE`(가드 무력화) **생성 불가** |
| `selftest.py` 결과 | 33/33 (Docker 포함) | 28/28 — 단, 축소된 기준으로만 검증 |
| 실제 게이트 판정 | PASS/FAIL 판정 | 유효 뮤턴트가 3개 미만이 되기 쉬워 **UNDETERMINED(exit 2)로 퇴화** |

폴백 사용 시 `plan`/`run` 출력과 산출물의 `engine` 필드에 `regex-fallback` 이 표시된다.
그 상태의 결과는 "게이트를 통과했다"가 아니라 "게이트를 제대로 돌리지 못했다"로 읽어야 한다.

정규식 폴백은 **줄 시작에 오는 호출문만** 매칭한다(수식·비수식 호출 모두 지원). 한 줄에 여러
문장이 있거나 여러 줄에 걸친 호출은 놓친다.

## 전제 조건

- `tree_sitter_java` 설치 (위 표 참조)
- `run-tests` 스킬의 커버리지 게이트가 **먼저** 통과한 상태 (실행조차 안 된 코드의 뮤턴트는 당연히 살아남는다)
- 블랙박스 스위트가 **GREEN** 상태 (RED면 모든 뮤턴트가 KILLED로 오분류된다 — 게이트가 자동으로 막는다)
- SUT를 재빌드·재기동하는 커맨드를 알고 있을 것

## 사용법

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
  --threshold 80
```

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
| `--skip-baseline` | ❌ | 베이스라인 확인 생략 (비권장) |
| `--allow-dirty` | ❌ | 대상 파일이 git dirty여도 진행 |
| `--allow-high-risk-survivors` | ❌ | 최고 위험 뮤턴트 생존을 비율 판정에만 반영 (비권장) |

## 뮤테이션 연산자

| 연산자 | 변형 | 가중치 | 대응 감사 사례 |
|---|---|---|---|
| `REMOVE_CALL` | 반환값 미사용 호출문 삭제 | 10 | Kafka 이벤트 발행 / SMS 발송 제거 |
| `RETURN_TRUE` | boolean 반환을 `true`로 고정 | 9 | `validateToken()` → `return true` (인증 우회) |
| `SWITCH_COLLAPSE` | 문장 위치 `switch` 전체 삭제 | 9 | 재고 이행모드 switch 삭제 |
| `CONDITION_FALSE` | `if` 조건을 `false`로 고정 | 8 | 유효성 검증 가드 무력화 |
| `NEGATE_CONDITIONAL` | 비교 연산자 반전 | 7 | 분기 검증 부실 |
| `REMOVE_SWITCH_CASE` | `case` 본문을 `break;`로 치환 | 7 | 분기별 동작 미검증 |
| `RETURN_FALSE` | boolean 반환을 `false`로 고정 | 6 | 인가 always-deny |
| `RETURN_NULL` | 참조형 반환을 `null`로 고정 | 4 | 응답 본문 미검증 |
| `MATH` | 산술 연산자 치환 | 3 | 금액·수량 계산 미검증 |

가중치 9 이상은 **최고 위험**이다. 하나라도 생존하면 스코어와 무관하게 게이트가 FAIL한다.

## 판정 기준

- **샘플 뮤테이션 스코어 = KILLED / (KILLED + SURVIVED)**. INVALID(컴파일 실패)·ERROR(기동 실패,
  타임아웃, 상태 초기화 실패)는 분모에서 제외한다.
- 기본 임계값 **80%**. 추가로 **최고 위험 뮤턴트가 하나라도 생존하면 무조건 FAIL**이다.
- 분모가 3 미만이면 **판정 불가(UNDETERMINED)** — 게이트 신호로 쓰기에 표본이 너무 작다.

| exit code | 의미 | 파이프라인 처리 |
|---|---|---|
| `0` | PASS | 다음 단계로 진행 |
| `1` | FAIL — 단언 보강 필요 | SURVIVED 뮤턴트별 힌트를 보고 테스트 추가 후 재실행 |
| `2` | 실행 불가 (베이스라인 RED, 표본 부족, 복원 실패) | **블로킹이 아닌 경고**로 처리하되 원인을 보고 |

> ⚠️ **이 숫자는 전수 mutation score가 아니다.** 고위험 뮤턴트로 의도적으로 편향된 표본의
> 검출률이다. 다른 도구·프로젝트의 mutation score와 절대값 비교를 하지 말 것.
> "고의로 어렵게 고른 N개 중 몇 개를 잡았는가"로만 읽어야 한다.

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

- `.bbtg/artifacts/mutation/{Class}_{method}.plan.json` — 뮤턴트 계획
- `.bbtg/artifacts/mutation/{Class}_{method}.result.json` — 실행 결과 + 스코어
- `.bbtg/artifacts/mutation/{Class}_{method}.md` — SURVIVED 뮤턴트별 "무엇을 단언해야 하는가"

## 출력 예시

```
[1/8] M01 REMOVE_CALL (L61)
       호출문 삭제: writeAudit(phone, fulfillment)
       ❌ SURVIVED — 스위트 GREEN — 결함이 검출되지 않음 (3초)
...
========================================================================
  Mutation Gate Result — OrderApi.handleCreate
========================================================================
  샘플 뮤테이션 스코어: 12.5%  (임계값 80%)  ❌ FAIL
  KILLED 1  SURVIVED 7  INVALID 0  ERROR 0  (분모 8)
  ⛔ 최고 위험 뮤턴트 생존: M01, M02, M03 — 비율과 무관하게 FAIL
  ────────────────────────────────────────────────────────────────────
  살아남은 뮤턴트 — 다음 단언이 누락되어 있습니다:
   ❌ M01 REMOVE_CALL (L61) 호출문 삭제: writeAudit(phone, fulfillment)
      → 이 호출의 부수효과(DB 행 변화, 외부 요청, 이벤트 발행)를 단언하는 테스트가 없다.
        WireMock verify() 또는 DB 조회 단언을 추가하라.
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

## 연계 스킬

```
run-tests Phase 2 (커버리지 PASS) → [이 스킬] → SURVIVED 뮤턴트 기반 단언 보강 → 재실행
```

`assess-coverage` 가 **TAUTOLOGY 경고**(분기 0개 + 100%)를 출력하면 이 게이트는 선택이 아니라
필수다. 그 메서드에서 커버리지는 테스트 충분성에 대해 아무 정보도 주지 않는다.
