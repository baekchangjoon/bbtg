# 배치 실행 형태 확장 4d — 빌드 도구·Java/Spring 버전·멀티 모듈 확장 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg 배치 파이프라인(F1~F9)이 Maven·Gradle·Ant·Eclipse(빌드 도구 없음) 프로젝트, Maven·Gradle 멀티 모듈과 비표준 소스 루트, Java 8·11·17·21, Spring 5.3/Boot 2.7/Batch 4.3과 Spring 6/Boot 3/Batch 5를 "탐지 → 판정 → 컨테이너화 → 생성 → 실행 → 결과 판정"의 4c와 같은 단언으로 지원한다. 4d가 끝나면 요구사항 매트릭스가 대상 기준 60/60 green이다.

**Architecture:** `batch-forms-4c`(`83d12c4`, 1.8.0) 위 `batch-forms-4d` 브랜치.
- 빌드 축: 신규 `common_lib/build_adapters/`(maven·gradle·ant·eclipse + registry, D2·D10). 런타임 어댑터(boot·spring·plain)와 별개 축이며 `package_command`는 패키징 의도(`boot_fat_jar`|`plain_jar`)만 낸다(§3.2).
- 레이아웃: 신규 `common_lib/source_layout.py`(`Module`·`Layout`, D3)가 모듈·소스/리소스/테스트 루트·출력 디렉터리를 정하고 배치 파이프라인의 `src/main/java` 하드코딩을 대체한다(§5.6).
- Java 수준: 신규 `common_lib/java_level.py`(판정 정규화·LTS 이미지·금지 토큰 표)와 `common_lib/toolchain.py`(빌드 JDK/도구 JDK 분리, D4·D5·§6.4). agent는 `--release 8`.
- 버전 관문: `runtime_adapters/versions.py`(Boot·Spring 메이저) + `Boot2Adapter`·`Spring5Adapter`(D6). Batch 4 메타 방언은 런타임에 컬럼으로 판정(D7).
- Ant·Eclipse: `build_adapters/{ant_model,eclipse_model}.py` 정적 해석 + `common_lib/junit_runner.py`(javac + JUnit Platform Console Standalone, §8.2). 테스트 루트 `bbtg-test/java`.
- 지원 클래스 템플릿 **26개(override 6 포함)** + 신규 `J8`·`J8Http` + **agent 소스 9개**를 Java 8 문법으로 변환(§8.1). 실측: `skills/generate-*/templates/*.java` 18 + `templates/override/io/bbtg/override/*.java` 6 + `common_lib/java_templates/*.java` 2 = 26, `skills/run-scheduled-job/agent/src/**/*.java` 9.
- E2E: 신규 `tests/e2e/variants/run_e2e.py`(E2E-V1~V8)가 batch·scheduled 하네스 `--fixture`, forms 하네스 `--fixture-map`을 재사용(D12). **fixture 10종**(`springboot2-batch`·`springboot2-scheduled`·`spring5-batch-plain`·`spring5-quartz-plain`·`gradle-batch-plain`·`gradle-java-executor`·`multimodule`·`multimodule-gradle`·`legacy-ant`·`legacy-eclipse`)은 `tests/variants/`, 고정 산출물은 `examples/variants/`. 기대 red 케이스의 정본은 `tests/expected_red.py`(R-19).

**Tech Stack:** Python 3.9+(스킬·하네스), Java 8~21(템플릿은 `--release 8`), ByteBuddy 1.14.19, JUnit Jupiter 5.10.2 + junit-platform-console-standalone 1.10.2, Spring Framework 5.3.39·6.1.14, Spring Batch 4.3.10·5.1.1, Spring Boot 2.7.18·3.x, Quartz 2.3.2, cron4j 2.2.5, mysql-connector-j 8.0.33(fixture)·8.3.0(test lib), mariadb-java-client 3.3.3, WireMock 3.5.4(17+)·wiremock-jre8-standalone 2.35.2(8·11), RestAssured 5.4.0, Apache Maven 3.9.9, **Gradle 9.5.1(호스트 PATH — Ruling R-1)**, Apache Ant 1.10.15(하네스 전용 다운로드), Docker compose v2, 이미지 `eclipse-temurin:{8,11,17,21}-jre`, MySQL 8.

**Spec:** `docs/superpowers/specs/2026-11-14-batch-forms-4d-design.md`(binding, §17 3-벤더 리뷰 반영본 — 본문 `R-n`·`R-Fn` 표식은 이미 반영된 수정). 선행 계약: 4a·4b·4c spec.
**요구사항명세:** `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md` — "요구사항 역전파 (4d spec, 2026-11-14)" 절 반영됨(`ec0456f`·`60c1ff7`·`9b0d770`). 4d 대상 REQ(분모 15): REQ-585~589, REQ-597~606(Must 14 + Should 1[REQ-605]). 회귀 REQ-590~596 재확인.

## Global Constraints

- **worktree**: `/Users/changjoonbaek/workspace_claude-code/bbtg/.claude/worktrees/batch-forms-4d`, 브랜치 `batch-forms-4d`. 모든 명령은 이 디렉터리에서 평범한 형태(`git` 그대로, `git -C` 금지)로 실행한다. **worktree 가드는 복잡한 파이프·변수로 계산한 경로·`$(…)` 치환이 든 셸 명령을 거부한다** — 그런 처리는 scratchpad 또는 `.superpowers/sdd/2026-11-14-batch-forms-4d/`(gitignore)의 Python/셸 **스크립트 파일**로 만들어 실행한다(한글 줄이 있으면 `# -*- coding: utf-8 -*-`). zsh에서 `echo =====`는 `=`-확장 오류를 내므로 구분선은 `echo '-----'`로 쓴다.
- **JDK(호스트 실측 2026-11-14, `ls`로 다시 확인)**: 기본 `java`는 jenv 11.0.20이다. 경로: J8 = `/Library/Java/JavaVirtualMachines/temurin-8.jdk/Contents/Home`, J11 = `/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-11.0.20/Contents/Home`, J17 = `/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home`(forms 하네스 `JAVA_HOME_CANDIDATE`와 같음; `corretto-17.0.12`도 있으며 둘 다 가능), J21 = `/Users/changjoonbaek/Library/Java/JavaVirtualMachines/jdk-21.0.11+10/Contents/Home`. Java 단계는 앞에 `JAVA_HOME=<J17> PATH="$JAVA_HOME/bin:$PATH"`를 붙인다(이하 **J17 접두**; J8·J21도 같은 꼴). JDK 8 selftest는 `BBTG_JDK8_HOME`(기본 J8), Java 21 E2E는 `BBTG_BUILD_JAVA_HOME`·`BBTG_TOOL_JAVA_HOME`=J21.
- **호스트 빌드 도구**: `mvn` 3.9.9(`/opt/homebrew/bin/mvn`), `gradle` **9.5.1**(`/opt/homebrew/bin/gradle`), **`ant` 없음** — Ant E2E는 하네스가 Apache Ant 1.10.15를 `~/.cache/bbtg/ant/`에 받아 sha512를 대조한다(spec D11·§15). 제품 코드는 Ant를 받지 않는다. Docker 이미지: `eclipse-temurin:8-jre`·`17-jre` 있음, `11-jre`·`21-jre`는 Task 0이 pull(실패면 명시적 FAIL).
- **~/.m2 확보(Task 0)**: spring-context 5.3.39·spring-batch-core 4.3.10·spring-boot-starter-parent 2.7.18(있음)·junit-platform-console-standalone 1.10.2(없음)·wiremock-jre8-standalone 2.35.2·mariadb-java-client 3.3.3·quartz 2.3.2·byte-buddy 1.14.19(있음). 구현자는 첫 사용 전 `ls ~/.m2/repository/<group path>/<artifact>/<ver>`로 다시 확인한다.
- **회귀 실행 순서**: `python3 tests/run_tests.py` **먼저**, 그다음 `python3 tests/run_selftests.py`(J17 접두). `--skill`·`--fixture`는 값 하나.
- **기준선(HEAD `9b0d770` = 4c `83d12c4` + 문서)**: `run_tests.py` 161/161, `run_selftests.py` 21/21, lint 세 줄 `[]`, plugin 1.8.0, 스킬 29개. Task 0이 스위트별 수치·소요를 `baseline.md`에 다시 기록한다. 모든 task 뒤 각 스위트는 기준선 이상, 실패 0, 새 SKIP 0(JDK 8 SKIP은 `BBTG_JDK8_HOME`이 없을 때만 허용되며 최종 회귀는 JDK 8 있는 이 호스트에서 돈다).
- **최종 수치(Task 24 확정)**: `run_tests.py` = 161 + 4d 하네스 케이스(Task 2 목록, 실제 수는 Task 2 보고서와 Task 24가 확정), `run_selftests.py` **21/21(새 스위트 없음 — Ruling R-3)**, `python3 -m compileall -q skills tests` 0, 스킬 29개, plugin **1.9.0**, lint 네 줄 `[]`(`missing_targets`·`scan_runtime`·`scan_forms`·신규 `scan_build`).
- **Python 3.9 문법**: `from __future__ import annotations` 아래에서만 `list[str]`·`X | None` 어노테이션, `match` 금지, `Path.is_relative_to` 금지(3.9 OK지만 `relative_to` + `ValueError`로 통일), `zipfile.Path` 금지. 새 selftest는 batch-map·fixture를 스스로 만들거나 커밋된 입력만 읽는다(CI `compat-py39`는 tree-sitter 없이 selftest만 돈다).
- **비밀값**: **secrets never on argv (env only)** — 모든 `BuildStep.argv`·javac·Console Launcher·mysql 호출에 DB 비밀번호를 싣지 않고 `env`(`BBTG_DB_PASSWORD`·`BBTG_DB_ADMIN_PASSWORD`·`MYSQL_PWD`)로만 넘긴다. `SecretArgv`를 쓰고 `secret_argv` 검사를 모든 BuildStep selftest에 적용한다(REQ-599d).
- **SUT 무수정(REQ-535)**: **never edit SUT fixture `src/main/**` from tools** — fixture·사용자 프로젝트의 `src/main/**`, `pom.xml`, `build.gradle(.kts)`, `settings.gradle`, `build.xml`, `.classpath`, `.project`, `.settings/**`, `lib/**`(사용자 jar)를 어떤 단계도 쓰지 않는다. 쓰기 허용: `docker/**`, `.bbtg/**`, `target/**`, `build/**`(Gradle 산출), `src/test/**`, `bbtg-test/**`. Eclipse `output` 디렉터리(`bin/`)에도 쓰지 않는다(§4.4). 하네스는 fixture를 스크래치로 복사한 뒤에만 `lib/`를 채운다.
- **Docker 정리 범위**: **Docker cleanup only by own RUN_ID label/compose project — never `docker rm $(docker ps -aq)`, `docker system prune`, broad pkill; never touch other sessions' compose projects.** 라벨 `bbtg.run=<RUN_ID>`·이 세션 compose 프로젝트(`bbtg-e2e-<kind>-<RUN_ID>`)·프로브 라벨만. 백그라운드 프로세스는 PID를 잡아 그 PID만 종료. 스크립트는 `trap 'cleanup' EXIT INT TERM`/`finally`로 모든 종료 경로에서 정리한다. 누수 검증(REQ-595): 스위트 끝에 `docker ps -a --filter label=bbtg.run=<RUN_ID>`·네트워크·볼륨·overlay·agent-cfg·테스트 스키마 잔여 0을 확인하지 않으면 green으로 보지 않는다.
- **E2E strictly serial**: `tests/e2e/*/run_e2e.py`는 한 번에 하나. 호스트 포트 MySQL 13307·WireMock 9091 공유. 시작 전 `docker ps`로 다른 세션 컨테이너를 확인하고 남의 것은 건드리지 않는다. variants `--all`은 V1(≈1266초)·V8(≈1246초) 포함 ≤ 5400초(REQ-605).
- **골든·E2E 단언 불변(REQ-594·1.4)**: `tests/golden/forms-baseline/*`(11 fixture)·1~3b·forms E2E 단언 집합·기존 fixture의 `prepare-test-env` 출력(렌더 Dockerfile `FROM eclipse-temurin:17-jre` 포함)은 바뀌지 않는다. **허용된 추가만(단일 정의 — R-18)**: inspect 엔트리 `module`(값 `"."`이면 정규화 제외), prepare-test-env **runtime 객체 신규 필드 7종** `build_evidence`·`modules`·`module`·`java_release`·`runtime_image`·`java_release_source`·`app_artifact`, **project 객체 신규 필드 2종** `java_release`·`runtime_image`(Boot 출력 — `java_version` 문자열은 유지). 정본 상수는 `skills/prepare-test-env/cli.py`의 `RUNTIME_FIELDS_4D`·`PROJECT_FIELDS_4D`이고 `tests/forms_golden.py`가 그것을 import한다(Task 14). 그 밖의 diff는 그 task의 실패다. Task 24가 REQ-594(a)와 spec §9.2를 이 목록으로 갱신한다.
- **fail closed(§1.4)**: 빌드·버전·레이아웃을 정적으로 확정하지 못하면 다른 도구·기본값으로 진행하지 않고 사유를 붙여 막는다. 유일한 예외는 Boot 버전 불명 → Boot 3 + `boot_version_unknown` 경고(§6.2).
- **사유 접두 닫힌 집합(§11)**: 신규 접두는 `java_level_unknown:`·`java_level_unsupported:` 둘뿐이고 `forms.REASON_PREFIXES_FORMS`에 더한다. `build_unsupported:` 문구는 spec §3~§4에 나온 것이 전부이며 `build_adapters.reasons.BUILD_UNSUPPORTED_MESSAGES`가 열거하고 selftest가 대조한다. `build_failed:`는 실행 오류 접두(판정 사유가 아님). `forms.add_reason()`만 쓴다.
- **빌드 lint(§3.2)**: 토큰 `mvn`, `mvnw`, `gradlew`, `dependency:copy-dependencies`, `dependency:build-classpath`, `copy-dependencies`, `build.xml`, `.classpath`, `ANT_HOME`, `--init-script`는 `skills/common_lib/build_adapters/` 안에만 둔다. 대상은 `BUILD_TARGETS`(RUNTIME_TARGETS ∪ FORMS_TARGETS ∪ run-* cli 4종 ∪ `prepare-test-env/cli.py` ∪ `runtime_adapters/base.py` ∪ `startup_probe.py` ∪ `run_resources.py` ∪ 신규 `source_layout.py`·`toolchain.py`·`junit_runner.py`·`build_cli.py`). HTTP 파이프라인(`coverage_tools.py`·`generate-tests`·`run-tests` 등)은 대상이 아니다. 주석·문자열 마스킹은 `dbjob_adapters.lint._mask`. `junit_runner.py`도 대상이므로 테스트 의존 획득은 `build_adapters.maven.copy_artifacts`가 맡고 junit_runner는 `copier` 주입만 받는다(식별자 `mvn` 금지 — R-29).
- **선택자·명명 불변**: 4a~4c 엔트리 이름·`file_stem`·테스트 클래스 접미·선택자 정규식은 바뀌지 않는다. 같은 FQN이 두 모듈에 있을 때만 `<module>:` 접두 + 경고 `entry_name_qualified`(§5.5).
- **selftest 형식**: `check(name, actual, expected)` 3인자. 이름 `REQ-5xx[a-z]: <설명>`/`REQ-6xx[a-z]: <설명>`. 생성된 Java 테스트에는 REQ-ID를 넣지 않는다. 기존 동작 불변을 고정하는 검사는 **(green before and after)**로 표시한다.
- **이중 루프와 red 기간(R-19)**: Task 2의 E2E-V1~V8·하네스 red 케이스는 기능보다 먼저 쓰고 약화하지 않는다. 기대 red의 정본은 `tests/expected_red.py`의 `EXPECTED_RED = {case_id: owner_task}`다. `tests/run_tests.py`와 다섯 E2E 하네스는 거기 든 케이스가 실패하면 `XFAIL`로 찍고 통과·실패 어느 쪽에도 세지 않으며(exit 0), **거기 든 케이스가 통과하면 "unexpected pass — remove from expected_red.py"로 실패**, 들지 않은 케이스가 실패하면 지금처럼 실패다. 요약 줄은 `Results: p/n passed, x xfail`(n·HARNESS_RATIO에 XFAIL 미포함). 따라서 모든 task의 회귀 명령 `python3 tests/run_tests.py`는 **exit 0**이 기대값이고, 소유 task는 자기 항목을 지운 뒤 green을 보인다. 각 보고서에 "남은 red 목록" 대신 `EXPECTED_RED` 잔여를 적는다. 브랜치는 push하지 않는다.
- **변이 시험**: 각 task 리뷰어는 새 단언 중 최소 3개에 대해 제품 코드를 일부러 망가뜨려 테스트가 실패하는지 확인하고 결과를 리뷰에 적는다.
- **javac 공통 규칙(§4.4, R-F3·R-F13)**: bbtg가 내는 모든 javac 호출은 `java_level.javac_common_flags(tool_major, release)`를 거친다(정의는 `java_level.py`, `toolchain.py`는 `from common_lib.java_level import javac_common_flags`로 재노출하고 `javac_argv`가 그것을 쓴다) — 도구 javac 메이저 ≥ 21이면 `-proc:full`, `release < 11`이면 `-Xlint:-options`. 직접 조립 금지.
- **언어·커밋**: 산문·주석은 한국어, 식별자·커밋 메시지는 영어. 모든 커밋 메시지는 다음 두 줄로 끝난다.
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU
  ```
- **계획 판정(Ruling) — spec이 정하지 않았거나 호스트 실측과 다른 값을 이 계획이 정한다(Task 24가 spec §18 정오표로 옮긴다):**
  - **R-1 호스트 Gradle 9.5.1**: spec §12.1은 "호스트 gradle 8"이라 적지만 호스트는 Gradle 9.5.1이다. Gradle fixture(`gradle-batch-plain`·`gradle-java-executor`·`multimodule-gradle`)는 래퍼 없이 PATH `gradle`로 돌고, init script `bbtg-init.gradle`은 Gradle 9에서 제거된 API를 쓰지 않는다(`tasks.register`, `configurations.named("runtimeClasspath")`, `project.layout.buildDirectory.dir("bbtg-lib")`). `coverage_tools.gradle_rerun_flag`가 9.x에서 `--rerun-tasks`를 고르는 기존 동작을 그대로 쓴다. **Gradle 9는 프로젝트 수준 `sourceCompatibility = 17` 관례 프로퍼티를 제거했으므로** Gradle fixture는 `java { sourceCompatibility = JavaVersion.VERSION_17 }` 블록 형태를 쓰고, `source_layout.java_release_of`는 `java { … }` 블록 안의 `sourceCompatibility`/`targetCompatibility`(`JavaVersion.VERSION_1_8`·`VERSION_17`·`'17'`·`17`)도 해석한다(selftest 케이스 포함, Task 3). README 한계에 "Gradle 7.6+·9.x 검증(9.5.1 실측)"으로 적는다.
  - **R-2 패키징 2단계 유지**: spec §3.3의 plain_jar 행은 `package`와 `dependency:copy-dependencies`를 한 argv로 적지만, REQ-599c(argv 바이트 동일)와 §3.2(기존 호출부 출력 argv 불변)를 지키기 위해 **모듈 `.`의 Maven은 지금처럼 두 단계**다: `package(module, "plain_jar")` = `["mvn","-q","-DskipTests","package"]`, `runtime_classpath(module, resolve=True)`가 기존 `COPY_DEPS`(maven 어댑터로 이동)를 따로 돈다. 멀티 모듈(`-pl M -am`)만 두 argv에 모두 `-pl`·`-am`을 더한다.
  - **R-3 selftest 스위트 수 21 유지**: 새 모듈의 selftest는 `skills/common_lib/selftest_parts/{build_adapters,source_layout,java_level,junit_runner}.py`(각각 `def run(check, skips, J): …`)에 두고 `skills/common_lib/selftest.py` 끝에서 순서대로 부른다. 템플릿 Java 8 컴파일 검사는 소유 스위트에 둔다(batch·common 템플릿 → `run-batch-job`, scheduled·override → `generate-scheduled-tests`, listener → `generate-listener-tests`, dbjob → `generate-dbjob-tests`, agent → `run-scheduled-job`). `tests/run_selftests.py SUITE_TIMEOUTS`에 `common_lib: 300, run-batch-job: 300, generate-listener-tests: 300, generate-dbjob-tests: 300`을 더한다(실측은 Task 0).
  - **R-4 고정 산출물 위치**: variants fixture의 고정 산출물(생성 테스트·docker·batch-map)은 `examples/variants/<fixture>/{docker,<test_source_root>,.bbtg}`에 둔다(기존 `examples/forms/<kind>` 관례). 하네스는 fixture를 스크래치로 복사한 뒤 이 디렉터리를 덮는다. `variant.json`의 `frozen` 키가 경로다.
  - **R-5 `variant.json` 스키마(Task 1 정의, Task 2 소비)**: `{"name", "base": <기준 fixture 상대 경로|null>, "drop": [<base에서 뺄 파일>], "build": "maven|gradle|ant|eclipse", "java_release": N, "runtime_image": "eclipse-temurin:<N>-jre", "runtime": "boot|spring|plain", "adapter": "boot2|boot3|spring5|spring6|plain_java17", "forms": [...], "base_package": "...", "test_source_root": "src/test/java|bbtg-test/java", "frozen": "examples/variants/<name>", "lib": "lib.txt"|null, "jdk": {"build": "J17|J21", "tool": "J17|J21"}, "docker_images": [...], "expect": {<케이스별 기대값: job_launch_prefix, compose_project_kind, classes, …>}}`. 기본값은 기준 하네스 상수와 같다.
  - **R-6 `J8`·`J8Http` 패키지**: 다른 템플릿과 같이 `package ${PACKAGE};` 플레이스홀더를 쓰고 package-private `final class`다. 생성기는 지원 클래스와 함께 복사한다(SKILL.md 안내). 템플릿 간 참조는 단순명(같은 패키지).
  - **R-7 stale 표식(2행)**: 모든 지원 클래스 템플릿(26개 + J8·J8Http)은 **1행 `package ${PACKAGE};`(override 6개는 `package io.bbtg.override;`)를 그대로 두고 2행에** 주석 `// bbtg-support-version: 4d`를 둔다 — 4개 generate-* SKILL.md가 "첫 줄 `package ${PACKAGE};`만 치환"이라 안내하므로(실측 `generate-batch-tests/SKILL.md:168,439`, `generate-scheduled-tests/SKILL.md:29`, `generate-listener-tests/SKILL.md:158`, `generate-dbjob-tests/SKILL.md:191`) 1행에 두면 치환이 깨진다. `run_resources.SUPPORT_VERSION = "4d"`, `stale_support_classes(project_dir, test_root=None)`는 기존 env 폴백 검사에 더해 `SUPPORT_CLASS_NAMES`(26개 파일 이름 + J8·J8Http)에 든 사본의 **앞 5행** 안에 이 줄이 없으면 `STALE_SUPPORT_MSG`와 같은 exit 3 경로로 `"%s predates 4d Java 8 support classes — regenerate tests or re-copy support classes (%s: no bbtg-support-version: 4d)"`를 낸다. 템플릿 가족(batch·scheduled·listener·dbjob)마다 "복사 + 1행 치환 뒤 2행 표식 유지" selftest를 둔다(Task 8·9·10).
  - **R-8 `test_compat` 행**: 정수 키 8·11·17·21. 8과 11은 기존 `"11"` 행(wiremock-jre8-standalone 2.35.2), 17과 21은 기존 `"17+"` 행(wiremock-standalone 3.5.4)을 가리키는 **같은 dict 객체**다(값 중복 금지). 공통: junit 5.10.2, console_standalone 1.10.2, rest_assured 5.4.0(Maven·Gradle 경로의 `inspect-stack` 안내용 — junit_runner 좌표에는 넣지 않는다, R-27), logback 1.2.13, surefire 3.2.5, mysql `com.mysql:mysql-connector-j:8.3.0`, mariadb `org.mariadb.jdbc:mariadb-java-client:3.3.3`. DB 드라이버 좌표의 정본은 **신규 중립 모듈 `skills/common_lib/db_drivers.py`의 `DB_DRIVER_DEFAULTS`**로 옮기고(지금 `skills/inspect-stack/cli.py:106`), inspect-stack과 test_compat 둘 다 거기서 import한다(하이픈 디렉터리 역의존·순환 금지; 두 모듈의 clean-process import selftest, Task 13).
  - **R-9 Boot 2 fixture의 빌드 JDK**: E2E-V1·V8은 호스트 J17로 `mvn`을 돌린다 — V1 `springboot2-batch`는 `<java.version>1.8</java.version>`만 선언해 Boot 2 부모가 `maven.compiler.source/target 1.8`로 풀고(`"1.8"→8` 정규화 검증), V8 `springboot2-scheduled`는 `maven.compiler.release 8`을 선언한다. 생성 테스트는 JDK 17 surefire에서 Java 8 바이트코드로 돌고 SUT 컨테이너만 `eclipse-temurin:8-jre`다. "빌드 JDK 8 + 도구 JDK 17" 조합은 selftest(argv·env)와 `legacy-ant`·`legacy-eclipse`(E2E-V5·V6, `BBTG_BUILD_JAVA_HOME`=J8 — Ant 1.10.15는 JDK 8에서 돈다)로 검증한다.
  - **R-10 Ant·Eclipse 테스트 리포트 위치**: 원본은 `<module>/.bbtg/build/test-reports/<RUN_ID>/`(Console Launcher 레거시 XML), 정규화 산출 `TEST-<FQN>.xml`은 **`<module>/target/surefire-reports/`**에 쓴다(기존 surefire 파서·forms E2E `surefire()`·`troubleshoot-failures`가 읽는 위치). `target/**`은 쓰기 허용 경로다.
  - **R-11 `prepare-test-env --module` 후보 판정**: 후보 모듈 = 소스 루트에 `main` 메서드가 하나라도 있거나(`scan_project(root, layout, module).mains`) F2 XML Job이 있는 모듈. 집계 모듈(`pom` 패키징)과 `common`(main 없음)은 후보가 아니다. 후보가 2개 이상이고 `--module`이 없으면 stderr `ERROR: multiple modules contain batch entry points: batch-app, cron-app — use --module <path>` + exit 2.
  - **R-12 `--layout` 자동 인식**: 공용 도구(§5.6)는 `--layout <runtime.json>`이 없을 때 `<root>/.bbtg/artifacts/test-env/runtime.json`에 `modules`가 있으면 그것을 쓰고, 없으면 지금 기본값이다. `module` 필드가 있으면 그 모듈만 본다.
  - **R-13 `PlainJavaAdapter` 이름**: 클래스 이름은 `PlainJavaAdapter`, `id = "plain_java17"` 유지(골든·runtime.json 호환). `PlainJava17Adapter = PlainJavaAdapter` 별칭을 `plain.py`에 남긴다.
  - **R-14 JaCoCo와 Java 21**: `find_jacoco_common_version()`이 0.8.11 미만이고 대상 `java_release ≥ 21`이면 실행기 사전 검사에서 `❌ JaCoCo <v> 는 class file major 65(Java 21)를 지원하지 않습니다 — 0.8.11+ 를 ~/.m2 에 두거나 --no-coverage` + `EXIT_PRECHECK`(판정 사유가 아니라 실행 오류, 닫힌 집합 불변).
  - **R-15 variants 하네스 docs**: `--fixture`·`--fixture-map`이 있으면 batch·scheduled·forms 하네스의 `docs_check`는 `SKIP (docs checked by baseline run)`을 로그에 남기고 통과로 세지 않는다(§12.4). variants 하네스 자신의 docs 검사는 `E2E-V-DOCS`(README 지원 빌드·버전 표 KO/EN 셀 동일, REQ-606a).
  - **R-16 하네스 자기 검사**: 기준 실행(플래그 없음)과 변형 실행(`--fixture`·`--fixture-map`)의 케이스 id·라벨 집합이 같음을 각 하네스 `--self-check`가 단언한다(spec §12.4).
  - **R-17 Ant JaCoCo classfiles**: spec E2E-V5는 "JaCoCo exec·리포트가 `.bbtg/build/classes` 기준"이라 적지만 §4.2는 Ant 클래스 디렉터리를 `<javac destdir>`로 정하고 bbtg는 Ant 산출물을 다시 컴파일하지 않는다. 따라서 `AntAdapter.class_output_dirs = [root/<destdir>]`(legacy-ant: `build/classes`)이고 `.bbtg/build/classes`는 Eclipse 어댑터만 쓴다. E2E-V5 단언은 "어댑터 `class_output_dirs` 기준 리포트 존재"다.
  - **R-18 골든 허용 추가 = runtime 7종 + project 2종**: spec §9.1 예시의 `app_artifact`와 `java_release_source`(§6.1 `user_flag` 근거 기록)는 §9.2 허용 목록 5종 밖이라 runtime 허용 목록을 7종(`build_evidence`·`modules`·`module`·`java_release`·`java_release_source`·`runtime_image`·`app_artifact`)으로 넓히고, Boot 출력의 `project` 객체에도 `java_release`(정수)·`runtime_image` 2종을 더한다(`java_version` 문자열 유지). 이 두 목록이 유일한 정의다(Global Constraints·Task 14 `RUNTIME_FIELDS_4D`/`PROJECT_FIELDS_4D`·forms_golden·REQ-594(a)·spec §9.2 모두 같은 값). 기존 `jar`·`strategy`·`lib_dir` 키는 값 불변.
  - **R-19 기대 red 매니페스트**: `tests/expected_red.py`의 `EXPECTED_RED = {case_id: owner_task}`가 Task 2 이후 "아직 기능이 없어 red인 케이스"의 정본이다. `run_tests.py`·다섯 E2E 하네스·variants 하네스는 거기 든 케이스를 `XFAIL`(exit 0, 집계 제외)로 다루고, 거기 든 케이스가 통과하면 실패("unexpected pass")다. 처음 내용: Task 2가 등록한 `inspect-batch(variants/*)`·`prepare-test-env(variants/*)`·`expected_java_release(*)`·`plan-tests/derive-test-data/scan-test-assets(variants/*)` 케이스(소유 = 부록 B), `E2E-V1`~`E2E-V8`·`E2E-V-ALL`·`E2E-V-DOCS`(23·24), forms `E2E-F12`의 "README KO/EN fixture table = run_tests FIXTURES" 라벨(FIXTURES 10 키 추가 뒤 README 행은 Task 24 — 소유 24), `HARNESS_RATIO`에 의존하는 라벨(batch `E2E-B8` "run_tests 161/161 …" 등 — Task 2가 `grep -n HARNESS_RATIO tests/e2e/*/run_e2e.py`로 확정, 소유 23: `expected_counts.HARNESS_CASES` 실측 갱신). 소유 task는 자기 항목을 지운다. Task 23 끝에 run_tests 항목 0, Task 24 끝에 `EXPECTED_RED == {}`.
  - **R-20 `coverage_tools.package_command` 호환은 고정 argv**: `package_command(build, runtime)`는 파일 시스템을 보지 않고 `registry.by_id(build)().legacy_argv(packaging)`를 돌려준다 — Maven `["mvn","-q","-DskipTests","package"]`, Gradle `["./gradlew","-q","bootJar"|"jar"]`(저장소 루트에 `gradlew`가 없어도 바이트 동일). 실행기는 이 함수를 더 쓰지 않고 `adapter.package(root, module, packaging, opts)`(래퍼 유무·PATH `gradle`·init script 반영)를 쓴다. Task 4의 `("gradle","plain") == ["./gradlew","-q","jar"]` 단언은 영구히 유효하고, 어댑터 `package(plain_jar)`의 Gradle argv 단언만 Task 17이 init script argv로 바꾼다.
  - **R-21 Gradle 모듈 이름·태스크 경로의 정규형**: Gradle `Module.name`은 루트 모듈(`path == "."`)이면 `rootProject.name`(없으면 디렉터리 이름), 그 밖은 **선행 콜론을 포함한 Gradle project path**(`:batch-app`, `include(':a:b')` → `:a:b`, `project(':x').projectDir = file('custom/dir')` → `path "custom/dir"`, `name ":x"`). 태스크 경로는 `source_layout.gradle_task_path(module, task)` 하나로만 만든다: 루트 → 그대로 `task`, 그 밖 → `module.name + ":" + task`(`:batch-app:bootJar`, `:a:b:test`). `":" + name` 식 조립 금지(`::batch-app:bootJar` 방지). 하위 모듈 jar 예측 이름은 `name.rsplit(":", 1)[-1] + ".jar"`.
  - **R-22 classpath 경로의 기준은 하나**: `ClasspathResult.app_artifact`·`lib_dir`·`classes_dir`(strategy `classes_dir`일 때 `app_artifact`)은 **프로젝트 루트 기준 상대 경로이며 모듈 접두를 이미 포함**한다(`batch-app/target/batch-app-1.0.jar`, `batch-app/target/bbtg-lib`, `.bbtg/build/classes`). runtime.json의 `jar`·`app_artifact`·`lib_dir`도 같은 값이고, `render_plain.render_dockerfile(runtime, artifact_file)`는 그 값을 **그대로** `COPY` 원본으로 쓴다 — `module_prefix` 인자·접두 덧붙임 없음. Maven·Gradle·Eclipse 각각의 정확한 `COPY` 원본 문자열을 selftest로 고정한다(Task 14).
  - **R-23 Eclipse의 패키징 의도는 `plain_jar`**: 실행기·prepare-test-env는 런타임 어댑터 `packaging()`이 내는 `boot_fat_jar`|`plain_jar` 둘만 어댑터에 넘긴다(별도 `classes` 의도는 없다). `EclipseAdapter.package(root, module, "plain_jar", opts)`가 `compile(...)` + `copy_resources(...)`를 실행하고 `runtime_classpath`가 `ClasspathResult("classes_dir", ".bbtg/build/classes", ".bbtg/build/lib", …)`를 돌려준다. 실행기→어댑터 호출 인자를 그대로 재현하는 selftest를 둔다(Task 20).
  - **R-24 탐지도 옵션을 본다**: `registry.classify(root, override=None, opts=None)`·`BuildAdapter.detect(root, opts=None)`. `AntAdapter.detect`는 `opts.ant_file`(루트 기준 상대 또는 절대)이 가리키는 파일이 있으면 루트 `build.xml`이 없어도 성공하고 `layout`은 그 파일을 모델로 쓴다(spec §10.1 `--ant-file`). selftest: 루트에 `build.xml` 없음 + `--ant-file subdir/custom.xml` → `build == "ant"`, layout 해석 성공(Task 4·19).
  - **R-25 E2E-V3 jar 집합 비교는 artifactId 기준**: Maven `target/bbtg-lib`과 Gradle `build/bbtg-lib`의 jar 이름에서 `<artifactId>-<version>.jar`의 artifactId 집합이 같음을 단언하고, 버전 차이(Gradle 충돌 해소가 상위 버전을 고르는 경우)는 보고서에 기록만 한다(실패 아님). spec §12.2 V3 문구를 Task 24가 이렇게 고친다.
  - **R-26 README 지원 표의 셀 규칙**: 셀은 어떤 E2E(기존 하네스 또는 variants V1~V8)가 그 (빌드 × 런타임 × Java) 조합을 실제로 돌릴 때만 `지원`(EN `supported`)이고, 코드 경로는 있으나 E2E가 없는 조합은 `지원(미검증)`(EN `supported (unverified)`), 설계상 막힌 조합은 `미지원(<이유>)`이다. Gradle×Boot 2는 `지원(미검증)`(새 fixture는 두지 않는다 — 예산 ≤ 5400초, 사용자 요청 없음). variants 하네스 `E2E-V-DOCS`는 `VERIFIED_CELLS`(기존 fixture + `tests/variants/*/variant.json`에서 계산)와 README `지원` 셀 집합이 같음을 단언한다.
  - **R-27 junit_runner 테스트 의존에 rest-assured 없음**: 생성된 배치·scheduled·listener·dbjob 테스트는 RestAssured를 import하지 않는다(`grep -rl restassured examples/{batch,scheduled,forms}` 0건). `test_compat.test_lib_coordinates`는 console standalone·jupiter(api·engine·params)·platform(commons·engine·launcher)·opentest4j·apiguardian·wiremock(행)·DB 드라이버만 내고, 각 좌표는 **전이 의존이 필요 없는 것만**이다(selftest가 `mvn dependency:copy`로 받은 jar만으로 컴파일·실행이 되는지 Task 21 exit-code 검사로 확인). `rest_assured` 값은 `ROWS`에 남겨 inspect-stack(Maven·Gradle HTTP 안내)만 쓴다.
  - **R-28 `BuildOptions.run_id`·`dialect`**: Ant·Eclipse `test_step`이 리포트 디렉터리(`run_id`)와 테스트 의존 좌표(`dialect`)를 알아야 하므로 `BuildOptions`에 `run_id: Optional[str] = None`, `dialect: str = "mysql"`을 둔다. 실행기(Task 16)가 `opts.run_id = run_id; opts.dialect = runtime.json dialect`로 채우고 어댑터는 그 둘만 읽는다. 계약 selftest는 `inspect.signature`로 모든 어댑터 메서드의 **매개변수 이름**이 `BuildAdapter`와 같음을 단언한다.
  - **R-29 테스트 의존 획득은 maven 어댑터의 일**: `build_adapters/maven.py`에 `copy_artifacts(coords: list, dest: Path, runner=None) -> list`(좌표마다 `["mvn","-q","dependency:copy","-Dartifact=<g:a:v>","-DoutputDirectory=<dest>"]`, `mvn` 부재면 `BuildUnsupported(test libraries unavailable …)`, 반환 = 받은 파일 경로 목록)를 두고, `junit_runner.ensure_test_lib(java_release, dialect, explicit_dir=None, copier=None, cache=…)`는 `copier`(기본 `None` → 호출자인 Ant·Eclipse 어댑터가 `maven.copy_artifacts`를 넘긴다)만 호출한다. junit_runner.py에는 `mvn`·`dependency:copy` 토큰이 없고(`scan_build` 대상), 캐시 selftest의 "가짜 mvn"은 `runner` 주입으로 바꾼다.

