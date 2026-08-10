# 뮤테이션 스코어 기반 충분성 게이트 설계

- 상태: **구현 완료 (샘플 뮤테이션 검증 v1)** — 이 문서와 동일 커밋에 구현이 포함되어 있다. 구현 추적표는 11절 참조.
- 대상 저장소: bbtg (Black-Box Test Generator, Claude Code 플러그인)
- 관련 스킬: `skills/assess-mutation` (신규), `skills/assess-coverage` (보강), `skills/run-tests` (파이프라인 연결)
- 검토: 3-벤더 design-doc 리뷰(Claude Sonnet / Gemini / GPT) 1라운드 반영 완료. 반영·기각 내역은 12절.

---

## 1. 문제 정의

4개 실제 프로젝트에 bbtg를 적용한 뒤 수행한 독립 감사에서, **현재의 "구문(instruction) 커버리지 70%" 게이트가 테스트 충분성을 전혀 보증하지 못한다**는 사실이 확인되었다.

| 프로젝트 | 커버리지 지표 | 주입한 결함(뮤턴트) | 테스트 결과 |
|---|---|---|---|
| graph-rag order-service | 93.1% | 재고 이행모드 `switch` 블록 **전체 삭제** | 9/9 통과 (검출 실패) |
| tainted-spring-diary | event 패키지 라인 커버리지 100% | Kafka 이벤트 **발행 제거** | 15/15 통과 (검출 실패) |
| spring-petclinic | 대상 메서드 instruction 100% | JWT `validateToken()` → `return true` | 33/33 통과 (검출 실패) |
| tainted-spring-community | `createPost` 100% | (뮤턴트 이전 문제) 분기가 0개라 happy path 1건만으로 100% 달성 | 나머지 18건이 커버리지를 전혀 올리지 못함 |

정리하면 두 가지 서로 다른 실패가 겹쳐 있다.

1. **커버리지의 원리적 한계.** 구문 커버리지는 "그 줄이 실행되었는가"만 측정하고 "그 줄의 결과가 관측·단언되었는가"는 측정하지 않는다. 부수효과(이벤트 발행, SMS 발송, 감사 로그)를 단언하지 않는 테스트는 해당 줄을 100% 커버하면서도 그 줄이 통째로 사라진 것을 감지하지 못한다.
2. **분기 0개 메서드에서의 tautology.** `createPost`처럼 조건 분기가 없는 메서드는 happy path 1건으로 instruction·line·branch 커버리지가 모두 최댓값이 된다. 이 상태에서 "70% 이상" 게이트는 항상 참인 명제(tautology)이며, 테스트를 18건 더 써도 지표가 1도 움직이지 않으므로 **보강 루프의 종료 조건으로도, 품질 신호로도 작동하지 않는다.**

즉 커버리지 게이트는 "테스트가 코드를 건드렸다"는 필요조건만 검사한다. 충분조건(=코드를 망가뜨리면 테스트가 빨개진다)을 검사하는 별도 게이트가 필요하다.

---

## 2. 목표 / 비목표

### 목표

- **G1.** "프로덕션 코드에 고의로 결함을 주입했을 때 생성된 블랙박스 테스트가 실제로 실패하는가"를 자동으로 검증하는 게이트를 제공한다.
- **G2.** 위 4개 감사 사례(부수효과 호출 제거 / 인증 우회 / switch 삭제 / 가드 무력화)를 **재현 가능한 뮤테이션 연산자로 정식화**하고, 최소한 그 사례들을 검출한다.
- **G3.** 기존 커버리지 게이트를 깨뜨리지 않고 **보완 단계로** 파이프라인에 삽입한다.
- **G4.** 분기 0개 메서드에서 커버리지가 tautology임을 사용자에게 **명시적으로 경고**하고, 그 경우 뮤테이션 검증을 필수 단계로 승격한다.
- **G5.** 실행 비용이 사람이 기다릴 수 있는 범위(엔드포인트당 수 분~수십 분)에 들어와야 한다.

### 비목표

- **N1. PIT급 전수 뮤테이션 스코어를 산출하지 않는다.** 아래 3절에서 보이듯 out-of-process 구조에서 전수 뮤테이션은 비용이 비현실적이다. 이 게이트가 내는 숫자는 **고위험 뮤턴트 표본에 대한 검출률**이며, 문헌·타 도구의 mutation score와 절대값 비교가 불가능하다.
- **N2. 프로덕션 소스를 영구히 바꾸지 않는다.** 뮤턴트 주입은 반드시 가역적이어야 하고, 정상·비정상·중단 모든 종료 경로에서 원본이 복원되어야 한다.
- **N3. 화이트박스 단위 테스트를 생성하지 않는다.** bbtg의 블랙박스 원칙(내부 모킹 금지, HTTP 경계로만 검증)은 유지한다.
- **N4. 이 게이트가 커버리지 게이트를 대체하지 않는다.** 커버리지는 여전히 "안 건드린 코드"를 찾는 값싼 필터로 남는다(5절).

---

## 3. 도구 선택: PIT는 bbtg에 부적합하다

### 3.1 PIT의 실행 모델

PIT(pitest)는 다음 전제 위에서 동작한다.

1. **동일 JVM·동일 classpath.** PIT는 테스트 대상 클래스와 테스트 코드가 같은 classpath에 있는 프로젝트를 가정하고, 자기 자신이 JUnit 러너를 구동한다.
2. **테스트 단위별 라인 커버리지 선수집.** 먼저 계측 실행으로 "어떤 테스트가 어떤 라인을 실행하는가"를 수집하고, 뮤턴트가 놓인 라인을 실행하는 테스트만 재실행한다(이것이 PIT가 빠른 유일한 이유다).
3. **minion JVM 안에서의 바이트코드 주입.** 뮤턴트는 파일로 기록되지 않는다. minion JVM의 클래스 로딩 시점에 바이트코드를 변형해 주입하고, **그 같은 JVM 안에서** 테스트를 실행한다.
4. **뮤턴트당 타임아웃.** 정상 실행 시간 기준 `base + factor × normal_time`으로 무한루프 뮤턴트를 잘라낸다. 테스트 1건이 수 초를 넘기는 것을 전제하지 않는다.

### 3.2 bbtg 구조와의 충돌

bbtg가 생성하는 테스트는 out-of-process 블랙박스다.

```
[로컬 테스트 JVM]                       [Docker SUT JVM]
 RestAssured 테스트  ── HTTP ──────────▶  Spring Boot 앱 (+ JaCoCo agent)
 (com.example.* 프로덕션 클래스를          ├─ MySQL 컨테이너
  로드하지 않는다)                          └─ WireMock 컨테이너
```

전제 1·3이 정면으로 깨진다. 프로덕션 클래스는 **테스트 JVM이 아니라 SUT JVM에서 로드**되므로:

- 로컬에서 PIT를 그대로 돌리면 minion JVM 안에서 변형된 클래스는 아무도 사용하지 않는다. HTTP 요청은 변형되지 않은 SUT로 나가고, 테스트는 전부 통과한다. 결과적으로 모든 뮤턴트가 `NO_COVERAGE`(테스트 JVM에서 해당 라인을 실행한 테스트가 없으므로 PIT가 붙이는 라벨)로 분류된다. `SURVIVED`와 라벨은 다르지만 "KILLED가 아니다"라는 점은 같고, **지표는 0%로 고정되어 아무 정보를 주지 않는다.**
- 전제 2도 깨진다. PIT의 커버리지 수집기는 테스트 JVM 안의 실행만 본다. bbtg에서 프로덕션 라인 커버리지는 SUT JVM에 붙인 JaCoCo agent가 수집하며, 이는 "테스트 단위별"이 아니라 스위트 전체 합산이다. 따라서 PIT의 핵심 최적화(뮤턴트별 테스트 선택)를 애초에 쓸 수 없다.

