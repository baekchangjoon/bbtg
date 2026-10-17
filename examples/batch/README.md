# bbtg 배치 예제 — settle-batch (Spring Batch 5.1 + MyBatis + MySQL)

이 디렉토리는 bbtg v1.2.0 배치 파이프라인(`generate-batch-tests` → `run-batch-job`)을
`tests/springboot-batch` 샘플 프로젝트의 **진입점 5개 전부**에 실제로 실행해 얻은 고정 산출물이다.
실행일: 2026-10-17. `tests/e2e/batch/run_e2e.py`가 이 산출물을 스크래치 저장소에 복사해 계약(정적 검증·실행·격리·누수)을 검사한다.

> 이 산출물은 "고정 산출물이 설계 계약을 만족한다"를 증명한다. B4(코드 생성)는 LLM 단계라
> "LLM이 항상 이렇게 생성한다"를 증명하지는 않는다.

> 산출물 속 로컬 절대경로는 `tools/sanitize_examples.py`로 위생 처리되어 있다 (`${HOME}`, `${WORK_DIR}`, `<classpath elided>`).

## 샘플 프로젝트

- 위치: `tests/springboot-batch` (Maven, Spring Boot 3.2.5, Spring Batch 5.1.1, Java 17, MyBatis, MySQL 8)
- 진입점 (`inspect-batch --list`)

| 진입점 | 내용 | `parallel_safety` | identity_param |
|---|---|---|---|
| `settlementJob` | `partnerId` 파티션의 PAID 주문을 환율(외부 HTTP `RateClient`)로 정산해 SETTLEMENT 에 INSERT. `RateUnavailableException` skip(한도 10) | `partitioned(partnerId)` | `bbtg.tid` 주입 |
| `fullScanJob` | ORDERS 전체 PENDING → EXPIRED | `shared_scan` | `bbtg.tid` 주입 |
| `strictJob` | 기준일 LEDGER 마감. validator 가 미지정 키 거부(required `asOfDate`, optional `dryRun`) | `shared_scan` | `asOfDate` 고유화 (injected=false) |
| `legacyJob` | 커스텀 Reader 로 LEGACY → MIGRATED | 원판정 `unknown` → `--parallel-override shared_scan` | `bbtg.tid` 주입 |
| `PurgeRunner` | `--mode=purge|dry-run`, 그 외 exit 2 (`ExitCodeGenerator`) | `shared_scan`(tables 미탐지) | 없음 (업무 테이블로 판정) |

- DDL: `db/init-schema.sql` (ORDERS, PARTNER, SETTLEMENT, LEDGER). Spring Batch 메타 스키마는 포함하지 않는다(provisioning 대상).

## 디렉토리 구성

| 경로 | 내용 |
|------|------|
| `.bbtg/references/` | `init-schema.sql` (derive-test-data·setup SQL 근거) |
| `.bbtg/artifacts/` | batch-map(5종 + index), dependency-map, test-plan, key-params, find-external-calls, test-env, test-assets, dev-stack, coverage, mutation, batch-runs(최종 산출물 재측정 `ex002`) |
| `docker/` | `Dockerfile`(eclipse-temurin:17-jre + fat jar), `docker-compose.yml`(db mysql:8 `13307`, wiremock 3.5.4 `9091`, batch `profiles: [batch]`), `init-db/00-init-schema.sql`, `init-db/01-spring-batch-schema.sql`(spring-batch-core 5.1.1 `schema-mysql.sql`) |
| `src/test/java/com/example/settle/blackbox/` | 테스트 5종 + `TimeoutDiagnosticTest`, 지원 클래스 `BatchLauncher`·`BatchMeta`(템플릿), `Db`, `WireMockStubs` |
| `src/test/resources/sql/` | Job 별 setup/teardown SQL 13개 (`${PARTNER_ID}`, `${TID}`, `${AS_OF}` 를 PreparedStatement 파라미터로 바인딩) |
| `src/test/resources/wiremock/` | 환율 스텁 4종 (success / unavailable(503, `ref` 쿼리 매칭, priority 1) / bad-request(400) / slow(10s, 진단 전용)), 모두 `urlPathPattern: "/t/${TID}/…"` |
| `src/test/resources/junit-platform.properties` | 병렬 활성화 (병렬도는 `run-batch-job` 이 `-D` 로 덮어쓴다) |

