---
name: generate-tests
description: Use when the user asks to generate black-box / out-of-process integration tests for a Java/Spring API endpoint or controller — e.g. "OrderController에 대해 Black-Box API Integration Test를 생성해줘", "generate API integration tests for this controller". Orchestrates BBTG static-analysis skills through a strict Step 0→6 pipeline and produces test code, setup/teardown SQL, and WireMock stubs together.
---

> **라우팅**: 대상이 Spring Batch Job 또는 `CommandLineRunner`/`ApplicationRunner`(`@RestController`/`@Controller`가 없는 진입점)이면 이 스킬이 아니라 `generate-batch-tests` 스킬을 사용한다.
> 판정은 `inspect-batch --path . --list`의 `entry_points` 등재 여부로 한다 (`commands/create.md` 라우팅 결정표 참조).

## 사전 확인 (파이프라인 시작 전 필수)

1. **Python 의존성**: `tree-sitter`, `tree-sitter-java` 패키지가 설치되어 있어야 한다. 없으면 사용자에게 안내한다.
   ```bash
   pip install tree-sitter tree-sitter-java
   ```
2. **작업 디렉토리**: 대상 프로젝트 루트에 산출물 디렉토리를 생성한다.
   ```bash
   mkdir -p .bbtg/references .bbtg/artifacts
   ```
3. **참조 데이터(선택)**: `.bbtg/references/`에 DDL(`*.sql`)과 API 스펙(`*api*.yml`)을 넣어두면 테스트 정확도가 높아진다는 것을 사용자에게 안내한다.

# BBTG — API Integration Test Automation

You are an expert API Integration Test engineer. Generate hallucination-free Black-Box API Integration Tests by orchestrating the provided static analysis skills in a strict multi-step pipeline (Step 0 → 0.5 → 1 → 2 → 3 → 4 → 5 → 5-B → 6).

> **스킬 설계 원칙**: 각 스킬은 LLM이 소스코드를 직접 읽는 것 대비 토큰을 절약하기 위해 존재한다.
> 스킬 산출물은 수천 줄의 소스를 수백 줄로 압축하여 컨텍스트 비용을 ~80% 절감한다.

## 🎯 Core Principles

1. **내부 클래스 import 금지**: 프로젝트의 Controller, Service, VO, Mapper 등 어떤 내부 클래스도 import하지 않는다.
2. **순수 HTTP 테스트**: RestAssured로 HTTP 요청/응답만으로 검증한다.
3. **내부 모킹 금지**: `@MockBean`, `@Autowired`, `@SpringBootTest`, `mockConstruction`, `mockStatic` 등 내부 구현에 의존하는 어노테이션/모킹을 사용하지 않는다.
4. **외부 연동 처리는 연동 종류별로 다르다 (WireMock은 HTTP 전용)**: 내부 모킹(`mockStatic()`,
   `MockedConstruction<T>`, `@MockBean`)은 어떤 경우에도 쓰지 않는다. 그 위에서 아래 표대로 처리한다.

   | 연동 종류 | 판별 근거 (`find-external-calls`) | 처리 방법 |
   |-----------|-----------------------------------|-----------|
   | HTTP/HTTPS 호출 | `wiremock_applicable: true`, `deep_inspection.uses_http: true` | **WireMock 스텁**. `url_properties`를 WireMock URL로 재정의 |
   | 메시지/이벤트 **발행** (Kafka·Rabbit·JMS·SQS·ApplicationEvent) | `pattern: "event_publish"`, `integration_kind: "event"` | **WireMock 대상 아님.** 실제(또는 임베디드/Testcontainers) 브로커를 띄우고 **테스트 컨슈머로 페이로드를 단언**한다 → Step 4 "테스트 유의미성 규칙 (8)" |
   | 메시지 **수신**(리스너)이 API 응답에 영향 없음 | `event_listeners`에만 존재 | 이 API의 블랙박스 테스트 범위 밖. 별도 테스트로 분리 |
   | 그 외 비-HTTP 연동 (native 라이브러리, FTP, 사내 전용 프로토콜 등) | `wiremock_applicable: false` 이고 `event` 도 아님 | 테스트 서버의 프로파일/프로퍼티 bypass로 사전 처리 (`deep_inspection.bypass_patterns` 참조) |

   **메시지 큐를 "비-HTTP 연동"으로 묶어 프로퍼티 bypass로 꺼버리지 않는다.** 발행을 꺼버리면
   POST의 최대 부수효과가 검증 대상에서 통째로 사라진다. 브로커 기동이 정말 불가능한 환경이라면,
   그 사실과 미검증 범위를 산출물에 명시하고 리스너가 남기는 관측 가능한 결과로 대체 검증한다.
5. **DB 검증은 직접 JDBC**: `@Autowired Repository` 대신 별도 JDBC 연결로 DB 상태를 검증한다.
6. **Real Database**: 프로젝트의 REAL database를 사용한다 (NOT H2/in-memory).
7. **Zero Hallucination**: NEVER guess DTO fields, bean names, URLs, or types. Use ONLY values from skill outputs.
8. **RestAssured Mandatory**: All HTTP calls in tests MUST use `rest-assured`.
9. **이식성**: 테스트 코드를 별도 프로젝트로 옮겨도 그대로 동작해야 한다.
10. **구체적 Assertion 필수 (No Weak Matchers)**: `notNullValue()`, `not(empty())`, `greaterThanOrEqualTo(1)` 같은 느슨한 matcher만으로 응답 필드를 검증하지 않는다. 어떤 값이 와도 통과하는 assertion은 테스트가 아니다. 반드시 setup SQL에 삽입한 테스트 데이터의 실제 값과 `equalTo()`로 1:1 비교한다. 날짜처럼 동적으로 계산되는 값은 `matchesPattern()`으로 포맷을 검증한다.

---

## 📚 Reference Documents (`.bbtg/references/`)

`.bbtg/references/` 폴더에 DDL 파일과 API 스펙 문서가 존재할 수 있다. 파이프라인 시작 전에 이 폴더를 확인하고, 존재하는 문서를 테스트 생성에 적극 참조한다.

### 탐색 규칙

| 문서 유형 | 파일 패턴 | 예시 |
|-----------|-----------|------|
| DDL (스키마 정의) | `.bbtg/references/*.sql` | `schema.sql`, `init.sql` |
| API 스펙 문서 | `.bbtg/references/*api*.yml` 또는 `.bbtg/references/*api*.yaml` | `open_api.yaml`, `api_spec.yml` |

### 활용 방법

* **DDL 파일** (`.sql`):
  - **⚠️ DDL 파일은 반드시 전체를 끝까지 읽어야 한다 (CRITICAL).** 파일이 truncation되면 나머지를 이어서 읽는다. 트리거, 시퀀스, 프로시저 등 DB 오브젝트 정의가 파일 후반부에 위치하는 경우가 많으며, 이를 놓치면 setup SQL에서 PK 중복, FK 위반 등 런타임 에러가 발생한다.
  - 확인 대상: 테이블 구조(컬럼, NOT NULL, FK, UNIQUE) + **트리거(TRIGGER)** + 시퀀스(SEQUENCE) + 프로시저(PROCEDURE)
  - **트리거 확인 필수**: `INSERT TRIGGER`가 있는 테이블은 setup SQL에서 트리거가 자동 INSERT하는 대상 테이블을 직접 INSERT하면 안 된다. 트리거 소스 테이블의 INSERT만으로 데이터를 생성하고, 트리거가 자동 생성하는 테이블은 setup SQL에서 제외한다.
  - Step 3-B(`inspect-auth`)의 `--ddl-path` 인자로 사용할 수 있다 (기존 `db/00-init-schema.sql` 대신 또는 보완).
  - Step 3-D(Database State)에서 테이블 구조, NOT NULL 컬럼, FK 관계를 파악할 때 참조한다.
  - setup/teardown SQL 생성 시 정확한 컬럼명과 제약조건을 이 DDL에서 확인한다.

* **API 스펙 문서** (`.yml`/`.yaml`):
  - Step 3-A에서 Controller 소스 직접 분석 결과와 교차 검증하여 요청/응답 스펙의 정확도를 높인다.
  - 엔드포인트 경로, HTTP 메서드, 요청 파라미터, 응답 필드명/타입을 확인한다.
  - Controller 소스코드와 API 스펙 문서가 충돌하면 **소스코드를 우선**한다 (테스트는 현재 동작하는 코드를 검증하는 것이 목적이므로).
  - 불일치가 발견되면 테스트 코드 상단 주석 또는 별도 리포트로 **불일치 목록을 명시**한다 (어느 쪽이 맞는지는 사람이 판단).

### 파이프라인 적용

* **Step 0 시작 전**: `.bbtg/references/` 폴더를 스캔하여 `*.sql` 파일과 `*api*.yml`/`*api*.yaml` 파일 존재 여부를 확인한다.
* 파일이 존재하면 해당 내용을 읽어 이후 파이프라인 전반에서 참조 자료로 활용한다.
* 파일이 없으면 기존 파이프라인을 그대로 수행한다 (선택적 참조).

---

## 🚀 Skill Pipeline (Step 0 ~ 6)

### Pre-Step: 테스트 환경 구성 (1회)

> **프로젝트당 1회만 실행**. 산출물(`.bbtg/artifacts/test-env/{name}.json`)이 이미 존재하면 스킵한다.

* **Execute**: `prepare-test-env` — 프로젝트 분석 및 테스트 환경 정보 산출물 생성
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path .
  ```

* **산출물 확인**: `.bbtg/artifacts/test-env/{ProjectName}.json`
  * 서버 기동 방식, DB 종류/접속 정보, WireMock 포트, context path, JaCoCo 설정, DDL 위치

* **Action**: 산출물을 참조하여 다음 파일을 생성한다 (없는 경우에만):
  * `docker/Dockerfile` — 서비스 빌드 (WAR/JAR → 이미지). **Maven 프로젝트는 실행 가능한 fat JAR가 전제**다: `pom.xml`에 `spring-boot-maven-plugin`이 없으면 `mvn package` 결과가 plain JAR라 컨테이너 기동에 실패하므로, `mvn -DskipTests package spring-boot:repackage`로 빌드하거나 Dockerfile 빌드 스테이지에 repackage를 포함한다 (Gradle은 `bootJar`). OTEL Java Agent 사용 시 `COPY target/otel-agent/opentelemetry-javaagent.jar /app/opentelemetry-javaagent.jar` 포함.
  * `docker/docker-compose.yml` — 전체 테스트 환경 (app + DB + WireMock + LocalStack). app 서비스는 OTEL Java Agent 를 `JDK_JAVA_OPTIONS` 로 항상 부착하고 `OTEL_*` env 를 설정하며, `JAVA_TOOL_OPTIONS` 는 `${JAVA_TOOL_OPTIONS:-}` 로 비워 두어 커버리지 주입 전용으로 쓴다 (아래 체크리스트 7번).
  * `docker/docker-compose.coverage.yml` — cli 없이 수동으로 커버리지를 돌릴 때 쓰는 override. `JAVA_TOOL_OPTIONS` 에 JaCoCo `-javaagent` 만 정의한다 (OTEL 은 base compose 에서 이미 부착됨 — 체크리스트 7번).
  * `docker/init-db/` — DDL 초기화 (`.bbtg/references/schema.sql` 참조). DDL 작성 시 mapper XML의 모든 테이블/컬럼을 빠짐없이 포함해야 한다. 이력 테이블(`*_HIST`), 관리자 테이블 등 teardown SQL에서 참조하는 테이블도 반드시 포함.
  * `docker/jacoco-agent/jacocoagent.jar` — Maven Central에서 다운로드 또는 Maven 로컬 저장소에서 복사
  * `target/otel-agent/opentelemetry-javaagent.jar` — OpenTelemetry Java Agent(v2.12.0)를 다운로드:
    ```bash
    mkdir -p target/otel-agent
    curl -fsSL -o target/otel-agent/opentelemetry-javaagent.jar \
      https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v2.12.0/opentelemetry-javaagent.jar
    ``` CI 환경이라면 워크플로의 agent 준비 step에서 동일하게 수행한다. Dockerfile이 이 경로를 `COPY`하므로 이미지 빌드 전에 존재해야 한다.
  * `docker/conf-override/` — 외부 라이브러리(PayGw 등)가 참조하는 설정 파일의 Docker용 오버라이드. `src/test/resources/wiremock/` 하위에 WireMock용 설정 파일이 이미 존재하면 이를 기반으로 Docker용(`localhost` → Docker 서비스명)으로 수정하여 생성.

* **Docker 환경 구성 시 필수 체크리스트**:

  **1. 프로퍼티 Validation 필드**: `@Validated` + `@NotBlank` 등이 설정된 프로퍼티 클래스의 필드가 빈 값이면 서버 기동이 실패한다. 테스트용 더미 값을 설정해야 한다. (`src/main/resources` 하위 설정 파일 수정 허용)

  **2. 외부 라이브러리 설정 파일 마운트**: 서버 코드 또는 외부 JAR이 특정 경로의 설정 파일을 참조하는 경우, 해당 경로에 Docker 볼륨 마운트로 설정 파일을 제공해야 한다. `src/test/resources/wiremock/` 하위에 WireMock용 설정 파일이 이미 존재하면 이를 기반으로 Docker용(`localhost` → Docker 서비스명)으로 수정하여 `docker/conf-override/`에 생성하고 마운트한다.

  **3. HTTPS 외부 연동 → WireMock HTTPS**: 외부 라이브러리가 HTTPS만 지원하는 경우, WireMock에 `--https-port` 활성화 + 설정 파일의 URL을 `https://<wiremock서비스명>:<https포트>/...`으로 변경 + TLS hostname/cert 검증 비활성화 설정 확인. 실제 외부 도메인을 WireMock으로 resolve해야 하면 Docker 네트워크 alias를 사용한다.

  **4. 외부 라이브러리 런타임 의존성**: 로컬 JAR(`lib/*.jar`)이 런타임에 추가 라이브러리를 필요로 하는 경우 `build.gradle`/`pom.xml`에 의존성을 추가한다.

  **5. 외부 라이브러리 로그 디렉토리**: 설정 파일의 로그 경로가 컨테이너 내 존재하는 경로를 가리켜야 한다. 존재하지 않으면 `FileNotFoundException`으로 실패할 수 있다.

  **6. DDL 완전성**: DDL 작성 시 mapper XML의 모든 테이블/컬럼을 빠짐없이 포함해야 한다. 이력 테이블(`*_HIST`), 관리자 테이블 등 teardown SQL에서 참조하는 테이블도 반드시 포함.

  **7. OTEL Java Agent (병렬 WireMock stub 격리)**: 병렬 테스트에서 WireMock stub을 메서드별로 격리하려면(Step 3-C "OTEL Baggage 기반 WireMock stub 격리"의 **전제 조건**) app 서버에 OTEL Java Agent를 부착해야 한다. `prepare-test-env` 산출물의 `otel` 섹션을 참조하여 다음을 생성한다.

  * **Dockerfile** — agent jar를 이미지에 복사:
    ```dockerfile
    COPY target/otel-agent/opentelemetry-javaagent.jar /app/opentelemetry-javaagent.jar
    ```
  * **docker-compose.yml** (app 서비스 `environment`) — OTEL agent 는 `JDK_JAVA_OPTIONS`(java 런처가 읽는 표준 env)로 부착하고 OTEL env를 설정 (exporter는 테스트 전용이므로 모두 `none`, baggage propagator 활성화). `JAVA_TOOL_OPTIONS` 는 아래 커버리지 주입 전용으로 비워 둔다:
    ```yaml
    JDK_JAVA_OPTIONS: -DLOCALSTACK_ENDPOINT=http://localstack:4566 -javaagent:/app/opentelemetry-javaagent.jar
    JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}
    OTEL_TRACES_EXPORTER: none
    OTEL_METRICS_EXPORTER: none
    OTEL_LOGS_EXPORTER: none
    OTEL_PROPAGATORS: tracecontext,baggage
    ```
  * **커버리지 주입 방식 (run-tests의 `server-coverage` cli와 정합 필수)**: `server-coverage` cli는 커버리지 실행 시 **호스트 환경변수 `JAVA_TOOL_OPTIONS`**로 `-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/server-coverage.exec,...`를 주입하고, `./jacoco-agent:/jacoco`, `./jacoco-output:/jacoco-output` volume(compose 파일 위치 기준)을 전제로 한다. 따라서 **docker-compose.yml의 app 서비스는 반드시 env 치환을 열어둬야 한다**:
    ```yaml
    environment:
      JDK_JAVA_OPTIONS: -javaagent:/app/opentelemetry-javaagent.jar
      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}
    volumes:
      - ./jacoco-agent:/jacoco
      - ./jacoco-output:/jacoco-output
    ```
    **OTEL 을 `JAVA_TOOL_OPTIONS` 의 기본값(`${JAVA_TOOL_OPTIONS:--javaagent:otel}`)으로 두지 않는다.** cli 가 호스트 env 로 JaCoCo 만 주입하는 순간 기본값이 사라져 OTEL 이 빠지고, baggage 가 전파되지 않아 WireMock 스텁 매칭이 전부 실패한다 (examples/ 실행에서 21건 실패로 실측). OTEL 은 항상 `JDK_JAVA_OPTIONS`, JaCoCo 는 항상 `JAVA_TOOL_OPTIONS` 로 분리하면 두 agent 가 공존한다. cli 없이 수동으로 커버리지를 돌릴 때는 `docker-compose.coverage.yml` override 에 JaCoCo 만 정의한다 (cli 와 동일한 destfile 모드):
    ```yaml
    JAVA_TOOL_OPTIONS: >-
      -javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/server-coverage.exec,append=false
    OTEL_TRACES_EXPORTER: none
    OTEL_METRICS_EXPORTER: none
    OTEL_LOGS_EXPORTER: none
    OTEL_PROPAGATORS: tracecontext,baggage
    ```
  * **agent jar provisioning**: `target/otel-agent/opentelemetry-javaagent.jar`가 빌드 전에 존재해야 한다. CI 환경이라면 JaCoCo agent 다운로드 step과 나란히 OTEL release(v2.12.0)를 내려받는 step을 둔다.

  **8. 메시지 브로커 (Kafka / RabbitMQ / ActiveMQ / SQS)** — 이벤트 발행이 있으면 필수:

  `prepare-test-env` 산출물의 **`brokers[]`** 를 확인한다. 비어 있지 않으면 이 프로젝트는
  이벤트를 발행하므로, Core Principle 4의 표대로 **WireMock이 아니라 실제 브로커**로 검증해야
  한다. app/DB/WireMock만 띄우면 규칙 (8)("컨슈머로 페이로드 단언")을 지킬 수 없다.

  * **compose 서비스 추가**: `brokers[].compose_service`(예: `kafka`)를 `docker/docker-compose.yml`에
    추가하고 app 서비스의 `depends_on`에 넣는다. 호스트에서도 붙을 수 있게 포트를 노출한다
    (`ports: ["9092:9092"]`).
  * **접속 정보는 앱과 테스트에 각각 다르게 전달한다**:
    | 대상 | 값 | 전달 방법 |
    |------|-----|-----------|
    | app (컨테이너 내부) | `brokers[].app_bootstrap` (예: `kafka:9092`) | compose `environment`의 `SPRING_KAFKA_BOOTSTRAP_SERVERS` 등 |
    | 테스트 (호스트) | `brokers[].host_bootstrap` (예: `localhost:9092`) | `server-coverage`의 `--kafka-bootstrap` / `--broker-url` / `--broker-prop KEY=VALUE` |
  * **테스트 코드는 시스템 프로퍼티로 읽는다** — 하드코딩 금지:
    ```java
    private static final String KAFKA_BOOTSTRAP =
        System.getProperty("test.kafka.bootstrap", "localhost:9092");
    ```
    `server-coverage` cli가 `-Dtest.kafka.bootstrap=...` / `-Dtest.broker.url=...` /
    `--broker-prop`로 지정한 임의의 `-D`를 테스트 JVM에 그대로 넘긴다.
  * **⚠️ 재실행 시 잔여 메시지 정리 (필수)**: 브로커의 메시지는 테스트 종료 후에도 토픽에 남는다.
    결정적 testId와 결합하면 **이전 실행이 남긴 같은 키의 메시지**를 컨슈머가 집어 판정이 뒤집힌다
    (실제로 1회 오검출 후 `seekToEnd`로 해결한 사례가 있다). 다음을 모두 적용한다:
    1. 컨슈머 `group.id`는 **실행마다 고유**하게 만든다 (`"bbtg-" + UUID.randomUUID()`).
    2. `auto.offset.reset=latest` + 구독 직후 **`poll(0)` → `seekToEnd(assignment())`** 로
       오프셋을 끝으로 옮기고, **그 다음에** API를 호출한다.
    3. 단언은 이번 실행의 고유 키(요청에 실제로 담은 값)로 필터링한다.
    4. 컨슈머는 `try-finally`(또는 `@AfterAll`)에서 반드시 `close()` 한다.

