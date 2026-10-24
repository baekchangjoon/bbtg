# 배치 실행 형태 확장 4a — 공통 기반 + 비 Boot Spring Batch(F2) + 시작 시 무한루프(F6a) 설계

> 작성일 2026-10-20. 요구사항명세 `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(이하 "요구사항", REQ-501~596)의 4a 범위를 구현한다. 3b 브랜치 HEAD `493f5c4` 위의 `batch-forms-expansion` 브랜치에 쌓는다.
> 4차는 세 단계로 나뉜다(2026-10-20 사용자 결정). **4a**(이 문서): 런타임 분류·비 Boot 컨테이너화·설정 주입·형태 레지스트리 + F2 + F6a. **4b**: 즉시 실행 수단(agent 등) + F3·F5·F7·F8 + 비 Boot 상주형 기동 판정. **4c**: F9 + 시계 이동.
> 선행 설계: 1차 `2026-10-16-batch-blackbox-support-design.md`(이하 "1차 spec"), 2차 `2026-10-17-scheduled-blackbox-support-design.md`(이하 "2차 spec"), 3b `2026-10-19-dbjob-blackbox-support-design.md`(이하 "3b spec").
> 리뷰: 3-벤더 1라운드 반영본(§17).

## 1. 배경과 결정

### 1.1 현행의 막힘

bbtg의 실행 경로는 세 곳에서 Spring Boot를 전제한다(요구사항 §0).

1. **컨테이너 엔트리포인트:** compose 서비스가 `java -jar /app/app.jar`(Boot fat jar) 또는 `PropertiesLauncher` + `-Dloader.path=BOOT-INF/...`로 기동한다(`skills/prepare-test-env/cli.py:290-379`, `skills/generate-batch-tests/SKILL.md:102-118`).
2. **설정 주입:** 실행 인자가 Boot 명령행 프로퍼티(`--spring.batch.job.name=…`, `--spring.datasource.url=…`)이고, DB 접속은 `SPRING_DATASOURCE_*` 환경변수다.
3. **빌드·프로브:** `package_command`가 Gradle `bootJar`/Maven `package`(fat jar 전제)이고(`common_lib/coverage_tools.py:891`), `startup_probe.manifest_is_boot_loader`가 Boot 매니페스트를 요구한다(`common_lib/startup_probe.py:48`).

반면 실행 헬퍼의 모양은 런타임과 무관하다. `BatchLauncher`는 `docker compose run <service> <앱 인자>`이고(`generate-batch-tests/templates/BatchLauncher.java:44-50`), `ScheduledLauncher`는 "기동 → DB 폴링 → SIGTERM 정지"다(`generate-scheduled-tests/templates/ScheduledLauncher.java:154-264`). JaCoCo agent는 `JAVA_TOOL_OPTIONS`로 붙어 명령행을 건드리지 않는다(`run-batch-job/cli.py` `jacoco_opts`). 따라서 4a는 **엔트리포인트·설정 주입·빌드의 Boot 전제를 런타임 어댑터 뒤로 옮기고**, 헬퍼는 재사용한다.

### 1.2 사용자 결정 (2026-10-20)

| 결정 | 선택 | 의미 |
|---|---|---|
| 분할 | 3단계(4a/4b/4c) | 4a가 4b·4c의 기반이 되고, 단계마다 E2E까지 완료한다. |
| 스킬 구성 | **기존 스킬 확장** | 수명(lifecycle)으로 나눈다. 종료형(F2, 4c의 F9 1회형) → `generate-batch-tests`/`run-batch-job`. 상주형(F6a, 4b의 F3·F5·F7·F8, 4c의 F9 루프) → `generate-scheduled-tests`/`run-scheduled-job`. 스킬 수 29 유지. |
| 비 Boot classpath | **기존 실행 jar 우선 + 폴백** | 빌드가 이미 실행 가능한 jar를 만들면 그것을 쓰고, 아니면 bbtg가 `mvn dependency:copy-dependencies`로 `lib/`를 만든다(§7.1). |
| 진행 | 위임 | "추천대로 진행하고 E2E까지 완료 후 보고". PR·머지는 사용자에게 묻는다. |

### 1.3 컨트롤러 결정(요구사항 부록 B 중 4a 해당분)

| 부록 B | 결정 | 근거 |
|---|---|---|
| B-3 classpath | §7.1 판정 기준 | — |
| B-4 스킬·접미사 | 위 사용자 결정. **새 클래스 접미사를 만들지 않는다.** F2는 `*BatchBlackBoxTest`, F6a는 `*ScheduledBlackBoxTest` | 실행기가 같으므로 `commands/run.md` 라우팅이 그대로 성립한다(REQ-551a). |
| B-5 readiness 마커 | 4a는 정하지 않는다(4b) | F2는 종료형이라 준비 판정이 없고, F6a는 Boot라 2차 `Started` 로그 프로브를 쓴다. 비 Boot 상주형은 4b에서 처음 나온다. |
| B-6 사유 접두 통합 | 새 집합 `common_lib/forms.REASON_PREFIXES_FORMS`. 3b `dbjob_judge.REASON_PREFIXES`와 합치지 않고, 두 집합이 서로소인지 selftest로 확인한다. `coexisting_conflict:`는 3b에 이미 있으므로 **같은 의미로 재사용**하고 4차 집합에서는 뺀다 | 3b 판정 코드·selftest를 건드리지 않는다(REQ-593). |
| B-7 JVM 옵션 전달 | **`JAVA_TOOL_OPTIONS`에 병합**. 실행기가 JaCoCo 옵션 뒤에 `-Dk=v`를 공백으로 덧붙인다. 허용 문자 집합(§9.2) 밖이면 거부(fail closed) | JVM이 이 변수를 JVM 옵션으로 읽으므로 앱 인자로 새지 않는다(REQ-523a). 엔트리포인트 래퍼 스크립트가 필요 없다. |
| B-8 동거 무력화 표 | 4a는 Boot(F6a)만(§8.4) | — |
| (신규) 실행 샌드박스 | 비 Boot 서비스와 프로브는 **외부 송신이 막힌 compose 내부 네트워크**에서 DB·WireMock만 보며, 프로브는 프로브 스키마 전용 DB 계정을 쓴다(§7.3) | 설정 주입이 실패해도 SUT가 원래 DB·실제 외부 시스템에 닿지 못해야 한다(fail closed). |

### 1.4 목표

- 모든 진입점에 `runtime`·`form`·`lifecycle`을 기록하고, 기존 판정 필드는 바꾸지 않는다(REQ-501~503, 594).
- F2(JavaConfig `main` + `JobLauncher`, XML + `CommandLineJobRunner`)를 1차와 같은 품질로 테스트한다(REQ-510, 530).
- F6a(Boot 앱의 Runner·`@PostConstruct`·`ApplicationReadyEvent` 루프)를 "관측 후 정지"로 테스트한다(REQ-513, 522, 532).
- 비 Boot 앱을 컨테이너화하고 `-D`·overlay 파일로 설정을 주입하며, 주입이 실제로 적용됐는지 확인한다(REQ-521, 523~526).
- 4b·4c가 형태를 추가할 때 고칠 곳이 레지스트리·어댑터로 모이게 한다(REQ-580, 581).

### 1.5 비목표(4a)

- 비 Boot 상주형(F3·F5·F7·F8·F9 루프)과 그 준비 판정(REQ-520) — 4b·4c.
- 하드코딩 스케줄 즉시 실행(Java agent 등) — 4b.
- `System.getenv` 출처와 `env` 주입(REQ-504e2, 524b) — 4b.
- `jvm_sysprop` 실패 시 `overlay_file`로 자동 전환(REQ-521 표의 폴백) — 4b. 4a에서 `jvm_sysprop` 검증 실패는 `override_unverified:` 미지원이다.
- Gradle·멀티 모듈·Java 11/Spring 5·Boot 2(REQ-585~589, Could).
- `JobOperator`·`JobRegistry`로만 Job을 시작하는 F2(REQ-510d: `form_unknown:`).
- Spring Batch 메타 테이블 접두 변경(`tablePrefix`) — §14.

## 2. 4a 요구사항 범위

| 묶음 | 4a에서 구현(대상) | 4b·4c로 이월 |
|---|---|---|
| 분류 | REQ-501, 502, 503, 504(a·b·c·d·e1), 505(`batch_job`·`runner`·`resident_loop`) | 504(e2) `System.getenv`, 505의 `executor_task`·`cron_main`·비 Boot `quartz_job` |
| 탐지 | REQ-510, 513 | 511, 512, 514, 515, 516 |
| 컨테이너화·주입 | REQ-521(4a 행), 523, 524(a), 525(a·c·d), 526 | 520, 524(b), 525(b)(스케줄 재정의 — 4a 형태에 해당 없음), REQ-521 폴백 |
| 정지·트리거 | REQ-522, 530, 532 | 531, 533, 534, 536, 537 |
| 격리 | REQ-535, 540, 541(a: F6a Boot·F2 `jvm_sysprop`), 542 | 541 나머지(비 Boot 상주형) |
| 파이프라인 | REQ-550, 551, 552(a·b의 overlay), 553 | 552(b) 즉시 실행·시계 이동 해제 |
| 확장 | REQ-580, 581 | — |
| 문서·회귀 | REQ-570, 571(F2·F6a), 590~596 | 571(나머지 형태) |

요구사항 문서에 "단계" 열을 추가해 위 배정을 기록하고, 4a 완료는 "단계 = 4a"인 수용기준 항목 전부 green으로 판정한다(§15).

## 3. 아키텍처

```
inspect-batch --list
  ├─ runtime_adapters.classify(project) → runtime, runtime_evidence        (§4)
  ├─ detect.py (F1 Job·Runner) + detect_plain_batch.py (F2) + detect_resident.py (F6a)  (§6)
  ├─ detect_sched.py (F4·F6b·F6c, 변경: lifecycle만 추가)
  ├─ forms.annotate(entry) → form, lifecycle, family, reason 검사          (§5)
  └─ forms-probe.json 소비 → override_unverified:                          (§9.3)
