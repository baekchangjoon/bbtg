---
name: inspect-batch
description: >
  Use when you need to enumerate Spring Batch Jobs / CommandLineRunner / @Scheduled methods / Quartz jobs (ShedLock aware)
  and derive batch-map artifacts (steps, JobParameters contract, trigger, injection, isolation, parallel_safety)
  before generating batch black-box tests.
license: Apache-2.0
metadata:
  author: custom
  version: "1.1"
  compatibility: "Spring Batch 4.3/5.x, Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, Java 8+, Maven/Gradle/Ant/Eclipse"
---

# 배치 진입점 정적 탐지 (inspect-batch)

Spring Batch 5.x `Job` Bean, `CommandLineRunner`/`ApplicationRunner` 구현, `@Scheduled` 메서드, Quartz `JobDetail` 빈을 정적 분석해
`batch-map` 산출물(JSON + Markdown)을 만든다. 후속 스킬(`find-external-calls`, `plan-tests`, `generate-tests`)이 이 산출물을 입력으로 쓴다.

## Usage

```bash
# 1) 진입점 열거 (0건이면 stderr "배치 진입점 없음" + exit 2)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --list

# 2) Job 분석 / Runner 분석
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --job settlementJob
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --runner com.example.PurgeRunner

# 3) 외부 연동 격리 확정 (2단계): find-external-calls 산출물을 넘겨 external_isolation 을 pending 에서 확정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --job settlementJob \
    --external-calls .bbtg/artifacts/external-calls/<name>.json

# 3b) 4c: 순수 Java main 크론(F9) — 선택자 <main FQN>#<method>@<k>
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --cron-main "com.example.cu.ReportMain#settle@2"

# 4) 병렬 판정 재지정
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --job legacyJob --parallel-override shared_scan

# 5) @Scheduled 메서드 / Quartz Job 분석 (2차)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --scheduled com.example.settle.schedule.SettleScheduler#settleDaily
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --quartz settle.nightly
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path [PROJECT_DIR] --scheduled <FQN#method> --prefer-property --isolation lock
```

## Arguments

| 인자 | 설명 |
|---|---|
| `--path` | 프로젝트 루트 (필수). `src/main/java` 아래를 스캔 |
| `--list` / `--job <name>` / `--runner <fqn>` / `--scheduled <FQN#method>` / `--quartz <group.name>` / `--listener` / `--resident` / `--dbjob` / `--executor` / `--cron-main` | 하나 (필수, 상호배타). 4b: `--quartz "<SCHED_NAME>/<group>.<name>"`(비 Boot Quartz F3·F5), `--executor "<FQN>#<method>@<k>"`(Timer·Executor F7·F8). 4c: `--cron-main "<main FQN>#<method>@<k>"`(순수 Java `main` 크론 F9) |
| `--prefer-property` | `trigger.prefer = "property"` — externalized 진입점의 주입 경로(`*_invoke`) 테스트를 생성하지 않는다. `paths` 는 바뀌지 않는다 |
| `--isolation db-per-test\|lock` | 병렬 격리 모드 강제 (기본: 판정값). 지원 불가인데 `db-per-test` 를 강제하면 `warnings` 에 "격리 미보장 강제" |
| `--external-calls <json>` | `find-external-calls` 산출물. `external_isolation` 을 확정 |
| `--parallel-override <v>[:<key>]` | `partitioned[:key]` / `shared_scan` / `unknown`. 원 판정은 `reasons` 에 보존, 이후 실행에서도 유지 |
| `--output` | 산출물 디렉터리 (기본 `.bbtg/artifacts/batch-map`) |
| `--no-save` | 파일 저장 없이 stdout JSON 만 출력 |
| `--readiness-marker <선택자>=<리터럴>` | 4b 비 Boot 상주 진입점의 준비 로그 리터럴(부분 일치, 정규식 아님). 반복 가능 |
| `--readiness-timeout <선택자>=<초>` | 준비 대기 시한 10~600초(기본 120). 반복 가능 |
| `--fire-lead <선택자>=<초>` | 재정의 크론 발화를 기동 시각보다 얼마나 뒤로 잡을지 5~300초(기본 30). 관측한 기동 시간의 2배 이상으로 잡는다. 반복 가능 4c 시계 이동 진입점에서는 `agent.clock.lead_ms`의 기준값이다 |

