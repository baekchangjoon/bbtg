# 배치(Spring Batch · 단발 실행형) 블랙박스 테스트 지원 요구사항명세

> 출처(design spec): `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md` (2026-10-16 승인)
> 완료 정의(DoD): 커버리지 대상 요구사항(Must + 미연기 Should)이 모두 ≥1개의 통과 수용 테스트를 가짐 (대상 매트릭스 전부 🟢)

## 검증 레벨 정의

이 저장소의 산출물은 Claude Code 플러그인(Python CLI 스킬 + LLM 지시서)이다. "가장 높은 실현 가능한 out-of-process 레벨"은 다음 셋으로 나눈다.

| Level | 뜻 | 실행 주체 |
|---|---|---|
| **E2E** | fixture `tests/springboot-batch`에서 실제 Docker(MySQL·WireMock) 위에 배치를 띄워 생성 테스트를 실행하고 결과를 검사. `tests/e2e/batch/run_e2e.py`가 전 과정을 구동·검사한다. **테스트 코드 생성(Step B4)은 LLM 단계**이므로 작성자가 `generate-batch-tests/SKILL.md`를 따라 수행하고 그 산출물을 `examples/batch/`에 고정한다. E2E 스크립트는 그 산출물로 B5~B6과 실패 경로를 자동 검증한다 | 로컬(Docker 필요). CI 제외(현 정책) |
| **CLI-fixture** | 스킬 CLI를 fixture 소스에 실행해 stdout JSON/산출물을 검사 (`tests/run_tests.py`) | CI |
| **selftest** | 스킬 단위 회귀 (`skills/<name>/selftest.py`, Docker·DB 불필요) | CI (tree-sitter 유/무 양쪽) |

---

## 요구사항 목록

### A. 배치 진입점 탐지 (`inspect-batch`)

### REQ-001 — 배치 진입점 열거
- 유형: Functional
- 우선순위: Must
- 설명: `inspect-batch --path . --list`가 프로젝트의 Spring Batch Job과 Runner를 모두 열거해 `batch-map/index.json`에 기록한다.
- 수용기준:
  - Given fixture `tests/springboot-batch`, When `--list` 실행, Then 결과에 `batch_job` 3건(`settlementJob`, `fullScanJob`, `strictJob`)과 `runner` 1건(`PurgeRunner`)이 각 `source_file`과 함께 포함되고 exit 0이다.
- 검증 레벨: CLI-fixture

### REQ-002 — Job 구조 산출
- 유형: Functional
- 우선순위: Must
- 설명: `--job <name>`이 Step 순서·종류(tasklet/chunk)·chunk 크기·Reader/Processor/Writer 구현 클래스와 시작 메서드·입력 테이블과 WHERE 컬럼·출력 테이블·write_mode·skip/retry 정책을 JSON과 Markdown으로 산출한다.
- 수용기준:
  - Given `settlementJob`, When `--job settlementJob`, Then `steps[0]`에 `type=chunk`, `chunk_size=100`, `reader.input_tables[].name == ORDERS` 및 `where_columns ⊇ {partner_id, status}`, `processor.class`가 `SettlementProcessor` FQN, `writer.output_tables == [SETTLEMENT]`, `fault_tolerance.skip`에 `RateUnavailableException`이 있다.
  - Given MyBatis `queryId`를 쓰는 Reader(selftest 스니펫), When 분석, Then mapper XML을 교차 해석해 테이블·WHERE 컬럼을 낸다.
- 검증 레벨: CLI-fixture + selftest

### REQ-003 — JobParameters 참조와 검증 계약 탐지
- 유형: Functional
- 우선순위: Must
- 설명: `@Value("#{jobParameters['x']}")`·`jobParameters.getXxx("x")`·`chunkContext…getJobParameters().get("x")` 참조를 `input_axes(job_parameter)`로, `JobParametersValidator`/`DefaultJobParametersValidator(required, optional)`를 `launch.parameters_contract{required, optional, rejects_unknown}`로 기록한다.
- 수용기준:
  - Given `settlementJob`(validator required=[partnerId], optional=[bbtg.tid]), Then `parameters_contract == {required:[partnerId], optional:[bbtg.tid], rejects_unknown:true}` 이고 `input_axes`에 `partnerId`가 있다.
  - Given `fullScanJob`(validator 없음), Then `parameters_contract.rejects_unknown == false`.
- 검증 레벨: CLI-fixture + selftest

### REQ-004 — 식별 파라미터(identity_param) 선택
- 유형: Functional
- 우선순위: Must
- 설명: spec §5.3 표의 4가지 규칙으로 `launch.identity_param{name, injected, java_type}`을 결정한다.
- 수용기준:
  - Given validator 없음 또는 `bbtg.tid` optional 허용, Then `identity_param == {bbtg.tid, injected:true}`.
  - Given 미지정 키 거부 + 허용 identifying String/Long/Date 키 존재(`strictJob`의 `asOfDate`), Then `identity_param == {asOfDate, injected:false}`.
  - Given 미지정 키 거부 + 자유 값 키 없음(selftest 스니펫), Then `identity_param == null`, `parallel_safety.verdict == shared_scan`, 경고 문구 포함.
- 검증 레벨: CLI-fixture + selftest

