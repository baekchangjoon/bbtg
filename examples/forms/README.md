# bbtg 예제 — 배치 실행 형태 확장(4a·4b·4c): F2·F6a·F3·F5·F7·F8·F9 고정 산출물

이 디렉터리는 4a·4b·4c에서 새로 지원하는 배치 실행 형태의 생성 결과를 고정해 둔 것이다. `generate-batch-tests`·`generate-scheduled-tests` SKILL.md의 forms 절(`<!-- forms:begin -->` … `<!-- forms:end -->`) 지시대로 fixture 사본에서 만들었다. 작성일: 2026-10-21(F2·F6a), 2026-10-23(F3·F5·F7·F8), 2026-10-25(F9).

| 예제 | 형태 | 대상 fixture | 내용 |
|---|---|---|---|
| `f2/` | F2 — Boot 없이 Spring 컨텍스트를 직접 띄우는 Spring Batch (`runtime: spring`) | `tests/spring-batch-plain` (Maven, Spring Batch 5.1.1, MySQL 8) | `settle`(자체 main), `archiveJob`(XML + `CommandLineJobRunner`), `legacyExport`(설정 파일 overlay) |
| `f6a/` | F6a — 기동 시 시작하는 무한 루프 (`runtime: boot`, `kind: resident_loop`) | `tests/springboot-resident` (Spring Boot, MySQL 8) | `HeartbeatRunner#run`(Runner + 스레드), `OutboxPoller#start`(초기화 메서드 + executor), `MetricsReporter#onReady`(Ready 리스너 inline 루프) |
| `f3/` | F3 — Boot 없는 Spring + Quartz (`runtime: spring`, `kind: quartz_job`) — 4b | `tests/spring-quartz-plain` (Spring 6.1.14, Quartz 2.3.2, MySQL 8) | `settleScheduler/settle.settleJob`(RAM, 크론 재정의 + Job 실패), `archiveSched/archive.archiveJob`(XML JDBC, nudge), `purgeScheduler/purge.purgeJob`(RAM 하드코딩 크론, agent), `schedA`·`schedB/report.dailyReport`(같은 테이블·같은 JobKey의 JDBC 스케줄러 둘) |
| `f5/` | F5 — 순수 Java Quartz (`runtime: plain`, `kind: quartz_job`) — 4b | `tests/java-quartz` (Quartz 2.3.2, MySQL 8) | `QuartzScheduler/ram.heartbeatJob`(RAM, `start()` 뒤 등록, agent), `ledgerSched/jdbc.ledgerJob`(JDBC, overlay 파일 주입 + nudge + Job 실패) |
| `f7/` | F7 — Boot 안 Timer·Executor·`TaskScheduler`·`SchedulingConfigurer` (`runtime: boot`, `kind: executor_task`) — 4b | `tests/springboot-executor` (Spring Boot 3.2.5, MySQL 8) | `PollService#start@1`(`@Value` 지연·주기 재정의 + partner 호출), `AuditTimer#init@1`(Timer 하드코딩, agent), `ReportScheduler#register@1`(`TaskScheduler` 하드코딩 크론, agent), `MetricsConfig#configureTasks@1`(`Environment.getProperty` 주기 재정의). `TickConfig#configureTasks@1`은 `trigger_unavailable:`이라 테스트가 없다 |
| `f8/` | F8 — 순수 Java `main` 안 Executor·Timer (`runtime: plain`, `kind: executor_task`) — 4b | `tests/java-executor` (MySQL 8) | `Main#main@1~@3`(첫 지연을 `-D`·env·overlay 파일로 재정의), `@4`(Timer 하드코딩 + 하드코딩 외부 URL → WireMock 별칭, lock), `@5`(STPE 예외 실패·대조군), `@6`·`@7`(같은 Timer 형제 실패·대조군), `IgnoreMain#main@1`(진단 — 앱이 주기 키를 덮어써 `override not effective`) |
| `f9/<app>/` | F9 — 순수 Java `main` 크론 (`runtime: plain`, `kind: cron_main`) — 4c | `tests/java-cron-main/<app>` (MySQL 8, 앱 5개) | `cron-utils`: `ReportMain#report@0`(설정 크론 재정의)·`#audit@1`·`#settle@2`(하드코딩, agent — settle은 실패 중단·대조군). `cron4j`: `Cron4jMain#execute@0`(하드코딩, agent, 실패 지속·대조군)·`#run@1`(env 크론 재정의)·`#run@2`. `hand-rolled`: `HrMain#close@0`(시계 이동, 실패 중단·대조군 + 진단 `ClockNotEffectiveDiagnosticTest`). `hand-rolled-config`: `HrcMain#close@0`(설정 시각 재정의). `one-shot`: `ExportMain#export@0`(1회 실행형, 테스트별 스키마, 종료 코드 0·2) |