## Output

stdout 은 JSON 이다. `--list` 는 `{"entry_points":[{kind,name,source_file[,fqn]}],"kinds":{batch_job,runner,scheduled_method,quartz_job},"warnings":[]}`.
스케줄 행은 `kind=scheduled_method`(`name=FQN#method`) / `quartz_job`(`name=group.name`) 과 `trigger_kind` 를 가진다. 진입점이 종류와 무관하게 **하나도** 없을 때만 exit 2 이다(스케줄 진입점만 있어도 exit 0).
`--job`/`--runner` 는 `name, file_stem, pascal_name, launch(parameters_contract, identity_param), steps[], input_axes[], parallel_safety, external_isolation, exit_code, warnings` 를 담는다.
저장 시 `<output>/<file_stem>.json` 과 `.md` 를 쓴다. 같은 Job 을 다시 분석해도 이전 override 와 확정된 external_isolation 은 보존된다.

## 스케줄 진입점 (`--scheduled` / `--quartz`)

산출 JSON 은 `kind(scheduled_method|quartz_job), name, source_file, file_stem, pascal_name, trigger, start_method, shedlock, quartz, injection, isolation, coexisting[], parallel_safety, warnings` 이다.
`file_stem`/`pascal_name` 은 `settle-scheduler-settle-daily`/`SettleSchedulerSettleDaily`(스케줄), `settle-nightly`/`SettleNightly`(Quartz) 형태로 JSON 에 저장되고 `load_batch_map` 이 우선 사용한다.

| 필드 | 내용 |
|---|---|
| `trigger.kind` | `scheduled.externalized`(`${key[:default]}`) / `scheduled.hardcoded` / `quartz.jdbc` / `quartz.ram` |
| `trigger.attribute/value/property/default` | `cron`·`fixedDelay`·`fixedRate` 중 대표 속성(문자열 변형 `…String` 은 접미사를 뗀다), 원문 값, 외부화 프로퍼티 키·기본값. 같은 클래스 `static final` 상수는 1단계 해석, 못 하면 `hardcoded` + `"unknown"` |
| `trigger.zone` / `zone_property` | 리터럴 zone / `${…}` 로 외부화된 zone 의 프로퍼티 키 |
| `trigger.alternatives[]` | `@Schedules`·반복 `@Scheduled` 의 나머지 항목 (첫 항목이 대표) |
| `trigger.paths` | 생성할 테스트 경로. `inject`(주입 지원 확정), `property`(외부화 + `property_path=supported`), `jdbc_nudge`(`quartz.jdbc` + Trigger 빈 존재). 주입 불가·미판정 시 `inject` 제외, 하드코딩이면 `[]` + `unsupported_reason` + 외부화 가이드 경고 |
| `trigger.property_path` | `supported` / `unsupported` — 하드코딩 트리거, `fixedDelay`/`fixedRate` 하드코딩, `initialDelay` 리터럴 > 30s, 같은 메서드의 창 안 하드코딩 대안, 관측 창(`OBS_WINDOW_SECONDS` = 640s) 안에서 발화할 수 있는 하드코딩 동거 작업, 또는 initialDelay 가 없거나(기본 0) 리터럴 ≤ 관측 창인 외부화 fixedDelay/fixedRate 동거 작업(`PT24H` 로 늦춰도 기동 직후 1회 발화 — 경고에 작업명과 initialDelay 외부화 안내)이 있으면 `unsupported` |
| `trigger.extra_await_seconds` | `fixedDelay`/`fixedRate` 외부화 + `initialDelay` 리터럴 1~30초이면 그 값(awaitDb 타임아웃에 더한다) |
| `trigger.overrides[]` | 프로퍼티 경로 인자: 대상 발화 값(`${FIRE_CRON}`·`${FIRE_CRON_QUARTZ}`·`PT1H`·`${FIRE_INITIAL_DELAY}`·`zone→UTC`) + 동거 무력화(`--spring.batch.job.enabled=false`, 외부화 cron `-`, 외부화 fixedDelay/Rate·initialDelay `PT24H`, 대상이 `@Scheduled` 면 `--spring.quartz.auto-startup=false`, 대상이 Quartz 면 다른 Quartz 외부화 cron `0 0 0 1 1 ? 2099`). `property_path=unsupported` 이면 `[]` |
| `start_method` | `class, method, signature, async(@Async 메서드·클래스), transactional`. Quartz 는 `executeInternal`(`QuartzJobBean`) / `execute`(`Job`) |
| `shedlock` | `@SchedulerLock` 의 `name, lock_at_most_for, lock_at_least_for` + `LockProvider` 빈의 `provider, using_db_time, datasource`(`primary`/`separate`). `@SchedulerLock` 이 없으면 `null` |
| `quartz` | `job_key, job_class, job_class_kind, trigger_key(트리거 빈 없으면 null), cron, cron_property, job_store_type, table_prefix(기본 QRTZ_), clustered, datasource` |
| `injection` | `.bbtg/artifacts/test-env/scheduled-startup.json`(`run-scheduled-job --probe-startup` 산출물)이 있으면 `supported`(`injection_ok`)·`loader_path`·`launcher_class`, 없으면 `"unknown"` + 경고. `hint` 는 빌드 파일 기준 `boot-maven-plugin`/`boot-gradle`/`shade`/`none` (사전 힌트일 뿐) |
| `isolation` | `mode`(`db_per_test`/`lock`), `supported`, `reason`, `components{primary,quartz,shedlock}`, `ddl_strategy`, `schema_template`, `ddl`. `.bbtg/artifacts/test-env/test-env.json`(`prepare-test-env`)이 있으면 `isolation.db_per_test`·`quartz.datasource`·`shedlock.datasource` 를 우선 사용하고, 없으면 자체 탐지(PostgreSQL → `supported=false`, `@QuartzDataSource`·다중 `DataSource` 빈·`@Qualifier` 별도 DataSource → `separate`) |
| `coexisting[]` | 같은 앱의 다른 `@Scheduled`·Quartz Job·Spring Batch Job. 각 항목 `kind, name, trigger, cron, zone, cron_dialect(spring\|quartz)` — `cron` 은 하드코딩 cron 만(외부화·`-`(CRON_DISABLED)은 null, 런타임 가드 입력) |
| `parallel_safety` | 스케줄은 항상 `shared_scan`(시작 메서드 본문 + 호출 1단계의 테이블 ≥ 1), 테이블 0개면 `unknown`. `--parallel-override` 와 Fast path 보존은 1차와 동일 |

