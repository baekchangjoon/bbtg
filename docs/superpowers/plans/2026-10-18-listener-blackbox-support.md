# 메시지 수신 트리거형(`@KafkaListener` · `@RabbitListener`) 블랙박스 테스트 지원 구현 계획 (3a차)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg가 Kafka·RabbitMQ 리스너 메서드를 진입점으로 탐지하고, 실제 브로커 발행 + 완료 장벽 + tid 상관으로 공유 SUT 위에서 병렬 블랙박스 테스트를 생성·실행·검증한다. 상관할 수 없는 리스너는 폴백 인스턴스(그레이박스)나 직렬화로 처리한다.

**Architecture:** 2차(`worktree-batch-scheduled-support`, HEAD `af02cd4`)의 구조를 확장한다. 기존 구조는 `EntryPoint`·`inspect-batch`(`detect_sched.py`의 경량 Java 파서)·`run-scheduled-job`(레지스트리·누수·SIGINT)·`TestSchema`·오버라이드 jar다.
- 신설:
  - `detect_listener.py`
  - `run-listener-tests`(실행기)
  - `generate-listener-tests`(지시서 + 지원 클래스 4종 + `ListenerIsolationConfig`)
  - fixture `tests/springboot-listener`, 정적 전용 소스 `tests/validate-fixtures/listener-static`
  - E2E `tests/e2e/listener/run_e2e.py`
- 실행 모델:
  - 공유 SUT는 원래 entrypoint로 run마다 1개만 띄운다.
  - 폴백 인스턴스는 2차 `scheduled-inject`와 같은 PropertiesLauncher + `/bbtg` 구성으로 테스트마다 띄운다.

**Tech Stack:** Python 3.9+(스킬), Java 17(템플릿·fixture), Spring Boot 3.2.5, spring-kafka 3.1.4, spring-rabbit 3.1.4(Boot BOM), kafka-clients·amqp-client(Boot BOM), MyBatis, MySQL 8, `apache/kafka:3.8.0`(KRaft), `rabbitmq:3.13-management`, Docker compose v2, JUnit 5 병렬, JaCoCo 0.8.12, WireMock 3.5.4.

**Spec:** `docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md`
**요구사항명세:** `docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md` (REQ-201~274, 대상 69)

## Global Constraints

