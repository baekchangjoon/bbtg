---
name: run-listener-tests
description: >
  Use when the user asks to run generated message-listener (@KafkaListener / @RabbitListener) black-box tests and measure coverage —
  e.g. '리스너 테스트 실행하고 커버리지 측정해줘', 'run the listener black-box tests'.
  generate-listener-tests 가 만든 *ListenerBlackBoxTest 를 실행합니다. pre-step 으로 오버라이드 jar 빌드(--build-override)와
  기동 프로브(--probe-startup)를 수행하고, 공유 SUT 기동·준비 게이트·브로커 자원 레지스트리·컨테이너/스키마/브로커 누수·중단 시 정리를 맡습니다.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Java 8-21 SUT (host JDK 17+), Spring Boot 3.x (2.7: warning unverified_runtime), spring-kafka/spring-rabbit 3.x, Docker Compose, apache/kafka 3.8, rabbitmq 3.13-management, MySQL/MariaDB(PostgreSQL 은 run 스키마 없이), Maven/Gradle"
---

# run-listener-tests

메시지 리스너 블랙박스 테스트 실행기입니다. 테스트는 실제 브로커에 메시지를 발행하고(`KafkaProbe`/`RabbitProbe`), 이 스킬은 그 주변의
공유 SUT·인프라·커버리지·정리를 맡습니다. 2차 `run-scheduled-job` 의 인자와 동작을 상속하고, 공용 로직은
`common_lib.coverage_tools`·`common_lib.run_resources`(스키마 레지스트리·누수·override 빌드·브로커 자원 정리)에 있습니다.

격리 모드는 batch-map 의 `isolation.mode` 가 정합니다.

| 모드 | 실행 모델 |
|---|---|
| `shared_correlated`, `serialized` | 실행기가 테스트 JVM 전에 **공유 SUT** 1개(`listener` 서비스, 원래 entrypoint)를 run 스키마로 띄우고 준비 게이트를 통과시킨 뒤 모든 테스트가 공유합니다 |
| `isolated_instance` | 테스트가 `ListenerLauncher.startIsolated` 로 `listener-isolated`(PropertiesLauncher + `/bbtg` 오버라이드)를 테스트마다 띄웁니다. 실행기는 레지스트리·누수·정리를 맡습니다 |

## 사용 순서

1. **오버라이드 jar 빌드** (SUT jar 를 다시 만들 때마다, 폴백 테스트가 있을 때)

   ```bash
   mvn -q -DskipTests package
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-listener-tests/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --build-override
   ```

2. **기동 프로브** (오버라이드 jar 를 만든 뒤 1회, 머신이 바뀌면 다시)

   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-listener-tests/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --probe-startup
   ```

3. **테스트 실행**

   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-listener-tests/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --project-name myapp \
     --test-classes OrderEventListenerOnOrderCreatedListenerBlackBoxTest --base-package com.example.order \
     --db-url jdbc:mysql://localhost:13307/orderdb --db-admin-user root --db-admin-password <password> \
     --kafka-bootstrap localhost:19092 --rabbit-url amqp://guest:guest@localhost:5673 --rabbit-mgmt-url http://localhost:15673 \
     --wiremock-url http://localhost:9091
   ```

스케줄 테스트(`run-scheduled-job`)와 같은 프로젝트에서 쓰면 `run-listener-tests --build-override` 를 나중에 실행하세요.
`run-scheduled-job --build-override` 는 `ListenerIsolationConfig` 없이 override.jar 를 다시 씁니다.

## `--build-override` (pre-step)

