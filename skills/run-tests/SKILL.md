---
name: run-tests
description: Use when the user asks to run generated black-box tests and measure coverage — e.g. "생성된 테스트를 실행하고 커버리지를 측정해줘", "run the black-box tests". Starts the Docker test environment (app + DB + WireMock + JaCoCo agent), executes tests, and drives the coverage-augmentation loop until statement coverage reaches 70%+.
---

# Test Execution & Coverage-Driven Augmentation

> 테스트 클래스명이 `*BatchBlackBoxTest`/`*RunBlackBoxTest`인 배치 테스트는 이 스킬의 Phase 1 대신 `run-batch-job` 스킬로 실행한다 (Phase 2~5는 `generate-batch-tests/SKILL.md` §B6 이 참조).

이 스킬은 `generate-tests` 스킬의 Step 5(정적 검증) 이후, 테스트 실행과 커버리지 기반 테스트 보강 루프를 정의합니다.
`generate-tests` 스킬의 Step 6에 해당하며, JaCoCo 서버 사이드 커버리지 측정을 통해 구문 커버리지 70% 이상을 보장합니다.

---

## 🎯 목표

- 생성된 테스트가 실제로 GREEN인지 확인
- 대상 API의 Controller → Service 경로에 대해 구문(instruction) 커버리지 70% 이상 달성
- 부족 시 커버리지 리포트를 분석하여 누락된 분기를 식별하고 테스트를 추가
- 커버리지 통과 후 **뮤테이션 충분성 게이트**(Phase 4)로 "코드를 망가뜨리면 테스트가 실제로 실패하는가"를 검증
- 테스트는 `@Execution(CONCURRENT)` 병렬 실행에서도 안정적으로 GREEN이어야 함

---

## 📋 전제 조건

- `generate-tests` 스킬 Step 0~5가 완료되어 테스트 코드, SQL 파일, WireMock JSON이 생성된 상태
- `server-coverage` 스킬과 `assess-coverage` 스킬이 사용 가능한 상태
- Java 서버가 기동 가능한 상태 (기동 커맨드를 알고 있어야 함)

---

## ⚠️ 재실행 루프 시 WireMock request journal 정리

수정-재실행 루프에서는 app 컨테이너만 재시작되고 **WireMock 컨테이너는 유지**되므로, request journal이 누적되어 `verify(count, ...)` 검증이 이전 실행의 요청까지 세어 실패할 수 있다. 재실행 전(또는 테스트 `@BeforeAll`/`@AfterAll`에서) journal을 정리하라:

```bash
# 전체 journal 초기화 (단일 클래스 재실행 시 간단)
curl -s -X DELETE http://localhost:9090/__admin/requests

# 또는 tid(격리 식별자) 범위만 제거 (병렬/다중 클래스 환경)
curl -s -X POST http://localhost:9090/__admin/requests/remove \
  -d '{"headers": {"baggage": {"contains": "tid=<TID_PREFIX>"}}}'
```

## 🔄 실행 루프 (Step 6 대체)

### Phase 1: 테스트 실행 + 커버리지 측정

`server-coverage` 스킬의 `--docker-compose` 모드를 사용하여 Docker 앱 서버 기동(JaCoCo agent 포함) → 테스트 실행 → 앱 컨테이너 종료 → 리포트 생성을 한 번에 수행합니다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . \
  --docker-compose docker/docker-compose.yml \
  --project-name <compose-project-name> \
  --test-classes "<TestClassName>" \
  --test-task <BLACKBOX_TASK> \
  --base-package <BASE_PACKAGE> \
  --server-url http://localhost:8080 \
  --db-url "jdbc:mysql://localhost:13306/DEMO" \
  --db-user demo \
  --db-password demo1234 \
  --wiremock-url http://localhost:9090
