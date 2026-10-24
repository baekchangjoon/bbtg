# 배치 실행 형태 확장 4c — 순수 Java `main` 크론(F9) + 시계 이동 설계

> 상위 계약: `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(REQ-501~596). 선행 단계: 4a spec `2026-10-20-batch-forms-4a-design.md`(§18 정오표 포함), 4b spec `2026-10-22-batch-forms-4b-design.md`(§18 정오표 포함). 이 문서는 4b 위에 쌓이며, 4b와 충돌하면 이 문서가 4c 범위 안에서 우선한다.
> 사용자 결정(2026-10-24): 시계 이동 수단 = **agent 호출 치환**(libfaketime 아님). 나머지 결정은 위임(추천대로 진행, E2E까지 완료 후 보고, PR·머지는 따로 질문).
> 근거 스파이크: `.superpowers/sdd/2026-10-24-batch-forms-4c/spike/`(gitignore, 재현 스크립트 `build.sh`·`q1.sh`·`q2.sh`·`bench.sh`). 결과 요약은 부록 A.

## 1. 목표와 범위

### 1.1 목표
- 순수 Java `main`이 크론으로 작업을 돌리는 앱(F9)을 SUT 소스 수정 없이 블랙박스 테스트한다.
  - cron-utils(`ExecutionTime.forCron`)·cron4j(`Scheduler.schedule`)·자체 시각 비교 루프(`hand_rolled`)·외부 OS cron이 부르는 1회 실행형 `main`(`one_shot`).
- 하드코딩된 크론·시각도 W_R 안에 1회 실행한다(크론 라이브러리 = agent 가로채기, 자체 루프 리터럴 시각 = agent 시계 이동).
- 4c가 끝나면 요구사항 매트릭스가 대상 기준 100% green(45/45)이다.

### 1.2 4c 대상 REQ
| REQ | 4c 범위 |
|---|---|
| REQ-516 | F9 탐지 전체 (a)~(e) |
| REQ-534 | F9 트리거 전체 (a)~(e) |
| REQ-537 (Should) | 자체 루프 하드코딩 시각 실행 + 원복 |
| REQ-502 (c) | Spring `CronExpression` 자체 계산 루프 → `form == "unknown"` + `form_unknown:` |
| REQ-505 | kind `cron_main`(상주·1회 실행형 공통) |
| REQ-536 (d) | F9 작업 예외 시 루프 지속 여부 |
| REQ-552 (b) | 시계 이동 해제 검사 |
| REQ-571 | `examples/forms/f9` |
| (문서) REQ-570 | README F9 행 = 지원, 버전 1.8.0, 수치 |

### 1.3 범위 밖
- `CronExpression`(Spring) 자체 계산 루프의 실행 지원 — 분류(`unknown`)만 한다(REQ-502c).
- cron4j `scheduleFile`·`TaskCollector` 경로, cron-utils `CompositeExecutionTime`, Joda-Time·외부 유틸 클래스에서 읽는 시각 — `trigger_unavailable:`(§6.4).
- 리플렉션·`MethodHandle` 조회로 얻은 시각 API — 치환하지 않는다(효과 없음 → "clock shift not effective" 실패, §7.5).
- F9 Boot·Spring 런타임 변형 — F9는 `runtime == plain`만이다(Spring 런타임의 같은 패턴은 기존 형태 판정을 따른다).

### 1.4 4b에서 이월된 정리 항목
- "F9 동점 패턴 drift"(4b spec §13): `runtime_adapters/boot.py` `_RUN`·`registry.py` `_NONBOOT_CTX`와 `spring.py` `_CTX_NEW` 패턴 불일치를 한 정의로 합친다(§3.4). 외부 관측 행위는 바뀌지 않으며 골든(`tests/forms_golden.py`)이 그대로여야 한다.

## 2. 핵심 결정 요약
| # | 결정 | 근거 |
|---|---|---|
| D1 | F9 = kind `cron_main` 하나, `scheduler ∈ {cron-utils, cron4j, hand_rolled, one_shot}`, lifecycle은 엔트리별(`one_shot`만 `terminating`) | REQ-505a·516d. (kind, runtime) → form 매핑은 유일하게 유지하고 lifecycle만 엔트리가 정한다(§3.1) |
| D2 | 상주형 F9는 scheduled 경로(`ScheduledLauncher`, `*ScheduledBlackBoxTest`), 1회 실행형은 batch 경로(`BatchLauncher` plain 모드, `*BatchBlackBoxTest`) | 4a 결정 "종료형→batch 스킬, 상주형→scheduled 스킬" |
| D3 | 크론 라이브러리 하드코딩 = agent 신규 액션 4종(`cron4j_fire`·`cron4j_suppress`·`cronutils_fire`·`cronutils_suppress`) | 스파이크 Q2·Q3, 4b B-1 "병행"의 연장 |
| D4 | 자체 루프 리터럴 시각 = agent `clock` 치환(앱 범위 클래스의 시각 API 호출만), 원복 = 프로세스 종료 | 사용자 결정, 스파이크 Q1 |
| D5 | 설정값 크론·시각 = 재정의(4b 채널). 크론 값은 공백을 담으므로 `jvm_sysprop` 금지(4b Ruling 유지) | REQ-534a·c |
| D6 | 1회 실행형 격리 = 테스트별 DB 스키마 + WireMock `/t/<tid>/` 재정의, 판정 = 종료 코드 + 스키마 효과(Batch 메타 미사용) | REQ-534d. 1회 실행형 `main`은 인자·tid 상관 수단이 없으므로 F2식 `bbtg.tid` 파라미터 상관을 쓸 수 없다 |
| D7 | 분 단위 크론 방언(unix 5필드·cron4j)의 1회 발화 크론 = `now + fire_lead`를 분 단위로 올림, 관측 창 `window_s = 120` | 초 필드 없음. 기본 60초 창으로는 최대 대기 60초 + lead를 덮지 못한다 |
| D8 | 시계 이동은 같은 앱의 시각 기반 동거 작업이 모두 무력화되거나 시각 무관일 때만 허용, 아니면 `coexisting_conflict:` | 치환은 범위 안 모든 클래스에 걸려 동거 루프도 같은 이동 시각을 본다 |

## 3. 분류 레지스트리

### 3.1 `forms.py`
- `FORMS["F9"] = Form(code="F9", kind="cron_main", runtime="plain", family="scheduled", lifecycle="per_entry", …)`.
  - `lifecycle="per_entry"`는 새 값이다. `annotate`는 이 form에서 엔트리의 `lifecycle` 필드(탐지기가 `resident` 또는 `terminating`으로 기록)를 그대로 두고, 값이 없거나 다른 값이면 `form_unknown:` 사유로 바꾼다(fail closed).
  - `family`는 라우팅 집합(`kinds_of("scheduled")`)용으로 `scheduled`를 둔다. 1회 실행형은 아래 술어로 batch 경로가 가져간다.
- 라우터가 쓰는 집합 `RESIDENT_KINDS`·`TERMINATING_NONBOOT_KINDS`를 엔트리 술어로 바꾼다.
  - `forms.is_resident(entry)` = `entry.lifecycle == "resident"`, `forms.is_terminating_nonboot(entry)` = `entry.lifecycle == "terminating" and runtime != boot`.
  - 기존 형태는 form의 lifecycle이 고정이라 결과가 지금과 같다(골든 불변). 기존 상수는 하위 호환 별칭으로 남기되 `cron_main`을 넣지 않는다. 두 라우터(run-batch-job `terminating_nonboot`·run-scheduled-job `resident_nonboot_maps`)와 prepare-test-env `nonboot_signals_present`는 술어를 쓴다.
- `_F9_SIGNALS`(라이브러리 FQN 접두 `com.cronutils.`·`it.sauronsoftware.cron4j.`, 자체 루프·1회 실행형은 `main` 존재)를 `signal_patterns`에 더한다. 리터럴은 레지스트리에만 둔다(lint `FORMS_TARGETS`에 새 탐지기 추가).
- 사유 접두는 새로 만들지 않는다. `trigger_unavailable:`·`form_unknown:`·`coexisting_conflict:`·`override_unverified:`로 충분하다.

### 3.2 엔트리 필드(batch-map)
```json
{ "kind": "cron_main", "form": "F9", "runtime": "plain", "lifecycle": "resident",
  "name": "com.example.cu.Main#report@0", "file_stem": "...", "pascal_name": "...",
  "main": "com.example.cu.Main",
  "scheduler": "cron-utils",
  "cron": { "dialect": "unix|quartz|spring|cron4j", "expr": "0 2 * * *",
            "source": {"kind": "literal"} | {"kind": "<config kind>", "key": "...", "default": "...", "via": "overlay_file|env|cli_arg"} },
  "clock": { "target": "02:00", "granularity": "minute|second", "source": {...}, "scope": "com.example.hr" },
  "job": { "class": "...", "method": "...", "site": {"class": "...", "method": "...", "line": 31} },
  "trigger": { "kind": "<§6.1 표>", "overrides": [...] },
  "injection": { "mode": "agent|none" }, "effects": [...], "observe": {"window_s": 120, "min_effects": 1},
  "readiness": {...}, "cohabitants": [...], "cohabitants_uncontrolled": [...] }
