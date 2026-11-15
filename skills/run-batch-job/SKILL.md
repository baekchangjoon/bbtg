---
name: run-batch-job
description: >
  Use when the user asks to run generated batch black-box tests and measure coverage —
  e.g. '배치 테스트 실행하고 커버리지 측정해줘', 'run the batch black-box tests'.
  Spring Batch 잡을 Docker 컨테이너로 N회 실행하는 블랙박스 테스트를 돌리고, 실행별 JaCoCo exec 를 머지해
  커버리지 리포트를 만든 뒤 컨테이너 누수를 검사합니다.
license: Apache-2.0
metadata:
  author: custom
  version: "1.0"
  compatibility: "Java 8-21 SUT (host JDK 17+), Spring Batch 4.3/5.x, Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, Docker Compose, Maven/Gradle/Ant/Eclipse"
---

# run-batch-job

배치 블랙박스 테스트 실행기입니다. 테스트 코드가 `BatchLauncher`(generate-batch-tests 템플릿)로 배치를
컨테이너 단위로 실행하고, 이 스킬은 그 주변의 인프라·커버리지·정리를 맡습니다.
`server-coverage` + `run-tests` 의 배치 버전이며, 공통 로직은 `common_lib.coverage_tools` 를 재사용합니다.
`*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` 는 `run-scheduled-job` 이 실행합니다(혼합 시 `--server-dir` 공유).

## 동작 (8단계)

1. **사전 검사** — `docker compose -f <file> config --no-interpolate --format json` 으로 정규화된 모델을 읽어 `batch` 서비스의 `profiles` 에 `batch` 가 있는지, `environment`(map·list 양식 모두)의 `JAVA_TOOL_OPTIONS` 가 `${JAVA_TOOL_OPTIONS…}` 치환형인지 확인합니다. 들여쓰기·flow/block 리스트와 무관합니다. 실패하거나 Docker/compose v2 를 쓸 수 없으면 종료 코드 3.
2. **정리 장치 설치** — SIGINT/SIGTERM 이 오면 먼저 테스트 프로세스 그룹을 종료하고, 그다음 라벨 `bbtg.run=<RUN_ID>` 컨테이너를 제거합니다. 종료 시점에도 라벨 정리를 한 번 더 합니다.
3. **실행 기록 초기화** — `batch-runs/<RUN_ID>/` 를 비웁니다(같은 `--run-id` 재사용 시 이전 기록이 summary 를 부풀리지 않게). `--launch` 모드는 비우지 않고 `launch.json` 만 갱신합니다. exec 삭제·머지는 이 run-id 의 `batch-T<RUN_ID>*.exec` 만 대상으로 합니다.
   **같은 `--run-id` 로 두 invocation 을 동시에 실행하는 것은 지원하지 않습니다** — 실행 기록 디렉터리를 invocation 마다 비우고, 컨테이너 라벨·exec 접두사·누수 정리가 모두 run-id 범위라 서로의 기록·컨테이너를 지웁니다. 동시 실행은 run-id 를 달리 주거나 생략(기본 난수)하세요.
4. **인프라 기동** — `docker compose up -d` (batch 프로파일은 뜨지 않음).
5. **패키징 + 이미지 빌드** — `mvn -q -DskipTests package`(Gradle 은 `./gradlew -q bootJar`) 후 `docker compose build batch`. `--skip-package` 로 패키징 생략. 출력 꼬리는 비밀값을 가린 뒤 보여 주고, 실패하면 종료 코드 1.
6. **테스트 실행** — `-Dtest.batch.*` 시스템 프로퍼티(launch-argv, jacoco-opts, run-dir 등), 병렬도(`--batch-parallelism`, 기본 2 →
   `-Djunit.jupiter.execution.parallel.config.fixed.parallelism=N`), 태그(기본 `-DexcludedGroups=diagnostic`)를 넘겨 JUnit 을 실행합니다.
   테스트 프로세스는 새 프로세스 그룹(`start_new_session`)으로 띄우고, `--test-timeout` 을 넘기면 그룹째 종료 → 남은 출력 회수(최대 10초, 넘으면 SIGKILL 후 10초 더, 그래도 안 되면 파이프를 닫고 경고) → 라벨 정리 → 종료 코드 1.
   결과 건수는 `parse_test_counts` 로 파싱하며, 파싱 불가(None)·0건은 실패입니다.
   `--test-cmd`(raw 모드)는 `bash -c` 로 합치기 전에 각 `-D` 프로퍼티를 `shlex.quote` 하므로 launch-argv JSON 따옴표·`${TID}`·글롭·공백 포함 비밀번호가 보존됩니다.
