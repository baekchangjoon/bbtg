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
**요구사항명세:** `docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md` (REQ-301~404, 대상 95)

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
- **이중 루프**: 하네스 10케이스(Task 2)와 E2E D1~D17(Task 3)은 기능보다 먼저 red로 작성하고, 기능이 들어올 때까지 약화하지 않는다. 출력 형식 가정이 틀렸을 때만 매칭을 고치고, 동작이 틀리면 제품 코드를 재현 테스트와 함께 고친다.
- **테스트 의존 정책**: 생성기는 빌드 파일을 자동 수정하지 않는다. fixture `pom.xml`은 test 의존을 미리 가진다.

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

- [ ] **Step 1: 골든 채취(REQ-403a)** — 변경 전에 1·2·3a fixture batch-map(하네스가 만든 `tests/springboot-*/.bbtg/artifacts/batch-map/*.json`)마다 `[(s.class_fqn, s.method_name, s.role) for s in load_batch_map(p).start_methods]`를 `skills/common_lib/selftest_support/entry_point_golden.json`에 저장하는 일회성 스크립트를 scratchpad에서 실행한다(`python3 tests/run_tests.py`를 먼저 돌려 batch-map을 만든다). 결과 파일을 커밋 대상에 넣는다.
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
          [(s.class_fqn, s.method_name, s.role) for s in _ep.start_methods] == [("com.example.dbjob.service.NotifyService", "notify", "dbjob")])
    check("REQ-314c: 저장된 file_stem 사용", _ep.file_stem() == "dbscheduler-notify-user")
check("REQ-314c: dbjob_file_stem kebab", dbjob_file_stem("jobrunr", "Settle.Daily:v2") == "jobrunr-settle-daily-v2")
_golden = _json.loads((_HERE / "selftest_support" / "entry_point_golden.json").read_text(encoding="utf-8"))
for _path, _want in _golden.items():
    _got = [[s.class_fqn, s.method_name, s.role] for s in load_batch_map(_REPO / _path).start_methods]
    check("REQ-403a: 기존 kind 불변 %s" % _path, _got == _want)
```

  (골든 경로는 저장소 상대 경로이고, 파일이 없으면 — 하네스 전 — 그 케이스는 SKIP을 표시한다. 완료 판정 실행은 Global Constraints의 순서를 따르므로 SKIP되지 않는다.)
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

- [ ] **Step 5: 통과 확인** — `python3 tests/run_tests.py && python3 skills/common_lib/selftest.py` 전부 PASS, 기존 check 수 137 이상.
- [ ] **Step 6: 커밋** — `feat(common_lib): db_job entry kind`

---

### Task 1: `shared_sut.py` 추출 (별도 선행 커밋, 3a 불변) — opus

**REQ-IDs:** REQ-352a, REQ-352b, REQ-352c, REQ-352e, REQ-353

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
  - `class SharedState`(spec §6.10 필드)
  - `fail(msg, code=3)`, `interrupt_once(signum, frame)`, `run_cmd(cmd, cwd=None, timeout=300, input_text=None)`, `container_state(name)`, `logs_tail(name, n=LOG_TAIL)`, `diagnostic_lines(text, limit=200)`, `run_tests_interruptible(cmd, cwd, timeout, st)`, `step(label, fn, *a, **kw)`
  - `up_base_services(st, present: list, label: str)`, `create_run_schema(st, schema: str, db_user: str, ddl_files: list)`, `start_shared(st, cmd: list)`, `report_shared_exit(st)`, `stop_shared(st, drop_schema: bool)`
  - `merge_coverage(st, out_dir, server_dir, cli_jar, base_package, include_previous) -> int`(EXIT_OK/EXIT_TESTS)
  - `schema_sys_props(...)`, `ddl_files_for(maps, project_dir, cdir)`
  - `leak_scan_base(st, shared_suffixes: tuple) -> list[str]`
  - `teardown(st, hooks: dict)` — 키 `before_stop`, `interrupt_cleanup`, `normal_cleanup`, `extra_leaks`, `ok_message`(모두 선택, `callable(st)`)
  - `run_entry(main_fn, st, hooks) -> NoReturn` — 3a `main`의 try/except/finally·종료 코드 매핑(우선순위 130 > 3·1 > 4, 사망 0→1)
  - `db_exec_command(base: list, dialect: str, admin_user: str, admin_password: str, db: str) -> list` — mysql은 2차 `mysql_command`, postgresql은 `base + ["exec", "-T", "db", "psql", "-U", admin_user, "-d", db, "-tA", "-c"]`(Task 14가 SQL 인자를 붙인다)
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
check("REQ-353a: dbj 발견", "schema:orderdb_Tab12dbj" in _leak(["orderdb_Tab12dbj"], [], ("dbj",)))
check("REQ-353b: shr 발견(3a 불변)", "schema:orderdb_Tab12shr" in _leak(["orderdb_Tab12shr"], [], ("shr",)))
check("REQ-353c: 다른 run-id·접두 겹침 무시",
      _leak(["orderdb_Tzz99dbj", "orderdb_Tab12dbjx", "orderdb_Tzz99shr"], [], ("dbj", "shr")) == [])
check("REQ-353d: 레지스트리 잔존 DROP 대상", _ss.registered_schemas(_tmp_registry(["+orderdb_Tab12dbj"])) == {"orderdb_Tab12dbj"})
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
- [ ] **Step 5: 회귀 확인** — `python3 tests/run_tests.py`(60/60) → `python3 tests/run_selftests.py`(19/19, run-listener-tests 102 + 신규 동일성 check, common_lib 137 + 신규). 이어서 Docker로 3a E2E 부분집합: `python3 tests/e2e/listener/run_e2e.py --case E2E-L1 --case E2E-L3 --case E2E-L12 --case E2E-L13 --case E2E-L19`(REQ-352d의 사전 확인 — 최종 판정은 Task 18). 실패하면 추출이 동작을 바꾼 것이다 — 이동 diff를 대조해 고친다.
- [ ] **Step 6: 커밋(단독)** — `refactor(common_lib): extract broker-agnostic shared SUT lifecycle to shared_sut.py` — 본문에 Step 1·5의 수치를 적는다. **이 커밋은 `skills/run-dbjob-tests/`를 포함하지 않는다**(REQ-352e).
- [ ] **Step 7: 커밋 순서 검사 스크립트(REQ-352e)** — `tests/e2e/dbjob/run_e2e.py`의 `--regression`이 쓰는 함수 `check_extract_first()`를 Task 3에서 작성한다. 내용: `git log --diff-filter=A --format=%H --reverse -- skills/common_lib/shared_sut.py`의 첫 커밋이 `git log --diff-filter=A --format=%H --reverse -- skills/run-dbjob-tests/cli.py`의 첫 커밋의 조상(`git merge-base --is-ancestor`)인지 본다.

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
 "injection_ok": true, "injection_json_ok": true, "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib",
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

DB fixture:
- `dbjob-valid/`: spec §8 발췌 3종을 컴파일 가능한 클래스로(REQ-369d). `DbschedulerSendMailDbJobBlackBoxTest`는 spec §8의 `Files.readString(Path.of("src/test/resources/wiremock/dbscheduler-send-mail-ok.json")).replace("${TID}", tid)`를 그대로 쓴다.
- `dbjob-invalid/BadDbJobBlackBoxTest.java`: DB1(`import com.example.dbjob.mail.MailRequest;`), DB2(완료 결과 단언 없음), DB3(장벽 없는 `assertEquals(0, …)`), DB4(트리거 뒤 setup), DB5(`table:NOTIFICATION` 락 없음), DB6(`"SELECT … FROM scheduled_tasks"` 리터럴), DB7(`Duration.ofSeconds(TIMEOUT)` 상수) 위반을 각 1개 이상.

하네스(`tests/run_tests.py`): `FIXTURES["springboot-dbjob"]` 블록과 `_chk_d_*` 10개. 케이스 id·명령·단언은 요구사항명세 부록 A가 정본이다. #2·#5는 pre_case가 `.bbtg-fixture/dbjob-startup.json`을 `.bbtg/artifacts/test-env/`로 복사한다.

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
- Produces: `--case E2E-Dn`(반복), `--all`(D1~D16), `--regression`(D17), `--self-check`(REQ-396), `--keep`. 세션 RUN_ID 집합을 `SESSION_RUN_IDS`에 모으고, 만든 compose 프로젝트를 `SESSION_PROJECTS`에 모은다. 각 단언은 `log([REQ...], "E2E-Dn", msg, PASS|FAIL…)`.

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
    return "abort", hits[0].strftime("%H:%M")
```