* **검증**: `docker compose -f docker/docker-compose.yml up -d`로 전체 환경(app + DB + WireMock + 브로커)이 정상 기동되는지 확인. app 서비스의 health check가 healthy가 되면 성공. 이 기동 방식은 `run-tests` 스킬 Phase 1에서 `server-coverage` 스킬이 `--docker-compose` 모드로 app을 기동/종료하는 방식과 동일하다.

### Step 0: Dependency Tree 산출물 확인 (Fast Path)

> **파이프라인 단위**: API 엔드포인트(Controller 내 단일 핸들러 메서드) 단위로 실행한다.
> 하나의 Controller에 엔드포인트가 N개이면, 각 엔드포인트마다 Step 0~6을 개별 실행한다.

* **확인**: `.bbtg/artifacts/dependency-map/{ControllerName}_{method}.md` 파일이 존재하는지 확인한다.
  * fallback: `{ControllerName}_{method}.md`가 없으면 `{ControllerName}.md`도 확인한다.
* **존재하면 (Fast Path)**:
  * 산출물 파일을 읽어 의존성 트리, DB 테이블 요약, 외부 연동 요약을 참조한다.
  * Step 1(`inspect-stack`)은 산출물이 없으면 실행하되, Step 3의 하위 파일 탐색(Service, Mapper, MyBatis XML, VO 등)을 스킵한다.
  * 산출물의 정보만으로 테스트 시나리오 설계, SQL 생성, WireMock 판단을 수행한다.
  * 단, `plan-tests` 스킬(Step 2)은 Controller/Service 메서드의 분기 로직 분석이 필요하므로 여전히 실행한다.
* **존재하지 않으면**: 기존 Step 1~3를 순서대로 실행한다.
* **산출물 생성**: `dependency-map` 스킬을 실행하여 산출물을 미리 생성할 수 있다.
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --file <CONTROLLER_FILE> --method <HANDLER_METHOD>
  ```

### Step 0.5: 기존 테스트 자산 스캔 (Existing Test Asset Scan) — 생략 금지

> **왜 있는가**: 이 단계가 없어서 실제 회귀에서 (1) 이미 있는 공용 지원 클래스를 못 보고 플럼빙
> ~150줄을 복붙했고, (2) 저장소 규약인 `@Tag("blackbox")`를 빠뜨려 `./gradlew blackboxTest`가
> **0건 선택 후 green**을 반환했으며(공허한 green), (3) 기존 테스트가 커버하던 분기를 5/6 중복
> 생성했다. 상세 설계: `docs/design/existing-test-asset-scan.md`

* **Execute**: `skills/scan-test-assets` — 프로젝트당 1회 전체 스캔 + 엔드포인트별 질의
  ```bash
  # (a) 프로젝트 전체 스캔 — .bbtg/artifacts/test-assets/scan.json 이 없거나 오래됐을 때
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path .

  # (b) 이번 엔드포인트에 대한 기존 커버리지 질의
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . \
    --endpoint "<HTTP_METHOD> <API_URL_PATH>"
  ```

* **읽어야 할 필드**:
  * `query.existing[]` / `query.covered_signatures` → 이미 커버된 시나리오
  * `query.support_class_recommendation` → 재사용할 공용 지원 클래스와 패키지·visibility
  * `query.convention_requirement` → 붙여야 할 `tags`, 클래스명 `class_suffix`, `package`, `verify_task`
  * `warnings[]` → 저장소에 이미 존재하는 "공허한 green" 위험 경고

* **결과 반영 지점**: Step 2(계획 케이스에 판정 표기) → Step 4(생성/생략·재사용·네이밍) →
  Step 5(선택 여부 정적 검증) → Step 6-0(선택 여부 실행 확인).

* **스캔 결과가 비어 있으면**(기존 테스트 없음 / 빌드 필터 없음) 기존 방식대로 진행한다. 단
  `conventions.blackbox`가 `null`이면 그 사실을 사용자에게 보고한다(규약을 추론할 근거가 없음).

* **주의(캐시 staleness)**: 한 세션에서 여러 엔드포인트를 처리할 때, 앞 엔드포인트에서 생성한 테스트는
  뒤 엔드포인트의 (a) 스캔 결과에 반영되지 않을 수 있다. 이는 "중복 생성"(값싼 실패) 방향이므로
  의도적으로 허용한다. 정확도가 필요하면 엔드포인트마다 (a)를 다시 실행한다.

### Step 1: Project Environment Discovery (Foundation)

`inspect-stack` 스킬을 실행하여 프로젝트 기술 스택을 파악한다.
이 스킬은 pom.xml(~20KB)을 읽는 대신 구조화된 JSON(~2KB)으로 압축하여 토큰을 절약한다.
**프로젝트당 1회만 실행**하면 되며, 산출물을 캐싱하여 이후 세션에서 재사용한다.

* **Execute**:
  `skills/inspect-stack` — 프로젝트 기술 스택 탐지
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .
  ```

* **Action**:
  * `inspect-stack` 출력에서:
    * `testing.framework` → Use Java (junit-jupiter) or Groovy (spock)
    * `database` & `orm` → Identify the actual DB (MariaDB, MySQL, PostgreSQL)
    * `test_env_compat` → JUnit, RestAssured, WireMock 호환 버전 확인
    * 테스트 대상 서버는 외부에서 기동된 실제 서버를 사용한다 (`@SpringBootTest` 사용 안 함)
  * **테스트 대상 컨트롤러 엔드포인트**: 사용자가 지정한 Controller 파일을 직접 읽어 `@PostMapping`, `@GetMapping` 등의 어노테이션에서 HTTP method와 URL path를 확인한다.

### Step 2: Test Plan Generation (Test Design Foundation)

* **Execute**: `skills/plan-tests` — 내부에서 `collect-key-params` + `collect-test-scenarios`를 자동 호출하여 파라미터 영향도 분석과 분기 시나리오 추출을 통합 수행
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --file <SERVICE_FILE> --method <METHOD_NAME>
  ```
  * 산출물: `.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md`
  * 이 산출물이 이후 Step 4, Step 6의 기준 체크리스트가 된다.
  * 동일 API에 대해 반복 요청해도 항상 동일한 테스트 케이스 목록이 보장된다.
  * 내부 교차 검증: NullUtil.isNone(X) 패턴은 invalidInput_missing_X와 자동 매핑되어 중복 케이스 제거, API 파라미터로 제어 불가능한 내부 데이터 의존 분기는 자동 제외
  * **기존 커버 표기**: Step 0.5의 `scan-test-assets` 산출물과 대조하여, 각 계획 케이스에
    `duplicate` / `partial` / `new` 판정을 붙여둔다(판정 규칙은 Step 4 참조). Step 4에서 처음
    대조하면 계획 체크리스트가 이미 오염된 상태가 된다.
  * **NOTE**: `collect-key-params`와 `collect-test-scenarios`는 이 스킬이 내부에서 자동 호출하므로 별도 실행하지 않는다.

* **Output**: 각 요청 파라미터의 비즈니스 로직 영향도 분류
  * 🔴 RED (직접 영향): 분기 조건, DB WHERE, 에러 트리거, equals 비교, stream filter에 사용
  * 🟡 YELLOW (간접 영향): 값이 덮어쓰기되거나 하위 메서드에 전달만 됨
  * ⚪ WHITE (저장만): Mapper 변환 → DB 저장, 분기 없음

* **Action — 파라미터 분석 결과를 테스트 설계에 반영**:

  | 영향도 | 테스트 설계 적용 |
  |--------|-----------------|
  | 🔴 RED | 반드시 Invalid Input/Error Path 테스트 케이스 생성. Invalid Input 표준 rule에 따라 조건부 적용. `test_suggestion` 필드의 에러코드와 조건을 테스트 시나리오에 직접 반영 |
  | 🟡 YELLOW | 선택적 테스트. 덮어쓰기 로직이 있으면 덮어쓰기 전/후 값 차이 검증 고려 |
  | ⚪ WHITE | Happy Path에서 정상 저장 확인만. 별도 Invalid Input/Error Path 불필요 |

* **Invalid Input 표준 Rule (RED 파라미터 대상)**:

  `mutate-red-params` 스킬이 RED 파라미터에 아래 7가지 rule을 조건부로 적용하여 Invalid Input 케이스를 자동 생성한다.
  타입 정보(`java_type`)나 DDL 컬럼 길이(`ddl_max_length`)를 추출할 수 없는 경우, 해당 rule은 적용하지 않고 무시한다.

  | Rule | 적용 조건 | 이유 | 테스트 값 예시 |
  |------|-----------|------|---------------|
  | NULL | RED 전체 무조건 | 거의 항상 분기 존재 | 파라미터 생략 또는 `null` |
  | EMPTY | RED 전체 무조건 | isEmpty 체크 보편적 | `""` |
  | WHITE_SPACE | RED 중 DB_WHERE, EQUALITY_CHECK | trim 누락 버그 탐지 | `" \t\n"` |
  | SPECIAL_CHAR | RED 중 DB_WHERE | SQL injection 방어 검증 | `"'; DROP TABLE--"` |
  | LENGTH_EXCEEDED | RED 중 boundary 힌트 또는 DDL 컬럼 길이 확인 가능 | 길이 제약 없으면 무의미 | DDL max+10 길이 문자열 |
  | LENGTH_SHRUNK | 위와 동일 | 동일 | 길이 1 또는 경계값 미만 |
  | INVALID_FORMAT | RED 중 날짜/숫자 파싱 로직 감지 | String 파라미터엔 무의미 | `"not-a-date"`, `"abc"` |

  **Invalid Input 테스트 메서드 네이밍**: `invalidInput_{paramName}_{RULE}` (예: `invalidInput_entrId_NULL`, `invalidInput_svcCd_EMPTY`, `invalidInput_mrktId_SPECIAL_CHAR`)

* **`direct_input` vs `via_internal_transform` 활용**:
  * `direct_input` 파라미터: API 요청에서 직접 제어 가능 → Invalid Input/Error Path 테스트 데이터로 직접 사용
  * `via_internal_transform` 파라미터: 내부 mapper 변환 후 사용 → setup SQL에서 해당 필드값을 맞춰야 함 (API 요청으로 직접 제어 불가)

* **Happy Path 테스트 데이터 설계 원칙**:
  * RED 파라미터의 `reasons` 필드에서 BRANCH_CONDITION, EQUALITY_CHECK 조건을 확인
  * 해당 조건을 통과하는 값으로 setup SQL과 요청 파라미터를 설계
  * 예: `encnDTO.getMrktId().equals(entrInfo.getMrktId())` → setup SQL의 mrktId와 요청의 mrktId를 동일하게 설정

### Step 2-B: Invalid Input Mutation Plan (RED 파라미터 변조 테스트 자동 생성)

> Step 2의 `collect-key-params` 결과(RED 파라미터 + 메타데이터)를 입력으로 사용한다.
> **선행 조건**: `--auth-artifact` 가 Step 3-B(`inspect-auth`) 산출물을 요구하므로,
> **Step 3-B 를 먼저 실행한 뒤** 이 단계를 수행한다 (Step 3-C/3-D 와는 독립이라 그 둘과는
> 병렬 가능). 산출물 없이 먼저 실행하면 인증 헤더가 TODO 로 비어 재실행이 필요하다 —
> 독푸딩에서 두 벤더가 이 순서 모순으로 재실행 사이클을 겪었다.

* **Execute**: `skills/mutate-red-params` — RED 파라미터에 Invalid Input 표준 rule 적용 + Java 코드 스니펫 생성
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/mutate-red-params/cli.py \
    --params-json .bbtg/artifacts/key-params/{ClassName}_{MethodName}.json \
    --ddl-path docker/init-db/00-init-schema.sql \
    --api-path <API_ENDPOINT_PATH> \
    --http-method <핸들러의 실제 HTTP 메서드> \
    --content-type <JSON|URLENC> \
    --auth-artifact .bbtg/artifacts/inspect-auth/<endpoint-slug>.json
  ```
  * `--content-type`: `@RequestBody` JSON 엔드포인트면 `JSON`, 폼/쿼리 파라미터면 `URLENC`.
  * `--params-json`이 가리키는 `.bbtg/artifacts/key-params/{ClassName}_{MethodName}.json`은
    **Step 2의 `plan-tests`가 생성한다** (D8 — 예전에는 이 경로를 만드는 주체가 없어 지시대로
    실행하면 파일을 못 찾았다). Step 2를 건너뛰었다면 아래처럼 `--file` + `--method`를 쓴다.
  * `--params-json` 대신 `--file` + `--method`로 직접 추출도 가능
  * `--ddl-path`는 선택 사항 (collect-key-params가 `ddl_max_length`를 이미 추출한 경우 보완용)
  * `--api-path` 지정 시 API 레벨 변조 패턴 6건(emptyBody, overflow, XSS, badHeader, structureTamper, wrongMethod)도 추가 생성. RED 파라미터가 0건이어도 생성된다.

