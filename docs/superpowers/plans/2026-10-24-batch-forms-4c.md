# 배치 실행 형태 확장 4c — 순수 Java `main` 크론(F9) + agent 시계 이동 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg가 순수 Java `main`이 크론으로 작업을 돌리는 앱(F9 — cron-utils·cron4j·자체 시각 비교 루프 `hand_rolled`·외부 OS cron이 부르는 1회 실행형 `one_shot`)을 SUT 소스 수정 없이 탐지·생성·실행한다. 하드코딩 크론은 agent 가로채기(`cron4j_*`·`cronutils_*`), 자체 루프의 리터럴 시각은 agent 시계 이동(앱 범위 클래스의 시각 API 호출 치환), 설정값 크론·시각은 재정의, 1회 실행형은 테스트별 스키마 + 종료 코드로 판정한다. 4c가 끝나면 요구사항 매트릭스가 대상 기준 45/45 green이다.

**Architecture:** `batch-forms-4b` 위 `batch-forms-4c` 브랜치(HEAD `ca76257`).
- 분류: `common_lib/forms.py`에 `FORMS["F9"] = Form("cron_main", "per_entry", "scheduled", ("plain",), _F9_SIGNALS)`, 라우팅은 kind 집합 대신 엔트리 술어 `forms.is_resident`·`forms.is_terminating_nonboot`. 동점 패턴은 `runtime_adapters/patterns.py`(`BOOT_RUN`·`NONBOOT_CTX_NEW`) 한 곳.
- 탐지: 신규 `inspect-batch/detect_cron_main.py`(plain 4패턴 + spring `CronExpression` 인식기), inspect `--cron-main "<main FQN>#<method>@<k>"`.
- agent: `run-scheduled-job/agent/`에 cron4j·cron-utils 액션 4종과 clock 치환(별도 `AgentBuilder`, 상수 풀 사전 필터), 설정 version 2. 계획·직렬화는 `common_lib/agent_plan.py`.
- 실행: 상주형 F9 = `ScheduledLauncher`(scheduled 경로), 1회 실행형 = `BatchLauncher.launchPlainMain`(batch 경로, `TestSchema`). `TestSchema`·`SchemaDb`는 `skills/common_lib/java_templates/`로 옮긴다.

**Tech Stack:** Python 3.9+(스킬), Java 17(템플릿·agent·fixture), ByteBuddy 1.14.19, cron4j 2.2.5, cron-utils 9.2.1(9.2.0은 Task 0 확보 결과에 따름 — Ruling R-2), slf4j-api·slf4j-simple 1.7.36, Spring Framework 6.1.14(`cron-expression` 앱만), HikariCP 5.1.0, mysql-connector-j 8.0.33, JUnit Jupiter 5.10.2, maven-compiler 3.13.0·surefire 3.2.5·jar 3.3.0·dependency 3.6.1, MySQL 8, Docker compose v2, WireMock 3.5.4. 모두 `~/.m2` 캐시(2026-10-24 확인: cron4j 2.2.5·cron-utils 9.2.1·spring-context 6.1.14·byte-buddy 1.14.19·slf4j 1.7.36 있음, **cron-utils 9.2.0 없음**). 구현자는 첫 사용 전에 `ls ~/.m2/repository/<group>/<artifact>/<ver>`로 다시 확인한다.

**Spec:** `docs/superpowers/specs/2026-10-24-batch-forms-4c-design.md`(binding, §17 리뷰 반영본). 선행 계약: 4b spec `2026-10-22-batch-forms-4b-design.md`(§18 정오표), 4a spec(§18 정오표).
**요구사항명세:** `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md` — "요구사항 역전파 (4c spec, 2026-10-24)" 절이 이미 반영됨(커밋 `d2d5c85`).
**스파이크(시작점, gitignore):** `.superpowers/sdd/2026-10-24-batch-forms-4c/spike/` — `src/impl/io/bbtg/agent/impl/Installer.java`(clock `MemberSubstitution` `clockSubstitution()` ≈125행, ASM `DateCtorAndIndy` ≈168행, cron4j advice `C4jSchedule`·`C4jStart` ≈241·255행, cron-utils advice `CuForCron`·`CuTtn` ≈263·270행, 처리기 `Lib` ≈283행), `src/boot/io/bbtg/agent/boot/Hook.java`(시각 대체 메서드 전부), `src/app/demo/{clock,c4j,cu}/*.java`(시나리오), `q1.sh`(14변형 목록: `lt ltz ldt instant zdt millis calendar date clock-stored methodref dateref inner nested realhelper`), `build.sh`(클래스패스).

**4c 대상 REQ(분모):** REQ-516, 534, 537(Should), 502(c), 505(`cron_main`), 536(d), 552(b 시계 이동), 571(F9) — 그리고 역전파 REQ-540(a 1회 실행형 예외), 문서 REQ-570(1.8.0·fixture 표), 회귀 REQ-590~596 재확인. 완료 시 전체 45/45.

## Global Constraints

- **worktree**: `/Users/changjoonbaek/workspace_claude-code/bbtg/.claude/worktrees/batch-forms-4c`, 브랜치 `batch-forms-4c`. 모든 명령은 이 디렉터리에서 평범한 형태(`git` 그대로, `git -C` 금지)로 실행한다. 다른 저장소로 `cd`·변수로 계산한 경로를 넣은 명령·복잡한 파이프를 쓰지 않는다(worktree 가드가 거부). 복잡한 처리는 scratchpad의 Python/셸 스크립트 파일로 실행한다(한글 줄이 있으면 `# -*- coding: utf-8 -*-`).
- **JDK**: 기본 `java`는 11이다. Java 단계(fixture 빌드, Java selftest, agent 빌드, E2E)는 앞에 `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH"`를 붙인다(이하 `J17`로 적는다 — 실제 명령에는 접두 전체를 쓴다).
- **회귀 실행 순서**: `python3 tests/run_tests.py`를 **먼저**, 그다음 `python3 tests/run_selftests.py`. `--skill`·`--fixture`는 값 하나.
- **기준선(HEAD `ca76257`, JDK17)**: 4b 최종(2026-10-23) `run_tests.py` 134/134, `run_selftests.py` 21/21(common_lib 656·inspect-batch 769·generate-scheduled-tests 229·plan-tests 229·run-scheduled-job 150, SKIP 기존 3건 — run-dbjob-tests·run-listener-tests·run-scheduled-job 각 1). Task 0 Step 1이 스위트별 수치를 `.superpowers/sdd/2026-10-24-batch-forms-4c/baseline.md`(gitignore)에 다시 기록한다. 모든 task 뒤 각 스위트는 기준선 이상, 실패 0, 새 SKIP 0.
- **최종 수치(Task 18 확정)**: `run_tests.py` = 134 + 4c 하네스 케이스(Task 2 목록 26건 → 예정 160, 실제 수는 Task 2 보고서와 Task 18이 확정), `run_selftests.py` 21/21(**새 스위트 없음** — `BatchLauncher` Java 검사는 4b와 같이 `run-batch-job` 스위트에 둔다), `python3 -m compileall -q skills tests` 0, 스킬 29개, plugin **1.8.0**, lint 세 줄 `[]`.
- **Python 3.9 문법**: `from __future__ import annotations` 아래에서만 `list[str]`·`X | None` 어노테이션, `match` 금지. 새 selftest는 batch-map을 스스로 만들거나 커밋된 입력만 읽는다(CI `compat-py39`는 tree-sitter 없이 selftest만 돈다 — `detect_cron_main`의 `rows(project)`는 파서 없이 동작해야 한다).
- **E2E 직렬**: `tests/e2e/*/run_e2e.py`는 한 번에 하나. 호스트 포트 MySQL 13307·WireMock 9091 공유. 시작 전 `docker ps`로 다른 세션 컨테이너를 확인하고 남의 것은 건드리지 않는다.
- **정리 범위**: Docker 정리는 RUN_ID 라벨(`bbtg.run=<RUN_ID>`)·이 세션 compose 프로젝트(`bbtg-e2e-<kind>-<RUN_ID>`)·프로브 라벨(`bbtg.probe=<schema>`)로만. `docker rm $(docker ps -aq)`·`docker system prune`·넓은 `pkill` 금지. agent cfg(`docker/bbtg-agent-cfg/<tid>.properties`)·overlay(`docker/bbtg-overlay/<tid>/`)·테스트 스키마(`<base>_<tid>`)는 자기 tid만 지운다. 백그라운드 프로세스는 PID를 잡아 그 PID만 종료한다. 테스트·스크립트는 `trap 'cleanup' EXIT INT TERM`/`finally`로 모든 종료 경로에서 정리한다.
- **사유 접두 닫힌 집합**: 새 접두 없음(spec §3.1). `forms.add_reason()`만 쓴다. 4c가 쓰는 접두: `trigger_unavailable:`, `form_unknown:`, `coexisting_conflict:`, `override_unverified:`, `jdbc_url_hardcoded:`, `config_source_dynamic:`, `runtime_unknown:`, `build_unsupported:`, `dialect_unsupported:`.
- **허용 문자(agent 설정 v2, spec §5.3)**: 키 `[A-Za-z0-9._]+`. 값은 키별 — 기존 키 `VALUE_RE = [A-Za-z0-9._$#:,-]*`, `site.N.expr`만 `EXPR_RE = [0-9A-Za-z*/,?#\- ]{1,120}`, `clock.target` `([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?`, `clock.zone` `[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*`. 인덱스 `[1-9][0-9]{0,5}`. `clock.scope` 금지 접두 `java.`·`javax.`·`jdk.`·`sun.`·`io.bbtg.`·`com.cronutils.`·`it.sauronsoftware.`. `JAVA_TOOL_OPTIONS -D` 키 `[A-Za-z0-9._-]+`·값 `[A-Za-z0-9._:/?&=%@+,-]+`(4a), env 키 `[A-Z_][A-Z0-9_]*`. 크론 값(공백 포함)은 `overlay_file`·`env`만(4b Ruling).
- **SUT 소스 무수정(REQ-535)**: fixture·사용자 프로젝트의 `src/main/**`, `pom.xml`, `src/main/resources/**`를 어떤 단계도 쓰지 않는다. 쓰기 허용: `docker/**`, `.bbtg/**`, `target/**`, `src/test/**`.
- **기존 판정 불변(REQ-594)**: `tests/forms_golden.py` 비교 대상(Task 0에서 6 → 11 fixture로 확장)의 inspect·prepare-test-env 산출은 diff 0이어야 한다. 술어 전환(Task 3)·동점 패턴 정리(§3.5)·v2 직렬화(Task 5)가 골든을 바꾸면 그 task는 실패다(정당한 변화면 spec §18 정오표에 fixture와 변화를 적고 컨트롤러 판정).
- **명명(spec §3.2)**: 엔트리 `name = <main FQN>#<job method>@<k>`(k = 같은 `main` 안 F9 등록 순서, 0부터). `file_stem = scheduled_file_stem(<main FQN>, <job method>)` + (같은 (main, job method) 쌍이 2개 이상이면 `-<k>`), `pascal_name = <MainSimple><JobMethodPascal>` + (2개 이상이면 `<k>`). 저장값을 재계산하지 않는다. 테스트 클래스: 상주형 `<pascal_name>ScheduledBlackBoxTest`, 1회 실행형 `<pascal_name>BatchBlackBoxTest`. 선택자 `cron <main FQN>#<method>@<k>`, `CRON_SELECTOR_RE = ^[\w.$]+#\w+@\d+$`(`EXECUTOR_SELECTOR_RE`와 같은 형식).
- **SKILL.md 표식**: 4c 생성 패턴은 `skills/generate-scheduled-tests/SKILL.md`(391~608행)·`skills/generate-batch-tests/SKILL.md`(321~397행)의 기존 `<!-- forms:begin -->`…`<!-- forms:end -->` 안에 둔다. 그 안에는 형태 lint 토큰(레지스트리 신호 리터럴 — 예: `it.sauronsoftware.cron4j.Scheduler`, `com.cronutils.model.time.ExecutionTime`)을 쓰지 않는다(단순명 `Scheduler`·`ExecutionTime`은 허용).
- **selftest 형식**: `check(name, actual, expected)` 3인자(`scan-test-assets`만 4인자). 이름 `REQ-5xx[a-z]: <설명>`. 생성된 Java 테스트에는 REQ-ID를 넣지 않는다.
- **이중 루프와 red 기간**: E2E(Task 2)·하네스 red 케이스(Task 2)는 기능보다 먼저 쓰고 약화하지 않는다. 출력 형식 가정이 틀렸을 때만 매칭을 고치고, 동작이 틀리면 제품 코드를 재현 테스트와 함께 고친다. **task 완료 조건의 "실패 0"은 기존 케이스 + 이미 소유 task가 끝난 4c 케이스에 적용한다.** 소유 task가 남은 4c red는 허용하며 각 보고서에 "남은 red 목록(케이스 id → 소유 task)"을 적는다. 브랜치는 push하지 않으므로 중간 커밋 red는 CI에 닿지 않는다. 소유 표는 Task 2 끝.
- **변이 시험**: 각 task 리뷰어는 새 단언 중 최소 3개에 대해 제품 코드를 일부러 망가뜨려 테스트가 실패하는지 확인하고 결과를 리뷰에 적는다.
- **계획 판정(Ruling) — spec이 정하지 않은 값을 이 계획이 정한다(Task 18이 spec §18 정오표로 옮긴다):**
  - **R-1 설정 버전**: `agent_plan.serialize`·`ScheduledLauncher.serializeAgent`는 v2 키(`*_fire`·`*_suppress` cron 액션, `site.N.expr`, `clock.*`)가 하나라도 있을 때만 `version=2`를 쓰고, 없으면 지금과 바이트 단위로 같은 `version=1`을 쓴다(4b 골든 문자열·`examples/forms/f3…f10` 불변). v2 키 순서: `version` → `site.<n>.{id,class,method,line,action,expr,period_ms}`(`expr` 줄은 cron 액션 사이트에만) → `quartz.<n>.*` → `clock.{scope,target,zone,lead_ms}`(`scope`는 쉼표 목록). `AgentConfig.parse`는 1·2 모두 읽는다.
  - **R-2 cron-utils 9.2.0**: Task 0이 `mvn -q dependency:get -Dartifact=com.cronutils:cron-utils:9.2.0`로 확보를 시도한다. 성공하면 spec 목록 그대로, 실패하면 `CRON_LIB_VERSIONS["cron-utils"] = ("9.2.1",)`로 줄이고(실측 없는 버전을 지원 목록에 두지 않는다 — spec §5.4 "실측한 버전만" 원칙) README 한계 문구도 9.2.1만 적는다. 판정은 Task 0 보고서에 남기고, 제외했다면 Task 18이 spec §18 정오표·README 한계에 기록한다(G-I2).
  - **R-3 cron-utils 첫 발화 지연**: `cronutils_fire`의 첫 `timeToNextExecution`/`nextExecution` 반환 지연은 설정 키를 늘리지 않고 상수 `CRONUTILS_FIRE_LEAD_MS = 2000`(스파이크 `cronutils.lead.ms`)이다. Python `agent_plan.CRONUTILS_FIRE_LEAD_MS`와 Java 상수가 같음을 selftest가 원문 대조한다.
  - **R-4 시계 이동 기본 lead**: `clock.lead_ms`의 기준값은 `readiness.fire_lead_s × 1000`(기본 30초, `--fire-lead`로 조정)이고, 탐지기는 spec §7.3대로 `lead_eff = max(기준값, loop_sleep_ms + 1000)`(+자정 보정)을 `agent.clock.lead_ms`에 기록한다. 이유: launcher의 "ready too close" 검사(`READY_MARGIN_S = 5`, `ScheduledLauncher.java:367`)가 `fireAt = fire_real_ms`에도 그대로 적용되므로 3초 lead면 항상 실패한다.
  - **R-5 `launchPlainMain` 서명**: spec §8.1의 `launchPlainMain(String tid, TestSchema schema, Map<String,String> overrides, Duration timeout)`에 진입점 식별이 없어 1회 실행형이 둘 이상인 앱을 구분할 수 없으므로, `launchPlainMain(String tid, String entryStem, TestSchema schema, Map<String,String> overrides, Duration timeout)`(entryStem = batch-map `file_stem`, `ScheduledLauncher.startResident`와 같은 규칙)으로 둔다. `schema`는 DB effects가 없으면 `null`. 반환은 기존 `BatchLauncher.Result(exitCode, stdout, stderr, elapsed)`(stdout·stderr는 이미 tail) — spec의 `Result{exitCode, stdoutTail, stderrTail}`와 같은 정보.
  - **R-6 cron 라이브러리 실패 케이스 범위**: spec §9의 cron4j·cron-utils 행(`*_fire` + `period_ms=2000`)은 `trigger.kind == *.hardcoded`(대상이 agent 발화 사이트) 엔트리에만 생성한다. externalized 엔트리는 1회 발화라 지속을 볼 수 없으므로 실패 케이스 없이 plan `notes`에 `failure continuation not observable for externalized <scheduler> entry (fires once)`를 남긴다(spec §9 "어느 것이든 · unknown" 행과 같은 처리).
  - **R-7 `propagates` 판정 조건**: `main` 도달 범위에 데몬이 아닌 스레드 시작(`new Thread` + `setDaemon(true)` 없음, `Executors.*`, cron4j `Scheduler`(`setDaemon(true)` 없음), Quartz)이 하나라도 있으면 예외가 `main`에서 전파돼도 JVM이 끝나지 않으므로 `job.exception_handling = "unknown"`으로 기록한다(→ 실패 케이스 없음 + `notes`). `java-cron-main/cron-utils` fixture의 다른 루프 스레드는 데몬이다. **둘째 조건(F-I5)**: 작업 호출 체인이 `main` 스레드에서 Thread·Runnable·람다·executor 경계를 넘지 않고 실행될 때만 `propagates`다 — 생성한 스레드 안의 잡히지 않는 루프(예외가 그 스레드만 죽인다)는 `unknown`.
  - **R-8 시계 동거 판정 대상**: D8(`coexisting_conflict: clock shift would move cohabitant <name>`)의 "시각 기반 동거"는 같은 `clock.scope` 접두 안 클래스의 다른 `hand_rolled` 루프와 `*_suppress`로 무력화되지 않은 cron-utils 루프다.
  - **R-9 범위 밖 시각 읽기 fixture**: spec §12.1의 "앱 범위 밖 유틸 jar"는 `tests/java-cron-main/cron-unsupported`에서 같은 소스 트리의 범위 밖 패키지(`com.vendor.timeutil.WallClock`)로 재현한다(별도 jar 빌드·설치를 피함). 탐지 규칙(Task 6)은 소스가 없는 jar 클래스도 같은 사유를 내도록 일반화한다.
  - **R-10 `launchPlainMain` Java 검사 위치**: `generate-batch-tests`에는 selftest 스위트가 없으므로 `BatchLauncher.launchPlainMain` 검사는 4b와 같이 `skills/run-batch-job/selftest.py`의 BatchLauncher Java 블록(≈272행)에 둔다(스위트 수 21 유지).
  - **R-11 E2E-F11 범위**: spec §12.2는 `examples/forms/f9`(상주 cron-utils + 1회 실행형) 검사를 요구하지만, E2E-F9 실행에 다섯 앱의 고정 예제가 모두 필요하므로 E2E-F11은 다섯 앱(`cron-utils`·`cron4j`·`hand-rolled`·`hand-rolled-config`·`one-shot`) 모두를 검사한다(spec 요구의 상위 집합).
