# 스케줄 배치(`@Scheduled` · Quartz) 블랙박스 테스트 지원 설계 (2차)

> 작성일 2026-10-17. 1차 설계 `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`(이하 "1차 spec")의 §1.1 표 ③·④ 행을 구현한다. 1차 브랜치 `worktree-batch-blackbox-support`(HEAD `aba363c`) 위에 쌓는다.
> 범위: **2차 — 인프로세스 스케줄러(`@Scheduled`/`@EnableScheduling`/ShedLock)와 Quartz(JobDetail/Trigger 빈, RAM·JDBC JobStore)**. JobRunr/db-scheduler·메시지 수신 트리거형(3차)은 제외.

## 1. 배경과 목표

### 1.1 1차에서 남긴 것

1차는 "프로세스 1회 실행 + 프로퍼티 오버라이드"로 트리거할 수 있는 Spring Batch Job과 단발 Runner를 지원했다. 스케줄 배치는 다르다.

- **트리거가 시각이다.** `@Scheduled(cron = "0 0 3 * * *")`는 새벽 3시가 돼야 돈다. 테스트는 그 시각을 기다릴 수 없다.
- **프로세스가 장기 실행이다.** 스케줄러 앱은 종료하지 않는다. "exit code"라는 1차의 관측 축이 사라진다.
- **JobParameters가 없다.** 스케줄 메서드는 인자 없이 "DB에 있는 모든 대상 행"을 처리한다. 1차의 `partitioned` 판정(파라미터로 데이터 범위를 한정)이 성립하지 않아 본질적으로 `shared_scan`이다.
- **메타테이블이 없다.** `@Scheduled`는 실행 기록을 남기지 않는다. Quartz는 `QRTZ_FIRED_TRIGGERS`가 있지만 실행 중에만 행이 존재한다.

### 1.2 사용자 결정 (2026-10-17 브레인스토밍)

| 결정 | 선택 | 의미 |
|---|---|---|
| 하드코딩 cron 처리 | **테스트 전용 설정 클래스 주입 허용** | SUT **코드**는 바꾸지 않되, 테스트 실행 시 bbtg가 만든 `@Configuration`을 `spring.main.sources`로 SUT 프로세스에 추가해 스케줄 메서드를 직접 호출할 수 있다. 1차의 "SUT에 테스트 전용 빈 금지" 원칙을 **스케줄 배치에 한해** 완화한다. |
| Quartz 범위 | **외부화 cron 오버라이드 + JDBC JobStore 트리거 조정** | 주입 호출기(`Scheduler.triggerJob`)에 더해, 주입이 불가능한 jar 레이아웃에서도 `QRTZ_TRIGGERS.NEXT_FIRE_TIME` 조정으로 발화시킬 수 있어야 한다. |
| 병렬 격리 | **테스트별 DB 스키마** | 테스트가 자기 스키마를 만들고 `SPRING_DATASOURCE_URL`을 그 스키마로 오버라이드한다. shared_scan이어도 진짜 병렬 실행. |
| 접근 | **C 하이브리드** | 외부화된 cron/fixedDelay는 **프로퍼티 오버라이드 + 장기 실행 컨테이너**(참 블랙박스 경로)로, 하드코딩은 **주입 호출기**로 트리거한다. 두 경로를 모두 유지한다. |
| 브랜치 | 1차 위에 쌓기 | worktree `batch-scheduled-support`, 브랜치 `worktree-batch-scheduled-support`. |

### 1.3 목표

- `@Scheduled` 메서드와 Quartz Job을 **진입점**으로 탐지하고(`inspect-batch --list`에 등재), 트리거 방법(`externalized`/`hardcoded`/`quartz_ram`/`quartz_jdbc`)과 병렬 안전 판정을 `batch-map`에 기록한다.
- 두 트리거 경로를 모두 지원한다. ① **프로퍼티 경로**: 외부화된 스케줄 값을 "테스트 시작 N초 뒤 1회 발화"로 덮어쓰고 장기 실행 컨테이너를 띄워 발화를 관측한 뒤 종료한다. ② **주입 경로**: 오버라이드 설정으로 실 스케줄러를 무력화하고 대상 메서드(또는 Quartz Job)를 정확히 1회 호출한 뒤 프로세스를 종료한다.
- 테스트별 DB 스키마 격리로 shared_scan 스케줄 작업을 병렬 실행한다.
- 1차와 같은 품질 게이트(check-test-code 프로파일, 커버리지, 뮤테이션, E2E, 요구사항 매트릭스 100%)를 통과한다.

### 1.4 비목표

- JobRunr/db-scheduler/`@KafkaListener`류(3차).
- cron 표현식 자체의 정확성(새벽 3시에 도는지)은 테스트 대상이 아니다. 트리거 시각은 bbtg가 통제한다.
- Quartz 클러스터 모드의 misfire 정책·노드 간 경합 검증.
- `@Scheduled`가 **메시지 발행**만 하고 DB를 건드리지 않는 작업의 관측(3차 브로커 관측과 함께).

## 2. 트리거 모델

### 2.1 트리거 종류와 선택 규칙

`inspect-batch`가 진입점별로 `trigger.kind`를 판정하고, `generate-scheduled-tests` 지시서가 그에 따라 테스트 패턴을 고른다.

| `trigger.kind` | 식별 근거 | 트리거 방법 | 실행 모델 |
|---|---|---|---|
| `scheduled.externalized` | `@Scheduled(cron = "${app.x.cron}")`, `fixedDelayString = "${…}"`, `fixedRateString = "${…}"` | 해당 프로퍼티를 **1회 발화 값**으로 오버라이드 (§2.2) | 장기 실행 컨테이너: 기동 → 발화 대기 → 관측 → `docker stop` |
| `scheduled.hardcoded` | `@Scheduled(cron = "0 0 3 * * *")`, `fixedDelay = 60000` 등 리터럴 | **주입 호출기** (§2.3) | 단발 컨테이너: 기동 → 1회 호출 → exit |
| `quartz.ram` | `JobDetail`/`Trigger` 빈 + `spring.quartz.job-store-type` 미설정/`memory` | 주입 호출기 `Scheduler.triggerJob(jobKey)` + `JobListener` 완료 대기 → exit. Trigger 빈의 cron이 외부화돼 있으면 프로퍼티 경로도 가능 | 단발(주입) 또는 장기(프로퍼티) |
| `quartz.jdbc` | `spring.quartz.job-store-type=jdbc` | 주입 호출기(기본). **폴백**: `QRTZ_TRIGGERS.NEXT_FIRE_TIME = now` UPDATE + `spring.quartz.properties.org.quartz.scheduler.idleWaitTime=1000` 오버라이드 (§2.4) | 단발(주입) 또는 장기(JDBC 조정) |

