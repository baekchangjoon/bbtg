# 배치(Spring Batch · 단발 실행형) 블랙박스 테스트 지원 설계

- 상태: **설계 승인 (2026-10-16)** — brainstorming 섹션별 승인 → 3-벤더 design-doc 리뷰 1라운드 반영(13절) → 사용자 최종 승인. 이후 결정은 작성자의 권장안으로 진행하도록 위임됨.
- 대상 저장소: bbtg (Black-Box Test Generator, Claude Code 플러그인) v1.1.6 기준
- 범위: **1차 — Spring Batch 5.x Job + 단발 실행형(CommandLineRunner / ApplicationRunner / Spring Cloud Task)**. Spring Batch 6.x는 **정적 탐지만**(실행 fixture 없음, §2.2). `@Scheduled`/Quartz(2차), JobRunr/db-scheduler·메시지 수신 트리거형(3차)은 후속 사이클.
- 관련 스킬: 신설 `inspect-batch` · `run-batch-job` · `generate-batch-tests`, 확장 `dependency-map` · `plan-tests`(`collect-key-params` 포함) · `check-test-code` · `prepare-test-env` · `scan-test-assets`(질의 인자 1개) · `derive-test-data`(입력 인자 1개), 공통 `common_lib/entry_point.py` · `common_lib/coverage_tools.py`(기존 `server-coverage` 함수 이동)
- 검토: 3-벤더 design-doc 리뷰(Claude Sonnet / Gemini 슬롯 / GPT) 1라운드 반영 완료. 반영·기각 내역은 13절.

---

## 1. 배경과 문제 정의

bbtg v1.1.6은 **HTTP Controller 핸들러**만 테스트 대상으로 삼는다. 저장소 전체(스킬 20개 + `common_lib`, 스킬 Python 코드 약 36.9k 줄 — `wc -l skills/*/*.py skills/common_lib/*.py`, 2026-10-16 측정)에서 Spring Batch, Quartz, `@Scheduled`, `CommandLineRunner`, Job/Step/Tasklet을 식별·계획·실행하는 로직은 0건이다. 파이프라인의 네 지점이 HTTP를 전제로 고정돼 있다.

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
| ① | Spring Batch Job (5.x 런타임 / 6.x 정적 탐지) | `@Bean Job`, `JobBuilder`, `StepBuilder`, `Tasklet`, `ItemReader/Processor/Writer` | 별도 프로세스로 jar 실행 + `--spring.batch.job.name=` + JobParameters | `BATCH_JOB_EXECUTION` 메타테이블, 업무 DB, exit code | **1차** |
| ② | 단발 실행형 | `CommandLineRunner`, `ApplicationRunner`, Spring Cloud Task `@EnableTask` | jar 실행 + args/env, 종료까지 대기 | exit code, 업무 DB, 출력 파일 | **1차** |
| ③ | 인프로세스 스케줄러 | `@Scheduled`, `@EnableScheduling`, ShedLock | cron 프로퍼티를 즉시 발화 값으로 오버라이드 | 업무 DB, 메시지 발행 | 2차 |
| ④ | Quartz (2.5.x, Jakarta) | `QuartzJobBean`, `JobDetail`/`Trigger` Bean | JDBC JobStore의 `QRTZ_TRIGGERS` 조정 또는 cron 오버라이드 | `QRTZ_FIRED_TRIGGERS`, 업무 DB | 2차 |
| ⑤ | DB 기반 분산 스케줄러 | JobRunr, db-scheduler | 스케줄 테이블에 즉시 실행 레코드 삽입 | 스케줄러 메타테이블, 업무 DB | 3차 |
| ⑥ | 외부 오케스트레이터 호출형 | K8s CronJob / Jenkins / Airflow가 jar를 실행 | ②와 동일(프로세스) | exit code, 업무 DB | **1차** (②와 동일 접근으로 처리) |
| ⑦ | 메시지 수신 트리거형 | `@KafkaListener`, `@RabbitListener`, `@SqsListener` | 브로커에 메시지 발행 후 처리 완료 대기 | 업무 DB, 응답 토픽 | 3차 |

조사에서 확인한 설계 근거 두 가지:

- **Spring Batch 6**은 `JobOperator`가 `JobLauncher`를 흡수하고(`JobLauncher`는 6.2 제거 예정) `CommandLineJobOperator`가 새 커맨드라인 진입점이다. JobParameters의 메타테이블 저장 형식도 바뀌었다. 블랙박스 관점에서 "프로세스 실행 + 프로퍼티"라는 트리거는 5.x와 같지만, **실행 fixture 없이 런타임 지원을 주장할 수 없으므로** 6.x는 정적 탐지 범위로 한정한다(§2.2).
- **Spring Cloud Task 문서**는 기본 설정에서 Spring Batch Job이 FAILED로 끝나도 **프로세스 exit code가 0**이라고 명시한다. 따라서 배치 블랙박스 테스트는 exit code를 단독 판정 근거로 쓸 수 없다(§3.3, §8).

### 1.2 사용자 결정 사항 (brainstorming에서 확정)

1. **트리거 허용 범위**: 프로세스 실행(args/env) + 프로퍼티 오버라이드만. SUT 소스에 테스트 전용 트리거 코드를 주입하지 않으며, SUT가 이미 노출한 운영 트리거 엔드포인트도 이번 범위에서는 쓰지 않는다.
2. **범위**: 1차 = ①②⑥.
3. **접근**: §2.3의 접근 C.
4. **병렬 실행**: 배치 테스트도 `@Execution(CONCURRENT)` 병렬 실행을 지원해야 한다. 격리 가능 여부는 Job별로 정적 판정한다(§5).

---

## 2. 목표 / 비목표 / 접근

### 2.1 목표

- G1. 사용자가 Spring Batch Job 설정 클래스(또는 Runner 구현 클래스)를 지정하면 `/bbtg:create`가 HTTP와 동일한 산출물 세트(테스트 코드 · setup/teardown SQL · WireMock 스텁 · 환경 파일)를 생성한다.
- G2. 생성된 테스트는 bbtg Core Principle(내부 클래스 import 금지, 내부 모킹 금지, 실 DB, JDBC 직접 검증, 이식성, 구체적 단언)을 그대로 지킨다. 인프로세스 실행(`JobLauncherTestUtils`, `@SpringBatchTest`, `JobOperator` 직접 호출)은 화이트박스이므로 금지한다. 이식성은 §4.7의 **1차 지원 DB 매트릭스** 범위에서 보장한다.
- G3. 커버리지 70% 게이트와 뮤테이션 충분성 게이트가 배치에도 동일하게 작동한다.
- G4. 배치 테스트는 병렬 실행이 가능하며, 격리 불가 Job은 **정적 판정 근거와 함께** 직렬화된다.
- G5. 기존 HTTP 파이프라인의 회귀 0건 — fixture 23케이스·selftest 13스위트가 그대로 green.

### 2.2 비목표

- `@Scheduled`/Quartz/JobRunr/db-scheduler/메시지 수신 트리거형 지원(2·3차).
- SUT 코드 변경(테스트 전용 트리거 주입), 운영 트리거 엔드포인트 호출.
- `inspect-auth`(배치에 인증 인터셉터 없음), `mutate-red-params`(HTTP 레벨 변조 전용), 부하 테스트 3종의 배치 확장.
- **Spring Batch 6 + Spring Boot 4 런타임 지원.** 6.x API의 정적 탐지(`inspect-batch`)와 `BatchMeta` 헬퍼의 6.x PARAMS 컬럼 분기는 selftest(합성 스키마)로만 고정하고, README에는 "6.x는 탐지만 지원, 실행 미검증"으로 명시한다. 실행 fixture는 CI JDK·Spring Framework 7 의존성 상향을 수반하므로 후속으로 분리한다(§9.1).
- H2·Oracle 등 §4.7 매트릭스 밖 DB의 메타 스키마 자동 처리(명시적 경고로 처리).

### 2.3 접근 비교

| 접근 | 내용 | 판정 | 이유 |
|---|---|---|---|
| A | 배치 전용 파이프라인(스킬 4개)을 완전 신설, 기존 스킬 무변경 | 기각 | 서비스 트리 추적·픽스처·외부연동 탐지 로직(수천 줄)을 복제 |
| B | 기존 스킬 8개에 `--target-kind http\|batch` 스위치 동시 신설 | 기각 | HTTP 전제가 박힌 스킬 8개를 동시에 개편, 회귀 위험 최대, 지시서가 HTTP·배치 분기로 비대화 |
| **C** | **진입점 추상화(`common_lib/entry_point.py`) + 기존 스킬 최소 확장(필수 인자 조건화·입력 어댑터) + 배치 전용 오케스트레이션 지시서** | **채택** | 서비스 트리·픽스처·외부연동 탐지는 재사용, HTTP 경로 코드 변경은 어댑터 지점으로 한정(§4.4~4.9에 각 스킬의 실제 변경 범위를 명시) |

---

## 3. 아키텍처

### 3.1 진입점(EntryPoint) 추상화

`skills/common_lib/entry_point.py`를 신설한다. 세 종류의 진입점을 하나의 데이터 모델로 표현하고, 각 진입점이 "분석을 시작할 메서드 집합"을 제공한다. `dependency-map`의 서비스 트리 추적·`find-external-calls`의 호출 탐지는 **시작 메서드만 받으면 동작**하므로 이 모델로 재사용된다. 단, 각 스킬의 CLI는 현재 `--file`/`--method`(또는 `--controller`)를 **필수 인자**로 받으므로, 재사용에는 §4.4·§4.5·§4.9의 인자 조건화가 필요하다(어댑터 1곳이 아니라 **스킬당 argparse 후검증 1곳 + 입력 어댑터 1곳**).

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
    inputs: list[InputAxis]
    extra: dict               # kind별 메타 (steps, identity_param, args_parsing 등)

@dataclass
class InputAxis:
    axis: str        # "job_parameter" | "program_arg" | "input_table" | "property"
    name: str        # "partnerId" | "args[0]" / "--mode" | "ORDERS.status" | "settlement.rate-url"
    java_type: str   # 추정 타입 (String/Long/LocalDate …), 미확인 시 ""
    evidence: str    # "#{jobParameters['partnerId']} @ SettlementJobConfig:42"
```

기존 HTTP 경로는 `EntryPoint(kind="http")`로 **감싸기만** 하고 내부 로직은 바꾸지 않는다. G5를 지키기 위해 HTTP 경로의 기본값(`--entry-kind http`)에서는 현재와 완전히 동일한 코드 경로를 탄다.

### 3.2 실행 모델 — 실행 1회 = 프로세스 1회

HTTP는 "app 컨테이너 상주 → 호출 → `docker compose stop app` 시 exec 덤프"였다. 배치는 반대다.

- `docker-compose.yml`에 **`batch` 서비스를 `profiles: [batch]`로 추가**한다. `docker compose up -d`에서는 기동되지 않고, 시나리오마다 `docker compose run --rm --name bbtg-<RUN_ID>-<tid> batch <args>`로 실행된다. 이미지는 app과 동일한 Dockerfile(동일 jar)을 쓰되 `entrypoint`가 `java -jar /app/app.jar`로 args를 그대로 전달한다. DB·WireMock은 기존처럼 상주 서비스다.
- JaCoCo agent는 `JAVA_TOOL_OPTIONS`로 주입하되 **실행별 파일** `destfile=/jacoco-output/batch-<tid>.exec,append=false`를 쓴다(§5.4). JVM 정상 종료 시 자동 덤프되므로 stop 단계가 없다.
- OTEL Java Agent는 **부착하지 않는다**. incoming HTTP가 없어 baggage를 헤더로 주입할 수 없고, 프로세스 env로 baggage를 심는 기능은 OTEL agent에 없다. WireMock 격리는 §5.2의 URL 프리픽스가 대신한다.
- app 서비스가 같은 compose 파일에 있어도 배치 테스트는 app을 요구하지 않는다. HTTP와 배치가 같은 프로젝트에 공존하면 `run-tests`(HTTP)와 `run-batch-job`(배치)이 각각 자기 서비스만 다룬다.

### 3.3 관측 가능한 결과 (블랙박스 단언 대상)

| # | 관측 대상 | 수단 | 비고 |
|---|---|---|---|
| O1 | 프로세스 exit code | `BatchLauncher.launch()` 반환값 | **단독 판정 금지**(Boot 기본 동작은 Job FAILED여도 0). O2와 함께 단언 |
| O2 | Spring Batch 메타테이블 | JDBC 직접 조회: `BATCH_JOB_INSTANCE` ⨝ `BATCH_JOB_EXECUTION`(STATUS, EXIT_CODE, EXIT_MESSAGE) ⨝ `BATCH_STEP_EXECUTION`(READ_COUNT, WRITE_COUNT, FILTER_COUNT, READ_SKIP_COUNT, PROCESS_SKIP_COUNT, WRITE_SKIP_COUNT, COMMIT_COUNT, ROLLBACK_COUNT) | 자기 실행 식별은 §5.3. `BATCH_JOB_EXECUTION_PARAMS`는 식별 헬퍼만 읽고 **단언 대상 제외** |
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
# B3 이후: find-external-calls 산출물로 external_isolation 을 채워 산출물 갱신
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob \
  --external-calls .bbtg/artifacts/find-external-calls/SettlementProcessor_process.json
# 정적 판정 재지정 (사용자가 근거를 알고 바꿀 때)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob --parallel-override partitioned:partnerId
```