- **`exit_code.mapping` 표기 규칙(F-I10·S-I5)**: 키는 문자열 종료 코드. 리터럴 `System.exit(0)` 또는 정상 반환 → `"0": "success"`; 그 밖 리터럴 `System.exit(<n>)` → `"<n>": "System.exit(<n>)"`; 잡히지 않은 예외 → `"1": "uncaught exception"`(리터럴 `System.exit(1)`이 있으면 그 표기가 이기고 이 항목은 두지 않는다). `cron_main` batch-map은 `exit_code.generator`를 두지 않는다(Boot `ExitCodeGenerator` 개념이 없음) — 따라서 check-test-code BB7(`generator == "none"`일 때 비0 기대 경고)은 1회 실행형 테스트에 걸리지 않는다. Task 1(fixture)·Task 2(하네스)·Task 6(탐지)·Task 14(plan `expected.exit_code`)가 이 규칙 하나를 쓴다.
- **회귀 가드 검사 표기(S-I10)**: 기존 동작이 바뀌지 않음을 고정하는 검사(골든·"unchanged"·"still"·기존 검사 재사용)는 각 task 테스트 목록에 **(green before and after)**로 표시한다 — red 확인은 새 동작 검사에만 요구하고, 이 검사는 변경 전에도 green이고 변경 뒤에도 green이어야 한다.
- **언어·커밋**: 산문·주석은 한국어, 식별자·커밋 메시지는 영어. 모든 커밋 메시지는 다음 두 줄로 끝난다.
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU
  ```

## Review Focus

spec이 함의하지만 task 테스트가 놓치기 쉬운 입력·실패 모드(위험한 것부터). 각 줄의 고정 테스트는 소유 task에 넣었다.

1. **agent 발화 신호의 action 이름** — Python `readiness.agent_signal`(`readiness.py:155`)·`agent_plan.fires_target`와 Java `ScheduledLauncher.agentSignal`(≈492행)이 `action == "fire"`·`"action=fire"`를 하드코딩한다. 그대로 두면 `cron4j_fire`·`cronutils_fire` 대상이 readiness `agent_marker`를 고르지 못하거나 "agent target not registered within <t>s"로 모두 실패한다. → Task 5 selftest `REQ-534b: fires_target/agent_signal for cron4j_fire and cronutils_fire target sites`, Task 11 selftest `REQ-534b: Java agentSignal uses the site action (cronutils_fire)`.
2. **annotate 전 행에 쓰는 술어** — `inspect-batch/cli.py`의 `--list`는 `detect_resident.apply_blocking(eps, …)`(cli.py ≈259행)을 `_finish`(= `forms.annotate`) **전에** 부른다. `forms.is_resident(entry)`를 `entry.lifecycle`만으로 구현하면 lifecycle이 아직 없는 행에서 False가 되어 F6a 차단 사유가 조용히 사라진다(골든은 `springboot-resident`만 잡는다). → Task 3 selftest `REQ-580b: is_resident/is_terminating_nonboot fall back to registry lifecycle when entry has no lifecycle (pre-annotate rows)` + `REQ-594a: apply_blocking on pre-annotate rows unchanged`.
3. **기존 plain `main`의 `one_shot` 오탐** — `one_shot` 패턴(루프·스케줄러 없는 `main` + effects ≥ 1)이 `tests/java-quartz` `QuartzMain`(Quartz start 후 반환), `tests/java-executor` `Main`·`IgnoreMain`(`join()`), `tests/forms-static/*` plain 앱에 걸리면 하네스 `jq-list`·`jx-list`·`_STATIC_EXPECT`와 E2E `STATIC_EXPECT`가 깨진다. → Task 6 selftest `REQ-516d: mains that start F5/F8/F9 schedulers, threads or block (join/await) are not one_shot` + `REQ-516d: java-quartz/java-executor/forms-static plain apps → no cron_main rows`.
4. **cron-utils 식 동일성** — 정적 리터럴(`"0 2 * * *"`)과 런타임 `Cron.asString()`이 다르게 정규화되면(`*/5`↔`0/5`, `?`, 공백) agent가 대상을 못 찾는다. → Task 9 JVM 시나리오 `REQ-534b: cronutils site matched by parse-equivalence when asString differs (unix */5, quartz ?, spring ranges)` — agent는 `asString()` 공백 정규화 일치 **또는** 같은 `CronDefinition`으로 cfg `expr`를 다시 파싱한 `Cron`과 `equivalent(..)`이면 일치로 본다.
5. **시계 이동 lead와 "ready too close"** — `fireAt = fire_real_ms`(premain + `clock.lead_ms`)에도 `readyAt + 5s > fireAt` 검사가 걸리므로 lead가 몇 초면 항상 `SUT ready too close to fire time`으로 실패한다. → Task 6 selftest `REQ-537a: agent.clock.lead_ms = max(fire_lead_s*1000, loop_sleep_ms+1000) (default 30000)`, Task 11 selftest `REQ-537a: clock fireAt = fire_real_ms and ready-too-close check applies with default lead`.

---

## 파일 구조

| 파일 | 책임 | Task |
|---|---|---|
| `skills/common_lib/forms.py` | F9 등록, `per_entry`, 술어 `is_resident`·`is_terminating_nonboot`, `scope_reasons(form=)` | 3 |
| `skills/common_lib/runtime_adapters/patterns.py`(신설), `boot.py`·`spring.py`·`registry.py` | `BOOT_RUN`·`NONBOOT_CTX_NEW` 단일화 | 3 |
| `skills/common_lib/runtime_adapters/lint.py` | `RUNTIME_TARGETS`·`FORMS_TARGETS`에 `detect_cron_main.py`·`patterns.py` | 3, 6 |
| `skills/common_lib/cron_eval.py`, `cron_parity_cases.txt`, `skills/generate-scheduled-tests/templates/CronEval.java` | unix·cron4j 방언, 분 경계 발화값 parity | 4 |
| `skills/common_lib/agent_plan.py`, `skills/common_lib/readiness.py`, `skills/common_lib/clock_parity_cases.txt`(신설) | cron_main 계획·v2 직렬화·키별 문자 집합·lead_eff·OFFSET·버전 목록 | 5, 8 |
| `skills/inspect-batch/detect_cron_main.py`(신설), `cli.py`, `render.py`, `detect_executor.py`(동거 연결) | F9 탐지·`--cron-main`·`--list` | 6, 7, 8 |
| `skills/prepare-test-env/cli.py` | `runtime.json` `cron_libs`, 탐지 결과 게이트·서비스 | 8, 13 |
| `skills/run-scheduled-job/agent/src/**`, `agent_build.py`, `selftest_support/{CronScenario,ClockScenario}.java`(신설), `selftest.py` | cron 액션·동시성·cfg v2·clock 치환 | 9, 10 |
| `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`, `selftest_support/NonBootProbe.java`, `selftest.py` | F9 상주 실행(placeholder·fireAt·clock 문구·가드) | 11 |
| `skills/common_lib/java_templates/{TestSchema,SchemaDb}.java`(이동), `skills/generate-batch-tests/templates/BatchLauncher.java`, `skills/run-batch-job/{cli,probe_forms,selftest}.py`, `skills/common_lib/run_resources.py` | 1회 실행형 실행·스키마·프로브 | 12 |
| `skills/common_lib/entry_point.py`, `skills/{plan-tests,dependency-map,derive-test-data,scan-test-assets}/cli.py` | 하류 소비자 | 14 |
| `skills/check-test-code/cli.py`, `skills/troubleshoot-failures/cli.py` | R-F4 clock·BB3·분류 | 15 |
| `commands/{create,run}.md`, 각 SKILL.md, `docs/batch-forms.md` | 라우팅·생성 패턴 | 16 |
| `tests/java-cron-main/**`(신설), `tests/validate-fixtures/rf4-clock-{valid,invalid}/**`(신설) | fixture | 1, 2 |
| `tests/run_tests.py`, `tests/forms_golden.py`, `tests/golden/forms-baseline/**`, `tests/expected_counts.py` | 하네스·골든·수치 | 0, 2, 18 |
| `tests/e2e/forms/run_e2e.py`, `tests/e2e/forms/README.md` | E2E-F9·F1·F11·F12 | 2, 17, 18 |
| `examples/forms/f9/{cron-utils,cron4j,hand-rolled,hand-rolled-config,one-shot}/` | 고정 산출물 | 17 |
| README KO/EN, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml`, 요구사항 매트릭스, spec §18 | 문서·수치 | 18 |

---

### Task 0: 기준선 기록 + 골든 확장 캡처 + cron-utils 9.2.0 확보

**REQ-IDs:** REQ-594, REQ-590~593(기준선), REQ-516(f)(버전 목록 근거)

**Files:**
- Modify: `tests/forms_golden.py`(`FIXTURES_4B` 추가 + 셋째 제외 분류, `FLAG_BY_KIND`에 `executor_task`·`resident_loop`(`cron_main`은 Task 6)), `tests/golden/forms-baseline/**`(4b fixture 기준선 추가)
- Create(gitignore): `.superpowers/sdd/2026-10-24-batch-forms-4c/baseline.md`

**Interfaces:**
- Produces: `forms_golden.FIXTURES_4B = ("spring-quartz-plain", "java-quartz", "springboot-executor", "java-executor", "forms-mixed")`, `FIXTURES = FIXTURES_BOOT + FIXTURES_4A + FIXTURES_4B`(11개). 이 기준선은 Task 3(술어 전환·§3.5)·Task 5(v2 직렬화)·Task 6(F9 탐지 추가)이 4b 산출을 바꾸지 않았음을 증명하는 데 쓴다. 4b fixture에는 4c 신규 필드가 생기지 않아야 하므로 `EXCLUDED_*`에 4c 필드를 넣지 않는다.
  - **셋째 제외 분류(F-I1·S-I1)**: 지금 `strip_entry`(`forms_golden.py:119`)·`excluded_present`(151행)는 `fixture in FIXTURES_4A`이면 4b 제외 집합, 아니면 Boot 제외 집합을 쓴다 — `FIXTURES_4B`를 그대로 넣으면 Boot 분기로 떨어져 4b 필드(`agent`·`readiness`·`injection.mode`)가 비교에서 빠진다. `EXCLUDED_TOP_4C_BASE = ()`·`EXCLUDED_NESTED_4C_BASE = ()`(빈 제외 — 4b fixture는 전 필드 비교)를 두고 두 함수와 `db_job` 분기(157~158행 `fixture not in FIXTURES_4A` 조건)를 `fixture in FIXTURES_4B`까지 3분기로 바꾼다. `excluded_present`는 4B fixture에서 히트를 세지 않는다(제외할 필드가 없음).
  - `FLAG_BY_KIND`(50행)에 `"executor_task": "--executor"`, `"resident_loop": "--resident"`(inspect `--resident` 플래그가 이미 있다 — `cli.py` 상호 배타 그룹)를 더해 4b fixture의 진입점별 분석도 골든에 들어가게 한다(없으면 `--list`만 비교되는 공허한 골든).
  - **비공허 게이트**: 캡처 직후 검사 `REQ-594a: 4B golden snapshots contain agent/readiness/injection.mode` — `java-executor`·`spring-quartz-plain` 스냅샷에 세 필드가 각각 하나 이상 있어야 한다(`forms_golden.py --compare inspect`가 함께 단언).

- [ ] **Step 1: 기준선 실측** — J17 접두로 `python3 tests/run_tests.py`, `python3 tests/run_selftests.py`를 돌려 스위트별 통과 수·SKIP·**소요(초)**를 `baseline.md` 표로 쓴다(F-I2 — `tests/run_selftests.py:95`는 스위트당 일률 120초 시한이다. Task 9가 이 실측으로 스위트별 시한을 정한다). lint 세 줄(`python3 -c "import sys; sys.path.insert(0,'skills'); from common_lib.runtime_adapters import lint; print(lint.missing_targets('.')); print(lint.scan_runtime('.')); print(lint.scan_forms('.'))"`)도 기록.
- [ ] **Step 2: cron-utils 9.2.0 확보(R-2)** — `mvn -q dependency:get -Dartifact=com.cronutils:cron-utils:9.2.0`(J17 접두). 결과(성공/실패 + `ls ~/.m2/repository/com/cronutils/cron-utils/`)를 `baseline.md`와 보고서에 적는다. 실패면 Task 5가 `CRON_LIB_VERSIONS["cron-utils"] = ("9.2.1",)`로 시작한다.
- [ ] **Step 3: 골든 확장** — `tests/forms_golden.py`에 `FIXTURES_4B`를 더하고 `python3 tests/forms_golden.py --capture --fixture <name>`을 다섯 fixture에 대해 실행(HEAD `ca76257` 상태 — 4c 변경 전)해 `tests/golden/forms-baseline/`에 커밋한다. `--compare inspect`·`--compare env`가 11 fixture에서 diff 0인지, 위 비공허 게이트가 통과하는지 확인 **(green before and after)**.
- [ ] **Step 4: green** — `python3 tests/run_tests.py`(134/134, `inspect-batch(forms-golden)`·`prepare-test-env(forms-golden)` 포함), 소요 증가를 보고서에 적는다(60초 초과 증가면 보고).
- [ ] **Step 5: Commit** — `test(forms-4c): extend forms golden to 4b fixtures before 4c changes`

---

### Task 1: fixture `tests/java-cron-main/`(하위 앱 7개)

**REQ-IDs:** REQ-516, 534, 537, 502(c), 536(d), 540(a 역전파), 542

**Files:**
- Create: `tests/java-cron-main/{cron-utils,cron4j,hand-rolled,hand-rolled-config,one-shot,cron-expression,cron-unsupported}/**`, `tests/java-cron-main/README.md`(앱별 기대 판정 표 — spec §12.1)

**Interfaces:**
- Produces(fixture 계약 — Task 2·6·17이 의존). 각 앱은 Maven 단일 모듈, Java 17, `pom.xml` 플러그인 블록은 4b `tests/java-executor/pom.xml`(compiler 3.13.0 `release 17` + `-g` 기본, jar 3.3.0 `Main-Class`, surefire 3.2.5)을 따른다. 공통 의존: mysql-connector-j 8.0.33, slf4j-simple 1.7.36(cron 라이브러리 로그용). 각 앱 `src/main/resources/schema.sql`에 효과 테이블 DDL(모두 `(id BIGINT AUTO_INCREMENT PRIMARY KEY, …, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)`). 효과 시각 컬럼은 단언하지 않는다(§7.2).
  - **`cron-utils`**(패키지 `com.example.cu`, 의존 cron-utils 9.2.1, `main` = `com.example.cu.ReportMain`): `app.properties`(classpath, `Properties.load`)에 `db.url`·`db.user`·`db.password`·`report.cron=0 4 * * *`. 정의 `CronDefinitionBuilder.instanceDefinitionFor(CronType.UNIX)`, 파서 `new CronParser(def)`.
    - `main`: DB 접속 준비 → `startDaemon("report", () -> reportLoop(parser, props.getProperty("report.cron")))`(데몬 스레드) → `startDaemon("audit", () -> auditLoop(parser))`(데몬) → `System.out.println("cron-utils app started")` → **`settleLoop(parser)`를 main 스레드에서 직접 호출**(예외가 `main(String[]) throws Exception`으로 전파 → JVM 종료 코드 1, R-7).
    - `reportLoop`: `ExecutionTime et = ExecutionTime.forCron(parser.parse(expr)); while (true) { Duration d = et.timeToNextExecution(ZonedDateTime.now()).orElseThrow(); Thread.sleep(d.toMillis()); try { report(); } catch (Exception e) { insert report_error } }` — `report()`: `report_attempt` INSERT, `report_marker` 행이 있으면 `throw new IllegalStateException("report failed")`, 아니면 `report_log` INSERT. (externalized·caught)
    - `settleLoop`: 리터럴 `"0 2 * * *"`, 같은 루프 모양이되 try 없음 — `settle()`: `settle_attempt` INSERT, `settle_marker` 행이 있으면 throw, 아니면 `settle_result` INSERT. (hardcoded·propagates)
    - `auditLoop`: 리터럴 `"* * * * *"`(매분), try/catch, `audit_log` INSERT. (동거 → `cronutils_suppress`)
    - 대기 직전 `timeToNextExecution(` 호출을 **한 줄에** 쓴다(그 줄이 `job.site.line`). 각 루프는 같은 클래스의 `static` 메서드다(spec §4.1 "main이 직접 부르는 같은 클래스 메서드").
  - **`cron4j`**(패키지 `com.example.c4j`, 의존 cron4j 2.2.5, `main` = `com.example.c4j.Cron4jMain`): DB 키 `System.getProperty("db.url", "jdbc:mysql://localhost:3306/app")`·`db.user`·`db.password`(jvm_sysprop). `Scheduler s = new Scheduler();` → `s.schedule("0 3 * * *", new ArchiveTask(ds));`(`ArchiveTask extends it.sauronsoftware.cron4j.Task`, `execute(TaskExecutionContext)`: `archive_attempt` INSERT, `archive_marker` 있으면 throw, 아니면 `archive_log` INSERT) → `s.schedule(Optional.ofNullable(System.getenv("PURGE_CRON")).orElse("0 4 * * *"), new PurgeJob(ds));`(Runnable, `purge_log` INSERT) → `s.schedule("* * * * *", () -> insert c4j_audit_log);`(동거 매분 — 람다 Runnable이지만 **등록 호출은 main 본문에 있다**) → `s.start();` → `System.out.println("cron4j app started");` → `Thread.currentThread().join();`. 각 `schedule(` 호출은 한 줄.
  - **`hand-rolled`**(패키지 `com.example.hr`, 라이브러리 없음, `main` = `com.example.hr.HrMain`): DB 키 jvm_sysprop(`db.url` 등). 기동 직후 `hr_heartbeat(started_at)`에 **앱 시계** `Timestamp.valueOf(LocalDateTime.now())`를 INSERT(§7.4 원복 관측용) → `System.out.println("hand-rolled app started")` → `private static final LocalTime TARGET = LocalTime.of(2, 0);` 루프 `while (true) { LocalTime now = LocalTime.now(); if (now.truncatedTo(ChronoUnit.MINUTES).equals(TARGET) && !LocalDate.now().equals(lastRun)) { lastRun = LocalDate.now(); close(); } Thread.sleep(1000); }` — `close()`: `hr_attempt` INSERT, `hr_marker` 있으면 throw(전파 → exit 1), 아니면 `hr_close` INSERT. 다른 스레드 없음. (clock.hardcoded, `compare=equals`, `granularity=minute`, `loop_sleep_ms=1000`, propagates)
  - **`hand-rolled-config`**(패키지 `com.example.hrc`, `main` = `com.example.hrc.HrcMain`): `app.properties`(classpath)에 DB 키와 `close.time=23:30`. 루프 `String t = LocalTime.now().format(DateTimeFormatter.ofPattern("HH:mm")); if (t.equals(closeTime) && …) { try { close(); } catch (Exception e) { insert hrc_error } }`, `sleep(1000)`. `close()`: `hrc_close` INSERT(표식 `hrc_marker` 있으면 throw → 잡힘). (clock.externalized, caught → 실패 케이스 없음 + notes)
  - **`one-shot`**(패키지 `com.example.os`, `main` = `com.example.os.ExportMain`): `app.properties`에 DB 키와 `partner.base-url=http://partner.example:8080`. `export_input`을 읽어 트랜잭션 안에서 `export_result` INSERT → `HttpURLConnection` `POST <base-url>/export` 1회 → commit → `System.exit(0)`. `export_marker` 행이 있으면 rollback 후 `System.exit(2)`. 루프·스케줄러·스레드 없음.
  - **`cron-expression`**(패키지 `com.example.ce`, `pom.xml`에 `<properties><spring.version>6.1.14</spring.version></properties>` + `spring-context ${spring.version}` — `Spring6Adapter._spring6_dep`(`spring.py:62`)이 인식하는 형태, `main` = `com.example.ce.CeMain`): `CronExpression cron = CronExpression.parse("0 0 2 * * *"); while (true) { LocalDateTime next = cron.next(LocalDateTime.now()); Thread.sleep(Duration.between(LocalDateTime.now(), next).toMillis()); purge(); }`(`purge_log` INSERT). 컨텍스트를 만들지 않는다.
  - **`cron-unsupported`**(패키지 `com.example.cx`, 의존 cron4j 2.2.5, `main` 둘): `com.example.cx.FileCronMain` — `new Scheduler()` → `s.scheduleFile(new File("crontab"))` → `start()`; `com.example.cx.VendorClockMain` — `LocalTime now = com.vendor.timeutil.WallClock.now();`를 `LocalTime.of(2, 0)`와 equals 비교하는 루프(`close()` → `cx_close` INSERT). `com.vendor.timeutil.WallClock`(같은 소스 트리, 앱 범위 밖 패키지 — R-9)이 `LocalTime.now()`를 부른다.
- 기대 판정(Task 2 하네스·E2E-F1이 단언 — spec §12.1, `exit_code`는 Global Constraints 표기 규칙): `cron-utils` 3엔트리 `#report@0`(cronutils.externalized, injection agent — 동거 suppress 때문), `#settle@1`(cronutils.hardcoded, agent), `#audit@2`(대상으로도 행이 나온다: cronutils.hardcoded, 같은 앱 동거 settle·report 기록). `cron4j` 3엔트리 `#execute@0`(cron4j.hardcoded), `#run@1`(cron4j.externalized, `PURGE_CRON` via env), `#run@2`(cron4j.hardcoded). `hand-rolled` `#close@0`(clock.hardcoded). `hand-rolled-config` `#close@0`(clock.externalized, `close.time` via overlay_file). `one-shot` `#export@0`(lifecycle terminating, oneshot, isolation `db_per_test`). `cron-expression` 1행(runtime spring, form unknown, `form_unknown: spring CronExpression self-scheduling loop`). `cron-unsupported` 2행(`trigger_unavailable:` — `cron4j scheduleFile`·`clock read outside app scope (com.vendor.timeutil.WallClock)`).

- [ ] **Step 1**: 일곱 앱을 위 계약대로 작성(`schema.sql` 포함). README 표에 앱 → 엔트리 이름 → 기대 trigger.kind·injection.mode·readiness.kind·lifecycle.
- [ ] **Step 2**: 앱마다 J17 접두로 `mvn -q -B -DskipTests package`(앱 디렉터리를 `-f tests/java-cron-main/<app>/pom.xml`로 지정)가 성공하는지 확인. `cron-unsupported`·`cron-expression`도 빌드돼야 한다.
- [ ] **Step 3**: 로컬 스모크(Docker 없음, 선택): `cron-utils`를 H2 없이 돌릴 수 없으므로 생략 가능 — 대신 `javap -l`로 `timeToNextExecution` 줄이 소스 줄과 같은지 확인해 보고서에 적는다(Review Focus 4 대비).
- [ ] **Step 4: Commit** — `test(forms-4c): java-cron-main fixture (7 apps)`

---

### Task 2: E2E 외부 루프(E2E-F9 신규 + F1·F11·F12 확장) + 하네스 red 케이스

**REQ-IDs:** REQ-502c, 505, 516, 534, 536d, 537, 540, 542, 552b, 570, 571, 594, 595, 596

**Files:**
- Modify: `tests/e2e/forms/run_e2e.py`, `tests/e2e/forms/README.md`, `tests/run_tests.py`(`FIXTURES["java-cron-main"]`, `JCM_PRE_CASES`, `_rf_ctc` 일반화), `tests/expected_counts.py`(`README_FIXTURE_EXCLUDES = ("inspect-stack", "validate-fixtures")`, `FIXTURE_KEY_EXCLUDES = ("golden",)` — 값만 추가, 수치는 Task 18)
- Create: `tests/validate-fixtures/rf4-clock-valid/**`, `tests/validate-fixtures/rf4-clock-invalid/**`(각 `batch-map.json` + `HrMainCloseScheduledBlackBoxTest.java`; invalid는 테스트 소스에 `"--bbtg.clock.target=02:00"` 또는 `System.setProperty("bbtg.clock.scope", …)` 리터럴)

**Interfaces:**
- Consumes: Task 1 fixture, `examples/forms/f9/*`(Task 17 — 없으면 해당 단언 red).
- Produces(E2E): 상수 `JCM = REPO/"tests"/"java-cron-main"`, `EX_F9 = REPO/"examples"/"forms"/"f9"`, `F9_APPS = ("cron-utils", "cron4j", "hand-rolled", "hand-rolled-config", "one-shot")`, `KIND_SRC["f9-<app>"] = (JCM/<app>, EX_F9/<app>)`(`PROJECT`은 기존 규칙 `bbtg-e2e-f9-<app>-<RUN_ID>`), `BASE_PKG`(`com.example.cu`·`c4j`·`hr`·`hrc`·`os`). **E2E-F9 앱별 분할(F-I3 Ruling)**: 단계 키 `f9-cu`·`f9-c4j`·`f9-hr`·`f9-hrc`·`f9-os`(실행 앱 — 각자 작업공간·compose 프로젝트)와 `f9-static`(`cron-expression`·`cron-unsupported` — `--list`만, 작업공간 없음). `STEPS`에 여섯 함수(`case_f9_cu` …), `ORDER = ["f1","f2","f3","f5","f6","f7","f8","f9-cu","f9-c4j","f9-hr","f9-hrc","f9-os","f9-static","f10","f11","f12"]`, `CASE_IDS["E2E-F9"] = ["f9-cu","f9-c4j","f9-hr","f9-hrc","f9-os","f9-static"]`(전체), 앱별 id `E2E-F9-CU`·`E2E-F9-C4J`·`E2E-F9-HR`·`E2E-F9-HRC`·`E2E-F9-OS`·`E2E-F9-STATIC`(부분 실행용). 모든 F9 inspect 호출은 `--fire-lead <selector>=10`(분 단위 창 = 10 + 90 = 100초, 시계 lead 기준값 10초)으로 줄인다. JUnit 병렬은 4b 규칙대로 끈다.
  **작업공간 기구(F-I8)**: `EXTRA_WORKSPACES = {"f9-cu": (JCM/"cron-utils", EX_F9/"cron-utils"), "f9-c4j": …, "f9-hr": …, "f9-hrc": …, "f9-os": …}`를 `KIND_SRC`와 따로 두고, `prepare_workspace`·`PROJECT`·`BASE_PKG`가 `{**KIND_SRC, **EXTRA_WORKSPACES}`를 본다. `NEEDS_WS = {k: k for k in list(KIND_SRC) + list(EXTRA_WORKSPACES)}` — 작업공간이 없는 `f9-static`은 들어가지 않는다(f9-* 중 작업공간 없는 키는 명시적으로 제외). `teardown_all`은 `EXTRA_WORKSPACES` 작업공간도 정리한다. 앱마다 `REQ-571a: examples/forms/f9/<app> present` 존재 검사를 로그로 남긴다(없으면 그 앱 케이스 red).
  **독립 실행 컨테이너(S-I7)**: `case_f9_*`의 독립 관측은 모두 `docker run --rm --label bbtg.run=<RUN_ID> --name bbtg-e2e-f9-<app>-<RUN_ID>-<n> …`으로 띄우고, agent cfg는 `docker/bbtg-agent-cfg/T<RUN_ID>obs<n>.properties`, `finally`에서 컨테이너 id로 정지·삭제하고 cfg를 지운다. `--self-check`는 `case_f9_*`·그 헬퍼 소스에서 `docker run` 인자를 만드는 호출에 `--label bbtg.run=`이 없으면 FAIL(정적 검사).
  **예상 소요(참고 — Task 17·18이 실측으로 대체)**:

  | 케이스 | 주요 대기 | 예상 |
  |---|---|---|
  | f9-cu | 빌드·agent 30 + report 분 경계 ≤ 100 + settle·실패·대조군 3 × (10 + 15) + 독립 관측 65 | ≈ 300초 |
  | f9-c4j | 빌드 30 + purge 분 경계 ≤ 100 + archive·실패·대조군 + 독립 관측 65 | ≈ 280초 |
  | f9-hr | 빌드 30 + clockShift 10 + α + 실패·대조군 2 × (10 + α) + 원복 관측 20 + 진단(시한 대기 ≈ 40) | ≈ 160초 |
  | f9-hrc | 빌드 30 + clockProperty 분 경계 ≤ 100 | ≈ 140초 |
  | f9-os | 빌드 30 + 프로브 40 + 1회 실행 2 × 10 | ≈ 100초 |
  | f9-static | `--list` 2회 | ≈ 10초 |
  | 합계 | | ≈ 990초(4b `--all` 638초 + 990 ≈ 1630초 ≤ 1800 — 여유가 작아 Task 18이 판정) |

  `CASE_BUDGET`은 위 예상의 1.5배(10초 올림)로 시작하고 Task 18이 실측 × 1.5로 갱신한다. `F4C_EXPECT = {app: {name: {"runtime","form","kind","scheduler","lifecycle","trigger.kind","injection.mode","readiness.kind"}}}`(Task 1 기대 판정), 사유 행 기대 `F4C_REASONS = {"cron-expression": [("*", "form_unknown: spring CronExpression self-scheduling loop")], "cron-unsupported": [(<FileCronMain 이름>, "trigger_unavailable:"), (<VendorClockMain 이름>, "trigger_unavailable: clock read outside app scope (com.vendor.timeutil.WallClock)")]}`.
- Produces(하네스 red 케이스 26건 — id와 check 요지, 소유 task는 아래 표):
  - `inspect-batch(jcm-cu-list)`: 3행, runtime plain·form F9·kind cron_main·scheduler cron-utils·lifecycle resident, `kinds.cron_main == 3`, `LIST_BASE_KINDS` 키 4개는 0으로 그대로.
  - `inspect-batch(jcm-cu-report)`: `cron = {dialect: "unix", expr: "0 4 * * *", source.kind: "classpath_file", key: "report.cron"}`, `trigger.kind == "cronutils.externalized"`, `trigger.overrides`에 `--report.cron=${FIRE_CRON_UNIX}`, override `report.cron` via `overlay_file`, `injection.mode == "agent"`(동거 suppress), `agent.sites`의 suppress 2개(settle·audit, `role: cohabitant`, `expr` 포함), `job.exception_handling == "caught"`, `observe.window_s == 120`(30 + 90), `readiness.kind == "log_literal"`.
  - `inspect-batch(jcm-cu-settle)`(저장): `trigger.kind == "cronutils.hardcoded"`, `agent.sites`에 `action: cronutils_fire`·`role: target`·`line == <settleLoop 의 timeToNextExecution 줄>`(소스에서 계산), `expr == "0 2 * * *"`, `job.exception_handling == "propagates"`, `readiness.kind == "agent_marker"`, `file_stem == "report-main-settle"`, `pascal_name == "ReportMainSettle"`.
  - `inspect-batch(jcm-c4j-list)`·`(jcm-c4j-archive)`(저장)·`(jcm-c4j-purge)`: archive `cron4j.hardcoded` + `cron4j_fire` 대상 사이트 + 동거 `#run@1`·`#run@2` 둘 다 `cron4j_suppress`(spec §10 — 같은 앱 cron 라이브러리 동거는 출처와 무관하게 agent 무력화, `neutralized_by: "agent"`), purge `cron4j.externalized`·override `PURGE_CRON` via `env`·`--`가 아닌 env 값 `${FIRE_CRON_UNIX}`, `job.exception_handling == "caught"`, `file_stem` 셋이 모두 다름(`cron4j-main-execute`, `cron4j-main-run-1`, `cron4j-main-run-2`).
  - `inspect-batch(jcm-hr-list)`·`(jcm-hr-close)`(저장): `scheduler == "hand_rolled"`, `clock = {target: "02:00", granularity: "minute", compare: "equals", zone: "UTC", scope: ["com.example.hr"], loop_sleep_ms: 1000, source.kind: "literal"}`, `trigger.kind == "clock.hardcoded"`, `agent.clock = {scope: ["com.example.hr"], target: "02:00", zone: "UTC", lead_ms: 30000}`, `agent.sites == []`, `readiness.kind ∈ {"db_write","log_literal"}`이고 `!= "agent_marker"`.
  - `inspect-batch(jcm-hrc-close)`: `clock.externalized`, override `close.time` via `overlay_file`, 값 `${FIRE_TIME}`, `injection.mode == "none"`, `observe.window_s == 120`.
  - `inspect-batch(jcm-os-list)`·`(jcm-os-export)`(저장): `lifecycle == "terminating"`, `trigger.kind == "oneshot"`, `exit_code.mapping == {"0": "success", "2": "System.exit(2)", "1": "uncaught exception"}`(Global Constraints 표기 규칙), `exit_code` 안에 `generator` 키 없음, `isolation.mode == "db_per_test"`, overrides `db.url`·`db.user`·`db.password`·`partner.base-url` via `overlay_file`, `probe == {"required": true, "verified": null}`(F2 규칙 `detect_plain_batch.py:221` — 프로브 전에는 사유 없음, 프로브 미검증이면 기존 `override_unverified: forms-probe did not confirm overrides …`).
  - `inspect-batch(jcm-ce-list)`: 1행 runtime spring·form unknown·사유 `form_unknown: spring CronExpression self-scheduling loop`, rc 0.
  - `inspect-batch(jcm-cx-list)`: 2행, 각자 `generation: unsupported` + 위 사유.
  - `prepare-test-env(jcm-cu)`·`(jcm-hr)`·`(jcm-hrc)`: compose `scheduled` 서비스(`bbtg-sandbox`만), `batch` 없음, `runtime.services == ["scheduled"]`. `prepare-test-env(jcm-os)`: `batch` 서비스, `runtime.services == ["batch"]`.
  - `plan-tests(jcm-cu-settle)`: `cronAgent_settle`·`failureStops_settle`·`failureControl_settle`, `failureStops_settle.expected.override_args`에 `--bbtg.agent.period-ms=2000`. `plan-tests(jcm-c4j-archive)`: `cronAgent_execute`·`failureContinues_execute`·`failureControl_execute`. `plan-tests(jcm-hr-close)`: `clockShift_close`·`failureStops_close`·`failureControl_close`, `expected.clock = {target: "02:00", scope: ["com.example.hr"], lead_eff: 30000}`. `plan-tests(jcm-os-export)`(`--entry-kind batch`): `oneShot_export`·`oneShotFailure_export`, `expected.exit_code`·`isolation == "db_per_test"`. `plan-tests(jcm-os-mode-mismatch)`: `--entry-kind scheduled`로 one-shot batch-map → exit 2 + stderr `cron_main lifecycle terminating not plannable with --entry-kind scheduled`(`expect_exit_nonzero`).
  - `dependency-map(jcm-os-export)`: `--entry-kind batch` 출력에 `export_input`·`export_result`. `derive-test-data(jcm-cu-settle)`: `--entry "cron com.example.cu.ReportMain#settle@1"` → 테이블 `settle_attempt`·`settle_marker`·`settle_result`.
  - `check-test-code(rf4-clock-valid)`·`(rf4-clock-invalid)`: `_rf_ctc(case, rule, valid, java_file="PollServiceStartScheduledBlackBoxTest.java", internal_pkg="com.example.exec")`로 일반화(기존 4 케이스 호출은 기본값 그대로). 새 호출은 명시적으로 `_rf_ctc("rf4-clock-valid", "R-F4", True, java_file="HrMainCloseScheduledBlackBoxTest.java", internal_pkg="com.example.hr")`, `_rf_ctc("rf4-clock-invalid", "R-F4", False, java_file="HrMainCloseScheduledBlackBoxTest.java", internal_pkg="com.example.hr")` — invalid는 `_chk_rf_invalid("R-F4")`로 `[R-F4]`만 있고 `[SB*]`·다른 `[R-F*]`가 없음을 단언(S-I9).

- [ ] **Step 1: E2E 케이스 작성** — 라벨은 spec §12.2 문구 + REQ-ID. `case_f9_<app>` 순서(앱별 케이스, 직렬): 작업공간 준비 → `compose up -d --wait db wiremock` → `mvn package` → `prepare-test-env --path . --resolve-classpath` → `run-scheduled-job --build-agent`(상주 앱) → (`one-shot`) `run-batch-job --probe-forms` → `inspect-batch --list` + 엔트리별 `--cron-main … --fire-lead <selector>=10` → 고정 예제 `src/test/**` 복사 → `run_scheduled_job`/`run_batch_job` → surefire 대조 → 독립 관측 → 진단 → 소스 무수정 → 누수. 단언 라벨:
  - `REQ-534a·b: <app> externalized/hardcoded tests green`(cron-utils `ReportMainReportScheduledBlackBoxTest`·`ReportMainSettleScheduledBlackBoxTest`, cron4j 셋 중 지원 둘 이상).
  - `REQ-534b·533c: hardcoded job with original period > W_R fires exactly once in window (independent)` — 테스트 밖에서 `ReportMain`을 agent cfg(`cronutils_fire`, `period_ms` 없음, 동거 suppress)로 직접 띄워 첫 `settle_result` 뒤 30초 동안 증가 0(총 1), cron4j `archive_log`도 같은 방식.
  - `REQ-542a: cohabitant effects 0 (audit_log, c4j_audit_log stay 0 for 65s)` — 같은 독립 실행에서 65초 관측(매분 동거가 한 번은 도래하는 길이).
  - `REQ-534c·537a: hand_rolled config/literal green`(`HrcMainCloseScheduledBlackBoxTest`·`HrMainCloseScheduledBlackBoxTest`).
  - `REQ-537b: clock restored — heartbeat started_at within ±5min of real time (no agent)` — 시계 이동 테스트 직후 같은 이미지로 `HrMain`을 agent 없이 띄워 `hr_heartbeat.started_at`과 호스트 UTC 비교.
  - `REQ-534d·540a: one_shot green + exit code; no BATCH_ tables; base schema unchanged` — 테스트 스키마 이름은 run record에서 읽고 `SHOW TABLES LIKE 'BATCH\_%'` 0, 기본 스키마 `export_result` 행 수 전후 동일.
  - `REQ-536d: failure/control scenarios green (cron4j continues, cron-utils propagates stops + exit≠0, hand_rolled propagates exit≠0, one_shot exit 2 + rollback)`.
  - `REQ-536d: hand_rolled caught → no failure case, plan notes 'failure continuation not observable for hand_rolled caught loop'`.
  - `REQ-502c: cron-expression → runtime spring, form unknown`, `REQ-534e: cron-unsupported → 2 trigger_unavailable rows`.
  - `REQ-537c: ClockNotEffectiveDiagnosticTest → 'clock shift not effective: no app-scope time read (scope=com.example.nothing)'` — E2E가 `hr` batch-map 사본(`file_stem` `hr-main-close-diag`, `agent.clock.scope = ["com.example.nothing"]`)을 batch-map 디렉터리에 쓰고 진단 태그로 실행.
  - `REQ-535a: SUT sources unchanged`, `REQ-595a: no RUN_ID container, probe label, compose project, agent cfg, overlay or test schema left`.
  - **E2E-F1 확장**: `java-cron-main <app> rows (runtime/form/kind/scheduler/lifecycle/trigger.kind/injection.mode/readiness.kind)` 7앱 + `distinct file_stem per app`.
  - **E2E-F11 확장**: `F11_4C = {"f9-<app>": (EX_F9/<app>, JCM/<app>, <기대 표 키>)}` 다섯 앱(spec은 cron-utils·one-shot 둘을 요구 — 실행 예제가 다섯이므로 다섯 모두 검사), 라벨 `examples/forms/f9/<app> pass check-test-code + match plan`·`support classes = current templates (package line only differs)`. `SUPPORT_TEMPLATE_DIRS`(`run_e2e.py:1440`)에 `SKILLS/"common_lib"/"java_templates"`를 더한다(Task 12 전에는 없는 디렉터리 — glob 결과가 비어 무해).
  - **E2E-F12 확장**: `README KO/EN rows F3/F5/F7/F8/F9 = supported`(기존 라벨의 코드 목록에 F9 추가), 신규 `README KO/EN fixture table = run_tests FIXTURES (REQ-570b)` — `_table_rows`로 KO "### Fixture 프로젝트"·EN 대응 표의 첫 칸 집합 − `README_FIXTURE_EXCLUDES` == `FIXTURES` 키 − `FIXTURE_KEY_EXCLUDES`(KO·EN 각각), 오래된 수치 금지 목록에 `'"1.7.0"'`·`"134/134"`·`"134케이스"` 추가.
- [ ] **Step 2: 하네스 케이스** — 위 26건을 `JCM_PRE_CASES`로 추가(`FIXTURES["java-cron-main"] = {"framework": "plain java (F9 main cron, 7 apps)", "orm": "jdbc", "skills": [], "pre_cases": JCM_PRE_CASES, "extra_cases": [], …}`, `p / "<app>"` 경로). 줄 번호는 `_line_of(path, token, nth)` 헬퍼로 소스에서 계산(하드코딩 금지). `rf4-clock-*` 사본 작성.
- [ ] **Step 3: self-check** — `python3 tests/e2e/forms/run_e2e.py --self-check` 통과(정적: 케이스 표·라벨 REQ-ID 형식·기대 표 키).
- [ ] **Step 4: red 확인** — `python3 tests/run_tests.py --fixture java-cron-main` → 26건 FAIL(정상), 그 밖 134 PASS. `J17 python3 tests/e2e/forms/run_e2e.py --case E2E-F1` → 4c 행 FAIL(정상). Docker 케이스(E2E-F9)는 이 task에서 돌리지 않는다.
- [ ] **Step 5: Commit** — `test(forms-4c): E2E-F9 outer loop, F1/F11/F12 extensions and java-cron-main harness (red)`

**red 소유 표(이 표의 케이스는 소유 task가 끝나기 전까지 red 허용):**

| 케이스 | 소유 |
|---|---|
| `inspect-batch(jcm-cu-*)`·`(jcm-c4j-*)`·`(jcm-hr-*)`·`(jcm-hrc-close)`·`(jcm-os-*)`·`(jcm-cx-list)` | Task 6 |
| `inspect-batch(jcm-ce-list)` | Task 7 |
| `prepare-test-env(jcm-*)` | Task 13 |
| `plan-tests(jcm-*)`·`dependency-map(jcm-os-export)`·`derive-test-data(jcm-cu-settle)` | Task 14 |
| `check-test-code(rf4-clock-*)` | Task 15 |
| E2E-F1 4c 행 | Task 7 |
| E2E-F9-CU·C4J·HR·HRC·OS·STATIC 전부, E2E-F11 f9 | Task 17 |
| E2E-F12 F9 행·fixture 표·수치 | Task 18 |

---

### Task 3: 형태 레지스트리 F9·`per_entry`·술어 + 사용처 전환 + 동점 패턴 정리(§3.5)

**REQ-IDs:** REQ-505a, REQ-580b, REQ-581, REQ-594, REQ-503(scope 문구)

**Files:**
- Modify: `skills/common_lib/forms.py`, `skills/common_lib/runtime_adapters/{boot,spring,registry}.py`, `skills/common_lib/runtime_adapters/lint.py`(`patterns.py` 대상 추가), `skills/run-batch-job/cli.py`(`terminating_nonboot`·`resident_nonboot` 41~49행), `skills/run-batch-job/probe_forms.py`(547행), `skills/run-batch-job/cli.py` `unsupported_test_errors`(80행 — `pred=` 인자), `skills/run-scheduled-job/cli.py`(`resident_nonboot_maps` 209행·`unsupported_test_errors` 호출 264행), `skills/inspect-batch/detect_resident.py`(`apply_blocking` 528행), `skills/prepare-test-env/cli.py`(`nonboot_resident` 1156행 — 이 task는 술어 의미만, 탐지 결과 게이트는 Task 13), `skills/common_lib/selftest.py`(1802~1812행 `REQ-580b` 기대 갱신)
- Create: `skills/common_lib/runtime_adapters/patterns.py`
- Test: `skills/common_lib/selftest.py`, `skills/run-batch-job/selftest.py`, `skills/run-scheduled-job/selftest.py`

**Interfaces:**
- Produces:
  - `forms._F9_SIGNALS = {"cronutils_execution_time": "com.cronutils.model.time.ExecutionTime", "cron4j_scheduler": "it.sauronsoftware.cron4j.Scheduler"}`, `FORMS["F9"] = Form("cron_main", "per_entry", "scheduled", ("plain",), _F9_SIGNALS)`. 별도 상수(신호 아님) `forms.F9_UNKNOWN_TOKENS = {"spring_cron_expression": "org.springframework.scheduling.support.CronExpression"}`(Task 7 인식기가 읽는다).
  - `forms.PER_ENTRY = "per_entry"`. `annotate`: form의 lifecycle이 `per_entry`이면 `entry.get("lifecycle") in ("resident","terminating")`일 때 그대로 두고, 아니면 `add_reason(entry, "form_unknown: cron_main entry without lifecycle")` 뒤 `entry["lifecycle"] = "unknown"`.
  - `signal_patterns(runtime, lifecycle)`: `f.lifecycle == PER_ENTRY`면 lifecycle 필터를 통과.
  - `forms.is_resident(entry) -> bool` = `_lifecycle(entry) == "resident"`, `forms.is_terminating_nonboot(entry) -> bool` = `_lifecycle(entry) == "terminating" and entry.get("runtime") != "boot"` + `is_nonboot` 조건(runtime ∈ spring·plain — 기존 `is_nonboot(m)` 의미 유지). `_lifecycle(entry)` = `entry["lifecycle"]`이 있으면 그것, 없으면 `form_of(entry, entry.get("runtime"))`(runtime 없으면 kind로 레지스트리를 찾아 그 kind의 form들이 모두 같은 non-per_entry lifecycle일 때 그 값)의 레지스트리 lifecycle, `per_entry`면 `None`(Review Focus 2).
  - `RESIDENT_KINDS`·`TERMINATING_NONBOOT_KINDS` 값 불변(4종·`("batch_job",)`), `ALL_KINDS`·`kinds_of("scheduled")`에 `cron_main` 포함.
  - `forms.scope_reasons(build, dialect, form="F2")`: F2 문구는 지금과 같은 바이트, 그 밖 form은 `"build_unsupported: %s build (%s supports Maven only)" % (build, form)`·`"dialect_unsupported: %s (%s supports MySQL/MariaDB only)" % (dialect, form)`.
  - `runtime_adapters/patterns.py`: `BOOT_RUN`(= 지금 `boot.py:9` `_RUN` 그대로), `NONBOOT_CTX_NEW = re.compile(r"\bnew\s+(AnnotationConfigApplicationContext|ClassPathXmlApplicationContext|GenericXmlApplicationContext|GenericApplicationContext)\s*\(")`(캡처 그룹 1 유지 — `spring.py:71·116`이 `group(1)`을 쓴다). `boot._RUN`·`spring._CTX_NEW`·`registry._BOOT_RUN`·`registry._NONBOOT_CTX`는 이 객체의 별칭(import). `spring.resident_main`의 style 판정: `GenericApplicationContext`는 `"annotation_context"`.
  - `run-batch-job/cli.py`: `terminating_nonboot(m) = forms.is_terminating_nonboot(m)`, `resident_nonboot(m) = forms.is_resident(m) and forms.is_nonboot(m)`, `unsupported_test_errors(project_dir, test_classes, kinds=None, suffix=…, map_filter=None, pred=None)` — `pred`가 있으면 kind 검사 대신 `pred(m)`(기존 `kinds=` 호출은 그대로 동작). run-scheduled-job 호출은 `pred=lambda m: forms.is_resident(m) and forms.is_nonboot(m)`. `probe_forms.py:547` → `forms.is_terminating_nonboot(m)`. `detect_resident.apply_blocking` → `row.get("kind") in ("batch_job","runner") or forms.is_resident(row)`.
  - `grep -rn "RESIDENT_KINDS\|TERMINATING_NONBOOT_KINDS\|kinds_of(" skills`로 전수 재확인 — 남는 사용처(`forms.annotate` 내부, `run-batch-job/selftest.py:1332`, `plan-tests/cli.py:1814` `SCHEDULED_KINDS`, `inspect-batch/cli.py:268·275·322`의 `LIST_BASE_KINDS`·`ALL_KINDS`)마다 "kind만으로 충분한 이유" 주석(예: plan-tests 게이트는 Task 14의 lifecycle·모드 검사가 뒤에서 거른다).

- [ ] **Step 1: 실패 테스트** — `common_lib/selftest.py` 끝(요약 출력 앞):
  - `REQ-505a: F9 registered Form(cron_main, per_entry, scheduled, (plain,))` — `(FORMS["F9"].kind, .lifecycle, .family, .runtimes)`.
  - `REQ-505a: annotate per_entry keeps entry lifecycle` — `{"kind":"cron_main","lifecycle":"resident"}`·`"terminating"` 두 경우 lifecycle·generation 불변.
  - `REQ-505a: annotate per_entry without lifecycle → form_unknown: cron_main entry without lifecycle` — 사유·`generation == "unsupported"`.
  - `REQ-505a: signal_patterns(plain, resident) and (plain, terminating) both include F9 tokens`.
  - `REQ-580b: is_resident/is_terminating_nonboot equal old kind-constant judgments for every existing form × runtime` — FORMS(F9 제외) 각 (kind, runtime)에 대해 annotate된 엔트리로 `old = kind in RESIDENT_KINDS` / `kind in TERMINATING_NONBOOT_KINDS and is_nonboot`와 비교.
  - `REQ-580b: is_resident/is_terminating_nonboot fall back to registry lifecycle when entry has no lifecycle (pre-annotate rows)` — lifecycle 없는 `{"kind":"resident_loop"}` → True, `{"kind":"cron_main"}` → False/False.
  - `REQ-580b: kinds_of(scheduled)` 기대를 `("cron_main","executor_task","quartz_job","resident_loop","scheduled_method")`로, `RESIDENT_KINDS`·`TERMINATING_NONBOOT_KINDS`·`LIST_BASE_KINDS` 기대는 그대로.
  - `REQ-580b: BOOT_RUN/NONBOOT_CTX_NEW single objects shared by boot/spring/registry` — `boot._RUN is patterns.BOOT_RUN`, `spring._CTX_NEW is patterns.NONBOOT_CTX_NEW`, `registry._NONBOOT_CTX is patterns.NONBOOT_CTX_NEW`.
  - `REQ-503: scope_reasons default F2 text unchanged` **(green before and after)**, `REQ-503: scope_reasons form=F9 text`(red) — 문자열 리터럴 비교.
  - `inspect-batch/selftest.py`: `REQ-594a: apply_blocking on pre-annotate rows unchanged` **(green before and after)** — `springboot-resident` 사본 `--list` 결과의 차단 사유 목록이 Task 0 골든과 같음. `REQ-594a: single-entry apply_blocking path (cli.py ≈325, after _finish) unchanged` **(green before and after)** — 단일 분석 경로(`_finish` 뒤 `detect_resident.apply_blocking([job], …)`, `cli.py:322~325`)에서 `springboot-resident` 차단 사유가 그대로.
  - `run-batch-job/selftest.py`: `REQ-534d: terminating_nonboot accepts cron_main lifecycle=terminating plain; rejects resident`, `REQ-534d: unsupported_test_errors(pred=...) matches BatchBlackBoxTest of unsupported one-shot map`.
  - `run-scheduled-job/selftest.py`: `REQ-534a: resident_nonboot_maps includes cron_main lifecycle=resident`.
- [ ] **Step 2: red 확인** — `python3 tests/run_selftests.py --skill common_lib`(및 run-batch-job·run-scheduled-job·inspect-batch) → 새 검사 FAIL.
- [ ] **Step 3: 구현** — 위 Interfaces.
- [ ] **Step 4: green** — `python3 tests/run_tests.py`(기존 134 PASS, `forms-golden` 11 fixture diff 0 — diff가 나면 멈추고 보고), `python3 tests/run_selftests.py --skill common_lib`·`--skill run-batch-job`·`--skill run-scheduled-job`·`--skill inspect-batch`·`--skill prepare-test-env`, lint `[]`×3.
- [ ] **Step 5: Commit** — `refactor(forms-4c): register F9 with per_entry lifecycle; route by entry predicates; unify context patterns`

---

### Task 4: 크론 평가기 unix·cron4j 방언 + 분 경계 1회 발화값 parity(§6.3)

**REQ-IDs:** REQ-534a, REQ-542a(가드 평가)

**Files:**
- Modify: `skills/common_lib/cron_eval.py`, `skills/common_lib/cron_parity_cases.txt`, `skills/generate-scheduled-tests/templates/CronEval.java`, `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`(정적 함수만: `ceilToMinute`·`oneShotUnixCron`·`fireTime` — 배선은 Task 11), `skills/generate-scheduled-tests/selftest_support/LauncherProbe.java`(FIRE 행 처리)
- Test: `skills/common_lib/selftest.py`, `skills/generate-scheduled-tests/selftest.py`

**Interfaces:**
- Produces:
  - `cron_eval.parse(expr, dialect)`·`next_fire`·`fires_within`: `dialect ∈ {"spring","quartz","unix","cron4j"}`. unix·cron4j = 5필드(분 시 일 월 요일), 내부적으로 초 필드 `0`을 앞에 붙여 6필드 경로로 계산, 요일 `0`·`7` = SUN(spring 요일 의미론), cron4j `|` 다중 패턴 → `CronUnsupported`. **일·요일이 둘 다 제한(`*`·`?` 아님)되면 unix·cron4j는 OR(vixie cron 의미론 — 둘 중 하나만 맞아도 발화)**, spring·quartz는 지금대로 AND(S-I12). Task 9 agent selftest가 같은 행을 실제 cron-utils `CronType.UNIX` `ExecutionTime`과 cron4j `SchedulingPattern.match`로 대조하고, 라이브러리와 평가기가 다르게 나오는 조합은 평가기가 그 조합(일·요일 동시 제한)을 `CronUnsupported`로 바꾼다(가드는 보수적으로 "발화 가능"). Java `CronEval.nextFire(cron, now, zone, dialect)` 같은 규칙.
  - `cron_eval.ceil_to_minute(now: datetime) -> datetime`(초·마이크로초가 0이면 그대로, 아니면 다음 분 경계), `cron_eval.fire_at(now, lead_s, unit) -> datetime`(`unit == "minute"` → `ceil_to_minute(now + lead)`, `"second"` → `now + lead`), `cron_eval.one_shot_unix_cron(fire_at, zone) -> str`(`"%d %d %d %d *" % (m, h, d, M)`), `cron_eval.fire_time(fire_at, zone, granularity) -> str`(`HH:mm` 또는 `HH:mm:ss`), `cron_eval.minute_window_s(fire_lead_s) -> int`(= `fire_lead_s + 60 + 30`).
  - Java: `ScheduledLauncher.ceilToMinute(Instant)`, `oneShotUnixCron(Instant fireAt, ZoneId zone)`, `fireTime(Instant fireAt, ZoneId zone, String granularity)` — Python과 같은 값.
  - parity 표 확장(`cron_parity_cases.txt`): 기존 `cron|dialect|nowIso|zone|expected` 행에 unix·cron4j 행(요일 0/7, `*/15`, 범위, `|` → `UNSUPPORTED`, 비 UTC 존, **일·요일 동시 제한 `0 3 13 * 5`(OR)** — unix·cron4j 각 1행) 추가. 신규 행 종류 `FIRE|nowIso|lead_s|unit|zone|expectedFireAtIso|expectedCron|expectedTime` — lead 5·60·61·300, `:59.999`·`:00.000` 분 경계, 시 넘김(`10:59:30` + 60s), 일 넘김(`23:59:30` + 60s → 다음 날 `0 0 d M *`), 연 넘김(12-31), `Asia/Seoul` 존. `cron_eval.parity_cases()`는 `FIRE|` 행을 건너뛰고 `cron_eval.fire_cases()`가 읽는다(Java `LauncherProbe`도 같은 분리).
- [ ] **Step 1: 실패 테스트**
  - common_lib: `REQ-534a: unix/cron4j next_fire parity rows`(표 전 행), `REQ-534a: unix/cron4j DOM+DOW both restricted → OR semantics`, `REQ-534a: cron4j multi-pattern '|' → CronUnsupported`, `REQ-534a: ceil_to_minute(:00.000) unchanged; (:59.999) → next minute`, `REQ-534a: FIRE rows (fire_at/one_shot_unix_cron/fire_time) all match`, `REQ-534a: minute_window_s(5)=95, (300)=390`.
  - generate-scheduled-tests(JVM): `REQ-162f·534a: CronEval unix/cron4j rows = table`(기존 REQ-162f 검사가 새 행까지 포함), `REQ-534a: Java FIRE rows = table (ceilToMinute/oneShotUnixCron/fireTime)`, `REQ-534a: unix FIRE cron fires at fireAt per Spring CronExpression oracle`(`CronOracle`에 5필드 → `0 ` 접두 변환으로 대조).
- [ ] **Step 2: red 확인** — `python3 tests/run_selftests.py --skill common_lib`, J17 `python3 tests/run_selftests.py --skill generate-scheduled-tests`.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: green** — 두 스위트 기준선 이상, `python3 tests/run_tests.py` 기존 PASS.
- [ ] **Step 5: Commit** — `feat(forms-4c): unix/cron4j cron dialects and minute-boundary one-shot fire values with parity table`

---

### Task 5: `agent_plan` cron_main 계획·v2 직렬화·키별 문자 집합·lead_eff·OFFSET (Python)

**REQ-IDs:** REQ-534b, REQ-537a, REQ-542a, REQ-552b, REQ-516f

**Files:**
- Modify: `skills/common_lib/agent_plan.py`, `skills/common_lib/readiness.py`(`agent_signal` 155행)
- Create: `skills/common_lib/clock_parity_cases.txt`
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  - 상수: `ACTIONS = ("fire","suppress","cron4j_fire","cron4j_suppress","cronutils_fire","cronutils_suppress")`, `FIRE_ACTIONS = ("fire","cron4j_fire","cronutils_fire")`, `CRON_ACTIONS`(뒤 넷), `EXPR_RE = re.compile(r"[0-9A-Za-z*/,?#\- ]{1,120}")`, `CLOCK_TARGET_RE`, `CLOCK_ZONE_RE`, `SCOPE_FORBIDDEN = ("java.","javax.","jdk.","sun.","io.bbtg.","com.cronutils.","it.sauronsoftware.")`, `SITE_KEY_RE`(필드에 `expr` 추가), `CLOCK_KEY_RE = clock\.(scope|target|zone|lead_ms)`, `CRON_LIB_VERSIONS = {"cron4j": ("2.2.5",), "cron-utils": ("9.2.0", "9.2.1")}`(R-2에 따라 9.2.0 제외 가능), `CRONUTILS_FIRE_LEAD_MS = 2000`(R-3).
  - `plan(entry, cohabitants)`의 `cron_main` 분기(spec §5.2): `trigger.kind == "cronutils.hardcoded"`·`"cron4j.hardcoded"` → 대상 사이트 `{id: site_id("cronutils"|"cron4j", job.site), class, method, line, action: "<lib>_fire", role: "target", expr}` — **cronutils 사이트 id는 식 판별자를 붙인다(S-I3)**: `cronutils:<Simple>#<method>:<line>@<sha1(공백 정규화 expr) 앞 8 hex>`(같은 줄 공용 헬퍼의 식 2개가 서로 다른 id를 갖는다; `@`가 `VALUE_RE` 밖이므로 `site.N.id` 키에 한해 `ID_RE = [A-Za-z0-9._$#:,@-]*`를 쓰고 Java `AgentConfig`도 같게 — Python·Java 원문 대조 검사에 포함). `plan()`의 사이트 중복 제거는 `id` 기준; 같은 앱 cron 라이브러리 동거(`cohabitants[].via == "agent"`이고 `scheduler ∈ {cron-utils, cron4j}`) → `<lib>_suppress` 사이트(`expr` 포함 — **동거 expr 출처(S-I6)**: 리터럴이면 그 값, 설정이면 classpath 파일 값 또는 `source.default`; 정적으로 못 풀면 그 동거는 agent 무력화 대상이 아니다 → 탐지기(Task 6)가 효과가 겹치면 대상에 `coexisting_conflict:`, 아니면 `cohabitants_uncontrolled`로 보낸다); `trigger.kind == "clock.hardcoded"` → `clock = {"scope", "target", "zone", "lead_ms"}`(entry `agent.clock`을 만들 때 `lead_ms`는 아래 `clock_lead_ms` 결과). 셋 다 없으면 None. 반환 스키마 `{"sites": [...], "quartz": [...], "clock": {...} | None}` — 4b 엔트리는 `clock` 키를 만들지 않는다(골든 불변).
  - `fires_target(agent)`: `role == "target" and action in FIRE_ACTIONS`. `clock`만 있으면 False. `readiness.agent_signal(agent)`: `"BBTG_AGENT applied site=%s action=%s" % (id, action)`(Review Focus 1).
  - `serialize(agent, period_ms=None, fire_sites=())`: R-1 규칙. `period_ms`는 `action in FIRE_ACTIONS`(바꾼 뒤) 사이트에만, `fire_sites`는 `suppress`→`fire`, `cron4j_suppress`→`cron4j_fire`, `cronutils_suppress`→`cronutils_fire`. 키별 검사: `expr`는 `EXPR_RE`, `clock.target`·`clock.zone`·`clock.scope`(각 항목 `VALUE_RE` + 금지 접두) 각 정규식, 그 밖은 `VALUE_RE`. 위반은 `ValueError`.
  - `reasons(entry, project)` 추가 규칙(모두 `trigger_unavailable:`): 중복 키 — `fire`·`suppress`·`cron4j_*`는 (class, method, line), `cronutils_*`는 (class, method, line, expr)가 같으면 `trigger_unavailable: cron-utils site ambiguous (<expr> @ <class>#<method>:<line>)`(cronutils), 기존 `agent config duplicate site …`(그 밖); `clock.zone`이 `CLOCK_ZONE_RE` 밖 → `trigger_unavailable: clock zone <z> not representable`; `expr`가 `EXPR_RE` 밖 → `trigger_unavailable: agent config charset — …`(기존 문구 형식). `AgentConfig.parse`(Task 9)와 같은 키 규칙.
  - `clock_lead_ms(base_lead_ms: int, loop_sleep_ms: int, target: str, compare: str) -> tuple[int | None, str | None]` — spec §7.3: `lead_eff = max(base, loop_sleep_ms + 1000)`; `compare ∈ {window, after}`(LocalTime 비교)이면 `lead_eff = min(lead_eff, ms_since_midnight(T) − 1000)`이고 그 값 `< loop_sleep_ms + 1000`이면 `(None, "trigger_unavailable: clock target too close to midnight for poll interval")`.
  - `clock_offset_ms(target: str, zone: str, lead_ms: int, now_ms: int) -> tuple[int, int, str]` → `(offset_ms, fire_real_ms, target_iso)`: `T` = `zone` 기준 `now + lead_ms` 이후 처음 도래하는 `target`(분 단위면 `target:00`), `offset = T − lead_ms − now`, `fire_real = now + lead_ms`. 표 `clock_parity_cases.txt` 형식 `target|zone|lead_ms|now_iso|expected_offset_ms|expected_fire_real_ms|expected_target_iso`(오늘 아직 안 옴·이미 지남→다음 날·`HH:mm:ss`·`Asia/Seoul`·DST 없는 존·lead가 경계를 넘김). Java `Installer`(Task 10)가 같은 표를 읽는다.
  - `cron_lib_versions(jars: list[Path]) -> dict` — Task 8에서 채운다(이 task는 시그니처 자리만 두지 않는다 — Task 8 소유).
