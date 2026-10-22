# 배치 실행 형태 확장 4b — 즉시 실행 agent + 비 Boot Quartz(F3·F5) + Timer·Executor(F7·F8) + 비 Boot 상주형 기동 판정 설계

> 작성일 2026-10-22. 요구사항명세 `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(이하 "요구사항")의 "단계"에 4b가 들어간 항목을 구현한다. 4a 브랜치 `batch-forms-expansion`(HEAD `805642d`) 위의 `batch-forms-4b` 브랜치(worktree `.claude/worktrees/batch-forms-4b`)에 쌓는다.
> 선행 설계: 4a `2026-10-20-batch-forms-4a-design.md`(이하 "4a spec", **§18 정오표 포함**), 2차 `2026-10-17-scheduled-blackbox-support-design.md`(이하 "2차 spec"), 3b `2026-10-19-dbjob-blackbox-support-design.md`. 4a spec의 구조(런타임 어댑터·형태 레지스트리·설정 출처·샌드박스·`startResident`/`awaitEffect`)는 그대로 쓰고, 이 문서는 바뀌거나 더해지는 것만 적는다.
> 리뷰: 3-벤더 1라운드 반영본(§17).

## 1. 배경과 결정

### 1.1 4a 이후의 막힘

조사 결과(2026-10-22, 이 브랜치 HEAD)다.

1. **즉시 실행 수단 없음.** 2차 주입 경로(`BbtgOverrideConfig` 등 `override.jar`)는 Boot `PropertiesLauncher`의 `loader.path`와 `--spring.main.sources`로만 SUT에 들어간다(`run-scheduled-job/run_resources.py:84` 비 Boot jar 거부). 비 Boot Spring·순수 Java에는 classpath의 설정 클래스를 자동 등록하는 장치가 없다. Boot 안에서도 `Executors.newScheduledThreadPool(…)`·`new Timer()`는 Spring 빈 후처리기로 가로챌 수 없는 JDK 호출이다.
2. **Quartz 판정이 Boot 전용.** `detect_sched._quartz_kind`는 `spring.quartz.job-store-type`만 보고, `quartz.properties`·`SchedulerFactoryBean` 설정을 읽지 않는다. **`SCHED_NAME`은 어디에도 기록되지 않고**, `QuartzMeta.nudgeTrigger`의 SQL도 `TRIGGER_GROUP`·`TRIGGER_NAME`만 조건으로 쓴다(`QuartzMeta.java:28`).
3. **비 Boot 상주 서비스 없음.** `render_plain.py`는 종료형 `batch` 서비스만 만들고, `prepare-test-env`의 비 Boot `runtime` 섹션은 Spring Batch가 있을 때만 생긴다(`prepare-test-env/cli.py:1504`). `run-scheduled-job`은 `scheduled-startup.json`(Boot `Started` 로그 프로브)을 필수로 요구한다.
4. **kind·runtime 하드코딩.** 4a 최종 리뷰 §5가 짚은 위치(`run-batch-job/cli.py:50,57`, `probe_forms.py:399`, `inspect-batch/cli.py:157,163,168,212`, `detect_resident.py:528`, `plan-tests SCHEDULED_KINDS`, `forms.RESIDENT_KINDS`)가 형태 추가를 막는다.

### 1.2 사용자 결정 (2026-10-22)

| 결정 | 선택 | 의미 |
|---|---|---|
| B-1 즉시 실행 수단 | **병행** | bbtg Java agent(`bbtg-agent`)는 ① 하드코딩 주기의 Timer·Executor(F7·F8) 즉시 실행 ② 하드코딩 크론의 Quartz RAM(F3·F5) 즉시 실행 ③ Spring 오버라이드로 무력화할 수 없는 동거 작업의 무력화에만 쓴다. 설정값 주기·크론은 재정의, Quartz JDBC는 DB nudge(agent 없음), Boot 2차 경로(F4·F6b·F6c)는 그대로다. agent를 쓰는 진입점은 batch-map에 `injection.mode = "agent"`(그레이박스)로 표시한다. |
| 진행 | 위임 | 나머지 결정은 컨트롤러 권장안으로 내리고 ledger에 `Ruling:`으로 남긴다. E2E까지 완료 후 보고. PR·머지·push는 사용자에게 묻는다. |

### 1.3 컨트롤러 결정 (요구사항 부록 B 중 4b 해당분)

| 부록 B | 결정 | 근거 |
|---|---|---|
| B-1 즉시 실행 | §4 agent. 명령 채널 없이 **기동 시 선언형 설정**(테스트별 properties 파일)으로 동작한다. 등록 호출을 호출 위치(`클래스#메서드:줄`)로 식별해 첫 실행 지연을 0으로 바꾸거나(fire), 먼 미래로 미루거나(suppress), Quartz 스케줄러 시작 직후 `triggerJob`을 부른다 | 명령 채널(파일 폴링·포트)은 샌드박스·동기화 문제가 생긴다. 등록 시점 재작성은 SUT 스레드 안에서 결정적으로 일어난다. |
| B-4 스킬·접미사 | 4a와 같다. 새 스킬·새 접미사 없음. F3·F5·F7·F8은 `generate-scheduled-tests`/`run-scheduled-job`, 테스트 클래스 `*ScheduledBlackBoxTest`. agent 빌드는 `run-scheduled-job --build-agent` 모드 | 스킬 수 29 유지(REQ-570b). |
| B-5 준비 신호 설정 | `inspect-batch --readiness-marker <진입점>=<리터럴>`이 `.bbtg/forms-readiness.json`에 저장하고, 이후 모든 inspect가 이 파일을 읽어 batch-map `readiness`에 반영한다(§7.1). 준비 시한 기본 120초, `readiness.timeout_s`로 바꾼다. 고정 유예는 없다 | batch-map은 inspect가 다시 쓰므로 직접 편집은 사라진다. 사용자 설정을 별도 파일로 두면 재탐지에도 남는다. |
| B-8 동거 무력화 능력표 | §9 표 | agent가 JDK 스케줄러·Quartz 스케줄러를 모든 런타임에서 다룬다. 무력화 불가는 스케줄러 없는 루프·스레드뿐이다. |
| (신규) agent 격리 | agent의 ByteBuddy는 **격리 클래스로더**에 싣는다. JDK 클래스에 인라인되는 advice는 부트스트랩에 붙인 작은 `Hook` 클래스만 부른다(§4.2) | 앱(Hibernate 등)이 다른 버전의 ByteBuddy를 쓰면 시스템 classpath의 agent 사본과 충돌한다. shade 재배치 없이 javac + jar로 빌드할 수 있다. |
| (신규) 비 Boot 상주 서비스 | `render_plain`이 `scheduled` 서비스를 비 Boot 엔트리포인트로 렌더링하고 샌드박스에만 붙인다(§6.2) | 비 Boot 앱에는 Boot `scheduled` 서비스가 없으므로 이름을 그대로 써도 기존 라우팅·`ScheduledLauncher`가 성립한다. |

### 1.4 목표

- F3(비 Boot Spring Quartz)·F5(순수 Java Quartz)·F7(Boot Timer·Executor·`TaskScheduler`)·F8(순수 Java Timer·Executor)을 탐지하고 블랙박스 테스트한다(REQ-511·512·514·515·531·533).
- Quartz JDBC 트리거를 `SCHED_NAME`·`TRIGGER_GROUP`·`TRIGGER_NAME` 세 값으로 정확히 1행 nudge한다(REQ-531a·b·c).
- 하드코딩 스케줄을 SUT 소스 수정 없이 W_R 안에 실행한다(REQ-531d·533b·c).
- 비 Boot 상주 SUT를 샌드박스에서 띄우고 준비 신호로 준비를 판정한다(REQ-520).
- `System.getenv` 출처·`env` 주입, `quartz.properties`, `jvm_sysprop → overlay_file` 폴백을 더한다(REQ-504d2·e2, 521, 524b).
- 4a 최종 리뷰의 확장성·안전 후속(§13)을 정리한다.

### 1.5 비목표(4b)

- F9 main 크론(REQ-516·534·537)과 시계 이동 — 4c.
- 하드코딩 `SchedulingConfigurer.configureTasks` 등록(`addCronTask` 등): 등록이 `ScheduledTaskRegistrar.afterPropertiesSet`에서 일어나 호출 위치로 식별할 수 없다 → `trigger_unavailable:`(§5.3). 설정값 트리거는 지원한다.
- 비 Boot `@Scheduled`(4a처럼 `form_unknown:`), Quartz 클러스터 모드(`isClustered=true` → `trigger_unavailable:`), Quartz `SimpleTrigger` 하드코딩 반복 간격 축소.
- Gradle·멀티 모듈·Java 11/Spring 5(REQ-585~589, Could).
- 비 Boot 상주형의 생성 전 프로브. 상주형은 4a F6a처럼 테스트 안에서 기동 직후 주입을 확인한다(REQ-525a·b). 종료형 `--probe-forms`만 폴백(§8.3)을 더한다.

## 2. 4b 요구사항 범위

| 묶음 | 4b에서 구현(대상) | 4c로 이월 |
|---|---|---|
| 분류 | REQ-504(d2·e2), 505(`executor_task`·비 Boot `quartz_job`), 502(b)의 `tests/forms-mixed` | 505 `cron_main`, 502(c) `CronExpression` |
| 탐지 | REQ-511, 512, 514, 515 | 516 |
| 기동·주입 | REQ-520, 521(폴백), 524(b), 525(b) | — |
| 트리거·실패 | REQ-531, 533, 536(a·b·c) | 534, 536(d), 537 |
| 격리 | REQ-541(a 나머지·b), 542(4b 검증: E2E-F10·F3·F7) | — |
| 파이프라인 | REQ-552(b)의 즉시 실행 해제 | 552(b) 시계 이동 |
| 문서 | REQ-571(F3·F5·F7·F8) | 571(F9) |
| 회귀 | REQ-590~596 재확인(4a green 유지) | — |

