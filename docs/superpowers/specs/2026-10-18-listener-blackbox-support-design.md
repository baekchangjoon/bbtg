# 메시지 수신 트리거형(`@KafkaListener` · `@RabbitListener`) 블랙박스 테스트 지원 설계 (3a차)

> 작성일 2026-10-18. 1차 spec `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`(이하 "1차 spec") §1.1 표 ⑦ 행과, 2차 spec `docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md`(이하 "2차 spec") §1.4에서 미룬 "`@Scheduled`가 메시지만 발행하는 작업의 관측"을 구현한다. 2차 브랜치 `worktree-batch-scheduled-support`(HEAD `af02cd4`) 위에 쌓는다.
> 범위: **3a차 — 메시지 수신 트리거형. Kafka·RabbitMQ는 런타임까지 지원**하고, `@JmsListener`·`@SqsListener`는 정적 탐지까지만 지원한다. 1차 spec 표 ⑤(JobRunr/db-scheduler)는 3b차로 미룬다.
> 요구사항명세: `docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md`(이 문서 승인 후 작성한다. REQ-201부터 번호를 매긴다).
> 기준 버전: Spring Boot 3.2.5 / spring-kafka 3.1.4 / spring-rabbit 3.1.4 / kafka-clients·amqp-client는 Boot BOM 관리 버전. 런타임 내부 동작에 대한 서술(§3.4)은 3.1.4 소스로 확인했다.

## 1. 배경과 목표

### 1.1 1·2차와 무엇이 다른가

- **트리거가 외부 메시지다.** 리스너는 브로커의 토픽·큐를 구독하는 장기 실행 프로세스다. 테스트는 브로커에 메시지를 발행해 트리거하므로 SUT 코드나 설정을 바꿀 필요가 없다(참 블랙박스).
- **완료 시점을 알 수 없다.** 리스너는 처리 결과를 발행자에게 돌려주지 않는다. "아무것도 바뀌지 않았다"를 단언하는 부정 테스트를 하려면 **처리가 끝났다는 신호(완료 장벽)**가 따로 필요하다. 2차의 `awaitDb`는 "바뀔 때까지 기다리기"라서 부정 단언에 쓸 수 없다.
- **구독 대상이 고정돼 있다.** 리스너는 고정된 토픽·큐와 consumer group을 구독한다. 그래서 병렬로 도는 테스트들의 메시지가 모두 같은 SUT에 들어간다. 테스트별 스키마(2차)로는 격리되지 않는다. SUT 하나는 DataSource 하나만 쓰기 때문이다.
- **오류 경로가 브로커 안에 있다.** 재시도, DLT(Kafka Dead Letter Topic), DLX(RabbitMQ Dead Letter Exchange), 회신(`@SendTo`)의 결과는 업무 DB가 아니라 **브로커의 다른 토픽·큐**에 남는다.

### 1.2 사용자 결정 (2026-10-18 브레인스토밍)

| 결정 | 선택 | 의미 |
|---|---|---|
| 3차 분할 | **3a = 메시지 수신형 먼저** | 3a에는 2차에서 미룬 `@Scheduled` 발행 관측도 포함한다. JobRunr/db-scheduler는 3b 별도 사이클로 진행한다. |
| 런타임 브로커 | **Kafka + RabbitMQ** | 두 브로커는 fixture와 Docker E2E로 검증한다. `@JmsListener`/`@SqsListener`는 정적 탐지만 하고 "런타임 미검증"으로 표시한다. |
| 병렬 격리 | **하이브리드** | 기본 경로는 **공유 장기 실행 SUT + 메시지의 tid 상관**이다. 상관을 걸 수 없는 리스너는 **테스트별 SUT 인스턴스**(테스트별 스키마 + 목적지 프로퍼티 오버라이드)로 폴백한다. |
| 주입 범위 | **폴백 경로에만 그레이박스 허용** | 기본 경로에는 주입하지 않는다. 폴백 인스턴스에만 `ListenerIsolationConfig`를 주입해, 대상이 아닌 리스너 컨테이너를 기동하지 않고 대상의 consumer group을 고유하게 만든다. |
| 접근 | **A: 2차 패턴 확장** | `inspect-batch --listener`를 추가하고 `generate-listener-tests`·`run-listener-tests`를 신설한다. 그 밖의 기존 스킬은 최소한으로 확장한다. |

**설계 결정(Ruling, 브레인스토밍에서 사용자에게 고지):**
- 폴백 인스턴스는 대상 목적지가 **프로퍼티로 외부화**된 경우에만 쓴다. 하드코딩된 목적지에 상관도 걸 수 없으면 `serialized` 모드로 간다(§3.5). 이 모드는 공유 SUT에서 `listener:<목적지>` WRITE 락으로 직렬 실행하고, 기준선 대비 차분으로 단언한다.
- JMS/SQS 리스너의 **테스트 코드 생성은 이번 범위에서 빠진다**(Could 🔵). 런타임으로 검증하지 않은 프로브 코드를 배포하지 않기 위해서다. 정적 탐지·`--list` 등재·`plan-tests` 케이스 제안까지는 Must로 지원한다.

### 1.3 목표

- `@KafkaListener`·`@RabbitListener`(클래스 수준 `@KafkaHandler`/`@RabbitHandler` 포함), `@JmsListener`·`@SqsListener` 메서드를 **진입점**으로 탐지해 `inspect-batch --list`에 올린다. 진입점별로 목적지, consumer group, 페이로드 타입, 오류 처리, 회신, 상관 후보, 격리 모드를 `batch-map`에 기록한다.
- 세 가지 격리 모드를 지원한다: `shared_correlated`(기본), `isolated_instance`(폴백), `serialized`(최후).
- 처리 완료 장벽을 제공한다. Kafka는 오프셋 커밋, RabbitMQ는 큐 소진으로 판정한다. 부정 단언 앞에는 반드시 장벽을 둔다.
- 관측 프로브를 제공한다. 출력 토픽·큐, DLT/DLX, 회신을 테스트 컨슈머로 받아 **tid로 거른 페이로드**를 단언한다.
- 2차 `@Scheduled`/Quartz 테스트에서도 같은 프로브로 발행 메시지를 단언할 수 있게 한다.
- 1·2차와 같은 품질 게이트를 통과한다: `check-test-code` 프로파일, 커버리지, 뮤테이션, E2E, 요구사항 매트릭스 100%.

### 1.4 비목표

- JobRunr/db-scheduler(3b).
- JMS/SQS의 런타임 실행, 테스트 코드 생성(Could 🔵).
- Kafka Streams(`@EnableKafkaStreams`), Spring Cloud Stream 함수형 바인딩(`Consumer<T>` 빈), Reactor Kafka. 탐지되면 `--list`에 `unsupported`로 등재하고 경고한다.
- 정확히 한 번(exactly-once) 처리, Kafka 트랜잭션(`transactional.id`)의 원자성 검증. 탐지되면 경고만 낸다. 완료 장벽은 커밋 오프셋 기준이라 트랜잭션에서도 동작한다.
- 브로커 클러스터 장애(리더 선출, 노드 다운) 시뮬레이션.
- 메시지 순서 보장 검증. 파티션 키에 따른 순서 테스트는 케이스로 제안하지 않는다.

## 2. 트리거와 완료 장벽

### 2.1 트리거: 실제 브로커에 발행

테스트는 `KafkaProbe.send(...)`나 `RabbitProbe.publish(...)`로 SUT가 구독하는 목적지에 직접 발행한다. 모든 메시지에 다음 두 가지를 넣는다.

1. **헤더 `bbtg-tid: <tid>`** — DLT/DLX와 재시도 토픽으로 옮겨진 메시지를 찾을 때 쓴다. Spring Kafka `DeadLetterPublishingRecoverer`는 원본 헤더를 복사하고, RabbitMQ dead-lettering은 원본 헤더를 보존한다.
2. **상관 필드에 tid 값** — `correlation.field`(§2.4)에 tid를 담는다(예: `orderId = "<tid>-1"`). DB 단언 SQL은 이 값으로 범위를 한정한다(LB4). SUT는 헤더를 DB에 쓰지 않으므로 상관은 페이로드로 한다.

발행 직렬화는 `serialization.format`(§4.1)을 따른다. `json`은 테스트가 리터럴 JSON 문자열을 보내고, `string`은 문자열 그대로, `bytes`는 UTF-8 바이트로 보낸다. 테스트는 SUT의 DTO 클래스를 import하지 않는다(LB1). DTO를 쓰면 SUT 타입 변경이 테스트 컴파일 오류로 숨겨지기 때문이다.

### 2.2 Kafka 완료 장벽 (`KafkaProbe.awaitProcessed`)

1. `send`는 `RecordMetadata`(partition, offset)를 담은 `Sent`를 돌려준다(동기 `get(10s)`, `acks=all`).
2. `awaitProcessed(sent, group, Duration)`은 AdminClient `listConsumerGroupOffsets(group)`를 200ms 간격으로 조회한다. 해당 `TopicPartition`의 커밋 오프셋이 **`sent.offset + 1` 이상**이 되면 반환한다.
3. 의미: Spring Kafka의 기본 `AckMode.BATCH`/`RECORD`는 리스너가 반환된 뒤 오프셋을 커밋한다. 그래서 커밋 오프셋이 넘어섰다면 리스너가 **반환했다**는 뜻이다. 동기 트랜잭션이 커밋된 경우, 또는 `DefaultErrorHandler`가 재시도를 끝내고 recoverer(DLT 발행)를 마친 경우다. 재시도 중에는 커밋되지 않으므로 장벽이 기다려 준다.
4. **장벽이 거짓 완료를 내는 경우**: `inspect-batch`가 탐지해 `completion.mode`를 바꾼다. 아래 경우 지시서는 그 진입점에서 장벽을 쓰지 않고 관측 대상 상태를 폴링한다. 부정 단언은 `note`에 "관측 지연 상한까지 기다린 뒤 불변 확인"으로 한계를 적는다.
   - `@RetryableTopic`(비차단 재시도: 원본 오프셋은 즉시 커밋되고 재시도 토픽으로 넘어감)
   - `@Async` 위임
   - 리스너 안에서 별도 실행기로 제출하는 경우
   - `AckMode.MANUAL*`인데 acknowledge가 비동기인 경우

   | 탐지 | `completion.mode` | 지시서 동작 |
   |---|---|---|
   | 기본 | `offset_commit` | `awaitProcessed` 뒤 DB 단언(긍정·부정 모두) |
   | `@RetryableTopic` | `terminal_topic` | DLT(`<topic>-dlt` 등 `dltTopicSuffix`) 또는 DB 성공 상태를 `awaitRecord`/`awaitDb`로 기다림. `awaitProcessed`는 1차 시도 완료만 의미함 |
   | `@Async`·실행기 위임 | `poll_only` | `awaitDb` 긍정 단언만. 부정 단언 케이스는 생성하지 않음(경고) |
   | `AckMode.MANUAL`/`MANUAL_IMMEDIATE`, 리스너 본문에서 동기적으로 `ack.acknowledge()` | `offset_commit` + 경고 | ack가 호출되지 않는 경로에서는 장벽 타임아웃 → 진단 메시지에 "ack 미호출 가능성" |
   | `Acknowledgment`를 실행기·`CompletableFuture`·다른 메서드 인자로 넘김(비동기 ack) | `poll_only` | `@Async`와 같음 |
   | `enable.auto.commit=true`(컨슈머 프로퍼티·`@KafkaListener(properties)`·팩토리) | `poll_only` | 커밋이 리스너 반환과 무관하게 주기적으로 일어나 장벽이 거짓 완료를 낸다 |
   | `AckMode.TIME`/`COUNT`/`COUNT_TIME` | `offset_commit` + 타임아웃에 `ackTime`(기본 5초) 가산 | 커밋이 늦어질 뿐 리스너 반환 뒤에 일어나므로 의미는 유지된다 |
   | 배치 리스너(`List<…>`/`ConsumerRecords` 파라미터, `batchListener=true` 팩토리) | — | 이번 릴리스 `unsupported`(경고, 🔵) |
5. 타임아웃 메시지: `AssertionError("처리 미완료: topic=… partition=… offset=… committed=… group=… — 리스너 미할당/예외 루프/ack 미호출 확인")`. 이때 `describeConsumerGroups`의 상태(Stable/Rebalancing)와 멤버 수를 덧붙인다.
6. consumer group 이름은 `inspect-batch`가 정한다. 우선순위는 `@KafkaListener(groupId)` → `id`(`idIsGroup=true`가 기본이므로 `id`가 곧 group) → `spring.kafka.consumer.group-id`다. 플레이스홀더면 해석한 값을, 해석할 수 없으면 `unknown` + 경고로 기록한다. 테스트는 batch-map을 읽어 이 값을 쓴다(§4.3 `ListenerEnv.group(entryStem)`).

### 2.3 RabbitMQ 완료 장벽 (`RabbitProbe.awaitProcessed`)

RabbitMQ에는 메시지별 커밋 위치가 없다. 그래서 **큐 소진**으로 판정한다.

