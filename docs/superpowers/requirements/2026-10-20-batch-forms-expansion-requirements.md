# 배치 실행 형태 9종 확장 지원 요구사항명세 (4차)

> 출처: 사용자가 정의한 배치 유형 9종(2026-10-20)과 현행 지원 범위 조사 결과(§0). design spec: 4a = `docs/superpowers/specs/2026-10-20-batch-forms-4a-design.md`, 4b = `docs/superpowers/specs/2026-10-22-batch-forms-4b-design.md`, 4c = `docs/superpowers/specs/2026-10-24-batch-forms-4c-design.md`, 4d = `docs/superpowers/specs/2026-11-14-batch-forms-4d-design.md`. 이 명세는 4차 전체의 계약이며, 단계별 spec의 결정은 역전파로 반영한다(문서 끝 "요구사항 역전파 (4a spec, 2026-10-20)"·"요구사항 역전파 (4c spec, 2026-10-24)"·"요구사항 역전파 (4d spec, 2026-11-14)" 절 — 4a 계획 리뷰 반영 포함. 부록 D는 이 명세 자체의 3-벤더 리뷰 기록).
> 완료 정의(DoD): 커버리지 대상 요구사항의 **모든 수용기준 항목(a, b, c…)**이 각각 1개 이상의 통과 수용 테스트를 가진다. 대상에는 1·2·3a·3b 회귀(REQ-590~594)와 누수 0(REQ-595)이 포함된다. SKIP은 green으로 세지 않는다.
> 번호 규칙: 1차 REQ-001~053, 2차 REQ-101~171, 3a REQ-201~274, 3b REQ-301~405와 겹치지 않도록 4차는 **REQ-501부터** 부여한다.
> 테스트명 규칙: selftest `check(...)` 이름은 `REQ-5xx[a-z]: <설명>`, E2E는 `E2E-F<n>` 단언 라벨에 REQ-ID를 넣는다. 생성된 Java 테스트에는 REQ-ID를 붙이지 않는다(1~3b와 같은 규칙).
> 리뷰: 3-벤더 1라운드(Claude Sonnet, GPT `kiro gpt-5.6-terra`, Gemini `agy gemini-3.8-flash-high`) 반영본. 판정 내역은 부록 D.

## 용어

- **형태 F1~F9:** §0 표의 배치 실행 형태 코드. 분류할 수 없으면 `unknown`.
- **런타임 `runtime`:** `boot`(Spring Boot로 기동), `spring`(Boot 없이 Spring `ApplicationContext`를 직접 기동), `plain`(Spring 없음).
- **수명 `lifecycle`:** `terminating`(작업 후 프로세스가 끝남), `resident`(스스로 끝나지 않음).
- **효과:** SUT 밖에서 관측할 수 있는 결과. DB 행 변화, WireMock이 받은 외부 호출, 종료 코드, 로그 마커.
- **W_R:** 상주형 관측 창. 기본 60초이고, 엔트리포인트별로 batch-map의 `observe.window_s`로 바꿀 수 있다. 2차·3b의 `OBS_WINDOW_SECONDS`(640초, 스케줄 발화 대기)와는 다른 값이다.
- **N_R:** 상주형 통과에 필요한 효과 관측 횟수. 기본 1이다.
- **즉시 실행:** 하드코딩 스케줄을 기다리지 않고, SUT 소스를 고치지 않은 채 해당 작업이 W_R 안에 실행되게 하는 것. 수단은 부록 B-1에서 정한다.

## 0. 배경과 현행 지원 범위

사용자가 정의한 형태와 3b 완료 시점(`493f5c4`)의 지원 상태다. 근거는 코드 조사 결과다.

| 형태 | 내용 | 현행 | 막히는 지점(요약) |
|---|---|---|---|
| F1 | Spring Boot 기반 Spring Batch | 지원(Boot 3 / Batch 5) | — |
| F2 | Spring Boot 미사용, Spring Framework 기반 Spring Batch | 미지원 | XML `<batch:job>`·`CommandLineJobRunner` 미탐지, 실행 인자가 Boot 프로퍼티(`--spring.batch.job.name`), fat jar 전제 |
| F3 | Spring Boot 미사용, Spring Framework 기반 Quartz | 미지원 | `SchedulerFactoryBean`/`CronTriggerFactoryBean`/XML 미탐지, 주입이 Boot 로더 전제, 기동 프로브가 Boot `Started …` 로그를 기다림 |
| F4 | Spring Boot 기반 Quartz | 지원 | — |
| F5 | 순수 Java Quartz(`StdSchedulerFactory`) | 미지원 | `quartz.properties` 미독, 주입이 Spring 컨텍스트 전제 |
| F6a | Boot 기반, 시작 시 무한루프 | 미지원 | Runner를 종료형으로 판정해 타임아웃, `@PostConstruct` 루프 미탐지, "관측 후 정지" 실행 모드 없음 |
| F6b | Boot `@Scheduled`, 시간 설정 파일 | 지원 | — |
| F6c | Boot `@Scheduled`, 시간 하드코딩 | 지원(주입 경로) | — |
| F7 | Boot 기반 Timer·Executor(`Timer`, `ScheduledExecutorService`, `TaskScheduler` 직접 호출) | 미지원 | 프로그램 등록 작업 미탐지, `NoopTaskScheduler`가 제어 못 해 SUT에서 통제 없이 실행 |
| F8 | 순수 Java Timer·Executor | 미지원 | 탐지·실행 경로 없음 |
| F9 | 순수 Java `main` 함수의 크론 실행(cron-utils, cron4j, 자체 루프, 외부 cron이 부르는 1회 실행형) | 미지원 | `main` 스캔 없음, `--list`가 "no batch entry point"로 종료 |

공통 장벽(F2·F3·F5·F7~F9):
- **컨테이너화·실행:** `prepare-test-env`가 Boot fat jar(`java -jar /app/app.jar`, `BOOT-INF` 로더)용 Dockerfile·compose만 만든다. 실행기는 `docker compose run <service> <args>`로 인자를 앱 뒤에 붙인다.
- **설정 주입:** `--spring.*` 명령행 프로퍼티와 `SPRING_DATASOURCE_*` 환경변수를 전제한다.
- **주입:** `BbtgOverrideConfig`·`InvokeRunner`·`QuartzTriggerRunner`가 Spring 컨텍스트와 Boot 로더를 요구한다.
- **격리:** `db_per_test`가 `--spring.datasource.url` 재지정에 의존하고, MySQL/MariaDB에서만 동작한다.
- **탐지:** 소스 루트가 `src/main/java` 단일 모듈이고, 설정은 Boot `application.{yml,properties}`만 읽는다.
- **실행 라우팅:** `commands/run.md`가 생성 테스트 클래스 접미사(`*BatchBlackBoxTest`, `*ScheduledBlackBoxTest`, `*DbJobBlackBoxTest` 등)로 실행기를 고른다.

## 1. 범위와 전제