### REQ-005 — parallel_safety 정적 판정
- 유형: Functional
- 우선순위: Must
- 설명: Reader WHERE 컬럼 ↔ JobParameter taint 연결과 Writer 쓰기 범위로 `partitioned` / `shared_scan` / `unknown`을 판정하고 `reasons[]`·`tables[]{name, access}`를 기록한다.
- 수용기준:
  - Given `settlementJob`, Then `verdict == partitioned`, `partition_keys == [partnerId]`, `tables ⊇ [{ORDERS, read}, {SETTLEMENT, insert}]`.
  - Given `fullScanJob`(WHERE 리터럴만, 전역 UPDATE), Then `verdict == shared_scan`, `tables ⊇ [{ORDERS, read_write}]`.
  - Given 커스텀 Reader 클래스(selftest 스니펫), Then `verdict == unknown` 이고 `reasons`에 사유가 있다.
- 검증 레벨: CLI-fixture + selftest

### REQ-006 — 판정 재지정(`--parallel-override`)
- 유형: Functional
- 우선순위: Should
- 설명: `--parallel-override <verdict>[:<key>]`가 판정을 덮어쓰고 `parallel_safety.override{verdict, key, by:"user"}`를 기록한다.
- 수용기준:
  - Given `unknown` 판정 Job, When `--parallel-override shared_scan`, Then `verdict == shared_scan`, `override != null`, 원래 판정은 `reasons`에 보존된다.
- 검증 레벨: selftest + E2E(E2E-B12)

### REQ-007 — 외부 연동 격리 모드 확정
- 유형: Functional
- 우선순위: Must
- 설명: `--external-calls <find-external-calls json>`이 주어지면 `external_isolation{mode ∈ url_prefix|body_match|lock|none, url_properties, source}`를 채우고, 미지정 시 `mode == "pending"`이다.
- 수용기준:
  - Given `SettlementProcessor_process.json`(`url_properties == [settlement.rate-url]`), Then `mode == url_prefix`.
  - Given 외부 호출 없음(`fullScanJob`), Then `mode == none`.
- 검증 레벨: CLI-fixture + selftest

### REQ-008 — Runner 탐지
- 유형: Functional
- 우선순위: Must
- 설명: `CommandLineRunner`/`ApplicationRunner` 구현을 `kind=runner`로 탐지하고 `args[i]`·`getOptionValues("k")`·`containsOption` 파싱을 `input_axes(program_arg)`로, `ExitCodeGenerator`/`SpringApplication.exit`/`System.exit` 사용을 `exit_code.generator`로 기록한다.
- 수용기준:
  - Given `PurgeRunner`, When `--runner com.example.settle.runner.PurgeRunner`, Then `input_axes`에 `--mode`가 있고 `exit_code.generator == "ExitCodeGenerator"`.
- 검증 레벨: CLI-fixture

### REQ-009 — 메타 스키마 초기화 정책 계산
- 유형: Functional
- 우선순위: Must
- 설명: `spring.batch.jdbc.initialize-schema` 설정값과 DB 종류로 `schema_init{configured, effective, db_type, provision_required, schema_resource}`를 계산한다(spec §4.7 표).
- 수용기준:
  - Given 미설정 + mysql, Then `effective == embedded`, `provision_required == true`, `schema_resource == schema-mysql.sql`.
  - Given `always`, Then `provision_required == false`. Given `never`, Then `true`.
  - Given h2/oracle, Then `supported == false` + 경고.
- 검증 레벨: CLI-fixture + selftest

### REQ-010 — 미지원·미탐지의 명시적 처리
- 유형: Functional
- 우선순위: Should
- 설명: 4.x `JobBuilderFactory` API는 "미지원(4.x)" 경고를 내고, Job·Runner가 0건이면 exit 비0과 명시적 메시지로 끝낸다.
- 수용기준:
  - Given `JobBuilderFactory` 스니펫, Then 경고 문구 포함. Given Controller만 있는 fixture(`tests/springboot-mybatis`), When `--list`, Then exit 비0 + "배치 진입점 없음" 메시지.
- 검증 레벨: selftest + CLI-fixture

### B. 기존 스킬 확장

### REQ-011 — `dependency-map --entry-kind batch`
- 유형: Functional
- 우선순위: Must
- 설명: `--entry-kind`(기본 `http`) 추가. `batch|runner`에서는 `--batch-map`의 시작 메서드로 서비스 트리를 추적해 기존 포맷(`[DI]`, `[Mapper]`/`[Repository]`, 테이블 요약)의 `dependency-map/{JobName}.md`를 낸다. 기본값 경로는 현재 동작과 동일하다.
- 수용기준:
  - Given `settlementJob` batch-map, Then 산출물에 `[DI] RateClient.getRate`, 테이블 `ORDERS`·`SETTLEMENT`가 있고 인터셉터 섹션은 없다.
  - Given `--entry-kind batch`인데 `--batch-map` 없음, Then 인자 오류로 exit 비0. Given 기존 HTTP fixture 3개, Then 기대값 변경 없이 green.
- 검증 레벨: CLI-fixture