1. `publish`는 **`mandatory=true`**로 발행하고 `ReturnListener`를 등록한 채 publisher confirm(`confirmSelect` + `waitForConfirmsOrDie(10s)`)을 기다린다. confirm은 "브로커가 받았다"는 뜻일 뿐 "큐로 라우팅됐다"는 뜻이 아니다. 바인딩이 없는 exchange·routing key로 보낸 메시지도 confirm을 받고 버려진다. `mandatory`이면 라우팅되지 않은 메시지가 confirm **전에** `basic.return`으로 돌아온다. 반환을 받으면 `AssertionError("unroutable: exchange=… routingKey=… replyText=…")`로 즉시 실패한다. 반환 없이 confirm을 받았다면 메시지는 적어도 하나의 큐에 들어가 있다.
2. **실시간 경로(기본, Task 11 실측으로 개정)**: 브로커가 bbtg compose의 `rabbitmq` 서비스이면 실행기가 sys prop `test.rabbit.ctl-argv`(= `docker compose -f … -p … exec -T rabbitmq rabbitmqctl`)를 넘긴다. 실행기는 `--rabbit-url`이 localhost이고 포트가 그 서비스의 published AMQP 포트와 같을 때만 넘긴다. 장벽은 표본마다 `rabbitmqctl list_queues -q -p <vhost> name messages_ready messages_unacknowledged consumers`로 큐 프로세스 상태를 직접 읽고, confirm 뒤 0/0 표본이 연속 2회면 반환한다. 통계 지연이 없으므로 confirm 후 대기를 두지 않는다. 실측 근거: management `messages_unacknowledged`는 `collect_statistics_interval`을 500ms로 낮춰도 약 5초 단위로 표본되어, 진단 10회 중 3회만 맞았다. 실시간 경로로는 10/10이었다(E2E-L11).
   **management 폴백 경로**(외부 브로커 등 ctl을 쓸 수 없을 때, 경고와 함께): `awaitProcessed(queue, Duration)`은 confirm 후 최소 1초를 기다린 뒤 두 신호를 함께 본다. ① AMQP **passive `queueDeclare`**의 `messageCount`(ready, 지연 없음)와 `consumerCount`. ② management HTTP API `GET /api/queues/<vhost>/<queue>`의 `messages_unacknowledged`(AMQP로는 얻을 수 없고 통계 지연이 있다). management 응답에는 표본 갱신 시각 필드가 없으므로, 표본 시각은 **클라이언트 수신 시각**으로 정의한다. ①이 처음 0이 된 클라이언트 시각을 t₀라 하자. 클라이언트 시각이 t₀ + 통계 간격 이상이면, 그 ② 표본은 t₀ 이후 최소 한 번 갱신된 통계를 반영한다. 그런 표본에서 ①·②가 모두 0인 경우가 통계 간격 이상 떨어져 두 번 연속 나오면 반환한다(판정 함수 `RabbitProbe.drained`).
3. 의미: confirm 이후 큐가 비었다면, 우리 메시지는 ack(처리 완료)되었거나 reject/dead-letter되었다. Spring AMQP 기본 `AcknowledgeMode.AUTO`는 리스너가 반환한 뒤 ack하고, 예외가 나면 재시도 인터셉터가 끝난 뒤 reject한다. 병렬 테스트의 메시지가 계속 들어오면 소진이 늦어질 뿐 판정은 틀리지 않는다. 이 장벽은 "적어도 우리 메시지는 끝났다"를 보장한다.
4. 통계 지연: management 통계는 `collect_statistics_interval`(기본 5000ms)마다 갱신된다. bbtg compose 레시피는 이 값을 **500ms**로 낮춘다(`RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS=-rabbit collect_statistics_interval 500`). 장벽은 confirm 후 최소 1초를 기다린 다음 표본을 뜨기 시작한다. 갱신 주기는 sys prop `test.rabbit.stats-interval-ms`(기본 500)로 받는다. 사용자가 자기 브로커를 쓰면서 이 값을 모르면 5000으로 둔다. 폴백 경로는 **통계에 의존하는 휴리스틱**이다. 오판 가능성이 실측으로 확인됐으므로(위 2.) 기본 경로가 아니다.
5. `AcknowledgeMode.MANUAL`이면서 ack가 비동기이거나 `@Async`인 경우는 Kafka와 같은 규칙으로 `completion.mode`를 정한다. `NONE`(자동 ack)이면 수신 즉시 ack되므로 장벽이 거짓 완료를 낸다 → `poll_only`.
6. 타임아웃 메시지에 `consumers` 수와 `messages_unacknowledged`를 포함한다(소비자 0 → "리스너 미기동").

### 2.4 tid 상관 (`correlation`)

`inspect-batch`는 리스너 메서드의 페이로드 파라미터(`@Payload`, 단일 비-헤더 파라미터, `ConsumerRecord<K,V>`의 V, `Message<T>`의 T)의 타입을 해석해 **상관 후보 필드**를 기록한다.

- 후보: DTO(클래스·record)의 `String` 필드와, `String`·`UUID`로 바인딩되는 식별자 필드. 이름에 `id`/`no`/`key`/`code`/`sku`/`ref`가 들어가면 점수를 올린다. 시작 메서드 호출 트리 1단계에서 그 필드의 getter가 mapper/repository 인자로 쓰이면 점수를 더 올린다. 이 판단에는 `dependency-map`의 데이터 흐름을 재사용한다.
- 숫자 ID만 있는 DTO(`Long orderId`)는 tid를 문자열로 넣을 수 없다. `correlation.numeric_fields[]`에 기록하고, 지시서는 **tid 해시 기반 숫자 범위**를 쓰도록 안내한다.
  - 함수: `ListenerEnv.numericId(tid, n)` = `Math.floorMod(tid.hashCode(), 1_000_000_000L) * 1000 + n`. `0 ≤ n < 1000`이고, 결과는 10¹² 미만이며 `Long`/`BIGINT` 전용이다.
  - 충돌 확률: 해시 공간은 `String.hashCode`의 32비트를 10⁹로 접은 것이다. run당 테스트 1,000개 기준 충돌 확률은 약 5×10⁻⁴이다(생일 문제 근사 1000²/(2·10⁹), 문서화).
  - 필드가 `Integer`/`int`이거나 DB 컬럼이 `INT`이면 범위가 넘친다. 이때는 `numeric_range`를 쓰지 않고 `none`으로 둔다(경고).
  - 이 값으로 단언 범위를 한정할 수 있으면 `shared_correlated`로 둔다.
- 페이로드가 `String`·`byte[]`이고 내부 구조를 알 수 없으면 후보 없음 → 지시서가 본문의 JSON 파싱 코드(`objectMapper.readValue(payload, X.class)`)를 추적해 X에서 다시 찾는다. 그래도 없으면 `none`.
- 집계형(같은 행을 증감: `UPDATE … SET count = count + 1 WHERE day = ?`)이거나, 상관 필드 값이 DB에 기록되지 않으면 단언 범위를 한정할 수 없다 → `none`. **upsert 증감**(`INSERT … ON DUPLICATE KEY UPDATE c = c ± n`)은 키가 페이로드 필드에서 오더라도 집계형으로 본다(구현 중 Ruling — 카운터 키는 대개 저카디널리티 범주라 상관 단언이 다른 테스트와 겹칠 위험이 크다. 오판 시 비용은 폴백/직렬화로 느려지는 것뿐이다). 상관 필드는 **DB 쓰기**(INSERT 값, UPDATE SET/WHERE 키, DELETE WHERE)에 쓰여야 하며 SELECT에만 쓰이면 `uncertain`이다. 판정에는 `dependency-map`의 SQL 접근 종류(`update` 중 키가 상관 필드에서 오지 않는 경우)를 쓴다. 정적으로 확신할 수 없으면 `uncertain`으로 두고, 지시서 B4 확인 질문에서 사용자에게 고르게 한다.

`correlation`: `{"mode": "payload_field|numeric_range|none|uncertain", "field": "orderId", "candidates": [...], "numeric_fields": [...], "reason": "…"}`.

## 3. 격리 모드

### 3.1 모드 선택

| `isolation.mode` | 조건 | 실행 모델 | 락 |
|---|---|---|---|
| `shared_correlated` (기본) | `correlation.mode ∈ {payload_field, numeric_range}` | run당 1개 공유 SUT 컨테이너(`listener` 서비스, 원래 entrypoint) + run 스키마 1개 | `@ResourceLock("listener:<목적지>", READ)` + `batch:global` READ |
| `isolated_instance` (폴백) | (상관 `none` 또는 `competing_peers[]` 존재) + 대상 목적지 **외부화** + `injection.supported == true && injection.isolation_ok == true`(§4.2 프로브가 정본) | 테스트마다 SUT 인스턴스(`listener-isolated` 서비스, PropertiesLauncher + `/bbtg`) + 테스트별 스키마 + 목적지 `<원래>.<tid>` + group `<원래>.<tid>` | `batch:global` READ |
| `serialized` (최후) | 상관 `none`이고 위 조건 불충족(하드코딩 목적지·주입 불가·스키마 격리 불가), **경쟁 소비자 없음** | 공유 SUT | `@ResourceLock("listener:<목적지>", READ_WRITE)` + `batch:global` READ |

**바인딩 기반 Rabbit 리스너**: `@QueueBinding`으로 공유 exchange에 바인딩된 큐는 `isolated_instance` 후보가 아니다. 폴백 인스턴스가 `<q>.<tid>`를 같은 exchange·routing key에 바인딩하면 공유 테스트의 발행까지 받아 정확한 집계 단언이 깨지기 때문이다. 상관이 `none`이면 `serialized`로 간다.

**경쟁 소비자(`competing_peers[]`)**: 같은 토픽을 **같은 group**으로 구독하는 다른 Kafka 리스너 메서드나, **같은 큐**를 소비하는 다른 Rabbit 리스너 메서드가 있으면 메시지는 그중 한쪽에만 간다. 공유 SUT에서는 어느 메서드가 받을지 정할 수 없으므로, 상관 여부와 무관하게 `shared_correlated`·`serialized`를 쓸 수 없다. 이때 `isolated_instance` 조건(비대상 컨테이너 기동을 막아 대상만 남김)을 만족하면 그 모드를 쓰고, 아니면 `generation: unsupported`("경쟁 소비자 — 대상을 특정할 수 없음")로 둔다. 같은 클래스의 `@KafkaHandler` 메서드들은 한 컨테이너가 페이로드 타입으로 분기하므로 경쟁 소비자가 아니다(§4.1).

`uncertain`이면 batch-map에 `isolation.mode = serialized`, `pending_choice = true`로 기록한다. 지시서 확인 질문에서 셋 중 하나로 바꿀 수 있고, 무응답이면 `serialized`로 남는다(보수적). `inspect-batch --listener-isolation shared_correlated|isolated_instance|serialized`로 강제할 수 있다. 강제값과 조건의 조합별 결과는 요구사항명세 REQ-210f 표가 정본이다.

**인과 예시**: `StatsListener`는 `UPDATE PAGE_STATS SET view_count = view_count + 1 WHERE day = ?`로 집계한다. 그래서 `correlation.mode = none`이 된다. 토픽이 `${app.kafka.pageview-topic}`로 외부화돼 있고 프로브가 `isolation_ok=true`를 기록했으므로 `isolated_instance`로 간다. `AuditListener`는 집계형이면서 토픽이 하드코딩이라 `serialized`로 간다.

**DB 매트릭스**: run 스키마(공유 SUT)와 테스트별 스키마(폴백)는 2차 §5.3과 같은 조건, 즉 MySQL/MariaDB에서만 만든다. PostgreSQL이면 다음과 같이 동작한다.
- 공유 SUT는 compose의 기본 DB에 붙고, 상관 범위 teardown으로 정리한다(`isolation.run_schema = false`, 경고).
- `isolated_instance`는 쓸 수 없어 상관 `none` 진입점은 `serialized`로 간다.

**목적지 락의 의미**: `serialized` 테스트가 WRITE를 잡으면, 같은 목적지를 쓰는 `shared_correlated` 테스트(READ)도 그동안 멈춘다. 상관이 걸린 테스트라도 같은 리스너의 집계 상태를 바꿀 수 있기 때문이다. 목적지가 다른 테스트는 계속 병렬로 돈다. 2차 스케줄 테스트와 1차 배치 테스트도 `batch:global` READ라서 공존한다.

### 3.2 공유 SUT (`shared_correlated`, `serialized`)

`run-listener-tests`가 **테스트 JVM을 기동하기 전에** 한 번 띄우고, 모든 테스트가 끝나면 내린다.