4b 완료 = "단계"에 4b가 들어간 수용기준 항목 전부 green + 4a 34/34 유지 + 회귀 4종 green + 누수 0이다(§15).

## 3. 아키텍처

```
inspect-batch --list
  ├─ runtime_adapters.classify → runtime                                   (4a)
  ├─ detect_quartz_plain.py (F3·F5)  ← quartz_props.py (quartz.properties·SchedulerFactoryBean 설정)  (§5.1·5.2)
  ├─ detect_executor.py (F7·F8)                                             (§5.3)
  ├─ readiness.select(entry, project) → readiness                           (§7.1)
  ├─ agent_plan.plan(entry, cohabitants) → injection.mode, agent           (§4.4)
  └─ forms.annotate (F3·F5·F7·F8 등록)                                      (§5.4)
prepare-test-env → render_plain.render_scheduled_service (비 Boot scheduled, 샌드박스)   (§6)
run-scheduled-job --build-agent → docker/bbtg-agent/{bbtg-agent.jar, bbtg-agent-boot.jar, lib/}  (§4.5)
generate-scheduled-tests (F3·F5·F7·F8 패턴)
  ScheduledLauncher.startResident(… ) — 비 Boot 주입(§8.1)·agent 설정(§4.3)·준비 대기(§7.2)·Quartz nudge(§8.2)
run-scheduled-job (비 Boot 사전 검사·agent 마운트·누수 검사)                (§10)
check-test-code R-F3·R-F4                                                  (§11.2)
```

### 3.1 신설·변경 파일

| 파일 | 신설/변경 | 역할 |
|---|---|---|
| `skills/run-scheduled-job/agent/src/io/bbtg/agent/**`(Java) | 신설 | agent(premain·격리 로더·matcher·advice·Quartz 처리), 부트스트랩 `Hook` (§4) |
| `skills/run-scheduled-job/agent_build.py` | 신설 | `--build-agent`: javac + jar, ByteBuddy jar 위치 탐색(§4.5) |
| `skills/common_lib/agent_plan.py` | 신설 | 진입점·동거 작업 → agent 설정(사이트·동작) 계획, properties 직렬화 규칙(§4.4) |
| `skills/common_lib/quartz_props.py` | 신설 | `quartz.properties`·`SchedulerFactoryBean` 설정 → job store 종류·`SCHED_NAME`·DataSource 키(§5.1) |
| `skills/common_lib/readiness.py` | 신설 | 준비 신호 선택·`.bbtg/forms-readiness.json`(§7.1) |
| `skills/inspect-batch/detect_quartz_plain.py` | 신설 | F3·F5 탐지(§5.1·5.2) |
| `skills/inspect-batch/detect_executor.py` | 신설 | F7·F8 탐지(§5.3) |
| `skills/common_lib/forms.py` | 변경 | F3·F5·F7·F8 등록, `RESIDENT_KINDS`를 `FORMS`에서 유도, `is_nonboot(entry)`·`kinds_of(family)` 도우미(§5.4·§13) |
| `skills/common_lib/config_sources.py` | 변경 | `sysenv` 출처(`System.getenv`), `quartz_props` 출처, `local_override` 감지(§8.3) |
| `skills/common_lib/runtime_adapters/{base,nonboot}.py` | 변경 | `startup_signal` → `readiness_kinds()`, `resident_entrypoint(cp)` (§6.1) |
| `skills/common_lib/entry_point.py` | 변경 | kind `executor_task`, 비 Boot `quartz_job`(§5.4) |
| `skills/inspect-batch/cli.py`, `render.py` | 변경 | 새 탐지기 배선(런타임 분기는 FORMS 레지스트리로), `--readiness-marker`, `--executor` 진입점 |
| `skills/prepare-test-env/cli.py`, `render_plain.py` | 변경 | 비 Boot runtime 게이트 일반화, `scheduled` 비 Boot 렌더링, wiremock 별칭(§6·§9.2) |
| `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`, `QuartzMeta.java` | 변경 | 비 Boot 주입·agent·준비 대기·nudge·`assertFiredNear`(§7·§8) |
| `skills/generate-scheduled-tests/SKILL.md` | 변경 | `<!-- forms:begin -->` 절에 F3·F5·F7·F8 패턴 |
| `skills/run-scheduled-job/cli.py` | 변경 | `--build-agent`, 비 Boot 사전 검사, agent 디렉터리·누수 검사(§10) |
| `skills/run-batch-job/probe_forms.py`, `cli.py` | 변경 | `jvm_sysprop → overlay_file` 폴백(§8.3), 정리 레지스트리 읽기·YAML 원문 검사(§13) |
| `skills/plan-tests`, `dependency-map`, `scan-test-assets`, `derive-test-data` | 변경 | `executor_task`, 비 Boot `quartz_job` 케이스(§11.1) |
| `skills/check-test-code/cli.py` | 변경 | R-F3(Boot 상주형 외부 URL 재정의 강제)·R-F4(agent 설정 직접 작성 금지)(§11.2) |
| `skills/troubleshoot-failures/cli.py` | 변경 | 4b 실패 분류(§11.3) |
| `tests/spring-quartz-plain/`, `tests/java-quartz/`, `tests/springboot-executor/`, `tests/java-executor/`, `tests/forms-mixed/` | 신설 | fixture(§14.1) |
| `tests/forms-static/` | 변경 | 4b 정적 음성 앱 추가(§14.1) |
| `tests/e2e/forms/run_e2e.py` | 변경 | E2E-F3·F5·F7·F8·F10, F1·F2·F11·F12 확장(§14.3) |
| `examples/forms/{f3,f5,f7,f8}/` | 신설 | 고정 산출물(REQ-571) |
| `docs/batch-forms.md`, README KO/EN, `commands/*.md` | 변경 | 4b 형태·agent·준비 신호 |

## 4. 즉시 실행 agent (`bbtg-agent`)

### 4.1 기능 범위

| 동작 | 대상 API | 효과 |
|---|---|---|
| `fire` | `ScheduledThreadPoolExecutor.schedule`·`scheduleAtFixedRate`·`scheduleWithFixedDelay`, `java.util.Timer`의 `sched`(모든 `schedule*`가 거치는 private 메서드) | 등록 호출 위치가 사이트와 같으면 첫 실행 지연을 0(Timer는 `time = now`)으로 바꾼다. 반복 주기는 그대로 두되 사이트에 `period_ms`가 있으면 그 값으로 바꾼다(실패 관측용 축소, §8.4) |
| `suppress` | 위와 같음 | 첫 실행 시각을 지금 + 100년으로 미룬다(실행되지 않음). 반환 Future는 원래와 같은 타입이다 |
| `quartz_fire` | `org.quartz.core.QuartzScheduler.start()` 종료 직후 | 대상 `JobKey`에 `triggerJob`, 대상 Job의 원래 트리거들은 `pauseTrigger`(원래 크론 오염 방지) |
| `quartz_pause` | `QuartzScheduler.start()` 진입 직전 | 동거 Job들을 `pauseJob`(스케줄러 스레드가 돌기 전이라 경쟁이 없다) |

`Executors.newScheduledThreadPool`·`newSingleThreadScheduledExecutor`(래퍼 `DelegatedScheduledExecutorService`는 내부 STPE로 위임), Spring `ThreadPoolTaskScheduler`(내부 STPE)가 모두 STPE를 거치므로 위 두 클래스로 F7·F8 지원 API(요구사항 부록 C)를 덮는다.

### 4.2 구조와 격리

- **jar 3개**(`docker/bbtg-agent/`): `bbtg-agent.jar`(`Premain-Class: io.bbtg.agent.Premain`, `Can-Retransform-Classes: true`, 의존성 없음), `bbtg-agent-boot.jar`(부트스트랩용 `io.bbtg.agent.boot.Hook` 하나), `lib/byte-buddy-<v>.jar` + `bbtg-agent-impl.jar`(격리 로더 내용).
- `Premain`은 `Instrumentation.appendToBootstrapClassLoaderSearch(bbtg-agent-boot.jar)` 뒤, 부모가 플랫폼 로더인 `URLClassLoader([impl, byte-buddy])`를 만들어 `io.bbtg.agent.impl.Installer`를 리플렉션으로 부른다. 앱 classpath의 ByteBuddy와 섞이지 않는다.
- `Installer`는 ByteBuddy `AgentBuilder`(`RedefinitionStrategy.RETRANSFORMATION`, `disableClassFormatChanges`, 부트스트랩 클래스 무시 해제)로 STPE·Timer에 `Advice`를 인라인한다. advice 코드는 `Hook.onSchedule(…)`만 부르고 `Hook`은 설치된 처리기(`java.util.function` 인터페이스 하나)에 위임한다. Quartz 클래스는 앱 로더가 나중에 읽으므로 로드 시 변환이다(`QuartzScheduler` 메서드를 리플렉션으로 부른다 — Quartz 타입에 컴파일 의존하지 않음).
- **JaCoCo 공존**: `JAVA_TOOL_OPTIONS = <JaCoCo -javaagent> -javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent/cfg/<tid>.properties [-D…]`. 두 premain이 순서대로 돈다. JaCoCo는 `includes=<앱 기본 패키지>.*`이고 부트스트랩 클래스를 계측하지 않으므로 대상이 겹치지 않는다(§14.2 selftest가 둘을 함께 붙여 확인).
- **실패 정책(fail closed)**: 설정 파일을 읽지 못하거나 변환 설치가 실패하면 agent는 `BBTG_AGENT error=<사유>`를 stderr에 찍고 `System.exit(97)`이 아니라 **premain 예외**로 JVM 기동을 실패시킨다(JVM이 `Error occurred during initialization of VM`로 종료) — 테스트는 "SUT exited before effect"로 실패한다.