`coverage/`·`batch-runs/` 는 아래 B6 명령을 최종 산출물(이 디렉토리)에 다시 실행해 얻은 기록이다(`--run-id ex002`, 최종 리뷰 fix 라운드 후 재고정). `mutation/` 은 그 전 기록(`ex001`)이다.
`run_e2e.py` 는 스크래치 저장소의 `.gitignore` 에 이 런타임 산출물과 `docker/jacoco-*`·`batch-output` 을 넣어 추적하지 않는다 —
재측정이 추적 파일을 덮어써 E2E-B6 의 소스 복원 검사(`status --porcelain`)가 더러워지지 않게 하기 위해서다.

## 사전 요구사항

| 항목 | 내용 |
|---|---|
| Docker | Docker Engine + compose v2 (`docker compose`). db(mysql:8)·wiremock·batch 컨테이너를 띄운다 |
| JDK 17 | `JAVA_HOME` 을 JDK 17 로 지정한다. `run-batch-job` 이 호스트에서 `mvn`·`java` 를 호출한다 |
| Maven | `mvn` 이 PATH 에 있어야 한다 (`mvn package` 가 fat jar 를 만든다) |
| Python | 3.9 이상. 분석 스킬은 `pip install -r requirements.txt`(tree-sitter, tree-sitter-java)를 설치한 Python 으로 실행한다 |
| 포트 | `13307`(MySQL), `9091`(WireMock) 이 비어 있어야 한다 |

작업 디렉토리는 샘플 프로젝트 복사본(스크래치 git 저장소)이다. 가장 쉬운 방법은 E2E 스크립트가 만들게 하는 것이다:

```bash
# 저장소 루트에서 — tests/springboot-batch + 이 디렉토리의 docker/·src/test/·.bbtg/ 를 임시 디렉토리에 복사하고 git init·커밋한다
python3 tests/e2e/batch/run_e2e.py --case E2E-B1 --keep      # 출력의 "workspace: <경로>" 가 작업 디렉토리
```

직접 만들려면 `tests/springboot-batch` 를 새 디렉토리에 복사하고(`target/`·`.bbtg/` 제외), 이 디렉토리의 `docker/`·`src/test/`·`.bbtg/` 를
그 위에 덮어쓴 뒤 `git init && git add -A && git commit -m init` 한다. 뮤테이션 게이트는 clean 트리가 필요하다.

## 실행한 명령

`$CLAUDE_PLUGIN_ROOT` 는 bbtg 플러그인 루트다. 저장소를 clone 해서 쓰는 경우 `$CLAUDE_PLUGIN_ROOT/skills/<x>/cli.py` 는
clone 경로의 `skills/<x>/cli.py` 와 같다 (예: `export CLAUDE_PLUGIN_ROOT=~/bbtg`). 작업 디렉토리는 위 스크래치 git 저장소다.
분석 스킬은 `tree-sitter`, `tree-sitter-java` 가 설치된 Python 으로 실행했다. Maven 과 `run-batch-job` 은
`JAVA_HOME` 을 JDK 17 로 잡은 셸에서 실행했다(`run-batch-job` 이 내부에서 `mvn` 을 호출한다).