### REQ-012 — `plan-tests --entry-kind batch` 케이스 도출
- 유형: Functional
- 우선순위: Must
- 설명: 배치 모드에서 Happy Path / Invalid Input / Error Path / **Skip Path** 케이스를 도출하고 기대값을 `expected.job_status`·`expected.step_counts`·`expected.exit_code`로 낸다. DTO Bean Validation 단계는 건너뛰고 경고로 명시한다.
- 수용기준:
  - Given `settlementJob` batch-map, Then `test_cases`에 prefix `Skip Path` ≥1건, `partnerId`가 RED, `summary`에 `Skip Path` 키, cross-check warnings에 "Bean Validation 미적용" 문구.
- 검증 레벨: CLI-fixture

### REQ-013 — `collect-key-params` 배치 taint 소스
- 유형: Functional
- 우선순위: Must
- 설명: `@Value("#{jobParameters['x']}")` 필드·`jobParameters.getXxx("x")`·`args[i]`·`getOptionValues("k")`를 taint 소스로 추적하고, `ItemProcessor.process(item)`의 `item` 파라미터는 기존 getter-chain 추적으로 분류한다. HTTP 소스 패턴은 변경하지 않는다.
- 수용기준:
  - Given `SettlementProcessor.process`, Then `item.getAmount()` 분기가 BRANCH_CONDITION, `partnerId` 필드(`@Value jobParameters`)가 RED로 분류된다.
  - Given 기존 `plan-tests/selftest.py` 91케이스, Then 전부 green.
- 검증 레벨: selftest + CLI-fixture

### REQ-014 — `derive-test-data --dependency-map <path>`
- 유형: Functional
- 우선순위: Must
- 설명: 산출물 경로를 직접 받아 `[Mapper]`/`[Repository]` 라인에서 Mapper XML/Entity를 탐색하고 setup/teardown SQL 입력을 만든다. `--controller` 경로는 변경 없음.
- 수용기준:
  - Given `dependency-map/settlementJob.md`, Then ORDERS·SETTLEMENT 컬럼이 DDL 기반 타입으로 추출된다.
- 검증 레벨: CLI-fixture

### REQ-015 — `scan-test-assets --entry`
- 유형: Functional
- 우선순위: Should
- 설명: `--endpoint`와 상호 배타인 `--entry "<batch|runner> <name>"`로 기존 배치 테스트를 `query.existing[]`에 돌려준다. `scan.json` 스키마는 변경하지 않는다.
- 수용기준:
  - Given `BatchLauncher.launch(` + `spring.batch.job.name=settlementJob` 리터럴을 가진 테스트 클래스(selftest 픽스처), When `--entry "batch settlementJob"`, Then `query.existing[0].class`가 그 클래스다. When `--entry`와 `--endpoint` 동시 지정, Then 인자 오류.
- 검증 레벨: selftest

### REQ-016 — `check-test-code --profile batch`
- 유형: Functional
- 우선순위: Must
- 설명: `--profile`(기본 `http`)·`--batch-map`을 추가하고 BB1~BB5 위반·BB6 경고를 검사한다. RestAssured 필수·HTTP 셋업 마커 검사는 `batch`에서 비활성. 공통 금지 키워드·내부 import·SQLSPLIT·항상 참 단언은 양쪽 공통.
- 수용기준:
  - Given `tests/validate-fixtures/batch-valid`, Then PASS. Given `batch-invalid`(BB1~BB5 각 1건 + BB6 1건), Then FAIL이며 위반 5건에 각 규칙 ID가 붙고 BB6은 경고로 보고된다.
  - Given 기존 `valid-test`/`invalid-test`(http 프로파일), Then 결과 변경 없음.
- 검증 레벨: CLI-fixture + selftest

### REQ-017 — `prepare-test-env` batch 섹션
- 유형: Functional
- 우선순위: Must
- 설명: 배치 의존성·Runner를 탐지해 산출물에 `batch{present, supported, entry_points, schema_init, compose_service, output_volume, jacoco_output_pattern, isolation_level_for_create}`를 넣고, DB 매트릭스(mysql/mariadb/postgresql) 밖이면 `supported=false` 경고를 낸다.
- 수용기준:
  - Given `tests/springboot-batch`, Then `batch.present == true`, `supported == true`, `compose_service == "batch"`, `schema_init.provision_required == true`.
  - Given 기존 HTTP fixture 3개, Then `batch.present == false`이고 기존 기대값 green.
- 검증 레벨: CLI-fixture

### C. 테스트 생성 (`generate-batch-tests`, LLM 단계 + 정적 검증)

### REQ-018 — 배치 산출물 세트 생성
- 유형: Functional
- 우선순위: Must
- 설명: `generate-batch-tests` 파이프라인(Pre-Step → B0~B5)을 `settlementJob`에 수행하면 테스트 클래스·`BatchLauncher`·`BatchMeta`·setup/teardown SQL·WireMock 스텁(success/unavailable)·compose `batch` 서비스·`init-db/01-spring-batch-schema.sql`이 생성되고 B5 정적 검증을 통과한다.
- 수용기준:
  - Given fixture, When 파이프라인 수행(산출물은 `examples/batch/`에 고정), Then 위 파일이 모두 존재하고 `check-test-code --profile batch --batch-map …` exit 0.
- 검증 레벨: E2E (E2E-B1)