선택 규칙(지시서 B4): **주입 경로가 가능하면 주입 경로를 기본**으로 쓴다(결정적, exit code 복원). 프로퍼티 경로는 (a) `scheduled.externalized`이고 (b) 사용자가 "참 블랙박스" 보존을 요구하거나 주입이 불가능할 때 쓴다. 지시서는 `externalized` 진입점에 대해 **두 경로의 테스트를 각 1개 이상** 생성한다(E2E-S3이 두 경로 모두 green임을 확인). 하드코딩은 주입 경로만 가능하다.

주입이 불가능한 경우: fat jar가 Boot 로더 레이아웃이 아닌 경우(shade/uber jar, 사용자 커스텀 `Main`), 또는 `spring.main.sources`가 `SpringApplicationBuilder`에서 명시적으로 무시되는 경우. `inspect-batch`가 `MANIFEST.MF`의 `Main-Class`(`org.springframework.boot.loader.launch.JarLauncher`/`org.springframework.boot.loader.JarLauncher`)와 `Start-Class`를 보고 `injection.supported`를 기록한다. 지원되지 않으면 하드코딩 진입점은 `unsupported`로 보고하고 외부화 가이드를 낸다.

### 2.2 프로퍼티 경로: 1회 발화 값

Spring cron은 6필드(초 포함)다. 테스트 시작 시 **절대 시각 T = now + `startup_allowance`**(기본 15초, pre-step에서 측정한 기동 시간 ×2로 보정)를 계산해 `"<s> <m> <h> <D> <M> *"`로 만든다. 1분 뒤 같은 초에 다시 맞지 않도록 발화 후 즉시 컨테이너를 멈춘다. 컨테이너 `TZ=UTC`를 강제하고 T도 UTC로 계산한다(`spring.task.scheduling`의 cron zone 기본값은 서버 기본 TZ).

- `fixedDelayString`/`fixedRateString`: `initialDelayString=0`(해당 속성이 외부화돼 있을 때만) + 큰 delay(`PT1H`)로 "기동 직후 1회". `initialDelay`가 리터럴이면 기동 후 그 시간을 기다린다(≤ 30초면 허용, 초과면 `unsupported`).
- 발화 관측: 메타테이블이 없으므로 **업무 DB 상태 변화**를 폴링한다(테스트가 setup한 행이 처리된 상태가 될 때까지, 타임아웃 = `startup_allowance + job_timeout`). 보조로 `ScheduledLauncher.awaitLog(pattern)`을 제공하되 **단언에는 쓰지 않는다**(1차 BB6 유지).
- 종료: `docker stop -t 10 <name>`(SIGTERM → Spring graceful shutdown) 후 `rm`. JaCoCo exec는 JVM 종료 시 덤프되므로 SIGTERM 경로에서도 기록된다(`dumponexit=true` 기본).
- 반복 발화 방지: cron 1회 발화 값은 다음 날 같은 시각까지 다시 맞지 않는다. `fixedRate`는 `PT1H` delay로 테스트 내 재발화 불가.

### 2.3 주입 경로: 오버라이드 설정 클래스

bbtg가 제공하는 Java 소스(`skills/generate-scheduled-tests/templates/override/io/bbtg/override/*.java`, 순수 Spring Framework API만 사용, Boot 로더·Quartz는 선택 의존)를 pre-step에서 SUT의 fat jar에 들어 있는 `BOOT-INF/lib/*.jar`를 classpath로 `javac` 컴파일해 `docker/bbtg-override/override.jar`로 만든다.

실행: compose의 `scheduled` 서비스(§4.5)가 `PropertiesLauncher`로 SUT를 띄운다 — `java -cp /app/app.jar -Dloader.path=/bbtg org.springframework.boot.loader.launch.PropertiesLauncher`(Boot ≥ 3.2; 미만은 `org.springframework.boot.loader.PropertiesLauncher`. `inspect-batch`가 Boot 버전으로 `launcher.class`를 기록). `loader.path`는 `BOOT-INF/lib`를 대체하므로 `/bbtg,BOOT-INF/lib`로 지정한다. 인자: `--spring.main.sources=io.bbtg.override.BbtgOverrideConfig --bbtg.invoke.target=<FQN>#<method> --bbtg.invoke.exit=true`.

`BbtgOverrideConfig`의 책임:

1. **실 스케줄 차단** — `SchedulingConfigurer`(`@Order(LOWEST_PRECEDENCE)`, 마지막에 적용)로 `ScheduledTaskRegistrar.setScheduler(noopTaskScheduler)`. no-op `TaskScheduler`는 모든 `schedule*`를 받아 **실행하지 않는** `ScheduledFuture`를 돌려준다. 빈 이름 충돌을 피하기 위해 `TaskScheduler` **빈을 등록하지 않는다**(SUT가 자체 `TaskScheduler`를 가질 수 있음 — 타입 조회가 비고유해지는 것을 막는다).
2. **1회 호출** — `SmartInitializingSingleton.afterSingletonsInstantiated()`에서 별도 스레드로 대상 빈을 **타입(FQN) → 프록시 포함 `getBean`** 으로 얻어 메서드를 리플렉션 호출한다. 프록시를 거치므로 ShedLock `@SchedulerLock`·`@Transactional`·`@Async`가 그대로 적용된다. `bbtg.invoke.delay-ms`(기본 0) 뒤에 호출한다.
3. **결과 보고와 종료** — 성공 시 stdout에 `BBTG_INVOKE target=<…> result=OK durationMs=<n>`, 예외 시 `result=ERROR exception=<FQN> message=<1줄>`을 찍고, `bbtg.invoke.exit=true`면 `SpringApplication.exit(ctx, () -> code)`로 **exit 0(OK)/1(ERROR)** 종료. `exit=false`면 프로세스를 유지한다(수동 진단용).
4. **Quartz** — `bbtg.quartz.trigger=<group>.<name>`이 주어지면 `Scheduler` 빈을 얻어 `JobListener`를 등록하고 `triggerJob(jobKey)` 후 `jobWasExecuted`를 기다린다(타임아웃 `bbtg.quartz.timeout-ms`, 기본 60000). `JobExecutionException` 유무로 OK/ERROR. 호출 전 `scheduler.pauseAll()` 대신 **`org.quartz.scheduler.idleWaitTime`를 크게**(`spring.quartz.properties.org.quartz.scheduler.idleWaitTime=3600000`) 오버라이드해 실 트리거 발화를 억제한다 — `triggerJob`은 즉시 실행용 트리거를 추가하므로 idleWaitTime와 무관하게 돈다. `pauseAll()`은 `triggerJob`도 막으므로 쓰지 않는다.
5. **ShedLock** — 별도 처리 없음. 프록시 경로 호출이므로 `@SchedulerLock`의 `lockAtMostFor`/`lockAtLeastFor`가 그대로 동작한다. 테스트가 `shedlock` 테이블에 선점 행을 넣으면 호출은 **skip**되고 `BBTG_INVOKE … result=OK skipped=true`(ShedLock은 skip 시 예외를 내지 않으므로 호출기가 `LockAssert`를 쓰지 않고, 호출 전후 `shedlock.locked_at` 변화와 업무 DB로 테스트가 판별한다).

