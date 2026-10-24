---
name: plan-tests
description: >
  collect-key-params와 collect-test-scenarios 출력을 통합하여 필수 테스트 케이스 매핑 산출물을 자동 생성합니다.
  RED 파라미터의 모든 분기 조건(BRANCH_CONDITION, EQUALITY_CHECK)에서 분기값을 파싱하여
  각 값별로 필수 Happy Path/Invalid Input/Error Path 테스트 케이스를 도출합니다.
  산출물은 .bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md에 저장되며,
  이후 테스트 코드 생성 시 이 산출물의 체크리스트를 1:1 대조하여 누락을 방지합니다.
---

# Generate Test Plan

`collect-key-params`의 파라미터 영향도 분석과 `collect-test-scenarios`의 분기 시나리오를 통합하여,
필수 테스트 케이스 매핑 산출물을 자동 생성하는 스킬입니다.

## 목적

- 파라미터 분석 결과를 테스트 케이스로 변환할 때 누락 방지
- RED 파라미터의 모든 분기값(MOBILE, M2M, BLANK, C, P, R 등)별로 필수 케이스 자동 도출
- 산출물이 체크리스트 역할 → 테스트 코드 생성 시 빠뜨리면 바로 확인 가능
- 동일 API에 대해 반복 요청해도 항상 동일한 테스트 케이스 목록 보장