```bash
# Pre-Step
mkdir -p .bbtg/references .bbtg/artifacts && cp db/init-schema.sql .bbtg/references/
python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path .      # batch.schema_init.provision_required=true
cp db/init-schema.sql docker/init-db/00-init-schema.sql
mvn -q -DskipTests package          # spring-batch-core jar 를 ~/.m2 로 내려받으므로 아래 unzip 보다 먼저 실행한다
unzip -p ~/.m2/repository/org/springframework/batch/spring-batch-core/5.1.1/spring-batch-core-5.1.1.jar \
  org/springframework/batch/core/schema-mysql.sql > docker/init-db/01-spring-batch-schema.sql
docker compose -f docker/docker-compose.yml -p bbtg-gen up -d db wiremock && docker compose -f docker/docker-compose.yml -p bbtg-gen build batch

# B0 — inspect-batch
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job fullScanJob
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job strictJob
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job legacyJob --parallel-override shared_scan
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --runner com.example.settle.runner.PurgeRunner

# B0.5 / B1 — 진입점 5개 각각
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "batch settlementJob"   # fullScanJob, strictJob, legacyJob 동일
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "runner PurgeRunner"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .

# B2 — plan-tests (Runner 도 --entry-kind batch; fullScanJob 은 대체 계획 + note, 아래 '발견 사항' 4 참조)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind batch --batch-map .bbtg/artifacts/batch-map/settlementJob.json
#   … strictJob / legacyJob / PurgeRunner / fullScanJob 동일

# B3 — dependency-map → (find-external-calls → inspect-batch --external-calls) ∥ derive-test-data
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind batch --batch-map .bbtg/artifacts/batch-map/settlementJob.json
python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind runner --batch-map .bbtg/artifacts/batch-map/PurgeRunner.json
#   … fullScanJob / strictJob / legacyJob 동일 (--entry-kind batch)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/find-external-calls/cli.py --file src/main/java/com/example/settle/batch/SettlementProcessor.java --method process --include-di-analysis
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --job settlementJob \
  --external-calls .bbtg/artifacts/find-external-calls/SettlementProcessor_process.json      # → external_isolation=url_prefix(settlement.rate-url)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py --dependency-map .bbtg/artifacts/dependency-map/settlementJob.md
#   … 5개 진입점 모두

# B5 — 클래스마다 (PurgeRunner 는 --wiremock-dir/--sql-dir 없이)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile batch \
  --batch-map .bbtg/artifacts/batch-map/settlementJob.json \
  --java-file src/test/java/com/example/settle/blackbox/SettlementJobBatchBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql --internal-package com.example.settle

# B6 — 실행 + 커버리지 (fresh DB)
docker compose -f docker/docker-compose.yml -p bbtg-gen down -v --remove-orphans
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen \
  --test-classes SettlementJobBatchBlackBoxTest,FullScanJobBatchBlackBoxTest,StrictJobBatchBlackBoxTest,LegacyJobBatchBlackBoxTest \
  --base-package com.example.settle --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password settle_pass \
  --wiremock-url http://localhost:9091 --run-id ex002
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-coverage/cli.py --classes SettlementProcessor,RateClient \
  --dependency-map .bbtg/artifacts/dependency-map/settlementJob.md

# B6 — 뮤테이션 게이트 (생성 산출물 커밋 후 clean 트리, --allow-dirty 없음)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/assess-mutation/cli.py run \
  --file src/main/java/com/example/settle/batch/SettlementProcessor.java --method process --max-mutants 8 \
  --build-cmd "mvn -q -DskipTests package" \
  --restart-cmd "docker compose -f docker/docker-compose.yml -p bbtg-gen build batch" \
  --test-cmd "python3 $CLAUDE_PLUGIN_ROOT/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen --test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package com.example.settle --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password settle_pass --wiremock-url http://localhost:9091" \
  --work-dir .

# Runner·진단 (기본 실행은 diagnostic 태그 제외)
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen \
  --test-classes PurgeRunnerRunBlackBoxTest --no-coverage \
  --base-package com.example.settle --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password settle_pass \
  --wiremock-url http://localhost:9091
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-batch-job/cli.py --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen \
  --test-classes TimeoutDiagnosticTest --no-coverage --include-tags diagnostic \
  --base-package com.example.settle --db-url jdbc:mysql://localhost:13307/settledb --db-user settle_user --db-password settle_pass \
  --wiremock-url http://localhost:9091          # 의도적으로 실패(타임아웃)하는 진단 테스트

# 정리
docker compose -f docker/docker-compose.yml -p bbtg-gen down -v --remove-orphans

# E2E (저장소 루트)
python3 tests/e2e/batch/run_e2e.py --all --keep
```