### 3.3 검토한 대안과 판정

#### 대안 A — SUT 컨테이너 안에서 PIT 실행 + `--testPlugin` 커스텀 러너로 외부 테스트 연결

**기각.** PIT의 `TestPluginFactory` SPI로 "HTTP를 때리는 테스트 단위"를 정의하는 것 자체는 가능하지만, 그 테스트가 실행되는 곳은 여전히 **minion JVM**이다. minion 안의 뮤턴트에 HTTP 요청이 도달하려면 minion JVM이 곧 SUT여야 한다 — 즉 PIT의 테스트 실행 콜백 안에서 Spring Boot 컨텍스트를 기동해 포트를 열고, 같은 프로세스가 자기 자신에게 HTTP 요청을 보내야 한다. 여기서 파생되는 문제가 전부 치명적이다.

- 뮤턴트마다 Spring Boot 부팅이 필요하다(수 초~수십 초). PIT의 뮤턴트당 타임아웃 모델은 이 시간 규모를 전제하지 않아, 정상 뮤턴트가 대량으로 TIMED_OUT(=killed로 오분류)된다. 스코어가 부풀려진다.
- DB·WireMock 등 외부 의존을 minion 수명주기에 결합해야 한다. minion은 뮤턴트 단위로 생성·파괴되므로 매번 DB 상태를 초기화해야 하고, 그렇지 않으면 이전 뮤턴트의 잔여 데이터가 다음 뮤턴트를 오염시킨다.
- 서버가 in-process로 뜨는 순간 out-of-process 원칙이 깨진다. bbtg가 잡아내려는 결함 중 일부(컨테이너 설정, 필터 체인, 직렬화)는 in-process 기동에서 재현되지 않는다.
- PIT 내부 SPI에 의존하는 커스텀 플러그인을 Java로 작성·배포·버전 추종해야 한다. 플러그인(Claude Code 스킬 = Python + 마크다운) 범위를 크게 초과하고, PIT 마이너 버전마다 깨질 위험이 상시 존재한다.

#### 대안 B — 뮤턴트마다 SUT를 재빌드·재기동하고 블랙박스 스위트를 전부 재실행

**원리적으로는 정확하지만 전수 적용은 비현실적.** 뮤턴트 1개의 비용은 다음 합이다(로컬 개발 머신 기준 추정치, 프로젝트 규모에 따라 변동).

| 단계 | 소요(추정) | 비고 |
|---|---|---|
| 소스 패치/복원 | < 0.1초 | 무시 가능 |
| 빌드 | 3~10초 (단일 파일 증분 `javac`) / 40~180초 (`mvn package` 전체) | 증분 경로가 결정적으로 유리 |
| 이미지 재빌드 | 10~60초 | **회피 가능** — 클래스 파일만 컨테이너에 넣으면 불필요 |
| 컨테이너 재기동 + health 대기 | 10~40초 | Spring Boot 부팅 시간이 지배 |
| 블랙박스 스위트 실행 | 10~120초 | 엔드포인트당 테스트 수에 비례 |
| **합계** | **약 25초 ~ 4분 / 뮤턴트** | 증분 경로 채택 시 하한, 순진한 전체 재빌드 시 상한 |

PIT가 통상 생성하는 뮤턴트 수는 대상 클래스 한 개만 해도 수십~수백 개다. 100개 뮤턴트 × 뮤턴트당 2분 = **약 3.3시간**, 500개면 하루가 넘는다. 엔드포인트 1개를 생성할 때마다 이 비용을 치르는 것은 게이트로서 성립하지 않는다.

#### 대안 C — 샘플 뮤테이션 검증 (채택)

대안 B의 실행 루프를 그대로 쓰되, **뮤턴트를 전수 생성하지 않고 고위험 뮤턴트 N개(기본 8개)만 선별**한다. 비용은 8 × (25초~2분) = **약 3분 ~ 16분**으로, 커버리지 루프 1회전과 같은 시간 규모에 들어온다.

비용을 하한에 붙이기 위해 다음 최적화를 쓴다. 다만 **아래 (2)는 SUT의 패키징 방식에 따라 성립하지 않는다** — 이 제약이 게이트 사용 조건이므로 정면으로 명시한다.

1. **증분 컴파일**: 변형된 단일 `.java` 파일만 앱 classpath에 대해 컴파일해 클래스 디렉토리에 덮어쓴다(전체 패키징 회피).
   - 성립하지 않는 경우: Lombok·MapStruct·QueryDSL 등 애노테이션 프로세서나 생성 소스에 의존하는 프로젝트. 이때는 `--build-cmd` 를 프로젝트 표준 빌드(`mvn -o compile`, `./gradlew compileJava`)로 두고 하한을 포기한다.
2. **이미지 재빌드 회피**: 변형된 클래스를 실행 중인 컨테이너에 넣고 app 컨테이너만 restart 한다.
   - ⚠️ **fat/executable JAR로 기동하는 컨테이너에서는 그대로 작동하지 않는다.** `java -jar app.jar` 로 뜨면 클래스 바이트는 jar의 zip 엔트리에서 읽으므로, `docker cp` 로 컨테이너 파일시스템에 낱개 `.class` 를 넣어도 classpath에 없어 원본 클래스가 그대로 로드된다. 즉 뮤턴트가 SUT에 **반영되지 않고**, 모든 뮤턴트가 거짓 SURVIVED가 된다(게이트가 무의미해지는 것을 넘어 잘못된 신호를 준다).
   - 따라서 세 가지 레시피 중 하나를 명시적으로 선택해야 한다.

   | 레시피 | 조건 | 반영 방법 | 상대 비용 |
   |---|---|---|---|
   | **A. exploded classpath** (권장) | 컨테이너가 `java -cp /app/classes` 로 기동 | 클래스 **디렉토리째** `docker cp` → `restart`. 디렉토리째 복사해야 내부/익명 클래스(`Target$1.class`)까지 갱신된다 | 최저 |
   | **B. fat JAR 엔트리 패치** | `java -jar app.jar` 유지 | `jar --update --file app.jar -C classes <경로>` 로 jar 내부 엔트리를 갱신한 뒤 jar를 `docker cp` → `restart` | 중 |
   | **C. 이미지 재빌드** (폴백) | 위가 불가능하거나 증분 빌드가 불안전 | `docker compose up -d --build app` | 최고 |

   레시피 A는 이 저장소에서 **실측 검증했다**(8절). B·C는 A가 불가능할 때의 대안으로 문서화한다.
3. **인프라 유지**: DB·WireMock 컨테이너는 뮤턴트 루프 전체에서 살려 두고 앱 컨테이너만 재기동한다. 대신 **상태 초기화를 필수 훅으로 둔다**(아래 3.5).
4. **조기 종료**: 첫 실패(=KILLED) 시 해당 뮤턴트의 남은 테스트를 기다리지 않는다(테스트 러너가 지원하는 범위에서).

이 최적화들은 **프로젝트별 커맨드로 외부화**한다(`--build-cmd` / `--restart-cmd` / `--test-cmd` / `--reset-state-cmd`). 스킬이 Maven/Gradle/Docker 조합을 하드코딩하지 않으므로, Docker 없는 프로젝트나 Gradle 프로젝트에도 같은 엔진을 쓸 수 있다.

### 3.5 상태 오염 방지 (인프라 유지의 대가)

대안 A를 기각한 근거 중 하나가 "뮤턴트마다 DB 상태를 초기화해야 한다"였다. 채택안도 같은 문제를 그대로 안는다 — 인프라를 살려 두고 스위트를 N회 재실행하기 때문이다. `run-tests` 스킬이 이미 문서화한 두 가지 오염이 정확히 재현된다.

- **WireMock request journal 누적** → `verify(count, ...)` 가 이전 뮤턴트의 요청까지 세어 실패 → 뮤턴트와 무관하게 KILLED로 오분류.
- **테스트 데이터 ID 충돌** → 이전 실행 잔여 행 때문에 실패 → 역시 오분류.