**탐지 항목**
- Job: Bean 이름(`@Bean("x")` 또는 메서드명), `JobBuilder("name")` 리터럴 이름(둘이 다르면 **리터럴 우선**, 둘 다 기록), Step 순서(`start().next()`, `flow`, `split` 분기 포함 — `split`은 `parallel_hint`), 각 Step의 종류(tasklet / chunk), chunk 크기, Reader/Processor/Writer Bean의 구현 클래스 FQN과 시작 메서드.
- **JobParameters 검증 계약**: `JobBuilder.validator(...)`, `JobParametersValidator` 구현 Bean, `DefaultJobParametersValidator(requiredKeys, optionalKeys)`, `CompositeJobParametersValidator`. 허용 키 목록과 "미지정 키 거부 여부"를 `parameters_contract`로 기록한다. 이것이 §5.3 **식별 파라미터 선택**의 입력이다.
- Reader: `JdbcCursorItemReader`/`JdbcPagingItemReader`/`JpaPagingItemReader`/MyBatis `MyBatisCursorItemReader` 등의 SQL/JPQL/queryId → **입력 테이블·WHERE 컬럼** 추출. 인라인 SQL은 `extract_tables_from_sql`·`extract_columns_for_table`, MyBatis `queryId`는 `find_mapper_root` + `find_mybatis_sql`(XML 교차 해석), JPQL은 `_extract_tables_from_jpql`을 재사용한다. 이 함수들은 현재 `dependency-map/cli.py`(하이픈 디렉터리) 안에 있어 import할 수 없으므로 **선행 리팩터 #0에서 `common_lib/sql_tables.py`로 이동**한다(`dependency-map`은 그곳에서 import, 기존 selftest 33케이스가 게이트). 파일 Reader(`FlatFileItemReader`)는 `resource` 프로퍼티를 입력 축 `property`로 기록.
- Writer: 대상 테이블(SQL/JPA/MyBatis) 또는 파일 경로. UPDATE/DELETE WHERE가 파티션 키를 포함하는지.
- JobParameters 참조: `@Value("#{jobParameters['x']}")`, `jobParameters.getString("x")`, `chunkContext.getStepContext().getJobParameters().get("x")`, `@StepScope`/`@JobScope` 여부.
- 프로퍼티 참조: `@Value("${…}")`, `@ConfigurationProperties` 필드 중 Step 코드가 읽는 키.
- Skip/Retry 정책: `faultTolerant().skip(X.class).skipLimit(n)`, `retry(...)`, `noRollback(...)` → **Skip Path** 케이스 근거.
- Runner: `run()` 본문의 `args[i]`, `ApplicationArguments.getOptionValues("k")`/`containsOption("k")`/`getNonOptionArgs()` 파싱, `ExitCodeGenerator`/`SpringApplication.exit`/`System.exit` 사용 여부.
- 버전·설정: 빌드 파일에서 `spring-batch-core` 버전(5.x/6.x. 4.x `JobBuilderFactory`는 "미지원" 경고), `spring.batch.job.name`/`spring.batch.job.enabled` 설정값. **메타 스키마 초기화 정책(`schema_init`)은 `prepare-test-env`가 단일 소유**한다(§4.7) — `inspect-batch`는 계산하지 않는다.
- **parallel_safety 판정**(§5.1)과 **identity_param 선택**(§5.3).
- `external_isolation`: `--external-calls <json>`이 주어졌을 때만 `find-external-calls` 산출물의 `url_properties`·요청 인자 taint를 읽어 `url_prefix` / `body_match` / `lock` / `none`(외부 호출 없음)을 기록한다. 미지정 시 `"pending"`. **산출 주체는 `inspect-batch` 하나**이고 입력 데이터만 `find-external-calls`에서 온다.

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
    "parameters_contract": {"validator": "DefaultJobParametersValidator", "required": ["partnerId"], "optional": ["bbtg.tid"], "rejects_unknown": true},
    "identity_param": {"name": "bbtg.tid", "injected": true, "java_type": "String"}
  },
  "steps": [
    {"name": "settleStep", "type": "chunk", "chunk_size": 100,
     "reader": {"class": "JdbcCursorItemReader", "sql": "SELECT … FROM ORDERS WHERE partner_id = ? AND status = 'PAID'",
                "input_tables": [{"name": "ORDERS", "where_columns": ["partner_id", "status"]}],
                "where_bound_to": {"partner_id": "jobParameters['partnerId']"}},
     "processor": {"class": "com.example.settle.batch.SettlementProcessor", "start_method": "process"},
     "writer": {"class": "JdbcBatchItemWriter", "output_tables": ["SETTLEMENT"], "write_mode": "insert"},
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
    "tables": [{"name": "ORDERS", "access": "read"}, {"name": "SETTLEMENT", "access": "insert"}],
    "reasons": ["reader WHERE partner_id is bound to jobParameters['partnerId']", "writer is insert-only"],
    "override": null
  },
  "external_isolation": {"mode": "url_prefix", "url_properties": ["settlement.rate-url"], "source": ".bbtg/artifacts/find-external-calls/SettlementProcessor_process.json"},
  "exit_code": {"generator": "none", "note": "Boot 기본: Job FAILED 여도 exit 0"}
}
```

**selftest**: Spring Batch 5.x·6.x API 스니펫(`JobBuilder`/`StepBuilder`, 4.x `JobBuilderFactory`는 경고), `@StepScope` 파라미터 파싱, 람다 Tasklet, Reader SQL → WHERE 컬럼, `split` 플로우, Runner args 파싱, parallel_safety 3가지 판정, `parameters_contract` 3가지(validator 없음 / optional에 `bbtg.tid` 허용 / 엄격 거부) → `identity_param` 선택, `schema_init` effective 계산 표(§4.7), `ExitCodeGenerator` 탐지, `--external-calls` 병합, `--parallel-override`.

### 4.2 신설 — `skills/run-batch-job/`

**역할**: 배치 실행기. `server-coverage`의 "환경 기동 → 테스트 실행 → exec 수집 → 리포트 → 판정" 루프를 배치 모델로 제공한다.

**재사용 방식 (하이픈 디렉터리 제약)**: `skills/<name>/`은 하이픈 이름이라 일반 `import`가 불가하다(기존 selftest들은 `importlib.util.spec_from_file_location`으로 로드). 따라서 `server-coverage/cli.py`의 공용 함수 — `detect_build_system`, `load_test_assets_scan`, `resolve_test_invocation`, `find_jacoco_jar`/`find_jacoco_common_version`, `check_compose_java_tool_options`, `_compose_cmd`/`_compose_dir`, `build_sys_props`, `build_test_command`, `run_tests`, `parse_test_counts`, `generate_report`, `parse_coverage_report`, `print_summary` — 를 **`skills/common_lib/coverage_tools.py`로 이동**하고 `server-coverage/cli.py`는 그곳에서 import하는 **동작 보존 리팩터**를 선행한다(기존 `server-coverage/selftest.py` 38케이스가 회귀 게이트). `run-batch-job`은 같은 모듈을 import한다. 복제 금지.

`generate_report`의 계약: `exec_file = server_dir / "server-coverage.exec"`, 클래스 디렉터리는 빌드 시스템별 `target/classes` 또는 `build/classes/java/main`. `run-batch-job`은 머지 결과를 **정확히 `server_dir/server-coverage.exec`**에 쓴다.

**Usage**
```bash
# 커버리지 루프 (run-tests Phase 1 상당)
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
1. `docker compose config`로 `batch` 서비스의 `JAVA_TOOL_OPTIONS` env 치환 여부와 `profiles: [batch]`를 사전 검사(`check_compose_java_tool_options` 확장). 실패 시 즉시 종료.
2. `docker compose up -d` (DB·WireMock 등 인프라만) + `docker compose build batch`.
3. `docker/jacoco-output/batch-*.exec` 삭제(이전 실행 잔재 제거).
4. 테스트 JVM에 시스템 프로퍼티 전달:
   - `test.run.id`, `test.db.*`, `test.wiremock.url`(기존 `build_sys_props` 재사용)
   - `test.batch.launcher=docker`(또는 `local`), `test.batch.launch-argv=<JSON 배열>` (예: `["docker","compose","-f","docker/docker-compose.yml","-p","<name>","run","--rm"]` — 공백 포함 경로 안전), `test.batch.jacoco-opts=-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec,append=false,includes=<pkg>.*`
   - **병렬도**: `--batch-parallelism N`을 JUnit 설정 파라미터 `-Djunit.jupiter.execution.parallel.config.fixed.parallelism=N`으로 **변환해 전달**한다(JUnit Platform은 시스템 프로퍼티를 `junit-platform.properties`보다 우선하는 configuration parameter로 읽는다). `test.batch.parallelism`이라는 별도 프로퍼티는 두지 않는다.
5. JUnit 실행(`build_test_command` 재사용). 실행 건수 0이면 실패(공허한 green 방지, 기존 규칙).
6. `jacoco merge docker/jacoco-output/batch-*.exec --destfile <server_dir>/server-coverage.exec` 후 `generate_report` 재사용. 머지 대상 0개면 "배치가 한 번도 실행되지 않음"으로 실패.
7. **잔존 검사(누수 게이트)**: `docker ps -a --filter label=bbtg.run=<RUN_ID>` 결과가 비어야 한다. 잔존이 있으면 `docker rm -f`로 정리한 뒤 **실패**로 보고한다(테스트 자원 정리 지침). `run-batch-job` 자체도 SIGINT/SIGTERM `trap`에서 같은 필터로 정리한다.

**산출물**: `.bbtg/artifacts/batch-runs/{RUN_ID}/{tid}.json`(`args`, `exit_code`, `started_at`, `ended_at`, `stdout_tail`(200줄), `exec_bytes`, `container`), `.bbtg/artifacts/batch-runs/{RUN_ID}/summary.json`(`runs`, `total_seconds`, `avg_seconds`, **`max_concurrency`** — 모든 실행의 `[started_at, ended_at)` 구간을 시간순으로 스윕해 동시에 열린 구간의 최댓값; §11 비용 측정과 E2E-B3·B4의 병렬도·비겹침 검증에 쓰인다), `.bbtg/artifacts/coverage/`(기존 포맷).

**단일 실행 모드와 `--no-coverage`**: `--launch -- <args>`는 배치 1회를 실행하고 exit code·stdout 꼬리를 출력한다(진단·수동 재현). `--no-coverage`는 커버리지 모드에서 JaCoCo 주입·머지·리포트를 생략한다 — `assess-mutation`의 `--test-cmd`가 쓴다(§4.10).

**이번 릴리스에서 제외하는 옵션(후속)**: 로컬 런처 모드(`--launcher local`, `java -jar` 직접 실행), 단일 exec 모드(`--single-exec`, `append=true`), 메타 이력 정리(`--purge-meta-older-than`). 미검증 CLI를 노출하지 않기 위해 코드·도움말·문서 모두에서 제외하고, `BatchLauncher`는 Docker 전략만 구현한다(요구사항명세 REQ-041~043).