## 테스트 결과 (Job 별 케이스)

| 클래스 | 락 | 케이스 | 결과 |
|---|---|---|---|
| `SettlementJobBatchBlackBoxTest` | `batch:global`·`table:ORDERS`·`table:PARTNER`·`table:SETTLEMENT` READ | 10 — happyPath ×4(paidOrders_settled, highAmount_feeApplied, lowAmount_noFee, otherPartnerFiltered), skipPath ×2(withinLimit, overLimit), errorPath ×3(missingPartnerId — NOT_LAUNCHED, partnerNotRegistered_highAmount, rateBadRequest), invalidInput_emptyPartnerId | 10/10 green |
| `FullScanJobBatchBlackBoxTest` | `batch:global` READ + `table:ORDERS` READ_WRITE | 2 — pendingExpired, noPending_zeroWrite | 2/2 green |
| `StrictJobBatchBlackBoxTest` | `batch:global` READ + `table:LEDGER` READ_WRITE | 3 — closesOpenLedgers, negativeBalance_fails, invalidInput_missingAsOfDate(NOT_LAUNCHED) | 3/3 green |
| `LegacyJobBatchBlackBoxTest` | `batch:global` READ + `table:ORDERS` READ_WRITE | 1 — legacyMigrated | 1/1 green |
| `PurgeRunnerRunBlackBoxTest` | `batch:global`·`table:ORDERS` READ_WRITE (batch-map `tables: []` → 전역 배제) | 3 — purge_deletesExpired, dryRun_deletesNothing, unknownMode_exit2_ordersUnchanged | 3/3 green |
| `TimeoutDiagnosticTest` (`@Tag("diagnostic")`) | settlement 와 동일 | 1 — 5초 타임아웃 → "batch timeout" + 컨테이너 부재 확인 후 **의도적으로 실패** | 기대대로 red |

- 고정 기록(`--run-id ex002`, 커버리지 포함, 병렬도 2, fresh DB): Tests run 16, Failures 0, 배치 실행 16회(exit 0 14회, exit 1 2회 = validator 거부 NOT_LAUNCHED 2건), 38초. 생성 직후 첫 실행도 수정 루프 0회로 green 이었다.
- `batch-runs/ex002/summary.json`: `runs=16`, `total_seconds=104.4`, **`avg_seconds=6.5`**, **`max_concurrency=9`**. 실행 기록 디렉터리는 invocation 마다 비워지므로(같은 run-id 재사용 시 누적 없음) 이 수치는 이 1회 실행만의 값이다.
- 실패 Job(skip 한도 초과·4xx·수수료율 null)의 exit code 는 0 이었다 — `exit_code.generator=none` 판정과 일치하므로 Job 테스트는 exit code 를 COMPLETED 의 보조 단언으로만 쓴다. validator 거부는 exit 1 이지만 단언하지 않는다.

## E2E 결과 (`python3 tests/e2e/batch/run_e2e.py --all --keep`, 2026-10-17, RUN_ID `203614`, 최종 리뷰 fix 라운드 2 후)

| 케이스 | REQ | 결과 |
|---|---|---|
| E2E-B1 | 018, 019 | PASS — 고정 산출물 세트 + check-test-code batch 프로파일 5클래스 (`batch:global` 전역 락 포함) |
| E2E-B2 | 021, 022, 025, 026, 031, 039, 050, 051 | PASS — 4 Job 클래스 green, assess-coverage 2/2 PASS, 0건 실행 → EXIT_TESTS(1) + "실행 건수 0" |
| E2E-B3 | 021, 027, 036 | PASS — 5클래스 병렬도 4로 5회 반복 green, max_concurrency=8 |
| E2E-B4 | 020 | PASS — fullScanJob(2회)/settlementJob(10회) 실행 구간 비중첩 |
| E2E-B5 | 023 | PASS — Runner 3건 |
| E2E-B6 | 035, 053 | PASS — 뮤테이션 verdict PASS, 소스 복원(git clean), **239초** ≤ 2400 |
| E2E-B7 | 029 | PASS — 누수 0 |
| E2E-B8 | 037 | PASS — run_tests 40/40, selftests 15/15, compileall |
| E2E-B9 | 028 | PASS — "batch timeout" 실패 + 컨테이너 제거 |
| E2E-B10 | 045 | PASS — 컨테이너 관측 후 SIGINT → 프로세스 그룹 종료·정리 + 비0 종료, 누수 0 |
| E2E-B11 | 033 | PASS |
| E2E-B12 | 006, 034 | PASS |
| E2E-B13 | 032, 039 | PASS — 메타 스키마 제거 시 "메타 미기록" 실패 (waited 8~13ms, ≤ 11초) |
| E2E-B14 | 024 | PASS |
| docs_check | 040, 024 | PASS |

