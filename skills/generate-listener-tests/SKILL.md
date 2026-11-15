---
name: generate-listener-tests
description: "Generate black-box tests for @KafkaListener and @RabbitListener message consumers in Spring Boot apps: publish to a real broker, wait on a completion barrier (Kafka offset commit / RabbitMQ queue drain), and verify through business DB state, DLT/DLQ and reply messages, with tid-correlated isolation (shared_correlated, isolated_instance, serialized). Use when the target app has @KafkaListener/@RabbitListener entry points and no HTTP controllers, Spring Batch jobs or schedulers for the requested target."
metadata:
  compatibility: "Spring Boot 3.x (2.7 unverified), Kafka/RabbitMQ, Java 8+ test syntax, Maven/Gradle"
---

## 사전 확인 (파이프라인 시작 전 필수)

1. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list` 결과 `entry_points`에 `message_listener` 행이 있어야 한다. 없으면 이 지시서를 쓰지 않는다.
2. 호스트에 Docker, JDK 17(`mvn`/`java`/`javac`, `JAVA_HOME` 또는 PATH), `pip install -r requirements.txt` (tree-sitter, tree-sitter-java) 가 있어야 한다. 없으면 사용자에게 안내한다.
3. `mkdir -p .bbtg/references .bbtg/artifacts`. `.bbtg/references/`의 DDL(`*.sql`)은 `derive-test-data`·setup SQL 작성의 근거다 (→ `generate-tests/SKILL.md` §Reference Documents).
4. 지원 DB: run 스키마·테스트별 스키마는 MySQL/MariaDB 만이다. PostgreSQL 이면 공유 SUT 는 기본 DB 에 붙고(teardown 은 상관 범위 DELETE), 상관 `none` 진입점은 `serialized` 로 간다. 그 외는 "한계" 절을 사용자에게 알린다.
5. **JMS/SQS 진입점**은 정적 탐지와 케이스 제안까지만 한다. `generation: unsupported` 로 나오는 진입점은 "런타임 미검증 — 이번 릴리스는 생성하지 않음" 이라고 사용자에게 보고하고 테스트를 생성하지 않는다.

# BBTG — Message Listener Black-Box Test Generation

`@KafkaListener`/`@RabbitListener` 를 **별도 프로세스(컨테이너)** 로 띄운 SUT 에 대해, 테스트가 **실제 브로커에 메시지를 발행**하고 처리 완료를 기다린 뒤 업무 DB·DLT/DLQ·회신 메시지로 결과를 단언하는 블랙박스 테스트를 만든다. 순서는 Pre-Step → L0 → L1 → L2 → L3 → L4 → L5 → L6 이며 생략하지 않는다.

## Core Principles

공통 원칙은 **`skills/generate-tests/SKILL.md` §Core Principles(1~10) · §Step 0.5 · §Step 4 유의미성 규칙을 그대로 따른다** (내부 클래스 import 금지, 내부 모킹 금지, 직접 JDBC 검증, 실제 DB, Zero Hallucination, 구체적 assertion). RestAssured 항목은 HTTP 전용이라 적용하지 않는다. 리스너 고유 원칙은 다음과 같다.

1. **SUT DTO 를 import 하지 않는다 (LB1).** 페이로드는 리터럴 JSON 텍스트 블록(또는 문자열·바이트)으로 만든다. DTO 를 쓰면 SUT 타입 변경이 컴파일 오류로 숨겨진다. `@SpringBootTest`, `@EmbeddedKafka`, `@SpringRabbitTest`, 테스트 코드의 `@KafkaListener`/`@RabbitListener`, 대상 리스너 클래스 `new` 도 금지다.
2. **모든 메시지에 두 가지를 넣는다.** 헤더 `bbtg-tid: <tid>`(프로브가 자동 부착)와 batch-map `correlation.field` 에 tid 값(예: `orderId = "<tid>-1"`). DB 단언 SQL 은 이 값으로 범위를 한정한다 (LB4).
3. **단언은 관측 결과로.** `assert*` 인자가 DB 조회(`ListenerEnv.sharedDb()`, `s.db()`)나 프로브 수신 결과(`awaitRecord`/`awaitMessage` 반환값, `recordsWithTid`/`messagesWithTid`)를 포함해야 한다. `Sent`/`offset` 만 단언하지 않는다 (LB2).
4. **부정 단언 앞에는 awaitProcessed 가 먼저 나온다 (LB5).** 0·불변·`assertFalse`·`isEmpty` 단언 앞에는 같은 메서드 안에서 완료 장벽이 있어야 한다. 장벽 없는 부정 단언은 "아직 처리 전" 을 "처리 안 됨" 으로 오판한다. `completion.mode` 별 규칙은 L0 표를 따른다.
5. **타임아웃은 모두 리터럴.** 대상 호출(`.send(`, `.publish(`, `.awaitProcessed(`, `.awaitRecord(`, `.awaitMessage(`, `ListenerLauncher.startIsolated(`)의 `Duration.ofX(N)` 은 정수 리터럴이고 10분을 넘기지 않는다 (LB3).
6. **수명은 try-with-resources.** `KafkaProbe`/`RabbitProbe`/`ListenerLauncher`/`TestSchema` 는 try-with-resources 또는 `finally` 의 `close()` 안에서만 쓴다 (LB6).
7. **로그 단언 금지 (LB8).** `docker logs`·`stdout()` 를 assert 인자로 쓰지 않는다. 진단 보조로만 쓴다.
8. **지원 클래스는 직접 작성하지 않는다.** L4 의 복사 규칙(항상 / 브로커·모드별 조건부)을 따른다.
9. **빌드 파일을 자동으로 수정하지 않는다.** L4 의 의존 검사만 하고, 없으면 안내 후 멈춘다.

## 대상 모듈 `java_release`에 맞는 문법

생성 테스트와 복사하는 지원 클래스는 **대상 모듈의 Java 수준으로 컴파일**돼야 한다. 코드를 쓰기 전에 `.bbtg/artifacts/test-env/runtime.json`의 `java_release`(멀티 모듈이면 대상 모듈 `modules[*].java_release`, Boot 출력은 `project.java_release`)를 읽는다. 자세한 대응표·`check-test-code` 금지 토큰 표·지원 클래스 복사·테스트 위치·테스트 의존 선언은 공용 문서 [`docs/java-level-compat.md`](../../docs/java-level-compat.md)를 따른다. 요약:

- `java_release` ≤ 16 이면 `record`·`var`·텍스트 블록·switch 화살표·`List.of`/`Map.of`·`isBlank`/`strip`·`java.net.http` 등을 쓰지 않는다. 이 문서의 예시는 Java 8 문법(`J8.listOf`·`J8.mapOf`, `String.format`)으로 쓰여 있다. `J8.java`·`J8Http.java`는 지원 클래스와 항상 함께 복사한다.
- 테스트 파일은 `runtime.json.modules[*].test_source_root` 아래에 둔다(Maven·Gradle `<module>/src/test/java`, Ant·Eclipse `bbtg-test/java`).
- Dockerfile `FROM`은 `runtime_image`(예: Java 8 → `eclipse-temurin:8-jre`), jar 경로는 `<module>/target/*.jar`(Gradle `<module>/build/libs/*.jar`)다. 테스트 의존은 Maven·Gradle이면 사용자가 빌드 파일에 선언하도록 안내하고, Ant·Eclipse면 실행기가 준비하므로 선언하지 않는다.

## Pre-Step: 테스트 환경 구성 (프로젝트당 1회, 1·2차와 함께 쓰면 한 번만)

1. 브로커 서비스와 리스너 서비스를 포함한 compose 를 꺼낸다:
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --write-ddl docker/init-db
   python3 -c 'import json,sys; sys.stdout.write(json.load(open(sys.argv[1]))["recipes"]["compose_listener"])' \
     .bbtg/artifacts/test-env/<프로젝트>.json > docker/docker-compose.yml
   ```
   서비스명은 고정이다: `db`, `wiremock`, `kafka`, `rabbitmq`, `listener`(SUT 원래 entrypoint, 공유), `listener-isolated`(PropertiesLauncher + `/bbtg`, 폴백 전용). 호스트 포트는 MySQL 13307, WireMock 9091, Kafka 19092, Rabbit 5673/15673 이고 이미지는 `apache/kafka:3.8.0`·`rabbitmq:3.13-management` 이다. Rabbit 레시피는 management 통계 간격을 500ms 로 낮춘다.
   - **2차 진입점(스케줄 발행 관측 `scheduledPublish`)도 같은 프로젝트에서 만들면** `compose_listener` 뒤에 `recipes.compose_scheduled` 의 `scheduled`·`scheduled-inject` 서비스 블록을 이어 붙인다(`run-scheduled-job` 이 두 서비스를 요구한다). 기반 서비스(db·wiremock·kafka·rabbitmq)는 `compose_listener` 의 것을 그대로 쓴다.
   - **외부 HTTP 호출(`external_isolation.mode == url_prefix`)**: 공유 SUT 는 테스트별 인자를 받지 않으므로 `url_properties` 의 각 키를 `listener`·`listener-isolated` 서비스 `environment` 에 WireMock(`http://wiremock:8080`)으로 둔다(예: `APP_PARTNER_BASE_URL: "http://wiremock:8080"`, `generate-tests/SKILL.md` §외부 API URL 오버라이드와 같은 규칙). 스텁은 요청 경로·본문에 들어가는 상관값(tid)으로 범위를 한정한다. SUT 가 요청에 상관값을 싣지 않으면 공유 SUT 에서는 테스트별 스텁을 구분할 수 없다 — 이 한계를 사용자에게 알린다.
2. `docker/Dockerfile` 은 1·2차와 같다 (fat JAR 전제).
3. `src/test/resources/junit-platform.properties` 가 없을 때만 1차와 같은 병렬 설정으로 만든다.
4. 빌드·오버라이드·프로브:
   ```bash
   mvn -q -DskipTests package
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-listener-tests/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-listener \
     --db-url "jdbc:mysql://localhost:13307/orderdb" --db-user order_user --db-password order_pass \
     --db-admin-user root --db-admin-password root_pass \
     --build-override --probe-startup --batch-parallelism <N>
   ```
   `--build-override` 는 `ListenerIsolationConfig` 를 포함한 `docker/bbtg-override/override.jar` 를, `--probe-startup` 은 `.bbtg/artifacts/test-env/listener-startup.json` 을 만든다. `isolation_ok`, `injection_ok`, `grant_ok`, `shared_ready_seconds`, `isolated_ready_seconds`, `recommended_allowance_seconds` 를 확인한다. `isolation_ok=false` 면 `isolated_instance` 진입점은 `serialized` 로 내려간다. 이 문서 속 `bbtg-gen-listener`, `order_user/order_pass`, `root/root_pass`, 포트, `orderdb` 는 예제 리터럴이다. 프로젝트에 맞게 바꾼다.
   - **2차(`run-scheduled-job`)와 같은 프로젝트에서 쓰면 `run-listener-tests --build-override` 를 가장 마지막에 실행한다.** `run-scheduled-job --build-override` 가 만드는 `override.jar` 에는 `ListenerIsolationConfig` 가 없어 덮어쓰면 폴백 인스턴스가 기동하지 않는다.
   - allowance 리터럴 = `recommended_allowance_seconds`. L4 에서 `Duration.ofSeconds(N)` 정수 리터럴로 굳힌다.

## L0: inspect-batch

**Fast Path**: `.bbtg/artifacts/batch-map/{file_stem}.json` 이 있고 `listener-startup.json` 이 그 뒤에 만들어졌다면 재사용한다 (소스가 바뀌었다고 의심되면 재실행).

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --listener com.example.order.listener.OrderEventListener#onOrderCreated
```

옵션: `--listener-isolation shared_correlated|isolated_instance|serialized`(격리 모드 강제, `--listener` 와 함께만), `--spring-profile <p>`, `--prop key=value`(반복 가능, 최우선). 설정 해석은 `application*` 파일·프로필·`--prop` 까지만이다. 환경 변수·Config Server·암호화 값으로만 정해지는 group/목적지는 `--prop` 로 직접 지정한다.

batch-map 에서 `broker`, `destination`, `group`, `serialization`, `error_handling`(`dlt`, `backoff`, `retryable_topic`), `reply`, `rabbit.routes`, `correlation`, `completion`, `isolation`, `competing_peers`, `fanout_peers`, `injection`, `external_calls`, `generation`, `runtime_verified`, `warnings`, `file_stem`, `pascal_name` 을 읽고 이후 모든 단계가 이 값만 쓴다 (추측 금지). `generation != supported` 면 그 진입점은 생성하지 않고 사유(`generation_reasons`)를 보고한다.

### 격리 모드 (`isolation.mode`)

| 모드 | 조건 | 실행 모델 | 락 |
|---|---|---|---|
| `shared_correlated` (기본) | `correlation.mode` 가 `payload_field`/`numeric_range` | run 당 공유 SUT(`listener`) + run 스키마 1개. 실행기가 테스트 JVM 전에 띄우고 준비 게이트를 통과시킨다 | `@ResourceLock("listener:<목적지>", READ)` + `batch:global` READ |
| `isolated_instance` (폴백) | 상관 `none` 또는 `competing_peers[]` 존재 + 목적지 외부화 + `injection.isolation_ok` | 테스트마다 `ListenerLauncher.startIsolated` 로 `listener-isolated` + 테스트별 스키마 + 목적지/group `<원래>.<tid>` | `batch:global` READ |
| `serialized` (최후) | 상관 `none` 이고 위 조건 불충족, 경쟁 소비자 없음 | 공유 SUT. 기준선 차분 단언 | `@ResourceLock("listener:<목적지>", READ_WRITE)` + `batch:global` READ |

- 바인딩 기반 Rabbit 리스너(`@QueueBinding`)는 `isolated_instance` 후보가 아니다. 상관이 `none` 이면 `serialized` 다.
- `competing_peers[]` 가 있는데 `isolated_instance` 조건도 못 채우면 `generation: unsupported`("경쟁 소비자 — 대상을 특정할 수 없음")로 나온다. 생성하지 않는다.
- **확인 질문 (`isolation.pending_choice == true`).** `correlation.mode == uncertain` 이면 batch-map 에 `serialized` + `pending_choice=true` 로 기록된다. 사용자에게 `shared_correlated` / `isolated_instance` / `serialized` 3택을 묻고, 고르면 `--listener-isolation <선택>` 으로 batch-map 을 다시 만든다. 무응답이면 `serialized` 로 진행한다 (보수적).
- 경고: `coexisting[]` 의 가드 없는 Runner/스케줄 작업은 "차단 불가" 를 사용자에게 알린다. 하드코딩 스케줄 작업은 경고만 낸다.

### 완료 장벽 (`completion.mode`)

| `completion.mode` | 지시서 동작 |
|---|---|
| `offset_commit` (기본) | `awaitProcessed` 뒤 DB 단언 (긍정·부정 모두). Kafka 는 커밋 오프셋 ≥ `sent.offset + 1`, Rabbit 은 큐 소진(compose 브로커면 `rabbitmqctl` 실시간 ready·unacked, 그 밖에는 management 통계 휴리스틱) |
| `terminal_topic` (`@RetryableTopic`) | `awaitProcessed` 는 1차 시도 완료만 뜻한다. DLT `awaitRecord` 또는 `ListenerEnv.awaitDb` 로 **종단 상태**를 기다린다. `awaitProcessed` 만 있으면 LB5 위반 |
| `poll_only` (`@Async`·실행기 위임·비동기 ack·`enable.auto.commit=true`·Rabbit `NONE` ack) | `ListenerEnv.awaitDb` 긍정 단언만. **부정 단언 케이스는 생성하지 않는다** (경고) |

`extra_timeout_ms` 가 있으면 타임아웃 리터럴에 더한다 (예: `AckMode.TIME` 의 `ackTime`).

## L1: 기존 자산·스택

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "listener com.example.order.listener.OrderEventListener#onOrderCreated"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .
```

`query.existing[]` 에 같은 진입점의 테스트가 있으면 중복 생성하지 않고 부족한 케이스만 추가한다. 기존 지원 클래스(`Db`, `WireMockStubs` 등)는 재사용한다.

## L2: plan-tests

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind listener \
  --batch-map .bbtg/artifacts/batch-map/order-event-listener-on-order-created.json
```

계획 케이스를 임의로 빼거나 추가하지 않는다.

| 케이스 | 전제 | 기대 |
|---|---|---|
| `happyPath_<method>` | 항상 | 발행 → 장벽 → tid 범위 DB 결과 |
| `invalidPayload_<method>` | 본문에 검증 분기 | 장벽 → DB 불변. DLT 가 있으면 `bbtg-tid` 레코드 1건 |
| `poisonMessage_<method>` | `error_handling_deserializer == true` 또는 `format ∈ {string, bytes}` (Rabbit 은 변환 예외 처리 경로) | 역직렬화 불가 본문 → 장벽 → DB 불변 + DLT/DLQ 1건. **`ErrorHandlingDeserializer` 가 없는 JSON 리스너는 생성하지 않는다** (독성 메시지가 공유 SUT 컨슈머를 무한 재시도 루프에 빠뜨린다) |
| `retryThenDlt_<method>_<external>` | 외부 호출 + DLT | WireMock 5xx(`/t/<tid>/…`) → 장벽 → DLT 1건(헤더 tid) + 요청 수 = `max_attempts` (GET 이 아니면 `WireMockStubs.count("POST", path)` 처럼 메서드를 준다 — `count(path)` 는 GET 만 센다) |
| `retryRecovers_<method>_<external>` | 외부 호출 + `max_attempts ≥ 2` | WireMock 시나리오(1회 5xx 후 200) → DB 결과 1건 + 요청 수 2 |
| `reply_<method>` | `reply.destination` | `subscribe(reply)` 먼저 → 발행 → `awaitRecord`(tid 포함) 페이로드 단언 |
| `duplicateDelivery_<method>` | 본문에 존재 확인(`existsBy…`/`FOR UPDATE`/`INSERT IGNORE`/`ON DUPLICATE KEY`) | 같은 메시지 2회 → 장벽 2회 → DB 1건 |
| `fanout_<method>` | `fanout_peers[]` | 두 리스너 결과 모두 |
| `isolatedHappyPath_<method>` | `isolated_instance` | 폴백 인스턴스 + 테스트 스키마 전체 단언 (집계값 정확 일치) |
| `serializedDelta_<method>` | `serialized` | 기준선 차분 |
| `scheduledPublish_<scheduled>` | 2차 진입점이 `KafkaTemplate.send` 로 발행 | `generate-scheduled-tests/SKILL.md` §scheduledPublish 를 따른다 |

## L3: 의존성·외부 호출·테스트 데이터

1. `dependency-map` 을 먼저 실행한다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind listener \
     --batch-map .bbtg/artifacts/batch-map/order-event-listener-on-order-created.json
   ```
2. 병렬로 (서로 독립):
   - `find-external-calls` 를 시작 메서드에 실행하고 산출물을 `inspect-batch --listener … --external-calls <json>` 에 넘겨 `external_isolation` 을 확정한다.
   - `derive-test-data` (dependency-map 산출물 이후에만). 상관 필드 값은 `${TID}` 기반으로 만든다:
     ```bash
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py \
       --entry "listener com.example.order.listener.OrderEventListener#onOrderCreated" \
       --dependency-map .bbtg/artifacts/dependency-map/order-event-listener-on-order-created.md
     ```
3. 외부 호출 처리는 `generate-tests/SKILL.md` §Core Principles 4번 표를 따른다 (HTTP 만 WireMock).
4. 숫자 상관(`correlation.mode == numeric_range`): tid 를 문자열로 넣을 수 없으므로 `ListenerEnv.numericId(tid, n)` (`0 ≤ n < 1000`, `Long`/`BIGINT` 전용)을 페이로드 필드와 SQL 바인딩에 쓴다.

## L4: 코드 생성

### 산출물과 네이밍

| 산출물 | 이름 |
|---|---|
| 테스트 클래스 | `{Pascal}ListenerBlackBoxTest` (`pascal_name` 사용) |
| setup SQL | `sql/{file_stem}-setup.sql` (참조 데이터, tid 범위) |
| teardown SQL | `sql/{file_stem}-teardown.sql` — **tid 범위 DELETE 만**. 공유 SUT 의 run 스키마는 실행이 끝나면 통째로 버려진다 |
| WireMock 스텁 | `wiremock/{file_stem}-{external}-{scenario}.json` (`"urlPathPattern": "/t/${TID}/…"`) |
| 지원 클래스 | 아래 복사 규칙대로 (프로젝트당 1회) |

### 지원 클래스 복사 (진입점에 따라 필요한 만큼)

직접 작성하지 말고 테스트 소스 루트(테스트 클래스와 같은 패키지)에 복사한 뒤 첫 줄 `package ${PACKAGE};` 만 실제 패키지로 치환한다. 이미 있으면 재사용한다. 전부 복사하면 쓰지 않는 브로커의 클라이언트 jar 가 없을 때 컴파일이 깨지므로, **필요한 것만** 복사한다.

| 항상 복사 (브로커 클라이언트 jar 불필요) | 파일 |
|---|---|
| `skills/generate-batch-tests/templates/` | `BatchLauncher.java`, `Db.java` |
| `skills/common_lib/java_templates/` | `SchemaDb.java`, `TestSchema.java`, `J8.java`, `J8Http.java` — 지원 클래스는 Java 8 소스이고 JDK 9+ API 를 같은 패키지의 헬퍼로 부르므로 `J8.java`·`J8Http.java` 를 **항상** 함께 복사한다(4d, 2행 `// bbtg-support-version: 4d` 표식은 지우지 않는다) |
| `skills/generate-scheduled-tests/templates/` | `MiniJson.java`, `WireMockStubs.java` |
| `skills/generate-listener-tests/templates/` | `ListenerEnv.java` (Kafka/Rabbit 클래스를 참조하지 않는다. Rabbit `Route` 는 `RabbitProbe.route(…)` 가 맡는다) |

| 조건부 복사 | 복사 조건 | 필요한 test classpath jar |
|---|---|---|
| `KafkaProbe.java` | 대상 중 Kafka 진입점이 하나라도 있을 때 | `kafka-clients` |
| `RabbitProbe.java` | 대상 중 Rabbit 진입점이 하나라도 있을 때 | `amqp-client` |
| `ListenerLauncher.java` | `isolation.mode == isolated_instance` 진입점이 있을 때만 | **`kafka-clients` 와 `amqp-client` 둘 다** (Kafka/Rabbit 정리 코드를 한 파일의 중첩 클래스로 갖고 있어 컴파일에 두 jar 가 모두 필요하다. 한쪽 브로커만 쓰는 SUT 라도 폴백을 쓰면 둘 다 필요하다) |

`templates/override/io/bbtg/override/ListenerIsolationConfig.java`(패키지 `io.bbtg.override`)는 테스트에 복사하지 않는다. `run-listener-tests --build-override` 가 컴파일해 `override.jar` 에 넣는다.

### 테스트 의존 검사 (생성 전, 필수, 브로커별)

위 조건부 복사표의 jar 만 검사한다. Kafka 진입점만 있으면 `kafka-clients` 만, Rabbit 진입점만 있으면 `amqp-client` 만, `isolated_instance` 가 있으면 둘 다 본다. **test classpath** 에 있는지 검사한다 (`mvn -q dependency:build-classpath -Dmdep.outputFile=…` 또는 `./gradlew dependencies --configuration testRuntimeClasspath`). compile scope 로 직접 선언돼 있거나 `spring-kafka`/`spring-rabbit` 을 통해 전이로 들어와 있으면 충족이다. 없으면 **생성을 멈추고** 필요한 항목의 다음 문구를 사용자에게 출력한다. 이 생성기는 빌드 파일을 자동으로 수정하지 않는다.

Maven:
```xml
<dependency>
  <groupId>org.apache.kafka</groupId>
  <artifactId>kafka-clients</artifactId>
  <scope>test</scope>
</dependency>
<dependency>
  <groupId>com.rabbitmq</groupId>
  <artifactId>amqp-client</artifactId>
  <scope>test</scope>
</dependency>
```
Gradle:
```groovy
testImplementation 'org.apache.kafka:kafka-clients'
testImplementation 'com.rabbitmq:amqp-client'
```
버전은 SUT 의 Boot BOM 이 관리하는 값을 쓴다. BOM 이 없으면 사용자가 정한다. 주의: `spring-kafka` 가 compile 로 전이 의존을 가져오는 프로젝트에서 `<scope>test</scope>` 로 직접 선언하면 그 전이 scope 를 test 로 덮어써 SUT 패키징이 달라질 수 있다. 안내문에 이 점을 함께 적고, 이 경우 compile scope 선언을 권한다.

### 생성 규칙

1. 클래스에 `@Tag`(저장소 규약 우선), `@Execution(CONCURRENT)`, `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)` 를 달고 격리 모드별 목적지 락(L0 표)을 단다 (LB7).
2. 메서드마다 `String tid = BatchLauncher.nextTid();`. `isolated_instance` 는 `TestSchema.create(tid)` 와 `ListenerLauncher.startIsolated(` 를 같은 try-with-resources 에 둔다.
3. **페이로드는 리터럴 문자열**에 `String.format("…%s…", tid)` 로 tid 를 넣는다(대상 `java_release` ≥ 15 이면 텍스트 블록 + `.formatted(tid)` 도 된다). `serialization.format` 이 `string` 이면 문자열 그대로, `bytes` 면 UTF-8. `serialization.type_header` 가 있으면 `send(…, headers, typeHeader)` 5-인자 오버로드를 쓴다.
4. **DLT/회신 구독은 발행 전에** `subscribe` 한다 (구독이 늦으면 메시지를 놓친다). Kafka 는 `kafka.subscribe("orders.DLT")`, Rabbit 은 `rabbit.subscribe(RabbitProbe.route(STEM, "dlq"|"reply"))`. 기본 exchange 로 나가는 Rabbit 출력은 `observe: unsupported` 라 관측 케이스를 생성하지 않는다.
5. 타임아웃·allowance 는 정수 리터럴. `startIsolated` 의 allowance 는 `recommended_allowance_seconds`.
6. 부정 단언 앞에는 awaitProcessed 를 둔다 (`terminal_topic` 은 `awaitRecord`/`ListenerEnv.awaitDb` 로 종단 관측, `poll_only` 는 `awaitDb` 긍정 단언만).
7. 그룹/목적지는 batch-map 을 읽어 쓴다: `ListenerEnv.destination(STEM)`, `ListenerEnv.group(STEM)`. 문자열을 하드코딩하지 않는다. DLT 토픽 이름만 `error_handling.dlt.topic` 값을 리터럴로 쓴다.

### 코드 패턴

**shared_correlated** (Kafka):

```java
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "listener:orders", mode = ResourceAccessMode.READ)
class OrderEventListenerOnOrderCreatedListenerBlackBoxTest {

    private static final String STEM = "order-event-listener-on-order-created";

    @Test
    void happyPath_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid)) {
            String body = String.format("{\"orderId\":\"%s-1\",\"amount\":1200.00}", tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, J8.mapOf());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
            assertEquals(1, ListenerEnv.sharedDb().count(
                    "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ? AND amount = 1200.00", tid + "-1"));
        }
    }

    @Test
    void invalidPayload_onOrderCreated() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (KafkaProbe kafka = KafkaProbe.open(tid);
             KafkaProbe.Subscription dlt = kafka.subscribe("orders.DLT")) {                    // 발행 전에 구독
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1",
                    String.format("{\"orderId\":\"%s-1\",\"amount\":-5}", tid), J8.mapOf());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));      // LB5: 부정 단언 전 장벽
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertTrue(dead.value().contains("\"amount\":-5"));
        }
    }
}
```

**RabbitMQ**: 발행은 `Route`, 장벽은 큐 이름이다. `content_type=application/json` 은 프로브가 설정한다.

```java
try (RabbitProbe rabbit = RabbitProbe.open(tid)) {
    RabbitProbe.Route in = RabbitProbe.route(STEM, "input");
    rabbit.publish(in, String.format("{\"sku\":\"%s-1\",\"qty\":3}", tid), J8.mapOf());
    rabbit.awaitProcessed(in.queue(), Duration.ofSeconds(30));
    assertEquals(3, ListenerEnv.sharedDb().count("SELECT qty FROM INVENTORY WHERE sku = ?", tid + "-1"));
}
```

**terminal_topic / poll_only**: `ListenerEnv.awaitDb(SchemaDb db, String countSql, long expected, Duration timeout, Object... args)` 는 200ms 간격으로 폴링하고, 시한 안에 `expected` 가 안 되면 `AssertionError("DB 종단 상태 미도달: sql=… expected=… last=…")` 를 던진다. 타임아웃은 리터럴이다(LB3).

```java
// terminal_topic (@RetryableTopic): 재시도가 끝나 DLT 에 도착한 뒤에야 부정 단언 (awaitProcessed 만으로는 LB5 위반)
try (KafkaProbe kafka = KafkaProbe.open(tid);
     KafkaProbe.Subscription dlt = kafka.subscribe("orders-dlt")) {                              // 발행 전에 구독
    kafka.send(ListenerEnv.destination(STEM), tid + "-1", String.format("{\"orderId\":\"%s-1\",\"amount\":-5}", tid), J8.mapOf());
    KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(60));
    assertTrue(dead.value().contains(tid + "-1"));
    assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
}
// terminal_topic 성공 경로 / poll_only (긍정 단언만, 부정 단언 금지):
ListenerEnv.awaitDb(ListenerEnv.sharedDb(), "SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", 1, Duration.ofSeconds(60), tid + "-1");
assertEquals(1, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ? AND amount = 1200.00", tid + "-1"));
```

DLT 레코드 값의 형식은 SUT 의 DLT 발행 템플릿이 정한다. 예: `@RetryableTopic` 의 DLT 는 기본 `KafkaTemplate`(JsonSerializer)으로 발행되므로 역직렬화 실패(독성) 원본 `byte[]` 가 JSON 문자열(base64)로 실린다(fixture 실측). 독성 케이스는 tid 헤더로 레코드를 찾고, 값은 실측 형식으로 단언한다.

**serialized** (기준선 차분, LB4 ②): 클래스에 `@ResourceLock(value = "listener:<목적지>", mode = ResourceAccessMode.READ_WRITE)`.

```java
long before = ListenerEnv.sharedDb().count("SELECT COALESCE(SUM(view_count),0) FROM PAGE_STATS");
KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid, "{\"day\":\"2026-10-18\"}", J8.mapOf());
kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));
long after = ListenerEnv.sharedDb().count("SELECT COALESCE(SUM(view_count),0) FROM PAGE_STATS");
assertEquals(1, after - before);
```

**isolated_instance**: 테스트마다 SUT 인스턴스와 스키마. 클래스에는 `batch:global` READ 락만 단다.

```java
String tid = BatchLauncher.nextTid();
try (TestSchema s = TestSchema.create(tid);
     ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM,
             J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(40));   // = recommended_allowance_seconds
     KafkaProbe kafka = KafkaProbe.open(tid)) {
    KafkaProbe.Sent sent = kafka.send(app.destination(), tid, "{\"day\":\"2026-10-18\"}", J8.mapOf());
    kafka.awaitProcessed(sent, app.group(), Duration.ofSeconds(30));
    assertEquals(1, s.db().count("SELECT view_count FROM PAGE_STATS WHERE day = '2026-10-18'"));
}
```

## L5: 정적 검증

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile listener \
  --batch-map .bbtg/artifacts/batch-map/order-event-listener-on-order-created.json \
  --java-file src/test/java/.../OrderEventListenerOnOrderCreatedListenerBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql \
  --internal-package com.example.order
```

| 규칙 | 내용 |
|---|---|
| LB1 | 인프로세스·SUT 결합 금지 (`@SpringBootTest`, `@EmbeddedKafka`, 리스너 `new`, SUT DTO import) |
| LB2 | 관측 단언 필수 (`Sent`/`offset` 만 단언 금지) |
| LB3 | 대상 호출 모두 `Duration.ofX(N)` 리터럴, 각 ≤ 10분 |
| LB4 | `shared_correlated` 는 발행·DB 단언 모두에 tid, `serialized` 는 기준선 변수. 공유 모드는 정적 `Db.*` 대신 `ListenerEnv.sharedDb()` |
| LB5 | 부정 단언 앞 장벽 (`offset_commit` → `awaitProcessed`, `terminal_topic` → 종단 관측, `poll_only` → 부정 단언 금지) |
| LB6 | 프로브·런처·`TestSchema` 는 try-with-resources/`finally close()` |
| LB7 | 격리 모드에 맞는 `@ResourceLock` + `batch:global` READ |
| LB8 | 로그 단언 금지 |

위반(violation)이 0이 되어 exit 0 이 될 때까지 수정·재검증한다.

## L6: 실행·커버리지·뮤테이션

`run-tests/SKILL.md` 의 **Phase 2~5 를 그대로 따르되 Phase 1 만 `run-listener-tests` 로 대체**한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-listener-tests/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-listener \
  --test-classes "OrderEventListenerOnOrderCreatedListenerBlackBoxTest" \
  --base-package com.example.order \
  --db-url "jdbc:mysql://localhost:13307/orderdb" --db-user order_user --db-password order_pass \
  --db-admin-user root --db-admin-password root_pass \
  --kafka-bootstrap localhost:19092 --rabbit-url amqp://guest:guest@localhost:5673 --rabbit-mgmt-url http://localhost:15673 \
  --wiremock-url http://localhost:9091 --batch-parallelism 2
```

- 실행 구간 기록: `KafkaProbe`/`RabbitProbe` 는 `close()` 에서 run record(`state=PROBE`, 구간 = 프로브 open~close)를 남긴다(같은 tid 의 폴백 런처·2차 호출기 기록이 있으면 덮지 않는다). 공유 모드 테스트의 동시 실행 수·`serialized` 비중첩 확인 근거다.
- 실행기가 공유 SUT 기동·준비 게이트(Kafka group `Stable` + 파티션 할당(+ `latest` 면 커밋 오프셋), Rabbit `consumers ≥ 1`)·누수 검사(컨테이너 label, run 스키마, 브로커 토픽/큐/group)·중단 시 정리를 맡는다. `--no-shared` 는 폴백 전용 실행에서만 쓴다.
- exit code 는 1차와 같다 (0 성공 / 1 테스트 실패 / 3 환경·게이트 실패 / 4 누수). **exit 4 이면 green 으로 주장하지 않는다.**
- 커버리지: `assess-coverage` 로 판정하고 미달이면 테스트를 보강한다 (목표 70%+).
- 뮤테이션: `assess-mutation run` 에 `--restart-cmd "docker compose -f docker/docker-compose.yml build listener listener-isolated"`, `--test-cmd "python3 … run-listener-tests/cli.py … --no-coverage"` 를 넘긴다.
- 1·2차 테스트와 같은 스위트에서 돌릴 때는 `--server-dir` 을 공유해 JaCoCo exec 를 머지한다.

## 한계 (이번 릴리스)

- RabbitMQ 완료 장벽은 두 경로다. `--rabbit-url` 이 compose `rabbitmq` 서비스(localhost + 게시 AMQP 포트)이면 실행기가 `-Dtest.rabbit.ctl-argv` 를 넘기고 `RabbitProbe` 가 `rabbitmqctl list_queues` 로 ready·unacked 를 큐 프로세스에서 직접 읽는다(0/0 연속 2회 = 소진, 표본당 약 0.6초). 그 밖의 브로커(외부 브로커, IDE 단독 실행)는 management 통계 휴리스틱으로 돌아가며 실행기가 경고를 낸다. management 의 `messages_unacknowledged` 는 통계 간격을 500ms 로 낮춰도 수 초 늦게 갱신되므로(실측 5초 이상) 처리 시간이 긴 리스너에서는 처리 전을 소진으로 오판할 수 있다. 같은 큐에 병렬 테스트가 계속 발행하면 소진이 늦어져 타임아웃이 날 수 있다.
- `kafka-clients`/`amqp-client` 는 test classpath 에 있어야 하며 생성기는 빌드 파일을 자동으로 수정하지 않는다.
- `completion.mode = poll_only` 진입점에서는 부정 단언을 생성하지 않는다. `@RetryableTopic` 경로는 DLT/DB 폴링으로만 관측한다.
- 폴백 인스턴스(`isolated_instance`)는 목적지가 외부화돼 있고 Boot 로더 레이아웃일 때만 쓴다. 그 밖에는 `serialized` 로 처리하며 그만큼 느리다. 컨텍스트 refresh 이후 프로그램적으로 등록·기동되는 리스너 컨테이너는 `ListenerIsolationConfig` 가 막지 못한다.
- 지원하지 않는 것: `topicPattern`/`topicPartitions`, 배치 리스너, Kafka Streams, Spring Cloud Stream 함수형, Reactor Kafka, 기본 exchange 로 나가는 Rabbit 출력의 관측.
- JMS/SQS 는 정적 탐지와 케이스 제안까지만 한다 (런타임 미검증 — 이번 릴리스는 생성하지 않음).
- 경쟁 소비자가 있는 진입점은 폴백 인스턴스를 쓸 수 없으면 테스트를 생성하지 않는다.
- 숫자 상관(`numeric_range`)은 해시 충돌 확률이 0이 아니다 (run 당 테스트 1,000개 기준 약 5×10⁻⁴).
- 메시지 순서, 브로커 장애, exactly-once 원자성은 검증하지 않는다.
- LB 규칙은 헬퍼 메서드 안의 호출을 추적하지 않는다. LB5 부정 단언 인식은 문법 패턴(`assertEquals(0, …)`/`(…, 0)`, `assertTrue(… == 0)`, `assertNull`, `assertFalse`, AssertJ `isZero`/`isEqualTo(0)`/`isEmpty`/`hasSize(0)`/`isNull`/`isFalse`)까지다 — 상수 변수(`ZERO`)와 비교, `assertTrue(x.isEmpty())` 외의 사용자 정의 술어, Hamcrest `assertThat(x, is(0))` 는 놓친다. LB4 별칭 수신자는 `sharedDb()`/`db()` 를 그대로 대입한 변수 1단계만 추적한다.
- 2차 `run-scheduled-job --build-override` 가 만든 `override.jar` 에는 `ListenerIsolationConfig` 가 없다. 두 러너를 함께 쓰면 `run-listener-tests --build-override` 를 마지막에 실행한다.