7. **커버리지** — 실행별 `batch-<TID>.exec` 를 `server-coverage.exec` 로 머지하고 리포트를 생성합니다. exec 0개·리포트 실패는 실패입니다.
8. **누수 검사** — 라벨 스코프로 잔존 컨테이너를 확인·제거합니다. 잔존이 있으면 종료 코드 4.

화면에 내보내는 build/test stdout·stderr 꼬리와 실행 기록(`stdout_tail`, `args`)은 비밀값 마스킹(`redact_text`)을 거칩니다 — 비밀번호·토큰류 `-D` 프로퍼티, URL 쿼리 `password=`/`pwd=`, `user:pass@` authority, 로그의 `password=`/`token=`.

## 사용법

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name myapp \
  --test-classes SettlementJobBatchBlackBoxTest --base-package com.example.settle \
  --db-url jdbc:mysql://localhost:3306/app --db-user app --db-password secret --wiremock-url http://localhost:8089
```

| 인자 | 설명 |
|---|---|
| `--project-dir`, `--docker-compose` | 대상 프로젝트, compose 파일(프로젝트 기준 경로). 필수 |
| `--project-name` | compose 프로젝트명 (소문자·`-`·`_` 로 정규화, 기본 `bbtg-<디렉터리>`) |
| `--test-classes`, `--test-task`, `--test-cmd` | 실행할 테스트와 호출 방식 (run-tests 와 동일 규칙) |
| `--base-package` | 커버리지 대상 패키지 (JaCoCo includes) |
| `--db-url/--db-user/--db-password`, `--wiremock-url` | 테스트 JVM 에 `-Dtest.*` 로 전달 |
| `--batch-parallelism N` | JUnit `fixed.parallelism` 값 (기본 2). 동시 컨테이너 수의 상한이 **아니다** — ForkJoinPool 이 막힌 스레드를 보상해 병렬도 2 에서 동시 실행 9건이 관측됐다. DB 안전성은 이 숫자가 아니라 생성 테스트의 `@ResourceLock` 이 보장한다 |
| `--run-id` | 라벨/exec 식별자 (기본 6자리 hex). **영숫자 1~10자**만 허용(위반 시 종료 코드 3) — tid 가 `T<runId><nonce 4><seq 4>` 이고 생성 테스트가 `P<tid>` 를 업무 키(예: `PARTNER_ID varchar(20)`)로 쓰기 때문 |
| `--no-coverage` | JaCoCo 주입·머지·리포트 생략 |
| `--include-tags <tag>` | 해당 태그만 실행 (`-Dgroups=`). 기본은 `diagnostic` 제외. Maven 전용 (Gradle 은 거부) |
| `--launch -- <args>` | 테스트 없이 배치 1회 실행 (진단·수동 재현). 배치의 exit code 를 그대로 종료 코드로 전파하고, stdout 꼬리 200줄(마스킹)을 출력·`batch-runs/<RUN_ID>/launch.json` 에 기록 |
| `--server-dir` | 머지 exec/리포트 위치 (기본 `target/server` 또는 `build/server`) |
| `--test-timeout` | 테스트 전체(또는 `--launch` 1회) 타임아웃(초, 기본 1800). 넘기면 프로세스 그룹 종료·라벨 정리 후 종료 코드 1 |
| `--skip-package` | 패키징 단계 생략 (jar 가 최신일 때) |

## 비밀번호 전달과 마이그레이션 (4c)

- 관리자·앱 DB 비밀번호는 테스트 명령(mvn/gradle)과 docker argv 에 싣지 않습니다. 테스트 JVM 에는 env `BBTG_DB_ADMIN_PASSWORD`(관리자, `TestSchema`)·`BBTG_DB_PASSWORD`(앱 사용자, `Db`·`BatchMeta`·`TestSchema.db()`·`ListenerEnv`·`DbJobEnv`)로만 넘기고, `-Dtest.db.admin.password`·`-Dtest.db.password` 는 보내지 않습니다. 컨테이너 안 mysql 호출은 `docker compose exec -e MYSQL_PWD db mysql …` 형태로, 값은 실행기 프로세스 env 로만 넘깁니다.
- 4c 이전에 복사한 지원 클래스(`TestSchema`·`Db`·`BatchMeta`·`ListenerEnv`·`DbJobEnv`)에는 이 env 폴백이 없습니다. 실행기는 `src/test/java` 아래의 이런 사본을 찾으면 인프라를 띄우기 전에 종료 코드 3 으로 멈추고 `<파일> predates 4c env-only secrets — regenerate tests or re-copy support classes` 를 출력합니다. 생성 스킬을 다시 실행하거나 템플릿(`skills/common_lib/java_templates/`, `skills/generate-*-tests/templates/`)을 다시 복사하세요(첫 줄 `package` 만 바꿉니다).
- 4d부터 지원 클래스 템플릿은 Java 8 소스이고 2행에 `// bbtg-support-version: 4d` 표식이 있습니다(`J8.java`·`J8Http.java` 헬퍼 포함). 실행기는 지원 클래스 이름(`run_resources.SUPPORT_CLASS_NAMES`)의 사본에서 앞 5행에 이 표식이 없으면 같은 방식으로 종료 코드 3 으로 멈추고 `<파일> predates 4d Java 8 support classes — regenerate tests or re-copy support classes` 를 출력합니다. 프로젝트가 같은 이름으로 직접 작성할 수 있는 일반 이름(`run_resources.GENERIC_SUPPORT_NAMES` = `Db`·`WireMockStubs`·`MiniJson`·`CronEval`·`TestSchema`·`SchemaDb`·`JavaSerial`)은 표식 줄을 뺀 본문에 bbtg 문구도 옛 bbtg 템플릿 지문도 없으면 프로젝트 고유 클래스로 보고 검사하지 않습니다. 그 밖의 지원 클래스 이름(`BatchLauncher`·`QuartzMeta`·`DbJobAdapter`·`J8` 등)은 내용과 무관하게 항상 표식이 있어야 합니다. 다시 복사할 때 2행 표식을 지우지 마세요.
- 그대로 두는 것: 사용자가 직접 주는 CLI 인자 `--db-password`·`--db-admin-password` 는 이 실행기 프로세스의 argv 에 남습니다(생략하면 compose `MYSQL_ROOT_PASSWORD`·`SPRING_DATASOURCE_PASSWORD` 를 읽어 argv 없이 동작합니다). prepare-test-env 가 만든 compose 의 db healthcheck(`mysqladmin … -p…`)는 컨테이너 안 명령이라 호스트 argv 에는 없지만 `docker inspect` 로 보입니다(일회용 테스트 자격 증명). HTTP 파이프라인(`run-tests`·server-coverage 의 `run_tests`)은 생성 HTTP 테스트가 `-Dtest.db.password` 를 직접 읽으므로 이번에 바꾸지 않았습니다.