```
- `cron`은 `cron-utils`·`cron4j`만, `clock`은 `hand_rolled`만 가진다. `one_shot`은 둘 다 없고 `exit_code`(§8.2)를 가진다.
- 이름 규칙: `<main FQN>#<job method>@<k>`(k = 같은 `main` 안 등록 순서, 0부터). `file_stem`·`pascal_name`은 4b 규칙대로 저장하고 재계산하지 않는다.

### 3.3 kind 소비자
- `entry_point.load_batch_map`에 `cron_main` 분기(`StartMethod(job.class#method, role=resident|terminating)`), `EntryPoint.kind` 닫힌 집합 주석.
- 선택자 `--entry "cron <main FQN>#<method>@<k>"`를 derive-test-data·scan-test-assets·dependency-map·plan-tests·troubleshoot-failures·`commands/create.md`에 추가한다(4b `executor` 선택자와 같은 형식, `forms_golden.FLAG_BY_KIND`에 `cron_main → --cron-main`).
- inspect-batch `--cron-main` 플래그와 `--list`의 `cron_main` 행(개수 > 0일 때만 kinds 요약에 표시 — `LIST_BASE_KINDS` 불변).

### 3.4 동점 패턴 정리(이월)
- Spring 컨텍스트 생성 패턴을 `runtime_adapters/patterns.py` 한 곳으로 모으고 `boot.py`·`spring.py`·`registry.py`가 import한다. selftest가 세 사용처가 같은 객체를 쓰는지 단언하고, `forms_golden.py` 전체가 diff 없이 통과한다.