주입 경로의 한계(문서화): bbtg 빈 2개(`BbtgOverrideConfig`, 호출기)가 SUT 컨텍스트에 들어간다. 업무 빈·설정·프로파일은 그대로다. 1차의 "완전 블랙박스"보다 한 단계 약한 "그레이박스"이며, README와 지시서에 명시한다.

### 2.4 Quartz JDBC 트리거 조정 (폴백, Should)

주입이 불가능할 때: 테스트가 `UPDATE QRTZ_TRIGGERS SET NEXT_FIRE_TIME = <now ms>, TRIGGER_STATE = 'WAITING' WHERE TRIGGER_NAME = ? AND TRIGGER_GROUP = ?`를 자기 스키마에서 실행하고, 컨테이너를 `--spring.quartz.properties.org.quartz.scheduler.idleWaitTime=1000 --spring.quartz.properties.org.quartz.jobStore.misfireThreshold=60000`으로 띄운다. Quartz는 1초 안에 DB를 다시 읽어 발화한다. 관측은 `QRTZ_FIRED_TRIGGERS` 행 생성 → 소멸(실행 완료)과 업무 DB다. 테이블 프리픽스(`org.quartz.jobStore.tablePrefix`)를 `inspect-batch`가 읽어 기록한다.

## 3. 아키텍처

### 3.1 EntryPoint 확장

`common_lib/entry_point.py`의 `kind`에 `scheduled_method`, `quartz_job`을 추가한다.

```json
{
  "kind": "scheduled_method",
  "name": "com.example.settle.schedule.SettleScheduler#settleDaily",
  "source_file": "src/main/java/com/example/settle/schedule/SettleScheduler.java",
  "trigger": {"kind": "scheduled.hardcoded", "attribute": "cron", "value": "0 0 3 * * *", "property": null, "zone": null},
  "start_method": {"class": "com.example.settle.schedule.SettleScheduler", "method": "settleDaily", "signature": "void settleDaily()"},
  "shedlock": {"name": "settleDaily", "lock_at_most_for": "PT10M", "lock_at_least_for": "PT0S"},
  "injection": {"supported": true, "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher", "boot_version": "3.2.5"},
  "parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "ORDERS", "access": "read_write"}], "reasons": ["JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan"]},
  "isolation": {"mode": "db_per_test", "schema_template": "settledb_${TID}", "ddl": ["db/init-schema.sql", "docker/init-db/02-shedlock.sql"]},
  "file_stem": "settle-scheduler-settle-daily",
  "pascal_name": "SettleSchedulerSettleDaily"
}
```

`quartz_job`은 `trigger.kind`가 `quartz.ram`/`quartz.jdbc`, `quartz: {job_key: "settle.nightly", job_class: "…NightlyJob", trigger_key: "settle.nightlyTrigger", cron: "…", cron_property: "app.quartz.cron" | null, table_prefix: "QRTZ_"}`를 가진다. `start_method`는 `Job.execute(JobExecutionContext)` 또는 `QuartzJobBean.executeInternal`.

`file_stem`은 `{class-kebab}-{method-kebab}`, `pascal_name`은 `{Class}{Method}`; Quartz는 `{job-group}-{job-name}`/`{JobGroup}{JobName}`. 1차의 `load_batch_map()`은 kind를 보고 분기하므로 변경 없이 읽는다(기존 소비자는 `kind not in ("batch_job","runner")`를 건너뛴다 — 1차 코드 중 kind를 열거하는 곳은 `plan-tests`·`dependency-map`·`check-test-code`로, 2차에서 각자 분기를 추가한다).

### 3.2 신설·확장 컴포넌트

| 컴포넌트 | 변경 | 책임 |
|---|---|---|
| `inspect-batch` | **확장** (`detect_sched.py`, `safety.py` 재사용) | `@EnableScheduling`/`@Scheduled`/`@SchedulerLock`/Quartz 빈 탐지, `trigger.kind`·`injection`·`isolation` 판정, `--list`에 등재, `--scheduled <FQN#method>`/`--quartz <group.name>` |
| `run-scheduled-job` | **신설** (`run-batch-job`의 compose·JaCoCo·누수 로직을 `common_lib/coverage_tools` 경유로 재사용) | pre-step 보조(`--build-override`: override.jar 컴파일, `--probe-startup`: 기동 시간 측정), 테스트 실행 루프, 스키마 격리 전제 검사(DB 사용자의 `CREATE` 권한), 누수 검사(컨테이너 **및** `<db>_T*` 잔존 스키마) |
| `generate-scheduled-tests` | **신설** | 지시서 SKILL.md + 템플릿 `ScheduledLauncher.java`(장기 실행: start/awaitDb/stop), `InvokeLauncher.java`(주입 경로: 1차 `BatchLauncher` 상속, `scheduled` 서비스 + 오버라이드 인자), `TestSchema.java`(스키마 생성/DDL 적용/URL/DROP), `QuartzMeta.java`(`QRTZ_FIRED_TRIGGERS` 폴링, JDBC 트리거 조정), `override/` Java 소스 |
| `check-test-code` | **확장** `--profile scheduled` | 규칙 SB1~SB6 (§4.4) |
| `plan-tests` | **확장** `--entry-kind scheduled` | 케이스 축: happyPath(1회 발화), noTarget(처리 대상 0행), lockHeld(ShedLock 선점 → skip), errorPath(외부 의존 실패), quartz: happyPath/triggerMisfire 미포함(비목표) |
| `dependency-map` | **확장** | `scheduled_method`/`quartz_job`의 시작 메서드부터 호출 트리 — 1차 Runner 경로와 동일 처리 |
| `prepare-test-env` | **확장** | `scheduling.enabled`, `quartz.job_store_type`, `quartz.table_prefix`, `shedlock.present`, `isolation.db_per_test.supported`(DB 종류별 CREATE 구문) |
| `derive-test-data`, `scan-test-assets` | **확장** | `--entry` 매칭에 `#method`·`group.name` 형식 추가 |
| `commands/create.md`·`run.md` | **확장** | 라우팅: `inspect-batch --list`가 scheduled/quartz를 등재하면 `generate-scheduled-tests`; 클래스명 `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` → `run-scheduled-job` |