- [ ] **Step 1: 실패 테스트(common_lib)**
  - `REQ-534b: plan cronutils hardcoded target → cronutils_fire site with expr; cohabitant → cronutils_suppress`.
  - `REQ-534b: plan cron4j hardcoded target → cron4j_fire; externalized target + cron4j cohabitant → only suppress (injection agent)`.
  - `REQ-537a: plan clock.hardcoded → clock block, sites empty, fires_target False`.
  - `REQ-534b: fires_target/agent_signal for cron4j_fire and cronutils_fire target sites` — 문자열 `BBTG_AGENT applied site=cronutils:ReportMain#settleLoop:31 action=cronutils_fire`.
  - `REQ-552b: serialize v1 unchanged for 4b plans (byte-exact 4b goldens)` **(green before and after)** — 4b `REQ-552b: serialize byte-exact golden` 두 리터럴이 그대로 통과.
  - `REQ-552b: serialize v2 byte-exact golden` — 골든 ①: cronutils_fire 대상(`expr=0 2 * * *`) + cronutils_suppress 동거 2 + `period_ms=2000`; 골든 ②: clock 블록만(`clock.scope=com.example.hr`, `clock.target=02:00`, `clock.zone=UTC`, `clock.lead_ms=30000`); 골든 ③: cron4j_fire + `fire_sites=(<cron4j suppress id>,)` → `cron4j_fire`로 바뀜. 세 문자열은 테스트에 리터럴로 고정(Task 9·11이 재사용).
  - `REQ-552b: per-key charset — expr with spaces ok, clock.target 24:00 rejected, zone 'UTC+9' ok, scope java.time rejected`.
  - `REQ-516f: cronutils same (class,method,line) different expr allowed; same expr → cron-utils site ambiguous` — 공용 헬퍼 + 식 2개. `REQ-516f: two exprs on one helper line → distinct ids (@<8-hex>) survive plan() and serialize()`(S-I3, Task 9가 Java parse·applied 줄까지 이어 단언).
  - `REQ-516f: cron4j same (class,method,line) → duplicate site`.
  - `REQ-537a: clock_lead_ms max/min rules incl. too close to midnight` — `(30000, 1000, "02:00", "equals") → 30000`, `(3000, 5000, …) → 6000`, `("00:00:01", "after", loop 1000) → trigger_unavailable`.
  - `REQ-537a: clock_offset_ms parity table rows` — 표 전 행.
  - `REQ-534b: CRONUTILS_FIRE_LEAD_MS equals Java constant`(Task 9 전에는 Java 원문이 없어 FAIL — 소유 Task 9로 보고서에 적는다).