## Usage

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --file <SERVICE_FILE> --method <METHOD_NAME>
```

## Arguments

- `--file` (`--entry-kind http`일 때 필수): Service Java 파일 경로
- `--method` (`--entry-kind http`일 때 필수): 분석 대상 메서드명
- `--entry-kind` (선택): `http`(기본) | `batch` | `scheduled` | `listener` | `dbjob`. `batch`는 아래 "배치 모드", `scheduled`는 "스케줄 모드", `listener`는 "리스너 모드", `dbjob`은 "DB 저장 잡 모드" 참조.
- `--external-calls` (선택, `--entry-kind scheduled`): `find-external-calls` 산출물 JSON — `event_publish` 항목으로 `scheduledPublish_<method>` 를 결정
- `--batch-map` (`--entry-kind batch|scheduled|listener|dbjob`일 때 필수): `inspect-batch`가 만든 batch-map JSON 경로
- `--http-method` (선택): HTTP 메서드 오버라이드 (GET, POST, PUT, DELETE).
  생략 시 **대상 핸들러에 붙은** 매핑 어노테이션(`@GetMapping` 등,
  `@RequestMapping(method=...)` 포함)에서 자동 감지한다. Service 파일이면 그 메서드를
  호출하는 컨트롤러 핸들러를 찾아 감지하며, 실패 시 POST.
- `--output` (선택): 산출물 저장 디렉토리 (기본: `.bbtg/artifacts/test-plan`)
- `--key-params-output` (선택): `collect-key-params` 원본 JSON 저장 디렉토리
  (기본: `--output`의 형제 `key-params`). `mutate-red-params --params-json`이 이 파일을 읽는다.

## 내부 동작

1. `collect-key-params` 실행 (lib/collect-key-params/) → RED 파라미터 + 분기 조건 추출
   → 원본 JSON을 `.bbtg/artifacts/key-params/{ClassName}_{MethodName}.json`에 저장한다 (D8).
   generate-tests Step 2-B의 `mutate-red-params --params-json`이 이 경로를 참조한다.
   이때 JSON에 **감지된 `http_method`와 파라미터별 `http_name`**(컨트롤러 핸들러의
   `@RequestParam`/`@PathVariable`/`request.getParameter` 이름)을 함께 싣는다 (B4) —
   mutate-red-params는 이 값으로 요청 메서드와 실제 요청 파라미터명(예: `order_id`)을 쓴다.
2. `collect-test-scenarios` 실행 (lib/collect-test-scenarios/) → exception_paths + business_branches 추출.
   throw 분기 외에 **상태값 동등 비교 + 조기 return 분기**
   (예: `if ("CANCELLED".equals(order.get("STATUS"))) return null;`)도 Happy Path
   분기 진입 시나리오(`source=early_return`)로 낸다 (B2).
3. RED 파라미터의 BRANCH_CONDITION/EQUALITY_CHECK에서 분기값 파싱
4. 각 분기값별 필수 테스트 케이스 생성:
   - null/empty + ERROR_TRIGGER → Invalid Input
   - 각 분기값 (MOBILE, C, P, R 등) → Happy Path
   - 2개 이상 분기값이 있으면 else(기타) 경로 → Happy Path
   - DB_WHERE만 있는 파라미터 → Error Path — 조회 결과 null 검사의 **방향**을 따른다 (E1):
     `조회결과 != null → throw`(result_check=throw_if_present)는 `errorPath_{param}_duplicate`
     (데이터가 이미 존재/중복 시 예외, happy = 미존재), `== null → throw`(throw_if_absent)는
     `errorPath_{param}_noData`(데이터 미존재 시 예외, happy = 존재). 방향 정보가 없을 때만
     기존 noData 폴백("미존재 시 예외 또는 빈 응답")을 쓴다.
   - STREAM_FILTER → Error Path (필터 미통과)
5. collect-test-scenarios의 미커버 시나리오 보충
6. **DTO Bean Validation 제약 반영** (아래 참조)
7. 마크다운 산출물 저장 + JSON stdout 출력

## DTO Bean Validation 제약 반영

정적 taint 분석은 `@NotNull`/`@Size` 같은 선언적 제약을 보지 못한다. 그래서 제약만 있고
서비스 코드에 if 분기가 없는 API는 Invalid Input이 0건으로 나왔다. 이 스킬은 메서드 시그니처의
DTO 타입(및 `@Valid`로 연결된 중첩 DTO)을 찾아 필드 제약을 읽고 케이스를 생성한다.

**클래스형 DTO와 `record` DTO를 모두 지원한다 (D2).** record는 필드 선언(`private String x;`)이
없고 헤더의 컴포넌트 목록(`record Req(@NotBlank String userId, @NotNull @Min(1) Integer score)`)이
계약이므로 별도로 파싱한다. 접근제어자 기반 필드 정규식만 쓰던 시절에는 record DTO의 제약이
0건으로 잡혀 Invalid Input 계획이 통째로 비었다.

| 어노테이션 | 생성되는 케이스 |
|-----------|----------------|
| `@NotNull` | 필드 생략(null) |
| `@NotEmpty` / `@NotBlank` | 빈 값 / 공백만 |
| `@Size(min,max)` / `@Length` | max+1 길이, min-1 길이 (각 1건) |
| `@Min` / `@Max` / `@DecimalMin` / `@DecimalMax` | 경계 밖 값 |
| `@Pattern(regexp)` | 정규식 위반 값 |
| `@Email` | 이메일 형식 위반 |
| `@Positive` / `@Negative` / `@PositiveOrZero` / `@NegativeOrZero` | 부호 위반 |
| `@AssertTrue` / `@AssertFalse` | 반대 boolean |
| `@Past` / `@Future` (+`OrPresent`) | 반대 방향 날짜 |
| `@Digits(integer,…)` | 자릿수 초과 |

규칙:

- **한 케이스에는 위반을 정확히 1건만 주입한다.** 한 요청에 여러 위반을 몰아넣으면 단축평가로
  첫 조건만 검증되고 나머지는 검증되지 않은 채 통과한다.
- 각 케이스의 `case_rule` 컬럼에 근거 어노테이션이 그대로 기록된다.
- 컨트롤러 파라미터에 `@Valid`/`@Validated`가 없으면 **제약이 강제되지 않을 수 있다**는 경고가
  cross-check warnings에 추가된다. 이 경우 케이스가 통과해버리면 SUT 결함으로 보고한다.
- 기대 응답 본문은 채우지 않는다("실측 후 확정"). 프레임워크 기본 ProblemDetail 문구를 그대로
  계약으로 고정하면, SUT의 커스텀 예외 핸들러가 죽어 있는 결함을 "정상"으로 굳히게 된다.

## 스케줄 모드 (`--entry-kind scheduled --batch-map <json>`)

`inspect-batch --scheduled|--quartz` 가 만든 batch-map(`kind` 가 `scheduled_method` 또는 `quartz_job`)만으로 케이스를 도출한다.
스케줄 메서드는 인자가 없으므로 소스 분석(`collect-key-params`/`collect-test-scenarios`)은 건너뛰고 `parameters: []` 로 저장한다.
각 케이스에는 실행 경로 `path`(`inject` | `property` | `jdbc_nudge`)가 붙는다.

| 케이스 ID | 조건 | path |
|-----------|------|------|
| `happyPath_<method>_invoke` | `trigger.paths` 에 `inject` 가 있고 `prefer` 가 `property` 가 아님 | inject |
| `happyPath_<method>_property` | `trigger.paths` 에 `property` 가 있음 | property |
| `noTarget_<method>` | 항상 (대상 0행, DB 불변) | inject (없으면 property) |
| `lockHeld_<method>` | `shedlock` 이 있고 `inject` 경로가 있음 — `shedlock` 행을 선점(`usingDbTime=false` 면 `UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE`, `true` 면 `NOW(3) + INTERVAL 10 MINUTE`)한 뒤 호출. 예외가 아니라 DB 불변·락 행 불변으로 판정 | inject |
| `errorPath_<method>_<external>` | `external_isolation.externals` 의 외부 연동마다 5xx | inject (없으면 property) |
| `asyncPath_<method>` | `start_method.async` 가 true — `awaitDb` 필수 | inject |
| `quartzHappyPath_<name>_invoke` / `_property` | Quartz Job (`inject` / `property` 경로) | inject / property |
| `quartzJdbcNudge_<name>` | Quartz `jdbc_nudge` 경로 (Should, best-effort — 5회 중 4회 green 허용) | jdbc_nudge |

- `trigger.paths` 가 비어 있으면 케이스 0건 + `note` 에 `unsupported: <사유>` 를 남긴다.
- `isolation.mode` 가 `db_per_test` 가 아니면 `note` 에 TestSchema 미사용과 락 지시(`table:<T> READ_WRITE`, `batch:global READ`)를 적는다.
- `summary` 에 `lockHeld`/`asyncPath` 건수가 추가된다. 산출물은 `test-plan/{file_stem}.md`.
- **`--external-calls <file>`**: `find-external-calls` 산출물(전체 출력의 `event_publishes`/`external_calls`, 또는 항목 배열)에서 `pattern == "event_publish"` 를 읽는다.
  `callee` 가 `KafkaTemplate.*` 이면 `scheduledPublish_<method>`(Quartz 는 `<name>`; inject 경로 케이스 — `subscribe(topic)` → 주입 호출 → `awaitRecord(tid 범위 setup 값 포함)` + DB 단언)를 만들고,
  `RabbitTemplate.*` 이면 케이스 없이 `note` 에 "관측 미지원 — DB 단언만" 을 남긴다. 옵션이 없으면 두 경우 모두 만들지 않는다.

### 4c: `cron_main`(F9 순수 Java `main` 크론) — 상주형은 스케줄 모드, 1회 실행형은 배치 모드

`kind == "cron_main"` batch-map 은 `lifecycle` 로 모드가 정해진다. 상주형(`resident`)은 `--entry-kind scheduled`, 1회 실행형(`terminating`)은
`--entry-kind batch` 에서만 계획하고(소스 분석 없이 batch-map 만 사용), 어긋나면 stderr `cron_main lifecycle <x> not plannable with --entry-kind <y>` + exit 2.
케이스 접미 `<m>` 은 엔트리 이름 `<main FQN>#<m>@<k>` 의 작업 메서드다. 출력 JSON 에 `notes`(목록)가 있다.

