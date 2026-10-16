# 배치(Spring Batch · 단발 실행형) 블랙박스 테스트 지원 설계

- 상태: **설계 승인 대기** (brainstorming 대화에서 아키텍처·컴포넌트·병렬 격리·데이터 흐름·에러 처리·테스트 전략 섹션별 승인 완료, 2026-10-16)
- 대상 저장소: bbtg (Black-Box Test Generator, Claude Code 플러그인) v1.1.6 기준
- 범위: **1차 — Spring Batch Job + 단발 실행형(CommandLineRunner / ApplicationRunner / Spring Cloud Task)**. `@Scheduled`/Quartz(2차), JobRunr/db-scheduler·메시지 수신 트리거형(3차)은 후속 사이클.
- 관련 스킬: 신설 `inspect-batch` · `run-batch-job` · `generate-batch-tests`, 확장 `dependency-map` · `plan-tests`(`collect-key-params` 포함) · `check-test-code` · `prepare-test-env` · `scan-test-assets`(질의 인자 1개), 공통 `common_lib/entry_point.py`
- 검토: 3-벤더 design-doc 리뷰(Claude Sonnet / Gemini / GPT) 1라운드 예정 — 반영·기각 내역은 13절에 기록

---

## 1. 배경과 문제 정의

bbtg v1.1.6은 **HTTP Controller 핸들러**만 테스트 대상으로 삼는다. 저장소 전체(스킬 21개, 공통 라이브러리 약 37k 줄)에서 Spring Batch, Quartz, `@Scheduled`, `CommandLineRunner`, Job/Step/Tasklet을 식별·계획·실행하는 로직은 0건이다. 파이프라인의 네 지점이 HTTP를 전제로 고정돼 있다.

| 지점 | 현재 전제 | 배치에서 깨지는 이유 |
|---|---|---|
| 진입점 식별 (`dependency-map`, `plan-tests`) | Controller 파일의 `@GetMapping` 류 어노테이션에서 핸들러를 찾는다 | Job/Step/Tasklet/Reader·Processor·Writer/Runner에는 매핑 어노테이션이 없다 |
| 입력 모델 (`collect-key-params`, `mutate-red-params`) | 요청 파라미터(`@RequestParam`, `request.getParameter`, DTO)를 taint 소스로 본다 | 배치 입력은 JobParameters, 프로그램 인자, 입력 테이블 상태, 프로퍼티다 |
| 실행·관측 (`server-coverage`, `run-tests`) | 상주 app 컨테이너 기동 → RestAssured 호출 → 컨테이너 stop 시 JaCoCo exec 덤프 | 배치는 실행 1회 = 프로세스 1회. 종료 시점에 exec가 쏟아지고 "응답"이 없다 |
| 정적 검증 (`check-test-code`) | RestAssured 사용을 전제로 HTTP 마커를 본다 | 배치 테스트는 HTTP를 호출하지 않는다 |

따라서 "Controller가 아닌 배치에 대해 블랙박스 테스트를 생성해 달라"는 요청에 bbtg는 아무 산출물도 낼 수 없다.

### 1.1 배치 형태 조사 결과

Java/Spring 프로젝트에서 실제로 쓰이는 배치 진입 형태를 **트리거 방법**과 **관측 가능한 결과**로 묶어 7종으로 정리했다. 이번 범위는 ①②⑥이다.

| # | 형태 | 코드상 식별 근거 | 블랙박스 트리거 | 관측 결과 | 범위 |
|---|---|---|---|---|---|
| ① | Spring Batch Job (5.x / 6.x) | `@Bean Job`, `JobBuilder`, `StepBuilder`, `Tasklet`, `ItemReader/Processor/Writer` | 별도 프로세스로 jar 실행 + `--spring.batch.job.name=` + JobParameters | `BATCH_JOB_EXECUTION` 메타테이블, 업무 DB, exit code | **1차** |
| ② | 단발 실행형 | `CommandLineRunner`, `ApplicationRunner`, Spring Cloud Task `@EnableTask` | jar 실행 + args/env, 종료까지 대기 | exit code, 업무 DB, 출력 파일 | **1차** |
| ③ | 인프로세스 스케줄러 | `@Scheduled`, `@EnableScheduling`, ShedLock | cron 프로퍼티를 즉시 발화 값으로 오버라이드 | 업무 DB, 메시지 발행 | 2차 |
| ④ | Quartz (2.5.x, Jakarta) | `QuartzJobBean`, `JobDetail`/`Trigger` Bean | JDBC JobStore의 `QRTZ_TRIGGERS` 조정 또는 cron 오버라이드 | `QRTZ_FIRED_TRIGGERS`, 업무 DB | 2차 |
| ⑤ | DB 기반 분산 스케줄러 | JobRunr, db-scheduler | 스케줄 테이블에 즉시 실행 레코드 삽입 | 스케줄러 메타테이블, 업무 DB | 3차 |
| ⑥ | 외부 오케스트레이터 호출형 | K8s CronJob / Jenkins / Airflow가 jar를 실행 | ②와 동일(프로세스) | exit code, 업무 DB | **1차** (②에 포함) |
| ⑦ | 메시지 수신 트리거형 | `@KafkaListener`, `@RabbitListener`, `@SqsListener` | 브로커에 메시지 발행 후 처리 완료 대기 | 업무 DB, 응답 토픽 | 3차 |

조사에서 확인한 설계 근거 두 가지:

- **Spring Batch 6**은 `JobOperator`가 `JobLauncher`를 흡수하고(`JobLauncher`는 6.2 제거 예정) `CommandLineJobOperator`가 새 커맨드라인 진입점이다. JobParameters의 메타테이블 저장 형식도 바뀌었다. 블랙박스 관점에서는 "프로세스 실행 + 프로퍼티"라는 트리거가 5.x와 같으므로 영향은 **메타테이블 단언 범위**(§4.3)에만 미친다.
- **Spring Cloud Task 문서**는 기본 설정에서 Spring Batch Job이 FAILED로 끝나도 **프로세스 exit code가 0**이라고 명시한다. 따라서 배치 블랙박스 테스트는 exit code를 단독 판정 근거로 쓸 수 없다(§4.3, §8).

### 1.2 사용자 결정 사항 (brainstorming에서 확정)

1. **트리거 허용 범위**: 프로세스 실행(args/env) + 프로퍼티 오버라이드만. SUT 소스에 테스트 전용 트리거 코드를 주입하지 않으며, SUT가 이미 노출한 운영 트리거 엔드포인트도 이번 범위에서는 쓰지 않는다.
2. **범위**: 1차 = ①②⑥.
3. **접근**: 진입점 추상화 + 기존 스킬 최소 확장 + 배치 전용 오케스트레이션 지시서(§2.1 접근 C).
4. **병렬 실행**: 배치 테스트도 `@Execution(CONCURRENT)` 병렬 실행을 지원해야 한다. 격리 가능 여부는 Job별로 정적 판정한다(§5).

---

## 2. 목표 / 비목표

### 2.1 목표

- G1. 사용자가 Spring Batch Job 설정 클래스(또는 Runner 구현 클래스)를 지정하면 `/bbtg:create`가 HTTP와 동일한 산출물 세트(테스트 코드 · setup/teardown SQL · WireMock 스텁 · 환경 파일)를 생성한다.
- G2. 생성된 테스트는 bbtg Core Principle(내부 클래스 import 금지, 내부 모킹 금지, 실 DB, JDBC 직접 검증, 이식성, 구체적 단언)을 그대로 지킨다. 인프로세스 실행(`JobLauncherTestUtils`, `@SpringBatchTest`, `JobOperator` 직접 호출)은 화이트박스이므로 금지한다.
- G3. 커버리지 70% 게이트와 뮤테이션 충분성 게이트가 배치에도 동일하게 작동한다.
- G4. 배치 테스트는 병렬 실행이 가능하며, 격리 불가 Job은 **정적 판정 근거와 함께** 직렬화된다.
- G5. 기존 HTTP 파이프라인의 회귀 0건 — fixture 23케이스·selftest 13스위트가 그대로 green.