### REQ-019 — exit code 단독 단언 금지
- 유형: Functional
- 우선순위: Must
- 설명: 생성된 모든 테스트 메서드는 `BatchMeta`(STATUS·step counts) 또는 업무 테이블을 단언한다.
- 수용기준:
  - Given 생성 테스트, When BB2 검사, Then 위반 0건. Given exit code만 단언하는 메서드(batch-invalid), Then BB2 위반.
- 검증 레벨: CLI-fixture(BB2) + E2E(E2E-B1)

### REQ-020 — 대칭 `@ResourceLock` 부착
- 유형: Functional
- 우선순위: Must
- 설명: `partitioned` Job 테스트는 접근 테이블마다 `READ`, `shared_scan`/`unknown` Job 테스트는 `READ_WRITE` 락을 가지며, 두 클래스를 동시에 실행하면 같은 테이블을 쓰는 실행 구간이 겹치지 않는다.
- 수용기준:
  - Given `SettlementJobBatchBlackBoxTest`(ORDERS READ)·`FullScanJobBatchBlackBoxTest`(ORDERS READ_WRITE), When 동시 실행, Then `batch-runs/` 실행 구간 분석에서 fullScanJob 실행과 settlementJob 실행이 겹치지 않고 두 클래스 모두 green.
- 검증 레벨: E2E (E2E-B4) + CLI-fixture(BB4)

### REQ-021 — 실행별 URL 프리픽스 격리
- 유형: Functional
- 우선순위: Must
- 설명: `external_isolation.mode == url_prefix`면 실행 args에 `--<url_property>=http://wiremock:8080/t/<tid>`를 넣고 스텁은 `/t/${TID}/…`로 매칭한다.
- 수용기준:
  - Given 생성 스텁 JSON, Then `urlPathPattern`이 `/t/${TID}/`로 시작(BB5 위반 0). Given 병렬 실행(REQ-036), Then WireMock `verify` 횟수 단언이 전부 통과(교차 매칭 없음).
- 검증 레벨: E2E (E2E-B2, B3)

### REQ-022 — Skip Path 테스트
- 유형: Functional
- 우선순위: Must
- 설명: skip 정책이 있는 Job에 대해 "1건 skip 후 COMPLETED"와 "skip 한도 초과 FAILED" 케이스가 생성되고 통과한다.
- 수용기준:
  - Given 환율 스텁이 특정 주문에만 503을 주는 데이터, When 실행, Then `STATUS == COMPLETED`, `PROCESS_SKIP_COUNT == 1`, `WRITE_COUNT == 2`, SETTLEMENT 2행.
- 검증 레벨: E2E (E2E-B2)

### REQ-023 — Runner 테스트 생성·실행
- 유형: Functional
- 우선순위: Must
- 설명: `PurgeRunner`에 대해 `PurgeRunnerRunBlackBoxTest`가 생성되고 Happy(`--mode=purge`, exit 0 + 업무 테이블)·Error(`--mode=bogus`, exit 2) 케이스가 통과한다.
- 수용기준:
  - Given 생성 테스트, When `run-batch-job`, Then 두 케이스 green.
- 검증 레벨: E2E (E2E-B5)

### REQ-024 — 슬래시 커맨드 라우팅
- 유형: Functional
- 우선순위: Should
- 설명: `/bbtg:create <file>`에서 대상이 Controller가 아니면 `inspect-batch --list`를 동기 실행해 등재 여부로 `generate-batch-tests`/`generate-tests`를 선택하고, `/bbtg:run`은 `*BatchBlackBoxTest`/`*RunBlackBoxTest`면 `run-batch-job`을 쓴다.
- 수용기준:
  - Given `commands/create.md`·`run.md`, Then 위 규칙 문구가 포함되고(정적 검사), E2E 기록에 `SettlementJobConfig.java` → `generate-batch-tests`, `OrderController.java` → `generate-tests` 선택이 남는다.
- 검증 레벨: 정적 검사(스크립트) + E2E (E2E-B14)

### D. 실행·커버리지 (`run-batch-job`)

### REQ-025 — 커버리지 모드 실행 루프
- 유형: Functional
- 우선순위: Must
- 설명: 인프라 기동(`batch` 프로파일 제외) → `batch` 이미지 빌드 → 이전 `batch-*.exec` 정리 → JUnit 실행 → exec 머지 → 리포트 → 잔존 검사를 한 번에 수행한다. 실행 건수 0 또는 머지 대상 0개면 실패한다.
- 수용기준:
  - Given 생성 테스트, When `run-batch-job … --test-classes SettlementJobBatchBlackBoxTest`, Then exit 0, `coverage/` 산출물과 `target/site/server-coverage/server-coverage.xml` 생성. Given 테스트 선택 0건(존재하지 않는 클래스명), Then exit 비0 + "0건" 메시지.
- 검증 레벨: E2E (E2E-B2) + selftest

