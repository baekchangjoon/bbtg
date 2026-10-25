# 배치 실행 형태 확장 4c — 순수 Java `main` 크론(F9) + 시계 이동 설계

> 상위 계약: `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(REQ-501~596). 선행 단계: 4a spec `2026-10-20-batch-forms-4a-design.md`(§18 정오표 포함), 4b spec `2026-10-22-batch-forms-4b-design.md`(§18 정오표 포함). 이 문서는 4b 위에 쌓이며, 4b와 충돌하면 이 문서가 4c 범위 안에서 우선한다.
> 사용자 결정(2026-10-24): 시계 이동 수단 = **agent 호출 치환**(libfaketime 아님). 나머지 결정은 위임(추천대로 진행, E2E까지 완료 후 보고, PR·머지는 따로 질문).
> 근거 스파이크: `.superpowers/sdd/2026-10-24-batch-forms-4c/spike/`(gitignore, 재현 스크립트 `build.sh`·`q1.sh`·`q2.sh`·`bench.sh`). 요약은 부록 A. 3-벤더 리뷰 반영은 §17.

## 1. 목표와 범위

### 1.1 목표
- 순수 Java `main`이 크론으로 작업을 돌리는 앱(F9)을 SUT 소스 수정 없이 블랙박스 테스트한다.
  - cron-utils(`ExecutionTime.forCron`)·cron4j(`Scheduler.schedule`)·자체 시각 비교 루프(`hand_rolled`)·외부 OS cron이 부르는 1회 실행형 `main`(`one_shot`).
- 하드코딩된 크론·시각도 W_R 안에 1회 실행한다(크론 라이브러리 = agent 가로채기, 자체 루프 리터럴 시각 = agent 시계 이동).
- 4c가 끝나면 요구사항 매트릭스가 대상 기준 100% green(45/45)이다.

### 1.2 4c 대상 REQ
| REQ | 4c 범위 |
|---|---|
| REQ-516 | F9 탐지 전체 (a)~(e) + 역전파 (f) |
| REQ-534 | F9 트리거 전체 (a)~(e) |
| REQ-537 (Should) | 자체 루프 하드코딩 시각 실행 + 원복 |
| REQ-502 (c) | Spring `CronExpression` 자체 계산 루프 → `form == "unknown"` + `form_unknown:` |
| REQ-505 | kind `cron_main`(상주·1회 실행형 공통) |
| REQ-536 (d) | F9 작업 예외 시 루프 지속 여부 |
| REQ-552 (b) | 시계 이동 해제 검사 |
| REQ-571 | `examples/forms/f9` |
| (역전파) REQ-540 | 1회 실행형 F9의 격리 예외(§8.2) |
| (문서) REQ-570 | README F9 행 = 지원, 버전 1.8.0, 수치·fixture 표 |

### 1.3 범위 밖
- `CronExpression`(Spring) 자체 계산 루프의 실행 지원 — 분류(`unknown`)만 한다(REQ-502c).
- cron4j `scheduleFile`·`addTaskCollector`, cron-utils `CompositeExecutionTime`, Joda-Time·앱 범위 밖 클래스에서 읽는 시각 — `trigger_unavailable:`(§4.3).
- 리플렉션·`MethodHandle` 조회로 얻은 시각 API — 치환하지 않는다(효과 없으면 §7.6 실패 문구).
- F9 Boot·Spring 런타임 실행 — F9 실행 지원은 `runtime == plain`만이다. Spring 런타임에서는 `CronExpression` 루프의 `unknown` 분류만 한다(§4.1).
- 빌드·DB: F9 실행은 4a·4b 비 Boot와 같이 Maven 단일 모듈 + MySQL/MariaDB만이다(`forms.SUPPORTED_BUILDS`·`SUPPORTED_DIALECTS`). 밖이면 기존 scope 사유(F2 전용 문구를 일반화해 F9에도 적용).
- 크론 라이브러리 버전: 실측한 cron4j 2.2.5, cron-utils 9.2.0·9.2.1만(§5.4). 밖이면 `trigger_unavailable:`.

### 1.4 4b에서 이월된 정리 항목
- "F9 동점 패턴 drift"(4b spec §13): 비 Boot 컨텍스트 생성 패턴 `registry.py` `_NONBOOT_CTX`(`GenericApplicationContext` 포함)와 `spring.py` `_CTX_NEW`(미포함)의 불일치를 정리한다(§3.5). 외부 관측 행위는 바뀌지 않으며 골든(`tests/forms_golden.py`)이 그대로여야 한다.

## 2. 핵심 결정 요약
| # | 결정 | 근거 |
|---|---|---|
| D1 | F9 = kind `cron_main` 하나, `scheduler ∈ {cron-utils, cron4j, hand_rolled, one_shot}`, lifecycle은 엔트리별(`one_shot`만 `terminating`) | REQ-505a·516d. (kind, runtime) → form 매핑은 유일하게 유지하고 lifecycle만 엔트리가 정한다(§3.1) |
| D2 | 상주형 F9 = scheduled 경로(`ScheduledLauncher`, `*ScheduledBlackBoxTest`, `scheduled` 서비스), 1회 실행형 = batch 경로(`BatchLauncher` plain 모드, `*BatchBlackBoxTest`, `batch` 서비스) | 4a 결정 "종료형→batch 스킬, 상주형→scheduled 스킬" |
| D3 | 크론 라이브러리 하드코딩 = agent 신규 액션 4종(`cron4j_fire`·`cron4j_suppress`·`cronutils_fire`·`cronutils_suppress`) | 스파이크 Q2·Q3, 4b B-1 "병행"의 연장 |
| D4 | 자체 루프 리터럴 시각 = agent `clock` 치환(앱 범위 클래스의 시각 API 호출만), 원복 = 프로세스 종료 | 사용자 결정, 스파이크 Q1 |
| D5 | 설정값 크론·시각 = 재정의(4b 채널). 크론 값은 공백을 담으므로 `jvm_sysprop` 금지(4b Ruling 유지) | REQ-534a·c |
| D6 | 1회 실행형 격리 = DB effects가 있으면 테스트별 DB 스키마, HTTP는 WireMock `/t/<tid>/`; 판정 = 종료 코드 + 스키마 효과 + 요청 수(Batch 메타 미사용) | REQ-534d. 1회 실행형 `main`은 tid를 전할 파라미터 채널이 없어 REQ-540(a)의 공유 DB + `bbtg.tid` 상관을 쓸 수 없다 → REQ-540 역전파 |
| D7 | 분 단위 크론·시각(unix 5필드·cron4j·`HH:mm`)의 1회 발화 시각 = `ceilToMinute(now + lead)`, `fireAt` = 그 분 경계, 관측 창 = 공식(§6.3) | 초 필드가 없어 최대 59초 늦게 발화한다 |
| D8 | 시계 이동은 같은 앱의 시각 기반 동거가 모두 무력화되거나 시각 무관일 때만 허용, 아니면 `coexisting_conflict:` | 치환은 범위 안 모든 클래스에 걸려 동거 루프도 같은 이동 시각을 본다 |

## 3. 분류 레지스트리

### 3.1 `forms.py`
- 등록: `FORMS["F9"] = Form("cron_main", "per_entry", "scheduled", ("plain",), _F9_SIGNALS)` (실제 시그니처 `Form(kind, lifecycle, family, runtimes, signals)`).
- `lifecycle="per_entry"`는 새 값이다.
  - `annotate`는 이 form에서 엔트리의 `lifecycle` 필드(탐지기가 `resident` 또는 `terminating`으로 기록)를 그대로 두고, 값이 없거나 다른 값이면 `form_unknown: cron_main entry without lifecycle`로 바꾼다(fail closed).
  - `signal_patterns(runtime, lifecycle)`의 lifecycle 필터는 `per_entry` form을 양쪽(`resident`·`terminating`) 모두에 통과시킨다. selftest로 고정.
- `_F9_SIGNALS`는 라이브러리 토큰만 둔다: `com.cronutils.model.time.ExecutionTime`·`it.sauronsoftware.cron4j.Scheduler`(레지스트리 리터럴, lint `FORMS_TARGETS`). `hand_rolled`·`one_shot`은 흔한 시각 API·`main`을 신호로 쓰지 않는다. prepare-test-env는 이 두 scheduler의 서비스 렌더링을 신호 대신 **탐지 결과**로 결정한다: prepare-test-env가 이미 만드는 `scan_project` 결과로 `detect_cron_main.rows(project)`를 프로세스 안에서 불러, 상주형 F9 엔트리가 있으면 `scheduled` 서비스, 1회 실행형이 있으면 `batch` 서비스를 렌더링한다(batch-map 파일을 읽지 않으므로 파이프라인 순서 prepare → analyze가 그대로다). selftest가 신호 없는 세 앱(`hand-rolled`·`hand-rolled-config`·`one-shot`)의 서비스 렌더링을 고정한다. `tests/forms-static/plain-java`의 prepare-test-env 산출은 불변이다(selftest).
- 라우팅: kind 집합 대신 엔트리 술어를 쓴다.
  - `forms.is_resident(entry)` = `entry.lifecycle == "resident"`, `forms.is_terminating_nonboot(entry)` = `entry.lifecycle == "terminating" and entry.runtime != "boot"`.
  - 기존 form은 lifecycle이 고정이라 술어 결과가 지금 상수 판정과 같다(골든 불변). 상수 `RESIDENT_KINDS`·`TERMINATING_NONBOOT_KINDS`는 하위 호환으로 남기고 값은 바꾸지 않는다(lifecycle `resident`·`terminating` 필터라 `per_entry`인 `cron_main`이 들어가지 않는다). 반면 family 필터인 `kinds_of("scheduled")`와 `ALL_KINDS`에는 `cron_main`이 들어간다 — `common_lib/selftest.py`의 `kinds_of('scheduled')` 단언을 갱신하고, plan-tests `SCHEDULED_KINDS` 게이트가 `cron_main`을 통과시킨 뒤 §11의 lifecycle·모드 검사가 걸러낸다.
  - 술어로 바꾸는 사용처(전수): `run-batch-job/cli.py` `terminating_nonboot`·`resident_nonboot`, `run-batch-job/probe_forms.py` 프로브 대상 수집, `run-scheduled-job/cli.py` `resident_nonboot_maps`·`unsupported_test_errors(kinds=…)` 호출(→ `pred=` 인자), `inspect-batch/detect_resident.py` `apply_blocking`, `prepare-test-env/cli.py` `nonboot_resident`·`nonboot` 게이트, plan-tests `SCHEDULED_KINDS` 사용 지점(§11), `run-batch-job/selftest.py`의 `RESIDENT_KINDS` 사용(값 불변이라 수정 없음, 목록에만 기재). 구현 task가 `grep -rn "RESIDENT_KINDS\|TERMINATING_NONBOOT_KINDS\|kinds_of(" skills`로 다시 전수 확인하고, 남은 사용처가 kind만으로 충분한 이유를 주석으로 적는다.
- 사유 접두는 새로 만들지 않는다: `trigger_unavailable:`·`form_unknown:`·`coexisting_conflict:`·`override_unverified:`·`jdbc_url_hardcoded:`·`config_source_dynamic:`.

### 3.2 엔트리 필드(batch-map)
4b `detect_executor._build`(`executor_task`)와 같은 공통 필드를 모두 갖는다: `source_file`, `start_method`(`{class, method}` = 작업 메서드), `launch.runtime_main`(기동 `main` FQN), `overrides`, `effects`, `observe`, `cohabitants`, `cohabitants_uncontrolled`, `injection`, `isolation`, `parallel_safety`, `external_calls`, `readiness`, `name`·`file_stem`·`pascal_name`. 추가 필드:
```json
{ "kind": "cron_main", "form": "F9", "runtime": "plain", "lifecycle": "resident",
  "scheduler": "cron-utils",
  "cron":  { "dialect": "unix|quartz|spring|cron4j", "expr": "0 2 * * *", "zone": "UTC",
             "source": {"kind": "literal"} | {"kind": "<config kind>", "key": "...", "default": "...", "via": "overlay_file|env"} },
  "clock": { "target": "02:00", "granularity": "minute|second", "compare": "equals|window|after",
             "zone": "UTC", "scope": ["com.example.hr"], "loop_sleep_ms": 1000, "source": {...} },
  "job":   { "class": "...", "method": "...", "site": {"class": "...", "method": "...", "line": 31},
             "exception_handling": "caught|propagates|unknown" },
  "trigger": { "kind": "<§6.1>", "overrides": [...] },
  "agent": { "sites": [...], "quartz": [], "clock": {"scope": [...], "target": "02:00", "zone": "UTC", "lead_ms": 30000} | null },
  "exit_code": { "mapping": {...} } }