## 4. 탐지(`skills/inspect-batch/detect_cron_main.py`, 신규)

### 4.1 대상 선정
- `runtime == plain`이고 `PlainJava17Adapter.resident_main`이 고른 `main`(여러 `main`이면 4b와 같이 `runtime_unknown:`).
- 그 `main`이 이미 F5(Quartz)·F8(Timer·Executor) 등록을 가진 경우에도 F9 패턴을 함께 찾는다(한 `main`에 여러 형태 → 각자 엔트리, 서로 동거).
- 도달 범위: `main` 본문 + 같은 클래스 메서드 3단계 + 정적 헬퍼(4b effects 깊이 규칙과 같음).

### 4.2 패턴(닫힌 집합, 요구사항 부록 C)
| scheduler | 인식 패턴 | 기록 |
|---|---|---|
| `cron-utils` | `ExecutionTime.forCron(<parser>.parse(<expr>))`로 얻은 값에 대해 루프 안에서 `timeToNextExecution(..)` 또는 `nextExecution(..)` 호출 → 대기(`Thread.sleep`·`TimeUnit.sleep`) → 작업 호출. `CronDefinitionBuilder.instanceDefinitionFor(CronType.X)`로 방언 결정 | `cron.dialect`(UNIX→`unix`, QUARTZ→`quartz`, SPRING→`spring`, CRON4J→`cron4j`), `cron.expr`, `job`, `job.site` = ttn/nextExecution 호출 지점 |
| `cron4j` | `new Scheduler()` → `schedule(<pattern>, <Runnable 또는 Task>)` → `start()` | `cron.dialect = "cron4j"`, `cron.expr`, `job`(Runnable·Task 클래스의 `run`/`execute`), `job.site` = `schedule` 호출 지점 |
| `hand_rolled` | `main` 안 무한 루프(`while(true)`·`for(;;)`)가 현재 시각(`LocalTime/LocalDateTime/ZonedDateTime/Instant.now`, `System.currentTimeMillis`, `Calendar.getInstance`, `new Date()`)을 목표 시각과 비교(`equals`·`isAfter/isBefore`·`compareTo`·`getHour()==h && getMinute()==m`)해 작업 호출 | `clock.target`(정규화 `HH:mm` 또는 `HH:mm:ss`), `clock.granularity`(비교 전 `truncatedTo`·필드 비교로 판정), `clock.source`, `clock.scope` |
| `one_shot` | 루프·스케줄러 없이 `main`이 작업을 호출하고 끝남(정상 반환 또는 `System.exit(n)`), 그리고 작업 도달 범위에 effects(DB 쓰기·HTTP 호출) ≥ 1 | `lifecycle = "terminating"`, `exit_code` |
| (unknown) | Spring `CronExpression.parse(..).next(..)`로 다음 시각을 직접 계산하는 루프 | `form = "unknown"`, `form_unknown: spring CronExpression self-scheduling loop` (REQ-502c) |

- effects가 0인 `main`(예: `tests/forms-static/plain-java/Tool.java`)은 F9가 아니다. 기존 "배치 진입점 없음" 음성 사례(rc 2)가 그대로 유지된다.
- 목표 시각·크론의 출처는 `config_sources.trace_java_expr`로 추적한다. 리터럴이면 `source.kind = "literal"`, 설정이면 키·기본값·채널(§6.2). 추적 실패는 `trigger_unavailable: cron/clock source not statically resolvable`.
- effects는 기존 `detect_resident._effects`를 작업 본문에 적용한다(4b와 같은 깊이).

### 4.3 판정 사유(엔트리 `generation: unsupported`)
- cron4j `scheduleFile`·`addTaskCollector`, cron-utils 식이 상수가 아닌 동적 조립이고 설정 추적도 안 됨, `CompositeExecutionTime` → `trigger_unavailable:`.
- `hand_rolled` 비교 대상이 리터럴인데 시각 읽기가 앱 범위(§7.2) 밖 클래스에서 일어남(공용 유틸 jar, Joda) → `trigger_unavailable: clock read outside app scope`.
- agent 사이트가 필요한데 `-g:none` 컴파일·람다 안 등록 → 4b 규칙대로 `trigger_unavailable:`.
- 같은 (식, 호출 지점) 쌍이 둘 이상(공용 헬퍼에서 대상·동거가 구분 안 됨) → `trigger_unavailable: cron-utils site ambiguous`.

## 5. 즉시 실행·무력화 agent 확장