따라서 `--reset-state-cmd` 훅을 두고, **매 뮤턴트의 테스트 실행 직전에** 실행한다. 초기화가 실패하면 그 뮤턴트는 `ERROR`로 분류해 분모에서 제외한다. 이 훅은 `run-tests` 스킬이 이미 정의한 정리 절차(`DELETE /__admin/requests` 등)를 그대로 재사용한다.

### 3.4 결론

> **PIT는 bbtg에 부적합하다.** PIT의 속도와 정확성은 "테스트와 대상 코드가 같은 JVM에 있다"는 전제에서 나오며, bbtg는 정확히 그 전제를 의도적으로 깬 구조(out-of-process 블랙박스)다. 전제를 되살리는 대안 A는 플러그인 범위를 초과하고 스코어를 왜곡한다. 따라서 **자체 소스 수준 뮤테이션 + 샘플링(대안 C)** 을 채택한다.
>
> 이 선택의 대가는 명확하다. 산출되는 숫자는 전수 뮤테이션 스코어가 아니라 **편향 표본 검출률**이다. 절대값을 다른 도구·다른 프로젝트와 비교해서는 안 되며, "고의로 어렵게 고른 8개 중 몇 개를 잡았는가"로만 읽어야 한다. 이 한계는 산출물에 항상 명시한다.

---

## 4. 뮤테이션 연산자 세트

감사에서 확인된 실패 유형을 직접 겨냥해 연산자를 선정했다. 각 연산자는 "이 결함이 실제로 프로덕션에 들어갔을 때 사고가 되는가"를 기준으로 가중치를 부여하고, 샘플링은 가중치 내림차순 + 연산자 간 라운드로빈(다양성 보장)으로 결정론적으로 수행한다.

| 연산자 | 변형 내용 | 가중치 | 대응 감사 사례 |
|---|---|---|---|
| `REMOVE_CALL` | 반환값을 쓰지 않는 메서드 호출문을 삭제 | 10 | Kafka 이벤트 발행 제거, SMS 발송 제거 |
| `RETURN_TRUE` | `boolean` 반환 메서드의 `return`을 `return true`로 치환 | 9 | JWT `validateToken()` → `return true` (인증 우회) |
| `SWITCH_COLLAPSE` | 문장 위치의 `switch` 전체를 삭제 | 9 | 재고 이행모드 `switch` 전체 삭제 |
| `CONDITION_FALSE` | `if` 조건을 `false`로 고정(가드 무력화) | 8 | 유효성 검증 분기 무력화 |
| `NEGATE_CONDITIONAL` | 비교 연산자 반전 (`==`↔`!=`, `<`↔`>=`, `>`↔`<=`) | 7 | 경계·분기 검증 부실 |
| `REMOVE_SWITCH_CASE` | 특정 `case` 본문을 `break;`로 치환 | 7 | switch 분기별 동작 미검증 |
| `RETURN_FALSE` | `boolean` 반환을 `return false`로 치환 | 6 | 인가 always-deny (happy path가 잡아야 함) |
| `RETURN_NULL` | 참조형 반환을 `return null`로 치환 | 4 | 응답 본문 미검증 |
| `MATH` | 산술 연산자 치환 (`+`↔`-`, `*`↔`/`) | 3 | 금액·수량 계산 미검증 |

의도적으로 넣지 않은 것:
- **상수 치환(문자열/에러코드)**: 등가 뮤턴트(equivalent mutant)가 대량 발생하고, 에러코드를 단언하는 bbtg 테스트 특성상 거의 항상 killed라 정보량이 낮다.
- **`void` 메서드 본문 통째 비우기**: `REMOVE_CALL`이 호출 지점에서 같은 효과를 더 국소적으로 만든다.
- **예외 타입 치환**: 컴파일 실패 위험이 크고, 등가 뮤턴트 비율이 높다.

### 4.1 판정 분류 — 무엇을 KILLED로 셀 것인가

테스트 스위트의 종료 코드만으로 KILLED를 판정하면 네트워크 단절·DB 오류·JVM 크래시·러너 설정 오류·flaky 실패까지 전부 "결함을 검출했다"로 계산되어 **스코어가 부풀려진다.** 다음과 같이 분리한다.

| 상태 | 조건 | 분모 포함 |
|---|---|---|
| `KILLED` | 스위트 종료 코드 ≠ 0 **그리고** (`--kill-pattern` 미지정 이거나 출력이 패턴에 일치) | ✅ |
| `SURVIVED` | 스위트 종료 코드 = 0 | ✅ |
| `INVALID` | 뮤턴트가 컴파일되지 않음 | ❌ |
| `ERROR` | SUT 기동 실패 / 상태 초기화 실패 / 스위트 타임아웃 / `--kill-pattern` 미일치 | ❌ |

- **타임아웃은 KILLED가 아니다.** 무한루프 뮤턴트와 인프라 지연을 구분할 수 없으므로 `ERROR`로 빼낸다.
- `--kill-pattern` 은 "단언 실패의 증거"를 요구하는 옵션이다(예: `AssertionError|Failures: [1-9]`). 지정하면 인프라 실패를 KILLED로 세는 사고를 크게 줄인다.
- `ERROR`가 3회 연속 발생하면 환경 문제로 보고 실행을 중단한다.
- **베이스라인 반복 실행**(`--baseline-runs N`)으로 flaky 스위트를 사전에 걸러낸다. flaky 스위트는 모든 뮤턴트를 KILLED로 오분류할 수 있다.

### 4.2 등가 뮤턴트

의미상 원본과 동일한 등가 뮤턴트는 자동 판별이 불가능하다(정지 문제). SURVIVED로 계산되므로, 사람이 리포트를 보고 "이 뮤턴트는 등가라 못 죽인다"고 판정하면 `--exclude OPERATOR:line` 으로 제외한다. **제외 목록 영속화는 v1 범위 밖이다**(9절 후속 과제) — 현재는 재실행할 때마다 같은 `--exclude` 를 다시 넘겨야 한다.

---

## 5. 커버리지 게이트와의 관계

**대체가 아니라 보완이다.** 두 지표는 서로 다른 실패를 잡는다.

| | 커버리지 게이트 | 뮤테이션 게이트 |
|---|---|---|
| 검사하는 명제 | 테스트가 이 코드를 **실행했는가** (필요조건) | 코드를 망가뜨리면 테스트가 **실패하는가** (충분조건 근사) |
| 비용 | 스위트 1회 실행 | 뮤턴트 수 × (빌드+재기동+스위트) |
| 강점 | 안 건드린 코드를 싸게 전수 탐지 | 단언 누락·부수효과 미검증을 탐지 |
| 실패 양상 | 분기 0개 메서드에서 tautology | 표본이라 커버리지 구멍은 못 봄 |

따라서 파이프라인 순서는 **커버리지 먼저, 뮤테이션 나중**이다. 커버리지가 낮은 상태에서 뮤테이션을 돌리는 것은 낭비다(실행조차 안 된 코드의 뮤턴트는 당연히 살아남는다).

```
Phase 1  테스트 실행 (GREEN 확인)
Phase 2  커버리지 판정 (instruction ≥ 70%)        ← 기존 게이트, 변경 없음
Phase 3  미커버 라인 기반 테스트 보강 → Phase 1로   ← 기존 루프, 변경 없음
Phase 4  ★ 샘플 뮤테이션 검증 (신규, 보완 게이트)
Phase 5  SURVIVED 뮤턴트 기반 단언 보강 → Phase 4로 (최대 2회 반복)
```

Phase 5의 루프 종료 조건: **최대 2회 반복**. 그 뒤에도 SURVIVED가 남으면 각 뮤턴트를 등가 뮤턴트로 판정해 `--exclude` 하거나, 판정 근거와 함께 사용자에게 보고하고 종료한다(무한 루프 금지).