```

`--server-url`은 **컨텍스트 경로를 제외한 순수 host**다 — `prepare-test-env` 산출물의
`server.url`에서 컨텍스트 경로를 뗀 값을 넘긴다 (그대로 넘기면 경로가 이중 결합된다).

**⚠️ `--test-task`를 반드시 확인한다 (공허한 green 방지, D4)**:
`<BLACKBOX_TASK>`는 `scan-test-assets` 산출물(`.bbtg/artifacts/test-assets/scan.json`)의
`conventions.blackbox.task_id`다 (예: `gradle:blackboxTest`, `maven:test@blackbox`).
산출물이 있으면 스킬이 자동으로 이 값을 쓰므로 인자를 생략해도 되지만, 산출물이 없거나
다른 태스크를 쓰려면 명시한다. **기본 `test` 태스크가 `excludeTags 'blackbox'`인 프로젝트에서
태스크를 지정하지 않으면 0건 선택 후 green이 된다.** 스킬은 이 조합을 사전에 탐지해 실패시킨다.

**브로커(Kafka/MQ)를 쓰는 프로젝트**: `--kafka-bootstrap` / `--broker-url` / `--broker-prop KEY=VALUE`로
접속 정보를 테스트 JVM에 시스템 프로퍼티로 넘긴다 (`prepare-test-env` 산출물의 `brokers[]` 참조).

**Docker Compose 모드 동작 방식**:

1. `docker compose -f docker/docker-compose.yml up -d --build app` — app 서비스를 빌드 후 기동 (인프라 서비스는 이미 실행 중이면 유지)
2. `docker-compose.yml`의 app 서비스에 `JAVA_TOOL_OPTIONS` 환경변수로 JaCoCo agent가 자동 설정됨
3. health check로 서버 준비 대기
4. 로컬에서 테스트 실행 — 태스크는 `--test-task`/`--test-cmd`/scan-test-assets 순으로 결정된다 (Gradle → `./gradlew <task> --tests`, Maven → `mvn <task> [-P<profile>] -Dtest=`). 시스템 프로퍼티로 서버/DB/WireMock/브로커 URL 전달. **실행 건수가 0이면 green으로 보지 않고 실패로 보고한다.**
5. `docker compose stop app` — app 컨테이너 종료 (SIGTERM → JVM shutdown hook → exec 파일 생성)
6. `docker/jacoco-output/server-coverage.exec` → `target/server/`로 복사
7. JaCoCo CLI로 리포트 생성 — 경로는 빌드 시스템에 따라 다르다:
   - Gradle: `build/reports/server-coverage/server-coverage.xml`, `build/reports/server-coverage/index.html`
   - Maven: `target/site/server-coverage/server-coverage.xml`, `target/site/server-coverage/index.html`

**전제 조건**:
- `docker/docker-compose.yml`에 app, DB, wiremock 등 서비스가 정의되어 있어야 함
- app 서비스에 JaCoCo agent JAR 볼륨 마운트 (`docker/jacoco-agent/jacocoagent.jar` → `/jacoco/`)
- app 서비스에 exec 파일 출력 볼륨 마운트 (`docker/jacoco-output/` → `/jacoco-output/`)
- 외부 라이브러리 설정 파일이 필요한 경우 해당 경로에 볼륨 마운트 (`docker/conf-override/` → 서버가 참조하는 경로)
- HTTPS 전용 외부 연동이 있으면 WireMock HTTPS 포트 활성화 + 설정 파일 URL 변경 + TLS 검증 비활성화 확인
- 인프라 서비스(DB, wiremock 등)가 먼저 healthy 상태여야 함

결과 확인:
- **GREEN** → Phase 2로 진행
- **RED** → 에러 로그 분석 → 테스트 코드 또는 SQL 수정 → 재실행 (**최대 3회 반복**. 3회 후에도 RED인 경우 에러 로그와 시도한 수정 내역을 사용자에게 보고)

### Phase 2: 커버리지 판정

`assess-coverage` 스킬로 타겟 클래스의 INSTRUCTION 커버리지를 판정합니다.

**`--dependency-map` 옵션 (권장)**: dependency-map 산출물을 지정하면, 해당 엔드포인트가 실제로 호출하는 메서드만으로 커버리지를 측정합니다. 공유 Service 클래스(여러 엔드포인트가 사용하는 클래스)에서 다른 엔드포인트 전용 메서드가 커버리지를 끌어내리는 문제를 해결합니다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "ControllerName,ServiceName1,ServiceName2" \
  --dependency-map ".bbtg/artifacts/dependency-map/{ControllerName}.md"
```