prepare-test-env → render_plain.py(비 Boot 서비스·샌드박스 네트워크)        (§7)
run-batch-job --probe-forms → .bbtg/artifacts/test-env/forms-probe.json   (§9.3, F2 생성 전 필수)
generate-batch-tests (F2 패턴) / generate-scheduled-tests (F6a 패턴)
run-batch-job / run-scheduled-job
check-test-code --profile batch|scheduled (R-F1·R-F2)                     (§10.3)
```

### 3.1 신설·변경 파일

| 파일 | 신설/변경 | 역할 |
|---|---|---|
| `skills/common_lib/runtime_adapters/{__init__,base,boot,spring,plain,registry,lint}.py` | 신설 | 런타임 어댑터 계약·구현·레지스트리·lint(§4) |
| `skills/common_lib/forms.py` | 신설 | 형태 레지스트리, 사유 접두, `annotate()`·`check_reason()`(§5) |
| `skills/common_lib/config_sources.py` | 신설 | 비 Boot 설정 출처 해석(§6.4) |
| `skills/inspect-batch/detect_plain_batch.py` | 신설 | F2 탐지(§6.2) |
| `skills/inspect-batch/detect_resident.py` | 신설 | F6a 탐지·기동 차단 그래프(§6.3) |
| `skills/inspect-batch/cli.py` | 변경 | 어댑터·forms 호출, 새 필드 기록, `kinds` 요약 튜플에 `resident_loop` 추가, forms-probe 소비 |
| `skills/inspect-batch/render.py` | 변경 | `resident_loop`를 scheduled 렌더러로 분기(루프 클래스·메서드·관측 대상 표시) |
| `skills/inspect-batch/detect.py`, `detect_sched.py` | 변경 | `lifecycle`·`form` 기록만(판정 불변) |
| `skills/common_lib/entry_point.py` | 변경 | kind `resident_loop` 매핑, `file_stem` 규칙(§5.2) |
| `skills/plan-tests/cli.py` | 변경 | `SCHEDULED_KINDS`에 `resident_loop` 추가, 케이스 축 "관측 대상"(§5.2) |
| `skills/dependency-map`, `scan-test-assets`, `derive-test-data` | 변경 | `resident_loop` 처리(§5.2) |
| `skills/prepare-test-env/cli.py`, `render_plain.py`(신설) | 변경·신설 | 비 Boot 서비스·샌드박스 네트워크 렌더링은 `render_plain.py`에만 둔다(lint 범위 분리, §4.3) |
| `skills/common_lib/coverage_tools.py`, `startup_probe.py` | 변경 | `package_command`가 어댑터 빌드 명령을 쓴다. `find_app_jar`가 `original-*.jar`를 제외한다 |
| `skills/run-batch-job/cli.py`, `SKILL.md` | 변경 | `--probe-forms`(§9.3), `--jvm-prop`, overlay 정리, 누수 검사에 overlay 포함 |
| `skills/generate-batch-tests/SKILL.md`, `templates/BatchLauncher.java` | 변경 | F2 패턴(§9), sys prop `test.batch.jvm-props`·`test.batch.overlay-dir`, run record `forced`·`leak` |
| `skills/generate-scheduled-tests/SKILL.md`, `templates/ScheduledLauncher.java` | 변경 | F6a 패턴(§8), `startResident`·`awaitEffect` |
| `skills/run-scheduled-job/cli.py` | 변경 | F6a 클래스 실행(프로퍼티 경로 재사용) |
| `skills/check-test-code/cli.py` | 변경 | 규칙 R-F1·R-F2(§10.3) |
| `commands/create.md`, `commands/run.md` | 변경 | 라우팅 표에 form·runtime 열(접미사 불변) |
| `docs/batch-forms.md` | 신설 | 형태 추가 지침(REQ-580a) |
| `tests/spring-batch-plain/`, `tests/springboot-resident/`, `tests/forms-static/` | 신설 | fixture(§12.1) |
| `tests/e2e/forms/run_e2e.py`, `README.md` | 신설 | E2E(§12.3) |
| `examples/forms/f2/`, `examples/forms/f6a/` | 신설 | 고정 산출물(REQ-571) |

## 4. 런타임 어댑터 (`skills/common_lib/runtime_adapters/`)

3b `dbjob_adapters`와 같은 구조다. 런타임·버전별 사실은 어댑터 클래스에만 있다(REQ-581).

### 4.1 계약 (`base.RuntimeAdapter`)

런타임은 **앱 단위**, 실행 클래스(`main`)는 **진입점 단위**다.

| 멤버 | 타입 | 뜻 |
|---|---|---|
| `id` | `str` | `boot3`, `spring6`, `plain_java17` |
| `runtime` | `str` | `boot` / `spring` / `plain` |
| `matches(project) -> Evidence \| None` | 메서드 | 앱이 이 런타임이라는 근거. `Evidence(score:int, reasons:list[str])` |
| `entry_main(project, entry) -> MainInfo \| None` | 메서드 | 진입점별 `main` FQN과 기동 방식(`spring_application`/`annotation_context`/`xml_context`/`command_line_job_runner`/`plain`) |
| `package_command(build) -> list[str]` | 메서드 | boot: 현행 그대로. spring·plain: `mvn -q -DskipTests package` |
| `classpath_strategy(project, jar) -> Classpath` | 메서드 | §7.1. boot는 `Classpath("boot_fat_jar", …)` 고정 |
| `compose_entrypoint(cp) -> list[str]` | 메서드 | boot: `["java","-jar","/app/app.jar"]`(현행). spring·plain: `["java","-cp","/bbtg-overlay:" + cp.runtime_path]` — **`main`을 포함하지 않는다**. 실행기가 앱 인자 맨 앞에 `main` FQN을 넣는다(§9.1) |
| `override_via(source) -> str` | 메서드 | 요구사항 REQ-521 표의 `via` |
| `job_launch_args(entry) -> list[str]` | 메서드 | §9.1 표의 접두 인자. spring은 `[main FQN, ...]`으로 시작 |
| `startup_signal() -> str` | 메서드 | boot: `started_log`. spring·plain: `none`(4b에서 확장) |

`registry.ADAPTERS = [Boot3Adapter, Spring6Adapter, PlainJava17Adapter]`. `registry.classify(project)`는 모든 어댑터의 `matches`를 부르고 점수가 가장 높은 하나를 고른다. 최고 점수가 둘 이상이면(REQ-501d) 앱의 모든 진입점이 `runtime_unknown:`.

### 4.2 판정 근거(`matches`)

> §18 정오표 E-13: boot3의 10점 근거에 `new SpringApplication(…)`(뒤이어 `app.run(args)`)을 더한다.

| 어댑터 | 근거(점수) |
|---|---|
| `boot3` | 어떤 `main`이 `SpringApplication.run`/`SpringApplicationBuilder`를 호출(10), `@SpringBootApplication`(5), `spring-boot-maven-plugin`(2), Boot parent/BOM 3.x(1) |
| `spring6` | 어떤 `main`이 `new AnnotationConfigApplicationContext`/`ClassPathXmlApplicationContext`/`GenericXmlApplicationContext`를 호출(10), XML Job 정의가 있고 `spring-batch-core`가 의존성에 있음(8, `CommandLineJobRunner`로 기동), `spring-context` 6.x(1) |
| `plain_java17` | `public static void main`이 있고 Spring 의존성이 없음(10) |

한 앱에 `main`이 여러 개인 것은 정상이다(F2 fixture). 진입점마다 `entry_main`이 자기 `main`을 정한다: JavaConfig Job은 그 Job을 `getBean`으로 실행하는 `main`(§6.2), XML Job은 `CommandLineJobRunner`. 한 Job을 실행하는 `main`이 둘 이상이면 그 진입점만 `runtime_unknown:`(근거: 후보 목록). 서로 다른 런타임의 `main`(예: `SpringApplication.run`과 `ClassPathXmlApplicationContext`)이 같은 앱에 있으면 점수가 같아지므로 앱 전체가 `runtime_unknown:`이다.

### 4.3 런타임 리터럴 lint (`runtime_adapters/lint.py`)

3b `dbjob_adapters/lint.py`와 같은 방식이다.
- **대상(모듈 단위):** `inspect-batch/detect_plain_batch.py`, `detect_resident.py`, `common_lib/forms.py`, `common_lib/config_sources.py`, `prepare-test-env/render_plain.py`, `run-batch-job/cli.py`의 `probe_forms` 모듈(§9.3, 신설 `run-batch-job/probe_forms.py`), `generate-batch-tests/SKILL.md`·`generate-scheduled-tests/SKILL.md`의 4a 절(`<!-- forms:begin -->`~`<!-- forms:end -->` 표식 사이).
- **금지 토큰:** Boot 로더·패키징 리터럴(`bootJar`, `BOOT-INF`, `PropertiesLauncher`, `JarLauncher`, `spring-boot-maven-plugin`), `javax.`·`jakarta.` 접두.
- Spring Batch API 이름(`JobBuilder` 등)은 1차 탐지기(`detect.py`)가 소유하는 기존 패턴이므로 금지 토큰에 넣지 않는다. 요구사항 REQ-581a를 이에 맞게 고친다(§15).
- 주석·`text` 펜스는 가린다. `missing_targets`가 비어야 한다.

## 5. 형태 레지스트리 (`skills/common_lib/forms.py`)

### 5.1 구성

```python
FORMS = {
  "F1":  Form(kind="batch_job",        lifecycle="terminating", family="batch",     runtimes=("boot",)),
  "F1r": Form(kind="runner",           lifecycle="terminating", family="batch",     runtimes=("boot",)),
  "F2":  Form(kind="batch_job",        lifecycle="terminating", family="batch",     runtimes=("spring",)),
  "F4":  Form(kind="quartz_job",       lifecycle="resident",    family="scheduled", runtimes=("boot",)),
  "F6a": Form(kind="resident_loop",    lifecycle="resident",    family="scheduled", runtimes=("boot",)),
  "F6b": Form(kind="scheduled_method", lifecycle="resident",    family="scheduled", runtimes=("boot",)),
  "F6c": Form(kind="scheduled_method", lifecycle="resident",    family="scheduled", runtimes=("boot",)),
  # 4b·4c가 F3·F5·F7·F8·F9를 추가한다.
}
REASON_PREFIXES_FORMS = ("runtime_unknown:", "form_unknown:", "config_source_dynamic:",
                         "override_unverified:", "trigger_unavailable:", "jdbc_url_hardcoded:",
                         "quartz_sched_ambiguous:", "readiness_unknown:",
                         "build_unsupported:", "dialect_unsupported:", "external_url_hardcoded:")   # 마지막 3개: §18 정오표 E-7