`strictExport`(프로브 후 `override_unverified:`)와 `fixedMain`(`trigger_unavailable:`)은 생성 대상이 아니라서 F2 예제에 테스트가 없다.

## 파일 구성

### `f2/`

| 경로 | 내용 |
|---|---|
| `docker/docker-compose.yml`, `docker/Dockerfile` | `prepare-test-env --resolve-classpath` 출력의 `recipes.compose_batch_plain`·`recipes.dockerfile_batch_plain` 그대로. `batch` 서비스는 외부 송신이 막힌 `bbtg-sandbox`(`internal: true`) 네트워크에만 연결된다 |
| `docker/init-db/00-init-schema.sql` | `tests/spring-batch-plain/db/init-schema.sql` 사본 |
| `docker/init-db/01-spring-batch-schema.sql` | `spring-batch-core-5.1.1.jar`의 `schema-mysql.sql`(비 Boot 앱은 메타 스키마를 자동으로 만들지 않는다) |
| `src/test/java/com/example/plain/blackbox/*BatchBlackBoxTest.java` | 진입점별 테스트 3개. `ArchiveJobBatchBlackBoxTest`는 실패 시나리오(exit 1 + `STATUS=FAILED`)를 함께 단언한다 |
| `src/test/java/com/example/plain/blackbox/{BatchLauncher,BatchMeta,Db,SchemaDb,TestSchema,WireMockStubs}.java` | 지원 클래스 — 템플릿 사본(첫 줄 `package`만 다르다). `SchemaDb`·`TestSchema`는 4c부터 `BatchLauncher`가 참조하므로(`launchPlainMain`) 함께 둔다 |
| `src/test/resources/sql/*.sql` | setup/teardown. `${BATCH_KEY}`는 문자열 치환이 아니라 PreparedStatement 파라미터로 바인딩되므로 따옴표 없이 쓴다 |
| `src/test/resources/wiremock/settle-partner-notify-ok.json` | partner notify 스텁 (`/t/${TID}/notify`) |
| `src/test/resources/junit-platform.properties` | 병렬 실행 설정 (`examples/batch`와 같다) |

### `f6a/`

| 경로 | 내용 |
|---|---|
| `docker/docker-compose.yml` | `prepare-test-env` 출력의 `recipes.compose_scheduled` 그대로 (`scheduled`·`scheduled-inject` 서비스, DB `residentdb`) |
| `docker/Dockerfile` | `eclipse-temurin:17-jre` + `target/*.jar` → `/app/app.jar` |
| `docker/init-db/00-init-schema.sql` | `tests/springboot-resident/db/init-schema.sql` 사본 |
| `src/test/java/com/example/resident/blackbox/*ScheduledBlackBoxTest.java` | 루프별 테스트 3개. `HeartbeatRunnerRunScheduledBlackBoxTest`에는 주기 축소 케이스(`periodShrink_run_twice`)가 있다 |
| `src/test/java/com/example/resident/blackbox/Resident*DiagnosticTest.java` | `@Tag("diagnostic")` 음성 테스트 2개 — 기본 실행에서 빠지고, E2E가 `--include-tags diagnostic`으로 실행해 실패 메시지(`resident effect not observed within`, `SUT exited before effect`)를 확인한다 |
| `src/test/java/com/example/resident/blackbox/{BatchLauncher,BatchMeta,Db,SchemaDb,TestSchema,ScheduledLauncher,InvokeLauncher,QuartzMeta,MiniJson,CronEval,WireMockStubs}.java` | 지원 클래스 — 템플릿 사본(첫 줄 `package`만 다르다) |
| `src/test/resources/sql/*.sql`, `src/test/resources/wiremock/*.json` | 테스트 스키마 setup, outbox partner notify 스텁 |
| `src/test/resources/junit-platform.properties` | 병렬 실행 설정 |

