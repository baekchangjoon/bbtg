---
name: run-dbjob-tests
description: >
  Use when the user asks to run generated DB-backed distributed scheduler (JobRunr / db-scheduler) black-box tests and measure coverage —
  e.g. 'DB 잡 테스트 실행하고 커버리지 측정해줘', 'run the dbjob black-box tests'.
  generate-dbjob-tests 가 만든 *DbJobBlackBoxTest 를 실행합니다. 공유 SUT 기동·준비 게이트(테이블·recurring 행·주차)·
  컨테이너/스키마 누수 검사·중단 시 정리를 맡습니다.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Java 8-21 SUT (host JDK 17+), Spring Boot 3.x (Boot 2 blocked), JobRunr 9.x / db-scheduler 16.x(버전 어댑터), Docker Compose, MySQL/MariaDB(PostgreSQL 은 run 스키마 없이), Maven/Gradle"
---

# run-dbjob-tests

DB 기반 분산 스케줄러 블랙박스 테스트 실행기입니다. 테스트는 스케줄러 테이블의 행을 당기거나 넣어서 잡을 트리거하고(`DbJobEnv`),
이 스킬은 그 주변의 공유 SUT·인프라·커버리지·정리를 맡습니다. 3a `run-listener-tests` 와 같은 골격이며 수명주기 코드는
`common_lib.shared_sut` 에 있습니다. 라이브러리별 SQL(테이블·상태·주차)은 버전 어댑터(`common_lib.dbjob_adapters`)가 만들고,
실행기 소스에는 라이브러리 리터럴이 없습니다.

격리 모드는 batch-map 의 `isolation.mode` 가 정합니다.

| 모드 | 실행 모델 |
|---|---|
| `shared_correlated`, `serialized` | 실행기가 테스트 JVM 전에 **공유 SUT** 1개(`dbjob` 서비스, 원래 entrypoint)를 run 스키마 `<base>_T<runId>dbj` 로 띄우고 준비 게이트를 통과시킨 뒤 모든 테스트가 공유합니다 |
| `isolated_instance` | 테스트가 `DbJobEnv.startInstance`(DB 경로) 또는 `DbJobEnv.invoke`(주입, `dbjob-isolated`)로 테스트마다 인스턴스를 띄웁니다. 실행기는 레지스트리·누수·정리를 맡습니다 |

## 사용 순서

순서를 바꾸지 않는다. 프로브는 잠정 batch-map이 필요하고, 확정 판정은 프로브 결과가 필요하다.

1. `prepare-test-env --write-ddl docker/init-db` → compose `dbjob`(+ 주입 대상이 있으면 `dbjob-isolated`)와 `04-dbscheduler-<db>.sql`
2. `inspect-batch --list` + 진입점마다 잠정 `inspect-batch --dbjob <lib>:<id>` → 패키징 → `--build-override`(주입 대상이 있거나 혼합 실행일 때) → `--probe-startup` → `inspect-batch --dbjob <lib>:<id>` 재판정(확정)
3. 테스트 실행

```bash
# (2) 오버라이드 jar 빌드 — 주입 대상이 있거나 1·2·3a 실행기와 함께 쓸 때
python3 $CLAUDE_PLUGIN_ROOT/skills/run-dbjob-tests/cli.py --project-dir . --docker-compose docker/docker-compose.yml \
  --project-name <p> --db-url jdbc:mysql://localhost:13307/dbjobdb --db-admin-user root --db-admin-password … --build-override

# (2) 발화 실측 — dbjob-startup.json 을 만든다
python3 $CLAUDE_PLUGIN_ROOT/skills/run-dbjob-tests/cli.py … --probe-startup [--adapter <lib>=<id>]

# (3) 테스트 실행
python3 $CLAUDE_PLUGIN_ROOT/skills/run-dbjob-tests/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <p> \
  --test-classes <A,B> --base-package com.example \
  --db-url jdbc:mysql://localhost:13307/dbjobdb --db-admin-user root --db-admin-password … \
  [--db-user … --db-password …] [--wiremock-url …] [--batch-parallelism N] [--run-id X] [--no-coverage] [--include-tags diagnostic] \
  [--ready-timeout SEC] [--ready-poll-seconds S] [--skip-package] [--test-timeout SEC] \
  [--no-shared] [--keep-infra] [--prop k=v]… [--extra-sys-prop K=V]… [--server-dir D] [--test-task T | --test-cmd C] [--batch-map-dir D] [--dry-run]
```

