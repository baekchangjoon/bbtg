# bbtg 예제 — order-api (Spring Boot + MyBatis + MySQL)

이 디렉토리는 bbtg v1.1.0 파이프라인(`generate-tests` → `run-tests`)을 `tests/springboot-mybatis`
샘플 프로젝트에 실제로 실행해 얻은 산출물이다. 실행일: 2026-08-28.

## 샘플 프로젝트

- 위치: `tests/springboot-mybatis` (Maven, Spring Boot 3.2.5, Java 17, MyBatis, MySQL 8)
- 컨텍스트 경로: `/OrderApi`
- 엔드포인트 (`OrderController`)
  - `POST /order/create` — 제휴사 키로 AES 암호화된 전화번호를 복호화하고 주문을 INSERT 한 뒤 외부 결제 API(`PaymentClient`, RestTemplate)를 호출한다. SMS 발송(`SmsAdapter`)은 하드코딩 URL 로 best-effort 호출한다.
  - `GET /order/detail?order_id=` — 주문 단건 조회. `CANCELLED` 는 서비스에서, `DELETED` 는 mapper 동적 SQL 에서 제외한다.
- 인증: `AuthInterceptor` 가 `Api-Id`/`Access-Key`/`Service-Id` 헤더를 `API_CREDENTIAL` ⨝ `PARTNER` 로 조회한다.
- DDL: `db/init-schema.sql` (ORDERS, PARTNER, ADMIN_ACCOUNT, API_CREDENTIAL)

> 산출물 속 로컬 절대경로는 `tools/sanitize_examples.py` 로 위생 처리되어 있다 —
> 홈 경로는 `${HOME}`, 파이프라인 스크래치 경로는 `${WORK_DIR}`, classpath 덤프는
> `<classpath elided>` 로 치환된다. 잔존 검사는 `python3 tools/sanitize_examples.py --check`
> (잔존 시 exit 1, CI 게이트 겸용).

## 다른 예제 디렉토리

- `batch/`·`scheduled/`·`listener/`·`dbjob/`·`forms/` — 배치 실행 형태별 고정 산출물 (각 디렉토리의 README).
- `variants/` — 빌드(Maven·Gradle·Ant·Eclipse)·Java 8/11/17/21·Spring Boot 2/Spring 5·멀티 모듈 fixture 10개의 고정 산출물.
  `tests/e2e/variants/run_e2e.py`(E2E-V1~V8)가 쓴다. 내용과 기준 산출물 대응은 `variants/README.md`.

## 디렉토리 구성

| 경로 | 내용 |
|------|------|
| `.bbtg/artifacts/` | 파이프라인 각 스킬의 산출물 (test-env, dependency-map, dev-stack, test-assets, test-plan, key-params, invalid-input-plan, inspect-auth, find-external-calls, coverage, mutation, test-results) |
| `docker/` | `Dockerfile`, `docker-compose.yml`(app + MySQL + WireMock, OTEL agent), `docker-compose.coverage.yml`, `init-db/00-init-schema.sql`, `mutation-restart.sh` |
| `src/test/java/com/example/order/blackbox/` | `OrderCreatePostBlackBoxTest.java`(45 케이스), `OrderDetailGetBlackBoxTest.java`(22 케이스) |
| `src/test/resources/sql/` | 엔드포인트별 setup/teardown SQL 템플릿 (`${PLACEHOLDER}` 치환) |
| `src/test/resources/wiremock/` | 결제 API 스텁 6종 (success / fail / 5xx / empty-body / missing-status / delay), `baggage: tid=${TID}` 로 메서드별 격리 |
| `src/test/resources/junit-platform.properties` | `@Execution(CONCURRENT)` 병렬 활성화 |

## 실행한 명령

`$CLAUDE_PLUGIN_ROOT` 는 bbtg 플러그인 루트, 작업 디렉토리는 샘플 프로젝트 루트다. 분석 스킬은
`tree-sitter`, `tree-sitter-java` 가 설치된 Python 으로 실행해야 한다. 프로젝트가 Java 17 이므로
Maven 은 `JAVA_HOME` 을 JDK 17 로 잡고 실행했다.

