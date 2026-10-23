# 배치 실행 형태 확장 4b — 즉시 실행 agent · 비 Boot Quartz(F3·F5) · Timer·Executor(F7·F8) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg가 F3(비 Boot Spring Quartz)·F5(순수 Java Quartz)·F7(Boot Timer·Executor·`TaskScheduler`)·F8(순수 Java Timer·Executor)을 탐지하고, 하드코딩 스케줄은 bbtg Java agent로, 설정값 스케줄은 재정의로, Quartz JDBC는 `SCHED_NAME` 포함 nudge로 W_R 안에 실행해 블랙박스 테스트한다. 비 Boot 상주 SUT는 샌드박스에서 준비 신호로 준비를 판정한다. 1·2·3a·3b·4a 판정은 바꾸지 않는다(4a `strictExport`만 폴백으로 지원 전환).

**Architecture:** `batch-forms-expansion`(HEAD `805642d`) 위 `batch-forms-4b` 브랜치.
- 즉시 실행: `skills/run-scheduled-job/agent/`(Java 17, ByteBuddy 1.14.19를 격리 로더에 싣고 부트스트랩 `Hook`만 JDK 클래스에서 부름). 테스트별 `docker/bbtg-agent-cfg/<tid>.properties`(launcher가 쓰고 지움). 계획 `common_lib/agent_plan.py`.
- 탐지: `inspect-batch/detect_quartz_plain.py`(F3·F5, `common_lib/quartz_props.py`), `inspect-batch/detect_executor.py`(F7·F8), 준비 신호 `common_lib/readiness.py`, 런처 `main` = 어댑터 `resident_main`.
- 실행: 비 Boot `scheduled` 서비스(`render_plain.render_scheduled_service`, 샌드박스만), `ScheduledLauncher` 비 Boot 분기(주입 via·DB role·`fireAt`·`awaitReady`·agent·nudge), `run-scheduled-job` 비 Boot 사전 검사·`--build-agent`.

**Tech Stack:** Python 3.9+(스킬), Java 17(템플릿·agent·fixture), ByteBuddy 1.14.19, Quartz 2.3.2(+slf4j-api 1.7.36), Spring Framework 6.1.14(+spring-context-support 6.1.14), Spring Boot 3.2.5, HikariCP 5.1.0, mysql-connector-j 8.0.33, JUnit Jupiter 5.10.2, maven-compiler 3.13.0·surefire 3.2.5·jar 3.3.0·dependency 3.6.1, MySQL 8, Docker compose v2, WireMock 3.5.4, JaCoCo(로컬 공통 버전). 모두 `~/.m2` 캐시(2026-10-22 확인 — 구현자는 첫 사용 전에 `ls ~/.m2/repository/<group>/<artifact>/<ver>`로 재확인하고 없으면 같은 마이너의 캐시 버전으로 바꾸고 보고한다).

**Spec:** `docs/superpowers/specs/2026-10-22-batch-forms-4b-design.md`(binding, §17 리뷰 반영본) — 4a spec `docs/superpowers/specs/2026-10-20-batch-forms-4a-design.md`(§18 정오표 포함)이 선행 계약이다.
**요구사항명세:** `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md` — "단계"에 4b가 들어간 REQ(§"4b 대상" 아래 목록).

**4b 대상 REQ(분모):** REQ-504(d2·e2), 505(executor_task·비 Boot quartz_job), 502(b forms-mixed), 511, 512, 514, 515, 520, 521(폴백), 524(b), 525(b), 531, 533, 536(a·b·c), 541(a 나머지·b), 542(4b 검증), 552(b 즉시 실행), 571(F3·F5·F7·F8) — 그리고 4a 34/34 유지, REQ-590~596 재확인.

## Global Constraints