`docker/bbtg-override/`(주입 jar)는 고정하지 않는다 — `run-scheduled-job --build-override`가 실행 때마다 만든다.

### `f3/`·`f5/` (4b)

| 경로 | 내용 |
|---|---|
| `docker/docker-compose.yml`, `docker/Dockerfile` | `prepare-test-env --resolve-classpath` 출력의 `recipes.compose_scheduled_plain`·`recipes.dockerfile_scheduled_plain` 그대로. `scheduled` 서비스는 `bbtg-sandbox`(`internal: true`)에만 연결된다 |
| `docker/init-db/00-init-schema.sql` | fixture `src/main/resources/schema.sql` 사본 (`runtime.json`·`isolation.db_per_test.ddl_files`의 첫 파일) |
| `docker/init-db/03-quartz-mysql.sql` | `prepare-test-env`가 quartz jar에서 꺼낸 Quartz JDBC DDL(첫 줄 `-- bbtg:generated quartz-ddl v1` 표식 — 실행 때 다시 만든다) |
| `src/test/java/com/example/{sq,jq}/blackbox/*ScheduledBlackBoxTest.java` | 진입점별 테스트(F3 5개, F5 2개). 메서드 이름 = `plan-tests` 케이스 id(`quartzProperty_`·`quartzNudge_`·`quartzAgent_`·`sharedStoreIsolation_`·`jobFailure_`) |
| `f3/src/test/java/com/example/sq/blackbox/{ReadinessTimeout,StartupFailed}DiagnosticTest.java` | `@Tag("diagnostic")` 음성 테스트 2개 — E2E가 `--include-tags diagnostic`으로 실행해 `SUT readiness timeout`(+ `Full thread dump`)·`SUT startup failed`를 확인한다. 준비 시한 10초는 E2E 준비 단계가 `inspect-batch --readiness-marker`·`--readiness-timeout`으로 `.bbtg/forms-readiness.json`에 쓴다(예제에 고정하지 않음) |
| 지원 클래스 | f6a와 같은 11종 — 템플릿 사본(첫 줄 `package`만 다르다) |
| `src/test/resources/sql/*.sql`, `f3/src/test/resources/wiremock/*.json` | 테스트 스키마 setup(`${TID}`는 바인딩 파라미터), settle partner 스텁(`/t/${TID}/settle`) |

### `f7/`·`f8/` (4b)