1. run 스키마 `<base>_T<runId>shr`을 만든다. `TestSchema`와 같은 레지스트리와 DDL 전략을 쓴다(2차 §5.1, `app_migration`/`files`). 실행기가 Python에서 admin 접속으로 직접 실행한다.
2. `docker compose run -d --name bbtg-<RUN>-listener --label bbtg.run=<RUN> -e JAVA_TOOL_OPTIONS=<jacoco> listener --spring.datasource.url=<run 스키마> <동거 작업 무력화 인자>`로 띄운다. 무력화 인자는 2차 §2.2와 같다: `--spring.batch.job.enabled=false`, 외부화된 `@Scheduled` cron에 `-`, `--spring.quartz.auto-startup=false`. 하드코딩 스케줄 작업은 경고만 낸다.
3. **준비 게이트**(필수). 전부 성립해야 테스트를 시작한다. 하나라도 시한(`--ready-timeout`, 기본 120초)을 넘기면 exit 3과 로그 tail을 낸다.
   - Kafka: 공유 모드 진입점마다 consumer group이 `Stable`이고 구독 토픽의 모든 파티션이 할당돼 있어야 한다. 그 group의 실효 `auto.offset.reset`(`group.auto_offset_reset`, §4.1)이 `latest`(또는 `unknown` — 보수적으로 latest로 본다)이면 추가로 **모든 파티션에 커밋 오프셋이 존재**해야 한다. `earliest`이면 할당 전에 보낸 메시지도 처음부터 읽으므로 유실 위험이 없어 할당 확인으로 충분하다. 확인 방법: (`kafka-consumer-groups.sh --describe --group <g>`를 `docker exec`로 실행해 `CURRENT-OFFSET`이 `-`가 아닌지 본다). 할당만으로는 부족하다 — `latest` 정책에서 시작 위치는 할당 뒤 첫 poll에서 정해지므로, 할당과 위치 확정 사이에 보낸 메시지도 건너뛴다. spring-kafka의 기본 `ContainerProperties.assignmentCommitOption = LATEST_ONLY_NO_TX`는 `auto.offset.reset=latest`일 때 커밋 오프셋이 없는 파티션을 할당받으면 **확정된 현재 위치를 즉시 커밋**한다. 그래서 latest에서는 "커밋 오프셋 존재"가 "시작 위치 확정"과 같다(earliest에서는 커밋하지 않으므로 이 조건을 쓰면 게이트가 끝나지 않는다). `inspect-batch`가 `assignmentCommitOption`을 `NEVER`로 바꾼 설정을 탐지하면 경고하고, 게이트는 할당 확인 후 고정 5초를 더 기다린다(휴리스틱).
   - RabbitMQ: 대상 큐마다 `consumers ≥ 1`(management API).
   - 이유: Spring Boot의 Kafka consumer 기본값은 `auto-offset-reset=latest`다. 새 group에 파티션이 할당되기 전에 보낸 메시지는 **영영 소비되지 않는다**. 게이트가 없으면 첫 테스트들이 간헐적으로 실패한다.
4. 테스트에 넘기는 sys prop: `test.listener.shared.db-url`(호스트 기준 run 스키마 URL), `test.listener.shared.container`(컨테이너 이름, 진단용). run 스키마가 있으면 1차 `test.db.url`도 같은 run 스키마 URL로 넘긴다(정적 `Db`와 `sharedDb()`가 같은 스키마를 보게 한다). run 스키마가 없으면(PostgreSQL 등) 둘 다 `--db-url` 기본 DB다 — 공유 SUT도 그 DB에 붙는다.
5. 종료: `docker stop -t 10` → `docker rm`(JaCoCo `dumponexit`) → run 스키마 DROP → 레지스트리 `-`.

**공유 SUT 안에서의 데이터 규칙**: 테스트는 공유 스키마에 tid 범위의 참조 데이터를 넣는다(`ListenerEnv.sharedDb().executeFile(..., Map.of("TID", tid))` — 1차 정적 `Db` 는 쓰지 않는다, LB4 ③). teardown SQL도 tid 범위로만 지운다. teardown이 실패해도 다른 테스트를 오염시키지 않는다(상관 범위가 다르므로). 실행이 끝나면 run 스키마째 버려진다.

### 3.3 폴백 인스턴스 (`isolated_instance`)

`ListenerLauncher.startIsolated(tid, entryStem, extraArgs, startupAllowance)`(AutoCloseable):

1. `TestSchema.create(tid)`(2차 템플릿 재사용). 테스트가 try-with-resources로 먼저 연다(LB6).
2. 목적지 `<원래>.<tid>`를 만든다. Kafka는 AdminClient `createTopics`(파티션 1, RF 1), RabbitMQ는 `queueDeclare(durable=true, exclusive=false, autoDelete=false)`이다. 원래 큐에 DLX 인자(`x-dead-letter-exchange` 등)가 있으면 batch-map의 `rabbit.queue_arguments`를 그대로 복사해 선언한다. 만든 목적지는 run 레지스트리 `resources.txt`에 `+kafka-topic:<name>` / `+rabbit-queue:<name>`로 **생성 전에 예약**한다(2차 스키마 레지스트리와 같은 규칙).
3. `listener-isolated` 서비스를 `docker compose run -d`로 띄운다. 인자는 다음과 같다.
   - `--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.ListenerIsolationConfig`
   - `--bbtg.invoke.target=none --bbtg.invoke.exit=false`: 2차 오버라이드를 재사용해 `@Scheduled`를 no-op으로 막고, 호출은 하지 않는다.
   - `--bbtg.listener.target=<리스너 id 또는 FQN#method> --bbtg.listener.group-suffix=.<tid>`
   - `--<목적지 프로퍼티>=<원래>.<tid>`, `--spring.datasource.url=<테스트 스키마>`, 동거 작업 무력화 인자
   - `--spring.kafka.consumer.auto-offset-reset=earliest`: 토픽을 이 테스트 전용으로 새로 만들었으므로 처음부터 읽어도 안전하다. 할당과 발행의 경쟁이 사라진다. `@KafkaListener(properties = "auto.offset.reset=…")`처럼 리스너 수준에서 덮어쓴 경우에는 `ListenerIsolationConfig`가 기동 전에 대상 컨테이너의 `ContainerProperties.kafkaConsumerProperties`에 `auto.offset.reset=earliest`를 넣는다.
4. 준비 대기: 프로세스 stdout에서 `BBTG_LISTENER_READY target=<…> group=<…> assigned=<n>` 줄을 기다린다(§3.4). 시한은 `startupAllowance`다. 그다음 테스트가 발행하고 `awaitProcessed(…, group=<원래>.<tid>)`로 기다린다.
5. `close()`: `docker stop -t 10` → `docker rm` → **tid 범위 파생 목적지까지 삭제** → consumer group 삭제 → 레지스트리 `-`. 스키마 DROP은 바깥 try의 `TestSchema.close()`가 맡는다.
   - 파생 목적지: 폴백 인스턴스의 SUT는 `<원래>.<tid>`에서 파생된 토픽을 스스로 만든다. 예를 들어 기본 DLT `<원래>.<tid>.DLT`(브로커 auto-create), `@RetryableTopic` 재시도 토픽 `<원래>.<tid>-retry-*`다. `close()`는 `listTopics()`에서 **이름에 `.<tid>`가 들어간 토픽**을 모두 지운다. tid는 run 안에서 유일하므로 범위가 새지 않는다. Rabbit도 같은 규칙으로 `.<tid>`가 들어간 큐를 management API로 찾아 지운다. 예약 단계에서는 정적으로 아는 파생 이름(`dlt.topic`을 치환한 값)을 `+`로 미리 적어 둔다.
   - 회신·DLT 목적지가 **하드코딩**돼 있으면 폴백 인스턴스도 공유 목적지에 쓴다. 이때 프로브는 tid 헤더·페이로드로 걸러 내고, 공유 목적지는 지우지 않는다.
   - group 삭제: 컨테이너가 멈춘 뒤에도 브로커가 멤버 이탈을 처리하기 전에는 `GroupNotEmptyException`이 난다. 500ms 간격으로 최대 20회 재시도하고, 끝내 실패하면 누수로 남겨 exit 4로 드러낸다.
   - `resources.txt` 동시 기록 규칙은 2차 스키마 레지스트리와 같다(줄 단위 append, JVM 전역 `ReentrantLock` + `FileChannel.lock()`).

### 3.4 `ListenerIsolationConfig` (폴백 전용 그레이박스)

오버라이드 소스 `templates/override/io/bbtg/override/ListenerIsolationConfig.java`. 2차와 같은 방식으로 `run-listener-tests --build-override`가 SUT classpath로 컴파일해 `override.jar`에 넣는다. Kafka·Rabbit 클래스는 **리플렉션으로만** 참조한다. 하나만 있는 SUT에서도 컴파일되고 동작해야 하기 때문이다.

책임:

1. **비대상 컨테이너가 기동하지 않게 한다.** 리스너 컨테이너는 컨텍스트 refresh 마지막의 `SmartLifecycle` 시작 단계에서 뜬다.
   - Spring Kafka `KafkaListenerEndpointRegistry`와 Spring AMQP `RabbitListenerEndpointRegistry`의 phase는 각각 `AbstractMessageListenerContainer.DEFAULT_PHASE`(Kafka: `Integer.MAX_VALUE - 100`, Rabbit: `Integer.MAX_VALUE`)다. 이 클래스는 **그보다 먼저 시작하는 `SmartLifecycle`**(phase `Integer.MAX_VALUE - 1000`)이다.
   - `start()`에서 두 레지스트리의 `getListenerContainers()`를 순회하고, 컨테이너 빈(`getBeanNamesForType(MessageListenerContainer, false, false)`)도 함께 순회한다. 대상이 아닌 컨테이너는 `setAutoStartup(false)`로 바꾼다. 레지스트리는 `start()`에서 `isAutoStartup()`인 컨테이너만 기동하므로, 비대상 컨테이너는 **한 번도 group에 참여하지 않는다**. 공유 SUT의 파티션을 빼앗지 않는다는 뜻이다.
   - 컨테이너 id 매칭: `@KafkaListener(id)`가 있으면 그 값을 쓴다. 없으면 `org.springframework.kafka.KafkaListenerEndpointContainer#<n>`처럼 생성된 이름이므로, 대상은 **리스너 메서드**로 식별한다. 컨테이너의 `getContainerProperties().getMessageListener()`가 `MessagingMessageListenerAdapter`이면 그 handler method(리플렉션)의 `선언 클래스 FQN#메서드명`과 비교한다. Rabbit은 `AbstractMessageListenerContainer.getMessageListener()`의 adapter로 비교한다.
2. **대상 consumer group을 고유하게 만든다(Kafka).** 대상 컨테이너의 `getContainerProperties().setGroupId(<원래> + suffix)`를 기동 전에 호출한다. `ConcurrentMessageListenerContainer`는 `doStart()`에서 자식 컨테이너를 만들 때 이 값을 읽는다. 그러므로 공유 SUT의 group과 겹치지 않고, 리밸런스를 일으키지 않는다.
3. **준비 신호.** 대상 컨테이너가 파티션 할당을 받으면(Kafka: spring-kafka 3.1.4에는 파티션 할당 이벤트가 없으므로(`event/` 패키지 실측 — `ConsumerStartedEvent`만 존재) 기동 후 데몬 스레드가 200ms 간격으로 `MessageListenerContainer.getAssignedPartitions()`가 비지 않을 때까지 폴링; Rabbit: `AsyncConsumerStartedEvent` 수신 또는 `SimpleMessageListenerContainer.getActiveConsumerCount() ≥ 1` 폴링) stdout에 `BBTG_LISTENER_READY target=<…> group=<…> assigned=<파티션 수|consumers>` 1줄을 찍는다. 대상이 끝내 매칭되지 않으면 30초 뒤 `BBTG_LISTENER_READY target=<…> result=ERROR exception=ListenerNotFound candidates=<id 목록>`을 찍고 `System.exit(3)`한다.
4. **소스 확인(spring-kafka 3.1.4 / spring-rabbit 3.1.4)**: `KafkaListenerEndpointRegistry.startIfNecessary`는 `(contextRefreshed && alwaysStartAfterRefresh) || container.isAutoStartup()`, `RabbitListenerEndpointRegistry.startIfNecessary`는 `contextRefreshed || container.isAutoStartup()`이고 `contextRefreshed`는 `ContextRefreshedEvent`(= `finishRefresh`의 lifecycle `onRefresh` **이후**)에 켜진다 — 따라서 refresh 중 `start()` 시점에는 `isAutoStartup()`만 본다. Kafka `AbstractMessageListenerContainer.getGroupId()`는 `containerProperties.getGroupId()`를 우선하고 `ListenerConsumer` 생성(`doStart`) 시점에 읽는다. **refresh 이후 등록되는 컨테이너**(registry `contextRefreshed=true` 경로)는 autoStartup과 무관하게 기동되므로 차단되지 않는다 — 한계 §11.
5. **가정(실측 대상)**: (a) 2·3의 시점에 컨테이너 객체가 생성돼 있고 기동 전이다. (b) Kafka group 변경이 자식 컨테이너에 반영된다. `--probe-startup` ⑤(§4.2)가 fixture와 사용자 SUT에서 1회 실측한다. 가정이 깨지면 `listener-startup.json`의 `isolation_ok=false`가 되고 해당 진입점은 `serialized`로 내려간다.

**검토한 대안 — 프로퍼티만으로 차단**: `spring.kafka.listener.auto-startup=false`/`spring.rabbitmq.listener.simple.auto-startup=false`는 Boot가 만든 컨테이너 팩토리의 기본값만 바꾼다. 그래서 대상 컨테이너도 함께 멈추고, 대상만 다시 기동하려면 결국 컨텍스트 안의 코드가 필요하다. `@KafkaListener(autoStartup = "true")`로 명시한 컨테이너, 사용자 정의 팩토리, 컨테이너 빈에는 적용되지도 않는다. 주입 없이 대상만 남기는 방법은 없으므로 채택하지 않았다.