| 케이스 ID | 조건 | 기대(`expected`) 요점 |
|-----------|------|------|
| `cronProperty_<m>` | `trigger.kind` `cronutils.externalized`·`cron4j.externalized` | `override_args`(placeholder 그대로), `assert_fired_within` |
| `cronAgent_<m>` | `cronutils.hardcoded`·`cron4j.hardcoded` | `agent{action, period_ms}`, 증가분 ≥ 1 만 (`increase_only`) |
| `clockProperty_<m>` | `clock.externalized` | `override_args`(`${FIRE_TIME}`), `assert_fired_within` |
| `clockShift_<m>` | `clock.hardcoded` | `clock{target, scope, lead_eff}`, 증가분 ≥ 1 만 |
| `failureContinues_<m>` | cron4j(항상 caught)·cron-utils caught, hardcoded | 표식 행 → `--bbtg.agent.period-ms=2000`, 실패 뒤 `3 × period` 동안 시도 ≥ 1 |
| `failureStops_<m>` | cron-utils propagates(hardcoded) / hand_rolled propagates | cron-utils: `3 × period` 추가 0 + 종료 코드 ≠ 0. hand_rolled: 1회 발화 후 컨테이너 종료·종료 코드 ≠ 0 |
| `failureControl_<m>` | 실패 케이스가 있을 때 | 표식 없음 대조군 |
| `oneShot_<m>` | 1회 실행형(batch 모드) | `exit_code` 0 + 효과, `isolation` |
| `oneShotFailure_<m>` | 1회 실행형 + 표식 테이블 + `exception_handling` 이 `unknown` 아님 | 표식 → `exit_code`(가장 작은 비0 리터럴 `System.exit`, 없으면 1)·대상 롤백(`target_unchanged` 가 판정 — `min_effects 0`, `await_effect` 없음)·외부 호출 0 |

