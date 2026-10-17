# 배치(Spring Batch · 단발 실행형) 블랙박스 테스트 지원 요구사항명세

> 출처(design spec): `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md` (2026-10-16 승인, 이 문서의 리뷰로 §13.5 정정 반영)
> 완료 정의(DoD): 커버리지 대상 요구사항(Must + 미연기 Should) 각각에 대해 **매트릭스에 명시된 수용 테스트가 전부 통과**하고(≥1개가 아니라 전부), 아울러 E2E-B1~B14·docs_check와 §9.2 자동 회귀(CI `tests`·`compat-py39` job)가 모두 green이다.
> 리뷰: 3-벤더 design-doc 리뷰 1라운드 반영 — 부록 B.

## 용어

| 용어 | 뜻 |
|---|---|
| **진입점(EntryPoint)** | 테스트 대상의 시작점. `http`(Controller 핸들러), `batch_job`(Spring Batch Job), `runner`(CommandLineRunner/ApplicationRunner/Spring Cloud Task) |
| **InputAxis** | 배치 입력의 네 축: `job_parameter`, `program_arg`, `input_table`(Reader가 읽는 테이블 상태), `property` |
| **RED 파라미터** | 서비스 로직의 분기·DB WHERE·에러 트리거·동등 비교에 쓰여 Invalid Input/Error Path 테스트가 필요한 입력(기존 `collect-key-params` 분류) |
| **identity_param** | 한 번의 배치 실행을 메타테이블에서 찾아내는 식별 JobParameter. 기본은 주입하는 `bbtg.tid`, validator가 거부하면 허용 키를 고유화(spec §5.3) |
| **parallel_safety.verdict** | Job별 병렬 격리 판정. `partitioned`(파티션 키로 격리 가능 → READ 락), `shared_scan`(테이블 전역 접근 → READ_WRITE 락), `unknown`(정적 판정 불가 → shared_scan으로 보수 처리) |
| **external_isolation.mode** | 외부 HTTP 호출의 WireMock 격리 방식. `url_prefix`(실행별 `/t/<tid>` URL), `body_match`, `lock`(외부 시스템 단위 직렬화), `none`, `pending`(미확정) |
| **고정 산출물** | 작성자가 LLM 지시서를 따라 생성해 `examples/batch/`에 커밋한 테스트 코드·SQL·스텁. E2E의 결정론적 입력 |

## 구현 순서 전제

