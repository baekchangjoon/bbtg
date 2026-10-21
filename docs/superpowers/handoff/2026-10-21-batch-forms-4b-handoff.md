# 배치 실행 형태 확장 4b 인수인계 (2026-10-21)

> 새 세션이 4b(즉시 실행 수단 + F3·F5·F7·F8 + 비 Boot 상주형 기동 판정)를 시작하는 데 필요한 것만 모았다. 4a 결과·결정·후속 과제·작업 방식·환경 함정을 담는다.

## 1. 현재 상태

| 차수 | 브랜치 (origin에 push됨) | 상태 |
|---|---|---|
| 1차 배치 | `worktree-batch-blackbox-support` | 완료 |
| 2차 스케줄 | `worktree-batch-scheduled-support` | 완료 |
| 3a 리스너 | `worktree-batch-listener-support` | 완료 |
| 3b DB 잡 | `worktree-batch-dbjob-support` (HEAD `493f5c4`) | 완료 |
| **4a 형태 확장(F2·F6a)** | **`batch-forms-expansion`** (HEAD `35d989b`, 3b 위 64커밋) | **완료, PR·머지 보류(사용자 결정)** |

- **main 머지:** main에는 1차~4a 중 아무것도 머지되지 않았다. 브랜치는 차례로 쌓여 있다. PR 생성·머지는 반드시 사용자에게 묻는다.
- **worktree:** 4a는 기존 worktree `.claude/worktrees/batch-dbjob-support`의 브랜치를 `batch-forms-expansion`으로 바꿔 진행했다.
- **4b 브랜치:** 4b는 `batch-forms-expansion` 위에 새 worktree와 새 브랜치를 만들어 쌓는다. 권장 이름은 `batch-forms-4b`이고, 이 브랜치에서 진행한다.
- **plugin 버전:** 1.6.0. 하네스 90케이스, selftest 21스위트, 스킬 29개.

## 2. 문서 (정본)

- **요구사항명세(4차 전체):** `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`.
  - REQ-501~596이고, 매트릭스에 **"단계" 열(4a/4b/4c)**이 있다.
  - 4a 34/34 green.
  - 4b 대상은 아래 §4에 있다.
- **4a design spec:** `docs/superpowers/specs/2026-10-20-batch-forms-4a-design.md`.
  - §18 정오표 E-0~E-21에 구현 중 바뀐 결정이 모두 있다. 4b spec을 쓰기 전에 반드시 읽는다.
- **4a 계획:** `docs/superpowers/plans/2026-10-20-batch-forms-4a.md`. 부록 A(모호성 판정 30건), B(계획 리뷰 반영), C(사전 점검 21건).
- **형태 추가 가이드:** `docs/batch-forms.md`. 레지스트리 → 런타임 어댑터 → 탐지기 → 컨테이너화 → 생성 패턴 → 실행기 → fixture → E2E 순서다.
- **SDD 기록(gitignore):** `.superpowers/sdd/2026-10-20-batch-forms-4a/`. 4a worktree 안에 있다.
  - `progress.md`(ledger, 모든 Ruling)
  - `final-review.md`(최종 리뷰와 4b 후속 목록)
  - task별 brief·report·review
- **업로드:** Drive `Markdown/bbtg/`, Evernote `bbtg` 노트북.
  - 4a spec `b993379a-…`
  - 계획 `468702f9-…`
  - 요구사항명세 `884fdb1d-…`
  - 가이드 `34cdd63c-…`

## 3. 4a에서 확정된 구조 (4b가 그대로 쓴다)

- **런타임 어댑터 `skills/common_lib/runtime_adapters/`**
  - `boot3`·`spring6`·`plain_java17`, `registry.classify`, `entry_main`, `classpath_strategy`, `compose_entrypoint`, lint를 둔다.
  - 런타임은 앱 단위이고 `main`은 진입점 단위다.
  - 비 Boot 엔트리포인트는 `java -cp /bbtg-overlay:<cp>`이고, `main` FQN은 앱 인자의 첫 번째 값이다.