### 5.1 분기 0개 메서드의 처리

`assess-coverage`가 대상 메서드의 JaCoCo `BRANCH` 카운터를 함께 읽어 다음을 판정한다.

- `BRANCH` 카운터가 없거나 총 분기 수가 0 **그리고** instruction 커버리지가 100% → **`TAUTOLOGY` 경고**를 출력한다. "이 메서드는 조건 분기가 없어 happy path 1건으로 100%가 되며, 커버리지는 테스트 충분성에 대해 아무 정보도 주지 않는다"를 명시하고, 뮤테이션 검증을 **필수**로 안내한다.
- 분기가 있는 메서드에는 instruction과 함께 **branch 커버리지를 병기**한다. instruction 100% + branch < 100%는 "실행은 했으나 한쪽 분기만 탔다"는 신호다.
- 커버리지 게이트의 PASS/FAIL 판정 기준(instruction ≥ threshold)은 **바꾸지 않는다.** 경고는 경고로만 출력하고 종료 코드에 영향을 주지 않는다(기존 파이프라인 비파괴).

---

## 6. 아키텍처

### 6.1 신규 스킬 `skills/assess-mutation`

```
skills/assess-mutation/
├── SKILL.md          # 사용법·게이트 기준·안전 계약
├── mutators.py       # 소스 수준 뮤테이션 엔진 (tree-sitter, 정규식 폴백)
├── junit_reports.py  # JUnit/surefire XML 파싱 · 베이스라인 보존 · test-cmd 범위 판정
├── target_select.py  # dependency-map / inspect-auth 기반 대상 클래스 선정
├── cli.py            # targets / plan / run / restore 서브커맨드
└── selftest.py       # E2E 자체 검증 (실제 out-of-process HTTP SUT 기동)
```

서브커맨드:

| 커맨드 | 하는 일 |
|---|---|
| `targets` | `dependency-map`·`inspect-auth` 산출물을 읽어 요청 경로의 인증(T0-auth)·암호(T0-crypto)·도메인 서비스(T1)·컨트롤러(T2) 대상을 티어별로 정리. **T0는 필수 대상**이다. |
| `plan` | 대상 Java 파일·메서드에서 뮤턴트 후보를 생성·랭킹·샘플링하여 JSON/Markdown 산출물로 저장. **SUT를 기동하지 않는다**(정적, 초 단위). |
| `run` | 계획된 뮤턴트를 하나씩 주입 → 빌드 → 재기동 → 블랙박스 스위트 실행 → KILLED/SURVIVED 판정 → 원복. 스코어가 임계값 미만이면 exit 1. 실행하지 못한 뮤턴트는 `NOT_RUN` 으로 사유와 함께 남긴다. |
| `restore` | 비정상 종료로 소스가 변형된 채 남았을 때 백업에서 강제 복원. |

`run`의 프로젝트 결합은 3개 커맨드로만 이루어진다.

- `--build-cmd`: 변형된 소스를 컴파일 (예: 단일 파일 `javac`, 또는 `mvn -q -o compile`)
- `--restart-cmd`: SUT 재기동 + health 대기 (예: `docker cp ... && docker compose -p bbtg-mut restart app && ./wait-health.sh`)
- `--test-cmd`: 블랙박스 스위트 실행. **종료 코드 ≠ 0 이면 KILLED**

### 6.2 뮤테이션 엔진

`tree_sitter_java`가 있으면 AST 기반으로 정확한 바이트 범위를 얻고, 없으면 정규식 폴백으로 축소된 연산자 집합(`NEGATE_CONDITIONAL`, `RETURN_TRUE/FALSE`, `REMOVE_CALL`)만 생성한다. 폴백 사용 시 산출물에 명시한다.

주입은 **바이트 범위 치환**으로 수행한다(라인 단위 치환은 한 줄에 여러 뮤턴트 지점이 있을 때 어긋난다). 원본 바이트를 sha256으로 기록하고, 복원 후 해시를 재검증한다.

### 6.3 안전 계약 (프로덕션 소스 임시 변경)

`run-tests` 스킬의 **"소스코드 수정 금지"** 규칙과의 관계를 명시한다. 이 게이트는 소스를 **가역적으로, 게이트 실행 중에만** 변형하며 다음을 보장한다.

1. 변형 전 원본을 `.bbtg/artifacts/mutation/.backup/` 에 디스크로 백업한다(프로세스가 죽어도 남는다). 백업 파일명에 **대상 파일 경로의 해시**를 붙여 다중 파일·동시 실행에서 충돌하지 않게 한다.
2. 대상 파일별 **배타 잠금**(`O_CREAT|O_EXCL` 로 만든 `.lock`)을 건다. 두 run이 같은 파일을 동시에 변형하면 서로의 백업을 덮어써 원본을 잃는다.
3. `try/finally` + `SIGINT`/`SIGTERM` 핸들러 + `atexit` 세 경로 모두에서 복원한다. 복원은 항상 **백업 파일에서** 수행한다 — `git checkout` 은 사용자의 미커밋 변경을 덮어쓰므로 절대 쓰지 않는다.
4. 복원 후 sha256을 재검증하고, 불일치 시 **비정상 종료 코드와 함께 크게 경고**한다.
5. **뮤턴트 주입 직전에 현재 파일 해시를 재확인**한다. git clean 검사 시점과 실제 쓰기 시점 사이에 IDE 포매터 등이 파일을 바꿀 수 있으므로(TOCTOU), 불일치하면 즉시 중단한다.
6. 실행 시작 시 대상 파일이 git에서 clean 한지 확인한다(`--allow-dirty` 로만 우회 가능). **git 저장소가 아니면 이 검사를 건너뛰고 경고만 출력한 뒤 진행한다**(백업+잠금으로만 보호).
7. **소스만 복원해서는 부족하다.** 루프 종료 시 원본 소스로 **재빌드 + SUT 재기동**까지 수행해 로컬 클래스 디렉토리와 실행 중인 SUT에 뮤턴트 바이트코드가 남지 않게 한다.
8. 크래시 후에는 `cli.py restore` 로 소스를 복원한다. 단 `restore` 는 소스만 되돌리므로, **빌드 산출물과 SUT는 사용자가 재빌드·재기동해야 한다** — `restore` 는 이 사실을 출력으로 경고한다.

이 계약 때문에 `run-tests`의 "소스 수정 금지"는 **"영구적 수정 금지"** 로 읽어야 한다. `skills/run-tests/SKILL.md` 의 절대 규칙 1을 실제로 그렇게 정정하고, 위 계약을 모두 지키는 경우에만 예외를 허용한다고 명시했다(문구 정정 완료).

### 6.4 산출물

- `.bbtg/artifacts/mutation/{Class}_{method}.plan.json` — 뮤턴트 계획
- `.bbtg/artifacts/mutation/{Class}_{method}.result.json` — 실행 결과 + 스코어
- `.bbtg/artifacts/mutation/{Class}_{method}.md` — 사람이 읽는 리포트(SURVIVED 뮤턴트별 "무엇을 단언해야 하는가" 포함)

### 6.5 게이트 기준

- **샘플 뮤테이션 스코어 = KILLED / (KILLED + SURVIVED)**, INVALID·ERROR는 분모 제외.
- 기본 임계값 **80%** (기본 표본 8개 기준 = 1개까지 생존 허용). `--threshold` 로 조정.
- **비율만으로 판정하지 않는다.** 최고 위험 연산자(가중치 ≥ 9: `REMOVE_CALL`, `RETURN_TRUE`, `SWITCH_COLLAPSE`)의 뮤턴트가 **하나라도 생존하면 비율과 무관하게 FAIL**이다. 이 세 유형이 감사에서 실제로 사고가 된 결함이기 때문이다. `--allow-high-risk-survivors` 로만 해제 가능(비권장).
- 분모가 3 미만이면 **판정 불가(UNDETERMINED)** — 게이트 신호로 쓰기에 표본이 너무 작다.

