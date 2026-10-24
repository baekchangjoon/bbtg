# 스케줄 배치(`@Scheduled` · Quartz) 블랙박스 테스트 지원 요구사항명세 (2차)
> 출처(design spec): docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md
> 완료 정의(DoD): 커버리지 대상 요구사항의 **모든 수용기준 항목(a, b, c…)**이 각각 ≥1개의 통과 수용 테스트를 가짐 (대상 매트릭스 전부 green)
> 번호 규칙: 1차 요구사항명세(`docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md`, REQ-001~053)와 테스트명 grep 충돌을 피하기 위해 2차는 **REQ-101부터** 부여한다. 1차 문서의 REQ-044(Won't: `@Scheduled`/Quartz)는 이 문서가 대체한다.
> 산출 규모: 하네스 50케이스 = 1차 HTTP fixture 23 + 1차 배치 fixture 17 + 2차 스케줄 fixture 10; selftest 17스위트 = 1차 15 + 2차 2.
> 테스트명 규칙: selftest `check(...)`의 이름은 `REQ-1xx[a-z]: <설명>`(수용기준 항목 문자를 붙인다), 하네스 케이스는 부록 A의 번호(`#n`), E2E는 `E2E-S<n>`의 단언 라벨에 REQ-ID를 포함한다.

## 요구사항 목록

### A. 탐지 (`inspect-batch`)

### REQ-101 — `@Scheduled` 메서드 진입점 탐지
- 유형: Functional / 우선순위: Must
- 설명: `@Scheduled`(및 `@Schedules`)가 붙은 메서드를 `kind=scheduled_method` 진입점으로 등재한다.
- 수용기준:
  - (a) Given fixture `tests/springboot-scheduled`, When `inspect-batch --path . --list`, Then `SettleScheduler#settleDaily`·`CleanupScheduler#purgeExpired`·`RateRefresher#refresh`·`ReportMailer#sendAsync` 4건이 `scheduled_method`로 출력되고 exit 0.
  - (b) Given `@EnableScheduling`이 없는 소스(selftest), When 분석, Then 진입점은 등재되고 `warnings`에 "@EnableScheduling 미발견".
  - (c) Given 메서드가 `@Async`·`@Transactional`을 가짐, Then `start_method.async == true`, `start_method.transactional == true`.
  - (d) Given `@Scheduled(scheduler = "mySched")`, Then `warnings`에 "scheduler 속성은 no-op 차단 대상이 아님".
- 검증 레벨: 하네스(#1, #2) + selftest

### REQ-102 — 트리거 외부화/하드코딩 분류
- 유형: Functional / 우선순위: Must
- 설명: `trigger.kind`를 `scheduled.externalized`/`scheduled.hardcoded`로 분류하고 `attribute/value/property/default/zone/alternatives`를 기록한다.
- 수용기준:
  - (a) Given `cron = "${app.settle.cron}"`, Then `kind == "scheduled.externalized"`, `property == "app.settle.cron"`, `default == null`; Given `"${app.x.cron:0 0 3 * * *}"`, Then `default == "0 0 3 * * *"`.
  - (b) Given `cron = "0 0 3 * * *"`, Then `kind == "scheduled.hardcoded"`, `value == "0 0 3 * * *"`.
  - (c) Given `cron = CRON_DAILY`이고 같은 클래스에 `static final String CRON_DAILY = "0 0 3 * * *"`, Then `hardcoded` + `value == "0 0 3 * * *"`; Given 다른 클래스의 상수 참조, Then `hardcoded` + `value == "unknown"`.
  - (d) Given `@Schedules({@Scheduled(cron=A), @Scheduled(fixedDelay=5000)})`, Then 대표는 첫 항목, `alternatives.length == 1`.
  - (e) Given `zone = "Asia/Seoul"` 리터럴, Then `trigger.zone == "Asia/Seoul"`; Given `zone = "${app.zone}"`, Then `trigger.zone_property == "app.zone"`.
- 검증 레벨: selftest + 하네스(#2, #3)

### REQ-103 — ShedLock 탐지
- 유형: Functional / 우선순위: Must
- 설명: `@SchedulerLock`, `@EnableSchedulerLock`, `LockProvider` 구성(`usingDbTime()`, DataSource)을 기록한다.
- 수용기준:
  - (a) Given fixture `settleDaily`, Then `shedlock.name == "settleDaily"`, `lock_at_most_for == "PT10M"`, `provider == "JdbcTemplateLockProvider"`, `using_db_time == false`, `shedlock.datasource == "primary"`(= `isolation.components.shedlock`).
  - (b) Given `JdbcTemplateLockProvider.Configuration.builder()…usingDbTime()`(selftest), Then `using_db_time == true`.
- 검증 레벨: selftest + 하네스(#2)

### REQ-104 — Quartz Job 진입점 탐지
- 유형: Functional / 우선순위: Must
- 설명: `JobDetail`/`Trigger` 빈에서 `quartz_job` 진입점을 만들고 store 종류·프리픽스·클러스터·DataSource를 기록한다.
- 수용기준:
  - (a) Given fixture, When `--quartz settle.nightly`, Then `trigger.kind == "quartz.jdbc"`, `quartz.job_class`에 `NightlyReportJob`, `quartz.trigger_key == "settle.nightlyTrigger"`, `quartz.cron_property == "app.quartz.cron"`, `quartz.table_prefix == "QRTZ_"`, `file_stem == "settle-nightly"`, `pascal_name == "SettleNightly"`.
  - (b) Given `--quartz health.ping`, Then `quartz.cron_property == null`(하드코딩), `start_method.method == "execute"`.
  - (c) Given `spring.quartz.properties.org.quartz.jobStore.isClustered=true`(selftest), Then `warnings`에 "클러스터 모드".
  - (d) Given `@QuartzDataSource` 빈(selftest), Then `quartz.datasource == "separate"`.
- 검증 레벨: selftest + 하네스(#5)

### REQ-105 — `injection.supported`는 프로브 실측에서만 읽는다
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `.bbtg/artifacts/test-env/scheduled-startup.json` 없음, Then `injection.supported == "unknown"` + `warnings`에 "`run-scheduled-job --probe-startup` 필요"; `injection.hint`는 빌드 파일 기준(`boot-maven-plugin`|`boot-gradle`|`shade`|`none`).
  - (b) Given 파일에 `injection_ok: true, loader_path: X, launcher_class: Y`, Then `supported == true`, `loader_path == X`, `launcher_class == Y`.
  - (c) Given 파일에 `injection_ok: false`, Then `supported == false`.
- 검증 레벨: selftest

### REQ-106 — 격리 가능성 판정(`isolation`)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture(모든 컴포넌트 primary, MySQL), Then `isolation.supported == true`, `mode == "db_per_test"`, `components == {primary: "spring.datasource", quartz: "primary", shedlock: "primary"}`.
  - (b) Given `@QuartzDataSource` 빈, Then `supported == false`, `mode == "lock"`, `reason`에 "별도 DataSource".
  - (c) Given PostgreSQL URL, Then `supported == false`, `mode == "lock"`, `reason`에 "postgresql".
  - (d) Given `--isolation lock`, Then `mode == "lock"`(supported 값 무관); Given `supported == false`인데 `--isolation db-per-test` 강제, Then `mode == "db_per_test"` + `warnings`에 "격리 미보장 강제".
- 검증 레벨: selftest

### REQ-107 — DDL 전략 판정과 전파
- 유형: Functional / 우선순위: Must
- 설명: 정본은 `prepare-test-env`의 `isolation.db_per_test.ddl_strategy`; `inspect-batch`는 그 값을 `isolation.ddl_strategy`로 복사한다.
- 수용기준:
  - (a) Given `flyway-core` 또는 `liquibase-core` 의존성 또는 `spring.sql.init.mode=always`, When `prepare-test-env`, Then `ddl_strategy == "app_migration"`(각각 selftest 1건); Given fixture, Then `"files"`.
  - (b) Given 커스텀 초기화 코드(`DataSourceInitializer` 빈)만 있고 도구 없음, Then `supported == false`, `reason`에 "초기화 전략 판정 불가".
  - (c) Given `prepare-test-env` 산출물이 있음, When `inspect-batch --scheduled …`, Then `isolation.ddl_strategy`가 같은 값.
  - (d) Given `spring.quartz.jdbc.initialize-schema=always`만(마이그레이션 도구·`spring.sql.init.mode=always` 없음), Then `ddl_strategy == "files"`이고 `ddl_files`에 `00-init-schema.sql` 포함·`03-quartz-*.sql` 제외(Quartz 테이블만 앱이 만든다); `inspect-batch` 자체 탐지(산출물 없음)도 같은 규칙.
- 검증 레벨: selftest

### REQ-108 — 동거 작업 기록과 정적 판정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture `settleDaily` 분석, Then `coexisting[]`에 scheduled 3건(`RateRefresher#refresh` externalized, `CleanupScheduler#purgeExpired` hardcoded cron `0 0 3 * * *`, `ReportMailer#sendAsync` externalized) + quartz 2건(`settle.nightly`, `health.ping`) = 5건이고 각 항목에 `kind/name/trigger/cron/zone`.
  - (b) Given 하드코딩 `fixedDelay = 5000` 동거 메서드를 추가한 소스(selftest), Then 대상의 `trigger.property_path == "unsupported"` + `warnings`에 "동거 하드코딩 작업 주기 관측 창 내".
  - (c) Given 하드코딩 cron `0 0 3 * * *`(하루 1회) 동거, Then `property_path == "supported"`(런타임 가드 REQ-162로 넘김).
  - (d) Given 가드 없는 Runner 공존, Then `warnings`에 1차와 같은 Runner 경고.
  - (e) Given `@Async("myExecutor")`이고 `myExecutor`가 `java.util.concurrent.Executor` 직접 구현, Then `warnings`에 "비-Spring 실행기 — 드레인 불가".
  - (f) Given 동거 하드코딩 `@Scheduled(cron = "-")`(`CRON_DISABLED`), Then `coexisting[].cron == null`(런타임 가드 대상 아님) + `property_path == "supported"`.
  - (g) Given 동거(또는 같은 메서드 대안) 외부화 `fixedDelayString`/`fixedRateString`의 initialDelay가 없거나 리터럴 ≤ 관측 창(640초), Then `property_path == "unsupported"` + `warnings`에 작업명·"기동 직후 발화"·initialDelay 외부화 안내; initialDelay 외부화(→ `PT24H` 부착) 또는 리터럴 > 창이면 `supported`; Quartz 대상도 같은 규칙.
- 검증 레벨: selftest + 하네스(#2)

### REQ-109 — `--list` 집계·exit 계약·인자 그룹
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture, When `--list`, Then `index.json.kinds == {scheduled_method: 4, quartz_job: 2, batch_job: 0, runner: 0}`, exit 0.
  - (b) Given 진입점이 전혀 없는 소스, Then exit 2 + 메시지 "진입점 없음".
  - (c) Given `--list --quartz x`, Then argparse 상호배타 오류(exit 2, stderr에 "not allowed with").
- 검증 레벨: 하네스(#1) + selftest

### REQ-110 — 스케줄 진입점의 병렬 안전 판정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `settleDaily`, Then `verdict == "shared_scan"`, `partition_keys == []`, tables에 `ORDERS`(read_write)·`SETTLEMENT`(insert).
  - (b) Given DB를 쓰지 않는 메서드, Then `verdict == "unknown"`.
  - (c) Given 시작 메서드가 호출하는 서비스 메서드(1단계)에서만 테이블을 쓰는 경우, Then 그 테이블이 포함됨.
- 검증 레벨: selftest + 하네스(#2)

### REQ-111 — `--prefer-property`와 `trigger.prefer`
- 유형: Functional / 우선순위: Should
- 수용기준:
  - (a) Given `--scheduled …#settleDaily --prefer-property`, Then `trigger.prefer == "property"`; 미지정 시 `"inject"`.
  - (b) Given `prefer == "property"`, When `plan-tests --entry-kind scheduled`, Then `*_invoke` 케이스가 생성되지 않는다.
- 검증 레벨: selftest

### REQ-163 — 주입 불가 시 경로 선택과 외부화 가이드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `injection.supported == false`이고 externalized 진입점, Then `trigger.paths == ["property"]`.
  - (b) Given `supported == false`이고 hardcoded `@Scheduled`, Then `trigger.paths == []`, `trigger.unsupported_reason`에 "하드코딩 + 주입 불가", 출력에 외부화 가이드 문구 ``@Scheduled(cron = "${app.<name>.cron:<원래 cron>}")``.
  - (c) Given `supported == false`이고 `quartz.jdbc`, Then `trigger.paths == ["jdbc_nudge"]`(+ cron 외부화면 `"property"`도).
  - (d) Given `supported == false`이고 `quartz.ram` 하드코딩, Then `paths == []` + 가이드.
  - (e) Given `supported == true`, Then externalized → `["inject", "property"]`, hardcoded → `["inject"]`, `quartz.*` → `["inject"(, "property")(, "jdbc_nudge")]`.
  - (f) Given `trigger.property_path == "unsupported"`(REQ-108b/113c/113d/164d), Then `paths`에서 `"property"` 제거.
  - (g) Given `injection.supported == "unknown"`(프로브 파일 없음), Then `paths`에 `"inject"` 없음(externalized면 `["property"]`, hardcoded면 `[]`) + `warnings`에 "probe 필요".
  - (h) Given `prefer == "property"`, Then `paths`는 그대로이고 `*_invoke` 케이스 생성만 억제(REQ-111b).
- 검증 레벨: selftest

### REQ-164 — `trigger.overrides[]` 인자 생성
- 유형: Functional / 우선순위: Must
- 설명: `inspect-batch`가 진입점별로 프로퍼티 경로 인자 목록 `trigger.overrides[]`(대상 발화 값 + 동거 무력화 값, §2.2 결정표)를 산출한다. 지시서와 `ScheduledLauncher`는 이 목록을 그대로 쓴다.
- 수용기준:
  - (a) Given `settleDaily`, Then `overrides`에 `--app.settle.cron=${FIRE_CRON}`, `--spring.batch.job.enabled=false`, `--app.rate.delay=PT24H`, `--app.rate.initial=PT24H`, `--app.report.cron=-`, `--spring.quartz.auto-startup=false`.
  - (b) Given `refresh`(fixedDelay 외부화 + initialDelay 외부화), Then `--app.rate.delay=PT1H`, `--app.rate.initial=${FIRE_INITIAL_DELAY}`.
  - (c) Given `settle.nightly`(Quartz cron 외부화), Then `--app.quartz.cron=${FIRE_CRON_QUARTZ}` + 다른 Quartz 외부화 cron에 `0 0 0 1 1 ? 2099`(fixture에는 없음 → selftest 소스로).
  - (d) Given `initialDelay = 60000` 리터럴, Then `property_path == "unsupported"`, `overrides == []`.
- 검증 레벨: selftest + 하네스(#2, #4)

### B. 프로퍼티 경로 (`ScheduledLauncher`)

### REQ-112 — 발화 시각 계산과 플레이스홀더 치환
- 유형: Functional / 우선순위: Must
- 수용기준(`ScheduledLauncher --dry-run <tid> <batch-map.json> <allowanceSec> <extraArgs…>`로 검증 — 런처는 진입점의 `trigger.overrides[]`·`zone`·`coexisting[]`을 batch-map 파일에서 읽는다; `BBTG_NOW` 환경변수로 현재 시각 주입):
  - (a) Given `BBTG_NOW=2026-10-17T09:00:00Z`, allowance 20, Then `${FIRE_CRON}` → `20 0 9 17 10 *`.
  - (b) Then `${FIRE_CRON_QUARTZ}` → `20 0 9 17 10 ? 2026`.
  - (c) Then `${FIRE_INITIAL_DELAY}` → `PT20S`.
  - (d) Given batch-map `trigger.zone == "Asia/Seoul"`, Then `${FIRE_CRON}`은 KST로 `20 0 18 17 10 *`.
  - (e) Given `zone_property`가 있는 진입점, Then overrides에 `--<zone_property>=UTC`가 포함되고 계산은 UTC.
- 검증 레벨: selftest(javac + 가짜 docker)

### REQ-113 — fixedDelay/fixedRate 결정표
- 유형: Functional / 우선순위: Must
- 수용기준(`inspect-batch` `trigger.property_path`/`overrides`):
  - (a) `initialDelayString` 외부화 → `supported`, `--<initial>=${FIRE_INITIAL_DELAY}`, `--<delay>=PT1H`.
  - (b) `initialDelay` 부재 또는 리터럴 0 → `supported`, `--<delay>=PT1H`만.
  - (c) 리터럴 30000(30초) → `supported` + `trigger.extra_await_seconds == 30`; 리터럴 31000 → `unsupported`.
  - (d) `fixedDelay` 리터럴(delay 하드코딩) → `property_path == "unsupported"`.
- 검증 레벨: selftest

### REQ-114 — 동거 작업 무력화 인자 부착(프로퍼티 경로)
- 유형: Functional / 우선순위: Must
- 수용기준(`ScheduledLauncher --dry-run`이 조립한 docker 명령; batch-map `trigger.overrides[]` 입력):
  - (a) `--spring.batch.job.enabled=false`가 항상 포함.
  - (b) 대상 외 외부화 cron `--app.report.cron=-` 포함.
  - (c) 대상 외 외부화 fixedDelay `--app.rate.delay=PT24H`, `--app.rate.initial=PT24H` 포함.
  - (d) 대상이 `@Scheduled`면 `--spring.quartz.auto-startup=false` 포함; 대상이 Quartz면 미포함이고 다른 Quartz 외부화 cron `0 0 0 1 1 ? 2099` 포함.
- 검증 레벨: selftest + E2E-S13

### REQ-115 — `awaitDb`와 미발화 진단
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 조건 충족 전 500ms 폴링, When 충족, Then 반환(selftest: H2 카운트가 2초 뒤 변함).
  - (b) Given 타임아웃, Then `stop()` 호출 후 `AssertionError` 메시지에 "스케줄 미발화", `fireAt`, `allowance`, `timeout`.
  - (c) Given `docker logs`(가짜)에 `Started App in 23.4 seconds`, Then 메시지에 "실측 기동 23.4s"와 "allowance 를 ≥ 47s 로".
  - (d) E2E-S8: allowance 1s → (b)(c) 메시지, 컨테이너·스키마 잔존 0.
- 검증 레벨: selftest + E2E-S8

### REQ-116 — 장기 실행 컨테이너의 시작·종료·기록
- 유형: Functional / 우선순위: Must
- 수용기준(가짜 docker 로그):
  - (a) `start`가 `compose … run -d --name bbtg-<RUN>-<tid> --label bbtg.run=<RUN> -e TZ=UTC -e JAVA_TOOL_OPTIONS=… <service> <args>`를 실행하고 `--rm`을 쓰지 않는다; record `state == "STARTED"`.
  - (b) `stop`이 `stop -t 10 <name>` → `rm <name>` 순서로 실행하고 record `state == "STOPPED"`, `exec_bytes`를 기록.
  - (c) `close()` == `stop()`; `stop()` 2회 호출 시 두 번째는 docker 호출 0회.
  - (d) E2E-S3: 프로퍼티 경로 테스트 후 run record `state == "STOPPED"`, 컨테이너 잔존 0.
- 검증 레벨: selftest + E2E-S3

### REQ-117 — allowance 산식
- 유형: Non-functional / 우선순위: Must
- 설명: `--probe-startup`이 `startup_seconds`와 `--batch-parallelism`(기본 2)으로 `ceil(startup × 2 × (1 + 병렬도/4))`를 `[10, 120]`으로 잘라 `recommended_allowance_seconds`로 기록·출력하고(지시서 B4가 테스트 리터럴로 굳힘), 테스트 실행 시 `run-scheduled-job`은 같은 산식을 현재 병렬도로 다시 계산해 sys prop `test.scheduled.startup-allowance`로 넘긴다. `ScheduledLauncher`는 리터럴과 sys prop 중 큰 값을 쓴다.
- 수용기준:
  - (a) Given startup 4.2, 병렬도 4, Then 17.
  - (b) Given startup 2.0, 병렬도 1, Then 10(최소).
  - (c) Given startup 40, 병렬도 4, Then 120(최대).
  - (e) Given 리터럴 20 + sys prop 30, Then 런처 allowance 30(`--dry-run` 출력 `allowance=30`).
  - (d) README·SKILL.md에 "프로퍼티 경로는 best-effort, 주입 경로가 기본" 문구(E2E-S11).
- 검증 레벨: selftest + E2E-S11

### REQ-162 — 동거 하드코딩 cron 런타임 가드
- 유형: Functional / 우선순위: Must
- 수용기준(`ScheduledLauncher --dry-run`, batch-map `coexisting[]`의 하드코딩 cron, sys prop `test.scheduled.max-await-seconds`):
  - (a) Given `…#purgeExpired=<now+20s cron>`, allowance 10, max-await 60, Then docker 호출 0회 + `AssertionError`에 cron·발화 시각·"관측 창 안에 발화".
  - (b) Given cron `0 0 3 * * *`이고 `BBTG_NOW` 10:00, Then 정상 start.
  - (c) Given `0 0 3 * * *`이고 `BBTG_NOW` 02:59:30, allowance 10, max-await 60, Then (a)와 같은 실패(창 = 10 + 60 + 30 = 100초).
  - (d) Given 미지원 문법(`L`, `#`, `W`), Then 보수 처리로 AssertionError + "미지원 cron 문법 — 보수적으로 발화 가능으로 처리".
  - (e) E2E-S13 런타임 가드 재현.
  - (f) 교차 표 `skills/common_lib/cron_parity_cases.txt`(spring·quartz 각 ≥ 15행 — `MON-SUN`·`SAT-SUN`·`0-7`·`*/n`·Quartz 숫자 요일 step/이름 혼합(`MON,7` → MON,SAT, `*/2` → SUN,TUE,THU,SAT, `2/2` → MON,WED,FRI)·역순 범위 감싸기·`L`/`W`/`#` 미지원)를 Python `cron_eval`(common_lib selftest)과 Java `CronEval`(generate-scheduled-tests JVM selftest)이 **같은 파일**로 평가해 전 행이 기대값과 일치하고, 발화 시각 행은 실제 Spring/Quartz `CronExpression`과도 일치.
  - (g) Given 동거 cron `-`(batch-map `coexisting[]` 또는 sys prop), Then 가드 대상 아님(`guard=OK`).
  - (h) Given `test.scheduled.coexisting-crons` 형식 오류 항목(이름·cron 누락, 필드 수 ≠ 6·7, zone 해석 불가), Then 그 항목을 밝힌 `AssertionError`(docker 호출 0회).
  - 예외(4b, REQ-542(c)·4b spec §9.1): batch-map `cohabitants_uncontrolled`에 이름이 있는 동거 작업(효과가 대상과 겹치지 않는 무력화 불가 동거)은 가드가 건너뛴다 — 4a 대상(F6a)에도 같이 적용되며, 그 크론이 창 안이어도 기동한다.
- 검증 레벨: selftest + E2E-S13

### REQ-165 — 외부화 진입점의 두 경로 모두 green
- 유형: Functional / 우선순위: Must
- 수용기준: Given `settleDaily`(externalized, prefer inject), When E2E-S3, Then `happyPath_settleDaily_invoke`와 `happyPath_settleDaily_property`가 모두 green, 컨테이너 잔존 0.
- 검증 레벨: E2E-S3

### C. 주입 경로 (override · `scheduled-inject` · `InvokeLauncher`)

### REQ-118 — 오버라이드 jar 빌드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture jar, When `run-scheduled-job --build-override`, Then `docker/bbtg-override/override.jar`에 `io/bbtg/override/{BbtgOverrideConfig,NoopTaskScheduler,InvokeRunner,QuartzTriggerRunner}.class`.
  - (b) Then `javap -v`의 `major version`이 `--release`(fixture 17 → 61)와 일치.
  - (c) Given Quartz 없는 jar(selftest 모의 classpath), Then `QuartzTriggerRunner.class` 없음, 빌드 성공.
  - (d) Given 호스트 JDK < 17 또는 jar 없음, Then exit 3 + 원인.
- 검증 레벨: selftest(javac) + E2E-S1

### REQ-119 — `scheduled-inject` 서비스와 `launcher_class`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given fixture(Boot 3.2.5), When `prepare-test-env`, Then `scheduled.launcher_class == "org.springframework.boot.loader.launch.PropertiesLauncher"`; Given Boot 3.1 pom(selftest), Then `"org.springframework.boot.loader.PropertiesLauncher"`.
  - (b) Then 레시피 `scheduled-inject.entrypoint == ["java","-cp","/app/app.jar","-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib", <launcher_class>]`, `volumes`에 `./bbtg-override:/bbtg:ro`, `profiles == ["scheduled"]`.
  - (c) E2E-S1: `docker compose config`에 (b)가 그대로 있음.
- 검증 레벨: selftest + E2E-S1

### REQ-120 — no-op 스케줄러로 실 `@Scheduled` 차단
- 유형: Functional / 우선순위: Must
- 수용기준(최소 Spring 컨텍스트 selftest):
  - (a) Given `@Scheduled(fixedDelay=100)` 빈 + 오버라이드, When 3초 대기, Then 호출 0회.
  - (b) Given SUT가 자체 `TaskScheduler` 빈을 가짐, Then 컨텍스트 기동 성공(오버라이드가 `TaskScheduler` 빈을 등록하지 않음 — `ctx.getBeansOfType(TaskScheduler)` 크기 1).
  - (c) Given SUT의 `SchedulingConfigurer`(`@Order` 없음, 컴포넌트 스캔)가 자기 스케줄러를 설정, Then 오버라이드의 BDRPP가 마지막 빈 정의로 등록한 no-op 설정자가 마지막에 적용돼 (a) 유지(발화 0회).
  - (d) E2E-S13 무간섭.
- 검증 레벨: selftest + E2E-S13

### REQ-121 — `ApplicationReadyEvent` 시점의 1회 호출
- 유형: Functional / 우선순위: Must
- 수용기준(최소 컨텍스트):
  - (a) Given `@Transactional` 프록시 대상, Then 메서드 1회 호출 + 어드바이스 실행(카운터).
  - (b) Given 비-public `@Scheduled` 메서드, Then 호출 성공.
  - (c) Given JDK 동적 프록시(인터페이스 기반) 빈, Then 인터페이스 매칭으로 호출 성공.
  - (d) Given `bbtg.invoke.delay-ms=500`, Then READY 후 ≥ 500ms 뒤 호출.
  - (e) Given 대상 미존재 FQN, Then `result=ERROR exception=java.lang.ClassNotFoundException`; 클래스는 있으나 빈이 없으면 `exception=org.springframework.beans.factory.NoSuchBeanDefinitionException`.
  - (f) Given SUT에 `@RequestScope`·`@Lazy`·prototype 빈이 있음, When 다른 대상을 호출, Then OK이고 그 빈들은 생성되지 않는다(생성 카운터 0).
- 검증 레벨: selftest + E2E-S7

### REQ-122 — `BBTG_INVOKE` 결과 1줄
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 정상 호출, Then stdout 정확히 1줄 `BBTG_INVOKE target=<…> result=OK durationMs=<n>`.
  - (b) Given 대상이 `IllegalStateException("boom")`, Then `result=ERROR exception=java.lang.IllegalStateException message=boom`. 규칙: 실제 예외는 FQN, bbtg 합성 상태(`AsyncDrainTimeout`, `SchedulerNotStarted`, `QuartzListenerTimeout`)는 점 없는 코드.
  - (c) Given `@Async` 대상, Then 라인에 `async=true drainedMs=<n>`.
- 검증 레벨: selftest

### REQ-166 — 호출기 종료 코드
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `bbtg.invoke.exit=true` + OK, Then `System.exit(SpringApplication.exit(ctx, …))` 코드 0(selftest는 `ExitHandler` 주입으로 코드 검증, E2E-S7은 실제 exit).
  - (b) Given ERROR, Then 코드 1.
  - (c) Given `exit=false`, Then 프로세스 유지(컨텍스트 열림, 라인은 출력됨).
- 검증 레벨: selftest + E2E-S2/S7

### REQ-123 — `@Async` 대상의 드레인
- 유형: Functional / 우선순위: Must
- 수용기준(최소 컨텍스트):
  - (a) Given 500ms 뒤 DB에 쓰는 `@Async` 대상, Then exit 전에 쓰기 완료.
  - (b) Given 작업이 `bbtg.invoke.timeout-ms`(1000)보다 긴 경우, Then `result=ERROR exception=AsyncDrainTimeout` 코드 1.
  - (c) Given 실행기 2개(`ThreadPoolTaskExecutor` + `ThreadPoolTaskScheduler`), Then 둘 다 드레인.
  - (d) E2E-S7 `asyncPath_sendAsync` green.
- 검증 레벨: selftest + E2E-S7

### REQ-124 — Quartz 트리거 호출과 실 트리거 억제·복원
- 유형: Functional / 우선순위: Must
- 수용기준(RAM 스케줄러 selftest / JDBC fixture E2E):
  - (a) `InvokeLauncher --dry-run`: Quartz classpath 시 **모든 대상**에 `--spring.quartz.auto-startup=false`.
  - (b) Given NORMAL 먼 미래 트리거 + 사전 PAUSED 트리거 + 대상 Job, When 호출, Then 대상 Job 1회 실행, 다른 트리거 미발화.
  - (c) Then 종료 시 NORMAL 트리거는 `NORMAL`, 사전 PAUSED는 `PAUSED` 그대로(스냅샷 복원).
  - (d) Given 대상 Job이 `JobExecutionException`, Then `result=ERROR exception=org.quartz.JobExecutionException` 그리고 (c) 복원 수행.
  - (e) Given `jobWasExecuted` 미도달(timeout-ms 초과), Then `exception=QuartzListenerTimeout`(합성 코드); Given 스케줄러 미시작, Then `exception=SchedulerNotStarted`.
  - (f) E2E-S5: `nightly` 주입 green, 실행 후 `QRTZ_TRIGGERS.TRIGGER_STATE`가 실행 전 스냅샷과 동일.
- 검증 레벨: selftest + E2E-S5

### REQ-167 — Quartz 외부화 cron 프로퍼티 경로
- 유형: Functional / 우선순위: Must
- 수용기준: Given `settle.nightly`(cron 외부화), When `quartzHappyPath_nightly_property`(`${FIRE_CRON_QUARTZ}`), Then `awaitDb`로 `REPORT` 행 생성 확인(E2E-S5).
- 검증 레벨: E2E-S5

### REQ-125 — Batch Job 자동 실행 차단(주입 경로)
- 유형: Functional / 우선순위: Must
- 수용기준: `InvokeLauncher --dry-run` 인자에 `--spring.batch.job.enabled=false` 포함; E2E-S13.
- 검증 레벨: selftest + E2E-S13

### REQ-126 — `--probe-startup`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) ① `scheduled-inject`가 `--bbtg.invoke.target=none --bbtg.invoke.exit=true`로 exit 0 → `injection_ok == true`.
  - (b) ② `scheduled`를 프로브 스키마 `<base>_probe`로 기동, `Started … in N seconds` 파싱 → `startup_seconds == N`, `docker stop` 10초 내 종료; 프로브 스키마 DROP.
  - (c) ③ 앱 사용자로 프로브 스키마 접속 성공 → `grant_ok == true`.
  - (d) ④ ShedLock 있으면 선점 행 → 주입 호출 → `locked_at` 불변 → `shedlock_lock_held_ok == true`; ShedLock 없으면 `null`.
  - (e) 결과 파일 7필드(`injection_ok, startup_seconds, recommended_allowance_seconds, loader_path, launcher_class, grant_ok, shedlock_lock_held_ok`); E2E-S1에서 존재·값 확인.
  - (f) Given Boot 레이아웃인데 가짜 docker가 `BBTG_INVOKE`를 출력하지 않음, Then 파일에 `injection_ok: false, error: "BBTG_INVOKE 미출력"` 기록 + exit 3.
  - (g) Given 비-Boot MANIFEST(REQ-128a), Then `injection_ok: false` + `error`(비-Boot 사유) 기록 + exit 0(정상 판정)이고, ②③은 실측해 `startup_seconds`·`recommended_allowance_seconds`·`grant_ok`를 기록한다(`scheduled-inject` 빌드·실행·override.jar 요구 없음).
- 검증 레벨: selftest(가짜 docker) + E2E-S1

### REQ-127 — `InvokeLauncher.Result.invoke()` 파싱과 타임아웃
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given stdout `BBTG_INVOKE … result=ERROR exception=X message=boom`, Then `invoke().error()`, `exceptionFqn() == "X"`, `message() == "boom"`.
  - (b) Given 라인 없음(정상 exit), Then `AssertionError("호출기 미기동: … injection.supported 확인")`.
  - (c) Given 타임아웃(가짜 docker `SlowMain`), Then `destroyForcibly` → `docker rm -f <name>` → record `state == "TIMEOUT"` → `AssertionError("batch timeout …")`(1차 경로 재사용).
- 검증 레벨: selftest

### REQ-128 — MANIFEST 기반 Boot 로더 인정
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `Main-Class: com.example.Main`(shaded 모의), Then `injection_ok == false`, exit 0, 파일 기록.
  - (b) Given `Main-Class`가 `JarLauncher`/`PropertiesLauncher`/`WarLauncher`(신·구 패키지) + `Start-Class` + `BOOT-INF/classes`·`lib`, Then 인정.
- 검증 레벨: selftest

### D. JDBC 트리거 조정

### REQ-129 — Quartz JDBC nudge (best-effort)
- 유형: Functional / 우선순위: Should
- 수용기준:
  - (a) `awaitTriggerRow`: 행이 `WAITING`이 될 때까지 폴링, 타임아웃 시 `AssertionError("QRTZ_TRIGGERS 에 … 행 없음")`(H2 selftest).
  - (b) `nudgeTrigger`: `UPDATE … SET NEXT_FIRE_TIME=now WHERE … AND TRIGGER_STATE='WAITING'`; 0행이면 1초 후 재시도 최대 5회(selftest: 3회째 성공).
  - (c) E2E-S5: 5회 반복 중 ≥ 4회 green, flake율을 매트릭스 Coverage 줄 뒤에 기록.
- 검증 레벨: selftest + E2E-S5

### E. 테스트별 DB 스키마 격리

### REQ-130 — `TestSchema.create`
- 유형: Functional / 우선순위: Must
- 수용기준(H2 MySQL 모드 selftest / MySQL E2E):
  - (a) 레지스트리 `+<schema>` 줄이 `CREATE` **이전**에 기록된다(CREATE 직전 실패 주입 시 `+`만 남음).
  - (b) `CREATE DATABASE` → `GRANT ALL ON <schema>.* TO <app_user>` → DDL 적용 순서(가짜 admin 커넥션 로그).
  - (c) Given 깨진 DDL, Then `DROP DATABASE IF EXISTS` + `-` 기록 + 예외.
  - (d) `ddl_strategy == app_migration`이면 업무 DDL 파일을 건너뛰고 `02-shedlock.sql`/`03-quartz-*.sql`만 적용.
  - (e) `containerJdbcUrl()`에 `jdbc:mysql://db:3306/<schema>?…connectionTimeZone=UTC`, `hostJdbcUrl()`에 `localhost:13307/<schema>…connectionTimeZone=UTC`.
  - (f) E2E-S6에서 실제 MySQL로 (b) 동작.
  - (h) `app_migration`의 인프라 DDL 판정은 **파일 이름만** 본다 — 상위 디렉터리 `quartz-settle/`의 `00-init-schema.sql`은 건너뛰고 `01-spring-batch-schema.sql`·`02-shedlock.sql`은 적용(Java `TestSchema.isInfraDdl` ↔ Python `startup_probe.is_infra_ddl` 같은 규칙).
- 검증 레벨: selftest(generate-scheduled-tests, H2) + E2E-S6

### REQ-131 — 레지스트리 append-only와 잠금
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 8스레드 × 각 100회 create/drop(JVM selftest), Then 줄 수 1600(`+` 800 + `-` 800), 잔존 집합 ∅, 찢어진 줄 0.
  - (b) Given 두 JVM 프로세스가 같은 파일에 동시 append(selftest가 자식 JVM 2개 기동), Then 찢어진 줄 0(`FileChannel.lock()`).
  - (c) Python 리더(`run-scheduled-job`)가 Java가 쓴 파일을 읽어 `+`/`-`를 상쇄한 잔존 집합을 산출(상호 계약 selftest: Java가 쓴 샘플 파일 → Python 파서 결과).
- 검증 레벨: selftest(generate-scheduled-tests JVM + run-scheduled-job Python)

### REQ-132 — run 범위 누수 검사(exit 4)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 정상 종료 후 레지스트리 잔존 ∪ `SHOW DATABASES LIKE '<base>\_T<runId>%'` 비어 있지 않음, Then 목록 출력 + exit 4 + 삭제하지 않음(E2E-S14 diagnostic).
  - (b) Given 다른 run-id 스키마만 존재(가짜 DB), Then exit 0.
  - (c) 컨테이너 누수 검사(label `bbtg.run=<RUN>`)는 1차와 동일하게 수행되어 잔존 시 exit 4(E2E-S3·S8·S9의 "컨테이너 잔존 0" 단언).
- 검증 레벨: selftest + E2E-S14·S3·S8·S9

### REQ-133 — 중단 경로의 정리
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given SIGINT, Then 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 잔존 이름 `DROP DATABASE IF EXISTS` → exit ≠ 0(selftest 가짜 docker + H2).
  - (b) Given 예약만 되고 생성 전 중단된 이름이 레지스트리에 있음, Then `DROP IF EXISTS`가 오류 없이 지나감.
  - (c) E2E-S9: 컨테이너 잔존 0, 레지스트리 스키마 0, exit ≠ 0.
- 검증 레벨: selftest + E2E-S9

### REQ-134 — `lock` 모드 폴백
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `isolation.mode == lock`, When plan-tests/지시서, Then `TestSchema` 미사용 + 테이블 READ_WRITE + `batch:global` READ 패턴; SB4가 lock 규칙으로 검사.
  - (b) Given CREATE 권한 없는 admin 자격(가짜 DB), When precheck, Then exit 3 + "`--isolation lock`" 안내.
  - (c) E2E-S14: lock 모드 클래스 green.
- 검증 레벨: selftest + E2E-S14

### REQ-135 — UTC 시계 규칙(인프라)
- 유형: Non-functional / 우선순위: Must
- 수용기준(`prepare-test-env` 레시피 selftest):
  - (a) `db.command`에 `--default-time-zone=+00:00`.
  - (b) `scheduled.environment.TZ == "UTC"`, `scheduled-inject.environment.TZ == "UTC"`.
  - (c) `02-shedlock.sql`이 ShedLock 공식 MySQL DDL(`lock_until TIMESTAMP(3)`, `locked_at TIMESTAMP(3)`, `locked_by VARCHAR(255)`, `name VARCHAR(64) PK`).
- 검증 레벨: selftest

### REQ-168 — lockHeld 선점 행의 시각 기준
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `using_db_time == false`, When plan-tests/지시서가 setup SQL 생성, Then `UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE`; `true`면 `NOW(3) + INTERVAL 10 MINUTE`.
  - (b) E2E-S4: lockHeld green(선점 미만료 → skip → `shedlock` 행 불변 + 업무 DB 불변).
- 검증 레벨: selftest + E2E-S4

### REQ-136 — 스키마 이름 합성과 길이
- 유형: Non-functional / 우선순위: Must
- 설명: 이름 = `<base(≤40)>_<tid>`이고 `tid = T<runId(≤10)><nonce 4><seq 4>` → 총 ≤ 60.
- 수용기준:
  - (a) Given base 55자, runId 10자, Then 이름 길이 60, 접두 40자 유지.
  - (b) Then `LIKE '<base>\_T<runId>%'` 패턴이 그 이름과 일치하고 `_`가 이스케이프됨.
- 검증 레벨: selftest(JVM)

### F. `check-test-code --profile scheduled`

### REQ-137 — SB1 인프로세스 실행 금지
- 유형: Functional / 우선순위: Must
- 수용기준: `@SpringBootTest`/`SpringApplication.run`/`@EnableScheduling`/대상 클래스 `new` 각각 → violation; `scheduled-valid` fixture exit 0.
- 검증 레벨: selftest + 하네스(#9, #10)

### REQ-169 — SB6 로그 단언 금지
- 유형: Functional / 우선순위: Must
- 수용기준: `awaitLog(...)`·`r.stdout()`·`r.stderr()`가 `assert*` 인자에 → violation; 메시지 인자(`assertTrue(ok, r.stderr())`)는 허용.
- 검증 레벨: selftest

### REQ-138 — SB2 관측 단언
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `assertTrue(r.invoke().ok())`만 → violation.
  - (b) `assertEquals(3, s.db().count(...))` 추가 → 통과.
  - (c) 문자열 리터럴 안의 `Db.`는 무시(마스킹).
  - (d) 대상 호출 인식: `InvokeLauncher.launch(`, `ScheduledLauncher.start(`, `.awaitDb(`.
- 검증 레벨: selftest

### REQ-139 — SB3 타임아웃 리터럴
- 유형: Functional / 우선순위: Must
- 수용기준: 두 번째 `awaitDb`에 Duration 없음 → violation; `Duration.ofMinutes(11)` → violation; 상수 참조 → violation; 모두 리터럴 ≤ 10분 → 통과.
- 검증 레벨: selftest

### REQ-140 — SB4 격리 사용
- 유형: Functional / 우선순위: Must
- 수용기준: (a) `db_per_test`: `TestSchema.create(` 없이 DB 접근 → violation; create 후 drop/close 없음 → violation; try-with-resources → 통과. (b) `lock`: 테이블 READ_WRITE 락 누락 → violation(1차 BB4 재사용).
- 검증 레벨: selftest

### REQ-141 — SB5 setup 선행과 런처 수명
- 유형: Functional / 우선순위: Must
- 수용기준: (a) `start(` 뒤에 `executeFile` → violation; `launch(` 뒤에 `WireMockStubs.register` → violation. (b) setup 없는 `noTarget` → 통과. (c) `ScheduledLauncher` 변수에 try/finally 없음 → violation.
- 검증 레벨: selftest

### REQ-142 — SB7 `batch:global` READ
- 유형: Functional / 우선순위: Must
- 수용기준: 선언 누락 → violation; `READ_WRITE`(더 강함) → 허용; `scheduled-valid` 통과.
- 검증 레벨: selftest + 하네스(#9)

### G. 기존 스킬 확장

### REQ-143 — `plan-tests --entry-kind scheduled`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `--entry-kind` choices에 `scheduled`; `settleDaily`(prefer inject, paths inject+property) → `happyPath_settleDaily_invoke`, `happyPath_settleDaily_property`, `noTarget_settleDaily`, `lockHeld_settleDaily`(`path == "inject"`).
  - (b) `sendAsync` → `asyncPath_sendAsync` + note "awaitDb 필수".
  - (c) `refresh`(외부 호출) → `errorPath_refresh_rate`(WireMock 5xx, path inject + `exceptionFqn` 기대).
  - (d) `settle.nightly` → `quartzHappyPath_nightly_invoke`, `quartzHappyPath_nightly_property`, `quartzJdbcNudge_nightly`.
  - (e) `prefer == property` → `*_invoke` 미생성; `paths == []` → 케이스 0 + note "unsupported".
- 검증 레벨: selftest + 하네스(#7)

### REQ-144 — `load_batch_map`과 `dependency-map --entry-kind scheduled`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) `load_batch_map(scheduled_json).start_methods` 길이 1, `role == "scheduled"`, `method == "settleDaily"`; `quartz_json` → `role == "quartz"`, `method == "executeInternal"`(QuartzJobBean) 또는 `"execute"`(Job).
  - (b) `EntryPoint.file_stem()`/`pascal_name()`은 JSON에 저장된 값을 우선 반환(`settle-scheduler-settle-daily`, `SettleSchedulerSettleDaily`).
  - (c) `dependency-map --entry-kind scheduled --batch-map …` 산출물에 `SettleScheduler.settleDaily` 루트 + `[Table] ORDERS`·`SETTLEMENT`.
  - (d) file_stem 규칙은 `common_lib.entry_point.scheduled_file_stem`/`quartz_file_stem` 단일 정의 — `inspect-batch` 저장값과 `derive-test-data --entry` 유도값이 같다(`HTTPPoller#run` → `http-poller-run`, `my_group.job` → `my-group-job`).
- 검증 레벨: selftest(common_lib, dependency-map) + 하네스(#8)

### REQ-145 — `prepare-test-env` 스케줄 필드·레시피·DDL 산출
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) 필드: `scheduling.enabled`, `quartz.{job_store_type, table_prefix, clustered, datasource}`, `shedlock.{present, provider, using_db_time, datasource}`, `isolation.db_per_test.{supported, reason, create_sql, ddl_strategy}`, `datasources[]`, `scheduled.launcher_class`; fixture 값: `jdbc`, `QRTZ_`, `false`, `primary` / `true`, `JdbcTemplateLockProvider`, `false`, `primary` / `true`, `files`.
  - (b) 레시피: `scheduled`·`scheduled-inject` 서비스(REQ-119b), `db.command` TZ(REQ-135a).
  - (c) DDL: `init-db/02-shedlock.sql` 생성; `job_store_type == jdbc`면 `03-quartz-<db>.sql`을 quartz jar의 `org/quartz/impl/jdbcjobstore/tables_<db>.sql`에서 추출(jar 경로는 `~/.m2`/Gradle 캐시에서 탐색, 없으면 경고 + 추출 명령 출력).
  - (d) PostgreSQL URL이면 `isolation.db_per_test.supported == false`, `reason`에 "postgresql"(1차 DB_MATRIX의 postgresql 행 유지).
  - (e) Given Spring Batch classpath + `batch.schema_init.provision_required == true`(예: `@Scheduled`가 `JobLauncher`로 Job 실행), Then `isolation.db_per_test.ddl_files`에 `docker/init-db/01-spring-batch-schema.sql`(`00-init-schema.sql` 다음) + `scheduled.warnings`에 그 파일 안내; `spring.batch.jdbc.initialize-schema=always`면 미포함.
- 검증 레벨: selftest + 하네스(#6)

### REQ-146 — `derive-test-data`/`scan-test-assets` `--entry` 형식
- 유형: Functional / 우선순위: Must
- 설명: 기존 `--entry "<kind> <name>"` 문법을 확장한다: `scheduled <FQN#method>`, `quartz <group.name>`.
- 수용기준:
  - (a) `scan-test-assets --entry "scheduled com.example.settle.schedule.SettleScheduler#settleDaily"` → fixture에 테스트 없음 → `verdict == "no_existing_coverage"`.
  - (b) `--entry "quartz settle.nightly"` + `SettleNightlyQuartzBlackBoxTest.java`가 있는 디렉터리(selftest) → `verdict == "existing_coverage_found"`; `settle.night`는 일치하지 않음(이름 경계).
  - (c) `derive-test-data --entry "scheduled …#settleDaily" --dependency-map …` → 테이블 ORDERS·SETTLEMENT 기반 데이터 제안.
- 검증 레벨: selftest

### REQ-147 — `run-scheduled-job` CLI 계약·precheck·exit code
- 유형: Functional / 우선순위: Must
- 설명: 1차 `run-batch-job`의 인자(`--project-dir --docker-compose --project-name --test-classes --test-task --test-cmd --base-package --db-url --db-user --db-password --wiremock-url --batch-parallelism --run-id --no-coverage --include-tags --launch -- <args> --server-dir --test-timeout --skip-package`)를 **그대로 상속**하고 `--db-admin-user --db-admin-password --build-override --probe-startup`을 추가한다. sys props 추가: plan 부록 A.2 표가 정본이다 — `test.db.admin.{url,user,password}`, `test.scheduled.{service,inject-service,launcher-class,startup-allowance,max-await-seconds,batch-map-dir,quartz-on-classpath}`, `test.schema.{base,ddl,registry,ddl-strategy,container-url,dialect,grant}`. 진입점별 overrides·zone·동거 cron은 sys prop이 아니라 batch-map 파일에서 읽고, `test.scheduled.coexisting-crons`는 호출자가 `--extra-sys-prop`으로 넘길 때만 쓴다.
- 수용기준:
  - (a) `--help`에 위 인자 전부; `--server-dir` 공유로 1차 실행기와 exec 머지 가능(E2E-S10).
  - (b) precheck: `precheck_compose(…, service="scheduled")` + 주입 클래스 존재 시(그리고 `scheduled-startup.json`의 `injection_ok`가 `true`이거나 파일이 아직 없을 때) `service="scheduled-inject"`(`--no-interpolate --format json`; profiles·entrypoint 신/구 `PropertiesLauncher`·`/bbtg` 볼륨·`TZ`) → 위반 시 exit 3 + 항목명.
  - (c) precheck: `override.jar` 없음 → exit 3 + "`--build-override`"; `scheduled-startup.json` 없음 → exit 3 + "`--probe-startup`"; `injection_ok == false`(비-Boot jar, 프로퍼티 경로 전용)면 `scheduled-inject` precheck·override.jar 를 요구하지 않고 진행.
  - (d) precheck: admin으로 `CREATE DATABASE bbtg_precheck_<run>` → `DROP`; 실패 → exit 3 + "`--isolation lock`".
  - (e) 테스트 0건 → exit 1 + "실행 건수 0"(E2E-S2).
  - (f) 테스트 명령에 sys props가 모두 전달됨(`--dry-run` 출력, 비밀값은 `redact_sys_props`로 마스킹).
  - (g) db_per_test에서 `--db-user` 미지정 → compose `scheduled`의 `SPRING_DATASOURCE_USERNAME`(리터럴)을 `-Dtest.db.user`로; 그것도 없으면 exit 3 + "`--db-user`" 안내.
- 검증 레벨: selftest + E2E-S2·S10

### REQ-148 — `precheck_compose` 공용화와 1차 불변
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) `common_lib.coverage_tools.precheck_compose(compose_path, docker_cmd, service="batch")` 존재; `run-batch-job`은 이를 import.
  - (b) 1차 selftest 기준값 불변(JDK 17): run-batch-job 67/67, server-coverage 38/38, inspect-batch 88 → 확장 후 ≥ 88(기존 체크 전부 통과), check-test-code 106 → ≥ 106, plan-tests 114 → ≥ 114, common_lib 64 → ≥ 64, prepare-test-env 34 → ≥ 34, dependency-map 39 → ≥ 39; 하네스 1차 40케이스 전부 통과.
- 검증 레벨: selftest + 하네스(E2E-S12)

### REQ-149 — `run-scheduled-job --launch`
- 유형: Functional / 우선순위: Should
- 수용기준: 가짜 docker exit 2 → 프로세스 exit 2, `launch.json` 1건, `stdout_tail` ≤ 200줄, 서비스 `scheduled-inject`.
- 검증 레벨: selftest

### REQ-150 — `/bbtg:create` 라우팅
- 유형: Functional / 우선순위: Must
- 수용기준: `commands/create.md`에 문구 "`inspect-batch --list`", "`scheduled_method`/`quartz_job`만 → `generate-scheduled-tests`", "둘 다 → 배치 → 스케줄 순서, pre-step 1회", "사용자에게 확인", "캐시된 `index.json`은 라우팅 판정에 쓰지 않는다"(E2E-S11 grep).
- 검증 레벨: E2E-S11

### REQ-170 — `/bbtg:run` 라우팅
- 유형: Functional / 우선순위: Must
- 수용기준: `commands/run.md`에 "`*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` → `run-scheduled-job`", "혼합 → 두 실행기 순차, `--server-dir` 공유"(E2E-S11 grep).
- 검증 레벨: E2E-S11

### REQ-151 — README KO/EN
- 유형: Non-functional / 우선순위: Must
- 수용기준(E2E-S11 grep, 두 파일 모두): "`generate-scheduled-tests`", "`run-scheduled-job`", "그레이박스"/"gray-box", "`scheduled-inject`", "`springboot-scheduled`", "`examples/scheduled`", "best-effort", "MySQL/MariaDB"(스키마 격리 범위), 설계·요구사항 링크 2개가 실제 파일로 해석됨.
- 검증 레벨: docs_check

### REQ-171 — `plugin.json`·CI
- 유형: Non-functional / 우선순위: Must
- 수용기준: `plugin.json.version == "1.3.0"`, keywords에 `scheduled`·`quartz`·`shedlock`; `ci.yml` 주석에 "50케이스"·"17스위트".
- 검증 레벨: docs_check

### REQ-152 — 회귀 수치
- 유형: Non-functional / 우선순위: Must
- 수용기준: `tests/run_tests.py` 50/50(23+17+10; pre_cases는 케이스 수에 포함되지 않음 — 1차와 동일), `tests/run_selftests.py` 17/17(tree-sitter 유/무 모두), `compileall` 0.
- 검증 레벨: E2E-S12

### REQ-153 — E2E 전체 소요 상한
- 유형: Non-functional / 우선순위: Must
- 수용기준: `tests/e2e/scheduled/run_e2e.py --all` ≤ 2400초(잠정; 초과 시 측정×1.5로 1회 개정하고 이 문서·README에 기록).
- 검증 레벨: E2E `--all`

### REQ-154 — 1차 Job의 스키마 격리 opt-in
- 유형: Functional / 우선순위: Could — 🔵 deferred(설계만)

### REQ-161 — PostgreSQL 스키마 격리
- 유형: Functional / 우선순위: Could — 🔵 deferred(설계만; PostgreSQL은 `lock` 모드)

### REQ-155 — `generate-scheduled-tests` 지시서
- 유형: Functional / 우선순위: Must
- 수용기준(E2E-S11 정적 grep + 리뷰):
  - (a) 절: Pre-Step(compose 2서비스·DDL·`--build-override --probe-startup`), B0~B6, 트리거 선택 규칙, 템플릿 복사(6종 같은 패키지), 네이밍, fixedDelay 결정표, 동거 작업 무력화·런타임 가드, allowance 리터럴(`run-scheduled-job` 출력값 사용), lockHeld 주입 전용, exactly-once 측정 시점(주기 1회분 추가 대기), SB1~SB7, 진단 힌트, 한계(그레이박스).
  - (b) 문구: `--build-override`, `--probe-startup`, `${FIRE_CRON}`, `${FIRE_CRON_QUARTZ}`, `batch:global`, `scheduled-inject`, `TestSchema`, `test.scheduled.coexisting-crons`.
  - (c) 지시서가 인용하는 `inspect-batch`/`run-scheduled-job`/`check-test-code`/`plan-tests` 플래그가 각 `--help`에 존재.
- 검증 레벨: E2E-S11

### REQ-156 — 고정 산출물 `examples/scheduled/`
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) E2E-S1: 6클래스(`{Pascal}ScheduledBlackBoxTest` 4 + `{Pascal}QuartzBlackBoxTest` 2) + 지원 클래스 10종(`BatchLauncher`·`BatchMeta`·`Db`·`SchemaDb`·`TestSchema`·`ScheduledLauncher`·`InvokeLauncher`·`QuartzMeta`·`MiniJson`·`CronEval`) + `WireMockStubs` + `docker/`(2서비스, `bbtg-override/override.jar`·소스) + `.bbtg/artifacts/{batch-map,test-env(scheduled-startup.json),batch-runs,coverage,mutation}` + README 존재; 6클래스 `check-test-code --profile scheduled` exit 0; 절대경로 0.
  - (b) E2E-S2: `run-scheduled-job` green(≥ 14 테스트), `assess-coverage` Overall PASS(임계 70%), `assess-mutation` verdict PASS(1차와 동일 게이트) 기록이 `mutation/`에 존재.
- 검증 레벨: E2E-S1·S2

### REQ-157 — fixture `tests/springboot-scheduled`
- 유형: Functional / 우선순위: Must
- 수용기준: JDK 17 `mvn -q -DskipTests package` → fat jar; 진입점 6종(spec §9.1), 테이블 ORDERS/SETTLEMENT/RATE_CACHE/REPORT + `shedlock` + `QRTZ_*`; `@EnableScheduling`·`@EnableAsync`·`@EnableSchedulerLock`; 하네스 pre_cases가 jar 빌드와 `--list` 6건을 확인.
- 검증 레벨: 하네스(pre_cases)

### REQ-158 — 무간섭
- 유형: Functional / 우선순위: Must
- 수용기준: E2E-S13 — (a) `RateRefresher` delay 5초 설정에서 `settleDaily` 주입 호출 → `RATE_CACHE` 불변; (b) 프로퍼티 경로에서 `REPORT` 불변(`sendAsync` cron `-`); (c) 런타임 가드 재현(REQ-162e).
- 검증 레벨: E2E-S13

### REQ-159 — 스키마 격리 병렬 실행
- 유형: Non-functional / 우선순위: Must
- 수용기준: E2E-S6 — 병렬도 4로 5회 반복 5/5 green, `max_concurrency ≥ 3`, `SHOW DATABASES LIKE 'settledb\_T<runId>%'` 0건, 레지스트리 잔존 ∅, 스키마 생성 평균 시간을 `examples/scheduled/README.md`에 기록.
- 검증 레벨: E2E-S6

### REQ-160 — 1차·2차 혼합 실행
- 유형: Functional / 우선순위: Should
- 수용기준: E2E-S10 — `run-batch-job`(1차 fixture) → `run-scheduled-job`(2차 fixture) 같은 run-id·`--server-dir` → 두 실행기 exit 0, 머지 exec 1개, 누수 0.
- 검증 레벨: E2E-S10

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 (suite / case) | Level | Status |
|--------|----------|----------------------------|-------|--------|
| REQ-101 | `@Scheduled` 진입점 탐지 | 하네스 #1; inspect-batch selftest `REQ-101a..d` | 하네스+selftest | 🟢 green |
| REQ-102 | 외부화/하드코딩 분류 | inspect-batch selftest `REQ-102a..e`; 하네스 #2, #3 | selftest+하네스 | 🟢 green |
| REQ-103 | ShedLock 탐지 | inspect-batch selftest `REQ-103a..b`; 하네스 #2 | selftest+하네스 | 🟢 green |
| REQ-104 | Quartz 진입점 탐지 | inspect-batch selftest `REQ-104a..d`; 하네스 #5 | selftest+하네스 | 🟢 green |
| REQ-105 | `injection.supported` 프로브 기반 | inspect-batch selftest `REQ-105a..c` | selftest | 🟢 green |
| REQ-106 | 격리 가능성 판정 | inspect-batch selftest `REQ-106a..d` | selftest | 🟢 green |
| REQ-107 | DDL 전략 판정·전파 | prepare-test-env selftest `REQ-107a..b`, `REQ-107d`; inspect-batch selftest `REQ-107c..d` | selftest | 🟢 green |
| REQ-108 | 동거 작업 기록·정적 판정 | inspect-batch selftest `REQ-108a..g`; 하네스 #2 | selftest+하네스 | 🟢 green |
| REQ-109 | `--list` 집계·exit·인자 그룹 | 하네스 #1; inspect-batch selftest `REQ-109b..c` | 하네스+selftest | 🟢 green |
| REQ-110 | 병렬 안전 판정 | inspect-batch selftest `REQ-110a..c`; 하네스 #2 | selftest+하네스 | 🟢 green |
| REQ-111 | `--prefer-property` (Should) | inspect-batch selftest `REQ-111a`; plan-tests selftest `REQ-111b` | selftest | 🟢 green |
| REQ-163 | 주입 불가 시 경로·가이드 | inspect-batch selftest `REQ-163a..e` | selftest | 🟢 green |
| REQ-164 | `trigger.overrides[]` | inspect-batch selftest `REQ-164a..d`; 하네스 #2, #4 | selftest+하네스 | 🟢 green |
| REQ-112 | fireAt 계산·치환 | generate-scheduled-tests selftest `REQ-112a..e` | selftest | 🟢 green |
| REQ-113 | fixedDelay 결정표 | inspect-batch selftest `REQ-113a..d` | selftest | 🟢 green |
| REQ-114 | 동거 무력화 인자 | generate-scheduled-tests selftest `REQ-114a..d`; E2E-S13 | selftest+E2E | 🟢 green |
| REQ-115 | `awaitDb`·미발화 진단 | generate-scheduled-tests selftest `REQ-115a..c`; E2E-S8 | selftest+E2E | 🟢 green |
| REQ-116 | 장기 컨테이너 시작·종료·기록 | generate-scheduled-tests selftest `REQ-116a..c`; E2E-S3 | selftest+E2E | 🟢 green |
| REQ-117 | allowance 산식 | run-scheduled-job selftest `REQ-117a..c`; E2E-S11(d) | selftest+E2E | 🟢 green |
| REQ-162 | 동거 하드코딩 cron 런타임 가드 | generate-scheduled-tests selftest `REQ-162a..h`; common_lib selftest `REQ-162f`; E2E-S13 | selftest+E2E | 🟢 green |
| REQ-165 | 외부화 두 경로 green | E2E-S3 | E2E | 🟢 green |
| REQ-118 | 오버라이드 jar 빌드 | run-scheduled-job selftest `REQ-118a..d`; E2E-S1 | selftest+E2E | 🟢 green |
| REQ-119 | `scheduled-inject`·`launcher_class` | prepare-test-env selftest `REQ-119a..b`; E2E-S1 | selftest+E2E | 🟢 green |
| REQ-120 | no-op 스케줄러 | generate-scheduled-tests selftest `REQ-120a..c`; E2E-S13 | selftest+E2E | 🟢 green |
| REQ-121 | READY 시점 1회 호출 | generate-scheduled-tests selftest `REQ-121a..e`; E2E-S7 | selftest+E2E | 🟢 green |
| REQ-122 | `BBTG_INVOKE` 라인 | generate-scheduled-tests selftest `REQ-122a..c` | selftest | 🟢 green |
| REQ-166 | 호출기 종료 코드 | generate-scheduled-tests selftest `REQ-166a..c`; E2E-S2/S7 | selftest+E2E | 🟢 green |
| REQ-123 | `@Async` 드레인 | generate-scheduled-tests selftest `REQ-123a..c`; E2E-S7 | selftest+E2E | 🟢 green |
| REQ-124 | Quartz 호출·억제·복원 | generate-scheduled-tests selftest `REQ-124a..e`; E2E-S5(f) | selftest+E2E | 🟢 green |
| REQ-167 | Quartz 프로퍼티 경로 | E2E-S5 | E2E | 🟢 green |
| REQ-125 | Batch 자동 실행 차단 | generate-scheduled-tests selftest `REQ-125`; E2E-S13 | selftest+E2E | 🟢 green |
| REQ-126 | `--probe-startup` | run-scheduled-job selftest `REQ-126a..g`; E2E-S1(e) | selftest+E2E | 🟢 green |
| REQ-127 | `invoke()` 파싱·타임아웃 | generate-scheduled-tests selftest `REQ-127a..c` | selftest | 🟢 green |
| REQ-128 | MANIFEST 인정 범위 | run-scheduled-job selftest `REQ-128a..b` | selftest | 🟢 green |
| REQ-129 | JDBC nudge (Should) | generate-scheduled-tests selftest `REQ-129a..b`; E2E-S5(c) | selftest+E2E | 🟢 green |
| REQ-130 | `TestSchema.create` | generate-scheduled-tests selftest `REQ-130a..e`, `REQ-130h`; common_lib selftest `REQ-130d`; E2E-S6(f) | selftest+E2E | 🟢 green |
| REQ-131 | 레지스트리 원자성·상호 계약 | generate-scheduled-tests selftest `REQ-131a..b`; run-scheduled-job selftest `REQ-131c` | selftest | 🟢 green |
| REQ-132 | run 범위 누수 exit 4 + 컨테이너 | run-scheduled-job selftest `REQ-132b`; E2E-S14(a), S3/S8/S9(c) | selftest+E2E | 🟢 green |
| REQ-133 | 중단 경로 정리 | run-scheduled-job selftest `REQ-133a..b`; E2E-S9 | selftest+E2E | 🟢 green |
| REQ-134 | `lock` 모드 폴백 | plan-tests selftest `REQ-134a`; run-scheduled-job selftest `REQ-134b`; E2E-S14(c) | selftest+E2E | 🟢 green |
| REQ-135 | UTC 시계 규칙(인프라) | prepare-test-env selftest `REQ-135a..c` | selftest | 🟢 green |
| REQ-168 | lockHeld 시각 기준 | plan-tests selftest `REQ-168a`; E2E-S4(b) | selftest+E2E | 🟢 green |
| REQ-136 | 스키마 이름 합성·길이 | generate-scheduled-tests selftest `REQ-136a..b` | selftest | 🟢 green |
| REQ-137 | SB1 | check-test-code selftest `REQ-137`; 하네스 #9, #10 | selftest+하네스 | 🟢 green |
| REQ-169 | SB6 | check-test-code selftest `REQ-169` | selftest | 🟢 green |
| REQ-138 | SB2 | check-test-code selftest `REQ-138a..d` | selftest | 🟢 green |
| REQ-139 | SB3 | check-test-code selftest `REQ-139` | selftest | 🟢 green |
| REQ-140 | SB4 | check-test-code selftest `REQ-140a..b` | selftest | 🟢 green |
| REQ-141 | SB5 | check-test-code selftest `REQ-141a..c` | selftest | 🟢 green |
| REQ-142 | SB7 | check-test-code selftest `REQ-142`; 하네스 #9 | selftest+하네스 | 🟢 green |
| REQ-143 | plan-tests 케이스 집합 | plan-tests selftest `REQ-143a..e`; 하네스 #7 | selftest+하네스 | 🟢 green |
| REQ-144 | `load_batch_map`·dependency-map | common_lib selftest `REQ-144a..b`, `REQ-144d`; dependency-map selftest `REQ-144c`; inspect-batch·derive-test-data selftest `REQ-144d`; 하네스 #8 | selftest+하네스 | 🟢 green |
| REQ-145 | prepare-test-env 필드·레시피·DDL | prepare-test-env selftest `REQ-145a..e`; 하네스 #6 | selftest+하네스 | 🟢 green |
| REQ-146 | `--entry` 형식 | scan-test-assets selftest `REQ-146a..b`; derive-test-data selftest `REQ-146c` | selftest | 🟢 green |
| REQ-147 | run-scheduled-job CLI·precheck·exit | run-scheduled-job selftest `REQ-147a..g`; E2E-S2(e), S10(a) | selftest+E2E | 🟢 green |
| REQ-148 | `precheck_compose` 공용화·1차 불변 | common_lib selftest `REQ-148a`; 1차 selftest·하네스 수치(E2E-S12) | selftest+E2E | 🟢 green |
| REQ-149 | `--launch` (Should) | run-scheduled-job selftest `REQ-149` | selftest | 🟢 green |
| REQ-150 | `/bbtg:create` 라우팅 | E2E-S11 | E2E(정적) | 🟢 green |
| REQ-170 | `/bbtg:run` 라우팅 | E2E-S11 | E2E(정적) | 🟢 green |
| REQ-151 | README KO/EN | docs_check | E2E(정적) | 🟢 green |
| REQ-171 | `plugin.json`·CI | docs_check | E2E(정적) | 🟢 green |
| REQ-152 | 회귀 수치 | E2E-S12 | E2E | 🟢 green |
| REQ-153 | E2E 소요 상한 | E2E `--all` 소요 측정 | E2E | 🟢 green |
| REQ-154 | 1차 Job 스키마 격리 (Could) | — | — | 🔵 deferred |
| REQ-161 | PostgreSQL 스키마 격리 (Could) | — | — | 🔵 deferred |
| REQ-155 | 지시서 | E2E-S11(a..c) | E2E(정적) | 🟢 green |
| REQ-156 | 고정 산출물 | E2E-S1(a), S2(b) | E2E | 🟢 green |
| REQ-157 | fixture | 하네스 pre_cases(--list 6, test-env #6) + E2E-S2(run-scheduled-job 가 mvn package 로 fat jar 빌드, RUN d468bf) | 하네스+E2E | 🟢 green |
| REQ-158 | 무간섭 | E2E-S13(a..c) | E2E | 🟢 green |
| REQ-159 | 스키마 격리 병렬 | E2E-S6 | E2E | 🟢 green |
| REQ-160 | 1차·2차 혼합 (Should) | E2E-S10 | E2E | 🟢 green |

Coverage: 69/69 green (100%) — target 100% (대상: Must 65 + 미연기 Should 4 = 69; Could 2 deferred(🔵): REQ-154, REQ-161). Fix round 1: REQ-138b/d(check-test-code), REQ-146a/b(scan-test-assets 라벨 정정)·146c(derive-test-data) 실제 check 추가, REQ-157 수용 테스트 셀 확정. 근거(Task 10, 2026-10-18): tests/run_tests.py 50/50; tests/run_selftests.py 17/17 (JDK17; generate-scheduled-tests 122/122, run-scheduled-job 78/78, inspect-batch 207/207, check-test-code 138/138, plan-tests 140/140, prepare-test-env 85/85, common_lib 103/103, dependency-map 46/46, derive-test-data 45/45) 및 tree-sitter 없는 venv 17/17; compileall -q skills tests 0; 정적 E2E --case E2E-S11 --case E2E-S12 --case docs_check PASS; run_e2e.py --all (2026-10-18, Fix round 1 후 RUN_ID d468bf, 687초) S1~S14 PASS. selftest·하네스 행은 위 스위트 통과와 REQ-NNNx 이름 check 존재(스위트별 대조)로 🟢. REQ-121(f)(@Lazy·prototype·@RequestScope 빈 미생성)은 기존 무태그 check 를 REQ-121f 로 재명명해 대응(기존 REQ-121f(CGLIB 비공개)는 'REQ-121 보강'으로 개명). JDBC nudge flake율(REQ-129c): 0% (E2E-S5 5/5, 세 번의 --all 실행 모두 5/5). 스키마 생성 평균(REQ-159): 737ms(E2E-S6 5회, d468bf), 853ms(고정 기록 ex001 24건). 최종 리뷰 Fix(2026-10-18): 같은 REQ-ID 안의 하위 수용기준 추가·갱신(REQ-107d, 108f·g, 126g, 130h, 144d, 145e, 147b·c·g, 162f·g·h) — 분모 69 불변, 69/69 유지. 근거: tests/run_tests.py 50/50; tests/run_selftests.py 17/17 (JDK17; generate-scheduled-tests 128/128 0 skipped, run-scheduled-job 84/84, inspect-batch 216/216, prepare-test-env 89/89, common_lib 109/109, derive-test-data 48/48) 및 tree-sitter 없는 venv 17/17; compileall 0; run_e2e.py --all (RUN_ID 61e3f3, 707초) S1~S14·docs_check PASS, 스키마 생성 평균 747ms; 1차 tests/e2e/batch/run_e2e.py --all (RUN_ID 8f5d32, 722초) B1~B14·docs_check PASS; 두 스위트 뒤 bbtg.run 컨테이너·compose 프로젝트 0.

## E2E 케이스 ↔ REQ 색인

| E2E | REQ |
|---|---|
| S1 | 118, 119, 126, 156 |
| S2 | 147, 156, 166 |
| S3 | 116, 132, 165 |
| S4 | 168 |
| S5 | 124, 129, 167 |
| S6 | 130, 159 |
| S7 | 121, 123, 166 |
| S8 | 115, 132 |
| S9 | 132, 133 |
| S10 | 147, 160 |
| S11 | 117, 150, 155, 170 |
| docs_check | 151, 171 |
| S12 | 148, 152 |
| S13 | 114, 120, 125, 158, 162 |
| S14 | 132, 134 |
| `--all` 소요 | 153 |

## 부록 A. 하네스 신규 케이스(10건, 총 50 — spec §9.2의 정본)

| # | 케이스 | REQ |
|---|---|---|
| 1 | `inspect-batch --list`(6 진입점, kinds 집계) | 101a, 109a |
| 2 | `inspect-batch --scheduled …SettleScheduler#settleDaily` | 102a, 103a, 108a, 110a, 164a |
| 3 | `inspect-batch --scheduled …CleanupScheduler#purgeExpired`(hardcoded) | 102b |
| 4 | `inspect-batch --scheduled …RateRefresher#refresh`(fixedDelay 외부화) | 164b |
| 5 | `inspect-batch --quartz settle.nightly` | 104a |
| 6 | `prepare-test-env`(scheduled 필드·레시피·DDL) | 145 |
| 7 | `plan-tests --entry-kind scheduled`(settleDaily) | 143a |
| 8 | `dependency-map --entry-kind scheduled` | 144c |
| 9 | `check-test-code --profile scheduled` `scheduled-valid` exit 0 | 137, 142 |
| 10 | `check-test-code --profile scheduled` `scheduled-invalid` violations | 137 |

pre_cases(jar 빌드, `inspect-batch --list` 전제)는 1차와 같이 케이스 수에 포함하지 않는다(REQ-157).

## 부록 B. selftest 스위트(신규 2 → 총 17)

- `skills/run-scheduled-job/selftest.py`(Python, 가짜 docker·가짜 DB) — REQ-117, 118, 126, 128, 131c, 132b, 133, 134b, 147, 149
- `skills/generate-scheduled-tests/selftest.py`(javac + H2 + 최소 Spring 컨텍스트 + Quartz RAM; 템플릿·override 소스 검증) — REQ-112, 114, 115, 116, 120, 121, 122, 123, 124a..e, 125, 127, 129a..b, 130a..e, 131a..b, 136, 162, 166
- 확장: `inspect-batch`(101~111, 113, 163, 164), `check-test-code`(137~142, 169), `plan-tests`(111b, 134a, 143, 168a), `common_lib`(144a..b, 148a), `prepare-test-env`(107a..b, 119, 135, 145), `dependency-map`(144c), `scan-test-assets`/`derive-test-data`(146)

## 부록 C. 3-벤더 리뷰 반영 (1라운드, 2026-10-17)

| 출처 | 소견 | 판정 | 반영 |
|---|---|---|---|
| GPT I1 | CREATE→레지스트리 사이 중단 창 | 채택 | REQ-130a 예약 선행, REQ-133b `DROP IF EXISTS` |
| GPT I2 | Quartz resume가 사전 PAUSED를 NORMAL로 | 채택 | REQ-124b..d 스냅샷 복원 |
| GPT I3 | PostgreSQL 구문 미정의 | 채택(범위 축소) | PostgreSQL은 `lock` 모드(REQ-106c, 145d), REQ-161 Could |
| GPT I4 | 하드코딩 cron의 실제 다음 발화 미고려 | 채택 | REQ-162 런타임 가드 + REQ-108c |
| Claude I1 | 1차 회귀 수치 67/67 근거 없음 | 채택(실측 기재) | REQ-148b JDK17 실측값(67/67 등) |
| Claude I2 | 하네스 부록과 spec §9.2 불일치, REQ-146 하네스 매핑 | 채택 | 부록 A 정본화(dependency-map 포함, spec §9.2 갱신), REQ-146 selftest만 |
| Claude I3 | coexisting 기대 목록에 sendAsync 누락 | 채택 | REQ-108a 5건 |
| Claude I4 | 주입 불가 분기 고아 | 채택 | REQ-163 |
| Claude I5 | 두 경로 green·Quartz 프로퍼티 경로 고아 | 채택 | REQ-165, REQ-167 |
| Claude I6 | 오류 경로 고아 | 채택 | REQ-127c, 124d..e, 134b, 147c |
| Claude I7 | 탐지 계약 수용기준 누락 | 채택 | REQ-101b..d, 102d..e, 104c..d, 106d, 144b |
| Claude I8 | PostgreSQL·Quartz DDL·grant 고아 | 채택 | REQ-145c..d(PostgreSQL은 lock), GRANT는 REQ-130b |
| Claude I9 | sys props·커버리지 70%·뮤테이션·"실행 건수 0" | 채택 | REQ-147 설명·(e)·(f), REQ-156b |
| Claude I10 | `--server-dir`·상속 플래그 | 채택 | REQ-147 설명·(a) |
| Claude I11 | nudge 5/5 vs ≥4/5 | 채택 | REQ-129c ≥4/5 + flake율 기록(spec S5 동일하게 갱신) |
| Claude I12 | `trigger.prefer`/`property_path` 스키마 부재 | 채택(역전파) | spec §3.1에 `prefer`, `property_path`, `paths`, `overrides`, `extra_await_seconds`, `unsupported_reason` 추가 |
| Claude I13 | `ddl_strategy` 위치 불일치 | 채택 | REQ-107 정본 prepare-test-env, inspect-batch 복사 |
| Claude I14 | `existing_coverage_found` 필드 없음, `--entry` 문법 | 채택 | REQ-146 `verdict` 값·`<kind> <name>` 확장 |
| Claude I15 | allowance 산식 책임·경계 | 채택 | REQ-117 설명·(c), spec §4.2 산식 통일 |
| Claude I16 | 이름 규칙 이원화 | 채택 | REQ-136 설명·(a..b), spec §4.3 통일 |
| Claude I17 | 복합 REQ | 채택 | 수용기준 (a)(b)(c) 분해 + REQ-166·169·170·171 분리 |
| Claude I18 | 매트릭스 테스트명 불명확 | 채택 | suite/case 명시, 부록 A 번호 교차 참조 |
| Claude I19 | Java 동작을 Python 스위트에 배정 | 채택 | 부록 B 재배정, REQ-131c 상호 계약 |
| Claude I20 | `--dry-run` 계약·인자 생성 주체 | 채택 | REQ-164 `trigger.overrides[]`, spec §4.3 `--dry-run` 계약 |
| Claude I21 | 프로브 ①~④·`drainedMs`·`shedlock_lock_held_ok` null | 채택 | REQ-126d, spec §4.2·§2.3 정정 |
| Claude I22 | zone·30/31초 경계 | 채택 | REQ-112d..e, REQ-113c |
| Claude I23 | exactly-once 규칙·컨테이너 누수 | 채택 | REQ-155a, REQ-132c |
| Claude I24 | 지시서 길이 제약 근거 없음 | 채택(삭제) | REQ-155에서 길이 제약 제거, 플래그 범위 한정(c) |
| Claude I25 | exit 2 의미 구분 | 채택 | REQ-109b..c 메시지 단언 |
| Gemini 슬롯 | agy 4분 타임아웃 → kiro glm-5 폴백(개정판 대상) | — | 아래 2라운드 표 |

### 2라운드 (v2 재리뷰) — Claude Sonnet 일관성 재리뷰 13건 approved_with_conditions, Gemini 슬롯 폴백 kiro glm-5 8건 approved_with_conditions

| 출처 | 소견 | 판정 | 반영 |
|---|---|---|---|
| Sonnet I1 | spec §2.1 MANIFEST 인정 범위가 JarLauncher만 | 채택 | §2.1 Jar/Properties/WarLauncher |
| Sonnet I2 | 프로브 exit 0/3 규칙 미정 | 채택 | §2.1·§4.2 규칙, REQ-126f·g |
| Sonnet I3 | exception FQN vs 합성 코드 | 채택 | §2.3 규칙 5, REQ-121e·122b·124e |
| Sonnet I4 | `shedlock.datasource` 스키마 부재 | 채택 | §3.1 추가 |
| Sonnet I5 | coexisting 예시 축약 표기 | 채택 | §3.1 예시 주석 |
| Sonnet I6 | 진입점별 overrides/zone sys prop 충돌 | 채택 | `ScheduledLauncher.start(tid, entryStem, …)`가 batch-map 파일을 읽음, `test.scheduled.batch-map-dir` |
| Sonnet I7 | allowance 리터럴 산출 시점·불일치 | 채택 | `--probe-startup`이 `recommended_allowance_seconds` 기록, 런처는 max(리터럴, sys prop) — REQ-117e, REQ-126e |
| Sonnet I8 | S2 뮤테이션 역전파 누락 | 채택 | spec S2 갱신 |
| Sonnet I9 | REQ-163 paths 와 property_path/unknown/prefer 상호작용 | 채택 | REQ-163f..h |
| Sonnet I10 | 매트릭스·색인 소소 불일치 | 채택 | REQ-101 행, S4, `--all` 행 |
| Sonnet I11 | 미지원 cron 문법 메시지 | 채택 | spec `--dry-run` 문구, REQ-162d |
| Sonnet I12 | `00-grant.sql` 잔존 | 채택 | spec §6 제거 |
| Sonnet I13 | Liquibase 누락 | 채택 | REQ-107a |
| glm-5 I1·I2·I5 | fixture·스킬·템플릿이 아직 없음 | 기각(계획 문서 — spec §12 머리말에 전부 미구현 명시) | — |
| glm-5 I3·I8 | 1.3.0 목표·인자 상속 적절 | 변경 없음 | — |
| glm-5 I4 | REQ-044 위치 불명 | 채택 | 머리말에 1차 문서 경로 명시 |
| glm-5 I6 | 50케이스 산식 불명 | 채택 | 머리말 산출 규모 1줄 |
| glm-5 I7 | 2라운드 표 부재 | 채택 | 이 표 |
