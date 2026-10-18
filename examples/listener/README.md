# bbtg 메시지 리스너 예제 — order-listener (@KafkaListener + @RabbitListener + MySQL)

이 디렉토리는 bbtg 리스너 파이프라인(`generate-listener-tests` → `run-listener-tests`)을
`tests/springboot-listener` 샘플 프로젝트에 실제로 실행해 얻은 고정 산출물이다. 실행일: 2026-10-18.
`tests/e2e/listener/run_e2e.py` 가 이 산출물을 샘플 프로젝트 복사본(스크래치 git 저장소)에 겹쳐 놓고
정적 검증·공유 SUT·폴백 인스턴스·병렬·누수·중단 정리를 검사한다.

> 이 산출물은 "고정 산출물이 설계 계약을 만족한다"를 보여 준다. L4(코드 생성)는 LLM 단계라
> "LLM 이 항상 이렇게 생성한다"를 보장하지는 않는다.

> 산출물 속 로컬 절대경로는 `tools/sanitize_examples.py` 로 `${WORK_DIR}` 등으로 바꿔 두었다.

> 단계 라벨: Pre-Step=환경 구성(compose·Dockerfile·오버라이드 jar·기동 프로브), L0=진입점 탐지(`inspect-batch --listener`),
> L1=기존 자산·스택, L2=테스트 계획(`plan-tests`), L3=의존성·외부 호출·테스트 데이터, L4=코드 생성(LLM 단계),
> L5=정적 검증(`check-test-code --profile listener`), L6=실행·커버리지·뮤테이션.

## 재현하기

가장 쉬운 방법은 E2E 스크립트다. 저장소 루트에서 실행한다 (Docker, JDK 17, Maven 필요):

```bash
python3 tests/e2e/listener/run_e2e.py --case E2E-L3 --keep     # 출력의 "workspace: <경로>" 가 작업 디렉토리
python3 tests/e2e/listener/run_e2e.py --all                    # 전체 (아래 "E2E 결과" 의 소요 시간 참고)
```

손으로 재현하려면 `tests/springboot-listener` **와** 이 디렉토리의 `docker/`·`src/test/`·`.bbtg/` 를 함께 복사해야 한다.
L4 는 CLI 가 아니므로 아래 "실행한 명령" 만으로는 테스트 클래스·compose·Dockerfile 이 만들어지지 않는다:

```bash
# 저장소 루트에서
WORK=$(mktemp -d)/order-listener
mkdir -p "$WORK" && cp -R tests/springboot-listener/. "$WORK"/
rm -rf "$WORK"/target "$WORK"/.bbtg
cp -R examples/listener/docker examples/listener/src examples/listener/.bbtg "$WORK"/   # src/ 는 src/test 만 들어 있다
cd "$WORK" && git init -q && git add -A && git commit -q -m init
```

처음부터 새 프로젝트에 적용하는 흐름은 `skills/generate-listener-tests/SKILL.md` 를 따른다.

## 샘플 프로젝트

- 위치: `tests/springboot-listener` (Maven, Spring Boot 3.2.5, Java 17, spring-kafka, spring-boot-starter-amqp, MyBatis, MySQL 8, 외부 파트너 API는 WireMock)
- `inspect-batch --list`: `message_listener` 9, `scheduled_method` 1

