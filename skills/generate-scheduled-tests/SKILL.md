---
name: generate-scheduled-tests
description: "Generate black-box tests for @Scheduled methods, Quartz jobs and start-up resident loops (Runner/init/Ready-listener infinite loops) in Spring Boot apps: detect schedule entry points, trigger them via an injected one-shot invoker or one-shot cron property override, isolate each test in its own DB schema, and verify through business DB state. Use when the target app has @Scheduled/@EnableScheduling/Quartz JobDetail beans and no HTTP controllers or Spring Batch jobs for the requested target."
metadata:
  compatibility: "Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, plain Java, Java 8+ test syntax, Maven/Gradle/Ant/Eclipse"
---

## 사전 확인 (파이프라인 시작 전 필수)

1. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list` 결과 `entry_points`에 `scheduled_method`, `quartz_job`, `executor_task`, `resident_loop`(F6a) 또는 상주형 `cron_main`(F9, 4c) 행이 있어야 한다. 없으면 이 지시서를 쓰지 않는다.
2. 호스트에 Docker, JDK 17(`mvn`/`java`/`javac`, `JAVA_HOME` 또는 PATH), `pip install -r requirements.txt` (tree-sitter, tree-sitter-java) 가 있어야 한다. 없으면 사용자에게 안내한다.
3. `mkdir -p .bbtg/references .bbtg/artifacts`. `.bbtg/references/`의 DDL(`*.sql`)은 `derive-test-data`·setup SQL 작성의 근거다 (→ `generate-tests/SKILL.md` §Reference Documents).
4. 지원 DB: 테스트별 스키마 격리는 MySQL/MariaDB 만이다. PostgreSQL 은 `--isolation lock`(1차 락 모델)으로만 쓴다. 그 외는 "한계" 절을 사용자에게 알린다.

# BBTG — Scheduled Black-Box Test Generation

`@Scheduled` 메서드와 Quartz Job 을 **별도 프로세스(컨테이너)** 에서 1회 발화시키고, 업무 DB 상태로 결과를 단언하는 블랙박스 테스트를 만든다. 순서는 Pre-Step → B0 → B0.5 → B1 → B2 → B3 → B4 → B5 → B6 이며 생략하지 않는다.

## Core Principles

공통 원칙은 **`skills/generate-tests/SKILL.md` §Core Principles(1~10) · §Step 0.5 · §Step 4 유의미성 규칙을 그대로 따른다** (내부 클래스 import 금지, 내부 모킹 금지, 직접 JDBC 검증, 실제 DB, Zero Hallucination, 구체적 assertion). RestAssured 항목은 HTTP 전용이라 적용하지 않는다. 스케줄 고유 원칙은 다음과 같다.

1. **주입 경로가 기본이다 (그레이박스).** 주입 경로는 bbtg 빈 3개(`BbtgOverrideConfig`, BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`)가 SUT 컨텍스트에 들어가는 그레이박스다(호출기 `InvokeRunner`·`QuartzTriggerRunner` 는 빈이 아닌 static 헬퍼). 업무 빈·설정·프로파일은 바뀌지 않는다. 프로퍼티 경로는 SUT 원래 entrypoint 를 그대로 쓰는 참 블랙박스지만, 1회 발화 cron 은 놓치면 복구가 없다. **프로퍼티 경로는 best-effort, 주입 경로가 기본**이다.
2. **exit code·`invoke().ok()` 단독 단언 금지.** 모든 케이스가 업무 DB 상태(`TestSchema`의 `s.db()` 조회 결과)를 단언한다. `invoke().ok()`·`exitCode()`는 보조 단언이다.
3. **타임아웃은 모두 리터럴.** 대상 호출(`InvokeLauncher.launch(`, `ScheduledLauncher.start(`, `.awaitDb(`)의 `Duration.ofX(N)` 은 호출 인자 안에 정수 리터럴로 쓰고 10분을 넘기지 않는다. 상수·식(`60 + 5`)을 쓰지 않는다 (SB3 은 리터럴만 인식한다).
4. **setup 은 런처 앞.** setup SQL·WireMock 스텁 등록은 `ScheduledLauncher.start(`/`InvokeLauncher.launch(` 보다 먼저 끝낸다 (SB5).
5. **격리는 `TestSchema`.** 메서드마다 `tid = BatchLauncher.nextTid()` 와 `try (TestSchema s = TestSchema.create(tid))` 를 쓴다. `drop()` 을 빠뜨리면 `run-scheduled-job` 이 exit 4 로 잔존 스키마를 보고한다.
6. **`@ResourceLock("batch:global", READ)`** 를 모든 클래스에 단다 (SB7). 스키마 격리라도 1차 배치 테스트와 같은 스위트에서 돌 수 있다.
7. **로그 단언 금지.** `awaitLog`·`stdout()`·`stderr()` 를 assert 인자로 쓰지 않는다 (SB6). 진단 보조로만 쓴다.
8. **인프로세스 실행 금지.** `@SpringBootTest`, `SpringApplication.run`, `@EnableScheduling`, 스케줄러 클래스 `new` 를 쓰지 않는다 (SB1).
9. **지원 클래스 템플릿 10종**은 직접 작성하지 말고 테스트 소스 루트(테스트 클래스와 같은 패키지)에 복사한 뒤 첫 줄 `package ${PACKAGE};` 만 실제 패키지로 치환한다. 이미 있으면 재사용한다. `SchemaDb`·`TestSchema` 는 자립형(1차 `Db` 템플릿 내부에 의존하지 않음)이라 프로젝트 고유 `Db` 가 이미 있으면 그 `Db` 를 배치 테스트용으로 재사용해도 되고, 이 둘은 템플릿 그대로 복사한다.

   | 출처 | 파일 |
   |---|---|
   | `skills/generate-batch-tests/templates/` | `BatchLauncher.java`, `BatchMeta.java`, `Db.java` |
   | `skills/common_lib/java_templates/` | `SchemaDb.java`, `TestSchema.java`, `J8.java`, `J8Http.java` — 지원 클래스는 Java 8 소스이고 JDK 9+ API 를 같은 패키지의 헬퍼로 부르므로 `J8.java`·`J8Http.java` 를 **항상** 함께 복사한다(4d, 2행 `// bbtg-support-version: 4d` 표식은 지우지 않는다) |
   | `skills/generate-scheduled-tests/templates/` | `InvokeLauncher.java`, `QuartzMeta.java`, `MiniJson.java`, `CronEval.java` |
   | `skills/generate-scheduled-tests/templates/` (WireMock 이 필요할 때만) | `WireMockStubs.java` |

   `templates/override/` 의 4종(`BbtgOverrideConfig`, `NoopTaskScheduler`, `InvokeRunner`, `QuartzTriggerRunner`, 패키지 `io.bbtg.override`)은 테스트에 복사하지 않는다. Pre-Step 의 `--build-override` 가 컴파일해 `docker/bbtg-override/override.jar` 로 만든다. `WireMockStubs` 는 기존 클래스가 있으면 재사용하고, 없고 WireMock 이 필요하면 위 표의 템플릿을 복사한다(지원 클래스는 10종 + WireMockStubs).

## 대상 모듈 `java_release`에 맞는 문법

생성 테스트와 복사하는 지원 클래스는 **대상 모듈의 Java 수준으로 컴파일**돼야 한다. 코드를 쓰기 전에 `.bbtg/artifacts/test-env/runtime.json`의 `java_release`(멀티 모듈이면 대상 모듈 `modules[*].java_release`, Boot 출력은 `project.java_release`)를 읽는다. 자세한 대응표·`check-test-code` 금지 토큰 표·지원 클래스 복사·테스트 위치·테스트 의존 선언은 공용 문서 [`docs/java-level-compat.md`](../../docs/java-level-compat.md)를 따른다. 요약:

- `java_release` ≤ 16 이면 `record`·`var`·텍스트 블록·switch 화살표·`List.of`/`Map.of`·`isBlank`/`strip`·`java.net.http` 등을 쓰지 않는다. 이 문서의 예시는 Java 8 문법(`J8.listOf`·`J8.mapOf`, `String.format`)으로 쓰여 있다. `J8.java`·`J8Http.java`는 지원 클래스와 항상 함께 복사한다.
- 테스트 파일은 `runtime.json.modules[*].test_source_root` 아래에 둔다(Maven·Gradle `<module>/src/test/java`, Ant·Eclipse `bbtg-test/java`).
- Dockerfile `FROM`은 `runtime_image`(예: Java 8 → `eclipse-temurin:8-jre`), jar 경로는 `<module>/target/*.jar`(Gradle `<module>/build/libs/*.jar`)다. 테스트 의존은 Maven·Gradle이면 사용자가 빌드 파일에 선언하도록 안내하고, Ant·Eclipse면 실행기가 준비하므로 선언하지 않는다.

## Pre-Step: 테스트 환경 구성 (프로젝트당 1회, 1차 배치와 함께 쓰면 한 번만)