**임계값 80%의 근거는 경험적이지 않다.** 표본이 고위험 쪽으로 의도적으로 편향되어 있어 일반적인 비율 추론이 성립하지 않고(무작위 표본을 가정하더라도 7/8의 95% 신뢰구간은 대략 50~99%로 무의미하게 넓다), 4개 감사 프로젝트의 검출 데이터도 아직 없다. 따라서 비율은 **보조 지표**로 두고, 실질적 게이트는 위의 "최고 위험 생존 = FAIL" 규칙이 담당한다. 비율 임계값의 보정은 후속 과제다(9절).

| exit code | 의미 | 파이프라인 처리 |
|---|---|---|
| `0` | PASS | 다음 단계로 진행 |
| `1` | FAIL (임계값 미달 또는 최고 위험 생존) | Phase 5로 진행 — 단언 보강 후 재실행 |
| `2` | UNDETERMINED / 실행 불가 (베이스라인 RED, 표본 부족, 복원 실패, 잠금 충돌) | **블로킹하지 않는다.** 사유를 보고하고 커버리지 결과로 마무리한다. 게이트를 돌릴 수 없다는 사실 자체가 정보다 |

### 6.6 베이스라인 검사

뮤턴트를 하나도 주입하지 않은 상태에서 `--test-cmd` 를 1회 실행해 스위트가 GREEN인지 먼저 확인한다. 베이스라인이 RED면 모든 뮤턴트가 "KILLED"로 오분류되어 스코어가 100%로 부풀려지므로, 즉시 exit 2로 중단한다. (`--skip-baseline` 로 생략 가능하나 권장하지 않는다.)

---

## 7. E2E / 수용 기준

이 기능이 동작함을 다음으로 검증한다. `skills/assess-mutation/selftest.py` 가 아래를 자동 실행한다.

E2E 하네스는 bbtg의 실제 구조를 축소 재현한다 — **JDK 내장 `com.sun.net.httpserver` 로 만든 별도 프로세스 SUT**를 실제 TCP 포트에 띄우고, 별도 프로세스의 테스트 스크립트가 HTTP로만 검증한다(외부 의존 없음, Docker 불필요). 즉 "out-of-process 블랙박스"라는 조건 자체는 그대로 유지된 상태에서 게이트를 검증한다.

| ID | 수용 기준 | 검증 방법 | 상태 |
|---|---|---|---|
| **AC-1** | `plan` 이 감사 사례 4종에 대응하는 연산자(`REMOVE_CALL`, `RETURN_TRUE`, `SWITCH_COLLAPSE`, `CONDITION_FALSE`)의 뮤턴트를 위치(line/col)와 함께 생성한다 | `selftest.py` 1단계 (전용 픽스처) | ✅ |
| **AC-2** | 뮤턴트 주입 후 복원하면 원본 파일이 **바이트 단위로 동일**하다 (sha256 일치) | `selftest.py` | ✅ |
| **AC-3** | **약한 스위트**(happy path만, 부수효과 미단언)에서 `REMOVE_CALL` 뮤턴트가 `SURVIVED` 로 판정된다 | `selftest.py` — 실제 별도 프로세스 HTTP SUT | ✅ |
| **AC-4** | **강한 스위트**(부수효과·인증 실패·분기별 단언 포함)에서 동일 뮤턴트가 `KILLED` 로 판정된다 | `selftest.py` | ✅ |
| **AC-5** | 스코어가 임계값 미만이면 exit 1, 이상이면 exit 0 | `selftest.py` 종료 코드 | ✅ |
| **AC-6** | 베이스라인 스위트가 RED면 exit 2로 즉시 중단한다 | `selftest.py` | ✅ |
| **AC-7** | 실행 후 소스가 복원되고, 기동한 SUT 프로세스·백업·잠금 파일이 잔존하지 않는다 | `selftest.py` teardown | ✅ |
| **AC-8** | `assess-coverage` 가 분기 0개 + instruction 100% 메서드에 `TAUTOLOGY` 경고를 출력하고, branch 커버리지를 병기하며, **종료 코드는 바꾸지 않는다** | `skills/assess-coverage/selftest.py` (합성 JaCoCo XML) | ✅ |
| **AC-9** | 변경 후에도 기존 `tests/run_tests.py` 가 회귀하지 않는다 | 아래 7.2 참조 | ✅ |
| **AC-10** | Docker 컨테이너 SUT에 대해 `docker cp` + `compose restart` 레시피(3.3 레시피 A)로 뮤턴트가 **실제로 반영**되고 KILLED/SURVIVED가 갈린다 | 별도 Docker 픽스처 실행(8절 실측) | ✅ |
| **AC-11** | 복원 핸들러를 우회하는 강제 종료(크래시) 후 `restore` 로 **다른 cwd에서도** 바이트 단위 복원이 되고, `.class`/SUT 재빌드 필요를 경고한다 | `selftest.py` — `os._exit` 로 크래시 시뮬레이션 | ✅ |
| **AC-12** | 뮤턴트 루프 **중간에 SIGTERM** 을 받아도 소스가 바이트 단위로 복원되고 SUT가 원본 클래스로 재빌드되며, PASS(0)를 반환하지 않는다 | `selftest.py` — 실행 중 시그널 주입 + 클래스 해시 대조 | ✅ |
| **AC-13** | 복원 불가 항목이 있으면 `restore` 가 **비영 종료**하고 미복원 대상의 잠금을 유지한다 | `selftest.py` | ✅ |
| **AC-14** | plan 생성 이후 소스가 바뀌면 `--plan` 재사용을 거부한다 (exit 2) | `selftest.py` — 주석 삽입으로 오프셋 이동 | ✅ |
| **AC-15** | 존재하지 않는 메서드를 지정하면 파일 전체로 폴백하지 않고 명시적으로 실패한다 | `selftest.py` | ✅ |
| **AC-16** | Docker 레시피 A가 selftest에서 자동 검증되고, compose 프로젝트·컨테이너 잔존이 0이다 | `selftest.py` — Docker 없으면 자동 skip | ✅ |

### 7.1.1 라운드2 감사 결함 대응 (A1~A9)

4개 실제 프로젝트 재실행 후 독립 감사에서 **게이트가 거짓 신호를 낸다**는 것이 파일 증거로 확인되어 아래를 추가했다. 상세 근거는 8절.