`--self-check`는 `BBTG_NOW` 3가지(겹침 없음, 03:55 일요일 → wait ≤ W, 02:00 월요일 → abort)로 `time_avoidance`를 검사하고 `log(["REQ-396a","REQ-396b","REQ-396c"], …)`. `--all`·`--regression`은 시작 시 `time_avoidance(datetime.now(timezone.utc))`를 호출해 결과를 로그에 남기고, `abort`면 exit 3 + "fixture 하드코딩 발화 시각 HH:MM 과 겹침 — 이후 재실행".

케이스(spec §10.3 표·예산이 정본, 실행 순서 D2a → D1 → D11 → D9① → D3(+D15) → D4 → D5 → D6 → D7 → D8 → D9② → D10 → D14 → D12 → D13 → D16 → D2b):
- `run_dbjob_tests(ws, classes, extra)`는 `skills/run-dbjob-tests/cli.py`를 `--server-dir <ws>/target/server`로 호출한다(D3~D8이 같은 디렉터리를 공유해 D2b가 머지 결과로 판정).
- D3: 각 테스트 종료 뒤 하네스가 `bbtg-<RUN>-T…` 스키마가 아직 있을 때가 아니라 **테스트 안에서** 단언한다(테스트 클래스가 `HEARTBEAT`·`CHAIN_LOG` 0행과 `nonTargetActivity` 0을 단언, Task 17이 산출). 하네스는 surefire 결과의 테스트 이름별 PASS와, heartbeat 실측 diagnostic 테스트(`HeartbeatFirstRunDiagnosticTest`)가 stdout에 남긴 `BBTG_E2E_HEARTBEAT original_scheduled_at=<iso> started_at=<iso>` 줄의 차이 ≥ 20초를 단언한다(REQ-372b).
- D4: 테스트가 `execution_time` 양성 단언과 3초 관찰을 수행(REQ-373c·d).
- D5: `run_records`의 `[started_at, finished_at]` 구간 쌍 중 겹치는 쌍 ≥ 1(REQ-374b), 3회 반복.
- D6: `inspect-batch --spring-profile json`으로 재판정 후 `--prop spring.profiles.active=json`으로 실행.
- D8: `inspect-batch --dbjob dbscheduler:rebuild-cache --dbjob-isolation serialized` 후 4개 테스트 구간 비중첩.
- D9②: batch-map 사본(`<ws>/.bbtg/artifacts/batch-map-guard/`)의 `jobrunr-settle-daily.json` `coexisting[]` 중 `weekly-report`의 `cron6`를 지금+20초로 바꾸고 `-Dtest.dbjob.batch-map-dir=<사본>`으로 diagnostic `GuardDiagnosticTest` 실행 → stdout에 "동거 하드코딩 스케줄" + `docker ps --filter label=bbtg.run=<RUN>`에 그 tid 컨테이너가 없음.
- D10: 별도 프로브 실행에 `--prop jobrunr.background-job-server.enabled=false`.
- D12: `Popen`으로 `run-dbjob-tests --include-tags sigint-diagnostic` 실행, stdout에서 `BBTG_E2E_MARK ready`를 본 뒤 SIGINT → exit 130 + 잔존 0.
- D13: diagnostic `LeakSchemaDiagnosticTest` → exit 4 + 스키마명 출력 + 미삭제 → `try/finally`로 하네스가 DROP.
- D14: `--ready-timeout 1` → exit 3 + `준비 게이트 시한 초과` + 잔존 0.
- D16: README KO/EN 문자열(29/6/20/3, `generate-dbjob-tests`, `run-dbjob-tests`), `plugin.json` 1.5.0, `ci.yml` "70케이스"·"21스위트", `commands/create.md`·`run.md` 문구, `skills/generate-dbjob-tests/SKILL.md`·`docs/dbjob-adapters.md`의 "어댑터 추가 가이드" 절·범위 문장, `skills/generate-tests/SKILL.md`의 `awaitJobsDone` 안내(REQ-308·343d·367·368·370a~d·f).
- D17(`--regression`): `java -version` 17.x 기록(REQ-395a) → `run_tests.py` 70/70 → `run_selftests.py` 21/21이고 출력에서 REQ-302·349 check의 SKIP 0(REQ-395b) → tree-sitter 없는 venv 21/21 → compileall → `check_extract_first()`(REQ-352e) → 3a `--case E2E-L1 --case E2E-L3 --case E2E-L12 --case E2E-L13 --case E2E-L19` → 2차 `--case E2E-S1 --case E2E-S11 --case E2E-S12` → 1차 `--case E2E-B8 --case docs_check`.
- 종료 직전 누수 점검(REQ-385): `SESSION_RUN_IDS` 각각 `docker ps -a --filter label=bbtg.run=<RUN>` 0, `SESSION_PROJECTS` 각각 `docker compose ls -a` 부재, `SHOW DATABASES LIKE '<base>\_T<RUN>%'` 0. 세션 전 자원은 보지 않는다.
- 소요 시간: 케이스별 경과 초를 `log`에 남기고, `--all` 끝에 합계와 예산표를 함께 출력(REQ-386).
- 모든 경로 `finally: sh(["docker","compose","-p",COMPOSE_PROJECT,"down","-v","--remove-orphans"])`.