## 사전 작업 플래그

| 플래그 | 하는 일 |
|---|---|
| `--build-override` | 2차 오버라이드 4종 + 등록 어댑터가 지정한 주입 러너(`inject_runner`, 현재 db-scheduler 16의 `DbJobInvokeRunner`) + (3a 소스가 있으면) `ListenerIsolationConfig`를 SUT classpath로 `javac --release <SUT Java>` 컴파일해 `docker/bbtg-override/override.jar`를 만든다. `javac` 실패는 로그 마지막 40줄 + exit 3. **1·2·3a 실행기와 함께 쓰면 이 실행기를 마지막에 돌린다** — 마지막으로 빌드한 실행기의 jar가 남는다. `--javac`, `--java-release`로 컴파일러와 릴리스를 바꿀 수 있다. |
| `--probe-startup` | 별도 compose 프로젝트에서 한 번 실측하고 `.bbtg/artifacts/test-env/dbjob-startup.json`을 쓴다. batch-map(kind `db_job`)이 없으면 exit 3. 실패해도 프로브용 컨테이너·스키마는 정리한다. 프로브 중 SIGINT/SIGTERM이면 정리 후 exit 130이고, 중단된 프로브는 파일을 쓰지 않는다(이전 기록 유지). |
| `--adapter <lib>=<id>` | 강제 어댑터로 프로브한다(반복 가능). 등록되지 않은 id나 형식 오류는 exit 2. |

두 플래그를 함께 주면 빌드 뒤에 프로브를 실행한다.

### `dbjob-startup.json`

`--probe-startup`이 쓰는 파일이다. 실행기 precheck와 `inspect-batch --dbjob`이 읽는다.

| 필드 | 의미 |
|---|---|
| `startup_seconds`, `recommended_allowance_seconds` | 기동 시간, 테스트 코드에 리터럴로 쓸 allowance |
| `grant_ok`, `tables_ok` | 앱 사용자 권한, 어댑터가 요구하는 테이블 존재 |
| `failed_step` | 첫 실패 단계(`null`, `startup`, `grant`, `jar`, `inject`, `tables`, `nudge`) |
| `probe_fatal` | `startup`·`grant`·`jar`·`inject` 실패에만 true. true이면 파일을 쓰더라도 precheck가 "--probe-startup 재실행"으로 거부한다 |
| `injection_ok`, `injection_loader_ok`, `injection_override_ok`, `injection_json_ok` | 주입 폴백의 로더 레이아웃, override.jar 기동, JSON 바인딩. 실측하지 않은 항목은 `null`(`injection_skipped`에 사유)이고 `false`는 실측 실패만이다 |
| `loader_path`, `launcher_class` | 주입용 로더 설정 |
| `libs.<lib>.version`, `.adapter`, `.version_source` | jar에서 실측한 버전과 어댑터 id. 비-Boot jar면 batch-map 버전을 대신 쓰고 `version_source`에 표시 |
| `libs.<lib>.nudge_ok` | 트리거 발화 실측. `true`/`false`/`null`(미측정: `startup` 모드만 있어 발화를 가를 수 없는 경우, `nudge_skipped`에 사유) |
| `libs.<lib>.time_type`, `.far_future`, `.column_flags` | 시각 컬럼 형, 그에 맞는 먼 미래 리터럴, NOT NULL 컬럼 플래그 |
| `libs.<lib>.fire_seconds`, `.target` | 트리거부터 종단까지 걸린 시간, 프로브 대상 진입점 |
| `error`, `warning`, `teardown_error` | 실패 사유, 경고(예: 종료 코드 137), 정리 중 오류 |

`nudge_ok=false`인 라이브러리의 DB 경로 진입점은 재판정에서 `nudge_failed:` 사유의 `generation: unsupported`가 된다.

## 흐름

1. **정적 precheck** (exit 3): batch-map(kind `db_job`) 존재, 테스트 클래스 ↔ batch-map(`<pascal_name>DbJobBlackBoxTest`), 대상 진입점
   `generation == supported`, 어댑터 등록 여부, compose `dbjob`(주입 테스트가 있으면 `dbjob-isolated` + `/bbtg` 볼륨 + PropertiesLauncher +
   `override.jar`), `dbjob-startup.json`(없으면 "--probe-startup 먼저", 손상·필수 필드 누락이면 "--probe-startup 재실행"),
   batch-map `version.value` = 프로브 실측(다르면 "inspect-batch 재실행"), prepare-test-env `dbjob.present` 인데 `libs` 가 비면(어댑터 없음) 실패.