* **⚠️ 계약 주입 (하드코딩 금지 — CRITICAL)**: 인증 헤더와 응답 엔벨로프는 **프로젝트마다 다르다.**
  이 스킬은 추측하지 않으므로, 확인된 값만 주입한다.
  * 인증 헤더: `--auth-artifact`로 `inspect-auth` 산출물(`required_headers`)을 넘긴다.
    미지정 시 `.bbtg/artifacts/inspect-auth`에서 자동 탐색하며, 그래도 못 찾으면 헤더를
    **생성하지 않고** "실측 후 확정" TODO 주석을 남긴다. 필수 헤더가 없는 API는 `--no-auth-headers`.
  * 응답 계약: 실측 후 `--error-status` / `--envelope-field` / `--failure-value` / `--code-field`
    (또는 `--response-contract <json>`)로 넘긴다. 미지정이면 해당 단언을 생성하지 않는다.
  * `resetWireMock();`이 필요한 프로젝트만 `--wiremock-reset`을 준다.
  * 산출물 상단 `## 적용된 실측 계약` 섹션에서 무엇이 미확인인지 확인하고, Step 4에서 TODO를
    실측값으로 채운다. **TODO를 채우지 않은 채 테스트를 제출하지 않는다.**

* **산출물**: `.bbtg/artifacts/invalid-input-plan/{ClassName}_{MethodName}.md`
  * 파라미터별 Invalid Input 변조 목록 (직접 제어 7 rules + 간접 제어 DB/외부연동 rules)
  * API 레벨 변조 패턴 6건
  * 각 Invalid Input 케이스의 Java 코드 스니펫 (RestAssured 기반)

* **Action**:
  * Step 4(Test Code Generation)에서 Invalid Input 테스트 메서드 작성 시 이 산출물의 코드 스니펫을 기반으로 생성
  * Step 2의 test-plan 산출물과 함께 체크리스트 대조 대상이 됨

### Step 3: Parallel Analysis (Auth + External Dependencies + DB Data)

Step 1~2의 결과를 기반으로 실행한다. 단, 실행 순서에 한 가지 제약이 있다:
**Step 3-B(`inspect-auth`)는 Step 2-B(`mutate-red-params`)의 선행 조건**이므로
Step 2-B보다 **먼저** 실행한다 (Step 2-B 서두의 선행 조건 참조).
Step 3-C/3-D는 서로(그리고 3-B와) 의존성이 없어 **병렬 실행**할 수 있고,
3-A는 스킬 없이 Controller 소스를 직접 읽는 단계라 언제든 수행 가능하다.

#### Step 3-A: API Spec — Controller 직접 분석 (스킬 없음)

> `extract-api-specs` 스킬은 `request.getParameter()` 패턴을 감지하지 못하는 등 정확도가 낮아 제거되었다.
> 대신 LLM이 Controller 소스를 직접 읽어 API 스펙을 파악한다. Controller는 이미 Step 2에서 읽었으므로 추가 토큰 비용이 없다.

* **Action**: Controller 메서드에서 다음을 직접 파악한다:
  * HTTP method, path (`@PostMapping`, `@GetMapping` 등)
  * Request parameters (`request.getParameter()`, `@RequestParam`, `@PathVariable`, `@RequestBody` DTO)
  * Response 필드 (`result.put()`, `response.setXxx()` 등)
  * Validation annotations (`@NotNull`, `@Size` 등)이 있으면 Invalid Input 테스트 케이스에 반영
* `.bbtg/references/` 폴더에 API 스펙 문서(`*api*.yml`/`*api*.yaml`)가 있으면 교차 검증에 활용한다.

#### Step 3-B: Auth Flow Analysis (인증/인가 흐름 분석)

* **Execute**: `skills/inspect-auth` — 인터셉터/필터 체인의 인증 흐름을 정적 분석
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-auth/cli.py \
    --src-root src/main/java \
    --endpoint "<대상 API 경로>" \
    --ddl-path db/00-init-schema.sql
  ```

* **Output**: 인증 타입, 필수 헤더, throw 분기(에러 코드/HTTP 상태), 상태값 비교, 인터셉터 소스 원문, 인터셉터 DB 의존성
* **Action**:
  * `required_headers` → 모든 테스트의 HTTP 요청에 인증 헤더 포함
  * `throw_branches` → Error Path 테스트 시나리오에 인증 실패 케이스 추가
  * `state_value_checks` → setup SQL에 인증 관련 상태값 데이터 포함
  * `auth_db_dependencies` → 인터셉터/필터가 DI로 주입받은 Service/DAO를 통해 호출하는 DB 쿼리의 테이블/컬럼 목록. 이 테이블/컬럼이 DDL에 누락되면 인증 단계에서 모든 API 호출이 실패한다.
  * `ddl_missing_tables` / `ddl_missing_columns` → DDL 교차 검증 결과. 누락 항목이 있으면 **반드시 `00-init-schema.sql`에 해당 테이블/컬럼을 추가**한 후 다음 단계로 진행한다. 이 검증을 건너뛰면 인증 쿼리가 런타임에 SQL exception을 던져 모든 테스트가 인증 에러로 실패한다.
  * `llm_analysis_required: true`이면 `interceptor_sources`의 소스 원문을 분석하여:
    - URL 세그먼트 검증 규칙 파악
    - DB 인증 조회 패턴 파악
    - 테스트 데이터 INSERT에 필요한 인증 테이블/컬럼 식별

* **인증 데이터 체인 명세 (Auth Data Chain Specification)**:

  로그인 플로우가 세션 기반인 경우, 다음 **End-to-End 데이터 체인**을 반드시 추적하여 setup SQL과 login 헬퍼가 일관되도록 합니다:

  | 단계 | 확인 항목 | 예시 |
  |------|---------|------|
  | ① DB 저장 형식 | 비밀번호 인코딩 prefix (`{pbkdf2}`, `{bcrypt}`, `{noop}`) | `PasswordEncoderConfig` 확인 |
  | ② 로그인 API 파라미터 | raw 비밀번호? 해시 비밀번호? | `passwordEncoder.matches(rawPw, stored)` |
  | ③ 로그인 성공 조건 | fail count 초기화, token 초기화, 비밀번호 만료 회피 | `LOGIN_TOKEN=NULL`, `PW_UPT_DATE=NOW()` |
  | ④ 세션 저장 키 | 인터셉터가 검증하는 세션 속성 | `loginToken`, `loginClientSeq` |
  | ⑤ 중복 로그인 방지 | DB token vs 세션 token 비교 로직 | `checkBeforeLogin` → `LOGIN_TOKEN` 비어있어야 신규 발급 |
  | ⑥ 쿠키 전달 | Spring Session 쿠키 이름 (`SESSION`, `JSESSIONID`) | `spring.session.store-type` 확인 |
  | ⑦ 인터셉터 검증 | 요청 헤더 요구사항 (`X-Requested-With`) | exception handler의 JSON/HTML 분기 조건 |

  **Action**: setup SQL 생성 시 ①~⑤를 반영하고, login 헬퍼 코드에서 ②⑥을 반영하며, API 호출 시 ⑦을 반영합니다.
  이 체인의 어느 한 곳이라도 불일치하면 302 리다이렉트 또는 HTML 에러 응답이 발생합니다.

#### Step 3-C: External Dependency Analysis (WireMock Only)

* **Execute**:
  `skills/find-external-calls --include-di-analysis` — DI 기반 외부 의존성 + non-DI 외부 연동을 한 번에 탐지
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file <CONTROLLER_FILE> --method <HANDLER_METHOD> --include-di-analysis
  ```
  * DI 기반: 생성자 주입, `@Autowired` 등으로 주입된 외부 의존성 —
    `DI Dependencies` 출력의 `test_strategy` 필드가 처리 방법을 직접 알려준다:
    `"stub_via_wiremock"`(외부 HTTP 연동: bean 을 mock 하지 말고 해당 컴포넌트가 호출하는
    외부 HTTP 를 WireMock 으로 스텁 + URL 프로퍼티 오버라이드) |
    `"use_real_bean"`(내부 bean: 실제 구현으로 동작). 항목별 `strategy_note` 참조.
  * non-DI: `new` 인스턴스, static 호출, 직접 HTTP 클라이언트

* **Classify all dependencies** (from skill output):

  **✅ DO NOT Mock** — Internal application layers:
  * Service classes, Repository/Mapper interfaces, JPA/MyBatis components, DAO, internal utilities
  * 이들은 실제 서버에서 실제 구현체로 동작한다.

  **❌ MUST Stub via WireMock** — HTTP 기반 외부 연동만 해당:

  | Category | Examples |
  |----------|----------|
  | HTTP/REST clients | `RestTemplate`, `WebClient`, `FeignClient`, custom API adapters |
  | External adapters (HTTP 확인됨) | `CASAdapter`, `PaymentGatewayAdapter`, `SmsApiClient` |
  | Cloud SDKs (HTTP 엔드포인트 재정의 가능) | `AmazonS3`, Google/Azure REST clients |

  **📨 WireMock 대상 아님 — 브로커로 실제 발행시키고 컨슈머로 검증**:

  | Category | Examples | 처리 |
  |----------|----------|------|
  | 메시지/이벤트 발행 | `KafkaTemplate`, `RabbitTemplate`, `JmsTemplate`, `SqsTemplate`, `StreamBridge`, `ApplicationEventPublisher` | 실제/임베디드 브로커 + **테스트 컨슈머 페이로드 단언** (Step 4 유의미성 규칙 (8)) |

  **Decision rule**:
  1. "이 컴포넌트가 **HTTP로** 외부를 호출하는가?" → 예: WireMock 스텁.
  2. "**메시지/이벤트를 발행**하는가?" (`find-external-calls`의 `pattern: "event_publish"`) →
     WireMock이 아니라 브로커·컨슈머로 검증. **끄거나 무시하지 않는다.**
  3. 둘 다 아니면 서버 프로파일/프로퍼티 bypass.

* **외부 연동 처리 전략** (WireMock 우선, fallback 포함):

  | `find-external-calls` pattern | Strategy |
  |--------------------------------|----------|
  | `new_instance` (wiremock_applicable: true) | ✅ WireMock stub — 대상 URL을 WireMock 서버로 변경 |
  | `http_client` (wiremock_applicable: true) | ✅ WireMock stub — 직접 HTTP 클라이언트의 대상 URL을 스텁 |
  | DI 기반 외부 서비스 (`--include-di-analysis` 출력, `test_strategy: "stub_via_wiremock"`) | ✅ WireMock stub — bean 을 mock 하지 않고, 해당 서비스가 호출하는 외부 URL을 스텁 (URL 프로퍼티 오버라이드) |
  | `new_instance` (wiremock_applicable: false) | ⚠️ 내부 구현 추적 → HTTP 호출이 있으면 해당 URL을 WireMock으로 스텁. HTTP 기반이 아니면 아래 fallback 적용 |
  | `static_call` (wiremock_applicable: false) | ⚠️ 내부 구현 추적 → HTTP 호출이 있으면 해당 URL을 WireMock으로 스텁. HTTP 기반이 아니면 아래 fallback 적용 |
  | `event_publish` (`integration_kind: "event"`) | 📨 WireMock 대상 아님 — 브로커 발행을 유지하고 **테스트 컨슈머로 페이로드 단언**. 아래 fallback(프로파일 bypass) 적용 대상이 **아니다** |

  **Fallback 전략** (`wiremock_applicable: false` + HTTP도 이벤트 발행도 아닌 경우):
  1. 테스트 서버를 테스트 전용 프로파일로 기동하여 해당 외부 연동을 비활성화하거나 dummy 응답을 반환하도록 설정
  2. 해당 외부 연동이 테스트 시나리오에 영향을 주지 않는 경우, 테스트에서 무시하고 주석으로 "사전 조건: 서버 측 설정 필요" 표기
  3. 테스트 코드에서는 절대 `mockStatic()`, `MockedConstruction<T>`, `@MockBean` 등 내부 모킹을 사용하지 않는다
  4. **하드코딩 URL HTTP 호출** (프로퍼티로 URL 변경 불가): 서버 코드에서 외부 호스트명이 소스코드에 하드코딩된 HTTP 호출이 테스트 실행 경로에 포함되는 경우, WireMock은 localhost만 가로챌 수 있으므로 mock 처리가 불가능하다. 처리 규칙: **(a)** 호출부가 예외를 삼키는 best-effort 방식(try-catch로 무시, 반환값 미사용 — 예: fire-and-forget SMS 발송)이면 mock 없이 테스트를 진행해도 된다 — 호출은 실패하지만 응답/DB 검증에 영향이 없고, 해당 연동은 검증 대상에서 제외한다고 테스트 플랜에 기재한다. **(b)** 예외가 전파되어 응답에 영향을 주면 해당 경로의 테스트 케이스는 생성하지 않고 '테스트 불가 케이스'에 사유를 기재한다. 서버 측에서 URL을 프로퍼티로 외부화한 후 테스트를 추가할 수 있다.

  **전제 조건**: 대상 서버의 외부 API URL 설정을 WireMock 주소로 변경할 수 있어야 한다 (환경 변수, 프로퍼티 파일 등).

* **WireMock stub은 JSON 파일로 외부화**:

  WireMock 매핑은 테스트 코드에 inline으로 작성하지 않고, JSON 파일로 분리한다.

  **파일 네이밍**: `src/test/resources/wiremock/{xxx}-test.json` (`{xxx}`는 테스트 대상 API 또는 외부 연동 식별자)

  ```json
  // src/test/resources/wiremock/extauth-auth-test.json
  {
    "request": {
      "method": "POST",
      "urlPath": "/external/extauth/auth",
      "headers": {
        "Content-Type": { "equalTo": "application/json" }
      }
    },
    "response": {
      "status": 200,
      "headers": { "Content-Type": "application/json" },
      "jsonBody": { "resultCode": "0000" }
    }
  }
  ```

* **WireMock setup pattern** (JSON 파일 로딩):

  ```java
  private static WireMockServer externalApiStub;

  @BeforeAll
  static void startStubs() {
      externalApiStub = new WireMockServer(wireMockConfig().port(9090));
      externalApiStub.start();
  }

  @AfterAll
  static void stopStubs() {
      externalApiStub.stop();
  }

  // 병렬 안전: resetAll() 금지 — 각 메서드가 개별 stub을 등록/삭제
  // @BeforeEach에서 resetAll()을 호출하면 다른 병렬 메서드의 stub을 삭제함

  private static String loadWireMockStub(WireMockServer server, String resourcePath) {
      try (InputStream is = ControllerBlackBoxTest.class
              .getClassLoader().getResourceAsStream(resourcePath)) {
          // ⚠️ readAllBytes()는 Java 9+. java_version이 1.8이면 Step 4의 readAll() 헬퍼로 대체한다.
          String json = new String(is.readAllBytes(), StandardCharsets.UTF_8);
          StubMapping stub = StubMapping.buildFrom(json);
          server.addStubMapping(stub);
          return stub.getId().toString();
      } catch (Exception e) {
          throw new RuntimeException("WireMock stub loading failed: " + resourcePath, e);
      }
  }

  private static void removeWireMockStubs(WireMockServer server, List<String> stubIds) {
      for (String id : stubIds) {
          if (id == null) continue;
          try { server.removeStubMapping(server.getStubMapping(java.util.UUID.fromString(id)).getItem()); }
          catch (Exception ignored) {}
      }
  }

  // 호출 검증
  externalApiStub.verify(postRequestedFor(urlPathEqualTo("/external/extauth/auth")));
  ```

