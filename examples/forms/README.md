# bbtg 예제 — 배치 실행 형태 확장(4a): F2·F6a 고정 산출물

이 디렉터리는 4a에서 새로 지원하는 두 배치 실행 형태의 생성 결과를 고정해 둔 것이다. `generate-batch-tests`·`generate-scheduled-tests` SKILL.md의 4a 절(`<!-- forms:begin -->` … `<!-- forms:end -->`) 지시대로 fixture 사본에서 만들었다. 작성일: 2026-10-21.

| 예제 | 형태 | 대상 fixture | 내용 |
|---|---|---|---|
| `f2/` | F2 — Boot 없이 Spring 컨텍스트를 직접 띄우는 Spring Batch (`runtime: spring`) | `tests/spring-batch-plain` (Maven, Spring Batch 5.1.1, MySQL 8) | `settle`(자체 main), `archiveJob`(XML + `CommandLineJobRunner`), `legacyExport`(설정 파일 overlay) |
| `f6a/` | F6a — 기동 시 시작하는 무한 루프 (`runtime: boot`, `kind: resident_loop`) | `tests/springboot-resident` (Spring Boot, MySQL 8) | `HeartbeatRunner#run`(Runner + 스레드), `OutboxPoller#start`(초기화 메서드 + executor), `MetricsReporter#onReady`(Ready 리스너 inline 루프) |

`strictExport`(프로브 후 `override_unverified:`)와 `fixedMain`(`trigger_unavailable:`)은 생성 대상이 아니라서 F2 예제에 테스트가 없다.

## 파일 구성

### `f2/`

| 경로 | 내용 |
|---|---|
| `docker/docker-compose.yml`, `docker/Dockerfile` | `prepare-test-env --resolve-classpath` 출력의 `recipes.compose_batch_plain`·`recipes.dockerfile_batch_plain` 그대로. `batch` 서비스는 외부 송신이 막힌 `bbtg-sandbox`(`internal: true`) 네트워크에만 연결된다 |
| `docker/init-db/00-init-schema.sql` | `tests/spring-batch-plain/db/init-schema.sql` 사본 |
| `docker/init-db/01-spring-batch-schema.sql` | `spring-batch-core-5.1.1.jar`의 `schema-mysql.sql`(비 Boot 앱은 메타 스키마를 자동으로 만들지 않는다) |
| `src/test/java/com/example/plain/blackbox/*BatchBlackBoxTest.java` | 진입점별 테스트 3개. `ArchiveJobBatchBlackBoxTest`는 실패 시나리오(exit 1 + `STATUS=FAILED`)를 함께 단언한다 |
| `src/test/java/com/example/plain/blackbox/{BatchLauncher,BatchMeta,Db,WireMockStubs}.java` | 지원 클래스 — 템플릿 사본(첫 줄 `package`만 다르다) |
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

## E2E가 이 파일을 쓰는 방식

`tests/e2e/forms/run_e2e.py`는 fixture를 임시 디렉터리로 복사하고, 그 위에 이 예제의 `docker/`·`src/test/`를 덮어쓴 뒤 git 저장소로 만들어 실행한다. fixture와 이 디렉터리는 수정하지 않는다.

- E2E-F2: `prepare-test-env --resolve-classpath`의 레시피가 `f2/docker/` 파일과 글자 단위로 같은지 확인한 뒤 `--probe-forms` → 테스트 실행 → `-Pshaded` 재빌드(F2b)까지 진행한다.
- E2E-F6: `--build-override`·`--probe-startup` → 세 루프 테스트 → 독립 관측 → 진단 테스트 2개.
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
4. 지원 클래스는 `skills/generate-batch-tests/templates/`·`skills/generate-scheduled-tests/templates/`에서 복사하고 첫 줄 `package ${PACKAGE};`만 바꾼다(F2 `com.example.plain.blackbox`, F6a `com.example.resident.blackbox`).
5. 확인:
   ```bash
   python3 tools/sanitize_examples.py --check
   python3 tests/e2e/forms/run_e2e.py --case E2E-F11 --case E2E-F2 --case E2E-F6
   ```