### 4.3 설정 파일과 신호

테스트별 `docker/bbtg-agent/cfg/<tid>.properties`(launcher가 쓰고 `close()`에서 지운다):

```properties
version=1
site.1.id=executor:HeartbeatService#start:42
site.1.class=com.example.exec.HeartbeatService
site.1.method=start
site.1.line=42
site.1.action=fire
site.1.period_ms=
site.2.id=timer:ReportTimer#init:30
site.2.class=com.example.exec.ReportTimer
site.2.method=init
site.2.line=30
site.2.action=suppress
quartz.fire=reports.dailyReport
quartz.pause=reports.cleanup,reports.audit
```

- **사이트 일치**: 등록 호출 순간의 스택(`StackWalker`)에서 `class`·`method`가 같고 `line`이 같은 프레임이 있으면 일치한다. 줄 정보가 없는 프레임(`-g:none` 빌드)은 줄을 비교하지 않고, 그 경우 같은 `class#method`의 사이트가 설정에 둘 이상이면 설치 시 오류다(정적 단계가 `agent.site.line_required`로 미리 막는다, §4.4). `TaskScheduler.schedule`처럼 프레임워크를 거치는 등록도 스택에 앱 프레임이 있으므로 첫 등록이 일치하고, 이후 재예약(스케줄러 스레드에서 호출, 앱 프레임 없음)은 일치하지 않는다 — 첫 실행만 당겨진다.
- **신호(stderr, 한 줄)**: `BBTG_AGENT ready version=1 sites=<n>`(설치 완료), `BBTG_AGENT applied site=<id> action=<fire|suppress>`(일치마다 1회, 같은 사이트 반복 일치는 `count=<k>`), `BBTG_AGENT quartz action=<fire|pause> keys=<…> result=<ok|error:…>`. launcher는 이 줄로 준비를 판정하고(§7.1 ②), 대상 사이트의 `applied`가 준비 시한 안에 없으면 "agent target not registered within <t>s"로 실패한다(REQ-525 계열 "주입 실효" 실패 — §11.3 분류는 환경).
- 설정 값은 키 `[A-Za-z0-9._]+`, 값 `[A-Za-z0-9._$#:,-]*`만 허용한다(launcher와 Python `agent_plan.serialize`가 같은 검사, 밖이면 `IllegalArgumentException`).

### 4.4 agent 계획 (`common_lib/agent_plan.py`)

inspect-batch가 진입점마다 `injection`을 정한다.

| 조건 | `injection.mode` | 근거 |
|---|---|---|
| Boot F4·F6b·F6c(기존) | 기존 값 그대로(`supported`·`loader_path` 등, `mode` 키 없음) | REQ-594 |
| 대상이 하드코딩 주기·크론의 Executor·Timer·`TaskScheduler`, 또는 하드코딩 크론의 Quartz RAM | `agent` | §4.1 `fire`/`quartz_fire` |
| 대상 트리거는 재정의·nudge로 되지만 agent로만 무력화되는 동거 작업이 있음(§9.1) | `agent` | `suppress`/`quartz_pause` |
| 그 밖 | `none` | 재정의·nudge만 |

batch-map `agent`(mode가 `agent`일 때만):

```json
{"sites": [{"id": "executor:HeartbeatService#start:42", "class": "com.example.exec.HeartbeatService",
            "method": "start", "line": 42, "action": "fire", "role": "target"},
           {"id": "timer:ReportTimer#init:30", "...": "...", "action": "suppress", "role": "cohabitant", "of": "ReportTimer.init#1"}],
 "quartz": {"fire": ["reports.dailyReport"], "pause": ["reports.cleanup"]},
 "line_required": false}
```

`agent_plan.serialize(agent, period_ms=None)`가 §4.3 properties를 만들고 Java `ScheduledLauncher`는 batch-map의 `agent`를 같은 규칙으로 직렬화한다(두 구현이 같은 바이트를 내는지 selftest가 비교). 같은 `class#method`에 사이트가 둘 이상인데 줄 번호가 없으면 `trigger_unavailable:`("agent site ambiguous without line numbers: …")이다(Maven 기본 `-g`는 줄 번호를 넣는다).

### 4.5 빌드 (`run-scheduled-job --build-agent`)

- 소스: `skills/run-scheduled-job/agent/src/`(Java 17). ByteBuddy 버전은 상수 `AGENT_BYTE_BUDDY = "1.14.19"`(Java 17~23 클래스 파일 지원, `~/.m2` 캐시 확인 2026-10-22). jar 위치는 `~/.m2/repository/net/bytebuddy/byte-buddy/<v>/`에서 찾고, 없으면 `mvn -q dependency:copy -Dartifact=net.bytebuddy:byte-buddy:<v> -DoutputDirectory=<tmp>`(네트워크 필요)로 받는다. 둘 다 실패하면 exit 3.
- `javac --release 17`로 boot·main·impl을 따로 컴파일하고 jar 3개를 만든다(매니페스트는 `agent_build.py`가 쓴다). 출력은 `<compose dir>/bbtg-agent/`이며 원자적으로 교체한다. 소스·ByteBuddy jar의 내용 다이제스트를 `bbtg-agent/build.json`에 남기고, 같으면 다시 빌드하지 않는다.
- `run-scheduled-job` 테스트 실행은 `injection.mode == "agent"`인 batch-map이 있는데 `bbtg-agent/build.json`이 없거나 소스 다이제스트가 다르면 사전 검사 exit 3("run --build-agent")이다.

## 5. 탐지

### 5.1 F3 — 비 Boot Spring Quartz (`detect_quartz_plain.py`, runtime `spring`)

- **JavaConfig**: `@Bean` 메서드 중 반환형 또는 생성식이 `SchedulerFactoryBean`·`JobDetailFactoryBean`·`CronTriggerFactoryBean`·`SimpleTriggerFactoryBean`인 것(신호 리터럴은 `forms.FORMS["F3"].signals`).
  - `JobDetailFactoryBean`: `setJobClass(X.class)`, `setName`(없으면 빈 이름), `setGroup`(없으면 `DEFAULT`), `setDurability`.
  - `CronTriggerFactoryBean`: `setJobDetail(<빈 참조>)`, `setCronExpression(<리터럴|@Value 필드|파라미터>)`, `setName`·`setGroup`(기본: 빈 이름·`DEFAULT`).
  - `SchedulerFactoryBean`: `setJobDetails(…)`·`setTriggers(…)`의 빈 참조, `setDataSource(…)`(있으면 JDBC), `setQuartzProperties(…)`(`Properties` 리터럴 `setProperty` 또는 `PropertiesFactoryBean`의 classpath 파일), `setSchedulerName(…)`.
- **XML**: `<bean class="org.springframework.scheduling.quartz.…FactoryBean">`의 `<property name=… value|ref>`로 같은 항목을 읽는다. `${…}`는 4a `config_sources`로 해석한다.
- **job store**: `setDataSource`가 있거나 quartzProperties의 `org.quartz.jobStore.class`가 `jdbcjobstore` 계열이면 `trigger.kind = "quartz.jdbc"`, 아니면 `"quartz.ram"`(REQ-511c). 테이블 접두는 `org.quartz.jobStore.tablePrefix`(기본 `QRTZ_`).
- **`SCHED_NAME`**(REQ-511d): `setSchedulerName` 리터럴 → quartzProperties `org.quartz.scheduler.instanceName` → **`SchedulerFactoryBean`의 빈 이름**(Spring은 이름이 없으면 빈 이름을 스케줄러 이름으로 쓴다) 순서. 리터럴이 아니면(식·설정 키) 설정 키를 해석하고, 해석할 수 없으면 `quartz_sched_ambiguous:`("scheduler name not static: …"). 정적 값이 틀릴 수 있으므로 실행 시 준비 신호(§7.1 ④)가 그 세 값의 `QRTZ_TRIGGERS` 행이 생기는지로 다시 확인한다.
- `isClustered=true` → `trigger_unavailable:`("clustered Quartz not supported").
- 진입점: Job마다 하나(`kind=quartz_job`, `name=<group>.<name>`, `file_stem = quartz_file_stem(group, name)` — 2차와 같은 규칙). 앱의 `main`은 4a `entry_main`처럼 컨텍스트를 띄우는 `main`이며 `launch.runtime_main`에 기록한다.
- 효과: Job 클래스 `execute`/`executeInternal` 본문(1단계 호출)의 쓰기 테이블·외부 URL을 4a `detect_resident._effects`·`_url_props`로 얻어 `effects`·`observe.target`에 둔다(F6a와 같은 대상 선택 규칙, 4a spec §6.3).

### 5.2 F5 — 순수 Java Quartz (`detect_quartz_plain.py`, runtime `plain`)