- [ ] **Step 2: red 확인** — `python3 tests/run_selftests.py --skill common_lib`.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: green** — common_lib(위 Java 대조 1건 제외), `python3 tests/run_tests.py` 기존 PASS·골든 diff 0, lint `[]`×3.
- [ ] **Step 5: Commit** — `feat(forms-4c): agent plan for cron_main (cron actions, clock block, v2 config, lead/offset)`

---

### Task 6: F9 탐지 `detect_cron_main.py`(plain 4패턴) + inspect `--cron-main`·`--list` — opus

**REQ-IDs:** REQ-516(a~f), REQ-505a, REQ-534(a~e 정적 판정), REQ-537a, REQ-536d(`exception_handling`), REQ-540c, REQ-542

**Files:**
- Create: `skills/inspect-batch/detect_cron_main.py`
- Modify: `skills/inspect-batch/cli.py`(`--cron-main` 인자 — 상호 배타 그룹, `--list` 배선 `exec_rows` 옆, 단일 분석 분기, 경고 합치기), `skills/inspect-batch/render.py`(cron_main 마크다운), `skills/inspect-batch/detect_executor.py`(같은 `main`의 F9 등록을 F8 동거로, 반대 방향은 `detect_cron_main`이 F8 사이트를 동거로 — spec §10), `skills/common_lib/runtime_adapters/lint.py`(`detect_cron_main.py`를 `RUNTIME_TARGETS`·`FORMS_TARGETS`에), `tests/forms_golden.py`(`FLAG_BY_KIND["cron_main"] = "--cron-main"`)
- Test: `skills/inspect-batch/selftest.py`, 하네스 Task 2 `inspect-batch(jcm-*)`(ce 제외)