`--dependency-map`를 지정하면:
- 산출물에서 `[DI] ClassName.methodName`, `[Interceptor] → ClassName.methodName` 패턴을 자동 파싱
- 각 클래스별로 해당 엔드포인트가 호출하는 메서드만의 INSTRUCTION 커버리지를 합산
- 산출물에 등록되지 않은 클래스는 기존처럼 클래스 전체 커버리지로 측정

**판정 대상 클래스**:
- 대상 Controller 클래스
- 해당 Controller가 호출하는 Service 클래스

**판정 기준**:
- 각 대상 클래스의 INSTRUCTION 커버리지 ≥ 70% → **PASS**
- 하나라도 70% 미만 → **FAIL** → Phase 3로 진행

**출력 예시** (`--dependency-map` 사용 시):
```
  📋 dependency-map 메서드 필터:
     SampleListController: sampleList
     OpenApiService: getCampaignList
     PartnerService: getPartnerSeq

============================================================
  Coverage Analysis
============================================================
  산출 범위: 메서드 필터 적용 (엔드포인트가 호출하는 메서드만 합산)
  판정 지표: INSTRUCTION (threshold: 70%) — BRANCH는 참고 병기
  ──────────────────────────────────────────────────────
  SampleListController        997/1540  64.7%       12/40  30.0%  ❌ FAIL
  OpenApiService                 12/12 100.0%    분기 없음      -  ✅ PASS
      ↳ 대상 메서드: getCampaignList

  📋 보고용 요약 (metric type 명시 — 이 문장을 그대로 옮겨 적을 것)
  ──────────────────────────────────────────────────────
   • SampleListController 클래스 전체: INSTRUCTION 997/1540 (64.7%) | BRANCH 12/40 (30.0%) | LINE ... | METHOD ...

  Overall: 2/3 PASS, 1/3 FAIL
============================================================
```

**보고 규칙 (필수)**:
- 수치를 옮겨 적을 때는 **metric type을 반드시 명시**한다 (`create() INSTRUCTION 81.9%`).
  라벨 없이 "메서드 81.9%"라고만 적어 실제 METHOD 카운터(42.9%)와 혼동된 오보가 있었다.
- **클래스 BRANCH를 빠뜨리지 않는다.** `0/6`은 "분기 없음"이 아니라 "분기 6개 중 0개 실행"이다.
- 위 `📋 보고용 요약` 줄을 그대로 복사하면 두 규칙이 자동으로 지켜진다.

### Phase 3: 커버리지 부족 시 테스트 보강

커버리지가 70% 미만인 클래스에 대해 다음을 수행합니다:

