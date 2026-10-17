# 스케줄 배치(`@Scheduled` · Quartz) 블랙박스 테스트 지원 요구사항명세 (2차)
> 출처(design spec): docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md
> 완료 정의(DoD): 커버리지 대상 요구사항이 모두 ≥1개의 통과 수용 테스트를 가짐 (대상 매트릭스 전부 green)
> 번호 규칙: 1차 요구사항명세(REQ-001~053)와 테스트명 grep 충돌을 피하기 위해 2차는 **REQ-101부터** 부여한다. 1차 REQ-044(Won't: `@Scheduled`/Quartz)는 이 문서가 대체한다.

## 요구사항 목록

### A. 탐지 (`inspect-batch`)

### REQ-101 — `@Scheduled` 메서드 진입점 탐지
- 유형: Functional / 우선순위: Must
- 설명: `@Scheduled`(및 `@Schedules`)가 붙은 메서드를 `kind=scheduled_method` 진입점으로 등재하고 `trigger.attribute/value`를 기록한다. `@EnableScheduling` 부재 시 경고.
- 수용기준: Given fixture `tests/springboot-scheduled`, When `inspect-batch --path . --list`, Then `SettleScheduler#settleDaily`·`CleanupScheduler#purgeExpired`·`RateRefresher#refresh`·`ReportMailer#sendAsync` 4건이 `scheduled_method`로 출력되고 exit 0.
- 검증 레벨: 하네스(fixture CLI) + selftest

### REQ-102 — 트리거 외부화/하드코딩 분류
- 유형: Functional / 우선순위: Must
- 설명: `${key[:default]}` 플레이스홀더 → `scheduled.externalized`(`property`, `default` 분리), 리터럴 → `scheduled.hardcoded`, 같은 클래스 `static final String` 상수는 1단계 해석, 해석 불가 → `hardcoded` + `value: unknown`. `@Schedules` 복수는 첫 항목 대표 + `alternatives[]`.
- 수용기준: Given `@Scheduled(cron = "${app.settle.cron}")`, When `--scheduled …#settleDaily`, Then `trigger.kind == "scheduled.externalized"`, `property == "app.settle.cron"`; Given `cron = "0 0 3 * * *"`, Then `scheduled.hardcoded`; Given `cron = CRON_DAILY`(상수), Then 해석값 또는 `unknown`.
- 검증 레벨: selftest + 하네스

### REQ-103 — ShedLock 탐지
- 유형: Functional / 우선순위: Must
- 설명: `@SchedulerLock(name, lockAtMostFor, lockAtLeastFor)`, `@EnableSchedulerLock`, `LockProvider` 빈 타입과 `usingDbTime()` 호출 유무, 사용하는 DataSource가 primary인지 기록한다.
- 수용기준: Given fixture `settleDaily`, When 분석, Then `shedlock.name == "settleDaily"`, `provider == "JdbcTemplateLockProvider"`, `using_db_time == false`.
- 검증 레벨: selftest + 하네스

### REQ-104 — Quartz Job 진입점 탐지
- 유형: Functional / 우선순위: Must
- 설명: `JobDetail`/`Trigger` 빈에서 job key·trigger key·cron(외부화 여부)·Job 클래스를 뽑아 `kind=quartz_job`으로 등재. `spring.quartz.job-store-type`, `tablePrefix`, `isClustered`(true면 경고), 별도 DataSource(`@QuartzDataSource`/`setDataSource`)를 기록한다.
- 수용기준: Given fixture, When `--quartz settle.nightly`, Then `trigger.kind == "quartz.jdbc"`, `quartz.table_prefix == "QRTZ_"`, `quartz.cron_property == "app.quartz.cron"`; `--quartz health.ping` → `quartz.jdbc` + `cron_property == null`.
- 검증 레벨: selftest + 하네스

### REQ-105 — `injection.supported`는 프로브 실측에서만 읽는다
- 유형: Functional / 우선순위: Must
- 설명: `.bbtg/artifacts/test-env/scheduled-startup.json`이 있으면 `injection.supported/loader_path/launcher_class`를 거기서 읽고, 없으면 `supported: "unknown"` + 경고("`run-scheduled-job --probe-startup` 필요"). 빌드 파일 플러그인은 `injection.hint`로만 기록.
- 수용기준: Given 프로브 파일 없음, When 분석, Then `injection.supported == "unknown"` 및 warnings에 probe 안내; Given 프로브 파일 `injection_ok: true`, Then `supported == true`.
- 검증 레벨: selftest

### REQ-106 — 격리 가능성 판정(`isolation.components`)
- 유형: Functional / 우선순위: Must
- 설명: 업무 코드·Quartz·ShedLock이 모두 primary `DataSource`를 쓰면 `isolation.supported == true, mode == db_per_test`; 하나라도 별도 DataSource면 `supported == false, reason` + `mode == lock` 자동 전환. `--isolation lock` 명시 시 `lock`.
- 수용기준: Given `@QuartzDataSource` 빈이 있는 소스, When 분석, Then `isolation.supported == false`, `mode == "lock"`, `reason`에 "별도 DataSource"; Given fixture(primary만), Then `supported == true`.
- 검증 레벨: selftest

### REQ-107 — DDL 전략 판정
- 유형: Functional / 우선순위: Must
- 설명: Flyway/Liquibase/`spring.sql.init`/`spring.quartz.jdbc.initialize-schema=always` 중 하나가 있으면 `isolation.ddl_strategy == "app_migration"`(업무 DDL 미적용, `shedlock`/`QRTZ_*`만), 없으면 `files`. 판정 불가(커스텀 초기화 코드)면 `supported=false`.
- 수용기준: Given `flyway-core` 의존성 + `db/migration`, When 분석, Then `ddl_strategy == "app_migration"`; Given fixture, Then `files`.
- 검증 레벨: selftest

### REQ-108 — 동거 작업 기록과 경고
- 유형: Functional / 우선순위: Must
- 설명: 같은 앱의 Spring Batch Job, 가드 없는 Runner, 대상 외 `@Scheduled`/Quartz 진입점을 `coexisting[]`에 기록한다. 하드코딩 동거 작업의 주기가 테스트 창 안(`fixedDelay ≤ 120s`, `initialDelay` 0 등)이면 대상의 프로퍼티 경로를 `unsupported`로 내리고 경고. `@Async` 실행기가 비-Spring 타입이면 경고.
- 수용기준: Given fixture `settleDaily` 분석, When 완료, Then `coexisting[]`에 `RateRefresher#refresh`(externalized)·`CleanupScheduler#purgeExpired`(hardcoded, cron 일 1회 → 창 밖)·Quartz 2건이 있고 프로퍼티 경로는 `supported`; Given 하드코딩 `fixedDelay = 5000` 동거 메서드를 추가한 selftest 소스, Then `trigger.property_path == "unsupported"` + 경고.
- 검증 레벨: selftest + 하네스

### REQ-109 — `--list` kind 집계와 exit 계약
- 유형: Functional / 우선순위: Must
- 설명: `index.json.kinds`에 `scheduled_method`/`quartz_job` 수를 포함하고, 진입점이 하나도 없을 때만 exit 2(스케줄 진입점만 있어도 exit 0). `--scheduled`/`--quartz`는 `--list`/`--job`/`--runner`와 상호배타.
- 수용기준: Given fixture, When `--list`, Then `kinds.scheduled_method == 4`, `kinds.quartz_job == 2`, exit 0; Given `--list --quartz x` 동시 지정, Then argparse 오류 exit 2.
- 검증 레벨: 하네스 + selftest

### REQ-110 — 스케줄 진입점의 병렬 안전 판정
- 유형: Functional / 우선순위: Must
- 설명: verdict는 항상 `shared_scan`(테이블 ≥1) 또는 `unknown`(테이블 0), `partition_keys == []`, 테이블은 시작 메서드 본문 + 1단계 호출 트리에서 수집.
- 수용기준: Given `settleDaily`, When 분석, Then `verdict == "shared_scan"`, tables에 ORDERS·SETTLEMENT; Given DB를 안 쓰는 메서드, Then `unknown`.
- 검증 레벨: selftest + 하네스

### REQ-111 — `--prefer-property` 옵션
- 유형: Functional / 우선순위: Should
- 설명: 지정 시 externalized 진입점에 `trigger.prefer == "property"`를 기록하고 지시서는 주입 경로 테스트를 생성하지 않는다.
- 수용기준: Given `--scheduled …#settleDaily --prefer-property`, Then `trigger.prefer == "property"`; 미지정 시 `"inject"`.
- 검증 레벨: selftest

### B. 프로퍼티 경로 (`ScheduledLauncher`)

### REQ-112 — 발화 시각은 런처가 계산해 플레이스홀더를 치환한다
- 유형: Functional / 우선순위: Must
- 설명: `start(tid, args, allowance)`가 `fireAt = now + allowance`를 계산해 `${FIRE_CRON}`(Spring 6필드), `${FIRE_CRON_QUARTZ}`(Quartz 7필드, `?`와 연도 포함), `${FIRE_INITIAL_DELAY}`(ISO-8601)를 치환한다. `zone`이 있으면 그 zone, 없으면 UTC.
- 수용기준: Given `now=2026-10-17T09:00:00Z`, allowance 20s, When 치환, Then `${FIRE_CRON} == "20 0 9 17 10 *"`, `${FIRE_CRON_QUARTZ} == "20 0 9 17 10 ? 2026"`, `${FIRE_INITIAL_DELAY} == "PT20S"`(selftest는 시각 주입 가능한 내부 메서드로 검증).
- 검증 레벨: selftest(javac + 가짜 docker)

### REQ-113 — fixedDelay/fixedRate 결정표 적용
- 유형: Functional / 우선순위: Must
- 설명: spec §2.2 결정표대로 `delay = PT1H` 고정, `initialDelay` 외부화면 allowance, 부재/0/≤30s 리터럴은 지원, >30s 리터럴 또는 delay 하드코딩은 프로퍼티 경로 `unsupported`(주입 경로 안내).
- 수용기준: Given `fixedDelayString=${app.rate.delay}` + `initialDelayString=${app.rate.initial}`, When 지시서 인자 생성(plan-tests/inspect-batch 출력), Then `--app.rate.delay=PT1H --app.rate.initial=${FIRE_INITIAL_DELAY}`; Given `initialDelay = 60000` 리터럴, Then `property_path == "unsupported"`.
- 검증 레벨: selftest

### REQ-114 — 동거 작업 무력화 인자 부착(프로퍼티 경로)
- 유형: Functional / 우선순위: Must
- 설명: 런처는 `--spring.batch.job.enabled=false`, 대상 외 외부화 cron에 `-`, 외부화 fixedDelay/fixedRate(+initialDelay)에 `PT24H`, 대상이 Quartz가 아니면 `--spring.quartz.auto-startup=false`, 대상이 Quartz면 다른 Quartz 외부화 cron에 `0 0 0 1 1 ? 2099`를 부착한다(무력화 목록은 batch-map `coexisting[]`에서 sys prop `test.scheduled.neutralize`로 전달).
- 수용기준: Given `settleDaily` 프로퍼티 경로 start, When 명령 조립(`--dry-run`), Then 인자에 `--spring.batch.job.enabled=false`, `--app.rate.delay=PT24H`, `--app.report.cron=-`, `--spring.quartz.auto-startup=false`가 포함된다.
- 검증 레벨: selftest(가짜 docker 로그) + E2E-S13

### REQ-115 — `awaitDb`와 미발화 진단
- 유형: Functional / 우선순위: Must
- 설명: 500ms 폴링으로 count 조건을 기다리고, 타임아웃 시 `stop()` 후 `AssertionError("스케줄 미발화: fireAt=… allowance=…s timeout=…s …")`를 던진다. 메시지에 `docker logs`의 `Started … in N seconds`에서 뽑은 실측 기동 시간과 권장 allowance(실측 × 2)를 포함한다.
- 수용기준: Given allowance 1s로 start(E2E-S8), When awaitDb 타임아웃, Then 메시지에 "스케줄 미발화"와 "실측 기동" 문구, 컨테이너·스키마 잔존 0.
- 검증 레벨: E2E-S8 + selftest(가짜 docker logs)

### REQ-116 — 장기 실행 컨테이너 종료와 실행 기록
- 유형: Functional / 우선순위: Must
- 설명: `docker compose run -d --name bbtg-<RUN>-<tid> --label bbtg.run=<RUN> -e TZ=UTC -e JAVA_TOOL_OPTIONS=…`(`--rm` 미사용) → `stop()`은 `docker stop -t 10` → `docker rm` → run record(`state=STOPPED|TIMEOUT`, exec bytes). `close()`는 `stop()`을 호출하고 두 번 호출해도 안전.
- 수용기준: Given 가짜 docker, When start→stop, Then 로그에 `run -d --name … --label …`, `stop -t 10 …`, `rm …` 순서, record `state == "STOPPED"`; stop 2회 호출 시 두 번째는 no-op.
- 검증 레벨: selftest + E2E-S3(`state=STOPPED`)

### REQ-117 — allowance 산식과 best-effort 표기
- 유형: Non-functional / 우선순위: Must
- 설명: 지시서가 쓰는 allowance 리터럴 = 프로브 측정 `startup_seconds` × 2 × (1 + 병렬도/4), 최소 10초·최대 120초. SKILL.md·README에 프로퍼티 경로를 best-effort로, 주입 경로를 기본으로 명시.
- 수용기준: Given `startup_seconds=4.2`, 병렬도 4, When 산식 적용(`run-scheduled-job`이 `test.scheduled.startup-allowance`로 출력), Then `17`(4.2×2×2=16.8 → 올림 17); Given 2.0, Then 10(최소).
- 검증 레벨: selftest + docs_check(E2E-S11)

### C. 주입 경로 (override · `scheduled-inject` · `InvokeLauncher`)

### REQ-118 — 오버라이드 jar 빌드
- 유형: Functional / 우선순위: Must
- 설명: `run-scheduled-job --build-override`가 템플릿 소스를 `docker/bbtg-override/src/`에 복사하고 fat jar의 `BOOT-INF/lib/*.jar:BOOT-INF/classes`를 classpath로 `javac --release <N>` 컴파일해 `docker/bbtg-override/override.jar`를 만든다. Quartz 클래스가 없으면 `QuartzTriggerRunner`를 제외한다.
- 수용기준: Given fixture jar, When `--build-override`, Then `override.jar`에 `io/bbtg/override/BbtgOverrideConfig.class`, `NoopTaskScheduler.class`, `InvokeRunner.class`, `QuartzTriggerRunner.class`가 있고 `javap -v`의 major version이 `--release`와 일치; Given Quartz 없는 jar(selftest 모의), Then `QuartzTriggerRunner` 없음.
- 검증 레벨: selftest(javac) + E2E-S1

### REQ-119 — `scheduled-inject` 서비스와 `loader.path`
- 유형: Functional / 우선순위: Must
- 설명: compose `scheduled-inject`는 `java -cp /app/app.jar -Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib <launcher_class>`로 기동하며 `launcher_class`는 `prepare-test-env`가 Boot 버전/MANIFEST로 정한다(≥3.2 `org.springframework.boot.loader.launch.PropertiesLauncher`, 미만 `org.springframework.boot.loader.PropertiesLauncher`).
- 수용기준: Given fixture(Boot 3.2.5), When `prepare-test-env`, Then `scheduled.launcher_class == "org.springframework.boot.loader.launch.PropertiesLauncher"`; Given Boot 3.1 pom(selftest), Then 구 패키지명; E2E-S1에서 `docker compose config`에 해당 entrypoint.
- 검증 레벨: selftest + E2E-S1

### REQ-120 — no-op 스케줄러로 실 `@Scheduled` 차단
- 유형: Functional / 우선순위: Must
- 설명: `BbtgOverrideConfig`는 `SchedulingConfigurer`(`@Order(LOWEST_PRECEDENCE)`)로 `registrar.setScheduler(NoopTaskScheduler)`를 적용하고 `TaskScheduler` 빈을 등록하지 않는다. no-op 스케줄러는 어떤 `schedule*`도 실행하지 않는다.
- 수용기준: Given 최소 Spring 컨텍스트(selftest)에 `@Scheduled(fixedDelay=100)` 빈 + 오버라이드, When 3초 대기, Then 호출 횟수 0; Given SUT가 자체 `TaskScheduler` 빈을 가진 컨텍스트, Then 기동 성공(빈 충돌 없음).
- 검증 레벨: selftest(H2 + 최소 컨텍스트) + E2E-S13

### REQ-121 — `ApplicationReadyEvent` 시점의 1회 호출
- 유형: Functional / 우선순위: Must
- 설명: 호출기는 `ApplicationReadyEvent` 리스너에서 `bbtg.invoke.delay-ms` 뒤 대상 빈을 `getBean(Class)`(실패 시 `getBeansOfType` 인터페이스/구현 매칭)으로 얻어 `ReflectionUtils.findMethod` + `makeAccessible`로 **프록시를 통해** 1회 호출한다.
- 수용기준: Given 최소 컨텍스트에 `@Transactional`(프록시) 대상 + 비-public `@Scheduled` 메서드, When 기동, Then 메서드가 정확히 1회 호출되고 프록시 어드바이스가 실행됨(카운터 빈으로 검증); Given JDK 동적 프록시(인터페이스 기반), Then 인터페이스 매칭으로 호출 성공.
- 검증 레벨: selftest + E2E-S7

### REQ-122 — `BBTG_INVOKE` 결과 1줄과 exit code
- 유형: Functional / 우선순위: Must
- 설명: stdout에 `BBTG_INVOKE target=<…> result=OK|ERROR durationMs=<n> [exception=<FQN> message=<1줄>] [async=true drainedMs=<n>]` 1줄을 찍고, `bbtg.invoke.exit=true`면 `System.exit(SpringApplication.exit(ctx, () -> code))`로 OK=0/ERROR=1 종료, `exit=false`면 유지.
- 수용기준: Given 정상 호출, Then 라인 `result=OK` + exit 0; Given 예외 던지는 대상, Then `result=ERROR exception=java.lang.IllegalStateException` + exit 1(selftest는 `System.exit`를 `ExitHandler` 주입으로 가로채 코드만 검증; E2E-S7은 실제 exit).
- 검증 레벨: selftest + E2E-S2/S7

### REQ-123 — `@Async` 대상의 드레인
- 유형: Functional / 우선순위: Must
- 설명: 대상이 `@Async`면 종료 전에 컨텍스트의 모든 `ThreadPoolTaskExecutor`/`ThreadPoolTaskScheduler`가 `activeCount == 0 && queue.isEmpty()`가 될 때까지 100ms 폴링(상한 `bbtg.invoke.timeout-ms`, 기본 60000), 초과 시 `result=ERROR exception=AsyncDrainTimeout`. 결과에 `async=true drainedMs=<n>`.
- 수용기준: Given `@Async` 대상이 500ms 뒤 DB에 쓰는 최소 컨텍스트, When 호출+종료, Then exit 전에 쓰기가 완료돼 있고 라인에 `async=true`; Given 작업이 timeout보다 긴 경우, Then `AsyncDrainTimeout` exit 1.
- 검증 레벨: selftest + E2E-S7(`sendAsync`)

### REQ-124 — Quartz 트리거 호출과 실 트리거 억제·복원
- 유형: Functional / 우선순위: Must
- 설명: `InvokeLauncher`는 Quartz가 classpath에 있으면 **모든 대상**에 `--spring.quartz.auto-startup=false`를 부착. Quartz 대상이면 호출기가 기존 트리거를 개별 `pauseTrigger` → `scheduler.start()` → `JobListener` 등록 → `triggerJob(jobKey)` → `jobWasExecuted` 대기(`bbtg.quartz.timeout-ms`) → 종료 직전 일시정지한 트리거 `resumeTrigger`. `scheduler.isStarted()` 아니면 `SchedulerNotStarted`.
- 수용기준: Given RAM 스케줄러 + 먼 미래 cron 트리거 + 대상 Job(selftest), When 호출, Then Job 1회 실행, 다른 트리거 미발화, 종료 시 트리거 상태 `NORMAL`로 복원; Given JDBC store fixture(E2E-S5), Then `nightly` Job green이고 실행 후 `QRTZ_TRIGGERS.TRIGGER_STATE`에 `PAUSED` 잔존 0.
- 검증 레벨: selftest + E2E-S5

### REQ-125 — Batch Job 자동 실행 차단(주입 경로)
- 유형: Functional / 우선순위: Must
- 설명: `InvokeLauncher`는 모든 대상에 `--spring.batch.job.enabled=false`를 부착한다.
- 수용기준: Given `InvokeLauncher --dry-run`, Then 인자에 `--spring.batch.job.enabled=false` 포함.
- 검증 레벨: selftest + E2E-S13

### REQ-126 — `--probe-startup` 4항목과 결과 파일
- 유형: Functional / 우선순위: Must
- 설명: ① `scheduled-inject` 기동→exit 0(`target=none`), ② `scheduled`를 빈 프로브 스키마(`<base>_probe`, DDL 전략 적용)로 기동해 `Started … in N seconds` 측정 + `docker stop` 10초 내 종료, ③ 앱 사용자가 새 스키마에 접속 가능, ④ ShedLock 있으면 lockHeld 의미 실측. 결과 `scheduled-startup.json`(`injection_ok, startup_seconds, loader_path, launcher_class, grant_ok, shedlock_lock_held_ok`). 실패 시 exit 3 + 원인.
- 수용기준: Given fixture + Docker, When `--probe-startup`, Then 파일 6필드 모두 존재, `injection_ok == true`, `startup_seconds > 0`; Given `loader.path`가 깨진 compose(selftest 가짜 docker가 BBTG_INVOKE 미출력), Then exit 3 + "BBTG_INVOKE 미출력".
- 검증 레벨: E2E-S1(파일 존재·값) + selftest

### REQ-127 — `InvokeLauncher.Result.invoke()` 파싱과 미기동 오류
- 유형: Functional / 우선순위: Must
- 설명: `Result.invoke()`는 `BBTG_INVOKE` 라인을 `Invoke{ok, error, exceptionFqn, message, durationMs, async}`로 파싱한다. 라인이 없으면 `AssertionError("호출기 미기동: … injection.supported 확인")`.
- 수용기준: Given stdout에 `BBTG_INVOKE … result=ERROR exception=X message=boom`, Then `invoke().error()==true`, `exceptionFqn()=="X"`; Given 라인 없음, Then AssertionError 메시지 포함.
- 검증 레벨: selftest

### REQ-128 — MANIFEST 기반 Boot 로더 인정 범위
- 유형: Functional / 우선순위: Must
- 설명: 프로브의 MANIFEST 검사는 `Main-Class`가 `JarLauncher`/`PropertiesLauncher`/`WarLauncher`(신·구 패키지)이고 `Start-Class`·`BOOT-INF/classes`·`BOOT-INF/lib`가 있으면 Boot 로더 레이아웃으로 인정, shaded/커스텀 Main은 `injection_ok=false`(exit 0, 파일 기록).
- 수용기준: Given `Main-Class: com.example.Main` jar(selftest 모의), Then `injection_ok == false`; Given `PropertiesLauncher` Main-Class, Then 인정.
- 검증 레벨: selftest

### D. JDBC 트리거 조정

### REQ-129 — Quartz JDBC nudge 순서와 재시도 (best-effort)
- 유형: Functional / 우선순위: Should
- 설명: start → `QuartzMeta.awaitTriggerRow`(대상 행 `WAITING`) → `nudgeTrigger`(`NEXT_FIRE_TIME=now` UPDATE, 0행이면 1초 후 재시도 최대 5회) → `awaitDb`. 단언은 업무 DB, `QRTZ_FIRED_TRIGGERS`는 보조. 5회 반복 flake율을 매트릭스에 기록.
- 수용기준: Given fixture `nightly` JDBC store + `idleWaitTime=1000`, When 위 순서, Then `REPORT` 행 생성(`awaitDb`) 5회 반복 중 ≥ 4회 green(flake율 기록); Given 행 미생성, Then `AssertionError("QRTZ_TRIGGERS 에 … 행 없음")`.
- 검증 레벨: E2E-S5 + selftest(H2 QRTZ 테이블 모의)

### E. 테스트별 DB 스키마 격리

### REQ-130 — `TestSchema.create`: 생성·GRANT·DDL·보상
- 유형: Functional / 우선순위: Must
- 설명: admin으로 `CREATE DATABASE`(PostgreSQL `CREATE SCHEMA`) → 레지스트리 `+` → `GRANT ALL ON <schema>.* TO <app_user>` → DDL 전략에 따른 파일 적용(세미콜론 분리). GRANT/DDL 실패 시 즉시 `DROP` 후 예외. `hostJdbcUrl()`/`containerJdbcUrl()`은 `connectionTimeZone=UTC`를 포함.
- 수용기준: Given H2(selftest, MySQL 모드) 또는 MySQL(E2E), When create, Then 스키마 존재 + 테이블 생성 + 레지스트리 `+` 1줄; Given 깨진 DDL, Then 예외 후 스키마 없음 + 레지스트리 `+`/`-` 쌍; `containerJdbcUrl()`에 `settledb_<tid>`와 `connectionTimeZone=UTC`.
- 검증 레벨: selftest + E2E-S6

### REQ-131 — 레지스트리 append-only와 잠금
- 유형: Functional / 우선순위: Must
- 설명: `test.schema.registry` 파일에 `+<schema>`/`-<schema>` 줄을 append-only로 쓰고, JVM 전역 `ReentrantLock` + `FileChannel.lock()`으로 직렬화한다. 읽는 쪽은 상쇄해 잔존 집합을 얻는다.
- 수용기준: Given 8스레드가 동시에 create/drop 100회(selftest), Then 파일의 줄 수 == 200, 잔존 집합 == ∅, 찢어진 줄 0.
- 검증 레벨: selftest

### REQ-132 — run 범위 누수 검사(exit 4)
- 유형: Functional / 우선순위: Must
- 설명: 정상 종료 후 레지스트리 잔존 집합 ∪ `SHOW DATABASES LIKE '<base>\_T<runId>%'`(이스케이프; PostgreSQL `pg_namespace`)가 비어 있지 않으면 목록 출력 + exit 4, 삭제하지 않음. 다른 run-id의 스키마는 보지 않음.
- 수용기준: Given diagnostic 테스트가 `drop()`을 생략(E2E-S14), When `run-scheduled-job`, Then exit 4 + 스키마명 출력 + 스키마 잔존; Given 다른 run-id 스키마만 존재(selftest 가짜 DB), Then exit 0.
- 검증 레벨: E2E-S14 + selftest

### REQ-133 — 중단 경로의 스키마 정리
- 유형: Functional / 우선순위: Must
- 설명: SIGINT/SIGTERM/테스트 타임아웃 시 프로세스 그룹 kill → 컨테이너 정리 → **레지스트리 잔존 스키마만 `DROP`** → exit ≠ 0.
- 수용기준: Given E2E-S9가 실행 중 SIGINT, Then 컨테이너 잔존 0, 레지스트리 잔존 스키마 0(DROP 완료), exit ≠ 0.
- 검증 레벨: E2E-S9 + selftest(가짜 docker + H2)

### REQ-134 — `lock` 모드 폴백
- 유형: Functional / 우선순위: Must
- 설명: `isolation.mode == lock`이면 지시서는 `TestSchema`를 쓰지 않고 1차 락 모델(테이블 READ_WRITE + `batch:global` READ)로 생성하며 SB4가 lock 규칙으로 검사한다. precheck에서 스키마 생성 권한이 없으면 exit 3 + `--isolation lock` 안내.
- 수용기준: Given `--isolation lock`으로 생성한 클래스(E2E-S14), Then `check-test-code --profile scheduled` exit 0이고 테스트 green; Given CREATE 권한 없는 admin 자격(selftest 가짜 DB), Then precheck exit 3 + 안내 문구.
- 검증 레벨: E2E-S14 + selftest

### REQ-135 — UTC 시계 규칙
- 유형: Non-functional / 우선순위: Must
- 설명: DB 컨테이너 `--default-time-zone=+00:00`, 앱 컨테이너 `TZ=UTC`, 테스트·앱 JDBC URL `connectionTimeZone=UTC`, `02-shedlock.sql`은 ShedLock 공식 MySQL DDL. lockHeld 선점 행은 `usingDbTime`이면 `NOW(3)`, 아니면 `UTC_TIMESTAMP(3)` 기준.
- 수용기준: Given `prepare-test-env`, Then compose `db.command`에 `--default-time-zone=+00:00`, `scheduled*.environment.TZ == UTC`; E2E-S4 lockHeld green(선점 미만료로 skip 발생).
- 검증 레벨: selftest(compose 생성) + E2E-S4

### REQ-136 — 스키마 이름 길이 예산
- 유형: Non-functional / 우선순위: Must
- 설명: `<base>`를 40자로 잘라 `_T<runId><nonce><seq>`를 붙이며 총 ≤ 60자(MySQL 64 제한).
- 수용기준: Given base 길이 55 + tid 18, Then 생성 이름 길이 60 이하, 접두 40자 유지.
- 검증 레벨: selftest

### F. `check-test-code --profile scheduled`

### REQ-137 — SB1·SB6 금지 패턴
- 유형: Functional / 우선순위: Must
- 설명: `@SpringBootTest`/`SpringApplication.run`/`@EnableScheduling`/대상 클래스 `new` → SB1 violation; `awaitLog`·`stdout()`·`stderr()`를 assert 인자로 → SB6 violation.
- 수용기준: Given `validate-fixtures/scheduled-invalid`(각 패턴 1개), Then 해당 규칙 violation; `scheduled-valid`는 exit 0.
- 검증 레벨: selftest + 하네스

### REQ-138 — SB2 관측 단언
- 유형: Functional / 우선순위: Must
- 설명: 마스킹 본문에서 `assert*` 인자에 `Db.`/`TestSchema`/`db().` 조회가 포함돼야 하며, `exitCode()`/`invoke().ok()`만 단언하면 violation. 대상 호출은 `InvokeLauncher.launch(`·`ScheduledLauncher.start(`·`.awaitDb(`.
- 수용기준: Given `assertTrue(r.invoke().ok())`만 있는 테스트, Then SB2 violation; Given DB count 단언 추가, Then 통과; 문자열 리터럴 안의 `Db.`는 무시(마스킹).
- 검증 레벨: selftest

### REQ-139 — SB3 타임아웃 리터럴(모든 대상 호출)
- 유형: Functional / 우선순위: Must
- 설명: `InvokeLauncher.launch(`·`ScheduledLauncher.start(`·`.awaitDb(` **모두**에 `Duration.ofX(N)` 리터럴 ≤ 10분. 상수·누락·초과 → violation.
- 수용기준: Given 두 번째 `awaitDb`에 Duration 없음, Then violation; Given `Duration.ofMinutes(11)`, Then violation.
- 검증 레벨: selftest

### REQ-140 — SB4 격리 사용 검사
- 유형: Functional / 우선순위: Must
- 설명: `db_per_test`면 `TestSchema.create(` + try-with-resources 또는 `finally` 안의 `.drop()`/`.close()`; `lock`이면 1차 BB4 규칙(테이블 READ_WRITE + `batch:global` READ).
- 수용기준: Given `TestSchema` 생성 후 drop/close 없음, Then violation; Given try-with-resources, Then 통과; Given batch-map `isolation.mode=lock` + 테이블 락 누락, Then violation.
- 검증 레벨: selftest

### REQ-141 — SB5 setup 선행과 런처 수명
- 유형: Functional / 우선순위: Must
- 설명: setup 호출(`executeFile`/`execute`/`WireMockStubs.register`)이 있다면 모두 `start(`/`launch(` 앞에 있어야 하고, `ScheduledLauncher`는 try-with-resources 또는 `finally { stop(); }` 안에서만 사용. setup 없는 테스트는 위반 아님.
- 수용기준: Given `start(` 뒤에 `executeFile`, Then violation; Given setup 없는 `noTarget` 테스트, Then 통과; Given `ScheduledLauncher` 변수에 try/finally 없음, Then violation.
- 검증 레벨: selftest

### REQ-142 — SB7 `batch:global` READ 선언
- 유형: Functional / 우선순위: Must
- 설명: 스케줄 테스트 클래스는 `@ResourceLock("batch:global", READ)`를 선언해야 한다(1차 BB4 전역 락과 호환).
- 수용기준: Given 선언 누락, Then violation; Given 선언, Then 통과.
- 검증 레벨: selftest + 하네스

### G. 기존 스킬 확장

### REQ-143 — `plan-tests --entry-kind scheduled` 케이스 집합
- 유형: Functional / 우선순위: Must
- 설명: spec §4.6 표대로 케이스를 생성한다: `happyPath_*_invoke`(injection.supported), `happyPath_*_property`(externalized, prefer에 따라), `noTarget_*`, `lockHeld_*`(ShedLock, **주입 경로 전용**), `errorPath_*_<external>`, `asyncPath_*`(`@Async`, `awaitDb` note), `quartzHappyPath_*_invoke|_property`, `quartzJdbcNudge_*`(Should). `--entry-kind` choices에 `scheduled` 추가.
- 수용기준: Given fixture `settleDaily` batch-map, When `plan-tests --entry-kind scheduled --batch-map …`, Then 케이스 id에 `happyPath_settleDaily_invoke`, `happyPath_settleDaily_property`, `noTarget_settleDaily`, `lockHeld_settleDaily`가 있고 lockHeld의 `path == "inject"`; `sendAsync`는 `asyncPath_sendAsync` + note에 "awaitDb".
- 검증 레벨: selftest + 하네스

### REQ-144 — `dependency-map --entry-kind scheduled`
- 유형: Functional / 우선순위: Must
- 설명: 시작 메서드 1개에서 호출 트리를 만들고 `[Table]` 라인을 낸다(Runner 경로 재사용). `load_batch_map`이 두 kind를 `StartMethod` 1개로 읽는다.
- 수용기준: Given `settleDaily` batch-map, When `dependency-map --entry-kind scheduled --batch-map …`, Then 산출물에 `SettleScheduler.settleDaily` 루트와 `[Table] ORDERS`·`SETTLEMENT`; `load_batch_map(scheduled_json).start_methods` 길이 1, role `scheduled`; `quartz_job` → role `quartz`, method `executeInternal`.
- 검증 레벨: selftest(entry_point·dependency-map) + 하네스

### REQ-145 — `prepare-test-env` 스케줄 필드와 compose 레시피
- 유형: Functional / 우선순위: Must
- 설명: `scheduling.enabled`, `quartz.{job_store_type, table_prefix, clustered, datasource}`, `shedlock.{present, provider, using_db_time, datasource}`, `isolation.db_per_test.{supported, reason, create_sql, ddl_strategy}`, 다중 `DataSource` 빈 목록, `scheduled.launcher_class`를 산출하고, compose 레시피에 `scheduled`/`scheduled-inject` 서비스(TZ, 볼륨, entrypoint)와 `db.command --default-time-zone=+00:00`을 포함한다.
- 수용기준: Given fixture, When `prepare-test-env --path .`, Then `quartz.job_store_type == "jdbc"`, `shedlock.present == true`, `isolation.db_per_test.supported == true`, `ddl_strategy == "files"`, 레시피에 두 서비스와 `PropertiesLauncher` entrypoint.
- 검증 레벨: selftest + 하네스

### REQ-146 — `derive-test-data`/`scan-test-assets` `--entry` 형식
- 유형: Functional / 우선순위: Must
- 설명: `--entry`가 `FQN#method`(scheduled)와 `group.name`(quartz)을 받아 기존 테스트 자산을 이름 경계 일치로 찾는다.
- 수용기준: Given `--entry com.example.settle.schedule.SettleScheduler#settleDaily`, Then `existing_coverage_found == false`(fixture에 테스트 없음); Given `--entry settle.nightly`와 `*QuartzBlackBoxTest`가 있는 디렉터리(selftest), Then found.
- 검증 레벨: selftest + 하네스

### REQ-147 — `run-scheduled-job` precheck·exit code
- 유형: Functional / 우선순위: Must
- 설명: `precheck_compose(..., service="scheduled")`와 `service="scheduled-inject"`(주입 클래스 존재 시) 검사(`--no-interpolate --format json`; profiles, entrypoint, `/bbtg` 볼륨, `TZ`), `override.jar`·`scheduled-startup.json` 존재, 스키마 생성 권한(`CREATE DATABASE bbtg_precheck_<run>` → DROP). exit 0/1/3/4(1차와 동일).
- 수용기준: Given `scheduled-inject` 볼륨 누락 compose(selftest 가짜 `docker compose config`), Then exit 3 + 메시지; Given `scheduled-startup.json` 없음, Then exit 3 + `--probe-startup` 안내; Given 테스트 0건, Then exit 1.
- 검증 레벨: selftest + E2E-S2(0건 → exit 1)

### REQ-148 — `precheck_compose` 공용화와 1차 불변
- 유형: Non-functional / 우선순위: Must
- 설명: `precheck_compose`를 `common_lib/coverage_tools.py`로 옮기고 `service="batch"` 기본값을 둔다. 1차 `run-batch-job`·`server-coverage` selftest와 하네스 40케이스 기대값은 불변.
- 수용기준: Given 변경 후, When `python3 skills/run-batch-job/selftest.py`·`server-coverage/selftest.py`·`tests/run_tests.py`, Then 1차 수치(67/67·38/38·40/40 부분) 그대로 통과; `coverage_tools.precheck_compose(path, docker, service="scheduled")` 호출 가능.
- 검증 레벨: selftest + 하네스(E2E-S12)

### REQ-149 — `run-scheduled-job --launch`
- 유형: Functional / 우선순위: Should
- 설명: `scheduled-inject` 서비스 1회 실행, exit code 전파, `stdout_tail` 200줄, `launch.json` 1건.
- 수용기준: Given 가짜 docker exit 2, When `--launch -- …`, Then 프로세스 exit 2, `launch.json` 1건, `stdout_tail` ≤ 200줄.
- 검증 레벨: selftest

### REQ-150 — 슬래시 커맨드 라우팅
- 유형: Functional / 우선순위: Must
- 설명: `commands/create.md`: Controller 있음 → `generate-tests`; 없으면 `inspect-batch --list`; `batch_job`/`runner`만 → `generate-batch-tests`; `scheduled_method`/`quartz_job`만 → `generate-scheduled-tests`; 둘 다 → 배치 → 스케줄 순서, pre-step 1회; 그 외 → 사용자 확인; 캐시 미사용. `commands/run.md`: `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` → `run-scheduled-job`, 혼합 → 두 실행기 순차 + `--server-dir` 공유.
- 수용기준: Given 두 파일, When E2E-S11 정적 검사, Then 문구 `generate-scheduled-tests`, `scheduled_method`, `ScheduledBlackBoxTest`, `run-scheduled-job`, `--server-dir` 존재.
- 검증 레벨: E2E-S11

### REQ-151 — 문서·버전·CI
- 유형: Non-functional / 우선순위: Must
- 설명: README KO/EN(특징 1줄, 그레이박스 문단, 구조 트리, 스킬 표 2행, fixture 행, `examples/scheduled/`, 한계), `plugin.json` 1.3.0 + keywords `scheduled`/`quartz`/`shedlock`, `ci.yml` 주석 50케이스/17스위트, 설계·요구사항 링크.
- 수용기준: Given 변경 후, When E2E-S11 docs_check, Then 모든 문구·링크 존재, `plugin.json.version == "1.3.0"`.
- 검증 레벨: E2E-S11

### REQ-152 — 회귀 수치와 1차 불변
- 유형: Non-functional / 우선순위: Must
- 설명: `tests/run_tests.py` 50/50(23+17+10), `tests/run_selftests.py` 17/17(tree-sitter 유/무 모두), compileall 0, 1차 selftest 기대값 불변.
- 수용기준: Given 최종 브랜치, When E2E-S12, Then 세 수치 충족.
- 검증 레벨: E2E-S12

### REQ-153 — E2E 전체 소요 상한
- 유형: Non-functional / 우선순위: Must
- 설명: `tests/e2e/scheduled/run_e2e.py --all` ≤ 2400초(잠정; 첫 측정 후 1회 개정 규칙 — 초과 시 측정×1.5로 개정하고 이 문서·매트릭스·README에 기록).
- 수용기준: Given Docker 환경, When `--all`, Then 총 소요 ≤ 2400초 기록.
- 검증 레벨: E2E(전체)

### REQ-154 — 1차 Job의 스키마 격리 opt-in
- 유형: Functional / 우선순위: Could
- 설명: `inspect-batch --job X --isolation db-per-test`로 1차 shared_scan Job에 스키마 격리(`BATCH_*` DDL 포함)를 적용한다.
- 수용기준: (이번 릴리스 제외 — 설계만)
- 검증 레벨: — (🔵 deferred)

### REQ-155 — `generate-scheduled-tests` 지시서
- 유형: Functional / 우선순위: Must
- 설명: SKILL.md가 Pre-Step(compose 2서비스·DDL·`--build-override --probe-startup`), B0~B6, 트리거 선택 규칙(주입 기본, externalized는 프로퍼티 경로 1개 이상, `--prefer-property`), 템플릿 복사 규칙(6종 같은 패키지), 네이밍, 결정표, 동거 작업 무력화, allowance 리터럴 산식, lockHeld 주입 전용, SB1~SB7, 진단 힌트, 한계를 담는다. 길이 ≤ `generate-tests/SKILL.md`의 절반.
- 수용기준: Given SKILL.md, When E2E-S11 정적 검사, Then 필수 절 제목과 `--build-override`, `--probe-startup`, `${FIRE_CRON}`, `batch:global`, `scheduled-inject` 문구 존재; 모든 CLI 플래그가 `--help`에 존재.
- 검증 레벨: E2E-S11 + 리뷰

### REQ-156 — 고정 산출물 `examples/scheduled/`
- 유형: Functional / 우선순위: Must
- 설명: fixture 6 진입점에 대해 지시서를 따라 생성한 테스트(≥ 14 메서드, 두 경로 포함) + `docker/`(2서비스, override.jar 소스·빌드 스크립트) + `.bbtg/artifacts/`(batch-map·test-env·batch-runs·coverage·mutation) + README(명령·수치·발견 결함·REQ 체크리스트)를 고정한다. 절대경로 0.
- 수용기준: Given `examples/scheduled`, When E2E-S1, Then 파일 존재 + 6클래스 `check-test-code --profile scheduled` exit 0; When E2E-S2, Then run green + 커버리지 PASS.
- 검증 레벨: E2E-S1·S2

### REQ-157 — fixture `tests/springboot-scheduled`
- 유형: Functional / 우선순위: Must
- 설명: Spring Boot 3.2.5 + MyBatis + MySQL + `spring-boot-starter-quartz`(JDBC store) + ShedLock(`usingDbTime` 미사용) 앱. 진입점 6종(spec §9.1 표), 테이블 ORDERS/SETTLEMENT/RATE_CACHE/REPORT + `shedlock` + `QRTZ_*`, `@EnableScheduling`·`@EnableAsync`·`@EnableSchedulerLock`.
- 수용기준: Given fixture, When JDK 17 `mvn -q -DskipTests package`, Then fat jar 생성; `inspect-batch --list` 6건(REQ-101·104).
- 검증 레벨: 하네스(pre_cases)

### REQ-158 — 무간섭(동거 작업이 테스트 스키마를 건드리지 않음)
- 유형: Functional / 우선순위: Must
- 설명: 주입 경로 호출 중 다른 `@Scheduled`(짧은 delay)·Quartz 실 cron·Batch Job이 실행되지 않고, 프로퍼티 경로에서 대상 외 외부화 cron은 `-`로 무력화된다.
- 수용기준: Given `RateRefresher` delay를 5초로 둔 설정(E2E-S13), When `settleDaily` 주입 호출, Then `RATE_CACHE` 행 수 불변; When `settleDaily` 프로퍼티 경로, Then `REPORT` 불변(`sendAsync` cron `-`).
- 검증 레벨: E2E-S13

### REQ-159 — 스키마 격리 병렬 실행
- 유형: Non-functional / 우선순위: Must
- 설명: 병렬도 4로 5회 반복 green, `max_concurrency ≥ 3`, 반복 후 run 범위 스키마 잔존 0, 스키마 생성 평균 시간 기록.
- 수용기준: Given E2E-S6, Then 5/5 green, `max_concurrency ≥ 3`, `SHOW DATABASES LIKE 'settledb\_T<runId>%'` 0건, README에 평균 생성 시간.
- 검증 레벨: E2E-S6

### REQ-160 — 1차·2차 혼합 실행
- 유형: Functional / 우선순위: Should
- 설명: 1차 배치 fixture 테스트와 2차 fixture 테스트를 한 run-id로 순차 실행(`run-batch-job` → `run-scheduled-job`, `--server-dir` 공유)해도 exec 머지·누수 검사가 정상.
- 수용기준: Given E2E-S10, Then 두 실행기 exit 0, 머지된 exec 1개, 누수 0.
- 검증 레벨: E2E-S10

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 | Level | Status |
|--------|----------|-------------|-------|--------|
| REQ-101 | `@Scheduled` 진입점 탐지 | run_tests `inspect-batch --list (scheduled)`; inspect-batch selftest `REQ-101:*` | 하네스+selftest | 🔴 planned |
| REQ-102 | 외부화/하드코딩 분류 | inspect-batch selftest `REQ-102:*` | selftest | 🔴 planned |
| REQ-103 | ShedLock 탐지 | inspect-batch selftest `REQ-103:*` | selftest | 🔴 planned |
| REQ-104 | Quartz 진입점 탐지 | run_tests `inspect-batch --quartz settle.nightly`; selftest `REQ-104:*` | 하네스+selftest | 🔴 planned |
| REQ-105 | `injection.supported` 프로브 기반 | inspect-batch selftest `REQ-105:*` | selftest | 🔴 planned |
| REQ-106 | 격리 가능성 판정 | inspect-batch selftest `REQ-106:*` | selftest | 🔴 planned |
| REQ-107 | DDL 전략 판정 | inspect-batch/prepare-test-env selftest `REQ-107:*` | selftest | 🔴 planned |
| REQ-108 | 동거 작업 기록·경고 | inspect-batch selftest `REQ-108:*`; run_tests | selftest+하네스 | 🔴 planned |
| REQ-109 | `--list` 집계·exit 계약 | run_tests; selftest `REQ-109:*` | 하네스+selftest | 🔴 planned |
| REQ-110 | 병렬 안전 판정 | selftest `REQ-110:*`; run_tests | selftest+하네스 | 🔴 planned |
| REQ-111 | `--prefer-property` | selftest `REQ-111:*` | selftest | 🔴 planned |
| REQ-112 | fireAt 계산·치환 | run-scheduled-job selftest `REQ-112:*` | selftest | 🔴 planned |
| REQ-113 | fixedDelay 결정표 | selftest `REQ-113:*` | selftest | 🔴 planned |
| REQ-114 | 동거 작업 무력화 인자 | selftest `REQ-114:*`; E2E-S13 | selftest+E2E | 🔴 planned |
| REQ-115 | `awaitDb`·미발화 진단 | E2E-S8; selftest `REQ-115:*` | E2E+selftest | 🔴 planned |
| REQ-116 | 장기 컨테이너 종료·기록 | selftest `REQ-116:*`; E2E-S3 | selftest+E2E | 🔴 planned |
| REQ-117 | allowance 산식 | selftest `REQ-117:*`; E2E-S11 | selftest+E2E | 🔴 planned |
| REQ-118 | 오버라이드 jar 빌드 | selftest `REQ-118:*`; E2E-S1 | selftest+E2E | 🔴 planned |
| REQ-119 | `scheduled-inject`·`loader.path` | prepare-test-env selftest `REQ-119:*`; E2E-S1 | selftest+E2E | 🔴 planned |
| REQ-120 | no-op 스케줄러 | generate-scheduled-tests selftest `REQ-120:*`; E2E-S13 | selftest+E2E | 🔴 planned |
| REQ-121 | READY 시점 1회 호출 | selftest `REQ-121:*`; E2E-S7 | selftest+E2E | 🔴 planned |
| REQ-122 | `BBTG_INVOKE`·exit code | selftest `REQ-122:*`; E2E-S2/S7 | selftest+E2E | 🔴 planned |
| REQ-123 | `@Async` 드레인 | selftest `REQ-123:*`; E2E-S7 | selftest+E2E | 🔴 planned |
| REQ-124 | Quartz 호출·억제·복원 | selftest `REQ-124:*`; E2E-S5 | selftest+E2E | 🔴 planned |
| REQ-125 | Batch 자동 실행 차단 | selftest `REQ-125:*`; E2E-S13 | selftest+E2E | 🔴 planned |
| REQ-126 | `--probe-startup` | E2E-S1; selftest `REQ-126:*` | E2E+selftest | 🔴 planned |
| REQ-127 | `invoke()` 파싱 | selftest `REQ-127:*` | selftest | 🔴 planned |
| REQ-128 | MANIFEST 인정 범위 | selftest `REQ-128:*` | selftest | 🔴 planned |
| REQ-129 | JDBC nudge (Should) | E2E-S5; selftest `REQ-129:*` | E2E+selftest | 🔴 planned |
| REQ-130 | `TestSchema.create` | selftest `REQ-130:*`; E2E-S6 | selftest+E2E | 🔴 planned |
| REQ-131 | 레지스트리 원자성 | selftest `REQ-131:*` | selftest | 🔴 planned |
| REQ-132 | run 범위 누수 exit 4 | E2E-S14; selftest `REQ-132:*` | E2E+selftest | 🔴 planned |
| REQ-133 | 중단 경로 정리 | E2E-S9; selftest `REQ-133:*` | E2E+selftest | 🔴 planned |
| REQ-134 | `lock` 모드 폴백 | E2E-S14; selftest `REQ-134:*` | E2E+selftest | 🔴 planned |
| REQ-135 | UTC 시계 규칙 | prepare-test-env selftest `REQ-135:*`; E2E-S4 | selftest+E2E | 🔴 planned |
| REQ-136 | 이름 길이 예산 | selftest `REQ-136:*` | selftest | 🔴 planned |
| REQ-137 | SB1·SB6 | check-test-code selftest `REQ-137:*`; run_tests scheduled-invalid | selftest+하네스 | 🔴 planned |
| REQ-138 | SB2 | selftest `REQ-138:*` | selftest | 🔴 planned |
| REQ-139 | SB3 | selftest `REQ-139:*` | selftest | 🔴 planned |
| REQ-140 | SB4 | selftest `REQ-140:*` | selftest | 🔴 planned |
| REQ-141 | SB5 | selftest `REQ-141:*` | selftest | 🔴 planned |
| REQ-142 | SB7 | selftest `REQ-142:*`; run_tests scheduled-valid | selftest+하네스 | 🔴 planned |
| REQ-143 | plan-tests 케이스 집합 | plan-tests selftest `REQ-143:*`; run_tests | selftest+하네스 | 🔴 planned |
| REQ-144 | dependency-map·`load_batch_map` | entry_point/dependency-map selftest `REQ-144:*`; run_tests | selftest+하네스 | 🔴 planned |
| REQ-145 | prepare-test-env 필드·레시피 | selftest `REQ-145:*`; run_tests | selftest+하네스 | 🔴 planned |
| REQ-146 | `--entry` 형식 | derive-test-data/scan-test-assets selftest `REQ-146:*`; run_tests | selftest+하네스 | 🔴 planned |
| REQ-147 | run-scheduled-job precheck·exit | selftest `REQ-147:*`; E2E-S2 | selftest+E2E | 🔴 planned |
| REQ-148 | `precheck_compose` 공용화·1차 불변 | run-batch-job/server-coverage selftest 불변; E2E-S12 | selftest+E2E | 🔴 planned |
| REQ-149 | `--launch` (Should) | selftest `REQ-149:*` | selftest | 🔴 planned |
| REQ-150 | 라우팅 | E2E-S11 | E2E(정적) | 🔴 planned |
| REQ-151 | 문서·버전·CI | E2E-S11 | E2E(정적) | 🔴 planned |
| REQ-152 | 회귀 수치 | E2E-S12 | E2E | 🔴 planned |
| REQ-153 | E2E 소요 상한 | E2E `--all` 소요 | E2E | 🔴 planned |
| REQ-154 | 1차 Job 스키마 격리 opt-in (Could) | — | — | 🔵 deferred |
| REQ-155 | 지시서 | E2E-S11 + 리뷰 | E2E(정적) | 🔴 planned |
| REQ-156 | 고정 산출물 | E2E-S1·S2 | E2E | 🔴 planned |
| REQ-157 | fixture | run_tests pre_cases | 하네스 | 🔴 planned |
| REQ-158 | 무간섭 | E2E-S13 | E2E | 🔴 planned |
| REQ-159 | 스키마 격리 병렬 | E2E-S6 | E2E | 🔴 planned |
| REQ-160 | 1차·2차 혼합 실행 (Should) | E2E-S10 | E2E | 🔴 planned |

Coverage: 0/59 green (0%) — target 100% (대상: Must 55 + 미연기 Should 4 = 59; Could 1 deferred(🔵))

## E2E 케이스 ↔ REQ 색인

| E2E | REQ |
|---|---|
| S1 | 118, 119, 126, 156 |
| S2 | 122, 147, 156 |
| S3 | 116 |
| S4 | 135 (+103) |
| S5 | 124, 129 |
| S6 | 130, 159 |
| S7 | 121, 122, 123 |
| S8 | 115 |
| S9 | 133 |
| S10 | 160 |
| S11 | 117, 150, 151, 155 |
| S12 | 148, 152 |
| S13 | 114, 120, 125, 158 |
| S14 | 132, 134 |

## 부록 A. 하네스 신규 케이스(10건, 총 50)

1. `inspect-batch --list` (6 진입점, kinds 집계) — REQ-101·104·109
2. `inspect-batch --scheduled …SettleScheduler#settleDaily` — REQ-102·103·108·110
3. `inspect-batch --scheduled …CleanupScheduler#purgeExpired` (hardcoded) — REQ-102
4. `inspect-batch --scheduled …RateRefresher#refresh` (fixedDelay 외부화) — REQ-113
5. `inspect-batch --quartz settle.nightly` — REQ-104
6. `prepare-test-env` (scheduled 필드·레시피) — REQ-145
7. `plan-tests --entry-kind scheduled` (settleDaily) — REQ-143
8. `dependency-map --entry-kind scheduled` — REQ-144
9. `check-test-code --profile scheduled` `scheduled-valid` exit 0 — REQ-142
10. `check-test-code --profile scheduled` `scheduled-invalid` violations — REQ-137

## 부록 B. selftest 스위트(신규 2 → 총 17)

- `skills/run-scheduled-job/selftest.py` — REQ-112·113·114·115·116·117·126·127·128·131·132·133·134·136·147·149
- `skills/generate-scheduled-tests/selftest.py` — REQ-118·120·121·122·123·124·130(H2) (override 소스 컴파일 + 최소 Spring 컨텍스트 + Quartz RAM)
- 확장: `inspect-batch`(101~111), `check-test-code`(137~142), `plan-tests`(143), `common_lib`(144·148), `prepare-test-env`(107·119·135·145), `derive-test-data`/`scan-test-assets`(146)