**Interfaces:**
- Consumes: `forms`(Task 3), `cron_eval`(Task 4), `agent_plan`(Task 5), `config_sources.trace_java_expr`(`config_sources.py:753`), `detect_resident._effects`(372행)·`_effects_json`(469행)·`_url_props`, `runtime_adapters.plain.PlainJava17Adapter.resident_main`(`plain.py:24`), `readiness.select`, `runtime_adapters.base.scan_project`·`match_brace`.
- Produces:
  - `detect_cron_main.LAST_WARNINGS: list`, `WINDOW_S = 30`(4b 비 Boot와 같음).
  - `sites(project: Project) -> list[dict]` — 파서 없는 정적 사이트 수집(`main` 본문 + 같은 클래스 메서드 3단계 + 정적 헬퍼). 각 `{main, scheduler, k, job: {class, method, site: {class, method, line}}, lifecycle}`.
  - `rows(project: Project) -> list[dict]` — `sites()`의 가벼운 행 `{name, scheduler, lifecycle, main}`(prepare-test-env가 Task 13에서 부른다 — 파서·tree-sitter 불필요).
  - `list_rows(root, src_root, parser, runtime, build) -> list[dict]` — `--list` 행(`{kind:"cron_main", name, source_file, file_stem, scheduler, lifecycle, trigger_kind, generation, generation_reasons}`).
  - `analyze(name, root, src_root, parser, runtime, build, isolation=None) -> dict` — batch-map(spec §3.2 전 필드 + 4b 공통 필드). 없으면 `detect.JobNotFound`(cli exit 1).
  - 패턴(spec §4.2 닫힌 집합): cron-utils(`ExecutionTime.forCron(<parser>.parse(<expr>))` + 루프 안 `timeToNextExecution(`/`nextExecution(` → 대기 → 작업 호출, `CronDefinitionBuilder.instanceDefinitionFor(CronType.X)`로 방언: UNIX→`unix`, QUARTZ→`quartz`, SPRING→`spring`, CRON4J→`cron4j`; `job.site` = 대기 직전 ttn/nextExecution 호출 줄), cron4j(`new Scheduler()` → `schedule(<pattern>, <Runnable|Task>)` → `start()`, `job` = Runnable `run`·Task `execute`, `job.site` = `schedule` 호출 줄), hand_rolled(무한 루프 + 현재 시각 API 비교 + 작업 호출 → `clock.{target, granularity, compare, zone, scope, loop_sleep_ms, source}`), one_shot(루프·스케줄러·스레드·블로킹(`join`·`await`·`CountDownLatch`) 없이 작업 호출 후 종료 + effects ≥ 1 → `lifecycle = "terminating"`, `exit_code.mapping`: Global Constraints "`exit_code.mapping` 표기 규칙" 그대로, `generator` 키 없음).
  - 기록 규칙: `cron.source`/`clock.source`는 `trace_java_expr`(리터럴 `{"kind":"literal"}`, 설정은 키·기본값·채널), 추적 실패 `config_source_dynamic: cron/clock source not statically resolvable`; `job.exception_handling`(spec §4.2 + R-7); cron4j는 항상 `caught`; effects = `_effects`(작업 본문 3단계).
  - `trigger.kind`·`injection.mode`(spec §6.1 표), `trigger.overrides` placeholder: unix·cron4j 크론 키 `${FIRE_CRON_UNIX}`, spring·quartz 6·7필드 크론 키 `${FIRE_CRON}`·`${FIRE_CRON_QUARTZ}`, 시각 키 `${FIRE_TIME}`; 크론 키가 `jvm_sysprop`만 가능하면 `trigger_unavailable: cron key <k> can only be overridden via overlay_file or env (values with spaces cannot go through JAVA_TOOL_OPTIONS)`(`detect_executor.py:810`과 같은 문구).
  - `observe.window_s`: 분 단위 externalized(unix·cron4j·`HH:mm`) = `cron_eval.minute_window_s(fire_lead_s)`; **`clock.hardcoded` = `max(WINDOW_S, ceil(lead_eff / 1000) + 30)`(F-I4 — `lead_eff`가 크면 첫 효과가 늦게 관측될 수 있다)**; 그 밖 `WINDOW_S`. `observe.min_effects = 1`.
  - **비 JDK 시각 소스(F-I6)**: 현재 시각 API 대신 JDK 밖 정적 호출 `<X>.now()`·`<X>.current*()`의 결과를 시각 리터럴(`LocalTime.of(..)`·`"HH:mm"`·상수 필드)과 비교하는 무한 루프도 `hand_rolled` 후보로 잡는다. `<X>`가 `clock.scope` 밖이거나 소스에 없으면(jar 클래스 — import FQN으로 이름을 정함) `trigger_unavailable: clock read outside app scope (<X FQN>)`; 범위 안 소스면 그 메서드 본문의 시각 API 호출을 따라가 일반 `hand_rolled`로 판정.
  - **람다·메서드 참조 작업(S-I11)**: cron4j `schedule(<pattern>, () -> …)`·`this::m`처럼 작업이 람다면 `start_method = {class: 등록 메서드의 클래스, method: "run"}`(job 라벨 `run`), effects는 람다 본문(메서드 참조면 그 메서드 본문)에서 스캔한다. `in_lambda`는 **등록 호출 자체**가 람다 안에 있을 때만 True(작업이 람다인 것과 무관) — `agent_plan.reasons`의 람다 사유는 그 경우에만.
  - `agent = agent_plan.plan(entry, cohabitants)` + `agent.clock.lead_ms = agent_plan.clock_lead_ms(readiness.fire_lead_s*1000, clock.loop_sleep_ms, …)`(R-4). `injection.mode = "agent"` if agent else `"none"`. `readiness = readiness.select(entry, project, facts)`(`facts.agent = agent_plan.fires_target(agent)`).
  - `cohabitants[]`: 같은 앱의 다른 F9 엔트리(cron 라이브러리 → `via: "agent"`, `neutralized_by: "agent"`; hand_rolled → `via: "none"`, 효과 겹치면 대상에 `coexisting_conflict:`, 아니면 `cohabitants_uncontrolled`), 같은 `main`의 F5·F8 등록(4b 규칙). D8(R-8) 적용.
  - 사유(spec §4.3, §13 문구 그대로): `trigger_unavailable: no main starts this scheduler`, `runtime_unknown: <AmbiguousMain>`, cron4j `scheduleFile`·`addTaskCollector` → `trigger_unavailable: cron4j scheduleFile/addTaskCollector not supported`, cron-utils `CompositeExecutionTime` → `trigger_unavailable: cron-utils CompositeExecutionTime not supported`, `trigger_unavailable: clock read outside app scope (<class>)`, `trigger_unavailable: clock poll interval ≥ comparison window`, `trigger_unavailable: clock target too close to midnight for poll interval`, `coexisting_conflict: clock shift would move cohabitant <name>`, `agent_plan.reasons`(-g:none·람다·charset·ambiguous), `jdbc_url_hardcoded: business datasource URL is hardcoded (…)`(1회 실행형 DB effects), `forms.scope_reasons(build, dialect, form="F9")`. 버전 사유는 Task 8.
  - 1회 실행형 `isolation = {"mode": "db_per_test"}`(DB effects 있을 때 — 없으면 `{"mode": "none"}`), `probe = {"required": True, "verified": None}`(F2 `detect_plain_batch.py:221`과 같은 규칙 — 판정 소비는 `inspect-batch/cli.py` `_finish` 기존 분기, 새 문구 없음).
  - inspect CLI: `g.add_argument("--cron-main", help="F9 main 크론 진입점 <main FQN>#<method>@<k>")`; `--list`에서 `rt.runtime == "plain"`이면 `detect_cron_main.list_rows(...)` 결과를 `eps`에 더한다(예외는 `_nonboot_quartz_rows_safe`와 같은 경고 처리). `kinds` 요약은 `ALL_KINDS` 루프가 개수 > 0일 때만 `cron_main` 키를 더한다(코드 변경 없음, 확인만).
- [ ] **Step 1: 실패 테스트(inspect-batch selftest)** — `_copy_fx`·`_tmp_app`으로:
  - `REQ-516a: cron-utils forCron+parse loop → cron expr, dialect unix/quartz/spring/cron4j from CronType, scheduler cron-utils`(4 정의 각각).
  - `REQ-516a: job.site = line of timeToNextExecution right before sleep (not an earlier logging call)`.
  - `REQ-516b: cron4j schedule(String, Runnable|Task) → expr, job run/execute, site = schedule line`.
  - `REQ-516c: hand_rolled LocalTime/LocalDateTime/ZonedDateTime/Instant/currentTimeMillis/Calendar/new Date comparisons → compare equals/window/after, granularity, loop_sleep_ms traced`(7 입력).
  - `REQ-516c: loop_sleep_ms untraceable → unknown → trigger_unavailable: clock poll interval ≥ comparison window`, `REQ-516c: equals minute with sleep 60000 → same reason`.
  - `REQ-516d: one_shot System.exit literal mapping + normal return 0 + uncaught 1`.
  - `REQ-516d: mains that start F5/F8/F9 schedulers, threads or block (join/await) are not one_shot`(Review Focus 3).
  - `REQ-516d: java-quartz/java-executor/forms-static plain apps → no cron_main rows` **(green before and after)**(커밋 fixture 사본 `--list`).
  - `REQ-516d: plain-java Tool (print only) → still no entry points (rc 2)` **(green before and after)**.
  - `REQ-516e: effects of job body (3 levels same class + static helper)`.
  - `REQ-516f: dynamic cron-utils expr not traceable → trigger_unavailable:`, `REQ-516f: CompositeExecutionTime → trigger_unavailable:`, `REQ-516f: cron4j scheduleFile → trigger_unavailable:`.
  - `REQ-534a: config cron key via sysprop only → trigger_unavailable: cron key … only via overlay_file or env`.
  - `REQ-534a: minute-unit externalized → observe.window_s = fire_lead_s + 90; placeholder ${FIRE_CRON_UNIX}/${FIRE_TIME}`.
  - `REQ-537a: clock read outside app scope → trigger_unavailable: clock read outside app scope (<class>)`.
  - `REQ-537a: agent.clock.lead_ms = max(fire_lead_s*1000, loop_sleep_ms+1000) (default 30000)`(Review Focus 5).
  - `REQ-537a: second hand_rolled loop in scope → coexisting_conflict: clock shift would move cohabitant <name>`(D8).
  - `REQ-536d: exception_handling caught/propagates/unknown; non-daemon thread in main → unknown (R-7)`, `REQ-536d: uncaught loop running in a spawned thread (Thread/Runnable/lambda/executor) → unknown (R-7 second condition)`.
  - `REQ-534c: clock.hardcoded observe.window_s = max(30, ceil(lead_eff/1000)+30)` — `loop_sleep_ms=40000`·`fire_lead_s=30` → `lead_eff=41000` → `71`(F-I4).
  - `REQ-537a: opaque non-JDK X.now() (no source) compared with time literal → trigger_unavailable: clock read outside app scope (<X>)`, `REQ-537a: in-scope X.now() with source → normal hand_rolled`(F-I6).
  - `REQ-542a: cohabitant cron expr from classpath file / source.default; unresolvable → coexisting_conflict: (overlap) else cohabitants_uncontrolled`(S-I6).
  - `REQ-516b: lambda/method-ref job → start_method class of registrar + run, effects from lambda body; in_lambda only for registration inside lambda`(S-I11).
  - `REQ-542a: cron-utils/cron4j cohabitant → via agent + neutralized_by agent; hand_rolled cohabitant overlapping effects → coexisting_conflict:`.
  - `REQ-540c: one_shot DB effects with hardcoded JDBC URL → jdbc_url_hardcoded:`.
  - `REQ-505a: name/file_stem/pascal_name rules (@k from 0, -<k> suffix only when job method repeats)`.
  - `REQ-516: F8 registration and F9 loop in one main → two entries listing each other as cohabitants`.
  - `REQ-594a: 4b fixtures --list unchanged (golden)` **(green before and after)** — 골든 비교 재확인.
- [ ] **Step 2: red 확인** — `python3 tests/run_selftests.py --skill inspect-batch`.
- [ ] **Step 3: 구현** — 런타임 분기는 `forms.form_of({"kind": "cron_main"}, runtime)`(F9면 plain 탐지)로 정하고 `if runtime == "plain"` 같은 새 리터럴 분기를 늘리지 않는다. 형태 토큰은 `forms.signal("F9", …)`에서만 읽는다(lint).
- [ ] **Step 4: green** — inspect-batch selftest, `python3 tests/run_tests.py`(Task 2의 Task 6 소유 케이스 PASS, 골든 diff 0, 나머지 red 목록 보고), lint `[]`×3.
- [ ] **Step 5: Commit** — `feat(forms-4c): detect F9 main cron (cron-utils, cron4j, hand_rolled, one_shot)`

---

### Task 7: Spring `CronExpression` 인식기(REQ-502c) + E2E-F1 green

**REQ-IDs:** REQ-502c, REQ-501, REQ-505a

**Files:**
- Modify: `skills/inspect-batch/detect_cron_main.py`(`spring_rows(project) -> list[dict]`), `skills/inspect-batch/cli.py`(`--list`에서 `rt.runtime == "spring"`이면 `spring_rows` 결과를 더함 — Boot·plain 출력 불변)
- Test: `skills/inspect-batch/selftest.py`, 하네스 `inspect-batch(jcm-ce-list)`, E2E-F1

**Interfaces:**
- Produces: `spring_rows(project)` — `Spring6Adapter` 경로(runtime spring)의 `main` 본문 + 같은 클래스 메서드에서 `forms.F9_UNKNOWN_TOKENS["spring_cron_expression"]`의 단순명 `CronExpression` `.parse(`…`).next(` 루프를 찾으면 `{kind: "cron_main", name: "<main FQN>#<job method>@0", runtime: "spring", form: "unknown", lifecycle: "resident", generation: "unsupported", generation_reasons: ["form_unknown: spring CronExpression self-scheduling loop"]}`. `forms.annotate`는 form unknown이면 사유를 더 붙이지 않도록 이미 사유가 있는 엔트리를 그대로 둔다(기존 `form_unknown: kind cron_main is not supported on runtime spring` 중복 방지 — `annotate`가 `form == "unknown"` 분기에서 `generation_reasons`에 `form_unknown:` 접두가 이미 있으면 건너뛴다).
- [ ] **Step 1: 실패 테스트** — `REQ-502c: CronExpression loop in spring runtime → one unknown row with form_unknown: spring CronExpression self-scheduling loop`, `REQ-502c: --list rc 0 for cron-expression app`, `REQ-594a: spring-batch-plain/spring-quartz-plain --list unchanged`(골든) **(green before and after)**.
- [ ] **Step 2~3**: red → 구현.
- [ ] **Step 4: green** — inspect-batch selftest, `python3 tests/run_tests.py`(jcm-ce-list PASS), `J17 python3 tests/e2e/forms/run_e2e.py --case E2E-F1` green(4b 행 + 4c 7앱 행).
- [ ] **Step 5: Commit** — `feat(forms-4c): classify Spring CronExpression self-scheduling loops as unknown; E2E-F1 green`

---

### Task 8: 크론 라이브러리 버전 판정(§5.4) — prepare-test-env `runtime.json` `cron_libs` + inspect 소비

**REQ-IDs:** REQ-516f, REQ-534e

**Files:**
- Modify: `skills/common_lib/agent_plan.py`(`cron_lib_versions`·`declared_cron_lib_versions`), `skills/prepare-test-env/cli.py`(`detect_runtime` 1201행 — classpath 판정 뒤 `section["cron_libs"]`), `skills/inspect-batch/detect_cron_main.py`(사유)
- Test: `skills/common_lib/selftest.py`, `skills/prepare-test-env/selftest.py`, `skills/inspect-batch/selftest.py`

**Interfaces:**
- Produces:
  - `agent_plan.CRON_LIB_COORDS = {"cron4j": ("it.sauronsoftware.cron4j", "cron4j"), "cron-utils": ("com.cronutils", "cron-utils")}`.
  - `agent_plan.cron_lib_versions(jars: list) -> dict` — 결정 순서 ① 각 jar 안 `META-INF/maven/<group>/<artifact>/pom.properties`의 `version`(shaded 실행 jar 포함) ② jar 파일명 `<artifact>-<ver>.jar` ③ `"unknown"`. 앱이 쓰지 않는 라이브러리는 키를 두지 않는다.
  - `agent_plan.declared_cron_lib_versions(build_text: str) -> dict` — `pom.xml` `<dependency>`의 `<version>`(속성 `${x}`는 `<properties>`에서 1단계 해석, 못 풀면 `"unknown"`).
  - prepare-test-env: `runtime.json`에 `cron_libs: {"cron4j": "2.2.5", …}` — **게이트는 탐지 결과가 아니라 jar 존재(F-I7 판정)**: 해석한 classpath jar 안(또는 파일명)에 cron4j·cron-utils가 하나라도 있을 때만 키를 쓴다. 따라서 이 task는 `detect_cron_main`을 prepare-test-env에 로드하지 않는다(그 로드는 Task 13 소유). cron 라이브러리가 없는 4a·4b fixture는 키가 생기지 않아 골든 불변. jar 목록은 `Classpath`(`base.py:59`) `jar`(runnable/shaded) 또는 `lib_dir/*.jar`(copy_dependencies).
  - inspect: `runtime.json` `cron_libs`가 있으면 그 값, 없으면 `declared_cron_lib_versions`. hardcoded 엔트리(agent 사용)의 라이브러리 버전이 `unknown`·목록 밖이면 `trigger_unavailable: cron library version <v> not supported`(externalized는 영향 없음).
- [ ] **Step 1: 실패 테스트** — common_lib `REQ-516f: cron_lib_versions from pom.properties inside shaded jar / file name / unknown`(가짜 zip 3개), `REQ-516f: declared_cron_lib_versions resolves ${prop}`; prepare-test-env `REQ-516f: runtime.json cron_libs only when cron jars are on the classpath`, `REQ-526c: spring-batch-plain/java-executor runtime.json unchanged` **(green before and after)**; inspect-batch `REQ-516f: hardcoded cron-utils 9.1.0 → trigger_unavailable: cron library version 9.1.0 not supported; externalized unaffected`, `REQ-516f: runtime.json cron_libs wins over pom`.
- [ ] **Step 2~3**: red → 구현.
- [ ] **Step 4: green** — 세 스위트, `python3 tests/run_tests.py` 기존·Task 6 케이스 PASS, 골든 diff 0.
- [ ] **Step 5: Commit** — `feat(forms-4c): resolve cron library versions and gate agent entries on the measured list`