### 2.2 비목표

- `@Scheduled`/Quartz/JobRunr/db-scheduler/메시지 수신 트리거형 지원(2·3차).
- SUT 코드 변경(테스트 전용 트리거 주입), 운영 트리거 엔드포인트 호출.
- `inspect-auth`(배치에 인증 인터셉터 없음), `mutate-red-params`(HTTP 레벨 변조 전용), 부하 테스트 3종의 배치 확장.
- Spring Batch 6 + Spring Boot 4 **실행 fixture**. 6.x API의 정적 탐지는 selftest로 고정하고, 실행 fixture는 CI JDK·의존성 상향을 수반하므로 후속으로 명시한다(§9.1).
- 접근 A(배치 전용 파이프라인 완전 신설)·B(기존 스킬 전부에 `--target-kind` 스위치)는 기각했다. A는 서비스 트리 추적 로직(수천 줄)을 복제하고, B는 HTTP 전제가 박힌 스킬 8개를 동시에 개편해 회귀 위험이 가장 크다.

---

## 3. 아키텍처

### 3.1 진입점(EntryPoint) 추상화

`skills/common_lib/entry_point.py`를 신설한다. 세 종류의 진입점을 하나의 데이터 모델로 표현하고, 각 진입점이 "분석을 시작할 메서드 집합"을 제공한다. `dependency-map`의 서비스 트리 추적·`find-external-calls`·`derive-test-data`는 **시작 메서드만 받으면 동작**하므로 이 모델만으로 재사용된다.

| kind | 식별 근거 | 시작 메서드 | 입력 축 | 트리거 |
|---|---|---|---|---|
| `http` | `@XxxMapping` 핸들러 (기존) | 핸들러 메서드 | 요청 파라미터 | RestAssured (기존, 변경 없음) |
| `batch_job` | `@Bean` 메서드가 `JobBuilder("name", …)` 또는 `new JobBuilder(...)`로 Job을 만든다 | 각 Step의 `Tasklet.execute`, `ItemReader.read`, `ItemProcessor.process`, `ItemWriter.write`(+ 람다 본문) | JobParameters, 입력 테이블 상태, 프로퍼티 | `docker compose run --rm batch --spring.batch.job.name=<name> k=v …` |
| `runner` | `CommandLineRunner`/`ApplicationRunner` 구현 클래스, `@EnableTask` | `run(String... args)` / `run(ApplicationArguments)` | 프로그램 args, 입력 테이블 상태, 프로퍼티 | `docker compose run --rm batch <args>` |

```python
@dataclass
class EntryPoint:
    kind: str                 # "http" | "batch_job" | "runner"
    name: str                 # "POST /order/create" | "settlementJob" | "PurgeRunner"
    source_file: Path
    start_methods: list[tuple[str, str]]   # [(class_fqn, method_name), ...]
    inputs: list[InputAxis]   # 아래 참조
    extra: dict               # kind별 메타 (steps, chunk_size, args_parsing 등)

@dataclass
class InputAxis:
    axis: str        # "job_parameter" | "program_arg" | "input_table" | "property"
    name: str        # "partnerId" | "args[0]" / "--mode" | "ORDERS.status" | "settlement.rate-url"
    java_type: str   # 추정 타입 (String/Long/LocalDate …), 미확인 시 ""
    evidence: str    # "#{jobParameters['partnerId']} @ SettlementJobConfig:42"
```

기존 HTTP 경로는 `EntryPoint(kind="http")`로 **감싸기만** 하고 내부 로직은 바꾸지 않는다. G5의 회귀 0건을 지키기 위해 HTTP 경로의 코드 변경은 어댑터 1곳(`dependency-map` main의 진입점 선택)으로 한정한다.

### 3.2 실행 모델 — 실행 1회 = 프로세스 1회

HTTP는 "app 컨테이너 상주 → 호출 → `docker compose stop app` 시 exec 덤프"였다. 배치는 반대다.

- `docker-compose.yml`에 **`batch` 서비스를 `profiles: [batch]`로 추가**한다. `docker compose up -d`에서는 기동되지 않고, 시나리오마다 `docker compose run --rm batch <args>`로 실행된다. 이미지는 app과 동일한 Dockerfile(동일 jar)을 쓰되 `ENTRYPOINT`가 `java $JAVA_TOOL_OPTIONS -jar app.jar`로 args를 그대로 전달한다. DB·WireMock은 기존처럼 상주 서비스다.
- JaCoCo agent는 `JAVA_TOOL_OPTIONS`로 주입하되 **실행별 파일** `destfile=/jacoco-output/batch-<tid>.exec,append=false`를 쓴다(§5.4). JVM 정상 종료 시 자동 덤프되므로 stop 단계가 없다.
- OTEL Java Agent는 **부착하지 않는다**. incoming HTTP가 없어 baggage를 헤더로 주입할 수 없고, 프로세스 env로 baggage를 심는 기능은 OTEL agent에 없다. WireMock 격리는 §5.2의 URL 프리픽스가 대신한다.
- app 서비스가 같은 compose 파일에 있어도 배치 테스트는 app을 요구하지 않는다. HTTP와 배치가 같은 프로젝트에 공존하면 `run-tests`(HTTP)와 `run-batch-job`(배치)이 각각 자기 서비스만 다룬다.

### 3.3 관측 가능한 결과 (블랙박스 단언 대상)

| # | 관측 대상 | 수단 | 비고 |
|---|---|---|---|
| O1 | 프로세스 exit code | `BatchLauncher.launch()` 반환값 | **단독 판정 금지**(Boot 기본 동작은 Job FAILED여도 0). O2와 함께 단언 |
| O2 | Spring Batch 메타테이블 | JDBC 직접 조회: `BATCH_JOB_INSTANCE` ⨝ `BATCH_JOB_EXECUTION`(STATUS, EXIT_CODE, EXIT_MESSAGE) ⨝ `BATCH_STEP_EXECUTION`(READ_COUNT, WRITE_COUNT, FILTER_COUNT, READ_SKIP_COUNT, PROCESS_SKIP_COUNT, WRITE_SKIP_COUNT, COMMIT_COUNT, ROLLBACK_COUNT) | 자기 실행 식별은 §5.3. `BATCH_JOB_EXECUTION_PARAMS`는 5.x↔6.x 형식 차이로 **단언 대상 제외** |
| O3 | 업무 테이블 상태 | JDBC 직접 조회 (기존 규칙) | setup SQL 삽입값과 `equalTo` 1:1 비교 |
| O4 | 외부 HTTP 호출 | WireMock 스텁 + `verify(count, …)` | §5.2 프리픽스 매칭 |
| O5 | 출력 파일 | compose 볼륨(`./batch-output:/batch-output`)에 쓰인 파일을 테스트가 읽어 단언 | Writer가 `FlatFileItemWriter` 등 파일 출력인 경우. 경로는 프로퍼티 오버라이드로 볼륨 안으로 고정 |
| O6 | stdout/stderr 로그 | `BatchLauncher`가 캡처한 문자열 | 보조 수단. 로그 문구를 계약으로 굳히지 않도록 **에러 메시지 단언 금지**, 마커 존재 여부만 허용 |

