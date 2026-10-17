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
  compatibility: "Java, Spring Batch, Docker Compose, Maven, Gradle"
---

# run-batch-job

배치 블랙박스 테스트 실행기입니다. 테스트 코드가 `BatchLauncher`(generate-batch-tests 템플릿)로 배치를
컨테이너 단위로 실행하고, 이 스킬은 그 주변의 인프라·커버리지·정리를 맡습니다.
`server-coverage` + `run-tests` 의 배치 버전이며, 공통 로직은 `common_lib.coverage_tools` 를 재사용합니다.

## 동작 (7단계)

1. **사전 검사** — compose 의 `batch` 서비스에 `profiles: [batch]` 와 `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}` 치환이 있는지 확인합니다. 실패하면 종료 코드 3.
2. **정리 장치 설치** — SIGINT/SIGTERM 과 종료 시점에 라벨 `bbtg.run=<RUN_ID>` 컨테이너를 제거합니다.
3. **인프라 기동** — `docker compose up -d` (batch 프로파일은 뜨지 않음).
4. **패키징 + 이미지 빌드** — `mvn -q -DskipTests package`(Gradle 은 `./gradlew -q bootJar`) 후 `docker compose build batch`. `--skip-package` 로 패키징 생략.
5. **테스트 실행** — `-Dtest.batch.*` 시스템 프로퍼티(launch-argv, jacoco-opts, run-dir 등), 병렬도(`--batch-parallelism`, 기본 2 →
   `-Djunit.jupiter.execution.parallel.config.fixed.parallelism=N`), 태그(기본 `-DexcludedGroups=diagnostic`)를 넘겨 JUnit 을 실행합니다.
   결과 건수는 `parse_test_counts` 로 파싱하며, 파싱 불가(None)·0건은 실패입니다.
6. **커버리지** — 실행별 `batch-<TID>.exec` 를 `server-coverage.exec` 로 머지하고 리포트를 생성합니다. exec 0개·리포트 실패는 실패입니다.
7. **누수 검사** — 라벨 스코프로 잔존 컨테이너를 확인·제거합니다. 잔존이 있으면 종료 코드 4.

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
| `--launch -- <args>` | 테스트 없이 배치 1회 실행 (진단·수동 재현). exit code 와 stdout 꼬리 출력 |
| `--server-dir` | 머지 exec/리포트 위치 (기본 `target/server` 또는 `build/server`) |
| `--test-timeout` | 테스트 전체 타임아웃(초, 기본 1800) |
| `--skip-package` | 패키징 단계 생략 (jar 가 최신일 때) |

## 종료 코드

| 코드 | 의미 |
|---|---|
| 0 | 성공 |
| 1 | 테스트/빌드 실패, 결과 파싱 불가, 0건 실행, exec 없음, 리포트 생성 실패 |
| 3 | 사전 검사 실패 (compose 규약, JaCoCo JAR 없음) |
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
