---
name: generate-dbjob-tests
description: "Generate black-box tests for DB-backed distributed schedulers (JobRunr recurring jobs, db-scheduler recurring and one-time tasks) in Spring Boot apps: pull or insert scheduler rows to trigger the job in a real separate process, wait on a row-based completion barrier, and verify through business DB state and WireMock, with per-test instance, tid-correlated shared SUT, or serialized isolation. Use when the target app has JobRunr/db-scheduler entry points that inspect-batch --list reports as db_job. Library-version facts live in version adapters; see the adapter guide section."
metadata:
  compatibility: "Spring Boot 3.x, JobRunr 9.x, db-scheduler 16.x, Java 8+ test syntax, Maven/Gradle"
---

## 사전 확인 (파이프라인 시작 전 필수)

1. `python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list` 결과 `entry_points`에 kind가 `db_job`인 행이 있어야 한다. 없으면 이 지시서를 쓰지 않는다. 진입점 이름은 `<lib>:<id>` 형식이다.
2. 호스트에 Docker, JDK 17(`mvn`/`java`/`javac`, `JAVA_HOME` 또는 PATH), `pip install -r requirements.txt`(tree-sitter, tree-sitter-java)가 있어야 한다. 없으면 사용자에게 안내한다.
3. `mkdir -p .bbtg/references .bbtg/artifacts`. `.bbtg/references/`의 DDL(`*.sql`)은 `derive-test-data`·setup SQL 작성의 근거다(→ `generate-tests/SKILL.md` §Reference Documents).
4. 지원 DB: 테스트별 스키마·run 스키마는 MySQL/MariaDB만이다. PostgreSQL이면 공유 SUT는 기본 DB에 붙고 `isolated_instance`는 쓰지 못한다(한계 절).
5. `generation: unsupported` 진입점은 사유만 보고한다. 테스트를 생성하지 않는다. 사유 접두는 닫힌 집합이다: `unsupported_version:`, `nudge_failed:`, `unresolved_property:`, `no_isolation:`, `injection_unavailable:`, `coexisting_conflict:`, `target_reexec:`, `persistent_schedule:`, `non_sql_storage:`, `schedule_disabled:`, `unsupported_time_type:`.

# BBTG — DB-backed Scheduler Black-Box Test Generation

JobRunr·db-scheduler 같은 **DB 저장 스케줄러**의 잡을 **별도 프로세스(컨테이너)** 로 띄운 SUT에 대해 만든다. 테스트는 스케줄러 테이블의 행을 당기거나 넣어서 잡을 트리거하고, 행의 완료 신호를 기다린 뒤 업무 DB와 WireMock으로 결과를 단언한다. 순서는 Pre-Step → D0 → D1 → D2 → D3 → D4 → D5 → D6이며 생략하지 않는다.

라이브러리·버전마다 다른 사실(테이블·컬럼·상태 이름, 프로퍼티 키, 스케줄 문법, 기본값)은 **버전 어댑터**가 갖는다. 이 지시서와 `DbJobEnv`, 판정기, 실행기에는 그런 값이 없다. 값이 필요하면 batch-map(`meta`, `trigger`)이나 어댑터 산출물에서 읽는다. 지시서에 값을 적어 넣지 않는다.

## Core Principles

공통 원칙은 **`skills/generate-tests/SKILL.md` §Core Principles(1~10) · §Step 0.5 · §Step 4 유의미성 규칙을 그대로 따른다**(내부 클래스 import 금지, 내부 모킹 금지, 직접 JDBC 검증, 실제 DB, Zero Hallucination, 구체적 assertion). RestAssured 항목은 HTTP 전용이라 적용하지 않는다. DB 잡 고유 원칙은 다음과 같다.

1. **SUT와 스케줄러 라이브러리를 import하지 않는다(DB1).** `@SpringBootTest`, `SpringApplication.run`, `@EnableScheduling`, 대상 앱 패키지의 클래스, 스케줄러 라이브러리 클래스를 테스트에서 쓰지 않는다. 데이터는 리터럴 JSON(`DbJobEnv.json(`), `JavaSerial.of(`(JDK 타입만), `null`로 만든다.
2. **단언은 관측 결과로 한다(DB2).** 업무 DB 단언(`DbJobEnv.sharedDb()`, `s.db()`)과 완료 결과 단언(`awaitCompletion`이 돌려준 값의 `succeeded()`/`failed()`, 주입은 `invoke().ok()`/`error()`)을 둘 다 가진다. 로그를 단언하지 않는다.
3. **부정 단언 앞에는 완료 장벽이 먼저 나온다(DB3).** 0건·불변·`assertFalse`·`isEmpty` 앞에 같은 메서드에서 `awaitCompletion(`, `invoke(` 또는 `awaitJobsDone(`가 먼저 나와야 한다.
4. **setup은 트리거보다 먼저, 수명은 닫는다(DB4).** setup SQL·스텁 등록은 `startInstance(`·`insertOneTime(`·`nudge(`·`invoke(`보다 앞에 둔다. `TestSchema`·`Instance`는 try-with-resources 또는 `finally`의 `close()` 안에서만 쓰고, `insertOneTime` 핸들은 `finally`에서 `cleanup(`한다.
5. **격리 모드에 맞는 락을 건다(DB5).** 아래 D0 표를 따른다.
6. **스케줄러 메타 SQL을 테스트에 쓰지 않는다(DB6).** 스케줄러 테이블 이름이 테스트 소스나 `sql/` 파일 문자열에 나오면 위반이다. 트리거·완료·정리는 모두 `DbJobEnv`를 거친다. 업무 테이블만 직접 SQL로 다룬다.
7. **대기 시한은 모두 리터럴이다(DB7).** 대상 호출의 `Duration.ofX(N)`은 정수 리터럴이고 각각 10분 이하다.
8. **지원 클래스는 직접 작성하지 않는다.** D4 복사 규칙을 따른다.
9. **빌드 파일을 자동으로 수정하지 않는다.** 테스트 classpath에 스케줄러 라이브러리를 넣지 않는다.