경고(`warnings`): `@EnableScheduling` 미발견, `scheduler` 속성(no-op 차단 대상 아님), 가드 없는 Runner, 비-Spring `@Async` 실행기(드레인 불가), Quartz 클러스터 모드, `LockProvider`/`@EnableSchedulerLock` 미발견, 주입 probe 필요, 격리 미보장 강제, 동거 하드코딩 작업 주기 관측 창 내.

대상이 @Scheduled라도 하드코딩 Quartz cron이 하루 2회 이상이면 property 경로는 unsupported (spec §4.1 보수 규칙).

하루 1회 이하 하드코딩 cron(분·시 필드가 모두 고정값)은 정적으로는 허용한다 — 테스트 시각과 겹치는 경우는 `ScheduledLauncher` 의 런타임 가드(`common_lib/cron_eval.py` 와 같은 알고리즘)가 막는다.

## 판정 규칙

### parallel_safety (§5.1)

| verdict | 조건 |
|---|---|
| `partitioned` | reader WHERE 의 **최상위 AND 결합 `=`/`IN` 술어**가 JobParameter 에 바인딩되어 파티션 키가 있고, writer 가 SQL 이 보이는 INSERT 이거나 파티션 키로 제한된 UPDATE/DELETE (writer 의 **WHERE 절**에 reader 의 파티션 컬럼이 모두 `COL =`/`COL IN` 술어로 있고 `OR`·`NOT (` 가 없을 때만 — JobParameter 이름의 부분 문자열 일치는 근거가 아님) |
| `shared_scan` | WHERE 가 리터럴뿐이거나, JobParameter 바인딩이 비등호(`<>`,`!=`,`<`,`>`,`BETWEEN`,`LIKE`)·`OR` 술어뿐이거나, 파티션 키 없는 UPDATE/DELETE·TRUNCATE, 또는 식별 파라미터 없음 |
| `unknown` | 커스텀 Reader(SQL 정적 추출 불가), reader SQL 에서 테이블 0개(서브셀렉트·동적 SQL), SQL 이 보이지 않는 writer(커스텀·람다·JPA), write_mode 가 INSERT/UPDATE/DELETE 가 아닌 writer(MERGE·UPSERT·`ON DUPLICATE KEY`), writer 대상 테이블 0개, 사용자 Tasklet·인라인 람다 Tasklet, 해석하지 못한 Step/Flow Bean, chunk Step 의 reader/writer 미해결, `split` 플로우 |