### 5.1 신규 액션
| 액션 | 가로채는 곳 | 동작 | 식별 |
|---|---|---|---|
| `cron4j_fire` | `it.sauronsoftware.cron4j.Scheduler.schedule(SchedulingPattern, Task)` 종료 + `Scheduler.start()` 종료 | 일치하는 등록의 Task를 큐에 넣고 `start()` 직후(이미 시작됐으면 즉시) `launch(task)` 1회. 원래 패턴·id 유지. `period_ms` 토큰이 있으면 그 주기로 반복 `launch`(실패 시나리오 전용, §9) | `schedule` 호출 지점(StackWalker 첫 비라이브러리 프레임 = class#method:line) + 패턴 원문 |
| `cron4j_suppress` | `schedule` 진입 | Task를 no-op `RunnableTask`로 바꿔 등록(패턴 유지, `getTask`는 래퍼). `deschedule`은 쓰지 않는다(스파이크: NPE·JVM 미종료) | 위와 같음 |
| `cronutils_fire` | `ExecutionTime.forCron` 종료(인스턴스 ↔ 식 매핑) + `SingleExecutionTime.timeToNextExecution`·`nextExecution` | 일치하는 (식, 호출 지점)의 첫 호출만 `lead_ms` 뒤를 돌려주고 이후는 원래 계산. `period_ms` 토큰이 있으면 매 호출 `period_ms` | (식 원문 공백 정규화, ttn/nextExecution 호출 지점) |
| `cronutils_suppress` | 위와 같음 | 매 호출 36500일 | 위와 같음 |

- 버전 결합: cron4j 2.2.x, cron-utils 9.x를 어댑터로 고정한다. 앱 classpath의 라이브러리 버전을 prepare-test-env가 기록하고(jar 매니페스트·파일명), 범위 밖이면 `trigger_unavailable: cron library version <v> not supported`. 지원 버전 목록은 `common_lib/agent_plan.py` `CRON_LIB_VERSIONS` 한 곳(Java 쪽 `AgentConfig`는 버전을 보지 않고, Installer가 대상 메서드 시그니처를 못 찾으면 `BBTG_AGENT error=transform` → 4b 규칙으로 실패).
- cron4j `RunnableTask`가 package-private이라 `setAccessible`을 쓴다(격리 로더 안, 대상 클래스 한정).

### 5.2 설정 파일 확장(`agent-cfg-dir/<tid>.properties`)
```
version=2
site.0.id=...  site.0.class=...  site.0.method=...  site.0.line=31  site.0.action=cron4j_fire|cron4j_suppress|cronutils_fire|cronutils_suppress|fire|suppress
site.0.expr=0 2 * * *          # cron 액션만, 공백은 그대로(값 문자 집합에 공백·* / , - ? L W # 추가)
site.0.period_ms=2000          # 선택
clock.scope=com.example.hr     # 패키지 접두(여러 개면 콤마)
clock.target=02:00             # HH:mm[:ss]
clock.zone=Asia/Seoul          # 컨테이너 TZ 또는 탐지된 ZoneId 리터럴
clock.lead_ms=3000
```
- `version`을 2로 올린다(키 집합 확장). `AgentConfig.parse`·`agent_plan.serialize`·`ScheduledLauncher.serializeAgent` 3중 parity selftest를 갱신한다. version 1 파일도 계속 읽는다(4b 산출물 호환).
- `site.N.expr`가 없는 cron 액션, `clock.*` 일부만 있는 파일, `clock.scope`가 `java.`·`javax.`·`jdk.`·`sun.`·`io.bbtg.`로 시작 → 파싱 실패 → premain fail closed.

### 5.3 신호
- `BBTG_AGENT applied action=cron4j_fire site=<id> result=ok|error:<msg>` 등 4b 형식 유지.
- 시계: `BBTG_AGENT clock offset_ms=<n> scope=<..>`(설치 시), `BBTG_AGENT clock first_read class=<FQN>`(첫 치환 호출 1회). launcher는 효과 대기 실패 시 이 줄의 유무로 실패 문구를 가른다(§7.5).
- 오류 줄(`BBTG_AGENT error=`)은 4b 최종 수정대로 모든 launcher 경로에서 즉시 실패(`agent neutralization failed:`).

## 6. 트리거 경로

### 6.1 `trigger.kind`
| scheduler | 출처 | trigger.kind | 수단 | injection.mode |
|---|---|---|---|---|
| cron-utils | 설정 | `cronutils.externalized` | 재정의(1회 발화 크론, §6.3) | none |
| cron-utils | 리터럴 | `cronutils.hardcoded` | `cronutils_fire` | agent |
| cron4j | 설정 | `cron4j.externalized` | 재정의(분 단위 1회 발화 크론) | none |
| cron4j | 리터럴 | `cron4j.hardcoded` | `cron4j_fire` | agent |
| hand_rolled | 설정 | `clock.externalized` | 재정의(목표 시각 = 올림(now + lead), §6.3) | none |
| hand_rolled | 리터럴 | `clock.hardcoded` | agent `clock` | agent |
| one_shot | — | `oneshot` | 1회 실행 | none |

### 6.2 재정의 채널
- 4b 채널(`cli_arg`·`jvm_sysprop`·`env`·`overlay_file`)과 env 금지 목록 단일 진입점(`checked_via`)을 그대로 쓴다.
- 크론 값(공백 포함) → `overlay_file` 또는 `env`만. sysprop만 가능하면 `trigger_unavailable: cron key … only via overlay_file or env`(4b Ruling).
- 시각 값(`HH:mm`) → 4채널 모두 가능.
- 재정의 실효 검증(REQ-525)은 4b `--probe-forms`를 그대로 쓰되, F9 상주형의 판정은 "재정의한 시각·크론으로 W_R 안 효과 1회"다. 1회 실행형은 §8.3.

### 6.3 1회 발화 값 계산(launcher)
- 초 단위 방언(quartz·spring, cron-utils의 QUARTZ/SPRING 정의): 4b `oneShotCron`/`oneShotQuartzCron` 재사용.
- 분 단위 방언(unix·cron4j): 신규 `oneShotUnixCron(now, lead)` = `m h d M *`, `(m, h, d, M)` = `ceilToMinute(now + lead)`. 같은 값 계산을 `cron_eval.py`(Python)와 `CronEval.java`에 두고 `cron_parity_cases.txt`에 unix 방언 사례를 추가한다.
- 자체 루프 설정 시각: `clock.granularity == minute` → `ceilToMinute(now + lead)`를 `HH:mm`로, `second` → `now + lead`를 `HH:mm:ss`로.
- 분 단위 엔트리는 `observe.window_s = 120`(D7). launcher의 `awaitEffect` 창 검사(`window ≤ observe.window_s`)는 그대로 둔다.
- 타임존: 컨테이너 TZ는 `UTC`로 고정하고(compose `TZ=UTC`), 앱이 `ZoneId.of("…")` 리터럴을 쓰면 그 존으로 계산한다(탐지기가 `clock.zone`·`cron.zone` 기록).

### 6.4 미지원(REQ-534e)
§4.3 사유 외에, 재정의도 agent도 적용할 수 없는 조합(예: 설정 크론인데 채널이 `jvm_sysprop`뿐이고 리터럴 기본값도 없음)은 `trigger_unavailable:`.

## 7. 시계 이동(REQ-537)

### 7.1 메커니즘(스파이크 Q1)
- ByteBuddy `AgentBuilder.Default(new ByteBuddy().ignore(none()))`로 `clock.scope` 접두 클래스(합성 메서드·람다 본문·중첩/익명 클래스 포함)만 변환한다.
- `MemberSubstitution`으로 다음 호출을 `Hook` 정적 메서드로 바꾼다: `System.currentTimeMillis()`, `Instant/LocalTime/LocalDate/LocalDateTime/ZonedDateTime/OffsetDateTime.now()`와 `now(ZoneId)`, `Clock.systemDefaultZone()/systemUTC()/system(ZoneId)`, `Calendar.getInstance()` 4종.
- ASM 방문자로 `new java.util.Date()`(무인자 생성자)와 메서드 참조 indy 핸들(`LocalTime::now`, `Date::new` 등)을 같은 Hook으로 바꾼다.
- Hook은 `X.now(Clock.offset(Clock.system(zone), OFFSET))` 형태로 이동된 값을 돌려준다. `OFFSET = target − lead − now`(premain 시점, `clock.zone` 기준 다음 도래 `target`).
- 바뀌지 않는 것: `System.nanoTime`, `Thread.sleep`, JDK·라이브러리 클래스, JDBC 드라이버, DB `CURRENT_TIMESTAMP`, 로그 시각.
- 대형 앱 대책: 변환 전 클래스 바이트 상수 풀에 `java/time/`·`currentTimeMillis`·`java/util/Date`·`java/util/Calendar`가 없으면 ByteBuddy에 넘기지 않는다(사전 필터). selftest가 필터 통과·제외를 고정한다.

### 7.2 범위(`clock.scope`)
- 기본 = 작업 클래스와 `main` 클래스의 패키지. 탐지기는 시각 읽기 호출이 일어나는 클래스가 모두 범위 안인지 확인한다(§4.3).
- 범위 안 다른 코드(같은 패키지의 동거 작업, 앱이 만드는 타임스탬프)도 이동 시각을 본다. 따라서:
  - D8: 같은 앱의 시각 기반 동거(다른 hand_rolled 루프, cron-utils 루프)는 무력화(`cronutils_suppress`·`cron4j_suppress`)되거나 시각 무관이어야 한다. 아니면 대상 엔트리 `coexisting_conflict: clock shift would move cohabitant <name>`.
  - plan-tests는 `clock.hardcoded` 케이스에서 앱이 쓴 시각 컬럼을 실제 시각과 비교하는 단언을 만들지 않는다(SKILL 지시서 Q-규칙, check-test-code 규칙 없이 지시서로만 — 생성 테스트는 효과 행 수·값 단언).

### 7.3 원복(REQ-537b)
- 이동 상태는 SUT 프로세스 안에만 있다. 상주형 테스트는 테스트마다 컨테이너를 띄우고(`startResident`) 테스트 끝에 정지·삭제하므로, 프로세스 종료가 원복이다.
- agent 설정 파일은 launcher만 쓰고 지운다(4b 규칙, 모든 종료 경로). 같은 SUT의 다음 테스트는 새 컨테이너·새 설정으로 시작한다.
- E2E-F9가 원복을 독립 관측한다: 시계 이동 테스트 직후 같은 SUT를 agent 없이 띄워 앱이 기록한 "현재 시각" 행이 실제 시각과 ±5분 안인지 단언한다(§12.2).

### 7.4 생성물 정적 검사(REQ-552b 시계 이동)
- 시계 이동은 launcher 소유다. 테스트 소스가 `clock.`·`bbtg.clock` 키나 `agent-cfg` 경로를 직접 다루면 위반 — 4b R-F4를 확장한다(R-F4: "agent 설정·시계 이동 설정은 launcher만 쓴다").
- 해제(프로세스 종료)는 R-F1(try-with-resources·`finally` 정지)이 강제한다.
- check-test-code 양성·음성 fixture: `tests/validate-fixtures/rf4-clock-valid`·`rf4-clock-invalid`.

### 7.5 실효 판정
- 효과 대기 시한이 지났고 효과 0:
  - 로그에 `BBTG_AGENT clock first_read`가 없음 → `AssertionError("clock shift not effective: no app-scope time read (scope=<..>)")`.
  - 있음 → 4b "resident effect not observed" 문구(시각은 이동됐으나 작업이 돌지 않음 = SUT 결함 또는 비교 조건 불일치).
- troubleshoot-failures 규칙: `clock shift not effective` → 범주 "환경/설정"(scope·탐지 확인 안내).

## 8. 1회 실행형(`one_shot`, REQ-534d)

### 8.1 경로
- prepare-test-env: `batch` 서비스(4a plain 렌더러), 샌드박스 내부 네트워크 유지.
- generate-batch-tests: `*BatchBlackBoxTest`, 템플릿 `BatchLauncher`에 plain 모드 추가(`launchPlainMain(tid, overrides)`).
- run-batch-job: 술어 `is_terminating_nonboot`로 수집, 사전 검사 `forms_precheck`의 Batch 상관 요구를 `one_shot`에서는 §8.3 프로브로 대체.

### 8.2 격리와 판정
- 테스트마다 스키마 `bbtg_<tid>`를 만들고(4a `TestSchema` 재사용, setup SQL을 그 스키마에 적용) `db_url` 역할 재정의로 그 스키마를 가리킨다. 외부 HTTP는 `base_url` 재정의로 WireMock `/t/<tid>/`.
- 판정: 종료 코드(`exit_code.mapping`: `System.exit(n)` 리터럴, 정상 반환 = 0, 잡히지 않은 예외 = 1) + 스키마 효과(행 수·값) + WireMock 요청 수. Spring Batch 메타 테이블을 보지 않는다.
- `db_url` 역할 재정의가 없으면(하드코딩 JDBC URL) `trigger_unavailable: one_shot db_url not overridable`(4b 비즈니스 JDBC 리터럴 규칙과 같음).

### 8.3 프로브
- `--probe-forms`가 1회 실행형을 프로브 스키마로 한 번 실행하고, 그 스키마에 쓰기 ≥ 1 또는 WireMock `/t/<probe-tid>/` 요청 ≥ 1을 확인한다. 둘 다 0이면 `override_unverified: one_shot overrides did not take effect`.
- 프로브 레지스트리(flock)·`entries[<이름>].verified` 규칙은 4a·4b와 같다.

## 9. 실패 관측(REQ-536d)
| scheduler | 실패 케이스 | 대조군 | 관측 |
|---|---|---|---|
| cron4j | 표식 행 setup으로 작업이 예외, `cron4j_fire` + `period_ms=2000` | 표식 없음 | cron4j는 예외를 잡고 계속 → 실패 뒤에도 시도 기록 증가(라이브러리 동작이 "지속") |
| cron-utils | 같은 표식, `cronutils_fire` + `period_ms=2000` | 표식 없음 | 루프가 예외를 잡지 않으면 `main` 스레드 종료 → 프로세스 종료·추가 효과 0, 잡으면 증가 |
| hand_rolled | 같은 표식(재정의 또는 시계 이동으로 1회 실행) | 표식 없음 | 반복 발화 수단이 없으므로 "지속 여부" = 실패 뒤 컨테이너 생존(실행 중) 여부 + 종료 시 종료 코드 |
| one_shot | 같은 표식 | 표식 없음 | 종료 코드 ≠ 0, 대상 롤백·오류 행(앱이 쓰면)·외부 호출 수 |
- 작업 실패 표식·시도 기록 테이블은 4b 규칙(`_MARKER_TABLE_RX`·`_ERROR_TABLE_RX`)을 그대로 쓴다. 시도 기록 테이블이 없는 앱은 지속 여부를 "다음 실행 효과 유무"로만 본다.
- 기대값(지속/중단)은 plan-tests가 정하지 않는다. 대조군 대비 관측된 차이를 단언하고, 루프가 예외를 잡는지는 탐지기가 `job.exception_handling ∈ {caught, propagates, unknown}`로 기록해 plan의 기대 방향에 쓴다(unknown이면 실패 케이스를 만들지 않고 `notes`에 사유).

## 10. 동거 작업
- F9 앱 안 동거: cron4j·cron-utils 등록은 `*_suppress`로 무력화, 자체 루프는 무력화 불가(4b §9.1 "스케줄러 없는 루프") → 효과 겹침이면 `coexisting_conflict:`, 아니면 `cohabitants_uncontrolled`.
- 다른 형태(F5·F8)와 한 `main`에 섞인 경우: 4b 규칙 그대로, F9 등록도 동거 목록에 들어간다.
- 시계 이동은 D8을 추가로 적용한다.

## 11. plan-tests
- `build_cron_main_plan`(신규, `build_scheduled_plan` kind 분기에 연결):
  - 상주형: `cronProperty_<m>`(externalized), `cronAgent_<m>`(hardcoded), `clockProperty_<m>`, `clockShift_<m>`, 실패 `failureContinues_<m>`·`failureControl_<m>`(§9).
  - 1회 실행형(`--entry-kind batch`): `oneShot_<m>`(happy: 종료 코드 0 + 효과), `oneShotFailure_<m>`(표식 → 종료 코드·롤백).
- 공통 expected: `trigger_path`, `min_effects`, `window_s`, `override_args` 또는 `agent`(액션·`period_ms`)·`clock`(target·scope).
- 원래 주기 오염 방지(REQ-533c 취지): `cronAgent_`·`clockShift_`는 증가분 ≥ 1만 단언하고, 원래 주기 > W_R 작업은 E2E가 "창 안 정확히 1회"를 독립 관측한다.

## 12. 테스트 전략(이중 루프)

### 12.1 fixture `tests/java-cron-main/`(앱 6개, 각자 Maven 단일 모듈, Java 17)
| 앱 | 내용 | 기대 |
|---|---|---|
| `cron-utils` | `ReportMain`: 설정 크론(`app.properties` `report.cron`, unix) 리포트 작업 + 하드코딩 `0 2 * * *` 정산 작업 + 하드코딩 매분 동거 감사 루프(효과 테이블 다름), 시도 기록·오류 테이블 | `cronutils.externalized`·`cronutils.hardcoded` F9 상주, 동거 무력화 |
| `cron4j` | `Cron4jMain`: 하드코딩 `0 3 * * *` Task + env `PURGE_CRON` 설정 Runnable + 매분 동거 | `cron4j.hardcoded`·`cron4j.externalized` |
| `hand-rolled` | `HrMain`: 리터럴 `LocalTime.of(2,0)` 분 단위 비교 루프(시각 기반 동거 없음, D8) | `clock.hardcoded` |
| `hand-rolled-config` | `HrcMain`: `app.properties` `close.time`(`HH:mm`) 설정 시각 비교 루프 | `clock.externalized` |
| `one-shot` | `ExportMain`: DB 읽기·쓰기 + HTTP 1회 호출 후 `System.exit(0)`, 오류 시 `System.exit(2)` | F9 `terminating`, `oneshot` |
| `cron-expression` | Spring `CronExpression` 자체 계산 루프 | `form == unknown`, `form_unknown:` |
- 앱마다 DB 스키마 SQL과 effects 테이블을 둔다. `SUT src/main/**`는 도구가 고치지 않는다(REQ-535).

### 12.2 E2E(`tests/e2e/forms/run_e2e.py`)
- **E2E-F9**(신규, 실측 × 1.5 예산): prepare → infra·agent 빌드 → analyze → generate → run.
  - 단언: cron-utils·cron4j 각 externalized/hardcoded green(REQ-534a·b), 원래 주기 > W_R 작업 창 안 정확히 1회(독립 관측), 동거 효과 0(REQ-542), hand_rolled 설정·리터럴 green(REQ-534c·537a), 시계 원복 독립 관측(REQ-537b, §7.3), one_shot green + 종료 코드 판정 + Batch 메타 테이블 부재 확인(REQ-534d), 실패/대조군 4쌍(REQ-536d), `cron-expression` unknown(REQ-502c), 진단 클래스 `ClockNotEffectiveDiagnosticTest`(scope를 일부러 비워 "clock shift not effective" 문구, REQ-537·§7.5), 소스 무수정(REQ-535a), 누수 0(REQ-595a).
- **E2E-F1**: `java-cron-main` 6앱 행(form·kind·scheduler·lifecycle·trigger.kind·injection.mode·readiness.kind).
- **E2E-F11**: `examples/forms/f9`(상주 + 1회 실행형 대표) check-test-code 통과 + plan 일치 + 지원 클래스 = 현재 템플릿.
- **E2E-F12**: README F9 행 `supported`, 1.8.0, 수치.
- 회귀: forms `--all`(≤ 1800초 — 넘으면 그룹 분할 판정 기록), `--regression`, batch·scheduled·listener(≤ 2700초)·dbjob `--all`, 직렬, 누수 0.

### 12.3 내부 루프
- selftest: forms 레지스트리·술어(common_lib), detect_cron_main 패턴별 양성·음성(inspect-batch), agent 액션·설정 v2 parity·시계 치환 단위(run-scheduled-job agent selftest — 샘플 앱 `java -javaagent` 실행, Docker 없음), cron_eval unix parity, plan-tests 케이스, check-test-code R-F4 clock, BatchLauncher plain 모드(fake docker), ScheduledLauncher `oneShotUnixCron`·clock 실패 문구.
- 하네스(`tests/run_tests.py`): `java-cron-main` 앱별 `--list`·단일 엔트리·plan·dependency-map·derive-test-data 사례, `plain-java` 음성 유지, `_STATIC_EXPECT`에 `cron-expression`.
- 골든: `tests/forms_golden.py` 기존 6 fixture diff 0(술어 전환·§3.4 정리 회귀 방지).

## 13. 오류 문구(새것)
| 상황 | 문구/사유 |
|---|---|
| 시계 이동 미적용 | `clock shift not effective: no app-scope time read (scope=<..>)` |
| 범위 밖 시각 읽기 | `trigger_unavailable: clock read outside app scope (<class>)` |
| cron-utils 사이트 모호 | `trigger_unavailable: cron-utils site ambiguous (<expr> @ <site>)` |
| 라이브러리 버전 | `trigger_unavailable: cron library version <v> not supported` |
| 1회 실행형 DB 재정의 불가 | `trigger_unavailable: one_shot db_url not overridable` |
| 1회 실행형 프로브 | `override_unverified: one_shot overrides did not take effect` |
| 시계 이동 동거 충돌 | `coexisting_conflict: clock shift would move cohabitant <name>` |
| per_entry lifecycle 누락 | `form_unknown: cron_main entry without lifecycle` |

## 14. 문서·버전
- README KO/EN: F9 행 `supported`(한계: 분 단위 방언 최대 60초+lead 대기, 시계 이동은 앱 범위 클래스만, cron4j `scheduleFile` 미지원, `CronExpression` 루프 unknown), agent 설명에 cron 액션·시계 치환 추가.
- `.claude-plugin/plugin.json` 1.8.0, `tests/expected_counts.py`(하네스 케이스 수·selftest 스위트 수·버전), CI 주석.
- SKILL.md: inspect-batch(`--cron-main`, F9 표), generate-scheduled-tests(cron 액션·clock 테스트 패턴·Q-규칙 "이동 시각 컬럼 비교 금지"), generate-batch-tests(one_shot plain 모드), run-scheduled-job·run-batch-job(F9 라우팅), check-test-code(R-F4 clock), troubleshoot-failures(신규 문구), `docs/batch-forms.md` §에 F9 worked example.
- 요구사항명세 역전파(§15).

## 15. 요구사항 역전파
- REQ-505 (a): "F9는 `cron_main`(1회 실행형도 같음)이며 lifecycle은 엔트리별(`one_shot`만 terminating)".
- REQ-516: 수용기준 (f) 추가 — "Given cron-utils 식이 동적이거나 (식, 호출 지점)이 모호, Then `trigger_unavailable:`"; (a)·(b)에 방언 기록.
- REQ-534 (a): 분 단위 방언은 최대 대기 60초 + lead, 관측 창 120초. (d): 테스트별 스키마 + `/t/<tid>/` 격리, 프로브 판정.
- REQ-537 (a): "시각 읽기가 앱 범위 클래스 안일 때"로 한정, (c) 추가 — "Given 이동이 적용되지 않음(앱 범위 시각 읽기 0), Then 실패 문구 `clock shift not effective`로 구분된다". (b)는 프로세스 종료 원복 + E2E 독립 관측으로 구체화.
- REQ-536 (d): scheduler별 관측 표(§9)로 구체화.
- REQ-552 (b): 시계 이동 설정도 launcher 소유(R-F4 확장).
- REQ-ID 추가 없음.

## 16. 위험과 완화
| 위험 | 완화 |
|---|---|
| 시계 치환이 앱 시각 데이터를 수 시간 어긋나게 기록 | 테스트는 행 수·값만 단언(§7.2), 원복 독립 관측 |
| 대형 앱 변환 비용(수천 클래스) | 상수 풀 사전 필터(§7.1), 범위 = 패키지 접두 |
| cron 라이브러리 내부 구현 변경 | 버전 목록 고정, transform 실패 fail closed |
| 분 단위 크론 대기로 E2E 시간 증가 | 창 120초는 분 단위 엔트리만, CASE_BUDGET 실측 반영, forms `--all` 1800초 초과 시 그룹 분할 판정 |
| ttn 첫 호출이 로그용 호출에 소비 | (식, 호출 지점) 일치(§5.1) — 대기 직전 호출 지점만 대상 |
| `per_entry` lifecycle이 기존 라우팅을 깨뜨림 | 술어 전환을 독립 task로, 골든 diff 0 |

## 부록 A. 스파이크 결과 요약(2026-10-24)
- Q1 시계 이동: 14개 변형 중 13개가 1.6~2.7초 안에 02:00 작업 발사(범위 밖 1개는 의도대로 미발사). 필수: `ignore(none())`(합성 메서드), ASM(`new Date()`·메서드 참조). `nanoTime`·`sleep`·H2 시각 불변. 오버헤드 고정 ≈ +320ms, 클래스당 ≈ 4.8ms.
- Q2 cron4j: `schedule(SchedulingPattern,Task)` advice로 발사(start 뒤 1.4ms)·억제(no-op Task) 확인, `deschedule` 방식 폐기.
- Q3 cron-utils: `forCron` 매핑 + `timeToNextExecution/nextExecution` 반환 덮어쓰기로 발사(2.09s)·억제(36500일) 확인. 시계 이동만으로는 동거 억제 불가·목표 시각 하나뿐이라 보조.
- Q4 식별자: 시계 = 패키지 접두, cron4j = 호출 지점(+패턴·Task FQCN, 람다 클래스명 금지), cron-utils = (식, 호출 지점).
