# 메시지 수신 트리거형(`@KafkaListener` · `@RabbitListener`) 블랙박스 테스트 지원 요구사항명세 (3a차)
> 출처(design spec): docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md
> 완료 정의(DoD): 커버리지 대상 요구사항의 **모든 수용기준 항목(a, b, c…)**이 각각 1개 이상의 통과 수용 테스트를 가진다(대상 매트릭스 전부 green).
> 번호 규칙: 1차(REQ-001~053), 2차(REQ-101~171)와 테스트명 grep이 충돌하지 않도록 3a차는 **REQ-201부터** 부여한다.
> 산출 규모: 하네스 60케이스 = 2차까지 50 + 3a차 리스너 fixture 10. selftest 19스위트 = 2차까지 17 + 3a차 2.
> 테스트명 규칙
> - selftest `check(...)` 이름: `REQ-2xx[a-z]: <설명>`
> - 하네스 케이스: 부록 A의 번호(`#n`)
> - E2E: `E2E-L<n>`의 단언 라벨에 REQ-ID를 포함한다
> - 생성된 Java 테스트: `@DisplayName("REQ-2xx: …")`를 붙이지 않는다. 생성물은 사용자 SUT용 산출물이므로, 추적은 E2E 단언 라벨이 맡는다

## 요구사항 목록

### A. 탐지 (`inspect-batch --listener`)

### REQ-201 — Kafka 리스너 진입점 탐지
- 유형: Functional / 우선순위: Must
- 설명: `@KafkaListener` 메서드(클래스 수준 `@KafkaListener` + `@KafkaHandler` 포함)를 `kind=message_listener`, `broker=kafka` 진입점으로 등재한다.
- 수용기준:
  - (a) Given fixture `tests/springboot-listener`, When `inspect-batch --path . --list`, Then Kafka 리스너 6건(`OrderEventListener#onOrderCreated`, `PaymentListener#onPayment`, `StatsListener#onPageView`, `AuditListener#onAudit`, `CouponListener#onCoupon`, `SlowListener#onSlow`)이 `message_listener`로 출력되고 exit 0이다.
  - (b) Given 클래스 수준 `@KafkaListener(topics="t")` + `@KafkaHandler` 메서드 2개(정적 소스), Then 진입점 2건으로 나뉘고 둘 다 `destination.name == "t"`이며, `competing_peers`가 비어 있다.
  - (c) Given `--listener com.example.order.listener.OrderEventListener#onOrderCreated`, Then batch-map에 `file_stem == "order-event-listener-on-order-created"`, `pascal_name == "OrderEventListenerOnOrderCreated"`, `start_method.signature`가 기록된다.
  - (d) Given `topics = {"m1", "m2"}`(정적 소스 `MultiTopic`), Then `destination.name == "m1"`, `destination.extra_topics == ["m2"]`.