| ID | 수용 기준 | 대응한 결함 | 검증 |
|---|---|---|---|
| **AC-17** | 루프가 완주하지 못하면 나머지 뮤턴트가 `NOT_RUN` + 사유로 남고, `denominator_note`/`plan_coverage` 로 분모 축소가 표기되며 PASS 가 나오지 않는다 | A1 — 미실행 5건 무기록, 분모 8→3 축소로 "100%" 산출 | `selftest.py` |
| **AC-18** | `result.json` 이 `plan.json` 의 ID와 `fingerprint` 를 재부여 없이 보존한다 | A1 — plan M02 → result M01 재부여로 누락 흔적 소실 | `selftest.py` |
| **AC-19** | `--test-cmd` 등 실행 커맨드와 test-cmd 범위 판정이 산출물·마크다운에 기록되고 ERROR 로그가 보존된다 | A2 — test-cmd 미기록으로 KILLED 오귀속 / A4 — 근본원인 미기록 | `selftest.py` |
| **AC-20** | `--max-mutants` 절삭분도 사유와 함께 `NOT_RUN` 으로 남는다 | A1 | `selftest.py` |
| **AC-21** | KILLED 근거로 실패 테스트명을 기록하고, 베이스라인 GREEN 리포트를 별도 경로에 보존한다 | A3 — 판정 근거가 rc뿐 / A9 — 베이스라인 증거 소실 | `selftest.py` |
| **AC-22** | 리포트에 실패한 테스트가 없는 RED 는 `ERROR` 로 분류한다 | A3 — 컴파일·인프라 실패를 KILLED로 오판 | `selftest.py` |
| **AC-23** | 후보를 못 만든 연산자를 사유와 함께 `uncovered_operators` 로 보고한다 | A6 — 침묵으로 "100%"가 "검출력 검증됨"으로 오독 | `selftest.py` |
| **AC-24** | 신규 연산자(`REMOVE_CALL_ASSIGN`, `REMOVE_ANNOTATION`, `SWAP_STATEMENTS`, `LITERAL`, `SWAP_ARGS`, `BOUNDARY`)가 실제 Java 코드에서 후보를 만든다 | A5 — 이전 라운드 생존 뮤턴트가 계획에 아예 없음 | `selftest.py` (Spring 유사 픽스처) |
| **AC-25** | `RETURN_NULL` 후보가 압도적인 클래스에서도 최다 연산자 점유율 ≤ 40%, 부수효과 단언 뮤턴트가 표본에 포함된다 | A8 — 표본 10건 중 6건이 weight 4 `RETURN_NULL` | `selftest.py` |
| **AC-26** | inspect-auth 인터셉터가 T0-auth, dependency-map 암복호화 클래스가 T0-crypto 로 선정되고 컨트롤러는 T2 에 머문다 | A7 — 대상 선정이 보안 임계 클래스를 비껴감 | `selftest.py` |

**A4의 처리 범위**: ERROR 는 `--error-retries`(기본 1)로 최소 1회 재시도하고, 시도별 로그를 `logs/{Class}_{method}/` 에 보존하며, 분모 제외 사유를 `excluded_from_denominator` 에 남긴다. 다만 **재시도해도 실패한 ERROR 는 여전히 분모에서 제외**한다 — 기동 자체가 실패한 뮤턴트의 KILLED/SURVIVED 는 관측된 적이 없으므로 어느 쪽으로도 셀 수 없다. 대신 그 뮤턴트가 최고위험이면 `high_risk_unmeasured` 로 승격 보고해 "모른다"는 사실이 결과 상단에 드러나게 했다.

**AC-1·AC-5의 엔진 의존성**: `tree_sitter_java` 가 없으면 정규식 폴백으로 내려가 생성 가능한 연산자가 15종 → 5종으로 줄고, `SWITCH_COLLAPSE`·`CONDITION_FALSE`·`REMOVE_CALL_ASSIGN`·`LITERAL`·`BOUNDARY`·`SWAP_ARGS` 를 아예 만들 수 없다. 유효 뮤턴트가 3개 미만이 되기 쉬워 **게이트가 UNDETERMINED(exit 2)로 퇴화**한다. selftest는 엔진을 감지해 축소 기준으로 검증하고(폴백 60/60, tree-sitter 77/77) 그 사실을 배너로 알린다. 이 제약은 `SKILL.md`·`README.md`에 7.2와 같은 수준으로 명시했다.

**AC-1의 픽스처 선택 근거**: 저장소의 `tests/springboot-mybatis` 픽스처만으로는 AC-1을 검증할 수 없다. 실제로 `OrderService.createOrder` 에 `plan` 을 돌리면 `REMOVE_CALL` / `CONDITION_FALSE` / `NEGATE_CONDITIONAL` / `RETURN_NULL` 4종만 나온다 — 픽스처 전체에 `switch` 문이 없고, `boolean` 반환 메서드도 비자명한 반환식을 갖지 않기 때문이다. 따라서 AC-1은 4개 연산자를 모두 포함하도록 설계한 **selftest 전용 픽스처**로 검증하고, 실제 픽스처에서는 "생성되는 연산자 집합이 소스 내용과 일치한다"만 확인한다.

### 7.2 AC-9 회귀 기준선

`tests/run_tests.py` 는 tree-sitter 기반 스킬을 검증하므로 **인터프리터에 따라 결과가 달라진다.**

- tree-sitter가 설치된 인터프리터: **23/23 통과** — 이것이 이 작업의 기준선이자 회귀 판정 기준이다.
- tree-sitter가 없는 인터프리터: 정규식 폴백으로 동작해 8건이 실패한다(15/23). 이는 이 설계와 무관한 환경 문제다.

따라서 AC-9는 "23/23"이 아니라 **"같은 인터프리터에서 변경 전후 실패 목록이 늘지 않음"** 으로 판정한다.

### 7.3 실제 프로젝트에서의 수용 시나리오 (수동, 미수행)

감사에서 나온 4개 실패를 재현 검증하는 것이 최종 수용이다. 각 프로젝트에서 해당 메서드를 대상으로 `assess-mutation run` 을 돌렸을 때 문제의 뮤턴트가 `SURVIVED` 로 **검출되어야** 한다(=게이트가 빨개져야 한다). 이는 bbtg 저장소 안에서는 실행할 수 없으므로(대상 저장소가 없음) 수동 후속 과제로 남긴다(9절 5번). **이 항목이 완료되기 전까지 "감사 사례를 실제로 잡는다"는 주장은 selftest 재현 수준에서만 입증된 것이다.**

### 7.4 빌드 시스템 매트릭스

`plan`(정적 분석)은 빌드 시스템과 무관하게 동작하며 저장소의 3개 픽스처(Maven+MyBatis+Boot, Gradle+JPA+Boot, Maven+MyBatis+비-Boot)에서 확인했다. `run`(빌드·재기동·실행)은 `--build-cmd`/`--restart-cmd` 를 사용자가 주입하는 구조라 빌드 시스템에 중립이지만, **Maven/Gradle 실제 프로젝트에 대한 `run` 검증은 수행하지 않았다**(위 7.3과 함께 후속 과제).

---

## 8. 비용 — 실측과 추정

### 8.1 실측 (이 저장소에서 측정)

| 환경 | 구성 | 뮤턴트당 실측 |
|---|---|---|
| 로컬 프로세스 SUT | `javac` 증분 컴파일 + 프로세스 재기동 + HTTP 스위트 | **2.7초** |
| Docker 컨테이너 SUT (레시피 A) | `javac` + `docker cp` 디렉토리째 + `compose restart app` + health 대기 + HTTP 스위트 | **5.1초** |

Docker 실측은 `eclipse-temurin:17-jre` 이미지에 exploded classpath로 기동한 컨테이너를 대상으로 했고, 8개 뮤턴트 중 4개를 실행해 KILLED/SURVIVED가 스위트 강도에 따라 정확히 갈리는 것을 확인했다(AC-10). **이 실측은 레시피 A가 실제로 작동함을 입증하지만, 대상 앱이 수 밀리초에 뜨는 최소 서버라는 점에서 하한이다.**

### 8.2 추정 (실제 Spring Boot 프로젝트)

지배 항목은 **Spring Boot 부팅 시간**이다(10~30초). 위 실측에 부팅 시간을 더해 추정한다.

| 시나리오 | 뮤턴트 수 | 뮤턴트당 (추정) | 총 비용 |
|---|---|---|---|
| PIT 전수를 대안 B로 흉내 | 100~500 | 25초~4분 | **3.3시간 ~ 33시간** → 기각 |
| 샘플 8개, 레시피 A (증분 + `docker cp` + restart) | 8 | 20~60초 | **3~8분** → 채택 |
| 샘플 8개, 레시피 C (전체 이미지 재빌드) | 8 | 2~4분 | 16~32분 → 허용 가능하나 비권장 |
| 샘플 16개 (중요 엔드포인트) | 16 | 20~60초 | 5~16분 |

뮤턴트당 비용은 프로젝트마다 다르므로 **`run` 이 실측 시간(총합·뮤턴트당 평균)을 리포트에 남긴다.** 사용자는 첫 실행 결과로 자기 프로젝트의 실제 단가를 알 수 있고, 그에 맞춰 `--max-mutants` 를 조정하면 된다.