Runner 형태는 O2가 없으므로 O1 + O3(+O4·O5)로 단언한다. Runner는 `ExitCodeGenerator`가 없으면 exit code가 항상 0이므로, `inspect-batch`가 `ExitCodeGenerator`/`SpringApplication.exit` 사용 여부를 산출물에 기록해 Error Path 기대값(0 vs 비0)을 LLM이 추측하지 않게 한다.

---

## 4. 컴포넌트 설계

### 4.1 신설 — `skills/inspect-batch/`

**역할**: 프로젝트의 배치 진입점을 열거하고 Job별 구조를 압축 산출한다(소스 수천 줄 → 수백 줄, 기존 스킬 설계 원칙과 동일).

**Usage**
```bash
# 프로젝트 전체 열거
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list
# 단일 Job/Runner 상세
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --runner com.example.PurgeRunner
```

**탐지 항목**
- Job: Bean 이름(`@Bean("x")` 또는 메서드명), `JobBuilder("name")` 리터럴 이름(둘이 다르면 **리터럴 우선**, 둘 다 기록), Step 순서(`start().next()`, `flow`, `split` 분기 포함 — `split`은 `parallel_hint`), 각 Step의 종류(tasklet / chunk), chunk 크기, Reader/Processor/Writer Bean의 구현 클래스 FQN과 시작 메서드.
- Reader: `JdbcCursorItemReader`/`JdbcPagingItemReader`/`JpaPagingItemReader`/MyBatis `MyBatisCursorItemReader` 등의 SQL/JPQL/queryId → **입력 테이블·WHERE 컬럼** 추출(`dependency-map`의 `extract_tables_from_sql` 재사용). 파일 Reader(`FlatFileItemReader`)는 `resource` 프로퍼티를 입력 축 `property`로 기록.
- Writer: 대상 테이블(SQL/JPA/MyBatis) 또는 파일 경로.
- JobParameters 참조: `@Value("#{jobParameters['x']}")`, `jobParameters.getString("x")`, `chunkContext.getStepContext().getJobParameters().get("x")`, `@StepScope`/`@JobScope` 여부.
- 프로퍼티 참조: `@Value("${…}")`, `@ConfigurationProperties` 필드 중 Step 코드가 읽는 키.
- Skip/Retry 정책: `faultTolerant().skip(X.class).skipLimit(n)`, `retry(...)`, `noRollback(...)` → **Skip Path** 케이스 근거.
- Runner: `run()` 본문의 `args[i]`, `ApplicationArguments.getOptionValues("k")`/`containsOption("k")`/`getNonOptionArgs()` 파싱, `ExitCodeGenerator`/`SpringApplication.exit`/`System.exit` 사용 여부.
- 버전: 빌드 파일에서 `spring-batch-core` 버전(5.x/6.x), `spring.batch.job.name`/`spring.batch.job.enabled`/`spring.batch.jdbc.initialize-schema` 설정값.
- **parallel_safety 판정**(§5.1).

**산출물**: `.bbtg/artifacts/batch-map/{JobName}.md` + `{JobName}.json`(stdout과 동일). `--list`는 `batch-map/index.json`.

**JSON 스키마(요지)**
```json
{
  "kind": "batch_job",
  "name": "settlementJob",
  "bean_method": "settlementJob",
  "source_file": "src/main/java/com/example/settle/batch/SettlementJobConfig.java",
  "spring_batch_version": "5.1.2",
  "launch": {
    "property": "spring.batch.job.name",
    "required_parameters": [{"name": "partnerId", "java_type": "String", "identifying": true}],
    "schema_init": "always"
  },
  "steps": [
    {"name": "settleStep", "type": "chunk", "chunk_size": 100,
     "reader": {"class": "JdbcCursorItemReader", "sql": "SELECT … FROM ORDERS WHERE partner_id = ? AND status = 'PAID'",
                "input_tables": [{"name": "ORDERS", "where_columns": ["partner_id", "status"]}],
                "where_bound_to": {"partner_id": "jobParameters['partnerId']"}},
     "processor": {"class": "com.example.settle.batch.SettlementProcessor", "start_method": "process"},
     "writer": {"class": "JdbcBatchItemWriter", "output_tables": ["SETTLEMENT"]},
     "fault_tolerance": {"skip": ["com.example.settle.RateUnavailableException"], "skip_limit": 10}}
  ],
  "input_axes": [
    {"axis": "job_parameter", "name": "partnerId", "java_type": "String", "evidence": "SettlementJobConfig.java:58 #{jobParameters['partnerId']}"},
    {"axis": "input_table", "name": "ORDERS.status", "evidence": "reader sql WHERE status = 'PAID'"},
    {"axis": "property", "name": "settlement.rate-url", "evidence": "RateClient.java:21 @Value(\"${settlement.rate-url}\")"}
  ],
  "parallel_safety": {
    "verdict": "partitioned",
    "partition_keys": ["partnerId"],
    "reasons": ["reader WHERE partner_id is bound to jobParameters['partnerId']"],
    "shared_tables": [],
    "external_isolation": "url_prefix"
  },
  "exit_code": {"generator": "none", "note": "Boot 기본: Job FAILED 여도 exit 0"}
}
```

**selftest**: Spring Batch 5.x·6.x API 스니펫(`JobBuilder`/`StepBuilder`, `JobBuilderFactory` 구 API는 4.x — 경고만), `@StepScope` 파라미터 파싱, 람다 Tasklet, Reader SQL → WHERE 컬럼, `split` 플로우, Runner args 파싱, parallel_safety 3가지 판정, `ExitCodeGenerator` 탐지.

### 4.2 신설 — `skills/run-batch-job/`

**역할**: 배치 실행기. `server-coverage`의 "환경 기동 → 테스트 실행 → exec 수집 → 리포트 → 판정" 루프를 배치 모델로 제공한다. JaCoCo jar 탐색·리포트 생성·테스트 커맨드 조립·`parse_test_counts`는 `server-coverage/cli.py`의 함수를 **import해 재사용**한다(복제 금지).

**Usage**
```bash
# 커버리지 루프 (run-tests Phase 1 상당): 인프라 기동 → JUnit 실행(테스트가 BatchLauncher로 배치를 N회 실행) → exec 머지 → 리포트
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <compose-project> \
  --test-classes "SettlementJobBatchBlackBoxTest" --test-task <BLACKBOX_TASK> \
  --base-package com.example.settle \
  --db-url "jdbc:mysql://localhost:13306/DEMO" --db-user demo --db-password demo1234 \
  --wiremock-url http://localhost:9090 --batch-parallelism 2

# 단일 실행 (진단·수동 재현용)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml \
  --launch -- --spring.batch.job.name=settlementJob partnerId=P001 bbtg.tid=T000001
```

**동작(커버리지 모드)**
1. `docker compose up -d` (DB·WireMock 등 인프라만. `batch` 프로파일은 기동 안 함) + `docker compose build batch`.
2. `docker/jacoco-output/batch-*.exec` 삭제(이전 실행 잔재 제거).
3. 테스트 JVM에 시스템 프로퍼티 전달: `test.batch.launch-cmd`(기본 `docker compose -f <file> -p <name> run --rm batch`), `test.batch.jacoco-opts`(`-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec,append=false,includes=<pkg>.*` — `${TID}`는 `BatchLauncher`가 치환), `test.db.*`, `test.wiremock.url`, `test.batch.parallelism`, `test.run.id`.
4. JUnit 실행(`build_test_command` 재사용). 실행 건수 0이면 실패(공허한 green 방지, 기존 규칙).
5. `jacoco merge docker/jacoco-output/batch-*.exec --destfile target/server/server-coverage.exec` 후 `generate_report` 재사용. 머지 대상 0개면 "배치가 한 번도 실행되지 않음"으로 실패.
6. 잔존 검사: `docker ps -a --filter label=bbtg.run=<RUN_ID>` 결과가 비어야 한다. 잔존이 있으면 정리 후 **경고가 아니라 실패**로 보고(테스트 자원 정리 지침의 누수 게이트).