## 대상 모듈 `java_release`에 맞는 문법

생성 테스트와 복사하는 지원 클래스는 **대상 모듈의 Java 수준으로 컴파일**돼야 한다. 코드를 쓰기 전에 `.bbtg/artifacts/test-env/runtime.json`의 `java_release`(멀티 모듈이면 대상 모듈 `modules[*].java_release`, Boot 출력은 `project.java_release`)를 읽는다. 자세한 대응표·`check-test-code` 금지 토큰 표·지원 클래스 복사·테스트 위치·테스트 의존 선언은 공용 문서 [`docs/java-level-compat.md`](../../docs/java-level-compat.md)를 따른다. 요약:

- `java_release` ≤ 16 이면 `record`·`var`·텍스트 블록·switch 화살표·`List.of`/`Map.of`·`isBlank`/`strip`·`java.net.http` 등을 쓰지 않는다. 이 문서의 예시는 Java 8 문법(`J8.listOf`·`J8.mapOf`, `String.format`)으로 쓰여 있다. `J8.java`·`J8Http.java`는 지원 클래스와 항상 함께 복사한다.
- 테스트 파일은 `runtime.json.modules[*].test_source_root` 아래에 둔다(Maven·Gradle `<module>/src/test/java`, Ant·Eclipse `bbtg-test/java`).
- Dockerfile `FROM`은 `runtime_image`(예: Java 8 → `eclipse-temurin:8-jre`), jar 경로는 `<module>/target/*.jar`(Gradle `<module>/build/libs/*.jar`)다. 테스트 의존은 Maven·Gradle이면 사용자가 빌드 파일에 선언하도록 안내하고, Ant·Eclipse면 실행기가 준비하므로 선언하지 않는다.

## Pre-Step: 테스트 환경 구성 (프로젝트당 1회, 1·2·3a와 함께 쓰면 한 번만)

순서는 다음과 같다. 순서를 바꾸지 않는다(프로브가 잠정 batch-map을 필요로 하고, 재판정이 프로브 결과를 필요로 한다).

prepare-test-env → inspect-batch --list + 잠정 --dbjob → 패키징 → run-dbjob-tests --build-override → run-dbjob-tests --probe-startup → inspect-batch --dbjob 재판정

1. **prepare-test-env**: compose 레시피와 DDL 파일을 꺼낸다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/prepare-test-env/cli.py --path . --write-ddl docker/init-db
   python3 -c 'import json,sys; sys.stdout.write(json.load(open(sys.argv[1]))["recipes"]["compose_dbjob"])' \
     .bbtg/artifacts/test-env/<프로젝트>.json > docker/docker-compose.yml
   ```
   서비스명은 고정이다: `db`, `wiremock`, `dbjob`(SUT 원래 entrypoint, 공유 SUT와 테스트별 인스턴스가 쓴다), `dbjob-isolated`(PropertiesLauncher + `/bbtg` 오버라이드, 주입 폴백 전용). 호스트 포트는 MySQL 13307, WireMock 9091이다. 1·2·3a의 compose가 이미 있으면 `dbjob`·`dbjob-isolated` 블록만 이어 붙인다(`db`·`wiremock`은 그대로 쓴다).
   - `--write-ddl`은 어댑터가 `ddl.strategy = files`로 돌려준 라이브러리의 DDL을 `04-dbscheduler-<db>.sql`로 쓴다. 라이브러리가 기동 시 스스로 만드는 경우와 앱 마이그레이션에 이미 있는 경우에는 파일을 쓰지 않는다. `isolation.db_per_test.ddl_files`에 업무 DDL과 이 파일이 함께 들어간다.
   - PostgreSQL이면 `dbjob-isolated`가 생략되고 경고가 나온다. DDL 파일은 볼륨 최초 초기화 때만 적용되므로 기존 볼륨은 `down -v` 뒤 다시 띄워야 한다.
   - **외부 HTTP 호출(`external_isolation.mode == url_prefix`)**: 공유 SUT는 테스트별 인자를 받지 않으므로 `url_properties`의 각 키를 `dbjob`·`dbjob-isolated` 서비스 `environment`에 WireMock(`http://wiremock:8080`)으로 둔다(`generate-tests/SKILL.md` §외부 API URL 오버라이드와 같은 규칙). 스텁은 요청 경로·본문에 들어가는 상관값(tid)으로 범위를 한정한다.
2. **inspect-batch --list + 잠정 --dbjob**: 진입점 목록을 새로 뽑고, 진입점마다 잠정 판정을 만든다. 이때 `version.confirmed`는 false이고 주입 진입점은 `injection_unavailable` 사유(하위 `unprobed`)로 내려간다. 프로브가 이 batch-map에서 대상을 고른다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --list
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --dbjob <lib>:<id>
   ```
3. **패키징**: `mvn -q -DskipTests package`(Gradle이면 `bootJar`). 실행기는 `docker/Dockerfile`의 fat JAR를 전제한다.
4. **run-dbjob-tests --build-override**: 주입 대상(`trigger.path == inject`)이 있거나 1·2·3a 실행기와 함께 쓰는 혼합 실행이면 실행한다. `docker/bbtg-override/override.jar`를 만든다(2차 4종과 등록 어댑터가 지정한 주입 러너(`inject_runner`), 3a 소스가 있으면 `ListenerIsolationConfig` 포함). 러너 목록은 어댑터 레지스트리에서 오므로 실행기는 러너 이름을 모른다. `javac`가 실패하면 로그 마지막 40줄과 함께 exit 3이다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-dbjob-tests/cli.py \
     --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-dbjob \
     --db-url "jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC" --db-user dbjob_user --db-password dbjob_pass \
     --db-admin-user root --db-admin-password root_pass \
     --build-override
   ```