### REQ-026 — 실행별 exec 머지와 `assess-coverage` 호환
- 유형: Functional
- 우선순위: Must
- 설명: 각 실행은 `batch-<tid>.exec`를 쓰고, 머지 결과는 `server_dir/server-coverage.exec`에 놓여 기존 `generate_report`·`assess-coverage --dependency-map`이 무변경으로 동작한다.
- 수용기준:
  - Given E2E-B2 실행 후, Then `assess-coverage --classes SettlementProcessor,RateClient --dependency-map dependency-map/settlementJob.md`가 두 클래스 INSTRUCTION ≥ 70% PASS.
  - Given 더미 JVM 3회(selftest), Then exec 3개가 생성되고 머지 파일 1개가 만들어진다.
- 검증 레벨: E2E (E2E-B2) + selftest

### REQ-027 — 병렬도 전달
- 유형: Functional
- 우선순위: Must
- 설명: `--batch-parallelism N`을 `-Djunit.jupiter.execution.parallel.config.fixed.parallelism=N`으로 변환해 테스트 JVM에 전달한다.
- 수용기준:
  - Given `--batch-parallelism 4`, Then 테스트 커맨드에 해당 `-D`가 포함되고(selftest), `batch-runs/summary.json`의 구간 분석에서 최대 동시 실행 수가 4에 도달한다(E2E).
- 검증 레벨: selftest + E2E (E2E-B3)

### REQ-028 — 타임아웃 시 컨테이너 제거
- 유형: Functional
- 우선순위: Must
- 설명: `BatchLauncher.launch(tid, args, timeout)`가 시간 초과 시 클라이언트 프로세스를 강제 종료하고 `docker rm -f bbtg-<RUN_ID>-<tid>`를 수행한 뒤 `AssertionError`를 던진다.
- 수용기준:
  - Given 환율 스텁 `fixedDelayMilliseconds: 10000`과 `Duration.ofSeconds(2)`, When 진단용 테스트 실행, Then 테스트는 `AssertionError`로 실패하고 직후 `docker ps -a --filter name=bbtg-<RUN_ID>-`가 비어 있다.
- 검증 레벨: E2E (E2E-B9) + selftest(가짜 docker 스텁으로 `rm -f` 호출 검증)

### REQ-029 — 누수 검증 게이트와 중단 정리
- 유형: Functional
- 우선순위: Must
- 설명: `run-batch-job`은 스위트 종료 후 `docker ps -a --filter label=bbtg.run=<RUN_ID>`가 비어 있어야 성공으로 보고하고, 잔존이 있으면 정리 후 실패로 보고한다. SIGINT/SIGTERM trap에서도 같은 필터로 정리하고 비0으로 종료한다.
- 수용기준:
  - Given 정상 스위트, Then 잔존 0 보고(E2E-B7). Given 실행 중 SIGINT, Then 잔존 0 + exit 비0(E2E-B10). Given 가짜 `docker ps`가 잔존 1건을 돌려줌(selftest), Then 정리 호출 + 실패 반환.
- 검증 레벨: E2E (E2E-B7, B10) + selftest

### REQ-030 — compose 사전 검사
- 유형: Functional
- 우선순위: Should
- 설명: 실행 전 `docker compose config`로 `batch` 서비스의 `profiles: [batch]`와 `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}` 치환을 검사하고, 어긋나면 즉시 실패한다.
- 수용기준:
  - Given `JAVA_TOOL_OPTIONS`가 고정 문자열인 compose(selftest 픽스처), Then 실행 전 exit 비0 + 사유 메시지.
- 검증 레벨: selftest

### REQ-031 — 실행 기록 산출물
- 유형: Functional
- 우선순위: Should
- 설명: 실행마다 `batch-runs/{RUN_ID}/{tid}.json`(args, exit code, 시작·종료 시각, stdout 꼬리 200줄, exec 크기, 컨테이너 이름)을 남기고 `summary.json`에 실행 수·총/평균 시간·최대 동시 실행 수를 집계한다.
- 수용기준:
  - Given E2E-B2 실행 후, Then 실행 수와 `{tid}.json` 개수가 같고 `summary.json`에 `max_concurrency`가 있다.
- 검증 레벨: E2E (E2E-B2) + selftest(집계 함수)

### REQ-032 — 메타 스키마 provisioning
- 유형: Functional
- 우선순위: Must
- 설명: `provision_required == true`면 Pre-Step이 `docker/init-db/01-spring-batch-schema.sql`을 jar 내부 리소스에서 생성한다. 이 파일 없이 실행하면 `BatchMeta`가 "메타 미기록"으로 실패한다(음성 대조).
- 수용기준:
  - Given fixture(`initialize-schema` 미설정), Then Pre-Step 산출물에 해당 파일이 있고 E2E-B2가 green. Given 그 파일을 제외한 DB로 재기동, Then 테스트가 "메타 미기록" 메시지로 실패한다.
- 검증 레벨: E2E (E2E-B13)

### REQ-033 — 엄격 validator Job의 식별·실행
- 유형: Functional
- 우선순위: Must
- 설명: `identity_param.injected == false`인 Job(`strictJob`)에 대해 생성 args에 `bbtg.tid`가 없고 허용 키(`asOfDate`)를 고유화해 실행·식별하며 테스트가 통과한다.
- 수용기준:
  - Given `strictJob`, When 생성·실행, Then args에 `bbtg.tid` 부재, `BatchMeta.findExecutionByParam("strictJob","asOfDate",…)`로 식별, green.
- 검증 레벨: E2E (E2E-B11)