`shared_scan`/`unknown` 이면 읽기 테이블도 `read_write` 로 승격한다. SQL 이 보이지 않는 writer·Reader·Tasklet 은 클래스 본문의 SQL 리터럴(텍스트 블록 포함)과 MyBatis 매퍼 호출(`fooMapper.method(` → mapper XML)에서 테이블을 모아 `read_write` 로 합산한다.
테이블 키는 canonical 이름이다 — `schema.table` 은 `TABLE`, 백틱·큰따옴표 인용은 벗긴다.
모든 생성 테스트는 `@ResourceLock("batch:global", mode = READ)` 를 단다. `partitioned` 가 아니면서 `tables` 가 비면(Runner 포함) 대신 `READ_WRITE` 를 달아 모든 배치 테스트와 상호 배제한다 (`check-test-code` BB4 가 강제).
비등호/OR 술어라도 파티션이 실제로 분리된다는 근거가 있으면 `--parallel-override partitioned:<key>` 로 opt-in 한다.

### identity_param (§5.3)

1. validator 가 없거나 optional 이 비어 있어 미지정 키를 거부하지 않으면 `bbtg.tid` 주입.
2. optional 에 `bbtg.tid` 가 있으면 주입.
3. 엄격 validator 이면 자유 값(String/Long/Date — spec §5.3)을 받는 선언 키를 사용 (`injected=false`). Integer·LocalDate 등 다른 타입 키는 제외하고 `warnings` 에 사유를 남긴다.
4. 그런 키가 없으면 `null` + 경고 "식별 불가" + `shared_scan`.

`DefaultJobParametersValidator` 는 optional 키가 비어 있지 않을 때만 미지정 키를 거부한다 (`rejects_unknown = bool(optional)`).

### external_isolation

`pending` → (`--external-calls`) → `url_prefix`(URL 프로퍼티 있음) / `body_match`(요청 오염 파라미터) / `lock`(그 외 스텁 대상) / `none`.

## 한계

- Spring Batch 4.x(`JobBuilderFactory`·`StepBuilderFactory`)는 5.x `new JobBuilder(…)` 와 같이 탐지한다(식별자가 Factory 타입일 때만 — `map.get("k")` 는 Job 이 아니다).
- Spring Batch 6.x 는 정적 탐지만 한다 (API 차이로 누락될 수 있음).
- MyBatis mapper XML 은 `dependency-map` 과 동일하게 `src/main/resources/mapper/` (없으면 `src/main/resources/` 전체)만 탐색한다. 그 외 위치는 `--mapper-root` 옵션이 없어 미지원.
- `.chunk(policy, tx)` 형태의 CompletionPolicy 는 tasklet 으로 분류한다.
- 커스텀 ItemReader 의 SQL, 동적 SQL 은 추출하지 않고 `unknown` 으로 판정한다.
- Processor 의 DB 부수효과는 테이블 집합에 넣지 않는다.
- Runner 는 테이블 접근을 판정하지 않는다(`tables: []`). 이 누락은 `batch:global` READ_WRITE 전역 락이 완화한다 — 다른 모든 배치 테스트가 `batch:global` READ 를 선언하므로 Runner 테스트는 그 어느 것과도 동시에 돌지 않는다.
- **가드 없는 Runner 주의**: Spring Boot 는 Job 을 launch 할 때도 모든 `CommandLineRunner`/`ApplicationRunner` 를 실행한다. 옵션·args 조회(`containsOption`/`getOptionValues`/`getNonOptionArgs`/`args.length`/`args[i]`) 없이 `run()` 에서 바로 DB 를 쓰는 Runner 가 있으면 Job 분석 결과 `warnings` 에 경고 1줄을 남긴다(휴리스틱). 그 Runner 에 `--mode` 같은 가드를 두거나, 테스트가 Runner 부수효과까지 관측한다는 점을 감안한다.
- 스케줄 탐지는 **선언적 등록만** 본다 — `@Scheduled`, `JobBuilder.newJob(X.class)` + `TriggerBuilder…cronSchedule(…)` 빈. `SchedulingConfigurer`·`TaskScheduler.schedule()` 같은 프로그램적 등록, `JobDetailFactoryBean`/`CronTriggerFactoryBean` 형태, `SimpleSchedule` 트리거의 주기는 미탐지(또는 주기 판정 불가 → 보수적으로 창 안으로 취급)이다.
- DB 에만 영속된 Quartz 트리거(코드에 Trigger 빈이 없는 durable Job)는 `trigger_key=null` 로 등재하고 `inject` 경로만 낸다(`jdbc_nudge`·`property` 불가).
- `@Scheduled(scheduler = "…")` 는 no-op 차단 대상이 아니라 경고만 낸다. 같은 이름의 메서드 오버로드는 첫 번째만 본다.
- 어노테이션·메서드는 파서 대신 자체 소스 스캐너(주석·문자열 마스킹 + 중괄호 매칭)로 읽는다 — tree-sitter 유무와 무관하다. 파일당 최상위 클래스 하나만 본다.
- `--job`/`--runner`/`--scheduled`/`--quartz` 대상이 없으면 `ERROR: Job not found …`(rc 1). 그 외 예외는 숨기지 않고 traceback 으로 드러낸다.