SUT 컨텍스트에 들어가는 bbtg 빈은 2차 3개(`BbtgOverrideConfig`, `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`) + `ListenerIsolationConfig` 1개, 총 **4개**다. 폴백 인스턴스에서만 들어간다.

### 3.5 `serialized` 모드의 단언

같은 목적지 테스트가 WRITE 락으로 직렬화되므로, 실행 중에는 다른 테스트가 이 리스너에 메시지를 보내지 않는다.
1. 기준선 조회(`before = db.count(…)`/`db.decimal(…)`)
2. 발행
3. 완료 장벽
4. `after - before`로 단언

공유 SUT의 run 스키마에 다른 목적지 테스트가 쓰는 행이 섞여 있어도 차분은 영향받지 않는다.

## 4. 컴포넌트 계약

### 4.1 `inspect-batch --listener <FQN#method>` (신규 `detect_listener.py`)

- 인자: 상호배타 그룹에 `--listener <FQN#method>`를 추가한다(기존 `--list | --job | --runner | --scheduled | --quartz`). 격리 강제는 **별도 플래그 `--listener-isolation shared_correlated|isolated_instance|serialized`**로 한다. 2차 `--isolation db-per-test|lock`은 `choices`가 고정돼 있어 값을 합치지 않는다. `--listener` 없이 `--listener-isolation`을 주면 exit 2다.
- 설정 해석(fail-closed): `--spring-profile <p>`와 `--prop key=value`를 받는다(둘 다 반복 가능). 우선순위는 `--prop` > `application-<p>.{yml,properties}`(뒤에 준 프로필 우선) > `application.{yml,properties}` > 플레이스홀더 기본값(`${k:default}`)이다. 해석한 값과 출처(`source: "prop|profile:<p>|application|default"`)를 batch-map에 저장한다.
  - **group·입력 목적지·Rabbit 입력 route 중 하나라도 해석되지 않으면** 그 진입점은 `generation: unsupported`("미해석 프로퍼티 <key> — `--prop` 또는 `--spring-profile`로 지정")가 되고 테스트를 생성하지 않는다. `unknown`을 런타임으로 넘기지 않는다.
  - 환경 변수·Config Server·암호화 값은 해석하지 않는다(한계 §11).
  - 실행기 `run-listener-tests`는 정적 해석과 런타임 값을 맞추기 위해, 같은 `--prop` 값을 공유 SUT 컨테이너에 `--key=value` 인자로 넘긴다(`--prop`을 실행기에도 받는다).
- `--list`: `message_listener` 행을 추가한다. 열은 kind, name, broker, destination, isolation.mode, completion.mode, runtime_verified다. `index.json`의 `kinds`에 `message_listener: n`을 넣는다.
- 탐지 규칙:
  - `@KafkaListener(topics|topicPattern|topicPartitions, groupId, id, containerFactory, concurrency, autoStartup, properties)`. `topicPattern`·`topicPartitions`는 `unsupported` 경고와 함께 등재한다. 클래스 수준 `@KafkaListener` + `@KafkaHandler`는 메서드별 진입점으로 나누고, 목적지와 group은 공유한다.
  - `@RabbitListener(queues|queuesToDeclare|bindings, id, containerFactory, ackMode, concurrency)`. `bindings`(`@QueueBinding`)면 큐 이름, exchange, routing key를 기록한다. 테스트는 **exchange + routing key로 발행**한다(SUT의 실제 경로). 큐에 직접 발행하는 것은 `queues`만 있을 때다.
  - `@JmsListener(destination)`, `@SqsListener(value|queueNames)`: `runtime_verified: false`, `generation: "unsupported"`.
  - 목적지 외부화: `"${app.x.topic}"` 또는 `"#{'${…}'}"` → `destination.externalized=true, property`. 리터럴은 `false`.
  - 오류 처리: `DefaultErrorHandler`/`CommonErrorHandler` 빈, `DeadLetterPublishingRecoverer`(목적지 리졸버 람다가 있으면 `dlt.topic = "unknown"` + 경고, 없으면 `<topic>.DLT`), `FixedBackOff`/`ExponentialBackOff` 리터럴, `@RetryableTopic(attempts, dltTopicSuffix, retryTopicSuffix)`, `ErrorHandlingDeserializer` 설정(`spring.kafka.consumer.value-deserializer` 또는 `DefaultKafkaConsumerFactory` 생성식). Rabbit은 `RetryInterceptorBuilder`·`spring.rabbitmq.listener.simple.retry.*`·`x-dead-letter-exchange`/`x-dead-letter-routing-key` 큐 인자(`QueueBuilder…deadLetterExchange(…)`)·`RejectAndDontRequeueRecoverer`/`RepublishMessageRecoverer`를 본다.
  - 회신: `@SendTo("<topic|exchange/routingKey>")` → `reply.destination`.
  - 메서드 수식: `@Async`, `@Transactional`, `Acknowledgment` 파라미터(manual ack), `@Header` 파라미터, 반환형.
  - 직렬화: `spring.kafka.consumer.value-deserializer`(`JsonDeserializer`/`StringDeserializer`/`ErrorHandlingDeserializer` + delegate), `spring.json.trusted.packages`, `spring.json.value.default.type`, `JsonDeserializer.USE_TYPE_INFO_HEADERS`, Rabbit `Jackson2JsonMessageConverter` 빈 → `serialization.format = json|string|bytes`, `type_headers: true|false`. Kafka `JsonDeserializer`가 기본 타입 없이 type header(`__TypeId__`)를 요구하면, 프로브가 `__TypeId__: <DTO FQN>` 헤더를 붙이도록 `serialization.type_header`를 기록한다(문자열만 기록하고 DTO import는 하지 않는다).
  - 상관: §2.4. 완료 장벽: §2.2·§2.3 표.
  - `injection`: 2차 `scheduled-startup.json`과 같은 방식으로 `listener-startup.json`(§4.2)에서 읽는다.
  - 동거 작업: 같은 앱의 다른 리스너(`coexisting[]`), 스케줄 작업, Batch Job, Runner를 기록한다. 공유 SUT에서는 다른 리스너가 같이 돌아도 된다. 다른 목적지를 구독하기 때문이다. 단, **같은 목적지를 구독하는 리스너가 둘 이상**이면 group이 다를 때 메시지가 양쪽에서 처리된다. 이를 `fanout_peers[]`로 기록하고, 지시서는 두 리스너의 결과를 함께 단언하도록 안내한다.
  - **경쟁 소비자**: 해석값(토픽+group 또는 큐)이 같은 다른 리스너 메서드를 `competing_peers[]`로 기록한다(§3.1). 클래스 수준 `@KafkaListener`의 `@KafkaHandler`들은 제외한다.
  - 병렬 안전 판정 `parallel_safety.verdict`: `shared_correlated` → `partitioned`(1차 의미와 맞춤), `serialized` → `shared_scan`, `isolated_instance` → `partitioned`.

```json
{
  "kind": "message_listener",
  "name": "com.example.order.listener.OrderEventListener#onOrderCreated",
  "source_file": "src/main/java/com/example/order/listener/OrderEventListener.java",
  "file_stem": "order-event-listener-on-order-created",
  "pascal_name": "OrderEventListenerOnOrderCreated",
  "broker": "kafka",
  "destination": {"name": "orders", "externalized": true, "property": "app.kafka.order-topic", "default": "orders", "source": "application"},
  "rabbit": null,
  "group": {"id": "order-svc", "source": "groupId", "auto_offset_reset": "latest"},
  "container": {"id": null, "factory": "kafkaListenerContainerFactory", "concurrency": 1, "ack_mode": "BATCH"},
  "start_method": {"class": "com.example.order.listener.OrderEventListener", "method": "onOrderCreated", "signature": "void onOrderCreated(OrderCreated)", "async": false, "transactional": true},
  "payload": {"type": "com.example.order.listener.OrderCreated", "fields": [{"name": "orderId", "java_type": "String"}, {"name": "amount", "java_type": "BigDecimal"}]},
  "serialization": {"format": "json", "type_header": null, "error_handling_deserializer": true},
  "error_handling": {"handler": "DefaultErrorHandler", "backoff": {"kind": "fixed", "interval_ms": 200, "max_attempts": 3}, "dlt": {"topic": "orders.DLT"}, "retryable_topic": null, "non_retryable": ["com.example.order.listener.InvalidOrderException"]},
  "reply": null,
  "correlation": {"mode": "payload_field", "field": "orderId", "candidates": ["orderId"], "numeric_fields": [], "reason": "orderId → OrderLedgerMapper.insert(order_id)"},
  "completion": {"mode": "offset_commit", "reason": null},
  "isolation": {"mode": "shared_correlated", "supported_modes": ["shared_correlated", "isolated_instance", "serialized"], "schema_template": "orderdb_${TID}", "ddl_strategy": "files", "ddl": ["docker/init-db/00-init-schema.sql"]},
  "injection": {"supported": true, "isolation_ok": true, "_types": "supported: true|false|\"unknown\"(listener-startup.json 없음)", "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher", "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib"},
  "coexisting": [{"kind": "message_listener", "name": "com.example.order.listener.StatsListener#onPageView", "destination": "page-views"}, "…"],
  "fanout_peers": [],
  "competing_peers": [],
  "generation": "supported",
  "runtime_verified": true,
  "parallel_safety": {"verdict": "partitioned", "partition_keys": ["orderId"], "tables": [{"name": "ORDER_LEDGER", "access": "insert"}], "reasons": ["tid 상관 필드 orderId 로 단언 범위 한정"]},
  "warnings": []
}
```

Rabbit 진입점은 `"rabbit": {"routes": {"input": {"vhost": "/", "exchange": "inventory", "exchange_type": "topic", "routing_key": "stock.updated", "queue": "stock.q", "binding_arguments": {}}, "dlq": {"vhost": "/", "exchange": "inventory.dlx", "exchange_type": "direct", "routing_key": "stock.dead", "queue": "stock.dlq", "binding_arguments": {}}, "reply": null}, "queue_arguments": {"x-dead-letter-exchange": "inventory.dlx", "x-dead-letter-routing-key": "stock.dead"}, "ack_mode": "AUTO"}`을 가진다. `destination.name`은 입력 큐 이름이다.

### 4.2 `run-listener-tests`

```
python3 $CLAUDE_PLUGIN_ROOT/skills/run-listener-tests/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <p> \
  --test-classes <A,B> --base-package com.example \
  --db-url jdbc:mysql://localhost:13307/orderdb --db-admin-user root --db-admin-password … \
  [--kafka-bootstrap localhost:19092] [--rabbit-url amqp://guest:guest@localhost:5673] [--rabbit-mgmt-url http://localhost:15673] \
  [--wiremock-url …] [--batch-parallelism N] [--run-id X] [--no-coverage] [--include-tags diagnostic] \
  [--build-override] [--probe-startup] [--ready-timeout SEC] [--skip-package] [--test-timeout SEC] [--no-shared]
```

- 인자는 2차 `run-scheduled-job`에서 **상속**한다(`--db-*`, `--server-dir`, `--test-task`, `--test-cmd`, `--skip-package`, `--test-timeout`, `--include-tags`). 공통 코드는 `common_lib`로 옮긴다: 스키마 레지스트리, 누수 검사, SIGINT 정리, precheck, override 빌드. `run-scheduled-job`의 외부 동작(selftest·E2E-S*)은 바꾸지 않는다.
- `--build-override`: 2차와 같다. `ListenerIsolationConfig`를 함께 컴파일한다. Kafka/AMQP jar가 classpath에 없어도 컴파일된다(리플렉션 전용).
- `--probe-startup`: 별도 compose 프로젝트에서 실측하고 `.bbtg/artifacts/test-env/listener-startup.json`에 기록한다.
  1. 공유 SUT 기동 → 준비 게이트 통과까지 걸린 시간(`shared_ready_seconds`)
  2. `listener-isolated`로 fixture 대상 1개를 지정해 `BBTG_LISTENER_READY`가 나올 때까지 걸린 시간(`isolated_ready_seconds`)
  3. GRANT 유효
  4. 비대상 컨테이너가 group·큐에 참여하지 않았는지: 공유 group의 멤버 수와 공유 Rabbit 큐의 consumers 수(`rabbitmqctl list_queues`)가 프로브 전후로 같아야 한다. 비교할 공유 group·큐가 하나도 없으면 증거가 없으므로 실패로 본다.
  5. 대상이 정식 표기로 소비하는지: Kafka는 group이 `<원래>.<프로브 tid>`인지 `describeConsumerGroups`로 본다(인자 `--bbtg.listener.group-suffix=.<tid>`를 그대로 이어 붙인 값). Rabbit은 큐 `<원래>.<프로브 tid>`의 consumers ≥ 1이고 원래 큐의 consumers가 늘지 않았는지 본다.

  ④⑤가 성립하면 `isolation_ok=true`다. 비-Boot jar이면 `injection_ok=false`, `isolation_ok=false`로 두고 exit 0이다. 이 경우 `isolated_instance`는 쓸 수 없어 `serialized`로 내려간다. Boot 레이아웃인데 ②가 실패하면 exit 3이다. 권장 allowance는 `ceil(isolated_ready_seconds × 2 × (1 + 병렬도/4))`를 `[10, 120]` 범위로 자른 값이다.