- 검증 레벨: 하네스(#1, #2) + selftest

### REQ-202 — Rabbit 리스너 진입점 탐지와 route
- 유형: Functional / 우선순위: Must
- 설명: `@RabbitListener`를 `broker=rabbitmq` 진입점으로 등재하고 입력·DLQ·회신 route를 `rabbit.routes`에 기록한다.
- 수용기준:
  - (a) Given fixture, When `--list`, Then `InventoryListener#onStock`, `TallyListener#onTally`, `SlowRabbitListener#onSlow`가 `message_listener`/`rabbitmq`로 출력된다.
  - (b) Given `bindings=@QueueBinding(value=@Queue("${app.rabbit.stock-queue}", arguments=…), exchange=@Exchange(value="inventory", type="topic"), key="stock.updated")`, Then `rabbit.routes.input == {exchange:"inventory", exchange_type:"topic", routing_key:"stock.updated", queue:<해석값>}`이고 `queue_arguments`에 `x-dead-letter-exchange`가 들어간다. `rabbit.routes.dlq`는 DLX exchange와 dead-letter routing key로 채워진다.
  - (c) Given `queuesToDeclare = @Queue("${app.rabbit.tally-queue}")`(fixture `TallyListener`) 또는 `queues = "…"`만 있음, Then `routes.input.exchange == ""`, `routing_key == <큐 이름>`.
  - (d) Given `@SendTo("replyQueue")`(기본 exchange 출력, 정적 소스 `DefaultExchangeReply`), Then `routes.reply.observe == "unsupported"`와 경고가 기록된다.
- 검증 레벨: 하네스(#5) + selftest

### REQ-203 — 목적지·consumer group 해석과 fail-closed
- 유형: Functional / 우선순위: Must
- 설명: 목적지와 group을 해석하고 출처를 기록한다. 해석할 수 없으면 생성을 거부한다.
- 수용기준:
  - (a) Given `topics="${app.kafka.order-topic}"` + `application.yml`의 `app.kafka.order-topic: orders`, Then `destination == {name:"orders", externalized:true, property:"app.kafka.order-topic", source:"application"}`.
  - (b) Given `topics="payments"`, Then `externalized == false`.
  - (c) group 우선순위는 `groupId` 속성 → `id` 속성 → `spring.kafka.consumer.group-id`이다. selftest 3건에서 각각 `group.source == "groupId"|"id"|"consumer-group-id"`로 기록된다.
  - (d) Given `groupId="${missing.group}"`이고 값이 어디에도 없음(정적 소스), Then `generation == "unsupported"`이고 사유에 `missing.group`이 들어간다. 해당 진입점은 `plan-tests`가 케이스를 만들지 않는다.
  - (e) Given `groupId="g-attr"`와 `properties="group.id=g-prop"`가 함께 있음(정적 소스 `GroupPropListener`), Then `group.id == "g-attr"`, `source == "groupId"`.
  - (f) group별 실효 `auto.offset.reset`(리스너 `properties` > `spring.kafka.consumer.auto-offset-reset` > 기본 `latest`)을 `group.auto_offset_reset`에 기록한다.
- 검증 레벨: selftest + 하네스(#2, #3)

### REQ-204 — 설정 해석 우선순위 (`--spring-profile`, `--prop`)
- 유형: Functional / 우선순위: Must
- 설명: 우선순위는 `--prop` > `application-<p>` (뒤 프로필 우선) > `application` > 플레이스홀더 기본값이다.
- 수용기준:
  - (a) Given `application.yml`에 `a.t: base`, `application-dev.yml`에 `a.t: dev`, When `--spring-profile dev`, Then `name == "dev"`, `source == "profile:dev"`.
  - (b) Given (a) + `--prop a.t=cli`, Then `name == "cli"`, `source == "prop"`.
  - (c) Given `${a.t:fallback}`이고 파일에 값 없음, Then `name == "fallback"`, `source == "default"`.
  - (d) Given `--listener-isolation`을 `--listener` 없이 사용, Then exit 2.
- 검증 레벨: selftest

### REQ-205 — 오류 처리 탐지
- 유형: Functional / 우선순위: Must
- 설명: Kafka `DefaultErrorHandler`/`DeadLetterPublishingRecoverer`/백오프/non-retryable, Rabbit 재시도 인터셉터·recoverer·DLX를 `error_handling`에 기록한다.
- 수용기준:
  - (a) Given fixture `OrderEventListener`(전역 `DefaultErrorHandler` 빈 `FixedBackOff(200, 2)`), Then `error_handling.handler == "DefaultErrorHandler"`, `backoff == {kind:"fixed", interval_ms:200, max_attempts:3}`, `dlt.topic == "orders.DLT"`, `non_retryable`에 `InvalidOrderException`이 있다. `max_attempts`는 **총 시도 수**(`FixedBackOff`의 재시도 횟수 + 1)다. 같은 빈이 적용되는 `PaymentListener`도 `max_attempts == 3`, `dlt.topic == "payments.DLT"`이다.
  - (b) Given 목적지 리졸버 람다를 가진 `DeadLetterPublishingRecoverer`(정적 소스), Then `dlt.topic == "unknown"`과 경고가 기록된다.
  - (c) Given fixture `InventoryListener`, Then `error_handling.retry.max_attempts == 3`, `recoverer == "RejectAndDontRequeueRecoverer"`, DLQ route가 기록된다.
- 검증 레벨: selftest + 하네스(#2, #5)

### REQ-206 — 회신(`@SendTo`) 탐지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture `PaymentListener`, Then `reply.destination == "payment-results"`.
- 검증 레벨: 하네스(#3)

### REQ-207 — 직렬화 탐지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `value-deserializer: ErrorHandlingDeserializer` + delegate `JsonDeserializer`, Then `serialization == {format:"json", error_handling_deserializer:true}`.
  - (b) Given `StringDeserializer`, Then `format == "string"`.
  - (c) Given `JsonDeserializer`에 기본 타입이 없고 type header를 쓰는 설정(selftest), Then `type_header`에 DTO FQN 문자열이 기록된다.
  - (d) Given Rabbit `Jackson2JsonMessageConverter` 빈, Then `format == "json"`.
- 검증 레벨: selftest + 하네스(#2)

### REQ-208 — tid 상관 판정
- 유형: Functional / 우선순위: Must
- 설명: `correlation.mode`를 `payload_field|numeric_range|none|uncertain` 중 하나로 판정한다.
- 수용기준:
  - (a) Given `OrderCreated{String orderId, BigDecimal amount}`이고 `orderId`가 mapper insert 인자로 흐름, Then `mode == "payload_field"`, `field == "orderId"`.
  - (b) Given `Long orderId`만 있고 컬럼이 `BIGINT`(selftest), Then `mode == "numeric_range"`. Given `Integer id` 또는 `INT` 컬럼, Then `mode == "none"`과 경고.
  - (c) Given `UPDATE PAGE_STATS SET view_count = view_count + 1 WHERE day = ?`이고 키가 상관 필드에서 오지 않음(fixture `StatsListener`), Then `mode == "none"`. Given upsert 증감 `INSERT … ON DUPLICATE KEY UPDATE cnt = cnt + 1`(fixture `TallyListener`), Then 키 출처와 무관하게 `mode == "none"`. Given 상관 후보 필드가 SELECT에만 쓰임, Then `mode == "uncertain"`.
  - (d) Given 페이로드가 `String`이고 본문에 `objectMapper.readValue(payload, X.class)`가 있음, Then X의 필드에서 후보를 찾는다.
  - (f) Given 상관 후보 필드의 DB 컬럼이 `VARCHAR(20)`(tid + 접미사 21자 미만 수용), Then 그 필드를 건너뛰고 경고하며, 다른 후보가 없으면 `none`이다.
- 검증 레벨: selftest + 하네스(#2, #4)

### REQ-209 — 완료 모드 판정
- 유형: Functional / 우선순위: Must
- 설명: spec §2.2·§2.3 표대로 `completion.mode`를 정한다.
- 수용기준:
  - (a) Given 기본 설정 리스너, Then `offset_commit`.
  - (b) Given `@RetryableTopic(dltTopicSuffix="-dlt")`(fixture `CouponListener`), Then `terminal_topic`이고 `dlt.topic == "coupons-dlt"`.
  - (c) Given `@Async` 리스너, `Acknowledgment`를 실행기에 넘기는 리스너, `enable.auto.commit=true`(정적 소스 각 1건), Then 셋 다 `poll_only`.
  - (d) Given `AckMode.COUNT_TIME`(selftest), Then `offset_commit`이고 `completion.extra_timeout_ms == 5000`.
  - (e) Given Rabbit `ackMode="NONE"`(selftest), Then `poll_only`.
  - (f) Given `assignmentCommitOption = NEVER` 설정(selftest), Then 경고 "준비 게이트 휴리스틱"이 기록된다.
  - (g) Given `AckMode.MANUAL`/`MANUAL_IMMEDIATE`이고 본문에서 동기적으로 `ack.acknowledge()`(selftest), Then `offset_commit`이고 경고 "ack 미호출 가능성"이 기록된다.
  - (h) Given `AckMode.TIME` 또는 `AckMode.COUNT`(selftest 각 1건), Then `offset_commit`이고 `extra_timeout_ms == 5000`(ackTime 리터럴이 있으면 그 값).
  - (i) Given Rabbit `ackMode = "MANUAL"`이고 `Channel.basicAck`를 실행기·`@Async` 메서드에 위임(selftest), Then `poll_only`.
- 검증 레벨: selftest + 하네스(#6)

### REQ-210 — 격리 모드 선택
- 유형: Functional / 우선순위: Must
- 설명: spec §3.1 표대로 `isolation.mode`를 정한다.
- 수용기준:
  - (a) Given `correlation.mode ∈ {payload_field, numeric_range}`이고 `competing_peers`가 비어 있음, Then `shared_correlated`. 경쟁 소비자가 있으면 REQ-211c를 따른다.
  - (b) Given 상관 `none` + 목적지 외부화 + `listener-startup.json`의 `injection_ok == true && isolation_ok == true`(fixture `StatsListener`), Then `isolated_instance`.
  - (c) Given (b)인데 `isolation_ok == false`(selftest), Then `serialized`.
  - (d) Given 상관 `none` + 하드코딩 목적지(fixture `AuditListener`), Then `serialized`.
  - (e) Given `listener-startup.json`이 없음, Then `injection.supported == "unknown"` + 경고. 상관 `none`이면 `serialized`.
  - (f) 강제 표(`--listener-isolation`):

    | 강제값 | 조건 충족 | 조건 불충족 |
    |---|---|---|
    | `serialized` | 적용, 경고 없음 | 적용, 경고 없음. 단 경쟁 소비자가 있으면 `generation=unsupported` 유지 + 경고 |
    | `isolated_instance` | 적용 | 적용 + 경고 "조건 불충족(<사유>)" |
    | `shared_correlated` | 적용 | 적용 + 경고 "상관 없음 — 거짓 실패 가능". 경쟁 소비자가 있으면 거부(exit 2) |
  - (g) Given `correlation.mode == uncertain`, Then batch-map `isolation.mode == "serialized"`, `isolation.pending_choice == true`이다. 지시서 B4 확인 질문에서 바꿀 수 있다.
  - (h) Given `@QueueBinding` 기반 Rabbit 리스너이고 상관 `none`(selftest), Then `isolated_instance`가 아니라 `serialized`이고 사유에 "공유 exchange 바인딩"이 들어간다.
- 검증 레벨: selftest + 하네스(#2, #4)

### REQ-211 — 경쟁 소비자 처리
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 같은 토픽·같은 group의 두 메서드(정적 소스), Then 서로를 `competing_peers[]`에 기록한다.
  - (b) Given 같은 큐를 소비하는 두 Rabbit 메서드(정적 소스), Then 동일하게 기록한다.
  - (c) Given 경쟁 소비자 + 목적지 외부화 + `isolation_ok`, Then `isolated_instance`. Given 그 밖의 경우, Then `generation == "unsupported"`이고 사유에 "경쟁 소비자"가 들어간다.
- 검증 레벨: selftest + E2E-L14

### REQ-212 — fanout 동료 기록
- 유형: Functional / 우선순위: Should(정적 기록·계획만 대상. 런타임 검증은 REQ-273으로 연기)
- 수용기준:
  - (a) Given 같은 토픽·다른 group의 두 리스너(selftest), Then `fanout_peers[]`에 기록하고, `plan-tests`가 `fanout_<method>` 케이스를 제안한다.
- 검증 레벨: selftest

### REQ-213 — JMS/SQS 정적 탐지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `@JmsListener(destination="legacy")`, `@SqsListener("q")`(정적 소스), When `--list`, Then `broker == "jms"|"sqs"`, `runtime_verified == false`, `generation == "unsupported"`.
  - (b) When `plan-tests --entry-kind listener`, Then 케이스 표를 출력하되 각 케이스에 `generation: unsupported`가 붙는다.
- 검증 레벨: selftest + E2E-L14

### REQ-214 — 미지원 형태 표시
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `topicPattern`, `topicPartitions`, 배치 리스너(`List<…>` 파라미터), Kafka Streams(`@EnableKafkaStreams` + `KStream` 빈)(정적 소스), Then 각각 `generation == "unsupported"`와 사유가 기록되고 `--list`에 나타난다.
  - (b) Given Spring Cloud Stream 함수형 바인딩(`@Bean Consumer<…>` + `spring.cloud.stream.bindings.*`), Reactor Kafka(`KafkaReceiver`)(정적 소스), Then `--list`에 `unsupported`로 등재된다. Given `spring.kafka.producer.transaction-id-prefix`, Then 해당 앱 리스너 batch-map `warnings`에 "Kafka 트랜잭션 — 원자성은 검증하지 않음"이 들어간다.
- 검증 레벨: selftest + E2E-L14

### REQ-215 — `--list` 계약과 EntryPoint 모델
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `index.json`의 `kinds`에 `message_listener: 9`가 있다(fixture). 1·2차 kind 집계는 그대로다.
  - (b) `--list`의 리스너 행 열은 kind, name, broker, destination, isolation.mode, completion.mode, runtime_verified다.
  - (c) `common_lib.entry_point.load_batch_map`은 `kind == "message_listener"` map에서 `StartMethod(role="listener")` 1개를 만들고, 저장된 `file_stem`/`pascal_name`을 쓴다.
  - (d) 1차 계약을 유지한다: 진입점이 하나도 없을 때만 exit 2이고, 리스너만 있어도 exit 0이다.
- 검증 레벨: selftest + 하네스(#1)

### REQ-216 — 동거 작업과 병렬 안전 판정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture(`OutboxPublisher` `@Scheduled` 공존), Then 리스너 batch-map `coexisting[]`에 그 스케줄 작업이 들어가고 `shared_overrides[]`에 `--app.outbox.cron=-`가 들어간다.
  - (b) verdict 매핑: `shared_correlated` → `partitioned`, `isolated_instance` → `partitioned`, `serialized` → `shared_scan`.
- 검증 레벨: selftest + 하네스(#2)

### B. 환경 (`prepare-test-env`)

### REQ-217 — 브로커 compose 서비스 블록
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Kafka 의존 프로젝트, Then 산출물에 `kafka` 서비스가 생긴다: `apache/kafka:3.8.0`, KRaft 단일 노드, `INTERNAL://kafka:9092`·`EXTERNAL://localhost:19092`, `KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS: 0`, healthcheck 포함.
  - (b) Given Rabbit 의존, Then `rabbitmq:3.13-management` 서비스가 생긴다. `RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS`에 `collect_statistics_interval 500`이 들어가고, 포트는 5673·15673이다.
  - (c) `--kafka-host-port`/`--rabbit-host-port`/`--rabbit-mgmt-host-port`로 포트를 바꿀 수 있다.
- 검증 레벨: selftest + 하네스(#7)

### REQ-218 — 리스너 서비스와 스케줄 서비스의 브로커 환경
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `listener` 서비스는 원래 entrypoint를 쓰고 `profiles: [listener]`, 브로커 `depends_on`, `SPRING_KAFKA_BOOTSTRAP_SERVERS: kafka:9092`, `SPRING_RABBITMQ_HOST: rabbitmq`를 가진다.
  - (b) `listener-isolated`는 PropertiesLauncher entrypoint와 `./bbtg-override:/bbtg:ro`를 가진다.
  - (c) 브로커가 탐지되면 2차 `scheduled`/`scheduled-inject` 서비스에도 같은 브로커 환경과 `depends_on`이 붙는다.
  - (d) Rabbit 접속 키가 `spring.rabbitmq.addresses`이면 `SPRING_RABBITMQ_ADDRESSES`를 쓴다. Kafka 키가 consumer/producer로 나뉘어 있으면 `brokers[].app_config_keys[]`의 모든 키를 덮는다.
- 검증 레벨: selftest + 하네스(#7)

### C. 지원 클래스·오버라이드 (`generate-listener-tests/templates`)

### REQ-219 — `KafkaProbe.send`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 모든 레코드에 `bbtg-tid: <tid>` 헤더가 붙는다. 사용자 헤더와 함께 보낸다.
  - (b) 런타임: 동기 전송(`acks=all`) 후 `Sent{topic, partition, offset}`을 돌려준다(E2E-L3 단언 라벨 `REQ-219b`).
  - (c) `serialization.type_header`가 있으면 `__TypeId__` 헤더를 붙인다.
- 검증 레벨: selftest(dry-run) + E2E-L3

### REQ-220 — Kafka 완료 장벽 `awaitProcessed`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 커밋 오프셋이 `sent.offset + 1` 이상이 되면 반환한다.
  - (b) 타임아웃이면 `AssertionError`를 던진다. 메시지에 `처리 미완료`, topic, partition, offset, committed, group, group 상태(state, members)가 들어가고, sys prop `test.listener.shared.container`가 있으면 그 컨테이너의 `docker inspect` State(`Status`, `ExitCode`, `OOMKilled`)도 들어간다. 판정은 `KafkaProbe.timeoutMessage(...)` 순수 함수 selftest로 한다.
  - (c) 런타임: SlowListener(3초 지연)에서 `awaitProcessed` 직후 DB가 1건이다. 장벽 없이 즉시 조회하면 0건임을 같은 테스트가 먼저 확인한다. 10회 반복해 오판 0이다.
- 검증 레벨: selftest + E2E-L11

### REQ-221 — `KafkaProbe.subscribe`와 수신 단언
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `assign` + `endOffsets` 즉시 조회 + 명시 `seek`을 쓰고, `seekToEnd`는 쓰지 않는다(소스 정적 검사 selftest). `group.id`는 주지 않는다.
  - (b) 런타임: 구독 대상 토픽이 없으면 생성하고 시작 오프셋을 0으로 둔다(E2E-L4 회신 토픽, 라벨 `REQ-221b`).
  - (c) `awaitRecord(pred, timeout)`가 타임아웃되면 `AssertionError("메시지 미수신: topic=… seen=<n>")`. 메시지 형식은 `KafkaProbe.missMessage(...)` 순수 함수 selftest로, 실제 타임아웃은 E2E-L18 diagnostic(`KafkaMissDiagnosticTest`) 라벨 `REQ-221c`로 검증한다.
  - (d) `recordsWithTid(quiet)`는 헤더나 값에 tid가 들어간 레코드만 돌려준다. 필터는 `KafkaProbe.hasTid(Rec, tid)` 순수 함수 selftest, 수신은 E2E-L3(DLT) 라벨 `REQ-221d`로 검증한다.
- 검증 레벨: selftest + E2E-L3·L4

### REQ-222 — `RabbitProbe.publish` (mandatory + confirm)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `mandatory=true`, `ReturnListener`, `confirmSelect` + `waitForConfirmsOrDie`를 쓴다(소스 검사 selftest).
  - (b) 런타임: 존재하지 않는 routing key로 발행하면 장벽·DB 단언 전에 `AssertionError("unroutable…")`이 난다.
  - (c) `bbtg-tid` 헤더가 붙는다.
- 검증 레벨: selftest + E2E-L18

### REQ-223 — Rabbit 완료 장벽 `awaitProcessed`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a0) **실시간 경로(기본, 구현 중 개정 — E2E 실측에서 management `messages_unacknowledged`가 약 5초 단위 표본 집계라 진단 10회 중 3회만 맞음)**: 브로커가 compose `rabbitmq` 서비스이면(실행기가 `--rabbit-url` 호스트가 localhost/127.0.0.1이고 포트가 그 서비스의 published AMQP 포트와 같을 때만 sys prop `test.rabbit.ctl-argv`를 넘긴다) 장벽은 표본마다 `docker compose … exec -T rabbitmq rabbitmqctl list_queues -q -p <vhost> name messages_ready messages_unacknowledged consumers`로 큐 프로세스 상태를 직접 읽는다. confirm 뒤 `ready == 0 && unacked == 0`인 표본이 연속 2회 나오면 반환한다(`drained(samples, t0, 0)`). 지연 통계가 없으므로 confirm 후 대기는 두지 않는다. 판정 selftest: `parseCtlQueue` 파서와 interval 0 판정. 조건이 맞지 않으면 sys prop을 넘기지 않고 경고하며, 아래 (a) 폴백 경로를 쓴다.
  - (a) **management 폴백 경로**: confirm 후 최소 1초를 기다린 뒤 표본을 모은다. 표본은 `{clientTimeMs, ready(passive declare), unacked(management)}`다. ready가 처음 0이 된 클라이언트 시각을 t0라 한다. **`clientTimeMs ≥ t0 + 통계 간격`**이고 `ready == 0 && unacked == 0`인 표본이, 서로 통계 간격 이상 떨어져 2회 연속 나오면 반환한다. management 응답에는 통계 갱신 시각 필드가 없으므로, 표본 시각은 클라이언트 수신 시각으로 정의한다. 판정 함수 `RabbitProbe.drained(samples, t0, intervalMs)` selftest 표 5건: 지연 표본 무시, 연속 2회, 중간 비0 리셋, t0 이전 무시, 간격 미달 연속.
  - (b) 타임아웃 메시지에 `consumers`와 `messages_unacknowledged`가 들어간다. 소비자가 0이면 "리스너 미기동"이 들어간다.
  - (c) 런타임: SlowRabbitListener에서 REQ-220(c)와 같은 10회 오판 0.
  - (d) 통계 간격은 sys prop `test.rabbit.stats-interval-ms`(기본 500)로 받는다(폴백 경로 전용).
  - (e) 실행기는 `--rabbit-url`이 compose rabbitmq를 가리키지 않으면 `test.rabbit.ctl-argv`를 넘기지 않고 경고한다(run-listener-tests selftest 두 분기).
- 검증 레벨: selftest + E2E-L11

### REQ-224 — `RabbitProbe.subscribe(Route)`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 임시 `bbtg-probe-<tid>-<n>` 큐(`exclusive`, `autoDelete`)를 route exchange에 같은 routing key·바인딩 인자로 바인딩한다. 원본 큐를 직접 소비하지 않는다. 바인딩 인자 조립은 `RabbitProbe.bindingFor(Route)` 순수 함수 selftest로, 실제 수신은 E2E-L5 라벨 `REQ-224a`로 검증한다.
  - (b) 기본 exchange route에 `subscribe`하면 `IllegalStateException("기본 exchange 출력 관측 미지원")`을 던진다.
  - (c) 런타임: DLQ route 구독으로 invalid 메시지의 tid 헤더를 수신한다.
- 검증 레벨: selftest + E2E-L5

### REQ-225 — `ListenerEnv`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `ListenerEnv.entry/group/destination`과 `RabbitProbe.route`는 `test.listener.batch-map-dir`의 `<stem>.json`에서 읽는다. `ListenerEnv`는 Kafka·Rabbit 클라이언트 없이 컴파일된다(구현 중 Ruling — 브로커별 복사).
  - (b) `sharedDb()`는 `test.listener.shared.db-url`에 접속한다. 값이 없으면 `AssertionError("공유 SUT 미기동 — run-listener-tests 로 실행")`.
  - (c) `kafkaBootstrap()`은 `test.kafka.bootstrap`, `rabbitUri()`는 `test.broker.url`, `rabbitMgmtUri()`는 `test.rabbit.mgmt-url`을 읽는다(2차까지의 키 재사용).
  - (d) `numericId(tid, n)`은 `Math.floorMod(tid.hashCode(), 1_000_000_000L) * 1000 + n`과 같다. `0 ≤ n < 1000`이 아니면 `IllegalArgumentException`을 던진다.
- 검증 레벨: selftest

### REQ-226 — `ListenerLauncher.startIsolated`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 목적지 `<원래>.<tid>`를 만들기 **전에** `resources.txt`에 `+kafka-topic:`/`+rabbit-queue:`를 예약한다. 정적으로 아는 파생 DLT 이름도 예약한다.
  - (b) Rabbit은 원래 큐의 `queue_arguments`를 복사해 선언한다.
  - (c) 조립 인자에 `--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.ListenerIsolationConfig`, `--bbtg.invoke.target=none`, `--bbtg.invoke.exit=false`, `--bbtg.listener.target=…`, `--bbtg.listener.group-suffix=.<tid>`, `--<목적지 프로퍼티>=<원래>.<tid>`, `--spring.kafka.consumer.auto-offset-reset=earliest`가 들어간다(`--dry-run` selftest).
  - (d) 준비 대기 함수 `ListenerLauncher.awaitReady(BufferedReader log, Duration allowance)`(순수 함수 selftest): `BBTG_LISTENER_READY … assigned=n`이면 반환한다. `result=ERROR exception=ListenerNotFound`이면 `AssertionError("폴백 대상 미매칭: candidates=…")`를, allowance를 넘기면 `AssertionError("폴백 인스턴스 미준비: allowance=…s")`를 던진다. `startIsolated`는 이 오류를 던지기 전에 close 경로로 정리한다.
  - (e) `resources.txt`는 append-only `+`/`-` 로그다. 각 줄 append를 JVM 전역 `ReentrantLock` + `FileChannel.lock()`으로 직렬화한다. selftest: JVM 2개 × 스레드 8개가 예약·해제 400줄을 섞어 쓴 뒤 줄 손상 0이고, 상쇄 잔존 집합이 기대값과 같다.
- 검증 레벨: selftest + E2E-L6·L7

### REQ-227 — `ListenerLauncher.close`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `docker stop -t 10` → `docker rm` → 이름에 `.<tid>`가 들어간 토픽·큐 삭제 → group 삭제(500ms × 최대 20회 재시도) → 레지스트리 `-` 순서를 지킨다(dry-run 순서 출력).
  - (b) 두 번 호출해도 안전하다.
  - (c) 런타임: 반복 후 `.T<runId>` 토픽·group·큐가 0건이다.
  - (d) 회신·DLT 목적지가 하드코딩된 공유 목적지(이름에 `.<tid>`가 없음)이면 삭제하지 않는다(dry-run 삭제 목록 selftest).
- 검증 레벨: selftest + E2E-L6·L7

### REQ-228 — `ListenerIsolationConfig`: 비대상 컨테이너 기동 차단
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `SmartLifecycle` phase가 `Integer.MAX_VALUE - 1000`이다. `start()`에서 Kafka·Rabbit 레지스트리의 컨테이너와 컨테이너 빈 중 비대상을 `setAutoStartup(false)`로 바꾼다. selftest는 최소 Spring 컨텍스트 + spring-kafka 레지스트리, 브로커 없이 실행한다.
  - (b) 대상은 리스너 `id` 또는 handler 메서드의 `선언 클래스 FQN#메서드`로 매칭한다(selftest 2건).
  - (c) Kafka·Rabbit 클래스는 리플렉션으로만 참조한다. Kafka만 있는 classpath, Rabbit만 있는 classpath 모두에서 컴파일·기동된다.
  - (d) 런타임: 폴백 테스트가 도는 동안 공유 SUT의 `stats-svc` group 멤버 수가 변하지 않는다.
- 검증 레벨: selftest + E2E-L6

### REQ-229 — `ListenerIsolationConfig`: 대상 group·위치·준비 신호
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 대상 Kafka 컨테이너 기동 전에 `containerProperties.groupId`를 **`<원래>.<tid>`**(`--bbtg.listener.group-suffix=.<tid>`를 그대로 이어 붙인 값, 정식 표기)로 바꾼다. 리스너 수준 `auto.offset.reset`가 있으면 `earliest`로 덮는다(selftest에서 값 확인).
  - (b) 런타임: 할당 파티션이 비지 않으면(Kafka), 또는 활성 소비자가 1 이상이면(Rabbit) `BBTG_LISTENER_READY target=… group=… assigned=<n>`을 1줄 찍는다(E2E-L6·L7 라벨 `REQ-229b`).
  - (c) 30초 안에 대상을 매칭하지 못하면 `result=ERROR exception=ListenerNotFound candidates=…`를 찍고 exit 3.
- 검증 레벨: selftest + E2E-L6

### D. 실행기 (`run-listener-tests`)

### REQ-230 — CLI 계약
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 2차 `run-scheduled-job`의 공통 인자를 받고, `--kafka-bootstrap --rabbit-url --rabbit-mgmt-url --ready-timeout --no-shared --allow-external-broker --precreate-topics/--no-precreate-topics --prop` 를 추가로 받는다.
  - (b) exit code는 0(green)/1(테스트 실패, 실행 중 공유 SUT 종료 포함)/3(precheck·준비 실패, 예기치 않은 예외 — teardown 후)/4(누수)/130(중단)이다.
  - (c) 테스트 JVM에 sys prop `test.listener.batch-map-dir`, `test.listener.shared.db-url`, `test.listener.shared.container`, `test.kafka.bootstrap`, `test.broker.url`, `test.rabbit.mgmt-url`, `test.rabbit.stats-interval-ms`, `test.schema.*`, `test.listener.resources`를 넘긴다(selftest 명령 조립).
- 검증 레벨: selftest

### REQ-231 — 공유 SUT 수명주기
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 순서: run 스키마 `<base>_T<runId>shr` 생성(레지스트리 `+`) → `docker compose run -d --name bbtg-<RUN>-listener --label bbtg.run=<RUN> … listener --spring.datasource.url=<run 스키마> <무력화 인자> <--prop 값>` → 준비 게이트 → 테스트 → `docker stop -t 10` → `docker rm` → 스키마 DROP(`-`). 가짜 docker selftest로 순서를 확인한다.
  - (b) `--no-shared`인데 공유 모드 테스트 클래스가 있으면 exit 3.
  - (c) 공유 SUT 컨테이너가 테스트 중 종료되면, 실행기가 종료 시 컨테이너 exit code와 `OOMKilled` 상태를 보고하고, 테스트가 green이어도 exit 1로 끝낸다(selftest).
  - (d) 공유 SUT 기동 인자는 모든 공유 모드 batch-map의 `shared_overrides[]` 합집합(중복 제거)과 `--prop` 값을 포함한다(fixture: `--app.outbox.cron=-`).
- 검증 레벨: selftest + E2E-L2

### REQ-232 — 준비 게이트
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Kafka: group 상태가 `Stable`이고 구독 토픽의 모든 파티션이 멤버에게 할당돼 있어야 한다. 추가로 `group.auto_offset_reset`이 `"latest"`(또는 정적으로 정하지 못한 `"unknown"` — 보수적으로 latest로 본다)이면 모든 파티션의 `CURRENT-OFFSET != "-"`까지 요구한다(spring-kafka `LATEST_ONLY_NO_TX`는 latest일 때만 할당 시 위치를 커밋한다). `earliest`면 할당까지만 본다(유실 위험 없음). 파서·판정 selftest 5건: 미할당, latest + `-` 존재, latest + 모두 숫자, earliest + `-`, group 없음.
  - (b) Rabbit: 대상 큐마다 `consumers ≥ 1`.
  - (c) `--ready-timeout` 초과 시 exit 3, 미준비 group/큐 목록, 로그 tail, 컨테이너·run 스키마 정리(잔존 0).
  - (d) 런타임: 병렬 5회 반복에서 각 run의 첫 테스트 메시지 유실이 0이다. `shared_ready_seconds`를 기록한다.
  - (e) 다중 토픽 진입점은 `destination.name` + `extra_topics` 모든 토픽의 파티션을 본다(selftest).
  - (f) 게이트 루프 중 공유 SUT 컨테이너 상태가 `exited`이면 시한을 기다리지 않고 즉시 exit 3이다. 출력에는 exit code와 로그 tail이 들어간다(selftest).
- 검증 레벨: selftest + E2E-L9·L19

### REQ-233 — precheck
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) compose 서비스 `listener`(필수), `listener-isolated`(폴백 테스트가 있을 때), 브로커 서비스가 없으면 exit 3.
  - (b) 브로커 호스트 포트 불통, management API 무응답, 스키마 생성 권한 없음이면 exit 3.
  - (c) `--kafka-bootstrap`이 compose `kafka` 포트가 아니면 경고, `--allow-external-broker`가 없으면 exit 3.
  - (d) 공유 모드 group에 LAG > 0인 커밋 오프셋이 있으면 exit 3("이전 메시지 잔존").
  - (e) `--precreate-topics`(기본 on)이면 auto-create 설정과 무관하게 입력·DLT·회신 토픽을 멱등 생성한다(`kafka-topics.sh --create --if-not-exists`, 절대경로 `/opt/kafka/bin`, `--bootstrap-server localhost:9092`). 정적 브로커 설정은 `--entity-default`로 보이지 않으므로 설정 조회 결과에 의존하지 않는다. 생성 결과가 `Created`인 토픽만 레지스트리에 `+kafka-topic:`으로 기록하고 종료 시 삭제한다. 이미 있던 토픽은 건드리지 않는다.
- 검증 레벨: selftest + E2E-L19

### REQ-234 — `--build-override`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 2차 오버라이드 소스에 `ListenerIsolationConfig`를 더해 `docker/bbtg-override/override.jar`를 만든다.
  - (b) Kafka·Rabbit jar가 없는 classpath에서도 컴파일된다(selftest).
- 검증 레벨: selftest

### REQ-235 — `--probe-startup`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `listener-startup.json`에 `injection_ok`, `isolation_ok`, `shared_ready_seconds`, `isolated_ready_seconds`, `grant_ok`, `recommended_allowance_seconds`를 기록한다.
  - (b) `isolation_ok`는 프로브 전후 공유 group 멤버 수와 공유 Rabbit 큐 consumers 수가 같고, 대상이 정식 표기로 소비할 때만 true다 — Kafka는 대상 group 이름이 `<원래>.<프로브 tid>`(멤버 ≥ 1), Rabbit은 큐 `<원래>.<프로브 tid>`의 consumers ≥ 1이고 원래 큐 consumers가 늘지 않아야 한다. 비교할 공유 group·큐가 하나도 없으면(증거 없음) false다.
  - (e) 런타임: E2E-L2 pre-step 산출 `listener-startup.json`에 (a)의 6개 필드가 있고 `isolation_ok == true`다(라벨 `REQ-235e`).
  - (c) 비-Boot jar이면 `injection_ok=false, isolation_ok=false`, exit 0. Boot인데 폴백 기동이 실패하면 exit 3.
  - (d) `recommended_allowance_seconds = clamp(ceil(isolated_ready_seconds × 2 × (1 + 병렬도/4)), 10, 120)`.
- 검증 레벨: selftest + E2E-L2(pre-step)

### REQ-236 — 누수 검사 (exit 4)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 정상 종료 후 이 run의 컨테이너(label), 스키마(2차 규칙), 이름에 `.T<runId>`가 들어간 토픽·group·큐, `bbtg-probe-T<runId>` 큐를 검사한다. 남은 것이 있으면 exit 4이고 목록을 출력하며 삭제하지 않는다.
  - (b) 다른 run-id의 자원은 보지 않는다(selftest: 다른 runId 이름이 섞인 목록).
  - (c) 런타임: diagnostic 테스트가 close를 우회해 토픽을 남기면 exit 4와 이름이 나온다.
- 검증 레벨: selftest + E2E-L13

### REQ-237 — 중단 시 정리
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) SIGINT/SIGTERM/테스트 타임아웃에서는 프로세스 그룹 kill → 컨테이너 정리 → `resources.txt` 잔존 브로커 자원 삭제 → 레지스트리 스키마 DROP → exit ≠ 0 순서를 따른다.
  - (b) 런타임: 실행 중 SIGINT를 보낸 뒤 컨테이너·스키마·토픽·group·큐 잔존이 0이다.
- 검증 레벨: selftest + E2E-L12

### REQ-238 — 공통 코드 이동과 2차 불변
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) 스키마 레지스트리, 누수 검사, SIGINT 정리, override 빌드 함수(plan Task 9 목록)를 `common_lib/run_resources.py`로 옮긴 뒤에도, `run-scheduled-job`·`generate-scheduled-tests` selftest의 기존 체크가 전부 통과한다(착수 시 기준: run-scheduled-job 80 passed + 1 skipped, generate-scheduled-tests 128/128). 2차 이름으로 import하는 경로도 유지한다.
  - (b) 2차 E2E `--case E2E-S1 --case E2E-S11 --case E2E-S12`가 통과한다.
- 검증 레벨: selftest + E2E-L16

### REQ-239 — 종료 시 LAG 경고
- 유형: Functional / 우선순위: Should
- 수용기준:
  - (a) 공유 모드 group 중 종료 시 LAG > 0인 group을 경고로 출력한다("독성 메시지 루프 가능성"). exit code에는 영향이 없다(selftest).
- 검증 레벨: selftest

### E. 정적 검사 (`check-test-code --profile listener`)

### REQ-240 — LB1 인프로세스·SUT 결합 금지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `@SpringBootTest`, `@EmbeddedKafka`, `@SpringRabbitTest`, 테스트 코드의 `@KafkaListener`/`@RabbitListener`, `SpringApplication.run`, 대상 리스너 `new`가 각각 위반이다.
  - (b) `--base-package` 아래 DTO import는 위반이고, 지원 클래스 import는 위반이 아니다.
- 검증 레벨: selftest + 하네스(#9, #10)

### REQ-241 — LB2 관측 단언 필수
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `Sent`/offset만 단언하면 위반이다. DB 조회나 프로브 수신값을 단언하면 통과한다.
- 검증 레벨: selftest

### REQ-242 — LB3 타임아웃 리터럴
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 대상 호출의 `Duration` 인자가 리터럴이 아니거나 10분을 넘으면 위반이다.
- 검증 레벨: selftest

### REQ-243 — LB4 상관
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `shared_correlated` 진입점 테스트에서 발행 인자나 페이로드 변수에 `tid`가 없으면 위반이다.
  - (b) DB 단언 SQL과 바인딩 인자에 `tid`가 없으면 위반이다.
  - (c) `serialized` 진입점에서는 기준선 변수 없이 절대값만 단언하면 위반이다.
- 검증 레벨: selftest

### REQ-244 — LB5 완료 모드별 장벽 선행
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `offset_commit`: 부정 단언 앞에 `awaitProcessed(`가 없으면 위반이다.
  - (b) `terminal_topic`: `awaitProcessed(`만 있고 종단 관측(`awaitRecord(`/`awaitDb(`)이 없으면 위반이다.
  - (c) `poll_only`: 부정 단언이 있으면 위반이다.
- 검증 레벨: selftest

### REQ-245 — LB6 수명
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `KafkaProbe`/`RabbitProbe`/`ListenerLauncher`/`TestSchema`를 try-with-resources나 `finally` close 밖에서 쓰면 위반이다.
- 검증 레벨: selftest

### REQ-246 — LB7 락
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `shared_correlated`는 `listener:<목적지>` READ, `serialized`는 `listener:<목적지>` READ_WRITE 선언이 필요하고, 모든 모드에 `batch:global` READ가 필요하다. 하나라도 없으면 위반이다.
- 검증 레벨: selftest + 하네스(#9)

### REQ-247 — LB8 로그 단언 금지
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `stdout()`/로그 문자열을 assert 인자로 쓰면 위반이다.
- 검증 레벨: selftest

### F. 계획·분석 스킬 확장

### REQ-248 — `plan-tests --entry-kind listener` 케이스
- 유형: Functional / 우선순위: Must
- 설명: spec §4.6 표의 전제 조건대로 케이스를 만든다.
- 수용기준:
  - (a) fixture `OrderEventListener`: `happyPath`, `invalidPayload`, `poisonMessage`, `duplicateDelivery`.
  - (b) `PaymentListener`: `happyPath`, `retryThenDlt_onPayment_<external>`, `retryRecovers_…`, `reply_onPayment`.
  - (c) `StatsListener`: `isolatedHappyPath`. `AuditListener`: `serializedDelta`.
  - (d) `CouponListener`: `happyPath`, `invalidPayload`. 두 케이스 모두 `barrier == "terminal_topic"`이고, `invalidPayload`의 `observe`에 `"dlt"`가 들어간다.
- 검증 레벨: selftest + 하네스(#8)

### REQ-249 — 독성 메시지 케이스 제한
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `ErrorHandlingDeserializer`가 없는 JSON Kafka 리스너에는 `poisonMessage`를 만들지 않고 note에 사유를 남긴다(selftest).
- 검증 레벨: selftest

### REQ-250 — `dependency-map --entry-kind listener`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 시작 메서드 1개에서 호출 트리를 만든다(Runner 경로 재사용). fixture `OrderEventListener`에서 `OrderLedgerMapper.insert`에 도달한다.
- 검증 레벨: selftest + 하네스(#6)

### REQ-251 — `derive-test-data`·`scan-test-assets` 진입점 매칭
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `--entry FQN#method`로 리스너 진입점을 찾는다. file_stem은 `common_lib.entry_point`의 단일 정의를 쓴다.
  - (b) `derive-test-data`는 상관 필드 값을 `${TID}` 기반으로 만든다(`"${TID}-1"`).
- 검증 레벨: selftest

### REQ-252 — 스케줄 발행 관측: 계획·정적 검사
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 2차 진입점 호출 트리에 `KafkaTemplate.send`가 있으면 `plan-tests --entry-kind scheduled`가 `scheduledPublish_<method>`를 만든다(fixture `OutboxPublisher`).
  - (b) `check-test-code --profile scheduled` SB2는 프로브 수신값을 관측 단언으로 인정하되 DB 단언 1개 이상을 계속 요구한다.
  - (c) SB5는 `subscribe(`도 런처 앞에 와야 하는 setup으로 본다.
  - (d) Rabbit 발행이 있으면 케이스를 만들지 않고 note "관측 미지원 — DB 단언만"을 남긴다.
- 검증 레벨: selftest

### REQ-253 — 스케줄 발행 관측: 런타임
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `run-scheduled-job`은 브로커 sys prop을 넘기고, 누수 검사에 `bbtg-probe-T<runId>` 자원을 포함한다.
  - (b) 런타임: `OutboxPublisher` 주입 경로 + `KafkaProbe.awaitRecord`가 green이다(tid 값 포함 페이로드, `OUTBOX.status == 'SENT'`). 스케줄 테스트 실행 중 `stock.q`의 `consumers`가 공유 SUT 1개 이하다(REQ-253c 런타임 근거).
  - (c) 브로커가 compose에 있으면 `run-scheduled-job`이 sys prop `test.scheduled.extra-args`로 `--spring.kafka.listener.auto-startup=false,--spring.rabbitmq.listener.simple.auto-startup=false,--spring.rabbitmq.listener.direct.auto-startup=false`를 넘긴다. 2차 `InvokeLauncher`/`ScheduledLauncher`는 이 값을 인자에 덧붙인다. 스케줄 테스트 SUT가 공유 SUT의 경쟁 소비자가 되지 않게 하려는 것이다(run-scheduled-job·generate-scheduled-tests selftest).
- 검증 레벨: selftest + E2E-L10

### G. 생성·라우팅·문서

### REQ-254 — `generate-listener-tests` 지시서
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) SKILL.md에 다음 문자열이 모두 있다(E2E-L15 grep): `"## L0"`~`"## L6"` 헤딩 7개, `"shared_correlated"`, `"isolated_instance"`, `"serialized"`, `"SUT DTO 를 import 하지 않는다"`, `"부정 단언 앞에는 awaitProcessed"`, `"kafka-clients"`, `"amqp-client"`, `"<scope>test</scope>"`.
  - (b) JMS/SQS 진입점 요청에는 "런타임 미검증 — 이번 릴리스는 생성하지 않음"을 보고하도록 명시한다(문자열 grep).
  - (c) 의존 정책은 README 전역 정책(생성기는 빌드 파일을 자동 수정하지 않음)을 따른다. 지시서는 test classpath에 `kafka-clients`/`amqp-client`가 있는지 **검사**하고, 없으면 생성을 멈추고 Maven·Gradle 추가 문구를 안내한다. 문구 `"빌드 파일을 자동으로 수정하지 않는다"`가 SKILL.md에 있다(E2E-L15 grep).
- 검증 레벨: E2E-L15

### REQ-255 — 라우팅
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `commands/create.md`에 문자열 `message_listener`, `generate-listener-tests`, `배치 → 스케줄 → 리스너`가 있다(E2E-L15 grep).
  - (b) `commands/run.md`에 문자열 `*ListenerBlackBoxTest`, `run-listener-tests`가 있다(E2E-L15 grep).
- 검증 레벨: E2E-L15

### REQ-256 — 고정 산출물
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `examples/listener/`에 생성 테스트 클래스, 지원 클래스, docker 산출물, `.bbtg/artifacts`가 있다.
  - (b) `check-test-code --profile listener`가 모든 클래스에 exit 0이다.
  - (c) 지원 클래스가 fixture classpath로 컴파일된다.
- 검증 레벨: E2E-L1

### REQ-257 — 문서·버전
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) README KO/EN 각각에 다음이 있다(E2E-L15 grep).
    - 문자열 `generate-listener-tests`, `run-listener-tests`, `tests/springboot-listener`, `examples/listener/`
    - 격리 모드 3종 이름
    - 그레이박스 문단 키워드 `ListenerIsolationConfig`
    - 이미지 `apache/kafka:3.8.0`·`rabbitmq:3.13-management`
    - 포트 `19092`·`5673`·`15673`
  - (b) `plugin.json` 버전은 `1.4.0`이고 keywords에 `kafka`, `rabbitmq`, `listener`가 있다.
  - (c) `ci.yml` 주석은 60케이스/19스위트다.
  - (d) `tests/e2e/listener/README.md`가 있다.
  - (e) 1·2차 E2E의 정적 기대값을 새 값으로 갱신한다: `tests/e2e/batch/run_e2e.py`(E2E-B8·docs_check), `tests/e2e/scheduled/run_e2e.py`(E2E-S11·S12·docs_check)의 plugin 버전 `1.4.0`, 하네스 60/60, selftest 19/19. 갱신 후 해당 케이스가 통과한다(E2E-L16).
- 검증 레벨: E2E-L15

### H. 런타임 행위 (Docker E2E)

### REQ-258 — Kafka 공유 상관 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) happy: DB +1(tid 범위).
  - (b) invalid: 장벽 뒤 DB 0, DLT에 tid 헤더 레코드 1건.
  - (c) poison: 장벽 뒤 DB 0, DLT 1건.
  - (d) duplicate: 2회 발행·장벽 2회 뒤 DB 1건.
- 검증 레벨: E2E-L3

### REQ-259 — Kafka 재시도와 회신
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) retryThenDlt: WireMock 5xx → DLT 1건, WireMock 요청 수 3.
  - (b) retryRecovers: 1회 5xx 후 200 → DB `APPROVED`, 요청 수 2.
  - (c) reply: `payment-results`에서 tid가 든 페이로드를 수신하고 필드를 단언한다.
- 검증 레벨: E2E-L4

### REQ-260 — Rabbit 공유 상관 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) exchange + routing key 발행 → 장벽 → `STOCK` upsert.
  - (b) invalid → DB 불변, DLQ route 구독으로 tid 헤더 수신.
- 검증 레벨: E2E-L5

### REQ-261 — Kafka 폴백 인스턴스 병렬
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 병렬도 4로 3회 반복해 green이고, 집계값이 보낸 수와 정확히 같다.
  - (b) 반복 후 `.T<runId>` 토픽·group이 0건이다.
  - (c) 공유 SUT `stats-svc` group 멤버 수가 변하지 않는다(REQ-228d와 같은 단언).
- 검증 레벨: E2E-L6

### REQ-262 — Rabbit 폴백 인스턴스
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `TallyListener` 폴백이 green이고, 반복 후 `.T<runId>` 큐가 0건이다.
- 검증 레벨: E2E-L7

### REQ-263 — serialized 모드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `AuditListener` 테스트 4개의 run record 실행 구간이 서로 겹치지 않는다(WRITE 락).
  - (b) 차분 단언이 green이다.
- 검증 레벨: E2E-L8

### REQ-264 — 공유 병렬 안정성
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) 병렬도 4로 5회 반복해 green이고 `max_concurrency ≥ 3`.
  - (b) Rabbit 공유 경로(`InventoryListener` 4개 테스트 클래스 사본, 같은 큐)를 병렬도 4로 3회 반복해 green이다. 장벽 대기 시간 최대값을 기록하고, 장벽 타임아웃 0건이어야 한다.
- 검증 레벨: E2E-L9

### REQ-265 — terminal_topic 경로
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `CouponListener` 성공: DB +1.
  - (b) 만료: `coupons-dlt`에서 tid 레코드를 받은 뒤 DB 불변.
- 검증 레벨: E2E-L17

### REQ-266 — 커버리지·뮤테이션 게이트
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) `run-listener-tests` 전체가 green이다(비-diagnostic 리스너 7개, 테스트 20개 이상).
  - (b) 커버리지 ≥ 70% PASS.
  - (c) `assess-mutation`(OrderEventListener.onOrderCreated) PASS 기록이 `mutation/`에 있다.
  - (d) 실행 건수가 0이면 exit 1 + "실행 건수 0"(run-listener-tests selftest `REQ-266d`).
- 검증 레벨: E2E-L2 (d는 selftest)

### REQ-267 — 회귀와 호환
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) `tests/run_tests.py` 60/60.
  - (b) `tests/run_selftests.py` 19/19(JDK17), tree-sitter 없는 venv에서도 19/19.
  - (c) Python 3.9 `compileall -q skills tests` 0.
  - (d) 1·2차 selftest 기대값 불변.
- 검증 레벨: E2E-L16

### REQ-268 — E2E 소요 시간
- 유형: Non-functional / 우선순위: Should
- 수용기준:
  - (a) `tests/e2e/listener/run_e2e.py --all` 소요 ≤ 2700초(2026-10-21 개정, 이전 2400초 — 근거는 변경 이력. 초과 시 이 REQ는 🟡로 남기고, 개정하려면 요구사항명세 변경 이력에 근거를 남긴다). 실행은 케이스별 소요를 `[TIMING]` 줄과 끝의 요약으로 남긴다(진단 전용, 판정에 쓰지 않음).
- 검증 레벨: E2E(전체 실행 시간)

### REQ-274 — PostgreSQL 분기
- 유형: Functional / 우선순위: Must
- 설명: run 스키마·테스트별 스키마는 MySQL/MariaDB에서만 만든다(spec §3.1 DB 매트릭스).
- 수용기준:
  - (a) Given `spring.datasource.url=jdbc:postgresql:…`(selftest 임시 프로젝트), Then 상관 `payload_field` 진입점은 `shared_correlated` + `isolation.run_schema == false` + 경고이고, 상관 `none` + 외부화 목적지 진입점은 `serialized`다(`isolated_instance` 불가).
  - (b) 실행기는 `run_schema == false`이면 run 스키마를 만들지 않고 compose 기본 DB URL로 공유 SUT를 띄운다(`test.listener.shared.db-url` = 기본 DB). 스키마 누수 검사 대상도 없다(selftest).
- 검증 레벨: selftest

### I. 연기 항목 (🔵)

### REQ-269 — JMS/SQS 테스트 코드 생성
- 유형: Functional / 우선순위: Could — 🔵 deferred(런타임 검증 없는 프로브 배포 회피)

### REQ-270 — Rabbit `scheduledPublish`
- 유형: Functional / 우선순위: Could — 🔵 deferred(`find-external-calls` route 보존 확장 필요)

### REQ-271 — 기본 exchange 출력 관측
- 유형: Functional / 우선순위: Could — 🔵 deferred(기본 exchange에는 큐를 바인딩할 수 없어 경쟁 소비 없이 복제 관측할 수단이 없음. 현재 동작은 REQ-202d의 `observe: unsupported` 경고)

### REQ-272 — 배치 리스너 런타임 지원
- 유형: Functional / 우선순위: Could — 🔵 deferred(배치 단위 커밋이 레코드 단위 장벽과 맞지 않음. 현재 동작은 REQ-214a의 `unsupported`)

### REQ-273 — 수동 ack·fanout·공유 SUT 사망의 런타임 fixture
- 유형: Functional / 우선순위: Could — 🔵 deferred(정적 판정·메시지 경로는 REQ-209·212·231c selftest로 검증)

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 | Level | Status |
|--------|----------|-------------|-------|--------|
| REQ-201 | Kafka 리스너 탐지 | 하네스 #1·#2, inspect-batch selftest `REQ-201[a-d]` | 하네스/selftest | 🟢 green |
| REQ-202 | Rabbit 탐지·route | 하네스 #5, selftest `REQ-202[a-d]`, E2E-L14(d) | 하네스/selftest/E2E | 🟢 green |
| REQ-203 | 목적지·group 해석 | selftest `REQ-203[a-f]`, 하네스 #2·#3, E2E-L14(d) | selftest/하네스/E2E | 🟢 green |
| REQ-204 | 설정 해석 우선순위 | selftest `REQ-204[a-d]` | selftest | 🟢 green |
| REQ-205 | 오류 처리 탐지 | selftest `REQ-205[a-c]`, 하네스 #2·#5 | selftest/하네스 | 🟢 green |
| REQ-206 | 회신 탐지 | 하네스 #3 | 하네스 | 🟢 green |
| REQ-207 | 직렬화 탐지 | selftest `REQ-207[a-d]`, 하네스 #2 | selftest/하네스 | 🟢 green |
| REQ-208 | 상관 판정 | inspect-batch selftest `REQ-208[a-d,f]`, 하네스 #2·#4 | selftest/하네스 | 🟢 green |
| REQ-209 | 완료 모드 판정 | inspect-batch selftest `REQ-209[a-i]`, E2E-L14(b·c) | selftest/E2E | 🟢 green |
| REQ-210 | 격리 모드 선택 | inspect-batch selftest `REQ-210[a-h]`, 하네스 #2·#4 | selftest/하네스 | 🟢 green |
| REQ-211 | 경쟁 소비자 | selftest `REQ-211[a-c]`, E2E-L14 | selftest/E2E | 🟢 green |
| REQ-212 | fanout | selftest `REQ-212a` | selftest | 🟢 green |
| REQ-213 | JMS/SQS 정적 | selftest `REQ-213[a-b]`, E2E-L14 | selftest/E2E | 🟢 green |
| REQ-214 | 미지원 형태 | selftest `REQ-214[a-b]`, E2E-L14 | selftest/E2E | 🟢 green |
| REQ-215 | `--list`·EntryPoint | selftest `REQ-215[a-d]`, 하네스 #1 | selftest/하네스 | 🟢 green |
| REQ-216 | 동거·verdict | inspect-batch selftest `REQ-216[a-b]`, 하네스 #2 | selftest/하네스 | 🟢 green |
| REQ-217 | 브로커 서비스 | prepare-test-env selftest `REQ-217[a-c]`, 하네스 #7 | selftest/하네스 | 🟢 green |
| REQ-218 | 리스너 서비스 env | selftest `REQ-218[a-d]`, 하네스 #7 | selftest/하네스 | 🟢 green |
| REQ-219 | KafkaProbe.send | generate-listener-tests selftest `REQ-219[a,c]`, E2E-L3 `REQ-219b` | selftest/E2E | 🟢 green |
| REQ-220 | Kafka 장벽 | selftest `REQ-220[a-b]`, E2E-L11 `REQ-220c` | selftest/E2E | 🟢 green |
| REQ-221 | Kafka subscribe | selftest `REQ-221[a,c,d]`, E2E-L4 `REQ-221b`, E2E-L18 `REQ-221c`, E2E-L3 `REQ-221d` | selftest/E2E | 🟢 green |
| REQ-222 | Rabbit publish | selftest `REQ-222[a,c]`, E2E-L18 `REQ-222b` | selftest/E2E | 🟢 green |
| REQ-223 | Rabbit 장벽 | generate-listener-tests selftest `REQ-223[a0,a,b,d]`, run-listener-tests selftest `REQ-223[a0,e]`, E2E-L11 `REQ-223c` | selftest/E2E | 🟢 green |
| REQ-224 | Rabbit subscribe | selftest `REQ-224[a-b]`, E2E-L5 `REQ-224a`·`REQ-224c` | selftest/E2E | 🟢 green |
| REQ-225 | ListenerEnv | selftest `REQ-225[a-d]` | selftest | 🟢 green |
| REQ-226 | startIsolated | selftest `REQ-226[a-e]`, E2E-L6·L7 | selftest/E2E | 🟢 green |
| REQ-227 | ListenerLauncher.close | selftest `REQ-227[a,b,d]`, E2E-L6·L7 `REQ-227c` | selftest/E2E | 🟢 green |
| REQ-228 | 비대상 기동 차단 | selftest `REQ-228[a-c]`, E2E-L6 `REQ-228d` | selftest/E2E | 🟢 green |
| REQ-229 | 대상 group·준비 신호 | selftest `REQ-229[a,c]`, E2E-L6·L7 `REQ-229b` | selftest/E2E | 🟢 green |
| REQ-230 | 실행기 CLI | run-listener-tests selftest `REQ-230[a-c]` | selftest | 🟢 green |
| REQ-231 | 공유 SUT 수명주기 | run-listener-tests selftest `REQ-231[a-d]`, E2E-L2 | selftest/E2E | 🟢 green |
| REQ-232 | 준비 게이트 | selftest `REQ-232[a-c,e,f]`, E2E-L9 `REQ-232d`, E2E-L19 `REQ-232c` | selftest/E2E | 🟢 green |
| REQ-233 | precheck | selftest `REQ-233[a-e]`, E2E-L19 | selftest/E2E | 🟢 green |
| REQ-234 | build-override | selftest `REQ-234[a-b]` | selftest | 🟢 green |
| REQ-235 | probe-startup | selftest `REQ-235[a-d]`, E2E-L2 `REQ-235e` | selftest/E2E | 🟢 green |
| REQ-236 | 누수 exit 4 | selftest `REQ-236[a-b]`, E2E-L13 `REQ-236c` | selftest/E2E | 🟢 green |
| REQ-237 | 중단 시 정리 | selftest `REQ-237a`, E2E-L12 `REQ-237b` | selftest/E2E | 🟢 green |
| REQ-238 | 공통 코드 이동·2차 불변 | run-scheduled-job·generate-scheduled-tests selftest 기존 체크 전부, E2E-L16 `REQ-238b` | selftest/E2E | 🟢 green |
| REQ-239 | LAG 경고 | selftest `REQ-239a` | selftest | 🟢 green |
| REQ-240 | LB1 | check-test-code selftest `REQ-240[a-b]`, 하네스 #9·#10 | selftest/하네스 | 🟢 green |
| REQ-241 | LB2 | selftest `REQ-241a` | selftest | 🟢 green |
| REQ-242 | LB3 | selftest `REQ-242a` | selftest | 🟢 green |
| REQ-243 | LB4 | selftest `REQ-243[a-c]` | selftest | 🟢 green |
| REQ-244 | LB5 | selftest `REQ-244[a-c]` | selftest | 🟢 green |
| REQ-245 | LB6 | selftest `REQ-245a` | selftest | 🟢 green |
| REQ-246 | LB7 | selftest `REQ-246a`, 하네스 #9 | selftest/하네스 | 🟢 green |
| REQ-247 | LB8 | selftest `REQ-247a` | selftest | 🟢 green |
| REQ-248 | plan-tests 케이스 | plan-tests selftest `REQ-248[a-d]`, 하네스 #8 | selftest/하네스 | 🟢 green |
| REQ-249 | 독성 케이스 제한 | selftest `REQ-249a` | selftest | 🟢 green |
| REQ-250 | dependency-map | selftest `REQ-250a`, 하네스 #6 | selftest/하네스 | 🟢 green |
| REQ-251 | derive/scan 매칭 | selftest `REQ-251[a-b]` | selftest | 🟢 green |
| REQ-252 | 스케줄 발행: 계획·검사 | selftest `REQ-252[a-d]` | selftest | 🟢 green |
| REQ-253 | 스케줄 발행: 런타임 | run-scheduled-job selftest `REQ-253[a,c]`, generate-scheduled-tests selftest `REQ-253c`, E2E-L10 `REQ-253b` | selftest/E2E | 🟢 green |
| REQ-254 | 지시서 | E2E-L15 `REQ-254[a-c]` | E2E(정적) | 🟢 green |
| REQ-255 | 라우팅 | E2E-L15 | E2E(정적) | 🟢 green |
| REQ-256 | 고정 산출물 | E2E-L1 | E2E | 🟢 green |
| REQ-257 | 문서·버전 | E2E-L15 `REQ-257[a-d]`, E2E-L16 `REQ-257e` | E2E(정적) | 🟢 green |
| REQ-258 | Kafka 공유 경로 | E2E-L3 | E2E | 🟢 green |
| REQ-259 | Kafka 재시도·회신 | E2E-L4 | E2E | 🟢 green |
| REQ-260 | Rabbit 공유 경로 | E2E-L5 | E2E | 🟢 green |
| REQ-261 | Kafka 폴백 병렬 | E2E-L6 | E2E | 🟢 green |
| REQ-262 | Rabbit 폴백 | E2E-L7 | E2E | 🟢 green |
| REQ-263 | serialized | E2E-L8 | E2E | 🟢 green |
| REQ-264 | 공유 병렬 안정성 | E2E-L9 `REQ-264[a-b]` | E2E | 🟢 green |
| REQ-265 | terminal_topic | E2E-L17 | E2E | 🟢 green |
| REQ-266 | 커버리지·뮤테이션 | E2E-L2 `REQ-266[a-c]`, run-listener-tests selftest `REQ-266d` | E2E/selftest | 🟢 green |
| REQ-267 | 회귀·호환 | E2E-L16 | E2E | 🟢 green |
| REQ-268 | E2E 소요 시간 | `run_e2e.py --all` 소요 | E2E | 🟢 green |
| REQ-274 | PostgreSQL 분기 | inspect-batch selftest `REQ-274a`, run-listener-tests selftest `REQ-274b` | selftest | 🟢 green |
| REQ-269 | JMS/SQS 생성 | — | — | 🔵 deferred |
| REQ-270 | Rabbit scheduledPublish | — | — | 🔵 deferred |
| REQ-271 | 기본 exchange 출력 관측 | — | — | 🔵 deferred |
| REQ-272 | 배치 리스너 런타임 | — | — | 🔵 deferred |
| REQ-273 | 수동 ack·fanout·사망 런타임 fixture | — | — | 🔵 deferred |

Coverage: 69/69 green (100%) — target 100% (대상: Must 66 + 미연기 Should 3(REQ-212, REQ-239, REQ-268) = 69; Could 5 deferred(🔵): REQ-269~273). 근거(Task 12, 2026-10-18): tests/run_tests.py 60/60; tests/run_selftests.py 19/19 (JDK17) 및 tree-sitter 없는 venv 19/19; compileall -q skills tests 0; 정적 E2E --case E2E-L15 --case E2E-L16 --case docs_check PASS(L16 = 2차 S1·S11·S12, 1차 B8·docs_check, run_tests 60/60, run_selftests 19/19, compileall). run_e2e.py --all (Fix round 1 후 RUN_ID fc22f6, 2058초 ≤ 2400초 → REQ-268 green): L1~L14·L17~L19 PASS. 실측: shared_ready_seconds 4.8~5.1초, isolated_ready_seconds 5.1초, L6 멤버 수 표본 74개(구간 밖 0·2 이상 0), L9 Kafka max_concurrency 11(≥3), Rabbit 장벽 대기 최대 1.4초·타임아웃 0, L10 stock.q consumers 표본 24개 전부 0, L11 Kafka·Rabbit 각 10/10, 뮤테이션 OrderEventListener.onOrderCreated 6/6 killed(등가 뮤턴트 `@Transactional` 제거 1건 제외), 커버리지 비-diagnostic 리스너 7개 INSTRUCTION 100%. selftest·하네스 행은 위 스위트 통과와 REQ-NNNx 이름 check 존재(`grep -rn "REQ-2[0-9][0-9]" skills tests` 대조)로 🟢. 남은 한계: REQ-268 은 fc22f6 실행에서 2058초이며, 단일 실행 편차가 있다(첫 측정 3296초 → 병렬화·묶음 후 2058초). 최종 리뷰 Fix 후 PR 전 회귀(2026-10-18): run_tests 60/60, run_selftests 19/19(JDK17·tree-sitter 없는 venv 모두), compileall 0, tests/e2e/listener/run_e2e.py --all (RUN_ID 63d1b4, 2080초 ≤ 2400) 실패 0, 2차 tests/e2e/scheduled/run_e2e.py --all (RUN_ID 70dfb3, 756초) PASS, 1차 tests/e2e/batch/run_e2e.py --all (RUN_ID 03d2d2, 813초) PASS, 종료 후 bbtg.run 컨테이너·bbtg compose 프로젝트 0.

## E2E 케이스 ↔ REQ 색인

| E2E | REQ |
|---|---|
| E2E-L1 | REQ-256 |
| E2E-L2 | REQ-231, REQ-235e, REQ-266a~c |
| E2E-L3 | REQ-219b, REQ-221d, REQ-258 |
| E2E-L4 | REQ-221b, REQ-259 |
| E2E-L5 | REQ-224a, REQ-224c, REQ-260 |
| E2E-L6 | REQ-226, REQ-227c, REQ-228d, REQ-229b, REQ-261 |
| E2E-L7 | REQ-226, REQ-227c, REQ-229b, REQ-262 |
| E2E-L8 | REQ-263 |
| E2E-L9 | REQ-232d, REQ-264a, REQ-264b |
| E2E-L10 | REQ-253b |
| E2E-L11 | REQ-220c, REQ-223c |
| E2E-L12 | REQ-237b |
| E2E-L13 | REQ-236c |
| E2E-L14 | REQ-202d, REQ-203d, REQ-209b, REQ-209c, REQ-211, REQ-213, REQ-214 |
| E2E-L15 | REQ-254a~c, REQ-255a~b, REQ-257a~d |
| E2E-L16 | REQ-238b, REQ-257e, REQ-267 |
| E2E-L17 | REQ-265 |
| E2E-L18 | REQ-222b, REQ-221c |
| E2E-L19 | REQ-232c, REQ-233 |

## 부록 A. 하네스 신규 케이스(10건, 총 60 — **이 표가 정본**. spec §9.2는 요약)

| # | 명령 | 단언 |
|---|---|---|
| 1 | `inspect-batch --path tests/springboot-listener --list` | exit 0, 리스너 9행, `index.json` `message_listener: 9` |
| 2 | `--listener …OrderEventListener#onOrderCreated` | `destination.name == "orders"`, `group.id == "order-svc"`, `correlation.field == "orderId"`, `isolation.mode == "shared_correlated"`, `error_handling.dlt.topic == "orders.DLT"`, `serialization.error_handling_deserializer == true`, `coexisting`에 OutboxPublisher |
| 3 | `--listener …PaymentListener#onPayment` | `destination.externalized == false`, `reply.destination == "payment-results"` |
| 4 | `--listener …StatsListener#onPageView`(fixture `listener-startup.json` 사본 사용) | `correlation.mode == "none"`, `isolation.mode == "isolated_instance"` |
| 5 | `--listener …InventoryListener#onStock` | `broker == "rabbitmq"`, `rabbit.routes.input.exchange == "inventory"`, `rabbit.routes.dlq.queue == "stock.dlq"` |
| 6 | `dependency-map --entry-kind listener --batch-map <order>` | `OrderLedgerMapper` 호출 도달 |
| 7 | `prepare-test-env --path tests/springboot-listener` | `brokers[]` kafka·rabbitmq, compose 블록에 `kafka`/`rabbitmq`/`listener`/`listener-isolated` |
| 8 | `plan-tests --entry-kind listener --batch-map <order>` | 케이스 4종(REQ-248a) |
| 9 | `check-test-code --profile listener` valid fixture | exit 0 |
| 10 | `check-test-code --profile listener` invalid fixture | exit 1, LB1·LB4·LB5·LB7 위반 각 1건 이상 |

## 부록 B. selftest 스위트(신규 2 → 총 19)

- `skills/run-listener-tests/selftest.py`: REQ-230~239.
- `skills/generate-listener-tests/selftest.py`: REQ-219~229. 최소 Spring 컨텍스트 검사는 `~/.m2`의 spring-kafka·spring-rabbit 3.1.4가 없으면 SKIP을 표시하고, 다운로드 가능하면 준비 스크립트로 받는다.
- 확장 스위트별 담당:
  - `inspect-batch`: REQ-201~216(단 216은 a·b만), 274a
  - `prepare-test-env`: 217, 218
  - `check-test-code`: 240~247, 252b·c
  - `plan-tests`: 248, 249, 252a·d, 212a(계획 부분)
  - `dependency-map`: 250
  - `derive-test-data`·`scan-test-assets`: 251
  - `common_lib`: 204a~c, 215c
  - `run-listener-tests`: 230~237, 239, 231d, 266d, 274b
  - `run-scheduled-job`: 238a(기존 체크), 253a·c
  - `generate-scheduled-tests`: 253c
  - `generate-listener-tests`: 219a·c, 220a·b, 221a·c·d(순수 함수), 222a·c, 223a·b·d, 224a(순수 함수)·b, 225a~d, 226a~e, 227a·b·d, 228a~c, 229a·c

## 부록 C. 3-벤더 리뷰 반영 (1라운드, 2026-10-18)

Claude Sonnet 19건(approved_with_conditions), GPT(kiro gpt-5.6-terra) 5건(approved_with_conditions), Gemini 슬롯(agy가 매번 4분 타임아웃이어서 kiro glm-5 폴백) 16건(needs_revision).

| 지적 | 판정 | 반영 |
|---|---|---|
| Sonnet I1 하네스 11 vs 10 | 수용 | 정적 `--list`는 E2E-L14로만 두고 하네스는 10건. #6을 dependency-map 단일 명령으로. 부록 A 정본 명시 |
| Sonnet I2 L14 색인 | 수용 | 하위 기준 단위 색인 |
| Sonnet I3 L15 단언 부재 | 수용 | REQ-254a·c, 255, 257a에 grep 문자열 명시 |
| Sonnet I4 L2·0건·238a | 수용 | REQ-266d selftest, REQ-235e, REQ-238a 기준 수치 |
| Sonnet I5 브로커 없는 selftest 불가 항목 | 수용 | 순수 함수 분리(`timeoutMessage`·`missMessage`·`hasTid`·`bindingFor`·`awaitReady`) + 런타임은 E2E 라벨 |
| Sonnet I6 REQ-209 공백 | 수용 | (g)(h)(i) |
| Sonnet I7 고아 동작 | 수용 | PostgreSQL → REQ-274, uncertain → 210g, 미매칭 → 226d, 컨테이너 상태 → 220b, Cloud Stream/Reactor/트랜잭션 → 214b, 1초 대기 → 223a, 하드코딩 공유 목적지 → 227d, queuesToDeclare → 202c |
| Sonnet I8 210a·플래그명·강제 | 수용 | 210a 경쟁 조건, 210f 강제 표, spec §3.1 플래그명 정정 |
| Sonnet I9 earliest 게이트 | 수용 | 203f `auto_offset_reset` 기록, 232a 분기 |
| Sonnet I10 auto-create 조회 | 수용 | 233e 항상 멱등 precreate |
| Sonnet I11 group suffix 표기 | 수용 | `<원래>.<tid>` 정식 표기 |
| Sonnet I12 절대경로·통계 시각 | 수용 | 233e 절대경로, 223a 클라이언트 수신 시각 |
| Sonnet I13 Rabbit 병렬 부하 / GPT I5 | 수용 | REQ-264b |
| Sonnet I14 인자·절 번호 | 수용 | spec L16·§1.2 정정 |
| Sonnet I15 스위트 배정 | 수용 | 부록 B 스위트별 담당, 208e → 225d |
| Sonnet I16 max_attempts 규칙 | 수용 | 205a |
| Sonnet I17 모호 표현 | 수용 | 248d, 268 고정, `injection.supported` 타입은 spec에 `true|false|"unknown"` |
| Sonnet I18 연기 사유 | 수용 | 271·272 사유, 212 범위 |
| Sonnet I19 원자성 | 부분 수용 | 208e·216a 런타임부를 분리(225d·231d). 나머지는 하위 기준 단위 매트릭스 셀로 추적 |
| GPT I1 의존 자동 추가 | 수용 | REQ-254c 검사·안내만 |
| GPT I2 1·2차 E2E 기대값 | 수용 | REQ-257e |
| GPT I3 PostgreSQL | 수용 | REQ-274 |
| GPT I4 resources.txt 동시성 | 수용 | REQ-226e |
| glm I1~I7, I9~I11, I13 "미존재" | 반려 | 구현 전 문서라 존재하지 않는 것이 정상이다. plan task로 추적한다 |
| glm I8 정본 표기 | 수용 | 부록 A 정본 |
| glm I12 케이스 매핑 | 수용 | REQ-205a에 Payment 매핑 |
| glm I14 표기 | 수용 | REQ-225d `0 ≤ n < 1000` |
| glm I15 번호 재배열 | 반려 | ID 안정성(재번호 금지) 원칙 |
| glm I16 추출 함수 목록 | 수용 | plan Task 9 Interfaces에 목록, REQ-238a에서 참조 |

## 변경 이력

- 2026-10-18 (Task 11 실측): REQ-223에 (a0) 실시간 `rabbitmqctl` 경로와 (e) 실행기 가드를 추가하고, 기존 (a)를 management 폴백으로 재정의했다. 근거: E2E-L11 Rabbit 진단 3/10(통계 표본 지연) → 실시간 경로 10/10. 분모 불변.
- 2026-10-18 (Task 4): REQ-208c에 upsert 증감 집계·SELECT 전용 `uncertain` 규칙을 추가했다(구현 중 Ruling 역전파).
- 2026-10-18 (Task 10): REQ-225a — `route()`를 `RabbitProbe.route`로 옮기고 `ListenerEnv`를 브로커 중립으로 만들었다. `ListenerEnv.awaitDb`를 추가했다.
- 2026-10-18 (Task 12 Fix round 1): REQ-223a0·223e check 라벨을 명세와 일치시키고(selftest 라벨만 변경), E2E-L15 로그를 하위 기준(REQ-254a~c, 255a~b, 257a~d)별로 나눴다. 분모 불변.
- 2026-10-18 (Task 12): 매트릭스 69/69 green 로 갱신(근거는 Coverage 줄). README KO/EN·plugin.json 1.4.0·ci.yml 주석을 갱신했고, 1·2차 E2E(B8·docs_check, S11·S12·docs_check)의 기대값을 1.4.0/60/19로 바꿨다. `commands/create.md` 라우팅 행에 '둘 다' 문구를 복원했다(2차 E2E-S11 유지). 2차 E2E 스크립트는 정적 케이스만 돌 때 teardown 스키마 누수 검사를 건너뛴다. 분모 불변.
- 2026-10-21 (4차 4a Task 18 Fix round 1): REQ-268(a) 총 소요 상한을 2400초 → 2700초로 개정했다. 근거: 4a 최종 회귀 게이트에서 `run_e2e.py --all`이 2473초(RUN_ID dc0178)와 2500초(RUN_ID 89d8c2)로 두 번 연속 상한을 넘었고, 두 실행 모두 기능 단언 76건은 PASS였다(3b 완료 시 2326초). 늘어난 시간은 리스너 동작이 아니라 공유 회귀에서 왔다 — 4a에서 selftest가 커졌고(run-batch-job 67→204 check, `run_selftests.py` 전체 약 355초), E2E-L16이 다른 단계의 부분 집합(2차 S1·S11·S12, 1차 B8·docs_check — B8은 `run_tests.py`·`run_selftests.py`를 다시 돌린다)을 그 안에서 실행한다. 다음 초과를 진단할 수 있게 `run_e2e.py`에 케이스별 소요 `[TIMING]` 줄과 끝 요약을 더했다(단언 변경 없음). 분모 불변.
- 2026-10-21 (4차 4a Task 18 Fix round 2): REQ-232c 결함 수정 — `run-listener-tests` 준비 게이트(`Gate.wait`)와 폴백 인스턴스 준비 대기가 시한을 넘긴 뒤 끝난 조회의 '준비'를 성공으로 받아 E2E-L19(`--ready-timeout 1`)가 간헐적으로 rc=0이 됐다; 이제 매 조회 뒤 시한을 다시 보고(시한 뒤 준비 = 시한 초과, exit 3), 조회마다 시한을 남은 시간(최소 1초, 최대 120초)으로 제한한다(selftest `REQ-232c: 시한(1s)보다 오래 걸린 조회 …`, 재실행 RUN_ID 669ef2 77/77 PASS). 분모 불변.