## Review Focus

spec이 함의하지만 task 테스트가 놓치기 쉬운 입력·실패 모드(위험한 것부터). 각 줄의 고정 테스트는 소유 task에 넣었다.

1. **Maven `-pl M -am`이 형제 모듈의 테스트까지 돈다** — `mvn -pl batch-app -am test -Dtest=X`는 `common`에서도 surefire를 돌리고, `-Dtest`가 그 모듈에서 0건이면 surefire가 빌드를 실패시킨다. `-Dsurefire.failIfNoSpecifiedTests=false`가 빠지면 멀티 모듈 테스트가 항상 red다. 또 `find_app_jar`가 루트 `target/`을 보면 집계 모듈에서 jar를 못 찾는다. → Task 18 selftest `REQ-604b: maven multi-module test argv = [mvn, -pl, batch-app, -am, test, -Dtest=…, -Dsurefire.failIfNoSpecifiedTests=false] + props`, `REQ-604b: app artifact resolved under <module>/target only`.
2. **Boot 2.7 로더 FQN** — Boot 2.x fat jar의 `Main-Class`는 `org.springframework.boot.loader.JarLauncher`, Boot 3.2+는 `org.springframework.boot.loader.launch.JarLauncher`다. `startup_probe.manifest_is_boot_loader`(단순명 비교)와 override 주입(`-cp override.jar` + `loader.path`)이 FQN을 비교하면 Boot 2에서 "Boot 로더 레이아웃이 아님"으로 막힌다. → Task 6 selftest `REQ-586a: manifest_is_boot_loader accepts Boot 2 loader FQN org.springframework.boot.loader.JarLauncher`.
3. **Eclipse MS949 소스** — 인코딩 우선순위를 문자열 비교로만 검사하면 실제 MS949 바이트가 UTF-8 javac에서 `unmappable character` 오류를 내는 회귀를 놓친다. → Task 20 selftest `REQ-598a: compile MS949 source with .settings encoding (real MS949 bytes, javac --release 8 ok)` + 음성 `encoding 없이 UTF-8 로 컴파일하면 build_failed:`.
4. **`var` 토큰 검사의 오탐·미탐** — `variable`, `varargs`, 문자열 안 `"var "`는 오탐, `for (var x : xs)`·`try (var in = …)`는 미탐이 되기 쉽다. → Task 12 selftest `REQ-601c: var token — positive (local decl, for-each, try-with-resources) / negative (identifier prefix, string, comment)`.
5. **JaCoCo 버전과 Java 21 class file** — `~/.m2`의 JaCoCo가 0.8.11 미만이면 `gradle-java-executor`(class major 65) 계측이 `Unsupported class file major version`으로 실패하고 테스트는 green인데 커버리지만 비어 E2E-V3 리포트 단언이 늦게 깨진다. → Task 16 selftest `REQ-600a: jacoco precheck rejects < 0.8.11 when java_release >= 21 (EXIT_PRECHECK, not a reason)`, E2E-V3 리포트 존재 단언.

---

## 파일 구조

| 파일 | 책임 | Task |
|---|---|---|
| `.superpowers/sdd/2026-11-14-batch-forms-4d/{baseline.md,javac8-errors.txt,build-lint-violations.txt}`(gitignore) | 기준선·인벤토리 | 0 |
| `tests/variants/<10 fixture>/**`, `tests/variants/README.md` | fixture 소스·빌드 파일·`variant.json`·`lib.txt` | 1 |
| `tests/e2e/variants/run_e2e.py`, `tests/e2e/variants/README.md`, `tests/e2e/{batch,scheduled}/run_e2e.py`(`--fixture`), `tests/e2e/forms/run_e2e.py`(`--fixture-map`), `tests/run_tests.py`(variants FIXTURES 10 + XFAIL), `tests/expected_java_release.py`, `tests/expected_red.py`(R-19) | 바깥 루프 | 2 |
| `skills/common_lib/source_layout.py`, `selftest_parts/source_layout.py` | 모듈·루트 해석(Maven·Gradle 정적, Ant·Eclipse 위임) | 3 |
| `skills/common_lib/build_adapters/{__init__,base,registry,reasons,maven,gradle,ant,eclipse}.py`, `selftest_parts/build_adapters.py` | 빌드 어댑터 계층·D10 | 4 (ant·eclipse 본체는 19·20) |
| `skills/common_lib/java_level.py`, `toolchain.py`, `run_resources.py`(MIN 분리), `forms.py`(접두), `selftest_parts/java_level.py` | Java 수준·이미지·JDK 분리 | 5 |
| `skills/common_lib/runtime_adapters/{versions,boot,spring,plain,registry,base}.py`, `skills/inspect-batch/detect_dbjob.py`, `skills/prepare-test-env/cli.py`(`compute_schema_init`), `skills/run-listener-tests/cli.py` | Boot2·Spring5 관문, 의존 증거 | 6 |
| `skills/inspect-batch/{detect,cli}.py`, `skills/generate-batch-tests/templates/{BatchMeta,BatchLauncher}.java`, `skills/run-batch-job/probe_forms.py`, `skills/prepare-test-env/cli.py`(MariaDB+Batch 4) | Batch 4 탐지·메타 방언 | 7 |
| `skills/common_lib/java_templates/{J8,J8Http,TestSchema,SchemaDb}.java`, `skills/generate-batch-tests/templates/*.java`, `run_resources.py`(stale 표식) | Java 8 변환 1 | 8 |
| `skills/generate-scheduled-tests/templates/**/*.java`(override 포함), `selftest.py` | Java 8 변환 2 + Spring 5/6 이중 호환 | 9 |
| `skills/generate-listener-tests/templates/**`, `skills/generate-dbjob-tests/templates/**` | Java 8 변환 3 | 10 |
| `skills/run-scheduled-job/agent/src/**`, `agent_build.py`, 4개 generate-* `SKILL.md`, `docs/java-level-compat.md` | agent `--release 8`, 생성 안내 | 11 |
| `skills/common_lib/java_level.py`(금지 토큰 표), `skills/check-test-code/{cli,selftest}.py` | 수준별 정적 검사 | 12 |
| `skills/common_lib/test_compat.py`, `skills/common_lib/db_drivers.py`, `skills/inspect-stack/cli.py` | 테스트 의존 단일 출처 | 13 |
| `skills/common_lib/build_cli.py`, `skills/prepare-test-env/{cli,render_plain}.py`, `skills/common_lib/forms.py`(`nonboot_signals_present` 루트 인자), `skills/common_lib/startup_probe.py`(`find_app_jar` 모듈 인자), `tests/forms_golden.py` | runtime.json 필드·`--module`·렌더·prepare-test-env 하드코딩 제거 | 14 |
| `skills/inspect-batch/{cli,detect_plain_batch,detect_cron_main,detect_quartz_plain,detect_executor,detect_sched}.py`, `common_lib/{config_sources,spring_props,sql_tables,inspector,run_resources}.py`, `runtime_adapters/base.py`(`scan_project`), `run-batch-job/{cli,probe_forms}.py`(overlay 리소스 루트), `BatchLauncher`·`ScheduledLauncher`(`bbtg.resource.roots`) | 레이아웃 소비자 | 15 |
| `skills/run-{batch-job,scheduled-job,listener-tests,dbjob-tests}/cli.py`, `coverage_tools.py`(`parse_test_counts`·`generate_report` 모듈 인자), `runtime_adapters/lint.py`(빌드 lint) | 실행기 이행 | 16 |
| `skills/common_lib/build_adapters/gradle/bbtg-init.gradle`, `gradle.py` | Gradle 비 Boot classpath | 17 |
| `source_layout.py`·`maven.py`·`gradle.py`·`prepare-test-env/cli.py`·run-* | 멀티 모듈 배선 | 18 |
| `build_adapters/ant_model.py`, `ant.py` | Ant 해석·실행 | 19 |
| `build_adapters/eclipse_model.py`, `eclipse.py` | Eclipse 해석·컴파일 | 20 |
| `skills/common_lib/junit_runner.py`, `skills/common_lib/build_adapters/maven.py`(`copy_artifacts`), `skills/troubleshoot-failures/cli.py` | Ant·Eclipse 테스트 실행기 | 21 |
| `skills/{plan-tests,derive-test-data,find-external-calls,scan-test-assets,troubleshoot-failures}/cli.py`, `run-batch-job/cli.py`(테스트 탐색) | `--layout` | 22 |
| `examples/variants/<10>/**`, `tests/e2e/variants/run_e2e.py`, `tests/expected_counts.py`(HARNESS_CASES 실측), `tests/expected_red.py`(항목 제거) | 고정 산출물·E2E green | 23 |
| README KO/EN, `docs/batch-forms.md`, `docs/java-level-compat.md`, SKILL.md `compatibility`, `tests/expected_counts.py`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml`, 요구사항 매트릭스, spec §18 | 문서·수치 | 24 |

---

### Task 0: 기준선 기록 + 인벤토리 스파이크(javac --release 8 오류 목록, 빌드 lint 위반 목록, 의존·이미지 확보)

**REQ-IDs:** REQ-590~594(기준선), REQ-601a(변환 목록 근거), REQ-599b(lint 범위 근거)

**Files:**
- Create(gitignore): `.superpowers/sdd/2026-11-14-batch-forms-4d/{baseline.md,javac8-errors.txt,build-lint-violations.txt,fetch-deps.sh,javac8-inventory.py}`

**Interfaces:**
- Produces: `javac8-errors.txt` — 26개 템플릿(override 6 포함) + agent 소스 9개를 `javac --release 8 -proc:none -d <tmp>`로 컴파일한 오류 전체(파일·행·메시지), **언어 수준 오류와 classpath 누락 오류를 분리**한 집계(`cannot find symbol`·`package … does not exist`는 classpath 쪽 — 0이어야 한다). Task 8~11의 **실제 변환 목록**이다(spec §8.1 "표는 시작점"). `deps-boot2.txt`·`deps-boot3.txt` — 두 호환쌍의 해석된 classpath(Task 9·10 selftest가 같은 파일 목록을 쓴다). `build-lint-violations.txt` — Global Constraints의 토큰 10개를 `BUILD_TARGETS` 후보 파일에 `grep -n`한 목록(Task 4·16이 리팩터 범위로 쓴다). `baseline.md` — 스위트별 통과·SKIP·소요(초), lint 세 줄, 확보 결과.

- [ ] **Step 1: 기준선 실측** — J17 접두로 `python3 tests/run_tests.py`(161/161), `python3 tests/run_selftests.py`(21/21)를 돌려 스위트별 수치·소요를 `baseline.md` 표로 쓴다. lint 세 줄: `python3 -c "import sys; sys.path.insert(0,'skills'); from common_lib.runtime_adapters import lint; print(lint.missing_targets('.')); print(lint.scan_runtime('.')); print(lint.scan_forms('.'))"` → 모두 `[]`.
- [ ] **Step 2: javac --release 8 인벤토리** — `javac8-inventory.py`(scratch 스크립트)가 템플릿 26개(`skills/{generate-batch-tests,generate-scheduled-tests,generate-listener-tests,generate-dbjob-tests}/templates/**/*.java` 24 + `skills/common_lib/java_templates/*.java` 2)와 `skills/run-scheduled-job/agent/src/**/*.java` 9개를 `${PACKAGE}`→`bbtg.inv`로 치환해 임시 디렉터리에 복사한다. **classpath는 완전한 의존 폐포**로 둔다 — override 템플릿 `BbtgOverrideConfig.java`·`DbJobInvokeRunner.java`가 `org.springframework.boot.*`(SpringApplication·Boot 이벤트)를 import하므로 Spring 단독 jar 목록으로는 "package does not exist"만 쏟아진다. 방법: scratch에 일회용 fixture POM 두 개(`deps-boot2/pom.xml` = `spring-boot-starter-parent` 2.7.18 + spring-boot-starter·spring-context 5.3.39·spring-batch-core 4.3.10·quartz 2.3.2·shedlock-spring 4.44.0·kafka-clients·spring-kafka·spring-rabbit·junit-jupiter-api 5.10.2·mysql-connector-j 8.0.33·byte-buddy 1.14.19·jobrunr·db-scheduler(generate-listener/dbjob-tests selftest가 쓰는 것과 같은 좌표·stub); `deps-boot3/pom.xml` = parent 3.2.5 + Spring 6.1.14·Batch 5.1.1·같은 묶음)를 쓰고 `J17 mvn -q -f <pom> dependency:build-classpath -Dmdep.outputFile=<scratch>/deps-boot{2,3}.txt`로 해석된 classpath 파일을 만든다(`~/.m2`에 채워지므로 Task 9·10 selftest도 같은 좌표를 읽는다). 그 다음 `J17/bin/javac --release 8 -encoding UTF-8 -proc:none -Xmaxerrs 10000 -cp @deps-boot3.txt -d <tmp>`(Boot 3 폐포; override·agent 소스 포함)를 돌려 stderr 전체를 `javac8-errors.txt`에 쓰고, 같은 소스를 `deps-boot2.txt`로 한 번 더 돌려 Spring 5·Boot 2 전용 오류(없어진 API)를 `javac8-errors-boot2.txt`에 따로 쓴다. 보고서에 파일별 오류 수와 **오류 종류 집계**(언어 수준 vs classpath 누락 분리 — 후자는 0이어야 하며 0이 아니면 POM 좌표를 고친다)(record·var·switch 식·`List.of`·`java.net.http`·`Files.readString`·`isBlank`·텍스트 블록·`instanceof` 패턴·`.toList()`·`orElseThrow()`·`readAllBytes`·`transferTo`·`copyOf`·그 밖)를 적는다. spec §8.1 표에 없는 종류가 있으면 보고서 "spec §8.1 보강" 절에 적는다(Task 12 토큰 표에 반영).
- [ ] **Step 3: 빌드 lint 위반 목록** — `grep -n -E 'mvn|mvnw|gradlew|dependency:copy-dependencies|dependency:build-classpath|copy-dependencies|build\.xml|\.classpath|ANT_HOME|--init-script'`를 Global Constraints의 `BUILD_TARGETS` 후보 파일(기존 파일만)에 돌려 `build-lint-violations.txt`에 쓴다. 보고서에 파일별 건수를 적는다(Task 16 완료 시 0이어야 한다).
- [ ] **Step 4: 의존·이미지 확보(`fetch-deps.sh`)** — J17 접두로 각 좌표를 `mvn -q dependency:get -Dartifact=<g:a:v>`로 받는다: `org.springframework:spring-context:5.3.39`, `org.springframework.batch:spring-batch-core:4.3.10`, `org.springframework.boot:spring-boot-starter-parent:2.7.18:pom`, `org.junit.platform:junit-platform-console-standalone:1.10.2`, `com.github.tomakehurst:wiremock-jre8-standalone:2.35.2`, `org.mariadb.jdbc:mariadb-java-client:3.3.3`, `org.quartz-scheduler:quartz:2.3.2`, `it.sauronsoftware.cron4j:cron4j:2.2.5`, `com.mysql:mysql-connector-j:8.3.0`, `io.rest-assured:rest-assured:5.4.0`, `org.wiremock:wiremock-standalone:3.5.4`. `docker pull eclipse-temurin:11-jre`·`docker pull eclipse-temurin:21-jre`. Apache Ant: `curl -fsSL -o ~/.cache/bbtg/ant/apache-ant-1.10.15-bin.tar.gz.sha512 https://archive.apache.org/dist/ant/binaries/apache-ant-1.10.15-bin.tar.gz.sha512`로 체크섬 파일을 받고 그 값(128 hex)을 `baseline.md`에 적는다 — Task 2가 `ANT_SHA512` 상수로 고정한다. 실패 항목은 보고서에 적고(네트워크 부재면 그 task가 SKIP 사유를 명시), 성공 항목은 `ls`로 확인한다.
- [ ] **Step 5: JDK 확인** — `ls` J8·J11·J17·J21 경로, `<J>/bin/javac -version` 네 줄을 `baseline.md`에 적는다.
- [ ] **Step 6: Commit** — `baseline.md` 등은 gitignore라 커밋할 파일이 없다. `git status --short`가 비어 있음을 확인하고 보고서만 남긴다.

---

### Task 1: fixture `tests/variants/`(10종) + `variant.json` + `lib.txt`

**REQ-IDs:** REQ-585a, 586a·b, 587a, 588a·b, 589a·b·c, 597a, 598a·c, 600a, 603a·b, 604a·b

**Files:**
- Create: `tests/variants/{springboot2-batch,springboot2-scheduled,spring5-batch-plain,spring5-quartz-plain,gradle-batch-plain,gradle-java-executor,multimodule,multimodule-gradle,legacy-ant,legacy-eclipse}/**`, `tests/variants/README.md`(fixture별 기대 판정 표 — spec §12.1)
- 각 fixture에 `variant.json`(Ruling R-5 스키마). `jar`는 저장소에 넣지 않는다(REQ-535): `legacy-ant`·`legacy-eclipse`는 `lib.txt`(한 줄에 `g:a:v` 하나)만 둔다.

**Interfaces:**
- Produces(fixture 계약 — Task 2·23이 의존):
  - **`springboot2-batch`**(Maven, `spring-boot-starter-parent` 2.7.18, `<java.version>1.8</java.version>` + `maven.compiler.release` 없음(`1.8`→8 정규화 검증), Batch 4.3): `tests/springboot-batch`의 Boot 2 이식 — 같은 패키지·잡 이름·DB(`settledb`)·기대값. 잡 정의는 `JobBuilderFactory`·`StepBuilderFactory`(`@EnableBatchProcessing`), `spring.batch.job.names` 소비. 설정 `spring.batch.initialize-schema=never`(Boot 2 키 — R-F11). Boot 2에서 없는 API(`DefaultBatchConfiguration`·`jakarta.*`)는 쓰지 않는다. `variant.json`: `build=maven, java_release=8, runtime_image=eclipse-temurin:8-jre, runtime=boot, adapter=boot2, forms=[F1,F1r], test_source_root=src/test/java, frozen=examples/variants/springboot2-batch, expect.job_launch_prefix="--spring.batch.job.names="`.
  - **`springboot2-scheduled`**(Maven, Boot 2.7.18, `maven.compiler.release 8`): `tests/springboot-scheduled`의 이식 — `@Scheduled`(설정값 F6b·하드코딩 F6c)·Quartz·ShedLock 모두 Boot 2 좌표(`shedlock-spring` 4.x, `spring-boot-starter-quartz` 2.7). `variant.json`: `adapter=boot2, forms=[F6b,F6c,F4], java_release=8`.
  - **`spring5-batch-plain`**(Maven, `maven.compiler.release 11`, `spring.version 5.3.39`, spring-batch-core 4.3.10, `javax.annotation.PostConstruct`): `tests/spring-batch-plain`의 이식 — 같은 패키지 `com.example.plain`, 같은 main·Job·XML Job(`CommandLineJobRunner`)·DB `plaindb`·기대값(forms E2E `F2_EXPECT`·`F2_CLASSES`가 그대로 맞아야 한다). `variant.json`: `adapter=spring5, forms=[F2], java_release=11, runtime_image=eclipse-temurin:11-jre`.
  - **`spring5-quartz-plain`**(Maven, release 11, Spring 5.3.39, Quartz 2.3.2): `tests/spring-quartz-plain` 이식(`com.example.sq`, `QuartzApp`). `adapter=spring5, forms=[F3]`.
  - **`gradle-batch-plain`**(Gradle, 래퍼 없음): `variant.json` `base="tests/spring-batch-plain", drop=["pom.xml"]` + 자기 `build.gradle`·`settings.gradle`(`rootProject.name = 'spring-batch-plain'`, `java` 플러그인, `java { sourceCompatibility = JavaVersion.VERSION_17 }`(Gradle 9 블록 형태 — R-1), 의존 좌표는 pom과 같은 버전, `jar { manifest { attributes 'Main-Class': … } }` 없음 — 비 Boot `copy_dependencies` 경로). 하네스가 base `src/`를 복사한 뒤 이 디렉터리의 파일을 덮어 스크래치를 만든다. `adapter=spring6, build=gradle, java_release=17, expect.lib_dir="build/bbtg-lib"`.
  - **`gradle-java-executor`**(Gradle): `base="tests/java-executor"`, `build.gradle`에 `java { sourceCompatibility = JavaVersion.VERSION_21 }`(toolchain 없음), `jdk={"build":"J21","tool":"J21"}`, `java_release=21, runtime_image=eclipse-temurin:21-jre, adapter=plain_java17, forms=[F8]`.
  - **`multimodule`**(Maven 집계 `pom.xml` `<packaging>pom</packaging>` `<modules>common, batch-app, cron-app</modules>`, 자식 모두 `<parent><relativePath>../pom.xml</relativePath>`, 부모 `<properties><maven.compiler.release>11</maven.compiler.release></properties>`만 두고 자식에는 Java 수준 선언 없음(부모 상속 검증)): `common`(jar, `com.example.mm.common.Money` 유틸, main 없음), `batch-app`(F2, `<build><sourceDirectory>src/java</sourceDirectory><resources><resource><directory>src/res</directory></resource></resources></build>`, Spring 6.1.14 + Batch 5.1.1, `com.example.mm.batch.SettleMain` + `settleJob`, `common` 의존), `cron-app`(F9 cron4j 2.2.5 하드코딩 크론 `"0 3 * * *"` 상주형 — `tests/java-cron-main/cron4j`와 같은 모양, `com.example.mm.cron.Cron4jMain`, `common` 의존). DB `mmdb`. `variant.json`: `modules=[".", "common", "batch-app", "cron-app"]`(기대), `expect.entries={"batch-app": ["settleJob"], "cron-app": ["com.example.mm.cron.Cron4jMain#execute@0"]}`, `java_release=11`.
  - **`multimodule-gradle`**: 같은 소스(`base="tests/variants/multimodule", drop=["pom.xml","common/pom.xml","batch-app/pom.xml","cron-app/pom.xml"]`) + `settings.gradle`(`include 'common', 'batch-app', 'cron-app'`), 루트 `build.gradle`(`subprojects { apply plugin: 'java'; java { sourceCompatibility = JavaVersion.VERSION_11 } }`), `batch-app/build.gradle`(`sourceSets { main { java { srcDirs = ['src/java'] } resources { srcDirs = ['src/res'] } } }`, `implementation project(':common')`), `cron-app/build.gradle`.
  - **`legacy-ant`**(Ant, Java 8, plain): `build.xml`(`<project name="legacy-ant" default="jar">`, `<property file="build.properties"/>`(`src.dir=src`, `build.dir=build`, `lib.dir=lib`), `<path id="cp"><fileset dir="${lib.dir}" includes="*.jar"/></path>`, 대상 `clean`·`compile`(`<javac srcdir="${src.dir}" destdir="${build.dir}/classes" release="8" classpathref="cp" includeantruntime="false"/>` + `<copy todir="${build.dir}/classes"><fileset dir="${src.dir}" excludes="**/*.java"/></copy>`)·`jar`(`depends="compile"`, `<jar destfile="${build.dir}/legacy-ant.jar" basedir="${build.dir}/classes"/>`)), `.classpath`·`.project`도 함께 둔다(Ant 우선 검증). 소스 `src/com/example/legacy/{TimerMain(F8 Timer, `tests/java-executor`의 Timer 사이트와 같은 모양), CronMain(F9 cron4j 하드코딩 "0 3 * * *" + 동거 매분 → agent fire·suppress)}.java` + `app.properties`(DB 키, classpath 파일). `lib.txt`: `com.mysql:mysql-connector-j:8.0.33`, `it.sauronsoftware.cron4j:cron4j:2.2.5`, `org.slf4j:slf4j-api:1.7.36`, `org.slf4j:slf4j-simple:1.7.36`, `junit:junit:4.13.2`(테스트 전용 jar 제외 검증용), `org.hamcrest:hamcrest-core:1.3`. DB `legacydb`. `variant.json`: `build=ant, java_release=8, adapter=plain_java17, forms=[F8,F9], test_source_root=bbtg-test/java, lib=lib.txt, jdk={"build":"J8","tool":"J17"}`.
  - **`legacy-eclipse`**(Eclipse, Java 8, Spring 5.3.39 + Batch 4.3.10 비 Boot): `.project`(`org.eclipse.jdt.core.javanature`), `.classpath`(`<classpathentry kind="src" path="src"/>`, `kind="con" path="org.eclipse.jdt.launching.JRE_CONTAINER/org.eclipse.jdt.internal.debug.ui.launcher.StandardVMType/JavaSE-1.8"`, `kind="con" path="org.eclipse.jdt.junit.JUNIT_CONTAINER/4"`, lib 항목은 `lib.txt` 좌표 jar마다 `kind="lib" path="lib/<a>-<v>.jar"`, `kind="output" path="bin"`), `.settings/org.eclipse.jdt.core.prefs`(`org.eclipse.jdt.core.compiler.compliance=1.8`, `…codegen.targetPlatform=1.8`, `…source=1.8`), `.settings/org.eclipse.core.resources.prefs`(`encoding//src/com/example/eclipse/Messages.java=MS949`), `src/com/example/eclipse/{BatchMain(F2 CommandLineJobRunner XML Job `exportJob`), OneShotMain(F9 one_shot), Messages(MS949 인코딩 파일 — 한글 리터럴 1개, 실제 MS949 바이트로 저장)}.java`, `src/jobs.xml`, `src/app.properties`. `lib.txt`(**15줄, 이 순서 — `.classpath` `lib` 항목 순서와 같고 Task 20 selftest가 정확한 basename 목록으로 단언**): `spring-context-5.3.39.jar`, `spring-beans-5.3.39.jar`, `spring-core-5.3.39.jar`, `spring-jdbc-5.3.39.jar`, `spring-tx-5.3.39.jar`, `spring-aop-5.3.39.jar`, `spring-expression-5.3.39.jar`, `spring-batch-core-4.3.10.jar`, `spring-batch-infrastructure-4.3.10.jar`, `spring-retry-1.3.4.jar`, `mysql-connector-j-8.0.33.jar`, `slf4j-api-1.7.36.jar`, `slf4j-simple-1.7.36.jar`, `commons-logging-1.2.jar`(Spring 5 전이), `micrometer-core-1.9.17.jar`(Batch 4.3 전이). DB `eclipsedb`. `variant.json`: `build=eclipse, java_release=8, adapter=spring5, forms=[F2,F9], test_source_root=bbtg-test/java, lib=lib.txt, jdk={"build":"J8","tool":"J17"}`. `.classpath` `var` 변형은 E2E-V6가 스크래치에서 `<classpathentry kind="var" path="MYLIB/extra.jar"/>`를 더해 만든다(fixture 원본에는 없음).
  - 모든 fixture `src/**`에 `schema.sql`(효과 테이블 DDL)과 기준 fixture의 비즈니스 로직을 그대로 이식한다. Boot 2·Spring 5 이식은 `jakarta.*`→`javax.*`, Batch 5 API→4 API만 바꾼다.
- 기대 판정(Task 2 하네스가 단언): `springboot2-*` → runtime boot/adapter boot2, `spring5-*`·`legacy-eclipse` → spring/spring5, `gradle-*`·`legacy-ant` → 기준 fixture와 같은 runtime(plain_java17 또는 spring6), `multimodule*` → batch-app spring6, cron-app plain_java17. Java 수준: 8/8/11/11/17/21/11/11/8/8 (위 순서).

- [ ] **Step 1: 기준 fixture 이식** — 10개 디렉터리를 만들고 위 계약대로 소스·빌드 파일·`variant.json`·`lib.txt`를 쓴다. `gradle-*`·`multimodule-gradle`은 `base`·`drop`과 자기 빌드 파일만 둔다.
- [ ] **Step 2: 로컬 빌드 검증(스크래치 사본에서)** — scratch 스크립트 `build-variants.sh`가 각 fixture를 임시 디렉터리로 복사하고(`gradle-*`는 base 합성, `legacy-*`는 `mvn -q dependency:copy -Dartifact=<g:a:v> -DoutputDirectory=lib`로 `lib/` 채움) 빌드한다: Maven → `J17 mvn -q -DskipTests package`, Gradle → `J17 gradle -q jar`(`gradle-java-executor`는 J21), Ant → Task 2 전이라 `J17/bin/javac --release 8 -Xlint:-options -cp 'lib/*' -d /tmp/x src/**/*.java`로 컴파일만(**JDK 8 javac에는 `--release`가 없다** — 도구 JDK는 17, 산출 class major 52를 `struct.unpack`으로 확인), Eclipse → `J17/bin/javac --release 8 -encoding UTF-8 -cp 'lib/*'`로 **`Messages.java`를 뺀** 컴파일(MS949 파일은 Task 20이 인코딩 처리; 이 단계에서는 `-encoding MS949`로 그 파일만 따로 컴파일되는지 확인). 기대: 모두 rc 0. 결과를 보고서에 적는다.
- [ ] **Step 3: 원본 불변 확인** — `git status --short tests/variants`에 스크래치 빌드 산출물(`target/`·`build/`·`lib/*.jar`·`bin/`)이 없음. `tests/variants/.gitignore`에 `*/target/`, `*/build/`, `*/lib/*.jar`, `*/bin/`, `*/.bbtg/`를 둔다.
- [ ] **Step 4: Commit** — `test(forms-4d): add tests/variants fixtures (10) with variant.json and lib.txt`

---

### Task 2: 바깥 루프 — variants E2E 하네스(E2E-V1~V8) + batch/scheduled `--fixture` + forms `--fixture-map` + run_tests variants 케이스 (red)

**REQ-IDs:** REQ-585a, 586a·b, 587a, 588a·b, 589a·b·c, 597a·c, 598a·c, 599a, 600a·b, 602a, 603a·b, 604a·b, 605a, 606a, 594a

**Files:**
- Create: `tests/e2e/variants/run_e2e.py`, `tests/e2e/variants/README.md`, `tests/expected_java_release.py`, `tests/expected_red.py`(R-19)
- Modify: `tests/e2e/batch/run_e2e.py`(`--fixture`, XFAIL), `tests/e2e/scheduled/run_e2e.py`(`--fixture`, XFAIL), `tests/e2e/forms/run_e2e.py`(`--fixture-map`, `_prepare_workspace` 빌드 분기, XFAIL), `tests/e2e/{listener,dbjob}/run_e2e.py`(XFAIL만), `tests/run_tests.py`(variants FIXTURES 10 + 케이스 + XFAIL 집계), `tests/run_selftests.py`(`SUITE_TIMEOUTS` R-3)