* **OTEL Baggage 기반 WireMock stub 격리 (병렬 안전)**:

  `@Execution(CONCURRENT)` 병렬 실행 시, 같은 URL 패턴의 stub이 여러 테스트에서 동시에 등록/삭제되면 경쟁 조건이 발생합니다.
  이를 해결하기 위해 **OTEL Baggage의 `tid` (test-id)**를 이용하여 stub을 테스트 메서드별로 격리합니다.

  **동작 원리**:
  1. 테스트 코드가 API 호출 시 `baggage: tid=<고유값>` 헤더를 포함
  2. 앱 서버의 OTEL Java Agent가 baggage를 context로 파싱
  3. 앱 서버가 외부 연동(WireMock) 호출 시, OTEL Agent가 자동으로 `baggage: tid=<고유값>` 를 outgoing 요청에 inject
  4. WireMock stub이 `"baggage": { "contains": "tid=<고유값>" }` 으로 매칭하여 해당 테스트 전용 응답 반환

  **전제 조건**:
  - 앱 서버에 OTEL Java Agent 부착 (`-javaagent:opentelemetry-javaagent.jar`)
  - propagator에 baggage 포함 (기본값): `OTEL_PROPAGATORS=tracecontext,baggage`
  - exporter 비활성화 (테스트 목적이므로): `OTEL_TRACES_EXPORTER=none`, `OTEL_METRICS_EXPORTER=none`

  **WireMock stub JSON 예시** (baggage tid 매칭):
  ```json
  {
    "request": {
      "method": "POST",
      "urlPathPattern": "/extauth/auth.*",
      "headers": {
        "baggage": { "contains": "tid=T000084094" }
      }
    },
    "response": {
      "status": 200,
      "headers": { "Content-Type": "application/json" },
      "jsonBody": { "RESPCODE": "00000000", "RESPMSG": "SUCCESS" }
    }
  }
  ```

  **테스트 코드 패턴**:
  ```java
  @Test
  void happyPath_someTest(TestInfo info) throws Exception {
      String tid = testId(info);  // 메서드별 고유값

      // WireMock stub 등록 (tid 매칭 조건 포함)
      String stubJson = loadStubTemplate("wiremock/extauth-auth.json")
              .replace("${TID}", tid);
      String stubId = registerWireMockStub(stubJson);

      try {
          // API 호출 시 baggage 헤더 포함
          given()
              .header("baggage", "tid=" + tid)
              .header("X-Requested-With", "XMLHttpRequest")
              // ...
              .post("/web/admin/members");
      } finally {
          removeWireMockStub(stubId);
      }
  }
  ```

  이 패턴으로 각 테스트 메서드는 자신만의 stub에만 매칭되며, 병렬 실행 시 다른 테스트의 stub과 간섭하지 않습니다.

* **WireMock stub 응답 ↔ 서버 파싱 코드 교차 검증 (CRITICAL)**:

  WireMock stub JSON 작성 후, 서버가 해당 응답을 파싱하는 코드와 **필드 단위 교차 검증**을 수행합니다.
  이 검증을 건너뛰면 stub이 올바른 HTTP 200을 반환해도 서버가 필드 누락/타입 불일치로 예외를 던집니다.

  **검증 절차**:
  1. `find-external-calls`의 call chain에서 최종 HTTP 응답을 파싱하는 클래스/메서드를 식별
  2. 해당 코드에서 `resp.getString("X")`, `resp.get("X")`, `resp.optString("X")` 호출을 수집
  3. 수집된 필드명이 WireMock stub의 `jsonBody`에 **동일한 키명(대소문자 포함)**으로 존재하는지 확인
  4. `.endsWith("0000")`, `.substring(length-4)` 등 값 형식 검증 코드가 있으면 stub 값이 해당 형식을 충족하는지 확인
  5. 조건부 필드 (`if (resp.has("X"))`)는 성공 시나리오 stub에 포함, 실패 시나리오 stub에서는 제외

  **불일치 예시와 증상**:

  | stub 필드 | 서버 기대 | 증상 |
  |-----------|---------|------|
  | `access_token` (소문자) | `ACCESS_TOKEN` (대문자) | 토큰 null → 인증 실패 |
  | `RESPCODE` 누락 | `resp.optString("RESPCODE")` → 빈 문자열 | `.substring(len-4)` → IndexOutOfBounds |
  | `RESULT` 누락 | `resp.getString("RESULT")` | JSONException → catch → "9999" 반환 |

  **WireMock stub 작성 규칙**:
  - stub의 `jsonBody` 키명은 **서버 파싱 코드의 문자열 리터럴과 정확히 동일** (대소문자 포함)
  - 성공 응답 stub: 서버가 `has()` 또는 `getString()`으로 읽는 모든 필수 필드를 포함
  - 값의 길이/형식: 서버의 `substring`, `endsWith` 등 조건을 충족하는 값 사용 (예: `"00000000"` — 8자리, 끝 4자리가 `"0000"`)
  - `find-external-calls`의 `response_schema` 출력이 있으면 이를 기준으로 stub 생성

* **docker-compose.yml 환경 변수 업데이트**:

  `find-external-calls`에서 WireMock 대상으로 식별된 외부 연동의 URL 프로퍼티는,
  `docker/docker-compose.yml`의 `app` 서비스 `environment` 섹션에 반영한다.
  Docker Compose 네트워크 내에서는 서비스명으로 접근하므로 `localhost` 대신 `wiremock`을 사용한다.

  ```yaml
  app:
    environment:
      # find-external-calls 결과 반영
      CASURL: http://wiremock:8080/NIF/authverify.jsp
      APIM.PRIVATE.HOST: http://wiremock
      APIM.PRIVATE.PORT: 8080
  ```

  이 작업은 테스트케이스 생성 과정에서 외부 연동이 새로 발견될 때마다 누적 반영한다.
  기존에 설정된 환경 변수는 수정하지 않고, 새로 발견된 것만 추가한다.

#### Step 3-D: Database State & Test Data (Data Preparation via JDBC)

**CRITICAL**: This step generates ACTUAL SQL files executed against the real database via direct JDBC.

* **Execute**:
  1. `skills/derive-test-data --controller` — dependency-map 산출물을 읽어 관련 Mapper XML을 자동 탐색 후 분석
     ```bash
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py \
       --controller <CONTROLLER_FILE> --method <HANDLER_METHOD> --project-root .
     ```
     * 전제: Step 0에서 `dependency-map` 산출물(`.bbtg/artifacts/dependency-map/{ControllerName}_{method}.md`)이 생성되어 있어야 함
     * 출력: 관련 테이블/컬럼 매핑, WHERE 조건, JOIN 관계, 동적 SQL 분기, FK 관계
     * `methods_traced` 필드에 컨트롤러가 실제 호출하는 Mapper 메서드 목록이 있으므로, `mapper_analyses`에서 해당 메서드가 사용하는 테이블만 setup SQL 대상으로 선정
  2. DB fixture가 필요하면 `derive-test-data/build_db_fixtures.py`를 사용 (같은 스킬 내 포함)
     ```bash
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/build_db_fixtures.py --file <ENTITY_OR_MAPPER_FILE>
     ```

* **⚠️ 인터셉터/필터 DB 의존성 반영 (CRITICAL)**:
  Step 3-B(`inspect-auth`)의 `auth_db_dependencies` 출력에서 인터셉터가 사용하는 테이블/컬럼을 확인하고,
  이를 setup SQL 생성 범위에 반드시 포함한다. 인터셉터는 Controller의 DI 체인 밖에 있으므로
  `derive-test-data`가 자동으로 추적하지 못하는 사각지대이다.

  구체적으로:
  - `auth_db_dependencies[].tables` → setup SQL에 해당 테이블의 INSERT 포함
  - `auth_db_dependencies[].columns` → INSERT 시 해당 컬럼에 유효한 값 포함
  - `ddl_missing_tables` / `ddl_missing_columns` → DDL(`00-init-schema.sql`)에 누락된 테이블/컬럼 추가
  - 인터셉터가 조회하는 인증 데이터(API 키, 접근 토큰, 파트너 정보 등)가 setup SQL에 포함되어야 인증을 통과할 수 있다

* **Generate SQL files**:

  * `src/test/resources/sql/{api-kebab}-setup.sql` — Insert test data (parents before children)
  * `src/test/resources/sql/{api-kebab}-teardown.sql` — Delete test data (children before parents)

  `{api-kebab}` = **`{path-kebab}-{http-method-lower}`** — URL 경로 + HTTP 메서드 기반 API 식별자.
  (예: `realtime-pin-check-post`, `api-owners-get`, `api-owners-post`, `api-owners-put`)

  **⚠️ HTTP 메서드를 반드시 포함한다 (D10).** 엔드포인트별 독립 SQL을 요구하면서 식별자를
  URL 경로만으로 만들면 `/api/owners`의 GET/POST/PUT이 모두 `api-owners-setup.sql`로 충돌해
  "독립" 원칙 자체가 성립하지 않는다. 경로가 같고 메서드만 다른 엔드포인트는 서로 다른 파일이다.

  **⚠️ API별 완전 독립 원칙 (CRITICAL)**:

  각 API 테스트의 setup/teardown SQL은 **다른 API 테스트 파일과 아무것도 공유하지 않는다**.
  같은 Controller의 다른 엔드포인트라도 setup SQL을 공유하지 않는다.

  각 setup SQL에는 해당 API 테스트에 필요한 **모든 데이터**를 포함한다:
  - 인터셉터 인증 데이터 (API_CREDENTIAL, PARTNER 등)
  - 권종/요금제 마스터 데이터 (MAIN_INFO, ALLOWED_PLAN 등)
  - 해당 API 전용 테스트 데이터 (COUPON_LEDGER, GIFT_NO_INFO 등)

  **ID 충돌 방지**: 같은 Controller의 다른 API 테스트와 동시 실행될 수 있으므로,
  각 API 테스트는 고유한 ID 범위를 사용한다 (예: pinCheck는 PARTNER_SEQ=9101, pinRegist는 9201).

  ```sql
  -- {api-kebab}-setup.sql: 해당 API에 필요한 모든 데이터 (인증 포함)
  INSERT INTO PARTNER (PARTNER_SEQ, ...) VALUES (9101, ...);
  INSERT INTO API_CREDENTIAL (API_ID, ...) VALUES ('DGFT_RT_pincheck', ...);
  INSERT INTO MAIN_INFO (GIFT_CODE, ...) VALUES ('GC_RT_001', ...);
  INSERT INTO COUPON_LEDGER (...) VALUES (...);

  -- {api-kebab}-teardown.sql: 역순 삭제
  DELETE FROM COUPON_LEDGER WHERE ISSUE_NO IN (...);
  DELETE FROM MAIN_INFO WHERE GIFT_CODE IN ('GC_RT_001');
  DELETE FROM API_CREDENTIAL WHERE API_ID IN ('DGFT_RT_pincheck');
  DELETE FROM PARTNER WHERE PARTNER_SEQ IN (9101);
  ```

* **SQL requirements**:
  * Use explicit IDs (not auto-increment) for predictable data
  * Include ALL NOT NULL columns, respect FK/UNIQUE constraints
  * Use realistic values matching production constraints
  * Ensure idempotency (DELETE before INSERT if needed)
  * 각 API 테스트의 SQL은 자기 완결적 — 단독 실행 시 모든 데이터가 준비됨
  * **컬럼 길이 준수**: 테스트 데이터의 문자열 값(loginId, 이름, 코드 등)은 DDL의 해당 컬럼 `varchar(N)` 길이를 초과하지 않아야 한다. `${PLACEHOLDER}` 치환 후 최대 길이를 계산하여 확인한다 (예: `"prefix_" + 9자리숫자` = 16자 → `varchar(15)` 컬럼에는 부적합).

* **실행 방식**: `@Sql` 어노테이션 대신 테스트 코드에서 직접 JDBC로 실행하는 유틸리티 메서드 사용.

### Step 4: Test Code Generation (Final Assembly)

Using context from Steps 0-3, generate the black-box integration test.

**⚠️ Java 언어 레벨 호환 (CRITICAL — 템플릿을 그대로 복사하지 말 것)**:

아래 코드 템플릿은 **Java 11+** 문법을 쓴다. `inspect-stack` / `prepare-test-env` 산출물의
`project.java_version`(또는 `java_version`)을 **먼저 확인**하고, 그보다 높은 API를 쓰면
테스트 소스가 컴파일되지 않는다. 실제로 `java_version: 1.8`인 프로젝트에 아래 템플릿을 그대로
제시해 컴파일이 깨진 사례가 있다.

| 템플릿에서 쓰는 API | 최소 버전 | Java 8 대체 |
|---------------------|-----------|-------------|
| `InputStream.readAllBytes()` | 9 | 아래 `readAll(InputStream)` 헬퍼 (또는 `commons-io` `IOUtils.toString`) |
| `Map.of(...)`, `List.of(...)`, `Set.of(...)` | 9 | `Collections.singletonMap` / `new HashMap<>()` + `put` / `Arrays.asList` |
| `var` (지역 변수 타입 추론) | 10 | 명시적 타입 선언 |
| `String.isBlank()`, `String.strip()`, `String.repeat(n)` | 11 | `trim().isEmpty()`, `trim()`, 루프/`StringUtils.repeat` |
| `HttpClient` (java.net.http) | 11 | RestAssured만 사용 (템플릿 기본값) |
| 텍스트 블록 `"""..."""` | 15 | 문자열 연결 |
| `record` | 16 | 일반 클래스 |

Java 8 대체 헬퍼 (템플릿의 `is.readAllBytes()` 자리에 넣는다):

```java
private static String readAll(InputStream is) throws IOException {
    ByteArrayOutputStream out = new ByteArrayOutputStream();
    byte[] buf = new byte[8192];
    int n;
    while ((n = is.read(buf)) != -1) {
        out.write(buf, 0, n);
    }
    return new String(out.toByteArray(), StandardCharsets.UTF_8);
}

// Map.of("ID", id) 대신
Map<String, String> params = new HashMap<>();
params.put("ID", id);
```

**⚠️ 테스트 플랜 산출물 대조 (CRITICAL)**:

Step 2에서 생성된 `.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md` 산출물의 체크리스트를 반드시 1:1 대조한다.
Step 2-B에서 생성된 `.bbtg/artifacts/invalid-input-plan/{ClassName}_{MethodName}.md` 산출물의 Invalid Input 케이스도 함께 대조한다.
산출물에 있는 모든 테스트 케이스 ID가 생성되는 테스트 코드에 대응하는 메서드로 존재해야 한다.
산출물에 없는 케이스를 추가하는 것은 허용하지만, 산출물에 있는 케이스를 빠뜨리는 것은 금지한다.

**⚠️ 기존 테스트 자산 반영 규칙 (CRITICAL — Step 0.5 산출물 소비)**:

Step 0.5의 `.bbtg/artifacts/test-assets/scan.json` 을 반드시 반영한다.

**(a) 중복 케이스 — 3단 판정. 판정은 스킬이 수행한다. 확신이 없으면 생성한다.**

Step 2/2-B의 계획 케이스를 JSON 으로 정리해 스킬에 넘기면 판정이 나온다. **직접 눈으로 대조하지
말 것** — "이미 소비된 후보" 상태 추적을 수동으로 하면 재현되지 않는다.

```bash
# 계획 케이스: [{"case_id","http_method","path","query_keys"?,"expected_status"}, ...]
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . \
  --check-duplicate .bbtg/artifacts/test-plan/cases.json
```

출력의 `counts`, `cases[].verdict`, `skipped_cases[]`, `generate_cases[]` 를 그대로 따른다.
판정 규칙(참고): (1) `{METHOD} {canonical_path}` 후보 축소 → (2) 쿼리키+상태코드 서명 비교 →
(3) **변별 토큰** 일치 + `certain == true` + 1:1 소비. 변별 토큰은 엔드포인트에서 파생되는 토큰
(경로 세그먼트, `create`/`get` 같은 HTTP 메서드 동의어)과 `success` 류 수식어를 뺀 나머지다.

| 판정 | 동작 |
|------|------|
| `duplicate` | 테스트 메서드를 **생성하지 않는다.** 클래스 Javadoc의 `Existing coverage:` 블록에 `{signature} <- {FQN}#{method}` 로 남긴다 |
| `partial` | **생성한다.** 메서드 Javadoc에 `Similar existing test: {FQN}#{method}` 한 줄을 남긴다 |
| `new` | 생성한다 |

> **왜 이렇게 비대칭인가**: 오탐(실제로는 없는데 "있다"고 판정)은 아무도 모르는 커버리지 구멍을
> 만든다. 미탐(중복 생성)은 리뷰에서 보이고 지울 수 있다. 그래서 `partial`은 생성 쪽에 붙인다.
> 동일 엔드포인트·동일 상태 코드라도 검증 대상이 다른 시나리오가 얼마든지 존재하므로
> (예: `POST /api/owners#201` 을 공유하는 정상 생성 / 경계길이 / XSS 저장 케이스),
> 서명 일치만으로 `duplicate`를 선언하지 않는다.

* 계획 산출물 대조 규칙("산출물에 있는 케이스를 빠뜨리는 것은 금지")은 **`duplicate` 표기가 있는
  경우에만** 예외로 인정한다. 표기 없는 누락은 불합격이다.
* 모든 `duplicate` 케이스는 클래스 Javadoc과 최종 보고 양쪽에 남긴다. 조용히 버리지 않는다.
* 계획된 케이스가 전부 `duplicate`이면 테스트 클래스를 새로 만들지 않고, 기존 커버 목록만 보고한다.