```bash
# Pre-Step
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path .
cp db/init-schema.sql docker/init-db/00-init-schema.sql
curl -fsSL -o target/otel-agent/opentelemetry-javaagent.jar \
  https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v2.12.0/opentelemetry-javaagent.jar
mvn -DskipTests package          # target/order-api-1.0.0-SNAPSHOT.jar (Dockerfile 이 COPY)

# Step 0 / 0.5 / 1
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --file src/main/java/com/example/order/controller/OrderController.java --method createOrder
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --file src/main/java/com/example/order/controller/OrderController.java --method getOrderDetail
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path .
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --endpoint "POST /order/create"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --endpoint "GET /order/detail"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .

# Step 2 / 2-B
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --file src/main/java/com/example/order/service/OrderService.java --method createOrder
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --file src/main/java/com/example/order/service/OrderService.java --method getOrderDetail --http-method GET
python3 "$CLAUDE_PLUGIN_ROOT"/skills/mutate-red-params/cli.py \
  --params-json .bbtg/artifacts/key-params/OrderService_createOrder.json \
  --ddl-path docker/init-db/00-init-schema.sql --test-plan .bbtg/artifacts/test-plan/OrderService_createOrder.md \
  --api-path /order/create --http-method POST --content-type JSON \
  --auth-artifact .bbtg/artifacts/inspect-auth/order_create.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/mutate-red-params/cli.py \
  --params-json .bbtg/artifacts/key-params/OrderService_getOrderDetail.json \
  --ddl-path docker/init-db/00-init-schema.sql --test-plan .bbtg/artifacts/test-plan/OrderService_getOrderDetail.md \
  --api-path /order/detail --http-method GET --content-type URLENC \
  --auth-artifact .bbtg/artifacts/inspect-auth/order_detail.json

# Step 3-B / 3-C / 3-D (엔드포인트별로 각각)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-auth/cli.py --src-root src/main/java --endpoint "/order/create" --ddl-path docker/init-db/00-init-schema.sql
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-auth/cli.py --src-root src/main/java --endpoint "/order/detail" --ddl-path docker/init-db/00-init-schema.sql
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file src/main/java/com/example/order/controller/OrderController.java --method createOrder --include-di-analysis
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file src/main/java/com/example/order/controller/OrderController.java --method getOrderDetail --include-di-analysis
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --controller src/main/java/com/example/order/controller/OrderController.java --method createOrder --project-root .
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --controller src/main/java/com/example/order/controller/OrderController.java --method getOrderDetail --project-root .

# Step 4 — 테스트 코드 작성 전에 Docker 환경을 띄워 응답 계약을 실측했다
docker compose -p bbtg-example-run -f docker/docker-compose.yml up -d --build
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --check-duplicate .bbtg/artifacts/test-plan/cases.json

# Step 5
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py \
  --java-file src/test/java/com/example/order/blackbox/OrderCreatePostBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql --internal-package com.example.order.
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py \
  --java-file src/test/java/com/example/order/blackbox/OrderDetailGetBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql --internal-package com.example.order.

# Step 6 — 실행 + 커버리지 (fresh DB 에서 시작)
docker compose -p bbtg-example-run -f docker/docker-compose.yml down -v --remove-orphans
python3 "$CLAUDE_PLUGIN_ROOT"/skills/server-coverage/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-example-run \
  --test-classes "OrderCreatePostBlackBoxTest,OrderDetailGetBlackBoxTest" --test-task maven:test \
  --base-package com.example.order --server-url http://localhost:8080 \
  --db-url "jdbc:mysql://localhost:13306/orderdb" --db-user order_user --db-password order_pass \
  --wiremock-url http://localhost:9090 --test-timeout 900 --max-wait 120
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "OrderController,OrderService,PartnerService,AuthInterceptor,AuthService,PaymentClient" \
  --dependency-map .bbtg/artifacts/dependency-map/OrderController_createOrder.md
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "OrderController,OrderService,AuthInterceptor,AuthService" \
  --dependency-map .bbtg/artifacts/dependency-map/OrderController_getOrderDetail.md
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py \
  --classes "OrderController,OrderService,PartnerService,AuthInterceptor,AuthService,PaymentClient,SmsAdapter,AES256Api,CacheUtil,OrderModel" --uncovered

# Phase 4 — 뮤테이션 게이트
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py targets --controller-file src/main/java/com/example/order/controller/OrderController.java --src-root src/main/java
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py plan --file src/main/java/com/example/order/service/OrderService.java --method createOrder --max-mutants 8
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
  --file src/main/java/com/example/order/service/OrderService.java --method createOrder --max-mutants 8 \
  --plan .bbtg/artifacts/mutation/OrderService_createOrder.plan.json \
  --build-cmd 'mvn -q -o compile' --restart-cmd './docker/mutation-restart.sh' \
  --reset-state-cmd 'curl -s -X DELETE http://localhost:9090/__admin/requests' \
  --test-cmd 'mvn -q -o test -Dtest=OrderCreatePostBlackBoxTest -Dtest.server.url=http://localhost:8080 -Dtest.db.url=jdbc:mysql://localhost:13306/orderdb -Dtest.db.user=order_user -Dtest.db.password=order_pass -Dtest.wiremock.url=http://localhost:9090' \
  --report-glob 'target/surefire-reports/TEST-*.xml' --threshold 80 --allow-dirty
# 2회차: 블랙박스에서 관측 불가능한 등가 뮤턴트(에러코드 리터럴) 제외 후 재실행
#   (위 run 에 --exclude LITERAL:21,LITERAL:26 추가)

# 정리
docker compose -p bbtg-example-run -f docker/docker-compose.yml down -v --remove-orphans
```