- `new StdSchedulerFactory()`(classpath `quartz.properties`), `new StdSchedulerFactory("<file>")`(classpath 파일), `new StdSchedulerFactory(<Properties>)`(`Properties.load(getResourceAsStream("<file>"))`면 그 파일, 아니면 `config_source_dynamic:`)에서 설정 파일을 정한다. `.getScheduler()`·`.scheduleJob(job, trigger)`·`.start()` 순서로 스케줄러 사용을 확인한다.
- Job·Trigger: 2차 `detect_sched._quartz_jobs`의 `JobBuilder.newJob`·`withIdentity`·`cronSchedule`·`SimpleScheduleBuilder` 해석을 재사용한다(Boot 전제 없음). 크론 인자가 `props.getProperty("k")`면 `config_sources`의 `classpath_file` 출처다.
- `quartz.properties`(REQ-504d2, 512b): `common_lib/quartz_props.read(file)`이 `org.quartz.jobStore.class`(`RAMJobStore` → ram, `jdbcjobstore.JobStoreTX`/`JobStoreCMT` → jdbc), `org.quartz.scheduler.instanceName`(기본 `QuartzScheduler`) → `SCHED_NAME`, `org.quartz.jobStore.dataSource` → `org.quartz.dataSource.<ds>.{URL,user,password}` → DB 출처, `tablePrefix`를 돌려준다. 이 파일의 키는 출처 `{"kind":"classpath_file","file":"quartz.properties"}`, `via = overlay_file`이다(Quartz가 시스템 프로퍼티로 덮는 동작은 생성자 형태에 따라 달라 쓰지 않는다).
- 한 앱의 스케줄러가 둘 이상이면 각 스케줄러의 파일이 따로 있어야 하고, 진입점은 자기 스케줄러의 값을 기록한다.

### 5.3 F7·F8 — Timer·Executor (`detect_executor.py`)

- **등록 호출(사이트)**: 메서드 본문에서 다음 호출을 찾는다.
  - 수신자가 `ScheduledExecutorService`/`ScheduledThreadPoolExecutor` 타입(필드·지역 변수 선언, 또는 `Executors.newScheduledThreadPool`·`newSingleThreadScheduledExecutor`로 초기화)인 `schedule(r, d, u)`·`scheduleAtFixedRate(r, i, p, u)`·`scheduleWithFixedDelay(r, i, p, u)`.
  - 수신자가 `java.util.Timer`인 `schedule(t, d[, p])`·`schedule(t, Date[, p])`·`scheduleAtFixedRate(…)`.
  - (F7만) 주입된 `TaskScheduler`/`ThreadPoolTaskScheduler` 필드의 `schedule(r, Trigger)`(`new CronTrigger(<expr>)`·`new PeriodicTrigger(…)`), `scheduleAtFixedRate(r, Duration)`·`scheduleWithFixedDelay(r, Duration)`.
  - (F7만) `SchedulingConfigurer.configureTasks`의 `registrar.addCronTask`·`addFixedRateTask`·`addFixedDelayTask`·`addTriggerTask` — 트리거가 설정값일 때만 지원(§1.5).
- **등록 위치 조건**: F7은 Spring 빈의 `@PostConstruct`·생성자·`ApplicationRunner`/`CommandLineRunner`·Ready 리스너·`@Bean` 메서드, F8은 `main` 또는 `main`이 직접 부르는 메서드(1단계). 그 밖의 위치(요청 처리 중 등록 등)는 진입점을 만들지 않는다.
- **진입점**: 사이트마다 하나. `kind = "executor_task"`, `name = <Registrar>.<method>#<k>`(k = 그 메서드 안 등록 호출의 1부터 시작하는 순번), `file_stem = scheduled_file_stem(class, method)` + (k > 1이면 `-<k>`), `task = {api, site: {class, method, line}, runnable: {class, method}|null, initial_delay, period|cron, unit}`. `initial_delay`·`period`는 `{"literal_ms": n}` 또는 `{"source": {...}, "key": k, "default_ms": n|null}`. `TimeUnit` 리터럴로 ms 환산한다(알 수 없으면 `trigger_unavailable:`).
- **설정 출처**(REQ-514d, 515b): F7 — `@Value("${k:def}")` 필드·파라미터, `Environment.getProperty("k"[, def])` → Boot `cli_arg`. F8 — `System.getProperty("k", def)` → `jvm_sysprop`, `System.getenv("K")`(+ `Optional.ofNullable(…).orElse(def)`·삼항 기본값) → `env`, `Properties` classpath 파일 → `overlay_file`(`config_sources`, §8.1). `Long.parseLong(…)`·`Duration.parse(…)` 감싸기는 벗긴다.
- **효과**(REQ-514e): `runnable` 본문 — 람다 블록, 메서드 참조 대상, `new X()`의 `X.run`(TimerTask 포함) — 의 1단계 호출까지 4a `_effects`·`_url_props`·`_target`으로 `effects`·`observe.target`을 정한다.
- **트리거 경로**(§8.4): `trigger.kind = "executor.externalized"`(지연·주기 모두 재정의 가능) / `"executor.hardcoded"`(하나라도 리터럴), `"timer.*"`, `"task_scheduler.*"` 같은 두 값 체계다.

### 5.4 레지스트리·kind

```python
FORMS += {
  "F3": Form(kind="quartz_job",    lifecycle="resident", family="scheduled", runtimes=("spring",), signals=_F3_SIGNALS),
  "F5": Form(kind="quartz_job",    lifecycle="resident", family="scheduled", runtimes=("plain",),  signals=_F5_SIGNALS),
  "F7": Form(kind="executor_task", lifecycle="resident", family="scheduled", runtimes=("boot",),   signals=_EXEC_SIGNALS),
  "F8": Form(kind="executor_task", lifecycle="resident", family="scheduled", runtimes=("plain",),  signals=_EXEC_SIGNALS),
}
RESIDENT_KINDS = tuple(sorted({f.kind for f in FORMS.values() if f.lifecycle == "resident"}))   # 하드코딩 제거
```

- `form_of`는 `(kind, runtime)`이 유일하므로 고치지 않는다(4a 최종 리뷰 §5). `executor_task`가 `spring` 런타임이면(Boot 없는 Spring 앱의 Executor) `form_unknown:`이다(요구사항 부록 C의 F7은 Boot, F8은 plain).
- `entry_point.load_batch_map`: `executor_task` → `StartMethod(class=task.runnable.class or site.class, method=task.runnable.method or site.method, role="resident")`. 비 Boot `quartz_job`은 기존 분기 그대로(`quartz.job_class`).
- 사유 접두는 새로 만들지 않는다. 4b는 기존 닫힌 집합(`quartz_sched_ambiguous:`·`readiness_unknown:`·`trigger_unavailable:`·`external_url_hardcoded:` 등)만 쓴다.

## 6. 컨테이너화

### 6.1 런타임 어댑터 변경

- `startup_signal()`을 `readiness_kinds() -> tuple`로 바꾼다. boot: `("started_log",)`, spring·plain: `("log_marker", "agent_marker", "listen_port", "db_write", "log_literal")`(§7.1 우선순위 순). 호출자는 4a의 `startup_signal` 사용처 하나(`run-scheduled-job`)뿐이다.
- `resident_entrypoint(cp)`: 비 Boot는 4a `compose_entrypoint`와 같은 `["java","-cp","/bbtg-overlay:" + cp.runtime_path]`(main FQN은 앱 인자 첫 값). boot는 쓰지 않는다(2차 `scheduled` 서비스).

### 6.2 비 Boot `scheduled` 서비스 (`render_plain.render_scheduled_service`)

- 이름 `scheduled`, `profiles: [scheduled]`, `restart: "no"`, 엔트리포인트 `resident_entrypoint`, 환경 `TZ`·`JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}`, 볼륨 JaCoCo 2개(2차와 같음), 네트워크 `bbtg-sandbox`만. `scheduled-inject`는 만들지 않는다.
- agent·overlay 디렉터리는 compose에 두지 않고 launcher가 `docker compose run -v <abs>/bbtg-agent:/bbtg-agent:ro -v <abs>/bbtg-overlay/<tid>:/bbtg-overlay:ro`로 붙인다(4a E-2와 같은 이유, Boot `scheduled` 서비스 골든을 바꾸지 않기 위해 Boot F7도 같은 방식).
- 한 비 Boot 앱에 종료형(F2)과 상주형(F3·F5·F8)이 같이 있으면 `batch`와 `scheduled` 두 서비스를 모두 렌더링한다.
- **게이트 일반화**(4a 최종 리뷰 후속 11): `prepare-test-env`의 비 Boot `runtime` 섹션 조건 `batch.present`를 "`runtime ∈ {spring, plain}`이고 FORMS 중 그 런타임 형태의 신호가 소스에 하나라도 있음"(`forms.nonboot_signals_present(project, runtime)`)으로 바꾼다. Boot 앱 출력은 바뀌지 않는다(REQ-526c 골든).
- 격리: 상주형 비 Boot도 2차 `db_per_test`(테스트별 스키마, MySQL/MariaDB). Quartz JDBC 테이블 DDL은 2차 `03-quartz-<db>.sql`을 같은 방식으로 `init-db`와 테스트 스키마에 적용한다(2차 `TestSchema`의 DDL 목록).

### 6.3 샌드박스와 하드코딩 외부 URL (REQ-541b)

- 비 Boot 상주 SUT의 외부 base URL이 재정의 가능하면 4a처럼 `url_prefix`(`http://wiremock:8080/t/<tid>`)다(REQ-541a).
- 하드코딩이면 `external_hosts`(리터럴 URL의 `scheme://host:port`)를 기록하고, `http`이고 포트가 WireMock 포트(8080)와 같을 때만 WireMock 컨테이너에 샌드박스 네트워크 별칭(`aliases: [<host>]`)을 붙여 그 호스트 이름이 WireMock으로 가게 한다. 이 진입점의 외부 격리는 `lock`(WireMock 접두 없이 같은 경로를 공유하므로 직렬)이다. `https`이거나 포트가 다르면 `external_url_hardcoded:`.
- Boot F7(샌드박스 밖, 2차 `scheduled` 서비스)에서 외부 URL이 하드코딩이면 실제 외부로 나가므로 `external_url_hardcoded:`이다. 재정의 가능하면 R-F3(§11.2)가 생성 테스트의 재정의 인자를 강제한다.