실행 기록 디렉터리(`batch-runs/<RUN_ID>/`)는 run-batch-job invocation 마다 비워지므로 E2E 스크래치의 summary.json 은 마지막
invocation(B13)만 담는다 — 케이스별 동시 실행도는 위 표(B3 `max_concurrency=8`)로 본다. 요구사항 추적 매트릭스
(`docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md`)는 대상 REQ 기준 100% green 이다.

## 커버리지 (assess-coverage, INSTRUCTION 판정 / BRANCH 병기)

`--classes SettlementProcessor,RateClient --dependency-map .bbtg/artifacts/dependency-map/settlementJob.md` (전체 출력: `.bbtg/artifacts/coverage/settlementJob-assess-coverage.txt`)

| Class | 대상 메서드 | INSTRUCTION | BRANCH | 판정 |
|---|---|---|---|---|
| SettlementProcessor | process | 72/72 (100.0%) | 4/4 (100.0%) | PASS |
| RateClient | getRate | 36/42 (85.7%) | 2/4 (50.0%) | PASS |

RateClient 의 미커버 분기는 "응답 본문에 rate 없음(빈 본문) → RateUnavailableException" 이다.
패키지별(run-batch-job): batch 100.0%, external 87.5%, model 96.1%, runner 24.6%(Runner 는 커버리지 실행 대상 클래스에 포함하지 않았다).

## 뮤테이션 게이트 (assess-mutation, SettlementProcessor.process, 표본 8)

- 결과: **PASS — 샘플 스코어 85.7%** (임계값 80%), KILLED 6 / SURVIVED 1 / INVALID 1 (분모 7, 계획 8), 소요 235.3초(뮤턴트당 약 29초), `mutants_executed=8`. 종료 후 소스 원복 확인(`mutation/SettlementProcessor_process.result.json`).
- M01 INVALID: `findFeeRate` 대입 제거 → 컴파일 불가.
- M07 SURVIVED: `setScale(2)` → `setScale(3)`. SETTLEMENT.AMOUNT_KRW 가 `decimal(15,2)` 라 저장 시 다시 2자리로 반올림되어 블랙박스로 관측할 수 없는 등가 뮤턴트로 판단했다.
- REQ-053 첫 측정(생성 직후): run-batch-job 39초 + assess-coverage 0초 + assess-mutation 240초 = **279초** (잠정 상한 2400초 이내, 개정 불필요). 고정 기록 재측정: 37초 + 0초 + 235초 = 272초. E2E-B6: 235초(최종 리뷰 fix 라운드 2 후 239초).

## 생성 체크리스트 (manual, 요구사항명세 대응)