### REQ-034 — `unknown` 판정의 재지정 경로
- 유형: Functional
- 우선순위: Should
- 설명: 커스텀 Reader 변형 fixture에서 `unknown`이 나오고, `--parallel-override shared_scan` 후 생성 테스트가 `READ_WRITE` 락을 갖는다.
- 수용기준:
  - Given 변형 fixture, Then `verdict == unknown` → override 후 산출물 `override` 기록 + 생성 클래스에 `READ_WRITE` 락.
- 검증 레벨: E2E (E2E-B12)

### REQ-035 — 뮤테이션 게이트 호환
- 유형: Functional
- 우선순위: Must
- 설명: `assess-mutation run --restart-cmd "docker compose … build batch" --test-cmd "<run-batch-job --no-coverage …>"`가 `SettlementProcessor.process`에 대해 UNDETERMINED가 아닌 PASS/FAIL을 내고, 소요 시간이 plan에서 정한 상한 이내다.
- 수용기준:
  - Given 표본 ≥ 6, Then 산출물 `verdict ∈ {PASS, FAIL}`, 소스 바이트 동일 복원, 총 소요 ≤ 상한(plan 확정값).
- 검증 레벨: E2E (E2E-B6)

### REQ-036 — 병렬 안정성 (Non-functional)
- 유형: Non-functional
- 우선순위: Must
- 설명: 같은 스위트를 `--batch-parallelism 4`로 5회 반복해도 flaky 0건이다.
- 수용기준:
  - Given 생성 스위트 전체(settlement·fullScan·strict·purge), When 5회 반복, Then 5회 모두 green.
- 검증 레벨: E2E (E2E-B3)

### REQ-037 — HTTP 파이프라인 회귀 0 (Non-functional)
- 유형: Non-functional
- 우선순위: Must
- 설명: 기존 fixture 23케이스와 selftest 13스위트(+신설 2)가 기대값 변경 없이 green이다.
- 수용기준:
  - Given 최종 브랜치, When `tests/run_tests.py`·`tests/run_selftests.py`, Then 전부 passed(tree-sitter 유/무 양쪽, Python 3.9 `compileall` 포함).
- 검증 레벨: CLI-fixture + selftest (E2E-B8)

### REQ-038 — 선행 리팩터의 동작 보존 (Non-functional)
- 유형: Non-functional
- 우선순위: Must
- 설명: `server-coverage`·`dependency-map`의 공용 함수를 `common_lib/coverage_tools.py`·`common_lib/sql_tables.py`로 옮긴 커밋 단독으로 기존 selftest(38·33)와 fixture 23케이스가 green이다.
- 수용기준:
  - Given 리팩터 커밋 체크아웃, Then `server-coverage/selftest.py` 38/38, `dependency-map/selftest.py` 33/33, `run_tests.py` 23/23.
- 검증 레벨: selftest + CLI-fixture

### REQ-039 — `BatchMeta` 실행 식별 계약
- 유형: Functional
- 우선순위: Must
- 설명: `BatchMeta.findExecutionByParam(job, name, value)`는 5.x `BATCH_JOB_EXECUTION_PARAMS` 컬럼 구성으로 조회하고, 0건이면 최대 10초 polling 후 "메타 미기록" 실패, 2건 이상이면 "식별 중복" 실패를 낸다. 시각 조건은 쓰지 않는다. 6.x 컬럼 구성 분기는 `DatabaseMetaData`로 판별한다.
- 수용기준:
  - Given 정상 실행, Then 1건 식별(E2E-B2). Given 메타 미기록(E2E-B13 음성), Then 10초 내 실패 + 메시지. Given 6.x 합성 스키마(selftest), Then 6.x 분기 SQL이 선택된다.
- 검증 레벨: E2E (E2E-B2, B13) + selftest(6.x 합성 스키마)

### REQ-040 — 문서·버전 갱신
- 유형: Functional
- 우선순위: Should
- 설명: README(KO/EN)에 배치 지원·지원 범위("5.x 런타임, 6.x 탐지만")·DB 매트릭스·신설 스킬·폴더 구조·fixture·`examples/batch/`가 반영되고, `plugin.json` 버전 1.2.0·keywords `spring-batch`·`batch`가 추가된다.
- 수용기준:
  - Given 최종 브랜치, Then README 양어에 `inspect-batch`·`run-batch-job`·`generate-batch-tests`·`springboot-batch` 문자열과 "6.x" 범위 문구가 있고 `plugin.json.version == "1.2.0"`.
- 검증 레벨: 정적 검사(스크립트)

### E. 연기·범위 외

### REQ-041 — 로컬 런처 모드 (`--launcher local`)
- 유형: Functional
- 우선순위: Could
- 설명: `java -jar`로 배치를 직접 실행하는 모드. 이번 사이클에서는 `BatchLauncher` 코드 분기만 두고 E2E 검증은 **연기**한다.
- 검증 레벨: (연기) — 🔵

### REQ-042 — 단일 exec 모드 (`--single-exec`)
- 유형: Functional
- 우선순위: Could
- 설명: `append=true` 단일 파일 모드. **연기**.
- 검증 레벨: (연기) — 🔵