- 실행 흐름:
  1. precheck: compose 서비스 `listener`(원래 entrypoint), `listener-isolated`(PropertiesLauncher + `/bbtg`, 폴백 테스트가 있을 때만), 브로커 서비스를 확인한다. 브로커 호스트 포트에 접속할 수 있는지, Rabbit management API가 응답하는지, 스키마 생성 권한이 있는지도 본다.
  2. compose 기반 서비스(`db`, `wiremock`, `kafka`, `rabbitmq`)는 `up -d --wait`로 띄운다. 1·2차와 같다.
  3. 공유 SUT 기동 + 준비 게이트(§3.2). `--no-shared`이면 생략하고, 이때 공유 모드 테스트 클래스가 있으면 exit 3이다.
  4. 테스트 JVM 실행(1차 루프 그대로). sys prop은 §4.3 `ListenerEnv` 목록이다.
  5. 공유 SUT 종료 → 커버리지 exec 머지(1차 `--server-dir` 공유).
  6. 누수 검사: 컨테이너(label), 스키마(2차 규칙), **브로커 자원**을 본다. 브로커 자원은 Kafka 토픽 이름에 `.T<runId>`가 들어간 것, consumer group 이름에 `.T<runId>`·`bbtg-probe-T<runId>`가 들어간 것, Rabbit 큐 이름에 `.T<runId>`·`bbtg-probe-T<runId>`가 들어간 것이다. 남은 것이 있으면 exit 4이고 목록을 출력한다. 삭제는 하지 않는다.
- **SIGINT/SIGTERM/타임아웃**: 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 `resources.txt`에 남은 브로커 자원 삭제(`docker compose -p <p> exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --delete --topic …`, `/opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server localhost:9092 --delete --group …`, `exec -T rabbitmq rabbitmqctl delete_queue …` — `apache/kafka` 이미지는 `/opt/kafka/bin`이 PATH에 없으므로 절대경로를 쓴다) → 레지스트리 스키마 DROP → exit ≠ 0. 다른 run의 자원은 건드리지 않는다.
- exit code는 1차와 같다(0/1/3/4).

### 4.3 템플릿 (`generate-listener-tests/templates/`)

같은 패키지로 복사하는 지원 클래스(1·2차 `BatchLauncher`·`TestSchema`·`SchemaDb`·`MiniJson`·`WireMockStubs`·`Db` 재사용 + 신설):

**`ListenerEnv`**: sys prop과 batch-map 접근을 맡는다.

| 메서드 | 의미 |
|---|---|
| `static Map<String,Object> entry(String entryStem)` | `test.listener.batch-map-dir`의 `<entryStem>.json` |
| `static String group(String entryStem)` / `destination(entryStem)` | batch-map 값 |
| `static void awaitDb(SchemaDb db, String countSql, long expected, Duration timeout, Object... args)` | 200ms 폴링, 시한 초과 시 `AssertionError("DB 종단 상태 미도달…")` — `terminal_topic`/`poll_only` 관측용(구현 중 추가) |
| `static SchemaDb sharedDb()` | `test.listener.shared.db-url` 접속(공유 SUT의 run 스키마) |
| `static long numericId(String tid, int n)` | §2.4 숫자 상관 |
| `static String kafkaBootstrap()` / `rabbitUri()` / `rabbitMgmtUri()` | `test.kafka.bootstrap`·`test.broker.url`(기존 키 재사용)·`test.rabbit.mgmt-url` |

**`KafkaProbe`** (AutoCloseable):

| 메서드 | 의미 |
|---|---|
| `static KafkaProbe open(String tid)` | 프로듀서(`acks=all`, String/byte[] 직렬화) 1개. 소비 기능은 `subscribe`로 연다 |
| `Sent send(String topic, String key, String value, Map<String,String> headers)` | `bbtg-tid` 헤더 자동 부착. 동기 전송 → `Sent{topic, partition, offset}` |
| `void awaitProcessed(Sent sent, String group, Duration timeout)` | §2.2 |
| `Subscription subscribe(String topic)` | group 없이 `assign`한다(group 조인·리밸런스·커밋 없음). `partitionsFor`로 모든 파티션을 구한 뒤 **`endOffsets(partitions)`를 즉시 조회해 그 오프셋으로 `seek`**하고, 기록한 시작 오프셋 이상만 본다. `seekToEnd`는 다음 poll까지 위치를 정하지 않는 지연 평가여서 구독과 첫 poll 사이의 메시지를 놓칠 수 있으므로 쓰지 않는다. 토픽이 아직 없으면(DLT·회신 토픽은 첫 발행 때 생긴다) `createTopics`로 만들고(이미 있으면 무시) 시작 오프셋을 0으로 둔다 |
| `Subscription.awaitRecord(Predicate<Rec>, Duration)` → `Rec{key, value, headers}` | 조건 일치 1건까지 폴링. 타임아웃이면 `AssertionError("메시지 미수신: topic=… filter=… seen=<n>")` |
| `Subscription.recordsWithTid(Duration quiet)` | `bbtg-tid` 헤더 또는 값에 tid가 들어 있는 레코드 목록. `quiet` 동안 새 레코드가 없으면 반환한다(부정 단언용, 장벽 뒤에 호출) |
| `void close()` | 프로듀서·컨슈머 닫기. `assign` 방식이고 `group.id`를 주지 않으므로 consumer group이 생기지 않는다(누수 대상 아님) |

**`RabbitProbe`** (AutoCloseable): `open(tid)`, `publish(Route route, body, headers)`(mandatory + confirm, §2.3), `awaitProcessed(String queue, Duration)`(§2.3), `subscribe(Route route)` → 임시 `bbtg-probe-<tid>-<n>` 큐(`exclusive`, `autoDelete`)를 route의 **exchange에 원래 바인딩과 같은 routing key 패턴·바인딩 인자(headers exchange의 `x-match` 포함)로 바인딩**해 복제본을 받는다. 원본 큐의 경쟁 소비자가 되지 않기 위해서다. DLQ 관측도 DLX exchange + dead-letter routing key route로 같은 방식을 쓴다. **기본 exchange(`""`)로 큐 이름에 직접 보내는 출력**(예: `@SendTo("queueName")`)은 바인딩할 수 없으므로 이번 릴리스에서 관측 `unsupported`(경고, 🔵)다. `awaitMessage(Predicate, Duration)`, `messagesWithTid(Duration quiet)`, `close()`(임시 큐 삭제).

`Route`는 batch-map의 `rabbit.routes` 객체(`{input|dlq|reply: {vhost, exchange, exchange_type, routing_key, queue, binding_arguments}}`)에서 만든다: `RabbitProbe.route(entryStem, "input"|"dlq"|"reply")`. 입력 route는 `@QueueBinding`이면 그 exchange·key를 쓴다. `queues`만 있으면 기본 exchange + 큐 이름을 쓴다(이 경우 큐 이름이 routing key이므로 발행은 가능하다).

**`ListenerLauncher`** (AutoCloseable, 폴백): `startIsolated(tid, entryStem, extraArgs, startupAllowance)`(§3.3), `destination()`(`<원래>.<tid>`), `group()`, `stop()`/`close()`. `--dry-run`(selftest용, docker 미호출)은 조립된 명령, 목적지 이름, 레지스트리 줄을 출력한다.

**`override/io/bbtg/override/ListenerIsolationConfig.java`**: §3.4.

Maven/Gradle 의존: 프로브는 `kafka-clients`와 `amqp-client`를 쓴다. SUT가 `spring-kafka`/`spring-rabbit`을 쓰면 이 jar들은 이미 runtime classpath에 있다. 그래도 **test classpath에 있다고 보장할 수는 없다**(scope). 지시서 L4는 test classpath에 두 의존이 있는지 검사한다. 없으면 생성을 멈추고 Maven(`<scope>test</scope>`)·Gradle(`testImplementation`) 추가 문구를 안내한다. README 전역 정책에 따라 빌드 파일은 자동으로 수정하지 않는다.

### 4.4 `check-test-code --profile listener` (LB1~LB8)

대상 메서드: `@Test`/`@ParameterizedTest`/`@RepeatedTest`/`@TestFactory`. 대상 호출: `.send(`, `.publish(`, `.publishToQueue(`, `.awaitProcessed(`, `.awaitRecord(`, `.awaitMessage(`, `ListenerLauncher.startIsolated(`. 헬퍼 메서드 안의 호출은 추적하지 않는다(1·2차와 같은 한계).

| 규칙 | 내용 |
|---|---|
| LB1 | 인프로세스·SUT 결합 금지: `@SpringBootTest`, `@EmbeddedKafka`, `@SpringRabbitTest`, `@KafkaListener`/`@RabbitListener`(테스트 코드), `SpringApplication.run`, 대상 리스너 클래스 `new`, SUT 패키지(`--base-package`)의 DTO import(지원 클래스 패키지는 제외) |
| LB2 | 관측 단언 필수: `assert*` 인자가 DB 조회(`db().`, `sharedDb()`, `Db.`) 또는 프로브 수신 결과(`awaitRecord`/`awaitMessage`가 돌려준 값, `recordsWithTid`/`messagesWithTid`)를 포함해야 한다. `Sent`/`offset`만 단언하면 위반 |
| LB3 | 타임아웃 리터럴: 대상 호출의 `Duration.ofX(N)` 리터럴이 모두 ≤ 10분 |
| LB4 | 상관: `shared_correlated` 진입점 테스트는 ① `send`/`publish` 인자(또는 같은 메서드에서 만든 페이로드 문자열 변수)에 `tid`가 들어가야 하고 ② DB 단언 SQL 문자열이나 그 바인딩 인자에 `tid`/`TID`가 들어가야 한다(수신자가 `sharedDb()`/`db()`를 담은 별칭 변수여도 같다). `serialized`는 ② 대신 기준선 변수(`before`)를 쓰는지 본다. ③ 공유 모드(`shared_correlated`/`serialized`)는 1차 정적 `Db.count/string/decimal/execute/executeFile/update(`를 쓰지 않는다 — run 스키마는 `ListenerEnv.sharedDb()`로 접근한다(`isolated_instance`는 `TestSchema.db()`) |
| LB5 | 완료 모드별 장벽 선행: 0·불변·`assertFalse`·`isEmpty`를 단언하는 부정 단언(`assertEquals(0, x)`/`assertEquals(x, 0)`·`assertTrue(x == 0)`·`assertNull`·AssertJ `isZero()`/`isEqualTo(0)`/`isEmpty()`/`hasSize(0)`/`isNull()`/`isFalse()` 포함) 앞에는 같은 메서드 안에서 장벽이 먼저 나와야 한다. `offset_commit`이면 `awaitProcessed(`가 필요하다. `terminal_topic`이면 **종단 관측**이 필요하다 — `awaitRecord(`로 DLT 레코드를 받거나 `awaitDb(`로 종단 상태를 확인해야 하고, `awaitProcessed(`만 있으면 위반이다. `poll_only` 진입점에는 부정 단언 자체가 위반이다 |
| LB6 | 수명: `KafkaProbe`/`RabbitProbe`/`ListenerLauncher`/`TestSchema`는 try-with-resources 또는 `finally`의 `close()` 안에서만 쓴다 |
| LB7 | 락: `isolation.mode`에 맞는 `@ResourceLock` 선언(§3.1 표) + `batch:global` READ |
| LB8 | 로그 단언 금지(`docker logs`·`stdout()`를 assert 인자로 사용) |

### 4.5 compose 레시피 (`prepare-test-env` 확장)

`prepare-test-env`는 이미 브로커를 탐지한다(D7, `brokers[]`). 이번에는 **실행 가능한 서비스 블록**과 **리스너 서비스 2개**를 산출물에 추가한다.