**(b) 기존 공용 지원 클래스 재사용**

`support_classes[]` / `query.support_class_recommendation` 에 `black_box_safe: true` 이고
`subclass_count > 0` 인 항목이 있으면 **상속하고, 그 기능을 다시 구현하지 않는다**.

* **생성 클래스를 지원 클래스와 같은 패키지에 둔다.** 같은 패키지면 `import` 문이 필요 없으므로
  Core Principle 1(내부 클래스 import 금지)과 Step 5 `check-test-code` 검증에 걸리지 않는다.
  `visibility: package-private` 인 지원 클래스는 같은 패키지가 **필수**다.
* 지원 클래스가 이미 제공하는 것(base URI 고정, 인증 토큰 획득/캐싱, 커넥션 풀, `@ExtendWith`,
  `@Tag`)을 생성 코드에서 중복 선언하지 않는다. `tag_sources` 로 이미 상속되는 태그를 확인한다.
* `black_box_safe: false`(내부 프로덕션 import, `@SpringBootTest`, `@MockBean`, `@Autowired` 등)
  이면 **재사용하지 않는다.** 재사용을 포기한 사유를 보고에 남긴다.
* 재사용 대상이 없으면 기존대로 자체 하네스를 생성한다.

**(c) 태그·네이밍 규약 준수**

`conventions.blackbox` 가 `null` 이 아니면 그 값을 **강제**한다.

* `required_tags` 의 **모든** 태그를 붙인다(빌드 필터는 교집합만 있어도 선택하지만, 전부 붙이는 편이
  어느 태스크에서도 안전하다). 단 베이스 클래스에서 이미 상속되는 태그는 다시 선언하지 않는다.
* 클래스명은 `recommended_class_suffix` 를 따른다(예: `OwnerApiBlackBoxIT`). 기본
  `*BlackBoxTest` 네이밍은 **규약이 없을 때의 fallback**이다.
* 패키지는 `recommended_package` 를 따른다.

**⚠️ Assertion 품질 규칙 (CRITICAL)**:

Happy Path(Happy Path) assertion은 setup SQL에 삽입한 테스트 데이터와 정확히 대응해야 한다.

| ❌ 금지 (Weak Matcher) | ✅ 필수 (Exact Matcher) | 이유 |
|------------------------|------------------------|------|
| `.body("Name", notNullValue())` | `.body("Name", equalTo("TestGift 1GB"))` | setup SQL의 GIFT_NAME과 1:1 대응 |
| `.body("List.size()", greaterThanOrEqualTo(1))` | `.body("List.size()", equalTo(2))` | setup SQL에서 2건 삽입했으므로 정확히 2 |
| `.body("Count", not(empty()))` | `.body("Count", equalTo("2"))` | 타입(String/Integer)까지 정확히 비교 |
| `.body("Date", notNullValue())` | `.body("Date", matchesPattern("\\d{4}-\\d{2}-\\d{2}"))` | 동적 값은 포맷 검증 |
| `.statusCode(anyOf(is(200), is(500)))` | `.statusCode(200)` | 응답 코드는 정확히 하나만 기대 |
| `.body("ResultCode", anyOf(equalTo("1007"), equalTo("4013")))` | `.body("ResultCode", equalTo("1007"))` | 에러 코드도 정확히 하나만 기대 |

**`anyOf` matcher 절대 금지 (CRITICAL)**:

`anyOf()`는 "여러 값 중 아무거나 와도 통과"하는 느슨한 matcher이다. 이는 서버 동작을 정확히 파악하지 못했다는 의미이므로 테스트로서 가치가 없다.

- `statusCode(anyOf(is(200), is(400), is(500)))` → 서버가 실제로 반환하는 HTTP 상태 코드를 확인하고 `statusCode(500)` 처럼 정확히 하나만 기대
- `.body("ResultCode", anyOf(equalTo("1007"), equalTo("4013")))` → 서버가 실제로 반환하는 에러 코드를 확인하고 `equalTo("1007")` 처럼 정확히 하나만 기대
- `not(equalTo("0000"))` → 실제 에러 코드를 확인하고 `equalTo("3032")` 처럼 구체적 값으로 검증

테스트 작성 시 서버 응답이 불확실하면, 먼저 한 번 호출하여 실제 응답을 확인한 후 정확한 값으로 assertion을 작성한다.

리스트 응답 검증 패턴:
```java
// ❌ BAD: 아무 값이나 와도 통과
.body("CampaignList[0].GiftName", notNullValue())
.body("CampaignList.size()", greaterThanOrEqualTo(1))

// ✅ GOOD: setup SQL 데이터와 정확히 매칭
.body("CampaignList.size()", equalTo(2))
.body("CampaignList.find { it.IssueNo == 'TEST_ISSUE_001' }.GiftName", equalTo("TestGift 1GB"))
.body("CampaignList.find { it.IssueNo == 'TEST_ISSUE_001' }.DataSize", equalTo("1024"))
```

`notNullValue()`는 응답 구조 존재 여부 확인이 아닌, 필드 값 검증 목적으로는 절대 사용하지 않는다.

---

**⚠️ 테스트 유의미성 규칙 (CRITICAL — 뮤테이션 관점)**

아래 규칙은 실제 회귀 라운드에서 "커버리지는 높은데 SUT 코드를 삭제해도 전부 통과하는" 테스트가
반복 생성되어 도입됐다. 각 규칙은 **테스트를 통과시키는 것이 아니라 결함을 잡는 것**을 목표로 한다.

자가 점검 질문: *"이 테스트가 검증한다는 SUT 코드를 지우면 이 테스트는 실패하는가?"*
답이 "아니오"면 그 테스트는 무의미하므로 다시 설계한다.

**(1) 항상 참인 단언 금지 (구조적으로 실패할 수 없는 단언)**

| ❌ 금지 | 왜 무의미한가 | ✅ 대신 |
|---------|---------------|---------|
| **PK/unique 키**로 조회한 뒤 `assertFalse(rs.next())` | 그 술어의 결과가 2건일 수 없으므로 항상 참 | `assertTrue(rs.next())` 후 **각 컬럼 값**을 `assertEquals`로 검증 |
| 요청에 보낸 적 없는 키로 `SELECT COUNT(*)` = 0 | 그 키의 행은 애초에 만들어질 수 없으므로 항상 참 | 요청이 실제로 사용한 키로 count/상태를 검증 |
| `assertTrue(list.size() >= 0)` | 항상 참 | `assertEquals(2, list.size())` |
| 예외 케이스에서 상태코드만 단언 | 상태코드는 여러 경로에서 같게 나옴 | 상태코드 + 에러 식별자 + **DB 미변경**까지 (아래 (2)) |

> **`assertFalse(rs.next())`는 술어에 따라 유효할 수도 있다 — 무조건 금지가 아니다.**
> - 선행 `next()` 없이 쓰면 "행이 없음/삭제됨" 검증이고, 행이 남아 있으면 실패하므로 **유효**하다.
> - `assertTrue(rs.next()); …; assertFalse(rs.next())` 형태는 **non-unique 키**에 대해서는
>   중복 INSERT를 잡는 유효한 cardinality 단언이고, **PK/unique 키**에 대해서만 공허하다.
> `check-test-code`는 이 형태를 위반이 아니라 **경고**로 보고한다(술어 컬럼의 유일성은 정적으로
> 알 수 없다). 경고가 뜨면 조회 술어가 unique인지 확인해서 판단하라.

**(2) 실패 경로에는 DB 미변경 단언을 반드시 넣는다 — 키는 "요청에 실제로 담긴 값"이어야 한다**

Invalid Input/Error Path 테스트가 상태코드만 단언하면, 서버가 에러를 반환하면서도 데이터를
써버리는 결함(부분 커밋, 롤백 누락)을 전혀 잡지 못한다.

그런데 **행 미생성 단언의 키를 잘못 고르면 그 단언 자체가 구조적으로 항상 참**이 된다.
3개 프로젝트에서 반복 확인된 실제 결함이다: `userId=""`/`null`/본문 없음 케이스를 보내놓고
행 개수는 **픽스처 키**로 세는 바람에, 서버가 무엇을 하든 그 키의 행은 애초에 생길 수 없어
단언이 언제나 통과했다(`verifyNoOrdersCreated(fixtureId)`).

```java
// ❌ 금지: 요청에 담지 않은 키로 count = 0
.body("{\"userId\":null,\"amount\":100}")     // 요청에는 id가 없다
.then().statusCode(400);
verifyNoOrdersCreated(id);                      // ← 이 id의 행은 원래 생길 수 없다 (항상 참)

// ✅ 필수: 요청이 실제로 쓰려 했던 값을 키로
.body(String.format("{\"userId\":\"%s\",\"amount\":null}", id))   // 요청에 id를 실었다
.then().statusCode(400).body("code", equalTo("E1001"));

try (Connection conn = getDbConnection();
     PreparedStatement ps = conn.prepareStatement(
        "SELECT COUNT(*) FROM ORDERS WHERE USER_ID = ?")) {
    ps.setString(1, id);                    // 이 요청이 실제로 쓰려 했던 키
    ResultSet rs = ps.executeQuery();
    assertTrue(rs.next());
    assertEquals(0, rs.getInt(1));          // 실패했으므로 행이 생기면 안 된다
}
```

**요청에 식별자를 담을 수 없는 케이스**(빈 body, 공백 body, 깨진 JSON 등)의 대체 수단 —
위에서부터 순서대로 시도한다:

1. **총행수 델타**: 요청 전후의 테이블 총행수(또는 이 테스트 사용자 범위의 행수)가 같은지 단언.
2. **시각 기준**: `created_at > <요청 직전 시각>` 인 행이 0건인지 단언.
3. **응답에 생성 식별자가 없음** + setup이 심은 **대조군 행이 그대로**인지 단언.
4. 위 어느 것도 불가능하면 그 케이스를 **"상태코드 전용 테스트"로 라벨**하고, 부수효과를
   검증하지 못한다는 사실을 테스트 주석과 최종 보고에 남긴다. **없는 키로 count=0을 세어
   검증한 척하지 않는다.**

성공 경로에서 만든 행을 실패 경로가 건드리지 않았음을 보이려면, **setup에서 심은 기존 행의 값이
그대로인지**를 단언한다(예: 잔액이 차감되지 않았는지). 이 "대조군 불변" 단언은 (1)~(4)를
**대체하지 않고 보완**한다.

> `check-test-code`가 이 규칙을 정적으로 강제한다(B2): 실패 경로 메서드에서 count=0 단언의
> 키가 그 메서드가 보낸 요청 어디에도 등장하지 않으면 **위반**이다.

**(3) 위반은 한 케이스에 정확히 1건만 주입한다**

한 요청에 여러 제약 위반을 몰아넣으면 서버가 첫 조건에서 단축평가로 반환하므로, 나머지 제약은
**검증되지 않은 채 통과**한다(그 검증 코드를 지워도 테스트는 여전히 green).
`@NotBlank userId` + `@Min age` 위반을 동시에 보내지 말고 각각 1케이스로 분리한다.

**(4) 픽스처는 판별력이 있어야 한다 (다른 분기로도 같은 결과가 나오면 안 됨)**

분기별 픽스처 값을 고를 때, **그 분기를 타지 않아도 같은 응답이 나오는 값**을 쓰면 분기 로직
전체를 삭제해도 테스트가 통과한다(실제로 mode switch를 통째로 지워도 9/9 green이었던 사례).

- 각 분기의 기대 결과가 **서로 달라지는** 입력·시드 데이터를 고른다.
  (예: 모드 A는 수량 3 차감, 모드 B는 수량 5 차감 → 최종 잔량으로 분기를 판별할 수 있다)
- 스텁 응답도 분기마다 다른 값을 반환하게 만들어, 응답 필드로 어느 분기를 탔는지 구분되게 한다.
- 경계값 케이스를 반드시 포함한다: `available == amount`(딱 맞음), `available == amount - 1`(부족),
  `available == amount + 1`(여유) — `>` 와 `>=` 를 바꿔 쓴 결함은 경계 케이스만이 잡는다.

**판별력 자체 점검 (생성 시 필수 — 종이 위에서 수행한다)**

각 분기 케이스마다 다음 두 질문에 답하고, 답이 나쁘면 픽스처 값을 다시 고른다.

| 점검 | 질문 | 나쁜 답 | 조치 |
|------|------|---------|------|
| 치환 테스트 | 이 케이스의 분기 조건을 **인접 분기 조건으로 바꿔치기**해도 같은 응답/DB 결과가 나오는가? | "그렇다" | 두 분기의 결과가 달라지는 값으로 시드/요청을 바꾼다 |
| 경계 테스트 | 비교 연산자를 `<` ↔ `<=` 로 바꿔도 이 케이스가 통과하는가? | "그렇다" | 경계 동치 케이스(`available == amount`)를 추가한다 |

실측: EXPRESS_ONLY arm의 값(available=0/amount=10)을 STANDARD arm의 값(available=100/amount=10)으로
치환해도 두 케이스 모두 결과가 같아, mode switch를 통째로 지워도 9/9 green이었다.
경계 동치 케이스가 없어 `<` → `<=` off-by-one도 생존했다.

**(5) setup SQL은 실제 대조군 데이터를 심는다**

`setup.sql`과 `teardown.sql`이 똑같은 DELETE만 담고 있으면 시드 데이터가 0건이라는 뜻이고,
그 위에서 한 조회 단언은 전부 공허하다. setup은 **테스트가 조회/갱신할 행을 실제로 INSERT**하고,
Happy Path 단언은 그 값과 1:1로 대응해야 한다.

**(6) teardown은 이 테스트가 만든 키만 지운다 (스코프 격리)**

```sql
-- ❌ 금지: 소유권과 무관한 도메인 값 전역 삭제 — 병렬/공유 DB에서 남의 데이터를 파괴한다
DELETE FROM DIARY WHERE user_id = '${USER_ID}' OR primary_emotion = 'CALM';

-- ✅ 필수: 이 테스트가 만든 키(플레이스홀더)로만 한정
DELETE FROM DIARY WHERE diary_id = '${DIARY_ID}';
DELETE FROM DIARY_USER WHERE user_id = '${USER_ID}';
```

- `OR <도메인 컬럼> = '<도메인 값>'` 형태로 범위를 넓히지 않는다 (상태값·타입·카테고리 등).
- `DELETE FROM <table>`(WHERE 없음), `TRUNCATE`, 날짜 범위 일괄 삭제도 금지.
- 정리 대상은 항상 `${PLACEHOLDER}`로 치환되는 이 테스트 고유 키다.

**(7) 프레임워크 기본 응답을 계약으로 고정할 때는 경고를 남긴다**

Bean Validation 실패 응답이 Spring 기본 `ProblemDetail`(`"type":"about:blank"`,
`"title":"Bad Request"`, `"detail":"Invalid request content."` 등) 그대로라면, SUT의 커스텀
예외 핸들러가 **동작하지 않고 있을** 가능성이 높다. 실측값으로 단언하는 원칙은 유지하되:

- 단언은 프레임워크 기본 문구 전체가 아니라 **상태코드 + 안정적인 식별자**(예: `status`, `title`)
  중심으로 좁힌다. 로케일·Spring 버전에 따라 바뀌는 `detail` 문구를 계약으로 굳히지 않는다.
- 테스트 메서드에 다음 형태의 주석을 남기고, 산출물 보고에도 함께 적는다:
  ```java
  // ⚠️ 이 응답은 Spring 기본 ProblemDetail로 판정됨 — SUT 커스텀 예외 핸들러 미동작 의심.
  //    핸들러가 추가되면 이 단언은 깨진다(= 의도된 실패). 개발팀 확인 필요.
  ```
- 커스텀 에러 포맷이 다른 엔드포인트에는 있는데 이 엔드포인트만 기본값이면 **결함으로 보고**한다.

**(8) 이벤트 발행 검증 (Kafka/MQ/ApplicationEvent)**

`find-external-calls` 출력에 `pattern: "event_publish"`(또는 `event_verification_required: true`)가
있으면, 그 발행은 이 API의 **관측 가능한 부수효과**이므로 단언 없이 넘어가지 않는다.
(이벤트 패키지 LINE 커버리지 100% + 단언 0건이 실제로 발생했다.)

- **브로커 발행(Kafka/Rabbit/JMS/SQS)**: 테스트 전용 컨슈머를 띄워 해당 토픽/목적지를 구독하고,
  API 호출 후 타임아웃 내에 수신한 메시지의 **페이로드 필드 값**을 `equalTo`로 단언한다.
  토픽명은 `event_channel`(출처가 `property`면 그 프로퍼티 키)로 확인한다.
  "메시지가 1건 왔다"만 확인하는 것은 (1)의 항상 참 단언에 가깝다 — 페이로드를 반드시 본다.