**Interfaces:**
- Produces: `tests/e2e/variants/run_e2e.py` — `CASES = {"E2E-V1": case_v1, …, "E2E-V8": case_v8, "E2E-V-DOCS": case_docs}`, 플래그 `--all`, `--case <id>`(반복), `--keep`, `--self-check`(Docker 불필요), 환경 `BBTG_E2E_RUN_ID`. 로그 형식은 기존 하네스와 같다(`REQ-ID: 케이스 설명 ... PASS|FAIL`). 끝에 `E2E-V-ALL total <t>s (limit 5400s)`(REQ-605a, `--all`일 때만 강제) + 누수 검사(REQ-595). 상수 `ANT_VERSION = "1.10.15"`, `ANT_URL = "https://archive.apache.org/dist/ant/binaries/apache-ant-1.10.15-bin.tar.gz"`, `ANT_SHA512 = "<Task 0 baseline.md의 값>"`, `ANT_CACHE = Path.home() / ".cache/bbtg/ant"`; 함수 `ensure_ant() -> Path`(다운로드·sha512 대조·tar 추출·`ANT_HOME` 반환; 불일치면 파일을 지우고 `RuntimeError`), `ensure_image(name)`(`docker image inspect` 실패 시 `docker pull`, 실패면 FAIL), `fill_lib(ws, variant)`(`lib.txt` → `mvn -q dependency:copy` → `ws/lib/`), `materialize(variant_dir) -> Path`(base 복사 + drop + fixture 덮기 + frozen 덮기, Ruling R-4·R-5), `jdk_env(variant) -> dict`(`jdk.build`/`jdk.tool` → `BBTG_BUILD_JAVA_HOME`·`BBTG_TOOL_JAVA_HOME`·`JAVA_HOME`·`PATH`), `run_child_harness(argv, env) -> (rc, lines, workspace: Optional[Path])`(자식 하네스를 **항상 `--keep`으로** 띄우고 stdout의 `workspace: <path>` 줄을 파싱해 돌려준다 — 기존 batch·scheduled 하네스는 `--keep`이 없으면 `finally`에서 `shutil.rmtree(ws)`(`tests/e2e/batch/run_e2e.py:440`·`scheduled/run_e2e.py:519`)하므로 부모가 자식 작업공간을 볼 수 없다; 부모는 추가 단언 뒤 자기 `finally`에서 그 경로를 지운다).
- Produces: `tests/expected_red.py` — `EXPECTED_RED: dict = {case_id_or_label: owner_task_int}` + `def is_expected_red(case_id) -> bool`, `def xfail_summary(ids) -> str`. 소비자(공통 규칙, Global Constraints R-19): `run_tests.py`는 실패한 케이스 id가 `EXPECTED_RED`에 있으면 `⚠️ XFAIL <id> (owner Task n)`로 찍고 `total`에서 빼며, 그 id가 통과하면 `❌ <id>: unexpected pass — remove from tests/expected_red.py`로 실패. 다섯 E2E 하네스·variants 하네스의 `log()`는 라벨(`"E2E-F12: README KO/EN fixture table …"` 꼴 `<case>: <label>`)이 `EXPECTED_RED`에 있으면 `XFAIL`로 바꾼다. 요약 `Results: p/n passed, x xfail`. `--self-check`가 `EXPECTED_RED`의 모든 키가 실재 케이스 id·라벨인지 대조한다.
- Produces: batch·scheduled 하네스 `--fixture <dir>`: `FIXTURE`·`EXAMPLES`·DB 이름·패키지·기대 어댑터 id·Dockerfile `FROM`·Java 수준을 `Variant` 객체(`load_variant(dir)`, 기본값은 지금 상수)에서 읽는다. 플래그 없으면 지금 명령·단언 바이트 불변. `--fixture`가 있으면 `docs_check`는 `SKIP (docs checked by baseline run)` 로그(R-15). 작업공간을 만들면 stdout에 `workspace: <abs path>` 한 줄을 찍는다(`--keep`일 때 부모가 읽는다). `--self-check`에 `self_check_variant()`: 기본 Variant의 모든 필드가 지금 상수와 같고, `tests/variants/springboot2-batch/variant.json`을 읽은 Variant의 케이스 id·라벨 집합이 기본과 같음(R-16).
- Produces: forms 하네스 `--fixture-map F2=<dir>,F3=<dir>,F8=<dir>`: **키는 늘리지 않고 값만 덮는다** — `KIND_SRC["f2"|"f3"|"f8"]`의 fixture 경로·`EX_*` 고정 산출물·`BASE_PKG[kind]`·DB 튜플·기대 `runtime_image`·`adapter`·`java_release`·`build`·`lib_dir`를 Variant에서 덮으므로 `ALL_WS`·`PROJECT`·`NEEDS_WS`·`EXTRA_WORKSPACES`·`ORDER`의 키 집합과 `self_check()`의 집합 등식(`tests/e2e/forms/run_e2e.py:2591-2597`)은 그대로다. `_prepare_workspace(kind)`(356행)의 고정 `mvn -q -B -DskipTests package`(374행, `java_env()` = J17)는 `variant.build`로 분기한다: `maven` → 지금 명령, `gradle` → `[gradle_cmd(ws), "-q", "jar"|"bootJar"]`(`variant.runtime == "boot"`이면 bootJar), `ant`·`eclipse` → 사전 패키징 생략(`prepare-test-env --resolve-classpath`가 Ant 대상 실행·javac 컴파일을 맡는다). JDK는 `java_env_for(variant.jdk.build)`(J8·J11·J17·J21 경로 표, 기본 `java_env()`). `case_f2`·`case_f3`·`case_f8`만 대상(그 밖 kind에 매핑하면 argparse 오류). `--self-check`에 `self_check_fixture_map()`: 매핑을 적용해도 `set(ALL_WS)`·`ORDER`·`CASE_IDS`가 기본과 같고 `_build_argv(variant)`가 네 빌드 값에 대해 기대 argv(또는 `None` = 생략)를 내는지 단언.
- Produces: `tests/expected_java_release.py` — `EXPECTED = {"springboot-batch": (17, "eclipse-temurin:17-jre"), …(골든 11종), "springboot-jpa": (17, …), "spring-mybatis": (11, "eclipse-temurin:11-jre"), "forms-static/<app>": …(22개 — 선언이 있는 앱은 그 값, 없는 앱은 None → `java_level_unknown:` 기대), "java-cron-main/<7>": (17, …), "variants/<10>": (variant.json 값)}`(R-10). Task 5의 하네스 케이스가 읽는다.
- Produces: `tests/run_tests.py` `FIXTURES["variants/<name>"]`(10개, `build_system`·`src_root`·`base_package`·`pre_cases`): 정적 케이스(Docker 불필요) — `inspect-batch --list`(runtime·adapter·form·module 기대), `prepare-test-env`(runtime 섹션 `build`·`java_release`·`runtime_image`·`modules[*].path`, `legacy-*`는 `lib/` 채운 스크래치에서), `multimodule*`는 `--module` 없는 오류 + `--module batch-app`/`cron-app`, `legacy-eclipse` `var` 변형의 `build_unsupported: eclipse classpath variable MYLIB`. 케이스 id 접두 `inspect-batch(variants/<name>)`·`prepare-test-env(variants/<name>)`. 모든 케이스 id·REQ 태그 목록을 보고서에 적는다(최종 수치의 근거).

- [ ] **Step 1: variants 하네스 작성** — 케이스 내용은 spec §12.2 표 그대로(REQ 태그 포함):
  - V1: `python3 tests/e2e/batch/run_e2e.py --all --keep --fixture tests/variants/springboot2-batch`(J17 접두, `BBTG_E2E_RUN_ID` 전달, `run_child_harness`) 자식 실행 → 자식 stdout의 모든 `… PASS|FAIL|XFAIL` 줄을 그대로 다시 로그하고 FAIL이 하나라도 있으면 V1 FAIL. 추가 단언(부모가 `workspace:` 경로에서 읽는다): 자식 작업공간의 run record/launch 로그에 `--spring.batch.job.names=`가 있고 Dockerfile `FROM eclipse-temurin:8-jre`. 단언 뒤 부모 `finally`가 그 작업공간을 `shutil.rmtree`한다(`--keep`을 받은 variants 실행만 남긴다).
  - V2: `tests/e2e/forms/run_e2e.py --case E2E-F2 --case E2E-F3 --fixture-map F2=tests/variants/spring5-batch-plain,F3=tests/variants/spring5-quartz-plain` + runtime.json `java_release==11`, `runtime_image=="eclipse-temurin:11-jre"`, `adapter=="spring5"`.
  - V3: `--case E2E-F2 --case E2E-F8 --fixture-map F2=tests/variants/gradle-batch-plain,F8=tests/variants/gradle-java-executor` + `build=="gradle"`, `strategy=="copy_dependencies"`, `build/bbtg-lib` 존재, **artifactId 집합**(`<artifactId>-<version>.jar`에서 버전을 뗀 것) == 기준 fixture(`tests/spring-batch-plain`을 스크래치에서 `mvn -q -DskipTests package dependency:copy-dependencies -DincludeScope=runtime -DoutputDirectory=target/bbtg-lib`로 만든 `target/bbtg-lib`)의 artifactId 집합이고 버전이 다른 artifactId는 `version differences: a (5.3.39 vs 5.3.40)` 꼴로 로그에만 기록(R-25), F8 `runtime_image=="eclipse-temurin:21-jre"`, agent 신호 `BBTG_AGENT ready`, 커버리지 리포트 디렉터리 존재(Review Focus 5).
  - V4: `multimodule`·`multimodule-gradle` 각각 — `inspect-batch --list` 엔트리의 `module` 값 집합 == `{"batch-app","cron-app"}`, `common` 엔트리 0, `prepare-test-env --path .`(모듈 미지정) rc 2 + stderr에 `batch-app, cron-app`; `--module batch-app` 뒤 `plan-tests`·`derive-test-data`·`scan-test-assets`를 `--layout .bbtg/artifacts/test-env/runtime.json`으로 실행해 `src/java` 엔트리를 찾음(각 산출물에 `SettleMain` 또는 `settleJob` 포함); `run-batch-job` F2 green + JaCoCo exec + `batch-app/target/site/server-coverage` 존재; `--module cron-app` 뒤 `run-scheduled-job --build-agent` + F9 green.
  - V5: `legacy-ant` — `ensure_ant()` 뒤 `ANT_HOME` 전달, `prepare-test-env --resolve-classpath` → `build=="ant"`, `java_release==8`, `runtime_image=="eclipse-temurin:8-jre"`, `strategy=="copy_dependencies"`, `lib_dir==".bbtg/build/lib"`, `.bbtg/build/lib/classpath.txt` 존재·`000-`로 시작·`junit`/`hamcrest` 없음, Dockerfile entrypoint `-cp` 문자열이 `classpath.txt` 순서와 같음; `run-scheduled-job --build-agent` 뒤 F8·F9 테스트(`bbtg-test/java`) green, SUT 로그 `BBTG_AGENT ready … clock=yes`, `target/surefire-reports/TEST-*.xml` 존재, JaCoCo exec + 어댑터 `class_output_dirs`(legacy-ant 는 `build.xml`의 `<javac destdir>` = `build/classes` — Ruling R-17) 기준 리포트(`.bbtg/build/reports/server-coverage/index.html`).
  - V6: `legacy-eclipse` — `build=="eclipse"`, `strategy=="classes_dir"`, `app_artifact==".bbtg/build/classes"`, `.bbtg/build/classes/com/example/eclipse/Messages.class` 존재, `bin/` 미생성, Dockerfile `COPY .bbtg/build/classes/ /app/classes/`·`COPY .bbtg/build/lib /app/lib`, entrypoint `-cp` 문자열이 `/bbtg-overlay:/app/classes:` 뒤 `.bbtg/build/lib/classpath.txt` 순서(`/app/lib/000-…`)와 같음, `run-batch-job --probe-forms` → F2(Batch 4 메타: 테스트가 green이면 방언 판정 성공)·F9 one_shot green, `target/surefire-reports/TEST-*.xml` 존재(정규화 리포트, R-10), JaCoCo exec + 리포트 `.bbtg/build/reports/server-coverage/index.html`(classfiles = `.bbtg/build/classes`, 어댑터 `class_output_dirs`), `check-test-code --java-release 8 --runtime-json …` ERROR 0; `var` 변형: 스크래치 `.classpath`에 `<classpathentry kind="var" path="MYLIB/extra.jar"/>` 추가 후 `inspect-batch --list` 엔트리 사유 `build_unsupported: eclipse classpath variable MYLIB`, `--eclipse-var MYLIB=<lib dir>` + `extra.jar`(빈 jar를 하네스가 만든다) 지정 시 supported.
  - V7(정적, Docker 불필요): 임시 디렉터리 변형 6건 — `BBTG_TOOL_JAVA_HOME`=J11 + `legacy-ant`(release 8이지만 도구 17 요구) → `build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)`; 빈 디렉터리 + `src/main/java/A.java` → `build_unsupported: no build file`; `springboot2-batch` 사본에 `build.xml` 추가·`pom.xml` 삭제 → `inspect-batch --list` 엔트리 `generation: unsupported` + `build_unsupported: boot app requires maven or gradle (ant)`; `legacy-ant` 사본에서 `<javac release="8">`를 지우면 `java_level_unknown: .`, `--java-release 8`이면 supported + `java_release_source: user_flag`; `build.xml`에 `<jar>` 대상 둘 → `build_unsupported: ant target ambiguous (candidates: jar, jar2; use --ant-target)`; `spring-batch-plain` 사본에 `build.gradle` 추가 → runtime.json `build=="gradle"` + `warnings`에 `build_ambiguous`.
  - V8: `tests/e2e/scheduled/run_e2e.py --all --keep --fixture tests/variants/springboot2-scheduled`(V1과 같은 방식 — `run_child_harness`, 부모 단언 뒤 작업공간 삭제).
  - 공통: 각 케이스 뒤 fixture 원본 `git status --porcelain tests/variants`가 비어 있음(REQ-535), RUN_ID 잔여 0(REQ-595). `--self-check`: `CASES` 키 == `{"E2E-V1".."E2E-V8","E2E-V-DOCS"}`, 각 케이스 REQ 태그가 요구사항 매트릭스 4d 행과 일치, `ANT_SHA512`가 128 hex.
- [ ] **Step 2: batch·scheduled `--fixture`, forms `--fixture-map`** — 위 Interfaces대로. 기본 실행 불변은 `--self-check`로 고정한다.
- [ ] **Step 3: `--self-check` 네 하네스 실행** — `python3 tests/e2e/variants/run_e2e.py --self-check`, `tests/e2e/batch/run_e2e.py --self-check`, `scheduled`, `forms` → 모두 `self-check: n/n passed`.
- [ ] **Step 4: run_tests variants 케이스 + expected_java_release + expected_red** — 등록 뒤 `python3 tests/run_tests.py --fixture variants/springboot2-batch`처럼 fixture별로 돌려 red임을 확인(기능 전). 그 다음 red인 케이스 id 전부를 부록 B 소유 task와 함께 `tests/expected_red.py`에 적고(E2E 라벨 포함 — `grep -n HARNESS_RATIO tests/e2e/*/run_e2e.py`로 `HARNESS_RATIO` 의존 라벨을 찾아 소유 23, forms `E2E-F12` fixture 표 라벨 소유 24), `python3 tests/run_tests.py`(J17)가 `Results: 161/161 passed, <x> xfail`·exit 0, 기존 다섯 E2E 하네스의 `--self-check`가 통과함을 확인한다. 보고서에 `EXPECTED_RED` 전체(케이스 id → 소유 task)를 쓴다(부록 B와 같아야 한다).
- [ ] **Step 5: E2E red 확인** — `python3 tests/e2e/variants/run_e2e.py --case E2E-V7`(Docker 불필요)이 `XFAIL`(기능 없음 — `EXPECTED_RED`에 등록된 상태, exit 0)로 끝나고 누수 0·fixture 불변 단언은 PASS인지 확인한다; `EXPECTED_RED`에서 V7을 잠시 빼고 돌리면 FAIL·exit 1이어야 한다(매니페스트가 약화가 아님을 확인). V1~V6·V8은 Docker가 필요하므로 돌리지 않고 `EXPECTED_RED`에만 둔다.
- [ ] **Step 6: Commit** — `test(forms-4d): variants E2E harness (E2E-V1~V8), --fixture/--fixture-map, run_tests variants cases, expected_red manifest`

---

### Task 3: `common_lib/source_layout.py` — Module·Layout, Maven·Gradle 정적 해석

**REQ-IDs:** REQ-589a·b·c, 600a(모듈 단위 판정의 자료), 594a

**Files:**
- Create: `skills/common_lib/source_layout.py`, `skills/common_lib/selftest_parts/__init__.py`, `skills/common_lib/selftest_parts/source_layout.py`
- Modify: `skills/common_lib/selftest.py`(끝에 `from common_lib.selftest_parts import source_layout as _sp_layout; _sp_layout.run(check, _skips, J17)` — `J17`은 selftest가 이미 쓰는 JDK 탐색 결과)

**Interfaces:**
- Produces(spec §5.1 그대로):
  ```python
  @dataclass(frozen=True)
  class Module:
      path: str; name: str; source_roots: tuple; resource_roots: tuple; test_source_root: str; test_resource_root: str
      output_dir: str; java_release: Optional[int]; packaging: str          # "jar"|"war"|"pom"|"unknown"
      def root(self, project_root: Path) -> Path                              # project_root / path (path "." 이면 project_root)
      def to_json(self) -> dict                                               # runtime.json modules[*] (키 = 필드명)
  @dataclass(frozen=True)
  class Layout:
      build: str; root: Path; modules: tuple; warnings: tuple
      def module(self, path: str) -> Module                                   # 없으면 KeyError
      def targets(self) -> tuple                                              # packaging != "pom" 인 모듈
  class LayoutError(ValueError): """메시지는 build_unsupported: … 전문"""
  MAVEN_DEFAULTS = dict(source_roots=("src/main/java",), resource_roots=("src/main/resources",), test_source_root="src/test/java", test_resource_root="src/test/resources", output_dir="target/classes")
  GRADLE_DEFAULTS = dict(..., output_dir="build/classes/java/main")
  BBTG_TEST_ROOT = "bbtg-test/java"; BBTG_TEST_RESOURCES = "bbtg-test/resources"           # Ant·Eclipse (§5.4)
  def maven_layout(root: Path, profiles=(), max_depth: int = 4) -> Layout
  def gradle_layout(root: Path) -> Layout
  def single_module(build: str, root: Path, name: str, **fields) -> Layout         # Ant·Eclipse 어댑터가 쓴다 (모듈 ".")
  def default_layout(root: Path, build: str = "maven") -> Layout                   # HTTP 호환 폴백 (layout=None 인 소비자용)
  def from_runtime_json(data: dict, root: Path) -> Optional[Layout]                # runtime.json modules → Layout (R-12)
  def java_release_of(root: Path, module: Module, build: str) -> Optional[int]     # §6.1 Maven·Gradle 행 (Ant·Eclipse 는 모델이 넣는다)
  def gradle_task_path(module: Module, task: str) -> str                           # R-21: path "." → task, 그 밖 → module.name + ":" + task
  ```
  - Maven(§5.2): `<modules><module>` 재귀 깊이 4, `<profiles>` 안 모듈은 `profiles`에 든 id만, `pom` 패키징은 `packaging="pom"`으로 남기되 `targets()`에서 제외. `<build><sourceDirectory>`·`<resources><resource><directory>`·`<testSourceDirectory>`·`<testResources>`·`build-helper-maven-plugin`의 `add-source`/`add-resource` `<source>`/`<directory>`. `${project.basedir}`·`${basedir}`는 모듈 루트, 그 밖 `${x}`는 (자식→저장소 안 부모) `<properties>`에서 해석, 미해석이면 `LayoutError("build_unsupported: maven property unresolved: <x>")`. 부모 상속은 `<parent><relativePath>`(기본 `../pom.xml`)가 저장소 안에 있을 때만; 밖이면 기본값 + 경고 `maven_parent_outside_repo: <relativePath>`.
  - Gradle(§5.3): `settings.gradle(.kts)`의 `include("a", "b")`·`include 'a', 'b'`·`include(":a")` 리터럴, `project(':x').projectDir = file('y')` 리터럴. 루프·변수·`listOf(...)` 계산식이 있으면 경고 `gradle_settings_dynamic` + 하위 디렉터리 중 `build.gradle(.kts)`가 있는 곳(깊이 2)을 모듈로. `sourceSets { main { java { srcDirs = ['a','b'] | srcDir 'a' } resources { … } } }` 리터럴, 계산식이면 `LayoutError("build_unsupported: gradle sourceSets dynamic")`. 모듈 `name`의 정규형(R-21): 루트(`path == "."`)는 `rootProject.name`(없으면 디렉터리 이름), 그 밖은 선행 콜론을 포함한 Gradle project path(`:batch-app`, `include(':a:b')` → `:a:b`, `project(':x').projectDir = file('custom/dir')` → `path "custom/dir"`·`name ":x"`). 태스크 경로는 `gradle_task_path(module, task)` 하나로만 만든다(`bootJar` / `:batch-app:bootJar` / `:a:b:test`).
  - `java_release_of`(§6.1): Maven `maven.compiler.release` → compiler-plugin `<release>` → `java.version` → `maven.compiler.target` → `maven.compiler.source`(자식 없으면 저장소 안 부모); Gradle `toolchain { languageVersion = JavaLanguageVersion.of(N) }` → `options.release = N`/`options.release.set(N)` → `targetCompatibility` → `sourceCompatibility`(`'1.8'`, `JavaVersion.VERSION_1_8`, `8`, `17` 모두; **프로젝트 수준 `sourceCompatibility = 17` 관례형(Gradle ≤ 8)과 `java { sourceCompatibility = JavaVersion.VERSION_17 }` 블록형(Gradle 9 — R-1) 둘 다**; 하위 프로젝트에 없으면 루트 `allprojects`·`subprojects` 블록). 정규화는 Task 5의 `java_level.parse_release`를 쓴다 — Task 3에서는 `source_layout._parse_release`로 두고 Task 5가 import로 바꾼다("1.8"→8, "1.N"→N).

- [ ] **Step 1: 실패하는 selftest 작성(`selftest_parts/source_layout.py`)** — 임시 디렉터리에 합성 pom/gradle을 쓰고 단언한다(이름 그대로):
  - `REQ-589a: maven <modules> recursion depth 4, pom packaging excluded from targets` — 루트(pom) → `a`(pom) → `a/b`(jar) → `modules` 경로 집합 `{".", "a", "a/b"}`, `targets()` 경로 `("a/b",)`.
  - `REQ-589a: maven profile modules only when profile enabled` — `<profiles><profile><id>extra</id><modules><module>x</module>` → `maven_layout(root)` 에 `x` 없음, `maven_layout(root, profiles=("extra",))`에 있음.
  - `REQ-589c: maven sourceDirectory/resources/testSourceDirectory/build-helper add-source` — `src/java`·`src/res`·`src/t`·`gen/java` → `source_roots == ("src/java", "gen/java")`, `resource_roots == ("src/res",)`, `test_source_root == "src/t"`.
  - `REQ-589c: ${project.basedir}/${basedir}/<properties> resolved, unresolved → build_unsupported: maven property unresolved: foo`.
  - `REQ-589a: parent relativePath inside repo inherits sourceDirectory; outside repo → defaults + warning maven_parent_outside_repo`.
  - `REQ-589b: gradle settings include literals + project(':x').projectDir` → `{".", "common", "batch-app", "custom/dir"}`; 모듈 name `":batch-app"`, 루트 name == `rootProject.name`, `custom/dir` 모듈 name `":x"`.
  - `REQ-589b: gradle_task_path — root → "bootJar"; :batch-app → ":batch-app:bootJar"; include(':a:b') → ":a:b:test"; projectDir-redirected ":x" → ":x:bootJar"`(정확한 문자열 4건, `::` 포함 금지 단언).
  - `REQ-589b: gradle dynamic include → warning gradle_settings_dynamic + subdirs with build.gradle`.
  - `REQ-589c: gradle sourceSets literals (srcDirs list, srcDir call); dynamic → build_unsupported: gradle sourceSets dynamic`.
  - `REQ-600a: java_release_of maven order release>plugin release>java.version>target>source, parent inherit, "1.8"→8`(5 케이스 표).
  - `REQ-600a: java_release_of gradle toolchain>options.release>targetCompatibility>sourceCompatibility, VERSION_1_8→8, allprojects fallback`(5 케이스) + `REQ-600a: gradle java { sourceCompatibility = JavaVersion.VERSION_17 } block form → 17; java { targetCompatibility = '11' } → 11; subprojects { java { … VERSION_11 } } → 11`(블록형 3 케이스 — R-1).
  - `REQ-594a: existing fixtures all single module "." with MAVEN/GRADLE defaults` **(green before and after)** — `tests/{springboot-batch,…골든 11, java-cron-main/*, springboot-jpa}` → `tuple(m.path for m in layout.modules) == (".",)`, `source_roots == ("src/main/java",)`, `springboot-jpa`는 `output_dir == "build/classes/java/main"`.
  - `REQ-600a: expected_java_release table matches java_release_of for every fixture` — `tests/expected_java_release.py` 전체(variants는 Task 1 디렉터리의 빌드 파일로; `legacy-*`는 Task 19·20 전이라 이 검사에서 `build in ("ant","eclipse")` 항목은 건너뛰고 보고서에 적는다).
- [ ] **Step 2: red 확인** — J17 접두 `python3 tests/run_selftests.py --skill common_lib` → 새 검사 실패(`ModuleNotFoundError`).
- [ ] **Step 3: 구현** — 위 시그니처대로. XML은 `xml.etree.ElementTree`(네임스페이스 `{http://maven.apache.org/POM/4.0.0}` 제거), Gradle은 정규식 리터럴만. 다른 common_lib 모듈을 import하지 않는다(build_adapters가 이것을 import한다).
- [ ] **Step 4: green** — `--skill common_lib` 통과, `python3 tests/run_tests.py`(J17) 기준선 유지, `python3 -m compileall -q skills tests`.
- [ ] **Step 5: Commit** — `feat(forms-4d): source_layout — Module/Layout with Maven/Gradle static module and root resolution`

---

### Task 4: `common_lib/build_adapters/` 핵심 — 계약·레지스트리(D10)·Maven·Gradle 어댑터·사유 목록

**REQ-IDs:** REQ-599a·b·c·d, 587b(초안), 597c·598c(탐지만), 604b(`-pl`·`:M:` argv)

**Files:**
- Create: `skills/common_lib/build_adapters/{__init__,base,reasons,registry,maven,gradle,ant,eclipse}.py`, `skills/common_lib/selftest_parts/build_adapters.py`
- Modify: `skills/common_lib/runtime_adapters/base.py`(`COPY_DEPS` → `build_adapters.maven.COPY_DEPS` 재노출 import만), `skills/common_lib/selftest.py`(parts 호출)

**Interfaces:**
- Produces(`base.py`, spec §3.1):
  ```python
  @dataclass
  class BuildStep:
      argv: Optional[list]; cwd: Path; env: dict = field(default_factory=dict); timeout: int = 900
      call: Optional[Callable[[], None]] = None; label: str = ""          # argv 또는 call 중 하나
  @dataclass
  class ClasspathResult:
      strategy: str                      # boot_fat_jar | runnable_jar | copy_dependencies | classes_dir
      app_artifact: Optional[str]        # 프로젝트 루트 기준 상대, 모듈 접두 포함 (jar 또는 classes 디렉터리) — R-22, 렌더러는 접두를 덧붙이지 않는다
      lib_dir: Optional[str]             # 프로젝트 루트 기준 상대, 모듈 접두 포함 — R-22
      entries: tuple = ()                # Ant·Eclipse 순서 보존 항목(NNN-<basename>), Maven·Gradle 은 ()
      checks: dict = field(default_factory=dict)
  @dataclass
  class BuildOptions:                    # build_cli(Task 14) 가 argparse → 이 객체로 바꾼다. 필드 이름 = 플래그 이름의 snake_case
      build: Optional[str] = None; module: Optional[str] = None; maven_profiles: tuple = (); ant_file: Optional[str] = None
      ant_target: Optional[str] = None; ant_properties: tuple = (); eclipse_workspace: Optional[str] = None
      eclipse_vars: dict = field(default_factory=dict); eclipse_userlibs: dict = field(default_factory=dict)
      test_root: Optional[str] = None; test_lib_dir: Optional[str] = None; java_release: Optional[int] = None
      boot_major: Optional[int] = None; build_java_home: Optional[str] = None; tool_java_home: Optional[str] = None
      run_id: Optional[str] = None; dialect: str = "mysql"                # R-28: 실행기가 채우고 Ant·Eclipse test_step 이 읽는다 (플래그 아님)
  class BuildUnsupported(Exception): """str(exc) 는 build_unsupported: 전문 (reasons.py 목록 중 하나)"""
  class BuildFailed(Exception): """str(exc) 는 build_failed: 전문 + 출력 꼬리"""
  class BuildAdapter(abc.ABC):
      id: str
      def detect(self, root: Path, opts: Optional[BuildOptions] = None) -> Optional[Evidence]   # runtime_adapters.base.Evidence 재사용; opts 는 --ant-file 등 탐지에 영향을 주는 옵션 (R-24)
      def legacy_argv(self, packaging: str) -> list                   # R-20: coverage_tools.package_command 호환용 고정 argv (파일 시스템 안 봄)
      def layout(self, root: Path, opts: BuildOptions) -> Layout
      def java_release(self, root: Path, module: Module, opts: BuildOptions) -> Optional[int]
      def package(self, root: Path, module: Module, packaging: str, opts: BuildOptions) -> BuildStep   # packaging ∈ {"boot_fat_jar","plain_jar"} 둘뿐 (R-23 — Eclipse 는 plain_jar 에서 컴파일한다)
      def runtime_classpath(self, root: Path, module: Module, opts: BuildOptions, resolve: bool, runner=None) -> ClasspathResult
      def test_step(self, root: Path, module: Module, test_classes: str, invocation: dict, sys_props: list, env: dict, opts: BuildOptions) -> BuildStep
      def test_reports_dir(self, root: Path, module: Module, run_id: str) -> Path
      def class_output_dirs(self, root: Path, module: Module) -> list
      def coverage_report_dir(self, root: Path, module: Module) -> Path
      def dependencies(self, root: Path, module: Module) -> dict          # artifactId → version ("" 이면 버전 미상)
  def run_build_step(step: BuildStep) -> None      # argv → coverage_tools.run_step(argv, cwd, label, env=run_env(argv, {**os.environ, **env})); call → call()
  def app_artifact_path(root, cp: ClasspathResult) -> Optional[Path]
  ```
- Produces(`reasons.py`): `BUILD_UNSUPPORTED_MESSAGES: tuple` — spec §3~§4의 전 문구를 `%s` 자리표시자 형태로 열거(`"build_unsupported: no build file"`, `"build_unsupported: boot app requires maven or gradle (%s)"`, `"build_unsupported: gradle not found"`, `"build_unsupported: gradle jar ambiguous"`, `"build_unsupported: maven property unresolved: %s"`, `"build_unsupported: gradle sourceSets dynamic"`, `"build_unsupported: ant property unresolved: %s"`, `"build_unsupported: ant target ambiguous (candidates: %s; use --ant-target)"`, `"build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)"`, `"build_unsupported: eclipse project managed by m2e/buildship but build file missing"`, `"build_unsupported: eclipse project reference %s (use --eclipse-workspace)"`, `"build_unsupported: eclipse lib missing: %s"`, `"build_unsupported: eclipse classpath variable %s"`, `"build_unsupported: eclipse user library %s"`, `"build_unsupported: eclipse container %s"`, `"build_unsupported: tool JDK %d < required %d (use --tool-java-home)"`, `"build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)"`, `"build_unsupported: %s build does not support --test-task/--test-cmd (ant/eclipse test task option)"`), `def reason(template, *args) -> str`(목록에 없는 템플릿이면 `AssertionError`), `WARNINGS = ("build_ambiguous", "gradle_settings_dynamic", "maven_parent_outside_repo", "boot_version_unknown", "entry_name_qualified", "unverified_runtime")`.
- Produces(`registry.py`): `ADAPTERS: list = [GradleAdapter, MavenAdapter, AntAdapter, EclipseAdapter]`, `register(cls)`·`unregister(id)`·`by_id(id)`(런타임 registry와 같은 모양), `classify(root: Path, override: Optional[str] = None, opts: Optional[BuildOptions] = None) -> dict` → `{"build": id|None, "adapter": cls|None, "evidence": {id: reasons}, "warnings": [...], "reason": None|"build_unsupported: no build file"}`. D10: `override`면 그 어댑터(`detect`가 None이어도 선택, `evidence`에 `user_flag`), 아니면 ADAPTERS 순서로 첫 `detect(root, opts)` 성공(R-24 — `opts.ant_file`이 가리키는 파일이 있으면 루트 `build.xml` 없이도 Ant); Gradle·Maven 둘 다 성공이면 `warnings += ["build_ambiguous: gradle and maven build files both present (gradle chosen)"]`.
- Produces(`maven.py`): `COPY_DEPS = ["mvn","-q","dependency:copy-dependencies","-DincludeScope=runtime","-DoutputDirectory=target/bbtg-lib"]`(이동), `MavenAdapter.id="maven"`; `detect` = `pom.xml`(score 10) 또는 `mvnw`(+1); `layout` = `source_layout.maven_layout(root, opts.maven_profiles)`; `package`: boot_fat_jar `["mvn","-q","-DskipTests"] + pl + ["package"]`(pl = `[]` if module.path=="." else `["-pl", module.path, "-am"]`, 프로필은 `-P<p>` 추가), plain_jar 같은 argv(R-2), `mvnw`가 있으면 `./mvnw`(기존 `build_test_command` 규칙과 같음 — 단, `package`는 기존 `package_command`가 `mvn` 고정이므로 모듈 `.`에서는 **`mvn` 고정 유지**); `runtime_classpath(resolve=False)` → `ClasspathResult("copy_dependencies", <module>/target/<artifact>.jar 예측 or None, "<module>/target/bbtg-lib")`, `resolve=True` → 기존 `resolve_nonboot_classpath`의 jar_checks·runnable 판정 + `COPY_DEPS`(+pl) 실행(runner 주입), 결과 `lib_dir = "<module>/target/bbtg-lib"`(모듈 `.`이면 `"target/bbtg-lib"` 바이트 동일); `test_step` = 모듈 `.`이면 **기존 `coverage_tools.build_test_command(root, invocation, test_classes, sys_props)` 호출 결과 그대로**(raw 모드·`-pl .`·프로필 포함), 멀티 모듈이면 `[wrapper, "-pl", M, "-am", task] + [-P…] + ["-Dtest=…", "-Dsurefire.failIfNoSpecifiedTests=false"] + sys_props`; `test_reports_dir` = `<module>/target/surefire-reports`; `class_output_dirs` = `[<module>/target/classes]`; `coverage_report_dir` = `<module>/target/site/server-coverage`; `dependencies` = `<dependency>`의 artifactId→version(`<properties>`·저장소 안 부모·`<dependencyManagement>`·BOM `<version>` 해석; 미해석은 `""`).
- Produces(`gradle.py`): `GradleAdapter.id="gradle"`; `detect` = `build.gradle(.kts)`(10) 또는 `gradlew`(+1); `gradle_cmd(root)` → `./gradlew` 또는 PATH `gradle`, 둘 다 없으면 `BuildUnsupported(gradle not found)`; `package` boot `[cmd,"-q", gradle_task_path(module,"bootJar")]`(R-21: 루트 `bootJar`, 하위 `:batch-app:bootJar`; 모듈 `.`이고 래퍼가 있으면 기존 `["./gradlew","-q","bootJar"]` 바이트 동일), plain → Task 17(init script) 전까지 `[cmd,"-q",gradle_task_path(module,"jar")]`; `legacy_argv("boot_fat_jar") == ["./gradlew","-q","bootJar"]`, `legacy_argv("plain_jar") == ["./gradlew","-q","jar"]`(R-20 — 고정 리터럴, 영구); `test_step` 모듈 `.` = 기존 `build_test_command` 결과, 멀티 모듈 = `[cmd, gradle_task_path(module, task), rerun_flag, "--tests", cls…] + sys_props`; `test_reports_dir` = `<module>/build/test-results/<task>`; `class_output_dirs` = `[<module>/build/classes/java/main]`; `coverage_report_dir` = `<module>/build/reports/server-coverage`; `dependencies` = `implementation|api|runtimeOnly|compileOnly('g:a:v')` 리터럴 + `spring.version` 류 변수 치환 + Boot 플러그인 BOM(`plugins { id 'org.springframework.boot' version 'x' }` → `spring-boot`→x).
- Produces(`ant.py`·`eclipse.py`, 이 Task는 탐지만): `AntAdapter.id="ant"`, `detect(root, opts)` = `root/build.xml` 존재 또는 `opts and opts.ant_file`이 가리키는 파일 존재(루트 기준 상대·절대 모두; score 10, evidence `ant_file: <path>`) — R-24; `EclipseAdapter.id="eclipse"`, `detect` = `.classpath` + `.project`에 `org.eclipse.jdt.core.javanature`(10), m2e/buildship 컨테이너가 있고 빌드 파일이 없으면 `detect`는 성공하되 `layout`이 `BuildUnsupported(eclipse project managed by m2e/buildship but build file missing)`. 그 밖 메서드는 `NotImplementedError("Task 19/20")` — Task 19·20이 채운다.
- Produces(`coverage_tools.package_command(build, runtime)` 호환, R-20): 본체를 `registry.by_id(build)().legacy_argv(<runtime 어댑터 packaging()>)`로 바꾼다 — **파일 시스템을 보지 않는 고정 argv**라 저장소 루트에 `gradlew`가 없어도(실측 없음) `["./gradlew","-q","bootJar"]` 바이트 동일. 런타임 어댑터에 `packaging() -> str`(Boot `"boot_fat_jar"`, NonBoot `"plain_jar"`)을 더하고 `package_command(build)`는 HTTP 파이프라인·기존 오류 문구 호환용으로만 남긴다(§3.2). 실행기는 Task 16부터 `adapter.package(...)`를 쓴다.