## 종료 코드

| 코드 | 의미 |
|---|---|
| 0 | 성공 |
| 1 | 테스트/빌드 실패, 테스트 타임아웃, 결과 파싱 불가, 0건 실행, exec 없음, 리포트 생성 실패 |
| 3 | 사전 검사 실패 (compose 규약, `docker compose config` 실패·Docker 미가용, JaCoCo JAR 없음) |
| 4 | 컨테이너 누수 발견 (정리는 수행됨) |

## 누수 게이트

모든 배치 컨테이너는 `--name bbtg-<RUN_ID>-<TID>` 와 `--label bbtg.run=<RUN_ID>` 로 기동됩니다.
정리와 검증은 이 라벨로만 범위를 한정합니다(무차별 `docker rm` 금지). 테스트 타임아웃 시 `BatchLauncher` 가
이름으로 `docker rm -f` 를 호출하고, 실패·시그널 경로에서는 이 스킬의 정리 장치가 마지막 방어선입니다.

## `assess-mutation` 연동 (`--no-coverage`)

`--test-cmd` 에 이 스킬을 `--no-coverage` 로 넣습니다. 클린 작업 트리(생성 산출물을 커밋한 상태)에서 실행합니다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
  --file src/main/java/com/example/settle/batch/SettlementProcessor.java --method process --max-mutants 8 \
  --build-cmd "mvn -q -DskipTests package" \
  --restart-cmd "docker compose -f docker/docker-compose.yml -p <name> build batch" \
  --test-cmd "python3 $CLAUDE_PLUGIN_ROOT/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name <name> --test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package com.example.settle --db-url … --db-user … --db-password … --wiremock-url …" \
  --work-dir .