**selftest**: Docker 없이 로컬 `java -cp` 더미 main으로 (a) 실행별 exec 생성·머지, (b) exit code 수집, (c) 타임아웃 → 강제 종료 → 컨테이너 이름 기반 정리 호출(가짜 `docker` 셸 스텁으로 호출 인자 검증), (d) 잔존 검사 로직(가짜 `docker ps` 출력 주입), (e) 병렬도 → JUnit 설정 파라미터 변환, (f) 공백 포함 compose 경로의 argv JSON 처리. JDK 없으면 (a)(b)만 skip.

### 4.3 신설 — `skills/generate-batch-tests/SKILL.md`

**역할**: 배치용 LLM 오케스트레이션 지시서. `generate-tests/SKILL.md`에서 HTTP 전용 절차(RestAssured, 인증 인터셉터 체인, OTEL baggage 격리, `mutate-red-params`, API 스펙 교차 검증)를 빼고 배치 고유 규칙을 넣는다. 공통 규칙(Core Principle, `.bbtg/references/` DDL 활용, Step 0.5 기존 자산 스캔, Step 4 유의미성 규칙, Step 5 정적 검증)은 **중복 서술하지 않고 `generate-tests/SKILL.md`의 해당 절을 참조**한다.

**파이프라인**

| Step | 실행 | 비고 |
|---|---|---|
| Pre-Step | `prepare-test-env` → `docker/` 생성 | `batch` 섹션(§4.7)대로 compose에 `batch` 서비스·볼륨 추가. **메타 스키마 provisioning 표(§4.7)대로 DDL 처리** |
| B0 | `inspect-batch --job <name>` | Fast Path: `batch-map/{Job}.json` 있으면 재사용 |
| B0.5 | `scan-test-assets --path . --entry "batch settlementJob"` | 기존 배치 테스트 중복·규약(`@Tag`, 접미사) 확인(§4.8) |
| B1 | `inspect-stack` | 기존 |
| B2 | `plan-tests --entry-kind batch --batch-map <json>` | Happy / Invalid Input / Error / **Skip Path** 케이스 |
| B3 | `dependency-map --entry-kind batch --batch-map <json>` → `find-external-calls --file <Processor/Writer> --method <m> --include-di-analysis` → `inspect-batch --job <name> --external-calls <fec.json>`(external_isolation 확정) ∥ `derive-test-data --dependency-map .bbtg/artifacts/dependency-map/{Job}.md` | `derive-test-data`는 dependency-map 산출물 이후 |
| B4 | 테스트 코드 생성 | `{JobNamePascal}BatchBlackBoxTest.java`, `BatchLauncher.java`·`BatchMeta.java`(프로젝트당 1회), `sql/{job-kebab}-{setup,teardown}.sql`, `wiremock/{job-kebab}-{external}-{scenario}.json` |
| B5 | `check-test-code --profile batch --batch-map <json> --java-file … --wiremock-dir … --sql-dir …` | §4.6 |
| B6 | `run-batch-job` 커버리지 루프 → `assess-coverage --dependency-map` → `assess-mutation` | `run-tests/SKILL.md`의 Phase 2~4를 참조하되 Phase 1만 `run-batch-job`으로 대체 |

**배치 고유 생성 규칙(B4)**
1. **exit code 단독 단언 금지.** 모든 케이스가 O2(메타테이블 STATUS) 또는 Runner는 O3(업무 테이블)를 함께 단언한다.
2. **자기 실행 식별**은 `batch-map.launch.identity_param`을 **권위 있는 식별자**로 쓴다(§5.3). `BatchMeta.findExecutionByParam(jobName, paramName, value)`가 `BATCH_JOB_EXECUTION_PARAMS`를 5.x/6.x 컬럼 구성 양쪽으로 조회해 `JOB_EXECUTION_ID`를 얻고, 단언은 `BATCH_JOB_EXECUTION`/`BATCH_STEP_EXECUTION`만 대상으로 한다. 시각 조건은 쓰지 않는다. 후보가 0건이면 **최대 10초 bounded polling**(비동기 커밋 지연 대비) 후 "실행이 메타에 기록되지 않음"으로 실패, 2건 이상이면 "식별 파라미터 중복"으로 실패한다(둘 다 진단 메시지에 Job 이름·파라미터·값 포함).
3. **병렬 어노테이션**은 `batch-map.parallel_safety`와 §5.1의 **대칭 락 규칙**을 따른다.
4. **URL 프리픽스**: `external_isolation.mode == url_prefix`면 `url_properties`의 각 키를 `--<key>=http://wiremock:8080/t/<tid>` 로 실행 args에 추가하고, 스텁은 `urlPathPattern: "/t/<tid>/…"`. WireMock 스텁 JSON은 `${TID}` 플레이스홀더 치환(기존 관행).
5. **Skip Path**: `fault_tolerance.skip`에 해당하는 예외를 유발하는 입력 1건을 섞은 데이터로 실행 → `STATUS=COMPLETED` AND `PROCESS_SKIP_COUNT(또는 READ/WRITE)=1` AND 나머지 행 처리 확인. skip 한도 초과 케이스는 `STATUS=FAILED`.
6. **재실행/재시작 금지 케이스**: 같은 identifying 파라미터로 재실행하면 `JobInstanceAlreadyCompleteException`이 나는 것은 Spring Batch 계약이므로 테스트하지 않는다.
7. **타임아웃 필수**: `BatchLauncher.launch(tid, args, Duration)`. 미지정 금지(B5가 검사).
8. **Runner Error Path**: `exit_code.generator == "none"`이면 비0 exit code를 기대하지 않고 O3로만 실패를 판정한다.

**`BatchLauncher` 지원 클래스(테스트 소스에 생성, 내부 클래스 import 없음)** — 명령은 문자열 분할이 아니라 **argv JSON 배열**로 받고, Docker/로컬을 별도 전략으로 모델링한다.

```java
final class BatchLauncher {
    record Result(int exitCode, String stdout, String stderr, Duration elapsed) {}

    static Result launch(String tid, List<String> appArgs, Duration timeout) throws IOException, InterruptedException {
        String kind = System.getProperty("test.batch.launcher", "docker");                 // docker | local
        List<String> argv = Json.readStringArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]"));
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        String runId = System.getProperty("test.run.id", "local");
        String containerName = "bbtg-" + runId + "-" + tid;

        ProcessBuilder pb;
        if ("docker".equals(kind)) {
            List<String> cmd = new ArrayList<>(argv);                                        // … run --rm
            cmd.addAll(List.of("--name", containerName, "--label", "bbtg.run=" + runId,
                               "-e", "JAVA_TOOL_OPTIONS=" + jacoco, "batch"));
            cmd.addAll(appArgs);
            pb = new ProcessBuilder(cmd);
        } else {                                                                            // local: ["java","-jar","target/app.jar"]
            List<String> cmd = new ArrayList<>(argv);
            cmd.addAll(appArgs);
            pb = new ProcessBuilder(cmd);
            pb.environment().put("JAVA_TOOL_OPTIONS", jacoco);
        }
        Instant started = Instant.now();
        Process p = pb.start();
        StreamDrain out = StreamDrain.start(p.getInputStream());                             // 별도 스레드 드레인 (파이프 버퍼 교착 방지)
        StreamDrain err = StreamDrain.start(p.getErrorStream());
        if (!p.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS)) {
            p.destroyForcibly();                                                            // 클라이언트 프로세스만 죽는다 →
            if ("docker".equals(kind)) dockerRemove(containerName);                          // 컨테이너는 이름으로 직접 제거
            throw new AssertionError("batch timeout after " + timeout + ": " + appArgs + " (container " + containerName + " removed)");
        }
        return new Result(p.exitValue(), out.join(), err.join(), Duration.between(started, Instant.now()));
    }

    private static void dockerRemove(String name) throws IOException, InterruptedException {
        new ProcessBuilder("docker", "rm", "-f", name).inheritIO().start().waitFor(30, TimeUnit.SECONDS);
    }
}
```

`destroyForcibly()`는 호스트의 `docker compose` 클라이언트만 SIGKILL하고 데몬 쪽 컨테이너는 계속 돌기 때문에, 타임아웃 경로는 **반드시 컨테이너 이름으로 `docker rm -f`**를 수행한다(§8). 이 동작은 `run-batch-job/selftest.py` (c)와 E2E-B9가 고정한다.

**실행 모드는 Docker만 지원한다**(이번 릴리스). 위 코드의 `local` 분기는 후속 릴리스용 설계 메모이며 이번 구현에는 포함하지 않는다(§4.2 "제외하는 옵션"). `BatchLauncher`·`BatchMeta` 템플릿 소스는 `skills/generate-batch-tests/templates/BatchLauncher.java`·`BatchMeta.java`에 두고 SKILL.md가 이를 참조한다 — `run-batch-job/selftest.py`가 같은 파일을 `javac`로 컴파일해 명령 조립·드레인·타임아웃 정리를 검증한다(JDK 없으면 SKIP 표시).

### 4.4 확장 — `dependency-map --entry-kind http|batch|runner --batch-map <json>`

- 현재 `--file`은 `required=True`다. `--entry-kind`(기본 `http`)를 추가하고 `--file`을 `required=False`로 바꾼 뒤 **후검증**으로 `http`면 `--file` 필수, `batch|runner`면 `--batch-map` 필수를 강제한다. 기본값 경로의 동작은 현재와 동일하다.
- `batch|runner`에서는 `--batch-map` JSON의 `steps[].{reader,processor,writer}.{class,start_method}` 또는 `runner.start_method`를 시작 메서드 집합으로 쓰고, `extract_endpoints`·`detect_interceptor_coverage`는 호출하지 않는다.
- 산출물 헤더에 Job/Step 구조 요약을 넣고, 본문은 기존 포맷(`[DI] Class.method`, `[Mapper]`/`[Repository]` DAO 라인, 테이블 요약)을 그대로 쓴다 → `assess-coverage --dependency-map`과 `derive-test-data`가 같은 파서로 읽는다.
- 산출물 파일명: `dependency-map/{JobName}.md`(Step 단위 분할은 하지 않는다 — 커버리지 판정이 Job 단위이므로).

### 4.5 확장 — `plan-tests --entry-kind batch --batch-map <json>` (+ `lib/collect-key-params`)

- 현재 `--file`/`--method`가 모두 `required=True`이고 내부에서 `collect-key-params`를 subprocess로 `--file`/`--method` 기준 호출한다. `--entry-kind`(기본 `http`) 추가 + 후검증(`batch`면 `--batch-map` 필수, `--file`/`--method`는 `batch-map`의 Processor/Tasklet 시작 메서드로 자동 결정).
- `collect-key-params/cli.py`의 taint 소스 확장(**이 스킬이 가장 큰 변경 지점**). 메커니즘은 세 갈래다.
  1. **메서드 파라미터 taint(기존 로직 재사용)**: 시작 메서드가 `ItemProcessor.process(Order item)`이면 `item`이 현재 Controller 핸들러의 DTO 파라미터와 같은 위치의 taint 소스다. 기존 getter-chain 추적(`_extract_tainted_accessors`)이 `item.getAmount()` → `if (…>= 100000)`을 **BRANCH_CONDITION**으로, `mapper.find(item.getPartnerId())`를 **DB_WHERE**로 분류한다. 새 코드 없음. 이 축의 "Invalid Input"은 요청이 아니라 setup SQL의 데이터 값으로 주입된다(`via_internal_transform`과 같은 처리). Tasklet은 `execute(contribution, chunkContext)`라 파라미터 taint가 없고 아래 2·3만 적용된다.
  2. **JobParameter/args 소스(신규 패턴 매처)**: `@Value("#{jobParameters['x']}")`가 붙은 **클래스 필드**를 taint 변수로 등록하고 메서드 본문의 필드 참조를 추적한다(현재는 메서드 파라미터만 소스로 보므로 필드 소스 등록이 새 코드). 추가 매처: `jobParameters.getString|getLong|getDate|getDouble("x")`, `chunkContext…getJobParameters().get("x")`, Runner의 `args[i]`, `ApplicationArguments.getOptionValues("k")`/`containsOption("k")`. HTTP 소스 패턴(`@RequestParam`, `request.getParameter`)은 건드리지 않는다(기존 selftest 91케이스가 게이트).
  3. **Reader WHERE 컬럼(batch-map 입력)**: `collect-key-params`가 SQL을 다시 파싱하지 않고 `--batch-map`의 `steps[].reader.input_tables[].where_columns`와 `where_bound_to`를 읽어, JobParameter에 바인딩된 컬럼은 그 파라미터의 **DB_WHERE** 사용처로, 리터럴 조건(`status='PAID'`)은 입력 테이블 축의 Happy/Error 케이스 근거(`ORDERS.status ∈ {PAID} → happy, 그 외 → 미처리`)로 변환한다.
  각 소스는 `InputAxis`로 정규화되어 기존 RED/YELLOW/WHITE 분류기에 들어간다.