```
- `cron`은 `cron-utils`·`cron4j`만, `clock`은 `hand_rolled`만, `exit_code`는 `one_shot`만 가진다.
- 이름 규칙: `<main FQN>#<job method>@<k>`(k = 같은 `main` 안 등록 순서, 0부터). `file_stem`·`pascal_name`은 4b 규칙대로 저장하고 재계산하지 않는다.

### 3.3 kind 소비자
- `entry_point.load_batch_map`에 `cron_main` 분기: `StartMethod(start_method.class, start_method.method, role)`, role = 상주형 `resident`, 1회 실행형 `runner`(기존 어휘 재사용, `EntryPoint.kind`·`StartMethod.role` 어휘 주석 갱신).
- 선택자 `--entry "cron <main FQN>#<method>@<k>"`를 derive-test-data·scan-test-assets·dependency-map·plan-tests·troubleshoot-failures·`commands/create.md`에 추가한다(4b `executor` 선택자와 같은 형식, `EXECUTOR_SELECTOR_RE` 옆에 `CRON_SELECTOR_RE`). `forms_golden.FLAG_BY_KIND`에 `cron_main → --cron-main`.
- inspect-batch `--cron-main` 플래그와 `--list`의 `cron_main` 행(개수 > 0일 때만 kinds 요약에 표시 — `LIST_BASE_KINDS` 불변).

### 3.4 fixture 계수
- `tests/java-cron-main/`은 fixture 하나(하위 앱 7개)로 센다. README KO/EN fixture 표에 한 행으로 추가하고 하위 앱을 괄호로 나열한다. E2E-F12가 `README fixture 표 행 − {inspect-stack, validate-fixtures}`(하네스 밖 디렉터리)와 `tests/run_tests.py` `FIXTURES` 키 `− {golden}`(README 표에 없는 내부 골든 묶음)이 같은지 단언한다(신규 단언, 제외 집합은 `tests/expected_counts.py` `README_FIXTURE_EXCLUDES`·`FIXTURE_KEY_EXCLUDES` 상수). KO·EN 표 모두 검사한다.

### 3.5 동점 패턴 정리(이월)
- `runtime_adapters/patterns.py`에 `BOOT_RUN`(`boot.py` `_RUN`, Boot 기동 — 별개 개념이라 그대로 옮김)과 단일 `NONBOOT_CTX_NEW`(비 Boot 컨텍스트 생성)를 두고 `boot.py`·`spring.py`·`registry.py`가 import한다. `GenericApplicationContext`는 **포함**한다(현재 `registry` 판정 쪽 동작을 정본으로, `spring.py` 점수 판정이 따라옴). selftest가 사용처의 패턴 객체 동일성을 단언하고, `forms_golden.py` 전체가 diff 없이 통과해야 하며 diff가 나면 그 fixture와 변화를 §18 정오표에 기록한다.

## 4. 탐지(`skills/inspect-batch/detect_cron_main.py`, 신규)

### 4.1 대상 선정
- **plain 런타임**: `project.mains` 전체와 도달 범위(`main` 본문 + 같은 클래스 메서드 3단계 + 정적 헬퍼, 4b effects 깊이 규칙)에서 §4.2 패턴 사이트를 먼저 찾는다. 각 사이트에 대해 4b `detect_executor`처럼 합성 엔트리(`{"task": {"site": {class, method}}}`)로 `PlainJava17Adapter.resident_main(project, entry)`를 불러 기동 `main`을 정한다. 없으면 `trigger_unavailable: no main starts this scheduler`, 같은 사이트를 여는 `main`이 둘 이상이면(`AmbiguousMain`) `runtime_unknown:`. `hand_rolled`·`one_shot`은 사이트가 `main` 자신이다.
- 한 `main`에 F5·F8 등록과 F9 패턴이 함께 있으면 각자 엔트리를 만들고 서로 동거로 기록한다.
- 라이브러리 사이트(cron-utils·cron4j)는 등록·대기 메서드가 `main` 자신이거나 `main`이 직접 부르는 같은 클래스 메서드일 때만 지원한다(`resident_main`의 1단계 해석과 같음). 3단계 도달 범위는 작업 본문 effects와 `hand_rolled`·`one_shot` 판정에만 쓴다. 더 깊은 사이트는 `trigger_unavailable: no main starts this scheduler`.
- **spring 런타임**: `CronExpression` 인식기만 돈다. spring-context 의존이 있으면 `Spring6Adapter`가 runtime을 `spring`으로 정하므로(`PlainJava17Adapter.matches`는 `org.springframework`가 있으면 None), `Spring6Adapter` 경로의 `main` 스캔에 이 인식기를 연결한다. 결과는 `runtime = "spring"`, `form = "unknown"`, `form_unknown: spring CronExpression self-scheduling loop`인 엔트리 1개(`generation: unsupported`). `--list`에 그 행이 나와 rc 0이다.

### 4.2 패턴(닫힌 집합, 요구사항 부록 C)
| scheduler | 인식 패턴 | 기록 |
|---|---|---|
| `cron-utils` | `ExecutionTime.forCron(<parser>.parse(<expr>))`로 얻은 값에 대해 루프 안에서 `timeToNextExecution(..)` 또는 `nextExecution(..)` → 대기(`Thread.sleep`·`TimeUnit.*.sleep`) → 작업 호출. `CronDefinitionBuilder.instanceDefinitionFor(CronType.X)`로 방언 결정 | `cron.dialect`(UNIX→`unix`, QUARTZ→`quartz`, SPRING→`spring`, CRON4J→`cron4j`), `cron.expr`, `job`, `job.site` = 대기 직전 ttn/nextExecution 호출 지점 |
| `cron4j` | `new Scheduler()` → `schedule(<pattern>, <Runnable 또는 Task>)` → `start()` | `cron.dialect = "cron4j"`, `cron.expr`, `job`(Runnable `run`·Task `execute`), `job.site` = `schedule` 호출 지점 |
| `hand_rolled` | `main` 안 무한 루프(`while(true)`·`for(;;)`)가 현재 시각(`LocalTime/LocalDateTime/ZonedDateTime/Instant.now`, `System.currentTimeMillis`, `Calendar.getInstance`, `new Date()`)을 목표 시각과 비교해 작업 호출 | `clock.target`(`HH:mm` 또는 `HH:mm:ss`), `clock.granularity`, `clock.compare`(`equals` = 같음 비교·필드 같음, `window` = `isAfter(t) && isBefore(t+d)`류, `after` = `!isBefore(t)`·`compareTo ≥ 0`), `clock.loop_sleep_ms`(`trace_java_expr`로 sleep 인자 추적, 실패하면 `unknown`), `clock.source`, `clock.scope` |
| `one_shot` | 루프·스케줄러 없이 `main`이 작업을 호출하고 끝남(정상 반환 또는 `System.exit(n)`), 그리고 도달 범위 effects(DB 쓰기·HTTP 호출) ≥ 1 | `lifecycle = "terminating"`, `exit_code.mapping`(`System.exit` 리터럴·정상 반환 0·잡히지 않은 예외 1) |
| (unknown, spring) | Spring `CronExpression.parse(..).next(..)`로 다음 시각을 직접 계산하는 루프 | §4.1 spring 런타임 |
- effects가 0인 `main`은 F9가 아니다. `tests/forms-static/plain-java/src/main/java/com/example/st/Tool.java`(출력만 함)는 계속 "배치 진입점 없음"(rc 2) 음성이다.
- 목표 시각·크론·sleep의 출처는 `config_sources.trace_java_expr`로 추적한다. 리터럴이면 `source.kind = "literal"`, 설정이면 키·기본값·채널(§6.2). 대상 값 추적 실패는 `config_source_dynamic: cron/clock source not statically resolvable`.
- `job.exception_handling`: 작업 호출이 루프 안 `try { … } catch (Exception|RuntimeException|Throwable …)`로 감싸이면 `caught`, 감싸이지 않고 `main`이 `throws`로 전파하면 `propagates`, 그 밖은 `unknown`. cron4j는 라이브러리가 예외를 잡으므로 항상 `caught`.
- effects는 기존 `detect_resident._effects`를 작업 본문에 적용한다(4b와 같은 깊이).

### 4.3 판정 사유(엔트리 `generation: unsupported`)
- cron4j `scheduleFile`·`addTaskCollector`, cron-utils `CompositeExecutionTime`, cron-utils 식이 동적 조립이고 설정 추적도 안 됨 → `trigger_unavailable:`.
- `hand_rolled` 리터럴 비교인데 시각 읽기가 앱 범위(§7.2) 밖 클래스에서 일어남 → `trigger_unavailable: clock read outside app scope (<class>)`.
- `hand_rolled` `compare == equals`이고 `loop_sleep_ms ≥` 비교 창(`minute` 60000, `second` 1000) 또는 `loop_sleep_ms == unknown` → `trigger_unavailable: clock poll interval ≥ comparison window`(§7.3).
- agent 사이트가 필요한데 `-g:none` 컴파일·람다 안 등록 → 4b 규칙대로 `trigger_unavailable:`.
- 같은 (식, 호출 지점) 쌍이 둘 이상(공용 헬퍼에서 대상·동거 구분 불가) → `trigger_unavailable: cron-utils site ambiguous (<expr> @ <site>)`.
- 크론 라이브러리 버전이 §5.4 목록 밖 → `trigger_unavailable: cron library version <v> not supported`.