1. **미커버 라인 분석**: `assess-coverage` 스킬의 `--uncovered` 옵션으로 미커버 라인 추출
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
     --classes "ControllerName,ServiceName1,ServiceName2" \
     --dependency-map ".bbtg/artifacts/dependency-map/{ControllerName}.md" \
     --uncovered
   ```
2. **미커버 분기 식별**: 출력된 NC(not covered)/PC(partially covered) 라인에서 조건 분기 파악
   - 예외 처리 분기 (catch, throw)
   - 조건문 분기 (if/else, switch)
   - 유효성 검증 분기
2-B. **미커버 3분류 (생략 금지)**: `--uncovered` 출력의 `🧭 미커버 분류 슬롯`을 채운다.
   각 미커버 지점을 **`OUT_OF_SCOPE`(범위 밖) / `UNREACHABLE`(도달 불가) /
   `MISSING_TEST`(도달 가능하나 미작성)** 중 하나로 분류하고 근거를 적는다.
   `MISSING_TEST`가 보강 대상이다.
   ```bash
   # 채운 분류 파일을 기계 검증 (미분류·근거누락·전부 UNREACHABLE 이면 exit 1)
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
     --classes "ControllerName,ServiceName1" \
     --classification .bbtg/artifacts/coverage/uncovered.txt
   ```
   ⚠️ **"블랙박스로 도달 불가"를 기본값으로 쓰지 않는다.** 실측: 도달 가능한 `decrypt` catch를
   도달 불가로 오분류해 보강을 생략했는데, 그 7 instruction만 채우면 68.8% FAIL → 71.8% PASS로
   판정이 뒤집혔다.
3. **시나리오 매핑**: 미커버 분기를 `plan-tests` 산출물(`.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md`)의 Invalid Input/Error Path 시나리오와 매핑
4. **테스트 추가**: `generate-tests` 스킬의 규칙에 따라 테스트 메서드 추가
   - 네이밍: `invalidInput_` 또는 `errorPath_` 접두사 사용
   - 외부 연동: WireMock stub만 사용 (`generate-tests` 스킬 Step 3-C의 패턴 준수). `@MockBean`, `mockStatic`, `MockedConstruction` 등 내부 모킹 금지
   - WireMock stub은 JSON 파일로 외부화 (`src/test/resources/wiremock/{xxx}-test.json`)
   - SQL: 필요 시 setup/teardown SQL 추가
   - 기존 테스트 파일에 메서드를 추가 (새 파일 생성 X)
5. **재실행**: Phase 1로 돌아가 전체 루프 반복 (`--docker-compose` 모드로 Docker app 기동 → 테스트 → 리포트 한 번에 수행)

### Phase 4: 뮤테이션 충분성 검증 (보완 게이트)

**커버리지 게이트를 대체하지 않는다.** Phase 2가 PASS한 뒤에만 실행하는 보완 단계다.

커버리지는 "테스트가 이 코드를 실행했는가"(필요조건)만 검사한다. "코드를 망가뜨리면 테스트가
실패하는가"(충분조건)는 검사하지 않는다. 실제 감사에서 커버리지 93~100%인 코드가 이벤트 발행 제거,
`switch` 전체 삭제, `validateToken() → return true` 를 전혀 검출하지 못했다.

특히 **Phase 2에서 `TAUTOLOGY` 경고가 출력된 메서드**(분기 0개 + 100%)에서는 커버리지가 항상 참인
명제이므로 이 단계가 **필수**다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
  --file src/main/java/.../OrderService.java \
  --method createOrder \
  --max-mutants 8 \
  --build-cmd  './mvnw -q -o compile' \
  --restart-cmd './docker/mutation-restart.sh' \
  --reset-state-cmd 'curl -s -X DELETE http://localhost:9090/__admin/requests' \
  --test-cmd   './mvnw -q test -Dtest=<TestClassName> -Dtest.server.url=http://localhost:8080' \
  --threshold 80
```

`--restart-cmd` 레시피(exploded classpath / fat JAR 패치 / 이미지 재빌드)와 안전 계약은
`assess-mutation` 스킬 문서를 따른다. **`--reset-state-cmd` 로 뮤턴트마다 WireMock journal을
비우지 않으면**, 위 "재실행 루프 시 WireMock request journal 정리" 항목과 같은 이유로 N번째
뮤턴트의 판정이 뒤집힐 수 있다.

판정 처리:

| 결과 | 처리 |
|------|------|
| exit 0 (PASS) | 완료 |
| exit 1 (FAIL) | Phase 5로 진행 |
| exit 2 (UNDETERMINED) | **블로킹하지 않는다.** 사유(베이스라인 RED / 표본 부족)를 보고하고 커버리지 결과로 마무리 |

### Phase 5: 살아남은 뮤턴트 기반 단언 보강

`.bbtg/artifacts/mutation/{Class}_{method}.md` 의 SURVIVED 목록과 보강 힌트를 읽고 단언을 추가한다.
미커버 라인 보강(Phase 3)이 "테스트를 더 만드는" 작업이라면, 이 단계는 대개 **기존 테스트에 단언을
더하는** 작업이다.

| SURVIVED 연산자 | 추가해야 할 것 |
|---|---|
| `REMOVE_CALL` | 부수효과 단언 — WireMock `verify()`, DB 행 조회 단언 |
| `RETURN_TRUE` / `CONDITION_FALSE` | 가드에 걸려야 하는 입력의 `errorPath_`/`invalidInput_` 테스트 |
| `SWITCH_COLLAPSE` / `REMOVE_SWITCH_CASE` | 분기별로 **다른 결과**를 구분해 단언하는 `happyPath_` 테스트 |
| `NEGATE_CONDITIONAL` | 조건의 참/거짓 양쪽을 태우는 테스트 |
| `MATH` / `RETURN_NULL` | 응답 본문의 계산값·필드값 단언 |

보강 후 Phase 4를 재실행한다. **최대 2회 반복**하고, 그 뒤에도 SURVIVED가 남으면 각 뮤턴트가
등가(equivalent) 뮤턴트인지 판정해 `--exclude OPERATOR:line` 으로 제외하거나, 판정 근거와 함께
사용자에게 보고한다.

