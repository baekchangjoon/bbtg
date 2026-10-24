# 배치 실행 형태 확장 4b — 즉시 실행 agent + 비 Boot Quartz(F3·F5) + Timer·Executor(F7·F8) + 비 Boot 상주형 기동 판정 설계

> 작성일 2026-10-22. 요구사항명세 `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(이하 "요구사항")의 "단계"에 4b가 들어간 항목을 구현한다. 4a 브랜치 `batch-forms-expansion`(HEAD `805642d`) 위의 `batch-forms-4b` 브랜치(worktree `.claude/worktrees/batch-forms-4b`)에 쌓는다.
> 선행 설계: 4a `2026-10-20-batch-forms-4a-design.md`(이하 "4a spec", **§18 정오표 포함**), 2차 `2026-10-17-scheduled-blackbox-support-design.md`(이하 "2차 spec"), 3b `2026-10-19-dbjob-blackbox-support-design.md`. 4a spec의 구조(런타임 어댑터·형태 레지스트리·설정 출처·샌드박스·`startResident`/`awaitEffect`)는 그대로 쓰고, 이 문서는 바뀌거나 더해지는 것만 적는다.
> 리뷰: 3-벤더 1라운드 반영본(§17). agent 실현 가능성은 스파이크로 먼저 확인했다(§4.6).

## 1. 배경과 결정

### 1.1 4a 이후의 막힘

조사 결과(2026-10-22, 이 브랜치 HEAD)다.

1. **즉시 실행 수단 없음.** 2차 주입 경로(`BbtgOverrideConfig` 등 `override.jar`)는 Boot `PropertiesLauncher`의 `loader.path`와 `--spring.main.sources`로만 SUT에 들어간다(`common_lib/run_resources.py:86` 비 Boot jar 거부). 비 Boot Spring·순수 Java에는 classpath의 설정 클래스를 자동 등록하는 장치가 없다. Boot 안에서도 `Executors.newScheduledThreadPool(…)`·`new Timer()`는 Spring 빈 후처리기로 가로챌 수 없는 JDK 호출이다.
2. **Quartz 판정이 Boot 전용.** `detect_sched._quartz_kind`는 `spring.quartz.job-store-type`만 보고, `quartz.properties`·`SchedulerFactoryBean` 설정을 읽지 않는다. **`SCHED_NAME`은 어디에도 기록되지 않고**, `QuartzMeta.nudgeTrigger(db, prefix, triggerKey)`의 SQL도 `TRIGGER_GROUP`·`TRIGGER_NAME`만 조건으로 쓴다(`QuartzMeta.java:25-28`). `prepare-test-env detect_quartz`도 Boot 설정만 보고 Quartz DDL(`03-quartz-<db>.sql`)을 만든다.
3. **비 Boot 상주 서비스 없음.** `render_plain.py`는 종료형 `batch` 서비스만 만들고, `prepare-test-env`의 비 Boot `runtime` 섹션은 Spring Batch가 있을 때만 생긴다(`prepare-test-env/cli.py:1504`). `run-scheduled-job`은 `scheduled-startup.json`(Boot `Started` 로그 프로브)을 필수로 요구하고 `compose build scheduled scheduled-inject`를 무조건 부른다(`run-scheduled-job/cli.py:491`). `ScheduledLauncher.startResident`는 런타임과 무관하게 `--spring.datasource.url=`을 앱 인자로 붙이고 `fireAt`을 두지 않는다.
4. **kind·runtime 하드코딩.** 4a 최종 리뷰 §5가 짚은 위치(`run-batch-job/cli.py:50,57`, `probe_forms.py:399`, `inspect-batch/cli.py:157,163,168,212`, `detect_resident.py:528`, `plan-tests SCHEDULED_KINDS`, `forms.RESIDENT_KINDS`)가 형태 추가를 막는다.
5. **런처 진입점 결정이 F2 전용.** `Spring6Adapter.entry_main`은 `getBean(…, Job.class)`를 부르는 `main`이나 `CommandLineJobRunner`만 돌려주고, `PlainJava17Adapter`는 `entry_main`이 없다(항상 `None`).

### 1.2 사용자 결정 (2026-10-22)

| 결정 | 선택 | 의미 |
|---|---|---|
| B-1 즉시 실행 수단 | **병행** | bbtg Java agent(`bbtg-agent`)는 ① 하드코딩 주기의 Timer·Executor(F7·F8) 즉시 실행 ② 하드코딩 크론·간격의 Quartz RAM(F3·F5) 즉시 실행 ③ Spring 오버라이드로 무력화할 수 없는 동거 작업의 무력화에만 쓴다. 설정값 주기·크론은 재정의, Quartz JDBC는 DB nudge(agent 없음), Boot 2차 경로(F4·F6b·F6c)는 그대로다. agent를 쓰는 진입점은 batch-map에 `injection.mode = "agent"`(그레이박스)로 표시한다. |
| 진행 | 위임 | 나머지 결정은 컨트롤러 권장안으로 내리고 ledger에 `Ruling:`으로 남긴다. E2E까지 완료 후 보고. PR·머지·push는 사용자에게 묻는다. |

### 1.3 컨트롤러 결정 (요구사항 부록 B 중 4b 해당분)

| 부록 B | 결정 | 근거 |
|---|---|---|
| B-1 즉시 실행 | §4 agent. 명령 채널 없이 **기동 시 선언형 설정**(테스트별 properties 파일)으로 동작한다. 등록 호출을 호출 위치(`클래스#메서드:줄`)로 식별해 첫 실행 지연을 0으로 바꾸거나(fire), 먼 미래로 미루거나(suppress), Quartz 스케줄러가 대상 Job을 갖고 시작된 순간 `triggerJob`을 부른다 | 명령 채널(파일 폴링·포트)은 샌드박스·동기화 문제가 생긴다. 등록 시점 재작성은 SUT 스레드 안에서 결정적으로 일어난다. |
| B-4 스킬·접미사 | 4a와 같다. 새 스킬·새 접미사 없음. F3·F5·F7·F8은 `generate-scheduled-tests`/`run-scheduled-job`, 테스트 클래스 `*ScheduledBlackBoxTest`. agent 빌드는 `run-scheduled-job --build-agent` 모드 | 스킬 수 29 유지(REQ-570b). |
| B-5 준비 신호 설정 | `inspect-batch --readiness-marker <selector>=<리터럴>`·`--readiness-timeout <selector>=<초>`·`--fire-lead <selector>=<초>`가 `.bbtg/forms-readiness.json`에 저장하고, 이후 모든 inspect가 이 파일을 읽어 batch-map `readiness`에 반영한다(§7.1). 고정 유예는 없다 | batch-map은 inspect가 다시 쓰므로 직접 편집은 사라진다. 사용자 설정을 별도 파일로 두면 재탐지에도 남는다. |
| B-8 동거 무력화 능력표 | §9 표 | agent가 JDK 스케줄러·Quartz 스케줄러를 모든 런타임에서 다룬다. 무력화 불가는 스케줄러 없는 루프·스레드뿐이다. |
| (신규) agent 격리 | agent의 ByteBuddy는 **격리 클래스로더**에 싣는다. JDK 클래스에 인라인되는 advice는 부트스트랩에 붙인 작은 `Hook` 클래스만 부른다(§4.2) | 앱(Hibernate 등)이 다른 버전의 ByteBuddy를 쓰면 시스템 classpath의 agent 사본과 충돌한다. shade 재배치 없이 javac + jar로 빌드할 수 있다. |
| (신규) 비 Boot 상주 서비스 | `render_plain`이 `scheduled` 서비스를 비 Boot 엔트리포인트로 렌더링하고 샌드박스에만 붙인다(§6.2) | 비 Boot 앱에는 Boot `scheduled` 서비스가 없으므로 이름을 그대로 써도 기존 라우팅·`ScheduledLauncher`가 성립한다. |
| (유지) 비 Boot 방언 | 4a E-7 그대로 MySQL/MariaDB만. PostgreSQL 등은 `dialect_unsupported:` | REQ-540(b)의 `lock` 격리는 Boot 상주형(2차)에만 적용되고, 비 Boot는 4a에서 이미 방언 범위로 막았다(4a E-7·E-8). 4b는 이 범위를 넓히지 않는다(§17 G-I3 판정). |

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
- 람다·익명 클래스 본문 **안에서** 하는 등록(등록 프레임이 `lambda$…`): `trigger_unavailable:`.
- 비 Boot `@Scheduled`(4a처럼 `form_unknown:`), Quartz 클러스터 모드(`isClustered=true`), 기본이 아닌 Quartz 테이블 접두(`tablePrefix ≠ QRTZ_`) → `trigger_unavailable:`.
- Quartz `SimpleTrigger`의 반복 간격 축소(첫 실행만 당긴다).
- 비 Boot PostgreSQL 등(§1.3 유지 결정), Gradle·멀티 모듈·Java 11/Spring 5(REQ-585~589, Could).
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
  ├─ detect_quartz_plain.py (F3·F5)  ← quartz_props.py                     (§5.1·5.2)
  ├─ detect_executor.py (F7·F8)                                             (§5.3)
  ├─ runtime_adapters.<rt>.resident_main(entry) → launch.runtime_main       (§5.5)
  ├─ readiness.select(entry, project) → readiness                           (§7.1)
  ├─ agent_plan.plan(entry, cohabitants) → injection.mode, agent           (§4.4)
  └─ forms.annotate (F3·F5·F7·F8 등록)                                      (§5.4)
prepare-test-env → render_plain.render_scheduled_service (비 Boot scheduled, 샌드박스), Quartz DDL  (§6)
run-scheduled-job --build-agent → docker/bbtg-agent/{bbtg-agent.jar, bbtg-agent-boot.jar, bbtg-agent-impl.jar, lib/}  (§4.5)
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
| `skills/common_lib/quartz_props.py` | 신설 | `quartz.properties`·`SchedulerFactoryBean` 설정 병합 → job store 종류·`SCHED_NAME`·DataSource 키·`tablePrefix`(§5.1·5.2) |
| `skills/common_lib/readiness.py` | 신설 | 준비 신호 선택·`.bbtg/forms-readiness.json`(§7.1) |
| `skills/inspect-batch/detect_quartz_plain.py` | 신설 | F3·F5 탐지(§5.1·5.2) |
| `skills/inspect-batch/detect_executor.py` | 신설 | F7·F8 탐지(§5.3) |
| `skills/common_lib/forms.py` | 변경 | F3·F5·F7·F8 등록, `RESIDENT_KINDS`를 `FORMS`에서 유도, `is_nonboot(entry)`·`kinds_of(family)`·`nonboot_signals_present` 도우미(§5.4·§13) |
| `skills/common_lib/config_sources.py` | 변경 | `sysenv` 출처, Java 대입식 역추적(§5.3), `local_override` 감지(§8.3), 역할 `schedule`·`cohabitant_schedule`(§8.1) |
| `skills/common_lib/runtime_adapters/base.py`(`NonBootAdapter`·계약), `boot.py`, `spring.py`, `plain.py` | 변경 | `startup_signal` → `readiness_kinds()`(boot·비 Boot 모두), `resident_main(project, entry)`(spring·plain, §5.5) |
| `skills/common_lib/run_resources.py` | 변경 없음(참조) | 2차 override jar 빌드는 그대로 |
| `skills/common_lib/entry_point.py` | 변경 | kind `executor_task`, 비 Boot `quartz_job`, 저장된 `file_stem`·`pascal_name` 우선(§5.4) |
| `skills/inspect-batch/cli.py`, `render.py` | 변경 | 새 탐지기 배선(런타임 분기는 FORMS 레지스트리로), `--readiness-*`·`--fire-lead`, `--executor`·`--site` 선택자 |
| `skills/prepare-test-env/cli.py`, `render_plain.py` | 변경 | 비 Boot runtime 게이트 일반화, `scheduled` 비 Boot 렌더링, 비 Boot Quartz JDBC DDL, wiremock 별칭(§6) |
| `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`, `QuartzMeta.java` | 변경 | 비 Boot 주입·agent·준비 대기·`fireAt`·nudge·`assertFiredWithin`(§7·§8) |
| `skills/generate-scheduled-tests/SKILL.md` | 변경 | `<!-- forms:begin -->` 절에 F3·F5·F7·F8 패턴 |
| `skills/run-scheduled-job/cli.py` | 변경 | `--build-agent`, 비 Boot 사전 검사, `scheduled-inject` 조건부 빌드, agent·cfg·overlay 마운트 sys prop, 누수 검사(§10) |
| `skills/run-batch-job/probe_forms.py`, `cli.py` | 변경 | `jvm_sysprop → overlay_file` 폴백(§8.3), 정리 레지스트리 읽기·YAML 원문 검사(§13) |
| `skills/plan-tests`, `dependency-map`, `scan-test-assets`, `derive-test-data` | 변경 | `executor_task`, 비 Boot `quartz_job` 케이스·선택자(§11.1) |
| `skills/check-test-code/cli.py` | 변경 | R-F3(Boot 상주형 외부 URL 재정의·`lock` 키)·R-F4(agent 설정 직접 작성 금지)(§11.2) |
| `skills/troubleshoot-failures/cli.py` | 변경 | 4b 실패 분류(§11.3) |
| `skills/common_lib/selftest.py` | 변경 | `startup_signal` 사용처(1406행)를 `readiness_kinds`로 |
| `tests/spring-quartz-plain/`, `tests/java-quartz/`, `tests/springboot-executor/`, `tests/java-executor/`, `tests/forms-mixed/` | 신설 | fixture(§14.1) |
| `tests/forms-static/` | 변경 | 4b 정적 음성 앱 추가(§14.1) |
| `tests/e2e/forms/run_e2e.py`, `tests/e2e/listener/run_e2e.py` | 변경 | E2E-F3·F5·F7·F8·F10, F1·F2·F11·F12 확장(§14.3), L16 축소(§13) |
| `examples/forms/{f3,f5,f7,f8}/` | 신설 | 고정 산출물(REQ-571) |
| `docs/batch-forms.md`(§2 어댑터 표의 `startup_signal` 행 포함), README KO/EN, `commands/*.md` | 변경 | 4b 형태·agent·준비 신호 |

## 4. 즉시 실행 agent (`bbtg-agent`)

### 4.1 기능 범위