- [ ] **Step 1: 실패하는 selftest 작성(`selftest_parts/build_adapters.py`)**:
  - `REQ-599a: classify priority table` — 임시 디렉터리 8조합 표: `{pom}`→maven, `{build.gradle}`→gradle, `{pom, build.gradle}`→gradle + `build_ambiguous`, `{build.xml}`→ant, `{build.xml, .classpath+.project}`→ant, `{.classpath+.project}`→eclipse, `{}`→`reason=="build_unsupported: no build file"`, `override="ant"` + `{pom}`→ant + evidence `user_flag`, `{subdir/custom.xml}`(루트 `build.xml` 없음) + `opts=BuildOptions(ant_file="subdir/custom.xml")`→ant + evidence `ant_file`(R-24; 같은 디렉터리에 `opts` 없이 돌리면 `no build file`).
  - `REQ-599a: eclipse m2e container without pom → build_unsupported: eclipse project managed by m2e/buildship but build file missing`.
  - `REQ-599b: fake build adapter registered → classify picks it without changing executor code` — `register(FakeBuild)`(id `fake_build`, `detect` = `bbtg-fake.build` 파일) → `classify(root)["build"] == "fake_build"`; `unregister`.
  - `REQ-599b: every BuildAdapter contract method present on all ADAPTERS with identical parameter names`(메서드 이름 집합 == 계약 12개 — `detect`·`legacy_argv`·`layout`·`java_release`·`package`·`runtime_classpath`·`test_step`·`test_reports_dir`·`class_output_dirs`·`coverage_report_dir`·`dependencies` + `id`; 각 메서드의 `inspect.signature(...).parameters` 이름 튜플이 `BuildAdapter`와 같음 — R-28).
  - `REQ-599c: BuildOptions field names == spec §10.1 flag snake_case + run_id/dialect; defaults (dialect "mysql", run_id None)`.
  - `REQ-599c: maven module "." package/test argv byte-equal to 4c` **(green before and after)** — `MavenAdapter().package(root, mod, "boot_fat_jar", BuildOptions()).argv == ["mvn","-q","-DskipTests","package"]`, plain 같은 값; `test_step(... invocation=resolve_test_invocation(...), sys_props=["-Da=b"]).argv == build_test_command(root, invocation, "X,Y", ["-Da=b"])` — invocation 4종(task 기본, `--test-task maven:verify@it`, `--test-cmd "mvn x {tests}"`(raw → `bash -c`), scan blackbox) 각각; `coverage_tools.package_command("maven","boot") == ["mvn","-q","-DskipTests","package"]`, `("maven","spring")` 같음, `("gradle","boot") == ["./gradlew","-q","bootJar"]`, `("gradle","plain") == ["./gradlew","-q","jar"]`(R-20 — `legacy_argv` 경유, `cwd`에 `gradlew`가 없는 임시 디렉터리에서도 같음; 이 네 단언은 Task 17 뒤에도 그대로다).
  - `REQ-599c: GradleAdapter.package in a root without gradlew → PATH gradle; with gradlew → ./gradlew`(어댑터 경로는 파일 시스템을 본다 — 호환 함수와 구분).
  - `REQ-599c: gradle module "." test argv byte-equal to 4c (wrapper, --rerun flag, --tests)` **(green before and after)**.
  - `REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test`.
  - `REQ-599c: maven profile -Pprod in package/test argv`.
  - `REQ-599d: no secret in any BuildStep argv` — `sys_props`에 `-Dtest.db.password=secret`을 넣지 않는 `build_sys_props(password_env=True)` 결과로 `test_step` 생성 → `"secret" not in " ".join(argv)` and `env.get("BBTG_DB_PASSWORD") == "secret"`(env는 호출자가 `secret_env`로 넘김); maven·gradle 둘 다.
  - `REQ-599c: maven dependencies() resolves <properties>, parent, dependencyManagement; unresolved → ""` — 합성 pom: `spring-batch-core → "5.1.1"`, `${spring.version}` → `"6.1.14"`, 부모 관리 버전, 없는 `${x}` → `""`.
  - `REQ-587b: gradle dependencies() literals and boot plugin version`.
  - `REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; reason() rejects unknown template`.
  - `REQ-599a: runtime_classpath(resolve=False) lib_dir "target/bbtg-lib" for module "." and "batch-app/target/bbtg-lib" for module batch-app`.
  - `REQ-599c: classify(root)["build"] == coverage_tools.detect_build_system(root) for every maven/gradle fixture under tests/` **(green before and after — §3.6 두 판정 일치; `detect_build_system`은 바꾸지 않는다)**.
- [ ] **Step 2: red 확인** — `python3 tests/run_selftests.py --skill common_lib`.
- [ ] **Step 3: 구현** — 위 Interfaces. `runtime_adapters/base.py`의 `COPY_DEPS`는 `from common_lib.build_adapters.maven import COPY_DEPS`로 재노출(이 파일의 리터럴 제거 — 빌드 lint 대상). `resolve_nonboot_classpath`는 Task 16까지 그대로 두되 `COPY_DEPS`를 import로 쓴다.
- [ ] **Step 4: green + 회귀** — `--skill common_lib`, `python3 tests/run_tests.py`(J17), 골든 `python3 tests/forms_golden.py --compare inspect`·`--compare env` diff 0.
- [ ] **Step 5: Commit** — `feat(forms-4d): build_adapters — contract, registry (D10), maven/gradle adapters, closed reason list`

---

### Task 5: Java 수준·런타임 이미지·툴체인 분리(`java_level.py`·`toolchain.py`), MIN_RELEASE 분리, 신규 사유 접두

**REQ-IDs:** REQ-600a·b, 588a(`--release 8` 경로의 하한), 503(접두)

**Files:**
- Create: `skills/common_lib/java_level.py`, `skills/common_lib/toolchain.py`, `skills/common_lib/selftest_parts/java_level.py`
- Modify: `skills/common_lib/run_resources.py`(`MIN_RELEASE` → `MIN_TOOL_JAVAC = 17`·`MIN_TARGET_RELEASE = 8`, `build_override(..., tool_jdk)`), `skills/run-scheduled-job/cli.py:382-397`, `skills/run-listener-tests/cli.py:310-325`, `skills/run-dbjob-tests/cli.py:915-932`(사전 검사 분리), `skills/common_lib/forms.py`(`REASON_PREFIXES_FORMS` + 2), `skills/common_lib/source_layout.py`(`_parse_release` → `java_level.parse_release`), `tests/run_tests.py`(expected_java_release 하네스 케이스 등록 — Task 2가 만든 케이스의 기대값 소비)

**Interfaces:**
- Produces(`java_level.py`):
  ```python
  LTS = (8, 11, 17, 21); MIN_TARGET_RELEASE = 8; MAX_TARGET_RELEASE = 21; MIN_TOOL_JAVAC = 17
  class JavaLevelError(ValueError): """메시지 = java_level_unknown: <module> | java_level_unsupported: <n> (<module>)"""
  def parse_release(text) -> Optional[int]          # "1.8"→8, "8"→8, "17"→17, "JavaSE-1.8"→8, "JavaSE-17"→17, "J2SE-1.5"→5, "VERSION_1_8"→8, "VERSION_17"→17, "21-ea"→21, 그 밖 None
  def lts(n: int) -> int                             # LTS 중 n 이상 최솟값; n > 21 또는 n < 8 → JavaLevelError(java_level_unsupported)
  def runtime_image(n: int) -> str                   # "eclipse-temurin:%d-jre" % lts(n)
  def level_reason(n: Optional[int], module_path: str) -> Optional[str]   # None→"java_level_unknown: <module>", 범위 밖→"java_level_unsupported: <n> (<module>)", 아니면 None
  def resolve_release(detected: Optional[int], user_flag: Optional[int]) -> tuple   # (release, source) source ∈ {"build", "user_flag"}; 둘 다 None → (None, None)
  def javac_common_flags(tool_major: int, release: int) -> list   # ["-proc:full"] if tool_major >= 21 ; ["-Xlint:-options"] if release < 11 (순서 그대로, 둘 다 가능)
  ```
- Produces(`toolchain.py`):
  ```python
  @dataclass(frozen=True)
  class Jdk: home: Optional[str]; major: int          # home None = 호스트 PATH
  ENV_BUILD = "BBTG_BUILD_JAVA_HOME"; ENV_TOOL = "BBTG_TOOL_JAVA_HOME"
  def build_jdk(flag: Optional[str] = None, env=None) -> Jdk       # flag → env ENV_BUILD → 호스트(JAVA_HOME 또는 PATH javac)
  def tool_jdk(flag: Optional[str] = None, env=None) -> Jdk        # flag → env ENV_TOOL → 호스트
  def jdk_env(jdk: Jdk, base: Optional[dict] = None) -> dict       # home 있으면 JAVA_HOME=home, PATH=home/bin:<base PATH>; 없으면 base 사본
  def javac(jdk: Jdk) -> str; def java(jdk: Jdk) -> str            # home/bin/javac 또는 run_resources.find_javac()
  def tool_jdk_reason(tool: Jdk, java_release: int) -> Optional[str]   # major < max(17, java_release) → reasons.reason("build_unsupported: tool JDK %d < required %d (use --tool-java-home)", major, need)
  def javac_argv(tool: Jdk, release: int, extra: list) -> list          # [javac(tool), "--release", str(release), "-encoding", "UTF-8"] + javac_common_flags(tool.major, release) + extra
  from common_lib.java_level import javac_common_flags                  # 재노출 — 정의는 java_level.py 하나 (Global Constraints "javac 공통 규칙")
  ```
  `major`는 `run_resources.javac_major(javac 경로)`로 얻는다(실행 불가 0).
- Produces(`run_resources.py`): `MIN_TOOL_JAVAC = 17`, `MIN_TARGET_RELEASE = 8`, `MIN_RELEASE = MIN_TOOL_JAVAC`(호환 별칭, 새 코드 사용 금지). `build_override(project_dir, build, release, javac="javac", extra_sources=(), tool_major=None)`의 javac 호출은 `toolchain.javac_argv` 규칙(`-proc:full`·`-Xlint:-options`)을 따른다. 세 실행기의 `run_build_override` 사전 검사: `javac_major < MIN_TOOL_JAVAC` → 기존 문구, `release < MIN_TARGET_RELEASE` → `"SUT 대상 Java %d < %d — 지원 범위 밖"`, **17 하한 제거**(Boot 2 Java 8이 `build_override`까지 도달, R-3). `detect_java_release`는 시그니처만 유지(HTTP 호환)하고 docstring에 "배치 파이프라인은 source_layout 값을 쓴다"를 적는다.
- Produces(`forms.py`): `REASON_PREFIXES_FORMS += ("java_level_unknown:", "java_level_unsupported:")`.

- [ ] **Step 1: 실패하는 selftest 작성(`selftest_parts/java_level.py` + 실행기 스위트)**:
  - `REQ-600a: parse_release table`(위 10 입력 → 기대값 표).
  - `REQ-600a: lts/runtime_image 8→8, 9→11, 11→11, 12→17, 17→17, 18→21, 21→21; 22 → java_level_unsupported: 22; 7 → java_level_unsupported: 7`.
  - `REQ-600b: level_reason None → java_level_unknown: batch-app; resolve_release(None, 8) == (8, "user_flag"); (17, None) == (17, "build")`.
  - `REQ-600b: tool_jdk_reason(Jdk(None, 11), 8) == "build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)"; (17, 8) None; (17, 21) == "... 17 < required 21 ..."; (21, 21) None`.
  - `REQ-600b: javac_common_flags (17,8)→["-Xlint:-options"], (21,8)→["-proc:full","-Xlint:-options"], (21,17)→["-proc:full"], (17,17)→[]`.
  - `REQ-600b: build_jdk/tool_jdk precedence flag > env > host; jdk_env prepends PATH`(가짜 env dict).
  - `REQ-600b: "build JDK 8 + tool JDK 17" — jdk_env(build_jdk(J8)) JAVA_HOME ends with temurin-8.jdk/Contents/Home, javac(tool_jdk(J17)) major 17`(J8 없으면 SKIP 명시).
  - `REQ-503: forms.REASON_PREFIXES_FORMS contains java_level_unknown:/java_level_unsupported: and no overlap with dbjob prefixes` **(기존 검사 유지 + 확장)**.
  - run-scheduled-job·run-listener-tests·run-dbjob-tests selftest: `REQ-600b: --build-override precheck accepts release 8 with javac 17 (reaches build_override), rejects javac 11, rejects release 7` — `run_build_override`를 monkeypatch(`build_override`를 기록용 가짜로)해서 호출 여부·메시지 확인.
  - `tests/run_tests.py`: `expected_java_release(<fixture>)` 케이스 — Task 2가 등록한 케이스가 `prepare-test-env` 출력 `runtime.java_release`(비 Boot) 또는 `project.java_version`(Boot — 기존 문자열) 대조. 이 Task에서는 `java_level.parse_release(project.java_version) == EXPECTED[fixture][0]`만 green으로 만든다(runtime 필드는 Task 14).
- [ ] **Step 2: red 확인**.
- [ ] **Step 3: 구현** — 위 시그니처. `source_layout._parse_release` 제거 → `java_level.parse_release`.
- [ ] **Step 4: green + 회귀** — `--skill common_lib`, `--skill run-scheduled-job`, `--skill run-listener-tests`, `--skill run-dbjob-tests`, `run_tests.py`.
- [ ] **Step 5: Commit** — `feat(forms-4d): java_level/toolchain — release parsing, LTS runtime image, build/tool JDK split, MIN_RELEASE split`

---

### Task 6: 런타임 어댑터 버전 관문 — `versions.py`, `Boot2Adapter`·`Spring5Adapter`, `Project.dependencies`, listener/dbjob Boot 2 처리

**REQ-IDs:** REQ-586a·c·d, 585a(spring5 id), 581b(재검증), 594a

**Files:**
- Create: `skills/common_lib/runtime_adapters/versions.py`
- Modify: `skills/common_lib/runtime_adapters/{base,boot,spring,plain,registry}.py`, `skills/inspect-batch/detect_dbjob.py`(`boot_major` → versions 재노출), `skills/common_lib/startup_probe.py`(`manifest_is_boot_loader` Boot 2 FQN), `skills/prepare-test-env/cli.py`(`compute_schema_init(configured, db_type, boot_major=None)` + 호출부 1136행), `skills/run-listener-tests/cli.py`(`unverified_runtime` 경고), `skills/common_lib/selftest.py`, `skills/run-listener-tests/selftest.py`, `skills/run-dbjob-tests/selftest.py`

**Interfaces:**
- Produces(`versions.py`):
  ```python
  def boot_major(build_text: str, dependencies: Optional[dict] = None, user_flag: Optional[int] = None) -> tuple   # (major|None, source) source ∈ {"user_flag","parent","bom","gradle_plugin","dependencies",None}
  def spring_major(build_text: str, dependencies: Optional[dict] = None, jar_names=()) -> Optional[int]            # spring-context/spring-core 버전 → spring.version 속성 → spring-framework-bom → jar 이름 spring-context-5.3.39.jar
  BOOT_VERSION_UNKNOWN = "boot_version_unknown"; SPRING_VERSION_REASON = "runtime_unknown: spring version"
  ```
  `detect_dbjob.boot_major(build_text)`는 `versions.boot_major(build_text)[0]`를 돌려주는 호환 래퍼.
- Produces(`base.Project`): 필드 `dependencies: dict = field(default_factory=dict)`, `jar_names: tuple = ()`, `boot_major_flag: Optional[int] = None`. `scan_project(root, layout=None, module=None, dependencies=None, jar_names=(), boot_major=None)` — layout이 None이면 지금 `src/main/java`·`src/main/resources`(바이트 불변), 있으면 `module.source_roots`·`resource_roots`를 훑는다; `boot_major`(사용자 `--boot-major`)는 그대로 `Project.boot_major_flag`에 들어간다(Task 15·16의 호출 `scan_project(..., boot_major=opts.boot_major)`가 이 시그니처다). `build_text(root, build=None)`는 Ant·Eclipse에서 `build.xml`·`.classpath` 텍스트도 이어 붙인다(§6.2a).
- Produces(어댑터): `Boot2Adapter(id="boot2", runtime="boot")` — `matches`: Boot3와 같은 증거 수집 뒤 `versions.boot_major(...)[0] != 2`이면 `None`; `job_launch_args(entry) == ["--spring.batch.job.names=%s" % entry["name"]]`; 그 밖 Boot3 상속. `Boot3Adapter.matches`: 메이저가 2이면 `None`; 메이저 None이면 `reasons += ["warning: boot_version_unknown (assuming Boot 3)"]`. `Spring5Adapter(id="spring5", runtime="spring")` — `Spring6Adapter`를 상속하되 `spring_major == 5`일 때만; `Spring6Adapter.matches`는 `spring_major == 5`이면 `None`, `None`(불명)이면 `None` + 모듈 상수 `LAST_REASON = SPRING_VERSION_REASON`을 registry가 읽어 `reason`으로 낸다(비 Boot 컨텍스트 증거가 있는데 두 어댑터가 모두 None이면 `runtime_unknown: spring version`). `_spring6_dep` → `versions.spring_major`로 대체. `"spring-batch-core" in project.build_text` 류 규칙은 `in project.dependencies or in build_text`(§6.2a). `PlainJavaAdapter`(R-13).
- Produces(`registry.py`): `ADAPTERS = [Boot3Adapter, Boot2Adapter, Spring6Adapter, Spring5Adapter, PlainJavaAdapter]`; `_boot_priority(project, best)`는 `best` 중 `runtime == "boot"`인 어댑터를 쓴다(`Boot3Adapter` 하드코딩 제거, §7.1); `classify(project)`는 `project.boot_major_flag`를 `versions.boot_major(..., user_flag=…)`에 넘긴다.
- Produces(`startup_probe.manifest_is_boot_loader`): `Main-Class`가 `org.springframework.boot.loader.JarLauncher`(Boot 2·3.0~3.1)·`org.springframework.boot.loader.launch.JarLauncher`(3.2+)·`PropertiesLauncher`·`WarLauncher` 모두 통과(단순명 비교 유지, Review Focus 2 — 지금 코드가 이미 단순명이면 검사만 추가).
- Produces(`prepare-test-env`): `compute_schema_init(configured, db_type, boot_major=None)` 호출부가 `spring.batch.jdbc.initialize-schema`가 없고 `boot_major == 2`이면 `spring.batch.initialize-schema`를 읽는다(R-F11).
- Produces(`run-listener-tests`): Boot 메이저 2이면 `warnings`에 `"unverified_runtime: boot2 (listener pipeline verified on Boot 3 only)"` 추가, 막지 않음. `run-dbjob-tests`는 `runtime_boot_majors=(3,)`로 지금처럼 막는다(기존 selftest 유지).

- [ ] **Step 1: 실패하는 selftest 작성(`common_lib/selftest.py` 런타임 어댑터 절)**:
  - `REQ-586d: boot gate — Boot 2.7.18 parent pom → boot2 only (no tie); Boot 3.2.5 → boot3; Boot parent without version → boot3 + warning boot_version_unknown`(합성 `Project`, `SpringApplication.run` main 포함).
  - `REQ-586d: spring gate — spring.version 5.3.39 → spring5; 6.1.14 → spring6; context main without version evidence → runtime None + reason "runtime_unknown: spring version"`.
  - `REQ-586d: --boot-major 2 (boot_major_flag) overrides evidence → boot2, source user_flag`.
  - `REQ-586a: Boot2Adapter.job_launch_args == ["--spring.batch.job.names=settleJob"]; Boot3 unchanged ["--spring.batch.job.name=settleJob"]` **(Boot3 부분 green before and after)**.
  - `REQ-586a: manifest_is_boot_loader accepts Boot 2 loader FQN org.springframework.boot.loader.JarLauncher`(합성 jar 매니페스트 3종: 2.7 / 3.1 / 3.2+).
  - `REQ-581b: fake runtime adapter contract still passes with Boot2/Spring5 present` **(기존 1555행 검사 green before and after)**.
  - `REQ-586d: _boot_priority works when the boot candidate is boot2`(보조 비 Boot main + Boot 2 main → boot2 + warning).
  - `REQ-594a: existing fixtures classify unchanged` **(green before and after)** — 골든 11 fixture + `java-cron-main/*` + `forms-static/*`의 `(runtime, adapter, reason)`을 변경 전 캡처값과 대조. **캡처는 이 Step 1에서**(구현 전) scratch 스크립트 `capture-classify.py`로 떠서 selftest 상수 `_CLASSIFY_BEFORE`로 박는다(골든 `--compare inspect`가 같은 것을 보장하지만 selftest 단위에서도 고정). 캡처와 함께 보고서에 fixture별 버전 증거 출처를 표로 적는다 — Boot 부모 선언: `springboot-batch`·`springboot-scheduled`·`springboot-executor`·`springboot-listener`·`springboot-resident`·`springboot-mybatis`·`forms-mixed`(parent 3.2.5), `springboot-dbjob`(3.5.16), `springboot-jpa`(Gradle 플러그인 3.2.5); 비 Boot `spring.version` 선언: `java-quartz`·`spring-batch-plain`(+`spring-batch.version` 5.1.1)·`spring-quartz-plain`·`java-cron-main/cron-expression`(6.1.14) → 모두 `spring6` 유지; `spring-mybatis`는 `spring.version 5.3.30`(HTTP fixture, 골든·inspect 대상 밖 — Spring5Adapter가 생겨도 골든 영향 없음, `expected_java_release` 11만 해당); `java-executor`·그 밖 `java-cron-main/*`는 Spring 의존 없음(plain). 실측은 `grep -o '<spring.version>[^<]*' tests/*/pom.xml`·`grep -o 'spring-boot-starter-parent' -A1 tests/*/pom.xml`로 다시 확인한다.
  - `REQ-586d: scan_project(layout) reads module source roots; scan_project(root) unchanged; scan_project(root, boot_major=2).boot_major_flag == 2` — 합성 `src/java/A.java`.
  - `REQ-586a: Project.dependencies feeds F2 XML rule (spring-batch-core in dependencies, not in build_text)`.
  - `REQ-586c: compute_schema_init reads spring.batch.initialize-schema when boot_major == 2 and jdbc key absent`(prepare-test-env selftest).
  - run-listener-tests selftest `REQ-586c: boot2 → warnings contains unverified_runtime: boot2 (listener pipeline verified on Boot 3 only), not blocked`; run-dbjob-tests selftest `REQ-586c: boot2 still blocked by runtime_boot_majors` **(green before and after)**.
- [ ] **Step 2: red 확인** — `--skill common_lib`, `--skill prepare-test-env`, `--skill run-listener-tests`, `--skill run-dbjob-tests`.
- [ ] **Step 3: 구현** — 위 Interfaces. `lint.RUNTIME_TARGETS`에 `versions.py`는 넣지 않는다(어댑터 모듈이므로 리터럴 허용). `plain.py`의 `PlainJava17Adapter` 별칭 유지.
- [ ] **Step 4: green + 회귀** — 네 스위트, `run_tests.py`, 골든 `--compare inspect`·`env` diff 0(비 Boot Spring 6 fixture는 모두 `spring.version` 6.1.14 선언이 있어 `spring6` 유지 — Step 1의 `_CLASSIFY_BEFORE` 캡처·버전 출처 표와 대조).
- [ ] **Step 5: Commit** — `feat(forms-4d): runtime adapters — Boot2/Spring5 with version gating, Project.dependencies, Boot 2 listener warning`

---

### Task 7: Batch 4 — `JobBuilderFactory`·`StepBuilderFactory` 탐지, 메타 스키마 방언 런타임 판정, MariaDB+Batch 4 스키마 대체

**REQ-IDs:** REQ-603a·b, 586a

**Files:**
- Modify: `skills/inspect-batch/detect.py:23-25,99-101`, `skills/inspect-batch/cli.py:324`, `skills/generate-batch-tests/templates/BatchMeta.java:75-90`, `skills/generate-batch-tests/templates/BatchLauncher.java:103-112`, `skills/run-batch-job/probe_forms.py:74-76`, `skills/prepare-test-env/cli.py`(`DB_MATRIX` 스키마 리소스 선택), `skills/inspect-batch/selftest.py`, `skills/run-batch-job/selftest.py`, `skills/prepare-test-env/selftest.py`

**Interfaces:**
- Produces(`detect.py`): `_JOB_BUILDER_ANY = re.compile(r'(?:new\s+JobBuilder\s*\(\s*"([^"]+)"|\b(\w+)\s*\.\s*get\s*\(\s*"([^"]+)"\s*\))')` — 두 번째 분기는 그 식별자가 `JobBuilderFactory` 타입 필드·파라미터·지역 변수일 때만(클래스 소스에서 `JobBuilderFactory\s+<ident>` 또는 `@Autowired … JobBuilderFactory` 생성자 파라미터로 확인). `job_name_of(method_body, class_src) -> Optional[str]`, `step_name_of(...)`(StepBuilderFactory 같은 규칙). `_OLD_FACTORY` 경고 삭제. `_find_job`·steps 추출도 같은 함수를 쓴다.
- Produces(`cli.py:324` 문구): `"JobBuilder(5.x) Bean"` → `"JobBuilder / JobBuilderFactory Bean"`.
- Produces(Java, §7.3): `BatchMeta.Dialect { BATCH5, BATCH4 }`, `static Dialect dialect(Connection c)`(연결마다 1회, `columns(c, "BATCH_JOB_EXECUTION_PARAMS")` → `PARAMETER_NAME` 있음 → BATCH5, `KEY_NAME` 있음 → BATCH4, 둘 다 없음 → `throw new AssertionError("batch meta schema unrecognized: " + cols)`; 컬럼 이름은 대문자로 정규화해 PostgreSQL 소문자도 맞춘다). 조회 SQL: BATCH5 지금 그대로, BATCH4 `P.KEY_NAME = ? AND P.STRING_VAL = ?`. `BatchLauncher` 103~112행의 `PARAMETER_NAME`/`PARAMETER_VALUE` 조회도 `BatchMeta.dialect`로 분기. 선택자 이음새(`BatchLauncher` 86행 "selftest 가 바꾼다")는 유지.
- Produces(`probe_forms.py`): `dialect_sql(schema) = "SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = '%s' AND UPPER(TABLE_NAME) = 'BATCH_JOB_EXECUTION_PARAMS'"`, `meta_dialect(column_names) -> "batch5"|"batch4"`(둘 다 없음 → `ProbeError("batch meta schema unrecognized: …")`), `params_sql(schema, tid, dialect)`(batch4: `KEY_NAME = 'bbtg.tid' AND STRING_VAL = '<tid>' AND IDENTIFYING = 'Y'`).
- Produces(`prepare-test-env`): `schema_resource_for(db_type, jar_entries) -> str` — `DB_MATRIX[db_type]["schema"]`가 jar 안(`org/springframework/batch/core/<name>`)에 없고 `db_type == "mariadb"`이면 `schema-mysql.sql`로 대체 + 경고 `schema_resource_fallback: schema-mariadb.sql → schema-mysql.sql (Batch 4.3)`.

- [ ] **Step 1: 실패하는 selftest**:
  - inspect-batch: `REQ-603b: JobBuilderFactory.get("dailyJob") and StepBuilderFactory.get("step1") extracted like new JobBuilder` — 합성 소스(필드 주입·생성자 주입 두 꼴) → `batch_job` 엔트리 `name == "dailyJob"`, steps `["step1"]`; `REQ-603b: no "JobBuilderFactory … 미지원" warning` — `LAST_WARNINGS == []`; `REQ-603b: non-factory ident.get("x") is not a job`(`map.get("k")` 음성).
  - run-batch-job(Java 블록, 기존 BatchMeta 합성 스키마 검사 옆): `REQ-603a: BatchMeta.dialect — PARAMETER_NAME → BATCH5, KEY_NAME → BATCH4, neither → AssertionError "batch meta schema unrecognized"`(가짜 `DatabaseMetaData`/H2 합성 테이블 3종, 소문자 컬럼(PostgreSQL 흉내) 포함); `REQ-603a: BATCH4 query uses KEY_NAME/STRING_VAL and finds the tid row`.
  - run-batch-job(Python): `REQ-603a: probe meta_dialect 3-way on fake mysql output; dialect_sql uses UPPER(TABLE_NAME)`; `REQ-603a: params_sql batch4 text`.
  - prepare-test-env: `REQ-603a: schema_resource_for("mariadb", batch4 jar entries) == "schema-mysql.sql" + warning; batch5 entries → schema-mariadb.sql; mysql unchanged` **(mysql 부분 green before and after)**.
- [ ] **Step 2: red 확인** — 세 스위트.
- [ ] **Step 3: 구현**. `BatchMeta` 변경은 Java 17 문법 그대로 두어도 된다(Task 8이 Java 8로 바꾼다 — 같은 파일을 두 번 만지므로 Task 8 보고서가 이 변경이 남아 있음을 확인).
- [ ] **Step 4: green + 회귀** — 세 스위트 + `run_tests.py` + 골든(`springboot-batch` --list 경고 변화 없음을 확인 — 골든에 경고가 있었다면 그 fixture는 Batch 5라 경고가 원래 없다).
- [ ] **Step 5: Commit** — `feat(forms-4d): Batch 4 — JobBuilderFactory detection, runtime meta schema dialect (BatchMeta/BatchLauncher/probe), MariaDB schema fallback`

---

### Task 8: 지원 클래스 Java 8 변환 1 — 공용 헬퍼 `J8`·`J8Http`, `common_lib/java_templates`, batch 템플릿, stale 표식

**REQ-IDs:** REQ-601a·b, 588a

**Files:**
- Create: `skills/common_lib/java_templates/J8.java`, `skills/common_lib/java_templates/J8Http.java`, `skills/run-batch-job/selftest_support/J8Probe.java`
- Modify: `skills/common_lib/java_templates/{TestSchema,SchemaDb}.java`, `skills/generate-batch-tests/templates/{BatchLauncher,BatchMeta,Db}.java`, `skills/common_lib/run_resources.py`(`SUPPORT_VERSION`·`SUPPORT_CLASS_NAMES`·`stale_support_classes`), `skills/run-batch-job/selftest.py`, `skills/generate-batch-tests/SKILL.md`(J8·J8Http 복사 안내 한 줄)

**Interfaces:**
- Produces(`J8.java`, package-private `final class J8`, 모두 `static`): `<T> List<T> listOf(T... xs)`(불변), `<K,V> Map<K,V> mapOf(Object... kv)`(짝수 인자, `LinkedHashMap` 불변), `<T> Set<T> setOf(T... xs)`, `boolean isBlank(String s)`, `String strip(String s)`, `String stripLeading(String)`, `String stripTrailing(String)`, `String repeat(String s, int n)`, `List<String> lines(String s)`, `String readString(Path p)`(UTF-8), `void writeString(Path p, String s)`, `byte[] readAllBytes(InputStream in)`, `long transferTo(InputStream in, OutputStream out)`, `<T> List<T> copyOf(Collection<T>)`. 동작은 JDK 11 대응 메서드와 같다(빈 문자열·null 처리 포함; `strip`은 `Character.isWhitespace`).
- Produces(`J8Http.java`, `HttpURLConnection` 기반): `static final class Response { final int status; final String body; final Map<String, List<String>> headers; }`, `static Response get(String url, Duration timeout)`, `static Response post(String url, String contentType, String body, Duration timeout)`, `static Response delete(String url, Duration timeout)`, `static Response send(String method, String url, Map<String,String> headers, byte[] body, Duration timeout)`. 규칙: 연결·읽기 타임아웃 모두 `timeout`, 리다이렉트 **따르지 않음**(`setInstanceFollowRedirects(false)` — `java.net.http.HttpClient` 기본 `NEVER`와 같음), 4xx/5xx도 예외 없이 `Response`(본문은 `getErrorStream`), 본문 인코딩은 `Content-Type` charset 또는 UTF-8, 요청 본문 UTF-8.
- Produces(변환 규칙, spec §8.1 표 + Task 0 `javac8-errors.txt`): `record` → `final class` + 접근자 이름 유지, `var` → 명시 타입, 화살표 switch → 전통 switch/if, `instanceof` 패턴 → 캐스트, `List.of`/`Map.of`/`Set.of` → `J8.listOf`…, `Stream.toList()` → `collect(Collectors.toList())`, `Files.readString`/`writeString`/`Path.of` → `J8.readString`/`writeString`/`Paths.get`, `isBlank`/`strip`/`repeat`/`lines` → `J8.*`, `java.net.http` → `J8Http`, `Optional.isEmpty()` → `!isPresent()`, `orElseThrow()` → `get()`, 텍스트 블록 → 연결. 동작 변경 금지.
- Produces(`run_resources.py`): `SUPPORT_VERSION = "4d"`, `SUPPORT_VERSION_LINE = "// bbtg-support-version: 4d"`(각 템플릿 **2행** — 1행은 `package ${PACKAGE};`/`package io.bbtg.override;` 그대로, R-7), `SUPPORT_MARKER_SCAN_LINES = 5`, `SUPPORT_CLASS_NAMES = (26개 파일 이름 + "J8.java", "J8Http.java")`, `stale_support_classes(project_dir, test_root="src/test/java") -> list`(사본의 앞 5행에 표식이 없으면 stale).

