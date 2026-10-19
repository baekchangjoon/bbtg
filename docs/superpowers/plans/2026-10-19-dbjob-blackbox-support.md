# DB 기반 분산 스케줄러(JobRunr · db-scheduler) 블랙박스 테스트 지원 구현 계획 (3b차)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg가 JobRunr recurring 잡과 db-scheduler RecurringTask·OneTimeTask를 진입점 `db_job`으로 탐지하고, 스케줄 테이블 행 조작(당기기·INSERT·주차)과 메타 테이블 완료 판정으로 블랙박스 테스트를 생성·실행·검증한다. 버전별 값은 어댑터에만 둔다.

**Architecture:** 3a(`worktree-batch-listener-support`, HEAD `9401c69`) 위에 쌓는다.
- 먼저 `run-listener-tests`의 브로커 무관 공유 SUT 골격을 `skills/common_lib/shared_sut.py`로 옮긴다(별도 선행 커밋, 3a 동작 불변).
- 버전 어댑터: Python `skills/common_lib/dbjob_adapters/`(계약·`jobrunr_v9`·`dbscheduler_v16`·레지스트리·DDL 렌더·정규 덤프·격리 lint) + Java `DbJobAdapter`와 구현 2개. 판정기·실행기·`DbJobEnv`는 어댑터 능력값(`capabilities`)과 SQL 템플릿만 쓴다.
- 신설: `inspect-batch`의 `detect_dbjob.py`·`dbjob_judge.py`, `generate-dbjob-tests`(지시서·템플릿·`DbJobInvokeRunner`), `run-dbjob-tests`(실행기), fixture `tests/springboot-dbjob`, E2E `tests/e2e/dbjob/run_e2e.py`.
- 실행 모델: 공유 SUT(원래 entrypoint, run 스키마 `<base>_T<runId>dbj`) + 테스트별 인스턴스(원래 entrypoint, 테스트별 스키마) + 주입 인스턴스(`dbjob-isolated`, 오버라이드 jar).

**Tech Stack:** Python 3.9+(스킬), Java 17(템플릿·fixture), Spring Boot 3.5.16, JobRunr 9.0.1(`jobrunr-spring-boot-3-starter`), db-scheduler 16.12.0(`db-scheduler-spring-boot-starter`), MyBatis(`mybatis-spring-boot-starter` 3.0.4), MySQL 8, Docker compose v2, JUnit 5 병렬, JaCoCo 0.8.12, WireMock 3.5.4.

**Spec:** `docs/superpowers/specs/2026-10-19-dbjob-blackbox-support-design.md`
**요구사항명세:** `docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md` (REQ-301~405, 대상 96)

## Global Constraints