- **동점 해소(E-21)**
  - 어떤 `main`이 `SpringApplication.run`을 부르면 앱은 boot이고, 보조 비 Boot `main`은 경고로만 남긴다.
  - 한 `main`이 Boot와 XML 컨텍스트로 분기하는 경우만 진짜 충돌이며, `runtime_unknown:`이 된다.
- **형태 레지스트리 `skills/common_lib/forms.py`**
  - `FORMS`(F1·F1r·F2·F4·F6a·F6b·F6c), `annotate`, `check_reason`.
  - 닫힌 사유 집합 `REASON_PREFIXES_FORMS`는 3b `REASON_PREFIXES`와 서로소다. `coexisting_conflict:`는 3b 접두를 재사용한다.
  - ext(3a·3b) 판정은 절대 바꾸지 않는다.
- **설정 출처 `common_lib/config_sources.py`**
  - 출처: `@PropertySource`, XML placeholder, `System.getProperty`, classpath `Properties.load`, fs/원격 → `config_source_dynamic:`.
  - overlay는 원본 키를 모두 유지하고, ISO-8859-1로 읽고, `Properties.store` 규칙으로 이스케이프한다. BMP 밖 문자는 서로게이트 쌍으로 쓴다.
- **컨테이너화(`prepare-test-env` + `render_plain.py`)**
  - 비 Boot `batch` 서비스는 `internal: true`인 `bbtg-sandbox` 네트워크에만 붙는다. DB와 WireMock은 두 네트워크에 모두 붙는다.
  - classpath는 실행 jar 4조건(shade/assembly + Main-Class + spring.handlers + jdeps `-include`)을 확인하고, 실패하면 `copy-dependencies`로 폴백한다.
  - 4a 범위는 Maven만이다. Gradle → `build_unsupported:`, MySQL/MariaDB 외 → `dialect_unsupported:`.
- **설정 주입**
  - `-D`는 `JAVA_TOOL_OPTIONS`에 병합하되, **값은 환경변수로만 넘기고 argv에 싣지 않는다**(E-20).
  - 실행기가 `-Dtest.batch.forms=required` 표식을 붙이고, env가 없으면 `BatchLauncher`가 즉시 실패한다.
  - 비밀 마스킹은 키 패턴, override 역할(role), 실제 값 리터럴(4자 이상) 세 가지 기준이다.
- **실효 프로브 `run-batch-job --probe-forms`(`probe_forms.py`, F2 생성 전 필수)**
  - 샌드박스 + nonce 스키마 + 프로브 전용 계정(MYSQL_PWD env, SQL은 stdin)을 쓴다.
  - 판정: `IDENTIFYING='Y'` 상관 행, `/t/PROBE-<nonce>-<n>/` WireMock 접두, 클래스 오류 시 1회 폴백.
  - 종료 코드: 0/1/3/4/130.
  - 라벨은 `bbtg.probe`·`bbtg.probe.run`이며 `bbtg.run`이 아니다.
  - jar 신선도는 내용 다이제스트(엔트리명+CRC32+크기, 타임스탬프 무시)로 판단하고 값은 `jar_sha256`에 둔다. `classpath_strategy`가 다르면 stale이다.
- **상주형 실행 `ScheduledLauncher.startResident(tid, entryStem, schema, target, extraArgs)` + `awaitEffect`**
  - 기동 직전에 기준값을 잰다.
  - 실패 메시지는 세 가지다: "SUT exited before effect", "resident effect not observed within W_R", "override not effective".
  - WireMock 효과는 메서드+경로 접미사로 거른다(E-17).
  - window는 `observe.window_s` 이하, `--spring.datasource.url`은 중복 금지.
  - 정지는 `docker stop -t 10` → `rm`이고, 결과를 `forced`·`leak`으로 기록한다.