```

## 산출물

- `.bbtg/artifacts/batch-runs/<RUN_ID>/<TID>.json` — 실행별 기록 (`BatchLauncher` 가 원자적으로 기록: tid, args, exit_code, started_at, ended_at, stdout_tail, exec_bytes, container, state)
- `.bbtg/artifacts/batch-runs/<RUN_ID>/summary.json` — runs, total_seconds, avg_seconds, max_concurrency
- `<server-dir>/server-coverage.exec` + JaCoCo HTML/XML 리포트 (분석은 `assess-coverage`)

## 셀프테스트

```bash
JAVA_HOME=<JDK17+> PATH="$JAVA_HOME/bin:$PATH" python3 skills/run-batch-job/selftest.py
```

Docker 없이 실행됩니다 (가짜 `docker` 스크립트 사용). JDK 17 미만이면 Java 케이스, JaCoCo/H2 JAR 가 없으면 해당 케이스만 SKIP 됩니다.

## 비 Boot (F2, 4a)

### `--probe-forms` (사전 단계)

비 Boot(F2) 진입점의 설정 주입이 실제로 먹는지 한 번씩 실행해 확인한다. 결과는 `.bbtg/artifacts/test-env/forms-probe.json` = `{jar_sha256, resources, entries}`.

- **프로브 자원**: 스키마·계정 `bbtg_probe_<run12>_<nonce>`. 생성 전에 정리 레지스트리 `.bbtg/artifacts/test-env/probe-resources/<name>.json`에 이름을 먼저 기록하고, 정리가 끝난 자원만 지운다. 관리자 계정은 `--db-admin-user`/`--db-admin-password`(기본 root, compose `db`의 `MYSQL_ROOT_PASSWORD`).
- **비밀 보호**: 프로브 비밀번호는 argv에 나타나지 않는다(`MYSQL_PWD` 환경 변수, SQL은 stdin).
- **라벨**: 프로브 컨테이너는 `bbtg.probe=<스키마>`·`bbtg.probe.run=<RUN_ID>`를 달고 `bbtg.run`은 달지 않는다. 정리는 `bbtg.probe` 라벨만 대상으로 하며 같은 RUN_ID의 테스트 정리와 섞이지 않는다.
- **WireMock**: `/t/PROBE-<nonce>-<n>/` 접두 요청 수만 `/__admin/requests/count`로 센다. 요청 기록을 지우거나 전체를 읽지 않는다.
- **모든 종료 경로에서 정리**: 성공·실패·시그널(SIGINT/SIGTERM) 모두 `finally`에서 정리한다.
- **종료 코드**: 0 = 대상 전부 verified, 1 = 일부 미검증(결과 파일은 씀), 3 = 사전 조건(`runtime.json` 없음, 범위 밖 빌드·방언, 관리자 접속 실패, 자원 생성 실패, 허용 문자 밖 값), 4 = 프로브 자원 정리 누수, 130 = 중단.

### 테스트 실행 시 사전 검사 (`forms_precheck`, 실패 시 exit 3)

Maven·MySQL/MariaDB 범위, batch-map `probe.verified == true`와 `forms-probe.json`의 `entries[<이름>].verified == true`(둘 다), `forms-probe.json`의 `jar_sha256`(jar 내용 다이제스트, 타임스탬프 무관)와 현재 jar 일치(패키징 뒤 `compose build` 전에 한 번 더), 프로브 때의 `classpath_strategy`와 현재 일치, `batch` 서비스가 internal `bbtg-sandbox`에만 붙어 있음(`docker compose --profile batch config`와 렌더된 YAML 양쪽). 어느 하나라도 어긋나면(`override_unverified:` 포함) exit 3으로 거부한다.

**패키징 프로파일을 바꾸면 프로브가 stale이 된다**: 예를 들어 `mvn -Pshaded package`로 만든 jar로 `--probe-forms`를 실행한 뒤 테스트 실행이 기본 `mvn -q -DskipTests package`로 다시 패키징하면, jar 내용 다이제스트(`jar_sha256`)와 `classpath_strategy`(예: 실행 jar ↔ `copy_dependencies`)가 프로브 때와 달라져 사전 검사가 exit 3으로 거부한다. 프로브와 같은 프로파일로 다시 패키징하고 `--skip-package`로 실행하거나, 테스트에 쓸 패키징으로 `prepare-test-env --resolve-classpath` → `--probe-forms`를 다시 실행한다.

선택한 테스트 클래스(`--test-classes`, 패턴 포함. 비면 `src/test/java`의 파일)가 `generation: unsupported`인 batch-map의 테스트(`<Name>BatchBlackBoxTest`)이면 그 사유와 함께 exit 3이다(override 없이 원래 설정으로 돌지 않게).

비 Boot(F2) 테스트는 동시에 실행되므로, `BatchLauncher`는 실행마다 메타 게이트를 잡고 컨테이너를 띄운 뒤 그 실행의 `BATCH_JOB_EXECUTION_PARAMS` `bbtg.tid` 행이 보이거나 프로세스가 끝나면(최대 60초, 조회 오류면 바로) 놓는다. Spring Batch의 `SERIALIZABLE` JobRepository 생성 트랜잭션이 MySQL에서 동시에 돌면 `BATCH_JOB_INSTANCE` gap lock 교착으로 한쪽이 메타 없이 exit 1로 끝나기 때문이다. 생성 구간만 직렬화되고 Job 본문은 병렬 그대로다(`-Dtest.batch.meta-gate=on|off`로 강제 가능). 게이트 대기도 각 launch 시한 안에 들어가며, 시한 안에 못 잡으면 `batch meta gate wait timed out after …`로 실패한다. 메타 조회가 실패하면(DB 자격 없음·메타 테이블 없음 등) 게이트를 바로 놓고 JVM 당 한 번 `[bbtg] batch meta gate disabled: <사유>`를 stderr에 남긴다. **게이트는 테스트 JVM 안의 잠금이다** — surefire `forkCount > 1`이나 같은 DB를 쓰는 run-batch-job 두 개가 동시에 돌면 서로를 막지 못한다.

`--launch`도 비 Boot 프로젝트면 같은 사전 검사를 거친다(실패 시 exit 3, 배치 실행 없음). 통과하면 테스트 경로와 같은 주입(`JAVA_TOOL_OPTIONS` env, overlay `docker/bbtg-overlay/T<RUN_ID>LNCH0001/` 마운트 — 끝나면 지움)으로 1회 실행한다. Boot 프로젝트의 `--launch`는 그대로다.

### 실행 시 주입

`runtime.json`·batch-map을 읽어 테스트 JVM에 넘기고, `BatchLauncher`가 이를 `JAVA_TOOL_OPTIONS`(-D)로 합친다. 테스트 DB 비밀번호가 호스트 argv에 실리지 않게 jvm-props·overlay 파일 내용·비밀 리터럴은 환경 변수(`BBTG_BATCH_JVM_PROPS`·`BBTG_BATCH_OVERLAY_FILES`·`BBTG_BATCH_SECRET_VALUES`)로 넘기고, argv에는 `-Dtest.batch.overlay-dir`·`-Dtest.batch.secret-keys`(키 이름)만 둔다. `BatchLauncher`는 `docker compose run -e JAVA_TOOL_OPTIONS`(이름만)로 부르고 값은 자식 프로세스 env로 준다. `--dry-run` 출력의 `ENV JAVA_TOOL_OPTIONS=` 줄은 가려진다. 이 방식은 테스트 JVM이 테스트 명령의 환경을 상속한다고 전제한다(surefire 포크 기본 동작). 그래서 argv에 비밀이 아닌 표식 `-Dtest.batch.forms=required`를 함께 두고, 표식이 있는데 `BBTG_BATCH_JVM_PROPS`(overlay를 쓰면 `BBTG_BATCH_OVERLAY_FILES`도)가 없으면 `BatchLauncher`가 `IllegalStateException`을 던져 그 테스트가 실패한다. 이 오류가 나면 surefire `excludedEnvironmentVariables`·`environmentVariables` 설정이나 `--test-cmd`가 env를 지우는지 확인한다. `--jvm-prop KEY=VALUE`(반복 가능)로 값을 더할 수 있다. 허용 문자는 키 `[A-Za-z0-9._-]+`, 값 `[A-Za-z0-9._:/?&=%@+,-]+`이며 밖이면 exit 3이다. 비밀 값은 키 이름 패턴(`password|passwd|pwd|secret|token|credential`, URL 쿼리 포함), 비밀 role 키, 컨테이너 DB 비밀번호 리터럴로 가려진다. 4자 미만 리터럴은 값 마스킹에서 빠진다(출력 훼손 방지, 키 패턴·role 마스킹은 그대로).

### overlay 누수

`overlay_file` override는 `docker/bbtg-overlay/<tid>/`(프로브는 `PROBE-<nonce>-<n>`)를 만든다. 누수 검사는 이 디렉터리와 `leak:true` 기록을 함께 본다. 테스트가 `finally`에서 `removeOverlay`를 못 불렀으면 정리하고 exit 4로 보고한다. 정리는 이 RUN_ID의 per-tid 디렉터리만 지우고 루트 `docker/bbtg-overlay/`는 남긴다. `PROBE-*` 잔존은 프로브 소유라 지우지 않고 보고만 한다(exit 4) — 확인 뒤 직접 지운다.

## 1회 실행형 F9 (순수 Java `main`, 4c)

`kind: cron_main`이고 `lifecycle: terminating`인 batch-map의 테스트 클래스 `<pascal_name>BatchBlackBoxTest`는 이 실행기가 돌립니다(새 접미사 없음). 상주형 `cron_main`은 `*ScheduledBlackBoxTest`이므로 `run-scheduled-job`입니다. 술어는 F2와 같은 `is_terminating_nonboot`이고, F2와 달리 설정 주입이 테스트마다 `BatchLauncher.launchPlainMain`에서 일어납니다.

- **`--probe-forms`**: 1회 실행형도 대상입니다. 프로브 스키마로 한 번 실행해 그 스키마에 쓰기 ≥ 1 또는 WireMock `/t/<probe-tid>/` 요청 ≥ 1을 확인합니다(effects 종류에 맞는 쪽만 요구). 0이면 `override_unverified: one_shot overrides did not take effect`입니다. 프로브 레지스트리·`entries[<이름>].verified` 규칙·종료 코드는 F2와 같습니다.
- **사전 검사(`forms_precheck`)**: F2와 같습니다(범위·`probe.verified`·jar 다이제스트·classpath 전략·샌드박스). 1회 실행형은 DB effects가 있으면 `--db-url`(호스트에서 접속하는 MySQL/MariaDB JDBC URL — 스키마 이름 기준 `test.schema.base`와 관리자 접속 URL의 출처)이 반드시 필요하고, 관리자 비밀번호·`runtime.json` `container_db`(url·user)를 알 수 없으면 exit 3입니다(fail closed). HTTP effects만 있는 1회 실행형은 스키마를 만들지 않으므로 `--db-url`이 필요 없습니다.
- **`--launch`는 거부됩니다(exit 3)**: 1회 실행형은 테스트별 스키마와 WireMock `/t/<tid>/` 재정의가 있어야 주입할 수 있어, 원래 설정(원래 DB·외부 URL)으로 뜨지 않게 생성 테스트(`launchPlainMain`)로만 실행합니다.
- **테스트 JVM에 넘기는 값**: `-Dtest.batch.batch-map-dir`·`-Dtest.batch.runtime-json`·`-Dtest.batch.project-dir`·`-Dtest.batch.overlay-dir`(런처가 batch-map·`runtime.json`·원본 리소스를 읽는 경로와 overlay 디렉터리). DB effects가 있으면 `TestSchema`용 `-Dtest.schema.base/ddl/ddl-strategy/registry/container-url/dialect`·`-Dtest.db.admin.url/user`와 스키마 레지스트리 `batch-runs/<RUN_ID>/schemas.txt`. 관리자·앱 비밀번호는 env `BBTG_DB_ADMIN_PASSWORD`·`BBTG_DB_PASSWORD`로만 넘깁니다(위 "비밀번호 전달과 마이그레이션 (4c)").
- **누수 검사**: F2의 컨테이너·overlay 검사에 더해 이 run의 테스트 스키마(`<base>_<tid>`)를 봅니다. 정상 종료 뒤 레지스트리 잔존 ∪ `SHOW DATABASES LIKE`로 남은 스키마가 있으면 목록을 출력하고 지우지 않은 채 exit 4입니다(`TestSchema.close()` 누락 같은 teardown 결함 신호). 중단(SIGINT/SIGTERM/타임아웃) 경로에서는 레지스트리에 남은 이름만 `DROP DATABASE IF EXISTS`로 정리합니다. 시한 초과로 강제 제거한 컨테이너는 실행 기록이 `leak:true`로 남을 수 있습니다.
- **오래된 사본 거부**: `src/test/java`에 4c 이전 `TestSchema`·`Db`·`BatchMeta` 사본이 있으면 인프라를 띄우기 전에 exit 3입니다(`TestSchema`·`SchemaDb`는 `skills/common_lib/java_templates/`에서 다시 복사).