```

- 종료형 Runner(기존 `kind=runner`, 예: `PurgeRunner`)는 사용자 9분류에 없다. `form="F1r"`로 기록한다.
- 3a·3b kind(`message_listener`·`db_job`)는 9분류 밖이다. `form="ext"`, `lifecycle="resident"`를 기록하고 판정은 바꾸지 않는다(REQ-594).
- 모든 `@Scheduled`·Quartz(F4·F6b·F6c)는 상주 프로세스에서 돌므로 `lifecycle="resident"`다. 요구사항 REQ-513b의 "기동 즉시 반복되는 `@Scheduled`에 resident 추가"는 이 일반 규칙에 포함된다(§15).
- `annotate(entry, runtime)`는 kind·runtime·탐지 결과로 form을 정하고 `lifecycle`·`family`를 채운다. 결정할 수 없으면 `form="unknown"` + `form_unknown:`.

### 5.2 kind `resident_loop`

| 소비자 | 변경 |
|---|---|
| `entry_point.load_batch_map` | 기존 kind 분기는 그대로 두고 `resident_loop` 분기만 추가: `StartMethod(class=loop.class, method=loop.method, role="resident")` |
| `entry_point` 파일명 | `scheduled_file_stem(class, method)`을 그대로 쓴다. 예: `HeartbeatRunner.run` → `heartbeat-runner-run`, batch-map 파일 `<stem>.json`, 테스트 클래스 `HeartbeatRunnerRunScheduledBlackBoxTest` |
| `inspect-batch/cli.py` | `kinds` 요약 튜플에 `resident_loop` |
| `inspect-batch/render.py` | scheduled 렌더러 사용. "트리거" 열 대신 "관측 대상"(§6.3 `observe.target`) |
| `plan-tests` | `SCHEDULED_KINDS`에 추가. 케이스 축: 발화 시각 대신 `observe.target`·`min_effects`. 주기 키가 있으면 "주기 축소" 케이스 1개 추가 |
| `dependency-map`·`scan-test-assets`·`derive-test-data` | `scheduled_method`와 같은 경로. `derive-test-data`는 `observe.target`의 테이블에 기준 데이터를 만든다 |

스킬마다 양성 selftest 1개와 `springboot-resident` 골든 1개(REQ-505b).

### 5.3 사유 접두 검사

3b `dbjob_judge.REASON_PREFIXES`(참고): `unsupported_version:`, `nudge_failed:`, `unresolved_property:`, `no_isolation:`, `injection_unavailable:`, `coexisting_conflict:`, `target_reexec:`, `persistent_schedule:`, `non_sql_storage:`, `schedule_disabled:`, `unsupported_time_type:`.

`forms.check_reason(reason)`는 `REASON_PREFIXES_FORMS` ∪ 3b `REASON_PREFIXES`에 없는 접두면 `ValueError`. 4a가 만드는 모든 `reason`은 이 함수를 거친다. selftest: 두 집합이 서로소, 4a fixture 전체의 `reason`이 합집합 안(REQ-503b).

## 6. 탐지

### 6.1 batch-map 새 필드

| 필드 | 값 | 대상 |
|---|---|---|
| `runtime` | `boot`/`spring`/`plain` | 전 진입점(앱 단위 값 복사) |
| `runtime_evidence` | `{adapter, score, reasons[]}` | 전 진입점 |
| `form` | `F1`·`F1r`·`F2`·`F4`·`F6a`·`F6b`·`F6c`·`ext`·`unknown` | 전 진입점 |
| `lifecycle` | `terminating`/`resident` | 전 진입점 |
| `launch.runtime_main` | `{main, style, args_format}` | F2 |
| `overrides` | `[{key, source, via}]` | F2·F6a |
| `classpath` | `{strategy, jar, lib_dir, checks}` | F2(비 Boot) |
| `observe` | `{target, window_s, min_effects}` | F6a(§6.3) |
| `cohabitants` | `[{name, controllable, effects, blocked_by}]` | F6a |
| `cohabitants_uncontrolled` | `[이름]` | F6a(§8.4) |
| `probe` | `{required: true, verified: bool\|null}` | F2 |

REQ-594 골든 비교는 위 필드를 뺀 나머지가 4a 전후 같음을 단언하고, `trigger.kind`·격리 모드·`generation`·사유 값이 바뀌지 않았음을 따로 단언한다. 출력 JSON의 키 순서는 기존 `sort_keys` 규칙을 따른다.

### 6.2 F2 (`detect_plain_batch.py`)

`runtime == "spring"`인 앱에서만 돈다.

**JavaConfig.** `@EnableBatchProcessing`(또는 `DefaultBatchConfiguration` 상속) 설정 클래스의 `@Bean Job` 메서드에서 Job 이름을 얻는다(1차 `detect._JOB_BUILDER` 재사용). 그 Job을 실행하는 `main`을 찾는다: `main` 본문에서 `ctx.getBean(JobLauncher.class).run(<job>, <params>)`의 `<job>` 출처가
- `ctx.getBean("<name>", Job.class)` 리터럴 → 고정 Job. `args_format = "k=v..."`.
- `ctx.getBean(args[0], Job.class)` → `args_format = "<jobName> k=v..."`.
- 그 밖(리플렉션·조건 분기) → `form_unknown:`.

`<params>` 구성: `main`이 인자 `k=v`를 `JobParametersBuilder.addString(k, v)`(식별 파라미터, 기본값)로 옮기는 루프가 있으면 `bbtg.tid`를 실을 수 있다. 고정 키만 넣으면 `trigger_unavailable:`("main does not forward key=value args to JobParameters"). 정적 판정이 틀릴 수 있으므로 §9.3 프로브가 `BATCH_JOB_EXECUTION_PARAMS`에 `bbtg.tid`가 **식별 파라미터(`IDENTIFYING='Y'`)**로 기록됐는지 확인한다.

종료 코드: `main`의 `System.exit(<expr>)`가 `BatchStatus`/`ExitStatus`에 따르면 그 매핑을 기록하고, 없으면 `exit_code.generator = "none"`(1차와 같은 값).

**XML.** `src/main/resources/**/*.xml`에서 `<batch:job id="…">`(또는 기본 네임스페이스 `<job>`)을 찾는다. 실행은 `org.springframework.batch.core.launch.support.CommandLineJobRunner <jobPath> <jobId> k=v…`이고, `k=v`는 `DefaultJobParametersConverter`로 그대로 식별 파라미터가 되므로 `bbtg.tid` 전달이 항상 가능하다. `launch.runtime_main = {main: <CommandLineJobRunner FQN>, style: "command_line_job_runner", args_format: "<xml> <jobId> k=v..."}`.

종료 코드(`SimpleJvmExitCodeMapper`, spring-batch-core 5.1.x): `COMPLETED → 0`, `FAILED`와 일반 오류(컨텍스트 로드 실패 포함) → `1`, `JOB_NOT_PROVIDED`·`NO_SUCH_JOB → 2`. 매핑되지 않은 상태(`STOPPED`, `UNKNOWN` 등)는 `1`이다(매퍼의 기본값 `JVM_EXITCODE_GENERIC_ERROR`). exit `1`이 "Job FAILED"인지 "기동 실패"인지는 상관 행 유무로만 가른다(§10.4).

나머지(스텝·reader/processor/writer·테이블 접근·`parallel_safety`·`external_isolation`)는 1차 `detect.analyze_job`을 그대로 부른다. XML Job의 스텝은 `<batch:step>`·`<batch:tasklet ref>`·`<batch:chunk reader=… writer=…>`의 빈 참조를 XML `<bean id class>`로 해석해 같은 분석에 넘긴다.

**배치 인프라.** 비 Boot 앱은 `JobRepository`·`JobLauncher`·DataSource·트랜잭션 관리자를 스스로 정의한다(fixture도 그렇다). 메타 테이블은 1차의 `batch.schema_init.provision_required` 경로로 `docker/init-db/01-spring-batch-schema.sql`을 둔다 — 비 Boot는 항상 `provision_required = true`다(자동 초기화가 없다).

### 6.3 F6a (`detect_resident.py`)

`runtime == "boot"`에서 돈다.

**후보와 루프.** 후보 메서드: ① `@PostConstruct` ② `ApplicationRunner.run`/`CommandLineRunner.run` ③ `@EventListener(ApplicationReadyEvent.class)`/`ApplicationListener<ApplicationReadyEvent>`. 메서드 본문, 또는 그 안에서 `new Thread(…)`·`executor.submit(…)`·`CompletableFuture.runAsync(…)`로 넘기는 람다·메서드 참조의 본문(1단계 호출까지)에서 **종료 조건 없는 루프**를 찾는다: `while (true)`, `for (;;)`, `while (!Thread.currentThread().isInterrupted())`, `while (running)`(필드 `running`을 `false`로 바꾸는 곳이 shutdown 훅·`@PreDestroy`뿐). 루프가 스레드로 넘겨졌는지(`threaded`) 메인 스레드에서 직접 도는지(`inline`)를 기록한다. 주기: 루프 안 `Thread.sleep(<expr>)`·`TimeUnit.X.sleep(<expr>)`의 `<expr>`가 `@Value("${k:def}")` 필드면 `period.source={"key":k}`, 리터럴이면 `period.literal_ms`.

**기동 차단 그래프.** (§18 정오표 E-4: Batch 자동 실행 노드와 inline 초기화 루프의 차단 범위를 정정한다.) Boot 3 순서는 컨텍스트 refresh(`@PostConstruct` 포함) → `Started … in N seconds` 로그 → Runner 호출(`@Order` 순, 순차) → `ApplicationReadyEvent` 리스너(순서대로, 동기)다. `inline` 루프는 자기 뒤의 모든 것을 막는다.

| `inline` 루프 위치 | 막히는 것 | 처리 |
|---|---|---|
| `@PostConstruct` | refresh 이후 전부(다른 빈 초기화 일부, `Started` 로그, 모든 Runner, Ready 리스너) | 그 루프 자신도 `Started`가 없어 시간 예산을 정할 수 없으므로 **앱 전체 F6a·F1r·F6b·F6c 진입점을** `trigger_unavailable:`("inline @PostConstruct loop blocks context refresh: <name>") |
| Runner | `@Order`가 뒤인 Runner(Batch 자동 실행 `JobLauncherApplicationRunner`, F1r 포함), 모든 Ready 리스너 | 막힌 진입점마다 `trigger_unavailable:`("blocked by inline runner loop <name>"), `cohabitants[].blocked_by` 기록 |
| Ready 리스너 | 순서가 뒤인 Ready 리스너 | 막힌 진입점마다 같은 사유 |

`@Order`가 없으면 Spring 기본(최저 우선순위, 빈 등록 순)이므로 순서를 정적으로 알 수 없다 — 이 경우 같은 단계의 다른 `inline` 루프와는 "서로 막을 수 있음"으로 보고 둘 다 `trigger_unavailable:`이다. `threaded` 루프는 아무것도 막지 않는다.

**관측 대상(`observe.target`).**

```json
{"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": null}
{"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}
{"kind": "wiremock", "url_property": "partner.base-url", "method": "POST", "path_suffix": "/notify"}
```

루프 본문(1단계 호출 포함)의 쓰기 접근을 1차 `tables_access` 분석(`JdbcTemplate`·`@Repository`·MyBatis)으로 얻는다. **읽기만 하는 테이블은 대상이 아니다.** INSERT가 있으면 그 테이블의 `insert`, UPDATE만 있으면 `update` + `SET` 절의 상수 대입에서 얻은 조건(`status = 'SENT'`; 상수 대입이 없으면 `predicate = null`이고 갱신 시각 칼럼이 있으면 `<col> IS NOT NULL`, 둘 다 없으면 대상 불가). 쓰기가 없고 외부 호출만 있으면 `wiremock`. 대상이 하나도 없으면 `trigger_unavailable:`("no observable effect"). 쓰기 테이블이 여럿이면 INSERT 우선, 그다음 소스 순서의 첫 테이블을 고르고 나머지는 `observe.others`에 남긴다.

### 6.4 비 Boot 설정 출처 (`common_lib/config_sources.py`)

`spring_props.py`(Boot `application.*`)를 확장하지 않고 별도 모듈로 둔다.

| 출처 | 탐지 | 기록 `source` | `via` |
|---|---|---|---|
| `@PropertySource("classpath:x.properties")` | 어노테이션 리터럴 | `{"kind":"property_source","file":"x.properties"}` | `jvm_sysprop` |
| XML `<context:property-placeholder location="classpath:x.properties"/>` | XML 속성 | `{"kind":"placeholder","file":…}` | `jvm_sysprop` |
| `System.getProperty("k"[, def])` | 호출 리터럴 | `{"kind":"sysprop","default":def}` | `jvm_sysprop` |
| `Properties.load(<ClassLoader>.getResourceAsStream("x.properties"))` 후 `getProperty("k")` | 호출 패턴 | `{"kind":"classpath_file","file":…}` | `overlay_file` |
| 파일 시스템 경로로 읽는 `Properties.load(new FileInputStream("/…"))` | 호출 패턴 | `{"kind":"fs_file"}` | — → `config_source_dynamic:` |
| 원격 설정(`ConfigServicePropertySourceLocator`, HTTP로 읽기) | 클래스 참조 | `{"kind":"dynamic"}` | — → `config_source_dynamic:` |

`@Value("${k}")`·XML `${k}`의 키를 위 파일에서 찾아 값(기본값)을 얻는다. 요구사항 REQ-504(e)는 (e1) `System.getProperty`(4a)와 (e2) `System.getenv`(4b)로 나눈다(§15).

**우선순위.** `StandardEnvironment`는 시스템 프로퍼티를 `@PropertySource`보다 앞에 두고, `PropertySourcesPlaceholderConfigurer`는 Environment를 먼저 조회한다(`localOverride=false` 기본). 그래서 `jvm_sysprop`이 기본이다. 앱이 이 기본을 바꾸면(`setLocalOverride(true)`, `setIgnoreUnresolvablePlaceholders` 조합, 직접 `Properties` 로드) 정적 판정이 틀릴 수 있다 — §9.3 프로브가 잡는다(REQ-525d). `overlay_file`은 같은 classpath 경로의 파일을 앞선 classpath 항목(`/bbtg-overlay`)에 두어 덮는다. `ClassLoader.getResourceAsStream`은 classpath 순서상 첫 항목을 돌려주므로 결정적이다.

**DB 자격 증명.** 비 Boot 앱은 `SPRING_DATASOURCE_*`를 읽지 않는다. DB URL과 함께 사용자·비밀번호 키(`@Value` 키 또는 `getProperty` 키)를 같은 출처 분석으로 찾아 `overrides`에 넣는다. 값은 compose 테스트 DB의 테스트 전용 계정이다(§7.3).

## 7. 컨테이너화 (`prepare-test-env`)

### 7.1 classpath 전략

> §18 정오표 E-13: `checks`에 `packager_profile`과 `jdeps: "error"`를 더하고, jdeps `-include` 범위를 정한다(판정 조건 네 개는 그대로다).

`runtime_adapters.{spring,plain}.classpath_strategy(project, jar)`:

1. **실행 jar 판정(`runnable_jar`)** — 다음을 모두 만족해야 한다:
   - 빌드 파일에 `maven-shade-plugin` 또는 `maven-assembly-plugin`(`jar-with-dependencies`)이 있고, 고른 jar가 그 산출물이다(`find_app_jar`는 `original-*.jar`·`-plain`·`-sources`·`-javadoc`을 제외한다).
   - 매니페스트에 `Main-Class`가 있다.
   - XML Job이 있으면 jar에 `META-INF/spring.handlers`·`META-INF/spring.schemas`가 있고 `batch` 네임스페이스 항목을 담는다(shade `AppendingTransformer` 누락 검출).
   - `jdeps --multi-release 17 -summary <jar>` 출력에 `not found`가 없다(의존성 폐포 검사).
   하나라도 어기면 폴백한다. 판정 근거는 `classpath.checks`에 남는다.
2. **폴백(`copy_dependencies`)** — `mvn -q dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory=target/bbtg-lib`(빌드 파일 무수정). Dockerfile에 `COPY target/bbtg-lib /app/lib`, 런타임 경로 `/app/app.jar:/app/lib/*`.
3. 실행 jar로 정했는데 §9.3 프로브 로그에 `NoClassDefFoundError`·`ClassNotFoundException`이 나오면, 폴백으로 바꾸고 프로브를 한 번 다시 돈다. 결과를 `classpath.checks.runtime_fallback = true`로 남긴다.

`.bbtg/artifacts/test-env/runtime.json`에 `{runtime, adapter, strategy, jar, lib_dir, checks}`를 쓰고 batch-map `classpath`에도 복사한다.

### 7.2 compose 서비스

> §18 정오표 E-2: 기본 overlay 볼륨을 두지 않는다.

- F2: 1차 `batch` 서비스 레시피(현재 SKILL.md 산문)를 cli 렌더링 함수로 옮긴다. Boot면 현행 YAML과 바이트 단위로 같고(REQ-526c 골든), spring·plain이면 `render_plain.render_batch_plain(runtime_info)`가 `entrypoint: ["java","-cp","/bbtg-overlay:<runtime_path>"]`, 볼륨 `./bbtg-overlay/empty:/bbtg-overlay:ro`(기본 빈 디렉터리), 네트워크 `bbtg-sandbox`(§7.3)를 렌더링한다. JaCoCo 볼륨·`JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}`는 현행과 같다.
- F6a: 2차 `scheduled` 서비스 그대로(Boot). 변경 없음.
- `docker/Dockerfile`: `copy_dependencies`면 `COPY target/bbtg-lib /app/lib` 한 줄이 추가된다. SKILL.md 지시서에 runtime별 두 변형을 싣는다.

### 7.3 실행 샌드박스

비 Boot 서비스는 설정 주입이 실패하면 원래 설정(운영 DB·실제 외부 URL)으로 접속을 시도할 수 있다. 이를 막는다.

- compose에 `networks: {bbtg-sandbox: {internal: true}}`를 두고 `db`·`wiremock`·비 Boot `batch` 서비스만 붙인다. `internal: true` 네트워크는 외부 송신이 없다. 기존 서비스의 기본 네트워크 연결은 그대로 둔다(DB·WireMock은 두 네트워크에 모두 붙는다).
- 컨테이너 안의 `localhost:3306` 등 원래 URL은 SUT 컨테이너 자신을 가리키므로 닿지 않는다.
- 프로브(§9.3)는 프로브 스키마에만 권한이 있는 DB 계정 `bbtg_probe_<run>`을 만들어 쓴다(`CREATE USER … ; GRANT ALL ON bbtg_probe_<run>.* …`). 계정 생성에 필요한 관리자 접속이 없으면 프로브는 실행하지 않고 실패한다(fail closed → F2 생성 불가).
- `prepare-test-env`는 샌드박스 네트워크를 렌더링하지 못하면(compose 버전 미지원 등) 비 Boot 서비스를 만들지 않고 exit 2.

## 8. F6a 실행: 관측 후 정지

### 8.1 트리거 경로

F6a는 2차 **프로퍼티 경로**의 장기 실행 컨테이너를 쓴다: 원래 진입점(`scheduled` 서비스, `java -jar`)으로 SUT를 띄우고, 테스트별 스키마(`--spring.datasource.url=<schema url>`, 2차 `TestSchema`)와 외부 URL 접두(`--<url_property>=http://wiremock:8080/t/<tid>`)를 준다. 발화 시각은 없다 — 루프는 기동 직후 스스로 돈다. 주기가 설정값이면 `--<key>=<짧은 값>`으로 줄인다(REQ-532b).

격리: 테스트별 스키마(2차와 같은 `db_per_test`, MySQL/MariaDB). PostgreSQL이면 2차 규칙대로 `lock`.

### 8.2 테스트 흐름(생성 패턴)

> §18 정오표 E-1(시그니처·기준값)·E-3(주기 축소 조건)이 이 절을 정정한다.

```java
try (ScheduledLauncher sut = ScheduledLauncher.startResident(tid, schema, overrides)) {   // fireAt 없음
    long base = sut.effectCount(TARGET);          // 기동 직전에 잰 기준값(startResident 안에서 저장)
    long seen = sut.awaitEffect(TARGET, MIN_EFFECTS, WINDOW);
    assertThat(seen - base).isGreaterThanOrEqualTo(MIN_EFFECTS);
    // 업무 단언: 효과 행의 내용 또는 WireMock 요청 본문
}   // close() = docker stop -t 10 (SIGTERM→SIGKILL), rm, STOPPED 기록
```

- `startResident`는 기존 `ScheduledLauncher`를 돌려주는 정적 팩토리다(새 타입 없음). 2차 `start`와 같이 `guardCoexisting`을 먼저 부르고, 대상 효과의 **기준값을 기동 직전에 잰 뒤** 컨테이너를 띄운다. `fireAt` 계산·인자는 없다. (4b 이후 `guardCoexisting`은 `cohabitants_uncontrolled`에 이름이 있는 동거 작업을 건너뛴다 — 4b spec §9.1, REQ-542(c).)
- 시간 예산 = `startup allowance`(2차 `--probe-startup` 실측, Boot `Started` 로그) + `WINDOW`. `inline @PostConstruct` 루프 앱은 §6.3에서 이미 미지원이므로 `Started`가 없는 F6a는 생기지 않는다.
- `awaitEffect(target, n, window)`: 500ms마다 ① 컨테이너 상태(`docker inspect`)가 `running`이 아니면 즉시 `AssertionError("SUT exited before effect (exit " + code + "): " + logTail(50))` ② 효과 수(`db_write`: `SELECT COUNT(*) FROM <table> [WHERE <predicate>]`, `wiremock`: WireMock `/__admin/requests/count`에 `urlPathPattern=/t/<tid>/.*`)를 재고 `base + n` 이상이면 반환. 시한을 넘기면 `stop()` 후 `AssertionError("resident effect not observed within " + window + "s (allowance " + a + "s): observed=" + (k - base))`(REQ-532c).
- 효과 2회 이상 테스트(REQ-532b): 주기 키가 있으면 `--<key>=<window_s*1000/4>`로 줄이고 `MIN_EFFECTS=2`.

### 8.3 설정 주입 확인(REQ-525a·c, 상주형)

루프는 기동과 함께 시작하므로 "트리거 전 확인"은 "기동 직후 효과의 위치 확인"이 된다. `awaitEffect`가 반환한 뒤 테스트 패턴은 ① 효과가 테스트 스키마에 있음(위 COUNT가 테스트 스키마 연결로 잰 값), ② 같은 테이블의 **기본 스키마**(compose `db`의 앱 기본 DB) 행 수가 기동 전과 같음, ③ `wiremock` 대상이면 요청이 `/t/<tid>/` 접두로 들어옴을 단언한다. ②·③이 어긋나면 "override not effective"로 실패한다.

### 8.4 동거 작업 (REQ-542, Boot)

| 동거 작업 | 무력화 | 근거 |
|---|---|---|
| `@Scheduled`(외부화 cron/delay) | 비활성 값(`-`·큰 지연)으로 덮음 | 2차 spec §2.6 |
| `@Scheduled`(하드코딩)·Quartz | 2차 오버라이드 jar(`NoopTaskScheduler`, `spring.quartz.auto-startup=false`)를 쓸 수 있으면(`injection.supported`) 그 경로로 기동. 아니면 무력화 불가 | 2차 spec §2.3 |
| Batch 자동 실행 | `--spring.batch.job.enabled=false` | 1차 |
| 다른 F6a 루프, 종료형 Runner(F1r) | **무력화 불가** | 컨텍스트 기동과 함께 실행 |

무력화 불가 동거 작업이 있으면 그 `effects`(쓰기 테이블·URL 프로퍼티)를 대상 `observe.target`과 비교한다. 겹치거나, 동거 작업의 쓰기 효과를 정적으로 얻지 못했으면 대상은 `generation: unsupported` + `coexisting_conflict:`(3b 접두 재사용). 겹치지 않으면 생성하고 `cohabitants_uncontrolled`에 기록하며, 테스트는 대상 효과만 기준값 대비 증가분으로 단언한다. 무력화한 동거 작업은 테스트 끝에 그 효과가 0인지 사후 단언한다(E2E-F6).

## 9. F2 실행: 프로세스 1회 실행

### 9.1 앱 인자

1차 패턴(`BatchLauncher.launch(args)` → exit code·`BATCH_JOB_EXECUTION` 단언, 1차 spec §6)을 그대로 쓴다. 비 Boot 엔트리포인트는 `java -cp …`까지이므로 **앱 인자 첫 번째가 `main` FQN**이다.

| 형태 | 앱 인자 |
|---|---|
| F1(기존) | `--spring.batch.job.name=<job> k=v… bbtg.tid=<tid>` |
| F2 JavaConfig, 고정 Job | `<main> k=v… bbtg.tid=<tid>` |
| F2 JavaConfig, `args[0]` Job | `<main> <job> k=v… bbtg.tid=<tid>` |
| F2 XML | `<CommandLineJobRunner FQN> <xml> <jobId> k=v… bbtg.tid=<tid>` |

`runtime_adapters.<rt>.job_launch_args(entry)`가 접두 부분을 만들고, 생성 지시서는 batch-map `launch.runtime_main`을 그대로 따른다. 한 fixture의 JavaConfig·XML 진입점이 같은 `batch` 서비스로 서로 다른 `main`을 실행한다(E2E-F2가 두 진입점을 같은 환경에서 연달아 실행해 확인). 실행 기록 조회(`findExecutionByParam`)·`parallel_safety`·외부 호출 격리는 1차와 같다.

### 9.2 설정 주입

`overrides[].via`에 따라 전달한다.

- `jvm_sysprop`: `BatchLauncher`의 새 sys prop `test.batch.jvm-props`(JSON 객체)를 `-e JAVA_TOOL_OPTIONS=<jacoco> -Dk1=v1 -Dk2=v2`로 합친다. 허용 문자: 키 `[A-Za-z0-9._-]+`, 값 `[A-Za-z0-9._:/?&=%@+,-]+`(JDBC URL의 `?`·`&` 허용). 밖이면 `IllegalArgumentException`(fail closed). 실행기(`run-batch-job`)가 batch-map `overrides`로 이 값을 채운다(DB URL·사용자·비밀번호 = compose 테스트 DB, 외부 base URL = `http://wiremock:8080/t/<tid>`).
- `overlay_file`: 새 sys prop `test.batch.overlay-dir`(절대 경로, 실행기가 `<project>/docker/bbtg-overlay/<tid>`로 채움)이 있으면 `BatchLauncher`가 그 디렉터리에 `<file>`을 쓰고 `docker compose run -v <절대경로>:/bbtg-overlay:ro`를 붙인다. 테스트 `finally`에서 디렉터리를 지운다(REQ-524a, 552b). 엔트리포인트 classpath 맨 앞이 `/bbtg-overlay`이므로 같은 이름의 원본보다 먼저 읽힌다.
- Boot(F1)는 현행 그대로.

**비밀 노출.** 테스트 DB 비밀번호는 compose 테스트 전용 값이지만 run record·로그에는 남기지 않는다. `redact_sys_props`·`redact_text`에 ① `test.batch.jvm-props` 값의 `password`·`secret`·`token`을 포함하는 키 ② JVM이 stderr에 찍는 `Picked up JAVA_TOOL_OPTIONS: …` 줄 전체(`-D…password…=` 부분을 `***`로)를 추가한다.

### 9.3 주입 실효 프로브 (`run-batch-job --probe-forms`, F2 생성 전 필수)

> §18 정오표 E-6(자원 이름·판정·결과 파일)이 이 절을 정정한다.

목적: 정적 판정(§6.2·§6.4)이 틀린 경우(앱이 `-D`를 무시, `bbtg.tid`를 옮기지 않음, jar 의존성 누락)를 테스트 생성 전에 잡는다(REQ-525d). 2차 `--probe-startup`과 같은 사전 단계이며, `generate-batch-tests` 지시서는 `runtime != "boot"`인 진입점에 대해 프로브 결과 `verified: true`가 없으면 생성하지 않는다.

1. 프로브 스키마 `bbtg_probe_<run>`과 전용 계정(§7.3)을 만들고 init DDL을 적용한다.
2. 각 F2 진입점을 샌드박스 네트워크에서 한 번 실행한다: 앱 인자 = `job_launch_args` + `bbtg.tid=PROBE-<n>`, DB `-D` = 프로브 스키마·전용 계정, 외부 base URL `-D` = `http://wiremock:8080/t/PROBE-<n>`. WireMock 응답은 기본 404이며 결과는 상관없다.
3. 판정(모두 만족해야 `verified: true`):
   - 프로브 스키마 `BATCH_JOB_EXECUTION_PARAMS`에 `PARAMETER_NAME='bbtg.tid'`, `PARAMETER_VALUE='PROBE-<n>'`, `IDENTIFYING='Y'` 행이 있다.
   - 진입점에 외부 URL 프로퍼티가 있고 실행 중 외부 호출이 있었다면 WireMock 요청 기록이 `/t/PROBE-<n>/` 접두다. 다른 경로로 온 요청이 있으면 실패. (호출 경로가 실행되지 않았으면 판정하지 않고 `external_checked: false`.)
   - 로그에 `NoClassDefFoundError`·`ClassNotFoundException`이 없다(있으면 §7.1-3 폴백 후 1회 재시도).
4. 계정·스키마를 지운다(성공·실패·중단 모두, `trap`·`finally`).

결과는 `.bbtg/artifacts/test-env/forms-probe.json`(`{entry: {verified, exit_code, external_checked, log_tail, classpath_strategy}}`)에 쓴다. `inspect-batch`는 다음 실행에서 이를 읽어 `verified: false`인 진입점을 `override_unverified:`로 바꾸고 `probe.verified`를 채운다.

테스트 실행 시점: 생성된 테스트는 1차 패턴대로 `findExecutionByParam("bbtg.tid", tid)`가 1건임을 단언한다. 이 단언이 실패하고 exit code ≠ 0이면 진단 메시지에 "DB override may not be effective (see forms-probe.json)"를 덧붙인다.

### 9.4 격리 (REQ-540의 F2 해석)

F2는 1차와 같은 **공유 DB + `bbtg.tid` 상관 + `parallel_safety`** 모델이다. `db_per_test`는 쓰지 않는다. 기본 DB 보호는 두 장치로 한다: ① 샌드박스 네트워크(원래 URL에 닿지 않음) ② 프로브가 "기록이 지정한 스키마로 갔음"을 확인. JDBC URL이 하드코딩된 F2는 컨테이너 안에서 원래 URL로 리다이렉트할 수단이 없어 실행할 수 없으므로 `jdbc_url_hardcoded:` 미지원이다(직렬화로 대신할 수 없다). 요구사항 REQ-540(a)·(c)·(d)를 이에 맞게 고친다(§15).

## 10. 생성·실행·검사 파이프라인

### 10.1 생성 라우팅 (`commands/create.md`)

kind별 라우팅 표에 `form`·`runtime` 열을 더한다. `batch_job`(F1·F2)·`runner`(F1r) → `generate-batch-tests`, `scheduled_method`·`quartz_job`·`resident_loop`(F4·F6a·F6b·F6c) → `generate-scheduled-tests`. 순서 문구 "배치 → 스케줄 → 리스너 → db_job"은 그대로 둔다(3b E2E docs_check가 이 문자열을 단언). 비 Boot 진입점이 있으면 생성 전에 `run-batch-job --probe-forms`를 실행한다는 안내를 추가한다.

### 10.2 실행 라우팅 (`commands/run.md`)

접미사 표는 바꾸지 않는다. 표 아래에 "F2는 `*BatchBlackBoxTest`(run-batch-job이 `runtime`을 읽어 `jvm-props`·overlay를 붙임), F6a는 `*ScheduledBlackBoxTest`"를 적는다.

### 10.3 check-test-code 규칙

> §18 정오표 E-9: R-F1은 `finally`의 `stop()`/`close()`도 인정하고, SB5와의 경계를 둔다.

| 규칙 | 프로파일 | 검사 |
|---|---|---|
| R-F1 | scheduled | `ScheduledLauncher.startResident(` 결과가 try-with-resources 자원이다(REQ-552a) |
| R-F2 | batch | `test.batch.overlay-dir`을 쓰는 테스트 클래스가 overlay 디렉터리 삭제를 `finally`나 `@AfterEach`에서 한다(REQ-552b의 overlay 부분) |

양성·음성 하네스 케이스 각 1개.

### 10.4 실패 분류 (REQ-553)

| 상황 | 분류 |
|---|---|
| F2 exit 1 + 상관 행 있음 + `STATUS=FAILED` | SUT 결함(1차와 같음) |
| F2 exit 1 + 상관 행 없음 | 환경(컨텍스트 로드·설정 주입·DB 접속) — 진단에 forms-probe 안내 |
| F2 exit 2 | 환경(Job 이름·XML 경로 오류) |
| F2 시한 초과 | 시한 초과(1차 `TIMEOUT`) |
| F6a "resident effect not observed" | 시한 초과 |
| F6a "SUT exited before effect" | 환경 — 마지막 로그 50줄 |
| F6a "override not effective" | 환경 |

## 11. 오류 처리

> §18 정오표 E-5(종료 코드)·E-10(상주 SUT 정리)이 이 절을 정정한다.

| 상황 | 처리 |
|---|---|
| `classify`가 런타임을 정하지 못함 | 앱의 모든 진입점 `runtime_unknown:`, `--list`에 근거 후보 출력 |
| `copy-dependencies` 실패(오프라인 등) | `prepare-test-env` exit 2, Maven 출력 마지막 30줄 |
| `jdeps` 없음(JRE만 있음) | `runnable_jar` 판정을 건너뛰고 폴백 |
| `JAVA_TOOL_OPTIONS` 값이 허용 문자 밖 | `BatchLauncher`·`run-batch-job` 모두 거부 |
| overlay 디렉터리 삭제 실패 | 경고 + run record `leak:true` → 누수 검사(REQ-595) 실패 |
| 프로브 중 Ctrl-C | 계정·스키마·컨테이너 정리 후 exit 130 |
| 프로브 관리자 접속 없음 | 프로브 exit 2, F2 생성 불가 |
| F6a `stop()` 10초 안에 안 끝남 | `docker stop`의 SIGKILL 단계가 정지시키고 run record에 `forced:true`. 컨테이너가 그래도 남으면 `rm -f` 재시도 후 `leak:true` |

run record(`BatchLauncher.writeRunRecord`, `ScheduledLauncher` STOPPED 기록)에 `forced`·`leak` 불리언 필드를 추가한다(기본 `false`, 기존 필드 불변).

## 12. 테스트 전략

### 12.1 fixture

**`tests/spring-batch-plain/`** — Spring Framework 6.1.x, Spring Batch 5.1.x, Java 17, Maven, Boot 의존성 없음. 기본 빌드는 일반 jar(→ `copy_dependencies`). Maven 프로파일 `shaded`(shade + `AppendingTransformer`)로 빌드하면 실행 jar가 나온다(→ `runnable_jar`). 배치 인프라(`JobRepository`·DataSource·트랜잭션 관리자)를 스스로 정의한다.

| 진입점 | 형태·설정 | 기대 판정 |
|---|---|---|
| `settle` | JavaConfig, `SettleMain`이 `args[0]`로 Job 선택, `k=v` → 식별 파라미터. DB·`partner.base-url`은 `@PropertySource("classpath:batch.properties")` | 지원, `via=jvm_sysprop`, 프로브 verified |
| `archiveJob` | XML `jobs/archive-job.xml` + `<context:property-placeholder>` + `CommandLineJobRunner`. 실패 시나리오(입력 오류 행 → `FAILED`) | 지원, verified |
| `legacyExport` | `LegacyMain`이 `getResourceAsStream("legacy-db.properties")`로 DB URL을 읽음 | 지원, `via=overlay_file`, verified |
| `strictExport` | `PropertySourcesPlaceholderConfigurer.setLocalOverride(true)`로 로컬 파일이 시스템 프로퍼티를 이김 | 정적으로는 `jvm_sysprop`, 프로브가 `verified:false` → `override_unverified:` |
| `fixedMain` | `main`이 `JobParameters`에 고정 키만 넣음 | `trigger_unavailable:` |

**`tests/springboot-resident/`** — Boot 3.2.x, Java 17, Maven.

| 진입점 | 형태 | 기대 판정 |
|---|---|---|
| `HeartbeatRunner.run` | Runner, `threaded` 루프, `heartbeat` INSERT, 주기 `@Value("${app.heartbeat.period-ms:5000}")` | 지원, target `db_write insert heartbeat` |
| `OutboxPoller.start` | `@PostConstruct` + `executor.submit` 루프, `outbox` `status='SENT'` UPDATE + 외부 호출(`partner.base-url`), 주기 하드코딩 | 지원, target `db_write update outbox status='SENT'` |
| `MetricsReporter.onReady` | Ready 리스너, `inline` 루프(유일한 inline), `metrics_snapshot` INSERT | 지원 |
| `CleanupScheduler.purge` | `@Scheduled(cron="${app.cleanup.cron}")` 동거 작업 | F6b, F6a 테스트 동안 비활성 값으로 무력화 |

**`tests/forms-static/`**(하네스 전용, Docker 없음) — 기대 사유가 각각 정해진 음성 앱: `runtime-conflict`(`runtime_unknown:`), `remote-config`(`config_source_dynamic:`), `overlap-loops`(효과가 겹치는 threaded 루프 2개 → 둘 다 `coexisting_conflict:`), `runner-inline`(inline Runner 루프 + Ready 루프 → Ready 쪽 `trigger_unavailable:`), `postconstruct-inline`(앱 전체 `trigger_unavailable:`), `ready-ready-unordered`(순서 없는 inline Ready 루프 2개 → 둘 다 `trigger_unavailable:`), `job-operator`(`form_unknown:`), `hardcoded-jdbc`(`jdbc_url_hardcoded:`), `fs-config`(`config_source_dynamic:`), `read-only-loop`(읽기만 하는 루프 → `trigger_unavailable:` "no observable effect").

### 12.2 하네스·selftest

- 하네스(`tests/run_tests.py`): `inspect-batch(forms-*)` — spring-batch-plain·springboot-resident·forms-static의 `--list`와 진입점별 batch-map, 기존 4개 fixture 골든 비교(REQ-594), `prepare-test-env(forms)` 골든(Boot 불변·비 Boot 렌더링·샌드박스 네트워크), `check-test-code(forms)` 양성·음성. 케이스 수는 구현 후 확정하고 README·CI·E2E docs_check를 함께 갱신한다.
- selftest:
  - `common_lib`: `runtime_adapters`(계약·classify·entry_main·가짜 어댑터 선택(REQ-581b)·lint), `forms`(레지스트리·접두 서로소·`check_reason`), `config_sources`(출처 6종), `find_app_jar`의 `original-*` 제외
  - `inspect-batch`: F2·F6a 탐지, 기동 차단 그래프, `observe.target` 선택, forms-probe 소비
  - `generate-batch-tests`: `BatchLauncher` `jvm-props` 병합·허용 문자·거부, overlay 마운트 인자, 앱 인자 첫 항목 = `main`, 비밀 마스킹, `forced`·`leak`
  - `generate-scheduled-tests`: `startResident` 기준값 저장, `awaitEffect`의 세 실패 메시지(fake ops)
  - `run-batch-job`: `--probe-forms` 판정 3조건·정리 경로·실행 jar 폴백 재시도(fake docker)
  - `plan-tests`·`dependency-map`·`scan-test-assets`·`derive-test-data`: `resident_loop` 양성 1개씩

### 12.3 E2E (`tests/e2e/forms/run_e2e.py`, Docker)

1·2·3a·3b E2E와 같은 자기완결 구조(`--all`, `--case`, `--self-check`, `--regression`, RUN_ID 라벨, 범위 한정 정리)를 쓴다. 단언 라벨에 REQ-ID를 넣는다(생성된 Java 테스트에는 넣지 않는다). "실패해야 하는" 실행은 하위 실행의 surefire 보고서에서 해당 테스트의 실패 메시지를 정규식으로 맞춘다.

**E2E-F1 (분류)** — 6개 fixture(기존 4 + spring-batch-plain + springboot-resident)와 forms-static 10개 앱에 `inspect-batch --list`.

| 대상 | 단언 | REQ |
|---|---|---|
| 기존 4 fixture | §6.1 새 필드를 뺀 batch-map 골든 일치, `trigger.kind`·격리 모드·`generation`·사유 불변, `form`·`lifecycle` 기대값 | 502, 594 |
| spring-batch-plain | `runtime=spring`, §12.1 표의 form·kind·`launch.runtime_main`·`via` | 501, 502, 504, 505, 510, 521 |
| springboot-resident | `runtime=boot`, §12.1 표의 form·kind·`observe.target`·`cohabitants` | 501, 502, 505, 513 |
| forms-static | 앱마다 기대 사유 접두 | 503 |

**E2E-F2 (F2 실행)** — spring-batch-plain: `prepare-test-env` → `run-batch-job --probe-forms` → `examples/forms/f2` 고정 테스트 실행.

| 단언 | REQ |
|---|---|
| `forms-probe.json`: settle·archiveJob·legacyExport `verified:true`, strictExport `verified:false` | 525 |
| 재실행한 `--list`에서 strictExport가 `override_unverified:` | 525d |
| settle·archiveJob·legacyExport 정상 테스트 green, 같은 환경에서 서로 다른 `main` 실행 | 526, 530, 551 |
| archiveJob 실패 시나리오 테스트가 exit 1 + `STATUS=FAILED`를 관측해 green | 530b, 553 |
| 실행 중 컨테이너의 `/proc/1/cmdline`에 `-D` 키가 없고(앱 인자에 새지 않음) JaCoCo exec 파일이 생성됨 | 523 |
| run record·로그에 테스트 DB 비밀번호 평문이 없음 | 523(비밀 마스킹) |
| legacyExport 실행 후 overlay 디렉터리가 없음 | 524a |
| WireMock 요청이 모두 `/t/<tid>/` 접두 | 541a |
| 샌드박스 네트워크가 `internal: true`이고 SUT 컨테이너에서 외부 주소 접속이 실패(`getent hosts example.com` 또는 TCP 연결 실패) | §7.3 |
| fixture 소스 무수정(REQ-535 경로) | 535 |
| (하위 케이스 F2b) `-Pshaded` 빌드 → `classpath.strategy=runnable_jar`로 settle 1건 green | 526 |

**E2E-F6 (F6a 실행)** — springboot-resident: `run-scheduled-job --probe-startup` → `examples/forms/f6a` 실행.

| 단언 | REQ |
|---|---|
| 세 루프 테스트 green(기준값 대비 증가 ≥1), `HeartbeatRunner` 주기 축소 테스트 ≥2 | 532a·b |
| `CleanupScheduler` 효과(정리 대상 행 삭제) 0 | 542 |
| 효과가 테스트 스키마에만 있고 기본 스키마 행 수 불변, OutboxPoller 외부 호출이 `/t/<tid>/` 접두 | 525a·c, 540, 541a |
| 음성 하위 실행 1: `observe.target` 테이블을 DROP한 스키마로 `HeartbeatRunner` 테스트 → 실패 메시지 `resident effect not observed within` | 532c |
| 음성 하위 실행 2: 잘못된 DB URL을 준 기동 → 실패 메시지 `SUT exited before effect` | 553 |
| 각 테스트 후 이 RUN_ID 컨테이너 0, run record `STOPPED` | 522 |

**E2E-F11 (예제)** — `examples/forms/f2`·`f6a`가 check-test-code 통과, 생성 지시서를 fixture 사본에 다시 적용한 결과와 클래스·메서드 목록 일치(REQ-552, 571). R-F1·R-F2 음성 사본이 위반을 낸다.

**E2E-F12 (문서·lint)** — README KO/EN 지원 표 셀 일치·수치, `plugin.json` 1.6.0, CI 주석, `docs/batch-forms.md`, 라우팅 표, runtime·forms lint 0건과 `missing_targets` 빈 목록(REQ-570, 580, 581).

**E2E-F13 (`--regression`)** — `run_tests`·`run_selftests` 전부 green, 1·2·3a·3b 부분집합(빠른 점검).

정본 회귀 게이트: 1·2·3a·3b `--all` 직렬(REQ-590~593). 4a `--all`(F1·F2·F6·F11·F12) 예산 1800초(REQ-596). 누수 0(REQ-595)은 4a·회귀 실행의 RUN_ID 집합과 overlay 디렉터리·프로브 계정 기준.

## 13. 문서

- README KO/EN: "지원 배치 형태" 표(F1~F9, 4a 시점: F2·F6a 지원, 나머지 4b·4c 예정 — 두 언어 셀 일치), 비 Boot 사전 준비(Maven, `copy-dependencies` 네트워크, `--probe-forms` 필수), 수치 갱신. 버전 1.6.0.
- `docs/batch-forms.md`: 형태 추가 절차(레지스트리 → 런타임 어댑터 → 탐지기 → 컨테이너화 → 생성 패턴 → 실행기 → fixture → E2E)와 검증 명령.
- 각 SKILL.md: 4a 절(`<!-- forms:begin/end -->` 표식).

## 14. 한계 (4a)

> §18 정오표 E-8이 한계 4개(Maven 전용 F2, MySQL/MariaDB 전용 프로브, F6a SUT는 샌드박스 밖, F2 하드코딩 외부 URL 미지원)를 더한다.

- F2의 Job 선택은 `main`의 리터럴·`args[0]` 두 패턴뿐이다. 그 밖은 `form_unknown:`.
- F6a 루프 탐지는 1단계 호출까지만 따라간다. 루프가 더 깊은 헬퍼에 있으면 그 Runner·리스너는 F6a 진입점으로 등재되지 않는다(Runner면 기존처럼 F1r 종료형으로 남고, 그 테스트는 기동 후 종료를 기다리다 시한 초과로 실패해 드러난다). 잘못된 F6a 테스트를 만들지는 않는다.
- overlay 주입은 classpath 리소스로 읽는 파일만 다룬다. 파일 시스템 경로로 읽는 설정은 `config_source_dynamic:`이다.
- Spring Batch 메타 테이블 접두 변경(`tablePrefix`)은 지원하지 않는다. 탐지 시 `setTablePrefix`·`table-prefix` 속성이 보이면 경고한다.
- `copy-dependencies`는 Maven 저장소 접근이 필요하다.
- 순서(`@Order`)가 없는 inline 루프 여럿은 모두 미지원이 된다(보수적).

## 15. 요구사항 역전파

| REQ | 변경 |
|---|---|
| 전체 | "단계" 열 추가(§2 배정). Coverage 줄에 "4a 대상 = 단계 4a 항목" 주석 |
| REQ-502 | `form` 집합에 `F1r`(Boot 종료형 Runner)·`ext`(3a·3b 형태) 추가 |
| REQ-504 | (e)를 (e1) `System.getProperty`(4a)·(e2) `System.getenv`(4b)로 분리. (d)를 "classpath 리소스로 읽는 `Properties.load`"로 한정하고 파일 시스템 경로는 (c)의 `config_source_dynamic:` |
| REQ-505 | (a) kind 목록에 `runner`(F1r) 추가 |
| REQ-513 | (b)를 "모든 `@Scheduled`·Quartz 진입점은 `lifecycle=resident`(form 불변)"로 일반화 |
| REQ-521 | 표의 `jvm_sysprop → overlay_file` 폴백을 4b로 이월, 4a에서는 검증 실패 시 `override_unverified:` |
| REQ-525 | (a)를 "상주형: 기동 직후 효과 위치(테스트 스키마·기본 스키마 불변) 확인, 종료형: 사전 프로브 + 실행 후 상관 행 확인"으로. (b)는 4a 형태에 해당 없음 |
| REQ-526 | (a)에 "classpath는 실행 jar 판정(§7.1) 또는 copy-dependencies 폴백", (d) 신설 "비 Boot 서비스는 외부 송신이 막힌 샌드박스 네트워크에서 실행" |
| REQ-540 | (a) "형태 계열의 격리 모델을 따른다: 종료형 = 1차 공유 DB + `bbtg.tid` 상관, 상주형 = 2차 테스트별 스키마(MySQL/MariaDB)". (c) "하드코딩 JDBC URL은 컨테이너에서 리다이렉트할 수 없으므로 `jdbc_url_hardcoded:` 미지원(직렬화로 대신하지 않음)". (d) "종료형은 프로브가 지정 스키마 기록을 확인, 상주형은 기본 스키마 행 수 불변 단언" |
| REQ-581 | (a) 금지 토큰을 "Boot 로더·패키징 리터럴과 `javax.`/`jakarta.` 접두"로 한정(Batch API 이름은 1차 탐지기 소유) |
| 부록 B | B-3·B-4·B-6·B-7 해결 내용과 "실행 샌드박스" 결정 기록 |
| 사유 접두 표 | `coexisting_conflict:`는 3b 집합 재사용으로 표시 |

## 16. 리스크

| 리스크 | 영향 | 대응 |
|---|---|---|
| Spring Batch 6에서 XML 네임스페이스·`CommandLineJobRunner` 제거 | F2 XML 경로가 Batch 6에서 깨짐 | 4a는 Batch 5.x만 판정, Batch 6은 `form_unknown:`. 버전 사실은 어댑터에 |
| 컨텍스트 종료가 느린 F6a 앱(인터럽트를 무시하는 루프를 `@PreDestroy`가 기다림) | SIGTERM 후 10초 유예 초과 | `docker stop`의 SIGKILL 단계가 보장, run record `forced:true` |
| 기존 fixture 판정 회귀 | 1~3b 사용자 영향 | REQ-594 골든 비교를 첫 task에 둔다 |
| `internal: true` 네트워크가 WireMock·DB 접근까지 막는 구성 실수 | F2 전부 실패 | 샌드박스 렌더링 골든 + E2E-F2 네트워크 단언 |
| 범위 확대 | 일정 | 이월 항목을 §2 표로 고정, 범위 확장은 역전파 절차로만 |

## 17. 3-벤더 리뷰 반영 내역 (1라운드, 2026-10-20)

S = Claude Sonnet, G = GPT(`kiro gpt-5.6-terra`), Z = Gemini 슬롯(agy 10분 타임아웃 → `kiro glm-5` 폴백). 기각 시 근거 한 줄.

| 지적 | 판정 | 반영 |
|---|---|---|
| G-I1, S-I1 compose 서비스가 `main` 하나로 고정 | 수용 | §4.1 엔트리포인트에서 `main` 제거, §9.1 앱 인자 첫 항목 = `main`, §4.2 다중 `main` 정상 |
| G-I2 프로브가 주입 실패 시 원래 DB·외부로 감 | 수용 | §1.3·§7.3 샌드박스 네트워크·전용 계정, §9.3, E2E-F2 네트워크 단언 |
| G-I3 효과 관측이 첫 테이블 절대 개수 | 수용 | §6.3 `observe.target`(쓰기·조건·wiremock), §8.2 기준값 대비 증가분 |
| G-I4 `resident_loop` 소비자 누락 | 수용 | §3.1·§5.2 표(render.py, cli kinds, plan-tests `SCHEDULED_KINDS`, 파일명) |
| G-I5, S-I12 실행 jar 판정 기준 불충분 | 수용 | §7.1 4조건(+spring.handlers·jdeps)·`original-*` 제외·프로브 폴백, fixture `shaded` 프로파일·E2E-F2b |
| G-I6, S-I15 lint가 REQ-581 계약과 불일치·함수 범위 불명 | 수용 | §4.3 모듈 단위 대상·SKILL 표식, 금지 토큰 재정의, REQ-581a 역전파 |
| S-I2 `CommandLineJobRunner` 종료 코드 오류 | 수용 | §6.2 실제 매핑(0/1/2, 미매핑=1), §10.4 |
| S-I3 overlay 설계 불일치 | 수용 | §4.1·§7.2·§9.2 통일(`/bbtg-overlay` 상시, 절대 경로 마운트), 폴백은 4b 이월(§1.5·§15) |
| S-I4 기동 차단 관계 일부만 | 수용 | §6.3 차단 그래프 표, forms-static 3앱 |
| S-I5 `Started` 없는 앱의 allowance·`Run` 타입 | 수용 | inline `@PostConstruct`는 앱 전체 미지원, `startResident`는 기존 타입 반환·`guardCoexisting` 유지, `awaitEffect` 컨테이너 상태 확인 |
| S-I6 비밀번호 노출·허용 문자 | 수용 | §9.2 허용 문자 집합(`?`·`&` 포함)·마스킹 규칙, E2E-F2 단언 |
| S-I7 E2E 비결정·누락 | 수용 | §12.3 표 형식, strictExport(결정적 `-D` 무시) 추가, 음성 하위 실행 판정 방법 |
| S-I8 REQ-504 범위 불일치 | 수용 | §2·§6.4 정합, REQ-504 역전파 |
| S-I9 REQ-525c 외부 URL 검증 누락 | 수용 | §9.3 WireMock 접두 확인, §8.3, 525b 해당 없음 명시 |
| S-I10 하드코딩 URL 규칙이 요구사항보다 엄격 | 수용 | §9.4 근거 수정, REQ-540c 역전파 |
| S-I11 역전파 목록 불완전 | 수용 | §15 확장 |
| S-I13 비 Boot 배치 인프라·메타 스키마 | 수용 | §6.2 "배치 인프라", §14 `tablePrefix` |
| S-I14 종료 훅 리스크 오진·`forced` 필드 부재 | 수용 | §16 수정, §11 run record 필드 정의 |
| S-I16 프로브가 선택 사항·식별 파라미터 | 수용 | §9.3 생성 전 필수, `IDENTIFYING='Y'` 확인 |
| Z-I1 `package_command` 위치 | 기각 | `skills/common_lib/coverage_tools.py:891`에 실제로 있다(리뷰어 grep 오류) |
| Z-I2 fixture 미존재 | 기각 | §3.1이 "신설"로 표시한다 |
| Z-I3 `jvm-props` 파싱 위치 | 수용 | `BatchLauncher.buildCommand`의 `-e JAVA_TOOL_OPTIONS` 조립 지점(§9.2), plan에서 줄 단위 지정 |
| Z-I4 kind 확장의 하위 호환 | 수용 | §5.2 "기존 분기 그대로" |
| Z-I5 3b 접두 목록 | 수용 | §5.3에 목록 |
| Z-I6 getenv 자리표시 | 기각 | 4a에 쓰지 않는 코드를 두지 않는다(YAGNI). 4b가 추가 |
| Z-I7 깊은 위임 시 결과 | 수용 | §14 |


## 18. 구현 단계 정오표 (4a plan, 2026-10-20)

구현 계획(`docs/superpowers/plans/2026-10-20-batch-forms-4a.md`)을 쓰면서, 그리고 계획 3-벤더 리뷰 1라운드(GPT G-I*, glm Z-I*, Sonnet S-I*)를 반영하면서 이 spec과 달라진 결정이다. **아래가 본문보다 우선한다.** 본문은 이력 보존을 위해 그대로 두고, 바뀐 절에는 이 정오표 번호를 단다. 계획의 부록 A(A1~A30)·부록 B(리뷰 반영)가 근거 표다.

### E-0. E2E 시간 예산 (계획 재리뷰 I2)

케이스별 상한(`CASE_BUDGET`)은 참고값이며 강제하지 않는다(3b와 같음). 강제는 REQ-596의 `--all` 합계 1800초 하나다. 부분 단계 시한은 자기 케이스 상한을 넘지 않는다. 첫 green `--all` 실측의 약 1.5배로 상한을 다시 정하고, 실측 합계가 1500초를 넘으면 상한을 올리지 않고 보고해 REQ-596 역전파 여부를 판정받는다.

### E-1. E2E·런처 세부 (계획 A15~A19, 리뷰 S-I7)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §8.2 | `startResident(tid, schema, overrides)`, 기준값 `sut.effectCount(TARGET)` | `startResident(tid, entryStem, schema, target, extraArgs)` — batch-map의 무력화 인자·`observe.target`이 필요하다. 기준값은 기동 직전에 재서 `baseline()`으로 읽는다(A15). |
| §12.3 E2E-F2 | "`/proc/1/cmdline`에 `-D` 없음" | 배치가 몇 초 만에 끝나 `exec`할 틈이 없다. `run-batch-job`의 `forms_sys_props`가 만든 sys props 그대로 `BatchLauncher --dry-run`을 실행해 **실제로 조립된 명령**에서 `-D`가 `JAVA_TOOL_OPTIONS=` 토큰 안에만 있고 `batch` 뒤 앱 인자는 `main`·Job·`bbtg.tid`뿐임을 단언한다(A16, S-I7). |
| §12.3 E2E-F6 음성 2 | 잘못된 DB URL | Boot는 같은 옵션이 두 번 오면 값을 쉼표로 합친다. 잘못된 DB **자격**(`--spring.datasource.username=no_such_user`)으로 같은 경로(첫 INSERT 실패 → 종료)를 만든다(A17). |
| §12.3 E2E-F6 음성 1 | 관측 대상 테이블 DROP | DROP하면 효과 COUNT 자체가 SQL 오류다. 같은 이름의 호환되지 않는 테이블로 바꿔 SUT의 INSERT만 실패하게 한다(A18). |
| §12.3 E2E-F11 | 생성 지시서를 다시 적용한 결과와 클래스·메서드 목록 일치 | 생성은 LLM 단계라 E2E가 재생성할 수 없다. 새 batch-map으로 `plan-tests`를 다시 돌려 F6a는 메서드 집합 = 계획 id, F2는 클래스 집합 일치 + 메서드 접두 ∈ 계획 접두로 판정한다(A19). |
| §12.3 (추가) | — | E2E-F6에 생성 테스트와 독립된 관측을 더한다: E2E가 직접 스키마를 만들고 batch-map 인자로 SUT를 띄워 동거 작업 효과(`purge_queue` 불변, REQ-542a)와 외부 호출 접두(WireMock `/t/<tid>/` 요청 수, REQ-525c·541a)를 DB·WireMock에서 직접 센다(S-I8). E2E-F2의 샌드박스 확인은 DNS가 아니라 `1.1.1.1:443` TCP 연결 실패 + `db:3306` 연결 성공(대조군)으로 한다(G-I3). |

### E-2. §7.2 overlay 볼륨 (계획 A10, 리뷰 G-I5)

`./bbtg-overlay/empty:/bbtg-overlay:ro` 기본 볼륨을 **두지 않는다**. 실행기가 `run -v <dir>:/bbtg-overlay:ro`로 테스트별 디렉터리를 붙이면 같은 마운트 지점이 두 번 생긴다. 엔트리포인트 `java -cp /bbtg-overlay:<classpath>`는 그대로이며, JVM은 없는 classpath 항목을 무시한다. 렌더러(`render_plain.py`) 모듈 설명과 selftest가 이 계약을 고정한다. 실행기는 `test.batch.overlay-dir = <compose dir>/bbtg-overlay`만 넘기고 `BatchLauncher`가 `<tid>`를 붙인다(A11).

### E-3. §8.2 주기 축소 공식 (리뷰 S-I3)

원문 "주기 키가 있으면 `--<key>=<window_s*1000/4>`로 줄이고 `MIN_EFFECTS=2`"를 다음으로 바꾼다.

- `periodShrink` 케이스는 `loop.period.source.default`(ms)가 관측 창 `window_s*1000`보다 **길 때만** 만든다. 재정의가 먹지 않으면 창 안에 2회가 불가능해야 이 케이스가 실패할 수 있기 때문이다. 기본값을 모르거나 창 이하이면 만들지 않고 `plan-tests` note에 이유를 남긴다.
- 축소 값은 `window_s*1000/4`(창 60초 → 15000ms)이며 기본 주기보다 작다. `MIN_EFFECTS=2`.
- fixture `tests/springboot-resident`의 `app.heartbeat.period-ms` 기본값은 120000ms다(창 60초보다 길다).

### E-4. §6.3 기동 차단 그래프 (계획 A25, 리뷰 S-I4 옵션 (a))

- Runner 행의 "`@Order`가 뒤인 Runner(Batch 자동 실행 `JobLauncherApplicationRunner`, F1r 포함)"를 구현한다: 앱의 Batch Job마다 **순서 0의 `batch_job:<이름>` 노드**를 그래프에 넣어, 순서가 그 이하(≤ 0)인 inline Runner 루프가 그 F1 진입점을 `trigger_unavailable:`("blocked by inline runner loop <name>")로 막는다. 설정 파일의 `spring.batch.job.enabled: false`로 노드를 빼지 않는다 — 1차 F1 테스트는 실행 시 자동 실행을 켠다.
- `@PostConstruct` 행의 "앱 전체 F6a·F1r·F6b·F6c"를 **F1(`batch_job`)·F4(`quartz_job`)까지** 넓힌다(refresh가 끝나지 않으므로 어떤 진입점도 실행되지 않는다).
- 기존 fixture에는 inline 루프가 없으므로 REQ-594 골든은 바뀌지 않는다. 검증은 기존 fixture 사본에 루프 클래스를 하나 더한 임시 앱으로만 한다.

### E-5. §11 종료 코드 (리뷰 S-I9)

| 상황 | 원문 | 정정 |
|---|---|---|
| `run-batch-job --probe-forms` | 관리자 접속 없음 → exit 2, Ctrl-C → 130 | run-batch-job 관례(`coverage_tools.EXIT_*`)를 따른다: 0 = 대상 전부 verified, **1** = 하나 이상 미검증(결과 파일은 쓴다), **3** = 사전 조건(`runtime.json` 없음, `runtime.unsupported`, 방언 밖, 관리자 접속 실패, 자원 생성 실패, 허용 문자 밖 값), **4** = 프로브 자원 정리 누수, 130 = 중단. |
| `run-batch-job`(테스트 실행) | — | 비 Boot 사전 검사(`forms_precheck`, E-9) 실패는 exit 3. |
| `prepare-test-env` | `copy-dependencies` 실패·샌드박스 렌더링 불가 → exit 2 | 그대로 두고, 4a 범위 밖(E-7)이면 `--resolve-classpath`도 exit 2(`runtime.json`에는 `unsupported` 사유를 남긴다). |

### E-6. §9.3 주입 실효 프로브 (리뷰 G-I4·S-I5·S-I15)

- **자원 이름**: `bbtg_probe_<run 영숫자 소문자 앞 12자>_<nonce 6 hex>`(스키마 = 계정, 32자 이하). 생성 **전에** 정리 레지스트리 `.bbtg/artifacts/test-env/probe-resources/<name>.json`에 이름을 기록하고, 정리가 끝난 자원만 지운다. 컨테이너는 `bbtg.probe=<name>` 라벨로만 정리한다. 같은 RUN_ID로 겹친 프로브가 서로의 자원을 지우지 않는다.
- **프로브 tid**: `PROBE-<nonce>-<n>`(WireMock 접두·overlay 디렉터리도 nonce로 갈린다).
- **WireMock**: 요청 기록을 지우거나 전체를 읽지 않고 `/__admin/requests/count`로 `/t/<tid>/` 접두 요청 수만 센다.
- **판정**(§9.3-3 정정): 상관 행 1건 + 클래스 로딩 오류 없음 + (외부 URL 프로퍼티가 있으면) `/t/<tid>/` 요청 1건 이상 **또는** exit 0. 샌드박스가 원래 외부 주소를 막으므로 base URL 주입이 실패한 호출은 연결 오류 → 비0 exit로 드러난다. 요청이 접두로 왔으면 WireMock 404로 인한 비0 exit는 무관하다.
- **허용 문자**: 프로브의 `-D` 값도 `run-batch-job`과 같은 `validate_jvm_props`(공용, `coverage_tools`)로 검사한다.
- **결과 파일**: `forms-probe.json = {"jar_sha256", "resources", "entries": {이름: {verified, exit_code, external_checked, class_error, tid_requests, log_tail, classpath_strategy[, runtime_fallback]}}}`. `jar_sha256`은 `runtime.json`의 jar 해시다. `inspect-batch`는 지금 jar 해시와 다르면(프로브 뒤 재빌드) 해당 진입점을 `verified=false` + `override_unverified:`로 바꾼다.
- 누수 검사는 테스트 overlay(`T<run>*`)와 함께 프로브 overlay(`PROBE-*`)도 본다.
- **정리 범위**(사전 점검 #7): `--probe-forms`는 RUN_ID 전체 라벨 정리(`install_signal_cleanup`·atexit `leak_check`)보다 앞에서 분기하고, 자체 SIGINT·SIGTERM 핸들러로 `finally` 정리 뒤 exit 130 한다. 컨테이너는 `bbtg.probe=<schema>` 라벨만 지운다. overlay·`init-db`·`Dockerfile`은 compose 디렉터리 기준이다(#14).

### E-7. 4a 범위와 새 사유 접두 (리뷰 G-I1·G-I2·S-I10)

§5.1 닫힌 집합에 세 접두를 더했다(본문 코드 블록 갱신).

| 접두 | 조건 | 처리 |
|---|---|---|
| `build_unsupported:` | 비 Boot(F2) 앱의 빌드가 Maven이 아님(Gradle 등) | inspect-batch 사유, prepare-test-env는 비 Boot 레시피·classpath 판정을 하지 않고 `runtime.unsupported`에 기록(`--resolve-classpath` exit 2), run-batch-job·`--probe-forms` exit 3 |
| `dialect_unsupported:` | 비 Boot 앱 DB 방언이 MySQL/MariaDB가 아님 | 위와 같음(프로브 계정·스키마 SQL과 메타 DDL이 MySQL 계열 전용) |
| `external_url_hardcoded:` | F2 진입점 범위의 코드(또는 XML `<property value>`)에 `http(s)://` 리터럴이 있고 재정의할 base URL 프로퍼티가 없음 | inspect-batch 사유(`config_sources.entry_reasons`) — 외부 호출을 WireMock 접두로 돌릴 수 없어 격리 불가 |

세 접두 모두 `REASON_PREFIXES_FORMS`의 구성원이며 3b 집합과 서로소다.

### E-8. §14 한계 추가

- F2는 **Maven 단일 모듈**만 지원한다(Gradle → `build_unsupported:`). 요구사항 REQ-587(Gradle, Could)은 연기 상태 그대로다.
- F2 주입 실효 프로브와 테스트 실행은 **MySQL/MariaDB**만 지원한다(그 밖 → `dialect_unsupported:`).
- F6a의 SUT는 2차 `scheduled` 서비스를 그대로 쓰므로 **샌드박스 네트워크에 넣지 않는다**. 2차 서비스와 기존 판정(REQ-594)을 바꾸지 않기 위해서이며, F6a의 주입 확인은 §8.3(기본 스키마 불변·`/t/<tid>/` 요청)으로 한다.
- F2에서 외부 base URL이 코드에 박혀 있으면(프로퍼티가 아니면) 지원하지 않는다(`external_url_hardcoded:`).

### E-9. §10.3·실행 사전 검사 (리뷰 S-I5·S-I13)

- **R-F1**: `ScheduledLauncher.startResident(` 결과가 try-with-resources 자원이거나 `finally`에서 `.stop()`/`.close()`를 부르면 통과한다(REQ-552a). `startResident`를 쓰는 메서드의 정지 경로는 R-F1만 보고, 2차 SB5의 런처 범위 검사는 그 메서드에서 생략한다(같은 결함 중복 보고 방지). SB5의 setup 순서 검사는 그대로다. 음성 사본은 R-F1만 위반한다. 생성 패턴은 try-with-resources 하나로 쓴다.
- **run-batch-job 비 Boot 사전 검사**(`forms_precheck`, exit 3): `runtime.unsupported`·Gradle·방언 밖, `probe.required`인데 `probe.verified != true`인 batch-map(`generation: unsupported`는 제외), `forms-probe.json`의 jar 해시 불일치, `docker compose --profile batch config` 모델(`config`는 버전에 따라 프로필 서비스를 빼기도 하므로 `--profile batch`를 명시한다 — compose v5.6.0은 포함, 실측. `shared_sut.compose_config(..., profiles=("batch",))`)과 렌더된 compose YAML 원문 두 곳 모두에서 `batch` 서비스가 internal `bbtg-sandbox` 네트워크에만 붙어 있지 않음. E2E-F2는 실제 `docker compose --profile batch config`로 같은 것을 확인한다.

### E-10. §11 상주 SUT 정리 (리뷰 S-I6)

`run-scheduled-job`의 시그널·시한 초과 정리 경로는 라벨 범위(`bbtg.run=<RUN_ID>`) 컨테이너에 `docker stop -t 10`(SIGTERM → 10초 → SIGKILL) 뒤 `rm -f`를 한다(`coverage_tools.leak_check(..., graceful=True)`). 1차·3a·3b 실행기의 기존 동작(`rm -f`)은 바꾸지 않는다.

### E-11. 3b `form` 키와의 이름 충돌 (사전 점검 #1)

3b dbjob batch-map의 최상위 `form`(선언 형식 `annotation`/`builder`/`subclass`)은 4a `form`과 이름이 같다. 소비자가 없으므로(생산자는 `detect_dbjob.py`, 그 밖에는 `generate-dbjob-tests`의 가짜 batch-map 입력뿐) §5.1대로 `form="ext"`가 덮어쓴다. REQ-594a 제외 필드로 다루며, 골든 채취의 "기준선에 제외 키 존재" 검사는 `kind == "db_job"`의 기존 `form`을 히트로 세지 않고 그 값이 선언 형식 집합 안인지만 따로 단언한다. inspect-batch selftest가 `--dbjob` 진입점의 `form == "ext"`를 고정한다.

### E-12. 적용 범위 정정 (사전 점검 #19·#20)

- prepare-test-env의 `runtime` 섹션·비 Boot 레시피는 **배치가 있는**(`batch.present`) 비 Boot 앱에만 만든다(Spring 6 비 Boot 웹 앱에 batch 레시피를 만들지 않는다).
- `scan-test-assets`의 `batch <name>` 질의는 1차 `spring.batch.job.name=<name>` 패턴에 더해 F2 테스트 클래스명 `<Name>BatchBlackBoxTest` 경계 일치도 인정한다(F2 테스트에는 `--spring.batch.job.name`이 없다).

### E-13. 런타임 판정·classpath 근거 (Task 5 리뷰 #2~#5)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §4.2 `boot3` | 어떤 `main`이 `SpringApplication.run`/`SpringApplicationBuilder`를 호출(10) | 어떤 `main`이 `SpringApplication.run(…)`, `new SpringApplicationBuilder(…)`, **`new SpringApplication(…)`**(뒤이어 `app.run(args)`) 중 하나를 호출(10). 원문대로면 이 관용구를 쓰는 Boot 앱은 `@SpringBootApplication`(5)만 남는다. 그 앱에 `@ImportResource` XML Job과 `spring-batch-core`가 있으면 spring6(8)가 이겨 Boot 앱이 비 Boot로 분류된다. 기존 fixture는 모두 `SpringApplication.run`을 써서 REQ-594 골든으로는 드러나지 않는다. |
| §7.1-1 jdeps | `jdeps --multi-release 17 -summary <jar>` | 계획 A9대로 `-include <앱 공통 패키지>\..*`를 붙인다. 공통 패키지는 `main`만이 아니라 `src/main/java`의 **모든 클래스**의 공통 접두다(Job·Step이 `main`과 다른 하위 패키지에 있어도 검사한다). jdeps가 시한 초과나 실행 오류(`TimeoutExpired`·`OSError`)를 내면 `checks.jdeps = "error"`로 남기고 폴백한다. |
| §7.1 `checks` | — | 패키저 플러그인이 `<profiles>` 안에만 있으면 `checks.packager_profile = <프로파일 id>`를 함께 기록한다. 판정은 바꾸지 않는다. 비 Boot `package_command`는 프로파일을 켜지 않으므로 기본 빌드 jar는 Main-Class나 jdeps 조건에서 폴백한다. 이 값은 그렇게 폴백한 이유를 `runtime.json`에서 읽을 수 있게 하는 근거 기록이다. |

### E-14. `annotate`의 family 기록 (Task 6 리뷰 #12)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §3·§5.1 `annotate` | `runtime`·`runtime_evidence`·`form`·`lifecycle`에 더해 `family`를 채운다 | `annotate`는 `family`를 batch-map에 쓰지 않는다. `family`는 `forms.FORMS`의 레지스트리 속성이다(REQ-594a: 기존 판정 골든 불변). `form="ext"`(3a/3b) 진입점에는 `runtime_unknown:` 같은 사유도 붙이지 않는다(REQ-594). trigger가 없거나 알 수 없는 `scheduled_method`는 F6c가 아니라 `form="unknown"` + `form_unknown:`이다. |

### E-15. jar 일치 검사는 내용 다이제스트 (Task 11 리뷰 #2)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §12 forms-probe `jar_sha256` | `runtime.json`의 jar 해시(바이트 sha256) | 필드 이름 `jar_sha256`은 그대로 두고 값은 `coverage_tools.jar_content_digest(jar)`다: zip 중앙 디렉터리의 (엔트리 이름, CRC32, 비압축 크기) 정렬 목록의 sha256이며 타임스탬프를 보지 않는다(Maven jar는 바이트 재현이 안 된다). `META-INF/maven/**/pom.properties`와 디렉터리 엔트리는 뺀다. zip이 아니면 바이트 sha256으로 대체한다. `--probe-forms`가 기록하고, `inspect-batch`(`artifact_sha256`)와 `run-batch-job`이 같은 함수로 비교한다. `run-batch-job`은 사전 검사에서 한 번, **패키징 뒤 `compose build` 전**에 한 번 더 확인한다(실제로 돌 jar가 프로브한 jar인지). |

### E-16. 비밀 마스킹은 role + 값 + 키 패턴 (Task 11 리뷰 #3)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §9.2·REQ-523a·REQ-524a 마스킹 | 키 이름이 password/passwd/secret/token인 값을 가린다 | 세 가지를 함께 쓴다. (1) 키 이름 패턴: `password\|passwd\|pwd\|secret\|token\|credential`. (2) role: batch-map override 중 `role=db_password`(또는 role 이름에 password/secret/token 포함)인 키는 이름과 무관하게 비밀 키이며, `-Dtest.batch.secret-keys`(JSON 배열)로 Java `BatchLauncher`에도 전달한다. (3) 값: `container_db.password` 리터럴은 출력 어디에 나와도 가리고(`register_secrets`, Java는 `-Dtest.batch.secret-values`), 이 두 sys prop도 로그에서 불투명 처리한다. 값이 비었거나 모르는 role의 `jvm_sysprop`·`overlay_file` override는 조용히 버리지 않고 `override_unverified:`로 사전 검사 exit 3이다. |

### E-17. F6a 관측·정지 세부 (Task 13 리뷰 #3~#8)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §8.2 wiremock COUNT | `urlPathPattern=/t/<tid>/.*` | `path_suffix`가 없으면 그대로다. 있으면 `"/t/<tid>(/.*)?" + <접미>`로 접미까지 거르고 `method`도 함께 건다. 접미의 리터럴은 정규식 이스케이프하고 `{var}`는 `[^/]+`로 바꾼다. 같은 `url_property`로 부르는 다른 엔드포인트(헬스 핑 등)가 거짓 green을 만들지 않게 하려는 것이다. §8.3③의 `/t/<tid>/` 접두 단언은 그대로다. |
| §8.2 db_write COUNT | `SELECT COUNT(*) FROM <table> [WHERE <predicate>]` | `Effect` 생성 시 `table`이 `^[A-Za-z_][A-Za-z0-9_$.]*$`가 아니거나 `predicate`에 `;`·`--`·`/*`가 있으면 `IllegalArgumentException`(fail closed). |
| §8.2 `awaitEffect(target, n, window)` | — | `window`가 batch-map `observe.window_s`보다 길면 `IllegalArgumentException`. 동거 cron 가드 창(allowance + `observe.window_s` + 30)이 언제나 관측 창을 덮게 하려는 것이다. |
| §8.2 `startResident` | 테스트 스키마 URL을 준다 | 런처가 `--spring.datasource.url=<containerJdbcUrl>`을 한 번만 붙인다. 호출자 `extraArgs`에 같은 키가 있으면 `IllegalArgumentException`(Boot가 중복 옵션을 `a,b`로 합친다). |
| §11 `forced` | 정지 후 SIGKILL이면 `forced:true` | 정지 전 상태가 `running`이고 다음 중 하나면 `forced:true`다: `docker stop` 대기(40초)를 넘김, 정지 뒤에도 `running`(이후 `rm -f`가 죽임), 정지 뒤 exit 137. 정지 전에 이미 끝난 SUT(스스로 137로 죽은 OOM 등)는 `forced:false`다. `stop()`의 docker 호출 순서는 `inspect → stop -t 10 → inspect → rm -f`(실패 시 1회 재시도)다. |

### E-18. 생성물 정적 검사 `[SQL1]` (Task 17 리뷰 수정 1라운드, 요구사항 역전파 REQ-552c)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §10.3 check-test-code 규칙 | `[R-F1]`·`[R-F2]` | `[SQL1]`을 더한다. batch·scheduled 프로필에서 `--sql-dir`의 `*.sql`과 테스트 소스 Java 문자열 리터럴 안의 `${KEY}`가 작은따옴표 문자열 안에 있으면 위반이다(`Db.execute`·`SchemaDb.executeFile`이 `${KEY}`를 PreparedStatement `?`로 바인딩하므로 따옴표 안의 `?`는 리터럴이 된다). 주석은 보지 않고, http 프로필은 대상이 아니다. 고정 예제 `examples/forms/{f2,f6a}`의 SQL은 위반 0이다. 요구사항명세에 REQ-552(c)(단계 4a)로 역전파했고, selftest 이름은 `REQ-552c: SQL1 …`이다. |

### E-19. 런타임 동점 해소: Boot 우선 (최종 리뷰 후속 9, 요구사항 역전파 REQ-501d)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §4.2 판정 규칙(동점 → `runtime_unknown:`) | 최고 점수가 둘 이상이면 `runtime_unknown:` | 동점 후보에 `boot3`이 있고 Boot 기동(`SpringApplication.run`·`new SpringApplicationBuilder(…)`·`new SpringApplication(…)`)을 하는 `main`이 있으며 그 `main` 본문이 비 Boot 컨텍스트(`new AnnotationConfigApplicationContext`·`ClassPathXmlApplicationContext`·`GenericXmlApplicationContext`·`GenericApplicationContext`)를 만들지 않으면 앱은 `boot`(`boot3`)다. Boot를 기동하지 않는 다른 `main`마다 `runtime_evidence.reasons`에 `warning: auxiliary non-Boot main <FQN> ignored for runtime (Boot main <FQN> wins)`을 남긴다. 한 `main`이 Boot와 비 Boot로 분기하면 우선하지 않고 기존 동점 규칙(`runtime_unknown:`)을 따른다. 근거: 보조 도구 `main` 하나로 기존 1·2단계 Boot 진입점 전체가 unsupported가 되던 회귀 위험. 구현은 `runtime_adapters.registry.classify`. fixture `tests/forms-static/runtime-conflict`는 분기 `main` 하나(`BootMain`)로 바꿔 진짜 충돌로 남겼다(E2E-F1·하네스·selftest 기대값 불변). |
| §4.2 `scan_resident` 호출 | — | Boot 앱의 inspect(`--list`, `--job`·`--runner`·`--scheduled`·`--quartz`)에서 `detect_resident.scan_resident`가 예외를 내면 경고(`--list`의 `warnings`, stderr)를 남기고 상주 루프 없음으로 본다(최종 리뷰 후속 10). |

### E-20. 비밀 전달·마스킹 (최종 리뷰 후속 5·6·15, E-16 보강)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| §9.2 sys props 전달 | `run-batch-job`이 `-Dtest.batch.jvm-props`·`-Dtest.batch.overlay-files`·`-Dtest.batch.secret-values`를 테스트 명령(mvn) argv로 넘기고, `BatchLauncher`가 `docker compose run -e JAVA_TOOL_OPTIONS=<값>`을 조립한다 | 테스트 DB 비밀번호가 호스트 argv에 실리지 않게 세 값은 **환경 변수**로만 넘긴다: `BBTG_BATCH_JVM_PROPS`, `BBTG_BATCH_OVERLAY_FILES`, `BBTG_BATCH_SECRET_VALUES`(테스트 프로세스 env → surefire 포크 JVM이 상속). `BatchLauncher`는 같은 이름의 `-Dtest.batch.*` sys prop이 없을 때 이 env를 읽는다. compose 호출은 `-e JAVA_TOOL_OPTIONS`(이름만)이고 값은 자식 프로세스 env다(프로브와 같은 방식). `--dry-run`은 `ENV JAVA_TOOL_OPTIONS=<값>` 줄을 argv 토큰보다 먼저 출력하며 그 값은 `redact`(비밀 리터럴·키 패턴·`test.batch.secret-keys`)로 가린다. `-Dtest.batch.secret-keys`(키 이름만)·`-Dtest.batch.overlay-dir`는 argv에 남는다. **전제**: 테스트 JVM이 테스트 명령의 환경을 상속한다(surefire 포크 기본 동작, raw `--test-cmd`의 `bash -c`). 상속이 끊기면(surefire `excludedEnvironmentVariables`·`environmentVariables` 덮어쓰기, env를 지우는 `--test-cmd`) jvm-props가 조용히 `{}`가 되어 앱이 원래 설정으로 뜰 수 있으므로, 비 Boot 주입 때 `run-batch-job`은 비밀이 아닌 표식 `-Dtest.batch.forms=required`를 argv에 둔다. `BatchLauncher`는 표식이 있는데 `BBTG_BATCH_JVM_PROPS`(overlay를 쓸 때는 `BBTG_BATCH_OVERLAY_FILES`도)가 sys prop·env 어디에도 없으면 `IllegalStateException`(원인: env 미상속, surefire 설정·`--test-cmd` 확인 안내)으로 그 테스트를 실패시킨다(재리뷰 N2, fail closed). 표식이 없는 Boot 실행은 그대로다. E2E-F2의 dry-run 단언은 "argv에 `-D` 없음, `-e JAVA_TOOL_OPTIONS` 이름만, ENV 줄에 `-D`"로 읽는다. |
| E-16 (1) 키 이름 패턴 | URL 쿼리·로그의 맨 `key=` 마스킹(`_SECRET_QUERY`)은 password/passwd/pwd/secret/token | `credential`을 더해 `_SECRET_WORDS`와 같은 6개로 맞춘다. |
| E-16 (3) 값 리터럴 마스킹 | `container_db.password` 리터럴은 어디서든 가린다 | **4자 미만** 리터럴은 값 마스킹에서 뺀다(1~3자 값을 출력 전체에서 치환하면 로그가 훼손된다). 규칙은 `coverage_tools.secret_literals` 한 곳이며 `register_secrets`(Python 출력)와 `BBTG_BATCH_SECRET_VALUES`(Java `BatchLauncher.redact`)가 모두 이 함수를 거친 목록만 쓴다. 짧은 값은 키 패턴·role 마스킹으로만 가려진다. |
| §11 overlay 누수 보고 | — | `run-batch-job`의 누수 보고는 이 RUN_ID의 per-tid overlay(정리함)와 `PROBE-*`(보고만 함 — 지우지 않음, `--probe-forms` 소유)를 나눠 쓴다. `PROBE-*` 잔존도 exit 4다. |

### E-21. 실행 사전 검사 보강 (최종 리뷰 F-1·F-2·후속 2)

| spec 위치 | 원문 | 정정 |
|---|---|---|
| E-9 `forms_precheck` 범위 | 테스트 실행 경로만 | `run-batch-job --launch`도 비 Boot(runtime.json `runtime ∈ {spring, plain}` 또는 비 Boot batch-map 존재)이면 `docker compose run` 전에 `forms_precheck`와 sys props 사전 검사를 거치고, 실패면 exit 3이다. 통과하면 테스트 경로와 같은 규칙으로 `JAVA_TOOL_OPTIONS`(jvm-props, `${TID}` 치환)를 env로 넘기고 overlay 파일을 `<compose dir>/bbtg-overlay/T<run>LNCH0001/`에 써서 `-v …:/bbtg-overlay:ro`로 붙인 뒤 모든 종료 경로에서 지운다. Boot 프로젝트의 `--launch`는 그대로다. |
| E-9 `probe.verified` 검사 | batch-map `probe.verified != true`면 거부 | 그에 더해 `probe.required`인 batch-map마다 `forms-probe.json`의 `entries[<name>].verified is true`를 요구한다(항목이 없거나 false면 exit 3). 프로브가 미검증으로 바꾼 뒤 inspect를 다시 돌리지 않은 경우를 막는다. |
| E-9 (추가) | — | 선택한 테스트 클래스(`--test-classes`, 패턴 포함. 비면 `src/test/java`의 파일)가 `generation: unsupported`인 `batch_job` batch-map의 테스트(`<Name>BatchBlackBoxTest`)이면 사유(`generation_reasons`)와 함께 exit 3이다. |