## 7. 비 Boot 상주형 기동과 준비 판정 (REQ-520)

### 7.1 준비 신호 선택 (`common_lib/readiness.py`)

batch-map `readiness = {kind, value, source, timeout_s}`. 비 Boot 상주 진입점마다 다음 순서로 첫 번째 가능한 신호를 고른다(REQ-520b). Boot 진입점(F7 포함)은 2차 `Started` 로그 프로브(`scheduled-startup.json`)를 그대로 쓴다(`readiness` 키를 쓰지 않음).

| 순위 | `kind` | 조건 | `value` |
|---|---|---|---|
| ① | `log_marker` | `.bbtg/forms-readiness.json`에 진입점 항목이 있음(`inspect-batch --readiness-marker <진입점>=<리터럴>`) | 리터럴(정규식 아님, 부분 일치) |
| ② | `agent_marker` | `injection.mode == "agent"` | 대상 사이트의 `BBTG_AGENT applied site=<id>`(Quartz는 `quartz action=fire … result=ok`) |
| ③ | `listen_port` | `main`(1단계)에 `new ServerSocket(<리터럴>)`·`HttpServer.create(new InetSocketAddress(<리터럴>)…)` | 포트. 확인은 `docker exec <c> bash -c 'exec 3<>/dev/tcp/127.0.0.1/<port>'` |
| ④ | `db_write` | Quartz JDBC | `SELECT COUNT(*) FROM <prefix>TRIGGERS WHERE SCHED_NAME=? AND TRIGGER_GROUP=? AND TRIGGER_NAME=?` ≥ 1(테스트 스키마) |
| ⑤ | `log_literal` | `main`에서 스케줄러 시작·등록 호출 뒤에 오는 `System.out/err.println("<리터럴>")`·로거 `info("<리터럴>")` | 리터럴(포맷 자리표시자 `{}`·`%` 앞까지) |

- 요구사항 REQ-520b의 ①~④에 agent 마커를 ②로 끼운다(§15 역전파). agent가 붙으면 대상 등록이라는 가장 직접적인 신호가 있기 때문이다.
- 하나도 없으면 `generation: unsupported` + `readiness_unknown:`("no readiness signal; set one with inspect-batch --readiness-marker <entry>=<literal>")(REQ-520c).
- `timeout_s`: 기본 120, `.bbtg/forms-readiness.json`의 `timeout_s`로 진입점별 변경(10~600).

### 7.2 기동·준비 대기 (`ScheduledLauncher`, 비 Boot)

`startResident`(4a 시그니처 그대로)가 비 Boot 진입점에서:
1. 기준값을 잰다(4a와 같음).
2. 주입(§8.1)·agent 설정(§4.3)을 준비하고 `docker compose run -d … scheduled <main FQN> <앱 인자>`로 띄운다.
3. `awaitReady()`: 500ms마다 ① 컨테이너가 `running`이 아니면 `AssertionError("SUT startup failed (exit <code>): " + logTail(50))`(REQ-520d) ② 신호 확인. `timeout_s`를 넘기면 `docker kill --signal=QUIT <c>`로 스레드 덤프 1회, 2초 뒤 `logTail(200)`을 담아 `AssertionError("SUT readiness timeout after <t>s (<kind>): …")`(REQ-520e) 후 `stop()`.
4. 준비 뒤 Quartz JDBC면 nudge(§8.2), 그다음 호출자가 `awaitEffect`.

시간 예산은 `readiness.timeout_s`(준비) + `observe.window_s`(관측)이고 고정 유예는 없다. 준비 신호가 이미 지난 로그 줄이어도(빠른 앱) `docker logs`를 처음부터 읽으므로 놓치지 않는다.

## 8. 설정 주입과 트리거

### 8.1 비 Boot 상주형 주입 (REQ-521·524b)

생성 테스트는 Boot와 같은 모양으로 `extraArgs`에 `--<key>=<value>`를 준다. launcher가 batch-map `overrides[]`에서 키의 `via`를 찾아 바꾼다(키가 없으면 `IllegalArgumentException("unknown override key …")`).

| `via` | 전달 |
|---|---|
| `jvm_sysprop` | `JAVA_TOOL_OPTIONS`(JaCoCo·agent 뒤)에 `-Dkey=value`. 값은 `ProcessBuilder` env로만 넘기고 compose에는 `-e JAVA_TOOL_OPTIONS`(이름만)(4a E-20) |
| `env` | `-e <KEY>`(이름만) + 자식 프로세스 env에 값. 키 `[A-Z_][A-Z0-9_]*` |
| `overlay_file` | `docker/bbtg-overlay/<tid>/<file>`에 4a `overlay_content` 규칙(원본 키 유지, ISO-8859-1, `Properties.store` 이스케이프)으로 쓰고 `-v …:/bbtg-overlay:ro`. `close()`에서 지운다 |

DB URL·사용자·비밀번호는 launcher가 직접 붙인다(테스트 스키마 URL, `runtime.json`의 `container_db`). 호출자가 DB 키를 `extraArgs`에 주면 `IllegalArgumentException`(4a E-17과 같은 이유). 허용 문자·비밀 마스킹은 4a `validate_jvm_props`·`secret_literals`와 같은 규칙이다(Java 쪽은 `BatchLauncher`의 검사 함수를 같은 문구로 복제하고 selftest가 두 구현의 판정을 비교).

### 8.2 Quartz JDBC nudge (REQ-531a·b·c)

`QuartzMeta.nudgeTrigger(db, prefix, schedName, group, name)`(새 오버로드, 기존 2인자 버전은 그대로):

```sql
UPDATE <prefix>TRIGGERS SET NEXT_FIRE_TIME = ?
 WHERE SCHED_NAME = ? AND TRIGGER_GROUP = ? AND TRIGGER_NAME = ? AND TRIGGER_STATE = 'WAITING'
```

- 갱신 행 수가 정확히 1이 아니면 1초 간격 5회 재시도 뒤 `AssertionError("quartz nudge updated <n> rows (expected 1) for <sched>/<group>.<name>")`. 0행이면 진단에 그 스키마의 `(SCHED_NAME, TRIGGER_GROUP, TRIGGER_NAME, TRIGGER_STATE)` 목록을 붙인다.
- 발화 관측·완료 상관도 같은 세 값으로 한정한다: `FIRED_TRIGGERS`·`TRIGGERS` 조회에 `SCHED_NAME = ?`를 넣는다(REQ-531a).
- **정적 모호성**(REQ-531b): 같은 앱에서 JDBC 스케줄러 둘이 같은 DataSource·같은 `tablePrefix`·같은 `SCHED_NAME`을 쓰고 대상 `(group, name)`이 겹치면 `quartz_sched_ambiguous:`.
- **공유 JobStore 음성**(REQ-531c): `SCHED_NAME`이 다르고 그룹·이름이 같은 두 스케줄러 fixture에서 대상만 당겨지고 다른 스케줄러 Job의 효과가 0임을 사후 단언한다.

### 8.3 `jvm_sysprop → overlay_file` 폴백 (REQ-521)

- **종료형(F2)**: `--probe-forms`가 `via=jvm_sysprop`이고 출처가 classpath 파일(`property_source`·`placeholder`)인 진입점에서 미검증이면, 같은 파일의 overlay로 한 번 더 프로브한다. 검증되면 `forms-probe.json entries[<이름>] = {verified: true, via: "overlay_file", via_fallback_from: "jvm_sysprop", …}`이고, inspect-batch는 그 진입점 `overrides[].via`를 `overlay_file`로 기록한다. 4a fixture `strictExport`(`setLocalOverride(true)`)가 이 경로로 **지원**으로 바뀐다(E2E-F2 기대값 변경, §15). 출처가 시스템 프로퍼티뿐이면 폴백하지 않는다(`override_unverified:` 유지).
- **상주형(F3)**: 프로브가 없으므로 정적으로 정한다. `config_sources`가 `PropertySourcesPlaceholderConfigurer.setLocalOverride(true)`(JavaConfig) 또는 `<context:property-placeholder local-override="true">`(XML)를 찾으면 그 파일 출처의 키를 처음부터 `overlay_file`로 기록한다(`via_reason: "local_override"`). 그 밖의 무시 동작은 테스트 안 확인(§8.5)이 "override not effective"로 잡는다.

### 8.4 트리거 경로 표

| 형태 | 트리거 출처 | 경로 | 테스트 패턴 |
|---|---|---|---|
| F3·F5 JDBC | 무관 | 준비(④) → nudge(§8.2) | `quartzNudge_<job>` |
| F3·F5 RAM | 설정값 크론 | 재정의 `--<key>=${FIRE_CRON_QUARTZ}`(2차 치환 규칙, 발화 시각은 표 아래 규칙) | `quartzProperty_<job>` |
| F3·F5 RAM | 하드코딩 크론 | agent `quartz_fire`(REQ-531d) | `quartzAgent_<job>` |
| F7·F8 Executor·Timer | 지연·주기 모두 설정값 | 재정의(지연 0, 주기 = `window_s*1000/4`) | `executorProperty_<task>` |
| F7·F8 Executor·Timer | 하나라도 하드코딩 | agent `fire`(REQ-533b) | `executorAgent_<task>` |
| F7 `TaskScheduler` | 설정값 크론·주기 | 재정의(`${FIRE_CRON}` 또는 짧은 주기) | `executorProperty_<task>` |
| F7 `TaskScheduler` | 하드코딩 | agent `fire`(첫 예약만) | `executorAgent_<task>` |
| F7 `SchedulingConfigurer` | 설정값 | 재정의 | `executorProperty_<task>` |
| F7 `SchedulingConfigurer` | 하드코딩 | — `trigger_unavailable:` | — |