**산출물**: `.bbtg/artifacts/batch-runs/{RUN_ID}/{tid}.json`(args, exit code, 실행 시간, stdout 마지막 200줄, exec 파일 크기), `.bbtg/artifacts/coverage/`(기존 포맷).

**selftest**: Docker 없이 로컬 `java -cp` 더미 main으로 (a) 실행별 exec 생성·머지, (b) exit code 수집, (c) 타임아웃 kill, (d) 잔존 검사 로직(가짜 `docker ps` 출력 주입)을 검증. JDK 없으면 skip.

### 4.3 신설 — `skills/generate-batch-tests/SKILL.md`

**역할**: 배치용 LLM 오케스트레이션 지시서. `generate-tests/SKILL.md`에서 HTTP 전용 절차(RestAssured, 인증 인터셉터 체인, OTEL baggage 격리, `mutate-red-params`, API 스펙 교차 검증)를 빼고 배치 고유 규칙을 넣는다. 공통 규칙(Core Principle, `.bbtg/references/` DDL 활용, Step 0.5 기존 자산 스캔, Step 4 유의미성 규칙, Step 5 정적 검증)은 **중복 서술하지 않고 `generate-tests/SKILL.md`의 해당 절을 참조**한다.

**파이프라인**

| Step | 실행 | 비고 |
|---|---|---|
| Pre-Step | `prepare-test-env` → `docker/` 생성 | `batch` 섹션(§4.7)대로 compose에 `batch` 서비스·볼륨 추가. Spring Batch 스키마 DDL 처리 |
| B0 | `inspect-batch --job <name>` | Fast Path: `batch-map/{Job}.json` 있으면 재사용 |
| B0.5 | `scan-test-assets --path . --entry "batch settlementJob"` | 기존 배치 테스트 중복·규약(`@Tag`, 접미사) 확인. `--endpoint` 대신 `--entry` 인자(§4.8) |
| B1 | `inspect-stack` | 기존 |
| B2 | `plan-tests --entry-kind batch --batch-map <json>` | Happy / Invalid Input / Error / **Skip Path** 케이스 |
| B3 | `dependency-map --entry-kind batch --batch-map <json>` ∥ `find-external-calls --file <Processor/Writer> --method <m> --include-di-analysis` ∥ `derive-test-data` | 병렬 가능. `find-external-calls`의 `url_properties`가 §5.2 프리픽스 대상 |
| B4 | 테스트 코드 생성 | `{JobNamePascal}BatchBlackBoxTest.java`, `BatchLauncher.java`(프로젝트당 1회), `sql/{job-kebab}-{setup,teardown}.sql`, `wiremock/{job-kebab}-{external}-{scenario}.json` |
| B5 | `check-test-code --profile batch` | §4.6 |
| B6 | `run-batch-job` 커버리지 루프 → `assess-coverage --dependency-map` → `assess-mutation` | `run-tests/SKILL.md`의 Phase 2~4를 참조하되 Phase 1만 `run-batch-job`으로 대체 |

**배치 고유 생성 규칙(B4)**
1. **exit code 단독 단언 금지.** 모든 케이스가 O2(메타테이블 STATUS) 또는 Runner는 O3(업무 테이블)를 함께 단언한다.
2. **자기 실행 식별**: 모든 실행에 identifying JobParameter `bbtg.tid=<tid>`를 추가하고, 메타 조회는 `BATCH_JOB_INSTANCE.JOB_KEY`가 아니라 **실행 시작 시각 ≥ 테스트 시작 시각 AND JOB_NAME = X** 로 후보를 좁힌 뒤 `BATCH_JOB_EXECUTION_PARAMS`에서 `bbtg.tid` 값을 **5.x·6.x 양쪽 컬럼 형식으로 매칭**하는 헬퍼(`BatchMeta.findExecutionByTid`)를 생성한다. 이 헬퍼만 PARAMS 테이블을 읽고, 단언은 `BATCH_JOB_EXECUTION`/`BATCH_STEP_EXECUTION`만 대상으로 한다.
3. **병렬 어노테이션**은 `batch-map.parallel_safety.verdict`를 따른다(§5.1 표).
4. **URL 프리픽스**: `url_properties`의 각 키를 `--<key>=http://wiremock:8080/t/<tid>` 로 실행 args에 추가하고, 스텁은 `urlPathPattern: "/t/<tid>/…"`. WireMock 스텁 JSON은 `${TID}` 플레이스홀더 치환(기존 관행).
5. **Skip Path**: `fault_tolerance.skip`에 해당하는 예외를 유발하는 입력 1건을 섞은 데이터로 실행 → `STATUS=COMPLETED` AND `PROCESS_SKIP_COUNT(또는 READ/WRITE)=1` AND 나머지 행 처리 확인. skip 한도 초과 케이스는 `STATUS=FAILED`.
6. **재실행/재시작 금지 케이스**: 같은 identifying 파라미터로 재실행하면 `JobInstanceAlreadyCompleteException`이 나는 것은 Spring Batch 계약이므로 테스트하지 않는다(프레임워크 동작을 계약으로 굳히지 않음).
7. **타임아웃 필수**: `BatchLauncher.launch(args, Duration)`. 미지정 금지(B5가 검사).
8. **Runner Error Path**: `exit_code.generator == "none"`이면 비0 exit code를 기대하지 않고 O3로만 실패를 판정한다. LLM이 추측하지 않게 산출물 값을 그대로 쓴다.

**`BatchLauncher` 지원 클래스(테스트 소스에 생성, 내부 클래스 import 없음)**
```java
final class BatchLauncher {
    record Result(int exitCode, String stdout, String stderr, Duration elapsed) {}
    static Result launch(String tid, List<String> args, Duration timeout) throws IOException, InterruptedException {
        String launchCmd = System.getProperty("test.batch.launch-cmd", "docker compose -f docker/docker-compose.yml run --rm batch");
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        List<String> cmd = new ArrayList<>(Arrays.asList(launchCmd.split("\\s+")));
        // docker compose run 은 '-e' 로 컨테이너 env, '--label' 로 잔존 검사 라벨을 준다
        int runIdx = cmd.indexOf("run");
        cmd.addAll(runIdx + 1, List.of("-e", "JAVA_TOOL_OPTIONS=" + jacoco, "--label", "bbtg.run=" + System.getProperty("test.run.id", "local")));
        cmd.addAll(args);
        Process p = new ProcessBuilder(cmd).redirectErrorStream(false).start();
        // stdout/stderr 를 별도 스레드로 드레인 (파이프 버퍼 교착 방지)
        ...
        if (!p.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS)) { p.destroyForcibly(); throw new AssertionError("batch timeout: " + args); }
        return new Result(p.exitValue(), out, err, elapsed);
    }
}
```
로컬(비 Docker) 실행은 `-Dtest.batch.launch-cmd="java -jar target/app.jar"`로 바꾸면 되며, 이때 `JAVA_TOOL_OPTIONS`는 `-e`가 아니라 환경변수로 넘기도록 `launch-cmd`가 `docker`로 시작하지 않으면 `ProcessBuilder.environment()`에 설정한다.

### 4.4 확장 — `dependency-map --entry-kind batch|runner --batch-map <json>`