이 문서가 참조하는 `tests/springboot-batch`, `tests/validate-fixtures/batch-*`, `examples/batch/`, 신설 스킬 디렉터리는 **모두 아직 존재하지 않으며 구현 단계(plan의 task)에서 만들어진다.** 순서는 spec §12 추적표를 따른다 — fixture와 `run_tests.py` 하네스 확장은 같은 task(#2)에서 함께 만들고, 그 시점에 신규 16건은 🔴/🟡(red)로 등록된 뒤 스킬 구현에 따라 🟢가 된다. `plugin.json` 1.2.0과 README 갱신은 REQ-040의 범위다.

## 검증 레벨과 테스트 식별 규약

이 저장소의 산출물은 Claude Code 플러그인(Python CLI 스킬 + LLM 지시서)이다. 수용 테스트는 세 레벨로 나누고, **모든 테스트 이름은 검증하는 REQ-ID를 접두어로 갖는다**(매트릭스를 `grep`으로 대조할 수 있어야 한다).

| Level | 뜻 | 테스트 식별 규약 | 실행 주체 |
|---|---|---|---|
| **E2E** | fixture `tests/springboot-batch`와 고정 산출물 `examples/batch/`를 **스크래치 git 저장소에 복사·커밋**한 뒤 실제 Docker(MySQL·WireMock) 위에서 배치를 띄워 검사. `tests/e2e/batch/run_e2e.py --case E2E-Bn`이 구동·검사한다 | 케이스 출력 `REQ-021,REQ-022: E2E-B2 … PASS` | 로컬(Docker 필요). CI 제외(현 정책) |
| **CLI-fixture** | 스킬 CLI를 fixture 소스에 실행해 stdout JSON/산출물을 검사 (`tests/run_tests.py`) | **하네스 확장**(아래) 후 케이스 ID `✅ inspect-batch(list)` 형식. 매트릭스 표기 `run_tests.py::<fixture>::<case-id>` | CI `tests` job |
| **selftest** | 스킬 단위 회귀 (`skills/<name>/selftest.py`) | 기존 관례인 평면 `check(name, actual, expected)`를 유지하되 `name`을 `"REQ-004: identity_param — 엄격 validator + 자유 키"`처럼 REQ-ID 접두어로 쓴다. 매트릭스 표기 `<skill>/selftest.py::REQ-004` | CI `tests`·`compat-py39` job |
| **manual** | LLM이 수행하는 단계(Step B4 코드 생성, 슬래시 커맨드 라우팅). 작성자가 체크리스트를 수행하고 `examples/batch/README.md`에 기록 | 체크리스트 항목 `REQ-024: …` | 작성자 |

**`tests/run_tests.py` 하네스 확장(필수 선행)**: 현재 `FIXTURES × SKILL_TESTS(7)`을 고정 반복하고 `returncode != 0`을 실패로 본다. 다음을 추가한다 — fixture 항목에 선택 키 `"skills": [...]`(실행할 기존 스킬 allowlist, 기본 7개 전부 — `springboot-batch`는 `inspect-auth`를 제외) 와 `"extra_cases": [{"id", "cmd", "check", "expect_exit_nonzero"}]`(케이스 ID가 있는 추가 케이스, 비0 exit 기대 가능). 출력은 `✅ <case-id>`. 확장 후 총 케이스 수는 **기존 23건(기대값 무변경) + 신규 17건 = 40건**이다(fixture `springboot-batch` 14건 + `springboot-mybatis::inspect-batch(none)` 1건 + check-test-code 2건; 내역은 부록 A). 배치 fixture의 `inspect-batch` 케이스 7건은 다른 스킬이 읽는 `batch-map` 산출물을 만들므로 **`pre_cases`로 skills 루프 앞에** 실행되고, `inspect-batch(external-calls)`만 `find-external-calls` 뒤의 `extra_cases`다.

**생성 산출물(E2E)의 성격**: Step B4는 LLM 단계라 스크립트가 "생성 파이프라인 자체"를 검증할 수 없다. 따라서 (1) 작성자가 `generate-batch-tests/SKILL.md`를 따라 fixture의 **진입점 5개 전부**(`settlementJob`, `fullScanJob`, `strictJob`, `legacyJob`, `PurgeRunner`)에 대해 생성한 산출물을 `examples/batch/`에 고정하고(manual, 체크리스트 기록), (2) `run_e2e.py`는 그 고정 산출물이 설계 계약(정적 검증·실행·격리·누수)을 만족하는지를 **결정론적으로** 검사한다. E2E는 "고정 산출물이 계약을 만족한다"를 증명하는 것이며 "LLM이 항상 그렇게 생성한다"를 증명하지 않는다 — 이 한계는 README에 명시한다.

---

## 요구사항 목록

### A. 배치 진입점 탐지 (`inspect-batch`)

### REQ-001 — 배치 진입점 열거
- 유형: Functional / 우선순위: Must
- 설명: `inspect-batch --path . --list`가 Spring Batch Job과 Runner를 모두 열거해 `batch-map/index.json`에 기록한다.
- 수용기준:
  - Given fixture `tests/springboot-batch`, When `--list`, Then `batch_job` 4건(`settlementJob`, `fullScanJob`, `strictJob`, `legacyJob`)과 `runner` 1건(`PurgeRunner`)이 각 `source_file`과 함께 포함되고 exit 0.
- 검증 레벨: CLI-fixture

### REQ-002 — Job 구조 산출
- 유형: Functional / 우선순위: Must
- 설명: `--job <name>`이 Step 순서·종류·chunk 크기·Reader/Processor/Writer 구현 클래스와 시작 메서드·입력 테이블과 WHERE 컬럼·출력 테이블·write_mode·skip/retry 정책을 JSON과 Markdown으로 산출한다. Job 이름은 `JobBuilder("name")` 리터럴을 Bean 이름보다 우선하고 둘 다 기록한다. `split` 플로우는 `parallel_hint=true`로 기록한다.
- 수용기준:
  - Given `settlementJob`, Then `steps[0]`에 `type=chunk`, `chunk_size=100`, `reader.input_tables[].name == ORDERS` 및 `where_columns ⊇ {partner_id, status}`, `processor.class`가 `SettlementProcessor` FQN, `writer.output_tables == [SETTLEMENT]`, `write_mode == insert`, `fault_tolerance.skip`에 `RateUnavailableException`, `skip_limit == 10`.
  - Given Bean 메서드명 `settleJobBean`과 `JobBuilder("settlementJob")`가 다른 스니펫(selftest), Then `name == settlementJob`, `bean_method == settleJobBean`.
  - Given `split` 플로우 스니펫(selftest), Then `parallel_hint == true` 이고 `parallel_safety.verdict == unknown`.
  - Given MyBatis `queryId` Reader(selftest), Then mapper XML 교차 해석으로 테이블·WHERE 컬럼을 낸다.
- 검증 레벨: CLI-fixture + selftest

### REQ-003 — JobParameters 참조와 검증 계약 탐지
- 유형: Functional / 우선순위: Must
- 설명: `@Value("#{jobParameters['x']}")`·`jobParameters.getXxx("x")`·`chunkContext…getJobParameters().get("x")`를 `input_axes(job_parameter)`로, `JobParametersValidator`/`DefaultJobParametersValidator(required, optional)`를 `launch.parameters_contract{validator, required, optional, rejects_unknown}`로 기록한다. `rejects_unknown`은 Spring Batch의 실제 동작을 따른다: `DefaultJobParametersValidator`는 **optional 키가 비어 있지 않을 때만** 미지정 키를 거부한다(`optional=[]`면 false + 경고), 커스텀 validator는 true로 간주한다.
- 수용기준:
  - Given `settlementJob`(required=[partnerId], optional=[bbtg.tid]), Then `parameters_contract == {validator: DefaultJobParametersValidator, required:[partnerId], optional:[bbtg.tid], rejects_unknown:true}`, `input_axes`에 `partnerId`.
  - Given `strictJob`(required=[asOfDate], optional=[dryRun]), Then `rejects_unknown == true`. Given 같은 선언에 optional=[](selftest), Then `rejects_unknown == false` + `warnings`에 "비활성" 문구.
  - Given `fullScanJob`(validator 없음), Then `rejects_unknown == false`.
  - Given 세 참조 형태 각각의 스니펫(selftest), Then 각각 `input_axes(job_parameter)`로 잡힌다.
- 검증 레벨: CLI-fixture + selftest

### REQ-004 — 식별 파라미터(identity_param) 선택
- 유형: Functional / 우선순위: Must
- 설명: spec §5.3 표의 네 규칙으로 `launch.identity_param{name, injected, java_type}`을 결정한다. 네 규칙은 각각 독립 수용기준을 갖는다.
- 수용기준:
  - (규칙1) Given validator 없음(`fullScanJob`), Then `identity_param == {bbtg.tid, injected:true}`.
  - (규칙2) Given `bbtg.tid`가 optional에 허용(`settlementJob`), Then `{bbtg.tid, injected:true}`.
  - (규칙3) Given 미지정 키 거부 + 허용 identifying String/Long/Date 키 존재(`strictJob`의 `asOfDate`), Then `{asOfDate, injected:false}`.
  - (규칙4) Given 미지정 키 거부 + 자유 값 키 없음(selftest 스니펫), Then `identity_param == null`, `parallel_safety.verdict == shared_scan`, `warnings[]`에 "식별 불가" 문구.
- 검증 레벨: CLI-fixture + selftest

### REQ-005 — parallel_safety 정적 판정
- 유형: Functional / 우선순위: Must
- 설명: Reader WHERE 컬럼 ↔ JobParameter taint 연결과 Writer 쓰기 범위로 `partitioned` / `shared_scan` / `unknown`을 판정하고 `reasons[]`·`tables[]{name, access ∈ read|insert|read_write}`를 기록한다.
- 수용기준:
  - Given `settlementJob`, Then `verdict == partitioned`, `partition_keys == [partnerId]`, `tables ⊇ [{ORDERS, read}, {SETTLEMENT, insert}]`.
  - Given `fullScanJob`, Then `verdict == shared_scan`, `tables ⊇ [{ORDERS, read_write}]`.
  - Given `legacyJob`(커스텀 `LegacyOrderReader implements ItemReader<Order>`가 `JdbcTemplate`으로 `ORDERS WHERE status='LEGACY'`를 직접 읽음 — SQL이 Reader Bean 설정에 보이지 않음; Writer는 `ORDERS.status='MIGRATED'` UPDATE; validator 없음), Then `verdict == unknown`, `reasons`에 "Reader SQL 정적 추출 불가" 문구, `tables ⊇ [{ORDERS, read_write}]`(Writer에서 추출).
- 검증 레벨: CLI-fixture + selftest

### REQ-006 — 판정 재지정(`--parallel-override`)
- 유형: Functional / 우선순위: Should
- 설명: `--parallel-override <verdict>[:<key>]`가 판정을 덮어쓰고 `parallel_safety.override{verdict, key, by:"user"}`를 기록하며 원래 판정은 `reasons`에 보존한다.
- 수용기준:
  - Given `legacyJob`(unknown), When `--parallel-override shared_scan`, Then `verdict == shared_scan`, `override.verdict == shared_scan`, `reasons`에 원 판정 문구 보존.
- 검증 레벨: CLI-fixture + selftest

### REQ-007 — 외부 연동 격리 모드 확정
- 유형: Functional / 우선순위: Must
- 설명: `--external-calls <find-external-calls json>`이 주어지면 `external_isolation{mode ∈ url_prefix|body_match|lock|none, url_properties, source}`를 채우고, 미지정 시 `mode == "pending"`.
- 수용기준:
  - Given `SettlementProcessor_process.json`(`url_properties == [settlement.rate-url]`), Then `mode == url_prefix`.
  - Given 외부 호출 없음(`fullScanJob`), Then `mode == none`.
  - Given `url_properties` 비어 있고 요청 인자에 taint 파라미터 있음(selftest), Then `body_match`. Given 둘 다 아님(selftest), Then `lock`.
  - Given `--external-calls` 미지정, Then `mode == pending`.
- 검증 레벨: CLI-fixture + selftest

### REQ-008 — Runner 탐지
- 유형: Functional / 우선순위: Must
- 설명: `CommandLineRunner`/`ApplicationRunner` 구현(단순명·FQN·제네릭 혼합 `implements` 선언 모두)을 `kind=runner`로 탐지한다. Spring Cloud Task `@EnableTask` 애플리케이션은 **이 두 인터페이스로 작업을 노출한 경우에만** 지원하며 `extra.cloud_task=true`로 표기한다(그 외 Cloud Task 형태는 REQ-044 범위 외). 또한 `args[i]`·`getOptionValues("k")`·`containsOption("k")`·`getNonOptionArgs()`를 `input_axes(program_arg)`로, `ExitCodeGenerator`/`SpringApplication.exit`/`System.exit`를 `exit_code.generator`로 기록한다.
- 수용기준:
  - Given `PurgeRunner`, When `--runner com.example.settle.runner.PurgeRunner`, Then `input_axes`에 `--mode`, `exit_code.generator == "ExitCodeGenerator"`.
  - Given `@EnableTask` + `CommandLineRunner` 스니펫(selftest), Then `kind == runner`, `extra.cloud_task == true`. Given `args[0]`·`getNonOptionArgs()` 스니펫, Then `program_arg` 축 2건.
- 검증 레벨: CLI-fixture + selftest

### REQ-009 — 메타 스키마 초기화 정책 계산 (소유자: `prepare-test-env`)
- 유형: Functional / 우선순위: Must
- 설명: `prepare-test-env`가 `spring.batch.jdbc.initialize-schema` 값과 DB 종류로 `batch.schema_init{configured, effective, db_type, provision_required, schema_resource}`를 계산한다. `inspect-batch`는 이 값을 계산하지 않는다(spec §4.1 JSON에서 `schema_init` 제거 — §13.5). 지원 밖 DB는 `batch.supported == false`, `schema_init.schema_resource == null`, `provision_required == null`.
- 수용기준:
  - Given 미설정 + mysql, Then `batch.schema_init == {configured:null, effective:"embedded", db_type:"mysql", provision_required:true, schema_resource:"schema-mysql.sql"}`.
  - Given `always`, Then `provision_required == false`. Given `never`, Then `true`.
  - Given mariadb / postgresql(selftest 매개변수화), Then `schema_resource`가 각각 `schema-mariadb.sql` / `schema-postgresql.sql`, compose 이미지 `mariadb:11` / `postgres:16`, `isolation_level_for_create`가 `READ_COMMITTED` / `null`(기본 유지).
  - Given h2 / oracle(selftest), Then `batch.supported == false`, `schema_resource == null`, `provision_required == null`, `warnings[]`에 비지원 문구.
- 검증 레벨: CLI-fixture + selftest

### REQ-010 — 미지원·미탐지의 명시적 처리
- 유형: Functional / 우선순위: Should
- 설명: 4.x `JobBuilderFactory`는 "미지원(4.x)" 경고를 내고, Job·Runner가 0건이면 exit 비0과 "배치 진입점 없음" 메시지로 끝낸다.
- 수용기준:
  - Given `JobBuilderFactory` 스니펫(selftest), Then `warnings[]`에 "4.x" 문구. Given `tests/springboot-mybatis`(Controller만), When `--list`(하네스 `expect_exit_nonzero`), Then exit 비0 + stderr에 "배치 진입점 없음".
- 검증 레벨: selftest + CLI-fixture

### B. 기존 스킬 확장

### REQ-011 — `dependency-map --entry-kind batch`
- 유형: Functional / 우선순위: Must
- 설명: `--entry-kind`(기본 `http`) 추가. `batch|runner`에서는 `--batch-map`의 시작 메서드로 서비스 트리를 추적해 기존 포맷(`[DI]`, `[Mapper]`/`[Repository]`, 테이블 요약)의 `dependency-map/{JobName}.md`를 낸다. 인터셉터 섹션은 생성하지 않는다. 기본값 경로는 현재 동작과 동일.
- 수용기준:
  - Given `settlementJob` batch-map, Then 산출물에 `[DI] RateClient.getRate`, 테이블 `ORDERS`·`SETTLEMENT`, "인터셉터" 섹션 부재.
  - Given `--entry-kind batch` + `--batch-map` 누락(selftest subprocess), Then exit 비0 + argparse 오류. Given 기존 HTTP fixture 3개, Then dependency-map 기대값 변경 없이 green.
- 검증 레벨: CLI-fixture + selftest

### REQ-012 — `plan-tests --entry-kind batch` 케이스 도출
- 유형: Functional / 우선순위: Must
- 설명: 배치 모드에서 Happy Path / Invalid Input / Error Path / Skip Path 케이스를 도출하고 기대값을 `expected.job_status`·`expected.step_counts`·`expected.exit_code`로 낸다. DTO Bean Validation 단계는 건너뛰고 경고로 명시한다. `--http-method` 감지는 수행하지 않는다.
- 수용기준:
  - Given `settlementJob` batch-map, Then `test_cases`에 prefix별 ≥1건(happyPath, invalidInput, errorPath, skipPath), `partnerId`가 RED, `summary.skipPath ≥ 1`.
  - Then 모든 케이스에 `expected.job_status ∈ {COMPLETED, FAILED, NOT_LAUNCHED}`가 있고(`NOT_LAUNCHED` = validator가 **필수** JobParameter 부재를 launch 전에 거부해 메타 행이 생기지 않는 Invalid Input 케이스 — 생성 테스트는 "메타 미기록" 실패를 기대한다), Skip Path 케이스에 `expected.step_counts.process_skip_count`가 있다. `expected.exit_code`는 Runner가 아니므로 부재.
  - Then `cross_check_warnings`에 "Bean Validation 미적용" 문구.
- 검증 레벨: CLI-fixture

### REQ-013 — `collect-key-params` 배치 taint 소스
- 유형: Functional / 우선순위: Must
- 설명: `@Value("#{jobParameters['x']}")` 필드·`jobParameters.getXxx("x")`·`args[i]`·`getOptionValues("k")`·`containsOption("k")`를 taint 소스로 추적하고, `ItemProcessor.process(item)`의 `item`은 기존 getter-chain 추적으로 분류한다. HTTP 소스 패턴은 변경하지 않는다.
- 수용기준:
  - Given `SettlementProcessor.process`(CLI-fixture), Then `item.getAmount()` 분기가 BRANCH_CONDITION, `partnerId`(`@Value jobParameters` 필드)가 RED.
  - Given 네 소스 패턴 각각의 스니펫(selftest: `getLong("x")`, `args[0]`, `getOptionValues("mode")`, `containsOption("dry")`), Then 각각 `parameters[]`에 해당 이름이 등록된다.
  - Given 기존 `plan-tests/selftest.py` 91케이스, Then 전부 green.
- 검증 레벨: selftest + CLI-fixture

### REQ-014 — `derive-test-data --dependency-map <path>`
- 유형: Functional / 우선순위: Must
- 설명: 산출물 경로를 직접 받아 `[Mapper]`/`[Repository]` 라인에서 Mapper XML/Entity를 탐색하고 setup/teardown SQL 입력을 만든다. `--controller` 경로는 변경 없음.
- 수용기준:
  - Given `dependency-map/settlementJob.md`(의존성 트리 섹션에 reader/writer `[Table]` 라인 포함), Then ORDERS·SETTLEMENT 컬럼이 DDL 기반 타입(`type_source == ddl`)으로 추출된다. Given 기존 fixture `--controller` 케이스, Then 기대값 무변경.
  - Given ORDERS DDL 한 장(selftest, `load_ddl_files` 실제 구조), Then 보강 결과 `columns[0] == {db_column: ORDER_ID, is_pk: true, type_source: ddl, …}`.
- 검증 레벨 보강: `derive-test-data/selftest.py::REQ-014` 추가.
- 검증 레벨: CLI-fixture

### REQ-015 — `scan-test-assets --entry`
- 유형: Functional / 우선순위: Should
- 설명: `--endpoint`와 상호 배타인 `--entry "<batch|runner> <name>"`로 기존 배치 테스트를 `query.existing[]`에 돌려준다. `scan.json` 스키마는 변경하지 않는다.
- 수용기준:
  - Given `BatchLauncher.launch(` + `spring.batch.job.name=settlementJob` 리터럴을 가진 테스트 클래스(selftest 픽스처), When `--entry "batch settlementJob"`, Then `query.existing[0].class`가 그 클래스. When `--entry`와 `--endpoint` 동시 지정(subprocess), Then exit 비0.
- 검증 레벨: selftest

### REQ-016 — `check-test-code --profile batch`
- 유형: Functional / 우선순위: Must
- 설명: `--profile`(기본 `http`)·`--batch-map`을 추가하고 BB1~BB5 위반·BB6 경고를 검사한다. RestAssured 필수·HTTP 셋업 마커 검사는 `batch`에서 비활성. 공통 검사는 양쪽 공통.
- 수용기준:
  - Given `tests/validate-fixtures/batch-valid`, Then PASS(violations 0). Given `batch-invalid`, Then FAIL이며 `violations`에 `[BB1]`~`[BB5]` 각 ≥1건, `warnings`에 `[BB6]` 1건.
  - (BB3 임계) Given `launch(tid, args)` 2-인자 호출 → `[BB3]`; Given `Duration.ofMinutes(11)` → `[BB3]`; Given `Duration.ofMinutes(10)` → 위반 없음(selftest).
  - Given 기존 `valid-test`/`invalid-test`(http), Then 결과 무변경(5 violations).
- 검증 레벨: CLI-fixture + selftest

### REQ-017 — `prepare-test-env` batch 섹션
- 유형: Functional / 우선순위: Must
- 설명: 배치 의존성·Runner를 탐지해 `batch{present, supported, entry_points, schema_init(REQ-009), compose_service, compose_image, output_volume, jacoco_output_pattern, isolation_level_for_create}`를 산출한다.
- 수용기준:
  - Given `tests/springboot-batch`, Then `batch.present == true`, `supported == true`, `compose_service == "batch"`, `output_volume == "./batch-output:/batch-output"`, `jacoco_output_pattern == "batch-*.exec"`.
  - Given 기존 HTTP fixture 3개, Then `batch.present == false`, 기존 기대값 green.
- 검증 레벨: CLI-fixture

### REQ-048 — `find-external-calls` 배치 시작 메서드 분석
- 유형: Functional / 우선순위: Must
- 설명: 기존 `find-external-calls --file <Processor> --method process --include-di-analysis`가 배치 Processor에서도 `url_properties`를 산출한다(코드 변경 없음, fixture 회귀로 고정).
- 수용기준:
  - Given `SettlementProcessor.java`/`process`, Then DI 분석에 `RateClient`가 `stub_via_wiremock`, `url_properties ⊇ [settlement.rate-url]`.
- 검증 레벨: CLI-fixture

### C. 테스트 생성 (`generate-batch-tests`)

### REQ-018 — 배치 산출물 세트 생성 (진입점 5개)
- 유형: Functional / 우선순위: Must
- 설명: `generate-batch-tests` 파이프라인(Pre-Step → B0~B5)을 fixture의 진입점 5개 전부에 수행해 산출물을 `examples/batch/`에 고정한다. 산출물: `{Job}BatchBlackBoxTest.java` ×4, `PurgeRunnerRunBlackBoxTest.java`, `BatchLauncher.java`, `BatchMeta.java`, Job별 setup/teardown SQL, WireMock 스텁(settlement: success/unavailable), compose `batch` 서비스, `init-db/01-spring-batch-schema.sql`.
- 수용기준:
  - (manual) 작성자가 SKILL.md 체크리스트대로 5개 진입점을 생성하고 `examples/batch/README.md`에 실행 명령·판단을 기록한다.
  - (E2E-B1) Given `examples/batch/`, Then 위 파일이 모두 존재하고 각 테스트 클래스에 대해 `check-test-code --profile batch --batch-map …` exit 0.
- 검증 레벨: manual + E2E

### REQ-019 — exit code 단독 단언 금지
- 유형: Functional / 우선순위: Must
- 설명: 생성된 모든 테스트 메서드는 `BatchMeta`(STATUS·step counts) 또는 업무 테이블을 단언한다. Runner 테스트는 업무 테이블을 단언한다.
- 수용기준:
  - Given 고정 산출물 5개 클래스, When BB2 검사, Then 위반 0. Given exit code만 단언하는 메서드(`batch-invalid`), Then `[BB2]`.
- 검증 레벨: E2E(E2E-B1) + CLI-fixture

### REQ-020 — 대칭 `@ResourceLock` 부착
- 유형: Functional / 우선순위: Must
- 설명: `partitioned` Job 테스트는 접근 테이블마다 `READ`, `shared_scan`/`unknown` Job 테스트는 `READ_WRITE` 락을 가진다. 두 클래스를 동시에 실행하면 같은 테이블을 쓰는 실행 구간이 겹치지 않는다.
- 수용기준:
  - Given `SettlementJobBatchBlackBoxTest`(ORDERS READ, SETTLEMENT READ)·`FullScanJobBatchBlackBoxTest`(ORDERS READ_WRITE), When 두 클래스 동시 실행, Then `batch-runs/{RUN_ID}/*.json`의 `started_at/ended_at` 구간 분석에서 fullScanJob 실행과 settlementJob 실행이 겹치지 않고 두 클래스 모두 green.
  - Given `batch-invalid`의 락 누락 클래스 + `--batch-map`, Then `[BB4]`.
- 검증 레벨: E2E(E2E-B4) + CLI-fixture

### REQ-021 — 실행별 URL 프리픽스 격리
- 유형: Functional / 우선순위: Must
- 설명: `external_isolation.mode == url_prefix`면 실행 args에 `--<url_property>=http://wiremock:8080/t/<tid>`를 넣고 스텁은 `/t/${TID}/…`로 매칭한다.
- 수용기준:
  - Given 고정 스텁 JSON, Then 모든 `urlPathPattern`이 `/t/${TID}/`로 시작(BB5 위반 0). Given 병렬 실행(E2E-B3), Then WireMock `verify` 횟수 단언이 전부 통과.
- 검증 레벨: E2E(E2E-B2, B3)

### REQ-049 — `lock` 격리 모드의 락 생성
- 유형: Functional / 우선순위: Should
- 설명: `external_isolation.mode == lock`이면 생성 테스트 클래스에 `@ResourceLock("wiremock:<external>", mode = READ_WRITE)`가 붙는다. `body_match`면 스텁에 `bodyPatterns`/`queryParameters` 매칭이 있다.
- 수용기준:
  - Given `batch-map.external_isolation.mode == lock`인 batch-map(`check-test-code` selftest 인라인 픽스처), When `check-test-code --profile batch --batch-map`, Then 락 부재 시 `[BB4]` 위반(락 규칙은 테이블·wiremock 공통), 존재 시 PASS.
- 검증 레벨: selftest(check-test-code)

### REQ-022 — Skip Path 테스트 (한도 이내·초과)
- 유형: Functional / 우선순위: Must
- 설명: skip 정책이 있는 Job에 대해 "1건 skip 후 COMPLETED"와 "skip 한도 초과 FAILED" 두 케이스가 생성되고 통과한다.
- 수용기준:
  - (이내) Given 환율 스텁이 특정 주문 1건에만 503, When 실행, Then `STATUS == COMPLETED`, `PROCESS_SKIP_COUNT == 1`, `WRITE_COUNT == 2`, SETTLEMENT 2행.
  - (초과) Given 503 대상 주문 11건(skipLimit 10 초과), When 실행, Then `STATUS == FAILED`, `EXIT_CODE == FAILED`, `ROLLBACK_COUNT ≥ 1`, SETTLEMENT에 해당 파티션 행 0(chunk 롤백 — fixture chunk 100 > 11 이므로 전부 롤백), WireMock 호출 ≥ 11.
- 검증 레벨: E2E(E2E-B2)

### REQ-050 — Job별 생성 케이스 전체 통과
- 유형: Functional / 우선순위: Must
- 설명: 고정 산출물의 네 Job 테스트 클래스 각각에서 Happy/Invalid Input/Error/Skip Path 전 케이스가 green이다(Skip은 정책이 있는 Job만).
- 수용기준:
  - Given `run-batch-job --test-classes <4개 클래스>`, Then 실행 건수 ≥ 12, 실패 0.
- 검증 레벨: E2E(E2E-B2)

### REQ-023 — Runner 테스트 생성·실행
- 유형: Functional / 우선순위: Must
- 설명: `PurgeRunnerRunBlackBoxTest`가 Happy(`--mode=purge`: exit 0 + 만료 주문 삭제 행수 단언)·Dry-run(`--mode=dry-run`: exit 0 + 삭제 0건)·Error(`--mode=bogus`: exit 2 + **ORDERS 행수 불변**) 케이스를 갖고 통과한다. `exit_code.generator == none`인 Runner에는 비0 exit를 기대하지 않는다.
- 수용기준:
  - Given 고정 산출물, When `run-batch-job`, Then 세 케이스 green이며 Error 케이스가 업무 테이블을 단언한다(BB2 위반 0).
  - Given `exit_code.generator == none`인 Runner batch-map + 비0 exit를 단언하는 테스트(`batch-invalid`), Then 경고 `[BB7] generator 없는 Runner에 비0 exit 기대`.
- 검증 레벨: E2E(E2E-B5) + CLI-fixture

### REQ-024 — 슬래시 커맨드 라우팅
- 유형: Functional / 우선순위: Should
- 설명: `/bbtg:create <file>` 라우팅 결정표 — Controller만 해당: `generate-tests`; `inspect-batch --list`(항상 동기 실행, 캐시 미사용)에 등재된 batch/runner만 해당: `generate-batch-tests`; 어느 쪽도 아니거나 양쪽: 사용자에게 확인. `/bbtg:run`은 `*BatchBlackBoxTest`/`*RunBlackBoxTest`면 `run-batch-job`.
- 수용기준:
  - (정적) Given `commands/create.md`·`run.md`, Then 위 결정표의 네 분기 문구와 "inspect-batch --list" 문구가 포함된다(`run_e2e.py::docs_check`).
  - (manual) 작성자가 `SettlementJobConfig.java` → `generate-batch-tests`, `OrderController.java` → `generate-tests`, `Order.java`(둘 다 아님) → 확인 질문을 수행·기록한다.
- 검증 레벨: 정적 + manual

### D. 실행·커버리지 (`run-batch-job`)

### REQ-025 — 커버리지 모드 실행 루프
- 유형: Functional / 우선순위: Must
- 설명: compose 사전 검사 → 인프라 기동(`batch` 프로파일 제외) → `batch` 이미지 빌드 → 이전 `batch-*.exec` 정리 → JUnit 실행 → exec 머지 → 리포트 → 잔존 검사를 한 번에 수행한다. 실행 건수 0 또는 머지 대상 0개면 실패.
- 수용기준:
  - Given 고정 산출물, When `run-batch-job … --test-classes SettlementJobBatchBlackBoxTest`, Then exit 0, `target/site/server-coverage/server-coverage.xml` 생성, `.bbtg/artifacts/coverage/` 산출물.
  - Given 존재하지 않는 클래스명, Then exit 비0 + "실행 건수 0" 메시지(E2E 음성). Given exec 0개를 흉내 낸 디렉터리(selftest), Then "배치 미실행" 실패 반환.
- 검증 레벨: E2E(E2E-B2) + selftest

### REQ-051 — 단일 실행 모드(`--launch`)와 `--no-coverage`
- 유형: Functional / 우선순위: Must
- 설명: `--launch -- <args>`는 배치 1회를 실행하고 exit code·stdout 꼬리를 출력한다. `--no-coverage`는 커버리지 모드에서 JaCoCo 주입·머지·리포트를 생략한다(뮤테이션 게이트의 `--test-cmd`용).
- 수용기준:
  - Given `--launch -- --spring.batch.job.name=fullScanJob bbtg.tid=T1`, Then exit code가 배치 프로세스의 것과 같고 `batch-runs/` 기록 1건. Given `--no-coverage`, Then 테스트 JVM 프로퍼티 `test.batch.jacoco-opts`가 빈 문자열이고 리포트 단계가 생략된다(selftest: 커맨드 조립 검증).
- 검증 레벨: E2E(E2E-B2 보조) + selftest

### REQ-026 — 실행별 exec 머지와 `assess-coverage` 호환
- 유형: Functional / 우선순위: Must
- 설명: 각 실행은 `batch-<tid>.exec`를 쓰고 머지 결과는 `server_dir/server-coverage.exec`에 놓여 기존 `generate_report`·`assess-coverage --dependency-map`이 무변경으로 동작한다.
- 수용기준:
  - Given E2E-B2 실행 후, Then `assess-coverage --classes SettlementProcessor,RateClient --dependency-map dependency-map/settlementJob.md`가 두 클래스 INSTRUCTION ≥ 70% PASS.
  - Given 더미 JVM 3회(selftest, JDK+JaCoCo jar 필요 — 부재 시 SKIP으로 표시), Then exec 3개 생성·머지 파일 1개.
- 검증 레벨: E2E(E2E-B2) + selftest

### REQ-027 — 병렬도 전달
- 유형: Functional / 우선순위: Must
- 설명: `--batch-parallelism N`(기본 2)을 `-Djunit.jupiter.execution.parallel.config.fixed.parallelism=N`으로 변환해 테스트 JVM에 전달한다. `summary.json`은 실행 구간에서 `max_concurrency`를 계산한다.
- 수용기준:
  - Given `--batch-parallelism 4`(selftest), Then 테스트 커맨드에 해당 `-D` 포함; 미지정 시 `=2` (전달 자체는 selftest가 결정론적으로 고정).
  - Given E2E-B3(settlement 클래스에 동시 실행 가능 메서드 ≥ 6, 병렬도 4), Then `summary.json.max_concurrency ≥ 3` (정확히 4는 JVM 기동 타이밍에 따라 flaky하므로 하한만 본다).
- 검증 레벨: selftest + E2E(E2E-B3)

### REQ-028 — 타임아웃 시 컨테이너 제거
- 유형: Functional / 우선순위: Must
- 설명: `BatchLauncher.launch(tid, args, timeout)`가 시간 초과 시 클라이언트 프로세스를 강제 종료하고 `docker rm -f bbtg-<RUN_ID>-<tid>`를 수행한 뒤 `AssertionError`를 던진다.
- 수용기준:
  - Given 환율 스텁 `fixedDelayMilliseconds: 10000`과 `Duration.ofSeconds(2)`인 진단용 테스트(`examples/batch/…/TimeoutDiagnosticTest.java`, `@Tag("diagnostic")`), When 실행, Then `AssertionError` 실패 + 직후 `docker ps -a --filter name=bbtg-<RUN_ID>-` 비어 있음.
  - Given 가짜 `docker` 스텁(PATH 선행 셸 스크립트)과 `sleep`하는 더미 프로세스(selftest, JDK 필요), Then `rm -f <name>` 호출 기록이 남는다.
- 검증 레벨: E2E(E2E-B9) + selftest

### REQ-029 — 정상 종료 누수 게이트
- 유형: Functional / 우선순위: Must
- 설명: `run-batch-job`은 스위트 종료 후 `docker ps -a --filter label=bbtg.run=<RUN_ID>`가 비어 있어야 성공으로 보고하고, 잔존이 있으면 `docker rm -f`로 정리한 뒤 실패로 보고한다.
- 수용기준:
  - Given 정상 스위트, Then 잔존 0 보고 + exit 0(E2E-B7). Given 가짜 `docker ps`가 잔존 1건(selftest), Then 정리 호출 + 실패 반환.
- 검증 레벨: E2E(E2E-B7) + selftest

### REQ-045 — 중단(SIGINT/SIGTERM) 시 정리
- 유형: Functional / 우선순위: Must
- 설명: `run-batch-job`은 SIGINT/SIGTERM 수신 시 같은 라벨 필터로 컨테이너를 정리하고 비0으로 종료한다.
- 수용기준:
  - Given 실행 중 SIGINT(E2E-B10), Then 잔존 0 + exit 비0. Given 시그널 핸들러 단위(selftest), Then 정리 함수가 호출된다.
- 검증 레벨: E2E(E2E-B10) + selftest

### REQ-030 — compose 사전 검사
- 유형: Functional / 우선순위: Should
- 설명: 실행 전 `docker compose config`로 `batch` 서비스의 `profiles: [batch]`와 `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}` 치환을 검사하고 어긋나면 즉시 실패한다.
- 수용기준:
  - Given `JAVA_TOOL_OPTIONS`가 고정 문자열인 compose(selftest 픽스처), Then 실패 + 사유. Given 정상 compose, Then 통과.
- 검증 레벨: selftest

### REQ-031 — 실행 기록 산출물
- 유형: Functional / 우선순위: Should
- 설명: 실행마다 `batch-runs/{RUN_ID}/{tid}.json`(args, exit_code, started_at, ended_at, stdout_tail(200줄), exec_bytes, container)을 남기고 `summary.json`에 `runs`, `total_seconds`, `avg_seconds`, `max_concurrency`를 집계한다.
- 수용기준:
  - Given E2E-B2 후, Then 실행 수 == `{tid}.json` 개수, `summary.json`에 네 키. Given 구간 샘플(selftest), Then `max_concurrency` 계산값이 기대와 같다.
- 검증 레벨: E2E(E2E-B2) + selftest

### REQ-052 — `BatchLauncher` 실행 계약
- 유형: Functional / 우선순위: Must
- 설명: `BatchLauncher`는 **Docker 전략만** 구현한다(로컬 `java -jar` 모드는 REQ-041로 연기, 코드 미포함). `test.batch.launch-argv`(JSON 배열)·`test.batch.jacoco-opts`·`test.run.id`를 읽어 `docker compose … run --rm --name bbtg-<RUN_ID>-<tid> --label bbtg.run=<RUN_ID> -e JAVA_TOOL_OPTIONS=<opts> batch <args>`를 조립하고, stdout/stderr를 별도 스레드로 드레인한다. 템플릿 소스는 `skills/generate-batch-tests/templates/BatchLauncher.java`(+ `BatchMeta.java`)에 둔다.
- 수용기준:
  - Given 공백 포함 compose 경로가 든 argv JSON(selftest, `javac`로 템플릿 컴파일 후 `--dry-run` 진입점 호출), Then 조립된 명령 토큰이 경로를 분할하지 않고 `--name`·`--label`·`-e`가 `run` 뒤에 온다.
  - Given 64KB stdout을 쏟는 더미 프로세스(selftest, JDK 필요), Then 교착 없이 종료한다.
- 검증 레벨: selftest (JDK 없으면 SKIP 표시)

### REQ-032 — 메타 스키마 provisioning
- 유형: Functional / 우선순위: Must
- 설명: `provision_required == true`면 Pre-Step이 `docker/init-db/01-spring-batch-schema.sql`을 jar 내부 리소스에서 생성한다. 이 파일 없이 실행하면 `BatchMeta`가 "메타 미기록"으로 실패한다(음성 대조).
- 수용기준:
  - Given fixture(`initialize-schema` 미설정), Then Pre-Step 산출물에 해당 파일이 있고 E2E-B2 green. Given 그 파일을 제외하고 DB를 재생성한 뒤 실행(E2E-B13), Then 테스트가 10초 이내 "메타 미기록" 메시지로 실패.
- 검증 레벨: E2E(E2E-B13)

### REQ-033 — 엄격 validator Job의 식별·실행
- 유형: Functional / 우선순위: Must
- 설명: `identity_param.injected == false`인 Job(`strictJob`)에 대해 생성 args에 `bbtg.tid`가 없고 허용 키(`asOfDate`)를 고유화해 실행·식별하며 테스트가 통과한다.
- 수용기준:
  - Given 고정 산출물 `StrictJobBatchBlackBoxTest`, Then 소스에 `bbtg.tid` 문자열 부재, `BatchMeta.findExecutionByParam("strictJob","asOfDate",…)` 사용, `run-batch-job` green.
- 검증 레벨: E2E(E2E-B11)

### REQ-034 — `unknown` 판정 Job의 생성·실행
- 유형: Functional / 우선순위: Should
- 설명: `legacyJob`(unknown → `--parallel-override shared_scan` 기록)에 대한 생성 테스트가 `READ_WRITE` 락을 갖고 통과한다.
- 수용기준:
  - Given `batch-map/legacyJob.json`의 `override`, Then `LegacyJobBatchBlackBoxTest`에 `@ResourceLock(value="table:ORDERS", mode=READ_WRITE)`, `run-batch-job` green.
- 검증 레벨: E2E(E2E-B12)

### REQ-035 — 뮤테이션 게이트 호환 (판정)
- 유형: Functional / 우선순위: Must
- 설명: 다음 완전한 명령 계약으로 `assess-mutation`이 `SettlementProcessor.process`에 대해 UNDETERMINED가 아닌 PASS/FAIL을 낸다. E2E는 고정 산출물을 커밋한 **스크래치 git 저장소**(clean)에서 실행하므로 `--allow-dirty`를 쓰지 않는다.
  ```bash
  python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
    --file src/main/java/com/example/settle/batch/SettlementProcessor.java --method process --max-mutants 8 \
    --build-cmd "mvn -q -DskipTests package" \
    --restart-cmd "docker compose -f docker/docker-compose.yml -p <name> build batch" \
    --test-cmd "python3 $CLAUDE_PLUGIN_ROOT/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml -p <name> --test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package com.example.settle --db-url … " \
    --work-dir .
  ```
- 수용기준:
  - Given 위 명령, Then 산출물 `verdict ∈ {PASS, FAIL}`, `mutants_executed ≥ 6`, 종료 후 `git status --porcelain`이 비어 있다(소스 복원).
- 검증 레벨: E2E(E2E-B6)

### REQ-053 — 뮤테이션 게이트 소요 시간
- 유형: Non-functional / 우선순위: Should
- 설명: REQ-035 실행의 총 소요(베이스라인 1회 + 뮤턴트 8개 × (빌드 + 이미지 재빌드 + 스위트))가 **잠정 상한 40분** 이내다. 상한은 E2E-B6 첫 측정 후 `examples/batch/README.md`에 측정값과 함께 기록하고, 측정값의 1.5배로 1회 개정할 수 있다(개정 사실을 이 REQ와 매트릭스에 남긴다).
- 수용기준:
  - Given E2E-B6 실행, Then `mutation/result.json.elapsed_seconds ≤ 2400`(또는 개정값).
- 검증 레벨: E2E(E2E-B6)

### REQ-036 — 병렬 안정성 (Non-functional)
- 유형: Non-functional / 우선순위: Must
- 설명: 네 Job + Runner 스위트를 `--batch-parallelism 4`로 5회 반복해도 flaky 0건이다.
- 수용기준:
  - Given 고정 산출물 전체, When 5회 반복, Then 5회 모두 green.
- 검증 레벨: E2E(E2E-B3)

### REQ-037 — HTTP 파이프라인 회귀 0 (Non-functional)
- 유형: Non-functional / 우선순위: Must
- 설명: 기존 fixture 23케이스가 기대값 변경 없이 green이고(신규 17건 포함 총 40건), selftest 15스위트가 CI `tests`(Python 3.12/3.13, tree-sitter 설치)와 `compat-py39`(Python 3.9 `compileall` + tree-sitter 없는 selftest) 두 job에서 green이다.
- 수용기준:
  - Given 최종 브랜치, When CI `tests` job, Then `run_tests.py` 40/40 + `run_selftests.py` 15/15. When `compat-py39` job, Then `compileall` 성공 + selftest 15/15(폴백 경로).
- 검증 레벨: CLI-fixture + selftest (CI job 이름으로 추적)

### REQ-038 — 선행 리팩터의 동작 보존 (Non-functional)
- 유형: Non-functional / 우선순위: Must
- 설명: `server-coverage`·`dependency-map`의 공용 함수를 `common_lib/coverage_tools.py`·`common_lib/sql_tables.py`로 옮긴 커밋 단독으로 기존 selftest와 fixture가 green이다.
- 수용기준:
  - Given 리팩터 커밋 체크아웃, Then `server-coverage/selftest.py` 38/38, `dependency-map/selftest.py` 33/33, `run_tests.py` 23/23.
- 검증 레벨: selftest + CLI-fixture

### REQ-039 — `BatchMeta` 실행 식별 (정상·0건)
- 유형: Functional / 우선순위: Must
- 설명: `BatchMeta.findExecutionByParam(job, name, value)`는 5.x `BATCH_JOB_EXECUTION_PARAMS` 컬럼 구성으로 조회해 정확히 1건을 돌려준다. 0건이면 최대 10초 polling(500ms 간격) 후 "메타 미기록: job=<j> <name>=<value>" 메시지로 실패한다. 시각 조건은 쓰지 않는다.
- 수용기준:
  - Given 정상 실행(E2E-B2), Then 1건 식별. Given 메타 미기록(E2E-B13 음성), Then 10±1초 내 실패 + 메시지.
- 검증 레벨: E2E(E2E-B2, B13)

### REQ-046 — `BatchMeta` 식별 중복 실패
- 유형: Functional / 우선순위: Must
- 설명: 같은 식별 파라미터 값에 2건 이상의 `JOB_EXECUTION_ID`가 매칭되면 polling 없이 즉시 "식별 중복" 실패를 낸다.
- 수용기준:
  - Given H2 인메모리에 5.x 메타 스키마와 동일 파라미터 2행을 넣은 JDBC 픽스처(selftest, JDK 필요 — `BatchMeta.java` 템플릿 컴파일), Then 즉시(1초 이내) 예외 메시지 "식별 중복".
- 검증 레벨: selftest

### REQ-047 — `BatchMeta` 6.x 컬럼 분기
- 유형: Functional / 우선순위: Should
- 설명: `DatabaseMetaData.getColumns`로 PARAMS 테이블 컬럼 구성을 판별해 6.x 구성이면 6.x 조회 SQL을 선택한다. 런타임 검증은 범위 밖(REQ-044).
- 수용기준:
  - Given 6.x 합성 스키마의 H2(selftest), Then 6.x 분기 SQL이 선택되고 1건 식별. Given 5.x 스키마, Then 5.x 분기.
- 검증 레벨: selftest

### REQ-040 — 문서·버전 갱신
- 유형: Functional / 우선순위: Should
- 설명: README(KO/EN)·`plugin.json`·CI 주석을 갱신한다.
- 수용기준(`run_e2e.py::docs_check`, 정적):
  - README 양어에 문자열 `inspect-batch`, `run-batch-job`, `generate-batch-tests`, `springboot-batch`, `examples/batch`, `batch-map/`, `batch-runs/`, `batch-output/`, "6.x" 범위 문구, "JobLauncherTestUtils"(다른 층 설명 문단), 설계 문서 링크 `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`가 있다.
  - README의 셀프테스트 수가 15, fixture 케이스 수가 40으로 갱신돼 있다. `.github/workflows/ci.yml` 주석의 "23케이스"가 "40케이스"로 갱신돼 있다.
  - `plugin.json.version == "1.2.0"`, `keywords ⊇ {spring-batch, batch}`.
- 검증 레벨: 정적

### E. 연기·범위 외

### REQ-041 — 로컬 런처 모드 (`--launcher local`)
- 우선순위: Could — **이번 릴리스에서 코드·문서 모두 제외**(미검증 CLI 미노출). spec §4.3에서 후속 항목으로 이동(§13.5). 🔵

### REQ-042 — 단일 exec 모드 (`--single-exec`)
- 우선순위: Could — 이번 릴리스에서 제외. spec §5.4 후속 항목으로 이동. 🔵

### REQ-043 — 메타 이력 정리 (`--purge-meta-older-than`)
- 우선순위: Could — 이번 릴리스에서 제외. spec §5.3 후속 항목으로 이동. 🔵

### REQ-044 — 범위 외 (Won't, 이번 사이클)
- Spring Batch 6.x 런타임 실행, `@Scheduled`/Quartz(2차), JobRunr/db-scheduler/메시지 수신형(3차), H2/Oracle 메타 자동 처리, `troubleshoot-failures` 배치 카테고리 2종, MariaDB/PostgreSQL **Docker E2E**(selftest 매개변수화로만 검증 — REQ-009). 🔵

### REQ 불필요 항목 (고아 점검용 기록)
spec의 다음 서술은 비행위적(설명·근거)이거나 다른 REQ의 수용기준에 포함되어 별도 REQ를 두지 않는다: §3.3 O5 출력 파일 단언(fixture에 파일 Writer 없음 — 2차 fixture에서 검증), §5.3 "메타테이블은 teardown에서 삭제하지 않음"(REQ-022/050의 teardown SQL에 메타 DELETE가 없음을 BB 공통 검사 "teardown 과대범위"가 보장), §5.5 기본 병렬도 2(REQ-027 수용기준에 포함), §4.2 selftest JDK-less skip(각 selftest REQ에 "JDK 없으면 SKIP 표시"로 기재), §4.3 Runner Error Path 규칙(REQ-023 BB7).

---

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 | Level | Status |
|--------|----------|-------------|-------|--------|
| REQ-001 | 배치 진입점 열거 | `run_tests.py::springboot-batch::inspect-batch(list)` | CLI-fixture | 🟢 green |
| REQ-002 | Job 구조 산출 | `run_tests.py::springboot-batch::inspect-batch(settlementJob)`, `inspect-batch/selftest.py::REQ-002` | CLI-fixture+selftest | 🟢 green |
| REQ-003 | JobParameters·validator 계약 | `run_tests.py::springboot-batch::inspect-batch(settlementJob)`, `::inspect-batch(fullScanJob)`, `inspect-batch/selftest.py::REQ-003` | CLI-fixture+selftest | 🟢 green |
| REQ-004 | identity_param 선택 | `run_tests.py::springboot-batch::inspect-batch(settlementJob)`, `::inspect-batch(fullScanJob)`, `::inspect-batch(strictJob)`, `inspect-batch/selftest.py::REQ-004` | CLI-fixture+selftest | 🟢 green |
| REQ-005 | parallel_safety 판정 | `run_tests.py::springboot-batch::inspect-batch(settlementJob)`, `::inspect-batch(fullScanJob)`, `::inspect-batch(legacyJob)`, `inspect-batch/selftest.py::REQ-005` | CLI-fixture+selftest | 🟢 green |
| REQ-006 | `--parallel-override` | `run_tests.py::springboot-batch::inspect-batch(legacyJob-override)`, `inspect-batch/selftest.py::REQ-006` | CLI-fixture+selftest | 🟢 green |
| REQ-007 | external_isolation 확정 | `run_tests.py::springboot-batch::inspect-batch(external-calls)`, `inspect-batch/selftest.py::REQ-007` | CLI-fixture+selftest | 🟢 green |
| REQ-008 | Runner 탐지 | `run_tests.py::springboot-batch::inspect-batch(runner)`, `inspect-batch/selftest.py::REQ-008` | CLI-fixture+selftest | 🟢 green |
| REQ-009 | schema_init 계산 (prepare-test-env) | `run_tests.py::springboot-batch::prepare-test-env`, `prepare-test-env/selftest.py::REQ-009` | CLI-fixture+selftest | 🟢 green |
| REQ-010 | 미지원·미탐지 처리 | `inspect-batch/selftest.py::REQ-010`, `run_tests.py::springboot-mybatis::inspect-batch(none)` | selftest+CLI-fixture | 🟢 green |
| REQ-011 | `dependency-map --entry-kind batch` | `run_tests.py::springboot-batch::dependency-map`, `dependency-map/selftest.py::REQ-011`, 기존 fixture 3개 `dependency-map` | CLI-fixture+selftest | 🟢 green |
| REQ-012 | `plan-tests --entry-kind batch` | `run_tests.py::springboot-batch::plan-tests` | CLI-fixture | 🟢 green |
| REQ-013 | `collect-key-params` 배치 소스 | `plan-tests/selftest.py::REQ-013`, `run_tests.py::springboot-batch::plan-tests` | selftest+CLI-fixture | 🟢 green |
| REQ-014 | `derive-test-data --dependency-map` | `run_tests.py::springboot-batch::derive-test-data`, `derive-test-data/selftest.py::REQ-014` | CLI-fixture+selftest | 🟢 green |
| REQ-015 | `scan-test-assets --entry` | `scan-test-assets/selftest.py::REQ-015` | selftest | 🟢 green |
| REQ-016 | `check-test-code --profile batch` | `run_tests.py::check-test-code::batch-valid`, `::batch-invalid`, `check-test-code/selftest.py::REQ-016` | CLI-fixture+selftest | 🟢 green |
| REQ-017 | `prepare-test-env` batch 섹션 | `run_tests.py::springboot-batch::prepare-test-env`, 기존 fixture 3개 `prepare-test-env` | CLI-fixture | 🟢 green |
| REQ-048 | `find-external-calls` 배치 Processor | `run_tests.py::springboot-batch::find-external-calls` | CLI-fixture | 🟢 green |
| REQ-018 | 산출물 세트 생성(5개) | `examples/batch/README.md` 체크리스트 `REQ-018`, `run_e2e.py::E2E-B1` | manual+E2E | 🟢 green |
| REQ-019 | exit code 단독 단언 금지 | `run_e2e.py::E2E-B1`, `run_tests.py::check-test-code::batch-invalid` | E2E+CLI-fixture | 🟢 green |
| REQ-020 | 대칭 ResourceLock | `run_e2e.py::E2E-B4`, `run_tests.py::check-test-code::batch-invalid` | E2E+CLI-fixture | 🟢 green |
| REQ-021 | URL 프리픽스 격리 | `run_e2e.py::E2E-B2`, `::E2E-B3` | E2E | 🟢 green |
| REQ-049 | `lock` 모드 락 생성 | `check-test-code/selftest.py::REQ-049` | selftest | 🟢 green |
| REQ-022 | Skip Path(이내·초과) | `run_e2e.py::E2E-B2` | E2E | 🟢 green |
| REQ-050 | Job별 생성 케이스 전체 통과 | `run_e2e.py::E2E-B2` | E2E | 🟢 green |
| REQ-023 | Runner 테스트 | `run_e2e.py::E2E-B5`, `run_tests.py::check-test-code::batch-invalid` | E2E+CLI-fixture | 🟢 green |
| REQ-024 | 커맨드 라우팅 | `run_e2e.py::docs_check`, `run_e2e.py::E2E-B14`, `examples/batch/README.md` 체크리스트 `REQ-024` | 정적+manual | 🟢 green |
| REQ-025 | 커버리지 모드 루프 | `run_e2e.py::E2E-B2`, `run-batch-job/selftest.py::REQ-025` | E2E+selftest | 🟢 green |
| REQ-051 | `--launch`·`--no-coverage` | `run_e2e.py::E2E-B2`, `run-batch-job/selftest.py::REQ-051` | E2E+selftest | 🟢 green |
| REQ-026 | exec 머지·assess-coverage 호환 | `run_e2e.py::E2E-B2`, `run-batch-job/selftest.py::REQ-026` | E2E+selftest | 🟢 green |
| REQ-027 | 병렬도 전달 | `run-batch-job/selftest.py::REQ-027`, `run_e2e.py::E2E-B3` | selftest+E2E | 🟢 green |
| REQ-028 | 타임아웃 컨테이너 제거 | `run_e2e.py::E2E-B9`, `run-batch-job/selftest.py::REQ-028` | E2E+selftest | 🟢 green |
| REQ-029 | 정상 종료 누수 게이트 | `run_e2e.py::E2E-B7`, `run-batch-job/selftest.py::REQ-029` | E2E+selftest | 🟢 green |
| REQ-045 | 중단 시 정리 | `run_e2e.py::E2E-B10`, `run-batch-job/selftest.py::REQ-045` | E2E+selftest | 🟢 green |
| REQ-030 | compose 사전 검사 | `run-batch-job/selftest.py::REQ-030` | selftest | 🟢 green |
| REQ-031 | 실행 기록 산출물 | `run_e2e.py::E2E-B2`, `run-batch-job/selftest.py::REQ-031` | E2E+selftest | 🟢 green |
| REQ-052 | BatchLauncher 실행 계약 | `run-batch-job/selftest.py::REQ-052` | selftest | 🟢 green |
| REQ-032 | 메타 스키마 provisioning | `run_e2e.py::E2E-B13` | E2E | 🟢 green |
| REQ-033 | 엄격 validator Job | `run_e2e.py::E2E-B11` | E2E | 🟢 green |
| REQ-034 | unknown Job 생성·실행 | `run_e2e.py::E2E-B12` | E2E | 🟢 green |
| REQ-035 | 뮤테이션 게이트 판정 | `run_e2e.py::E2E-B6` | E2E | 🟢 green |
| REQ-053 | 뮤테이션 소요 시간 | `run_e2e.py::E2E-B6` | E2E | 🟢 green |
| REQ-036 | 병렬 안정성 | `run_e2e.py::E2E-B3` | E2E | 🟢 green |
| REQ-037 | HTTP 회귀 0 | CI `tests` job(`run_tests.py` 40/40, `run_selftests.py` 15/15; 2차에서 수치 갱신: 50/50, 17/17), CI `compat-py39` job; 로컬 `run_e2e.py::E2E-B8` | CLI-fixture+selftest | 🟢 green |
| REQ-038 | 리팩터 동작 보존 | 리팩터 커밋에서 `server-coverage/selftest.py`, `dependency-map/selftest.py`, `run_tests.py` | selftest+CLI-fixture | 🟢 green |
| REQ-039 | BatchMeta 식별(정상·0건) | `run_e2e.py::E2E-B2`, `::E2E-B13` | E2E | 🟢 green |
| REQ-046 | BatchMeta 식별 중복 | `run-batch-job/selftest.py::REQ-046` | selftest | 🟢 green |
| REQ-047 | BatchMeta 6.x 분기 | `run-batch-job/selftest.py::REQ-047` | selftest | 🟢 green |
| REQ-040 | 문서·버전 갱신 (2차에서 수치 갱신: 1.3.0, 50케이스·17스위트) | `run_e2e.py::docs_check` | 정적 | 🟢 green |
| REQ-041 | 로컬 런처 모드 | — | — | 🔵 deferred (Could, 코드 제외) |
| REQ-042 | 단일 exec 모드 | — | — | 🔵 deferred (Could, 코드 제외) |
| REQ-043 | 메타 이력 정리 | — | — | 🔵 deferred (Could, 코드 제외) |
| REQ-044 | 범위 외 | — | — | 🔵 out-of-scope (Won't) |

Coverage: 49/49 green (100%) — target 100% (대상: Must 38 + 미연기 Should 11 = 49; Could 3 deferred(🔵), Won't 1) — 2026-10-17 Task 13 최종 회귀: run_tests 40/40, run_selftests 15/15, compileall 0, E2E-B8·B14·docs_check PASS. 이전 기록: Task 12 E2E-B1~B7·B9~B13 통과, REQ-053 첫 측정 279s(E2E-B6 235s) ≤ 2400s 로 상한 개정 없음

- Must(38): 001 002 003 004 005 007 008 009 011 012 013 014 016 017 048 018 019 020 021 022 050 023 025 051 026 027 028 029 045 032 033 035 036 037 038 039 046 052
- Should(11): 006 010 015 024 030 031 049 034 053 047 040

---

## 부록 A — `tests/run_tests.py` 신규 케이스 17건

| fixture | case-id | 내용 |
|---|---|---|
| springboot-batch | `inspect-stack` | 기존 스킬(allowlist) |
| springboot-batch | `dependency-map` | `--entry-kind batch --batch-map` (REQ-011) |
| springboot-batch | `plan-tests` | `--entry-kind batch --batch-map` (REQ-012, 013) |
| springboot-batch | `find-external-calls` | Processor (REQ-048) |
| springboot-batch | `prepare-test-env` | batch 섹션 (REQ-009, 017) |
| springboot-batch | `derive-test-data` | `--dependency-map` (REQ-014) |
| springboot-batch | `inspect-batch(list)` | REQ-001 |
| springboot-batch | `inspect-batch(settlementJob)` | REQ-002, 003, 004, 005 |
| springboot-batch | `inspect-batch(fullScanJob)` | REQ-003, 004, 005 |
| springboot-batch | `inspect-batch(strictJob)` | REQ-004 |
| springboot-batch | `inspect-batch(legacyJob)` | REQ-005 |
| springboot-batch | `inspect-batch(legacyJob-override)` | REQ-006 |
| springboot-batch | `inspect-batch(runner)` | REQ-008 |
| springboot-batch | `inspect-batch(external-calls)` | REQ-007 |
| springboot-mybatis | `inspect-batch(none)` | REQ-010, `expect_exit_nonzero` |
| check-test-code | `batch-valid`, `batch-invalid` | REQ-016, 019, 020, 023 (2건) |

`springboot-batch`의 `skills` allowlist = `inspect-stack, dependency-map, plan-tests, find-external-calls, prepare-test-env, derive-test-data`(`inspect-auth` 제외). 기존 23 + 14 + 1 + 2 = **40**.

## 부록 B — 3-벤더 리뷰 반영 내역 (요구사항명세, 1라운드)

### B.1 Claude Sonnet — 16건

| ID | 심각도 | 판정 | 반영 |
|---|---|---|---|
| I1 하네스에 케이스 ID 없음·fixture 추가 시 7스킬 전부 실행 | critical | 채택 | "검증 레벨" 절의 하네스 확장(`skills` allowlist + `pre_cases`/`extra_cases`), 매트릭스 ID 전면 재작성, 총 40건 명시(plan 리뷰에서 39→40 정정), 부록 A |
| I2 비0 exit 수용기준 표현 불가 | important | 채택 | `expect_exit_nonzero` + 일부는 selftest subprocess로 이동(REQ-010·011·015) |
| I3 selftest `test_*` 함수 없음·REQ-ID 태깅 규약 부재 | important | 채택 | `check("REQ-xxx: …")` 규약, 매트릭스 `<skill>/selftest.py::REQ-xxx` |
| I4 생성 E2E 순환성·고정 산출물 범위 누락 | important | 채택 | "생성 산출물의 성격" 절, REQ-018을 진입점 5개로 확장, 변형 fixture 대신 `legacyJob` 추가 |
| I5 고아 행위 13건 | important | 채택 | REQ-049(lock/body_match), REQ-002(split·리터럴 우선), REQ-051(`--launch`/`--no-coverage`), REQ-024 결정표, REQ-048, REQ-023 BB7, REQ-008(@EnableTask), REQ-052(BatchLauncher 계약); 나머지는 "REQ 불필요 항목"에 기록 |
| I6 REQ-012/013/022/016 수용기준 부족 | important | 채택 | 각 REQ에 GWT 추가, REQ-050 신설 |
| I7 fullScan·strict·Runner 생성 REQ 부재 | important | 채택 | REQ-018 5개 진입점 |
| I8 selftest 전제(JaCoCo jar·템플릿 소스·가짜 docker) 미기술 | important | 채택 | REQ-052 템플릿 경로, 각 selftest에 "JDK 없으면 SKIP 표시", REQ-026 JaCoCo jar 전제 |
| I9 REQ-035 상한 미정 | important | 채택 | REQ-035(판정, Must) / REQ-053(시간, Should, 잠정 40분 + 개정 규칙) 분리 |
| I10 schema_init 소유자 모호 | important | 채택 | `prepare-test-env` 단일 소유(REQ-009), spec §4.1 JSON에서 제거(§13.5) |
| I11 `max_concurrency` spec 근거 없음·도달 가능성 | recommended | 채택 | REQ-027·031에 정의, settlement 클래스 동시 실행 가능 메서드 ≥ 6 명시, spec §4.2 보강(§13.5) |
| I12 복합 REQ 분할 | recommended | 부분 채택 | REQ-029→029+045, REQ-039→039+046+047 분할. REQ-004·025는 한 행위(선택 규칙/루프)로 유지하되 수용기준을 절별로 열거 |
| I13 DoD "≥1개" 약함 | recommended | 채택 | 머리말 DoD를 "명시된 수용 테스트 전부 통과 + E2E·CI 전부 green"으로 |
| I14 REQ-024 manual 표기·REQ-037 CI job 참조 | recommended | 채택 | 반영 |
| I15 23건 표현 | recommended | 채택 | "기존 23 무변경 + 신규 17 = 40"(plan 리뷰에서 산술 정정) |
| I16 REQ-040 검사 항목 누락 | recommended | 채택 | 문자열·수치·키워드·링크 검사 확장 |

### B.2 GPT (kiro gpt-5.6-terra) — 9건

| ID | 심각도 | 판정 | 반영 |
|---|---|---|---|
| I1 `assess-mutation` 필수 `--build-cmd` 누락·dirty 트리 | critical | 채택 | REQ-035 완전 명령 계약 + 스크래치 git 저장소(clean)에서 실행 |
| I2 라우팅 결정표 spec 불일치 | important | 채택 | REQ-024 결정표(네 분기) |
| I3 Runner Error Path가 exit code만 | important | 채택 | REQ-023에 ORDERS 불변 단언 + dry-run 케이스 |
| I4 skip 한도 초과 FAILED 미검증 | important | 채택 | REQ-022 (초과) 수용기준 |
| I5 식별 중복 경로 미검증 | important | 채택 | REQ-046 H2 JDBC selftest |
| I6 REQ-041~043이 spec에선 현재 기능 | important | 채택 | 세 옵션을 이번 릴리스 코드에서 제외, spec 후속 항목으로 이동(§13.5) |
| I7 MariaDB/PostgreSQL 미검증 | important | 채택 | REQ-009 selftest 매개변수화; Docker E2E는 범위 외로 명시(REQ-044) |
| I8 시간 상한 미정 | important | 채택 | REQ-053 |
| I9 `supported` JSON 경로 불명확 | recommended | 채택 | `batch.supported`, 비지원 시 `schema_init` 필드값 명시 |

### B.3 Gemini 슬롯 (폴백 `kiro glm-5`, v2 대상) — 8건

`agy gemini-3.8-flash-high`는 두 번 모두 4분 타임아웃으로 출력이 없어 체인의 `kiro glm-5`로 대체했다.

| ID | 심각도 | 판정 | 반영 / 기각 사유 |
|---|---|---|---|
| I1 `tests/springboot-batch` 부재 | critical | **기각** | 요구사항명세는 구현 전 문서이며 fixture는 spec §12 #2에서 만든다. "구현 순서 전제" 절로 명시 |
| I2 `validate-fixtures/batch-*` 부재 | critical | **기각** | 동일(#9에서 생성) |
| I3 `examples/batch/` 부재 | critical | **기각** | 동일(#12·REQ-018 manual 단계에서 생성) |
| I4 plugin.json 1.1.6 vs 1.2.0 | important | 기각(설명 추가) | 버전 상승은 REQ-040의 범위. "구현 순서 전제"에 명시 |
| I5 신규 16건과 fixture 생성 순서 | important | 채택 | "구현 순서 전제" — fixture와 하네스 확장을 같은 task에서, 신규 케이스는 red로 등록 |
| I6 REQ-052 로컬 모드 불일치 | important | 채택 | REQ-052에 "Docker 전략만 구현" 명시 |
| I7 `legacyJob` 구조 미정의 | important | 채택 | REQ-005에 Reader·Writer·validator 구조 명시 |
| I8 용어 정의 부재 | recommended | 채택 | "용어" 절 신설 |