- [x] REQ-018: 진입점 5개 생성 — settlementJob, fullScanJob, strictJob, legacyJob, PurgeRunner 각각 테스트 클래스·SQL(필요 시 WireMock) 생성
- [x] REQ-019: `check-test-code --profile batch` 6개 클래스 모두 1회차 exit 0 (violations 0, warnings 0)
- [x] REQ-020: 락은 batch-map `parallel_safety.verdict` 기준 (partitioned → READ, shared_scan → READ_WRITE). strictJob 은 inspect-batch 가 shared_scan 으로 판정해 `table:LEDGER` READ_WRITE (brief 의 READ 와 다르며 batch-map 판정을 따랐다)
- [x] REQ-021: tid 는 모두 `BatchLauncher.nextTid()` 로 발급, 파티션 키 `P<tid>`·WireMock `/t/<tid>`·SQL `${TID}` 에 같은 값 사용
- [x] REQ-023: Runner happy / dry-run / error(exit 2 + ORDERS 전체 건수 불변)
- [x] REQ-028: 타임아웃은 `launch(…, Duration.ofX(N))` 리터럴, TimeoutDiagnosticTest 는 diagnostic 태그로 기본 제외
- [x] REQ-033: strictJob 은 `bbtg.tid` 를 쓰지 않고 `findExecutionByParam("strictJob", "asOfDate", …)` 로 식별
- [x] REQ-034: legacyJob `--parallel-override shared_scan` 기록(`parallel_safety.override.by=user`)
- [x] REQ-024: 슬래시 커맨드 라우팅 수동 수행 (아래)

### REQ-024 라우팅 수행 기록

`commands/create.md` 결정표대로 매번 `inspect-batch --list` 를 새로 실행해 판정했다 (캐시 index.json 미사용).

| 입력 파일 | Controller? | `inspect-batch --list` 등재? | 판정 |
|---|---|---|---|
| `tests/springboot-batch/.../batch/SettlementJobConfig.java` | 아니오 | 예 (`batch_job settlementJob`, source_file 일치) | `generate-batch-tests` |
| `tests/springboot-mybatis/.../controller/OrderController.java` | 예 (`@RestController`) | 아니오 (`--list` → "배치 진입점 없음", exit 2) | `generate-tests` |
| `tests/springboot-batch/.../model/Order.java` | 아니오 | 아니오 (등재 5건에 없음) | 사용자에게 어느 파이프라인을 쓸지 확인 질문 |

## 파이프라인 실행 중 발견한 사항

스킬 결함 (수정함 — 각각 별도 커밋):

1. **같은 `--run-id` 재실행 시 tid 충돌** (`generate-batch-tests` 템플릿 `BatchLauncher.nextTid`). tid 가 `T<runId><seq>` 라 같은 RUN_ID 로 run-batch-job 을 다시 돌리면(E2E 는 모든 케이스가 RUN_ID 를 공유하고 DB 를 유지한다) 이전 실행과 identity 값이 겹쳐 16건 중 9건이 "식별 중복"·COMPLETED 인스턴스 재사용으로 실패했다. JVM 기동 시각 nonce(base36 4자리)를 tid 에 넣었다.
2. **메타 스키마 부재가 "메타 미기록"으로 보고되지 않음** (`BatchMeta`). BATCH_* 테이블이 없으면 SQLSyntaxErrorException 으로 실패해 SKILL.md 진단 힌트 ②·E2E-B13 의 기대 메시지와 달랐다. SQLState 42S02/42S04(H2 빈 DB)/42P01 을 "메타 미기록" AssertionError 로 변환했다.
3. **`assess-mutation` 출력에 `verdict`/`mutants_executed` 판독 키 없음.** REQ-035 수용기준과 E2E-B6 정규식이 요구하는 키를 결과 JSON 과 stdout 에 추가했다.

E2E 스크립트 (수정함): `surefire_counts` 가 첫 "Tests run" 매치를 읽어, 병렬 실행 시 클래스별 줄(건수가 다른 클래스와 섞여 출력됨)을 집계로 오인했다 → 마지막 매치(Results 집계)를 읽게 했다. E2E-B2 의 커버리지 판정은 `"FAIL" not in stdout` 이었는데 assess-coverage 는 통과해도
"Overall: 2/2 PASS, 0/2 FAIL" 을 출력하므로 항상 실패했다 → rc 0 + "N/N PASS, 0/N FAIL" 로 판정한다. E2E-B10 은 고정 `sleep(45)` 동안
실행이 끝나 버려(rc=0) 실패했다 → 배치 컨테이너가 실제로 뜰 때까지 최대 180초 폴링한 뒤 SIGINT 를 보낸다. docker 사전검사·leak returncode 검사도 추가했다.

