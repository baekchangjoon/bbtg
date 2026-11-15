# BBTG — Black-Box Test Generator

> [한국어](README.md) · 🇬🇧 **English** (this document)
>
> `examples/batch/README.md`, `tests/e2e/batch/README.md` and the `skills/*/SKILL.md` files are available in Korean only.

<p align="center">
  <a href="https://github.com/baekchangjoon/bbtg/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/baekchangjoon/bbtg/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache--2.0-blue.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white">
  <img alt="Java" src="https://img.shields.io/badge/Target-Java%2FSpring-orange">
  <img alt="Claude Code Plugin" src="https://img.shields.io/badge/Claude%20Code-Plugin-d97757">
  <a href="README.en.md"><img alt="Docs" src="https://img.shields.io/badge/Docs-KO%20%7C%20EN-green"></a>
</p>

BBTG (Black-Box Test Generator) is a [Claude Code plugin](https://docs.claude.com/en/docs/claude-code/plugins) that automatically generates black-box integration tests for Java/Spring APIs based on static analysis.

It verifies the actual server without internal mocking, and runs the entire process — from source code analysis through test code generation to coverage measurement — as a pipeline.

## Key features

- Pure HTTP request/response verification with RestAssured
- External integration stubbing with WireMock
- DB state verification via direct JDBC
- 29 skills (6 orchestration, 20 analysis/execution/operations, 3 load testing) covering everything from source code analysis to execution and verification
- Black-box tests for Spring Batch 5.x Jobs and one-shot Runners (`CommandLineRunner`/`ApplicationRunner` implementations; Spring Cloud Task apps count when they use these interfaces) — 6.x is detection-only, execution unverified. Supported DBs: MySQL/MariaDB/PostgreSQL
- Black-box tests for `@Scheduled` and Quartz scheduled jobs — triggered by an injected invoker or a one-shot property override, isolated by a per-test DB schema (MySQL/MariaDB)
- Black-box tests for `@KafkaListener` and `@RabbitListener` message listeners — messages are published to a real Kafka/RabbitMQ broker and only DB state, DLT/DLQ arrivals and reply messages are observed. Three isolation modes (`shared_correlated`, `isolated_instance`, `serialized`); JMS/SQS are static detection only
- Black-box tests for JobRunr 9.x recurring jobs and db-scheduler 16.x RecurringTask/OneTimeTask (DB-backed jobs) — a job is triggered by pulling a scheduler-table row forward or inserting one, the test waits for the row's completion signal, and then asserts only on business DB state and WireMock. Version-specific values live only in version adapters (`jobrunr_v9`, `dbscheduler_v16`)
- JaCoCo server-side coverage measurement

---

## BBTG structure

```
bbtg/
├── .claude-plugin/
│   ├── plugin.json          # plugin manifest
│   └── marketplace.json     # local marketplace (for installation)
├── README.md
├── README.en.md             # English edition
├── docs/                    # design docs (specs), requirements specs, implementation plans
├── examples/                # frozen artifacts from real runs (HTTP sample, batch/, scheduled/, listener/, dbjob/)
├── tests/                   # fixture projects (springboot-*), unit and E2E runners (run_tests.py, e2e/)
├── tools/                   # helper scripts (e.g. sanitize_examples.py)
├── commands/                # slash commands
│   ├── create.md            # /bbtg:create — test generation
│   └── run.md               # /bbtg:run — test execution + coverage
└── skills/                  # skills auto-discovered by Claude Code
    ├── generate-tests/          # test generation pipeline (Pre-Step → Step 6; the Step 6 execution/supplement procedure is defined in run-tests)
    ├── run-tests/           # test execution + coverage supplement loop
    ├── inspect-batch/       # Spring Batch Job/Runner entry point detection + batch-map artifact
    ├── run-batch-job/       # runs the batch container N times + merges per-run JaCoCo exec files
    ├── generate-batch-tests/    # batch test generation pipeline (+ templates/: BatchLauncher.java, BatchMeta.java)
    ├── run-scheduled-job/       # runs scheduled tests: override jar build + startup probe + merges per-run JaCoCo exec files
    ├── generate-scheduled-tests/    # scheduled test generation pipeline (+ templates/: ScheduledLauncher, InvokeLauncher, QuartzMeta, etc.; templates/override/: injected invoker beans)
    ├── run-listener-tests/      # runs listener tests: shared SUT startup + readiness gate + broker resource registry/leak gate + override jar build and startup probe
    ├── generate-listener-tests/ # listener test generation pipeline (+ templates/: ListenerEnv, KafkaProbe, RabbitProbe, ListenerLauncher; templates/override/: ListenerIsolationConfig)
    ├── run-dbjob-tests/         # runs DB-backed job tests: shared SUT startup + readiness gate (incl. parking) + schema registry/leak gate + override jar build and startup probe
    ├── generate-dbjob-tests/    # DB-backed job test generation pipeline (+ templates/: DbJobEnv, DbJobAdapter, JobRunr9Adapter, DbScheduler16Adapter, JavaSerial; templates/override/: DbJobInvokeRunner)
    ├── common_lib/               # common library (Java parser, ER graph, logger, shared SUT lifecycle shared_sut.py, version adapters dbjob_adapters/, shared generator Java templates java_templates/: TestSchema, SchemaDb, etc.)
    ├── inspect-stack/         # project technology stack detection
    ├── dependency-map/          # Controller dependency tree analysis
    ├── scan-test-assets/      # scans existing test assets (duplicates/support classes/tag conventions/build filters)
    ├── plan-tests/       # generates the required test case artifact
    ├── mutate-red-params/ # RED-parameter-based Invalid Input mutation test generation
    ├── inspect-auth/        # authentication flow analysis
    ├── find-external-calls/    # external integration detection
    ├── derive-test-data/        # DB table/column analysis + fixture SQL generation
    ├── check-test-code/       # static verification of test code
    ├── prepare-test-env/           # test environment setup
    ├── server-coverage/            # JaCoCo coverage measurement
    ├── assess-coverage/         # coverage judgment + uncovered analysis + TAUTOLOGY warning
    ├── assess-mutation/         # mutation sufficiency gate (complements coverage)
    ├── troubleshoot-failures/         # test failure diagnosis (29 diagnostic categories)
    ├── triage-ci-failures/    # CI test failure analysis (Jira + GitHub integration, requires skills/.env)
    ├── k6-perf-test/          # generates K6 load test scripts for AWS DLT
    ├── locust-perf-test/      # generates Locust load test scripts for AWS DLT
    └── jmeter-perf-test/      # generates JMeter test plans (.jmx) for AWS DLT
```

---

## Prerequisites

The following programs must be installed in the environment where BBTG runs.

| Program | Purpose | Install guide |
|---------|------|------------|
| Python 3.9+ | Runs the static analysis skills (minimum 3.9 — CI runs a 3.9 syntax gate; 3.12/3.13 is the CI test matrix) | [python.org](https://www.python.org/downloads/) |
| Docker Desktop or Docker Engine + Compose | Builds the test server/DB/WireMock environment | [docker.com](https://www.docker.com/products/docker-desktop/) |
| Java (JDK) | Builds and runs the tests. Install a version matching the target project's Java version. **The batch, scheduled, listener and DB-backed job pipelines require JDK 17 or later on the host** (the target SUT may be Java 8 to 21; use `--build-java-home` to build the SUT with another JDK) | [adoptium.net](https://adoptium.net/) |
| Gradle or Maven (the batch pipelines also support Ant and Eclipse projects) | Project build system. For the build and version range of the batch pipelines see the [Supported builds and versions](#supported-builds-and-versions) table. Ant projects need Apache Ant 1.10+ on the host (`ant` or `ANT_HOME`) | Included in the target project |
| (Optional) `skills/.env` | For `triage-ci-failures` only. `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_TOKEN`, `GITHUB_TOKEN` | This skill performs **write** operations — commenting on Jira issues and transitioning their status — so do not create this file if you do not use it |

The target project must already declare, in its `pom.xml`/`build.gradle`, the test dependencies used by the generated tests — JUnit 5 (Jupiter), RestAssured, the JDBC driver for the target DB, and WireMock (`org.wiremock:wiremock-standalone`) when external HTTP integrations are stubbed. The OpenTelemetry Java Agent JAR is downloaded to `target/otel-agent/` in the Pre-Step (internet access required). BBTG does not add dependencies to build files automatically. Without them the generated tests will not compile, so add them first.

---

## Installation

### 1. Prepare the source

This repository directory itself is the local marketplace (`source: "./"` in `.claude-plugin/marketplace.json`). Clone the repository and use that path in the next step (it is a private repository, so access permission is required):

```bash
git clone git@github.com:baekchangjoon/bbtg.git
```

### 2. Install the plugin in Claude Code

In a Claude Code session, register the bbtg directory as a local marketplace and install the plugin:

```
/plugin marketplace add /path/to/bbtg
/plugin install bbtg@bbtg
```

The current plugin version is **1.9.0** (`.claude-plugin/plugin.json`). Plugin developers: after updating the source, you must bump the `version` in `.claude-plugin/plugin.json` and run update from `/plugin` for the installed copy to change. It does not update under the same version.

Installing automatically registers 29 skills (the 6 orchestration skills `generate-tests`, `run-tests`, `generate-batch-tests`, `generate-scheduled-tests`, `generate-listener-tests` and `generate-dbjob-tests` + 20 analysis/execution/operations skills including `run-dbjob-tests` + 3 load testing skills) and
the slash commands (`/bbtg:create`, `/bbtg:run`).
There is no need to copy files into the target project — the scripts inside the skills run directly from the plugin path (`${CLAUDE_PLUGIN_ROOT}`).

### 3. Python dependencies

Install the packages used by the static analysis skills:

```bash
pip install -r requirements.txt
```

`requirements.txt` declares `tree-sitter` and `tree-sitter-java`. The load testing skills (k6/locust/jmeter) install the `requirements.txt` in each skill directory separately.

### (Optional) Prepare reference data

Create a `.bbtg/` directory at the project root and place reference data in it to improve test accuracy:

```bash
mkdir -p .bbtg/references .bbtg/artifacts
```

| Type | File pattern | Location | Purpose |
|------|----------|------|------|
| DDL | `*.sql` | `.bbtg/references/` | DB schema reference: table structure, FKs, triggers, etc. |
| API spec | `*api*.yml`, `*api*.yaml` | `.bbtg/references/` | Cross-checks endpoint request/response specs |

---

## Quick start

### Test generation: first prompt example

Once the plugin and the Python dependencies are installed, make a request like the following in Claude Code (or use the `/bbtg:create` command):

```
Generate a Black-Box API Integration Test for the file
src/main/java/com/example/controller/OrderController.java.
```

BBTG runs the pipeline (Pre-Step → Step 0–6) and, for example, produces the following artifacts for the `POST /order/create` endpoint:

- Test code: `src/test/java/.../OrderCreatePostBlackBoxTest.java`
- Setup/Teardown SQL: `src/test/resources/sql/order-create-post-setup.sql`, `order-create-post-teardown.sql`
- WireMock stubs: `src/test/resources/wiremock/order-create-post-{external}-{scenario}.json` (when external integrations exist)
- `src/test/resources/junit-platform.properties` (parallel enablement setting when `@Execution(CONCURRENT)` is used)

File names follow the `{PathPascal}{HttpMethod}BlackBoxTest.java` and `{path-kebab}-{http-method}-setup.sql` conventions. The HTTP method is always appended so that GET/POST on the same path do not collide. If the target repository already has a test naming convention (detected in Step 0.5), that convention takes precedence.

`/bbtg:create` does not stop at code generation and static verification (Step 5-B); it continues through Step 6 — starting the Docker environment, running the tests, and judging/supplementing coverage. That is, a single `/bbtg:create` starts Docker containers for the target project and actually runs the tests. `/bbtg:run` below is used on its own to re-run and supplement already-generated tests or to run the mutation gate.

### Batch test generation: prompt example

A Spring Batch Job or a `CommandLineRunner`/`ApplicationRunner` implementation runs as its own process rather than over HTTP, so it uses a dedicated pipeline (`generate-batch-tests`). Point `/bbtg:create` at the Job configuration class or the Runner and it is routed there:

```
Generate batch black-box tests for settlementJob in
src/main/java/com/example/settle/SettlementJobConfig.java.
```

The outputs are `{Job}BatchBlackBoxTest.java`, per-Job setup/teardown SQL, and WireMock stubs (isolated per run by a URL prefix). `run-batch-job` executes them. See the "Batch (Spring Batch) testing" section below.

**Prerequisites (batch):** JDK 17 on the host (`run-batch-job` calls `mvn`/`java` on the host), Docker + compose v2, tree-sitter for full analysis (`pip install -r requirements.txt`), and the target app must build a runnable jar (Spring Boot fat jar).

**Routing:** `/bbtg:create` uses the HTTP pipeline (`generate-tests`) when the target file has `@RestController`/`@Controller`; otherwise it runs `inspect-batch --list` and uses the batch pipeline when the Job/Runner is listed as an entry point. If neither or both apply, it asks the user. A `@Scheduled` method or a Quartz Job is listed by `inspect-batch --list` as a `scheduled_method`/`quartz_job` entry point and is routed to the scheduled pipeline (`generate-scheduled-tests`); the routing decision always runs a fresh `inspect-batch --list`. A `@KafkaListener`/`@RabbitListener` is listed as a `message_listener` entry point and is routed to the listener pipeline (`generate-listener-tests`). JobRunr `@Recurring`/`scheduleRecurrently` and db-scheduler `RecurringTask`/`OneTimeTask` are listed as `db_job` entry points and are routed to the DB-backed job pipeline (`generate-dbjob-tests`).

| Kind listed by `inspect-batch --list` | Pipeline |
|---|---|
| `@RestController`/`@Controller` (no listing needed) | `generate-tests` |
| `batch_job` / `runner` | `generate-batch-tests` |
| `scheduled_method` / `quartz_job` | `generate-scheduled-tests` |
| `message_listener` | `generate-listener-tests` (JMS/SQS are only reported as `generation: unsupported`) |
| `db_job` | `generate-dbjob-tests` (out-of-range versions and undecidable entry points are only reported as `generation: unsupported`) |
| Several kinds mixed | the instruction files run in the order batch → scheduled → listener → db_job, with the pre-step done once (when both batch and scheduled are present, both instruction files run) |
| None of the above, or coexists with a Controller | ask the user |

Running generated batch tests (`/bbtg:run`):

```
/bbtg:run SettlementJobBatchBlackBoxTest
```

`/bbtg:run` picks the runner by class name — `*BatchBlackBoxTest`/`*RunBlackBoxTest` go to `run-batch-job`, `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` to `run-scheduled-job`, `*ListenerBlackBoxTest` to `run-listener-tests`, `*DbJobBlackBoxTest` to `run-dbjob-tests`, and everything else to `run-tests`. The E2E suite that checks the whole batch pipeline against the sample project is `python3 tests/e2e/batch/run_e2e.py` (select cases with e.g. `--case E2E-B1`; Docker required).

> `$CLAUDE_PLUGIN_ROOT/skills/<x>/cli.py` in the docs is the installed plugin path. When running from a clone of this repository, it is the same as `python3 skills/<x>/cli.py` from the clone root.

### Scheduled job test generation: prompt example

A `@Scheduled` method or a Quartz Job has no HTTP request and no process exit; the scheduler calls it. It therefore uses a dedicated pipeline (`generate-scheduled-tests`):

```
Generate a scheduled black-box test for settleDaily in
src/main/java/com/example/settle/SettleScheduler.java.
```

**Prerequisites (scheduled):** Docker + Compose v2; JDK 17 on the host `PATH` (or `JAVA_HOME`) and Maven (`mvn` — `--include-tags` is Maven-only); free ports 13307 (MySQL) and 9091 (WireMock) as generated in the compose file; a MySQL/MariaDB admin account for schema isolation (`CREATE DATABASE`/`GRANT` — `--db-admin-user`/`--db-admin-password`); tree-sitter for full analysis (`pip install -r requirements.txt`); and the target app must build a fat jar. Per-test schema isolation supports MySQL/MariaDB only; use `--isolation lock` for PostgreSQL.

**First-run flow:** `/bbtg:create` does not stop at code generation; it continues into the Docker runs (B6, including the mutation gate). On the example (6 entry points) the whole run took about 9 minutes. The first time, it also performs the Pre-Step: `mvn -q -DskipTests package`, `run-scheduled-job --build-override` (the override jar), and `--probe-startup` (measures startup time and yields the allowance `recommended_allowance_seconds`).

The outputs are `{Class}{Method}ScheduledBlackBoxTest.java` (`*QuartzBlackBoxTest.java` for Quartz), per-test setup SQL, and WireMock stubs. `/bbtg:run` sends `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` to `run-scheduled-job`; when they are mixed with batch tests, it runs both runners in sequence and shares `--server-dir`. See the "Scheduled job (@Scheduled / Quartz) testing" section below.

Running a generated scheduled test (`/bbtg:run`):

```
/bbtg:run SettleSchedulerSettleDailyScheduledBlackBoxTest
```

### Message listener test generation: prompt example

A `@KafkaListener` or `@RabbitListener` is invoked by a broker message, with no HTTP request and no process exit, so it uses a dedicated pipeline (`generate-listener-tests`):

```
Generate a listener black-box test for onOrderCreated in
src/main/java/com/example/order/listener/OrderEventListener.java.
```

**Prerequisites (listener):** Docker + Compose v2; JDK 17 on the host `PATH` (or `JAVA_HOME`) and Maven; tree-sitter for full analysis (`pip install -r requirements.txt`); and the target app must build a fat jar. The generated compose file uses the images `apache/kafka:3.8.0` (Kafka), `rabbitmq:3.13-management` (RabbitMQ), `mysql:8` and `wiremock/wiremock:3.5.4`, and these default host ports must be free: Kafka `19092`, RabbitMQ `5673` (AMQP) and `15673` (management), MySQL `13307`, WireMock `9091` (configurable with `prepare-test-env --kafka-host-port` / `--rabbit-host-port` / `--rabbit-mgmt-host-port`; PostgreSQL is published on `15432`). The target project's test classpath must contain `kafka-clients` (Kafka listeners) and `amqp-client` (Rabbit listeners) — the generator does not edit build files automatically; when they are missing it only tells you how to add them.

**Environment setup:** The Pre-Step runs `prepare-test-env --path . --write-ddl docker/init-db` and saves `recipes.compose_listener` from its JSON output as `docker/docker-compose.yml`, which gives you a compose file that includes the brokers. `/bbtg:create` does this automatically; to do it by hand, follow the Pre-Step section of `skills/generate-listener-tests/SKILL.md`. If you changed the host ports from the defaults, pass the matching values to `run-listener-tests` as `--kafka-bootstrap` / `--rabbit-url` / `--rabbit-mgmt-url`.

**First-run flow:** `/bbtg:create` does not stop at code generation; it continues through step L6 (Docker execution, coverage assessment, mutation gate). The first run is long because it includes the Pre-Step (`mvn -q -DskipTests package`, `--build-override`, `--probe-startup`) and the image build. The full E2E reference run took 2080 s.

The outputs are `{Class}{Method}ListenerBlackBoxTest.java`, per-test setup SQL, WireMock stubs, and the support classes (`ListenerEnv`, `KafkaProbe`, `RabbitProbe`, `ListenerLauncher`). `/bbtg:run` sends `*ListenerBlackBoxTest` to `run-listener-tests`. When mixed with batch or scheduled tests it runs `run-batch-job` → `run-scheduled-job` → `run-listener-tests` in sequence; when scheduled and listener tests are used together, run `run-listener-tests --build-override` last (the override.jar from `run-scheduled-job` has no `ListenerIsolationConfig`). See the "Message listener (Kafka / RabbitMQ) testing" section below.

Running a generated listener test (`/bbtg:run`):

```
/bbtg:run OrderEventListenerOnOrderCreatedListenerBlackBoxTest
```

### Generating DB-backed job tests: example prompt

JobRunr and db-scheduler keep the next run time and the completion state as rows in DB tables, so they use a dedicated pipeline (`generate-dbjob-tests`):

```
Generate a DB-backed job black-box test for the notify-user task in
src/main/java/com/example/dbjob/tasks/NotifyTaskConfig.java.
```

**Prerequisites (DB-backed jobs):** Docker + Compose v2; JDK 17 on the host `PATH` (or `JAVA_HOME`) and Maven; tree-sitter for full analysis (`pip install -r requirements.txt`); and the target app must build a fat jar. The generated compose file uses `mysql:8` and `wiremock/wiremock:3.5.4`, and the default host ports MySQL `13307` and WireMock `9091` (same as the batch, scheduled and listener pipelines) must be free. Per-test schemas (`isolated_instance`) are available on MySQL/MariaDB only, and the DB account needs schema creation and GRANT privileges.

**Environment setup:** The Pre-Step runs `prepare-test-env --path . --write-ddl docker/init-db`, which produces the compose recipe (`recipes.compose_dbjob`, services `dbjob` and `dbjob-isolated`) and the db-scheduler DDL (`docker/init-db/04-dbscheduler-<db>.sql`, only when the app does not create the table itself); when there is an injection target it builds the override jar with `run-dbjob-tests --build-override`. Then `run-dbjob-tests --probe-startup` starts the SUT once, measures the library versions, the startup time and whether a row can be pulled forward, writes `.bbtg/artifacts/test-env/dbjob-startup.json`, and `inspect-batch --dbjob <lib>:<id>` re-judges the entry point with that measurement. When used together with the batch, scheduled or listener runners, run `run-dbjob-tests --build-override` last. For the full procedure follow the Pre-Step of `skills/generate-dbjob-tests/SKILL.md`.

The outputs are `{Lib}{Name}DbJobBlackBoxTest.java`, per-entry-point setup/teardown SQL, WireMock stubs, and the support classes (`DbJobEnv`, `DbJobAdapter`, the version adapter implementation, `JavaSerial`, plus the batch and scheduled support classes). `/bbtg:run` sends `*DbJobBlackBoxTest` to `run-dbjob-tests`. When mixed with other tests it runs `run-batch-job` → `run-scheduled-job` → `run-listener-tests` → `run-dbjob-tests` and shares `--server-dir`. See the "DB-backed job (JobRunr / db-scheduler) testing" section below.

Running generated DB-backed job tests (`/bbtg:run`):

```
/bbtg:run DbschedulerNotifyUserDbJobBlackBoxTest
```

### Test execution: second prompt example

Once the test code has been generated, it is time to actually run the tests and measure coverage. Make a request like the following in Claude Code (or use the `/bbtg:run` command):

```
Run the generated OrderCreatePostBlackBoxTest and measure its coverage.
```

For connection information (server URL, DB, WireMock, etc.), BBTG automatically references the `.bbtg/artifacts/test-env/{ProjectName}.json` artifact generated in the Pre-Step of the test generation stage.

In the Pre-Step of the test generation pipeline, BBTG automatically generates the Docker environment files:

```
docker/
├── Dockerfile                    # builds the target service (WAR/JAR → image)
├── docker-compose.yml            # full test environment (app + DB + WireMock; LocalStack added when AWS integrations exist)
├── docker-compose.coverage.yml   # override for coverage runs (injects the JaCoCo agent; the OTEL agent is always attached via JDK_JAVA_OPTIONS in docker-compose.yml)
├── init-db/                      # DDL initialization scripts
├── jacoco-agent/                 # JaCoCo agent JAR
├── jacoco-output/                # coverage exec file output
├── localstack-init/              # LocalStack initialization scripts (when AWS integrations exist)
└── conf-override/                # external library configuration overrides (when needed)
```

The OpenTelemetry Java Agent is placed at `target/otel-agent/opentelemetry-javaagent.jar`, and the Dockerfile copies this path. The app service attaches the OTEL agent via `JDK_JAVA_OPTIONS` and the JaCoCo agent via `JAVA_TOOL_OPTIONS` (injected by `server-coverage` as a host environment variable), keeping them separate. If the two agents are bundled into `JAVA_TOOL_OPTIONS` alone as a default, the moment `server-coverage` overwrites that value the OTEL agent is dropped and WireMock's baggage isolation breaks (measured in the `examples/` run).

When running tests, BBTG performs the following loop:

1. Start the app server (with the JaCoCo agent) + DB + WireMock (+ LocalStack) via `docker compose up`
2. Run the tests locally with Gradle/Maven (RestAssured → app server → DB/WireMock)
3. If RED, diagnose the logs with `troubleshoot-failures`, fix the test code/SQL/stubs, and re-run from step 2 (up to 3 times; if still RED, report to the user with the attempt history). If GREEN, proceed to the next step
4. Stop the app container → collect the JaCoCo exec file → generate the coverage report
5. Judge whether each target class has 70%+ instruction coverage
6. If below target, analyze the uncovered branches, add tests automatically, and re-run from step 1 (up to 3 iterations, separate from the RED loop in step 3)
7. After coverage PASS, run the mutation sufficiency gate (`assess-mutation`): reversibly inject defects into the production code, rebuild and restart (`docker/mutation-restart.sh`), and check that the tests actually fail. PASS when the sampled mutation score is 80% or higher with zero surviving highest-risk mutants. Insufficient samples / a RED baseline are reported as UNDETERMINED and do not block progress
8. If mutants survive, strengthen the assertions in the existing tests and re-run step 7 (up to 2 times). After the gate finishes, the source must be byte-for-byte identical to the original; if the working tree is dirty, it will not run without `--allow-dirty`


---

## Skill details

### Test generation pipeline skills

| Skill | Description |
|------|------|
| `inspect-stack` | Analyzes the project build files (pom.xml, build.gradle) and configuration files to detect the technology stack |
| `dependency-map` | Statically analyzes the Controller → Service → Mapper → SQL → DB table dependency tree and produces a Markdown artifact |
| `scan-test-assets` | Scans the test classes, covered endpoints, shared support classes, tag/naming conventions, and build task filters already present in the target repository, and predicts which build task actually selects each test. Prevents duplicate generation and blocks the situation where a build task finishes successfully while selecting zero tests (called a "vacuous green" in this document) ([design](docs/design/existing-test-asset-scan.md)) |
| `plan-tests` | Automatically derives the required Happy Path/Invalid Input/Error Path test cases from the branch conditions of RED parameters (the key request parameters used in branch conditions or equality comparisons in the service logic) and DTO Bean Validation constraints (@NotNull/@Size/@Min, etc.) |
| `mutate-red-params` | Applies mutation rules (NULL, EMPTY, SPECIAL_CHAR, etc.) to RED parameters to generate an Invalid Input test plan + Java code snippets (auth headers and response contracts are injected only from inspect-auth artifacts/measured values; TODO comments when unconfirmed) |
| `inspect-auth` | Analyzes the interceptor/filter chain to extract the headers required to pass authentication, throw branches, and DB dependencies |
| `find-external-calls` | Recursively walks the Controller DI chain to collect non-DI external integrations (new, static, HTTP) and event/message publication (Kafka, ApplicationEventPublisher, etc.) + decides the WireMock/consumer verification strategy |
| `derive-test-data` | Analyzes JPA Entities/MyBatis Mappers to automatically generate DB setup/teardown SQL for tests |
| `check-test-code` | Statically verifies the generated test code for forbidden keywords (@MockBean, etc.), internal imports, WireMock JSON validity, always-true assertions, and over-broad teardown SQL deletes |
| `prepare-test-env` | Generates test environment configuration information (server type, DB, build system) based on project analysis. For batch projects it also emits a `batch` section (e.g. whether the metadata schema must be provisioned). For listeners: a compose recipe that includes the brokers (`recipes.compose_listener`). For DB-backed jobs: a `dbjob` section, a compose recipe (`recipes.compose_dbjob`) and the scheduler DDL |

### Batch testing skills

| Skill | Description |
|------|------|
| `inspect-batch` | Detects Spring Batch Jobs (5.x) and `CommandLineRunner`/`ApplicationRunner` implementations and emits a batch-map JSON with the step structure, JobParameters contract, external calls, and `parallel_safety` (`partitioned`/`shared_scan`/`unknown`). 6.x is detection-only |
| `run-batch-job` | Runs the generated batch tests. One batch execution = one container (`docker compose run`), N executions in parallel; merges the per-run JaCoCo exec files into a report. Includes a label-scoped leak gate and timeout cleanup |
| `generate-batch-tests` | Orchestrates `inspect-batch` → `dependency-map`/`plan-tests`/`find-external-calls`/`derive-test-data` → code generation → `check-test-code --profile batch` → `run-batch-job`. Copies the `templates/BatchLauncher.java` and `BatchMeta.java` support classes into the target project |

### Scheduled job testing skills

| Skill | Description |
|-------|-------------|
| `generate-scheduled-tests` | Orchestrates `inspect-batch --list` (`scheduled_method`, `quartz_job`) → trigger path decision (injected invoker / property override) → `dependency-map`/`plan-tests`/`derive-test-data` → code generation → `check-test-code` → `run-scheduled-job`. Copies support classes such as `ScheduledLauncher`, `InvokeLauncher`, `QuartzMeta`, `TestSchema`, and the invoker override sources into the target project |
| `run-scheduled-job` | Runs the generated scheduled tests. Includes the override jar build (`--build-override`), the startup probe (`--probe-startup`), per-test DB schema isolation, per-run JaCoCo exec merging, a label-scoped leak gate and timeout cleanup |

`dependency-map` (`--entry-kind batch|runner`), `plan-tests` (`--entry-kind batch`), `check-test-code` (`--profile batch`), `derive-test-data`, and `scan-test-assets` are extended to accept batch input.

### Message listener testing skills

| Skill | Description |
|------|------|
| `generate-listener-tests` | Orchestrates `inspect-batch --list` (`message_listener`) → isolation mode and completion barrier decision → `dependency-map`/`plan-tests`/`find-external-calls`/`derive-test-data` → code generation → `check-test-code --profile listener` → `run-listener-tests`. Copies the support classes `ListenerEnv`, `KafkaProbe`, `RabbitProbe`, `ListenerLauncher` and the fallback-instance override source (`ListenerIsolationConfig`) into the target project |
| `run-listener-tests` | Runs the generated listener tests. Includes shared SUT startup and the readiness gate (target group partition assignment), the override jar build (`--build-override`), the startup probe (`--probe-startup`), a broker resource (topic / group / queue) registry with a leak gate (exit 4), cleanup on interrupt, and per-run JaCoCo exec merging |

### DB-backed job testing skills

| Skill | Description |
|------|------|
| `generate-dbjob-tests` | Orchestrates `inspect-batch --list` (`db_job`) → `inspect-batch --dbjob` re-judgement (version adapter selection, isolation mode, trigger path) → `dependency-map`/`plan-tests`/`find-external-calls`/`derive-test-data` → code generation → `check-test-code --profile dbjob` → `run-dbjob-tests`. Copies the support classes `DbJobEnv`, `DbJobAdapter`, the version adapter implementation (only the one named by the batch-map's `adapter_java_class`) and `JavaSerial` into the target project. Includes the adapter addition guide |
| `run-dbjob-tests` | Runs the generated DB-backed job tests. Includes shared SUT startup and the readiness gate (scheduler tables, active recurring rows, parking of non-target jobs), the override jar build (`--build-override`), the startup probe (`--probe-startup`), a run-schema / per-test-schema registry with a leak gate (exit 4), cleanup on interrupt, and per-run JaCoCo exec merging |

`dependency-map` (`--entry-kind dbjob`), `plan-tests` (`--entry-kind dbjob`) and `check-test-code` (`--profile dbjob`) also accept DB-backed job input.

### Test execution and coverage skills

| Skill | Description |
|------|------|
| `server-coverage` | Attaches a JaCoCo agent to the app server via Docker Compose to measure server-side coverage |
| `assess-coverage` | Parses the JaCoCo report (XML/HTML) to judge per-class coverage (PASS/FAIL) + analyze uncovered lines. States the scope of the output (whether methods are filtered), reports INSTRUCTION/BRANCH side by side, and attaches a TAUTOLOGY warning to methods with zero branches, where 100% coverage carries no information |
| `assess-mutation` | A sufficiency gate that reversibly injects high-risk defects (mutants) into the production code and verifies that the tests actually fail. Puts authentication/cryptography classes on the mandatory target list via `targets`, and records unexecuted mutants, uncovered operators, and the execution command in the artifact to prevent false PASSes. A complementary stage to the coverage gate ([design](docs/design/mutation-score-gate.md)) |
| `troubleshoot-failures` | On test failure, analyzes the Maven logs, automatically matches 29 diagnostic categories (28 log regexes: AUTH, DB, WireMock, FK, sequence contention, form-specific run failures, etc. + 1 source configuration check: JUnit parallelism not enabled), and suggests a direction for the fix |

### CI/operations skills

| Skill | Description |
|------|------|
| `triage-ci-failures` | Pipeline: query untriaged Jira tickets → download GitHub artifacts → collect failure data → root cause analysis → add Jira comments |

### Load testing skills

These operate separately from the functional test pipeline and generate script packages to upload to AWS Distributed Load Testing (DLT). Install each skill directory's `requirements.txt` (Jinja2, etc.) separately.

| Skill | Description |
|------|------|
| `k6-perf-test` | Generates K6 JavaScript load test scripts. Supports multi-step business flows, authentication (JWT/API Key/Basic/OAuth2), CSV test data, and teardown |
| `locust-perf-test` | Generates Locust Python load test scripts. Supports sequential task sets, per-user authentication, CSV data, and event-listener teardown |
| `jmeter-perf-test` | Generates JMeter test plans (.jmx). Supports multiple HTTP samplers, setUp ThreadGroup authentication, CSV Data Set Config, and teardown ThreadGroup |

### Common library

| Module | Description |
|------|------|
| `common_lib/source_parser.py` | tree-sitter-based Java source parser |
| `common_lib/inspector.py` | Common analysis utilities |
| `common_lib/entity_graph.py` | ER relationship graph |
| `common_lib/log_util.py` | Shared logger for the skills |
| `common_lib/build_meta.py` | Maven/Gradle build metadata and Java version detection (shared by inspect-stack and prepare-test-env) |
| `common_lib/shared_sut.py` | Broker-independent shared SUT lifecycle (startup, readiness gate skeleton, interrupt cleanup, exit codes), shared by `run-listener-tests` and `run-dbjob-tests` |
| `common_lib/dbjob_adapters/` | DB-backed job version adapters (`jobrunr_v9`, `dbscheduler_v16`) with the registry, DDL and isolation lint. Version-specific tables, columns, state values and property keys live only here |

---

## Project folder structure

BBTG creates the following directories and files at the target project root:

```
target-project/
├── .bbtg/
│   ├── references/                          # reference documents such as DDL and API specs (placed by the user)
│   └── artifacts/                           # skill artifacts (auto-generated) — generating skill → path
│       ├── test-env/{ProjectName}.json      #   prepare-test-env: test environment info
│       ├── dev-stack/{ProjectName}.md       #   inspect-stack: technology stack
│       ├── dependency-map/{Controller}_{method}.md  #   dependency-map: dependency tree
│       ├── test-assets/scan.json            #   scan-test-assets: existing test assets
│       ├── test-plan/{Class}_{Method}.md    #   plan-tests: test plan (+ cases.json: input for scan-test-assets --check-duplicate)
│       ├── key-params/{Class}_{Method}.json #   plan-tests: RED parameters (input for mutate-red-params)
│       ├── invalid-input-plan/{Class}_{Method}.md   #   mutate-red-params: Invalid Input mutation plan
│       ├── inspect-auth/{endpoint-slug}.json        #   inspect-auth: authentication flow
│       ├── find-external-calls/{Class}_{method}.json #  find-external-calls: external integrations & event publication ({Class}.json added with --include-di-analysis)
│       ├── test-data/                       #   derive-test-data: table/column analysis
│       ├── batch-map/{job}.json             #   inspect-batch: batch entry point structure and parallel_safety (batch projects)
│       ├── batch-runs/{RUN_ID}/             #   run-batch-job: per-run records and summary.json (batch projects)
│       ├── coverage/                        #   server-coverage · assess-coverage: coverage judgment
│       ├── mutation/                        #   assess-mutation: mutation plan/results/baseline
│       ├── diagnosis/                       #   troubleshoot-failures: failure diagnosis
│       └── test-results/                    #   run-tests: preserved execution result XML (surefire/gradle)
├── docker/
│   ├── Dockerfile                           # builds the service
│   ├── docker-compose.yml                   # test environment (app + DB + WireMock[+ LocalStack])
│   ├── docker-compose.coverage.yml          # override for coverage runs (JaCoCo agent only; OTEL via JDK_JAVA_OPTIONS in docker-compose.yml)
│   ├── init-db/                             # DDL initialization scripts
│   │   ├── 01-spring-batch-schema.sql       #   Spring Batch metadata schema (batch projects, when provisioning is required)
│   │   └── 04-dbscheduler-<db>.sql          #   db-scheduler table DDL (DB-backed job projects, when the app does not create it)
│   ├── batch-output/                        # batch container output and per-run JaCoCo exec files (batch projects)
│   ├── jacoco-agent/                        # JaCoCo agent JAR
│   ├── jacoco-output/                       # coverage exec files
│   ├── mutation-restart.sh                  # rebuild/restart script for the mutation gate (generated in run-tests Phase 4)
│   ├── localstack-init/                     # LocalStack initialization (when AWS integrations exist)
│   └── conf-override/                       # external library configuration overrides (when needed)
├── target/otel-agent/opentelemetry-javaagent.jar   # OTEL Java Agent (downloaded in the Pre-Step)
└── src/test/
    ├── java/.../{PathPascal}{Method}BlackBoxTest.java  # test code (e.g. OrderCreatePostBlackBoxTest)
    ├── java/.../{Job}BatchBlackBoxTest.java            # batch test code (e.g. SettlementJobBatchBlackBoxTest)
    ├── java/.../{Lib}{Name}DbJobBlackBoxTest.java      # DB-backed job test code (e.g. DbschedulerNotifyUserDbJobBlackBoxTest)
    └── resources/
        ├── junit-platform.properties        # parallel execution setting (when @Execution(CONCURRENT) is used)
        ├── sql/{path-kebab}-{method}-setup.sql     # test data insertion (e.g. order-create-post-setup.sql)
        ├── sql/{path-kebab}-{method}-teardown.sql  # test data cleanup
        └── wiremock/{path-kebab}-{method}-{external}-{scenario}.json  # WireMock stub mappings
```

`{path-kebab}-{method}` is the endpoint path converted to kebab-case with the lowercase HTTP method appended (`POST /order/create` → `order-create-post`).

## Supported batch forms

| Form | Description | runtime | Trigger | Isolation | Status | Limits |
|---|---|---|---|---|---|---|
| F1 | Spring Batch on Spring Boot | boot | one process run | shared_db+tid | supported | Boot 2.7 + Batch 4.3, Boot 3 + Batch 5.x (6.x detection only) |
| F2 | Spring Batch that starts a Spring context without Boot | spring | one process run (`main`, `CommandLineJobRunner`), settings via `-D` and overlay | shared_db+tid | supported(4a) | MySQL/MariaDB only; `JobOperator`-only start, `tablePrefix`, hardcoded JDBC URL and external URLs hardcoded in code are not supported; `--probe-forms` is required before generation (again after a rebuild) |
| F3 | Spring Quartz without Boot | spring | override of a configured cron, JDBC nudge, agent immediate run for hardcoded times | db_per_test | supported(4b) | MySQL/MariaDB only (no non-Boot PostgreSQL); clustered Quartz, a non-default table prefix (`tablePrefix`) and a scheduler name built from an expression are not supported |
| F4 | Spring Boot Quartz | boot | injection, properties, JDBC nudge | db_per_test | supported | — |
| F5 | Plain Java Quartz | plain | override of a configured cron (`-D`, env, overlay), JDBC nudge, agent immediate run for hardcoded times | db_per_test | supported(4b) | MySQL/MariaDB only (no non-Boot PostgreSQL); clustered Quartz and a non-default table prefix are not supported |
| F6a | Infinite loop started at Boot startup (Runner, init method, Ready listener) | boot | observe, then stop | db_per_test | supported(4a) | loop detection follows one call level; inline init loops not supported; the SUT container runs outside the sandbox (shares the phase-2 `scheduled` service) |
| F6b | Boot `@Scheduled` (time from a config file) | boot | properties, injection | db_per_test | supported | — |
| F6c | Boot `@Scheduled` (hardcoded time) | boot | injection | db_per_test | supported | — |
| F7 | Boot Timer / Executor | boot | override of a configured delay, period or cron; agent immediate run for hardcoded times | db_per_test | supported(4b) | hardcoded `SchedulingConfigurer` registrations, registrations inside lambdas and classes built without debug info are not supported |
| F8 | Plain Java Timer / Executor | plain | override of configured values (`-D`, env, overlay); agent immediate run for hardcoded times | db_per_test | supported(4b) | MySQL/MariaDB only (no non-Boot PostgreSQL); registrations inside lambdas are not supported; external URLs hardcoded in code only as `http` on the WireMock port |
| F9 | Plain Java `main` cron (cron-utils and cron4j loops, time-comparison loops, one-shot `main`) | plain | override of a configured cron or time (`-D`, env, overlay); agent brings the first fire of a hardcoded cron forward; agent clock shift for a hardcoded time comparison; one process run for one-shot mains | db_per_test | supported(4c) | MySQL/MariaDB only; minute-resolution dialects (unix cron, minute-level times) fire at the next minute boundary, so up to 59 s plus the lead is waited; clock shift only for time reads in app-scope classes and only when the poll interval < the comparison window; cron4j 2.2.5 and cron-utils 9.2.0/9.2.1 only; cron4j `scheduleFile` not supported; a Spring `CronExpression` self-scheduling loop is `form_unknown`; one-shot mains require `--probe-forms` before generation |

Preparation for non-Boot apps (F2): a SUT build (Maven `mvn package`, Gradle or Ant — bbtg compiles Eclipse projects itself), access to a Maven repository for copying the dependency jars, `prepare-test-env --resolve-classpath`, and `run-batch-job --probe-forms` before generation. The steps for adding a form are in [`docs/batch-forms.md`](docs/batch-forms.md).

Preparation for F9: `prepare-test-env --resolve-classpath` after `mvn package` (the cron library versions are recorded in `runtime.json` `cron_libs`); build the batch-map with the selector `inspect-batch --cron-main <main FQN>#<job method>@<k>` (k = registration order inside the same `main`, from 0). Resident entries (cron-utils, cron4j, time-comparison loops) run with `run-scheduled-job`; one-shot mains run with `run-batch-job` after `run-batch-job --probe-forms`. Run `run-scheduled-job --build-agent` when there is a hardcoded cron, a clock shift or a cohabiting cron to neutralize. `--fire-lead` (default 30 s) is the base value of the clock-shift lead.

Preparation for F3, F5, F7 and F8: `prepare-test-env` after `mvn package`, and `run-scheduled-job --build-agent` when a job runs at a hardcoded time or a cohabiting job must be neutralized by the agent. A non-Boot resident app is considered started when a readiness signal appears (in this order: user log marker, agent registration log, listening port, Quartz trigger row, startup log literal). An entry point with no signal is not generated (reason `readiness_unknown:`); set a marker with `inspect-batch --readiness-marker <entry>=<log text>` to generate it (`--readiness-timeout` and `--fire-lead` set the readiness limit and the fire lead time).

> **The agent path is gray-box.** For Timer, Executor, `TaskScheduler` and Quartz RAM jobs at hardcoded times, the bbtg Java agent (`-javaagent`) is attached to the SUT JVM to bring the first run forward; cohabiting jobs have their registration ignored (suppress) or their Quartz job paused. The agent does not change the SUT sources, build files or configuration files, but it intercepts registration calls inside the SUT JVM, so the result of a run with the agent attached is not a pure black-box result. The configured-value override and Quartz JDBC nudge paths run without the agent (except for entry points that need the agent to neutralize a cohabiting job, including the Boot `@Scheduled` injection path). For F9 the agent also intercepts cron4j `Scheduler` and cron-utils `ExecutionTime` calls: it brings the first fire of the target cron forward (`cron4j_fire`, `cronutils_fire`) or ignores the registration of cohabiting crons in the same `main` (`cron4j_suppress`, `cronutils_suppress`). For loops that compare the time themselves, it replaces time reads inside app-scope (`clock.scope`) classes — `System.currentTimeMillis()`, `Instant.now()`, `LocalTime.now()` and so on — with offset values (clock shift) so the loop reaches its comparison time. The shift exists only inside the SUT process and is reverted when the container ends; time columns the app writes also carry the shifted time.

> **Known limitation (secret passing):** the batch, scheduled, listener and DB-job runners (`run-batch-job`, `run-scheduled-job`, `run-listener-tests`, `run-dbjob-tests`) pass the test DB passwords through environment variables (`BBTG_DB_PASSWORD`, `BBTG_DB_ADMIN_PASSWORD`, `MYSQL_PWD`), not argv. Support classes generated before 4c (`TestSchema` and others) have no env fallback and the runners reject them with exit 3, so regenerate them. The phase-1 HTTP API pipeline (`run-tests`) still passes `-Dtest.db.password` on the Maven/Gradle argv (generated HTTP tests read it with `System.getProperty`). Moving that path to env is a separate task that changes the template fallback and the precheck together.

## Supported builds and versions

These are the build tool, runtime and Java level combinations handled by the batch, scheduled, listener and DB-backed job pipelines (`inspect-batch`, `prepare-test-env`, `run-*`, `generate-*-tests`). The status column means:

- `supported`: an E2E actually runs this combination (the evidence column names the case and fixture).
- `supported (unverified)`: the detection, packaging and run code paths exist, but no E2E runs this combination.
- `unsupported (<reason>)`: the combination is blocked by design. Detection attaches the reason and nothing is generated.

The runtime column is the detected runtime adapter (Boot 2 = Spring Boot 2.7 with Batch 4.3, Boot 3 = Spring Boot 3.x with Batch 5.x, Spring 5 = Spring 5.3 without Boot, Spring 6 = Spring 6.x without Boot, plain Java = Java without Spring). Boot 3 and Spring 6 run only on Java 17 or later, so they have no Java 8 or 11 rows. The phase-1 HTTP API pipeline (`generate-tests`, `run-tests`) is outside this table and covers Maven and Gradle single-module projects with `src/main/java` only.

| Build | Runtime | Java | Status | Evidence / notes |
|---|---|---|---|---|
| Maven | Boot 2 | 8 | supported | E2E-V1 (`springboot2-batch`, full batch E2E), E2E-V8 (`springboot2-scheduled`, full scheduled E2E) |
| Maven | Boot 2 | 11 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | Boot 2 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | Boot 2 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | Boot 3 | 17 | supported | batch, scheduled, listener and dbjob E2E (`springboot-*`) |
| Maven | Boot 3 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | Spring 5 | 8 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | Spring 5 | 11 | supported | E2E-V2 (`spring5-batch-plain`, `spring5-quartz-plain`), E2E-V4 (`multimodule` batch-app) |
| Maven | Spring 5 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | Spring 5 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | Spring 6 | 17 | supported | forms E2E-F2 and F3 (`spring-batch-plain`, `spring-quartz-plain`) |
| Maven | Spring 6 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | plain Java | 8 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Maven | plain Java | 11 | supported | E2E-V4 (`multimodule` cron-app) |
| Maven | plain Java | 17 | supported | forms E2E-F5, F8 and F9 (`java-quartz`, `java-executor`, `java-cron-main`) |
| Maven | plain Java | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Boot 2 | 8 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Boot 2 | 11 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Boot 2 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Boot 2 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Boot 3 | 17 | supported (unverified) | `springboot-jpa` is an HTTP pipeline fixture, so the batch path has no E2E |
| Gradle | Boot 3 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Spring 5 | 8 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Spring 5 | 11 | supported | E2E-V4 (`multimodule-gradle` batch-app) |
| Gradle | Spring 5 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Spring 5 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | Spring 6 | 17 | supported | E2E-V3 (`gradle-batch-plain`) |
| Gradle | Spring 6 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | plain Java | 8 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | plain Java | 11 | supported | E2E-V4 (`multimodule-gradle` cron-app) |
| Gradle | plain Java | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Gradle | plain Java | 21 | supported | E2E-V3 (`gradle-java-executor`, `eclipse-temurin:21-jre`) |
| Ant | Boot 2 | 8 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Ant | Boot 2 | 11 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Ant | Boot 2 | 17 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Ant | Boot 2 | 21 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Ant | Boot 3 | 17 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Ant | Boot 3 | 21 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Ant | Spring 5 | 8 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | Spring 5 | 11 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | Spring 5 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | Spring 5 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | Spring 6 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | Spring 6 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | plain Java | 8 | supported | E2E-V5 (`legacy-ant`). Needs `ant` on the host or `ANT_HOME` |
| Ant | plain Java | 11 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | plain Java | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Ant | plain Java | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | Boot 2 | 8 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Eclipse | Boot 2 | 11 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Eclipse | Boot 2 | 17 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Eclipse | Boot 2 | 21 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Eclipse | Boot 3 | 17 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Eclipse | Boot 3 | 21 | unsupported (Boot fat jar only via the Maven or Gradle plugin) | a Boot fat jar is built only by the Maven or Gradle plugin |
| Eclipse | Spring 5 | 8 | supported | E2E-V6 (`legacy-eclipse`, including an MS949 source file) |
| Eclipse | Spring 5 | 11 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | Spring 5 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | Spring 5 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | Spring 6 | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | Spring 6 | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | plain Java | 8 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | plain Java | 11 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | plain Java | 17 | supported (unverified) | the code path exists, but no E2E runs this combination |
| Eclipse | plain Java | 21 | supported (unverified) | the code path exists, but no E2E runs this combination |

### Limitations / known constraints (builds and versions)

- **Build detection order:** `--build` → Gradle → Maven → Ant → Eclipse. When `pom.xml` and `build.gradle` both exist, Gradle is used with the warning `build_ambiguous`. Without a build file the reason is `build_unsupported: no build file`.
- **Ant:** the host needs Apache Ant 1.10 or later (`ant` on the PATH or `ANT_HOME` set). bbtg does not download Ant; without it the reason is `build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)`. Set the build file with `--ant-file`, the target with `--ant-target` and properties with `--ant-property K=V` (`--ant-property` values are visible in argv, so do not pass secrets). Agent-path entries (hardcoded times, cron fires) are generated only when `<javac debug="true">` keeps line numbers.
- **Eclipse:** workspace, variable and user-library entries in `.classpath` are connected with three mapping flags: `--eclipse-workspace <dir>`, `--eclipse-var NAME=<dir>` and `--eclipse-userlib <name>=<dir>`. Without the mapping the matching `build_unsupported:` reason stops the run. bbtg compiles to `<module>/.bbtg/build/classes` and never writes to the IDE output directory (`bin/`). The source encoding follows the most specific key in `.settings/org.eclipse.core.resources.prefs` (file → folder → source root → project).
- **Ant and Eclipse test runs:** generated tests live in `bbtg-test/java`. bbtg compiles them with `javac --release <N>` and runs them with the JUnit Platform Console Standalone 1.10.2. Test libraries are fetched with the host `mvn` into `~/.cache/bbtg/test-lib/`; without `mvn`, pass a prepared jar directory with `--test-lib-dir <dir>`. This compile and run needs JDK 17 or later (the tool JDK, `--tool-java-home` or `BBTG_TOOL_JAVA_HOME`). To build the SUT with another JDK (for example JDK 8), set `--build-java-home` or `BBTG_BUILD_JAVA_HOME`. It is used only for the Ant target run (packaging); Eclipse compilation, test compilation, and the Console run use the tool JDK with `--release <N>` instead (Maven and Gradle use the build JDK for both the package and test steps).
- **Ant and Eclipse test selection:** bbtg runs whole test classes by default (`--select-class`). `--test-classes Class#method` becomes the Console's `--select-method`; a test method with parameters (`@ParameterizedTest` and the like) is selected only when you add its parameter types, such as `Class#method(java.lang.String)`.
- **Boot + Ant or Eclipse:** blocked at detection with `build_unsupported: boot app requires maven or gradle (ant|eclipse)`.
- **Boot and Spring versions:** when the Boot major cannot be determined, Boot 3 is assumed with the warning `boot_version_unknown`. Pass `--boot-major 2` for a Boot 2 app. A Boot app without an explicit Spring version takes its Spring major from the Boot parent (Boot 3 → Spring 6, Boot 2 → Spring 5). When the Spring version of an app without Boot cannot be determined, the reason is `runtime_unknown: spring version`. Boot 2 apps get the warning `unverified_runtime: boot2` in listener runs, and dbjob runs are blocked.
- **Java level:** when a module's Java level cannot be determined, the reason is `java_level_unknown:` (set it with `--java-release N`). Levels below 8 or above 21 are `java_level_unsupported:`. The SUT container image is `eclipse-temurin:<8|11|17|21>-jre`.
- **Gradle:** verified on Gradle 9.5.1. Includes in `settings.gradle` and `sourceSets` are read only as literals (a dynamic include gives the warning `gradle_settings_dynamic`, dynamic `sourceSets` give `build_unsupported: gradle sourceSets dynamic`). For apps without Boot, a bbtg init script copies the classpath to `build/bbtg-lib` without changing the SUT build files.
- **Multi-module:** when more than one module has batch entry points, choose one with `prepare-test-env --module <path>` (without it the candidates are printed and the exit code is 2).
- **JaCoCo and Java 21:** instrumenting Java 21 classes needs JaCoCo 0.8.11 or later in `~/.m2`. Otherwise the runner stops at its precheck; `--no-coverage` runs without coverage.
- **Java 8 clock shift:** on a Java 8 JVM the agent's cron fire path (cron4j in `legacy-ant`) is verified by E2E-V5, but the clock-shift path for time-comparison loops has no Java 8 E2E (verified on Java 17 only).
- **Support classes:** the 4d support classes use Java 8 syntax and carry the marker `// bbtg-support-version: 4d` on line 2. The runners reject older copies without the marker with exit 3, so regenerate the tests. Generated test syntax follows [`docs/java-level-compat.md`](docs/java-level-compat.md).
- The steps for adding a build tool or version are in [`docs/batch-forms.md`](docs/batch-forms.md) §14.

---

## Batch (Spring Batch) testing

Spring's official in-process `JobLauncherTestUtils` tests run the Job class directly inside the test JVM. BBTG's batch tests are a different layer — they run the deployable artifact (fat jar) from the outside as a Docker container and observe only the exit code, DB state, Spring Batch metadata tables, and external integrations (WireMock). The two approaches complement each other rather than replace one another.

- **Execution model**: one execution = one container. The test JVM (JUnit) starts the container through `BatchLauncher` and asserts on the exit code and the metadata tables (`BatchMeta`).
- **Parallel isolation**: generated tests carry `@ResourceLock` according to the `parallel_safety` that `inspect-batch` determined. A per-run `bbtg.tid` JobParameter and a WireMock URL prefix (`/t/{TID}/...`) keep runs from interfering.
- **`--batch-parallelism`**: it only sets JUnit's `fixed.parallelism`; it is not a hard cap on concurrent containers (the ForkJoinPool compensates blocked threads — 9 concurrent runs were observed at parallelism 2). DB safety comes from `@ResourceLock`, not from this number.
- **Coverage**: the per-run JaCoCo exec files (`batch-<TID>.exec`) are merged and feed `assess-coverage` and `assess-mutation` unchanged.
- **Measured results** (`examples/batch/README.md`): across all 5 fixture entry points, the E2E run took 650 s with 16 runs (`max_concurrency` 9), mutation score 85.7 % (PASS), and generation-to-mutation total (REQ-053) 279 s.

### Limitations / known constraints

- Only Spring Batch **5.x** execution is verified. 6.x is detection-only; execution is unverified.
- Not in this release: `--launcher local` (running without a container), single exec, and metadata-table purge.
- For Jobs whose reader/writer are framework classes with no user start method (`fullScanJob` in the fixture), `plan-tests --entry-kind batch` emits a fallback plan built from the batch-map alone (happyPath + missing-required-parameter cases) with a note saying so. Cases generated from that plan must still follow generation rules 1–8 in the `generate-batch-tests` SKILL.md.
- `inspect-batch` may miss tables accessed only through a Runner, or through a mapper not reached from the step's start method. Runners and entry points whose tables are unknown (`tables: []`, verdict not `partitioned`) take `@ResourceLock("batch:global", mode = READ_WRITE)`, which serializes them against every other batch test (each declares `batch:global` READ) and mitigates this gap. Add the `@ResourceLock` manually for any other missed table.
- The writer's partition-key check looks only at **column names** in its WHERE clause. A writer that updates a different table having a column with the same name as the partition column is still treated as key-bound; downgrade such Jobs conservatively with `--parallel-override shared_scan`.
- For the full list of discovered defects, see the "파이프라인 실행 중 발견한 사항" (findings during the pipeline run) section of `examples/batch/README.md`.

Design document: [`docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`](docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md) · Requirements specification: [`docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md)

---

## Scheduled job (@Scheduled / Quartz) testing

A `@Scheduled` method or a Quartz Job has no entry point that callers can reach; the scheduler invokes it on a clock. BBTG runs the deployable artifact (fat jar) as a Docker container, fires the schedule exactly once, and observes only business DB state. There are two trigger paths.

- **Injection path (default)**: three bbtg beans (`BbtgOverrideConfig`, the BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, and `LastSchedulingConfigurer`) are added to the target app's context through an override jar built by `run-scheduled-job --build-override`, and the test calls the target method once through the invoker (`InvokeRunner`/`QuartzTriggerRunner`, static helpers rather than beans). It handles hard-coded crons and `@Async` methods, but because three bbtg beans enter the SUT context it is **gray-box**, not pure black-box. The override beans exist only in the injection-path container (`scheduled-inject`).
- **Property path**: when the cron / `fixedDelay` value is externalized to a property, the app is started with only that value overridden so it fires once. It leaves the app code untouched and is a true black box, but its behavior depends on the app configuration (`initialDelay`, other co-existing schedules, the `@Async` executor), so the property path is best-effort and the injection path is the default.
- **Schema isolation**: each test gets its own DB schema (`db_per_test`) so parallel runs cannot interfere. Isolation is supported on MySQL/MariaDB only; PostgreSQL is serialized in `lock` mode (`@ResourceLock`).
- **ShedLock and Quartz**: tests can assert the skip when a ShedLock is held (`lockHeld`) and the trigger state of the Quartz JDBC JobStore (`QuartzMeta`).
- **Measured results**: `examples/scheduled/README.md` holds the frozen artifacts and the commands from running the pipeline on all 6 entry points (`scheduled_method` 4, `quartz_job` 2) of the `tests/springboot-scheduled` sample (Spring Boot 3.2.5, Quartz 2.3.2, ShedLock 5.13, MyBatis, MySQL 8).

### Limitations / known constraints

- Gray-box scope: the injection path (`scheduled-inject`) puts three override beans into the SUT context. A result verified through the property path does not replace the injection-path result.
- Per-test schema isolation supports MySQL/MariaDB only. PostgreSQL is serialized in `lock` mode, so there is no parallel gain.
- Confirming a single firing needs an allowance (the time to wait for the fire) that depends on the environment (CPU, Docker speed). A slow environment may need a value above the recommended one.
- `--batch-parallelism` only sets JUnit's `fixed.parallelism`; it is not a hard cap on concurrent containers (same as batch). Isolation is guaranteed by the schema (or `@ResourceLock`).
- Targets with a non-empty or ambiguous `@Async` executor cannot be confirmed complete through the property path. See the limitations section of the design document and `examples/scheduled/README.md` for the full list.
- `examples/scheduled/README.md` and the SKILL.md files are written in Korean.

Design document: [`docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md`](docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md) · Requirements specification: [`docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md)

---

## Message listener (Kafka / RabbitMQ) testing

A `@KafkaListener` or `@RabbitListener` runs only when a broker message arrives. BBTG runs the deployable artifact (fat jar) as a Docker container; the test publishes a message to a real Kafka/RabbitMQ broker (`KafkaProbe.send` / `RabbitProbe.publish`), waits for a processing-complete barrier (committed offset for Kafka, drained queue for RabbitMQ), and observes only DB state, DLT/DLQ arrivals and reply messages. Because several tests share one destination, isolation matters. `inspect-batch` decides the mode per listener.

| Isolation mode | Condition | Execution model |
|---|---|---|
| `shared_correlated` (default) | The payload has a correlation field (e.g. an order ID) so each test can embed its own tid | One shared SUT per run (the `listener` service, original entrypoint) on a run schema, shared by all tests. Parallel-safe. True black-box |
| `isolated_instance` (fallback) | No correlation field, the destination is externalized, and the startup probe recorded `isolation_ok=true` | A `listener-isolated` instance per test, with destination and group renamed to `<original>.<tid>`. Per-test DB schema (MySQL/MariaDB). Gray-box |
| `serialized` (last resort) | No correlation field + no competing consumer + fallback conditions not met | Shared SUT; tests on the same destination are serialized with `@ResourceLock` and assert on baseline differences |

- A binding-based Rabbit listener (`@QueueBinding`) is not an `isolated_instance` candidate; without a correlation field it is `serialized`. A listener with a competing consumer is generated only when `isolated_instance` is usable, and is skipped otherwise.

- **Isolation mode choice (user decision):** when `correlation.mode == uncertain`, the batch-map records `serialized` with `isolation.pending_choice=true`, and `generate-listener-tests` asks you to pick one of `shared_correlated` / `isolated_instance` / `serialized`. With no answer it proceeds conservatively with `serialized`. To force a mode yourself, regenerate the batch-map with `inspect-batch --list --listener <entry point> --listener-isolation <mode>` (allowed only together with `--listener`).

> **Gray-box limitation.** The default paths (`shared_correlated`, `serialized`) are true black-box: nothing is added to the target app's context. Only the fallback instance (`isolated_instance`) loads `ListenerIsolationConfig` from the override jar built by `run-listener-tests --build-override`, and the fallback instance's SUT context ends up with 4 bbtg beans in total (the 3 beans of the scheduled injection path — `BbtgOverrideConfig`, `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer` — plus `ListenerIsolationConfig`). `ListenerIsolationConfig` blocks non-target listener containers from starting, makes the target group unique, and prints the readiness signal. A result verified through the fallback path is therefore not a pure black-box result. The Kafka and Rabbit classes in the override source are referenced by reflection only, so it adds no dependency requirements to the target app.

- **RabbitMQ completion barrier**: when `--rabbit-url` points at the compose `rabbitmq` service (localhost + the published AMQP port), ready/unacked counts are read live through `rabbitmqctl list_queues` (about 0.6 s per sample). For any other broker (an external broker, a standalone IDE run) it falls back to the management-statistics heuristic and the runner prints a warning. The management unacked statistic updates several seconds late, so a listener with a long processing time can be misjudged.
- **JMS/SQS**: `inspect-batch --list` does static detection and case suggestions only; no test code is generated (runtime-unverified).
- **Test dependencies**: `kafka-clients`/`amqp-client` must already be on the target project's test classpath; the generator never edits build files.
- **Measured results**: `examples/listener/README.md` holds the frozen artifacts from running the pipeline on the `tests/springboot-listener` sample (Spring Boot 3.2.5, spring-kafka, spring-boot-starter-amqp, MyBatis, MySQL 8) and the E2E measurements (2080 s total, shared SUT ready in about 5 s, longest Rabbit barrier wait 1.4 s, mutation 6/6 killed).

### Limitations / known constraints

- Not supported: `topicPattern`/`topicPartitions`, batch listeners, Kafka Streams, Spring Cloud Stream functional style, Reactor Kafka, and observing Rabbit output sent to the default exchange.
- For `completion.mode = poll_only` entry points (`@Async`, asynchronous ack, auto-commit, and similar), negative assertion cases ("was not processed") are not generated. The `@RetryableTopic` path observes its terminal state by DLT/DB polling.
- When a competing consumer exists (another listener reading the same queue/group) and the fallback instance cannot be used, no test is generated.
- Per-test schema isolation supports MySQL/MariaDB only. On PostgreSQL no run schema is created and `isolated_instance` is unavailable.
- Message ordering, broker failure and exactly-once atomicity are not verified. See the limitations section of `skills/generate-listener-tests/SKILL.md` and the design document for the full list.
- `examples/listener/README.md` and the SKILL.md files are written in Korean.

> **Change (1.4.0):** new Kafka/RabbitMQ listener black-box support (`generate-listener-tests`, `run-listener-tests`). The stdout of `inspect-batch --list` is now one JSON row per entry point (including batch and scheduled rows). A script that parsed the earlier multi-line layout line by line should read the whole output as JSON instead.

Design document: [`docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md`](docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md) · Requirements specification: [`docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md)

## DB-backed job (JobRunr / db-scheduler) testing

JobRunr and db-scheduler keep the next run time and the completion state as rows in DB tables, and several nodes poll those rows to pick up jobs. BBTG actually runs the deliverable (fat jar) in a Docker container, and the test triggers the job by **pulling** a scheduler-table row forward to a fixed past time (nudge) or by **inserting** a one-time row (insert). It then waits for the row's completion signal (JobRunr `state`; db-scheduler `last_success`/`last_failure`/row deletion), compared against a baseline taken just before the trigger, and asserts only on business DB state and WireMock requests. Non-target recurring jobs are pushed to a far-future run time (parking), and static and runtime coexistence guards block overlapping jobs.

**Supported libraries and versions.** Table names, columns, state values, property keys and schedule syntax that differ between versions live only in version adapters. The judge, the instruction file and the runner branch only on the adapter's `capabilities`.

| Library | Adapter id | Entry points | Supported range | Verified version |
|---|---|---|---|---|
| JobRunr (`jobrunr-spring-boot-3-starter`) | `jobrunr_v9` | `@Recurring`, `scheduleRecurrently` | 9.x (`>= 9.0, < 10.0`) | 9.0.1 |
| db-scheduler (`db-scheduler-spring-boot-starter`) | `dbscheduler_v16` | `RecurringTask`, `OneTimeTask` | 16.x (`>= 16.0, < 17.0`) | 16.12.0 |

Out-of-range versions and the Boot 4 starter are detected statically only and reported as `unsupported_version:`. `inspect-batch --dbjob <lib>:<id> --adapter <lib>=<adapter id>` forces an adapter, but runtime support requires passing the `--probe-startup` measurement. A new version is supported by adding adapter files and contract selftest cases — see "어댑터 추가 가이드" (adapter addition guide) in `docs/dbjob-adapters.md`. The runtime baseline is Spring Boot 3 + MySQL 8; MariaDB is covered up to SQL syntax selftests, and PostgreSQL only through the shared SUT, without run schemas or per-test schemas.

**Isolation modes.** `inspect-batch --dbjob` decides the mode per entry point.

| Mode | Condition | Behaviour |
|---|---|---|
| `shared_correlated` | one-time task whose data field or instance id can carry a per-test tid | one shared SUT per run (`dbjob` service, original entrypoint) on run schema `<base>_T<runId>dbj`, shared by all tests; parallel execution possible; true black box |
| `isolated_instance` | recurring job, or one-time task without correlation, and per-test schemas are available (MySQL/MariaDB) | a separate schema and SUT container per test; the DB path uses the original entrypoint (true black box), only the injection fallback uses `dbjob-isolated` (grey box) |
| `serialized` | per-test schemas unavailable, or correlation cannot be decided | runs serially on the shared SUT under a lock (`dbjob:<lib>:<name>`) and asserts on baseline deltas |

- A JobRunr recurring job cannot be triggered twice in the same SUT (the master remembers the run in memory), so it only uses `isolated_instance` and is not generated when per-test schemas are unavailable.
- When correlation cannot be decided (`correlation.mode == uncertain`), the batch-map records `serialized` with `isolation.pending_choice=true`, and `generate-dbjob-tests` asks the user for the mode. To set it yourself, re-judge with `inspect-batch --dbjob <lib>:<id> --dbjob-isolation <mode>`.
- When the one-time data is Java serialization of an SUT-specific class (`java_custom`) so the test cannot create the row, the injection fallback (`trigger.path = inject`) is used. If injection is not possible, no test is generated.

> **Grey-box limitation.** The DB path (pulling rows forward / inserting rows) is a true black box that adds nothing to the target app context. Only injection-fallback tests get the override jar built by `run-dbjob-tests --build-override`, and that SUT context receives 4 bbtg beans (the 3 from the scheduled injection path — `bbtgOverrideConfig`, `bbtgLastSchedulingConfigurerRegistrar`, `bbtgLastSchedulingConfigurer` — plus `dbJobInvokeRunner`). `DbJobInvokeRunner` runs the target task directly, so results verified on the injection path are not pure black-box results. db-scheduler and Jackson classes are referenced only via reflection, so the target app's dependencies are unaffected.

- **Job completion wait helper:** JobRunr jobs that code `enqueue`s or `schedule`s are not entry points. `DbJobEnv.awaitJobsDone` lets the tests of their callers (HTTP and so on) wait until the jobs finish (see `generate-tests/SKILL.md`).
- **Measurements**: `examples/dbjob/README.md` has frozen artifacts from running the pipeline against the sample project `tests/springboot-dbjob` (Spring Boot 3.5.16, JobRunr 9.0.1, db-scheduler 16.12.0, MyBatis, MySQL 8).

### Limitations / known constraints

- The runtime-verified combination is Boot 3 + JobRunr 9.x + db-scheduler 16.x + MySQL 8. Other versions are detected statically only until an adapter is added.
- JobRunr non-SQL storage (MongoDB and others), JobRunr Pro features and db-scheduler `RecurringTaskWithPersistentSchedule` are not handled as entry points (reported as `unsupported`).
- The `json` encoding does not interpret custom `ObjectMapper` settings of the serializer (naming strategy, type info). `java_builtin` supports JDK types only.
- Coexisting jobs that cannot be parked cannot be blocked; when they overlap the target tables, the shared correlated mode is not used. If the test time happens to coincide with a hard-coded fire time, the runtime guard fails the test immediately; re-run at another time.
- Multi-node contention, heartbeat recovery and priority ordering are not verified. See the limitations section of `skills/generate-dbjob-tests/SKILL.md` and the design document for the full list.
- `examples/dbjob/README.md` and the SKILL.md files are written in Korean.

> **Change (1.9.0):** batch execution forms expansion 4d — the batch pipelines support Gradle, Ant and Eclipse (no build tool) projects, Java 8, 11 and 21, Spring Boot 2.7, Batch 4.3 and Spring 5.3, Maven and Gradle multi-module projects and non-standard source roots (such as `src/java`). Adds build adapters (`common_lib/build_adapters/`), the `--module`, `--build`, `--java-release`, `--boot-major`, `--build-java-home` and `--tool-java-home` flags and the Ant and Eclipse mapping flags, and `--layout` for the shared tools. The support classes now use Java 8 syntax (marker `bbtg-support-version: 4d`), so support classes generated earlier must be regenerated. See the [Supported builds and versions](#supported-builds-and-versions) table for the range. The skill count stays at 29.

> **Change (1.8.0):** batch execution forms expansion 4c — plain Java `main` cron (F9: cron-utils and cron4j loops, loops that compare the time themselves, one-shot `main`) is supported. Adds the `inspect-batch --cron-main` selector, the agent cron actions (`cron4j_fire`, `cron4j_suppress`, `cronutils_fire`, `cronutils_suppress`) and clock shift, `BatchLauncher.launchPlainMain` for one-shot mains (per-test schema), and env-based DB password passing in the runners. Support classes generated before 4c must be regenerated. The skill count stays at 29.

> **Change (1.7.0):** batch execution forms expansion 4b — Spring Quartz without Boot (F3), plain Java Quartz (F5), Boot Timer/Executor (F7) and plain Java Timer/Executor (F8) are supported. Adds the bbtg Java agent that runs hardcoded-time jobs immediately and neutralizes cohabiting jobs (`run-scheduled-job --build-agent`), readiness detection for non-Boot resident apps (`inspect-batch --readiness-marker`, `--readiness-timeout`, `--fire-lead`), and the JDBC nudge for non-Boot Quartz. The skill count stays at 29.

> **Change (1.6.0):** batch execution forms expansion 4a — every entry point records `runtime`, `form` and `lifecycle`; Spring Batch without Boot (F2: `--probe-forms`, sandbox network, `-D`/overlay injection); infinite loop at startup (F6a: `--resident`, observe then stop). The skill count stays at 29.

> **Change (1.5.0):** new JobRunr / db-scheduler DB-backed job black-box support (`generate-dbjob-tests`, `run-dbjob-tests`, entry point kind `db_job`, version adapters `jobrunr_v9` and `dbscheduler_v16`). The shared SUT lifecycle of `run-listener-tests` moved to `common_lib/shared_sut.py` (the listener runner's external behaviour is unchanged).

Design document: [`docs/superpowers/specs/2026-10-19-dbjob-blackbox-support-design.md`](docs/superpowers/specs/2026-10-19-dbjob-blackbox-support-design.md) · Requirements specification: [`docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md) · Adapter developer guide: [`docs/dbjob-adapters.md`](docs/dbjob-adapters.md)

---

## Skill verification tests

The `tests/` folder contains automated verification tests for the bbtg skills. Skills are verified against 26 fixture projects (see the table below, including the 10 `tests/variants/*` fixtures), and check-test-code is verified with a separate fixture.

```bash
# 전체 테스트 실행
python3 tests/run_tests.py

# 특정 fixture만 실행
python3 tests/run_tests.py --fixture springboot-mybatis

# 특정 스킬만 실행
python3 tests/run_tests.py --skill inspect-stack
```

> **tree-sitter is required, not optional.** The static analysis skills, including
> `tests/run_tests.py`, are tree-sitter based, so run them with an interpreter that has
> `requirements` installed. On an interpreter without it, they fall back to regex, parts of
> `run_tests.py` fail, and the mutation operators `assess-mutation` can generate drop
> from 15 to 5, **degrading the gate to UNDETERMINED** (see `skills/assess-mutation/SKILL.md`).

### Skill selftests (fixture-independent)

Separately from the fixture integration verification, regressions for 21 selftest suites (assess-coverage, assess-mutation, check-test-code, common_lib, dependency-map, derive-test-data, find-external-calls, inspect-batch, mutate-red-params, plan-tests, prepare-test-env, run-batch-job, run-scheduled-job, generate-scheduled-tests, run-listener-tests, generate-listener-tests, run-dbjob-tests, generate-dbjob-tests, scan-test-assets, server-coverage, troubleshoot-failures) are pinned by `skills/<name>/selftest.py`.
Most run anywhere immediately, without external dependencies (tree-sitter, Docker, DB).

inspect-stack and inspect-auth are verified only by the fixture tests above; `triage-ci-failures` and the 3 load testing skills (k6/locust/jmeter) have no automated regression tests in this repository.

```bash
# 전체 셀프테스트 (skills/*/selftest.py를 모두 실행)
python3 tests/run_selftests.py

# 특정 스킬만
python3 tests/run_selftests.py --skill check-test-code
python3 skills/check-test-code/selftest.py

# 커버리지 산출 범위 + TAUTOLOGY 경고 — 합성 JaCoCo XML로 검증
python3 skills/assess-coverage/selftest.py

# 뮤테이션 게이트 E2E — 별도 프로세스 HTTP SUT를 실제로 띄워 검증 (JDK 필요)
# Docker가 있으면 컨테이너 반영 경로까지 검증하고, 없으면 자동 skip한다
python3 skills/assess-mutation/selftest.py
python3 skills/assess-mutation/selftest.py --no-docker   # Docker 케이스 생략
```

The `tests/run_selftests.py` runner **excludes** assess-mutation's Docker case by default
(measured incident: under resource contention the image build exceeded the runner limit,
causing a false failure and a leaked container when the forced kill skipped teardown).
Pass `--with-docker` (600s limit) to include it, or run the selftest directly as above.
If the runner force-kills on timeout, it sweeps leftover containers scoped to the
`bbtg-q2-selftest-*` prefix automatically.


### Fixture projects

| Fixture | Framework | ORM | Build |
|---------|-----------|-----|------|
| springboot-mybatis | Spring Boot | MyBatis | Maven |
| springboot-jpa | Spring Boot | JPA | Gradle |
| spring-mybatis | Spring Framework | MyBatis | Maven |
| springboot-batch | Spring Boot + Spring Batch | MyBatis | Maven |
| springboot-scheduled | Spring Boot + @Scheduled/Quartz/ShedLock | MyBatis | Maven |
| springboot-listener | Spring Boot + @KafkaListener/@RabbitListener | MyBatis | Maven |
| springboot-dbjob | Spring Boot 3 + JobRunr 9 / db-scheduler 16 | MyBatis | Maven |
| spring-batch-plain | Spring Framework 6.1 + Spring Batch 5.1, non-Boot F2 | JDBC | Maven |
| springboot-resident | Spring Boot + infinite loop at startup F6a | JDBC | Maven |
| spring-quartz-plain | Spring Framework 6.1 + Quartz 2.3, non-Boot F3 | JDBC | Maven |
| java-quartz | Plain Java + Quartz 2.3 F5 | JDBC | Maven |
| springboot-executor | Spring Boot + Timer, Executor, `TaskScheduler` F7 | JDBC | Maven |
| java-executor | Plain Java Timer / Executor F8 | JDBC | Maven |
| forms-mixed | Spring Boot with cohabiting F6c, F7 and F6a jobs | JDBC | Maven |
| java-cron-main | Plain Java `main` cron F9, 7 sub-apps (cron-utils, cron4j, hand-rolled, hand-rolled-config, one-shot, cron-expression, cron-unsupported) | JDBC | Maven |
| forms-static | 22 static negative apps | — | — |
| variants/springboot2-batch | Spring Boot 2.7 + Spring Batch 4.3, Java 8, F1 | MyBatis | Maven |
| variants/springboot2-scheduled | Spring Boot 2.7 + @Scheduled, Java 8, F6b, F6c, F4 | MyBatis | Maven |
| variants/spring5-batch-plain | Spring Framework 5.3 + Spring Batch 4.3, Java 11, non-Boot F2 | JDBC | Maven |
| variants/spring5-quartz-plain | Spring Framework 5.3 + Quartz 2.3, Java 11, non-Boot F3 | JDBC | Maven |
| variants/gradle-batch-plain | `spring-batch-plain` sources + Gradle, Java 17, F2 | JDBC | Gradle |
| variants/gradle-java-executor | `java-executor` sources + Gradle, Java 21, F8 | JDBC | Gradle |
| variants/multimodule | multi-module (common, batch-app `src/java` F2, cron-app F9), Java 11 | JDBC | Maven |
| variants/multimodule-gradle | same modules as `multimodule`, `settings.gradle` include, Java 11 | JDBC | Gradle |
| variants/legacy-ant | plain Java Timer F8 and cron4j F9, `build.xml` + `.classpath`, Java 8 | JDBC | Ant |
| variants/legacy-eclipse | Spring 5.3 + Batch 4.3 non-Boot F2 and F9 (one-shot), `.classpath` + MS949 source, Java 8 | JDBC | Eclipse (no build tool) |
| validate-fixtures | — | — | — |

### Verified skills

| Skill | Verification method |
|------|----------|
| inspect-stack | Verifies framework, build_system, java_version, ORM, and RDBMS in the JSON output |
| dependency-map | Verifies the presence of DI services, tables, and interceptors in the Markdown output |
| plan-tests | Verifies the test case count and prefixes (Happy Path/Invalid Input/Error Path) in the JSON output |
| find-external-calls | Verifies external integration types/patterns and DI external services in the JSON output |
| inspect-auth | Verifies required headers, interceptor count, throw branches, and state checks in the JSON output |
| prepare-test-env | Verifies server type, DB, and build system in the JSON output |
| derive-test-data | Verifies table/column extraction in the JSON output (MyBatis/JPA modes) |
| check-test-code | Verifies correct test → PASS, violating test → FAIL + the specific violation items |

On every push/PR to main, [GitHub Actions CI](.github/workflows/ci.yml) runs the verification above automatically — the fixture tests (241 cases) and skill selftests (21 suites) on a Python 3.12/3.13 matrix, and in a separate job the Python 3.9 syntax gate (py_compile) and the selftests on the regex fallback path without tree-sitter. The same commands can be run locally.

---

## Sample artifacts

The `examples/` folder contains the artifacts from actually running the bbtg v1.1.0 pipeline (the version current when this sample was generated; now 1.9.0) against the `tests/springboot-mybatis` sample project (Spring Boot 3.2.5, MyBatis, MySQL, Maven). The targets are two `OrderController` endpoints — `POST /order/create` (external payment API integration, auth interceptor) and `GET /order/detail` — generated on 2026-08-28.

```
examples/
├── README.md                  # full commands run, test/coverage/mutation results, findings during the run
├── .bbtg/artifacts/           # 12 kinds of skill artifacts (test-env, dependency-map, …, coverage, mutation, test-results)
├── docker/                    # Dockerfile, docker-compose.yml, docker-compose.coverage.yml, init-db/, mutation-restart.sh
└── src/test/
    ├── java/com/example/order/blackbox/
    │   ├── OrderCreatePostBlackBoxTest.java     # 45 cases
    │   └── OrderDetailGetBlackBoxTest.java      # 22 cases
    └── resources/
        ├── junit-platform.properties            # @Execution(CONCURRENT) parallel enablement
        ├── sql/order-create-post-{setup,teardown}.sql, order-detail-get-{setup,teardown}.sql
        └── wiremock/order-create-post-payment-{success,fail,5xx,empty-body,missing-status,delay}.json
```

Results (the raw assess-coverage output is included in `examples/README.md`):

- Test execution: 67 cases, 0 failures (4th `server-coverage` run; the causes of the failures in runs 1–3 and their fixes are in `examples/README.md`)
- Coverage: all target classes in the dependency tree PASS (`OrderController` INSTRUCTION 160/160, `OrderService` 78/78 · BRANCH 11/12, `AuthInterceptor` 77/77 · BRANCH 11/12, etc.). Uncovered items are classified as `OUT_OF_SCOPE` / `UNREACHABLE`.
- Mutation gate (`OrderService.createOrder`, sample of 8): run 1 75.0% FAIL → after excluding 2 error-code literals unobservable from the black box, run 2 85.7% PASS

The skill/documentation defects revealed by this run (e.g. `plan-tests` misjudging the GET handler, `derive-test-data` inferring types without consulting the DDL, the OTEL agent loss in the SKILL.md compose recipe) and the defects in the sample project itself (error codes missing from the response, orders not rolled back on payment failure, etc.) are listed in the "파이프라인 실행 중 발견한 사항" (findings during the pipeline run) section of `examples/README.md`. The example code pins those defects as measured, so read it as an execution record, not as the basis for the current rules.

### Batch sample: `examples/batch/`

`examples/batch/` holds frozen artifacts from running the batch pipeline (`generate-batch-tests` → `run-batch-job`) against all 5 entry points (`settlementJob`, `fullScanJob`, `strictJob`, `legacyJob`, `PurgeRunner`) of the `tests/springboot-batch` fixture (Spring Boot 3.2.5, Spring Batch 5.1.1, MyBatis, MySQL 8): batch-maps, the generated tests/SQL/WireMock stubs, run records, coverage, and mutation results. The commands that were run and the defects found are in `examples/batch/README.md`.

### Scheduled job sample: `examples/scheduled/`

`examples/scheduled/` holds frozen artifacts from running the scheduled pipeline (`generate-scheduled-tests` → `run-scheduled-job`) against all 6 entry points of the `tests/springboot-scheduled` fixture (Spring Boot 3.2.5, Quartz JDBC JobStore, ShedLock, MyBatis, MySQL 8): batch-maps, the generated tests/SQL/WireMock stubs, the override jar sources, run records, coverage, and mutation results. They show that the frozen artifacts satisfy the design contract; they do not prove that the LLM code-generation step always produces the same result. The commands that were run are in `examples/scheduled/README.md`, which is written in Korean.

### Message listener sample: `examples/listener/`

`examples/listener/` holds frozen artifacts from running the listener pipeline (`generate-listener-tests` → `run-listener-tests`) against the `tests/springboot-listener` fixture (Spring Boot 3.2.5, spring-kafka, spring-boot-starter-amqp, MyBatis, MySQL 8): batch-maps, the generated tests/SQL/WireMock stubs, support classes, docker artifacts, and `.bbtg/artifacts`. They show that the frozen artifacts satisfy the design contract; they do not prove that the LLM code-generation step always produces the same result. The commands that were run and the E2E measurements are in `examples/listener/README.md`, which is written in Korean; the full E2E is `python3 tests/e2e/listener/run_e2e.py --all` (Docker required).

### DB-backed job sample: `examples/dbjob/`

`examples/dbjob/` holds frozen artifacts from running the DB-backed job pipeline (`generate-dbjob-tests` → `run-dbjob-tests`) against the 9 entry points of the `tests/springboot-dbjob` fixture (Spring Boot 3.5.16, JobRunr 9.0.1, db-scheduler 16.12.0, MyBatis, MySQL 8; 8 generated, `jobrunr:heartbeat` excluded as `target_reexec:`): batch-maps, `dbjob-startup.json`, the generated tests/SQL/WireMock stubs, support classes, the override jar sources, and docker artifacts. They show that the frozen artifacts satisfy the design contract; they do not prove that the LLM code-generation step always produces the same result. The commands that were run are in `examples/dbjob/README.md`, which is written in Korean; the full E2E is `python3 tests/e2e/dbjob/run_e2e.py --all` (Docker required, described in `tests/e2e/dbjob/README.md`).

The JaCoCo coverage report is generated in the target project when the pipeline runs (Gradle: `build/reports/server-coverage/`, Maven: `target/site/server-coverage/`). Each fixture project in the `tests/` folder (`tests/<fixture>/.bbtg/artifacts/`) also contains example analysis-skill artifacts.

---

<sub>License: Apache-2.0</sub>