- 케이스 접두사: Happy Path / Invalid Input / Error Path + **Skip Path**(신규, `fault_tolerance` 근거). `summary`에 `Skip Path` 키 추가.
- 기대값 필드: HTTP의 상태코드 대신 `expected.job_status`(COMPLETED/FAILED), `expected.step_counts`(read/write/skip 중 결정 가능한 것만), `expected.exit_code`(Runner에 `generator != none`일 때만).
- Bean Validation 반영은 JobParameters에 해당 없음 → `batch`에서는 DTO 제약 단계를 건너뛰고 그 사실을 cross-check warnings에 적는다. `--http-method` 자동 감지는 `http`에서만 수행한다.

### 4.6 확장 — `check-test-code --profile http|batch [--batch-map <json>]`

현재 인자는 `--java-file`(필수)·`--wiremock-dir`·`--sql-dir`·`--internal-package`다. `--profile`(기본 `http`)과 `--batch-map`(선택)을 추가한다. `http`는 현재 규칙 그대로. `batch` 프로파일은 다음을 추가·대체한다.

| 규칙 | 내용 | 종류 |
|---|---|---|
| BB1 | `org.springframework.batch.test.*`, `@SpringBatchTest`, `JobLauncherTestUtils`, `JobLauncher`, `JobOperator`, `JobRepository` import 금지 (인프로세스 실행 = 화이트박스) | 위반 |
| BB2 | 테스트 메서드가 `exitCode()`만 단언하고 `BatchMeta`/`BATCH_JOB_EXECUTION`/업무 테이블 조회가 없음 | 위반 |
| BB3 | `BatchLauncher.launch(`에 `Duration` 인자 없음 또는 `Duration.ofMinutes(10)` 초과 | 위반 |
| BB4 | `--batch-map` 지정 시: §5.1 대칭 락 규칙에 맞는 `@ResourceLock("table:…", mode=…)`가 클래스에 없음 | 위반 |
| BB5 | `--batch-map`의 `external_isolation.mode == url_prefix`인데 WireMock 스텁 JSON `urlPathPattern`에 `/t/${TID}` 프리픽스 없음 | 위반 |
| BB6 | 로그 문구(`stdout().contains("…Exception…")`)를 단언 | 경고 |
| BB7 | `--batch-map`의 `exit_code.generator == none`인 Runner에 비0 exit code를 기대하는 단언 | 경고 |
| — | RestAssured 필수·`_SETUP_HTTP_MARKERS` 기반 B8 HTTP 분기는 `batch`에서 비활성 | 대체 |

기존 금지 키워드(`@MockBean`, `mockStatic`, `stubFor(` 등)·내부 import 금지·SQLSPLIT·항상 참 단언 검사는 두 프로파일 공통이다.

### 4.7 확장 — `prepare-test-env` `batch` 섹션

- 탐지: `spring-batch-core`/`spring-boot-starter-batch`, `spring-cloud-starter-task` 의존성, `CommandLineRunner`/`ApplicationRunner` 구현 클래스 존재, `spring.batch.jdbc.initialize-schema` 설정값.
- **1차 지원 DB 매트릭스**(기존 `detect_database`의 `type` 기준):

  | DB type | compose 서비스 | Spring Batch 스키마 리소스(jar 내부) | `BatchMeta` 컬럼 탐지 | 격리수준 권고 |
  |---|---|---|---|---|
  | mysql | `mysql:8` | `org/springframework/batch/core/schema-mysql.sql` | JDBC `DatabaseMetaData.getColumns` | `READ_COMMITTED`(REPEATABLE READ 갭락 회피) |
  | mariadb | `mariadb:11` | `schema-mariadb.sql` | 동일 | `READ_COMMITTED` |
  | postgresql | `postgres:16` | `schema-postgresql.sql` | 동일 | 기본값 유지(이미 READ COMMITTED) |
  | h2 / oracle / 기타 | — | — | — | **1차 비지원**: 산출물 `batch.supported=false` + 경고. 생성은 진행하되 메타 스키마·compose는 사용자가 채운다 |

  `BatchMeta`는 `INFORMATION_SCHEMA`가 아니라 JDBC `DatabaseMetaData`로 컬럼 존재를 확인한다(방언 중립, Oracle 호환).
- **메타 스키마 provisioning 표**(`schema_init.effective`는 설정값과 DB 종류로 계산):

  | `spring.batch.jdbc.initialize-schema` | 외부 DB(mysql/mariadb/postgresql) | 처리 |
  |---|---|---|
  | `always` | 앱이 기동 시 생성 | provisioning 불필요. 단 `docker/init-db/`에 넣어도 무해(IF NOT EXISTS) |
  | `embedded` (**Boot 기본값**) 또는 미설정 | 외부 DB에는 생성되지 않음 | **provision_required=true** → Pre-Step이 `01-spring-batch-schema.sql` 추가 |
  | `never` | 생성되지 않음 | provision_required=true |

  provisioning 명령(Pre-Step 지시, 사용 중인 `spring-batch-core` 버전의 jar에서 추출):
  ```bash
  JAR=$(find ~/.m2 -name "spring-batch-core-<ver>.jar" | head -1)   # Gradle 은 ~/.gradle/caches
  unzip -p "$JAR" org/springframework/batch/core/schema-<db>.sql > docker/init-db/01-spring-batch-schema.sql
  ```
- 산출물 `batch` 섹션: `{"present": true, "supported": true, "entry_points": [...], "schema_init": {"configured": null, "effective": "embedded", "provision_required": true, "schema_resource": "schema-mysql.sql"}, "compose_service": "batch", "output_volume": "./batch-output:/batch-output", "jacoco_output_pattern": "batch-*.exec", "isolation_level_for_create": "READ_COMMITTED"}`.
- compose 레시피(`generate-batch-tests` Pre-Step이 참조, DB 접속 env는 `detect_database` 결과로 치환):
  ```yaml
  batch:
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [batch]
    depends_on: { db: { condition: service_healthy }, wiremock: { condition: service_started } }
    environment:
      SPRING_DATASOURCE_URL: ${BBTG_DB_URL}                           # prepare-test-env 산출물의 db.url (컨테이너 내부 호스트명)
      SPRING_BATCH_JOB_ENABLED: "true"
      SPRING_BATCH_JDBC_ISOLATION_LEVEL_FOR_CREATE: ${BBTG_BATCH_ISOLATION:-READ_COMMITTED}
      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}                       # BatchLauncher 가 -e 로 덮어씀
    volumes:
      - ./jacoco-agent:/jacoco
      - ./jacoco-output:/jacoco-output
      - ./batch-output:/batch-output
    entrypoint: ["java", "-jar", "/app/app.jar"]
  ```

### 4.8 확장 — `scan-test-assets --entry "<kind> <name>"`

현재 인자는 `--path`(필수)·`--test-root`·`--endpoint`·`--verify-selection`·`--task`·`--check-duplicate`·`--output`·`--no-save`다. `--endpoint`와 **상호 배타**인 `--entry "<batch|runner> <name>"`을 추가한다. 매핑: 스캔된 테스트 클래스 소스에 `BatchLauncher.launch(` 호출이 있고 args 리터럴에 `spring.batch.job.name=<name>`(batch) 또는 Runner 클래스 단순명/`--mode=` 류 토큰(runner)이 있으면 `query.existing[]`에 `{"class", "entry": "batch settlementJob", "signatures": [...]}`로 돌려준다. `query`는 저장되지 않는 계산 결과이므로 `scan.json` 스키마 버전 상승은 없다. 규약 추론(`conventions.blackbox`)·`--check-duplicate`는 공유한다.

### 4.9 확장 — `derive-test-data --dependency-map <path>`

현재 `--controller <FILE>`은 Controller 파일명에서 `dependency-map/{Controller}_{method}.md`를 유도한다. Job 산출물(`dependency-map/{JobName}.md`)을 읽으려면 산출물 경로를 직접 받는 `--dependency-map <path>` 인자가 필요하다. 파서(`[Mapper]`/`[Repository]`/`[Dao]` 라인 → Mapper XML/Entity 탐색)는 §4.4가 포맷을 유지하므로 그대로 쓴다. 기존 `--controller` 경로는 변경 없음.

### 4.10 무변경 재사용

`inspect-stack`, `find-external-calls`, `assess-coverage`, `assess-mutation`, `troubleshoot-failures`.

`assess-mutation`의 `--restart-cmd`는 코드상 **불투명한 셸 명령으로 실행되어 exit code만 검사**한다(도움말의 "health 대기"는 HTTP 사용 시의 관례일 뿐 내부 가정이 없다). `--build-cmd`·`--restart-cmd`·`--test-cmd`는 모두 필수 인자이고, 기본값으로 dirty 작업 트리를 거부한다. 배치의 완전한 명령 계약:

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
  --file src/main/java/com/example/settle/batch/SettlementProcessor.java --method process --max-mutants 8 \
  --build-cmd "mvn -q -DskipTests package" \
  --restart-cmd "docker compose -f docker/docker-compose.yml -p <name> build batch" \
  --test-cmd "python3 $CLAUDE_PLUGIN_ROOT/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name <name> --test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package com.example.settle --db-url … --db-user … --db-password … --wiremock-url …" \
  --work-dir .
