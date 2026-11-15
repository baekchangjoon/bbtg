# BBTG — Black-Box Test Generator

> 🇰🇷 **한국어** (현재 문서) · [English](README.en.md)

<p align="center">
  <a href="https://github.com/baekchangjoon/bbtg/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/baekchangjoon/bbtg/actions/workflows/ci.yml/badge.svg"></a>
  <a href="LICENSE"><img alt="License: Apache-2.0" src="https://img.shields.io/badge/License-Apache--2.0-blue.svg"></a>
  <img alt="Python" src="https://img.shields.io/badge/Python-3.9%2B-3776AB?logo=python&logoColor=white">
  <img alt="Java" src="https://img.shields.io/badge/Target-Java%2FSpring-orange">
  <img alt="Claude Code Plugin" src="https://img.shields.io/badge/Claude%20Code-Plugin-d97757">
  <a href="README.en.md"><img alt="Docs" src="https://img.shields.io/badge/Docs-KO%20%7C%20EN-green"></a>
</p>

BBTG(Black-Box Test Generator)는 Java/Spring API의 Black-Box Integration Test를 정적 분석 기반으로 자동 생성하는 [Claude Code 플러그인](https://docs.claude.com/en/docs/claude-code/plugins)입니다.

내부 모킹 없이 실제 서버를 검증하며, 소스코드 분석부터 테스트 코드 생성, 커버리지 측정까지 전 과정을 파이프라인으로 수행합니다.

## 주요 특징

- RestAssured로 순수 HTTP 요청/응답 검증
- WireMock으로 외부 연동 스텁
- 직접 JDBC로 DB 상태 검증
- 스킬 29개(오케스트레이션 6, 분석·실행·운영 20, 부하 테스트 3)로 소스코드 분석부터 실행·검증까지 수행
- Spring Batch 5.x Job·단발 Runner(`CommandLineRunner`/`ApplicationRunner` 구현. Spring Cloud Task 는 이 인터페이스를 쓰는 경우) 블랙박스 테스트 (6.x 는 탐지만 지원, 실행 미검증). 지원 DB: MySQL/MariaDB/PostgreSQL
- `@Scheduled`·Quartz 스케줄 배치 블랙박스 테스트 — 주입 호출기 또는 1회 발화 프로퍼티 오버라이드로 트리거하고, 테스트별 DB 스키마로 격리(MySQL/MariaDB)
- `@KafkaListener`·`@RabbitListener` 메시지 리스너 블랙박스 테스트 — 실제 Kafka/RabbitMQ 브로커에 메시지를 발행하고 DB 상태·DLT/DLQ·회신 메시지만 관측합니다. 격리 모드는 `shared_correlated`·`isolated_instance`·`serialized` 3종이며, JMS/SQS 는 정적 탐지까지만 지원
- JobRunr 9.x recurring 잡·db-scheduler 16.x RecurringTask/OneTimeTask(DB 저장 잡) 블랙박스 테스트 — 스케줄러 테이블의 행을 당기거나 넣어서 트리거하고, 행의 완료 신호를 기다린 뒤 업무 DB·WireMock 으로 결과를 단언합니다. 버전별 값은 버전 어댑터(`jobrunr_v9`·`dbscheduler_v16`)에만 둡니다
- JaCoCo 서버 사이드 커버리지 측정

---

## BBTG 구조

```
bbtg/
├── .claude-plugin/
│   ├── plugin.json          # 플러그인 매니페스트
│   └── marketplace.json     # 로컬 마켓플레이스 (설치용)
├── README.md
├── README.en.md             # 영문판
├── docs/                    # 설계 문서(specs)·요구사항명세·구현 계획
├── examples/                # 실제 실행 산출물 (HTTP 샘플, batch/, scheduled/, listener/, dbjob/)
├── tests/                   # fixture 프로젝트(springboot-*), 단위·E2E 러너(run_tests.py, e2e/)
├── tools/                   # 보조 스크립트 (예: sanitize_examples.py)
├── commands/                # 슬래시 커맨드
│   ├── create.md            # /bbtg:create — 테스트 생성
│   └── run.md               # /bbtg:run — 테스트 실행 + 커버리지
└── skills/                  # Claude Code가 자동 발견하는 스킬
    ├── generate-tests/          # 테스트 생성 파이프라인 (Pre-Step → Step 6; Step 6 의 실행·보강 절차는 run-tests 에 정의)
    ├── run-tests/           # 테스트 실행 + 커버리지 보강 루프
    ├── inspect-batch/       # Spring Batch Job·Runner 진입점 탐지 + batch-map 산출
    ├── run-batch-job/       # 배치 컨테이너 N회 실행 + 실행별 JaCoCo exec 머지
    ├── generate-batch-tests/    # 배치 테스트 생성 파이프라인 (+ templates/: BatchLauncher.java, BatchMeta.java)
    ├── run-scheduled-job/       # 스케줄 테스트 실행: 오버라이드 jar 빌드 + 기동 프로브 + 실행별 JaCoCo exec 머지
    ├── generate-scheduled-tests/    # 스케줄 배치 테스트 생성 파이프라인 (+ templates/: ScheduledLauncher, InvokeLauncher, QuartzMeta 등, templates/override/: 주입 호출기 빈)
    ├── run-listener-tests/      # 리스너 테스트 실행: 공유 SUT 기동 + 준비 게이트 + 브로커 자원 레지스트리·누수 게이트 + 오버라이드 jar 빌드·기동 프로브
    ├── generate-listener-tests/ # 리스너 테스트 생성 파이프라인 (+ templates/: ListenerEnv, KafkaProbe, RabbitProbe, ListenerLauncher, templates/override/: ListenerIsolationConfig)
    ├── run-dbjob-tests/         # DB 저장 잡 테스트 실행: 공유 SUT 기동 + 준비 게이트(주차 포함) + 스키마 레지스트리·누수 게이트 + 오버라이드 jar 빌드·기동 프로브
    ├── generate-dbjob-tests/    # DB 저장 잡 테스트 생성 파이프라인 (+ templates/: DbJobEnv, DbJobAdapter, JobRunr9Adapter, DbScheduler16Adapter, JavaSerial, templates/override/: DbJobInvokeRunner)
    ├── common_lib/               # 공통 라이브러리 (Java 파서, ER 그래프, 로거, 공유 SUT 수명주기 shared_sut.py, 버전 어댑터 dbjob_adapters/, 생성기 공통 Java 템플릿 java_templates/: TestSchema·SchemaDb 등)
    ├── inspect-stack/         # 프로젝트 기술 스택 탐지
    ├── dependency-map/          # Controller 의존성 트리 분석
    ├── scan-test-assets/      # 기존 테스트 자산 스캔 (중복/지원클래스/태그규약/빌드필터)
    ├── plan-tests/       # 필수 테스트 케이스 산출물 생성
    ├── mutate-red-params/ # RED 파라미터 기반 Invalid Input 변조 테스트 생성
    ├── inspect-auth/        # 인증 흐름 분석
    ├── find-external-calls/    # 외부 연동 탐지
    ├── derive-test-data/        # DB 테이블/컬럼 분석 + 픽스처 SQL 생성
    ├── check-test-code/       # 테스트 코드 정적 검증
    ├── prepare-test-env/           # 테스트 환경 구성
    ├── server-coverage/            # JaCoCo 커버리지 측정
    ├── assess-coverage/         # 커버리지 판정 + 미커버 분석 + TAUTOLOGY 경고
    ├── assess-mutation/         # 뮤테이션 충분성 게이트 (커버리지 보완)
    ├── troubleshoot-failures/         # 테스트 실패 진단 (29개 진단 카테고리)
    ├── triage-ci-failures/    # CI 테스트 실패 분석 (Jira + GitHub 연동, skills/.env 필요)
    ├── k6-perf-test/          # AWS DLT 용 K6 부하 테스트 스크립트 생성
    ├── locust-perf-test/      # AWS DLT 용 Locust 부하 테스트 스크립트 생성
    └── jmeter-perf-test/      # AWS DLT 용 JMeter 테스트 플랜(.jmx) 생성
```

---

## 사전 요구사항

BBTG가 실행되는 환경에 아래 프로그램이 필수적으로 설치되어 있어야 합니다.

| 프로그램 | 용도 | 설치 가이드 |
|---------|------|------------|
| Python 3.9+ | 정적 분석 스킬 실행 (최소 3.9 — CI 가 3.9 문법 게이트를 돌립니다. 3.12/3.13 은 CI 테스트 매트릭스) | [python.org](https://www.python.org/downloads/) |
| Docker Desktop 또는 Docker Engine + Compose | 테스트 서버/DB/WireMock 환경 구성 | [docker.com](https://www.docker.com/products/docker-desktop/) |
| Java (JDK) | 테스트 빌드 및 실행. 대상 프로젝트의 Java 버전에 맞춰 설치. **배치·스케줄·리스너·DB 저장 잡 파이프라인은 호스트 JDK 17 이상 필수**(대상 SUT는 Java 8~21. SUT 빌드에 다른 JDK를 쓰려면 `--build-java-home`) | [adoptium.net](https://adoptium.net/) |
| Gradle 또는 Maven (배치 파이프라인은 Ant·Eclipse 프로젝트도 지원) | 프로젝트 빌드 시스템. 배치 파이프라인의 빌드·버전 범위는 [지원 빌드·버전](#지원-빌드버전) 표를 참고하십시오. Ant 프로젝트는 호스트에 Apache Ant 1.10+(`ant` 또는 `ANT_HOME`)가 필요합니다 | 대상 프로젝트에 포함 |
| (선택) `skills/.env` | `triage-ci-failures` 전용. `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_TOKEN`, `GITHUB_TOKEN` | 이 스킬은 Jira 이슈에 댓글을 달고 상태를 전이하는 **쓰기** 작업을 수행하므로, 사용하지 않으면 파일을 만들지 않습니다 |

대상 프로젝트에는 생성된 테스트가 사용하는 테스트 의존성 — JUnit 5(Jupiter), RestAssured, 대상 DB 의 JDBC 드라이버, 외부 HTTP 연동을 스텁하는 경우 WireMock(`org.wiremock:wiremock-standalone`) — 이 `pom.xml`/`build.gradle` 에 이미 선언되어 있어야 합니다. OpenTelemetry Java Agent JAR 은 Pre-Step 에서 `target/otel-agent/` 로 내려받습니다(인터넷 접근 필요). BBTG 는 빌드 파일에 의존성을 자동으로 추가하지 않습니다. 없으면 생성된 테스트가 컴파일되지 않으므로 먼저 추가하십시오.

---

## 설치

### 1. 소스 준비

이 저장소 디렉토리가 곧 로컬 마켓플레이스입니다(`.claude-plugin/marketplace.json` 의 `source: "./"`). 저장소를 clone 한 뒤 그 경로를 다음 단계에 사용합니다 (private 저장소이므로 접근 권한이 필요합니다):

```bash
git clone git@github.com:baekchangjoon/bbtg.git
```

### 2. Claude Code에 플러그인 설치

Claude Code 세션에서 bbtg 디렉토리를 로컬 마켓플레이스로 등록하고 플러그인을 설치합니다:

```
/plugin marketplace add /path/to/bbtg
/plugin install bbtg@bbtg
```

현재 플러그인 버전은 **1.9.0** 입니다(`.claude-plugin/plugin.json`). 플러그인 개발자는 소스를 갱신한 뒤 `.claude-plugin/plugin.json` 의 `version` 을 올리고 `/plugin` 에서 update 해야 설치본이 바뀝니다. 같은 버전으로는 갱신되지 않습니다.

설치하면 스킬 29개(`generate-tests`, `run-tests`, `generate-batch-tests`, `generate-scheduled-tests`, `generate-listener-tests`, `generate-dbjob-tests` 오케스트레이션 6종 + `run-dbjob-tests` 를 포함한 분석·실행·운영 20종 + 부하 테스트 3종)와
슬래시 커맨드(`/bbtg:create`, `/bbtg:run`)가 자동 등록됩니다.
대상 프로젝트로 파일을 복사할 필요가 없습니다 — 스킬 안의 스크립트는 플러그인 경로(`${CLAUDE_PLUGIN_ROOT}`)에서 직접 실행됩니다.

### 3. Python 의존성

정적 분석 스킬이 사용하는 패키지를 설치합니다:

```bash
pip install -r requirements.txt
```

`requirements.txt`에는 `tree-sitter`, `tree-sitter-java`가 선언되어 있습니다. 부하 테스트 스킬(k6/locust/jmeter)은 각 스킬 디렉토리의 `requirements.txt`를 따로 설치합니다.

### (옵션) 참조 데이터 준비

프로젝트 루트에 `.bbtg/` 디렉토리를 생성하고, 참조 데이터를 넣어두면 테스트 정확도가 높아집니다:

```bash
mkdir -p .bbtg/references .bbtg/artifacts
```

| 유형 | 파일 패턴 | 위치 | 용도 |
|------|----------|------|------|
| DDL | `*.sql` | `.bbtg/references/` | 테이블 구조, FK, 트리거 등 DB 스키마 참조 |
| API 스펙 | `*api*.yml`, `*api*.yaml` | `.bbtg/references/` | 엔드포인트 요청/응답 스펙 교차 검증 |

---

## 빠른 시작

### 테스트 생성: 첫 프롬프트 예시

플러그인 설치와 Python 의존성 설치가 완료되면, Claude Code에서 아래와 같이 요청합니다 (또는 `/bbtg:create` 커맨드 사용):

```
src/main/java/com/example/controller/OrderController.java 파일에 대해 
Black-Box API Integration Test를 생성해줘.
```

BBTG가 파이프라인(Pre-Step → Step 0 ~ 6)을 실행하며, 예를 들어 `POST /order/create` 엔드포인트에 대해 다음 산출물을 생성합니다:

- 테스트 코드: `src/test/java/.../OrderCreatePostBlackBoxTest.java`
- Setup/Teardown SQL: `src/test/resources/sql/order-create-post-setup.sql`, `order-create-post-teardown.sql`
- WireMock 스텁: `src/test/resources/wiremock/order-create-post-{외부시스템}-{시나리오}.json` (외부 연동이 있는 경우)
- `src/test/resources/junit-platform.properties` (`@Execution(CONCURRENT)` 를 쓰는 경우 병렬 활성 설정)

파일명은 `{경로 Pascal}{HTTP 메서드}BlackBoxTest.java`, `{경로-kebab}-{http-method}-setup.sql` 규칙을 따릅니다. 같은 경로에 GET/POST 가 함께 있어도 충돌하지 않도록 HTTP 메서드를 항상 붙입니다. 대상 저장소에 이미 테스트 네이밍 규약이 있으면(Step 0.5 에서 탐지) 그 규약을 우선합니다.

`/bbtg:create` 는 코드 생성과 정적 검증(Step 5-B)에서 멈추지 않고 Step 6 — Docker 환경 기동, 테스트 실행, 커버리지 판정·보강 — 까지 이어서 수행합니다. 즉 한 번의 `/bbtg:create` 로 대상 프로젝트에 Docker 컨테이너가 기동되고 테스트가 실제로 실행됩니다. 아래 `/bbtg:run` 은 이미 생성된 테스트를 다시 실행·보강하거나 뮤테이션 게이트를 돌릴 때 단독으로 사용합니다.

### 배치 테스트 생성: 프롬프트 예시

Spring Batch Job 이나 `CommandLineRunner`/`ApplicationRunner` 구현은 HTTP 가 아니라 별도 프로세스로 실행되므로 전용 파이프라인(`generate-batch-tests`)을 사용합니다. `/bbtg:create` 에 Job 설정 클래스나 Runner 를 지정하면 라우팅됩니다:

```
src/main/java/com/example/settle/SettlementJobConfig.java 의 settlementJob 에 대해
배치 블랙박스 테스트를 생성해줘.
```

산출물은 `{Job}BatchBlackBoxTest.java`, Job 별 setup/teardown SQL, WireMock 스텁(실행별 URL 프리픽스 격리)입니다. 실행은 `run-batch-job` 이 담당합니다. 자세한 내용은 아래 "배치(Spring Batch) 테스트" 절을 참고하십시오.

**사전 준비 (배치):** 호스트에 JDK 17(`run-batch-job` 이 호스트에서 `mvn`·`java` 를 호출합니다), Docker + compose v2, 전체 분석용 tree-sitter(`pip install -r requirements.txt`)가 필요하고, 대상 앱은 실행 가능한 jar(Spring Boot fat jar)로 빌드되어야 합니다.

**라우팅:** `/bbtg:create` 는 대상 파일에 `@RestController`/`@Controller` 가 있으면 HTTP 파이프라인(`generate-tests`)을, 없으면 `inspect-batch --list` 를 실행해 진입점으로 등재된 Job/Runner 이면 배치 파이프라인을 씁니다. 어느 쪽도 아니거나 둘 다 해당하면 사용자에게 묻습니다. `@Scheduled` 메서드나 Quartz Job 은 `inspect-batch --list` 의 `scheduled_method`/`quartz_job` 진입점으로 등재되며 스케줄 파이프라인(`generate-scheduled-tests`)으로 라우팅됩니다. 라우팅 판정은 매번 `inspect-batch --list` 를 새로 실행해서 내립니다. `@KafkaListener`/`@RabbitListener` 는 `message_listener` 진입점으로 등재되며 리스너 파이프라인(`generate-listener-tests`)으로 라우팅됩니다. JobRunr `@Recurring`/`scheduleRecurrently`, db-scheduler `RecurringTask`·`OneTimeTask` 는 `db_job` 진입점으로 등재되며 DB 저장 잡 파이프라인(`generate-dbjob-tests`)으로 라우팅됩니다.

| `inspect-batch --list` 등재 kind | 파이프라인 |
|---|---|
| `@RestController`/`@Controller` (등재 불필요) | `generate-tests` |
| `batch_job` / `runner` | `generate-batch-tests` |
| `scheduled_method` / `quartz_job` | `generate-scheduled-tests` |
| `message_listener` | `generate-listener-tests` (JMS/SQS 는 `generation: unsupported` 로 보고만 함) |
| `db_job` | `generate-dbjob-tests` (지원 범위 밖 버전·판정 불가 진입점은 `generation: unsupported` 로 보고만 함) |
| 둘 이상 섞임 | 배치 → 스케줄 → 리스너 → db_job 순서로 지시서를 수행하되 pre-step 은 1회 (배치와 스케줄이 둘 다 있으면 두 지시서 모두 수행) |
| 어느 쪽도 아니거나 Controller 와 공존 | 사용자에게 확인 |

생성된 배치 테스트 실행 예시 (`/bbtg:run`):

```
/bbtg:run SettlementJobBatchBlackBoxTest
```

`/bbtg:run` 은 클래스 이름으로 실행기를 고릅니다 — `*BatchBlackBoxTest`/`*RunBlackBoxTest` 는 `run-batch-job`, `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` 는 `run-scheduled-job`, `*ListenerBlackBoxTest` 는 `run-listener-tests`, `*DbJobBlackBoxTest` 는 `run-dbjob-tests`, 그 외는 `run-tests`. 배치 파이프라인 전체를 샘플 프로젝트로 검증하는 E2E 는 `python3 tests/e2e/batch/run_e2e.py` 입니다(`--case E2E-B1` 처럼 케이스 지정, Docker 필요).

> 문서의 `$CLAUDE_PLUGIN_ROOT/skills/<x>/cli.py` 는 플러그인 설치 경로입니다. 저장소를 clone 해 직접 실행할 때는 clone 루트에서 `python3 skills/<x>/cli.py` 와 같습니다.

### 스케줄 배치 테스트 생성: 프롬프트 예시

`@Scheduled` 메서드와 Quartz Job 은 HTTP 요청도 `main` 종료도 없이 스케줄러가 호출하므로 전용 파이프라인(`generate-scheduled-tests`)을 사용합니다:

```
src/main/java/com/example/settle/SettleScheduler.java 의 settleDaily 에 대해
스케줄 블랙박스 테스트를 생성해줘.
```

**사전 준비 (스케줄):** Docker + Compose v2, 호스트 PATH 의 JDK 17(또는 `JAVA_HOME`)과 Maven(`mvn` — `--include-tags` 는 Maven 전용), 비어 있는 포트 13307(MySQL)·9091(WireMock)(생성되는 compose 기준), 스키마 격리용 MySQL/MariaDB admin 계정(`CREATE DATABASE`/`GRANT` — `--db-admin-user`/`--db-admin-password`), 전체 분석용 tree-sitter(`pip install -r requirements.txt`)가 필요하고, 대상 앱은 fat jar 로 빌드되어야 합니다. 테스트별 스키마 격리는 MySQL/MariaDB 만 지원하며 PostgreSQL 은 `--isolation lock` 모드로만 씁니다.

**첫 실행 흐름:** `/bbtg:create` 는 코드 생성에서 멈추지 않고 Docker 실행(B6, 뮤테이션 게이트 포함)까지 이어집니다. 예제(진입점 6개)에서는 전체가 약 9분 걸렸습니다. 처음 한 번은 Pre-Step 으로 `mvn -q -DskipTests package`, `run-scheduled-job --build-override`(오버라이드 jar), `--probe-startup`(기동 시간 측정 → 허용 시간 `recommended_allowance_seconds`)을 수행합니다.

산출물은 `{Class}{Method}ScheduledBlackBoxTest.java`(Quartz 는 `*QuartzBlackBoxTest.java`), 테스트별 setup SQL, WireMock 스텁입니다. `/bbtg:run` 은 `*ScheduledBlackBoxTest`/`*QuartzBlackBoxTest` 를 `run-scheduled-job` 으로 보내며, 배치 테스트와 섞여 있으면 두 실행기를 순차로 돌리되 `--server-dir` 을 공유합니다. 자세한 내용은 아래 "스케줄 배치(@Scheduled·Quartz) 테스트" 절을 참고하십시오.

생성된 스케줄 테스트 실행 예시 (`/bbtg:run`):

```
/bbtg:run SettleSchedulerSettleDailyScheduledBlackBoxTest
```

### 메시지 리스너 테스트 생성: 프롬프트 예시

`@KafkaListener`·`@RabbitListener` 는 HTTP 요청도 `main` 종료도 없이 브로커 메시지로 호출되므로 전용 파이프라인(`generate-listener-tests`)을 사용합니다:

```
src/main/java/com/example/order/listener/OrderEventListener.java 의 onOrderCreated 에 대해
리스너 블랙박스 테스트를 생성해줘.
```

**사전 준비 (리스너):** Docker + Compose v2, 호스트 PATH 의 JDK 17(또는 `JAVA_HOME`)과 Maven, 전체 분석용 tree-sitter(`pip install -r requirements.txt`)가 필요하고 대상 앱은 fat jar 로 빌드되어야 합니다. 생성되는 compose 가 쓰는 이미지는 `apache/kafka:3.8.0`(Kafka)·`rabbitmq:3.13-management`(RabbitMQ)·`mysql:8`·`wiremock/wiremock:3.5.4` 이고, 기본 호스트 포트는 Kafka `19092`, RabbitMQ `5673`(AMQP)·`15673`(management), MySQL `13307`, WireMock `9091` 이며 비어 있어야 합니다(`prepare-test-env` 의 `--kafka-host-port`/`--rabbit-host-port`/`--rabbit-mgmt-host-port` 로 바꿀 수 있고, PostgreSQL 은 `15432` 로 게시됩니다). 대상 프로젝트의 test classpath 에 `kafka-clients`(Kafka 리스너)·`amqp-client`(Rabbit 리스너)가 있어야 합니다 — 생성기는 빌드 파일을 자동으로 수정하지 않고, 없으면 추가 방법만 안내합니다.

**환경 준비:** Pre-Step 이 `prepare-test-env --path . --write-ddl docker/init-db` 를 실행하고, 산출 JSON 의 `recipes.compose_listener` 를 `docker/docker-compose.yml` 로 저장해 브로커 포함 compose 를 만듭니다. `/bbtg:create` 는 이 과정을 자동으로 수행하며, 직접 하려면 `skills/generate-listener-tests/SKILL.md` 의 Pre-Step 절차를 따르십시오. 호스트 포트를 기본값에서 바꿨다면 `run-listener-tests` 에도 같은 값을 `--kafka-bootstrap`/`--rabbit-url`/`--rabbit-mgmt-url` 로 넘겨야 합니다.

**첫 실행 흐름:** `/bbtg:create` 는 코드 생성에서 멈추지 않고 L6 단계(Docker 실행, 커버리지 판정, 뮤테이션 게이트)까지 이어집니다. 처음 한 번은 Pre-Step(`mvn -q -DskipTests package`, `--build-override`, `--probe-startup`)과 이미지 빌드가 포함되어 오래 걸립니다. 전체 E2E 기준 실측은 2080초입니다.

산출물은 `{Class}{Method}ListenerBlackBoxTest.java`, 테스트별 setup SQL, WireMock 스텁, 지원 클래스(`ListenerEnv`·`KafkaProbe`·`RabbitProbe`·`ListenerLauncher`)입니다. `/bbtg:run` 은 `*ListenerBlackBoxTest` 를 `run-listener-tests` 로 보냅니다. 배치·스케줄 테스트와 섞여 있으면 `run-batch-job` → `run-scheduled-job` → `run-listener-tests` 순으로 순차 실행하며, 스케줄과 리스너를 함께 쓰면 `run-listener-tests --build-override` 를 마지막에 실행합니다(`run-scheduled-job` 의 override.jar 에는 `ListenerIsolationConfig` 가 없습니다). 자세한 내용은 아래 "메시지 리스너(Kafka·RabbitMQ) 테스트" 절을 참고하십시오.

생성된 리스너 테스트 실행 예시 (`/bbtg:run`):

```
/bbtg:run OrderEventListenerOnOrderCreatedListenerBlackBoxTest
```

### DB 저장 잡 테스트 생성: 프롬프트 예시

JobRunr·db-scheduler 잡은 다음 실행 시각과 완료 상태를 DB 테이블의 행으로 관리하므로 전용 파이프라인(`generate-dbjob-tests`)을 사용합니다:

```
src/main/java/com/example/dbjob/tasks/NotifyTaskConfig.java 의 notify-user 태스크에 대해
DB 저장 잡 블랙박스 테스트를 생성해줘.
```

**사전 준비 (DB 저장 잡):** Docker + Compose v2, 호스트 PATH 의 JDK 17(또는 `JAVA_HOME`)과 Maven, 전체 분석용 tree-sitter(`pip install -r requirements.txt`)가 필요하고 대상 앱은 fat jar 로 빌드되어야 합니다. 생성되는 compose 는 `mysql:8`·`wiremock/wiremock:3.5.4` 를 쓰고, 기본 호스트 포트는 MySQL `13307`, WireMock `9091`(1·2·3a 와 같음)입니다. 테스트별 스키마(`isolated_instance`)는 MySQL/MariaDB 에서만 쓸 수 있고, DB 계정에 스키마 생성·GRANT 권한이 있어야 합니다.

**환경 준비:** Pre-Step 이 `prepare-test-env --path . --write-ddl docker/init-db` 로 compose 레시피(`recipes.compose_dbjob`, 서비스 `dbjob`·`dbjob-isolated`)와 db-scheduler DDL(`docker/init-db/04-dbscheduler-<db>.sql`, 앱이 스스로 만들지 않을 때만)을 만들고, 주입 대상이 있으면 `run-dbjob-tests --build-override` 로 오버라이드 jar 를 빌드합니다. 이어서 `run-dbjob-tests --probe-startup` 이 SUT 를 한 번 띄워 라이브러리 버전·기동 시간·발화(당기기) 가능 여부를 실측해 `.bbtg/artifacts/test-env/dbjob-startup.json` 에 쓰고, `inspect-batch --dbjob <lib>:<id>` 가 이 실측으로 진입점을 다시 판정합니다. 1·2·3a 실행기와 함께 쓰면 `run-dbjob-tests --build-override` 를 가장 마지막에 실행합니다. 자세한 절차는 `skills/generate-dbjob-tests/SKILL.md` 의 Pre-Step 을 따르십시오.

산출물은 `{Lib}{Name}DbJobBlackBoxTest.java`, 진입점별 setup/teardown SQL, WireMock 스텁, 지원 클래스(`DbJobEnv`·`DbJobAdapter`·버전 어댑터 구현·`JavaSerial` 과 1·2차 지원 클래스)입니다. `/bbtg:run` 은 `*DbJobBlackBoxTest` 를 `run-dbjob-tests` 로 보냅니다. 다른 테스트와 섞여 있으면 `run-batch-job` → `run-scheduled-job` → `run-listener-tests` → `run-dbjob-tests` 순으로 실행하고 `--server-dir` 을 공유합니다. 자세한 내용은 아래 "DB 저장 잡(JobRunr·db-scheduler) 테스트" 절을 참고하십시오.

생성된 DB 저장 잡 테스트 실행 예시 (`/bbtg:run`):

```
/bbtg:run DbschedulerNotifyUserDbJobBlackBoxTest
```

### 테스트 실행: 두 번째 프롬프트 예시

테스트 코드가 생성되었다면, 이제 실제로 테스트를 실행하고 커버리지를 측정할 차례입니다. Claude Code에서 아래와 같이 요청하세요 (또는 `/bbtg:run` 커맨드 사용):

```
생성된 OrderCreatePostBlackBoxTest를 실행하고 커버리지를 측정해줘.
```

접속 정보(서버 URL, DB, WireMock 등)는 테스트 생성 단계의 Pre-Step에서 생성된 `.bbtg/artifacts/test-env/{ProjectName}.json` 산출물을 BBTG가 자동으로 참조합니다.

테스트 생성 파이프라인의 Pre-Step에서 BBTG가 Docker 환경 파일을 자동 생성합니다:

```
docker/
├── Dockerfile                    # 대상 서비스 빌드 (WAR/JAR → 이미지)
├── docker-compose.yml            # 전체 테스트 환경 (app + DB + WireMock; AWS 연동이 있으면 LocalStack 추가)
├── docker-compose.coverage.yml   # 커버리지 실행용 override (JaCoCo agent 주입; OTEL agent 는 docker-compose.yml 의 JDK_JAVA_OPTIONS 로 항상 부착)
├── init-db/                      # DDL 초기화 스크립트
├── jacoco-agent/                 # JaCoCo agent JAR
├── jacoco-output/                # 커버리지 exec 파일 출력
├── localstack-init/              # LocalStack 초기화 스크립트 (AWS 연동이 있는 경우)
└── conf-override/                # 외부 라이브러리 설정 오버라이드 (필요 시)
```

OpenTelemetry Java Agent 는 `target/otel-agent/opentelemetry-javaagent.jar` 에 두며 Dockerfile 이 이 경로를 복사합니다. app 서비스는 OTEL agent 를 `JDK_JAVA_OPTIONS` 로, JaCoCo agent 를 `JAVA_TOOL_OPTIONS`(`server-coverage` 가 호스트 환경변수로 주입) 로 나누어 부착합니다. 두 agent 를 `JAVA_TOOL_OPTIONS` 하나에 기본값으로 묶으면 `server-coverage` 가 값을 덮어쓰는 순간 OTEL 이 빠져 WireMock 의 baggage 격리가 깨집니다 (`examples/` 실행에서 실측).

테스트 실행 시 BBTG가 다음 루프를 수행합니다:

1. `docker compose up`으로 app 서버(JaCoCo agent 포함) + DB + WireMock(+ LocalStack) 기동
2. 로컬에서 Gradle/Maven으로 테스트 실행 (RestAssured → app 서버 → DB/WireMock)
3. RED 이면 `troubleshoot-failures` 로 로그를 진단하고 테스트 코드·SQL·스텁을 수정해 2번부터 재실행 (최대 3회. 그래도 RED 면 시도 내역과 함께 사용자에게 보고). GREEN 이면 다음 단계로
4. app 컨테이너 종료 → JaCoCo exec 파일 수집 → 커버리지 리포트 생성
5. 대상 클래스별 구문 커버리지 70% 이상인지 판정
6. 미달 시 미커버 분기를 분석하여 테스트를 자동 추가하고 1번부터 재실행 (3번의 RED 루프와 별개로 최대 3회 반복)
7. 커버리지 PASS 후 뮤테이션 충분성 게이트(`assess-mutation`): 프로덕션 코드에 결함을 가역적으로 주입하고 재빌드·재기동(`docker/mutation-restart.sh`)해 테스트가 실제로 실패하는지 확인. 샘플 뮤테이션 스코어 80% 이상이면서 최고위험 뮤턴트 생존 0건이면 PASS. 표본 부족·베이스라인 RED 는 UNDETERMINED 로 보고하고 진행을 막지 않음
8. 생존 뮤턴트가 있으면 기존 테스트에 단언을 보강하고 7번을 재실행 (최대 2회). 게이트 종료 후 소스는 바이트 단위로 원본과 동일해야 하며, 작업 트리가 dirty 하면 `--allow-dirty` 없이는 실행되지 않음


---

## 스킬 상세

### 테스트 생성 파이프라인 스킬

| 스킬 | 설명 |
|------|------|
| `inspect-stack` | 프로젝트 빌드 파일(pom.xml, build.gradle)과 설정 파일을 분석하여 기술 스택 탐지 |
| `dependency-map` | Controller → Service → Mapper → SQL → DB 테이블 의존성 트리를 정적 분석하여 마크다운 산출물 생성 |
| `scan-test-assets` | 대상 저장소에 이미 있는 테스트 클래스·커버 엔드포인트·공용 지원 클래스·태그/네이밍 규약·빌드 태스크 필터를 스캔하고, 각 테스트가 어느 빌드 태스크에서 실제로 선택되는지 예측. 중복 생성을 막고, 빌드 태스크가 테스트를 0건 선택한 채 성공으로 끝나는 상황(이 문서에서 "공허한 green" 이라 부름)을 차단 ([설계](docs/design/existing-test-asset-scan.md)) |
| `plan-tests` | RED 파라미터(요청 파라미터 중 서비스 로직의 분기 조건이나 동등 비교에 쓰이는 핵심 파라미터)의 분기 조건과 DTO Bean Validation 제약(@NotNull/@Size/@Min 등)에서 필수 Happy Path/Invalid Input/Error Path 테스트 케이스를 자동 도출 |
| `mutate-red-params` | RED 파라미터에 변조 룰(NULL, EMPTY, SPECIAL_CHAR 등)을 적용하여 Invalid Input 테스트 계획 + Java 코드 스니펫 생성 (인증 헤더·응답 계약은 inspect-auth 산출물/실측값만 주입, 미확인 시 TODO 주석) |
| `inspect-auth` | 인터셉터/필터 체인을 분석하여 인증 통과에 필요한 헤더, throw 분기, DB 의존성 추출 |
| `find-external-calls` | Controller DI 체인을 재귀 탐색하여 non-DI 외부 연동(new, static, HTTP)과 이벤트/메시지 발행(Kafka, ApplicationEventPublisher 등)을 수집 + WireMock/컨슈머 검증 전략 판단 |
| `derive-test-data` | JPA Entity/MyBatis Mapper를 분석하여 테스트용 DB 셋업/티어다운 SQL 자동 생성 |
| `check-test-code` | 생성된 테스트 코드의 금지 키워드(@MockBean 등), 내부 import, WireMock JSON 유효성, 항상 참인 단언·teardown SQL 과대범위 삭제 정적 검증 |
| `prepare-test-env` | 프로젝트 분석 기반 테스트 환경(서버 타입, DB, 빌드 시스템) 구성 정보 생성. 배치 프로젝트는 `batch` 섹션(메타 스키마 provisioning 필요 여부 등)을 함께 산출. 리스너: 브로커 포함 compose 레시피(`recipes.compose_listener`). DB 저장 잡: `dbjob` 섹션, compose 레시피(`recipes.compose_dbjob`), 스케줄러 DDL |

### 배치 테스트 스킬

| 스킬 | 설명 |
|------|------|
| `inspect-batch` | Spring Batch Job(5.x)과 `CommandLineRunner`/`ApplicationRunner` 구현을 탐지해 Step 구성, JobParameters 계약, 외부 연동, `parallel_safety`(`partitioned`/`shared_scan`/`unknown`)를 batch-map JSON 으로 산출. 6.x 는 탐지만 지원 |
| `run-batch-job` | 생성된 배치 테스트를 실행. 배치 1회 = 컨테이너 1개(`docker compose run`)로 N회 병렬 실행하고, 실행별 JaCoCo exec 를 머지해 리포트 생성. 라벨 스코프 누수 게이트·타임아웃 정리 포함 |
| `generate-batch-tests` | `inspect-batch` → `dependency-map`/`plan-tests`/`find-external-calls`/`derive-test-data` → 코드 생성 → `check-test-code --profile batch` → `run-batch-job` 오케스트레이션. `templates/BatchLauncher.java`·`BatchMeta.java` 지원 클래스를 대상 프로젝트에 복사 |

### 스케줄 배치 테스트 스킬

| 스킬 | 설명 |
|------|------|
| `generate-scheduled-tests` | `inspect-batch --list`(`scheduled_method`·`quartz_job`) → 트리거 경로 결정(주입 호출기 / 프로퍼티 오버라이드) → `dependency-map`/`plan-tests`/`derive-test-data` → 코드 생성 → `check-test-code` → `run-scheduled-job` 오케스트레이션. `ScheduledLauncher`·`InvokeLauncher`·`QuartzMeta`·`TestSchema` 등 지원 클래스와 주입 호출기 오버라이드 소스를 대상 프로젝트에 복사 |
| `run-scheduled-job` | 생성된 스케줄 테스트를 실행. 오버라이드 jar 빌드(`--build-override`), 기동 프로브(`--probe-startup`), 테스트별 DB 스키마 격리, 실행별 JaCoCo exec 머지, 라벨 스코프 누수 게이트·타임아웃 정리 포함 |

### 메시지 리스너 테스트 스킬

| 스킬 | 설명 |
|------|------|
| `generate-listener-tests` | `inspect-batch --list`(`message_listener`) → 격리 모드·완료 장벽 판정 → `dependency-map`/`plan-tests`/`find-external-calls`/`derive-test-data` → 코드 생성 → `check-test-code --profile listener` → `run-listener-tests` 오케스트레이션. `ListenerEnv`·`KafkaProbe`·`RabbitProbe`·`ListenerLauncher` 지원 클래스와 폴백 인스턴스용 오버라이드 소스(`ListenerIsolationConfig`)를 대상 프로젝트에 복사 |
| `run-listener-tests` | 생성된 리스너 테스트를 실행. 공유 SUT 기동·준비 게이트(대상 group 의 파티션 할당 확인), 오버라이드 jar 빌드(`--build-override`), 기동 프로브(`--probe-startup`), 브로커 자원(토픽·group·큐) 레지스트리와 누수 게이트(exit 4), 중단 시 정리, 실행별 JaCoCo exec 머지 포함 |

### DB 저장 잡 테스트 스킬

| 스킬 | 설명 |
|------|------|
| `generate-dbjob-tests` | `inspect-batch --list`(`db_job`) → `inspect-batch --dbjob` 재판정(버전 어댑터 선택·격리 모드·트리거 경로) → `dependency-map`/`plan-tests`/`find-external-calls`/`derive-test-data` → 코드 생성 → `check-test-code --profile dbjob` → `run-dbjob-tests` 오케스트레이션. `DbJobEnv`·`DbJobAdapter`·버전 어댑터 구현(batch-map `adapter_java_class` 에 해당하는 것만)·`JavaSerial` 지원 클래스를 대상 프로젝트에 복사. 어댑터 추가 가이드 포함 |
| `run-dbjob-tests` | 생성된 DB 저장 잡 테스트를 실행. 공유 SUT 기동·준비 게이트(스케줄러 테이블·활성 recurring 행·비대상 주차 확인), 오버라이드 jar 빌드(`--build-override`), 기동 프로브(`--probe-startup`), run 스키마·테스트별 스키마 레지스트리와 누수 게이트(exit 4), 중단 시 정리, 실행별 JaCoCo exec 머지 포함 |

`dependency-map`(`--entry-kind batch|runner|scheduled|listener|dbjob`), `plan-tests`(`--entry-kind batch|scheduled|listener|dbjob`), `check-test-code`(`--profile {http,batch,scheduled,listener,dbjob}`), `derive-test-data`, `scan-test-assets` 는 배치·스케줄·리스너·DB 저장 잡 입력을 받도록 확장되어 있습니다.

### 테스트 실행 및 커버리지 스킬

| 스킬 | 설명 |
|------|------|
| `server-coverage` | Docker Compose로 앱 서버에 JaCoCo agent를 붙여 서버 사이드 커버리지 측정 |
| `assess-coverage` | JaCoCo 리포트(XML/HTML)를 파싱하여 클래스별 커버리지 판정(PASS/FAIL) + 미커버 라인 분석. 산출 범위(메서드 필터 여부)를 명시하고 INSTRUCTION/BRANCH를 병기하며, 분기가 0개라 커버리지 100% 가 아무 정보도 주지 않는 메서드에는 TAUTOLOGY 경고를 붙임 |
| `assess-mutation` | 프로덕션 코드에 고위험 결함(뮤턴트)을 가역적으로 주입해 테스트가 실제로 실패하는지 검증하는 충분성 게이트. `targets` 로 인증·암호 클래스를 필수 대상에 넣고, 미실행 뮤턴트·미커버 연산자·실행 커맨드를 산출물에 남겨 거짓 PASS를 막는다. 커버리지 게이트의 보완 단계 ([설계](docs/design/mutation-score-gate.md)) |
| `troubleshoot-failures` | 테스트 실패 시 Maven 로그를 분석하여 29개 진단 카테고리(로그 정규식 28개: AUTH, DB, WireMock, FK, 시퀀스 경쟁, 형태별 실행 실패 등 + 소스 구성 검사 1개: JUnit 병렬 미활성)를 자동 매칭하고 수정 방향을 제시 |

### CI/운영 스킬

| 스킬 | 설명 |
|------|------|
| `triage-ci-failures` | Jira 미분석 티켓 조회 → GitHub 아티팩트 다운로드 → 실패 데이터 수집 → 근본 원인 분석 → Jira 댓글 추가 파이프라인 |

### 부하 테스트 스킬

기능 테스트 파이프라인과 별도로 동작하며, AWS Distributed Load Testing(DLT) 에 업로드할 스크립트 패키지를 생성합니다. 각 스킬 디렉토리의 `requirements.txt`(Jinja2 등)를 따로 설치합니다.

| 스킬 | 설명 |
|------|------|
| `k6-perf-test` | K6 JavaScript 부하 테스트 스크립트 생성. 다단계 비즈니스 플로우, 인증(JWT/API Key/Basic/OAuth2), CSV 테스트 데이터, teardown 지원 |
| `locust-perf-test` | Locust Python 부하 테스트 스크립트 생성. 순차 task set, 사용자별 인증, CSV 데이터, 이벤트 리스너 teardown 지원 |
| `jmeter-perf-test` | JMeter 테스트 플랜(.jmx) 생성. 다중 HTTP 샘플러, setUp ThreadGroup 인증, CSV Data Set Config, teardown ThreadGroup 지원 |

### 공통 라이브러리

| 모듈 | 설명 |
|------|------|
| `common_lib/source_parser.py` | tree-sitter 기반 Java 소스 파서 |
| `common_lib/inspector.py` | 공통 분석 유틸리티 |
| `common_lib/entity_graph.py` | ER 관계 그래프 |
| `common_lib/log_util.py` | 스킬 공통 로거 |
| `common_lib/build_meta.py` | Maven/Gradle 빌드 메타데이터·Java 버전 탐지 (inspect-stack, prepare-test-env 공용) |
| `common_lib/shared_sut.py` | 브로커와 무관한 공유 SUT 수명주기(기동·준비 게이트 골격·중단 정리·종료 코드). `run-listener-tests`·`run-dbjob-tests` 공용 |
| `common_lib/dbjob_adapters/` | DB 저장 잡 버전 어댑터(`jobrunr_v9`·`dbscheduler_v16`)와 레지스트리·DDL·격리 lint. 버전별 테이블·컬럼·상태 값·설정 키는 여기에만 둡니다 |

---

## 프로젝트 폴더 구조

BBTG는 대상 프로젝트 루트에 다음 디렉토리와 파일을 생성합니다:

```
대상 프로젝트/
├── .bbtg/
│   ├── references/                          # DDL, API 스펙 등 참조 문서 (사용자가 배치)
│   └── artifacts/                           # 스킬 산출물 (자동 생성) — 생성 스킬 → 경로
│       ├── test-env/{ProjectName}.json      #   prepare-test-env: 테스트 환경 정보
│       ├── dev-stack/{ProjectName}.md       #   inspect-stack: 기술 스택
│       ├── dependency-map/{Controller}_{method}.md  #   dependency-map: 의존성 트리
│       ├── test-assets/scan.json            #   scan-test-assets: 기존 테스트 자산
│       ├── test-plan/{Class}_{Method}.md    #   plan-tests: 테스트 플랜 (+ cases.json: scan-test-assets --check-duplicate 입력)
│       ├── key-params/{Class}_{Method}.json #   plan-tests: RED 파라미터 (mutate-red-params 입력)
│       ├── invalid-input-plan/{Class}_{Method}.md   #   mutate-red-params: Invalid Input 변조 플랜
│       ├── inspect-auth/{endpoint-slug}.json        #   inspect-auth: 인증 흐름
│       ├── find-external-calls/{Class}_{method}.json #  find-external-calls: 외부 연동·이벤트 발행 (--include-di-analysis 시 {Class}.json 추가)
│       ├── test-data/                       #   derive-test-data: 테이블/컬럼 분석
│       ├── batch-map/{job}.json             #   inspect-batch: 배치 진입점 구조·parallel_safety (배치 프로젝트)
│       ├── batch-runs/{RUN_ID}/             #   run-batch-job: 실행별 기록·summary.json (배치 프로젝트)
│       ├── coverage/                        #   server-coverage·assess-coverage: 커버리지 판정
│       ├── mutation/                        #   assess-mutation: 뮤테이션 플랜·결과·베이스라인
│       ├── diagnosis/                       #   troubleshoot-failures: 실패 진단
│       └── test-results/                    #   run-tests: 실행 결과 XML 보존 (surefire/gradle)
├── docker/
│   ├── Dockerfile                           # 서비스 빌드
│   ├── docker-compose.yml                   # 테스트 환경 (app + DB + WireMock[+ LocalStack])
│   ├── docker-compose.coverage.yml          # 커버리지 실행 override (JaCoCo agent 만; OTEL 은 docker-compose.yml 의 JDK_JAVA_OPTIONS)
│   ├── init-db/                             # DDL 초기화 스크립트
│   │   ├── 01-spring-batch-schema.sql       #   Spring Batch 메타 스키마 (배치 프로젝트, provisioning 대상일 때)
│   │   └── 04-dbscheduler-<db>.sql          #   db-scheduler 테이블 DDL (DB 저장 잡 프로젝트, 앱이 스스로 만들지 않을 때)
│   ├── batch-output/                        # 배치 컨테이너 출력·실행별 JaCoCo exec (배치 프로젝트)
│   ├── jacoco-agent/                        # JaCoCo agent JAR
│   ├── jacoco-output/                       # 커버리지 exec 파일
│   ├── mutation-restart.sh                  # 뮤테이션 게이트의 재빌드·재기동 스크립트 (run-tests Phase 4 에서 생성)
│   ├── localstack-init/                     # LocalStack 초기화 (AWS 연동이 있는 경우)
│   └── conf-override/                       # 외부 라이브러리 설정 오버라이드 (필요 시)
├── target/otel-agent/opentelemetry-javaagent.jar   # OTEL Java Agent (Pre-Step 에서 다운로드)
└── src/test/
    ├── java/.../{PathPascal}{Method}BlackBoxTest.java  # 테스트 코드 (예: OrderCreatePostBlackBoxTest)
    ├── java/.../{Job}BatchBlackBoxTest.java            # 배치 테스트 코드 (예: SettlementJobBatchBlackBoxTest)
    ├── java/.../{Lib}{Name}DbJobBlackBoxTest.java      # DB 저장 잡 테스트 코드 (예: DbschedulerNotifyUserDbJobBlackBoxTest)
    └── resources/
        ├── junit-platform.properties        # 병렬 실행 설정 (@Execution(CONCURRENT) 사용 시)
        ├── sql/{path-kebab}-{method}-setup.sql     # 테스트 데이터 삽입 (예: order-create-post-setup.sql)
        ├── sql/{path-kebab}-{method}-teardown.sql  # 테스트 데이터 정리
        └── wiremock/{path-kebab}-{method}-{external}-{scenario}.json  # WireMock 스텁 매핑
```

`{path-kebab}-{method}` 는 엔드포인트 경로를 kebab-case 로 바꾸고 HTTP 메서드를 소문자로 붙인 이름입니다 (`POST /order/create` → `order-create-post`).

## 지원 배치 형태

| 형태 | 내용 | runtime | 트리거 수단 | 격리 모드 | 상태 | 한계 |
|---|---|---|---|---|---|---|
| F1 | Spring Boot 기반 Spring Batch | boot | 프로세스 1회 실행 | shared_db+tid | supported | Boot 2.7 + Batch 4.3, Boot 3 + Batch 5.x(6.x는 탐지만) |
| F2 | Boot 없이 Spring 컨텍스트를 띄우는 Spring Batch | spring | 프로세스 1회 실행(`main`·`CommandLineJobRunner`), 설정은 `-D`·overlay | shared_db+tid | supported(4a) | MySQL/MariaDB만, `JobOperator` 전용 시작·`tablePrefix`·하드코딩 JDBC URL·코드에 박힌 외부 URL 미지원, 생성 전 `--probe-forms` 필수(재빌드하면 다시) |
| F3 | Boot 없는 Spring Quartz | spring | 설정값 크론 재정의, JDBC nudge, 하드코딩 시각은 agent 즉시 실행 | db_per_test | supported(4b) | MySQL/MariaDB만(비 Boot PostgreSQL 미지원), 클러스터 Quartz·비기본 테이블 접두(`tablePrefix`)·식으로 정한 스케줄러 이름 미지원 |
| F4 | Spring Boot Quartz | boot | 주입·프로퍼티·JDBC nudge | db_per_test | supported | — |
| F5 | 순수 Java Quartz | plain | 설정값 크론 재정의(`-D`·env·overlay), JDBC nudge, 하드코딩 시각은 agent 즉시 실행 | db_per_test | supported(4b) | MySQL/MariaDB만(비 Boot PostgreSQL 미지원), 클러스터 Quartz·비기본 테이블 접두 미지원 |
| F6a | Boot 시작 시 무한루프(Runner·초기화 메서드·Ready 리스너) | boot | 관측 후 정지 | db_per_test | supported(4a) | 루프 탐지는 1단계 호출까지, inline 초기화 루프 미지원, SUT 컨테이너는 샌드박스 밖(2차 `scheduled` 서비스 공유) |
| F6b | Boot `@Scheduled`(설정 파일 시각) | boot | 프로퍼티·주입 | db_per_test | supported | — |
| F6c | Boot `@Scheduled`(하드코딩 시각) | boot | 주입 | db_per_test | supported | — |
| F7 | Boot Timer·Executor | boot | 설정값 지연·주기·크론 재정의, 하드코딩 시각은 agent 즉시 실행 | db_per_test | supported(4b) | 하드코딩 `SchedulingConfigurer` 등록·람다 안 등록·디버그 정보 없이 빌드된 클래스 미지원 |
| F8 | 순수 Java Timer·Executor | plain | 설정값 재정의(`-D`·env·overlay), 하드코딩 시각은 agent 즉시 실행 | db_per_test | supported(4b) | MySQL/MariaDB만(비 Boot PostgreSQL 미지원), 람다 안 등록 미지원, 코드에 박힌 외부 URL은 WireMock 포트의 `http`만 |
| F9 | 순수 Java `main` 크론(cron-utils·cron4j 루프, 시각 비교 루프, 1회 실행형 `main`) | plain | 설정값 크론·시각 재정의(`-D`·env·overlay), 하드코딩 크론은 agent 첫 발화 당김, 하드코딩 시각 비교는 agent 시계 이동, 1회 실행형은 프로세스 1회 실행 | db_per_test | supported(4c) | MySQL/MariaDB만, 분 단위 방언(unix 크론·분 단위 시각)은 발화가 다음 분 경계로 밀려 최대 59초 + lead 대기, 시계 이동은 앱 범위 클래스의 시각 읽기만·폴링 간격 < 비교 창일 때만, cron4j 2.2.5·cron-utils 9.2.0/9.2.1만, cron4j `scheduleFile` 미지원, Spring `CronExpression` 자체 루프는 `form_unknown`, 1회 실행형은 생성 전 `--probe-forms` 필수 |

비 Boot 앱(F2) 사전 준비: SUT 빌드(Maven `mvn package`, Gradle, Ant — Eclipse 프로젝트는 bbtg가 컴파일), 의존 jar 복사를 위한 Maven 저장소 접근, `prepare-test-env --resolve-classpath`, 생성 전 `run-batch-job --probe-forms`. 형태를 더하는 절차는 [`docs/batch-forms.md`](docs/batch-forms.md).

F9 사전 준비: `mvn package` 뒤 `prepare-test-env --resolve-classpath`(cron 라이브러리 버전이 `runtime.json` `cron_libs`에 기록됨), batch-map은 선택자 `inspect-batch --cron-main <main FQN>#<작업 메서드>@<k>`(k = 같은 `main` 안 등록 순서, 0부터)로 만든다. 상주형(cron-utils·cron4j·시각 비교 루프)은 `run-scheduled-job`으로, 1회 실행형은 `run-batch-job --probe-forms` 뒤 `run-batch-job`으로 실행한다. 하드코딩 크론·시계 이동·동거 크론 무력화가 있으면 `run-scheduled-job --build-agent`. 시계 이동의 lead는 `--fire-lead`(기본 30초)가 기준값이다.

F3·F5·F7·F8 사전 준비: `mvn package` 뒤 `prepare-test-env`, 하드코딩 시각 작업이나 agent로 무력화할 동거 작업이 있으면 `run-scheduled-job --build-agent`. 비 Boot 상주 앱은 준비 신호(사용자 로그 마커, agent 등록 로그, 리스닝 포트, Quartz 트리거 행, 기동 로그 리터럴 순)로 기동 완료를 판정합니다. 신호를 찾지 못한 진입점은 `readiness_unknown:` 사유로 생성하지 않으며, `inspect-batch --readiness-marker <진입점>=<로그 문자열>`로 마커를 지정하면 생성합니다(`--readiness-timeout`·`--fire-lead`로 준비 시한과 발화 여유도 지정).

> **agent 경로는 그레이박스입니다.** 하드코딩 시각의 Timer·Executor·`TaskScheduler`·Quartz RAM 작업은 bbtg Java agent(`-javaagent`)를 SUT JVM에 연결해 첫 실행을 앞당기고, 동거 작업은 등록을 무시하게(suppress) 하거나 Quartz Job을 일시 정지합니다. agent는 SUT 소스·빌드 파일·설정 파일을 바꾸지 않지만 SUT JVM 안에서 등록 호출을 가로채므로, agent를 붙인 실행의 결과는 순수한 블랙박스 결과가 아닙니다. 설정값 재정의와 Quartz JDBC nudge 경로에는 agent를 붙이지 않습니다(동거 작업 무력화에 agent가 필요한 진입점은 예외 — Boot `@Scheduled` 주입 경로 포함). F9에서는 agent가 cron4j `Scheduler`·cron-utils `ExecutionTime` 호출도 가로챕니다: 대상 크론의 첫 발화를 당기거나(`cron4j_fire`·`cronutils_fire`) 같은 `main`의 동거 크론 등록을 무시합니다(`cron4j_suppress`·`cronutils_suppress`). 시각을 직접 비교하는 루프는 앱 범위(`clock.scope`) 클래스 안의 `System.currentTimeMillis()`·`Instant.now()`·`LocalTime.now()` 등 시각 읽기를 오프셋을 더한 값으로 바꿔(시계 이동) 비교 시각에 닿게 합니다. 이동은 SUT 프로세스 안에만 있고 컨테이너 종료로 원복되며, 앱이 기록하는 시각 컬럼도 이동된 값입니다.

> **알려진 제약 (비밀값 전달):** 배치·스케줄·리스너·DB 잡 실행기(`run-batch-job`·`run-scheduled-job`·`run-listener-tests`·`run-dbjob-tests`)는 테스트 DB 비밀번호를 argv가 아니라 환경 변수(`BBTG_DB_PASSWORD`·`BBTG_DB_ADMIN_PASSWORD`·`MYSQL_PWD`)로 넘깁니다. 4c 이전에 생성한 지원 클래스(`TestSchema` 등)는 env 폴백이 없어 실행기가 exit 3으로 거부하므로 다시 생성하십시오. 1차 HTTP API 파이프라인(`run-tests`)은 아직 `-Dtest.db.password`를 Maven/Gradle argv로 넘깁니다(생성된 HTTP 테스트가 `System.getProperty`로 읽음). 이 경로의 env 이행은 템플릿 폴백과 사전 검사를 함께 바꾸는 별도 작업으로 남아 있습니다.

## 지원 빌드·버전

배치·스케줄·리스너·DB 저장 잡 파이프라인(`inspect-batch`·`prepare-test-env`·`run-*`·`generate-*-tests`)이 다루는 빌드 도구·런타임·Java 수준의 조합입니다. 상태 칸의 뜻은 다음과 같습니다.

- `지원`: 그 조합을 실제로 돌리는 E2E가 있습니다(근거 칸에 케이스와 fixture).
- `지원(미검증)`: 판정·패키징·실행 코드 경로는 있지만 그 조합을 돌리는 E2E가 없습니다.
- `미지원(<이유>)`: 설계상 막힌 조합입니다. 판정 단계에서 사유를 붙여 생성하지 않습니다.

런타임 칸은 판정되는 런타임 어댑터입니다(Boot 2 = Spring Boot 2.7·Batch 4.3, Boot 3 = Spring Boot 3.x·Batch 5.x, Spring 5 = Boot 없는 Spring 5.3, Spring 6 = Boot 없는 Spring 6.x, plain Java = Spring 없는 순수 Java). Boot 3·Spring 6은 Java 17 이상에서만 돌기 때문에 Java 8·11 행이 없습니다. 1차 HTTP API 파이프라인(`generate-tests`·`run-tests`)의 범위는 이 표와 별개이며 Maven·Gradle 단일 모듈, `src/main/java`만 다룹니다.

| 빌드 | 런타임 | Java | 상태 | 근거·비고 |
|---|---|---|---|---|
| Maven | Boot 2 | 8 | 지원 | E2E-V1(`springboot2-batch`, batch E2E 전체), E2E-V8(`springboot2-scheduled`, scheduled E2E 전체) |
| Maven | Boot 2 | 11 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | Boot 2 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | Boot 2 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | Boot 3 | 17 | 지원 | batch·scheduled·listener·dbjob E2E(`springboot-*`) |
| Maven | Boot 3 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | Spring 5 | 8 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | Spring 5 | 11 | 지원 | E2E-V2(`spring5-batch-plain`·`spring5-quartz-plain`), E2E-V4(`multimodule` batch-app) |
| Maven | Spring 5 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | Spring 5 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | Spring 6 | 17 | 지원 | forms E2E-F2·F3(`spring-batch-plain`·`spring-quartz-plain`) |
| Maven | Spring 6 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | plain Java | 8 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Maven | plain Java | 11 | 지원 | E2E-V4(`multimodule` cron-app) |
| Maven | plain Java | 17 | 지원 | forms E2E-F5·F8·F9(`java-quartz`·`java-executor`·`java-cron-main`) |
| Maven | plain Java | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Boot 2 | 8 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Boot 2 | 11 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Boot 2 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Boot 2 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Boot 3 | 17 | 지원(미검증) | `springboot-jpa`는 HTTP 파이프라인 fixture라 배치 경로는 E2E 없음 |
| Gradle | Boot 3 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Spring 5 | 8 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Spring 5 | 11 | 지원 | E2E-V4(`multimodule-gradle` batch-app) |
| Gradle | Spring 5 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Spring 5 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | Spring 6 | 17 | 지원 | E2E-V3(`gradle-batch-plain`) |
| Gradle | Spring 6 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | plain Java | 8 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | plain Java | 11 | 지원 | E2E-V4(`multimodule-gradle` cron-app) |
| Gradle | plain Java | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Gradle | plain Java | 21 | 지원 | E2E-V3(`gradle-java-executor`, `eclipse-temurin:21-jre`) |
| Ant | Boot 2 | 8 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Ant | Boot 2 | 11 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Ant | Boot 2 | 17 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Ant | Boot 2 | 21 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Ant | Boot 3 | 17 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Ant | Boot 3 | 21 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Ant | Spring 5 | 8 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | Spring 5 | 11 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | Spring 5 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | Spring 5 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | Spring 6 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | Spring 6 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | plain Java | 8 | 지원 | E2E-V5(`legacy-ant`). 호스트에 `ant` 또는 `ANT_HOME` 필요 |
| Ant | plain Java | 11 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | plain Java | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Ant | plain Java | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | Boot 2 | 8 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Eclipse | Boot 2 | 11 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Eclipse | Boot 2 | 17 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Eclipse | Boot 2 | 21 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Eclipse | Boot 3 | 17 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Eclipse | Boot 3 | 21 | 미지원(Boot fat jar는 Maven·Gradle 플러그인으로만) | Boot fat jar는 Maven·Gradle 플러그인으로만 만든다 |
| Eclipse | Spring 5 | 8 | 지원 | E2E-V6(`legacy-eclipse`, MS949 소스 포함) |
| Eclipse | Spring 5 | 11 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | Spring 5 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | Spring 5 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | Spring 6 | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | Spring 6 | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | plain Java | 8 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | plain Java | 11 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | plain Java | 17 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |
| Eclipse | plain Java | 21 | 지원(미검증) | 코드 경로는 있으나 이 조합을 돌리는 E2E가 없음 |

### 한계 / 알려진 제약 (빌드·버전)

- **빌드 판정 순서:** `--build` → Gradle → Maven → Ant → Eclipse. `pom.xml`과 `build.gradle`이 함께 있으면 Gradle을 쓰고 경고 `build_ambiguous`를 남깁니다. 빌드 파일이 없으면 `build_unsupported: no build file`입니다.
- **Ant:** 호스트에 Apache Ant 1.10 이상이 있어야 합니다(`ant`가 PATH에 있거나 `ANT_HOME` 지정). bbtg는 Ant를 내려받지 않으며, 없으면 `build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)`입니다. 빌드 파일 위치는 `--ant-file`, 대상은 `--ant-target`, 속성은 `--ant-property K=V`로 지정합니다(`--ant-property` 값은 argv에 보이므로 비밀값을 넣지 마십시오). agent 경로(하드코딩 시각·cron 발화)는 `<javac debug="true">`로 줄 번호를 남긴 빌드에서만 생성합니다.
- **Eclipse:** `.classpath`의 워크스페이스·변수·사용자 라이브러리 항목은 매핑 플래그 3종으로 연결합니다: `--eclipse-workspace <dir>`, `--eclipse-var NAME=<dir>`, `--eclipse-userlib <name>=<dir>`. 매핑이 없으면 해당 `build_unsupported:` 사유로 멈춥니다. bbtg는 `<module>/.bbtg/build/classes`로 컴파일하고 IDE 출력 디렉터리(`bin/`)에는 쓰지 않습니다. 소스 인코딩은 `.settings/org.eclipse.core.resources.prefs`에서 가장 구체적인 키(파일 → 폴더 → 소스 루트 → 프로젝트)를 따릅니다.
- **Ant·Eclipse 테스트 실행:** 생성 테스트는 `bbtg-test/java`에 둡니다. bbtg가 `javac --release <N>`으로 컴파일하고 JUnit Platform Console Standalone 1.10.2로 실행합니다. 테스트 라이브러리는 호스트 `mvn`으로 `~/.cache/bbtg/test-lib/`에 받으며, `mvn`이 없으면 `--test-lib-dir <dir>`로 미리 준비한 jar 디렉터리를 지정합니다. 이 컴파일·실행에는 JDK 17 이상(도구 JDK, `--tool-java-home` 또는 `BBTG_TOOL_JAVA_HOME`)이 필요합니다. SUT 빌드에 다른 JDK(예: JDK 8)를 쓰려면 `--build-java-home` 또는 `BBTG_BUILD_JAVA_HOME`을 지정합니다. 이 값은 Ant 대상 실행(패키징)에만 쓰입니다. Eclipse 컴파일, 테스트 컴파일, Console 실행에는 쓰이지 않고 도구 JDK가 `--release <N>`으로 처리합니다(Maven·Gradle은 패키징과 테스트 단계 모두 빌드 JDK).
- **Ant·Eclipse 테스트 선택:** bbtg는 기본으로 테스트 클래스 단위(`--select-class`)로 실행합니다. `--test-classes Class#method`는 Console의 `--select-method`로 바뀌는데, 매개변수가 있는 테스트 메서드(`@ParameterizedTest` 등)는 `Class#method(java.lang.String)`처럼 매개변수 타입까지 적어야 선택됩니다.
- **Boot + Ant·Eclipse:** `build_unsupported: boot app requires maven or gradle (ant|eclipse)`로 판정 단계에서 막습니다.
- **Boot·Spring 버전:** Boot 메이저를 판정하지 못하면 Boot 3으로 가정하고 경고 `boot_version_unknown`을 남깁니다. Boot 2 앱이면 `--boot-major 2`를 지정하십시오. Spring 버전 선언이 없는 Boot 앱은 Boot 부모 버전으로 Spring 메이저를 정합니다(Boot 3 → Spring 6, Boot 2 → Spring 5). Boot 없는 앱의 Spring 버전을 판정하지 못하면 `runtime_unknown: spring version`입니다. Boot 2 앱은 listener 실행에서 경고 `unverified_runtime: boot2`를 남기고, dbjob 실행은 막습니다.
- **Java 수준:** 모듈의 Java 수준을 판정하지 못하면 `java_level_unknown:`입니다(`--java-release N`으로 지정). 8 미만·21 초과는 `java_level_unsupported:`입니다. SUT 컨테이너 이미지는 `eclipse-temurin:<8|11|17|21>-jre`입니다.
- **Gradle:** Gradle 9.5.1에서 검증했습니다. `settings.gradle`의 include와 `sourceSets`는 리터럴만 읽습니다(동적 include는 경고 `gradle_settings_dynamic`, 동적 `sourceSets`는 `build_unsupported: gradle sourceSets dynamic`). 비 Boot classpath는 bbtg init script가 `build/bbtg-lib`로 복사하며 SUT 빌드 파일은 고치지 않습니다.
- **멀티 모듈:** 배치 엔트리가 있는 모듈이 둘 이상이면 `prepare-test-env --module <path>`로 하나를 고릅니다(없으면 후보 목록을 출력하고 exit 2).
- **JaCoCo와 Java 21:** Java 21 클래스를 계측하려면 `~/.m2`에 JaCoCo 0.8.11 이상이 있어야 합니다. 없으면 실행기가 사전 검사에서 멈추며, `--no-coverage`로 커버리지 없이 실행할 수 있습니다.
- **Java 8 시계 이동:** Java 8 JVM에서 agent의 cron 발화 경로(`legacy-ant`의 cron4j)는 E2E-V5로 검증했지만, 시각 비교 루프의 시계 이동 경로는 Java 8 E2E가 없습니다(Java 17에서만 검증).
- **지원 클래스:** 4d 지원 클래스는 Java 8 문법이며 2행에 `// bbtg-support-version: 4d` 표식이 있습니다. 표식이 없는 옛 복사본은 실행기가 exit 3으로 거부하므로 테스트를 다시 생성하십시오. 생성 테스트 문법은 [`docs/java-level-compat.md`](docs/java-level-compat.md)를 따릅니다.
- 빌드 도구나 버전을 더하는 절차는 [`docs/batch-forms.md`](docs/batch-forms.md) §14에 있습니다.

---

## 배치(Spring Batch) 테스트

Spring 공식 방식인 인프로세스 `JobLauncherTestUtils` 테스트는 Job 클래스를 테스트 JVM 안에서 직접 구동합니다. BBTG 의 배치 테스트는 그와 다른 층입니다 — 배포물(fat jar)을 Docker 컨테이너로 바깥에서 실제 실행하고, 종료 코드·DB 상태·Spring Batch 메타테이블·외부 연동(WireMock)만 관측합니다. 두 방식은 대체 관계가 아니라 보완 관계입니다.

- **실행 모델**: 실행 1회 = 컨테이너 1개. 테스트 JVM(JUnit)이 `BatchLauncher` 로 컨테이너를 띄우고 종료 코드·메타테이블(`BatchMeta`)을 단언합니다.
- **병렬 격리**: `inspect-batch` 가 판정한 `parallel_safety` 에 따라 생성 테스트가 `@ResourceLock` 을 붙입니다. 실행별 `bbtg.tid` JobParameter 와 WireMock URL 프리픽스(`/t/{TID}/...`)로 실행 간 간섭을 막습니다.
- **`--batch-parallelism`**: JUnit 의 `fixed.parallelism` 을 정할 뿐, 동시 컨테이너 수의 상한이 아닙니다(ForkJoinPool 이 막힌 스레드를 보상해 병렬도 2 에서 동시 실행 9건이 관측됨). DB 안전성은 이 숫자가 아니라 `@ResourceLock` 이 보장합니다.
- **커버리지**: 실행별 JaCoCo exec(`batch-<TID>.exec`)를 머지해 `assess-coverage`·`assess-mutation` 에 그대로 연결합니다.
- **측정 결과**(`examples/batch/README.md`): fixture 의 진입점 5개 전부에 대해 E2E 650초, 실행 16회(`max_concurrency` 9), 뮤테이션 85.7%(PASS), 생성 후 실행·커버리지·뮤테이션 총 소요(REQ-053) 279초.

### 한계 / 알려진 제약

- Spring Batch **5.x** 만 실행을 검증했습니다. 6.x 는 탐지만 지원하며 실행은 미검증입니다.
- 이번 릴리스에 없는 것: `--launcher local`(컨테이너 없이 로컬 프로세스 실행), 단발 exec, 메타테이블 purge.
- reader/writer 가 프레임워크 클래스뿐이라 사용자 start 메서드가 없는 Job(fixture 의 `fullScanJob`)에서는 `plan-tests --entry-kind batch` 가 batch-map 만으로 만든 대체 계획(happyPath + 필수 파라미터 누락 케이스)과 그 사실을 적은 note 를 냅니다. 이 계획으로 만드는 케이스도 `generate-batch-tests` SKILL.md 의 생성 규칙 1~8 을 따라야 합니다.
- `inspect-batch` 는 Runner 를 통해서만 접근하는 테이블이나 Step 시작 메서드에서 닿지 않는 mapper 의 테이블을 놓칠 수 있습니다. Runner 와 테이블을 알 수 없는 진입점(`tables: []`, verdict 가 `partitioned` 아님)은 `@ResourceLock("batch:global", mode = READ_WRITE)` 전역 락으로 다른 모든 배치 테스트(`batch:global` READ)와 직렬화되어 이 누락이 완화됩니다. 그 밖에 누락된 테이블은 `@ResourceLock` 을 수동으로 추가하십시오.
- writer 의 파티션 키 판정은 WHERE 절의 **컬럼 이름**으로만 이루어집니다. 파티션 컬럼과 같은 이름의 컬럼을 가진 다른 테이블을 갱신하는 writer 도 "키로 한정됨"으로 보므로, 그런 Job 은 `--parallel-override shared_scan` 으로 보수적으로 내리십시오.
- 발견된 결함 전체 목록은 `examples/batch/README.md` 의 "파이프라인 실행 중 발견한 사항" 절을 참고하십시오.

설계 문서: [`docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`](docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md) · 요구사항명세: [`docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md)

---

## 스케줄 배치(@Scheduled·Quartz) 테스트

`@Scheduled` 메서드와 Quartz Job 은 외부에서 부르는 진입점이 없고 스케줄러가 시각에 맞춰 호출합니다. BBTG 는 배포물(fat jar)을 Docker 컨테이너로 실제 실행하고, 스케줄을 한 번만 발화시킨 뒤 비즈니스 DB 상태만 관측합니다. 트리거 경로는 둘입니다.

- **주입 경로(기본)**: 대상 앱 컨텍스트에 bbtg 빈 3개(`BbtgOverrideConfig`, BeanDefinitionRegistryPostProcessor `bbtgLastSchedulingConfigurerRegistrar`, `LastSchedulingConfigurer`)를 `run-scheduled-job --build-override` 로 만든 오버라이드 jar 로 넣고, 테스트가 호출기(빈이 아닌 static 헬퍼 `InvokeRunner`·`QuartzTriggerRunner`)를 통해 대상 메서드를 직접 한 번 호출합니다. 하드코딩된 cron 이나 `@Async` 메서드도 다룰 수 있지만, 빈 3개가 SUT 컨텍스트에 들어가므로 순수한 블랙박스가 아니라 **그레이박스**입니다. 오버라이드 빈은 주입 경로를 쓰는 컨테이너(`scheduled-inject`)에만 들어갑니다.
- **프로퍼티 경로**: cron/`fixedDelay` 값이 프로퍼티로 외부화되어 있으면 1회 발화하도록 값만 덮어써 앱을 기동합니다. 앱 코드를 건드리지 않는 참 블랙박스이지만 앱 구성(`initialDelay`, 동거하는 다른 스케줄, `@Async` 실행기)에 따라 동작이 달라지므로 프로퍼티 경로는 best-effort, 주입 경로가 기본입니다.
- **스키마 격리**: 테스트마다 별도 DB 스키마를 만들어(`db_per_test`) 병렬 실행 간 간섭을 없앱니다. 이 격리는 MySQL/MariaDB 에서만 지원하며, PostgreSQL 은 `lock` 모드(`@ResourceLock`)로 직렬화합니다.
- **ShedLock·Quartz**: ShedLock 점유 시 건너뜀(`lockHeld`), Quartz JDBC JobStore 의 트리거 상태(`QuartzMeta`)까지 단언할 수 있습니다.
- **측정 결과**: `examples/scheduled/README.md` 에 샘플 프로젝트 `tests/springboot-scheduled`(Spring Boot 3.2.5, Quartz 2.3.2, ShedLock 5.13, MyBatis, MySQL 8)의 진입점 6개 전부(`scheduled_method` 4, `quartz_job` 2)에 파이프라인을 실행한 고정 산출물과 실행 방법이 있습니다.

### 한계 / 알려진 제약

- 위 그레이박스 범위: 주입 경로(`scheduled-inject`)는 오버라이드 빈 3개가 SUT 컨텍스트에 들어갑니다. 프로퍼티 경로로 검증한 결과는 주입 경로 결과를 대체하지 못합니다.
- 테스트별 스키마 격리는 MySQL/MariaDB 만 지원합니다. PostgreSQL 은 `lock` 모드로 직렬화되어 병렬 이득이 없습니다.
- 1회 발화 확인에는 allowance(발화 대기 허용 시간)가 필요하며 환경(CPU·Docker 속도)에 따라 달라집니다. 느린 환경에서는 권장값보다 늘려야 할 수 있습니다.
- `--batch-parallelism` 은 JUnit `fixed.parallelism` 일 뿐 동시 컨테이너 수의 상한이 아닙니다(배치와 동일). 격리는 스키마(또는 `@ResourceLock`)가 보장합니다.
- 비어 있지 않거나 모호한 `@Async` 실행기를 쓰는 대상은 프로퍼티 경로로 완료를 단정할 수 없습니다. 전체 목록은 설계 문서의 한계 절과 `examples/scheduled/README.md` 를 참고하십시오.

설계 문서: [`docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md`](docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md) · 요구사항명세: [`docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md)

---

## 메시지 리스너(Kafka·RabbitMQ) 테스트

`@KafkaListener`·`@RabbitListener` 는 브로커 메시지가 도착해야 호출됩니다. BBTG 는 배포물(fat jar)을 Docker 컨테이너로 실제 실행하고, 테스트가 실제 Kafka/RabbitMQ 에 메시지를 발행(`KafkaProbe.send`/`RabbitProbe.publish`)한 뒤 처리 완료 장벽(Kafka 는 커밋 오프셋, RabbitMQ 는 큐 소진)을 기다려 DB 상태, DLT/DLQ 도착, 회신 메시지만 관측합니다. 같은 목적지를 여러 테스트가 공유하므로 격리 모드가 중요합니다. 모드는 `inspect-batch` 가 리스너별로 판정합니다.

| 격리 모드 | 조건 | 실행 모델 |
|---|---|---|
| `shared_correlated` (기본) | 메시지 페이로드에 상관 필드(주문 ID 등)가 있어 테스트별 tid 를 심을 수 있음 | run 당 공유 SUT 1개(`listener` 서비스, 원래 entrypoint)를 run 스키마로 띄우고 모든 테스트가 공유. 병렬 실행 가능. 참 블랙박스 |
| `isolated_instance` (폴백) | 상관 필드가 없고 목적지가 외부화돼 있으며 기동 프로브가 `isolation_ok=true` | 테스트마다 `listener-isolated` 인스턴스를 띄우고 목적지·group 을 `<원래>.<tid>` 로 바꿔 격리. 테스트별 DB 스키마 사용(MySQL/MariaDB). 그레이박스 |
| `serialized` (최후) | 상관 필드 없음 + 경쟁 소비자 없음 + 폴백 조건 불충족 | 공유 SUT 에서 `@ResourceLock` 으로 같은 목적지 테스트를 직렬화하고 기준선 차분으로 단언 |

- 바인딩 기반 Rabbit 리스너(`@QueueBinding`)는 `isolated_instance` 후보가 아니며, 상관 필드가 없으면 `serialized` 입니다. 경쟁 소비자가 있는 리스너는 `isolated_instance` 를 쓸 수 있을 때만 그 모드로 생성하고, 쓸 수 없으면 생성하지 않습니다.

- **격리 모드 선택(사용자 결정):** `correlation.mode == uncertain` 이면 batch-map 에 `serialized` 와 `isolation.pending_choice=true` 가 기록되고, `generate-listener-tests` 가 `shared_correlated`/`isolated_instance`/`serialized` 3택을 사용자에게 묻습니다. 답이 없으면 보수적으로 `serialized` 로 진행합니다. 직접 지정하려면 `inspect-batch --list --listener <진입점> --listener-isolation <모드>` 로 batch-map 을 다시 만드십시오(`--listener` 와 함께만 쓸 수 있습니다).

> **그레이박스 한계.** 기본 경로(`shared_correlated`·`serialized`)는 대상 앱 컨텍스트에 아무것도 넣지 않는 참 블랙박스입니다. 폴백 인스턴스(`isolated_instance`)에만 `run-listener-tests --build-override` 로 만든 오버라이드 jar 의 `ListenerIsolationConfig` 가 들어가며, 폴백 인스턴스의 SUT 컨텍스트에는 bbtg 빈이 모두 4개 들어갑니다(스케줄 주입 경로와 같은 `BbtgOverrideConfig`·`bbtgLastSchedulingConfigurerRegistrar`·`LastSchedulingConfigurer` 3개 + `ListenerIsolationConfig`). `ListenerIsolationConfig` 는 비대상 리스너 컨테이너의 기동을 막고, 대상 group 을 고유하게 만들고, 준비 신호를 출력합니다. 따라서 폴백 경로로 검증한 결과는 순수한 블랙박스 결과가 아닙니다. 오버라이드 소스의 Kafka·Rabbit 클래스는 리플렉션으로만 참조하므로 대상 앱의 의존성에 영향을 주지 않습니다.

- **RabbitMQ 완료 장벽**: `--rabbit-url` 이 compose `rabbitmq` 서비스(localhost + 게시 AMQP 포트)이면 `rabbitmqctl list_queues` 로 ready·unacked 를 실시간으로 읽습니다(표본당 약 0.6초). 그 밖의 브로커(외부 브로커, IDE 단독 실행)는 management 통계 휴리스틱으로 돌아가며 실행기가 경고를 냅니다. management 의 unacked 통계는 수 초 늦게 갱신되므로 처리 시간이 긴 리스너에서는 오판할 수 있습니다.
- **JMS/SQS**: `inspect-batch --list` 가 정적 탐지와 케이스 제안까지만 하며 테스트 코드는 생성하지 않습니다(런타임 미검증).
- **테스트 의존**: `kafka-clients`/`amqp-client` 는 대상 프로젝트의 test classpath 에 있어야 하며 생성기가 빌드 파일을 자동 수정하지 않습니다.
- **측정 결과**: `examples/listener/README.md` 에 샘플 프로젝트 `tests/springboot-listener`(Spring Boot 3.2.5, spring-kafka, spring-boot-starter-amqp, MyBatis, MySQL 8)에 파이프라인을 실행한 고정 산출물과 E2E 실측(전체 2080초, 공유 SUT 준비 약 5초, Rabbit 장벽 대기 최대 1.4초, 뮤테이션 6/6 killed)이 있습니다.

### 한계 / 알려진 제약

- 지원하지 않는 것: `topicPattern`/`topicPartitions`, 배치 리스너, Kafka Streams, Spring Cloud Stream 함수형, Reactor Kafka, 기본 exchange 로 나가는 Rabbit 출력의 관측.
- `completion.mode = poll_only`(`@Async`·비동기 ack·auto-commit 등) 진입점에서는 부정 단언(처리되지 않았음) 케이스를 생성하지 않습니다. `@RetryableTopic` 경로는 DLT/DB 폴링으로 종단 상태를 관측합니다.
- 경쟁 소비자(같은 큐/group 을 읽는 다른 리스너)가 있고 폴백 인스턴스도 쓸 수 없으면 테스트를 생성하지 않습니다.
- 테스트별 스키마 격리는 MySQL/MariaDB 만 지원합니다. PostgreSQL 에서는 run 스키마를 만들지 않으며 `isolated_instance` 를 쓸 수 없습니다.
- 메시지 순서, 브로커 장애, exactly-once 원자성은 검증하지 않습니다. 전체 목록은 `skills/generate-listener-tests/SKILL.md` 의 한계 절과 설계 문서를 참고하십시오.

> **변경 사항 (1.4.0):** Kafka/RabbitMQ 리스너 블랙박스 신규 지원(`generate-listener-tests`·`run-listener-tests`). `inspect-batch --list` 의 stdout 은 진입점마다 한 줄짜리 JSON 행입니다(1·2차 진입점 행 포함). 이전의 여러 줄 형식을 줄 단위로 파싱하던 스크립트가 있다면 출력 전체를 JSON 으로 읽도록 바꾸십시오.

설계 문서: [`docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md`](docs/superpowers/specs/2026-10-18-listener-blackbox-support-design.md) · 요구사항명세: [`docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-18-listener-blackbox-support-requirements.md)

## DB 저장 잡(JobRunr·db-scheduler) 테스트

JobRunr·db-scheduler 는 다음 실행 시각과 완료 상태를 DB 테이블의 행으로 관리하고, 여러 노드가 그 행을 폴링해 잡을 가져갑니다. BBTG 는 배포물(fat jar)을 Docker 컨테이너로 실제 실행하고, 테스트가 스케줄러 테이블의 행을 고정 과거 시각으로 **당기거나**(nudge) one-time 행을 **넣어서**(insert) 잡을 트리거합니다. 이어서 행의 완료 신호(JobRunr `state`, db-scheduler `last_success`/`last_failure`/행 삭제)를 트리거 직전 기준선과 비교해 기다린 뒤, 업무 DB 상태와 WireMock 요청만 단언합니다. 대상이 아닌 recurring 잡은 실행 시각을 먼 미래로 밀어 두고(주차, parking), 정적·런타임 동거 가드가 겹치는 잡을 막습니다.

**지원 라이브러리·버전.** 버전마다 다른 테이블 이름·컬럼·상태 값·설정 키·스케줄 문법은 버전 어댑터에만 있습니다. 판정기·지시서·실행기는 어댑터의 능력값(`capabilities`)으로만 분기합니다.

| 라이브러리 | 어댑터 id | 진입점 | 지원 범위 | 실측 버전 |
|---|---|---|---|---|
| JobRunr (`jobrunr-spring-boot-3-starter`) | `jobrunr_v9` | `@Recurring`, `scheduleRecurrently` | 9.x (`>= 9.0, < 10.0`) | 9.0.1 |
| db-scheduler (`db-scheduler-spring-boot-starter`) | `dbscheduler_v16` | `RecurringTask`, `OneTimeTask` | 16.x (`>= 16.0, < 17.0`) | 16.12.0 |

범위 밖 버전과 Boot 4 starter 는 정적 탐지만 하고 `unsupported_version:` 으로 보고합니다. `inspect-batch --dbjob <lib>:<id> --adapter <lib>=<어댑터 id>` 로 어댑터를 강제할 수 있지만, 런타임 지원은 `--probe-startup` 실측을 통과해야 합니다. 새 버전은 어댑터 파일과 계약 selftest 케이스를 추가해 지원합니다 — `docs/dbjob-adapters.md` 의 "어댑터 추가 가이드" 를 참고하십시오. 런타임 기준 조합은 Spring Boot 3 + MySQL 8 이고, MariaDB 는 SQL 구문 selftest 까지, PostgreSQL 은 run 스키마·테스트별 스키마 없이 공유 SUT 로만 지원합니다.

**격리 모드.** `inspect-batch --dbjob` 이 진입점별로 판정합니다.

| 모드 | 조건 | 동작 |
|---|---|---|
| `shared_correlated` | one-time 태스크이고 데이터 필드나 인스턴스 id 로 테스트별 tid 를 심을 수 있음 | run 당 공유 SUT 1개(`dbjob` 서비스, 원래 entrypoint)를 run 스키마 `<base>_T<runId>dbj` 로 띄우고 모든 테스트가 공유. 병렬 실행 가능. 참 블랙박스 |
| `isolated_instance` | recurring 잡이거나 상관이 없는 one-time 이고 테스트별 스키마를 쓸 수 있음(MySQL/MariaDB) | 테스트마다 스키마와 SUT 컨테이너를 따로 띄움. DB 경로는 원래 entrypoint(참 블랙박스), 주입 폴백만 `dbjob-isolated`(그레이박스) |
| `serialized` | 테스트별 스키마를 쓸 수 없거나 상관을 판정할 수 없음 | 공유 SUT 에서 락(`dbjob:<lib>:<name>`)으로 직렬 실행하고 기준선 차분으로 단언 |

- JobRunr recurring 은 같은 SUT 안에서 두 번 트리거할 수 없으므로(마스터가 실행 이력을 메모리에 기억) `isolated_instance` 만 쓰고, 테스트별 스키마를 쓸 수 없으면 생성하지 않습니다.
- 상관을 판정할 수 없으면(`correlation.mode == uncertain`) batch-map 에 `serialized` 와 `isolation.pending_choice=true` 가 기록되고, `generate-dbjob-tests` 가 사용자에게 모드를 묻습니다. 직접 지정하려면 `inspect-batch --dbjob <lib>:<id> --dbjob-isolation <모드>` 로 다시 판정하십시오.
- one-time 데이터가 SUT 고유 클래스의 Java 직렬화(`java_custom`)여서 테스트가 행을 만들 수 없으면 주입 폴백(`trigger.path = inject`)을 씁니다. 주입이 불가능하면 생성하지 않습니다.

> **그레이박스 한계.** DB 경로(행 당기기·넣기)는 대상 앱 컨텍스트에 아무것도 넣지 않는 참 블랙박스입니다. 주입 폴백 테스트에만 `run-dbjob-tests --build-override` 로 만든 오버라이드 jar 가 들어가며, 그 SUT 컨텍스트에는 bbtg 빈 4개(스케줄 주입 경로와 같은 `bbtgOverrideConfig`·`bbtgLastSchedulingConfigurerRegistrar`·`bbtgLastSchedulingConfigurer` 3개 + `dbJobInvokeRunner`)가 들어갑니다. `DbJobInvokeRunner` 는 대상 태스크를 직접 실행하므로, 주입 경로로 검증한 결과는 순수한 블랙박스 결과가 아닙니다. db-scheduler·Jackson 클래스는 리플렉션으로만 참조하므로 대상 앱의 의존성에 영향을 주지 않습니다.

- **잡 완료 대기 헬퍼:** 코드에서 `enqueue`/`schedule` 하는 JobRunr 잡은 진입점이 아닙니다. 그 호출자(HTTP 등)의 테스트가 잡이 끝날 때까지 기다리도록 `DbJobEnv.awaitJobsDone` 헬퍼를 제공합니다(`generate-tests/SKILL.md` 참고).
- **측정 결과**: `examples/dbjob/README.md` 에 샘플 프로젝트 `tests/springboot-dbjob`(Spring Boot 3.5.16, JobRunr 9.0.1, db-scheduler 16.12.0, MyBatis, MySQL 8)에 파이프라인을 실행한 고정 산출물이 있습니다.

### 한계 / 알려진 제약

- 런타임 검증 조합은 Boot 3 + JobRunr 9.x + db-scheduler 16.x + MySQL 8 입니다. 다른 버전은 어댑터가 추가되기 전에는 정적 탐지만 합니다.
- JobRunr 비-SQL 스토리지(MongoDB 등), JobRunr Pro 기능, db-scheduler `RecurringTaskWithPersistentSchedule` 은 진입점으로 다루지 않습니다(`unsupported` 로 보고).
- `json` 인코딩은 직렬화기의 `ObjectMapper` 사용자 설정(명명 전략, 타입 정보)을 해석하지 않습니다. `java_builtin` 은 JDK 타입만 지원합니다.
- 주차할 수 없는 동거 잡은 막지 못합니다. 대상 테이블과 겹치면 공유 상관 모드를 쓰지 않습니다. 테스트 시각이 우연히 하드코딩된 발화 시각과 겹치면 런타임 가드가 즉시 실패시키므로 다른 시각에 재실행합니다.
- 멀티 노드 경쟁, heartbeat 회수, 우선순위 순서는 검증하지 않습니다. 전체 목록은 `skills/generate-dbjob-tests/SKILL.md` 의 한계 절과 설계 문서를 참고하십시오.

> **변경 사항 (1.9.0):** 배치 실행 형태 확장 4d — 배치 파이프라인이 Gradle·Ant·Eclipse(빌드 도구 없음) 프로젝트, Java 8·11·21, Spring Boot 2.7·Batch 4.3·Spring 5.3, Maven·Gradle 멀티 모듈과 비표준 소스 루트(`src/java` 등)를 지원합니다. 빌드 어댑터(`common_lib/build_adapters/`), `--module`·`--build`·`--java-release`·`--boot-major`·`--build-java-home`·`--tool-java-home`·Ant·Eclipse 매핑 플래그, 공용 도구의 `--layout` 추가. 지원 클래스가 Java 8 문법으로 바뀌어(표식 `bbtg-support-version: 4d`) 이전에 생성한 지원 클래스는 다시 생성해야 합니다. 범위는 [지원 빌드·버전](#지원-빌드버전) 표. 스킬 수는 그대로 29개.

> **변경 사항 (1.8.0):** 배치 실행 형태 확장 4c — 순수 Java `main` 크론(F9: cron-utils·cron4j 루프, 시각을 직접 비교하는 루프, 1회 실행형 `main`) 지원. 선택자 `inspect-batch --cron-main`, agent의 cron 액션(`cron4j_fire`·`cron4j_suppress`·`cronutils_fire`·`cronutils_suppress`)과 시계 이동, 1회 실행형 `BatchLauncher.launchPlainMain`(테스트별 스키마), 실행기의 DB 비밀번호 env 전달 추가. 4c 이전에 생성한 지원 클래스는 다시 생성해야 합니다. 스킬 수는 그대로 29개.

> **변경 사항 (1.7.0):** 배치 실행 형태 확장 4b — Boot 없는 Spring Quartz(F3), 순수 Java Quartz(F5), Boot Timer·Executor(F7), 순수 Java Timer·Executor(F8) 지원. 하드코딩 시각 작업을 즉시 실행하고 동거 작업을 무력화하는 bbtg Java agent(`run-scheduled-job --build-agent`), 비 Boot 상주 앱 준비 판정(`inspect-batch --readiness-marker`·`--readiness-timeout`·`--fire-lead`), 비 Boot Quartz JDBC nudge 추가. 스킬 수는 그대로 29개.

> **변경 사항 (1.6.0):** 배치 실행 형태 확장 4a — 모든 진입점에 `runtime`·`form`·`lifecycle` 기록, Boot 없는 Spring Batch(F2: `--probe-forms`·샌드박스 네트워크·`-D`/overlay 주입), 시작 시 무한루프(F6a: `--resident`, 관측 후 정지). 스킬 수는 그대로 29개.

> **변경 사항 (1.5.0):** JobRunr·db-scheduler DB 저장 잡 블랙박스 신규 지원(`generate-dbjob-tests`·`run-dbjob-tests`, 진입점 kind `db_job`, 버전 어댑터 `jobrunr_v9`·`dbscheduler_v16`). `run-listener-tests` 의 공유 SUT 수명주기를 `common_lib/shared_sut.py` 로 옮겼습니다(리스너 실행기의 외부 동작은 같습니다).

설계 문서: [`docs/superpowers/specs/2026-10-19-dbjob-blackbox-support-design.md`](docs/superpowers/specs/2026-10-19-dbjob-blackbox-support-design.md) · 요구사항명세: [`docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md`](docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md) · 어댑터 개발 문서: [`docs/dbjob-adapters.md`](docs/dbjob-adapters.md)

---

## 스킬 검증 테스트

`tests/` 폴더에 bbtg 스킬의 자동 검증 테스트가 포함되어 있습니다. 26개 fixture 프로젝트(아래 표, `tests/variants/*` 10종 포함)에 대해 스킬을 검증하고, check-test-code는 별도 fixture로 검증합니다.

```bash
# 전체 테스트 실행
python3 tests/run_tests.py

# 특정 fixture만 실행
python3 tests/run_tests.py --fixture springboot-mybatis

# 특정 스킬만 실행
python3 tests/run_tests.py --skill inspect-stack
```

> **tree-sitter는 선택이 아니라 필수입니다.** `tests/run_tests.py`를 비롯한 정적 분석 스킬은
> tree-sitter 기반이므로, `requirements`가 설치된 인터프리터로 실행해야 합니다.
> 미설치 인터프리터에서는 정규식 폴백으로 동작해 `run_tests.py` 일부가 실패하고,
> `assess-mutation`은 생성 가능한 뮤테이션 연산자가 15종 → 5종으로 줄어
> **게이트가 UNDETERMINED로 퇴화**합니다 (`skills/assess-mutation/SKILL.md` 참조).

예제 산출물(`examples/`)의 로컬 절대경로 위생은 `python3 tools/sanitize_examples.py --check` 로
검사합니다 — 잔존(홈/스크래치 절대경로, classpath 덤프)이 있으면 exit 1 이므로 CI 게이트로 쓸 수
있고, `--check` 없이 실행하면 잔존을 `${HOME}`/`${WORK_DIR}`/`<classpath elided>` 로 치환합니다(멱등).

### 스킬 셀프테스트 (fixture 독립)

픽스처 통합 검증과 별개로, 셀프테스트 21스위트(assess-coverage, assess-mutation, check-test-code, common_lib, dependency-map, derive-test-data, find-external-calls, inspect-batch, mutate-red-params, plan-tests, prepare-test-env, run-batch-job, run-scheduled-job, generate-scheduled-tests, run-listener-tests, generate-listener-tests, run-dbjob-tests, generate-dbjob-tests, scan-test-assets, server-coverage, troubleshoot-failures)의 회귀는 `skills/<name>/selftest.py`가 고정합니다.
대부분은 외부 의존성(tree-sitter, Docker, DB) 없이 어디서나 바로 실행됩니다.

inspect-stack·inspect-auth 는 위 픽스처 테스트로만 검증되며, `triage-ci-failures` 와 부하 테스트 3종(k6/locust/jmeter)은 이 저장소 안에 자동 회귀 테스트가 없습니다.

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

`tests/run_selftests.py` 러너는 assess-mutation 의 Docker 케이스를 **기본 제외**합니다
(자원 경합 환경에서 이미지 빌드가 한도를 넘겨 오탐 실패·컨테이너 누수를 낸 실측 사례).
포함하려면 `--with-docker`(한도 600초)를 주거나 위처럼 직접 실행하십시오. 러너가
타임아웃으로 강제 종료한 경우에는 `bbtg-q2-selftest-*` 접두어로 스코프된 잔여 컨테이너를
자동 정리합니다.

### Fixture 프로젝트

| Fixture | 프레임워크 | ORM | 빌드 |
|---------|-----------|-----|------|
| springboot-mybatis | Spring Boot | MyBatis | Maven |
| springboot-jpa | Spring Boot | JPA | Gradle |
| spring-mybatis | Spring Framework | MyBatis | Maven |
| springboot-batch | Spring Boot + Spring Batch | MyBatis | Maven |
| springboot-scheduled | Spring Boot + @Scheduled/Quartz/ShedLock | MyBatis | Maven |
| springboot-listener | Spring Boot + @KafkaListener/@RabbitListener | MyBatis | Maven |
| springboot-dbjob | Spring Boot 3 + JobRunr 9 / db-scheduler 16 | MyBatis | Maven |
| spring-batch-plain | Spring Framework 6.1 + Spring Batch 5.1, 비 Boot F2 | JDBC | Maven |
| springboot-resident | Spring Boot + 시작 시 무한루프 F6a | JDBC | Maven |
| spring-quartz-plain | Spring Framework 6.1 + Quartz 2.3, 비 Boot F3 | JDBC | Maven |
| java-quartz | 순수 Java + Quartz 2.3 F5 | JDBC | Maven |
| springboot-executor | Spring Boot + Timer·Executor·`TaskScheduler` F7 | JDBC | Maven |
| java-executor | 순수 Java Timer·Executor F8 | JDBC | Maven |
| forms-mixed | Spring Boot, F6c·F7·F6a 동거 작업 혼합 | JDBC | Maven |
| java-cron-main | 순수 Java `main` 크론 F9, 하위 앱 7개(cron-utils, cron4j, hand-rolled, hand-rolled-config, one-shot, cron-expression, cron-unsupported) | JDBC | Maven |
| forms-static | 정적 음성 앱 22개 | — | — |
| variants/springboot2-batch | Spring Boot 2.7 + Spring Batch 4.3, Java 8, F1 | MyBatis | Maven |
| variants/springboot2-scheduled | Spring Boot 2.7 + @Scheduled, Java 8, F6b·F6c·F4 | MyBatis | Maven |
| variants/spring5-batch-plain | Spring Framework 5.3 + Spring Batch 4.3, Java 11, 비 Boot F2 | JDBC | Maven |
| variants/spring5-quartz-plain | Spring Framework 5.3 + Quartz 2.3, Java 11, 비 Boot F3 | JDBC | Maven |
| variants/gradle-batch-plain | `spring-batch-plain` 소스 + Gradle, Java 17, F2 | JDBC | Gradle |
| variants/gradle-java-executor | `java-executor` 소스 + Gradle, Java 21, F8 | JDBC | Gradle |
| variants/multimodule | 멀티 모듈(common·batch-app `src/java` F2·cron-app F9), Java 11 | JDBC | Maven |
| variants/multimodule-gradle | `multimodule`과 같은 모듈 구성, `settings.gradle` include, Java 11 | JDBC | Gradle |
| variants/legacy-ant | 순수 Java Timer F8·cron4j F9, `build.xml` + `.classpath`, Java 8 | JDBC | Ant |
| variants/legacy-eclipse | Spring 5.3 + Batch 4.3 비 Boot F2·F9(1회 실행형), `.classpath` + MS949 소스, Java 8 | JDBC | Eclipse(빌드 도구 없음) |
| validate-fixtures | — | — | — |

### 검증 대상 스킬

| 스킬 | 검증 방식 |
|------|----------|
| inspect-stack | JSON 출력에서 framework, build_system, java_version, ORM, RDBMS 검증 |
| dependency-map | Markdown 출력에서 DI 서비스, 테이블, 인터셉터 존재 검증 |
| plan-tests | JSON 출력에서 테스트 케이스 수, 접두사(Happy Path/Invalid Input/Error Path) 검증 |
| find-external-calls | JSON 출력에서 외부 연동 타입/패턴, DI 외부 서비스 검증 |
| inspect-auth | JSON 출력에서 필수 헤더, 인터셉터 수, throw 분기, state checks 검증 |
| prepare-test-env | JSON 출력에서 서버 타입, DB, 빌드 시스템 검증 |
| derive-test-data | JSON 출력에서 테이블/컬럼 추출 검증 (MyBatis/JPA 모드) |
| check-test-code | 올바른 테스트 → PASS, 위반 테스트 → FAIL + 구체적 위반 항목 검증 |

main 으로의 모든 push/PR 에서 [GitHub Actions CI](.github/workflows/ci.yml)가 위 검증을 자동 실행합니다 — Python 3.12/3.13 매트릭스에서 fixture 테스트(241케이스)와 스킬 selftest(21스위트)를, 별도 job 에서 Python 3.9 문법 게이트(py_compile)와 tree-sitter 미설치 정규식 폴백 경로의 selftest 를 돌립니다. 로컬에서도 같은 명령으로 검증할 수 있습니다.

---

## 샘플 산출물

`examples/` 폴더에 bbtg v1.1.0(이 샘플을 생성한 당시 버전. 현재는 1.9.0) 파이프라인을 `tests/springboot-mybatis` 샘플 프로젝트(Spring Boot 3.2.5, MyBatis, MySQL, Maven)에 실제로 실행한 산출물이 있습니다. 대상은 `OrderController` 의 두 엔드포인트 `POST /order/create`(외부 결제 API 연동, 인증 인터셉터)와 `GET /order/detail` 이며, 2026-08-28 에 생성했습니다.

```
examples/
├── README.md                  # 실행한 명령 전체, 테스트·커버리지·뮤테이션 결과, 실행 중 발견한 사항
├── .bbtg/artifacts/           # 스킬 산출물 12종 (test-env, dependency-map, …, coverage, mutation, test-results)
├── docker/                    # Dockerfile, docker-compose.yml, docker-compose.coverage.yml, init-db/, mutation-restart.sh
└── src/test/
    ├── java/com/example/order/blackbox/
    │   ├── OrderCreatePostBlackBoxTest.java     # 45 케이스
    │   └── OrderDetailGetBlackBoxTest.java      # 22 케이스
    └── resources/
        ├── junit-platform.properties            # @Execution(CONCURRENT) 병렬 활성화
        ├── sql/order-create-post-{setup,teardown}.sql, order-detail-get-{setup,teardown}.sql
        └── wiremock/order-create-post-payment-{success,fail,5xx,empty-body,missing-status,delay}.json
```

결과 (`examples/README.md` 에 assess-coverage 출력 원문 수록):

- 테스트 실행: 67건, 실패 0 (`server-coverage` 4회차. 1~3회차 실패 원인과 수정은 `examples/README.md` 참조)
- 커버리지: 의존성 트리의 대상 클래스 전부 PASS (`OrderController` INSTRUCTION 160/160, `OrderService` 78/78 · BRANCH 11/12, `AuthInterceptor` 77/77 · BRANCH 11/12 등). 미커버 항목은 `OUT_OF_SCOPE` / `UNREACHABLE` 로 분류돼 있습니다.
- 뮤테이션 게이트 (`OrderService.createOrder`, 표본 8): 1회차 75.0% FAIL → 블랙박스에서 관측 불가능한 에러코드 리터럴 2건 제외 후 2회차 85.7% PASS

이 실행에서 드러난 스킬·문서 결함(예: `plan-tests` 의 GET 핸들러 오판정, `derive-test-data` 의 DDL 미참조 추정 타입, SKILL.md compose 레시피의 OTEL agent 소실)과 샘플 프로젝트 자체의 결함(에러 코드가 응답에 없음, 결제 실패 시 주문 미롤백 등)은 `examples/README.md` 의 "파이프라인 실행 중 발견한 사항" 에 있습니다. 예제 코드는 그 결함을 실측대로 고정한 상태이므로, 이를 현재 규칙의 근거가 아니라 실행 기록으로 읽어야 합니다.

### 배치 샘플: `examples/batch/`

`examples/batch/` 에는 배치 파이프라인(`generate-batch-tests` → `run-batch-job`)을 `tests/springboot-batch` fixture(Spring Boot 3.2.5, Spring Batch 5.1.1, MyBatis, MySQL 8)의 진입점 5개(`settlementJob`, `fullScanJob`, `strictJob`, `legacyJob`, `PurgeRunner`) 전부에 실행한 고정 산출물이 있습니다 (batch-map, 생성된 테스트·SQL·WireMock 스텁, 실행 기록, 커버리지, 뮤테이션 결과). 실행한 명령과 발견한 결함은 `examples/batch/README.md` 에 있습니다.

### 스케줄 배치 샘플: `examples/scheduled/`

`examples/scheduled/` 에는 스케줄 파이프라인(`generate-scheduled-tests` → `run-scheduled-job`)을 `tests/springboot-scheduled` fixture(Spring Boot 3.2.5, Quartz JDBC JobStore, ShedLock, MyBatis, MySQL 8)의 진입점 6개 전부에 실행한 고정 산출물이 있습니다 (batch-map, 생성된 테스트·SQL·WireMock 스텁, 오버라이드 jar 소스, 실행 기록, 커버리지, 뮤테이션 결과). 이 파일들은 고정 산출물이 설계 계약을 만족함을 보일 뿐, LLM 코드 생성 단계가 항상 같은 결과를 낸다는 증명은 아닙니다. 실행한 명령은 `examples/scheduled/README.md` 에 있습니다. 이 README 와 SKILL.md 는 한국어입니다.

### 메시지 리스너 샘플: `examples/listener/`

`examples/listener/` 에는 리스너 파이프라인(`generate-listener-tests` → `run-listener-tests`)을 `tests/springboot-listener` fixture(Spring Boot 3.2.5, spring-kafka, spring-boot-starter-amqp, MyBatis, MySQL 8)에 실행한 고정 산출물이 있습니다 (batch-map, 생성된 테스트·SQL·WireMock 스텁, 지원 클래스, docker 산출물, `.bbtg/artifacts`). 이 파일들은 고정 산출물이 설계 계약을 만족함을 보일 뿐, LLM 코드 생성 단계가 항상 같은 결과를 낸다는 증명은 아닙니다. 실행한 명령과 E2E 실측은 `examples/listener/README.md` 에 있고, 전체 E2E 는 `python3 tests/e2e/listener/run_e2e.py --all`(Docker 필요)입니다. 이 README 와 SKILL.md 는 한국어입니다.

### DB 저장 잡 샘플: `examples/dbjob/`

`examples/dbjob/` 에는 DB 저장 잡 파이프라인(`generate-dbjob-tests` → `run-dbjob-tests`)을 `tests/springboot-dbjob` fixture(Spring Boot 3.5.16, JobRunr 9.0.1, db-scheduler 16.12.0, MyBatis, MySQL 8)의 진입점 9개(생성 대상 8개, `jobrunr:heartbeat` 는 `target_reexec:` 로 제외)에 실행한 고정 산출물이 있습니다 (batch-map, `dbjob-startup.json`, 생성된 테스트·SQL·WireMock 스텁, 지원 클래스, 오버라이드 jar 소스, docker 산출물). 이 파일들은 고정 산출물이 설계 계약을 만족함을 보일 뿐, LLM 코드 생성 단계가 항상 같은 결과를 낸다는 증명은 아닙니다. 실행한 명령은 `examples/dbjob/README.md` 에 있고, 전체 E2E 는 `python3 tests/e2e/dbjob/run_e2e.py --all`(Docker 필요, 설명은 `tests/e2e/dbjob/README.md`)입니다.

JaCoCo 커버리지 리포트는 파이프라인 실행 시 대상 프로젝트에서 생성됩니다 (Gradle: `build/reports/server-coverage/`, Maven: `target/site/server-coverage/`). `tests/` 폴더의 각 픽스처 프로젝트(`tests/<fixture>/.bbtg/artifacts/`)에도 분석 스킬 산출물 예시가 있습니다.

---

<sub>License: Apache-2.0</sub>