2차 오버라이드 소스(`BbtgOverrideConfig`, `NoopTaskScheduler`, `InvokeRunner`, Quartz 가 있으면 `QuartzTriggerRunner`)에
`skills/generate-listener-tests/templates/override/io/bbtg/override/ListenerIsolationConfig.java` 를 더해 `docker/bbtg-override/src/` 에 복사하고,
SUT fat jar 의 `BOOT-INF/lib/*.jar` + `BOOT-INF/classes` 를 classpath 로 `javac --release <N>` 컴파일해 `docker/bbtg-override/override.jar` 를 씁니다.
`ListenerIsolationConfig` 는 Kafka·Rabbit 클래스를 리플렉션으로만 참조하므로 두 브로커 jar 가 없는 classpath 에서도 컴파일됩니다.
전제(jar·JDK 17+·SUT Java 17+)와 실패 코드(3)는 2차와 같습니다.

## `--probe-startup` (pre-step)

고유 compose 프로젝트(`bbtgprobe<난수>`, 기반 서비스 호스트 포트 비공개)에서 실측하고 `.bbtg/artifacts/test-env/listener-startup.json` 에 기록합니다.

| 단계 | 내용 | 기록 필드 |
|---|---|---|
| ① | 공유 SUT(`listener`)를 프로브 스키마 `<base>_probe` 로 띄워 준비 게이트 통과까지 | `shared_ready_seconds` |
| ② | `listener-isolated` 로 대상 1개(폴백 Kafka 진입점 우선)를 띄워 `BBTG_LISTENER_READY` 까지 | `isolated_ready_seconds`, `injection_ok` |
| ③ | 앱 사용자로 프로브 스키마 접속 | `grant_ok` |
| ④ | 공유 group 멤버 수와 공유 Rabbit 큐 consumers 수가 ② 전후로 같은가(비대상 컨테이너 미참여). 비교할 공유 group·큐가 없으면 false | `isolation_ok` |
| ⑤ | Kafka: 대상 group 이 `<원래>.<프로브 tid>` 인가(READY 줄 + describe). Rabbit: 큐 `<원래>.<프로브 tid>` consumers ≥ 1 이고 원래 큐 consumers 가 늘지 않았는가 | `isolation_ok` |
| 계산 | `clamp(ceil(isolated_ready_seconds × 2 × (1 + 병렬도/4)), 10, 120)` (병렬도 = `--batch-parallelism`, 기본 2) | `recommended_allowance_seconds` |

- ④⑤ 가 모두 성립해야 `isolation_ok: true` 입니다. false 면 `isolated_instance` 진입점은 `serialized` 로 내려갑니다.
- 비-Boot jar 이면 ①③ 만 실측하고 `injection_ok: false, isolation_ok: false` 로 기록한 뒤 종료 코드 0 입니다.
- Boot 레이아웃인데 ② 가 실패하면(READY 미출력, `result=ERROR`, 컨테이너 종료) `error` 를 기록하고 종료 코드 3 입니다.
- 컨테이너는 `bbtg-<RUN_ID>-probe-*` 이름과 `bbtg.run` 라벨로 띄우고, 끝나면 컨테이너·네트워크·볼륨·빌드 이미지를 모두 지웁니다.

## 테스트 실행 (기본 모드)

1. **정적 사전 검사** — 하나라도 실패하면 종료 코드 3. docker 를 띄우기 전에 모두 확인합니다.
   - batch-map(`kind: message_listener`)이 있음. 테스트 클래스 `<pascal_name>ListenerBlackBoxTest`(접미 변형 포함)로 대상 batch-map 을 고르고, 대응하지 않는 클래스(진단 테스트 등)가 있으면 전체를 대상으로 봅니다
   - compose `listener` 서비스(`profiles: [listener]`, `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}`)
   - 폴백 테스트가 있으면 `listener-isolated`(`/bbtg` 볼륨 + PropertiesLauncher entrypoint), `override.jar`, `listener-startup.json`
   - 대상 브로커의 compose 서비스(`kafka`·`rabbitmq`)
   - `--kafka-bootstrap` 이 compose `kafka` 의 호스트 포트(`localhost:<published>`)가 아니면 경고, `--allow-external-broker` 가 없으면 실패. 브로커는 run 전용이어야 합니다(이전 오프셋·잔여 메시지가 run 스키마로 재생되지 않게)
   - `--no-shared` 인데 공유 모드 테스트가 있으면 실패