---

### Task 9: agent cron 액션 4종 + 동시성 + 설정 v2 파싱 + ready 줄 — opus

**REQ-IDs:** REQ-534b, REQ-542a, REQ-552b, REQ-516f

**Files:**
- Modify: `tests/run_selftests.py`(스위트별 시한 표 — 아래), `.github/workflows/ci.yml`(selftest 단계 시한 일치), `skills/run-scheduled-job/agent/src/io/bbtg/agent/boot/Hook.java`(`lib` 처리기 + `onLib(Object[])`), `.../impl/AgentConfig.java`(v2: `expr`·`clock.*`·키별 문자 집합·중복 규칙·금지 접두), `.../impl/Installer.java`(cron4j·cron-utils 변환 — 4b `AgentBuilder`에 타입 추가, ready 줄), `skills/run-scheduled-job/selftest.py`(844행 `ready version=1 sites=6` 기대를 `… sites=6 clock=no`로)
- Create: `.../impl/CronControl.java`(cron4j 대기열·cron-utils 매핑·CAS), `skills/run-scheduled-job/selftest_support/CronScenario.java`
- Test: `skills/run-scheduled-job/selftest.py`

**Interfaces:**
- Consumes: Task 5 v2 골든 문자열, 스파이크 `Installer.java`의 `C4jSchedule`·`C4jStart`·`CuForCron`·`CuTtn`·`Lib`(≈241~400행)와 `Hook.onLib` — **시작점으로 쓰되** 스파이크의 `deschedule` 경로(≈368행)는 쓰지 않는다(spec §5.1).
- Produces:
  - `AgentConfig`: `version ∈ {1, 2}`, `Site.expr`(cron 액션이면 필수, 아니면 없어야 함), `Site.action ∈ ACTIONS`(Task 5와 같은 6종), `Clock{scope: List<String>, target, zone, leadMs}`(전부 있거나 전부 없음). 키별 정규식은 Task 5 상수와 같은 문자열(selftest가 Python·Java 원문 대조). 중복: cronutils는 `frameKey + "|" + normalizedExpr`, 그 밖은 `frameKey`. 위반은 `IllegalArgumentException` → premain `BBTG_AGENT error=…`.
  - 변환(앱 로더, 로드 시): `it.sauronsoftware.cron4j.Scheduler` — `schedule(SchedulingPattern, Task)` 진입(suppress: Task를 no-op `RunnableTask`로 교체 — package-private 생성자 `setAccessible`, 격리 로더 안 대상 클래스 한정)·종료(fire: 그 Scheduler의 `ConcurrentLinkedQueue`에 넣고 `started`면 즉시 `launch(task)`), `start()` 종료(대기열 비우며 `launch`). 식별: StackWalker 첫 비 `it.sauronsoftware.` 프레임 `class#method:line` + 패턴 원문(`SchedulingPattern.toString()`, 공백 정규화). `com.cronutils.model.time.ExecutionTime.forCron` 종료(인스턴스 → `Cron` 약한 참조 매핑), `SingleExecutionTime.timeToNextExecution`·`nextExecution` 종료(첫 비 `com.cronutils.` 프레임이 사이트와 같고 식이 일치하면 반환 덮어쓰기 — fire 첫 호출 `CRONUTILS_FIRE_LEAD_MS`(=2000) 뒤, `period_ms`가 있으면 매 호출 `period_ms`, 이후는 원래 계산; suppress는 매 호출 36500일). 식 일치 = `asString()` 공백 정규화 같음 **또는** `new CronParser(cron.getCronDefinition()).parse(cfgExpr).equivalent(cron)`(Review Focus 4). 라이브러리 내부 호출(ttn → nextExecution)은 건너뛴다.
  - 동시성(spec §5.1): Scheduler별 `ConcurrentLinkedQueue` + `AtomicBoolean started`, 넣은 뒤 started 재확인, 작업별 `AtomicBoolean launched` CAS로 정확히 1회; cron-utils 첫 호출 판정은 (식, 호출 지점)별 `AtomicBoolean` CAS.
  - 신호(spec §5.5): `BBTG_AGENT applied site=<id> action=<action>`(첫 적용, 이후 `count=<k>` — 4b `SiteMatcher` 형식), `BBTG_AGENT ready version=<cfg version> sites=<n> clock=<yes|no>`, 오류 `BBTG_AGENT error=<reason>`.
  - `CronScenario.java` 시나리오(결과 `RESULT <key>=<value>`, 끝에 모든 Scheduler `stop()`·스레드 정리 후 `System.exit(0)`, 30초 안 종료): `c4j-fire-after-start`·`c4j-fire-before-start`·`c4j-suppress`(no-op, 패턴·id 유지, `deschedule` 미호출)·`c4j-period`(`period_ms=500` 반복 ≥ 3)·`c4j-race`(100회: 등록과 start를 두 스레드에서 동시에 — 잃음 0·중복 0)·`cu-fire`(첫 ttn 2000ms, 둘째부터 원래)·`cu-period`·`cu-suppress`(36500일)·`cu-ttn-8threads`(동시 첫 호출 중 정확히 1개만 2000ms)·`cu-asstring-differs`(unix `*/5 * * * *`, quartz `0 0 2 ? * *`, spring `0 0 2 * * MON-FRI` 리터럴 — 정적 expr와 `asString()`이 다른 사례에서도 일치)·`cu-helper-two-exprs`(공용 헬퍼 같은 줄, 식 2개 — 각자 일치)·`cu-logging-call-first`(대기 직전 아닌 지점의 ttn 호출은 덮어쓰지 않음).
- [ ] **Step 1: 실패 테스트(run-scheduled-job selftest, JDK17 블록)** — `agent_build.build_agent(tmp)` → `CronScenario` 컴파일(classpath = `~/.m2`의 cron4j 2.2.5·cron-utils 9.2.1(+9.2.0 if R-2)·slf4j-api 1.7.36; 없으면 **FAIL**) → cfg를 Task 5 `serialize`로 만들어 `-javaagent:<out>/bbtg-agent.jar=<cfg>`로 실행. 검사:
  - `REQ-534b: cron4j_fire launches task once after start (and when registered after start)`, `REQ-542a: cron4j_suppress replaces task with no-op, pattern/id kept, deschedule not called`, `REQ-534b: cron4j period_ms repeats`, `REQ-534b: cron4j schedule/start race 100x — lost 0, duplicate 0`.
  - `REQ-534b: cronutils_fire first ttn = 2000ms then original`, `REQ-534b: cronutils period_ms each call`, `REQ-542a: cronutils_suppress 36500 days`, `REQ-534b: cronutils 8-thread first call — exactly one lead`, `REQ-534b: cronutils site matched by parse-equivalence when asString differs (unix */5, quartz ?, spring ranges)`, `REQ-516f: helper with two exprs on one line → each matched`, `REQ-534b: earlier logging ttn call not overridden`.
  - `REQ-552b: AgentConfig parses Python v2 goldens (Task 5 literals) and v1 4b goldens`, `REQ-552b: v2 parse failures → JVM start fails with BBTG_AGENT error= (expr missing, partial clock.*, scope java.time, expr charset, cronutils duplicate expr)`, `REQ-552b: Java KEY/VALUE/EXPR/clock regexes equal Python agent_plan constants`(원문 대조), `REQ-534b: CRONUTILS_FIRE_LEAD_MS Java == Python`(Task 5 남은 검사).
  - `REQ-534b: ready line 'BBTG_AGENT ready version=2 sites=<n> clock=no'`, 기존 4b 시나리오의 `ready version=1 sites=6 clock=no`.
  - `REQ-516f: contract test per CRON_LIB_VERSIONS entry (cron4j 2.2.5, cron-utils 9.2.1[, 9.2.0])` — 목록의 각 버전으로 `c4j-fire-after-start`·`cu-fire` 재실행.
  - `REQ-516f: two exprs on one helper line → Java parse keeps both ids, distinct 'applied site=…@<hex>' lines`(S-I3), `REQ-552b: AgentConfig rejects duplicate site ids`.
  - `REQ-534a: unix/cron4j DOM+DOW parity rows vs real cron-utils UNIX ExecutionTime and cron4j SchedulingPattern`(S-I12 — Task 4 표의 해당 행).
  - 4b 기존 시나리오(`AgentScenario`) 전부 그대로 PASS **(green before and after)**.
  - **시한·부하 상한(F-I2)**: `c4j-race`는 100회 고정(늘리지 않음), 동시 ttn은 8스레드 고정, JVM 시나리오는 스위트 안에서 직렬. `tests/run_selftests.py`의 일률 `timeout = 120`(95행)을 스위트별 표 `SUITE_TIMEOUTS = {"run-scheduled-job": <Task 0 실측 × 1.5, 최소 300>, "generate-scheduled-tests": <실측 × 1.5, 최소 300>}`(나머지 120)로 바꾸고, CI selftest 단계(`ci.yml` job `timeout-minutes: 30`)가 스위트 시한 합보다 큰지 확인한다(부족하면 같은 커밋에서 올림).
- [ ] **Step 2: red 확인** — J17 `python3 tests/run_selftests.py --skill run-scheduled-job`.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: green** — run-scheduled-job 스위트(소요 기록 — `SUITE_TIMEOUTS` 값이 실측 × 1.5 이상인지 확인, 아니면 갱신하고 보고), `python3 tests/run_tests.py` 기존 PASS.
- [ ] **Step 5: Commit** — `feat(forms-4c): agent cron4j/cron-utils fire and suppress actions with v2 config`

---

### Task 10: agent 시계 치환(§7.1) + OFFSET(§7.3) + 시계 신호(§5.5) — opus

**REQ-IDs:** REQ-537a, REQ-537b, REQ-537c

**Files:**
- Modify: `.../boot/Hook.java`(시각 대체 정적 메서드 전부 + `OFFSET` + `first_read` 1회 신호 — 스파이크 `Hook.java` 그대로에 `OffsetDateTime.now(ZoneId)` 추가), `.../impl/Installer.java`(clock 블록이 있을 때만 **별도** `AgentBuilder`를 설치 — 4b 변환 빌더는 바이트 단위로 그대로 둔다)
- Create: `.../impl/ClockInstaller.java`(`MemberSubstitution`·ASM 방문자·사전 필터·OFFSET), `skills/run-scheduled-job/selftest_support/ClockScenario.java`
- Test: `skills/run-scheduled-job/selftest.py`

**Interfaces:**
- Consumes: 스파이크 `Installer.clockSubstitution()`(≈125행)·`HANDLE_MAP`(≈148행)·`DateCtorAndIndy`(≈168행)·`install`의 OFFSET 계산(≈44~49행 — `clock.zone` 기준으로 바꾼다), `clock_parity_cases.txt`(Task 5).
- Produces:
  - 빌더: `new AgentBuilder.Default(new ByteBuddy().ignore(none()))` + `disableClassFormatChanges` + `RETRANSFORMATION` + `InitializationStrategy.NoOp` + `TypeStrategy.Default.REDEFINE`, 타입 = `clock.scope` 접두(`nameStartsWith`, 중첩·익명·람다 본문·합성 메서드 포함). `MemberSubstitution`: `System.currentTimeMillis()`, `Instant/LocalTime/LocalDate/LocalDateTime/ZonedDateTime/OffsetDateTime.now()`·`now(ZoneId)`, `Clock.systemDefaultZone()/systemUTC()/system(ZoneId)`, `Calendar.getInstance()` 4오버로드 → Hook. ASM: `new java.util.Date()`(무인자)와 메서드 참조 indy 핸들(`LocalTime::now`, `Date::new` 등) → Hook.
  - 사전 필터(spec §7.1): `makeRaw()`로 만든 변환기를 감싼 `ClassFileTransformer`가 클래스 바이트에 UTF8 상수 `java/time/`·`currentTimeMillis`·`java/util/Date`·`java/util/Calendar` 중 하나도 없으면 `null`(무변환)을 돌려준다.
  - OFFSET: premain에서 `T`(= `clock.zone` 기준 `now + lead_ms` 뒤 처음 오는 `target`) → `OFFSET = T − clock.lead_ms − now`(Python `clock_offset_ms`와 같은 값), Hook 반환은 무인자 계열 `Clock.offset(Clock.systemDefaultZone(), OFFSET)`, `now(ZoneId)`·`Clock.system(zone)`은 인자 존 유지 + 같은 OFFSET.
  - 신호: 설치 시 `BBTG_AGENT clock action=shift offset_ms=<n> target=<ISO-8601> fire_real_ms=<epoch ms>`, 첫 치환 호출 1회 `BBTG_AGENT clock first_read class=<FQN>`(호출자 클래스 — `StackWalker.getInstance(RETAIN_CLASS_REFERENCE)`), ready 줄 `clock=yes`.
  - 바뀌지 않는 것(selftest로 고정): `System.nanoTime`, `Thread.sleep`, JDK·라이브러리 클래스, 범위 밖 클래스.
  - `ClockScenario.java`: 스파이크 `ClockApp` 14변형(`lt ltz ldt instant zdt millis calendar date clock-stored methodref dateref inner nested` = 범위 안 13 + `realhelper` = 범위 밖 1)을 인자로 받아 `JOB FIRED at=<shifted>`·`TIMEOUT`을 찍고, `nanoTime`·`sleep` 경과·범위 밖 헬퍼 시각도 `RESULT`로 낸다. 각 변형 10초 안 종료.
- [ ] **Step 1: 실패 테스트(run-scheduled-job selftest, JDK17)** — 14변형을 병렬(**최대 4 고정** — F-I2, 스위트 시한 `SUITE_TIMEOUTS` 안) 실행(`clock.target`을 현재 + 2분, `clock.lead_ms=2000`):
  - `REQ-537a: 13 in-scope clock variants fire within lead+2s`(변형별 이름 포함 1검사), `REQ-537a: out-of-scope helper not shifted (realhelper TIMEOUT)`, `REQ-537a: nanoTime/sleep unchanged under shift`, `REQ-537a: now(ZoneId) keeps zone, adds same offset`.
  - `REQ-537a: OFFSET/fire_real_ms equal clock_parity_cases.txt rows (Java)`.
  - `REQ-537a: clock shift signal line format + fire_real_ms = premain + lead_ms (±200ms)`, `REQ-537c: first_read line once with caller class`, `REQ-537c: no in-scope time read → no first_read line`.
  - `REQ-537a: constant-pool prefilter skips classes without time constants (transformed set excludes them)`.
  - `REQ-537b: shift lives only in the process — second JVM without agent sees real time`.
  - `REQ-552b: clock + cron sites in one cfg (v2) both applied; ready clock=yes`.
  - 4b `AgentScenario`와 Task 9 `CronScenario` 회귀 PASS **(green before and after)**.
- [ ] **Step 2: red 확인** — J17 `python3 tests/run_selftests.py --skill run-scheduled-job`.
- [ ] **Step 3: 구현.**
- [ ] **Step 4: green** — 스위트 소요 기록(`SUITE_TIMEOUTS["run-scheduled-job"]`이 실측 × 1.5 미만이면 갱신·보고), `python3 tests/run_tests.py` 기존 PASS.
- [ ] **Step 5: Commit** — `feat(forms-4c): agent clock shift for app-scope time reads (MemberSubstitution + ASM, prefilter)`

---

### Task 11: `ScheduledLauncher` F9 상주 실행 — opus

**REQ-IDs:** REQ-534a·b·c, REQ-537a·c, REQ-542a, REQ-552b

**Files:**
- Modify: `skills/generate-scheduled-tests/templates/ScheduledLauncher.java`(`buildArgs` 179~201행 placeholder, `startNonBoot` 566행~ `fireAt`·clock, `serializeAgent` 434행 v2, `agentSignal` 489행, `coexistingCrons`·`parseCoexistingItem`·`guardCoexisting` 112~170행, `awaitEffect` 756행 clock 문구), `skills/generate-scheduled-tests/selftest_support/NonBootProbe.java`
- Test: `skills/generate-scheduled-tests/selftest.py`

**Interfaces:**
- Consumes: Task 4 정적 함수, Task 5 v2 골든 문자열, Task 10 신호 형식.
- Produces(Java):
  - placeholder(spec §6.3): `${FIRE_CRON_UNIX}` → `oneShotUnixCron(fireAt, zone)`, `${FIRE_TIME}` → `fireTime(fireAt, zone, granularity)`(entry `clock.granularity`), 기존 `${FIRE_CRON}`·`${FIRE_CRON_QUARTZ}`·`${FIRE_INITIAL_DELAY}` 유지. `fireAt` 규칙: 넷 중 하나라도 있으면 정한다 — `${FIRE_CRON_UNIX}`와 분 단위 `${FIRE_TIME}`은 `ceilToMinute(now + fire_lead_s)`, 나머지는 `now + fire_lead_s`. 한 엔트리에 서로 다른 단위가 섞이면 `IllegalArgumentException("mixed fire placeholder units (minute and second) in one entry")`.
  - clock(`agent.clock != null`): 준비 시한 안에 `BBTG_AGENT clock action=shift … fire_real_ms=<n>` 줄을 읽어 `fireAt = Instant.ofEpochMilli(n)`; 없으면 `AssertionError("clock shift not effective: agent shift signal missing")`. "ready too close" 검사는 이 `fireAt`에 그대로 적용(R-4). 효과 대기 시한이 지났고 효과 0이면 로그에 `BBTG_AGENT clock first_read`가 없을 때 `AssertionError("clock shift not effective: no app-scope time read (scope=<scope 쉼표 목록>)")`, 있으면 4b `resident effect not observed …` 문구. 첫 효과가 `[fireAt − 1s, fireAt + 30s]` 밖이면 `AssertionError("clock shift fired outside window (fireAt=<fireAt>, observed=<firstEffectAt>)")`.
  - `serializeAgent`: R-1 v2 규칙(Python과 같은 바이트), `--bbtg.agent.period-ms`는 `FIRE_ACTIONS` 사이트에, `--bbtg.agent.fire=<siteId>`는 `*_suppress` → `*_fire`. `agentSignal`: 대상 사이트의 실제 action으로 `"BBTG_AGENT applied site=" + id + " action=" + action`(Review Focus 1).
  - 가드: `cohabitants[].neutralized_by == "agent"`인 동거는 `guardCoexisting` 입력에서 뺀다. `coexistingCrons`는 batch-map `cron_dialect` `unix`·`cron4j`(5필드)를 받아 `CronEval.nextFire(…, dialect)`로 계산, sys prop `test.scheduled.coexisting-crons` 항목은 필드 5개면 `unix`(형식 오류 문구에 "5, 6 또는 7"), 6 → spring, 7 → quartz.
  - 창: `awaitEffect`의 `window ≤ observe.window_s` 검사 불변(분 단위 엔트리는 탐지기가 `fire_lead_s + 90`, `clock.hardcoded`는 `max(30, ceil(lead_eff/1000)+30)`을 기록).
  - **suppress 미적용 fail fast(S-I6)**: agent를 붙인 실행에서 `role == "cohabitant"`인 `suppress`·`*_suppress` 사이트가 준비 판정 시점(+ `READY_MARGIN_S`)까지 `BBTG_AGENT applied site=<id>` 줄을 내지 않으면 정지 후 `AssertionError("agent suppress not applied: <site id>")`(동거가 원래 주기로 돌아 대상 관측을 오염시키는 것을 막는다). cron4j suppress는 `schedule` 진입에서, cron-utils suppress는 첫 ttn 호출에서 적용 줄이 나온다.
- [ ] **Step 1: 실패 테스트(가짜 docker, 4b `_resident`·`NonBootProbe` 방식)**
  - `REQ-534a: ${FIRE_CRON_UNIX} substituted with m h d M * at ceilToMinute(now+lead)`, `REQ-534c: ${FIRE_TIME} HH:mm (minute) / HH:mm:ss (second)`, `REQ-534a: mixed placeholder units → IllegalArgumentException`, `REQ-534a: fireAt() returns the minute boundary; assertFiredWithin range [fireAt-1s, fireAt+30s]`.
  - `REQ-534b: Java agentSignal uses the site action (cronutils_fire)`, `REQ-552b: Java serializeAgent v2 equals Python goldens ①②③; v1 4b goldens unchanged`.
  - `REQ-537a: clock fireAt = fire_real_ms and ready-too-close check applies with default lead`(Review Focus 5 — 가짜 로그 `fire_real_ms`가 준비 + 3초 → ready-too-close AssertionError, 준비 + 30초 → 통과).
  - `REQ-537c: no shift line within readiness → 'clock shift not effective: agent shift signal missing'`, `REQ-537c: effect timeout without first_read → 'clock shift not effective: no app-scope time read (scope=com.example.hr)'`, `REQ-537c: effect timeout with first_read → resident effect not observed`, `REQ-537a: effect outside window → 'clock shift fired outside window (fireAt=…, observed=…)'`.
  - `REQ-542a: guard skips cohabitants neutralized_by agent`, `REQ-542a: guard evaluates unix/cron4j cohabitant crons (5 fields)`, `REQ-542a: coexisting-crons sys prop 5-field item → unix`.
  - `REQ-552b: agent cfg v2 written/mounted/deleted like v1 (all exit paths)`.
  - `REQ-534c: clock fake log fire_real_ms = ready + 41s, effect at fireAt+5s → within window (observe.window_s 71)`(F-I4).
  - `REQ-542a: cohabitant suppress site without applied line by readiness → 'agent suppress not applied: <site id>'`, `REQ-542a: all suppress sites applied → passes`(S-I6).
  - 4b 기존 검사 전부 PASS **(green before and after)**.