| 진입점 | 브로커·목적지 | 격리 모드 | 완료 장벽 | 생성 클래스 |
|---|---|---|---|---|
| `OrderEventListener#onOrderCreated` | Kafka `orders`(외부화), group `order-svc`, DLT `orders.DLT` | `shared_correlated`(orderId) | 커밋 오프셋 | `OrderEventListenerOnOrderCreatedListenerBlackBoxTest` |
| `PaymentListener#onPayment` | Kafka `payments`, 회신 `payment-results`, 파트너 HTTP | `shared_correlated`(paymentId) | 커밋 오프셋 | `PaymentListenerOnPaymentListenerBlackBoxTest` |
| `InventoryListener#onStock` | Rabbit exchange `inventory` / key `stock.updated` → `stock.q`, DLQ `stock.dlq` | `shared_correlated`(sku) | 큐 소진 | `InventoryListenerOnStockListenerBlackBoxTest` (+ 병렬 부하용 사본 3개) |
| `StatsListener#onPageView` | Kafka `page-views`(외부화), 집계 | `isolated_instance` | 커밋 오프셋 | `StatsListenerOnPageViewListenerBlackBoxTest` |
| `TallyListener#onTally` | Rabbit `tally.q`(외부화), 집계 | `isolated_instance` | 큐 소진 | `TallyListenerOnTallyListenerBlackBoxTest` |
| `AuditListener#onAudit` | Kafka `audit`(하드코딩), 집계 | `serialized` | 커밋 오프셋 | `AuditListenerOnAuditListenerBlackBoxTest` |
| `CouponListener#onCoupon` | Kafka `coupons` + `@RetryableTopic`, DLT `coupons-dlt` | `shared_correlated`(code) | 종단 관측(`terminal_topic`) | `CouponListenerOnCouponListenerBlackBoxTest` |
| `SlowListener#onSlow`, `SlowRabbitListener#onSlow` | Kafka `slow` / Rabbit `slow.q` (3초 처리) | `shared_correlated` | — | 진단 전용 (아래) |
| `OutboxPublisher#publishPending` (2차) | `@Scheduled` → Kafka `outbox-events` | 테스트별 스키마 | — | `OutboxPublisherPublishScheduledBlackBoxTest` (scheduledPublish) |

`StatsListener`·`TallyListener` 는 `--probe-startup` 이 `isolation_ok=true` 를 기록한 뒤 `inspect-batch` 를 다시 실행해야
`isolated_instance` 가 된다(프로브 전에는 `serialized`).

## 디렉토리 구성

| 경로 | 내용 |
|------|------|
| `.bbtg/references/` | `init-schema.sql` |
| `.bbtg/artifacts/` | batch-map(리스너 9 + 스케줄 1 + index), dependency-map, test-plan, find-external-calls, key-params, test-assets, dev-stack, test-env(`order-listener.json`, `listener-startup.json`, `scheduled-startup.json`) |
| `docker/` | `Dockerfile`(eclipse-temurin:17-jre + fat jar), `docker-compose.yml`, `init-db/00-init-schema.sql`, `bbtg-override/override.jar` + `src/` |
| `src/test/java/com/example/order/blackbox/` | 테스트 7클래스 + Inventory 사본 3 + 2차 Outbox 1, 진단 5클래스, 지원 클래스 템플릿 15종(첫 줄 package 만 치환) |
| `src/test/resources/sql/` | tid 범위 teardown 5개 + Outbox setup 2개 |
| `src/test/resources/wiremock/` | 파트너 승인 스텁 4종(200 / 503 / 503→200 시나리오 2개), `urlPathPattern: "/t/${TID}/approve"` |

`docker-compose.yml` 은 `recipes.compose_listener` 에 두 가지를 더한 것이다.
- 2차 `scheduled`·`scheduled-inject` 블록(`recipes.compose_scheduled` 에서 복사) — Outbox 스케줄 테스트용.
- `listener`·`listener-isolated` 의 `APP_PARTNER_BASE_URL: "http://wiremock:8080"` — 공유 SUT 는 테스트별 인자를 받지 않으므로 외부 URL 을 compose 에서 WireMock 으로 지정한다. `PartnerClient` 가 paymentId 의 tid 부분으로 `/t/{tid}/approve` 를 부르므로 스텁이 테스트별로 나뉜다.

## 사전 요구사항