- [ ] **Step 1: 실패하는 selftest(run-batch-job 스위트)**:
  - `REQ-601a: javac --release 8 compiles common java_templates + batch templates + J8/J8Http (0 errors)` — `${PACKAGE}`→`bbtg.selftest`, classpath junit-jupiter-api 5.10.2·mysql-connector-j, J17 javac `--release 8 -Xlint:-options`; 결과 class 파일 major 52 전부(`struct.unpack(">I", f.read(8)[4:])`).
  - `REQ-601b: J8Probe behavior on JDK 17 and JDK 8` — `J8Probe.java`가 `J8.listOf/mapOf/isBlank/strip/repeat/lines/readString/readAllBytes/copyOf` 20개 입력의 기대값을 `System.out`에 찍고(예: `isBlank(" \t")=true`, `strip(" a ")="a"`, `repeat("ab",3)="ababab"`, `lines("a\nb\r\nc")=[a, b, c]`, `listOf(1,2).add → UnsupportedOperationException`), 같은 바이트코드를 J17 `java`와 `BBTG_JDK8_HOME/bin/java`로 실행해 출력이 같고 기대 문자열과 같음. JDK 8 없으면 `SKIP: BBTG_JDK8_HOME`을 `_skips`에 명시.
  - `REQ-601b: J8Http GET/POST/DELETE against local HttpServer — status, body (UTF-8 and ISO-8859-1 charset), timeout → SocketTimeoutException, 302 not followed (status 302), 500 body from error stream` — `com.sun.net.httpserver.HttpServer`를 J8Probe가 띄운다.
  - `REQ-601b: existing BatchLauncher/BatchMeta Java checks still pass` **(green before and after)** — 기존 run-batch-job Java 블록(`launchPlainMain`·메타 게이트·selftest_support 컴파일)이 `--release 8` 템플릿으로 통과.
  - `REQ-601b: stale_support_classes flags copies without "bbtg-support-version: 4d" (TestSchema/Db/BatchMeta/J8) and passes current templates` — 기존 `REQ-523a(T12-d)` 검사 옆.
  - `REQ-601b: copy-and-substitute keeps marker — batch family: replace line 1 "package ${PACKAGE};" → "package com.x;" for every template of this family + J8/J8Http, then line 2 == SUPPORT_VERSION_LINE and stale_support_classes(copy_dir) == []`(SKILL.md의 "첫 줄만 치환" 절차를 그대로 흉내 — R-7; scheduled·listener·dbjob 가족은 Task 9·10이 같은 이름 꼴로 둔다).
- [ ] **Step 2: red 확인** — `python3 tests/run_selftests.py --skill run-batch-job`.
- [ ] **Step 3: 변환** — 파일 단위 커밋(`BatchMeta`·`Db`·`TestSchema`·`SchemaDb`·`BatchLauncher` 순, 각각 Task 0 오류 목록의 해당 줄이 0이 될 때까지). Task 7의 방언 분기가 살아 있는지 확인.
- [ ] **Step 4: green + 회귀** — `--skill run-batch-job`, `--skill common_lib`, `--skill generate-scheduled-tests`(공용 템플릿 변경 영향), `run_tests.py`.
- [ ] **Step 5: Commit** — `refactor(forms-4d): Java 8 support classes (1/4) — J8/J8Http helpers, common and batch templates, support version marker`

---

### Task 9: 지원 클래스 Java 8 변환 2 — scheduled 템플릿 6 + override 4(Spring 5·6 이중 호환)

**REQ-IDs:** REQ-601a·b, 586d(override 이중 호환), 588a

**Files:**
- Modify: `skills/generate-scheduled-tests/templates/{ScheduledLauncher,InvokeLauncher,MiniJson,WireMockStubs,CronEval,QuartzMeta}.java`, `skills/generate-scheduled-tests/templates/override/io/bbtg/override/{BbtgOverrideConfig,NoopTaskScheduler,InvokeRunner,QuartzTriggerRunner}.java`, `skills/generate-scheduled-tests/selftest.py:126-127,186-230`(`--release 8` + Spring 5/6 양쪽 classpath), `skills/generate-scheduled-tests/selftest_support/*.java`(테스트 지원 소스도 `--release 8`로 컴파일되게)

**Interfaces:**
- Produces(`NoopTaskScheduler`, §7.1 R-7): Spring 6 시그니처 6개(`Instant`·`Duration`) **와** Spring 5.3 시그니처(`schedule(Runnable, Date)`, `scheduleAtFixedRate(Runnable, Date, long)`, `scheduleAtFixedRate(Runnable, long)`, `scheduleWithFixedDelay(Runnable, Date, long)`, `scheduleWithFixedDelay(Runnable, long)`)를 합집합으로 구현, `schedule(Runnable, Trigger)`만 `@Override`(양쪽 공통). 다른 override 템플릿도 같은 원칙(한쪽에만 있는 메서드에 `@Override` 금지). `java.time`·`java.util.Date` 모두 import.
- Produces(selftest 계약): `_compile_templates(release, closure)`가 **완전한 의존 폐포 두 벌**로 **두 번** 컴파일한다 — `closure="boot2"` = Boot 2.7.18 + Spring 5.3.39 + Batch 4.3.10 + quartz 2.3.2 + shedlock 4.x, `closure="boot3"` = Boot 3.2.5 + Spring 6.1.14 + Batch 5.1.1 + 같은 묶음. 좌표 목록은 Task 0 `deps-boot2.txt`·`deps-boot3.txt`와 같은 POM에서 나오며 selftest는 그 좌표를 `~/.m2` 경로로 조립한다(없으면 `SKIP: run Task 0 fetch-deps.sh` 명시 — `BbtgOverrideConfig`가 `org.springframework.boot.*`를 import하므로 Spring 단독 jar로는 컴파일되지 않는다). `NonBootProbe`·`LauncherProbe` 등 기존 동작 검사는 boot3 폐포에서 지금처럼 돈다. no-op 동작은 양짝 classpath에서 `NoopTaskScheduler` 10개 메서드 호출 → 모두 `Never` 반환·작업 미실행.

- [ ] **Step 1: 실패하는 selftest**: `REQ-601a: scheduled templates + override javac --release 8 on boot3 closure (0 errors, all class major 52)`; `REQ-586d: override templates compile on boot2 closure (Boot 2.7.18 + Spring 5.3.39 + Batch 4.3.10)`; `REQ-601b: copy-and-substitute keeps marker — scheduled family (incl. override package io.bbtg.override)`(R-7); `REQ-586d: NoopTaskScheduler no-op on Spring 5 and Spring 6 (10 methods → Never, task not run)`; 기존 288개 검사 **(green before and after)**; 126행의 "javac < 17 → SKIP" 사유 문구를 "도구 JDK 17 필요(`--release 8` 컴파일은 JDK 17에서)"로 바꾼다.
- [ ] **Step 2: red 확인** — `--skill generate-scheduled-tests`.
- [ ] **Step 3: 변환** — 파일 단위 커밋. `ScheduledLauncher`(1457행, 46건)은 `java.net.http`(agent 신호·WireMock 조회) → `J8Http`, record → class 등. 동작 동일성은 기존 288 검사와 forms E2E가 보장.
- [ ] **Step 4: green + 회귀** — `--skill generate-scheduled-tests`, `--skill run-scheduled-job`, `run_tests.py`.
- [ ] **Step 5: Commit** — `refactor(forms-4d): Java 8 support classes (2/4) — scheduled templates and Spring 5/6 dual-compatible override`

---

### Task 10: 지원 클래스 Java 8 변환 3 — listener 5 + dbjob 6

**REQ-IDs:** REQ-601a·b

**Files:**
- Modify: `skills/generate-listener-tests/templates/{ListenerEnv,KafkaProbe,RabbitProbe,ListenerLauncher}.java`, `…/override/io/bbtg/override/ListenerIsolationConfig.java`, `skills/generate-dbjob-tests/templates/{JavaSerial,JobRunr9Adapter,DbScheduler16Adapter,DbJobAdapter,DbJobEnv}.java`, `…/override/io/bbtg/override/DbJobInvokeRunner.java`, `skills/generate-listener-tests/selftest.py`, `skills/generate-dbjob-tests/selftest.py`

- [ ] **Step 1: 실패하는 selftest**: 각 스위트에 `REQ-601a: <kind> templates (+override) javac --release 8 (0 errors, class major 52)`(classpath: Task 0 boot3 폐포 — `DbJobInvokeRunner`가 `org.springframework.boot.*`를 import한다 — + 기존 selftest가 쓰는 kafka-clients·amqp-client·jobrunr stub·db-scheduler stub); `REQ-601b: copy-and-substitute keeps marker — listener family` / `— dbjob family`(R-7). 기존 동작 검사 **(green before and after)**.
- [ ] **Step 2: red 확인** — `--skill generate-listener-tests`, `--skill generate-dbjob-tests`.
- [ ] **Step 3: 변환** — 파일 단위 커밋(`DbJobEnv` 1473행·56건이 가장 크다). `java.net.http` 사용처는 `J8Http`.
- [ ] **Step 4: green + 회귀** — 두 스위트, `run_tests.py`.
- [ ] **Step 5: Commit** — `refactor(forms-4d): Java 8 support classes (3/4) — listener and dbjob templates`

---

### Task 11: agent `--release 8` + agent 소스 Java 8 + 생성 안내(SKILL.md 4종, `docs/java-level-compat.md`)

**REQ-IDs:** REQ-600c, 588b, 601a

**Files:**
- Modify: `skills/run-scheduled-job/agent/src/io/bbtg/agent/{Premain.java,impl/Installer.java,impl/AgentConfig.java,impl/ClockInstaller.java}`(`List.of`·`isBlank`·`strip` 10건 + Task 0 목록), `skills/run-scheduled-job/agent_build.py`(`_javac` `--release 8`, `BUILD_FORMAT = "bbtg-agent-build/2"`, `MIN_JAVAC = 17` 유지, `javac_common_flags` 적용), `skills/run-scheduled-job/selftest.py`, `skills/{generate-batch-tests,generate-scheduled-tests,generate-listener-tests,generate-dbjob-tests}/SKILL.md`, `skills/generate-tests/SKILL.md:745-770`(표 → `docs/java-level-compat.md` 링크 + 요약 3줄)
- Create: `docs/java-level-compat.md`

**Interfaces:**
- Produces(`agent_build`): `_javac(javac, out, sources, classpath)` argv = `[javac, "--release", "8", "-encoding", "UTF-8"] + javac_common_flags(major, 8) + ["-implicit:none", "-sourcepath", empty, "-cp", …, "-d", out]`. 다이제스트에 `BUILD_FORMAT/2`가 들어가므로 기존 산출물은 자동 재빌드.
- Produces(agent 소스): `List.of(...)` → `Collections.unmodifiableList(Arrays.asList(...))`(agent는 J8 헬퍼를 쓰지 않는다 — 별도 jar), `isBlank()` → `trim().isEmpty()`, `strip()` → `trim()`(agent 입력은 ASCII 설정 문자열이라 동작 같음).
- Produces(`docs/java-level-compat.md`): 1차 `generate-tests/SKILL.md` Java 8 대응표를 옮기고 spec §8.1 표(J8·J8Http 포함)와 §10.3 금지 토큰 표를 합친 공용 문서. 절: "대상 수준 확인(`runtime.json` `java_release`·`modules[*].java_release`)", "대응표", "지원 클래스 복사(J8·J8Http 포함)", "테스트 파일 위치(`test_source_root`, Ant·Eclipse `bbtg-test/java`)", "테스트 의존 선언(Maven·Gradle은 사용자 빌드 파일, Ant·Eclipse는 실행기 해석)".
- Produces(SKILL.md 4종, §8.3): "대상 모듈 `java_release`에 맞는 문법" 절 + 링크, 예시의 `List.of`·`Map.of`(합계 46곳: batch 12·scheduled 24·listener 7·dbjob 3) → `J8.listOf`·`J8.mapOf`, Dockerfile 예시 `FROM eclipse-temurin:17-jre`(batch 44행·scheduled 56행) → `FROM <runtime.json runtime_image>` 설명, jar 경로 `<module>/target/*.jar`.

- [ ] **Step 1: 실패하는 selftest(run-scheduled-job)**: `REQ-600c: agent jars — every .class major version == 52`(`bbtg-agent*.jar` 3개 전부 zip 순회); `REQ-600c: agent_build javac argv has --release 8 and common flags`(가짜 javac 기록); 기존 agent 시나리오(`AgentScenario`·`CronScenario`·`ClockScenario`) **(green before and after)**; `REQ-588b: agent premain loads on JDK 8 JVM`(`BBTG_JDK8_HOME/bin/java -javaagent:bbtg-agent.jar=<cfg> -cp <probe> Probe` → `BBTG_AGENT ready` 출력; JDK 8 없으면 SKIP 명시).
- [ ] **Step 2: red 확인** — `--skill run-scheduled-job`.
- [ ] **Step 3: 구현 + 문서** — 위 Interfaces. SKILL.md `<!-- forms:begin/end -->` 안에는 형태 lint 토큰을 넣지 않는다(기존 규칙).
- [ ] **Step 4: green + 회귀** — `--skill run-scheduled-job`, lint 세 줄 `[]`, `run_tests.py`.
- [ ] **Step 5: Commit** — `feat(forms-4d): agent --release 8, Java 8 agent sources, generation guidance (SKILL.md x4, docs/java-level-compat.md)`

---

### Task 12: check-test-code 수준별 정적 검사(금지 토큰 표·Dockerfile `FROM`·테스트 루트) + 템플릿 토큰 lint

**REQ-IDs:** REQ-601a(lint)·601c, 552

**Files:**
- Modify: `skills/common_lib/java_level.py`(`FORBIDDEN_BY_RELEASE`·`scan_forbidden`), `skills/check-test-code/cli.py`(`validate_java_file(..., java_release=None, runtime_image=None, test_source_root=None, dockerfile=None)` + argparse `--java-release`, `--runtime-json`(`java_release`·`runtime_image`·`module`·`modules`를 읽어 자동 채움), `--dockerfile`), `skills/check-test-code/selftest.py`, `skills/common_lib/selftest_parts/java_level.py`(템플릿 토큰 lint)

**Interfaces:**
- Produces(`java_level.py`, spec §10.3 표 + Task 0 보강):
  ```python
  FORBIDDEN_BY_RELEASE = (   # (min_release, label, compiled regex) — 마스킹된(주석·문자열 제거) 코드에 적용
      (9,  "List.of(",      r"\bList\s*\.\s*of\s*\("), (9, "Set.of(", …), (9, "Map.of(", …), (9, "Map.entry(", …),
      (9,  ".readAllBytes()", r"\.\s*readAllBytes\s*\(\s*\)"), (9, ".transferTo(", r"\.\s*transferTo\s*\("),
      (10, "var",           re.compile(r"(?:^|[;{}(]\s*|\bfor\s*\(\s*|\btry\s*\(\s*)(?:final\s+)?var\s+[A-Za-z_]\w*\s*[=:]", re.M)),   # re.M: 행 머리 `var x =` 도 잡는다; `final var` 포함
      (10, "orElseThrow()", r"\.\s*orElseThrow\s*\(\s*\)"), (10, "List.copyOf(", …), (10, "Set.copyOf(", …), (10, "Map.copyOf(", …),
      (11, "java.net.http.", r"\bjava\.net\.http\."), (11, ".isBlank()", r"\.\s*isBlank\s*\(\s*\)"), (11, ".strip()", r"\.\s*strip\s*\(\s*\)"),
      (11, ".stripLeading()", …), (11, ".stripTrailing()", …), (11, ".repeat(", r"\.\s*repeat\s*\("), (11, ".lines()", r"\.\s*lines\s*\(\s*\)"),
      (11, "Files.readString", r"\bFiles\s*\.\s*readString\b"), (11, "Files.writeString", …), (11, "Path.of(", r"\bPath\s*\.\s*of\s*\("), (11, "Optional.isEmpty", None),   # 정규식 한 줄로 못 잡는다 — scan_forbidden 의 특수 분기(아래) 가 처리; 표의 regex 자리는 None
      (14, "switch arrow", r"\bcase\b[^:;{]*->"), (15, "text block", r'"""'),
      (16, "record", r"\brecord\s+[A-Z]\w*\s*[<(]"), (16, "instanceof pattern", r"\binstanceof\s+[A-Z][\w.<>]*\s+[a-z]\w*\b"), (16, ".toList()", r"\.\s*toList\s*\(\s*\)"),
  )
  def scan_forbidden(masked_code: str, java_release: int) -> list      # [(line_no, label, min_release)] — min_release > java_release 인 행만
  ```
  `Optional.isEmpty`는 **`scan_forbidden`의 특수 분기**다(표 행의 regex가 `None`): 마스킹된 코드에서 `Optional<…>\s+(\w+)\s*[=;]`·`Optional<…>\s+(\w+)\s*[,)]`(필드·지역·매개변수)로 Optional 변수 이름 집합을 먼저 뽑고, `\b(<name>)\s*\.\s*isEmpty\s*\(\s*\)` 또는 `Optional\s*\.\s*\w+\([^;]*\)\s*\.\s*isEmpty\s*\(\s*\)`(Optional 체인)에 맞는 행만 `min_release 11`로 낸다 — 컬렉션 `list.isEmpty()` 오탐 금지. `var` 행은 `re.M`과 `(?:final\s+)?`로 행 머리·`final var`를 모두 잡는다.
- Produces(`check-test-code`): `java_release`가 주어지면 `scan_forbidden(masked, java_release)` 행마다 `"[JL] %d행: %s 는 Java %d+ API — 대상 java_release=%d (docs/java-level-compat.md)"` ERROR(모든 프로파일, http 포함 — §10.3 "강제"). `dockerfile`과 `runtime_image`가 주어지면 `FROM` 첫 토큰이 다르면 `"[JL] Dockerfile FROM %s != runtime_image %s"` ERROR. `test_source_root`가 주어지면 `java_path`가 그 아래가 아니면 `"[JL] 테스트 파일이 test_source_root(%s) 밖입니다"` ERROR. `--runtime-json`은 `module`이 있으면 그 모듈의 `test_source_root`를 쓴다. 입력이 없으면 지금 동작(바이트 불변).

- [ ] **Step 1: 실패하는 selftest(check-test-code)**: 표의 **행마다** 양성·음성 — `REQ-601c: <label> positive (release 8)`·`REQ-601c: <label> negative in comment/string`·`REQ-601c: <label> allowed at release <min>`(예: `.toList()`는 release 17에서 ERROR 없음); Review Focus 4 — `REQ-601c: var token — positive (local decl at line start, final var, for-each, try-with-resources) / negative (identifier prefix variable/varargs, string, comment)`; `REQ-601c: Optional.isEmpty positive on Optional<X> variable (field, local, parameter) and Optional.ofNullable(...).isEmpty() chain, negative on List.isEmpty / map.isEmpty`; `REQ-601c: Dockerfile FROM mismatch → ERROR, match → none`; `REQ-601c: test file outside test_source_root → ERROR`; `REQ-601c: --runtime-json fills java_release/runtime_image/test_source_root (module-aware)`; 기존 357 검사 **(green before and after)**.
- [ ] **Step 2: 템플릿 토큰 lint(common_lib parts)**: `REQ-601a: templates (26 incl. 6 overrides + J8/J8Http + 9 agent sources) have 0 forbidden tokens at java_release=8`(파일 수 37을 함께 단언) — `dbjob_adapters.base.mask_java`로 마스킹 뒤 `scan_forbidden(..., 8) == []`(Task 8~11이 끝났으므로 green 기대; red면 그 템플릿을 고친다).
- [ ] **Step 3: red 확인** — `--skill check-test-code`, `--skill common_lib`.
- [ ] **Step 4: 구현** — 위 Interfaces.
- [ ] **Step 5: green + 회귀** — 두 스위트 + `run_tests.py`(validate-fixtures 케이스 불변) + `examples/**/src/test` 전체에 `--java-release 17`로 돌려 ERROR 0인지 확인(보고서).
- [ ] **Step 6: Commit** — `feat(forms-4d): check-test-code java-level forbidden tokens, Dockerfile FROM and test-root checks; template token lint`

---

### Task 13: `common_lib/test_compat.py` 단일 출처(COMPAT_MATRIX 이동, 정수 release 행, `"1.8"` 파싱 수정) + inspect-stack 연동

**REQ-IDs:** REQ-602b, 600a

**Files:**
- Create: `skills/common_lib/test_compat.py`, `skills/common_lib/db_drivers.py`(`DB_DRIVER_DEFAULTS` — 지금 `skills/inspect-stack/cli.py:106`의 dict를 그대로 옮긴 중립 모듈, R-8)
- Modify: `skills/inspect-stack/cli.py:80-106,357-358,385-398`(`COMPAT_MATRIX`·`DB_DRIVER_DEFAULTS` import 재노출·`_resolve_test_env_compat` → `test_compat.row(parse_release(java_version))`), `skills/common_lib/selftest_parts/java_level.py`

**Interfaces:**
- Produces:
  ```python
  CONSOLE_STANDALONE = "org.junit.platform:junit-platform-console-standalone:1.10.2"
  _ROW_17 = {"junit": "5.10.2", "rest_assured": "5.4.0", "wiremock": {"group": "org.wiremock", "artifact": "wiremock-standalone", "version": "3.5.4"}, "logback": "1.2.13", "surefire": "3.2.5"}
  _ROW_11 = {... "wiremock": {"group": "com.github.tomakehurst", "artifact": "wiremock-jre8-standalone", "version": "2.35.2"} ...}
  ROWS = {8: _ROW_11, 11: _ROW_11, 17: _ROW_17, 21: _ROW_17}            # R-8: 같은 dict 객체
  COMPAT_MATRIX = {"17+": _ROW_17, "11": _ROW_11}                          # inspect-stack 호환 이름 (import 재노출)
  def row(java_release: Optional[int]) -> dict
      # 규칙 표(한 가지): None → ROWS[17] + 호출자가 경고(지금 inspect-stack 폴백과 같다) ; n < 8 → JavaLevelError(java_level_unsupported) ;
      #                  8~10 → ROWS[8] ; 11~16 → ROWS[11] ; 17~20 → ROWS[17] ; ≥ 21 → ROWS[21]
  def test_lib_coordinates(java_release: int, dialect: str = "mysql") -> list
      # junit_runner 용 g:a:v 목록(정렬·중복 없음, R-27): console standalone 1.10.2, junit-jupiter-{api,engine,params} 5.10.2,
      # junit-platform-{commons,engine,launcher} 1.10.2, opentest4j 1.3.0, apiguardian-api 1.1.2, wiremock(행 — jre8-standalone 2.35.2 | standalone 3.5.4),
      # DB 드라이버(db_drivers.DB_DRIVER_DEFAULTS[dialect]). rest-assured 없음. 모든 좌표는 전이 의존 없이 단독 jar 로 쓸 수 있는 것만 (standalone·api·engine).
  def coordinates_key(coords: list) -> str                                  # sha256(정렬 목록 "\n" 결합)
  ```
  `db_drivers.py`: `DB_DRIVER_DEFAULTS = {...}`(inspect-stack 106행 값 그대로, mysql `com.mysql:mysql-connector-j:8.3.0`, mariadb `org.mariadb.jdbc:mariadb-java-client:3.3.3` 포함) + `def coordinate(dialect) -> str`. `inspect-stack/cli.py`는 `from common_lib.db_drivers import DB_DRIVER_DEFAULTS`로 재노출하고 `test_compat`도 같은 모듈만 import한다(inspect-stack 역의존 없음).
  `inspect-stack._resolve_test_env_compat("1.8")`는 `row(parse_release("1.8")) is ROWS[8]`(지금은 `int("1.8")` 실패 → 17 폴백 결함, R-F8).

- [ ] **Step 1: 실패하는 selftest(common_lib parts)**: `REQ-602b: test_compat rows — 8 and 11 share jre8 wiremock, 17 and 21 share standalone 3.5.4, same objects`; `REQ-602b: row("1.8"→8) is ROWS[8] (inspect-stack regression fixed)`; `REQ-602b: test_lib_coordinates(8,"mysql") contains console standalone 1.10.2, jupiter 5.10.2, wiremock-jre8-standalone 2.35.2, mysql-connector-j 8.3.0 and no rest-assured; (17,"mariadb") contains wiremock-standalone 3.5.4, mariadb-java-client 3.3.3`; `REQ-602b: row(None) is ROWS[17]; row(7) → java_level_unsupported; row(10) is ROWS[8]; row(16) is ROWS[11]; row(20) is ROWS[17]; row(25) is ROWS[21]`; `REQ-602b: coordinates_key stable and order-independent`; `REQ-602b: clean-process import — python3 -c "import common_lib.test_compat, common_lib.db_drivers" and runpy of skills/inspect-stack/cli.py --help both exit 0; db_drivers imports nothing from skills/*`(subprocess, R-8); inspect-stack 하네스 케이스(`run_tests.py` 기존 inspect-stack 검사) **(green before and after)**; `REQ-602b: inspect-stack DB_DRIVER_DEFAULTS is common_lib.db_drivers.DB_DRIVER_DEFAULTS (same object)`.
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + `run_tests.py`**.
- [ ] **Step 5: Commit** — `refactor(forms-4d): test_compat single source for test dependency versions (int release rows, "1.8" fix), db_drivers module`

---

### Task 14: 공통 CLI 인자 `build_cli.py` + prepare-test-env runtime.json 신규 필드·`--module`·`render_plain` + 골든 허용 목록

**REQ-IDs:** REQ-600a, 604a·b, 594a, 599a(`--build`), 526

**Files:**
- Create: `skills/common_lib/build_cli.py`
- Modify: `skills/prepare-test-env/cli.py`(`TestEnvDetector.__init__(…, build_opts: BuildOptions)`, `load()` 빌드 판정 → `build_adapters.registry.classify`, `detect_runtime()` 1275~1300행, `--module` 후보 판정 R-11, argparse; **레이아웃 하드코딩 제거** — 실측 `cli.py:1176 scan_project(self.root)`(`nonboot`), `1181 forms.nonboot_signals_present(self.root, …)`, `1200`(`nonboot_resident`), `1213 self.root/"src"/"main"/"resources"`(`nonboot_quartz`), `1319`(`_java_sources`), `1775`(`_detect_base_package`), `1121`·`1508`(`src_root`), `599`·`631`(classpath 리소스 경로), `650`(java 루트), `1286 find_app_jar(self.root)`), `skills/common_lib/forms.py:169-173`(`nonboot_signals_present(project, runtime, lifecycle=None, source_roots=("src/main/java",), resource_roots=("src/main/resources",))` — 지금 `Path(project)/"src"/"main"` 하나를 rglob하던 것을 주어진 루트들로), `skills/common_lib/startup_probe.py:68`(`find_app_jar(project_root, module=None, artifact_dir=None)`), `skills/prepare-test-env/render_plain.py`(`render_dockerfile(runtime, artifact_file)` 시그니처 유지·`render_entrypoint` 신설), `tests/forms_golden.py`(허용 목록 import), `skills/prepare-test-env/selftest.py`, `skills/common_lib/selftest_parts/build_adapters.py`, `skills/common_lib/selftest.py`(find_app_jar·forms 검사)

**Interfaces:**
- Produces(`build_cli.py`): `add_build_args(parser) -> None` — 플래그(spec §10.1 그대로): `--build {maven,gradle,ant,eclipse}`, `--module`, `--maven-profile`(반복), `--ant-file`, `--ant-target`, `--ant-property K=V`(반복), `--eclipse-workspace`, `--eclipse-var NAME=DIR`(반복), `--eclipse-userlib NAME=DIR`(반복), `--test-root`, `--test-lib-dir`, `--java-release`(int), `--boot-major {2,3}`, `--build-java-home`, `--tool-java-home`, `--layout`; `build_options(args) -> BuildOptions`; `layout_from_args(root, args) -> Optional[Layout]`(R-12). 네 실행기·prepare-test-env·inspect-batch가 이것만 쓴다(기존 `--java-release`는 세 실행기에 이미 있으므로 `add_build_args`가 중복 정의하지 않도록 `conflict_handler="resolve"`가 아니라 기존 정의를 지우고 공통으로 옮긴다).
- Produces(prepare-test-env `runtime` 섹션, §3.1·§9.1): 기존 키 불변 + `build`(출처만 `classify`), `build_evidence: {"adapter": id, "reasons": [...], "warnings": [...]}`, `modules: [Module.to_json()…]`, `module: "<path>"`, `java_release: int|None`, `java_release_source: "build"|"user_flag"|None`, `runtime_image: str|None`; `strategy`·`app_artifact`(`jar`와 같은 값의 별칭 — 기존 `jar` 키 유지)·`lib_dir`(모두 프로젝트 루트 기준·모듈 접두 포함, R-22). 판정 실패는 `unsupported`에 `java_level_unknown: <module>` 등으로 들어가고(레시피 생성 안 함) `build_unsupported:` 사유는 `classify`·`layout`의 `BuildUnsupported`에서 온다. Boot 프로젝트에도 `project.java_release`(정수)·`project.runtime_image`를 더한다(`project.java_version` 문자열 유지, R-F10). **정본 상수** `RUNTIME_FIELDS_4D = ("build_evidence", "modules", "module", "java_release", "java_release_source", "runtime_image", "app_artifact")`·`PROJECT_FIELDS_4D = ("java_release", "runtime_image")`를 `prepare-test-env/cli.py` 모듈 수준에 두고 `tests/forms_golden.py`가 import한다(R-18 — 목록은 이 둘뿐).
- Produces(prepare-test-env 레이아웃 소비, M-I2): `TestEnvDetector`는 `self.layout`·`self.module`(`--module`/후보 판정 결과)을 갖고 `nonboot()`는 `scan_project(self.root, self.layout, self.module, dependencies=…, boot_major=opts.boot_major)` + `forms.nonboot_signals_present(self.root, rt["runtime"], source_roots=<module 절대 소스 루트들>, resource_roots=<리소스 루트들>)`, `nonboot_resident`·`nonboot_quartz`·`_java_sources`·`_detect_base_package`·`599/631/650/1121/1508`행은 `self.module.source_roots`/`resource_roots`(모듈 루트 기준)를 순회한다 — 모듈 `.` + 기본 레이아웃이면 지금과 같은 경로(바이트 불변). classpath 해석(1286행)은 `find_app_jar(self.root, module=self.module, artifact_dir=<adapter.runtime_classpath(resolve=False).app_artifact 의 부모>)`. `find_app_jar(project_root, module=None, artifact_dir=None)`: 둘 다 None이면 지금 `target`·`build/libs`(바이트 불변), `artifact_dir`이 있으면 그 디렉터리만, 아니면 `module.root(project_root)/target`·`/build/libs`만(루트 `target/`은 보지 않는다 — Review Focus 1). 호출부 전부를 바꾼다(실측): `prepare-test-env/cli.py:1286`, `startup_probe.py:158`, `run_resources.py:83`, `run-scheduled-job/cli.py:166,384`, `run-listener-tests/cli.py:312,367`, `run-dbjob-tests/cli.py:919,997`(실행기 쪽은 Task 16이 `module`을 넘긴다; 이 Task에서는 시그니처만 호환 확장).
- Produces(`--module`, R-11): `candidate_modules(layout) -> list[str]`; 후보 2+ & 미지정 → stderr `ERROR: multiple modules contain batch entry points: a, b — use --module <path>` exit 2; 후보 1 → 그 모듈; `--module x`가 후보 밖이면 경고 후 그대로 진행(사용자 지정 우선).
- Produces(`render_plain.py`, §9.2·§4.6, R-22): `render_dockerfile(runtime, artifact_file)`(시그니처 불변 — `module_prefix` 인자 없음) — `FROM %s` % `runtime["runtime_image"]`(없으면 지금처럼 `eclipse-temurin:17-jre`); COPY 원본은 **runtime.json 값을 그대로** 쓴다: `COPY <runtime["jar"] or "target/"+artifact_file> /app/app.jar`(모듈 `.` Maven이면 `target/<artifact>` → 바이트 동일; `batch-app`이면 `jar == "batch-app/target/batch-app-1.0.jar"`가 이미 접두를 품고 있다), `strategy == "classes_dir"`이면 `COPY <runtime["app_artifact"]>/ /app/classes/`(Eclipse `.bbtg/build/classes/`), `lib_dir`이 있으면 `COPY <runtime["lib_dir"]> /app/lib`(`target/bbtg-lib` | `batch-app/target/bbtg-lib` | `build/bbtg-lib` | `.bbtg/build/lib`). 어디서도 모듈 접두를 덧붙이지 않는다(`batch-app/batch-app/…` 금지). `render_entrypoint(runtime) -> list` — Maven·Gradle `["java","-cp","/bbtg-overlay:/app/app.jar:/app/lib/*"]`(지금 어댑터 `compose_entrypoint` 결과와 같음), Ant·Eclipse `["java","-cp","/bbtg-overlay:" + ":".join("/app/" + e for e in entries)]`(`entries`는 `classes` 또는 `app.jar` 뒤 `lib/000-a.jar…` 순서).
- Produces(`forms_golden.py`): 지금은 `skills/`를 import하지 않으므로(실측 — 표준 라이브러리만) `sys.path.insert(0, str(REPO / "skills"))` 뒤 `importlib.util.spec_from_file_location("pte_cli", REPO / "skills/prepare-test-env/cli.py")`로 모듈을 읽어 `RUNTIME_FIELDS_4D`·`PROJECT_FIELDS_4D`를 받고(`EXCLUDED_RUNTIME_4D = pte_cli.RUNTIME_FIELDS_4D`, `EXCLUDED_PROJECT_4D = pte_cli.PROJECT_FIELDS_4D`) 자체 리터럴을 두지 않는다; inspect 엔트리 `module == "."` 정규화 제거(`strip_entry`). `excluded_present`는 이 키들의 히트를 세지 않는다(의도된 추가, R-18).

- [ ] **Step 1: 실패하는 selftest(prepare-test-env)**: `REQ-600a: runtime section has java_release/runtime_image/modules/module/build_evidence for spring-batch-plain copy (17, eclipse-temurin:17-jre, [{path:"."}], ".")`; `REQ-600a: project.java_release 17 for springboot-batch copy; spring-mybatis 11`; `REQ-604a: candidate_modules on synthetic multimodule → ["batch-app","cron-app"]; no --module → exit 2 message lists them`; `REQ-604b: --module batch-app → runtime.module == "batch-app", runtime.jar == "batch-app/target/batch-app-1.0.jar", Dockerfile line == "COPY batch-app/target/batch-app-1.0.jar /app/app.jar" (exactly one "batch-app/" prefix), context/dockerfile lines unchanged`; `REQ-604b: render_dockerfile exact COPY sources — maven module ".": "COPY target/app.jar /app/app.jar" + "COPY target/bbtg-lib /app/lib"; gradle batch-app: "COPY batch-app/build/libs/batch-app.jar /app/app.jar" + "COPY batch-app/build/bbtg-lib /app/lib"; eclipse: "COPY .bbtg/build/classes/ /app/classes/" + "COPY .bbtg/build/lib /app/lib"`(R-22, 합성 runtime dict 3종); `REQ-604b: gradle projectDir-redirected module → jar "custom/dir/build/libs/x.jar"`; `REQ-526: render_dockerfile for module "." byte-equal to frozen examples/forms/f2/docker/Dockerfile` **(green before and after)**; `REQ-589c: nonboot_signals_present(root, "spring", source_roots=("src/java",), resource_roots=("src/res",)) finds XML job under src/res; default args unchanged on tests/spring-batch-plain` **(기본 인자 green before and after)**; `REQ-589c: find_app_jar(root, module=batch-app) ignores root/target; find_app_jar(root, artifact_dir="x/build/libs") searches only there; find_app_jar(root) unchanged` **(기본 분기 green before and after — 기존 REQ-126 검사 옆)**; `REQ-589c: prepare-test-env on legacy-eclipse-shaped tree (src/jobs.xml, no src/main) detects runtime spring (not Boot)`; `REQ-602a: render_entrypoint ant entries explicit -cp order`; `REQ-600b: unsupported java level → runtime.unsupported contains java_level_unknown: . and no recipe`; `REQ-599a: --build ant on a pom project → build ant (user_flag) ` ; build_cli: `REQ-599a: add_build_args flag names == spec §10.1 list; build_options maps repeated K=V into dicts`.
- [ ] **Step 2: red 확인** — `--skill prepare-test-env`, `--skill common_lib`.
- [ ] **Step 3: 구현** — `TestEnvDetector.load()`의 `build_system`은 `classify(root, opts.build, opts)["build"]`(`None`이면 `"unknown"` 유지 + `unsupported` 사유). `detect_artifact_dir`·`detect_artifact_file`은 모듈 루트 기준으로 찾고 결과를 프로젝트 루트 상대(접두 포함)로 적는다(R-22). Files에 적은 하드코딩 행을 모두 `self.module` 루트 순회로 바꾼다(M-I2).
- [ ] **Step 4: green + 회귀** — `--skill prepare-test-env`, `--skill common_lib`, `run_tests.py`(Task 2의 `prepare-test-env(variants/*)` 중 maven·gradle 단일 모듈 케이스가 green으로 바뀌는지 — 소유 표 갱신), 골든 `--compare env` diff 0(허용 목록 밖 변화 없음).
- [ ] **Step 5: Commit** — `feat(forms-4d): build_cli common args; prepare-test-env runtime.json build/java/module fields, --module, render_plain image/prefix/explicit -cp; golden allowlist`