## 테스트 결과

`server-coverage` 최종 실행(4회차): **Tests: 67, Failures: 0, Errors: 0, Skipped: 0** (GREEN).
surefire 결과 XML 은 `.bbtg/artifacts/test-results/` 에 있다.

두 클래스가 `@Execution(CONCURRENT)` 로 동시에 실행되어 surefire 가 `TEST-...OrderDetailGetBlackBoxTest.xml` 에
`OrderCreatePostBlackBoxTest` 의 testcase 44건을 섞어 기록했다(파일 헤더 `tests="66"`). 이는 JUnit 5 클래스 간 병렬 실행 시
surefire 리포터가 testcase 를 실행 스레드 기준으로 귀속시키는 알려진 동작이며, 두 XML 의 `(classname, name)` 을 합쳐
중복을 제거하면 정확히 67건(`OrderCreatePostBlackBoxTest` 45, `OrderDetailGetBlackBoxTest` 22)으로 소스의 `@Test` 수와 일치한다.
클래스별 정확한 XML 이 필요하면 `-Dtest=<클래스>` 로 한 클래스씩 실행한다.

실행 이력: 1회차는 `--server-url` 에 컨텍스트 경로를 중복 지정한 실행 오류로 66건 실패(404),
2회차는 OTEL agent 가 빠져 WireMock baggage 매칭이 안 돼 21건 실패, 3회차는 `RUN_ID` 길이가
6자 미만이 되는 픽스처 결함으로 1건 실패, 4회차 GREEN. 수정 내용은 아래 "파이프라인 실행 중 발견한 사항" 참조.

## 커버리지 (assess-coverage 출력 그대로, INSTRUCTION 판정 / BRANCH 병기)

### POST /order/create (`--dependency-map OrderController_createOrder.md`)

- AuthInterceptor 클래스 전체: INSTRUCTION 77/77 (100.0%) | BRANCH 11/12 (91.7%) | LINE 18/18 (100.0%) | METHOD 2/2 (100.0%)
- PaymentClient 클래스 전체: INSTRUCTION 54/54 (100.0%) | BRANCH 해당 없음(카운터 없음) | LINE 11/11 (100.0%) | METHOD 2/2 (100.0%)
- PaymentClient$PaymentResult 클래스 전체: INSTRUCTION 14/17 (82.4%) | BRANCH 해당 없음(카운터 없음) | LINE 4/5 (80.0%) | METHOD 4/5 (80.0%)
- OrderController 클래스 전체: INSTRUCTION 160/160 (100.0%) | BRANCH 4/4 (100.0%) | LINE 36/36 (100.0%) | METHOD 3/3 (100.0%)
  - 메서드 필터(createOrder) 기준: INSTRUCTION 84/84 (100.0%), BRANCH 2/2 (100.0%)