| 경로 | 내용 |
|---|---|
| `f7/docker/docker-compose.yml`, `f7/docker/Dockerfile` | `prepare-test-env` 출력의 `recipes.compose_scheduled` 그대로(`scheduled`·`scheduled-inject`, DB `execdb`), Dockerfile은 f6a와 같다. Boot SUT는 샌드박스 밖이라 테스트가 `--partner.base-url=http://wiremock:8080/t/<tid>`를 넘긴다(R-F3) |
| `f8/docker/docker-compose.yml`, `f8/docker/Dockerfile` | `prepare-test-env --resolve-classpath` 출력의 `recipes.compose_scheduled_plain`·`recipes.dockerfile_scheduled_plain` 그대로. WireMock은 샌드박스에서 별칭 `legacy-partner`로도 보인다 |
| `docker/init-db/00-init-schema.sql` | fixture `db/init-schema.sql` 사본 |
| `src/test/java/com/example/{exec,jx}/blackbox/*ScheduledBlackBoxTest.java` | 진입점별 테스트(F7 4개, F8 7개 + 진단 1개). 메서드 이름 = `plan-tests` 케이스 id(`executorProperty_`·`executorAgent_`·`periodShrink_`·`failureStops_`·`failureControl_`·`timerSiblingStopsOnFailure_`·`timerSiblingControl_`) |
| `f8/.../MainMain4ScheduledBlackBoxTest.java` | `@ResourceLock("bbtg.wiremock.host:legacy-partner:8080")` — 하드코딩 `http://legacy-partner:8080/cleanup` 요청을 접두 없는 `/cleanup` 증가분으로 단언 |
| `f8/.../IgnoreMainMainScheduledBlackBoxTest.java` | `@Tag("diagnostic")` 음성 테스트 — 첫 지연 재정의는 먹고(`executorProperty_tick` 통과) 주기 재정의는 앱이 덮어써 `periodShrink_tick`이 `override not effective`로 실패한다. E2E-F8이 `--include-tags diagnostic`으로 실행한다 |
| 지원 클래스 | f6a와 같은 11종 — 템플릿 사본(첫 줄 `package`만 다르다) |
| `f8/src/test/resources/sql/main-main-{5,6}-setup.sql` | 실패 시나리오의 오류 표식 행(`fail_marker`·`pair_marker`) |

### `f9/<app>/` (4c)

| 경로 | 내용 |
|---|---|
| `docker/docker-compose.yml`, `docker/Dockerfile` | `prepare-test-env --resolve-classpath` 출력의 `recipes.compose_scheduled_plain`·`recipes.dockerfile_scheduled_plain` 그대로(`one-shot`은 `recipes.compose_batch_plain`·`recipes.dockerfile_batch_plain`) |
| `docker/init-db/00-init-schema.sql` | fixture `src/main/resources/schema.sql` 사본 |
| `src/test/java/com/example/<cu,c4j,hr,hrc,os>/blackbox/*BlackBoxTest.java` | 진입점별 테스트 — 상주형 `<pascal_name>ScheduledBlackBoxTest`, 1회 실행형 `<pascal_name>BatchBlackBoxTest`. 메서드 이름 = `plan-tests` 케이스 id(`cronProperty_`·`cronAgent_`·`clockProperty_`·`clockShift_`·`failureStops_`·`failureContinues_`·`failureControl_`·`oneShot_`·`oneShotFailure_`) |
| `hand-rolled/.../ClockNotEffectiveDiagnosticTest.java` | `@Tag("diagnostic")` 음성 테스트 — E2E가 `agent.clock.scope`를 앱 밖으로 바꾼 batch-map 사본(`hr-main-close-diag`)을 두고 실행해 `clock shift not effective: no app-scope time read`를 확인한다 |
| 지원 클래스 | `BatchLauncher`·`BatchMeta`·`Db`(generate-batch-tests), `ScheduledLauncher`·`InvokeLauncher`·`QuartzMeta`·`MiniJson`·`CronEval`·`WireMockStubs`(generate-scheduled-tests), `TestSchema`·`SchemaDb`(common_lib) — 템플릿 사본(첫 줄 `package`만 다르다) |
| `src/test/resources/sql/*-setup.sql`, `one-shot/src/test/resources/wiremock/export-partner-ok.json` | 실패 시나리오 표식 행(`settle_marker`·`archive_marker`·`hr_marker`), one-shot 입력 행, partner 스텁(`/t/${TID}/export`) |

fixture pom에는 `src/test` 컴파일용 `junit-jupiter` test 의존성 한 줄이 있다(4b fixture와 같다).

agent jar(`docker/bbtg-agent/`)·agent 설정(`docker/bbtg-agent-cfg/`)·overlay(`docker/bbtg-overlay/`)는 고정하지 않는다 — `run-scheduled-job --build-agent`와 런처가 실행 때마다 만들고 지운다.