### 3.3 관측 모델 (1차 §3.3 O1~O6 대응)

| | 프로퍼티 경로 | 주입 경로 |
|---|---|---|
| 실행 완료 신호 | 업무 DB 상태 폴링(`TestSchema.awaitRows(sql, expected, timeout)`) | 프로세스 exit + `BBTG_INVOKE` 1줄 |
| 성공/실패 | DB 상태 + (Quartz) `QRTZ_FIRED_TRIGGERS` 소멸 | exit 0/1 (+ DB 상태 필수) |
| 실행 횟수 | DB에 1회 처리 흔적(예: 처리 행의 `processed_at` 단일 값) | 정의상 1회 |
| ShedLock skip | `shedlock.locked_at` 불변 + 업무 DB 불변 | 동일 + `skipped=true` |
| 로그 | 진단 전용(`stdout_tail`) | 동일 |
| 타임아웃 | `ScheduledLauncher.awaitDb` 타임아웃 → `docker rm -f` → `AssertionError("스케줄 미발화: …")` | 1차 `BatchLauncher` 타임아웃 경로 동일 |

## 4. 컴포넌트 계약

### 4.1 `inspect-batch` 확장

- `--list`: 기존 Job/Runner에 더해 `scheduled_method`·`quartz_job` 행. 열: kind, name, trigger.kind, injection.supported, verdict.
- `--scheduled <FQN#method>` / `--quartz <group.name>` [`--parallel-override …`] [`--isolation db-per-test|lock`]: 진입점 1개 분석 → `.bbtg/artifacts/batch-map/<file_stem>.json` + `index.json` 갱신.
- 탐지 규칙
  - `@EnableScheduling`이 어디에도 없으면 `@Scheduled`를 **경고와 함께** 등재(`warnings: ["@EnableScheduling 미발견 — 운영에서 실행되지 않을 수 있음"]`).
  - `@Scheduled` 속성 파싱: `cron`, `fixedDelay`/`fixedDelayString`, `fixedRate`/`fixedRateString`, `initialDelay*`, `zone`. 값이 `${…}` 플레이스홀더면 `externalized`(`property` = 키, 기본값 `${key:default}` 분리), 아니면 `hardcoded`. 상수 참조(`CRON_DAILY`)는 같은 클래스의 `static final String` 리터럴로 1단계 해석, 못 하면 `hardcoded`(값 `unknown`).
  - `@Schedules`(복수)·`@Scheduled` 반복은 메서드당 진입점 1개, `trigger.alternatives[]`에 나머지 기록.
  - ShedLock: `@SchedulerLock(name, lockAtMostFor, lockAtLeastFor)` + `@EnableSchedulerLock` + `LockProvider` 빈 타입(`JdbcTemplateLockProvider`면 `shedlock` 테이블 DDL 필요로 표시).
  - Quartz: `JobDetail` 빈(`JobBuilder.newJob(X.class).withIdentity(name, group)`), `Trigger` 빈(`TriggerBuilder…forJob(detail).withSchedule(CronScheduleBuilder.cronSchedule(expr))`), `expr`의 외부화 여부, `spring.quartz.job-store-type`·`spring.quartz.properties.org.quartz.jobStore.tablePrefix`(application.yml/properties). Job 클래스의 `execute`/`executeInternal` 본문이 시작 메서드.
  - `injection.supported`: 빌드 파일에 `spring-boot-maven-plugin` repackage 또는 Gradle `bootJar`가 있으면 true, `maven-shade-plugin`/`shadowJar`만 있으면 false, 둘 다면 false + 경고. Boot 버전 → `launcher_class`.
  - 병렬 안전: 시작 메서드 본문 → 1차 `_source_tables`/mapper 추적으로 테이블 수집, verdict는 **항상 `shared_scan`**(JobParameters 없음). 테이블 0개면 `unknown`. `isolation.mode`는 기본 `db_per_test`; `--isolation lock`이면 1차 락 모델.
- `--list`는 `.bbtg/artifacts/batch-map/index.json`에 `kinds` 집계를 쓰며, 라우팅은 캐시를 쓰지 않는다(1차 규칙 유지).

### 4.2 `run-scheduled-job`

```
python3 $CLAUDE_PLUGIN_ROOT/skills/run-scheduled-job/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <p> \
  --test-classes <A,B> --base-package com.example \
  --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password … \
  --db-admin-user root --db-admin-password … \
  [--wiremock-url …] [--batch-parallelism N] [--run-id X] [--no-coverage] [--include-tags diagnostic]
  [--build-override] [--probe-startup] [--startup-allowance SEC] [--skip-package] [--test-timeout SEC]
```

- `--build-override`: `docker/bbtg-override/` 아래에 템플릿 Java 소스를 복사·컴파일한다. classpath는 `target/*.jar`(또는 `build/libs/*.jar`)를 임시로 풀어 얻은 `BOOT-INF/lib/*.jar`. 산출 `override.jar`. javac는 호스트 JDK 17 이상 필요(1차와 동일 전제). Quartz 클래스가 classpath에 없으면 Quartz 지원 클래스는 컴파일에서 제외한다(소스 분리: `BbtgOverrideConfig`, `InvokeRunner`, `QuartzTriggerRunner`(선택)).
- `--probe-startup`: `scheduled` 서비스를 `--bbtg.invoke.target=none --bbtg.invoke.exit=true`로 1회 띄워 기동~exit 시간을 측정하고 `.bbtg/artifacts/test-env/scheduled-startup.json`에 기록. 생성 테스트의 `startup_allowance` 기본값 = 측정값 × 2 (최소 10초, 최대 60초).
- 테스트 실행: 1차 `run-batch-job`과 같은 루프(compose up → package → build → 테스트 → exec 머지 → 리포트 → 누수 검사). 추가 sys props: `test.db.admin.url/user/password`(스키마 생성용), `test.scheduled.startup-allowance`, `test.scheduled.service=scheduled`, `test.scheduled.launcher-class`.
- 누수 검사: 컨테이너(label `bbtg.run=<RUN_ID>`) **+** 스키마 `SHOW DATABASES LIKE '<db>\_T%'`(PostgreSQL: `pg_namespace`) 잔존 0. 잔존 시 exit 4와 목록 출력(삭제는 하지 않는다 — 테스트 teardown 결함을 드러내는 것이 목적).
- `--launch -- <args>`: `scheduled` 서비스 1회 실행(수동 진단). exit code 전파.
- exit code: 1차와 동일(0/1/3/4).

