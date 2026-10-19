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
  compatibility: "Java 17+, Spring Boot 3.x, JobRunr 9.x / db-scheduler 16.x(버전 어댑터), Docker Compose, MySQL/MariaDB(PostgreSQL 은 run 스키마 없이), Maven, Gradle"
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

1. `prepare-test-env --write-ddl docker/init-db` → compose `dbjob`(+ 주입 대상이 있으면 `dbjob-isolated`)와 `04-dbscheduler-<db>.sql`
2. `inspect-batch --dbjob <lib>:<id>` (잠정) → `run-dbjob-tests --build-override`(주입 대상이 있을 때) → `run-dbjob-tests --probe-startup`
   → `inspect-batch --dbjob <lib>:<id>` 재실행(확정). `--build-override`·`--probe-startup` 은 후속 작업에서 구현됩니다.
3. 테스트 실행:

```bash
python3 $CLAUDE_PLUGIN_ROOT/skills/run-dbjob-tests/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name <p> \
  --test-classes <A,B> --base-package com.example \
  --db-url jdbc:mysql://localhost:13307/dbjobdb --db-admin-user root --db-admin-password … \
  [--db-user … --db-password …] [--wiremock-url …] [--batch-parallelism N] [--run-id X] [--no-coverage] [--include-tags diagnostic] \
  [--ready-timeout SEC] [--ready-poll-seconds S] [--skip-package] [--test-timeout SEC] \
  [--no-shared] [--keep-infra] [--prop k=v]… [--extra-sys-prop K=V]… [--server-dir D] [--test-task T | --test-cmd C] [--batch-map-dir D] [--dry-run]
```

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

## 종료 코드

0 green, 1 테스트 실패(타임아웃·실행 건수 0·공유 SUT 테스트 중 사망 포함), 3 precheck·준비 실패·예기치 않은 예외(정리 후), 4 누수, 130 중단.
우선순위는 130 > 3·1(먼저 정해진 값) > 4 이며 `common_lib.shared_sut.exit_code` 하나로 정합니다(`run-listener-tests` 와 같음).
등록되지 않은 `--adapter` id 는 exit 2.