```yaml
  kafka:
    image: apache/kafka:3.8.0
    environment:
      KAFKA_NODE_ID: 1
      KAFKA_PROCESS_ROLES: broker,controller
      KAFKA_LISTENERS: INTERNAL://:9092,EXTERNAL://:19092,CONTROLLER://:9093
      KAFKA_ADVERTISED_LISTENERS: INTERNAL://kafka:9092,EXTERNAL://localhost:19092
      KAFKA_LISTENER_SECURITY_PROTOCOL_MAP: INTERNAL:PLAINTEXT,EXTERNAL:PLAINTEXT,CONTROLLER:PLAINTEXT
      KAFKA_INTER_BROKER_LISTENER_NAME: INTERNAL
      KAFKA_CONTROLLER_LISTENER_NAMES: CONTROLLER
      KAFKA_CONTROLLER_QUORUM_VOTERS: 1@kafka:9093
      KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR: 1
      KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR: 1
      KAFKA_TRANSACTION_STATE_LOG_MIN_ISR: 1
      KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS: 0
      KAFKA_AUTO_CREATE_TOPICS_ENABLE: "true"
    ports: ["19092:19092"]
    healthcheck: { test: ["CMD-SHELL", "/opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list"], interval: 5s, retries: 24 }

  rabbitmq:
    image: rabbitmq:3.13-management
    environment:
      RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS: "-rabbit collect_statistics_interval 500"
    ports: ["5673:5672", "15673:15672"]
    healthcheck: { test: ["CMD", "rabbitmq-diagnostics", "-q", "ping"], interval: 5s, retries: 24 }

  listener:            # 공유 SUT — 원래 entrypoint (참 블랙박스)
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [listener]
    depends_on: { db: { condition: service_healthy }, kafka: { condition: service_healthy }, rabbitmq: { condition: service_healthy } }
    environment: { TZ: UTC, SPRING_DATASOURCE_URL: …, SPRING_DATASOURCE_USERNAME: …, SPRING_DATASOURCE_PASSWORD: …, SPRING_KAFKA_BOOTSTRAP_SERVERS: "kafka:9092", SPRING_RABBITMQ_HOST: rabbitmq, SPRING_RABBITMQ_PORT: "5672", JAVA_TOOL_OPTIONS: "${JAVA_TOOL_OPTIONS:-}" }
    volumes: [ "./jacoco-agent:/jacoco", "./jacoco-output:/jacoco-output" ]
    entrypoint: ["java", "-jar", "/app/app.jar"]

  listener-isolated:   # 폴백 — PropertiesLauncher + /bbtg 오버라이드 (그레이박스)
    # listener 와 동일 + volumes 에 ./bbtg-override:/bbtg:ro, entrypoint 는 2차 scheduled-inject 와 같은 PropertiesLauncher 형식
```

- **브로커는 run 전용이어야 한다.** 공유 SUT는 실제 group 이름(예: `order-svc`)으로 참여한다. 이전 실행이나 다른 환경의 커밋 오프셋·잔여 메시지가 있는 브로커에 붙으면 남은 메시지가 run 스키마로 재생된다. `run-listener-tests` precheck가 다음을 확인한다.
  1. `--kafka-bootstrap`이 compose 프로젝트의 `kafka` 서비스 포트를 가리키는지 본다. 아니면 경고하고, `--allow-external-broker`가 없으면 exit 3이다.
  2. 공유 모드 진입점의 group에 커밋 오프셋이 이미 있으면 LAG을 보고, 0이 아니면 exit 3("이전 메시지 잔존 — 브로커 볼륨을 비우거나 `compose down -v`")이다.
  3. 토픽 auto-create 여부는 조회하지 않는다. 정적 브로커 설정은 `kafka-configs --entity-default`로 보이지 않는다. 대신 `--precreate-topics`(기본 on)가 입력·DLT·회신 토픽을 `--if-not-exists`로 멱등 생성하고, 새로 만든 토픽만 레지스트리에 기록해 종료 시 지운다.
- 호스트 포트(19092·5673·15673)는 1·2차 포트(13307·9091)와 겹치지 않게 골랐다. `prepare-test-env --kafka-host-port/--rabbit-host-port/--rabbit-mgmt-host-port`로 바꿀 수 있다.
- `KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS=0`: 브로커 기본값(3초)이면 group 생성마다 리밸런스가 늦어진다. 게이트와 폴백 기동 시간을 줄이려고 0으로 둔다.
- **2차 스케줄 서비스(`scheduled`/`scheduled-inject`)**: 브로커가 탐지되면 같은 `SPRING_KAFKA_BOOTSTRAP_SERVERS`/`SPRING_RABBITMQ_*` 환경과 `depends_on`을 추가한다(§6 스케줄 발행 관측).
- Rabbit 접속 프로퍼티가 `spring.rabbitmq.addresses`이면 `SPRING_RABBITMQ_ADDRESSES`를 쓴다. Kafka 접속 키가 `spring.kafka.consumer/producer.bootstrap-servers`처럼 분리돼 있으면 해당 키들을 모두 덮는다(`brokers[].app_config_key` 확장 → `app_config_keys[]`).

### 4.6 `plan-tests --entry-kind listener` 케이스

| 케이스 | 전제(batch-map) | 기대 |
|---|---|---|
| `happyPath_<method>` | 항상 | 발행 → 장벽 → tid 범위 DB 결과 |
| `invalidPayload_<method>` | 본문에 검증 분기(throw / early return)가 있음 | 장벽 → DB 불변. DLT가 있으면 `bbtg-tid` 레코드 1건 |
| `poisonMessage_<method>` | `serialization.error_handling_deserializer == true` 또는 `format ∈ {string, bytes}`(Kafka); Rabbit은 `MessageConversionException` 처리 경로 | 역직렬화 불가 본문 → 장벽 → DB 불변 + DLT/DLQ 1건. **`ErrorHandlingDeserializer`가 없는 JSON 리스너는 생성하지 않는다.** 독성 메시지가 공유 SUT의 컨슈머를 무한 재시도 루프에 빠뜨릴 수 있기 때문이다(경고 + note) |
| `retryThenDlt_<method>_<external>` | 외부 호출 + error_handling.dlt | WireMock 5xx(`/t/<tid>/…`) → 장벽 → DLT 1건(헤더 tid) + WireMock 요청 수 = `max_attempts` |
| `retryRecovers_<method>_<external>` | 외부 호출 + backoff max_attempts ≥ 2 | WireMock 시나리오(1회 5xx 후 200) → 장벽 → DB 결과 1건 + 요청 수 2 |
| `reply_<method>` | `reply.destination` | `subscribe(reply)` 먼저 → 발행 → `awaitRecord(tid 포함)` 페이로드 단언 |
| `duplicateDelivery_<method>` | 본문에 존재 확인(`existsBy…`/`SELECT … FOR UPDATE`/`INSERT IGNORE`/`ON DUPLICATE KEY`) | 같은 메시지 2회 → 장벽 2회 → DB 1건 |
| `fanout_<method>` | `fanout_peers[]` | 두 리스너 결과 모두 |
| `isolatedHappyPath_<method>` | `isolation.mode = isolated_instance` | 폴백 인스턴스 + 테스트 스키마 전체 단언(집계값 정확 일치) |
| `serializedDelta_<method>` | `isolation.mode = serialized` | 기준선 차분 |
| `scheduledPublish_<scheduled>` | **2차 진입점**의 호출 트리에 `KafkaTemplate.send`/`RabbitTemplate.convertAndSend`(find-external-calls `event_publish`) | `subscribe(topic)` → 주입 호출(2차 `InvokeLauncher`) → `awaitRecord(tid 범위 setup 값 포함)` |

JMS/SQS 진입점은 같은 케이스 표를 `generation: unsupported` 표기와 함께 제안만 한다.

### 4.7 라우팅 결정표 보강

`commands/create.md`: `inspect-batch --list`의 kind에 `message_listener`가 있으면 `generate-listener-tests`로 보낸다. 다른 kind와 섞여 있으면 배치 → 스케줄 → 리스너 순으로 진행하고, pre-step(compose·DDL·override.jar·probe)은 한 번만 한다. `@RestController`와 공존하면 기존 규칙대로 사용자에게 확인한다.
`commands/run.md`: `*ListenerBlackBoxTest` → `run-listener-tests`. 혼합이면 실행기를 순서대로 돌리고 `--server-dir`을 공유한다.

## 5. 데이터 흐름 (지시서 L0~L6)

1. **Pre-Step**: `prepare-test-env`(브로커 서비스 + `listener`/`listener-isolated`) → `run-listener-tests --build-override --probe-startup`.
2. **L0** `inspect-batch --listener <FQN#method>`(진입점별), `--list`.
3. **L1~L3** 1·2차와 같다: `scan-test-assets --entry`, `inspect-stack`, `plan-tests --entry-kind listener`, `dependency-map --entry-kind listener`(시작 메서드 1개, Runner 경로 재사용), `find-external-calls` → `inspect-batch --external-calls`, `derive-test-data --dependency-map`(상관 필드 값을 `${TID}` 기반으로 생성).
4. **L4** 코드 생성: 템플릿 복사, 클래스 `{Pascal}ListenerBlackBoxTest`, `sql/{file_stem}-setup.sql`/`-teardown.sql`(공유 모드는 tid 범위 DELETE), `wiremock/{file_stem}-…json`, 페이로드는 리터럴 JSON 텍스트 블록.
5. **L5** `check-test-code --profile listener --batch-map …`.
6. **L6** `run-listener-tests …` → `assess-coverage` → `assess-mutation`(`--restart-cmd "docker compose … build listener listener-isolated"`, `--test-cmd "… run-listener-tests … --no-coverage"`).

## 6. `@Scheduled`가 발행하는 메시지의 관측 (2차 연장)

- `find-external-calls`가 2차 진입점 호출 트리에서 `event_publish`를 찾으면, `plan-tests --entry-kind scheduled`가 `scheduledPublish_<method>` 케이스를 추가한다.
- 2차 테스트 클래스 안에서 `KafkaProbe`/`RabbitProbe`를 쓴다. 순서: `TestSchema` → setup(tid 값) → `probe.subscribe(topic)` → `InvokeLauncher.launch(...)` → `invoke().ok()` → `awaitRecord(r -> r.value().contains(tid))` 페이로드 단언 + DB 상태(SB2) 단언.
- `check-test-code --profile scheduled`의 SB2는 프로브 수신 결과를 관측 단언으로 인정하도록 확장한다(DB 단언은 여전히 1개 이상 필요). SB5는 `subscribe(`도 런처보다 앞에 오도록 setup 호출 목록에 포함한다.
- **Kafka만 지원한다.** Rabbit 발행(`RabbitTemplate.convertAndSend(exchange, routingKey, …)`)을 관측하려면 exchange와 routing key가 모두 필요하다. 그런데 현재 `find-external-calls`의 `event_channel`은 발행 호출의 첫 인자만 기록한다. Rabbit 쪽 `scheduledPublish`는 `find-external-calls`의 route 보존 확장과 함께 🔵(Could)로 미룬다. 지시서는 Rabbit 발행을 발견하면 "관측 미지원 — DB 단언만"이라고 note를 남긴다.
- 실행기는 2차 `run-scheduled-job`이다. 브로커 sys prop(`test.kafka.bootstrap`, `test.broker.url`, `test.rabbit.mgmt-url`)을 추가로 전달하고, 누수 검사에 `bbtg-probe-T<runId>` 자원을 포함한다.