2. **`--dry-run`** 이면 공유 SUT 명령·테스트 명령·sys props 를 비밀값을 가려 출력하고 종료 코드 0(docker 기동 없음).
3. **기반 서비스** — `db`·`wiremock`·`kafka`·`rabbitmq` 중 떠 있지 않은 것만 `up -d --wait` 합니다. 이미 떠 있던 서비스(E2E 하네스·사용자)는 실행기가 내리지 않습니다.
4. **런타임 사전 검사** — 종료 코드 3: 브로커 호스트 포트 불통, management API 무응답, 스키마 생성 권한 없음(`bbtg_precheck_<RUN_ID>`), 공유 group 에 LAG > 0 커밋 오프셋("이전 메시지 잔존 — 브로커 볼륨을 비우거나 `docker compose down -v`").
5. **패키징 + 이미지 빌드** — `--skip-package` 가 아니면 패키징, 그다음 `docker compose build listener [listener-isolated]`.
6. **토픽 사전 생성**(`--precreate-topics`, 기본 on) — 로드한 Kafka batch-map 의 입력·`extra_topics`·DLT·회신 토픽을 `/opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --create --if-not-exists` 로 만듭니다. 결과가 `Created` 인 토픽만 `resources.txt` 에 `+kafka-topic:` 으로 기록하고 종료 시 지웁니다. 이미 있던 토픽은 건드리지 않습니다.
7. **공유 SUT** — 공유 모드 테스트가 있으면:
   1. run 스키마 `<base>_T<RUN_ID>shr` 를 레지스트리 `+` 후 만들고 GRANT·DDL 을 적용합니다(batch-map `isolation.run_schema: false`, 예: PostgreSQL 이면 만들지 않고 compose 기본 DB 를 씁니다)
   2. `docker compose run -d --name bbtg-<RUN_ID>-listener --label bbtg.run=<RUN_ID> -e JAVA_TOOL_OPTIONS=<jacoco> listener --spring.datasource.url=<run 스키마> --spring.batch.job.enabled=false --spring.quartz.auto-startup=false <shared_overrides 합집합> <--prop 값>`
   3. **준비 게이트**(`--ready-timeout`, 기본 120초, `--ready-poll-seconds` 간격): Kafka 는 진입점 group 마다 `kafka-consumer-groups.sh --describe`(+`--state`)로 `Stable` + 구독 토픽(`destination.name` + `extra_topics`) 모든 파티션 할당, `auto_offset_reset` 이 `latest`(또는 `unknown` — 보수적으로 latest 취급)면 모든 파티션 `CURRENT-OFFSET` 존재까지. Rabbit 은 management `GET /api/queues/<vhost>/<queue>` 의 `consumers ≥ 1`. 매 루프 컨테이너가 `exited` 면 시한을 기다리지 않고 exit code·로그 tail 과 함께 종료 코드 3. 시한을 넘기면 "**준비 게이트 시한 초과**" + 미준비 group/큐 + 로그 tail 80줄과 함께 종료 코드 3(컨테이너·run 스키마는 정리)
8. **테스트 실행** — 새 프로세스 그룹, `--test-timeout`, 결과 건수 파싱(0건·파싱 불가는 실패). 타임아웃은 중단 경로 정리 후 종료 코드 1.
9. **커버리지** — 공유 SUT 를 내린 뒤(JaCoCo dumponexit) 이 run 의 `batch-T<RUN_ID>*.exec`(공유 SUT 는 `batch-T<RUN_ID>SHRD0000.exec`)를 머지하고 리포트를 만듭니다.
10. **종료 경로** — 아래 "정리와 누수 검사".

## 정리와 누수 검사