```

dirty 트리 문제는 **생성 산출물을 커밋한 clean 작업 트리에서 실행**하는 것으로 해결한다(E2E는 fixture + `examples/batch/`를 스크래치 git 저장소에 복사·커밋한 뒤 실행 — §9.3). `--allow-dirty`는 쓰지 않는다. **비용**: 뮤턴트당 `mvn package` + 이미지 재빌드 + 스위트 1회(배치 N회 실행). 소요 시간 상한은 요구사항명세 REQ-053이 잠정 40분으로 정하고 첫 측정 후 1회 개정을 허용한다.

`troubleshoot-failures`에 진단 카테고리 2종(`BATCH_INSTANCE_DUP`: `JobInstanceAlreadyCompleteException`, `BATCH_DEADLOCK`: `Deadlock found when trying to get lock` / `could not serialize access`)을 추가하는 것은 **후속**으로 분리하고, 이번 범위에서는 `generate-batch-tests/SKILL.md`에 위 문자열을 수동 진단 힌트로 둔다.

### 4.11 슬래시 커맨드 라우팅

`commands/create.md`: 대상 파일에 `@RestController`/`@Controller`가 없으면 **항상 `inspect-batch --path . --list`를 먼저 실행**(정적 분석이라 수 초)해 그 결과에 대상 파일·Job·Runner가 등재돼 있으면 `generate-batch-tests`를, 아니면 `generate-tests`를 사용하도록 지시한다. 캐시된 `batch-map/index.json`은 라우팅 판정에 쓰지 않는다(stale 위험). 둘 다 해당하지 않거나 둘 다 해당하면 사용자에게 묻는다. `commands/run.md`: 테스트 클래스명이 `*BatchBlackBoxTest`/`*RunBlackBoxTest`면 `run-batch-job`을 쓴다.

---

## 5. 병렬 격리 설계

### 5.1 정적 parallel_safety 판정과 대칭 락 규칙 (`inspect-batch`)

**판정**

| verdict | 조건 |
|---|---|
| `partitioned` | 모든 입력 테이블의 Reader WHERE 컬럼 중 하나 이상이 JobParameter/args에 taint 연결되고, Writer가 그 파티션 외 행을 건드리지 않음(UPDATE/DELETE WHERE에 같은 키 포함 또는 INSERT만) |
| `shared_scan` | Reader가 파티션 키 없이 테이블을 스캔하거나, Writer가 전역 UPDATE/DELETE/TRUNCATE를 수행 |
| `unknown` | Reader가 커스텀 클래스라 SQL을 정적으로 못 읽음, 또는 `split` 플로우. `shared_scan`과 동일하게 보수 처리 + 사유 기록. `--parallel-override partitioned:<key>`로 재판정 가능(override 사실과 지정자는 산출물 `parallel_safety.override`에 남는다) |

**대칭 락 규칙** — JUnit `@ResourceLock`은 **같은 리소스 키를 선언한 테스트끼리만** 조정한다. `shared_scan` 클래스에만 락을 붙이면 같은 테이블을 쓰는 `partitioned` 클래스와는 직렬화되지 않는다. 따라서 Job이 접근하는 **모든 테이블**에 대해 접근 방식에 따라 락 모드를 붙인다.

| Job의 테이블 접근 | 어노테이션 |
|---|---|
| `partitioned` Job이 접근하는 테이블 T | `@ResourceLock(value = "table:T", mode = READ)` — READ끼리는 동시 실행 |
| `shared_scan`/`unknown` Job이 접근하는 테이블 T | `@ResourceLock(value = "table:T", mode = READ_WRITE)` — 그 테이블의 모든 배치 테스트와 상호 배제 |
| 실행 모드 | 두 verdict 모두 클래스에 `@Execution(CONCURRENT)`. 직렬화는 락이 담당 |

이 규칙으로 `settlementJob`(ORDERS READ, SETTLEMENT READ)과 `fullScanJob`(ORDERS READ_WRITE)은 **ORDERS 락으로 자동 직렬화**되고, ORDERS를 쓰지 않는 다른 Job과는 병렬이다. 테이블 키는 대소문자·스키마 접두사를 정규화한 canonical 이름을 쓴다. `check-test-code` BB4가 `batch-map.parallel_safety.tables`와 대조한다.

판정 근거(`reasons[]`)는 산출물에 남아 사용자가 반박·조정할 수 있다. 정적 판정은 **거짓 `partitioned`가 가장 위험**(병렬에서 간헐 실패)하므로, 의심스러우면 `shared_scan`으로 내리는 쪽을 택한다.

### 5.2 WireMock 격리 — 실행별 URL 프리픽스

- `external_isolation.mode == url_prefix`(`find-external-calls`의 `url_properties`가 비어 있지 않음): 각 키를 실행 args로 `--<key>=http://wiremock:8080/t/<tid>`로 오버라이드한다. 스텁은 `"urlPathPattern": "/t/<tid>/rates/.*"`로 매칭한다. HTTP 파이프라인이 URL 프로퍼티를 WireMock으로 바꾸는 것과 **같은 전제**(URL 외부화)이며, OTEL agent가 필요 없다.
- `body_match`(`url_properties` 비어 있고 요청 body/query에 테스트 고유값이 실림): `bodyPatterns`/`queryParameters` 매칭.
- `lock`: 테스트 클래스에 `@ResourceLock("wiremock:<external>", mode = READ_WRITE)`. 해당 외부 시스템을 호출하는 모든 배치 테스트가 직렬화된다(§11 리스크).
- 하드코딩 URL(프로퍼티 없음): HTTP 파이프라인 기존 규칙 그대로 — best-effort면 미검증 범위 명시, 예외 전파면 테스트 불가 사유 기재.

### 5.3 Spring Batch 메타테이블과 식별 파라미터

**식별 파라미터 선택**(`inspect-batch`가 `parameters_contract`로 결정, `launch.identity_param`에 기록):

| `parameters_contract` | identity_param | 비고 |
|---|---|---|
| validator 없음, 또는 미지정 키 허용 | `bbtg.tid` **주입**(identifying String) | 기본 경로 |
| 미지정 키 거부, `bbtg.tid`가 optional에 있음 | `bbtg.tid` 주입 | SUT가 이미 허용 |
| 미지정 키 거부, 허용 키 중 identifying이며 테스트가 자유 값을 넣을 수 있는 String/Long/Date 키 존재 | **그 키를 고유화**(예: `partnerId=T{RUN_ID}{seq}`), `injected=false` | 그 키가 파티션 키이기도 하면 격리와 식별이 일치 |
| 위 어느 것도 아님 | `identity_param=null`, `parallel_safety.verdict=shared_scan` 강제, 산출물에 "식별 불가 — 같은 파라미터 재실행 시 JobInstanceAlreadyComplete" 경고 | 테스트는 Job당 1회 실행 케이스만 생성하고, 메타 조회는 `JOB_NAME` + 최신 `JOB_EXECUTION_ID`(직렬화 전제) |

- 자기 실행 식별은 `BatchMeta.findExecutionByParam(jobName, identityParam, value)`가 담당한다(§4.3 규칙 2). 5.x는 `BATCH_JOB_EXECUTION_PARAMS(PARAMETER_NAME, PARAMETER_TYPE, PARAMETER_VALUE)`, 6.x는 변경된 컬럼 구성을 `DatabaseMetaData.getColumns`로 확인 후 분기한다(6.x 분기는 합성 스키마 selftest로만 검증, §2.2). **시각 조건은 식별에 쓰지 않는다**(테스트 JVM과 DB 서버의 시계·정밀도 불일치 위험). **단언**은 PARAMS가 아닌 `BATCH_JOB_EXECUTION`/`BATCH_STEP_EXECUTION`만 대상으로 한다.
- 왜 식별 파라미터가 충돌을 막는가: Spring Batch는 `JOB_NAME` + **identifying JobParameters의 해시**(`BATCH_JOB_INSTANCE.JOB_KEY`)로 JobInstance를 식별한다. 실행마다 다른 identifying 값(`bbtg.tid` 또는 고유화한 허용 키)을 주면 JOB_KEY가 달라져 서로 다른 인스턴스가 되므로 `JobInstanceAlreadyCompleteException`과 "같은 인스턴스 동시 생성" 경쟁이 모두 사라진다. 격리수준 설정은 그 경쟁이 아니라 **메타테이블 INSERT 자체의 락 경합**(시퀀스·갭락)만 다룬다.
- 동시 launch 교착 완화: compose 레시피에 `SPRING_BATCH_JDBC_ISOLATION_LEVEL_FOR_CREATE=READ_COMMITTED`를 명시한다(Spring Batch 문서가 SERIALIZABLE 기본과 READ_COMMITTED 대안을 모두 인정). `BATCH_JOB_SEQ`/`BATCH_JOB_EXECUTION_SEQ` 시퀀스 테이블 경합은 `@ResourceLock("table:…")`으로 직렬화되지 않으므로 §11 리스크로 둔다. 교착이 재현되면 **사람이** 그 Job을 `--parallel-override shared_scan`으로 내리고 사유를 기록한다(자동 강등은 하지 않는다 — flaky를 판정 규칙으로 굳히는 역효과).
- 메타테이블은 teardown에서 **삭제하지 않는다**(실행 이력 자체가 관측 대상이고, 식별 파라미터로 격리된다). 오래된 이력 정리 옵션은 후속 릴리스(§4.2 "제외하는 옵션").

### 5.4 JaCoCo exec

- 실행별 `destfile=/jacoco-output/batch-<tid>.exec,append=false`. 종료 후 `jacoco merge`.
- JaCoCo `FileOutput`은 `FileChannel.lock()`으로 JVM 간 append를 직렬화하지만, macOS Docker bind mount의 파일락 신뢰성이 낮으므로 실행별 파일만 지원한다. 단일 파일(`append=true`) 모드는 후속 릴리스(§4.2 "제외하는 옵션").

### 5.5 컨테이너 자원

- `docker compose run --rm --name bbtg-<RUN_ID>-<tid>`로 컨테이너 이름을 고정해 타임아웃 시 직접 제거하고(§4.3), `--label bbtg.run=<RUN_ID>`로 §4.2의 잔존 검사·정리를 **이 실행이 만든 것만** 대상으로 한다.
- JUnit 병렬도는 `run-batch-job --batch-parallelism N`(기본 2 — JVM 기동 비용이 HTTP 호출보다 크다)이 `junit.jupiter.execution.parallel.config.fixed.parallelism` 설정 파라미터로 전달한다(§4.2 동작 4).

---

## 6. 데이터 흐름 (Job 1개 기준)

```
SettlementJobConfig.java ──inspect-batch──▶ batch-map/settlementJob.{md,json}
   │   (Step/Reader/Processor/Writer, parameters_contract → identity_param, 입력·출력 테이블, parallel_safety, schema_init, exit_code)
   ├──dependency-map --entry-kind batch──▶ dependency-map/settlementJob.md      (기존 포맷)
   ├──plan-tests --entry-kind batch──▶ test-plan/settlementJob.md + key-params/settlementJob.json
   │        (Happy/Invalid Input/Error/Skip Path; 입력축: job_parameter·program_arg·input_table·property)
   ├──find-external-calls (Processor/Writer 시작 메서드)──▶ url_properties
   │        └──inspect-batch --external-calls──▶ batch-map 의 external_isolation 확정
   └──derive-test-data --dependency-map dependency-map/settlementJob.md──▶ sql/settlement-job-{setup,teardown}.sql
          │
          ▼ Step B4 (LLM)
   SettlementJobBatchBlackBoxTest.java + BatchLauncher.java + BatchMeta.java + sql/ + wiremock/
          │
          ▼ Step B5 check-test-code --profile batch --batch-map batch-map/settlementJob.json
          │
          ▼ Step B6 run-batch-job (커버리지 모드)
   docker compose up -d (db, wiremock) → JUnit 실행(-Djunit…fixed.parallelism=2) → 테스트마다
      docker compose run --rm --name bbtg-R-T0001 --label bbtg.run=R -e JAVA_TOOL_OPTIONS=-javaagent:…batch-T0001.exec batch \
        --spring.batch.job.name=settlementJob partnerId=T0001 bbtg.tid=T0001 \
        --settlement.rate-url=http://wiremock:8080/t/T0001
   → exit code, stdout → batch-runs/R/T0001.json ; jacoco-output/batch-T0001.exec
          │
          ▼ jacoco merge → <server_dir>/server-coverage.exec → generate_report(common_lib/coverage_tools)
          ▼ assess-coverage --dependency-map dependency-map/settlementJob.md
          ▼ assess-mutation (--restart-cmd "docker compose build batch")
          ▼ 잔존 검사: docker ps -a --filter label=bbtg.run=R → 비어 있어야 함
```

**산출물 네이밍**: 테스트 클래스 `{JobNamePascal}BatchBlackBoxTest`, Runner는 `{RunnerClass}RunBlackBoxTest`. SQL `{job-kebab}-{setup,teardown}.sql`, WireMock `{job-kebab}-{external}-{scenario}.json`. HTTP와 충돌하지 않도록 `Batch`/`Run` 접미사를 항상 붙인다. 대상 저장소의 규약(Step 0.5)이 있으면 그것을 우선한다.

---

## 7. 테스트 코드 패턴 (B4 생성 예시 발췌)

`Db`(JDBC 헬퍼)·`WireMockStubs`(스텁 등록/삭제/verify)는 HTTP 파이프라인이 이미 생성하는 지원 클래스와 같은 역할이며, Step 0.5에서 기존 지원 클래스가 발견되면 그것을 재사용한다. `BatchLauncher`·`BatchMeta`만 배치 전용 신규다.