## 배치 실행 형태 (4a)

모든 진입점 행에 `runtime`(`boot`/`spring`/`plain`)·`runtime_evidence`·`form`(F1·F1r·F2·F4·F6a·F6b·F6c·ext)·`lifecycle`(`terminating`/`resident`)이 더해진다. 기존 Boot fixture의 판정 필드는 바뀌지 않는다.

- **F2 (`--job`)**: 대상이 `runtime == spring`이면 F2로 판정한다. `launch.runtime_main`(main FQN·`args_format`·`job_arg`/`xml`), `overrides`(`via`: `jvm_sysprop`/`overlay_file`), `probe`(`required`·`verified`), `classpath`가 더해진다. `forms-probe.json`을 읽어 `jar_sha256`(jar 내용 다이제스트)이나 `classpath_strategy`가 다르면 `verified=false` + `override_unverified:`가 된다.
- **F6a (`--resident FQN#method`)**: `loop`(종류·주기 `period.source`), `observe`(`target`·`others`·`window_s`·`min_effects`), `effects`, `cohabitants`, `cohabitants_uncontrolled`가 더해진다. 루프 Runner를 `--runner`로 분석하면 `trigger_unavailable:`로 거부되며(fail closed) `--resident <FQN>#run`을 쓰라는 힌트가 나온다.
- **사유 접두 닫힌 집합**(`generation_reasons`): `runtime_unknown:`, `form_unknown:`, `config_source_dynamic:`, `override_unverified:`, `trigger_unavailable:`, `jdbc_url_hardcoded:`, `quartz_sched_ambiguous:`, `readiness_unknown:`, `build_unsupported:`(Maven 아닌 F2), `dialect_unsupported:`(MySQL/MariaDB 아닌 F2), `external_url_hardcoded:`(F2 코드의 base URL 리터럴), 그리고 3b의 `coexisting_conflict:` 등.

## 배치 실행 형태 (4b)

4b는 비 Boot Quartz(F3 `runtime: spring`, F5 `runtime: plain`, `kind: quartz_job`)와 Timer·Executor(F7 Boot, F8 plain, `kind: executor_task`)를 더한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --quartz "settleScheduler/settle.settleJob"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --executor "com.example.jx.Main#main@5"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --quartz "settleScheduler/settle.settleJob" \
    --readiness-marker "settleScheduler/settle.settleJob=quartz app context started" --fire-lead "settleScheduler/settle.settleJob=40"