### 4.3 템플릿 (`generate-scheduled-tests/templates/`)

- `TestSchema.java` — `static TestSchema create(String tid)`: admin 커넥션으로 `CREATE DATABASE <base>_<tid>`(PostgreSQL `CREATE SCHEMA`), DDL 파일 목록(`test.schema.ddl` sys prop, 세미콜론 분리 실행, `DELIMITER` 미지원 → 문서화) 적용, `jdbcUrl()`(기존 URL의 DB명/`currentSchema` 치환), `Db` 헬퍼 연결, `drop()`(teardown, `@AfterEach`·타임아웃 경로 모두). 이름 길이: MySQL 64자 제한 — `<base>`는 40자 이내로 잘라 `_T…` 붙임.
- `ScheduledLauncher.java` — 프로퍼티 경로. `start(tid, List<String> args, Duration startupAllowance)`: `docker compose run -d --name … --label … -e TZ=UTC -e JAVA_TOOL_OPTIONS=… scheduled <args>`; `oneShotCron(Instant fireAt)`: 6필드 UTC cron 문자열; `awaitDb(Db, sql, expectedCount, Duration)`: 폴링; `stop()`: `docker stop -t 10` → `docker rm -f` → run record(`state=STOPPED|TIMEOUT`); try-with-resources(`AutoCloseable`) 강제. 타임아웃 시 `AssertionError("스케줄 미발화: …")`.
- `InvokeLauncher.java` — 주입 경로. 1차 `BatchLauncher`를 복사·확장(서비스명 `scheduled`, 인자 앞에 `--spring.main.sources=… --bbtg.invoke.target=… --bbtg.invoke.exit=true` 부착, `BBTG_INVOKE` 라인 파싱 → `Result.invoke()`(`ok/error/skipped/exceptionFqn/durationMs`)). `nextTid()`는 1차 `BatchLauncher`와 **같은 JVM 전역 카운터를 공유**해야 하므로 `BatchLauncher.nextTid()`를 호출한다(두 템플릿이 함께 생성됨).
- `QuartzMeta.java` — `firedTriggers(Db, prefix)`, `awaitJobCompleted(Db, prefix, triggerKey, Duration)`(FIRED_TRIGGERS 생성 후 소멸), `nudgeTrigger(Db, prefix, triggerKey)`(§2.4 UPDATE).
- `override/io/bbtg/override/BbtgOverrideConfig.java`, `NoopTaskScheduler.java`, `InvokeRunner.java`, `QuartzTriggerRunner.java` — §2.3.

### 4.4 `check-test-code --profile scheduled` 규칙

| 규칙 | 내용 | 위반 시 |
|---|---|---|
| SB1 | 인프로세스 실행 금지: `@SpringBootTest`, `SpringApplication.run`, `@EnableScheduling` import, 직접 `new <SchedulerClass>()` | violation |
| SB2 | 관측 단언 필수: `InvokeLauncher` 결과의 `exitCode()`/`invoke().ok()`만 단언하고 `Db.`/`TestSchema` 조회 결과를 assert 인자로 쓰지 않으면 위반(1차 BB2 규칙 재사용, 마스킹 본문 기준) | violation |
| SB3 | 타임아웃 리터럴: `InvokeLauncher.launch(..., Duration.ofX(N))`, `ScheduledLauncher.start(..., Duration.ofX(N))`·`awaitDb(..., Duration.ofX(N))` 모두 리터럴, 각 ≤ 10분, 모든 호출 검사 | violation |
| SB4 | 격리: 클래스가 `TestSchema.create(tid)`를 쓰고 `@AfterEach`/`finally`/try-with-resources에서 `drop()`을 호출해야 함(`isolation.mode=db_per_test`일 때). `lock` 모드면 1차 BB4(테이블 READ_WRITE + `batch:global` READ) | violation |
| SB5 | 장기 실행 컨테이너는 반드시 try-with-resources 또는 `finally { launcher.stop(); }` 안에서 사용 | violation |
| SB6 | 로그 단언 금지(1차 BB6과 동일), `awaitLog`를 assert 인자로 쓰면 위반 | violation |
| SB7 | `batch:global` READ 선언(1차 전역 락 규칙과 호환 — 스키마 격리라도 1차 배치 테스트와 같은 스위트에서 돌 수 있으므로 READ는 유지) | violation |

### 4.5 compose 레시피 추가 (`scheduled` 서비스)

```yaml
  scheduled:
    build: { context: .., dockerfile: docker/Dockerfile }
    profiles: [scheduled]
    depends_on: { db: { condition: service_healthy } }
    environment:
      TZ: UTC
      SPRING_DATASOURCE_URL: jdbc:mysql://db:3306/settledb      # 테스트가 --spring.datasource.url 로 스키마별 URL 로 덮어쓴다
      SPRING_DATASOURCE_USERNAME: settle_user
      SPRING_DATASOURCE_PASSWORD: settle_pass
      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}
    volumes:
      - ./jacoco-agent:/jacoco
      - ./jacoco-output:/jacoco-output
      - ./bbtg-override:/bbtg:ro
    entrypoint: ["java", "-cp", "/app/app.jar", "-Dloader.path=/bbtg,BOOT-INF/lib", "org.springframework.boot.loader.launch.PropertiesLauncher"]
```

프로퍼티 경로 테스트도 같은 서비스를 쓴다(오버라이드 인자를 주지 않으면 `BbtgOverrideConfig`는 로드되지 않는다 — `spring.main.sources`가 없으면 `/bbtg`의 클래스는 classpath에만 있고 컨텍스트에 들어가지 않는다). `run-scheduled-job`의 precheck는 `docker compose config --format json`으로 `services.scheduled.profiles`에 `scheduled`, `entrypoint`에 `PropertiesLauncher`, `/bbtg` 볼륨, `TZ=UTC`를 확인한다.

DB 사용자 권한: `settle_user`에게 `GRANT CREATE, DROP ON *.*`가 없으면 테스트는 `test.db.admin.*`(root)로 스키마를 만들고 DDL을 적용한다. 앱 컨테이너는 `settle_user`로 그 스키마에 접속해야 하므로 `GRANT ALL ON \`settledb_%\`.* TO settle_user`를 `init-db/00-grant.sql`에 둔다(pre-step).

### 4.6 `plan-tests --entry-kind scheduled` 케이스