5. **run-dbjob-tests --probe-startup**: 같은 인자에 `--probe-startup`을 붙여 실행한다. 별도 compose 프로젝트에서 한 번 실측하고 `.bbtg/artifacts/test-env/dbjob-startup.json`을 쓴다. 범위 밖 버전을 강제 어댑터로 쓰려면 `--adapter <lib>=<id>`를 함께 준다. 결과에서 다음을 확인한다.
   - `failed_step`(첫 실패 단계, 없으면 null)과 `probe_fatal`. `probe_fatal`이 true이면 프로브가 끝까지 가지 못한 것이므로 `error`를 사용자에게 보고하고 D0 이후로 가지 않는다(exit 3).
   - `recommended_allowance_seconds`(D4에서 `Duration.ofSeconds(N)` 리터럴로 굳힌다), `libs.<lib>.version`, `libs.<lib>.nudge_ok`(true/false/null), `injection_ok`·`injection_json_ok`·`injection_loader_ok`·`injection_override_ok`.
   - `nudge_ok=false`인 라이브러리의 DB 경로 진입점은 D0 재판정에서 `nudge_failed:`로 내려간다.
6. **inspect-batch --dbjob 재판정**은 D0이다. 프로브의 버전·`nudge_ok`·`injection_*`·`far_future`가 batch-map에 반영된다.
7. `src/test/resources/junit-platform.properties`가 **없을 때만** 만든다(있으면 덮어쓰지 않는다). 키는 다음 5개다.
   ```properties
   junit.jupiter.execution.parallel.enabled=true
   junit.jupiter.execution.parallel.mode.default=concurrent
   junit.jupiter.execution.parallel.mode.classes.default=concurrent
   junit.jupiter.execution.parallel.config.strategy=fixed
   junit.jupiter.execution.parallel.config.fixed.parallelism=4
   ```
8. 1·2·3a와 함께 쓰는 프로젝트면 **`run-dbjob-tests --build-override`를 가장 마지막에** 실행한다. 앞선 실행기의 `override.jar`에는 주입 러너(`inject_runner`)가 없다.

## D0: inspect-batch 재판정

**Fast Path**: `.bbtg/artifacts/batch-map/{file_stem}.json`이 있고 `dbjob-startup.json`이 그 뒤에 만들어졌다면 재사용한다(소스가 바뀌었다고 의심되면 재실행).

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-batch/cli.py --path . --dbjob <lib>:<id>
```

옵션: `--dbjob-isolation shared_correlated|isolated_instance|serialized`(격리 모드 강제, `--dbjob`과 함께만), `--adapter <lib>=<id>`(버전 어댑터 강제, `--dbjob`과 함께만), `--spring-profile <p>`, `--prop key=value`(반복 가능, 최우선). 설정 해석은 `application*` 파일·프로필·`--prop`까지만이다. 환경 변수·Config Server·암호화 값으로만 정해지는 스케줄은 `--prop`으로 직접 지정한다(안 하면 `unresolved_property:` 사유로 내려간다).

batch-map에서 `lib`, `adapter`, `adapter_java_class`, `version{value, source, confirmed}`, `trigger{kind, path, mode, schedule.effective, overrides}`, `shared_overrides`, `shared_schedule_overrides`, `start_method`, `data{encoding, class, fields}`, `meta`, `isolation`, `injection`, `coexisting`, `parallel_safety`, `correlation`, `external_isolation`, `generation`, `generation_reasons`, `warnings`, `file_stem`, `pascal_name`을 읽고 이후 모든 단계가 이 값만 쓴다(추측 금지).

- `generation: unsupported` 진입점은 사유만 보고한다. 그 진입점은 D1 이후를 건너뛴다.
- `version.confirmed`가 false이면 프로브가 그 버전을 실측하지 못한 것이다. 프로브를 다시 돌리고 재판정한다.
- `warnings`는 사용자에게 그대로 전달한다(미검증 마이너 버전, 동거 하드코딩 스케줄의 차단 불가, 짧은 재시도 설정 등).

### 격리 모드 (`isolation.mode`)

판정은 어댑터의 능력값(`capabilities`)으로 이미 끝나 있다. 지시서는 `isolation.mode`와 `trigger.path`를 읽기만 한다.

| `isolation.mode` | 실행 모델 | 락 | 쓰는 API |
|---|---|---|---|
| `isolated_instance` | 테스트마다 SUT 인스턴스 + 테스트별 스키마. 인스턴스는 원래 entrypoint(`trigger.path == db`) 또는 `dbjob-isolated` 1회 실행(`trigger.path == inject`) | `batch:global` READ | `TestSchema.create` + `DbJobEnv.startInstance`, 주입이면 `DbJobEnv.invoke` |
| `shared_correlated` | 실행기가 띄운 공유 SUT + run 스키마. tid로 상관 | `batch:global` READ + `dbjob:<lib>:<이름>` READ + `table:<T>` READ(`parallel_safety.tables` 각각) | `DbJobEnv.sharedDb()` + `insertOneTime` + `awaitCompletion` + `cleanup` |
| `serialized` | 공유 SUT. 기준선 차분 단언 | `batch:global` READ + `dbjob:<lib>:<이름>` READ_WRITE + `table:<T>` READ_WRITE | `DbJobEnv.nudge` 또는 `insertOneTime` + `awaitCompletion` |

`<lib>`와 `<이름>`은 진입점 이름 `<lib>:<id>`의 두 부분이다.

- **확인 질문(`isolation.pending_choice == true`).** 이 값은 데이터가 업무 테이블과 상관되는지 불확실해서 `serialized`로 보수 판정했다는 뜻이다. 사용자에게 `shared_correlated` / `isolated_instance` / `serialized` 3택을 묻고, 고르면 `--dbjob-isolation <선택>`으로 batch-map을 다시 만든다. 무응답이면 `serialized`로 진행한다.
- 강제 거부(exit 2)는 판정기가 설명하는 그대로 따른다: recurring에 `shared_correlated`, 같은 인스턴스에서 재트리거할 수 없는 recurring에 `serialized`, 쓰기 불가 데이터 one-time에 `shared_correlated`/`serialized`.
- `isolation.run_schema == false`(PostgreSQL)면 run 스키마가 없고, 공유 모드의 setup/teardown은 tid 범위로 한다.

### 트리거 경로 (`trigger.path`, `trigger.mode`)

| 값 | 의미 | 테스트 코드 |
|---|---|---|
| `path = db`, `mode = nudge` | 미리 만들어진 recurring 행의 예정 시각을 과거로 당긴다 | `app.trigger()` 또는 `DbJobEnv.nudge(db, STEM)` |
| `path = db`, `mode = startup` | SUT 기동 시 즉시 실행된다. setup은 인스턴스 기동보다 먼저 끝나야 한다 | `app.trigger()` (기동 대기 핸들) |
| `path = db`, `mode = insert` | one-time 행을 INSERT한다 | `DbJobEnv.insertOneTime(db, STEM, instance, data)` 또는 `app.trigger(data)` |
| `path = inject` | 데이터를 DB로 만들 수 없는 one-time. `dbjob-isolated`에서 러너가 직접 호출 | `DbJobEnv.invoke(tid, STEM, s, dataJson, timeout)` |

트리거 단계의 해석은 `DbJobEnv`가 어댑터의 `trigger_steps`를 순서대로 실행해서 한다. 테스트 코드는 단계를 알 필요가 없다.

### 완료 판정

완료는 스케줄러 행의 변화로 `DbJobEnv.awaitCompletion`이 판정한다. 결과 값은 `succeeded()`, `failed()`, `state()`, `row()`를 가진다. 시한을 넘기면 `AssertionError`(마지막 행, 컨테이너 상태 포함)가 난다. one-time이 실행 중 상태에서 멈추면 "고착" 메시지가 나온다. `awaitCompletion`이 돌려준 값은 반드시 단언에 쓴다(DB2).

## D1: 기존 자산·스택

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/scan-test-assets/cli.py --path . --entry "dbjob <lib>:<id>"
python3 "$CLAUDE_PLUGIN_ROOT"/skills/inspect-stack/cli.py --path .
```