```

- **선택자 = 진입점 정본 이름(`name`)**. 비 Boot Quartz는 `<SCHED_NAME>/<group>.<name>`(같은 JobKey를 가진 두 스케줄러도 구별된다), Executor·Timer는 `<RegistrarFQN>#<method>@<k>`(`k` = 그 메서드 안 등록 호출의 1부터 시작하는 순번). Boot Quartz의 `--quartz <group.name>`은 그대로다. `--list` 행의 `name`을 그대로 쓴다.
- **이름**: `file_stem`·`pascal_name`을 batch-map에 저장하고 하류 스킬은 다시 만들지 않는다. Quartz `file_stem = <group>-<name>-<kebab(SCHED_NAME)>`, Executor `file_stem = <class>-<method>`(그 메서드에 사이트가 둘 이상이면 `-<k>`).
- **새 필드**: `readiness`(`kind`·`value`·`source`·`timeout_s`·`fire_lead_s`, 비 Boot만), `injection.mode`(`agent`·`none` — 4b 진입점만), `agent`(`sites[]`·`quartz[]`, mode가 `agent`일 때만), `task`(Executor 등록 정보), `site`, `isolation.components`(JobStore·업무 DataSource), `overrides[].role`(`schedule`·`cohabitant_schedule` 추가), `cohabitants[].via`(`override`·`agent`·`none`), `external_isolation.mode == "lock"`이면 `lock_key`(`bbtg.wiremock.host:<host>:<port>`).
- **`trigger.kind`**: Quartz `quartz.jdbc`·`quartz.ram`, Executor `executor.{externalized,hardcoded}`·`timer.{externalized,hardcoded}`·`task_scheduler.{externalized,hardcoded}`·`configurer.externalized`·`configurer.hardcoded`(미지원 행 식별용, `trigger_unavailable:`).
- **준비 신호**(spec §7.1): 우선순위 ① `log_marker`(`.bbtg/forms-readiness.json`) ② `agent_marker` ③ `listen_port` ④ `db_write`(Quartz JDBC의 `QRTZ_TRIGGERS` 행) ⑤ `log_literal`(시작 호출 뒤 `main`의 로그 리터럴). 하나도 없으면 `generation: unsupported` + `readiness_unknown:` — `--readiness-marker`로 지정하고 다시 분석한다.
- **`.bbtg/forms-readiness.json`**: `{"version": 1, "entries": {"<선택자>": {"marker", "timeout_s", "fire_lead_s"}}}`. `--readiness-*`·`--fire-lead`가 항목을 병합하고 같은 디렉터리 임시 파일 → `os.replace`로 쓴다. 잘못된 JSON·알 수 없는 키·범위 밖 값·이번 분석의 진입점이 아닌 선택자는 exit 2로 거부하고 파일을 원래대로 되돌린다(옵션이 없어도 손상된 파일은 거부한다).
  - 이 설정은 **`--no-save`여도 저장된다**(batch-map 산출물만 쓰지 않는다). 저장하지 않으려면 옵션을 빼고 실행한다.
  - **한 프로젝트에서 inspect-batch를 동시에 둘 이상 실행하는 것은 지원하지 않는다** — 설정 파일의 확정·되돌리기가 서로 덮어쓸 수 있다. 실패로 되돌린 뒤 `.bbtg/`가 빈 디렉터리로 남을 수 있다(무해).
- **미지원 사유**(닫힌 집합, 새 접두 없음): `trigger_unavailable:`(람다·익명 클래스 안 등록, 줄 정보 없는 빌드 `-g:none`, 타이밍 식이 정적이 아님, 하드코딩 `SchedulingConfigurer`, agent 설정 허용 문자 밖 — 생성자 안 등록 사이트는 메서드 이름이 `<init>`이라 agent 대상이면 이 사유로 막힌다, 클러스터 Quartz, 기본이 아닌 테이블 접두, 스케줄러를 시작하는 `main` 없음), `quartz_sched_ambiguous:`, `readiness_unknown:`, `external_url_hardcoded:`(https·다른 포트·Boot F7의 하드코딩 URL), `jdbc_url_hardcoded:`·`config_source_dynamic:`(DataSource 컴포넌트를 테스트 스키마로 재정의할 수 없음), `runtime_unknown:`(시작 `main` 후보가 둘 이상), `form_unknown:`(Boot 없는 Spring 앱의 Executor), `coexisting_conflict:`.
- **동거 작업 무력화 한계**(spec §9.1): F7 대상은 프로퍼티 경로로 뜨므로 하드코딩 `@Scheduled`(F6c)·하드코딩 `SchedulingConfigurer` 동거 작업은 무력화할 수 없다. F6a(Boot 루프) 대상의 동거 F7 작업도 무력화할 수 없다. 둘 다 효과가 겹치면 `coexisting_conflict:`, 안 겹치면 `cohabitants_uncontrolled`에 이름이 남는다.