1. DDL·환경 산출물:
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --write-ddl docker/init-db
   ```
   `02-shedlock.sql`(ShedLock 사용 시)과 JDBC job store 면 `03-quartz-<db>.sql` 이 써진다. 산출물 `.bbtg/artifacts/test-env/<프로젝트>.json` 의 `recipes.compose_scheduled`(JSON 문자열)를 `docker/docker-compose.yml` 로 꺼낸다:

   ```bash
   python3 -c 'import json,sys; sys.stdout.write(json.load(open(sys.argv[1]))["recipes"]["compose_scheduled"])' \
     .bbtg/artifacts/test-env/<프로젝트>.json > docker/docker-compose.yml
   ```

   (예제: `examples/scheduled/docker/docker-compose.yml`, 같은 서비스에 주석과 `wiremock` 의존이 더 붙어 있다.) 이 파일은 `scheduled`(SUT 원래 entrypoint, 장기 실행)와 `scheduled-inject`(`PropertiesLauncher` + `/bbtg` 볼륨, 단발) 두 서비스, `profiles: [scheduled]`, `TZ: UTC`, `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}` 치환(런처가 JaCoCo agent 를 `-e` 로 주입하므로 `run-scheduled-job` precheck 가 이 치환을 요구한다). `db.command` 에 `--default-time-zone=+00:00` 을 추가한다 (앱·테스트 시계 기준 통일).
2. `docker/Dockerfile` 은 1차와 같다 (fat JAR 전제). 예제 파일 `examples/scheduled/docker/Dockerfile` 을 복사하고 jar 이름만 맞춘다:
   ```dockerfile
   FROM <runtime.json runtime_image>
   COPY <module>/target/settle-scheduled-1.0.0-SNAPSHOT.jar /app/app.jar
   ENTRYPOINT ["java", "-jar", "/app/app.jar"]
   ```
   `FROM` 은 대상 모듈의 `runtime_image`(Boot 는 `prepare-test-env` 산출물 `project.runtime_image`, 비 Boot 는 `runtime.json` `runtime_image` — Java 17 이면 `eclipse-temurin:17-jre`, Java 8 이면 `eclipse-temurin:8-jre`)를 그대로 쓴다(`check-test-code` 가 다르면 ERROR). jar 경로는 `<module>/target/*.jar`(Gradle `<module>/build/libs/*.jar`), 단일 모듈(`module == "."`)이면 `target/*.jar` 다.
3. `src/test/resources/junit-platform.properties` 가 없을 때만 1차와 같은 병렬 설정으로 만든다.
4. 빌드·오버라이드·프로브 (이 문서의 명령 속 `bbtg-gen-sched`(compose 프로젝트 이름), `settle_user/settle_pass`(앱 계정), `root/root_pass`(admin 계정), 포트 `13307`·`9091`, `settledb` 는 예제 `examples/scheduled` 의 리터럴이다. 프로젝트에 맞게 바꾼다):
   ```bash
   mvn -q -DskipTests package
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched \
     --db-url "jdbc:mysql://localhost:13307/settledb" --db-user settle_user --db-password settle_pass \
     --db-admin-user root --db-admin-password root_pass \
     --build-override --probe-startup --batch-parallelism <N> \
     --probe-shedlock-target com.example.settle.schedule.SettleScheduler#settleDaily   # ShedLock 이 있을 때만
   ```
   `--build-override` 는 `docker/bbtg-override/override.jar` 를, `--probe-startup` 은 `.bbtg/artifacts/test-env/scheduled-startup.json` 을 만든다. 결과의 7필드를 확인한다: `injection_ok`, `startup_seconds`, `recommended_allowance_seconds`, `loader_path`, `launcher_class`, `grant_ok`, `shedlock_lock_held_ok`.
   - ShedLock 이 있는데 `--probe-shedlock-target` 을 빼면 `shedlock_lock_held_ok` 가 `null` 이 되어 `lockHeld_*` 케이스를 생성하지 않는다.
   - `injection_ok=false` 이면 하드코딩 진입점은 생성에서 제외하고 외부화 가이드를 사용자에게 출력한다: "`@Scheduled(cron = "${app.<name>.cron:0 0 3 * * *}")` 처럼 기본값 있는 플레이스홀더로 바꾸면 운영 동작은 그대로이고 테스트가 가능해진다".
   - **allowance 리터럴 = `recommended_allowance_seconds`.** B4 에서 `Duration.ofSeconds(N)` 정수 리터럴로 굳힌다. 실행 시 런처는 리터럴과 sys prop `test.scheduled.startup-allowance` 중 큰 값을 쓴다.
   - exit 3 이면 로그 tail 의 사유(`loader.path`, `spring.main.sources`, GRANT)를 고친 뒤 재실행한다.

## B0: inspect-batch

**Fast Path**: `.bbtg/artifacts/batch-map/{file_stem}.json` 이 있고 `scheduled-startup.json` 이 그 뒤에 만들어졌다면 재사용한다 (소스가 바뀌었다고 의심되면 재실행).

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --scheduled com.example.settle.schedule.SettleScheduler#settleDaily
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --quartz settle.nightly
```

옵션: `--prefer-property`(externalized 진입점에서 주입 경로 테스트를 만들지 않음), `--isolation db-per-test|lock`(별도 DataSource 사용 시 자동 `lock`), `--external-calls <json>`.

batch-map 에서 `trigger.kind`, `trigger.paths`, `trigger.property_path`, `trigger.overrides[]`, `trigger.extra_await_seconds`, `coexisting[]`, `warnings`, `injection`, `isolation`, `file_stem`, `pascal_name` 을 읽고 이후 모든 단계가 이 값만 쓴다 (추측 금지).

### 트리거 선택 규칙

| `trigger.kind` | 트리거 방법 | 비고 |
|---|---|---|
| `scheduled.externalized` | 주입 경로(기본) + 프로퍼티 경로 1개 이상 | `--prefer-property` 면 프로퍼티 경로만 |
| `scheduled.hardcoded` | 주입 경로만 | `injection_ok=false` 면 `unsupported` + 외부화 가이드 |
| `quartz.ram` | 주입 경로(`triggerJob`). cron 외부화면 프로퍼티 경로(`${FIRE_CRON_QUARTZ}`)도 | 하드코딩 + 주입 불가 → `unsupported` |
| `quartz.jdbc` | 주입 경로(기본). 폴백 JDBC 트리거 조정(`quartzJdbcNudge_*`, best-effort) | |

1. `injection.supported == true` 면 주입 경로를 기본으로 쓴다 (결정적, exit code 복원).
2. externalized(및 cron 외부화 quartz)에는 프로퍼티 경로 테스트도 1개 이상 만든다. 단 `trigger.property_path == "unsupported"` 면 만들지 않는다.
3. `injection.supported == false`: externalized → 프로퍼티 경로만, hardcoded → `unsupported`, `quartz.jdbc` → JDBC nudge 폴백.

경고: `coexisting[]` 에 가드 없는 Runner 가 있으면 "차단 불가" 를 사용자에게 알린다. `@Async("<qualifier>")` 실행기가 비-Spring 타입이면 `awaitDb` 를 추가로 생성한다.

## B0.5: 기존 테스트 자산 스캔 (생략 금지)

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "scheduled com.example.settle.schedule.SettleScheduler#settleDaily"   # Quartz 는 "quartz settle.nightly"
```

`query.existing[]` 에 같은 진입점의 테스트가 있으면 중복 생성하지 않고 부족한 케이스만 추가한다. 기존 지원 클래스(`Db`, `WireMockStubs`)는 재사용한다 — `SchemaDb`·`TestSchema` 는 `Db` 에 의존하지 않으므로 기존 `Db` 의 API 가 템플릿과 달라도 된다.

## B1: inspect-stack

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .
```

## B2: plan-tests

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind scheduled \
  --batch-map .bbtg/artifacts/batch-map/settle-scheduler-settle-daily.json
```

케이스 표 (계획 케이스를 임의로 빼거나 추가하지 않는다):

| 케이스 | 전제 | 기대 |
|---|---|---|
| `happyPath_<method>_invoke` | 대상 n행 setup | `invoke().ok()` + 처리 결과 행/상태 |
| `happyPath_<method>_property` | setup → start(`${FIRE_CRON}`) | `awaitDb` + 1회 처리 흔적 |
| `noTarget_<method>` | 대상 0행 (대상이 입력 테이블을 읽을 때만 — `parallel_safety.tables` 에 read/read_write 접근이 있을 때) | 변경 0, OK |
| `lockHeld_<method>` (ShedLock) | `shedlock` 선점 행 | `shedlock` 행 불변 + 업무 DB 불변 |
| `errorPath_<method>_<external>` | WireMock 5xx | 주입: `invoke().error()` + `exceptionFqn`, 프로퍼티: DB 불변 |
| `asyncPath_<method>` (`@Async`) | 대상 n행 | `invoke().async()` + `awaitDb` 필수 |
| `quartzHappyPath_<job>_invoke` / `_property` | 대상 n행 | `invoke().ok()` + DB / `awaitDb` |
| `triggerStateRestored_<job>` (Quartz, 주입) | 호출 전 `TRIGGERS` 상태 스냅샷 (빈 스키마는 트리거 행이 없으므로 1회 호출로 job store 를 채운 뒤) | 호출 후 스냅샷 동일 (pause/resume 복원) |
| `noInterference_<method>` (`coexisting[]` 에 외부화 작업) | 주입 경로 호출 | 동거 작업이 쓰는 테이블 불변 |
| `quartzJdbcNudge_<job>` (Should, best-effort) | start → `awaitTriggerRow` → `nudgeTrigger` | `awaitDb` |

`trigger.prefer == "property"` 면 plan-tests 는 주입 경로 케이스(lockHeld 포함)를 만들지 않는다. errorPath 의 외부 호출 이름은 `url_properties`/`externals` 에서 온다.

## B3: 의존성·외부 호출·테스트 데이터

1. `dependency-map` 을 먼저 실행한다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind scheduled \
     --batch-map .bbtg/artifacts/batch-map/settle-scheduler-settle-daily.json
   ```
2. 병렬로 (서로 독립):
   - `find-external-calls` 를 시작 메서드에 실행하고 산출물을 `inspect-batch ... --external-calls <json>` 에 넘겨 `external_isolation` 을 확정한다.
   - `derive-test-data` (dependency-map 산출물 이후에만):
     ```bash
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py \
       --dependency-map .bbtg/artifacts/dependency-map/settle-scheduler-settle-daily.md
     ```
3. 외부 호출 처리는 `generate-tests/SKILL.md` §Core Principles 4번 표를 따른다 (HTTP 만 WireMock).

## B4: 코드 생성

### 산출물과 네이밍

| 산출물 | 이름 |
|---|---|
| 테스트 클래스 | `@Scheduled`: `{Pascal}ScheduledBlackBoxTest`, Quartz: `{Pascal}QuartzBlackBoxTest` (`pascal_name` 사용) |
| 테스트 클래스(F6a resident) | `{Pascal}ScheduledBlackBoxTest` (`pascal_name` 사용) |
| 테스트 클래스(4b F3·F5·F7·F8) | `{Pascal}ScheduledBlackBoxTest` (`pascal_name` 그대로 — 스케줄러 이름·사이트 순번이 들어 있다. 아래 "4b" 절) |
| setup SQL | `sql/{file_stem}-setup.sql` (teardown 불필요 — 스키마 `DROP` 이 대신한다. F6a resident도 같다) |
| WireMock 스텁 | `wiremock/{file_stem}-{external}-{scenario}.json` (`"urlPathPattern": "/t/${TID}/…"`) |
| 지원 클래스 | 위 10종 (프로젝트당 1회) |

### 생성 규칙 1~13

1. 클래스에 `@Tag`(저장소 규약 우선), `@Execution(CONCURRENT)`, `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)` 를 단다. `isolation.mode == lock` 이면 접근 테이블마다 `@ResourceLock(value = "table:T", mode = ResourceAccessMode.READ_WRITE)` 를 추가한다.
2. 메서드마다 `String tid = BatchLauncher.nextTid();` 와 `try (TestSchema s = TestSchema.create(tid)) { … }` 를 쓴다 (SB4). `lock` 모드는 `TestSchema` 를 쓰지 않는다.
3. **주입 경로**:
   ```java
   InvokeLauncher.Result r = InvokeLauncher.launch(tid, "<FQN#method>",       // Quartz 는 "quartz:<group.name>"
           J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
   assertTrue(r.invoke().ok(), r.stderr());
   ```
   이어서 `s.db()` 로 DB 를 단언한다. `invoke()` 필드: `ok()`, `error()`, `exceptionFqn()`, `message()`, `durationMs()`, `async()`.
4. **프로퍼티 경로**: setup → `ScheduledLauncher.start(tid, "<file_stem>", J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(), <batch-map trigger.overrides[] 의 각 항목>), Duration.ofSeconds(<recommended_allowance_seconds>))` 를 try-with-resources 로 연다 → `app.awaitDb(s.db(), "<count sql>", n, Duration.ofSeconds(<정수>))`. `awaitDb` 타임아웃 = `60 + trigger.extra_await_seconds` 를 **미리 계산한 정수 리터럴**로 쓴다. 프로퍼티 인자는 batch-map `trigger.overrides[]` 를 **그대로** 쓴다(예: `--app.settle.cron=${FIRE_CRON}`; 속성명을 지어내지 않는다). 런처는 batch-map 의 `overrides[]` 를 먼저 붙이고 테스트 인자를 뒤에 붙인다. Spring 은 중복 옵션을 `a,b` 로 합쳐 cron·Duration 이 깨지므로 같은 키(`--key=`)는 하나만 남긴다: 값이 같으면 중복 제거(목록을 테스트에 다시 적어도 안전), override 값이 `${FIRE_…}` 를 담은 대상 자신의 트리거 키면 테스트 값이 이기고, 그 밖의 키(동거 무력화 인자 `--spring.batch.job.enabled=false`·`--spring.quartz.auto-startup=false`·`PT24H`·`-`·2099 cron)를 다른 값으로 주면 컨테이너를 띄우지 않고 `AssertionError("동거 무력화 인자 <key> 를 테스트가 덮어씀 …")` 로 실패한다. 시각은 테스트가 계산하지 않는다 — 런처가 `fireAt = now + allowance` 로 `${FIRE_CRON}`(Spring 6필드), `${FIRE_CRON_QUARTZ}`(Quartz 7필드, 연도 고정), `${FIRE_INITIAL_DELAY}` 를 치환한다. `startExact` 는 진단용이며 생성 코드에 쓰지 않는다.
   exactly-once(예: `COUNT(DISTINCT processed_at)`) 단언은 첫 `awaitDb` 가 기대 건수에 도달한 뒤 **주기 1회분을 더 기다린 후** 측정한다: 두 번째 `awaitDb`(같은 count 쿼리, 같은 기대 건수, `Duration.ofSeconds(<주기 초 리터럴>)`)로 값이 유지되는지 보거나 `Thread.sleep(<주기 ms 리터럴>)`(상한은 주기)을 둔 뒤 건수가 변하지 않았음을 단언한다. 모든 시간은 리터럴이다.
5. **fixedDelay/fixedRate 외부화 결정표** (`delay` 는 런처 오버라이드가 `PT1H` 로 덮어 재발화를 막는다 — `trigger.overrides[]` 가 이미 담고 있으므로 그대로 쓴다):

   | `initialDelay` | fixedDelay / fixedRate | 프로퍼티 경로 | 비고 |
   |---|---|---|---|
   | 외부화 | 외부화 | 지원 | `initialDelay = allowance`, `delay = PT1H` |
   | 부재 / 리터럴 0 | 외부화 | 지원 | `delay = PT1H` — 첫 실행이 곧 1회 발화 |
   | 리터럴 1~30초 | 외부화 | 지원 | `extra_await_seconds` 만큼 `awaitDb` 타임아웃에 더한다 |
   | 리터럴 > 30초 | 외부화 | `unsupported` | 주입 경로 사용 |
   | 임의 | 리터럴 (delay 하드코딩) | `unsupported` | 주입 경로 사용 |

6. **동거 작업 무력화·런타임 가드는 런처가 batch-map 에서 읽는다** (`test.scheduled.batch-map-dir`). 테스트가 할 일은 없다. 단 `coexisting[]` 에 하드코딩 주기 작업(관측 창보다 짧은 fixedDelay/fixedRate, 하루 2회 이상 cron)이 있으면 `trigger.property_path == "unsupported"` 이므로 프로퍼티 경로 테스트를 만들지 않는다. 하루 1회 이하 하드코딩 cron 이 관측 창 안에 걸리면 런처가 sys prop `test.scheduled.coexisting-crons` 로 다음 발화 시각을 계산해 컨테이너를 띄우지 않고 `AssertionError("… 관측 창 안에 발화 …")` 로 실패시킨다.
7. **lockHeld 는 주입 경로 전용이다.** 프로퍼티 경로에는 "발화했지만 건너뜀" 을 알 동기 지점이 없다. 선점 행 SQL 은 plan-tests `condition` 그대로 쓴다 (`usingDbTime` 이면 `NOW(3) + INTERVAL 10 MINUTE`, 아니면 `UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE`). 호출 전후 `locked_at` 불변 + 업무 DB 불변으로 단언한다 (`invoke().ok()` 는 skip 이 예외가 아니므로 보조).
8. **`@Async` 대상**은 `invoke().async()` 를 확인하고 `awaitDb` 를 반드시 쓴다 (호출기는 Spring 풀만 드레인한다). 주입 경로에는 런처 인스턴스가 없으므로 정적 `InvokeLauncher.awaitDb(s.db(), "<count sql>", n, Duration.ofSeconds(<정수>))` 를 쓴다.
9. **Quartz**: 대상 문자열은 `quartz:<group.name>`, 프로퍼티 경로 인자는 `${FIRE_CRON_QUARTZ}`. `quartzJdbcNudge_*` 는 `ScheduledLauncher.start(...)`(필요 시 `--spring.quartz.properties.org.quartz.scheduler.idleWaitTime=1000`) → `QuartzMeta.awaitTriggerRow(s.db(), prefix, "<quartz.trigger_key>", Duration.ofSeconds(<N>))` → `QuartzMeta.nudgeTrigger(s.db(), prefix, "<quartz.trigger_key>")` → `awaitDb` 순서다. QuartzMeta 는 **트리거 키**(batch-map `quartz.trigger_key`, 예: `settle.nightlyTrigger`)를 받는다 — 주입 대상 문자열 `quartz:<group.name>` 의 **Job 키**(`settle.nightly`)와 다르다(Job 키를 넣으면 "행 없음"). `prefix` 는 batch-map 의 `quartz.table_prefix`. cron 이 외부화된 Job 은 런처가 `${FIRE_CRON_QUARTZ}` 1회 발화를 자동으로 붙이므로, nudge 테스트는 그 키를 먼 미래로 덮어 nudge 로만 발화하게 한다: `--app.quartz.cron=0 0 0 1 1 ? 2099`(대상 자신의 `${FIRE_…}` 키라 규칙 4 의 "테스트 값이 이긴다" 에 해당) + allowance 리터럴은 `recommended_allowance_seconds` 그대로. 하드코딩 cron Job 은 덮을 필요가 없다. `quartzJdbcNudge_*` 메서드는 best-effort 이므로 `@Tag("nudge")` 와 `@Tag("diagnostic")` 를 함께 단다: `run-scheduled-job` 의 기본 실행은 `-DexcludedGroups=diagnostic` 이라 제외되고, `--include-tags nudge` 를 주면 `-Dgroups=nudge` 로 그것만 실행한다(Maven 전용, `--help` 로 확인한 `--include-tags`).
   `triggerStateRestored_<job>`: 주입 경로, `String before = String.join(",", s.db().strings("SELECT CONCAT(TRIGGER_NAME,':',TRIGGER_STATE) FROM " + prefix + "TRIGGERS ORDER BY TRIGGER_NAME"))` 를 `InvokeLauncher.launch(tid, "quartz:<group.name>", …)` 앞에서 찍고, 호출 뒤 같은 쿼리 결과가 `before` 와 같음을 단언한다(호출기가 일시정지한 트리거를 복원했는지).
10. **errorPath**: WireMock 스텁은 `/t/${TID}/` 프리픽스로 등록하고 실행 인자에 `--<key>=http://wiremock:8080/t/<tid>` 를 넘긴다 (1차와 같은 규칙). 주입 경로는 `invoke().error()` + `exceptionFqn()` 단언, 프로퍼티 경로는 DB 불변 단언(타임아웃 기반이라 한계를 `note` 로 남긴다).
11. SQL 은 `s.db().executeFile("sql/{file_stem}-setup.sql", J8.mapOf("TID", tid))` 로 적용한다.
12. `noInterference_<method>`: batch-map `coexisting[]` 에 **외부화된** 작업(다른 `@Scheduled`/Quartz, Batch Job)이 있으면 반드시 만든다. 주입 경로로 호출한 뒤 그 작업들이 쓰는 테이블(예: `RATE_CACHE`, `REPORT`)이 0행 그대로임을 `s.db().count(...)` 로 단언한다. `coexisting[]` 이 비었으면 만들지 않는다.
13. **lock 모드**(`isolation.mode == lock`): `TestSchema` 없이 1차 static `Db`(sys prop `test.db.url` 계열)로 DB 에 접근하고 앱에는 compose 기본 URL(`test.schema.container-url` 은 쓰지 않음)을 쓴다. 클래스 헤더에 접근 테이블마다 `@ResourceLock("table:<T>", READ_WRITE)` 를 `batch:global` READ 와 함께 단다. 고정 산출물 `examples/scheduled/lock-mode/` 를 참고한다.

### 테스트 코드 패턴 (발췌)

```java
package com.example.settle.blackbox;

import static org.junit.jupiter.api.Assertions.*;
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;

import java.time.Duration;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ResourceAccessMode;
import org.junit.jupiter.api.parallel.ResourceLock;

@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleSchedulerSettleDailyScheduledBlackBoxTest {

    @Test
    void happyPath_settleDaily_invoke() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
            InvokeLauncher.Result r = InvokeLauncher.launch(tid,
                    "com.example.settle.schedule.SettleScheduler#settleDaily",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()),
                    Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
        }
    }

    @Test
    void happyPath_settleDaily_property() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));   // setup 은 start 이전 (SB5)
            try (ScheduledLauncher app = ScheduledLauncher.start(tid, "settle-scheduler-settle-daily",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl(),
                            "--app.settle.cron=${FIRE_CRON}"),                                          // 런처가 fireAt 으로 치환
                    Duration.ofSeconds(20))) {                                                          // = recommended_allowance_seconds
                app.awaitDb(s.db(), "SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'", 3, Duration.ofSeconds(60));
                assertEquals(1, s.db().count("SELECT COUNT(DISTINCT processed_at) FROM SETTLEMENT"));
            }
        }
    }

    @Test
    void lockHeld_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().execute("INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('settleDaily', UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE, UTC_TIMESTAMP(3), 'other-node')");
            s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
            String lockedAtBefore = s.db().string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'");
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok());
            assertEquals(lockedAtBefore, s.db().string("SELECT locked_at FROM shedlock WHERE name = 'settleDaily'"));
            assertEquals(3, s.db().count("SELECT COUNT(*) FROM ORDERS WHERE status = 'PENDING'"));
        }
    }

    @Test
    void noTarget_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {                                       // 대상 0행: setup 없음
            InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                    J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
            assertTrue(r.invoke().ok(), r.stderr());                                        // 변경 0, OK
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }
}
```

## scheduledPublish: 스케줄 작업이 발행하는 메시지의 관측 (Kafka 만)

`plan-tests --entry-kind scheduled` 가 `scheduledPublish_<method>` 케이스를 계획에 넣은 경우(진입점 호출 트리에 `KafkaTemplate.send` 등 `find-external-calls` 의 `event_publish` 가 있을 때)에만 만든다. 계획에 없으면 만들지 않는다.

1. 지원 클래스 `KafkaProbe`, `ListenerEnv` **두 개만** `skills/generate-listener-tests/templates/` 에서 같은 패키지로 복사한다(`package ${PACKAGE};` 치환). `RabbitProbe`·`ListenerLauncher` 는 복사하지 않는다(`ListenerEnv` 는 브로커 클라이언트를 참조하지 않아 `kafka-clients` 만 있으면 컴파일된다). `kafka-clients` 가 test classpath 에 있는지 검사하고, 없으면 `generate-listener-tests/SKILL.md` §테스트 의존 검사의 Maven/Gradle 문구를 안내한 뒤 멈춘다. 빌드 파일을 자동으로 수정하지 않는다.
2. 순서는 `TestSchema` → setup(tid 값 포함) → `kafka.subscribe(topic)` → `InvokeLauncher.launch(…)` → `invoke().ok()` → `awaitRecord(r -> r.value().contains(tid), Duration.ofSeconds(N))` 로 페이로드 단언 + 업무 DB 상태 단언(SB2: DB 단언은 여전히 1개 이상 필요). `subscribe` 는 런처보다 먼저 와야 한다(SB5).
3. 브로커 sys prop `test.kafka.bootstrap`(기본 `localhost:19092`)은 `run-scheduled-job` 이 전달한다. 프로브 자원(`bbtg-probe-T<runId>`)은 누수 검사 대상이다.
4. **Rabbit 발행**(`RabbitTemplate.convertAndSend`)은 exchange·routing key 를 `find-external-calls` 가 보존하지 않아 관측하지 않는다. "관측 미지원 — DB 단언만" note 를 남기고 DB 단언만 만든다.

```java
try (TestSchema s = TestSchema.create(tid);
     KafkaProbe kafka = KafkaProbe.open(tid)) {
    s.db().executeFile("sql/settle-scheduler-settle-daily-setup.sql", J8.mapOf("TID", tid));
    try (KafkaProbe.Subscription out = kafka.subscribe("settle.completed")) {          // 호출 전에 구독
        InvokeLauncher.Result r = InvokeLauncher.launch(tid, "com.example.settle.schedule.SettleScheduler#settleDaily",
                J8.listOf("--spring.datasource.url=" + s.containerJdbcUrl()), Duration.ofMinutes(2));
        assertTrue(r.invoke().ok(), r.stderr());
        KafkaProbe.Rec rec = out.awaitRecord(x -> x.value().contains(tid), Duration.ofSeconds(30));
        assertTrue(rec.value().contains("\"status\":\"DONE\""));
        assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
    }
}
```

## B5: 정적 검증

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile scheduled \
  --batch-map .bbtg/artifacts/batch-map/settle-scheduler-settle-daily.json \
  --java-file src/test/java/.../SettleSchedulerSettleDailyScheduledBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql \
  --internal-package com.example.settle
```

| 규칙 | 내용 |
|---|---|
| SB1 | 인프로세스 실행 금지 |
| SB2 | DB 관측 단언 필수 (`exitCode()`/`invoke().ok()` 단독 금지) |
| SB3 | 대상 호출 모두 `Duration.ofX(N)` 리터럴, 각 ≤ 10분 |
| SB4 | `db_per_test` 는 `TestSchema.create(` + try-with-resources/`finally` drop, `lock` 은 테이블 READ_WRITE |
| SB5 | setup 이 런처보다 앞, `ScheduledLauncher` 는 try-with-resources/`finally stop()` |
| SB6 | 로그 단언 금지 |
| SB7 | `@ResourceLock("batch:global", READ)` |

위반(violation)이 0이 되어 exit 0 이 될 때까지 수정·재검증한다.

## B6: 실행·커버리지·뮤테이션

`run-tests/SKILL.md` 의 **Phase 2~5 를 그대로 따르되 Phase 1 만 `run-scheduled-job` 으로 대체**한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched \
  --test-classes "SettleSchedulerSettleDailyScheduledBlackBoxTest" \
  --base-package com.example.settle \
  --db-url "jdbc:mysql://localhost:13307/settledb" --db-user settle_user --db-password settle_pass \
  --db-admin-user root --db-admin-password root_pass \
  --wiremock-url http://localhost:9091 --batch-parallelism 2
```

| 인자 | 의미 |
|---|---|
| `--db-url/--db-user/--db-password` | 업무 DB. `--isolation lock` 이나 prepare-test-env `supported:false` 가 아니면 필수 (없거나 미지원이면 exit 3) |
| `--db-admin-user/--db-admin-password` | 스키마 `CREATE`/`DROP`/`GRANT` 용 |
| `--batch-parallelism` | 병렬도 (**상한 아님** — allowance 산식 입력이자 JUnit 병렬 설정) |
| `--isolation lock` | 스키마 격리 대신 1차 락 모델 (PostgreSQL·별도 DataSource) |
| `--server-dir`, `--run-id`, `--no-coverage`, `--include-tags`, `--test-timeout`, `--skip-package` | 1차 `run-batch-job` 과 동일 |
| `--max-await-seconds`, `--extra-sys-prop KEY=VALUE`, `--test-env`, `--dry-run` | 런타임 가드 관측 창, 추가 sys prop, 환경 산출물 경로, 명령·sys props 출력 후 종료 |
| `--launch -- <args>` | `scheduled-inject` 1회 수동 실행 (진단) |

1. GREEN 이 아니면 로그를 분석해 테스트·SQL 을 수정하고 재실행한다 (최대 3회, 이후 사용자에게 보고).
2. `assess-coverage --dependency-map .bbtg/artifacts/dependency-map/{file_stem}.md` 로 판정하고 70% 미만이면 `run-tests` Phase 3 대로 보강한다.
3. 커버리지 통과 후 `assess-mutation` 을 실행한다 (clean 작업 트리, `--allow-dirty` 금지).
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
     --file src/main/java/com/example/settle/schedule/SettleScheduler.java --method settleDaily --max-mutants 8 \
     --build-cmd "mvn -q -DskipTests package" \
     --restart-cmd "docker compose -f docker/docker-compose.yml -p bbtg-gen-sched build scheduled scheduled-inject" \
     --test-cmd "python3 $CLAUDE_PLUGIN_ROOT/skills/run-scheduled-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched --test-classes SettleSchedulerSettleDailyScheduledBlackBoxTest --no-coverage --base-package com.example.settle --db-url … --db-user … --db-password settle_pass --db-admin-user … --db-admin-password root_pass" \
     --work-dir .
   ```
4. 종료 시 컨테이너(`docker ps -a --filter label=bbtg.run=<RUN_ID>`)와 이 run 의 스키마(`SHOW DATABASES LIKE '<base>\_T<runId>%'`)가 비어 있어야 green 이다. 잔존이면 exit 4 이며 스키마는 자동 삭제되지 않는다 (teardown 결함 신호). 무차별 `docker rm`/`prune` 은 쓰지 않는다.

## 진단 힌트

| 증상 | 원인·조치 |
|---|---|
| "호출기 미기동" (`BBTG_INVOKE` 라인 없음) | `injection.supported`·`loader.path` 확인, `--build-override --probe-startup` 재실행, 커스텀 Main 이 `spring.main.sources` 를 무시하는지 확인 |
| "스케줄 미발화" | 메시지의 실측 기동 시간과 allowance 비교 → allowance 증가, 동거 cron 간섭 확인, 주입 경로 권장 (프로퍼티 경로는 best-effort) |
| "관측 창 안에 발화" | 동거 하드코딩 cron 이 창 안에 걸림 — 시각을 피해 실행하거나 주입 경로 사용 |
| `AsyncDrainTimeout` | `@Async` 가 비-Spring 실행기를 쓰거나 작업이 60초 초과 — `awaitDb` 로 완료 판정, 실행기 확인 |
| `SchedulerNotStarted` | Quartz `Scheduler` 미시작 — `--spring.quartz.auto-startup` 오버라이드·Quartz 설정 확인 |
| "QRTZ_TRIGGERS 에 행 없음" | 테이블 프리픽스(`quartz.table_prefix`)·Trigger 빈 존재 확인 |
| `run-scheduled-job` exit 4 | 스키마 잔존 — 테스트의 `drop()`/try-with-resources 누락. 잔존 스키마명이 출력된다 |
| `run-scheduled-job` exit 3 | precheck 실패: compose 서비스(`scheduled`/`scheduled-inject`)·`profiles`·entrypoint·`/bbtg` 볼륨·`TZ`, `CREATE DATABASE` 권한, `override.jar`/`scheduled-startup.json` 부재, `--db-url` 누락 |

## 한계 (이번 릴리스)

- 주입 경로는 **그레이박스**다. 업무 빈·설정·프로파일은 불변이고 bbtg 빈 3개(`BbtgOverrideConfig`, BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`)만 추가된다.
- 프로그램적으로 등록한 작업(`registrar.addCronTask` 등)은 탐지되지 않는다 (no-op 스케줄러는 차단한다).
- `@Scheduled` 의 `scheduler` 속성(별도 스케줄러 지정)은 차단 대상이 아니다 — 경고.
- 운영 중 DB 에만 등록된 Quartz 트리거(DB 전용 트리거)는 정적 탐지가 불가하다 — JDBC nudge 는 테스트가 키를 직접 지정할 때만 동작한다.
- PostgreSQL 은 `--isolation lock` 만 지원한다. 스키마 격리는 `CREATE DATABASE` 권한 + 모든 컴포넌트가 primary `DataSource` 를 쓸 때만 가능하다.
- 프로퍼티 경로의 allowance 는 환경 의존이다 (프로브 측정 ×2 기본). 프로퍼티 경로는 best-effort, 주입 경로가 기본이다.
- 호출기는 ShedLock skip 여부를 알 수 없다 — 테스트가 DB 로 판정한다.
- 호출기의 `@Async` 드레인은 컨텍스트의 Spring 풀 **빈**만 본다. `TaskExecutor` 빈이 둘 이상인데 `taskExecutor` 이름·`@Primary`·`@Async("<qualifier>")` 가 없으면(예: `@EnableScheduling` 의 `taskScheduler` + 사용자 `applicationTaskExecutor`) Spring 은 `SimpleAsyncTaskExecutor` 로 폴백하고, 이 실행기·`AsyncConfigurer` 가 빈 없이 만든 실행기는 드레인되지 않는다 — 주입 경로는 비동기 작업이 끝나기 전에 JVM 을 종료하므로 `awaitDb` 로도 복구되지 않는다. 컨테이너 로그의 "More than one TaskExecutor bean found" 가 신호다(실행기를 고정하거나 프로퍼티 경로를 쓴다).
- `check-test-code` SB 규칙은 헬퍼 메서드 안의 런처 호출을 추적하지 않는다 — 테스트 본문에서 직접 호출한다.
- 같은 run-id 의 동시 실행은 지원하지 않는다.

<!-- forms:begin -->
## F6a: 시작 시 무한루프 (Boot, 4a)

`inspect-batch --list`의 `kind == "resident_loop"`·`form == "F6a"` 진입점(Runner·초기화 메서드·Ready 리스너 안의 종료 조건 없는 루프)은 이 절을 따른다. 발화 시각이 없다 — 루프는 기동 직후 스스로 돈다. 테스트는 "기동 → 효과 관측 → 정지"다.

### F6a 사전 단계

1. Pre-Step·`run-scheduled-job --build-override`·`--probe-startup`은 2차와 같다(기동 allowance 실측).
2. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --resident <FQN#method>`로 batch-map을 만든다. 루프 Runner를 `--runner`로 분석하면 fail closed로 거부되고(`trigger_unavailable:`) `--resident <FQN>#run`을 쓰라는 힌트가 나온다. `generation: unsupported` 진입점(`trigger_unavailable:` — 초기화 메서드의 inline 루프·다른 inline 루프에 막힘·관측할 효과 없음, `coexisting_conflict:` — 무력화할 수 없는 동거 작업과 효과가 겹침)은 건너뛰고 목록·사유를 보고한다.
3. `plan-tests --entry-kind scheduled --batch-map <F6a batch-map>` — 케이스는 `happyPath_<method>_observed`이고, 기본 주기(`loop.period.source.default`, ms 단위)가 관측 창 `window_s*1000`보다 **길 때만** `periodShrink_<method>_twice`가 추가된다(기본값을 모르거나 창 이하이면 만들지 않고 plan-tests note에 이유가 남는다).

### F6a 생성 규칙 (생성 규칙 1~13에 더한다)

- **R1** `ScheduledLauncher.startResident(tid, "<file_stem>", schema, TARGET, extraArgs)` 결과는 **try-with-resources** 자원으로 받는다. check-test-code R-F1은 런처 변수마다 따로 판정하며, try-with-resources 자원이거나 `finally`에서 그 변수의 `stop()`/`close()`를 인라인으로 부르면 통과하지만 생성 패턴은 try-with-resources 하나로 쓴다. `close()` = `docker stop -t 10`(SIGTERM→SIGKILL) → `rm -f` → STOPPED 기록. `extraArgs`에 `--spring.datasource.url=`을 넣지 않는다 — 런처가 한 번만 붙이며 중복이면 `IllegalArgumentException`이다.
- **R2** `TARGET`은 batch-map `observe.target` 그대로: `db_write`면 `ScheduledLauncher.Effect.dbWrite("<table>", <predicate 문자열 또는 null>)`, `wiremock`이면 `ScheduledLauncher.Effect.wiremock("<method>", "<path_suffix>")`. wiremock 효과는 `/t/<tid>` 접두에 더해 method와 path_suffix로 요청을 걸러 센다(같은 base URL의 헬스 핑 등이 효과로 잡히지 않는다). 테이블 이름은 batch-map의 대소문자 그대로이며 식별자 형식이 아니거나 predicate에 `;`·`--`·`/*`가 있으면 `Effect` 생성이 `IllegalArgumentException`으로 거부된다.
- **R3** `TestSchema.create(tid)`를 try-with-resources로 열고, setup(`schema.db().executeFile(…)`, `WireMockStubs.register`)은 **`startResident` 앞**에 둔다. UPDATE 대상이면 setup 행은 대상 조건을 만족하지 않는 상태로 넣는다.
- **R4** `long seen = sut.awaitEffect(TARGET, <min_effects>, Duration.ofSeconds(<window_s>))` 뒤 `assertTrue(seen - sut.baseline() >= <min_effects>)` — 절대 개수가 아니라 기동 직전 기준값 대비 증가분이다. 관측 창은 batch-map `observe.window_s`를 넘을 수 없다(넘으면 `IllegalArgumentException`). 효과 행의 내용(또는 WireMock 요청 수)을 업무 단언으로 하나 더 둔다.
- **R5 주입 실효**: 기동 전후 `Db.count(…)`(기본 스키마) 행 수가 같음을 단언하고 메시지에 `override not effective`를 넣는다. 대상의 `effects.url_properties`와, `cohabitants[]` 중 `controllable == false`인 항목(`cohabitants_uncontrolled`는 그 이름 목록일 뿐이다)의 `effects.url_properties`를 찾아 URL 프로퍼티마다 `--<key>=http://wiremock:8080/t/` + tid를 extraArgs로 넘기고(F6a SUT는 샌드박스 밖이라 override를 빠뜨리면 실제 외부 호출이 나간다), 외부 호출이 대상이면 `/t/<tid>/` 요청 수를 단언한다.
- **R6 동거 작업**: `cohabitants[].controllable == true`(batch-map `trigger.overrides`로 자동 무력화) 작업의 효과 테이블은 테스트 끝에 변화가 없음을 사후 단언한다. `cohabitants_uncontrolled` 작업은 대상과 효과가 겹치지 않는다 — 대상 효과만 증가분으로 단언한다.
- **R7 주기 축소**(`periodShrink_…`): plan-tests가 이 케이스를 낸 경우(기본 주기 > 관측 창 — 재정의가 먹지 않으면 실패해야 하므로)에만 쓴다. 케이스의 `expected.period_override`(`--<loop.period.source.key>=<window_s*1000/4>`)를 extraArgs로 주고 `min_effects = 2`.
- **R8** 클래스 락은 `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)`(SB7). 테스트별 스키마라 테이블 락은 필요 없다(`isolation.mode == lock`이면 2차 lock 규칙).
- **R9** SQL 플레이스홀더 `${KEY}`는 `?`로 바인딩되므로 따옴표로 감싸지 않는다; 문자열 조합은 `CONCAT('…', ${KEY}, '…')`. (`SchemaDb.executeFile`은 문자열 치환이 아니다 — `'${KEY}'`는 "Parameter index out of range"로 실패한다. check-test-code `[SQL1]`)

### F6a 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class HeartbeatRunnerRunScheduledBlackBoxTest {
    private static final String ENTRY = "heartbeat-runner-run";
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("heartbeat", null);

    @Test
    void happyPath_run_observed() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM heartbeat");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/heartbeat-runner-run-setup.sql", J8.mapOf("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    J8.listOf("--partner.base-url=http://wiremock:8080/t/" + tid))) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(60));
                assertTrue(seen - sut.baseline() >= 1, "heartbeat 증가분");
                assertTrue(schema.db().count("SELECT COUNT(*) FROM heartbeat WHERE node_name = 'node-1'") >= 1, "효과 행 내용");
            }
            assertEquals(2, schema.db().count("SELECT COUNT(*) FROM purge_queue"), "CleanupScheduler 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM heartbeat"), "override not effective: 기본 스키마 행 수 변화");
    }
}
```

### F6a 실패 분류

| 메시지 | 분류 |
|---|---|
| `resident effect not observed within <w>s (allowance <a>s): observed=<n>` | 시한 초과 |
| `SUT exited before effect (exit <code>): <로그 50줄>` | 환경 |
| `override not effective: only <n> of <m> effects within <w>s … — period override not applied? (<주기 인자>)` | 환경 — 런처 `awaitEffect`가 낸다: `min_effects ≥ 2`이고 extraArgs에 주기 키 재정의(`trigger.period_override`·`loop.period.source.key`, 즉 `periodShrink_`)가 있는데 창 안 효과가 1건 이상 `min` 미만이면 앱이 주기 재정의를 무시한 것이다. 효과 0건이거나 주기 재정의가 없으면(느린 앱) 위의 `resident effect not observed`로 남는다 |
| `override not effective: …`(그 밖 — 기본 스키마 행 수 변화 등) | 환경 |

## 4b: 비 Boot Quartz(F3·F5)·Timer·Executor(F7·F8)

`inspect-batch --list`에서 `kind == "quartz_job"`이고 `runtime ∈ {spring, plain}`인 진입점(F3·F5), `kind == "executor_task"`인 진입점(F7 Boot, F8 plain)은 이 절을 따른다. 모두 상주형이며 테스트 모양은 F6a와 같다: "setup → `startResident` → 효과 관측(기준값 대비 증가분) → 정지 → 사후 단언". 다른 점은 트리거를 당기는 방법(재정의·nudge·agent)과 준비 판정이다.

### 4b 사전 단계

1. **Pre-Step**: 비 Boot 앱(F3·F5·F8)은 `mvn -q -DskipTests package` → `prepare-test-env --path . --resolve-classpath`로 `runtime.json`과 `scheduled` 서비스(샌드박스 `bbtg-sandbox`만)를 만든다. F7(Boot)은 2차 Pre-Step·`--build-override`·`--probe-startup`을 그대로 한다.
2. **batch-map**: 선택자는 batch-map 정본 이름이다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --quartz "settleScheduler/settle.settleJob"         # F3·F5: <SCHED_NAME>/<group>.<name>
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --executor "com.example.jx.Main#main@5"             # F7·F8: <RegistrarFQN>#<method>@<k>
   ```
   `generation: unsupported` 진입점은 만들지 않고 사유(`trigger_unavailable:`·`readiness_unknown:`·`quartz_sched_ambiguous:`·`external_url_hardcoded:`·`jdbc_url_hardcoded:`·`config_source_dynamic:`·`coexisting_conflict:` 등)를 보고한다.
3. **준비 신호**(비 Boot만): batch-map `readiness.kind`가 없으면(`readiness_unknown:`) 앱이 준비됐을 때 찍는 로그 한 줄을 지정한다: `inspect-batch --path . --quartz "<선택자>" --readiness-marker "<선택자>=<리터럴>"`. 시한은 `--readiness-timeout <선택자>=<10~600>`(기본 120초). 재정의 크론(`${FIRE_CRON}`·`${FIRE_CRON_QUARTZ}`) 경로가 있으면 **`--fire-lead <선택자>=<초>`를 관측한 기동 시간(준비까지 걸린 시간)의 2배 이상**으로 잡는다(기본 30초, 5~300). 첫 실행에서 "SUT ready too close to fire time"이 나면 그 메시지의 ready·fire 시각 차이로 기동 시간을 재고 다시 잡는다. 설정은 `.bbtg/forms-readiness.json`에 저장된다.
4. **agent**: batch-map `injection.mode == "agent"`이면 테스트 실행 전에 `run-scheduled-job --project-dir . --docker-compose docker/docker-compose.yml --build-agent`를 한 번 실행한다(소스가 같으면 다시 빌드하지 않는다). 테스트 코드는 agent를 알 필요가 없다 — 런처가 batch-map `agent`를 읽어 설정을 쓰고 붙이고 지운다.
5. `plan-tests --entry-kind scheduled --batch-map <batch-map>` — **케이스 id가 곧 테스트 메서드 이름이다**(접미사를 붙이지 않는다. E2E-F11이 메서드 이름 집합 = 케이스 id 집합을 검사한다).

| 형태·트리거 | 경로(`expected.trigger_path`) | 케이스 id |
|---|---|---|
| F3·F5 JDBC JobStore | `jdbc_nudge` — 준비(`QRTZ_TRIGGERS` 행) 뒤 런처가 nudge | `quartzNudge_<job>` |
| F3·F5 RAM, 설정값 크론·시작 지연 | `property` — `${FIRE_CRON_QUARTZ}`·지연 0 재정의 | `quartzProperty_<job>` |
| F3·F5 RAM, 하드코딩 크론·시작 시각 | `agent` — 원래 트리거를 멈추고 1회 발화 | `quartzAgent_<job>` |
| F3·F5, 같은 테이블 접두를 쓰는 다른 `SCHED_NAME` 스케줄러가 있음 | 위 경로 중 첫 번째 | `sharedStoreIsolation_<job>` |
| F3·F5, 입력 테이블 오류 표식 + 오류 기록 테이블 | 위 경로 중 첫 번째 | `jobFailure_<job>` |
| F7·F8 설정값 지연·주기·크론 (`*.externalized`) | `property` | `executorProperty_<method>` |
| F7·F8 하드코딩 (`*.hardcoded`) | `agent` — 첫 실행만 당김 | `executorAgent_<method>` |
| F7·F8 주기 키가 ms 재정의 가능하고 기본 주기 > 관측 창 | `property` | `periodShrink_<method>` |
| F7·F8 시도 기록(INSERT)·오류 표식(읽기) 테이블 쌍, Executor | 대상 경로 | `failureStops_<method>` + `failureControl_<method>` |
| F8 위와 같은데 같은 Timer에 형제 작업이 있음 | 대상 경로 | `timerSiblingStopsOnFailure_<method>` + `timerSiblingControl_<method>` |

### 4b 생성 규칙 (F6a R1~R9에 더한다)

- **Q1 이름**: 테스트 클래스 `<pascal_name>ScheduledBlackBoxTest`, SQL `sql/<file_stem>-setup.sql`, `startResident`의 두 번째 인자 `"<file_stem>"`. 셋 다 batch-map 값을 그대로 쓴다(선택자에서 다시 만들지 않는다 — 같은 JobKey를 가진 두 스케줄러, 한 메서드의 여러 등록 사이트가 서로 다른 이름을 가진다).
- **Q2 기동**: `try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "<file_stem>", schema, TARGET, extraArgs))`. `extraArgs`는 plan-tests 케이스의 `expected.override_args`를 순서 그대로 쓴다(batch-map `trigger.overrides`와 겹치는 같은 값은 런처가 하나로 합친다). 비 Boot는 `overrides[]`에 있는 키만 `--<key>=<value>`로 줄 수 있고(없으면 `IllegalArgumentException("unknown override key …")`), DB 키(`role` `db_url`·`db_user`·`db_password`)는 주지 않는다 — 런처가 테스트 스키마 URL과 `runtime.json` `container_db`로 넣고, base URL 키(`role` `base_url`)도 `url_prefix` 격리면 런처가 `http://wiremock:8080/t/<tid>`로 넣는다. `--spring.datasource.url=`은 어느 형태에서도 넣지 않는다. 비 Boot 테스트의 `schema.db()` 접속 비밀번호는 실행기가 `-Dtest.db.password` 또는 env `BBTG_SCHED_DB_PASSWORD`(`runtime.json` `container_db.password`)로 준다 — 테스트 코드에 비밀번호를 쓰지 않는다.
- **Q3 Boot 상주형 외부 URL(R-F3a)**: F7(Boot)은 SUT가 샌드박스 밖이다. 대상 `effects.url_properties`와 `cohabitants[]` 중 `controllable == false` 항목의 `effects.url_properties` 키마다 `"--<key>=http://wiremock:8080/t/" + tid`를 `extraArgs`에 넣는다. 빠뜨리면 check-test-code `[R-F3]` 위반이다.
- **Q4 lock 진입점(R-F3b)**: batch-map `external_isolation.mode == "lock"`(하드코딩 `http://<host>:8080` 이 WireMock 별칭으로 가는 경우)이면 클래스에 `@ResourceLock(value = "<batch-map lock_key>", mode = ResourceAccessMode.READ_WRITE)`(값 형식 `bbtg.wiremock.host:<host>:<port>`)를 `batch:global` READ와 함께 단다. 같은 호스트를 쓰는 모든 테스트가 같은 키로 직렬화된다. 스텁 등록·삭제는 테스트 안(lock 안)에서 하고, 요청 수는 `WireMockStubs.count("<method>", "<path>")`의 테스트 시작 시 기준값 대비 증가분으로 단언한다(경로에 `/t/<tid>` 접두가 없다).
- **Q5 증가분 단언**: `long seen = sut.awaitEffect(TARGET, <min_effects>, Duration.ofSeconds(<window_s>));` 뒤 `assertTrue(seen - sut.baseline() >= <min_effects>, "…")`. `periodShrink_`도 이 모양 그대로다(`min_effects = 2`) — 주기 재정의가 무시되면 런처가 `override not effective: only 1 of 2 effects …`로 분류하므로 테스트가 따로 반복 대기·메시지를 쓰지 않는다. 절대 개수를 단언하지 않는다(F6a R4와 같음). `TARGET`은 batch-map `observe.target` 그대로다. **모든 테스트 메서드에 `schema.db().count(…)`(또는 `Db.count(…)`) 결과를 인자로 쓰는 단언이 하나 이상 있어야 한다**(check-test-code `[SB2]` — `seen - sut.baseline()`·`WireMockStubs.count(…)`만으로는 위반). 효과 행 내용이나 효과 테이블 행 수를 업무 단언으로 하나 더 둔다.
- **Q6 재정의 실효(`property` 경로)**: `awaitEffect` 뒤 `sut.assertFiredWithin(from, to)`를 부른다. 크론 재정의는 `from = sut.fireAt().toEpochMilli() - 1_000`, `to = sut.fireAt().toEpochMilli() + 30_000`. 지연·주기 재정의는 `from = sut.startedAt().toEpochMilli() + <재정의 지연 ms>`, `to = sut.readyAt().toEpochMilli() + <재정의 지연 ms> + <재정의 주기 ms / 2>`(값은 `override_args`의 리터럴). 어긋나면 "override not effective"로 실패한다. Boot(F7)에는 준비 신호가 없으므로 런처가 `readyAt = startedAt + 기동 allowance`(`max(10초, test.scheduled.startup-allowance)` — 준비 시각의 상한)로 채운다. 그래서 Boot의 `to`는 비 Boot보다 넓다(상한 기준). 같은 공식을 그대로 쓴다. `agent`·`jdbc_nudge` 경로는 런처가 agent `applied` 신호·nudge 행 수로 실효를 확인하므로 부르지 않는다.
- **Q7 agent 경로**: 테스트 소스에 agent 경로·설정 이름(`bbtg-agent`, `bbtg-agent-cfg`)을 쓰지 않는다(`[R-F4]`). 테스트가 agent에 줄 수 있는 것은 런처 전용 토큰 두 개뿐이며, plan-tests `override_args`에 있을 때만 그대로 옮긴다: `--bbtg.agent.period-ms=<ms>`(fire 사이트의 주기를 줄임 — 실패·대조군), `--bbtg.agent.fire=<agent.sites[].id>`(동거 suppress 사이트를 fire로 바꿈 — Timer 형제).
- **Q8 nudge 경로**: 런처가 준비 확인 뒤 대상 트리거를 직접 당긴다(원래 크론이 창 안이면 당기지 않고 기다린다). 테스트는 `awaitEffect` 뒤 `QuartzMeta.firedTriggers(schema.db(), "<quartz.table_prefix>", "<quartz.sched_name>")`의 모든 원소가 대상 트리거 이름(`quartz.trigger_key`의 `.` 뒤)인지 단언한다(같은 스케줄러의 다른 트리거가 발화하지 않았음). `@Tag("nudge")`·`@Tag("diagnostic")`은 달지 않는다 — 비 Boot nudge는 기본 경로다. 한계: Quartz는 Job이 끝나면 `QRTZ_FIRED_TRIGGERS` 행을 지우므로 `awaitEffect` 뒤 이 목록은 대개 비어 있고, 이 단언은 "발화 중이던 다른 트리거가 없었다"만 본다. 다른 Job이 발화하지 않았다는 실제 보호는 런처의 nudge 행 수 규칙(`SCHED_NAME` 조건 갱신 행 ≠ 1이면 실패)과 Q9 동거 효과 0 단언이 맡는다.
- **Q9 동거 작업 사후 단언**: 케이스 `expected.coexisting_effect_zero`의 작업마다(batch-map `cohabitants[]`의 그 이름 항목 `effects.tables`) `startResident` 블록을 닫은 뒤 `assertEquals(<setup 행 수>, schema.db().count("SELECT COUNT(*) FROM <table>"), "<name> 무력화")`를 둔다. 메시지에 `무력화`를 넣는다. `expected.uncontrolled`(무력화 불가, 효과가 겹치지 않음) 작업은 단언하지 않는다. 무력화한 작업이라도 효과 테이블을 무력화 불가 동거 작업이 같이 쓰면(예: forms-mixed `LedgerPoller`·`LedgerLoop`의 `mix_ledger`) plan-tests가 `coexisting_effect_zero`에서 뺀다 — 그 테이블은 단언하지 않는다. `cohabitants_uncontrolled` 작업의 하드코딩 cron은 런처의 동거 cron 가드(생성 규칙 6)에서 빠진다 — 효과가 겹치지 않아 실행을 허용한 작업이기 때문이다(가드는 그 이름만 건너뛰고, 창 안에 발화하는 다른 동거 cron은 그대로 막는다). F6c 주입 경로(`*_invoke`·`noTarget_` — batch-map `injection.mode == "agent"`, 즉 @Scheduled 대상에 F7 동거가 있는 앱)도 plan-tests가 같은 `expected.coexisting_effect_zero`를 싣는다 — `InvokeLauncher`가 batch-map의 그 진입점을 찾아 bbtg agent를 붙여 동거를 suppress하므로, `InvokeLauncher.launch` 뒤 같은 모양(`s.db().count(…)`, 메시지 `무력화`)으로 단언한다. F6a 상주 루프는 @Scheduled 대상의 통제 불가 동거다(`cohabitants_uncontrolled` — 효과가 겹치면 `coexisting_conflict:`). `InvokeLauncher`의 agent 부착에는 실행기가 넘기는 sys prop `test.scheduled.batch-map-dir`·`test.scheduled.agent-dir`·`test.scheduled.agent-cfg-dir`가 필요하고(`run-scheduled-job`이 항상 넘긴다), 같은 패키지에 `ScheduledLauncher` 사본이 있어야 한다(없으면 `IllegalStateException`). batch-map 디렉터리를 지정했는데 없거나 진입점 JSON을 파싱할 수 없거나 같은 대상 진입점이 둘 이상이면 컨테이너를 띄우기 전에 `IllegalStateException`으로 실패한다. 테스트 코드가 할 일은 없다.
- **Q10 공유 JobStore 음성(`sharedStoreIsolation_`)**: Q5 뒤 `expected.peer_effect_zero` 테이블마다 Q9와 같은 모양으로 효과 0을 단언하고(메시지 `"<peer> 스케줄러 Job 무력화"`), `expected.peer_schedulers`의 각 이름에 대해 `QuartzMeta.firedTriggers(schema.db(), "<prefix>", "<peer>").isEmpty()`를 단언한다. `firedTriggers`의 한계는 Q8과 같다 — 실질 근거는 peer 효과 테이블 0 단언이다.
- **Q11 Job 실패(`jobFailure_`)**: setup이 `expected.input_table`에 오류 표식 행을 넣는다(표식 컬럼은 DDL을 보고 정한다). 대상 테이블은 바뀌지 않으므로 `awaitEffect(TARGET, …)`를 쓰지 않는다. `expected.error_table`의 행이 생길 때까지 500ms 간격으로 `schema.db().count(…)`를 보며 `<window_s>`초 리터럴 안에서 기다린 뒤, 오류 기록 `expected.error_rows`건, `expected.target_unchanged` 행 수가 setup 그대로(롤백), `expected.external_calls`의 각 호출 0건(`WireMockStubs.count`)을 단언한다.
- **Q12 실패·대조군(536b·c)**: 같은 구성(`override_args` 동일)에서 표식 유무만 다르다.
  - `failureStops_`: 표식 행 setup → `awaitEffect(TARGET, 1, …)`로 첫 시도를 본 뒤 그 시점 시도 행 수를 저장하고 `Thread.sleep(<quiet_s × 1000> 리터럴)` 뒤 행 수가 같음을 단언한다(`"추가 시도 0"`).
  - `failureControl_`: 표식 없음 → `awaitEffect(TARGET, 2, …)` + `seen - sut.baseline() >= 2` + 시도 테이블 `schema.db().count(…) >= 2`(SB2).
  - `timerSiblingStopsOnFailure_`: 표식 행 setup → 대상 첫 시도를 본 뒤 형제 효과 테이블(`expected.sibling_effect`) 행 수를 저장하고 `<quiet_s>`초 뒤 같음을 단언한다(`"형제 효과 증가 0"` — 같은 Timer 스레드가 예외로 죽음).
  - `timerSiblingControl_`: 표식 없음 → 기동 전 형제 테이블 행 수를 기준으로, `<window_s>`초 리터럴 안에서 500ms 간격으로 보며 증가분 ≥ 2를 단언한다.
  실패 쪽 테스트는 green이 정상이다(실패 동작을 관측). 대조군이 같은 구성에서 증가를 보이므로 실패 쪽의 "증가 0"이 공허하지 않다.
- **Q13 기본 스키마 불변**: F6a R5와 같이 기동 전후 `Db.count(…)`(기본 스키마) 행 수가 같음을 단언하고 메시지에 `override not effective`를 넣는다.

### 4b 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class SettleSettleJobSettleSchedulerScheduledBlackBoxTest {
    private static final String ENTRY = "settle-settle-job-settle-scheduler";                    // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("settle_result", null);

    @Test
    void quartzProperty_settleJob() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM settle_result");
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/settle-settle-job-settle-scheduler-setup.sql", J8.mapOf("TID", tid));
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    J8.listOf("--quartz.settle.cron=${FIRE_CRON_QUARTZ}"))) {                           // = expected.override_args
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 1, "settle_result 증가분");
                sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1_000, sut.fireAt().toEpochMilli() + 30_000);
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM archive_log"), "archiveSched/archive.archiveJob 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeScheduler/purge.purgeJob 무력화");
            // expected.coexisting_effect_zero 의 나머지 항목(schedA·schedB)도 같은 모양
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM settle_result"), "override not effective: 기본 스키마 행 수 변화");
    }
}
```

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "bbtg.wiremock.host:legacy-partner:8080", mode = ResourceAccessMode.READ_WRITE)   // batch-map lock_key
class MainMain4ScheduledBlackBoxTest {
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("cleanup_log", null);   // batch-map observe.target

    @Test
    void executorAgent_run() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            String stub = WireMockStubs.register("{\"request\":{\"method\":\"POST\",\"urlPath\":\"/cleanup\"},\"response\":{\"status\":200}}");
            try {
                int before = WireMockStubs.count("POST", "/cleanup");
                try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "main-main-4", schema, TARGET,
                        J8.listOf("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647", "--export.initial.ms=2147483647"))) {   // = expected.override_args
                    long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                    assertTrue(seen - sut.baseline() >= 1, "cleanup_log 증가분");
                }
                assertTrue(schema.db().count("SELECT COUNT(*) FROM cleanup_log") >= 1, "효과 행 (SB2 DB 단언)");
                assertTrue(WireMockStubs.count("POST", "/cleanup") - before >= 1, "WireMock 별칭으로 간 요청");
            } finally {
                WireMockStubs.remove(stub);
            }
        }
    }
}
```

```java
    private static final List<String> ARGS = J8.listOf("--tick.initial.ms=2147483647", "--SYNC_INITIAL_MS=2147483647",
            "--export.initial.ms=2147483647", "--bbtg.agent.period-ms=2000");                       // = expected.override_args (두 케이스 동일)

    @Test
    void failureStops_runFailTask() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/main-main-5-setup.sql", J8.mapOf("TID", tid));                 // fail_marker 표식 행 포함
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "main-main-5", schema, TARGET, ARGS)) {
                sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));
                long attempts = schema.db().count("SELECT COUNT(*) FROM fail_attempt");
                Thread.sleep(6_000);                                                                 // expected.quiet_s = 3 × 2초
                assertEquals(attempts, schema.db().count("SELECT COUNT(*) FROM fail_attempt"), "추가 시도 0 (예외로 이후 실행 중단)");
            }
        }
    }

    @Test
    void failureControl_runFailTask() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {                                          // 표식 행 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "main-main-5", schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));
                assertTrue(seen - sut.baseline() >= 2, "대조군: 표식 없으면 계속 실행");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM fail_attempt") >= 2, "시도 기록 행 (SB2 DB 단언)");
        }
    }
```

### 4b 실패 분류

| 메시지 | 분류 |
|---|---|
| `SUT startup failed (exit <code>): …`(비 Boot) · `SUT exited before effect (exit <code>): …`(Boot F7) | 환경 — 마지막 로그 50줄 (`BBTG_AGENT error=` 줄이 있으면 agent 설치 실패) |
| `SUT readiness timeout after <t>s (<kind>): …` | 시한 초과 — 첨부 스레드 덤프, `--readiness-marker`·`--readiness-timeout` 확인 |
| `agent target not registered within <t>s …` · `quartz nudge updated <n> rows …` · `SUT ready too close to fire time …` | 환경(주입 실효) — 사이트 줄·`SCHED_NAME`·`--fire-lead` |
| `override not effective: first effect at …` | 환경 |
| `override not effective: only <n> of <m> effects within <w>s …`(주기 재정의 + 일부 효과, F6a 표 참고) | 환경 |
| `resident effect not observed within …` | 시한 초과 |
| 로그의 Job·작업 예외 + 업무 단언 실패 | SUT 결함 (실패 시나리오 테스트가 아닌데 업무 단언이 깨졌을 때) |

JVM이 agent 부착 때 찍는 CDS 공유 경고 한 줄은 무해하며 진단 대상이 아니다.

## 4c: 순수 Java `main` 크론(F9, 상주형)

`inspect-batch --list`에서 `kind == "cron_main"`이고 `lifecycle == "resident"`인 진입점(`form == "F9"`)은 이 절을 따른다. 순수 Java `main`이 스스로 크론을 돈다: cron-utils 루프, cron4j `Scheduler`, 시각을 직접 비교하는 루프(hand_rolled). 테스트 모양은 4b와 같다: "setup → `startResident` → 효과 관측(기준값 대비 증가분) → 정지 → 사후 단언". 1회 실행형(`lifecycle == "terminating"`)은 `generate-batch-tests`의 4c 절을 따른다.

### 4c 사전 단계

1. **Pre-Step**: 4b 비 Boot와 같다. `mvn -q -DskipTests package` → `prepare-test-env --path . --resolve-classpath`(`runtime.json`에 `cron_libs`가 기록되고 `scheduled` 서비스가 만들어진다).
2. **agent 빌드**: batch-map `injection.mode == "agent"`가 하나라도 있으면(하드코딩 크론, 시계 이동, 동거 크론 무력화) 테스트 실행 전에 `run-scheduled-job --project-dir . --docker-compose docker/docker-compose.yml --build-agent`를 한 번 실행한다.
3. **batch-map**: 선택자는 `<main FQN>#<method>@<k>`(k = 같은 `main` 안 등록 순서, 0부터)이고 `--cron-main`으로 만든다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --cron-main "com.example.cu.ReportMain#settle@2"
   ```
   `generation: unsupported` 진입점은 만들지 않고 사유(`trigger_unavailable:`·`config_source_dynamic:`·`coexisting_conflict:`·`form_unknown:` 등)를 보고한다. 준비 신호가 없으면(`readiness_unknown:`) 4b와 같이 `--readiness-marker`·`--fire-lead`를 쓴다. 시계 이동 진입점은 `--fire-lead`가 시계 이동 lead(`agent.clock.lead_ms`)의 기준값이 된다.
4. `plan-tests --entry-kind scheduled --batch-map <batch-map>` — **케이스 id가 곧 테스트 메서드 이름이다**. `notes`에 실패 케이스를 만들지 않은 사유가 있으면 그대로 보고한다.

| 트리거 | 경로(`expected.trigger_path`) | 케이스 id |
|---|---|---|
| `cronutils.externalized`·`cron4j.externalized` | `property` — 설정값 크론을 1회 발화 값으로 재정의 | `cronProperty_<m>` |
| `cronutils.hardcoded`·`cron4j.hardcoded` | `agent` — 첫 발화만 당김 | `cronAgent_<m>` |
| `clock.externalized` (시각 비교 값이 설정) | `property` — `${FIRE_TIME}` 재정의 | `clockProperty_<m>` |
| `clock.hardcoded` (시각 비교 값이 리터럴) | `agent` — 앱 범위 클래스의 시계를 이동 | `clockShift_<m>` |
| 실패: cron4j · cron-utils caught (hardcoded) | `agent` + 주기 | `failureContinues_<m>` + `failureControl_<m>` |
| 실패: cron-utils propagates (hardcoded) · hand_rolled propagates | `agent` / 시계 이동 | `failureStops_<m>` + `failureControl_<m>` |

### 4c 생성 규칙 (F6a R1~R9, 4b Q1~Q13에 더한다)

- **C1 이름**: 테스트 클래스 `<pascal_name>ScheduledBlackBoxTest`, SQL `sql/<file_stem>-setup.sql`, `startResident`의 두 번째 인자 `"<file_stem>"`. 세 값 모두 batch-map에 저장된 값을 그대로 쓴다(선택자에서 다시 만들지 않는다 — 같은 `main`에 같은 작업 메서드의 등록이 둘이면 `-<k>` 접미가 붙는다).
- **C2 기동·관측**: `try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "<file_stem>", schema, TARGET, extraArgs))` 안에서 `awaitEffect(TARGET, <min_effects>, Duration.ofSeconds(<window_s>))` 뒤 `assertTrue(seen - sut.baseline() >= <min_effects>, …)`. `extraArgs`는 케이스 `expected.override_args`를 순서 그대로 쓴다. `window_s`는 batch-map `observe.window_s`를 넘을 수 없다 — 분 단위 방언(`${FIRE_CRON_UNIX}`·분 단위 `${FIRE_TIME}`)은 발화가 분 경계로 밀리므로 batch-map이 이미 `fire_lead_s + 90`으로 잡아 둔다.
- **C3 재정의 실효(`property` 경로)**: `cronProperty_`·`clockProperty_`는 `awaitEffect` 뒤 `sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1_000, sut.fireAt().toEpochMilli() + 30_000)`을 부른다(4b Q6의 크론 재정의와 같은 식). `fireAt`은 런처가 정한다.
- **C4 발화 값 placeholder는 런처가 치환한다**: `override_args`의 `${FIRE_CRON}`·`${FIRE_CRON_QUARTZ}`·`${FIRE_CRON_UNIX}`·`${FIRE_TIME}`는 **글자 그대로** `extraArgs`에 옮긴다. 테스트가 크론 식·시각 값을 계산하거나 `LocalTime.now()`로 만들지 않는다(분 경계 올림은 런처의 `fireAt` 계산이 맡는다). `--<key>=<값>` 토큰은 런처가 batch-map `overrides[].via`(크론·시각 키는 `overlay_file` 또는 `env`; 탐지기는 `-D`만 가능한 크론 키를 만들지 않는다)로 라우팅한다. 테스트는 이것을 `-D`로 바꾸거나 overlay를 직접 만들지 않는다. 한 엔트리의 `override_args`에 분 단위와 초 단위 placeholder를 섞지 않는다(런처가 `mixed fire placeholder units`로 거부한다 — 한 단위로 맞춰 inspect를 다시 실행한다).
- **C5 agent·시계 이동은 런처가 처리하고 테스트는 언급하지 않는다**: `cronAgent_`·`clockShift_`의 테스트 소스에 agent 경로·설정 이름·`clock.` 키·시각 값을 쓰지 않는다(`[R-F4]`). 런처가 batch-map `agent`(`sites[]`, `clock`)를 읽어 설정을 쓰고 붙이고 지운다. `cronAgent_`·`clockShift_`는 **증가분 ≥ 1만** 단언한다(원래 주기가 관측 창보다 길어도 첫 발화만 당겨지므로 정확한 횟수는 단언하지 않는다).
- **C6 시계 이동 신호**: `clockShift_`는 런처가 agent의 `BBTG_AGENT clock action=shift … fire_real_ms=<n>` 줄로 `fireAt`을 정한다. 테스트는 `assertFiredWithin`을 부르지 않는다(런처가 `[fireAt − 1s, fireAt + 30s]` 밖 관측을 `clock shift fired outside window …`로 실패시킨다).
- **C7 실패 주기 토큰**: `--bbtg.agent.period-ms=2000`은 plan-tests가 `failure*_` 케이스의 `override_args`에 넣은 경우에만 옮긴다(cron4j·cron-utils 실패·대조군 쌍, 두 케이스 동일). 성공 케이스에는 쓰지 않는다.
- **C8 동거 작업 사후 단언**: 4b Q9와 같다. 케이스 `expected.coexisting_effect_zero`의 작업마다 `startResident` 블록을 닫은 뒤 그 작업의 효과 테이블이 setup 그대로임을 단언하고 메시지에 `무력화`를 넣는다. 같은 `main`의 동거 크론 등록은 agent가 억제한다(`neutralized_by: agent`).
- **C9 기본 스키마 불변**: 기동 전후 `Db.count(…)`(기본 스키마) 행 수가 같음을 단언하고 메시지에 `override not effective`를 넣는다(F6a R5, 4b Q13).
- **C10 SB2**: 모든 테스트 메서드에 `schema.db().count(…)` 결과를 인자로 쓰는 단언이 하나 이상 있어야 한다(4b Q5).
- **C11 표식 setup은 실패 쪽만**: 표식(marker) 행이 든 `sql/<file_stem>-setup.sql`은 `failureStops_`·`failureContinues_`에만 적용한다. 성공 케이스(`cronProperty_`·`cronAgent_`·`clockProperty_`·`clockShift_`)와 대조군(`failureControl_`)에 적용하면 실패 경로로 가서 효과 행이 0이 된다. 발췌의 `Duration.ofSeconds(N)`은 fixture batch-map의 `observe.window_s` 실제 값이다 — 생성할 때는 대상 엔트리의 `observe.window_s`(`<observe.window_s>`)를 쓴다.

### 4c 실패·대조군 규칙 (REQ-536d)

`failure*_` 케이스는 같은 구성(`override_args` 동일)에서 표식 행 유무만 다르다. 표식 테이블은 setup으로 넣고, 시도 기록 테이블은 `expected.attempt_table`이다. 실패 쪽 테스트는 green이 정상이다(실패 동작을 관측).

- **`failureContinues_`** (cron4j, cron-utils caught): 표식 행 setup → `awaitEffect(TARGET, 1, …)`로 첫 시도를 본 뒤 그 시점의 시도 행 수를 저장 → `Thread.sleep(<continue_s × 1000> 리터럴)` 뒤 시도 행 수가 `additional_attempts_min`(1) 이상 늘었음을 단언한다(`"실패 뒤에도 루프 지속"`).
- **`failureStops_`**, cron-utils propagates: 같은 시작 → 첫 시도 뒤 `Thread.sleep(<quiet_s × 1000> 리터럴)` → 시도 행 수가 같음(`"추가 시도 0"`) → `sut.containerState()`가 `exited`로 시작하고 종료 코드가 0이 아님을 단언한다. 예외가 `main`을 끝낸 것이 중단의 직접 증거다.
- **`failureStops_`**, hand_rolled propagates: 표식 행 setup → 1회 발화(`property` 재정의 또는 시계 이동) → `awaitEffect(TARGET, 1, …)` 뒤 컨테이너가 `exited`가 될 때까지 500ms 간격으로 `containerState()`를 보며 `<window_s>`초 리터럴 안에서 기다리고 종료 코드 ≠ 0을 단언한다.
- **`failureControl_`**: 표식 없음 → `awaitEffect(TARGET, <min_effects>, …)` + `seen - sut.baseline() >= <min_effects>` + 시도 행 `schema.db().count(…) >= <min_effects>`(SB2). `<min_effects>`는 plan 케이스의 값이다: cron4j·cron-utils(주기 2000ms로 반복 발화)는 2, hand_rolled(루프가 1회만 발화)는 1이며 hand_rolled 대조군은 `expect_running`이라 발화 뒤 `containerState()`가 `running`으로 시작함도 단언한다. 대조군이 같은 구성에서 증가를 보이므로 실패 쪽의 "증가 0"이 공허하지 않다.
- 실패 케이스가 **없는** 경우는 `notes`에 사유가 남는다(`failure case not generated: exception handling unknown`, `failure continuation not observable for externalized <scheduler> entry (fires once)`, `failure continuation not observable for hand_rolled caught loop`, 표식 테이블 없음). 생성하지 않고 그대로 보고한다.

### 시계 이동 테스트 — 단언 금지 항목

`clockShift_`·`failure*_`(시계 이동 구성)는 agent가 `clock.scope` 안 클래스의 시계를 앞당긴다. 범위 안의 모든 코드가 이동된 시각을 본다 — 앱이 기록하는 타임스탬프(생성 시각·하트비트·로그 시각 컬럼)도 이동된 시각이다. 따라서:

- **앱이 쓴 시각 컬럼을 실제 시각(`Instant.now()`·`NOW()`·`UTC_TIMESTAMP()`·`System.currentTimeMillis()`)과 비교하는 단언을 쓰지 않는다.** 예: `created_at`이 현재 시각 ±N분 안, `started_at`이 테스트 시작 이후, 시각 컬럼 정렬로 "방금 쓴 행"을 고르는 식.
- 효과 단언은 **행 수와 값**(상태 컬럼, 금액, 키)만 쓴다. 증가분은 `seen - sut.baseline()`이고, 내용은 시각이 아닌 컬럼 조건으로 고른다.
- 시각 컬럼 자체를 검증해야 하면 시계 이동이 없는 경로(`clockProperty_`처럼 설정으로 발화하는 케이스)에서 한다.
- 이동은 SUT 프로세스 안에만 있다. 테스트 JVM·DB 서버의 시계(`NOW()`)는 실제 시각이므로, 둘을 섞어 비교하면 어긋난다. 이동 원복은 테스트 끝의 컨테이너 정지·삭제(R-F1)가 한다 — 테스트가 따로 원복하지 않는다.
- 이 규칙은 정적 검사가 아니라 생성 규칙이다. 시계 이동 설정을 테스트 소스가 직접 다루는 것은 `[R-F4]`가 막는다.

### 4c 테스트 코드 패턴 (발췌)

```java
@Tag("blackbox")
@Execution(ExecutionMode.CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class ReportMainReportScheduledBlackBoxTest {
    private static final String ENTRY = "report-main-report";                                     // batch-map file_stem
    private static final ScheduledLauncher.Effect TARGET = ScheduledLauncher.Effect.dbWrite("report_attempt", null);   // observe.target

    @Test
    void cronProperty_report() throws Exception {
        String tid = BatchLauncher.nextTid();
        long baseSchemaBefore = Db.count("SELECT COUNT(*) FROM report_attempt");
        try (TestSchema schema = TestSchema.create(tid)) {
            // report@0 은 표식 테이블이 없다 — plan 에 setup SQL 이 있을 때만 schema.db().executeFile("sql/<file_stem>-setup.sql", …)
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, ENTRY, schema, TARGET,
                    J8.listOf("--report.cron=${FIRE_CRON_UNIX}"))) {                               // = expected.override_args, placeholder 그대로
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(100));   // = observe.window_s(report@0 = 100, 넘기면 IllegalArgumentException)
                assertTrue(seen - sut.baseline() >= 1, "report_attempt 증가분");
                sut.assertFiredWithin(sut.fireAt().toEpochMilli() - 1_000, sut.fireAt().toEpochMilli() + 30_000);
            }
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "ReportMain#audit@1 무력화");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM settle_attempt"), "ReportMain#settle@2 무력화");
        }
        assertEquals(baseSchemaBefore, Db.count("SELECT COUNT(*) FROM report_attempt"), "override not effective: 기본 스키마 행 수 변화");
    }
}
```

```java
    // 클래스 ReportMainSettleScheduledBlackBoxTest (batch-map file_stem report-main-settle), TARGET = Effect.dbWrite("settle_attempt", null) (observe.target)
    @Test
    void cronAgent_settle() throws Exception {                                                    // trigger.kind = cronutils.hardcoded: 테스트는 agent 를 모른다
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {                                       // 성공 케이스: 표식 setup 없음(표식 setup 은 failure* 쪽만)
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "report-main-settle", schema, TARGET, J8.listOf())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));   // = observe.window_s(settle@2 = 30)
                assertTrue(seen - sut.baseline() >= 1, "settle_attempt 증가분 (첫 발화만 당김)");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM settle_result") >= 1, "효과 행 (SB2 DB 단언)");
            assertEquals(0, schema.db().count("SELECT COUNT(*) FROM audit_log"), "ReportMain#audit@1 무력화");
        }
    }

    // 클래스 HrMainCloseScheduledBlackBoxTest (file_stem hr-main-close), TARGET = Effect.dbWrite("hr_attempt", null) (observe.target)
    @Test
    void clockShift_close() throws Exception {                                                    // trigger.kind = clock.hardcoded: 시계 이동은 런처 몫
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {                                       // 성공 케이스: 표식 setup 없음(표식 setup 은 failure* 쪽만)
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "hr-main-close", schema, TARGET, J8.listOf())) {
                long seen = sut.awaitEffect(TARGET, 1, Duration.ofSeconds(40));   // = observe.window_s(hr close = 40)
                assertTrue(seen - sut.baseline() >= 1, "hr_attempt 증가분");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM hr_close") >= 1, "행 수만 단언한다 — 시각 컬럼을 실제 시각과 비교하지 않는다");
        }
    }
```

```java
    // 클래스 ReportMainSettleScheduledBlackBoxTest (file_stem report-main-settle), TARGET = Effect.dbWrite("settle_attempt", null)
    private static final List<String> ARGS = J8.listOf("--bbtg.agent.period-ms=2000");           // = expected.override_args (failure* 두 케이스 동일)

    @Test
    void failureStops_settle() throws Exception {                                                // cron-utils propagates
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {
            schema.db().executeFile("sql/report-main-settle-setup.sql", J8.mapOf("TID", tid));    // settle_marker 표식 행 포함
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "report-main-settle", schema, TARGET, ARGS)) {
                sut.awaitEffect(TARGET, 1, Duration.ofSeconds(30));   // = observe.window_s(settle@2 = 30)
                long attempts = schema.db().count("SELECT COUNT(*) FROM settle_attempt");
                Thread.sleep(6_000);                                                              // expected.quiet_s = 3 × 2초
                assertEquals(attempts, schema.db().count("SELECT COUNT(*) FROM settle_attempt"), "추가 시도 0 (예외로 루프 중단)");
                String state = sut.containerState();
                assertTrue(state.startsWith("exited") && !state.endsWith(" 0"), "컨테이너 종료·종료 코드 ≠ 0: " + state);
            }
        }
    }

    @Test
    void failureControl_settle() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema schema = TestSchema.create(tid)) {                                       // 표식 행 없음
            try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, "report-main-settle", schema, TARGET, ARGS)) {
                long seen = sut.awaitEffect(TARGET, 2, Duration.ofSeconds(30));   // = observe.window_s(settle@2 = 30)
                assertTrue(seen - sut.baseline() >= 2, "대조군: 표식 없으면 계속 실행");
            }
            assertTrue(schema.db().count("SELECT COUNT(*) FROM settle_attempt") >= 2, "시도 기록 행 (SB2 DB 단언)");
        }
    }
```

### 4c 실패 분류

| 메시지 | 분류 |
|---|---|
| `clock shift not effective: agent shift signal missing` | 환경 — agent 시계 이동 신호가 준비 시한 안에 없음(`--build-agent` 최신 여부, `BBTG_AGENT error=` 줄) |
| `clock shift not effective: no app-scope time read (scope=<..>)` | 환경 — 효과 0이고 `BBTG_AGENT clock first_read`가 없음: 범위(`clock.scope`)가 시각을 읽는 앱 클래스를 덮는지, 탐지의 `clock read outside app scope`를 확인 |
| `clock shift fired outside window (fireAt=<..>, observed=<..>)` | 시한 초과 — 폴링 간격(`clock.loop_sleep_ms`)·`--fire-lead`·관측 창 확인 |
| `agent target not registered within <t>s …` · `SUT ready too close to fire time …` | 환경(주입 실효) — 4b와 같음 |
| `agent suppress not applied: …` · `agent neutralization failed: …` | 환경 — 동거 크론 등록 억제 실패. 실행하지 않고 막는다 |
| `mixed fire placeholder units` | 환경 — 한 엔트리 `overrides`에 분·초 단위 placeholder가 섞임 |
| `resident effect not observed within …`(시계 이동 · `first_read` 있음) | 시한 초과 — 앱이 시각을 읽었지만 효과가 없음 |
| `SUT exited before effect …`·`SUT startup failed …` | 환경 — 마지막 로그 50줄 |
<!-- forms:end -->