## 5. 즉시 실행·무력화 agent 확장

### 5.1 신규 액션
| 액션 | 가로채는 곳 | 동작 | 식별 |
|---|---|---|---|
| `cron4j_fire` | `it.sauronsoftware.cron4j.Scheduler.schedule(SchedulingPattern, Task)` 종료 + `Scheduler.start()` 종료 | 일치하는 등록의 Task를 그 Scheduler의 대기열에 넣고 `start()` 종료 시(이미 시작됐으면 등록 즉시) `launch(task)` 1회. 원래 패턴·id 유지. `period_ms`가 있으면 그 주기로 반복 `launch`(실패 시나리오 전용, §9) | `schedule` 호출 지점(StackWalker 첫 비라이브러리 프레임 = class#method:line) + 패턴 원문 |
| `cron4j_suppress` | `schedule` 진입 | Task를 no-op `RunnableTask`로 바꿔 등록(패턴 유지). `deschedule`은 쓰지 않는다(스파이크: NPE·JVM 미종료) | 위와 같음 |
| `cronutils_fire` | `ExecutionTime.forCron` 종료(인스턴스 ↔ 식 매핑) + `SingleExecutionTime.timeToNextExecution`·`nextExecution` 종료 | 일치하는 (식, 호출 지점)의 첫 호출만 `lead_ms` 뒤를 돌려주고 이후는 원래 계산. `period_ms`가 있으면 매 호출 `period_ms` | (식 원문 공백 정규화, ttn/nextExecution 호출 지점) |
| `cronutils_suppress` | 위와 같음 | 매 호출 36500일 | 위와 같음 |
- **동시성**: cron4j 대기열은 Scheduler 인스턴스별 `ConcurrentLinkedQueue` + `AtomicBoolean started`로, `schedule`과 `start`가 겹쳐도 "started 확인 → 넣기"와 "start 종료 → 비우기"가 한 작업을 잃거나 두 번 발사하지 않도록 넣기 뒤 started를 다시 확인해 직접 `launch`한다(작업별 `AtomicBoolean launched` CAS로 정확히 1회). cron-utils 첫 호출 판정은 (식, 호출 지점)별 `AtomicBoolean` CAS다. selftest(동시 등록·시작 100회 반복, 동시 ttn 호출 8스레드)가 잃음 0·중복 0을 단언한다.
- cron4j `RunnableTask`가 package-private이라 `setAccessible`을 쓴다(격리 로더 안, 대상 클래스 한정).

### 5.2 agent 계획 스키마(Python `agent_plan.plan`)
- `{"sites": [...], "quartz": [...], "clock": {"scope": [...], "target": "...", "zone": "...", "lead_ms": n} | null}`.
- `plan()`에 `cron_main` 분기: cron-utils·cron4j hardcoded 대상은 `*_fire` 사이트, 같은 앱의 cron-utils·cron4j 동거는 `*_suppress` 사이트, `clock.hardcoded` 대상은 `clock` 블록. 셋 다 비면 None(→ `injection.mode = none`).
- `fires_target(plan)`: `*_fire` 사이트가 대상이면 True. `clock`만 있으면 False — readiness는 `agent_marker`를 고르지 않고 ③~⑤ 중 다른 신호를 쓴다. `BBTG_AGENT clock …` 줄은 readiness 신호가 아니다.
- `ScheduledLauncher.serializeAgent`는 batch-map `agent.clock`에서 `clock.*` 키를 쓴다.

### 5.3 설정 파일(`agent-cfg-dir/<tid>.properties`, version 2)
```
version=2
site.1.id=s1
site.1.class=com.example.cu.ReportMain
site.1.method=loop
site.1.line=31
site.1.action=cronutils_fire
site.1.expr=0 2 * * *
site.1.period_ms=2000
clock.scope=com.example.hr
clock.target=02:00
clock.zone=UTC
clock.lead_ms=30000
```
- 인덱스는 v1과 같이 1부터(`[1-9][0-9]{0,5}`).
- 중복 사이트 규칙: 4b 액션(`fire`·`suppress`)과 cron4j 액션은 (class, method, line)이 같으면 `duplicate site`(4b §18 E-9 그대로). `cronutils_fire`·`cronutils_suppress`는 (class, method, line, expr)가 키다 — 공용 헬퍼가 서로 다른 식 둘을 기다리면 구분 가능하므로 허용하고, 식까지 같은 경우만 `trigger_unavailable: cron-utils site ambiguous`. `AgentConfig.parse`와 `agent_plan.reasons`가 같은 키 규칙을 쓰며, selftest가 공용 헬퍼 + 식 2개 사례를 고정한다.
- 값 문자 집합은 키별이다. 기존 키는 기존 `VALUE_RE`(`[A-Za-z0-9._$#:,-]*`) 그대로. `site.N.expr`만 `EXPR_RE = [0-9A-Za-z*/,?#\- ]{1,120}`, `clock.target`은 `([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?`, `clock.zone`은 `[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*`(밖이면 `agent_plan.reasons`가 `trigger_unavailable: clock zone <z> not representable`). `agent_plan.reasons`의 정적 검사도 키별로 분기한다.
- `version=1` 파일도 계속 읽는다(4b 산출물 호환). `site.N.expr`가 없는 cron 액션, `clock.*` 일부만 있음, `clock.scope`가 `java.`·`javax.`·`jdk.`·`sun.`·`io.bbtg.`·`com.cronutils.`·`it.sauronsoftware.`로 시작 → 파싱 실패 → premain fail closed(`BBTG_AGENT error=…`).
- `AgentConfig.parse`·`agent_plan.serialize`·`ScheduledLauncher.serializeAgent` 3중 parity selftest를 v2로 갱신한다.

### 5.4 라이브러리 버전 판정
- 지원 목록 `common_lib/agent_plan.py` `CRON_LIB_VERSIONS = {"cron4j": ("2.2.5",), "cron-utils": ("9.2.0", "9.2.1")}`. agent selftest가 목록의 각 버전으로 샘플 앱을 돌린다(계약 시험).
- 버전 결정 순서(prepare-test-env, `runtime.json` `cron_libs`에 기록): ① classpath 각 jar 안 `META-INF/maven/<group>/<artifact>/pom.properties`(shaded 실행 jar 포함) ② 의존 jar 파일명 `<artifact>-<ver>.jar` ③ 없으면 `unknown`. inspect-batch는 `runtime.json`이 있으면 그 값을, 없으면 `pom.xml` 선언 버전을 쓰고, `unknown`·목록 밖이면 그 라이브러리를 쓰는 hardcoded 엔트리에 §4.3 사유를 단다(externalized는 agent를 쓰지 않으므로 영향 없음).

### 5.5 신호(4b 형식 유지)
- `BBTG_AGENT applied site=<id> action=<action>`(발사·억제 적용 시, 4b `SiteMatcher` 형식), 실패는 `BBTG_AGENT error=<reason>`.
- 설치: `BBTG_AGENT ready version=<cfg version> sites=<n> clock=<yes|no>`(4b `ready version=1 sites=<n>`의 확장, launcher·readiness 파서는 `version` 값을 보지 않고 줄 접두만 본다 — selftest 고정).
- 시계: 설치 시 `BBTG_AGENT clock action=shift offset_ms=<n> target=<ISO-8601> fire_real_ms=<epoch ms>`(`fire_real_ms` = 이동 시각이 `T`에 닿는 실제 시각 = premain 시각 + `clock.lead_ms`), 첫 치환 호출 1회 `BBTG_AGENT clock first_read class=<FQN>`.
- 오류 줄은 4b 최종 수정대로 모든 launcher 경로에서 즉시 실패(`agent neutralization failed:`).

## 6. 트리거 경로

### 6.1 `trigger.kind`
| scheduler | 출처 | trigger.kind | 수단 | injection.mode |
|---|---|---|---|---|
| cron-utils | 설정 | `cronutils.externalized` | 재정의(1회 발화 크론, §6.3) | none |
| cron-utils | 리터럴 | `cronutils.hardcoded` | `cronutils_fire` | agent |
| cron4j | 설정 | `cron4j.externalized` | 재정의(분 단위 1회 발화 크론) | none |
| cron4j | 리터럴 | `cron4j.hardcoded` | `cron4j_fire` | agent |
| hand_rolled | 설정 | `clock.externalized` | 재정의(목표 시각, §6.3) | none |
| hand_rolled | 리터럴 | `clock.hardcoded` | agent `clock` | agent |
| one_shot | — | `oneshot` | 1회 실행 | none |
- 같은 앱에 무력화할 cron 라이브러리 동거가 있으면 externalized 대상도 `injection.mode = agent`(동거 `*_suppress`만, 4b F6c 규칙과 같음).

### 6.2 재정의 채널
- 4b 채널(`cli_arg`·`jvm_sysprop`·`env`·`overlay_file`)과 env 금지 목록 단일 진입점(`checked_via`)을 그대로 쓴다.
- 크론 값(공백 포함) → `overlay_file` 또는 `env`만. sysprop만 가능하면 `trigger_unavailable: cron key … only via overlay_file or env`(4b Ruling).
- 시각 값(`HH:mm[:ss]`) → 4채널 모두 가능.
- 재정의 실효 검증(REQ-525)은 4b `--probe-forms`를 그대로 쓴다. 상주형 F9 판정 = "재정의한 시각·크론으로 W_R 안 효과 1회". 1회 실행형은 §8.4.

### 6.3 1회 발화 값과 관측 창(launcher)
- 초 단위 방언(quartz·spring, cron-utils의 QUARTZ/SPRING 정의, `HH:mm:ss` 시각): 4b `oneShotCron`/`oneShotQuartzCron`·`fireAt = now + lead` 재사용.
- 분 단위(unix·cron4j·`HH:mm`): `fireAt = ceilToMinute(now + lead)`(초·나노가 0이 아니면 다음 분 경계), 크론 = `m h d M *`(그 `fireAt` 필드), 시각 = `HH:mm`. `sut.fireAt()`은 이 분 경계를 돌려주고 `assertFiredWithin`은 4b 범위 `[fireAt − 1s, fireAt + 30s]`를 그대로 쓴다.
- 재정의 placeholder(탐지기가 `trigger.overrides` 값에 넣음, launcher `buildArgs`가 치환): 기존 `${FIRE_CRON}`(spring 6필드)·`${FIRE_CRON_QUARTZ}`(7필드)에 더해 `${FIRE_CRON_UNIX}` → `oneShotUnixCron(fireAt, zone)` = `m h d M *`(unix·cron4j), `${FIRE_TIME}` → `HH:mm`(granularity minute) 또는 `HH:mm:ss`(second). launcher 규칙: 이 넷 중 하나라도 있으면 `fireAt`을 정한다 — `${FIRE_CRON_UNIX}`와 분 단위 `${FIRE_TIME}`은 `ceilToMinute(now + lead)`, 나머지는 `now + lead`. 한 엔트리에 서로 다른 단위 placeholder가 섞이면 `IllegalArgumentException`(fail closed).
- 분 단위 엔트리의 `observe.window_s = fire_lead_s + 60 + 30`(발화 지연 상한 + 4b 판정 여유). `fire_lead_s` 허용 범위는 4b와 같이 5~300초이므로 창은 95~390초이고, launcher `awaitEffect` 창 검사(`window ≤ observe.window_s`)는 그대로 둔다.
- 같은 값 계산을 `cron_eval.py`와 `CronEval.java`에 두고 `cron_parity_cases.txt`에 lead 5·60·61·300, 분 경계(`:59.999`·`:00.000`), 시·일 넘김 사례를 추가한다.
- 크론 평가기 방언 확장: `CronEval.nextFire`·`cron_eval.next_fire`/`fires_within`에 `unix`·`cron4j`(5필드, 요일 0/7=SUN, cron4j `|` 다중 패턴은 미지원 → `Unsupported`) 추가, `coexistingCrons` sys prop 파서가 `cron_dialect`를 받아 5필드를 허용. parity 표에 발화 시각 행 추가.
- 동거 가드(`guardCoexisting`): agent `*_suppress`로 무력화된 동거는 가드 입력에서 뺀다(새 플래그 `cohabitants[].neutralized_by = "agent"`). 무력화되지 않은 unix·cron4j 동거는 확장된 평가기로 계산한다.
- 타임존: 컨테이너 TZ는 `UTC`로 고정하고(compose `TZ=UTC`), 앱이 `ZoneId.of("…")` 리터럴로 비교하면 그 존으로 계산한다(`cron.zone`·`clock.zone`).

### 6.4 미지원(REQ-534e)
§4.3 사유 외에, 재정의도 agent도 적용할 수 없는 조합(예: 설정 크론인데 채널이 `jvm_sysprop`뿐)은 `trigger_unavailable:`.

## 7. 시계 이동(REQ-537)

### 7.1 메커니즘(스파이크 Q1)
- ByteBuddy `new AgentBuilder.Default(new ByteBuddy().ignore(none()))`로 `clock.scope` 접두 클래스(합성 메서드·람다 본문·중첩/익명 클래스 포함)만 변환한다.
- `MemberSubstitution`으로 다음 호출을 `Hook` 정적 메서드로 바꾼다: `System.currentTimeMillis()`, `Instant/LocalTime/LocalDate/LocalDateTime/ZonedDateTime/OffsetDateTime.now()`와 `now(ZoneId)`, `Clock.systemDefaultZone()/systemUTC()/system(ZoneId)`, `Calendar.getInstance()` 4개 오버로드.
- ASM 방문자로 `new java.util.Date()`(무인자 생성자)와 메서드 참조 indy 핸들(`LocalTime::now`, `Date::new` 등)을 같은 Hook으로 바꾼다.
- Hook 반환값: 무인자 `now()`·`currentTimeMillis`·`new Date()`·`Calendar.getInstance()`는 `Clock.offset(Clock.systemDefaultZone(), OFFSET)` 기반(앱 기본 존 유지), `now(ZoneId)`·`Clock.system(zone)`은 인자 존을 유지하고 같은 OFFSET을 더한다. `clock.zone`은 OFFSET 계산(다음 `target` 도래 시각)에만 쓴다.
- 바뀌지 않는 것: `System.nanoTime`, `Thread.sleep`, JDK·라이브러리 클래스, JDBC 드라이버, DB `CURRENT_TIMESTAMP`, 로그 시각.
- 대형 앱 대책: 변환 전 클래스 바이트 상수 풀에 `java/time/`·`currentTimeMillis`·`java/util/Date`·`java/util/Calendar`가 없으면 ByteBuddy에 넘기지 않는다(사전 필터). selftest가 필터 통과·제외를 고정한다.

### 7.2 범위(`clock.scope`)
- 기본 = 작업 클래스와 `main` 클래스의 패키지. 탐지기는 시각 읽기 호출이 일어나는 클래스가 모두 범위 안인지 확인한다(§4.3).
- 범위 안 다른 코드(같은 패키지의 동거 작업, 앱이 만드는 타임스탬프)도 이동 시각을 본다. 따라서:
  - D8: 같은 앱의 시각 기반 동거(다른 hand_rolled 루프, 무력화되지 않은 cron-utils 루프)가 있으면 대상 엔트리 `coexisting_conflict: clock shift would move cohabitant <name>`.
  - 생성 테스트는 `clock.hardcoded` 케이스에서 앱이 쓴 시각 컬럼을 실제 시각과 비교하지 않는다. 규칙 위치: generate-scheduled-tests SKILL.md 신규 절 "시계 이동 테스트 — 단언 금지 항목"(효과 행 수·값만 단언).

### 7.3 OFFSET 계산(폴링·비교 창·자정 경계)
- `lead_eff = max(clock.lead_ms, loop_sleep_ms + 1000)` — 이동 시각이 창에 들어간 뒤 적어도 한 번의 폴링이 창 안에서 일어나게 한다.
- `OFFSET = T − lead_eff − now`, `T` = `clock.zone` 기준 다음 도래 `target`(분 단위면 `target:00`).
- `compare == equals`: 창 = granularity(분 60초·초 1초). `loop_sleep_ms ≥` 창이면 §4.3에서 이미 미지원.
- `compare ∈ {window, after}`이고 `LocalTime` 비교(날짜 없음)일 때 `T − lead_eff`가 자정을 넘어 전날이면 비교가 즉시 참이 될 수 있다 → `lead_eff = min(lead_eff, T의 하루 중 경과 ms − 1000)`, 그 값이 `loop_sleep_ms + 1000`보다 작아지면 `trigger_unavailable: clock target too close to midnight for poll interval`.
- 역할 분담: `lead_eff`(자정 보정 포함)는 Python(inspect-batch 탐지 시 `agent.clock.lead_ms`로 기록)이 계산하고 batch-map·설정 파일의 `clock.lead_ms`는 이미 `lead_eff`다. agent premain은 `OFFSET = T − clock.lead_ms − now`만 계산한다.
- `fireAt` 기준: launcher의 `now`는 컨테이너 기동 전이라 premain까지의 지연을 포함하지 않으므로, launcher는 `BBTG_AGENT clock action=shift … fire_real_ms=<n>` 줄을 읽어 `fireAt = fire_real_ms`로 정한 뒤 `awaitEffect`에 들어간다. 그 줄이 readiness 시한 안에 없으면 `AssertionError("clock shift not effective: agent shift signal missing")`. 효과가 `[fireAt − 1s, fireAt + 30s]` 밖에서 관측되면 시계 전용 문구 `clock shift fired outside window (fireAt=<..>, observed=<..>)`. Python·Java OFFSET·lead 계산 parity selftest.

### 7.4 원복(REQ-537b)
- 이동 상태는 SUT 프로세스 안에만 있다. 상주형 테스트는 테스트마다 컨테이너를 띄우고(`startResident`) 테스트 끝에 정지·삭제하므로 프로세스 종료가 원복이다.
- agent 설정 파일은 launcher만 쓰고 지운다(4b 규칙, 모든 종료 경로). 다음 테스트는 새 컨테이너·새 설정으로 시작한다.
- E2E-F9가 원복을 독립 관측한다: 시계 이동 테스트 직후 같은 SUT를 agent 없이 띄워 앱이 기동 시 기록하는 하트비트 행의 시각이 실제 시각 ±5분 안인지 단언한다(§12.2).

### 7.5 생성물 정적 검사(REQ-552b 시계 이동)
- 시계 이동은 launcher 소유다. 테스트 소스가 `clock.`·`bbtg.clock` 키나 agent 설정 경로를 직접 다루면 위반 — 4b R-F4를 확장한다("agent 설정·시계 이동 설정은 launcher만 쓴다").
- 해제(프로세스 종료)는 R-F1(try-with-resources·`finally` 정지)이 강제한다.
- check-test-code 양성·음성 fixture: `tests/validate-fixtures/rf4-clock-valid`·`rf4-clock-invalid`.

### 7.6 실효 판정
- 효과 대기 시한이 지났고 효과 0:
  - 로그에 `BBTG_AGENT clock first_read`가 없음 → `AssertionError("clock shift not effective: no app-scope time read (scope=<..>)")`.
  - 있음 → 4b "resident effect not observed" 문구.
- troubleshoot-failures 규칙: `clock shift not effective` → bucket `환경`(기존 범주, scope·탐지 확인 안내).

## 8. 1회 실행형(`one_shot`, REQ-534d)

### 8.1 경로
- prepare-test-env: `batch` 서비스(4a plain 렌더러, 샌드박스 내부 네트워크 유지). 게이트는 탐지 결과(§3.1).
- generate-batch-tests: `*BatchBlackBoxTest`. 템플릿 `TestSchema.java`·`SchemaDb.java`를 generate-scheduled-tests에서 공통 위치(`skills/common_lib/java_templates/`)로 옮기고 두 생성기가 거기서 복사한다(E2E-F11 템플릿 동등성 검사 대상 갱신).
- `BatchLauncher`에 `launchPlainMain(String tid, String entryStem, TestSchema schema, Map<String,String> overrides, Duration timeout)` 추가(§18 R-5 — `entryStem` = batch-map `file_stem`): 스키마 JDBC URL·WireMock `/t/<tid>/`를 역할 재정의로 넣고 컨테이너를 1회 실행, 시한(최대 10분, 기존 `launch`와 같은 상한) 초과 시 강제 종료 + `markLeak` 경로, 실행 기록(run record) 4a 형식. 반환 `Result{exitCode, stdoutTail, stderrTail}`.
- check-test-code BB3(시한 상한)을 `launchPlainMain`에도 적용한다.
- run-batch-job: 술어 `is_terminating_nonboot`로 수집. `TestSchema`용 `test.schema.*` 속성(관리자 자격은 env, 4b 규칙)·스키마 레지스트리 기록·종료 후 스키마 누수 검사를 run-scheduled-job과 같은 방식으로 전달·수행한다(공통 함수로 추출).

### 8.2 격리와 판정
- DB effects(읽기·쓰기)가 있으면: 테스트마다 `TestSchema.create(tid)`(이름 `<test.schema.base>_<tid>`), setup SQL을 그 스키마에 적용, `db_url` 역할 재정의로 그 스키마를 가리킨다. DB effects가 없으면 스키마를 만들지 않는다.
- HTTP effects가 있으면 `base_url` 재정의로 WireMock `/t/<tid>/`(샌드박스 내부 네트워크라 실제 외부로 못 나감).
- 판정: 종료 코드(`exit_code.mapping`) + 스키마 효과(행 수·값) + WireMock 요청 수. Spring Batch 메타 테이블을 보지 않는다(E2E가 SUT 스키마에 `BATCH_` 테이블이 없음을 단언).
- DB effects가 있는데 업무 DataSource URL이 하드코딩이면 `jdbc_url_hardcoded: business datasource URL is hardcoded (…)`, 출처를 정적으로 못 풀면 `config_source_dynamic: …`(4b `entry_reasons`와 같은 사유).

### 8.3 REQ-540 역전파
- REQ-540(a)의 "종료형 비 Spring = 공유 DB + `bbtg.tid`" 규칙에 예외를 둔다: "1회 실행형 F9는 tid를 전할 파라미터 채널이 없으므로 `db_per_test`(테스트별 스키마)를 쓴다". 수용 테스트: E2E-F9 "one_shot isolation = db_per_test; base schema unchanged".

### 8.4 프로브
- `--probe-forms`가 1회 실행형을 프로브 스키마로 한 번 실행하고, 그 스키마에 쓰기 ≥ 1 또는 WireMock `/t/<probe-tid>/` 요청 ≥ 1을 확인한다(effects 종류에 맞는 쪽만 요구). 0이면 `override_unverified: one_shot overrides did not take effect`.
- 프로브 레지스트리(flock)·`entries[<이름>].verified` 규칙은 4a·4b와 같다.

## 9. 실패 관측(REQ-536d)
| scheduler / exception_handling | 실패 케이스 | 대조군 | 관측(단언) |
|---|---|---|---|
| cron4j (항상 caught) | 표식 행 setup → 작업 예외, `cron4j_fire` + `period_ms=2000` | 표식 없음 | 실패 뒤 `3 × period` 동안 다음 시도 기록 ≥ 1(루프 지속) — 대조군과 같은 증가 경향 |
| cron-utils · caught | 같음, `cronutils_fire` + `period_ms=2000` | 같음 | 다음 시도 기록 ≥ 1(지속) |
| cron-utils · propagates | 같음 | 같음 | 첫 시도 뒤 `3 × period` 추가 0 + 컨테이너 종료·종료 코드 ≠ 0(중단) |
| hand_rolled · propagates | 표식 → 1회 발화(재정의 또는 시계 이동) | 표식 없음 | 컨테이너 종료·종료 코드 ≠ 0 = 루프 중단의 직접 증거 |
| hand_rolled · caught | — | — | 반복 발화 수단이 없어 "다음 실행 효과"를 W_R 안에 만들 수 없다 → 실패 케이스를 만들지 않고 plan `notes`에 `failure continuation not observable for hand_rolled caught loop`(REQ-536d 역전파) |
| one_shot | 표식 | 표식 없음 | 종료 코드 ≠ 0, 대상 롤백·오류 행(앱이 쓰면)·외부 호출 수 |
| 어느 것이든 · unknown | — | — | 실패 케이스 없음, `notes`에 사유 |
- 표식·시도 기록 테이블은 4b 규칙(`_MARKER_TABLE_RX`·`_ERROR_TABLE_RX`)을 그대로 쓴다. 시도 기록 테이블이 없는 cron 라이브러리 엔트리는 대상 효과 테이블의 증가로 지속을 본다.

## 10. 동거 작업
- F9 앱 안 동거: cron4j·cron-utils 등록은 `*_suppress`로 무력화(`neutralized_by = "agent"`), 자체 루프는 무력화 불가(4b §9.1 "스케줄러 없는 루프") → 효과가 겹치면 `coexisting_conflict:`, 아니면 `cohabitants_uncontrolled`.
- 다른 형태(F5·F8)와 한 `main`에 섞인 경우: 4b 규칙 그대로, F9 등록도 동거 목록에 들어간다.
- 시계 이동은 D8을 추가로 적용한다.

## 11. plan-tests
- 분기: `--entry-kind scheduled`의 `build_scheduled_plan` kind 분기와 `--entry-kind batch` 경로 **양쪽 앞에** `cron_main` 분기를 둔다. 상주형은 scheduled 모드에서만, 1회 실행형은 batch 모드에서만 `build_cron_main_plan`을 부르고, 모드·lifecycle이 어긋나면 exit 2 + `cron_main lifecycle <x> not plannable with --entry-kind <y>`. batch 모드에서 `_batch_focal`은 `cron_main` 1회 실행형이면 `start_method`를 포컬로 돌려준다. selftest가 두 모드·불일치를 고정한다.
- 상주형 케이스: `cronProperty_<m>`(externalized), `cronAgent_<m>`(hardcoded), `clockProperty_<m>`, `clockShift_<m>`, 실패 `failureContinues_<m>`·`failureStops_<m>`·`failureControl_<m>`(§9).
- 1회 실행형 케이스: `oneShot_<m>`(종료 코드 0 + 효과), `oneShotFailure_<m>`(표식 → 종료 코드·롤백).
- 공통 expected: `trigger_path`, `min_effects`, `window_s`, `override_args` 또는 `agent`(액션·`period_ms`)·`clock`(target·scope·lead_eff), 1회 실행형은 `exit_code`·`isolation`.
- 원래 주기 오염 방지(REQ-533c 취지): `cronAgent_`·`clockShift_`는 증가분 ≥ 1만 단언하고, 원래 주기 > W_R 작업은 E2E가 "창 안 정확히 1회"를 독립 관측한다.

## 12. 테스트 전략(이중 루프)

### 12.1 fixture `tests/java-cron-main/`(fixture 1개, 하위 앱 7개, 각자 Maven 단일 모듈, Java 17)
| 앱 | 내용 | 기대 |
|---|---|---|
| `cron-utils` | `ReportMain`: 설정 크론(`app.properties` `report.cron`, unix) 리포트 작업 + 하드코딩 `0 2 * * *` 정산 작업(예외 전파 루프) + 하드코딩 매분 동거 감사 루프(효과 테이블 다름), 시도 기록·표식 테이블 | `cronutils.externalized`·`cronutils.hardcoded` F9 상주, 동거 `cronutils_suppress` |
| `cron4j` | `Cron4jMain`: 하드코딩 `0 3 * * *` Task + env `PURGE_CRON` 설정 Runnable + 매분 동거 | `cron4j.hardcoded`·`cron4j.externalized` |
| `hand-rolled` | `HrMain`: 리터럴 `LocalTime.of(2,0)` 분 단위 `equals` 비교, `sleep(1000)`, 예외 전파, 기동 하트비트 행 기록(§7.4) | `clock.hardcoded` |
| `hand-rolled-config` | `HrcMain`: `app.properties` `close.time`(`HH:mm`) 설정 시각 비교 루프, 예외는 잡아 오류 행 기록 | `clock.externalized`, 실패 케이스 없음(§9 caught) |
| `one-shot` | `ExportMain`: DB 읽기·쓰기 + HTTP 1회 호출 후 `System.exit(0)`, 표식 시 `System.exit(2)` | F9 `terminating`, `oneshot` |
| `cron-expression` | spring-context 6.x 의존(pom에 `<spring.version>6.x` 속성으로 명시 — `Spring6Adapter._spring6_dep`이 인식하는 형태. BOM 상속만 있는 실제 앱은 `runtime_unknown:`이 되며 그것도 미지원으로 정상) + `CronExpression` 자체 계산 루프 | `runtime == spring`, `form == unknown`, `form_unknown:` |
| `cron-unsupported` | cron4j `scheduleFile` + 앱 범위 밖 유틸 jar에서 시각 읽는 hand_rolled 리터럴 루프 | `trigger_unavailable:` 2행 |
- 앱마다 DB 스키마 SQL과 effects 테이블을 둔다. SUT `src/main/**`는 도구가 고치지 않는다(REQ-535).

### 12.2 E2E(`tests/e2e/forms/run_e2e.py`)
- **E2E-F9**(신규, 예산 = 실측 × 1.5): prepare → infra·agent 빌드 → analyze → generate → run. 단언:
  - cron-utils·cron4j 각 externalized/hardcoded green(REQ-534a·b), 원래 주기 > W_R 하드코딩 작업 창 안 정확히 1회(독립 관측), 동거 효과 0(REQ-542).
  - hand_rolled 설정·리터럴 green(REQ-534c·537a), 시계 원복 독립 관측(REQ-537b, §7.4).
  - one_shot green + 종료 코드 판정 + `BATCH_` 테이블 부재 + 기본 스키마 불변(REQ-534d·540 역전파).
  - 실패/대조군(§9 표의 생성되는 행 전부, REQ-536d).
  - `cron-expression` unknown(REQ-502c), `cron-unsupported` 사유 2행(REQ-534e).
  - 진단 클래스 `ClockNotEffectiveDiagnosticTest`(scope를 일부러 범위 밖으로 둔 batch-map 사본으로 "clock shift not effective" 문구, §7.6).
  - 소스 무수정(REQ-535a), 누수 0(REQ-595a: 컨테이너·프로브 라벨·compose·agent cfg·overlay·테스트 스키마).
- **E2E-F1**: `java-cron-main` 7앱 행(runtime·form·kind·scheduler·lifecycle·trigger.kind·injection.mode·readiness.kind).
- **E2E-F11**: `examples/forms/f9`(상주 cron-utils + 1회 실행형) check-test-code 통과 + plan 일치 + 지원 클래스 = 현재 템플릿.
- **E2E-F12**: README F9 행 `supported`, 1.8.0, 수치, fixture 표 = `FIXTURES`(§3.4).
- 회귀: forms `--all`(≤ 1800초 — 넘으면 그룹 분할 판정을 기록), `--regression`, batch·scheduled·listener(≤ 2700초)·dbjob `--all`, 직렬, 누수 0.

### 12.3 내부 루프
- selftest:
  - common_lib: F9 등록·`per_entry` annotate·`signal_patterns` 통과·술어(기존 form 결과 불변)·agent 계획 v2·키별 문자 집합·OFFSET 계산 parity·버전 판정.
  - inspect-batch: detect_cron_main 패턴별 양성·음성, 사유 표(§4.3) 전부, spring `CronExpression` 행, `plain-java` 음성 유지.
  - run-scheduled-job agent: 액션 4종(샘플 앱 `java -javaagent`, Docker 없음)·동시성 스트레스·시계 치환 13변형·설정 v1/v2·버전 목록 계약 시험.
  - generate-scheduled-tests: `oneShotUnixCron`·`fireAt` 분 경계·창 공식·평가기 unix/cron4j parity·가드의 `neutralized_by` 제외·clock 실패 문구.
  - generate-batch-tests: `launchPlainMain` 시한·강제 종료·`markLeak`·실행 기록(fake docker).
  - plan-tests: 두 모드 분기·불일치 exit 2·케이스 이름·§9 표.
  - check-test-code: R-F4 clock 양성·음성, BB3 `launchPlainMain`.
- 하네스(`tests/run_tests.py`): `java-cron-main` 앱별 `--list`·단일 엔트리·plan·dependency-map·derive-test-data, `plain-java` 음성 유지, `_STATIC_EXPECT`·E2E `STATIC_EXPECT` 불변.
- 골든: `tests/forms_golden.py` 기존 6 fixture diff 0(술어 전환·§3.5 정리 회귀 방지).

## 13. 오류 문구·사유(새것)
| 상황 | 문구/사유 |
|---|---|
| 시계 이동 미적용 | `clock shift not effective: no app-scope time read (scope=<..>)` |
| 시계 이동 신호 없음 | `clock shift not effective: agent shift signal missing` |
| 시계 이동 창 밖 발화 | `clock shift fired outside window (fireAt=<..>, observed=<..>)` |
| 시계 존 표현 불가 | `trigger_unavailable: clock zone <z> not representable` |
| 범위 밖 시각 읽기 | `trigger_unavailable: clock read outside app scope (<class>)` |
| 폴링 간격 ≥ 비교 창 | `trigger_unavailable: clock poll interval ≥ comparison window` |
| 자정 경계 | `trigger_unavailable: clock target too close to midnight for poll interval` |
| cron-utils 사이트 모호 | `trigger_unavailable: cron-utils site ambiguous (<expr> @ <site>)` |
| 라이브러리 버전 | `trigger_unavailable: cron library version <v> not supported` |
| 기동 main 없음 | `trigger_unavailable: no main starts this scheduler` |
| 1회 실행형 프로브 | `override_unverified: one_shot overrides did not take effect` |
| 시계 이동 동거 충돌 | `coexisting_conflict: clock shift would move cohabitant <name>` |
| per_entry lifecycle 누락 | `form_unknown: cron_main entry without lifecycle` |
| plan 모드 불일치 | `cron_main lifecycle <x> not plannable with --entry-kind <y>` (exit 2) |

## 14. 문서·버전
- README KO/EN: F9 행 `supported`(한계: Maven 단일 모듈·MySQL/MariaDB, 분 단위 방언 최대 59초 + lead 대기, 시계 이동은 앱 범위 클래스만·폴링 간격 조건, cron4j 2.2.5·cron-utils 9.2.0~9.2.1, cron4j `scheduleFile` 미지원, `CronExpression` 루프 unknown), agent 설명에 cron 액션·시계 치환, fixture 표에 `java-cron-main`.
- `.claude-plugin/plugin.json` 1.8.0, `tests/expected_counts.py`(하네스 케이스 수·selftest 스위트 수·버전), CI 주석.
- SKILL.md: inspect-batch(`--cron-main`, F9 표), generate-scheduled-tests(cron 액션·clock 테스트 패턴·"시계 이동 테스트 — 단언 금지 항목" 절), generate-batch-tests(one_shot `launchPlainMain`), run-scheduled-job·run-batch-job(F9 라우팅·스키마), check-test-code(R-F4 clock, BB3), troubleshoot-failures(신규 문구), `docs/batch-forms.md`에 F9 worked example.
- 요구사항명세 역전파(§15).

## 15. 요구사항 역전파
- REQ-505 (a): "F9는 `cron_main`(1회 실행형도 같음)이며 lifecycle은 엔트리별(`one_shot`만 terminating)".
- REQ-516: (a)·(b)에 방언 기록, (c)에 비교 방식·폴링 간격 기록, 수용기준 (f) 추가 — "Given cron-utils 식이 동적이거나 (식, 호출 지점)이 모호하거나 라이브러리 버전이 지원 목록 밖, Then `trigger_unavailable:`".
- REQ-502 (c): "`CronExpression` 루프 앱은 spring-context 의존 때문에 `runtime == spring`으로 분류되고 그 엔트리가 `form == unknown`".
- REQ-534 (a): 분 단위 방언은 발화가 분 경계로 밀리고 관측 창 = `fire_lead_s + 90`. (d): 1회 실행형 격리 = `db_per_test`(DB effects 있을 때) + `/t/<tid>/`, 프로브 판정.
- REQ-537 (a): "시각 읽기가 앱 범위 클래스 안이고 폴링 간격 < 비교 창일 때"로 한정, (c) 추가 — "Given 이동이 적용되지 않음(앱 범위 시각 읽기 0), Then 실패 문구 `clock shift not effective`로 구분된다". (b)는 프로세스 종료 원복 + E2E 독립 관측으로 구체화.
- REQ-536 (d): §9 표로 구체화. 예외를 잡는 hand_rolled 루프는 반복 발화 수단이 없어 실패 케이스를 만들지 않고 사유를 남긴다.
- REQ-540 (a): 1회 실행형 F9 예외(§8.3).
- REQ-552 (b): 시계 이동 설정도 launcher 소유(R-F4 확장).
- REQ-570: README fixture 표 = `FIXTURES` 단언 추가.
- REQ-ID 추가 없음.

## 16. 위험과 완화
| 위험 | 완화 |
|---|---|
| 시계 치환이 앱 시각 데이터를 수 시간 어긋나게 기록 | 테스트는 행 수·값만 단언(§7.2), 원복 독립 관측 |
| 대형 앱 변환 비용(수천 클래스) | 상수 풀 사전 필터(§7.1), 범위 = 패키지 접두 |
| cron 라이브러리 내부 구현 변경 | 실측 버전 목록 고정 + 계약 시험, transform 실패 fail closed |
| 분 단위 대기로 E2E 시간 증가 | 창 공식은 분 단위 엔트리만, CASE_BUDGET 실측 반영, forms `--all` 1800초 초과 시 그룹 분할 판정 |
| ttn 첫 호출이 로그용 호출에 소비 | (식, 호출 지점) 일치 — 대기 직전 호출 지점만 대상(§4.2) |
| `per_entry` lifecycle이 기존 라우팅을 깨뜨림 | 술어 전환을 독립 task로, 사용처 전수 목록, 골든 diff 0 |
| agent 액션 경쟁 | §5.1 원자적 상태 + 스트레스 selftest |

## 17. 3-벤더 리뷰 반영(1라운드, 2026-10-24)
G = GPT(`kiro gpt-5.6-sol`), Z = Gemini(`agy gemini-4-argon-high`), F = Claude(`design-doc-reviewer`, claude-fable-5-1).

| 지적 | 판정 | 반영 |
|---|---|---|
| G-I1, F-I1 `CronExpression` 앱이 spring 런타임이라 도달 불가 | 수용 | §4.1 spring 런타임 인식기, §12.1·§15 REQ-502c |
| G-I2, F-I11 plan-tests 분기가 batch 모드에 없음·role 어휘 | 수용 | §11 양 모드 분기, §3.3 role `resident`/`runner` |
| G-I3, Z-I2 `TestSchema`가 batch 생성기·러너에 없음 | 수용 | §8.1 공통 템플릿 이동, run-batch-job 스키마 전달·누수 검사 |
| G-I4 REQ-540(a) 충돌 | 수용 | §8.3, §15 |
| G-I5 `launchPlainMain` 시한·BB3 | 수용 | §8.1 |
| G-I6, Z-I9 hand_rolled 지속 여부를 생존으로 대체 | 부분 수용 | §9: 전파형은 프로세스 종료(직접 증거), 잡는 루프는 케이스 미생성 + REQ-536d 역전파. 반복 발화 수단 신설은 기각 — 리터럴·설정 시각 루프에 두 번째 도래를 W_R 안에 만들 안전한 수단이 없다 |
| G-I7, Z-I6 120초 고정 창·`fireAt` | 수용 | §6.3 `fireAt` 분 경계, 창 공식, parity 사례 |
| G-I8, F-I2 상수 사용처 누락 | 수용 | §3.1 전수 목록 + grep 재확인 |
| G-I9, Z-I3, F-I8 `Form` 시그니처 | 수용 | §3.1 |
| G-I10 HTTP 전용 one_shot | 수용 | §8.2 DB effects 있을 때만 스키마 |
| G-I11 agent 경쟁 | 수용 | §5.1 동시성 |
| G-I12 빌드·DB 한계 누락 | 수용 | §1.3, §14 |
| G-I13 버전 범위 근거 | 수용 | §5.4 실측 버전만, 결정 순서 |
| G-I14 fixture 계수 | 수용 | §3.4, E2E-F12 단언 |
| Z-I1, F-I6 site 0-based·신호 형식 | 수용 | §5.3 1-based, §5.5 4b 형식 |
| Z-I4 공통 batch-map 필드 | 수용 | §3.2 |
| Z-I5, F-I9 `resident_main` 순서 | 수용 | §4.1 |
| Z-I7 자정 경계 | 수용 | §7.3 |
| Z-I8 DB URL 사유 접두 | 수용 | §8.2 `jdbc_url_hardcoded:`·`config_source_dynamic:` |
| F-I3 `signal_patterns`·신호 정의 | 수용 | §3.1 `per_entry` 통과, 라이브러리 토큰만, 탐지 결과 게이트 |
| F-I4 평가기 방언·가드 | 수용 | §6.3 방언 확장, `neutralized_by` 가드 제외 |
| F-I5 폴링 간격 vs 비교 창 | 수용 | §4.2 `compare`·`loop_sleep_ms`, §4.3, §7.3 |
| F-I7 agent 계획 스키마·readiness | 수용 | §5.2 |
| F-I10 존 의미 | 수용 | §7.1 |
| F-I12 문자 집합 키별 | 수용 | §5.3 |
| F-I13 경로·bucket·규칙 위치 | 수용 | §4.2 전체 경로, §7.6 `환경`, §7.2 SKILL 절 이름 |
| (2라운드, F) R2-I1 prepare-test-env 탐지 결과 입력 없음 | 수용 | §3.1 `detect_cron_main.rows` 인프로세스 호출 |
| R2-I2 `kinds_of('scheduled')` 변화 | 수용 | §3.1 |
| R2-I3 README=FIXTURES 단언 불가 | 수용 | §3.4 제외 집합 상수 |
| R2-I4 분 단위·시각 placeholder | 수용 | §6.3 `${FIRE_CRON_UNIX}`·`${FIRE_TIME}` |
| R2-I5 cron-utils 중복 사이트 키 | 수용 | §5.3 (frame, expr) |
| R2-I6 시계 fireAt 기준·lead_eff 운반 | 수용 | §5.5 `fire_real_ms`, §7.3 |
| R2-I7 `_spring6_dep` 조건 | 수용 | §12.1 fixture pom 제약 |
| R2-I8 라이브러리 사이트 깊이 | 수용 | §4.1 |
| R2-I9 ready 줄 | 수용 | §5.5 |
| R2-I10 동점 패턴 표현 | 수용 | §1.4·§3.5 |
| R2-I11 zone 정규식 | 수용 | §5.3 |
| Z 리뷰의 `§4.4`·`cronMainFailure_` 인용 | 기각 | 문서에 없는 절·이름을 인용한 부분(내용 중 저장소 근거가 있는 지적은 위 행으로 반영) |

## 18. 구현 단계 정오표 (Task 18 문서 동기화, 2026-10-25)

계획 판정(R-1~R-11)과 구현 중 원장(`.superpowers/sdd/2026-10-24-batch-forms-4c/progress.md` Ruling)·리뷰 수정으로 정해지거나 바뀐 규칙이다. 본문은 §3.2·§5.3 예시의 `lead_ms`(3000 → 30000)와 §8.1 `launchPlainMain` 서명만 고쳤고, 나머지는 이 표가 본문보다 우선한다. REQ-ID 변경은 없다.

| # | 위치 | 변경 |
|---|---|---|
| R-1 | §5.3 | 설정 파일은 v2 키(`*_fire`·`*_suppress` cron 액션, `site.N.expr`, `clock.*`)가 하나라도 있을 때만 `version=2`, 없으면 4b와 바이트 단위로 같은 `version=1`. v2 키 순서 `version` → `site.<n>.{id,class,method,line,action,expr,period_ms}`(`expr`은 cron 액션 사이트만) → `quartz.<n>.*` → `clock.{scope,target,zone,lead_ms}`. `AgentConfig.parse`는 1·2 모두 읽는다 |
| R-2 | §5.4 | cron-utils 9.2.0을 `mvn dependency:get`으로 확보해 실측했다 — 지원 목록은 spec 그대로 cron4j 2.2.5·cron-utils 9.2.0/9.2.1(제외 없음) |
| R-3 | §5.1 | `cronutils_fire` 첫 `timeToNextExecution`/`nextExecution` 반환 지연은 설정 키 없이 상수 `CRONUTILS_FIRE_LEAD_MS = 2000`(Python·Java 원문 대조 selftest) |
| R-4 | §5.3·§7.3 | `clock.lead_ms` 기준값 = `readiness.fire_lead_s × 1000`(기본 30000, `--fire-lead`), 탐지기가 `lead_eff = max(기준값, loop_sleep_ms + 1000)`(+자정 보정)을 기록. launcher의 "ready too close"(`READY_MARGIN_S = 5`) 검사가 `fireAt = fire_real_ms`에도 걸리므로 3초 lead는 쓸 수 없다 |
| R-5 | §8.1 | `launchPlainMain(tid, entryStem, schema, overrides, timeout)` — 1회 실행형이 둘 이상인 앱을 구분하려고 `entryStem`(batch-map `file_stem`) 추가, DB effects가 없으면 `schema = null`, 반환은 기존 `BatchLauncher.Result(exitCode, stdout, stderr, elapsed)`(tail) |
| R-6 | §9 | cron4j·cron-utils 실패 케이스(`*_fire` + `period_ms=2000`)는 `*.hardcoded` 엔트리에만. externalized 엔트리는 1회 발화라 실패 케이스 없이 `notes`에 `failure continuation not observable for externalized <scheduler> entry (fires once)` |
| R-7 | §9 | `propagates`는 (1) `main` 도달 범위에 데몬 아닌 스레드 시작(`new Thread` + `setDaemon(true)` 없음, `Executors.*`, 데몬 아닌 cron4j `Scheduler`, Quartz)이 없고 (2) 작업 호출 체인이 Thread·Runnable·람다·executor 경계를 넘지 않을 때만. 아니면 `exception_handling = "unknown"`(실패 케이스 없음 + `notes`) |
| R-8 | §10 | D8 시계 동거 판정 대상 = 같은 `clock.scope` 접두 안 다른 `hand_rolled` 루프 + `*_suppress`로 무력화되지 않은 cron-utils 루프 |
| R-9 | §12.1 | "앱 범위 밖 유틸 jar"는 `cron-unsupported` 같은 소스 트리의 범위 밖 패키지 `com.vendor.timeutil.WallClock`로 재현. 탐지 규칙은 소스 없는 jar 클래스(비 JDK `<X>.now()/current*()`)에도 같은 사유를 낸다 |
| R-10 | §12.3 | `BatchLauncher.launchPlainMain` Java 검사는 `skills/run-batch-job/selftest.py`(스위트 수 21 유지) |
| R-11 | §12.2 | E2E-F11은 `examples/forms/f9`의 다섯 앱(`cron-utils`·`cron4j`·`hand-rolled`·`hand-rolled-config`·`one-shot`) 모두를 검사(spec 요구의 상위 집합) |
| F-I3 | §12.2 | E2E-F9를 앱별 케이스 `f9-cu`·`f9-c4j`·`f9-hr`·`f9-hrc`·`f9-os`·`f9-static`로 나누고 `--fire-lead 10`으로 실행한다. `CASE_BUDGET`은 앱별 `f9-*` 키(PF-5), forms `--all` 1800초 단언은 유지 |
| PF-1 | §3.2 | 엔트리 순번 k = 같은 `main` 안 등록 순서: cron-utils `ReportMain`은 `report@0`·`audit@1`·`settle@2` |
| PF-2 | §5.3 | `site.N.id`는 자기 값 정규식 `ID_RE = [A-Za-z0-9._$#:,@-]{1,200}`(cronutils 사이트 id의 `@<8-hex sha1(정규화 expr)>` 판별자 허용), 다른 키는 `VALUE_RE`, `site.N.expr`은 `EXPR_RE` |
| R4-a | §6.3 | 일·요일 동시 제한: cron4j = AND, unix = vixie OR(cron4j 2.2.5·cron-utils 9.2.1 실측). 본문의 "둘 다 OR"는 틀렸다. 실제 라이브러리를 오라클로 한 parity selftest가 고정 |
| R4-b | §6.3 | unix·cron4j 요일 step·범위의 시작은 0(SUN). 제한 필드 판정은 `*`·`?`로 시작하면 비제한(`*/2`도 비제한) |
| T1-a | §4.3 | 사유 우선순위: `clock read outside app scope`를 `clock poll interval ≥ comparison window`보다 먼저 판정 |
| T1-b | §4.1 | 라이브러리 사이트 해석의 "main이 직접 부르는 메서드"에는 `main` 안 람다·Runnable 본문에서 부르는 같은 클래스 메서드도 포함. 4b `in_lambda` agent 사이트 규칙은 등록·ttn 호출 자체가 람다 안일 때만 |
| T2-b | §5.2 | externalized cron 라이브러리 대상의 agent 계획이 suppress 전용이면 `fires_target`이 거짓이라 readiness는 `agent_marker`가 아니다(예: `ReportMain#report@0` = `log_literal`) |
| T2-c | §9 | R-6 유지 — externalized 엔트리는 plan `notes` 사유 존재로 검증(조용한 누락 방지) |
| T5-b | §7.3 | OFFSET 목표 T = `now + lead` 이후(같으면 포함) 첫 목표 시각(같으면 offset 0), `target_iso`는 UTC Instant(`…Z`). DST 존은 parity 표 밖 |
| T5-c | §5.3 | 공백만이거나 앞뒤 공백이 있는 `expr` 거부, 금지 접두를 덮는 scope 접두 거부, clock zone이 없으면 UTC, cronutils 사이트 id는 항상 `cronutils_site_id`로 만든다 |
| T6-a | §3.2 | 작업 라벨: cron-utils 루프 메서드에서 `Loop` 접미 제거, `main` 안 인라인 작업 = main 클래스 단순명에서 `Main`/`App` 제거, hand_rolled 인라인 헬퍼는 `insert` |
| T6-b | §10 | F9 동거(및 D8 시계 충돌)는 앱 전체가 아니라 같은 `main`(JVM) 범위 — 다른 `main`은 다른 프로세스 |
| T6-c | §11 | `observe.target`은 4b 첫 INSERT 규칙. 케이스별 결과 테이블은 plan-tests가 고른다 |
| T6-d | §4.3·§13 | 1회 실행형의 리터럴 아닌 `System.exit(<식>)` → `config_source_dynamic: one_shot exit code not statically resolvable` |
| T6-e | §4.3·§7.3 | `compare == window`이고 창 폭 ≤ `loop_sleep_ms`이거나 창 폭을 모르면 `clock poll interval ≥ comparison window` 사유 |
| T6-f | §3.3 | `--isolation`은 `cron_main`에서 무시하고 경고 `isolation <x> ignored for cron_main` |
| T8-a | §5.4 | 버전 게이트는 엔트리 자기 스케줄러가 아니라 agent 계획에 cron 라이브러리 사이트(대상 fire든 동거 suppress든)가 있는 모든 엔트리에 적용 — 런타임 변환 오류보다 정적 fail closed |
| T9-a | §12.3 | CI job `timeout-minutes` 30 → 75, selftest 단계 50분(스위트별 시한 합 2880초) |
| T9-b | §5.3 | `AgentConfig`는 `clock.*` 네 키를 모두 요구, 직렬화기가 zone `UTC`를 채운다 |
| T9-c | §5.3 | `bbtg.agent.test.` 접두 `-D` 키는 Python 재정의 경로·`ScheduledLauncher` `JAVA_TOOL_OPTIONS`·`BatchLauncher.jvmPropsOf` 모두 거부 |
| T9-d | §5.1 | cron4j 대기열의 "작업별 CAS로 정확히 1회"는 "대기열 비우기(poll)가 1회를 보장하고 CAS는 방어용"으로 정정. cron-utils 식 동일성은 직접 호출 프레임 기준이며 `CompositeExecutionTime`은 범위 밖. 시험용 이음새 `CronControl.testDrainEmptyHook`(selftest 전용) |
| T10-a | §5.5·§7.1 | 시계 전용 설정(사이트 없음)에서도 ready 줄은 `clock=yes`. 시험용 `-Dbbtg.agent.test.clock-trace`·`clock-fail=<클래스>`(T9-c 접두 거부 대상, `run-scheduled-job` SKILL에 기록) |
| T11-a | §5.5·§10 | `agent suppress not applied: <site id>` 즉시 실패는 cron4j·cronutils suppress 사이트(모든 엔트리)와 4b `suppress` 사이트(`cron_main` 엔트리만)에 적용 — 4b 동작(준비 뒤 등록하는 동거) 불변 |
| T12-a·c·e | §8.1 | 비밀값은 argv에 두지 않는다: 스키마 누수 검사 `mysql` 호출은 `MYSQL_PWD` env, 관리자 비밀번호 `BBTG_DB_ADMIN_PASSWORD`, 앱 DB 비밀번호 `BBTG_DB_PASSWORD` — 4c 범위 밖이던 2차·3a·3b 실행기(`run-scheduled-job`·`run-listener-tests`·`run-dbjob-tests`)와 `startup_probe`까지 같은 규칙으로 옮겼다. 1차 HTTP 파이프라인(`coverage_tools.run_tests`의 `-Dtest.db.password`)은 기존 생성 테스트 호환 때문에 별도 이행 과제로 남는다(README 한계) |
| T12-b | §8.1 | `BatchLauncher`가 `TestSchema`·`SchemaDb`를 참조하므로 생성기는 F2 프로젝트에도 두 파일을 함께 복사한다 |
| T12-d | §8.1 | 실행기는 생성된 `TestSchema`의 env 폴백 존재를 사전 검사하고, 없으면(4c 이전 사본) exit 3 + 재생성 안내 |
| T13-a | §3.1 | 미지원(`generation: unsupported`) F9 행도 서비스는 만든다(4b F5·F8과 같음) |
| T14-a | §3.3 | derive-test-data `cron` 선택자에 dependency-map이 없으면 엔트리 자기 테이블로 임시 맵을 만든다(`dependency_map_fallback` 표시) |
| T14-b | §11 | `oneShotFailure_` 기대 종료 코드 = 0이 아닌 가장 작은 `System.exit` 리터럴(없으면 1), 외부 호출 0. 실패 케이스 생략 notes는 처음 해당한 사유 하나 |
| T14-c | §11 | `oneShotFailure_`는 `min_effects 0`, `await_effect` 없음(`target_unchanged`가 판정) |
| T15-a | §8.2 | check-test-code BB4 락 면제(`db_per_test`·none)는 HTTP effects가 있으면 `external_isolation`이 `url_prefix`일 때만 |
| T17-a | §8.2·§12.2 | `awaitEffect`는 컨테이너 종료 뒤 효과를 한 번 더 세고, 그때 이미 `min`에 이르렀으면 성공(종료 직전 기록과 경쟁). "먼저 끝나면 즉시 실패"는 그 재계수에서도 미달일 때만 |
| T17-b | §7.6 | 종료 뒤 재계수로 잡힌 첫 효과 시각의 지연(≤ 500ms)은 보정하지 않는다(하한 허용 1초 안) |
| T17-c | §8.2 | `WireMockStubs.verifyCount`·인자 하나 `count(path)`는 GET만 센다. 비 GET 효과(1회 실행형 파트너 POST 등)는 `assertEquals(<n>, WireMockStubs.count("<method>", "/t/" + tid + "/<경로>"))`(generate-batch-tests SKILL O4). check-test-code BB2는 `count("<method>", path)`의 둘째 인자를 경로로 본다(Task 18). 비 GET `verifyCount` 정적 검사·C2/C4 정적 검사는 백로그 |
| T18-a | §8.4·§13 | `run-batch-job` 사전 검사·프로브의 재실행 안내는 `cron_main` 엔트리에 `inspect-batch --cron-main <선택자>`(F2는 `--job` 그대로), `BatchLauncher.plainPlan` 오류 안내도 `--cron-main` |
| T18-c | 4a F2(§8.1 실행기 공통) | 최종 회귀에서 E2E-F2 `happyPath_archiveJob`·`happyPath_strictExport`가 간헐 실패(17회 중 4회): 동시에 뜬 F2 컨테이너들의 Spring Batch `createJobInstance`(기본 `isolationLevelForCreate = SERIALIZABLE`)가 MySQL `BATCH_JOB_INSTANCE`의 gap lock(빈 테이블이면 supremum)에서 교착하고(InnoDB `LATEST DETECTED DEADLOCK`로 확인), 진 쪽은 메타 없이 exit 1. SUT는 NOP 로거라 출력에 흔적이 없다. 수정: `BatchLauncher.launch`가 비 Boot 실행(`test.batch.forms=required`, `bbtg.tid` 인자 있음)마다 공정 잠금(메타 게이트)을 잡고 컨테이너를 띄운 뒤, 그 실행의 `BATCH_JOB_EXECUTION_PARAMS` `bbtg.tid` 행이 보이거나·프로세스가 끝나거나·60초가 지나면 놓는다(조회 오류는 바로 놓음 — fail open). 생성 트랜잭션만 직렬화되고 Job 본문은 병렬 그대로다. `-Dtest.batch.meta-gate=on|off`로 강제할 수 있다. F1(Boot)·1회 실행형(`launchPlainMain`)은 대상 아님 |
| T18-d | §8.1·T18-c | 메타 게이트 보강(최종 리뷰): (1) 대기는 `tryLock(launch 시한)` — 시한 안에 못 잡으면 `batch meta gate wait timed out after <timeout> (tid=…)` 로 실패하고, 잡은 뒤 실행 시한은 남은 시간이다. (2) 메타 조회 실패(DB 자격 없음·`BATCH_JOB_EXECUTION_PARAMS` 없음·Batch 4.x 컬럼명 등)는 게이트를 바로 놓고(fail open) JVM 당 1회 `[bbtg] batch meta gate disabled: <사유>`. (3) 보호가 조용히 약해지는 경우: 같은 tid 의 이전 행이 남아 있으면 바로 놓고, 메타 테이블이 아직 없으면(앱 기동 시 생성) 위 경고와 함께 놓는다. (4) 잠금은 테스트 JVM 안에서만 유효 — surefire `forkCount > 1`·같은 DB 를 쓰는 실행기 동시 실행은 보호되지 않는다(run-batch-job·generate-batch-tests SKILL). (5) 시작 실패(실행 파일 없음)·시한 초과에도 잠금을 놓는다(selftest `REQ-530a(T18 #1)` 2건) |
| T18-e | §7.2 | `clock.scope` 접두 경계(최종 리뷰 #1): 탐지기 D8·범위 밖 읽기 판정과 agent `ClockInstaller`(ByteBuddy 매처·상수 풀 사전 필터) 모두 "같은 이름 · `prefix + "."` · `prefix + "$"`"(internal 이름은 `/`). `com.acme.job` 은 `com.acme.jobs2.*` 를 덮지 않는다(selftest `REQ-537a(final #1)` 3건) |
| T18-f | §10 | F9 cron 라이브러리 동거 `cohabitants[]` 에 `cron_dialect`·`zone` 을 싣는다 — launcher 동거 가드가 무력화가 풀린 경우에도 필드 수·UTC 추정 대신 그 값으로 계산(cron4j AND·지역 존) |
| T18-g | §10·§13 | `agent suppress not applied` 대기 시한 = 준비 + `max(READY_MARGIN_S, observe.window_s)` — 준비 로그 뒤 늦게 루프에 들어가는 동거(첫 `timeToNextExecution` 이 늦음)를 거짓 실패시키지 않는다 |
| T18-h | §7.3 | 자정 보정으로 줄어든 `lead_eff` 가 `READY_MARGIN_MS + 2000`(7000ms)보다 작으면 같은 자정 사유(`trigger_unavailable: … midnight …`)로 미리 미지원 — launcher "ready too close" 를 `--fire-lead` 로 고칠 수 없기 때문. Python `READY_MARGIN_MS` = Java `READY_MARGIN_S × 1000`(원문 대조 selftest) |
| T18-i | §3.2·§4.2 | `cron.zone`·`clock.zone` 은 루프의 비교식·`now(zone)`에 쓰인 존만(루프 안 리터럴 → `now(<지역 변수>)` 의 그 메서드 안 대입 리터럴 → UTC). 루프 밖 로깅용 `ZoneId.of` 는 무시 |
| T18-j | §3.3 | 선택자 `cron <main FQN>#<method>@<k>`(`CRON_SELECTOR_RE`)를 파싱하는 소비자는 `common_lib/entry_point`·`derive-test-data`·`scan-test-assets` 3곳이다. dependency-map·plan-tests·troubleshoot-failures 는 batch-map 경로(`--batch-map`)를 받아 선택자를 파싱하지 않는다(본문 §3.3 목록 정정) |
| Ruling(T1) | §8.2·§12.1 | one-shot `ExportMain` 의 파트너 HTTP 응답 ≥ 300 경로 `System.exit(3)` 유지 — `exit_code.mapping` 에 `"3": "System.exit(3)"` |
| PF-7 | §6.3 | 평가기 일·요일 동시 제한이 실제 라이브러리와 맞지 않는 조합은 `CronUnsupported`(Task 9 가 `cron_eval.py`·`cron_parity_cases.txt`·`CronEval.java` 와 함께 소유) |
| T2-a | §12.2 | f9 작업공간 키는 `EXTRA_WORKSPACES` 의 `f9-cu`…`f9-os` 하나뿐(`KIND_SRC` f9-* 중복 없음) |
| T2-d | §6.2 | env 재정의 인자 형식 = 4b 탐지기가 `via=env` 로 내는 단일 형식 |
| R4-c | §6.3·§12.3 | 실제 라이브러리(cron4j 2.2.5·cron-utils 9.2.1) 오라클 parity 를 Task 4 로 앞당김(jar 없으면 사유 있는 SKIP, Task 9 부터 필수) |
| E-H1 | §1.3(비밀값) | 시험 하네스 예외: `tests/e2e/forms/run_e2e.py` `mysql()` 헬퍼는 `-p<pw>` 를 argv 로 쓴다 — 각 E2E 가 만들고 지우는 일회용 MySQL 컨테이너의 fixture root 비밀번호(`root_pass`)라 "비밀은 argv 에 두지 않는다"(T12-a·c·e) 규칙의 대상(제품 실행기·생성 테스트) 밖이다 |
| T18-b | §14 | generate-scheduled-tests 4c 발췌: 성공·대조군 케이스에 표식 setup을 넣지 않는다(C11), 창 리터럴은 실제 `observe.window_s`(report 100·settle 30·hr 40) |

## 부록 A. 스파이크 결과 요약(2026-10-24)
- Q1 시계 이동: 14개 변형 중 13개가 1.6~2.7초 안에 02:00 작업 발사(범위 밖 1개는 의도대로 미발사). 필수: `ignore(none())`(합성 메서드), ASM(`new Date()`·메서드 참조). `nanoTime`·`sleep`·H2 시각 불변. 오버헤드 고정 ≈ +320ms, 클래스당 ≈ 4.8ms. 스파이크 샘플은 짧은 sleep·첫 발사 후 종료라 폴링 간격·반복 발화는 검증하지 않았다(§7.3·§9가 그 규칙).
- Q2 cron4j(2.2.5): `schedule(SchedulingPattern,Task)` advice로 발사(start 뒤 1.4ms)·억제(no-op Task) 확인, `deschedule` 방식 폐기.
- Q3 cron-utils(9.2.1): `forCron` 매핑 + `timeToNextExecution/nextExecution` 반환 덮어쓰기로 발사(2.09s)·억제(36500일) 확인. 시계 이동만으로는 동거 억제 불가·목표 시각 하나뿐이라 보조.
- Q4 식별자: 시계 = 패키지 접두, cron4j = 호출 지점(+패턴·Task FQCN, 람다 클래스명 금지), cron-utils = (식, 호출 지점).