## 배치 실행 형태 (4c)

4c는 순수 Java `main`이 스스로 크론을 도는 F9(`kind: cron_main`, `runtime: plain`)를 더한다. 선택자는 진입점 정본 이름 `<main FQN>#<method>@<k>`(k = 같은 `main` 안 F9 등록 순서, 0부터)이고 `--list` 행의 `name`을 그대로 쓴다. 같은 `main`에 F5·F8 등록이 함께 있으면 각자 엔트리가 되고 서로 동거로 기록된다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --cron-main "com.example.cu.ReportMain#settle@2"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --cron-main "com.example.hr.HrMain#close@0" \
    --fire-lead "com.example.hr.HrMain#close@0=40"
```

### F9 판정 표

`scheduler`는 `cron-utils`·`cron4j`·`hand_rolled`·`one_shot`이고 `lifecycle`은 엔트리별이다(`one_shot`만 `terminating`).

| `scheduler` | 인식 패턴 | `trigger.kind` | 트리거 경로(`trigger.paths`) | 테스트 케이스 |
|---|---|---|---|---|
| `cron-utils` | `ExecutionTime.forCron(..)` 값에 대해 루프에서 다음 실행 시각을 구해 대기 → 작업 호출 | `cronutils.externalized` | `property` — 설정 크론 재정의 | `cronProperty_` |
| | | `cronutils.hardcoded` | `agent` — `cronutils_fire` | `cronAgent_` |
| `cron4j` | `new Scheduler()` → `schedule(패턴, 작업)` → `start()` | `cron4j.externalized` / `cron4j.hardcoded` | `property` / `agent`(`cron4j_fire`) | `cronProperty_` / `cronAgent_` |
| `hand_rolled` | `main`의 무한 루프가 현재 시각을 목표 시각과 비교해 작업 호출 | `clock.externalized` (목표 시각이 설정) | `property` — `${FIRE_TIME}` | `clockProperty_` |
| | | `clock.hardcoded` (리터럴) | `agent` — 앱 범위 클래스의 시계 이동 | `clockShift_` |
| `one_shot` | 루프·스케줄러 없이 `main`이 작업을 하고 끝남 + 도달 범위 effects ≥ 1 | `oneshot` | `oneshot` — 테스트별 스키마 + `/t/<tid>/` | `oneShot_` (`generate-batch-tests`) |

- effects가 0인 `main`, F5·F8 스케줄러를 시작하거나 스레드를 띄우거나 `join()`으로 블록하는 `main`은 `one_shot`이 아니다(그대로 "배치 진입점 없음"이 유지된다).
- **새 필드**: `scheduler`, `lifecycle`, `cron`(`dialect` — `unix`·`quartz`·`spring`·`cron4j`, `expr`, `zone`, `source`), `clock`(hand_rolled: `target`, `granularity`(`minute`·`second`), `compare`(`equals`·`window`·`after`), `zone`, `scope`, `loop_sleep_ms`, `source`), `job`(`class`, `method`, `site`, `exception_handling` = `caught`·`propagates`·`unknown`), `exit_code.mapping`(1회 실행형), `agent.sites[]`(`action`: `cronutils_fire`·`cronutils_suppress`·`cron4j_fire`·`cron4j_suppress`, `expr`, `role`), `agent.clock`(`scope`, `target`, `zone`, `lead_ms`), `cohabitants[]`(`neutralized_by`, `trigger_kind`, `expr`). `exit_code.generator`는 두지 않는다.
- **이름**: 작업 메서드 이름은 cron-utils 루프 메서드에서 `Loop`를 뗀 것, 인라인 `main` 작업은 main 클래스 이름에서 `Main`·`App`을 뗀 것, hand_rolled 인라인 헬퍼는 그 메서드 이름이다. `file_stem`·`pascal_name`은 저장값을 하류가 그대로 쓴다(같은 (main, 작업 메서드) 쌍이 둘 이상이면 `-<k>`·`<k>` 접미).
- **`exit_code.mapping`**: 키는 문자열 종료 코드. 정상 반환·`System.exit(0)` → `"0": "success"`, 그 밖 리터럴 `System.exit(<n>)` → `"<n>": "System.exit(<n>)"`, 잡히지 않은 예외 → `"1": "uncaught exception"`.
- **`job.exception_handling`**: 작업 호출이 루프 안 `try/catch`로 감싸이면 `caught`, 작업 체인이 `main` 스레드에서 실행되고 `main`이 예외를 전파해 JVM이 끝나면 `propagates`, 그 밖(데몬 아닌 스레드가 있거나 스레드 경계를 넘는 호출)은 `unknown`. cron4j는 라이브러리가 예외를 잡으므로 항상 `caught`. `unknown`이면 실패 케이스를 만들지 않는다.
- **spring 런타임**: Spring `CronExpression`으로 다음 시각을 직접 계산하는 루프는 `runtime == spring`, `form == unknown`, `form_unknown: spring CronExpression self-scheduling loop`인 엔트리 하나로 나온다(`generation: unsupported`, `--list` rc 0).
- **`--isolation`**: `cron_main`에는 무시되고 경고 `isolation <x> ignored for cron_main`를 낸다(상주형은 항상 테스트별 스키마, 1회 실행형도 `db_per_test`).
- **시계 이동 lead**: `agent.clock.lead_ms = max(fire_lead_s × 1000, loop_sleep_ms + 1000)`(자정을 넘기면 보정). 기본 `--fire-lead` 30초이다.

### F9 미지원 사유 (`generation: unsupported`, 닫힌 접두 집합 안)

| 사유 | 상황 |
|---|---|
| `trigger_unavailable: no main starts this scheduler` | 스케줄러 등록이 `main`에서 한 단계(자기 자신 또는 같은 클래스 메서드 직접 호출)보다 깊거나 기동 `main`이 없음 |
| `trigger_unavailable: clock read outside app scope (<class>)` | hand_rolled의 시각 읽기가 앱 범위(`clock.scope`) 밖 클래스(별도 유틸 jar 등)에서 일어남 — 이 사유가 폴링 간격 사유보다 먼저 평가된다 |
| `trigger_unavailable: clock poll interval ≥ comparison window` | `equals` 비교인데 폴링 간격이 비교 창(분 60초·초 1초) 이상이거나 모름. `window` 비교에서 창 너비가 폴링 간격 이하이거나 모를 때도 같다 |
| `trigger_unavailable: clock target too close to midnight for poll interval` | `LocalTime` 비교에서 lead 보정 뒤에도 폴링 간격을 못 담음 |
| `trigger_unavailable: clock zone <z> not representable` | `clock.zone`이 agent 설정 허용 문자 밖 |
| `trigger_unavailable: cron-utils site ambiguous (<expr> @ <site>)` | 같은 (식, 호출 지점) 쌍이 둘 이상 |
| `trigger_unavailable: cron library version <v> not supported` | 크론 라이브러리 버전이 지원 목록(cron4j 2.2.5, cron-utils 9.2.0·9.2.1) 밖이거나 `unknown`. 대상 자신의 스케줄러뿐 아니라 agent 계획에 cron 라이브러리 사이트(발화·억제)가 있는 모든 엔트리에 적용된다 |
| `trigger_unavailable:` (그 밖) | cron4j `scheduleFile`·`addTaskCollector`, cron-utils `CompositeExecutionTime`, 식이 동적 조립인데 설정 추적도 안 됨 |
| `config_source_dynamic: cron/clock source not statically resolvable` | 크론 식·목표 시각의 출처를 정적으로 풀 수 없음 |
| `config_source_dynamic: one_shot exit code not statically resolvable` | 1회 실행형의 `System.exit` 인자가 리터럴이 아님 |
| `coexisting_conflict: clock shift would move cohabitant <name>` | 같은 `main`(같은 JVM)에 시각 기반 동거(다른 hand_rolled 루프, 무력화되지 않은 cron-utils 루프)가 있어 시계 이동이 그 작업도 움직임. 서로 다른 `main`은 다른 프로세스라 동거가 아니다 |
| `coexisting_conflict:` (그 밖) | 무력화할 수 없는 동거 작업과 효과가 겹침 |
| `form_unknown: cron_main entry without lifecycle` | 레지스트리 계약 위반(방어용) |
| `jdbc_url_hardcoded:` / `readiness_unknown:` / `override_unverified:` | 4a·4b와 같다. 1회 실행형은 `--probe-forms`가 프로브 스키마로 실행해 `override_unverified: one_shot overrides did not take effect`를 낸다 |