- AuthService 클래스 전체: INSTRUCTION 41/41 (100.0%) | BRANCH 2/2 (100.0%) | LINE 11/11 (100.0%) | METHOD 2/2 (100.0%)
- OrderService 클래스 전체: INSTRUCTION 78/78 (100.0%) | BRANCH 11/12 (91.7%) | LINE 20/20 (100.0%) | METHOD 3/3 (100.0%)
  - 메서드 필터(createOrder) 기준: INSTRUCTION 47/47 (100.0%), BRANCH 5/6 (83.3%)
- PartnerService 클래스 전체: INSTRUCTION 36/36 (100.0%) | BRANCH 2/2 (100.0%) | LINE 10/10 (100.0%) | METHOD 2/2 (100.0%)
- Overall: 7/7 PASS, 0/7 FAIL

### GET /order/detail (`--dependency-map OrderController_getOrderDetail.md`)

- AuthInterceptor 클래스 전체: INSTRUCTION 77/77 (100.0%) | BRANCH 11/12 (91.7%) | LINE 18/18 (100.0%) | METHOD 2/2 (100.0%)
- OrderController 클래스 전체: INSTRUCTION 160/160 (100.0%) | BRANCH 4/4 (100.0%) | LINE 36/36 (100.0%) | METHOD 3/3 (100.0%)
  - 메서드 필터(getOrderDetail) 기준: INSTRUCTION 64/64 (100.0%), BRANCH 2/2 (100.0%)
- AuthService 클래스 전체: INSTRUCTION 41/41 (100.0%) | BRANCH 2/2 (100.0%) | LINE 11/11 (100.0%) | METHOD 2/2 (100.0%)
- OrderService 클래스 전체: INSTRUCTION 78/78 (100.0%) | BRANCH 11/12 (91.7%) | LINE 20/20 (100.0%) | METHOD 3/3 (100.0%)
  - 메서드 필터(getOrderDetail) 기준: INSTRUCTION 25/25 (100.0%), BRANCH 6/6 (100.0%)
- Overall: 4/4 PASS, 0/4 FAIL

미커버 3분류(`.bbtg/artifacts/coverage/uncovered.txt`): `SmsAdapter.sendOrderConfirmation` 의 HTTP 라인은
하드코딩 `https://sms.example.com/send` 로 WireMock 우회가 불가능해 `UNREACHABLE`, 나머지는 두 핸들러가
호출하지 않는 getter/유틸이라 `OUT_OF_SCOPE`. `--classification` 검증은 "SmsAdapter 전부 UNREACHABLE" 을
휴리스틱으로 거부(exit 1)했으나, 근거는 `find-external-calls` 산출물(`url_source: hardcoded`,
`swallows_exceptions: true`)로 확인된다. 미커버 BRANCH 1개(AuthInterceptor, OrderService 각 1)는
`OrderModel.fromRow` 의 `AMOUNT == null` 3항 등 HTTP 입력으로 만들 수 없는 방어 분기다.

TAUTOLOGY 경고(분기 0개, 100%): `PaymentClient.requestPayment`, `AuthInterceptor.<init>` 등 — 이 항목의 100% 는
충분성 정보를 주지 않으므로 아래 뮤테이션 게이트로 보완했다.

## 뮤테이션 게이트 (assess-mutation, OrderService.createOrder, 표본 8)

1회차(표본 8): **샘플 뮤테이션 스코어 75.0% — FAIL** (KILLED 6 / SURVIVED 2, 임계값 80%). 생존 뮤턴트는
`"3010" -> ""`, `"3011" -> ""` 리터럴 변조 2건이다. 서버가 예외 코드를 응답에 싣지 않고 500 기본 본문만
반환하므로 블랙박스에서 이 리터럴은 관측 불가능한 등가 뮤턴트다(위 "발견한 사항"의 첫 항목과 같은 원인).
Phase 5 절차대로 `--exclude LITERAL:21,LITERAL:26` 으로 재실행했다.