| 동작 | 대상 API | 효과 |
|---|---|---|
| `fire` | `ScheduledThreadPoolExecutor.schedule`·`scheduleAtFixedRate`·`scheduleWithFixedDelay`, `java.util.Timer.sched`(모든 `schedule*`가 거치는 private 메서드) | 등록 호출 위치가 사이트와 같으면 첫 실행 지연을 0(Timer는 `time = now`)으로 바꾼다. 반복 주기는 그대로 둔다. 사이트에 `period_ms`가 있으면 STPE는 `period = period_ms`, `unit = MILLISECONDS`로 바꾸고(지연은 0), Timer는 `period`를 `period_ms`로 바꾸되 **부호를 보존**한다(음수 = fixed-delay, 양수 = fixed-rate) |
| `suppress` | 위와 같음 | 첫 실행 시각을 먼 미래로 미룬다: STPE `delay = 36500`, `unit = DAYS`; Timer `time = now + 36500일(ms)`. 반환 Future는 원래와 같은 타입이다 |
| `quartz_fire` | `org.quartz.core.QuartzScheduler` | ① `start()` **진입**: 대상 Job이 이미 등록돼 있으면 그 Job의 원래 트리거를 `pauseTrigger`한다 ② `start()` **종료**와 `scheduleJob`·`addJob` **종료**: 스케줄러가 시작됐고 대상 Job이 있고 아직 발화하지 않았으면, 원래 트리거를 `pauseTrigger`한 뒤 `triggerJob`을 한 번 부른다(등록·시작 순서와 무관). 스케줄러 이름(`getSchedulerName()`)이 설정의 `SCHED_NAME`과 같을 때만 동작한다 |
| `quartz_pause` | `QuartzScheduler.start()` 진입, `scheduleJob`·`addJob` 종료 | 동거 Job을 `pauseJob`한다(이름이 같은 스케줄러에서만). start 진입 시점은 스케줄러 스레드가 돌기 전이라 경쟁이 없다. start 뒤 등록된 동거 Job은 등록 직후 pause되며, 그 사이 발화는 원래 크론이 그 순간 due일 때뿐이다(정적 가드 §9.1) |

`Executors.newScheduledThreadPool`·`newSingleThreadScheduledExecutor`(래퍼 `DelegatedScheduledExecutorService`는 내부 STPE로 위임), Spring `ThreadPoolTaskScheduler`(내부 STPE)가 모두 STPE를 거치므로 위 두 클래스로 F7·F8 지원 API(요구사항 부록 C)를 덮는다.

### 4.2 구조와 격리