2. 기반 서비스 `db`, `wiremock` 을 `up -d --wait`. 이미 떠 있으면 손대지 않습니다.
3. **런타임 precheck**: MySQL 은 스키마 생성 권한(`CREATE DATABASE bbtg_precheck_<run>`, 실패 시 `inspect-batch --dbjob-isolation serialized` 안내),
   PostgreSQL 은 DDL 전략이 `files` 인 라이브러리의 `required_tables` 존재(`psql -tA -c`, 없으면 "볼륨 재생성(`down -v`) 또는 DDL 수동 적용").
4. 패키징 → `docker compose build dbjob [dbjob-isolated]`.
5. **공유 SUT + 준비 게이트**(공유 모드 테스트가 있을 때). 인자 = 무력화 인자 + 공유 모드 batch-map `shared_overrides[]` 합집합 +
   `shared_sut.compose_schedule_overrides`(공유 모드 맵만, 대상 자신의 `target_value` 가 다른 진입점의 비활성 값을 이김) + `--prop`.
   게이트(시한 `--ready-timeout` 기본 120초, 간격 `--ready-poll-seconds` 기본 1초)는 매 회 다음을 평가하고 미준비 항목 이름을 냅니다.

   | 항목 | 조건 |
   |---|---|
   | `container` | 컨테이너 `running` (exited 면 즉시 exit 3 + 로그 tail) |
   | `started` | 로그에 `Started … in N seconds` |
   | `tables:<t>` | 공유 모드 대상이 있는 라이브러리의 어댑터 `required_tables` (앱에 없는 라이브러리의 테이블은 기다리지 않음) |
   | `recurring:<id>` | 공유 recurring 대상 + `coexisting[]` 의 활성 recurring 행 (서버를 끈 라이브러리·프로퍼티로 비활성화한 것은 제외) |
   | `park:<n>` | 공유 recurring 대상이 아닌 recurring 행을 `far_future` 로 주차, `unparkedCount` 연속 2회 0 (SQL 오류는 0 아님) |
   | `picked:<id>` | `serialized` 재트리거 가능 recurring 대상의 행이 picked 해제(0/1/t/f/true/false 모두 해석) |

   시한을 넘기면 `준비 게이트 시한 초과` + 미준비 항목 + 로그 tail, exit 3.
6. 테스트 JVM sys prop: 1차 `test.batch.*`, 2차 `test.schema.*`·`test.db.admin.*`, `test.db.url`(= run 스키마), `test.dbjob.batch-map-dir`,
   `test.dbjob.shared.db-url`, `test.dbjob.shared.container`, `test.dbjob.service=dbjob`, `test.dbjob.inject-service=dbjob-isolated`,
   `test.dbjob.startup-allowance`(프로브 `recommended_allowance_seconds`), `test.dbjob.launcher-class`.
7. 공유 SUT 종료 보고(테스트 중 사망이면 exit 1) → `docker stop -t 10` → `docker rm` → JaCoCo 머지(공유 SUT exec `batch-T<runId>DBJS0000.exec`) →
   run 스키마 DROP → 레지스트리 `-`.
8. 누수 검사: 라벨 `bbtg.run=<RUN>` 컨테이너, 레지스트리 잔존 ∪ `SHOW DATABASES` 중 tid 형식 ∪ 정확히 `<base>_T<runId>dbj`. 남으면 exit 4(삭제 안 함).
   PostgreSQL 은 컨테이너만 봅니다.
9. SIGINT/SIGTERM/테스트 타임아웃/예기치 않은 예외: 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 스키마 DROP.

## DB 방언

| 단계 | MySQL/MariaDB | PostgreSQL |
|---|---|---|
| run 스키마 | `<base>_T<runId>dbj` 생성 | 만들지 않음 — 공유 SUT 는 compose `dbjob` 의 기본 URL |
| 호스트 URL TZ | `connectionTimeZone=UTC` | `options=-c%20TimeZone=UTC` 가 없으면 경고 후 부착 |
| 게이트·주차 SQL | `mysql … -N -B -e <sql>` | `psql -U <admin> -d <db> -tA -c <sql>` |
| `isolated_instance` | 지원 | exit 3 |
| 누수 검사 | 컨테이너 + 스키마 | 컨테이너만 |

## 테스트 출력