- 1·2차 산출물 불변: `tests/run_tests.py` 기존 50케이스와 기존 selftest 17스위트의 기대값은 그대로 통과한다(REQ-238·REQ-267). 착수 기준값(2026-10-18 실측, JDK17): assess-coverage 55, check-test-code 143, common_lib 109, dependency-map 46, derive-test-data 48, find-external-calls 37, generate-scheduled-tests 128(0 skip), inspect-batch 216, mutate-red-params 54, plan-tests 140, prepare-test-env 89, run-batch-job 67, run-scheduled-job 80(+1 skip), server-coverage 38, troubleshoot-failures 33, assess-mutation·scan-test-assets(수치 미출력 스위트 — exit 0) — 17스위트 전부 이 기준 이상, 실패 0.
- **최종 수치**: `tests/run_tests.py` 60/60(50 + 10), `tests/run_selftests.py` 19/19(tree-sitter 유/무 모두; 폴백에서 못 하는 판정은 SKIP 표시), `python3 -m compileall -q skills tests` 0.
- **Python 3.9 문법**: `from __future__ import annotations` 아래에서만 `list[str]` 어노테이션을 쓴다. `match`, `|` 타입 합집합은 금지한다.
- **Java 버전**: 템플릿은 Java 17이다. 오버라이드 소스는 `javac --release <SUT java.version>`으로 컴파일한다.
- **언어**: 산문·주석은 한국어, 식별자·커밋 메시지는 영어. 커밋 트레일러 2줄 필수 — 실행 세션이 제공하는 attribution 줄을 쓴다(이 세션 기준 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`, `Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU`).
- **공유 코드 위치**: 스킬 디렉터리는 하이픈 이름이라 import할 수 없으므로 공유 코드는 `skills/common_lib/`에 둔다. `run-scheduled-job`에서 옮기는 함수는 원래 이름으로 re-export해 2차 selftest가 그대로 import되게 한다.
- **템플릿 패키지**
  - 같은 패키지 지원 클래스 템플릿(`ListenerEnv`·`KafkaProbe`·`RabbitProbe`·`ListenerLauncher`)은 `package ${PACKAGE};`로 시작한다.
  - 1·2차 `BatchLauncher`·`Db`·`SchemaDb`·`TestSchema`·`MiniJson`·`WireMockStubs`를 함께 복사한다.
  - 오버라이드 소스 `ListenerIsolationConfig`는 고정 패키지 `io.bbtg.override`다. Kafka·Rabbit 클래스는 **리플렉션으로만** 참조한다.
- **compose·명명 규칙**
  - compose 서비스명 고정: `db`, `wiremock`, `kafka`, `rabbitmq`, `listener`, `listener-isolated`(+ 1·2차 서비스)
  - 컨테이너 이름: 공유는 `bbtg-<RUN_ID>-listener`, 폴백은 `bbtg-<RUN_ID>-<tid>`. 라벨 `bbtg.run=<RUN_ID>`
  - 테스트 소유 브로커 자원: 이름에 `.<tid>`(폴백 목적지·group) 또는 `bbtg-probe-<tid>`(Rabbit 프로브 큐)를 포함한다. tid는 `T<runId><nonce4><seq4>`(2차와 같음)
- **호스트 포트**: MySQL 13307, WireMock 9091, Kafka 19092, Rabbit 5673/15673.
- **sys prop 정본(부록 A)**: `test.listener.batch-map-dir`, `test.listener.shared.db-url`, `test.listener.shared.container`, `test.listener.resources`, `test.kafka.bootstrap`, `test.broker.url`, `test.rabbit.mgmt-url`, `test.rabbit.stats-interval-ms`, `test.listener.startup-allowance` + 2차 `test.schema.*`·`test.scheduled.launcher-class`.
- **비밀값 마스킹**: 출력 전에 `redact_sys_props`/`redact_text`(Python)·`BatchLauncher.redact`(Java)로 마스킹한다.
- 테스트 의존 정책: 생성기는 빌드 파일을 자동 수정하지 않는다(README 전역 정책, REQ-254c). fixture `pom.xml`은 test 의존을 미리 가진다.
- group 정식 표기: 폴백 group은 `<원래>.<tid>`(인자 `--bbtg.listener.group-suffix=.<tid>`를 그대로 이어 붙임). 컨테이너 안 Kafka CLI는 절대경로 `/opt/kafka/bin/…` + `--bootstrap-server localhost:9092`.
- **테스트 자원 정리**: 테스트가 띄운 compose 프로젝트는 모든 종료 경로에서 `down -v --remove-orphans`한다. 누수 게이트(컨테이너 label + run 범위 스키마 + 브로커 자원)가 0이 아니면 green으로 주장하지 않는다.
- **로컬 환경**: Java 단계는 JDK 17+의 `JAVA_HOME`을 앞에 붙인다(예: 이 머신은 `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH"`, 기본 java 11). tree-sitter 없는 회귀는 `python3 -m venv <dir> && <dir>/bin/python tests/run_selftests.py`(패키지 미설치 venv; 이 세션은 scratchpad `venv-notreesitter`를 재사용)로 실행한다. Maven 3.9.9. 이미지 `apache/kafka:3.8.0`·`rabbitmq:3.13-management`·`mysql:8`·`wiremock/wiremock:3.5.4`·`eclipse-temurin:17-jre`는 로컬에 있다.
- **E2E 환경**: worktree-격리 가드 때문에 Bash 명령에 변수 경로를 넣지 말고, 스크립트 파일(scratchpad)로 실행하거나 리터럴 경로를 쓴다.

## Review Focus

spec이 명시하지 않았지만 사용자가 실제로 만날 입력과 조건, 그리고 그것을 고정하는 테스트를 정리한다.

1. **`@KafkaListener(topics = {"a", "b"})` 다중 토픽** — 사용자는 두 토픽 모두 테스트 대상이라고 기대한다. 대표 목적지는 첫 토픽으로 두고 `destination.extra_topics[]`에 나머지를 기록하며, 준비 게이트는 모든 토픽의 파티션을 본다 → Task 3 selftest `REQ-201d`, Task 9 `REQ-232e`.
2. **`groupId`와 `@KafkaListener(properties = "group.id=x")`가 함께 있음** — Spring Kafka에서는 `groupId` 속성이 이긴다. 같은 우선순위를 쓴다 → Task 3 selftest `REQ-203e`.
3. **공유 SUT가 기동 직후 Flyway 마이그레이션 실패로 종료** — 사용자는 "준비 게이트 시한 초과"가 아니라 컨테이너 종료 사유를 즉시 보고 싶어 한다. 게이트 루프에서 컨테이너 State가 `exited`이면 즉시 exit 3 + exit code + 로그 tail을 낸다 → Task 9 selftest `REQ-232f`.
4. **같은 run에서 2차 스케줄 테스트와 리스너 테스트를 함께 실행** — 2차 `scheduled` 서비스는 같은 group으로 리스너도 띄우므로 공유 SUT와 경쟁 소비자가 된다. 사용자는 두 실행기를 순서대로 돌리면 된다고 기대한다. `run-scheduled-job`은 브로커가 탐지되면 `scheduled`/`scheduled-inject` 인자에 `--spring.kafka.listener.auto-startup=false --spring.rabbitmq.listener.simple.auto-startup=false --spring.rabbitmq.listener.direct.auto-startup=false`를 붙인다. 스케줄 테스트에서 리스너는 관측 대상이 아니기 때문이다 → Task 9 selftest `REQ-253c`(요구사항명세에 추가).
5. **tid가 페이로드 필드 길이 제한(예: `VARCHAR(20)`)을 넘음** — tid는 최대 19자(`T` + runId ≤10 + 8)이고 `-1` 접미사를 붙이면 21자다. 사용자는 명확한 경고를 기대한다. `inspect-batch`는 상관 필드 컬럼 길이를 DDL에서 읽어 24 미만이면 경고하고 `numeric_range` 또는 `none`으로 판정한다 → Task 4 selftest `REQ-208f`.

## 파일 구조

| 경로 | 책임 | 변경 |
|---|---|---|
| `skills/common_lib/entry_point.py` | kind `message_listener`, `load_batch_map` 분기, `listener_file_stem()` | 수정 |
| `skills/common_lib/run_resources.py` | 스키마 레지스트리·`resources.txt` 파서·run 범위 필터·누수 목록·중단 시 정리 명령 조립(2차 `run-scheduled-job`에서 이동 + 브로커 자원 확장) | 신설 |
| `skills/common_lib/spring_props.py` | `application*` + 프로필 + `--prop` 해석(우선순위·출처) | 신설 |
| `skills/inspect-batch/detect_listener.py` | 리스너 탐지·판정 | 신설 |
| `skills/inspect-batch/{cli,render}.py` | `--listener`, `--listener-isolation`, `--spring-profile`, `--prop`, `--list` 집계·렌더 | 수정 |
| `skills/prepare-test-env/cli.py` | 브로커 compose 블록, `listener`/`listener-isolated`, 스케줄 서비스 브로커 env | 수정 |
| `skills/plan-tests/cli.py` | `--entry-kind listener`, `build_listener_plan()`, `scheduledPublish` | 수정 |
| `skills/dependency-map/cli.py` | `--entry-kind listener` | 수정 |
| `skills/derive-test-data/cli.py`, `skills/scan-test-assets/cli.py` | `--entry` 리스너 매칭 | 수정 |
| `skills/check-test-code/cli.py` | `--profile listener`, `analyze_listener_rules()` LB1~LB8, SB2/SB5 확장 | 수정 |
| `skills/generate-listener-tests/SKILL.md`, `templates/{ListenerEnv,KafkaProbe,RabbitProbe,ListenerLauncher}.java`, `templates/override/io/bbtg/override/ListenerIsolationConfig.java`, `selftest.py`, `selftest_support/` | 지시서·템플릿·selftest | 신설 |
| `skills/run-listener-tests/{cli,selftest}.py`, `SKILL.md` | 실행기 | 신설 |
| `skills/run-scheduled-job/cli.py` | `common_lib.run_resources` 사용, 브로커 sys prop·리스너 자동 기동 차단 인자 | 수정 |
| `tests/springboot-listener/` | fixture(리스너 9 + 스케줄 1) | 신설 |
| `tests/validate-fixtures/listener-static/` | 정적 전용 소스 | 신설 |
| `tests/validate-fixtures/listener-valid/`, `listener-invalid/` | LB fixture | 신설 |
| `tests/run_tests.py` | fixture 등록 + 10케이스 | 수정 |
| `tests/e2e/listener/run_e2e.py`, `README.md` | E2E-L1~L19 + docs_check | 신설 |
| `commands/create.md`, `commands/run.md` | 라우팅 | 수정 |
| `examples/listener/` | 고정 산출물 | 신설(Task 11) |
| `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml` | 문서·1.4.0·주석 | 수정 |

---

### Task 0: `entry_point.py` — kind `message_listener`

**REQ-IDs:** REQ-215c

**Files:**
- Modify: `skills/common_lib/entry_point.py`
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  - `load_batch_map(path)`: `kind == "message_listener"`이면 `start_method {class, method}`에서 `StartMethod(cls, method, "listener")` 1개를 만든다.
  - `listener_file_stem(class_name: str, method: str) -> str`: `scheduled_file_stem`과 같은 kebab 규칙이다. Task 3·6이 쓴다.
  - `EntryPoint.kind` 주석에 `message_listener`를 추가한다.

- [ ] **Step 1: 실패하는 selftest** — `skills/common_lib/selftest.py`의 entry_point 체크 블록 끝에 추가:

```python
import json as _json, tempfile as _tf
from common_lib.entry_point import load_batch_map, listener_file_stem
with _tf.TemporaryDirectory() as _d:
    _p = Path(_d) / "l.json"
    _p.write_text(_json.dumps({"kind": "message_listener", "name": "com.x.OrderEventListener#onOrderCreated",
                               "source_file": "src/main/java/com/x/OrderEventListener.java",
                               "file_stem": "order-event-listener-on-order-created", "pascal_name": "OrderEventListenerOnOrderCreated",
                               "start_method": {"class": "com.x.OrderEventListener", "method": "onOrderCreated"}}), encoding="utf-8")
    _ep = load_batch_map(_p)
    check("REQ-215c: message_listener → StartMethod(role=listener) 1개",
          [(s.class_fqn, s.method_name, s.role) for s in _ep.start_methods] == [("com.x.OrderEventListener", "onOrderCreated", "listener")])
    check("REQ-215c: 저장된 file_stem/pascal_name 사용",
          _ep.file_stem() == "order-event-listener-on-order-created" and _ep.pascal_name() == "OrderEventListenerOnOrderCreated")
check("REQ-215c: listener_file_stem kebab", listener_file_stem("com.x.HTTPOrderListener", "onOrder") == "http-order-listener-on-order")
```

- [ ] **Step 2: 실패 확인** — `python3 skills/common_lib/selftest.py` → `ImportError: listener_file_stem`.
- [ ] **Step 3: 구현** — `entry_point.py`:

```python
def listener_file_stem(class_name: str, method: str) -> str:
    """@KafkaListener/@RabbitListener 진입점 file_stem: <단순 클래스명>-<메서드> 의 kebab."""
    return kebab("%s-%s" % (class_name.rsplit(".", 1)[-1], method))
```

`load_batch_map`의 `elif kind == "quartz_job":` 앞에 다음 분기를 넣는다.

```python
    elif kind == "message_listener":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "listener"))
```

`StartMethod.role` 주석에 `listener`를, `EntryPoint.kind` 주석에 `message_listener`를 추가한다.
- [ ] **Step 4: 통과 확인** — `python3 skills/common_lib/selftest.py`는 전부 PASS여야 하고, 기존 체크 수는 줄지 않아야 한다.
- [ ] **Step 5: 커밋** — `feat(common_lib): message_listener entry kind`

---

### Task 1: fixture `tests/springboot-listener` + 정적 전용 소스 + 하네스 10케이스(red)

**REQ-IDs:** REQ-201a, REQ-202a, REQ-215a (하네스 #1~#10 red 작성)

**Files:**
- Create: `tests/springboot-listener/` (아래 트리)
- Create: `tests/validate-fixtures/listener-static/src/main/java/com/example/stat/*.java`, `src/main/resources/application.yml`
- Create: `tests/validate-fixtures/listener-valid/OrderEventListenerOnOrderCreatedListenerBlackBoxTest.java`, `tests/validate-fixtures/listener-invalid/BadListenerBlackBoxTest.java`
- Modify: `tests/run_tests.py`

**Interfaces:**
- Produces: 이후 모든 task가 쓰는 fixture 경로와 아래 이름들. 패키지 `com.example.order`, artifact `order-listener-1.0.0-SNAPSHOT.jar`, DB `orderdb`, 앱 사용자 `order_user`/`order_pass`, root `root_pass`.

fixture 트리:

```
tests/springboot-listener/
  pom.xml                       # Boot 3.2.5 parent; spring-boot-starter, -jdbc, mybatis-spring-boot-starter 3.0.3, mysql-connector-j,
                                # spring-kafka, spring-boot-starter-amqp, spring-boot-starter-web(외부 호출 RestClient 용, 서버 포트는 server.port=0 대신 8080 고정),
                                # test scope: junit-jupiter, kafka-clients, amqp-client (BOM 버전)
  db/init-schema.sql            # 아래 DDL
  src/main/resources/application.yml
  src/main/resources/mapper/{OrderLedgerMapper,PaymentMapper,StatsMapper,AuditMapper,StockMapper,TallyMapper,CouponMapper,SlowMapper,OutboxMapper}.xml
  src/main/java/com/example/order/OrderListenerApplication.java   # @SpringBootApplication @EnableScheduling @MapperScan("com.example.order.mapper")
  src/main/java/com/example/order/config/KafkaErrorConfig.java     # DefaultErrorHandler(DeadLetterPublishingRecoverer, FixedBackOff(200L, 2L)) + addNotRetryableExceptions(InvalidOrderException.class)
  src/main/java/com/example/order/config/RabbitConfig.java         # Jackson2JsonMessageConverter 빈, inventory(topic) / inventory.dlx(direct) exchange, stock.dlq 큐+바인딩, retry interceptor 3회 + RejectAndDontRequeueRecoverer 를 쓰는 SimpleRabbitListenerContainerFactory "retryingFactory" — 반드시 Boot SimpleRabbitListenerContainerFactoryConfigurer.configure(factory, cf) 후 setAdviceChain(...) (Boot listener 프로퍼티 적용)
  src/main/java/com/example/order/listener/{OrderCreated,PaymentRequested,PageView,AuditEvent,StockUpdated,TallyEvent,CouponUse,SlowEvent}.java  # record DTO
  src/main/java/com/example/order/listener/{OrderEventListener,PaymentListener,StatsListener,AuditListener,InventoryListener,TallyListener,CouponListener,SlowListener,SlowRabbitListener,InvalidOrderException}.java
  src/main/java/com/example/order/schedule/OutboxPublisher.java
  src/main/java/com/example/order/mapper/*.java                    # MyBatis 인터페이스
  src/main/java/com/example/order/partner/PartnerClient.java      # RestClient → ${app.partner.base-url}/t/{tid}/approve  (tid = paymentId 의 첫 '-' 앞부분)
```

`db/init-schema.sql`(MySQL 8):

```sql
CREATE TABLE ORDER_LEDGER (order_id VARCHAR(64) PRIMARY KEY, amount DECIMAL(12,2) NOT NULL, created_at TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3));
CREATE TABLE PAYMENT (payment_id VARCHAR(64) PRIMARY KEY, status VARCHAR(16) NOT NULL, partner_ref VARCHAR(64));
CREATE TABLE PAGE_STATS (day DATE PRIMARY KEY, view_count INT NOT NULL);
CREATE TABLE AUDIT_COUNTER (id TINYINT PRIMARY KEY, total BIGINT NOT NULL);
INSERT INTO AUDIT_COUNTER VALUES (1, 0);
CREATE TABLE STOCK (sku VARCHAR(64) PRIMARY KEY, qty INT NOT NULL);
CREATE TABLE TALLY (name VARCHAR(32) PRIMARY KEY, cnt INT NOT NULL);
CREATE TABLE COUPON_USE (code VARCHAR(64) PRIMARY KEY, used_at TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3));
CREATE TABLE SLOW_MARK (id VARCHAR(64) PRIMARY KEY);
CREATE TABLE OUTBOX (id VARCHAR(64) PRIMARY KEY, payload VARCHAR(512) NOT NULL, status VARCHAR(8) NOT NULL);
```

`application.yml`(인라인 맵 `{a: b}`를 쓰지 않는다 — 기존 `prepare-test-env` yml 평탄화가 중첩 들여쓰기만 지원한다):

```yaml
spring:
  datasource:
    url: jdbc:mysql://localhost:13307/orderdb?connectionTimeZone=UTC
    username: order_user
    password: order_pass
  kafka:
    bootstrap-servers: localhost:19092
    consumer:
      key-deserializer: org.apache.kafka.common.serialization.StringDeserializer
      value-deserializer: org.springframework.kafka.support.serializer.ErrorHandlingDeserializer
      properties:
        spring.deserializer.value.delegate.class: org.springframework.kafka.support.serializer.JsonDeserializer
        spring.json.trusted.packages: "com.example.order.listener"
        spring.json.use.type.headers: false
    producer:
      value-serializer: org.springframework.kafka.support.serializer.JsonSerializer
      properties:
        spring.json.add.type.headers: false
  rabbitmq:
    host: localhost
    port: 5673
    username: guest
    password: guest
mybatis:
  mapper-locations: classpath:mapper/*.xml
app:
  kafka:
    order-topic: orders
    pageview-topic: page-views
  rabbit:
    stock-queue: stock.q
    tally-queue: tally.q
  partner:
    base-url: http://localhost:9091
  outbox:
    cron: "-"
```

리스너별 핵심(각 리스너의 `@KafkaListener`에는 리스너별 `properties = "spring.json.value.default.type=com.example.order.listener.<Dto>"`를 줘서 타입 헤더 없이 역직렬화한다):

```java
// OrderEventListener
@KafkaListener(topics = "${app.kafka.order-topic}", groupId = "order-svc",
               properties = "spring.json.value.default.type=com.example.order.listener.OrderCreated")
@Transactional
public void onOrderCreated(OrderCreated event) {
    if (event.amount() == null || event.amount().signum() < 0) throw new InvalidOrderException(event.orderId());
    mapper.upsert(event.orderId(), event.amount());          // INSERT ... ON DUPLICATE KEY UPDATE amount = amount  (멱등)
}
// PaymentListener — 하드코딩 목적지 + 외부 호출 + 회신
@KafkaListener(topics = "payments", groupId = "payment-svc",
               properties = "spring.json.value.default.type=com.example.order.listener.PaymentRequested")
@SendTo("payment-results")
public PaymentResult onPayment(PaymentRequested req) {        // record 반환 → JsonSerializer 가 JSON 객체로 직렬화(String 반환 시 이중 인용 방지)
    String ref = partner.approve(req.paymentId());              // 5xx 면 RestClientException → DefaultErrorHandler 재시도(3회) → payments.DLT
    mapper.insert(req.paymentId(), "APPROVED", ref);
    return new PaymentResult(req.paymentId(), "APPROVED", ref);
}
// StatsListener — 집계, 외부화 토픽
@KafkaListener(topics = "${app.kafka.pageview-topic}", groupId = "stats-svc", properties = "spring.json.value.default.type=com.example.order.listener.PageView")
public void onPageView(PageView v) { mapper.increment(v.day()); }   // INSERT ... ON DUPLICATE KEY UPDATE view_count = view_count + 1
// AuditListener — 집계, 하드코딩
@KafkaListener(topics = "audit", groupId = "audit-svc", properties = "spring.json.value.default.type=com.example.order.listener.AuditEvent")
public void onAudit(AuditEvent e) { mapper.add(1); }              // UPDATE AUDIT_COUNTER SET total = total + #{n} WHERE id = 1
// CouponListener — 비차단 재시도
@RetryableTopic(attempts = "2", backoff = @Backoff(delay = 200), dltTopicSuffix = "-dlt")
@KafkaListener(topics = "coupons", groupId = "coupon-svc", properties = "spring.json.value.default.type=com.example.order.listener.CouponUse")
public void onCoupon(CouponUse c) { if (c.code().startsWith("EXPIRED-")) throw new IllegalStateException("expired"); mapper.insert(c.code()); }
// SlowListener / SlowRabbitListener — diagnostic
@KafkaListener(topics = "slow", groupId = "slow-svc", properties = "spring.json.value.default.type=com.example.order.listener.SlowEvent")
public void onSlow(SlowEvent e) throws InterruptedException { Thread.sleep(3000); mapper.mark(e.id()); }
@RabbitListener(queues = "slow.q") public void onSlow(SlowEvent e) throws InterruptedException { Thread.sleep(3000); mapper.mark(e.id()); }
// InventoryListener
@RabbitListener(bindings = @QueueBinding(
        value = @Queue(value = "${app.rabbit.stock-queue}", durable = "true",
                       arguments = { @Argument(name = "x-dead-letter-exchange", value = "inventory.dlx"),
                                     @Argument(name = "x-dead-letter-routing-key", value = "stock.dead") }),
        exchange = @Exchange(value = "inventory", type = "topic"), key = "stock.updated"),
        containerFactory = "retryingFactory")
public void onStock(StockUpdated s) { if (s.qty() < 0) throw new IllegalArgumentException("qty"); mapper.upsert(s.sku(), s.qty()); }
// TallyListener — 집계, 외부화 큐(기본 exchange)
@RabbitListener(queuesToDeclare = @Queue("${app.rabbit.tally-queue}")) public void onTally(TallyEvent t) { mapper.increment(t.name()); }
// OutboxPublisher
@Scheduled(cron = "${app.outbox.cron}")
public void publishPending() {
    for (Outbox o : mapper.findNew()) { kafka.send("outbox-events", o.id(), o.payload()).join(); mapper.markSent(o.id()); }
}
```

- `PartnerClient.approve(paymentId)`는 `paymentId`의 `-` 앞부분(tid)을 경로 프리픽스로 쓴다: `POST {base}/t/{tid}/approve`. 2차와 같은 WireMock `/t/<tid>/` 격리다.
- `slow.q`는 `RabbitConfig`에서 `Queue` 빈으로 선언한다.

`tests/validate-fixtures/listener-static/`에 둘 클래스는 다음과 같다. 컴파일하지 않고 `inspect-batch` 정적 탐지만 검증한다(파일당 1개).
- `JmsLegacyListener`(`@JmsListener(destination="legacy")`), `SqsListenerX`(`@SqsListener("q")`)
- `AsyncListener`(`@Async` + `@KafkaListener(topics="a1", groupId="g-a1")`)
- `AutoCommitListener`(`@KafkaListener(topics="a2", groupId="g-a2", properties="enable.auto.commit=true")`)
- `AsyncAckListener`(`Acknowledgment ack` 파라미터 + `executor.submit(() -> ack.acknowledge())`)
- `BatchListener`(`List<String>` 파라미터)
- `PatternListener`(`topicPattern="evt.*"`)
- `StreamsConfig`(`@EnableKafkaStreams` + `@Bean KStream<String,String>`)
- `CompetingA`/`CompetingB`(같은 `topics="shared-t", groupId="g-shared"`), `RabbitCompetingA`/`RabbitCompetingB`(같은 `queues="shared.q"`)
- `MultiHandler`(클래스 수준 `@KafkaListener(topics="multi", groupId="g-multi")` + `@KafkaHandler` 2개)
- `MissingGroupListener`(`groupId="${missing.group}"`)
- `DefaultExchangeReply`(`@RabbitListener(queues="r.in") @SendTo("replyQueue")`)
- `MultiTopic`(`topics={"m1","m2"}`, `groupId="g-m"`)
- `GroupPropListener`(`groupId="g-attr"`, `properties="group.id=g-prop"`)

추가로 다음을 둔다.
- `SyncManualAck`(`ack.acknowledge()` 동기 호출 + 팩토리 `AckMode.MANUAL`)
- `TimeAck`(팩토리 `setAckMode(AckMode.TIME)`)
- `RabbitAsyncAck`(`ackMode="MANUAL"` + `executor.submit(() -> channel.basicAck(tag, false))`)
- `StreamFn`(`@Bean Consumer<String> ingest()` + yml `spring.cloud.stream.bindings.ingest-in-0.destination: x`)
- `ReactorRx`(`KafkaReceiver.create(...)`)
- `ShortColListener`(`ShortCol{String code}` → `SHORT_T(code VARCHAR(20))` insert, `db/init-schema.sql`에 DDL)
- `EarliestListener`(`properties="auto.offset.reset=earliest"`)

정적 전용 소스의 `tests/validate-fixtures/listener-static/src/main/resources/application.yml`(실행 fixture가 아님)에는 `spring.kafka.consumer.group-id: g-default`와 `spring.kafka.producer.transaction-id-prefix: tx-`를 둔다. 실행 fixture `tests/springboot-listener`의 yml에는 transaction 설정을 두지 않는다(트랜잭션 KafkaTemplate이 되면 OutboxPublisher의 비트랜잭션 send가 실패한다). PostgreSQL 분기(REQ-274)는 selftest 임시 프로젝트로 검증한다.

LB fixture:
- `listener-valid/OrderEventListenerOnOrderCreatedListenerBlackBoxTest.java`: spec §7의 두 메서드 + `duplicateDelivery_onOrderCreated`.
- `listener-invalid/BadListenerBlackBoxTest.java`: 다음 위반을 각 1개 이상 넣는다.
  - LB1: `import com.example.order.listener.OrderCreated;`
  - LB4: tid 없는 페이로드
  - LB5: 장벽 없이 `assertEquals(0, …)`
  - LB7: `listener:orders` 락 없음

하네스(`tests/run_tests.py`): 기존 `FIXTURES["springboot-scheduled"]` 블록과 같은 형식으로 `FIXTURES["springboot-listener"]`와 체크 함수 `_chk_l_*` 10개를 추가한다. 케이스와 단언은 요구사항명세 부록 A #1~#10이 정본이다. #4가 쓰는 `listener-startup.json`은 fixture에 커밋해 둔 `tests/springboot-listener/.bbtg-fixture/listener-startup.json`(`{"injection_ok": true, "isolation_ok": true, …}`)을 pre_case가 `.bbtg/artifacts/test-env/`로 복사해 쓴다.

- [ ] **Step 1**: fixture 파일 전부 작성. `cd tests/springboot-listener && mvn -q -DskipTests package`(JDK17)이 성공하는지 확인한다.
- [ ] **Step 2**: 정적 전용 소스와 LB fixture 작성.
- [ ] **Step 3**: 하네스 10케이스 추가 → `python3 tests/run_tests.py`가 기존 50 PASS + 신규 10 FAIL(`--listener` 미지원 등)인지 확인한다. 이 실패가 의도된 red다.
- [ ] **Step 4: 커밋** — `test(listener): fixture springboot-listener + static sources + harness cases (red)`

---

### Task 2: E2E 스켈레톤 `tests/e2e/listener/run_e2e.py` (red)

**REQ-IDs:** REQ-220c, REQ-222b, REQ-223c, REQ-224c, REQ-227c, REQ-228d, REQ-232d, REQ-236c, REQ-237b, REQ-253b, REQ-256, REQ-258~268 (E2E-L1~L19 작성)

**Files:**
- Create: `tests/e2e/listener/run_e2e.py`, `tests/e2e/listener/README.md`

**Interfaces:**
- Consumes: `tests/e2e/scheduled/run_e2e.py`의 공통 헬퍼(`log`, `sh`, `prepare_workspace`, `surefire_*`, `mysql`, `leaked_containers`)를 **복사**한다(모듈 간 import 금지 — 경로·상수가 다르다). 상수: `FIXTURE = REPO/"tests/springboot-listener"`, `EXAMPLES = REPO/"examples/listener"`, `COMPOSE_PROJECT = "bbtg-e2e-l-" + RUN_ID`, `DB_URL = "jdbc:mysql://localhost:13307/orderdb?connectionTimeZone=UTC"`, `KAFKA = "localhost:19092"`, `RABBIT = "amqp://guest:guest@localhost:5673"`, `RABBIT_MGMT = "http://localhost:15673"`.
- Produces: `--case E2E-Ln`(반복 가능), `--all`, `--keep`. 각 단언은 `log([REQ...], "E2E-Ln", msg, PASS|FAIL…)` 형식이다.

케이스 함수와 판정은 spec §9.3과 요구사항 색인을 따른다. 아래는 판정 근거가 되는 산출물이다.
- `run_listener_tests(ws, classes, extra)`는 `skills/run-listener-tests/cli.py`를 호출한다.
- 브로커 자원 조회
  - `kafka_topics()`: `docker compose -p <proj> exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list`
  - `kafka_groups()`: `kafka-consumer-groups.sh --list`
  - `kafka_group_members(g)`: `--describe --group g --members`의 행 수
  - `rabbit_queues()`: `curl -su guest:guest RABBIT_MGMT/api/queues`
- `run_records(ws)`는 `.bbtg/artifacts/batch-runs/<RUN_ID>/*.json`을 읽는다(시작·종료 시각, tid, 상태).
- L6의 멤버 수 불변: 별도 스레드가 1초 간격으로 `kafka_group_members("stats-svc")`를 표본으로 뜬다. 폴백 테스트 실행 중 모든 표본이 기준값(공유 SUT 1)과 같아야 한다.
- L8의 비중첩: `AuditListener` 테스트 4개의 run record `[started_at, finished_at]` 구간이 서로 겹치지 않아야 한다.
- L11: diagnostic 태그 `SlowListenerBarrierDiagnosticTest`를 10회 실행해 10/10 green이어야 한다.
- L12: 2차 S9와 같다. `Popen` 후 공유 SUT 컨테이너가 보이면 SIGINT → 종료 후 컨테이너·스키마·`.T<RUN_ID>` 토픽/group·`bbtg-probe-T<RUN_ID>` 큐가 0이어야 한다.
- L13: diagnostic `LeakTopicDiagnosticTest`(ListenerLauncher close를 우회) → exit 4 + 토픽명 출력 → 스크립트가 직접 삭제.
- L14: `inspect-batch --path tests/validate-fixtures/listener-static --list` 출력의 판정표가 요구사항 REQ-211·213·214와 일치해야 한다.
- L16: 2차 E2E `--case E2E-S1 --case E2E-S11 --case E2E-S12` 서브프로세스 + 1차 E2E `--case E2E-B8 --case docs_check` 서브프로세스(둘 다 1.4.0·60·19로 갱신된 기대값) + `run_tests` 60/60 + `run_selftests` 19/19 + compileall.
- L19: `--ready-timeout 1` → exit 3 + 출력에 미준비 group 목록 + 이후 `bbtg.run` 컨테이너·run 스키마 잔존 0. 그다음 `orders` 토픽에 메시지 1개를 미리 넣고 group `order-svc` 오프셋을 커밋(`kafka-consumer-groups --reset-offsets --to-earliest --execute`)한 상태로 시작 → exit 3 "이전 메시지 잔존".

각 실행 경로는 `finally: sh(["docker","compose","-p",COMPOSE_PROJECT,"down","-v","--remove-orphans"])`로 정리한다.

- [ ] **Step 1**: 위 구조로 `run_e2e.py`를 작성한다(케이스 L1~L19 + `docs_check`).
- [ ] **Step 2**: `python3 tests/e2e/listener/run_e2e.py --case E2E-L14`가 FAIL(red)인지 확인한다(`--listener` 미지원).
- [ ] **Step 3**: README에 실행 방법·전제·소요 시간 상한(2400초)·케이스 표를 작성한다.
- [ ] **Step 4: 커밋** — `test(listener): E2E skeleton L1-L19 (red)`

---

### Task 3: `inspect-batch --listener` (1) — 탐지: 목적지·group·설정 해석·오류 처리·회신·직렬화·route

**REQ-IDs:** REQ-201, REQ-202, REQ-203(a~f, f는 `group.auto_offset_reset`), REQ-204, REQ-205, REQ-206, REQ-207, REQ-213

**Files:**
- Create: `skills/common_lib/spring_props.py`, `skills/inspect-batch/detect_listener.py`
- Modify: `skills/inspect-batch/cli.py`
- Test: `skills/inspect-batch/selftest.py`, `skills/common_lib/selftest.py`

**Interfaces:**
- Consumes: `detect_sched`의 파서 헬퍼(`_index(src_root, parser) -> list[_Cls]`, `_Cls.methods`, `_find_annot`, `_annot_args`, `_parse_attrs`, `_attr_value`, `_load_props`)는 `cli._load("detect_sched")` 모듈 객체를 인자로 받아 쓴다. 중복 구현하지 않는다.
- Produces:
  - `spring_props.resolve(root: Path, profiles: list, cli_props: dict) -> PropSource`, `PropSource.get(key) -> (value|None, source)`, `PropSource.expand(text) -> (value|None, source, unresolved_keys)`: `${a:b}`, `#{'${a}'}` 지원. `source ∈ {"prop", "profile:<p>", "application", "default"}`.
  - `detect_listener.scan_listeners(src_root, parser, root, sched_mod, props) -> list[dict]`(`--list` 행)
  - `detect_listener.analyze_listener(name, src_root, parser, build, root, sched_mod, props, isolation=None) -> dict`(batch-map, spec §4.1 JSON). 이 task는 판정 필드(`correlation`, `completion`, `isolation`, `competing_peers`, `fanout_peers`, `parallel_safety`)를 **placeholder 없이 비워 두지 않는다** — Task 4가 채울 자리에 이 task에서 다음 기본값을 넣는다: `correlation = {"mode": "uncertain", …}`, `completion = {"mode": "offset_commit"}`, `isolation = {"mode": "serialized"}`, `competing_peers = []`, `fanout_peers = []`. Task 4는 `detect_listener.judge(entry, ctx) -> dict`로 덮어쓴다.
  - CLI: 상호배타 `--listener`, 독립 `--listener-isolation {shared_correlated,isolated_instance,serialized}`, `--spring-profile`(append), `--prop`(append, `k=v`). `--list`의 `kinds`에 `message_listener`.
  - batch-map `group.auto_offset_reset`: 리스너 `properties`의 `auto.offset.reset` > `spring.kafka.consumer.auto-offset-reset` > `"latest"`(REQ-203f). Task 9 준비 게이트가 쓴다.

탐지 규칙(정본은 spec §4.1, 구현 요점):
- **대상 어노테이션**: 메서드의 `KafkaListener`/`RabbitListener`/`JmsListener`/`SqsListener`. 클래스 수준 `KafkaListener`/`RabbitListener` + 메서드 `KafkaHandler`/`RabbitHandler`이면 메서드마다 진입점을 만들고 클래스 속성을 상속한다.
- **Kafka 속성**
  - 목적지: `topics`(문자열·배열; 첫 원소가 대표, 나머지는 `destination.extra_topics`), `topicPattern`/`topicPartitions` → `generation: unsupported`.
  - group: `groupId`, `id`, `idIsGroup`(기본 true), `properties` 배열의 `group.id=`. 우선순위는 `groupId` > (`idIsGroup` && `id`) > `properties` `group.id` > `spring.kafka.consumer.group-id`. 출처는 `source: groupId|id|properties|consumer-group-id`.
  - 기타: `containerFactory`, `concurrency`, `autoStartup`.
- **Rabbit 속성**
  - 큐 지정: `queues`, `queuesToDeclare`(`@Queue("…")`), `bindings` = `@QueueBinding(value=@Queue(value, arguments=@Argument…), exchange=@Exchange(value, type), key)`.
  - routes: `input`은 바인딩이 있으면 그 exchange·key, 없으면 `{exchange:"", routing_key:<queue>}`. `dlq`는 queue arguments의 `x-dead-letter-exchange`/`x-dead-letter-routing-key`와, `@Bean Queue`/`QueueBuilder…deadLetterExchange()`, `Binding`/`BindingBuilder.bind(q).to(ex).with(key)` 빈을 클래스 스캔해 대응 큐를 찾는다. `reply`는 `@SendTo` 값(`exchange/routingKey` 형식이면 분해, 아니면 기본 exchange → `observe: unsupported`).
  - 컨테이너 팩토리 이름 → 해당 `@Bean` 메서드 본문에서 `RetryInterceptorBuilder`·`maxAttempts(n)`·`recoverer(new X())`·`setAcknowledgeMode(AcknowledgeMode.Y)`를 찾는다. `spring.rabbitmq.listener.simple.retry.*` 프로퍼티도 본다.
- **Kafka 오류 처리**: `@Bean` 중 `DefaultErrorHandler` 생성식의 `new DeadLetterPublishingRecoverer(template)`(인자가 1개면 `dlt.topic = <topic>.DLT`, 람다 인자면 `unknown`), `new FixedBackOff(interval, maxAttempts)`(`max_attempts = maxAttempts + 1`), `addNotRetryableExceptions(X.class…)`. `@RetryableTopic(attempts, backoff=@Backoff(delay), dltTopicSuffix, retryTopicSuffix)` → `error_handling.retryable_topic`, `dlt.topic = <topic><dltTopicSuffix or "-dlt">`.
- **회신**: 메서드 `@SendTo(value)`.
- **직렬화**: 프로퍼티 `spring.kafka.consumer.value-deserializer`(FQN 끝 이름으로 판정), `spring.deserializer.value.delegate.class`, `@KafkaListener(properties)`의 `spring.json.value.default.type`, `spring.json.use.type.headers`. JSON + 기본 타입 없음 + type headers 사용 → `type_header = <페이로드 파라미터 타입 FQN>`. Rabbit은 `Jackson2JsonMessageConverter` 빈이 있으면 json, 아니면 `string`.
- **페이로드 타입**: `@Header`·`Acknowledgment`·`Channel`·`Message`(Rabbit `Message`는 String 취급)를 뺀 첫 파라미터. `ConsumerRecord<K,V>`면 V, `Message<T>`면 T. 타입의 소스 클래스를 찾아 record 컴포넌트나 필드를 `payload.fields`로 기록한다.
- **JMS/SQS**: `broker = "jms"|"sqs"`, `destination.name`, `runtime_verified: false`, `generation: "unsupported"`, 사유 "런타임 미검증 — 이번 릴리스는 정적 탐지만".
- **batch-map 이름 규칙**: `name = "<FQN>#<method>"`, `file_stem = listener_file_stem(cls, method)`, `pascal_name`은 `detect_sched._pascal(stem)`.

- [ ] **Step 1: 실패하는 selftest** — `skills/common_lib/selftest.py`에 `REQ-204a~c` 체크를 추가한다. 임시 디렉터리에 `application.yml`·`application-dev.yml`을 만들어 각 기대값을 단언한다. `skills/inspect-batch/selftest.py`에는 아래 체크를 추가한다.
  - 임시 소스 트리 기반: `REQ-203f`(우선순위 3건: 리스너 `properties`의 `auto.offset.reset` > `spring.kafka.consumer.auto-offset-reset` > 기본 `latest`), `REQ-206a`(fixture Payment `reply.destination == "payment-results"`), `REQ-201b`·`REQ-201c`·`REQ-201d`(다중 토픽 `extra_topics == ["m2"]`), `REQ-202b`~`REQ-202d`, `REQ-203a`~`REQ-203e`(`groupId`가 `properties group.id`보다 우선), `REQ-204d`(argparse exit 2), `REQ-205a`~`REQ-205c`, `REQ-207a`~`REQ-207d`, `REQ-213a`
  - 정적 소스 디렉터리 `tests/validate-fixtures/listener-static`과 fixture `tests/springboot-listener`를 직접 대상으로 하는 체크
- [ ] **Step 2: 실패 확인** — `python3 skills/inspect-batch/selftest.py` → 신규 FAIL.
- [ ] **Step 3: `spring_props.py` 구현** — yml은 기존 `prepare-test-env`의 단순 yml 평탄화 로직을 재사용하지 않고(`setdefault` 우선순위 문제) 새로 작성한다. 들여쓰기 기반 키 경로 평탄화 + 인라인 `{a: b}` 맵 + `"…"` 따옴표 제거. 리스트는 `key[0]` 형식으로 둔다.
- [ ] **Step 4: `detect_listener.py` 탐지부 + CLI 연결 구현.**
- [ ] **Step 5: 통과 확인** — inspect-batch·common_lib selftest 전부 PASS, 하네스 `#1 #2 #3 #5`는 탐지 필드 기준 PASS(#2의 `correlation`/`isolation` 단언은 Task 4 전까지 FAIL이어도 된다 — ledger에 기록), 기존 50케이스 PASS.
- [ ] **Step 6: 커밋** — `feat(inspect-batch): detect Kafka/Rabbit/JMS/SQS listeners (destinations, groups, routes, error handling)`

---

### Task 4: `inspect-batch --listener` (2) — 판정: 상관·완료·격리·경쟁 소비자·미지원·`--list`

**REQ-IDs:** REQ-208(a~d, f), REQ-209(a~i), REQ-210(a~g), REQ-211, REQ-212, REQ-214(a~b), REQ-215a, REQ-215b, REQ-215d, REQ-216, REQ-274a

**Files:**
- Modify: `skills/inspect-batch/detect_listener.py`, `skills/inspect-batch/render.py`, `skills/inspect-batch/cli.py`
- Test: `skills/inspect-batch/selftest.py`

**Interfaces:**
- Consumes: Task 3의 `analyze_listener`/`scan_listeners`. 2차 `detect_sched._method_tables(cls, method, classes, src_root)`(테이블 접근 수집)와 `_sql_access`를 재사용한다.
- Produces(batch-map 필드 추가, Task 6·9가 소비):
  - `validation_branch: bool`: 시작 메서드 본문에 `throw` 또는 조건부 조기 `return`이 있음
  - `idempotent: bool`: `ON DUPLICATE KEY`·`INSERT IGNORE`·`existsBy…`·`FOR UPDATE`·`MERGE`
  - `external_calls: list[str]`: 본문 1단계의 `RestClient`/`RestTemplate`/`WebClient`/`*Client` 필드 호출 → 필드 이름에서 `Client` 접미사를 뗀 kebab, 예 `["partner"]`
  - `shared_overrides: list[str]`: 동거 작업 무력화 인자, 예 `["--app.outbox.cron=-", "--spring.batch.job.enabled=false"]`
- Rabbit 바인딩 규칙: `@QueueBinding` 기반 Rabbit 리스너는 `isolated_instance` 후보가 아니다. 폴백 인스턴스가 `<q>.<tid>`를 공유 exchange에 같은 routing key로 바인딩하면, 공유 테스트의 발행까지 받아 정확한 집계 단언이 깨진다. 상관 `none`이면 `serialized`로 가고 사유를 기록한다.
- Produces: `judge(entry: dict, ctx: dict) -> dict`. `ctx`는 `{"classes", "src_root", "root", "all_listeners", "startup": <listener-startup.json|None>, "ddl_columns": {table: {col: type}}, "forced": <--listener-isolation 값|None>}`이다. 결과 필드는 spec §4.1 JSON과 같다. `render.to_markdown`은 리스너 섹션(목적지·group·격리·완료·상관·경고)을 출력한다.

판정 알고리즘:

```python
def _correlation(entry, ctx):
    fields = entry["payload"]["fields"]                       # [{"name","java_type"}]
    flows = _field_flows(entry, ctx)                          # {field: [(table, column, access)]} — 시작 메서드 + 호출 트리 1단계의 mapper 인자 추적
    str_c = [f for f in fields if f["java_type"] in ("String", "UUID")]
    num_c = [f for f in fields if f["java_type"] in ("Long", "long")]
    def score(f):
        s = 1 + (2 if re.search(r"(?i)(id|no|key|code|sku|ref)$", f["name"]) else 0)
        return s + (3 if flows.get(f["name"]) else 0)
    aggregate = _is_aggregate_only(entry, ctx)               # 모든 쓰기 SQL 이 UPDATE … SET c = c ± … 이고 WHERE 키가 상관 후보 흐름이 아님
    if aggregate: return {"mode": "none", "reason": "집계형 — 단언 범위 한정 불가", …}
    for f in sorted(str_c, key=score, reverse=True):
        if flows.get(f["name"]):
            width = _column_width(flows[f["name"]], ctx["ddl_columns"])   # VARCHAR(n) 의 n, 모르면 None
            if width is not None and width < 24:
                warn("상관 필드 %s 컬럼 폭 %d < 24 — tid 접미사 포함 불가" % (f["name"], width)); continue
            return {"mode": "payload_field", "field": f["name"], …}
    for f in num_c:
        if flows.get(f["name"]) and _column_type(flows[f["name"]], ctx["ddl_columns"]) in ("BIGINT", None):
            return {"mode": "numeric_range", "field": f["name"], …}
    return {"mode": "uncertain" if (str_c or num_c) else "none", …}
```

- 완료 모드는 spec §2.2 표 순서대로 판정한다. 판정 순서: `retryable_topic` → `@Async` 또는 `Acknowledgment`가 람다·다른 호출 인자로 전달됨 → `enable.auto.commit=true`(리스너 `properties`, `spring.kafka.consumer.enable-auto-commit`, 팩토리 본문 `ENABLE_AUTO_COMMIT_CONFIG, true`) → `AckMode.TIME|COUNT|COUNT_TIME`(+`extra_timeout_ms = ackTime 리터럴 or 5000`) → Rabbit `AcknowledgeMode.NONE` → 기본 `offset_commit`이다. `ContainerProperties.AssignmentCommitOption.NEVER` 탐지 시 경고를 낸다.
- 격리 모드는 spec §3.1 표를 따른다. `startup = ctx["startup"]`이 없으면 `injection.supported = "unknown"`이다. 강제 값은 다음 규칙으로 처리한다.
  - `serialized` 강제는 그대로 받아들인다.
  - `isolated_instance` 강제는 조건 불충족 시 경고와 함께 유지한다.
  - `shared_correlated` 강제를 상관 `none` 진입점에 주면 경고와 함께 유지한다.
- PostgreSQL(`spring.datasource.url`이 `jdbc:postgresql:`)에서는 `isolation.run_schema = false`이고 `isolated_instance`를 쓸 수 없다.
- 경쟁 소비자는 다음 둘 중 하나에 해당하는 다른 진입점이다. 같은 클래스 수준 리스너의 `KafkaHandler` 형제는 제외한다.
  - Kafka: `(broker, 해석된 토픽 집합 ∩ ≠ ∅, group 동일)`
  - Rabbit: `(broker, 입력 큐 동일)`
- fanout은 Kafka에서 토픽은 겹치고 group이 다른 경우다.
- 미지원 판정(`generation = "unsupported"`): 배치 리스너(`List<`/`ConsumerRecords<` 파라미터 또는 팩토리 `setBatchListener(true)`), `topicPattern`/`topicPartitions`, Kafka Streams(`@EnableKafkaStreams` → 별도 `--list` 행 `kind: message_listener, broker: kafka-streams`), JMS/SQS, 미해석 group·목적지·Rabbit 입력 route, 폴백 불가 경쟁 소비자.
- `parallel_safety.verdict`는 REQ-216b 매핑을 따른다. `tables`는 `_method_tables` 결과다.
- 동거 작업(`coexisting`)은 같은 앱의 다른 리스너, 2차 `scan_scheduled` 결과(외부화 cron이면 `--<prop>=-` 무력화 인자를 `shared_overrides[]`에 추가), Batch Job(`--spring.batch.job.enabled=false`)이다.

- [ ] **Step 1: 실패하는 selftest** — `REQ-208a~d,f`, `REQ-209a~i`, `REQ-210a~g`(f는 요구사항 강제 표 전 칸), `REQ-211a~c`, `REQ-212a`, `REQ-214a/b`(Cloud Stream·Reactor `unsupported`, `transaction-id-prefix` 경고), `REQ-215a/b/d`, `REQ-216a/b`, `REQ-274a`(PostgreSQL 임시 프로젝트). `REQ-208f`는 Review Focus 5(`ShortColListener` → 경고 + `none`). batch-map 산출 필드 `validation_branch`·`idempotent`·`external_calls`·`shared_overrides`도 이 task가 채운다(Task 6·9 소비) — fixture `OrderEventListener`(`validation_branch=true`, `idempotent=true`), `PaymentListener`(`external_calls=["partner"]`)로 단언.
- [ ] **Step 2: 실패 확인.**
- [ ] **Step 3: 구현.**
- [ ] **Step 4: 통과 확인** — `python3 tests/e2e/listener/run_e2e.py --case E2E-L14` PASS(정적 — 이 시점부터 green이어야 함), inspect-batch selftest 전부 PASS, 하네스 #1~#6 PASS(#6의 dependency-map 부분은 Task 6 전까지 FAIL 가능), 기존 50 PASS, tree-sitter 없는 venv에서도 PASS.
- [ ] **Step 5: 커밋** — `feat(inspect-batch): listener correlation/completion/isolation judgement and --list`

---

### Task 5: `prepare-test-env` — 브로커 compose 블록·리스너 서비스·스케줄 서비스 브로커 env

**REQ-IDs:** REQ-217, REQ-218

**Files:**
- Modify: `skills/prepare-test-env/cli.py`, `skills/prepare-test-env/SKILL.md`
- Test: `skills/prepare-test-env/selftest.py`

**Interfaces:**
- Consumes: 기존 `detect_brokers()`(D7), 2차 `detect_scheduling()`과 `scheduled` 레시피 생성 코드.
- Produces: 산출 JSON에 다음을 추가한다.
  - `brokers[].app_config_keys[]`(기존 `app_config_key`는 유지)
  - `listener: {"present": bool, "brokers": ["kafka","rabbitmq"], "launcher_class": <2차 값>}`
  - `compose_recipe.services`에 `kafka`/`rabbitmq`/`listener`/`listener-isolated` YAML 텍스트 블록(spec §4.5 그대로 + `--kafka-host-port` 등 치환)
  - 2차 `scheduled`/`scheduled-inject` 블록의 브로커 env·`depends_on` 추가
  - 새 CLI 인자: `--kafka-host-port`(19092), `--rabbit-host-port`(5673), `--rabbit-mgmt-host-port`(15673)

- [ ] **Step 1: 실패하는 selftest** — `REQ-217a~c`, `REQ-218a~d`. 임시 프로젝트 3종(Kafka만, Rabbit만, 둘 다 + `@Scheduled`)을 만들어 compose 텍스트에서 이미지 태그, 리스너 주소, stats interval, 포트 치환, `depends_on`, `SPRING_RABBITMQ_ADDRESSES` 분기를 단언한다. YAML 인용은 2차 `_yaml_str`를 쓴다.
- [ ] **Step 2: 실패 확인.**
- [ ] **Step 3: 구현** — 블록 텍스트는 spec §4.5를 문자 그대로 템플릿 상수로 둔다. `listener-isolated` entrypoint는 2차 `scheduled-inject`의 `launcher_class` 치환을 재사용한다.
- [ ] **Step 4: 통과 확인** — prepare-test-env selftest 전부, 하네스 #7, 기존 케이스.
- [ ] **Step 5: 커밋** — `feat(prepare-test-env): Kafka/RabbitMQ compose services and listener recipes`

---

### Task 6: 계획·분석 스킬 kind 분기 — `plan-tests`, `dependency-map`, `derive-test-data`, `scan-test-assets` + `scheduledPublish`

**REQ-IDs:** REQ-248, REQ-249, REQ-250, REQ-251, REQ-252a, REQ-252d, REQ-212a(plan 부분), REQ-213b

**Files:**
- Modify: `skills/plan-tests/cli.py`, `skills/dependency-map/cli.py`, `skills/derive-test-data/cli.py`, `skills/scan-test-assets/cli.py`, 각 `SKILL.md`
- Test: 각 `selftest.py`

**Interfaces:**
- Consumes: Task 3·4 batch-map. 2차 `build_scheduled_plan(bm)`. `find-external-calls` 산출물의 `event_publish` 항목(`{"pattern": "event_publish", "callee": "KafkaTemplate.send", "event_channel": "<첫 인자>"}`).
- Produces:
  - `plan-tests --entry-kind listener --batch-map <f>` → `build_listener_plan(bm) -> (plan: dict, notes: list)`. 케이스 이름 규칙은 spec §4.6이다.
  - 각 케이스: `{"name", "kind", "expect": [...], "observe": ["db"|"dlt"|"reply"|"wiremock"], "barrier": "offset_commit|terminal_topic|poll_only", "isolation": <mode>, "generation": "supported|unsupported"}`
  - `build_scheduled_plan`에 `--external-calls <f>` 인자를 추가한다. `event_publish`의 `KafkaTemplate`이면 `scheduledPublish_<method>`를, `RabbitTemplate`이면 note "관측 미지원 — DB 단언만"을 만든다.
  - `dependency-map --entry-kind listener`는 시작 메서드 1개짜리 Runner 경로를 재사용한다(`--entry-kind` choices에 추가).
  - `derive-test-data --entry "listener <FQN#method>"`, `scan-test-assets --entry` 같은 형식. 상관 필드 값 규칙 `"${TID}-<n>"`(numeric은 `ListenerEnv.numericId(tid, n)` 사용 지시).

케이스 생성 조건(코드로 옮길 표, spec §4.6):

```python
def build_listener_plan(bm):
    cases, notes = [], []
    gen = bm.get("generation", "supported")
    m = bm["start_method"]["method"]
    eh, comp, iso = bm.get("error_handling") or {}, bm["completion"]["mode"], bm["isolation"]["mode"]
    add = lambda name, **kw: cases.append(dict(name=name, barrier=comp, isolation=iso, generation=gen, **kw))
    if iso == "isolated_instance": add("isolatedHappyPath_" + m, expect=["db_exact"], observe=["db"])
    elif iso == "serialized": add("serializedDelta_" + m, expect=["db_delta"], observe=["db"])
    else: add("happyPath_" + m, expect=["db_row_tid"], observe=["db"])
    if bm.get("validation_branch") and comp != "poll_only":
        add("invalidPayload_" + m, expect=["db_unchanged"] + (["dlt_tid"] if (eh.get("dlt") or {}).get("topic") or (bm.get("rabbit") or {}).get("routes", {}).get("dlq") else []),
            observe=["db", "dlt"])
    fmt = (bm.get("serialization") or {})
    if bm["broker"] == "kafka" and (fmt.get("error_handling_deserializer") or fmt.get("format") in ("string", "bytes")) and comp != "poll_only":
        add("poisonMessage_" + m, expect=["db_unchanged", "dlt_tid"], observe=["db", "dlt"])
    elif bm["broker"] == "kafka" and fmt.get("format") == "json":
        notes.append("poisonMessage_%s 미생성: ErrorHandlingDeserializer 없음 — 독성 메시지가 공유 SUT 컨슈머를 무한 재시도에 빠뜨릴 수 있음" % m)
    for ext in bm.get("external_calls") or []:
        if (eh.get("dlt") or {}).get("topic"):
            add("retryThenDlt_%s_%s" % (m, ext), expect=["dlt_tid", "wiremock_count=max_attempts"], observe=["dlt", "wiremock"])
        if (eh.get("backoff") or {}).get("max_attempts", 1) >= 2:
            add("retryRecovers_%s_%s" % (m, ext), expect=["db_row_tid", "wiremock_count=2"], observe=["db", "wiremock"])
    if (bm.get("reply") or {}).get("destination") and (bm.get("reply") or {}).get("observe") != "unsupported":
        add("reply_" + m, expect=["reply_payload_tid"], observe=["reply"])
    if bm.get("idempotent") and comp != "poll_only":
        add("duplicateDelivery_" + m, expect=["db_single_row"], observe=["db"])
    if bm.get("fanout_peers"):
        add("fanout_" + m, expect=["db_row_tid", "peer_effect"], observe=["db"])
    return {"entry": bm["name"], "cases": cases}, notes
```

`validation_branch`·`idempotent`·`external_calls`·`shared_overrides`는 Task 4 Produces에 정의된 batch-map 필드다.

- [ ] **Step 1: 실패하는 selftest** — plan-tests `REQ-248a~d`(fixture batch-map을 Task 4 CLI로 생성해 사용), `REQ-249a`, `REQ-252a`(OutboxPublisher + `event_publish` Kafka), `REQ-252d`(Rabbit → note), `REQ-212a`(plan 부분), `REQ-213b`(JMS batch-map → 모든 케이스 `generation == "unsupported"`); dependency-map `REQ-250a`; derive/scan `REQ-251a/b`.
- [ ] **Step 2: 실패 확인.**
- [ ] **Step 3: 구현.**
- [ ] **Step 4: 통과 확인** — 각 selftest, 하네스 #6·#8, 기존 케이스.
- [ ] **Step 5: 커밋** — `feat(plan-tests,dependency-map,derive-test-data,scan-test-assets): listener entry kind + scheduledPublish`

---

### Task 7: `check-test-code --profile listener` LB1~LB8 + SB2/SB5 확장

**REQ-IDs:** REQ-240, REQ-241, REQ-242, REQ-243, REQ-244, REQ-245, REQ-246, REQ-247, REQ-252b, REQ-252c

**Files:**
- Modify: `skills/check-test-code/cli.py`, `skills/check-test-code/SKILL.md`
- Test: `skills/check-test-code/selftest.py`

**Interfaces:**
- Consumes: 2차 `analyze_scheduled_rules(java_code, masked, methods, batch_map)`의 메서드 분할·마스킹 유틸(같은 파일 내부 함수), batch-map 필드 `isolation.mode`, `completion.mode`, `destination.name`.
- Produces: `analyze_listener_rules(java_code, masked, methods, batch_map) -> (violations: list[str], warnings: list[str])`. 각 메시지는 `LBn: …`로 시작한다. `--profile` choices에 `listener`를 추가한다. `validate_java_file`의 profile 분기에 연결한다(`is_http = profile not in ("batch", "scheduled", "listener")`).

규칙 구현 요점(spec §4.4가 정본):
- **LB1**: 어노테이션·import 정규식. `--base-package`는 기존 `--internal-package` 인자를 재사용한다. import가 `<internal>.` 접두이고 테스트 자신의 패키지가 아니면 위반이다.
- **LB2**: `assert\w*\(` 인자 텍스트에 `db()`, `sharedDb()`, `Db.`, 프로브 수신 변수(같은 메서드에서 `awaitRecord(`/`awaitMessage(`/`recordsWithTid(`/`messagesWithTid(` 결과를 받은 변수명)가 하나도 없는 메서드는 위반이다.
- **LB3**: 대상 호출 인자의 `Duration.of(Seconds|Minutes|Millis)\((\d+)\)` 리터럴이 없거나 600초를 넘으면 위반이다.
- **LB4**: `shared_correlated`
  - (a) `.send(`/`.publish(` 인자 또는 그 인자 변수의 정의 줄에 `tid`가 있어야 한다.
  - (b) DB 단언 SQL 호출(`count(`/`string(`/`decimal(`)의 인자에 `tid`가 있어야 한다.

  `serialized`는 `before` 류 기준선 변수(`= .*count\(` 대입 후 `assert…(.* - before|before \+`)가 있어야 한다.
- **LB5**: 부정 단언 패턴은 `assertEquals\(0,`, `assertFalse`, `isEmpty\(\)`, `assertEquals\((\w+Before|before)`이다. 그 앞 오프셋에 모드별 장벽 토큰이 있는지 본다.
- **LB6**: 2차 SB4/SB5의 try-with-resources 판정 함수를 재사용한다.
- **LB7**: 클래스 선언 위 `@ResourceLock` 목록(2차 SB7 파서 재사용)이 모드별 요구를 만족해야 한다.
- **LB8**: 2차 SB6 재사용.
- **SB2 확장**: 프로브 수신 변수도 관측으로 인정하되, DB 관측 1개 이상은 계속 요구한다.
- **SB5 확장**: setup 토큰에 `.subscribe(`를 추가한다.

- [ ] **Step 1: 실패하는 selftest** — 규칙별 valid/invalid Java 스니펫으로 `REQ-240a/b … REQ-247a`, `REQ-252b/c`를 단언한다. `REQ-244b`는 `terminal_topic` batch-map + `awaitProcessed`만 있는 부정 단언이 위반인지 본다.
- [ ] **Step 2: 실패 확인.**
- [ ] **Step 3: 구현.**
- [ ] **Step 4: 통과 확인** — check-test-code selftest 전부, 하네스 #9·#10, 2차 scheduled valid/invalid 하네스 케이스 불변.
- [ ] **Step 5: 커밋** — `feat(check-test-code): listener profile LB1-LB8, scheduled SB2/SB5 probe support`

---

### Task 8: 지원 클래스 템플릿 4종 + `ListenerIsolationConfig` + `generate-listener-tests` selftest

**REQ-IDs:** REQ-219a, REQ-219c, REQ-220a, REQ-220b, REQ-221a, REQ-221c, REQ-221d(순수 함수), REQ-222a, REQ-222c, REQ-223a, REQ-223b, REQ-223d, REQ-224a(순수 함수), REQ-224b, REQ-225(a~d), REQ-226(a~e), REQ-227a, REQ-227b, REQ-227d, REQ-228a~c, REQ-229a, REQ-229c

**Files:**
- Create: `skills/generate-listener-tests/templates/{ListenerEnv,KafkaProbe,RabbitProbe,ListenerLauncher}.java`
- Create: `skills/generate-listener-tests/templates/override/io/bbtg/override/ListenerIsolationConfig.java`
- Create: `skills/generate-listener-tests/selftest.py`, `skills/generate-listener-tests/selftest_support/`(최소 Spring 컨텍스트 하네스 Java + `fetch_deps.py`)
- Test: 위 selftest

**Interfaces:**
- Consumes: 2차 템플릿 `BatchLauncher`(`nextTid`, `redact`, run record 기록 `BatchLauncher.writeRunRecord(Map)`이 없으면 2차 `ScheduledLauncher`의 기록 코드 경로를 그대로 복사), `TestSchema`, `SchemaDb`, `MiniJson`(batch-map 파싱).
- Produces: 아래 공개 API. 지시서(Task 10)와 E2E 고정 산출물(Task 11)이 이 시그니처를 그대로 쓴다.

```java
final class ListenerEnv {
    static Map<String, Object> entry(String entryStem) throws IOException;
    static String group(String entryStem) throws IOException;
    static String destination(String entryStem) throws IOException;
    static RabbitProbe.Route route(String entryStem, String which) throws IOException;   // "input" | "dlq" | "reply"
    static SchemaDb sharedDb();
    static long numericId(String tid, int n);
    static String kafkaBootstrap(); static String rabbitUri(); static String rabbitMgmtUri();
    static long rabbitStatsIntervalMs();
    static String sharedContainerState();   // test.listener.shared.container 가 있으면 docker inspect State("Status ExitCode OOMKilled"), 없으면 "-"
}
final class KafkaProbe implements AutoCloseable {
    record Sent(String topic, int partition, long offset) {}
    record Rec(String key, String value, Map<String, String> headers, long offset) {}
    static KafkaProbe open(String tid);
    static String timeoutMessage(Sent s, long committed, String group, String state, int members, String containerState);   // 순수 함수
    static String missMessage(String topic, String filter, int seen);                                                       // 순수 함수
    static boolean hasTid(Rec r, String tid);                                                                               // 순수 함수
    Sent send(String topic, String key, String value, Map<String, String> headers);
    void awaitProcessed(Sent sent, String group, Duration timeout);
    Subscription subscribe(String topic);
    final class Subscription implements AutoCloseable {
        Rec awaitRecord(Predicate<Rec> filter, Duration timeout);
        List<Rec> recordsWithTid(Duration quiet);
        void close();
    }
    void close();
}
final class RabbitProbe implements AutoCloseable {
    record Route(String vhost, String exchange, String exchangeType, String routingKey, String queue, Map<String, Object> bindingArguments) {}
    record Msg(String body, Map<String, String> headers) {}
    static RabbitProbe open(String tid);
    void publish(Route route, String body, Map<String, String> headers);
    void awaitProcessed(String queue, Duration timeout);
    Subscription subscribe(Route route);
    final class Subscription implements AutoCloseable { Msg awaitMessage(Predicate<Msg> f, Duration t); List<Msg> messagesWithTid(Duration quiet); void close(); }
    void close();
    static boolean drained(List<long[]> samples, long t0, long statsIntervalMs);   // 순수 함수: samples[i] = {clientTimeMs, ready, unacked}
    static Map<String, Object> bindingFor(Route r);                                 // 순수 함수: 임시 큐 바인딩 인자(routing key·headers x-match 포함)
}
final class ListenerLauncher implements AutoCloseable {
    static ListenerLauncher startIsolated(String tid, String entryStem, List<String> extraArgs, Duration startupAllowance) throws IOException, InterruptedException;
    String destination(); String group();
    static void awaitReady(java.io.BufferedReader log, Duration allowance);                   // 순수 함수(REQ-226d): READY → 반환, ListenerNotFound → AssertionError("폴백 대상 미매칭…"), 시한 → AssertionError("폴백 인스턴스 미준비…")
    static void registry(String line);                                                        // REQ-226e: test.listener.resources 파일에 ReentrantLock + FileChannel.lock append (경로 인자형 registry(Path, String) 은 selftest 전용 package-private 오버로드)
    void stop(); void close();
    public static void main(String[] a);   // --dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…>
}
```

핵심 구현(그대로 옮긴다):

```java
// KafkaProbe.awaitProcessed — spec §2.2
void awaitProcessed(Sent sent, String group, Duration timeout) {
    TopicPartition tp = new TopicPartition(sent.topic(), sent.partition());
    long deadline = System.nanoTime() + timeout.toNanos();
    long committed = -1;
    while (System.nanoTime() < deadline) {
        Map<TopicPartition, OffsetAndMetadata> offs = admin.listConsumerGroupOffsets(group)
                .partitionsToOffsetAndMetadata().get(5, TimeUnit.SECONDS);
        OffsetAndMetadata om = offs.get(tp);
        committed = om == null ? -1 : om.offset();
        if (committed >= sent.offset() + 1) return;
        Thread.sleep(200);
    }
    ConsumerGroupDescription d = admin.describeConsumerGroups(List.of(group)).all().get(5, TimeUnit.SECONDS).get(group);
    throw new AssertionError(timeoutMessage(sent, committed, group, String.valueOf(d.state()), d.members().size(),
            ListenerEnv.sharedContainerState()));               // REQ-220b: 공유 SUT 컨테이너 State 포함
}
// 위 메서드는 ExecutionException/InterruptedException/TimeoutException 을 AssertionError 로 감싸는 private 래퍼 안에서 호출한다
// (공개 시그니처는 checked 예외를 선언하지 않는다 — Interfaces 블록과 같다). "그대로 옮긴다" 코드의 정합성 게이트는 selftest (a) 컴파일이다.

// KafkaProbe.subscribe — endOffsets 즉시 확정 (seekToEnd 금지, REQ-221a)
Subscription subscribe(String topic) {
    ensureTopic(topic);                                                       // createTopics, TopicExistsException 무시
    KafkaConsumer<String, String> c = new KafkaConsumer<>(consumerProps());   // group.id 없음, enable.auto.commit=false
    List<TopicPartition> parts = c.partitionsFor(topic, Duration.ofSeconds(10)).stream()
            .map(p -> new TopicPartition(topic, p.partition())).toList();
    c.assign(parts);
    Map<TopicPartition, Long> end = c.endOffsets(parts, Duration.ofSeconds(10));
    end.forEach(c::seek);
    return new Subscription(c, end);
}

// RabbitProbe.publish — mandatory + confirm (REQ-222a). amqp-client 5.x: addReturnListener(ReturnCallback) 오버로드가 ReturnListener 를 돌려준다.
void publish(Route r, String body, Map<String, String> headers) {
    AtomicReference<String> returned = new AtomicReference<>();
    ReturnListener rl = ch.addReturnListener((ReturnCallback) ret -> returned.set(
            "exchange=" + ret.getExchange() + " routingKey=" + ret.getRoutingKey() + " replyText=" + ret.getReplyText()));
    try {
        Map<String, Object> h = new HashMap<>(headers);
        h.put("bbtg-tid", tid);
        AMQP.BasicProperties p = new AMQP.BasicProperties.Builder().contentType("application/json").headers(h).deliveryMode(2).build();
        ch.basicPublish(r.exchange(), r.routingKey(), true, p, body.getBytes(StandardCharsets.UTF_8));
        ch.waitForConfirmsOrDie(10_000);
        if (returned.get() != null) throw new AssertionError("unroutable: " + returned.get());
    } catch (IOException | InterruptedException | TimeoutException e) {
        throw new AssertionError("Rabbit 발행 실패: exchange=" + r.exchange() + " routingKey=" + r.routingKey() + " — " + e, e);
    } finally {
        ch.removeReturnListener(rl);
    }
}

// RabbitProbe.drained — 순수 판정 함수 (REQ-223a). management 응답에는 통계 갱신 시각이 없으므로 표본 시각 = 클라이언트 수신 시각.
static boolean drained(List<long[]> s, long t0, long interval) {
    // s[i] = {clientTimeMs, ready(passive declare, 지연 없음), unacked(management, 최대 interval 지연)}
    int ok = 0; long lastOk = Long.MIN_VALUE;
    for (long[] x : s) {
        if (x[0] < t0 + interval) { if (x[0] >= t0 && x[1] != 0) ok = 0; continue; }   // 아직 t0 이후 갱신이 보장되지 않은 표본
        if (x[1] == 0 && x[2] == 0) {
            if (ok == 0 || x[0] >= lastOk + interval) { ok++; lastOk = x[0]; }
            if (ok >= 2) return true;
        } else { ok = 0; }
    }
    return false;
}
```

`awaitProcessed(queue, …)`는 아래 과정을 거쳐 표본을 모으고 `drained`로 판정한다.
1. confirm 시각 + 1초까지 기다린다.
2. 200ms마다 passive `queueDeclare`(`messageCount`, `consumerCount`)와 management `GET /api/queues/<vhost>/<queue>?columns=messages_unacknowledged,consumers`를 읽어 표본 `{System.currentTimeMillis(), ready, unacked}`를 쌓는다(management 응답에는 통계 갱신 시각이 없으므로 표본 시각은 클라이언트 수신 시각).
3. ready가 처음 0인 클라이언트 시각을 t0로 둔다.

`ListenerIsolationConfig.java`(전문):

```java
package io.bbtg.override;

import java.lang.reflect.Field;
import java.lang.reflect.Method;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Properties;
import org.springframework.context.ApplicationContext;
import org.springframework.context.ApplicationContextAware;
import org.springframework.context.SmartLifecycle;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.env.Environment;

/** bbtg 폴백 인스턴스 전용 (spec §3.4): 비대상 리스너 컨테이너 기동 차단 + 대상 group 고유화 + 준비 신호.
 *  레지스트리(Kafka MAX-100, Rabbit MAX)보다 먼저 시작하는 SmartLifecycle. Kafka/Rabbit 은 리플렉션으로만 참조한다.
 *  javac --release <SUT java.version>(8 이상)으로 컴파일되므로 Java 8 문법만 쓴다(패턴 매칭 instanceof·record·var 금지). */
@Configuration
public class ListenerIsolationConfig implements SmartLifecycle, ApplicationContextAware {
    static final int PHASE = Integer.MAX_VALUE - 1000;
    static final String[] REGISTRIES = {
            "org.springframework.kafka.config.KafkaListenerEndpointRegistry",
            "org.springframework.amqp.rabbit.listener.RabbitListenerEndpointRegistry" };
    static final String[] CONTAINER_TYPES = {
            "org.springframework.kafka.listener.MessageListenerContainer",
            "org.springframework.amqp.rabbit.listener.MessageListenerContainer" };
    /** selftest 가 System.exit 대신 코드만 캡처하도록 바꿀 수 있는 종료 훅. */
    public static volatile java.util.function.IntConsumer EXIT_HOOK = new java.util.function.IntConsumer() {
        @Override public void accept(int code) { System.exit(code); }
    };
    public static volatile java.io.PrintStream OUT = System.out;

    private ApplicationContext ctx;
    private volatile boolean running;
    private static volatile boolean reflectionWarned;

    @Override public void setApplicationContext(ApplicationContext c) { this.ctx = c; }
    @Override public int getPhase() { return PHASE; }
    @Override public boolean isAutoStartup() { return true; }
    @Override public boolean isRunning() { return running; }
    @Override public void stop() { running = false; }

    @Override
    public void start() {
        running = true;
        Environment env = ctx.getEnvironment();
        String target = env.getProperty("bbtg.listener.target", "");
        String suffix = env.getProperty("bbtg.listener.group-suffix", "");
        List<Object> matched = new ArrayList<Object>();
        List<String> candidates = new ArrayList<String>();
        for (Object c : containers()) {
            candidates.add(describe(c));
            if (matches(c, target)) {
                matched.add(c);                                   // @RetryableTopic 재시도·DLT 컨테이너도 같은 메서드 → 전부 대상
            } else {
                invoke(c, "setAutoStartup", new Class<?>[]{boolean.class}, Boolean.FALSE);
            }
        }
        if (matched.isEmpty()) { notFound(target, candidates); return; }
        for (Object m : matched) {
            if (!suffix.isEmpty()) applyKafkaGroupSuffix(m, suffix);
            forceEarliest(m);
        }
        watchReady(matched.get(0), target);                       // 1차(주) 컨테이너 = 등록 순서상 첫 매치
    }

    List<Object> containers() {
        List<Object> out = new ArrayList<Object>();
        for (String reg : REGISTRIES) {
            Class<?> rc = load(reg);
            if (rc == null) continue;
            for (String name : ctx.getBeanNamesForType(rc, false, false)) {
                Object list = invoke(ctx.getBean(name), "getListenerContainers", new Class<?>[0]);
                if (list instanceof Collection) {
                    for (Object c : (Collection<?>) list) if (!out.contains(c)) out.add(c);
                }
            }
        }
        for (String t : CONTAINER_TYPES) {
            Class<?> ct = load(t);
            if (ct == null) continue;
            for (String name : ctx.getBeanNamesForType(ct, false, false)) {
                Object b = ctx.getBean(name);
                if (!out.contains(b)) out.add(b);
            }
        }
        return out;
    }

    /** target 은 리스너 id 또는 "FQN#method". id 비교 → handler method 비교 순. */
    static boolean matches(Object container, String target) {
        Object id = invoke(container, "getListenerId", new Class<?>[0]);
        if (target.equals(id)) return true;
        Method m = handlerMethod(container);
        return m != null && target.equals(m.getDeclaringClass().getName() + "#" + m.getName());
    }

    /** 리스너 어댑터에서 handler Method 를 찾는다. Filtering/Retrying 등 데코레이터는 delegate 필드로 벗긴다.
     *  Kafka 3.1.4: MessagingMessageListenerAdapter.handlerMethod(HandlerAdapter).invokerHandlerMethod(InvocableHandlerMethod).getMethod()
     *  Rabbit 3.1.4: MessagingMessageListenerAdapter.handlerAdapter(HandlerAdapter).invokerHandlerMethod.getMethod() — selftest 가 실제 jar 로 검증. */
    static Method handlerMethod(Object container) {
        Object listener = invoke(invoke(container, "getContainerProperties", new Class<?>[0]), "getMessageListener", new Class<?>[0]);
        if (listener == null) listener = invoke(container, "getMessageListener", new Class<?>[0]);
        for (int depth = 0; listener != null && depth < 6; depth++) {
            Object delegate = field(listener, "delegate");
            if (delegate != null && delegate != listener) { listener = delegate; continue; }
            Object adapter = field(listener, "handlerMethod");
            if (adapter == null) adapter = field(listener, "handlerAdapter");
            if (adapter == null) return null;
            Object direct = invoke(adapter, "getMethod", new Class<?>[0]);
            if (direct instanceof Method) return (Method) direct;
            Object invocable = field(adapter, "invokerHandlerMethod");
            Object viaInvocable = invoke(invocable, "getMethod", new Class<?>[0]);
            if (viaInvocable instanceof Method) return (Method) viaInvocable;
            listener = adapter;
        }
        return null;
    }

    static void applyKafkaGroupSuffix(Object container, String suffix) {
        Object props = invoke(container, "getContainerProperties", new Class<?>[0]);
        Object group = invoke(container, "getGroupId", new Class<?>[0]);
        if (props != null && group != null && !String.valueOf(group).endsWith(suffix))
            invoke(props, "setGroupId", new Class<?>[]{String.class}, group + suffix);
    }

    static void forceEarliest(Object container) {
        Object props = invoke(container, "getContainerProperties", new Class<?>[0]);
        Object kp = props == null ? null : invoke(props, "getKafkaConsumerProperties", new Class<?>[0]);
        if (kp instanceof Properties) ((Properties) kp).setProperty("auto.offset.reset", "earliest");
    }

    /** Kafka: getAssignedPartitions() 비지 않음. Rabbit Simple: getActiveConsumerCount() ≥ 1.
     *  Rabbit Direct(getActiveConsumerCount 없음): isRunning() 이 true 가 된 뒤 2초 안정화 후 assigned=1 로 본다. */
    void watchReady(final Object container, final String target) {
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                long deadline = System.currentTimeMillis() + 120_000L;
                long runningSince = -1;
                while (running && System.currentTimeMillis() < deadline) {
                    int n = 0;
                    Object parts = invoke(container, "getAssignedPartitions", new Class<?>[0]);
                    Object active = invoke(container, "getActiveConsumerCount", new Class<?>[0]);
                    if (parts instanceof Collection) n = ((Collection<?>) parts).size();
                    else if (active instanceof Integer) n = ((Integer) active).intValue();
                    else if (Boolean.TRUE.equals(invoke(container, "isRunning", new Class<?>[0]))) {
                        if (runningSince < 0) runningSince = System.currentTimeMillis();
                        if (System.currentTimeMillis() - runningSince >= 2000) n = 1;
                    }
                    if (n > 0) {
                        Object g = invoke(container, "getGroupId", new Class<?>[0]);
                        OUT.println("BBTG_LISTENER_READY target=" + target + " group=" + (g == null ? "-" : g) + " assigned=" + n);
                        return;
                    }
                    try { Thread.sleep(200); } catch (InterruptedException e) { return; }
                }
            }
        }, "bbtg-listener-ready");
        t.setDaemon(true);
        t.start();
    }

    void notFound(final String target, final List<String> candidates) {
        Thread t = new Thread(new Runnable() {
            @Override public void run() {
                try { Thread.sleep(Long.getLong("bbtg.listener.notfound-ms", 30_000L)); } catch (InterruptedException e) { return; }
                OUT.println("BBTG_LISTENER_READY target=" + target + " result=ERROR exception=ListenerNotFound candidates=" + candidates);
                EXIT_HOOK.accept(3);
            }
        }, "bbtg-listener-notfound");
        t.setDaemon(true);
        t.start();
    }

    static String describe(Object c) {
        Object id = invoke(c, "getListenerId", new Class<?>[0]);
        Method m = handlerMethod(c);
        return (id == null ? "?" : id) + (m == null ? "" : "(" + m.getDeclaringClass().getName() + "#" + m.getName() + ")");
    }

    static Class<?> load(String n) {
        try { return Class.forName(n); } catch (ClassNotFoundException e) { return null; }
    }

    static Object invoke(Object target, String name, Class<?>[] types, Object... args) {
        if (target == null) return null;
        Method m = findMethod(target.getClass(), name, types);
        if (m == null) return null;
        try {
            m.setAccessible(true);
            return m.invoke(target, args);
        } catch (ReflectiveOperationException | RuntimeException e) {
            warnOnce(name, e);
            return null;
        }
    }

    static void warnOnce(String name, Throwable e) {
        if (reflectionWarned) return;
        reflectionWarned = true;
        OUT.println("BBTG_LISTENER_WARN reflection " + name + " failed: " + e);
    }

    static Method findMethod(Class<?> c, String name, Class<?>[] types) {
        for (Class<?> k = c; k != null; k = k.getSuperclass()) {
            try { return k.getDeclaredMethod(name, types); } catch (NoSuchMethodException ignore) { }
        }
        for (Class<?> i : c.getInterfaces()) {
            try { return i.getMethod(name, types); } catch (NoSuchMethodException ignore) { }
        }
        return null;
    }

    static Object field(Object target, String name) {
        if (target == null) return null;
        for (Class<?> k = target.getClass(); k != null; k = k.getSuperclass()) {
            try {
                Field f = k.getDeclaredField(name);
                f.setAccessible(true);
                return f.get(target);
            } catch (NoSuchFieldException ignore) {
            } catch (IllegalAccessException | RuntimeException e) {
                warnOnce(name, e);
                return null;
            }
        }
        return null;
    }
}
```

`handlerMethod`의 필드 경로(`handlerMethod`/`handlerAdapter`/`invokerHandlerMethod`)는 spring-kafka·spring-rabbit 3.1.4 소스에서 확인해 고정한다. selftest가 실제 jar로 검증하므로 다르면 이 task 안에서 고친다. 소스 위치: scratchpad `srcjars/k`, `srcjars/r`. 없으면 `https://repo.maven.apache.org/maven2/org/springframework/kafka/spring-kafka/3.1.4/spring-kafka-3.1.4-sources.jar`를 받는다.

`ListenerLauncher.startIsolated` 순서(REQ-226):
1. batch-map을 읽는다.
2. 목적지 `dest = destination + "." + tid`를 정한다.
3. `resources.txt`에 `+kafka-topic:<dest>`, `+kafka-topic:<dest>.DLT`(dlt가 `<topic>.DLT` 규칙일 때), **`+kafka-group:<원래 group>.<tid>`**를 컨테이너 기동 전에 예약한다. Rabbit은 `+rabbit-queue:<dest>`를 예약한다. 중단 정리(REQ-237a)는 레지스트리 잔존분을 지우고, 추가로 `filter_run_names`로 `.T<runId>` 토픽·group을 찾아 함께 지운다(SUT가 만든 미예약 파생 토픽 대비).
4. Kafka는 `createTopics(dest, 1, 1)`, Rabbit은 `queueDeclare(dest, true, false, false, queue_arguments)`로 목적지를 만든다.
5. 인자를 조립한다(spec §3.3 3).
6. `docker compose -p <proj> run -d --name bbtg-<RUN>-<tid> --label bbtg.run=<RUN> -e TZ=UTC -e JAVA_TOOL_OPTIONS=<jacoco> listener-isolated <args>`로 띄운다.
7. `docker logs -f`를 tail하며 `BBTG_LISTENER_READY`를 기다린다. `result=ERROR`면 `AssertionError("폴백 대상 미매칭: …")`, allowance를 넘기면 `AssertionError("폴백 인스턴스 미준비: allowance=…s")`를 던진다.
8. run record `state=STARTED`를 기록한다.

`close()` 순서(REQ-227a, 멱등): `docker stop -t 10` → `docker rm` → `listTopics()`에서 `.<tid>` 포함 토픽 삭제(Rabbit은 management `GET /api/queues` 이름 필터 → `queueDelete`) → `deleteConsumerGroups([group])` 500ms × 20 재시도(`GroupNotEmptyException`/`GroupIdNotFoundException`은 재시도·성공 처리) → 레지스트리 `-` 기록 → run record `state=STOPPED`.

`resources.txt` 기록은 2차 `TestSchema` 레지스트리 코드(`ReentrantLock` + `FileChannel.lock()` append)를 `ListenerLauncher.registry(String line)` static으로 복사한다.

selftest(`generate-listener-tests/selftest.py`):
- (a) **컴파일**(두 묶음으로 나눈다)
  - 지원 클래스 10종(부록 A.1 정본 매니페스트 순서 그대로, `${PACKAGE}`를 `bbtg.selftest`로 치환): kafka-clients·amqp-client·mysql-connector-j classpath로 `javac --release 17`.
  - 오버라이드 `ListenerIsolationConfig` + selftest 하네스: spring-context·spring-beans·spring-core·spring-jcl + spring-kafka/kafka-clients + spring-rabbit/spring-amqp/amqp-client classpath로 `javac --release 17`. 오버라이드 단독은 **`--release 8`**로 한 번 더 컴파일한다(SUT 대상 버전 하한 확인, REQ-228c).
  - jar는 `fetch_deps.py`가 `~/.m2`에서 찾고, 없으면 `mvn -q dependency:get -Dartifact=…`로 받는다(spring-kafka 3.1.4, spring-rabbit 3.1.4, Boot 3.2.5 BOM 버전). 그래도 없으면 SKIP을 표시한다.
  - 이 컴파일이 "그대로 옮긴다" 코드 조각의 정합성 게이트다.
- (b) **dry-run**: `ListenerLauncher --dry-run`의 출력 줄(REQ-226a/c, REQ-227a 순서)을 확인한다.
- (c) 순수 함수
  - `RabbitProbe.drained` 표 5건(REQ-223a: 지연 표본, 연속 2회, 중간 비0 리셋, t0 이전 표본 무시, interval 미달 연속)
  - `ListenerEnv.numericId` 경계(REQ-225d)
  - `KafkaProbe.timeoutMessage`(REQ-220b: 컨테이너 State 포함), `missMessage`(REQ-221c), `hasTid`(REQ-221d)
  - `RabbitProbe.bindingFor`(REQ-224a: topic key, headers `x-match`)
  - `ListenerLauncher.awaitReady`(REQ-226d: READY·ListenerNotFound·시한 3분기, `StringReader` 입력)
  - `ListenerLauncher` dry-run 삭제 목록에 하드코딩 공유 목적지 미포함(REQ-227d)
- (g) 누락 하위 기준 — dry-run·가짜 객체로 검증:
  - `KafkaProbe --dry-run-send <tid> <topic> <key> <value> [typeHeader]`: 조립된 `ProducerRecord`의 헤더 목록을 출력한다. `bbtg-tid`(REQ-219a)와 `__TypeId__`(REQ-219c)를 확인한다.
  - `KafkaProbe.committedReached(long committed, long offset)`: 순수 함수로 offset+1 경계 3건을 본다(REQ-220a).
  - `RabbitProbe --dry-run-publish`: 헤더에 `bbtg-tid`가 있다(REQ-222c).
  - `RabbitProbe.timeoutMessage(queue, consumers, unacked)`: 소비자 0이면 "리스너 미기동"이 들어간다(REQ-223b). `test.rabbit.stats-interval-ms=1234`이면 `ListenerEnv.rabbitStatsIntervalMs() == 1234`, 미지정이면 500이다(REQ-223d).
  - 기본 exchange `Route`로 `subscribe` → `IllegalStateException`(REQ-224b). 채널 없이 검사가 먼저 실행되도록 구현한다.
  - `ListenerEnv`: 임시 batch-map 디렉터리로 `entry/group/destination/route` 값을 확인하고, `sharedDb()`가 sys prop 없이 `AssertionError("공유 SUT 미기동…")`를 던지는지 본다(REQ-225a~c).
  - `ListenerLauncher --dry-run` 출력의 Rabbit `queueDeclare` 인자에 batch-map `queue_arguments`가 그대로 들어간다(REQ-226b).
  - `close()` 2회 호출 시 두 번째는 명령 0개다(dry-run, REQ-227b).
  - `ListenerIsolationConfig`: 같은 메서드를 쓰는 컨테이너 2개(재시도 토픽형)가 모두 suffix·earliest를 받는다. delegate로 감싼 어댑터(`FilteringMessageListenerAdapter`)도 매칭된다. Rabbit Direct 컨테이너(`DirectRabbitListenerContainerFactory`)는 `isRunning` 경로를 쓴다(소스 경로만 검사).
- (f) 동시성(REQ-226e): JVM 2개(`ProcessBuilder`로 selftest 하네스 main 2개) × 스레드 8개가 `registry()`로 `+x<i>`/`-x<i>` 400줄을 섞어 쓴다. 그 뒤 모든 줄이 `^[+-]\S+$`이고, 상쇄 잔존 집합이 기대값(`-` 없는 `+` 줄 집합)과 같아야 한다.
- (d) **소스 정적 검사**: `KafkaProbe`에 `seekToEnd` 문자열이 없고 `endOffsets`가 있다(REQ-221a). `RabbitProbe`에 `basicPublish(…, true,`·`addReturnListener`·`waitForConfirmsOrDie`가 있다(REQ-222a).
- (e) **최소 Spring 컨텍스트**(REQ-228a~c, REQ-229a):
  - `selftest_support/IsolationHarness.java`가 `AnnotationConfigApplicationContext`에 `@EnableKafka` + `ConcurrentKafkaListenerContainerFactory`(bootstrap `localhost:1` — 기동하지 않으므로 무관, `autoStartup` 판정만 본다) + 리스너 빈 2개(`@KafkaListener(id="a", topics="t1", groupId="g1")`, `@KafkaListener(topics="t2", groupId="g2")`) + `ListenerIsolationConfig`를 등록한다.
  - `bbtg.listener.target=bbtg.selftest.L2#on`, `bbtg.listener.group-suffix=.T1`을 주고 `refresh()`한다.
  - 그다음 registry 컨테이너별 `isAutoStartup()`·`getGroupId()`·`getContainerProperties().getKafkaConsumerProperties()`를 출력한다. 대상 컨테이너는 기동이 시도되므로 consumer 생성 실패 로그가 나와도 된다. `isAutoStartup`과 group 값만 판정한다.
  - Rabbit 쪽도 `@EnableRabbit` + `SimpleRabbitListenerContainerFactory`(`CachingConnectionFactory("localhost", 1)`)로 같은 검사를 한다.
  - Kafka만 있는 classpath, Rabbit만 있는 classpath에서 각각 컴파일·실행한다(REQ-228c).
  - `ListenerNotFound` 경로: `bbtg.listener.notfound-ms=500` + `EXIT_HOOK` 캡처 → exit 3 + 출력 줄(REQ-229c).

- [ ] **Step 1**: selftest 작성 → 실패 확인(템플릿 없음).
- [ ] **Step 2**: 템플릿 4종 + `ListenerIsolationConfig` 작성.
- [ ] **Step 3**: selftest 통과(JDK17). tree-sitter 없는 venv에서도 통과하거나 SKIP 표시.
- [ ] **Step 4: 커밋** — `feat(generate-listener-tests): Kafka/Rabbit probes, isolated launcher, ListenerIsolationConfig`

---

### Task 9: `run-listener-tests` + 공통 코드 `common_lib/run_resources.py` 이동 + `run-scheduled-job` 브로커 연동

**REQ-IDs:** REQ-230, REQ-231(a~d), REQ-232a~c, REQ-232e, REQ-232f, REQ-233, REQ-234, REQ-235(a~d), REQ-236a, REQ-236b, REQ-237a, REQ-238a, REQ-239, REQ-253a, REQ-253c, REQ-266d, REQ-274b

**Files:**
- Create: `skills/common_lib/run_resources.py`, `skills/run-listener-tests/{cli.py,selftest.py,SKILL.md}`, `skills/run-listener-tests/selftest_support/fake_docker.py`
- Modify: `skills/run-scheduled-job/cli.py`(공통 함수는 `run_resources`에서 import한 뒤 같은 이름으로 재노출), `skills/run-scheduled-job/SKILL.md`, `skills/common_lib/selftest.py`
- Modify(2차 산출물 — Global Constraints "불변"의 명시적 예외, 기존 체크 기대값은 그대로): `skills/generate-scheduled-tests/templates/InvokeLauncher.java`, `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`(sys prop `test.scheduled.extra-args` 1곳), `skills/generate-scheduled-tests/selftest.py`(REQ-253c 체크 추가), `examples/scheduled/src/test/java/**/{InvokeLauncher,ScheduledLauncher}.java`(재복사)
- Test: `skills/run-listener-tests/selftest.py`, `skills/run-scheduled-job/selftest.py`(불변 + REQ-253a/c 추가), `skills/generate-scheduled-tests/selftest.py`

**Interfaces:**
- Consumes: 2차 `run-scheduled-job/cli.py`의 `schema_prefix`, `show_databases_sql`, `filter_run_schemas`, `read_registry`, `mysql_command`, `leaked_schemas`, `drop_registered_schemas`, `schema_precheck`, `build_override`, `detect_java_release`, `find_javac`, `merge_run_exec`, `_interrupt_once` 흐름. 1차 `common_lib.coverage_tools.precheck_compose(compose_path, docker_cmd, service=…)`.
- 정리 소유권 규칙(Global Constraints 보강): 실행기는 **자기가 띄운 것만** 내린다. 공유 SUT, 폴백 컨테이너, run 스키마, 레지스트리 브로커 자원, 그리고 실행기가 직접 `up`한 compose 서비스가 대상이다. compose 기반 서비스가 이미 떠 있으면(E2E 하네스·사용자 수동 기동) 내리지 않는다. 그 정리는 띄운 주체가 맡고, E2E 스크립트는 자기 `finally`에서 `down -v --remove-orphans`한다. `--keep-infra`는 실행기가 띄운 서비스도 남긴다(E2E-L13에서 남은 토픽 확인용). 2차 `run-scheduled-job`은 compose를 띄우지 않으므로 이 규칙과 충돌하지 않는다.
- Produces:
  - `run_resources.read_resources(path) -> set[str]`(`+`/`-` 상쇄, 원소 `"kafka-topic:<n>"|"kafka-group:<n>"|"rabbit-queue:<n>"`)
  - `run_resources.filter_run_names(names, run_id) -> list`(`.T<runId>` 또는 `bbtg-probe-T<runId>` 포함)
  - `run_resources.broker_cleanup_commands(resources, project, docker_cmd) -> list[list[str]]`
  - `run_resources.parse_group_describe(text) -> dict`(`{"group", "state", "partitions": [{"topic","partition","current","lag","consumer"}]}`, `-`는 None)
  - `run_resources.group_ready(parsed, topics, auto_offset_reset) -> (bool, reason)`
  - 위 2차 함수들(이름 유지)

`run-listener-tests/cli.py` 흐름(spec §4.2):

```
main():
  a = parse_args()  # 2차 공통 인자 + --kafka-bootstrap --rabbit-url --rabbit-mgmt-url --ready-timeout(120) --no-shared --allow-external-broker
                    # --precreate-topics/--no-precreate-topics(기본 on) --prop(append) --build-override --probe-startup
  run_id = valid_run_id(a.run_id or new)
  signal.signal(SIGINT/SIGTERM, _interrupt_once)
  try:
    if a.build_override: run_build_override(a)          # 2차 함수 + ListenerIsolationConfig 포함 (템플릿 디렉터리 2개 복사)
    if a.probe_startup:  run_probe(a); return           # spec §4.2 ①~⑤ → listener-startup.json
    maps = load_listener_maps(batch-map-dir)            # message_listener 만
    precheck(a, maps)                                    # REQ-233 — 실패 시 _fail(…, 3)
    owned = compose_up_base(a)                           # db wiremock kafka rabbitmq: 이미 떠 있으면 건드리지 않고 owned=False, 실행기가 띄운 서비스만 owned 목록
    precreate_topics_if_needed(a, maps)                  # auto-create off 일 때, 레지스트리 +
    shared = None
    if needs_shared(maps, a.test_classes):
        shared = start_shared_sut(a, run_id, maps)       # run 스키마 + compose run -d listener …
        wait_ready(a, shared, maps)                      # REQ-232: 커밋 오프셋 존재 / consumers ≥1, 컨테이너 exited → 즉시 exit 3 (REQ-232f)
    rc = run_tests(a, sys_props(…))                      # 1차 루프 재사용
  finally:                                              # 종료 경로(0/1/3/4/130)마다 같은 순서, 단계별 try 로 앞 단계 실패가 뒤 단계를 막지 않음
    report_shared_exit(shared)                           # REQ-231c: exit code / OOMKilled (컨테이너 제거 전)
    lag_warnings(maps)                                   # REQ-239 (Should) — 브로커가 살아 있을 때
    stop_shared(shared)                                  # docker stop -t 10 / rm / run 스키마 DROP / 레지스트리 -
    stop_label_containers(run_id)                        # 남은 bbtg.run=<RUN> 컨테이너(폴백 인스턴스) — 정상 경로에서는 0개여야 하므로 먼저 목록을 leak 증거로 보존
    if interrupted: cleanup_registered(run_id)           # REQ-237a: resources.txt 브로커 자원 + .T<runId> 이름 필터 → 레지스트리 스키마
    leaks = [] if interrupted else leak_scan(run_id)     # REQ-236: 컨테이너 증거 + 스키마 + 브로커 자원 — 인프라를 내리기 **전에** 조회·출력
    if owned and not a.keep_infra:
        compose_down_owned(owned)                        # 실행기가 띄운 서비스만 `rm -s -f -v`; 사용자가 띄운 공유 인프라는 손대지 않음
  exit(130 if interrupted else 4 if leaks else rc)
```

`wait_ready`는 Kafka 진입점마다 `docker compose exec -T kafka /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group <g>`(상태는 `--state`)를 2초 간격으로 실행한다. `group_ready(parsed, topics=[destination.name] + extra_topics, auto_offset_reset)`은 Stable + 모든 파티션 할당을 요구하고, `latest`일 때만 추가로 모든 `CURRENT-OFFSET != None`을 요구한다(REQ-232a·e). Rabbit은 management `GET /api/queues/%2F/<q>`의 `consumers ≥ 1`을 본다. 매 루프마다 `docker inspect -f '{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}' bbtg-<RUN>-listener`가 `exited`이면 로그 tail 80줄과 함께 즉시 exit 3이다.

공유 SUT 인자: `--spring.datasource.url=<run 스키마 container url>` + 각 batch-map의 `shared_overrides[]` 합집합(중복 제거, 2차 dedup 규칙) + `--prop`의 `--k=v`.

`run-scheduled-job` 변경:
- (a) 공통 함수를 `common_lib.run_resources`로 옮기고 import한다. 2차 selftest가 `cli.<name>`으로 참조하므로 이름을 그대로 재노출한다.

```python
from common_lib.run_resources import (  # noqa: E402  — Task 9 Step 3에서 run-scheduled-job/cli.py 의 정의를 옮긴다
    schema_prefix, show_databases_sql, filter_run_schemas, read_registry, mysql_command, leaked_schemas,
    drop_registered_schemas, schema_precheck, build_override, detect_java_release, find_javac, merge_run_exec)
```

`_interrupt_once`와 시그널 처리는 실행기별 전역 상태를 쓰므로 옮기지 않는다. 같은 패턴을 `run-listener-tests`에 복사한다.
- (b) 브로커가 compose에 있으면 sys prop `test.kafka.bootstrap`/`test.broker.url`/`test.rabbit.mgmt-url`을 넘긴다(REQ-253a).
- (c) 리스너 자동 기동 차단 인자를 `InvokeLauncher`/`ScheduledLauncher` 공통 추가 인자로 넘긴다. 템플릿 변경(두 클래스의 인자 조립 끝, 사용자 `extraArgs` 앞):

```java
String extra = System.getProperty("test.scheduled.extra-args", "");
if (!extra.isBlank()) for (String x : extra.split(",")) if (!x.isBlank()) args.add(x.trim());
```

fixture의 `retryingFactory`는 Boot `SimpleRabbitListenerContainerFactoryConfigurer`로 구성한다(Task 1). 그래야 `spring.rabbitmq.listener.simple.auto-startup=false`가 그 팩토리에도 적용된다. E2E-L10은 스케줄 테스트 실행 중 `stock.q`의 `consumers`가 공유 SUT 1개뿐임을 단언한다. 2차 템플릿은 sys prop `test.scheduled.extra-args`(쉼표 구분)를 읽어 덧붙이도록 확장한다. **2차 템플릿 2종(`InvokeLauncher`, `ScheduledLauncher`)에 이 sys prop 처리 1곳을 추가하고 2차 generate-scheduled-tests selftest에 체크를 추가한다** — REQ-253c.
- (d) 누수 검사에 `bbtg-probe-T<runId>` 큐를 추가한다.

가짜 docker(`fake_docker.py`)는 2차 `run-scheduled-job/selftest_support`의 것을 복사·확장한다. `kafka-consumer-groups` describe 출력 시나리오(미할당 → `-` → 숫자), `docker inspect` 상태, `kafka-topics --list`, management API 응답(로컬 `http.server` 스텁)을 환경변수 `FAKE_SCENARIO`로 고른다.

- [ ] **Step 1: 실패하는 selftest** — `REQ-230a~c`, `REQ-231a~d`(d: 공유 인자에 `--app.outbox.cron=-`), `REQ-232a~c,e,f`(판정 5건 + 다중 토픽 + exited 즉시 실패), `REQ-233a~e`(e: 항상 `--if-not-exists` 멱등, `Created` 토픽만 기록), `REQ-234a/b`, `REQ-235a~d`, `REQ-236a/b`, `REQ-237a`, `REQ-239a`, `REQ-266d`(0건 → exit 1 + "실행 건수 0"), `REQ-274b`(`run_schema=false` → run 스키마 미생성), `REQ-238a`(2차 기존 체크 전부 + import 경로 유지), `REQ-253a/c`(run-scheduled-job은 `test.scheduled.extra-args` 전달; 2차 템플릿 `InvokeLauncher`/`ScheduledLauncher`의 `--dry-run` 출력에 추가 인자가 덧붙는지 generate-scheduled-tests selftest에 `REQ-253c` 체크 추가).
- [ ] **Step 2: 실패 확인.**
- [ ] **Step 3: `run_resources.py` 이동 + `run-scheduled-job` import 교체** → 2차 selftest 기대값이 그대로 PASS인지 먼저 확인한다(리팩터 단독 커밋 `refactor(run-scheduled-job): move run resource helpers to common_lib`).
- [ ] **Step 4: `run-listener-tests` 구현.**
- [ ] **Step 5: 통과 확인** — run-listener-tests·run-scheduled-job·common_lib·generate-scheduled-tests selftest, 하네스 전체.
- [ ] **Step 6: 커밋** — `feat(run-listener-tests): shared SUT lifecycle, readiness gate, broker resource registry and leak checks`

---

### Task 10: `generate-listener-tests/SKILL.md` + 라우팅

**REQ-IDs:** REQ-254, REQ-255

**Files:**
- Create: `skills/generate-listener-tests/SKILL.md`
- Modify: `commands/create.md`, `commands/run.md`, `skills/generate-scheduled-tests/SKILL.md`(scheduledPublish 절 추가)

**Interfaces:**
- Consumes: Task 3~9의 CLI·템플릿 API(위 Interfaces 그대로).
- Produces: 지시서 L0~L6(spec §5). 지시서가 반드시 담을 문구는 E2E-L15가 grep으로 확인한다. 정확한 문자열:
  - `"런타임 미검증 — 이번 릴리스는 생성하지 않음"`
  - `"SUT DTO 를 import 하지 않는다"`
  - `"kafka-clients"`, `"amqp-client"`, `"<scope>test</scope>"`, `"빌드 파일을 자동으로 수정하지 않는다"`
  - `"## L0"`~`"## L6"` 헤딩
  - `"부정 단언 앞에는 awaitProcessed"`
  - `"isolated_instance"`, `"serialized"`, `"shared_correlated"`
  - `create.md`: `"message_listener"` + `"generate-listener-tests"` + `"배치 → 스케줄 → 리스너"`
  - `run.md`: `"*ListenerBlackBoxTest"` + `"run-listener-tests"`

지시서 구성:
1. **전제**: Pre-Step(`prepare-test-env` → compose 반영 → `run-listener-tests --build-override --probe-startup`)
2. **L0** `inspect-batch --list` / `--listener` (+ `--spring-profile`/`--prop`)
3. **L1~L3**: 2차와 같은 보조 스킬 호출
4. **L4** 생성 규칙
   - 모드별 템플릿 3종(spec §7 그대로 + isolated 패턴)
   - 페이로드 리터럴 텍스트 블록
   - DLT/회신은 발행 **전에** `subscribe`
   - 락 선언
   - `@Execution(CONCURRENT)`
   - 테스트 클래스명 `{Pascal}ListenerBlackBoxTest`
   - teardown SQL은 tid 범위
   - 지원 클래스 복사 목록(부록 A.1)
   - test scope 의존 **검사**(없으면 생성 중단 + Maven/Gradle 추가 문구 안내, 자동 수정 금지)
5. **L5** `check-test-code --profile listener`
6. **L6** 실행·커버리지·뮤테이션
7. **B4 확인 질문**: `uncertain` 상관 → 3택(무응답 serialized)
8. **한계 표**(spec §11)

- [ ] **Step 1**: SKILL.md·commands 작성.
- [ ] **Step 2**: `python3 tests/e2e/listener/run_e2e.py --case E2E-L15`가 문구 단언 부분에서 PASS인지 확인한다(README·plugin 부분은 Task 12 전까지 FAIL 가능).
- [ ] **Step 3: 커밋** — `docs(generate-listener-tests): instruction skill and routing`

---

### Task 11: 고정 산출물 생성(LLM 단계) + Docker E2E L1~L14·L17~L19 + `examples/listener/`

**REQ-IDs:** REQ-219b, REQ-220c, REQ-221b, REQ-221c(런타임), REQ-221d(런타임), REQ-222b, REQ-223c, REQ-224a(런타임), REQ-224c, REQ-226~229(런타임), REQ-229b, REQ-231(런타임), REQ-232c(런타임), REQ-232d, REQ-235e, REQ-236c, REQ-237b, REQ-253b, REQ-256, REQ-258~266, REQ-268, (E2E-L14: REQ-202d·203d·209b·209c·211·213·214)

**Files:**
- Create: `examples/listener/`(fixture 위에 지시서를 실제로 수행한 산출물: `docker/`(compose, Dockerfile, init-db, bbtg-override/override.jar), `src/test/java/com/example/order/blackbox/*ListenerBlackBoxTest.java` + 지원 클래스, `src/test/resources/sql/*`, `wiremock/*`, `.bbtg/artifacts/{batch-map,test-env,test-plan}`, `pom.xml` diff(test 의존))
- Create: diagnostic 테스트 `SlowListenerBarrierDiagnosticTest`, `SlowRabbitBarrierDiagnosticTest`, `LeakTopicDiagnosticTest`, `UnroutableDiagnosticTest`, `KafkaMissDiagnosticTest`(`@Tag("diagnostic")`)
- Create: L9 Rabbit 병렬용 `InventoryListenerOnStockListenerBlackBoxTest`의 사본 3개(`…Copy1..3`, 같은 큐, `@Tag("parallel-rabbit")`)
- Create: `examples/listener/README.md`
- Modify: `tests/e2e/listener/run_e2e.py`(실측 중 드러난 판정 보정만 — 단언 약화 금지)

**Interfaces:**
- Consumes: 전 task 산출물.
- Produces: E2E-L1~L14·L17~L19 PASS 로그와 Coverage 근거 수치(`shared_ready_seconds`, `isolated_ready_seconds`, L6 멤버 수 표본, L11 10/10, L9 `max_concurrency`, 전체 소요 시간).

- [ ] **Step 1**: `generate-listener-tests` 지시서를 fixture 복사본에 실제로 수행해 산출물을 만들고 `examples/listener/`로 고정한다. 2차 Task 9와 같은 방식이다.
- [ ] **Step 2**: `run_e2e.py --case E2E-L1` → PASS.
- [ ] **Step 3**: 케이스를 하나씩 실행한다(L14 → L3 → L4 → L5 → L11 → L6 → L7 → L8 → L9 → L10 → L17 → L18 → L19 → L12 → L13 → L2). 순서 근거는 다음과 같다.
  - 정적(L14)을 먼저 본다.
  - 공유 기본 경로(L3~L5)를 먼저 굳힌다.
  - 장벽 정확성(L11)이 확인돼야 이후 부정 단언 결과를 믿을 수 있다.
  - 격리 모드(L6~L8)와 병렬(L9)은 기본 경로 위에서 돈다.
  - 2차 연동(L10), 종단·진단(L17~L19), 정리(L12·L13)를 그다음에 본다.
  - 전체 green·커버리지·뮤테이션(L2)은 가장 비싸므로 마지막에 1회 돌린다. 실패하면 superpowers `systematic-debugging`으로 원인을 고정한 재현 테스트(가능하면 selftest)를 먼저 만들고 고친다. 전체 스위트를 반복 실행해 디버깅하지 않는다.
- [ ] **Step 4**: `--all` 1회를 실행해 소요 시간을 기록한다(REQ-268). 실행 후 `docker ps -a --filter label=bbtg.run`과 compose 프로젝트 잔존이 0인지 확인한다.
- [ ] **Step 5: 커밋** — `test(listener): frozen artifacts and Docker E2E L1-L14,L17-L19 green`

---

### Task 12: 문서·버전·CI + 최종 회귀 + 매트릭스 100%

**REQ-IDs:** REQ-238b, REQ-257(a~e), REQ-267, (매트릭스 전체 상태 갱신)

**Files:**
- Modify: `README.md`, `README.en.md`, `.claude-plugin/plugin.json`(1.4.0, keywords `kafka`/`rabbitmq`/`listener`), `.github/workflows/ci.yml`(주석 60케이스/19스위트), `docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md`(매트릭스 🟢 + Coverage 근거), `tests/e2e/listener/README.md`
- Modify: `tests/e2e/batch/run_e2e.py`(E2E-B8·docs_check 기대값), `tests/e2e/scheduled/run_e2e.py`(E2E-S11·S12·docs_check 기대값) → `1.4.0`, 60/60, 19/19(REQ-257e)

- [ ] **Step 1**: README KO/EN에 spec §10 항목을 반영한다.
- [ ] **Step 2**: 최종 회귀를 실행한다. 모두 통과해야 한다.
  - `python3 tests/run_tests.py` 60/60
  - `python3 tests/run_selftests.py` 19/19(JDK17), tree-sitter 없는 venv(Global Constraints "로컬 환경")에서 19/19
  - `python3 -m compileall -q skills tests`
  - `run_e2e.py --case E2E-L15 --case E2E-L16 --case docs_check`(L16이 2차 S1·S11·S12와 1차 B8·docs_check를 함께 실행)
- [ ] **Step 3**: 매트릭스 행을 실제 통과 테스트명과 대조한다(`grep -rn "REQ-2[0-9][0-9]" skills tests`). 그다음 🟢로 바꾸고 Coverage 줄에 근거 수치를 적는다.
- [ ] **Step 4: 커밋** — `docs: listener support README, plugin 1.4.0, CI notes; requirements matrix 69/69`

---

## Self-Review

1. **spec 커버리지**
   - §2.1~2.4: Task 3·4·8
   - §3.1~3.5: Task 4·8·9·11
   - §4.1: Task 3·4
   - §4.2: Task 9
   - §4.3: Task 8
   - §4.4: Task 7
   - §4.5: Task 5
   - §4.6: Task 6
   - §4.7: Task 10
   - §6: Task 6·7·9·11
   - §8: 각 task의 오류 경로 체크
   - §9: Task 1·2·11·12
   - §10: Task 12

   빈 곳은 없다.
2. **요구사항 커버리지**: 각 task 헤더 REQ-IDs의 합집합은 REQ-201~268과 REQ-274 전체다(REQ-269~273은 🔵). REQ-212는 Task 4(판정)와 Task 6(plan)이 나눠 맡는다. REQ-219b·221b·224a(런타임)·229b·235e·264·266a~c는 Task 11 E2E 라벨로 검증한다.
3. **타입 일관성**
   - `KafkaProbe.Sent`/`Rec`, `RabbitProbe.Route`/`Msg`, `RabbitProbe.route(stem, which)`는 Task 8에 정의돼 있다. Task 10·11은 이 이름을 그대로 쓴다.
   - batch-map 필드 `validation_branch`/`idempotent`/`external_calls`/`shared_overrides`는 Task 4가 산출하고 Task 6·9가 소비한다.
4. **Review Focus** 5건의 고정 테스트: `REQ-201d`(Task 3), `REQ-203e`(Task 3), `REQ-232f`(Task 9), `REQ-253c`(Task 9), `REQ-208f`(Task 4). 요구사항명세에 해당 하위 기준이 없으면 같은 REQ-ID 안에 추가한다(분모 불변).

## Execution Handoff

실행 방식은 사용자 위임에 따라 **Subagent-driven**으로 진행한다(superpowers:subagent-driven-development). 근거: 13개 task가 batch-map 스키마와 템플릿 API를 공유하며, 잘못 배포된 장벽 로직은 부정 테스트를 조용히 통과시킨다. 그래서 task마다 리뷰 게이트를 둔다.

## 부록 A. 생성 산출물 매니페스트와 sys prop 표 (단일 정본)

### A.1 테스트 패키지로 복사되는 지원 클래스

| 파일 | 출처 | 비고 |
|---|---|---|
| `BatchLauncher.java`, `Db.java` | 1차 `generate-batch-tests/templates` | `nextTid`, `redact` |
| `SchemaDb.java`, `TestSchema.java`, `MiniJson.java`, `WireMockStubs.java` | 2차 `generate-scheduled-tests/templates` | 폴백 스키마, batch-map 파싱 |
| `ListenerEnv.java`, `KafkaProbe.java`, `RabbitProbe.java`, `ListenerLauncher.java` | 3a `generate-listener-tests/templates` | 신설 |

오버라이드 jar(`docker/bbtg-override/override.jar`): 2차 `io.bbtg.override.{BbtgOverrideConfig, NoopTaskScheduler, InvokeRunner, QuartzTriggerRunner}` + 3a `ListenerIsolationConfig`.

### A.2 sys prop

| 키 | 설정 주체 | 소비자 | 기본값 |
|---|---|---|---|
| `test.listener.batch-map-dir` | run-listener-tests | ListenerEnv, ListenerLauncher | `.bbtg/artifacts/batch-map` |
| `test.listener.shared.db-url` | run-listener-tests | ListenerEnv.sharedDb | — (없으면 AssertionError) |
| `test.listener.shared.container` | run-listener-tests | 진단 메시지 | — |
| `test.listener.resources` | run-listener-tests | ListenerLauncher.registry | `batch-runs/<run>/resources.txt` |
| `test.listener.startup-allowance` | run-listener-tests(probe 값) | ListenerLauncher(리터럴과 큰 값) | 0 |
| `test.kafka.bootstrap` | run-listener-tests / run-scheduled-job | KafkaProbe | `localhost:19092` |
| `test.broker.url` | 동일 | RabbitProbe | `amqp://guest:guest@localhost:5673` |
| `test.rabbit.mgmt-url` | 동일 | RabbitProbe | `http://localhost:15673` |
| `test.rabbit.stats-interval-ms` | 동일 | RabbitProbe(management 폴백 경로) | `500` |
| `test.rabbit.ctl-argv` | run-listener-tests(`--rabbit-url`이 compose rabbitmq일 때만) | RabbitProbe(실시간 경로) | 미설정 → management 폴백 |
| `test.scheduled.extra-args` | run-scheduled-job | 2차 InvokeLauncher/ScheduledLauncher | 빈 값 |
| `test.schema.*`, `test.db.admin.*`, `test.scheduled.launcher-class` | 2차와 동일 | TestSchema, ListenerLauncher | 2차 부록 A.2 |

## 부록 B. 3-벤더 리뷰 반영 내역 (plan, 1라운드 — 2026-10-18)

Claude Sonnet 18건(approved_with_conditions), GPT(kiro gpt-5.6-terra) 4건(needs_revision), Gemini 슬롯 kiro glm-5 6건(approved_with_conditions — JSON 말미가 잘려 래퍼는 체인 실패로 보고했지만 지적 6건은 판독 가능해 채택; agy는 매번 4분 타임아웃이어서 생략).

| 지적 | 판정 | 반영 |
|---|---|---|
| GPT I1 — 오버라이드 컴파일 classpath | 수용 | Task 8 (a) 두 묶음 컴파일 + Spring jar |
| GPT I2 / Sonnet I7 — compose 정리·exit 4/130 경로 | 수용 | 소유 기반 정리 규칙, 단일 finally 순서, `--keep-infra` |
| GPT I3 — fixture 인라인 yml | 수용 | 중첩형 yml로 교체 |
| GPT I4 — 템플릿 수 | 수용 | 부록 A.1 매니페스트 10종 정본 |
| Sonnet I1 — `ReturnListener` 람다·checked 예외 | 수용 | `ReturnCallback` 오버로드, 예외 래핑 |
| Sonnet I2 — Java 16+ 문법 | 수용 | Java 8 문법 재작성 + `--release 8` 컴파일 |
| Sonnet I3 — 다중 매치·delegate | 수용 | 매치 목록 전체 처리, delegate 언래핑 |
| Sonnet I4 — Direct 컨테이너 READY | 수용 | `isRunning` + 2초 안정화, 리플렉션 실패 1회 경고 |
| Sonnet I5 — Task 8 하위 기준 테스트 부재 | 수용 | selftest (g) |
| Sonnet I6 — 203f·213b·206 | 수용 | Task 3·6 Step 1 |
| Sonnet I8 — group 예약 | 수용 | `+kafka-group:` 예약 + 이름 필터 정리 |
| Sonnet I9 — L16 범위 | 수용 | 1차 B8·docs_check 포함 |
| Sonnet I10 — 2차 템플릿 변경 미선언, 팩토리 프로퍼티 | 수용 | Task 9 Files 명시, `Configurer` 기반 팩토리, L10 consumers 단언 |
| Sonnet I11 — 시그니처 불일치 | 수용 | `group_ready(…, auto_offset_reset)`, `registry(String)`, `awaitReady(reader, allowance)` |
| Sonnet I12 / glm I1 — Task 4 필드 계약 | 수용 | Task 4 Produces 4필드 |
| Sonnet I13 — 69/69 | 수용 | Task 12 |
| Sonnet I14 — L14 실행 시점·Task 11 REQ 헤더 | 수용 | Task 4 Step 4, Task 11 헤더·순서 |
| Sonnet I15 — static yml 모호·tid 규칙 | 수용 | 경로 명시, 첫 '-' 앞 |
| Sonnet I16 — String 회신·바인딩 Rabbit 폴백 | 수용 | `PaymentResult` record, REQ-210h |
| Sonnet I17 — 세션 고유 값 | 부분 수용 | 트레일러는 "세션 제공 값"으로 일반화, venv·JAVA_HOME은 예시로 표기 |
| Sonnet I18 — 17스위트 기준 | 수용 | Global Constraints |
| glm I2 — import 목록 | 수용 | Task 9 코드 |
| glm I3 — extra-args 코드 | 수용 | Task 9 코드 |
| glm I4 — Outbox 역할 | 수용 | 2차 파이프라인(E2E-L10)로 테스트됨 — 리스너 생성 대상 아님(Task 1 트리 주석과 Task 11 L10이 이미 분리) |
| glm I5 — startup-allowance 관계 | 수용 | 리터럴과 sys prop 중 큰 값(2차 규칙과 같음, 부록 A.2) |
| glm I6 — E2E 순서 근거 | 수용 | Task 11 Step 3 |