- `--entry-kind` 기본값 `http`(현재 동작과 완전 동일). `batch`/`runner`면 `--file`/`--method` 대신 `--batch-map` JSON의 `steps[].{reader,processor,writer}` 또는 `runner.start_method`를 시작 메서드 집합으로 쓴다.
- 산출물 헤더에 Job/Step 구조 요약을 넣고, 본문은 기존 포맷(`[DI] Class.method`, 테이블 요약)을 그대로 쓴다 → `assess-coverage --dependency-map`이 **무변경**으로 파싱한다.
- 인터셉터 탐지(`detect_interceptor_coverage`)는 `http`에서만 호출한다.
- 산출물 파일명: `dependency-map/{JobName}.md`(Step 단위 분할은 하지 않는다 — 커버리지 판정이 Job 단위이므로).

### 4.5 확장 — `plan-tests --entry-kind batch --batch-map <json>` (+ `collect-key-params`)

- taint 소스 추가: `#{jobParameters['x']}`·`@Value` 주입 필드, `jobParameters.getString/Long/Date("x")`, `args[i]`, `ApplicationArguments.getOptionValues("k")`. 각 소스는 `InputAxis`로 정규화되어 기존 RED/YELLOW/WHITE 분류기에 들어간다.
- 입력 테이블 축: Reader WHERE 컬럼은 **DB_WHERE**로, Processor 분기에 쓰이는 엔티티 필드는 **BRANCH_CONDITION**으로 분류한다. 이 축의 "Invalid Input"은 요청이 아니라 setup SQL의 데이터 값으로 주입된다(`via_internal_transform`과 같은 처리).
- 케이스 접두사: Happy Path / Invalid Input / Error Path + **Skip Path**(신규, `fault_tolerance` 근거). `summary`에 `Skip Path` 키 추가.
- 기대값 필드: HTTP의 상태코드 대신 `expected.job_status`(COMPLETED/FAILED), `expected.step_counts`(read/write/skip 중 결정 가능한 것만), `expected.exit_code`(Runner에 `generator != none`일 때만).
- Bean Validation 반영은 JobParameters에 해당 없음 → `--entry-kind batch`에서는 DTO 제약 단계를 건너뛰고 그 사실을 cross-check warnings에 적는다.
- `--http-method` 자동 감지는 `http`에서만 수행한다.

### 4.6 확장 — `check-test-code --profile batch`

기본 프로파일 `http`는 현재 규칙 그대로. `batch` 프로파일은 다음을 추가·대체한다.

| 규칙 | 내용 | 종류 |
|---|---|---|
| BB1 | `org.springframework.batch.test.*`, `@SpringBatchTest`, `JobLauncherTestUtils`, `JobLauncher`, `JobOperator`, `JobRepository` import 금지 (인프로세스 실행 = 화이트박스) | 위반 |
| BB2 | 테스트 메서드가 `exitCode()`만 단언하고 `BATCH_JOB_EXECUTION`/`STATUS`/업무 테이블 조회가 없음 | 위반 |
| BB3 | `BatchLauncher.launch(`에 `Duration` 인자 없음 또는 `Duration.ofMinutes(10)` 초과 | 위반 |
| BB4 | `batch-map.parallel_safety.verdict`가 `shared_scan`인데 `@ResourceLock("table:…")` 없음(`--batch-map` 지정 시) | 위반 |
| BB5 | WireMock 스텁 JSON의 `urlPathPattern`에 `/t/${TID}` 프리픽스 없음(`external_isolation == url_prefix`일 때) | 위반 |
| BB6 | 로그 문구(`stdout().contains("…Exception…")`)를 단언 | 경고 |
| — | RestAssured 필수·`_SETUP_HTTP_MARKERS` 기반 검사(B8 더미값 검사의 HTTP 분기)는 `batch`에서 비활성 | 대체 |

기존 금지 키워드(`@MockBean`, `mockStatic`, `stubFor(` 등)·내부 import 금지·SQLSPLIT·항상 참 단언 검사는 두 프로파일 공통이다.

### 4.7 확장 — `prepare-test-env` `batch` 섹션

- 탐지: `spring-batch-core`/`spring-boot-starter-batch`, `spring-cloud-starter-task` 의존성, `CommandLineRunner`/`ApplicationRunner` 구현 클래스 존재.
- 산출물 `batch` 섹션: `{"present": true, "entry_points": [...from inspect-batch --list...], "schema_init": "<spring.batch.jdbc.initialize-schema 값 또는 default>", "compose_service": "batch", "output_volume": "./batch-output:/batch-output", "jacoco_output_pattern": "batch-*.exec", "isolation_level_for_create": "READ_COMMITTED"}`.
- compose 레시피(`generate-batch-tests` Pre-Step이 참조):
  ```yaml
  batch:
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [batch]
    depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }
    environment:
      SPRING_DATASOURCE_URL: jdbc:mysql://db:3306/DEMO
      SPRING_BATCH_JOB_ENABLED: "true"
      SPRING_BATCH_JDBC_ISOLATION_LEVEL_FOR_CREATE: READ_COMMITTED   # §5.3
      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}                       # BatchLauncher 가 -e 로 덮어씀
    volumes:
      - ./jacoco-agent:/jacoco
      - ./jacoco-output:/jacoco-output
      - ./batch-output:/batch-output
    entrypoint: ["java", "-jar", "/app/app.jar"]
  ```
- `schema_init == "never"`이면 Pre-Step 지시: 사용 중인 `spring-batch-core` 버전의 `schema-<db>.sql`을 `docker/init-db/01-spring-batch-schema.sql`로 복사(jar 내부 `org/springframework/batch/core/schema-mysql.sql`에서 추출하는 명령을 지시서에 명시).

### 4.8 확장 — `scan-test-assets --entry "<kind> <name>"`

`--endpoint "POST /x"`와 나란히 `--entry "batch settlementJob"`을 받아 기존 테스트 중 `BatchLauncher`를 쓰고 같은 Job 이름을 args에 담는 클래스를 `query.existing[]`로 돌려준다. 규약 추론(`conventions.blackbox`)은 공유한다. 이 변경은 질의 인자 1개 추가라 §2.1 "확장 4개"에 더해 **소규모 5번째 확장**으로 둔다.

### 4.9 무변경 재사용

`inspect-stack`, `find-external-calls`, `derive-test-data`, `assess-coverage`, `assess-mutation`(`--restart-cmd`를 `docker compose build batch`로 지정하면 재기동 없이 이미지 재빌드만 수행), `troubleshoot-failures`(진단 카테고리 `BATCH_INSTANCE_DUP`·`BATCH_META_SCHEMA_MISSING` 2종 추가는 **후속**으로 분리하고 이번 범위에서는 지시서에 수동 진단 힌트만 둔다).

### 4.10 슬래시 커맨드 라우팅

`commands/create.md`: 대상 인자가 Controller가 아니고 `inspect-batch --list`에 등재된 Job/Runner(또는 그 설정 파일)면 `generate-batch-tests`를 사용하도록 지시한다. 판별이 애매하면 사용자에게 묻는다. `commands/run.md`: 테스트 클래스명이 `*BatchBlackBoxTest`/`*RunBlackBoxTest`면 `run-batch-job`을 쓴다.

---

## 5. 병렬 격리 설계

### 5.1 정적 parallel_safety 판정 (`inspect-batch`)

| verdict | 조건 | 생성 테스트의 어노테이션 |
|---|---|---|
| `partitioned` | 모든 입력 테이블의 Reader WHERE 컬럼 중 하나 이상이 JobParameter/args에 taint 연결되고, Writer가 그 파티션 외 행을 건드리지 않음(UPDATE/DELETE WHERE에 같은 키 포함 또는 INSERT만) | `@Execution(CONCURRENT)`; 각 테스트는 고유 파티션 키 `T{RUN_ID}{seq}` 사용 |
| `shared_scan` | Reader가 파티션 키 없이 테이블을 스캔하거나, Writer가 전역 UPDATE/DELETE/TRUNCATE를 수행 | 클래스에 `@ResourceLock("table:<T1>")` … 입력·출력 테이블마다 1개. 같은 테이블을 쓰는 다른 Job 테스트와 직렬화, 그 외와는 병렬 |
| `unknown` | Reader가 커스텀 클래스라 SQL을 정적으로 못 읽음, 또는 `split` 플로우 | `shared_scan`과 동일하게 보수적으로 처리 + 산출물에 사유 기록, 사용자가 `--parallel-override partitioned:<key>`로 재판정 가능 |