---

### Task 15: 레이아웃 소비자 이행 — inspect-batch(`module` 필드·§4.5 사유·모듈 전체 탐지)와 공용 라이브러리 하드코딩 제거

**REQ-IDs:** REQ-589a·c, 599a(§4.5 Boot+Ant·Eclipse), 594a, 535

**Files:**
- Modify: `skills/inspect-batch/cli.py:272-310,333-353`(275행 `src_root = root/"src"/"main"/"java"` 하나 → 모듈별 소스 루트 순회; 287행 `scan_project(root)` → layout·module 전달; `.bbtg/artifacts/*` 읽기·쓰기는 `root` 고정 — M-I8), **`detect_build_system` 실제 호출부 2곳** `skills/inspect-batch/detect_plain_batch.py:224`(`forms.scope_reasons(detect_build_system(Path(root)), None)` → `classify(root, opts.build, opts)["build"]`), `skills/inspect-batch/detect_cron_main.py:1310`(`scope_reasons(detect_build_system(ctx.root), dialect, form="F9")` → 같은 치환) — 리뷰 문구의 "`cli.py:276`·`detect_sched.py`가 호출"은 실측과 다르다(`cli.py`는 276행에서 빌드 파일 텍스트를 읽을 뿐이고 `detect_sched.py`는 호출하지 않는다), **하위 탐지기의 `src/main/*` 하드코딩·`scan_project(root)` 호출**(실측): `detect_plain_batch.py:62,159`(`src/main/resources` — `xml_rows`·`_analyze_xml_job`), `:203`(`scan_project(root)` in `analyze_plain_job`), `detect_cron_main.py:194`(`_App.src_root`), `:1052,1397,1404`(`scan_project(root)`), `detect_quartz_plain.py:266,680`(`src/main/resources`), `:681`(`scan_project`), `detect_executor.py:552`(`scan_project`), `detect_sched.py:353`(`src/main/resources` in `_load_props`), `dbjob_judge.py:173`(`src/main/resources`), `skills/common_lib/forms.py`(`SUPPORTED_BUILDS = ("maven","gradle","ant","eclipse")`, `scope_reasons(build, dialect, form, runtime=None)` — Boot+ant/eclipse → `build_unsupported: boot app requires maven or gradle (<build>)`), `skills/common_lib/runtime_adapters/base.py`(`scan_project(root, layout, module, …, boot_major)` 소비), `skills/common_lib/config_sources.py:87`(`scan(project, sysenv=True, resource_roots=None)`)·`:439`(`overlay_files(overrides, values, project_dir, resource_roots=None)`), `skills/common_lib/spring_props.py`·`inspector.py`(`layout=None`/`resource_roots=None` 인자 — None이면 지금 동작), `skills/common_lib/sql_tables.py:29-43`(`find_src_root`·`find_mapper_root` 후보 확장 — M-I6), `skills/common_lib/run_resources.py`(`stale_support_classes(project_dir, test_root)`), `skills/run-batch-job/cli.py:152-156`(`overlay_files_for(maps, values, project_dir, resource_roots=None)`), `skills/run-batch-job/probe_forms.py:158-161`(`_overlay_files`)·`:312-318`(`_fallback_files_present` — 316행 `project_dir / "src/main/resources"` 하드코딩)·`:547-552`(`_default_rebuild` — `scan_project(project_dir)`·`"target/" + artifact_file`), `skills/generate-batch-tests/templates/BatchLauncher.java:731-736`(`writePlainOverlay` — `.resolve("src/main/resources")` 하드코딩)·`skills/generate-scheduled-tests/templates/ScheduledLauncher.java:1188-1193`(`writeOverlays` — 같은 하드코딩)(`bbtg.resource.roots`), `skills/inspect-batch/selftest.py`, `skills/common_lib/selftest.py`, `skills/run-batch-job/selftest.py`, `tests/forms_golden.py`(이미 Task 14)

**Interfaces:**
- Produces(`inspect-batch`): `_run`은 `layout = build_cli.layout_from_args(root, a) or adapter.layout(root, opts)`를 얻고 `for module in layout.targets(): src_roots = [module.root(root)/s for s in module.source_roots]` 순회. 각 탐지기 호출의 `src_root` 인자는 **첫 소스 루트**를 넘기되(기존 시그니처 유지), 여러 루트가 있으면 루트마다 호출해 결과를 합친다. `project = scan_project(root, layout, module, dependencies=adapter.dependencies(root, module), jar_names=…, boot_major=opts.boot_major)`(Task 6 시그니처)가 `Project.boot_major_flag`를 채운다(`--boot-major`, §6.2). **하위 탐지기는 이 `project`(또는 `layout, module`)를 받아 쓴다** — `detect_plain_batch.xml_rows(project)`·`analyze_plain_job(..., project=project)`는 `project.resource_roots`를 순회하고(62·159·203행 하드코딩·재스캔 제거), `detect_cron_main._App`(194행)·`f8_cohabitants`/`list_rows`/`analyze`(1052·1397·1404행), `detect_quartz_plain._Beans`/`_App`(266·680·681행), `detect_executor._Ctx`(552행), `detect_sched._load_props`(353행), `dbjob_judge`(173행)도 `project=None` 기본 인자를 받아 None이면 지금 `scan_project(root)`/`src/main/*`(바이트 불변), 있으면 `project.source_roots`·`project.resource_roots`를 쓴다. `Project`에 `source_roots: tuple`·`resource_roots: tuple`(절대 경로, 기본 `(root/src/main/java,)`·`(root/src/main/resources,)`)을 둔다(Task 6 `scan_project`가 채움). **`.bbtg/artifacts/*` 읽기·쓰기(`_runtime_info`/`load_runtime`·`_load_probe`·`save_artifact`·batch-map 저장)는 `root` 고정**이고 모듈 루트(`root / module.path`)는 소스·리소스·빌드 파일 스캔에만 쓴다(M-I8 — `prepare-test-env`가 `<root>/.bbtg/artifacts/test-env/runtime.json`에 쓰는 것과 같은 위치). 모든 엔트리에 `"module": module.path`. 같은 FQN·같은 kind 엔트리가 두 모듈에 있으면 `name = "<module>:<name>"` + `warnings += ["entry_name_qualified: <name> in <m1>, <m2>"]`(§5.5). 선택자(`--job` 등)는 모듈 전체에서 찾고 `--module`이 있으면 그 모듈만. `--list` JSON 상단에 `"build": {"id": …, "warnings": […]}`와 `"modules": [paths]`(기존 키는 불변). `generation`은 `forms.scope_reasons(build, dialect, form, runtime)`의 §4.5 사유로 `unsupported`가 된다(F1·F6 Boot 엔트리 포함).
- Produces(`forms.scope_reasons(build, dialect, form="F2", runtime=None)`): `build in SUPPORTED_BUILDS`가 아니면 지금 문구(바이트 불변 — 4a 문구는 "Maven only"인데 이제 Gradle도 지원하므로 **Maven·Gradle·Ant·Eclipse 모두 지원 집합**이라 이 분기는 `build is None`이 아닌 미지원 id(예: 가짜)에서만 난다; 기존 문구는 그대로 둔다), `runtime == "boot" and build in ("ant","eclipse")` → `reasons.reason("build_unsupported: boot app requires maven or gradle (%s)", build)`.
- Produces(Java 런처): `BatchLauncher.writePlainOverlay`(731~736행)·`ScheduledLauncher.writeOverlays`(1188~1193행)의 `.resolve("src/main/resources")` 고정을 `bbtg.resource.roots` 시스템 프로퍼티(`File.pathSeparator` 구분, 프로젝트 루트 기준 상대)를 읽어 overlay 원본을 그 루트들에서 차례로 찾는 것으로 바꾸고, 프로퍼티가 없으면 지금 `src/main/resources`(오류 문구 `override_unverified: original … not found under <roots>`). 실행기(Task 16)가 `-Dbbtg.resource.roots=…`를 넘긴다(모듈 `.`이면 `src/main/resources` — 접두 없음).
- Produces(overlay 리소스 루트 — Python, M-I3): `config_sources.overlay_files(overrides, values, project_dir, resource_roots=None)`·`scan(project, sysenv=True, resource_roots=None)`는 None이면 `("src/main/resources",)`(바이트 불변), 있으면 그 루트들을 차례로 본다(`source.file`은 루트 상대 경로 그대로). 호출자 `run-batch-job/cli.py:156 overlay_files_for(..., resource_roots)`, `probe_forms._overlay_files`(161행)·`_fallback_files_present`(316행 — `contained_path(project_dir / root, rel)`를 루트마다)·`_default_rebuild`(547행 — `scan_project(project_dir, layout, module)` + `rt["jar"] or rt["app_artifact"]`)는 **runtime.json에서 레이아웃을 끌어낸다**: `source_layout.from_runtime_json(rt, project_dir).module(rt.get("module") or ".").resource_roots`에 `module.path` 접두를 붙인 튜플(`modules[*]`에 이미 `source_roots`·`resource_roots`·`output_dir`이 있으므로 runtime.json에 **새 키를 더하지 않는다** — R-18 목록 불변). `sql_tables.find_src_root(file_path)`는 `src/main/java` 조상이 없으면 `src/java`·`src`(형제에 `build.xml`/`.classpath`가 있을 때) 조상을 받고, `find_mapper_root(src_root)`는 `src_root.parent/"resources"/"mapper"` → `src_root.parent/"resources"` → `src_root.parent/"res"/"mapper"` → `src_root.parent/"res"` → `src_root/"mapper"` → `src_root.parent/"conf"` → `src_root` 순으로 존재하는 첫 디렉터리(기존 두 후보가 먼저라 기본 fixture 결과 불변, M-I6).
- Produces(`find_app_jar`): Task 14가 정한 `find_app_jar(project_root, module=None, artifact_dir=None)`를 그대로 쓴다(이 Task에서 시그니처를 다시 바꾸지 않는다). `run_resources.py:83`·`startup_probe.py:158` 호출부는 `module`·`artifact_dir`을 받아 넘기는 인자를 추가한다(None이면 지금 동작, R-F5).

- [ ] **Step 1: 실패하는 selftest(inspect-batch)**: `REQ-589a: --list over synthetic multimodule → entries carry module batch-app/cron-app; common emits none; aggregate none`; `REQ-589c: entries found under <sourceDirectory>src/java (maven) and srcDirs (gradle)`; `REQ-589a: duplicate FQN in two modules → "<module>:<name>" + warning entry_name_qualified`; `REQ-599a: boot runtime + ant build → generation unsupported with "build_unsupported: boot app requires maven or gradle (ant)"`(§4.5, 합성 Boot main + `build.xml`); `REQ-594a: single-module fixtures --list unchanged except module "."` **(green before and after, 골든이 보증)**; `REQ-589c: detect_plain_batch.xml_rows / detect_cron_main / detect_quartz_plain / detect_executor / detect_sched find jobs, props and XML under src/java + src/res (project.source_roots/resource_roots) and under src + conf (legacy-ant shape); project=None keeps src/main/*` **(None 분기 green before and after)**; `REQ-589a: inspect-batch --path <root> --module batch-app reads <root>/.bbtg/artifacts/test-env/runtime.json and writes batch-map under <root>/.bbtg (not <root>/batch-app/.bbtg)`(M-I8). common_lib: `REQ-589c: config_sources.scan/overlay_files, spring_props, inspector accept resource_roots/layout and keep default when None` **(None 분기 green before and after)**; `REQ-589c: find_mapper_root probes res/mapper, res, src_root/mapper, conf; existing resources/mapper first` **(기존 분기 green before and after)**; `REQ-589c: find_src_root returns src/java and src (ant/eclipse marker) ancestors`; `REQ-601b: stale_support_classes(test_root="bbtg-test/java") scans that root`. run-batch-job(Python): `REQ-589c: overlay_files_for / probe _overlay_files / _fallback_files_present use resource roots from runtime.json modules (src/res) and default to src/main/resources without them` **(기본 분기 green before and after)**. run-batch-job(Java): `REQ-589c: BatchLauncher.writePlainOverlay finds the original via -Dbbtg.resource.roots=batch-app/src/res, falls back to src/main/resources when unset` **(폴백 green before and after)**; generate-scheduled-tests 같은 검사 for `ScheduledLauncher.writeOverlays`.
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + 회귀** — `--skill inspect-batch`, `--skill common_lib`, `--skill run-batch-job`, `--skill generate-scheduled-tests`, `run_tests.py`(Task 2의 `inspect-batch(variants/*)` maven·gradle 케이스 green — multimodule은 Task 18), 골든 `--compare inspect` diff 0, lint 세 줄 `[]`.
- [ ] **Step 5: Commit** — `refactor(forms-4d): layout-aware inspect-batch (module field, §4.5 reason) and common_lib consumers; bbtg.resource.roots in launchers`

---

### Task 16: run-* 실행기 이행 — `classify → package → test_step`, 결과 파싱·커버리지 모듈 인자, 빌드 lint green, JaCoCo 사전 검사

**REQ-IDs:** REQ-599b·c·d, 604b, 600a(R-14), 594a

**Files:**
- Modify: `skills/run-batch-job/cli.py:490-575`(538행 `package_command(build, runtime)` → `adapter.package`), `skills/run-scheduled-job/cli.py:160-175,228-238,382-397,620-735`(166·384행 `find_app_jar`, **385·693행 `package_command(build)` — runtime 인자 없이 호출해 비 Boot Gradle에서 `bootJar`를 고르는 결함(M-I5)** → `adapter.package(..., runtime_adapter.packaging(), opts)`; 228~238행 `jar_digest` 검사), `skills/run-listener-tests/cli.py:310-330,360-370,700-860`(312·367 `find_app_jar`, 313·369·807 `package_command`), `skills/run-dbjob-tests/cli.py:650-800,915-935,995-1000`(764·920·999 `package_command`, 919·997 `find_app_jar`), `skills/common_lib/coverage_tools.py`(`parse_test_counts(output, project_dir, invocation, module=None, adapter=None)`, `generate_report(project_dir, server_dir, jacoco_cli, base_package, module=None, adapter=None)`), `skills/common_lib/runtime_adapters/base.py`(`resolve_nonboot_classpath` → 복사 단계를 어댑터에 위임), `skills/common_lib/runtime_adapters/lint.py`(`BUILD_TARGETS`·`BUILD_TOKENS`·`scan_build`), 네 실행기 selftest, `skills/common_lib/selftest.py`

**Interfaces:**
- Produces(공통 흐름, §10.1): `bres = classify(project_dir, opts.build, opts)`; 사유가 있으면 `❌ <reason>` + `EXIT_PRECHECK`; `adapter = bres["adapter"]()`; `layout = adapter.layout(project_dir, opts)`; `module = layout.module(opts.module or runtime.json["module"] or ".")`; `opts.run_id = run_id; opts.dialect = runtime.json.get("dialect") or "mysql"`(R-28 — Ant·Eclipse `test_step`이 읽는다); `java_release = resolve_release(adapter.java_release(...), opts.java_release)`; `tool = tool_jdk(opts.tool_java_home)`; `tool_jdk_reason` 있으면 `EXIT_PRECHECK`; 패키징 `run_build_step(adapter.package(project_dir, module, runtime_adapter.packaging(), opts))`(`--skip-package`면 생략; env는 `jdk_env(build_jdk(opts.build_java_home))`; **`coverage_tools.package_command` 호출 7곳 — run-batch-job 538, run-scheduled-job 385·693, run-listener-tests 313·369·807, run-dbjob-tests 764·920·999 — 를 모두 이 호출(또는 오류 문구용 `" ".join(adapter.package(...).argv)`)로 바꾼다**; 비 Boot를 다시 패키징하면 `runtime.json`의 `jar_digest`가 어긋나 run-scheduled-job 228~238행 사전 검사가 `stale jar`로 막으므로, 패키징 직후 `adapter.runtime_classpath(resolve=True)`를 다시 돌려 `jar_digest`·`lib_dir`을 runtime.json에 갱신한다(지금 `prepare-test-env --resolve-classpath`가 쓰는 것과 같은 함수) — E2E는 `prepare-test-env --resolve-classpath` 뒤 `--skip-package`로 돌려도 같다(M-I5)); 테스트 `step = adapter.test_step(project_dir, module, test_classes, invocation, props, fenv, opts)` → `argv`면 기존 `run_test_process(step.argv, …, env=run_env(step.argv, {**step.env, **fenv}))`, `call`이면 `rc = step.call()`; `parse_test_counts(out+err, project_dir, invocation, module, adapter)`; `generate_report(..., module, adapter)`. `server_dir` 기본 = `module.root/ (build/server | target/server | .bbtg/build/server)`. jar 탐색은 `find_app_jar(project_dir, module=module, artifact_dir=<adapter.runtime_classpath(resolve=False).app_artifact 부모>)`(Task 14 시그니처; `.jar`가 아닌 `classes_dir` 전략은 jar 검사를 건너뛴다). 오류 문구의 `target/*.jar 또는 build/libs/*.jar`(`run-dbjob-tests:920,999`, `run-listener-tests:313,369`, `run-scheduled-job:385`, `run_resources:85`, `startup_probe:160`) → `adapter.runtime_classpath(resolve=False).app_artifact` 경로 문자열. 리소스 루트 프로퍼티: `rel = lambda r: r if module.path == "." else module.path + "/" + r; props += ["-Dbbtg.resource.roots=" + os.pathsep.join(rel(r) for r in module.resource_roots)]` — **모듈 `.`이면 접두 없이 `src/main/resources`**(`./src/main/resources`가 아니다 — 런처 폴백과 같은 문자열이라 기존 fixture 동작 불변), `batch-app`이면 `batch-app/src/res`.
- Produces(`coverage_tools`): `parse_test_counts(..., module=None, adapter=None)` — 둘 다 None이면 지금 동작; 어댑터가 ant·eclipse면 `adapter.test_reports_dir`의 정규화 XML(`_parse_gradle_test_results` 재사용 — 형식 동일); maven·gradle 멀티 모듈이면 `<module>/target/surefire-reports` 또는 `<module>/build/test-results/<task>`도 본다. `generate_report(..., module=None, adapter=None)` — None이면 지금 경로; 있으면 `adapter.class_output_dirs`·`coverage_report_dir`·`module.source_roots`.
- Produces(`lint.py`): `BUILD_TOKENS = ("mvn", "mvnw", "gradlew", "dependency:copy-dependencies", "dependency:build-classpath", "copy-dependencies", "build.xml", ".classpath", "ANT_HOME", "--init-script")`, `BUILD_TARGETS = sorted(set(RUNTIME_TARGETS + FORMS_TARGETS + ["skills/run-batch-job/cli.py","skills/run-scheduled-job/cli.py","skills/run-listener-tests/cli.py","skills/run-dbjob-tests/cli.py","skills/prepare-test-env/cli.py","skills/common_lib/runtime_adapters/base.py","skills/common_lib/startup_probe.py","skills/common_lib/run_resources.py","skills/common_lib/source_layout.py","skills/common_lib/toolchain.py","skills/common_lib/build_cli.py"]))`(`skills/common_lib/junit_runner.py`는 Task 21 전까지 없어 `missing_targets`에 잡히므로 Task 21이 목록에 더한다), `scan_build(repo) -> list`(`_hits` 재사용; `.classpath`는 `token_regex`가 식별자 경계를 쓰므로 `\.classpath` 리터럴 매칭으로 별도 처리).
- Produces(R-14): `jacoco_precheck(java_release) -> Optional[str]` in `coverage_tools` — `find_jacoco_common_version()` < `"0.8.11"`이고 `java_release >= 21`이면 문구 반환; 네 실행기가 `--no-coverage`가 아닐 때 호출.

- [ ] **Step 1: 실패하는 selftest**: 네 실행기 스위트 — `REQ-599c: executor package/test argv for maven single module byte-equal to pre-4d capture`(변경 전 Step 0에서 가짜 `run_step`·`run_test_process`로 캡처한 argv 상수와 대조 — Boot `springboot-batch` 사본, 비 Boot `spring-batch-plain` 사본, `--test-task`·`--test-cmd`·`--include-tags`·빈 테스트 감지 각 1건), `REQ-599d: executor passes BBTG_DB_PASSWORD via env, never in argv`, `REQ-604b: --module batch-app → argv -pl batch-app -am, server_dir batch-app/target/server, -Dbbtg.resource.roots=batch-app/src/res`, `REQ-589c: module "." → -Dbbtg.resource.roots=src/main/resources (no "./" prefix); two resource roots joined with os.pathsep`, `REQ-587a: run-scheduled-job on a plain-runtime gradle project packages with adapter.package(plain_jar) (jar / bbtgCopyRuntimeLibs), never bootJar; opts.run_id/opts.dialect filled before test_step`(M-I5·R-28, 가짜 `run_build_step` 기록), `REQ-599c: after non-Boot repackage runtime.json jar_digest matches the new jar (no "stale jar" precheck)`, `REQ-600a: jacoco precheck rejects < 0.8.11 when java_release >= 21 (EXIT_PRECHECK, not a reason)`(가짜 버전), `REQ-599a: unsupported build reason → EXIT_PRECHECK with the reason text`; common_lib — `REQ-599b: lint.scan_build(repo) == []`, `REQ-599b: lint.missing_targets includes new BUILD_TARGETS`, `REQ-599c: parse_test_counts/generate_report with module=None unchanged` **(green before and after)**, `REQ-602a: parse_test_counts(adapter=ant) aggregates normalized TEST-*.xml`(합성 XML).
- [ ] **Step 2: red 확인** — 다섯 스위트(`scan_build`는 Task 0 위반 목록만큼 히트 → red).
- [ ] **Step 3: 구현** — 네 실행기를 같은 순서로 바꾼다(한 실행기씩 커밋). `runtime_adapters/base.py`의 `resolve_nonboot_classpath`는 jar_checks·runnable·`force` 폴백을 유지하고 복사 단계·`lib_dir`·경로만 `MavenAdapter.runtime_classpath`에 위임(R-F5). `COPY_DEPS` 리터럴 이동 완료, `startup_probe:160` 문구의 `mvn -q -DskipTests package` 예시는 어댑터 argv로. 빌드 lint 위반이 0이 될 때까지 Task 0 목록을 지운다.
- [ ] **Step 4: green + 회귀** — 다섯 스위트, `run_tests.py`, 골든 `--compare inspect`·`env`, lint 네 줄 `[]`. Docker가 있는 이 호스트에서 `python3 tests/e2e/batch/run_e2e.py --case E2E-B1`과 `tests/e2e/forms/run_e2e.py --case E2E-F2`를 1회 돌려 실행기 이행 회귀가 없음을 확인(직렬, 누수 0) — 보고서에 소요를 적는다.
- [ ] **Step 5: Commit** — `refactor(forms-4d): executors use build adapters (classify/package/test_step), module-aware counts/coverage, build lint green`

---

### Task 17: Gradle 비 Boot classpath — init script `bbtg-init.gradle`·`bbtgCopyRuntimeLibs`·jar 모호성

**REQ-IDs:** REQ-587a·b

**Files:**
- Create: `skills/common_lib/build_adapters/gradle/bbtg-init.gradle`
- Modify: `skills/common_lib/build_adapters/gradle.py`(`package(plain_jar)`·`runtime_classpath`), `skills/common_lib/selftest_parts/build_adapters.py`

**Interfaces:**
- Produces(`bbtg-init.gradle`, Gradle 7.6+/9.x 호환 — R-1):
  ```groovy
  allprojects { p ->
      p.plugins.withId('java') {
          p.tasks.register('bbtgCopyRuntimeLibs', Copy) { t ->
              t.dependsOn(p.tasks.named('jar'))
              t.from(p.configurations.named('runtimeClasspath'))
              t.into(p.layout.buildDirectory.dir('bbtg-lib'))
              t.duplicatesStrategy = DuplicatesStrategy.INCLUDE
          }
      }
  }
  ```
- Produces(`gradle.py`): `INIT_SCRIPT = Path(__file__).resolve().parent / "gradle" / "bbtg-init.gradle"`; `package(module, "plain_jar")` → `[cmd, "-q", "--init-script", str(INIT_SCRIPT), gradle_task_path(module, "bbtgCopyRuntimeLibs")]`(jar에 의존하므로 jar도 만들어진다). **Task 4의 어댑터 plain argv 단언(`[cmd,"-q",gradle_task_path(module,"jar")]`)을 이 argv로 바꾼다**; `legacy_argv("plain_jar")`와 `coverage_tools.package_command("gradle","plain") == ["./gradlew","-q","jar"]`는 그대로다(R-20); `runtime_classpath(resolve=True)` → `ClasspathResult("copy_dependencies", "<module>/build/libs/<jar>", "<module>/build/bbtg-lib")`, jar 선택은 `build/libs/*.jar`에서 `-plain`·`-sources`·`-javadoc` 제외 뒤 **정확히 하나**(둘 이상 → `BuildUnsupported(gradle jar ambiguous)`, 0 → `BuildFailed("build_failed: no jar under <module>/build/libs")`); `resolve=False` → 예측(`build/libs/<rootProject.name>.jar` 또는 None).
- 빌드 파일 불변: 어댑터는 SUT `build.gradle`·`settings.gradle`을 쓰지 않는다(REQ-587b 해시 불변).

- [ ] **Step 1: 실패하는 selftest(common_lib parts)**: `REQ-587b: gradle plain package argv == [gradle|./gradlew, -q, --init-script, <abs bbtg-init.gradle>, bbtgCopyRuntimeLibs]; module batch-app → :batch-app:bbtgCopyRuntimeLibs`; `REQ-587b: init script registers bbtgCopyRuntimeLibs on a real gradle 9 project (copies runtime jars incl. sibling :common to build/bbtg-lib), build.gradle/settings.gradle sha256 unchanged`(호스트 `gradle` 없으면 SKIP 명시; 임시 2-모듈 프로젝트, J17); `REQ-587b: jar selection — one jar ok, two jars → build_unsupported: gradle jar ambiguous, -plain excluded`; `REQ-587b: gradle not found → build_unsupported: gradle not found`(PATH 비움).
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + `run_tests.py`**(Task 2 `prepare-test-env(variants/gradle-*)` green 전환 확인).
- [ ] **Step 5: Commit** — `feat(forms-4d): gradle non-Boot classpath via bbtg-init.gradle bbtgCopyRuntimeLibs, jar ambiguity rule`

---

### Task 18: 멀티 모듈 배선 — Maven `-pl M -am`·Gradle `:M:`·`--module` 실행 경로·app jar 모듈 범위

**REQ-IDs:** REQ-589a·b, 604a·b

**Files:**
- Modify: `skills/common_lib/build_adapters/{maven,gradle}.py`(이미 argv 규칙 있음 — 모듈 jar 탐색·`class_output_dirs`·`coverage_report_dir` 모듈 경로), `skills/common_lib/startup_probe.py`(`find_app_jar(project_root, module, artifact_dir)` 모듈 범위 — Task 14 시그니처), `skills/prepare-test-env/cli.py`(Gradle `projectDir` 재지정 접두, 멀티 모듈 `detect_artifact_file`), `skills/run-scheduled-job/cli.py`(`--module` + agent/override 경로 `<module>/docker/...`가 아니라 **프로젝트 루트 `docker/`** 유지 — compose·Dockerfile 위치 불변), `skills/run-batch-job/cli.py`(`nonboot_maps`·`probe_stale` 모듈 jar), `tests/run_tests.py`(multimodule 케이스 green)

**Interfaces:**
- Produces: `MavenAdapter.runtime_classpath(module=batch-app)` → `app_artifact = "batch-app/target/<artifactId>-<version>.jar"`, `lib_dir = "batch-app/target/bbtg-lib"`(프로젝트 루트 상대·접두 포함 — R-22; runtime.json `jar`도 같은 값이고 `render_dockerfile`은 그대로 COPY); `find_app_jar(root, module=module, artifact_dir=…)`는 `<module>/target`만 본다(Review Focus 1). `GradleAdapter` 같은 규칙으로 `batch-app/build/libs`·`batch-app/build/bbtg-lib`(`gradle_task_path` 기준 태스크 `:batch-app:bootJar`·`:batch-app:bbtgCopyRuntimeLibs`, R-21). 멀티 모듈 테스트 argv(Task 4)의 `-Dsurefire.failIfNoSpecifiedTests=false`가 실제 `mvn -pl batch-app -am test`에서 `common` 모듈 0건을 통과시키는지 실 실행으로 확인. compose `context: ..`·`dockerfile: docker/Dockerfile`·`docker/` 산출물 위치는 프로젝트 루트 고정(§9.2), overlay·agent-cfg도 루트 `docker/`.

- [ ] **Step 1: 실패하는 selftest(common_lib parts + prepare-test-env)**: `REQ-604b: maven multi-module test argv = [mvn, -pl, batch-app, -am, test, -Dtest=…, -Dsurefire.failIfNoSpecifiedTests=false] + props`(이미 Task 4에 있으면 재확인), `REQ-604b: app artifact resolved under <module>/target only (root target ignored)`, `REQ-604b: real mvn -pl batch-app -am test -Dtest=NoSuchTest passes with failIfNoSpecifiedTests=false on tests/variants/multimodule copy`(J17, mvn 없으면 SKIP), `REQ-589b: gradle multi-module :batch-app:test and :batch-app:bbtgCopyRuntimeLibs copy sibling common jar`(호스트 gradle, SKIP 명시 가능), `REQ-604b: prepare-test-env --module cron-app on multimodule copy → module cron-app, Dockerfile COPY cron-app/target/…, compose unchanged`.
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + 회귀** — `run_tests.py`(Task 2 `inspect-batch(variants/multimodule*)`·`prepare-test-env(variants/multimodule*)` green), 골든 diff 0.
- [ ] **Step 5: Commit** — `feat(forms-4d): multi-module wiring — -pl/-am and :M: paths, module-scoped artifacts, --module through executors`

---

### Task 19: Ant — `ant_model.py` 정적 해석 + `AntAdapter` 실행·classpath 순서 보존

**REQ-IDs:** REQ-597a·b·c, 600a(Ant 행), 602a(순서 보존 classpath)

**Files:**
- Create: `skills/common_lib/build_adapters/ant_model.py`
- Modify: `skills/common_lib/build_adapters/ant.py`(전 메서드), `skills/common_lib/build_adapters/base.py`(`ordered_lib(entries, dest) -> tuple` 공용 — Eclipse도 쓴다), `skills/common_lib/selftest_parts/build_adapters.py`

**Interfaces:**
- Produces(`ant_model.py`, §4.2):
  ```python
  @dataclass class Target: name: str; depends: tuple; tasks: tuple        # tasks: ("jar", {"destfile": …}) | ("javac", {...}) | ("copy", {...}) | (name, attrs)
  @dataclass class JavacTask: srcdirs: tuple; destdir: str; classpath_refs: tuple; classpath_inline: tuple; release: Optional[str]; target: Optional[str]; source: Optional[str]
  @dataclass class AntModel: build_file: Path; project_name: str; default_target: Optional[str]; targets: dict; properties: dict; unresolved: tuple; paths: dict; imports: tuple
  def parse(build_file: Path, cli_props: dict, max_import_depth: int = 3) -> AntModel      # <import file>·<include file>(정적 경로, 깊이 3), <property file|name value|location|environment>, 불변 규칙(먼저 정의 우선, cli_props 최우선)
  def expand(model: AntModel, text: str) -> tuple               # (expanded, unresolved_names)  ${env.X} 는 unresolved
  def closure(model: AntModel, target: str) -> list             # depends 폐포 (Ant 순서: depends 먼저, 깊이 우선, 중복 제거)
  def select_target(model: AntModel, explicit: Optional[str]) -> str   # §4.2 5분기; 모호 → BuildUnsupported(ant target ambiguous (candidates: a, b; use --ant-target))
  def artifact(model: AntModel, target: str) -> tuple           # ("jar", destfile) | ("classes", destdir) ; <javac> 여러 개면 srcdir 에 test·tests·src/test 가 든 것을 빼고 하나
  def javac_of(model: AntModel, target: str) -> JavacTask
  def classpath_entries(model: AntModel, javac: JavacTask, root: Path) -> list      # 빌드 뒤 디스크 glob: fileset(dir, includes, excludes), pathelement(location|path), path refid; 선언 순서, 중복 첫 번째만
  def resource_roots(model, target, classes_dir) -> tuple       # <copy todir=classes destdir> 의 fileset dir; 없으면 ()
  def java_release(javac: JavacTask, props: dict) -> Optional[int]    # release → target → source → ant.build.javac.target → ant.build.javac.source (parse_release)
  TEST_ONLY_JAR_PREFIXES = ("junit", "hamcrest", "mockito")
  ```