스킬 결함 (미수정, 기록만):

4. **`plan-tests` 가 fullScanJob 에서 rc=1** ("batch-map 에 사용자 코드 시작 메서드가 없습니다"). reader/writer 가 모두 프레임워크 구현체인 Job 은 계획을 만들지 못했다. 이 Job 은 brief 필수 케이스로 생성했다. **이후 수정됨:** 지금은 rc 0 으로 batch-map 만으로 만든 대체 계획(happyPath + 필수 파라미터 누락 케이스)과 그 사실을 적은 note 를 낸다. 생성할 케이스는 여전히 `generate-batch-tests` SKILL.md 의 규칙 1~8 을 따라야 한다.
5. **`plan-tests --entry-kind` 에 `runner` 선택지가 없다.** dependency-map 은 `--entry-kind runner` 를 받는데 plan-tests 는 `batch` 로 Runner batch-map 을 받아야 한다.
6. **`plan-tests` 의 HTTP 범용 시나리오 혼입.** strictJob·legacyJob·PurgeRunner 계획에 `errorPath_code400`("General Bad Request (400)")이 들어가고, settlementJob 의 `errorPath_currency_noData`·`errorPath_orderId_noData` 는 HTTP 호출(`rateClient.getRate`)을 "DB 조회 조건"으로 분류했다. 생성 시 대응: settlementJob 은 4xx 응답 분기(`errorPath_rateBadRequest_jobFails`)로, PurgeRunner 는 unknown mode(exit 2)로 매핑했고 legacyJob 은 입력으로 유발할 실패 분기가 없어 생략했다.
7. **`--batch-parallelism` 은 동시 컨테이너 상한이 아니다.** 병렬도 2 로 커버리지 실행했을 때 `max_concurrency=9` 가 관측됐다 (JUnit ForkJoin 보상 스레드; `fixed.max-pool-size` 미설정). run-batch-job SKILL.md 의 "동시 배치 컨테이너 수 상한" 서술과 다르다.
8. **inspect-batch 가 PurgeRunner 의 `tables` 를 탐지하지 못한다** (`JdbcTemplate.update("DELETE FROM ORDERS …")` 미분석 → `tables=[]`). BB4 가 락을 요구하지 않으므로 ORDERS READ_WRITE 락은 생성자가 수동으로 붙였다. settlementJob 도 MyBatis `PartnerMapper.findFeeRate`(PARTNER 읽기)를 tables 에 넣지 않는다 — `table:PARTNER` READ 는 수동 추가.
9. **`tools/sanitize_examples.py` 가 macOS 임시 디렉터리(`java.io.tmpdir`, `var/folders` 하위)를 치환하지 않았다.** mutation baseline surefire XML 에 남아 그 파일은 고정 산출물에서 뺐다. 이후 도구에 임시 디렉터리 경로 치환(`${TMPDIR}`)을 추가해 해소했다.

fixture 관찰:

- `SettlementProcessor` 의 파티션 밖 필터 분기(`!partnerId.equals(item.getPartnerId())`)는 Reader WHERE 가 같은 partnerId 로 거르므로 보통은 도달할 수 없다. MySQL 기본 콜레이션(`utf8mb4_0900_ai_ci`)이 대소문자를 구분하지 않아 소문자 변형 PARTNER_ID 행만 Reader 를 통과하고 Processor 에서 필터된다 — `happyPath_otherPartnerFiltered` 는 이 경로로 FILTER_COUNT=1 을 관측한다.
- `DefaultJobParametersValidator` 는 키 존재만 검사해 `partnerId=`(빈 값)는 launch 되고 0행 COMPLETED 다. plan-tests 의 "누락 또는 공란 → NOT_LAUNCHED" 기대는 공란에 대해서는 틀리다.
- 수수료율이 없는 제휴사(PARTNER 행 없음)는 소액이면 정상 정산되고 고액이면 NPE 로 Job 이 FAILED 가 된다(skip 대상 아님).