- **검사·분류**
  - check-test-code R-F1: 런처마다 try-with-resources를 쓰거나, finally 안에서 직접 stop/close 해야 한다.
  - R-F2: `removeOverlay`를 finally 또는 `@AfterEach` 안에서 직접 호출해야 한다.
  - `[SQL1]`: 따옴표로 감싼 `${KEY}` 금지. batch/scheduled는 `?`로 바인딩한다.
  - troubleshoot-failures: 형태별 분류와 `diagnostic_buckets`.
- **E2E:** `tests/e2e/forms/run_e2e.py`
  - 케이스 F1·F2·F6·F11·F12·F13.
  - 하위 단계 타임아웃 = `max(30, BUDGET - elapsed)`. 케이스별 예산은 INFO 로그만 남긴다. 누수 게이트는 `label=bbtg.probe`까지 조회한다.

## 4. 4b 범위 (요구사항 "단계"에 4b가 들어간 항목)

**전체가 4b인 항목**

| REQ | 내용 |
|---|---|
| REQ-511 | F3 Quartz(Spring 비 Boot) 탐지. `SCHED_NAME` 기록 포함 |
| REQ-512 | F5 순수 Java Quartz 탐지. `quartz.properties` |
| REQ-514 | F7 Boot Timer·Executor·`TaskScheduler` 탐지 |
| REQ-515 | F8 순수 Java Timer·Executor 탐지 |
| REQ-520 | 비 Boot **상주형** 기동과 준비 판정. 준비 신호 우선순위, 고정 유예 금지, `readiness_unknown:`, hang 시 스레드 덤프 |
| REQ-531 | Quartz F3·F5 트리거. JDBC nudge를 `SCHED_NAME` 포함 세 값으로 정확히 1행 갱신, 공유 JobStore 음성, RAM 즉시 실행 |
| REQ-533 | Timer·Executor F7·F8 트리거. 하드코딩 주기는 즉시 실행하고, 원래 주기 오염 방지 |

**일부 항목만 4b인 REQ**
- REQ-504: (d2) `quartz.properties`, (e2) `System.getenv`.
- REQ-505: kind `executor_task`, 비 Boot `quartz_job`.
- REQ-521: `jvm_sysprop → overlay_file` 폴백.
- REQ-524: (b) `env` 주입.
- REQ-525: (b) 스케줄 재정의 실효.
- REQ-536: 작업 실패 관측(Quartz `JobExecutionException`, Executor·Timer 예외). 4b·4c에 걸친다.
- REQ-541: 비 Boot 상주형 외부 호출 격리와 (b) 하드코딩 → WireMock lock.
- REQ-552: (b) 즉시 실행 수단 해제 검사.
- REQ-571: 형태별 예제(F3·F5·F7·F8).

**4c에 남기는 것:** F9(REQ-516·534·537), 시계 이동.

## 5. 4b 설계에서 정할 것 (요구사항 부록 B)

1. **B-1 즉시 실행 수단(핵심 결정)**
   - 후보 가: SUT JVM에 붙는 Java agent가 `Timer`·`ScheduledExecutorService`·Quartz `Scheduler` 등록을 가로채 명령으로 즉시 실행한다.
   - 후보 나: Spring 런타임은 기존 2차 `BbtgOverrideConfig` 방식을 확장한다.
   - 후보 다: 둘을 병행한다.
   - 결정에 영향을 주는 사실: agent는 `JAVA_TOOL_OPTIONS`로 붙일 수 있다. JaCoCo가 같은 경로로 이미 붙어 있으므로 병합 규칙을 정해야 한다. 가로챌 API 목록은 버전 어댑터로 관리한다(REQ-581).
   - 사용자 확인이 필요한 질문: 테스트 시 SUT JVM에 agent를 붙이는 것이 "운영과의 차이"로 받아들여지는가?