- [ ] **Step 2~4**: red → 구현 → green(J17 `python3 tests/run_selftests.py --skill generate-scheduled-tests`).
- [ ] **Step 5: Commit** — `feat(forms-4c): ScheduledLauncher F9 placeholders, minute-boundary fireAt and clock-shift verdicts`

---

### Task 12: 1회 실행형 경로 — 템플릿 이동 + `BatchLauncher.launchPlainMain` + run-batch-job 스키마·누수 + 프로브(§8) — opus

**REQ-IDs:** REQ-534d, REQ-540a(역전파), REQ-595a, REQ-525(1회 실행형 프로브)

**Files:**
- Move: `skills/generate-scheduled-tests/templates/{TestSchema,SchemaDb}.java` → `skills/common_lib/java_templates/`(git mv)
- Modify(참조 전수 — 경로 지향 grep으로 재확인(S-I8): `grep -rn "generate-scheduled-tests.*\(TestSchema\|SchemaDb\)\|\"generate-scheduled-tests\", \"\(TestSchema\|SchemaDb\)\"\|templates/\(TestSchema\|SchemaDb\)" skills tests commands docs README.md README.en.md`): `skills/generate-scheduled-tests/SKILL.md:34`, `skills/generate-listener-tests/SKILL.md:163`, **`skills/generate-listener-tests/selftest.py:35`(`MANIFEST`의 `("generate-scheduled-tests", "SchemaDb")`·`("generate-scheduled-tests", "TestSchema")` → 새 위치)**, **README KO/EN 디렉터리 트리 주석(`README.md:55`·`README.en.md:57` — `templates/: … TestSchema 등` 문구를 `common_lib/java_templates/`로)**, `tests/e2e/dbjob/README.md`(경로를 참조하는 줄이 있을 때만 — 2026-10-24 현재 클래스 이름만 있어 변경 없음), `skills/generate-dbjob-tests/SKILL.md:196`, `skills/generate-dbjob-tests/selftest.py:31·75`, `skills/generate-scheduled-tests/selftest.py`(59·168·201·**450**·685행 템플릿 디렉터리 — 450행은 `SchemaDb`를 `TEMPLATES`에서 읽는 별도 루프), `skills/run-scheduled-job/selftest.py:471-472`, `skills/common_lib/selftest.py:1135`, `tests/e2e/listener/run_e2e.py`(SUPPORT_CLASSES 복사 원본), `tests/e2e/forms/run_e2e.py:1440`, `tests/e2e/scheduled/run_e2e.py`·`tests/e2e/dbjob/run_e2e.py`(있으면), 고정 예제(`examples/**`)의 사본은 내용이 같으므로 고치지 않는다
- Modify: `skills/generate-batch-tests/templates/BatchLauncher.java`, `skills/run-batch-job/cli.py`(1회 실행형 수집·sys props·누수 검사), `skills/run-batch-job/probe_forms.py`(`_probe_one` 283행·`judge` 80행 1회 실행형 분기), `skills/common_lib/run_resources.py`(공통 함수 추출), `skills/run-scheduled-job/cli.py`(추출 함수 사용 — 동작 불변)
- Test: `skills/run-batch-job/selftest.py`(BatchLauncher Java 블록 ≈272행 확장, 가짜 docker), `skills/run-scheduled-job/selftest.py`(추출 회귀)

**Interfaces:**
- Produces:
  - `BatchLauncher.launchPlainMain(String tid, String entryStem, TestSchema schema, Map<String,String> overrides, Duration timeout)`(R-5): batch-map(`test.batch.batch-map-dir`/`<entryStem>.json`)·`runtime.json`(`test.batch.runtime-json`)을 읽어 `launch.runtime_main.main`을 `batch` 서비스로 1회 실행. 역할 재정의: `db_url` → `schema.containerJdbcUrl()`(schema가 null인데 batch-map에 DB effects가 있으면 `IllegalStateException`), `db_user`·`db_password` → runtime.json `container_db`, `base_url` → `http://wiremock:8080/t/<tid>`. via 전달은 4b와 같음(`jvm_sysprop` → `JAVA_TOOL_OPTIONS`, `env` → `-e`, `overlay_file` → `writeOverlay` 마운트). `overrides` 인자는 batch-map `overrides[]` 키만 허용(밖이면 `IllegalArgumentException("unknown override key …")`, DB 키면 거부). 시한 `timeout > 10분`이면 `IllegalArgumentException`, 초과 시 기존 `launch`와 같은 강제 종료 + `dockerRemove` + `markLeak` 경로 + 실행 기록 `TIMEOUT`(4a 형식). 반환 `Result`.
  - run-batch-job: 대상 = `forms.is_terminating_nonboot`(F2 + 1회 실행형 F9). 1회 실행형 map이 있으면 `run_resources.schema_sys_props(...)`(run-scheduled-job `build_scheduled_sys_props` 325~328행의 `test.schema.*`·`test.db.admin.*`를 추출한 공통 함수 — 관리자 자격은 env, 4b 규칙)·`-Dtest.batch.batch-map-dir`·`-Dtest.batch.runtime-json`을 넘기고, 스키마 레지스트리(`<run dir>/schemas.txt`)·종료 후 `leaked_schemas` 검사를 run-scheduled-job과 같은 방식으로 수행(잔존 시 exit 4).
  - 프로브(spec §8.4): 1회 실행형은 `bbtg.tid=` 인자를 붙이지 않고 `job_launch_args` = `[main]`으로 1회 실행, 판정 `verified = (probe 스키마의 effects 쓰기 테이블 행 수 합 ≥ 1 if DB 쓰기 effects) or (/t/<probe-tid>/ 요청 ≥ 1 if base_url)` — effects 종류에 맞는 쪽만 요구, 클래스 로딩 오류면 False. 실패 사유 `override_unverified: one_shot overrides did not take effect`. 레지스트리(flock)·`entries[<이름>].verified` 규칙은 4a·4b 그대로.
- [ ] **Step 1: 실패 테스트**
  - run-batch-job(JVM, 가짜 docker): `REQ-534d: launchPlainMain argv — batch service, main FQN, schema JDBC URL role, /t/<tid> base url, overlay mount`, `REQ-534d: launchPlainMain timeout > 10min → IllegalArgumentException`, `REQ-534d: launchPlainMain timeout → destroy + docker rm + run record TIMEOUT forced`, `REQ-595a: launchPlainMain leak path calls markLeak`, `REQ-534d: unknown/DB override key → IllegalArgumentException`, `REQ-534d: schema null with DB effects → IllegalStateException`, `REQ-534d: run record EXITED with exit code 2`.
  - run-batch-job(Python): `REQ-540a: one_shot map → test.schema.* sys props + registry; F2-only project unchanged argv`, `REQ-595a: leaked test schema after run → exit 4`, `REQ-534d: probe one_shot without bbtg.tid arg; verified by schema writes`, `REQ-534d: probe one_shot HTTP-only verified by /t/<tid>/ requests`, `REQ-534d: probe 0 writes and 0 requests → override_unverified: one_shot overrides did not take effect`.
  - run-scheduled-job: `REQ-540a: schema_sys_props extraction keeps scheduled sys props byte-identical` **(green before and after)**.
  - 템플릿 이동: generate-scheduled-tests·generate-dbjob-tests·generate-listener-tests·run-scheduled-job·common_lib selftest가 새 경로로 컴파일·비교 PASS(기존 검사 이름 그대로) **(green before and after)**.
- [ ] **Step 2~4**: red → 구현 → green(J17 `--skill run-batch-job`·`--skill run-scheduled-job`·`--skill generate-scheduled-tests`·`--skill generate-dbjob-tests`·**`--skill generate-listener-tests`**·`--skill common_lib`, `python3 tests/run_tests.py`, `python3 tests/e2e/listener/run_e2e.py --self-check`, `python3 tests/e2e/forms/run_e2e.py --self-check`).
- [ ] **Step 5: Commit** — `feat(forms-4c): one-shot F9 launch with per-test schema, probe and shared schema templates`

---

### Task 13: prepare-test-env 게이트를 탐지 결과로 + F9 `scheduled`/`batch` 서비스(§3.1·§8.1)

**REQ-IDs:** REQ-526(4c 확장), REQ-534d, REQ-594

**Files:**
- Modify: `skills/prepare-test-env/cli.py`(`nonboot` 1144행·`nonboot_resident` 1156행·서비스 결정 1647~1653행, inspect-batch 모듈 경로 로드 `_load_inspect_modules` 1239행 방식으로 `detect_cron_main` 로드)
- Test: `skills/prepare-test-env/selftest.py`, 하네스 `prepare-test-env(jcm-*)`, 골든 `prepare-test-env(forms-golden)`

**Interfaces:**
- Produces: `nonboot()` 게이트 = runtime ∈ {spring, plain} 이고 (`forms.nonboot_signals_present(root, runtime)` **또는** `detect_cron_main.rows(project)`가 비어 있지 않음 — `project`는 이미 만든 `scan_project` 결과). `nonboot_resident()` = 기존 신호 판정 **또는** `lifecycle == "resident"` F9 행. 서비스: `batch` = `batch_present`(F2) **또는** `lifecycle == "terminating"` F9 행, `scheduled` = `nonboot_resident()`. `runtime["services"]`는 4b 규칙대로(상주형이 있을 때만 키 — F2 전용 4a 앱 불변), 1회 실행형만 있는 앱도 `runtime["services"] = ["batch"]`를 쓴다. `batch.schema_init.provision_required`는 F2(`batch_present`)일 때만. batch-map 파일을 읽지 않는다(파이프라인 순서 prepare → analyze 유지).
- [ ] **Step 1: 실패 테스트** — `REQ-526a: signal-less hand-rolled app → scheduled service`, `REQ-526a: signal-less hand-rolled-config app → scheduled service`, `REQ-534d: signal-less one-shot app → batch service only, runtime.services=[batch]`, `REQ-526a: cron-utils app (signal present) → scheduled`, `REQ-526c: tests/forms-static/plain-java prepare-test-env output unchanged` **(green before and after)**, `REQ-526c: 4a/4b fixtures golden unchanged` **(green before and after)**. 이 task가 `detect_cron_main`을 prepare-test-env에 처음 로드한다(F-I7 — Task 8은 jar 게이트라 로드하지 않음).
- [ ] **Step 2~4**: red → 구현 → green(`--skill prepare-test-env`, `python3 tests/run_tests.py` — `prepare-test-env(jcm-*)` PASS, 골든 diff 0).
- [ ] **Step 5: Commit** — `feat(forms-4c): gate non-Boot env on F9 detection rows and render scheduled/batch services`

---

### Task 14: 하류 소비자 — `entry_point`·선택자 + plan-tests `build_cron_main_plan`(양 모드·§9 표)

**REQ-IDs:** REQ-505b, REQ-534, REQ-536d, REQ-537, REQ-533c(취지)

**Files:**
- Modify: `skills/common_lib/entry_point.py`(`load_batch_map` 132행 `cron_main` 분기, `CRON_SELECTOR_RE` 92행 옆, `EntryPoint.kind`·`StartMethod.role` 어휘 주석 30·35행), `skills/plan-tests/cli.py`(`build_scheduled_plan` 2192행 앞·`--entry-kind batch` 경로 2584행 앞 분기, `_batch_focal` 1247행, `build_cron_main_plan` 신설), `skills/dependency-map/cli.py`(라벨 1310·1404행에 `cron_main`), `skills/derive-test-data/cli.py`(선택자 577·592·599·788행), `skills/scan-test-assets/cli.py`(1604·1629~1634행), `commands/create.md`(선택자 표기)
- Test: `skills/common_lib/selftest.py`, `skills/plan-tests/selftest.py`, `skills/dependency-map/selftest.py`, `skills/derive-test-data/selftest.py`, `skills/scan-test-assets/selftest.py`, 하네스 Task 2 `plan-tests(jcm-*)`·`dependency-map(jcm-os-export)`·`derive-test-data(jcm-cu-settle)`

**Interfaces:**
- Produces:
  - `load_batch_map` `cron_main`: `StartMethod(start_method.class, start_method.method, role)` — role 상주형 `resident`, 1회 실행형 `runner`. 저장 `file_stem`·`pascal_name` 우선.
  - 선택자 `cron <main FQN>#<method>@<k>`(derive-test-data·scan-test-assets·dependency-map 문서, 잘못된 형식 → `'--entry 형식: "cron <main FQN>#<method>@<k>" (예: cron com.example.cu.ReportMain#settle@1)'`).
  - plan-tests: `build_cron_main_plan(bm, mode) -> (cases, note)`. 분기: `--entry-kind scheduled`에서 `bm.kind == "cron_main"`이면 `lifecycle == "resident"`만, `--entry-kind batch`에서는 `lifecycle == "terminating"`만; 어긋나면 stderr `cron_main lifecycle <x> not plannable with --entry-kind <y>` + exit 2. `_batch_focal`은 1회 실행형 `cron_main`이면 `(start_method 파일, method)`.
  - 케이스(spec §11): 상주형 `cronProperty_<m>`(externalized cron), `cronAgent_<m>`(hardcoded cron), `clockProperty_<m>`, `clockShift_<m>`, 실패 `failureContinues_<m>`·`failureStops_<m>`·`failureControl_<m>`(spec §9 표 + R-6·R-7); 1회 실행형 `oneShot_<m>`(exit 0 + 효과), `oneShotFailure_<m>`(표식 → exit 코드·롤백). 공통 `expected`: `trigger_path`, `min_effects`, `window_s`, `override_args`(재정의 — placeholder 문자열 그대로) 또는 `agent`(`{action, period_ms}`)·`clock`(`{target, scope, lead_eff}`), 1회 실행형 `exit_code`(기대 코드)·`isolation`. 실패: `marker_table`·`attempt_table`(4b `_MARKER_TABLE_RX`·`_ERROR_TABLE_RX` 1941~1942행 재사용, 시도 테이블이 없으면 대상 효과 테이블), cron 라이브러리 `override_args`에 `--bbtg.agent.period-ms=2000`, `failureContinues_` = 실패 뒤 `3 × period` 동안 시도 ≥ 1, `failureStops_`(cron-utils propagates) = `3 × period` 추가 0 + `expect_exit_nonzero`, hand_rolled propagates `failureStops_` = 1회 발화 후 컨테이너 종료·종료 코드 ≠ 0. `cronAgent_`·`clockShift_`는 증가분 ≥ 1만(REQ-533c 취지). notes: hand_rolled caught → `failure continuation not observable for hand_rolled caught loop`, `unknown` → `failure case not generated: exception handling unknown`, externalized cron(R-6) → `failure continuation not observable for externalized <scheduler> entry (fires once)`.
- [ ] **Step 1: 실패 테스트**
  - common_lib: `REQ-505b: cron_main resident → StartMethod(role=resident); one_shot → role=runner; stored file_stem/pascal_name`, `REQ-505b: CRON_SELECTOR_RE accepts 'a.B#m@0', rejects 'a.B#m'`.
  - plan-tests: `REQ-505b: cron_main resident cases per trigger.kind (cronProperty/cronAgent/clockProperty/clockShift)`, `REQ-534d: one_shot batch-mode cases oneShot/oneShotFailure + exit_code/isolation`, `REQ-505b: lifecycle/mode mismatch → exit 2 + message`(두 방향), `REQ-536d: §9 rows — cron4j caught continues, cron-utils caught continues, cron-utils propagates stops, hand_rolled propagates stops, one_shot failure`, `REQ-536d: hand_rolled caught → notes, no failure case`, `REQ-536d: unknown → notes`, `REQ-536d: externalized cron → notes (R-6)`, `REQ-533c: cronAgent_/clockShift_ assert increase ≥ 1 only`, `REQ-505b: _batch_focal returns start_method for one_shot`.
  - dependency-map·derive-test-data·scan-test-assets: 각 `REQ-505b: cron_main …` 양성 1개 + `REQ-505b: cron selector with @k parsed`(derive·scan), `REQ-505b: stored pascal_name used for test class lookup`(scan, 4인자 check).
- [ ] **Step 2~4**: red → 구현 → green(각 스위트, `python3 tests/run_tests.py` — Task 14 소유 하네스 PASS).
- [ ] **Step 5: Commit** — `feat(forms-4c): downstream skills and plan-tests handle cron_main (both modes, failure table)`

---

### Task 15: check-test-code R-F4 시계 이동 + BB3 `launchPlainMain` + troubleshoot-failures 4c 분류

**REQ-IDs:** REQ-552b, REQ-553, REQ-537c

**Files:**
- Modify: `skills/check-test-code/cli.py`(`analyze_forms_4b_rules` 1146행 R-F4 확장, `_BB_LAUNCH` 951행), `skills/troubleshoot-failures/cli.py`(`DIAGNOSTIC_RULES` 30행~)
- Test: `skills/check-test-code/selftest.py`, `skills/troubleshoot-failures/selftest.py`, 하네스 `check-test-code(rf4-clock-*)`

**Interfaces:**
- Produces:
  - R-F4 확장: 기존 `bbtg-agent` 문자열 리터럴 검사에 더해, 테스트 소스의 문자열 리터럴이 `clock.`·`bbtg.clock`으로 시작하는 키(`"--bbtg.clock…"`, `"bbtg.clock.scope"`, `"clock.target="` 등)나 `bbtg-agent-cfg` 경로를 담으면 `[R-F4] 테스트 소스가 시계 이동 설정(clock.*·bbtg.clock*)을 직접 다룹니다: "<리터럴 80자>" — agent 설정·시계 이동 설정은 ScheduledLauncher 전용입니다 (REQ-552b)`. 4b가 허용한 토큰 `--bbtg.agent.period-ms=`·`--bbtg.agent.fire=`는 계속 허용.
  - BB3: `_BB_LAUNCH = re.compile(r'BatchLauncher\.(launch|launchPlainMain)\s*\(')` — 둘 다 Duration 인자·10분 상한(문구의 메서드 이름은 실제 호출 이름).
  - BB2·BB4(S-I2): `launchPlainMain`을 부르는 테스트의 BB2(관측 단언)는 `BatchMeta` 대신 **업무 테이블(테스트 스키마) 조회 결과 또는 WireMock 요청 수(`/t/<tid>/` count)를 assert 인자로 쓰면 통과**(HTTP 전용 1회 실행형 허용). BB4(전역·테이블 잠금 `@ResourceLock` 요구)는 batch-map `isolation.mode == "db_per_test"`이면 요구하지 않는다(테스트별 스키마라 공유 자원이 없음); `isolation.mode == "none"`(DB effects 없음)이고 base URL이 `/t/<tid>/`로 격리되면 마찬가지로 요구하지 않는다.
  - troubleshoot 규칙(spec §13 문구 → bucket): `clock shift not effective` → `CLOCK_SHIFT_NOT_EFFECTIVE`, bucket `환경`(힌트: `clock.scope`·탐지 `clock read outside app scope` 확인, 리플렉션·`MethodHandle` 조회 시각은 치환하지 않음), `clock shift fired outside window` → `CLOCK_SHIFT_OUTSIDE_WINDOW`, `시한 초과`(폴링 간격·`--fire-lead`), `mixed fire placeholder units` → `환경`, `one_shot overrides did not take effect` → `OVERRIDE_NOT_EFFECTIVE` 규칙 패턴에 추가(기존 범주). `diagnostic_buckets`는 기존 방식.
- [ ] **Step 1: 실패 테스트** — check-test-code `REQ-552b: R-F4 clock key literal → violation`, `REQ-552b: R-F4 clean clock test (startResident only) → no violation`, `REQ-552b: R-F4 still allows --bbtg.agent.period-ms/--bbtg.agent.fire tokens`, `REQ-534d: BB3 launchPlainMain without Duration → violation`, `REQ-534d: BB3 launchPlainMain 11 minutes → violation`, `REQ-534d: valid DB one-shot test (schema query assert, db_per_test, no lock) → no BB2/BB4`, `REQ-534d: valid HTTP-only one-shot test (WireMock count assert) → no BB2/BB4`, `REQ-534d: one-shot test asserting only exit code → BB2 violation`; troubleshoot `REQ-553a: classification of each 4c message`(spec §13 문구 4개 이상 — `clock shift not effective: no app-scope time read (scope=x)`, `clock shift not effective: agent shift signal missing`, `clock shift fired outside window (fireAt=a, observed=b)`, `override_unverified: one_shot overrides did not take effect`), `REQ-537c: clock shift not effective bucket = 환경`.
- [ ] **Step 2~4**: red → 구현 → green(두 스위트, `python3 tests/run_tests.py` — `check-test-code(rf4-clock-*)` PASS, 기존 `rf4-*` 그대로).
- [ ] **Step 5: Commit** — `feat(forms-4c): R-F4 clock-shift ownership, BB3 for launchPlainMain, 4c failure classification`