- 표식 테이블은 `marker|poison|fault|flag` 읽기 테이블, 시도 기록은 `error|fail` 쓰기 테이블(없으면 `observe.target` 테이블)이다.
- 실패 케이스를 만들지 않는 경우 `notes` 에 사유를 남긴다: `failure case not generated: exception handling unknown`,
  `failure continuation not observable for externalized <scheduler> entry (fires once)`, `failure continuation not observable for hand_rolled caught loop`,
  표식 테이블이 없을 때 `failure case not generated: no marker table …`.

## 리스너 모드 (`--entry-kind listener --batch-map <json>`)

`inspect-batch --listener <FQN#method>` 가 만든 batch-map(`kind == message_listener`)만으로 케이스를 도출한다(소스 분석 없음). 각 케이스는
`{id, name, kind, expect[], observe[], barrier, isolation, generation}` 이며 `barrier` 는 `completion.mode`(`offset_commit|terminal_topic|poll_only`),
`generation` 은 batch-map 값(`supported|unsupported`; JMS/SQS 는 전 케이스 `unsupported` — 제안만 하고 생성하지 않는다)이다.

| 케이스 | 조건 | expect / observe |
|---|---|---|
| `happyPath_<m>` | 항상(격리가 `shared_correlated` 일 때) | `db_row_tid` / db |
| `isolatedHappyPath_<m>` | `isolation.mode == isolated_instance` (`happyPath` 대체) | `db_exact` / db |
| `serializedDelta_<m>` | `isolation.mode == serialized` (`happyPath` 대체) | `db_delta` / db |
| `invalidPayload_<m>` | `validation_branch` 이고 `poll_only` 아님 | `db_unchanged` (+ DLT/DLQ 가 있으면 `dlt_tid`) / db, dlt |
| `poisonMessage_<m>` | Kafka + (`error_handling_deserializer` 또는 `format ∈ {string, bytes}`) + `poll_only` 아님 | `db_unchanged`, `dlt_tid` / db, dlt |
| `retryThenDlt_<m>_<ext>` | `external_calls[]` 마다, `error_handling.dlt.topic` 이 있음 | `dlt_tid`, `wiremock_count=max_attempts` / dlt, wiremock |
| `retryRecovers_<m>_<ext>` | `external_calls[]` 마다, `backoff.max_attempts >= 2` | `db_row_tid`, `wiremock_count=2` / db, wiremock |
| `reply_<m>` | `reply.destination` 이 있고 `reply.observe != unsupported` | `reply_payload_tid` / reply |
| `duplicateDelivery_<m>` | `idempotent` 이고 `poll_only` 아님 | `db_single_row` / db |
| `fanout_<m>` | `fanout_peers[]` 가 비어 있지 않음 | `db_row_tid`, `peer_effect` / db |

- **독성 메시지 제한**: Kafka JSON 리스너에 `ErrorHandlingDeserializer` 가 없으면 `poisonMessage` 를 만들지 않고 `notes` 에 사유를 남긴다(공유 SUT 컨슈머 무한 재시도 방지).
- 출력 JSON: `test_cases[]`, `notes[]`, `generation`, `summary.total`. 산출물은 `test-plan/{file_stem}.md`.

## DB 저장 잡 모드 (`--entry-kind dbjob --batch-map <json>`)