---

## 🔁 루프 제한

- 최대 반복 횟수: **3회**
- 3회 반복 후에도 70% 미달 시:
  - 현재 커버리지 수치를 보고
  - 미커버 영역이 테스트 불가능한 이유를 설명 (예: 외부 시스템 의존, 인프라 코드, 예외적 에러 핸들링 등)
  - 사용자에게 판단을 위임

---

## 📊 최종 보고 형식

루프 완료 후 다음 형식으로 결과를 보고합니다:

```
## 커버리지 결과

| 클래스 | 커버리지 | 상태 |
|--------|----------|------|
| XxxController | 85.2% | ✅ PASS |
| XxxService | 72.1% | ✅ PASS |

- 테스트 메서드 수: N개 (Happy Path: X, Invalid Input: Y, Error Path: Z)
- 루프 횟수: N회
- 미커버 사유: (있는 경우만)
- TAUTOLOGY 경고 대상 메서드: (있는 경우만 — 분기 0개라 커버리지가 무의미한 메서드)

## 뮤테이션 충분성 결과 (Phase 4)

| 항목 | 값 |
|------|-----|
| 샘플 뮤테이션 스코어 | 87.5% (KILLED 7 / SURVIVED 1, 분모 8) |
| 판정 | ✅ PASS (임계값 80%) |
| 최고 위험 뮤턴트 생존 | 없음 |

- 살아남은 뮤턴트와 보강 내역: (있는 경우만)
- ⚠️ 이 값은 전수 mutation score가 아니라 고위험 뮤턴트 표본의 검출률이다.
```

---

## 🚫 절대 규칙

1. **소스코드 영구 수정 금지**: `src/main/java` 하위의 프로덕션 소스코드는 절대 수정하지 않는다. 설정 파일(properties, xml 등 `src/main/resources*` 하위)은 테스트 환경 구성을 위해 수정할 수 있으나, Java 소스코드(.java)는 어떤 이유로든 수정 불가.
   - **유일한 예외**: Phase 4의 `assess-mutation` 게이트가 수행하는 **가역적·임시적** 뮤턴트 주입. 이 예외는 `assess-mutation` 스킬의 안전 계약(디스크 백업 + 배타 잠금 + 3중 복원 경로 + sha256 재검증 + 종료 시 원본 재빌드·재기동)을 **모두** 지킬 때만 허용된다. 게이트가 끝난 뒤 소스는 반드시 바이트 단위로 원본과 동일해야 한다. 그 외 목적(테스트를 통과시키기 위한 프로덕션 코드 수정 등)은 임시라도 금지.
2. **Happy Path(정상 케이스) 최소 3개**: 각 API 엔드포인트당 `happyPath_` 접두사 테스트를 최소 3개 이상 생성해야 한다. 서로 다른 입력 조합, 경계값, 또는 다른 정상 시나리오(예: 다른 캠페인, 다른 PHONE, 다른 파라미터 조합)로 구성하여 Happy Path의 다양한 경로를 검증한다.

---

## ⚠️ 주의사항

1. **서버 재기동 필수**: 테스트를 추가한 후 커버리지를 다시 측정하려면 `--docker-compose` 모드로 전체 워크플로우를 다시 실행해야 합니다 (JaCoCo exec 파일이 app 컨테이너 종료 시 생성되므로)
2. **기존 테스트 보존**: 커버리지 보강 시 기존 테스트를 수정하지 말고, 새 테스트 메서드만 추가하세요
3. **SQL 충돌 방지**: 새 테스트용 SQL 데이터는 기존 테스트 데이터와 ID가 겹치지 않도록 주의
4. **generate-tests 스킬 준수**: 테스트 추가 시 반드시 `generate-tests` 스킬의 모든 규칙(모킹 전략, 네이밍, Pre-Delivery Checklist)을 따르세요
5. **병렬 실행 안전성**: 모든 테스트 메서드는 `@Execution(CONCURRENT)` 병렬 실행에서 안정적으로 통과해야 합니다. 각 메서드는 `testId(TestInfo)`로 고유 데이터를 생성하고, try-finally에서 자기 데이터만 정리합니다. `@BeforeAll`에서 테스트 데이터를 공유하는 패턴은 사용하지 않습니다.