판정 근거(`reasons[]`)는 산출물에 남아 사용자가 반박·조정할 수 있다. 정적 판정은 **거짓 `partitioned`가 가장 위험**(병렬에서 간헐 실패)하므로, 의심스러우면 `shared_scan`으로 내리는 쪽을 택한다.

### 5.2 WireMock 격리 — 실행별 URL 프리픽스

- `find-external-calls`의 `url_properties`가 비어 있지 않으면, 각 키를 실행 args로 `--<key>=http://wiremock:8080/t/<tid>`로 오버라이드한다. 스텁은 `"urlPathPattern": "/t/<tid>/rates/.*"`로 매칭한다. HTTP 파이프라인이 URL 프로퍼티를 WireMock으로 바꾸는 것과 **같은 전제**(URL 외부화)이며, OTEL agent가 필요 없다.
- 2순위(`url_properties` 비어 있고 요청 body/query에 테스트 고유값이 실림): `bodyPatterns`/`queryParameters` 매칭. `find-external-calls`가 요청 인자의 taint를 보고 `external_isolation: "body_match"`로 표기한다.
- 3순위: `external_isolation: "lock"` → 테스트 클래스에 `@ResourceLock("wiremock:<external>")`.
- 하드코딩 URL(프로퍼티 없음): HTTP 파이프라인 기존 규칙 그대로 — best-effort면 미검증 범위 명시, 예외 전파면 테스트 불가 사유 기재.

### 5.3 Spring Batch 메타테이블

- 모든 실행에 identifying JobParameter `bbtg.tid=<tid>`를 추가해 JobInstance 충돌(`JobInstanceAlreadyCompleteException`)을 원천 차단한다.
- 자기 실행 식별은 §4.3 규칙 2의 `BatchMeta.findExecutionByTid` 헬퍼가 담당한다. 5.x는 `BATCH_JOB_EXECUTION_PARAMS(PARAMETER_NAME, PARAMETER_VALUE)`, 6.x는 변경된 컬럼 구성을 모두 시도한다(컬럼 존재 여부를 `INFORMATION_SCHEMA`로 확인 후 분기). **단언**은 PARAMS가 아닌 `BATCH_JOB_EXECUTION`/`BATCH_STEP_EXECUTION`만 대상으로 한다.
- 동시 launch 교착 완화: compose 레시피에 `SPRING_BATCH_JDBC_ISOLATION_LEVEL_FOR_CREATE=READ_COMMITTED`를 명시한다(Spring Batch 문서가 SERIALIZABLE 기본과 READ_COMMITTED 대안을 모두 인정하며, MySQL REPEATABLE READ 갭락 교착을 피한다). 그래도 교착이 재현되면 그 Job은 `shared_scan`으로 내리고 사유를 기록한다.
- 메타테이블은 teardown에서 **삭제하지 않는다**(실행 이력 자체가 관측 대상이고, tid로 격리된다). 대신 `run-batch-job`이 `--purge-meta-older-than <days>` 옵션으로 오래된 이력만 정리할 수 있게 한다.

### 5.4 JaCoCo exec

- 실행별 `destfile=/jacoco-output/batch-<tid>.exec,append=false`. 종료 후 `jacoco merge`.
- JaCoCo `FileOutput`은 `FileChannel.lock()`으로 JVM 간 append를 직렬화하지만, macOS Docker bind mount의 파일락 신뢰성이 낮으므로 실행별 파일을 기본으로 둔다. `--single-exec` 옵션으로 `append=true` 단일 파일 모드를 선택할 수 있다(Linux CI 등).

### 5.5 컨테이너 자원

- `docker compose run --rm`은 컨테이너 이름을 자동 고유화하므로 동시 N개가 가능하다. JUnit `fixed.parallelism`은 배치 전용 `junit-platform.properties` 값으로 **기본 2**(JVM 기동 비용이 HTTP 호출보다 크다). `test.batch.parallelism`으로 조정.
- 모든 배치 컨테이너에 `--label bbtg.run=<RUN_ID>`를 붙여 §4.2의 잔존 검사와 정리를 **이 실행이 만든 것만** 대상으로 한다.

---

## 6. 데이터 흐름 (Job 1개 기준)

```
SettlementJobConfig.java ──inspect-batch──▶ batch-map/settlementJob.{md,json}
   │   (Step/Reader/Processor/Writer, JobParameter 참조, 입력·출력 테이블, parallel_safety, exit_code)
   ├──dependency-map --entry-kind batch──▶ dependency-map/settlementJob.md      (기존 포맷)
   ├──plan-tests --entry-kind batch──▶ test-plan/settlementJob.md + key-params/settlementJob.json
   │        (Happy/Invalid Input/Error/Skip Path; 입력축: job_parameter·program_arg·input_table·property)
   ├──find-external-calls (Processor/Writer 시작 메서드)──▶ url_properties → URL 프리픽스 대상
   └──derive-test-data──▶ sql/settlement-job-{setup,teardown}.sql (입력·출력 테이블만, 메타테이블 제외)
          │
          ▼ Step B4 (LLM)
   SettlementJobBatchBlackBoxTest.java + BatchLauncher.java + BatchMeta.java + sql/ + wiremock/
          │
          ▼ Step B5 check-test-code --profile batch --batch-map batch-map/settlementJob.json
          │
          ▼ Step B6 run-batch-job (커버리지 모드)
   docker compose up -d (db, wiremock) → JUnit 실행 → 테스트마다
      docker compose run --rm -e JAVA_TOOL_OPTIONS=-javaagent:…batch-T0001.exec --label bbtg.run=R batch \
        --spring.batch.job.name=settlementJob partnerId=T0001 bbtg.tid=T0001 \
        --settlement.rate-url=http://wiremock:8080/t/T0001
   → exit code, stdout → batch-runs/R/T0001.json ; jacoco-output/batch-T0001.exec
          │
          ▼ jacoco merge → target/server/server-coverage.exec → generate_report(재사용)
          ▼ assess-coverage --dependency-map dependency-map/settlementJob.md
          ▼ assess-mutation (--restart-cmd "docker compose build batch")
```

**산출물 네이밍**: 테스트 클래스 `{JobNamePascal}BatchBlackBoxTest`, Runner는 `{RunnerClass}RunBlackBoxTest`. SQL `{job-kebab}-{setup,teardown}.sql`, WireMock `{job-kebab}-{external}-{scenario}.json`. HTTP와 충돌하지 않도록 `Batch`/`Run` 접미사를 항상 붙인다. 대상 저장소의 규약(Step 0.5)이 있으면 그것을 우선한다.

---

## 7. 테스트 코드 패턴 (B4 생성 예시 발췌)

`Db`(JDBC 헬퍼)·`WireMockStubs`(스텁 등록/삭제/verify)는 HTTP 파이프라인이 이미 생성하는 지원 클래스와 같은 역할이며, Step 0.5에서 기존 지원 클래스가 발견되면 그것을 재사용한다. `BatchLauncher`·`BatchMeta`만 배치 전용 신규다.