`query.existing[]`에 같은 진입점의 테스트가 있으면 중복 생성하지 않고 부족한 케이스만 추가한다. 기존 지원 클래스(`Db`, `WireMockStubs` 등)는 재사용한다.

## D2: plan-tests

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/plan-tests/cli.py --entry-kind dbjob \
  --batch-map .bbtg/artifacts/batch-map/<file_stem>.json
```

`--src-root`를 생략하면 batch-map 위치에서 `src/main/java`를 추론한다. 계획 케이스를 임의로 빼거나 추가하지 않는다. `<x>`는 `pascal_name`의 첫 글자를 소문자로 바꾼 이름이다.

| 케이스 | 전제 | 기대 |
|---|---|---|
| `success_<x>` | 항상 | 트리거 → 완료 `succeeded()` + 업무 DB 결과 |
| `failure_<x>` | 시작 메서드 본문에 throw 분기 | 트리거 → `failed()` + 업무 DB 불변 |
| `noTarget_<x>` | 입력 테이블을 읽음(`parallel_safety.tables`에 insert 외 접근) | 대상 0행 → `succeeded()` + 변경 0(완료 장벽 뒤 불변, DB3) |
| `externalDependencyError_<x>_<ext>` | 외부 호출 | WireMock 5xx(`/t/<tid>/…`) → `failed()` + DB 불변 + 요청 수 |
| `dataVariant_<x>_<variant>` | one-time + 데이터 필드 있음(`json`/`java_builtin`) | 경계값 데이터(최대 2개: `empty`/`nullField`/`maxLength`) → 정의된 결과 |
| `injectSuccess_<x>` / `injectFailure_<x>` | `trigger.path == inject` | `invoke().ok()`/`error()` + 예외 FQN + 업무 DB |
| `serializedDelta_<x>` | `isolation.mode == serialized` | 기준선 차분 |

`generation: unsupported`이면 케이스가 0개이고 사유 노트만 나온다. 그 진입점은 D3 이후로 가지 않는다.

## D3: 의존성·외부 호출·테스트 데이터

1. `dependency-map`을 먼저 실행한다.
   ```bash
   python3 "$CLAUDE_PLUGIN_ROOT"/skills/dependency-map/cli.py --entry-kind dbjob \
     --batch-map .bbtg/artifacts/batch-map/<file_stem>.json
   ```
2. 병렬로(서로 독립):
   - `find-external-calls`를 시작 메서드가 있는 파일에 실행하고, 산출물을 `inspect-batch --dbjob <lib>:<id> --external-calls <json>`에 넘겨 `external_isolation`을 확정한다. 필요하면 `--parallel-override partitioned[:key]|shared_scan|unknown`으로 `parallel_safety`를 병합한다. 재실행해도 이전에 병합한 값은 보존된다.
   - `derive-test-data`(dependency-map 산출물 이후에만). 상관 필드 값은 `${TID}` 기반으로 만든다. 상관이 `instance_id`이면 인스턴스 이름 `<tid>-<n>`을 setup 값에 쓴다.
     ```bash
     python3 "$CLAUDE_PLUGIN_ROOT"/skills/derive-test-data/cli.py \
       --entry "dbjob <lib>:<id>" \
       --dependency-map .bbtg/artifacts/dependency-map/<file_stem>.md
     ```
3. 외부 호출 처리는 `generate-tests/SKILL.md` §Core Principles 4번 표를 따른다(HTTP만 WireMock).
4. 데이터 클래스의 JSON 필드 이름은 클래스 필드 이름을 그대로 쓴다. JSON 직렬화기의 이름 변환 설정은 해석하지 않으므로, 맞지 않으면 실패 메시지의 `task_data` 원문을 보고 고친다.

## D4: 코드 생성

### 산출물과 네이밍

| 산출물 | 이름 |
|---|---|
| 테스트 클래스 | `blackbox/{Pascal}DbJobBlackBoxTest.java` (`pascal_name` 사용) |
| setup SQL | `sql/{file_stem}-setup.sql` (참조 데이터) |
| teardown SQL | `sql/{file_stem}-teardown.sql` — 공유 모드는 **tid 범위 DELETE만**. `isolated_instance`는 스키마째 버려지므로 teardown SQL이 없어도 된다 |
| WireMock 스텁 | `wiremock/{file_stem}-{external}-{scenario}.json` (`"urlPathPattern": "/t/${TID}/…"`) |
| 지원 클래스 | 아래 복사 규칙대로(프로젝트당 1회) |
| 진단 테스트 | 필요할 때만 `blackbox/diagnostic/` 아래(패키지 `<pkg>.blackbox.diagnostic`). 검증 대상 선택자는 `blackbox/*DbJobBlackBoxTest.java`(하위 `diagnostic/` 제외)다 |

같은 진입점에 격리 모드가 서로 다른 집계 테스트가 필요하면 클래스를 나눈다. batch-map은 진입점당 `isolation.mode`가 하나이기 때문이다(예: `DbschedulerRebuildCacheIsolatedDbJobBlackBoxTest`).

### 지원 클래스 복사

직접 작성하지 말고 테스트 소스 루트(테스트 클래스의 상위 패키지, `blackbox/`와 같은 소스 루트)에 복사한 뒤 첫 줄 `package ${PACKAGE};`만 실제 패키지로 치환한다. 이미 있으면 재사용한다. 모두 JDK와 JDBC 드라이버, JUnit 5만으로 컴파일된다(스케줄러 라이브러리·브로커 클라이언트 jar가 필요 없다).

| 위치 | 파일 | 규칙 |
|---|---|---|
| `skills/generate-batch-tests/templates/` | `BatchLauncher.java`, `Db.java` | 항상 |
| `skills/common_lib/java_templates/` | `SchemaDb.java`, `TestSchema.java`, `J8.java`, `J8Http.java` | 항상 — 지원 클래스는 Java 8 소스이고 JDK 9+ API 를 같은 패키지의 헬퍼로 부르므로 `J8.java`·`J8Http.java` 를 **항상** 함께 복사한다(4d, 2행 `// bbtg-support-version: 4d` 표식은 지우지 않는다) |
| `skills/generate-scheduled-tests/templates/` | `MiniJson.java`, `WireMockStubs.java`, `CronEval.java`, `InvokeLauncher.java` | 항상 |
| `skills/generate-dbjob-tests/templates/` | `DbJobEnv.java`, `DbJobAdapter.java`, `JavaSerial.java` | 항상 |
| `skills/generate-dbjob-tests/templates/` | 어댑터 `.java` | **진입점들의 `adapter_java_class`에 해당하는 어댑터만 복사한다.** 대상 진입점들의 batch-map에서 `adapter_java_class` 값을 모아 중복을 없애고, 이름이 같은 `<값>.java` 파일만 복사한다. 쓰지 않는 어댑터를 복사하지 않는다 |

주입 러너 소스 `skills/generate-dbjob-tests/templates/override/io/bbtg/override/<inject_runner>.java`(패키지 `io.bbtg.override`, 이름은 어댑터 `inject_runner` 값)는 테스트에 복사하지 않는다. `run-dbjob-tests --build-override`가 컴파일해 `override.jar`에 넣는다. `selftest_support` 아래 파일(진단·가짜 어댑터용)은 복사하지 않는다. 진단 테스트가 필요한 경우를 빼고 `blackbox/diagnostic/`을 만들지 않는다.

batch-map 디렉터리는 한 곳으로 유지한다. 다른 라이브러리의 동거 잡을 주차할 때 `DbJobEnv`가 같은 디렉터리의 그 라이브러리 batch-map을 읽는다(`test.dbjob.batch-map-dir`, 기본 `.bbtg/artifacts/batch-map`).

### 생성 규칙

1. 클래스에 `@Tag`(저장소 규약 우선), `@Execution(CONCURRENT)`, `@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)`를 달고 격리 모드별 락(D0 표)을 단다(DB5).
2. 메서드마다 `String tid = BatchLauncher.nextTid();`. `isolated_instance`는 `TestSchema.create(tid)`와 `DbJobEnv.startInstance(`를 try-with-resources로 연다.
3. **setup 먼저, 트리거 나중**(DB4). `startup` 모드는 setup이 인스턴스 기동보다 먼저 끝나야 한다.
4. `STEM`은 batch-map의 `file_stem`이다. 문자열 리터럴로 한 번만 쓰고, 스케줄러 테이블 이름은 쓰지 않는다(DB6).
5. 대기 시한은 정수 리터럴. `startInstance`의 allowance는 프로브의 `recommended_allowance_seconds`다.
6. **데이터**: `data.encoding`이 `void`이면 `null`, `json`이면 `DbJobEnv.json("…")` 문자열 리터럴(대상 `java_release` ≥ 15 이면 텍스트 블록도 된다), `java_builtin`이면 `JavaSerial.of(…)`(JDK 타입만, 사용자 정의 클래스 금지). 그 밖의 인코딩은 `trigger.path == inject`이고 JSON 문자열을 `DbJobEnv.invoke`에 넘긴다.
   - 직렬화기가 프로필에 묶여 있으면(`--spring-profile`로 재판정하면 `data.encoding`이 바뀌는 진입점) 같은 테스트가 두 프로필에서 돌도록 `DbJobEnv.data(STEM, <JSON 리터럴>, <JDK 값>)`을 쓴다. 실행 시 batch-map `data.encoding`을 읽어 `json`이면 JSON 리터럴의 UTF-8, `java_builtin`이면 `JavaSerial.of(<JDK 값>)`, `void`면 `null`을 돌려준다(그 밖은 `AssertionError`).
7. **공유 모드 정리**: `finally`에서 `DbJobEnv.cleanup(db, handle)`과 tid 범위 업무 DELETE를 한다.
8. **외부 호출 5xx 케이스**: 재시도가 있는 잡은 `warnings`를 보고 WireMock 요청 수를 정확히 1이 아니라 1 이상으로 단언한다. 재시도 없음이 보장될 때만 정확히 1이다.
9. **고착 진단**: one-time이 실행 중 상태에서 멈춘 메시지가 나오면 잡 본문이 막혀 있는 것이다. 테스트 시한을 늘리지 말고 원인(외부 호출 블로킹 등)을 보고한다.

### 코드 패턴

`tests/validate-fixtures/dbjob-valid/`에 컴파일되는 정본이 있다. 아래는 그 발췌다.

**테스트별 인스턴스(recurring 당기기, `isolated_instance`):**

```java
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
class JobrunrSettleDailyDbJobBlackBoxTest {

    private static final String STEM = "jobrunr-settle-daily";

    @Test
    void success_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid)) {
            s.db().executeFile("sql/jobrunr-settle-daily-setup.sql", J8.mapOf("TID", tid));          // DB4: 기동 전 setup
            try (DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, J8.listOf(), Duration.ofSeconds(40))) {
                DbJobEnv.Handle h = app.trigger();
                DbJobEnv.Completion c = app.awaitCompletion(h, Duration.ofSeconds(60));
                assertTrue(c.succeeded(), c.toString());
                assertEquals(3, s.db().count("SELECT COUNT(*) FROM SETTLEMENT WHERE status = 'DONE'"));
            }
        }
    }

    @Test
    void noTarget_settleDaily() throws Exception {
        String tid = BatchLauncher.nextTid();
        try (TestSchema s = TestSchema.create(tid);
             DbJobEnv.Instance app = DbJobEnv.startInstance(tid, STEM, s, J8.listOf(), Duration.ofSeconds(40))) {
            DbJobEnv.Completion c = app.awaitCompletion(app.trigger(), Duration.ofSeconds(60));   // DB3: 부정 단언 전 장벽
            assertTrue(c.succeeded(), c.toString());
            assertEquals(0, s.db().count("SELECT COUNT(*) FROM SETTLEMENT"));
        }
    }
}
```

**공유 SUT(one-time INSERT, `shared_correlated`):**

```java
@Execution(CONCURRENT)
@ResourceLock(value = "batch:global", mode = ResourceAccessMode.READ)
@ResourceLock(value = "dbjob:dbscheduler:notify-user", mode = ResourceAccessMode.READ)
@ResourceLock(value = "table:NOTIFICATION", mode = ResourceAccessMode.READ)
class DbschedulerNotifyUserDbJobBlackBoxTest {

    private static final String STEM = "dbscheduler-notify-user";

    @Test
    void success_notifyUser() throws Exception {
        String tid = BatchLauncher.nextTid();
        SchemaDb db = DbJobEnv.sharedDb();
        DbJobEnv.Handle h = DbJobEnv.insertOneTime(db, STEM, tid + "-1", JavaSerial.of(tid + "-u1"));
        try {
            DbJobEnv.Completion c = DbJobEnv.awaitCompletion(db, h, Duration.ofSeconds(30));
            assertTrue(c.succeeded(), c.toString());
            assertEquals(1, db.count("SELECT COUNT(*) FROM NOTIFICATION WHERE user_id = ?", tid + "-u1"));
        } finally {
            DbJobEnv.cleanup(db, h);
            db.update("DELETE FROM NOTIFICATION WHERE user_id LIKE ?", tid + "%");
        }
    }
}
```

**`serialized`(기준선 차분)**: 클래스에 `@ResourceLock("dbjob:<lib>:<이름>", READ_WRITE)`와 접근 테이블마다 `table:<T>` READ_WRITE를 단다. 트리거 전에 기준선을 읽고, 완료 뒤 차분을 단언한다.

```java
long before = DbJobEnv.sharedDb().count("SELECT COALESCE(SUM(view_count),0) FROM PAGE_STATS");
DbJobEnv.Handle h = DbJobEnv.nudge(DbJobEnv.sharedDb(), STEM);
DbJobEnv.Completion c = DbJobEnv.awaitCompletion(DbJobEnv.sharedDb(), h, Duration.ofSeconds(60));
assertTrue(c.succeeded(), c.toString());
long after = DbJobEnv.sharedDb().count("SELECT COALESCE(SUM(view_count),0) FROM PAGE_STATS");
assertEquals(1, after - before);
```

**주입 폴백(`trigger.path == inject`):**

```java
@Test
void injectSuccess_sendMail() throws Exception {
    String tid = BatchLauncher.nextTid();
    try (TestSchema s = TestSchema.create(tid)) {
        WireMockStubs.register(J8.readString(Paths.get("src/test/resources/wiremock/dbscheduler-send-mail-ok.json"))
                .replace("${TID}", tid));
        InvokeLauncher.Result r = DbJobEnv.invoke(tid, "dbscheduler-send-mail", s,
                String.format("{\"mailId\":\"%s-m1\",\"to\":\"a@example.com\",\"template\":\"WELCOME\"}", tid), Duration.ofSeconds(90));
        assertTrue(r.invoke().ok(), r.invoke().toString());
        assertEquals(1, s.db().count("SELECT COUNT(*) FROM MAIL_LOG WHERE mail_id = ? AND status = 'SENT'", tid + "-m1"));
    }
}
```

주입은 SUT 컨텍스트에 bbtg 빈 4개(2차 3개 + 어댑터가 지정한 주입 러너 `inject_runner`)를 넣는 그레이박스 경로다. 이 사실을 사용자에게 알린다.

**비진입점 잡 완료 대기(`awaitJobsDone`)**: 진입점이 아닌 잡(다른 코드가 enqueue한 잡)을 호출자 테스트가 기다려야 하면 `DbJobEnv.awaitJobsDone(db, stem, signatureContains, timeout)`을 쓴다. 서명이 일치하는 잡이 1건 이상 있고 모두 끝날 때까지 기다린다. 시한 안에 못 끝나고 서버가 꺼져 있을 가능성이 있으면 메시지에 해당 설정 이름이 붙는다. 서버 활성화는 사용자 compose 설정 몫이고 자동으로 바꾸지 않는다.

## D5: 정적 검증

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/check-test-code/cli.py --profile dbjob \
  --batch-map .bbtg/artifacts/batch-map/<file_stem>.json \
  --java-file src/test/java/<pkg>/blackbox/<Pascal>DbJobBlackBoxTest.java \
  --wiremock-dir src/test/resources/wiremock --sql-dir src/test/resources/sql \
  --internal-package <앱 패키지>
```

`--profile dbjob`은 `--batch-map`이 필수다(DB5·DB6의 판정 근거). 없으면 exit 2다.

| 규칙 | 내용 |
|---|---|
| DB1 | 인프로세스·SUT 결합 금지, 스케줄러 라이브러리 import 금지, 데이터는 리터럴만 |
| DB2 | 업무 DB 단언 + 완료 결과 단언 둘 다, 로그 단언 금지 |
| DB3 | 부정 단언 앞에 `awaitCompletion(`·`invoke(`·`awaitJobsDone(` 선행 |
| DB4 | setup이 트리거보다 앞, `TestSchema`·`Instance` 수명, `insertOneTime` 핸들은 `finally`에서 `cleanup(` |
| DB5 | 모드별 `@ResourceLock`, 공유 모드는 정적 `Db.` 금지, `isolated_instance`는 `TestSchema.create(` |
| DB6 | 스케줄러 테이블 이름(batch-map `meta.tables` 값)이 테스트 소스·`sql/`에 나오면 위반. `isolated_instance`는 teardown SQL 요구가 면제된다 |
| DB7 | 대상 호출의 `Duration`은 리터럴이고 각 10분 이하 |

위반(violation)이 0이 되어 exit 0이 될 때까지 수정·재검증한다. 헬퍼 메서드 안의 호출은 추적되지 않으므로 테스트 메서드 안에 직접 쓴다.

## D6: 실행·커버리지·뮤테이션

`run-tests/SKILL.md`의 **Phase 2~5를 그대로 따르되 Phase 1만 `run-dbjob-tests`로 대체**한다.

```bash
python3 "$CLAUDE_PLUGIN_ROOT"/skills/run-dbjob-tests/cli.py \
  --project-dir . --docker-compose docker/docker-compose.yml --project-name bbtg-gen-dbjob \
  --test-classes "<Pascal>DbJobBlackBoxTest" \
  --base-package <앱 패키지> \
  --db-url "jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC" --db-user dbjob_user --db-password dbjob_pass \
  --db-admin-user root --db-admin-password root_pass \
  --wiremock-url http://localhost:9091 --batch-parallelism 2
```

이 문서 속 `bbtg-gen-dbjob`, `dbjob_user/dbjob_pass`, `root/root_pass`, 포트, `dbjobdb`는 예제 리터럴이다. 프로젝트에 맞게 바꾼다.

- 실행기가 공유 SUT 기동·준비 게이트·누수 검사·중단 시 정리를 맡는다. `--no-shared`는 테스트별 인스턴스만 쓰는 실행에서만 쓴다.
- exit code: 0 성공, 1 테스트 실패(타임아웃·실행 건수 0·공유 SUT 사망 포함), 3 precheck·준비 게이트·프로브·예기치 않은 예외, 4 누수, 130 중단. **exit 4이면 green으로 주장하지 않는다.** 우선순위는 130 > 3·1 > 4다.
- 준비 게이트 시한 초과(`준비 게이트 시한 초과`)가 나오면 미준비 항목 이름이 함께 나온다. 시한을 늘리기 전에 그 항목(테이블, recurring 행, 주차, 컨테이너)을 먼저 확인한다.
- 커버리지: `assess-coverage`로 판정하고 미달이면 테스트를 보강한다(목표 70%+). 공유 SUT의 JaCoCo exec는 `--server-dir`로 함께 머지된다.
- 뮤테이션: `assess-mutation run`에 `--restart-cmd "docker compose -f docker/docker-compose.yml build dbjob dbjob-isolated"`, `--test-cmd "python3 … run-dbjob-tests/cli.py … --no-coverage"`를 넘긴다.
- 1·2·3a 테스트와 같은 스위트에서 돌릴 때는 `--server-dir`을 공유하고 `run-dbjob-tests --build-override`를 마지막에 실행한다.

## 어댑터 추가 가이드

같은 모양의 버전 변화(테이블·컬럼·상태 이름, 프로퍼티 키, 스케줄 문법, 기본값)는 어댑터 파일만 추가한다. 새 트리거 의미론은 계약 확장이다.

이 플러그인은 라이브러리 버전별 사실을 어댑터 한 쌍(Python 어댑터 + Java 어댑터)에 모았다. 새 버전을 지원하는 절차는 다음과 같다. 전체 계약과 설명은 `docs/dbjob-adapters.md`에 있다.

1. **Python 어댑터를 만든다.** `skills/common_lib/dbjob_adapters/` 아래에 새 모듈을 만들고 `base.DbJobAdapter`의 모든 필드·메서드를 채운다. 이전 어댑터를 상속해 바뀐 것만 덮어써도 된다. `registry.py`의 `ADAPTERS` 목록에 클래스를 한 줄 추가한다.
2. **Java 어댑터를 만든다.** `skills/generate-dbjob-tests/templates/` 아래에 `DbJobAdapter`를 구현하는 클래스를 만들고, selftest용 `main --dump-sql <meta.json>`을 둔다. Python 어댑터의 `java_class`가 이 클래스 이름이다.
3. **계약 selftest에 기대값을 추가한다.** `skills/common_lib/selftest.py`의 어댑터 계약 케이스(등록된 모든 어댑터에 파라미터화)에 스케줄 파싱 표, 테이블 이름 해석, 오버라이드, SQL 템플릿 parity 기대값을 넣는다.
4. **(선택) 버전 변형 fixture를 추가한다.** `tests/validate-fixtures/dbjob-static/` 아래에 버전만 다른 빌드 파일을 두고 `registry.select`의 정적 판정 케이스를 추가한다.
5. **런타임을 주장하려면 실측한다.** 실제 그 버전을 쓰는 앱으로 `run-dbjob-tests --probe-startup`(필요하면 `--adapter <lib>=<id>`로 강제)을 통과시키고, 통과한 버전만 어댑터의 `verified`에 넣는다. 실측 전에는 지원 범위(`supported`) 안이라도 "미검증 마이너" 경고가 붙는다.
6. **고치지 않는 것**: `skills/inspect-batch/dbjob_judge.py`, `skills/inspect-batch/detect_dbjob.py`의 판정 흐름, `skills/run-dbjob-tests/cli.py`, `skills/generate-dbjob-tests/templates/DbJobEnv.java`, 이 지시서의 지시 단계. 이 파일들에 테이블 이름·프로퍼티 키·상태 값·트리거 kind 문자열을 쓰면 `common_lib` selftest의 격리 lint가 실패한다. 분기가 필요하면 어댑터의 능력값(`capabilities`)으로 한다.
7. **검증한다.** JDK 17에서 `python3 tests/run_selftests.py --skill common_lib`(계약·Python·Java SQL 일치·격리 lint), `python3 tests/run_selftests.py --skill inspect-batch`(정적 판정), `python3 tests/run_selftests.py --skill generate-dbjob-tests`(Java 템플릿)를 차례로 실행해 모두 통과하고 SKIP이 0인지 확인한다.

예: JobRunr 10 어댑터를 추가할 때 만드는 파일.

```text
skills/common_lib/dbjob_adapters/jobrunr_v10.py          # Python 어댑터 (이전 어댑터 상속 가능)
skills/generate-dbjob-tests/templates/JobRunr10Adapter.java   # Java 어댑터 + main --dump-sql
skills/common_lib/dbjob_adapters/registry.py             # ADAPTERS 에 클래스 추가
skills/common_lib/selftest.py                            # 계약 selftest 기대값 추가
```

**약속의 범위.** "어댑터 파일만 추가하면 된다"는 약속은 같은 모양의 버전 변화에만 해당한다. 새 트리거 의미론(새 완료 신호, 새 트리거 단계, 행 INSERT가 가능해지는 변화 등)은 계약 확장이다. 이 경우 어댑터의 `capabilities`/`trigger_steps`에 값을 추가하고, 해석기(`DbJobEnv`와 실행기 게이트)에 그 단계를 한 번 구현한 뒤 모든 어댑터를 함께 갱신한다. 판정기는 능력값만 보므로 대개 고치지 않는다.

## 한계 (이번 릴리스)

- 지원 라이브러리·버전은 등록된 어댑터의 `supported` 범위다. 범위 밖 버전은 `generation: unsupported`이고, 강제 어댑터(`--adapter`)는 같은 어댑터 id로 실측한 `nudge_ok=true`가 있을 때만 허용된다.
- 런타임 지원 Spring Boot는 어댑터의 `runtime_boot_majors` 범위다. 그 밖은 정적 탐지와 `--list` 등재까지만 하고 생성하지 않는다.
- 스케줄을 영속화하는 task 종류, 비 SQL 저장소는 생성하지 않는다(`persistent_schedule:`, `non_sql_storage:`).
- 테스트별 스키마(`isolated_instance`)는 MySQL/MariaDB만이다. PostgreSQL은 run 스키마가 없고 공유 SUT와 tid 범위 teardown으로 처리하며, 컨테이너 누수만 검사한다. 기존 볼륨은 DDL 파일을 다시 적용하려면 `down -v`가 필요하다.
- 주차할 수 없는 동거 잡(영속 스케줄, 런타임 동적 등록)은 `coexisting[].parkable=false`로 기록되고, 대상 테이블과 겹치면 대상이 `coexisting_conflict:`로 내려간다. 주차 경쟁은 사후 검사로 검출하며, 걸리면 "비대상 recurring … 테스트 중 실행됨" 메시지로 실패한다.
- 동거 하드코딩 cron이 기동~주차 구간에 걸리면 컨테이너를 띄우지 않고 실패한다. 다른 시각에 다시 실행한다.
- JSON 직렬화기의 이름 변환 설정은 해석하지 않는다. 데이터 클래스 필드 이름을 그대로 쓴다.
- 주입 폴백은 Boot 로더 레이아웃, override.jar 기동, JSON 바인딩이 모두 확인됐을 때만 쓴다. 그 밖은 `injection_unavailable:` 사유로 생성하지 않는다. 주입 경로는 SUT 컨텍스트에 bbtg 빈 4개를 넣는다.
- DB1~DB7 검사는 헬퍼 메서드 안의 호출을 추적하지 않는다. 부정 단언 인식은 문법 패턴까지다.
- 1·2·3a 실행기와 함께 쓰면 `override.jar`는 마지막에 빌드한 실행기의 것이 남는다. `run-dbjob-tests --build-override`를 가장 마지막에 실행한다.