---

## 🔧 병렬 안전성 검증 규칙

### 병렬 실제 활성화 검증

`@Execution(CONCURRENT)`를 테스트 클래스에 선언하면 반드시 `src/test/resources/junit-platform.properties`에 아래 설정이 존재해야 합니다.

```properties
junit.jupiter.execution.parallel.enabled=true
junit.jupiter.execution.parallel.mode.default=concurrent
```

> **경고**: 두 설정 중 하나만 존재하면 "조용한 순차 실행(silent sequential)"이 되어 병렬 안전성 검증이 실제로 이루어지지 않습니다.

### 전역 단일행/시퀀스 자원 사전 시드 규칙

병렬 테스트에서 경쟁 조건(race condition)을 예방하기 위해 다음 자원은 반드시 init-db 스크립트에서 **사전 시드(pre-seed)** 해야 합니다:

- **커스텀 시퀀스 채번** (`FUN_NEXT_SEQ_VAL`, `SEQUENCES` 테이블, `getNext*Seq` 등): 사용되는 모든 `SEQ_*` 행을 사전 시드. 테스트 실행 중 lazy INSERT로 충돌 시 `Duplicate entry` 오류 발생.
- **전역 단일행 자원** (`TOKEN_ID=1` 등 고정 PK 단일 행): 사전 시드하여 테스트 간 delete/insert 경쟁 회피.

### Pre-Delivery Checklist (병렬 안전성)

- [ ] `@Execution(CONCURRENT)` 사용 시 `junit-platform.properties`에 `parallel.enabled=true` 존재
- [ ] 채번 함수/시퀀스 테이블이 사용하는 모든 `SEQ_*` 행이 init-db에 사전 시드됨
- [ ] 전역 단일행 자원이 init-db에 사전 시드됨
- [ ] 병렬 실행을 최소 2~3회 반복하여 간헐적 경쟁 실패가 없음

---

## 🐋 테스트 환경 DB 초기화 신뢰성

`down`(볼륨 삭제) 후 첫 실행(fresh DB)에서도 항상 GREEN이어야 합니다.

### 초기화 스크립트 마운트 방식

모든 DDL/시드 스크립트는 `init-db` 디렉토리에 두고 **디렉토리째 마운트**합니다. `up` 이후 `docker exec`로 시드를 주입하는 방식은 DB가 healthy로 보고되었지만 대용량 스키마 로딩이 끝나지 않은 시점에 `Table doesn't exist`로 조용히 실패할 수 있습니다. init 스크립트는 외부 접속 허용 전에 순서대로 실행되므로 타이밍과 무관하게 안전합니다.

```yaml
# docker-compose.yml 예시
volumes:
  - ./init-db:/docker-entrypoint-initdb.d:ro
```

### DB Healthcheck: TCP 기반으로 설정

MySQL은 init 스크립트를 소켓 전용 임시 서버에서 실행하므로, 소켓 기반 `mysqladmin ping -h localhost`는 init 도중에도 healthy로 오탐할 수 있습니다. **TCP(`-h 127.0.0.1`)** 로 점검하면 실서버(네트워킹 활성) 기동 이후에만 healthy가 됩니다.

```yaml
healthcheck:
  test: ["CMD", "mysqladmin", "ping", "-h", "127.0.0.1", "-u", "root", "-p$$MYSQL_ROOT_PASSWORD"]
  interval: 5s
  timeout: 5s
  retries: 10
  start_period: 30s
```

### 시드 검증 Assert

시드 적용 후 핵심 행(시퀀스/토큰 등)의 존재를 쿼리로 확인하고, 없으면 즉시 실패시켜 "조용히 삼켜진 시드 실패"를 사전 발견합니다.

### Pre-Delivery Checklist (DB 초기화)

- [ ] 모든 시드가 `init-db` 디렉토리째 마운트되어 init 시 자동 실행됨 (post-up `docker exec` 의존 금지)
- [ ] DB healthcheck가 TCP 기반(`-h 127.0.0.1`)으로 초기화 완료를 반영함
- [ ] `down`(볼륨 삭제) 직후 첫 실행에서도 그린임을 확인 (fresh DB 시나리오)