| 케이스 | 전제 | 기대 |
|---|---|---|
| `happyPath_<method>` | 처리 대상 n행 setup | 처리 결과 행/상태, 1회 처리 흔적 |
| `noTarget_<method>` | 대상 0행 | 변경 0, 정상 종료(OK) |
| `lockHeld_<method>_skipped` (ShedLock 있을 때) | `shedlock`에 `lock_until = now + 10m` 선점 행 | 업무 DB 불변, `locked_at` 불변 |
| `errorPath_<method>_<external>` (외부 호출 있을 때) | WireMock 5xx | 주입 경로 exit 1 + `exception` FQN, DB 롤백 여부는 코드에 따라(계획 `note`) |
| `externalized_<method>_propertyPath` (externalized 진입점) | `oneShotCron` 오버라이드 | `awaitDb` 통과, 1회 처리 |
| `quartzHappyPath_<job>` | 대상 n행 | `QRTZ_FIRED_TRIGGERS` 소멸 + DB |
| `quartzJdbcNudge_<job>` (quartz.jdbc) | `nudgeTrigger` | 동일 (Should) |

### 4.7 라우팅 결정표 보강 (`commands/create.md`)

- `@RestController`/`@Controller`가 있으면 → `generate-tests`
- 없으면 **항상** `inspect-batch --list` 먼저 실행
- 등재 kind가 `batch_job`/`runner`만 → `generate-batch-tests`; `scheduled_method`/`quartz_job`만 → `generate-scheduled-tests`; **둘 다** 있으면 두 지시서를 순서대로(배치 → 스케줄) 수행하되 pre-step(compose·DDL·override.jar)은 한 번만
- 어느 쪽도 아니거나 Controller와 배치가 공존하면 → 사용자에게 확인

`commands/run.md`: `*BatchBlackBoxTest`/`*RunBlackBoxTest` → `run-batch-job`; `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` → `run-scheduled-job`; 혼합 선택이면 두 실행기를 순서대로 돌리고 exec를 함께 머지(`--server-dir` 공유).

## 5. 병렬 격리: 테스트별 DB 스키마

### 5.1 흐름

1. `tid = BatchLauncher.nextTid()`.
2. `TestSchema s = TestSchema.create(tid)` — admin 커넥션으로 `CREATE DATABASE settledb_<tid>`; `test.schema.ddl`에 나열된 DDL(`00-init-schema.sql`, `02-shedlock.sql`, `03-quartz-mysql.sql`(JDBC store일 때)) 적용. 소요 ≈ 수백 ms(MySQL 8, 테이블 10개 기준; E2E-S6에서 실측 기록).
3. setup SQL은 `s.db()`로 실행(플레이스홀더 `${TID}` 유지 — 같은 스키마 안이지만 데이터 식별에 쓸 수 있다).
4. 컨테이너 인자에 `--spring.datasource.url=jdbc:mysql://db:3306/settledb_<tid>` 추가(앱 내부 호스트명 `db`). Quartz JDBC store·ShedLock도 같은 DataSource를 쓰므로 함께 격리된다.
5. 단언은 `s.db()`.
6. `s.drop()` — `DROP DATABASE`. `@AfterEach`에서 호출하고, 런처 타임아웃 경로에서도 호출된다(try/finally).

### 5.2 락

스키마가 분리되므로 테이블 락은 불필요하다. `@ResourceLock("batch:global", READ)`만 선언한다(SB7). 1차 배치 테스트(테이블 락 + `batch:global` READ)와 한 스위트에서 돌 때도 충돌하지 않는다 — 1차 테스트는 기본 스키마, 2차는 자기 스키마.

`--isolation lock` opt-out(스키마 생성 권한이 없는 환경): verdict `shared_scan` → 테이블 READ_WRITE + `batch:global` READ, `TestSchema` 미사용, SB4가 `lock` 모드 규칙으로 검사.

### 5.3 DB 매트릭스

| DB | 스키마 생성 | URL 치환 | DDL 위치 |
|---|---|---|---|
| MySQL 8 / MariaDB | `CREATE DATABASE \`<name>\`` | 경로의 DB명 | Quartz: `org/quartz/impl/jdbcjobstore/tables_mysql_innodb.sql`(quartz jar) |
| PostgreSQL | `CREATE SCHEMA "<name>"` | `?currentSchema=<name>` | `tables_postgres.sql` |

E2E는 MySQL만 실행하고, 나머지는 `prepare-test-env`의 구문 생성 selftest로 검증한다(1차와 동일 원칙).

### 5.4 1차 Job에 대한 opt-in (Could)

`inspect-batch --job X --isolation db-per-test`로 1차 shared_scan Job도 스키마 격리를 선택할 수 있다. 메타테이블(`BATCH_*`)도 스키마에 함께 만들어야 하므로 DDL 목록에 `01-spring-batch-schema.sql`을 포함한다. 이번 릴리스에서는 설계만 두고 구현은 Could(REQ 🔵)로 둔다.

## 6. 데이터 흐름 (지시서 B0~B6)

1. **Pre-Step**: `prepare-test-env` → compose에 `scheduled` 서비스 추가, `init-db/00-grant.sql`, `02-shedlock.sql`, (JDBC store) `03-quartz-<db>.sql`(`unzip -p <quartz jar> org/quartz/impl/jdbcjobstore/tables_<db>.sql`), `run-scheduled-job --build-override --probe-startup`.
2. **B0** `inspect-batch --scheduled …`/`--quartz …`(진입점별), `--list`.
3. **B0.5~B3** 1차와 동일(scan-test-assets, inspect-stack, plan-tests `--entry-kind scheduled`, dependency-map, find-external-calls → `inspect-batch --external-calls`, derive-test-data).
4. **B4** 코드 생성: 템플릿 5종 복사(`${PACKAGE}` 치환), 클래스 `{Pascal}ScheduledBlackBoxTest`/`{Pascal}QuartzBlackBoxTest`, 메서드별 `TestSchema` 생성/삭제, 트리거 경로별 런처, SQL `sql/{file_stem}-{setup,teardown}.sql`(teardown은 `DROP`이 대신하므로 선택), WireMock `wiremock/{file_stem}-…json`(`/t/${TID}/`).
5. **B5** `check-test-code --profile scheduled --batch-map …`.
6. **B6** `run-scheduled-job …` → `assess-coverage` → `assess-mutation`(`--restart-cmd "docker compose … build scheduled"`, `--test-cmd "… run-scheduled-job … --no-coverage"`).

## 7. 테스트 코드 패턴 (발췌)