- 재정의 경로의 크론 발화 시각(설정값 크론, REQ-525b·531e): 비 Boot는 Boot `Started` 프로브가 없으므로, launcher가 `fireAt = now + firstFireLead`로 치환한다. `firstFireLead`는 `readiness.timeout_s`의 절반과 30초 중 작은 값이고, 준비가 `fireAt` 뒤에 끝나면 `AssertionError("SUT ready after fire time; raise readiness or fire lead")`(놓친 1회 발화는 복구가 없으므로 진단을 분명히 한다). 2차와 같이 놓침은 best-effort 한계로 기록한다.
- **원래 주기 오염 방지**(REQ-533c): agent `fire`는 첫 실행만 당기고 원래 주기를 그대로 둔다. 생성 테스트는 기준값 대비 증가분 ≥ `N_R`만 단언한다. 원래 주기가 `W_R`보다 긴 하드코딩 작업에 대해 E2E가 독립 관측으로 "창 안 실행 = 정확히 1회"를 단언한다(agent가 등록을 중복시키거나 주기를 바꾸지 않음).

### 8.5 주입 실효 확인 (REQ-525a·b·c, 상주형)

4a §8.3(테스트 스키마 효과, 기본 스키마 불변, `/t/<tid>/` 요청)에 더한다.
- **스케줄 재정의**(REQ-525b): `awaitEffect`가 첫 효과를 관측한 시각을 기록한다(`firstEffectAt()`). 재정의 경로 테스트는 `sut.assertFiredNear(expectedEpochMs, toleranceMs)`를 부르며, 기대 시각은 크론이면 `fireAt`, 주기면 기동 시각 + 재정의 지연, 허용 오차는 재정의 주기의 50%(크론은 30초). 어긋나면 `AssertionError("override not effective: first effect at … expected … ±…")`.
- agent 경로는 §4.3의 `applied` 신호가 실효 확인이다.

### 8.6 작업 실패 관측 (REQ-536a·b·c)

| REQ | fixture 시나리오 | 테스트 단언 |
|---|---|---|
| 536a | Quartz Job이 입력의 오류 표식 행에서 `JobExecutionException` | 업무 행 롤백(상태 불변), 오류 기록 행 1건, 대상 외부 호출 0 |
| 536b | Executor 작업이 표식 행에서 예외 → STPE가 그 작업의 이후 실행을 멈춤 | 첫 시도 기록 1건 뒤, 짧은 주기(agent `period_ms` 또는 재정의 주기) × 3 동안 추가 시도 0 |
| 536c | 같은 `Timer`의 작업 A가 예외 → Timer 스레드 종료로 작업 B도 멈춤 | A 실패 뒤 B 효과 증가 0(관측 시작은 A 실패 신호 이후) |

실패 시나리오 테스트는 green이 정상이며(실패 동작 관측), 분류는 §11.3이다.

## 9. 동거 작업 (REQ-542, 비 Boot·F7)

### 9.1 무력화 능력표 (부록 B-8)

| 런타임 | 동거 작업 | 무력화 | 수단 |
|---|---|---|---|
| boot | `@Scheduled`·Quartz(Boot) | 가능 | 2차 그대로(비활성 값·오버라이드 jar) |
| boot | JDK Executor·Timer, `TaskScheduler` 직접 호출(F7) | 가능 | agent `suppress` |
| boot | `SchedulingConfigurer` 하드코딩 | 가능 | 2차 `NoopTaskScheduler`가 `injection.supported`일 때만, 아니면 불가 |
| spring·plain | 같은 스케줄러의 다른 Quartz Job | 가능 | agent `quartz_pause`(설정값 크론이면 `0 0 0 1 1 ? 2099` 재정의로도 가능 — 재정의를 우선) |
| spring·plain | Executor·Timer | 가능 | 주기·지연 설정값이면 큰 값 재정의, 아니면 agent `suppress` |
| 모두 | 스케줄러 없는 루프·스레드(F6a형, `main` 안 무한 루프) | 불가 | 4a 원칙: 효과 겹침·미확인 → `coexisting_conflict:`, 안 겹침 → `cohabitants_uncontrolled` |

- 탐지는 4a `cohabitants[]` 형식(`{name, controllable, effects, blocked_by}`)에 `via`(`override`·`agent`·`none`)를 더한다. 무력화한 동거 작업은 테스트 끝에 효과 0을 사후 단언한다(4a R6과 같음).
- 동거 작업 무력화에 agent가 필요하면 대상의 `injection.mode = "agent"`가 된다(§4.4).

### 9.2 혼합 fixture (E2E-F10)

`tests/forms-mixed`(Boot): F6c 하드코딩 `@Scheduled` + F7 Executor 둘(하나는 대상 효과와 겹침, 하나는 안 겹침) + 대상과 효과가 겹치는 `@PostConstruct` threaded 루프 하나. 기대: F7 동거는 agent로 무력화되어 대상 테스트 생성 가능, F6a 루프와 겹치는 진입점은 `coexisting_conflict:`, 안 겹치는 진입점은 `cohabitants_uncontrolled`에 루프 이름.

## 10. 실행기 (`run-scheduled-job`)

- `--build-agent`(§4.5). `--build-override`·`--probe-startup`과 함께 줄 수 있다(순서: agent → override → probe).
- **비 Boot 사전 검사**(`nonboot_precheck`, exit 3): `runtime.json`이 있고 `unsupported`가 없음, `scheduled` 서비스가 internal `bbtg-sandbox`에만 붙음(compose 모델과 YAML 원문 둘 다 — 4a `sandbox_yaml_errors` 재사용), `scheduled-startup.json`·`override.jar`를 요구하지 않음, jar 다이제스트가 `runtime.json`과 같음, agent 빌드(§4.5). 선택한 테스트 클래스의 batch-map이 `generation: unsupported`면 거부(4a E-21과 같은 규칙).
- Boot 앱의 F7 진입점은 2차 사전 검사 그대로이며, `injection.mode == "agent"`면 agent 빌드 검사만 더한다.
- sys props: `test.scheduled.agent-dir`(`<compose>/bbtg-agent`), `test.scheduled.overlay-dir`(`<compose>/bbtg-overlay`), `test.scheduled.runtime-json`. 비밀 값은 4a E-20처럼 env(`BBTG_SCHED_SECRET_VALUES`)로만 넘긴다.
- **누수 검사**: 기존(라벨 컨테이너·스키마)에 `bbtg-agent/cfg/T<run>*.properties`와 `bbtg-overlay/T<run>*` 잔존을 더한다. 잔존은 exit 4.

## 11. 생성·검사·분류

### 11.1 하류 스킬

| 스킬 | 변경 |
|---|---|
| `plan-tests` | `SCHEDULED_KINDS`를 `forms.kinds_of("scheduled")`로. `executor_task` 케이스: §8.4 표의 패턴 + `periodShrink`(4a E-3 조건: 기본 주기 > 창일 때만) + 실패 시나리오(§8.6, 효과 테이블에 오류 표식 칼럼이 있을 때). 비 Boot `quartz_job`: `quartzNudge`·`quartzProperty`·`quartzAgent` + `sharedStoreIsolation`(같은 테이블 접두를 쓰는 다른 `SCHED_NAME` 스케줄러가 있을 때) |
| `dependency-map`·`scan-test-assets`·`derive-test-data` | `executor_task`를 `resident_loop`와 같은 경로로(관측 대상 기반) |
| `entry_point` | §5.4 |

### 11.2 check-test-code

| 규칙 | 프로필 | 검사 |
|---|---|---|
| R-F3 | scheduled | Boot 상주형(F6a·F7) batch-map의 `effects.url_properties` ∪ 무력화 불가 동거 작업 `url_properties`의 각 키에 대해, `startResident(` 호출 인자에 `--<key>=http://wiremock:8080/t/` + tid가 있다(4a 최종 리뷰 후속 1). 없으면 위반 |
| R-F4 | scheduled | 테스트 소스가 `bbtg-agent`·`/bbtg-agent/cfg`를 문자열로 참조하거나 agent 설정을 직접 쓰지 않는다(agent 설정·해제는 launcher 전용, REQ-552b). `startResident` 결과의 정지는 R-F1이 이미 강제하므로 해제가 teardown에 있음이 보장된다 |

양성·음성 검증 사본 각 1개(`tests/validate-fixtures/`).

### 11.3 실패 분류 (REQ-553)

| 상황 | 분류 |
|---|---|
| "SUT startup failed (exit …)" | 환경 — 마지막 로그 50줄 |
| "SUT readiness timeout …" | 시한 초과 — 스레드 덤프 첨부 |
| "agent target not registered …"·"quartz nudge updated N rows …" | 환경(주입 실효) |
| `BBTG_AGENT error=` | 환경 |
| 로그의 `JobExecutionException`·Executor/Timer 예외 + 업무 단언 실패 | SUT 결함 |
| "override not effective: first effect at …" | 환경 |

`troubleshoot-failures` 규칙과 `diagnostic_buckets`에 위 문구를 더한다.

## 12. 오류 처리