## E2E가 이 파일을 쓰는 방식

`tests/e2e/forms/run_e2e.py`는 fixture를 임시 디렉터리로 복사하고, 그 위에 이 예제의 `docker/`·`src/test/`를 덮어쓴 뒤 git 저장소로 만들어 실행한다. fixture와 이 디렉터리는 수정하지 않는다.

- E2E-F2: `prepare-test-env --resolve-classpath`의 레시피가 `f2/docker/` 파일과 글자 단위로 같은지 확인한 뒤 `--probe-forms` → 테스트 실행 → `-Pshaded` 재빌드(F2b)까지 진행한다.
- E2E-F6: `--build-override`·`--probe-startup` → 세 루프 테스트 → 독립 관측 → 진단 테스트 2개.
- E2E-F3·E2E-F5: `prepare-test-env --resolve-classpath` → `--build-agent` → 진입점별 `inspect-batch --quartz` → 테스트 실행 → 독립 관측(agent fire 로그, 공유 JobStore nudge) → (F3) 진단 테스트 2개 / (F5) 샌드박스 송신 차단.
- E2E-F7: `--build-agent`·`--build-override`·`--probe-startup` → 진입점별 `inspect-batch --executor` → 테스트 실행 → partner 호출 `/t/<tid>/poll` 확인 → AuditTimer 독립 관측(30초 창 안 정확히 1회) → `TickConfig` `trigger_unavailable:` → R-F3 음성 사본.
- E2E-F8: `prepare-test-env --resolve-classpath` → `--build-agent` → 테스트 실행(via 3종·agent·lock·실패/대조군) → JaCoCo exec(`batch-<tid>.exec`) 확인 → `IgnoreMain` 진단 테스트.
- E2E-F9(앱별 E2E-F9-CU·C4J·HR·HRC·OS·STATIC): `prepare-test-env --resolve-classpath` → (상주형) `--build-agent` / (1회 실행형) `inspect-batch --cron-main` + `--probe-forms` → `inspect-batch --cron-main <선택자> --fire-lead <선택자>=10` → 테스트 실행 → 독립 관측(하드코딩 대상 정확히 1회·동거 효과 0, 시계 원복) → (HR) 진단 테스트.
- E2E-F11: Docker 없이 이 예제가 `check-test-code`를 통과하고 테스트 메서드가 `plan-tests` 케이스와 맞는지 본다.

```bash
python3 tests/e2e/forms/run_e2e.py --case E2E-F11            # Docker 불필요
python3 tests/e2e/forms/run_e2e.py --case E2E-F2 --case E2E-F6   # Docker·JDK 17·Maven 필요
```

## 다시 만들기

fixture나 템플릿이 바뀌면 아래 순서로 다시 만든다. 명령은 저장소 루트에서 실행하고, Java 단계는 JDK 17을 쓴다.

1. fixture를 임시 디렉터리로 복사한다(`target`·`.bbtg` 제외). 아래 `<copy>`가 그 경로다.
2. F2:
   ```bash
   (cd <copy> && mvn -q -DskipTests package)
   python3 skills/prepare-test-env/cli.py --path <copy> --resolve-classpath
   # 출력 recipes.compose_batch_plain → f2/docker/docker-compose.yml, recipes.dockerfile_batch_plain → f2/docker/Dockerfile (그대로)
   unzip -p ~/.m2/repository/org/springframework/batch/spring-batch-core/5.1.1/spring-batch-core-5.1.1.jar \
     org/springframework/batch/core/schema-mysql.sql > examples/forms/f2/docker/init-db/01-spring-batch-schema.sql
   for j in settle archiveJob legacyExport; do python3 skills/inspect-batch/cli.py --path <copy> --job $j; done
   ```
   진입점 batch-map으로 `plan-tests --entry-kind batch`를 실행하고, 생성 규칙 F2-1~F2-6과 테스트 코드 패턴대로 테스트를 쓴다. 주입 실효는 Docker 위에서 `run-batch-job --probe-forms`로 확인한다(`generate-batch-tests` F2 Pre-Step 5).