```java
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleSchedulerSettleDailyScheduledBlackBoxTest {

    @Test
    void happyPath_settleDaily_injected() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {                       // CREATE DATABASE settledb_<tid> + DDL
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid,
                    "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()),
                    Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
        }
    }

    @Test
    void externalized_settleDaily_propertyPath() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             ScheduledLauncher app = ScheduledLauncher.start(tid,
                     List.of("--spring.datasource.url=" + s.containerJdbcUrl(),
                             "--app.settle.cron=" + ScheduledLauncher.oneShotCron(Instant.now().plusSeconds(15))),
                     Duration.ofSeconds(30))) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'", 3, Duration.ofSeconds(60));
            assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));   // 1회 처리 흔적
        }                                                                                          // stop() → docker stop/rm
    }

    @Test
    void lockHeld_settleDaily_skipped() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().execute("INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('settleDaily', NOW(3) + INTERVAL 10 MINUTE, NOW(3), 'other-node')");
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", Map.of("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                    List.of("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok());
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));   // 잠겨서 처리 안 됨
        }
    }
}
```

## 8. 에러 처리

| 상황 | 동작 |
|---|---|
| 스키마 생성 권한 없음 | `TestSchema.create` → `AssertionError("스키마 생성 실패: … — --isolation lock 또는 test.db.admin.* 설정")`; `run-scheduled-job` precheck가 `CREATE DATABASE bbtg_precheck_<run>` 시도 후 DROP으로 미리 검사(exit 3) |
| override.jar 미빌드/오류 | `run-scheduled-job` precheck: `/bbtg/override.jar` 존재 확인, 없으면 exit 3 + `--build-override` 안내 |
| `spring.main.sources` 무시(커스텀 Main) | `BBTG_INVOKE` 라인 없이 프로세스가 계속 떠 있음 → `InvokeLauncher` 타임아웃 → `AssertionError("호출기 미기동: …(injection.supported 확인)")` |
| 프로퍼티 경로 미발화 | `awaitDb` 타임아웃 → stop → `AssertionError("스케줄 미발화: cron=<…> allowance=<…>s — startup_allowance 를 늘리거나 주입 경로를 사용")` |
| 호출 중 예외 | exit 1 + `result=ERROR exception=…`; 테스트는 `invoke().error()`와 DB로 단언(exit code 단독 단언 금지 SB2) |
| 컨테이너 잔존/스키마 잔존 | `run-scheduled-job` exit 4, 목록 출력, 삭제하지 않음 |
| Quartz `triggerJob` 후 `jobWasExecuted` 미도달 | `bbtg.quartz.timeout-ms` 초과 → `result=ERROR exception=TimeoutException` exit 1 |
| 두 `TaskScheduler` 빈 충돌 | 오버라이드는 빈을 등록하지 않고 `SchedulingConfigurer`만 쓰므로 발생하지 않음(설계 제약으로 기록) |

## 9. 테스트 전략

### 9.1 fixture `tests/springboot-scheduled`

Spring Boot 3.2.5, MyBatis, MySQL, `spring-boot-starter-quartz`, ShedLock(`shedlock-spring` + `shedlock-provider-jdbc-template`).

| 진입점 | 형태 | 역할 |
|---|---|---|
| `SettleScheduler#settleDaily` | `@Scheduled(cron = "${app.settle.cron}")` + `@SchedulerLock("settleDaily")` | externalized + ShedLock — 두 경로 모두, lockHeld 케이스 |
| `CleanupScheduler#purgeExpired` | `@Scheduled(cron = "0 0 3 * * *")` 하드코딩 | hardcoded → 주입 경로만; 외부화 가이드 출력 |
| `RateRefresher#refresh` | `@Scheduled(fixedDelayString = "${app.rate.delay}", initialDelayString = "${app.rate.initial}")` + WireMock 환율 호출 | fixedDelay 외부화 + errorPath(5xx) |
| `NightlyReportJob` | `QuartzJobBean`, `JobDetail`+`CronTrigger` 빈, cron 외부화 `${app.quartz.cron}`, `job-store-type=jdbc`(`QRTZ_` 프리픽스) | quartz.jdbc — 주입 `triggerJob` + JDBC nudge 폴백 |
| `HealthPingJob` | `Job` 구현, RAM store, cron 하드코딩 | quartz.ram — 주입 경로 |

업무 테이블: ORDERS/SETTLEMENT/RATE_CACHE/REPORT + `shedlock` + `QRTZ_*`. `@EnableScheduling`·`@EnableSchedulerLock(defaultLockAtMostFor = "PT10M")`.

### 9.2 하네스·selftest

- `tests/run_tests.py` 배치 fixture 케이스 10건 추가(inspect-batch scheduled/quartz 5 진입점 + list, prepare-test-env, plan-tests scheduled, check-test-code scheduled valid/invalid) → **50케이스**(23 + 17 + 10).
- selftest 신설 2종(`run-scheduled-job`, `generate-scheduled-tests`의 override 컴파일 프로브 — H2 + 최소 Spring 컨텍스트로 `BbtgOverrideConfig`가 no-op 스케줄러를 적용하고 대상 메서드를 1회 호출하는지) → **17스위트**. `inspect-batch`/`check-test-code`/`plan-tests` selftest 확장.
- 규칙: 1차 selftest 기대값 불변(15스위트 그대로 green), Python 3.9, tree-sitter 폴백 모드 green(폴백에서 못 하는 판정은 SKIP 표시).

### 9.3 E2E (`tests/e2e/scheduled/run_e2e.py`, Docker)

| 케이스 | 검증 |
|---|---|
| E2E-S1 | 고정 산출물 존재 + `check-test-code --profile scheduled` 전부 exit 0 |
| E2E-S2 | `run-scheduled-job` 전체 green(5 진입점 ≥ 12 테스트), 커버리지 ≥ 70% PASS, 0건 실행 → exit 1 |
| E2E-S3 | externalized 진입점의 프로퍼티 경로·주입 경로 테스트가 **둘 다** green, 프로퍼티 경로의 `batch-runs` 기록 `state=STOPPED` |
| E2E-S4 | lockHeld: ShedLock 선점 시 업무 DB 불변 |
| E2E-S5 | Quartz RAM `triggerJob` + JDBC `triggerJob` green, JDBC nudge 폴백 green(`QRTZ_FIRED_TRIGGERS` 생성→소멸 관측) |
| E2E-S6 | 스키마 격리 병렬: 병렬도 4로 5회 반복 green, `max_concurrency ≥ 3`, 반복 후 `SHOW DATABASES LIKE 'settledb\_T%'` 0건, 스키마 생성 평균 시간 기록 |
| E2E-S7 | 하드코딩 진입점: 주입 경로 green + `inspect-batch` 출력에 외부화 가이드 |
| E2E-S8 | 타임아웃: `startup_allowance=1s`로 프로퍼티 경로 미발화 → `AssertionError("스케줄 미발화")` + 컨테이너·스키마 잔존 0 (diagnostic 태그) |
| E2E-S9 | SIGINT 중 정리: 컨테이너·스키마 잔존 0, exit ≠ 0 |
| E2E-S10 | 1차 배치 fixture와 2차 fixture의 테스트를 **한 run-id**로 순차 실행해도 exec 머지·누수 검사 정상(라우팅 혼합) |
| E2E-S11 | 정적: README/`plugin.json`(1.3.0)/`ci.yml` 주석(50케이스/17스위트)/라우팅 문구 |
| E2E-S12 | `run_tests.py` 50/50, `run_selftests.py` 17/17, compileall |