---

## 9. 한계와 후속 과제

1. **표본 검출률이지 mutation score가 아니다.** 절대값 비교 금지. 리포트에 항상 명시한다.
2. **등가 뮤턴트 자동 판별 불가.** 사람이 `--exclude` 로 제외해야 하며, **제외 목록 영속화가 없어 재실행마다 같은 판정을 다시 넘겨야 한다**(후속 과제: exclusion manifest를 산출물에 저장·재사용).
3. **호출 대상 메서드까지 따라가지 않는다.** v1은 지정한 파일·메서드 안에서만 뮤턴트를 만든다. Controller→Service→Mapper 경로 전체에 뮤턴트를 뿌리려면 `dependency-map` 산출물과 연동해야 한다(후속 과제).
4. **`--restart-cmd` 를 사용자가 써야 한다.** Docker Compose 표준 레이아웃에 대한 프리셋(`--preset docker-compose`)은 후속 과제다. 특히 fat JAR 프로젝트는 레시피 B를 직접 작성해야 한다.
5. **감사 4개 프로젝트에서의 재현 검증이 미수행.** 7.3의 수동 시나리오를 대상 저장소에서 실행해야 설계 주장이 최종 입증된다. **가장 중요한 미완 항목이다.**
6. **실제 Maven/Gradle 프로젝트에 대한 `run` 검증 미수행.** 7.4 참조.
7. **병렬화 미적용.** 뮤턴트별로 SUT 인스턴스를 분리하면(포트·compose project 분리) 선형 단축이 가능하지만, DB 격리 비용이 커서 v1에서는 제외했다.
8. **임계값 80%에 경험적 근거가 없다.** 6.5에서 밝힌 대로 실질 게이트는 "최고 위험 생존 = FAIL" 규칙이 담당한다. 감사 프로젝트에서 검출 데이터를 모아 보정하는 것이 후속 과제다.
9. ~~**`--kill-pattern` 미지정 시 인프라 실패가 KILLED로 계산될 수 있다.**~~ **해결(A3)** — JUnit/surefire XML 을 파싱해 실패한 테스트가 하나도 없는 RED 는 `ERROR` 로 분류하고, KILLED 에는 죽인 테스트명을 근거로 남긴다(`junit_reports.py`, AC-21/AC-22). 리포트를 찾지 못한 프로젝트에서는 여전히 종료 코드만이 근거이며, 그 사실이 `kill_evidence.source: "none"` 과 판정 문구에 명시된다.
10. **등가 뮤턴트 자동 판별은 없다.** `SWAP_STATEMENTS` 를 옵트인으로 뺀 것도 그 때문이다(A5). 사용자가 `--exclude OPERATOR:line` 으로 수동 제외해야 한다.
11. **ERROR 는 재시도 후에도 분모에서 제외된다.** 7.1.1의 "A4의 처리 범위" 참조 — 관측되지 않은 뮤턴트를 KILLED/SURVIVED 어느 쪽으로도 셀 수 없다는 판단이며, 대신 `high_risk_unmeasured` 로 승격 보고한다.
12. **`targets` 는 대상을 제안할 뿐 강제하지 않는다.** T0 대상을 실제로 돌렸는지 교차 검증하는 게이트(예: `targets --check`)는 후속 과제다.

---

## 10. 결정 요약

| 항목 | 결정 |
|---|---|
| PIT 채택 여부 | **부적합 — 기각.** in-process 전제와 bbtg의 out-of-process 구조가 충돌하며, 우회(대안 A)는 비용·왜곡 모두 수용 불가 |
| 채택안 | 소스 수준 샘플 뮤테이션 검증 (대안 C) |
| 커버리지 게이트와의 관계 | 보완. 커버리지 게이트의 판정 기준·종료 코드는 불변 |
| 분기 0개 메서드 | 커버리지 tautology 경고 + 뮤테이션 검증 필수 승격 |
| 게이트 기준 | 샘플 스코어 ≥ 80% **그리고** 최고 위험 뮤턴트 생존 0. 분모 < 3이거나 미실행(`NOT_RUN`) 뮤턴트가 있으면 판정 불가 |
| 산출 지표의 성격 | 전수 스코어 아님. 고위험 편향 표본 검출률 |
| SUT 반영 방법 | exploded classpath(권장, 실측 검증) / fat JAR 엔트리 패치 / 이미지 재빌드 |
| 표본 배분 단위 (A8) | 연산자가 아니라 **필요한 단언의 종류**(부수효과/상태코드/응답본문/계약) 균등 배분 + 연산자별 적응형 상한 |
| 대상 선정 (A7) | `dependency-map`·`inspect-auth` 산출물 기반 티어링. 인증(T0-auth)·암호(T0-crypto)는 **필수** |
| KILLED 판정 근거 (A3) | JUnit XML 의 실패 테스트명. 리포트에 실패가 없으면 ERROR |
| 등가 뮤턴트 대응 (A5) | `SWAP_STATEMENTS` 는 옵트인. no-op 치환(원문 == 치환문)은 후보 생성 단계에서 제외 |

---

## 11. 구현 추적표

| 설계 항목 | 구현 위치 |
|---|---|
| 뮤테이션 연산자 세트 (4절) | `skills/assess-mutation/mutators.py` — `OPERATOR_WEIGHTS`, `_gen_ast` |
| 샘플링 (단언 종류 균등 + 연산자 상한, A8) | `skills/assess-mutation/mutators.py` — `select_mutants`, `OPERATOR_ASSERTION_CLASS`, `sampling_report` |
| 미커버 연산자 보고 (A6) | `skills/assess-mutation/mutators.py` — `generate_mutants` 의 `operator_coverage` |
| 미실행 뮤턴트 기록·분모 표기 (A1) | `skills/assess-mutation/cli.py` — `STATUS_NOT_RUN`, `_result_row`, `summarize` |
| 실행 커맨드 기록·범위 판정 (A2) | `skills/assess-mutation/junit_reports.py` — `classify_test_cmd`; `cli.py` — `commands` |
| KILLED 근거 파싱 (A3) | `skills/assess-mutation/junit_reports.py` — `collect`, `has_test_level_failure`; `cli.py` — `_classify_test_result` |
| ERROR 재시도·로그 보존 (A4) | `skills/assess-mutation/cli.py` — `--error-retries`, `_save_log` |
| 대상 클래스 선정 (A7) | `skills/assess-mutation/target_select.py`; `cli.py` — `cmd_targets` |
| 베이스라인 보존 (A9) | `skills/assess-mutation/junit_reports.py` — `preserve`; `cli.py` — 베이스라인 블록 |
| `targets` / `plan` / `run` / `restore` (6.1) | `skills/assess-mutation/cli.py` |
| 안전 계약 (6.3) | `skills/assess-mutation/cli.py` — `SourceGuard`, `restore_from_backup` |
| 판정 분류 (4.1) | `skills/assess-mutation/cli.py` — 뮤턴트 루프, `summarize` |
| 상태 초기화 훅 (3.5) | `skills/assess-mutation/cli.py` — `--reset-state-cmd`, `_reset_failed` |
| 게이트 기준 (6.5) | `skills/assess-mutation/cli.py` — `summarize`, `HIGH_RISK_WEIGHT` |
| 산출물 (6.4) | `skills/assess-mutation/cli.py` — `write_plan_artifacts`, `write_run_artifacts` |
| BRANCH 병기 + TAUTOLOGY 경고 (5.1) | `skills/assess-coverage/cli.py` — `_counter`, `is_tautological`, `print_tautology_warnings` |
| 파이프라인 연결 (5절 Phase 4·5) | `skills/run-tests/SKILL.md` |
| 소스 수정 금지 규칙 정정 (6.3) | `skills/run-tests/SKILL.md` 절대 규칙 1 |
| AC-1~AC-7, AC-11~AC-26 | `skills/assess-mutation/selftest.py` |
| AC-8 | `skills/assess-coverage/selftest.py` |
| 사용자 문서 | `skills/assess-mutation/SKILL.md`, `skills/assess-coverage/SKILL.md`, `README.md` |