- **worktree**: `/Users/changjoonbaek/workspace_claude-code/bbtg/.claude/worktrees/batch-dbjob-support`, 브랜치 `worktree-batch-dbjob-support`. 모든 명령은 이 디렉터리에서 실행한다. 다른 저장소로 `cd`하거나 `git -C`를 쓰지 않는다. worktree 격리 가드 때문에 변수로 계산한 경로를 명령에 넣지 말고, 복잡한 처리는 scratchpad의 Python 스크립트 파일로 실행한다(한글 줄이 있으면 `# -*- coding: utf-8 -*-`).
- **JDK**: 기본 `java`는 11이다. Java 단계(fixture 빌드, selftest, E2E)는 `JAVA_HOME=/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home PATH="$JAVA_HOME/bin:$PATH"`를 앞에 붙인다. 완료 판정 실행은 JDK 17이며 REQ-302·349 selftest의 SKIP은 green이 아니다(REQ-395).
- **회귀 실행 순서**: `python3 tests/run_tests.py`를 **먼저**, 그다음 `python3 tests/run_selftests.py`. 새 worktree에서 순서를 바꾸면 `plan-tests`·`derive-test-data`·`run-listener-tests`가 fixture batch-map 부재로 실패한다(기존 순서 의존 — 이번 범위에서 고치지 않는다).
- **기준선(3a HEAD `9401c69`, 요구사항명세 부록 C)**: `run_tests.py` 60/60, selftest 19스위트 — assess-coverage 55, check-test-code 203, common_lib 137, dependency-map 50, derive-test-data 55, find-external-calls 37, generate-listener-tests 108, generate-scheduled-tests 131, inspect-batch 378, mutate-red-params 54, plan-tests 163, prepare-test-env 107, run-batch-job 67, run-listener-tests 102(+1 skip), run-scheduled-job 87(+1 skip), server-coverage 38, troubleshoot-failures 33, assess-mutation·scan-test-assets(수치 미출력). 모든 task 뒤 각 스위트는 이 수 이상이고 실패 0이다.
- **최종 수치**: `run_tests.py` 70/70, `run_selftests.py` 21/21(tree-sitter 유/무 모두), `python3 -m compileall -q skills tests` 0, plugin `1.5.0`.
- **Python 3.9 문법**: `from __future__ import annotations` 아래에서만 `list[str]` 어노테이션. `match`, `X | Y` 타입 합집합(런타임 평가 위치) 금지.
- **Java**: 템플릿 Java 17. 오버라이드 소스는 `javac --release <SUT java.version>`. `DbJobInvokeRunner`는 db-scheduler·Jackson 클래스를 **리플렉션으로만** 참조한다.
- **버전 지침(사용자 명시 요구)**: 판정기(`detect_dbjob.py`의 판정 흐름, `dbjob_judge.py`)·실행기(`run-dbjob-tests/cli.py`)·`DbJobEnv.java`·`generate-dbjob-tests/SKILL.md` 지시 단계에 어댑터의 테이블 이름, `prop_keys` 값, 상태 값, kind 리터럴(`jobrunr.recurring` 등)을 쓰지 않는다. 격리 lint(Task 4)가 강제한다. 분기는 `capabilities(kind)` 값으로만 한다.
- **템플릿 패키지**: 같은 패키지 지원 클래스(`DbJobEnv`, `DbJobAdapter`, `JobRunr9Adapter`, `DbScheduler16Adapter`, `JavaSerial`)는 `package ${PACKAGE};`로 시작한다. 1·2차 `BatchLauncher`·`Db`·`SchemaDb`·`TestSchema`·`MiniJson`·`WireMockStubs`·`CronEval`·`InvokeLauncher`를 함께 복사한다. 오버라이드 `DbJobInvokeRunner`는 고정 패키지 `io.bbtg.override`.
- **명명**: compose 서비스 `db`, `wiremock`, `dbjob`, `dbjob-isolated`. 공유 SUT 컨테이너 `bbtg-<RUN_ID>-dbjob`, 테스트별 `bbtg-<RUN_ID>-<tid>`, 라벨 `bbtg.run=<RUN_ID>`. run 스키마 `<base>_T<runId>dbj`. 공유 SUT exec tid `T<runId>DBJS0000`. 락 키 `dbjob:<lib>:<name>`, `table:<T>`, `batch:global`.
- **시각 리터럴**: `far_past = TIMESTAMP '2000-01-01 00:00:00'`, `far_future = meta.far_future`(기본 `TIMESTAMP '2099-01-01 00:00:00'`, `timestamp` 컬럼이면 `TIMESTAMP '2037-12-31 00:00:00'`). 컨테이너 `TZ=UTC`, DB `--default-time-zone=+00:00`, JDBC `connectionTimeZone=UTC`.
- **사유 접두 닫힌 집합**: `unsupported_version:`, `nudge_failed:`, `unresolved_property:`, `no_isolation:`, `injection_unavailable:`(하위 `unprobed|json|loader|override`), `coexisting_conflict:`, `target_reexec:`, `persistent_schedule:`, `non_sql_storage:`, `schedule_disabled:`, `unsupported_time_type:`.
- **종료 코드**: 0/1/3/4/130, 우선순위 130 > 3·1(먼저 정해진 값) > 4, 공유 SUT 사망은 0→1. 알 수 없는 `--dbjob` id exit 1, `--adapter` id exit 2.
- **호스트 포트**: MySQL 13307, WireMock 9091(1·2차와 같다). E2E는 다른 단계 E2E와 **동시에 돌리지 않는다**(직렬).
- **비밀값 마스킹**: `redact_sys_props`/`redact_text`(Python)·`BatchLauncher.redact`(Java).
- **테스트 자원 정리**: 테스트가 띄운 compose 프로젝트·컨테이너·스키마는 모든 종료 경로에서 정리한다. 누수 점검은 이 세션 RUN_ID 집합과 기록한 compose 프로젝트로 한정한다. 누수가 0이 아니면 green으로 주장하지 않는다.
- **언어·커밋**: 산문·주석은 한국어, 식별자·커밋 메시지는 영어. 커밋 트레일러 2줄 필수: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`, `Claude-Session: https://claude.ai/code/session_01GXX3jXsHfbKpYAwDqtjUNU`(실행 세션이 다른 값을 주면 그것을 쓴다).
- **selftest 실행 단위(C2)**: `tests/run_selftests.py --skill <name>`은 값 하나만 받는다. 여러 스위트는 `--skill`을 스위트마다 따로 호출하거나 전체(`python3 tests/run_selftests.py`)를 돌린다.
- **어댑터 레지스트리 원소(C4)**: `registry.ADAPTERS`는 어댑터 **클래스** 목록이다. 사용처(계약 selftest, lint, `select`, 판정기, 실행기)는 `cls()`로 인스턴스를 만든다. `register(cls)`·`unregister(id)`·`by_id(id) -> cls|None`·`for_lib(lib) -> list[cls]`·`select(...) -> dict`(`adapter`는 id 문자열).
- **완료 상태 이름(C5)**: 중립 열거값 `DONE_OK`, `DONE_ERR`, `PENDING`, `GONE`을 쓴다(어댑터 상태 값 `SUCCEEDED`/`FAILED` 등과 겹치지 않게). `Completion.succeeded()`/`failed()`는 `DONE_OK`/`DONE_ERR`를 본다.
- **psql argv 정본(C6)**: `db_exec_command(base, "postgresql", user, password, db)` = `base + ["exec", "-T", "db", "psql", "-U", user, "-d", db, "-tA", "-c"]`이고 SQL은 마지막 인자 하나로 붙인다. `-tAc` 합친 형태는 쓰지 않는다.
- **진단 테스트 위치(G3)**: diagnostic 테스트는 `src/test/java/<pkg>/blackbox/diagnostic/`(패키지 `<pkg>.blackbox.diagnostic`)에만 둔다. E2E-D1과 하네스의 DB1~DB7 검증 대상 선택자는 `blackbox/*DbJobBlackBoxTest.java`(하위 `diagnostic/` 제외)다. Task 3이 선택자 함수와 그 selftest를 만든다.
- **JUnit 병렬 설정(G1)**: 생성 지시서와 fixture 산출물은 `src/test/resources/junit-platform.properties`(없을 때만 생성, 있으면 덮어쓰지 않음)에 `junit.jupiter.execution.parallel.enabled=true`, `junit.jupiter.execution.parallel.mode.default=concurrent`, `junit.jupiter.execution.parallel.mode.classes.default=concurrent`, `junit.jupiter.execution.parallel.config.strategy=fixed`, `junit.jupiter.execution.parallel.config.fixed.parallelism=4`를 둔다. E2E-D5는 중첩 판정 전에 이 설정이 실효인지 사전 단언한다.
- **run record(G2)**: `DbJobEnv`·`DbJobInvokeRunner` 경로의 run record는 1차 `BatchLauncher.writeRunRecord(tid, appArgs, exitCode, started, ended, stdoutTail, state)`로만 쓴다. tid당 파일 1개(같은 tid의 후속 기록은 교체). 상태: 인스턴스 기동 `STARTED` → 정상 종료 `STOPPED`(컨테이너가 스스로 끝났으면 `EXITED`) / 시한 초과 `TIMEOUT`, 공유 SUT 경로(`insertOneTime`·`nudge`)는 트리거 시 `STARTED` → 완료 시 `STOPPED`, 주입(`invoke`)은 2차 `InvokeLauncher` 규칙 그대로.
- **골든 입력(C16)**: REQ-403 골든의 **입력**은 커밋된 파일만 쓴다(gitignore된 `.bbtg/artifacts`를 읽지 않는다). CI의 `compat-py39` 잡은 `run_tests.py` 없이 `run_selftests.py`만 돌리므로, 3b가 추가하는 selftest는 필요한 batch-map을 스스로 만들거나 커밋된 사본을 읽는다. 기존 3개 스위트의 순서 의존은 이번 범위 밖이다(사용자 결정).
- **DDL 출처(C8)**: `ddl/dbscheduler_v16-mysql.sql`·`-postgresql.sql`은 `curl -fsSL https://raw.githubusercontent.com/kagkarlsson/db-scheduler/v16.12.0/db-scheduler/src/test/resources/mysql_tables.sql`(sha256 `9d79190848a2d83f375d208078a955410abd7e6e1499bf105fa1e951c4d88e69`)과 `…/postgresql_tables.sql`(sha256 `250c9ce181b49dd0d0b51652c87473ff0fdc0dc8107614e5d9e00e4ea8bb9c15`)에서 받는다(2026-10-19 확인, HTTP 200). 원문을 `ddl/upstream/`에 그대로 커밋하고, 템플릿은 그것에서 테이블 이름 자리만 `{tasks}`로 바꾼다.
- **외부 루프 산출 시점(C17)**: Task 3은 E2E 스크립트·케이스 판정·diagnostic 테스트 **명세**(클래스명·태그·출력 줄·단언)를 확정한다. diagnostic 테스트 **소스**와 고정 산출물은 Task 17이 만든다. Task 3~16 동안 D1~D16은 red가 정상이다.
- **사전 점검 판정(부록 C)**: 각 task 끝의 "사전 점검 판정" 블록은 같은 task 앞 서술보다 우선한다. 구현자는 자기 task 본문과 이 Global Constraints만 본다고 가정하고 블록을 자기완결로 적었다.
- **E2E 헬퍼 복사 관례 유지(판정 #28 기각)**: `tests/e2e/dbjob/run_e2e.py`는 1·2·3a처럼 자기완결 스크립트이며 다른 E2E 모듈을 import하지 않는다.
- **이중 루프**: 하네스 10케이스(Task 2)와 E2E D1~D17(Task 3)은 기능보다 먼저 red로 작성하고, 기능이 들어올 때까지 약화하지 않는다. 출력 형식 가정이 틀렸을 때만 매칭을 고치고, 동작이 틀리면 제품 코드를 재현 테스트와 함께 고친다.
- **테스트 의존 정책**: 생성기는 빌드 파일을 자동 수정하지 않는다. fixture `pom.xml`은 test 의존을 미리 가진다.

## 공통 selftest 헬퍼 (C3 — 각 스위트의 첫 task가 추가한다)

모든 check는 `check(name, actual, expected)` 3인자다. 스위트마다 아래 헬퍼가 없으면 그 스위트를 처음 고치는 task의 Step 1에서 추가한다.

`skills/common_lib/selftest.py`(Task 0 Step 1):

```python
import json, re  # noqa: E402  — 평문 json·re (#1: 헬퍼·이후 snippet 이 쓴다)
import json as _json, os as _os, shutil as _shutil, subprocess, tempfile as _tf  # noqa: E402
_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parent.parent
_skips = []
def skip(name, reason):
    _skips.append((name, reason))
def _find_jdk_tool(name):
    jh = _os.environ.get("JAVA_HOME", "")
    return str(Path(jh) / "bin" / name) if jh and (Path(jh) / "bin" / name).exists() else _shutil.which(name)
JAVAC, JAVA = _find_jdk_tool("javac"), _find_jdk_tool("java")
def _javac_major(javac):
    try:
        p = subprocess.run([javac, "-version"], capture_output=True, text=True)      # 1회만 실행(#1)
        return int(re.search(r"(\d+)", p.stdout + p.stderr).group(1))
    except (OSError, ValueError, AttributeError):                                   # NameError 등은 삼키지 않는다(조용한 SKIP 금지)
        return 0
_JDK17 = bool(JAVAC and JAVA) and _javac_major(JAVAC) >= 17
def _tmp_registry(lines):
    d = Path(_tf.mkdtemp(prefix="cl-reg-")); f = d / "schemas.txt"
    f.write_text("".join(l + "\n" for l in lines), encoding="utf-8")
    return f
```

  `main()`은 `_skips`를 `  SKIP  <name>: <reason>` 줄로 출력하고 요약에 `, N skipped`를 붙인다(`run_selftests.py`가 읽는 형식 — 3a `generate-listener-tests`와 같다).

`skills/inspect-batch/selftest.py`(Task 6 Step 1):

```python
_FX = _REPO / "tests/springboot-dbjob"; _ST = _REPO / "tests/validate-fixtures/dbjob-static"
_FIXTURE_STARTUP = json.loads((_FX / ".bbtg-fixture/dbjob-startup.json").read_text(encoding="utf-8"))
def _ib(*args):
    return subprocess.run([sys.executable, str(_SKILL / "cli.py")] + list(args), capture_output=True, text=True, timeout=300)
def _copy_project(src):
    d = Path(tempfile.mkdtemp(prefix="ib-dbjob-")); shutil.copytree(src, d / "p", ignore=shutil.ignore_patterns("target", ".bbtg"))
    return d / "p"
def _dbjob(path, name, profiles=(), startup=None, extra=()):
    proj = _copy_project(path)
    if startup is not None:
        (proj / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
        (proj / ".bbtg/artifacts/test-env/dbjob-startup.json").write_text(json.dumps(startup), encoding="utf-8")
    args = ["--path", str(proj), "--dbjob", name, "--no-save"] + sum((["--spring-profile", p] for p in profiles), []) + list(extra)
    r = _ib(*args)
    if r.returncode != 0:
        raise AssertionError("inspect-batch rc=%d: %s" % (r.returncode, r.stderr[-400:]))
    return json.loads(r.stdout)
def _reasons(path, name, **kw):
    return _dbjob(path, name, **kw)["generation_reasons"]
_PG_FAKE = _REPO / "skills/common_lib/selftest_support/fake_dbjob"     # application.yml 의 datasource url 이 jdbc:postgresql
import contextlib
@contextlib.contextmanager
def _registered(cls):
    from common_lib.dbjob_adapters import registry
    registry.register(cls)
    try:
        yield
    finally:
        registry.unregister(cls.id)
```

  `_dbjob`은 가짜 어댑터가 필요할 때 같은 프로세스에서 돌아야 하므로, `_registered` 안에서는 `cli.py`를 서브프로세스가 아니라 `importlib`로 불러 `main([...])`을 호출하는 `_ib_inproc`를 쓴다(Task 7 Step 1이 추가).

`skills/generate-dbjob-tests/selftest.py`(Task 9 Step 1): `_compile()`(템플릿 + 1·2차 지원 클래스 + `selftest_support/FakeAdapter.java`를 패키지 `p`로 치환해 임시 디렉터리에 `javac`), `_env(*args) -> str`(stdout, exit 0 단언), `_env_err(*args) -> str`(stderr, exit ≠ 0 단언), `_plan(bm) -> list`(`--dry-run` 출력의 `step=` 줄), `_BM = _SKILL / "selftest_support/fake_batch_map"`. JDK17이 없으면 모든 Java check를 `skip(...)`로 표시한다.

`skills/run-dbjob-tests/selftest.py`(Task 14 Step 1): 3a `run-listener-tests/selftest.py`의 가짜 docker 설치 블록(`_BIN`, PATH 앞 삽입, 실행 권한 확인)을 복사하고, `_run_scenario(name) -> Result(rc, out, argv_log)`(환경변수 `FAKE_SCENARIO=<name>`으로 `cli.py`를 서브프로세스 실행), `_seq(counts) -> (park, count, now, deadline, sleep)`를 둔다.

## Review Focus

spec이 명시하지 않았지만 사용자가 실제로 만날 입력과 조건, 그리고 그것을 고정하는 테스트다.

1. **JobRunr `table-prefix`가 스키마 한정자(`ops.`)** — 사용자는 `ops.jobrunr_jobs`로 동작하길 기대한다. `meta`는 접두를 그대로 이어 붙이고, 식별자 규칙 `^[A-Za-z0-9_$.]+$`가 `.`을 허용한다 → Task 4 selftest `REQ-301d`(`ops.` 케이스 추가).
2. **db-scheduler 외부화 스케줄에 기본값이 있음(`@Value("${app.x:FIXED_DELAY|60s}")`)이고 파일에 키가 없음** — 기본값으로 해석돼 `generation: supported`여야 한다(미해석 아님) → Task 6 selftest `REQ-315b`(기본값 케이스 추가).
3. **`@Recurring(zoneId = "Asia/Seoul")` 대상·동거 cron** — 사용자는 가드가 그 zone 기준으로 계산되길 기대한다 → Task 9 selftest `REQ-337a`(`BBTG_NOW` + zone 케이스).
4. **recurring id에 `.`·`:`·대문자(`Settle.Daily:v2`)** — file_stem·클래스명이 깨지지 않아야 한다 → Task 0 selftest `REQ-314c`(`dbjob_file_stem("jobrunr", "Settle.Daily:v2") == "jobrunr-settle-daily-v2"`).
5. **같은 SUT에 JobRunr만 있고 db-scheduler 의존이 없음** — 오버라이드에 db-scheduler 인자가 붙어도 기동은 되지만, 준비 게이트가 없는 `scheduled_tasks`를 기다리면 안 된다. 게이트·인스턴스 준비는 **앱에 있는 라이브러리**의 `required_tables`만 본다 → Task 14 selftest `REQ-347a`(JobRunr 단독 batch-map 케이스).

## 파일 구조

| 경로 | 책임 | 변경 |
|---|---|---|
| `skills/common_lib/entry_point.py` | kind `db_job`, `dbjob_file_stem()`, `load_batch_map` 분기 | 수정 |
| `skills/common_lib/shared_sut.py` | 브로커 무관 공유 SUT 수명주기(spec §6.10) | 신설(Task 1) |
| `skills/run-listener-tests/cli.py` | `shared_sut` import로 전환(같은 이름 재노출) | 수정(Task 1) |
| `skills/common_lib/dbjob_adapters/{__init__,base,jobrunr_v9,dbscheduler_v16,registry,dump,lint}.py`, `ddl/dbscheduler_v16-{mysql,postgresql}.sql` | 어댑터 계약·구현·레지스트리·정규 덤프·격리 lint | 신설 |
| `skills/common_lib/selftest_support/fake_dbjob/{fake_v1,fake_v2}.py`, `src/main/java/com/example/fake/FakeJobs.java` | 가짜 어댑터 | 신설 |
| `skills/common_lib/startup_probe.py` | `INFRA_DDL_MARKERS`에 `dbscheduler` | 수정 |
| `skills/inspect-batch/{detect_dbjob,dbjob_judge}.py`, `cli.py`, `render.py` | 탐지·판정·CLI | 신설·수정 |
| `skills/prepare-test-env/cli.py` | dbjob 섹션·서비스 2개·DDL | 수정 |
| `skills/plan-tests/cli.py`, `skills/dependency-map/cli.py`, `skills/derive-test-data/cli.py`, `skills/scan-test-assets/cli.py` | kind 분기 | 수정 |
| `skills/check-test-code/cli.py` | `--profile dbjob` DB1~DB7 | 수정 |
| `skills/generate-scheduled-tests/templates/{InvokeLauncher,TestSchema}.java`, `override/io/bbtg/override/BbtgOverrideConfig.java` | `Spec` 매개변수화·`parseInvoke` 접두·`block-only`·인프라 DDL 표지 | 수정(Task 8) |
| `skills/generate-dbjob-tests/SKILL.md`, `templates/{DbJobEnv,DbJobAdapter,JobRunr9Adapter,DbScheduler16Adapter,JavaSerial}.java`, `templates/override/io/bbtg/override/DbJobInvokeRunner.java`, `selftest.py`, `selftest_support/` | 지시서·템플릿·selftest | 신설 |
| `skills/run-dbjob-tests/{cli,selftest}.py`, `SKILL.md`, `selftest_support/fake_docker.py` | 실행기 | 신설 |
| `tests/springboot-dbjob/` | fixture | 신설 |
| `tests/validate-fixtures/dbjob-static/`, `dbjob-valid/`, `dbjob-invalid/` | 정적 전용 소스·DB fixture | 신설 |
| `tests/run_tests.py` | fixture 등록 + 10케이스 | 수정 |
| `tests/e2e/dbjob/{run_e2e.py,README.md}` | E2E D1~D17 + `--self-check` | 신설 |
| `commands/create.md`, `commands/run.md`, `skills/generate-tests/SKILL.md` | 라우팅·헬퍼 안내 | 수정 |
| `examples/dbjob/` | 고정 산출물 | 신설(Task 17) |
| `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml`, `docs/dbjob-adapters.md` | 문서·1.5.0·주석·어댑터 개발 문서 | 수정·신설 |

**구현자 모델 권장**: Task 1·4·7·9·14는 opus(교차 모듈 계약·경쟁 조건·정확성 민감). 나머지는 sonnet.

---

### Task 0: `entry_point.py` — kind `db_job`

**REQ-IDs:** REQ-314c, REQ-403a

**Files:**
- Modify: `skills/common_lib/entry_point.py`
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  - `dbjob_file_stem(lib: str, name: str) -> str` = `kebab("%s-%s" % (lib, name))`. Task 6이 쓴다.
  - `load_batch_map(path)`: `kind == "db_job"`이면 `start_method {class, method}`에서 `StartMethod(cls, method, "dbjob")` 1개.
  - `EntryPoint.kind` 주석에 `db_job`, `StartMethod.role` 주석에 `dbjob`.

- [ ] **Step 1: 헬퍼 + 골든 채취(REQ-403a, C16)** — "공통 selftest 헬퍼"의 `common_lib` 블록을 추가한다. 변경 전에 `python3 tests/run_tests.py`를 돌려 생긴 1·2·3a batch-map 중 kind별 1개(`batch_job`, `runner`, `scheduled_method`, `quartz_job`, `message_listener` — 5개)를 `skills/common_lib/selftest_support/entry_point_inputs/<kind>.json`으로 **복사해 커밋**하고, 그 입력에 대한 `[[s.class_fqn, s.method_name, s.role] …]`를 `selftest_support/entry_point_golden.json`(키 = 입력 파일명)에 저장한다. 이후 selftest는 커밋된 입력만 읽으므로 하네스 실행 여부와 무관하다.
- [ ] **Step 2: 실패하는 selftest** — `skills/common_lib/selftest.py` entry_point 블록 끝에 추가:

```python
from common_lib.entry_point import load_batch_map, dbjob_file_stem
with _tf.TemporaryDirectory() as _d:
    _p = Path(_d) / "d.json"
    _p.write_text(_json.dumps({"kind": "db_job", "name": "dbscheduler:notify-user",
                               "source_file": "src/main/java/com/example/dbjob/tasks/NotifyTaskConfig.java",
                               "file_stem": "dbscheduler-notify-user", "pascal_name": "DbschedulerNotifyUser",
                               "start_method": {"class": "com.example.dbjob.service.NotifyService", "method": "notify"}}), encoding="utf-8")
    _ep = load_batch_map(_p)
    check("REQ-314c: db_job → StartMethod(role=dbjob) 1개",
          [(s.class_fqn, s.method_name, s.role) for s in _ep.start_methods] == [("com.example.dbjob.service.NotifyService", "notify", "dbjob")], True)
    check("REQ-314c: 저장된 file_stem 사용", _ep.file_stem() == "dbscheduler-notify-user", True)
check("REQ-314c: dbjob_file_stem kebab", dbjob_file_stem("jobrunr", "Settle.Daily:v2") == "jobrunr-settle-daily-v2", True)
_golden = _json.loads((_HERE / "selftest_support" / "entry_point_golden.json").read_text(encoding="utf-8"))
for _name, _want in sorted(_golden.items()):
    _got = [[s.class_fqn, s.method_name, s.role] for s in load_batch_map(_HERE / "selftest_support" / "entry_point_inputs" / _name).start_methods]
    check("REQ-403a: 기존 kind 불변 %s" % _name, _got, _want)
check("REQ-403a: 골든 입력 5종", sorted(_golden), ["batch_job.json", "message_listener.json", "quartz_job.json", "runner.json", "scheduled_method.json"])
```
- [ ] **Step 3: 실패 확인** — `python3 skills/common_lib/selftest.py` → `ImportError: dbjob_file_stem`.
- [ ] **Step 4: 구현** — `entry_point.py`:

```python
def dbjob_file_stem(lib: str, name: str) -> str:
    """JobRunr recurring / db-scheduler task 진입점 file_stem: <lib>-<id> 의 kebab."""
    return kebab("%s-%s" % (lib, name))
```

`load_batch_map`의 `elif kind == "quartz_job":` 앞에:

```python
    elif kind == "db_job":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "dbjob"))
```

- [ ] **Step 5: 통과 확인** — `python3 skills/common_lib/selftest.py` 전부 PASS, 결과 수 = 기준 137 + 이 task의 신규 check(L4).
- [ ] **Step 6: 커밋** — `feat(common_lib): db_job entry kind`

---

### Task 1: `shared_sut.py` 추출 (별도 선행 커밋, 3a 불변) — opus

**REQ-IDs:** REQ-352a, REQ-352b, REQ-352c, REQ-352e, REQ-353, REQ-354d(`db_exec_command` 정본 단위)

**Files:**
- Create: `skills/common_lib/shared_sut.py`
- Modify: `skills/run-listener-tests/cli.py`(정의를 지우고 `from common_lib.shared_sut import …`로 같은 이름 재노출)
- Test: `skills/run-listener-tests/selftest.py`(동일성 검사 추가), `skills/common_lib/selftest.py`(`shared_sut` 단위)

**Interfaces:**
- Produces(이름·시그니처는 spec §6.10 표가 정본):
  - 상수 `EXIT_INTERRUPTED = 130`, `LOG_TAIL = 80`, `READY_GATE_MSG = "준비 게이트 시한 초과"`
  - `option_key(arg) -> str|None`, `merge_sut_args(base_args: list, maps: list, props) -> (list, list)`(`maps`의 `shared_overrides[]` 합집합)
  - `rewrite_db`, `parse_db_url`, `compose_config`, `service_env`, `literal`, `published_ports`, `host_port`, `port_open`(현재 시그니처 그대로)
  - `load_json_artifact(project_dir: Path, rel: str) -> dict|None`(`{"_invalid": True}` 규칙 유지)
  - `class SharedState` 필드(C19): `base, cwd, run_id, registry, resources, mysql_cmd, dialect, schema_base, services, owned, keep_infra, shared, infra_ready, interrupted, timed_out, aborted, label_leaks, leaks, active` — 기본값은 3a `State.__init__`과 같다(`None`/`""`/`set()`/`[]`/`False`)
  - `fail(msg, code=3)`, `interrupt_once(signum, frame)`, `run_cmd(cmd, cwd=None, timeout=300, input_text=None)`, `container_state(name)`, `logs_tail(name, n=LOG_TAIL)`, `diagnostic_lines(text, limit=200)`, `run_tests_interruptible(cmd, cwd, timeout, st)`, `step(label, fn, *a, **kw)`
  - `up_base_services(st, present: list, label: str)`, `create_run_schema(st, schema: str, db_user: str, ddl_files: list)`, `start_shared(st, cmd: list)`, `report_shared_exit(st)`, `stop_shared(st, drop_schema: bool)`
  - `merge_coverage(st, out_dir, server_dir, cli_jar, base_package, include_previous) -> int`(EXIT_OK/EXIT_TESTS)
  - `schema_sys_props(...)`, `ddl_files_for(maps, project_dir, cdir)`
  - `leak_scan_base(st, shared_suffixes: tuple, show_databases=None) -> list[str]` — `show_databases`는 테스트 주입용 `callable() -> list[str]`, `None`이면 `st.mysql_cmd`로 `SHOW DATABASES` 실행
  - `registered_schemas(registry_path) -> set[str]`(2차 `read_registry` 재노출, 중단 경로 DROP 대상)
  - `teardown(st, hooks: dict)` — 키 `before_stop`, `interrupt_cleanup`, `normal_cleanup`, `extra_leaks`, `ok_message`(모두 선택, `callable(st)`)
  - `run_entry(main_fn, st, hooks) -> NoReturn` — 3a `main`의 try/except/finally·종료 코드 매핑(우선순위 130 > 3·1 > 4, 사망 0→1)
  - `db_exec_command(base: list, dialect: str, admin_user: str, admin_password: str, db: str) -> list` — mysql은 2차 `mysql_command(base, admin_user, admin_password, dialect) + [db, "-N", "-B", "-e"]`(#4), postgresql은 `base + ["exec", "-T", "db", "psql", "-U", admin_user, "-d", db, "-tA", "-c"]`(SQL은 호출자가 마지막 인자 하나로 붙인다 — 정본, C6)
  - 3a에는 `_fail = fail`, `_run = run_cmd`, `_step = step`, `_interrupt_once = interrupt_once`, `State(SharedState)` 별칭을 둔다.

- [ ] **Step 1: 기준 기록** — `python3 tests/run_tests.py && python3 tests/run_selftests.py --skill run-listener-tests` 결과(102/102 +1 skip)를 커밋 메시지 본문용으로 적어 둔다.
- [ ] **Step 2: 실패하는 selftest**

  `skills/run-listener-tests/selftest.py` 끝에:

```python
from common_lib import shared_sut as _ss
_MOVED = ["option_key", "rewrite_db", "parse_db_url", "compose_config", "service_env", "literal", "published_ports",
          "host_port", "port_open", "container_state", "logs_tail", "diagnostic_lines", "run_tests_interruptible",
          "report_shared_exit", "stop_shared", "schema_sys_props", "ddl_files_for"]
for _n in _MOVED:
    check("REQ-352a: rlt.%s is shared_sut.%s" % (_n, _n), getattr(rlt, _n) is getattr(_ss, _n), True)
for _alias, _n in (("_fail", "fail"), ("_run", "run_cmd"), ("_step", "step"), ("_interrupt_once", "interrupt_once")):
    check("REQ-352a: rlt.%s is shared_sut.%s" % (_alias, _n), getattr(rlt, _alias) is getattr(_ss, _n), True)
check("REQ-352a: State ⊂ SharedState", issubclass(rlt.State, _ss.SharedState), True)
```

  `skills/common_lib/selftest.py`에(REQ-353):

```python
from common_lib import shared_sut as _ss
def _leak(names, registry_lines, suffixes):
    st = _ss.SharedState(); st.run_id = "ab12"; st.schema_base = "orderdb"; st.dialect = "mysql"; st.label_leaks = []
    st.registry = _tmp_registry(registry_lines)
    return _ss.leak_scan_base(st, suffixes, show_databases=lambda: names)
check("REQ-353a: dbj 발견", "schema:orderdb_Tab12dbj" in _leak(["orderdb_Tab12dbj"], [], ("dbj",)), True)
check("REQ-353b: shr 발견(3a 불변)", "schema:orderdb_Tab12shr" in _leak(["orderdb_Tab12shr"], [], ("shr",)), True)
check("REQ-353c: 다른 run-id·접두 겹침 무시",
      _leak(["orderdb_Tzz99dbj", "orderdb_Tab12dbjx", "orderdb_Tzz99shr"], [], ("dbj", "shr")), [])
check("REQ-353d: 레지스트리 잔존 DROP 대상", _ss.registered_schemas(_tmp_registry(["+orderdb_Tab12dbj"])), {"orderdb_Tab12dbj"})
check("REQ-354d: db_exec_command postgresql 정본(C6)", _ss.db_exec_command(["docker", "compose", "-p", "p"], "postgresql", "postgres", "x", "dbjobdb"),
      ["docker", "compose", "-p", "p", "exec", "-T", "db", "psql", "-U", "postgres", "-d", "dbjobdb", "-tA", "-c"])
```

  (`leak_scan_base`는 테스트용으로 `show_databases` 콜러블을 주입받을 수 있다. 기본값은 `st.mysql_cmd`로 `SHOW DATABASES`를 실행한다. `registered_schemas`는 2차 `read_registry` 재노출.)
- [ ] **Step 3: 실패 확인** — `python3 skills/run-listener-tests/selftest.py` → `ModuleNotFoundError: common_lib.shared_sut`.
- [ ] **Step 4: 구현** — 3a `cli.py`의 해당 정의를 `shared_sut.py`로 **잘라 옮기고**(동작 변경 금지), `cli.py`에서는:

```python
from common_lib.shared_sut import (  # noqa: E402  — 3a selftest 가 rlt.<이름> 으로 접근하는 지점 유지
    EXIT_INTERRUPTED, LOG_TAIL, READY_GATE_MSG, option_key, merge_sut_args, rewrite_db, parse_db_url, compose_config,
    service_env, literal, published_ports, host_port, port_open, SharedState, container_state, logs_tail,
    diagnostic_lines, run_tests_interruptible, report_shared_exit, stop_shared, schema_sys_props, ddl_files_for,
    up_base_services, create_run_schema, start_shared, merge_coverage, leak_scan_base, run_entry)
from common_lib.shared_sut import fail as _fail, run_cmd as _run, step as _step, interrupt_once as _interrupt_once  # noqa: E402

class State(SharedState):
    def __init__(self):
        super().__init__()
        self.precreated, self.mgmt, self.shared_maps = [], None, []

def shared_sut_args(maps: list, props) -> tuple:
    return merge_sut_args(DISABLE_ARGS, shared_maps_of(maps), props)

def leak_scan(st):
    leaks = leak_scan_base(st, ("shr",))
    broker = set(read_resources(st.resources)) if st.resources is not None else set()
    try:
        broker |= set(list_broker_names(st))
    except RuntimeError as exc:
        leaks.append("check-error:%s" % exc)
    return leaks + sorted(broker)
```

  `teardown(st)`은 `shared_sut.teardown(st, {"before_stop": lag_warnings, "interrupt_cleanup": cleanup_registered_brokers, "normal_cleanup": delete_precreated, "extra_leaks": …, "ok_message": …})` 호출로 바꾸고, `main`은 `run_entry(run_main_dispatch, State(), hooks)`로 바꾼다. 3a의 `leak_scan`이 정확 일치로 `…shr`를 더하던 줄은 `leak_scan_base`의 접미사 매개변수로 대체된다.
- [ ] **Step 5: 회귀 확인** — `python3 tests/run_tests.py`(60/60) → `python3 tests/run_selftests.py`(19/19, run-listener-tests 기준 102 + 신규 동일성 check, common_lib 기준 137 + 신규). 이어서 Docker로 3a E2E 부분집합: `python3 tests/e2e/listener/run_e2e.py --case E2E-L1 --case E2E-L3 --case E2E-L12 --case E2E-L13 --case E2E-L19`(REQ-352d의 사전 확인 — 최종 판정은 Task 18). 실패하면 추출이 동작을 바꾼 것이다 — 이동 diff를 대조해 고친다.
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #2 레지스트리 스키마 DROP 소유: `shared_sut.teardown(st, hooks)`의 **중단 경로**가 훅 실행 뒤 직접 `drop_registered_schemas(st.mysql_cmd, st.registry, st.cwd)`를 부른다(방언이 mysql/mariadb일 때). 3a의 `cleanup_registered(st)`는 두 함수로 나눈다 — 브로커 정리만 하는 `cleanup_registered_brokers(st)`(3a `cli.py`에 남음, 훅 `interrupt_cleanup`)와 공통 DROP(`shared_sut.teardown`). 3a 동작은 그대로다(브로커 정리 → DROP 순서 유지).
- #3 `run_entry(main_fn, st, hooks)` 규약: `main_fn(st) -> int`. 인자 파싱·`run_id` 검증·`--build-override`/`--probe-startup` 분기는 **호출자**(`cli.main`)가 하고, 그 결과를 클로저로 `main_fn`에 넘긴다. `run_entry`가 SIGINT/SIGTERM 핸들러(`interrupt_once`) 설치, try/except/finally, `teardown(st, hooks)`, 종료를 맡는다. 종료 코드 매핑은 순수 함수 `shared_sut.exit_code(rc: int, interrupted: bool, died: bool, leaks: bool) -> int`(130 > 3·1 > 4, 사망은 0→1)로 두고 `run_entry`가 이것만 쓴다. 단위 check 8건:

```python
for args, want in [((0, False, False, False), 0), ((0, True, False, True), 130), ((1, False, False, True), 1), ((0, False, True, False), 1),
                   ((3, False, True, False), 3), ((0, False, False, True), 4), ((3, False, False, True), 3), ((1, True, True, True), 130)]:
    check("REQ-344d: exit_code%r" % (args,), _ss.exit_code(*args), want)
```

- #4 mysql 실행: `db_exec_command(base, "mysql", user, pw, db)` = `mysql_command(base, user, pw, "mysql") + [db, "-N", "-B", "-e"]`. 두 방언 모두 "SQL은 마지막 인자 하나". 단위 check: `check("REQ-354d: db_exec_command mysql", _ss.db_exec_command(["docker","compose","-p","p"], "mysql", "root", "pw", "dbjobdb")[-4:], ["dbjobdb", "-N", "-B", "-e"])`.
- #27 Step 7은 Task 3에 위임한다(이 task의 완료 조건이 아니다).

- [ ] **Step 6: 커밋(단독)** — `refactor(common_lib): extract broker-agnostic shared SUT lifecycle to shared_sut.py` — 본문에 Step 1·5의 수치를 적는다. **이 커밋은 `skills/run-dbjob-tests/`를 포함하지 않는다**(REQ-352e).
- [ ] **Step 7: (Task 3에 위임 — 이 task에서는 실행하지 않는다, #27) 커밋 순서 검사 스크립트(REQ-352e)** — `tests/e2e/dbjob/run_e2e.py`의 `--regression`이 쓰는 함수 `check_extract_first()`를 Task 3에서 작성한다. 내용: `git log --diff-filter=A --format=%H --reverse -- skills/common_lib/shared_sut.py`의 첫 커밋이 `git log --diff-filter=A --format=%H --reverse -- skills/run-dbjob-tests/cli.py`의 첫 커밋의 조상(`git merge-base --is-ancestor`)인지 본다.

---

### Task 2: fixture `tests/springboot-dbjob` + 정적 전용 소스 + DB fixture + 하네스 10케이스(red)

**REQ-IDs:** REQ-311a, REQ-312a, REQ-314a, REQ-314b, REQ-369d (하네스 #1~#10 red 작성 — 판정은 Task 6·7·11·12·13)

**Files:**
- Create: `tests/springboot-dbjob/`(아래 트리), `tests/springboot-dbjob/.bbtg-fixture/dbjob-startup.json`
- Create: `tests/validate-fixtures/dbjob-static/`(아래 목록)
- Create: `tests/validate-fixtures/dbjob-valid/{JobrunrSettleDailyDbJobBlackBoxTest,DbschedulerNotifyUserDbJobBlackBoxTest,DbschedulerSendMailDbJobBlackBoxTest}.java`, `tests/validate-fixtures/dbjob-invalid/BadDbJobBlackBoxTest.java`
- Modify: `tests/run_tests.py`

**Interfaces:**
- Produces: 패키지 `com.example.dbjob`, artifact `dbjob-app-1.0.0-SNAPSHOT.jar`, DB `dbjobdb`, 앱 사용자 `dbjob_user`/`dbjob_pass`, root `root_pass`. 진입점 이름 9개(spec §10.1). 테이블 9종(spec §10.1 표).

fixture 트리:

```
tests/springboot-dbjob/
  pom.xml          # parent spring-boot-starter-parent 3.5.16; spring-boot-starter-web, -jdbc, mybatis-spring-boot-starter 3.0.4,
                   # mysql-connector-j, org.jobrunr:jobrunr-spring-boot-3-starter 9.0.1 (<jobrunr.version> 프로퍼티),
                   # com.github.kagkarlsson:db-scheduler-spring-boot-starter 16.12.0 (<db-scheduler.version> 프로퍼티),
                   # test scope: junit-jupiter (BOM)
  db/init-schema.sql
  db/04-dbscheduler-mysql.sql          # research-3b dbs-ddl/mysql_tables.sql 의 'test.' 접두를 뺀 원문
  src/main/resources/application.yml
  src/main/resources/mapper/{Settlement,Report,Chain,Heartbeat,Expiring,PartnerSync,Notification,MailLog,CacheStats}Mapper.xml
  src/main/java/com/example/dbjob/DbJobApplication.java          # @SpringBootApplication @MapperScan("com.example.dbjob.mapper")
  src/main/java/com/example/dbjob/jobs/{SettlementJobs,ReportJobs,ChainJobs,HeartbeatJobs}.java   # JobRunr @Recurring
  src/main/java/com/example/dbjob/tasks/{PurgeTaskConfig,PartnerSyncTaskConfig,NotifyTaskConfig,SendMailTaskConfig,RebuildCacheTaskConfig,JsonSerializerConfig}.java
  src/main/java/com/example/dbjob/service/{SettlementService,ReportService,ChainService,NotifyService,MailService,PartnerClient}.java
  src/main/java/com/example/dbjob/mail/MailRequest.java          # record MailRequest(String mailId, String to, String template) implements Serializable
  src/main/java/com/example/dbjob/mapper/*.java
```

`db/init-schema.sql`:

```sql
CREATE TABLE SETTLE_REQ (id VARCHAR(64) PRIMARY KEY, amount DECIMAL(12,2) NOT NULL, status VARCHAR(16) NOT NULL);
CREATE TABLE SETTLEMENT (id VARCHAR(64) PRIMARY KEY, req_id VARCHAR(64) NOT NULL, status VARCHAR(16) NOT NULL);
CREATE TABLE REPORT_LOG (id VARCHAR(64) PRIMARY KEY, week VARCHAR(16) NOT NULL, partner_ref VARCHAR(64));
CREATE TABLE CHAIN_LOG (id VARCHAR(64) PRIMARY KEY, step VARCHAR(16) NOT NULL);
CREATE TABLE HEARTBEAT (id VARCHAR(64) PRIMARY KEY, at TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3));
CREATE TABLE EXPIRING_ITEM (id VARCHAR(64) PRIMARY KEY, expires_at DATETIME(3) NOT NULL);
CREATE TABLE PARTNER_SYNC (id VARCHAR(64) PRIMARY KEY, synced_at TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3), partner_ref VARCHAR(64));
CREATE TABLE NOTIFICATION (user_id VARCHAR(64) PRIMARY KEY, created_at TIMESTAMP(3) DEFAULT CURRENT_TIMESTAMP(3));
CREATE TABLE MAIL_LOG (mail_id VARCHAR(64) PRIMARY KEY, status VARCHAR(16) NOT NULL);
CREATE TABLE CACHE_STATS (id TINYINT PRIMARY KEY, rebuilds BIGINT NOT NULL);
INSERT INTO CACHE_STATS VALUES (1, 0);
```

`application.yml`(인라인 맵 금지):

```yaml
spring:
  datasource:
    url: jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC
    username: dbjob_user
    password: dbjob_pass
mybatis:
  mapper-locations: classpath:mapper/*.xml
jobrunr:
  background-job-server:
    enabled: true
app:
  jobs:
    settle-cron: "0 2 * * *"
  dbs:
    sync-schedule: "FIXED_DELAY|3600s"
  partner:
    base-url: http://localhost:9091
```

핵심 코드:

```java
// SettlementJobs — 외부화 cron
@Recurring(id = "settle-daily", cron = "${app.jobs.settle-cron}")
@Job(name = "settle-daily")
public void settleDaily() { settlementService.settlePending(); }   // SETTLE_REQ status='PENDING' → SETTLEMENT insert, status='DONE'
// ReportJobs — 하드코딩 cron + 재시도 + 외부 호출
@Recurring(id = "weekly-report", cron = "0 3 * * MON")
@Job(name = "weekly-report", retries = 2)
public void weeklyReport() { reportService.publish(); }             // PartnerClient.post("/t/{tid}/report") — tid 는 REPORT_LOG 대기 행 id 의 '-' 앞
// ChainJobs — interval + 후속 enqueue
@Recurring(id = "chain-kickoff", interval = "PT6H")
public void kickoff() { String id = chainService.start(); BackgroundJob.enqueue(() -> chainService.follow(id)); }
// HeartbeatJobs — 하드코딩 짧은 interval
@Recurring(id = "heartbeat", interval = "PT30S")
public void ping() { heartbeatMapper.insert(UUID.randomUUID().toString()); }
// PurgeTaskConfig
@Bean RecurringTask<Void> purgeExpired(ExpiringMapper m) {
    return Tasks.recurring("purge-expired", Schedules.daily(LocalTime.of(4, 0))).execute((inst, ctx) -> m.deleteExpired()); }
// PartnerSyncTaskConfig
@Bean RecurringTask<Void> partnerSync(@Value("${app.dbs.sync-schedule}") String schedule, PartnerClient p, PartnerSyncMapper m) {
    return Tasks.recurring("partner-sync", Schedules.parseSchedule(schedule)).execute((inst, ctx) -> p.sync(m)); }
// NotifyTaskConfig
@Bean OneTimeTask<String> notifyUser(NotifyService s) {
    return Tasks.oneTime("notify-user", String.class).execute((inst, ctx) -> s.notify(inst.getData())); }   // "FAIL-" 접두면 IllegalStateException
// SendMailTaskConfig
@Bean OneTimeTask<MailRequest> sendMail(MailService s) {
    return Tasks.oneTime("send-mail", MailRequest.class).execute((inst, ctx) -> s.send(inst.getData())); }  // PartnerClient → MAIL_LOG SENT
// RebuildCacheTaskConfig
@Bean OneTimeTask<Void> rebuildCache(CacheStatsMapper m) {
    return Tasks.oneTime("rebuild-cache").execute((inst, ctx) -> m.increment()); }                       // UPDATE CACHE_STATS SET rebuilds = rebuilds + 1 WHERE id = 1
// JsonSerializerConfig
@Configuration @Profile("json")
class JsonSerializerConfig { @Bean DbSchedulerCustomizer customizer() {
    return new DbSchedulerCustomizer() { public Optional<Serializer> serializer() { return Optional.of(new JacksonSerializer()); } }; } }
```

`.bbtg-fixture/dbjob-startup.json`(하네스 #2·#5용 고정 사본):

```json
{"startup_seconds": 6.0, "recommended_allowance_seconds": 18, "grant_ok": true, "tables_ok": true,
 "injection_ok": true, "injection_json_ok": true, "injection_loader_ok": true, "injection_override_ok": true, "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib",
 "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher",
 "libs": {"jobrunr": {"version": "9.0.1", "adapter": "jobrunr_v9", "time_type": "datetime", "far_future": "TIMESTAMP '2099-01-01 00:00:00'", "column_flags": {}, "nudge_ok": true, "fire_seconds": 6.5},
          "dbscheduler": {"version": "16.12.0", "adapter": "dbscheduler_v16", "time_type": "datetime", "far_future": "TIMESTAMP '2099-01-01 00:00:00'", "column_flags": {"priority_not_null": false}, "nudge_ok": true, "fire_seconds": 1.4}}}
```

`tests/validate-fixtures/dbjob-static/`(컴파일하지 않음, 파일당 1개, 각 하위 디렉터리에 자기 `pom.xml`·`application.yml`):
- `persistent/`: `Tasks.recurringWithPersistentSchedule("ps", PlainScheduleAndData.class)` (REQ-313a)
- `mongo/`: `@Bean StorageProvider storageProvider(MongoClient c)` + `@Recurring(id="m1", cron="0 1 * * *")` (REQ-313b)
- `disabled/`: `@Recurring(id="off", cron="-")` (REQ-313c)
- `boot4/`: pom이 `jobrunr-spring-boot-4-starter` 9.0.1 + Boot 4.0.0 parent (REQ-307f)
- `jr10/`, `jr91/`, `jr900/`: pom의 `<jobrunr.version>`만 10.0.0 / 9.1.0 / 9.0.0인 같은 소스 (REQ-307b·c, REQ-306d)
- `gradle-catalog/`: `build.gradle` + `gradle/libs.versions.toml`(`db-scheduler = "16.12.0"`) (REQ-306b·c)
- `fixed-target/`: `Tasks.recurring("fast", Schedules.fixedDelay(Duration.ofSeconds(10)))` (REQ-322a)
- `cron-fast/`: `Tasks.recurring("cronfast", Schedules.cron("0 */5 * * * *"))`, `@Recurring(id="jrfast", cron="*/10 * * * *")`, `@Recurring(id="jrint", interval="PT5M")` (REQ-322b~d)
- `conflict/`: 대상 one-time `notify2`가 `NOTIFY2`에 쓰고, 비대상 `Tasks.recurring("sweeper", Schedules.fixedDelay(Duration.ofSeconds(30)))`도 `NOTIFY2`를 지움 (REQ-321c)
- `missing/`: `@Recurring(id="mc", cron="${missing.cron}")`, `@Value("${app.x:FIXED_DELAY|60s}")` 기본값 recurring `dflt` (REQ-315a·b, Review Focus 2)
- `instance-id/`: `Tasks.oneTime("byid").execute((inst, ctx) -> m.insert(inst.getId()))` (REQ-317b), `selectonly/`: 데이터가 SELECT에만 (REQ-317d)
- `subclass/`: `class Nightly extends RecurringTask<Void>`(`executeRecurringly`), `class Once extends OneTimeTask<String>`(`executeOnce`) (REQ-312c), `complex-lambda/`: 람다 본문 2문장 (REQ-312d)
- `dynamic/`: `jobScheduler.scheduleRecurrently("dyn-a", Cron.daily(), () -> svc.run())` (REQ-311c)
- `prefix/`: `jobrunr.database.table-prefix: ops.` (Review Focus 1), `datasource-sep/`: `jobrunr.database.datasource: other` (REQ-315c)
- `jobrunr-only/`: JobRunr만 있는 앱(Review Focus 5)
- `persistent-coexist/`(C12): 대상 one-time `notify3`(상관 `payload_field`, `NOTIFY3` INSERT) + 동거 `Tasks.recurringWithPersistentSchedule("ps-sweep", …)`가 `NOTIFY3`를 지움 → REQ-318l·321d
- `zone-seoul/`(C12): 대상 `@Recurring(id="z1", cron="${app.z1}")` + 동거 `@Recurring(id="z-hard", cron="0 3 * * *", zoneId="Asia/Seoul")` → REQ-337a zone 케이스(Review Focus 3). Task 9는 이 소스로 만든 batch-map 사본을 `selftest_support/fake_batch_map/zone-seoul.json`에 커밋한다

DB fixture:
- `dbjob-valid/`: spec §8 발췌 3종을 컴파일 가능한 클래스로(REQ-369d). 컴파일 확인은 템플릿이 생긴 뒤 Task 9 Step 5와 Task 11 Step 5가 한다(C13).
- fixture에 `src/test/resources/junit-platform.properties`(Global Constraints G1 값)를 둔다. `DbschedulerSendMailDbJobBlackBoxTest`는 spec §8의 `Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-ok.json")).replace("${TID}", tid)`를 그대로 쓴다.
- `dbjob-invalid/BadDbJobBlackBoxTest.java`: DB1(`import com.example.dbjob.mail.MailRequest;`), DB2(완료 결과 단언 없음), DB3(장벽 없는 `assertEquals(0, …)`), DB4(트리거 뒤 setup), DB5(`table:NOTIFICATION` 락 없음), DB6(`"SELECT … FROM scheduled_tasks"` 리터럴), DB7(`Duration.ofSeconds(TIMEOUT)` 상수) 위반을 각 1개 이상.

하네스(`tests/run_tests.py`, L1): 기존 `FIXTURES["springboot-listener"]`와 같은 형식의 메타데이터 블록을 **먼저** 추가하고, 그다음 `pre_cases`·`extra_cases`를 붙인다.

```python
_D = "jobrunr:"; _S = "dbscheduler:"
def _d_stage_startup(project_dir):
    """#2·#5 입력: 커밋된 dbjob-startup.json 을 test-env 산출물 위치로 복사한다."""
    target = Path(project_dir) / ".bbtg/artifacts/test-env"
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy(Path(project_dir) / ".bbtg-fixture/dbjob-startup.json", target / "dbjob-startup.json")

def _d_dbjob_cmd(name):
    def cmd(skills_dir, project_dir, fixture):
        _d_stage_startup(project_dir)
        return _ib(skills_dir, "--path", str(project_dir), "--dbjob", name)
    return cmd

_D_VALID = [("JobrunrSettleDailyDbJobBlackBoxTest.java", "jobrunr-settle-daily"), ("DbschedulerNotifyUserDbJobBlackBoxTest.java", "dbscheduler-notify-user"),
            ("DbschedulerSendMailDbJobBlackBoxTest.java", "dbscheduler-send-mail")]
def _d_ctc_valid_cmd(skills_dir, project_dir, fixture):
    """#9(#6): dbjob-valid 각 파일을 자기 batch-map 과 짝지어 3회 호출 — 셸 && 로 묶어 한 케이스로 집계한다."""
    parts = []
    for java, stem in _D_VALID:
        argv = _SP(skills_dir, "check-test-code") + ["--profile", "dbjob", "--batch-map", str(project_dir / (".bbtg/artifacts/batch-map/%s.json" % stem)),
               "--java-file", str(TESTS / "validate-fixtures/dbjob-valid" / java), "--internal-package", "com.example.dbjob"]
        parts.append(" ".join(shlex.quote(a) for a in argv))
    return ["bash", "-c", " && ".join(parts)]

DBJOB_PRE_CASES = [
    {"id": "inspect-batch(dbjob-list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_d_list},
    {"id": "inspect-batch(settle-daily)", "cmd": _d_dbjob_cmd(_D + "settle-daily"), "check": _chk_d_settle},
    {"id": "inspect-batch(purge-expired)", "cmd": _d_dbjob_cmd(_S + "purge-expired"), "check": _chk_d_purge},
    {"id": "inspect-batch(notify-user)", "cmd": _d_dbjob_cmd(_S + "notify-user"), "check": _chk_d_notify},
    {"id": "inspect-batch(send-mail)", "cmd": _d_dbjob_cmd(_S + "send-mail"), "check": _chk_d_sendmail},
    {"id": "dependency-map(dbjob)", "cmd": lambda s, p, f: _SP(s, "dependency-map") + ["--entry-kind", "dbjob", "--batch-map", str(p / f["batch_map"]), "--src-root", str(p / "src/main/java")], "check": _chk_d_depmap},
    {"id": "prepare-test-env(dbjob)", "cmd": lambda s, p, f: _SP(s, "prepare-test-env") + ["--path", str(p)], "check": _chk_d_env},
    {"id": "plan-tests(dbjob)", "cmd": lambda s, p, f: _SP(s, "plan-tests") + ["--entry-kind", "dbjob", "--batch-map", str(p / f["batch_map"]), "--output", str(p / ".bbtg/artifacts/test-plan")], "check": _chk_d_plan},
    {"id": "check-test-code(dbjob-valid)", "cmd": _d_ctc_valid_cmd, "check": _chk_d_ctc_valid},
    {"id": "check-test-code(dbjob-invalid)", "cmd": lambda s, p, f: _SP(s, "check-test-code") + ["--profile", "dbjob", "--batch-map", str(p / f["batch_map"]), "--java-file", str(TESTS / "validate-fixtures/dbjob-invalid/BadDbJobBlackBoxTest.java"), "--internal-package", "com.example.dbjob"], "check": _chk_d_ctc_invalid, "expect_exit_nonzero": True},
]
FIXTURES["springboot-dbjob"] = {
    "build_system": "maven", "framework": "spring-boot", "orm": "mybatis", "src_root": "src/main/java",
    "base_package": "com.example.dbjob",
    "skills": [],                       # 기존 스킬 루프를 돌리지 않는다 — 빠지면 SKILL_TESTS 전체가 이 fixture 에 돌아 70/70 이 깨진다(#5)
    "controller": "src/main/java/com/example/dbjob/tasks/NotifyTaskConfig.java", "controller_method": "notifyUser",
    "service": "src/main/java/com/example/dbjob/service/NotifyService.java", "service_method": "notify",
    "batch_map": ".bbtg/artifacts/batch-map/dbscheduler-notify-user.json", "entry_kind": "dbjob",
    "expected_java_version": "17", "expected_boot_version": "3.5.16", "expected_rdbms": "mysql",
    "expected_artifact_file": "dbjob-app-1.0.0-SNAPSHOT.jar",
    "pre_cases": DBJOB_PRE_CASES, "extra_cases": [],
}
```

  #9의 세 batch-map은 `pre_cases` 순서상 #2·#4·#5가 먼저 만든다. `shlex`가 `tests/run_tests.py`에 import돼 있지 않으면 추가한다.

  체크 함수 `_chk_d_list`, `_chk_d_settle`, `_chk_d_purge`, `_chk_d_notify`, `_chk_d_sendmail`, `_chk_d_depmap`, `_chk_d_env`, `_chk_d_plan`, `_chk_d_ctc_valid`, `_chk_d_ctc_invalid`(기존 `_chk_l_*`와 같은 시그니처 `(output, fixture) -> list[str]`, #5). 키 이름은 기존 블록과 같아야 하므로, 작성 전에 `grep -n 'FIXTURES\["springboot-listener"\]' -A12 tests/run_tests.py`로 키 목록을 확인하고 같은 키만 쓴다.

- [ ] **Step 1**: fixture 작성 → `cd tests/springboot-dbjob && mvn -q -DskipTests package`(JDK17) 성공, `unzip -l target/dbjob-app-1.0.0-SNAPSHOT.jar | grep -E "BOOT-INF/lib/(jobrunr-9.0.1|db-scheduler-16.12.0).jar"` 2줄.
- [ ] **Step 2**: 정적 전용 소스·DB fixture 작성. `dbjob-valid` 컴파일 확인은 Task 9 이후(템플릿 필요)이므로 여기서는 파일만 둔다.
- [ ] **Step 3**: 하네스 10케이스 추가 → `python3 tests/run_tests.py`가 기존 60 PASS + 신규 10 FAIL(`--dbjob` 미지원 등)인지 확인한다. 의도된 red다.
- [ ] **Step 4: 커밋** — `test(dbjob): fixture springboot-dbjob + static sources + harness cases (red)`

---

### Task 3: E2E 외부 루프 `tests/e2e/dbjob/run_e2e.py` (red) + 시각 회피 자체 점검

**REQ-IDs:** REQ-396 (구현), E2E 라벨 작성: REQ-306d, REQ-307, REQ-313, REQ-316d, REQ-319e, REQ-321, REQ-322, REQ-326a, REQ-330d, REQ-331f, REQ-332, REQ-333e, REQ-336d, REQ-337d, REQ-337f, REQ-341d, REQ-341f, REQ-341g, REQ-343c, REQ-346, REQ-347d, REQ-348d, REQ-348g, REQ-349, REQ-350c, REQ-351c, REQ-352d, REQ-369, REQ-370, REQ-371~378, REQ-380, REQ-381, REQ-385, REQ-386, REQ-395, REQ-404e

**Files:**
- Create: `tests/e2e/dbjob/run_e2e.py`, `tests/e2e/dbjob/README.md`

**Interfaces:**
- Consumes: `tests/e2e/listener/run_e2e.py`의 공통 헬퍼(`log`, `sh`, `java_env`, `prepare_workspace`, `compose`, `infra_up`, `infra_down`, `mysql`, `leaked_containers`, `run_records`, `max_concurrency`, `surefire_*`, `select_results`, `class_results`, `clear_reports`, `bundle_problems`)를 **복사**한다(모듈 간 import 금지).
- 상수: `FIXTURE = REPO/"tests/springboot-dbjob"`, `EXAMPLES = REPO/"examples/dbjob"`, `COMPOSE_PROJECT = "bbtg-e2e-d-" + RUN_ID`, `DB_URL = "jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC"`, `BUDGET = 1500`, `REVISION_CAP = 2400`, `W = 640`.
- Produces: `--case <id>`(반복; id = `E2E-D1`, `E2E-D2a`, `E2E-D2b`, `E2E-D3`~`E2E-D17`, `E2E-D2`는 D2a+D2b), `--all`(D1~D16), `--regression`(D17), `--self-check`(REQ-396), `--keep`. 세션 RUN_ID 집합을 `SESSION_RUN_IDS`에 모으고, 만든 compose 프로젝트를 `SESSION_PROJECTS`에 모은다. 각 단언은 `log([REQ...], "E2E-Dn", msg, PASS|FAIL…)`.

시각 회피(REQ-396):

```python
FIXTURE_FIRES = [("purge-expired", "DAILY", (4, 0)), ("weekly-report", "MON", (3, 0))]   # UTC

def next_fire(kind, hm, now):
    h, m = hm
    cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if kind == "DAILY":
        return cand if cand > now else cand + timedelta(days=1)
    days = (0 - now.weekday()) % 7                      # MON = 0
    cand = cand + timedelta(days=days)
    return cand if cand > now else cand + timedelta(days=7)

def time_avoidance(now, horizon=REVISION_CAP, w=W):
    """Returns ("start", 0) | ("wait", seconds) | ("abort", "HH:MM")."""
    hits = sorted(t for _, k, hm in FIXTURE_FIRES for t in [next_fire(k, hm, now)] if t <= now + timedelta(seconds=horizon))
    if not hits:
        return "start", 0
    gap = (hits[0] - now).total_seconds()
    if gap <= w:
        return "wait", int(gap) + 60
    return "abort", hits[0].strftime("%H:%M")       # W < gap ≤ horizon
```

`--self-check`(C1): `BBTG_NOW` 3가지로 `time_avoidance`를 검사한다 — ① 수요일 12:00 UTC → `("start", 0)`(REQ-396a), ② 일요일 03:55 UTC(매일 04:00까지 300초 ≤ W) → `("wait", 360)`(REQ-396b), ③ 일요일 03:30 UTC(04:00까지 1800초: W 640 < 1800 ≤ 지평 2400) → `("abort", "04:00")`(REQ-396c). 각각 `log([...], "SELF", …)`. `--all`·`--regression`은 시작 시 `time_avoidance(datetime.now(timezone.utc))`를 호출해 결과를 로그에 남기고, `abort`면 exit 3 + "fixture 하드코딩 발화 시각 HH:MM 과 겹침 — 이후 재실행".

케이스(spec §10.3 표·예산이 정본, 실행 순서 D2a → D1 → D11 → D9① → D3(+D15) → D4 → D5 → D6 → D7 → D8 → D9② → D10 → D14 → D12 → D13 → D16 → D2b):
- 검증 대상 선택자(G3): `def blackbox_tests(root) -> list[Path]: return sorted(p for p in (root / "src/test/java").rglob("*DbJobBlackBoxTest.java") if "diagnostic" not in p.relative_to(root).parts)`. `--self-check`가 `diagnostic/` 아래 파일이 선택되지 않음을 단언한다(`log(["G3"], "SELF", …)`).
- D1(C13, REQ-369a~d): ① `examples/dbjob/`에 batch-map `generation == "supported"`인 진입점(현재 8개 — `jobrunr:heartbeat`는 하드코딩 `PT30S` ≤ W라 `target_reexec`로 제외, #7) 각각의 `<Pascal>DbJobBlackBoxTest.java`·`sql/<stem>-setup.sql`·`-teardown.sql`이 있고 어떤 파일에도 `/Users/`·`C:\\` 절대경로가 없다(369a) ② `blackbox_tests(EXAMPLES)` 각각 `check-test-code --profile dbjob --batch-map <해당 batch-map>` exit 0(369b) ③ 지원 클래스+어댑터 2종+선택된 테스트를 `mvn -q dependency:build-classpath`로 얻은 fixture classpath에 `javac`(369c) ④ `tests/validate-fixtures/dbjob-valid/*.java` 3개를 같은 방식으로 컴파일 + `check-test-code` exit 0(369d).
- D2a: 프로브 실행·`dbjob-startup.json` 필드 단언. D2b(C14): 사전 조건 — `<ws>/target/server` 아래 이 세션 RUN_ID의 exec가 D3~D8 각각에서 1개 이상 있어야 한다. 없으면 `FAIL 선행 케이스(D3~D8) 미실행` 후 판정하지 않는다.
- diagnostic 명세(C17 — 소스는 Task 17): `HeartbeatFirstRunDiagnosticTest`(`@Tag("diagnostic")`, settle-daily 인스턴스에서 주차 전에 heartbeat 행의 원래 `scheduledAt`과 컨테이너 기동 시각을 읽어 `BBTG_E2E_HEARTBEAT original_scheduled_at=<iso> started_at=<iso>` 출력), `GuardDiagnosticTest`(`@Tag("diagnostic")`, `startInstance` 호출 → 가드 `AssertionError` 메시지를 stdout에 `BBTG_E2E_GUARD <메시지>`로 남기고 통과), `LeakSchemaDiagnosticTest`(`@Tag("diagnostic")`, `TestSchema.create` 후 `close()` 없이 종료), `SigintMarkerDiagnosticTest`(`@Tag("sigint-diagnostic")`, 인스턴스 running·스키마 생성 뒤 `BBTG_E2E_MARK ready` 출력 후 60초 대기).
- 핵심 단언 고정(C17): D3 — 테스트 클래스가 `HEARTBEAT` 0행과 `nonTargetActivity` 0을 단언하는지는 하네스가 surefire 결과의 테스트 이름(`success_settleDaily`, `noTarget_settleDaily`, `failure_weeklyReport`, `externalDependencyError_weeklyReport_partner`) PASS로 보고, `HEARTBEAT` 0행 판정 창은 "주차 완료 ~ 테스트 종료"(테스트당 최소 30초 = heartbeat 간격 이상이 되도록 settle-daily 테스트는 완료 뒤 `Thread.sleep` 없이도 인스턴스 기동~종료가 30초를 넘는지 run record로 확인, 넘지 않으면 FAIL "관측 창 부족")이다. D5 — 사전 단언(G1): 실행 명령의 `-Djunit.jupiter.execution.parallel.enabled=true` 또는 `junit-platform.properties` 값이 `true`가 아니면 `FAIL 병렬 미설정`(중첩 판정 생략), 그다음 run record 선택(#8): 실행 직전 `before = {f.name for f in run_dir.glob("*.json")}` 스냅샷을 떠 두고 `run_records(ws, exclude=before)` 중 `args`에 `notify-user`가 들어간 것만 고른다. 시각 필드는 `started_at`·`ended_at`(기존 `writeRunRecord` 필드 — `finished_at`은 없다). 그 구간이 겹치는 쌍 ≥ 1.
- `run_dbjob_tests(ws, classes, extra)`는 `skills/run-dbjob-tests/cli.py`를 `--server-dir <ws>/target/server`로 호출한다(D3~D8이 같은 디렉터리를 공유해 D2b가 머지 결과로 판정).
- D3: 각 테스트 종료 뒤 하네스가 `bbtg-<RUN>-T…` 스키마가 아직 있을 때가 아니라 **테스트 안에서** 단언한다(테스트 클래스가 `HEARTBEAT`·`CHAIN_LOG` 0행과 `nonTargetActivity` 0을 단언, Task 17이 산출). 하네스는 surefire 결과의 테스트 이름별 PASS와, heartbeat 실측 diagnostic 테스트(`HeartbeatFirstRunDiagnosticTest`)가 stdout에 남긴 `BBTG_E2E_HEARTBEAT original_scheduled_at=<iso> started_at=<iso>` 줄의 차이 ≥ 20초를 단언한다(REQ-372b).
- D4: 테스트가 `execution_time` 양성 단언과 3초 관찰을 수행(REQ-373c·d).
- D5: 위 사전 단언 + 위 선택 규칙(실행 전 스냅샷 제외 + `args`에 `notify-user`)의 `[started_at, ended_at]` 구간 쌍 중 겹치는 쌍 ≥ 1(REQ-374b), 3회 반복(#8).
- D6: `inspect-batch --spring-profile json`으로 재판정 후 `--prop spring.profiles.active=json`으로 실행.
- D8: `inspect-batch --dbjob dbscheduler:rebuild-cache --dbjob-isolation serialized` 후 실행 전 스냅샷 제외 + `args`에 `rebuild-cache`가 들어간 run record 4개의 `[started_at, ended_at]` 구간 비중첩(#8).
- D9②: batch-map 사본(`<ws>/.bbtg/artifacts/batch-map-guard/`)의 `jobrunr-settle-daily.json` `coexisting[]` 중 `weekly-report`의 `cron6`를 지금+20초로 바꾸고 `-Dtest.dbjob.batch-map-dir=<사본>`으로 diagnostic `GuardDiagnosticTest` 실행 → stdout에 "동거 하드코딩 스케줄" + `docker ps --filter label=bbtg.run=<RUN>`에 그 tid 컨테이너가 없음.
- D10: 별도 프로브 실행에 `--prop jobrunr.background-job-server.enabled=false`.
- D12: `Popen`으로 `run-dbjob-tests --include-tags sigint-diagnostic` 실행, stdout에서 `BBTG_E2E_MARK ready`를 본 뒤 SIGINT → exit 130 + 잔존 0.
- D13: diagnostic `LeakSchemaDiagnosticTest` → exit 4 + 스키마명 출력 + 미삭제 → `try/finally`로 하네스가 DROP.
- D14: `--ready-timeout 1` → exit 3 + `준비 게이트 시한 초과` + 잔존 0.
- D16: README KO/EN 문자열(29/6/20/3, `generate-dbjob-tests`, `run-dbjob-tests`), `plugin.json` 1.5.0, `ci.yml` "70케이스"·"21스위트", `commands/create.md`·`run.md` 문구, `skills/generate-dbjob-tests/SKILL.md`·`docs/dbjob-adapters.md`의 "어댑터 추가 가이드" 절·범위 문장, `skills/generate-tests/SKILL.md`의 `awaitJobsDone` 안내(REQ-308·343d·367·368·370a~d·f).
- D17(`--regression`): `java -version` 17.x 기록(REQ-395a) → `run_tests.py` 70/70 → `run_selftests.py` 21/21이고 `common_lib`·`generate-dbjob-tests`·`run-dbjob-tests` 스위트 출력의 SKIP 0(REQ-395b, C15) → tree-sitter 없는 venv 21/21 → compileall → `lint.missing_targets(REPO) == []`(L5, #27) → `check_extract_first()`(REQ-352e) → 3a `--case E2E-L1 --case E2E-L3 --case E2E-L12 --case E2E-L13 --case E2E-L19` → 2차 `--case E2E-S1 --case E2E-S11 --case E2E-S12` → 1차 `--case E2E-B8 --case docs_check`.
- 종료 직전 누수 점검(REQ-385): `SESSION_RUN_IDS` 각각 `docker ps -a --filter label=bbtg.run=<RUN>` 0, `SESSION_PROJECTS` 각각 `docker compose ls -a` 부재, `SHOW DATABASES LIKE '<base>\_T<RUN>%'` 0. 세션 전 자원은 보지 않는다.
- 소요 시간: 케이스별 경과 초를 `log`에 남기고, `--all` 끝에 합계와 예산표를 함께 출력(REQ-386).
- 모든 경로 `finally: sh(["docker","compose","-p",COMPOSE_PROJECT,"down","-v","--remove-orphans"])`.

**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #7 D1 기대 집합은 batch-map `generation == "supported"`인 진입점(현재 8개)이다. 추가 단언: `jobrunr-heartbeat.json`의 `generation == "unsupported"`이고 `generation_reasons[0]`이 `target_reexec:`로 시작한다(`log(["REQ-369a","REQ-322"], "E2E-D1", …)`).
- #8 run record 필드는 1차 `BatchLauncher.writeRunRecord`의 `tid, args, exit_code, started_at, ended_at, stdout_tail, exec_bytes, container, state`다. 테스트 클래스 필드는 없으므로 선택은 "실행 전 스냅샷 제외 + `args` 문자열에 대상 stem/task 이름 포함"으로만 한다.
- #27 D17 단계 목록에 `lint.missing_targets(REPO) == []`가 있다. `check_extract_first()`(Task 1 Step 7 위임분)도 이 task가 만든다.

- [ ] **Step 1**: 위 구조로 `run_e2e.py` 작성(케이스 D1~D17, `--self-check`, `docs_check`는 D16).
- [ ] **Step 2**: `python3 tests/e2e/dbjob/run_e2e.py --self-check` → REQ-396a~c·G3 선택자 PASS(이 task에서 green이 되는 항목).
- [ ] **Step 3**: `python3 tests/e2e/dbjob/run_e2e.py --case E2E-D11` → FAIL(red, `--dbjob` 미지원).
- [ ] **Step 4**: README(실행 방법, JDK17·직렬 전제, `--all`/`--regression`/`--self-check`, 예산표, 시각 회피 규칙, 케이스 표).
- [ ] **Step 5: 커밋** — `test(dbjob): E2E outer loop D1-D17 + time-avoidance self-check (red)`

---

### Task 4: Python 버전 어댑터 + 가짜 어댑터 + 정규 덤프 + 격리 lint — opus

**REQ-IDs:** REQ-301, REQ-302f, REQ-303, REQ-305a0, REQ-309, REQ-310, REQ-334a, REQ-334b

**Files:**
- Create: `skills/common_lib/dbjob_adapters/__init__.py`, `base.py`, `jobrunr_v9.py`, `dbscheduler_v16.py`, `registry.py`, `dump.py`, `lint.py`, `ddl/dbscheduler_v16-mysql.sql`, `ddl/dbscheduler_v16-postgresql.sql`
- Create: `skills/common_lib/selftest_support/fake_dbjob/{fake_v1.py,fake_v2.py,fake_v3.py}`, `src/main/java/com/example/fake/FakeJobs.java`, `src/main/resources/application.yml`(`spring.datasource.url: jdbc:postgresql://localhost:5432/fakedb`), `pom.xml`(최소 — `<artifactId>fake-app</artifactId>`, 의존 없음) (#17)
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  - `base.Capabilities`(dataclass): `schedule: str`("recurring"|"onetime"), `retriggerable_in_same_instance: bool`, `supports_inject: bool`, `data_writable: dict`(encoding → bool), `trigger_steps: list`, `completion_baseline: str`, `first_failure_marker: Optional[str]`, `non_target_probe: bool`. `to_json() -> dict`(키 정렬).
  - `base.Schedule`(dataclass): `kind`, `period_s: Optional[int]`, `cron6: list`, `zone: Optional[str]`, `immediate_initial: bool`, `min_gap_s: Optional[int]`.
  - `base.DbJobAdapter`(ABC): 클래스 속성 `id, lib, java_class, artifacts, jar_pattern, supported(tuple 하한·상한), verified, runtime_boot_majors, trigger_kinds, signals, prop_keys, inject_runner: Optional[str]`. 메서드 `detect(classes, props, sched) -> list[dict]`, `parse_schedule(raw: str) -> Schedule`, `startup_fires_immediately(schedule: Schedule) -> bool`(G4 — 스케줄별 연산; `dbscheduler_v16`은 `schedule.kind == "fixed_delay"`, `jobrunr_v9`는 항상 False), `trigger_steps(kind: str, schedule: Optional[Schedule]) -> list`(G4 — `startup_fires_immediately`이면 `["startup_wait", "repark_after"]`, 아니면 `capabilities(kind).trigger_steps`), `overrides(entry: dict, role: str) -> list[str]`(role ∈ `target|no_target|shared|inject`), `disable_server_args() -> list`, `disable_schedule_value(sch) -> Optional[str]`, `target_schedule_override(sch) -> Optional[str]`, `meta(props) -> dict`(`tables, states, instance_recurring, far_past, far_future, poll_seconds`), `required_tables(meta) -> list`, `ddl(dialect, props, migrations: list) -> dict`(`strategy, rendered`), `encoding(entry, beans, profiles) -> str`, `sql_templates(meta, keep: list) -> dict`(키 → `{"sql", "params": [{"type","value"}…]}`), `capabilities(kind) -> Capabilities`.
  - `registry.ADAPTERS: list[type]`(클래스, C4), `registry.register(adapter_cls)`, `registry.unregister(id)`, `registry.by_id(id) -> type|None`, `registry.for_lib(lib) -> list[type]`, `registry.select(lib, version: Optional[str], boot_major: Optional[int], forced_id=None, startup=None) -> dict`(`adapter, generation_reasons, warnings, confirmed`). (Task 6이 `select`를 소비)
  - `dump.canonical_lines(adapter, meta, keeps: list[list], schedules: list[str]) -> list[str]`(adapter는 인스턴스), `dump.parse_canonical(text) -> list[dict]`(형식 오류면 `ValueError`).
  - `lint.TARGETS: list[str]`(저장소 상대 경로). **아직 없는 파일은 건너뛴다**(L5) — 이후 task가 파일을 만들면 자동으로 검사 대상이 되고, 최종 회귀(Task 18)에서는 5개 모두 존재해야 한다(`lint.missing_targets(repo) == []` check). `lint.scan(repo: Path, adapter_classes) -> list[tuple[path, line, token]]`, `lint.forbidden_tokens(adapter_classes) -> set[str]`.

정규 덤프 형식(spec §4.1, REQ-302a):

```python
def canonical_lines(adapter, meta, keeps, schedules):
    out = []
    for keep in keeps:                                   # [[], ["keep-a", "keep-b"]] 두 변형
        variant = "keep0" if not keep else "keep%d" % len(keep)
        for key, t in sorted(adapter.sql_templates(meta, keep).items()):
            obj = {"key": key, "variant": variant, "sql": t["sql"], "params": t["params"]}
            out.append(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    for kind in adapter.trigger_kinds:
        out.append(json.dumps({"key": "capabilities:" + kind, "value": adapter.capabilities(kind).to_json()},
                              sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    for raw in schedules:                                # G4: 스케줄별 연산 parity
        sch = adapter.parse_schedule(raw)
        out.append(json.dumps({"key": "startup:" + raw, "value": {"immediate": adapter.startup_fires_immediately(sch)}},
                              sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    return out

_FIELDS_SQL, _FIELDS_CAP = {"key", "variant", "sql", "params"}, {"key", "value"}
def parse_canonical(text):
    objs = []
    for n, line in enumerate(text.splitlines(), 1):
        obj = json.loads(line)                           # 깨진 줄 → ValueError
        fields = set(obj)
        if fields not in (_FIELDS_SQL, _FIELDS_CAP):
            raise ValueError("line %d: 알 수 없는/누락 필드 %s" % (n, sorted(fields)))
        objs.append(obj)
    return objs
```

`jobrunr_v9.sql_templates(meta, keep)` 핵심(리터럴은 전부 `meta`에서):

```python
def _not_in(col, keep):
    return ("", []) if not keep else (" AND %s NOT IN (%s)" % (col, ",".join("?" * len(keep))), [{"type": "string", "value": k} for k in keep])

def sql_templates(self, meta, keep):
    j, s = meta["tables"]["jobs"], meta["states"]
    ni, ni_p = _not_in("recurringJobId", keep)
    return {
        "targetRow": {"sql": "SELECT id, scheduledAt FROM %s WHERE recurringJobId = ? AND state = '%s'" % (j, s["scheduled"]), "params": [{"type": "string", "value": "$id"}]},
        "nudge": {"sql": "UPDATE %s SET scheduledAt = %s WHERE id = ? AND state = '%s'" % (j, meta["far_past"], s["scheduled"]), "params": [{"type": "string", "value": "$row"}]},
        "park": {"sql": "UPDATE %s SET scheduledAt = %s WHERE state = '%s' AND recurringJobId IS NOT NULL%s" % (j, meta["far_future"], s["scheduled"], ni), "params": ni_p},
        "unparkedCount": {"sql": "SELECT COUNT(*) FROM %s WHERE state IN ('%s','%s','%s') AND recurringJobId IS NOT NULL%s AND scheduledAt <> %s"
                                 % (j, s["scheduled"], s["enqueued"], s["processing"], ni, meta["far_future"]), "params": ni_p},
        "completionProbe": {"sql": "SELECT state, CASE WHEN jobAsJson LIKE '%%%s%%' THEN 1 ELSE 0 END AS failed_once FROM %s WHERE id = ?"
                                   % (self.FIRST_FAILURE_MARKER, j), "params": [{"type": "string", "value": "$row"}]},
        "recurringRows": {"sql": "SELECT DISTINCT recurringJobId FROM %s WHERE recurringJobId IS NOT NULL AND state = '%s'" % (j, s["scheduled"]), "params": []},
        "drainProbe": {"sql": "SELECT state, COUNT(*) FROM %s WHERE jobSignature LIKE ? AND recurringJobId IS NULL GROUP BY state" % j, "params": [{"type": "string", "value": "$sig"}]},
        # Task 9 리뷰 I-1: 개수 대신 행 목록 — "SELECT id, recurringJobId, state FROM %s WHERE recurringJobId IS NOT NULL%s", params ni_p (DbJobEnv 스냅샷 비교)
        "nonTargetActivity": {"sql": "SELECT COUNT(*) FROM %s WHERE recurringJobId IS NOT NULL%s AND (createdAt > ? OR state IN ('%s','%s','%s','%s'))"
                                     % (j, ni, s["enqueued"], s["processing"], s["succeeded"], s["failed"]), "params": ni_p + [{"type": "timestamp", "value": "$epoch"}]},
    }
```

`dbscheduler_v16.sql_templates` 키: `targetRow`, `nudge`, `insertOneTime`(spec §2.1, `consecutive_failures` 0 명시, `column_flags.priority_not_null`이면 `priority` 0 포함 변형), `park`, `unparkedCount`(`execution_time <> far_future`, picked 조건 없음), `parkTarget`, `completionProbe`, `cleanupOneTime`, `recurringRows`, `nonTargetActivity`(keep 외 recurring의 `task_name, last_success, last_failure` 스냅샷 조회 — 비교는 `DbJobEnv`). `jobrunr_v9`에는 `insertOneTime`·`cleanupOneTime`·`parkTarget`이 없다(해당 없음 = 키 없음).

가짜 어댑터 능력값은 spec §4.5 표를 그대로 쓴다. `fake_v1`의 `meta.tables = {"runs": "fake_runs"}`, `prop_keys` 접두 `fake.`, `signals.annotation = "FakeRecurring"`, `states = {"done": "DONE", "err": "ERR", "scheduled": "SCHED"}`. `fake_v2`는 `fake_v1`을 상속해 능력값만 바꾼다.

lint(REQ-303):

```python
TARGETS = ["skills/inspect-batch/dbjob_judge.py", "skills/inspect-batch/detect_dbjob.py", "skills/run-dbjob-tests/cli.py",
           "skills/generate-dbjob-tests/templates/DbJobEnv.java", "skills/generate-dbjob-tests/SKILL.md"]

def forbidden_tokens(adapter_classes):
    toks = set()
    for cls in adapter_classes:
        a = cls()
        m = a.meta({})
        toks |= set(m["tables"].values()) | set(m["states"].values()) | set(a.prop_keys.values()) | set(a.trigger_kinds)
    return {t for t in toks if len(t) >= 4}              # 'DONE' 같은 짧은 일반어 오탐 방지 하한

def missing_targets(repo):
    return [rel for rel in TARGETS if not (repo / rel).is_file()]

def scan(repo, adapter_classes):
    hits, toks = [], forbidden_tokens(adapter_classes)
    for rel in TARGETS:
        p = repo / rel
        if not p.is_file():
            continue
        text = _mask(p.read_text(encoding="utf-8"), p.suffix)   # .py/.java 는 주석, .md 는 ```text 펜스 블록(예시)만 마스킹
        for n, line in enumerate(text.splitlines(), 1):
            for t in toks:
                if re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(t), line):
                    hits.append((rel, n, t))
    return hits
```

`detect_dbjob.py`는 어댑터 `detect`를 부르는 위임만 하므로 같은 규칙을 통과해야 한다(신호 문자열은 어댑터 `signals`에 있다).

- [ ] **Step 0: DDL 원문 확보(C8)** — Global Constraints "DDL 출처"의 두 `curl` 명령으로 `skills/common_lib/dbjob_adapters/ddl/upstream/{mysql_tables.sql,postgresql_tables.sql}`을 받고 `shasum -a 256`이 기록된 값과 같은지 확인한다(다르면 중단하고 보고). 네트워크가 없으면 scratchpad `research-3b/dbs-ddl/mysql_tables.sql`(같은 sha256)을 쓴다. 이 두 원문을 커밋 대상에 넣는다.
- [ ] **Step 1: 실패하는 selftest** — `skills/common_lib/selftest.py`에 다음 블록(각 어댑터 파라미터화):

```python
from common_lib.dbjob_adapters import registry, dump, lint, jobrunr_v9, dbscheduler_v16
sys.path.insert(0, str(_HERE / "selftest_support" / "fake_dbjob"))
import fake_v1, fake_v2
_REQUIRED = ["id", "lib", "java_class", "artifacts", "jar_pattern", "supported", "verified", "runtime_boot_majors", "trigger_kinds",
             "signals", "prop_keys", "detect", "parse_schedule", "overrides", "disable_server_args", "disable_schedule_value",
             "target_schedule_override", "meta", "required_tables", "ddl", "encoding", "sql_templates", "capabilities",
             "startup_fires_immediately", "trigger_steps"]
for _A in list(registry.ADAPTERS) + [fake_v1.FakeV1, fake_v2.FakeV2]:          # ADAPTERS 원소는 클래스(C4)
    _a = _A()
    check("REQ-301a: %s 계약 멤버" % _a.id, [n for n in _REQUIRED if getattr(_a, n, None) is None], [])
    check("REQ-301e: %s inject_runner 타입" % _a.id, _a.inject_runner is None or isinstance(_a.inject_runner, str), True)
check("REQ-301e: jobrunr_v9.inject_runner is None", jobrunr_v9.JobRunrV9.inject_runner, None)
check("REQ-301e: dbscheduler_v16.inject_runner", dbscheduler_v16.DbSchedulerV16.inject_runner, "DbJobInvokeRunner")
_jr, _ds = jobrunr_v9.JobRunrV9(), dbscheduler_v16.DbSchedulerV16()
_s = _jr.parse_schedule("0 3 * * MON");  check("REQ-301b: jobrunr cron", (_s.kind, _s.cron6), ("cron", ["0 0 3 * * MON"]))
_s = _jr.parse_schedule("PT30S");        check("REQ-301b: jobrunr interval", (_s.kind, _s.period_s, _s.immediate_initial), ("interval", 30, False))
_s = _ds.parse_schedule("FIXED_DELAY|10s"); check("REQ-301c: fixed_delay", (_s.kind, _s.period_s, _s.immediate_initial), ("fixed_delay", 10, True))
_s = _ds.parse_schedule("DAILY|04:00");  check("REQ-301c: daily", (_s.cron6, _s.immediate_initial), (["0 0 4 * * *"], False))
check("REQ-301c: disabled", _ds.parse_schedule("-").kind, "disabled")
check("REQ-301d: jobrunr prefix", _jr.meta({"jobrunr.database.table-prefix": "x_"})["tables"]["jobs"], "x_jobrunr_jobs")
check("REQ-301d: jobrunr schema prefix (Review Focus 1)", _jr.meta({"jobrunr.database.table-prefix": "ops."})["tables"]["jobs"], "ops.jobrunr_jobs")
check("REQ-301d: dbscheduler table-name", _ds.meta({"db-scheduler.table-name": "my_tasks"})["tables"]["tasks"], "my_tasks")
_m = _ds.meta({"db-scheduler.table-name": "my_tasks"})
_r = _ds.ddl("mysql", {"db-scheduler.table-name": "my_tasks"}, [])
check("REQ-309a: DDL 렌더", (_r["strategy"], "create table my_tasks" in _r["rendered"].lower(), "scheduled_tasks" in _r["rendered"]), ("files", True, False))
check("REQ-309b: 잘못된 식별자 fail-closed", _ds.ddl("mysql", {"db-scheduler.table-name": "bad-name;"}, [])["strategy"], "unknown")
check("REQ-309c: app_migration", _ds.ddl("mysql", {}, ["CREATE TABLE scheduled_tasks (task_name varchar(100))"])["strategy"], "app_migration")
check("REQ-309d: jobrunr library_auto", _jr.ddl("mysql", {}, [])["strategy"], "library_auto")
check("REQ-309d: skip-create + 없음 → unknown", _jr.ddl("mysql", {"jobrunr.database.skip-create": "true"}, [])["strategy"], "unknown")
_mm = dict(_jr.meta({})); _mm["states"] = dict(_mm["states"], scheduled="X_SCHED")
check("REQ-310a: 상태 리터럴 출처", ("'X_SCHED'" in _jr.sql_templates(_mm, [])["targetRow"]["sql"], "'SCHEDULED'" in _jr.sql_templates(_mm, [])["targetRow"]["sql"]), (True, False))
_mm = dict(_ds.meta({}), instance_recurring="rec")
check("REQ-310b: instance_recurring", all("'rec'" in _ds.sql_templates(_mm, [])[k]["sql"] for k in ("nudge", "park")), True)
check("REQ-334a: 빈 keep 이면 NOT IN 없음", any("NOT IN" in t["sql"] for a in (_jr, _ds) for t in a.sql_templates(a.meta({}), []).values()), False)
check("REQ-305a0: fake 능력표", (fake_v1.FakeV1().capabilities("fakesched.recurring").retriggerable_in_same_instance,
                                 fake_v2.FakeV2().capabilities("fakesched.recurring").retriggerable_in_same_instance,
                                 fake_v2.FakeV2().capabilities("fakesched.onetime").supports_inject), (False, True, False))
check("REQ-301c/G4: startup_fires_immediately 스케줄별", (_ds.startup_fires_immediately(_ds.parse_schedule("FIXED_DELAY|10s")),
      _ds.startup_fires_immediately(_ds.parse_schedule("DAILY|04:00")), _jr.startup_fires_immediately(_jr.parse_schedule("PT30S"))), (True, False, False))
check("G4: trigger_steps 스케줄 의존", (_ds.trigger_steps("dbscheduler.recurring", _ds.parse_schedule("FIXED_DELAY|10s")),
      _ds.trigger_steps("dbscheduler.recurring", _ds.parse_schedule("DAILY|04:00"))), (["startup_wait", "repark_after"], ["nudge", "repark_after"]))
check("C5: 중립 완료 이름은 금지 토큰 아님", sorted({"DONE_OK", "DONE_ERR", "PENDING", "GONE"} & lint.forbidden_tokens(registry.ADAPTERS)), [])
_lines = dump.canonical_lines(_ds, _ds.meta({}), [[], ["a", "b"]], ["FIXED_DELAY|10s", "DAILY|04:00"])
check("REQ-302f: 정규 형식 왕복", len(dump.parse_canonical("\n".join(_lines))), len(_lines))
for _bad in ('{"key":"x"', '{"key":"x","variant":"keep0","sql":"s","params":[],"extra":1}', '{"key":"x","variant":"keep0","sql":"s"}'):
    try:
        dump.parse_canonical(_bad); check("REQ-302f: 음성 %s" % _bad[:20], "accepted", "ValueError")
    except ValueError:
        check("REQ-302f: 음성 %s" % _bad[:20], "ValueError", "ValueError")
check("REQ-303a: 격리 lint 0건", lint.scan(_REPO, registry.ADAPTERS), [])
with _tf.TemporaryDirectory() as _d:
    _fake_repo = Path(_d); (_fake_repo / "skills/inspect-batch").mkdir(parents=True)
    (_fake_repo / "skills/inspect-batch/dbjob_judge.py").write_text('T = "scheduled_tasks"\n', encoding="utf-8")
    check("REQ-303b: 위반 보고", lint.scan(_fake_repo, registry.ADAPTERS), [("skills/inspect-batch/dbjob_judge.py", 1, "scheduled_tasks")])
    (_fake_repo / "skills/inspect-batch/dbjob_judge.py").write_text('S = Completion.DONE_OK\n', encoding="utf-8")
    check("C5: 중립 완료 이름은 lint 통과(양성)", lint.scan(_fake_repo, registry.ADAPTERS), [])
    check("L5: 없는 대상은 건너뜀", len(lint.missing_targets(_fake_repo)), 4)
```

  REQ-303c는 이 check들이 `common_lib` selftest의 일반 check라는 사실 자체로 충족된다(실패 → 스위트 실패).
- [ ] **Step 2: 실패 확인** — `python3 skills/common_lib/selftest.py` → `ModuleNotFoundError: common_lib.dbjob_adapters`.
- [ ] **Step 3: 구현** — 위 인터페이스대로 7개 모듈과 DDL 템플릿 2개, 가짜 어댑터 2개를 작성한다. `ddl/dbscheduler_v16-mysql.sql`은 `upstream/mysql_tables.sql`에서 `test.` 접두를 빼고 테이블 이름 자리를 `{tasks}`로 바꾼 템플릿, `-postgresql.sql`은 `upstream/postgresql_tables.sql`(`execution_time timestamp with time zone`)을 같은 방식으로 바꾼 템플릿이다(`ddl()`이 `meta`로 치환). selftest에 `check("C8: upstream sha256", [sha256(f) for f in upstream], [<두 값>])`를 둔다. `jar_pattern`, `supported`, `verified`, `prop_keys`, `overrides`의 값은 spec §2.6·§4.1 표 그대로다.
- [ ] **Step 4: 통과 확인** — `python3 skills/common_lib/selftest.py` 전부 PASS(137 + 신규). `python3 tests/run_selftests.py --skill common_lib`.
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #10 `meta(props)`는 `column_flags`(기본 `{}`)를 포함한다. 키 집합: `tables, states, instance_recurring, far_past, far_future, poll_seconds, column_flags`. 프로브 값(`libs.<lib>.column_flags`)이 있으면 판정기가 덮어쓴다. `dbscheduler_v16.sql_templates`는 `column_flags.get("priority_not_null")`이 참이면 `insertOneTime`에 `priority` 컬럼과 값 `0`을 넣는다. Task 5 parity가 이 변형을 1건 비교한다.
- #17 `fake_v3.FakeV3(FakeV1)`: `id = "fake_v3"`, `capabilities(kind)`가 `non_target_probe=False`인 것만 다르다(REQ-404d용, Task 7이 쓴다). `fake_dbjob/`는 `application.yml`(jdbc:postgresql)과 최소 `pom.xml`을 가진 정적 프로젝트로, Task 6·7의 `_PG_FAKE`가 그대로 쓴다.
- #25 `ddl(dialect, props, migrations)`의 `migrations`는 **SQL 텍스트 문자열 목록**이다(경로 아님). 호출자(Task 12 `prepare-test-env`)가 마이그레이션 파일을 읽어 넘긴다.
- #22 REQ-334b check(두 어댑터): `check("REQ-334b: unparkedCount 는 far_future 제외", all(("<> " + a.meta({})["far_future"]) in a.sql_templates(a.meta({}), [])["unparkedCount"]["sql"] for a in (_jr, _ds)), True)`.
- #27 Step 0은 Step 1 앞이다(위에서 옮겼다). `REQ-334a`·`REQ-334b`·`REQ-302f`는 이 task 헤더에 있다.

- [ ] **Step 5: 커밋** — `feat(dbjob): version adapters (jobrunr_v9, dbscheduler_v16), registry, canonical dump, fakes, isolation lint`

---

### Task 5: Java 어댑터 계약 + 구현 2종 + parity

**REQ-IDs:** REQ-302

**Files:**
- Create: `skills/generate-dbjob-tests/templates/DbJobAdapter.java`, `JobRunr9Adapter.java`, `DbScheduler16Adapter.java`
- Test: `skills/common_lib/selftest.py`(`dbjob_sql_parity` — Java 컴파일·실행)

**Interfaces:**
- Produces(`DbJobAdapter.java`, `package ${PACKAGE};`):

```java
interface DbJobAdapter {
    record Meta(Map<String, String> tables, Map<String, String> states, String instanceRecurring,
                String farPast, String farFuture, int pollSeconds, Map<String, Object> columnFlags) {}
    record Entry(String lib, String id, String kind, String mode) {}
    record Param(String type, Object value) {}
    record Sql(String text, List<Param> params) {}
    record Capabilities(String schedule, boolean retriggerableInSameInstance,
                        boolean supportsInject, Map<String, Boolean> dataWritable, List<String> triggerSteps,
                        String completionBaseline, String firstFailureMarker, boolean nonTargetProbe) {}
    enum Completion { PENDING, DONE_OK, DONE_ERR, GONE }        // 중립 이름 — 어댑터 상태 값과 겹치지 않음(C5)

    String id();
    List<String> triggerKinds();
    List<String> requiredTables(Meta m);
    Map<String, Sql> sqlTemplates(Meta m, List<String> keep);     // Python sql_templates 와 같은 키·값
    Completion interpret(Map<String, Object> row, Map<String, Object> baseline);
    Optional<Instant> originalScheduledAt(Map<String, Object> row);
    Capabilities capabilities(String kind);
    boolean startupFiresImmediately(String rawSchedule);            // G4 — 스케줄별 연산
    List<String> triggerSteps(String kind, String rawSchedule);     // G4

    static Meta metaFrom(Map<String, Object> batchMapMeta) { /* MiniJson 결과에서 생성 */ }
    static List<String> canonicalLines(DbJobAdapter a, Meta m, List<List<String>> keeps, List<String> schedules) { /* Python dump 와 같은 형식, #11 */ }
    Map<String, String> hints();      // #13 진단 문구용 어댑터 고유 값(예: server_flag, row_state) — parity 대상 아님
}
```

  spec §4.2의 이름별 메서드(`targetRow`, `nudge`, …, `nonTargetActivity`)는 `sqlTemplates(m, keep).get("<키>")`로 얻는다(한 곳에서 parity를 검사하기 위해 맵 하나로 통일 — spec §4.2 목록과 같은 키 집합).
  - 각 구현에 `public static void main(String[] a)`: `--dump-sql <meta.json> [schedule…]` → `canonicalLines(this, meta, [[], ["keep-a","keep-b"]], schedules)`(G4 `startup:<raw>` 줄 포함)를 줄 단위 stdout.
  - JSON 직렬화는 정렬 키·`","`/`":"` 구분자·`ensure_ascii=false`와 같은 출력이 나오도록 `canonicalLines` 안의 작은 직렬화기(문자열 이스케이프는 `"`·`\`·제어문자만)를 쓴다.

- [ ] **Step 1: 실패하는 selftest** — `common_lib/selftest.py`:

```python
def _java_dump(cls, meta_json, schedules=()):
    with _tf.TemporaryDirectory() as d:
        src = Path(d) / "src"; src.mkdir()
        for n in ("DbJobAdapter", "JobRunr9Adapter", "DbScheduler16Adapter", "MiniJson"):
            base = _REPO / ("skills/generate-scheduled-tests/templates" if n == "MiniJson" else "skills/generate-dbjob-tests/templates")
            (src / (n + ".java")).write_text((base / (n + ".java")).read_text(encoding="utf-8").replace("${PACKAGE}", "p"), encoding="utf-8")
        out = Path(d) / "out"
        subprocess.run([JAVAC, "-d", str(out)] + [str(f) for f in src.glob("*.java")], check=True, capture_output=True)
        mj = Path(d) / "meta.json"; mj.write_text(meta_json, encoding="utf-8")
        return subprocess.run([JAVA, "-cp", str(out), "p." + cls, "--dump-sql", str(mj)] + list(schedules), check=True, capture_output=True, text=True).stdout
if _JDK17:
    for _a, _cls in ((_jr, "JobRunr9Adapter"), (_ds, "DbScheduler16Adapter")):
        for _ff in ("TIMESTAMP '2099-01-01 00:00:00'", "TIMESTAMP '2037-12-31 00:00:00'"):
            _meta = dict(_a.meta({}), far_future=_ff)
            _sch = ["FIXED_DELAY|10s", "DAILY|04:00"] if _cls == "DbScheduler16Adapter" else ["PT30S", "0 3 * * MON"]
            _py = dump.parse_canonical("\n".join(dump.canonical_lines(_a, _meta, [[], ["keep-a", "keep-b"]], _sch)))
            _jv = dump.parse_canonical(_java_dump(_cls, json.dumps(_meta), _sch))
            check("REQ-302a: %s parity (%s)" % (_cls, _ff[11:15]), _jv, _py)
            check("REQ-302a2: %s 키 집합" % _cls, sorted({o["key"] for o in _jv}), sorted({o["key"] for o in _py}))
        check("REQ-302b: %s keep0·keep2 변형" % _cls, sorted({o.get("variant") for o in _py if "variant" in o}), ["keep0", "keep2"])
        check("REQ-302c: %s far_future 2037 사용" % _cls,
              any("2037-12-31" in o.get("sql", "") for o in dump.parse_canonical(_java_dump(_cls, json.dumps(dict(_a.meta({}), far_future="TIMESTAMP '2037-12-31 00:00:00'")))) if o.get("key") == "park"), True)
        check("REQ-302d: %s capabilities parity" % _cls, [o for o in _jv if o["key"].startswith("capabilities:")], [o for o in _py if o["key"].startswith("capabilities:")])
else:
    skip("REQ-302a~d", "JDK 17 없음 — 완료 판정 실행에서는 SKIP 금지(REQ-395)")
```

- [ ] **Step 2: 실패 확인** — JDK17로 실행 → 템플릿 파일 없음으로 FAIL.
- [ ] **Step 3: 구현** — Python 템플릿과 같은 문자열을 만드는 Java 구현. `interpret`는 spec §2.1 규칙(Task 9 selftest가 검사), `originalScheduledAt`은 `jobrunr`만 `scheduledAt` 컬럼(`Timestamp` → `Instant`, UTC), `dbscheduler`는 `Optional.empty()`.
- [ ] **Step 4: 통과 확인** — JDK17로 `python3 skills/common_lib/selftest.py` PASS, SKIP 0.
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #11 `canonicalLines(a, m, keeps, schedules)` 4인자가 정본이다. `main --dump-sql <meta.json> [schedule…]`이 schedules를 넘긴다.
- #10 `Meta`의 `columnFlags`: `metaFrom`은 batch-map `meta.column_flags`가 없으면 빈 맵. parity 입력에 `column_flags = {"priority_not_null": true}` 변형을 1건 추가해 두 언어의 `insertOneTime`이 같은지 본다:

```python
_meta_p = dict(_ds.meta({}), column_flags={"priority_not_null": True})
check("REQ-302a: priority 변형 parity", dump.parse_canonical(_java_dump("DbScheduler16Adapter", json.dumps(_meta_p))),
      dump.parse_canonical("\n".join(dump.canonical_lines(_ds, _meta_p, [[], ["keep-a", "keep-b"]], []))))
```

- #13 `Map<String,String> hints()`: 진단 메시지에 들어갈 어댑터 고유 값. `JobRunr9Adapter`: `{"server_flag": "jobrunr.background-job-server.enabled", "row_state": "SCHEDULED", "lib_label": "JobRunr"}`, `DbScheduler16Adapter`: `{"server_flag": "db-scheduler.enabled", "row_state": "picked=0", "lib_label": "db-scheduler"}`. `DbJobEnv`(Task 9)는 메시지를 이 값으로 조립하므로 `DbJobEnv.java`에 리터럴이 없다(lint 통과). parity 대상이 아니다.
- #12 spec §4.1·§4.2는 이 task의 `sqlTemplates(m, keep)` 맵 방식과 `Sql(text, List<Param>)`로 맞춰져 있다(같은 커밋에서 spec 동기화됨).

- [ ] **Step 5: 커밋** — `feat(dbjob): Java DbJobAdapter contract + JobRunr9/DbScheduler16 adapters with canonical parity`

---

### Task 6: `inspect-batch --dbjob` (1) — 탐지·버전·설정 해석·인코딩·`--list`

**REQ-IDs:** REQ-306, REQ-307, REQ-311, REQ-312, REQ-313, REQ-314a, REQ-314b, REQ-314d, REQ-315a, REQ-315b, REQ-316, REQ-399a, REQ-400

**Files:**
- Create: `skills/inspect-batch/detect_dbjob.py`
- Modify: `skills/inspect-batch/cli.py`(상호배타 그룹에 `--dbjob`, 플래그 `--dbjob-isolation`, `--adapter` append), `skills/inspect-batch/render.py`, `skills/inspect-batch/detect_sched.py`(`_isolation`의 test-env 산출물 제외 목록에 `"dbjob-startup.json"` 추가 — C7. 저장소 전체에서 `scheduled-startup.json", "listener-startup.json"` 제외 목록은 이곳 하나뿐임을 `grep -rn 'listener-startup.json")' skills`로 확인했다)
- Test: `skills/inspect-batch/selftest.py`

**Interfaces:**
- Consumes: `registry.select/for_lib/by_id`(Task 4), `entry_point.dbjob_file_stem`(Task 0), `detect_sched._index/_mask/_parse_attrs/_dedupe`, `spring_props.resolve`, `listener_judge`의 흐름 추적은 Task 7.
- Produces:
  - `detect_dbjob.scan_dbjobs(src_root, parser, root, sched, props, build, profiles) -> list[dict]`(`--list` 행: `kind, name, lib, adapter, trigger.kind, trigger.path, isolation.mode, generation`)
  - `detect_dbjob.analyze_dbjob(name, src_root, parser, build, root, sched, props, profiles, isolation=None, forced_adapters=None) -> dict`(batch-map 전체 — 판정 필드는 Task 7의 `dbjob_judge.judge`가 채운다. Task 6 단계에서는 `judge`가 없으면 `isolation.mode = None`)
  - `detect_dbjob.build_version(build_text, root, artifacts) -> Optional[str]`(pom 프로퍼티·직접 값·BOM, gradle 좌표, `libs.versions.toml`)
  - `detect_dbjob.load_startup(root) -> dict|None`(손상·필수 필드 누락이면 경고 + `None`)
  - `detect_dbjob.boot_major(build_text) -> Optional[int]`
  - 예외: 없는 id → `detect.JobNotFound`(exit 1). 등록되지 않은 `--adapter` id → `ap.error`(exit 2).

- [ ] **Step 1: 실패하는 selftest** — "공통 selftest 헬퍼"의 `inspect-batch` 블록을 추가하고, REQ-306a~d, 307a~g, 311a~d, 312a~d, 313a~c, 314a·b·d, 315a·b(+Review Focus 2 기본값 케이스, 315c는 Task 7 — C9), 316a~e, 399a, 400a·b check와 C7 check(`test-env`에 `dbjob-startup.json`과 prepare-test-env 산출물이 함께 있어도 `_isolation`이 "여러 개" 경고 없이 산출물을 읽음)를 추가한다. 대표:

```python
_FX = _REPO / "tests/springboot-dbjob"; _ST = _REPO / "tests/validate-fixtures/dbjob-static"
r = _ib("--path", str(_FX), "--list", "--no-save")
rows = [json.loads(l.strip().rstrip(",")) for l in r.stdout.splitlines() if '"kind": "db_job"' in l]
check("REQ-311a/312a: db_job 9행", sorted(x["name"] for x in rows), sorted([
    "jobrunr:settle-daily", "jobrunr:weekly-report", "jobrunr:chain-kickoff", "jobrunr:heartbeat",
    "dbscheduler:purge-expired", "dbscheduler:partner-sync", "dbscheduler:notify-user", "dbscheduler:send-mail", "dbscheduler:rebuild-cache"]))
check("REQ-314a: --list 열", all(set(x) >= {"kind", "name", "lib", "adapter", "trigger.kind", "trigger.path", "isolation.mode", "generation"} for x in rows), True)
check("REQ-314b: 3a fixture 에 db_job 키 없음", "db_job" in json.loads(_ib("--path", str(_REPO / "tests/springboot-listener"), "--list", "--no-save").stdout)["kinds"], False)
check("REQ-314d: --dbjob-isolation 단독 exit 2", _ib("--path", str(_FX), "--list", "--dbjob-isolation", "serialized").returncode, 2)
check("REQ-306d: 빌드 9.0.0 vs 프로브 9.0.1", _dbjob(_ST / "jr900", "jobrunr:settle-daily", startup={"libs": {"jobrunr": {"version": "9.0.1", "adapter": "jobrunr_v9", "nudge_ok": True}}})["version"],
      {"value": "9.0.1", "source": "probe", "confirmed": True})
check("REQ-307c: 10.0.0", _reasons(_ST / "jr10", "jobrunr:settle-daily")[0].startswith("unsupported_version: jobrunr 10.0.0"), True)
check("REQ-316d: json 프로필", _dbjob(_FX, "dbscheduler:send-mail", profiles=["json"])["data"]["encoding"], "json")
check("REQ-400a: 없는 id exit 1", _ib("--path", str(_FX), "--dbjob", "jobrunr:nope", "--no-save").returncode, 1)
check("REQ-400b: 없는 adapter exit 2", _ib("--path", str(_FX), "--dbjob", "jobrunr:settle-daily", "--adapter", "jobrunr=nope_v1", "--no-save").returncode, 2)
```

  (`_dbjob(path, name, profiles=(), startup=None)`는 임시 사본에 `dbjob-startup.json`을 놓고 `--dbjob`을 실행해 JSON을 돌려주는 selftest 헬퍼다. `_reasons`는 그 `generation_reasons`.)
- [ ] **Step 2: 실패 확인** — `python3 skills/inspect-batch/selftest.py` → `--dbjob` 인자 오류.
- [ ] **Step 3: 구현** — `detect_dbjob.py`: 클래스 인덱스(`detect_sched._index`) → 등록 어댑터마다 `adapter.detect(classes, props, sched)` → 원본 정리(이름 `<lib>:<id>`, `file_stem = dbjob_file_stem`, `pascal_name`, 시작 메서드 해석: 메서드 참조·람다 본문 첫 빈 호출, 실패 시 `@Bean` 메서드 + 경고) → 스케줄 `${}` 해석(`spring_props`, 미해석이면 `generation_reasons += ["unresolved_property: <key>"]`) → `build_version` + `load_startup` → `registry.select` → `adapter.encoding(entry, beans, profiles)`(`@Profile` 평가는 `profiles` 집합 포함 여부) → `meta = adapter.meta(props)`(프로브의 `far_future`가 있으면 덮어씀). `cli.py`의 `--list` 분기에 `scan_dbjobs`를 더하고 `kinds["db_job"]`은 1개 이상일 때만 넣는다.
- [ ] **Step 4: 통과 확인** — `python3 tests/run_tests.py`에서 하네스 #1 PASS, `python3 skills/inspect-batch/selftest.py` PASS(378 + 신규). lint(Task 4)가 `detect_dbjob.py`를 검사해 0건이어야 한다.
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #16 `skills/inspect-batch/cli.py`의 `main()`을 `main(argv=None)`으로 바꾸고 `a = ap.parse_args(argv)`로 한다(기존 호출 `main()`은 그대로 동작). `_dbjob(path, name, profiles=(), startup=None, extra=(), inproc=False)` — `inproc=True`면 서브프로세스 대신 같은 프로세스에서 `_ib_inproc`(아래)로 실행한다:

```python
import importlib.util, io, contextlib
def _ib_inproc(*args):
    spec = importlib.util.spec_from_file_location("ib_cli_inproc", _SKILL / "cli.py"); mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            mod.main(list(args)); rc = 0
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return rc, out.getvalue(), err.getvalue()
```

- #15/#18 `detect_dbjob.STARTUP_REQUIRED = ("startup_seconds", "recommended_allowance_seconds", "grant_ok", "tables_ok", "injection_ok", "injection_json_ok", "injection_loader_ok", "injection_override_ok", "loader_path", "launcher_class", "libs")`. 하나라도 없으면 손상으로 보고 경고 + `None`(REQ-399a). REQ-306d check는 완전한 파일을 넣는다: `_dbjob(_ST / "jr900", "jobrunr:settle-daily", startup=dict(_FIXTURE_STARTUP, libs=dict(_FIXTURE_STARTUP["libs"], jobrunr=dict(_FIXTURE_STARTUP["libs"]["jobrunr"], version="9.0.1"))))`.

- [ ] **Step 5: 커밋** — `feat(inspect-batch): --dbjob detection, version resolution, adapter selection, encoding`

---

### Task 7: `inspect-batch --dbjob` (2) — 판정: 상관·격리·trigger.mode·동거·재실행·오버라이드 — opus

**REQ-IDs:** REQ-304, REQ-305a, REQ-315c, REQ-317, REQ-318, REQ-319, REQ-320, REQ-321, REQ-322, REQ-323, REQ-324, REQ-325, REQ-326, REQ-404d, REQ-405

**Files:**
- Create: `skills/inspect-batch/dbjob_judge.py`
- Modify: `skills/inspect-batch/detect_dbjob.py`(판정 호출), `skills/inspect-batch/cli.py`(`IsolationRejected` exit 2)
- Test: `skills/inspect-batch/selftest.py`

**Interfaces:**
- Consumes: `listener_judge._walk/_Flow/correlation/ddl_columns`(상관 추적 재사용 — 페이로드 자리에 데이터 필드, `$data`·`$instance` 시드), `detect_sched._isolation`(iso_ok 근거), `detect_sched.OBS_WINDOW_SECONDS`, `cron_eval`.
- Produces:
  - `dbjob_judge.judge(entry: dict, ctx: dict) -> dict` — `entry`에 `correlation`, `isolation{mode, forced, pending_choice, reason, supported_modes, run_schema, db, schema_template, ddl_strategy, ddl}`, `trigger{path, mode, overrides}`, `shared_overrides`, `shared_schedule_overrides[]`(Task 7 리뷰 판정 — REQ-323f), `external_isolation`(REQ-405), `coexisting[]`, `injection{supported, …}`, `parallel_safety`, `generation`, `generation_reasons`, `warnings`를 채운다.
  - `dbjob_judge.IsolationRejected(Exception)`
  - `dbjob_judge.REASON_PREFIXES: tuple`(닫힌 집합, Global Constraints)
  - `dbjob_judge.cap(entry, ctx) -> Capabilities`(= `registry.by_id(entry["adapter"]).capabilities(entry["trigger"]["kind"])`)

판정 핵심(spec §3.1 표, 능력값만 사용):

```python
def isolation_mode(entry, ctx, c, corr, iso_ok, inj):
    reasons, reason = entry["generation_reasons"], None
    if reasons:                                              # 행 1: 앞 단계 사유가 있으면 판정 없음
        return None, "unsupported"
    if c.schedule == "recurring":
        if iso_ok:
            return "isolated_instance", "db"                 # 행 2
        if not c.retriggerable_in_same_instance:
            reasons.append("no_isolation: %s" % ctx["iso_reason"]); return None, "unsupported"   # 행 3
        return "serialized", "db"                            # 행 4
    writable = c.data_writable.get(entry["data"]["encoding"], False)
    if not writable:
        if c.supports_inject and inj["supported"] is True and iso_ok:
            return "isolated_instance", "inject"             # 행 5
        reasons.append("injection_unavailable: %s" % injection_sub_reason(c, inj)); return None, "unsupported"   # 행 6
    if corr["mode"] in ("payload_field", "numeric_range", "instance_id") and not ctx["unparkable_overlap"]:
        return "shared_correlated", "db"                     # 행 7
    if corr["mode"] == "uncertain":
        entry["isolation"]["pending_choice"] = True; return "serialized", "db"                   # 행 8
    if iso_ok:
        return "isolated_instance", "db"                     # 행 9
    return "serialized", "db"                                # 행 10

def injection_sub_reason(c, inj):
    """C11: 하위 사유 결정 순서 — 프로브 전 → 어댑터 미지원·override 기동 실패 → 비-Boot → JSON 바인딩."""
    if inj["supported"] == "unknown":
        return "unprobed"
    if not c.supports_inject or inj.get("override_ok") is False:
        return "override"
    if inj.get("loader_ok") is False:
        return "loader"
    return "json"                                            # injection_json_ok == False
```

  `inj`는 `dbjob-startup.json`에서 만든다: `supported = injection_ok ∧ injection_json_ok`, `loader_ok`(MANIFEST 판정), `override_ok`(⑤ exit 0), `json_ok`(`injection_json_ok`).

동거·재실행(spec §2.5): 각 `coexisting` 항목에 `parse_schedule` 결과를 붙인다. `window_risk = (not externalized) and (immediate_initial or (period_s is not None and period_s <= W) or (min_gap_s is not None and min_gap_s <= W))`. `window_risk`이면서 그 잡의 테이블 ∩ 대상 테이블 ≠ ∅이면 `coexisting_conflict:`. 대상 자신은 `immediate_initial`(대상 FixedDelay)이나 하드코딩 `period_s`/`min_gap_s` ≤ W면 `target_reexec:`(spec §2.5 표). `capabilities.non_target_probe == False`면 대상 테이블과 겹치는 하드코딩 동거 잡을 `coexisting_conflict:`(REQ-404d).

`trigger.mode`(G4): `adapter.trigger_steps(kind, schedule)`의 첫 단계가 `"startup_wait"`이면 `startup` — 여기서 `schedule`은 외부화면 `target_schedule_override` 적용 뒤의 스케줄이다, `cap.schedule == "onetime"`이면 path에 따라 `insert|inject`, 그 밖은 `nudge`. `serialized`면 항상 `nudge`.

오버라이드(spec §2.6): `adapter.overrides(entry, role)`(대상 lib) + 같은 앱의 다른 lib 어댑터 `overrides(entry, "no_target")` + 2차 공통 인자 + 비대상 외부화 스케줄 `disable_schedule_value` + 대상 외부화 `target_schedule_override`.

- [ ] **Step 1: 실패하는 selftest** — 헬퍼 `_ib_inproc(*args) -> (rc, stdout)`(같은 프로세스에서 `cli.main(list(args))`를 부르고 `SystemExit`를 잡는다 — `_registered`가 넣은 가짜 어댑터를 보이게 하기 위해)를 추가한다. 그다음 REQ-304a~c(가짜 어댑터 `fake_v1`/`fake_v2` + PostgreSQL URL 임시 프로젝트), REQ-315c(`datasource-sep/`), C11 하위 사유 4종(`unprobed`: 프로브 없음, `override`: `fake_v2`(`supports_inject=false`)와 `override_ok=false` 각각, `loader`: `loader_ok=false`, `json`: `injection_json_ok=false` — 사유 문자열 정확 일치), G4(같은 어댑터 `dbscheduler_v16`의 `partner-sync`(FIXED_DELAY 외부화 → `startup`)와 `purge-expired`(DAILY → `nudge`)), REQ-305a(`registry.register(FakeV1)` 후 `--dbjob fakesched:f1`), REQ-317a~e, REQ-318a~l(각 행 1건), REQ-319a~e, REQ-320a~e, REQ-321a~e, REQ-322a~e, REQ-323a~f, REQ-324a~c(모든 사유 경로를 돌며 `REASON_PREFIXES` 밖 0건), REQ-325a~d, REQ-326a~d, REQ-404d check. 대표:

```python
d = _dbjob(_FX, "jobrunr:settle-daily", startup=_FIXTURE_STARTUP)
check("REQ-318b: settle-daily isolated", (d["isolation"]["mode"], d["trigger"]["path"]), ("isolated_instance", "db"))
check("REQ-323a: jobrunr 대상 인자", set(["--jobrunr.background-job-server.enabled=true", "--jobrunr.background-job-server.poll-interval-in-seconds=5",
      "--jobrunr.jobs.default-number-of-retries=0", "--jobrunr.jobs.retry-back-off-time-seed=3600", "--jobrunr.dashboard.enabled=false",
      "--jobrunr.miscellaneous.allow-anonymous-data-usage=false"]) <= set(d["trigger"]["overrides"]), True)
check("REQ-323d: 비대상 외부화 '-'", "--app.dbs.sync-schedule=-" in d["trigger"]["overrides"], True)
d = _dbjob(_FX, "dbscheduler:send-mail", startup=None)
check("REQ-325d: 잠정 java_custom", (d["generation"], d["generation_reasons"]), ("unsupported", ["injection_unavailable: unprobed"]))
with _registered(fake_v1.FakeV1):
    d = _dbjob(_PG_FAKE, "fakesched:f1")
    check("REQ-304a: fake_v1 + PG → unsupported", (d["generation"], d["generation_reasons"][0].split(":")[0]), ("unsupported", "no_isolation"))
with _registered(fake_v2.FakeV2):
    d = _dbjob(_PG_FAKE, "fakesched:f1")
    check("REQ-304b: fake_v2 + PG → serialized", (d["isolation"]["mode"], d["trigger"]["path"]), ("serialized", "db"))
check("REQ-319b: jobrunr serialized 강제 exit 2", _ib("--path", str(_FX), "--dbjob", "jobrunr:settle-daily", "--dbjob-isolation", "serialized", "--no-save").returncode, 2)
```

- [ ] **Step 2: 실패 확인** — `python3 skills/inspect-batch/selftest.py` → 판정 필드 없음.
- [ ] **Step 3: 구현** — 위 코드와 spec §2.5·§2.6·§3.1·§6.2를 따른다. 상관은 `listener_judge`의 흐름 추적을 함수 호출로 재사용하고(복제 금지), 데이터 필드 시드는 `inst.getData()`의 getter와 데이터 파라미터, `$instance` 시드는 `inst.getId()`다.
- [ ] **Step 4: 통과 확인** — 하네스 #2~#5 PASS. `inspect-batch` selftest PASS. lint 0건.
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #16 가짜 어댑터 check는 `with _registered(fake_v1.FakeV1): d = _dbjob(_PG_FAKE, "fakesched:f1", inproc=True)`처럼 **반드시 `inproc=True`**로 부른다(서브프로세스에는 런타임 등록이 보이지 않는다). `_dbjob`·`_ib_inproc`는 Task 6이 만든다 — 없으면 Task 6 블록의 코드를 그대로 추가한다.
- #17 REQ-404d는 `fake_v3`(`non_target_probe=False`)로 검사한다: `with _registered(fake_v3.FakeV3): d = _dbjob(_PG_FAKE_HARD_COEXIST, "fakesched:f1", inproc=True)` → `generation_reasons[0].startswith("coexisting_conflict:")`. `_PG_FAKE_HARD_COEXIST`는 `fake_dbjob`을 임시 복사하고 `FakeJobs.java`에 대상 테이블을 쓰는 하드코딩 동거 `@FakeRecurring("sweep")`를 덧붙인 사본이다.
- #18 `inj` 근거 필드: `loader_ok = startup["injection_loader_ok"]`, `override_ok = startup["injection_override_ok"]`, `json_ok = startup["injection_json_ok"]`, `supported = injection_ok ∧ injection_json_ok`(Task 15가 이 필드를 쓴다). C11 하위 사유 check는 이 필드를 하나씩 `false`로 바꾼 startup 사본으로 한다.
- #14 판정기는 batch-map `trigger.schedule.effective`(외부화 대상은 `target_schedule_override` 적용 뒤 원문, 하드코딩은 `raw`와 같음, 예 `partner-sync` → `"FIXED_DELAY|86400s"`)를 기록하고, `trigger.mode`도 이 값으로 `adapter.trigger_steps(kind, parse_schedule(effective))`를 불러 정한다. check: `check("REQ-320c/#14: effective", _dbjob(_FX, "dbscheduler:partner-sync", startup=_FIXTURE_STARTUP)["trigger"]["schedule"]["effective"], "FIXED_DELAY|86400s")`.

- [ ] **Step 5: 커밋** — `feat(inspect-batch): dbjob judge — capabilities-based isolation, trigger mode, coexisting/reexec guards, overrides`

---

### Task 8: 2차 템플릿 변경 — `InvokeLauncher` `Spec`, `parseInvoke` 접두, `BbtgOverrideConfig` `block-only`, 인프라 DDL 표지

**REQ-IDs:** REQ-328e, REQ-338a, REQ-338b, REQ-339, REQ-340, REQ-403b

**Files:**
- Modify(2차 산출물 — 기존 기대값 불변이 수용 조건): `skills/generate-scheduled-tests/templates/InvokeLauncher.java`, `skills/generate-scheduled-tests/templates/TestSchema.java`, `skills/generate-scheduled-tests/templates/override/io/bbtg/override/BbtgOverrideConfig.java`, `skills/common_lib/startup_probe.py`
- Modify: `examples/scheduled/src/test/java/**/InvokeLauncher.java`, `examples/scheduled/src/test/java/**/TestSchema.java`(재복사), `examples/listener/`의 같은 파일(있으면 재복사)
- Test: `skills/generate-scheduled-tests/selftest.py`, `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:

```java
// InvokeLauncher
record Spec(String service, String sources, List<String> targetArgs, List<String> commonArgs, String parsePrefix) {}
static Spec scheduledSpec(String target) { /* 기존 buildCommand 가 넣던 값 그대로 */ }
static List<String> buildCommand(String tid, Spec spec, List<String> extraArgs) { … }
static Result launch(String tid, Spec spec, List<String> extraArgs, Duration timeout) throws IOException, InterruptedException { … }
static List<String> buildCommand(String tid, String target, List<String> extraArgs) { return buildCommand(tid, scheduledSpec(target), extraArgs); }
static Result launch(String tid, String target, List<String> extraArgs, Duration timeout) … { return launch(tid, scheduledSpec(target), extraArgs, timeout); }
static Invoke parseInvoke(String stdout, String targetPrefix) { /* "target=" + prefix 로 시작하는 줄만; prefix==null 이면 첫 줄 */ }
static Invoke parseInvoke(String stdout) { return parseInvoke(stdout, null); }
```

  - `BbtgOverrideConfig`: `@Value("${bbtg.invoke.mode:invoke}") String mode`. ready 리스너 첫 줄에 `if ("block-only".equals(mode)) return;`. SchedulingConfigurer 등록은 그대로.
  - `TestSchema.isInfraDdl` / `startup_probe.INFRA_DDL_MARKERS`: 기존 세 항목 `("shedlock", "quartz", "spring-batch")`을 **그대로 두고** 끝에 `"dbscheduler"`를 덧붙인다(L2) → `("shedlock", "quartz", "spring-batch", "dbscheduler")`.

- [ ] **Step 1: 2차 argv 골든 채취** — 변경 전 `InvokeLauncher --dry-run T00000000aaaa0001 com.x.A#run --x=1`과 `--dry-run T00000000aaaa0001 quartz:g.n`의 출력을 `skills/generate-scheduled-tests/selftest_support/invoke_argv_golden.txt`에 저장한다.
- [ ] **Step 2: 실패하는 selftest** — `generate-scheduled-tests/selftest.py`:

```python
check("REQ-338b: 2차 argv 바이트 불변", _dry_run_invoke(["T00000000aaaa0001", "com.x.A#run", "--x=1"]) + _dry_run_invoke(["T00000000aaaa0001", "quartz:g.n"]),
      (_SUPPORT / "invoke_argv_golden.txt").read_text(encoding="utf-8"))
check("REQ-340a: 접두 필터", _parse_invoke_prefixed("BBTG_INVOKE target=none result=OK durationMs=1\nBBTG_INVOKE target=dbscheduler:send-mail result=ERROR durationMs=9 exception=TaskFailed\n", "dbscheduler:"),
      "ok=false exception=TaskFailed")
check("REQ-340c: 접두 없음 = 첫 줄", _parse_invoke_prefixed("BBTG_INVOKE target=none result=OK durationMs=1\nBBTG_INVOKE target=x result=ERROR durationMs=2\n", None), "ok=true exception=null")
check("REQ-339b: block-only 출력 없음", "BBTG_INVOKE" in _min_ctx_stdout(["--bbtg.invoke.mode=block-only", "--bbtg.invoke.target=none"]), False)
check("REQ-339a: 기본 모드 기존 출력", "BBTG_INVOKE target=none result=OK" in _min_ctx_stdout(["--bbtg.invoke.target=none", "--bbtg.invoke.exit=false"]), True)
check("REQ-328e/403b: Java isInfraDdl", _java_infra(["02-shedlock.sql", "03-quartz-mysql.sql", "01-spring-batch-schema.sql", "04-dbscheduler-mysql.sql", "00-init-schema.sql"]),
      [True, True, True, True, False])
```

  `REQ-340b`(접두 일치 줄 없음 → `AssertionError("호출기 미기동 …")`)는 `InvokeLauncher.launch(…, Spec(prefix="dbscheduler:"))`의 결과 처리 경로로 `--dry-run-parse` 진입점에서 검사한다. REQ-340의 소유 스위트는 `generate-scheduled-tests`다(`InvokeLauncher`의 정본 위치 — 요구사항명세 부록 B를 같은 커밋에서 맞춘다, C10). REQ-338c(dbjob 주입 argv)는 `DbJobEnv`가 필요하므로 Task 9가 맡는다. `common_lib/selftest.py`: `check("REQ-403b: Python INFRA_DDL_MARKERS", startup_probe.INFRA_DDL_MARKERS, ("shedlock", "quartz", "spring-batch", "dbscheduler"))`.
- [ ] **Step 3: 실패 확인** → 구현 → **Step 4: 통과 확인** — `python3 tests/run_tests.py` 후 스위트별로 따로(C2): `python3 tests/run_selftests.py --skill generate-scheduled-tests`(기준 131 + 신규), `python3 tests/run_selftests.py --skill common_lib`, `python3 tests/run_selftests.py --skill run-scheduled-job`(기준 87 + 1 skip 불변).
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #24 selftest가 부를 Java 진입점을 이 task에서 추가한다.
  - `InvokeLauncher main --parse-invoke <prefix|->`: stdin 전체를 `parseInvoke(stdin, "-".equals(prefix) ? null : prefix)`로 해석해 `ok=<bool> exception=<값|null>` 1줄 출력. 접두 일치 줄이 없으면 `AssertionError` 메시지를 stderr에 쓰고 exit 1(REQ-340b).
  - `TestSchema main --infra <file…>`: 파일 이름마다 `isInfraDdl` 결과(`true|false`)를 한 줄씩 출력(REQ-328e).
  - selftest 헬퍼 `_parse_invoke_prefixed(stdout, prefix)`는 `--parse-invoke`를 stdin과 함께 부르고, `_java_infra(names)`는 `--infra`를 부른다. `_min_ctx_stdout(args)`는 2차 selftest의 기존 최소 컨텍스트 실행 헬퍼에 인자를 더한 것이다.

- [ ] **Step 5: 커밋** — `feat(scheduled-templates): InvokeLauncher Spec + prefixed parseInvoke, BbtgOverrideConfig block-only, dbscheduler infra DDL marker`

---

### Task 9: `DbJobEnv` + `JavaSerial` + selftest — opus

**REQ-IDs:** REQ-305d, REQ-329, REQ-330, REQ-331, REQ-332, REQ-333, REQ-334, REQ-336, REQ-337, REQ-338c, REQ-342, REQ-343a, REQ-343b, REQ-369d(컴파일), REQ-397, REQ-401, REQ-402, REQ-404a, REQ-404b, REQ-404c

**Files:**
- Create: `skills/generate-dbjob-tests/templates/DbJobEnv.java`, `JavaSerial.java`
- Create: `skills/generate-dbjob-tests/selftest.py`, `skills/generate-dbjob-tests/selftest_support/FakeAdapter.java`, `selftest_support/fake_batch_map/*.json`
- Test: `skills/generate-dbjob-tests/selftest.py`

**Interfaces:**
- Consumes: `DbJobAdapter`(Task 5), `TestSchema`/`SchemaDb`/`MiniJson`/`CronEval`/`BatchLauncher`(1·2차), `InvokeLauncher.Spec`(Task 8).
- Produces(spec §6.3 표가 정본):

```java
final class DbJobEnv {
    record Handle(String stem, String kind, Object rowKey, Map<String, Object> baseline, Instant parkEpoch,
                  Map<String, Map<String, Object>> nonTargetSnapshot, String instance) {}
    record Completion(DbJobAdapter.Completion state, Map<String, Object> row) {
        boolean succeeded() { return state == DbJobAdapter.Completion.DONE_OK; }
        boolean failed()    { return state == DbJobAdapter.Completion.DONE_ERR; } }
    static Map<String, Object> entry(String stem);
    static DbJobAdapter adapter(String stem);                       // Class.forName(pkg + "." + adapter_java_class)
    static SchemaDb sharedDb();
    static Instance startInstance(String tid, String stem, TestSchema s, List<String> extraArgs, Duration allowance);
    static Handle insertOneTime(SchemaDb db, String stem, String instance, byte[] data);
    static Handle nudge(SchemaDb db, String stem);
    static Completion awaitCompletion(SchemaDb db, Handle h, Duration timeout);
    static void cleanup(SchemaDb db, Handle h);
    static InvokeLauncher.Result invoke(String tid, String stem, TestSchema s, String dataJson, Duration timeout);
    static void awaitJobsDone(SchemaDb db, String stem, String signatureContains, Duration timeout);
    static byte[] json(String literal);
    static void assertNoNonTargetActivity(SchemaDb db, Handle h);   // awaitCompletion 이 마지막에 호출
    // 순수 함수(selftest 진입점에서 검사)
    static int parkUntilConverged(Runnable park, IntSupplier count, LongSupplier now, long deadlineMs, Runnable sleep);
    static String timeoutMessage(String lib, String id, Duration t, Map<String, Object> lastRow, String state);
    static String guardViolation(List<Map<String, Object>> coexisting, Instant now, Duration window);   // null = 통과
    static AssertionError duplicateInstance(String task, String instance, java.sql.SQLException e);
    final class Instance implements AutoCloseable { Handle trigger(); Completion awaitCompletion(Handle h, Duration t); void close(); }
    public static void main(String[] a);   // --dry-run <batch-map.json> | --park-seq <counts…> | --guard <BBTG_NOW> | --timeout-msg … | --interpret <adapter> <rowjson> <baselinejson>
}
```

  - `trigger_steps` 해석기: `await_row`(500ms 폴링, 시한 = `max(allowance, test.dbjob.startup-allowance) + 2 × meta.pollSeconds + 10s`, 메시지 spec §2.1), `guard_original`(`originalScheduledAt` 관측 창 검사), `nudge`(갱신 0행 1초×5), `startup_wait`(기준선 NULL 대기), `insert`, `repark_after`(완료 뒤 `parkTarget`).
  - 주차 루프(spec §2.5 의사코드):

```java
static int parkUntilConverged(Runnable park, IntSupplier count, LongSupplier now, long deadlineMs, Runnable sleep) {
    int streak = 0, executed = 0, last = -1;
    while (streak < 2) {
        if (now.getAsLong() > deadlineMs) throw new AssertionError("인스턴스 미준비: 미충족=park:" + last);
        park.run(); executed++;
        int n;
        try { n = count.getAsInt(); } catch (RuntimeException sqlError) { n = -1; }   // SQL 오류 = 0 아님
        last = n;
        streak = (n == 0) ? streak + 1 : 0;
        if (streak < 2) sleep.run();
    }
    return executed;
}
```

  - `JavaSerial.of(Serializable o)`: 클래스명이 `java.`로 시작하지 않으면 `IllegalArgumentException("JavaSerial 은 JDK 타입만: …")`.
  - run record(G2): `Instance` 기동 직후 `BatchLauncher.writeRunRecord(tid, appArgs, -1, started, null, "", "STARTED")`, `close()`에서 컨테이너 exit code·`ended`·로그 tail로 `STOPPED`(컨테이너가 이미 종료돼 있었으면 `EXITED`), 준비·완료 시한 초과 경로는 `TIMEOUT`. 공유 SUT 경로 `insertOneTime`·`nudge`는 핸들 tid(= `<tid>`)로 `STARTED`, `awaitCompletion` 반환 시 `STOPPED`(시한 초과 `TIMEOUT`). 같은 tid는 파일 1개를 교체한다(`writeRunRecord`의 파일명 = tid).

- [ ] **Step 1: 실패하는 selftest** — `generate-dbjob-tests/selftest.py`(JDK17 필요, 없으면 SKIP 표시 — 완료 판정에서는 REQ-395가 막는다). 템플릿 + 1·2차 지원 클래스 + `selftest_support/FakeAdapter.java`를 임시 패키지로 컴파일한 뒤 `DbJobEnv main`의 진입점을 호출한다:

```python
check("REQ-329a: 어댑터 디스패치", _env("--dry-run", _BM / "dbscheduler-notify-user.json").splitlines()[0], "adapter=DbScheduler16Adapter")
check("REQ-329a: 없는 어댑터", "어댑터 클래스 없음" in _env_err("--dry-run", _BM / "bad-adapter.json"), True)
check("REQ-329b: jobrunr 단계", _plan(_BM / "jobrunr-settle-daily.json"), ["await_row", "guard_original", "nudge"])
check("REQ-329b: dbscheduler nudge 단계", _plan(_BM / "dbscheduler-purge-expired.json"), ["nudge", "repark_after"])
check("REQ-334c: park 수렴 [1,0,1,0,0] → 5", _env("--park-seq", "1", "0", "1", "0", "0").strip(), "executed=5")
check("REQ-334c2: SQL 오류 [0,E,0,0] → 4", _env("--park-seq", "0", "E", "0", "0").strip(), "executed=4")
check("REQ-334d: 시한 초과 park:<n>", "미충족=park:1" in _env_err("--park-seq-deadline", "1", "1", "1"), True)
for row, base, want in [({"state": "SUCCEEDED"}, {}, "DONE_OK"), ({"state": "FAILED"}, {}, "DONE_ERR"),
                        ({"state": "SCHEDULED", "failed_once": 1}, {}, "DONE_ERR"), ({"state": "SCHEDULED", "failed_once": 0}, {}, "PENDING"),
                        ({"state": "PROCESSING"}, {}, "PENDING"), ({"state": "DELETED"}, {}, "GONE"), ({}, {}, "GONE")]:
    check("REQ-331: jobrunr %s" % row, _env("--interpret", "JobRunr9Adapter", json.dumps(row), json.dumps(base)).strip(), want)
for row, base, want in [({"picked": 0, "last_success": "t1"}, {"last_success": None}, "DONE_OK"),
                        ({"picked": 0, "last_failure": "t2"}, {"last_failure": None}, "DONE_ERR"),
                        ({"picked": 1, "last_success": None}, {"last_success": None}, "PENDING")]:
    check("REQ-332c: dbscheduler recurring %s" % row, _env("--interpret", "DbScheduler16Adapter", json.dumps(row), json.dumps(base)).strip(), want)
check("REQ-333c: one-time 행 없음 = DONE_OK", _env("--interpret-onetime", "{}").strip(), "DONE_OK")
check("REQ-338c: dbjob 주입 argv(C10)", _inject_argv(_BM / "dbscheduler-send-mail.json"), _EXPECTED_INJECT_ARGV)
check("G2: run record 상태 순서", _env("--record-seq", "start", "stop").split(), ["STARTED", "STOPPED"])
check("G2: 시한 초과 TIMEOUT", _env("--record-seq", "start", "timeout").split(), ["STARTED", "TIMEOUT"])
check("G2: tid 당 파일 1개(교체)", _env("--record-files", "T0000000000010001").strip(), "1")
check("REQ-337a: 동거 cron 가드", "동거 하드코딩 스케줄 weekly-report" in _env_err("--guard", "2026-10-19T02:59:50Z", _BM / "jobrunr-settle-daily.json"), True)
check("REQ-337a: zone 기준 (Review Focus 3)", "동거 하드코딩 스케줄 z-hard 이 주차 전에 발화" in _env_err("--guard", "2026-10-18T17:59:50Z", _BM / "zone-seoul.json"), True)
check("REQ-337b: original scheduledAt 가드", "환경적 — 다른 시각에 재실행" in _env_err("--guard-original", "2026-10-19T00:00:00Z", "2026-10-19T00:05:00Z"), True)
check("REQ-397a: 시한 메시지 필드", all(k in _env("--timeout-msg") for k in ("jobrunr:settle-daily", "시한=", "state=PROCESSING", "컨테이너=running/")), True)
check("REQ-401a: 중복 키 감쌈", "one-time 인스턴스 중복: notify-user/" in _env("--dup", "23000"), True)
check("REQ-402a: picked 고착", "picked=1 고착: notify-user/" in _env_err("--stuck"), True)
check("REQ-404b: 사후 검사 순서", [l for l in _env("--dry-run", _BM / "jobrunr-settle-daily.json").splitlines() if l.startswith("post_step=")], ["post_step=await_completion", "post_step=non_target_activity"])
check("REQ-404c: 비대상 실행 감지", "비대상 recurring heartbeat 이 테스트 중 실행됨" in _env_err("--nta", "heartbeat", "1"), True)
check("REQ-342b: JavaSerial JDK 전용", "JDK 타입만" in _env_err("--javaserial-custom"), True)
check("REQ-305d: FakeAdapter 디스패치", _env("--dry-run", _BM / "fake-f1.json").splitlines()[0], "adapter=FakeAdapter")
```

  (나머지 하위 기준 330a~c, 333a·b·d, 336a~c, 337c~e, 342a, 343a·b, 404a는 같은 진입점에 3인자 check 한 줄씩 둔다 — 각 check 이름이 REQ 하위 기준과 1:1이다. `_inject_argv`·`_EXPECTED_INJECT_ARGV`는 spec §2.3·REQ-338c의 argv를 그대로 적은 상수와 `DbJobEnv --dry-run-invoke` 출력 파서다.)
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** — 위 인터페이스. `DbJobEnv`에는 테이블·컬럼·상태 문자열이 없다(lint 대상).
- [ ] **Step 4: 통과 확인** — `python3 skills/generate-dbjob-tests/selftest.py`(JDK17) PASS·SKIP 0, `python3 skills/common_lib/selftest.py`의 lint 0건.
- [ ] **Step 5: `dbjob-valid` 컴파일(C13, REQ-369d)** — `selftest.py`에 check 추가: `tests/validate-fixtures/dbjob-valid/*.java` 3개 + 지원 클래스·어댑터를 `mvn -q -f tests/springboot-dbjob/pom.xml dependency:build-classpath -Dmdep.outputFile=<tmp>` classpath(+ junit-jupiter)에 `javac` → rc 0. Maven이 없으면 `skip`(완료 판정에서는 SKIP 금지).
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #9 STARTED 기록은 `BatchLauncher.writeRunRecord(tid, appArgs, -1, started, started, "", "STARTED")`(`ended = started` — `null`이면 기존 구현이 NPE). 종료 시 같은 tid 파일을 `STOPPED`/`EXITED`/`TIMEOUT`으로 교체한다. `BatchLauncher`는 고치지 않는다.
- #14 단계 해석에 넘기는 스케줄은 batch-map `trigger.schedule.effective`다: `adapter.triggerSteps(kind, effective)`. `raw`(미해석 placeholder 가능)를 쓰지 않는다.
- #21 `--dry-run` 출력: 트리거 단계는 `trigger_step=<이름>`, 사후 단계는 `post_step=<이름>` 접두로 나눈다. `_plan(bm)`은 `trigger_step=` 줄만 읽는다. REQ-404b check는 `post_step=` 줄이 `["post_step=await_completion", "post_step=non_target_activity"]`인지 본다. `main` 모드 전체 목록(인터페이스 정본): `--dry-run <bm>`, `--dry-run-invoke <bm>`, `--park-seq <counts…>`, `--park-seq-deadline <counts…>`, `--interpret <adapter> <rowjson> <baselinejson>`, `--interpret-onetime <rowjson>`, `--guard <BBTG_NOW> <bm>`, `--guard-original <now> <scheduledAt>`, `--timeout-msg`, `--record-seq <events…>`, `--record-files <tid>`, `--dup <sqlstate>`, `--stuck`, `--nta <id> <count>`, `--javaserial-custom`.
- #13 진단 문구의 어댑터 고유 값(`SCHEDULED`, 서버 플래그 키 등)은 `adapter.hints()`(Task 5)로 조립한다. 예: `"%s 대상 행 미생성: id=%s — 서버 미기동(%s) 또는 마스터 미선출".formatted(h.get("lib_label"), id, h.get("server_flag"))`. lint 0건이 유지돼야 한다.
- #22 REQ-334b는 Task 4가 Python 쪽을, 이 task가 Java 쪽을 검사한다: `check("REQ-334b: Java unparkedCount far_future 제외", "<> TIMESTAMP '2099-01-01 00:00:00'" in _env("--dump-template", "DbScheduler16Adapter", "unparkedCount"), True)` — 이를 위해 `--dump-template <adapter> <key>` 모드를 위 목록에 더한다.
- #1 REQ-337a zone 케이스 단언은 정확한 문구로 한다: `"동거 하드코딩 스케줄 z-hard 이 주차 전에 발화" in _env_err("--guard", "2026-10-18T17:59:50Z", _BM / "zone-seoul.json")`(약한 `"발화" in` 금지).

- [ ] **Step 6: 커밋** — `feat(generate-dbjob-tests): DbJobEnv trigger-step interpreter, park convergence, guards, run records, JavaSerial`

---

### Task 10: `DbJobInvokeRunner` (오버라이드) + 가짜 스텁 selftest

**REQ-IDs:** REQ-341a, REQ-341b, REQ-341c, REQ-341e, REQ-341g, REQ-341h, REQ-398

**Files:**
- Create: `skills/generate-dbjob-tests/templates/override/io/bbtg/override/DbJobInvokeRunner.java`
- Create: `skills/generate-dbjob-tests/selftest_support/stub/com/github/kagkarlsson/scheduler/{Scheduler,SchedulerClient,SchedulerState,ScheduledExecution}.java`, `task/{Task,TaskInstance,TaskInstanceId}.java`(리플렉션 이름만 같은 최소 스텁 — 실제 jar 아님)
- Test: `skills/generate-dbjob-tests/selftest.py`

**Interfaces:**
- Produces: 프로퍼티 `bbtg.dbjob.task`, `bbtg.dbjob.instance`, `bbtg.dbjob.data-b64`, `bbtg.dbjob.timeout-ms`(기본 60000), `bbtg.dbjob.far-future`(기본 `2099-01-01T00:00:00Z`), `bbtg.dbjob.probe`(`json`이면 바인딩 능력만 보고). 출력 1줄 `BBTG_INVOKE target=dbscheduler:<name> result=OK|ERROR durationMs=<n> [exception=<FQN|코드> message=<1줄>] [json=bean|class]`. 종료 `System.exit(SpringApplication.exit(ctx, () -> code))`.
- 흐름은 spec §2.3 1~7. 리플렉션 대상 메서드: `Scheduler.getSchedulerState().isStarted()`, `SchedulerClient.getScheduledExecutions()`, `.reschedule(TaskInstanceId, Instant)`, `.scheduleIfNotExists(TaskInstance, Instant)`, `.getScheduledExecution(TaskInstanceId)`, `ScheduledExecution.getConsecutiveFailures()`, `Task.getName()`, `.getDataClass()`, `.instance(String, Object)`, `TaskInstanceId.of(String, String)`.

- [ ] **Step 1: 실패하는 selftest** — 스텁 + Spring 최소 컨텍스트로 러너를 실행하고 stdout·exit code를 본다. classpath는 고정 `~/.m2` 경로가 아니라 `mvn -q -f tests/springboot-dbjob/pom.xml dependency:build-classpath -Dmdep.outputFile=<tmp>`(C15)로 얻고, 그 목록에서 `db-scheduler-*.jar`·`jackson-*.jar`를 **빼서**(스텁·`no-jackson` 시나리오용) 쓴다. Maven이 없으면 `skip`(완료 판정에서는 SKIP 금지). 스텁은 시스템 프로퍼티 `stub.mode`(`started|never-start|no-task|fail|hang|bad-json|no-jackson`)로 행동을 바꾼다.

```python
check("REQ-341a: 스텁 없이 컴파일(리플렉션 전용)", _javac_runner_without_stub().returncode, 0)
check("REQ-341b: TaskNotFound", _run_runner("no-task"), ("ERROR", "TaskNotFound", 1))
check("REQ-341c: SchedulerNotStarted", _run_runner("never-start", timeout_ms=500), ("ERROR", "SchedulerNotStarted", 1))
check("REQ-341e: TaskFailed", _run_runner("fail"), ("ERROR", "TaskFailed", 1))
check("REQ-341e: InvokeTimeout", _run_runner("hang", timeout_ms=300), ("ERROR", "InvokeTimeout", 1))
check("REQ-341g: probe=json class", _run_runner("started", probe="json"), ("OK", "json=class", 0))
check("REQ-341g: probe=json 불가", _run_runner("no-jackson", probe="json")[2], 1)
check("REQ-398a: 바인딩 오류 FQN", _run_runner("bad-json")[1].startswith("com.fasterxml.jackson."), True)
check("REQ-398b: JacksonMissing", _run_runner("no-jackson")[1], "JacksonMissing")
check("REQ-341h: io.bbtg.override 빈 4개", _bean_names_with_runner(), _EXPECTED_BEANS)   # Step 0 실측 정본
```

  (`REQ-341d`·`341f` 실 SUT 경로는 E2E-D7, `341g` 실 SUT는 E2E-D2a.)
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** → **Step 4: 통과 확인**(JDK17).
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #23 Step 0(Step 1 전에 실행): 2차 `BbtgOverrideConfig`만 `spring.main.sources`로 등록한 최소 컨텍스트를 띄워 `io.bbtg.override` 패키지 클래스의 **빈 이름**(`ctx.getBeanDefinitionNames()` 중 `getType(name)`의 패키지가 `io.bbtg.override`인 것)을 정렬해 기록한다. 예상값은 `bbtgLastSchedulingConfigurer`(`LAST_CONFIGURER_BEAN`), `bbtgLastSchedulingConfigurerRegistrar`(`@Bean` 메서드명), `bbtgOverrideConfig`(`AnnotationBeanNameGenerator` 기본)이고, `DbJobInvokeRunner`를 더하면 `dbJobInvokeRunner`가 추가된다. 실측값을 `selftest_support/expected_beans.json`에 커밋하고 `_EXPECTED_BEANS`로 읽는다. 예상과 다르면 실측을 정본으로 삼고 요구사항명세 REQ-341h·spec §2.3 빈 목록을 같은 커밋에서 고친다(관측값을 러너 구현 **뒤에** 복사하는 것이 아니라, 2차 기준 3개는 구현 전에 고정한다).

- [ ] **Step 5: 커밋** — `feat(generate-dbjob-tests): DbJobInvokeRunner (reflection-only db-scheduler invoke, park non-targets, json probe)`

---

### Task 11: `check-test-code --profile dbjob` DB1~DB7

**REQ-IDs:** REQ-357, REQ-358, REQ-359, REQ-360, REQ-361, REQ-362, REQ-363, REQ-403c

**Files:**
- Modify: `skills/check-test-code/cli.py`(`--profile` choices에 `dbjob`, `analyze_dbjob_rules(java_code, masked, methods, batch_map, base_package, sql_dir)`)
- Test: `skills/check-test-code/selftest.py`, `skills/check-test-code/selftest_support/golden_profiles.json`

**Interfaces:**
- Consumes: 3a `_lb_is_negative`, `_lb_asserts`, `_BB_LOCK`, `_parse_methods`, `_mask_java`, `_split_top_level_args`.
- Produces: 위반 메시지 접두 `[DB1]`~`[DB7]`. `--profile dbjob`인데 `--batch-map` 없음 → exit 2 + "dbjob 프로필은 --batch-map 필요". 판정 알고리즘은 spec §6.6 한 줄 정의 그대로.

- [ ] **Step 1: 골든 채취(REQ-403c, C16)** — 변경 전 기존 validate-fixtures(`http`·`batch`·`scheduled`·`listener` valid/invalid 전부)에 대해 `check-test-code` 출력(위반 목록 정렬 + exit code)을 `golden_profiles.json`에 저장한다. `--batch-map`이 필요한 프로필은 하네스가 만든 batch-map을 이때 `skills/check-test-code/selftest_support/golden_batch_maps/`로 **복사해 커밋**하고, 골든과 이후 selftest 모두 그 사본을 쓴다(gitignore 산출물 비의존).
- [ ] **Step 2: 실패하는 selftest** — DB1~DB7 각각 위반 1건 + 음성 1건(요구사항 하위 기준과 1:1 check 이름), REQ-362c(`meta.tables.tasks == "my_tasks"` batch-map), REQ-362d(exit 2), REQ-363c(대상 메서드 7개 각각), REQ-403c(골든 비교). 대표:

```python
v = _ctc_dbjob("dbjob-invalid/BadDbJobBlackBoxTest.java", _BM_NOTIFY)
for rule in ("DB1", "DB2", "DB3", "DB4", "DB5", "DB6", "DB7"):
    check("REQ-3%02d: [%s] 위반 검출" % (56 + int(rule[2]), rule), any(x.startswith("[%s]" % rule) for x in v["violations"]), True)
check("REQ-362c: my_tasks 위반", any("[DB6]" in x for x in _ctc_src('String q = "SELECT * FROM my_tasks";', _bm_with_tasks("my_tasks"))["violations"]), True)
check("REQ-362c: scheduled_tasks 는 이 batch-map 에선 통과", any("[DB6]" in x for x in _ctc_src('String q = "SELECT * FROM scheduled_tasks";', _bm_with_tasks("my_tasks"))["violations"]), False)
check("REQ-362d: batch-map 없음 exit 2", _ctc_rc(["--profile", "dbjob", "--java-file", str(_VALID_NOTIFY)]), 2)
check("REQ-403c: 기존 프로필 골든", _all_profiles_now(), json.loads((_SUP / "golden_profiles.json").read_text(encoding="utf-8")))
```

- [ ] **Step 3: 실패 확인** → **Step 4: 구현** → **Step 5: 통과 확인** — 하네스 #9(`dbjob-valid` 각 파일을 자기 batch-map — settle-daily·notify-user·send-mail — 과 짝지어 3회 호출, 전부 exit 0이면 PASS — #6)·#10 PASS, `check-test-code` selftest 기준 203 + 신규. `dbjob-valid` 3개가 `--profile dbjob`에서 위반 0인지 확인(C13 — 컴파일은 Task 9 Step 5).
- [ ] **Step 6: 커밋** — `feat(check-test-code): --profile dbjob DB1-DB7`

---

### Task 12: `prepare-test-env` — dbjob 섹션·서비스 2개·DDL·PostgreSQL URL

**REQ-IDs:** REQ-327, REQ-328a, REQ-328b, REQ-328c, REQ-328d, REQ-403d

**Files:**
- Modify: `skills/prepare-test-env/cli.py`(`detect_dbjob(db) -> (section, compose)`, `render_dbjob_blocks(db_type, launcher_class, db_name, db_user, db_password) -> dict`, `--write-ddl`이 `04-dbscheduler-<db>.sql` 렌더 결과 기록)
- Test: `skills/prepare-test-env/selftest.py`, `skills/prepare-test-env/selftest_support/golden_compose.json`

**Interfaces:**
- Consumes: `registry.ADAPTERS`의 `signals`·`ddl()`·`meta()`(Task 4).
- Produces: 산출물 `dbjob: {present, libs: [{lib, version, adapter}], ddl: {strategy, file}, datasource_separate, compose_services: ["dbjob", "dbjob-isolated"], launcher_class}`, `recipes.compose_dbjob`. compose 블록은 spec §6.7 YAML 그대로(PostgreSQL이면 `dbjob-isolated` 생략 + URL `?options=-c%20TimeZone=UTC`).

- [ ] **Step 1: 골든 채취(REQ-403d)** — 변경 전 1·2·3a fixture 각각의 `prepare-test-env --path …` 산출 JSON에서 `recipes`와 서비스 블록을 `golden_compose.json`에 저장한다. 입력은 커밋된 fixture 소스뿐이다(C16).
- [ ] **Step 2: 실패하는 selftest** — (#25) 어댑터 `ddl(dialect, props, migrations)`에는 `src/main/resources/db/migration/**/*.sql`과 Liquibase changelog의 **파일 내용 문자열 목록**을 넘긴다. REQ-327a~c(fixture + PostgreSQL 임시 프로젝트), REQ-328a~d(fixture `--write-ddl` 임시 디렉터리, 앱 마이그레이션 임시 사본, `ddl_files` 목록), REQ-403d(골든 비교 + dbjob 신호 없는 fixture에 `dbjob` 키 없음).
- [ ] **Step 3: 실패 확인** → **Step 4: 구현** → **Step 5: 통과 확인** — 하네스 #7 PASS, `prepare-test-env` 107 + 신규.
- [ ] **Step 6: 커밋** — `feat(prepare-test-env): dbjob compose services, rendered db-scheduler DDL`

---

### Task 13: 계획·분석 스킬 kind 분기 — `plan-tests`, `dependency-map`, `derive-test-data`, `scan-test-assets`

**REQ-IDs:** REQ-364, REQ-365, REQ-366

**Files:**
- Modify(C18 — 파일별 변경점):
  - `skills/plan-tests/cli.py`: `--entry-kind` choices `["http", "batch", "scheduled", "listener"]`에 `"dbjob"` 추가(2085행 근처), 사용법 문자열 갱신, `if args.entry_kind == "dbjob":` 분기 — `--batch-map` 필수, `kind != "db_job"`이면 `parser.error("--entry-kind dbjob 에는 kind 가 db_job 인 batch-map 이 필요합니다 (got %s)")`, `build_dbjob_plan(batch_map, ext_calls) -> list[dict]`
  - `skills/dependency-map/cli.py`: `--entry-kind` choices에 `"dbjob"`(1571행), help 문자열 `batch|runner|scheduled|listener|dbjob`, `kind_label`에 `"dbjob": "[DbJob] DB 스케줄러 잡"`, 시작 메서드 1개 경로는 `listener`와 같은 분기에 `dbjob` 추가
  - `skills/derive-test-data/cli.py`: `_ENTRY_ARG_RE = re.compile(r"^(batch|runner|scheduled|quartz|listener|dbjob)\s+(\S+)$")`(574행), `parse_entry_arg`에 `if kind == "dbjob" and not re.match(r"^[a-z0-9_]+:[\w.:-]+$", name): raise ValueError('--entry 형식: "dbjob <lib>:<id>" (예: dbjob jobrunr:settle-daily)')`, 형식 안내 문자열에 `"dbjob <lib>:<id>"` 추가, `entry_artifact_stem`에 `if kind == "dbjob": lib, jid = name.split(":", 1); return dbjob_file_stem(lib, jid)`, `from common_lib.entry_point import dbjob_file_stem`, 상관 값 안내 함수가 `kind in ("listener", "dbjob")`이면 batch-map `correlation`을 읽도록 확장(REQ-366b, `instance_id`면 `<tid>-<n>`)
  - `skills/scan-test-assets/cli.py`: `_ENTRY_RE`(1600행)에 `dbjob`, `class_name_match = kind in ("scheduled", "quartz", "listener", "dbjob")`, `dbjob` 분기 — `lib, jid = name.split(":", 1)`, 클래스명 패턴 `\b<Pascal(dbjob_file_stem(lib, jid))>DbJobBlackBoxTest\b`(Pascal = kebab 조각의 첫 글자 대문자 연결, 예 `jobrunr:settle-daily` → `JobrunrSettleDailyDbJobBlackBoxTest`), 형식 오류 메시지에 `"dbjob <lib>:<id>"`
- Test: 각 스킬 `selftest.py`

**Interfaces:**
- Produces: 케이스 이름 규칙 spec §6.3 표(`success_<x>`, `failure_<x>`, `noTarget_<x>`, `externalDependencyError_<x>_<ext>`, `dataVariant_<x>_<variant>`, `injectSuccess_<x>`, `injectFailure_<x>`, `serializedDelta_<x>`), `<x>` = batch-map `pascal_name`의 첫 글자 소문자. `generation == "unsupported"`면 케이스 0개 + `note`.

- [ ] **Step 1: 실패하는 selftest** — REQ-364a~h(커밋된 batch-map 사본 `skills/plan-tests/selftest_support/dbjob/*.json` 각각 + 정적 unsupported), REQ-365a(dependency-map이 `NotificationMapper` 도달), REQ-366a·b, 그리고 C18 양성·음성:

```python
check("C18: derive dbjob 양성", parse_entry_arg("dbjob jobrunr:settle-daily"), ("dbjob", "jobrunr:settle-daily"))
check("C18: derive dbjob stem", entry_artifact_stem("dbjob", "jobrunr:settle-daily"), "jobrunr-settle-daily")
for bad in ("dbjob settle-daily", "dbjob Jobrunr:x y", "dbjob :x"):
    try:
        parse_entry_arg(bad); check("C18: derive 음성 %s" % bad, "accepted", "ValueError")
    except ValueError:
        check("C18: derive 음성 %s" % bad, "ValueError", "ValueError")
check("C18: scan 클래스 매칭", _scan_match("dbjob jobrunr:settle-daily", "JobrunrSettleDailyDbJobBlackBoxTest.java"), True)
check("C18: scan 다른 클래스 불일치", _scan_match("dbjob jobrunr:settle-daily", "JobrunrSettleDailyXDbJobBlackBoxTest.java"), False)
_LISTENER_BM = _REPO / "skills/common_lib/selftest_support/entry_point_inputs/message_listener.json"   # #25: Task 0 이 커밋한 사본(gitignore 산출물 비의존)
check("C18: plan-tests 잘못된 kind", _plan_rc(["--entry-kind", "dbjob", "--batch-map", str(_LISTENER_BM)]), 2)
```
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** → **Step 4: 통과 확인** — 하네스 #6·#8 PASS, plan-tests 163·dependency-map 50·derive-test-data 55 이상.
- [ ] **Step 5: 커밋** — `feat(plan): dbjob entry kind for plan-tests, dependency-map, derive-test-data, scan-test-assets`

---

### Task 14: `run-dbjob-tests` (1) — precheck·공유 SUT·준비 게이트·주차·누수·종료 코드·SIGINT·PostgreSQL — opus

**REQ-IDs:** REQ-305b, REQ-305c, REQ-334c, REQ-334c2, REQ-334d, REQ-344, REQ-345, REQ-346, REQ-347a, REQ-347b, REQ-347c, REQ-350a, REQ-350b, REQ-351a, REQ-351b, REQ-354, REQ-355, REQ-356, REQ-399b

**Files:**
- Create: `skills/run-dbjob-tests/cli.py`, `skills/run-dbjob-tests/selftest.py`, `skills/run-dbjob-tests/selftest_support/{fake_docker.py,fake_tests.py}`, `skills/run-dbjob-tests/SKILL.md`
- Test: `skills/run-dbjob-tests/selftest.py`

**Interfaces:**
- Consumes: `shared_sut`(Task 1) 전부, `coverage_tools`, `run_resources`, `startup_probe`, `registry`·`dump`(Task 4).
- Produces:
  - CLI는 spec §6.5 그대로.
  - `load_dbjob_maps(dir) -> list[dict]`, `select_maps(maps, test_classes)`(접미사 `DbJobBlackBoxTest`), `mode_of(m)`, `shared_maps_of(maps)`, `isolated_maps_of(maps)`, `inject_maps_of(maps)`
  - `gate_pending(st, maps, sql_exec) -> list[str]`(미준비 항목 이름: `container`, `started`, `tables:<t>`, `recurring:<id>`, `park:<n>`, `picked:<id>`) — 앱에 있는 라이브러리의 `required_tables`만 본다(Review Focus 5)
  - `park_until_converged(park, count, now, deadline, sleep) -> int`(Python 판 — `DbJobEnv.parkUntilConverged`와 같은 의사코드)
  - 종료 코드는 `shared_sut.exit_code`를 그대로 쓴다(사본 금지, #3)
  - `dbjob_sys_props(...) -> list[str]`(spec §6.5 6.)
  - `run_main(a, project_dir, run_id, st) -> int`, `main()`은 `shared_sut.run_entry`

- [ ] **Step 1: 실패하는 selftest** — "공통 selftest 헬퍼"의 `run-dbjob-tests` 블록을 추가한다. 가짜 docker(3a `fake_docker.py` 복사·확장: `exec -T db mysql|psql` 호출 argv 기록, 시나리오 환경변수로 테이블 존재·recurring 행·unparked 수열·컨테이너 사망 주입):

```python
check("REQ-344b: green 0", _run_scenario("green").rc, 0)
check("REQ-344d: 중단+누수 → 130", _run_scenario("sigint+leak").rc, 130)
check("REQ-344d: 실패+누수 → 1", _run_scenario("fail+leak").rc, 1)
check("REQ-344e: 사망+green → 1", _run_scenario("died+green").rc, 1)
check("REQ-344f: 사망+precheck 실패 → 3", _run_scenario("died+precheck").rc, 3)
check("REQ-344f: 공유 매핑(사본 없음, #3)", rdt.exit_code is __import__("common_lib.shared_sut", fromlist=["exit_code"]).exit_code, True)
check("REQ-351b: SIGTERM 130", _run_scenario("sigterm").rc, 130)
check("REQ-345c: startup.json 없음 exit 3", _run_scenario("no-startup").rc, 3)
check("REQ-399b: startup.json 손상 exit 3", ("--probe-startup 재실행" in _run_scenario("bad-startup").out, _run_scenario("bad-startup").rc), (True, 3))
check("REQ-346a: + 가 CREATE 보다 먼저", _registry_before_create(_run_scenario("green")), True)
check("REQ-346b: 공유 SUT 명령", _shared_cmd(_run_scenario("green"))[:6], ["run", "-d", "--name", "bbtg-ab12-dbjob", "--label", "bbtg.run=ab12"])
check("REQ-347a: 미충족 항목 이름", _gate_missing(_run_scenario("gate-timeout")), ["tables:scheduled_tasks", "recurring:purge-expired", "park:2"])
check("REQ-347a: JobRunr 단독 앱은 scheduled_tasks 미요구 (Review Focus 5)", "tables:scheduled_tasks" in _gate_missing(_run_scenario("jobrunr-only-gate-timeout")), False)
check("REQ-334c: Python park 수렴 [1,0,1,0,0] → 5", rdt.park_until_converged(*_seq([1, 0, 1, 0, 0])), 5)
check("REQ-354c: psql argv(C6 정본)", _psql_argv(_run_scenario("pg")), ["docker", "compose", "-f", "docker/docker-compose.yml", "-p", "bbtgproj", "exec", "-T", "db", "psql",
      "-U", "postgres", "-d", "dbjobdb", "-tA", "-c", "SELECT 1 FROM information_schema.tables WHERE table_name = 'scheduled_tasks'"])
with _registered(fake_v1.FakeV1):
    out = _run_scenario("fake-dry-run").out
    check("REQ-305b: 가짜 템플릿 SQL", "fake_runs" in out, True)
    check("REQ-305c: 실제 라이브러리 문자열 0", [t for t in ("jobrunr", "scheduled_tasks", "db-scheduler.") if t in out], [])
```

  - 공유 SUT 스케줄 합성(REQ-323f, Task 7 리뷰 판정): 외부화 recurring 2개가 모두 `serialized`인 batch-map 세트와 `isolated_instance` 맵 1개를 함께 두고 `check("REQ-323f: 공유 SUT 스케줄 합성", <공유 SUT 명령의 해당 인자>, ["--app.dbs.sync-schedule=FIXED_DELAY|86400s", "--app.dbs.other-schedule=FIXED_DELAY|86400s", "--app.jobs.settle-cron=-"])` — isolated 맵의 기록은 결과에 영향을 주지 않는다.
  나머지 하위 기준(344a·c, 345a·b·d·e, 346c~f, 347b·c, 350a·b, 351a, 354a·b·d~f, 355a·b, 356a)도 각각 3인자 check 1개. 종료 코드 8케이스 표는 Task 1의 `shared_sut.exit_code` check가 정본이다(#3).
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** — 흐름은 spec §6.5 1~9, 공유 SUT는 spec §3.2(run 스키마 `dbj`, 게이트 ①~⑤), 누수는 `leak_scan_base(st, ("dbj",))`, PostgreSQL은 spec §3.2 매트릭스, 종료는 `run_entry`. **공유 SUT 인자 = `merge_sut_args` 출력 + `shared_sut.compose_schedule_overrides`(공유 모드 맵만) 출력 — isolated 맵은 넘기지 않는다**(spec §2.6 합성 규칙: 공유 대상 자신의 `target_value`가 다른 진입점의 `disable_value`를 이긴다). 실행기 소스에는 테이블·상태·프로퍼티 리터럴이 없다(게이트·주차 SQL은 `registry.by_id(m["adapter"]).sql_templates(meta, keep)`).
- [ ] **Step 4: 통과 확인** — `python3 skills/run-dbjob-tests/selftest.py` PASS, lint 0건, 3a selftest 불변.
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #20 가짜 어댑터 케이스(REQ-305b·c)는 같은 프로세스에서 돈다. 헬퍼:

```python
import importlib.util, io, contextlib
sys.path.insert(0, str(_REPO / "skills"))
sys.path.insert(0, str(_REPO / "skills/common_lib/selftest_support/fake_dbjob"))
import fake_v1                                               # noqa: E402
from common_lib.dbjob_adapters import registry               # noqa: E402
_spec = importlib.util.spec_from_file_location("rdt_cli", _SKILL / "cli.py"); rdt = importlib.util.module_from_spec(_spec); _spec.loader.exec_module(rdt)
@contextlib.contextmanager
def _registered(cls):
    registry.register(cls)
    try:
        yield
    finally:
        registry.unregister(cls.id)
def _rdt_inproc(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        try:
            rdt.main(list(args)); rc = 0
        except SystemExit as e:
            rc = e.code if isinstance(e.code, int) else 0
    return rc, out.getvalue()
```

  REQ-305b·c는 `with _registered(fake_v1.FakeV1): rc, out = _rdt_inproc("--project-dir", str(_FAKE_PROJ), "--dry-run", …)`로 검사한다. `cli.main`은 `main(argv=None)`이다.
- #3 종료 코드는 `from common_lib.shared_sut import exit_code`만 쓴다. 이 task에 매핑 사본이나 `rlt_like_exit` 표를 만들지 않는다.
- #4 MySQL 게이트·주차 SQL은 `shared_sut.db_exec_command(base, "mysql", …) + [sql]`(`-N -B -e` 포함)로 실행한다. 가짜 docker는 `mysql … -N -B -e <sql>` argv를 기록하고, check는 마지막 두 인자가 `["-e", <sql>]`인지 본다.
- #22 REQ-334c2·334d Python check: `check("REQ-334c2: Python SQL 오류 [0,E,0,0] → 4", rdt.park_until_converged(*_seq([0, "E", 0, 0])), 4)`, `check("REQ-334d: 시한 초과 park:<n>", _park_timeout_message(_seq([1, 1, 1], deadline_after=2)), "park:1")`(`_seq`는 `"E"`를 만나면 `RuntimeError`를 던지는 count, `deadline_after`회 뒤 now가 deadline을 넘는다).

- [ ] **Step 5: 커밋** — `feat(run-dbjob-tests): precheck, shared SUT + readiness gate + parking, leak scan, exit precedence, PostgreSQL branch`

---

### Task 15: `run-dbjob-tests` (2) — `--probe-startup` + `--build-override`

**REQ-IDs:** REQ-335, REQ-348a, REQ-348b, REQ-348c, REQ-348d, REQ-348e, REQ-348f, REQ-348h, REQ-348i, REQ-348j, REQ-349a, REQ-349b, REQ-349c, REQ-349d

**Files:**
- Modify: `skills/run-dbjob-tests/cli.py`(`run_probe(a, project_dir, run_id) -> int`, `run_build_override(a, project_dir)`, `far_future_for(time_type) -> str|None`)
- Test: `skills/run-dbjob-tests/selftest.py`

**Interfaces:**
- Consumes: `startup_probe.manifest_is_boot_loader/find_app_jar/recommended_allowance/append_registry`, `run_resources.build_override(extra_sources=…)`, 어댑터 `jar_pattern`·`sql_templates`, Task 14의 `park_until_converged`.
- Produces: `.bbtg/artifacts/test-env/dbjob-startup.json`(요구사항 REQ-348b 필드 + `injection_loader_ok`·`injection_override_ok`, #18). 프로브 대상 선택(#19): lib별 `generation == "supported"`(또는 잠정 판정에서 `version.confirmed=false` 외 사유 없음) 진입점 중 batch-map `start_method`의 `"<class>#<method>"` 문자열 정렬 첫 번째. batch-map에 `external_calls`가 있으면 그 수가 최소인 것을 우선하고 동률이면 정렬 순. `--adapter lib=id`이면 그 어댑터로 실측하고 `libs.<lib>.adapter`에 기록.

- [ ] **Step 1: 실패하는 selftest** — 가짜 docker + `fake_jar`(실제 위치 `skills/run-scheduled-job/selftest_support/FakeJar/fake_jar.py` — `sys.path`에 그 디렉터리를 넣고 import). 헬퍼: `_probe(scenario) -> Result(rc, json)`(가짜 docker 시나리오로 `--probe-startup` 서브프로세스 실행 후 `dbjob-startup.json` 로드), `_probe_leftovers(scenario) -> list`(가짜 docker 로그에서 생성됐지만 지워지지 않은 컨테이너·프로젝트·`<base>_probe` 스키마), `_build_override(scenario) -> Result(rc, out, jar)`, `_jar_tf(jar) -> list[str]`(`zipfile.ZipFile(jar).namelist()`):

```python
check("REQ-335a: datetime → 2099", rdt.far_future_for("datetime"), "TIMESTAMP '2099-01-01 00:00:00'")
check("REQ-335b: timestamp → 2037", rdt.far_future_for("timestamp"), "TIMESTAMP '2037-12-31 00:00:00'")
check("REQ-335c: bigint → None", rdt.far_future_for("bigint"), None)
check("REQ-335a: PostgreSQL timestamp 계열 → 2099", (rdt.far_future_for("timestamp with time zone"), rdt.far_future_for("timestamp without time zone")),
      ("TIMESTAMP '2099-01-01 00:00:00'", "TIMESTAMP '2099-01-01 00:00:00'"))
check("REQ-348a: batch-map 없음 exit 3", _probe("no-batch-map").rc, 3)
check("REQ-348c: jar_pattern 버전", _probe("ok").json["libs"]["dbscheduler"]["version"], "16.12.0")
check("REQ-348d: 발화 실패 exit 3 + nudge_ok false", (_probe("nudge-fail").rc, _probe("nudge-fail").json["libs"]["jobrunr"]["nudge_ok"]), (3, False))
check("REQ-348e: 비-Boot jar exit 0", (_probe("non-boot").rc, _probe("non-boot").json["injection_ok"]), (0, False))
for step in ("startup", "grant", "jar", "inject"):
    check("REQ-348h: %s 실패 exit 3" % step, _probe("fail-" + step).rc, 3)
    check("REQ-348i: %s 실패 후 정리 0" % step, _probe_leftovers("fail-" + step), [])
check("REQ-348j: 프로브 SIGINT 130 + 정리", (_probe("sigint").rc, _probe_leftovers("sigint")), (130, []))
if _JDK17:
    names = _jar_tf(_build_override("ok"))
    check("REQ-349a: 클래스 목록", {"io/bbtg/override/BbtgOverrideConfig.class", "io/bbtg/override/NoopTaskScheduler.class",
                                    "io/bbtg/override/InvokeRunner.class", "io/bbtg/override/DbJobInvokeRunner.class"} <= set(names), True)
    check("REQ-349b: 3a 소스 포함", "io/bbtg/override/ListenerIsolationConfig.class" in names, True)
    check("REQ-349c: db-scheduler jar 없이 컴파일", _build_override("no-dbs-on-classpath").rc, 0)
    r = _build_override("javac-fail")
    check("REQ-349d: javac 실패 exit 3 + 로그 tail", (r.rc, "error:" in r.out), (3, True))
else:
    skip("REQ-349a~d", "JDK 17 없음 — 완료 판정 실행에서는 SKIP 금지(REQ-395)")
```

  REQ-348b·f는 `ok` 시나리오의 필드 집합과 잔존 0으로 검사한다.
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** → **Step 4: 통과 확인**(JDK17, SKIP 0).
**사전 점검 판정(이 task 적용, 앞 서술보다 우선)**
- #18 프로브는 `injection_loader_ok`(MANIFEST가 Boot 로더 레이아웃인지)와 `injection_override_ok`(⑤ `dbjob-isolated` 기동 exit 0)를 따로 기록한다. `injection_ok = injection_loader_ok ∧ injection_override_ok`. check: `check("REQ-348b/#18: loader·override 필드", {k: _probe("ok").json[k] for k in ("injection_loader_ok", "injection_override_ok")}, {"injection_loader_ok": True, "injection_override_ok": True})`, 비-Boot jar → `injection_loader_ok=False`, ⑤ 실패 → `injection_override_ok=False`.
- #19 프로브 대상 선택 규칙은 Produces의 정렬 규칙이다. check: 같은 lib에 진입점 2개(정렬 순 A < B, `external_calls` 없음)인 batch-map 디렉터리에서 선택이 A인지 본다.

- [ ] **Step 5: 커밋** — `feat(run-dbjob-tests): --probe-startup (versions, time type, nudge fire, json binding) and --build-override`

---

### Task 16: 지시서 `generate-dbjob-tests/SKILL.md` + 어댑터 추가 가이드 + 라우팅 + `generate-tests` 헬퍼 안내

**REQ-IDs:** REQ-308, REQ-343d, REQ-367, REQ-368

**Files:**
- Create: `skills/generate-dbjob-tests/SKILL.md`, `docs/dbjob-adapters.md`
- Modify: `commands/create.md`, `commands/run.md`, `skills/generate-tests/SKILL.md`, `skills/run-dbjob-tests/SKILL.md`(Task 14 초안 보강)

**Interfaces:**
- Consumes: spec §4.4(가이드 원문), §7(D0~D6), §6.8(라우팅).
- Produces(E2E-D16이 grep하는 정확한 문자열):
  - SKILL.md 절 제목 `## 어댑터 추가 가이드`, 범위 문장 "같은 모양의 버전 변화(테이블·컬럼·상태 이름, 프로퍼티 키, 스케줄 문법, 기본값)는 어댑터 파일만 추가한다. 새 트리거 의미론은 계약 확장이다."
  - Pre-Step 순서 문장 "prepare-test-env → inspect-batch --list + 잠정 --dbjob → 패키징 → run-dbjob-tests --build-override → run-dbjob-tests --probe-startup → inspect-batch --dbjob 재판정"
  - "진입점들의 `adapter_java_class`에 해당하는 어댑터만 복사한다", "`pending_choice`… 무응답이면 `serialized`", "`generation: unsupported` 진입점은 사유만 보고한다"
  - `commands/create.md` 판정표 행 "등재 kind가 `db_job`만 → `generate-dbjob-tests`"와 "배치 → 스케줄 → 리스너 → db_job"
  - `commands/run.md` "`*DbJobBlackBoxTest` → `run-dbjob-tests`", "`run-batch-job` → `run-scheduled-job` → `run-listener-tests` → `run-dbjob-tests`", "dbjob `--build-override`를 마지막에"
  - `generate-tests/SKILL.md` 한 줄: "find-external-calls가 `JobScheduler.enqueue`/`BackgroundJob.enqueue`를 찾으면 `generate-dbjob-tests/templates/DbJobEnv.java`의 `awaitJobsDone` 헬퍼를 복사해 쓴다(서버 활성화는 사용자 compose 설정)."
- SKILL.md 지시 단계 본문에는 어댑터 값(테이블·상태·프로퍼티 키·kind)을 쓰지 않는다(lint 대상) — 예시는 ```text 펜스 블록에만 둔다(lint가 이 블록만 마스킹한다).

- [ ] **Step 1**: 문서 작성. **Step 2**: `python3 skills/common_lib/selftest.py`의 lint 0건, `python3 tests/e2e/dbjob/run_e2e.py --case E2E-D16`에서 REQ-308·343d·367·368 단언 PASS(README·버전 단언은 Task 18까지 red). **Step 3: 커밋** — `docs(dbjob): generate-dbjob-tests SKILL with adapter guide, routing, generate-tests helper note`

---

### Task 17: 고정 산출물 + Docker E2E D1~D15 green + `examples/dbjob/`

**REQ-IDs:** REQ-316d(런타임), REQ-319e, REQ-330d, REQ-331f, REQ-333e, REQ-336d, REQ-337d, REQ-337f, REQ-341d, REQ-341f, REQ-341g(실 SUT), REQ-343c, REQ-346(런타임), REQ-347d, REQ-348g, REQ-349(런타임), REQ-350c, REQ-351c, REQ-369, REQ-371, REQ-372, REQ-373, REQ-374, REQ-375, REQ-376, REQ-377, REQ-378, REQ-380, REQ-386(첫 측정), REQ-404e, (E2E-D9①·D10·D11의 REQ-306d·307·313·321·322·326a)

**Files:**
- Create: `examples/dbjob/`(fixture 위에 지시서를 실제로 수행한 산출물: `docker/`(compose, Dockerfile, init-db, bbtg-override/override.jar), `src/test/java/com/example/dbjob/blackbox/*DbJobBlackBoxTest.java` + 지원 클래스, `src/test/resources/{sql,wiremock}/*`, `.bbtg/artifacts/{batch-map,test-env,test-plan}`, `README.md`) — `.gitignore`가 `.bbtg`를 막지 않도록 `examples/dbjob/.gitignore`에 `!.bbtg` 예외(3a 교훈 5)
- Create: diagnostic 테스트 4종을 `examples/dbjob/src/test/java/com/example/dbjob/blackbox/diagnostic/`(G3 — 검증 선택자에서 제외되는 위치)에 Task 3 명세 그대로: `HeartbeatFirstRunDiagnosticTest`, `GuardDiagnosticTest`, `LeakSchemaDiagnosticTest`, `SigintMarkerDiagnosticTest`
- Create: `examples/dbjob/src/test/resources/junit-platform.properties`(G1 값)
- Modify: `tests/e2e/dbjob/run_e2e.py`(실측 중 드러난 출력 형식 보정만 — 단언 약화 금지)

**Interfaces:**
- Consumes: 전 task 산출물.
- Produces: E2E-D1~D15 PASS 로그, 케이스별 소요 시간, `dbjob-startup.json` 실측값, heartbeat 실측 차이, D5 중첩 쌍 수.

- [ ] **Step 1**: `generate-dbjob-tests` 지시서를 fixture 복사본에 수행해 산출물을 만들고 `examples/dbjob/`로 고정한다(D0~D6, LLM 단계). 생성 테스트가 DB1~DB7을 통과해야 한다.
- [ ] **Step 2**: `run_e2e.py --case E2E-D2` 중 D2a(프로브)만 먼저 → PASS(REQ-348g, 341g). 실패하면 `systematic-debugging`으로 재현 selftest부터 만든다.
- [ ] **Step 3**: 케이스를 하나씩: D1 → D11 → D9① → D3(+D15) → D4 → D5 → D6 → D7 → D8 → D9② → D10 → D14 → D12 → D13 → D2b. 근거: 정적·프로브를 먼저 굳히고, JobRunr·db-scheduler 기본 경로(D3·D4)에서 트리거·완료·주차를 확인한 뒤 공유 경로(D5·D6), 주입(D7), 직렬(D8), 가드·실패 경로, 정리, 마지막으로 머지 판정(D2b). **실측 대상 확인**: JobRunr nudge가 `version` 불변으로 실행되는지(D3), `FailedState` 마커(D3), interval 첫 실행(D3 heartbeat). 어긋나면 어댑터만 고치고 요구사항명세 변경 이력에 기록한다.
- [ ] **Step 4**: `--all` 1회 실행 → 통과 기준은 **D1~D15 green**이다. D16은 README·버전 단언이 Task 18 전까지 red여도 된다(C14). 소요 시간·케이스별 실측을 기록(REQ-386, 1500초 초과 시 상한 2400초 안에서 1회 개정 + 변경 이력). 세션 RUN_ID 범위 누수 0 확인.
- [ ] **Step 5: 커밋** — `test(dbjob): frozen artifacts and Docker E2E D1-D15 green`

---

### Task 18: 문서·버전·CI + 최종 회귀 게이트 + 매트릭스 100%

**REQ-IDs:** REQ-352d, REQ-370, REQ-381, REQ-382, REQ-383, REQ-384, REQ-385, REQ-386(최종), REQ-395, (매트릭스 전체 상태 갱신)

**Files:**
- Modify: `README.md`, `README.en.md`(spec §11: 29개 = 오케스트레이션 6·분석·실행·운영 20·부하 3, 설치 목록에 `generate-dbjob-tests`·`run-dbjob-tests`, 라우팅·사전 준비, 지원 라이브러리·버전 표, 격리 모드 표, "bbtg 빈 4개" 그레이박스 한계 문단, 구조 트리, 스킬 표 2행, fixture 표 1행, `examples/dbjob/`, 변경 사항 1.5.0), `.claude-plugin/plugin.json`(`"version": "1.5.0"`, keywords `jobrunr`, `db-scheduler`), `.github/workflows/ci.yml`(주석 "fixture 70케이스 + 스킬 selftest 21스위트"), `tests/e2e/dbjob/README.md`
- Modify: `tests/e2e/batch/run_e2e.py`(E2E-B8·docs_check), `tests/e2e/scheduled/run_e2e.py`(E2E-S11·S12·docs_check), `tests/e2e/listener/run_e2e.py`(docs_check) 기대값 → `1.5.0`, 70/70, 21/21(REQ-370e)
- Modify: `docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md`(매트릭스 🟢 + Coverage 근거)

- [ ] **Step 1**: README KO/EN·plugin·CI 주석 반영 → `run_e2e.py --case E2E-D16` 전 단언 PASS.
- [ ] **Step 2: 빠른 회귀** — JDK17로 `python3 tests/e2e/dbjob/run_e2e.py --regression`(D17: `java -version`, `run_tests` 70/70 → `run_selftests` 21/21 + `common_lib`·`generate-dbjob-tests`·`run-dbjob-tests` SKIP 0(C15) + `lint.missing_targets == []`(L5), tree-sitter 없는 venv 21/21, compileall, 커밋 순서 검사, 3a·2차·1차 부분집합).
- [ ] **Step 3: 정본 회귀 게이트(직렬, 각각 소요 시간 기록)** — `python3 tests/e2e/listener/run_e2e.py --all`(REQ-382) → `python3 tests/e2e/scheduled/run_e2e.py --all`(REQ-383) → `python3 tests/e2e/batch/run_e2e.py --all`(REQ-384) → `python3 tests/e2e/dbjob/run_e2e.py --all`(최종 REQ-386). 동시에 돌리지 않는다.
- [ ] **Step 4: 누수 0(REQ-385)** — 위 실행들이 기록한 RUN_ID 집합과 compose 프로젝트에 대해 컨테이너·프로젝트·스키마 0.
- [ ] **Step 5: 매트릭스** — 행을 실제 통과 테스트명과 대조(`grep -rn "REQ-3[0-9][0-9]\|REQ-40[0-5]" skills tests`)한 뒤 🟢로 바꾸고 Coverage 줄에 근거(수치·RUN_ID·소요 시간)를 적는다. 대상 96/96이 아니면 완료가 아니다.
- [ ] **Step 6: 커밋** — `docs: dbjob support README, plugin 1.5.0, CI notes; requirements matrix 96/96`

---

## Self-Review

1. **spec 커버리지**
   - §1.2 결정·R1~R6: Task 4·7(능력값·재트리거 불가), Task 4(R2 리터럴), Task 7(R3 `trigger.mode`), Task 7·11(R4 락), Task 1·14(R5 `dbj`), Task 4·7(R6 오버라이드)
   - §2.1~2.7: Task 4·5(SQL), Task 9(트리거·완료·주차·가드·사후 검사), Task 10(주입), Task 7(오버라이드·동거), Task 15(프로브)
   - §3.1~3.4: Task 7(판정), Task 14(공유 SUT·방언 매트릭스), Task 9(인스턴스), Task 11(락)
   - §4.1~4.5: Task 4·5(계약·parity·fake·lint), Task 6(버전 결정·select), Task 16(가이드)
   - §5: Task 0·13
   - §6.1~6.10: Task 6·7(6.1·6.2), Task 9·10(6.3), Task 9(6.4), Task 14·15(6.5), Task 11(6.6), Task 12(6.7), Task 16(6.8), Task 13(6.9), Task 1(6.10)
   - §7: Task 16·17. §8: Task 2(`dbjob-valid`)·17. §9: 각 task 오류 경로 check(Task 9·10·14·15). §10: Task 2·3·17·18. §11: Task 16·18
   빈 곳은 없다.
2. **요구사항 커버리지(대상 96)** — task 헤더 REQ-IDs 합집합을 스크립트로 대조해 96/96 매핑을 확인했다(누락 0, 2026-10-20 Task 7 리뷰로 REQ-405 추가). 구현 중에는 Task 18 Step 5가 매트릭스를 실제 통과 테스트명과 다시 대조한다(L3):
   - 301~310: T4(301·303·305a0·309·310), T5(302), T7(304·305a), T9(305d), T14(305b·c), T6(306·307), T16(308)
   - 311~326: T6(311~316), T7(317~326), T2(311a·312a·314a·b 하네스 red)
   - 327~328: T12(327·328a~d), T8(328e)
   - 329~343: T9(329~334·336·337·342·343a·b), T15(335), T8(338~340), T10(341a·b·c·e·g·h), T17(341d·f·g, 343c), T16(343d)
   - 344~356: T14(344~347c·350a·b·351a·b·354~356), T15(348·349), T17(347d·350c·351c), T1(352a·b·c·e·353), T18(352d)
   - 357~366: T11(357~363), T13(364~366)
   - 367~386: T16(367·368), T17(369·371~378·380), T18(370·381~386)
   - 395~404: T18(395), T3(396), T9(397·401·402·404a~c), T10(398), T6(399a·400), T14(399b), T0·T8·T11·T12(403a·b·c·d), T7(404d·405), T17(404e)
   고아 REQ 없음(스크립트 대조 결과). 🔵 REQ-387~394는 task가 없다.
3. **타입 일관성** — `Capabilities` 필드명(Python snake_case ↔ Java camelCase)은 `to_json()` 키가 snake_case이고 Java 직렬화기가 같은 snake_case 키를 쓴다(Task 5 parity가 검사). `sql_templates(meta, keep)`(Python) ↔ `sqlTemplates(Meta, List<String>)`(Java) 키 집합 동일. `park_until_converged`(Python) ↔ `parkUntilConverged`(Java) 같은 의사코드·같은 기대값(5회). `InvokeLauncher.Spec`은 Task 8 정의, Task 9 `invoke`가 소비. `shared_sut` 이름은 Task 1 정의, Task 14 소비. `REASON_PREFIXES`는 Task 7 정의, Global Constraints와 같다.
4. **Review Focus** 5건의 고정 테스트: `REQ-301d`(ops. 접두, Task 4), `REQ-315b`(기본값, Task 6), `REQ-337a` zone 케이스(Task 9), `REQ-314c` kebab(Task 0), `REQ-347a` JobRunr 단독(Task 14).

## Execution Handoff

Plan complete and saved to `docs/superpowers/plans/2026-10-19-dbjob-blackbox-support.md`. 실행 방식은 사용자 위임("추천·권장으로 진행")에 따라 **Subagent-driven**(superpowers:subagent-driven-development)을 권장한다. 근거: 19개 task가 어댑터 계약·batch-map 스키마·`shared_sut` API를 공유하고, 잘못 배포된 주차·완료 판정은 부정 테스트를 조용히 통과시키므로 task마다 리뷰 게이트가 필요하다. 구현자는 `general-purpose`(Task 1·4·7·9·14는 opus), 리뷰어는 `pr-review-toolkit:code-reviewer`(spec 준수 → 품질 순).

## 부록 A. 생성 산출물 매니페스트와 sys prop 표 (단일 정본)

### A.1 테스트 패키지로 복사되는 지원 클래스

| 파일 | 출처 | 비고 |
|---|---|---|
| `BatchLauncher.java`, `Db.java` | 1차 `generate-batch-tests/templates` | `nextTid`, `redact` |
| `SchemaDb.java`, `TestSchema.java`, `MiniJson.java`, `WireMockStubs.java`, `CronEval.java`, `InvokeLauncher.java` | 2차 `generate-scheduled-tests/templates`(Task 8 변경 포함) | 스키마, batch-map 파싱, 가드, 주입 실행 |
| `DbJobEnv.java`, `DbJobAdapter.java`, `JavaSerial.java` | 3b `generate-dbjob-tests/templates` | 신설 |
| `JobRunr9Adapter.java` / `DbScheduler16Adapter.java` | 3b | batch-map `adapter_java_class`에 해당하는 것만 |

오버라이드 jar(`docker/bbtg-override/override.jar`): 2차 `io.bbtg.override.{BbtgOverrideConfig, NoopTaskScheduler, InvokeRunner}`(+ Quartz가 있으면 `QuartzTriggerRunner`) + 3b `DbJobInvokeRunner`(+ 3a 소스가 있으면 `ListenerIsolationConfig`). 주입 컨텍스트 빈 4개는 요구사항 REQ-341h.

### A.2 sys prop

| 키 | 설정 주체 | 소비자 | 기본값 |
|---|---|---|---|
| `test.dbjob.batch-map-dir` | run-dbjob-tests | DbJobEnv | `.bbtg/artifacts/batch-map` |
| `test.dbjob.shared.db-url` | run-dbjob-tests | DbJobEnv.sharedDb | — (없으면 AssertionError) |
| `test.dbjob.shared.container` | run-dbjob-tests | 진단 메시지 | — |
| `test.dbjob.service` | run-dbjob-tests | DbJobEnv.startInstance | `dbjob` |
| `test.dbjob.inject-service` | run-dbjob-tests | DbJobEnv.invoke | `dbjob-isolated` |
| `test.dbjob.startup-allowance` | run-dbjob-tests(프로브 값) | DbJobEnv(리터럴과 큰 값) | 0 |
| `test.dbjob.launcher-class` | run-dbjob-tests | DbJobEnv.invoke | 프로브 값 |
| `test.db.url` | run-dbjob-tests | 1차 Db | run 스키마(공유) / `--db-url` |
| `test.schema.*`, `test.db.admin.*` | 2차와 동일 | TestSchema | 2차 부록 A.2 |
| `test.batch.*` | 1차와 동일 | BatchLauncher·run record | 1차 |

## 부록 B. 3-벤더 리뷰 반영 내역 (plan, 1라운드 — 2026-10-19)

GPT(kiro gpt-5.6-terra), Gemini 슬롯(kiro glm-5), Claude Sonnet. 전 건 수용.

| 지적 | 판정 | 반영 |
|---|---|---|
| G1 JUnit 병렬 설정 | 반영 | Global Constraints 값, Task 2 fixture·Task 17 examples 파일, Task 3 D5 사전 단언 |
| G2 run record 쓰기 | 반영 | Global Constraints 상태 규칙, Task 9 구현·selftest(순서·TIMEOUT·tid 교체), Task 3 D5·D8이 이 실행의 record만 선택 |
| G3 diagnostic 분리 | 반영 | `blackbox/diagnostic/` 패키지, Task 3 선택자 `blackbox_tests()` + self-check, Task 17 위치 |
| G4 스케줄별 연산 | 반영 | `startup_fires_immediately(schedule)`·`trigger_steps(kind, schedule)`(Py·Java·parity `startup:` 줄·fake), Task 7 같은 어댑터의 즉시/비즉시 스케줄 테스트. 요구사항 REQ-301a 멤버 목록 동기화 |
| L1 FIXTURES 메타 블록 | 반영 | Task 2 코드 블록 + 키 확인 절차 |
| L2 INFRA_DDL_MARKERS | 반영 | Task 8 "기존 세 항목 유지 + 덧붙임" |
| L3 자기검토 문구 | 반영 | 검증 진술(스크립트 대조) + 구현 중 매트릭스 재대조 |
| L4 Task 0 수 표현 | 반영 | "기준 137 + 신규 check" |
| L5 lint 미존재 파일 | 반영 | `missing_targets`, 건너뜀 명시, Task 18에서 0 요구 |
| C1 시각 회피 예시 | 반영 | self-check 03:30 일요일(W < 1800 ≤ 2400)로 abort, 요구사항 REQ-396c 문구 동기화 |
| C2 `--skill` 단일 값 | 반영 | Global Constraints, Task 8 스위트별 호출(다른 task에는 반복 `--skill` 없음 — 감사함) |
| C3 3인자 check·헬퍼 | 반영 | "공통 selftest 헬퍼" 절, 모든 snippet 3인자, 골든 부재 시 커밋된 입력 사용 |
| C4 레지스트리 원소 타입 | 반영 | 클래스로 통일, 시그니처 일괄 |
| C5 완료 열거 이름 | 반영 | `DONE_OK/DONE_ERR/PENDING/GONE`, lint 양성 check. spec §4.2·요구사항 REQ-331~333 동기화 |
| C6 psql argv | 반영 | `-tA`,`-c` 분리, Task 1 정본 단위 check, Task 14·요구사항 REQ-354c·spec §3.2 동기화 |
| C7 `dbjob-startup.json` 제외 | 반영 | Task 6 `detect_sched._isolation` + check(다른 스킬에 같은 목록 없음 확인) |
| C8 DDL 출처 | 반영 | URL 2개 HTTP 200·sha256 기록, upstream 원문 커밋 + 해시 check |
| C9 REQ-315c 이동 | 반영 | Task 7 |
| C10 REQ-338c·340 소유 | 반영 | 338c → Task 9, 340 소유 = generate-scheduled-tests(요구사항 부록 B·매트릭스 동기화) |
| C11 `override` 하위 사유 | 반영 | `injection_sub_reason()`, 하위 사유별 selftest |
| C12 정적 소스 추가 | 반영 | `persistent-coexist/`, `zone-seoul/` |
| C13 발췌 컴파일·D1 구체화 | 반영 | Task 9 Step 5, Task 11 Step 5, Task 3 D1 ①~④ |
| C14 D2a/D2b id·사전 조건·Task 17 기준 | 반영 | `--case` id 목록, D2b 선행 exec 확인, Task 17 Step 4 = D1~D15 |
| C15 SKIP 0 범위·classpath | 반영 | D17·Task 18 세 스위트 SKIP 0(요구사항 REQ-395b 동기화), Task 9·10 `mvn dependency:build-classpath` |
| C16 골든 입력 | 반영 | 커밋된 입력 사본, CI `compat-py39` 동작 명시 |
| C17 외부 루프 명세 선행 | 반영 | Task 3 diagnostic 명세·핵심 단언, Global Constraints 산출 시점 |
| C18 Task 13 변경점 | 반영 | 파일별 정규식·형식·stem·접미사 + 양성/음성 check |
| C19 `shared_sut` 인터페이스 | 반영 | `show_databases=None`, `registered_schemas`, `SharedState` 필드 |

## 부록 C. 사전 점검 판정 반영 (SDD preflight, 2026-10-19)

출처: `.superpowers/sdd/2026-10-19-dbjob-blackbox-support/preflight-scan.md` §5. 컨트롤러 판정: #1~#27 수용, #28 기각.

| # | 판정 | 반영 위치 |
|---|---|---|
| 1 | T0 헬퍼 `import re`·평문 `json`, `_javac_major` 1회 실행·예외 좁힘 | 공통 selftest 헬퍼 절 |
| 2 | 레지스트리 DROP은 `shared_sut.teardown` 중단 경로, 3a 훅은 `cleanup_registered_brokers` | Task 1 판정 블록 |
| 3 | `run_entry` 규약 `main_fn(st)`, `shared_sut.exit_code` 단일 정본 | Task 1 판정 블록(8케이스), Task 14 인터페이스·check·블록 |
| 4 | `db_exec_command` mysql = `… + [db, "-N", "-B", "-e"]` | Task 1 인터페이스·블록, Task 14 블록 |
| 5 | 하네스 블록을 리스너 형식(`skills: []`, dict `pre_cases`, `(output, fixture)`)으로 | Task 2 코드 블록 |
| 6 | 하네스 #9 = `dbjob-valid` 3파일 × 자기 batch-map | Task 2 코드 블록, Task 11 Step 5 |
| 7 | D1 기대 집합 = `generation == supported`(8개), heartbeat `target_reexec` 단언 | Task 3 D1·블록, 요구사항 REQ-369a |
| 8 | run record 선택 = 실행 전 스냅샷 제외 + `args` 이름, 필드 `ended_at` | Task 3 D5·D8·블록 |
| 9 | STARTED 기록 `ended = started`, `BatchLauncher` 불변 | Task 9 블록 |
| 10 | `meta.column_flags`, priority 변형 parity, `metaFrom` 빈 맵 | Task 4·5 블록 |
| 11 | `canonicalLines` 4인자 | Task 5 인터페이스·블록 |
| 12 | `sqlTemplates` 맵 방식 채택, spec §4.1·§4.2 동기화 | spec §4.1 행·§4.2 코드 블록, Task 5 블록 |
| 13 | 진단 문구용 `hints()` | Task 5 인터페이스·블록, Task 9 블록 |
| 14 | `trigger.schedule.effective` 기록·사용 | Task 7·9 블록, spec §6.1 |
| 15 | `STARTUP_REQUIRED`, REQ-306d 완전 파일 | Task 6 블록 |
| 16 | `inspect-batch` `main(argv=None)`, `_dbjob(inproc=)` | Task 6·7 블록 |
| 17 | `fake_dbjob` application.yml·pom.xml, `fake_v3` | Task 4 Files·블록, Task 7 블록 |
| 18 | `injection_loader_ok`·`injection_override_ok` 필드 | Task 2 fixture json, Task 6·7·15 블록, 요구사항 REQ-348b, spec §2.7 ⑤ |
| 19 | 프로브 대상 선택 규칙 | Task 15 Produces·블록 |
| 20 | 실행기 가짜 어댑터 케이스 in-process | Task 14 블록 |
| 21 | `trigger_step=`/`post_step=` 분리, `main` 모드 전체 목록 | Task 9 블록·check |
| 22 | REQ-334b(Py·Java), 334c2·d(Python) check | Task 4·9·14 블록 |
| 23 | 빈 이름 실측 고정(구현 전) | Task 10 블록·check, 요구사항 REQ-341h, spec §2.3 |
| 24 | `InvokeLauncher --parse-invoke`, `TestSchema --infra` 진입점 | Task 8 블록 |
| 25 | `_LISTENER_BM` = Task 0 커밋 사본, `migrations` = SQL 텍스트 목록 | Task 13 check, Task 4·12 블록 |
| 26 | 요구사항 부록 B REQ-404d → inspect-batch, 부록 C 주석 = 세 스위트 SKIP 0, spec §2.3 근거 서술 | 요구사항 부록 B·C, spec §2.3 |
| 27 | D17 `missing_targets`, T4 Step 0 순서·헤더, T1 Step 7 위임 표기 | Task 3 D17·블록, Task 4 헤더·Step 순서, Task 1 Step 7 |
| 28 | E2E 헬퍼 공용 모듈화 | **기각** — 1·2·3a E2E와 같은 자기완결 관례 유지(Global Constraints) |