## 7. 테스트 코드 패턴 (발췌)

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
            String body = """
                {"orderId":"%s-1","amount":1200.00}""".formatted(tid);
            KafkaProbe.Sent sent = kafka.send(ListenerEnv.destination(STEM), tid + "-1", body, Map.of());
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
                    """
                    {"orderId":"%s-1","amount":-5}""".formatted(tid), Map.of());
            kafka.awaitProcessed(sent, ListenerEnv.group(STEM), Duration.ofSeconds(30));      // LB5: 부정 단언 전 장벽
            assertEquals(0, ListenerEnv.sharedDb().count("SELECT COUNT(*) FROM ORDER_LEDGER WHERE order_id = ?", tid + "-1"));
            KafkaProbe.Rec dead = dlt.awaitRecord(r -> tid.equals(r.headers().get("bbtg-tid")), Duration.ofSeconds(30));
            assertTrue(dead.value().contains("\"amount\":-5"));
        }
    }
}
```

`isolated_instance` 패턴: `try (TestSchema s = TestSchema.create(tid); ListenerLauncher app = ListenerLauncher.startIsolated(tid, STEM, List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofSeconds(40)); KafkaProbe kafka = KafkaProbe.open(tid)) { … kafka.send(app.destination(), …) … kafka.awaitProcessed(sent, app.group(), …); assertEquals(3, s.db().count("SELECT view_count FROM PAGE_STATS WHERE day = '2026-10-18'")); }`

## 8. 에러 처리

| 상황 | 동작 |
|---|---|
| 브로커 미기동·포트 불통 | precheck exit 3(서비스·포트 안내) |
| 공유 SUT 준비 게이트 시한 초과 | exit 3 + 미할당 group/큐 목록 + 로그 tail. 컨테이너·run 스키마 정리 |
| `awaitProcessed` 타임아웃 | `AssertionError("처리 미완료: …")` + group 상태 |
| 폴백 인스턴스 `ListenerNotFound` | `startIsolated`가 `AssertionError("폴백 대상 미매칭: candidates=…")`. 정리는 close 경로 |
| 폴백 기동 시한 초과 | `AssertionError("폴백 인스턴스 미준비: allowance=…s 실측=…s")` → close |
| 독성 메시지 루프(ErrorHandlingDeserializer 없음) | 정적 단계에서 케이스 미생성(§4.6). 사용자가 직접 넣은 경우 공유 SUT의 group lag가 계속 늘어나므로, 실행기가 종료 시 `kafka-consumer-groups --describe`의 LAG > 0 group을 **경고**로 보고한다 |
| 목적지 생성 실패(권한·이름 규칙) | 예약 `+`는 보상 `-`, 예외 |
| 정상 종료 후 브로커 자원 잔존 | exit 4 + 목록(삭제 안 함) |
| SIGINT/SIGTERM | §4.2 정리 → exit ≠ 0 |
| JMS/SQS 진입점에 생성 요청 | `generate-listener-tests` 지시서가 "런타임 미검증 — 이번 릴리스는 생성하지 않음" 보고 |

## 9. 테스트 전략

### 9.1 fixture `tests/springboot-listener`

Spring Boot 3.2.5, spring-kafka(Boot BOM), spring-boot-starter-amqp, MyBatis, MySQL, WireMock(외부 파트너 API). `@EnableScheduling`(발행 관측용).

| 진입점 | 형태 | 역할 |
|---|---|---|
| `OrderEventListener#onOrderCreated` | `@KafkaListener(topics="${app.kafka.order-topic}", groupId="order-svc")`, JSON + `ErrorHandlingDeserializer`, `DefaultErrorHandler(DeadLetterPublishingRecoverer, FixedBackOff(200, 2))`, `InvalidOrderException` non-retryable, 멱등 `INSERT … ON DUPLICATE KEY` | shared_correlated: happy, invalid→DLT, poison→DLT, duplicate |
| `PaymentListener#onPayment` | `@KafkaListener(topics="payments", groupId="payment-svc")` 하드코딩 + WireMock 호출 + `@SendTo("payment-results")`. 오류 처리는 전역 `DefaultErrorHandler` 빈(`FixedBackOff(200, 2)` = 총 3회 시도, DLT `payments.DLT`)이 OrderEventListener와 함께 적용된다 | shared_correlated(하드코딩 목적지여도 상관 가능): retryThenDlt, retryRecovers, reply |
| `StatsListener#onPageView` | `@KafkaListener(topics="${app.kafka.pageview-topic}", groupId="stats-svc")` 집계 `UPDATE PAGE_STATS SET view_count = view_count + 1 WHERE day = ?` | 상관 none + 외부화 → isolated_instance |
| `AuditListener#onAudit` | `@KafkaListener(topics="audit", groupId="audit-svc")` 하드코딩 집계 `AUDIT_COUNTER` | 상관 none + 하드코딩 → serialized |
| `InventoryListener#onStock` | `@RabbitListener(bindings=@QueueBinding(value=@Queue("${app.rabbit.stock-queue}", arguments=DLX), exchange=@Exchange("inventory"), key="stock.updated"))`, `Jackson2JsonMessageConverter`, 재시도 인터셉터 3회 + `RejectAndDontRequeueRecoverer` → DLQ `stock.dlq` | Rabbit shared_correlated(sku): happy, invalid→DLQ |
| `TallyListener#onTally` | `@RabbitListener(queues="${app.rabbit.tally-queue}")` 집계 | Rabbit isolated_instance |
| `CouponListener#onCoupon` | `@KafkaListener(topics="coupons", groupId="coupon-svc")` + `@RetryableTopic(attempts="2", backoff=@Backoff(200), dltTopicSuffix="-dlt")`, 쿠폰 코드가 `EXPIRED-`로 시작하면 예외 | terminal_topic: 성공(DB) + 만료(`coupons-dlt` 수신 후 DB 불변) |
| `SlowListener#onSlow` | `@KafkaListener(topics="slow", groupId="slow-svc")`, 3초 sleep 후 insert. Rabbit 쌍 `SlowRabbitListener` | 장벽 정확성(E2E-L11) — `diagnostic` 태그 |
| `OutboxPublisher#publishPending` | `@Scheduled(cron="${app.outbox.cron}")`, OUTBOX → `KafkaTemplate.send("outbox-events")` → status=SENT | 2차 연장(§6): scheduledPublish |

**데이터 설계**(`tests/springboot-listener/db/init-schema.sql`, `src/main/resources/mapper/*.xml`, 상세 DDL은 plan이 정본):

| 테이블 | 키 | 상관 컬럼 | 쓰는 진입점 | 기대 변화 |
|---|---|---|---|---|
| `ORDER_LEDGER(order_id VARCHAR(64) PK, amount DECIMAL(12,2), created_at)` | PK `order_id` | `order_id` | OrderEventListener | happy +1행; invalid·poison 0행; duplicate 1행(`ON DUPLICATE KEY UPDATE`) |
| `PAYMENT(payment_id VARCHAR(64) PK, status VARCHAR(16), partner_ref)` | PK | `payment_id` | PaymentListener | 200 → `APPROVED`; 5xx 소진 → 0행 + DLT |
| `PAGE_STATS(day DATE PK, view_count INT)` | PK `day` | 없음(집계) | StatsListener | 폴백: 테스트 스키마에서 `view_count` = 보낸 수 |
| `AUDIT_COUNTER(id TINYINT PK, total BIGINT)` + 초기행 `(1, 0)` | PK | 없음(집계) | AuditListener | serialized: `total` 차분 = 보낸 수 |
| `STOCK(sku VARCHAR(64) PK, qty INT)` | PK `sku` | `sku` | InventoryListener | upsert; invalid 0행 + DLQ |
| `TALLY(name VARCHAR(32) PK, cnt INT)` | PK | 없음 | TallyListener | 폴백: `cnt` = 보낸 수 |
| `COUPON_USE(code VARCHAR(64) PK, used_at)` | PK | `code` | CouponListener | 성공 +1행; 만료 0행 |
| `SLOW_MARK(id VARCHAR(64) PK)` | PK | `id` | Slow*Listener | 3초 뒤 +1행 |
| `OUTBOX(id VARCHAR(64) PK, payload VARCHAR(512), status VARCHAR(8))` | PK | `id` | OutboxPublisher | `NEW` → `SENT` + `outbox-events` 레코드 |

teardown은 공유 모드에서 상관 컬럼에 대한 `DELETE … WHERE <col> LIKE '${TID}%'`이고, 폴백·serialized에서는 스키마 DROP 또는 차분 단언이라 teardown이 필요 없다.

정적 탐지 전용 소스(컴파일하지 않음): `tests/validate-fixtures/listener-static/`에 `@JmsListener`, `@SqsListener`, `@RetryableTopic`, `@Async` 리스너, `topicPattern`, 클래스 수준 `@KafkaListener`+`@KafkaHandler`, Kafka Streams, **경쟁 소비자 쌍**(같은 토픽·group의 두 메서드, 같은 큐의 두 Rabbit 메서드), `enable.auto.commit=true`, 비동기 `Acknowledgment`, 배치 리스너, 미해석 group 플레이스홀더(`${missing.group}`), 기본 exchange `@SendTo`를 둔다.

### 9.2 하네스·selftest

- `tests/run_tests.py` 케이스 추가(정본은 요구사항명세 부록 A): `inspect-batch --list`(listener fixture), `--listener` 4건(order·payment·stats·inventory), `prepare-test-env`(브로커 서비스 블록), `plan-tests listener`, `dependency-map listener`, `check-test-code listener` valid/invalid → **60케이스**(50 + 10). 정적 전용 소스 `--list`는 하네스가 아니라 E2E-L14에서 검증한다.
- selftest 신설 2종 → **19스위트**.
  - `run-listener-tests`: 가짜 docker, 준비 게이트 파서, 자원 레지스트리, 누수·SIGINT, precheck.
  - `generate-listener-tests`: 실제 kafka-clients/amqp-client 없이 컴파일되는 지원 클래스의 `--dry-run` 경로, `ListenerIsolationConfig`를 최소 Spring 컨텍스트 + spring-kafka `KafkaListenerEndpointRegistry`로 기동한다. 브로커 없이 컨테이너는 `autoStartup=false` 상태만 확인하고, 대상 group 변경 값을 확인한다. selftest 의존 jar는 `~/.m2`에 있거나 받을 수 있어야 하며, 없으면 SKIP을 표시한다.
  - `inspect-batch`·`check-test-code`·`plan-tests`·`prepare-test-env`·`entry_point` selftest를 확장한다.
- 1·2차 selftest 기대값 불변, Python 3.9, tree-sitter 폴백 모드 green.

### 9.3 E2E (`tests/e2e/listener/run_e2e.py`, Docker)

| 케이스 | 검증 |
|---|---|
| E2E-L1 | 고정 산출물(`examples/listener/`) 존재 + `check-test-code --profile listener` 전부 exit 0 + 지원 클래스 컴파일 |
| E2E-L2 | `run-listener-tests` 전체 green(비-diagnostic 리스너 7개 ≥ 20 테스트), 커버리지 ≥ 70% PASS, `assess-mutation`(OrderEventListener.onOrderCreated) PASS 기록 |
| E2E-L3 | Kafka shared_correlated: happy·invalid→DLT(tid 헤더)·poison→DLT·duplicate green |
| E2E-L4 | Kafka 재시도: retryThenDlt(WireMock 요청 수 = 3) + retryRecovers + reply(`payment-results` 페이로드) green |
| E2E-L5 | Rabbit shared_correlated(exchange+routing key 발행) happy·invalid→DLQ green |
| E2E-L6 | Kafka isolated_instance: 병렬도 4로 3회 반복 green. 집계값 정확 일치. 반복 후 `.T<runId>` 토픽·group 0건. 같은 run의 공유 SUT `stats-svc` group 멤버 수 불변(비대상 미참여) |
| E2E-L7 | Rabbit isolated_instance green + `.T<runId>` 큐 0건 |
| E2E-L8 | serialized(AuditListener) 4개 테스트가 WRITE 락으로 겹치지 않음(run record 시각 구간 비중첩) + 차분 단언 green |
| E2E-L9 | 공유 병렬: 병렬도 4로 5회 반복 green, `max_concurrency ≥ 3`, 첫 테스트 메시지 유실 0(준비 게이트), `shared_ready_seconds` 기록. Rabbit 공유 경로(같은 큐 4개 클래스) 병렬도 4로 3회 green, 장벽 타임아웃 0, 장벽 대기 최대값 기록 |
| E2E-L10 | 스케줄 발행 관측: `OutboxPublisher` 주입 경로 + `KafkaProbe.awaitRecord` green(`run-scheduled-job`) |
| E2E-L11 | 장벽 정확성(diagnostic): SlowListener/SlowRabbitListener에 대해 `awaitProcessed` 직후 DB 1건(장벽 없이 즉시 조회하면 0건임을 같은 테스트에서 먼저 확인), 10회 반복 오판 0 |
| E2E-L12 | SIGINT 중 정리: 컨테이너·스키마·토픽·group·큐 잔존 0, exit ≠ 0 |
| E2E-L13 | exit 4: diagnostic 테스트가 `ListenerLauncher.close()`를 우회해 토픽을 남김 → exit 4 + 이름 출력 + 미삭제(이후 스크립트가 직접 삭제) |
| E2E-L14 | 정적: 정적 전용 소스 `--list`의 판정 — JMS/SQS `runtime_verified=false`, Streams·배치 리스너·`topicPattern` `unsupported`, `@RetryableTopic` `terminal_topic`, `@Async`·auto-commit·비동기 ack `poll_only`, 경쟁 소비자 쌍 `competing_peers` 기록 + 폴백 불가 시 `generation=unsupported`, 미해석 group `generation=unsupported`, 기본 exchange 회신 관측 `unsupported` |
| E2E-L17 | terminal_topic(CouponListener): 성공 케이스 DB +1, 만료 케이스 `coupons-dlt` tid 레코드 수신 후 DB 불변 green |
| E2E-L18 | diagnostic 2건: Rabbit unroutable(존재하지 않는 routing key로 `publish` → `AssertionError("unroutable…")`가 장벽·DB 단언 전에 발생), Kafka 미수신(`awaitRecord`를 오지 않는 조건으로 2초 → `AssertionError("메시지 미수신…")`) |
| E2E-L19 | 준비 게이트 실패: `--ready-timeout 1` → exit 3 + 미준비 group 목록, 컨테이너·run 스키마 잔존 0; 이전 run 메시지를 남긴 group(LAG>0)으로 시작 → precheck exit 3 |
| E2E-L15 | README/`plugin.json`(1.4.0)/`ci.yml` 주석(60케이스/19스위트)/라우팅 문구 |
| E2E-L16 | `run_tests.py` 60/60, `run_selftests.py` 19/19, compileall, 2차 E2E `--case E2E-S1 --case E2E-S11 --case E2E-S12` 회귀, 1차 E2E `--case E2E-B8 --case docs_check`(1.4.0·60·19로 갱신된 기대값) |

런타임 E2E가 없는 동작과 그 근거:
- **Rabbit `serialized`**: Kafka `serialized`(L8)와 같은 락·차분 코드이고, Rabbit 장벽은 L5·L11에서 검증한다. 조합만 다르므로 selftest(지시서 출력)로 갈음한다.
- **수동 ack 경고, 공유 SUT 사망 보고, fanout**: 정적 판정과 실행기 메시지 경로를 selftest로 검증한다. 런타임 fixture는 🔵다.
- **혼합 라우팅**: L15(정적 문구)와 1·2차 E2E 회귀로 갈음한다.
- **B4 test scope 의존 검사**: 지시서 문구는 L15, 의존이 있는 fixture에서의 컴파일은 L1이 검증한다.

E2E 전체 소요 상한은 ≤ 2400초다(잠정 — 첫 측정 후 1회 개정한다). 폴백 인스턴스는 테스트마다 Spring Boot JVM을 하나씩 띄우므로 L6·L7의 반복 횟수가 상한의 주요 변수다(리스크 §13).

## 10. 문서