| 항목 | 내용 |
|---|---|
| Docker | Docker Engine + compose v2. 이미지 `mysql:8`, `wiremock/wiremock:3.5.4`, `apache/kafka:3.8.0`, `rabbitmq:3.13-management`, `eclipse-temurin:17-jre` |
| JDK 17 | `JAVA_HOME` 을 JDK 17 로 지정한다 (`mvn`·`java`·`javac` 사용) |
| Python | 3.9 이상, `pip install -r requirements.txt` |
| 포트 | `13307`(MySQL), `9091`(WireMock), `19092`(Kafka), `5673`·`15673`(RabbitMQ) 가 비어 있어야 한다 |

## 실행한 명령

`$CLAUDE_PLUGIN_ROOT` 는 bbtg 플러그인 루트다. Maven 과 실행기는 `JAVA_HOME` 을 JDK 17 로 잡은 셸에서 실행했다.

```bash
# 사전 확인
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list          # message_listener 9, scheduled_method 1
mkdir -p .bbtg/references .bbtg/artifacts && cp db/init-schema.sql .bbtg/references/

# Pre-Step
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --write-ddl docker/init-db
cp db/init-schema.sql docker/init-db/00-init-schema.sql
#   docker/docker-compose.yml = recipes.compose_listener + compose_scheduled 의 scheduled·scheduled-inject 블록 + APP_PARTNER_BASE_URL (위 설명)
#   docker/Dockerfile 은 examples/scheduled 와 같은 형식 (jar 이름만 order-listener-1.0.0-SNAPSHOT.jar)
#   src/test/resources/junit-platform.properties 는 1·2차와 같은 병렬 설정
mvn -q -DskipTests package
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --listener com.example.order.listener.OrderEventListener#onOrderCreated
#   … 리스너 9개 모두 (프로브가 batch-map 을 요구한다)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched \
  --db-url "jdbc:mysql://localhost:13307/orderdb?connectionTimeZone=UTC" --db-user order_user --db-password order_pass \
  --db-admin-user root --db-admin-password root_pass --build-override --probe-startup --batch-parallelism 4
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-listener-tests/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-listener \
  --db-url "jdbc:mysql://localhost:13307/orderdb" --db-user order_user --db-password order_pass \
  --db-admin-user root --db-admin-password root_pass --build-override --probe-startup --batch-parallelism 4   # 리스너 쪽 --build-override 를 마지막에

# L0 (프로브 뒤 다시) / L1 / L3 / L2 — 진입점마다
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "listener com.example.order.listener.PaymentListener#onPayment"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file src/main/java/com/example/order/listener/PaymentListener.java --method onPayment --include-di-analysis
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --listener com.example.order.listener.PaymentListener#onPayment \
  --external-calls .bbtg/artifacts/find-external-calls/PaymentListener_onPayment.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind listener --batch-map .bbtg/artifacts/batch-map/payment-listener-on-payment.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind listener --batch-map .bbtg/artifacts/batch-map/payment-listener-on-payment.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --dependency-map .bbtg/artifacts/dependency-map/payment-listener-on-payment.md
#   2차 Outbox: inspect-batch --scheduled …#publishPending --external-calls …, plan-tests --entry-kind scheduled --external-calls … (scheduledPublish)

# L5 — 클래스마다
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile listener \
  --batch-map .bbtg/artifacts/batch-map/payment-listener-on-payment.json \
  --java-file src/test/java/com/example/order/blackbox/PaymentListenerOnPaymentListenerBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql --internal-package com.example.order

# L6 — 실행 + 커버리지 (E2E-L2 와 같은 호출)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-listener-tests/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-listener \
  --test-classes OrderEventListenerOnOrderCreatedListenerBlackBoxTest,PaymentListenerOnPaymentListenerBlackBoxTest,InventoryListenerOnStockListenerBlackBoxTest,StatsListenerOnPageViewListenerBlackBoxTest,TallyListenerOnTallyListenerBlackBoxTest,AuditListenerOnAuditListenerBlackBoxTest,CouponListenerOnCouponListenerBlackBoxTest \
  --base-package com.example.order --db-url "jdbc:mysql://localhost:13307/orderdb?connectionTimeZone=UTC" \
  --db-admin-user root --db-admin-password root_pass --wiremock-url http://localhost:9091
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py --classes PaymentListener,PartnerClient --dependency-map .bbtg/artifacts/dependency-map/payment-listener-on-payment.md
```