- Produces(`AntAdapter`): `layout` = `single_module("ant", root, model.project_name, source_roots=javac.srcdirs, resource_roots=resource_roots or (), test_source_root=opts.test_root or BBTG_TEST_ROOT, test_resource_root=BBTG_TEST_RESOURCES, output_dir=<destdir>, java_release=…, packaging="jar"|"unknown")`(미해석 속성이 산출물·classpath에 남으면 `BuildUnsupported(ant property unresolved: <name>)`); `ant_executable(env) -> str`(PATH `ant` → `$ANT_HOME/bin/ant` → `BuildUnsupported(ant not found …)`); `package(module, "plain_jar")` → `BuildStep(argv=[ant, "-noinput", "-buildfile", <build.xml>, *("-D%s=%s" % kv for kv in opts.ant_properties), target], cwd=root, env=jdk_env(build_jdk))`, `"boot_fat_jar"` → `BuildUnsupported(boot app requires maven or gradle (ant))`; `detect(root, opts)` = `root/build.xml` 또는 `opts.ant_file`(R-24)이고 `layout`·`package`는 그 파일(`self._build_file(root, opts)`)을 모델로 쓴다; `runtime_classpath(resolve=True)` → 산출물 존재 확인(없으면 `BuildFailed("build_failed: ant artifact missing: <path>")`), `entries = classpath_entries(...)`에서 `TEST_ONLY_JAR_PREFIXES`로 시작하는 basename 제외, `base.ordered_lib(entries, root/module/".bbtg/build/lib")`가 `NNN-<basename>`(jar) / `NNN-<dirname>/`(디렉터리 통째 복사)로 복사하고 `lib/classpath.txt`(한 줄에 하나, 순서)를 쓴다 → `ClasspathResult("copy_dependencies"|"classes_dir", app_artifact, ".bbtg/build/lib", entries=("app.jar"|"classes", "lib/000-a.jar", …))`; `test_step` → `--test-task`/`--test-cmd`가 있으면 `BuildUnsupported(… test task option)`, 아니면 Task 21 `junit_runner.run(root, module, self, test_classes, invocation, sys_props, env, opts, java_release=module.java_release or opts.java_release)`을 `call`로 감싼 BuildStep(`run_id`·`dialect`는 `opts.run_id`·`opts.dialect`에서 — R-28; `copier=maven.copy_artifacts` 주입 — R-29; Task 21 전까지는 `NotImplementedError`); `test_reports_dir` = `<module>/.bbtg/build/test-reports/<run_id>`; `class_output_dirs` = `[root/<javac destdir>]`(Ant는 bbtg가 컴파일하지 않으므로 `build.xml`의 `destdir`이 JaCoCo classfiles — Ruling R-17; `.bbtg/build/classes`는 Eclipse 전용); `coverage_report_dir` = `<module>/.bbtg/build/reports/server-coverage`; `dependencies` = classpath jar 이름 `<artifactId>-<version>.jar` 파싱(버전 없으면 `""`).

- [ ] **Step 1: 실패하는 selftest(common_lib parts, 합성 `build.xml` 임시 디렉터리)**: `REQ-597b: property immutability (first definition wins, -D highest)`, `REQ-597b: <import file> depth 3 merges targets; depth 4 ignored`, `REQ-597b: depends closure order`, `REQ-597b: select_target 5-way — explicit; single jar target; no jar → single javac target; several → default if among them; otherwise ambiguous reason with sorted candidates`, `REQ-597b: artifact jar destfile / classes destdir; test javac excluded`, `REQ-597b: classpath_entries glob after build (fileset includes/excludes, pathelement, refid), declaration order, duplicate once`, `REQ-597b: unresolved ${env.X} in destfile → build_unsupported: ant property unresolved: env.X`, `REQ-600a: java_release release>target>source>ant.build.javac.target ("1.8"→8)`, `REQ-597c: ant not found → build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)`, `REQ-597a: package argv [ant, -noinput, -buildfile, build.xml, -Dk=v, jar] with build JDK env`, `REQ-602a: ordered_lib — order preserved, same basename twice → 000-a.jar/003-a.jar, classes dir copied whole, classpath.txt lines, junit/hamcrest excluded`, `REQ-599a: ant + .classpath coexist → ant`(Task 4 표 재확인), `REQ-597a: --ant-file subdir/custom.xml with no root build.xml → classify ant, layout source_roots from that file, package argv -buildfile subdir/custom.xml`(R-24), `REQ-597a: legacy-ant fixture layout == (src,), test_source_root bbtg-test/java, java_release 8`(Task 1 fixture 읽기만 — 빌드 없음).
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + `run_tests.py`**(Task 2 `inspect-batch(variants/legacy-ant)`·`prepare-test-env(variants/legacy-ant)` 중 실행 없는 정적 케이스 green; `--resolve-classpath`는 Ant 실행이 필요해 E2E-V5 소유).
- [ ] **Step 5: Commit** — `feat(forms-4d): Ant build adapter — static build.xml model, target selection, ordered runtime classpath`

---

### Task 20: Eclipse — `eclipse_model.py` 해석·컴파일 + `EclipseAdapter`

**REQ-IDs:** REQ-598a·b·c, 600a(Eclipse 행), 589c

**Files:**
- Create: `skills/common_lib/build_adapters/eclipse_model.py`, `skills/common_lib/selftest_support/eclipse_ms949/`(MS949 바이트 소스 1개 + `.settings` 2개 — 합성 fixture)
- Modify: `skills/common_lib/build_adapters/eclipse.py`, `skills/common_lib/selftest_parts/build_adapters.py`

**Interfaces:**
- Produces(`eclipse_model.py`, §4.4):
  ```python
  @dataclass class CpEntry: kind: str; path: str; output: Optional[str]; including: tuple; excluding: tuple; test: bool; attributes: dict
  @dataclass class EclipseModel: project_name: str; entries: tuple; default_output: Optional[str]; jre_container: Optional[str]; prefs: dict
  @dataclass class Resolved: source_roots: tuple; filters: dict; classpath: tuple; java_release: Optional[int]; reasons: tuple   # classpath: Path 순서 보존
  def parse(root: Path) -> EclipseModel                          # .classpath + .project(name, natures) + .settings/org.eclipse.jdt.core.prefs
  def resolve(model: EclipseModel, root: Path, opts: BuildOptions) -> Resolved   # 표 11행; 첫 미해석 항목에서 BuildUnsupported(해당 문구)
  def encoding(root: Path, project_name: str, src_path: str) -> str   # .settings/org.eclipse.core.resources.prefs: encoding/<project> → encoding/<src path> → encoding//<file>(파일 단위) → "UTF-8"
  def java_release(model: EclipseModel) -> Optional[int]        # compiler.release=enabled 일 때 compliance → codegen.targetPlatform → compiler.source → JRE_CONTAINER JavaSE-X / J2SE-1.X
  def compile(resolved: Resolved, root: Path, out_dir: Path, tool: Jdk, release: int, enc: str, per_file_enc: dict) -> None   # javac_argv(tool, release, ["-encoding", enc, "-d", out, "-cp", pathsep.join(classpath), "@sources.txt"]); 파일 단위 인코딩이 다른 소스는 그 인코딩으로 따로 컴파일(-cp 에 out 포함); 실패 → BuildFailed("build_failed: eclipse compile failed:\n" + 마지막 40줄)
  def copy_resources(resolved: Resolved, root: Path, out_dir: Path) -> int       # 비 .java 파일(including/excluding 적용) 복사, 개수 반환
  ```
  표(§4.4): `src`(상대) → 소스 루트(+`output`·`including`·`excluding`, `test=true` 제외); `src`(`/Other`) → `--eclipse-workspace`면 `<ws>/Other`를 같은 규칙으로 먼저 컴파일해 classpath, 없으면 `build_unsupported: eclipse project reference /Other (use --eclipse-workspace)`; `lib`(상대) jar/dir; `lib`(`/Other/…`) 워크스페이스; `lib`(절대) 없으면 `eclipse lib missing: <path>`; `var` → `--eclipse-var NAME=DIR`(`NAME/rest` → `DIR/rest`), 없으면 `eclipse classpath variable <NAME>`; `con` JRE_CONTAINER → Java 수준 증거만; `con` `org.eclipse.jdt.USER_LIBRARY/<name>` → `--eclipse-userlib name=DIR`의 `*.jar`, 없으면 `eclipse user library <name>`; `con` JUNIT_CONTAINER 무시; 그 밖 `con` → `eclipse container <path>`; `output` → 기본 출력(쓰지 않음).
- Produces(`EclipseAdapter`): `layout` = `single_module("eclipse", root, project_name, source_roots=resolved.source_roots, resource_roots=resolved.source_roots(비 Java 파일은 소스 루트에서 복사), test_source_root=opts.test_root or BBTG_TEST_ROOT, …, output_dir=".bbtg/build/classes", java_release=…)`; **`package(root, module, "plain_jar", opts)`**(실행기가 비 Boot 런타임에 넘기는 유일한 의도 — R-23, `classes` 의도는 없다) → `BuildStep(call=lambda: (compile(...), copy_resources(...)), label="eclipse javac → .bbtg/build/classes")`(`tool_jdk_reason` 먼저), `"boot_fat_jar"` → `boot app requires maven or gradle (eclipse)`, 그 밖 문자열 → `ValueError`; `runtime_classpath(resolve=True)` → `.bbtg/build/classes` 존재 확인 + `ordered_lib(resolved.classpath, …)` → `ClasspathResult("classes_dir", ".bbtg/build/classes", ".bbtg/build/lib", entries=("classes", "lib/000-…", …))`; `class_output_dirs` = `[<module>/.bbtg/build/classes]`; `coverage_report_dir`·`test_reports_dir`는 Ant와 같은 규칙; `dependencies` = classpath jar 이름.

- [ ] **Step 1: 실패하는 selftest(common_lib parts)**: 표 **행마다** `REQ-598b: .classpath <kind/case> → <결과|사유>`(11건 + `test=true` 제외 1건 + `--eclipse-workspace`/`--eclipse-var`/`--eclipse-userlib` 양성 3건), `REQ-598a: encoding priority project > src path > file > UTF-8`, `REQ-598a: compile MS949 source with .settings encoding (real MS949 bytes, javac --release 8 ok)`(selftest_support 합성 프로젝트, J17), `REQ-598a: compiling the MS949 file as UTF-8 → build_failed: eclipse compile failed`(음성, Review Focus 3), `REQ-598a: output goes to .bbtg/build/classes, IDE bin/ untouched, resources copied`, `REQ-600a: java_release prefs release=enabled compliance 1.8→8; JRE_CONTAINER JavaSE-17 → 17; J2SE-1.5 → 5 → java_level_unsupported`, `REQ-598a: legacy-eclipse fixture layout == (src,), java_release 8, lib entries == exact ordered basename list of 15 (spring-context-5.3.39.jar, spring-beans-5.3.39.jar, spring-core-5.3.39.jar, spring-jdbc-5.3.39.jar, spring-tx-5.3.39.jar, spring-aop-5.3.39.jar, spring-expression-5.3.39.jar, spring-batch-core-4.3.10.jar, spring-batch-infrastructure-4.3.10.jar, spring-retry-1.3.4.jar, mysql-connector-j-8.0.33.jar, slf4j-api-1.7.36.jar, slf4j-simple-1.7.36.jar, commons-logging-1.2.jar, micrometer-core-1.9.17.jar)`(Task 1 `lib.txt` 순서와 같다; fixture `lib/`는 비어 있어도 `lib` 항목 존재 검사는 **`resolve`가 jar 파일 존재를 요구**하므로 selftest는 빈 jar 파일 15개를 스크래치에 만든다), `REQ-598a: executor call EclipseAdapter().package(root, module, "plain_jar", opts) compiles to .bbtg/build/classes and copies resources; package(..., "classes", ...) → ValueError`(R-23 — 실행기와 같은 인자), `REQ-599a: eclipse m2e without pom → reason`(재확인), `REQ-600b: tool JDK 11 for eclipse compile → build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)`.
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + `run_tests.py`**(Task 2 `inspect-batch(variants/legacy-eclipse)` 정적 케이스·`var` 변형 사유 케이스 green).
- [ ] **Step 5: Commit** — `feat(forms-4d): Eclipse build adapter — .classpath/.settings model, mapping flags, javac compile to .bbtg/build/classes`

---

### Task 21: `junit_runner.py` — 테스트 의존 캐시·컴파일·Console Launcher·리포트 정규화·종료 코드; Ant·Eclipse `test_step`; troubleshoot `build_failed:`

**REQ-IDs:** REQ-602a·b·c, 588a, 553

**Files:**
- Create: `skills/common_lib/junit_runner.py`, `skills/common_lib/selftest_parts/junit_runner.py`
- Modify: `skills/common_lib/build_adapters/maven.py`(`copy_artifacts(coords, dest, runner=None) -> list` — R-29), `skills/common_lib/build_adapters/{ant,eclipse}.py`(`test_step` → `BuildStep(call=…)`, `copier=maven.copy_artifacts` 주입), `skills/common_lib/runtime_adapters/lint.py`(`BUILD_TARGETS += junit_runner.py`), `skills/troubleshoot-failures/cli.py`(`DIAGNOSTIC_RULES` + `build_failed:` 규칙, `tool JDK` 안내), `skills/troubleshoot-failures/selftest.py`

**Interfaces:**
- Produces(`junit_runner.py`, §8.2):
  ```python
  TEST_LIB_CACHE = Path.home() / ".cache" / "bbtg" / "test-lib"
  MANIFEST = "manifest.json"                                     # {"coordinates": [...], "files": {name: sha256}} — 마지막에 쓴다(완료 표식)
  def ensure_test_lib(java_release: int, dialect: str, explicit_dir=None, copier=None, cache=TEST_LIB_CACHE) -> Path
      # explicit_dir 있으면 그 디렉터리(jar ≥ 1 아니면 BuildUnsupported(reasons.reason("build_unsupported: test libraries unavailable (%s not found; use --test-lib-dir)", "maven")));
      # copier 가 None 이면 같은 사유. copier(coords: list, dest: Path) -> list 는 build_adapters.maven.copy_artifacts (R-29) — 이 파일에는 빌드 도구 이름·명령이 없다(scan_build 대상)
      # 키 = test_compat.coordinates_key(coords); <cache>/<key>/ 에 manifest 가 있고 파일·sha256 이 맞으면 재사용; 아니면 <cache>/<key>.lock 에 fcntl.flock 잡고
      #   다시 확인 → 임시 디렉터리(<cache>/.tmp-<pid>)에 copier(coords, tmp) → 파일 목록·sha256 기록 → os.replace(tmp, <key>) 뒤 manifest 쓰기
  def compile_tests(module_root: Path, test_root: Path, out_dir: Path, classpath: list, release: int, tool: Jdk) -> None
      # javac_argv(tool, release, ["-d", out, "-cp", pathsep.join(classpath), "@tests.txt"]) — tests.txt 는 test_root/**/*.java; bbtg-test/resources 를 out 으로 복사; 실패 → BuildFailed("build_failed: test compile failed:\n" + tail 40)
  def console_argv(console_jar: Path, tool: Jdk, class_path: list, select_classes: list, reports_dir: Path, sys_props: list, include_tags=None, exclude_tags=("diagnostic",)) -> list
      # [java(tool), *sys_props, "-jar", console_jar, "execute", "--class-path", pathsep.join(class_path), *("--select-class", c), "--reports-dir", reports_dir, "--details=tree", "--disable-banner", *("--include-tag", t), *("--exclude-tag", t)]
  def normalize_reports(reports_dir: Path, surefire_dir: Path) -> list       # TEST-junit-jupiter.xml → 클래스별 TEST-<FQN>.xml (testsuite 속성 tests/failures/errors/skipped 재계산, testcase classname 유지); 반환 = 쓴 파일 목록
  def run(root: Path, module: Module, adapter, test_classes: str, invocation: dict, sys_props: list, env: dict, opts: BuildOptions, java_release: int, copier=None) -> int
      # run_id = opts.run_id, dialect = opts.dialect (R-28); copier 는 어댑터가 넘긴 maven.copy_artifacts (R-29)
      # 0 = 모두 통과, 1 = 테스트 실패(또는 실행 0건 — 기존 "빈 테스트는 실패" 규칙), 2 = BuildFailed/BuildUnsupported(메시지 출력)
  ```
  `build_adapters/maven.py`: `def copy_artifacts(coords: list, dest: Path, runner=None) -> list` — `mvn` 실행 파일이 PATH에 없으면 `BuildUnsupported(test libraries unavailable (mvn not found; use --test-lib-dir))`, 좌표마다 `argv = ["mvn","-q","dependency:copy","-Dartifact=%s" % c, "-DoutputDirectory=%s" % dest]`를 `runner(argv, cwd, env)`(기본 `coverage_tools.run_step`)로 실행, 반환은 `dest` 안 jar 경로 목록. selftest의 "가짜 mvn"은 `runner` 주입(호출 횟수 기록)으로 대신한다.
  classpath 순서: 컴파일 `[test-lib jars…, app classes|jar, runtime lib entries…]`, 실행 `[test-classes, test-lib…, app, runtime lib…]`. `sys_props`는 Maven 경로와 같은 `build_sys_props(...)` 결과(비밀은 `env`로만 — Console 실행 `env = run_env(...)`). 리포트 원본 `<module>/.bbtg/build/test-reports/<run_id>/`, 정규화 `<module>/target/surefire-reports/`(R-10). stdout에는 Console 출력 꼬리와 `Tests run: N, Failures: F, Errors: E, Skipped: S` 요약 한 줄을 찍어 기존 `parse_test_counts` 정규식도 맞는다.
- Produces(`troubleshoot-failures`): 규칙 `{"pattern": r"build_failed:", "category": "BUILD_FAILED", "bucket": "환경", "hint": "빌드·컴파일 실패(Ant 대상·Eclipse javac·테스트 컴파일). 출력 마지막 40줄을 보고, 도구 JDK(--tool-java-home)·대상 release(--java-release)·classpath 매핑 플래그를 확인…"}`, `{"pattern": r"build_unsupported: tool JDK", "category": "TOOL_JDK_TOO_OLD", …}`, Boot 2 로더 오류 안내(`{"pattern": r"Could not find or load main class org\.springframework\.boot\.loader", "category": "BOOT_LOADER_MISMATCH", "hint": "... --boot-major 2 ..."}`, §15).

- [ ] **Step 1: 실패하는 selftest(common_lib parts)**: `REQ-602b: coordinates from test_compat (equal to SKILL guidance list, no rest-assured)`, `REQ-602b: cache — two processes concurrently ensure the same key → one download (copier call counter in a shared file), both see manifest`(`multiprocessing` 2개, 가짜 `copier`가 빈 jar를 쓴다), `REQ-602b: corrupted cache (sha mismatch / missing manifest) → re-download`, `REQ-602b: copier None and no --test-lib-dir → build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)`, `REQ-602b: maven.copy_artifacts argv per coordinate == [mvn, -q, dependency:copy, -Dartifact=g:a:v, -DoutputDirectory=<dest>] (runner injected); mvn absent → same reason`, `REQ-599b: junit_runner.py has 0 BUILD_TOKENS hits (lint.scan_build on that file)`, `REQ-602b: --test-lib-dir used as-is`, `REQ-602a: console_argv exact list incl. --include-tag/--exclude-tag diagnostic`, `REQ-602a: normalize_reports splits TEST-junit-jupiter.xml into TEST-<FQN>.xml per class with recomputed counts`(합성 XML 2클래스), `REQ-602c: exit codes — passing suite 0, failing test 1, compile error 2 (build_failed:), zero tests 1`(J17·실제 Console Standalone jar from ~/.m2, 합성 테스트 2개), `REQ-599d: console env carries BBTG_DB_PASSWORD, argv does not`, `REQ-602a: ant/eclipse test_step with --test-task → build_unsupported: … test task option`, `REQ-602a: compile classpath order test-lib, app, runtime lib`; troubleshoot-failures: `REQ-553: build_failed: → BUILD_FAILED; tool JDK → TOOL_JDK_TOO_OLD; Boot loader not found → BOOT_LOADER_MISMATCH hint mentions --boot-major 2`.
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + 회귀** — `--skill common_lib`, `--skill troubleshoot-failures`, lint 네 줄 `[]`, `run_tests.py`.
- [ ] **Step 5: Commit** — `feat(forms-4d): junit_runner for Ant/Eclipse tests (cached test libs, javac --release N, Console Launcher, surefire-shaped reports)`

---

### Task 22: 공용 도구 `--layout`(plan-tests·derive-test-data·find-external-calls·scan-test-assets·troubleshoot-failures·run-batch-job 테스트 탐색)

**REQ-IDs:** REQ-589c, 594a

**Files:**
- Modify: `skills/plan-tests/cli.py`(**`src/main/java` 하드코딩 실측 7곳**: `741`·`1142`·`1586`·`1690`(`src_root`/`controller_dir = project_root/"src"/"main"/"java"`), `1247-1254`(`_batch_focal`), `2382-2383`(`_src_java_root`), `2632-2638`(batch-map 위치에서 `<root>/src/main/java` 추론)), `skills/find-external-calls/cli.py:288-289`, `skills/derive-test-data/cli.py:43`, `skills/scan-test-assets/cli.py:35,1055-1079`, `skills/troubleshoot-failures/cli.py:386`, `skills/run-batch-job/cli.py:115`, 각 selftest, `tests/run_tests.py`(비표준 루트 하네스 케이스)

**Interfaces:**
- Produces: 각 CLI에 `--layout <runtime.json>`(선택) + R-12 자동 인식. `source_layout.from_runtime_json`으로 `Layout`을 얻고 `module`이 있으면 그 모듈의 `source_roots[0]`(여러 루트는 모두 후보)·`resource_roots[0]`(`derive-test-data` 매퍼 기본 `<resource_root>/mapper`)·`test_source_root`(`scan-test-assets`·`troubleshoot-failures`·`run-batch-job` 테스트 탐색)로 바꾼다. `plan-tests`의 7곳은 모두 `_src_roots(project_root, layout) -> list`(레이아웃 없으면 `[project_root/"src"/"main"/"java"]`) 하나를 거친다. `plan-tests._batch_focal`·`_src_java_root(source_file)`는 `source_file`의 조상에서 `src/main/java` 대신 **레이아웃의 소스 루트 중 하나**를 찾고, 레이아웃이 없으면 지금 규칙 + 두 가지 보강(M-I6): (a) `src/java` 조상(multimodule `batch-app`), (b) `src` 조상이고 그 부모에 `build.xml` 또는 `.classpath`가 있을 때(legacy-ant·legacy-eclipse); `source_file`이 리소스 루트의 XML(`legacy-eclipse` `src/jobs.xml`, `batch-app/src/res/jobs.xml`)이면 레이아웃의 `source_roots[0]`(없으면 형제 `java` 디렉터리 — 지금 S-I1 규칙)을 돌려준다. 입력이 없으면 동작 바이트 불변.

- [ ] **Step 1: 실패하는 selftest(각 스킬)**: `REQ-589c: <skill> --layout uses module source/test root (src/java, bbtg-test/java)`(합성 runtime.json + 합성 소스), `REQ-589c: <skill> without --layout and without runtime.json unchanged` **(green before and after)**, `REQ-589c: runtime.json auto-recognized when present`, plan-tests: `REQ-589c: _src_java_root — src/main/java (unchanged), src/java ancestor, src ancestor with build.xml|.classpath sibling, XML source_file under src/res → layout source root`, `REQ-589c: all 7 src/main/java sites go through _src_roots (grep of plan-tests/cli.py for '"src" / "main" / "java"' == 1 hit inside _src_roots)`. 하네스: `run_tests.py`에 `plan-tests(variants/multimodule)`·`derive-test-data(variants/multimodule)`·`scan-test-assets(variants/legacy-eclipse)` 정적 케이스(Task 2 등록분이 아니면 여기서 등록 — 보고서에 적음).
- [ ] **Step 2: red** → **Step 3: 구현** → **Step 4: green + 회귀** — 여섯 스위트, `run_tests.py`(기존 HTTP fixture 케이스 불변).
- [ ] **Step 5: Commit** — `feat(forms-4d): --layout input for shared batch-generation tools (default behavior unchanged)`

---

### Task 23: 고정 산출물 `examples/variants/*` + E2E-V1~V8 green + 시간 예산

**REQ-IDs:** REQ-585a, 586a·b, 587a, 588a·b, 589a·b·c, 597a, 598a·c, 599a, 600a·b·c, 602a, 603a·b, 604a·b, 605a, 595, 535

**Files:**
- Create: `examples/variants/<10>/{docker/,<test_source_root>/,.bbtg/artifacts/{batch-map,test-env}/}`, `examples/variants/README.md`
- Modify: `tests/e2e/variants/run_e2e.py`(실측 `CASE_BUDGET` 참고값·오류 매칭 보정만 — 단언 약화 금지), `examples/README.md`(variants 절), `tests/expected_counts.py`(`HARNESS_CASES` 실측 — V1·V8 자식 하네스의 `HARNESS_RATIO` 라벨이 이 값을 읽는다), `tests/expected_red.py`(이 Task 소유 항목 제거)

**Interfaces:**
- Produces(고정 산출물 계약): 각 fixture의 생성 테스트는 기준 fixture 고정 산출물(`examples/batch`·`examples/scheduled`·`examples/forms/{f2,f3,f8,f9}`)을 **Java 8 문법·J8 헬퍼·변환된 지원 클래스**로 다시 쓴 것이다. Boot 2: `--spring.batch.job.names` 인자·`spring.batch.initialize-schema`; Spring 5: `javax`; Gradle: 소스 동일(기준 산출물 복사 + Dockerfile `FROM`·COPY 경로만 `build/libs`·`build/bbtg-lib`); multimodule: `batch-app`·`cron-app` 각각 `.bbtg/artifacts/test-env/runtime.json`(`module`)과 Dockerfile(COPY 접두); legacy-ant·legacy-eclipse: `bbtg-test/java/**`, Dockerfile `FROM eclipse-temurin:8-jre` + `COPY .bbtg/build/lib /app/lib` + 명시적 `-cp`. `check-test-code --java-release <N> --runtime-json …`가 모든 고정 테스트에서 ERROR 0이어야 한다(E2E가 단언).
- 보고서: 케이스별 소요(초)와 `E2E-V-ALL total`, 누수 검사 결과, `11-jre`·`21-jre` pull 여부.

- [ ] **Step 0: `expected_counts.HARNESS_CASES` 실측 갱신** — `python3 tests/run_tests.py`(J17)로 지금 통과 수(161 + 4d 케이스, XFAIL 0이어야 한다 — 남은 run_tests XFAIL이 있으면 그 소유 task가 끝나지 않은 것)를 읽어 `tests/expected_counts.py HARNESS_CASES`에 쓰고, `EXPECTED_RED`에서 `HARNESS_RATIO` 의존 라벨(batch `E2E-B8` 등)을 지운다. V1·V8은 자식 batch·scheduled 하네스의 `REQ-037`류 라벨이 `COUNTS.HARNESS_RATIO`를 `run_tests` 출력에서 찾으므로 이 갱신 없이는 green이 될 수 없다(F-I3). README·ci.yml·plugin.json 문구는 Task 24가 맞춘다(그동안 `E2E-F12` "version/counts consistent" 라벨은 `EXPECTED_RED`에 남는다 — 소유 24).
- [ ] **Step 1: 고정 산출물 작성** — fixture 순서 V7(정적) → V2 → V3 → V4 → V1 → V8 → V5 → V6. 각 fixture마다 스크래치에서 실제 파이프라인(`inspect-batch` → `prepare-test-env` → (probe) → 생성(수작업) → `check-test-code` → `run-*`)을 돌려 산출물을 만들고 `examples/variants/<name>/`에 고정한다. 생성 테스트의 기대값은 기준 fixture 테스트와 같다.
- [ ] **Step 2: 케이스별 green** — J17 접두(`gradle-java-executor`는 variant.json `jdk`에 따라 하네스가 J21을 넣는다), `python3 tests/e2e/variants/run_e2e.py --case E2E-V7`, `--case E2E-V2`, … 각각 PASS·누수 0·fixture 불변. 실패는 제품 코드를 재현 selftest와 함께 고친다(단언 약화 금지 — 출력 형식 가정이 틀렸을 때만 매칭 수정).
- [ ] **Step 3: `--all` 실측** — `python3 tests/e2e/variants/run_e2e.py --all` → 모든 케이스 PASS, `E2E-V-ALL total <t>s (limit 5400s)` PASS, RUN_ID 잔여 0. 소요를 `CASE_BUDGET` 참고값으로 기록(강제는 5400 하나).
- [ ] **Step 4: expected_red 정리** — `tests/expected_red.py`에서 `E2E-V1`~`E2E-V8`·`E2E-V-ALL`·run_tests 케이스를 지우고 `python3 tests/run_tests.py`가 `Results: N/N passed, 0 xfail`(N = `HARNESS_CASES`)임을 확인한다. 이 시점 `EXPECTED_RED`에 남는 것은 Task 24 소유(`E2E-V-DOCS`, forms `E2E-F12` fixture 표·수치 라벨)뿐이어야 하며 selftest `REQ-605a: EXPECTED_RED keys ⊆ {Task 24 owned}`로 고정한다.
- [ ] **Step 5: Commit** — `test(forms-4d): frozen artifacts examples/variants (10) and E2E-V1~V8 green`

---

### Task 24: 문서·버전·최종 회귀 — README KO/EN 지원 빌드·버전 표, `docs/batch-forms.md`, SKILL `compatibility`, `expected_counts`, plugin 1.9.0, 매트릭스 60/60, spec §18

**REQ-IDs:** REQ-606a, 570, 580, 590~596(재확인), 605a, 전 4d REQ 매트릭스 green

**Files:**
- Modify: `README.md`, `README.en.md`(지원 빌드·버전 표 + 한계 절 + fixture 표 10행 + 수치·1.9.0), `tests/expected_red.py`(마지막 항목 제거 → `{}`), `docs/batch-forms.md`(§"새 빌드 도구·버전을 추가할 때 고칠 위치"), `docs/java-level-compat.md`(Task 11 — 링크 점검), `skills/{inspect-batch,prepare-test-env,run-batch-job,run-scheduled-job,run-listener-tests,run-dbjob-tests,generate-batch-tests,generate-scheduled-tests,generate-listener-tests,generate-dbjob-tests,check-test-code,inspect-stack}/SKILL.md`(`compatibility:` — 예 inspect-batch `"Spring Batch 4.3/5.x, Spring Boot 2.7/3.x, Spring Framework 5.3/6.x, Java 8+, Maven/Gradle/Ant/Eclipse"`), `tests/expected_counts.py`(`HARNESS_CASES`=실측, `SELFTEST_SUITES=21`, `PLUGIN_VERSION="1.9.0"`, `SKILLS=29`), `.claude-plugin/plugin.json`(1.9.0 + description에 "Maven·Gradle·Ant·Eclipse, Java 8~21, Boot 2.7/3, Spring 5.3/6"), `.github/workflows/ci.yml` 주석 수치, `docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md`(매트릭스 4d 15행 🟢 + 테스트 이름, Coverage 60/60, REQ-590~595 재확인 근거 "4d 재확인 2026-11-xx"), `docs/superpowers/specs/2026-11-14-batch-forms-4d-design.md`(§18 정오표: Ruling **R-1~R-29 전부**와 구현 중 발견; §9.2 허용 목록·§12.2 V3 문구·§12.1 README 셀 규칙 본문 수정), `tests/e2e/variants/README.md`

**Interfaces:**
- Produces(README 표, REQ-606a): 제목 KO `## 지원 빌드·버전` / EN `## Supported builds and versions`. 행 = 빌드 4종(Maven, Gradle, Ant, Eclipse) × 런타임 3종(Boot, Spring 비 Boot, 순수 Java), 열 = Java 8 / 11 / 17 / 21 / 비고. 셀 값은 `지원`·`지원(미검증)`·`미지원(<이유>)`·`—`만 쓴다(EN `supported`·`supported (unverified)`·`unsupported (<reason>)`·`—`). **셀 규칙(R-26)**: 어떤 E2E가 그 (빌드 × 런타임 × Java) 조합을 실제로 돌릴 때만 `지원`. 검증된 셀 = 기존 fixture(Maven×Boot×17: springboot-*; Maven×Spring×17: spring-batch-plain·spring-quartz-plain·java-quartz; Maven×순수 Java×17: java-executor·java-cron-main; Gradle×Boot×17: springboot-jpa는 HTTP 파이프라인만이라 배치 표에서는 `지원(미검증)`) + variants(Maven×Boot×8: V1·V8; Maven×Spring×11: V2·V4 multimodule; Gradle×Spring×17: V3; Gradle×Spring×11·Gradle×순수 Java×11: V4 multimodule-gradle; Gradle×순수 Java×21: V3; Maven×순수 Java×11: V4 cron-app; Ant×순수 Java×8: V5; Eclipse×Spring×8: V6). 그 밖 코드 경로가 있는 조합(Gradle×Boot 2·Gradle×Boot 3 배치·Maven×Boot×11/21·Ant×Spring·Eclipse×순수 Java 등)은 `지원(미검증)`. 미지원 셀: Ant×Boot·Eclipse×Boot = `미지원(Boot fat jar는 Maven·Gradle 플러그인으로만)`. 비고 열에 Ant 호스트 요구·Eclipse 매핑 플래그·HTTP 파이프라인 범위(Maven·Gradle 단일 모듈·`src/main/java`)·Gradle 9.5.1 실측(R-1). variants 하네스 `E2E-V-DOCS`가 KO/EN 표의 셀을 `_table_rows`와 같은 방식으로 파싱해 동일함을 단언하고(forms E2E-F12와 같은 꼴, 첫 셀 정규식 `^(Maven|Gradle|Ant|Eclipse)$`), `VERIFIED_CELLS`(하네스 상수 — 위 목록을 `tests/variants/*/variant.json`의 `build`·`runtime`·`java_release`와 기존 fixture 표에서 계산)와 README `지원` 셀 집합이 같음을 단언한다(`지원(미검증)`은 집합 밖).
- Produces(한계 절): Ant 호스트 요구(`ant` 또는 `ANT_HOME`), Eclipse 매핑 플래그 3종, Boot+Ant·Eclipse 미지원, Boot 버전 불명 → Boot 3 가정(`--boot-major 2`), HTTP 파이프라인은 Maven·Gradle 단일 모듈만, Gradle 동적 설정은 리터럴만, JaCoCo 0.8.11+(Java 21).
- Produces(fixture 표): `tests/variants/*` **10행**(`run_tests.FIXTURES` 키 `variants/<name>` 10개와 README 표 이름이 같아야 forms E2E-F12 "README KO/EN fixture table = run_tests FIXTURES"(`tests/e2e/forms/run_e2e.py:2265`)가 통과 — `README_FIXTURE_EXCLUDES`·`FIXTURE_KEY_EXCLUDES`는 변경 없음; `multimodule-gradle`도 한 행이다).
- Produces(`docs/batch-forms.md`): 절 "14. 새 빌드 도구·버전을 추가할 때 고칠 위치" — `build_adapters/<id>.py` + `registry.ADAPTERS`, `source_layout`(루트 규칙), `java_level`(증거 행), `runtime_adapters/versions.py`(메이저 관문), `lint.BUILD_TOKENS`, `test_compat.ROWS`, fixture(`tests/variants` + `variant.json`), E2E(`variants` 하네스 케이스), README 표.