---

### Task 16: 생성 지시서·라우팅 문서(SKILL.md·commands·docs/batch-forms.md) + lint 0건

**REQ-IDs:** REQ-550, REQ-551, REQ-580a, REQ-537(§7.2 단언 금지 규칙)

**Files:**
- Modify: `skills/generate-scheduled-tests/SKILL.md`(forms 절 안 새 절 "## 4c: 순수 Java `main` 크론(F9, 상주형)" — 사전 단계(`--build-agent`·`--cron-main`), 생성 규칙(케이스 이름 §11, `startResident` + `assertFiredWithin`, placeholder는 런처가 치환·테스트가 값을 만들지 않음, agent·시계 이동은 런처가 처리해 테스트가 언급하지 않음, `--bbtg.agent.period-ms=2000` 토큰은 실패 케이스만), 테스트 패턴(cronProperty·cronAgent·clockProperty·clockShift·failureContinues·failureStops·failureControl 발췌), 신규 절 **"시계 이동 테스트 — 단언 금지 항목"**(앱이 쓴 시각 컬럼을 실제 시각과 비교하지 않는다, 효과 행 수·값만), 실패 분류), `skills/generate-batch-tests/SKILL.md`(forms 절 "4c: 1회 실행형 F9" — `TestSchema.create(tid)`(DB effects 있을 때)·setup SQL을 그 스키마에·`BatchLauncher.launchPlainMain(tid, "<file_stem>", schema, Map.of(), Duration.ofMinutes(5))`·종료 코드 + 스키마 효과 + WireMock 요청 수 단언, `BATCH_` 메타 미사용, 지원 클래스 표에 `skills/common_lib/java_templates/`), `skills/inspect-batch/SKILL.md`(`--cron-main`, F9 판정 표·사유), `skills/run-scheduled-job/SKILL.md`·`skills/run-batch-job/SKILL.md`(F9 라우팅, 1회 실행형 스키마 sys props·누수, `--probe-forms` 대상), `skills/check-test-code/SKILL.md`(R-F4 시계 이동, BB3), `skills/troubleshoot-failures/SKILL.md`(4c 문구), `skills/derive-test-data/SKILL.md`·`skills/scan-test-assets/SKILL.md`(cron 선택자), `commands/create.md`·`commands/run.md`(라우팅 표 4c 행: `cron_main` resident → `generate-scheduled-tests` 4c 절·`*ScheduledBlackBoxTest`, terminating → `generate-batch-tests` 4c 절·`*BatchBlackBoxTest`), `docs/batch-forms.md`(F9 worked example: 레지스트리 `per_entry` → 탐지기 → agent 액션·clock → 실행기 → fixture → E2E)
- Test: lint `[]`×3, `python3 tests/e2e/forms/run_e2e.py --self-check`, E2E-F12의 라우팅 단언(수치 단언은 Task 18 전까지 red 허용)

- [ ] **Step 1**: 문서 작성(forms 절 안에 lint 토큰 FQN을 쓰지 않는다 — Global Constraints).
- [ ] **Step 2**: lint 세 줄 `[]`, `--self-check` 통과, 문서 grep 단언(S-I10 — 결과 수를 보고서에 기록): `grep -c "시계 이동 테스트 — 단언 금지 항목" skills/generate-scheduled-tests/SKILL.md` = 1, `grep -c "launchPlainMain" skills/generate-batch-tests/SKILL.md` ≥ 1, `grep -c -- "--cron-main" skills/inspect-batch/SKILL.md` ≥ 1, `grep -c "cron_main" commands/create.md`·`commands/run.md` 각 ≥ 1, `grep -c "clock shift not effective" skills/troubleshoot-failures/SKILL.md` ≥ 1, `grep -c "common_lib/java_templates" skills/generate-batch-tests/SKILL.md`·`skills/generate-scheduled-tests/SKILL.md` 각 ≥ 1. forms 절 안 FQN 신호 토큰 0은 lint `scan_forms`가 고정한다.
- [ ] **Step 3: Commit** — `docs(forms-4c): F9 generation patterns, routing and forms guide`

---

### Task 17: 고정 산출물 `examples/forms/f9/*` + E2E-F9·F11 green

**REQ-IDs:** REQ-516, 534, 536d, 537, 540, 542, 552b, 571, 595, 596

**Files:**
- Create: `examples/forms/f9/{cron-utils,cron4j,hand-rolled,hand-rolled-config,one-shot}/`(4b `examples/forms/f8`과 같은 구조 — `docker/**`(prepare-test-env 산출)와 `src/test/**`(생성 테스트·SQL·지원 클래스 사본)만. batch-map·test-plan은 고정하지 않고 E2E-F11이 재생성해 대조). `hand-rolled`에 진단 `ClockNotEffectiveDiagnosticTest`(태그 `diagnostic`, `startResident(tid, "hr-main-close-diag", …)`).
- Modify: 필요 시 제품 코드(재현 테스트 먼저 — superpowers `systematic-debugging`)

- [ ] **Step 1**: 4b Task 17 절차대로 fixture 사본에서 Pre-Step → `inspect-batch --list`·`--cron-main` → `plan-tests` → SKILL.md 4c 절을 따라 테스트·SQL 작성 → `check-test-code --profile scheduled|batch` 통과. 지원 클래스는 현재 템플릿에서 복사(`support_drift` 0).
- [ ] **Step 2**: J17 `python3 tests/e2e/forms/run_e2e.py --case E2E-F9-CU`부터 앱별(`-C4J`·`-HR`·`-HRC`·`-OS`·`-STATIC`)로 하나씩, 마지막에 `--case E2E-F9`(직렬, 시작 전 `docker ps`). 실패는 원인을 찾아 재현 selftest를 먼저 쓰고 고친다(전체 스위트를 반복 실행하지 않는다). 케이스 소요를 기록(앱별).
- [ ] **Step 3**: `--case E2E-F11`, `--case E2E-F1` green.
- [ ] **Step 4**: 누수 확인 — `docker ps -a --filter label=bbtg.run=<RUN_ID>` 0, `--filter label=bbtg.probe.run=<RUN_ID>` 0, `docker compose ls`에 `bbtg-e2e-f9-*-<RUN_ID>` 0, 이름 `bbtg-e2e-f9-*-<RUN_ID>-*` 독립 관측 컨테이너 0, `docker/bbtg-agent-cfg/T<RUN_ID>*`(독립 관측 `T<RUN_ID>obs*` 포함)·`docker/bbtg-overlay/T<RUN_ID>*` 0, MySQL `SHOW DATABASES LIKE '%\_T<RUN_ID>%'` 0.
- [ ] **Step 5: Commit** — `test(forms-4c): frozen F9 examples; E2E-F9/F11 green`

---

### Task 18: 문서·버전·수치 + 최종 직렬 회귀 + 매트릭스 45/45

**REQ-IDs:** REQ-570, 571, 580a, 590~596 + 4c 대상 전부(매트릭스)

**Files:**
- Modify: `README.md`·`README.en.md`(지원 표 F9 행 `supported(4c)` — 트리거 수단·격리 모드(`db_per_test`)·한계: Maven 단일 모듈·MySQL/MariaDB, 분 단위 방언 최대 59초 + lead 대기, 시계 이동은 앱 범위 클래스만·폴링 간격 < 비교 창, cron4j 2.2.5·cron-utils 9.2.1(R-2에 따라 9.2.0), cron4j `scheduleFile` 미지원, `CronExpression` 루프 unknown; agent 설명에 cron 액션·시계 치환; fixture 표에 **첫 칸이 정확히 `java-cron-main`**인 행 1개(하위 앱 7개는 둘째 칸 괄호) — "15개 fixture" 문구 → 16; 수치), `.claude-plugin/plugin.json` `1.8.0`, `tests/expected_counts.py`(`HARNESS_CASES` = 실측, `SELFTEST_SUITES = 21`, `PLUGIN_VERSION = "1.8.0"`, `SKILLS = 29`), `.github/workflows/ci.yml` 주석 수치, `tests/e2e/forms/run_e2e.py` `CASE_BUDGET["f9"]`(실측 × 1.5, 10초 올림), 요구사항명세 매트릭스(4c 행 수용 테스트 칸 = 실제 통과 이름, Status 🟢, `Coverage: 45/45`, `Coverage(4c)` 줄 + 근거), spec `docs/superpowers/specs/2026-10-24-batch-forms-4c-design.md` §18 정오표(Ruling **R-1~R-11** + spec §3.2·§5.3 예시의 `lead_ms`(3000) → `30000`(R-4) + E2E-F9 앱별 분할·`--fire-lead 10`(F-I3) + cron-utils 9.2.0 제외 여부(R-2) + 구현 중 발견)
- [ ] **Step 1**: 문서·수치 갱신 → `--case E2E-F12` green.
- [ ] **Step 2: 최종 회귀(직렬, J17)**: `python3 tests/run_tests.py` → `python3 tests/run_selftests.py` → `python3 -m compileall -q skills tests` → lint `[]`×3 → `python3 tests/forms_golden.py --compare inspect`·`--compare env` → forms `--all`(≤ 1800초 단언 유지 — 넘으면 spec §12.2대로 그룹 분할(예: 4a·4b 케이스 / F9 케이스) 판정을 spec §18에 기록하고 컨트롤러 판단) → forms `--regression` → batch `--all` → scheduled `--all` → listener `--all`(≤ 2700초) → dbjob `--all`. 각 RUN_ID 누수 0(컨테이너·프로브 라벨·compose 프로젝트·agent cfg·overlay·테스트 스키마).
- [ ] **Step 3**: 매트릭스 갱신 — 각 green REQ가 실제 통과 테스트 이름(selftest `check` 이름, 하네스 id, E2E 로그 라벨)과 대응하는지 대조, 4a·4b 행 유지.
- [ ] **Step 4: Commit** — `docs(forms-4c): README F9 support, version 1.8.0, matrix 45/45`

---

## Self-Review

1. **Spec coverage(§ → task)**: §1 목표·범위 → T1·T6·T17·T18; §1.4 이월 → T3; §2 결정 D1 → T3·T6, D2 → T11·T12·T13·T14, D3 → T5·T9, D4 → T5·T10, D5 → T6, D6 → T12, D7 → T4·T11, D8 → T6(R-8); §3.1 → T3(술어·annotate·signal_patterns)·T13(탐지 결과 게이트); §3.2 → T6; §3.3 → T14(entry_point·선택자)·T6(`--cron-main`·`--list`·`FLAG_BY_KIND`); §3.4 → T2(E2E-F12 단언·제외 상수)·T18(README 행); §3.5 → T3; §4.1 → T6(plain)·T7(spring); §4.2 → T6; §4.3 → T6·T8(버전); §5.1 → T9; §5.2 → T5·T11(serializeAgent); §5.3 → T5·T9·T11(3중 parity); §5.4 → T8(+T0 R-2); §5.5 → T9·T10·T11; §6.1·6.2 → T6; §6.3 → T4·T6·T11; §6.4 → T6; §7.1 → T10; §7.2 → T6(scope·D8)·T16(SKILL 절); §7.3 → T5(Python)·T10(Java)·T11(fireAt); §7.4 → T10(selftest)·T2/T17(E2E 독립 관측); §7.5 → T15; §7.6 → T11·T15; §8.1 → T12·T13·T15(BB3); §8.2 → T6·T12; §8.3 → 요구사항 반영됨(`d2d5c85`)·T2/T17 E2E 단언; §8.4 → T12; §9 → T14(+R-6·R-7)·T6(`exception_handling`); §10 → T6; §11 → T14; §12.1 → T1; §12.2 → T2·T17; §12.3 → 각 task selftest; §13 → T6·T11·T12·T14·T15; §14 → T16·T18; §15 → 반영됨, 매트릭스 T18; §16 위험 → R-1~R-8·Review Focus; §17 → 해당 없음(리뷰 기록).
2. **Placeholder scan**: "TBD"·"적절히"·"필요하면 추가" 없음. 미정 값은 Ruling(R-1~R-8)으로 확정했고, 수치(`HARNESS_CASES`·`CASE_BUDGET["f9"]`)는 실측을 확정 주체(Task 2·18)와 함께 명시했다. 생성 테스트 코드(예제)는 LLM 생성 단계 산출물이라 계획에 코드를 싣지 않고 SKILL.md 지시서(T16)와 E2E 단언(T2)이 계약이다(4a·4b와 같음). 하네스 줄 번호는 하드코딩하지 않고 소스에서 계산한다(T2).
3. **Type consistency**: 엔트리 이름·`file_stem`·`pascal_name`·선택자 규칙은 Global Constraints 한 곳. agent 액션 집합·문자 집합 정규식·`CRONUTILS_FIRE_LEAD_MS`는 T5 Python 상수가 정본이고 T9가 Java 원문 대조로 같음을 단언한다. v2 직렬화 골든 ①②③은 T5 리터럴을 T9(parse)·T11(serializeAgent)이 재사용한다(3중 parity). OFFSET은 `clock_parity_cases.txt` 한 표를 Python(T5)·Java(T10)가 읽는다. 분 경계 발화값은 `cron_parity_cases.txt` `FIRE|` 행을 Python·Java(T4)가 읽는다. 실패 문구는 spec §13 그대로이며 T11 Interfaces 한 곳에서 T15가 읽는다. `launchPlainMain` 서명은 R-5 한 곳. `exit_code.mapping` 표기는 Global Constraints 한 곳. cronutils 사이트 id(식 판별자)는 Task 5 정의를 Task 9·11이 쓴다.
4. **Review Focus**: 5줄 모두 소유 task에 테스트 이름으로 배정했다(T5·T11, T3, T6, T9, T6·T11).

## Execution Handoff

사용자 위임(2026-10-24): subagent-driven(superpowers `subagent-driven-development`). 구현자 `general-purpose`(T6·T9·T10·T11·T12는 opus), task마다 spec-compliance 리뷰를 먼저, 그다음 코드 품질 리뷰 `pr-review-toolkit:code-reviewer`(변이 시험 필수). E2E까지 완료 후 보고하고, PR·머지는 따로 묻는다.

## 부록 A. 계획 리뷰 1라운드 반영 (2026-10-24, 컨트롤러 판정)

F = Claude(`design-doc-reviewer`, claude-fable-5-1), S = Claude Sonnet(Gemini 슬롯 대체 — `agy gemini-4-argon-high`·`gemini-3.8-flash-high`가 116KB 계획에서 10분 시한에 끝나지 않았고 `kiro glm-5`는 월 한도 소진), G = GPT 슬롯(`kiro gpt-5.6-sol` 실패 후 `kiro gpt-5.6-terra`).

| 지적 | 판정 | 반영 |
|---|---|---|
| F-I1, S-I1 `FIXTURES_4B`가 골든의 Boot 제외 분기로 떨어져 4b 필드를 비교하지 않음·진입점 플래그 없음 | 수용 | Task 0 셋째 제외 분류(빈 제외, `strip_entry`·`excluded_present`·`db_job` 분기), `FLAG_BY_KIND`에 `executor_task`·`resident_loop`, 비공허 게이트(agent·readiness·injection.mode 존재) |
| F-I2, S-I4 `run_selftests.py` 스위트당 일률 120초 시한 | 수용 | Task 0 스위트별 소요 기록, Task 9 `SUITE_TIMEOUTS`(run-scheduled-job·generate-scheduled-tests = 실측 × 1.5, 최소 300) + CI 시한 일치, race 100회·병렬 4 상한, "300초 시한 표" 문구 정정 |
| F-I3 E2E-F9 단일 케이스의 소요·부분 실행 | 수용(Ruling) | 앱별 케이스 `f9-cu`·`f9-c4j`·`f9-hr`·`f9-hrc`·`f9-os`·`f9-static`, `--fire-lead 10`, Task 2 예상 소요 표, Task 18 `--all` ≤ 1800초 유지 + 초과 시 그룹 분할 판정 기록, JUnit 병렬 off 유지 |
| F-I4 `clock.hardcoded` 관측 창이 큰 `lead_eff`를 못 덮음 | 수용 | Task 6 `observe.window_s = max(WINDOW_S, ceil(lead_eff/1000)+30)` + selftest(40000 → 71), Task 11 가짜 로그 ready+41s 창 안 검사 |
| F-I5 생성 스레드 안 잡히지 않는 루프를 `propagates`로 오판 | 수용 | R-7 둘째 조건(main 스레드에서 경계 없이 실행될 때만), Task 6 selftest |
| F-I6 범위 밖 시각 fixture가 jar가 아님·불투명 시각 소스 규칙 없음 | 수용 | R-9, Task 6 비 JDK `<X>.now()/current*()` 규칙 + 불투명 X selftest |
| F-I7 Task 8이 Task 13 소유의 탐지 로드에 기대는 순서 문제 | 수용 | Task 8 `cron_libs`는 classpath jar 존재로 게이트(탐지 의존 없음) — 탐지 로드는 Task 13 |
| F-I8 f9 작업공간 기구 모호 | 수용 | Task 2 `EXTRA_WORKSPACES`, 작업공간 없는 f9 키의 `NEEDS_WS` 제외, 앱별 `REQ-571a` 존재 로그 |
| F-I9, S-I8 템플릿 이동 참조 누락 | 수용 | Task 12 `generate-listener-tests/selftest.py:35`, README KO/EN 트리 주석, `generate-scheduled-tests/selftest.py:450`, `tests/e2e/dbjob/README.md`(경로 참조 시만), 경로 지향 grep, green 목록에 generate-listener-tests |
| F-I10, S-I5 `exit_code` 표기·`generator`·BB7 관계 불명 | 수용 | Global Constraints 표기 규칙(리터럴 0·정상 반환 → success, 그 밖 `System.exit(<n>)`, 리터럴 1이 없을 때만 uncaught), `generator` 없음 → BB7 비대상, Task 1·2·6·14 정렬 |
| F-I11 번호 없는 이탈 | 수용 | R-10(Java 검사 위치), R-11(E2E-F11 다섯 앱), Task 18 정오표 = R-1~R-11 + spec §3.2·§5.3 예시 lead_ms → 30000 + 구현 중 발견 |
| F-I12 커밋 트레일러 모델명 | 기각 | 이 세션의 attribution 지시가 정확히 `Claude Opus 5.5` + 세션 URL이며 계획 값과 같다 |
| S-I2 `launchPlainMain` 테스트의 BB2·BB4 | 수용 | Task 15 BB2(스키마 조회 또는 WireMock 요청 수 단언 인정)·BB4(`db_per_test`면 잠금 불요) + selftest 3종(DB 유효·HTTP 전용 유효·무효) |
| S-I3 공용 헬퍼 같은 줄 식 2개의 사이트 id 충돌 | 수용 | Task 5 cronutils id에 `@<8-hex sha1(정규화 expr)>`, `plan()` id 기준 중복 제거, Task 9 `AgentConfig` id 중복 거부 + 두 사이트가 plan·serialize·Java parse·applied 줄까지 살아남는 selftest |
| S-I6 동거 expr 출처·suppress 미적용 감지 없음 | 수용 | Task 5 동거 expr = 리터럴/파일 값/`source.default`, 못 풀면 Task 6이 `coexisting_conflict:`(겹침)·`cohabitants_uncontrolled`, Task 11 `agent suppress not applied: <site id>` fail fast + selftest |
| S-I7 E2E 독립 실행 컨테이너 라벨·정리 | 수용 | Task 2 `docker run --rm --label bbtg.run=<RUN_ID> --name bbtg-e2e-f9-<app>-<RUN_ID>-<n>`, cfg `T<RUN_ID>obs<n>`, `finally` id 정리, `--self-check` 라벨 정적 검사 |
| S-I9 `rf4-clock` 하네스 호출 모호 | 수용 | Task 2 명시적 `_rf_ctc(..., java_file=, internal_pkg=)` 호출, invalid는 `[R-F4]`만 |
| S-I10 회귀 가드 검사의 red 요구 모순·단일 진입 경로·문서 검사 | 수용 | Global Constraints "(green before and after)" 표기와 각 task 표시, Task 3 `cli.py ≈325` 단일 진입 `apply_blocking` 검사, Task 16 문서 grep 단언 |
| S-I11 람다·메서드 참조 작업의 start_method·`in_lambda` | 수용 | Task 6 규칙(등록 메서드 클래스 + `run`, 람다 본문 effects, `in_lambda`는 등록 호출 기준) + selftest |
| S-I12 unix·cron4j 일·요일 동시 제한 의미론 | 수용 | Task 4 OR(vixie) 구현 + parity 행, Task 9 실제 cron-utils UNIX·cron4j `SchedulingPattern` 대조, 불일치 조합은 `CronUnsupported` |
| G-I1 F9가 `forms.py`에 없음 | 기각 | Task 3이 구현하는 내용 — 계획 결함이 아니다 |
| G-I2 cron-utils 9.2.0이 `~/.m2`에 없음 | 기각(이미 반영) | R-2 폴백 유지, 다운로드 실패 시 Task 0이 제외하고 Task 18이 정오표·README에 기록함을 R-2에 명시 |