```java
@Tag("blackbox")
@Execution(CONCURRENT)
@ResourceLock(value = "table:ORDERS", mode = ResourceAccessMode.READ)        // partitioned: READ 끼리 동시, fullScanJob 의 READ_WRITE 와는 배제
@ResourceLock(value = "table:SETTLEMENT", mode = ResourceAccessMode.READ)
class SettlementJobBatchBlackBoxTest {
    private static final String RUN_ID = System.getProperty("test.run.id", "%06x".formatted(ThreadLocalRandom.current().nextInt(0xFFFFFF)));
    // 타임아웃은 launch(...) 인자에 리터럴로 쓴다 — check-test-code BB3 는 호출 인자 안의 Duration.ofX(N) 만 인식한다
    // tid 는 BatchLauncher.nextTid() 가 JVM 전역으로 발급한다 — 클래스별 카운터를 두면 동시에 도는 다른 클래스와 컨테이너 이름·exec 파일이 충돌한다
    private String tid() { return BatchLauncher.nextTid(); }

    @Test
    void happyPath_paidOrders_settled() throws Exception {
        String tid = tid();
        String partnerId = "P" + tid;
        Db.execute(load("sql/settlement-job-setup.sql"), Map.of("PARTNER_ID", partnerId, "TID", tid));   // ORDERS 3건 PAID, 1건 CANCELLED
        String stubId = WireMockStubs.register(load("wiremock/settlement-job-rate-success.json").replace("${TID}", tid));
        try {
            BatchLauncher.Result r = BatchLauncher.launch(tid, List.of(
                "--spring.batch.job.name=settlementJob", "partnerId=" + partnerId, "bbtg.tid=" + tid,
                "--settlement.rate-url=http://wiremock:8080/t/" + tid), Duration.ofMinutes(3));

            BatchMeta.Execution exec = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", tid);   // identity_param
            assertEquals("COMPLETED", exec.status());                                                   // O2
            assertEquals(0, r.exitCode());                                                               // O1 (O2 와 함께)
            BatchMeta.Step step = exec.step("settleStep");
            assertEquals(3, step.readCount());  assertEquals(3, step.writeCount());  assertEquals(0, step.processSkipCount());
            assertEquals(3, Db.count("SELECT COUNT(*) FROM SETTLEMENT WHERE partner_id = ?", partnerId));              // O3
            assertEquals(new BigDecimal("13500.00"), Db.decimal("SELECT amount_krw FROM SETTLEMENT WHERE order_id = ?", tid + "-1"));
            WireMockStubs.verifyCount(3, "/t/" + tid + "/rates/USD");                                   // O4
        } finally {
            WireMockStubs.remove(stubId);
            Db.execute(load("sql/settlement-job-teardown.sql"), Map.of("PARTNER_ID", partnerId));
        }
    }

    @Test
    void skipPath_rateUnavailable_oneSkipped() throws Exception { /* STATUS=COMPLETED, PROCESS_SKIP_COUNT=1, WRITE_COUNT=2 */ }

    @Test
    void errorPath_missingPartnerId_jobFails() throws Exception { /* STATUS=FAILED (validator 거부는 launch 실패 → 메타 미기록 → findExecutionByParam 가 0건 보고 → 기대: 실패 사유 분류). exit code 는 단언하지 않음 (generator: none) */ }
}
```

---

## 8. 에러 처리

| 상황 | 처리 |
|---|---|
| exit code 0 + Job FAILED | 설계상 정상(Boot 기본). 테스트는 항상 O2를 단언. `check-test-code` BB2가 exit code 단독 단언을 차단 |
| 배치 타임아웃 | `BatchLauncher`가 `destroyForcibly()`(클라이언트) + **`docker rm -f bbtg-<RUN_ID>-<tid>`**(컨테이너) 후 `AssertionError`. `run-batch-job`은 스위트 종료 후와 SIGINT/SIGTERM trap에서 `--filter label=bbtg.run=<RUN_ID>`로 잔존을 검사·정리하고 잔존 발견은 **실패**로 보고 |
| `JobParametersValidator`가 `bbtg.tid` 거부 | §5.3 표대로 허용 키를 고유화하거나, 불가 시 `shared_scan` + 1회 실행 케이스로 축소하고 사유 기록 |
| `JobInstanceAlreadyCompleteException` | 식별 파라미터 고유화로 원천 차단. 발생 시 지시서의 수동 진단 힌트 |
| 메타 스키마 부재 (`embedded`/미설정/`never` + 외부 DB) | `prepare-test-env`가 `provision_required=true` 산출 → Pre-Step에서 `init-db/01-spring-batch-schema.sql` 추가 지시(§4.7 표). 비지원 DB면 경고 후 사용자 처리 |
| 식별 파라미터로 실행 0건 / 2건 이상 | `BatchMeta`가 10초 bounded polling 후 실패("메타 미기록" — validator 거부·launch 실패·스키마 부재 중 하나) / 즉시 실패("식별 중복") |
| URL 프리픽스 불가(하드코딩 URL) | HTTP 기존 규칙 (a) best-effort → 미검증 명시, (b) 전파 → 테스트 불가 사유 기재 |
| 동시 launch 교착 | `READ_COMMITTED` 명시. 재현 시 사람이 `--parallel-override shared_scan` + 사유 기록 |
| JUnit 실행 건수 0 | 기존 규칙대로 green 아님(실패) |
| exec 머지 대상 0개 | "배치 미실행"으로 실패 — `run-batch-job`이 사전에 `docker compose config`로 `batch` 서비스의 `JAVA_TOOL_OPTIONS` env 치환을 검사했으므로 남는 원인은 테스트가 `BatchLauncher`를 거치지 않은 것 |
| `inspect-batch`가 Job을 0건 탐지 | 사용자 지정 파일에 `JobBuilder`가 없음 → 4.x `JobBuilderFactory`면 "미지원(4.x)" 명시, 아니면 Runner 탐지로 폴백 후 그래도 없으면 명시적 실패 |

---

## 9. 테스트 전략 (이 저장소의 검증)

### 9.1 fixture — `tests/springboot-batch` (신설)

Maven, Spring Boot 3.2.x, Spring Batch 5.1.x, Java 17, MySQL 8, `spring.batch.jdbc.initialize-schema` **미설정**(Boot 기본 `embedded` → provisioning 경로를 실제로 탄다). 프로젝트 하나에 다음을 포함한다.

| 구성 | 목적 |
|---|---|
| `settlementJob` — `DefaultJobParametersValidator(required=[partnerId], optional=[bbtg.tid])`; Reader `ORDERS WHERE partner_id = #{jobParameters['partnerId']} AND status='PAID'`(chunk 100) → Processor: 금액 ≥ 100,000 수수료 분기 + 외부 환율 API(`RateClient`, `@Value("${settlement.rate-url}")`) → Writer `SETTLEMENT` INSERT; `faultTolerant().skip(RateUnavailableException.class).skipLimit(10)` | `partitioned`, `bbtg.tid` 허용 경로, URL 프리픽스, Skip Path, 메타 단언 |
| `fullScanJob` — Reader `ORDERS WHERE status='PENDING'`(파티션 키 없음) → Writer `UPDATE ORDERS SET status='EXPIRED'`; validator 없음 | `shared_scan`, ORDERS READ_WRITE 락, `bbtg.tid` 주입 기본 경로 |
| `strictJob` — `DefaultJobParametersValidator(required=[asOfDate], optional=[dryRun])`로 미지정 키 거부(Spring Batch는 optional 키가 비어 있으면 미지정 키 검사를 건너뛴다 — 구현 중 확인, §13.5); Reader `LEDGER WHERE as_of = #{jobParameters['asOfDate']}` | **엄격 validator 경로**: `identity_param=asOfDate(injected=false)`, 파티션 키 = 식별 키 |
| `legacyJob` — Reader가 커스텀 `LegacyOrderReader implements ItemReader<Order>`(JDBC 직접 사용, SQL이 정적으로 보이지 않음) → Writer `ORDERS` UPDATE | **`unknown` 판정 경로** + `--parallel-override shared_scan` 재지정(E2E-B12). 별도 변형 fixture를 두지 않고 같은 fixture의 4번째 Job으로 둔다 |
| `PurgeRunner implements ApplicationRunner` — `--mode=purge|dry-run` 옵션 분기, `ExitCodeGenerator` 구현(실패 시 2) | Runner 탐지, args 축, exit code generator 탐지 |
| `db/init-schema.sql`(ORDERS, SETTLEMENT, LEDGER) | DDL 참조. Spring Batch 스키마는 **포함하지 않음**(provisioning이 채워야 함) |

**디렉터리 구조** — 기존 `tests/springboot-mybatis`와 같은 **독립 Maven 프로젝트**(부모 POM 공유 없음, fixture 간 의존성 충돌 없음):

```
tests/springboot-batch/
├── pom.xml                       # spring-boot-starter-parent 3.2.x, spring-boot-starter-batch, mybatis-spring-boot-starter, mysql-connector-j, rest-assured 미포함
├── db/init-schema.sql            # ORDERS, SETTLEMENT, LEDGER (Spring Batch 스키마 미포함 — provisioning 대상)
└── src/main/java/com/example/settle/
    ├── SettleApplication.java
    ├── batch/SettlementJobConfig.java      # settlementJob (+ DefaultJobParametersValidator)
    ├── batch/FullScanJobConfig.java        # fullScanJob
    ├── batch/StrictJobConfig.java          # strictJob
    ├── batch/LegacyJobConfig.java          # legacyJob (+ batch/LegacyOrderReader.java 커스텀 Reader)
    ├── batch/SettlementProcessor.java
    ├── runner/PurgeRunner.java             # ApplicationRunner + ExitCodeGenerator
    ├── external/RateClient.java            # RestTemplate, @Value("${settlement.rate-url}")
    ├── mapper/OrderMapper.java (+ resources/mapper/OrderMapper.xml)
    └── model/Order.java, Settlement.java
```

`src/main/resources/application.yml`에는 `spring.batch.job.enabled: false`(로컬 부팅 시 자동 실행 방지)와 datasource만 두고 `initialize-schema`는 **비워 둔다**. 생성 산출물(`docker/`, `src/test/`, `.bbtg/`)은 fixture에 커밋하지 않는다(기존 fixture와 동일, `.gitignore`).

Spring Batch 6 + Boot 4 실행 fixture는 범위 밖(§2.2).

### 9.2 자동 회귀 (CI 포함)

- **선행 리팩터 게이트**: `common_lib/coverage_tools.py`·`common_lib/sql_tables.py` 이동 후 `server-coverage/selftest.py` 38케이스·`dependency-map/selftest.py` 33케이스·fixture 23케이스 green(동작 보존 증명).
- **하네스 확장**: `tests/run_tests.py`는 현재 `FIXTURES × SKILL_TESTS(7)`을 고정 반복하고 비0 exit를 실패로 본다. fixture 항목에 `"skills"`(실행할 기존 스킬 allowlist — `springboot-batch`는 `inspect-auth` 제외)와 `"pre_cases"`/`"extra_cases"`(케이스 ID·명령·검사 함수·`expect_exit_nonzero`; `pre_cases`는 skills 루프 앞에 실행되어 `batch-map` 산출물을 먼저 만든다)를 추가하고 `✅ <case-id>`로 출력한다. 기존 23건은 기대값 무변경, 신규 17건으로 총 40건(내역은 요구사항명세 부록 A).
- `tests/run_tests.py`에 `springboot-batch` fixture 항목 추가: `inspect-batch --list`(Job 4 · Runner 1; `settlementJob.parallel_safety.verdict == partitioned` & `identity_param.name == bbtg.tid`; `fullScanJob == shared_scan`; `strictJob.identity_param == {asOfDate, injected=false}`; `PurgeRunner.exit_code.generator == "ExitCodeGenerator"`; `schema_init.provision_required == true`), `dependency-map --entry-kind batch`(`[DI] RateClient.getRate`, 테이블 `ORDERS`·`SETTLEMENT`), `plan-tests --entry-kind batch`(접두사에 `Skip Path` 포함, `partnerId` RED), `prepare-test-env`(`batch.present == true`, `supported == true`, `compose_service == "batch"`), `find-external-calls`(`url_properties` ⊇ `settlement.rate-url`), `derive-test-data --dependency-map`(ORDERS·SETTLEMENT 컬럼). 기존 fixture 3개의 기대값은 **변경 없음**(G5).
- selftest 신설 2개(`inspect-batch`, `run-batch-job`) + `check-test-code`에 `tests/validate-fixtures/batch-valid`·`batch-invalid`(BB1~BB5 위반 각 1건 + BB6 경고 1건) 추가 → `tests/run_tests.py`의 check-test-code 케이스 2건 추가.
- `tests/run_selftests.py`는 glob이라 자동 포함. CI `compat-py39`(정규식 폴백)에서도 신설 selftest가 green이어야 한다.

### 9.3 E2E / 수용 테스트 (double-loop 외부 루프)

