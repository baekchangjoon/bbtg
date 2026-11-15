---
name: generate-batch-tests
description: Use when the user asks to generate black-box tests for a Spring Batch Job or a CommandLineRunner/ApplicationRunner — e.g. "settlementJob에 대해 블랙박스 테스트 생성해줘", "generate batch black-box tests for SettlementJobConfig". Orchestrates inspect-batch → dependency-map/plan-tests/find-external-calls/derive-test-data → code generation → check-test-code --profile batch → run-batch-job, producing a test class, BatchLauncher/BatchMeta support classes, setup/teardown SQL and WireMock stubs.
metadata:
  compatibility: "Spring Batch 4.3/5.x, Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, Java 8+ test syntax, Maven/Gradle/Ant/Eclipse"
---

## 사전 확인 (파이프라인 시작 전 필수)

1. `pip install tree-sitter tree-sitter-java` 가 되어 있어야 한다. 없으면 사용자에게 안내한다.
2. `mkdir -p .bbtg/references .bbtg/artifacts`
3. `.bbtg/references/`의 DDL(`*.sql`)은 `derive-test-data`·setup SQL 작성의 근거다 (→ `generate-tests/SKILL.md` §Reference Documents).
4. 지원 범위: Spring Batch 5.x(6.x는 정적 탐지만), DB는 MySQL/MariaDB/PostgreSQL. 그 외는 "한계" 절을 사용자에게 알린다.

# BBTG — Batch Black-Box Test Generation

> 스케줄 진입점(`scheduled_method`/`quartz_job`, `@Scheduled`·Quartz)은 `skills/generate-scheduled-tests/SKILL.md` 를 따른다. 두 종류가 함께 있으면 pre-step(compose·DDL)은 한 번만 수행한다.

> 4c: 순수 Java `main`이 작업 후 끝나는 1회 실행형 F9(`kind == "cron_main"`, `lifecycle == "terminating"`)는 Spring Batch 메타 테이블이 없다. 아래 "4c: 1회 실행형 F9" 절을 따르고, 이 문서의 O2(`STATUS`)·`BatchMeta` 규칙은 적용하지 않는다. 상주 크론 `main`(`lifecycle == "resident"`)은 `generate-scheduled-tests`다.

배치 Job/Runner 를 **별도 프로세스(컨테이너)로 1회 실행**하고, 메타테이블·업무 테이블·WireMock 으로 결과를 단언하는 블랙박스 테스트를 만든다. 순서는 Pre-Step → B0 → B0.5 → B1 → B2 → B3 → B4 → B5 → B6 이며 생략하지 않는다.

## Core Principles

공통 원칙은 **`skills/generate-tests/SKILL.md` §Core Principles(1~10) · §Step 0.5 · §Step 4 유의미성 규칙을 그대로 따른다** (내부 클래스 import 금지, 내부 모킹 금지, 직접 JDBC 검증, 실제 DB, Zero Hallucination, 구체적 assertion). RestAssured 항목만 HTTP 전용이므로 배치에는 적용하지 않는다. 배치 고유 원칙은 다음과 같다.

1. **exit code 단독 단언 금지.** Boot 기본값에서는 Job 이 FAILED 여도 exit 0 이다. 모든 케이스가 메타테이블 `STATUS`(O2)를 단언하고, Runner 는 업무 테이블(O3)을 단언한다. exit code 는 보조 단언이다.
2. **인프로세스 실행 금지.** `@SpringBootTest`, `@SpringBatchTest`, `JobLauncherTestUtils`, `JobLauncher`, `JobOperator`, `JobRepository`, `org.springframework.batch.test.*` 를 쓰지 않는다 (화이트박스가 된다).
3. **tid 는 `BatchLauncher.nextTid()` 로만 발급한다.** 클래스별 카운터를 두면 동시에 도는 클래스끼리 컨테이너 이름·exec 파일이 충돌한다.
4. **타임아웃 필수.** `BatchLauncher.launch(tid, args, Duration)` 의 `Duration` 은 호출 안에 리터럴로 명시하고 10분을 넘기지 않는다.
5. 로그 문구(`stdout().contains("…Exception")`) 단언은 피한다. 같은 identifying 파라미터 재실행(`JobInstanceAlreadyCompleteException`)은 Spring Batch 계약이므로 테스트하지 않는다.

## 대상 모듈 `java_release`에 맞는 문법

생성 테스트와 복사하는 지원 클래스는 **대상 모듈의 Java 수준으로 컴파일**돼야 한다. 코드를 쓰기 전에 `.bbtg/artifacts/test-env/runtime.json`의 `java_release`(멀티 모듈이면 대상 모듈 `modules[*].java_release`, Boot 출력은 `project.java_release`)를 읽는다. 자세한 대응표·`check-test-code` 금지 토큰 표·지원 클래스 복사·테스트 위치·테스트 의존 선언은 공용 문서 [`docs/java-level-compat.md`](../../docs/java-level-compat.md)를 따른다. 요약:

- `java_release` ≤ 16 이면 `record`·`var`·텍스트 블록·switch 화살표·`List.of`/`Map.of`·`isBlank`/`strip`·`java.net.http` 등을 쓰지 않는다. 이 문서의 예시는 Java 8 문법(`J8.listOf`·`J8.mapOf`, `String.format`)으로 쓰여 있다. `J8.java`·`J8Http.java`는 지원 클래스와 항상 함께 복사한다.
- 테스트 파일은 `runtime.json.modules[*].test_source_root` 아래에 둔다(Maven·Gradle `<module>/src/test/java`, Ant·Eclipse `bbtg-test/java`).
- Dockerfile `FROM`은 `runtime_image`(예: Java 8 → `eclipse-temurin:8-jre`), jar 경로는 `<module>/target/*.jar`(Gradle `<module>/build/libs/*.jar`)다. 테스트 의존은 Maven·Gradle이면 사용자가 빌드 파일에 선언하도록 안내하고, Ant·Eclipse면 실행기가 준비하므로 선언하지 않는다.

## Pre-Step: 테스트 환경 구성 (프로젝트당 1회)