- README KO/EN에 반영할 항목:
  - 특징 1줄
  - 격리 모드 3종 표
  - **그레이박스 한계 문단**: 폴백 인스턴스에만 bbtg 빈 4개가 들어간다. 기본 경로는 참 블랙박스다.
  - 사전 준비: 브로커 이미지, 호스트 포트, test scope 의존
  - 구조 트리, 스킬 표 2행, fixture 표 1행, 라우팅 결정표, `examples/listener/`
- `plugin.json`은 1.4.0으로 올리고 keywords에 `kafka`, `rabbitmq`, `listener`를 추가한다.
- `tests/e2e/listener/README.md`를 작성한다.

## 11. 한계 (이번 릴리스)

- RabbitMQ 완료 장벽의 실시간 경로는 bbtg compose 브로커에서만 동작한다(`docker compose exec rabbitmqctl`). 외부 브로커는 management 통계 폴백을 쓰며 이 경로는 통계 지연에 따른 오판 가능성이 있다(§2.3). 통계 간격을 모르는 외부 브로커에서는 기다리는 시간이 늘어난다. 같은 큐에 병렬 테스트가 계속 발행하면 큐가 비는 순간이 늦어져 장벽 대기가 길어진다. 판정은 틀리지 않지만 타임아웃이 날 수 있다(E2E-L9이 병렬도 4에서 실측).
- 테스트 의존(`kafka-clients`/`amqp-client`)은 생성기가 빌드 파일에 자동으로 추가하지 않는다. 지시서가 검사하고 안내한다(README 전역 정책과 같다).
- `completion.mode = poll_only` 진입점(`@Async`·실행기 위임·Rabbit `NONE` ack)에서는 부정 단언을 생성하지 않는다.
- `@RetryableTopic`의 재시도 토픽 경유 경로는 DLT/DB 폴링으로만 관측한다.
- 폴백 인스턴스는 목적지가 외부화돼 있고 Boot 로더 레이아웃일 때만 쓸 수 있다. 그 밖에는 `serialized`로 처리하며 그만큼 느리다.
- `topicPattern`/`topicPartitions`, Kafka Streams, Spring Cloud Stream 함수형, Reactor Kafka는 지원하지 않는다.
- JMS/SQS는 정적 탐지와 케이스 제안까지만 한다.
- 배치 리스너, `topicPattern`/`topicPartitions`, 기본 exchange로 나가는 Rabbit 출력은 관측하지 않는다.
- 설정 해석은 `application*` 파일, 프로필, `--prop`까지만 한다. 환경 변수·Config Server·암호화 값으로만 정해지는 group/목적지는 `--prop`로 직접 지정해야 한다.
- 경쟁 소비자가 있는 진입점은 폴백 인스턴스를 쓸 수 없으면 테스트를 생성하지 않는다.
- 숫자 상관(`numeric_range`)은 해시 충돌 확률이 0이 아니다(run당 테스트 1,000개 기준 약 5×10⁻⁴).
- 메시지 순서, 브로커 장애, exactly-once 원자성은 검증하지 않는다.
- LB 규칙은 헬퍼 메서드 안의 호출을 추적하지 않는다.
- 폴백 인스턴스에서 컨텍스트 refresh **이후** 프로그램적으로 등록·기동되는 리스너 컨테이너(`registerListenerContainer(…, true)` 등)는 `ListenerIsolationConfig`가 막지 못한다.

## 12. 구현 추적표

모든 항목은 미구현(계획)이다.

| # | 항목 | 컴포넌트 | 검증 |
|---|---|---|---|
| 0 | `entry_point.py` kind `message_listener` + `load_batch_map` 분기 | common_lib | selftest |
| 1 | fixture `springboot-listener` + 정적 전용 소스 + 하네스 10케이스(red) | tests | run_tests |
| 2 | E2E 스켈레톤 L1~L16(red) | tests/e2e/listener | — |
| 3 | `inspect-batch --listener`(argparse 상호배타 그룹에 6번째 옵션 추가, `--listener-isolation`·`--spring-profile`·`--prop`; `detect_listener.py`: 목적지·group·오류 처리·회신·직렬화·상관·완료·격리·경쟁 소비자) | inspect-batch | selftest + 하네스 |
| 4 | `prepare-test-env` 브로커 서비스 블록 + `listener`/`listener-isolated` + 스케줄 서비스 브로커 환경 | prepare-test-env | selftest |
| 5 | `plan-tests`/`dependency-map`/`derive-test-data`/`scan-test-assets`/`find-external-calls` kind 분기 + `scheduledPublish` | 각 스킬 | selftest + 하네스 |
| 6 | `check-test-code --profile listener`(CLI `--profile` choices에 `listener` 추가) LB1~LB8 + SB2/SB5 확장 | check-test-code | selftest + validate-fixtures |
| 7 | 템플릿 `ListenerEnv`·`KafkaProbe`·`RabbitProbe`·`ListenerLauncher` + `ListenerIsolationConfig` | generate-listener-tests | selftest(dry-run, 최소 컨텍스트) |
| 8 | `run-listener-tests`(공유 SUT·준비 게이트·자원 레지스트리·누수·SIGINT·probe) + 공통 코드 `common_lib` 이동 | run-listener-tests, common_lib | selftest(가짜 docker); 2차 selftest 불변 |
| 9 | 지시서 SKILL.md + 라우팅 + `run-scheduled-job` 브로커 sys prop | generate-listener-tests, commands | E2E-L15 |
| 10 | 고정 산출물 생성 + Docker E2E L1~L14 + `examples/listener/` | — | E2E |
| 11 | README/plugin 1.4.0/CI + 최종 회귀 + 매트릭스 100% | docs | E2E-L15·L16 |

## 13. 리스크와 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| `ListenerIsolationConfig`의 phase·group 변경 가정이 Spring Kafka/AMQP 버전마다 다름 | 폴백이 공유 SUT의 파티션을 빼앗음 → 다른 테스트 간헐 실패 | `--probe-startup` ④⑤로 실측(멤버 수 불변·group 이름). 실패하면 `isolation_ok=false` → `serialized` 자동 강등. E2E-L6이 멤버 수 불변을 단언 |
| Rabbit 통계 지연으로 장벽 거짓 완료 | 부정 단언 거짓 통과 | 실측으로 확인됨(management 경로 3/10). 기본 경로를 `rabbitmqctl list_queues` 실시간 조회로 바꿨다(E2E-L11 10/10). 실행기는 `--rabbit-url`이 compose 브로커일 때만 ctl 경로를 켠다. 그 밖에는 경고 후 management 폴백 |
| `auto-offset-reset=latest` + 할당 전 발행 | 첫 메시지 유실 | 준비 게이트(§3.2). 폴백은 `BBTG_LISTENER_READY` 이후 발행 |
| 독성 메시지 무한 루프 | 공유 SUT 컨슈머 정지 → 같은 목적지의 모든 테스트 실패 | `ErrorHandlingDeserializer` 없으면 poison 케이스 미생성. 종료 시 LAG 경고 |
| 공유 SUT 하나가 죽음(OOM 등) | 이후 테스트 전부 실패 | 장벽 타임아웃 메시지에 컨테이너 상태(`docker inspect` State) 포함. 실행기가 종료 시 컨테이너 exit code 보고 |
| 테스트 의존(kafka-clients/amqp-client) 누락 | 컴파일 실패 | 지시서 L4 의존 검사·안내(자동 수정 안 함), E2E-L1 컴파일 검증 |
| 브로커 자원 누수 | 다음 run 오염·디스크 | `.T<runId>` 명명 + 레지스트리 + exit 4 + SIGINT 정리(E2E-L12·L13) |
| 숫자 상관 충돌 | 드문 거짓 실패 | 확률 문서화, 실패 메시지에 tid·id 출력 |

## 14. 3-벤더 리뷰 반영 내역

### 1라운드 (초안, 2026-10-18) — Claude Sonnet 14건 approved_with_conditions, GPT(kiro gpt-5.6-terra) 6건 needs_revision, Gemini 슬롯(agy 4분 타임아웃 → kiro glm-5 폴백)

| 지적 | 판정 | 반영 |
|---|---|---|
| Sonnet I1 — `ConsumerPartitionAssignedEvent` 미존재 | 수용 | 3.1.4 소스 확인 → `getAssignedPartitions()` 폴링(§3.4) |
| Sonnet I2 — `seekToEnd` 지연 평가 | 수용 | `endOffsets` + 명시 `seek`(§4.3) |
| Sonnet I3 — 할당 ≠ 위치 확정 | 수용 | 게이트를 "커밋 오프셋 존재"로(`LATEST_ONLY_NO_TX`), 폴백은 `earliest`(§3.2·§3.3) |
| Sonnet I4 — auto-commit·TIME/COUNT·배치 리스너 | 수용 | 완료 모드 표 확장(§2.2), 배치 리스너 🔵 |
| Sonnet I5 / GPT I2 — unroutable confirm | 수용 | `mandatory` + `ReturnListener`(§2.3), E2E-L18 |
| Sonnet I6 — 통계 지연·기본 exchange·바인딩 패턴 | 수용 | passive declare + 갱신 표본(§2.3), 바인딩 인자 복사, 기본 exchange 출력 🔵(§4.3) |
| Sonnet I7 — 파생 토픽 누수·group 삭제 경쟁 | 수용 | `.<tid>` 포함 토픽·큐 일괄 삭제, group 삭제 재시도(§3.3) |
| Sonnet I8 — `isolation_ok` 누락 | 수용 | 모드 조건에 추가(§3.1) |
| Sonnet I9 — `--isolation` choices 충돌 | 수용 | `--listener-isolation` 별도 플래그(§4.1) |
| Sonnet I10 — E2E 공백 | 부분 수용 | L17(terminal_topic)·L18(unroutable)·L19(게이트 실패) 추가. 나머지는 selftest 갈음 근거를 §9.3에 명시 |
| Sonnet I11 — Rabbit phase 미확인·프로퍼티 대안 | 수용 | spring-rabbit 3.1.4 소스 확인(§3.4 4), 프로퍼티 대안 검토 문단 |
| Sonnet I12 — 숫자 상관 함수 | 수용 | `floorMod`, INT 컬럼 제외(§2.4) |
| Sonnet I13 — 비동기 manual ack 모순 | 수용 | `poll_only`로 분리(§2.2) |
| Sonnet I14 — 영속 브로커·auto-create | 수용 | run 전용 브로커 precheck, `--precreate-topics`(§4.5) |
| GPT I1 — 경쟁 소비자 | 수용 | `competing_peers[]`, 폴백 또는 `unsupported`(§3.1·§4.1), 정적 fixture + L14 |
| GPT I3 — Rabbit route 객체 | 수용 | `rabbit.routes`, `subscribe(Route)`(§4.1·§4.3). Rabbit `scheduledPublish`는 `find-external-calls` route 보존과 함께 🔵(§6) |
| GPT I4 — 미해석 group/목적지 | 수용 | `--spring-profile`/`--prop` 해석, fail-closed `generation: unsupported`(§4.1) |
| GPT I5 — LB5와 terminal_topic | 수용 | 완료 모드별 LB5(§4.4) |
| GPT I6 — fixture 데이터 설계 | 수용 | §9.1 데이터 설계 표(상세 DDL은 plan) |
| glm-5 I1·I2·I5 — 추적·fixture·argparse | 수용(경미) | 요구사항명세에서 추적하고 §12 #1·#3에 명시 |
| glm-5 I3 — PostgreSQL 한계 | 수용 | §3.1 DB 매트릭스 문단 |
| glm-5 I4 — `--profile` choices | 수용 | §12 #6 |
| glm-5 I6 — 인과 예시 | 수용 | §3.1 인과 예시 |

### 2라운드 (요구사항명세 리뷰와 함께, 2026-10-18) — spec 변경 부분

| 지적(요구사항 리뷰 경유) | 반영 |
|---|---|
| Sonnet I8 — §3.1 플래그명이 `--isolation`으로 남음 | `--listener-isolation`, 강제 표는 REQ-210f 정본 |
| Sonnet I9 — earliest SUT에서 게이트 미종료 | §3.2 게이트 분기(`group.auto_offset_reset`) |
| Sonnet I10 — `--entity-default` 조회 무의미 | §4.5 항상 멱등 precreate |
| Sonnet I11 — group suffix 표기 | `<원래>.<tid>` 정식 표기 |
| Sonnet I12 — 컨테이너 내 PATH·통계 시각 필드 | 절대경로, 클라이언트 수신 시각 정의(§2.3) |
| Sonnet I13 / GPT I5 — Rabbit 병렬 부하 | E2E-L9 확장, §11 한계 |
| Sonnet I14 — `--case` 인자·절 번호 | L16·§1.2 정정 |
| Sonnet I16 — Payment 백오프 근거 | §9.1 표 |
| Sonnet I17 — `injection.supported` 타입 | §4.1 JSON 주석 |
| GPT I1 — 의존 자동 추가 | §4.3 검사·안내로 변경 |
| GPT I2 — 1·2차 E2E 기대값 갱신 | L16에 1차 B8·docs_check 추가 |
| GPT I3 — PostgreSQL | §3.1 DB 매트릭스(REQ-274) |