### REQ-043 — 메타 이력 정리 (`--purge-meta-older-than`)
- 유형: Functional
- 우선순위: Could
- 설명: **연기**.
- 검증 레벨: (연기) — 🔵

### REQ-044 — 범위 외 (Won't, 이번 사이클)
- 유형: Functional
- 우선순위: Won't
- 설명: Spring Batch 6.x 런타임 실행, `@Scheduled`/Quartz(2차), JobRunr/db-scheduler/메시지 수신형(3차), H2/Oracle 메타 자동 처리, `troubleshoot-failures` 배치 카테고리 2종.
- 검증 레벨: — 🔵

---

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 | Level | Status |
|--------|----------|-------------|-------|--------|
| REQ-001 | 배치 진입점 열거 | `run_tests.py::springboot-batch/inspect-batch(list)` | CLI-fixture | 🔴 planned |
| REQ-002 | Job 구조 산출 | `run_tests.py::springboot-batch/inspect-batch(job)`, `inspect-batch/selftest.py::test_mybatis_query_id_reader` | CLI-fixture+selftest | 🔴 planned |
| REQ-003 | JobParameters·validator 계약 | `run_tests.py::springboot-batch/inspect-batch(job)`, `inspect-batch/selftest.py::test_parameters_contract_*` | CLI-fixture+selftest | 🔴 planned |
| REQ-004 | identity_param 선택 | `run_tests.py::springboot-batch/inspect-batch(job: settlement, strict)`, `inspect-batch/selftest.py::test_identity_param_*` | CLI-fixture+selftest | 🔴 planned |
| REQ-005 | parallel_safety 판정 | `run_tests.py::springboot-batch/inspect-batch(job)`, `inspect-batch/selftest.py::test_parallel_safety_*` | CLI-fixture+selftest | 🔴 planned |
| REQ-006 | `--parallel-override` | `inspect-batch/selftest.py::test_parallel_override`, `tests/e2e/batch/run_e2e.py::E2E-B12` | selftest+E2E | 🔴 planned |
| REQ-007 | external_isolation 확정 | `run_tests.py::springboot-batch/inspect-batch(external-calls)`, `inspect-batch/selftest.py::test_external_isolation_*` | CLI-fixture+selftest | 🔴 planned |
| REQ-008 | Runner 탐지 | `run_tests.py::springboot-batch/inspect-batch(runner)` | CLI-fixture | 🔴 planned |
| REQ-009 | schema_init 계산 | `run_tests.py::springboot-batch/inspect-batch(job)`, `inspect-batch/selftest.py::test_schema_init_*` | CLI-fixture+selftest | 🔴 planned |
| REQ-010 | 미지원·미탐지 처리 | `inspect-batch/selftest.py::test_jobbuilderfactory_warning`, `run_tests.py::springboot-mybatis/inspect-batch(none)` | selftest+CLI-fixture | 🔴 planned |
| REQ-011 | `dependency-map --entry-kind batch` | `run_tests.py::springboot-batch/dependency-map`, 기존 fixture 3개 dependency-map | CLI-fixture | 🔴 planned |
| REQ-012 | `plan-tests --entry-kind batch` | `run_tests.py::springboot-batch/plan-tests` | CLI-fixture | 🔴 planned |
| REQ-013 | `collect-key-params` 배치 소스 | `plan-tests/selftest.py::test_batch_*`, `run_tests.py::springboot-batch/plan-tests` | selftest+CLI-fixture | 🔴 planned |
| REQ-014 | `derive-test-data --dependency-map` | `run_tests.py::springboot-batch/derive-test-data` | CLI-fixture | 🔴 planned |
| REQ-015 | `scan-test-assets --entry` | `scan-test-assets/selftest.py::test_entry_query`, `::test_entry_endpoint_exclusive` | selftest | 🔴 planned |
| REQ-016 | `check-test-code --profile batch` | `run_tests.py::check-test-code(batch-valid)`, `::check-test-code(batch-invalid)`, `check-test-code/selftest.py::test_bb*` | CLI-fixture+selftest | 🔴 planned |
| REQ-017 | `prepare-test-env` batch 섹션 | `run_tests.py::springboot-batch/prepare-test-env`, 기존 fixture 3개 prepare-test-env | CLI-fixture | 🔴 planned |
| REQ-018 | 산출물 세트 생성 | `run_e2e.py::E2E-B1` | E2E | 🔴 planned |
| REQ-019 | exit code 단독 단언 금지 | `run_e2e.py::E2E-B1(check-test-code BB2)`, `run_tests.py::check-test-code(batch-invalid)` | E2E+CLI-fixture | 🔴 planned |
| REQ-020 | 대칭 ResourceLock | `run_e2e.py::E2E-B4`, `run_tests.py::check-test-code(batch-invalid BB4)` | E2E+CLI-fixture | 🔴 planned |
| REQ-021 | URL 프리픽스 격리 | `run_e2e.py::E2E-B2`, `::E2E-B3` | E2E | 🔴 planned |
| REQ-022 | Skip Path | `run_e2e.py::E2E-B2` | E2E | 🔴 planned |
| REQ-023 | Runner 테스트 | `run_e2e.py::E2E-B5` | E2E | 🔴 planned |
| REQ-024 | 커맨드 라우팅 | `run_e2e.py::E2E-B14`(정적 문구 검사 + 기록) | 정적+E2E | 🔴 planned |
| REQ-025 | 커버리지 모드 루프 | `run_e2e.py::E2E-B2`, `run-batch-job/selftest.py::test_zero_tests_fails` | E2E+selftest | 🔴 planned |
| REQ-026 | exec 머지·assess-coverage 호환 | `run_e2e.py::E2E-B2`, `run-batch-job/selftest.py::test_merge_exec` | E2E+selftest | 🔴 planned |
| REQ-027 | 병렬도 전달 | `run-batch-job/selftest.py::test_parallelism_sysprop`, `run_e2e.py::E2E-B3` | selftest+E2E | 🔴 planned |
| REQ-028 | 타임아웃 컨테이너 제거 | `run_e2e.py::E2E-B9`, `run-batch-job/selftest.py::test_timeout_removes_container` | E2E+selftest | 🔴 planned |
| REQ-029 | 누수 게이트·중단 정리 | `run_e2e.py::E2E-B7`, `::E2E-B10`, `run-batch-job/selftest.py::test_leak_gate` | E2E+selftest | 🔴 planned |
| REQ-030 | compose 사전 검사 | `run-batch-job/selftest.py::test_compose_precheck` | selftest | 🔴 planned |
| REQ-031 | 실행 기록 산출물 | `run_e2e.py::E2E-B2`, `run-batch-job/selftest.py::test_summary_aggregation` | E2E+selftest | 🔴 planned |
| REQ-032 | 메타 스키마 provisioning | `run_e2e.py::E2E-B13` | E2E | 🔴 planned |
| REQ-033 | 엄격 validator Job | `run_e2e.py::E2E-B11` | E2E | 🔴 planned |
| REQ-034 | unknown 재지정 | `run_e2e.py::E2E-B12` | E2E | 🔴 planned |
| REQ-035 | 뮤테이션 게이트 | `run_e2e.py::E2E-B6` | E2E | 🔴 planned |
| REQ-036 | 병렬 안정성 | `run_e2e.py::E2E-B3` | E2E | 🔴 planned |
| REQ-037 | HTTP 회귀 0 | `run_e2e.py::E2E-B8` (= `run_tests.py` + `run_selftests.py` + `compileall`) | CLI-fixture+selftest | 🔴 planned |
| REQ-038 | 리팩터 동작 보존 | 리팩터 커밋에서 `server-coverage/selftest.py`, `dependency-map/selftest.py`, `run_tests.py` | selftest+CLI-fixture | 🔴 planned |
| REQ-039 | BatchMeta 식별 계약 | `run_e2e.py::E2E-B2`, `::E2E-B13`, `run-batch-job/selftest.py::test_batchmeta_6x_schema_branch` | E2E+selftest | 🔴 planned |
| REQ-040 | 문서·버전 갱신 | `run_e2e.py::docs_check` | 정적 | 🔴 planned |
| REQ-041 | 로컬 런처 모드 | — | — | 🔵 deferred (Could) |
| REQ-042 | 단일 exec 모드 | — | — | 🔵 deferred (Could) |
| REQ-043 | 메타 이력 정리 | — | — | 🔵 deferred (Could) |
| REQ-044 | 범위 외 | — | — | 🔵 out-of-scope (Won't) |

Coverage: 0/40 green (0%) — target 100% (대상: Must 32 + 미연기 Should 8 = 40; Could 3 deferred(🔵), Won't 1)

---

## E2E ↔ REQ 교차표 (`tests/e2e/batch/run_e2e.py`)

| E2E ID | 검증 REQ | 비고 |
|---|---|---|
| E2E-B1 | 018, 019 | 산출물 존재 + B5 정적 검증 |
| E2E-B2 | 021, 022, 025, 026, 031, 039 | 기본 커버리지 루프 |
| E2E-B3 | 021, 027, 036 | 병렬도 4 × 5회 |
| E2E-B4 | 020 | 구간 비겹침 |
| E2E-B5 | 023 | Runner |
| E2E-B6 | 035 | 뮤테이션 |
| E2E-B7 | 029 | 정상 누수 0 |
| E2E-B8 | 037 | HTTP 회귀 |
| E2E-B9 | 028 | 타임아웃 누수 |
| E2E-B10 | 029 | SIGINT 누수 |
| E2E-B11 | 033 | 엄격 validator |
| E2E-B12 | 006, 034 | unknown 재지정 |
| E2E-B13 | 032, 039 | 스키마 provisioning 양성·음성 |
| E2E-B14 | 024 | 라우팅 |
| docs_check | 040 | README·plugin.json |

## 상태 갱신 규칙

- 구현 에이전트가 실패 수용 테스트를 작성하면 🔴→🟡, 통과하면 🟡→🟢로 이 매트릭스를 직접 갱신한다.
- PR 전 대상 40건이 모두 🟢인지와 각 🟢가 실제 통과 테스트명과 대응하는지를 대조한다. 불일치 시 실제 결과를 정답으로 매트릭스를 바로잡는다.
- 범위 확장 시 STOP → REQ 추가(번호 재사용 금지) → spec 갱신 → E2E 추가 → plan task 확장 → 재개.