```java
@Tag("blackbox")
@Execution(CONCURRENT)                        // parallel_safety: partitioned
class SettlementJobBatchBlackBoxTest {
    private static final String RUN_ID = System.getProperty("test.run.id", "%06x".formatted(ThreadLocalRandom.current().nextInt(0xFFFFFF)));
    private static final Duration BATCH_TIMEOUT = Duration.ofMinutes(3);

    private String tid(TestInfo info) { return "T" + RUN_ID + "%03d".formatted(seq.incrementAndGet()); }

    @Test
    void happyPath_paidOrders_settled(TestInfo info) throws Exception {
        String tid = tid(info);
        String partnerId = "P" + tid;
        Db.execute(load("sql/settlement-job-setup.sql"), Map.of("PARTNER_ID", partnerId, "TID", tid));   // ORDERS 3건 PAID, 1건 CANCELLED
        String stubId = WireMockStubs.register(load("wiremock/settlement-job-rate-success.json").replace("${TID}", tid));
        Instant startedAt = Instant.now();
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, List.of(
                "--spring.batch.job.name=settlementJob", "partnerId=" + partnerId, "bbtg.tid=" + tid,
                "--settlement.rate-url=http://wiremock:8080/t/" + tid), BATCH_TIMEOUT);

            BatchMeta.Execution exec = BatchMeta.findExecutionByTid("settlementJob", tid, startedAt);
            assertEquals("COMPLETED", exec.status());                       // O2
            assertEquals(0, r.exitCode());                                   // O1 (O2 와 함께)
            BatchMeta.Step step = exec.step("settleStep");
            assertEquals(3, step.readCount());  assertEquals(3, step.writeCount());  assertEquals(0, step.skipCount());
            assertEquals(3, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE partner_id = ?", partnerId));   // O3
            assertEquals(new BigDecimal("13500.00"), Db.decimal("SELECT amount_krw FROM SETTLEMENT WHERE order_id = ?", tid + "-1"));
            WireMockStubs.verifyCount(3, "/t/" + tid + "/rates/USD");      // O4
        } finally {
            WireMockStubs.remove(stubId);
            Db.execute(load("sql/settlement-job-teardown.sql"), Map.of("PARTNER_ID", partnerId));
        }
    }

    @Test
    void skipPath_rateUnavailable_oneSkipped(TestInfo info) throws Exception { /* STATUS=COMPLETED, PROCESS_SKIP_COUNT=1, WRITE_COUNT=2 */ }

    @Test
    void errorPath_missingPartnerId_jobFails(TestInfo info) throws Exception { /* STATUS=FAILED, exit code 는 단언하지 않음 (generator: none) */ }
}
```

---

## 8. 에러 처리

| 상황 | 처리 |
|---|---|
| exit code 0 + Job FAILED | 설계상 정상(Boot 기본). 테스트는 항상 O2를 단언. `check-test-code` BB2가 exit code 단독 단언을 차단 |
| 배치 타임아웃 | `BatchLauncher`가 `destroyForcibly()` 후 `AssertionError`. `docker compose run --rm`은 프로세스 kill 시에도 컨테이너를 제거하지만, `run-batch-job`이 종료 후 `--filter label=bbtg.run=<RUN_ID>`로 잔존을 검사·정리하고 잔존 발견은 **실패**로 보고 |
| `JobInstanceAlreadyCompleteException` | tid 고유화로 원천 차단. 발생 시 지시서의 수동 진단 힌트(파라미터 중복) |
| 메타 스키마 부재 (`initialize-schema: never`) | `prepare-test-env`가 탐지 → Pre-Step에서 `init-db/01-spring-batch-schema.sql` 추가 지시 |
| URL 프리픽스 불가(하드코딩 URL) | HTTP 기존 규칙 (a) best-effort → 미검증 명시, (b) 전파 → 테스트 불가 사유 기재 |
| 동시 launch 교착 | `READ_COMMITTED` 명시. 재현 시 해당 Job `shared_scan`으로 강하 + 사유 기록 |
| JUnit 실행 건수 0 | 기존 규칙대로 green 아님(실패) |
| exec 머지 대상 0개 | "배치 미실행"으로 실패 — 테스트가 `BatchLauncher`를 거치지 않았거나 `JAVA_TOOL_OPTIONS` 주입 실패. `run-batch-job`이 `docker compose config`로 `batch` 서비스의 `JAVA_TOOL_OPTIONS` env 치환 여부를 사전 검사(`check_compose_java_tool_options` 재사용) |
| `inspect-batch`가 Job을 0건 탐지 | 사용자 지정 파일에 `JobBuilder`가 없음 → 4.x `JobBuilderFactory`면 "미지원(4.x)" 명시, 아니면 Runner 탐지로 폴백 후 그래도 없으면 명시적 실패 |

---

## 9. 테스트 전략 (이 저장소의 검증)

### 9.1 fixture — `tests/springboot-batch` (신설)

Maven, Spring Boot 3.2.x, Spring Batch 5.1.x, Java 17, MySQL 8. 프로젝트 하나에 다음을 포함한다.

| 구성 | 목적 |
|---|---|
| `settlementJob` — Reader `ORDERS WHERE partner_id = #{jobParameters['partnerId']} AND status='PAID'`(chunk 100) → Processor: 금액 ≥ 100,000 수수료 분기 + 외부 환율 API(`RateClient`, `@Value("${settlement.rate-url}")`) → Writer `SETTLEMENT` INSERT; `faultTolerant().skip(RateUnavailableException.class).skipLimit(10)` | `partitioned` 판정, URL 프리픽스, Skip Path, 메타 단언 |
| `fullScanJob` — Reader `ORDERS WHERE status='PENDING'`(파티션 키 없음) → Writer `UPDATE ORDERS SET status='EXPIRED'` | `shared_scan` 판정, `@ResourceLock("table:ORDERS")` |
| `PurgeRunner implements ApplicationRunner` — `--mode=purge|dry-run` 옵션 분기, `ExitCodeGenerator` 구현(실패 시 2) | Runner 탐지, args 축, exit code generator 탐지 |
| `db/init-schema.sql` + Spring Batch 스키마 | DDL 참조·메타 스키마 처리 |

Spring Batch 6 + Boot 4 **실행 fixture는 이번 범위에서 제외**한다(CI JDK 17+·Spring Framework 7 의존성 상향 수반). 6.x API(`JobBuilder`/`StepBuilder`는 동일, `JobOperator` 단일 진입점, PARAMS 테이블 형식)의 정적 탐지와 `BatchMeta` 헬퍼의 6.x 컬럼 분기는 `inspect-batch/selftest.py`의 소스 스니펫과 `run-batch-job/selftest.py`의 합성 스키마로 고정한다.

### 9.2 자동 회귀 (CI 포함)

- `tests/run_tests.py`에 `springboot-batch` fixture 항목 추가: `inspect-batch --list`(Job 2 · Runner 1, `settlementJob.parallel_safety.verdict == partitioned`, `fullScanJob == shared_scan`, `PurgeRunner.exit_code.generator == "ExitCodeGenerator"`), `dependency-map --entry-kind batch`(`[DI] RateClient.getRate`, 테이블 `ORDERS`·`SETTLEMENT`), `plan-tests --entry-kind batch`(접두사에 `Skip Path` 포함, `partnerId` RED), `prepare-test-env`(`batch.present == true`, `compose_service == "batch"`), `find-external-calls`(`url_properties` ⊇ `settlement.rate-url`), `derive-test-data`(ORDERS·SETTLEMENT 컬럼). 기존 fixture 3개의 기대값은 **변경 없음**(G5).
- selftest 신설 2개(`inspect-batch`, `run-batch-job`) + `check-test-code`에 `tests/validate-fixtures/batch-valid`·`batch-invalid`(BB1~BB5 각 1건 위반) 추가 → `tests/run_tests.py`의 check-test-code 케이스 2건 추가.
- `tests/run_selftests.py`는 glob이라 자동 포함. CI `compat-py39`(정규식 폴백)에서도 신설 selftest가 green이어야 한다.