2. **B-5 준비 신호:** 로그 마커 설정 방식(batch-map 직접 편집 vs `inspect-batch` 옵션), 기본 유예와 시한.
3. **B-8 동거 무력화 능력표**
   - spring: 빈 후처리기 주입이 가능한지.
   - plain: agent가 필요한지.
   - 이 표가 plain 형태 중 생성 가능한 비율을 결정한다. 무력화할 수 없고 효과가 겹치면 `coexisting_conflict:`로 미지원 처리한다(4a 원칙과 같음).
4. **비 Boot 상주형 컨테이너화:** 4a의 `batch` 서비스는 종료형이다. 상주형 비 Boot는 `scheduled`류 서비스를 비 Boot로 렌더링해야 하며, 역시 샌드박스에 붙인다.

## 6. 4a 최종 리뷰가 4b로 넘긴 후속 과제 (`final-review.md` 원문 참조)

- **확장성:** kind·runtime 하드코딩을 정리해야 한다. 4b 형태 추가가 "레지스트리·어댑터·탐지기만"으로 끝나지 않는 지점이다.
  - `run-batch-job/cli.py`, `probe_forms.py`
  - `prepare-test-env/cli.py`의 `batch.present` 게이트
  - `inspect-batch/cli.py`
  - `forms.RESIDENT_KINDS`, `plan-tests SCHEDULED_KINDS`
- **F6a 외부 URL override 강제:** 지금은 생성 지시서 R5에만 있다. F6a(Boot)는 샌드박스 밖이므로, 지시서를 어기면 실제 외부 호출이 나간다.
- **프로브 정리 레지스트리(`probe-resources/`):** 읽는 곳이 없다. SIGKILL 뒤 남은 계정·스키마가 보고되지 않는다.
- **`--probe-forms`의 YAML 원문 검사:** `sandbox_yaml_errors`를 함께 돌리지 않는다.
- **`unsupported_test_errors` 클래스명 대조 범위(N3):** 범위가 좁다. 식별자가 아닌 Job id나 경로형 선택자를 놓친다.
- **F9 동점 패턴 목록:** `Spring6Adapter`와 별개로 관리하고 있어 둘이 어긋날 수 있다(drift).
- **`container_url`:** `jdbc:mysql:loadbalance://…` 같은 비표준 URL을 원래 값 그대로 돌려준다. `unsupported`로 처리하는 편이 낫다.
- **compose 비밀번호 불일치:** compose의 비밀번호 기본값 `app_pass`와 runtime.json의 `container_db.password`(null)가 맞지 않는다.
- **lint 대상:** `troubleshoot-failures/cli.py`에 형태 신호가 있다. lint 대상을 넓힐지 검토한다.
- **shade 프로파일 stale:** shade 프로파일로 프로브한 뒤 기본 프로파일로 다시 패키징하면 항상 stale(exit 3)이 된다. 빌드 시각을 넣는 플러그인을 쓰는 앱도 같다. 문서화하거나 프로파일을 반영한다.
- **`markLeak` summary 증가:** 기록 없는 tid에 `markLeak`을 부르면 summary의 `runs`가 늘어난다.
- **기타**
  - `TaskScheduler.schedule` 핸드오프는 4b F7에 속한다.
  - MySQL 9·MariaDB 11에서는 측정하지 않았다(MYSQL_PWD deprecated).
  - unsupported 건너뛰기는 plan-tests에만 있다.
  - rmtree의 `onerror`는 Python 3.12에서 deprecated다.
  - 공용 selftest에 flaky가 있다(mysql echo-stub 120s 타임아웃).
- **3a 리스너 `--all`:** 2524초로 한도 2700초에 6% 여유뿐이다. 늘어난 시간은 L16(774초)이고, 그 절반이 1차 배치 회귀 안에서 run_tests/run_selftests를 다시 도는 시간이다. 4b가 selftest를 늘리면 다시 넘을 가능성이 높으므로, L16 반복 실행을 줄이는 구조 개선을 먼저 검토한다(4b 회귀 게이트 전).