- [ ] **Step 1**: 위 구조로 `run_e2e.py` 작성(케이스 D1~D17, `--self-check`, `docs_check`는 D16).
- [ ] **Step 2**: `python3 tests/e2e/dbjob/run_e2e.py --self-check` → REQ-396a~c PASS(이 task에서 green이 되는 유일한 항목).
- [ ] **Step 3**: `python3 tests/e2e/dbjob/run_e2e.py --case E2E-D11` → FAIL(red, `--dbjob` 미지원).
- [ ] **Step 4**: README(실행 방법, JDK17·직렬 전제, `--all`/`--regression`/`--self-check`, 예산표, 시각 회피 규칙, 케이스 표).
- [ ] **Step 5: 커밋** — `test(dbjob): E2E outer loop D1-D17 + time-avoidance self-check (red)`

---

### Task 4: Python 버전 어댑터 + 가짜 어댑터 + 정규 덤프 + 격리 lint — opus

**REQ-IDs:** REQ-301, REQ-303, REQ-305a0, REQ-309, REQ-310

**Files:**
- Create: `skills/common_lib/dbjob_adapters/__init__.py`, `base.py`, `jobrunr_v9.py`, `dbscheduler_v16.py`, `registry.py`, `dump.py`, `lint.py`, `ddl/dbscheduler_v16-mysql.sql`, `ddl/dbscheduler_v16-postgresql.sql`
- Create: `skills/common_lib/selftest_support/fake_dbjob/{fake_v1.py,fake_v2.py}`, `src/main/java/com/example/fake/FakeJobs.java`
- Test: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  - `base.Capabilities`(dataclass): `schedule: str`("recurring"|"onetime"), `retriggerable_in_same_instance: bool`, `startup_fires_immediately: bool`, `supports_inject: bool`, `data_writable: dict`(encoding → bool), `trigger_steps: list`, `completion_baseline: str`, `first_failure_marker: Optional[str]`, `non_target_probe: bool`. `to_json() -> dict`(키 정렬).
  - `base.Schedule`(dataclass): `kind`, `period_s: Optional[int]`, `cron6: list`, `zone: Optional[str]`, `immediate_initial: bool`, `min_gap_s: Optional[int]`.
  - `base.DbJobAdapter`(ABC): 클래스 속성 `id, lib, java_class, artifacts, jar_pattern, supported(tuple 하한·상한), verified, runtime_boot_majors, trigger_kinds, signals, prop_keys, inject_runner: Optional[str]`. 메서드 `detect(classes, props, sched) -> list[dict]`, `parse_schedule(raw: str) -> Schedule`, `overrides(entry: dict, role: str) -> list[str]`(role ∈ `target|no_target|shared|inject`), `disable_server_args() -> list`, `disable_schedule_value(sch) -> Optional[str]`, `target_schedule_override(sch) -> Optional[str]`, `meta(props) -> dict`(`tables, states, instance_recurring, far_past, far_future, poll_seconds`), `required_tables(meta) -> list`, `ddl(dialect, props, migrations: list) -> dict`(`strategy, rendered`), `encoding(entry, beans, profiles) -> str`, `sql_templates(meta, keep: list) -> dict`(키 → `{"sql", "params": [{"type","value"}…]}`), `capabilities(kind) -> Capabilities`.
  - `registry.ADAPTERS: list`, `registry.register(adapter_cls)`, `registry.unregister(id)`, `registry.by_id(id) -> adapter|None`, `registry.for_lib(lib) -> list`, `registry.select(lib, version: Optional[str], boot_major: Optional[int], forced_id=None, startup=None) -> dict`(`adapter, generation_reasons, warnings, confirmed`). (Task 6이 `select`를 소비)
  - `dump.canonical_lines(adapter, meta, keeps: list[list]) -> list[str]`, `dump.parse_canonical(text) -> list[dict]`(형식 오류면 `ValueError`).
  - `lint.TARGETS: list[str]`(저장소 상대 경로; 존재하는 파일만 검사, 이후 task가 파일을 만들면 자동 포함), `lint.scan(repo: Path, adapters) -> list[tuple[path, line, token]]`.

정규 덤프 형식(spec §4.1, REQ-302a):

```python
def canonical_lines(adapter, meta, keeps):
    out = []
    for keep in keeps:                                   # [[], ["keep-a", "keep-b"]] 두 변형
        variant = "keep0" if not keep else "keep%d" % len(keep)
        for key, t in sorted(adapter.sql_templates(meta, keep).items()):
            obj = {"key": key, "variant": variant, "sql": t["sql"], "params": t["params"]}
            out.append(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False))
    for kind in adapter.trigger_kinds:
        out.append(json.dumps({"key": "capabilities:" + kind, "value": adapter.capabilities(kind).to_json()},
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

def forbidden_tokens(adapters):
    toks = set()
    for a in adapters:
        m = a.meta({})
        toks |= set(m["tables"].values()) | set(m["states"].values()) | set(a.prop_keys.values()) | set(a.trigger_kinds)
    return {t for t in toks if len(t) >= 4}              # 'DONE' 같은 짧은 일반어 오탐 방지 하한

def scan(repo, adapters):
    hits, toks = [], forbidden_tokens(adapters)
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

- [ ] **Step 1: 실패하는 selftest** — `skills/common_lib/selftest.py`에 다음 블록(각 어댑터 파라미터화):

```python
from common_lib.dbjob_adapters import registry, dump, lint, jobrunr_v9, dbscheduler_v16
sys.path.insert(0, str(_HERE / "selftest_support" / "fake_dbjob"))
import fake_v1, fake_v2
_REQUIRED = ["id", "lib", "java_class", "artifacts", "jar_pattern", "supported", "verified", "runtime_boot_majors", "trigger_kinds",
             "signals", "prop_keys", "detect", "parse_schedule", "overrides", "disable_server_args", "disable_schedule_value",
             "target_schedule_override", "meta", "required_tables", "ddl", "encoding", "sql_templates", "capabilities"]