2회차(표본 7): **샘플 뮤테이션 스코어 85.7% — PASS** (KILLED 6 / SURVIVED 1). 생존 1건은 `"3012" -> ""` 로
같은 등가 부류다. KILLED 된 것은 `insertOrder` 호출 삭제, `phone` 가드 무력화/반전, `existing != null` 가드
무력화/반전, `return null` 이다. 후보 0건 연산자 9종(REMOVE_CALL_ASSIGN, RETURN_TRUE, SWITCH_COLLAPSE,
REMOVE_ANNOTATION, REMOVE_SWITCH_CASE, BOUNDARY, RETURN_FALSE, SWAP_ARGS, MATH)은 이 메서드에 해당 구문이
없어 검증되지 않았다. 산출물: `.bbtg/artifacts/mutation/OrderService_createOrder.md`(2회차),
`OrderService_createOrder.round1.md`(1회차). `AuthInterceptor.preHandle`(T0 필수 대상)은 plan 까지만 생성하고
run 은 수행하지 않았다(`AuthInterceptor_preHandle.plan.json`).

## 파이프라인 실행 중 발견한 사항

테스트가 고정한 실측 동작 중 결함으로 보고할 항목:

- 인증 실패(1002~1006), 서비스 예외(1010, 3010, 3011, 3012), 복호화 실패가 모두 500 + Spring 기본 에러 본문으로
  수렴하고 에러 코드가 응답에 없다. 커스텀 예외 핸들러가 없어 분기를 응답으로 구분할 수 없다.
  `AuthInterceptor` 의 `response.setStatus(401)` 도 500 으로 덮인다.
- 결제 실패(3001)·결제 5xx·빈 응답에도 주문 행이 `PENDING` 으로 남는다(롤백 없음).
- `giftNo` 생략 시 `GIFT_NO NULL` 행이 INSERT 된 뒤 500 이 난다.
- `amount` 음수, `phone` 공백, `giftNo` 공백/1자에 대한 검증이 없다.
- `PaymentClient` 에 타임아웃이 없어(`payment.api.timeout` 미사용) 지연 응답을 그대로 기다린다.

bbtg 스킬/문서 쪽 관찰(이번 실행에서 우회한 방법 포함):

- `generate-tests` SKILL.md 의 compose 레시피 `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:--javaagent:otel}` 은
  `server-coverage` cli 가 호스트 env 에 JaCoCo 만 넣어 넘기는 순간 기본값(OTEL)이 사라진다. 이 예제는
  OTEL 을 `JDK_JAVA_OPTIONS` 로 분리해 두 agent 가 공존하게 했다.
- SKILL.md 템플릿의 `RUN_ID`(`Long.toHexString`)는 선행 0 이 잘려 6자 미만이 될 수 있어 길이 경계 픽스처가
  어긋난다. `%06x` 로 고정했다.
- `prepare-test-env` 의 `final_name` 은 `order-api` 로 보고되지만 실제 JAR 은 `order-api-1.0.0-SNAPSHOT.jar` 다.
- `plan-tests` 는 `@GetMapping` 핸들러를 POST 로 판정했고(`--http-method GET` 으로 재실행), `getOrderDetail` 의
  `CANCELLED → null` 분기를 계획에서 놓쳤다(수동 보강). 제거된 `extract-api-specs` 스킬을 여전히 호출하려 한다.
- `mutate-red-params` 는 GET 엔드포인트에도 `.post(API_PATH)` 스니펫을 만들고, 서비스 파라미터명(`orderId`)을
  써서 실제 쿼리 파라미터명(`order_id`)과 다르다.
- `derive-test-data`(MyBatis) 는 DDL 을 읽지 않고 `ORDER_ID VARCHAR(50)`, `AMOUNT VARCHAR(255)` 같은 추정 타입을
  출력한다. setup SQL 은 DDL 을 기준으로 작성했다.
- `dependency-map` 은 `orderRequest.getPartnerId()` 같은 인스턴스 호출을 `[Static] Request.getPartnerId` 로
  기록하며, 이 이름이 `assess-mutation targets` 의 "파일 경로를 찾지 못한 클래스" 로 이어진다.
  → **수정됨**: static 후보를 독립된 대문자 시작 수신자로 한정해 오분류를 제거했다. 이 폴더의
  `dependency-map`/`mutation` 산출물은 수정된 스킬로 재생성한 결과이며, `targets.json` 의
  `unresolved` 는 비어 있다.