## 7. 작업 방식 (1~4a에서 굳어진 것)

- **사용자 위임 방식:** "추천대로 진행하고 E2E까지 완료한 후 알려줘". 결정은 권장안으로 내리고 ledger에 `Ruling:` 줄로 남긴다. PR·머지·push는 묻는다.
- **절차:**
  1. brainstorming → 요구사항명세 역전파
  2. design spec + 3-벤더 리뷰
  3. writing-plans + 3-벤더 리뷰
  4. SDD 사전 점검
  5. task별 구현 → 리뷰 → 수정
  6. E2E green
  7. 최종 전체 리뷰 → 수정 웨이브 1회 → 범위 재리뷰
  8. 보고
- **3-벤더 리뷰 명령**
  - GPT: `~/.claude/bin/doc-review-external.sh kiro gpt-5.6-terra <abs> <repo>`
  - Gemini 슬롯: `agy gemini-3.8-flash-high`. 큰 문서에서는 10분 타임아웃으로 JSON이 나오지 않는 일이 잦아 `kiro glm-5`로 직접 대체했다.
  - Claude: `design-doc-reviewer`(sonnet).
- **서브에이전트:** 구현자는 `general-purpose`(복잡한 task는 opus), 리뷰어는 `pr-review-toolkit:code-reviewer`.
  - 리뷰어에게 **변이(mutation) 시험을 반드시 요구한다.** 4a에서 테스트가 실패할 수 없는 단언이 반복해서 발견됐다.
  - 구현자에게는 재현 테스트를 먼저 쓰고 red를 확인하게 한다.
- **계약 파일 재사용:** 4a 워크스페이스의 `implementer-contract.md`, `reviewer-contract.md`를 4b 워크스페이스로 복사해 경로만 고친다.
- **ledger 추가:** 4a 워크스페이스의 `scripts/ledger4a.py`와 같은 방식이다. 줄을 파일로 쓴 뒤 python으로 append한다. heredoc과 변수가 섞인 명령은 worktree 가드에 걸린다.

## 8. 환경 함정

- **JDK17 접두:** `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH"`
- **테스트 순서:** `tests/run_tests.py`를 먼저 돌리고 그다음 `tests/run_selftests.py`. `--skill`은 값 하나만 받는다.
- **worktree 가드:** `git -C`, 계산된 경로, 복잡한 파이프 명령을 거부한다. 리터럴 경로로 단순하게 쓴다.
- **E2E:** 반드시 직렬로 돌린다. 시작 전에 `docker ps`로 다른 세션의 컨테이너와 포트를 확인하고, 남의 컨테이너는 절대 건드리지 않는다. 정리는 RUN_ID 라벨과 compose 프로젝트 범위로만 한다. `docker system prune`이나 넓은 `pkill`은 쓰지 않는다.
- **정본 회귀 소요 시간(2026-10-21):** listener 2524s, scheduled 991~1064s, batch 1056~1104s, dbjob 850s, forms 203~211s.
- **CommandLineJobRunner:** Spring Batch 5.1에서 없는 Job 이름은 실제로 exit 1이다(2가 아니다).
- **커밋 trailer:**
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
  `Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU` (새 세션에서는 그 세션 값으로 바꾼다)

## 9. 새 세션 시작 순서

1. **문서 읽기:** 이 문서 → 요구사항명세(4b 행) → 4a spec §18 정오표 → `docs/batch-forms.md` → `final-review.md` 후속 목록.
2. **worktree 생성:** `batch-forms-expansion` 위에 `batch-forms-4b` worktree와 브랜치를 만든다.
3. **brainstorming 질문:** §5의 B-1(즉시 실행 수단)부터 사용자에게 묻는다. agent 방식을 받아들이는지가 핵심이다.
4. **문서 작성:** 4b design spec과 3-벤더 리뷰 → 요구사항명세 역전파 → 계획과 3-벤더 리뷰 → SDD.