아래 수용 테스트를 **구현 전에 먼저 작성**한다(red). 실행 환경은 Docker가 있는 로컬(CI는 정적 경로만, 현 정책과 동일). `tests/e2e/batch/run_e2e.py`가 fixture `tests/springboot-batch`와 고정 산출물 `examples/batch/`를 **스크래치 디렉터리에 복사해 `git init`·커밋**한 뒤 실행한다(clean 트리 — `assess-mutation`의 dirty 거부 회피, 저장소 오염 방지). 결과는 `examples/batch/README.md`에 HTTP `examples/`와 같은 형식으로 기록한다. Step B4(LLM 생성)는 스크립트가 검증할 수 없으므로 작성자가 SKILL.md를 따라 진입점 5개의 산출물을 생성해 `examples/batch/`에 고정하고, E2E는 **그 고정 산출물이 계약을 만족함**을 결정론적으로 검사한다("LLM이 항상 그렇게 생성한다"의 증명은 아니다 — README에 명시). `REQ-ID` 열은 요구사항명세의 매트릭스가 권위 있는 원본이다.

| ID | REQ-ID | 수용 테스트 | 검증 방법 |
|---|---|---|---|
| E2E-B1 | (후속) | `tests/springboot-batch`에서 `/bbtg:create`(→ `generate-batch-tests`)를 `settlementJob`에 실행하면 `SettlementJobBatchBlackBoxTest.java`·`BatchLauncher.java`·`BatchMeta.java`·setup/teardown SQL·WireMock 스텁(success/unavailable)·`docker-compose.yml`의 `batch` 서비스·`init-db/01-spring-batch-schema.sql`이 생성된다 | 파일 존재 + `check-test-code --profile batch --batch-map …` PASS |
| E2E-B2 | (후속) | 생성 테스트를 `run-batch-job`으로 실행하면 Happy/Invalid Input/Error/Skip Path 전 케이스 GREEN이고, `assess-coverage --dependency-map`이 `SettlementProcessor`·`RateClient` INSTRUCTION ≥ 70% PASS | `run-batch-job` exit 0, coverage 산출물 |
| E2E-B3 | (후속) | 같은 스위트를 `--batch-parallelism 4`로 **5회** 반복 실행해도 flaky 0건이며, `batch-runs/summary.json`의 실행 구간 겹침 분석에서 최대 동시 실행 수가 4에 도달한다(병렬도 전달 검증) | 5회 GREEN + summary 분석 |
| E2E-B4 | (후속) | `fullScanJob` 테스트가 `@ResourceLock("table:ORDERS", READ_WRITE)`, `settlementJob` 테스트가 `READ`를 갖고, 두 클래스를 동시에 실행했을 때 `batch-runs/`의 실행 구간에서 **fullScanJob 실행과 settlementJob 실행이 겹치지 않는다** | 구간 비겹침 검증 + GREEN |
| E2E-B5 | (후속) | `PurgeRunner`에 `/bbtg:create`를 실행하면 `PurgeRunnerRunBlackBoxTest`가 생성되고 `--mode=purge` Happy, `--mode=bogus` Error Path(exit 2)가 GREEN | 실행 결과 |
| E2E-B6 | (후속) | `assess-mutation`을 `SettlementProcessor.process`에 `--restart-cmd "docker compose build batch"`로 실행하면 UNDETERMINED가 아닌 PASS/FAIL 판정이 나온다(표본 ≥ 6). 총 소요 시간은 plan에서 fixture 측정값으로 정한 상한 이내 | mutation 산출물 + 소요 시간 |
| E2E-B7 | (후속) | 정상 종료 후 `docker ps -a --filter label=bbtg.run=<RUN_ID>`가 비어 있다 | `run-batch-job` 잔존 검사 PASS |
| E2E-B8 | (후속) | 기존 HTTP fixture 3개 23케이스·selftest 13스위트(+ 신설 2)가 GREEN | `tests/run_tests.py`, `tests/run_selftests.py` |
| E2E-B9 | (후속) | **타임아웃 누수**: `Duration.ofSeconds(2)`로 `settlementJob`(환율 스텁에 10초 `fixedDelayMilliseconds`)을 실행하는 진단용 테스트가 `AssertionError`로 실패하고, 직후 `docker ps -a --filter name=bbtg-<RUN_ID>-`가 비어 있으며 `run-batch-job`이 잔존 0을 보고한다 | 실패 + 잔존 0 |
| E2E-B10 | (후속) | **중단 누수**: `run-batch-job` 실행 중 SIGINT를 보내면 trap이 `label=bbtg.run=<RUN_ID>` 컨테이너를 정리하고 비0으로 종료한다 | 잔존 0 + exit ≠ 0 |
| E2E-B11 | (후속) | **엄격 validator**: `strictJob`에 `/bbtg:create`를 실행하면 `identity_param=asOfDate(injected=false)`로 생성되고(`bbtg.tid` 미주입), 테스트가 GREEN이다 | 생성 args에 `bbtg.tid` 없음 + GREEN |
| E2E-B12 | REQ-006, 034 | **unknown 재판정**: `legacyJob`(커스텀 Reader)에서 `verdict=unknown`이 나오고, `--parallel-override shared_scan`을 주면 산출물 `override`에 기록되며 생성 테스트 `LegacyJobBatchBlackBoxTest`가 READ_WRITE 락을 갖고 green이다 | 산출물 + 어노테이션 + 실행 |
| E2E-B13 | (후속) | **스키마 provisioning**: fixture가 `initialize-schema` 미설정인 상태에서 Pre-Step이 `01-spring-batch-schema.sql`을 생성하고, 이것 없이 실행하면 `BatchMeta`가 "메타 미기록"으로 실패한다(음성 대조) | 양성·음성 모두 확인 |
| E2E-B14 | (후속) | **라우팅**: `/bbtg:create src/main/java/.../SettlementJobConfig.java`는 `generate-batch-tests`로, `OrderController.java`는 `generate-tests`로 라우팅된다 | 지시서 선택 로그 |

**완료 정의**: E2E-B1~B14 전부 GREEN + §9.2 자동 회귀 GREEN + 요구사항명세 추적 매트릭스 100%.

---

## 10. 문서·릴리스 영향

- `README.md`/`README.en.md`: 주요 특징에 배치 지원 추가(**"Spring Batch 5.x 런타임 지원, 6.x는 탐지만"** 명시, 지원 DB 매트릭스), 구조 트리에 신설 스킬 3개, 스킬 상세 표, 프로젝트 폴더 구조(`batch-map/`, `batch-runs/`, `docker/batch-output/`), fixture 표에 `springboot-batch`, 셀프테스트 목록(13 → 15), 샘플 산출물에 `examples/batch/`. "인프로세스 `JobLauncherTestUtils` 테스트와는 다른 층"임을 한 문단으로 명시.
- `commands/create.md`·`run.md` 라우팅 문구(§4.11).
- `.claude-plugin/plugin.json`: 버전 1.2.0(기능 추가), keywords에 `spring-batch`, `batch`.
- 이 문서는 `docs/superpowers/specs/`에 두고 README가 `docs/design/`의 기존 두 설계 문서와 함께 링크한다.

---

## 11. 리스크와 반론

| 리스크 | 영향 | 완화 |
|---|---|---|
| 정적 `partitioned` 오판정 → 병렬 간헐 실패 | 신뢰 저하 | 의심 시 `shared_scan`으로 보수 판정, 근거 기록, E2E-B3(병렬도 4 × 5회) |
| Reader가 커스텀 클래스(SQL 정적 추출 불가)인 실제 프로젝트가 많음 | `unknown` 비율 상승 → 대부분 직렬화 | 1차 수용. `--parallel-override`로 사용자 재판정. 비율은 독푸딩에서 측정 |
| 하드코딩 URL 비율이 높으면 `lock` 모드로 외부 시스템 단위 직렬화 | 병렬 효과 소실 | 독푸딩 지표: "직렬화된 배치 테스트 비율", "url_prefix/body_match/lock 분포" 기록 |
| JVM 기동 비용으로 배치 테스트가 HTTP 대비 느림; 뮤테이션은 뮤턴트당 이미지 재빌드 | 커버리지·뮤테이션 루프 시간 | `batch-runs/summary.json`으로 실행·재빌드 시간 측정 → plan에서 표본 수·타임아웃·E2E-B6 상한 확정 |
| 메타 시퀀스 테이블(`BATCH_JOB_SEQ` 등) 경합은 테이블 락으로 직렬화되지 않음 | 병렬 시 간헐 교착 | `READ_COMMITTED` 권고 + 재현 시 수동 강등. 진단 문자열을 지시서에 명시 |
| `BATCH_JOB_EXECUTION_PARAMS` 6.x 분기 헬퍼가 6.x 실측 없이 작성됨 | 6.x에서 자기 실행 식별 실패 | 6.x는 **정적 탐지만 지원**으로 범위 명시(§2.2), 실행 fixture는 후속 |
| `JobParametersValidator`가 엄격한 Job에서 식별 파라미터 부재 | 1회 실행 케이스로 축소 | §5.3 표 마지막 행 + 산출물 경고. E2E-B11로 허용 키 고유화 경로는 검증 |
| `server-coverage` 공용 함수 이동 리팩터가 HTTP 경로를 건드림 | 회귀 | 동작 보존 리팩터를 **별도 선행 커밋**으로 두고 selftest 38케이스 + fixture 23케이스 green 확인 후 진행 |
| `dependency-map`/`plan-tests`/`check-test-code`/`derive-test-data` argparse 변경 | 회귀 | `--entry-kind`/`--profile` 기본값 = 현재 동작, 기존 fixture 기대값 무변경, E2E-B8 |
| 사용자가 Quartz를 직접 언급했는데 1차에서 제외 | 기대 불일치 | §1.1 표에 2차로 명시, 요구사항명세에 Won't(이번) 기록 |

반론으로 "배치는 `JobLauncherTestUtils`로 인프로세스 테스트하는 것이 Spring 공식 권장"이 있다. 맞지만 그것은 Spring 컨텍스트를 테스트가 소유하는 화이트박스이며, bbtg의 존재 이유(배포물 그대로를 바깥에서 검증)와 상충한다. 공식 권장을 대체하는 것이 아니라 **다른 층**의 테스트라고 README에 명시한다.

---

## 12. 구현 추적표 (plan 단계에서 task로 분해)

| # | 항목 | 산출 위치 |
|---|---|---|
| 0 | **선행 리팩터**(동작 보존, 별도 커밋): `server-coverage` 공용 함수 → `common_lib/coverage_tools.py`, `dependency-map`의 SQL/매퍼 해석 함수(`extract_tables_from_sql`, `extract_columns_for_table`, `find_mapper_root`, `find_mybatis_sql`, `_extract_tables_from_jpql`) → `common_lib/sql_tables.py` | `skills/common_lib/`, `skills/server-coverage/cli.py`, `skills/dependency-map/cli.py` |
| 1 | `common_lib/entry_point.py` + selftest 확장 | `skills/common_lib/` |
| 2 | fixture `tests/springboot-batch` (Job 4 · Runner 1 · DDL, Batch 스키마 미포함) + `tests/run_tests.py` 하네스 확장 | `tests/springboot-batch/`, `tests/run_tests.py` |
| 3 | E2E-B1~B14 수용 테스트 정의(실행 스크립트 + 체크리스트, red 상태로 커밋) | `tests/e2e/batch/` |
| 4 | `inspect-batch` cli + SKILL.md + selftest | `skills/inspect-batch/` |
| 5 | `dependency-map --entry-kind` 조건부 필수 인자 + 입력 어댑터 | `skills/dependency-map/cli.py` |
| 6 | `plan-tests --entry-kind batch` + `collect-key-params` taint 소스 | `skills/plan-tests/` |
| 7 | `prepare-test-env` batch 섹션 + DB 매트릭스 + provisioning 표 + compose 레시피 | `skills/prepare-test-env/` |
| 8 | `scan-test-assets --entry`, `derive-test-data --dependency-map` | 각 `cli.py` |
| 9 | `check-test-code --profile batch --batch-map` + validate-fixtures | `skills/check-test-code/`, `tests/validate-fixtures/` |
| 10 | `run-batch-job` cli + SKILL.md + selftest | `skills/run-batch-job/` |
| 11 | `generate-batch-tests/SKILL.md`(BatchLauncher·BatchMeta 템플릿 포함) + `commands/*.md` 라우팅 | `skills/generate-batch-tests/`, `commands/` |
| 12 | `tests/run_tests.py` fixture 항목, README 양어, plugin.json 1.2.0, `examples/batch/` | 각 위치 |