REQ-시간 상한: E2E 전체 ≤ 2400초(1차와 동일 잠정치, 첫 측정 후 1회 개정 규칙).

## 10. 문서

README KO/EN: 특징 1줄("`@Scheduled`·Quartz 스케줄 배치 — 주입 호출기 또는 1회 발화 프로퍼티 오버라이드, 테스트별 DB 스키마 격리"), 그레이박스 한계 문단, 구조 트리(`run-scheduled-job/`, `generate-scheduled-tests/` + `templates/override/`), 스킬 표 2행, fixture 표 1행, 라우팅 결정표 갱신, `examples/scheduled/`. `plugin.json` 1.3.0, keywords `scheduled`, `quartz`, `shedlock`. 설계·요구사항 링크.

## 11. 한계 (이번 릴리스)

- 주입 경로는 그레이박스다(bbtg 빈 2개가 SUT 컨텍스트에 추가됨). 업무 빈·설정은 불변.
- `@Scheduled`의 `zone`·`scheduler` 속성 커스터마이즈, `@Async` 스케줄 메서드의 비동기 완료 대기(호출기는 메서드 반환까지만 기다림 — `@Async`면 즉시 반환되므로 DB 폴링으로 보완해야 함; 지시서에 명시).
- `SchedulingConfigurer`를 SUT가 직접 구현해 `setScheduler`를 호출하면 오버라이드가 `@Order` 최후순으로 덮어쓰지만, SUT가 `registrar.addCronTask`로 **프로그램적으로 등록한 작업**은 `@Scheduled`가 아니라 탐지되지 않는다.
- Quartz: `Trigger` 빈이 아닌 **DB에만 존재하는 트리거**(운영 중 등록)는 정적 탐지 불가 — JDBC nudge는 테스트가 트리거 키를 직접 지정하면 동작.
- 스키마 격리는 `CREATE DATABASE/SCHEMA` 권한이 있는 테스트 DB 전제. 없으면 `--isolation lock`.
- 프로퍼티 경로의 `startup_allowance`는 환경 의존(느린 CI에서 미발화 가능) — `--probe-startup` 측정값 ×2를 기본으로 두고 진단 힌트 제공.
- 1차 shared_scan Job의 스키마 격리 opt-in(§5.4)은 설계만(Could).

## 12. 구현 추적표

| # | 항목 | 컴포넌트 | 검증 |
|---|---|---|---|
| 0 | `entry_point.py` kind 2종 + `load_batch_map` 호환 | common_lib | selftest |
| 1 | fixture `springboot-scheduled` + 하네스 10케이스(red) | tests | run_tests |
| 2 | E2E 스켈레톤 S1~S12(red) | tests/e2e/scheduled | — |
| 3 | `inspect-batch` 확장(`detect_sched.py`) | inspect-batch | selftest + 하네스 |
| 4 | `prepare-test-env` 확장 | prepare-test-env | selftest |
| 5 | `plan-tests`/`dependency-map`/`derive-test-data`/`scan-test-assets` 확장 | 각 스킬 | selftest + 하네스 |
| 6 | `check-test-code --profile scheduled` SB1~SB7 | check-test-code | selftest + validate-fixtures |
| 7 | 템플릿 5종 + override 소스 + `run-scheduled-job` | generate-scheduled-tests, run-scheduled-job | selftest(H2 + 최소 컨텍스트, 가짜 docker) |
| 8 | 지시서 SKILL.md + 라우팅 | generate-scheduled-tests, commands | E2E-S11 |
| 9 | 고정 산출물 생성(LLM) + Docker E2E S1~S10 + `examples/scheduled/` | — | E2E |
| 10 | README/plugin 1.3.0/CI + 최종 회귀 + 매트릭스 100% | docs | E2E-S11·S12 |

## 13. 리스크와 대응

| 리스크 | 영향 | 대응 |
|---|---|---|
| `PropertiesLauncher`가 `loader.path`로 `BOOT-INF/lib`를 대체해 SUT 의존성이 빠짐 | 기동 실패 | `loader.path=/bbtg,BOOT-INF/lib` 명시(§2.3), precheck가 entrypoint 문자열 검사, `--probe-startup`이 1회 기동으로 확인 |
| SUT가 Boot 로더가 아닌 레이아웃 | 주입 불가 | `injection.supported=false` → 하드코딩 `unsupported` 보고 + 외부화 가이드; externalized는 프로퍼티 경로로 여전히 지원 |
| no-op 스케줄러가 SUT의 다른 `@Scheduled`(헬스체크 등)도 막음 | 테스트 중 부수 작업 미실행 | 의도된 동작(격리). README에 명시 |
| 스키마 생성이 느린 DB(PostgreSQL 대형 DDL) | 테스트 시간 증가 | E2E-S6에서 MySQL 실측 기록, PostgreSQL은 문서에 추정치 표기, `--isolation lock` 대안 |
| `oneShotCron`의 초 단위 경쟁(기동이 T를 넘김) | 미발화 flaky | allowance = 측정 ×2, 최소 10초; 미발화 메시지에 보정 안내; 주입 경로를 기본 권장 |
| 테스트 중단으로 스키마 잔존 | DB 오염 | 누수 검사가 `<db>_T%` 잔존을 exit 4로 드러냄; `run-scheduled-job --purge-schemas <run-id>`는 **이번 릴리스 제외**(수동 DROP 안내) |
| `BatchLauncher.nextTid()` 공유 전제 | 1차 템플릿 미복사 시 컴파일 오류 | 지시서가 `BatchLauncher.java`도 함께 복사하도록 명시, SB 규칙 밖이지만 E2E-S1 컴파일로 검증 |