- [ ] **Step 1: 문서 갱신** — 위 Interfaces. `docs/java-level-compat.md`·SKILL 링크가 존재하는지 `python3 -c` 스크립트로 확인(scratch).
- [ ] **Step 2: 수치·버전** — `tests/expected_counts.py`(HARNESS_CASES는 Task 23 Step 0이 실측했으므로 재확인만), `plugin.json` 1.9.0, `ci.yml` 주석, README KO/EN 수치 문구(`N케이스`·`21스위트`·`스킬 29개`·`1.9.0` / EN). 그 뒤 `tests/expected_red.py`의 남은 항목(`E2E-V-DOCS`, forms `E2E-F12` 라벨)을 지워 `EXPECTED_RED == {}`로 만들고 `python3 tests/e2e/variants/run_e2e.py --self-check`·`tests/e2e/forms/run_e2e.py --self-check`로 "unexpected pass" 없음을 확인한다(R-19).
- [ ] **Step 3: 요구사항 매트릭스·spec §18·spec 본문 역전파** — 4d 15행에 테스트 이름(부록 A 그대로) + 🟢, Coverage `60/60 green (100%)`, `Coverage(4d): 15/15`; REQ-590~595 행에 재확인 근거; **REQ-594(a)** 문구를 R-18 목록(runtime 7종 + project 2종)으로 갱신. spec §18 정오표는 **Global Constraints의 Ruling R-1~R-29 전부**를 번호순으로 옮긴다(R-1 Gradle 9.5.1·블록형 sourceCompatibility, R-2 패키징 2단계, R-3 selftest 배치, R-4·R-5 고정 산출물·variant.json, R-6 J8 패키지, R-7 stale 표식 2행, R-8 test_compat 행·db_drivers, R-9 Boot 2 빌드 JDK, R-10 리포트 위치, R-11 후보 판정, R-12 `--layout` 자동 인식, R-13 PlainJavaAdapter, R-14 JaCoCo, R-15 docs skip, R-16 하네스 자기 검사, R-17 Ant classfiles, R-18 골든 허용 목록, R-19 expected_red, R-20 package_command 고정 argv, R-21 Gradle 이름·태스크 경로, R-22 경로 기준, R-23 Eclipse plain_jar, R-24 detect(opts), R-25 V3 artifactId 집합, R-26 README 셀 규칙, R-27 rest-assured 제외, R-28 BuildOptions run_id·dialect, R-29 copy_artifacts) + 구현 중 드러난 차이. spec 본문도 함께 고친다: §9.2 허용 목록(R-18), §12.2 V3 단언(R-25), §12.1 README 표 셀 규칙(R-26), §3.1 BuildOptions 필드(R-28), §8.2 테스트 의존 획득(R-27·R-29).
- [ ] **Step 4: 문서 사용성 점검(완료 신호)** — README 빠른 시작을 처음 보는 사람 관점으로 따라가며(J17, `tests/variants/legacy-ant` 스크래치에 `ANT_HOME` 설정 → `prepare-test-env` → 생성 테스트 복사 → `run-scheduled-job`) 막히는 단계가 없는지 확인하고 결과를 보고서에 적는다. `docs/java-level-compat.md`의 명령·링크 실행 확인.
- [ ] **Step 5: 최종 회귀(직렬, J17 접두, 누수 검증 포함)** — 순서대로: `python3 -m compileall -q skills tests`; lint 네 줄 `[]`; `python3 tests/run_tests.py`(= `expected_counts.HARNESS_RATIO`); `python3 tests/run_selftests.py`(21/21, SKIP 0 — JDK 8 있는 이 호스트); `python3 tests/forms_golden.py --compare inspect`·`--compare env` diff 0; `python3 tests/e2e/batch/run_e2e.py --all`; `tests/e2e/scheduled/run_e2e.py --all`; `tests/e2e/listener/run_e2e.py --all`; `tests/e2e/dbjob/run_e2e.py --all`; `tests/e2e/forms/run_e2e.py --all`; `tests/e2e/forms/run_e2e.py --regression`; `tests/e2e/variants/run_e2e.py --all`(≤ 5400초). 각 뒤 `docker ps -a --filter label=bbtg.run=<RUN_ID>`·네트워크·볼륨 0, `docker compose ls`에 이 세션 프로젝트 없음. 결과(수치·소요·RUN_ID)를 보고서와 `tests/e2e/variants/README.md` 실측 절에 적는다.
- [ ] **Step 6: Commit** — `docs(forms-4d): README KO/EN build/version support table, batch-forms.md, SKILL compat, version 1.9.0, matrix 60/60`

---

## 부록 A. 4d REQ 수용 항목 → Task → 테스트 이름

| REQ | 항목 | Task | 테스트(selftest 이름 접두 / E2E 라벨) |
|---|---|---|---|
| REQ-585 | (a) Java 11 + Spring 5 F2·F3 E2E, `java_release=11`·`eclipse-temurin:11-jre`·`spring5` | 1, 2, 6, 23 | E2E-V2(REQ-585a); selftest `REQ-586d: spring gate — spring.version 5.3.39 → spring5 …` |
| REQ-586 | (a) Boot 2 F1 batch `--all --fixture`, `--spring.batch.job.names=` | 1, 2, 6, 7, 23 | E2E-V1(REQ-586a·588); `REQ-586a: Boot2Adapter.job_launch_args == ["--spring.batch.job.names=settleJob"] …`; `REQ-586a: manifest_is_boot_loader accepts Boot 2 loader FQN …` |
| REQ-586 | (b) Boot 2 scheduled `--all --fixture` | 1, 2, 23 | E2E-V8(REQ-586b·588) |
| REQ-586 | (c) listener Boot 2 경고·dbjob 차단 | 6 | `REQ-586c: boot2 → warnings contains unverified_runtime: boot2 …`; `REQ-586c: boot2 still blocked by runtime_boot_majors`; `REQ-586c: compute_schema_init reads spring.batch.initialize-schema when boot_major == 2 …` |
| REQ-586 | (d) 버전 관문 3분기 ×2, override Spring 5·6 컴파일·no-op | 6, 9 | `REQ-586d: boot gate — …`; `REQ-586d: spring gate — …`; `REQ-586d: --boot-major 2 …`; `REQ-586d: _boot_priority works when the boot candidate is boot2`; `REQ-586d: override templates compile on Spring 5.3.39 classpath`; `REQ-586d: NoopTaskScheduler no-op on Spring 5 and Spring 6 …` |
| REQ-587 | (a) Gradle F2·F8 E2E, `build=gradle`·`copy_dependencies`·artifactId 집합 동일(R-25), Java 21 | 1, 2, 16, 17, 23 | E2E-V3(REQ-587a·600); `REQ-587a: run-scheduled-job on a plain-runtime gradle project packages with adapter.package(plain_jar) …, never bootJar …` |
| REQ-587 | (b) init script argv·빌드 파일 해시 불변 | 4, 17 | `REQ-587b: gradle plain package argv == […, --init-script, …, bbtgCopyRuntimeLibs] …`; `REQ-587b: init script registers bbtgCopyRuntimeLibs on a real gradle 9 project …`; `REQ-587b: jar selection …`; `REQ-587b: gradle not found …`; `REQ-587b: gradle dependencies() literals and boot plugin version` |
| REQ-588 | (a) Java 8 fixture 4종 E2E green, `release 8`, `eclipse-temurin:8-jre` | 1, 2, 8~11, 23 | E2E-V1·V8·V5·V6(REQ-588a) |
| REQ-588 | (b) Java 8 JVM agent fire `clock=yes` | 11, 23 | E2E-V5(REQ-588b); `REQ-588b: agent premain loads on JDK 8 JVM` |
| REQ-589 | (a) Maven 멀티 모듈 `--list` module 필드·`--module` 실행 green | 3, 15, 18, 23 | E2E-V4(REQ-589a); `REQ-589a: maven <modules> recursion depth 4 …`; `REQ-589a: --list over synthetic multimodule → entries carry module …`; `REQ-589a: duplicate FQN in two modules → …` |
| REQ-589 | (b) Gradle 멀티 모듈 | 3, 17, 18, 23 | E2E-V4(REQ-589b); `REQ-589b: gradle settings include literals …`; `REQ-589b: gradle_task_path — root → "bootJar"; :batch-app → ":batch-app:bootJar"; …`(R-21); `REQ-589b: gradle dynamic include → warning …`; `REQ-589b: gradle multi-module :batch-app:test …` |
| REQ-589 | (c) 비표준 소스 루트 탐지·계획·실행·JaCoCo, `--layout` 없으면 불변, 기존 fixture `modules==[{"."}]` | 3, 14, 15, 16, 22, 23 | E2E-V4·V6(REQ-589c); `REQ-589c: maven sourceDirectory/… build-helper add-source`; `REQ-589c: gradle sourceSets literals …`; `REQ-594a: existing fixtures all single module "." …`; `REQ-589c: nonboot_signals_present(root, "spring", source_roots=("src/java",), resource_roots=("src/res",)) …`; `REQ-589c: find_app_jar(root, module=batch-app) ignores root/target …`; `REQ-589c: prepare-test-env on legacy-eclipse-shaped tree … detects runtime spring`; `REQ-589c: detect_plain_batch.xml_rows / detect_cron_main / … find jobs, props and XML under src/java + src/res …`; `REQ-589c: config_sources.scan/overlay_files, spring_props, inspector accept resource_roots/layout …`; `REQ-589c: find_mapper_root probes res/mapper, res, src_root/mapper, conf …`; `REQ-589c: find_src_root returns src/java and src …`; `REQ-589c: overlay_files_for / probe _overlay_files / _fallback_files_present use resource roots from runtime.json modules …`; `REQ-589c: BatchLauncher.writePlainOverlay finds the original via -Dbbtg.resource.roots=… `; `REQ-589c: module "." → -Dbbtg.resource.roots=src/main/resources (no "./" prefix) …`; `REQ-589c: <skill> --layout uses module source/test root …`; `REQ-589c: <skill> without --layout … unchanged`; `REQ-589c: _src_java_root — src/main/java (unchanged), src/java ancestor, src ancestor with build.xml|.classpath sibling, XML source_file under src/res …`; `REQ-589c: all 7 src/main/java sites go through _src_roots …` |
| REQ-597 | (a) Ant E2E(`.classpath` 공존 → ant, 호스트 Ant, `bbtg-test/java` green, `--ant-file`) | 1, 2, 4, 19, 21, 23 | E2E-V5(REQ-597a); `REQ-599a: ant + .classpath coexist → ant`; `REQ-597a: package argv [ant, -noinput, …]`; `REQ-597a: --ant-file subdir/custom.xml with no root build.xml → classify ant, …`(R-24; Task 4 classify 표의 `ant_file` 행 포함) |
| REQ-597 | (b) 정적 해석 selftest(불변·import·폐포·5분기·glob·미해석) | 19 | `REQ-597b: property immutability …`; `REQ-597b: <import file> depth 3 …`; `REQ-597b: depends closure order`; `REQ-597b: select_target 5-way …`; `REQ-597b: classpath_entries glob after build …`; `REQ-597b: unresolved ${env.X} … → build_unsupported: ant property unresolved: env.X` |
| REQ-597 | (c) 대상 모호·Ant 부재 사유 | 2, 19 | E2E-V7(REQ-597c); `REQ-597c: ant not found → …`; `REQ-597b: select_target 5-way …`(ambiguous 분기) |
| REQ-598 | (a) Eclipse E2E(`.bbtg/build/classes`, IDE output 불변, MS949, green, 실행기 의도 `plain_jar`) | 1, 2, 20, 21, 23 | E2E-V6(REQ-598a — JaCoCo 리포트·`TEST-*.xml`·명시적 `-cp` 순서 포함); `REQ-598a: compile MS949 source with .settings encoding …`; `REQ-598a: output goes to .bbtg/build/classes, IDE bin/ untouched …`; `REQ-598a: executor call EclipseAdapter().package(root, module, "plain_jar", opts) compiles …`(R-23); `REQ-598a: legacy-eclipse fixture layout == (src,), java_release 8, lib entries == exact ordered basename list of 15 …` |
| REQ-598 | (b) `.classpath` 항목 11행 selftest | 20 | `REQ-598b: .classpath <kind/case> → <결과|사유>`(11건 + 제외·매핑 양성 4건) |
| REQ-598 | (c) `var` 항목 사유·`--eclipse-var` green | 2, 20, 23 | E2E-V6(REQ-598c); `REQ-598b: .classpath var → build_unsupported: eclipse classpath variable MYLIB` / `--eclipse-var` 양성 |
| REQ-599 | (a) 판정 우선순위 표·`build_ambiguous`·`no build file`·§4.5 | 4, 14, 15, 2 | `REQ-599a: classify priority table`; `REQ-599a: eclipse m2e container without pom → …`; `REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates …`; `REQ-599a: boot runtime + ant build → generation unsupported …`; `REQ-599a: --build ant on a pom project …`; E2E-V7(REQ-599) |
| REQ-599 | (b) 빌드 lint 0 + 가짜 어댑터 선택 | 4, 16, 21 | `REQ-599b: fake build adapter registered → classify picks it …`; `REQ-599b: every BuildAdapter contract method present on all ADAPTERS with identical parameter names`(R-28); `REQ-599b: lint.scan_build(repo) == []`; `REQ-599b: lint.missing_targets includes new BUILD_TARGETS`; `REQ-599b: junit_runner.py has 0 BUILD_TOKENS hits …`(R-29) |
| REQ-599 | (c) 기존 Maven argv 바이트 동일, HTTP `detect_build_system`·`build_test_command`·`package_command` 불변 | 4, 16, 13 | `REQ-599c: maven module "." package/test argv byte-equal to 4c`; `REQ-599c: gradle module "." test argv byte-equal to 4c …`; `REQ-599c: GradleAdapter.package in a root without gradlew → PATH gradle; with gradlew → ./gradlew`(R-20); `REQ-599c: BuildOptions field names == spec §10.1 flag snake_case + run_id/dialect …`; `REQ-599c: executor package/test argv for maven single module byte-equal to pre-4d capture`; `REQ-599c: after non-Boot repackage runtime.json jar_digest matches the new jar …`; `REQ-599c: parse_test_counts/generate_report with module=None unchanged`; 하네스 기존 HTTP fixture 케이스(run_tests 불변) |
| REQ-599 | (d) BuildStep 비밀 argv 금지 | 4, 16, 21 | `REQ-599d: no secret in any BuildStep argv`; `REQ-599d: executor passes BBTG_DB_PASSWORD via env, never in argv`; `REQ-599d: console env carries BBTG_DB_PASSWORD, argv does not` |
| REQ-600 | (a) 빌드별 증거·`"1.8"`→8·`java_release`·`runtime_image`, 골든 11 + jpa 17·mybatis 11, Java 21 green | 3, 5, 14, 19, 20, 2, 23 | `REQ-600a: parse_release table`; `REQ-600a: lts/runtime_image …`; `REQ-600a: java_release_of maven order …`; `REQ-600a: java_release_of gradle …`; `REQ-600a: expected_java_release table matches …`; `REQ-600a: runtime section has java_release/runtime_image/…`; `REQ-600a: project.java_release 17 for springboot-batch copy; spring-mybatis 11`; `REQ-600a: java_release release>target>source>ant.build.javac.target`; `REQ-600a: java_release prefs release=enabled …`; 하네스 `expected_java_release(<fixture>)`; E2E-V3(21) |
| REQ-600 | (b) `java_level_unknown:`·`--java-release` user_flag·범위 밖·tool JDK 사유·빌드 8+도구 17 조합 | 5, 14, 20, 2 | `REQ-600b: level_reason None → java_level_unknown: …`; `REQ-600b: tool_jdk_reason …`; `REQ-600b: javac_common_flags …`; `REQ-600b: build_jdk/tool_jdk precedence …`; `REQ-600b: "build JDK 8 + tool JDK 17" …`; `REQ-600b: --build-override precheck accepts release 8 with javac 17 …`(×3 실행기); `REQ-600b: unsupported java level → runtime.unsupported contains java_level_unknown: .`; `REQ-600b: tool JDK 11 for eclipse compile → …`; E2E-V7(REQ-600) |
| REQ-600 | (c) agent class major 52, override는 SUT release | 11, 5, 23 | `REQ-600c: agent jars — every .class major version == 52`; `REQ-600c: agent_build javac argv has --release 8 and common flags`; E2E-V5(REQ-600) |
| REQ-601 | (a) 지원 클래스·override(Spring 5·6)·agent `--release 8` 0 오류, 템플릿 토큰 0건 | 8, 9, 10, 11, 12 | `REQ-601a: javac --release 8 compiles common java_templates + batch templates + J8/J8Http (0 errors)`; `REQ-601a: scheduled templates + override javac --release 8 …`; `REQ-601a: <kind> templates (+override) javac --release 8 …`(listener·dbjob); `REQ-601a: templates (26 + J8/J8Http + override + agent sources) have 0 forbidden tokens at java_release=8` |
| REQ-601 | (b) 동작 selftest 통과 + JDK 8 런타임, stale 표식 | 8, 9, 10, 15 | `REQ-601b: J8Probe behavior on JDK 17 and JDK 8`; `REQ-601b: J8Http GET/POST/DELETE …`; `REQ-601b: existing BatchLauncher/BatchMeta Java checks still pass`; 기존 288·listener·dbjob 검사(green before and after); `REQ-601b: stale_support_classes flags copies without "bbtg-support-version: 4d" …`; `REQ-601b: copy-and-substitute keeps marker — batch family …` / `— scheduled family …` / `— listener family` / `— dbjob family`(R-7); `REQ-601b: stale_support_classes(test_root="bbtg-test/java") scans that root` |
| REQ-601 | (c) check-test-code 토큰 표 양성·음성, Dockerfile FROM, 테스트 루트 | 12 | `REQ-601c: <label> positive (release 8)` / `negative in comment/string` / `allowed at release <min>`(표 행마다); `REQ-601c: var token — positive … / negative …`; `REQ-601c: Optional.isEmpty …`; `REQ-601c: Dockerfile FROM mismatch → ERROR, match → none`; `REQ-601c: test file outside test_source_root → ERROR`; `REQ-601c: --runtime-json fills …` |
| REQ-602 | (a) Ant·Eclipse 실행기 — `--release N` 컴파일·Console·`TEST-<FQN>.xml`·명시적 `-cp` 순서(동명 jar·클래스 디렉터리) | 19, 21, 14, 16, 23 | E2E-V5·V6(REQ-602); `REQ-602a: ordered_lib — order preserved, same basename twice …`; `REQ-602a: render_entrypoint ant entries explicit -cp order`; `REQ-602a: console_argv exact list …`; `REQ-602a: normalize_reports splits …`; `REQ-602a: compile classpath order …`; `REQ-602a: parse_test_counts(adapter=ant) aggregates normalized TEST-*.xml`; `REQ-602a: ant/eclipse test_step with --test-task → …` |
| REQ-602 | (b) `test_compat` 단일 출처(inspect-stack, `"1.8"`, `db_drivers`), 캐시 동시·손상 복구, mvn 부재 사유 | 13, 21 | `REQ-602b: test_compat rows — …`; `REQ-602b: row("1.8"→8) is ROWS[8] …`; `REQ-602b: row(None) is ROWS[17]; row(7) → java_level_unsupported; …`; `REQ-602b: test_lib_coordinates(…) … and no rest-assured`(R-27); `REQ-602b: coordinates_key stable …`; `REQ-602b: clean-process import — … common_lib.test_compat, common_lib.db_drivers …`(R-8); `REQ-602b: inspect-stack DB_DRIVER_DEFAULTS is common_lib.db_drivers.DB_DRIVER_DEFAULTS (same object)`; `REQ-602b: coordinates from test_compat …`; `REQ-602b: cache — two processes concurrently … (copier call counter …)`; `REQ-602b: corrupted cache … → re-download`; `REQ-602b: copier None and no --test-lib-dir → …`; `REQ-602b: maven.copy_artifacts argv per coordinate == […] (runner injected); mvn absent → same reason`(R-29); `REQ-602b: --test-lib-dir used as-is` |
| REQ-602 | (c) 종료 코드 1·2 | 21 | `REQ-602c: exit codes — passing suite 0, failing test 1, compile error 2 (build_failed:), zero tests 1` |
| REQ-603 | (a) 메타 방언 3분기(Java·probe), Batch 4 E2E green | 7, 23 | `REQ-603a: BatchMeta.dialect — PARAMETER_NAME → BATCH5, KEY_NAME → BATCH4, neither → AssertionError …`; `REQ-603a: BATCH4 query uses KEY_NAME/STRING_VAL …`; `REQ-603a: probe meta_dialect 3-way …`; `REQ-603a: params_sql batch4 text`; `REQ-603a: schema_resource_for("mariadb", batch4 …)`; E2E-V1·V6 |
| REQ-603 | (b) `JobBuilderFactory`·`StepBuilderFactory` 탐지, 경고 제거 | 7, 23 | `REQ-603b: JobBuilderFactory.get("dailyJob") and StepBuilderFactory.get("step1") extracted …`; `REQ-603b: no "JobBuilderFactory … 미지원" warning`; `REQ-603b: non-factory ident.get("x") is not a job`; E2E-V1 |
| REQ-604 | (a) `--module` 없으면 후보 목록 오류 | 14, 2, 23 | `REQ-604a: candidate_modules on synthetic multimodule → …; no --module → exit 2 message lists them`; E2E-V4(REQ-604) |
| REQ-604 | (b) `--module` → runtime.module·COPY 원본(접두 1회)·test_source_root·`-pl M -am`/`:M:` | 4, 14, 16, 18, 23 | `REQ-604b: maven multi-module argv -pl batch-app -am …`; `REQ-604b: --module batch-app → runtime.module == "batch-app", runtime.jar == "batch-app/target/batch-app-1.0.jar", Dockerfile line == "COPY batch-app/target/batch-app-1.0.jar /app/app.jar" …`; `REQ-604b: render_dockerfile exact COPY sources — maven module "."; gradle batch-app; eclipse`(R-22); `REQ-604b: gradle projectDir-redirected module → jar "custom/dir/build/libs/x.jar"`; `REQ-604b: --module batch-app → argv -pl batch-app -am, server_dir …`; `REQ-604b: app artifact resolved under <module>/target only …`; `REQ-604b: real mvn -pl batch-app -am test … failIfNoSpecifiedTests=false …`; `REQ-604b: prepare-test-env --module cron-app …`; E2E-V4 |
| REQ-605 | (a) variants `--all` ≤ 5400초 | 2, 23 | E2E-V-ALL `total <t>s (limit 5400s)`(REQ-605a); `REQ-605a: EXPECTED_RED keys ⊆ {Task 24 owned}`(R-19) |
| REQ-606 | (a) README KO/EN 지원 빌드·버전 표 셀 동일 + `지원` 셀 = 검증 셀(R-26) + 한계 절 | 24, 2 | E2E-V-DOCS(REQ-606a — KO/EN 동일 + `VERIFIED_CELLS` 등식) |
| REQ-594 | (a) 골든 불변(허용 추가 = runtime 7종 + project 2종, R-18) | 0, 4, 6, 14, 15, 24 | `tests/forms_golden.py --compare inspect/env` diff 0(하네스 `inspect-batch(forms-golden)`·`prepare-test-env(forms-golden)`; 허용 목록은 `RUNTIME_FIELDS_4D`·`PROJECT_FIELDS_4D` import); `REQ-594a: existing fixtures classify unchanged`; `REQ-594a: single-module fixtures --list unchanged except module "."`; `REQ-586d: scan_project(layout) … scan_project(root, boot_major=2).boot_major_flag == 2` |
| REQ-590~593, 595, 596 | 1~3b·forms 회귀, 누수 0, forms 예산 | 24 | 다섯 기존 하네스 `--all` + forms `--regression` 전부 PASS, RUN_ID 잔여 0 |

## 부록 B. 소유 표(Task 2 red → green 전환 Task)

실행 가능한 정본은 `tests/expected_red.py`의 `EXPECTED_RED`(R-19)이며 이 표와 같아야 한다(Task 2 보고서가 대조). 소유 task는 완료 시 자기 항목을 지운다; 지우지 않은 채 통과하면 "unexpected pass"로 실패한다.

| 하네스/E2E 케이스 | 소유 Task |
|---|---|
| `HARNESS_RATIO` 의존 E2E 라벨(batch `E2E-B8` "run_tests N/N, selftests …" 등 — Task 2가 `grep -n HARNESS_RATIO tests/e2e/*/run_e2e.py`로 확정) | 23(Step 0 `expected_counts.HARNESS_CASES` 실측) |
| forms `E2E-F12` "README KO/EN fixture table = run_tests FIXTURES", "version/counts consistent (README, plugin.json, CI, …)" | 24 |
| `inspect-batch(variants/springboot2-*)`, `prepare-test-env(variants/springboot2-*)` | 6, 7, 14 |
| `inspect-batch(variants/spring5-*)`, `prepare-test-env(variants/spring5-*)` | 6, 14 |
| `inspect-batch(variants/gradle-*)`, `prepare-test-env(variants/gradle-*)` | 14, 17 |
| `inspect-batch(variants/multimodule*)`, `prepare-test-env(variants/multimodule*)`(`--module` 오류·선택) | 15, 18 |
| `inspect-batch(variants/legacy-ant)`, `prepare-test-env(variants/legacy-ant)` 정적 | 19 |
| `inspect-batch(variants/legacy-eclipse)`(+ `var` 변형), `prepare-test-env(variants/legacy-eclipse)` 정적 | 20 |
| `expected_java_release(<fixture>)` | 5(Boot `project.java_release`), 14(비 Boot runtime), 19·20(Ant·Eclipse) |
| `plan-tests/derive-test-data/scan-test-assets(variants/…)` `--layout` | 22 |
| E2E-V7 | 5, 14, 15, 19, 20 |
| E2E-V2, V3, V4, V1, V8, V5, V6, V-ALL, V-DOCS | 23(V-DOCS는 24) |
| Task 4 어댑터 Gradle plain argv 단언(`[cmd,"-q",gradle_task_path(module,"jar")]`) — red가 아니라 **교체** 대상 | 17(init script argv로 바꿈; `legacy_argv`·`package_command("gradle","plain")` 단언은 불변 — R-20) |

## 부록 C: 3-벤더 리뷰 처리

리뷰 라운드 1(2026-11-14): GPT 슬롯 `G-I1..I18`, Gemini 슬롯 `M-I1..I8`, Fable 슬롯 `F-I1..I16`. 처리 = 반영(ACCEPT) / 일부 반영(PARTIAL, 사유) / 기각(REJECT, 사유). 모든 위치 주장은 저장소에서 다시 확인했고 틀린 것은 각 줄에 적었다.

| 리뷰 ID | 처리 | 반영 위치 / 사유 |
|---|---|---|
| G-I1 / M-I4 | 반영 | fixture 수 10으로 통일(Goal·Architecture·파일 구조·Task 1·2·23·24·expected_java_release·README 10행). |
| G-I2 / F-I4 | 반영 | R-29: `maven.copy_artifacts(coords, dest, runner)` + junit_runner `copier` 주입, `scan_build` 대상 유지(Task 21). |
| G-I3 | 반영 | R-23: `classes` 의도 삭제, `EclipseAdapter.package(..., "plain_jar")`가 컴파일, 실행기 호출 그대로 재현하는 selftest(Task 4·20). |
| G-I4 | 반영 | Task 1 Step 2 Ant 스파이크를 J17 `javac --release 8`로(JDK 8 javac에는 `--release` 없음). |
| G-I5 | 반영 | R-24: `classify(root, override, opts)`·`detect(root, opts)`, `--ant-file` 단독 선택 selftest(Task 4·19). |
| G-I6 | 반영 | R-21: Gradle `Module.name` 정규형 + `gradle_task_path`, 루트·중첩·projectDir 재지정 정확 단언(Task 3·4·17·18). |
| G-I7 | 반영 | R-22: `ClasspathResult` 경로 = 루트 상대·접두 포함, `render_dockerfile` 접두 미부가, Maven·Gradle·Eclipse COPY 원본 정확 단언(Task 14·18). |
| G-I8 | 반영 | Task 0 인벤토리·Task 9·10 컴파일을 Boot 2.7.18+Spring 5.3.39+Batch 4.3.10 / Boot 3.2.5+Spring 6.1.14+Batch 5.1.1 완전 폐포(`dependency:build-classpath`)로; 언어 수준 오류와 classpath 오류 분리. |
| G-I9 | 반영 | R-7: 표식은 2행, stale 판독은 앞 5행, 가족별 복사·치환 selftest(Task 8·9·10). |
| G-I10 | 반영 | V1·V8 자식 하네스 `--keep` + `workspace:` 줄 파싱 + 부모 `finally` 삭제(Task 2). |
| G-I11 / F-I8 | 반영 | R-18 단일 정의(runtime 7 + project 2), `RUNTIME_FIELDS_4D`/`PROJECT_FIELDS_4D` 상수, forms_golden import, Task 24가 REQ-594(a)·spec §9.2 갱신. |
| G-I12 | 반영 | legacy-eclipse lib 15개 정확 basename 순서 목록(Task 1·20). |
| G-I13 / F-I3 | 반영 | R-19 `tests/expected_red.py` XFAIL 매니페스트(exit 0, unexpected pass 실패), 부록 B 정본화, Task 23 Step 0 `HARNESS_CASES` 실측 갱신. |
| G-I14 / F-I9 | 반영 | 판정 번호순 정렬(R-15 위치), R-19~R-29 추가, Task 24 정오표가 R-1~R-29 전부 포함. |
| G-I15 | 반영 | R-8: `common_lib/db_drivers.py` 중립 모듈, inspect-stack·test_compat 둘 다 import, clean-process import selftest(Task 13). |
| G-I16 / F-I14 | 반영 | Task 6 `scan_project(..., boot_major=None)`; Task 16 리소스 루트 프로퍼티 모듈 `.` 접두 없음 + selftest. |
| G-I17 / F-I2 | 반영 | R-20: `package_command`는 `legacy_argv` 고정 리터럴(저장소에 `gradlew` 없음 실측), 실행기는 어댑터 API; Task 17이 어댑터 plain argv 단언만 교체. |
| G-I18 | 일부 반영 | 새 Gradle×Boot 2 fixture는 두지 않음(예산 ≤ 5400초, 사용자 요청 없음). 대신 R-26 README 셀 규칙 `지원(미검증)` + `VERIFIED_CELLS` 등식(Task 24·E2E-V-DOCS). |
| M-I1 | 반영 | Task 15: `detect_{plain_batch,cron_main,quartz_plain,executor,sched}.py`·`dbjob_judge.py`에 `project`/layout 전달, 실측 행 번호로 교정. **리뷰 주장 중 틀린 것**: `cli.py:276`은 `detect_build_system`을 호출하지 않고(빌드 파일 텍스트 읽기), `detect_sched.py`도 호출하지 않는다 — 실제 호출부는 `detect_plain_batch.py:224`·`detect_cron_main.py:1310` 둘뿐. `detect_plain_batch.py:63`은 62행. |
| M-I2 | 반영 | Task 14: `forms.nonboot_signals_present(..., source_roots, resource_roots)`, `TestEnvDetector` 하드코딩 행(1176·1181·1200·1213·1319·1775 + 추가 실측 599·631·650·1121·1508), `find_app_jar(project_root, module=None, artifact_dir=None)` + 호출부 전부(추가 실측 `run_resources.py:83`; `run-listener-tests` 312(리뷰 311)·`run-dbjob-tests` 997(리뷰 998)). |
| M-I3 | 반영 | Task 15: `config_sources.scan/overlay_files(resource_roots)`, `run-batch-job/cli.py:156`, `probe_forms` 161·316·547, `BatchLauncher.writePlainOverlay`(731~736)·`ScheduledLauncher.writeOverlays`(1188~1193) `bbtg.resource.roots`. runtime.json 새 키는 두지 않고 `modules[*]`에서 도출(R-18 불변). `config_sources.py` 실제 행은 87·439(리뷰 90·449). |
| M-I5 | 반영 | Task 16: `package_command(build)` 호출 7곳(run-batch-job 538, run-scheduled-job 385·693, run-listener-tests 313·369·807, run-dbjob-tests 764·920·999 — 리뷰는 3곳만 들었음) → `adapter.package(..., packaging(), opts)`; 재패키징 뒤 `jar_digest` 갱신 또는 `--skip-package`(stale 검사 실제 위치 228~238행, 리뷰 216). |
| M-I6 | 반영 | Task 15 `find_src_root`/`find_mapper_root` 후보 확장(실제 위치 `sql_tables.py:29-43`, 리뷰 235·244); Task 22 plan-tests 하드코딩 7곳(741·1142·1586·1690·1247·2382·2632 — 리뷰가 든 1586·1690 외 741·1142도 실측) + `_src_java_root` src/java·src·XML 처리. |
| M-I7 | 반영 | 현재 계획에서는 forms `--fixture-map`이 Task 2에 있어 Task 2에 반영: 키 집합 불변·값만 덮기, `_prepare_workspace`(356행, mvn 374행) 빌드 분기 + `java_env_for`, `self_check` 2591~2597 등식 유지. 리뷰의 "Task 22 / E2E-V1..V6 forms 확장"은 이전 구조 기준. E2E-F12 실제 위치 2198·2265(리뷰 2449). |
| M-I8 | 반영 | Task 15: `.bbtg/artifacts/*` 읽기·쓰기는 `root` 고정, 모듈 루트는 스캔에만 + selftest. |
| F-I1 | 반영 | R-1 확장: Gradle fixture `java { sourceCompatibility = JavaVersion.VERSION_N }`, `java_release_of` 블록형 파싱 + selftest(Task 1·3). |
| F-I5 | 반영 | R-27: `test_lib_coordinates`에서 rest-assured 제거(examples에 import 0건 실측), 전이 불필요 좌표만. |
| F-I6 | 반영 | R-28: `BuildOptions.run_id`·`dialect`, Task 4·16·19·20·21 일관 사용, `inspect.signature` 매개변수 이름 계약 selftest. |
| F-I7 | 반영 | E2E-V6에 JaCoCo 리포트(classfiles `.bbtg/build/classes`)·exec·`target/surefire-reports/TEST-*.xml`·entrypoint `-cp` == `classpath.txt` 순서(`/app/classes` 선두)·check-test-code 단언 추가(Task 2). |
| F-I10 | 반영 | R-9 문구: V1은 `java.version 1.8`→source/target 8, V8은 `maven.compiler.release 8`. |
| F-I11 | 반영 | "26개(override 6 포함) + J8/J8Http + agent 소스 9개"로 통일(실측 18+6+2, agent 9); Task 0의 "26 + override 4 + 2" 이중 계산 제거. |
| F-I12 | 반영 | `Optional.isEmpty`는 `scan_forbidden` 특수 분기(Optional 변수·체인), `var` 정규식 `(?:final\s+)?` + `re.M`(Task 12). |
| F-I13 | 반영 | `test_compat.row()` 규칙 표 정리(None→ROWS[17]+경고, <8→JavaLevelError, 8~10→8, 11~16→11, 17~20→17, ≥21→21); `javac_common_flags` 정의는 `java_level.py`, `toolchain` 재노출(Global Constraints·Task 5·13). |
| F-I15 | 반영 | R-25: V3 artifactId 집합 동일, 버전 차이는 보고만; Task 24가 spec §12.2 역전파. |
| F-I16 | 반영 | Task 6 Step 4 상호 참조를 Step 1 캡처(`_CLASSIFY_BEFORE`)로 고치고 fixture별 버전 출처 표(Boot 부모 9 / `spring.version` 선언 4 + spring-mybatis 5.3.30 HTTP 전용 / plain) 추가. |

기각: 없음(G-I18만 일부 반영 — 사유 위).