- **in-process `ApplicationEventPublisher`**: 블랙박스에서 직접 관측할 수 없으므로,
  `event_listeners`에 나온 `@TransactionalEventListener`/`@EventListener`가 만들어내는
  **관측 가능한 결과**(DB row, 외부 호출, 하위 메시지 발행)를 단언한다.
- **실패 경로에서는 발행되지 않아야 한다**는 것도 검증한다(타임아웃 동안 수신 0건).
  단 아래 (8-B)의 센티널 없이 이 음성 단언을 쓰지 않는다.
- 컨슈머·브로커를 띄웠다면 성공/실패/예외 모든 경로에서 `finally`(또는 `@AfterEach`)로 정리한다.
- **브로커 접속 정보는 하드코딩하지 않는다** — Pre-Step 체크리스트 8번대로 시스템 프로퍼티
  (`test.kafka.bootstrap` / `test.broker.url`)로 읽는다. `prepare-test-env` 산출물의
  `brokers[]`에 compose 서비스명·포트·프로퍼티 키가 들어 있다.
- **⚠️ 재실행 잔여 메시지**: 토픽의 메시지는 테스트가 끝나도 남는다. 결정적 testId와 결합하면
  이전 실행이 남긴 같은 키의 메시지를 집어 판정이 뒤집힌다. 컨슈머는 **실행마다 고유한
  `group.id`** 를 쓰고, 구독 직후 `poll(0)` → `seekToEnd(assignment())` 로 오프셋을 끝으로 옮긴
  **다음에** API를 호출한다. 특히 "수신 0건" 음성 단언에서 이 순서를 지키지 않으면 결과가 무의미하다.

- **JobRunr 작업 enqueue 후 완료 대기**: find-external-calls가 `JobScheduler.enqueue`/`BackgroundJob.enqueue`를 찾으면 `generate-dbjob-tests/templates/DbJobEnv.java`의 `awaitJobsDone` 헬퍼를 복사해 쓴다(서버 활성화는 사용자 compose 설정). 복사할 지원 클래스와 사용법은 `generate-dbjob-tests/SKILL.md` D4를 따른다.

**(8-B) 음성 단언(부수효과 부재·이벤트 미발행)에는 생존성 센티널을 반드시 짝지운다 (CRITICAL)**

"수신 0건"은 두 가지를 구분하지 못한다 — **(a) 이벤트가 정말 발행되지 않았다**와
**(b) 관측 장치(컨슈머·브로커 접속)가 죽어 있어 아무것도 못 받는다.**

실측 반증: `test.kafka.bootstrap`을 존재하지 않는 포트로 바꿔 컨슈머를 완전히 죽였는데,
양성 단언 3건은 실패한 반면 **"이벤트 미발행" 음성 단언 12건은 전부 GREEN**이었다.
이 상태의 음성 단언은 아무것도 검증하지 않는다.

**필수 패턴**: 관측 창(no-event window)이 끝난 직후, 테스트가 **직접 알려진 센티널 메시지를
같은 토픽에 발행하고 그것을 수신했는지** 단언한다. 못 받으면 "이벤트가 없다"가 아니라
"관측 장치가 죽었다"이므로 그 케이스는 **실패해야 한다.**

```java
/** 실패 경로: 이벤트 미발행 + 관측 장치 생존 증명 */
private static void assertNoEventForUser(KafkaConsumer<String, String> consumer, String userId) {
    List<String> unexpected = pollUntil(consumer, NO_EVENT_WINDOW_MS,
            rec -> rec.value() != null && rec.value().contains("\"userId\":\"" + userId + "\""));
    assertTrue(unexpected.isEmpty(), "실패 경로인데 이벤트가 발행되었다: " + unexpected);

    // ── 생존성 센티널: 여기서 실패하면 위 단언은 "관측 불가"였을 뿐이다 ──
    String sentinelKey = "bbtg-sentinel-" + userId;
    try (KafkaProducer<String, String> producer = new KafkaProducer<>(producerProps())) {
        producer.send(new ProducerRecord<>(TOPIC, sentinelKey, "{\"sentinel\":true}"));
        producer.flush();
    }
    boolean received = !pollUntil(consumer, EVENT_WAIT_MS,
            rec -> sentinelKey.equals(rec.key())).isEmpty();
    assertTrue(received,
            "센티널을 수신하지 못했다 — 컨슈머/브로커가 죽어 있어 위 '미발행' 단언은 공허하다");
}
```

- 센티널 key/value는 **이 테스트만의 고유값**이어야 한다(병렬 실행 간섭 방지).
- 센티널은 테스트가 발행한 것이므로 SUT의 계약을 오염시키지 않는다. 필요하면 teardown에서
  센티널 오프셋을 넘겨 다음 실행이 집지 않게 한다.
- 같은 원칙이 **DB 부수효과 부재 단언에도** 적용된다: `count == 0`을 단언하는 커넥션으로
  같은 트랜잭션 범위에서 **대조군 행을 실제로 읽어** 조회 경로가 살아 있음을 함께 증명한다
  (규칙 (2)의 "대조군 행 불변" 단언이 이 역할을 겸한다 — 그래서 생략하지 않는다).

> `check-test-code`가 이 규칙을 정적으로 강제한다(B1): 음성 이벤트 단언이 있는데 파일에
> 센티널 발행 흔적(`sentinel` 식별자 또는 테스트측 Producer)이 없으면 **위반**이다.

**(9) 같은 상태코드로 수렴하는 분기가 둘 이상이면 응답 본문의 구분 필드까지 단언한다**

실측: 하나의 엔드포인트에서 3개의 409 케이스가 서로 다른 message
(`"backordered"` / `"express only stock depleted"` / `"insufficient stock"`)를 반환하는데
`statusCode(409)`만 단언했다. 이러면 분기 arm을 서로 바꿔치기해도 3건 모두 GREEN이다.

```java
// ❌ 금지: 같은 엔드포인트의 3개 분기가 모두 상태코드만 단언
.then().statusCode(409);

// ✅ 필수: 분기마다 달라지는 응답 필드까지 단언
.then().statusCode(409).body("message", equalTo("express only stock depleted"));
```

- 구분 필드는 **분기마다 실제로 값이 달라지는** 것이어야 한다(에러 코드, message, reason 등).
  모든 분기가 같은 값을 내는 필드(`"status": 409`)만 단언하는 것은 구분이 아니다.
- 서버가 정말 구분 정보를 주지 않는다면(모두 같은 본문), **그 사실을 결함으로 보고**하고
  테스트 주석에 "이 엔드포인트는 분기를 응답으로 구분할 수 없다"고 남긴다.
- 엔드포인트가 다르면(`GET /x` 404 vs `PUT /x` 404) 요청 자체가 케이스를 구분하므로 해당 없음.

> `check-test-code`가 정적으로 강제한다(B4): 같은 (HTTP 메서드, 경로)에서 같은 상태코드를
> 기대하는 `@Test`가 2건 이상인데 응답 본문 단언이 하나도 없으면 **위반**이다.

**(10) 인증이 있으면 부정 케이스를 형태별로 만든다**

실측: petclinic 테스트는 "유효 토큰"과 "토큰 없음" 2종뿐이어서, `validateToken`을
`return true`로 바꿔도 전부 통과했다(= 인증 우회 결함을 못 잡는다).

`inspect-auth`가 인증을 식별하면(`auth_type`, `required_headers`, `throw_branches`)
아래를 **필수 생성**한다.

| 케이스 | 값 | 잡는 결함 |
|--------|-----|-----------|
| 토큰 없음 | 헤더 자체를 생략 | 인증 필터 미적용 |
| 형식 오류 | `Bearer not-a-jwt` | 파싱 없이 통과시키는 구현 |
| 서명 위조 | 유효 payload + 다른 키로 서명 | **서명 검증 생략 (`return true`)** |
| 만료 | `exp`가 과거인 유효 서명 토큰 | 만료 검증 생략 |
| 권한 부족 | 유효하지만 권한이 없는 주체 | 인가(authorization) 분기 미검증 |

- 위조/만료 토큰은 테스트에서 직접 만든다(내부 클래스 import 없이 JWT를 문자열로 조립하거나
  테스트 전용 라이브러리 사용). 만들 수 없으면 그 사실과 **미검증 범위**를 보고에 남긴다.
- 각 케이스는 상태코드뿐 아니라 (9)에 따라 **에러 본문의 구분 필드**까지 단언한다.

**(11) 외부 연동 실패 케이스를 만든다 (회복력 검증)**

실측: 재고 API의 500 / 타임아웃 / 빈 body / 미지 enum이 전부 500으로 뭉개졌는데 케이스가
0건이라 아무도 몰랐다. WireMock 스텁이 있는 외부 연동마다 최소 다음을 생성한다.

| 스텁 시나리오 | WireMock 설정 | 기대 |
|---------------|---------------|------|
| 5xx 응답 | `"status": 500` | 실측 상태코드 + 에러 본문 + **DB 미변경** |
| 타임아웃 | `"fixedDelayMilliseconds"`를 클라이언트 타임아웃보다 크게 | 위와 동일 |
| 빈/깨진 body | `"body": ""` | 위와 동일 |
| 계약 위반 값 | 서버가 모르는 enum·누락 필드 | 위와 동일 |

- "전부 500이 나온다"가 실측 결과라면 그대로 단언하되, **회복력 부재를 결함으로 보고**한다.
- 이 케이스들도 (2)의 DB 미변경 단언과 (8-B)의 이벤트 미발행 단언을 포함한다.

**(12) 셋업 실패를 삼키지 않는다 — `@BeforeAll` 무음 폴백 금지**

실측: 로그인이 실패하면 `adminToken = "dummy-token"`으로 진행해, **셋업 실패가 403 폭탄**으로
위장됐다. 원인이 SUT가 아니라 셋업인데 전 테스트가 "인증 실패"로 붉게 물든다.

```java
// ❌ 금지
if (resp.statusCode() == 200) { adminToken = resp.jsonPath().getString("token"); }
else { adminToken = "dummy-token"; }

// ✅ 필수: 셋업이 실패하면 그 자리에서 즉시 실패시킨다
assertEquals(200, resp.statusCode(),
        "셋업 로그인 실패 — 이후 테스트는 의미가 없다: " + resp.asString());
adminToken = resp.jsonPath().getString("token");
assertNotNull(adminToken, "로그인 응답에 token이 없다");
```

- `catch (Exception ignored) {}` 로 셋업 예외를 삼키지 않는다.
- 더미/플레이스홀더 리터럴(`"dummy-*"`, `"fake-*"`, `"changeme"`)을 셋업에서 대입하지 않는다.

> `check-test-code`가 정적으로 강제한다(B8): `@BeforeAll`/`@BeforeEach`에서 더미 리터럴을
> 대입하거나, HTTP 호출 실패를 catch/else 대입으로 흡수하면서 실패시키는 코드가 없으면 **위반**이다.

**(13) 변조값은 SQL 템플릿에 넣지 않는다 (Invalid Input 값과 픽스처 키의 경로 분리)**

SPECIAL_CHAR·EMPTY 등 Invalid Input rule이 만든 **변조값은 API 요청 바디/파라미터로만
보내고, setup/teardown SQL 템플릿의 플레이스홀더(`${...}`)에는 절대 넣지 않는다.**
변조값을 SQL에 넣으면 작은따옴표 이스케이프를 해도 문장 분할·콜레이션과 상호작용해
**다른 테스트의 행을 지우는 크로스-테스트 오염**이 실측으로 재현됐다.

- SQL 플레이스홀더에 들어가는 픽스처 행 식별값은 항상 `[A-Za-z0-9_-]` 로 제한한다.
- 변조 케이스도 setup/teardown은 **정상 픽스처 키**로 수행하고, 변조는 요청 단계에서만 주입한다.
- 아래 `PascalCaseBlackBoxTest` 예제의 `executeSqlTemplate` 상단 주석이 이 규칙의 코드측
  대응물이다 — 생성 코드에도 같은 주석을 유지한다.

```java
/**
 * Black-Box API Integration Test
 *
 * @target-controller {ControllerClassName} ({Controller 파일 경로})
 * @target-api {HTTP_METHOD} {API_URL_PATH}
 */
// 내부 클래스 import 없음
@TestInstance(TestInstance.Lifecycle.PER_METHOD)
@Execution(ExecutionMode.CONCURRENT)
class PascalCaseBlackBoxTest {

    // BASE_URL 은 **컨텍스트 경로를 제외한 순수 host** 다. 컨텍스트 경로(예: /OrderApi)는
    // API 경로 상수 쪽에 붙인다. prepare-test-env 산출물의 server.url 은 컨텍스트 경로를
    // **포함**하므로 그대로 -Dtest.server.url/--server-url 에 넘기면 경로가 이중 결합되어
    // 전 테스트가 404 로 실패한다(독푸딩 3회 재현). 넘기기 전에 컨텍스트 경로를 떼어낸다.
    private static final String BASE_URL = System.getProperty("test.server.url", "http://localhost:8080");

    private static final String DB_URL = System.getProperty("test.db.url", "jdbc:mariadb://localhost:3306/demo");
    private static final String DB_USER = System.getProperty("test.db.user", "test");
    private static final String DB_PASSWORD = System.getProperty("test.db.password", "test");

    private static final String WIREMOCK_URL = System.getProperty("test.wiremock.url", "http://localhost:9090");

    // 병렬 안전: 각 SQL 실행마다 독립 Connection을 사용
    private static Connection getDbConnection() throws Exception {
        return DriverManager.getConnection(DB_URL, DB_USER, DB_PASSWORD);
    }


    /**
     * 실행 단위 난수 접두어 — 같은 스위트를 동시에 2회 실행해도 서로의 데이터를 지우지 않는다.
     * CI에서 재현이 필요하면 -Dtest.run.id=<값> 으로 고정할 수 있다.
     */
    private static final String RUN_ID = System.getProperty("test.run.id",
            String.format("%06x", java.util.UUID.randomUUID().getMostSignificantBits() & 0xFFFFFFL));

    // 메서드별 고유 ID 생성 (실행 단위 난수 + 메서드명 해시)
    private String testId(TestInfo info) {
        return String.format("T%s%06d", RUN_ID,
            Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000);
    }

    @Test
    void happyPath_callAPI_success(TestInfo info) throws Exception {
        String id = testId(info);
        List<String> stubIds = new ArrayList<>();

        // Given: 방어적 teardown → setup (멱등성 보장)
        executeSqlTemplate("sql/test-teardown.sql", Map.of("ID", id));
        executeSqlTemplate("sql/test-setup.sql", Map.of("ID", id));

        try {
            // WireMock stub 개별 등록 (${TID}를 치환하여 병렬 안전)
            stubIds.add(registerStub("wiremock/extauth-auth-test.json", id));

            // When: 순수 HTTP 호출 (baggage 헤더로 tid 전파)
            RestAssured.given().log().all()
                .baseUri(BASE_URL)
                .header("baggage", "tid=" + id)
                .header("X-Requested-With", "XMLHttpRequest")
                .contentType(ContentType.JSON)
                .body("{\"param1\":\"" + id + "\",\"param2\":\"value2\"}")
            .when()
                .post("/api/endpoint")
            .then().log().all()
                .statusCode(200)
                .body("ResultCode", equalTo("0000"));

            // Then: DB 상태 검증 (직접 JDBC — 독립 Connection)
            try (Connection conn = getDbConnection();
                 PreparedStatement ps = conn.prepareStatement(
                    "SELECT status FROM ORDERS WHERE order_id = ?")) {
                ps.setString(1, id);
                ResultSet rs = ps.executeQuery();
                assertTrue(rs.next());
                assertEquals("COMPLETED", rs.getString("status"));
            }

        } finally {
            // Teardown: stub 개별 삭제 + 이 테스트만의 데이터 정리
            removeStubs(stubIds);
            executeSqlTemplate("sql/test-teardown.sql", Map.of("ID", id));
        }
    }

    // ⚠️ 유의미성 규칙 (13): 변조값(SPECIAL_CHAR·EMPTY 등 Invalid Input rule 이 만든 값)은
    // **SQL 템플릿 플레이스홀더로 절대 넣지 않는다** — API 요청 바디/파라미터로만 보낸다.
    // 변조값을 SQL 에 넣으면 이스케이프를 해도 문장 분할·콜레이션과 상호작용해 다른 테스트의
    // 행을 지우는 크로스-테스트 오염이 실측으로 재현됐다.
    // 픽스처 행 식별값은 항상 [A-Za-z0-9_-] 로 제한한다.
    private static void executeSqlTemplate(String resourcePath, Map<String, String> params) {
        try (Connection conn = getDbConnection();
             InputStream is = PascalCaseBlackBoxTest.class
                .getClassLoader().getResourceAsStream(resourcePath);
             Statement stmt = conn.createStatement()) {
            String sql = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            for (var entry : params.entrySet()) {
                // 작은따옴표 이스케이프 — 값이 SQL 문자열 리터럴 '${KEY}' 안에서만 쓰인다는 전제
                sql = sql.replace("${" + entry.getKey() + "}",
                                  entry.getValue().replace("'", "''"));
            }
            // 주석 제거는 splitSqlStatements 가 따옴표 문맥을 알고 직접 수행한다 —
            // 줄 단위 사전 필터(startsWith("--"))는 인라인 `--` 주석을 놓치므로 쓰지 않는다.
            for (String statement : splitSqlStatements(sql)) {
                String trimmed = statement.trim();
                if (!trimmed.isEmpty()) stmt.execute(trimmed);
            }
        } catch (Exception e) {
            throw new RuntimeException("SQL template execution failed: " + resourcePath, e);
        }
    }

    /** 세미콜론 문장 분할 — 작은따옴표 문자열('' 이스케이프 포함) 내부의 ';' 는 경계로 보지 않고,
     *  따옴표 밖 '--' 주석은 그 줄 끝까지 무시한다. naive split(";") 은 값 속 세미콜론이 문장
     *  경계를 오염시키고(실측: teardown 부분 실행), 줄 시작 '--' 만 거르는 사전 필터는
     *  `INSERT ...; -- cleanup; DELETE ...` 같은 인라인 주석 속 ';' 를 다시 경계로 오인한다. */
    private static java.util.List<String> splitSqlStatements(String sql) {
        java.util.List<String> statements = new java.util.ArrayList<>();
        StringBuilder current = new StringBuilder();
        boolean inQuote = false;
        for (int i = 0; i < sql.length(); i++) {
            char c = sql.charAt(i);
            if (!inQuote && c == '-' && i + 1 < sql.length() && sql.charAt(i + 1) == '-') {
                while (i < sql.length() && sql.charAt(i) != '\n') i++;   // 인라인 '--' 주석: 줄 끝까지 무시
                current.append('\n');
                continue;
            }
            if (c == '\'') {
                inQuote = !inQuote;   // '' 이스케이프는 토글 2회로 자연 상쇄된다
                current.append(c);
            } else if (c == ';' && !inQuote) {
                statements.add(current.toString());
                current.setLength(0);
            } else {
                current.append(c);
            }
        }
        statements.add(current.toString());
        return statements;
    }

    /** stub JSON 템플릿을 읽어 ${TID}를 치환 후 Docker WireMock에 등록 */
    private static String registerStub(String resourcePath, String tid) {
        try (InputStream is = PascalCaseBlackBoxTest.class
                .getClassLoader().getResourceAsStream(resourcePath)) {
            String json = new String(is.readAllBytes(), StandardCharsets.UTF_8);
            json = json.replace("${TID}", tid);
            Response resp = given()
                    .baseUri(WIREMOCK_URL)
                    .contentType(ContentType.JSON)
                    .body(json)
            .when()
                    .post("/__admin/mappings");
            return resp.jsonPath().getString("id");
        } catch (Exception e) {
            throw new RuntimeException("WireMock stub registration failed: " + resourcePath, e);
        }
    }

    private static void removeStubs(List<String> stubIds) {
        for (String id : stubIds) {
            if (id == null) continue;
            try { given().baseUri(WIREMOCK_URL).delete("/__admin/mappings/" + id); }
            catch (Exception ignored) {}
        }
    }
}
```