- **jar**(`docker/bbtg-agent/`): `bbtg-agent.jar`(`Premain-Class: io.bbtg.agent.Premain`, `Can-Retransform-Classes: true`, `Can-Redefine-Classes: true`, 의존성 없음), `bbtg-agent-boot.jar`(부트스트랩용 `io.bbtg.agent.boot.Hook` 하나), `bbtg-agent-impl.jar` + `lib/byte-buddy-<v>.jar`(격리 로더 내용).
- `Premain`은 `Instrumentation.appendToBootstrapClassLoaderSearch(bbtg-agent-boot.jar)` 뒤, 부모가 플랫폼 로더인 `URLClassLoader([impl, byte-buddy])`를 만들어 `io.bbtg.agent.impl.Installer`를 리플렉션으로 부른다. 앱 classpath의 ByteBuddy와 섞이지 않는다.
- `Installer`는 ByteBuddy `AgentBuilder`(`RedefinitionStrategy.RETRANSFORMATION`, `disableClassFormatChanges`, `ignore(none())`)로 STPE·Timer에 `Advice`를 인라인하고, **`assureReadEdgeTo(instrumentation, Hook.class)`로 java.base → Hook 모듈 읽기 간선을 보장한다**. advice 코드는 `Hook`의 정적 메서드만 부르고 `Hook`은 설치된 처리기(`java.util.function` 인터페이스)에 위임한다. Quartz 클래스는 앱 로더가 나중에 읽으므로 로드 시 변환이며, `QuartzScheduler`의 공개 메서드(`start`·`getSchedulerName`·`checkExists`·`triggerJob`·`pauseJob`·`pauseTrigger`·`getTriggersOfJob`)를 리플렉션으로 부른다(Quartz 타입에 컴파일 의존하지 않음).
- **스레드 안전**: 설정은 premain에서 읽은 불변 객체이고, 실행 상태(사이트별 적용 횟수 `AtomicInteger`, Quartz 대상별 발화 여부 `AtomicBoolean`, 스케줄러별 처리 표시)는 `ConcurrentHashMap`이다. `fire`·`suppress`는 일치하는 **모든 등록**에 적용되고(같은 메서드가 여러 번 불리면 매번), `applied` 신호는 사이트별 첫 일치에서 한 번 + 이후 `count=<k>`로 찍는다. `quartz_fire`는 (스케줄러 이름, JobKey)마다 정확히 한 번이다.
- **JaCoCo 공존**: `JAVA_TOOL_OPTIONS = <JaCoCo -javaagent> -javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties [-D…]`. 두 premain이 순서대로 돈다. JaCoCo는 `includes=<앱 기본 패키지>.*`이고 부트스트랩 클래스를 계측하지 않으므로 대상이 겹치지 않는다(§4.6 스파이크에서 확인).
- **CDS 경고**: 부트스트랩 경로를 덧붙이면 JVM이 `Sharing is only supported for boot loader classes because bootstrap classpath has been appended` 경고 한 줄을 찍는다. 무해하며, 로그 기반 판정(준비 리터럴·실패 분류)은 이 줄을 무시한다.
- **실패 정책(fail closed)**: 설정 파일을 읽지 못하거나 변환 설치가 실패하면 agent는 `BBTG_AGENT error=<사유>`를 stderr에 찍고 premain에서 예외를 던져 JVM 기동을 실패시킨다. 비 Boot는 `awaitReady`가 "SUT startup failed (exit 1)"로, Boot F7은 2차 기동 경로가 "SUT exited before effect"로 실패한다(§11.3).
  설치 뒤의 실패(Quartz 클래스 로드 시 변환 실패 `BBTG_AGENT error=transform …`, 사이트 처리기 예외 `BBTG_AGENT error=site matcher …`, Quartz `fire`·`pause` 리플렉션 실패 `BBTG_AGENT quartz … result=error:…`)는 JVM을 멈추지 못하고 신호만 남는다. 그래서 런처가 이 줄을 보고 실패시킨다(최종 리뷰 #1): `ScheduledLauncher`는 비 Boot 준비 직후, Boot F7은 `Started` 검출 시점, 그리고 실행 끝(`close()`, 정지 전)에 로그 전체에서 이 줄을 찾으면 정지 후 `AssertionError("agent neutralization failed: <그 줄>")`, `InvokeLauncher`는 주입 실행이 끝난 뒤 stdout·stderr에서 찾는다. 대상 발화 신호가 없는 suppress·pause 전용 역할(F3·F5 `quartz_pause`, F7·F8 `suppress`, F6c 주입 경로)도 같다 — 무력화가 실패하면 동거 작업이 원래 일정으로 돌기 때문이다.

### 4.3 설정 파일과 신호

테스트별 `docker/bbtg-agent-cfg/<tid>.properties`(launcher가 쓰고 `close()`에서 지운다). jar 디렉터리 `docker/bbtg-agent/`와 분리하므로 `--build-agent`의 원자 교체가 실행 중인 테스트의 설정을 건드리지 않는다. launcher는 이 파일 하나만 `-v <abs>/bbtg-agent-cfg/<tid>.properties:/bbtg-agent-cfg.properties:ro`로 붙인다.

**주입 경로(`InvokeLauncher`, 원장 2026-10-23)**: Boot `@Scheduled`(F6c) 대상에 agent로만 무력화되는 F7 동거가 있으면 그 진입점은 `injection.mode = "agent"`이고(§4.4), 2차 주입 실행(`scheduled-inject`)에도 agent를 붙인다. `InvokeLauncher.launch(tid, target, …)`는 `test.scheduled.batch-map-dir`에서 `kind = scheduled_method`·`name = target` 진입점을 찾아 `ScheduledLauncher`와 같은 코드(설정 직렬화·마운트·`-javaagent`)로 붙인다. argv 순서는 Boot F7과 같다(`-e JAVA_TOOL_OPTIONS=<JaCoCo> <agent>` → 마운트 → 서비스). 설정 파일은 성공·실패·타임아웃 모든 경로에서 지운다. fail closed(docker 실행 전 `IllegalStateException`): 같은 대상 진입점이 둘 이상, 프로퍼티로 지정한 batch-map 디렉터리가 없음, `index.json`이 아닌 batch-map 파일을 파싱할 수 없음, `ScheduledLauncher` 지원 클래스가 없음(3b처럼 `InvokeLauncher`만 복사한 프로젝트). 프로퍼티를 지정하지 않았고 기본 디렉터리도 없으면 batch-map 미구성으로 보고 agent 없이 2차 argv 그대로 실행한다. `injection.mode`가 `agent`가 아니면 argv는 2차와 바이트 단위로 같다.

```properties
version=1
site.1.id=executor:PollService#start:42
site.1.class=com.example.exec.PollService
site.1.method=start
site.1.line=42
site.1.action=fire
site.1.period_ms=
site.2.id=timer:AuditTimer#init:30
site.2.class=com.example.exec.AuditTimer
site.2.method=init
site.2.line=30
site.2.action=suppress
quartz.sched=reportScheduler
quartz.fire=reports.dailyReport
quartz.pause=reports.cleanup,reports.audit
```

- **사이트 줄**: 정적 탐지기(§5.3)와 agent가 같은 정의를 쓴다. `line` = **등록 메서드 이름 토큰(`.schedule…`·`.sched…`의 메서드명)이 있는 소스 줄**이다. javac의 LineNumberTable은 invoke 명령에 이 줄을 매긴다(여러 줄 체인 호출 포함 — selftest가 고정).
- **사이트 일치**: 등록 호출 순간의 스택(`StackWalker`)에 `class`·`method`·`line`이 같은 프레임이 있으면 일치한다. `TaskScheduler.schedule`처럼 프레임워크를 거치는 등록도 스택에 앱 프레임이 있으므로 첫 등록이 일치하고, 이후 재예약(스케줄러 스레드, 앱 프레임 없음)은 일치하지 않는다 — 첫 실행만 당겨진다. 줄 정보가 없는 클래스(`-g:none`)는 정적 단계가 막는다(§4.4).
- **신호(stderr, 한 줄)**: `BBTG_AGENT ready version=1 sites=<n>`(설치 완료), `BBTG_AGENT applied site=<id> action=<fire|suppress>`(사이트별 첫 일치, 이후 `count=<k>`), `BBTG_AGENT quartz sched=<이름> action=<fire|pause> keys=<…> result=<ok|error:…>`, `BBTG_AGENT error=<사유>`.
- **대기 시한**: 비 Boot는 `readiness.timeout_s`(§7.1) 안에 대상 사이트의 `applied`(Quartz는 `action=fire … result=ok`)가 없으면 "agent target not registered within <t>s"로 실패한다. Boot F7은 2차 `Started` 검출 시점 + 10초가 시한이다.
- 설정 값은 키 `[A-Za-z0-9._]+`, 값 `[A-Za-z0-9._$#:,-]*`만 허용한다. Python `agent_plan.serialize`와 Java `ScheduledLauncher`가 같은 검사를 하고(밖이면 `IllegalArgumentException`), 정적 단계가 먼저 막는다(§4.4).
- **사이트 중복**: agent는 사이트를 (class, method, line) 프레임으로만 가린다. 같은 프레임의 사이트가 둘이면 `AgentConfig.parse`가 `IllegalArgumentException`("duplicate site …")으로 premain에서 fail closed 한다(뒤 사이트를 조용히 버리지 않는다). 정적 단계는 한 소스 줄에 등록 호출이 둘 이상인 사이트를 모두 `trigger_unavailable:`("multiple registrations on one source line")로, agent 계획 안 같은 프레임 사이트를 `trigger_unavailable:`("agent config duplicate site")로 먼저 막는다(최종 리뷰 #6).

### 4.4 agent 계획 (`common_lib/agent_plan.py`)

inspect-batch가 진입점마다 `injection`을 정한다.

| 조건 | `injection.mode` | 근거 |
|---|---|---|
| Boot F4·F6b·F6c(기존) | 기존 값 그대로(`supported`·`loader_path` 등, `mode` 키 없음) | REQ-594 |
| Boot F6c인데 agent로만 무력화되는 F7 동거가 있음(F7 사이트가 있는 앱만) | `agent`(2차 키는 그대로) | `suppress` — 주입 경로 `InvokeLauncher`가 붙인다(§4.3, 원장 2026-10-23) |
| 대상이 하드코딩 지연·주기·크론의 Executor·Timer·`TaskScheduler`, 또는 하드코딩 크론·`SimpleTrigger` 시작 시각의 Quartz RAM | `agent` | §4.1 `fire`/`quartz_fire` |
| 대상 트리거는 재정의·nudge로 되지만 agent로만 무력화되는 동거 작업이 있음(§9.1) | `agent` | `suppress`/`quartz_pause` |
| 그 밖 | `none` | 재정의·nudge만 |

batch-map `agent`(mode가 `agent`일 때만):

```json
{"sites": [{"id": "executor:PollService#start:42", "class": "com.example.exec.PollService",
            "method": "start", "line": 42, "action": "fire", "role": "target"},
           {"id": "timer:AuditTimer#init:30", "...": "...", "action": "suppress", "role": "cohabitant", "of": "AuditTimer.init#1"}],
 "quartz": {"sched": "reportScheduler", "fire": ["reports.dailyReport"], "pause": ["reports.cleanup"]}}
```

- `agent_plan.serialize(agent, period_ms=None)`가 §4.3 properties를 만들고, Java `ScheduledLauncher`도 batch-map의 `agent`를 같은 규칙으로 직렬화한다(두 구현이 같은 바이트를 내는지 selftest가 비교).
- 정적 미지원(모두 `trigger_unavailable:`): 사이트 클래스가 줄 정보 없이 빌드됨(Maven `-g:none`·`<debug>false</debug>` 설정 감지), JobKey·클래스명이 §4.3 허용 문자 밖("agent config charset"), 등록이 람다·익명 클래스 본문 안, 같은 (class, method, line) 사이트 둘("agent config duplicate site").
- 줄 정보·람다 한계는 사이트(Executor·Timer 등록) 기반이라 F7·F8 대상과, 어느 형태든 agent로 무력화하는 Executor·Timer 동거에만 해당한다. F3·F5의 Quartz 대상은 JobKey로 `fire`·`pause`하므로 해당하지 않는다(README 형태 표에서 이 한계를 F7·F8 행에만 적는 이유, Task 21 리뷰 Minor #2).

### 4.5 빌드 (`run-scheduled-job --build-agent`)

- 소스: `skills/run-scheduled-job/agent/src/`(Java 17). ByteBuddy 버전은 상수 `AGENT_BYTE_BUDDY = "1.14.19"`(Java 17~23 클래스 파일 지원, `~/.m2` 캐시 확인 2026-10-22). jar 위치는 `~/.m2/repository/net/bytebuddy/byte-buddy/<v>/`에서 찾고, 없으면 `mvn -q dependency:copy -Dartifact=net.bytebuddy:byte-buddy:<v> -DoutputDirectory=<tmp>`(네트워크 필요)로 받는다. 둘 다 실패하면 exit 3.
- `javac --release 17`로 boot·main·impl을 따로 컴파일하고 jar 3개를 만든다(매니페스트는 `agent_build.py`가 쓴다). 출력은 `<compose dir>/bbtg-agent/`이며 원자적으로 교체한다. 소스·ByteBuddy jar의 내용 다이제스트를 `bbtg-agent/build.json`에 남기고, 같으면 다시 빌드하지 않는다.
- `run-scheduled-job` 테스트 실행은 `injection.mode == "agent"`인 batch-map이 있는데 `bbtg-agent/build.json`이 없거나 소스 다이제스트가 다르면 사전 검사 exit 3("run --build-agent")이다.

### 4.6 스파이크 결과 (2026-10-22, 버리는 코드)

JDK 17(Corretto 17.0.18) + ByteBuddy 1.14.19 + JaCoCo 0.8.15 동시 부착으로 확인했다: ① STPE `scheduleAtFixedRate(…, 60, 600, SECONDS)` 대상 사이트(7행)만 62ms에 실행되고 같은 메서드의 다른 등록(8행)은 원래 60초 지연 유지 ② `Timer.schedule(t, 60000, 600000)`(10행) 즉시 실행 ③ `QuartzScheduler.start()` 종료 advice에서 하드코딩 크론 `0 0 3 * * ?` Job에 `triggerJob` → 즉시 실행 ④ 부트스트랩 `Hook` 호출 정상(`assureReadEdgeTo` 없이도 동작했으나 명시한다) ⑤ CDS 경고 한 줄. 코드는 scratchpad에만 있고 저장소에 넣지 않았다.

## 5. 탐지

### 5.1 F3 — 비 Boot Spring Quartz (`detect_quartz_plain.py`, runtime `spring`)

- **JavaConfig**: `@Bean` 메서드 중 반환형 또는 생성식이 `SchedulerFactoryBean`·`JobDetailFactoryBean`·`CronTriggerFactoryBean`·`SimpleTriggerFactoryBean`인 것(신호 리터럴은 `forms.FORMS["F3"].signals`).
  - `JobDetailFactoryBean`: `setJobClass(X.class)`, `setName`(없으면 빈 이름), `setGroup`(없으면 `DEFAULT`), `setDurability`.
  - `CronTriggerFactoryBean`: `setJobDetail(<빈 참조>)`, `setCronExpression(<리터럴|@Value 필드|파라미터>)`, `setName`·`setGroup`(기본: 빈 이름·`DEFAULT`). `SimpleTriggerFactoryBean`: `setStartDelay`·`setRepeatInterval`·`setRepeatCount`.
  - `SchedulerFactoryBean`: `setJobDetails(…)`·`setTriggers(…)`의 빈 참조, `setConfigLocation(new ClassPathResource("…"))`, `setQuartzProperties(…)`(`Properties` 리터럴 `setProperty` 또는 `PropertiesFactoryBean`의 classpath 파일), `setDataSource(…)`, `setSchedulerName(…)`, `setOverwriteExistingJobs`.
- **XML**: `<bean class="org.springframework.scheduling.quartz.…FactoryBean">`의 `<property name=… value|ref>`로 같은 항목(`configLocation` 포함)을 읽는다. `${…}`는 4a `config_sources`로 해석한다. `configLocation`이 `file:`이면 `config_source_dynamic:`.
- **설정 병합(`quartz_props.merge_spring`)**: Spring 구현 순서대로 `configLocation` 파일 < `quartzProperties` < `setSchedulerName`. `setDataSource`는 `org.quartz.jobStore.class`가 **없을 때만**(`putIfAbsent`) Spring `LocalDataSourceJobStore`를 넣는다 — 설정 파일에 `JobStoreTX`를 명시하면 그것이 이기고 `org.quartz.jobStore.dataSource` 이름이 없으면 기동이 실패한다(Task 3 리뷰 실측, Spring 6.1.14). 판정은 `setDataSource`가 있으면 JDBC다.
- **job store**: 병합 결과가 `setDataSource` 있음 또는 `org.quartz.jobStore.class`가 `jdbcjobstore` 계열이면 `trigger.kind = "quartz.jdbc"`, 아니면 `"quartz.ram"`(REQ-511c). `org.quartz.jobStore.tablePrefix`가 `QRTZ_`가 아니면 `trigger_unavailable:`("non-default Quartz table prefix").
- **`SCHED_NAME`**(REQ-511d): Spring `SchedulerFactoryBean`의 규칙 — `setSchedulerName` 값 → 병합 설정의 `org.quartz.scheduler.instanceName` → **빈 이름**(`@Bean` 메서드명, `@Bean(name=…)`, XML `id`). 값이 리터럴이 아니면 설정 키를 해석하고, 해석할 수 없으면 `quartz_sched_ambiguous:`("scheduler name not static: …"). 이때 진입점 식별용 `name`·`file_stem`에는 그 `SchedulerFactoryBean`의 빈 이름을 대신 쓴다(미지원 진입점도 목록에서 구별되게 하려는 것이며 `quartz.sched_name`은 `null`). 실행 시 준비 신호 ④(§7.1)가 세 값의 `QRTZ_TRIGGERS` 행을 기다리므로 정적 값이 틀리면 준비 시한 초과 + 실제 값 진단으로 드러난다.
- `isClustered=true` → `trigger_unavailable:`("clustered Quartz not supported").
- **DataSource 컴포넌트**(격리): JobStore DataSource(`setDataSource` 빈 또는 `org.quartz.dataSource.<ds>.*`)와 업무 코드가 쓰는 DataSource를 `isolation.components = {scheduler: {url_key, user_key, password_key, via}, business: {…}}`로 기록한다. **모든 쓰기 컴포넌트를 같은 테스트 스키마로 재정의할 수 있을 때만** `db_per_test`이고, 하나라도 재정의할 수 없으면 `jdbc_url_hardcoded:`(하드코딩) 또는 `config_source_dynamic:`(동적)이다. 같은 빈을 쓰면 컴포넌트는 하나다.
- **진입점**: 스케줄러마다, 그 스케줄러의 Job마다 하나. `kind=quartz_job`, `name = <SCHED_NAME>/<group>.<name>`, `quartz.sched_name`, `file_stem = quartz_file_stem(group, name) + "-" + kebab(SCHED_NAME)`, `pascal_name`도 스케줄러 이름을 포함한다(같은 JobKey를 가진 두 스케줄러의 산출물이 겹치지 않음). 선택자는 `--quartz "<SCHED_NAME>/<group>.<name>"`.
- 효과: Job 클래스 `execute`/`executeInternal` 본문(같은 클래스 호출 3단계 + 정적 헬퍼 클래스 호출까지 — Task 8 구현 판정: 1단계로는 F5 `LedgerJob`의 대상이 오류 기록 테이블로 잘못 잡힌다)의 쓰기 테이블·외부 URL을 4a `detect_resident._effects`·`_url_props`로 얻어 `effects`·`observe.target`에 둔다(F6a와 같은 대상 선택 규칙, 4a spec §6.3).

### 5.2 F5 — 순수 Java Quartz (`detect_quartz_plain.py`, runtime `plain`)

- **설정 파일 결정**:
  - `new StdSchedulerFactory()`: classpath `quartz.properties`가 있으면 그 파일, **없으면 Quartz 번들 기본 파일**(RAM, `instanceName = DefaultQuartzScheduler`).
  - `new StdSchedulerFactory("<file>")`: 그 classpath 파일. `new StdSchedulerFactory(<Properties>)`: `Properties.load(getResourceAsStream("<file>"))`면 그 파일, 아니면 `config_source_dynamic:`.
  - 소스에 시스템 프로퍼티 `org.quartz.properties` 설정·cwd 파일 참조가 보이면 `config_source_dynamic:`.
- `.getScheduler()`·`.scheduleJob(job, trigger)`·`.start()` 호출로 스케줄러 사용을 확인한다(순서는 상관없다 — agent가 순서와 무관하게 처리, §4.1).
- Job·Trigger: 2차 `detect_sched._quartz_jobs`의 `JobBuilder.newJob`·`withIdentity`·`cronSchedule`·`SimpleScheduleBuilder` 해석을 재사용한다(Boot 전제 없음). 크론 인자가 `props.getProperty("k")`면 `config_sources`의 `classpath_file` 출처다.
- **`quartz.properties`**(REQ-504d2, 512b): `quartz_props.read(file)`이 `org.quartz.jobStore.class`(`RAMJobStore` → ram, `jdbcjobstore.JobStoreTX`/`JobStoreCMT` → jdbc), `org.quartz.scheduler.instanceName`(파일에 키가 없으면 코드 기본값 `QuartzScheduler`) → `SCHED_NAME`, `org.quartz.jobStore.dataSource` → `org.quartz.dataSource.<ds>.{URL,user,password}` → DB 출처, `tablePrefix`를 돌려준다. 이 파일의 키는 출처 `{"kind":"classpath_file","file":…}`, `via = overlay_file`이다(Quartz의 시스템 프로퍼티 덮어쓰기는 생성자 형태에 따라 달라 쓰지 않는다).
- DataSource 컴포넌트·진입점 식별·`tablePrefix`·클러스터는 §5.1과 같은 규칙이다.

### 5.3 F7·F8 — Timer·Executor (`detect_executor.py`)

- **등록 호출(사이트)**: 메서드 본문에서 다음 호출을 찾는다.
  - 수신자가 `ScheduledExecutorService`/`ScheduledThreadPoolExecutor` 타입(필드·지역 변수 선언, 또는 `Executors.newScheduledThreadPool`·`newSingleThreadScheduledExecutor`로 초기화)인 `schedule(r, d, u)`·`scheduleAtFixedRate(r, i, p, u)`·`scheduleWithFixedDelay(r, i, p, u)`.
  - 수신자가 `java.util.Timer`인 `schedule(t, d[, p])`·`schedule(t, Date[, p])`·`scheduleAtFixedRate(…)`.
  - (F7만) 주입된 `TaskScheduler`/`ThreadPoolTaskScheduler` 필드의 `schedule(r, Trigger)`(`new CronTrigger(<expr>)`·`new PeriodicTrigger(…)`), `scheduleAtFixedRate(r, Duration)`·`scheduleWithFixedDelay(r, Duration)`.
  - (F7만) `SchedulingConfigurer.configureTasks`의 `registrar.addCronTask`·`addFixedRateTask`·`addFixedDelayTask`·`addTriggerTask` — 트리거가 설정값일 때만 지원(§1.5).
- **사이트 줄**: §4.3 정의(등록 메서드 이름 토큰의 줄).
- **등록 위치 조건**: F7은 Spring 빈의 `@PostConstruct`·생성자·`ApplicationRunner`/`CommandLineRunner`·Ready 리스너·`@Bean` 메서드, F8은 `main` 또는 `main`이 직접 부르는 메서드(1단계). 그 밖의 위치(요청 처리 중 등록 등)는 진입점을 만들지 않는다. 람다·익명 클래스 본문 안 등록은 `trigger_unavailable:`. 생성자 안 등록 사이트의 `method`는 `<init>`이며 agent 설정 허용 문자(§4.3) 밖이라, agent가 필요한 생성자 사이트(하드코딩 대상·agent 무력화 동거)는 `trigger_unavailable:`("agent config charset")로 미지원이다(Task 9 구현 판정 — 재정의 경로의 생성자 사이트는 영향 없음).
- **진입점 식별**: 사이트마다 하나. `kind = "executor_task"`, `site.ordinal = k`(그 메서드 안 등록 호출의 1부터 시작하는 순번). 정본 식별자와 파생 이름:
  - `name = <RegistrarFQN>#<method>@<k>`(선택자: `--executor "<RegistrarFQN>#<method>@<k>"`)
  - `file_stem = scheduled_file_stem(class, method) + "-" + k`(그 메서드에 사이트가 하나면 접미사 없음)
  - `pascal_name = <Class><Method>` + (사이트가 둘 이상이면 `<k>`) → 테스트 클래스 `<pascal_name>ScheduledBlackBoxTest`
  - 하류 스킬은 이 셋을 batch-map에서 그대로 읽고 다시 만들지 않는다(§11.1).
- `task = {api, site: {class, method, line, ordinal}, runnable: {class, method}|null, initial_delay, period|cron, unit}`. `initial_delay`·`period`는 `{"literal_ms": n}` 또는 `{"source": {...}, "key": k, "default_ms": n|null}`. `TimeUnit` 리터럴로 ms 환산한다(알 수 없으면 `trigger_unavailable:`).
- **설정 출처 역추적**(REQ-514d, 515b): 인자가 지역 변수·필드면 같은 메서드·클래스 안의 대입식을 따라간다(1단계). 인식하는 식: `@Value("${k:def}")` 필드·파라미터, `Environment.getProperty("k"[, def])` → Boot `cli_arg`(F7). `System.getProperty("k"[, def])`, `Long.getLong("k"[, def])`, `Integer.getInteger("k"[, def])` → `jvm_sysprop`. `System.getenv("K")`(+ `Optional.ofNullable(…).orElse(def)`·삼항 기본값) → `env`. `<props>.getProperty("k"[, def])`(`props`가 classpath 파일에서 로드됨) → `overlay_file`(F8). `Long.parseLong(…)`·`Integer.parseInt(…)`·`Duration.parse(…)`·`Duration.ofMillis(…)` 감싸기는 벗긴다. 그 밖의 식은 리터럴도 출처도 아니므로 `trigger_unavailable:`("timing expression not static").
- **효과**(REQ-514e): `runnable` 본문 — 람다 블록, 메서드 참조 대상, `new X()`의 `X.run`(TimerTask 포함) — 의 1단계 호출까지 4a `_effects`·`_url_props`·`_target`으로 `effects`·`observe.target`을 정한다. 외부 URL 출처도 위 역추적을 쓴다.
- **트리거 종류**: `trigger.kind ∈ {executor.externalized, executor.hardcoded, timer.externalized, timer.hardcoded, task_scheduler.externalized, task_scheduler.hardcoded, configurer.externalized, configurer.hardcoded}`. `externalized` = 대상을 W_R 안에 실행하는 데 필요한 값(첫 지연, 그리고 크론)이 모두 재정의 가능. `configurer.hardcoded`는 미지원 행 식별용이다(Task 9 구현 판정): 등록기 작업은 앱 프레임 없이 STPE에 등록되므로 agent 사이트로 잡을 수 없어 항상 `trigger_unavailable:`이고, agent 계획은 이 대상을 fire하지 않는다.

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
- `entry_point.load_batch_map`: `executor_task` → `StartMethod(class=task.runnable.class or site.class, method=task.runnable.method or site.method, role="resident")`. 비 Boot `quartz_job`은 기존 분기 그대로(`quartz.job_class`). batch-map에 `file_stem`·`pascal_name`이 있으면 그 값을 쓴다.
- 사유 접두는 새로 만들지 않는다. 4b는 기존 닫힌 집합(`quartz_sched_ambiguous:`·`readiness_unknown:`·`trigger_unavailable:`·`external_url_hardcoded:`·`config_source_dynamic:`·`jdbc_url_hardcoded:` 등)만 쓴다.

### 5.5 상주형 런처 `main` (`resident_main`)

비 Boot 상주 진입점의 `launch.runtime_main = {main, style, args_format: ""}`를 어댑터가 정한다.

| 형태 | 선택 규칙 |
|---|---|
| F3(`Spring6Adapter.resident_main`) | `new AnnotationConfigApplicationContext(<설정 클래스들>)`·`ClassPathXmlApplicationContext("<xml>")`·`GenericXmlApplicationContext`를 만드는 `main` 중, 그 컨텍스트가 대상 `SchedulerFactoryBean`을 정의한 설정 클래스(또는 `@Import`·`@ComponentScan`·XML `<import>`로 닿는 것)를 포함하는 것. `CommandLineJobRunner`는 후보에서 뺀다 |
| F5·F8(`PlainJava17Adapter.resident_main`) | 대상 사이트(또는 `scheduleJob`)를 포함하는 메서드가 `main`이면 그 클래스, 아니면 그 메서드를 직접 부르는 `main`(1단계) |

후보가 없으면 `trigger_unavailable:`("no main starts this scheduler"), 둘 이상이면 4a 규칙처럼 그 진입점만 `runtime_unknown:`(근거: 후보 목록)이다. F7은 Boot이므로 쓰지 않는다.

## 6. 컨테이너화

### 6.1 런타임 어댑터 변경

- `startup_signal()`을 `readiness_kinds() -> tuple`로 바꾼다. boot: `("started_log",)`, spring·plain: `("log_marker", "agent_marker", "listen_port", "db_write", "log_literal")`(§7.1 우선순위 순). 지금 호출자는 `common_lib/selftest.py:1406`뿐이고, 4b에서 `common_lib/readiness.py`가 처음 production 호출자가 된다.
- `resident_main(project, entry)`(§5.5). 비 Boot 엔트리포인트는 4a `compose_entrypoint`와 같은 `["java","-cp","/bbtg-overlay:" + cp.runtime_path]`이고 main FQN은 앱 인자 첫 값이다.

### 6.2 비 Boot `scheduled` 서비스 (`render_plain.render_scheduled_service`)

- 이름 `scheduled`, `profiles: [scheduled]`, `restart: "no"`, 엔트리포인트 §6.1, 환경 `TZ`·`JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}`, 볼륨 JaCoCo 2개(2차와 같음), 네트워크 `bbtg-sandbox`만. **`scheduled-inject`는 만들지 않는다**(`run-scheduled-job`은 compose 모델에 서비스가 있을 때만 빌드한다, §10).
- agent jar·cfg·overlay는 compose에 두지 않고 launcher가 `docker compose run`마다 붙인다: `-v <abs>/bbtg-agent:/bbtg-agent:ro`, `-v <abs>/bbtg-agent-cfg/<tid>.properties:/bbtg-agent-cfg.properties:ro`, `-v <abs>/bbtg-overlay/<tid>:/bbtg-overlay:ro`(4a E-2와 같은 방식 — 호스트 파일은 `<compose dir>/bbtg-overlay/<tid>/<classpath 상대경로>`, 컨테이너에서는 classpath 맨 앞 `/bbtg-overlay` 바로 아래). Boot F7도 같은 방식이라 Boot `scheduled` 서비스 골든이 바뀌지 않는다.
- 한 비 Boot 앱에 종료형(F2)과 상주형(F3·F5·F8)이 같이 있으면 `batch`와 `scheduled` 두 서비스를 모두 렌더링한다.
- **게이트 일반화**(4a 최종 리뷰 후속 11): `prepare-test-env`의 비 Boot `runtime` 섹션 조건 `batch.present`를 "`runtime ∈ {spring, plain}`이고 FORMS 중 그 런타임 형태의 신호가 소스에 하나라도 있음"(`forms.nonboot_signals_present(project, runtime)`)으로 바꾼다. Boot 앱 출력은 바뀌지 않는다(REQ-526c 골든).
- **격리**: 상주형 비 Boot는 2차 `db_per_test`(테스트별 스키마, MySQL/MariaDB). 테스트마다 새 스키마이므로 이전 실행의 Quartz 행이 남지 않는다.
- **Quartz DDL**: `prepare-test-env detect_quartz`가 비 Boot JDBC 설정(§5.1 병합 결과·§5.2 `quartz.properties`)도 보고 `03-quartz-<db>.sql`을 만들어 `isolation.db_per_test.ddl_files`에 등록한다(Boot 판정은 불변).

### 6.3 샌드박스와 하드코딩 외부 URL (REQ-541b)

- 비 Boot 상주 SUT의 외부 base URL이 재정의 가능하면 4a처럼 `url_prefix`(`http://wiremock:8080/t/<tid>`)다(REQ-541a).
- 하드코딩이면 `external_hosts`(리터럴 URL의 `scheme://host:port`)를 기록하고, `http`이고 포트가 WireMock 포트(8080)와 같을 때만 WireMock 컨테이너에 샌드박스 네트워크 별칭(`aliases: [<host>]`)을 붙여 그 호스트 이름이 WireMock으로 가게 한다. 이 진입점의 외부 격리는 `lock`이다.
  - **lock 키**: `@ResourceLock(value = "bbtg.wiremock.host:<host>:<port>", mode = READ_WRITE)`. 같은 호스트를 쓰는 모든 생성 테스트가 같은 키를 쓴다(접두 없는 경로를 공유하므로). R-F3(§11.2)이 강제한다.
  - lock 안에서 스텁 등록·삭제를 하고, 요청 수는 테스트 시작 시 기준값 대비 증가분으로 단언한다(다른 테스트의 기록에 기대지 않음).
- `https`이거나 포트가 다르면 `external_url_hardcoded:`.
- Boot F7(샌드박스 밖, 2차 `scheduled` 서비스)에서 외부 URL이 하드코딩이면 실제 외부로 나가므로 `external_url_hardcoded:`이다. 재정의 가능하면 R-F3이 생성 테스트의 재정의 인자를 강제한다.

## 7. 비 Boot 상주형 기동과 준비 판정 (REQ-520)

### 7.1 준비 신호 선택 (`common_lib/readiness.py`)

batch-map `readiness = {kind, value, source, timeout_s, fire_lead_s}`. 비 Boot 상주 진입점마다 다음 순서로 첫 번째 가능한 신호를 고른다(REQ-520b). Boot 진입점(F7 포함)은 2차 `Started` 로그 프로브(`scheduled-startup.json`)를 그대로 쓴다(`readiness` 키를 쓰지 않음).

| 순위 | `kind` | 조건 | `value` |
|---|---|---|---|
| ① | `log_marker` | `.bbtg/forms-readiness.json`에 진입점 항목의 `marker`가 있음 | 리터럴(부분 일치, 정규식 아님) |
| ② | `agent_marker` | `injection.mode == "agent"` | 대상 사이트의 `BBTG_AGENT applied site=<id>`(Quartz는 `quartz sched=<s> action=fire … result=ok`) |
| ③ | `listen_port` | `main`(1단계)에 `new ServerSocket(<리터럴>)`·`HttpServer.create(new InetSocketAddress(<리터럴>)…)` | 포트. 확인은 `docker exec <c> bash -c 'exec 3<>/dev/tcp/127.0.0.1/<port>'` |
| ④ | `db_write` | Quartz JDBC | `SELECT COUNT(*) FROM <prefix>TRIGGERS WHERE SCHED_NAME=? AND TRIGGER_GROUP=? AND TRIGGER_NAME=?` ≥ 1(이번 테스트의 새 스키마) |
| ⑤ | `log_literal` | 스케줄러를 시작하거나 작업을 등록하는 호출(F3은 컨텍스트 생성 `new …ApplicationContext(…)`·`refresh()`·`start()`) **뒤에** `main`에서 오는 `System.out/err.println("<리터럴>")`·로거 `info("<리터럴>")` | 리터럴(포맷 자리표시자 `{}`·`%` 앞까지, 8자 이상) |

- 요구사항 REQ-520b의 ①~④에 agent 마커를 ②로 끼운다(§15 역전파).
- 하나도 없으면 `generation: unsupported` + `readiness_unknown:`("no readiness signal; set one with inspect-batch --readiness-marker <selector>=<literal>")(REQ-520c).
- **`.bbtg/forms-readiness.json` 스키마**: `{"version": 1, "entries": {"<selector>": {"marker": str|null, "timeout_s": int|null, "fire_lead_s": int|null}}}`. `<selector>`는 진입점 정본 이름(`name`). CLI `--readiness-marker <selector>=<리터럴>`, `--readiness-timeout <selector>=<10~600>`, `--fire-lead <selector>=<5~300>`이 항목을 병합한다. 쓰기는 같은 디렉터리 임시 파일 → `os.replace`(원자). 잘못된 JSON·알 수 없는 키·범위 밖 값·없는 선택자는 inspect가 exit 2로 거부한다(조용히 무시하지 않음).
- `timeout_s` 기본 120, `fire_lead_s` 기본 30.

### 7.2 기동·준비 대기 (`ScheduledLauncher`, 비 Boot)

`startResident`(4a 시그니처 그대로)가 batch-map `runtime ∈ {spring, plain}`이면:
1. 기준값을 잰다(4a와 같음).
2. 주입(§8.1)·agent 설정(§4.3)을 준비한다. **`--spring.datasource.url`을 앱 인자로 붙이지 않는다**(Boot 전용). 재정의 크론이 있으면 `fireAt = now + fire_lead_s`로 정해 `${FIRE_CRON}`·`${FIRE_CRON_QUARTZ}`를 치환하고 `fireAt()`으로 돌려준다.
3. `docker compose run -d … scheduled <main FQN> <앱 인자>`로 띄우고 기동 시각 `startedAt`을 기록한다.
4. `awaitReady()`: 500ms마다 ① 컨테이너가 `running`이 아니면 `AssertionError("SUT startup failed (exit <code>): " + logTail(50))`(REQ-520d) ② 신호 확인. 준비되면 `readyAt`을 기록한다. `timeout_s`를 넘기면 `docker kill --signal=QUIT <c>`로 스레드 덤프 1회, 2초 뒤 `logTail(200)`을 담아 `AssertionError("SUT readiness timeout after <t>s (<kind>): …")`(REQ-520e) 후 `stop()`. 실제 앱의 덤프는 200줄을 넘으므로 `logTail(200)`에 `Full thread dump` 머리줄이 없으면 `docker logs` 전체에서 마지막 덤프 머리줄부터 최대 400줄을 앞에 붙인다(Task 17 구현). 준비되면 launcher가 `note: SUT ready (readiness=<kind>, entry=<name>)` 한 줄을 찍는다(E2E가 진입점별 신호 사용을 확인하는 근거, REQ-520a·b). 신호가 agent·DB가 아니면 대상 등록을 직접 볼 수 없으므로 준비 = 신호 관측이다.
5. 재정의 크론이 있으면 `readyAt + 5초 > fireAt`일 때 `AssertionError("SUT ready too close to fire time (ready <r>, fire <f>); raise --fire-lead")`(놓친 1회 발화는 복구가 없다).
6. Quartz JDBC면 nudge(§8.2). 그다음 호출자가 `awaitEffect`.

시간 예산은 `readiness.timeout_s`(준비) + `observe.window_s`(관측)이고 고정 유예는 없다. 준비 신호 로그는 `docker logs`를 처음부터 읽으므로 빠른 앱도 놓치지 않는다.

## 8. 설정 주입과 트리거

### 8.1 비 Boot 상주형 주입 (REQ-521·524b)

- **override 역할**: `config_sources.role_of`의 역할(`db_url`·`db_user`·`db_password`·`base_url`)에 `schedule`(대상의 크론·주기·첫 지연 키)과 `cohabitant_schedule`(재정의로 무력화하는 동거 작업의 키)을 더한다. inspect-batch는 비 Boot 진입점의 `overrides[]`에 이 키들을 `{key, source, via, role}`로 넣는다. 비 Boot `trigger.overrides`에는 Boot 전용 인자(`--spring.batch.job.enabled=false`·`--spring.quartz.auto-startup=false` 등)를 넣지 않는다.
- 생성 테스트는 Boot와 같은 모양으로 `extraArgs`에 `--<key>=<value>`를 준다. launcher가 batch-map `overrides[]`에서 키의 `via`를 찾아 바꾼다(없는 키는 `IllegalArgumentException("unknown override key …")`).

| `via` | 전달 |
|---|---|
| `jvm_sysprop` | `JAVA_TOOL_OPTIONS`(JaCoCo·agent 뒤)에 `-Dkey=value`. 값은 `ProcessBuilder` env로만 넘기고 compose에는 `-e JAVA_TOOL_OPTIONS`(이름만)(4a E-20) |
| `env` | `-e <KEY>`(이름만) + 자식 프로세스 env에 값. 키 `[A-Z_][A-Z0-9_]*` |
| `overlay_file` | `<compose dir>/bbtg-overlay/<tid>/<file>`에 4a `overlay_content` 규칙(원본 키 유지, ISO-8859-1, `Properties.store` 이스케이프)으로 쓰고 §6.2 마운트. `close()`에서 지운다. 같은 파일의 키는 한 overlay에 모은다 |

- DB URL·사용자·비밀번호는 launcher가 `overrides[]`의 `role ∈ {db_url, db_user, db_password}` 항목(컴포넌트마다)에 테스트 스키마 URL과 `runtime.json`의 `container_db`를 넣는다. 그 role 항목이 없으면 `IllegalStateException("non-Boot entry has no db_url override")`. 호출자가 DB 키를 `extraArgs`에 주면 `IllegalArgumentException`(4a E-17과 같은 이유).
- 허용 문자·비밀 마스킹은 4a `validate_jvm_props`·`secret_literals`와 같은 규칙이다(Java 쪽은 `BatchLauncher`의 검사를 같은 문구로 옮기고 selftest가 두 구현의 판정을 비교). 비밀 값은 env `BBTG_SCHED_SECRET_VALUES`로만 넘긴다. **fail closed**: 실행기가 `-Dtest.scheduled.forms=required` 표식을 argv에 두고, 표식이 있는데 비밀 env가 없으면 `ScheduledLauncher`가 `IllegalStateException`(4a E-20과 같은 문구)으로 실패한다.

### 8.2 Quartz JDBC nudge (REQ-531a·b·c)

`QuartzMeta`에 `SCHED_NAME`을 받는 오버로드를 더한다(기존 `awaitTriggerRow(db, prefix, triggerKey, timeout)`·`nudgeTrigger(db, prefix, triggerKey)`·`firedTriggers(db, prefix)`는 2차용으로 그대로 둔다).

| 메서드 | SQL |
|---|---|
| `awaitTriggerRow(db, prefix, schedName, group, name, timeout)` | `SELECT TRIGGER_STATE FROM <p>TRIGGERS WHERE SCHED_NAME=? AND TRIGGER_GROUP=? AND TRIGGER_NAME=?`, `WAITING`이 될 때까지 |
| `nudgeTrigger(db, prefix, schedName, group, name)` | `UPDATE <p>TRIGGERS SET NEXT_FIRE_TIME=? WHERE SCHED_NAME=? AND TRIGGER_GROUP=? AND TRIGGER_NAME=? AND TRIGGER_STATE='WAITING'` |
| `firedTriggers(db, prefix, schedName)` | `SELECT TRIGGER_NAME FROM <p>FIRED_TRIGGERS WHERE SCHED_NAME=?` |

- **행 수 규칙**: 갱신 행 수가 1이면 성공. 0이면(아직 `WAITING`이 아님) 1초 간격 최대 5회 재시도하고, 그래도 0이면 `AssertionError("quartz nudge updated 0 rows for <sched>/<group>.<name>")` + 그 스키마의 `(SCHED_NAME, TRIGGER_GROUP, TRIGGER_NAME, TRIGGER_STATE)` 목록. **1보다 크면 재시도 없이 즉시** `AssertionError("quartz nudge updated <n> rows (expected 1) …")`.
- **트리거 키**: 대상 Job의 트리거가 둘 이상이면 첫 트리거(소스 순서)를 당긴다. `trigger.quartz.trigger_key`에 기록한다.
- **원래 발화 경쟁**(best-effort 한계 — 2차와 같은 지위): 준비 확인과 UPDATE 사이에 Quartz가 원래 스케줄로 행을 가져갈 수 있는 것은 원래 다음 발화가 가까울 때뿐이다. launcher는 nudge 전에 대상 크론의 다음 발화(`CronEval.nextFire`)가 `readiness.timeout_s + observe.window_s` 안에 있으면 nudge 없이 원래 발화를 기다리고(`note: original fire within window`), 단언은 증가분 ≥ `N_R`만 한다. 아니면 nudge하며, 이 경우 창 안 실행은 nudge 1회뿐이어야 한다.
- **정적 모호성**(REQ-531b): 같은 앱에서 JDBC 스케줄러 둘이 같은 DataSource·같은 `tablePrefix`·같은 `SCHED_NAME`을 쓰고 대상 `(group, name)`이 겹치면 `quartz_sched_ambiguous:`.
- **공유 JobStore 음성**(REQ-531c): `SCHED_NAME`이 다르고 그룹·이름이 같은 두 스케줄러 fixture에서 대상만 당겨지고 다른 스케줄러 Job의 효과가 0임을 사후 단언한다.

### 8.3 `jvm_sysprop → overlay_file` 폴백 (REQ-521)

- **종료형(F2)**: `--probe-forms`가 `via=jvm_sysprop`이고 출처가 classpath 파일(`property_source`·`placeholder`)인 진입점에서 미검증이면, 같은 파일의 overlay로 한 번 더 프로브한다. 검증되면 `forms-probe.json entries[<이름>] = {verified: true, via: "overlay_file", via_fallback_from: "jvm_sysprop", …}`이고, inspect-batch는 그 진입점 `overrides[].via`를 `overlay_file`로 기록한다. 4a fixture `strictExport`(`setLocalOverride(true)`)가 이 경로로 **지원**으로 바뀐다(E2E-F2 기대값 변경, §15). 출처가 시스템 프로퍼티뿐이면 폴백하지 않는다(`override_unverified:` 유지).
- **상주형(F3)**: 프로브가 없으므로 정적으로 정한다. `config_sources`가 `PropertySourcesPlaceholderConfigurer.setLocalOverride(true)`(JavaConfig) 또는 `<context:property-placeholder local-override="true">`(XML)를 찾으면 그 파일 출처의 키를 처음부터 `overlay_file`로 기록한다(`via_reason: "local_override"`). 그 밖의 무시 동작은 테스트 안 확인(§8.5)이 "override not effective"로 잡는다.

### 8.4 트리거 경로 표

| 형태 | 트리거 | 경로 | 테스트 패턴 |
|---|---|---|---|
| F3·F5 JDBC | 크론·Simple 무관 | 준비(④) → nudge(§8.2) | `quartzNudge_<job>` |
| F3·F5 RAM | 설정값 크론 | 재정의 `--<key>=${FIRE_CRON_QUARTZ}`(§7.2 `fireAt`) | `quartzProperty_<job>` |
| F3·F5 RAM | 설정값 `SimpleTrigger` 시작 지연 | 재정의(지연 0) | `quartzProperty_<job>` |
| F3·F5 RAM | 하드코딩 크론·`SimpleTrigger` | agent `quartz_fire`(REQ-531d) | `quartzAgent_<job>` |
| F7·F8 Executor·Timer·`TaskScheduler` | `externalized` | 재정의(첫 지연 0, 주기 축소는 §8.6·4a E-3 조건일 때만) | `executorProperty_<task>` |
| F7·F8 Executor·Timer·`TaskScheduler` | `hardcoded` | agent `fire`(REQ-533b) | `executorAgent_<task>` |
| F7 `TaskScheduler` 크론 | 설정값 | 재정의 `${FIRE_CRON}`(Boot는 2차 `fireAt` 규칙) | `executorProperty_<task>` |
| F7 `SchedulingConfigurer` | 설정값 | 재정의 | `executorProperty_<task>` |
| F7 `SchedulingConfigurer` | 하드코딩 | — `trigger_unavailable:` | — |

- **원래 주기 오염 방지**(REQ-533c): agent `fire`는 첫 실행만 당기고 원래 주기를 그대로 둔다. 생성 테스트는 기준값 대비 증가분 ≥ `N_R`만 단언한다. 원래 주기가 `W_R`보다 긴 하드코딩 작업에 대해 E2E가 독립 관측으로 "창 안 실행 = 정확히 1회"를 단언한다(agent가 등록을 중복시키거나 주기를 바꾸지 않음).

### 8.5 주입 실효 확인 (REQ-525a·b·c, 상주형)

4a §8.3(테스트 스키마 효과, 기본 스키마 불변, `/t/<tid>/` 요청)에 더한다.
- **스케줄 재정의**(REQ-525b): `awaitEffect`가 첫 효과를 관측한 시각을 기록한다(`firstEffectAt()`). 재정의 경로 테스트는 `sut.assertFiredWithin(fromEpochMs, toEpochMs)`를 부른다. 구간은
  - 크론 재정의: `[fireAt − 1초, fireAt + 30초]`
  - 지연·주기 재정의: `[startedAt + 재정의 지연, readyAt + 재정의 지연 + 재정의 주기의 50%]`(앱 초기화 시간이 기동과 준비 사이에 들어간다)
  어긋나면 `AssertionError("override not effective: first effect at … expected within […, …]")`.
- agent 경로는 §4.3의 `applied` 신호가 실효 확인이다.
- **주기 재정의 무시(원장 2026-10-23, fix wave A)**: `awaitEffect(entry, min, window)`가 시한에 도달했을 때 `1 ≤ 관측 효과 < min`이고 `min ≥ 2`이며 실행 인자에 주기 재정의(`trigger.period_override`의 키 또는 F6a `loop.period.source.key`)가 있으면 launcher가 `AssertionError("override not effective: only N of M effects within Ws (allowance As) — period override not applied? (<인자>)")`로 실패한다. 0건이거나 주기 재정의가 없으면 기존 `resident effect not observed`다(느린 앱을 재정의 무시로 잘못 분류하지 않게 조건을 좁혔다). 생성 테스트(`periodShrink_`)는 표준 `awaitEffect(…, 2, …)`만 부르고 메시지를 직접 만들지 않는다 — `examples/forms/f8` `IgnoreMain` 진단이 이 메시지로 실패한다.

### 8.6 작업 실패 관측 (REQ-536a·b·c)

| REQ | fixture 시나리오 | 테스트 단언 |
|---|---|---|
| 536a | Quartz Job이 입력의 오류 표식 행에서 `JobExecutionException` | 업무 행 롤백(상태 불변), 오류 기록 행 1건, 대상 외부 호출 0 |
| 536b | Executor 작업이 매 실행 시도 기록 행을 쓰고, 표식 행이 있으면 예외 → STPE가 그 작업의 이후 실행을 멈춤. agent `fire` + `period_ms = 2000` | **대조군**(표식 없음): 시도 기록이 창 안에 ≥ 2. **실패**: 첫 시도 기록 관측 뒤 3 × 2초 동안 추가 시도 0 |
| 536c | 같은 `Timer`에 작업 A(시도 기록 + 표식이면 예외)·B(`timer_b_log` INSERT). 두 사이트 모두 agent `fire` + `period_ms = 2000`(fixed-rate 부호 보존) | **대조군**(표식 없음): A 시도 이후에도 B 효과가 계속 증가(창 안 ≥ 2). **실패**: A 시도 기록 관측 뒤 3 × 2초 동안 B 효과 증가 0 |

실패 시나리오 테스트는 green이 정상이며(실패 동작 관측), 분류는 §11.3이다. 대조군이 같은 구성에서 증가를 보이므로 "실패 쪽 증가 0"이 공허하지 않다.

## 9. 동거 작업 (REQ-542, 비 Boot·F7)

### 9.1 무력화 능력표 (부록 B-8)

| 런타임 | 동거 작업 | 무력화 | 수단 |
|---|---|---|---|
| boot | `@Scheduled`·Quartz(Boot) | 가능 | 2차 그대로(비활성 값·오버라이드 jar) |
| boot | JDK Executor·Timer, `TaskScheduler` 직접 호출(F7) | 가능 | agent `suppress` |
| boot | `SchedulingConfigurer` 하드코딩 | 조건부 | 2차 `NoopTaskScheduler`가 `injection.supported`일 때만(주입 경로 대상). 대상이 프로퍼티 경로로 뜨는 경우(F7 대상, F6a 대상)는 `NoopTaskScheduler`가 실리지 않고 등록에 앱 프레임이 없어 agent로도 잡을 수 없으므로 **불가**(Task 9 구현 판정, 아래 실행 경로 제약) |
| spring·plain | 같은 스케줄러의 다른 Quartz Job | 가능 | 설정값 크론이면 `0 0 0 1 1 ? 2099` 재정의(우선), 아니면 agent `quartz_pause` |
| spring·plain | 다른 스케줄러의 Quartz Job | 가능 | 위와 같음(agent 설정의 `quartz.sched`가 스케줄러마다 다르므로 스케줄러별 pause 목록을 둔다) |
| spring·plain | Executor·Timer | 가능 | 지연이 설정값이면 큰 값 재정의, 아니면 agent `suppress` |
| 모두 | 스케줄러 없는 루프·스레드(F6a형, `main` 안 무한 루프) | 불가 | 4a 원칙: 효과 겹침·미확인 → `coexisting_conflict:`, 안 겹침 → `cohabitants_uncontrolled` |

- 탐지는 4a `cohabitants[]` 형식(`{name, controllable, effects, blocked_by}`)에 `via`(`override`·`agent`·`none`)를 더한다. 무력화한 동거 작업은 테스트 끝에 효과 0을 사후 단언한다(4a R6과 같음).
- 동거 작업 무력화에 agent가 필요하면 대상의 `injection.mode = "agent"`가 된다(§4.4). agent 설정의 `quartz.*`는 스케줄러별 키(`quartz.<n>.sched`·`.fire`·`.pause`)로 일반화한다.
- **실행 경로 제약(구현 판정)**: 무력화는 대상이 실제로 기동되는 경로에서 효과가 있어야 한다. ① 4a F6a(Boot `resident_loop`) 대상은 agent 없이 2차 프로퍼티 경로로 뜨므로 그 동거 F7 작업은 무력화 불가다. ② F7 대상도 프로퍼티 경로(`scheduled` 서비스, 오버라이드 jar 없음)로 뜨므로 하드코딩 `@Scheduled`(F6c) 동거 작업은 무력화 불가다(`NoopTaskScheduler`가 실리지 않고, `@Scheduled` 등록에는 앱 프레임이 없어 agent 사이트로 잡을 수 없다). 하드코딩 `SchedulingConfigurer` 동거 작업도 ②와 같은 이유로 프로퍼티 경로에서는 무력화 불가다. 모두 4a 원칙(겹치면 `coexisting_conflict:`, 안 겹치면 `cohabitants_uncontrolled`)을 따른다.
- **pause 경쟁 가드**: start 뒤에 등록되는 동거 Quartz Job(§4.1)은 원래 크론의 다음 발화가 `readiness.timeout_s + observe.window_s` 안이면 무력화를 보장할 수 없으므로 `controllable = false`로 보고 4a 원칙(겹침 판정)을 적용한다.
- **F6a 루프는 F6c 대상의 동거(fix wave C)**: F7 사이트가 있는 Boot 앱에서 F6a 상주 루프(스케줄러 없음, 무력화 불가)는 `@Scheduled`(F6c) 대상의 동거로도 넣는다. 효과가 겹치거나 알 수 없으면 `coexisting_conflict:`, 겹치지 않으면 `cohabitants_uncontrolled`(예: forms-mixed `CleanupJob#purge` → `[LedgerLoop#init]`). F7 사이트가 없는 앱은 판정 경로에 들어가지 않으므로 기존 Boot 골든은 바뀌지 않는다.
- **효과 0 단언 제외**: 무력화한 동거라도 그 효과 테이블을 무력화 불가 동거가 같이 쓰면(forms-mixed `LedgerPoller`·`LedgerLoop`의 `mix_ledger`) plan-tests가 `coexisting_effect_zero`에서 그 테이블을 뺀다 — 무력화 불가 작업이 쓰는 행 때문에 단언이 거짓 실패하지 않게.
- **동거 cron 가드는 `cohabitants_uncontrolled`를 건너뛴다**: 효과가 겹치지 않아 실행을 허용한 작업이므로 런처의 "관측 창 안 발화" 가드 대상이 아니다. 가드는 그 이름만 건너뛰고 창 안에 발화하는 다른 동거 cron은 그대로 막는다(selftest가 시각을 고정해 선택성을 확인).
- **주입 경로도 무력화(원장 2026-10-23)**: F6c 대상의 주입 테스트(`*_invoke`·`noTarget_`)는 `InvokeLauncher`가 agent를 붙여 F7 동거를 suppress하고(§4.3), plan-tests가 그 케이스에도 `coexisting_effect_zero`를 싣는다.

### 9.2 혼합 fixture (E2E-F10)

`tests/forms-mixed`(Boot): F6c 하드코딩 `@Scheduled` + F7 Executor 둘(하나는 대상 효과와 겹침, 하나는 안 겹침) + 대상과 효과가 겹치는 `@PostConstruct` threaded 루프 하나. 기대: F7 동거는 agent로 무력화되어 대상 테스트 생성 가능, F6a 루프와 겹치는 진입점은 `coexisting_conflict:`, 안 겹치는 진입점은 `cohabitants_uncontrolled`에 루프 이름. 구현에서 더한 것(원장 2026-10-23): `AuditPoller`(`@PostConstruct` STPE `scheduleWithFixedDelay(…, 0, 600, SECONDS)`, `mix_audit`)는 첫 실행 지연이 0인 F7 동거로, 주입 경로 agent 부착이 빠지면 `mix_audit` 0 단언이 깨지는 음성 대조다. F7 대상(`StatsPoller`)의 하드코딩 `@Scheduled` 동거(`CleanupJob`)는 프로퍼티 경로에서 무력화 불가라(§9.1 실행 경로 제약) `cohabitants_uncontrolled = [CleanupJob, LedgerLoop]`다.

## 10. 실행기 (`run-scheduled-job`)

- `--build-agent`(§4.5). `--build-override`·`--probe-startup`과 함께 줄 수 있다(순서: agent → override → probe). `--build-override`·`--probe-startup`은 Boot 앱에서만 의미가 있고, 비 Boot 앱이면 건너뛴다는 안내와 함께 exit 0.
- **빌드**: `docker compose build`의 서비스 목록은 compose 모델에 있는 서비스(`scheduled`, 있으면 `scheduled-inject`)만이다.
- **비 Boot 사전 검사**(`nonboot_precheck`, exit 3):
  - `runtime.json`이 있고 `unsupported`가 없음, jar 다이제스트가 `runtime.json`과 같음
  - `scheduled` 서비스가 internal `bbtg-sandbox`에만 붙음(compose 모델과 YAML 원문 둘 다 — 4a `sandbox_yaml_errors` 재사용)
  - `scheduled-startup.json`·`override.jar`를 요구하지 않음
  - agent 빌드(§4.5)
  - 값이 비었거나 모르는 role의 `jvm_sysprop`·`env`·`overlay_file` override 거부(4a E-16)
  - 선택한 테스트 클래스의 batch-map이 `generation: unsupported`면 거부(4a E-21과 같은 규칙, 대조는 batch-map `pascal_name` 기반 — §13 N3)
- Boot 앱의 F7 진입점은 2차 사전 검사 그대로이며, `injection.mode == "agent"`면 agent 빌드 검사만 더한다.
- sys props: `test.scheduled.agent-dir`(`<compose>/bbtg-agent`), `test.scheduled.agent-cfg-dir`(`<compose>/bbtg-agent-cfg`), `test.scheduled.overlay-dir`(`<compose>/bbtg-overlay`), `test.scheduled.runtime-json`, `test.scheduled.project-dir`(`<프로젝트>`, 기본 `.` — 런처가 overlay 원본 `src/main/resources/<file>`을 찾는 기준, Task 12 구현 판정), 표식 `test.scheduled.forms=required`(비 Boot일 때). 비밀 값은 env(`BBTG_SCHED_SECRET_VALUES`)로만.
- **누수 검사**: 기존(라벨 컨테이너·스키마)에 `bbtg-agent-cfg/T<run>*.properties`와 `bbtg-overlay/T<run>*` 잔존을 더한다. 잔존은 exit 4.

## 11. 생성·검사·분류

### 11.1 하류 스킬

| 스킬 | 변경 |
|---|---|
| `plan-tests` | `SCHEDULED_KINDS`를 `forms.kinds_of("scheduled")`로. `executor_task` 케이스: §8.4 표의 패턴 + `periodShrink`(4a E-3 조건) + 실패 시나리오·대조군(§8.6, 효과 테이블에 시도 기록과 오류 표식 칼럼이 있을 때). 비 Boot `quartz_job`: `quartzNudge`·`quartzProperty`·`quartzAgent` + `sharedStoreIsolation`(같은 테이블 접두를 쓰는 다른 `SCHED_NAME` 스케줄러가 있을 때) |
| `dependency-map`·`scan-test-assets`·`derive-test-data` | `executor_task`를 `resident_loop`와 같은 경로로(관측 대상 기반). 선택자 `executor <RegistrarFQN>#<method>@<k>`(정규식 `^[\w.$]+#\w+@\d+$`)와 `quartz <SCHED_NAME>/<group>.<name>`를 받는다. 파일 이름·테스트 클래스명은 batch-map `file_stem`·`pascal_name`을 그대로 쓴다(재조합 금지) |
| `entry_point` | §5.4 |

같은 메서드에 사이트 일곱 개인 fixture(`java-executor`의 `Main.main`)가 서로 다른 batch-map·dependency-map·테스트 데이터·테스트 클래스를 만드는지 하네스로 고정한다.

### 11.2 check-test-code

| 규칙 | 프로필 | 검사 |
|---|---|---|
| R-F3 | scheduled | (a) Boot 상주형(F6a·F7) batch-map의 `effects.url_properties` ∪ 무력화 불가 동거 작업 `url_properties`의 각 키에 대해 `startResident(` 호출 인자에 `--<key>=http://wiremock:8080/t/` + tid가 있다(4a 최종 리뷰 후속 1). (b) 외부 격리가 `lock`인 진입점의 테스트 클래스·메서드에 `@ResourceLock("bbtg.wiremock.host:<host>:<port>")`가 있다. 없으면 위반 |
| R-F4 | scheduled | 테스트 소스가 `bbtg-agent`·`bbtg-agent-cfg`를 문자열로 참조하거나 agent 설정을 직접 쓰지 않는다(agent 설정·해제는 launcher 전용, REQ-552b). `startResident` 결과의 정지는 R-F1이 이미 강제하므로 해제가 teardown에 있음이 보장된다 |

양성·음성 검증 사본 각 1개(`tests/validate-fixtures/`).

### 11.3 실패 분류 (REQ-553)

| 상황 | 분류 |
|---|---|
| "SUT startup failed (exit …)"(비 Boot) · "SUT exited before effect"(Boot F7) | 환경 — 마지막 로그 50줄 |
| "SUT readiness timeout …" | 시한 초과 — 스레드 덤프 첨부 |
| "agent target not registered …"·"quartz nudge updated N rows …"·"SUT ready too close to fire time" | 환경(주입 실효) |
| `BBTG_AGENT error=` · "agent neutralization failed: <줄>"(§4.2 — `result=error:` 포함) | 환경 |
| 로그의 `JobExecutionException`·Executor/Timer 예외 + 업무 단언 실패 | SUT 결함 |
| "override not effective: first effect at …" | 환경 |

`troubleshoot-failures` 규칙과 `diagnostic_buckets`에 위 문구를 더한다. CDS 경고 줄은 무시한다(§4.2).

## 12. 오류 처리

| 상황 | 처리 |
|---|---|
| ByteBuddy jar 없음·다운로드 실패 | `--build-agent` exit 3 |
| agent 설치 실패(JDK 버전 등) | premain 예외 → JVM 기동 실패 → §11.3 문구 + `BBTG_AGENT error=` |
| 준비 신호 없음 | `readiness_unknown:` 미지원 |
| 준비 시한 초과 | 스레드 덤프 + "SUT readiness timeout" |
| nudge 행 수 0(재시도 후)·>1 | "quartz nudge updated N rows" |
| 정적 `SCHED_NAME`이 실제와 다름 | 준비(④) 시한 초과, 진단에 실제 `SCHED_NAME` 목록 |
| `.bbtg/forms-readiness.json` 손상·범위 밖 | inspect exit 2 |
| agent 설정·overlay 삭제 실패 | 경고 + run record `leak:true` → 누수 검사 실패. 결과·원래 예외는 그대로(`ScheduledLauncher`·`InvokeLauncher` 같은 동작, 최종 리뷰 #2) |
| 설치 뒤 agent 오류 신호(`BBTG_AGENT error=`·`result=error:`) | 정지 후 "agent neutralization failed: <줄>"(§4.2) |
| `docker kill --signal=QUIT` 실패 | 경고만 남기고 로그로 진행 |

## 13. 4a 후속 정리 (4a 최종 리뷰 §7)

| 후속 | 4b 처리 |
|---|---|
| 1 F6a 외부 URL 재정의 강제 | R-F3(a)(§11.2), F7에도 적용 |
| 3 프로브 정리 레지스트리 무독 | `--probe-forms` 시작 시 `probe-resources/*.json`의 남은 자원을 보고한다. 같은 RUN_ID 잔존은 정리하고, 다른 RUN_ID 자원은 지우지 않고 경고 + 정리 명령 안내(exit 영향 없음) |
| 4 프로브 YAML 원문 검사 | `--probe-forms`도 `sandbox_yaml_errors` |
| 7 비표준 JDBC URL | `container_url`이 `jdbc:<db>://host[:port]/` 꼴이 아니면 `runtime.unsupported = "dialect_unsupported: non-standard JDBC URL …"` |
| 8 compose 비밀번호 불일치 | compose 머리의 기본값과 `runtime.json container_db.password`를 같은 값(`app_pass`)으로 |
| 11 확장성 하드코딩 | §1.1-4의 위치를 `forms.is_nonboot(entry)`·`forms.kinds_of(family)`·`RESIDENT_KINDS` 유도로 바꾼다(첫 구현 task) |
| 12 lint 대상 | `FORMS_TARGETS`에 `troubleshoot-failures/cli.py`·`plan-tests/cli.py`·`prepare-test-env/cli.py`를 넣고, 그 파일의 형태 리터럴을 레지스트리 참조로 옮긴다. 새 모듈(`detect_quartz_plain`·`detect_executor`·`agent_plan`·`quartz_props`·`readiness`)도 대상. agent Java 소스는 형태별 API 이름이 본질이므로 lint 대상에서 뺀다(어댑터 모듈과 같은 지위) |
| 14 shade 프로파일 stale | `docs/batch-forms.md`·`run-batch-job` SKILL.md에 문서화(동작 불변) |
| 15 `markLeak` summary 증가 | 기록 없는 tid는 `runs`를 늘리지 않게 수정(재현 selftest 먼저) |
| N3 `unsupported_test_errors` 범위 | 클래스명 대조를 batch-map `pascal_name` 기반(`<pascal_name>(Batch|Scheduled)BlackBoxTest`)으로 넓힌다 |
| rmtree `onerror` | `onexc`(3.12+)·`onerror`(3.9~3.11) 분기 |
| 3a `--all` 시간 여유 | E2E-L16의 하위 회귀가 `run_tests`/`run_selftests`를 다시 돌지 않게 `--skip-unit` 전달(L16 고유 단언은 유지). 4b 회귀 게이트 전 task |

연기: MySQL 9·MariaDB 11 실측, 공용 selftest의 mysql echo-stub flaky, F9 동점 패턴 drift(4c).

## 14. 테스트 전략

### 14.1 fixture

모두 Java 17, Maven 단일 모듈, MySQL 8. 버전은 `~/.m2` 캐시에서 고른다(Quartz 2.3.2, Spring Framework 6.1.14, Boot 3.2.5, HikariCP 5.1.0, mysql-connector-j 8.0.33). `observe.window_s`는 fixture에서 30초로 둔다(예산).

**`tests/spring-quartz-plain/`**(spring) — `main`이 `AnnotationConfigApplicationContext`(XML `@ImportResource` 포함)를 띄운 뒤 `"quartz app context started"`를 찍는다(`log_literal`).

동거 크론 기본값(원장 2026-10-23, fix wave E): 설정 출처 크론은 관측 창 안에 발화하도록 둔다 — `quartz.settle.cron = 0/5 * * * * ?`(spring-quartz-plain), `ledger.cron = 0/1 * * * * ?`(java-quartz; 0/5에서는 heartbeat 테스트가 5초 경계 전에 끝나 무력화 0 단언이 공허했다). 그래서 다른 진입점 테스트의 "무력화한 동거 효과 0" 단언(REQ-542)이 무력화가 빠지면 실제로 깨진다.

| 진입점(`name`) | 구성 | 기대 |
|---|---|---|
| `settleScheduler/settle.settleJob` | JavaConfig RAM, 크론 `@Value("${quartz.settle.cron}")`(`@PropertySource classpath:quartz-app.properties`), `settle_result` INSERT, 오류 표식 행이면 `JobExecutionException`(536a) | F3, `quartz.ram`, 재정의, `SCHED_NAME = settleScheduler`(빈 이름), readiness `log_literal` |
| `archiveSched/archive.archiveJob` | XML, `configLocation=classpath:quartz-archive.properties`(job store 클래스·`instanceName` 없음 — `dataSource`로 JDBC) + `dataSource` + `schedulerName=archiveSched`, 하드코딩 크론, `archive_log` INSERT | F3, `quartz.jdbc`, nudge, readiness `db_write` |
| `purgeScheduler/purge.purgeJob` | JavaConfig RAM, 하드코딩 크론 `0 0 3 * * ?`, `purge_log` INSERT | F3, agent `quartz_fire`, readiness `agent_marker` |
| `schedA/report.dailyReport`, `schedB/report.dailyReport` | 두 JDBC 스케줄러가 같은 테이블, `SCHED_NAME` `schedA`·`schedB`, 같은 그룹·이름, 효과 `report_a`·`report_b` | 둘 다 지원(파일 이름이 겹치지 않음), A 테스트 뒤 B 효과 0(531c) |

진입점 5개.

**`tests/java-quartz/`**(plain) — `main`이 스케줄러 둘을 시작한 뒤 `"java quartz schedulers started"`를 찍는다.

| 진입점 | 구성 | 기대 |
|---|---|---|
| `QuartzScheduler/ram.heartbeatJob` | `quartz.properties`(RAM, `instanceName` 없음), `start()`를 `scheduleJob`보다 **먼저** 부름, 하드코딩 크론, `hb_log` INSERT | F5, agent(순서 무관 §4.1), `SCHED_NAME = QuartzScheduler` |
| `ledgerSched/jdbc.ledgerJob` | `quartz-jdbc.properties`(JobStoreTX, `instanceName=ledgerSched`, DataSource URL), 크론 `props.getProperty("ledger.cron")`(같은 파일), `ledger_entry` INSERT, 오류 표식 → `JobExecutionException` | F5, `quartz.jdbc`, `via=overlay_file`, nudge |

**`tests/springboot-executor/`**(boot)

| 진입점 | 구성 | 기대 |
|---|---|---|
| `…PollService#start@1` | `@PostConstruct` STPE `scheduleWithFixedDelay`, 지연·주기 `@Value`, `poll_log` INSERT + 외부 호출(`partner.base-url`) | F7, 재정의 |
| `…AuditTimer#init@1` | `@PostConstruct` `Timer.scheduleAtFixedRate` 하드코딩 10분, `audit_log` INSERT | F7, agent fire |
| `…ReportScheduler#register@1` | 주입 `TaskScheduler.schedule(r, new CronTrigger("0 0 2 * * *"))` | F7, agent fire(첫 예약) |
| `…MetricsConfig#configureTasks@1` | `SchedulingConfigurer` `addFixedRateTask(r, Duration.ofMillis(env.getProperty("metrics.rate-ms", Long.class, 600000L)))` | F7, 재정의(`Environment.getProperty` 출처) |
| `…TickConfig#configureTasks@1` | `SchedulingConfigurer` `addFixedRateTask` 하드코딩 | `trigger_unavailable:` |

**`tests/java-executor/`**(plain) — `main`이 등록 후 `"executor app started"`를 찍는다.

| 진입점 | 구성 | 기대 |
|---|---|---|
| `…Main#main@1` | STPE, 주기·지연 `System.getProperty("tick.period.ms","600000")`, `tick_log` INSERT | F8, `jvm_sysprop` |
| `…Main#main@2` | STPE, 주기 `System.getenv("SYNC_PERIOD_MS")`(기본 600000), `sync_log` INSERT + 외부 호출(base URL `System.getenv("PARTNER_URL")`) | F8, `env`, `url_prefix` |
| `…Main#main@3` | STPE, 주기 `app.properties`(classpath)의 `export.period.ms`, `export_log` INSERT | F8, `overlay_file` |
| `…Main#main@4` | `Timer` 하드코딩 30분, `cleanup_log` INSERT + 외부 호출 하드코딩 `http://legacy-partner:8080/cleanup` | F8, agent, 외부 `lock`(§6.3) |
| `…Main#main@5` | STPE 하드코딩, 시도 기록 + 표식 행에서 예외(536b) | F8, agent(`period_ms` 축소) |
| `…Main#main@6`·`@7` | 같은 `Timer`의 작업 A(시도 기록 + 표식에서 예외)·B(`timer_b_log`)(536c) | F8, agent |
| `…IgnoreMain#main@1` | 시작 시 `System.setProperty("tick.period.ms","3600000")`로 재정의를 덮음(음성) | 정적으로 지원 — 테스트가 "override not effective"로 실패(진단 테스트) |

DB URL은 모든 비 Boot fixture에서 재정의 가능한 출처다(`@PropertySource`·`quartz.properties`·`System.getProperty("db.url")`). `Main.main`의 사이트 `@1`~`@7`은 서로 다른 batch-map·테스트 클래스를 만든다(§11.1).

**`tests/forms-mixed/`**(boot) — §9.2.

**`tests/forms-static/` 추가**(하네스 전용): `quartz-clustered`(`trigger_unavailable:`), `quartz-ambiguous`(같은 DataSource·테이블 접두를 쓰는 JDBC 스케줄러 둘이 같은 `SCHED_NAME`·같은 JobKey → `quartz_sched_ambiguous:`, §8.2 규칙), `quartz-dynamic-name`(스케줄러 이름이 식 → `quartz_sched_ambiguous:`), `quartz-prefix`(`tablePrefix=APP_` → `trigger_unavailable:`), `quartz-default-file`(classpath `quartz.properties` 없음 → `SCHED_NAME = DefaultQuartzScheduler`, RAM), `quartz-local-override`(F3 `setLocalOverride(true)` → `via=overlay_file`, `via_reason=local_override`), `executor-no-signal`(준비 신호 없는 F8 → `readiness_unknown:`), `executor-https-hardcoded`(`external_url_hardcoded:`), `executor-spring-runtime`(Boot 없는 Spring의 Executor → `form_unknown:`), `executor-lambda-register`(람다 안 등록 → `trigger_unavailable:`), `executor-no-debug`(`<debug>false</debug>` → `trigger_unavailable:`).

### 14.2 하네스·selftest

- 하네스: 신규 fixture 5종의 `--list`·진입점별 batch-map, `prepare-test-env(<fixture>)` 비 Boot `scheduled` 렌더링·샌드박스·wiremock 별칭·Quartz DDL, `check-test-code(R-F3·R-F4)` 양성·음성, forms-static 추가분, 같은 메서드 다중 사이트 산출물 고유성, 기존 골든(REQ-594) 불변. 케이스 수는 계획에서 확정한다.
- selftest:
  - `common_lib`: `forms`(4형태·`RESIDENT_KINDS` 유도·`kinds_of`·`is_nonboot`), `quartz_props`(번들 기본·키 없음 기본·병합 순서·`configLocation`), `config_sources`(`sysenv`·대입식 역추적·`local_override`·역할 `schedule`), `readiness`(우선순위 5종·`readiness_unknown:`·설정 파일 스키마·원자 쓰기·손상 거부), `agent_plan`(계획 표·직렬화·허용 문자·`-g:none`·람다 등록), 어댑터 `readiness_kinds`·`resident_main`
  - `inspect-batch`: F3 JavaConfig·XML·`configLocation`·`SCHED_NAME` 규칙, F5 RAM·JDBC·기본 파일, F7·F8 사이트 줄(여러 줄 체인 포함)·순번·출처·효과, 동거 무력화 표
  - `run-scheduled-job`: agent 빌드(javac, 캐시 ByteBuddy) + **실제 JVM 시나리오 — 한 프로그램이 STPE·Timer·Quartz를 모두 등록하는 JVM 실행 2회**(① fire·suppress·`period_ms`(MINUTES 단위 등록)·Timer 부호 보존·사이트 불일치 무변경·여러 줄 체인 사이트·16스레드 동시 등록·Quartz start-먼저/등록-먼저·`quartz_pause`·JaCoCo 동시 부착 ② 잘못된 설정 → 기동 실패). Quartz는 `~/.m2`의 `quartz-2.3.2`·`slf4j-api`를 쓰고, 없으면 그 시나리오를 실패로 보고한다(새 SKIP 금지 — JDK17 환경에서 jar는 캐시돼 있다). 2.5.x는 캐시에 있으면 같은 시나리오를 한 번 더 돈다. 비 Boot 사전 검사, `scheduled-inject` 조건부 빌드, 누수 검사
  - `generate-scheduled-tests`: 비 Boot `startResident`(주입 via 3종, DB role 주입·DB 키 거부·`--spring.datasource.url` 미부착, `fireAt`, `awaitReady`의 세 결과·스레드 덤프 호출, ready-too-close, nudge 행 수 0/1/>1, `assertFiredWithin`, agent 설정 직렬화가 Python과 같은 바이트, env 표식 fail closed) — 가짜 docker
  - `prepare-test-env`·`plan-tests`·`dependency-map`·`scan-test-assets`·`derive-test-data`·`check-test-code`·`troubleshoot-failures`: 각 변경의 양성 selftest
- selftest 시간: `run-scheduled-job` 스위트가 120초 시한 안에 끝나는지 계획 단계에서 실측하고, 넘으면 `tests/run_selftests.py`의 스위트별 시한 표에 `run-scheduled-job`을 넣는다(assess-mutation과 같은 방식).

### 14.3 E2E (`tests/e2e/forms/run_e2e.py`)

4a 구조에 케이스를 더한다. 단언 라벨에 REQ-ID를 넣는다.

**E2E-F1 확장**: 신규 fixture 5종과 forms-static 추가분의 `--list` 판정(runtime·form·kind·lifecycle·`trigger.kind`·`SCHED_NAME`·`injection.mode`·`readiness.kind`·`file_stem` 고유성·사유)(REQ-501·502b·503·504d2·e2·505·511·512·514·515·520c·521).

**E2E-F3 (spring-quartz-plain)**: `prepare-test-env` → `run-scheduled-job --build-agent` → `examples/forms/f3` 실행.

| 단언 | REQ |
|---|---|
| `settleJob` 재정의 경로 green, `assertFiredWithin` 통과 | 531e, 525b |
| `archiveJob` nudge green, nudge 갱신 행 = 1, `firedTriggers(schedName)` 사용 | 531a |
| `purgeJob` agent green(하드코딩 `0 0 3 * * ?`인데 W_R 안 효과), `BBTG_AGENT quartz sched=purgeScheduler action=fire … result=ok` | 531d |
| `schedA` 테스트 뒤 `report_b` 행 0(독립 관측), `schedB` 테스트 green | 531c |
| `settleJob` 실패 시나리오 green(롤백·오류 행·외부 호출 0) | 536a |
| 진입점별 준비 신호가 batch-map `readiness.kind`대로 쓰였음(launcher 로그) | 520a·b |
| 음성 하위 실행: 기동을 막는 DB 자격 → "SUT startup failed"; 준비 리터럴을 없는 값으로 바꾼 `--readiness-marker` → "SUT readiness timeout" + 로그에 `Full thread dump` | 520d·e |
| 동거 무력화 사후 단언(대상 외 Job 효과 0) | 542 |
| 소스 무수정·누수 0(agent cfg·overlay 포함) | 535, 595 |

**E2E-F5 (java-quartz)**: `heartbeatJob` agent green(start-먼저 순서), `ledgerJob` nudge green(`via=overlay_file`, overlay 삭제 확인), 실패 시나리오 green, 샌드박스 TCP 차단 대조(4a와 같은 방식)(REQ-504d2·512·526d·531·536a·540·524a).

**E2E-F7 (springboot-executor)**: `PollService` 재정의 green + 외부 호출 `/t/<tid>/`, `AuditTimer` agent green + 독립 관측 "창 안 정확히 1회", `ReportScheduler` agent green, `MetricsConfig` 재정의 green(`Environment.getProperty`), `TickConfig`가 `trigger_unavailable:`, R-F3 음성 사본 위반(REQ-514·533a·b·c·541a·552).

**E2E-F8 (java-executor)**: via 3종(`jvm_sysprop`·`env`·`overlay_file`) green(REQ-521·524b), agent Timer + 하드코딩 외부 URL이 WireMock 별칭으로 들어옴 + `@ResourceLock` 키(REQ-541b), 536b·536c 대조군·실패 시나리오 green, `IgnoreMain` 진단 테스트가 "override not effective"로 실패(REQ-525b 음성), JaCoCo exec 생성(agent 공존, REQ-523b), 누수 0.

**E2E-F10 (forms-mixed)**: §9.2 기대 판정 + 대상 테스트 green + F7 동거 효과 0 + `cohabitants_uncontrolled` 대상은 증가분 단언(REQ-502b·542).

**E2E-F2 변경**: `strictExport`가 overlay 폴백으로 `verified:true`, `via=overlay_file`, 테스트 green(REQ-521). 4a 단언 "strictExport → override_unverified"는 이 단언으로 바뀐다(§15).

**E2E-F11·F12 확장**: `examples/forms/{f3,f5,f7,f8,f10}` check-test-code 통과·계획 일치, R-F3·R-F4 음성 사본, README 지원 표(F3·F5·F7·F8 지원), plugin 1.7.0, 수치(`tests/expected_counts.py` — 다섯 E2E가 import하는 단일 출처), lint 0건(REQ-552·570·571·580). F11은 고정 예제(`f2`·`f6a`·`f3`·`f5`·`f7`·`f8`·`f10`)의 지원 클래스 사본이 현재 템플릿과 package 줄만 다른지(drift)도 확인하고, f10은 F6c 대상 계획을 기동 프로브 뒤 상태로 맞추려고 프로브 기록(`F11_STARTUP_PROBE`)을 시드한다.

**회귀(3a)**: listener E2E-L16은 하위 scheduled·batch E2E를 `--skip-unit`으로 부른다 — 단위 회귀(`run_tests`·`run_selftests`)는 L16이 한 번만 판정하고 하위 E2E는 compileall만 본다(Task 20, 3a `--all` 2700초 상한 대응).

**예산**: `--all` 합계 1800초(REQ-596). 첫 green 실측이 1500초를 넘으면 4a E-0처럼 보고한다.

## 15. 요구사항 역전파

| REQ | 변경 |
|---|---|
| REQ-520 | (b) 우선순위에 "② agent 부착 시 agent 등록 마커"를 넣어 5단계로(①사용자 마커 ②agent 마커 ③리스닝 포트 ④기동 시 DB 쓰기 ⑤기동 로그 리터럴). ④의 Quartz 예를 `QRTZ_SCHEDULER_STATE`에서 "대상 `QRTZ_TRIGGERS` 행(세 값)"으로(비클러스터 JobStore는 `SCHEDULER_STATE`를 쓰지 않는다). (e)의 스레드 덤프 수단을 `docker kill --signal=QUIT`(JRE 이미지에 `jcmd` 없음) |
| REQ-521 | 폴백 규칙: 종료형은 `--probe-forms` 재프로브, 상주형은 `local_override` 정적 감지(§8.3) |
| REQ-525 | (b) 판정을 구간 단언으로(크론 `[fireAt−1s, fireAt+30s]`, 지연·주기 `[startedAt+d, readyAt+d+주기/2]`) |
| REQ-531 | (a)에 "nudge 행 수 0이면 재시도, >1이면 즉시 실패", (e)의 비 Boot 발화 시각 규칙(`fire_lead_s`, ready-too-close)과 놓침 진단, 원래 발화 경쟁 가드(§8.2) |
| REQ-533 | (c)를 "agent는 첫 실행만 당기고 원래 주기를 바꾸지 않는다. 생성 테스트는 증가분 ≥ N_R, 원래 주기 > W_R인 작업은 E2E 독립 관측으로 창 안 정확히 1회"로 구체화 |
| REQ-536 | (b)·(c)에 대조군(같은 구성에서 표식 없으면 증가) 필수 |
| REQ-541 | (b)를 "http이고 포트가 WireMock 포트와 같으면 샌드박스 별칭 + `lock`(`@ResourceLock("bbtg.wiremock.host:<host>:<port>")`), 아니면 `external_url_hardcoded:`. Boot 상주형의 하드코딩은 `external_url_hardcoded:`"로 |
| REQ-552 | (b) 즉시 실행 해제: agent 설정은 launcher 전용(R-F4) + 정지(R-F1) |
| REQ-511 | (d)의 `SCHED_NAME` 규칙(Spring: `schedulerName` → `instanceName` → 빈 이름), (c)의 설정 출처에 `configLocation` |
| REQ-512 | (b)의 기본값 규칙(파일 없음 → `DefaultQuartzScheduler`·RAM, 키 없음 → `QuartzScheduler`) |
| REQ-514 | (c)에 "하드코딩 `SchedulingConfigurer` 등록은 `trigger_unavailable:`" 한계, 람다 안 등록 미지원 |
| REQ-525d·E2E-F2 | `strictExport`가 폴백으로 verified(4a 기대 `override_unverified:` → 4b 지원) |
| REQ-540 | (b)에 "비 Boot 런타임은 4a E-7 범위(MySQL/MariaDB)로 `dialect_unsupported:` — `lock`은 Boot 상주형에만" 명시 |
| 부록 A | fixture 표를 §14.1로 갱신(spring-quartz-plain 5진입점, java-executor 8진입점 등) |
| 부록 B | B-1(병행, 선언형 agent)·B-5(`--readiness-*` + `.bbtg/forms-readiness.json`)·B-8(§9.1 표) 해결 표기 |
| REQ-570b | plugin 1.7.0, 하네스 케이스·selftest 수는 계획 확정값 |

REQ-ID는 추가·삭제·재번호하지 않는다.

## 16. 리스크

| 리스크 | 영향 | 대응 |
|---|---|---|
| JDK 클래스 retransform 실패(JDK 업데이트·모듈 제약) | agent 경로 전부 실패 | 스파이크로 JDK 17 확인(§4.6). `assureReadEdgeTo` 명시, run-scheduled-job selftest가 실제 JVM에서 매번 확인. premain 실패는 기동 실패로 드러남(fail closed) |
| 앱이 `-g:none`으로 빌드 | 사이트 식별 불가 | 정적 감지 → `trigger_unavailable:` |
| Quartz 버전 차이 | `quartz_fire` 실패 | 공개 메서드만 리플렉션. 2.3.2 필수, 2.5.x는 캐시에 있으면 selftest |
| 정적 `SCHED_NAME` 오판 | nudge 0행 | 준비 신호 ④가 세 값 행을 기다리므로 시한 초과 + 실제 값 진단 |
| 비 Boot 크론 재정의의 발화 놓침 | 재정의 테스트 flaky | `fire_lead_s` 설정, ready-too-close 진단, best-effort 한계 명시(2차와 같음) |
| JDBC nudge와 원래 발화 경쟁 | 이중 실행 | §8.2 가드, best-effort 지위 유지 |
| E2E 시간 예산 초과 | REQ-596 | 케이스별 실측 기록, fixture `observe.window_s = 30` |
| 3a `--all` 2700초 초과 | REQ-592 | L16 축소 task를 회귀 게이트 전에 둔다(§13) |

## 17. 3-벤더 리뷰 반영 내역 (1라운드, 2026-10-22)

S = Claude(`design-doc-reviewer`, claude-fable-5-1), G = GPT(`kiro gpt-5.6-sol`), M = Gemini 슬롯(`agy gemini-4-argon-high` 요청, 실제 응답 모델 `gemini-3.1-pro`). 기각 시 근거 한 줄.

| 지적 | 판정 | 반영 |
|---|---|---|
| S-I1 java.base → 부트스트랩 Hook 읽기 간선 누락(critical) | 부분 수용 | 스파이크에서 간선 없이 동작함을 확인했으나(§4.6) 비용이 없으므로 `assureReadEdgeTo` 명시, selftest가 실제 JVM에서 확인(§4.2·§14.2) |
| S-I2 STPE period 치환 단위 | 수용 | `unit = MILLISECONDS` 동반 변경, MINUTES 단위 selftest(§4.1) |
| S-I3 F5 기본 `SCHED_NAME`(`DefaultQuartzScheduler`) | 수용 | §5.2 분기 규칙, forms-static `quartz-default-file` |
| S-I4 `configLocation` 누락 | 수용 | §5.1 병합 순서, archive fixture를 `configLocation`으로 |
| S-I5 start-먼저 순서 | 수용 | agent가 `scheduleJob`·`addJob` 종료에서도 발화(§4.1), java-quartz heartbeat가 start-먼저 |
| S-I6 `tablePrefix` 비기본 | 수용 | `trigger_unavailable:`(§1.5·§5.1), forms-static `quartz-prefix` |
| S-I7 사이트 줄 정의·람다 등록 | 수용 | 줄 = 메서드 이름 토큰 줄(§4.3), 람다 안 등록 미지원 |
| S-I8 F3 `log_literal` 조건·기대 readiness | 수용 | ⑤에 컨텍스트 생성 포함, fixture 표에 readiness 기대값 |
| S-I9 `firstFireLead` 30초 고정 | 수용 | `fire_lead_s` 설정(기본 30), ready-too-close 진단(§7.1·§7.2) |
| S-I10 `startup_signal` 호출자 | 수용 | §6.1 정정, `docs/batch-forms.md` 갱신 대상 |
| S-I11 agent 실패 문구 불일치 | 수용 | §4.2·§11.3 런타임별 문구 |
| S-I12 Boot F7 applied 시한 | 수용 | `Started` + 10초(§4.3) |
| S-I13 fixture 공백(`SchedulingConfigurer` 설정값·`Environment.getProperty`·`local_override`) | 수용 | `MetricsConfig`, forms-static `quartz-local-override` |
| S-I14 env 미상속 fail closed·E-16 | 수용 | `test.scheduled.forms=required` 표식(§8.1), 사전 검사(§10) |
| S-I15 `--spring.datasource.url` 비 Boot 부착 | 수용 | §7.2-2, §8.1 role 주입 |
| S-I16 cfg가 원자 교체 디렉터리 안 | 수용 | `bbtg-agent-cfg/<tid>.properties` 분리, 파일 하나만 마운트(§4.3) |
| S-I17, G-I13, M-I1 경로 오기 | 수용 | `common_lib/run_resources.py`, 어댑터 파일 목록 정정(§1.1·§3.1) |
| S-I18 selftest 시간 | 수용 | JVM 2회 묶음, 시한 실측 후 표 등록(§14.2) |
| S-I19 agent 설정 문자 집합 정적 검사 | 수용 | `trigger_unavailable:`("agent config charset")(§4.4) |
| G-I1 다중 스케줄러 식별 | 수용 | `name = <SCHED_NAME>/<group>.<name>`, `file_stem`·`pascal_name`에 스케줄러 이름, agent `quartz.sched`(§5.1·§4.3) |
| G-I2 사이트 순번 하류 전파 | 수용 | 정본 식별자·선택자·`file_stem`·`pascal_name` 저장, 하류는 재조합 금지(§5.3·§11.1) |
| G-I3 PostgreSQL `lock` 미설계 | 기각(범위 명시) | 4a E-7이 비 Boot를 MySQL/MariaDB로 한정했고 4b는 넓히지 않는다. §1.3 결정·REQ-540(b) 역전파로 명시 |
| G-I4 start 뒤 pause 경쟁 | 수용 | 대상 원래 트리거 pause를 start 진입으로(§4.1) |
| G-I5 Timer 실패 공허 green | 수용 | B를 2초 주기로 당기고 대조군 필수, 부호 보존(§8.6) |
| G-I6 DataSource 컴포넌트 | 수용 | `isolation.components`, 전부 재정의 가능할 때만 `db_per_test`(§5.1) |
| G-I7 readiness–nudge 경쟁 | 수용 | 원래 발화 가드 + best-effort 지위(§8.2) |
| G-I8 `lock` 키 미정의 | 수용 | `@ResourceLock("bbtg.wiremock.host:<host>:<port>")`, R-F3(b)(§6.3·§11.2) |
| G-I9 `assertFiredNear` 기준 시각 | 수용 | 구간 단언 `assertFiredWithin`(§8.5) |
| G-I10 readiness 설정 파일 스키마·원자성 | 수용 | 스키마·CLI·`os.replace`·손상 거부(§7.1). 프로세스 간 잠금은 inspect가 단일 프로세스로 쓰는 파일이라 원자 교체로 충분 |
| G-I11 agent 스레드 안전 | 수용 | 불변 설정 + 동시 자료구조, 동작 의미, 16스레드 selftest(§4.2) |
| G-I12 `SimpleTrigger` 경로 | 수용 | §8.4 표에 설정값 시작 지연(재정의)·하드코딩(agent) 행 |
| M-I2 상주형 `main` 결정 | 수용 | `resident_main`(§5.5) |
| M-I3 nudge 시그니처·재시도 규칙 | 수용 | 오버로드 표, 0행 재시도·>1 즉시 실패(§8.2) |
| M-I4 schedule 키가 `overrides[]`에 없음 | 수용 | 역할 `schedule`·`cohabitant_schedule`, Boot 전용 인자 배제(§8.1) |
| M-I5 `scheduled-inject` 무조건 빌드·비 Boot Quartz DDL | 수용 | 조건부 빌드(§10), `detect_quartz` 비 Boot(§6.2) |
| M-I6 `startResident` `fireAt` | 수용 | §7.2-2 |
| M-I7 shared_schema 모드 경합 | 기각 | 4b 비 Boot 상주형은 테스트별 새 스키마(`db_per_test`)만 쓴다. 공유 스키마 모드가 없다(§6.2) |
| M-I8 선택자·클래스명 규칙 충돌 | 수용 | G-I2와 같이 처리(`@<k>` 선택자, 정규식, `pascal_name` 저장값) |
| M-I9 F8 출처 역추적 | 수용 | 대입식 역추적 규칙(§5.3) |
| M-I10 Spring 기본 스케줄러 이름 | 수용(이미 빈 이름 규칙) | 문서 문구를 Spring 우선순위대로 명확히(§5.1). 지적이 인용한 "QuartzScheduler 기본값(F3)" 문장은 이 문서에 없었다 |
| M-I11 overlay 경로·마운트 | 수용(명확화) | §6.2에 호스트·컨테이너 경로 명시. 지적이 인용한 `./bbtg-override` 마운트 문장은 이 문서에 없었다 |
| M-I12 `--test-classes` 다중 클래스 | 기각 | 이 문서에 없는 항목(이월 표에 해당 행 없음)을 인용했다 |

## 18. 구현 단계 정오표 (Task 21 문서 동기화, 2026-10-23)

구현 중 원장(`progress.md` Ruling)·리뷰 수정으로 바뀐 규칙을 이 문서 본문에 반영했다. REQ-ID 변경은 없다.

| # | 위치 | 변경 |
|---|---|---|
| E-1 | §4.3·§4.4 | F6c 대상 + agent 전용 F7 동거 → `injection.mode = agent`, `InvokeLauncher`가 주입 실행에 agent 부착, batch-map 읽기 fail closed 조건 |
| E-2 | §7.2 | 준비 시한 메시지에 덤프 구간(최대 400줄) 추가, `note: SUT ready (…)` 줄 |
| E-3 | §8.5 | 런처 소유 `override not effective: only N of M effects …`(조건: 1 ≤ 관측 < min, min ≥ 2, 주기 재정의 있음) |
| E-4 | §9.1·§9.2 | F6a 루프 = F6c 대상 동거, 효과 0 단언 제외(무력화 불가 동거와 테이블 공유), 동거 cron 가드가 `cohabitants_uncontrolled` 건너뜀, 주입 경로 무력화, forms-mixed `AuditPoller` |
| E-5 | §14.1 | 동거 크론 기본값 settle `0/5`, ledger `0/1`(창 안 발화) |
| E-6 | §14.3 | F11이 f10·f2·f6a 포함 drift 검사 + 프로브 기록 시드, 수치 단일 출처 `tests/expected_counts.py`, L16 `--skip-unit` |
| E-7 | `docs/batch-forms.md`(비 Boot 설정 주입)·구현(`config_sources.py`·`ScheduledLauncher.java`) | env 금지 목록에 이름 `GLIBC_TUNABLES`·접두 `MALLOC_` 추가(Task 21 사전 단계, Python·Java 동일) |
| E-8 | §4.2·§11.3·§12 | 설치 뒤 agent 오류 신호를 런처가 보고 실패(suppress·pause 전용 포함), `InvokeLauncher` agent 설정 삭제 실패는 경고 + `leak:true`(최종 리뷰 #1·#2) |
| E-9 | §4.3·§4.4 | 같은 (class, method, line) 사이트 중복 → agent premain fail closed + 정적 `trigger_unavailable:`; 줄 정보·람다 한계는 F7·F8 대상·Executor/Timer 동거에만(최종 리뷰 #6, Task 21 리뷰 Minor #2) |
| E-10 | `docs/batch-forms.md`·구현 | env 금지 목록에 접두 `AWS_`·`GOOGLE_`·`AZURE_`·`RES_`, 이름 `LOCALDOMAIN`·`HOSTALIASES`·`PERL5OPT`·`RUBYOPT`·`ZDOTDIR` 추가; 2차 `QuartzMeta` 오버로드도 테이블 접두를 식별자 형식으로 검사(최종 리뷰 #5·#8) |