산출물 `.bbtg/artifacts/test-env/{name}.json`이 이미 있으면 재사용한다. 없으면 실행한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path .
```

산출물의 `batch` 섹션(`supported`, `schema_init`, `isolation_level_for_create`)을 읽고, 없는 파일만 생성한다. `docker/` 공통 구성(jacoco-agent, init-db, DB·wiremock 서비스)은 `generate-tests/SKILL.md` §Pre-Step 을 따르되 **OTEL 에이전트는 붙이지 않는다**.

1. `batch.supported == false`(H2/Oracle 등)면 경고를 사용자에게 알리고, 메타 스키마·compose 는 사용자가 채우도록 안내한 뒤 생성은 계속한다.
2. `docker/Dockerfile` (배치용):
   ```dockerfile
   FROM <runtime.json runtime_image>
   COPY <module>/target/*.jar /app/app.jar
   ```
   `FROM` 은 대상 모듈의 `runtime_image`(Boot 는 `prepare-test-env` 산출물 `project.runtime_image`, 비 Boot 는 `runtime.json` `runtime_image` — Java 17 이면 `eclipse-temurin:17-jre`, Java 8 이면 `eclipse-temurin:8-jre`)를 그대로 쓴다(`check-test-code` 가 다르면 ERROR). jar 경로는 `<module>/target/*.jar`(Gradle `<module>/build/libs/*.jar`), 단일 모듈(`module == "."`)이면 `target/*.jar` 다.
   Maven 은 fat JAR 가 전제다 (`spring-boot-maven-plugin` 없으면 `spring-boot:repackage`, Gradle 은 `bootJar`).
3. `docker/docker-compose.yml` 에 `batch` 서비스를 추가한다 (DB 접속 env 는 `prepare-test-env` 산출물의 `db.url`(컨테이너 내부 호스트명)로 치환):
   ```yaml
   batch:
     build: { context: .., dockerfile: docker/Dockerfile }
     profiles: [batch]
     depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }
     environment:
       SPRING_DATASOURCE_URL: ${BBTG_DB_URL}
       SPRING_BATCH_JOB_ENABLED: "true"
       SPRING_BATCH_JDBC_ISOLATION_LEVEL_FOR_CREATE: ${BBTG_BATCH_ISOLATION:-READ_COMMITTED}
       JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}     # BatchLauncher 가 -e 로 덮어쓴다
     volumes:
       - ./jacoco-agent:/jacoco
       - ./jacoco-output:/jacoco-output
       - ./batch-output:/batch-output
     entrypoint: ["java", "-jar", "/app/app.jar"]
   ```
   `JAVA_TOOL_OPTIONS` 치환과 `profiles: [batch]` 가 빠지면 `run-batch-job` 이 사전 검사에서 실패한다.
4. **메타 스키마 provisioning**: `batch.schema_init.provision_required == true`(`initialize-schema` 가 `embedded`(Boot 기본)·미설정·`never` 인 외부 DB)이면 사용 중인 `spring-batch-core` 버전의 jar 에서 DDL 을 추출해 `docker/init-db/01-spring-batch-schema.sql` 로 둔다. `always` 면 불필요하다.
   ```bash
   JAR=$(find ~/.m2 -name "spring-batch-core-<ver>.jar" | head -1)   # Gradle 은 ~/.gradle/caches
   unzip -p "$JAR" org/springframework/batch/core/schema-<db>.sql > docker/init-db/01-spring-batch-schema.sql
   ```
   `<db>` 는 `mysql` / `mariadb` / `postgresql` 이다. 이 단계를 빠뜨리면 테스트가 "메타 미기록"으로 실패한다.
5. `src/test/resources/junit-platform.properties` 가 **없을 때만** 만든다 (있으면 건드리지 않는다. 실행 시 `run-batch-job` 이 `-D` 로 병렬도를 덮어쓴다).
   ```properties
   junit.jupiter.execution.parallel.enabled=true
   junit.jupiter.execution.parallel.mode.default=same_thread
   junit.jupiter.execution.parallel.mode.classes.default=concurrent
   junit.jupiter.execution.parallel.config.strategy=fixed
   junit.jupiter.execution.parallel.config.fixed.parallelism=2
   ```

## B0: inspect-batch

**Fast Path**: `.bbtg/artifacts/batch-map/{JobName}.json` 이 있으면 재사용하고 B0 을 건너뛴다 (소스가 바뀌었다고 의심되면 재실행).

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob      # Job
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --runner com.example.PurgeRunner   # Runner
```

산출물(`batch-map/{Job}.json`)에서 아래를 확정한다. 이후 모든 단계가 이 JSON 의 값만 쓴다 (추측 금지).

- `launch.identity_param` (자기 실행 식별 파라미터), `launch.parameters_contract`
- `steps[]` (reader/processor/writer 클래스·시작 메서드·입력/출력 테이블), `fault_tolerance`
- `parallel_safety.verdict` / `tables` / `reasons`, `external_isolation`, `exit_code.generator`

`parallel_safety.verdict` 가 의심스러워 사용자가 근거를 알고 바꾸려 하면(예: 교착 재현 후 강등, 근거가 확실한 partitioned 승격) 사유를 기록한 뒤 재판정한다. **자동 강등은 하지 않는다.**

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob --parallel-override partitioned:partnerId
```

`inspect-batch` 가 Job 을 0건 탐지하면: Runner 탐지로 폴백하며, 그래도 없으면 명시적으로 중단한다.

## B0.5: 기존 테스트 자산 스캔 (생략 금지)

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "batch settlementJob"    # Runner 는 "runner PurgeRunner"
```

`query.existing[]` 에 같은 진입점의 테스트가 있으면 중복 생성하지 않고 부족한 케이스만 추가한다. `conventions.blackbox`(`@Tag`, 접미사, 빌드 태스크)와 기존 지원 클래스(`Db`, `WireMockStubs`)를 확인해 재사용한다 (→ `generate-tests/SKILL.md` §Step 0.5).

## B1: inspect-stack

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .
```

## B2: plan-tests

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind batch \
  --batch-map .bbtg/artifacts/batch-map/settlementJob.json
```

산출 케이스는 Happy Path / Invalid Input / Error Path / **Skip Path** 이다. 기대값은 HTTP 상태코드 대신 `expected.job_status`(COMPLETED/FAILED/NOT_LAUNCHED), `expected.step_counts`, `expected.exit_code`(Runner 이고 `generator != none` 일 때만)다. 계획 케이스를 임의로 빼거나 추가하지 않는다.

**plan-tests 가 사용자 코드에서 케이스를 못 만들 때** (reader·writer 가 모두 프레임워크 구현체라 시작 메서드가 없는 Job — 예: `JdbcCursorItemReader` → `JdbcBatchItemWriter`):
1. `plan-tests` 는 실패하지 않고(rc 0) batch-map 만으로 계획을 만든다 — `happyPath_<job>_completes` 1건, validator `required` 키마다 `invalidInput_<key>_missing`(NOT_LAUNCHED), `fault_tolerance` 가 있으면 Skip Path. 출력 `note` 와 `cross_check_warnings` 에 "프레임워크 reader/writer — 사용자 코드 없음" 이 남는다.
2. 이 fallback 계획을 그대로 쓴다. 케이스를 임의로 늘리지 않되, Happy Path 의 setup 데이터는 batch-map 의 reader `input_tables`·`where_columns`(리터럴 조건 포함)와 writer `output_tables` 를 보고 정한다 (예: `STATUS = 'PENDING'` 행 N건 + 조건 밖 행 1건).
3. 생성 규칙 1~8 은 그대로 적용한다 — 특히 1(exit code 단독 단언 금지: `BatchMeta` STATUS/step counts 와 업무 테이블을 함께 단언), 2(식별 파라미터), 3(대칭 락 표), 7(launch 인자 안의 `Duration` 리터럴).

## B3: 의존성·외부 호출·테스트 데이터

1. `dependency-map` 을 먼저 실행한다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind batch \
     --batch-map .bbtg/artifacts/batch-map/settlementJob.json     # Runner 는 --entry-kind runner
   ```
2. **병렬로** (서로 독립):
   - 각 Processor/Writer 시작 메서드에 `find-external-calls` 를 실행하고, 그 산출물을 `inspect-batch` 에 넘겨 `external_isolation` 을 확정한다.
     ```bash
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file <Processor.java> --method process --include-di-analysis
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob \
       --external-calls .bbtg/artifacts/find-external-calls/SettlementProcessor_process.json
     ```
   - `derive-test-data` (dependency-map 산출물 이후에만):
     ```bash
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py \
       --dependency-map .bbtg/artifacts/dependency-map/settlementJob.md
     ```
3. 외부 호출 처리는 `generate-tests/SKILL.md` §Core Principles 4번 표를 따른다 (HTTP 만 WireMock, 메시지 발행은 실제 브로커·테스트 컨슈머). 하드코딩 URL 은 best-effort 면 미검증 범위를 명시하고, 예외가 전파되면 테스트 불가 사유를 기재한다.

## B4: 코드 생성

### 산출물과 네이밍

| 산출물 | 이름 |
|---|---|
| 테스트 클래스 | Job: `{JobPascal}BatchBlackBoxTest`, Runner: `{Runner}RunBlackBoxTest` |
| setup/teardown SQL | `sql/{job-kebab}-{setup,teardown}.sql` |
| WireMock 스텁 | `wiremock/{job-kebab}-{external}-{scenario}.json` (`"urlPathPattern": "/t/${TID}/…"`) |
| 지원 클래스 | `BatchLauncher.java`, `BatchMeta.java`, `TestSchema.java`, `SchemaDb.java`, `J8.java`, `J8Http.java` (프로젝트당 1회) |

대상 저장소 규약(B0.5)이 있으면 그것을 우선한다. 접미사 `Batch`/`Run` 은 HTTP 테스트와 충돌을 막기 위해 항상 붙인다.

### 지원 클래스 템플릿

`BatchLauncher`·`BatchMeta` 는 **직접 작성하지 말고** `skills/generate-batch-tests/templates/{BatchLauncher,BatchMeta}.java` 를 테스트 소스 루트(테스트 클래스와 같은 패키지)에 복사한 뒤 첫 줄 `package ${PACKAGE};` 만 실제 패키지로 치환한다. 이미 복사돼 있으면 재사용한다. `BatchLauncher` 가 `TestSchema` 를 참조하므로(4c 1회 실행형 `launchPlainMain`) `skills/common_lib/java_templates/{TestSchema,SchemaDb}.java` 도 같은 방식으로 **항상** 함께 복사한다(1회 실행형이 없는 프로젝트도 컴파일에 필요). 지원 클래스는 Java 8 소스 수준이고 JDK 9+ API 를 같은 패키지의 헬퍼로 부르므로 `skills/common_lib/java_templates/{J8,J8Http}.java` 도 같은 방식으로 **항상** 함께 복사한다(4d). `Db`(JDBC 헬퍼)는 B0.5 에서 기존 클래스를 찾으면 재사용하고, 없으면 `skills/generate-batch-tests/templates/Db.java` 를 같은 방식(첫 줄 `package ${PACKAGE};` 치환)으로 복사한다(static API — 직접 작성 금지). `WireMockStubs` 는 기존 클래스를 찾으면 재사용하고, 없을 때만 HTTP 파이프라인과 같은 역할로 생성한다.

사용 API: `BatchLauncher.nextTid()`, `BatchLauncher.launch(tid, List<String> args, Duration)` → `Result.exitCode()/stdout()/stderr()`, `BatchMeta.findExecutionByParam(job, paramName, value)` → `Execution.status()/exitCode()/step(name)`, `Step.readCount()/writeCount()/filterCount()/processSkipCount()/readSkipCount()/writeSkipCount()/commitCount()/rollbackCount()`.

### 생성 규칙 1~8

1. exit code 단독 단언 금지 (Core Principle 1).
2. **자기 실행 식별**은 `batch-map.launch.identity_param` 으로 한다 (아래 식별 파라미터 표). `BatchMeta.findExecutionByParam` 으로 실행을 찾고, 단언은 `BATCH_JOB_EXECUTION`/`BATCH_STEP_EXECUTION` 에만 한다. 시각 조건은 쓰지 않는다. 0건이면 10초 polling 후 "메타 미기록"으로, 2건 이상이면 "식별 파라미터 중복"으로 실패한다.
3. **병렬 어노테이션**은 아래 대칭 락 표를 따른다. 모든 클래스에 `@Execution(CONCURRENT)` 를 붙인다.
4. **URL 프리픽스**: `external_isolation.mode == url_prefix` 면 `url_properties` 의 각 키를 실행 args 에 `--<key>=http://wiremock:8080/t/<tid>` 로 추가하고, 스텁은 `urlPathPattern: "/t/${TID}/…"` 로 쓴 뒤 로드 시 `${TID}` 를 치환한다. `body_match` 면 `bodyPatterns`/`queryParameters` 로 매칭한다.
5. **Skip Path**: `fault_tolerance.skip` 예외를 유발하는 입력 1건을 섞어 실행한다 → `STATUS=COMPLETED` AND `processSkipCount`(또는 read/write)`=1` AND 나머지 행 처리 확인. skip 한도 초과 케이스는 `STATUS=FAILED`.
6. 같은 identifying 파라미터 재실행 케이스는 만들지 않는다.
7. 타임아웃은 `launch(...)` 호출 안에 리터럴로 쓴다 — `BatchLauncher.launch(tid, args, Duration.ofMinutes(3))`. 상수(`BATCH_TIMEOUT`)로 빼지 않는다 (check-test-code BB3 는 호출 인자 안의 `Duration.ofX(N)` 리터럴만 인식한다). 10분을 넘기지 않는다.
8. **Runner Error Path**: `exit_code.generator == "none"` 이면 비0 exit code 를 기대하지 않고 업무 테이블(O3)로만 실패를 판정한다.

### 대칭 락 표 (`parallel_safety`)

`@ResourceLock` 은 같은 키를 선언한 테스트끼리만 조정하므로, Job 이 접근하는 **모든 테이블**에 락을 건다. 테이블 키는 대소문자·스키마 접두사를 정규화한 canonical 이름이며, `batch-map.parallel_safety.tables` 와 일치해야 한다 (`check-test-code` BB4).

| 조건 | 어노테이션 |
|---|---|
| `partitioned` Job 의 모든 접근 테이블 T | `@ResourceLock(value = "table:T", mode = ResourceAccessMode.READ)` |
| `shared_scan` / `unknown` Job 의 모든 접근 테이블 T | `@ResourceLock(value = "table:T", mode = ResourceAccessMode.READ_WRITE)` |
| `external_isolation.mode == lock` 인 외부 시스템 E | `@ResourceLock(value = "wiremock:E", mode = ResourceAccessMode.READ_WRITE)` |
| 모든 배치 테스트 클래스 (아래 행 제외) | `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)` — 테이블 락에 더해 항상 단다 |
| verdict 가 `partitioned` 가 아니고 `parallel_safety.tables` 가 빈 진입점 (Runner, 테이블 미상 Job) | `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ_WRITE)` (READ 대신). Runner 가 실제로 쓰는 테이블 락(예: `table:ORDERS` READ_WRITE)도 함께 단다 |

`batch:global` 의미: Runner·테이블 미상 진입점(READ_WRITE)은 다른 모든 배치 테스트와 직렬화되고, 그 밖의 테스트는 READ 끼리 동시에 돌며 테이블 락으로만 조정된다. `check-test-code` BB4 가 두 경우를 모두 강제한다(필요보다 강한 READ_WRITE 는 허용).

### 식별 파라미터 (`launch.identity_param`)

| `parameters_contract` | identity_param | 생성 방법 |
|---|---|---|
| validator 없음 / 미지정 키 허용 | `bbtg.tid` 주입 | args 에 `bbtg.tid=<tid>` 추가 |
| 미지정 키 거부, `bbtg.tid` 가 optional | `bbtg.tid` 주입 | 동일 |
| 미지정 키 거부, 허용 키 중 자유 값을 넣을 수 있는 identifying 키 존재 | 그 키를 고유화 (`injected=false`) | 예: `partnerId=P<tid>` — `findExecutionByParam(job, "partnerId", value)`. tid 는 `T<runId><nonce 4><seq 4>`(runId ≤ 10자, `run-batch-job` 이 검증) → `P<tid>` 는 최대 20자이므로 키 컬럼 길이를 확인한다 |
| 해당 없음 | `null`, `verdict=shared_scan` 강제 | Job 당 1회 실행 케이스만 만든다. 메타는 `JOB_NAME` + 최신 `JOB_EXECUTION_ID` 로 조회 (직렬화 전제) |

고유화하는 키의 `java_type` 별 값 생성 규칙 (inspect-batch 는 spec §5.3 에 따라 String/Long/Date 키만 고른다. Integer·LocalDate 등은 제외하고 `warnings` 에 사유를 남긴다):

| java_type | 값 | 예 (tid=`TR1A3F90001`) |
|---|---|---|
| `String` | `P<tid>` | `partnerId=PTR1A3F90001` |
| `Long` | tid 의 숫자부(JVM nonce 4자를 base36 으로 읽은 수) × 10000 + 시퀀스 4자리 — `Long.parseLong(nonce, 36) * 10_000 + Long.parseLong(seq)` (nonce = `tid.substring(tid.length() - 8, tid.length() - 4)`, seq = 끝 4자) | `batchNo=<숫자>` |
| `Date` (`java.util.Date`) | 업무 데이터와 겹치지 않는 고정 기준일 + 테스트별 일 오프셋 — `StrictJobBatchBlackBoxTest.uniqueAsOfDate` 처럼 기준일(예: `1100-01-01`, 실제 데이터 범위 밖)에 `(JVM 기동 초 mod 80000) × 32 + (seq mod 32)` 일을 더한다. 인자는 ISO 날짜 + 타입 표기 `asOf=<yyyy-MM-dd>,java.util.Date` | `asOf=1102-…,java.util.Date` |

Date 키가 reader WHERE 에 바인딩돼 업무 의미(기준일)를 가지면 고유화 값으로는 setup 데이터를 맞출 수 없다 — 그 경우 Job 당 1회 실행 케이스만 만들고 사유를 남긴다.

### `expected.job_status` 별 단언

- `COMPLETED` / `FAILED`: `findExecutionByParam(...).status()` 를 `equalTo` 로 단언하고 `step_counts` 를 `Step` getter 로 단언한다. 업무 테이블(O3)·WireMock `verifyCount`(O4)를 함께 단언한다.
- `NOT_LAUNCHED` (validator 거부·launch 실패로 메타가 안 쓰임): 메타가 없다는 사실을 단언한다.
  ```java
  AssertionError e = assertThrows(AssertionError.class, () -> {
      // launch 자체는 정상 반환한다 (exit 0 이든 비0 이든 단언하지 않는다)
      BatchLauncher.launch(tid, argsWithoutRequiredParam, Duration.ofMinutes(1));
      // 실패하는 쪽은 식별 단계다: 10초 polling 후 "메타 미기록"
      BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", tid);
  });
  assertTrue(e.getMessage().contains("메타 미기록"));
  ```
  이어서 업무 테이블이 변하지 않았음을 단언한다.

### 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(CONCURRENT)
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ)       // partitioned: READ 끼리 동시
@ResourceLock(value = "table:SETTLEMENT", mode = ResourceAccessMode.READ)
class SettlementJobBatchBlackBoxTest {
    @Test
    void happyPath_paidOrders_settled() throws Exception {
        String tid = BatchLauncher.nextTid();
        String partnerId = "P" + tid;
        Db.execute(load("sql/settlement-job-setup.sql"), J8.mapOf("PARTNER_ID", partnerId, "TID", tid));
        String stubId = WireMockStubs.register(load("wiremock/settlement-job-rate-success.json").replace("${TID}", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf(
                "--spring.batch.job.name=settlementJob", "partnerId=" + partnerId, "bbtg.tid=" + tid,
                "--settlement.rate-url=http://wiremock:8080/t/" + tid), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", tid);  // identity_param
            assertEquals("COMPLETED", exec.status());                                                      // O2
            assertEquals(0, r.exitCode());                                                                 // O1 (O2 와 함께)
            BatchMeta.Step step = exec.step("settleStep");
            assertEquals(3, step.readCount());  assertEquals(3, step.writeCount());  assertEquals(0, step.processSkipCount());
            assertEquals(3, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE partner_id = ?", partnerId));  // O3
            WireMockStubs.verifyCount(3, "/t/" + tid + "/rates/USD");                                      // O4
        } finally {
            WireMockStubs.remove(stubId);
            Db.execute(load("sql/settlement-job-teardown.sql"), J8.mapOf("PARTNER_ID", partnerId));
        }
    }
}
```

Job 이름 인자의 키는 batch-map `launch.property` 를 그대로 쓴다 — Boot 3 은 `--spring.batch.job.name=`, Boot 2 는 `--spring.batch.job.names=` (런타임 어댑터가 정한다; 예: `examples/variants/springboot2-batch`).

메타테이블은 teardown 에서 **지우지 않는다** (실행 이력 자체가 관측 대상이고 식별 파라미터로 격리된다). setup/teardown 은 업무 테이블만 정리한다. 테스트 명명·유의미성은 `generate-tests/SKILL.md` §Step 4 를 따른다.

## B5: 정적 검증

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile batch \
  --batch-map .bbtg/artifacts/batch-map/settlementJob.json \
  --java-file src/test/java/.../SettlementJobBatchBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql
```

BB1~BB5 위반(인프로세스 import, exit code 단독 단언, Duration 누락·10분 초과, 락 불일치, `/t/${TID}` 프리픽스 누락)은 모두 수정 후 재검증한다. BB6·BB7 경고는 사유를 판단해 수정하거나 근거를 남긴다. 위반이 0이 될 때까지 반복한다.

## B6: 실행·커버리지·뮤테이션

`run-tests/SKILL.md` 의 **Phase 2~5 를 그대로 따르되 Phase 1 만 `run-batch-job` 으로 대체**한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <compose-project> \
  --test-classes "SettlementJobBatchBlackBoxTest" --test-task <BLACKBOX_TASK> \
  --base-package com.example.settle \
  --db-url "jdbc:mysql://localhost:13306/DEMO" --db-user demo --db-password demo1234 \
  --wiremock-url http://localhost:9090 --batch-parallelism 2
```

1. GREEN 이 아니면 로그를 분석해 테스트·SQL 을 수정하고 재실행한다 (최대 3회, 이후 사용자에게 보고).
2. `assess-coverage --dependency-map .bbtg/artifacts/dependency-map/{Job}.md` 로 판정하고 70% 미만이면 `run-tests` Phase 3 대로 보강한다.
3. 커버리지 통과 후 `assess-mutation` 을 실행한다. 작업 트리는 생성 산출물을 커밋한 **clean 상태**여야 하며 `--allow-dirty` 는 쓰지 않는다. 명령 계약:
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
     --file src/main/java/com/example/settle/batch/SettlementProcessor.java --method process --max-mutants 8 \
     --build-cmd "mvn -q -DskipTests package" \
     --restart-cmd "docker compose -f docker/docker-compose.yml -p <name> build batch" \
     --test-cmd "python3 $CLAUDE_PLUGIN_ROOT/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name <name> --test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package com.example.settle --db-url … --db-user … --db-password … --wiremock-url …" \
     --work-dir .
   ```
4. 종료 시 `run-batch-job` 의 잔존 검사(`docker ps -a --filter label=bbtg.run=<RUN_ID>`)가 비어 있어야 green 이다. 무차별 `docker rm`/`prune` 은 쓰지 않는다.
5. 단일 실행으로 수동 재현할 때: `run-batch-job … --launch -- --spring.batch.job.name=settlementJob partnerId=P001 bbtg.tid=T000001`.

## 수동 진단 힌트

| 증상 | 원인·조치 |
|---|---|
| `JobInstanceAlreadyCompleteException` | identifying 파라미터가 고유하지 않다. `identity_param` 을 tid 로 고유화했는지, 같은 값을 재사용한 케이스가 없는지 확인 |
| `Deadlock found when trying to get lock` / `could not serialize access` | 동시 launch 의 메타테이블 INSERT 락 경합. compose 의 `SPRING_BATCH_JDBC_ISOLATION_LEVEL_FOR_CREATE=READ_COMMITTED` 확인. 재현되면 **사람이** `inspect-batch --parallel-override shared_scan` 으로 내리고 사유를 기록한다 |
| "메타 미기록" (`findExecutionByParam` 0건) | ① `JobParametersValidator` 가 `bbtg.tid` 를 거부(launch 실패), ② 메타 스키마 부재 (`01-spring-batch-schema.sql` provisioning 누락), ③ 테스트가 `BatchLauncher` 를 거치지 않았거나 args 에 `spring.batch.job.name` 이 없음 |
| JaCoCo 머지 대상 0개 | `batch` 서비스의 `JAVA_TOOL_OPTIONS` 치환 누락 또는 `BatchLauncher` 미사용 |

## 한계 (이번 릴리스)

- Spring Batch 6.x 는 정적 탐지만 지원한다 (`BatchMeta` 의 6.x 컬럼 분기는 합성 스키마로만 검증). 4.x(`JobBuilderFactory`·`StepBuilderFactory`)는 탐지하며, `BatchMeta`·`BatchLauncher` 가 메타 스키마 방언(`PARAMETER_NAME` → 5.x/6.x, `KEY_NAME` → 4.x)을 연결마다 런타임에 판정한다.
- 실행기는 Docker 런처만 지원한다. 로컬 `java -jar` 런처, 단일 exec(`append=true`) 모드, 메타 이력 정리는 후속 릴리스다.
- DB 는 MySQL/MariaDB/PostgreSQL 만 1차 지원한다 (H2/Oracle 은 `batch.supported=false`).
- `parallel_safety` 는 정적 판정이다. 거짓 `partitioned` 가 가장 위험하므로 의심스러우면 `shared_scan` 으로 내린다.
- 시퀀스 테이블(`BATCH_JOB_SEQ` 등) 경합은 `@ResourceLock` 으로 직렬화되지 않는다.
- `check-test-code` BB2/BB3 는 테스트 메서드 본문의 `BatchLauncher.launch(` 만 본다. launch 를 헬퍼 메서드로 감싸면 추적하지 않으므로 테스트 본문에서 직접 호출한다.

<!-- forms:begin -->
## F2: Boot 없이 Spring 컨텍스트를 직접 띄우는 Spring Batch (4a)

`inspect-batch --list` 행의 `runtime == "spring"`(또는 `plain`)·`form == "F2"`인 진입점은 이 절을 따른다. B0~B6의 규칙은 그대로 적용하고 아래만 다르다. 4a의 F2는 **Maven 빌드 + MySQL/MariaDB**만 지원한다.

### F2 Pre-Step (프로젝트당 1회, 빌드 후)

1. `mvn -q -DskipTests package`로 앱 jar를 만든다.
2. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --resolve-classpath` — 실행 jar 판정(shade/assembly 산출물·`Main-Class`·XML 네임스페이스 항목·`jdeps` 폐포) 또는 `mvn dependency:copy-dependencies` 폴백을 정하고 `.bbtg/artifacts/test-env/runtime.json`을 쓴다. exit 2면 출력의 사유(Maven 출력 꼬리, 샌드박스 렌더링 불가, 4a 범위 밖)를 사용자에게 보고하고 멈춘다. 범위 밖 사유는 Gradle 빌드(`build_unsupported:`)와 MySQL/MariaDB가 아닌 DB 방언(`dialect_unsupported:`)이며, 이때는 비 Boot 레시피를 만들지 않고 `runtime.unsupported`에 사유만 남긴다.
3. (일반 Pre-Step 2~3의 Boot용 Dockerfile·compose `batch` 서비스를 **대체한다**.) 산출물의 `recipes.compose_batch_plain`을 `docker/docker-compose.yml`로, `recipes.dockerfile_batch_plain`을 `docker/Dockerfile`로 **그대로** 쓴다(손으로 고치지 않는다). `batch` 서비스는 외부 송신이 막힌 `bbtg-sandbox`(`internal: true`) 네트워크에만 붙는다.
4. 비 Boot 앱은 메타 스키마 자동 초기화가 없다 — Pre-Step 4(메타 스키마 provisioning)를 항상 한다. 업무 DDL은 `docker/init-db/00-init-schema.sql`.
5. 진입점마다 `inspect-batch --path . --job <이름>`으로 batch-map을 만든 뒤 **주입 실효 프로브**를 돌린다:
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml \
     --project-name <compose-project> --wiremock-url http://localhost:9091 --probe-forms
   ```
   프로브는 관리자 계정(`--db-admin-user`/`--db-admin-password`, 기본 root)으로 프로브 전용 스키마·계정을 만들어 진입점을 한 번씩 실행하고 설정 주입이 실제로 먹는지 본다. 비밀번호는 argv에 나타나지 않는다(`MYSQL_PWD` 환경 변수, SQL은 stdin). 프로브 컨테이너는 `bbtg.probe`·`bbtg.probe.run` 라벨을 달며(`bbtg.run`이 아니다) 자기 라벨만 정리한다. 종료 코드: 0 = 대상 전부 verified, 1 = 일부 미검증(그 진입점은 다음 `inspect-batch`에서 `override_unverified:`), 3 = 사전 조건(`runtime.json` 없음, 범위 밖 빌드·방언, 관리자 접속 실패, 자원 생성 실패, 허용 문자 밖 값 — 출력 사유를 보고하고 멈춘다), 4 = 프로브 자원 정리 누수(`.bbtg/artifacts/test-env/probe-resources/`), 130 = 중단.
   그다음 `inspect-batch --job <이름>`을 다시 실행한다. `probe.verified == true`인 진입점만 생성한다. 프로브 뒤 앱을 다시 빌드해 jar **내용 다이제스트**(`forms-probe.json`의 `jar_sha256`)가 달라지거나 `classpath_strategy`가 프로브 때와 다르면 `override_unverified:`가 되고 `run-batch-job`도 exit 3으로 거부하므로 프로브부터 다시 한다. `generation: unsupported` 진입점(사유 접두 `override_unverified:`·`trigger_unavailable:`·`form_unknown:`·`jdbc_url_hardcoded:`·`external_url_hardcoded:`·`config_source_dynamic:`·`build_unsupported:`·`dialect_unsupported:`·`runtime_unknown:`)은 건너뛰고 목록과 사유를 사용자에게 보고한다(`plan-tests`도 `skipped`로 같은 정보를 낸다). 외부 base URL이 프로퍼티가 아니라 코드 리터럴로 박혀 있으면(`external_url_hardcoded:`) 4a는 격리할 수 없으므로 생성하지 않는다.

### F2 생성 규칙 (생성 규칙 1~8에 더한다)

- **F2-1 앱 인자 = `launch.runtime_main`.** 첫 항목은 `main` FQN이다. `args_format`이 `<jobName> k=v...`면 둘째가 `job_arg`, `<xml> <jobId> k=v...`면 `xml`·`job_arg`가 이어진다. 그 뒤에 Job 파라미터 `k=v`와 `bbtg.tid=<tid>`. `--spring.batch.job.name=`은 쓰지 않는다.
- **F2-2 설정은 앱 인자로 넘기지 않는다(F2에서는 생성 규칙 4의 `--<key>=<url_prefix>` 앱 인자를 대체한다).** DB URL·자격·외부 base URL은 `run-batch-job`이 jvm-props(환경 변수 `BBTG_BATCH_JVM_PROPS`)로 넘기고 `BatchLauncher`가 `JAVA_TOOL_OPTIONS`(-D, 컨테이너에는 env로)에 합친다. 테스트 코드에 `-D`나 `--<url_property>=`를 쓰지 않는다. 비밀 값(키 이름 패턴 `password|passwd|pwd|secret|token|credential`, 비밀 role 키, 컨테이너 DB 비밀번호 리터럴)은 로그·기록에서 가려진다. WireMock 스텁은 `/t/${TID}/…`(외부 base URL = `http://wiremock:8080/t/${TID}`).
- **F2-3 overlay.** `overrides[].via == "overlay_file"`인 진입점은 `launch` 전에 `BatchLauncher.writeOverlay(tid, "<file>")`(`<file>`은 batch-map `overrides[].source.file`), `finally`(또는 `@AfterEach`)에서 `BatchLauncher.removeOverlay(tid)`를 **인라인으로** 부른다(check-test-code R-F2). `removeOverlay`는 `docker/bbtg-overlay/<tid>`만 지우고 루트 `docker/bbtg-overlay/`는 남긴다.
- **F2-4 종료 코드는 `exit_code.mapping`을 따른다.** `CommandLineJobRunner`는 `COMPLETED → 0`, `FAILED → 1`. 실패 시나리오는 exit 1과 `STATUS = 'FAILED'`를 함께 단언한다.
- **F2-5 진단.** 메타 조회가 "메타 미기록"으로 실패하고 exit ≠ 0이면 메시지에 `DB override may not be effective (see forms-probe.json)`를 덧붙인다(아래 `findOrDiagnose`).
- **F2-6 격리는 1차와 같다**(공유 DB + `bbtg.tid` 상관 + `parallel_safety` 락). `db_per_test`를 쓰지 않는다.
- **F2-7 SQL 플레이스홀더.** SQL 플레이스홀더 `${KEY}`는 `?`로 바인딩되므로 따옴표로 감싸지 않는다; 문자열 조합은 `CONCAT('…', ${KEY}, '…')`. (`Db.execute`는 문자열 치환이 아니다 — `'${KEY}'`는 "Parameter index out of range"로 실패한다. check-test-code `[SQL1]`)

### F2 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:SETTLE_RESULT", mode = ResourceAccessMode.READ_WRITE)
@ResourceLock(value = "table:SETTLE_SOURCE", mode = ResourceAccessMode.READ_WRITE)
class SettleBatchBlackBoxTest {
    @Test
    void happyPath_settle_completes() throws Exception {
        String tid = BatchLauncher.nextTid();
        String batchKey = "B" + tid;
        Db.execute(Db.resource("sql/settle-setup.sql"), J8.mapOf("BATCH_KEY", batchKey));
        String stubId = WireMockStubs.register(Db.resource("wiremock/settle-partner-notify-ok.json").replace("${TID}", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, J8.listOf("com.example.plain.SettleMain", "settle", "batchKey=" + batchKey, "bbtg.tid=" + tid),
                    Duration.ofMinutes(3));
            BatchMeta.Execution exec = findOrDiagnose("settle", tid, r);
            assertEquals("COMPLETED", exec.status());
            assertEquals(0, r.exitCode());
            assertEquals(2, Db.count("SELECT COUNT(*) FROM settle_result WHERE batch_key = ?", batchKey));
        } finally {
            WireMockStubs.remove(stubId);
            Db.execute(Db.resource("sql/settle-teardown.sql"), J8.mapOf("BATCH_KEY", batchKey));
        }
    }

    static BatchMeta.Execution findOrDiagnose(String job, String tid, BatchLauncher.Result r) throws Exception {
        try {
            return BatchMeta.findExecutionByParam(job, "bbtg.tid", tid);
        } catch (AssertionError e) {
            if (r.exitCode() != 0) throw new AssertionError(e.getMessage() + " — DB override may not be effective (see forms-probe.json)", e);
            throw e;
        }
    }
}
```

### F2 실패 분류

| 상황 | 분류 |
|---|---|
| exit 1 + 상관 행 있음 + `STATUS=FAILED` | SUT 결함 |
| exit 1 + 상관 행 없음 | 환경(컨텍스트 로드·설정 주입·DB 접속) — `forms-probe.json` 확인 |
| exit 2, 또는 알 수 없는 Job 이름·XML 경로로 인한 exit 1(Spring Batch 5.1은 알 수 없는 Job에 exit 1을 낸다) | 환경(Job 이름·XML 경로) — exit 1 또는 2 모두 가능하다 |
| 시한 초과 | 시한 초과 |

## 4c: 1회 실행형 F9 (순수 Java `main`이 작업을 하고 끝남)

`inspect-batch --list`에서 `kind == "cron_main"`이고 `lifecycle == "terminating"`인 진입점(`form == "F9"`, `scheduler == "one_shot"`)은 이 절을 따른다. 루프·스케줄러 없이 `main`이 작업(DB 읽기·쓰기, HTTP 호출)을 하고 정상 반환하거나 `System.exit(n)`으로 끝난다. Spring Batch가 아니므로 `BATCH_` 메타 테이블이 없다 — 판정은 종료 코드 + 업무 테이블(테스트 스키마) + WireMock 요청 수다. 상주형(`lifecycle == "resident"`)은 `generate-scheduled-tests`의 4c 절을 따른다.

### 4c 사전 단계

1. `mvn -q -DskipTests package` → `prepare-test-env --path . --resolve-classpath` — F2와 같다(비 Boot `batch` 서비스, 샌드박스 `bbtg-sandbox`만). 1회 실행형은 Pre-Step 4(Spring Batch 메타 스키마 provisioning)를 하지 않는다. 업무 DDL은 `docker/init-db/*.sql`이고 테스트마다 만드는 스키마에 적용된다.
2. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --cron-main "com.example.os.ExportMain#export@0"` — 선택자는 `<main FQN>#<method>@<k>`. `generation: unsupported` 진입점(`config_source_dynamic: one_shot exit code not statically resolvable`, `jdbc_url_hardcoded:` 등)은 건너뛰고 사유를 보고한다.
3. **주입 실효 프로브**: F2와 같은 명령 `run-batch-job --probe-forms`가 1회 실행형도 프로브 스키마로 한 번 실행하고, 그 스키마에 쓰기 ≥ 1 또는 WireMock `/t/<probe-tid>/` 요청 ≥ 1을 확인한다(effects 종류에 맞는 쪽만 요구). 0이면 `override_unverified: one_shot overrides did not take effect`이고 그 진입점은 생성하지 않는다. `probe.verified == true`가 된 뒤 `inspect-batch --cron-main`을 다시 실행한다.
4. `plan-tests --entry-kind batch --batch-map <batch-map>` — 1회 실행형은 배치 모드에서만 계획한다(상주형을 배치 모드로 주면 exit 2). 케이스 id가 곧 메서드 이름이다.

| 케이스 id | 조건 | 기대(`expected`) 요점 |
|---|---|---|
| `oneShot_<m>` | 항상 | 종료 코드 `exit_code`(대개 0, `exit_code.mapping`) + 효과(행 수·값, WireMock 요청 수), `isolation = db_per_test` |
| `oneShotFailure_<m>` | 표식(읽기) 테이블이 있고 `exception_handling`이 `unknown`이 아님 | 표식 행 setup → 비0 종료 코드(가장 작은 `System.exit` 리터럴, 없으면 1) + 대상 테이블 불변(롤백, `target_unchanged`) + 외부 호출 0 |

### 4c 생성 규칙 (B0~B6 규칙, F2 규칙에 더한다)

- **O1 격리 = 테스트별 스키마(`db_per_test`)**: 1회 실행형은 tid를 전할 파라미터 채널이 없어 공유 DB + `bbtg.tid` 상관 대신 스키마로 격리한다. DB effects(읽기·쓰기)가 있으면 메서드마다 `try (TestSchema schema = TestSchema.create(tid))`(이름 `<test.schema.base>_<tid>`)를 열고 setup SQL을 `schema.db().executeFile("sql/<file_stem>-setup.sql", J8.mapOf(…))`로 **그 스키마**에 적용한다. DB effects가 없는 HTTP 전용 앱이면 스키마를 만들지 않고 `launchPlainMain`의 `schema` 인자에 `null`을 준다. 메서드 안에서 `drop()`/`close()`를 빠뜨리지 않는다(try-with-resources).
- **O2 실행**: `BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, "<file_stem>", schema, J8.mapOf(), Duration.ofMinutes(5));`. 두 번째 인자는 batch-map `file_stem`(진입점 구분), `J8.mapOf()`는 DB 아닌 `overrides[]` 키를 테스트가 정하는 값(기본 비어 있음 — DB URL·자격·WireMock base URL은 런처가 테스트 스키마·`/t/<tid>/`로 넣는다). 타임아웃은 **리터럴** `Duration.ofX(N)`이고 10분을 넘기지 않는다(check-test-code BB3이 `launch`와 함께 `launchPlainMain`도 검사한다). `--spring.*`·`-D` 인자를 테스트가 만들지 않는다.
- **O3 판정**: 종료 코드 `assertEquals(<exit_code>, r.exitCode())` + 업무 테이블 단언(`schema.db().count(…)` 결과 — 행 수·값) + WireMock 요청 수. `BATCH_` 메타 테이블·`BatchMeta`·`findExecutionByParam`을 쓰지 않는다(SUT에 없다). 종료 코드는 batch-map `exit_code.mapping`(`"0": "success"`, `"<n>": "System.exit(<n>)"`, `"1": "uncaught exception"`)이 정한다. 종료 코드만 단언하면 BB2 위반이다.
- **O4 HTTP effects**: WireMock 스텁을 `/t/${TID}/…`로 등록하고 `assertEquals(<n>, WireMockStubs.count("<method>", "/t/" + tid + "/<경로>"))`로 요청 수를 단언한다(`<method>`는 effects의 HTTP 메서드 — `POST`·`PUT` 등. HTTP 전용 앱은 이것이 BB2 근거다). `WireMockStubs.verifyCount(<n>, path)`와 인자 하나짜리 `count(path)`는 **GET 요청만** 센다 — GET 효과에만 쓴다. `finally`에서 `WireMockStubs.remove(stubId)`.
- **O5 락**: 클래스에 `@ResourceLock(value = "batch:global", mode = READ)`. 테스트별 스키마와 `url_prefix` 격리라 테이블 락·`batch:global` READ_WRITE는 요구되지 않는다(BB4).
- **O6 기본 스키마 불변**: 실행 전후 `Db.count(…)`(기본 스키마) 행 수가 같음을 단언하고 메시지에 `override not effective`를 넣는다(F2-5 진단과 같은 취지).
- **O7 실패 케이스**: `oneShotFailure_`는 표식 행 setup → 비0 종료 코드(`expected.exit_code`) → 대상 테이블 행 수가 setup 그대로(`expected.target_unchanged`) → 외부 호출 0(`verifyCount(0, …)` 대신 `assertEquals(0, WireMockStubs.count("<method>", …))`로 0 단언). 오류 기록 테이블(`expected.error_table`)이 있으면 그 행도 확인한다. 이 케이스는 효과를 기다리지 않는다(`await_effect` 없음). 실패 쪽 테스트는 green이 정상이다.
- **O8 SQL 플레이스홀더**: F2-7과 같다(`${KEY}`는 `?` 바인딩).

### 4c 지원 클래스

`BatchLauncher.launch`는 비 Boot(F2) 실행의 JobRepository 생성 구간을 JVM 안 잠금(메타 게이트)으로 직렬화한다(MySQL SERIALIZABLE `createJobInstance` 교착 회피, `run-batch-job` SKILL 참고). 잠금은 테스트 JVM 안에서만 유효하므로 surefire `forkCount`를 1보다 크게 두거나 같은 DB로 실행기를 동시에 돌리면 보호되지 않는다. 생성 테스트는 이 게이트를 직접 다루지 않는다.

`BatchLauncher`는 `TestSchema`를 참조하므로 1회 실행형이 없는 프로젝트도 컴파일에 필요하다. 템플릿 위치:

| 출처 | 파일 |
|---|---|
| `skills/generate-batch-tests/templates/` | `BatchLauncher.java`, `BatchMeta.java`, `Db.java` |
| `skills/common_lib/java_templates/` | `TestSchema.java`, `SchemaDb.java`, `J8.java`, `J8Http.java` |
| `skills/generate-scheduled-tests/templates/` (HTTP effects가 있을 때, 기존 `WireMockStubs`가 없으면) | `WireMockStubs.java` |

모두 첫 줄 `package ${PACKAGE};`만 치환해 테스트 소스 루트에 복사한다(이미 있으면 재사용). 4c 이전 사본은 비밀번호 env 폴백이 없어 실행기가 exit 3으로 거부하므로 다시 복사한다. 템플릿 2행의 `// bbtg-support-version: 4d` 는 지우지 않는다 — 이 표식이 없는 사본(4d 이전, Java 17 전용)도 실행기가 exit 3으로 거부한다.

### 4c 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ExportMainExportBatchBlackBoxTest {
    private static final String ENTRY = "export-main-export";                                   // batch-map file_stem

    @Test
    void oneShot_export() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM export_result");
        String stubId = WireMockStubs.register(Db.resource("wiremock/export-partner-ok.json").replace("${TID}", tid));
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/export-main-export-setup.sql", J8.mapOf("TID", tid));
            BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, ENTRY, schema, J8.mapOf(), Duration.ofMinutes(5));
            assertEquals(0, r.exitCode(), "exit_code.mapping: 0 = success");
            assertEquals(2, schema.db().count("SELECT COUNT(*) FROM export_result"), "내보낸 행 수");
            assertEquals(1, WireMockStubs.count("POST", "/t/" + tid + "/partner/notify"), "외부 호출 1");   // HTTP effects (POST — verifyCount 는 GET 전용)
        } finally {
            WireMockStubs.remove(stubId);
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM export_result"), "override not effective: 기본 스키마 행 수 변화");
    }

    @Test
    void oneShotFailure_export() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/export-main-export-setup.sql", J8.mapOf("TID", tid));
            schema.db().execute("INSERT INTO export_marker (id) VALUES (1)");                  // expected.marker_table 표식
            long before = schema.db().count("SELECT COUNT(*) FROM export_result");
            BatchLauncher.Result r = BatchLauncher.launchPlainMain(tid, ENTRY, schema, J8.mapOf(), Duration.ofMinutes(5));
            assertEquals(2, r.exitCode(), "exit_code: System.exit(2)");
            assertEquals(before, schema.db().count("SELECT COUNT(*) FROM export_result"), "대상 불변(롤백)");
            assertEquals(0, WireMockStubs.count("POST", "/t/" + tid + "/partner/notify"), "외부 호출 0");
        }
    }
}
```

### 4c 실패 분류

| 메시지 | 분류 |
|---|---|
| `one-shot timeout after <t>: …` | 시한 초과 — 컨테이너를 강제 제거했다(`markLeak` 경로). 시한과 앱 실행 시간 확인 |
| 종료 코드 ≠ 기대, 로그에 앱 예외 | SUT 결함 (실패 시나리오 테스트가 아닌데 종료 코드가 어긋났을 때) |
| 종료 코드 ≠ 0 + 스키마·외부 호출 변화 없음 + DB 접속 오류 | 환경 — 주입 실효(`override_unverified:`)와 `--probe-forms` 확인 |
| `override not effective: 기본 스키마 행 수 변화` | 환경 |
<!-- forms:end -->