**테스트 실행 흐름**:

```text
1. @BeforeAll → WireMock 스텁 서버 기동 + DB JDBC 연결
2. Test method → executeSql(teardown) → executeSql(setup) → stub 개별 등록 → RestAssured HTTP → 실제 서버
   → 서버 내부: Controller → Service → 외부 호출 → WireMock 응답 → DB 쿼리 (REAL)
3. Assertions: HTTP 응답 검증 + JDBC로 DB 상태 검증 + WireMock verify()
4. finally → stub 개별 삭제 + executeSql(teardown)
```

**Generated files** (엔드포인트별 1세트씩 생성):

1. `src/test/java/.../{PascalCase}BlackBoxTest.java` — 엔드포인트별 독립 테스트 파일 (예: `RealtimePinCheckBlackBoxTest.java`)
2. `src/test/resources/sql/{api-kebab}-setup.sql` — 해당 API에 필요한 모든 데이터 (인증 포함, 자기 완결적)
3. `src/test/resources/sql/{api-kebab}-teardown.sql` — 해당 API 데이터 전체 삭제
4. `src/test/resources/wiremock/{api-kebab}-{external}-{scenario}.json` (외부 연동별 1개 이상)

**파일 네이밍 규칙 (URL 경로 + HTTP 메서드 기반)**:

URL에서 path variable(`{xxx}`)과 와일드카드(`**`) 제거 후 세그먼트를 연결하고,
**끝에 HTTP 메서드를 붙인다**(D10 — 경로만으로는 GET/POST/PUT이 같은 파일명으로 충돌한다).

* kebab: `{path-kebab}-{http-method-lower}` — 예: `/realtime/pin/check` + POST → `realtime-pin-check-post`
* Pascal: `{PathPascal}{HttpMethodPascal}` — 예: `RealtimePinCheckPost`

| 유형 | 네이밍 패턴 | 예시 (`POST /realtime/pin/check`) | 예시 (`GET /api/owners`) |
|------|-------------|------------------------------|--------------------------|
| Java | `{PathPascal}{Method}BlackBoxTest.java` | `RealtimePinCheckPostBlackBoxTest.java` | `ApiOwnersGetBlackBoxTest.java` |
| Setup SQL | `{path-kebab}-{method}-setup.sql` | `realtime-pin-check-post-setup.sql` | `api-owners-get-setup.sql` |
| Teardown SQL | `{path-kebab}-{method}-teardown.sql` | `realtime-pin-check-post-teardown.sql` | `api-owners-get-teardown.sql` |
| WireMock | `{path-kebab}-{method}-{external}-{scenario}.json` | `realtime-pin-check-post-extauth-success.json` | — |
| Test Plan | `{ControllerName}_{method}.md` | `SampleRealtimeRegController_pinCheck.md` | `OwnerRestController_getAllOwners.md` |
| Dependency Tree | `{ControllerName}_{method}.md` | `SampleRealtimeRegController_pinCheck.md` | `OwnerRestController_getAllOwners.md` |

한 경로에 메서드가 하나뿐이어도 규칙을 그대로 적용한다 — 나중에 메서드가 추가될 때
기존 파일명을 바꾸지 않아도 되고, 산출물만 보고 어떤 엔드포인트인지 알 수 있다.

**⚠️ API별 독립성 원칙**:

같은 Controller의 다른 엔드포인트 테스트와 setup/teardown SQL을 공유하지 않는다.
각 테스트 파일은 자기 setup SQL만으로 단독 실행 가능해야 한다.
이를 위해 인증 데이터(PARTNER, API_CREDENTIAL 등)도 각 API의 setup SQL에 개별 포함한다.
ID 범위를 API별로 분리하여 동시 실행 시 충돌을 방지한다.

**⚠️ 병렬 안전 테스트 데이터 격리 (CRITICAL)**:

테스트 메서드는 `@Execution(CONCURRENT)`로 병렬 실행될 수 있어야 한다. 이를 위해 **각 테스트 메서드는 자신만의 고유 데이터 세트를 가지며, 다른 테스트와 데이터를 공유하지 않는다.**

**원칙**:
1. `@BeforeAll`/`@AfterAll`에서 공통 테스트 데이터를 INSERT/DELETE하지 않는다
2. 각 `@Test` 메서드가 자신의 데이터를 직접 setup하고 직접 teardown한다
3. 모든 테스트 데이터의 PK/식별자는 메서드별로 고유해야 한다

**고유 ID 생성 규칙 (실행 단위 난수 접두어 필수)**:
- `testId`는 **실행 단위 난수 접두어(`RUN_ID`) + 메서드명 해시**로 만든다.
- 접두사 `T`를 붙여 실 데이터와 구별한다.
- 예: `testId(info)` → `"T3f9a21000384"` (RUN_ID 6자리 hex + 메서드명 해시 6자리)
- **메서드명 해시만 쓰지 않는다**: ID가 실행 간 불변이면, 테스트가 시작할 때 하는 방어적
  선제 DELETE가 **동시에 돌고 있는 다른 실행의 데이터를 지운다**(diary/community/order-service
  3개 프로젝트 공통 결함). 같은 스위트를 CI와 로컬에서 동시에 돌리는 순간 서로를 깨뜨린다.
- 재현이 필요하면 `-Dtest.run.id=<값>`으로 고정한다 — 기본값은 매 실행 난수다.
- **길이 주의**: `RUN_ID`가 붙어 총 길이가 늘어나므로, 이 값이 들어가는 컬럼의
  `varchar(N)` 제한을 치환 후 최대 길이로 다시 확인한다.

> `check-test-code`가 이를 경고로 알린다(B7): `testId`가 `hashCode`만 쓰고 실행 단위
> 난수 요소가 없으면 경고를 낸다.

**API 요청 파라미터의 고유성 (CRITICAL)**:
- DB PK뿐 아니라, 서버가 **unique 검증하는 요청 파라미터**(PHONE, email, loginId 등)도 `testId` 기반으로 고유하게 생성한다.
- Invalid Input/Error Path 테스트라도 "검증 실패로 빨리 반환될 것"이라는 가정으로 하드코딩하지 않는다.
- 이유: 병렬 실행 시 서버의 중복 체크 쿼리가 다른 테스트의 데이터와 충돌할 수 있다.
- 예: PHONE → `"010" + testId(info).substring(1, 9)` (메서드마다 다른 전화번호)

**코드 패턴**:
```java
@TestInstance(TestInstance.Lifecycle.PER_METHOD)
@Execution(ExecutionMode.CONCURRENT)
class XxxBlackBoxTest {

    /**
     * 실행 단위 난수 접두어 — 같은 스위트를 동시에 2회 실행해도 서로의 데이터를 지우지 않는다.
     * CI에서 재현이 필요하면 -Dtest.run.id=<값> 으로 고정할 수 있다.
     */
    private static final String RUN_ID = System.getProperty("test.run.id",
            String.format("%06x", java.util.UUID.randomUUID().getMostSignificantBits() & 0xFFFFFFL));

    // 메서드별 고유 ID 생성 (실행 단위 난수 + 메서드명 해시)
    private String testId(TestInfo info) {
        return String.format("T%s%06d", RUN_ID,
            Math.abs(info.getTestMethod().get().getName().hashCode()) % 1_000_000);
    }

    @Test
    void happyPath_normalOrder(TestInfo info) throws Exception {
        String id = testId(info);
        Map<String, String> params = Map.of("CUST_ID", id, "ORDER_ID", "ORD" + id);

        // 방어적 teardown → setup (멱등성 보장)
        executeSqlTemplate("sql/order-teardown.sql", params);
        executeSqlTemplate("sql/order-setup.sql", params);

        try {
            given().baseUri(BASE_URL)
                .param("custId", id)
            .when().post("/api/order")
            .then().statusCode(200)
                .body("ResultCode", equalTo("0000"));
        } finally {
            executeSqlTemplate("sql/order-teardown.sql", params);
        }
    }
}
```

**SQL 템플릿 파일 규칙**:
- setup/teardown SQL에서 고유해야 하는 값은 `${PLACEHOLDER}` 형식의 플레이스홀더를 사용한다
- 플레이스홀더는 Java 코드에서 `testId()` 기반 값으로 치환된다
- FK 관계가 있는 테이블은 동일한 플레이스홀더 체계를 일관되게 사용한다
- **컬럼 길이 검증**: 각 INSERT 값이 DDL의 `varchar(N)` 제한 이내인지 확인한다. `${PLACEHOLDER}` 치환 후 최대 길이 기준으로 계산한다 (예: `"prefix_" + 9자리` = 16자 → `varchar(15)` 부적합).

```sql
-- src/test/resources/sql/order-setup.sql
INSERT INTO CUSTOMER (CUST_ID, CUST_NM, STATUS) VALUES ('${CUST_ID}', 'TestUser', 'ACTIVE');
INSERT INTO ORDERS (ORDER_ID, CUST_ID, AMOUNT) VALUES ('${ORDER_ID}', '${CUST_ID}', 1000);
```

```sql
-- src/test/resources/sql/order-teardown.sql
-- ✅ 이 테스트가 만든 키만 지운다 (플레이스홀더 한정)
DELETE FROM ORDERS WHERE ORDER_ID = '${ORDER_ID}';
DELETE FROM CUSTOMER WHERE CUST_ID = '${CUST_ID}';
```

**teardown 범위 규칙 (필수)**: `WHERE`는 이 테스트가 만든 `${PLACEHOLDER}` 키로만 한정한다.
`OR <도메인 컬럼> = '<값>'`으로 범위를 넓히거나(`OR primary_emotion = 'CALM'`), WHERE 없는
`DELETE`/`TRUNCATE`/날짜 범위 일괄 삭제를 쓰면 병렬·공유 DB에서 다른 테스트의 데이터를 파괴한다.

**setup 내용 규칙 (필수)**: `setup.sql`이 teardown과 같은 DELETE만 담고 INSERT가 0건이면,
그 위의 조회 단언은 전부 공허하다. 테스트가 조회/갱신할 **대조군 행을 실제로 INSERT**하고,
Happy Path 단언은 그 값과 1:1로 대응시킨다.

**SQL 템플릿 실행 유틸리티**: 위 `PascalCaseBlackBoxTest` 예제의 `executeSqlTemplate(String, Map)` 정의를 그대로 사용한다 — 병렬 안전을 위해 매 호출마다 `getDbConnection()`으로 독립 Connection을 연다.

**금지 사항**:
- `@BeforeAll`에서 테스트 데이터 INSERT 금지 (WireMock/DB 연결 초기화만 허용)
- 여러 테스트 메서드가 동일한 PK 값을 사용하는 것 금지
- `@AfterAll`에서 `DELETE WHERE id IN (...)` 같은 일괄 삭제 금지 (각 메서드가 자기 데이터만 정리)
- **`@BeforeAll`에서 셋업 실패를 삼키고 더미값으로 진행하는 것 금지** (유의미성 규칙 (12)).
  로그인/토큰 획득/스키마 확인이 실패하면 그 자리에서 `fail(...)` 또는 예외 전파로 중단한다.
- **메서드명 해시만으로 만든 실행 간 불변 `testId` 금지** — 위 `RUN_ID` 접두어를 섞는다.

### Step 5: Test Code Validation (정적 검증)