`inspect-batch --dbjob <lib>:<id>` 가 만든 batch-map(`kind == db_job`, 아니면 exit 2)으로 케이스를 도출한다. `<x>` 는 batch-map `pascal_name` 의 첫 글자를 소문자로 한 것이다
(예: `dbschedulerNotifyUser`). 소스는 `failure_` 판정(시작 메서드 본문의 `throw`)에만 쓴다 — `--src-root <dir>` 로 지정하고, 생략하면 batch-map 위치
(`<root>/.bbtg/artifacts/batch-map/`)에서 `<root>/src/main/java` 를 추론한다. 소스를 못 찾으면 `failure_` 를 만들지 않고 `notes` 에 사유를 남긴다.

| 케이스 | 조건 | expect |
|---|---|---|
| `success_<x>` | 항상 | `succeeded`, `db_result` |
| `failure_<x>` | 시작 메서드 본문에 `throw` 분기 | `failed`, `db_unchanged` |
| `noTarget_<x>` | `parallel_safety.tables` 에 `insert` 가 아닌 접근(read/read_write)이 있음 | `succeeded`, `db_unchanged` |
| `externalDependencyError_<x>_<ext>` | 외부 호출(`external_isolation` 의 externals/url_properties, 없으면 `--external-calls` 의 비 event_publish 항목) | `failed`, `db_unchanged`, `wiremock_count` |
| `dataVariant_<x>_<variant>` | `trigger.kind` 가 one-time 이고 `data.encoding` 이 `java_builtin`(`empty`, `maxLength`) 또는 필드 있는 `json`(`nullField`, `maxLength`) — 최대 2개, 값은 `derive-test-data` 가 고른다 | `defined_result` |
| `injectSuccess_<x>` / `injectFailure_<x>` | `trigger.path == inject` | `invoke_ok`, `db_result` / `invoke_error`, `exception_fqn`, `db_unchanged` |
| `serializedDelta_<x>` | `isolation.mode == serialized` | `db_delta` |

- `generation == unsupported` 이면 케이스 0개 + `notes` 에 사유(`generation_reasons`).
- 출력 JSON: `test_cases[]`(`id`, `prefix`, `isolation`, `path`, `generation`, `expect`), `notes[]`, `generation`, `summary.total`. 산출물은 `test-plan/{file_stem}.md`.

## 배치 모드 (`--entry-kind batch --batch-map <json>`)

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind batch \
  --batch-map .bbtg/artifacts/batch-map/settlementJob.json