- **목표:** F1~F9 모두에 대해, SUT 소스를 고치지 않고 bbtg 파이프라인(탐지 → 판정 → 컨테이너화 → 테스트 생성 → 실행 → 결과 판정)으로 블랙박스 테스트를 만들고 돌릴 수 있게 한다.
- **기준 버전(가정, 3b와 같은 원칙):** Java 17, Spring Framework 6.x, Spring Boot 3.x, Spring Batch 5.x, Quartz 2.3.x 이상, MySQL 8, Maven 단일 모듈. 다른 버전과 빌드(Java 11·Spring 5, Boot 2·Batch 4, Gradle, 멀티 모듈)는 **어댑터 구조로 나중에 추가**할 수 있어야 하며(REQ-581), 4a~4c에서는 Could로 미뤘다(REQ-585~589). **4d(2026-11-14)에서 범위를 넓힌다:** Java 8·11·17·21, Spring 5.3/Boot 2.7/Batch 4.3과 Spring 6/Boot 3/Batch 5, 빌드 Maven·Gradle·Ant·Eclipse(빌드 도구 없음), Maven·Gradle 멀티 모듈과 비표준 소스 루트(REQ-585~589 Must 승격, REQ-588 Won't→Must, REQ-597~606 신설). 1차 HTTP 파이프라인의 빌드·버전 범위는 바꾸지 않는다(4d spec §1.3).
- **이미 지원하는 형태(F1·F4·F6b·F6c):** 새 기능 대상이 아니며 회귀로 보호한다(REQ-590~594). 런타임 분류(REQ-501)와 새 필드는 이 형태들에도 붙지만 기존 판정 필드는 바뀌지 않는다(REQ-594).
- **블랙박스 원칙 유지:** 판정은 효과로만 한다.
- **안전 원칙:** 격리를 보장할 수 없으면 약한 격리로 바꿔 진행하지 않고 `generation: unsupported`로 막는다(fail closed). 2차 REQ-108(하드코딩 동거 작업이 관측 창 안에 발화할 수 있으면 미지원)과 같은 원칙이다.

## 미지원 사유 접두(닫힌 집합)

REQ-503이 쓰는 사유 접두다. 기존 1~3b 접두와 이름이 겹치지 않는다(설계 시 `dbjob_judge.REASON_PREFIXES`와 대조).

| 접두 | 뜻 | 발생 REQ |
|---|---|---|
| `runtime_unknown:` | 기동 경로를 정적으로 판정할 수 없음 | REQ-501d |
| `form_unknown:` | 지원 API 목록 밖의 스케줄링 방식 | REQ-502c |
| `config_source_dynamic:` | 설정 값 출처가 정적으로 해석되지 않음(원격 설정 등) | REQ-504c |
| `override_unverified:` | 선택한 설정 주입 수단이 실제로 적용됐음을 확인하지 못함 | REQ-525 |
| `trigger_unavailable:` | 설정 재정의·즉시 실행·시계 이동 어느 것도 적용할 수 없음 | REQ-534e |
| `jdbc_url_hardcoded:` | JDBC URL이 하드코딩이라 컨테이너에서 리다이렉트할 수 없음(직렬화로 대신하지 않음) | REQ-540c |
| `coexisting_conflict:` | 무력화할 수 없는 동거 작업이 대상의 효과(테이블·엔드포인트·완료 신호)와 겹침. **3b 집합 재사용(같은 의미)** — 4차 신규 집합(`REASON_PREFIXES_FORMS`)의 구성원이 아님 | REQ-542b |
| `quartz_sched_ambiguous:` | Quartz JDBC 대상 트리거를 `SCHED_NAME`까지 포함해 한 행으로 특정할 수 없음 | REQ-531b |
| `readiness_unknown:` | 기동 준비 신호를 정할 수 없고 사용자 설정도 없음 | REQ-520c |
| `build_unsupported:` | 빌드 도구를 판정할 수 없거나, 판정한 빌드에서 산출물·classpath·대상을 정적으로 확정할 수 없음(4a~4c: 비 Boot는 Maven만. 4d: Maven·Gradle·Ant·Eclipse, 문구는 4d spec §3~§4) | REQ-503a, REQ-526, REQ-597~599 |
| `java_level_unknown:` | 대상 모듈의 Java 수준을 정적으로 판정할 수 없고 `--java-release`도 없음(4d) | REQ-600b |
| `java_level_unsupported:` | 판정한 Java 수준이 8 미만이거나 21 초과(4d) | REQ-600b |
| `dialect_unsupported:` | 비 Boot 앱의 DB 방언이 해당 단계의 주입 실효 프로브 지원 밖(4a: MySQL/MariaDB만) | REQ-503a, REQ-525 |
| `external_url_hardcoded:` | F2 진입점의 외부 URL이 코드 리터럴이고 재정의할 base URL 프로퍼티가 없어 WireMock 접두로 돌릴 수 없음 | REQ-541a |

## 요구사항 목록

### A. 분류

### REQ-501 — 런타임 유형 판정
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 설명: 탐지는 앱마다 `runtime`을 batch-map에 기록한다.
- 수용기준:
  - (a) Given `@SpringBootApplication` 또는 Boot 플러그인이 있고 `main`이 `SpringApplication.run`을 호출하는 fixture, When `inspect-batch --list`, Then `runtime == "boot"`.
  - (b) Given Boot 없이 `main`이 `AnnotationConfigApplicationContext` 또는 `ClassPathXmlApplicationContext`를 띄우는 fixture, Then `runtime == "spring"`.
  - (c) Given Spring 의존성이 없는 fixture, Then `runtime == "plain"`이다. 진입점이 하나도 없으면 `--list`의 "진입점 없음" 메시지에 판정한 `runtime`을 표시한다(4a: `tests/forms-static/plain-java`).
  - (d) Given 판정 근거가 충돌(Boot 의존성은 있으나 `main`이 `ClassPathXmlApplicationContext`를 띄움), Then `main`이 호출하는 기동 경로 기준으로 판정하고 근거를 `runtime_evidence`에 남긴다. 어떤 `main`이 Boot 기동(`SpringApplication.run`·`new SpringApplicationBuilder(…)`·`new SpringApplication(…)`)만 하면 앱은 `boot`이고, 비 Boot 컨텍스트를 띄우는 보조 `main`은 동점 사유가 아니라 `runtime_evidence.reasons`의 `warning:` 근거로 남긴다. 한 `main`이 Boot와 비 Boot 기동으로 분기하거나 리플렉션으로 컨텍스트를 만들어 정적으로 정할 수 없으면 `runtime_unknown:` 사유로 미지원 처리한다(4a: `tests/forms-static/runtime-conflict`의 분기 `main`).
- 검증 레벨: 하네스 + E2E-F1. 4a 하네스 대상은 `tests/spring-batch-plain`·`tests/springboot-resident`·`tests/forms-static`(정적 앱 11개)이고, 나머지 신규 fixture는 4b·4c가 만든다(부록 A).

### REQ-502 — 형태 코드 기록
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 설명: 각 엔트리포인트에 `form ∈ {F1, F1r, F2, F3, F4, F5, F6a, F6b, F6c, F7, F8, F9, ext, unknown}`(`F1r` = Boot 종료형 Runner, `ext` = 3a·3b 형태)을 하나만 기록한다.
- 수용기준:
  - (a) Given 부록 A의 fixture들, When `inspect-batch --list`, Then 각 엔트리포인트의 `form`이 부록 A의 기대값과 같다.
  - (b) Given 한 앱에 여러 형태가 섞여 있음 — 4a: `tests/springboot-resident`(F6a 3 + F6b 1), `tests/spring-batch-plain`(JavaConfig F2 + XML F2) / 4b: `tests/forms-mixed`, Then 엔트리포인트마다 자기 `form`이 기록된다.
  - (c) Given 지원 API 목록(부록 C) 밖의 시작·스케줄링 방식 — 4a: `JobOperator`·`JobRegistry`로만 Job을 시작하는 비 Boot `main`(`tests/forms-static/job-operator`), 비 Boot 런타임의 `@Scheduled` / 4c: Spring `CronExpression`을 쓰는 자체 계산 루프(spring-context 의존 때문에 앱이 `runtime == spring`으로 분류되고 그 엔트리가 `form == unknown`), Then `form == "unknown"`(또는 그 진입점의 `generation: unsupported`)과 `form_unknown:` 사유가 기록된다.
- 검증 레벨: 하네스 + E2E-F1

### REQ-503 — 미지원 판정의 명시
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 미지원 엔트리포인트, Then batch-map에 `generation == "unsupported"`와, 위 "미지원 사유 접두" 표 중 하나로 시작하는 항목을 1개 이상 담은 `generation_reasons[]`(1~3b batch-map과 같은 키)가 기록되고, `--list` 출력에도 사유가 보인다.
  - (b) Given 표에 없는 접두를 쓰는 코드, Then 접두 집합 selftest가 실패한다.
  - (c) Given `unsupported` 엔트리포인트, Then 테스트 생성은 그 엔트리포인트를 건너뛰고 건너뛴 목록과 사유를 출력한다.
- 검증 레벨: selftest + 하네스 + E2E-F1

### REQ-504 — 비 Boot 설정 출처 읽기
- 단계: 4a(a·b·c·d1·e1) / 4b(d2·e2)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Spring `@PropertySource("classpath:batch.properties")`, Then 그 파일의 키로 `${…}` 스케줄·JDBC URL·외부 base URL을 해석한다.
  - (b) Given XML `<context:property-placeholder location=…>`, Then (a)와 같은 결과를 낸다.
  - (c) Given 원격 설정 서버 등 정적으로 해석할 수 없는 출처, Then 그 값을 하드코딩으로 간주하지 않고 `config_source_dynamic:` 사유로 미지원 처리한다.
  - (d1) [4a] Given 앱이 classpath 리소스(`getResourceAsStream`)로 읽어 `Properties.load`하는 파일, Then 그 파일의 JDBC·외부 URL 설정을 해석한다. 파일 시스템 경로로 읽는 경우는 (c)의 `config_source_dynamic:`으로 처리한다.
  - (d2) [4b] Given 순수 Java Quartz 앱의 `quartz.properties`, Then 그 파일의 크론·JDBC 설정을 해석한다.
  - (e1) Given `System.getProperty("k", default)`, Then 키 이름과 기본값을 출처로 기록한다.
  - (e2) Given `System.getenv("K")`, Then 키 이름과 기본값을 출처로 기록한다(4b).
- 검증 레벨: 하네스

### REQ-505 — 엔트리포인트 kind 확장
- 단계: 4a(kind: batch_job·runner·resident_loop) / 4b·4c(executor_task·cron_main·비 Boot quartz_job)
- 유형: Functional / 우선순위: Must
- 설명: 하류 스킬(`common_lib/entry_point.py`, plan-tests, dependency-map, scan-test-assets)이 쓰는 `kind` 집합에 새 형태를 넣는다.
- 수용기준:
  - (a) Given 새 형태의 엔트리포인트, Then `kind`는 닫힌 집합 안의 값이다. F2는 `batch_job`, F1r(Boot 종료형 Runner)은 `runner`, F3·F5는 `quartz_job`, F6a는 `resident_loop`, F7·F8은 `executor_task`, F9는 `cron_main`이다(1회 실행형도 같은 `cron_main`이며, lifecycle은 엔트리별로 정해져 `one_shot`만 `terminating`이다).
  - (b) Given 새 `kind`, Then `entry_point`의 시작 방법(StartMethod) 매핑과 plan-tests·dependency-map·scan-test-assets의 케이스 도출·파일명 규칙이 그 kind를 처리하고, 각 스킬에 양성 selftest가 있다.
- 검증 레벨: selftest + 하네스

### B. 형태별 탐지

### REQ-510 — F2 Spring Batch(비 Boot) 탐지
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given JavaConfig `@Bean Job` + `@EnableBatchProcessing` + 자체 `main`이 `JobLauncher.run`을 호출, Then Job 이름과 기동 방법(`main` 클래스, 인자 형식)을 기록한다.
  - (b) Given XML `<batch:job id="…">` 정의와 `CommandLineJobRunner` 실행, Then Job 이름, XML 경로, `CommandLineJobRunner <xml> <jobName> k=v…` 인자 형식을 기록한다.
  - (c) Given Job 파라미터를 받는 기동 인자(`key=value`), Then 파라미터 이름 목록을 기록한다.
  - (d) Given `JobOperator`·`JobRegistry`로만 Job을 시작하는 앱, Then `form_unknown:` 사유로 미지원 처리한다(이번 범위 밖).
- 검증 레벨: 하네스 + E2E-F2

### REQ-511 — F3 Quartz(Spring, 비 Boot) 탐지
- 단계: 4b
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given JavaConfig `SchedulerFactoryBean` + `JobDetailFactoryBean` + `CronTriggerFactoryBean`, Then Job·Trigger(그룹·이름)·크론을 기록한다.
  - (b) Given 같은 구성을 XML로 정의, Then (a)와 같은 결과를 낸다.
  - (c) Given `SchedulerFactoryBean`에 DataSource, `quartzProperties` 또는 `configLocation`으로 JDBC JobStore를 설정, Then `kind == "quartz_job"`을 유지하고 `trigger.kind == "quartz.jdbc"`로 판정한다(현행처럼 `quartz.ram`으로 떨어지지 않는다).
  - (d) Given 스케줄러 이름 설정(`schedulerName`·`org.quartz.scheduler.instanceName`), Then `SCHED_NAME`을 기록한다. 우선순위는 Spring 규칙대로 `schedulerName` → `instanceName` → `SchedulerFactoryBean` 빈 이름이다. 같은 JobKey를 가진 스케줄러가 둘 이상이면 진입점 이름·파일 이름에 스케줄러 이름이 들어가 서로 겹치지 않는다.
- 검증 레벨: 하네스 + E2E-F3

### REQ-512 — F5 순수 Java Quartz 탐지
- 단계: 4b
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `StdSchedulerFactory` + `JobBuilder.newJob` + `TriggerBuilder`, Then Job·Trigger·스케줄을 기록하고 `runtime == "plain"`.
  - (b) Given classpath `quartz.properties`의 `org.quartz.jobStore.class`, Then `trigger.kind`를 RAM/JDBC로 판정하고 `org.quartz.scheduler.instanceName`을 `SCHED_NAME`으로 기록한다. 파일에 키가 없으면 `QuartzScheduler`, classpath에 `quartz.properties`가 없으면 Quartz 번들 기본(RAM, `DefaultQuartzScheduler`)이다.
- 검증 레벨: 하네스 + E2E-F5

### REQ-513 — F6a 시작 시 무한루프 탐지
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 설명: F6a는 Boot 앱에서 기동 직후 시작되어 스스로 끝나지 않는 **루프 코드**만 뜻한다. 기동 즉시 반복되는 `@Scheduled`는 F6b/F6c로 남는다(아래 (b)).
- 수용기준:
  - (a) Given `ApplicationRunner`·`CommandLineRunner`·`@PostConstruct`·`@EventListener(ApplicationReadyEvent)` 안의 `while(true)`·`for(;;)`·종료 조건이 없는 루프(내부 `sleep` 포함), Then `form == "F6a"`, `kind == "resident_loop"`, `lifecycle == "resident"`.
  - (b) 모든 `@Scheduled`·Quartz 진입점은 `lifecycle=resident`(form 불변)이다. 예: `@Scheduled(fixedDelay=…, initialDelay=0)`처럼 기동 즉시 반복되는 스케줄은 `form`이 F6b/F6c로 유지되고 `lifecycle == "resident"`만 추가된다. 트리거 경로는 2차 방식 그대로다(REQ-594).
  - (c) Given 루프가 아닌 종료형 Runner(현행 `PurgeRunner`), Then 기존처럼 `lifecycle == "terminating"`이다.
  - (d) Given 루프 반복 주기가 설정값(`${…}`)이면 그 키를, 하드코딩이면 리터럴을 기록한다.
  - (e) Given 루프 본문, Then 루프가 쓰는 테이블과 호출하는 외부 URL 프로퍼티를 `effects`에 기록한다(REQ-532의 판정 기준).
- 검증 레벨: 하네스 + E2E-F6

### REQ-514 — F7 Boot Timer·Executor 탐지
- 단계: 4b
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Spring 빈 안의 `ScheduledExecutorService.schedule`·`scheduleAtFixedRate`·`scheduleWithFixedDelay`, Then 작업 클래스(또는 람다를 소유한 메서드), 주기, 초기 지연을 기록한다.
  - (b) Given `java.util.Timer.schedule`·`scheduleAtFixedRate`, Then (a)와 같은 항목을 기록한다.
  - (c) Given 주입된 `TaskScheduler.schedule(Runnable, Trigger)` 또는 `SchedulingConfigurer.configureTasks`에서 등록, Then 작업과 Trigger(크론/주기)를 기록한다. `SchedulingConfigurer`의 하드코딩 트리거와 람다 본문 안 등록은 호출 위치로 식별할 수 없어 `trigger_unavailable:`로 미지원 처리한다.
  - (d) Given 주기·크론 인자가 `@Value` 또는 `Environment.getProperty`에서 옴, Then 그 키를 기록한다.
  - (e) Given 작업 본문, Then `effects`(테이블·외부 URL 프로퍼티)를 기록한다.
- 검증 레벨: 하네스 + E2E-F7

### REQ-515 — F8 순수 Java Timer·Executor 탐지
- 단계: 4b
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `main`에서 만든 `ScheduledExecutorService`·`Timer`에 작업을 등록, Then REQ-514(a)(b)(e)와 같은 항목을 기록하고 `runtime == "plain"`.
  - (b) Given 주기가 `System.getProperty`·`System.getenv`·`Properties` 파일에서 옴, Then 그 출처와 키를 기록한다.
- 검증 레벨: 하네스 + E2E-F8

### REQ-516 — F9 main 크론 탐지
- 단계: 4c
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `main`에서 cron-utils(`ExecutionTime.forCron`)를 쓰는 앱, Then 크론 표현식, 작업 메서드, 크론 방언(`cron.dialect`: unix·quartz·spring·cron4j), `scheduler == "cron-utils"`를 기록한다.
  - (b) Given `main`에서 cron4j(`Scheduler.schedule(pattern, task)`)를 쓰는 앱, Then 크론 표현식, 작업 메서드, 방언(`cron4j`), `scheduler == "cron4j"`를 기록한다.
  - (c) Given 라이브러리 없이 `main` 안의 루프가 현재 시각과 목표 시각을 비교해 작업을 호출, Then `scheduler == "hand_rolled"`와 비교 대상(리터럴 또는 설정 키), 비교 방식(`equals`·`window`·`after`), 폴링 간격(`loop_sleep_ms`)을 기록한다.
  - (d) Given `main`이 작업을 한 번 실행하고 끝남(외부 OS cron이 부르는 형태), Then `lifecycle == "terminating"`으로 기록한다.
  - (e) Given 작업 본문, Then `effects`를 기록한다.
  - (f) Given cron-utils 식이 동적으로 조립되어 설정 추적도 안 되거나, (식, 호출 지점) 쌍이 모호하거나(공용 헬퍼 등), 크론 라이브러리 버전이 지원 목록 밖, Then 그 엔트리를 `trigger_unavailable:` 사유로 미지원 처리한다.
- 검증 레벨: 하네스 + E2E-F9

### C. 컨테이너화·기동·설정 주입

### REQ-526 — 비 Boot 앱 컨테이너화
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `runtime ∈ {spring, plain}`, When `prepare-test-env`, Then Dockerfile·compose 서비스가 앱 jar와 의존성 classpath를 이미지에 넣고(classpath는 실행 jar 판정 또는 copy-dependencies 폴백, 부록 B-3), 엔트리포인트가 `java <JVM 옵션> -cp <classpath> <MainClass>` 형식이다.
  - (b) Given 커버리지 수집, Then JaCoCo agent가 1~3b와 같은 방식으로 붙는다.
  - (c) Given `runtime == boot`, Then 기존 Dockerfile·compose 출력이 바뀌지 않는다(골든 비교).
  - (d) Given 비 Boot 서비스, Then 외부 송신이 막힌 샌드박스 네트워크에서 실행된다(설정 주입이 실패해도 원래 DB·실제 외부 시스템에 닿지 않는다).
- 검증 레벨: 하네스 + E2E-F2·F5·F8

### REQ-520 — 비 Boot 앱 기동과 준비 판정
- 단계: 4b
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given REQ-526으로 만든 서비스, When 실행기가 SUT를 띄움, Then 프로세스가 기동하고 아래 (b)의 준비 신호로 준비를 판정한다. Boot `Started … in N seconds` 로그를 기다리다 실패하지 않는다(현행 프로브 결함 해소).
  - (b) Given 준비 신호, Then 다음 우선순위로 고른다: ① 사용자 설정 마커(`inspect-batch --readiness-marker`, `.bbtg/forms-readiness.json`) ② agent가 붙으면 agent 등록 마커(`BBTG_AGENT applied …`) ③ 탐지된 리스닝 포트 ④ 탐지된 기동 시 DB 쓰기(Quartz JDBC: 대상 `QRTZ_TRIGGERS` 행 — `SCHED_NAME`·그룹·이름) ⑤ 탐지된 기동 로그 리터럴. 고른 신호와 근거를 batch-map `readiness`에 기록한다(4b spec §7.1).
  - (c) Given ①~④가 모두 없음, Then `readiness_unknown:` 사유로 미지원 처리하고 `readiness.log_marker` 설정 방법을 안내한다. 고정 유예만으로 준비를 판정하지 않는다.
  - (d) Given 준비 시한(기본 120초) 안에 프로세스가 종료됨, Then 종료 코드와 마지막 로그 50줄을 진단으로 남기고 "SUT 기동 실패"로 분류한다.
  - (e) Given 프로세스가 살아 있으나 준비 시한 안에 신호가 없음(hang), Then 스레드 덤프(`docker kill --signal=QUIT` — JRE 이미지에 `jcmd`가 없다) 1회와 로그를 남기고 "SUT 준비 시한 초과"로 분류한다.
- 검증 레벨: E2E-F2·F3·F5·F8·F9 + 하네스(실패 경로)

### REQ-521 — 설정 주입 수단 선택 규칙
- 단계: 4a(4a 행, 검증 실패 시 `override_unverified:`) / 4b(`jvm_sysprop → overlay_file` 폴백)
- 유형: Functional / 우선순위: Must
- 설명: 테스트별 DB URL·스케줄·외부 base URL 재정의 수단을 런타임과 설정 출처로 정한다. 선택 규칙은 아래 표이며, 선택 결과를 batch-map `overrides[].via`에 기록한다.

| runtime | 설정 출처 | 수단 `via` |
|---|---|---|
| boot | Boot 프로퍼티 | `cli_arg`(`--key=value`, 현행) |
| spring | `@PropertySource`/XML placeholder | `jvm_sysprop`(`-Dkey=value`). REQ-525 검증 실패 시 `overlay_file` 폴백은 4b로 이월하고, 4a에서는 검증 실패 시 `override_unverified:` 미지원 처리 |
| plain | `System.getProperty` | `jvm_sysprop` |
| plain | `System.getenv` | `env` |
| spring·plain | classpath 설정 파일(`Properties.load` 등) | `overlay_file`(같은 classpath 경로를 앞선 classpath 항목으로 덮음) |

폴백(4b): `jvm_sysprop`이 검증되지 않으면 출처가 classpath 파일인 키는 `overlay_file`로 바꾼다 — 종료형은 `--probe-forms`가 같은 파일 overlay로 재프로브해 `via_fallback_from: jvm_sysprop`을 기록하고, 상주형(프로브 없음)은 `setLocalOverride(true)`·`local-override="true"`를 정적으로 감지하면 처음부터 `overlay_file`(`via_reason: local_override`)이다(4b spec §8.3).
| 모두 | 하드코딩 | 재정의 없음 → 트리거는 즉시 실행(REQ-533·534), 격리는 REQ-540c·541b |

- 수용기준:
  - (a) Given 위 표의 각 행에 해당하는 fixture 엔트리포인트, Then `overrides[].via`가 표와 같다.
  - (b) Given `runtime == boot`, Then 기존처럼 `cli_arg`를 쓰고 Boot fixture batch-map이 바뀌지 않는다(REQ-594).
- 검증 레벨: 하네스

### REQ-523 — JVM 옵션 위치
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `via == "jvm_sysprop"`, When 생성된 테스트가 SUT를 실행, Then `-D` 옵션이 `<MainClass>` 앞(JVM 옵션 위치)에 전달된다. 앱 인자(`main`의 `args`)로 들어가지 않는다. 전달 경로(`JAVA_TOOL_OPTIONS` 병합 또는 엔트리포인트 래퍼)는 부록 B-7에서 정한다.
  - (b) Given JaCoCo agent 옵션이 이미 있음, Then 두 옵션이 모두 적용된다.
- 검증 레벨: 하네스(생성된 compose·런처 인자 검사) + E2E-F2·F8

### REQ-524 — overlay 파일·환경변수 주입
- 단계: 4a(a) / 4b(b)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `via == "overlay_file"`, Then 테스트별 overlay 파일이 원본보다 앞선 classpath 항목으로 놓이고, 테스트가 끝나면 그 파일을 지운다.
  - (b) Given `via == "env"`, Then 테스트별 환경변수가 SUT 프로세스에만 설정된다.
- 검증 레벨: E2E-F8·F9

### REQ-525 — 설정 주입의 실효 검증
- 단계: 4a(a·c·d) / 4b(b, 스케줄 재정의 — 4a 형태에 해당 없음)
- 유형: Functional / 우선순위: Must
- 설명: 선택한 수단이 실제로 SUT에 적용됐는지, 트리거 전에 확인한다. 앱이 시스템 프로퍼티를 무시하거나 고정 경로 파일을 읽는 경우를 막는다.
- 수용기준:
  - (a) Given DB URL 재정의, Then 상주형은 기동 직후 효과 위치(테스트 스키마 기록 확인, 기본 스키마 불변)를 확인하고, 종료형은 사전 프로브 + 실행 후 상관 행 확인으로 SUT가 테스트 스키마를 쓰는지 확인한다. 다르면 실패한다.
  - (b) (4a 형태에 해당 없음, 4b) Given 스케줄 재정의, Then 재정의한 주기·크론으로 첫 실행이 기대 구간 안에 관측된다 — 크론 `[fireAt − 1초, fireAt + 30초]`, 지연·주기 `[기동 시각 + 재정의 지연, 준비 시각 + 재정의 지연 + 재정의 주기의 50%]`(4b spec §8.5). 벗어나면 "override not effective"로 실패한다.
  - (c) Given 외부 base URL 재정의, Then 첫 외부 호출이 WireMock의 테스트 접두 경로로 들어온다. 다른 곳으로 가면 실패한다.
  - (d) Given 종료형(4a: F2) 엔트리포인트의 생성 전 시험 기동(probe)에서 (a)·(c) 중 하나가 실패하거나 프로브 뒤 앱 jar가 바뀜, Then 그 엔트리포인트를 `override_unverified:` 사유로 미지원 처리한다. 상주형(F6a)은 프로브 대신 (a)의 기동 직후 확인을 테스트 안에서 한다.
- 검증 레벨: E2E-F2·F3·F8 + 음성 fixture(시스템 프로퍼티를 무시하는 앱)

### REQ-522 — 상주 프로세스 정지
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `lifecycle == "resident"` SUT, When 관측이 끝남, Then SIGTERM → 유예(기본 10초) → SIGKILL 순서로 정지하고 그 테스트가 만든 컨테이너를 제거한다.
  - (b) Given 테스트 실패·예외·타임아웃·Ctrl-C, Then (a)가 같은 순서로 실행된다.
- 검증 레벨: E2E-F6·F7·F9 + 누수 검사(REQ-595)

### D. 트리거와 실패 관측

### REQ-530 — F2 트리거: 프로세스 1회 실행
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given F2 Job, When 생성된 테스트가 실행, Then 기록된 기동 방법으로 프로세스를 한 번 실행하고 종료 코드와 `BATCH_JOB_EXECUTION.STATUS`로 결과를 판정한다.
  - (b) Given Job 실패 시나리오, Then 종료 코드 ≠ 0과 `STATUS = 'FAILED'`를 테스트가 관측한다.
- 검증 레벨: E2E-F2

### REQ-531 — Quartz(F3·F5) 트리거
- 단계: 4b
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given JDBC JobStore, When 테스트가 트리거, Then `QRTZ_TRIGGERS`의 대상 행을 `SCHED_NAME`·`TRIGGER_GROUP`·`TRIGGER_NAME` 세 값으로 특정해 `NEXT_FIRE_TIME`을 당기고, 갱신된 행이 정확히 1개인지 확인한다(0행이면 재시도, 1보다 많으면 즉시 실패). 대기·발화 관측·완료 상관도 같은 세 값으로 한정한다.
  - (b) Given 대상 트리거를 (a)의 세 값으로 한 행에 특정할 수 없음(같은 JobStore를 쓰는 스케줄러가 여럿이고 이름이 겹침), Then `quartz_sched_ambiguous:` 사유로 미지원 처리한다.
  - (c) Given 두 스케줄러가 JobStore를 공유하고 그룹·이름이 겹치는 음성 fixture, Then 다른 스케줄러의 Job은 테스트 구간에 실행되지 않는다(사후 단언).
  - (d) Given RAM JobStore와 하드코딩 크론, Then 해당 Job이 즉시 실행되어 W_R 안에 효과가 관측된다.
  - (e) Given 크론이 설정값, Then 재정의(REQ-521)로 가까운 시각에 발화시키는 경로도 생성되고 효과가 관측된다. 비 Boot 발화 시각은 기동 시각 + `fire_lead_s`(기본 30초, `inspect-batch --fire-lead`)이고, 준비가 발화 5초 전보다 늦으면 "SUT ready too close to fire time"으로 실패한다. JDBC 대상의 원래 다음 발화가 준비+관측 창 안이면 nudge하지 않고 원래 발화를 기다린다(4b spec §7.2·§8.2).
- 검증 레벨: E2E-F3·F5 + 음성 fixture

### REQ-532 — F6a 트리거: 관측 후 정지
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given F6a 루프, When 테스트가 SUT를 기동, Then `effects`의 효과가 W_R 안에 N_R회 나타나면 REQ-522로 정지하고 통과로 판정한다.
  - (b) Given 루프 주기가 설정값, Then 재정의로 주기를 줄여 W_R 안에 효과 2회 이상을 관측하는 테스트도 생성된다.
  - (c) Given 효과가 W_R 안에 나타나지 않음, Then "batch timeout"이 아니라 "resident effect not observed within W_R"로 실패한다.
- 검증 레벨: E2E-F6

### REQ-533 — Timer·Executor(F7·F8) 트리거
- 단계: 4b
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 주기가 설정값, Then 재정의로 주기·초기 지연을 줄여 W_R 안에 효과가 관측된다.
  - (b) Given 주기가 하드코딩, Then 해당 작업이 즉시 실행되어 W_R 안에 효과가 1회 관측된다.
  - (c) Given 하드코딩 주기의 작업, Then 즉시 실행 후 W_R 동안 원래 주기에 따른 추가 실행이 테스트 효과를 오염시키지 않는다(기준선 대비 증가분 단언). 즉시 실행 수단은 첫 실행만 당기고 원래 주기를 바꾸지 않으며, 원래 주기가 W_R보다 긴 작업은 W_R 안 실행이 정확히 1회다(E2E 독립 관측).
- 검증 레벨: E2E-F7·F8

### REQ-534 — F9 main 크론 트리거
- 단계: 4c
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given cron-utils·cron4j 사용이고 크론이 설정값, Then 재정의로 W_R 안에 1회 실행되어 효과가 관측된다. 분 단위 방언(unix·cron4j)은 발화가 분 경계로 밀리므로 관측 창은 `fire_lead_s + 90`초이다.
  - (b) Given cron-utils·cron4j 사용이고 크론이 하드코딩, Then 즉시 실행으로 W_R 안에 1회 실행되어 효과가 관측된다.
  - (c) Given `hand_rolled`이고 비교 대상이 설정값, Then 재정의로 W_R 안에 1회 실행되어 효과가 관측된다.
  - (d) Given `lifecycle == "terminating"` main(1회 실행형), Then 프로세스를 한 번 실행하고 종료 코드와 업무 테이블 효과로 판정한다(Spring Batch 메타 테이블에 의존하지 않는다). 격리는 DB effects가 있으면 `db_per_test`(테스트별 스키마), HTTP effects는 WireMock `/t/<tid>/`로 하고, `--probe-forms` 프로브가 재정의 실효를 확인한다.
  - (e) Given (a)~(d)와 REQ-537 어느 것도 적용할 수 없음, Then `trigger_unavailable:` 사유로 미지원 처리한다.
- 검증 레벨: E2E-F9

### REQ-537 — F9 자체 루프 하드코딩 시각의 실행
- 단계: 4c
- 유형: Functional / 우선순위: Should
- 설명: 실현 가능성이 시계 이동 수단(부록 B-2)의 검증에 달려 있어 Should로 둔다. 설계 스파이크에서 불가로 판명되면 이 REQ를 🔵로 돌리고 해당 엔트리포인트는 REQ-534e로 간다.
- 수용기준:
  - (a) Given `hand_rolled`이고 비교 대상이 리터럴 시각이며 시각 읽기가 앱 범위 클래스 안이고 폴링 간격이 비교 창보다 짧음, Then SUT 소스를 고치지 않고 W_R 안에 1회 실행되어 효과가 관측된다.
  - (b) Given (a)의 수단이 SUT에 남긴 상태(시계 이동 등), Then 테스트 프로세스 종료로 원복되고, E2E가 같은 SUT를 agent 없이 다시 띄워 앱 기동 기록 시각이 실제 시각 근처임을 독립 관측해 같은 SUT의 다음 테스트에 영향이 없음을 확인한다.
  - (c) Given 이동이 적용되지 않음(앱 범위 시각 읽기 0), Then 실패 문구 `clock shift not effective`로 다른 실패와 구분된다.
- 검증 레벨: E2E-F9

### REQ-536 — 작업 실패 관측
- 단계: 4b·4c
- 유형: Functional / 우선순위: Must
- 설명: 작업이 예외를 던질 때 SUT가 어떻게 되는지가 블랙박스 테스트의 핵심 대상이다.
- 수용기준:
  - (a) Given Quartz Job이 `JobExecutionException`을 던지는 시나리오(F3·F5), Then 테스트가 실패 효과(롤백·오류 행·외부 호출 없음)를 관측하고 실패를 "SUT 결함"으로 분류한다.
  - (b) Given `ScheduledExecutorService` 작업이 예외를 던짐(F7·F8), Then 해당 주기 작업의 이후 실행이 멈추는 Java 동작이 관측 가능한 효과(다음 주기 효과 없음)로 테스트에 드러난다. 같은 구성에서 예외가 없으면 효과가 계속 늘어나는 대조군 테스트가 함께 있다.
  - (c) Given `Timer` 작업이 예외를 던짐(F7·F8), Then Timer 스레드 종료로 같은 Timer의 다른 작업도 멈추는 동작이 효과로 드러난다. 다른 작업은 관측 창 안에 반복 실행되도록 당겨져 있고, 예외가 없으면 계속 늘어나는 대조군 테스트가 함께 있다.
  - (d) Given F9 작업이 예외를 던짐, Then 루프 지속 여부(다음 실행 효과 유무)가 효과로 드러난다. scheduler·예외 처리 조합별 실패 케이스·대조군·단언은 4c spec §9 표를 따른다. 예외를 잡는 `hand_rolled` 루프는 반복 발화 수단이 없어 실패 케이스를 만들지 않고 plan `notes`에 사유를 남긴다.
- 검증 레벨: E2E-F3·F7·F8·F9

### REQ-535 — 소스 무수정 원칙
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given 모든 E2E 실행, Then fixture의 `src/main/**`, `pom.xml`, `build.gradle*`, `src/main/resources/**`의 git diff가 0이다. 생성 테스트가 쓰는 `src/test/**`, `.bbtg/**`, `docker/**`, `target/**`는 제외한다.
- 검증 레벨: E2E(전 케이스 공통 사후 단언)

### E. 격리

### REQ-540 — 비 Spring 앱의 DB 격리
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given JDBC URL 출처가 재정의 가능(REQ-521)하고 DB가 MySQL/MariaDB, Then 형태 계열의 격리 모델을 따른다: 종료형 = 1차 공유 DB + `bbtg.tid` 상관, 상주형 = 2차 테스트별 스키마(`db_per_test`, MySQL/MariaDB). 예외(4c): 1회 실행형 F9는 tid를 전할 파라미터 채널이 없으므로 종료형이어도 `db_per_test`를 쓴다.
  - (b) Given PostgreSQL 등 `db_per_test` 미지원 방언, Then Boot 상주형은 2차와 같이 `lock`(직렬) 격리로 판정하고 사유를 기록한다. 비 Boot 런타임은 4a E-7 범위(MySQL/MariaDB)를 유지해 `dialect_unsupported:`로 미지원 처리한다.
  - (c) Given JDBC URL이 하드코딩, Then 컨테이너에서 리다이렉트할 수 없으므로 `jdbc_url_hardcoded:` 사유로 미지원 처리한다(직렬화로 대신하지 않는다).
  - (d) Given 격리 적용, Then 종료형은 프로브가 지정 스키마 기록을 확인하고, 상주형은 기본 스키마 행 수 불변을 단언한다.
- 검증 레벨: E2E-F2·F5·F8

### REQ-541 — 외부 호출 격리의 비 Spring 적용
- 단계: 4a(a: F6a Boot·F2 `jvm_sysprop`) / 4b(a 나머지 — 비 Boot 상주형, b). 4a의 F2는 base URL이 하드코딩이면 (b) 대신 `external_url_hardcoded:` 미지원이다(4a 계획 리뷰 S-I10).
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 외부 base URL이 재정의 가능한 출처에서 옴, Then `url_prefix` 격리를 적용하고 REQ-525c로 실효를 확인한다.
  - (b) Given base URL이 하드코딩, Then 비 Boot(샌드박스) SUT에서 `http`이고 포트가 WireMock 포트와 같으면 WireMock에 그 호스트 이름의 샌드박스 별칭을 붙이고 `lock` 격리(`@ResourceLock("bbtg.wiremock.host:<host>:<port>")`)로 판정한다. `https`·다른 포트, 또는 샌드박스 밖의 Boot 상주형이면 `external_url_hardcoded:`로 미지원 처리한다.
- 검증 레벨: 하네스 + E2E-F8

### REQ-542 — 동거 작업 처리
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 설명: 같은 SUT 프로세스의 비대상 작업(Quartz Job·Timer·Executor 작업·`@Scheduled`·F6a 루프)을 다룬다. 직렬 실행은 bbtg 테스트끼리의 겹침만 막을 뿐 같은 프로세스 안의 작업 실행은 막지 못하므로, 무력화하지 못한 동거 작업을 직렬화로 대신하지 않는다.
- 수용기준:
  - (a) Given 무력화 수단(런타임별 표는 부록 B-8)이 있는 동거 작업, Then 대상 테스트 동안 그 작업이 실행되지 않고, 사후 검사에서 그 작업의 효과(DB 행·외부 호출)가 0이다.
  - (b) Given 무력화할 수 없는 동거 작업의 `effects`가 대상의 효과(테이블·외부 엔드포인트·완료 신호)와 겹치거나 겹침 여부를 정적으로 알 수 없음, Then 대상 엔트리포인트를 `coexisting_conflict:` 사유로 미지원 처리한다.
  - (c) Given 무력화할 수 없는 동거 작업이지만 `effects`가 대상과 겹치지 않음이 탐지로 확인됨, Then 생성을 허용하고 batch-map에 `cohabitants_uncontrolled`를 기록하며, 대상 테스트는 대상 효과만 기준선 대비 증가분으로 단언한다.
- 검증 레벨: 4a — selftest(inspect-batch 동거 판정) + 하네스(`forms-static` overlap-loops) + E2E-F6(무력화 사후 단언·독립 관측) / 4b — E2E-F10(혼합 fixture) + E2E-F3·F7

### F. 생성·검사·실행 파이프라인

### REQ-550 — 생성 라우팅
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given batch-map의 `form`, When `/bbtg:create`가 테스트 생성을 고름, Then 형태별 생성기(부록 B-4)로 라우팅되고 라우팅 표가 `commands/create.md`에 있다.
  - (b) Given 생성 결과, Then 각 테스트 클래스가 자기 형태의 기동·트리거·정지 헬퍼만 쓴다(check-test-code 규칙으로 검사).
- 검증 레벨: 하네스 + E2E-F2·F3·F5·F6·F7·F8·F9

### REQ-551 — 실행 라우팅
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 새 형태의 생성 테스트, Then 클래스명 접미사가 형태별 실행기 하나에 대응하고(접미사 집합은 부록 B-4에서 확정), `commands/run.md`의 라우팅 표가 그 접미사를 담는다. 기존 접미사의 라우팅은 바뀌지 않는다.
  - (b) Given 실행 결과, Then 1~3b와 같은 run record 형식(상태·소요·tid)을 남긴다.
- 검증 레벨: 하네스(라우팅 표 정합) + E2E-F2·F3·F5·F6·F7·F8·F9

### REQ-552 — 생성물 정적 검사
- 단계: 4a(a, b의 overlay, c) / 4b·4c(b의 즉시 실행·시계 이동 해제)
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 상주형 테스트, Then `check-test-code`가 정지(REQ-522)가 try-with-resources 자원으로 받거나 `finally`/teardown 경로의 `stop()`·`close()`로 실행되는지 검사하고, 둘 다 없으면 위반을 낸다.
  - (b) Given 즉시 실행·시계 이동·overlay 파일을 쓰는 테스트, Then 그 해제(원복·삭제)가 teardown에 있는지 검사하고, 없으면 위반을 낸다. 즉시 실행(agent) 설정과 시계 이동 설정은 런처만 만들고 지우며(테스트 소스가 직접 쓰면 R-F4 위반), 런처 정지는 R-F1이 강제한다.
  - (c) [4a] Given batch·scheduled 프로필의 생성된 테스트나 setup SQL에 작은따옴표로 감싼 플레이스홀더(`'${KEY}'`·`'…${KEY}…'`)가 있음, Then `check-test-code`가 `[SQL1]` 위반을 보고한다. 따옴표 없는 `${KEY}`·주석 안의 플레이스홀더·http 프로필은 위반이 아니다.
- 검증 레벨: 하네스(check-test-code 양성·음성) + selftest(`REQ-552c`)

### REQ-553 — 실패 분류 일관성
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 형태와 상관없이, Then 실패가 1~3b와 같은 범주(SUT 결함 / 환경 / 시한 초과)로 분류되고, REQ-520d·e와 REQ-536의 분류가 이 범주를 따른다.
- 검증 레벨: E2E-F2~F9

### G. 확장 구조

### REQ-580 — 형태 레지스트리와 추가 지침
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given 문서 `docs/batch-forms.md`, Then 새 형태를 추가할 때 고칠 위치(탐지기·판정·컨테이너화·생성 템플릿·실행기·fixture·E2E)와 검증 명령이 적혀 있다.
  - (b) Given 형태별 사실(탐지 패턴·트리거 수단·설정 주입 수단·kind), Then 형태 레지스트리 한 곳에 모여 있고, lint가 판정·실행기 코드에서 형태별 리터럴(예: `CommandLineJobRunner`, `StdSchedulerFactory`, `cron4j`)을 찾으면 실패한다(3b 격리 lint와 같은 방식).
- 검증 레벨: selftest(lint) + E2E-F12

### REQ-581 — 런타임·버전 어댑터 구조
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given lint, Then 금지 토큰을 Boot 로더·패키징 리터럴(`BOOT-INF` 등)과 `javax.`/`jakarta.` 접두로 한정해, 이 리터럴이 런타임 어댑터 모듈 밖에 없음을 검사한다. Spring Batch API 이름(`JobBuilderFactory`/`JobBuilder` 등)은 1차 탐지기 소유이므로 금지 토큰이 아니다.
  - (b) Given 가짜 런타임 어댑터 하나를 레지스트리에 추가하는 selftest, Then 판정·실행기 코드를 고치지 않고 그 어댑터가 선택된다.
- 검증 레벨: selftest

### REQ-585 — Java 11 / Spring 5 지원
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Java 11 + Spring 5.3 비 Boot F2(`tests/variants/spring5-batch-plain`, Batch 4.3)·F3(`tests/variants/spring5-quartz-plain`, Quartz 2.3) fixture, When forms 하네스의 `case_f2`·`case_f3`를 그 fixture로 실행하면(E2E-V2), Then E2E-F2·F3와 같은 단언이 모두 통과하고 runtime.json의 `java_release=11`, `runtime_image=eclipse-temurin:11-jre`, 런타임 어댑터 id `spring5`가 기록된다.
- 검증 레벨: E2E

### REQ-586 — Boot 2 / Batch 4 지원
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Boot 2.7 + Batch 4.3 + Java 8 F1 fixture(`tests/variants/springboot2-batch`, `springboot-batch`와 같은 잡·기대값), When `tests/e2e/batch/run_e2e.py --all --fixture tests/variants/springboot2-batch`를 실행하면(E2E-V1), Then batch `--all`과 같은 단언 집합이 모두 통과한다. 잡 실행 인자는 `--spring.batch.job.names=<name>`이다.
  - (d) Given Boot 2·3과 Spring 5·6 버전 관문, Then Boot 2.7 pom → `boot2`만(동점 없음), Boot 3 → `boot3`, 버전 불명 → `boot3` + `boot_version_unknown`(Spring 5/6/불명 → `spring5`/`spring6`/`runtime_unknown: spring version`)이고, override 템플릿이 Spring 5.3·6.1 양쪽에서 컴파일·no-op 동작한다(selftest).
  - (b) Given Boot 2.7 + Java 8 `@Scheduled` fixture(`tests/variants/springboot2-scheduled`, `springboot-scheduled` 이식), When `tests/e2e/scheduled/run_e2e.py --all --fixture tests/variants/springboot2-scheduled`를 실행하면(E2E-V8), Then scheduled `--all`과 같은 단언 집합이 모두 통과한다.
  - (c) Given Boot 2 앱, When `run-listener-tests`를 실행하면, Then `warnings`에 `unverified_runtime: boot2`가 남고, `run-dbjob-tests`는 지금처럼 `runtime_boot_majors` 사유로 막는다(selftest).
- 검증 레벨: E2E + selftest

### REQ-587 — Gradle 빌드 지원
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Gradle로 빌드하는 비 Boot F2(`tests/variants/gradle-batch-plain`)·F8(`tests/variants/gradle-java-executor`) fixture(Maven 기준 fixture와 같은 소스), When forms 하네스의 `case_f2`·`case_f8`을 그 fixture로 실행하면(E2E-V3), Then E2E-F2·F8과 같은 단언이 통과하고, runtime.json이 `build=gradle`·`strategy=copy_dependencies`이며, `build/bbtg-lib`의 jar **artifactId 집합**이 Maven 기준 fixture의 `target/bbtg-lib`와 같다(Gradle 충돌 해소로 버전이 다를 수 있어 버전 차이는 보고만 한다 — 4d 계획 R-25).
  - (b) Given Gradle 프로젝트, When classpath를 수집하면, Then SUT 빌드 파일을 고치지 않고 bbtg init script(`--init-script`)로 `bbtgCopyRuntimeLibs`를 실행한다(selftest: argv 고정 + 빌드 파일 해시 불변).
- 검증 레벨: E2E + selftest

### REQ-588 — Java 8 지원
- 단계: 4d
- 유형: Functional / 우선순위: Must(4c까지 Won't — 4d에서 사용자 지시로 범위 편입, 2026-11-14)
- 수용기준:
  - (a) Given Java 8 fixture(`springboot2-batch`·`springboot2-scheduled`·`legacy-ant`·`legacy-eclipse`), When 각 E2E(V1·V8·V5·V6)를 실행하면, Then 생성 테스트와 지원 클래스가 SUT의 Java 8 수준(Maven `release 8`, bbtg 실행기 `--release 8`)으로 컴파일되고 모두 green이며, SUT 컨테이너는 `eclipse-temurin:8-jre`에서 돈다.
  - (b) Given Java 8 JVM에서 도는 F9 cron4j 앱(`legacy-ant`), When agent fire 경로로 실행하면(E2E-V5), Then Java 8 JVM의 `BBTG_AGENT ready version=… sites=… clock=…` 신호가 run record에 남고(`clock`은 batch-map `agent.clock`이 있으면 `yes`, 없으면 `no` — cron4j F9는 시계 이동을 쓰지 않으므로 `no`), 테스트가 green이다. (4d 정오: 초안의 "`clock=yes`"는 4c 설계상 시계 이동이 `hand_rolled` F9에만 쓰인다는 점과 맞지 않았다. Java 8 JVM에서 시계 이동 경로를 E2E로 도는 fixture는 없다 — 알려진 공백.)
- 검증 레벨: E2E

### REQ-589 — 멀티 모듈·비표준 소스 루트
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Maven 멀티 모듈 프로젝트(`tests/variants/multimodule`, `<modules>` = common·batch-app·cron-app), When `inspect-batch --list`를 실행하면, Then batch-app의 F2와 cron-app의 F9 엔트리가 각자 `module`(`batch-app`·`cron-app`)과 함께 나오고, 집계 모듈과 엔트리 없는 `common`은 엔트리를 내지 않으며, `prepare-test-env --module <m>` → 실행으로 두 모듈의 테스트가 각각 green이다(E2E-V4).
  - (b) Given 같은 구조의 Gradle 멀티 모듈(`tests/variants/multimodule-gradle`, `settings.gradle` include), Then (a)와 같은 엔트리·green이 나온다(E2E-V4).
  - (c) Given 비표준 소스 루트(Maven `<sourceDirectory>src/java</sourceDirectory>`, Eclipse `.classpath` `src`), When 탐지·계획(`plan-tests`·`derive-test-data`·`scan-test-assets`에 `--layout`)·실행하면, Then 그 루트의 엔트리가 탐지·계획되고 테스트가 green이며 JaCoCo 리포트가 모듈 클래스 디렉터리로 만들어진다(E2E-V4·V6). `--layout`이 없으면 이 도구들의 동작은 4c와 같다(하네스). 기존 단일 모듈 fixture는 모두 `modules == [{path: "."…}]`로 판정된다(하네스).
- 검증 레벨: E2E + 하네스

### REQ-597 — Ant 빌드 지원
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Ant `build.xml` + `lib/*.jar` + `.classpath`가 함께 있는 plain Java 8 fixture(`tests/variants/legacy-ant`, F8 Timer·F9 cron4j), When 파이프라인 전체를 실행하면(E2E-V5), Then build=ant로 판정되고(`.classpath` 공존에도 Ant 우선), bbtg가 호스트 Ant로 `<jar>`에 닿는 대상을 실행하며, 생성 테스트가 `bbtg-test/java`에서 green이다.
  - (b) Given `build.xml` 정적 해석, Then 속성 불변 규칙·`<import>`·`depends` 폐포·대상 선택 5분기·빌드 후 fileset glob·미해석 속성 사유를 selftest가 각각 검증한다.
  - (c) Given 대상이 모호하거나 Ant 실행 파일이 없음, Then 각각 `build_unsupported: ant target ambiguous (candidates: …; use --ant-target)`·`build_unsupported: ant not found …`이다(E2E-V7·selftest).
- 검증 레벨: E2E + selftest

### REQ-598 — Eclipse 프로젝트(빌드 도구 없음) 지원
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `.classpath`(`src` 루트, `lib/*.jar`, `JavaSE-1.8`)와 `.settings` 인코딩(MS949 파일 1개 포함)만 있는 Spring 5 비 Boot fixture(`tests/variants/legacy-eclipse`, F2·F9 one_shot), When 파이프라인 전체를 실행하면(E2E-V6), Then build=eclipse로 판정되고, bbtg가 `<module>/.bbtg/build/classes`로 컴파일하며(IDE `output` 디렉터리 불변), 테스트가 green이다.
  - (b) Given `.classpath` 항목 종류별 처리(4d spec §4.4 표 11행), Then selftest가 각 행을 검증한다.
  - (c) Given `var` 항목이 있는 변형, When `--eclipse-var` 없이 판정하면, Then `build_unsupported: eclipse classpath variable <NAME>`이고, 매핑을 주면 green이다(E2E-V6).
- 검증 레벨: E2E + selftest

### REQ-599 — 빌드 판정·빌드 어댑터·lint
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 판정 우선순위(`--build` → Gradle → Maven → Ant → Eclipse), Then selftest가 표의 각 조합을 검증하고, pom과 gradle이 함께 있으면 경고 `build_ambiguous`와 함께 gradle, 빌드 파일이 없으면 `build_unsupported: no build file`이다(E2E-V7).
  - (b) Given 빌드 lint, Then 빌드 도구 리터럴(4d spec §3.2 목록)이 `common_lib/build_adapters/` 밖의 배치 파이프라인 파일에 없고, 가짜 빌드 어댑터를 레지스트리에 추가하면 실행기 코드를 고치지 않고 선택된다(selftest).
  - (c) Given 기존 Maven 단일 모듈 Boot·비 Boot fixture, When 새 빌드 어댑터로 패키징·테스트 명령을 만들면(`--test-task`·`--test-cmd`·프로필·태그·빈 테스트 감지 포함), Then argv와 동작이 4c와 바이트 단위로 같다(selftest). HTTP 파이프라인의 `coverage_tools.detect_build_system`·`build_test_command` 동작은 바뀌지 않는다(하네스).
  - (d) Given 모든 BuildStep, Then DB 비밀번호가 argv에 없고 env로만 전달된다(selftest).
- 검증 레벨: selftest + 하네스 + E2E

### REQ-600 — Java 수준 판정·런타임 이미지·agent/override release
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 빌드별 Java 수준 증거(4d spec §6.1 표), Then 모듈 단위로 판정되고(`"1.8"`→8), runtime.json에 `java_release`와 `runtime_image = eclipse-temurin:<lts>-jre`(lts ∈ 8/11/17/21)가 기록된다. golden 대상 fixture 11종과 `springboot-jpa`는 17·`eclipse-temurin:17-jre`(렌더 Docker 파일 golden 불변), `spring-mybatis`는 11이다. Java 21 fixture(`gradle-java-executor`)는 `eclipse-temurin:21-jre`에서 green이다(E2E-V3).
  - (b) Given 증거가 없는 모듈, Then `java_level_unknown: <module>`이고 `--java-release N`이면 그 값과 근거 `user_flag`로 supported다. 8 미만·21 초과는 `java_level_unsupported:`다. 도구 JDK 메이저가 `max(17, java_release)` 미만이면 `build_unsupported: tool JDK …`이고, "빌드 JDK 8 + 도구 JDK 17" 조합에서 Boot 2 Java 8이 override 빌드까지 도달한다(E2E-V7·selftest).
  - (c) Given bbtg agent 빌드, Then 모든 class 파일 major version이 52(Java 8)이고, override 소스는 SUT `java_release`로 컴파일된다(selftest + E2E-V5).
- 검증 레벨: selftest + E2E

### REQ-601 — 지원 클래스 Java 8 호환과 수준별 정적 검사
- 단계: 4d
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given SUT 테스트 소스로 복사되는 지원 클래스 전부와 override 템플릿·agent 소스, When `javac --release 8`로 컴파일하면(override는 Spring 5·6 양쪽), Then 오류가 0이다(selftest). 템플릿 원본에 4d spec §10.3 금지 토큰(`java_release=8`)이 0건이다(lint).
  - (b) Given 변환된 지원 클래스, Then 기존 지원 클래스 동작 selftest가 모두 통과하고 JDK 8 런타임에서도 통과한다(JDK 8이 없으면 SKIP을 명시, SKIP은 green으로 세지 않으므로 4d 최종 회귀는 JDK 8 있는 환경에서 실행). 지원 클래스 버전 표식이 올라가 옛 복사본은 stale(exit 3)로 판정된다.
  - (c) Given 대상 모듈 `java_release`, When `check-test-code`가 생성 테스트를 검사하면, Then 수준별 금지 토큰(4d spec §10.3 표, 주석·문자열 제외)마다 ERROR를 내고, Dockerfile `FROM`이 `runtime_image`와 다르거나 테스트 파일이 `test_source_root` 밖이면 ERROR를 낸다(selftest 표 행마다 양성·음성).
- 검증 레벨: selftest

### REQ-602 — Ant·Eclipse 테스트 실행기
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given Ant·Eclipse 모듈, When 실행기(run-*)가 테스트를 돌리면, Then `bbtg-test/java`를 `javac --release N`으로 컴파일하고 JUnit Platform Console Standalone으로 실행하며, 결과가 클래스별 `TEST-<FQN>.xml`(surefire 파서 호환)로 정규화된다. 실행 classpath는 선언 순서를 보존한 명시적 `-cp`다(E2E-V5·V6 + selftest: 순서·동명 jar·클래스 디렉터리).
  - (b) Given 테스트 의존 좌표 목록, Then 단일 출처 `common_lib/test_compat.py`(inspect-stack도 사용, `"1.8"`→8 행)에서 오고(selftest), 캐시는 잠금·검증·완료 표식으로 동시 실행에 안전하며(selftest: 두 프로세스 동시·손상 캐시 복구), 호스트 `mvn`이 없고 `--test-lib-dir`도 없으면 `build_unsupported: test libraries unavailable …`이다.
  - (c) Given 실패 테스트와 컴파일 실패, Then 종료 코드가 각각 1과 2(`build_failed:`)다(selftest).
- 검증 레벨: E2E + selftest

### REQ-603 — Batch 4 메타 스키마 방언
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given `BATCH_JOB_EXECUTION_PARAMS` 컬럼(Java 쪽은 JDBC `DatabaseMetaData`로 읽어 MySQL·MariaDB·PostgreSQL 모두, `probe_forms`는 MySQL·MariaDB), When `BatchMeta`·`BatchLauncher`·`probe_forms`가 실행 기록을 조회하면, Then `PARAMETER_NAME`이면 Batch 5 쿼리, `KEY_NAME`이면 Batch 4 쿼리(`KEY_NAME`·`STRING_VAL`), 둘 다 없으면 `batch meta schema unrecognized` 단언 실패다(selftest 3분기 각각, E2E-V1·V6에서 Batch 4 green).
  - (b) Given Batch 4 `JobBuilderFactory.get("<name>")`·`StepBuilderFactory.get("<name>")` 잡, When `inspect-batch`가 탐지하면, Then Batch 5 `new JobBuilder("<name>", repo)`와 같은 엔트리가 나오고 "JobBuilderFactory 미지원" 경고가 없다(selftest + E2E-V1).
- 검증 레벨: selftest + E2E

### REQ-604 — 실행 대상 모듈 선택
- 단계: 4d
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given 배치 엔트리가 둘 이상의 모듈에 있는 프로젝트, When `prepare-test-env`를 `--module` 없이 실행하면, Then 후보 모듈 목록을 담은 오류로 멈춘다(E2E-V4).
  - (b) Given `--module <path>`, Then runtime.json `module`·Dockerfile COPY 원본 접두(context·Dockerfile 위치는 불변)·생성 테스트 위치(`test_source_root`)·패키징 argv(Maven `-pl <M> -am`, Gradle `:<M>:`)가 그 모듈을 가리킨다(selftest + E2E-V4).
- 검증 레벨: E2E + selftest

### REQ-605 — variants 시간 예산
- 단계: 4d
- 유형: Non-functional / 우선순위: Should
- 수용기준:
  - (a) Given `tests/e2e/variants/run_e2e.py --all`(E2E-V1~V8), Then 총 소요가 5400초 이하다. 근거: V1(batch `--all` 실측 1266초)·V8(scheduled 실측 1246초) + 나머지 6케이스.
- 검증 레벨: E2E

### REQ-606 — README 지원 빌드·버전 표
- 단계: 4d
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given README KO/EN, Then "지원 빌드·버전" 표(행 = 빌드 4종 × 런타임 어댑터(Boot 2·Boot 3·Spring 5·Spring 6·plain Java) × Java 수준, 상태 `지원`·`지원(미검증)`·`미지원(<이유>)`과 근거)가 있고 두 표의 셀이 같으며, `지원` 셀은 그 조합을 실제로 돌리는 E2E가 있는 셀과 정확히 같다(4d 계획 R-26, 하네스 docs 대조). 한계 절에 Ant 호스트 요구, Eclipse 매핑 플래그, Boot+Ant·Eclipse 미지원, HTTP 파이프라인 범위가 적혀 있다.
- 검증 레벨: 하네스

### H. 문서·회귀·비기능

### REQ-570 — README 지원 형태 표
- 단계: 4a
- 유형: Functional / 우선순위: Must
- 수용기준:
  - (a) Given README KO/EN, Then F1~F9 지원 표(형태·runtime·트리거 수단·격리 모드·한계)가 있고, 두 표의 형태 코드·runtime·격리 모드 셀이 같다.
  - (b) Given 스킬 수·버전·하네스 케이스 수·selftest 스위트 수, Then README·`plugin.json`·CI 주석·각 E2E docs_check 기대값이 서로 같다. 기대 수치는 설계 확정 후 이 명세에 채운다. 4b: plugin 1.7.0, 스킬 29, selftest 스위트 21, 하네스 케이스 수는 4b 계획 확정값(`tests/expected_counts.py` 한 곳에 둔다). 4c: plugin 1.8.0, 수치는 4c 계획 확정값이며, README fixture 표는 `FIXTURES` 단언(E2E-F12)과 일치해야 한다(`java-cron-main` 포함). 4d: plugin 1.9.0, 하네스 241케이스, selftest 21스위트, 스킬 29개, README fixture 표에 `variants/*` 10행.
- 검증 레벨: E2E-F12

### REQ-571 — 형태별 예제
- 단계: 4a(F2·F6a) / 4b·4c(나머지 형태)
- 유형: Functional / 우선순위: Should
- 수용기준:
  - (a) Given `examples/forms/<F코드>/`, Then 생성기를 실제로 돌린 고정 산출물이 신규 형태마다 있고 `check-test-code`를 통과한다.
- 검증 레벨: E2E-F11

### REQ-590 — 1차 회귀
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준: (a) Given 4차 변경 후, Then `tests/e2e/batch/run_e2e.py --all`이 통과한다.
- 검증 레벨: E2E

### REQ-591 — 2차 회귀
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준: (a) Then `tests/e2e/scheduled/run_e2e.py --all`이 통과한다.
- 검증 레벨: E2E

### REQ-592 — 3a 회귀
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준: (a) Then `tests/e2e/listener/run_e2e.py --all`이 통과한다.
- 검증 레벨: E2E

### REQ-593 — 3b 회귀
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준: (a) Then `tests/e2e/dbjob/run_e2e.py --all`이 통과한다.
- 검증 레벨: E2E

### REQ-594 — 기존 판정 불변
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given 기존 fixture(`springboot-batch`·`springboot-scheduled`·`springboot-listener`·`springboot-dbjob`), Then 4차 전후 batch-map에서 이 명세가 추가한 필드(`runtime`, `runtime_evidence`, `form`, `lifecycle`, `effects`, `readiness`, `overrides[].via`, `observe`, `cohabitants_uncontrolled`, 4d: 엔트리 `module`(값 `"."`), `inspect-batch --list` 최상위 `build`·`modules` — prepare-test-env runtime 객체는 `build_evidence`·`modules`·`module`·`java_release`·`java_release_source`·`runtime_image`·`app_artifact` 7종, Boot 출력 `project` 객체는 `java_release`·`runtime_image` 2종(4d 계획 R-18, 정본 `prepare-test-env/cli.py`의 `RUNTIME_FIELDS_4D`·`PROJECT_FIELDS_4D`))를 빼면 나머지가 같다.
  - (b) Given 같은 비교, Then `trigger.kind`·격리 모드·`generation`·사유 값이 하나도 바뀌지 않았음을 별도로 단언한다.
- 검증 레벨: 하네스(골든 비교)

### REQ-595 — 누수 0
- 단계: 4a
- 유형: Non-functional / 우선순위: Must
- 수용기준:
  - (a) Given 4차 E2E `--all`과 회귀 실행이 기록한 RUN_ID 집합, Then 그 RUN_ID의 컨테이너·compose 프로젝트·스키마·SUT 프로세스·overlay 파일이 0이다.
- 검증 레벨: E2E

### REQ-596 — 시간 예산
- 단계: 4a
- 유형: Non-functional / 우선순위: Should
- 수용기준:
  - (a) Given `tests/e2e/forms/run_e2e.py --all`(E2E-F1~F12만, 회귀 제외), Then 총 소요가 1800초 이하다. 근거는 3b `--all` 실측 850~880초(케이스 16개)이고, 4차는 fixture 8종·케이스 12개에 상주형 W_R 대기가 더해진다. 회귀 4종은 각자의 예산을 따로 적용한다.
- 검증 레벨: E2E

## 추적 매트릭스

| REQ-ID | 요구사항 | 수용 테스트 | Level | 단계 | Status |
|--------|----------|-------------|-------|--------|
| REQ-501 | 런타임 유형 판정 | 4a: 하네스 inspect-batch(forms-plain-list)·(resident-list)·(forms-static); selftest `REQ-501d: …`(common_lib·inspect-batch), `REQ-501c: 진입점 없는 plain 앱 → exit 2 + runtime=plain`; E2E-F1 "spring-batch-plain F2 rows"·"springboot-resident F6a rows"·"plain-java runtime=plain" | 하네스·E2E | 4a | 🟢 green (4a) |
| REQ-502 | 형태 코드 기록 | 4a: 하네스 inspect-batch(forms-plain-list)·(resident-list)·(forms-static); selftest `REQ-502a·REQ-513b: form/lifecycle 매핑 9종`·`REQ-502c: …`·`REQ-505a·REQ-502b: --list — F6a 3 + F6b 1`; E2E-F1 "<fixture> form/lifecycle/runtime" / 4b((b) forms-mixed): 하네스 inspect-batch(mix-list)·(mix-cleanup)·(mix-stats); E2E-F1 "forms-mixed runtime/form/kind/trigger.kind/sched_name/injection.mode/readiness.kind + distinct file_stem"; E2E-F10 "forms-mixed verdicts: …" / 4c((c)): 하네스 inspect-batch(jcm-ce-list); selftest `REQ-502c: CronExpression loop in spring runtime → one unknown row with form_unknown: spring CronExpression self-scheduling loop`·`REQ-502c: CronExpression without a sleeping loop → no row (rc 2, no entry points)`(inspect-batch); E2E-F1 "java-cron-main cron-expression rows (runtime/form + reasons ['form_unknown: spring CronExpression self-scheduling loop'])"; E2E-F9-STATIC "cron-expression → runtime spring, form unknown" | 하네스·E2E | 4a((b)·(c)는 4a fixture로) / 4b((b) forms-mixed) / 4c((c) CronExpression) | 🟢 green (4a·4b·4c) |
| REQ-503 | 미지원 판정 명시 | 4a: selftest `REQ-503b: 4차 사유 접두 닫힌 집합`·`REQ-503a: …`(inspect-batch·common_lib·run-batch-job·prepare-test-env)·`REQ-503c: unsupported 진입점 → 케이스 없이 건너뜀`(plan-tests); 하네스 inspect-batch(forms-static)·(forms-fixed); E2E-F1 "forms-static unsupported reasons" | selftest·하네스·E2E | 4a | 🟢 green (4a) |
| REQ-504 | 비 Boot 설정 출처 | 4a(a·b·c·d1·e1): selftest `REQ-504a`·`504b`·`504c`·`504d1`·`504e1: …`(common_lib config_sources); 하네스 inspect-batch(forms-settle)·(forms-archive)·(forms-legacy); E2E-F1 "spring-batch-plain F2 rows" / 4b(d2·e2): selftest `REQ-504d2: quartz.properties keys → via overlay_file`(inspect-batch), `REQ-504d2: role_of — Quartz-managed DataSource keys are DB roles, not base_url`·`REQ-504e2: System.getenv source → via env`·`REQ-504e2: sysenv via env on spring·boot adapters`(common_lib); 하네스 inspect-batch(jq-ledger)·(jx-main2); E2E-F1 "java-quartz …"·"java-executor …"; E2E-F5 "heartbeat/ledger analyzed; ledger overrides via=overlay_file (quartz-jdbc.properties)" | 하네스 | 4a(a·b·c·d1·e1) / 4b(d2·e2) | 🟢 green (4a·4b) |
| REQ-505 | kind 확장 | 4a(batch_job·runner·resident_loop): selftest `REQ-505b: resident_loop → StartMethod(role=resident) …`(common_lib)과 plan-tests·dependency-map·scan-test-assets·derive-test-data의 `REQ-505b: …`; 하네스 plan-tests(resident)·dependency-map(resident); E2E-F1 / 4b(executor_task·비 Boot quartz_job): selftest `REQ-505a: F3/F5/F7/F8 registered (kind, runtime)`·`REQ-505b: executor_task → StartMethod(task.runnable, role=resident) + 저장 file_stem·pascal_name`·`REQ-505b: non-Boot quartz_job → StartMethod(job_class#execute, role=quartz) …`(common_lib), `REQ-505b: executor_task externalized → executorProperty_<runnable method> + periodShrink_<m> …`(plan-tests), `REQ-505b: executor_task → 저장 file_stem 의 dependency-map·batch-map, …`(derive-test-data); 하네스 inspect-batch(sqp-list)·(jq-list)·(sbx-list)·(jx-list), dependency-map(jx-main3), derive-test-data(jx-main3), plan-tests(jx-main3); E2E-F1 신규 fixture 5종 행 / 4c(cron_main): selftest `REQ-505a: F9 registered Form(cron_main, per_entry, scheduled, (plain,))`·`REQ-505b: cron_main resident → StartMethod(role=resident); one_shot → role=runner; stored file_stem/pascal_name`(common_lib), `REQ-505b: cron_main (batch one_shot · scheduled resident) → 저장 file_stem 산출물·루트 라벨 [CronMain]·batch-map 테이블 노드`·`REQ-505b: cron_main without dependency-map → batch-map tables only (CLI json, exit 0, cohabitant tables excluded)`; 하네스 dependency-map(jcm-os-export)·derive-test-data(jcm-cu-settle)·plan-tests(jcm-cu-settle)·(jcm-os-export)·(jcm-os-mode-mismatch); E2E-F1 "java-cron-main <app> rows (runtime/form/kind/scheduler/lifecycle/trigger.kind/injection.mode/readiness.kind) + distinct file_stem per app"(cron-utils·cron4j·hand-rolled·hand-rolled-config·one-shot) | selftest·하네스 | 4a(kind: batch_job·runner·resident_loop) / 4b(executor_task·비 Boot quartz_job) / 4c(cron_main) | 🟢 green (4a·4b·4c) |
| REQ-510 | F2 탐지 | 4a: 하네스 inspect-batch(forms-settle)·(forms-archive)·(forms-fixed)·(forms-static — (d) job-operator `form_unknown:`); selftest `REQ-510a`~`510c: …`(inspect-batch), (d)는 `REQ-503a: job-operator → form_unknown:`(inspect-batch), `REQ-510b: XML Job(F2) source_file → 형제 src/main/java …`(plan-tests); E2E-F1, E2E-F2 | 하네스·E2E | 4a | 🟢 green (4a) |
| REQ-511 | F3 탐지 | 하네스 inspect-batch(sqp-list)·(sqp-settle)·(sqp-archive)·(sqp-purge)·(sqp-schedA)·(sqp-schedB)·(forms-static); selftest `REQ-511a: JavaConfig SchedulerFactoryBean/JobDetailFactoryBean/CronTriggerFactoryBean → job/trigger/cron`·`REQ-511b: XML beans → same fields as JavaConfig`·`REQ-511c: configLocation JobStoreTX → quartz.jdbc`·`REQ-511c: tablePrefix APP_ → trigger_unavailable:`·`REQ-511d: same JobKey in two schedulers → distinct name/file_stem/pascal_name`·`REQ-511d: non-literal scheduler name → quartz_sched_ambiguous:`(inspect-batch), `REQ-511d: merge_spring order (schedulerName > instanceName > bean name)`(common_lib); E2E-F1 "spring-quartz-plain runtime/form/kind/…"·"forms-static 4b apps unsupported reasons"; E2E-F3 "five entry points analyzed; test classes from batch-map pascal_name" | 하네스·E2E | 4b | 🟢 green (4b) |
| REQ-512 | F5 탐지 | 하네스 inspect-batch(jq-list)·(jq-heartbeat)·(jq-ledger); selftest `REQ-512a: StdSchedulerFactory + JobBuilder/TriggerBuilder → plain F5 entry`·`REQ-512a: start() before scheduleJob still detected`·`REQ-512b: quartz.properties absent → DefaultQuartzScheduler ram`(inspect-batch), `REQ-512b: quartz_props key missing → QuartzScheduler`(common_lib); E2E-F1 "java-quartz …"·"forms-static quartz-default-file (DefaultQuartzScheduler, ram) / …"; E2E-F5 "heartbeatJob agent green (start() before scheduleJob)" | 하네스·E2E | 4b | 🟢 green (4b) |
| REQ-513 | F6a 탐지 | 4a: 하네스 inspect-batch(resident-heartbeat)·(resident-outbox)·(resident-metrics)·(forms-static); selftest `REQ-513a`~`513e: …`(inspect-batch — `REQ-513c` 깊은 헬퍼 Runner, 차단 그래프 S-I4 사례); E2E-F1 "springboot-resident F6a rows" | 하네스·E2E | 4a | 🟢 green (4a) |
| REQ-514 | F7 탐지 | 하네스 inspect-batch(sbx-list)·(sbx-poll)·(sbx-audit)·(sbx-report)·(sbx-metrics)·(sbx-tick); selftest `REQ-514a: STPE schedule*/fixed-rate/fixed-delay → site, delay, period, unit`·`REQ-514b: Timer schedule/scheduleAtFixedRate (long and Date forms)`·`REQ-514c: TaskScheduler.schedule(CronTrigger) and SchedulingConfigurer externalized; configurer hardcoded → trigger_unavailable:`·`REQ-514c: registration inside lambda → trigger_unavailable:`·`REQ-514d: @Value and Environment.getProperty sources → cli_arg`·`REQ-514e: effects from lambda, method ref and TimerTask subclass (…)`(inspect-batch); E2E-F1 "springboot-executor …"; E2E-F7 "four supported F7 entry points analyzed"·"TickConfig hardcoded SchedulingConfigurer → trigger_unavailable: in batch-map" | 하네스·E2E | 4b | 🟢 green (4b) |
| REQ-515 | F8 탐지 | 하네스 inspect-batch(jx-list)·(jx-main1)~(jx-main7)·(jx-ignore); selftest `REQ-515a: chained call site line = method token line`·`REQ-515a: plain main registrations (7 sites) → distinct name/file_stem/pascal_name`·`REQ-515b: getProperty/getenv/Properties sources → jvm_sysprop/env/overlay_file`(inspect-batch), `REQ-515b: trace Long.getLong / Integer.getInteger / …`(common_lib); E2E-F1 "java-executor …"; E2E-F8 "eight entry points analyzed; schedule via jvm_sysprop/env/overlay_file for @1/@2/@3" | 하네스·E2E | 4b | 🟢 green (4b) |
| REQ-516 | F9 탐지 | 하네스 inspect-batch(jcm-cu-list)·(jcm-cu-report)·(jcm-cu-settle)·(jcm-c4j-list)·(jcm-c4j-archive)·(jcm-c4j-purge)·(jcm-hr-list)·(jcm-hr-close)·(jcm-hrc-close)·(jcm-os-list)·(jcm-os-export)·(jcm-ce-list)·(jcm-cx-list), prepare-test-env(jcm-cu)·(jcm-hr)·(jcm-hrc)·(jcm-os); selftest `REQ-516a: cron-utils forCron+parse loop → cron expr, dialect unix/quartz/spring/cron4j from CronType, scheduler cron-utils`·`REQ-516b: cron4j schedule(String, Runnable\|Task) → expr, job run/execute, site = schedule line`·`REQ-516c: hand_rolled LocalTime/LocalDateTime/ZonedDateTime/Instant/currentTimeMillis/Calendar/new Date comparisons → …`·`REQ-516d: one_shot System.exit literal mapping + normal return 0 + uncaught 1`·`REQ-516d: mains that start F5/F8/F9 schedulers, threads or block (join/await) are not one_shot`·`REQ-516d: java-quartz/java-executor/forms-static plain apps → no cron_main rows`·`REQ-516e: effects of job body (3 levels same class + static helper)`(inspect-batch), `REQ-516f: cronutils site id = cronutils:<Simple>#<method>:<line>@<sha1(whitespace-normalized expr)[:8]>`·`REQ-516f: cron4j same (class,method,line) → duplicate site`(common_lib); E2E-F1 "java-cron-main <app> rows (…) + distinct file_stem per app"(cron-utils·cron4j·hand-rolled·hand-rolled-config·one-shot)·"java-cron-main cron-unsupported rows (…)"; E2E-F9-<CU·C4J·HR·HRC> "<app> entry points analyzed with --fire-lead 10; test classes from batch-map pascal_name"; E2E-F9-STATIC "cron-unsupported → 2 trigger_unavailable rows" | 하네스·E2E | 4c | 🟢 green (4c) |
| REQ-526 | 비 Boot 컨테이너화 | 4a: 하네스 prepare-test-env(forms-plain)·(forms-golden); selftest `REQ-526a`~`526d: …`(prepare-test-env·run-batch-job `forms_precheck`·프로브); E2E-F2 "prepare-test-env --resolve-classpath …"·"sandbox internal; TCP 1.1.1.1:443 fails …"·"F2b -Pshaded → runnable_jar, settle green" | 하네스·E2E | 4a | 🟢 green (4a) |
| REQ-520 | 비 Boot 기동·준비 판정 | selftest `REQ-520b: select priority marker>agent>port>db_write>log_literal`·`REQ-520c: no signal → None …`·`REQ-520b: corrupt readiness file → ReadinessConfigError …`(common_lib), `REQ-520b: corrupt readiness file → exit 2 …`·`REQ-520b: unknown selector → exit 2 …`·`REQ-520c: no readiness signal → readiness_unknown:`(inspect-batch), `REQ-520d: container exits before ready → SUT startup failed + 50-line tail`·`REQ-520e: hang → docker kill --signal=QUIT then SUT readiness timeout`·`REQ-520e: readiness timeout message keeps the 'Full thread dump' header …`·`REQ-520a: launcher logs the readiness kind it used on ready, …`(generate-scheduled-tests), `REQ-520a: non-Boot runtime.json missing → exit 3`(run-scheduled-job); E2E-F1 4b fixture 행(readiness.kind); E2E-F3 "launcher used batch-map readiness.kind per entry point"·"ReadinessTimeoutDiagnosticTest: …"·"StartupFailedDiagnosticTest: …"; E2E-F3·F5·F8 "prepare-test-env --resolve-classpath (runtime=…)" (F9 fixture의 준비 판정은 4c REQ-516·534와 함께) | 하네스·E2E | 4b | 🟢 green (4b) |
| REQ-521 | 설정 주입 선택 규칙 | 4a: 하네스 inspect-batch(forms-settle)·(forms-legacy); selftest `REQ-521a: role_of`·`REQ-521a: via 표 (spring 어댑터)`(common_lib), `REQ-521b`(runtime adapters); E2E-F1 / 4b(폴백): selftest `REQ-521: jvm_sysprop unverified + classpath file source → overlay retry → via_fallback_from recorded`·`REQ-521: sysprop-only source → no fallback`(run-batch-job), `REQ-521: local_override detected (…)`(common_lib), `REQ-521: F3 local override file → overlay_file (via_reason local_override)`(inspect-batch); E2E-F2 "forms-probe entries.strictExport = {verified:true, via:overlay_file, via_fallback_from:jvm_sysprop}"·"StrictExportBatchBlackBoxTest green (overlay_file fallback)"; E2E-F1 "forms-static quartz-default-file … / quartz-local-override (overlay_file, local_override)"; E2E-F8 "via jvm_sysprop/env/overlay_file tests green (Main#main@1..3)" | 하네스·E2E | 4a(4a 행) / 4b(`jvm_sysprop → overlay_file` 폴백) | 🟢 green (4a·4b) |
| REQ-523 | JVM 옵션 위치 | 4a: selftest `REQ-523a·b: -D 는 JaCoCo 뒤 JAVA_TOOL_OPTIONS 로 병합 …`·`REQ-523a: 공백 값 → IllegalArgumentException …`(run-batch-job), `REQ-523a: 허용 문자 밖 -D 값 → ProbeAbort …`(프로브); E2E-F2 "BatchLauncher-built command: -D only inside JAVA_TOOL_OPTIONS …"·"test DB password never in plain text …"·"JaCoCo exec created alongside -D props" | 하네스·E2E | 4a | 🟢 green (4a) |
| REQ-524 | overlay·env 주입 | 4a(a): selftest `REQ-524a: …`(run-batch-job overlay·`leak:true`, 프로브 overlay 삭제); E2E-F2 "legacyExport overlay dir removed" / 4b(b): selftest `REQ-524b: env override → -e NAME + child env`·`REQ-524b: forms marker without BBTG_SCHED_* env → IllegalStateException`·`SEC (fix wave F6): denylisted env override key … → IllegalArgumentException, no docker call, …`(generate-scheduled-tests), `REQ-524b: forms marker and secret env passed (secret not in argv)`(run-scheduled-job), `SEC parity: Java ENV_KEY_DENY_* == Python config_sources`·`SEC (Task 21 Minor #3): GLIBC_TUNABLES and MALLOC_* denied …`(common_lib); E2E-F8 "via jvm_sysprop/env/overlay_file tests green (Main#main@1..3)"; E2E-F5 "ledgerJob nudge green (via=overlay_file) + overlay dir removed" | E2E | 4a(a) / 4b(b) | 🟢 green (4a·4b) |
| REQ-525 | 설정 주입 실효 검증 | 4a(a·c·d): E2E-F2 "forms-probe verified …"·"strictExport supported with no reason on re-run --list (overlay fallback)"·"after rebuild, run-batch-job refuses stale forms-probe"·"all WireMock requests under /t/<tid>/"; E2E-F6 "effects only in test schemas …"·"independent: …"; selftest `REQ-525a`·`525c`·`525d: …`(run-batch-job 프로브·`forms_precheck`, inspect-batch 프로브 소비) / 4b(b): selftest `REQ-525b: assertFiredWithin pass/fail`·`REQ-525b(fix wave A): period override + 1 of 2 effects → 'override not effective: only 1 of 2 effects within 2s' (launcher-owned), stopped`(generate-scheduled-tests); E2E-F3 "settleJob override path green + assertFiredWithin inside test"; E2E-F8 "IgnoreMain (diagnostic): executorProperty_tick pass, periodShrink_tick fails with the launcher's 'override not effective: only N of M effects'" | E2E | 4a(a·c·d) / 4b(b) | 🟢 green (4a·4b) |
| REQ-522 | 상주 프로세스 정지 | 4a: selftest `REQ-522a`·`522b: …`(generate-scheduled-tests ResidentProbe, run-scheduled-job 라벨 범위 stop→rm); E2E-F6 "no RUN_ID container left, every run record STOPPED"·진단 테스트 2종 | E2E | 4a | 🟢 green (4a) |
| REQ-530 | F2 트리거 | 4a: E2E-F2 "F2 tests green (different mains on one batch service)"·"archiveJob failure scenario observes exit 1 + STATUS=FAILED" | E2E | 4a | 🟢 green (4a) |
| REQ-531 | Quartz F3·F5 트리거 | (a) selftest `REQ-531a: nudge 0 rows → 5 retries then AssertionError with row list`·`REQ-531a: nudge >1 rows → immediate AssertionError`·`REQ-531a: nudge UPDATE WHERE clause is exactly SCHED_NAME·group·name·WAITING (no tautology)`·`REQ-531a: original fire within window → nudge skipped + note`(generate-scheduled-tests); E2E-F3 "archiveJob nudge green + test uses firedTriggers(schedName) …"; E2E-F5 "ledgerJob nudge green (via=overlay_file) + overlay dir removed" · (b) selftest `REQ-531b: same SCHED_NAME + same datasource/prefix + same key → quartz_sched_ambiguous:`(inspect-batch); 하네스 inspect-batch(forms-static) · (c) E2E-F3 "schedA/schedB green; independent: nudge schedA only → report_a ≥ 1, report_b = 0"; selftest `REQ-531c: sharedStoreIsolation when another SCHED_NAME shares prefix`(plan-tests); 하네스 plan-tests(sqp-shared) · (d) selftest `REQ-531d: quartz fire works when start precedes scheduleJob (qa.fireMe==1)`·`REQ-531d: other scheduler with same JobKey untouched (qb.fireMe==0)`(run-scheduled-job); E2E-F3 "purgeJob agent green (hardcoded 0 0 3 * * ?) + 'BBTG_AGENT quartz sched=purgeScheduler action=fire …'"; E2E-F5 "heartbeatJob agent green (start() before scheduleJob)" · (e) selftest `REQ-531e: fireAt = now + fire_lead and ${FIRE_CRON_QUARTZ} substituted`·`REQ-531e: ready within 5s of fireAt → ready-too-close AssertionError`(generate-scheduled-tests); E2E-F3 "settleJob override path green + assertFiredWithin inside test" | E2E | 4b | 🟢 green (4b) |
| REQ-532 | F6a 관측 후 정지 | 4a: selftest `REQ-532a`~`532c: …`(generate-scheduled-tests·run-scheduled-job·plan-tests); E2E-F6 "build-override + probe-startup"·"three resident loops observed (+period shrink ≥2)"·`ResidentNotObservedDiagnosticTest` | E2E | 4a | 🟢 green (4a) |
| REQ-533 | F7·F8 트리거 | (a) selftest `REQ-533a: executorProperty expected — …`·`REQ-533a: periodShrink — 주기 재정의 창/4 ms, min_effects 2 (4a E-3)`(plan-tests); E2E-F7 "PollService override green + external call under /t/<tid>/poll"·"MetricsConfig (Environment.getProperty) override green"; E2E-F8 "via jvm_sysprop/env/overlay_file tests green (Main#main@1..3)" · (b) selftest `REQ-533b: STPE fire site runs immediately (r1>=1)`·`REQ-533b: Timer fixed-rate fire + period sign kept`·`REQ-533b: chained-call site line matches (r3>=2 with period_ms)`(run-scheduled-job), `REQ-533b: non-Boot agent target without applied within readiness.timeout_s → agent target not registered`(generate-scheduled-tests); E2E-F7 "AuditTimer agent green …"·"ReportScheduler (TaskScheduler hardcoded cron) agent green"; E2E-F8 "Main#main@4 agent Timer green …"·"all Main#main@1..7 tests green" · (c) E2E-F7 "AuditTimer agent green + independent: exactly 1 run of the 10-minute Timer in W_R=30s"; selftest `REQ-533c: concurrent registrations all fired (helper==16), applied once + count lines`(run-scheduled-job) | E2E | 4b | 🟢 green (4b) |
| REQ-534 | F9 트리거 | (a) E2E-F9-CU "cron-utils externalized/hardcoded tests green (ReportMainReportScheduledBlackBoxTest, ReportMainSettleScheduledBlackBoxTest)"·E2E-F9-C4J "cron4j externalized/hardcoded tests green (≥ 2 of the 3 supported entries)"; selftest `REQ-534a: unix DOM+DOW both restricted → OR semantics (vixie, cron-utils UNIX)`·`REQ-534a: cron4j DOM+DOW both restricted → AND (SchedulingPattern.match); one side * → that side only`(common_lib) · (b) E2E-F9-CU·C4J "hardcoded job with original period > W_R fires exactly once in window (independent: …)"·"infra up + run-scheduled-job --build-agent"; selftest `REQ-534b: CRONUTILS_FIRE_LEAD_MS equals Java CronControl constant (R-3)`·`REQ-534b: plan cronutils hardcoded target → cronutils_fire site with expr; cohabitant → cronutils_suppress`(common_lib) · (c) E2E-F9-HR "hand_rolled literal green (HrMainCloseScheduledBlackBoxTest clockShift_close)"·E2E-F9-HRC "hand_rolled config green (HrcMainCloseScheduledBlackBoxTest clockProperty_close)"; selftest `REQ-534c: ${FIRE_TIME} HH:mm (minute) / HH:mm:ss (second)`(generate-scheduled-tests)·`REQ-534c: clock.hardcoded observe.window_s = max(30, ceil(lead_eff/1000)+30)`(inspect-batch) · (d) E2E-F9-OS "run-batch-job --probe-forms: one_shot overrides verified (probe schema write or WireMock /t/<probe-tid>/ request)"·"one_shot green + exit code (run records 0/2); no BATCH_ tables in the live test schema (run record schema_tables); base schema unchanged"; selftest `REQ-534d: valid DB one-shot test (schema query assert, db_per_test, no lock) → no BB2/BB4`·`REQ-534d: BB2 count("POST", /t/ 경로)를 assert 인자로 직접 쓰면 통과`(check-test-code), `REQ-534d: cron_main batch-map 미검증 → 재실행 안내가 inspect-batch --cron-main <선택자> (--job 아님)`(run-batch-job); 하네스 plan-tests(jcm-os-export) · (e) E2E-F1 "java-cron-main cron-unsupported rows (…)"; E2E-F9-STATIC "cron-unsupported → 2 trigger_unavailable rows" | E2E | 4c | 🟢 green (4c) |
| REQ-537 | F9 하드코딩 시각 | (a) E2E-F9-HR "hand_rolled literal green (HrMainCloseScheduledBlackBoxTest clockShift_close)"; selftest `REQ-537a: clock_lead_ms max/min rules incl. too close to midnight`·`REQ-537a: clock_offset_ms parity table rows`·`REQ-537a: plan clock.hardcoded → clock block, sites empty, fires_target False`(common_lib) · (b) E2E-F9-HR "clock restored — heartbeat started_at within ±5min of real time (no agent)"; selftest `REQ-537b: shift lives only in the process — second JVM without agent sees real time`(run-scheduled-job) · (c) E2E-F9-HR "ClockNotEffectiveDiagnosticTest → 'clock shift not effective: no app-scope time read (scope=com.example.nothing)'"; selftest `REQ-537c: no shift line within readiness → 'clock shift not effective: agent shift signal missing'`·`REQ-537c: effect timeout without first_read → 'clock shift not effective: no app-scope time read (scope=com.example.hr)'`(generate-scheduled-tests) | E2E | 4c | 🟢 green (4c) |
| REQ-536 | 작업 실패 관측 | 4b(a·b·c): (a) E2E-F3 "settleJob failure scenario green (rollback, error row, no external call)"; E2E-F5 "ledgerJob failure scenario green"; selftest `REQ-536a: jobFailure — 입력 오류 표식 행, 대상 롤백, 오류 행 1, 외부 호출 0`(plan-tests) · (b) E2E-F8 "Main#main@5 STPE exception: control + failure scenario green"; selftest `REQ-536b: 대조군 — 표식 없음, 창 안 시도 기록 ≥ 2`·`REQ-536b: 실패 — 표식 setup·시도 기록 관측 뒤 3×2초 추가 0, agent period 2000 토큰`(plan-tests) · (c) E2E-F8 "Main#main@6/@7 same Timer: control + failure scenario green"; selftest `REQ-536c: 형제 대조군 — …`·`REQ-536c: 형제 실패 — …`(plan-tests) / 4c(d): E2E-F9 / 4c(d): E2E-F9-CU "failure/control scenarios green (cron-utils propagates: failureStops_settle stops + exit≠0, failureControl_settle)"·"externalized report@0 (caught, fires once) → no failure case, plan notes … (R-6)"; E2E-F9-C4J "failure/control scenarios green (cron4j continues: failureContinues_execute, failureControl_execute)"; E2E-F9-HR "failure/control scenarios green (hand_rolled propagates: failureStops_close exit≠0, failureControl_close)"; E2E-F9-HRC "hand_rolled caught → no failure case, plan notes 'failure continuation not observable for hand_rolled caught loop'"; E2E-F9-OS "failure/control scenarios green (one_shot exit 2 + rollback: oneShotFailure_export)"; selftest `REQ-536d: §9 rows — cron4j caught continues, cron-utils caught continues, cron-utils propagates stops, hand_rolled propagates stops, one_shot failure`(plan-tests)·`REQ-536d: exception_handling caught/propagates/unknown; non-daemon thread in main → unknown (R-7)`(inspect-batch)·`REQ-536d: effect written then SUT exited (failureStops shape) → …`(generate-scheduled-tests) | E2E | 4b(a·b·c) / 4c(d) | 🟢 green (4b·4c) |
| REQ-535 | 소스 무수정 | 4a: E2E-F2·E2E-F6 "fixture source untouched" | E2E | 4a | 🟢 green (4a) |
| REQ-540 | 비 Spring DB 격리 | 4a: selftest `REQ-540a`·`540b`·`540c: …`(inspect-batch·common_lib); E2E-F2 "F2 tests green …"·"forms-probe verified …"; E2E-F6 "effects only in test schemas, base schema row counts unchanged" / 4c((a) 1회 실행형 F9 = db_per_test): E2E-F9-OS "one-shot analyzed after probe (lifecycle terminating, isolation db_per_test)"·"one_shot green + exit code …; base schema unchanged"; selftest `REQ-540a(T6-f): --isolation is ignored for cron_main with a warning (isolation fixed by F9 rules)`(inspect-batch) | E2E | 4a / 4c((a) 1회 실행형) | 🟢 green (4a·4c) |
| REQ-541 | 외부 호출 격리 | 4a(a): selftest `REQ-541a: …`(inspect-batch F2·F6a, common_lib base_url·HTTP 리터럴); E2E-F2 "all WireMock requests under /t/<tid>/"; E2E-F6 "OutboxPoller external call …"·"independent: …" / 4b(a 나머지·b): E2E-F7 "PollService override green + external call under /t/<tid>/poll"; E2E-F8 "Main#main@4 agent Timer green + hardcoded http://legacy-partner:8080/cleanup reached WireMock alias + @ResourceLock key"; E2E-F1 "forms-static 4b apps unsupported reasons"(`external_url_hardcoded:`); selftest `REQ-541b: R-F3 lock entry without @ResourceLock key → violation`·`REQ-541a: R-F3 missing url override → violation (키 이름 나열)`(check-test-code), `REQ-541b: wiremock_aliases — …`(common_lib); E2E-F11 "R-F3/R-F4 negative copies report violations" | 하네스·E2E | 4a(a: F6a Boot·F2 `jvm_sysprop`) / 4b(a 나머지 — 비 Boot 상주형, b) | 🟢 green (4a·4b) |
| REQ-542 | 동거 작업 처리 | 4a(검증 레벨 selftest·하네스·E2E-F6 — E2E-F10은 4b): selftest `REQ-542a`·`542b`·`542c: …`(inspect-batch, generate-scheduled-tests 동거 가드); 하네스 inspect-batch(forms-static) overlap-loops; E2E-F6 "CleanupScheduler effect 0 …"·"independent: purge_queue untouched …" / 4b: E2E-F10 "forms-mixed verdicts: …"·"CleanupJob (invoke path + bbtg agent) green + source asserts suppressed F7 cohabitants' effect 0 incl. the 0s-delay AuditPoller (mix_audit)"·"StatsPoller test green + source asserts target delta over baseline (DELTA_RX)"; E2E-F3 "cohabitant jobs effect 0: …"; E2E-F5 "all F5 tests green; each test source asserts the paused cohabitant's effect 0 (COHAB_ZERO_RX)"; selftest `REQ-542a(fix wave B): InvokeLauncher — injection.mode=agent → …`·`REQ-542a(Task 21 Minor #1): unparseable batch-map entry JSON → IllegalStateException …`·`REQ-542a(Task 21 Minor #2): injection.mode=agent entry without ScheduledLauncher → …`·`REQ-542c: 가드 선택성 — …`(generate-scheduled-tests); 하네스 inspect-batch(mix-cleanup)·(mix-stats) | selftest·하네스·E2E(4a) / E2E(4b) | 4a / 4b(E2E-F10·F3·F7) | 🟢 green (4a·4b) |
| REQ-550 | 생성 라우팅 | 4a: 하네스 check-test-code(forms-batch-*)·(resident-*); E2E-F12 "routing tables carry form/runtime"; E2E-F2·E2E-F6 테스트 green; E2E-F11 "frozen examples pass check-test-code + match plan" | 하네스·E2E | 4a | 🟢 green (4a) |
| REQ-551 | 실행 라우팅 | 4a: E2E-F12 "routing tables carry form/runtime"; E2E-F2 "run records keep 1~3b format + forced/leak"; E2E-F6 "three resident loops observed …"; selftest `REQ-551b` | 하네스·E2E | 4a | 🟢 green (4a) |
| REQ-552 | 생성물 정적 검사 | 4a(a, b의 overlay): 하네스 check-test-code(resident-valid)·(resident-invalid)·(forms-batch-valid)·(forms-batch-invalid); selftest `REQ-552a: R-F1 …`·`REQ-552b: R-F2 …`·`REQ-552c: SQL1 …`(check-test-code); E2E-F11 "R-F1/R-F2 negative copies report violations" / 4b(b의 즉시 실행 해제): 하네스 check-test-code(rf3-valid)·(rf3-invalid)·(rf4-valid)·(rf4-invalid); selftest `REQ-552b: R-F4 agent cfg literal → violation`·`REQ-552b: R-F4 clean test → no violation`(check-test-code), `REQ-552b: agent cfg written to agent-cfg-dir/<tid>.properties, mounted read-only as single file, deleted on close`(generate-scheduled-tests); E2E-F11 "R-F3/R-F4 negative copies report violations"·"examples/forms/<f3·f5·f7·f8·f10> pass check-test-code + match plan" / 4c(b의 시계 이동 해제) / 4c(b의 시계 이동 해제): 하네스 check-test-code(rf4-clock-valid)·(rf4-clock-invalid); selftest `REQ-552b: R-F4 clock key literal → violation`·`REQ-552b: R-F4 clean clock test (startResident only) → no violation`(check-test-code); E2E-F11 "examples/forms/f9/<app> pass check-test-code + match plan"(cron-utils·cron4j·hand-rolled·hand-rolled-config·one-shot) | 하네스 | 4a(a, b의 overlay, c) / 4b(b의 즉시 실행) / 4c(b의 시계 이동 해제) | 🟢 green (4a·4b·4c) |
| REQ-553 | 실패 분류 일관성 | 4a: selftest `REQ-553a: …`(troubleshoot-failures 4규칙, generate-scheduled-tests "SUT exited before effect" 즉시 실패); E2E-F2 "archiveJob failure scenario …"; E2E-F6 `ResidentExitDiagnosticTest` | E2E | 4a | 🟢 green (4a) |
| REQ-580 | 형태 레지스트리·lint | 4a: selftest `REQ-580b: 레지스트리 12형태(4c F9 포함) + 신호 정본`·`REQ-580b: 형태 lint …`(common_lib); E2E-F12 "docs/batch-forms.md steps + commands"·"runtime/forms lint 0 hits + no missing targets" / 4c: selftest `REQ-505a: F9 registered Form(cron_main, per_entry, scheduled, (plain,))`(common_lib); E2E-F12 "docs/batch-forms.md steps + commands"·"runtime/forms lint 0 hits + no missing targets" / 4d: `docs/batch-forms.md` §14 "새 빌드 도구·버전을 추가할 때 고칠 위치"; E2E-F12 "docs/batch-forms.md steps + commands"; selftest `REQ-599b: lint.scan_build(repo) == []` | selftest·E2E | 4a / 4c(F9 등록) | 🟢 green (4a·4c)  |
| REQ-581 | 런타임·버전 어댑터 | 4a: selftest `REQ-581a·REQ-580b: 실제 저장소 — lint 대상 누락 없음 …`·런타임 어댑터 selftest(`REQ-581a`·`581b`); E2E-F12 "runtime/forms lint 0 hits + no missing targets" | selftest | 4a | 🟢 green (4a) |
| REQ-585 | Java 11 / Spring 5 | 4d: E2E-V2 forms E2E-F2·F3 on `spring5-batch-plain`·`spring5-quartz-plain` (+ runtime.json `java_release 11`·`eclipse-temurin:11-jre`·`spring5`); selftest `REQ-586d: spring gate — spring.version 5.3.39 → spring5 …` | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-586 | Boot 2 / Batch 4 | 4d: E2E-V1(a) batch `--all --fixture tests/variants/springboot2-batch` (+ `--spring.batch.job.names=`, `FROM eclipse-temurin:8-jre`); E2E-V8(b) scheduled `--all --fixture tests/variants/springboot2-scheduled`; selftest `REQ-586a: Boot2Adapter.job_launch_args == ["--spring.batch.job.names=settleJob"] …`·`REQ-586a: manifest_is_boot_loader accepts Boot 2 loader FQN …`·`REQ-586a: inspect-batch --job on Boot 2 → launch.property spring.batch.job.names…`; (c) `REQ-586c: boot2 → warnings contains unverified_runtime: boot2 …`·`REQ-586c: boot2 still blocked by runtime_boot_majors`·`REQ-586c: compute_schema_init reads spring.batch.initialize-schema when boot_major == 2 …`; (d) `REQ-586d: boot gate — …`·`REQ-586d: spring gate — …`·`REQ-586d: --boot-major 2 …`·`REQ-586d: _boot_priority works when the boot candidate is boot2`·`REQ-586d: override templates compile on boot2 closure (Boot 2.7.18 + Spring 5.3.39 + Batch 4.3.10)`·`REQ-586d: NoopTaskScheduler no-op on Spring 5 and Spring 6 …` | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-587 | Gradle | 4d: E2E-V3(a) forms E2E-F2·F8 on `gradle-batch-plain`·`gradle-java-executor` + `build gradle`·`copy_dependencies`·`build/bbtg-lib`·artifactId 집합 = Maven 기준(R-25)·F8 `eclipse-temurin:21-jre`; selftest `REQ-587a: run-scheduled-job on a plain-runtime gradle project packages with adapter.package(plain_jar) …, never bootJar …`·`REQ-587a: gradle test_step forwards -D sys props … real gradle 9`; (b) `REQ-587b: gradle plain package argv == […, --init-script, …, bbtgCopyRuntimeLibs] …`·`REQ-587b: init script registers bbtgCopyRuntimeLibs on a real gradle 9 project …`·`REQ-587b: jar selection …`·`REQ-587b: gradle not found …`·`REQ-587b: gradle dependencies() literals and boot plugin version` | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-588 | Java 8 | 4d: (a) E2E-V1·V8·V5·V6 green on Java 8 fixtures (`release 8`, SUT `eclipse-temurin:8-jre`); (b) E2E-V5 "SUT log 'BBTG_AGENT ready … clock=<yes if batch-map agent.clock else no>' on Java 8 JVM"(cron4j F9 → `clock=no`); selftest `REQ-588b: agent premain loads on JDK 8 JVM`·`REQ-588b: agent run → run record stdout_tail keeps … 'BBTG_AGENT ready …'` | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-589 | 멀티 모듈·비표준 소스 루트 | 4d: E2E-V4(a·b·c) `multimodule`·`multimodule-gradle`; E2E-V6(c) `legacy-eclipse` `src`; selftest `REQ-589a: maven <modules> recursion depth 4 …`·`REQ-589a: --list over synthetic multimodule → entries carry module …`·`REQ-589a: duplicate FQN in two modules → …`·`REQ-589b: gradle settings include literals …`·`REQ-589b: gradle_task_path root/:batch-app/:a:b/:x (no '::')`·`REQ-589b: gradle dynamic include -> warning gradle_settings_dynamic …`·`REQ-589b: gradle multi-module :batch-app:test …`·`REQ-589b: multimodule-gradle … app_artifact … = the built jar`·`REQ-589c: maven sourceDirectory/… build-helper add-source`·`REQ-589c: gradle sourceSets literals …`·`REQ-589c: <skill> --layout uses module source/test root …`·`REQ-589c: <skill> without --layout … unchanged`; 하네스 `REQ-594a: existing fixtures all single module "." …`·plan-tests/derive-test-data/scan-test-assets(variants/…) | E2E·selftest·하네스 | 4d | 🟢 green (4d) |
| REQ-597 | Ant 빌드 | 4d: E2E-V5(a) `legacy-ant`; E2E-V7(c) "build.xml with two <jar> targets → build_unsupported: ant target ambiguous …"; selftest `REQ-599a: ant + .classpath coexist → ant`·`REQ-597a: package argv [ant, -noinput, …]`·`REQ-597a: --ant-file subdir/custom.xml with no root build.xml → classify ant, …`·`REQ-597a: ant <javac> without debug="true" → agent-path entries … carry the line-number reason`·`REQ-597a: ant runtime_classpath(resolve=True) runs the Ant package step when the artifact is missing …`; (b) `REQ-597b: property immutability …`·`REQ-597b: <import file> depth 3 …`·`REQ-597b: depends closure order`·`REQ-597b: select_target 5-way …`·`REQ-597b: classpath_entries glob after build …`·`REQ-597b: unresolved ${env.X} … → build_unsupported: ant property unresolved: env.X`; (c) `REQ-597c: ant not found → …` | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-598 | Eclipse 프로젝트 | 4d: E2E-V6(a·c) `legacy-eclipse` (+ `var` 변형 `build_unsupported: eclipse classpath variable MYLIB` / `--eclipse-var` → supported); selftest `REQ-598a: compile MS949 source with .settings encoding …`·`REQ-598a: output goes to .bbtg/build/classes, IDE bin/ untouched …`·`REQ-598a: executor call EclipseAdapter().package(root, module, "plain_jar", opts) compiles …`·`REQ-598a: legacy-eclipse fixture layout == (src,), java_release 8, lib entries == exact ordered basename list …`·`REQ-598a: jar_content_digest(directory) …`; (b) `REQ-598b: .classpath <kind/case> → <결과|사유>`(11행 + 제외·매핑 양성) | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-599 | 빌드 판정·어댑터·lint | 4d: E2E-V7 "no build file"·"Boot + Ant"·"pom + build.gradle → build_ambiguous"; selftest (a) `REQ-599a: classify priority table`·`REQ-599a: eclipse m2e container without pom → …`·`REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; …`·`REQ-599a: boot runtime + ant build → generation unsupported …`·`REQ-599a: --build ant on a pom project …`; (b) `REQ-599b: fake build adapter registered → classify picks it …`·`REQ-599b: every BuildAdapter contract method present on all ADAPTERS with identical parameter names`·`REQ-599b: lint.scan_build(repo) == []`·`REQ-599b: lint.missing_targets includes new BUILD_TARGETS`·`REQ-599b: junit_runner.py has 0 BUILD_TOKENS hits …`; (c) `REQ-599c: maven module "." package/test argv byte-equal to 4c`·`REQ-599c: gradle module "." test argv = 4c argv + test-JVM -D forwarding init script …`·`REQ-599c: executor package/test argv for maven single module byte-equal to pre-4d capture`·`REQ-599c: BuildOptions field names == …`; 하네스 기존 HTTP fixture 케이스; (d) `REQ-599d: no secret in any BuildStep argv`·`REQ-599d: executor passes BBTG_DB_PASSWORD via env, never in argv`·`REQ-599d: run-scheduled-job merges secret_env … before ctx.test_step` | selftest·하네스·E2E | 4d | 🟢 green (4d) |
| REQ-600 | Java 수준·런타임 이미지·release | 4d: E2E-V3(a, Java 21)·E2E-V7(b)·E2E-V5(c); selftest (a) `REQ-600a: parse_release table`·`REQ-600a: lts/runtime_image …`·`REQ-600a: java_release_of maven order …`·`REQ-600a: java_release_of gradle …`·`REQ-600a: runtime section has java_release/runtime_image/…`·`REQ-600a: java_release release>target>source>ant.build.javac.target`·`REQ-600a: java_release prefs release=enabled …`; 하네스 `expected_java_release(<fixture>)`; (b) `REQ-600b: level_reason None → java_level_unknown: …`·`REQ-600b: tool_jdk_reason …`·`REQ-600b: javac_common_flags …`·`REQ-600b: "build JDK 8 + tool JDK 17" …`·`REQ-600b: --build-override precheck accepts release 8 with javac 17 …`·`REQ-600b: run-scheduled-job tool_javac = --javac > --tool-java-home/BBTG_TOOL_JAVA_HOME …`; (c) `REQ-600c: agent jars — every .class major version == 52`·`REQ-600c: agent_build javac argv has --release 8 and common flags` | selftest·하네스·E2E | 4d | 🟢 green (4d) |
| REQ-601 | 지원 클래스 Java 8 호환·수준 검사 | 4d: selftest (a) `REQ-601a: javac --release 8 compiles common java_templates + batch templates + J8/J8Http (0 errors)`·`REQ-601a: scheduled templates + override javac --release 8 …`·`REQ-601a: <kind> templates (+override) javac --release 8 …`·`REQ-601a: templates (26 incl. 6 overrides + J8/J8Http + 9 agent sources) have 0 forbidden tokens at java_release=8`; (b) `REQ-601b: J8Probe behavior on JDK 17 and JDK 8`·`REQ-601b: J8Http GET/POST/DELETE …`·`REQ-601b: stale_support_classes flags copies without "bbtg-support-version: 4d" …`·`REQ-601b: copy-and-substitute keeps marker — …`; (c) `REQ-601c: <label> positive (release 8)`/`negative in comment/string`/`allowed at release <min>`·`REQ-601c: var token — …`·`REQ-601c: Dockerfile FROM mismatch → ERROR, match → none`·`REQ-601c: test file outside test_source_root → ERROR`; E2E-V6 "check-test-code --java-release 8 --runtime-json: ERROR 0 on every test file" | selftest·E2E | 4d | 🟢 green (4d) |
| REQ-602 | Ant·Eclipse 테스트 실행기 | 4d: E2E-V5·V6(a) (`classpath.txt` 순서 `-cp`, `target/surefire-reports/TEST-*.xml`); selftest (a) `REQ-602a: ordered_lib — order preserved, same basename twice …`·`REQ-602a: render_entrypoint ant entries explicit -cp order`·`REQ-602a: console_argv exact list …`·`REQ-602a: normalize_reports splits …`·`REQ-602a: parse_test_counts(adapter=ant) aggregates normalized TEST-*.xml`; (b) `REQ-602b: test_compat rows — …`·`REQ-602b: test_lib_coordinates(…) … and no rest-assured`·`REQ-602b: cache — two processes concurrently …`·`REQ-602b: corrupted cache … → re-download`·`REQ-602b: copier None and no --test-lib-dir → …`·`REQ-602b: maven.copy_artifacts argv per coordinate == […] …`; (c) `REQ-602c: exit codes — passing suite 0, failing test 1, compile error 2 (build_failed:), zero tests 1` | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-603 | Batch 4 메타 방언 | 4d: E2E-V1·V6 (Batch 4 green); selftest (a) `REQ-603a: BatchMeta.dialect — PARAMETER_NAME → BATCH5, KEY_NAME → BATCH4, neither → AssertionError …`·`REQ-603a: BATCH4 query uses KEY_NAME/STRING_VAL …`·`REQ-603a: probe meta_dialect 3-way …`·`REQ-603a: params_sql batch4 text`·`REQ-603a: schema_resource_for("mariadb", batch4 …)`; (b) `REQ-603b: JobBuilderFactory.get("dailyJob") and StepBuilderFactory.get("step1") extracted …`·`REQ-603b: no "JobBuilderFactory … 미지원" warning`·`REQ-603b: non-factory ident.get("x") is not a job` | selftest·E2E | 4d | 🟢 green (4d) |
| REQ-604 | 실행 대상 모듈 선택 | 4d: E2E-V4(a·b) (`--module` 없는 prepare-test-env exit 2 + 후보 목록, `--module batch-app`·`cron-app` green); selftest (a) `REQ-604a: candidate_modules on synthetic multimodule → …; no --module → exit 2 message lists them`; (b) `REQ-604b: maven multi-module argv -pl batch-app -am …`·`REQ-604b: --module batch-app → runtime.module == "batch-app", runtime.app_artifact == "batch-app/target/batch-app-1.0.jar", …`·`REQ-604b: render_dockerfile exact COPY sources — …`·`REQ-604b: gradle projectDir-redirected module → app_artifact "custom/dir/build/libs/x.jar"`·`REQ-604b: real mvn -pl batch-app -am test … failIfNoSpecifiedTests=false …`·`REQ-604b: compose path for test launch-argv …`·`REQ-604b: multimodule … runtime jar … + jar_digest recorded`·`REQ-604b: forms_precheck checks forms-probe.json staleness only when a probe.required map is in scope …` | E2E·selftest | 4d | 🟢 green (4d) |
| REQ-605 | variants 시간 예산 | 4d: E2E-V-ALL "total 3691s (limit 5400s)"(RUN_ID t4va2309); variants `--self-check` `REQ-605a: EXPECTED_RED keys ⊆ {Task 24 owned}` | E2E | 4d | 🟢 green (4d) |
| REQ-606 | README 지원 빌드·버전 표 | 4d: E2E-V-DOCS "README KO/EN supported build/version tables parse"·"README KO/EN cells identical (same rows, same supported cells)"·"README '지원' cells == VERIFIED_CELLS (R-26)" | 하네스 | 4d | 🟢 green (4d) |
| REQ-570 | README 지원 표 | 4a: E2E-F12 "README KO/EN supported-forms table cells match"·"version/counts consistent …" / 4b: E2E-F12 "README KO/EN rows F3/F5/F7/F8 = supported"·"version/counts consistent (README, plugin.json, CI, 4 E2E docs_check)"(plugin 1.7.0, `tests/expected_counts.py`); E2E-F13 "run_tests 134/134 (tests/expected_counts.py)"·"run_selftests 21/21 (tests/expected_counts.py)" / 4c: E2E-F12 "README KO/EN rows F3/F5/F7/F8/F9 = supported"·"version/counts consistent (README, plugin.json, CI, 4 E2E docs_check)"(plugin 1.8.0, `HARNESS_CASES = 161`)·"README KO/EN fixture table = run_tests FIXTURES (REQ-570b)"; E2E-F13 "run_tests 161/161 (tests/expected_counts.py)"·"run_selftests 21/21 (tests/expected_counts.py)" / 4d: E2E-F12 "version/counts consistent (README, plugin.json, CI, 4 E2E docs_check)"(plugin 1.9.0, run_tests 241, selftest 21, 스킬 29)·"README KO/EN fixture table = run_tests FIXTURES (REQ-570b)"(variants 10행) | E2E | 4a / 4b(수치·F3·F5·F7·F8 행) / 4c(F9 행·수치·fixture 표) | 🟢 green (4a·4b·4c)  |
| REQ-571 | 형태별 예제 | 4a(F2·F6a): E2E-F11 "frozen examples pass check-test-code + match plan" / 4b(F3·F5·F7·F8, + f10): E2E-F11 "examples/forms/f3 pass check-test-code + match plan"·(f5·f7·f8·f10 같은 라벨)·"examples/forms/<f2·f6a·f3·f5·f7·f8·f10> support classes = current templates (package line only differs)" / 4c(F9) / 4c(F9): E2E-F11 "examples/forms/f9/<app> pass check-test-code + match plan"·"examples/forms/f9/<app> support classes = current templates (package line only differs)"(cron-utils·cron4j·hand-rolled·hand-rolled-config·one-shot, R-11); E2E-F9-<CU·C4J·HR·HRC·OS> "examples/forms/f9/<app> present" | E2E | 4a(F2·F6a) / 4b(F3·F5·F7·F8) / 4c(F9) | 🟢 green (4a·4b·4c) |
| REQ-590 | 1차 회귀 | 4a: `tests/e2e/batch/run_e2e.py --all`(4a 최종 회귀), E2E-F13 "batch docs_check" / 4b: `tests/e2e/batch/run_e2e.py --all` RUN_ID 46cd43 1212초 17/17 PASS; E2E-F13 "batch docs_check (quick subset)"·"compileall" / 4c: `batch --all` RUN_ID t18bt2 1266초 17/17 PASS; E2E-F13 "batch docs_check (quick subset)"·"compileall" / 4d: `batch --all` RUN_ID t4ba2101 1484초 17/17 PASS(4d 재확인 2026-11-15) | E2E | 4a / 4b 재확인 / 4c 재확인 / 4d 재확인 | 🟢 green (4a·4b·4c·4d)  |
| REQ-591 | 2차 회귀 | 4a: `tests/e2e/scheduled/run_e2e.py --all`, E2E-F13 "scheduled docs_check" / 4b: `scheduled --all` RUN_ID t21sch2020 1193초 21/21 PASS; E2E-F13 "scheduled docs_check (quick subset)" / 4c: `scheduled --all` RUN_ID t18sc2 1246초 21/21 PASS(4c Task 12 env 전용 비밀값 전달의 첫 Docker 검증); E2E-F13 "scheduled docs_check (quick subset)" / 4d: `scheduled --all` RUN_ID t4sc2126 1496초 21/21 PASS(4d 재확인 2026-11-15) | E2E | 4a / 4b 재확인 / 4c 재확인 / 4d 재확인 | 🟢 green (4a·4b·4c·4d)  |
| REQ-592 | 3a 회귀 | 4a: `tests/e2e/listener/run_e2e.py --all`, E2E-F13 "listener docs_check" / 4b: `listener --all` RUN_ID t21lis2040 1825초 ≤ 2700(REQ-268) 77/77 PASS(L16 `--skip-unit`, "run_tests 134/134"·"run_selftests 21/21"); E2E-F13 "listener docs_check (quick subset)" / 4c: `listener --all` RUN_ID t18ls2 1767초 ≤ 2700(REQ-268) 77/77 PASS; E2E-F13 "listener docs_check (quick subset)" / 4d: `listener --all` RUN_ID t4li2151 1858초 77/77 PASS(4d 재확인 2026-11-15) | E2E | 4a / 4b 재확인 / 4c 재확인 / 4d 재확인 | 🟢 green (4a·4b·4c·4d)  |
| REQ-593 | 3b 회귀 | 4a: `tests/e2e/dbjob/run_e2e.py --all`, E2E-F13 "dbjob docs_check" / 4b: `dbjob --all` RUN_ID t21dbj2111 930초 59/59 PASS(REQ-386 931초); E2E-F13 "dbjob docs_check (quick subset)" / 4c: `dbjob --all` RUN_ID t18dj2 1339초 59/59 PASS(REQ-386 E2E-ALL 895초); E2E-F13 "dbjob docs_check (quick subset)" / 4d: `dbjob --all` RUN_ID t4db2222 974초 59/59 PASS(4d 재확인 2026-11-15) | E2E | 4a / 4b 재확인 / 4c 재확인 / 4d 재확인 | 🟢 green (4a·4b·4c·4d)  |
| REQ-594 | 기존 판정 불변 | 4a: 하네스 inspect-batch(forms-golden)·prepare-test-env(forms-golden); E2E-F1 "existing 4 fixtures golden (new fields stripped)"; selftest `REQ-594a: …` / 4b: 같은 골든(4b 신규 필드 `EXCLUDED_TOP`·`EXCLUDED_NESTED` 제외, strictExport만 허용 차이) — 하네스 inspect-batch(forms-golden)·prepare-test-env(forms-golden) 134/134; E2E-F1 "existing 4 fixtures golden (new fields stripped)"; selftest `REQ-594a(fix wave B): injection.mode=none / no batch-map entry → no agent, no mounts (2차 argv 그대로)`·`REQ-594a(Task 21 Minor #1): no batch-map configured …`(generate-scheduled-tests); E2E-F13 "run_tests 134/134 (tests/expected_counts.py)" / 4c: 하네스 inspect-batch(forms-golden)·prepare-test-env(forms-golden) 161/161; `tests/forms_golden.py --compare inspect`·`--compare env` OK(11 fixture); E2E-F1 "existing 4 fixtures golden (new fields stripped)"; E2E-F13 "run_tests 161/161 (tests/expected_counts.py)" / 4d: 하네스 inspect-batch(forms-golden)·prepare-test-env(forms-golden) 241/241; `tests/forms_golden.py --compare inspect`·`--compare env` GOLDEN OK(허용 추가 = runtime 7종 + project 2종 + `--list` `build`·`modules`, R-18); selftest `REQ-594a: existing fixtures classify unchanged`·`REQ-594a: single-module fixtures --list unchanged except module "."`·`REQ-594a: BBTG_FIXED_NOW pins detect_quartz_plain._now …`(4d 재확인 2026-11-15) | 하네스 | 4a / 4b 재확인 / 4c 재확인 / 4d 재확인 | 🟢 green (4a·4b·4c·4d)  |
| REQ-595 | 누수 0 | 4a: E2E teardown "leak check (RUN_ID …)"; E2E-F2 "probe schema/account removed + cleanup registry empty …"; E2E-F6 "no RUN_ID container left …"; selftest `REQ-595a: …` / 4b: E2E-F3 "no RUN_ID container, no docker/bbtg-agent-cfg/T<RUN_ID>*, no docker/bbtg-overlay/T<RUN_ID>*; run records STOPPED"; E2E-F5·F7·F8·F10 "no RUN_ID container, agent cfg or overlay left"; forms `--all` teardown "leak check (RUN_ID ['t21for1946'] …)"; Task 21 최종 회귀 RUN_ID 전부 컨테이너·프로브 라벨·compose 프로젝트·agent cfg·overlay 0 / 4c: E2E-F9-<CU·C4J·HR·HRC·OS> "no RUN_ID container, probe label, compose project, agent cfg, overlay or test schema left"; forms `--all` teardown "leak check (RUN_ID ['t18fy1'] …)"; Task 18 최종 회귀 RUN_ID 전부 컨테이너·프로브 라벨·compose 프로젝트·agent cfg·overlay 0 / 4d: 최종 회귀 RUN_ID t4ba2101·t4sc2126·t4li2151·t4db2222·t4fo2238·t4fr2257·t4va2309 전부 `label=bbtg.run`·`label=bbtg.probe.run` 컨테이너 0, 이름에 RUN_ID가 든 compose 프로젝트·네트워크·볼륨 0, 각 하네스 teardown 누수 점검 PASS; variants 각 케이스 "RUN_ID … leftovers 0"(4d 재확인 2026-11-15) | E2E | 4a / 4b 재확인 / 4c 재확인 / 4d 재확인 | 🟢 green (4a·4b·4c·4d)  |
| REQ-596 | 시간 예산 | 4a: E2E-ALL "total … (limit 1800s)" / 4b: E2E-ALL "total 638s (limit 1800s): f1 12, f2 68, f3 161, f5 31, f6 139, f7 92, f8 75, f10 48, f11 9, f12 2"(RUN_ID t21for1946) / 4c: E2E-ALL "total 1128s (limit 1800s): f1 17, f2 71, f3 164, f5 34, f6 141, f7 93, f8 83, f9-cu 135, f9-c4j 120, f9-hr 111, f9-hrc 63, f9-os 30, f9-static 0, f10 49, f11 12, f12 2"(RUN_ID t18fy1) / 4d: forms E2E-ALL "total 1137s (limit 1800s)"(RUN_ID t4fo2238, 4d 재확인 2026-11-15) | E2E | 4a / 4b 재확인 / 4c 재확인 / 4d 재확인 | 🟢 green (4a·4b·4c·4d)  |

Coverage: 60/60 green (100%) — target 100% (대상: Must 56 + 미연기 Should 4[REQ-537, REQ-571, REQ-596, REQ-605]) — 4d(2026-11-14)에서 REQ-585~589를 Must로 승격(REQ-588 Won't→Must)하고 REQ-597~606을 신설해 분모가 45→60이 됐다. 제외 항목 없음. 4d 대상 15개가 모두 green이다(2026-11-15).

Coverage(4d): 15/15 green (100%) — 4d 대상 = REQ-585~589, 597~606(Must 14 + Should 1[REQ-605]). 각 green 칸의 테스트 이름은 아래 실행에서 통과한 이름과 대조했다(selftest 이름은 소스의 `check(` 이름 접두, 하네스는 `run_tests.py` 케이스 id, E2E는 로그 라벨). 4a~4c 회귀(REQ-590~596)도 다시 확인해 해당 행에 "4d 재확인" 근거를 더했다. 근거(2026-11-15~16, JDK17, Task 24 최종 회귀, HEAD `9383446`, 엄격 직렬): `run_tests.py` 241/241, 0 xfail(60s, `EXPECTED_RED == {}`) · `run_selftests.py` 21/21(653s, stdin `/dev/null`, SKIP은 기준선 3건뿐 — run-dbjob-tests·run-listener-tests·run-scheduled-job fixture jar 미빌드; common_lib 1050·inspect-batch 866·prepare-test-env 267·run-batch-job 349·run-scheduled-job 230·generate-scheduled-tests 300·check-test-code 515) · `compileall` 0 · lint `[]`×4(missing_targets·scan_runtime·scan_forms·scan_build) · golden `--compare inspect`·`env` GOLDEN OK · 하네스 `--self-check` batch 11/11·scheduled 11/11·listener 20/20·dbjob 전부·forms 38/38·variants 20/20(0 xfail) · batch `--all` t4ba2101 1484s 17/17 · scheduled `--all` t4sc2126 1496s 21/21 · listener `--all` t4li2151 1858s 77/77(≤ 2700s) · dbjob `--all` t4db2222 974s 59/59 · forms `--all` t4fo2238 1137s 189 PASS / 0 FAIL(E2E-ALL ≤ 1800s) · forms `--regression` t4fr2257 713s 8/8 · variants `--all` t4va2309 3691s 186 PASS / 0 FAIL / 4 SKIP(설계상: 자식 docs_check 2건 R-15, Gradle F2b `-Pshaded` 2건), E2E-V-ALL 3691s ≤ 5400s. 누수: 일곱 RUN_ID 모두 `label=bbtg.run`·`label=bbtg.probe.run` 컨테이너 0, 이름에 RUN_ID가 든 compose 프로젝트·네트워크·볼륨 0. E2E-S6(이전 1회 flaky)는 V8 안에서 5회 반복 green.

(4c 완료 시점 기록) Coverage: 45/45 green (100%) — target 100% (대상: Must 42 + 미연기 Should 3[REQ-537, REQ-571, REQ-596]) — Could 4 deferred(🔵: REQ-585·586·587·589), Won't 1(REQ-588). 4c 몫이던 8개(REQ-516·534·537, REQ-502(c)·505(`cron_main`)·536(d)·552(b 시계 이동)·571(F9))가 모두 green이다.

Coverage(4c): 18/18 green (100%) — 4c 대상 = "단계"에 4c가 들어간 Must/미연기 Should REQ 18개(REQ-502(c), 505(`cron_main`), 516, 534, 536(d), 537, 540((a) 1회 실행형), 552(b 시계 이동), 570, 571, 580, 590~596). 분할 REQ는 단계 = 4c인 수용기준 항목만 4c 분모에 넣는다. 각 green 칸의 테스트 이름은 아래 실행에서 통과한 이름과 대조했다(selftest 이름은 소스의 `check(` 이름, 하네스는 `run_tests.py` 케이스 id, E2E는 로그 라벨). 근거(2026-10-25, JDK17, Task 18 최종 회귀, HEAD `08a9b7d` + Task 18 문서 변경, 엄격 직렬): `run_tests.py` 161/161(37s, 4c 하네스 27케이스 전부 PASS) · `run_selftests.py` 21/21(541s, SKIP은 기존 3건뿐 — run-dbjob-tests·run-listener-tests·run-scheduled-job 각 1; common_lib 743·inspect-batch 832·generate-scheduled-tests 288·plan-tests 248·run-batch-job 305·run-scheduled-job 202·check-test-code 383) · `compileall` 0 · lint `[]`×3 · golden `--compare inspect`·`env` OK · forms `--all` RUN_ID t18fy1 1129s 189 PASS / 0 FAIL(E2E-ALL 1128s ≤ 1800s — 그룹 분할 불필요) · forms `--regression`(F13) t18rg2 578s 8/8 · batch `--all` t18bt2 1266s 17/17 · scheduled `--all` t18sc2 1246s 21/21 · listener `--all` t18ls2 1767s 77/77(≤ 2700s) · dbjob `--all` t18dj2 1339s 59/59. 누수: Task 18 세션 RUN_ID 48개(최종 회귀·F2 재현 루프·F13 하위 docs_check 포함) 전부 `label=bbtg.run`·`label=bbtg.probe.run` 컨테이너 0, 이름에 RUN_ID가 든 컨테이너·네트워크·볼륨 0, `docker/bbtg-agent-cfg`·`docker/bbtg-overlay` 잔여 0, `label=bbtg.probe` 0, 각 E2E teardown 누수 점검 PASS(테스트 스키마 포함).

Coverage(4b): 26/26 green (100%) — 4b 대상 = "단계"에 4b가 들어간 Must/미연기 Should REQ 26개(REQ-502(b), 504, 505, 511, 512, 514, 515, 520, 521, 524, 525, 531, 533, 536, 541, 542, 552, 570, 571, 590~596). 분할 REQ는 단계 = 4b인 수용기준 항목만 4b 분모에 넣는다. 각 green 칸의 테스트 이름은 아래 실행에서 통과한 이름과 대조했다(selftest 이름은 소스의 `check(` 이름, 하네스는 `run_tests.py` 케이스 id, E2E는 로그 라벨). 근거(2026-10-23, JDK17, Task 21 최종 회귀, 직렬): `run_tests.py` 134/134(28s) · `run_selftests.py` 21/21(450s, SKIP은 기존 3건뿐 — run-dbjob-tests·run-listener-tests·run-scheduled-job 각 1; common_lib 656·inspect-batch 769·generate-scheduled-tests 229·plan-tests 229·run-scheduled-job 150) · `compileall` 0 · forms `--all` RUN_ID t21for1946 638s 122 PASS / 0 FAIL(E2E-ALL 638s ≤ 1800s) · forms `--regression`(F13) t21for1956 468s 8/8 · batch `--all` 46cd43 1212s 17/17 · scheduled `--all` t21sch2020 1193s 21/21 · listener `--all` t21lis2040 1825s 77/77(≤ 2700s) · dbjob `--all` t21dbj2111 930s 59/59. 누수: 위 RUN_ID와 F13 하위 docs_check RUN_ID(00f14c·46f0be·be7230·fb23a3) 전부 `label=bbtg.run`·`label=bbtg.probe.run` 컨테이너 0, 이름에 RUN_ID가 든 컨테이너 0, compose 프로젝트 0, `docker/bbtg-agent-cfg`·`docker/bbtg-overlay` 잔여 0, `label=bbtg.probe` 0.

Coverage(4a): 34/34 green (100%) — 재리뷰 N1·N2 수정 뒤(2026-10-21, JDK17, HEAD `09e3794`, 직렬): `run_tests.py` 90/90(14s) · selftest run-batch-job 226/226·common_lib 542/542 · lint `[]`×3 · forms `--all` RUN_ID aa2598 211s 45/45(E2E-ALL 211s ≤ 1800s) · 누수: `label=bbtg.run=aa2598`·`bbtg.probe.run=aa2598`·`bbtg.probe` 컨테이너 0, compose 프로젝트 0. 그 전 최종 리뷰 수정 웨이브 뒤 재확인(2026-10-21, JDK17, HEAD `da9d223`, 직렬): `run_tests.py` 90/90(15s) · `run_selftests.py` 21/21(376s, SKIP은 기존 2건뿐 — run-batch-job 221·common_lib 542·inspect-batch 671·run-listener-tests 130) · golden `--compare inspect`·`env` OK · lint `[]`×3 · `compileall` 0 · forms `--all` RUN_ID 286a7c 208s 45/45(E2E-ALL 207s ≤ 1800s) · batch `--all` 42bb4d 1104s 17/17 · scheduled `--all` 72b3e0 1064s 21/21 · listener `--case E2E-L19 --case E2E-L1` a29545 81s 5/5. 누수: 네 RUN_ID의 `label=bbtg.run`·`bbtg.probe.run` 컨테이너 0, `label=bbtg.probe` 0, compose 프로젝트 0. 이전 근거: REQ-592는 Fix round 1(3a REQ-268 상한 2400→2700초 개정)·Fix round 2(준비 게이트 시한 결함 수정) 뒤 `tests/e2e/listener/run_e2e.py --all` RUN_ID 669ef2 2524초 77/77 PASS(누수 0)로 green. 그 전 실행: dc0178 2473초·89d8c2 2500초(REQ-268 FAIL), e4b7b0 2503초(L19 REQ-232c 간헐 FAIL). 근거(2026-10-21, JDK17, HEAD `bbe726a` + Task 18 문서 변경, 직렬): `run_tests.py` 90/90(14s) · `run_selftests.py` 21/21(355s, 스위트별 기준선 이상, SKIP은 기존 2건뿐) · tree-sitter 없는 venv 21/21(336s) · `compileall` 0 · listener `--all` RUN_ID 89d8c2 2500s(76 PASS / 1 FAIL=REQ-268) · scheduled `--all` 7a0d50 991s 21/21 · batch `--all` db5c80 1056s 17/17 · dbjob `--all` 693688 850s 59/59 · forms `--all` 76e58e 203s 45/45(E2E-ALL 203s ≤ 1800s, F12 포함) · forms `--regression`(F13) 372s 8/8(하위 docs_check RUN_ID 6e47ba·88a385·cbaf98·d9c14f·f0563b). 하네스 4a 20케이스 전부 PASS. 누수: 세션 RUN_ID 40개에 대해 `label=bbtg.run`·`label=bbtg.probe(.run)` 컨테이너 0, compose 프로젝트 0, overlay per-tid 디렉터리 0, 프로브 정리 레지스트리 0, E2E teardown 누수 점검 PASS(스키마 포함). 4a 대상 = 단계에 4a가 포함된 Must/미연기 Should REQ 34개(REQ-501~505, 510, 513, 521~526, 530, 532, 535, 540~542, 550~553, 570, 571, 580, 581, 590~596). 분할 REQ는 "단계 = 4a"인 수용기준 항목만 4a 분모에 넣고, 4a 완료는 그 항목 전부 green으로 판정한다.

## 부록 A. fixture와 기대 형태 (계획)

| fixture | runtime | 엔트리포인트와 기대 `form` | E2E |
|---|---|---|---|
| `tests/springboot-batch` (기존) | boot | F1, 종료형 Runner(`lifecycle=terminating`) | 회귀·E2E-F1 |
| `tests/springboot-scheduled` (기존) | boot | F4, F6b, F6c(즉시 반복 `fixedDelay`는 `lifecycle=resident`) | 회귀·E2E-F1 |
| `tests/springboot-resident` (신규) | boot | F6a × 3(Runner 루프, `@PostConstruct` 루프, `ApplicationReadyEvent` 루프) | E2E-F6 |
| `tests/springboot-executor` (신규) | boot | F7 × 4(`ScheduledExecutorService` 설정값, `Timer` 하드코딩, `TaskScheduler` 하드코딩 크론, `SchedulingConfigurer` 설정값) + `trigger_unavailable:` 1(`SchedulingConfigurer` 하드코딩) | E2E-F7 |
| `tests/spring-batch-plain` (신규) | spring | F2 × 2(JavaConfig + `main`, XML + `CommandLineJobRunner`) | E2E-F2 |
| `tests/spring-quartz-plain` (신규) | spring | F3 × 5(JavaConfig RAM 설정값 크론, XML `configLocation` JDBC, JavaConfig RAM 하드코딩 크론, 공유 JobStore 스케줄러 A·B) | E2E-F3 |
| `tests/java-quartz` (신규) | plain | F5 × 2(RAM 하드코딩·start-먼저, JDBC `quartz-jdbc.properties`) | E2E-F5 |
| `tests/java-executor` (신규) | plain | F8 × 8(출처 `-D`/env/파일 각 1, 하드코딩 Timer + 하드코딩 외부 URL 1, Executor 실패 1, 같은 Timer A·B 실패 2, 시스템 프로퍼티를 무시하는 음성 1) | E2E-F8 |
| `tests/java-cron-main` (신규) | plain | F9 × 4(cron-utils, cron4j, 자체 루프, 1회 실행형) + `unknown` 1(`CronExpression` 자체 계산) | E2E-F9 |
| `tests/forms-mixed` (신규) | boot | F6c + F7(겹치는 효과) + F7(겹치지 않는 효과) + 효과가 겹치는 F6a threaded 루프 | E2E-F10 |

REQ-501 하네스는 신규 fixture 7종(springboot-resident, springboot-executor, spring-batch-plain, spring-quartz-plain, java-quartz, java-executor, java-cron-main)을 대상으로 하고, E2E-F1은 위 표 10종 전부를 대상으로 한다. 단계별로는 4a가 `springboot-resident`·`spring-batch-plain`·`tests/forms-static`(정적 앱 11개, plain 런타임 포함)과 기존 4종, 4b·4c가 나머지를 맡는다.

E2E 계획(`tests/e2e/forms/run_e2e.py`):
- E2E-F1: 표의 10개 fixture `--list` 판정(runtime·form·lifecycle·kind·미지원 사유)
- E2E-F2·F3·F5·F6·F7·F8·F9: 형태별 컨테이너화 → 생성 → 실행 → 통과/실패 판정 + 소스 무수정·누수 사후 단언. F4·F6b·F6c는 기존 2차 E2E가 회귀로 담당하므로 따로 두지 않는다.
- E2E-F10: 혼합 fixture의 동거 작업 처리(REQ-542)
- E2E-F11: `examples/forms/` 고정 산출물 검사
- E2E-F12: README·지원 표·문서 수치 정합, 형태 레지스트리 lint
- 회귀: 1·2·3a·3b `--all` 직렬(각자 예산)

## 부록 B. 설계 미결정 (design spec에서 확정)

이 명세는 "무엇"만 정한다. 아래는 요구를 만족하는 "어떻게"의 후보이며, brainstorming·design spec에서 하나로 정한다. 어떤 수단을 고르든 수용기준은 효과로 판정한다.

1. **즉시 실행 수단(REQ-531d, 533b, 534b):** 후보는 (가) SUT JVM에 붙는 Java agent가 `Timer`·`ScheduledExecutorService`·Quartz `Scheduler`·cron 라이브러리 등록 호출을 가로채 작업 목록을 노출하고 명령으로 즉시 실행, (나) Spring 런타임에서는 기존 `BbtgOverrideConfig` 방식 확장, (다) 둘의 병행. 가로챌 API 목록은 버전 어댑터로 관리한다(REQ-581). **[해결: 4b spec §4, 사용자 결정 2026-10-22 "병행"]** bbtg Java agent(ByteBuddy, 격리 로더 + 부트스트랩 Hook)가 등록 호출 위치로 대상을 식별해 하드코딩 Timer·Executor·Quartz RAM만 즉시 실행하고 비 Boot 동거 작업을 무력화한다. 설정값 스케줄은 재정의, Quartz JDBC는 DB nudge, Boot 2차 경로는 그대로다. 4c의 cron 라이브러리 가로채기는 4c에서 정한다.
2. **시계 이동 수단(REQ-537):** (가) agent로 `System.currentTimeMillis`·`Clock`·`LocalDateTime.now` 재정의, (나) 컨테이너 `libfaketime`. JVM 내부 시계 캐시와 `nanoTime` 기반 대기에 대한 영향을 스파이크로 먼저 검증한다.
3. **비 Boot classpath 수집(REQ-526a):** `dependency:copy-dependencies` 표준화 vs 사용자 shade/assembly jar 우선. **[해결: 4a spec §7.1]** 실행 jar 판정(shade/assembly·`Main-Class`·XML 네임스페이스 항목·`jdeps` 폐포) 통과 시 jar 사용, 아니면 `copy-dependencies` 폴백.
4. **생성기·실행기 구성과 클래스 접미사(REQ-550·551):** 기존 스킬 확장 vs 형태 전용 스킬 신설(3a·3b처럼). 스킬 수와 README 수치(REQ-570b)가 여기서 정해진다. **[해결: 4a spec §1.3]** 기존 스킬 확장(스킬 수 29 유지), 새 클래스 접미사 없음(F2 `*BatchBlackBoxTest`, F6a `*ScheduledBlackBoxTest`).
5. **readiness 로그 마커 설정 방식(REQ-520b①):** batch-map 직접 편집 vs `inspect-batch` 옵션. **[해결: 4b spec §7.1]** `inspect-batch --readiness-marker`·`--readiness-timeout`·`--fire-lead`가 `.bbtg/forms-readiness.json`에 저장하고 inspect가 매번 반영한다.
6. **기존 사유 접두와의 통합:** 위 닫힌 집합을 1~3b 접두 목록과 한 레지스트리로 합칠지. **[해결: 4a spec §1.3]** 별도 집합 `REASON_PREFIXES_FORMS`로 두고 3b 집합과 서로소임을 selftest로 확인한다. `coexisting_conflict:`는 3b 것을 같은 의미로 재사용한다.
7. **JVM 옵션 전달 경로(REQ-523):** `JAVA_TOOL_OPTIONS`에 JaCoCo 옵션과 병합 vs 엔트리포인트 래퍼 스크립트가 `<MainClass>` 앞에 배치. **[해결: 4a spec §1.3]** `JAVA_TOOL_OPTIONS`에 병합(JaCoCo 옵션 뒤에 `-Dk=v` 덧붙임, 허용 문자 집합 밖은 거부).
8. **런타임별 동거 작업 무력화 능력표(REQ-542a):** boot(현행 오버라이드 빈), spring(빈 후처리기 주입 가능 여부), plain(agent 필요 여부). 이 표가 plain 형태의 생성 가능 비율을 결정한다. **[4a는 Boot(F6a)만 해결: 4a spec §8.4. 비 Boot·F7은 4b spec §9.1 — Quartz·Executor·Timer는 재정의 또는 agent로 무력화, 스케줄러 없는 루프만 불가]**
9. **실행 샌드박스(4a spec 신규 결정, §7.3):** 비 Boot 서비스와 프로브는 외부 송신이 막힌 compose 내부 네트워크(`internal: true`)에서 DB·WireMock만 보며, 프로브는 프로브 스키마 전용 DB 계정을 쓴다(REQ-526d). 설정 주입이 실패해도 원래 DB·실제 외부 시스템에 닿지 않게 하는 fail closed 결정이다.

## 부록 C. 지원 API 목록(닫힌 집합)과 가정

지원 API(이 밖은 `form_unknown:`):
- F2: `@EnableBatchProcessing` + `JobLauncher.run`을 부르는 `main`, `CommandLineJobRunner`
- F3: `SchedulerFactoryBean`, `JobDetailFactoryBean`, `CronTriggerFactoryBean`, `SimpleTriggerFactoryBean`(JavaConfig·XML)
- F5: `StdSchedulerFactory`, `JobBuilder`, `TriggerBuilder`, `CronScheduleBuilder`, `SimpleScheduleBuilder`
- F6a: `ApplicationRunner`, `CommandLineRunner`, `@PostConstruct`, `@EventListener(ApplicationReadyEvent)` 안의 무한 루프
- F7·F8: `ScheduledExecutorService`(`Executors.newScheduledThreadPool`·`newSingleThreadScheduledExecutor`), `java.util.Timer`, (F7만) `TaskScheduler.schedule`, `SchedulingConfigurer`
- F9: cron-utils, cron4j, `main` 안의 시각 비교 루프, 1회 실행형 `main`

가정(사용자 확인 필요):
- A1. 9종 모두 Must로 둔다(사용자 요청 "이것들을 지원하도록"). 단 F9 자체 루프의 하드코딩 시각(REQ-537)은 실현 가능성 검증 전까지 Should다.
- A2. 기준 버전은 Java 17 / Spring 6 / Boot 3 / Maven 단일 모듈이고, 레거시 버전·Gradle·멀티 모듈은 어댑터 구조만 Must, 실제 지원은 Could(🔵)다.
- A3. F6a "시작 시 무한루프"는 Runner·`@PostConstruct`·`ApplicationReadyEvent` 안의 루프 코드로 한정한다. 기동 즉시 반복되는 `@Scheduled`는 F6b/F6c로 남고 `lifecycle=resident`만 붙는다.
- A4. F9 "main 함수의 크론 실행"에는 외부 OS cron이 `main`을 1회 실행하는 종료형도 포함한다.
- A5. F7 "Spring Boot 기반 타이머와 익스큐터"에는 `TaskScheduler` 빈을 직접 호출하는 프로그램 등록도 포함한다.

## 부록 D. 3-벤더 리뷰 반영 내역 (1라운드, 2026-10-20)

S = Claude Sonnet, G = GPT(`kiro gpt-5.6-terra`), M = Gemini(`agy gemini-3.8-flash-high`). 전 건 수용.

| 지적 | 판정 | 반영 |
|---|---|---|
| G-I1, M-I2, S-I10 동거 작업을 직렬화로 대신하는 모순 | 수용 | REQ-542 재작성(겹치면 `coexisting_conflict:` 미지원, 안 겹침이 확인될 때만 허용·증가분 단언), §1 안전 원칙, REQ-533c를 원래 주기 오염 단언으로 교체 |
| G-I2 Quartz `SCHED_NAME` 누락 | 수용 | REQ-511d·512b 기록, REQ-531a~c(세 값 특정·1행 확인·공유 JobStore 음성 fixture), 사유 `quartz_sched_ambiguous:` |
| G-I3, S-I4, M(부록 A) F6a vs F6b/F6c 충돌 | 수용 | F6a를 루프 코드로 한정(REQ-513 설명·(b)), A3·부록 A 갱신 |
| G-I4, S-I8 설정 재정의 실효 미검증·우선순위 | 수용 | REQ-521을 선택 규칙 표로, REQ-525 실효 검증 신설, 사유 `override_unverified:`, 음성 fixture |
| M-I1 `-D`가 앱 인자로 들어가는 문제 | 수용 | REQ-523 신설, 부록 B-7 |
| M-I4 prepare-test-env 누락 | 수용 | REQ-526 신설 |
| M-I5 kind 집합 누락 | 수용 | REQ-505 신설 |
| M-I6, S-I13 다중 소스 루트 | 수용 | REQ-504 제목에서 제외, REQ-589(Could, 🔵) 신설, §1 기준에 단일 모듈 명시 |
| M-I7 F9 1회 실행형 트리거 누락 | 수용 | REQ-534d |
| M-I8 `kind == quartz.jdbc` 스키마 오류 | 수용 | REQ-511c를 `kind == quartz_job`, `trigger.kind == quartz.jdbc`로 |
| M-I9 `db_per_test` 방언 제약 | 수용 | REQ-540a·b |
| M-I10, S-I3 W 정의 모호·효과 출처 | 수용 | 용어 절 W_R·N_R, REQ-513e·514e·516e `effects` |
| M-I11 run 라우팅이 접미사 기반 | 수용 | REQ-551a를 접미사 대응으로, 부록 B-4 |
| M-I12, S-I9 시간 예산 대상·임계값 | 수용 | REQ-596을 forms `--all` 단일 기준 1800초로, 근거 기재 |
| M-I13 REQ-586 "핵심 단언" 모호 | 수용 | 1차 `--all` 단언 집합으로 |
| M-I14, S-I14 E2E-F10 공백 | 수용 | E2E-F10 = 혼합 fixture 동거 작업 |
| M-I3 F7 fixture 이름 불일치 | 수용 | `tests/springboot-executor` 분리 |
| M-I15 fixture 수 불일치 | 수용 | 부록 A에 대상 fixture 열거 |
| S-I1 수단 자리표시자에 기댄 Must | 수용 | REQ-531d·533b·534b를 효과 기준으로, 시계 이동은 REQ-537(Should)로 분리 |
| S-I2 사유 접두 집합 미확정 | 수용 | "미지원 사유 접두(닫힌 집합)" 표, REQ-503b selftest |
| S-I5 REQ-594 제외 필드 누락 | 수용 | 제외 필드 전부 열거, (b) 기존 판정 필드 불변 단언 |
| S-I6 REQ-581(a) 판정 불가 | 수용 | lint 기반으로 재작성 |
| S-I7 준비 신호 약함·hang 미정의 | 수용 | REQ-520b~e(우선순위, 고정 유예 금지, 시한·분류) |
| S-I11 형태별 실패 경로 누락 | 수용 | REQ-536 신설 |
| S-I12 F9·F2 경계, `unknown` 없음 | 수용 | `form` 집합에 `unknown`, REQ-502c, REQ-510d, 부록 C 지원 API 목록 |
| S-I15 README 수치 미정 | 수용 | REQ-570b "설계 확정 후 채움", (a) 비교 범위를 셀로 한정 |
| S-I16 REQ-501d 한계·REQ-535 경로 | 수용 | `runtime_unknown:` 폴백, REQ-535 경로 열거 |

## 요구사항 역전파 (4a spec, 2026-10-20)

4a design spec(`docs/superpowers/specs/2026-10-20-batch-forms-4a-design.md` §15)에 맞춰 이 명세를 갱신했다. REQ-ID는 추가·삭제·재번호하지 않았다.

- 추적 매트릭스와 각 REQ 제목 아래에 "단계"(4a·4b·4c, 분할 REQ는 항목별) 추가. Coverage 줄 아래에 4a 대상 줄 추가(34개).
- REQ-502: `form`에 `F1r`·`ext` 추가.
- REQ-504: (e)를 (e1) `System.getProperty`(4a)와 (e2) `System.getenv`(4b)로 분리, (d)를 classpath 리소스 `Properties.load`로 한정(파일 시스템 경로는 (c)).
- REQ-505: (a) kind 목록에 `runner`(F1r) 추가.
- REQ-513: (b)를 "모든 `@Scheduled`·Quartz 진입점은 `lifecycle=resident`(form 불변)"로 일반화.
- REQ-521: `jvm_sysprop → overlay_file` 폴백은 4b로 이월, 4a는 검증 실패 시 `override_unverified:`.
- REQ-525: (a)를 상주형(기동 직후 효과 위치 확인)·종료형(사전 프로브 + 상관 행 확인)으로 재작성, (b)는 4a 형태에 해당 없음.
- REQ-526: (a)에 classpath 전략(실행 jar 판정 또는 copy-dependencies 폴백) 추가, (d) 신설(비 Boot 서비스의 외부 송신 차단 샌드박스).
- REQ-540: (a)·(c)·(d) 재작성, 사유 접두 표의 `jdbc_url_hardcoded:` 행 갱신.
- REQ-581: (a) 금지 토큰을 Boot 로더·패키징 리터럴과 `javax.`/`jakarta.` 접두로 한정(Batch API 이름은 1차 탐지기 소유).
- 부록 B: B-3·B-4·B-6·B-7 해결 표기, "실행 샌드박스" 결정(9번) 추가, B-5·B-8의 비 Boot 부분은 4b 이월.
- 사유 접두 표: `coexisting_conflict:`는 3b 집합 재사용으로 표시.


### 4a 계획 리뷰 1라운드 반영 (2026-10-20)

4a 구현 계획(`docs/superpowers/plans/2026-10-20-batch-forms-4a.md`)의 3-벤더 리뷰(GPT·glm-5·Claude Sonnet)와 이 명세에 대한 델타 리뷰(R-1~R-6)를 컨트롤러가 판정한 결과다. REQ-ID는 추가·삭제·재번호하지 않았다(REQ-504의 수용기준 (d)만 (d1)·(d2)로 나눴다). spec 쪽 변경은 4a spec §18 "구현 단계 정오표"에 있다.

- **R-1** REQ-502 (b)·(c)를 4a fixture로 다시 썼다: (b) `tests/springboot-resident`(F6a+F6b)·`tests/spring-batch-plain`(JavaConfig+XML F2), (c) `JobOperator`·`JobRegistry` 전용 시작 `main`·비 Boot `@Scheduled`. `tests/forms-mixed`·`CronExpression` 사례는 4b·4c로 표기. 매트릭스 단계 칸에 같은 내용.
- **R-2** 추적 매트릭스의 "수용 테스트" 칸을 4a 테스트 이름(selftest `REQ-5xx…` 이름, 하네스 id, E2E 단언 라벨)으로 채우고, 4b·4c 항목은 칸 안에 따로 표기했다. REQ-542의 4a 검증 레벨은 selftest·하네스·E2E-F6(E2E-F10은 4b).
- **R-3** REQ-504 (d) → (d1) classpath `Properties.load`[4a] / (d2) `quartz.properties`[4b]. 단계 줄과 매트릭스를 `4a(a·b·c·d1·e1) / 4b(d2·e2)`로.
- **R-4** REQ-503 (a)의 `reason`을 `generation_reasons[]`(1~3b batch-map과 같은 키)로.
- **R-5** REQ-525 (d)를 종료형(4a: F2)의 생성 전 프로브로 한정하고 "프로브 뒤 jar 변경"을 실패 조건에 더했다(상주형은 테스트 안 기동 직후 확인). REQ-501 (c)에 "진입점이 없으면 `--list` 메시지에 runtime 표시"를 더하고, 검증 레벨·부록 A의 fixture 수를 단계별로 고쳤다(4a: `spring-batch-plain`·`springboot-resident`·`forms-static` 11앱).
- **R-6** 머리말의 역전파 위치를 이 절로 고쳤다. REQ-552 (a)를 "try-with-resources 또는 `finally`/teardown의 `stop()`·`close()`"로(계획 리뷰 S-I13의 R-F1 규칙과 같게).
- **사유 접두 3개 추가**(계획 리뷰 G-I1·G-I2·S-I10): `build_unsupported:`(4a F2는 Maven만), `dialect_unsupported:`(4a 프로브는 MySQL/MariaDB만), `external_url_hardcoded:`(F2 외부 URL이 코드 리터럴). 사유 접두 표에 행 추가. REQ-541 단계 줄에 "4a의 F2는 base URL 하드코딩이면 (b) 대신 `external_url_hardcoded:`"를 적었다.

### 4a 구현 역전파 (Task 17·18, 2026-10-21)

- **REQ-552 (c) 추가**(Task 17 리뷰 수정 1라운드에서 생긴 check-test-code 규칙 `[SQL1]`): batch·scheduled 프로필에서 생성된 테스트나 setup SQL의 작은따옴표 안 `${KEY}`를 위반으로 보고한다. 단계 = 4a. REQ-552 단계 줄을 `4a(a, b의 overlay, c)`로, 매트릭스 수용 테스트 칸에 selftest `REQ-552c: SQL1 …`을 더했다. spec §18 정오표 E-18.
- 매트릭스 수용 테스트 칸을 실제 테스트 이름과 대조해 두 곳을 고쳤다: REQ-502의 selftest 이름(`REQ-502a·REQ-513b: form/lifecycle 매핑 9종`), REQ-510 (d)의 근거(`REQ-503a: job-operator → form_unknown:` selftest와 하네스 `inspect-batch(forms-static)`).
- **REQ-592 미완(🔴)**: 최종 회귀 게이트에서 `tests/e2e/listener/run_e2e.py --all`의 기능 단언 76건은 모두 PASS지만 `E2E-ALL` REQ-268 시간 상한(2400초)을 두 번 연속 넘었다(2473초, 2500초; 3b 완료 시 2326초). 상한은 올리지 않았다. E2E-L16이 하위 E2E(batch B8 등)를 통해 `run_selftests.py`를 다시 돌리며, 4a에서 selftest가 커진 것(전체 약 355초)이 원인으로 추정된다(케이스별 시간 기록이 없어 확인하지 못함). 상한 조정 또는 L16 축소는 판정 대상이다.
- **누수 정리 결함 수정**(`bbe726a`): 최종 게이트 중 1차 E2E-B10(SIGINT 후 누수 0)이 간헐 실패(3회 중 1회, 수정 1차 뒤 5회 중 1회)했다. docker events 실측으로 compose `run --rm`이 지우는 중인 컨테이너에 대한 `docker rm -f` 실패를 확인했고, `coverage_tools.leak_check`가 rm 실패 시 라벨 범위 ps가 빌 때까지(최대 15초) 재확인하도록, `kill_process_group`이 그룹 전체 종료를 기다리도록 고쳤다(재현 selftest `REQ-045: D3b`·`D3c`, run-batch-job). 수정 뒤 B10 10/10 PASS. REQ-595 근거에 포함.
- **Task 18 Fix round 1**(2026-10-21): 컨트롤러 판정으로 3a REQ-268(a) 상한을 2400 → 2700초로 개정하고(3a 명세 변경 이력), listener E2E에 케이스별 `[TIMING]` 줄을 더했다. 재실행 RUN_ID e4b7b0은 2503초로 상한 안이지만 E2E-L19 `REQ-232c`가 간헐 실패해 REQ-592는 🔴로 남는다.
- **최종 리뷰 수정 웨이브**(2026-10-21): REQ-501 (d)에 Boot 우선 규칙을 더했다 — Boot 기동만 하는 `main`이 있으면 앱은 `boot`이고 보조 비 Boot `main`은 `warning:` 근거로만 남는다(최종 리뷰 후속 9, 그 전에는 보조 `main` 하나로 Boot 앱 전체가 `runtime_unknown:`이 됐다). 진짜 충돌(한 `main`이 Boot·비 Boot로 분기)은 여전히 `runtime_unknown:`이며 fixture `tests/forms-static/runtime-conflict`를 그 형태로 바꿨다. REQ-552 (c) 문장을 한국어로 고쳤다. 그 밖의 수정(REQ-ID 추가 없음, 기존 수용기준의 보강): `run-batch-job --launch`도 비 Boot 사전 검사(REQ-526d·525d), 사전 검사가 `forms-probe.json` `entries[<이름>].verified`도 요구(REQ-525d), `generation: unsupported` 테스트 클래스 실행 거부(REQ-503a), 테스트 DB 비밀번호를 호스트 argv 밖 env로·`credential` 쿼리 마스킹·4자 미만 리터럴 제외(REQ-523a), `PROBE-*` 누수 문구(REQ-595a), `scan_resident` 예외 방어(REQ-594). 근거 selftest 이름은 `(F-1)`·`(F-2)`·`(F2)`·`(F5)`·`(F6)`·`(F15)`·`(F9)`·`(F10)` 접미사가 붙은 `REQ-5xx` 항목이다. spec §18 정오표 E-19~E-21.
- **Task 18 Fix round 2**(2026-10-21): 3a 결함(준비 게이트가 시한 뒤 끝난 조회의 '준비'를 성공으로 받음)을 재현 selftest 먼저 고쳤다(3a 명세 변경 이력). `listener --all` RUN_ID 669ef2 2524초 77/77 PASS → REQ-592 🟢, Coverage(4a) 34/34.

## 요구사항 역전파 (4b spec, 2026-10-22)

4b design spec(`docs/superpowers/specs/2026-10-22-batch-forms-4b-design.md` §15)에 맞춰 이 명세를 갱신했다. REQ-ID는 추가·삭제·재번호하지 않았다.

- **REQ-520** (b) 우선순위를 5단계로(사용자 마커 → agent 등록 마커 → 리스닝 포트 → 기동 시 DB 쓰기(대상 `QRTZ_TRIGGERS` 행) → 기동 로그 리터럴). (e) 스레드 덤프 수단을 `docker kill --signal=QUIT`로.
- **REQ-525** (b) 판정을 구간 단언으로(크론 `[fireAt−1s, fireAt+30s]`, 지연·주기 `[기동+d, 준비+d+주기/2]`).
- **REQ-531** (a) nudge 행 수 규칙(0 → 재시도, >1 → 즉시 실패).
- **REQ-533** (c) agent는 첫 실행만 당기고 원래 주기 불변, 원래 주기 > W_R이면 창 안 정확히 1회(E2E 독립 관측).
- **REQ-536** (b)·(c) 대조군 테스트 필수.
- **REQ-541** (b) 비 Boot 샌드박스의 하드코딩 `http` URL은 WireMock 별칭 + `@ResourceLock` 키, 그 밖은 `external_url_hardcoded:`.
- **REQ-511** (c) `configLocation` 출처, (d) `SCHED_NAME` 우선순위와 다중 스케줄러 식별. **REQ-512** (b) 기본값 규칙. **REQ-514** (c) 하드코딩 `SchedulingConfigurer`·람다 안 등록 미지원.
- **REQ-540** (b) 비 Boot 런타임은 4a E-7 범위(MySQL/MariaDB) 유지.
- **REQ-552** (b) agent 설정은 런처 전용(R-F4) + 정지(R-F1).
- **REQ-521** 폴백 규칙 본문 추가(종료형 재프로브, 상주형 `local_override` 정적 감지). **REQ-531** (e) `fire_lead_s`·ready-too-close·원래 발화 가드. **REQ-570** (b) 4b 수치(plugin 1.7.0, `tests/expected_counts.py`) — 계획 리뷰 S-I6.
- **REQ-525d·E2E-F2** 4a fixture `strictExport`는 `jvm_sysprop → overlay_file` 폴백으로 verified가 된다(4a 단언 "strictExport → override_unverified"를 대체, REQ-521 4b 항목).
- 부록 A fixture 표, 부록 B-1·B-5·B-8 해결 표기.


### 4b 구현 역전파 (Task 21, 2026-10-23)

- REQ-ID 추가·삭제·재번호 없음. 매트릭스 4b 행의 수용 테스트 칸을 실제 통과한 테스트 이름(selftest `check` 이름, 하네스 케이스 id, E2E 로그 라벨)으로 채우고 Status를 갱신했다. 4b 대상 26/26 green, 전체 37/45(남은 8개는 4c 몫).
- REQ-570 (b): 수치 단일 출처 `tests/expected_counts.py`(`HARNESS_CASES = 134`, `SELFTEST_SUITES = 21`, `PLUGIN_VERSION = "1.7.0"`, `SKILLS = 29`)를 다섯 E2E가 import한다. README 지원 표의 상태 셀은 KO/EN 모두 `supported(4b)`다(4a 표 관례 — 두 언어의 상태 셀이 같아야 한다는 E2E-F12 셀 대조 단언과 맞춘다).
- REQ-524 (b)·REQ-542: fix wave 리뷰 Minor 반영 — `InvokeLauncher`는 읽을 수 없는 batch-map 진입점 파일·지정했는데 없는 batch-map 디렉터리에서 docker 실행 전 실패하고(fail closed), env 금지 목록에 `GLIBC_TUNABLES`·접두 `MALLOC_`를 더했다(selftest `REQ-542a(Task 21 Minor #1·#2)`, `SEC (Task 21 Minor #3)`).
- REQ-533·REQ-542·REQ-522·REQ-524 (b)·REQ-531 (a)·REQ-553: 최종 리뷰 반영(REQ-ID 변경 없음) — 설치 뒤 agent 오류 신호(`BBTG_AGENT error=`·`result=error:`)는 suppress·pause 전용 역할에서도 런처가 정지 후 `agent neutralization failed: <줄>`로 실패시키고(분류 `BBTG_AGENT_ERROR`), `InvokeLauncher`의 agent 설정 삭제 실패는 경고 + `leak:true`, 같은 (class, method, line) 사이트 중복은 agent premain fail closed + 정적 `trigger_unavailable:`, env 금지 목록에 `AWS_`·`GOOGLE_`·`AZURE_`·`RES_`·`LOCALDOMAIN`·`HOSTALIASES`·`PERL5OPT`·`RUBYOPT`·`ZDOTDIR`, 2차 `QuartzMeta` 오버로드의 접두 검사(selftest `REQ-542a(final #1)`·`REQ-522a(final #2)`·`REQ-533b(final #6)`·`REQ-515a(final #6)`·`SEC (final #5)`·`REQ-531a(final #8)`).
- 관찰(4b 변경 아님): 1차 E2E는 RUN_ID가 기본 6자보다 길면(예: 10자) `examples/batch` strictJob setup의 `LEDGER.ACCOUNT varchar(20)`에 `CONCAT(tid, '-A')`가 넘쳐 실패한다(tid = `T` + RUN_ID + 8자). 최종 회귀는 6자 RUN_ID로 green이다.


### 4c 구현 역전파 (Task 18, 2026-10-25)

- REQ-ID 추가·삭제·재번호 없음. 매트릭스 4c 행의 수용 테스트 칸을 실제 통과한 테스트 이름으로 채우고 Status를 갱신했다. 4c 대상 18/18 green, 전체 45/45.
- 구현 중 바뀐 규칙은 4c spec §18 정오표(R-1~R-11, PF-1·PF-2, R4-a/b, T1~T18 판정)에 있다. 요구사항 본문에 영향을 주는 것: REQ-534(a) 일·요일 동시 제한은 cron4j AND·unix OR(R4-a), REQ-534(d) 비 GET HTTP 효과는 `WireMockStubs.count("<method>", …)`로 단언(T17-c, check-test-code BB2가 인정), REQ-536(d) 컨테이너 종료 직전 효과는 종료 뒤 재계수로 인정(T17-a).
- REQ-530·REQ-590(회귀 발견): 최종 회귀에서 E2E-F2(4a)가 간헐 실패했다(17회 중 4회). 동시 F2 컨테이너의 Spring Batch `createJobInstance`(SERIALIZABLE)가 MySQL `BATCH_JOB_INSTANCE` gap lock에서 교착했다(InnoDB `LATEST DETECTED DEADLOCK` 확인). `BatchLauncher` 메타 생성 게이트로 고쳤고(spec §18 T18-c, selftest `REQ-530a(T18): …`·`REQ-530a(T18 #1·#2·#4)`·`REQ-530a(final #2)`, 변이 KILLED), 수정 뒤 E2E-F2 9회 연속 + 최종 forms `--all` green.
- REQ-570(b): `tests/expected_counts.py` `HARNESS_CASES = 161`(134 + 4c 27), `PLUGIN_VERSION = "1.8.0"`, README KO/EN F9 행 `supported(4c)`, fixture 표 `java-cron-main` 1행(하위 앱 7개 괄호), "16개 fixture".

### 요구사항 역전파 (4c spec, 2026-10-24)

- REQ-ID 추가·삭제·재번호 없음. 4c spec(`docs/superpowers/specs/2026-10-24-batch-forms-4c-design.md`) §15를 수용기준 본문에 반영했다. 매트릭스 Status는 4c 행이 모두 🔴 planned 그대로이고, 수용 테스트 칸에 spec §12.2의 계획 E2E 라벨("E2E-F9 …")만 적었다.
- **REQ-505** (a): F9는 `cron_main`이고 1회 실행형도 같으며, lifecycle은 엔트리별로 정해져 `one_shot`만 `terminating`이다.
- **REQ-516**: (a)·(b)에 방언 기록, (c)에 비교 방식·폴링 간격 기록, (f) 추가 — 동적 식·모호한 (식, 호출 지점)·지원 밖 라이브러리 버전은 `trigger_unavailable:`.
- **REQ-502** (c): `CronExpression` 루프 앱은 spring-context 의존 때문에 `runtime == spring`, 그 엔트리는 `form == unknown`.
- **REQ-534**: (a) 분 단위 방언은 발화가 분 경계로 밀려 관측 창 = `fire_lead_s + 90`. (d) 1회 실행형 격리 = `db_per_test`(DB effects 있을 때) + WireMock `/t/<tid>/`, 프로브 판정.
- **REQ-537**: (a)를 "시각 읽기가 앱 범위 클래스 안이고 폴링 간격 < 비교 창일 때"로 한정, (b)를 프로세스 종료 원복 + E2E 독립 관측으로 구체화, (c) 추가 — 이동 미적용은 `clock shift not effective`로 구분.
- **REQ-536** (d): spec §9 표로 구체화. 예외를 잡는 `hand_rolled` 루프는 실패 케이스 없이 `notes`에 사유를 남긴다.
- **REQ-540** (a): 1회 실행형 F9 예외(`db_per_test`, spec §8.3). **REQ-552** (b): 시계 이동 설정도 launcher 소유(R-F4 확장). **REQ-570** (b): 4c 수치(plugin 1.8.0)와 README fixture 표 = `FIXTURES` 단언.

## 요구사항 역전파 (4d spec, 2026-11-14)

출처: `docs/superpowers/specs/2026-11-14-batch-forms-4d-design.md`. 사용자 지시(2026-11-14): "남아있는 요구사항 마저 구현"하고 REQ-588(Java 8)도 넣는다. 현장 프로젝트는 Maven·Gradle·Ant·Eclipse, Spring Boot와 순수 Java가 섞여 있다. 테스트 위치는 사용자 결정에 따라 "프로젝트 안 + Java 8 문법"이다(spec D1).

| 변경 | 내용 |
|---|---|
| 승격 | REQ-585·586·587·589: Could → Must, 단계 4d. REQ-588: Won't → Must. 수용기준을 E2E-V1~V8 기준으로 구체화했다. |
| 확장 | REQ-586 (b) Boot 2 `@Scheduled`, (c) listener·dbjob의 Boot 2 처리. REQ-589 (b) Gradle 멀티 모듈, (c) 비표준 소스 루트. |
| 신설 | REQ-597 Ant, REQ-598 Eclipse, REQ-599 빌드 판정·어댑터·lint, REQ-600 Java 수준·이미지·release, REQ-601 지원 클래스 Java 8 호환·수준 검사, REQ-602 Ant·Eclipse 테스트 실행기, REQ-603 Batch 4 메타 방언, REQ-604 모듈 선택, REQ-605 variants 시간 예산(Should), REQ-606 README 지원 빌드·버전 표. |
| 사유 접두 | `java_level_unknown:`·`java_level_unsupported:` 신설, `build_unsupported:` 의미 확장. |
| E2E | 새 하네스 `tests/e2e/variants/run_e2e.py`(E2E-V1~V8). forms `--all` 예산(REQ-596)과 분리. |
| 구현 정오(2026-11-15) | REQ-587(a) jar 이름 집합 → artifactId 집합(R-25). REQ-588(b) `clock=yes` → `clock=<batch-map agent.clock 유무>`(cron4j → no; Java 8 시계 이동 E2E 없음은 알려진 공백). REQ-594(a) 허용 추가 = runtime 7종 + project 2종 + `--list` `build`·`modules`(R-18). REQ-606(a) 셀 규칙(R-26). 새 사유 문구(`maven pom unreadable`·`ant build file unreadable`·`eclipse classpath unreadable`·`tool JDK javac not found`·`trigger_unavailable: ant <javac> compiles without line numbers …`)는 기존 접두 안의 문구라 접두 표는 바뀌지 않는다. 전체 목록은 4d spec §18. |