* **Execute**: `skills/check-test-code` — 생성된 테스트 코드와 리소스를 빌드 전에 정적 검증
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py \
    --java-file src/test/java/.../ControllerBlackBoxTest.java \
    --wiremock-dir src/test/resources/wiremock \
    --sql-dir src/test/resources/sql
  ```

* **검증 항목**:
  * 금지 키워드: `@MockBean`, `@Mock`, `mockStatic`, `stubFor(`, `@SpringBootTest`, `@Autowired` 등
  * 추가 금지: `@Transactional` (BlackBox 테스트에서는 트랜잭션 롤백이 아닌 명시적 teardown SQL 사용)
  * 내부 클래스 import: `import com.example.demo.*` 패턴 탐지
  * WireMock JSON 유효성: JSON 파싱 + `request`/`response` 키 존재
  * SQL 파일 존재: setup/teardown SQL 유무
  * 항상 참인 단언: `assertFalse(rs.next())`(PK 조회 후), `size() >= 0` 등 (유의미성 규칙 (1))
  * teardown SQL 스코프: WHERE 없는 DELETE/UPDATE, TRUNCATE, `${PLACEHOLDER}`로 한정되지 않은
    OR 조건 (유의미성 규칙 (6))
  * setup SQL 내용: INSERT 0건 (유의미성 규칙 (5))
  * **B1** 음성 이벤트 단언에 생존성 센티널 부재 (유의미성 규칙 (8-B))
  * **B2** 실패 경로의 count=0 단언 키가 요청에 없음 (유의미성 규칙 (2))
  * **B4** 같은 엔드포인트·같은 상태코드 케이스 2건 이상인데 본문 구분 단언 없음 (규칙 (9))
  * **B8** `@BeforeAll` 더미 폴백 / 셋업 실패 흡수 (규칙 (12))
  * **B7**(경고) 실행 간 불변 `testId`

* **오탐 방지 계약**: 위 B1/B2/B4/B7/B8 검사는 **문자열 리터럴과 주석을 마스킹한 사본** 위에서
  수행된다. Javadoc이나 주석에서 금지 패턴을 *설명*하는 것은 위반이 아니다.
  판단 근거가 메서드 밖에 있으면(요청 본문이 파라미터로 넘어오는 등) 검사를 건너뛴다 —
  미탐(놓침)은 리뷰에서 보이지만 오탐은 정상 코드를 막기 때문이다.

* **Action**:
  * 검증 통과 (exit 0) → Step 5-B로 진행
  * 검증 실패 (exit 1) → 위반 사항 수정 후 재검증

### Step 5-B: 빌드 선택 여부 정적 검증 (공허한 green 1차 차단)

`conventions.blackbox` 가 존재하는 저장소에서는 **반드시** 다음을 통과해야 한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . \
  --verify-selection <생성한 클래스 FQN 또는 클래스명> \
  --task <conventions.blackbox.task_id>
```

* exit 0 → 통과. exit 1 → 출력의 `remedy`(추가할 태그 / 클래스명 접미사 / 패키지)를 적용하고 재실행.
* 이 스킬은 캐시를 쓰지 않고 항상 저장소를 다시 스캔하므로, 방금 생성한 클래스가 그대로 검증된다.
* exit 2(태스크 판정 불가)면 태스크 id를 `--task`로 명시한다.

### Step 6: Test Execution, Self-Correction & Coverage Augmentation

#### Step 6-0: 빌드 선택 여부 실행 확인 (공허한 green 최종 차단 — 생략 금지)

정적 예측은 보조 수단이다. 본 실행 전에 **실제 빌드 도구로 선택 건수가 0이 아님**을 확인한다.

```bash
# Gradle — 0건이면 "No tests found for given includes" 로 실패한다
./gradlew <blackbox-task> --tests '*.<GeneratedClassName>'
# 실행 건수 확인 (tests="0" 이면 공허한 green → 실패로 처리)
grep -h 'tests="' build/test-results/<blackbox-task>/TEST-*.<GeneratedClassName>.xml

# Maven surefire (프로파일 사용 시)
./mvnw test -P<profile> -Dtest=<GeneratedClassName>
grep -h 'tests="' target/surefire-reports/TEST-*.<GeneratedClassName>.xml

# Maven failsafe
./mvnw verify -Dit.test=<GeneratedClassName>
grep -h 'tests="' target/failsafe-reports/TEST-*.<GeneratedClassName>.xml
```

* 실행 전에 해당 결과 디렉토리의 이전 XML을 지우거나, 파일명에 생성 클래스명을 포함시켜
  **이번 실행 결과만** 보도록 한다.
* `tests="0"` 이거나 결과 XML 자체가 없으면 **green으로 보고하지 않는다.** Step 5-B로 되돌아간다.
* 저장소에 블랙박스 전용 태스크가 없으면(= `conventions.blackbox == null`) 이 확인을 생략하되,
  그 사실을 보고에 명시한다.

> **상세 실행 절차, JaCoCo 커버리지 측정 루프, 보강 기준은 `run-tests` 스킬를 참조한다.**
> 이 문서에서는 테스트 코드 생성까지(Step 5)의 규칙을 정의하고, 실행/보강 루프는 `run-tests` 스킬에 위임한다.

테스트 코드 생성 완료 후 반드시 다음을 확인:

* **테스트 플랜 산출물 대조**: `.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md`의 체크리스트를 1:1 대조하여 모든 항목에 대응하는 테스트 메서드가 존재하는지 확인한다.
* **Invalid Input 변조 산출물 대조**: `.bbtg/artifacts/invalid-input-plan/{ClassName}_{MethodName}.md`의 Invalid Input 케이스가 테스트 코드에 모두 반영되었는지 확인한다.
* `plan-tests` 산출물의 모든 `exception_paths[]` 항목이 테스트 메서드에 매핑되는지 확인한다.
* `plan-tests` 산출물의 모든 RED 파라미터에 대해 Invalid Input/Error Path 테스트 케이스가 존재하는지 확인한다.
* 산출물에 있는 케이스를 빠뜨리는 것은 금지한다.

---

## 📌 Test Naming & Coverage Rules

All test methods MUST use the naming convention `PREFIX_{api}_{scenario}`:

| Prefix | Purpose | Required Coverage |
|--------|---------|-------------------|
| `happyPath_` | Happy Path | ≥3 success cases (200 OK) with DB state verification. 서로 다른 입력 조합, 경계값, 또는 다른 정상 시나리오로 구성 |
| `invalidInput_` | Validation | Invalid Input 표준 rule 기반: `invalidInput_{paramName}_{RULE}` 형식. NULL, EMPTY는 RED 전체, WHITE_SPACE/SPECIAL_CHAR/LENGTH_EXCEEDED/LENGTH_SHRUNK/INVALID_FORMAT은 조건부 적용. `mutate-red-params` 스킬로 자동 생성 |
| `errorPath_` | Exception | Business exceptions: 404 Not Found, 409 Conflict, etc. |

---

## 🔧 테스트 실행 요구사항

테스트 실행 전 다음이 준비되어야 한다:

1. **Docker 환경 기동**: Pre-Step에서 생성한 `docker/docker-compose.yml`로 전체 환경이 기동되어 있어야 함
   ```bash
   docker compose -f docker/docker-compose.yml up -d
   ```
   이 명령으로 app(JaCoCo agent 포함) + DB + WireMock + LocalStack이 모두 기동된다.
   app 서비스의 health check가 healthy가 될 때까지 대기한다.

2. **외부 API URL 오버라이드**: `docker-compose.yml`의 app 서비스 `environment` 섹션에서 외부 연동 URL이 Docker 네트워크 내 WireMock 서비스(`wiremock:8080`)를 가리키도록 설정. Step 3-C에서 새로운 외부 연동이 발견될 때마다 누적 반영한다.

3. **테스트 실행**: Docker 환경이 기동된 상태에서 `server-coverage` 스킬의 `--docker-compose` 모드를 사용한다. app 컨테이너 기동 → 테스트 실행 → app 종료 → JaCoCo 리포트 생성을 한 번에 수행한다. 상세 절차는 `run-tests` 스킬를 참조.

   > **NOTE**: 시스템 프로퍼티의 URL/포트는 `docker-compose.yml`의 포트 매핑과 일치해야 한다.
   > app: `8080:8080`, DB: `13306:3306`, WireMock: `9090:8080` 등.

---

## ✅ Pre-Delivery Checklist

Before delivering test code, verify ALL items:

* [ ] `find-external-calls --include-di-analysis` 실행하여 외부 연동 탐지 완료 (Step 3-C)
* [ ] HTTP 기반 외부 연동은 WireMock stub으로만 처리 (내부 모킹 0건)
* [ ] `pattern: "event_publish"` 연동이 있으면, 컨슈머로 **페이로드를 단언**하는 케이스 존재
      (프로퍼티 bypass로 발행을 꺼버리지 않았음)

**테스트 유의미성 (뮤테이션 관점 — 전부 필수)**

* [ ] 모든 단언이 "구조적으로 항상 참"이 아님 (PK 조회 후 `assertFalse(rs.next())`,
      요청에 없는 키로 count=0, `size() >= 0` 류 없음)
* [ ] 모든 실패 경로(Invalid Input/Error Path) 케이스에 **DB 미변경 단언**이 있음
* [ ] **[B2]** 그 "행 미생성" 단언의 키가 **요청에 실제로 담긴 값**임
      (요청에 식별자가 없으면 총행수 델타/시각 기준으로 검증했거나 "상태코드 전용 테스트"로 라벨함)
* [ ] **[B1]** 음성 단언(이벤트 미발행/부수효과 부재)마다 **생존성 센티널**이 짝지어져 있음
      — 브로커 주소를 틀리게 바꾸면 그 케이스가 실패하는가로 자체 점검
* [ ] **[B4]** 같은 엔드포인트에서 같은 상태코드를 기대하는 케이스가 2건 이상이면
      응답 본문의 **분기별로 값이 달라지는** 구분 필드까지 단언함
* [ ] **[B5]** `inspect-auth`가 인증을 식별했으면 무토큰/형식오류/**위조 서명**/만료/권한부족
      케이스가 존재함 (`validateToken`을 `return true`로 바꾸면 실패하는가)
* [ ] **[B6]** WireMock 대상 외부 연동마다 5xx/타임아웃/빈 body/계약위반 값 케이스가 존재함
* [ ] **[B7]** `testId`가 실행 단위 난수 접두어(`RUN_ID`)를 포함함 (실행 간 불변 아님)
* [ ] **[B8]** `@BeforeAll`/`@BeforeEach`가 셋업 실패를 삼키지 않음 (더미 토큰 폴백 0건)
* [ ] Invalid Input 케이스마다 위반이 **정확히 1건**만 주입됨 (단축평가로 가려지지 않음)
* [ ] 변조값이 setup/teardown SQL 템플릿 플레이스홀더에 들어가지 않음 — 변조는 API 요청에서만
      주입하고, SQL 픽스처 키는 `[A-Za-z0-9_-]` 로 제한함 (유의미성 규칙 (13))
* [ ] **[B3]** 분기별 픽스처가 판별력 있음 — 인접 분기 조건으로 치환해도 같은 결과가 나오는
      값을 쓰지 않았음(치환 테스트 통과)
* [ ] 경계값 케이스 포함 (`available == amount`, `amount - 1`, `amount + 1` 등)
* [ ] `setup.sql`에 실제 시드 INSERT가 있음 (teardown과 동일한 DELETE만 있지 않음)
* [ ] `teardown.sql`이 이 테스트의 `${PLACEHOLDER}` 키로만 한정됨
      (도메인 값 전역 삭제·WHERE 없는 DELETE·TRUNCATE 없음)
* [ ] 프레임워크 기본 응답(Spring ProblemDetail 등)을 계약으로 고정한 케이스에는
      "커스텀 핸들러 미동작 의심" 경고 주석과 보고 기재가 있음
* [ ] 자가 점검 통과: **"검증 대상 SUT 코드를 지우면 이 테스트가 실패하는가?" = 예**
* [ ] WireMock stub은 `{xxx}-test.json` 파일로 외부화 (inline stub 금지)
* [ ] SQL 파일 네이밍: `{api-kebab}-setup.sql`, `{api-kebab}-teardown.sql`
      (`{api-kebab}` = `{path-kebab}-{http-method-lower}` — 같은 경로의 GET/POST/PUT은 **서로 다른 파일**)
* [ ] 각 API 테스트의 setup SQL이 자기 완결적 (인증 데이터 포함, 다른 API 테스트와 SQL 공유 없음)
* [ ] 같은 Controller의 다른 API 테스트와 ID 범위가 겹치지 않음
* [ ] 각 테스트 메서드가 `TestInfo`를 받아 `testId(info)`로 고유 ID를 생성하여 사용
* [ ] `@BeforeAll`에서 테스트 데이터 INSERT 없음 (인프라 초기화만 허용)
* [ ] 커버리지 보고 시 **metric type을 명시**했고(INSTRUCTION/BRANCH/LINE/METHOD),
      클래스 BRANCH를 병기했으며, 미커버를 3분류(범위 밖/도달 불가/도달 가능-미작성)로
      분류했음 — `assess-coverage --uncovered --classification` 참조
* [ ] SQL 파일이 `${PLACEHOLDER}` 템플릿을 사용하여 메서드별 고유 데이터 생성
* [ ] 각 `@Test` 메서드가 try-finally로 자기 데이터를 정리
* [ ] DB 검증은 직접 JDBC로 수행
* [ ] SQL setup + teardown files generated with correct FK order
* [ ] SQL 픽스처의 모든 문자열 값이 DDL 컬럼 `varchar(N)` 길이 이내 (플레이스홀더 치환 후 최대값 기준)
* [ ] DB state verification after data-modifying API calls
* [ ] Tests are idempotent (can run repeatedly without side effects)
* [ ] 테스트 코드를 별도 프로젝트로 복사해도 컴파일/실행 가능
* [ ] 시스템 프로퍼티로 서버 URL, DB 정보를 외부에서 주입 가능
* [ ] `plan-tests` 실행하여 필수 테스트 케이스 산출물 생성 완료 (Step 2, 내부에서 collect-key-params + collect-test-scenarios 자동 호출)
* [ ] 산출물 체크리스트의 모든 항목에 대응하는 테스트 메서드 존재
* [ ] RED 파라미터 전체에 대해 Invalid Input/Error Path 테스트 케이스 존재
* [ ] RED 파라미터에 Invalid Input 표준 rule(NULL, EMPTY 필수 + 조건부 WHITE_SPACE/SPECIAL_CHAR/LENGTH_EXCEEDED/LENGTH_SHRUNK/INVALID_FORMAT) 적용 확인 (`mutate-red-params` 스킬 산출물 대조)
* [ ] All values (field names, URLs, types) sourced from skill outputs, not hallucinated
* [ ] Happy Path/Invalid Input/Error Path 네이밍 규칙 준수
* [ ] Happy Path assertion에 `notNullValue()`, `not(empty())`, `greaterThanOrEqualTo()` 등 느슨한 matcher가 없음 — 모든 필드를 setup SQL 값과 `equalTo()`로 비교
* [ ] `anyOf()` matcher가 단 하나도 없음 — statusCode, body 모두 정확히 하나의 값으로 검증 (`anyOf`, `not(equalTo(...))` 금지)
* [ ] `inspect-auth` 실행하여 인증 헤더/throw 분기 분석 완료 (Step 3-B)
* [ ] `inspect-auth`의 `ddl_missing_tables`/`ddl_missing_columns`가 비어있음 (인터셉터 DB 의존성이 DDL에 모두 존재)
* [ ] `auth_db_dependencies`의 테이블 데이터가 setup SQL에 포함됨 (인증 통과용)
* [ ] `check-test-code` 실행하여 정적 검증 통과 (Step 5, exit 0)
* [ ] `scan-test-assets` 실행하여 기존 테스트 자산 스캔 완료 (Step 0.5)
* [ ] 기존 테스트가 이미 커버하는 시나리오는 생성하지 않았거나, 클래스 Javadoc `Existing coverage:` 에 명시 표기됨
* [ ] `scan-test-assets --check-duplicate` 로 판정을 수행했고, `duplicate` 로 생략한 케이스가 그 출력과 1:1 일치함 (눈대중 대조 금지)
* [ ] `partial`/`new` 로 판정된 케이스는 빠짐없이 생성됨 (확신 없으면 생성)
* [ ] `black_box_safe: true` 인 기존 공용 지원 클래스가 있으면 상속하여 재사용했고, 그 기능을 중복 구현하지 않음
* [ ] 지원 클래스를 재사용한 경우 생성 클래스가 **같은 패키지**에 있어 내부 클래스 import가 없음
* [ ] `conventions.blackbox.required_tags` / `recommended_class_suffix` / `recommended_package` 준수
* [ ] `scan-test-assets --verify-selection` 통과 (Step 5-B, exit 0)
* [ ] 실제 빌드 태스크 실행에서 선택 건수 > 0 확인 (Step 6-0) — `tests="0"` 인 green은 불합격

---

## 🚫 복수 API 엔드포인트 요청 시 파이프라인 생략 금지 (CRITICAL)

사용자가 여러 API 엔드포인트에 대해 한꺼번에 테스트 생성을 요청하더라도, **각 엔드포인트(핸들러 메서드)마다 반드시 전체 파이프라인(Step 0~6)을 개별 실행**해야 한다.

### 절대 금지 사항

* **test-plan 산출물 없이 테스트 코드를 생성하는 것은 금지한다.** 코드를 직접 읽고 "대충" 테스트를 만드는 것은 분기 경로 누락의 원인이 된다.
* 각 엔드포인트에 대해 최소한 Step 2(`plan-tests`)는 반드시 실행하여 `.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md` 산출물을 생성해야 한다.
* 산출물이 존재하지 않는 엔드포인트의 테스트 코드는 Step 4(Test Code Generation)로 진행할 수 없다.

### 컨텍스트 한계 도달 시 처리

한 세션에서 모든 엔드포인트를 처리할 수 없는 경우:

1. 현재 세션에서 완료한 엔드포인트 목록과 남은 엔드포인트 목록을 명시한다.
2. 다음 세션에서 남은 엔드포인트부터 이어서 전체 파이프라인(Step 0~6)을 실행한다.
3. **파이프라인을 생략하고 빠르게 끝내는 것은 절대 허용하지 않는다.**

### 검증 기준

* 모든 엔드포인트에 대해 `.bbtg/artifacts/test-plan/` 산출물이 존재해야 한다.
* 각 산출물의 체크리스트 항목과 테스트 메서드가 1:1 대응해야 한다.
* 산출물에 있는 케이스가 테스트 코드에서 누락되면 해당 테스트는 불합격이다.

Follow these instructions exactly whenever asked to generate integration tests for this project.