## 테스트 구성

모든 리스너 클래스: `@Execution(CONCURRENT)`, `@ResourceLock("batch:global", READ)`. 공유 모드는 `@ResourceLock("listener:<목적지>", READ)`,
`serialized` 는 `READ_WRITE`. 메서드마다 `tid = BatchLauncher.nextTid()`, 모든 메시지에 헤더 `bbtg-tid` 와 상관 필드 tid 값을 넣는다.

| 클래스 | 케이스 |
|---|---|
| `OrderEventListenerOnOrderCreatedListenerBlackBoxTest` | 5 — happyPath, happyPath_zeroAmount(뮤테이션 보강: 경계값 0), invalidPayload(→ `orders.DLT`), poisonMessage(→ DLT 원본 byte[]), duplicateDelivery |
| `PaymentListenerOnPaymentListenerBlackBoxTest` | 5 — happyPath, poisonMessage, retryThenDlt_partner(요청 3회 → `payments.DLT`), retryRecovers_partner(503 후 200 → 요청 2회), reply(`payment-results` 페이로드) |
| `InventoryListenerOnStockListenerBlackBoxTest` | 3 — happyPath, invalidPayload(재시도 3회 → DLX → `stock.dlq`, 복제 바인딩으로 관측), duplicateDelivery |
| `StatsListenerOnPageViewListenerBlackBoxTest` | 3 — isolatedHappyPath(집계 3 정확 일치), poisonMessage(→ `page-views.<tid>.DLT`), duplicateDelivery |
| `TallyListenerOnTallyListenerBlackBoxTest` | 2 — isolatedHappyPath, duplicateDelivery |
| `AuditListenerOnAuditListenerBlackBoxTest` | 4 — serializedDelta(1건·3건), poisonMessage, poisonMessage_thenValid (기준선 차분) |
| `CouponListenerOnCouponListenerBlackBoxTest` | 3 — happyPath(`awaitDb`), invalidPayload(EXPIRED → 재시도 토픽 → `coupons-dlt`), poisonMessage |
| `OutboxPublisherPublishScheduledBlackBoxTest` (2차) | 4 — happyPath_invoke, happyPath_property, noTarget, scheduledPublish(`outbox-events` 페이로드) |

진단 클래스(`@Tag("diagnostic")`, 수작성, 기본 실행에서 제외 — `--include-tags diagnostic` 일 때만):

| 클래스 | 내용 |
|---|---|
| `SlowListenerBarrierDiagnosticTest` / `SlowRabbitBarrierDiagnosticTest` | 3초 처리 리스너: 발행 직후 0건 → 장벽 직후 1건, `@RepeatedTest(10)` 순차(반복마다 새 tid) (E2E-L11) |
| `LeakTopicDiagnosticTest` | 폴백 인스턴스의 `close()` 를 건너뛰어 토픽·group 을 남김 → 실행기 exit 4 (E2E-L13) |
| `UnroutableDiagnosticTest` | 없는 routing key 발행 → `AssertionError("unroutable: …")` (E2E-L18) |
| `KafkaMissDiagnosticTest` | 오지 않는 레코드를 2초 대기 → `AssertionError("메시지 미수신: …")` (E2E-L18) |

`InventoryListenerOnStockListenerBlackBoxTestCopy1..3` 은 원본과 같은 케이스·같은 큐의 사본이다(`@Tag("parallel-rabbit")`, E2E-L9 Rabbit 병렬 부하).

## 생성 중 바로잡은 점