### 9.3 E2E / 수용 테스트 (double-loop 외부 루프)

아래 수용 테스트를 **구현 전에 먼저 작성**한다(red). 실행 환경은 Docker가 있는 로컬(CI는 정적 경로만, 현 정책과 동일). 결과는 `examples/batch/README.md`에 HTTP `examples/`와 같은 형식으로 기록한다.

| ID | 수용 테스트 | 검증 방법 |
|---|---|---|
| E2E-B1 | `tests/springboot-batch`에서 `/bbtg:create`(→ `generate-batch-tests`)를 `settlementJob`에 실행하면 `SettlementJobBatchBlackBoxTest.java`·`BatchLauncher.java`·`BatchMeta.java`·setup/teardown SQL·WireMock 스텁(success/unavailable)·`docker-compose.yml`의 `batch` 서비스가 생성된다 | 파일 존재 + `check-test-code --profile batch` PASS |
| E2E-B2 | 생성 테스트를 `run-batch-job`으로 실행하면 Happy/Invalid Input/Error/Skip Path 전 케이스 GREEN이고, `assess-coverage --dependency-map`이 `SettlementProcessor`·`RateClient` INSTRUCTION ≥ 70% PASS | `run-batch-job` exit 0, coverage 산출물 |
| E2E-B3 | 같은 테스트를 `-Dtest.batch.parallelism=3`으로 3회 반복 실행해도 flaky 0건 | 3회 모두 GREEN, `batch-runs/` 기록 |
| E2E-B4 | `fullScanJob` 테스트가 `@ResourceLock("table:ORDERS")`를 갖고, `settlementJob` 테스트와 동시 실행 시 서로 간섭하지 않는다 | 두 클래스 동시 실행 GREEN |
| E2E-B5 | `PurgeRunner`에 `/bbtg:create`를 실행하면 `PurgeRunnerRunBlackBoxTest`가 생성되고 `--mode=purge` Happy, `--mode=bogus` Error Path(exit 2)가 GREEN | 실행 결과 |
| E2E-B6 | `assess-mutation`을 `SettlementProcessor.process`에 `--restart-cmd "docker compose build batch"`로 실행하면 UNDETERMINED가 아닌 PASS/FAIL 판정이 나온다(표본 ≥ 6) | mutation 산출물 |
| E2E-B7 | 실행 종료 후 `docker ps -a --filter label=bbtg.run=<RUN_ID>`가 비어 있다(누수 0) | `run-batch-job` 잔존 검사 PASS |
| E2E-B8 | 기존 HTTP fixture 3개 23케이스·selftest 13스위트가 변경 없이 GREEN | `tests/run_tests.py`, `tests/run_selftests.py` |

**완료 정의**: E2E-B1~B8 전부 GREEN + §9.2 자동 회귀 GREEN + 요구사항명세(후속 `requirements-spec`)의 추적 매트릭스 100%.

---

## 10. 문서·릴리스 영향

- `README.md`/`README.en.md`: 주요 특징에 배치 지원 추가, 구조 트리에 신설 스킬 3개, 스킬 상세 표, 프로젝트 폴더 구조(`batch-map/`, `batch-runs/`, `docker/batch-output/`), fixture 표에 `springboot-batch`, 셀프테스트 목록(13 → 15), 샘플 산출물에 `examples/batch/`.
- `commands/create.md`·`run.md` 라우팅 문구(§4.10).
- `.claude-plugin/plugin.json`: 버전 1.2.0(기능 추가), keywords에 `spring-batch`, `batch`.
- `docs/design/`에는 이 문서를 승인 후 이동하지 않고 `docs/superpowers/specs/`에 둔다(기존 두 설계 문서는 과거 관례 — 이번부터 superpowers 경로를 쓰고 README가 양쪽을 링크한다).

---

## 11. 리스크와 반론

| 리스크 | 영향 | 완화 |
|---|---|---|
| 정적 `partitioned` 오판정 → 병렬 간헐 실패 | 신뢰 저하 | 의심 시 `shared_scan`으로 보수 판정, 근거 기록, E2E-B3 3회 반복 |
| Reader가 커스텀 클래스(SQL 정적 추출 불가)인 실제 프로젝트가 많음 | `unknown` 비율 상승 → 대부분 직렬화 | 1차 수용. `--parallel-override`로 사용자 재판정. 비율은 독푸딩에서 측정 |
| JVM 기동 비용으로 배치 테스트가 HTTP 대비 5~10배 느림 | 커버리지 루프 시간 | 병렬 2, 뮤테이션 표본 8 유지. 시간은 `batch-runs/`에 기록해 독푸딩에서 수치화 |
| `BATCH_JOB_EXECUTION_PARAMS` 5.x/6.x 분기 헬퍼가 6.x 실측 없이 작성됨 | 6.x에서 자기 실행 식별 실패 | 6.x 스키마 DDL을 selftest에 고정, 6.x 실행 fixture는 후속 명시(비목표) |
| 접근 C의 `dependency-map` 어댑터가 HTTP 경로를 건드림 | 회귀 | `--entry-kind` 기본값 http + 기존 fixture 기대값 무변경 + E2E-B8 |
| 사용자가 Quartz를 직접 언급했는데 1차에서 제외 | 기대 불일치 | §1.1 표에 2차로 명시, 요구사항명세에 Won't(이번) 기록 |

반론으로 "배치는 `JobLauncherTestUtils`로 인프로세스 테스트하는 것이 Spring 공식 권장"이 있다. 맞지만 그것은 Spring 컨텍스트를 테스트가 소유하는 화이트박스이며, bbtg의 존재 이유(배포물 그대로를 바깥에서 검증)와 상충한다. 공식 권장을 대체하는 것이 아니라 **다른 층**의 테스트라고 README에 명시한다.

---

## 12. 구현 추적표 (plan 단계에서 task로 분해)

| # | 항목 | 산출 위치 |
|---|---|---|
| 1 | `common_lib/entry_point.py` + selftest 확장 | `skills/common_lib/` |
| 2 | fixture `tests/springboot-batch` (Job 2 · Runner 1 · DDL · Spring Batch 스키마) | `tests/springboot-batch/` |
| 3 | E2E-B1~B8 수용 테스트 정의 파일(실행 스크립트 + 체크리스트, red 상태로 커밋) | `tests/e2e/batch/` |
| 4 | `inspect-batch` cli + SKILL.md + selftest | `skills/inspect-batch/` |
| 5 | `dependency-map --entry-kind` 어댑터 | `skills/dependency-map/cli.py` |
| 6 | `plan-tests --entry-kind batch` + `collect-key-params` taint 소스 | `skills/plan-tests/` |
| 7 | `prepare-test-env` batch 섹션 + compose 레시피 | `skills/prepare-test-env/` |
| 8 | `scan-test-assets --entry` | `skills/scan-test-assets/cli.py` |
| 9 | `check-test-code --profile batch` + validate-fixtures | `skills/check-test-code/`, `tests/validate-fixtures/` |
| 10 | `run-batch-job` cli + SKILL.md + selftest | `skills/run-batch-job/` |
| 11 | `generate-batch-tests/SKILL.md` + `commands/*.md` 라우팅 | `skills/generate-batch-tests/`, `commands/` |
| 12 | `tests/run_tests.py` fixture 항목, README 양어, plugin.json 1.2.0, `examples/batch/` | 각 위치 |

---

## 13. 3-벤더 design-doc 리뷰 반영 내역

(리뷰 실행 후 기록)