for _A in registry.ADAPTERS + [fake_v1.FakeV1, fake_v2.FakeV2]:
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
_lines = dump.canonical_lines(_ds, _ds.meta({}), [[], ["a", "b"]])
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
```

  REQ-303c는 이 check들이 `common_lib` selftest의 일반 check라는 사실 자체로 충족된다(실패 → 스위트 실패).
- [ ] **Step 2: 실패 확인** — `python3 skills/common_lib/selftest.py` → `ModuleNotFoundError: common_lib.dbjob_adapters`.
- [ ] **Step 3: 구현** — 위 인터페이스대로 7개 모듈과 DDL 리소스 2개, 가짜 어댑터 2개를 작성한다. `ddl/dbscheduler_v16-mysql.sql`은 research `mysql_tables.sql`에서 `test.` 접두를 빼고 테이블 이름 자리를 `{tasks}`로 바꾼 템플릿이다(`ddl()`이 `meta`로 치환). PostgreSQL 파일은 db-scheduler 16.12.0 저장소의 `postgresql_tables.sql` 원문(`execution_time timestamp with time zone`)을 같은 방식으로 템플릿화한다. `jar_pattern`, `supported`, `verified`, `prop_keys`, `overrides`의 값은 spec §2.6·§4.1 표 그대로다.
- [ ] **Step 4: 통과 확인** — `python3 skills/common_lib/selftest.py` 전부 PASS(137 + 신규). `python3 tests/run_selftests.py --skill common_lib`.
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
    record Capabilities(String schedule, boolean retriggerableInSameInstance, boolean startupFiresImmediately,
                        boolean supportsInject, Map<String, Boolean> dataWritable, List<String> triggerSteps,
                        String completionBaseline, String firstFailureMarker, boolean nonTargetProbe) {}
    enum Completion { PENDING, SUCCEEDED, FAILED, GONE }

    String id();
    List<String> triggerKinds();
    List<String> requiredTables(Meta m);
    Map<String, Sql> sqlTemplates(Meta m, List<String> keep);     // Python sql_templates 와 같은 키·값
    Completion interpret(Map<String, Object> row, Map<String, Object> baseline);
    Optional<Instant> originalScheduledAt(Map<String, Object> row);
    Capabilities capabilities(String kind);

    static Meta metaFrom(Map<String, Object> batchMapMeta) { /* MiniJson 결과에서 생성 */ }
    static List<String> canonicalLines(DbJobAdapter a, Meta m, List<List<String>> keeps) { /* Python dump 와 같은 형식 */ }
}
```

  spec §4.2의 이름별 메서드(`targetRow`, `nudge`, …, `nonTargetActivity`)는 `sqlTemplates(m, keep).get("<키>")`로 얻는다(한 곳에서 parity를 검사하기 위해 맵 하나로 통일 — spec §4.2 목록과 같은 키 집합).
  - 각 구현에 `public static void main(String[] a)`: `--dump-sql <meta.json>` → `canonicalLines(this, meta, [[], ["keep-a","keep-b"]])`를 줄 단위 stdout.
  - JSON 직렬화는 정렬 키·`","`/`":"` 구분자·`ensure_ascii=false`와 같은 출력이 나오도록 `canonicalLines` 안의 작은 직렬화기(문자열 이스케이프는 `"`·`\`·제어문자만)를 쓴다.

- [ ] **Step 1: 실패하는 selftest** — `common_lib/selftest.py`:

```python
def _java_dump(cls, meta_json):
    with _tf.TemporaryDirectory() as d:
        src = Path(d) / "src"; src.mkdir()
        for n in ("DbJobAdapter", "JobRunr9Adapter", "DbScheduler16Adapter", "MiniJson"):
            base = _REPO / ("skills/generate-scheduled-tests/templates" if n == "MiniJson" else "skills/generate-dbjob-tests/templates")
            (src / (n + ".java")).write_text((base / (n + ".java")).read_text(encoding="utf-8").replace("${PACKAGE}", "p"), encoding="utf-8")
        out = Path(d) / "out"
        subprocess.run([JAVAC, "-d", str(out)] + [str(f) for f in src.glob("*.java")], check=True, capture_output=True)
        mj = Path(d) / "meta.json"; mj.write_text(meta_json, encoding="utf-8")
        return subprocess.run([JAVA, "-cp", str(out), "p." + cls, "--dump-sql", str(mj)], check=True, capture_output=True, text=True).stdout
if _JDK17:
    for _a, _cls in ((_jr, "JobRunr9Adapter"), (_ds, "DbScheduler16Adapter")):
        for _ff in ("TIMESTAMP '2099-01-01 00:00:00'", "TIMESTAMP '2037-12-31 00:00:00'"):
            _meta = dict(_a.meta({}), far_future=_ff)
            _py = dump.parse_canonical("\n".join(dump.canonical_lines(_a, _meta, [[], ["keep-a", "keep-b"]])))
            _jv = dump.parse_canonical(_java_dump(_cls, json.dumps(_meta)))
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
- [ ] **Step 5: 커밋** — `feat(dbjob): Java DbJobAdapter contract + JobRunr9/DbScheduler16 adapters with canonical parity`

---

### Task 6: `inspect-batch --dbjob` (1) — 탐지·버전·설정 해석·인코딩·`--list`

**REQ-IDs:** REQ-306, REQ-307, REQ-311, REQ-312, REQ-313, REQ-314a, REQ-314b, REQ-314d, REQ-315, REQ-316, REQ-399a, REQ-400

**Files:**
- Create: `skills/inspect-batch/detect_dbjob.py`
- Modify: `skills/inspect-batch/cli.py`(상호배타 그룹에 `--dbjob`, 플래그 `--dbjob-isolation`, `--adapter` append), `skills/inspect-batch/render.py`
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

- [ ] **Step 1: 실패하는 selftest** — `skills/inspect-batch/selftest.py`에 REQ-306a~d, 307a~g, 311a~d, 312a~d, 313a~c, 314a·b·d, 315a~c(+Review Focus 2 기본값 케이스), 316a~e, 399a, 400a·b check를 추가한다. 대표:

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
- [ ] **Step 5: 커밋** — `feat(inspect-batch): --dbjob detection, version resolution, adapter selection, encoding`

---

### Task 7: `inspect-batch --dbjob` (2) — 판정: 상관·격리·trigger.mode·동거·재실행·오버라이드 — opus

**REQ-IDs:** REQ-304, REQ-305a, REQ-317, REQ-318, REQ-319, REQ-320, REQ-321, REQ-322, REQ-323, REQ-324, REQ-325, REQ-326, REQ-404d

**Files:**
- Create: `skills/inspect-batch/dbjob_judge.py`
- Modify: `skills/inspect-batch/detect_dbjob.py`(판정 호출), `skills/inspect-batch/cli.py`(`IsolationRejected` exit 2)
- Test: `skills/inspect-batch/selftest.py`

**Interfaces:**
- Consumes: `listener_judge._walk/_Flow/correlation/ddl_columns`(상관 추적 재사용 — 페이로드 자리에 데이터 필드, `$data`·`$instance` 시드), `detect_sched._isolation`(iso_ok 근거), `detect_sched.OBS_WINDOW_SECONDS`, `cron_eval`.
- Produces:
  - `dbjob_judge.judge(entry: dict, ctx: dict) -> dict` — `entry`에 `correlation`, `isolation{mode, forced, pending_choice, reason, supported_modes, run_schema, db, schema_template, ddl_strategy, ddl}`, `trigger{path, mode, overrides}`, `shared_overrides`, `coexisting[]`, `injection{supported, …}`, `parallel_safety`, `generation`, `generation_reasons`, `warnings`를 채운다.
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
        sub = "unprobed" if inj["supported"] == "unknown" else ("json" if inj.get("json_ok") is False else "loader")
        reasons.append("injection_unavailable: %s" % sub); return None, "unsupported"            # 행 6
    if corr["mode"] in ("payload_field", "numeric_range", "instance_id") and not ctx["unparkable_overlap"]:
        return "shared_correlated", "db"                     # 행 7
    if corr["mode"] == "uncertain":
        entry["isolation"]["pending_choice"] = True; return "serialized", "db"                   # 행 8
    if iso_ok:
        return "isolated_instance", "db"                     # 행 9
    return "serialized", "db"                                # 행 10
```

동거·재실행(spec §2.5): 각 `coexisting` 항목에 `parse_schedule` 결과를 붙인다. `window_risk = (not externalized) and (immediate_initial or (period_s is not None and period_s <= W) or (min_gap_s is not None and min_gap_s <= W))`. `window_risk`이면서 그 잡의 테이블 ∩ 대상 테이블 ≠ ∅이면 `coexisting_conflict:`. 대상 자신은 `immediate_initial`(대상 FixedDelay)이나 하드코딩 `period_s`/`min_gap_s` ≤ W면 `target_reexec:`(spec §2.5 표). `capabilities.non_target_probe == False`면 대상 테이블과 겹치는 하드코딩 동거 잡을 `coexisting_conflict:`(REQ-404d).

`trigger.mode`: `cap.trigger_steps`에 `"startup_wait"`가 있고 대상 스케줄이 `immediate_initial`(외부화면 `target_schedule_override` 적용 결과로 판정)이면 `startup`, `cap.schedule == "onetime"`이면 path에 따라 `insert|inject`, 그 밖은 `nudge`. `serialized`면 항상 `nudge`.

오버라이드(spec §2.6): `adapter.overrides(entry, role)`(대상 lib) + 같은 앱의 다른 lib 어댑터 `overrides(entry, "no_target")` + 2차 공통 인자 + 비대상 외부화 스케줄 `disable_schedule_value` + 대상 외부화 `target_schedule_override`.

- [ ] **Step 1: 실패하는 selftest** — REQ-304a~c(가짜 어댑터 `fake_v1`/`fake_v2` + PostgreSQL URL 임시 프로젝트), REQ-305a(`registry.register(FakeV1)` 후 `--dbjob fakesched:f1`), REQ-317a~e, REQ-318a~l(각 행 1건), REQ-319a~e, REQ-320a~e, REQ-321a~e, REQ-322a~e, REQ-323a~f, REQ-324a~c(모든 사유 경로를 돌며 `REASON_PREFIXES` 밖 0건), REQ-325a~d, REQ-326a~d, REQ-404d check. 대표:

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
- [ ] **Step 5: 커밋** — `feat(inspect-batch): dbjob judge — capabilities-based isolation, trigger mode, coexisting/reexec guards, overrides`

---

### Task 8: 2차 템플릿 변경 — `InvokeLauncher` `Spec`, `parseInvoke` 접두, `BbtgOverrideConfig` `block-only`, 인프라 DDL 표지

**REQ-IDs:** REQ-328e, REQ-338, REQ-339, REQ-340, REQ-403b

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
  - `TestSchema.isInfraDdl` / `startup_probe.INFRA_DDL_MARKERS`: `("shedlock", "quartz", "spring-batch", "dbscheduler")`.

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

  `REQ-340b`(접두 일치 줄 없음 → `AssertionError("호출기 미기동 …")`)는 `InvokeLauncher.launch(…, Spec(prefix="dbscheduler:"))`의 결과 처리 경로로 `--dry-run-parse` 진입점에서 검사한다. `common_lib/selftest.py`: `check("REQ-403b: Python INFRA_DDL_MARKERS", startup_probe.INFRA_DDL_MARKERS, ("shedlock", "quartz", "spring-batch", "dbscheduler"))`.
- [ ] **Step 3: 실패 확인** → 구현 → **Step 4: 통과 확인** — `python3 tests/run_tests.py && python3 tests/run_selftests.py --skill generate-scheduled-tests --skill common_lib --skill run-scheduled-job`(기존 131/87 이상, 신규 PASS).
- [ ] **Step 5: 커밋** — `feat(scheduled-templates): InvokeLauncher Spec + prefixed parseInvoke, BbtgOverrideConfig block-only, dbscheduler infra DDL marker`

---

### Task 9: `DbJobEnv` + `JavaSerial` + selftest — opus

**REQ-IDs:** REQ-305d, REQ-329, REQ-330, REQ-331, REQ-332, REQ-333, REQ-334, REQ-336, REQ-337, REQ-342, REQ-343a, REQ-343b, REQ-397, REQ-401, REQ-402, REQ-404a, REQ-404b, REQ-404c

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
        boolean succeeded() { return state == DbJobAdapter.Completion.SUCCEEDED; }
        boolean failed()    { return state == DbJobAdapter.Completion.FAILED; } }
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

- [ ] **Step 1: 실패하는 selftest** — `generate-dbjob-tests/selftest.py`(JDK17 필요, 없으면 SKIP 표시 — 완료 판정에서는 REQ-395가 막는다). 템플릿 + 1·2차 지원 클래스 + `selftest_support/FakeAdapter.java`를 임시 패키지로 컴파일한 뒤 `DbJobEnv main`의 진입점을 호출한다:

```python
check("REQ-329a: 어댑터 디스패치", _env("--dry-run", _BM / "dbscheduler-notify-user.json").splitlines()[0], "adapter=DbScheduler16Adapter")
check("REQ-329a: 없는 어댑터", "어댑터 클래스 없음" in _env_err("--dry-run", _BM / "bad-adapter.json"), True)
check("REQ-329b: jobrunr 단계", _plan(_BM / "jobrunr-settle-daily.json"), ["await_row", "guard_original", "nudge"])
check("REQ-329b: dbscheduler nudge 단계", _plan(_BM / "dbscheduler-purge-expired.json"), ["nudge", "repark_after"])
check("REQ-334c: park 수렴 [1,0,1,0,0] → 5", _env("--park-seq", "1", "0", "1", "0", "0").strip(), "executed=5")
check("REQ-334c2: SQL 오류 [0,E,0,0] → 4", _env("--park-seq", "0", "E", "0", "0").strip(), "executed=4")
check("REQ-334d: 시한 초과 park:<n>", "미충족=park:1" in _env_err("--park-seq-deadline", "1", "1", "1"), True)
for row, base, want in [({"state": "SUCCEEDED"}, {}, "SUCCEEDED"), ({"state": "FAILED"}, {}, "FAILED"),
                        ({"state": "SCHEDULED", "failed_once": 1}, {}, "FAILED"), ({"state": "SCHEDULED", "failed_once": 0}, {}, "PENDING"),
                        ({"state": "PROCESSING"}, {}, "PENDING"), ({"state": "DELETED"}, {}, "GONE"), ({}, {}, "GONE")]:
    check("REQ-331: jobrunr %s" % row, _env("--interpret", "JobRunr9Adapter", json.dumps(row), json.dumps(base)).strip(), want)
for row, base, want in [({"picked": 0, "last_success": "t1"}, {"last_success": None}, "SUCCEEDED"),
                        ({"picked": 0, "last_failure": "t2"}, {"last_failure": None}, "FAILED"),
                        ({"picked": 1, "last_success": None}, {"last_success": None}, "PENDING")]:
    check("REQ-332c: dbscheduler recurring %s" % row, _env("--interpret", "DbScheduler16Adapter", json.dumps(row), json.dumps(base)).strip(), want)
check("REQ-333c: one-time 행 없음 = SUCCEEDED", _env("--interpret-onetime", "{}").strip(), "SUCCEEDED")
check("REQ-337a: 동거 cron 가드", "동거 하드코딩 스케줄 weekly-report" in _env_err("--guard", "2026-10-19T02:59:50Z", _BM / "jobrunr-settle-daily.json"), True)
check("REQ-337a: zone 기준 (Review Focus 3)", "발화" in _env_err("--guard", "2026-10-18T17:59:50Z", _BM / "zone-seoul.json"), True)
check("REQ-337b: original scheduledAt 가드", "환경적 — 다른 시각에 재실행" in _env_err("--guard-original", "2026-10-19T00:00:00Z", "2026-10-19T00:05:00Z"), True)
check("REQ-397a: 시한 메시지 필드", all(k in _env("--timeout-msg") for k in ("jobrunr:settle-daily", "시한=", "state=PROCESSING", "컨테이너=running/")), True)
check("REQ-401a: 중복 키 감쌈", "one-time 인스턴스 중복: notify-user/" in _env("--dup", "23000"), True)
check("REQ-402a: picked 고착", "picked=1 고착: notify-user/" in _env_err("--stuck"), True)
check("REQ-404b: 사후 검사 순서", _env("--dry-run", _BM / "jobrunr-settle-daily.json").splitlines()[-2:], ["step=await_completion", "step=non_target_activity"])
check("REQ-404c: 비대상 실행 감지", "비대상 recurring heartbeat 이 테스트 중 실행됨" in _env_err("--nta", "heartbeat", "1"), True)
check("REQ-342b: JavaSerial JDK 전용", "JDK 타입만" in _env_err("--javaserial-custom"), True)
check("REQ-305d: FakeAdapter 디스패치", _env("--dry-run", _BM / "fake-f1.json").splitlines()[0], "adapter=FakeAdapter")
```

  (나머지 하위 기준 330a~c, 333a·b·d, 336a~c, 337c~e, 342a, 343a·b, 404a는 같은 진입점에 한 줄 check씩 둔다 — 각 check 이름이 REQ 하위 기준과 1:1이다.)
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** — 위 인터페이스. `DbJobEnv`에는 테이블·컬럼·상태 문자열이 없다(lint 대상).
- [ ] **Step 4: 통과 확인** — `python3 skills/generate-dbjob-tests/selftest.py`(JDK17) PASS, `common_lib` lint 0건.
- [ ] **Step 5: 커밋** — `feat(generate-dbjob-tests): DbJobEnv trigger-step interpreter, park convergence, guards, JavaSerial`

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

- [ ] **Step 1: 실패하는 selftest** — 스텁 + Spring 최소 컨텍스트(`~/.m2`의 spring-context·spring-boot 3.5.16, 없으면 SKIP)로 러너를 실행하고 stdout·exit code를 본다. 스텁은 시스템 프로퍼티 `stub.mode`(`started|never-start|no-task|fail|hang|bad-json|no-jackson`)로 행동을 바꾼다.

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
check("REQ-341h: io.bbtg.override 빈 4개", _bean_names_with_runner(), ["BbtgOverrideConfig", "DbJobInvokeRunner", "LastSchedulingConfigurer", "bbtgLastSchedulingConfigurerRegistrar"])
```

  (`REQ-341d`·`341f` 실 SUT 경로는 E2E-D7, `341g` 실 SUT는 E2E-D2a.)
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** → **Step 4: 통과 확인**(JDK17).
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

- [ ] **Step 1: 골든 채취(REQ-403c)** — 변경 전 기존 validate-fixtures(`http`·`batch`·`scheduled`·`listener` valid/invalid 전부)에 대해 `check-test-code` 출력(위반 목록 정렬 + exit code)을 `golden_profiles.json`에 저장.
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

- [ ] **Step 3: 실패 확인** → **Step 4: 구현** → **Step 5: 통과 확인** — 하네스 #9(valid는 Task 9 이후 컴파일 가능)·#10 PASS, `check-test-code` selftest 203 + 신규.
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

- [ ] **Step 1: 골든 채취(REQ-403d)** — 변경 전 1·2·3a fixture 각각의 `prepare-test-env --path …` 산출 JSON에서 `recipes`와 서비스 블록을 `golden_compose.json`에 저장.
- [ ] **Step 2: 실패하는 selftest** — REQ-327a~c(fixture + PostgreSQL 임시 프로젝트), REQ-328a~d(fixture `--write-ddl` 임시 디렉터리, 앱 마이그레이션 임시 사본, `ddl_files` 목록), REQ-403d(골든 비교 + dbjob 신호 없는 fixture에 `dbjob` 키 없음).
- [ ] **Step 3: 실패 확인** → **Step 4: 구현** → **Step 5: 통과 확인** — 하네스 #7 PASS, `prepare-test-env` 107 + 신규.
- [ ] **Step 6: 커밋** — `feat(prepare-test-env): dbjob compose services, rendered db-scheduler DDL`

---

### Task 13: 계획·분석 스킬 kind 분기 — `plan-tests`, `dependency-map`, `derive-test-data`, `scan-test-assets`

**REQ-IDs:** REQ-364, REQ-365, REQ-366

**Files:**
- Modify: `skills/plan-tests/cli.py`(`--entry-kind` choices에 `dbjob`, `build_dbjob_plan(batch_map, ext_calls) -> list[dict]`), `skills/dependency-map/cli.py`(`--entry-kind dbjob` → Runner 경로 재사용), `skills/derive-test-data/cli.py`, `skills/scan-test-assets/cli.py`(`--entry <lib>:<id>` 매칭: `dbjob_file_stem(*entry.split(":", 1)) == batch_map["file_stem"]`)
- Test: 각 스킬 `selftest.py`

**Interfaces:**
- Produces: 케이스 이름 규칙 spec §6.3 표(`success_<x>`, `failure_<x>`, `noTarget_<x>`, `externalDependencyError_<x>_<ext>`, `dataVariant_<x>_<variant>`, `injectSuccess_<x>`, `injectFailure_<x>`, `serializedDelta_<x>`), `<x>` = batch-map `pascal_name`의 첫 글자 소문자. `generation == "unsupported"`면 케이스 0개 + `note`.

- [ ] **Step 1: 실패하는 selftest** — REQ-364a~h(fixture batch-map 각각 + 정적 unsupported), REQ-365a(dependency-map이 `NotificationMapper` 도달), REQ-366a·b.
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
  - `exit_code(rc, interrupted, died, leaks) -> int`(130 > 3·1 > 4, 사망 0→1)
  - `dbjob_sys_props(...) -> list[str]`(spec §6.5 6.)
  - `run_main(a, project_dir, run_id, st) -> int`, `main()`은 `shared_sut.run_entry`

- [ ] **Step 1: 실패하는 selftest** — 가짜 docker(3a `fake_docker.py` 복사·확장: `exec -T db mysql|psql` 호출 argv 기록, 시나리오 환경변수로 테이블 존재·recurring 행·unparked 수열·컨테이너 사망 주입):

```python
check("REQ-344b: green 0", _run_scenario("green").rc, 0)
check("REQ-344d: 중단+누수 → 130", _run_scenario("sigint+leak").rc, 130)
check("REQ-344d: 실패+누수 → 1", _run_scenario("fail+leak").rc, 1)
check("REQ-344e: 사망+green → 1", _run_scenario("died+green").rc, 1)
check("REQ-344f: 사망+precheck 실패 → 3", _run_scenario("died+precheck").rc, 3)
check("REQ-344f: run-listener-tests 와 같은 매핑", [rdt.exit_code(*x) for x in _CASES], [rlt_like_exit(*x) for x in _CASES])
check("REQ-351b: SIGTERM 130", _run_scenario("sigterm").rc, 130)
check("REQ-345c: startup.json 없음 exit 3", _run_scenario("no-startup").rc, 3)
check("REQ-399b: startup.json 손상 exit 3", ("--probe-startup 재실행" in _run_scenario("bad-startup").out, _run_scenario("bad-startup").rc), (True, 3))
check("REQ-346a: + 가 CREATE 보다 먼저", _registry_before_create(_run_scenario("green")), True)
check("REQ-346b: 공유 SUT 명령", _shared_cmd(_run_scenario("green"))[:6], ["run", "-d", "--name", "bbtg-ab12-dbjob", "--label", "bbtg.run=ab12"])
check("REQ-347a: 미충족 항목 이름", _gate_missing(_run_scenario("gate-timeout")), ["tables:scheduled_tasks", "recurring:purge-expired", "park:2"])
check("REQ-347a: JobRunr 단독 앱은 scheduled_tasks 미요구 (Review Focus 5)", "tables:scheduled_tasks" in _gate_missing(_run_scenario("jobrunr-only-gate-timeout")), False)
check("REQ-334c: Python park 수렴 [1,0,1,0,0] → 5", rdt.park_until_converged(*_seq([1, 0, 1, 0, 0])), 5)
check("REQ-354c: psql argv", _psql_argv(_run_scenario("pg")), ["docker", "compose", "-f", "docker/docker-compose.yml", "-p", "bbtgproj", "exec", "-T", "db", "psql",
      "-U", "postgres", "-d", "dbjobdb", "-tAc", "SELECT 1 FROM information_schema.tables WHERE table_name = 'scheduled_tasks'"])
with _registered(fake_v1.FakeV1):
    out = _run_scenario("fake-dry-run").out
    check("REQ-305b: 가짜 템플릿 SQL", "fake_runs" in out, True)
    check("REQ-305c: 실제 라이브러리 문자열 0", [t for t in ("jobrunr", "scheduled_tasks", "db-scheduler.") if t in out], [])
```

  나머지 하위 기준(344a·c, 345a·b·d·e, 346c~f, 347b·c, 350a·b, 351a, 354a·b·d~f, 355a·b, 356a)도 각각 1 check.
- [ ] **Step 2: 실패 확인** → **Step 3: 구현** — 흐름은 spec §6.5 1~9, 공유 SUT는 spec §3.2(run 스키마 `dbj`, 게이트 ①~⑤), 누수는 `leak_scan_base(st, ("dbj",))`, PostgreSQL은 spec §3.2 매트릭스, 종료는 `run_entry`. 실행기 소스에는 테이블·상태·프로퍼티 리터럴이 없다(게이트·주차 SQL은 `registry.by_id(m["adapter"]).sql_templates(meta, keep)`).
- [ ] **Step 4: 통과 확인** — `python3 skills/run-dbjob-tests/selftest.py` PASS, lint 0건, 3a selftest 불변.
- [ ] **Step 5: 커밋** — `feat(run-dbjob-tests): precheck, shared SUT + readiness gate + parking, leak scan, exit precedence, PostgreSQL branch`

---

### Task 15: `run-dbjob-tests` (2) — `--probe-startup` + `--build-override`

**REQ-IDs:** REQ-335, REQ-348a, REQ-348b, REQ-348c, REQ-348d, REQ-348e, REQ-348f, REQ-348h, REQ-348i, REQ-348j, REQ-349a, REQ-349b, REQ-349c, REQ-349d

**Files:**
- Modify: `skills/run-dbjob-tests/cli.py`(`run_probe(a, project_dir, run_id) -> int`, `run_build_override(a, project_dir)`, `far_future_for(time_type) -> str|None`)
- Test: `skills/run-dbjob-tests/selftest.py`

**Interfaces:**
- Consumes: `startup_probe.manifest_is_boot_loader/find_app_jar/recommended_allowance/append_registry`, `run_resources.build_override(extra_sources=…)`, 어댑터 `jar_pattern`·`sql_templates`, Task 14의 `park_until_converged`.
- Produces: `.bbtg/artifacts/test-env/dbjob-startup.json`(요구사항 REQ-348b 필드). 프로브 대상 선택: 잠정 batch-map 중 lib별 `external_calls` 수가 가장 적은 지원 진입점. `--adapter lib=id`이면 그 어댑터로 실측하고 `libs.<lib>.adapter`에 기록.

- [ ] **Step 1: 실패하는 selftest** — 가짜 docker + `fake_jar`(2차 selftest_support 재사용):

```python
check("REQ-335a: datetime → 2099", rdt.far_future_for("datetime"), "TIMESTAMP '2099-01-01 00:00:00'")
check("REQ-335b: timestamp → 2037", rdt.far_future_for("timestamp"), "TIMESTAMP '2037-12-31 00:00:00'")
check("REQ-335c: bigint → None", rdt.far_future_for("bigint"), None)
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
- Create: diagnostic 테스트(`@Tag("diagnostic")`): `HeartbeatFirstRunDiagnosticTest`, `GuardDiagnosticTest`, `LeakSchemaDiagnosticTest`, `SigintMarkerDiagnosticTest`(`@Tag("sigint-diagnostic")`, 컨테이너 running·스키마 생성 뒤 `System.out.println("BBTG_E2E_MARK ready")` 후 60초 대기)
- Modify: `tests/e2e/dbjob/run_e2e.py`(실측 중 드러난 출력 형식 보정만 — 단언 약화 금지)

**Interfaces:**
- Consumes: 전 task 산출물.
- Produces: E2E-D1~D15 PASS 로그, 케이스별 소요 시간, `dbjob-startup.json` 실측값, heartbeat 실측 차이, D5 중첩 쌍 수.

- [ ] **Step 1**: `generate-dbjob-tests` 지시서를 fixture 복사본에 수행해 산출물을 만들고 `examples/dbjob/`로 고정한다(D0~D6, LLM 단계). 생성 테스트가 DB1~DB7을 통과해야 한다.
- [ ] **Step 2**: `run_e2e.py --case E2E-D2` 중 D2a(프로브)만 먼저 → PASS(REQ-348g, 341g). 실패하면 `systematic-debugging`으로 재현 selftest부터 만든다.
- [ ] **Step 3**: 케이스를 하나씩: D1 → D11 → D9① → D3(+D15) → D4 → D5 → D6 → D7 → D8 → D9② → D10 → D14 → D12 → D13 → D2b. 근거: 정적·프로브를 먼저 굳히고, JobRunr·db-scheduler 기본 경로(D3·D4)에서 트리거·완료·주차를 확인한 뒤 공유 경로(D5·D6), 주입(D7), 직렬(D8), 가드·실패 경로, 정리, 마지막으로 머지 판정(D2b). **실측 대상 확인**: JobRunr nudge가 `version` 불변으로 실행되는지(D3), `FailedState` 마커(D3), interval 첫 실행(D3 heartbeat). 어긋나면 어댑터만 고치고 요구사항명세 변경 이력에 기록한다.
- [ ] **Step 4**: `--all` 1회 실행 → 소요 시간·케이스별 실측을 기록(REQ-386, 1500초 초과 시 상한 2400초 안에서 1회 개정 + 변경 이력). 세션 RUN_ID 범위 누수 0 확인.
- [ ] **Step 5: 커밋** — `test(dbjob): frozen artifacts and Docker E2E D1-D15 green`

---

### Task 18: 문서·버전·CI + 최종 회귀 게이트 + 매트릭스 100%

**REQ-IDs:** REQ-352d, REQ-370, REQ-381, REQ-382, REQ-383, REQ-384, REQ-385, REQ-386(최종), REQ-395, (매트릭스 전체 상태 갱신)

**Files:**
- Modify: `README.md`, `README.en.md`(spec §11: 29개 = 오케스트레이션 6·분석·실행·운영 20·부하 3, 설치 목록에 `generate-dbjob-tests`·`run-dbjob-tests`, 라우팅·사전 준비, 지원 라이브러리·버전 표, 격리 모드 표, "bbtg 빈 4개" 그레이박스 한계 문단, 구조 트리, 스킬 표 2행, fixture 표 1행, `examples/dbjob/`, 변경 사항 1.5.0), `.claude-plugin/plugin.json`(`"version": "1.5.0"`, keywords `jobrunr`, `db-scheduler`), `.github/workflows/ci.yml`(주석 "fixture 70케이스 + 스킬 selftest 21스위트"), `tests/e2e/dbjob/README.md`
- Modify: `tests/e2e/batch/run_e2e.py`(E2E-B8·docs_check), `tests/e2e/scheduled/run_e2e.py`(E2E-S11·S12·docs_check), `tests/e2e/listener/run_e2e.py`(docs_check) 기대값 → `1.5.0`, 70/70, 21/21(REQ-370e)
- Modify: `docs/superpowers/requirements/2026-10-19-dbjob-blackbox-support-requirements.md`(매트릭스 🟢 + Coverage 근거)

- [ ] **Step 1**: README KO/EN·plugin·CI 주석 반영 → `run_e2e.py --case E2E-D16` 전 단언 PASS.
- [ ] **Step 2: 빠른 회귀** — JDK17로 `python3 tests/e2e/dbjob/run_e2e.py --regression`(D17: `java -version`, `run_tests` 70/70 → `run_selftests` 21/21 + REQ-302·349 SKIP 0, tree-sitter 없는 venv 21/21, compileall, 커밋 순서 검사, 3a·2차·1차 부분집합).
- [ ] **Step 3: 정본 회귀 게이트(직렬, 각각 소요 시간 기록)** — `python3 tests/e2e/listener/run_e2e.py --all`(REQ-382) → `python3 tests/e2e/scheduled/run_e2e.py --all`(REQ-383) → `python3 tests/e2e/batch/run_e2e.py --all`(REQ-384) → `python3 tests/e2e/dbjob/run_e2e.py --all`(최종 REQ-386). 동시에 돌리지 않는다.
- [ ] **Step 4: 누수 0(REQ-385)** — 위 실행들이 기록한 RUN_ID 집합과 compose 프로젝트에 대해 컨테이너·프로젝트·스키마 0.
- [ ] **Step 5: 매트릭스** — 행을 실제 통과 테스트명과 대조(`grep -rn "REQ-3[0-9][0-9]\|REQ-40[0-4]" skills tests`)한 뒤 🟢로 바꾸고 Coverage 줄에 근거(수치·RUN_ID·소요 시간)를 적는다. 대상 95/95가 아니면 완료가 아니다.
- [ ] **Step 6: 커밋** — `docs: dbjob support README, plugin 1.5.0, CI notes; requirements matrix 95/95`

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
2. **요구사항 커버리지(대상 95)** — task 헤더 REQ-IDs 합집합 점검:
   - 301~310: T4(301·303·305a0·309·310), T5(302), T7(304·305a), T9(305d), T14(305b·c), T6(306·307), T16(308)
   - 311~326: T6(311~316), T7(317~326), T2(311a·312a·314a·b 하네스 red)
   - 327~328: T12(327·328a~d), T8(328e)
   - 329~343: T9(329~334·336·337·342·343a·b), T15(335), T8(338~340), T10(341a·b·c·e·g·h), T17(341d·f·g, 343c), T16(343d)
   - 344~356: T14(344~347c·350a·b·351a·b·354~356), T15(348·349), T17(347d·350c·351c), T1(352a·b·c·e·353), T18(352d)
   - 357~366: T11(357~363), T13(364~366)
   - 367~386: T16(367·368), T17(369·371~378·380), T18(370·381~386)
   - 395~404: T18(395), T3(396), T9(397·401·402·404a~c), T10(398), T6(399a·400), T14(399b), T0·T8·T11·T12(403a·b·c·d), T7(404d), T17(404e)
   고아 REQ 없음. 🔵(387~394 중 387·388·389·390·391·392·393·394)는 task가 없다.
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