| 증상 | 원인 | 조치 |
|---|---|---|
| Outbox 계획에 `scheduledPublish` 가 없음 | `plan-tests` 가 `find-external-calls` 실제 출력에 없는 `callee` 키를 읽음 | `type` + `methods_called` 로 callee 를 만든다 |
| Rabbit 장벽이 처리 중인 메시지를 소진으로 판정 (진단 10회 중 7회) | management `messages_unacknowledged` 가 5초 표본 집계라 수 초 늦다 | `rabbitmqctl list_queues` 의 ready·unacked 로 판정 (실행기가 `-Dtest.rabbit.ctl-argv` 전달) |
| 공유 모드 테스트에 실행 구간 기록이 없음 | 공유 SUT 테스트는 런처를 거치지 않는다 | `KafkaProbe`/`RabbitProbe.close()` 가 run record(`state=PROBE`)를 남긴다 |
| 파트너 POST 재시도 횟수를 셀 수 없음 | `WireMockStubs.count(path)` 는 GET 만 센다 | `count(method, path)` 추가 |
| 준비 게이트 한 바퀴 ~20초 | group 6개 × describe 2회를 직렬 실행 | 병렬 조회 (`shared_ready_seconds` 32~39초 → 5~8초) |
| 폴백 준비 신호가 실행기 출력에 없음 | kafka-clients 설정 로그가 출력 tail 을 밀어냄 | `ListenerLauncher` 가 READY 줄을 남기고, 실행기가 `bbtg ` 진단 줄을 따로 출력 |
| `@RetryableTopic` 독성 메시지의 DLT 값이 base64 JSON 문자열 | 재시도 DLT 는 기본 `KafkaTemplate`(JsonSerializer)로 발행된다 | 테스트가 실측 형식으로 단언 |

## E2E 결과

`python3 tests/e2e/listener/run_e2e.py --all` (2026-10-18, RUN_ID `fc22f6`, 전체 2058초 ≤ 2400초).
E2E-L1~L14·L17~L19 PASS. E2E-L15·L16·docs_check 는 루트 README·plugin.json·ci.yml·1·2차 E2E 기대값 갱신(별도 작업) 전이라 FAIL 이다.

| 항목 | 값 |
|---|---|
| 공유 SUT 준비(`shared_ready_seconds`) | 4.8~5.1초 (L9 5회), 기동 프로브 8.3초 (RUN a047c4) |
| 폴백 인스턴스 준비(`isolated_ready_seconds`) | 5.1초 → 권장 allowance 16초, 테스트 리터럴 20초 (RUN a047c4) |
| L6 `stats-svc` 멤버 수 표본 | 74개 — 공유 SUT 준비 구간 안 전부 1, 구간 밖 0, 2 이상 0 |
| L9 Kafka 공유 병렬 | 5회 green, `max_concurrency` 11, `shared_ready_seconds` 4.8~5.1초 |
| L9 Rabbit 공유 병렬 (같은 큐 4클래스) | 3회 green, 장벽 타임아웃 0, 장벽 대기 최대 1.4초 |
| L11 장벽 정확성 | Kafka 10/10, Rabbit 10/10 (`@RepeatedTest(10)`, 클래스마다 실행기 1회) |
| 커버리지 (INSTRUCTION) | 리스너 7개 모두 100% (`PartnerClient` 93.8%) |
| 뮤테이션 (`OrderEventListener.onOrderCreated`) | KILLED 6 / SURVIVED 0 (100%) — `@Transactional` 제거는 등가 뮤턴트로 제외(쓰기 1문장, 그 뒤 예외 없음) |

소요 시간의 대부분은 실행기 호출 수다(호출 1회 약 45~60초: 이미지 빌드·공유 SUT 기동·테스트 JVM·정리).
그래서 E2E 는 L11 을 클래스당 1회 호출로 돌리고, `--all` 에서 L3·L4·L5·L17 의 공유 모드 4클래스를 한 호출로 묶어 클래스별로 판정하며,
L16 의 비-Docker 회귀(run_tests·run_selftests·compileall)를 시작 때 백그라운드로 돌린다(첫 측정 3296초 → 2058초).