- **worktree**: `/Users/changjoonbaek/workspace_claude-code/bbtg/.claude/worktrees/batch-forms-4b`, 브랜치 `batch-forms-4b`. 모든 명령은 이 디렉터리에서 평범한 형태로 실행한다. `git -C`·다른 저장소로 `cd`·변수로 계산한 경로를 넣은 명령·복잡한 파이프를 쓰지 않는다(worktree 가드가 거부). 복잡한 처리는 scratchpad의 Python/셸 스크립트 파일로 실행한다(한글 줄이 있으면 `# -*- coding: utf-8 -*-`).
- **JDK**: 기본 `java`는 11이다. Java 단계(fixture 빌드, Java selftest, agent 빌드, E2E)는 앞에 `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH"`를 붙인다.
- **회귀 실행 순서**: `python3 tests/run_tests.py`를 **먼저**, 그다음 `python3 tests/run_selftests.py`. `--skill`은 값 하나.
- **기준선(HEAD `805642d`, JDK17)**: `run_tests.py` 90/90, `run_selftests.py` 21/21(스위트별 수치는 Task 0 Step 1이 `.superpowers/sdd/2026-10-22-batch-forms-4b/baseline.md`에 기록). 2026-10-22 실측 스위트별: assess-coverage 55, check-test-code 325, common_lib 542, dependency-map 54, derive-test-data 69, find-external-calls 37, generate-dbjob-tests 143, generate-listener-tests 108, generate-scheduled-tests 157, inspect-batch 671, mutate-red-params 54, plan-tests 196, prepare-test-env 172, run-batch-job 226, run-dbjob-tests 179(+1 skip), run-listener-tests 130(+1 skip), run-scheduled-job 90(+1 skip), server-coverage 38, troubleshoot-failures 45, assess-mutation·scan-test-assets(수치 미출력). 모든 task 뒤 각 스위트는 기준선 이상이고 실패 0이다. 기존 skip 3건 외에 새 skip을 만들지 않는다.
- **최종 수치**: `run_tests.py` = 90 + 4b 하네스 케이스(Task 2~5가 확정, 각 task 보고서에 누적 수 기록), `run_selftests.py` 21/21(새 스위트 없음), `python3 -m compileall -q skills tests` 0, 스킬 29개, plugin **1.7.0**.
- **Python 3.9 문법**: `from __future__ import annotations` 아래에서만 `list[str]`·`X | None` 어노테이션. `match` 금지. 새 selftest는 batch-map을 스스로 만들거나 커밋된 입력만 읽는다(CI `compat-py39`는 tree-sitter 없이 selftest만 돈다).
- **E2E 직렬**: `tests/e2e/*/run_e2e.py`는 한 번에 하나. 호스트 포트 MySQL 13307·WireMock 9091 공유. 시작 전 `docker ps`로 다른 세션 컨테이너 확인, 남의 것은 건드리지 않는다.
- **정리 범위**: Docker 정리는 RUN_ID 라벨(`bbtg.run=<RUN_ID>`)·이 세션 compose 프로젝트·프로브 라벨로만. `docker rm $(docker ps -aq)`·`docker system prune`·넓은 `pkill` 금지. agent cfg(`docker/bbtg-agent-cfg/<tid>.properties`)·overlay(`docker/bbtg-overlay/<tid>/`)는 자기 tid만 지운다.
- **사유 접두 닫힌 집합**: 새 접두 없음. `forms.add_reason()`만 쓴다. 4b가 쓰는 접두: `trigger_unavailable:`, `quartz_sched_ambiguous:`, `readiness_unknown:`, `external_url_hardcoded:`, `config_source_dynamic:`, `jdbc_url_hardcoded:`, `form_unknown:`, `runtime_unknown:`, `override_unverified:`, `dialect_unsupported:`, `build_unsupported:`, 3b `coexisting_conflict:`.
- **허용 문자**: `JAVA_TOOL_OPTIONS` `-D` 키 `[A-Za-z0-9._-]+`, 값 `[A-Za-z0-9._:/?&=%@+,-]+`(4a). agent 설정 키 `[A-Za-z0-9._]+`, 값 `[A-Za-z0-9._$#:,-]*`. env 키 `[A-Z_][A-Z0-9_]*`.
- **SUT 소스 무수정(REQ-535)**: fixture·사용자 프로젝트의 `src/main/**`, `pom.xml`, `build.gradle*`, `src/main/resources/**`를 어떤 단계도 쓰지 않는다. 쓰기 허용: `docker/**`, `.bbtg/**`, `target/**`, `src/test/**`.
- **Boot 불변(REQ-594)**: 기존 4 fixture(`springboot-batch`·`springboot-scheduled`·`springboot-listener`·`springboot-dbjob`)와 4a fixture(`spring-batch-plain`·`springboot-resident`)의 inspect·prepare-test-env 산출에서 신규 필드(`tests/forms_golden.py` `EXCLUDED_TOP`·`EXCLUDED_NESTED` — 4b 신규 필드 `readiness`·`agent`·`injection.mode`·`isolation.components`·`site`·`task`를 Task 0에서 추가)를 뺀 나머지는 골든과 같다. 예외는 spec §15의 `strictExport`(Task 14)뿐이며, 그 골든 변경은 그 task가 이유와 함께 갱신한다.
- **명명**: F3·F5·F7·F8 테스트 클래스 `<pascal_name>ScheduledBlackBoxTest`(새 접미사 없음). 비 Boot Quartz `name = <SCHED_NAME>/<group>.<name>`, `file_stem = quartz_file_stem(group,name) + "-" + kebab(SCHED_NAME)`. executor `name = <RegistrarFQN>#<method>@<k>`, `file_stem = scheduled_file_stem(class,method)` + (그 메서드 사이트가 2개 이상이면 `-<k>`), `pascal_name = <Class><Method>` + (2개 이상이면 `<k>`). compose 서비스 `db`, `wiremock`, `batch`, `scheduled`(비 Boot는 `bbtg-sandbox`만), `scheduled-inject`(Boot만). agent jar `docker/bbtg-agent/`, cfg `docker/bbtg-agent-cfg/<tid>.properties`, readiness 설정 `.bbtg/forms-readiness.json`.
- **SKILL.md 표식**: 4b 생성 패턴은 `skills/generate-scheduled-tests/SKILL.md`의 기존 `<!-- forms:begin -->` … `<!-- forms:end -->` 안에 둔다.
- **selftest 형식**: `check(name, actual, expected)` 3인자(`scan-test-assets`만 4인자). 이름 `REQ-5xx[a-z]: <설명>`. 생성된 Java 테스트에는 REQ-ID를 넣지 않는다.
- **이중 루프와 red 기간**: E2E(Task 2)와 하네스 red 케이스(Task 3·4·5)는 기능보다 먼저 쓰고 약화하지 않는다. 출력 형식 가정이 틀렸을 때만 매칭을 고치고, 동작이 틀리면 제품 코드를 재현 테스트와 함께 고친다. **task 완료 조건의 "실패 0"은 기존 케이스 + 이미 소유 task가 끝난 4b 케이스에 적용한다.** 소유 task가 아직 남은 4b red 케이스는 허용하며, 각 보고서에 "남은 red 목록(케이스 id → 소유 task)"을 적는다(4a의 "E2E red 기간"과 같은 규칙). 브랜치는 push하지 않으므로 중간 커밋의 red는 CI에 닿지 않는다. 하네스 red 케이스의 소유: F3·F5 → Task 8, F7·F8·mix → Task 9, `dependency-map`·`derive-test-data`·`plan-tests` 케이스 → Task 10, `prepare-test-env(...)` → Task 11, `check-test-code(rf3/rf4-*)` → Task 15.
- **변이 시험**: 각 task의 리뷰어는 새 단언 중 최소 3개에 대해 제품 코드를 일부러 망가뜨려(변이) 테스트가 실패하는지 확인하고 결과를 리뷰에 적는다(4a에서 실패할 수 없는 단언이 반복 발견됨).
- **언어·커밋**: 산문·주석은 한국어, 식별자·커밋 메시지는 영어. 모든 커밋 메시지는 다음 두 줄로 끝난다.
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU
  ```

## Review Focus

spec이 함의하지만 task 테스트가 놓치기 쉬운 입력·실패 모드(가장 위험한 것부터). 각 줄의 고정 테스트는 소유 task에 넣었다.

1. **같은 메서드 안 사이트 여러 개 + 여러 줄 체인 호출** — 정적 `site.line`과 런타임 `StackWalker` 줄이 어긋나면 "agent target not registered"로 모든 agent 테스트가 깨진다. → Task 1 JVM 시나리오(체인 호출 사이트), Task 9 selftest `REQ-515a: chained call site line = method token line`.
2. **같은 JobKey를 가진 두 스케줄러** — 산출물 파일 덮어쓰기·잘못된 스케줄러 발화. → Task 8 selftest `REQ-511d: same JobKey in two schedulers → distinct name/file_stem`, Task 1 JVM 시나리오(스케줄러 이름 불일치 시 무동작).
3. **env를 상속하지 않는 테스트 JVM** — 비밀 마스킹이 조용히 빠지고 DB 주입이 사라짐. → Task 12 selftest `REQ-524b: forms marker without BBTG_SCHED_* env → IllegalStateException`.
4. **준비가 발화 시각 직전에 끝나는 느린 비 Boot 앱** — 재정의 크론 1회 발화를 놓쳐 flaky. → Task 12 selftest `REQ-531e: ready within 5s of fireAt → ready-too-close AssertionError`.
5. **`.bbtg/forms-readiness.json`의 손상·없는 선택자** — 조용히 무시하면 `readiness_unknown:`이 아닌 잘못된 신호로 진행. → Task 7 selftest `REQ-520b: corrupt readiness file → exit 2`, `REQ-520b: unknown selector → exit 2`.

---

## 파일 구조

| 파일 | 책임 | Task |
|---|---|---|
| `skills/common_lib/forms.py` | F3·F5·F7·F8 등록, `RESIDENT_KINDS` 유도, `is_nonboot`·`kinds_of`·`nonboot_signals_present` | 0, 6 |
| `skills/common_lib/runtime_adapters/{base,boot,spring,plain}.py` | `readiness_kinds`, `resident_main` | 6 |
| `skills/common_lib/config_sources.py` | `sysenv`, 대입식 역추적, `local_override`, role `schedule`·`cohabitant_schedule` | 6 |
| `skills/common_lib/quartz_props.py`(신설) | Quartz 설정 읽기·병합 | 6 |
| `skills/common_lib/readiness.py`(신설) | 준비 신호 선택, 설정 파일 | 7 |
| `skills/common_lib/agent_plan.py`(신설) | agent 계획·직렬화 | 7 |
| `skills/run-scheduled-job/agent/src/**`(신설), `agent_build.py`(신설) | agent, 빌드 | 1 |
| `skills/inspect-batch/detect_quartz_plain.py`(신설) | F3·F5 | 8 |
| `skills/inspect-batch/detect_executor.py`(신설) | F7·F8 | 9 |
| `skills/inspect-batch/cli.py`, `render.py` | 배선·선택자·옵션 | 7, 8, 9 |
| `skills/common_lib/entry_point.py`, `skills/{plan-tests,dependency-map,scan-test-assets,derive-test-data}/cli.py` | 하류 | 10 |
| `skills/prepare-test-env/{cli,render_plain}.py` | 비 Boot `scheduled`, DDL, 별칭 | 11 |
| `skills/generate-scheduled-tests/templates/{ScheduledLauncher,QuartzMeta}.java` | 비 Boot 실행 | 12 |
| `skills/run-scheduled-job/cli.py` | 사전 검사·빌드·sys props·누수 | 13 |
| `skills/run-batch-job/{probe_forms,cli}.py` | 폴백·레지스트리·YAML | 14 |
| `skills/check-test-code/cli.py`, `skills/troubleshoot-failures/cli.py` | R-F3·R-F4·분류 | 15 |
| `commands/{create,run}.md`, `skills/generate-scheduled-tests/SKILL.md`, `skills/run-scheduled-job/SKILL.md` | 라우팅·생성 패턴 | 16 |
| `tests/{spring-quartz-plain,java-quartz,springboot-executor,java-executor,forms-mixed}/`, `tests/forms-static/*`, `tests/validate-fixtures/*` | fixture | 3, 4, 5 |
| `tests/run_tests.py`, `tests/forms_golden.py` | 하네스·골든 | 0, 3, 4, 5 |
| `tests/e2e/forms/run_e2e.py` | E2E | 2, 17~19 |
| `tests/e2e/listener/run_e2e.py`, `tests/e2e/batch/run_e2e.py` | L16 축소 | 20 |
| `examples/forms/{f3,f5,f7,f8}/` | 고정 산출물 | 17, 18 |
| README KO/EN, `docs/batch-forms.md`, `.claude-plugin/plugin.json`, CI 주석, E2E docs_check | 문서·수치 | 21 |

---

### Task 0: 기준선 기록 + 확장성 정리(kind·runtime 하드코딩 제거) + lint 대상 확대

**REQ-IDs:** REQ-580b, REQ-581, REQ-594 (4a 후속 11·12 — 동작 불변 리팩터)

**Files:**
- Modify: `skills/common_lib/forms.py`, `skills/run-batch-job/cli.py`(`nonboot_maps`·`is_nonboot`·`forms_precheck`·`forms_config`), `skills/run-batch-job/probe_forms.py`(프로브 대상 선택), `skills/inspect-batch/cli.py`(`kinds` 튜플, 런타임 분기), `skills/inspect-batch/detect_resident.py`(`apply_blocking` kind 튜플), `skills/plan-tests/cli.py`(`SCHEDULED_KINDS`), `skills/common_lib/runtime_adapters/lint.py`(`FORMS_TARGETS`), `skills/troubleshoot-failures/cli.py`·`skills/plan-tests/cli.py`·`skills/prepare-test-env/cli.py`의 형태 리터럴, `tests/forms_golden.py`(4b 제외 필드)
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  - `forms.kinds_of(family: str) -> tuple[str, ...]` — 그 family의 FORMS kind 집합(정렬, 중복 제거).
  - `forms.is_nonboot(entry: dict) -> bool` — `entry.get("runtime") in ("spring", "plain")`.
  - `forms.RESIDENT_KINDS` — `FORMS` lifecycle에서 유도한 정렬 튜플(지금 `("scheduled_method","quartz_job","resident_loop")`에서 `("quartz_job","resident_loop","scheduled_method")`로 순서만 바뀐다 — 사용처 `forms.py`·`detect_resident.apply_blocking`은 멤버십 검사뿐이다). `forms.ALL_KINDS` — FORMS kind 전체 정렬 튜플. `forms.LIST_BASE_KINDS = ("batch_job","runner","scheduled_method","quartz_job")`.
  - `forms.TERMINATING_NONBOOT_KINDS` — `tuple(sorted({f.kind for f in FORMS.values() if f.lifecycle == "terminating" and set(f.runtimes) & {"spring","plain"}}))`(지금 `("batch_job",)`).
  - `forms.nonboot_signals_present(project: Path, runtime: str) -> bool` — 그 runtime을 가진 FORMS 형태의 `signals` 리터럴 중 하나라도 `src/main/**`(java·xml·properties)에 있으면 True. 이 task에서는 F2 신호만 있으므로 지금의 `batch.present` 판정과 결과가 같아야 한다(Task 11이 게이트로 쓴다).

- [ ] **Step 1: 기준선 실측** — JDK17 접두로 `python3 tests/run_tests.py`, `python3 tests/run_selftests.py`를 돌려 스위트별 통과 수를 `.superpowers/sdd/2026-10-22-batch-forms-4b/baseline.md`에 표로 쓴다(이 파일은 gitignore 위치). lint 세 줄(`missing_targets`·`scan_runtime`·`scan_forms`)도 기록.
- [ ] **Step 2: 실패 테스트** — `skills/common_lib/selftest.py` 끝(요약 출력 앞)에 추가:

```python
from common_lib import forms as _f4b
check("REQ-580b: RESIDENT_KINDS derived from FORMS lifecycle", _f4b.RESIDENT_KINDS, ("quartz_job", "resident_loop", "scheduled_method"))   # Task 6 이 executor_task 포함 4종으로 갱신
check("REQ-580b: kinds_of(scheduled)", _f4b.kinds_of("scheduled"), ("quartz_job", "resident_loop", "scheduled_method"))   # Task 6 이 executor_task 포함 4종으로 갱신
check("REQ-580b: kinds_of(batch)", _f4b.kinds_of("batch"), ("batch_job", "runner"))
check("REQ-580b: is_nonboot", [_f4b.is_nonboot({"runtime": r}) for r in ("boot", "spring", "plain", None)], [False, True, True, False])
check("REQ-580b: TERMINATING_NONBOOT_KINDS", _f4b.TERMINATING_NONBOOT_KINDS, ("batch_job",))
check("REQ-580b: nonboot_signals_present(spring-batch-plain, spring)", _f4b.nonboot_signals_present(_FX_PLAIN, "spring"), True)
check("REQ-580b: nonboot_signals_present(springboot-resident, spring)", _f4b.nonboot_signals_present(_FX_RES, "spring"), False)
from common_lib.runtime_adapters import lint as _lint4b
check("REQ-580b: lint FORMS_TARGETS covers troubleshoot/plan-tests/prepare-test-env cli",
      all(t in _lint4b.FORMS_TARGETS for t in ("skills/troubleshoot-failures/cli.py", "skills/plan-tests/cli.py", "skills/prepare-test-env/cli.py")), True)
```

- [ ] **Step 3: red 확인** — `python3 tests/run_selftests.py --skill common_lib` → 위 8건 FAIL(AttributeError 포함).
- [ ] **Step 4: 구현**
  - `forms.py`: 위 Interfaces 구현. `RESIDENT_KINDS`를 유도식으로 바꾼다.
  - 하드코딩 교체(동작 불변): `run-batch-job/cli.py`의 `kind == "batch_job" and runtime in ("spring","plain")` → `kind in forms.TERMINATING_NONBOOT_KINDS and forms.is_nonboot(m)`(같은 패턴 전부 — `grep -n '"spring", "plain"\|("spring","plain")' skills/run-batch-job/*.py`), `probe_forms.py`도 같게. `inspect-batch/cli.py`의 `kinds` 요약: 기본 키 4개(`batch_job`,`runner`,`scheduled_method`,`quartz_job` — 지금 리터럴, 상수 `forms.LIST_BASE_KINDS`로 옮김)는 그대로 두고, 그 밖의 kind(`resident_loop`, Task 6 뒤 `executor_task`)는 지금처럼 **개수가 있을 때만** 키를 추가한다(`for k in forms.ALL_KINDS: if k not in LIST_BASE_KINDS and n[k] > 0`). 골든 `kinds`가 바뀌면 안 된다. `detect_resident.apply_blocking`의 kind 튜플 → `("batch_job","runner") + forms.RESIDENT_KINDS`. `plan-tests SCHEDULED_KINDS` → `forms.kinds_of("scheduled")`.
  - lint: `FORMS_TARGETS`에 `skills/troubleshoot-failures/cli.py`, `skills/plan-tests/cli.py`, `skills/prepare-test-env/cli.py`를 더하고, `scan_forms`가 그 파일에서 찾는 형태 리터럴(예: `CommandLineJobRunner`, `JOB_NOT_PROVIDED`)을 `forms.signal("F2", "launcher_simple")` 등 레지스트리 참조로 옮긴다. 새 신호가 필요하면 `_F2_SIGNALS`에 키를 더한다(예: `"exit_not_provided": "JOB_NOT_PROVIDED"`).
  - `tests/forms_golden.py`: `EXCLUDED_TOP`에 `readiness`, `agent`, `task`, `site`, `external_hosts`, `lock_key`; `EXCLUDED_NESTED`에 `injection.mode`, `isolation.components`(기존 구조를 따라 추가). 그리고 **4a fixture 두 개(`spring-batch-plain`·`springboot-resident`)를 골든 대상 `FIXTURES`에 더하고** 이 task의 HEAD에서 기준선을 캡처해 `tests/golden/forms-baseline/`에 커밋한다(4b 변경 전 상태). 허용된 4b 변경은 경로 단위 예외 표 `ALLOWED_4B_DIFFS = {("spring-batch-plain", "strictExport"): ["overrides[*].via", "generation", "generation_reasons", "probe.verified"]}`(Task 14가 채움 — 그 밖의 diff는 실패)로만 둔다. 하네스 `inspect-batch(forms-golden)`·`prepare-test-env(forms-golden)`가 6 fixture를 비교한다.
- [ ] **Step 5: green** — `python3 tests/run_tests.py`(90/90, 골든 `inspect-batch(forms-golden)`·`prepare-test-env(forms-golden)` 포함), `python3 tests/run_selftests.py`(21/21, 기준선 이상), lint 세 줄 `[]`.
- [ ] **Step 6: Commit** — `refactor(forms-4b): derive kind sets from the form registry; widen forms lint targets`

---

### Task 1: bbtg Java agent + `run-scheduled-job --build-agent` — opus

> 순서: agent는 E2E·생성 테스트가 소비하는 인프라이고 자체 실제 JVM selftest(red→green)를 가지므로 E2E 외부 루프(Task 2)보다 앞에 둔다. Task 2의 red 확인은 agent 유무와 무관하다.

**REQ-IDs:** REQ-531d, REQ-533b, REQ-533c, REQ-542a (agent 동작), REQ-523b (JaCoCo 공존)

**Files:**
- Create: `skills/run-scheduled-job/agent/src/io/bbtg/agent/Premain.java`, `.../agent/boot/Hook.java`, `.../agent/impl/{Installer,AgentConfig,SiteMatcher,QuartzControl,Log}.java`
- Create: `skills/run-scheduled-job/agent_build.py`
- Create: `skills/run-scheduled-job/selftest_support/AgentScenario.java`(selftest용 프로그램)
- Modify: `skills/run-scheduled-job/cli.py`(`--build-agent` 인자·모드), `skills/run-scheduled-job/selftest.py`
- Test: `skills/run-scheduled-job/selftest.py`

**Interfaces:**
- Produces:
  - `agent_build.AGENT_BYTE_BUDDY = "1.14.19"`, `agent_build.build_agent(out_dir: Path, javac: str, m2: Path = Path.home()/".m2") -> dict` — `{built: bool, digest: str, files: [...]}`; 같은 다이제스트면 `built=False`. ByteBuddy jar를 못 찾고 `mvn dependency:copy`도 실패하면 `AgentBuildError`.
  - `agent_build.source_digest() -> str`(agent 소스 + ByteBuddy jar 내용 sha256), `agent_build.check_built(out_dir) -> Optional[str]`(문제 문구 또는 None — Task 13 사전 검사가 쓴다).
  - 출력 레이아웃 `<out_dir>/{bbtg-agent.jar, bbtg-agent-boot.jar, bbtg-agent-impl.jar, lib/byte-buddy-1.14.19.jar, build.json}`.
  - agent 설정 형식: spec §4.3(키 `version`, `site.<n>.{id,class,method,line,action,period_ms}`, `quartz.<n>.{sched,fire,pause}`). Java `AgentConfig.parse(Properties)`가 허용 문자 밖이면 `IllegalArgumentException`.
  - stderr 신호(정확한 문구): `BBTG_AGENT ready version=1 sites=<n>`, `BBTG_AGENT applied site=<id> action=<fire|suppress>`(첫 일치), `BBTG_AGENT applied site=<id> action=<…> count=<k>`(k ≥ 2), `BBTG_AGENT quartz sched=<s> action=<fire|pause> keys=<k1,k2> result=<ok|error:<msg>>`, `BBTG_AGENT error=<msg>`.
  - CLI: `run-scheduled-job --build-agent [--docker-compose <file>]` → `<compose dir>/bbtg-agent/`. exit 0(빌드/최신), 3(ByteBuddy 없음·javac 17 미만·컴파일 실패).

- [ ] **Step 1: 스파이크 참고** — 스파이크 코드(spec §4.6, 버리는 코드)는 컨트롤러 scratchpad `spike-agent/`에 있다(경로는 디스패치가 준다). 구조(Premain → 부트스트랩 append → 격리 `URLClassLoader(parent=platform)` → `Installer.install`)와 ByteBuddy 설정(`RETRANSFORMATION`, `disableClassFormatChanges`, `InitializationStrategy.NoOp`, `TypeStrategy.Default.REDEFINE`, `ignore(none())`)을 그대로 쓰고, 여기에 `.assureReadEdgeTo(inst, Hook.class)`를 더한다.
- [ ] **Step 2: 실패 테스트(시나리오 프로그램)** — `selftest_support/AgentScenario.java`는 인자 `<scenario>`를 받아 아래를 한 JVM에서 수행하고 결과를 stdout 한 줄씩(`RESULT <key>=<value>`) 찍는다.
  - `main-sites`: (a) `Executors.newSingleThreadScheduledExecutor().scheduleAtFixedRate(r1, 60, 600, SECONDS)` — 사이트 FIRE(한 줄) (b) 같은 메서드 `schedule(r2, 60, SECONDS)` — 사이트 없음(무변경) (c) **여러 줄 체인 호출** `exec\n    .scheduleWithFixedDelay(r3,\n        60, 600, TimeUnit.MINUTES)` — 사이트 FIRE + `period_ms=500`(MINUTES 단위 등록 → MILLISECONDS 변환) (d) `new Timer().scheduleAtFixedRate(t1, 60000, 600000)` — FIRE + `period_ms=500`(양수 보존) (e) `new Timer().schedule(t2, 60000, 600000)` — FIRE + `period_ms=500`(fixed-delay: 내부 음수 보존) (f) `schedule(r4, 1, SECONDS)` — SUPPRESS (g) 16스레드가 동시에 사이트 (a)와 같은 줄을 부르는 헬퍼 메서드 호출 — 각 등록 FIRE(헬퍼 사이트) (h) Quartz `StdSchedulerFactory`(RAM, `instanceName=qa`)에서 **start 먼저**, 그다음 `scheduleJob(job "g.fireMe", cron "0 0 3 * * ?")` (i) 두 번째 스케줄러(`instanceName=qb`)에 같은 JobKey `g.fireMe` 등록 후 start — 설정의 `quartz.1.sched=qa`이므로 qb의 Job은 실행되지 않아야 함 (j) qa의 `g.pauseMe`(cron `*/1 * * * * ?`, 매초)를 `quartz.1.pause` 대상으로 — 실행 0. 3초 대기 후 카운터를 찍고 **모든 자원을 정리한 뒤 `System.exit(0)`**한다(모든 `Timer`·`ExecutorService`·`Scheduler`를 변수로 보관하고 `finally`에서 `timer.cancel()`, `shutdownNow()` + `awaitTermination(5s)`, `scheduler.shutdown(false)` — 익명 `new Timer()` 금지; selftest는 프로세스가 30초 안에 끝나는지 단언 `REQ-533b: scenario JVM exits within 30s`). 카운터: `r1`·`r3`·`t1`·`t2` 실행 수, `r2`·`r4` 실행 수(0이어야), `helper` 실행 수(16), `qa.fireMe` 1, `qb.fireMe` 0, `qa.pauseMe` 0, `t1_period_ms`·`t2_period_ms`(TimerTask 두 번째 실행 시각 간격으로 측정 — 500±300).
  - `bad-config`: 설정 파일에 `site.1.class=a b`(공백) → JVM이 시작하지 못해야 함.
  - selftest(`skills/run-scheduled-job/selftest.py`)에 JDK17 블록을 추가: `agent_build.build_agent(tmp)` → `javac`로 `AgentScenario` 컴파일(classpath = quartz-2.3.2 + slf4j-api-1.7.36, `~/.m2`에서 찾고 없으면 **FAIL**로 보고) → 정적 사이트 줄을 소스에서 계산(메서드명 토큰 `scheduleAtFixedRate`·`scheduleWithFixedDelay`·`schedule`이 있는 줄 — 체인 호출 (c)는 `.scheduleWithFixedDelay(`가 있는 둘째 줄)해 cfg를 만들고 `JAVA_TOOL_OPTIONS="<jacoco agent> -javaagent:<out>/bbtg-agent.jar=<cfg>"`로 실행. 검사 이름:
    - `REQ-533b: STPE fire site runs immediately (r1>=1)`, `REQ-533b: unmatched registration unchanged (r2==0)`, `REQ-533b: chained-call site line matches (r3>=2 with period_ms)`, `REQ-533b: MINUTES-unit period_ms honored`, `REQ-533b: Timer fixed-rate fire + period sign kept`, `REQ-533b: Timer fixed-delay fire + period sign kept`, `REQ-542a: suppress site never runs (r4==0)`, `REQ-533c: concurrent registrations all fired (helper==16), applied once + count lines`, `REQ-531d: quartz fire works when start precedes scheduleJob (qa.fireMe==1)`, `REQ-531d: other scheduler with same JobKey untouched (qb.fireMe==0)`, `REQ-542a: quartz pause (qa.pauseMe==0)`, `REQ-523b: JaCoCo exec written alongside bbtg agent`, `REQ-533b: bad agent config fails JVM startup + BBTG_AGENT error=`, `REQ-533b: build_agent idempotent (second call built=False)`, `REQ-533b: rebuild replaces non-empty output dir (changed digest)`, `REQ-533b: two concurrent build_agent calls → one consistent output`, `REQ-531d: quartz 2.5.x scenario`(Quartz 2.3.2는 필수 — 없으면 FAIL. 2.5.x는 `~/.m2`에 있을 때만 같은 시나리오를 한 번 더 돌고, 없으면 검사 자체를 만들지 않는다 — SKIP 항목을 늘리지 않음).
- [ ] **Step 3: red 확인** — `python3 tests/run_selftests.py --skill run-scheduled-job` → 새 검사 FAIL(agent 소스 없음).
- [ ] **Step 4: 구현** — 핵심 advice(STPE·Timer)는 아래 형태다. `Hook`(부트스트랩)은 의존성 없는 정적 클래스다.

```java
package io.bbtg.agent.boot;
public final class Hook {
    /** kind: 1=STPE, 2=Timer. 반환: {delay, period, unitOrdinal} 재작성 결과(STPE) 또는 {time, period}(Timer). null 이면 원래 값. */
    public static volatile java.util.function.Function<long[], long[]> schedule;
    public static volatile java.util.function.Consumer<Object[]> quartz;   // {phase(String: "start-enter"|"start-exit"|"added"), QuartzScheduler}
    public static long[] onSchedule(long[] args) { java.util.function.Function<long[], long[]> h = schedule; return h == null ? null : h.apply(args); }
    public static void onQuartz(String phase, Object scheduler) { java.util.function.Consumer<Object[]> h = quartz; if (h != null) h.accept(new Object[]{phase, scheduler}); }
}
```

```java
// impl/Installer.java 의 advice (readOnly=false 로 인자 재작성)
public static class StpeRateAdvice {   // scheduleAtFixedRate / scheduleWithFixedDelay (Runnable, long, long, TimeUnit)
    @Advice.OnMethodEnter static void enter(@Advice.Argument(value = 1, readOnly = false) long initial,
                                            @Advice.Argument(value = 2, readOnly = false) long period,
                                            @Advice.Argument(value = 3, readOnly = false) java.util.concurrent.TimeUnit unit) {
        long[] r = io.bbtg.agent.boot.Hook.onSchedule(new long[]{1L, initial, period, unit.ordinal()});
        if (r != null) { initial = r[0]; period = r[1]; unit = java.util.concurrent.TimeUnit.values()[(int) r[2]]; }
    }
}
public static class StpeOnceAdvice {   // schedule(Runnable|Callable, long, TimeUnit)
    @Advice.OnMethodEnter static void enter(@Advice.Argument(value = 1, readOnly = false) long delay,
                                            @Advice.Argument(value = 2, readOnly = false) java.util.concurrent.TimeUnit unit) {
        long[] r = io.bbtg.agent.boot.Hook.onSchedule(new long[]{1L, delay, -1L, unit.ordinal()});
        if (r != null) { delay = r[0]; unit = java.util.concurrent.TimeUnit.values()[(int) r[2]]; }
    }
}
public static class TimerAdvice {      // private void sched(TimerTask task, long time, long period)
    @Advice.OnMethodEnter static void enter(@Advice.Argument(value = 1, readOnly = false) long time,
                                            @Advice.Argument(value = 2, readOnly = false) long period) {
        long[] r = io.bbtg.agent.boot.Hook.onSchedule(new long[]{2L, time, period, -1L});
        if (r != null) { time = r[0]; period = r[1]; }
    }
}
```

  처리기(`SiteMatcher`)는 `StackWalker.getInstance().walk(...)`로 설정의 (class, method, line)과 같은 프레임을 찾는다. fire: STPE `initial=0`(once는 `delay=0`), `period_ms`가 있으면 `period=period_ms`, `unit=MILLISECONDS`; Timer `time=System.currentTimeMillis()`, `period_ms`가 있으면 `period = Long.signum(period) * period_ms`(0이면 그대로). suppress: STPE `delay/initial=36500`, `unit=DAYS`; Timer `time = now + 36500L*86400000L`. 사이트별 `AtomicInteger`로 첫 일치에만 `applied` 줄, 이후 `count=<k>` 줄.
  `QuartzControl`: 리플렉션으로 `getSchedulerName`, `checkExists(JobKey)`, `getTriggersOfJob(JobKey)`, `pauseTrigger(TriggerKey)`, `pauseJob(JobKey)`, `triggerJob(JobKey, JobDataMap)`, `isStarted`(QuartzScheduler에는 `isStarted()`가 없으면 `runningSince() != null`). advice: `QuartzScheduler.start()` 진입(`start-enter`) — 이름이 설정 sched와 같으면 pause 대상 Job `pauseJob`, fire 대상 Job이 이미 있으면 그 트리거 `pauseTrigger`; `start()` 종료·`scheduleJob(JobDetail,Trigger)`·`scheduleJob(Trigger)`·`addJob(JobDetail,boolean)`·`addJob(JobDetail,boolean,boolean)` 종료(`start-exit`/`added`) — 스케줄러가 시작됐고 fire 대상이 있고 아직 안 쐈으면(`AtomicBoolean`) 트리거 `pauseTrigger` 후 `triggerJob(key, null)`; pause 대상이 새로 생겼으면 `pauseJob`. 결과 줄은 spec §4.3 문구.
  `agent_build.py`: `find_javac`·`javac_major`(`common_lib/run_resources.py`)를 재사용, `javac --release 17 -encoding UTF-8`로 boot → main → impl(classpath = boot classes + ByteBuddy) 순 컴파일, `jar` 대신 Python `zipfile`로 jar를 만든다(매니페스트 `Premain-Class`, `Can-Retransform-Classes: true`, `Can-Redefine-Classes: true`). **교체 방식**: 출력 디렉터리(`bbtg-agent/`)는 그대로 두고 그 안의 각 파일을 같은 디렉터리의 임시 파일로 쓴 뒤 파일 단위 `os.replace`(디렉터리 `os.replace`는 비어 있지 않은 대상에서 실패한다). `build.json`을 **마지막에** 바꾼다(다이제스트가 맞으면 나머지 파일이 완성됐다는 표시). 빌드 전체는 `bbtg-agent/.build.lock`에 `fcntl.flock`(배타)을 잡고 하며, 잠금을 얻은 뒤 다이제스트를 다시 확인한다(두 번째 호출은 `built=False`). `build.json = {"digest", "byte_buddy": "1.14.19"}`.
- [ ] **Step 5: green** — `python3 tests/run_selftests.py --skill run-scheduled-job` 새 검사 전부 PASS, 기준선 이상. 스위트 소요 시간을 보고서에 적는다(120초 초과 시 `tests/run_selftests.py`의 스위트별 시한 표에 `run-scheduled-job: 300`을 더하고 그 사실을 보고).
- [ ] **Step 6: Commit** — `feat(forms-4b): bbtg Java agent (fire/suppress/quartz) and --build-agent`

---

### Task 2: E2E 외부 루프 확장 (red)

**REQ-IDs:** REQ-502b, 504, 505, 511, 512, 514, 515, 520, 521, 524b, 525b, 531, 533, 536, 541, 542, 552b, 571, 595, 596

**Files:**
- Modify: `tests/e2e/forms/run_e2e.py`, `tests/e2e/forms/README.md`

**Interfaces:**
- Consumes: fixture 경로(Task 3·4 — 아직 없으면 케이스가 red), `examples/forms/{f3,f5,f7,f8}`(Task 17·18).
- Produces: `STEPS`에 `f3`·`f5`·`f7`·`f8`·`f10`, `ORDER = ["f1","f2","f3","f5","f6","f7","f8","f10","f11","f12"]`, `CASE_IDS`에 `E2E-F3`·`E2E-F5`·`E2E-F7`·`E2E-F8`·`E2E-F10`. `PROJECT`에 같은 키(기존 규칙 `"bbtg-e2e-<kind>-" + RUN_ID`, 예 `bbtg-e2e-f3-<RUN_ID>`). 워크스페이스 준비 `_prepare_workspace(kind)`가 kind별 (fixture, example) 쌍 표를 쓴다.

- [ ] **Step 1: 케이스 작성** — spec §14.3 표의 단언을 그대로 라벨로 쓴다(라벨에 REQ-ID). 케이스 공통 순서는 `case_f6`과 같다: `compose up -d --wait db wiremock` → `run-scheduled-job --build-agent`(F3·F5·F7·F8·F10) → (Boot F7·F10만) `--build-override --probe-startup` → 진입점별 `ib(ws, "--quartz"|"--executor", <name>)` → `run_scheduled_job(ws, <classes>)` → surefire 결과 대조 → 독립 관측 → 진단 테스트(`--include-tags diagnostic`) → 소스 무수정 → 누수.
  - **E2E-F1 확장**: 기대 표 `F4B_EXPECT = {fixture: {name: {"runtime","form","kind","trigger.kind","quartz.sched_name"(Quartz만),"injection.mode","readiness.kind"(비 Boot만),"file_stem"}}}`를 spec §14.1 표로 채우고, forms-static 4b 앱 기대 사유는 `_STATIC_EXPECT`(하네스)와 같은 값을 쓴다. `file_stem`이 fixture 안에서 모두 다름을 단언(`REQ-511d`·`REQ-515a`).
  - **Quartz JDBC 폴링 지연**: nudge 뒤 실제 발화는 Quartz `idleWaitTime`(기본 30초) 안에 일어난다. 경로 규칙(Task 8·12가 구현): Quartz 설정이 classpath 파일(F5 `quartz*.properties`, F3 `configLocation`)이면 overlay에 `org.quartz.scheduler.idleWaitTime=1000`을 더하고(테스트 가속 — 2차 nudge와 같은 값), 그렇지 않으면(F3 JavaConfig `quartzProperties`/`setDataSource`만) batch-map `quartz.idle_wait_ms = 30000`을 기록하고 `observe.window_s`를 `max(window_s, idle_wait_s + 30)`로 잡는다. E2E 독립 관측의 대기 시간도 이 값을 쓴다.
  - **E2E-F3**: (1) `settleJob` 재정의 green + `assertFiredWithin`(테스트 안) (2) `archiveJob` nudge green (3) `purgeJob` agent green + 컨테이너 로그에 `BBTG_AGENT quartz sched=purgeScheduler action=fire keys=purge.purgeJob result=ok`(테스트가 run record에 로그 tail을 남기지 않으면 독립 관측에서 직접 띄워 확인) (4) 독립 관측: 직접 스키마를 만들고 `schedA/report.dailyReport` 인자로 기동해 nudge한 뒤 30초 동안 `report_b` 0, `report_a` ≥ 1 (5) `settleJob` 실패 시나리오 green (6) 진단 2종: `ReadinessTimeoutDiagnosticTest`(없는 마커 → `SUT readiness timeout` + `Full thread dump`), `StartupFailedDiagnosticTest`(잘못된 DB 자격 → `SUT startup failed`) (7) 소스 무수정 (8) 누수(컨테이너 + `docker/bbtg-agent-cfg/T<RUN_ID>*` + `docker/bbtg-overlay/T<RUN_ID>*`).
  - **E2E-F5**: heartbeat agent green(start-먼저), ledger nudge green + overlay 삭제, 실패 시나리오 green, 샌드박스 TCP 대조(`1.1.1.1:443` 실패 + `db:3306` 성공 — 4a `case_f2`의 헬퍼 재사용).
  - **E2E-F7**: `PollService` 재정의 green, `AuditTimer` agent green + 독립 관측(직접 기동 후 W_R=30초 동안 `audit_log` 증가 정확히 1 — REQ-533c), `ReportScheduler` agent green, `MetricsConfig` 재정의 green, `TickConfig`의 batch-map이 `trigger_unavailable:`, R-F3 음성 사본(`tests/validate-fixtures/rf3-invalid/…`)에 `check-test-code`가 `[R-F3]` 위반.
  - **E2E-F8**: via 3종 테스트 green, `Main#main@4` agent green + WireMock 요청이 경로 `/cleanup`(접두 없음)으로 1건 이상 + 테스트 클래스에 `@ResourceLock("bbtg.wiremock.host:legacy-partner:8080")`, 536b·536c 대조군·실패 green, `IgnoreMainMainScheduledBlackBoxTest`(진단 태그) 실패 메시지 `override not effective`, JaCoCo exec 파일 존재, 누수 0.
  - **E2E-F10**: forms-mixed 판정 + 대상 테스트 green + 동거 F7 효과 0(테스트 안 사후 단언) + `cohabitants_uncontrolled` 대상 증가분 단언 green.
  - **E2E-F2 변경**: `strictExport` 단언을 "`forms-probe.json` `entries.strictExport = {verified:true, via:"overlay_file", via_fallback_from:"jvm_sysprop"}`, 다시 돈 `--list`에서 사유 없음, `StrictExportBatchBlackBoxTest` green"으로 바꾼다(`REQ-521`·`REQ-525d`). 4a 단언 라벨 "strictExport → override_unverified"는 지운다.
  - **E2E-F11·F12**: `examples/forms/{f3,f5,f7,f8}` 존재·check-test-code 통과·plan 일치, R-F3·R-F4 음성 사본 위반, README 지원 표 F3·F5·F7·F8 행이 "지원", plugin `1.7.0`, 수치 정합.
  - `CASE_BUDGET`에 f3 240·f5 180·f7 240·f8 300·f10 180(참고값) — 첫 green 실측 뒤 Task 21이 1.5배로 갱신. 진단 테스트의 준비 시한은 예제 준비 단계가 `inspect-batch --readiness-timeout <selector>=10`으로 줄여 둔다(기본 120초를 기다리지 않음). 4b 케이스 합계 실측이 1500초를 넘으면 spec §14.3대로 보고하고, `--all`을 그룹 둘(4a 케이스 / 4b 케이스)로 나눌지 컨트롤러가 판정한다.
- [ ] **Step 2: self-check** — `python3 tests/e2e/forms/run_e2e.py --self-check`가 통과(정적 검사만: 케이스 표·라벨의 REQ-ID 형식·기대 표 키).
- [ ] **Step 3: red 확인** — `python3 tests/e2e/forms/run_e2e.py --case E2E-F1` → 신규 fixture 없음으로 FAIL(정상). Docker 케이스는 이 task에서 돌리지 않는다.
- [ ] **Step 4: Commit** — `test(forms-4b): E2E outer loop for F3/F5/F7/F8/F10 (red)`

---

### Task 3: fixture `tests/spring-quartz-plain` + `tests/java-quartz` + 하네스(red)

**REQ-IDs:** REQ-501, 502, 504d2, 505, 511, 512, 520b, 531, 536a, 540, 541a

**Files:**
- Create: `tests/spring-quartz-plain/**`, `tests/java-quartz/**`
- Modify: `tests/run_tests.py`(`FIXTURES["spring-quartz-plain"]`, `FIXTURES["java-quartz"]`, `SQP_PRE_CASES`, `JQ_PRE_CASES`)

**Interfaces:**
- Produces (fixture 계약 — Task 8·17이 의존):
  - `spring-quartz-plain`: 패키지 `com.example.sq`, `main` = `com.example.sq.QuartzApp`(`new AnnotationConfigApplicationContext(AppConfig.class)` 뒤 `System.out.println("quartz app context started")`, 이후 `Thread.currentThread().join()`). `AppConfig`: `@PropertySource("classpath:quartz-app.properties")`, `@ImportResource("classpath:quartz-archive.xml")`, DataSource 빈 `dataSource`(키 `db.url`·`db.user`·`db.password`, `@Value`). 진입점 5개는 spec §14.1 표 그대로(빈 이름: `settleScheduler`, `purgeScheduler`, `schedA`, `schedB`(JavaConfig, `setSchedulerName("schedA")`/`("schedB")`), XML 빈 id `archiveSchedulerBean` + `schedulerName=archiveSched` + `configLocation=classpath:quartz-archive.properties`). 효과 테이블: `settle_result(id, tid, status, created_at)`, `settle_error(id, tid, message)`, `settle_input(id, tid, amount, error_flag)`, `archive_log`, `purge_log`, `report_a`, `report_b`(각 `(id, created_at)`), Quartz 테이블은 DDL(`docker/init-db`는 prepare-test-env가 만든다 — fixture는 `src/main/resources/schema.sql`만 둔다). 오류 시나리오: `SettleJob`이 `settle_input.error_flag = 1` 행을 만나면 `settle_error` INSERT 후(별도 트랜잭션) `throw new JobExecutionException("settle failed")`, 업무 행은 롤백. 외부 호출: `SettleJob`이 `partner.base-url`(`@Value`)로 `POST /settle` — 오류 시나리오에서는 호출하지 않는다.
  - `java-quartz`: 패키지 `com.example.jq`, `main` = `com.example.jq.QuartzMain`: `quartz.properties`(RAM, `instanceName` 없음, `threadCount=2`)로 스케줄러 1을 만들어 **`start()` 먼저** 부르고 `heartbeatJob`(group `ram`, cron `0 0 4 * * ?`, `hb_log` INSERT)을 `scheduleJob`; `quartz-jdbc.properties`(JobStoreTX, `instanceName=ledgerSched`, `org.quartz.dataSource.main.URL/user/password`, `ledger.cron = 0 0 5 * * ?`)로 스케줄러 2를 만들어 `ledgerJob`(group `jdbc`, `ledger_entry` INSERT, `ledger_input.error_flag=1`이면 `JobExecutionException`)을 등록 후 start. 업무 JDBC 접속은 `quartz-jdbc.properties`의 같은 URL 키를 `Properties`로 읽어 쓴다(컴포넌트 하나). 마지막에 `System.out.println("java quartz schedulers started")`.
  - 두 fixture 모두 `pom.xml`은 4a `tests/spring-batch-plain/pom.xml`의 플러그인 블록(compiler 3.13.0 release 17, jar 3.3.0 `Main-Class`, surefire 3.2.5)을 따르고 Boot 의존성은 없다. Spring은 `spring-context`·`spring-context-support`·`spring-jdbc`·`spring-tx` 6.1.14, Quartz 2.3.2(`c3p0` 제외 `<exclusions>`), HikariCP, mysql-connector-j, slf4j-simple 1.7.36.
- 하네스 케이스(id와 check 요지):
  - `inspect-batch(sqp-list)`: `--list` 행 5개, 모두 `runtime=spring`, `form=F3`, `kind=quartz_job`, 이름 집합 = spec §14.1, `trigger_kind` 기대(`settle`·`purge`=`quartz.ram`, `archive`·`schedA`·`schedB`=`quartz.jdbc`).
  - `inspect-batch(sqp-settle)`·`(sqp-archive)`·`(sqp-purge)`·`(sqp-schedA)`: 진입점별 batch-map의 `quartz.sched_name`, `trigger.kind`, `injection.mode`(spec §4.4·§9.1로 계산: 다섯 진입점 모두 동거 Job 중 하드코딩 크론(`archiveJob`·`purgeJob`, schedA·B의 `dailyReport`)이 있어 agent `quartz_pause`가 필요하므로 **모두 `agent`**), `readiness.kind`(`facts.agent`는 발화 대상일 때만 → settle `log_literal`, archive `db_write`, purge `agent_marker`, schedA `db_write`), schedA·schedB 크론은 둘 다 하드코딩 `0 0 6 * * ?`(JDBC → nudge), `launch.runtime_main.main = com.example.sq.QuartzApp`, `file_stem`(schedA·schedB가 다름), `overrides[].via`(DB 키 `jvm_sysprop`), `observe.target`.
  - `inspect-batch(jq-list)`·`(jq-heartbeat)`·`(jq-ledger)`: `runtime=plain`, `form=F5`, heartbeat `quartz.sched_name=QuartzScheduler`·`injection.mode=agent`, ledger `ledgerSched`·`quartz.jdbc`·`overrides[]`의 DB·`ledger.cron` 키 `via=overlay_file`(`file=quartz-jdbc.properties`).
  - `prepare-test-env(sqp)`·`(jq)`: compose에 `scheduled` 서비스(엔트리포인트 `java -cp /bbtg-overlay:…`, 네트워크 `bbtg-sandbox`만), `scheduled-inject` 없음, `docker/init-db/03-quartz-mysql.sql` 생성, `isolation.db_per_test.ddl_files`에 포함.

- [ ] **Step 1**: 두 fixture를 만들고 JDK17로 `mvn -q -B -DskipTests package`가 성공하는지 확인(소스·리소스는 위 계약 그대로).
- [ ] **Step 2**: 하네스 케이스 추가(위 목록, `_chk_*` 함수는 `tests/run_tests.py`의 기존 `_chk_r_*` 스타일).
- [ ] **Step 3: red 확인** — `python3 tests/run_tests.py` → 새 케이스 FAIL, 기존 90 PASS.
- [ ] **Step 4: Commit** — `test(forms-4b): spring-quartz-plain and java-quartz fixtures + harness (red)`

---

### Task 4: fixture `tests/springboot-executor` + `tests/java-executor` + `tests/forms-mixed` + 하네스(red)

**REQ-IDs:** REQ-502b, 504e2, 505, 514, 515, 520b, 533, 536b, 536c, 541b, 542

**Files:**
- Create: `tests/springboot-executor/**`, `tests/java-executor/**`, `tests/forms-mixed/**`
- Modify: `tests/run_tests.py`

**Interfaces:**
- Produces:
  - `springboot-executor`(Boot 3.2.5, 패키지 `com.example.exec`): spec §14.1 표의 5개 클래스. 효과 테이블 `poll_log`, `audit_log`, `report_log`, `metrics_log`, `tick_log`(각 `(id, created_at)`). `PollService`: `@Value("${app.poll.initial-ms:600000}")`·`@Value("${app.poll.period-ms:600000}")`, `scheduleWithFixedDelay`, `poll_log` INSERT 후 `partner.base-url`로 `POST /poll`. `AuditTimer`: `new Timer("audit", true).scheduleAtFixedRate(task, 600000L, 600000L)`. `ReportScheduler`: `@Autowired TaskScheduler`, `taskScheduler.schedule(this::report, new CronTrigger("0 0 2 * * *"))`(`@EnableScheduling`으로 기본 `ThreadPoolTaskScheduler`). `MetricsConfig implements SchedulingConfigurer`: `registrar.addFixedRateTask(this::tick, Duration.ofMillis(env.getProperty("metrics.rate-ms", Long.class, 600000L)))`. `TickConfig`: `addFixedRateTask(r, Duration.ofMinutes(10))`.
  - `java-executor`(plain, 패키지 `com.example.jx`): `Main.main` 안 사이트 `@1`~`@7`은 spec §14.1 표 순서. **사이트별 (첫 지연 출처, 주기 출처)**: `@1` (`System.getProperty("tick.initial.ms","600000")`, `System.getProperty("tick.period.ms","600000")`) — `IgnoreMain`은 `tick.period.ms`만 덮어써 첫 지연은 재정의되지만 주기 확인이 실패하도록 `periodShrink` 진단을 쓴다; `@2` (`System.getenv("SYNC_INITIAL_MS")` 기본 600000, `System.getenv("SYNC_PERIOD_MS")` 기본 600000); `@3` (`app.properties`의 `export.initial.ms`, `export.period.ms`); `@4`~`@7` 리터럴. 하네스 `(jx-main1)`~`(jx-main3)`은 `trigger.kind == "executor.externalized"`와 role `schedule` override 키 두 개를 단언한다. **사이트 순서와 줄은 고정**(Task 9 하네스가 줄 번호를 단언한다): 각 등록 호출을 한 줄에 쓰되 `@3`은 두 줄 체인(`exec\n        .scheduleAtFixedRate(…)`)으로 쓴다. `@5`: STPE `scheduleAtFixedRate(failTask, 600, 600, SECONDS)` — `fail_attempt` INSERT 후 `fail_marker` 행이 있으면 `throw new IllegalStateException`. `@6`·`@7`: 같은 `Timer timer = new Timer("pair")`에 A(`pair_attempt` INSERT, `pair_marker` 행이 있으면 예외)·B(`timer_b_log` INSERT), 둘 다 `scheduleAtFixedRate(…, 1800000L, 1800000L)`. DB 접속 `System.getProperty("db.url", "jdbc:mysql://localhost:3306/app")`·`db.user`·`db.password`. 등록 후 `System.out.println("executor app started")`, 이후 `Thread.currentThread().join()`. `IgnoreMain`: 첫 줄 `System.setProperty("tick.period.ms", "3600000")` 뒤 `@1`과 같은 등록 1개 + 같은 출력.
  - `forms-mixed`(Boot, 패키지 `com.example.mix`): `CleanupJob`(`@Scheduled(cron = "0 */1 * * * *")` 하드코딩, `mix_cleanup` DELETE — F6c), `LedgerPoller`(`@PostConstruct` STPE `scheduleWithFixedDelay` 하드코딩, `mix_ledger` INSERT — F7 대상 A), `StatsPoller`(STPE 하드코딩, `mix_stats` INSERT — F7 대상 B), `LedgerLoop`(`@PostConstruct`에서 `new Thread(() -> { while (true) { insert mix_ledger; sleep 60000 } }).start()` — F6a, `mix_ledger`와 겹침). 기대: `LedgerPoller`·`LedgerLoop` = `coexisting_conflict:`, `StatsPoller` 지원 + `cohabitants_uncontrolled = [com.example.mix.LedgerLoop#init]`, `CleanupJob` 지원(F7 동거 → agent suppress, `injection.mode=agent`).
- 하네스 케이스: `inspect-batch(sbx-list)`·`(sbx-poll)`·`(sbx-audit)`·`(sbx-report)`·`(sbx-metrics)`·`(sbx-tick)`, `inspect-batch(jx-list)`(사이트 8개, `file_stem` 8개 서로 다름, `@3` `site.line` = 체인 둘째 줄), `(jx-main1)`·`(jx-main2)`(`via=env`, `url_prefix` 키 `PARTNER_URL`)·`(jx-main3)`(`overlay_file`, `file=app.properties`)·`(jx-main4)`(`external_hosts=["http://legacy-partner:8080"]`, `external_isolation=lock`, `lock_key=bbtg.wiremock.host:legacy-partner:8080`)·`(jx-ignore)`, `dependency-map(jx-main3)`·`derive-test-data(jx-main3)`(선택자 `executor com.example.jx.Main#main@3`), `inspect-batch(mix-list)`·`(mix-stats)`, `prepare-test-env(jx)`(wiremock 별칭 `legacy-partner`).

- [ ] **Step 1**: 세 fixture를 만들고 JDK17 `mvn -q -B -DskipTests package` 성공 확인.
- [ ] **Step 2**: 하네스 케이스 추가.
- [ ] **Step 3: red 확인** — 새 케이스 FAIL, 기존 PASS.
- [ ] **Step 4: Commit** — `test(forms-4b): executor fixtures (Boot/plain) and forms-mixed + harness (red)`

---

### Task 5: `tests/forms-static` 4b 앱 + R-F3·R-F4 검증 사본 + 하네스(red)

**REQ-IDs:** REQ-503, 511c·d, 512b, 514c, 520c, 521, 541b, 552b

**Files:**
- Create: `tests/forms-static/{quartz-clustered,quartz-ambiguous,quartz-dynamic-name,quartz-prefix,quartz-default-file,quartz-local-override,executor-no-signal,executor-https-hardcoded,executor-spring-runtime,executor-lambda-register,executor-no-debug}/**`
- Create: `tests/validate-fixtures/{rf3-valid,rf3-invalid,rf4-valid,rf4-invalid}/**`
- Modify: `tests/run_tests.py`(`_STATIC_EXPECT`에 11개, `check-test-code(rf3-*)`·`(rf4-*)` 4케이스)

**Interfaces:**
- Produces: `_STATIC_EXPECT` 행(앱 → (대상, 접두, 포함 이름 집합)) — spec §14.1 "forms-static 추가" 목록의 사유. `quartz-default-file`·`quartz-local-override`는 사유가 아니라 필드 기대이므로 별도 체크 `_chk_static_fields`(`quartz.sched_name == "DefaultQuartzScheduler"`·`trigger.kind == "quartz.ram"` / `overrides[].via == "overlay_file"`·`via_reason == "local_override"`)를 둔다.
  - R-F3 사본: `rf3-invalid`는 `springboot-executor` `PollService` 테스트에서 `--partner.base-url=…` 인자를 뺀 것, `rf3-valid`는 넣은 것. R-F4 사본: `rf4-invalid`는 테스트가 `Files.writeString(Path.of("docker/bbtg-agent-cfg/x.properties"), …)`를 부르는 것.

- [ ] **Step 1**: 앱 11개(빌드하지 않는 소스만 — `pom.xml` + 필요한 `src/main/**`), 사본 4개 작성.
- [ ] **Step 2**: 하네스 행 추가.
- [ ] **Step 3: red 확인** — 새 케이스 FAIL.
- [ ] **Step 4: Commit** — `test(forms-4b): forms-static 4b negatives and R-F3/R-F4 copies (red)`

---

### Task 6: 레지스트리 F3·F5·F7·F8 + `quartz_props` + `config_sources` 확장 + 어댑터 `readiness_kinds`·`resident_main`

**REQ-IDs:** REQ-504d2, 504e2, 505a, 511c·d, 512b, 514d, 515b, 521

**Files:**
- Modify: `skills/common_lib/forms.py`, `skills/common_lib/config_sources.py`, `skills/common_lib/runtime_adapters/{base,boot,spring,plain}.py`, `skills/common_lib/selftest.py`(기존 `startup_signal` 검사 1406행 포함), `docs/batch-forms.md` §2 표
- Create: `skills/common_lib/quartz_props.py`
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  - `forms.FORMS["F3"|"F5"|"F7"|"F8"]`(spec §5.4), 신호 사전 `_F3_SIGNALS = {"factory_beans": ("SchedulerFactoryBean","JobDetailFactoryBean","CronTriggerFactoryBean","SimpleTriggerFactoryBean"), "quartz_pkg": "org.springframework.scheduling.quartz"}`, `_F5_SIGNALS = {"factory": "StdSchedulerFactory", "builders": ("JobBuilder","TriggerBuilder","CronScheduleBuilder","SimpleScheduleBuilder")}`, `_EXEC_SIGNALS = {"executors": ("newScheduledThreadPool","newSingleThreadScheduledExecutor"), "stpe_types": ("ScheduledExecutorService","ScheduledThreadPoolExecutor"), "stpe_methods": ("schedule","scheduleAtFixedRate","scheduleWithFixedDelay"), "timer_type": "Timer", "timer_methods": ("schedule","scheduleAtFixedRate"), "task_scheduler_types": ("TaskScheduler","ThreadPoolTaskScheduler"), "configurer": "SchedulingConfigurer", "registrar_methods": ("addCronTask","addFixedRateTask","addFixedDelayTask","addTriggerTask")}`.
  - `quartz_props.read(path: Path) -> dict` → `{"job_store": "ram"|"jdbc", "sched_name": str, "sched_name_source": "file"|"default_key"|"bundled_default", "table_prefix": str, "clustered": bool, "datasource": {"name", "url_key", "user_key", "password_key", "url", "user", "password"}|None}`. `path=None` → 번들 기본(`ram`, `DefaultQuartzScheduler`, `bundled_default`). 키가 없으면 `QuartzScheduler`(`default_key`).
  - `quartz_props.merge_spring(config_location: dict|None, quartz_properties: dict, has_datasource: bool, scheduler_name: str|None, bean_name: str) -> dict` — 같은 결과 형식, Spring 순서(configLocation < quartzProperties < dataSource → `jdbc` < schedulerName; 이름은 schedulerName → instanceName → bean_name).
  - `config_sources`: 출처 kind `sysenv`(`{"kind":"sysenv","default":def}` → via `env`), `role_of(key)`에 `schedule`·`cohabitant_schedule`을 넣을 수 있게 `overrides(sources, roles: dict[key→role])` 인자 추가(기존 호출은 기본값 None으로 불변), `local_override(project) -> list[str]`(local override가 켜진 classpath 파일 목록), `trace_java_expr(method_text: str, class_text: str, expr: str) -> dict|None` — spec §5.3 대입식 역추적(반환 `{"kind":"literal","ms":n}` 또는 `{"kind":"source","source":{...},"key":k,"default":d}` 또는 None).
  - 어댑터: `RuntimeAdapter.readiness_kinds() -> tuple`(boot `("started_log",)`, `NonBootAdapter` spec §6.1 순서), `startup_signal` 제거. `resident_main(project, entry) -> MainInfo | None`(boot `None`, spring·plain spec §5.5). 후보가 둘 이상이면 기존 `entry_main`과 같이 예외 `AmbiguousMain(candidates)`를 **raise**하고, 후보가 없으면 `None`. 소비자(Task 8·9)는 `AmbiguousMain`을 잡아 `runtime_unknown:`(후보 목록), `None`이면 `trigger_unavailable: no main starts this scheduler`를 붙인다.

- [ ] **Step 1: 실패 테스트** — `common_lib/selftest.py`에 다음 검사 추가(입력은 `_tmp_app({...})`로 만든다):
  - **Task 0 검사 갱신**: `REQ-580b: RESIDENT_KINDS …`·`REQ-580b: kinds_of(scheduled)`의 기대를 `("executor_task", "quartz_job", "resident_loop", "scheduled_method")`로 바꾼다.
  - `REQ-505a: F3/F5/F7/F8 registered (kind, runtime)` — `[(c, FORMS[c].kind, FORMS[c].runtimes) for c in ("F3","F5","F7","F8")]`.
  - `REQ-505a: form_of executor_task spring → unknown`.
  - `REQ-512b: quartz_props bundled default` — `read(None)` → `("ram","DefaultQuartzScheduler","bundled_default")`.
  - `REQ-512b: quartz_props key missing → QuartzScheduler`, `REQ-512b: JobStoreTX → jdbc + datasource keys`, `REQ-511c: tablePrefix recorded`, `REQ-511c: clustered flag`.
  - `REQ-511d: merge_spring order (schedulerName > instanceName > bean name)` — 세 경우.
  - `REQ-511c: merge_spring dataSource → jdbc even without jobStore.class`, `REQ-511c: configLocation JobStoreTX → jdbc`.
  - `REQ-504e2: System.getenv source → via env` — `scan`/`overrides`가 `{"kind":"sysenv"}`·`env`를 낸다.
  - `REQ-515b: trace Long.getLong / Integer.getInteger / System.getProperty / getenv+orElse / props.getProperty / parseLong wrapper / Duration.ofMillis` — 7 입력.
  - `REQ-515b: trace unknown expression → None`.
  - `REQ-521: local_override detected (JavaConfig setLocalOverride(true), XML local-override="true")`.
  - `REQ-520b: readiness_kinds boot/spring/plain` (기존 `startup_signal` 검사를 이것으로 교체).
  - `REQ-520a: resident_main spring picks context main containing SchedulerFactoryBean config; excludes CommandLineJobRunner` · `REQ-520a: resident_main plain picks main calling registration (1 level)` · `REQ-520a: resident_main two candidates → raises AmbiguousMain`, `REQ-520a: resident_main no candidate → None`.
- [ ] **Step 2: red 확인**.
- [ ] **Step 3: 구현** — 위 Interfaces. `docs/batch-forms.md` §2 표의 `startup_signal()` 행을 `readiness_kinds()`·`resident_main()` 두 행으로 바꾼다.
- [ ] **Step 4: green** — `python3 tests/run_tests.py`(기존 PASS 유지, 골든 불변), `python3 tests/run_selftests.py --skill common_lib`, lint `[]`×3(새 모듈 `quartz_props.py`를 `RUNTIME_TARGETS`·`FORMS_TARGETS`에 추가 — 리터럴은 `forms` 신호 참조).
- [ ] **Step 5: Commit** — `feat(forms-4b): register F3/F5/F7/F8, quartz_props, env sources and resident main selection`

---

### Task 7: `readiness.py` + `agent_plan.py` + inspect 옵션(`--readiness-marker`·`--readiness-timeout`·`--fire-lead`)

**REQ-IDs:** REQ-520b, REQ-520c, REQ-531d, REQ-533b, REQ-542a, REQ-552b

**Files:**
- Create: `skills/common_lib/readiness.py`, `skills/common_lib/agent_plan.py`
- Modify: `skills/inspect-batch/cli.py`(옵션 3개, 파일 병합·검증), `skills/common_lib/runtime_adapters/lint.py`(대상 추가)
- Test: `skills/common_lib/selftest.py`, `skills/inspect-batch/selftest.py`

**Interfaces:**
- Produces:
  - `readiness.SETTINGS = Path(".bbtg/forms-readiness.json")`, `readiness.load(project) -> dict`(없으면 `{"version":1,"entries":{}}`; 손상·알 수 없는 키·범위 밖이면 `ReadinessConfigError`), `readiness.update(project, selector, *, marker=None, timeout_s=None, fire_lead_s=None) -> None`(원자 쓰기 `os.replace`), `readiness.select(entry: dict, project: Path, facts: dict) -> dict | None` — `facts = {"agent": bool, "listen_port": int|None, "quartz_jdbc": {"sched","group","name","prefix"}|None, "log_literal": str|None}`. 반환 `{"kind","value","source","timeout_s","fire_lead_s"}` 또는 None(→ 호출자가 `readiness_unknown:`). 우선순위 spec §7.1.
  - `agent_plan.plan(entry: dict, cohabitants: list) -> dict | None` — spec §4.4 표. 반환 batch-map `agent`(또는 None). **스키마(정본)**: `{"sites": [{"id","class","method","line","action","role":"target"|"cohabitant","of"?}], "quartz": [{"sched": str, "fire": [jobKey…], "pause": [jobKey…]}]}` — `quartz`는 스케줄러가 하나여도 **목록**이다(spec §4.4 예시의 단일 객체는 §9.1의 스케줄러별 일반화로 대체 — Ruling). `sites`·`quartz`·각 목록은 소스 순서로 안정 정렬.
  - **주기 축소 채널(REQ-536b·c)**: 생성 테스트는 agent를 직접 언급하지 않고 `startResident` `extraArgs`에 런처 전용 토큰 두 가지만 줄 수 있다: `--bbtg.agent.period-ms=<ms>`(모든 `action=fire` 사이트에 `period_ms` 적용)와 `--bbtg.agent.fire=<siteId>`(그 동거 사이트를 `suppress` 대신 `fire`로 — 536c 형제 작업용). 이 토큰은 앱 인자로 넘어가지 않는다. plan-tests가 실패·대조군 케이스의 `expected.override_args`에 이 토큰을 싣는다. 허용 문자 밖·없는 siteId는 `IllegalArgumentException`. R-F4는 이 두 토큰을 허용한다(경로·파일 문자열만 금지).
  - **`readiness` `facts.agent` 의미**: 대상이 agent로 **발화**되는 경우만 True(대상 사이트 `action == fire` 또는 `agent.quartz[*].fire`에 대상 JobKey). pause·suppress 전용(동거 무력화만)이면 False — 준비 신호 ②를 쓰지 않는다. 정적 미지원 사유는 `agent_plan.reasons(entry, project) -> list[str]`(`trigger_unavailable: agent config charset …`, `… class files without line numbers …`, `… registration inside lambda …`).
  - `agent_plan.serialize(agent: dict, period_ms: int | None = None, fire_sites: tuple = ()) -> str` — spec §4.3 properties(키 정렬 고정: `version`, `site.<n>.*`(n은 sites 순서 1부터, 각 필드 순서 `id,class,method,line,action,period_ms` — `period_ms`는 `period_ms` 인자가 있고 action이 fire인 사이트에만 값, 아니면 빈 값), `quartz.<n>.sched`·`.fire`(쉼표 목록)·`.pause`(n은 `agent.quartz` 순서 1부터)), `fire_sites`의 사이트는 action을 `fire`로 바꿔 쓴다. 줄 끝 `\n`, 값 검증 실패 시 `ValueError`.
  - inspect CLI: `--readiness-marker SEL=LIT`, `--readiness-timeout SEL=SEC`(10~600), `--fire-lead SEL=SEC`(5~300) — 반복 가능. 선택자가 이번 inspect가 아는 진입점 `name`이 아니면 exit 2. 설정 파일 손상이면 exit 2(`readiness config error: …`).

- [ ] **Step 1: 실패 테스트**
  - common_lib: `REQ-520b: select priority marker>agent>port>db_write>log_literal`(5단계 각각 하나씩 지우며 결과 kind 확인), `REQ-520c: no signal → None`, `REQ-520b: corrupt readiness file → ReadinessConfigError`, `REQ-520b: out-of-range timeout → ReadinessConfigError`, `REQ-520b: update is atomic (os.replace target, no partial file)`(쓰기 중 예외를 주입해 원본 유지), `REQ-533b: plan hardcoded executor → agent fire site`, `REQ-531d: plan hardcoded RAM quartz → quartz fire with sched`, `REQ-542a: plan externalized target + agent-only cohabitant → agent with suppress`, `REQ-542a: plan externalized target + override-only cohabitants → None`, `REQ-552b: serialize byte-exact golden`(고정 문자열 비교 — 골든 두 개: ① 사이트 1개 fire + 스케줄러 1개 ② 사이트 2개(fire·suppress) + `period_ms=2000` + `fire_sites=(cohabitant id,)` + 스케줄러 **2개**(서로 다른 fire·pause)), `REQ-520b: agent pause-only target → readiness not agent_marker`, `REQ-552b: serialize rejects charset`(공백 포함 JobKey → ValueError), `REQ-533b: reasons for -g:none / lambda / charset`.
  - inspect-batch: `REQ-520b: --readiness-marker persists and appears in batch-map readiness`, `REQ-520b: unknown selector → exit 2`, `REQ-520b: corrupt readiness file → exit 2`.
- [ ] **Step 2: red 확인.**
- [ ] **Step 3: 구현.** `serialize`의 기대 문자열(예: 사이트 1개 fire + quartz 1개)은 테스트에 리터럴로 고정하고, Task 12가 Java 직렬화의 같은 기대 문자열을 쓴다.
- [ ] **Step 4: green** — common_lib·inspect-batch selftest, run_tests 기존 PASS.
- [ ] **Step 5: Commit** — `feat(forms-4b): readiness signal selection and agent plan`

---

### Task 8: F3·F5 탐지 `detect_quartz_plain.py` + inspect 배선 — opus

**REQ-IDs:** REQ-501, 502, 504d2, 505, 511, 512, 520b·c, 531b, 540c, 541a, 542

**Files:**
- Create: `skills/inspect-batch/detect_quartz_plain.py`
- Modify: `skills/inspect-batch/cli.py`(`--list` 행, `--quartz <SCHED>/<group>.<name>` 비 Boot 분기), `skills/inspect-batch/render.py`, lint 대상
- Test: `skills/inspect-batch/selftest.py`, 하네스(Task 3·5의 F3·F5·quartz-* 케이스)

**Interfaces:**
- Consumes: `quartz_props`(Task 6), `config_sources.trace_java_expr`·`local_override`(Task 6), `readiness.select`·`agent_plan.plan`(Task 7), `detect_resident._effects`·`_url_props`·`_target`(4a), `detect_sched._quartz_jobs`의 Job·Trigger 파서(4a — 순수 함수로 꺼내 재사용, Boot 결과 불변), `runtime_adapters.<rt>.resident_main`.
- Produces:
  - `detect_quartz_plain.scan(project: Path, src_root: Path, parser, runtime: str) -> list[dict]`(스케줄러별 Job 목록, `--list` 행 재료), `list_row(job) -> dict`(`{kind, name, trigger_kind, source_file, sched_name}`), `analyze(name: str, project, src_root, parser, runtime, build) -> dict`(batch-map).
  - batch-map 필드(진입점): `kind="quartz_job"`, `name`, `file_stem`, `pascal_name`, `quartz = {sched_name, sched_name_source, job_key, job_class, trigger_key, trigger_type("cron"|"simple"), cron|null, cron_property|null, start_delay|null, job_store_type, table_prefix, clustered, config_file|null}`, `trigger = {kind("quartz.ram"|"quartz.jdbc"), paths: ["jdbc_nudge"|"property"|"agent"], property_path, overrides: [...], extra_await_seconds: 0}`, `launch.runtime_main`, `overrides[]`(`{key, source, via, role}` — role `db_url`·`db_user`·`db_password`·`base_url`·`schedule`·`cohabitant_schedule`), `isolation = {mode: "db_per_test", components: {...}}`, `effects`, `observe = {target, window_s, min_effects: 1}`, `cohabitants[]`(`via`), `injection = {mode}`, `agent`(mode agent일 때), `readiness`, 사유.
  - `--list` 행 이름은 `name`(`<SCHED>/<group>.<name>`).

- [ ] **Step 1: 실패 테스트(inspect-batch selftest)** — fixture 사본(`_copy_fx`)·`_tmp_app`으로:
  - `REQ-511a: JavaConfig SchedulerFactoryBean/JobDetailFactoryBean/CronTriggerFactoryBean → job/trigger/cron`
  - `REQ-511b: XML beans → same fields as JavaConfig`
  - `REQ-511c: setDataSource → quartz.jdbc`, `REQ-511c: configLocation JobStoreTX → quartz.jdbc`
  - `REQ-511d: sched_name rules (schedulerName, instanceName, bean name, @Bean(name=))`
  - `REQ-511d: same JobKey in two schedulers → distinct name/file_stem/pascal_name`
  - `REQ-531b: same SCHED_NAME + same datasource/prefix + same key → quartz_sched_ambiguous:`
  - `REQ-511d: non-literal scheduler name → quartz_sched_ambiguous:`
  - `REQ-512a: StdSchedulerFactory + JobBuilder/TriggerBuilder → plain F5 entry`
  - `REQ-512b: quartz.properties absent → DefaultQuartzScheduler ram`, `REQ-504d2: quartz.properties keys → via overlay_file`
  - `REQ-512a: start() before scheduleJob still detected`
  - `REQ-520b: F3 log_literal after context creation; JDBC → db_write; hardcoded RAM → agent_marker`
  - `REQ-520c: no readiness signal → readiness_unknown:`
  - `REQ-540c: JobStore datasource hardcoded while business datasource overridable → jdbc_url_hardcoded:`
  - `REQ-511c: tablePrefix APP_ → trigger_unavailable:`, `REQ-511c: clustered → trigger_unavailable:`
  - `REQ-542a: cohabitant quartz job with config cron → override far-future; hardcoded → agent pause`
  - `REQ-542a: post-start cohabitant whose next fire is within readiness+window → controllable=false`
  - `REQ-594a: Boot springboot-scheduled quartz entries unchanged`(골든 비교 재확인)
- [ ] **Step 2: red 확인.**
- [ ] **Step 3: 구현.** 런타임 분기는 `forms.FORMS`에서 그 런타임에 `quartz_job` 형태가 있는지로 정한다(`inspect-batch/cli.py`에 `if runtime == "spring"` 같은 새 리터럴 분기를 늘리지 않는다 — 기존 공개 함수 `forms.form_of({"kind": "quartz_job"}, runtime)`가 `F3`/`F5`면 비 Boot 탐지기 호출, `F4`면 기존 `detect_sched`). Boot `quartz_job`(F4)은 기존 `detect_sched.analyze_quartz` 그대로.
- [ ] **Step 4: green** — inspect-batch selftest, `python3 tests/run_tests.py`에서 Task 3·5의 F3·F5·quartz-* 케이스 PASS(그 밖의 4b red 케이스는 아직 red일 수 있음 — 보고서에 남은 red 목록).
- [ ] **Step 5: Commit** — `feat(forms-4b): detect non-Boot Quartz (F3/F5) with SCHED_NAME`

---

### Task 9: F7·F8 탐지 `detect_executor.py` + inspect 배선 — opus

**REQ-IDs:** REQ-501, 502b, 504e2, 505, 514, 515, 520b·c, 533, 541b, 542

**Files:**
- Create: `skills/inspect-batch/detect_executor.py`
- Modify: `skills/inspect-batch/cli.py`(`--executor <FQN>#<method>@<k>`), `render.py`, `detect_resident.py`(F7 동거 판정에 executor 사이트 포함), lint 대상
- Test: `skills/inspect-batch/selftest.py`, 하네스(Task 4·5의 executor 케이스, forms-mixed)

**Interfaces:**
- Consumes: Task 6·7, 4a `_effects`·`_url_props`·`_target`·`blocking`.
- Produces:
  - `detect_executor.scan(project, src_root, parser, runtime) -> list[dict]`, `list_row(task) -> dict`(`{kind:"executor_task", name, trigger_kind, source_file, site_line}`), `analyze(name, project, src_root, parser, runtime, build, root, isolation) -> dict`.
  - batch-map: spec §5.3 `task`, `site`(= `task.site`, 최상위 복사 — check-test-code·agent_plan이 읽음), `trigger = {kind, overrides}`, `overrides[]`(role `schedule`), `external_hosts`, `external_isolation`(`url_prefix`|`lock`), `lock_key`(lock일 때), `effects`, `observe`, `cohabitants[]`, `injection`, `agent`, `readiness`(비 Boot), `launch.runtime_main`(F8).
  - `site.line` 정의: 등록 메서드 이름 토큰(`scheduleAtFixedRate` 등)의 소스 줄(1부터).

- [ ] **Step 1: 실패 테스트**
  - `REQ-514a: STPE schedule*/fixed-rate/fixed-delay → site, delay, period, unit`
  - `REQ-514b: Timer schedule/scheduleAtFixedRate (long and Date forms)`
  - `REQ-514c: TaskScheduler.schedule(CronTrigger) and SchedulingConfigurer externalized; configurer hardcoded → trigger_unavailable:`
  - `REQ-514d: @Value and Environment.getProperty sources → cli_arg`
  - `REQ-515a: plain main registrations (7 sites) → distinct name/file_stem/pascal_name`
  - `REQ-515a: chained call site line = method token line`
  - `REQ-515b: getProperty/getenv/Properties sources → jvm_sysprop/env/overlay_file`
  - `REQ-514e: effects from lambda, method ref and TimerTask subclass`
  - `REQ-541b: hardcoded http URL with port 8080 → lock + lock_key; https → external_url_hardcoded:`
  - `REQ-541b: Boot F7 hardcoded URL → external_url_hardcoded:`
  - `REQ-505a: executor_task in spring runtime → form_unknown:`
  - `REQ-514c: registration inside lambda → trigger_unavailable:`
  - `REQ-542b: forms-mixed LedgerPoller overlaps LedgerLoop → coexisting_conflict:`, `REQ-542c: StatsPoller → cohabitants_uncontrolled`
  - `REQ-542a: F7 cohabitant of @Scheduled target → agent suppress, injection.mode=agent`
  - `REQ-594a: springboot-scheduled/springboot-resident batch-maps unchanged`
- [ ] **Step 2: red 확인.** — [ ] **Step 3: 구현.** — [ ] **Step 4: green**(Task 4·5 executor·mix 하네스 PASS).
- [ ] **Step 5: Commit** — `feat(forms-4b): detect Timer/Executor/TaskScheduler tasks (F7/F8)`

---

### Task 10: 하류 소비자 — `entry_point`·`plan-tests`·`dependency-map`·`scan-test-assets`·`derive-test-data`

**REQ-IDs:** REQ-505b, REQ-531, REQ-533, REQ-536

**Files:**
- Modify: `skills/common_lib/entry_point.py`, `skills/plan-tests/cli.py`, `skills/dependency-map/cli.py`, `skills/scan-test-assets/cli.py`, `skills/derive-test-data/cli.py`
- Test: 각 스킬 selftest + 하네스(`dependency-map(jx-main3)`·`derive-test-data(jx-main3)`, `plan-tests(sqp-*)`·`(jx-*)` — 이 task에서 추가)

**Interfaces:**
- Consumes: Task 8·9 batch-map 필드.
- Produces:
  - `entry_point.load_batch_map`의 `executor_task` 분기(spec §5.4), `file_stem`·`pascal_name` 저장값 우선.
  - `plan-tests` 케이스 id 규칙: `quartzNudge_<job>`, `quartzProperty_<job>`, `quartzAgent_<job>`, `sharedStoreIsolation_<job>`, `executorProperty_<method>`, `executorAgent_<method>`, `periodShrink_<method>`, `failureStops_<method>`·`failureControl_<method>`(536b), `timerSiblingStopsOnFailure_<method>`·`timerSiblingControl_<method>`(536c), `jobFailure_<job>`(536a — Task 10 구현에서 추가), 진단 `overrideNotEffective_<method>`(IgnoreMain처럼 정적 지원이지만 E2E가 음성으로 쓰는 경우는 plan이 아니라 예제가 담는다 — plan은 정상 케이스만). 각 케이스 `expected`에 `trigger_path`, `min_effects`, `window_s`, (재정의면) `override_args`, (agent면) `agent_period_ms`.
  - 선택자: `executor <FQN>#<method>@<k>`, `quartz <SCHED>/<group>.<name>`.

- [ ] **Step 1: 실패 테스트** — 각 스킬에 `REQ-505b: executor_task …` 양성 1개 + `REQ-505b: non-Boot quartz_job …` 1개, plan-tests에 `REQ-536b: failure + control cases when attempt/marker tables present`, `REQ-536c: timer sibling cases`, `REQ-531c: sharedStoreIsolation when another SCHED_NAME shares prefix`, `REQ-505b: selector with @k parsed`(derive-test-data·scan-test-assets), `REQ-505b: stored pascal_name used for test class lookup`(scan-test-assets).
- [ ] **Step 2~4**: red → 구현 → green(하네스 신규 케이스 포함).
- [ ] **Step 5: Commit** — `feat(forms-4b): downstream skills handle executor_task and non-Boot quartz_job`

---

### Task 11: `prepare-test-env` — 비 Boot `scheduled` 서비스·Quartz DDL·wiremock 별칭·게이트 일반화

**REQ-IDs:** REQ-526(4b 확장), REQ-540, REQ-541b (4a 후속 7·8)

**Files:**
- Modify: `skills/prepare-test-env/cli.py`(게이트 `forms.nonboot_signals_present`, `detect_quartz` 비 Boot 입력, `container_url` 비표준 → `dialect_unsupported:`, 비밀번호 기본값 일치), `skills/prepare-test-env/render_plain.py`(`render_scheduled_service(entrypoint)`, `attach_wiremock_aliases(head, hosts)`)
- Test: `skills/prepare-test-env/selftest.py`, 하네스 `prepare-test-env(sqp)`·`(jq)`·`(jx)`, 골든 `prepare-test-env(forms-golden)`

**Interfaces:**
- Produces: compose `scheduled`(비 Boot) — spec §6.2. `runtime.json`에 `services: ["batch"?, "scheduled"?]`, `wiremock_aliases: [host…]`. `recipes.compose_scheduled_plain`.

- [ ] **Step 1: 실패 테스트** — `REQ-526a: non-Boot scheduled service renders java -cp entry and sandbox only`, `REQ-526a: no scheduled-inject for non-Boot`, `REQ-526a: F2+F8 app renders batch and scheduled`, `REQ-526c: Boot outputs unchanged`(골든), `REQ-540a: non-Boot JDBC quartz → 03-quartz ddl registered`, `REQ-541b: wiremock alias on sandbox network`, `REQ-526a: gate uses nonboot_signals_present (executor-only plain app gets runtime section)`, `REQ-540c: non-standard JDBC URL → runtime.unsupported dialect_unsupported:`, `REQ-523a: compose default password equals runtime.json container_db.password`.
- [ ] **Step 2~4**: red → 구현 → green.
- [ ] **Step 5: Commit** — `feat(forms-4b): render non-Boot scheduled service, Quartz DDL and WireMock aliases`

---

### Task 12: `ScheduledLauncher` 비 Boot 실행 + `QuartzMeta` 오버로드 — opus

**REQ-IDs:** REQ-520a·d·e, 521, 524b, 525b, 531a·e, 533, 536, 541b, 552b

**Files:**
- Modify: `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`, `QuartzMeta.java`
- Create: `skills/generate-scheduled-tests/selftest_support/NonBootProbe.java`(가짜 docker 시나리오 프로그램 — 4a `skills/generate-scheduled-tests/selftest_support/ResidentProbe.java`와 selftest의 `_resident` 헬퍼(가짜 `docker` 실행 파일이 `FAKE_DOCKER_LOG`에 호출을 기록하고 시나리오별 응답을 돌려줌)를 그대로 본뜬다)
- Test: `skills/generate-scheduled-tests/selftest.py`

**Interfaces:**
- Consumes: batch-map(Task 8·9), `runtime.json`(Task 11), agent 설정 형식(Task 7 `serialize` 기대 문자열).
- Produces (Java):
  - `startResident(...)` 시그니처 불변. 비 Boot 분기(`runtime ∈ {spring, plain}`): spec §7.2 1~6.
  - **Boot 분기의 agent 부착(F7·forms-mixed)**: batch-map `injection.mode == "agent"`인 Boot 진입점이면 cfg를 쓰고 `-v <agent-dir>:/bbtg-agent:ro`·`-v <cfg>:/bbtg-agent-cfg.properties:ro`를 붙이며 `JAVA_TOOL_OPTIONS = <jacoco> -javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties`. 대상이 발화 대상이면 Boot `Started` 로그 검출 시점 + 10초 안에 `BBTG_AGENT applied site=<id>`(또는 quartz fire ok)가 없을 때 `agent target not registered within <t>s`. `injection.mode`가 없는 Boot batch-map의 argv·마운트는 지금과 바이트 단위로 같다. 인스턴스 메서드 `Instant fireAt()`, `Instant startedAt()`, `Instant readyAt()`, `Instant firstEffectAt()`, `void assertFiredWithin(long fromEpochMs, long toEpochMs)`, `void nudgeQuartz()`(내부에서 자동 호출 — 공개는 진단용).
  - sys props/env: `test.scheduled.agent-dir`, `test.scheduled.agent-cfg-dir`, `test.scheduled.overlay-dir`, `test.scheduled.runtime-json`, 표식 `test.scheduled.forms=required`, env `BBTG_SCHED_SECRET_VALUES`.
  - `QuartzMeta.awaitTriggerRow(SchemaDb, String prefix, String sched, String group, String name, Duration)`, `nudgeTrigger(SchemaDb, String prefix, String sched, String group, String name)`(spec §8.2 행 수 규칙), `firedTriggers(SchemaDb, String prefix, String sched)`.
  - 실패 문구(정확히): `SUT startup failed (exit <code>): `, `SUT readiness timeout after <t>s (<kind>): `, `SUT ready too close to fire time (ready <r>, fire <f>); raise --fire-lead`, `agent target not registered within <t>s`, `quartz nudge updated <n> rows`, `override not effective: first effect at `, `unknown override key `, `non-Boot entry has no db_url override`.

- [ ] **Step 1: 실패 테스트**(가짜 docker는 4a `FAKE_DOCKER_LOG` 방식): `REQ-521: jvm_sysprop override → JAVA_TOOL_OPTIONS env only (not argv)`, `REQ-524b: env override → -e NAME + child env`, `REQ-524a: overlay override written under overlay-dir/<tid> and mounted; removed on close`, `REQ-521: unknown override key → IllegalArgumentException`, `REQ-540a: DB roles injected; no --spring.datasource.url for non-Boot`, `REQ-540a: DB key in extraArgs → IllegalArgumentException`, `REQ-524b: forms marker without BBTG_SCHED_* env → IllegalStateException`, `REQ-531e: fireAt = now + fire_lead and ${FIRE_CRON_QUARTZ} substituted`, `REQ-531e: ready within 5s of fireAt → ready-too-close AssertionError`, `REQ-520d: container exits before ready → SUT startup failed + 50-line tail`, `REQ-520e: hang → docker kill --signal=QUIT then SUT readiness timeout`, `REQ-520b: log_literal/agent_marker/db_write/listen_port readiness detection`, `REQ-531a: nudge 0 rows → 5 retries then AssertionError with row list`, `REQ-531a: nudge >1 rows → immediate AssertionError`, `REQ-531a: nudge SQL contains SCHED_NAME`, `REQ-525b: assertFiredWithin pass/fail`, `REQ-552b: agent cfg written to agent-cfg-dir/<tid>.properties, mounted read-only as single file, deleted on close`, `REQ-552b: Java agent cfg serialization equals Python golden string`(Task 7의 리터럴), `REQ-533b: JAVA_TOOL_OPTIONS order jacoco → agent → -D`, `REQ-541b: lock entries do not get /t/<tid> url override`, `REQ-522a: close() removes container, cfg and overlay; leak marks leak:true`, `REQ-594a: Boot map without injection.mode → argv/mounts unchanged`(기존 4a 검사 유지 확인), `REQ-533b: Boot F7 agent map → agent/cfg mounts + -javaagent after jacoco`, `REQ-533b: Boot F7 applied deadline = Started + 10s`, `REQ-536b: --bbtg.agent.period-ms token → cfg period_ms, not passed to app`, `REQ-536c: --bbtg.agent.fire=<cohabitant> → cfg action fire`, `REQ-531a: original fire within window → nudge skipped + note`.
- [ ] **Step 2~4**: red → 구현 → green(`python3 tests/run_selftests.py --skill generate-scheduled-tests`).
- [ ] **Step 5: Commit** — `feat(forms-4b): ScheduledLauncher non-Boot launch, readiness, agent config and SCHED_NAME nudge`

---

### Task 13: `run-scheduled-job` — 비 Boot 사전 검사·조건부 빌드·sys props·누수 검사·`markLeak` 수정

**REQ-IDs:** REQ-520a, 524b, 526d, 552b, 595 (4a 후속 15)

**Files:**
- Modify: `skills/run-scheduled-job/cli.py`, `skills/run-batch-job/{cli,probe_forms}.py`(헬퍼 일반화), `skills/generate-batch-tests/templates/BatchLauncher.java`의 `markLeak`(정본은 여기에만 있다 — `ScheduledLauncher`는 `BatchLauncher`의 정적 메서드를 부른다), `skills/run-scheduled-job/SKILL.md`(옵션 표). 고정 예제의 `BatchLauncher` 복사본(`examples/**`)은 4a 후속대로 E2E가 템플릿에서 다시 복사하므로 고치지 않는다
- Test: `skills/run-scheduled-job/selftest.py`, `skills/run-batch-job/selftest.py`(markLeak)

**Interfaces:**
- Consumes: `agent_build.check_built`(Task 1), `runtime.json`(Task 11), 4a `sandbox_yaml_errors`·`forms_precheck` 헬퍼 — 지금은 서비스 `batch`·프로필 `batch`·F2 batch-map을 전제하므로 **`service="batch"`, `profile="batch"`, `map_filter=<기본: 종료형 비 Boot>` 키워드 인자로 일반화**하고(기본값 = 지금 동작, 4a 회귀 보호) `run-scheduled-job`은 `service="scheduled"`, `profile="scheduled"`, 상주형 비 Boot 필터로 부른다. selftest `REQ-526d: sandbox_yaml_errors(service=batch) unchanged`, `REQ-526d: sandbox_yaml_errors(service=scheduled) catches non-sandbox network`(run-batch-job·run-scheduled-job 각각).
- Produces: `nonboot_precheck(project, compose, maps, classes) -> list[str]`(spec §10 항목), 빌드 서비스 목록 = compose 모델 서비스 ∩ `{scheduled, scheduled-inject}`, `--build-override`·`--probe-startup`을 비 Boot에서 건너뛰고 안내 출력(exit 0), sys props(spec §10), 누수 검사에 cfg·overlay.

- [ ] **Step 1: 실패 테스트**: `REQ-526d: non-Boot scheduled not only on sandbox → exit 3`, `REQ-520a: non-Boot run does not require scheduled-startup.json/override.jar`, `REQ-552b: agent map without build → exit 3 (run --build-agent)`, `REQ-524b: empty/unknown-role override → exit 3`, `REQ-503a: selected class of unsupported batch-map (pascal_name match) → exit 3`, `REQ-526a: compose build lists only existing services`, `REQ-595a: leftover agent cfg / overlay for this RUN_ID → exit 4`, `REQ-524b: forms marker and secret env passed (secret not in argv)`, `REQ-595a: markLeak on unknown tid does not increase runs`(run-batch-job 스위트의 BatchLauncher Java 블록, 4a 후속 15 재현 먼저), `REQ-552b: Boot F7 agent map without agent build → exit 3`.
- [ ] **Step 2~4**: red → 구현 → green.
- [ ] **Step 5: Commit** — `feat(forms-4b): run-scheduled-job non-Boot precheck, conditional build and leak checks`

---

### Task 14: `--probe-forms` 폴백·정리 레지스트리·YAML 원문 검사 + N3 + rmtree

**REQ-IDs:** REQ-521(폴백), REQ-525d, REQ-595 (4a 후속 3·4·N3)

**Files:**
- Modify: `skills/run-batch-job/probe_forms.py`, `skills/run-batch-job/cli.py`(`unsupported_test_errors` pascal 대조, `rmtree` 분기), `skills/inspect-batch/cli.py`(forms-probe `via` 소비), `tests/run_tests.py`·골든(spring-batch-plain `strictExport` 기대 변경)
- Test: `skills/run-batch-job/selftest.py`, `skills/inspect-batch/selftest.py`

**Interfaces:**
- Produces: `forms-probe.json entries[name]`에 `via`, `via_fallback_from`(폴백일 때). inspect-batch: entry `verified:true`이고 `via == "overlay_file"`이면 `overrides[]`의 해당 출처 키 `via`를 `overlay_file`로 바꾸고 `override_unverified:`를 붙이지 않는다.

- [ ] **Step 1: 실패 테스트**: `REQ-521: jvm_sysprop unverified + classpath file source → overlay retry → via_fallback_from recorded`(가짜 docker), `REQ-521: sysprop-only source → no fallback`, `REQ-525d: inspect consumes fallback via → no override_unverified:`, `REQ-595a: stale probe registry from other RUN_ID → reported, not deleted, exit unaffected`, `REQ-595a: stale registry of same RUN_ID → cleaned`, `REQ-526d: --probe-forms rejects YAML text with batch on non-sandbox network`, `REQ-503a: unsupported_test_errors matches <pascal_name>BatchBlackBoxTest for non-identifier job ids`, `REQ-595a: rmtree uses onexc on 3.12+`.
- [ ] **Step 2~4**: red → 구현 → green. 하네스·골든에서 `strictExport` 기대(사유 없음·`via=overlay_file`)로 갱신하고 보고서에 이유(spec §8.3·§15)를 적는다.
- [ ] **Step 5: Commit** — `feat(forms-4b): probe overlay fallback, probe registry report and YAML sandbox check`

---

### Task 15: `check-test-code` R-F3·R-F4 + `troubleshoot-failures` 4b 분류

**REQ-IDs:** REQ-541a·b, REQ-552b, REQ-553 (4a 후속 1)

**Files:**
- Modify: `skills/check-test-code/cli.py`, `skills/troubleshoot-failures/cli.py`
- Test: 각 selftest + 하네스(Task 5 `rf3-*`·`rf4-*`)

**Interfaces:**
- Produces: 위반 태그 `[R-F3]`(a: 누락 키 이름 나열, b: 누락 lock 키), `[R-F4]`. troubleshoot 규칙(spec §11.3 표 문구 → 범주), `diagnostic_buckets`에 `agent`, `readiness`, `nudge`. CDS 경고 줄 무시.

- [ ] **Step 1: 실패 테스트**: `REQ-541a: R-F3 missing url override → violation`, `REQ-541a: R-F3 present → no violation`, `REQ-541b: R-F3 lock entry without @ResourceLock key → violation`, `REQ-552b: R-F4 agent cfg literal → violation`, `REQ-552b: R-F4 clean test → no violation`, `REQ-553a: classification of each 4b message`(8문구), `REQ-553a: CDS sharing warning ignored`.
- [ ] **Step 2~4**: red → 구현 → green.
- [ ] **Step 5: Commit** — `feat(forms-4b): R-F3/R-F4 checks and 4b failure classification`

---

### Task 16: 라우팅 문서 + SKILL.md 4b 생성 패턴 + lint 0건

**REQ-IDs:** REQ-550, 551, 580a

**Files:**
- Modify: `skills/run-batch-job/SKILL.md`(shade 프로파일 stale 문서화: `-Pshaded`로 프로브한 뒤 기본 `package`를 실행하면 jar 다이제스트·`classpath_strategy`가 달라져 사전 검사 exit 3 — 같은 프로파일로 다시 패키징하거나 `--probe-forms`를 다시 실행, 4a 후속 14), `commands/create.md`, `commands/run.md`(라우팅 표에 F3·F5·F7·F8 행, `--build-agent` 사전 단계), `skills/generate-scheduled-tests/SKILL.md`(`<!-- forms:begin -->` 절: 형태별 패턴 F3·F5·F7·F8 — spec §8.4 표의 테스트 패턴, `startResident` + `assertFiredWithin`, agent 경로는 런처가 자동 처리(테스트는 agent를 언급하지 않음), 실패·대조군 패턴(§8.6), lock 진입점의 `@ResourceLock`, R-F3 재정의 인자, `--fire-lead`는 관측한 기동 시간의 2배 이상으로 잡으라는 안내), `skills/run-scheduled-job/SKILL.md`, `skills/inspect-batch/SKILL.md`(새 선택자·옵션), `docs/batch-forms.md`(4b 형태 추가 사례: agent 절, 준비 신호 절, shade 프로파일 stale 문서화 — 4a 후속 14)
- Test: lint `[]`×3, E2E-F12 정적 단언(`--case E2E-F12`는 Task 21 전까지 수치 단언이 red일 수 있음 — 라우팅 표 단언만 green 확인)

- [ ] **Step 1~3**: 문서 작성 → lint → `python3 tests/e2e/forms/run_e2e.py --self-check`.
- [ ] **Step 4: Commit** — `docs(forms-4b): routing tables, generation patterns for F3/F5/F7/F8, forms guide`

---

### Task 17: 고정 산출물 `examples/forms/f3`·`f5` + E2E-F3·F5 green

**REQ-IDs:** REQ-511, 512, 520, 525b, 531, 536a, 540, 541a, 542, 571, 595

**Files:**
- Create: `examples/forms/f3/**`, `examples/forms/f5/**`(4a `examples/forms/f6a`와 같은 구조 — `docker/**`(prepare-test-env 산출)와 `src/test/**`(생성 테스트·SQL)만 고정한다. batch-map·test-plan은 고정하지 않고 E2E-F11이 재생성해 대조한다. 진단 예제가 쓰는 `.bbtg/forms-readiness.json`은 E2E 준비 단계가 `inspect-batch --readiness-timeout`으로 만든다)
- Modify: 필요 시 제품 코드(재현 테스트 먼저)

- [ ] **Step 1**: 4a Task 17 절차대로 fixture 사본에 Pre-Step → inspect → plan-tests → 생성 지시서(SKILL.md forms 절)를 따라 테스트·SQL을 작성하고 check-test-code 통과 확인. 진단 테스트 `ReadinessTimeoutDiagnosticTest`·`StartupFailedDiagnosticTest`(태그 `diagnostic`)를 F3 예제에 둔다.
- [ ] **Step 2**: `python3 tests/e2e/forms/run_e2e.py --case E2E-F3`, `--case E2E-F5`(JDK17, 직렬). 실패는 systematic-debugging으로 원인을 고친다(재현 selftest 먼저). 케이스별 소요를 보고서에 기록.
- [ ] **Step 3**: 누수 확인(`docker ps -a --filter label=bbtg.run=<RUN_ID>` 0, compose 프로젝트 0).
- [ ] **Step 4: Commit** — `test(forms-4b): frozen F3/F5 examples; E2E-F3/F5 green`

---

### Task 18: 고정 산출물 `examples/forms/f7`·`f8` + E2E-F7·F8 green

**REQ-IDs:** REQ-514, 515, 521, 523b, 524b, 525b, 533, 536b·c, 541, 552, 571, 595

- [ ] **Step 1**: Task 17과 같은 절차로 `examples/forms/f7`·`f8`. F8 예제에 `IgnoreMainMainScheduledBlackBoxTest`(태그 `diagnostic`, 재정의 경로 — "override not effective"로 실패하는 것이 기대). F7 예제에 R-F3 준수 인자.
- [ ] **Step 2**: `--case E2E-F7`, `--case E2E-F8` green, 소요 기록.
- [ ] **Step 3**: 누수 확인.
- [ ] **Step 4: Commit** — `test(forms-4b): frozen F7/F8 examples; E2E-F7/F8 green`

---

### Task 19: E2E-F10·F1·F2·F11 green

**REQ-IDs:** REQ-501~505, 502b, 521, 525d, 542, 550, 571

- [ ] **Step 1**: forms-mixed 대상 테스트를 고정 예제 `examples/forms/f10/`(구조는 f6a와 같음)에 둔다 — `CleanupJob`(F6c, F7 동거 suppress) 테스트와 `StatsPoller`(`cohabitants_uncontrolled`) 테스트. E2E-F11이 f10도 검사한다.
- [ ] **Step 2**: `--case E2E-F10`, `--case E2E-F1`, `--case E2E-F2`(strictExport 폴백), `--case E2E-F11` green.
- [ ] **Step 3: Commit** — `test(forms-4b): E2E-F10 mixed cohabitants; F1/F2/F11 green`

---

### Task 20: 3a 리스너 E2E-L16 축소(회귀 시간 여유)

**REQ-IDs:** REQ-592 (3a REQ-268 상한 2700초 유지)

**Files:**
- Modify: `tests/e2e/listener/run_e2e.py`(L16이 하위 회귀를 부를 때 `--skip-unit`), 하위 E2E(`tests/e2e/batch/run_e2e.py` 등)에 `--skip-unit` 지원이 없으면 추가(그 E2E 안의 `run_tests`·`run_selftests` 재실행 단계만 건너뜀, 고유 단언 유지)
- Test: `python3 tests/e2e/listener/run_e2e.py --self-check`, `--case E2E-L16`(소요 전후 비교 기록)

- [ ] **Step 1**: L16 코드에서 하위 실행이 단위 회귀를 다시 도는 지점을 찾아 보고서에 줄 번호와 측정값(4a 774초)을 적는다.
- [ ] **Step 2**: `--skip-unit` 구현·전달. 단언 목록은 줄지 않아야 한다(전후 라벨 수 비교를 보고서에).
- [ ] **Step 3**: `--case E2E-L16` 실행, 소요 감소 확인.
- [ ] **Step 4: Commit** — `test(listener): skip nested unit regressions in E2E-L16 to keep --all under budget`

---

### Task 21: 문서·버전·CI·수치 + 최종 회귀 게이트 + 매트릭스 4b 100%

**REQ-IDs:** REQ-570, 571, 580a, 590~596 + 4b 대상 전부(매트릭스)

**Files:**
- Modify: **수치 하드코딩 22곳**(`grep -rn "90/90\|21/21\|1\.6\.0" tests/e2e/*/run_e2e.py` — batch `:241-242,340`, scheduled `:378`, listener `:833,901,905-906`, dbjob `:1147,1232-1241,1260-1269`, forms `:633-635,658,660`; 줄은 4a HEAD 기준 대략). 이번에 한 모듈 `tests/expected_counts.py`(`HARNESS_CASES`, `SELFTEST_SUITES`, `PLUGIN_VERSION`, `SKILLS`)로 모으고 다섯 E2E가 import하게 바꾼 뒤 새 값으로 갱신한다(다음 단계에서 같은 수정을 반복하지 않게). README KO/EN(지원 표 F3·F5·F7·F8 = 지원, 한계: 하드코딩 `SchedulingConfigurer`·람다 안 등록·비 Boot PostgreSQL·클러스터 Quartz·비기본 테이블 접두, agent 그레이박스 설명, 수치), `.claude-plugin/plugin.json` 1.7.0, CI 주석 수치, 각 E2E `docs_check` 기대값, `tests/e2e/forms/run_e2e.py` `CASE_BUDGET`(실측 × 1.5), 요구사항명세 매트릭스(4b 행 수용 테스트 칸을 실제 테스트 이름으로, Status 🟢, Coverage(4b) 줄)
- [ ] **Step 1**: 문서·수치 갱신 → `--case E2E-F12` green.
- [ ] **Step 2: 최종 회귀(직렬, JDK17)**: `run_tests.py` → `run_selftests.py` → `compileall` → forms `--all`(≤ 1800초) → forms `--regression` → batch `--all` → scheduled `--all` → listener `--all`(≤ 2700초) → dbjob `--all`. 각 RUN_ID 누수 0(컨테이너·프로브 라벨·compose 프로젝트·agent cfg·overlay).
- [ ] **Step 3**: 매트릭스 갱신 — 각 green REQ가 실제 통과 테스트 이름과 대응하는지 대조.
- [ ] **Step 4: Commit** — `docs(forms-4b): README support table, version 1.7.0, matrix 4b green`

---

## Self-Review

1. **Spec coverage**: §4 agent → T1·T7·T12·T13; §5.1·5.2 → T6·T8; §5.3 → T6·T9; §5.4 → T0·T6·T10; §5.5 → T6; §6 → T11; §7 → T6·T7·T12; §8.1 → T6·T12; §8.2 → T12; §8.3 → T6·T14; §8.4·8.5·8.6 → T10·T12·T16·T17·T18; §9 → T7·T8·T9·T19; §10 → T13; §11 → T10·T15·T16; §12 → 각 task 오류 문구; §13 → T0·T11·T13·T14·T15·T16·T20; §14 → T2~T5·T17~T19; §15 → 이미 반영(요구사항 커밋 8b49527), 매트릭스 T21.
2. **Placeholder**: 없음. 생성 테스트 코드(예제)는 LLM 생성 단계 산출물이라 계획에 코드를 싣지 않고 SKILL.md 지시서(T16)와 E2E 단언(T2)이 계약이다(4a와 같음).
3. **Type consistency**: `name`·`file_stem`·`pascal_name` 규칙은 Global Constraints 한 곳, agent 직렬화 기대 문자열은 T7 리터럴을 T12가 재사용, 실패 문구는 T12 Interfaces 한 곳에서 T15가 읽는다.
4. **Review Focus**: 5줄 모두 소유 task에 테스트 이름으로 배정했다.

## Execution Handoff

사용자 위임(2026-10-22): subagent-driven. 구현자 `general-purpose`(T1·T8·T9·T12는 opus), 리뷰어 `pr-review-toolkit:code-reviewer`(변이 시험 필수).

## 부록 A. 계획 리뷰 1라운드 반영 (2026-10-22, 컨트롤러 판정)

G = GPT(`kiro gpt-5.6-sol`), S = Claude(`design-doc-reviewer`, claude-fable-5-1), Z = Gemini 슬롯(`agy gemini-4-argon-high`가 10분 시한에 JSON 없이 끝나 `kiro glm-5`로 대체 — 결과는 아래 Z 행).

| 지적 | 판정 | 반영 |
|---|---|---|
| G-I1 red 커밋과 "실패 0" 충돌 | 수용 | Global Constraints "이중 루프와 red 기간"(소유 task 표) |
| G-I2 `period_ms` 전달 경로 없음 | 수용 | Task 7 주기 축소 채널(`--bbtg.agent.period-ms`·`--bbtg.agent.fire`), Task 12 selftest |
| G-I3 시나리오 JVM 종료 | 수용 | Task 1 자원 정리 + 30초 종료 단언 |
| G-I4 디렉터리 `os.replace` 불가·동시 빌드 | 수용 | 파일 단위 교체 + `flock`, selftest 2개 |
| G-I5 `form_for` 없음 | 수용 | `forms.form_of` 사용 |
| G-I6 batch 전용 사전 검사 헬퍼 | 수용 | 서비스·프로필 인자로 일반화(Task 13) |
| G-I7, S-I11 Task 0 기대값이 Task 6에서 깨짐·동어반복 | 수용 | 리터럴 기대, Task 6이 4종으로 갱신 |
| G-I8 4a fixture 골든 없음 | 수용 | Task 0이 두 fixture 골든 캡처, `ALLOWED_4B_DIFFS` |
| G-I9 다중 스케줄러 agent 스키마 | 수용 | `agent.quartz` 목록 정본, 직렬화 골든 2개 |
| G-I10 Quartz `idleWaitTime` 폴링 지연 | 수용 | overlay `idleWaitTime=1000` 또는 창 확장(Task 2 규칙, Task 8·12 구현) |
| G-I11 run-batch-job SKILL.md 누락 | 수용 | Task 16 |
| G-I12, S-I12 `markLeak` 위치 | 수용 | `BatchLauncher`만 |
| G-I13 `AmbiguousMain`은 예외 | 수용 | raise + 소비자 변환 |
| S-I1 Boot F7 agent 경로 소유 없음 | 수용 | Task 12 Boot 분기 agent 부착 + selftest, Task 13 Boot agent 빌드 검사 |
| S-I2 `kinds` 집계 골든 | 수용 | 기본 4키 유지, 나머지는 있을 때만 |
| S-I3 수치 하드코딩 22곳 | 수용 | Task 21 `tests/expected_counts.py` |
| S-I4 `injection.mode`·`facts.agent` 의미 | 수용 | Task 3 기대 재계산, Task 7 `facts.agent` = 발화 대상만 |
| S-I5 java-executor 첫 지연 출처 | 수용 | Task 4 사이트별 출처 표 |
| S-I6 요구사항 본문 REQ-521·531e·570b 미반영 | 수용 | 요구사항명세 본문·역전파 절 갱신(별도 커밋) |
| S-I7 예제 구조 모순 | 수용 | `docker/**`·`src/test/**`만 고정 |
| S-I8 진단 준비 시한·예산 | 수용 | `--readiness-timeout =10`, 1500초 초과 시 그룹 분할 판정 |
| S-I9 Task 1이 E2E보다 앞섬 | 수용(근거 명시) | Task 1 머리 주석 |
| S-I10 커밋 트레일러 모델명 | 기각 | 이 세션의 attribution 지시가 `Claude Opus 5.5`이며 계획 값과 같다 |
| S-I13 소유 테스트 없는 spec 항목 4개 | 수용 | Task 1(2.5.x), Task 12(원래 발화 가드), Task 8(pause 경쟁 가드), Task 6(후보 없음) |
| Z-I7 가짜 docker 방식 참조 | 수용 | Task 12 `ResidentProbe`·`_resident` 참조 |
| Z-I9 `fire_lead_s` 지침 | 수용 | Task 16 SKILL 안내 |
| Z-I12 L16 단언 보존 확인 | 이미 반영 | Task 20 Step 2(전후 라벨 수 비교) |
| Z-I1~I6·I8·I10·I11·I13 | 기각(변경 불요) | 계획에 이미 있는 내용의 확인이거나(버전 bump는 Task 21, 신규 상수·파일, 스파이크 경로는 디스패치가 전달, 허용 문자 동기화는 Task 7·12 selftest, baseline.md는 gitignore 로컬 기록, F12는 Task 21에서 green) 의도된 red 흐름 |