모든 종료 경로(0/1/3/4/130)에서 같은 순서로 정리합니다. 단계마다 예외를 잡아 앞 단계 실패가 뒤 단계를 막지 않습니다.

1. 공유 SUT 가 테스트 중 종료됐으면 exit code·`OOMKilled` 보고(컨테이너 제거 전). 테스트가 green 이어도 종료 코드 1
2. (중단이 아니면) 공유 group LAG > 0 경고 — "독성 메시지 루프 가능성". 종료 코드에는 영향 없음
3. 공유 SUT `docker stop -t 10` → `docker rm` → (중단이 아니면) run 스키마 DROP + 레지스트리 `-`
4. `bbtg.run=<RUN_ID>` 라벨 컨테이너 제거(정상 경로에서는 남은 것 자체가 누수 증거)
5. 경로별:

| 경로 | 동작 |
|---|---|
| 정상(0/1/3/4) | 사전 생성 토픽 삭제 → **누수 검사**: 라벨 컨테이너 증거, 스키마(레지스트리 잔존 ∪ `SHOW DATABASES` 이 run 범위), 브로커 자원(`resources.txt` 잔존 ∪ 이름에 `.T<RUN_ID><nonce><seq>`·`bbtg-probe-T<RUN_ID>…` 가 든 토픽·group·큐). 남은 것이 있으면 목록을 출력하고 **삭제하지 않은 채** 종료 코드 4(다른 실패 코드가 있으면 그 코드 유지). 조회 실패도 누수 0 으로 보지 않습니다 |
| 중단(SIGINT/SIGTERM/타임아웃/예기치 않은 예외) | 프로세스 그룹 kill → 컨테이너 정리 → `resources.txt` 잔존 + 이름 필터(`@RetryableTopic` 파생 `<g>-retry-<n>.<tid>`·`<g>-dlt.<tid>` group 과 파생 토픽 포함)로 찾은 브로커 자원 삭제(`/opt/kafka/bin/kafka-topics.sh … --delete`, `kafka-consumer-groups.sh … --delete`, `rabbitmqctl delete_queue`) → 레지스트리 스키마 `DROP DATABASE IF EXISTS` → 종료 코드 130(타임아웃은 1, 예기치 않은 예외 — 예: 게이트 호출 `TimeoutExpired` — 는 오류를 출력하고 3) |

6. 실행기가 직접 `up` 한 기반 서비스만 `docker compose rm -s -f -v` 로 내립니다(`--keep-infra` 면 남김). 누수 검사는 이보다 먼저 합니다.

이름 필터는 tid 길이(`T<RUN_ID>` + nonce 4 + seq 4)를 강제하므로 `R1` 과 `R12` 처럼 접두가 겹치는 다른 run 의 자원은 보지도 지우지도 않습니다.
**같은 `--run-id` 로 두 invocation 을 동시에 실행하는 것은 지원하지 않습니다.**

## 인자

2차 공통 인자(`--project-dir`, `--docker-compose`, `--project-name`, `--test-classes`, `--test-task`, `--test-cmd`, `--base-package`,
`--db-url/--db-user/--db-password`, `--db-admin-user/--db-admin-password`, `--wiremock-url`, `--batch-parallelism`, `--run-id`, `--no-coverage`,
`--include-tags`, `--server-dir`, `--test-timeout`, `--skip-package`, `--build-override`(`--javac`, `--java-release`), `--probe-startup`(`--probe-timeout`),
`--extra-sys-prop`, `--dry-run`)는 `run-scheduled-job` 과 같습니다. `--db-user/--db-password` 를 생략하면 compose `listener` 의
`SPRING_DATASOURCE_USERNAME/PASSWORD`(리터럴)를 씁니다.