| 상황 | 처리 |
|---|---|
| ByteBuddy jar 없음·다운로드 실패 | `--build-agent` exit 3 |
| agent 설치 실패(JDK 버전 등) | premain 예외 → JVM 기동 실패 → "SUT startup failed" + `BBTG_AGENT error=` |
| 준비 신호 없음 | `readiness_unknown:` 미지원 |
| 준비 시한 초과 | 스레드 덤프 + "SUT readiness timeout" |
| nudge 행 수 ≠ 1 | "quartz nudge updated N rows" |
| 정적 `SCHED_NAME`이 실제와 다름 | 준비(④) 시한 초과, 진단에 실제 `SCHED_NAME` 목록 |
| agent 설정 파일 삭제 실패 | run record `leak:true` → 누수 검사 실패 |
| `docker kill --signal=QUIT` 실패 | 경고만 남기고 로그로 진행 |

## 13. 4a 후속 정리 (4a 최종 리뷰 §7)

| 후속 | 4b 처리 |
|---|---|
| 1 F6a 외부 URL 재정의 강제 | R-F3(§11.2), F7에도 적용 |
| 3 프로브 정리 레지스트리 무독 | `--probe-forms` 시작 시 `probe-resources/*.json`의 남은 자원을 보고하고, 이 RUN_ID가 아닌 자원은 지우지 않되 exit 4 대신 경고 + 정리 명령 안내. 같은 RUN_ID 잔존은 정리 |
| 4 프로브 YAML 원문 검사 | `--probe-forms`도 `sandbox_yaml_errors` |
| 7 비표준 JDBC URL | `container_url`이 `jdbc:<db>://host[:port]/` 꼴이 아니면 `runtime.unsupported = "dialect_unsupported: non-standard JDBC URL …"` |
| 8 compose 비밀번호 불일치 | compose 머리의 기본값과 `runtime.json container_db.password`를 같은 값(`app_pass`)으로 |
| 11 확장성 하드코딩 | §1.1-4의 위치를 `forms.is_nonboot(entry)`·`forms.kinds_of(family)`·`RESIDENT_KINDS` 유도로 바꾼다(첫 task) |
| 12 lint 대상 | `FORMS_TARGETS`에 `troubleshoot-failures/cli.py`·`plan-tests/cli.py`·`prepare-test-env/cli.py`를 넣고, 그 파일의 형태 리터럴을 레지스트리 참조로 옮긴다. 새 모듈(`detect_quartz_plain`·`detect_executor`·`agent_plan`·`quartz_props`·`readiness`·agent Java 소스)도 대상 |
| 14 shade 프로파일 stale | `docs/batch-forms.md`·`run-batch-job` SKILL.md에 문서화(동작 불변) |
| 15 `markLeak` summary 증가 | 기록 없는 tid는 `runs`를 늘리지 않게 수정(재현 selftest 먼저) |
| N3 `unsupported_test_errors` 범위 | 클래스명 대조에 batch-map `file_stem`·`pascal_name` 기반 패턴을 더한다 |
| rmtree `onerror` | `onexc`(3.12+)·`onerror`(3.9~3.11) 분기 |
| 3a `--all` 시간 여유 | E2E-L16의 하위 회귀가 `run_tests`/`run_selftests`를 다시 돌지 않게 `--skip-unit` 전달(L16 고유 단언은 유지). 4b 회귀 게이트 전 task |

연기: MySQL 9·MariaDB 11 실측, 공용 selftest의 mysql echo-stub flaky, F9 동점 패턴 drift(4c).

## 14. 테스트 전략

### 14.1 fixture

모두 Java 17, Maven 단일 모듈, MySQL 8. 버전은 `~/.m2` 캐시에서 고른다(Quartz 2.3.2, Spring Framework 6.1.14, Boot 3.2.5, HikariCP 5.1.0, mysql-connector-j 8.0.33).

**`tests/spring-quartz-plain/`**(spring) — `AnnotationConfigApplicationContext` + XML import, `main` 하나.

| 진입점 | 구성 | 기대 |
|---|---|---|
| `settle.settleJob` | JavaConfig RAM, 크론 `@Value("${quartz.settle.cron}")`(`@PropertySource classpath:quartz-app.properties`), `settle_result` INSERT, 오류 표식 행이면 `JobExecutionException`(536a) | F3, `quartz.ram`, 재정의 경로, `SCHED_NAME = settleScheduler`(빈 이름) |
| `archive.archiveJob` | XML JDBC(`setDataSource`), 하드코딩 크론, `archive_log` INSERT | F3, `quartz.jdbc`, nudge, `SCHED_NAME = archiveSched`(`schedulerName` 속성) |
| `purge.purgeJob` | JavaConfig RAM, 하드코딩 크론 `0 0 3 * * ?`, `purge_log` INSERT | F3, agent `quartz_fire` |
| `report.dailyReport`(스케줄러 A·B) | 두 JDBC 스케줄러가 같은 테이블, `SCHED_NAME` `schedA`·`schedB`, 같은 그룹·이름, 효과 테이블 `report_a`·`report_b` | A 진입점 지원(531c 음성: B 효과 0), B도 지원 |

**`tests/java-quartz/`**(plain) — `StdSchedulerFactory`.

| 진입점 | 구성 | 기대 |
|---|---|---|
| `ram.heartbeatJob` | `quartz.properties`(RAM), 하드코딩 크론, `hb_log` INSERT | F5, agent |
| `jdbc.ledgerJob` | `quartz-jdbc.properties`(JobStoreTX, `instanceName=ledgerSched`, DataSource URL), 크론 `props.getProperty("ledger.cron")`(같은 파일), `ledger_entry` INSERT, 오류 표식 → `JobExecutionException` | F5, `quartz.jdbc`, `via=overlay_file`, nudge |

**`tests/springboot-executor/`**(boot)

| 진입점 | 구성 | 기대 |
|---|---|---|
| `PollService.start#1` | `@PostConstruct` STPE `scheduleWithFixedDelay`, 지연·주기 `@Value`, `poll_log` INSERT + 외부 호출(`partner.base-url`) | F7, 재정의 |
| `AuditTimer.init#1` | `@PostConstruct` `Timer.scheduleAtFixedRate` 하드코딩 10분, `audit_log` INSERT | F7, agent fire |
| `ReportScheduler.register#1` | 주입 `TaskScheduler.schedule(r, new CronTrigger("0 0 2 * * *"))` | F7, agent fire(첫 예약) |
| `TickConfig.configureTasks#1` | `SchedulingConfigurer` `addFixedRateTask` 하드코딩 | `trigger_unavailable:` |

**`tests/java-executor/`**(plain) — `main`이 등록 후 `log_literal`("executor started")을 찍는다.

| 진입점 | 구성 | 기대 |
|---|---|---|
| `Main.main#1` | STPE, 주기 `System.getProperty("tick.period.ms","600000")`, `tick_log` INSERT | F8, `jvm_sysprop` |
| `Main.main#2` | STPE, 주기 `System.getenv("SYNC_PERIOD_MS")`(기본 600000), `sync_log` INSERT + 외부 호출(base URL `System.getenv("PARTNER_URL")`) | F8, `env`, `url_prefix` |
| `Main.main#3` | STPE, 주기 `app.properties`(classpath)의 `export.period.ms`, `export_log` INSERT | F8, `overlay_file` |
| `Main.main#4` | `Timer` 하드코딩 30분, `cleanup_log` INSERT + 외부 호출 하드코딩 `http://legacy-partner:8080/cleanup` | F8, agent, 외부 `lock`(§6.3) |
| `Main.main#5` | STPE 하드코딩, 표식 행에서 예외(536b) | F8, agent(`period_ms` 축소) |
| `Main.main#6`·`#7` | 같은 `Timer`의 작업 A(표식에서 예외)·B(`timer_b_log`)(536c) | F8, agent |
| `IgnoreMain.main#1` | 시작 시 `System.setProperty("tick.period.ms","3600000")`로 재정의를 덮음(음성) | 정적으로 지원 — 테스트가 "override not effective"로 실패(진단 테스트) |

DB URL은 모든 비 Boot fixture에서 재정의 가능한 출처다(`@PropertySource`·`quartz.properties`·`System.getProperty("db.url")`).

**`tests/forms-mixed/`**(boot) — §9.2.

**`tests/forms-static/` 추가**: `quartz-clustered`(`trigger_unavailable:`), `quartz-ambiguous`(같은 `SCHED_NAME` 두 스케줄러 → `quartz_sched_ambiguous:`), `quartz-dynamic-name`(스케줄러 이름이 식 → `quartz_sched_ambiguous:`), `executor-no-signal`(준비 신호 없는 F8 → `readiness_unknown:`), `executor-https-hardcoded`(`external_url_hardcoded:`), `executor-spring-runtime`(Boot 없는 Spring의 Executor → `form_unknown:`).

### 14.2 하네스·selftest