```

- **대상 메서드**: `--file`/`--method` 대신 batch-map에서 고른다. processor → tasklet → writer → reader
  순서(모든 step의 processor를 먼저 본다)로 첫 번째 사용자 코드 시작 메서드를 쓰고(runner 종류는 `runner.class/start_method`),
  소스는 FQN으로 `src/main/java` 아래에서 찾는다. 사용자 코드 시작 메서드가 하나도 없으면(reader·writer 모두 프레임워크 구현체)
  오류로 끝내지 않고 batch-map 만으로 계획을 만든다(rc 0): `happyPath_{file_stem}_completes` 1건, validator `required` 키마다
  `invalidInput_{key}_missing`(NOT_LAUNCHED), `fault_tolerance` 기반 Skip Path. 출력 `note`·cross_check_warnings 에
  "프레임워크 reader/writer — 사용자 코드 없음" 을 남기고 key-params 는 `key-params/{file_stem}_job.json` 에 저장한다.
- **taint 소스**: `collect-key-params --entry-kind batch`가 `@Value("#{jobParameters['x']}")` 필드,
  `jobParameters.getXxx("x")`, `args[i]`, `getOptionValues("k")`/`containsOption("k")`(`--k`)를
  입력으로 추적한다. 결과 `parameters[].batch_source`는 `job_parameter` 또는 `program_arg`다.
  `--batch-map` 을 함께 넘겨 batch-map reader 의 `where_bound_to`(컬럼 → `jobParameters['k']`)를 파라미터 `k` 의
  `DB_WHERE` 근거(`detail: reader WHERE <COL> <op> :<k>`, `<op>` 는 reader SQL 의 실제 연산자 `=`/`<>`/`>=`/`IN` 등)로 등록한다 — 바인딩은 batch-map 을 그대로 쓴다. 코드가 직접 참조하지 않는
  JobParameter 도 이 근거로 RED 파라미터가 된다.
- **생략되는 단계**: HTTP 메서드 감지와 Bean Validation 수집은 하지 않는다.
  대신 cross_check_warnings에 "Bean Validation 미적용 — 배치 입력은 JobParameters/프로그램 인자/테이블 상태로 주입된다"가 들어간다.
  `collect-test-scenarios`에는 `--http-method BATCH`를 넘긴다(설명 레이블로만 쓰인다).
- **Skip Path (`skipPath_*`)**: batch-map의 `fault_tolerance.skip` 예외마다 "skipLimit 이내" 1건
  (`job_status=COMPLETED`, `step_counts.process_skip_count=1`), `skip_limit`가 있으면 "초과" 1건
  (`job_status=FAILED`, `step_counts.rollback_count_min=1`)을 만든다. 같은 예외가 여러 Step 에 있으면 첫 Step 은
  `skipPath_<Exc>_withinLimit` 그대로, 이후 Step 은 `_<stepName>`(그래도 겹치면 `_2`…) 접미사로 ID 를 고유하게 한다.
- **Invalid Input**: RED인 JobParameter/프로그램 인자마다 누락 케이스(`invalidInput_{name}_missing`)를 만든다.
  batch-map `launch.parameters_contract.required`에 있는 이름이면 `job_status=NOT_LAUNCHED`
  (validator가 launch 전에 거부 — 메타 행 없음, `exit_code` 미설정), 아니면 `job_status=FAILED`와
  `note="실측 후 확정"`이다. `containsOption`만으로 쓰이는 플래그형 인자는 부재가 정상 분기이므로 케이스를 만들지 않는다.
- **`expected` 필드**: 모든 케이스의 `expected`는 객체다. `job_status`(`COMPLETED`/`FAILED`)는 항상 있고,
  Skip 케이스에는 `step_counts`, runner이면서 `exit_code.generator`가 `none`이 아니면 `exit_code`(`0` 또는 `non-zero`)가 붙는다.
  사람이 읽는 설명은 `expected.note`에 둔다.
- **산출물 이름**: 플랜은 `test-plan/{file_stem}.md`, key-params는 기존대로 `key-params/{Class}_{method}.json`.
  `summary`에 `skipPath` 건수가 추가된다.
- **한계**: 배치 mapper 호출 인자의 `DB_WHERE` reason 은 tree-sitter 가 있어야 산출된다 (정규식 폴백은 `BRANCH_CONDITION`/`EQUALITY_CHECK` 만).

## Output

### 산출물 파일 (Markdown)

`.bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md`:

- 파라미터 영향도 요약 테이블
- 필수 테스트 케이스 목록 (Happy Path/Invalid Input/Error Path 그룹별)
- 테스트 코드 생성 시 체크리스트 (체크박스)

### stdout (JSON)

```json
{
  "class": "MblCntcProdService",
  "method": "retrieveProdInfoByTlnoStusApim",
  "artifact_path": ".bbtg/artifacts/test-plan/MblCntcProdService_retrieveProdInfoByTlnoStusApim.md",
  "key_params_path": ".bbtg/artifacts/key-params/MblCntcProdService_retrieveProdInfoByTlnoStusApim.json",
  "test_cases": [
    {
      "id": "invalidInput_missing_entrId",
      "prefix": "Invalid Input",
      "param": "entrId",
      "condition": "entrId = null/empty",
      "branch_value": "null/empty",
      "expected": "BizException",
      "source": "collect-key-params (BRANCH_CONDITION + ERROR_TRIGGER)"
    },
    {
      "id": "happyPath_svcCd_MOBILE",
      "prefix": "Happy Path",
      "param": "svcCd",
      "condition": "svcCd = MOBILE",
      "branch_value": "MOBILE",
      "expected": "분기 진입: svcCd=MOBILE 경로",
      "source": "collect-key-params (BRANCH_CONDITION/EQUALITY_CHECK)"
    }
  ],
  "summary": { "Happy Path": 8, "Invalid Input": 6, "Error Path": 3, "total": 17 }
}
```

## 산출물 활용

generate-tests.md 파이프라인에서:

1. Step 2 (Test Plan Generation) 실행 시 이 스킬 실행
2. 산출물의 체크리스트를 Step 4 (Test Code Generation)에서 1:1 대조
3. Step 5~6 (Coverage Augmentation)에서 미체크 항목 확인 → 추가 테스트 생성