| 3a 인자 | 설명 |
|---|---|
| `--kafka-bootstrap` | 호스트 기준 Kafka bootstrap (기본 `localhost:19092`) |
| `--rabbit-url` | 호스트 기준 AMQP URL (기본 `amqp://guest:guest@localhost:5673`). management 자격도 여기서 읽습니다 |
| `--rabbit-mgmt-url` | management API (기본 `http://localhost:15673`) |
| `--rabbit-stats-interval-ms` | `-Dtest.rabbit.stats-interval-ms` (기본 500, compose `collect_statistics_interval` 과 같게) |
| `--ready-timeout` / `--ready-poll-seconds` | 준비 게이트 시한(초, 기본 120) / 조회 간격(초, 기본 2) |
| `--no-shared` | 공유 SUT 를 띄우지 않음(공유 모드 테스트가 있으면 종료 코드 3) |
| `--allow-external-broker` | compose 밖 브로커 허용(경고는 출력) |
| `--precreate-topics` / `--no-precreate-topics` | 토픽 사전 생성 on(기본)/off |
| `--prop KEY=VALUE` | 공유 SUT 기동 인자 추가(반복 가능, 예: `--prop app.x=1`; 값이 `--` 로 시작하는 `--prop=--app.x=1` 형태도 받으며 앞의 `--` 는 없으면 자동으로 붙는다). 같은 키의 `shared_overrides` 를 대체(경고) |
| `--keep-infra` | 실행기가 띄운 기반 서비스도 남김 |
| `--batch-map-dir` | batch-map 디렉터리 (기본 `.bbtg/artifacts/batch-map`) |

## 테스트 JVM 시스템 프로퍼티

1차의 `test.db.*`(run 스키마가 있으면 `test.db.url` 도 `test.listener.shared.db-url` 과 같은 run 스키마 URL — 정적 `Db` 와 `sharedDb()` 가 같은 스키마를 본다. 그래도 공유 모드 테스트는 `ListenerEnv.sharedDb()` 를 쓴다, LB4), `test.wiremock.url`, `test.run.id`, `test.batch.*`, 병렬도·태그 프로퍼티에 더해 다음을 전달합니다(부록 A.2).

| 프로퍼티 | 값 |
|---|---|
| `test.listener.batch-map-dir` | `<프로젝트>/.bbtg/artifacts/batch-map` |
| `test.listener.shared.db-url` | 호스트 기준 run 스키마 URL (run 스키마가 없으면 `--db-url`, 공유 SUT 가 없으면 빈 값) |
| `test.listener.shared.container` | `bbtg-<RUN_ID>-listener` (공유 SUT 가 없으면 빈 값) |
| `test.listener.resources` | `<프로젝트>/.bbtg/artifacts/batch-runs/<RUN_ID>/resources.txt` |
| `test.listener.startup-allowance` | `listener-startup.json` 의 `recommended_allowance_seconds` (없으면 0) |
| `test.kafka.bootstrap`, `test.broker.url`, `test.rabbit.mgmt-url`, `test.rabbit.stats-interval-ms` | 3a 인자 값 |
| `test.db.admin.*`, `test.schema.*`, `test.scheduled.launcher-class` | 2차와 같은 규칙(폴백 `TestSchema`·`ListenerLauncher` 용; container-url 은 compose `listener` 의 `SPRING_DATASOURCE_URL`) |

## 비밀번호 전달과 마이그레이션 (4c)