- 하네스: 신규 fixture 5종의 `--list`·진입점별 batch-map(`inspect-batch(<fixture>-list)` 등), `prepare-test-env(<fixture>)` 비 Boot `scheduled` 렌더링·샌드박스·wiremock 별칭, `check-test-code(R-F3·R-F4)` 양성·음성, forms-static 추가분, 기존 골든(REQ-594) 불변. 케이스 수는 계획에서 확정한다.
- selftest:
  - `common_lib`: `forms`(4형태·`RESIDENT_KINDS` 유도·`kinds_of`·`is_nonboot`), `quartz_props`, `config_sources`(`sysenv`·`local_override`), `readiness`(우선순위 5종·`readiness_unknown:`), `agent_plan`(계획 표·직렬화·허용 문자·모호 사이트)
  - `inspect-batch`: F3 JavaConfig·XML·`SCHED_NAME` 3규칙, F5 RAM·JDBC, F7·F8 사이트·출처·효과, 동거 무력화 표
  - `run-scheduled-job`: agent 빌드(javac, 캐시 ByteBuddy) + **실제 JVM 시나리오**(작은 Java 프로그램에 agent를 붙여 STPE `fire`·`suppress`·`period_ms`, Timer `fire`, Quartz RAM `quartz_fire`·`quartz_pause`(quartz-2.3.2 jar), 사이트 불일치 무변경, JaCoCo agent 동시 부착, 설정 오류 시 기동 실패), 비 Boot 사전 검사, 누수 검사
  - `generate-scheduled-tests`: 비 Boot `startResident`(주입 via 3종, DB 키 거부, `awaitReady`의 세 결과·스레드 덤프 호출, nudge 1행 검사, `assertFiredNear`, agent 설정 직렬화가 Python과 같은 바이트) — 가짜 docker
  - `prepare-test-env`·`plan-tests`·`dependency-map`·`scan-test-assets`·`derive-test-data`·`check-test-code`·`troubleshoot-failures`: 각 변경의 양성 selftest
- selftest 시간: 새 JVM 시나리오는 `run-scheduled-job` 스위트 시한(120초) 안에 끝나도록 javac 1회 + JVM 실행 8회 이하로 묶는다.

### 14.3 E2E (`tests/e2e/forms/run_e2e.py`)

4a 구조에 케이스를 더한다. 단언 라벨에 REQ-ID를 넣는다.

**E2E-F1 확장**: 신규 fixture 5종과 forms-static 추가분의 `--list` 판정(runtime·form·kind·lifecycle·`trigger.kind`·`SCHED_NAME`·`injection.mode`·`readiness.kind`·사유)(REQ-501·502b·503·505·511·512·514·515·520c).

**E2E-F3 (spring-quartz-plain)**: `prepare-test-env` → `run-scheduled-job --build-agent` → `examples/forms/f3` 실행.

| 단언 | REQ |
|---|---|
| `settleJob` 재정의 경로 green, 첫 효과가 `fireAt` ±30초 | 531e, 525b |
| `archiveJob` nudge green, nudge 갱신 행 = 1, `FIRED_TRIGGERS` 조회가 `SCHED_NAME` 포함 | 531a |
| `purgeJob` agent green(하드코딩 `0 0 3 * * ?`인데 W_R 안 효과), `BBTG_AGENT quartz action=fire … result=ok` | 531d |
| `report.dailyReport` A 테스트 뒤 `report_b` 행 0(독립 관측) | 531c |
| `settleJob` 실패 시나리오 green(롤백·오류 행·외부 호출 0) | 536a |
| 준비 신호가 batch-map의 `readiness.kind`대로 쓰였음(로그) | 520a·b |
| 음성 하위 실행: `readiness.timeout_s=10` + 기동을 막는 DB 자격 → "SUT startup failed"; 준비 신호를 존재하지 않는 리터럴로 바꾼 사본 → "SUT readiness timeout" + 로그에 `Full thread dump` | 520d·e |
| 동거 무력화 사후 단언(대상 외 Job 효과 0) | 542 |
| 소스 무수정·누수 0(agent cfg·overlay 포함) | 535, 595 |

**E2E-F5 (java-quartz)**: `heartbeatJob` agent green, `ledgerJob` nudge green(`via=overlay_file`, overlay 삭제 확인), 실패 시나리오 green, 샌드박스 TCP 차단 대조(4a와 같은 방식)(REQ-512·526d·531·536a·540·524a).

**E2E-F7 (springboot-executor)**: `PollService` 재정의 green + 외부 호출 `/t/<tid>/`, `AuditTimer` agent green + 독립 관측 "창 안 정확히 1회", `ReportScheduler` agent green, `TickConfig`가 `trigger_unavailable:`, R-F3 음성 사본 위반(REQ-514·533a·b·c·541a·552).

**E2E-F8 (java-executor)**: via 3종(`jvm_sysprop`·`env`·`overlay_file`) green(REQ-521·524b), agent Timer + 하드코딩 외부 URL이 WireMock 별칭으로 들어옴(REQ-541b), 536b·536c 실패 시나리오 green, `IgnoreMain` 진단 테스트가 "override not effective"로 실패(REQ-525b 음성), JaCoCo exec 생성(agent 공존, REQ-523b), 누수 0.

**E2E-F10 (forms-mixed)**: §9.2 기대 판정 + 대상 테스트 green + F7 동거 효과 0 + `cohabitants_uncontrolled` 대상은 증가분 단언(REQ-542).

**E2E-F2 변경**: `strictExport`가 overlay 폴백으로 `verified:true`, `via=overlay_file`, 테스트 green(REQ-521). 4a 단언 "strictExport → override_unverified"는 이 단언으로 바뀐다(§15).

**E2E-F11·F12 확장**: `examples/forms/{f3,f5,f7,f8}` check-test-code 통과·계획 일치, R-F3·R-F4 음성 사본, README 지원 표(F3·F5·F7·F8 지원), plugin 1.7.0, 수치, lint 0건.

**예산**: `--all` 합계 1800초(REQ-596). 상주 테스트는 효과를 보면 바로 끝나므로 케이스당 테스트 수 × (준비 + 효과)로 어림한다. 첫 green 실측이 1500초를 넘으면 4a E-0처럼 보고한다.

## 15. 요구사항 역전파

| REQ | 변경 |
|---|---|
| REQ-520 | (b) 우선순위에 "② agent 부착 시 agent 등록 마커"를 넣어 5단계로(①사용자 마커 ②agent 마커 ③리스닝 포트 ④기동 시 DB 쓰기 ⑤기동 로그 리터럴). ④의 Quartz 예를 `QRTZ_SCHEDULER_STATE`에서 "대상 `QRTZ_TRIGGERS` 행(세 값)"으로(비클러스터 JobStore는 `SCHEDULER_STATE`를 쓰지 않는다). (e)의 스레드 덤프 수단을 `docker kill --signal=QUIT`(JRE 이미지에 `jcmd` 없음) |
| REQ-521 | 폴백 규칙: 종료형은 `--probe-forms` 재프로브, 상주형은 `local_override` 정적 감지(§8.3) |
| REQ-525 | (b)의 허용 오차: 주기 재정의 = 주기의 50%, 크론 재정의 = 30초 |
| REQ-531 | (e)의 비 Boot 발화 시각 규칙(§8.4)과 놓침 진단 |
| REQ-533 | (c)를 "agent는 첫 실행만 당기고 원래 주기를 바꾸지 않는다. 생성 테스트는 증가분 ≥ N_R, 원래 주기 > W_R인 작업은 E2E 독립 관측으로 창 안 정확히 1회"로 구체화 |
| REQ-541 | (b)를 "http이고 포트가 WireMock 포트와 같으면 샌드박스 별칭 + `lock`, 아니면 `external_url_hardcoded:`. Boot 상주형의 하드코딩은 `external_url_hardcoded:`"로 |
| REQ-552 | (b) 즉시 실행 해제: agent 설정은 launcher 전용(R-F4) + 정지(R-F1) |
| REQ-514 | (c)에 "하드코딩 `SchedulingConfigurer` 등록은 `trigger_unavailable:`" 한계 |
| REQ-525d·E2E-F2 | `strictExport`가 폴백으로 verified(4a 기대 `override_unverified:` → 4b 지원) |
| 부록 A | fixture 표를 §14.1로 갱신(spring-quartz-plain 4진입점, java-executor 8진입점 등) |
| 부록 B | B-1(병행, 선언형 agent)·B-5(`--readiness-marker` + `.bbtg/forms-readiness.json`)·B-8(§9.1 표) 해결 표기 |
| REQ-570b | plugin 1.7.0, 하네스 케이스·selftest 수는 계획 확정값 |

REQ-ID는 추가·삭제·재번호하지 않는다.

## 16. 리스크

| 리스크 | 영향 | 대응 |
|---|---|---|
| JDK 클래스 retransform 실패(JDK 업데이트·모듈 제약) | agent 경로 전부 실패 | 계획 첫 task를 agent 스파이크(STPE·Timer·Quartz, JaCoCo 동시)로 두고 실패 시 범위 재판정. premain 실패는 기동 실패로 드러남(fail closed) |
| 앱이 `-g:none`으로 빌드 | 사이트 모호 | `line_required` 판정 → 모호하면 `trigger_unavailable:` |
| Quartz 버전 차이(`QuartzScheduler` 내부) | `quartz_fire` 실패 | 공개 메서드(`start`·`triggerJob`·`pauseJob`·`pauseTrigger`·`getTriggersOfJob`)만 리플렉션으로 부름. Quartz 2.3.x·2.5.x selftest |
| 정적 `SCHED_NAME` 오판 | nudge 0행 | 준비 신호 ④가 세 값 행을 기다리므로 시한 초과 + 실제 값 진단 |
| 비 Boot 크론 재정의의 발화 놓침 | 재정의 테스트 flaky | `firstFireLead`·준비 시각 검사로 진단을 분명히, best-effort 한계로 명시(2차와 같음) |
| E2E 시간 예산 초과 | REQ-596 | 케이스별 실측 기록, `observe.window_s`를 fixture에서 30초로 |
| 3a `--all` 2700초 초과 | REQ-592 | L16 축소 task를 회귀 게이트 전에 둔다(§13) |

## 17. 3-벤더 리뷰 반영 내역 (1라운드, 2026-10-22)

(리뷰 후 기록)