---

## 12. 리뷰 반영 내역 (3-벤더 design-doc 리뷰 1라운드)

Claude Sonnet / Gemini / GPT 세 리뷰어가 각각 `needs_revision` 판정을 냈다. 주요 지적과 처리:

| 지적 | 처리 |
|---|---|
| fat JAR 컨테이너에서 `docker cp` 로 낱개 `.class` 를 넣어도 반영되지 않는다 (Claude) | **반영.** 3.3에 제약을 명시하고 레시피 A/B/C로 분기. 레시피 A를 Docker 실측으로 검증(AC-10) |
| 뮤턴트 루프에서 DB·WireMock 상태 초기화 계약이 없다 (Claude·GPT) | **반영.** 3.5 신설 + `--reset-state-cmd` 훅 구현. 초기화 실패는 ERROR |
| 종료 코드만으로 KILLED를 판정하면 인프라 실패가 섞인다 (GPT) | **반영.** 4.1 신설 — 타임아웃은 ERROR, `--kill-pattern`, `--baseline-runs` 추가 |
| `run-tests` 의 "소스 수정 금지" 절대 규칙을 실제로 고치지 않았다 (Claude·Gemini·GPT) | **반영.** `skills/run-tests/SKILL.md` 규칙 1을 실제로 정정 |
| 백업 경로 충돌·TOCTOU·동시 실행 (Gemini·GPT) | **반영.** 경로 해시 백업명 + 배타 잠금 + 주입 직전 해시 재확인 |
| 소스만 복원하면 `.class`·SUT에 뮤턴트가 남는다 (GPT) | **반영.** 루프 종료 시 원본 재빌드·재기동, `restore` 는 경고 출력 |
| `tests/springboot-mybatis` 픽스처로는 AC-1의 4개 연산자를 검증할 수 없다 (GPT) | **반영.** 실제로 확인한 뒤 7절에 근거와 함께 명시, 전용 픽스처로 검증 |
| 임계값 80%·최소 분모 3에 근거가 없고 "통계적 의미"는 부정확 (GPT) | **반영.** 표현 삭제, 최고 위험 생존 = FAIL 규칙을 실질 게이트로 추가 |
| 내부 클래스(`Target$1.class`) 누락 (Gemini·GPT) | **반영.** 레시피에서 클래스 디렉토리째 복사하도록 명시 |
| exit 2에 대한 파이프라인 정책이 없다 (Gemini) | **반영.** 6.5에 "블로킹하지 않는다" 명시 |
| 단일 파일 `javac` 가 애노테이션 프로세서 프로젝트에서 실패한다 (Gemini) | **반영.** 3.3에 폴백 빌드 커맨드 명시 |
| Phase 5 루프 종료 조건이 없다 (GPT) | **반영.** 최대 2회 반복 명시 |
| 문서 상태가 "구현됨"인데 코드가 없다 (3인 모두) | **반영.** 리뷰 시점에는 사실. 구현 완료 후 11절 추적표를 붙여 검증 가능하게 함 |
| `common_lib/source_parser.py` 를 재사용하라 (Gemini) | **기각.** 해당 모듈은 `JavaClass`/`JavaMethod` 도메인 모델만 노출하고 뮤테이션에 필요한 **AST 노드 바이트 범위**를 제공하지 않는다. 이를 위해 공용 파서를 확장하면 그 모듈에 의존하는 7개 스킬(회귀 테스트 23건)이 영향권에 들어간다. 신규 모듈에서 `tree_sitter_java` 를 직접 쓰되 폴백 전략은 공용 파서와 동일하게 맞췄다 |
| `run_tests.py` 기준선이 15/23이다 (Claude) | **부분 반영.** 원인은 tree-sitter 미설치 인터프리터였다. 설치된 인터프리터에서는 23/23. 7.2에 기준선과 판정 방식을 명시 |

### 12.1 코드 리뷰 2라운드 (구현 후 3-벤더 코드 리뷰)

구현 커밋에 대해 다시 3-벤더 리뷰를 돌렸다(외부 2벤더 `needs_revision`, Claude `approved_with_conditions`). 지적이 **가역성·판정 정확성** 축에 집중되었고, 전건 반영했다.

| 지적 | 처리 |
|---|---|
| 최종 SUT 재빌드·재기동이 정상 경로에만 있어 예외·시그널 시 **변형된 바이트코드가 SUT에 남는다** | **수정.** `finally` 로 이동. 실패 시 PASS를 반환하지 않는다 (AC-12) |
| `restore` 가 복원 실패에도 exit 0이고, 미복원 대상의 잠금까지 지운다 | **수정.** `(restored, failed)` 반환 → 실패 시 exit 2, 미복원 대상 잠금 유지 (AC-13) |
| `release()` 의 백업 삭제가 `if entries:` 의 else 분기에 있어 백업이 영구 잔존 | **수정.** manifest 잔여 여부와 무관하게 삭제 |
| `--plan` 재사용 시 소스 변경을 검증하지 않아 **엉뚱한 위치를 변형**(주석 한가운데에 `;` 삽입 재현됨) | **수정.** plan에 `source_sha256` 기록 + 불일치 거부(AC-14), 추가로 적용 직전 바이트 범위 원문 대조 → 불일치 뮤턴트만 ERROR |
| 정규식 폴백이 메서드를 못 찾으면 **파일 전체를 대상으로 삼는다** | **수정.** `MutationTargetNotFound` 로 명시적 실패 (AC-15) |
| selftest teardown이 pidfile 삭제 후 생존을 판정해 **AC-7이 항상 통과** | **수정.** PID로 직접 판정하고 SIGTERM 무시 시 누수로 보고 |
| `_RE_CALL_STMT` 가 점(.)을 1개 이상 요구해 **비수식 호출을 놓친다** (최고 위험 연산자 REMOVE_CALL의 대표 사례) | **수정.** `*` 로 확장. 폴백 selftest 10/18 → 28/28. 남는 제약은 SKILL.md·README에 명시 |
| git 미설치 환경에서 `_git_is_dirty` 가 `FileNotFoundError` 로 크래시 | **수정.** 예외 처리 후 "판단 불가"로 진행 |
| 단일 `manifest.json` 의 read-modify-write 경합으로 엔트리 유실 | **수정.** 전역 `ManifestLock` + 임시파일·rename 원자적 쓰기 |
| `--kill-pattern` 정규식 오류가 루프 중간에 터져 **수 분치 결과가 산출물 없이 소실** | **수정.** 인자 파싱 시점에 `re.compile` 로 빠른 실패 + 뮤턴트 루프 본문을 `except Exception` 으로 격리(해당 뮤턴트만 ERROR) |
| TOCTOU 중단 경로가 오히려 외부 변경을 **조용히 되돌린다** | **수정.** `abandon()` 도입 — 외부 변경 감지 시 복원·원복 재기동을 건너뛰고 파일을 그대로 둔다. 백업 시점 복원을 원하면 `restore` 를 쓰라고 안내 |
| `assess-coverage` 의 `0/0` 카운터 제외가 **FAIL을 PASS로 뒤집는 회귀** | **수정.** 가장 심각한 회귀였다. INSTRUCTION 카운터가 존재하면 값이 0/0이어도 판정 집합에 포함하도록 되돌리고, 전용 회귀 픽스처를 추가 |
| Docker 레시피 A에 자동 테스트가 없다 | **수정.** selftest에 AC-16 추가(Docker 없으면 skip, `bbtg-q2-selftest` 격리 + `down -v --remove-orphans` + 잔존 0 검증) |