- 관리자·앱 DB 비밀번호는 테스트 명령(mvn/gradle)과 docker argv 에 싣지 않습니다. 테스트 JVM 에는 env `BBTG_DB_ADMIN_PASSWORD`(관리자, `TestSchema`)·`BBTG_DB_PASSWORD`(앱 사용자, `Db`·`BatchMeta`·`TestSchema.db()`·`ListenerEnv`·`DbJobEnv`)로만 넘기고, `-Dtest.db.admin.password`·`-Dtest.db.password` 는 보내지 않습니다. 컨테이너 안 mysql 호출은 `docker compose exec -e MYSQL_PWD db mysql …` 형태로, 값은 실행기 프로세스 env 로만 넘깁니다.
- 4c 이전에 복사한 지원 클래스(`TestSchema`·`Db`·`BatchMeta`·`ListenerEnv`·`DbJobEnv`)에는 이 env 폴백이 없습니다. 실행기는 `src/test/java` 아래의 이런 사본을 찾으면 인프라를 띄우기 전에 종료 코드 3 으로 멈추고 `<파일> predates 4c env-only secrets — regenerate tests or re-copy support classes` 를 출력합니다. 생성 스킬을 다시 실행하거나 템플릿(`skills/common_lib/java_templates/`, `skills/generate-*-tests/templates/`)을 다시 복사하세요(첫 줄 `package` 만 바꿉니다).
- 4d부터 지원 클래스 템플릿은 Java 8 소스이고 2행에 `// bbtg-support-version: 4d` 표식이 있습니다(`J8.java`·`J8Http.java` 헬퍼 포함). 실행기는 지원 클래스 이름(`run_resources.SUPPORT_CLASS_NAMES`)의 사본에서 앞 5행에 이 표식이 없으면 같은 방식으로 종료 코드 3 으로 멈추고 `<파일> predates 4d Java 8 support classes — regenerate tests or re-copy support classes` 를 출력합니다. 프로젝트가 같은 이름으로 직접 작성할 수 있는 일반 이름(`run_resources.GENERIC_SUPPORT_NAMES` = `Db`·`WireMockStubs`·`MiniJson`·`CronEval`·`TestSchema`·`SchemaDb`·`JavaSerial`)은 표식 줄을 뺀 본문에 bbtg 문구도 옛 bbtg 템플릿 지문도 없으면 프로젝트 고유 클래스로 보고 검사하지 않습니다. 그 밖의 지원 클래스 이름(`BatchLauncher`·`QuartzMeta`·`DbJobAdapter`·`J8` 등)은 내용과 무관하게 항상 표식이 있어야 합니다. 다시 복사할 때 2행 표식을 지우지 마세요.
- 그대로 두는 것: 사용자가 직접 주는 CLI 인자 `--db-password`·`--db-admin-password` 는 이 실행기 프로세스의 argv 에 남습니다(생략하면 compose `MYSQL_ROOT_PASSWORD`·`SPRING_DATASOURCE_PASSWORD` 를 읽어 argv 없이 동작합니다). prepare-test-env 가 만든 compose 의 db healthcheck(`mysqladmin … -p…`)는 컨테이너 안 명령이라 호스트 argv 에는 없지만 `docker inspect` 로 보입니다(일회용 테스트 자격 증명). HTTP 파이프라인(`run-tests`·server-coverage 의 `run_tests`)은 생성 HTTP 테스트가 `-Dtest.db.password` 를 직접 읽으므로 이번에 바꾸지 않았습니다.

## 종료 코드

| 코드 | 의미 |
|---|---|
| 0 | 성공 (`--probe-startup` 비-Boot `injection_ok: false` 포함) |
| 1 | 테스트/빌드 실패, 테스트 타임아웃, 결과 파싱 불가, 0건 실행("실행 건수 0"), exec 없음, 리포트 생성 실패 |
| 3 | 사전 검사·준비 게이트 실패 |
| 4 | 누수 발견 (컨테이너는 제거됨, 스키마·브로커 자원은 목록만 출력) |
| 130 | SIGINT/SIGTERM 중단 (정리 수행 후) |

## 한계

- run 스키마·폴백 테스트별 스키마는 MySQL/MariaDB 만 지원합니다. PostgreSQL 은 공유 SUT 가 compose 기본 DB 에 붙고 폴백(`isolated_instance`)은 쓸 수 없습니다.
- 중단 경로의 Rabbit 큐 삭제는 기본 vhost(`/`)를 가정합니다.
- 준비 게이트는 `assignmentCommitOption=NEVER` 같은 비기본 커밋 설정을 보정하지 않습니다(inspect-batch 경고 참조).