---

## 13. 3-벤더 design-doc 리뷰 반영 내역

리뷰 1라운드(2026-10-16). Claude Sonnet(`design-doc-reviewer`)과 GPT(`kiro gpt-5.6-terra`)는 모두 `needs_revision`. Gemini 슬롯은 `agy gemini-3.8-flash-high`가 4분 타임아웃으로 출력 없이 종료되어 폴백 체인의 `kiro glm-5`로 대체 실행했다(결과는 13.3).

### 13.1 Claude Sonnet — 14건

| ID | 심각도 | 판정 | 반영 위치 / 기각 사유 |
|---|---|---|---|
| I1 타임아웃 시 컨테이너 잔존(`destroyForcibly`는 클라이언트만 죽임) | critical | 채택 | §4.3 `--name` 고정 + `docker rm -f`, §8, E2E-B9, selftest (c) |
| I2 `--file`/`--method` 필수 인자·`collect-key-params` 범위, "어댑터 1곳" 과장 | important | 채택 | §3.1 문구 정정, §4.4·§4.5 후검증 설계 |
| I3 하이픈 디렉터리 import 불가, `generate_report` 경로 계약 | important | 채택 | §4.2 `common_lib/coverage_tools.py` 이동(선행 리팩터 #0), exec 경로 계약 명시 |
| I4 `check-test-code` 인자 미정의, `external_isolation` 산출 주체 모호 | important | 채택 | §4.6 `--profile`/`--batch-map`, §4.1 `inspect-batch --external-calls`로 주체 단일화 |
| I5 실패/누수 경로 E2E 부재 | important | 채택 | E2E-B9(타임아웃), E2E-B10(SIGINT) |
| I6 설계 약속 중 E2E 누락(unknown override, schema never, BB6, 라우팅, 강등, REQ-ID 열, B3 기준) | important | 부분 채택 | E2E-B11~B14 추가, BB6 경고 fixture, REQ-ID 열 예약, B3를 병렬도 4 × 5회로. **기각**: "교착 시 `shared_scan` 자동 강등 검증" — 강등은 수동 판단 규칙으로 설계(§5.3), 자동화는 flaky를 판정 규칙으로 굳힘 |
| I7 MySQL 전용 서술(compose·스키마 파일명·`INFORMATION_SCHEMA`) | important | 채택 | §4.7 DB 매트릭스, `DatabaseMetaData`로 교체, 비지원 DB 경고 |
| I8 `BatchLauncher` 공백 분할·`indexOf("run")` 오동작·드레인 생략 | important | 채택 | §4.3 argv JSON + docker/local 전략 분리 + 드레인 스레드 명시, selftest (f) |
| I9 `assess-mutation --restart-cmd` 계약 미확인·비용 근거 없음 | important | 부분 채택 | 코드 확인 결과 restart-cmd는 exit code만 보는 불투명 명령 → 계약 문제 없음(§4.10에 기록). 비용 측정·E2E-B6 시간 상한은 채택 |
| I10 접근 C 정의·교차 참조 깨짐 | recommended | 채택 | §2.3 접근 비교표 신설, §1.2·§4.8 참조 정정 |
| I11 §13 비어 있음 | recommended | 채택 | 본 절 |
| I12 스킬 수·줄 수 근거 | recommended | 채택 | §1 "스킬 20개 + common_lib", 줄 수에 측정 명령 명시 |
| I13 메타 시퀀스 경합 리스크·교착 진단 문자열 | recommended | 채택 | §5.3, §11, §4.10 진단 문자열 |
| I14 하드코딩 URL 직렬화 영향 정량화 | recommended | 채택 | §11 독푸딩 지표 |

### 13.2 GPT (kiro gpt-5.6-terra) — 9건

| ID | 심각도 | 판정 | 반영 위치 / 기각 사유 |
|---|---|---|---|
| I1 `JobParametersValidator`가 `bbtg.tid` 거부 → Job 미실행 | critical | 채택 | §4.1 `parameters_contract`, §5.3 식별 파라미터 선택 표, fixture `strictJob`, E2E-B11 |
| I2 `@ResourceLock` 비대칭(`partitioned`가 락을 안 잡음) | critical | 채택 | §5.1 대칭 락 규칙(READ/READ_WRITE), §7 예시, BB4, E2E-B4 구간 비겹침 검증 |
| I3 `derive-test-data` 인터페이스 부재("무변경" 주장 오류) | critical | 채택 | §4.9 `--dependency-map <path>` 확장, §4.10에서 제거 |
| I4 메타 스키마 `embedded`(Boot 기본)·미설정 미처리 | critical | 채택 | §4.7 provisioning 표(effective 계산), fixture를 미설정으로 구성, E2E-B13 양성·음성 |
| I5 DB 방언 매트릭스 부재 | important | 채택 | §4.7 매트릭스(C-I7과 병합), G2 이식성 범위 한정 |
| I6 `test.batch.parallelism`이 JUnit 설정으로 전달되지 않음 | important | 채택 | §4.2 동작 4: `-Djunit.jupiter.execution.parallel.config.fixed.parallelism=N` 변환, E2E-B3 동시 실행 수 검증 |
| I7 `BatchLauncher` 로컬 모드에서 Docker 옵션 오삽입 | important | 채택 | C-I8과 병합 |
| I8 6.x 런타임을 약속하면서 검증 없음 | important | 채택 | 범위를 "5.x 런타임, 6.x 정적 탐지만"으로 축소(머리말·§1.1·§2.2·§10) |
| I9 실행 식별의 시각 조건 미정의 | recommended | 채택 | §4.3 규칙 2·§5.3: identity_param을 권위 식별자로, 시각 조건 제거, bounded polling·0건/복수 건 실패 계약 |

### 13.3 Gemini 슬롯 (폴백 `kiro glm-5`) — 10건, `approved_with_conditions`

이 리뷰어는 v1 본문(13.1·13.2 반영 전)을 읽었다. v2에서 이미 해소된 항목은 "이미 반영"으로 표기한다.

| ID | 심각도 | 판정 | 반영 위치 / 기각 사유 |
|---|---|---|---|
| I1 `server-coverage` 함수가 import 가능한 모듈이 아님 | important | 이미 반영 | C-I3과 동일 → §4.2 `common_lib/coverage_tools.py`, #0 |
| I2 `collect-key-params` 배치 taint 확장 메커니즘 미기술 | important | 채택 | §4.5 세 갈래 메커니즘(파라미터 taint 재사용 / 필드 소스·args 매처 신규 / batch-map WHERE 입력) |
| I3 `scan-test-assets --entry` 시그니처·매핑·스키마 영향 미정의 | important | 채택 | §4.8 현재 인자 열거, `--endpoint`와 상호 배타, 매핑 규칙, scan.json 스키마 무변경 |
| I4 tid와 격리수준의 관계 불명확 | recommended | 채택 | §5.3 JOB_KEY 해시 설명 추가 — 식별 파라미터는 인스턴스 충돌을, 격리수준은 INSERT 락 경합만 다룸 |
| I5 MyBatis `queryId`는 XML 교차 해석 필요 | recommended | 채택 | §4.1 `find_mapper_root`·`find_mybatis_sql` 재사용 명시. 이 함수들도 하이픈 디렉터리에 있어 **`common_lib/sql_tables.py`로 이동**을 #0에 추가(새로 드러난 제약) |
| I6 ⑥ "②에 포함" 표현 모호 | recommended | 채택 | §1.1 "②와 동일 접근으로 처리" |
| I7 6.x 합성 스키마 검증 한계를 리스크로 | recommended | 이미 반영 | G-I8 반영으로 범위 자체를 축소(§2.2), §11에 리스크 기재 |
| I8 Docker/로컬 모드 분기 사용자 혼동 | recommended | 채택 | §4.3 "기본 Docker, local은 명시 선택, 접두어 자동 판별 없음" |
| I9 라우팅 사전 점검이 동기 실행인지 캐시인지 | recommended | 채택 | §4.11 항상 `inspect-batch --list` 동기 실행(캐시 미사용, stale 위험 회피) |
| I10 fixture 디렉터리 구조·의존성 관리 미정의 | important | 채택 | §9.1 디렉터리 트리, 독립 Maven(부모 POM 없음), `initialize-schema` 미설정 명시 |

### 13.4 라운드 종합

- 세 리뷰어가 공통으로 짚은 것: **기존 스킬 함수의 재사용 가능성 과장**(하이픈 디렉터리·필수 인자·입력 경로 유도). v2는 선행 리팩터 #0(공용 함수를 `common_lib`로 이동)과 스킬별 argparse 후검증으로 바꿨고, "무변경 재사용" 목록에서 `derive-test-data`를 뺐다.
- 두 리뷰어(Claude·GPT)가 짚은 것: 타임아웃·격리·식별의 **실패 경로**. v2는 컨테이너 이름 고정 + `docker rm -f`, 대칭 READ/READ_WRITE 락, `parameters_contract` 기반 식별 파라미터 선택, 메타 스키마 provisioning 표로 해소하고 E2E-B9~B14를 추가했다.
- 기각 1건(C-I6 일부: 교착 시 자동 강등 검증)은 설계 의도(수동 판단)를 §5.3에 명시하는 것으로 갈음했다.
- 변경 부분만 재리뷰할 필요성: 이번 라운드의 수정은 모두 리뷰 지적에 대한 직접 대응이며 새 하위시스템을 추가하지 않았으므로 1라운드로 종료한다(dev-workflow "one review round per document").

### 13.5 요구사항명세 리뷰(2026-10-16)로 인한 spec 정정

요구사항명세(`docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md`)의 3-벤더 리뷰가 spec 쪽 결함을 드러낸 항목을 여기에 반영했다. 모두 기존 결정의 명확화·축소이며 새 하위시스템이 아니므로 spec 재리뷰는 하지 않는다.

| 정정 | 위치 | 출처 |
|---|---|---|
| 하네스 `pre_cases` 도입, 총 케이스 40건(23+17), tid는 `BatchLauncher.nextTid()` JVM 전역 발급, E2E-B3 `max_concurrency ≥ 3` | §9.2, §7 | plan 리뷰(2026-10-17) GPT I4·I5 / Claude I1·I4·I13 |
| `rejects_unknown`은 `DefaultJobParametersValidator`의 실제 규칙(optional 비어 있지 않을 때만 미지정 키 거부)을 따른다; fixture `strictJob`은 `optional=[dryRun]` | §5.3, §9.1 | 구현 Task 2 리뷰(2026-10-17) |
| `schema_init` 소유자를 `prepare-test-env`로 단일화, `inspect-batch` JSON에서 제거 | §4.1 | 요구사항 리뷰 C-I10 / G-I9 |
| `summary.json`에 `max_concurrency` 정의(구간 스윕) | §4.2 | C-I11 |
| `--launch`·`--no-coverage` 명시, 로컬 런처·단일 exec·메타 정리 옵션을 **이번 릴리스 코드에서 제외** | §4.2, §4.3, §5.3, §5.4 | C-I5(f), G-I6 |
| BB7(generator 없는 Runner의 비0 exit 기대) 경고 추가 | §4.6 | G-I3 |
| `assess-mutation` 완전 명령 계약(`--build-cmd` 포함) + clean 스크래치 저장소 실행 | §4.10, §9.3 | G-I1, C-I9 |
| fixture에 `legacyJob`(커스텀 Reader, `unknown` 경로) 추가 — 변형 fixture 대체 | §9.1 | C-I4 |
| `tests/run_tests.py` 하네스 확장(`skills` allowlist, `pre_cases`/`extra_cases`, `expect_exit_nonzero`), 총 40건 | §9.2 | C-I1, C-I2 (plan 리뷰에서 39→40 정정) |
| `BatchLauncher`·`BatchMeta` 템플릿 경로 `skills/generate-batch-tests/templates/` | §4.3 | C-I8 |
| E2E의 성격(고정 산출물 결정론 검증 vs LLM 생성) 명시 | §9.3 | C-I4 |