3. F6a:
   ```bash
   (cd <copy> && mvn -q -DskipTests package)
   python3 skills/prepare-test-env/cli.py --path <copy>
   # 출력 recipes.compose_scheduled → f6a/docker/docker-compose.yml
   for e in HeartbeatRunner#run OutboxPoller#start MetricsReporter#onReady; do
     python3 skills/inspect-batch/cli.py --path <copy> --resident com.example.resident.loop.$e
   done
   ```
   batch-map마다 `plan-tests --entry-kind scheduled`를 실행하고 F6a 생성 규칙 R1~R8대로 쓴다.
4. F3·F5 (`<copy>` = `tests/spring-quartz-plain` 또는 `tests/java-quartz` 사본):
   ```bash
   (cd <copy> && mvn -q -DskipTests package)
   python3 skills/prepare-test-env/cli.py --path <copy> --resolve-classpath
   # 출력 recipes.compose_scheduled_plain → docker/docker-compose.yml, recipes.dockerfile_scheduled_plain → docker/Dockerfile,
   # <copy>/docker/init-db/03-quartz-mysql.sql → docker/init-db/, <copy>/src/main/resources/schema.sql → docker/init-db/00-init-schema.sql
   python3 skills/inspect-batch/cli.py --path <copy> --list
   python3 skills/inspect-batch/cli.py --path <copy> --quartz "<SCHED_NAME>/<group>.<name>"     # --list 의 quartz_job 행마다
   ```
   batch-map마다 `plan-tests --entry-kind scheduled`를 실행하고 4b 생성 규칙 Q1~Q13대로 쓴다(메서드 이름 = 케이스 id).
   F7(`tests/springboot-executor` 사본)은 F6a처럼 `prepare-test-env --path <copy>`(`recipes.compose_scheduled`), F8(`tests/java-executor` 사본)은 F3·F5처럼 `--resolve-classpath`를 쓰고, 진입점은 `inspect-batch --executor "<RegistrarFQN>#<method>@<k>"`로 분석한다.
5. 지원 클래스는 `skills/generate-batch-tests/templates/`·`skills/generate-scheduled-tests/templates/`에서 복사하고 첫 줄 `package ${PACKAGE};`만 바꾼다(F2 `com.example.plain.blackbox`, F6a `com.example.resident.blackbox`, F3 `com.example.sq.blackbox`, F5 `com.example.jq.blackbox`, F7 `com.example.exec.blackbox`, F8 `com.example.jx.blackbox`, F9 `com.example.<cu,c4j,hr,hrc,os>.blackbox`). F9는 `skills/common_lib/java_templates/`의 `TestSchema`·`SchemaDb`도 복사한다.
   F9(`tests/java-cron-main/<app>` 사본)는 F8처럼 `--resolve-classpath`를 쓰고 `inspect-batch --list`의 `cron_main` 행마다 `inspect-batch --cron-main "<main FQN>#<method>@<k>" --fire-lead "<같은 선택자>=10"`, 상주형은 `plan-tests --entry-kind scheduled`, 1회 실행형은 `--entry-kind batch`로 계획한다(`generate-scheduled-tests`·`generate-batch-tests` SKILL.md 4c 절).
6. 확인:
   ```bash
   python3 tools/sanitize_examples.py --check
   python3 tests/e2e/forms/run_e2e.py --case E2E-F11 --case E2E-F2 --case E2E-F6
   python3 tests/e2e/forms/run_e2e.py --case E2E-F3 --case E2E-F5   # Docker·JDK 17·Maven 필요, 직렬
   python3 tests/e2e/forms/run_e2e.py --case E2E-F7 --case E2E-F8
   python3 tests/e2e/forms/run_e2e.py --case E2E-F9
   ```