테스트 JVM의 stdout은 줄 단위로 실시간 출력된다(비밀값 마스킹). 긴 실행의 진행과 진단 테스트가 찍는 표지 줄(예: E2E-D12의 `BBTG_E2E_MARK ready`)을 실행이 끝나기 전에 볼 수 있다. stderr는 끝난 뒤 마지막 2000자를 출력한다.

## 비밀번호 전달과 마이그레이션 (4c)

- 관리자·앱 DB 비밀번호는 테스트 명령(mvn/gradle)과 docker argv 에 싣지 않습니다. 테스트 JVM 에는 env `BBTG_DB_ADMIN_PASSWORD`(관리자, `TestSchema`)·`BBTG_DB_PASSWORD`(앱 사용자, `Db`·`BatchMeta`·`TestSchema.db()`·`ListenerEnv`·`DbJobEnv`)로만 넘기고, `-Dtest.db.admin.password`·`-Dtest.db.password` 는 보내지 않습니다. 컨테이너 안 mysql 호출은 `docker compose exec -e MYSQL_PWD db mysql …` 형태로, 값은 실행기 프로세스 env 로만 넘깁니다.
- 4c 이전에 복사한 지원 클래스(`TestSchema`·`Db`·`BatchMeta`·`ListenerEnv`·`DbJobEnv`)에는 이 env 폴백이 없습니다. 실행기는 `src/test/java` 아래의 이런 사본을 찾으면 인프라를 띄우기 전에 종료 코드 3 으로 멈추고 `<파일> predates 4c env-only secrets — regenerate tests or re-copy support classes` 를 출력합니다. 생성 스킬을 다시 실행하거나 템플릿(`skills/common_lib/java_templates/`, `skills/generate-*-tests/templates/`)을 다시 복사하세요(첫 줄 `package` 만 바꿉니다).
- 4d부터 지원 클래스 템플릿은 Java 8 소스이고 2행에 `// bbtg-support-version: 4d` 표식이 있습니다(`J8.java`·`J8Http.java` 헬퍼 포함). 실행기는 지원 클래스 이름(`run_resources.SUPPORT_CLASS_NAMES`)의 사본에서 앞 5행에 이 표식이 없으면 같은 방식으로 종료 코드 3 으로 멈추고 `<파일> predates 4d Java 8 support classes — regenerate tests or re-copy support classes` 를 출력합니다. 프로젝트가 같은 이름으로 직접 작성할 수 있는 일반 이름(`run_resources.GENERIC_SUPPORT_NAMES` = `Db`·`WireMockStubs`·`MiniJson`·`CronEval`·`TestSchema`·`SchemaDb`·`JavaSerial`)은 표식 줄을 뺀 본문에 bbtg 문구도 옛 bbtg 템플릿 지문도 없으면 프로젝트 고유 클래스로 보고 검사하지 않습니다. 그 밖의 지원 클래스 이름(`BatchLauncher`·`QuartzMeta`·`DbJobAdapter`·`J8` 등)은 내용과 무관하게 항상 표식이 있어야 합니다. 다시 복사할 때 2행 표식을 지우지 마세요.
- 그대로 두는 것: 사용자가 직접 주는 CLI 인자 `--db-password`·`--db-admin-password` 는 이 실행기 프로세스의 argv 에 남습니다(생략하면 compose `MYSQL_ROOT_PASSWORD`·`SPRING_DATASOURCE_PASSWORD` 를 읽어 argv 없이 동작합니다). prepare-test-env 가 만든 compose 의 db healthcheck(`mysqladmin … -p…`)는 컨테이너 안 명령이라 호스트 argv 에는 없지만 `docker inspect` 로 보입니다(일회용 테스트 자격 증명). HTTP 파이프라인(`run-tests`·server-coverage 의 `run_tests`)은 생성 HTTP 테스트가 `-Dtest.db.password` 를 직접 읽으므로 이번에 바꾸지 않았습니다.

## 종료 코드

0 green, 1 테스트 실패(타임아웃·실행 건수 0·공유 SUT 테스트 중 사망 포함), 3 precheck·준비 게이트·프로브·`--build-override` 실패·예기치 않은 예외(정리 후), 4 누수, 130 중단.
우선순위는 130 > 3·1(먼저 정해진 값) > 4 이며 `common_lib.shared_sut.exit_code` 하나로 정합니다(`run-listener-tests` 와 같음).
등록되지 않은 `--adapter` id 는 exit 2.
