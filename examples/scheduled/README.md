# bbtg 스케줄 배치 예제 — settle-scheduled (@Scheduled + Quartz JDBC + ShedLock + MySQL)

이 디렉토리는 bbtg 스케줄 파이프라인(`generate-scheduled-tests` → `run-scheduled-job`)을
`tests/springboot-scheduled` 샘플 프로젝트의 **진입점 6개 전부**에 실제로 실행해 얻은 고정 산출물이다.
실행일: 2026-10-18. `tests/e2e/scheduled/run_e2e.py`가 이 산출물을 스크래치 저장소에 복사해 계약(정적 검증·두 경로 실행·스키마 격리·누수·중단 정리)을 검사한다.

> 이 산출물은 "고정 산출물이 설계 계약을 만족한다"를 증명한다. B4(코드 생성)는 LLM 단계라
> "LLM이 항상 이렇게 생성한다"를 증명하지는 않는다.

> 산출물 속 로컬 절대경로는 `tools/sanitize_examples.py`로 위생 처리되어 있다 (`${HOME}`, `${WORK_DIR}`, `${TMPDIR}`, `<classpath elided>`).

> 주입 경로가 기본이고 프로퍼티 경로는 best-effort다. 주입 경로는 bbtg 오버라이드 빈 3개(`BbtgOverrideConfig`, BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`)가 SUT 컨텍스트에 들어가는 그레이박스다(호출기 `InvokeRunner`·`QuartzTriggerRunner` 는 빈이 아닌 static 헬퍼).

> 단계 라벨: Pre-Step=환경 구성(DDL·compose·빌드·오버라이드 jar·기동 프로브), B0=진입점 탐지(`inspect-batch`), B0.5=기존 테스트 자산 스캔, B1=기술 스택 탐지, B2=테스트 계획(`plan-tests`), B3=외부 호출·의존성·테스트 데이터(`find-external-calls`·`dependency-map`·`derive-test-data`), B4=테스트 코드 생성(LLM 단계), B5=정적 검증(`check-test-code`), B6=실행·커버리지·뮤테이션.

## 샘플 프로젝트

- 위치: `tests/springboot-scheduled` (Maven, Spring Boot 3.2.5, Java 17, MyBatis, Quartz 2.3.2 JDBC JobStore, ShedLock 5.13, MySQL 8)
- 진입점 (`inspect-batch --list`: `scheduled_method` 4, `quartz_job` 2)

| 진입점 | 트리거 | 경로 | 내용 |
|---|---|---|---|
| `SettleScheduler#settleDaily` | `cron = ${app.settle.cron}` (외부화) + ShedLock `settleDaily` + `@Transactional` | 주입 + 프로퍼티 | ORDERS PENDING → SETTLEMENT(×1350 KRW) INSERT, ORDERS DONE |
| `CleanupScheduler#purgeExpired` | `cron = "0 0 3 * * *"` (하드코딩) | 주입만 | ORDERS EXPIRED DELETE |
| `RateRefresher#refresh` | `fixedDelay ${app.rate.delay}`, `initialDelay ${app.rate.initial}` (결정표 (a)) | 주입 + 프로퍼티 | 외부 HTTP(`RateClient`, `settlement.rate-url`) → RATE_CACHE upsert |
| `ReportMailer#sendAsync` | `cron = ${app.report.cron}` + `@Async` | 주입 + 프로퍼티 | 500ms 뒤 REPORT('mail') INSERT |
| Quartz `settle.nightly` | `nightlyTrigger` cron `${app.quartz.cron}` | 주입 + 프로퍼티 + JDBC nudge | REPORT('nightly') INSERT |
| Quartz `health.ping` | `pingTrigger` cron `0 0 4 * * ?` (하드코딩) | 주입 + JDBC nudge | RATE_CACHE('PING') upsert |

- DDL: `db/init-schema.sql` (ORDERS, SETTLEMENT, RATE_CACHE, REPORT). ShedLock·Quartz DDL 은 `prepare-test-env --write-ddl` 이 만든다.

## 디렉토리 구성

| 경로 | 내용 |
|------|------|
| `.bbtg/references/` | `init-schema.sql` (derive-test-data·setup SQL 근거) |
| `.bbtg/artifacts/` | batch-map(6종 + index), dependency-map, test-plan, key-params, find-external-calls, test-env(`settle-scheduled.json`, `scheduled-startup.json`), test-assets, dev-stack, coverage(진입점별 assess-coverage 6개), mutation, batch-runs(최종 재측정 `ex001`) |
| `docker/` | `Dockerfile`(eclipse-temurin:17-jre + fat jar), `docker-compose.yml`(db mysql:8 `13307` `--default-time-zone=+00:00`, wiremock 3.5.4 `9091`, `scheduled`·`scheduled-inject` `profiles: [scheduled]`), `init-db/00-init-schema.sql`·`02-shedlock.sql`·`03-quartz-mysql.sql`, `bbtg-override/override.jar` + `src/`(`run-scheduled-job --build-override` 산출물) |
| `src/test/java/com/example/settle/blackbox/` | 테스트 6클래스 + 진단 `TimeoutDiagnosticTest`·`LeakDiagnosticTest`, 지원 클래스 템플릿 10종(`BatchLauncher`·`BatchMeta`·`Db`·`SchemaDb`·`TestSchema`·`ScheduledLauncher`·`InvokeLauncher`·`QuartzMeta`·`MiniJson`·`CronEval`, 첫 줄 package 만 치환) + `WireMockStubs`(1차 재사용) |
| `src/test/resources/sql/` | setup SQL 5개(`${TID}` 를 PreparedStatement 파라미터로 바인딩) + lock 모드 전용 teardown 1개. db_per_test 는 스키마 DROP 이 teardown 을 대신한다 |
| `src/test/resources/wiremock/` | 환율 스텁 2종(success 200 / unavailable 503), `urlPathPattern: "/t/${TID}/…"` |
| `lock-mode/` | `inspect-batch --scheduled … --isolation lock` 산출물(batch-map·test-plan)과 그것으로 만든 `SettleSchedulerSettleDailyLockModeScheduledBlackBoxTest` (E2E-S14 가 `src/test/java` 에 겹쳐 복사해 실행) |

`batch-runs/`·`coverage/`·`mutation/` 은 실행마다 다시 쓰이므로 `run_e2e.py` 가 스크래치 저장소의 `.gitignore` 로 추적에서 뺀다.

## 사전 요구사항

| 항목 | 내용 |
|---|---|
| Docker | Docker Engine + compose v2 (`docker compose`). 이미지 `mysql:8`, `wiremock/wiremock:3.5.4`, `eclipse-temurin:17-jre` |
| JDK 17 | `JAVA_HOME` 을 JDK 17 로 지정한다. `run-scheduled-job` 이 호스트에서 `mvn`·`java`·`javac`(`--build-override`) 를 호출한다 |
| Maven | `mvn` 이 PATH 에 있어야 한다 |
| Python | 최소 3.9 (CI 의 3.12/3.13 은 테스트 매트릭스). 분석 스킬은 `pip install -r requirements.txt`(tree-sitter, tree-sitter-java)를 설치한 Python 으로 실행한다 |
| 포트 | `13307`(MySQL), `9091`(WireMock) 이 비어 있어야 한다 |
| MySQL root | 스키마 격리(`CREATE DATABASE`/`GRANT`)에 admin 계정이 필요하다 — compose 의 `MYSQL_ROOT_PASSWORD=root_pass`, `--db-admin-user root --db-admin-password root_pass` |

작업 디렉토리는 샘플 프로젝트 복사본(스크래치 git 저장소)이다. 가장 쉬운 방법은 E2E 스크립트가 만들게 하는 것이다:

```bash
# 저장소 루트에서 — tests/springboot-scheduled + 이 디렉토리의 docker/·src/test/·.bbtg/·lock-mode/ 를 임시 디렉토리에 복사하고 git init·커밋한다
python3 tests/e2e/scheduled/run_e2e.py --case E2E-S1 --keep      # 출력의 "workspace: <경로>" 가 작업 디렉토리
```

**재현 방법 두 가지.** (1) 한 번에 재현하려면 위 E2E 스크립트가 유일한 명령이다: `python3 tests/e2e/scheduled/run_e2e.py --all --keep` (저장소 루트, Docker 필요, 약 11분). (2) 손으로 재현하려면 `tests/springboot-scheduled` **와** 이 디렉토리의 `docker/`·`src/test/`·`.bbtg/`·`lock-mode/` 를 함께 복사해야 한다. B4(테스트 코드 생성)는 LLM 단계이지 CLI 가 아니라서, 아래 "실행한 명령"만으로는 테스트 클래스·compose·Dockerfile 이 만들어지지 않기 때문이다:

```bash
# 저장소 루트에서
WORK=$(mktemp -d)/settle-scheduled
mkdir -p "$WORK" && cp -R tests/springboot-scheduled/. "$WORK"/
rm -rf "$WORK"/target "$WORK"/.bbtg
cp -R examples/scheduled/docker examples/scheduled/src examples/scheduled/.bbtg examples/scheduled/lock-mode "$WORK"/   # src/ 는 src/test 만 들어 있다
cd "$WORK" && git init -q && git add -A && git commit -q -m init
```

이 상태에서 아래 명령을 이어서 실행한다(이미 있는 산출물은 덮어쓴다). 뮤테이션 게이트는 clean 트리가 필요하다. 처음부터 새 프로젝트에 적용하는 흐름은 `skills/generate-scheduled-tests/SKILL.md` 를 따른다.

## 실행한 명령

`$CLAUDE_PLUGIN_ROOT` 는 bbtg 플러그인 루트다(clone 해서 쓰면 clone 경로, 예: `export CLAUDE_PLUGIN_ROOT=~/bbtg`). Maven 과 `run-scheduled-job` 은 `JAVA_HOME` 을 JDK 17 로 잡은 셸에서 실행했다.

```bash
# 사전 확인
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list           # scheduled_method 4, quartz_job 2
mkdir -p .bbtg/references .bbtg/artifacts && cp db/init-schema.sql .bbtg/references/

# Pre-Step
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --write-ddl docker/init-db   # 02-shedlock.sql, 03-quartz-mysql.sql + recipes.compose_scheduled
cp db/init-schema.sql docker/init-db/00-init-schema.sql
#   docker/docker-compose.yml 은 test-env JSON 의 recipes.compose_scheduled 문자열을 꺼내 쓴다 (프로젝트 이름은 .bbtg/artifacts/test-env/<이름>.json, 예제는 settle-scheduled):
python3 -c 'import json,sys; sys.stdout.write(json.load(open(sys.argv[1]))["recipes"]["compose_scheduled"])' \
  .bbtg/artifacts/test-env/settle-scheduled.json > docker/docker-compose.yml
#   docker/Dockerfile 은 예제 파일을 복사한다 (fat jar 이름만 프로젝트에 맞춘다): cp "$CLAUDE_PLUGIN_ROOT"/examples/scheduled/docker/Dockerfile docker/Dockerfile
#   src/test/resources/junit-platform.properties 는 1차와 같은 병렬 설정
mvn -q -DskipTests package
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched \
  --db-url "jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC" --db-user settle_user --db-password settle_pass \
  --db-admin-user root --db-admin-password root_pass \
  --build-override --probe-startup --batch-parallelism 4 \
  --probe-shedlock-target com.example.settle.schedule.SettleScheduler#settleDaily

# B0 — inspect-batch (진입점 6개)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --scheduled com.example.settle.schedule.SettleScheduler#settleDaily
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --scheduled com.example.settle.schedule.CleanupScheduler#purgeExpired
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --scheduled com.example.settle.schedule.RateRefresher#refresh
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --scheduled com.example.settle.schedule.ReportMailer#sendAsync
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --quartz settle.nightly
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --quartz health.ping

# B0.5 / B1
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "scheduled com.example.settle.schedule.SettleScheduler#settleDaily"
#   … CleanupScheduler#purgeExpired, RateRefresher#refresh, ReportMailer#sendAsync 동일, Quartz 는 --entry "quartz settle.nightly" / "quartz health.ping"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .

# B3 — find-external-calls → inspect-batch --external-calls (진입점 6개 모두; RateRefresher 만 url_prefix(settlement.rate-url))
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file src/main/java/com/example/settle/schedule/RateRefresher.java --method refresh --include-di-analysis
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --scheduled com.example.settle.schedule.RateRefresher#refresh \
  --external-calls .bbtg/artifacts/find-external-calls/RateRefresher_refresh.json
#   … SettleScheduler_settleDaily, CleanupScheduler_purgeExpired, ReportMailer_sendAsync, NightlyReportJob_executeInternal, HealthPingJob_execute 동일

# B2 / B3 — 진입점마다 (<stem> = settle-scheduler-settle-daily, cleanup-scheduler-purge-expired, rate-refresher-refresh,
#                       report-mailer-send-async, settle-nightly, health-ping)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind scheduled --batch-map .bbtg/artifacts/batch-map/<stem>.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind scheduled --batch-map .bbtg/artifacts/batch-map/<stem>.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --dependency-map .bbtg/artifacts/dependency-map/<stem>.md

# lock 모드 산출물 (별도 출력 디렉토리)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --scheduled com.example.settle.schedule.SettleScheduler#settleDaily --isolation lock \
  --external-calls .bbtg/artifacts/find-external-calls/SettleScheduler_settleDaily.json --output lock-mode/.bbtg/artifacts/batch-map
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind scheduled --batch-map lock-mode/.bbtg/artifacts/batch-map/settle-scheduler-settle-daily.json \
  --output lock-mode/.bbtg/artifacts/test-plan

# B5 — 클래스마다 (Quartz·진단 클래스도 같은 형식, lock 모드는 lock-mode batch-map)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile scheduled \
  --batch-map .bbtg/artifacts/batch-map/settle-scheduler-settle-daily.json \
  --java-file src/test/java/com/example/settle/blackbox/SettleSchedulerSettleDailyScheduledBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql --internal-package com.example.settle

# B6 — 실행 + 커버리지
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched \
  --test-classes SettleSchedulerSettleDailyScheduledBlackBoxTest,CleanupSchedulerPurgeExpiredScheduledBlackBoxTest,RateRefresherRefreshScheduledBlackBoxTest,ReportMailerSendAsyncScheduledBlackBoxTest,SettleNightlyQuartzBlackBoxTest,HealthPingQuartzBlackBoxTest \
  --base-package com.example.settle --db-url "jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC" --db-user settle_user --db-password settle_pass \
  --db-admin-user root --db-admin-password root_pass --wiremock-url http://localhost:9091 --batch-parallelism 4 --run-id ex001
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py --classes SettleScheduler --dependency-map .bbtg/artifacts/dependency-map/settle-scheduler-settle-daily.md
#   … CleanupScheduler / RateRefresher,RateClient / ReportMailer / NightlyReportJob / HealthPingJob — 각자의 dependency-map

# B6 — 뮤테이션 게이트 (생성 산출물 커밋 후 clean 트리, --allow-dirty 없음)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
  --file src/main/java/com/example/settle/schedule/SettleScheduler.java --method settleDaily --max-mutants 8 \
  --build-cmd "mvn -q -DskipTests package" \
  --restart-cmd "docker compose -f docker/docker-compose.yml -p bbtg-gen-sched build scheduled scheduled-inject" \
  --test-cmd "python3 $CLAUDE_PLUGIN_ROOT/skills/run-scheduled-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched --test-classes SettleSchedulerSettleDailyScheduledBlackBoxTest --no-coverage --base-package com.example.settle --db-url jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC --db-user settle_user --db-password settle_pass --db-admin-user root --db-admin-password root_pass --wiremock-url http://localhost:9091" \
  --work-dir .

# 진단 (기본 실행은 diagnostic 태그 제외)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-scheduled-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-sched \
  --test-classes SettleNightlyQuartzBlackBoxTest#quartzJdbcNudge_nightly --no-coverage --include-tags nudge \
  --base-package com.example.settle --db-url "jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC" --db-user settle_user --db-password settle_pass \
  --db-admin-user root --db-admin-password root_pass --wiremock-url http://localhost:9091

# 정리
docker compose -f docker/docker-compose.yml -p bbtg-gen-sched down -v --remove-orphans

# E2E (저장소 루트)
python3 tests/e2e/scheduled/run_e2e.py --all --keep
```

## Pre-Step 기동 프로브 (`scheduled-startup.json`)

`injection_ok=true`, `startup_seconds=1.185`, **`recommended_allowance_seconds=10`**(병렬도 4), `loader_path=/bbtg,BOOT-INF/classes,BOOT-INF/lib`,
`launcher_class=org.springframework.boot.loader.launch.PropertiesLauncher`, `grant_ok=true`, `shedlock_lock_held_ok=true`.
프로퍼티 경로 테스트의 allowance 리터럴은 `Duration.ofSeconds(10)` 이다. 병렬도 4 실행 중 컨테이너 로그의 실측 기동은 `Started SettleApplication in 5.795 seconds`(프로브 단독 1.2초의 약 5배)였고,
런처가 `fireAt = now + 10s` 로 잡은 1회 발화는 모든 실행에서 기동 뒤에 왔다(프로퍼티 경로 실패 0).

## 테스트 결과 (진입점별 케이스)

모든 클래스: `@Tag("blackbox")`, `@Execution(CONCURRENT)`, `@ResourceLock("batch:global", READ)`, 메서드마다 `TestSchema`(스키마 `settledb_<tid>`).

| 클래스 | 케이스 | 결과 |
|---|---|---|
| `SettleSchedulerSettleDailyScheduledBlackBoxTest` | 6 — happyPath_settleDaily_invoke, happyPath_settleDaily_property, noTarget_settleDaily, lockHeld_settleDaily, noInterference_settleDaily, errorPath_settleDaily_overflowRollsBack(뮤테이션 보강) | 6/6 green |
| `CleanupSchedulerPurgeExpiredScheduledBlackBoxTest` | 3 — happyPath_purgeExpired_invoke(EXPIRED 2 + PENDING 1 → 1행), noTarget_purgeExpired, noInterference_purgeExpired | 3/3 green |
| `RateRefresherRefreshScheduledBlackBoxTest` | 4 — happyPath_refresh_invoke(1350 → RATE_CACHE 1행), happyPath_refresh_property(결정표 (a)), errorPath_refresh_rate(503 → `invoke().error()`, `exceptionFqn=com.example.settle.external.RateUnavailableException`, exit 1), noInterference_refresh | 4/4 green |
| `ReportMailerSendAsyncScheduledBlackBoxTest` | 4 — happyPath_sendAsync_invoke, happyPath_sendAsync_property, asyncPath_sendAsync(`invoke().async()` + `InvokeLauncher.awaitDb`), noInterference_sendAsync | 4/4 green |
| `SettleNightlyQuartzBlackBoxTest` | 4 — quartzHappyPath_nightly_invoke, triggerStateRestored_nightly, quartzHappyPath_nightly_property, noInterference_nightly (+ `quartzJdbcNudge_nightly` `@Tag("nudge")`·`@Tag("diagnostic")`) | 4/4 green, nudge 5/5 |
| `HealthPingQuartzBlackBoxTest` | 3 — quartzHappyPath_ping_invoke, triggerStateRestored_ping, noInterference_ping (+ `quartzJdbcNudge_ping` nudge·diagnostic) | 3/3 green |
| `TimeoutDiagnosticTest` (`@Tag("diagnostic")`, 수작성) | 1 — propertyPath_timesOut: `startExact(allowance 1s)` + `awaitDb(8s)` → "스케줄 미발화 … 실측 기동 …" 을 `assertThrows` 로 확인, 컨테이너 부재 확인 | green (E2E-S8) |
| `LeakDiagnosticTest` (`@Tag("diagnostic")`, 수작성) | 1 — `TestSchema.create` 후 `drop()` 의도적 생략 | `run-scheduled-job` exit 4 + 잔존 스키마 출력 (E2E-S14) |
| `lock-mode/…/SettleSchedulerSettleDailyLockModeScheduledBlackBoxTest` | 5 — happyPath_settleDaily_invoke/property, noTarget_settleDaily, noInterference_settleDaily(공유 스키마라 호출 전후 건수 불변), lockHeld_settleDaily. `TestSchema` 미사용, 1차 static `Db`, `table:SETTLEMENT`·`table:ORDERS` READ_WRITE | 5/5 green (E2E-S14) |

- 기본 스위트 합계 **24 케이스**(진단·lock 모드 제외). 고정 기록 `--run-id ex001`(커버리지 포함, 병렬도 4): Tests run 24, Failures 0, **52초** (Fix round 1 템플릿 갱신 후 재고정; 최초 고정 42초).
- `batch-runs/ex001/summary.json`: `runs=24`, `total_seconds=233.1`, **`avg_seconds=9.7`**, **`max_concurrency=9`**(`--batch-parallelism` 은 상한이 아니다).
- 스키마 생성 평균(`TestSchema created … in Nms`): ex001 24건 평균 **853ms**(최초 고정 658ms), E2E-S6 5회 반복 평균 **737ms**(이전 실행 680ms).
- 생성 직후 첫 green 실행(B6, 커버리지 포함)은 43초였다. 그 전 두 번은 스킬 결함으로 red 였다(아래 "발견한 결함" 1~4).

## E2E 결과

`python3 tests/e2e/scheduled/run_e2e.py --all --keep` (2026-10-18, Fix round 1 후 RUN_ID `d468bf`, 전체 687초 ≤ 2400초; 이전 `7ad505` 673초). S1~S14 PASS. docs_check(루트 README·plugin.json·ci.yml)는 문서 작업 뒤 재실행해 PASS (정적 검사, Docker 불필요).

| 케이스 | REQ | 결과 |
|---|---|---|
| E2E-S1 | 118, 119, 126, 156 | PASS — 고정 산출물 세트, compose `scheduled-inject` entrypoint/loader.path/`/bbtg` 볼륨, 프로브 6필드, check-test-code scheduled 프로파일 6클래스 |
| E2E-S2 | 147, 156, 166 | PASS — 6클래스 24건 green, 진입점별 assess-coverage 6/6 PASS, 0건 실행 → exit 1 + "실행 건수 0" |
| E2E-S3 | 116, 132, 165 | PASS — 주입·프로퍼티 두 경로 green, 프로퍼티 실행 기록 `STOPPED`, 컨테이너 누수 0 |
| E2E-S4 | 168 | PASS — lockHeld: shedlock 행·업무 DB 불변 |
| E2E-S5 | 124, 129, 167 | PASS — Quartz 주입/프로퍼티 green, 트리거 상태 복원, **JDBC nudge 5/5 (flake 0%)** |
| E2E-S6 | 130, 159 | PASS — 병렬도 4 × 5회 green, `max_concurrency=9`, 잔존 스키마 0, 레지스트리 잔존 ∅, 스키마 생성 평균 737ms |
| E2E-S7 | 121, 123, 166 | PASS — 하드코딩 주입 + asyncPath |
| E2E-S8 | 115, 132 | PASS — "스케줄 미발화" + 실측 기동, 누수 0 |
| E2E-S9 | 132, 133 | PASS — SIGINT → 컨테이너 0, 레지스트리 스키마 DROP, 비0 종료 |
| E2E-S10 | 147, 160 | PASS — 1차 배치 → 스케줄, 같은 run-id·`--server-dir`, exec 1개 머지, 누수 0 |
| E2E-S11 | 117, 150, 155, 170 | PASS — 라우팅·지시서 문구 |
| E2E-S12 | 148, 152 | PASS — run_tests 50/50, selftests 17/17, compileall |
| E2E-S13 | 114, 120, 125, 158, 162 | PASS — 동거 refresh(5초) 변형에서 RATE_CACHE·REPORT 불변, 런타임 cron 가드 "관측 창 안에 발화" |
| E2E-S14 | 132, 134 | PASS — lock 모드 클래스(5건) green, `drop()` 생략 → exit 4 + 스키마 이름 출력 + 미삭제 |

케이스별 소요와 최종 실행 기록은 `.bbtg/artifacts/e2e/scheduled-<시각>.json`(저장소 루트, 추적 안 함)에 남는다.

## 커버리지 (assess-coverage, INSTRUCTION 판정 / BRANCH 병기)

진입점별 `--classes … --dependency-map .bbtg/artifacts/dependency-map/<stem>.md` (전체 출력: `.bbtg/artifacts/coverage/<stem>-assess-coverage.txt`)

| Class | 대상 메서드 | INSTRUCTION | BRANCH | 판정 |
|---|---|---|---|---|
| SettleScheduler | settleDaily | 73/73 (100.0%) | 2/2 (100.0%) | PASS |
| CleanupScheduler | purgeExpired | 6/6 (100.0%) | 분기 없음 | PASS |
| RateRefresher | refresh | 24/24 (100.0%) | 분기 없음 | PASS |
| RateClient | getRate | 35/41 (85.4%) | 2/4 (50.0%) | PASS |
| ReportMailer | sendAsync | 15/15 (100.0%) | 분기 없음 | PASS |
| NightlyReportJob | executeInternal | 13/13 (100.0%) | 분기 없음 | PASS |
| HealthPingJob | execute | 13/13 (100.0%) | 분기 없음 | PASS |

분기 0개 메서드의 100% 는 assess-coverage 가 TAUTOLOGY 로 경고한다(충분성 정보 없음 — 뮤테이션 게이트가 보완). RateClient 의 미커버 분기는 "응답 본문에 rate 없음 → RateUnavailableException" 이다.
패키지별(run-scheduled-job): settle·config·model·quartz·schedule 100.0%, external 90.3%.

## 뮤테이션 게이트 (assess-mutation, SettleScheduler.settleDaily, 표본 8)

- 1회차: **FAIL 75.0%** — KILLED 6 / SURVIVED 2, 485초. 생존: M03 `@Transactional` 제거(최고 위험 → 비율과 무관하게 FAIL), M06 `setScale(2)` → `setScale(3)`.
- 보강: `errorPath_settleDaily_overflowRollsBack` 추가 — 두 번째 주문 금액 × 1350 이 `DECIMAL(15,2)` 를 넘어 INSERT 가 실패하면(`DataIntegrityViolationException`) 첫 주문 처리까지 롤백(SETTLEMENT 0행, PENDING 2행)되어야 한다.
- 2회차(고정 기록): **PASS — 샘플 스코어 87.5%** (임계값 80%), KILLED 7 / SURVIVED 1 / INVALID 0, **531초**(뮤턴트당 약 66초). M03 은 보강 케이스가 잡았다. 종료 후 소스 원복 확인(`mutation/SettleScheduler_settleDaily.result.json`, 실행 로그 `…run.log`).
- M06 SURVIVED: `amount_usd`(소수 2자리) × 정수 1350 은 항상 소수 2자리이고 컬럼도 `DECIMAL(15,2)` 라 블랙박스로 관측할 수 없는 등가 뮤턴트로 판단했다.
- REQ-153 첫 측정: run-scheduled-job 43초 + assess-coverage 0초 + assess-mutation 485초 = **528초**(잠정 상한 2400초 이내). 보강 후 42초 + 0초 + 531초 = 573초.

## 생성 체크리스트 (manual, 요구사항명세 대응)

- [x] REQ-156: 진입점 6종 — settleDaily, purgeExpired, refresh, sendAsync, settle.nightly, health.ping 각각 테스트 클래스·SQL(필요 시 WireMock) 생성
- [x] REQ-156: `check-test-code --profile scheduled` 9클래스(6 + 진단 2 + lock 모드) exit 0 (스킬 결함 2 수정 뒤 1회 재검증; 테스트 코드 수정은 lock 모드 정리를 teardown SQL 파일로 바꾼 1건)
- [x] 트리거 선택: externalized → 주입 + 프로퍼티, hardcoded → 주입만, quartz.jdbc → 주입(+ cron 외부화면 프로퍼티) + nudge(diagnostic)
- [x] 타임아웃은 모두 `Duration.ofX(N)` 리터럴(주입 2분, allowance 10초, awaitDb 60초 = 60 + extra_await_seconds 0)
- [x] lockHeld 선점 행 SQL 은 plan-tests condition 그대로(`using_db_time=false` → `UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE`)
- [x] noInterference: `coexisting[]` 에 외부화 작업이 있는 6진입점 모두 생성(SKILL 규칙 12)
- [x] 계획에 없는 noTarget(refresh·sendAsync)은 만들지 않음 — insert 전용 대상이라 plan-tests 가 계획하지 않는다(발견한 결함 3)
- [x] `quartzJdbcNudge_nightly` 는 대상 자신의 cron 키를 `--app.quartz.cron=0 0 0 1 1 ? 2099` 로 밀어내고(규칙 4: `${FIRE_…}` 키는 테스트 값 우선) allowance 리터럴은 권장값 10초 그대로, QuartzMeta 에는 트리거 키(`settle.nightlyTrigger`)를 넘긴다 (SKILL 규칙 9)
- [x] Fix round 1: plan-tests 가 noInterference 를 계획하게 된 뒤 계획 ↔ 생성 메서드 이름이 6진입점 + lock 모드 모두 일치

### REQ-150 라우팅 수행 기록

`commands/create.md` 결정표대로 매번 `inspect-batch --list` 를 새로 실행해 판정했다 (캐시 index.json 미사용).

| 입력 | Controller? | `inspect-batch --list` | 판정 |
|---|---|---|---|
| `tests/springboot-scheduled/.../schedule/SettleScheduler.java` | 아니오 | `scheduled_method` 4·`quartz_job` 2, `SettleScheduler#settleDaily` source_file 일치 | `generate-scheduled-tests` |
| `tests/springboot-batch/.../batch/SettlementJobConfig.java` (1차) | 아니오 | `batch_job` 4·`runner` 1, `settlementJob` source_file 일치 | `generate-batch-tests` |
| 두 fixture 를 합친 스크래치 저장소(springboot-batch + springboot-scheduled `schedule/` 패키지) | 아니오 | `batch_job` 4·`runner` 1·`scheduled_method` 4 | `generate-batch-tests` → `generate-scheduled-tests` 순서, pre-step 1회 |

## 파이프라인 실행 중 발견한 결함

스킬 결함 (수정함 — 각각 별도 커밋):

1. **Quartz DDL 의 `#` 줄 주석이 TestSchema DDL 적용을 깨뜨림** (`prepare-test-env`). `tables_mysql_innodb.sql` 머리 주석의 아포스트로피("you'll")를 `Db.splitSqlStatements`(`--` 만 주석으로 인지)가 문자열 시작으로 읽어 이후 DDL 을 한 문장으로 붙였다 → 첫 실행 23/23 `SQLSyntaxError`. `write_sched_ddl` 이 `#` 줄 주석을 지우고 쓴다. (기동 프로브는 mysql CLI 로 DDL 을 적용해 이 결함을 드러내지 못했다.)
2. **check-test-code 가 db_per_test 에도 teardown SQL 을 요구** — SKILL 의 "teardown 불필요(스키마 DROP)" 와 모순, 9클래스 전부 위반. scheduled 프로파일 + db_per_test 일 때만 면제(lock 모드는 계속 요구).
3. **plan-tests**: insert 전용 대상(refresh·sendAsync)에도 `noTarget_*`(db_unchanged)를 계획 — 대상이 항상 쓰므로 기대가 거짓. 읽는 테이블이 있을 때만 만든다. 또 SKILL B2 표의 `triggerStateRestored_<job>` 이 계획에 없어 추가했다.
4. **ScheduledLauncher 중복 옵션** (`generate-scheduled-tests`). SKILL 규칙 4·예시대로 overrides 를 테스트 인자에 다시 적으면 런처가 붙인 overrides 와 겹쳐 Spring 이 `a,b` 로 합쳐 cron/Duration 이 깨졌다 → 프로퍼티 경로 4건 기동 실패("스케줄 미발화(기동 로그 없음)"). 같은 키는 테스트 인자 값 하나만 남긴다.
5. **주입 경로용 awaitDb 부재** (`generate-scheduled-tests`). asyncPath 는 awaitDb 필수인데 `awaitDb` 가 `ScheduledLauncher` 인스턴스 메서드뿐이었다 → 정적 `InvokeLauncher.awaitDb` 추가.

fixture (수정함): `AsyncConfig` 의 `applicationTaskExecutor` 만으로는 `@EnableScheduling` 이 등록한 `taskScheduler` 와 겹쳐 `@Async` 가 SimpleAsyncTaskExecutor 로 폴백했다(컨테이너 로그 "More than one TaskExecutor bean found"). 호출기 드레인이 작업을 보지 못하고 `System.exit` 가 쓰기 전에 JVM 을 끝내 asyncPath 가 REPORT 0행이었다 → bean 에 `taskExecutor` 별칭.

E2E 스크립트 (수정함): E2E-S2 가 존재하지 않는 `assess-coverage --project-dir/--server-dir` 인자로 호출해 항상 rc=2 였다 → 진입점별 `--classes`·`--dependency-map`. E2E-S10 은 두 compose 프로젝트가 같은 호스트 포트(13307·9091)를 쓰는데 스케줄 프로젝트를 띄운 채 1차를 올렸다 → 스케줄 프로젝트를 내린 뒤 1차 실행, 1차를 내린 뒤 스케줄 실행.

Fix round 1 에서 수정 (별도 커밋):

6. **런타임 가드가 하드코딩 Quartz cron 을 보지 않음** (`ScheduledLauncher.coexistingCrons`): `trigger` 가 `hardcoded` 로 끝나는 행만 골라 `quartz.jdbc` 리터럴 트리거(`health.ping` 04:00 UTC)가 빠졌다 → "리터럴 cron + 외부화 아님" 으로 필터, `cron_dialect` 전달.
7. **중복 키 "테스트 값 우선" 이 동거 무력화 인자를 조용히 지울 수 있음**: 같은 값이면 중복 제거, `${FIRE_…}`(대상 자신의 트리거) 키만 테스트 값 우선, 그 밖은 `AssertionError("동거 무력화 인자 <key> 를 테스트가 덮어씀 …")`.
8. **QuartzMeta 의 키 인자와 nudge cron 밀어내기 미문서화**: SKILL 규칙 9 를 `<quartz.trigger_key>`(Job 키 `quartz:<group.name>` 와 구분)와 `--app.quartz.cron=0 0 0 1 1 ? 2099` + 권장 allowance 로 고쳤다. 첫 고정본의 allowance 300초 우회는 없앴다.
9. **plan-tests 가 noInterference 를 계획하지 않음**(SKILL 규칙 12 와 B2 불일치), `parallel_safety.tables` 부재 시 경고 없음 → 계획·경고 추가. check-test-code 는 batch-map 이 없으면(모드 불명) teardown SQL 을 계속 요구한다.

미수정 (기록만):

10. **호출기는 빈이 아닌 `@Async` 실행기(SimpleAsyncTaskExecutor 폴백 포함)를 드레인하지 못하고, inspect-batch 도 TaskExecutor 빈 모호성을 경고하지 않는다.** 이 경우 주입 경로는 비동기 작업이 끝나기 전에 종료되고 `awaitDb` 로도 복구할 수 없다(JVM 종료). Fix round 1 에서 spec §2.3·§11 과 SKILL 한계에 기록했다.
11. **triggerStateRestored 의 빈 스키마 문제**: 테스트별 스키마는 처음에 트리거 행이 없어 "호출 전 스냅샷" 이 비어 있다 — 1회 호출로 job store 를 채운 뒤 스냅샷한다(plan-tests note·SKILL B2 표·spec §4.6 에 반영).
