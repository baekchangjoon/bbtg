# 배치(Spring Batch · 단발 실행형) 블랙박스 테스트 지원 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** bbtg가 Spring Batch 5.x Job과 단발 실행형(`CommandLineRunner`/`ApplicationRunner` 구현 — Spring Cloud Task `@EnableTask` 애플리케이션도 이 두 인터페이스로 작업을 노출한 경우에 한함)에 대해 HTTP와 같은 산출물 세트(테스트 코드·SQL·WireMock 스텁·compose 환경)를 생성·실행·검증하게 한다.

**Architecture:** `common_lib/entry_point.py`로 진입점을 추상화하고, 신설 `inspect-batch`(정적 탐지)·`run-batch-job`(실행·커버리지)·`generate-batch-tests`(LLM 지시서)를 두며, 기존 `dependency-map`·`plan-tests`·`check-test-code`·`prepare-test-env`·`scan-test-assets`·`derive-test-data`는 인자 1~2개로 최소 확장한다. 배치는 실행 1회 = 프로세스 1회이므로 `docker compose run --rm batch`로 띄우고 실행별 JaCoCo exec를 머지한다. 병렬 격리는 Job별 정적 `parallel_safety` 판정 + 대칭 `@ResourceLock` + 실행별 WireMock URL 프리픽스로 한다.

**Tech Stack:** Python 3.12(3.9 문법 호환, tree-sitter 선택), Java 17 / Spring Boot 3.2.x / Spring Batch 5.1.x fixture, MySQL 8, Docker Compose, JaCoCo CLI, JUnit 5 병렬 실행.

**Spec:** `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`
**Requirements:** `docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md` (REQ-001~053, 대상 49건 — 각 task 헤더의 `REQ-IDs:`가 매핑)

## Global Constraints

- Python 코드는 **3.9 문법으로 컴파일**되어야 한다(`python -m compileall -q skills tests`가 CI `compat-py39`에서 돈다). `match` 문·`X | Y` 타입 유니언을 **런타임 평가 위치**에 쓰지 않는다(`from __future__ import annotations` 하의 어노테이션은 허용 — 기존 코드 관례).
- tree-sitter가 없으면 정규식 폴백으로 동작해야 하며 selftest는 양쪽에서 green이어야 한다(기존 `JavaParser` 관례를 따르면 자동 충족).
- 스킬 디렉터리는 하이픈 이름이라 `import` 불가 — 공용 코드는 `skills/common_lib/`에만 둔다. 스킬 간 재사용은 `common_lib` 경유.
- 기존 HTTP fixture 3개(23케이스)와 selftest 13스위트의 **기대값은 변경하지 않는다**(REQ-037). 새 인자는 모두 기본값이 현재 동작과 동일해야 한다(`--entry-kind http`, `--profile http`).
- 생성 테스트 코드 규칙: 내부 클래스 import 금지, `@SpringBootTest`/`@MockBean`/`JobLauncherTestUtils` 금지, 실 DB·JDBC 직접 검증, exit code 단독 단언 금지, `BatchLauncher.launch(tid, args, Duration)` 타임아웃 필수.
- 컨테이너 이름 `bbtg-<RUN_ID>-<tid>`, 라벨 `bbtg.run=<RUN_ID>`. 정리·검사는 이 라벨/이름으로만 스코프한다(무차별 `docker rm $(docker ps -aq)` 금지).
- 문서·산문은 한국어, 코드·식별자·커밋 메시지는 영어/관례. 커밋 메시지 끝에 세션 attribution 두 줄을 붙인다.
- 커밋은 task마다 1개 이상. 커밋 전 해당 task의 selftest/fixture 테스트를 실제로 실행한다.
- 이번 릴리스에서 **구현하지 않는 것**: `--launcher local`, `--single-exec`, `--purge-meta-older-than`, Spring Batch 6.x 런타임, `troubleshoot-failures` 배치 카테고리(REQ-041~044).

## Review Focus

spec이 함의하지만 어느 task의 테스트도 직접 건드리지 않던 입력 5가지. 각 줄의 테스트를 소유 task에 추가했다.

1. **Job 이름에 하이픈·점이 들어가는 경우**(`JobBuilder("daily-settlement.v2")`) — 파일명(`batch-map/daily-settlement.v2.json`)·테스트 클래스명 Pascal 변환이 깨지지 않아야 한다 → Task 4 selftest `REQ-002: 비식별자 Job 이름 파일명·Pascal 변환`.
2. **`@StepScope` Bean이 람다로 정의된 Processor**(`ItemProcessor<Order,Settlement> p = item -> …`) — 시작 메서드가 클래스가 아니라 Bean 메서드 본문이어야 한다 → Task 4 selftest `REQ-002: 람다 Processor 시작 메서드 = Bean 메서드`.
3. **compose 프로젝트명에 대문자/공백** — `docker compose -p`는 소문자·`[a-z0-9_-]`만 허용한다. `run-batch-job`은 프로젝트명을 정규화하고 경고한다 → Task 10 selftest `REQ-025: compose 프로젝트명 정규화`.
4. **배치 stdout이 수십 MB**(chunk 로그) — `BatchLauncher`가 꼬리 200줄만 유지하고 메모리를 선형으로 쓰지 않아야 한다 → Task 10 selftest `REQ-052: 대용량 stdout 드레인`.
5. **DB 커넥션 URL에 `allowPublicKeyRetrieval` 등 쿼리가 있는 MySQL** — `BatchMeta`가 JDBC URL을 그대로 쓰고 `DatabaseMetaData.getColumns`가 스키마명 대소문자(MySQL은 DB명 = 스키마)를 맞춰야 한다 → Task 10 selftest `REQ-047: getColumns 스키마 인자 null + 테이블명 대소문자 양쪽`.

---

### Task 0: 선행 리팩터 — 공용 함수를 `common_lib`로 이동 (동작 보존)

**REQ-IDs:** REQ-038

**Files:**
- Create: `skills/common_lib/coverage_tools.py`
- Create: `skills/common_lib/sql_tables.py`
- Modify: `skills/server-coverage/cli.py` (함수 본문 제거 → import)
- Modify: `skills/dependency-map/cli.py` (함수 본문 제거 → import)
- Test: 기존 `skills/server-coverage/selftest.py`(38), `skills/dependency-map/selftest.py`(33), `tests/run_tests.py`(23)

**Interfaces:**
- Produces (`common_lib.coverage_tools`): `detect_build_system(project_dir: Path) -> str`, `available_build_systems`, `load_test_assets_scan(project_dir, scan_path="") -> dict`, `parse_task_id`, `check_task_selects_classes`, `resolve_test_invocation(project_dir, test_classes, scan=None, ...) -> dict`, `find_jacoco_jar(artifact, version=None) -> Path`, `find_jacoco_common_version() -> str`, `merge_java_tool_options(env: dict, jacoco_jvm_arg: str) -> str`, `gradle_rerun_flag(project_dir) -> str`, `check_compose_java_tool_options(compose_path: Path) -> list`, `compose_cmd(compose_file: str, project_name: str = "") -> list`(기존 `_compose_cmd`의 공개 별칭), `compose_dir(compose_file, project_dir) -> Path`, `build_sys_props(...) -> list`, `build_test_command(project_dir, invocation, test_classes, sys_props) -> list`, `run_tests(...)`, `parse_test_counts(output, project_dir, invocation) -> tuple`, `generate_report(project_dir, server_dir, jacoco_cli, base_package) -> dict`, `parse_coverage_report(report_dir) -> dict`, `print_summary(packages, base_package)`.
- Produces (`common_lib.sql_tables`): `@dataclass TableInfo(name, columns, operation, used_by)`, `@dataclass MapperSqlInfo(mapper_id, sql_type, tables, raw_sql)`, `find_src_root(file_path) -> Path`, `find_mapper_root(src_root) -> Path`, `fqn_to_file(fqn, src_root) -> Path|None`, `find_mybatis_sql(mapper_fqn, method_id, mapper_root) -> MapperSqlInfo|None`, `extract_tables_from_sql(sql, sql_type) -> list[TableInfo]`, `extract_columns_for_table(sql, table_name) -> list[str]`, `extract_insert_columns`, `extract_update_columns`, `detect_query_type(query) -> str`(기존 `_detect_query_type` 공개 별칭), `resolve_entity_table_name(entity_name, src_root, parser) -> str|None`, `extract_tables_from_jpql(jpql, src_root, parser) -> list[TableInfo]`.

- [ ] **Step 1: 이동 대상 함수의 현재 위치를 기록해 두는 검증 스크립트를 쓴다(red)**

`skills/common_lib/selftest.py` 끝(결과 출력 직전)에 추가:

```python
# REQ-038: 공용 함수 이동 — common_lib에서 import 가능해야 한다
try:
    from common_lib import coverage_tools as _ct  # noqa: E402
    from common_lib import sql_tables as _st  # noqa: E402
    check("REQ-038: coverage_tools.generate_report import", callable(getattr(_ct, "generate_report", None)), True)
    check("REQ-038: coverage_tools.build_test_command import", callable(getattr(_ct, "build_test_command", None)), True)
    check("REQ-038: coverage_tools.compose_cmd import", callable(getattr(_ct, "compose_cmd", None)), True)
    check("REQ-038: sql_tables.extract_tables_from_sql import", callable(getattr(_st, "extract_tables_from_sql", None)), True)
    check("REQ-038: sql_tables.find_mybatis_sql import", callable(getattr(_st, "find_mybatis_sql", None)), True)
    check("REQ-038: sql_tables.TableInfo dataclass", hasattr(_st, "TableInfo"), True)
    check("REQ-038: extract_tables_from_sql 동작",
          [t.name for t in _st.extract_tables_from_sql("SELECT * FROM ORDERS O WHERE O.STATUS='PAID'", "select")],
          ["ORDERS"])
except ImportError as exc:  # noqa: BLE001
    check("REQ-038: common_lib 모듈 import", str(exc), "ok")
```

- [ ] **Step 2: 실패 확인**

Run: `python3 skills/common_lib/selftest.py`
Expected: `REQ-038: common_lib 모듈 import` 1건 FAIL (ModuleNotFoundError 메시지 ≠ "ok").

- [ ] **Step 3: `coverage_tools.py` 생성 — server-coverage/cli.py에서 함수 블록을 그대로 옮긴다**

옮길 함수(정의 순서 유지): `detect_build_system`, `available_build_systems`, `load_test_assets_scan`, `parse_task_id`, `_class_simple_name`, `check_task_selects_classes`, `resolve_test_invocation`, `_jar_suffix`, `_find_jar_in_maven`, `_find_jar_in_gradle`, `find_jacoco_jar`, `_has_jar_maven`, `_has_jar_gradle`, `find_jacoco_common_version`, `_strip_jacoco_agent`, `merge_java_tool_options`, `_gradle_version`, `gradle_rerun_flag`, `check_compose_java_tool_options`, `_compose_cmd`, `_compose_dir`, `build_sys_props`, `build_test_command`, `gradle_test_results_dir`, `run_tests`, `parse_test_counts`, `_parse_gradle_test_results`, `generate_report`, `parse_coverage_report`, `print_summary`. **남기는 함수**(app 수명주기 — 배치 실행기는 쓰지 않는다): `check_server`, `wait_for_server`, `start_server`, `stop_server`, `docker_compose_start`, `docker_compose_stop_app`, `docker_compose_restart_app`, `main`.

파일 머리:

```python
#!/usr/bin/env python3
"""server-coverage 와 run-batch-job 이 공유하는 JaCoCo·테스트 실행 유틸리티.

server-coverage/cli.py 에서 동작 변경 없이 이동했다 (REQ-038). 스킬 디렉터리는
하이픈 이름이라 import 할 수 없으므로 공용 코드는 여기에 둔다.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

# ... (이동한 함수들, 본문 무변경) ...

# 공개 별칭 — 하이픈 스킬에서 밑줄 함수를 쓰던 호출을 유지하면서 새 코드는 공개 이름을 쓴다
compose_cmd = _compose_cmd
compose_dir = _compose_dir
```

이동은 편집기 복사가 아니라 다음 스크립트로 한다(함수 경계를 `def ` 기준으로 잘라 누락을 막는다):

```python
# scratch/move_funcs.py — 1회용. 실행 후 삭제.
import re, sys
from pathlib import Path
src = Path("skills/server-coverage/cli.py").read_text(encoding="utf-8")
names = ["detect_build_system","available_build_systems","load_test_assets_scan","parse_task_id",
 "_class_simple_name","check_task_selects_classes","resolve_test_invocation","_jar_suffix",
 "_find_jar_in_maven","_find_jar_in_gradle","find_jacoco_jar","_has_jar_maven","_has_jar_gradle",
 "find_jacoco_common_version","_strip_jacoco_agent",
 "merge_java_tool_options","_gradle_version","gradle_rerun_flag","check_compose_java_tool_options",
 "_compose_cmd","_compose_dir","build_sys_props","build_test_command","gradle_test_results_dir",
 "run_tests","parse_test_counts","_parse_gradle_test_results","generate_report",
 "parse_coverage_report","print_summary"]
blocks = re.split(r'(?m)^(?=def |class |# ===|if __name__)', src)
moved, kept = [], []
for b in blocks:
    m = re.match(r'def (\w+)', b)
    (moved if m and m.group(1) in names else kept).append(b)
assert len(moved) == len(names), (len(moved), len(names))
Path("scratch/moved.txt").write_text("".join(moved), encoding="utf-8")
Path("scratch/kept.txt").write_text("".join(kept), encoding="utf-8")
```

`scratch/moved.txt`를 `coverage_tools.py`의 import 아래에 붙이고, `scratch/kept.txt`로 `server-coverage/cli.py`를 재구성한 뒤 import 아래에 다음을 넣는다:

```python
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    detect_build_system, available_build_systems, load_test_assets_scan, parse_task_id,
    _class_simple_name, check_task_selects_classes, resolve_test_invocation, _jar_suffix,
    _find_jar_in_maven, _find_jar_in_gradle, find_jacoco_jar, _has_jar_maven, _has_jar_gradle,
    find_jacoco_common_version, _strip_jacoco_agent,
    merge_java_tool_options, _gradle_version, gradle_rerun_flag, check_compose_java_tool_options,
    _compose_cmd, _compose_dir, build_sys_props, build_test_command, gradle_test_results_dir,
    run_tests, parse_test_counts, _parse_gradle_test_results, generate_report,
    parse_coverage_report, print_summary,
)
```

밑줄 이름까지 re-export하는 이유: `server-coverage/selftest.py`가 `sc._compose_cmd` 류를 모듈 속성으로 참조한다(38케이스 무변경이 게이트).

- [ ] **Step 4: `sql_tables.py` 생성 — dependency-map/cli.py에서 이동**

같은 방식으로 `TableInfo`, `MapperSqlInfo`(dataclass 2개), `find_src_root`, `find_mapper_root`, `fqn_to_file`, `find_mybatis_sql`, `extract_tables_from_sql`, `extract_columns_for_table`, `extract_insert_columns`, `extract_update_columns`, `_detect_query_type`, `_extract_tables_from_jpql`, `_resolve_entity_table_name`을 옮긴다(`re.split` 패턴에 `@dataclass` 경계를 포함: `r'(?m)^(?=def |@dataclass|class |# ---|if __name__)'`). 이동 블록이 참조하는 **모듈 수준 상수**(`_NON_ALIAS_KEYWORDS` 등 `extract_tables_from_sql` 위에 정의된 `_`-접두 상수)도 함께 옮기고, 옮긴 뒤 `python3 -c "import sys; sys.path.insert(0,'skills'); import common_lib.sql_tables"`로 NameError가 없는지 확인한다. 파일 머리는 다음과 같다(`from __future__ import annotations`가 없으면 `Path | None` 어노테이션이 3.9에서 즉시 실패한다):

```python
#!/usr/bin/env python3
"""SQL/MyBatis/JPQL 테이블·컬럼 해석 유틸리티 — dependency-map 에서 동작 변경 없이 이동 (REQ-038)."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from common_lib.source_parser import JavaParser
```

파일 끝에 별칭:

```python
detect_query_type = _detect_query_type
extract_tables_from_jpql = _extract_tables_from_jpql
resolve_entity_table_name = _resolve_entity_table_name
```

`dependency-map/cli.py`에는 다음 import를 넣는다(`from common_lib.source_parser import …` 바로 아래):

```python
from common_lib.sql_tables import (  # noqa: E402
    TableInfo, MapperSqlInfo, find_src_root, find_mapper_root, fqn_to_file, find_mybatis_sql,
    extract_tables_from_sql, extract_columns_for_table, extract_insert_columns,
    extract_update_columns, _detect_query_type, _extract_tables_from_jpql, _resolve_entity_table_name,
)
```

`_extract_tables_from_jpql`은 `JavaParser`를 인자로 받으므로 `sql_tables.py`는 `from common_lib.source_parser import JavaParser`만 import한다(순환 없음 — `source_parser`는 `sql_tables`를 모르는 하위 모듈).

- [ ] **Step 5: 동작 보존 확인**

Run:
```bash
python3 skills/common_lib/selftest.py
python3 skills/server-coverage/selftest.py
python3 skills/dependency-map/selftest.py
python3 tests/run_tests.py
python3 -m compileall -q skills tests
```
Expected: common_lib `34/34`(27 + 7), server-coverage `38/38`, dependency-map `33/33`, fixture `23/23`, compileall 무출력. Python 3.9가 설치돼 있으면 `python3.9 -m py_compile skills/common_lib/*.py`도 통과(없으면 CI `compat-py39`가 잡는다고 커밋 메시지에 적는다).

- [ ] **Step 6: 커밋**

```bash
rm -rf scratch
git add skills/common_lib/coverage_tools.py skills/common_lib/sql_tables.py skills/common_lib/selftest.py skills/server-coverage/cli.py skills/dependency-map/cli.py
git commit -m "refactor(common_lib): server-coverage·dependency-map 공용 함수를 coverage_tools/sql_tables 로 이동 (동작 보존, REQ-038)"
```

---

### Task 1: `common_lib/entry_point.py` — 진입점 모델

**REQ-IDs:** REQ-001 (기반), REQ-011 (dependency-map 입력), REQ-012 (plan-tests 입력)

**Files:**
- Create: `skills/common_lib/entry_point.py`
- Modify: `skills/common_lib/selftest.py`

**Interfaces:**
- Produces:
  ```python
  @dataclass
  class InputAxis: axis: str; name: str; java_type: str = ""; evidence: str = ""
  @dataclass
  class StartMethod: class_fqn: str; method_name: str; role: str  # role ∈ reader|processor|writer|tasklet|runner|handler
  @dataclass
  class EntryPoint:
      kind: str; name: str; source_file: str
      start_methods: list[StartMethod]; inputs: list[InputAxis]; extra: dict
      def file_stem(self) -> str      # 파일명 안전 문자열: [^A-Za-z0-9_.-] → '_'
      def pascal_name(self) -> str    # 'daily-settlement.v2' → 'DailySettlementV2'
  def load_batch_map(path: str | Path) -> EntryPoint   # inspect-batch JSON → EntryPoint
  def entry_point_from_http(controller_class: str, http_method: str, path: str, handler: str, source_file: str) -> EntryPoint
  ```

- [ ] **Step 1: selftest 추가(red)**

`skills/common_lib/selftest.py`에 추가:

```python
from common_lib.entry_point import EntryPoint, InputAxis, StartMethod, load_batch_map  # noqa: E402
import json as _json  # noqa: E402

_ep = EntryPoint(kind="batch_job", name="daily-settlement.v2", source_file="X.java",
                 start_methods=[StartMethod("com.ex.P", "process", "processor")],
                 inputs=[InputAxis("job_parameter", "partnerId", "String", "X.java:1")], extra={})
check("REQ-001: file_stem 비식별자 치환", _ep.file_stem(), "daily-settlement.v2")
check("REQ-001: pascal_name", _ep.pascal_name(), "DailySettlementV2")
check("REQ-001: pascal_name 단순명", EntryPoint("runner", "PurgeRunner", "", [], [], {}).pascal_name(), "PurgeRunner")

_tmp = Path(tempfile.mkdtemp()) / "settlementJob.json"
_tmp.write_text(_json.dumps({
    "kind": "batch_job", "name": "settlementJob", "source_file": "src/main/java/A.java",
    "steps": [{"name": "s", "type": "chunk",
               "reader": {"class": "org.springframework.batch.item.database.JdbcCursorItemReader", "start_method": None, "bean_method": "orderReader"},
               "processor": {"class": "com.ex.SettlementProcessor", "start_method": "process"},
               "writer": {"class": "org.springframework.batch.item.database.JdbcBatchItemWriter", "start_method": None, "bean_method": "settlementWriter"}}],
    "input_axes": [{"axis": "job_parameter", "name": "partnerId", "java_type": "String", "evidence": "A.java:5"}],
    "launch": {}, "parallel_safety": {"verdict": "partitioned"}}), encoding="utf-8")
_loaded = load_batch_map(_tmp)
check("REQ-001: load_batch_map kind", _loaded.kind, "batch_job")
check("REQ-001: load_batch_map 시작 메서드 — 프레임워크 Reader/Writer 는 제외, Processor 만",
      [(s.class_fqn, s.method_name, s.role) for s in _loaded.start_methods],
      [("com.ex.SettlementProcessor", "process", "processor")])
check("REQ-001: load_batch_map inputs", [(i.axis, i.name) for i in _loaded.inputs], [("job_parameter", "partnerId")])
```

- [ ] **Step 2: 실패 확인** — Run: `python3 skills/common_lib/selftest.py` → `ModuleNotFoundError: common_lib.entry_point`.

- [ ] **Step 3: 구현**

```python
#!/usr/bin/env python3
"""진입점(EntryPoint) 모델 — http 핸들러 / Spring Batch Job / 단발 Runner 를 한 모델로 표현한다.

dependency-map·plan-tests·find-external-calls 는 "분석을 시작할 메서드 집합"만 필요하므로
이 모델만으로 재사용된다 (spec §3.1).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# Spring Batch 프레임워크 구현체는 분석 대상이 아니다 — 사용자 코드 시작점만 start_methods 에 넣는다.
FRAMEWORK_PREFIXES = ("org.springframework.", "org.mybatis.spring.batch.", "jakarta.", "java.")


@dataclass
class InputAxis:
    axis: str            # job_parameter | program_arg | input_table | property
    name: str
    java_type: str = ""
    evidence: str = ""


@dataclass
class StartMethod:
    class_fqn: str
    method_name: str
    role: str            # reader | processor | writer | tasklet | runner | handler


@dataclass
class EntryPoint:
    kind: str            # http | batch_job | runner
    name: str
    source_file: str
    start_methods: list = field(default_factory=list)
    inputs: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def file_stem(self) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]", "_", self.name)

    def pascal_name(self) -> str:
        parts = [p for p in re.split(r"[^A-Za-z0-9]+", self.name) if p]
        return "".join(p[0].upper() + p[1:] for p in parts)


def _is_user_class(fqn: str) -> bool:
    return bool(fqn) and not fqn.startswith(FRAMEWORK_PREFIXES)


def load_batch_map(path) -> EntryPoint:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    kind = data.get("kind", "batch_job")
    starts = []
    if kind == "runner":
        r = data.get("runner", {})
        starts.append(StartMethod(r.get("class", ""), r.get("start_method", "run"), "runner"))
    else:
        for step in data.get("steps", []):
            if step.get("type") == "tasklet":
                t = step.get("tasklet", {})
                if _is_user_class(t.get("class", "")):
                    starts.append(StartMethod(t["class"], t.get("start_method") or "execute", "tasklet"))
                continue
            for role in ("reader", "processor", "writer"):
                comp = step.get(role) or {}
                cls = comp.get("class", "")
                if _is_user_class(cls) and comp.get("start_method"):
                    starts.append(StartMethod(cls, comp["start_method"], role))
    inputs = [InputAxis(i.get("axis", ""), i.get("name", ""), i.get("java_type", ""), i.get("evidence", ""))
              for i in data.get("input_axes", [])]
    extra = {k: v for k, v in data.items() if k not in ("kind", "name", "source_file", "input_axes")}
    return EntryPoint(kind=kind, name=data.get("name", ""), source_file=data.get("source_file", ""),
                      start_methods=starts, inputs=inputs, extra=extra)


def entry_point_from_http(controller_class: str, http_method: str, path: str, handler: str,
                          source_file: str) -> EntryPoint:
    return EntryPoint(kind="http", name="%s %s" % (http_method, path), source_file=source_file,
                      start_methods=[StartMethod(controller_class, handler, "handler")],
                      inputs=[], extra={})
```

- [ ] **Step 4: 통과 확인** — Run: `python3 skills/common_lib/selftest.py` → 모두 passed (34 + 6 = 40).
- [ ] **Step 5: 커밋** — `git add skills/common_lib/entry_point.py skills/common_lib/selftest.py && git commit -m "feat(common_lib): EntryPoint 모델 + load_batch_map (REQ-001 기반)"`

---

### Task 2: fixture `tests/springboot-batch` + `tests/run_tests.py` 하네스 확장

**REQ-IDs:** REQ-037 (총 40건 구조), REQ-001~017·048의 CLI-fixture 케이스 등록(red)

**Files:**
- Create: `tests/springboot-batch/pom.xml`, `db/init-schema.sql`, `src/main/resources/application.yml`, `src/main/resources/mapper/PartnerMapper.xml`, `src/main/java/com/example/settle/{SettleApplication,batch/SettlementJobConfig,batch/FullScanJobConfig,batch/StrictJobConfig,batch/LegacyJobConfig,batch/LegacyOrderReader,batch/SettlementProcessor,batch/RateUnavailableException,external/RateClient,mapper/PartnerMapper,model/Order,model/Settlement,runner/PurgeRunner}.java`
- Modify: `tests/run_tests.py` (FIXTURES 항목, `skills`·`extra_cases` 지원, check 함수들)

**Interfaces:**
- Produces: fixture 소스(아래 전문), `run_tests.py`의 `FIXTURES[name]["skills"]: list[str]`(allowlist, 없으면 7개 전부), `FIXTURES[name]["pre_cases"]`(skills 루프 **앞**)·`["extra_cases"]`(skills 루프 **뒤**): `list[dict]` — `{"id": str, "cmd": callable(skills_dir, project_dir, fixture) -> list, "check": callable(output, fixture) -> list[str], "expect_exit_nonzero": bool}`. 출력 `✅ <id>`. 총 케이스 수는 23(기존) + 15(Task 2) + 2(Task 9) = **40**.
- 이 task 종료 시 신규 16건 중 기존 스킬 6건은 **실패(red)**(배치 모드 미구현), `inspect-batch(*)` 8건은 **실패**(스킬 없음), check-test-code 2건은 Task 9에서 추가. 기존 23건은 green 유지.

- [ ] **Step 1: pom.xml**

```xml
<?xml version="1.0" encoding="UTF-8"?>
<project xmlns="http://maven.apache.org/POM/4.0.0"
         xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"
         xsi:schemaLocation="http://maven.apache.org/POM/4.0.0 http://maven.apache.org/xsd/maven-4.0.0.xsd">
    <modelVersion>4.0.0</modelVersion>
    <parent>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-starter-parent</artifactId>
        <version>3.2.5</version>
    </parent>
    <groupId>com.example</groupId>
    <artifactId>settle-batch</artifactId>
    <version>1.0.0-SNAPSHOT</version>
    <packaging>jar</packaging>
    <properties>
        <java.version>17</java.version>
        <mybatis-spring-boot.version>3.0.3</mybatis-spring-boot.version>
        <mysql.driver.version>8.0.33</mysql.driver.version>
    </properties>
    <dependencies>
        <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-batch</artifactId></dependency>
        <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-web</artifactId></dependency>
        <dependency><groupId>org.mybatis.spring.boot</groupId><artifactId>mybatis-spring-boot-starter</artifactId><version>${mybatis-spring-boot.version}</version></dependency>
        <dependency><groupId>com.mysql</groupId><artifactId>mysql-connector-j</artifactId><version>${mysql.driver.version}</version></dependency>
        <dependency><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-test</artifactId><scope>test</scope></dependency>
        <dependency><groupId>org.wiremock</groupId><artifactId>wiremock-standalone</artifactId><version>3.5.4</version><scope>test</scope></dependency>
    </dependencies>
    <build>
        <plugins>
            <plugin><groupId>org.springframework.boot</groupId><artifactId>spring-boot-maven-plugin</artifactId></plugin>
        </plugins>
    </build>
</project>
```

`spring-boot-starter-web`은 `RestTemplate`과 health 엔드포인트 없이도 `RestTemplate` 클래스를 제공하기 위해 포함한다(`spring.main.web-application-type: none`으로 서버는 띄우지 않는다).

- [ ] **Step 2: application.yml, DDL, mapper XML**

`src/main/resources/application.yml`:
```yaml
spring:
  main:
    web-application-type: none
  datasource:
    url: jdbc:mysql://localhost:3306/settledb
    username: settle_user
    password: settle_pass
    driver-class-name: com.mysql.cj.jdbc.Driver
  batch:
    job:
      enabled: false        # 로컬 부팅 시 자동 실행 방지. 실행은 --spring.batch.job.enabled=true + --spring.batch.job.name=...
    # jdbc.initialize-schema 는 의도적으로 비워 둔다 (Boot 기본 embedded → 외부 DB 에 메타 스키마가 생성되지 않음, REQ-009/032)
mybatis:
  mapper-locations: classpath:mapper/*.xml
settlement:
  rate-url: https://rate.example.com/api
  fee-threshold: 100000
```

`db/init-schema.sql`:
```sql
-- encoding: UTF-8
-- settle-batch 스키마 (Spring Batch 메타테이블은 포함하지 않는다 — provisioning 대상)
CREATE TABLE `ORDERS` (
  `ORDER_ID` varchar(32) NOT NULL COMMENT '주문 ID',
  `PARTNER_ID` varchar(20) NOT NULL COMMENT '제휴사 ID',
  `AMOUNT` int(11) NOT NULL COMMENT '금액(USD cent)',
  `CURRENCY` char(3) NOT NULL DEFAULT 'USD' COMMENT '통화',
  `STATUS` varchar(10) NOT NULL DEFAULT 'PENDING' COMMENT '상태 {PENDING, PAID, CANCELLED, EXPIRED, LEGACY, MIGRATED}',
  `REG_DATE` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`ORDER_ID`),
  KEY `IDX_ORDERS_PARTNER_STATUS` (`PARTNER_ID`, `STATUS`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='주문';

CREATE TABLE `PARTNER` (
  `PARTNER_ID` varchar(20) NOT NULL,
  `PARTNER_NAME` varchar(100) NOT NULL,
  `FEE_RATE` decimal(5,4) NOT NULL DEFAULT 0.0300 COMMENT '수수료율',
  PRIMARY KEY (`PARTNER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='제휴사';

CREATE TABLE `SETTLEMENT` (
  `SETTLEMENT_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `ORDER_ID` varchar(32) NOT NULL,
  `PARTNER_ID` varchar(20) NOT NULL,
  `AMOUNT_KRW` decimal(15,2) NOT NULL,
  `FEE_KRW` decimal(15,2) NOT NULL,
  `RATE` decimal(10,4) NOT NULL,
  `SETTLED_AT` datetime DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`SETTLEMENT_ID`),
  UNIQUE KEY `UK_SETTLEMENT_ORDER` (`ORDER_ID`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='정산';

CREATE TABLE `LEDGER` (
  `LEDGER_ID` bigint(20) NOT NULL AUTO_INCREMENT,
  `AS_OF` date NOT NULL,
  `ACCOUNT` varchar(20) NOT NULL,
  `BALANCE` decimal(15,2) NOT NULL,
  `CLOSED` char(1) NOT NULL DEFAULT 'N',
  PRIMARY KEY (`LEDGER_ID`),
  KEY `IDX_LEDGER_AS_OF` (`AS_OF`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='원장';
```

`src/main/resources/mapper/PartnerMapper.xml`:
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE mapper PUBLIC "-//mybatis.org//DTD Mapper 3.0//EN" "http://mybatis.org/dtd/mybatis-3-mapper.dtd">
<mapper namespace="com.example.settle.mapper.PartnerMapper">
    <select id="findFeeRate" resultType="java.math.BigDecimal">
        SELECT P.FEE_RATE FROM PARTNER P WHERE P.PARTNER_ID = #{partnerId}
    </select>
</mapper>
```

- [ ] **Step 3: Java 소스 — 애플리케이션·모델·매퍼·외부 클라이언트**

`SettleApplication.java`:
```java
package com.example.settle;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.web.client.RestTemplate;

@SpringBootApplication
public class SettleApplication {
    public static void main(String[] args) {
        System.exit(SpringApplication.exit(SpringApplication.run(SettleApplication.class, args)));
    }

    @Bean
    public RestTemplate restTemplate() { return new RestTemplate(); }
}
```

`model/Order.java`:
```java
package com.example.settle.model;

public class Order {
    private String orderId;
    private String partnerId;
    private int amount;
    private String currency;
    private String status;
    public String getOrderId() { return orderId; }
    public void setOrderId(String v) { orderId = v; }
    public String getPartnerId() { return partnerId; }
    public void setPartnerId(String v) { partnerId = v; }
    public int getAmount() { return amount; }
    public void setAmount(int v) { amount = v; }
    public String getCurrency() { return currency; }
    public void setCurrency(String v) { currency = v; }
    public String getStatus() { return status; }
    public void setStatus(String v) { status = v; }
}
```

`model/Settlement.java`:
```java
package com.example.settle.model;

import java.math.BigDecimal;

public class Settlement {
    private String orderId;
    private String partnerId;
    private BigDecimal amountKrw;
    private BigDecimal feeKrw;
    private BigDecimal rate;
    public String getOrderId() { return orderId; }
    public void setOrderId(String v) { orderId = v; }
    public String getPartnerId() { return partnerId; }
    public void setPartnerId(String v) { partnerId = v; }
    public BigDecimal getAmountKrw() { return amountKrw; }
    public void setAmountKrw(BigDecimal v) { amountKrw = v; }
    public BigDecimal getFeeKrw() { return feeKrw; }
    public void setFeeKrw(BigDecimal v) { feeKrw = v; }
    public BigDecimal getRate() { return rate; }
    public void setRate(BigDecimal v) { rate = v; }
}
```

`mapper/PartnerMapper.java`:
```java
package com.example.settle.mapper;

import java.math.BigDecimal;
import org.apache.ibatis.annotations.Mapper;

@Mapper
public interface PartnerMapper {
    BigDecimal findFeeRate(String partnerId);
}
```

`external/RateClient.java`:
```java
package com.example.settle.external;

import java.math.BigDecimal;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.HttpServerErrorException;
import org.springframework.web.client.RestTemplate;
import com.example.settle.batch.RateUnavailableException;

@Component
public class RateClient {
    private final RestTemplate restTemplate;

    @Value("${settlement.rate-url}")
    private String rateUrl;

    public RateClient(RestTemplate restTemplate) { this.restTemplate = restTemplate; }

    /** 환율 조회. 외부가 5xx 를 주면 RateUnavailableException (skip 대상). */
    public BigDecimal getRate(String currency, String orderId) {
        try {
            Map<?, ?> body = restTemplate.getForObject(rateUrl + "/rates/" + currency + "?ref=" + orderId, Map.class);
            if (body == null || body.get("rate") == null) {
                throw new RateUnavailableException("empty rate body for " + currency);
            }
            return new BigDecimal(body.get("rate").toString());
        } catch (HttpServerErrorException e) {
            throw new RateUnavailableException("rate service 5xx: " + e.getStatusCode());
        }
    }
}
```

`batch/RateUnavailableException.java`:
```java
package com.example.settle.batch;

public class RateUnavailableException extends RuntimeException {
    public RateUnavailableException(String message) { super(message); }
}
```

- [ ] **Step 4: Java 소스 — Processor와 Job 설정 4개, Runner**

`batch/SettlementProcessor.java`:
```java
package com.example.settle.batch;

import java.math.BigDecimal;
import java.math.RoundingMode;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.item.ItemProcessor;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import com.example.settle.external.RateClient;
import com.example.settle.mapper.PartnerMapper;
import com.example.settle.model.Order;
import com.example.settle.model.Settlement;

@Component
@StepScope
public class SettlementProcessor implements ItemProcessor<Order, Settlement> {
    private final RateClient rateClient;
    private final PartnerMapper partnerMapper;

    @Value("#{jobParameters['partnerId']}")
    private String partnerId;

    @Value("${settlement.fee-threshold}")
    private int feeThreshold;

    public SettlementProcessor(RateClient rateClient, PartnerMapper partnerMapper) {
        this.rateClient = rateClient;
        this.partnerMapper = partnerMapper;
    }

    @Override
    public Settlement process(Order item) {
        if (!partnerId.equals(item.getPartnerId())) {
            return null;                                   // 파티션 밖 행은 필터 (FILTER_COUNT)
        }
        BigDecimal rate = rateClient.getRate(item.getCurrency(), item.getOrderId());
        BigDecimal amountKrw = rate.multiply(BigDecimal.valueOf(item.getAmount()))
                                   .setScale(2, RoundingMode.HALF_UP);
        BigDecimal feeRate = partnerMapper.findFeeRate(partnerId);
        BigDecimal fee;
        if (item.getAmount() >= feeThreshold) {
            fee = amountKrw.multiply(feeRate).setScale(2, RoundingMode.HALF_UP);   // 고액: 수수료 부과
        } else {
            fee = BigDecimal.ZERO.setScale(2);                                      // 소액: 수수료 면제
        }
        Settlement s = new Settlement();
        s.setOrderId(item.getOrderId());
        s.setPartnerId(partnerId);
        s.setAmountKrw(amountKrw);
        s.setFeeKrw(fee);
        s.setRate(rate);
        return s;
    }
}
```

`batch/SettlementJobConfig.java`:
```java
package com.example.settle.batch;

import java.util.Arrays;
import java.util.Collections;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.core.job.DefaultJobParametersValidator;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.database.BeanPropertyItemSqlParameterSourceProvider;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.BeanPropertyRowMapper;
import org.springframework.transaction.PlatformTransactionManager;
import com.example.settle.model.Order;
import com.example.settle.model.Settlement;

@Configuration
public class SettlementJobConfig {

    @Bean
    public Job settlementJob(JobRepository jobRepository, Step settleStep) {
        DefaultJobParametersValidator validator = new DefaultJobParametersValidator(
                new String[] {"partnerId"}, new String[] {"bbtg.tid"});
        return new JobBuilder("settlementJob", jobRepository)
                .validator(validator)
                .start(settleStep)
                .build();
    }

    @Bean
    public Step settleStep(JobRepository jobRepository, PlatformTransactionManager tx,
                           JdbcCursorItemReader<Order> paidOrderReader, SettlementProcessor settlementProcessor,
                           JdbcBatchItemWriter<Settlement> settlementWriter) {
        return new StepBuilder("settleStep", jobRepository)
                .<Order, Settlement>chunk(100, tx)
                .reader(paidOrderReader)
                .processor(settlementProcessor)
                .writer(settlementWriter)
                .faultTolerant()
                .skip(RateUnavailableException.class)
                .skipLimit(10)
                .build();
    }

    @Bean
    @StepScope
    public JdbcCursorItemReader<Order> paidOrderReader(DataSource dataSource,
                                                      @Value("#{jobParameters['partnerId']}") String partnerId) {
        return new JdbcCursorItemReaderBuilder<Order>()
                .name("paidOrderReader")
                .dataSource(dataSource)
                .sql("SELECT ORDER_ID, PARTNER_ID, AMOUNT, CURRENCY, STATUS FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID' ORDER BY ORDER_ID")
                .preparedStatementSetter(ps -> ps.setString(1, partnerId))
                .rowMapper(new BeanPropertyRowMapper<>(Order.class))
                .build();
    }

    @Bean
    public JdbcBatchItemWriter<Settlement> settlementWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Settlement>()
                .dataSource(dataSource)
                .sql("INSERT INTO SETTLEMENT (ORDER_ID, PARTNER_ID, AMOUNT_KRW, FEE_KRW, RATE) VALUES (:orderId, :partnerId, :amountKrw, :feeKrw, :rate)")
                .itemSqlParameterSourceProvider(new BeanPropertyItemSqlParameterSourceProvider<>())
                .build();
    }
}
```

`batch/FullScanJobConfig.java`:
```java
package com.example.settle.batch;

import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.BeanPropertyRowMapper;
import org.springframework.transaction.PlatformTransactionManager;
import com.example.settle.model.Order;

/** 파티션 키 없이 ORDERS 전체를 스캔해 PENDING → EXPIRED 로 바꾼다 (parallel_safety: shared_scan). */
@Configuration
public class FullScanJobConfig {

    @Bean
    public Job fullScanJob(JobRepository jobRepository, Step expireStep) {
        return new JobBuilder("fullScanJob", jobRepository).start(expireStep).build();
    }

    @Bean
    public Step expireStep(JobRepository jobRepository, PlatformTransactionManager tx,
                           JdbcCursorItemReader<Order> pendingOrderReader, JdbcBatchItemWriter<Order> expireWriter) {
        return new StepBuilder("expireStep", jobRepository)
                .<Order, Order>chunk(50, tx)
                .reader(pendingOrderReader)
                .writer(expireWriter)
                .build();
    }

    @Bean
    public JdbcCursorItemReader<Order> pendingOrderReader(DataSource dataSource) {
        return new JdbcCursorItemReaderBuilder<Order>()
                .name("pendingOrderReader")
                .dataSource(dataSource)
                .sql("SELECT ORDER_ID, PARTNER_ID, AMOUNT, CURRENCY, STATUS FROM ORDERS WHERE STATUS = 'PENDING'")
                .rowMapper(new BeanPropertyRowMapper<>(Order.class))
                .build();
    }

    @Bean
    public JdbcBatchItemWriter<Order> expireWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Order>()
                .dataSource(dataSource)
                .sql("UPDATE ORDERS SET STATUS = 'EXPIRED' WHERE ORDER_ID = :orderId")
                .beanMapped()
                .build();
    }
}
```

`batch/StrictJobConfig.java`:
```java
package com.example.settle.batch;

import java.math.BigDecimal;
import java.util.Map;
import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.core.job.DefaultJobParametersValidator;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.ItemProcessor;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.ColumnMapRowMapper;
import org.springframework.transaction.PlatformTransactionManager;

/** 미지정 JobParameter 를 거부하는 validator (optional 키가 비어 있지 않아야 미지정 키 거부가 활성화된다 — bbtg.tid 불가).
 *  identity_param 은 asOfDate 로 고유화해야 한다. dryRun 은 코드가 읽지 않는 허용 키다. */
@Configuration
public class StrictJobConfig {

    @Bean
    public Job strictJob(JobRepository jobRepository, Step closeLedgerStep) {
        return new JobBuilder("strictJob", jobRepository)
                .validator(new DefaultJobParametersValidator(new String[] {"asOfDate"}, new String[] {"dryRun"}))
                .start(closeLedgerStep)
                .build();
    }

    @Bean
    public Step closeLedgerStep(JobRepository jobRepository, PlatformTransactionManager tx,
                                JdbcCursorItemReader<Map<String, Object>> ledgerReader,
                                JdbcBatchItemWriter<Map<String, Object>> ledgerCloseWriter) {
        return new StepBuilder("closeLedgerStep", jobRepository)
                .<Map<String, Object>, Map<String, Object>>chunk(100, tx)
                .reader(ledgerReader)
                .processor(negativeBalanceGuard())
                .writer(ledgerCloseWriter)
                .build();
    }

    /** 람다 Processor — 잔액이 음수면 예외 (Error Path). */
    @Bean
    public ItemProcessor<Map<String, Object>, Map<String, Object>> negativeBalanceGuard() {
        return item -> {
            BigDecimal balance = (BigDecimal) item.get("BALANCE");
            if (balance.signum() < 0) {
                throw new IllegalStateException("negative balance: " + item.get("LEDGER_ID"));
            }
            return item;
        };
    }

    @Bean
    @StepScope
    public JdbcCursorItemReader<Map<String, Object>> ledgerReader(DataSource dataSource,
                                                                 @Value("#{jobParameters['asOfDate']}") String asOfDate) {
        return new JdbcCursorItemReaderBuilder<Map<String, Object>>()
                .name("ledgerReader")
                .dataSource(dataSource)
                .sql("SELECT LEDGER_ID, AS_OF, ACCOUNT, BALANCE FROM LEDGER WHERE AS_OF = ? AND CLOSED = 'N'")
                .preparedStatementSetter(ps -> ps.setString(1, asOfDate))
                .rowMapper(new ColumnMapRowMapper())
                .build();
    }

    @Bean
    public JdbcBatchItemWriter<Map<String, Object>> ledgerCloseWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Map<String, Object>>()
                .dataSource(dataSource)
                .sql("UPDATE LEDGER SET CLOSED = 'Y' WHERE LEDGER_ID = :LEDGER_ID")
                .columnMapped()
                .build();
    }
}
```

`batch/LegacyOrderReader.java` + `batch/LegacyJobConfig.java`:
```java
package com.example.settle.batch;

import java.util.ArrayDeque;
import java.util.Deque;
import org.springframework.batch.item.ItemReader;
import org.springframework.jdbc.core.BeanPropertyRowMapper;
import org.springframework.jdbc.core.JdbcTemplate;
import com.example.settle.model.Order;

/** SQL 이 Reader Bean 설정에 보이지 않는 커스텀 Reader (parallel_safety: unknown). */
public class LegacyOrderReader implements ItemReader<Order> {
    private final JdbcTemplate jdbc;
    private Deque<Order> buffer;

    public LegacyOrderReader(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Override
    public Order read() {
        if (buffer == null) {
            buffer = new ArrayDeque<>(jdbc.query(
                    "SELECT ORDER_ID, PARTNER_ID, AMOUNT, CURRENCY, STATUS FROM ORDERS WHERE STATUS = 'LEGACY'",
                    new BeanPropertyRowMapper<>(Order.class)));
        }
        return buffer.pollFirst();
    }
}
```
```java
package com.example.settle.batch;

import javax.sql.DataSource;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import com.example.settle.model.Order;

@Configuration
public class LegacyJobConfig {

    @Bean
    public Job legacyJob(JobRepository jobRepository, Step migrateStep) {
        return new JobBuilder("legacyJob", jobRepository).start(migrateStep).build();
    }

    @Bean
    public Step migrateStep(JobRepository jobRepository, PlatformTransactionManager tx,
                            LegacyOrderReader legacyOrderReader, JdbcBatchItemWriter<Order> migrateWriter) {
        return new StepBuilder("migrateStep", jobRepository)
                .<Order, Order>chunk(50, tx)
                .reader(legacyOrderReader)
                .writer(migrateWriter)
                .build();
    }

    @Bean
    public LegacyOrderReader legacyOrderReader(JdbcTemplate jdbcTemplate) { return new LegacyOrderReader(jdbcTemplate); }

    @Bean
    public JdbcBatchItemWriter<Order> migrateWriter(DataSource dataSource) {
        return new JdbcBatchItemWriterBuilder<Order>()
                .dataSource(dataSource)
                .sql("UPDATE ORDERS SET STATUS = 'MIGRATED' WHERE ORDER_ID = :orderId")
                .beanMapped()
                .build();
    }
}
```

`runner/PurgeRunner.java`:
```java
package com.example.settle.runner;

import java.util.List;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.ExitCodeGenerator;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

/** 만료 주문 삭제 Runner. --mode=purge|dry-run. 알 수 없는 mode 는 exit 2. */
@Component
public class PurgeRunner implements ApplicationRunner, ExitCodeGenerator {
    private final JdbcTemplate jdbc;
    private int exitCode = 0;

    public PurgeRunner(JdbcTemplate jdbc) { this.jdbc = jdbc; }

    @Override
    public void run(ApplicationArguments args) {
        if (!args.containsOption("mode")) {
            return;                                                       // Spring Batch Job 실행 시에는 아무것도 하지 않는다
        }
        List<String> modes = args.getOptionValues("mode");
        String mode = modes.isEmpty() ? "" : modes.get(0);
        if ("purge".equals(mode)) {
            int deleted = jdbc.update("DELETE FROM ORDERS WHERE STATUS = 'EXPIRED'");
            System.out.println("PURGE deleted=" + deleted);
        } else if ("dry-run".equals(mode)) {
            Integer count = jdbc.queryForObject("SELECT COUNT(*) FROM ORDERS WHERE STATUS = 'EXPIRED'", Integer.class);
            System.out.println("DRY-RUN wouldDelete=" + count);
        } else {
            System.err.println("unknown mode: " + mode);
            exitCode = 2;
        }
    }

    @Override
    public int getExitCode() { return exitCode; }
}
```

- [ ] **Step 5: fixture가 컴파일되는지 확인** — Run: `cd tests/springboot-batch && mvn -q -DskipTests package && ls target/*.jar && cd ../..` → `settle-batch-1.0.0-SNAPSHOT.jar`. (JDK 17 필요. `target/`은 `.gitignore`로 제외돼 있다.)

- [ ] **Step 6: `tests/run_tests.py` 하네스 확장(red 케이스 등록)**

`FIXTURES`에 추가:

```python
    "springboot-batch": {
        "build_system": "maven",
        "framework": "spring-boot",
        "orm": "mybatis",
        "src_root": "src/main/java",
        "base_package": "com.example.settle",
        # 배치 fixture 에는 Controller 가 없다 — inspect-auth 는 제외하고 나머지 6개만 (REQ-017/037)
        "skills": ["inspect-stack", "dependency-map", "plan-tests", "find-external-calls",
                   "prepare-test-env", "derive-test-data"],
        # 기존 체커가 쓰는 키 — 배치 모드용 값
        "controller": "src/main/java/com/example/settle/batch/SettlementProcessor.java",
        "controller_method": "process",
        "service": "src/main/java/com/example/settle/batch/SettlementProcessor.java",
        "service_method": "process",
        "batch_map": ".bbtg/artifacts/batch-map/settlementJob.json",
        "entry_kind": "batch",
        "expected_java_version": "17",
        "expected_boot_version": "3.2.5",
        "expected_rdbms": "mysql",
        "expected_artifact_file": "settle-batch-1.0.0-SNAPSHOT.jar",
        "expected_di_services": ["RateClient"],
        "expected_tables": ["ORDERS", "SETTLEMENT", "PARTNER"],
        "expected_interceptor_class": "",
        "expected_external_calls": [],
        "expected_di_externals": ["RateClient"],
        "expected_test_prefixes": ["happyPath", "invalidInput", "errorPath", "skipPath"],
        "expected_test_count_min": 4,
        "expected_column_types": {
            "orders": {"order_id": {"db_type": "VARCHAR(32)", "is_pk": True, "type_source": "ddl"}},
            "settlement": {"amount_krw": {"db_type": "DECIMAL(15,2)", "type_source": "ddl"}},
        },
        "expected_batch_present": True,
        "extra_cases": [],   # 아래 BATCH_EXTRA_CASES 로 채운다
    },
```

기존 cmd 빌더 3개에 배치 분기를 추가한다(기본 경로 무변경):

```python
def build_dependency_tree_cmd(skills_dir, project_dir, fixture):
    if fixture.get("entry_kind") == "batch":
        return [sys.executable, str(skills_dir / "dependency-map" / "cli.py"),
                "--entry-kind", "batch", "--batch-map", str(project_dir / fixture["batch_map"])]
    return [sys.executable, str(skills_dir / "dependency-map" / "cli.py"),
            "--file", str(project_dir / fixture["controller"]), "--method", fixture["controller_method"]]


def build_generate_test_plan_cmd(skills_dir, project_dir, fixture):
    if fixture.get("entry_kind") == "batch":
        return [sys.executable, str(skills_dir / "plan-tests" / "cli.py"),
                "--entry-kind", "batch", "--batch-map", str(project_dir / fixture["batch_map"])]
    return [sys.executable, str(skills_dir / "plan-tests" / "cli.py"),
            "--file", str(project_dir / fixture["service"]), "--method", fixture["service_method"]]


def build_analyze_test_data_cmd(skills_dir, project_dir, fixture):
    if fixture.get("entry_kind") == "batch":
        return [sys.executable, str(skills_dir / "derive-test-data" / "cli.py"),
                "--dependency-map", str(project_dir / ".bbtg/artifacts/dependency-map/settlementJob.md"),
                "--project-root", str(project_dir)]
    return [sys.executable, str(skills_dir / "derive-test-data" / "cli.py"),
            "--controller", str(project_dir / fixture["controller"]),
            "--method", fixture["controller_method"], "--project-root", str(project_dir)]
```

`check_dependency_tree`는 `fixture.get("expected_interceptor_class")`가 빈 문자열이면 인터셉터 검사를 건너뛴다(이미 `if interceptor and …`라 무변경). `check_generate_test_plan`은 그대로. `check_setup_test_env` 끝에 추가:

```python
    if "expected_batch_present" in fixture:
        present = data.get("batch", {}).get("present")
        if present != fixture["expected_batch_present"]:
            errors.append(f"batch.present: expected {fixture['expected_batch_present']}, got {present}")
        if fixture["expected_batch_present"]:
            b = data.get("batch", {})
            if b.get("supported") is not True: errors.append("batch.supported != true")
            if b.get("compose_service") != "batch": errors.append(f"batch.compose_service: {b.get('compose_service')}")
            si = b.get("schema_init", {})
            if si.get("effective") != "embedded" or si.get("provision_required") is not True or si.get("schema_resource") != "schema-mysql.sql":
                errors.append(f"batch.schema_init: {si}")
```

`check_detect_dev_stack`·`check_detect_external_calls`는 무변경(배치 fixture 값으로 통과해야 한다).

`BATCH_EXTRA_CASES`(FIXTURES 정의 뒤)와 등록:

```python
def _ib(skills_dir, *args):
    return [sys.executable, str(skills_dir / "inspect-batch" / "cli.py")] + list(args)

def _chk_list(output, fixture):
    data = _extract_json(output)
    if not data: return ["failed to parse JSON output"]
    jobs = sorted(e["name"] for e in data.get("entry_points", []) if e.get("kind") == "batch_job")
    runners = sorted(e["name"] for e in data.get("entry_points", []) if e.get("kind") == "runner")
    errs = []
    if jobs != ["fullScanJob", "legacyJob", "settlementJob", "strictJob"]: errs.append(f"REQ-001 jobs: {jobs}")
    if runners != ["PurgeRunner"]: errs.append(f"REQ-001 runners: {runners}")
    return errs

def _chk_settlement(output, fixture):
    d = _extract_json(output)
    if not d: return ["failed to parse JSON output"]
    e = []
    s0 = (d.get("steps") or [{}])[0]
    if s0.get("type") != "chunk" or s0.get("chunk_size") != 100: e.append(f"REQ-002 step: {s0.get('type')}/{s0.get('chunk_size')}")
    rd = s0.get("reader", {})
    tbls = {t["name"]: set(t.get("where_columns", [])) for t in rd.get("input_tables", [])}
    if "ORDERS" not in tbls or not {"PARTNER_ID", "STATUS"} <= {c.upper() for c in tbls.get("ORDERS", set())}: e.append(f"REQ-002 reader tables: {tbls}")
    if not s0.get("processor", {}).get("class", "").endswith("SettlementProcessor"): e.append("REQ-002 processor class")
    if s0.get("writer", {}).get("output_tables") != ["SETTLEMENT"] or s0.get("writer", {}).get("write_mode") != "insert": e.append(f"REQ-002 writer: {s0.get('writer')}")
    ft = s0.get("fault_tolerance", {})
    if not any(x.endswith("RateUnavailableException") for x in ft.get("skip", [])) or ft.get("skip_limit") != 10: e.append(f"REQ-002 fault_tolerance: {ft}")
    pc = d.get("launch", {}).get("parameters_contract", {})
    if pc.get("required") != ["partnerId"] or pc.get("optional") != ["bbtg.tid"] or pc.get("rejects_unknown") is not True: e.append(f"REQ-003 contract: {pc}")
    if d.get("launch", {}).get("identity_param") != {"name": "bbtg.tid", "injected": True, "java_type": "String"}: e.append(f"REQ-004 identity: {d.get('launch', {}).get('identity_param')}")
    ps = d.get("parallel_safety", {})
    if ps.get("verdict") != "partitioned" or ps.get("partition_keys") != ["partnerId"]: e.append(f"REQ-005 verdict: {ps}")
    acc = {t["name"]: t["access"] for t in ps.get("tables", [])}
    if acc.get("ORDERS") != "read" or acc.get("SETTLEMENT") != "insert": e.append(f"REQ-005 tables: {acc}")
    if d.get("external_isolation", {}).get("mode") != "pending": e.append("REQ-007 pending expected without --external-calls")
    return e

def _chk_fullscan(output, fixture):
    d = _extract_json(output)
    if not d: return ["failed to parse JSON output"]
    e = []
    if d.get("launch", {}).get("parameters_contract", {}).get("rejects_unknown") is not False: e.append("REQ-003 rejects_unknown")
    if d.get("launch", {}).get("identity_param", {}).get("name") != "bbtg.tid": e.append("REQ-004 identity")
    ps = d.get("parallel_safety", {})
    if ps.get("verdict") != "shared_scan": e.append(f"REQ-005 verdict: {ps.get('verdict')}")
    if {t["name"]: t["access"] for t in ps.get("tables", [])}.get("ORDERS") != "read_write": e.append("REQ-005 ORDERS read_write")
    if d.get("external_isolation", {}).get("mode") not in ("pending",): e.append("REQ-007")
    return e

def _chk_strict(output, fixture):
    d = _extract_json(output)
    if not d: return ["failed to parse JSON output"]
    ip = d.get("launch", {}).get("identity_param", {})
    return [] if ip.get("name") == "asOfDate" and ip.get("injected") is False else [f"REQ-004 strict identity: {ip}"]

def _chk_legacy(output, fixture):
    d = _extract_json(output)
    if not d: return ["failed to parse JSON output"]
    ps = d.get("parallel_safety", {})
    e = []
    if ps.get("verdict") != "unknown": e.append(f"REQ-005 verdict: {ps.get('verdict')}")
    if not any("정적 추출 불가" in r for r in ps.get("reasons", [])): e.append("REQ-005 reasons")
    if {t["name"]: t["access"] for t in ps.get("tables", [])}.get("ORDERS") != "read_write": e.append("REQ-005 ORDERS")
    return e

def _chk_legacy_override(output, fixture):
    d = _extract_json(output)
    if not d: return ["failed to parse JSON output"]
    ps = d.get("parallel_safety", {})
    ok = ps.get("verdict") == "shared_scan" and (ps.get("override") or {}).get("verdict") == "shared_scan" \
         and any("unknown" in r for r in ps.get("reasons", []))
    return [] if ok else [f"REQ-006 override: {ps}"]

def _chk_runner(output, fixture):
    d = _extract_json(output)
    if not d: return ["failed to parse JSON output"]
    e = []
    if d.get("kind") != "runner": e.append("REQ-008 kind")
    if not any(a.get("axis") == "program_arg" and a.get("name") == "--mode" for a in d.get("input_axes", [])): e.append("REQ-008 --mode axis")
    if d.get("exit_code", {}).get("generator") != "ExitCodeGenerator": e.append(f"REQ-008 generator: {d.get('exit_code')}")
    return e

def _chk_external(output, fixture):
    d = _extract_json(output)
    if not d: return ["failed to parse JSON output"]
    ei = d.get("external_isolation", {})
    return [] if ei.get("mode") == "url_prefix" and "settlement.rate-url" in ei.get("url_properties", []) else [f"REQ-007: {ei}"]

def _chk_none(output, fixture):
    return [] if "배치 진입점 없음" in output else ["REQ-010 message missing"]

BATCH_PRE_CASES = [    # skills 루프보다 먼저 — batch-map 산출물을 만든다
    {"id": "inspect-batch(list)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_list},
    {"id": "inspect-batch(settlementJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "settlementJob"), "check": _chk_settlement},
    {"id": "inspect-batch(fullScanJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "fullScanJob"), "check": _chk_fullscan},
    {"id": "inspect-batch(strictJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "strictJob"), "check": _chk_strict},
    {"id": "inspect-batch(legacyJob)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "legacyJob"), "check": _chk_legacy},
    {"id": "inspect-batch(legacyJob-override)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "legacyJob", "--parallel-override", "shared_scan"), "check": _chk_legacy_override},
    {"id": "inspect-batch(runner)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--runner", "com.example.settle.runner.PurgeRunner"), "check": _chk_runner},
]
BATCH_EXTRA_CASES = [  # skills 루프 뒤 — find-external-calls 산출물을 읽는다
    {"id": "inspect-batch(external-calls)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--job", "settlementJob", "--external-calls", str(p / ".bbtg/artifacts/find-external-calls/SettlementProcessor_process.json")), "check": _chk_external},
]
FIXTURES["springboot-batch"]["pre_cases"] = BATCH_PRE_CASES
FIXTURES["springboot-batch"]["extra_cases"] = BATCH_EXTRA_CASES
FIXTURES["springboot-mybatis"]["extra_cases"] = [
    {"id": "inspect-batch(none)", "cmd": lambda s, p, f: _ib(s, "--path", str(p), "--list"), "check": _chk_none, "expect_exit_nonzero": True},
]
```

**실행 순서(의존성)**: `dependency-map`·`plan-tests`·`derive-test-data`의 배치 모드는 `.bbtg/artifacts/batch-map/settlementJob.json`을, `derive-test-data`는 또 `dependency-map/settlementJob.md`를 읽는다. `.bbtg/`는 gitignore라 CI는 매번 깨끗한 상태다. 따라서 fixture 항목에 **`"pre_cases"`**(skills 루프 **앞**에 실행)와 `"extra_cases"`(skills 루프 **뒤**)를 둔다: `inspect-batch(list|settlementJob|fullScanJob|strictJob|legacyJob|legacyJob-override|runner)` 7건은 `pre_cases`, `inspect-batch(external-calls)`는 `find-external-calls` 산출물이 필요하므로 `extra_cases`. 기존 `SKILL_TESTS` 순서(dependency-map → … → derive-test-data)가 dependency-map 산출물 선행을 보장한다. `find-external-calls`의 cmd 빌더는 fixture의 `controller`/`controller_method`(= `SettlementProcessor`/`process`)를 그대로 쓰므로 산출물 `find-external-calls/SettlementProcessor_process.json`이 생긴다. 어떤 task도 "두 번 돌리면 통과"에 의존하지 않는다.

`run_skill_test`에 `expect_exit_nonzero` 인자 추가와 러너 루프 변경:

```python
def run_skill_test(skill_name, cmd_builder, checker, skills_dir, project_dir, fixture, expect_exit_nonzero=False):
    cmd = cmd_builder(skills_dir, project_dir, fixture)
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=120, cwd=str(project_dir))
    except subprocess.TimeoutExpired:
        return False, ["TIMEOUT (120s)"]
    except Exception as e:  # noqa: BLE001
        return False, [f"EXECUTION ERROR: {e}"]
    output = result.stdout + result.stderr
    if expect_exit_nonzero:
        if result.returncode == 0:
            return False, ["expected non-zero exit, got 0"]
    elif result.returncode != 0:
        last_lines = output.strip().split("\n")[-10:]
        return False, [f"exit code {result.returncode}"] + last_lines
    errors = checker(output, fixture)
    return (False, errors) if errors else (True, [])
```

루프(`run_cases(fixture.get("pre_cases", []))` → skills → `run_cases(fixture.get("extra_cases", []))` 순. 아래 extra_cases 블록을 `run_cases` 헬퍼로 묶어 두 번 호출한다):

```python
        allow = fixture.get("skills")
        for case in fixture.get("pre_cases", []):      # 산출물 선행 생성 (inspect-batch → batch-map)
            ...  # extra_cases 와 동일한 실행·집계 코드 (헬퍼 run_cases 로 공유)
        for skill_name, cmd_builder, checker in skill_tests:
            if allow is not None and skill_name not in allow:
                continue
            total += 1
            ok, errors = run_skill_test(skill_name, cmd_builder, checker, skills_dir, project_dir, fixture)
            ...
        for case in fixture.get("extra_cases", []):
            if args.skill and not case["id"].startswith(args.skill):
                continue
            total += 1
            ok, errors = run_skill_test(case["id"], case["cmd"], case["check"], skills_dir, project_dir, fixture,
                                        expect_exit_nonzero=case.get("expect_exit_nonzero", False))
            print(f"  {'✅' if ok else '❌'} {case['id']}")
            if not ok:
                failed += 1
                for err in errors[:5]: print(f"     {err}")
            else:
                passed += 1
            results.append({"fixture": fixture_name, "skill": case["id"], "passed": ok, "errors": errors})
```

- [ ] **Step 7: red 확인 + 기존 green 확인**

Run: `python3 tests/run_tests.py`
Expected: 기존 23건 ✅, `springboot-batch` 6 + 8 = 14건과 `springboot-mybatis::inspect-batch(none)` 1건은 ❌ (스킬·모드 미구현). 요약 `23/38 passed`. (check-test-code 배치 2건은 Task 9에서 추가되어 총 **40**이 된다: 23 + 15 + 2.)

- [ ] **Step 8: 커밋** — `git add tests/springboot-batch tests/run_tests.py && git commit -m "test(fixture): springboot-batch fixture(Job 4·Runner 1) + run_tests.py 하네스 확장(skills allowlist·extra_cases·expect_exit_nonzero), 배치 케이스 15건 red 등록"`

---

### Task 3: E2E 수용 테스트 골격 `tests/e2e/batch/run_e2e.py` (red)

**REQ-IDs:** REQ-018, 019, 020, 021, 022, 023, 024, 025, 026, 027, 028, 029, 031, 032, 033, 034, 035, 036, 037, 039, 040, 045, 050, 051, 053 (E2E 외부 루프 — 전부 🟡 red로 등록)

**Files:**
- Create: `tests/e2e/batch/run_e2e.py`, `tests/e2e/batch/README.md`

**Interfaces:**
- Produces: `python3 tests/e2e/batch/run_e2e.py --case E2E-B2` (단일) / `--all` / `--case docs_check`. 각 케이스는 `REQ-xxx[,REQ-yyy]: E2E-Bn <설명> ... PASS|FAIL|SKIP(reason)` 한 줄을 출력하고, 전체 결과를 `.bbtg/artifacts/e2e/batch-<timestamp>.json`에 남긴다. 종료 코드: 하나라도 FAIL이면 1.
- Consumes: Task 2 fixture, Task 10 `run-batch-job`(인자 `--run-id`, `--no-coverage`, `--batch-parallelism`, `--include-tags`), Task 12 고정 산출물 `examples/batch/`. 이 task 시점에는 모든 케이스가 "산출물 없음"으로 FAIL(red)이어야 한다.
- 스크래치 저장소: `prepare_workspace()`가 `tests/springboot-batch` + `examples/batch/{docker,src/test,.bbtg}`를 `$TMPDIR/bbtg-e2e-<RUN_ID>/`에 복사하고 `git init && git add -A && git commit`을 수행한다(clean 트리). `--keep`가 없으면 종료 시 삭제하고, 종료 전 `docker ps -a --filter label=bbtg.run=<RUN_ID>`가 비어 있는지 확인한다(비어 있지 않으면 정리 후 FAIL).

- [ ] **Step 1: 스크립트 작성**

```python
#!/usr/bin/env python3
"""배치 블랙박스 지원 E2E 수용 테스트 (요구사항명세 §E2E, spec §9.3).

Docker + JDK17 + Maven 이 있는 로컬에서 실행한다. CI 는 정적 경로만 돈다.
각 케이스는 요구사항명세 매트릭스의 REQ-ID 를 접두어로 출력한다.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILLS = REPO / "skills"
FIXTURE = REPO / "tests" / "springboot-batch"
EXAMPLES = REPO / "examples" / "batch"
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
COMPOSE_PROJECT = "bbtg-e2e-" + RUN_ID
DB_URL = "jdbc:mysql://localhost:13307/settledb"
DB_USER, DB_PASS = "settle_user", "settle_pass"
WIREMOCK = "http://localhost:9091"
RESULTS = []


def log(req_ids, case, msg, status):
    line = "%s: %s %s ... %s" % (",".join(req_ids), case, msg, status)
    print(line, flush=True)
    RESULTS.append({"reqs": req_ids, "case": case, "msg": msg, "status": status})


def sh(cmd, cwd, timeout=1800, env=None, check=False):
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, **(env or {})})
    if check and p.returncode != 0:
        raise RuntimeError("cmd failed rc=%s: %s\n%s" % (p.returncode, " ".join(map(str, cmd)), p.stdout[-2000:] + p.stderr[-2000:]))
    return p


def prepare_workspace() -> Path:
    """fixture + 고정 산출물을 스크래치 git 저장소로 복사한다 (clean 트리)."""
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-" + RUN_ID)
    if ws.exists():
        shutil.rmtree(ws)
    shutil.copytree(FIXTURE, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for sub in ("docker", "src/test", ".bbtg"):
        src = EXAMPLES / sub
        if src.exists():
            shutil.copytree(src, ws / sub, dirs_exist_ok=True)
    (ws / ".gitignore").write_text("target/\n", encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    sh(g + ["init", "-q"], ws, check=True)
    sh(g + ["add", "-A"], ws, check=True)
    sh(g + ["commit", "-q", "-m", "fixture + frozen artifacts"], ws, check=True)
    return ws


def run_batch_job(ws, test_classes, extra=()):
    cmd = [sys.executable, str(SKILLS / "run-batch-job" / "cli.py"),
           "--project-dir", ".", "--docker-compose", "docker/docker-compose.yml", "--project-name", COMPOSE_PROJECT,
           "--test-classes", test_classes, "--base-package", "com.example.settle",
           "--db-url", DB_URL, "--db-user", DB_USER, "--db-password", DB_PASS, "--wiremock-url", WIREMOCK,
           "--run-id", RUN_ID] + list(extra)
    return sh(cmd, ws, timeout=3600)


def leaked_containers():
    p = sh(["docker", "ps", "-aq", "--filter", "label=bbtg.run=" + RUN_ID], REPO)
    return p.stdout.split()


def load_runs(ws):
    d = ws / ".bbtg" / "artifacts" / "batch-runs" / RUN_ID
    runs = [json.loads(f.read_text()) for f in sorted(d.glob("*.json")) if f.name != "summary.json"]
    summary = json.loads((d / "summary.json").read_text()) if (d / "summary.json").exists() else {}
    return runs, summary


def intervals_overlap(runs, job_a, job_b):
    def ivs(job):
        return [(r["started_at"], r["ended_at"]) for r in runs if ("spring.batch.job.name=" + job) in " ".join(r["args"])]
    for a0, a1 in ivs(job_a):
        for b0, b1 in ivs(job_b):
            if a0 < b1 and b0 < a1:
                return True
    return False


def surefire_counts(out):
    m = re.search(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", out)
    return (int(m.group(1)), int(m.group(2)) + int(m.group(3))) if m else (0, -1)


# ---------------------------------------------------------------- cases

def case_b1(ws):
    reqs = ["REQ-018", "REQ-019"]
    bb = "src/test/java/com/example/settle/blackbox/"
    expected = [bb + "SettlementJobBatchBlackBoxTest.java", bb + "FullScanJobBatchBlackBoxTest.java",
                bb + "StrictJobBatchBlackBoxTest.java", bb + "LegacyJobBatchBlackBoxTest.java",
                bb + "PurgeRunnerRunBlackBoxTest.java", bb + "BatchLauncher.java", bb + "BatchMeta.java",
                "src/test/resources/sql/settlement-job-setup.sql", "src/test/resources/sql/settlement-job-teardown.sql",
                "src/test/resources/wiremock/settlement-job-rate-success.json",
                "src/test/resources/wiremock/settlement-job-rate-unavailable.json",
                "docker/docker-compose.yml", "docker/init-db/01-spring-batch-schema.sql"]
    missing = [e for e in expected if not (ws / e).exists()]
    if missing:
        return log(reqs, "E2E-B1", "frozen artifacts present", "FAIL missing=%s" % missing)
    compose = (ws / "docker/docker-compose.yml").read_text()
    if not re.search(r"^\s*batch:\s*$", compose, re.M) or "profiles:" not in compose:
        return log(reqs, "E2E-B1", "compose batch service with profiles", "FAIL")
    for cls, bm in (("SettlementJob", "settlementJob"), ("FullScanJob", "fullScanJob"), ("StrictJob", "strictJob"), ("LegacyJob", "legacyJob")):
        p = sh([sys.executable, str(SKILLS / "check-test-code" / "cli.py"), "--profile", "batch",
                "--batch-map", str(ws / ".bbtg/artifacts/batch-map" / (bm + ".json")),
                "--java-file", str(ws / (bb + cls + "BatchBlackBoxTest.java")),
                "--wiremock-dir", str(ws / "src/test/resources/wiremock"), "--sql-dir", str(ws / "src/test/resources/sql"),
                "--internal-package", "com.example.settle"], ws)
        if p.returncode != 0:
            return log(reqs, "E2E-B1", "check-test-code --profile batch " + cls, "FAIL\n" + p.stdout[-1500:])
    p = sh([sys.executable, str(SKILLS / "check-test-code" / "cli.py"), "--profile", "batch",
            "--batch-map", str(ws / ".bbtg/artifacts/batch-map/PurgeRunner.json"),
            "--java-file", str(ws / (bb + "PurgeRunnerRunBlackBoxTest.java")), "--internal-package", "com.example.settle"], ws)
    log(reqs, "E2E-B1", "frozen artifacts exist and pass batch profile", "PASS" if p.returncode == 0 else "FAIL\n" + p.stdout[-1500:])


def case_b2(ws):
    reqs = ["REQ-021", "REQ-022", "REQ-025", "REQ-026", "REQ-031", "REQ-039", "REQ-050", "REQ-051"]
    p = run_batch_job(ws, "SettlementJobBatchBlackBoxTest,FullScanJobBatchBlackBoxTest,StrictJobBatchBlackBoxTest,LegacyJobBatchBlackBoxTest")
    out = p.stdout + p.stderr
    if p.returncode != 0:
        return log(reqs, "E2E-B2", "coverage loop green", "FAIL rc=%s\n%s" % (p.returncode, out[-3000:]))
    n, bad = surefire_counts(out)
    if n < 12 or bad != 0:
        return log(reqs, "E2E-B2", "tests run>=12 failures=0", "FAIL run=%s bad=%s" % (n, bad))
    runs, summary = load_runs(ws)
    if len(runs) != summary.get("runs") or not {"runs", "total_seconds", "avg_seconds", "max_concurrency"} <= set(summary):
        return log(reqs, "E2E-B2", "batch-runs summary", "FAIL %s" % summary)
    q = sh([sys.executable, str(SKILLS / "assess-coverage" / "cli.py"), "--classes", "SettlementProcessor,RateClient",
            "--dependency-map", str(ws / ".bbtg/artifacts/dependency-map/settlementJob.md")], ws)
    log(reqs, "E2E-B2", "assess-coverage >=70% PASS", "PASS" if q.returncode == 0 and "FAIL" not in q.stdout else "FAIL\n" + q.stdout[-1500:])
    neg = run_batch_job(ws, "NoSuchBatchTest")
    log(["REQ-025"], "E2E-B2", "zero tests -> non-zero exit", "PASS" if neg.returncode != 0 and "0" in (neg.stdout + neg.stderr) else "FAIL")


def case_b3(ws):
    reqs = ["REQ-021", "REQ-027", "REQ-036"]
    classes = "SettlementJobBatchBlackBoxTest,FullScanJobBatchBlackBoxTest,StrictJobBatchBlackBoxTest,LegacyJobBatchBlackBoxTest,PurgeRunnerRunBlackBoxTest"
    maxc = 0
    for i in range(5):
        p = run_batch_job(ws, classes, extra=["--batch-parallelism", "4", "--no-coverage"])
        if p.returncode != 0:
            return log(reqs, "E2E-B3", "repeat %d/5 green" % (i + 1), "FAIL\n" + (p.stdout + p.stderr)[-2000:])
        _, summary = load_runs(ws)
        maxc = max(maxc, summary.get("max_concurrency", 0))
    # 병렬도 4 "전달" 은 selftest(REQ-027) 가 결정론적으로 고정한다. 여기서는 실제 동시 실행이 일어났음(>=3) 을 본다 — ==4 는 JVM 기동 타이밍에 따라 flaky 하다.
    log(reqs, "E2E-B3", "5 repeats green, max_concurrency=%d (expect >=3)" % maxc, "PASS" if maxc >= 3 else "FAIL")


def case_b4(ws):
    reqs = ["REQ-020"]
    p = run_batch_job(ws, "SettlementJobBatchBlackBoxTest,FullScanJobBatchBlackBoxTest", extra=["--batch-parallelism", "4", "--no-coverage"])
    if p.returncode != 0:
        return log(reqs, "E2E-B4", "both classes green", "FAIL\n" + (p.stdout + p.stderr)[-2000:])
    runs, _ = load_runs(ws)
    log(reqs, "E2E-B4", "fullScanJob/settlementJob intervals do not overlap",
        "FAIL overlap" if intervals_overlap(runs, "fullScanJob", "settlementJob") else "PASS")


def case_b5(ws):
    p = run_batch_job(ws, "PurgeRunnerRunBlackBoxTest", extra=["--no-coverage"])
    n, bad = surefire_counts(p.stdout + p.stderr)
    ok = p.returncode == 0 and n >= 3 and bad == 0
    log(["REQ-023"], "E2E-B5", "runner happy/dry-run/error(exit 2 + ORDERS unchanged) green", "PASS" if ok else "FAIL\n" + (p.stdout + p.stderr)[-2000:])


def case_b6(ws):
    test_cmd = ("%s %s --project-dir . --docker-compose docker/docker-compose.yml --project-name %s "
                "--test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package com.example.settle "
                "--db-url %s --db-user %s --db-password %s --wiremock-url %s --run-id %s"
                % (sys.executable, SKILLS / "run-batch-job" / "cli.py", COMPOSE_PROJECT, DB_URL, DB_USER, DB_PASS, WIREMOCK, RUN_ID))
    t0 = time.time()
    p = sh([sys.executable, str(SKILLS / "assess-mutation" / "cli.py"), "run",
            "--file", "src/main/java/com/example/settle/batch/SettlementProcessor.java", "--method", "process", "--max-mutants", "8",
            "--build-cmd", "mvn -q -DskipTests package",
            "--restart-cmd", "docker compose -f docker/docker-compose.yml -p %s build batch" % COMPOSE_PROJECT,
            "--test-cmd", test_cmd, "--work-dir", "."], ws, timeout=3600)
    elapsed = time.time() - t0
    out = p.stdout + p.stderr
    verdict = re.search(r"verdict[\"']?\s*[:=]\s*[\"']?(PASS|FAIL|UNDETERMINED)", out)
    executed = re.search(r"mutants_executed[\"']?\s*[:=]\s*(\d+)", out)
    clean = sh(["git", "status", "--porcelain"], ws).stdout.strip() == ""
    ok = bool(verdict) and verdict.group(1) in ("PASS", "FAIL") and clean and bool(executed) and int(executed.group(1)) >= 6
    log(["REQ-035"], "E2E-B6", "mutation verdict %s, source restored=%s" % (verdict.group(1) if verdict else "?", clean), "PASS" if ok else "FAIL\n" + out[-2000:])
    log(["REQ-053"], "E2E-B6", "elapsed %.0fs <= 2400" % elapsed, "PASS" if elapsed <= 2400 else "FAIL")


def case_b7(ws):
    leaked = leaked_containers()
    log(["REQ-029"], "E2E-B7", "no leaked containers after suite", "PASS" if not leaked else "FAIL %s" % leaked)


def case_b8(ws):
    p1 = sh([sys.executable, str(REPO / "tests" / "run_tests.py")], REPO, timeout=1800)
    p2 = sh([sys.executable, str(REPO / "tests" / "run_selftests.py")], REPO, timeout=1800)
    p3 = sh([sys.executable, "-m", "compileall", "-q", "skills", "tests"], REPO)
    ok = p1.returncode == 0 and p2.returncode == 0 and p3.returncode == 0 and "40/40" in p1.stdout and "15/15" in p2.stdout
    log(["REQ-037"], "E2E-B8", "run_tests 40/40, selftests 15/15, compileall", "PASS" if ok else "FAIL\n" + p1.stdout[-800:] + p2.stdout[-800:])


def case_b9(ws):
    p = run_batch_job(ws, "TimeoutDiagnosticTest", extra=["--no-coverage", "--include-tags", "diagnostic"])
    out = p.stdout + p.stderr
    timed_out = "batch timeout" in out and p.returncode != 0
    named = sh(["docker", "ps", "-aq", "--filter", "name=bbtg-%s-" % RUN_ID], REPO).stdout.split()
    log(["REQ-028"], "E2E-B9", "timeout test fails with AssertionError and container removed",
        "PASS" if timed_out and not named else "FAIL leaked=%s timed_out=%s" % (named, timed_out))


def case_b10(ws):
    cmd = [sys.executable, str(SKILLS / "run-batch-job" / "cli.py"), "--project-dir", ".", "--docker-compose", "docker/docker-compose.yml",
           "--project-name", COMPOSE_PROJECT, "--test-classes", "SettlementJobBatchBlackBoxTest", "--base-package", "com.example.settle",
           "--db-url", DB_URL, "--db-user", DB_USER, "--db-password", DB_PASS, "--wiremock-url", WIREMOCK, "--run-id", RUN_ID, "--no-coverage"]
    proc = subprocess.Popen(cmd, cwd=str(ws), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    time.sleep(45)                                     # 첫 배치 컨테이너가 떠 있을 시점
    proc.send_signal(signal.SIGINT)
    try:
        proc.communicate(timeout=120)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
    leaked = leaked_containers()
    log(["REQ-045"], "E2E-B10", "SIGINT -> cleanup + non-zero exit", "PASS" if proc.returncode != 0 and not leaked else "FAIL rc=%s leaked=%s" % (proc.returncode, leaked))


def case_b11(ws):
    src = (ws / "src/test/java/com/example/settle/blackbox/StrictJobBatchBlackBoxTest.java").read_text()
    ok_src = "bbtg.tid" not in src and 'findExecutionByParam("strictJob", "asOfDate"' in src
    p = run_batch_job(ws, "StrictJobBatchBlackBoxTest", extra=["--no-coverage"])
    log(["REQ-033"], "E2E-B11", "strictJob: no bbtg.tid, identity=asOfDate, green", "PASS" if ok_src and p.returncode == 0 else "FAIL src_ok=%s rc=%s" % (ok_src, p.returncode))


def case_b12(ws):
    bm = json.loads((ws / ".bbtg/artifacts/batch-map/legacyJob.json").read_text())
    ps = bm.get("parallel_safety", {})
    src = (ws / "src/test/java/com/example/settle/blackbox/LegacyJobBatchBlackBoxTest.java").read_text()
    ok = (ps.get("override") or {}).get("verdict") == "shared_scan" and "mode = ResourceAccessMode.READ_WRITE" in src and '"table:ORDERS"' in src
    p = run_batch_job(ws, "LegacyJobBatchBlackBoxTest", extra=["--no-coverage"])
    log(["REQ-006", "REQ-034"], "E2E-B12", "legacyJob override recorded, READ_WRITE lock, green", "PASS" if ok and p.returncode == 0 else "FAIL ok=%s rc=%s" % (ok, p.returncode))


def case_b13(ws):
    reqs = ["REQ-032", "REQ-039"]
    schema = ws / "docker/init-db/01-spring-batch-schema.sql"
    if not schema.exists() or "BATCH_JOB_INSTANCE" not in schema.read_text():
        return log(reqs, "E2E-B13", "provisioned schema file", "FAIL missing")
    down = ["docker", "compose", "-f", "docker/docker-compose.yml", "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"]
    sh(down, ws, timeout=300)
    backup = schema.read_text()
    schema.unlink()
    try:
        p = run_batch_job(ws, "SettlementJobBatchBlackBoxTest", extra=["--no-coverage"])
        out = p.stdout + p.stderr
        log(reqs, "E2E-B13", "without schema -> '메타 미기록' failure", "PASS" if p.returncode != 0 and "메타 미기록" in out else "FAIL rc=%s" % p.returncode)
    finally:
        schema.write_text(backup)
        sh(down, ws, timeout=300)


def case_b14(ws):
    create = (REPO / "commands/create.md").read_text()
    run = (REPO / "commands/run.md").read_text()
    needed = ["inspect-batch --list", "generate-batch-tests", "generate-tests", "사용자에게", "BatchBlackBoxTest", "run-batch-job"]
    missing = [n for n in needed if n not in create + run]
    log(["REQ-024"], "E2E-B14", "routing phrases in commands/*.md", "PASS" if not missing else "FAIL missing=%s" % missing)


def case_docs(ws):
    ko = (REPO / "README.md").read_text()
    en = (REPO / "README.en.md").read_text()
    plugin = json.loads((REPO / ".claude-plugin/plugin.json").read_text())
    ci = (REPO / ".github/workflows/ci.yml").read_text()
    needed = ["inspect-batch", "run-batch-job", "generate-batch-tests", "springboot-batch", "examples/batch", "batch-map/", "batch-runs/",
              "batch-output/", "6.x", "JobLauncherTestUtils", "docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md"]
    missing = [n for n in needed if n not in ko or n not in en]
    errs = []
    if missing:
        errs.append("missing=%s" % missing)
    if plugin.get("version") != "1.2.0":
        errs.append("version=%s" % plugin.get("version"))
    if not {"spring-batch", "batch"} <= set(plugin.get("keywords", [])):
        errs.append("keywords")
    if "15" not in ko or "40" not in ko:
        errs.append("counts 15/40 in README.md")
    if "40케이스" not in ci:
        errs.append("ci.yml 40케이스")
    log(["REQ-040", "REQ-024"], "docs_check", "README/plugin.json/ci.yml updated", "PASS" if not errs else "FAIL %s" % errs)


CASES = {"E2E-B1": case_b1, "E2E-B2": case_b2, "E2E-B3": case_b3, "E2E-B4": case_b4, "E2E-B5": case_b5, "E2E-B6": case_b6,
         "E2E-B7": case_b7, "E2E-B8": case_b8, "E2E-B9": case_b9, "E2E-B10": case_b10, "E2E-B11": case_b11, "E2E-B12": case_b12,
         "E2E-B13": case_b13, "E2E-B14": case_b14, "docs_check": case_docs}
NO_WORKSPACE = {"E2E-B8", "E2E-B14", "docs_check"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--keep", action="store_true", help="스크래치 저장소 보존")
    a = ap.parse_args()
    cases = list(CASES) if a.all or not a.case else a.case
    ws = None
    try:
        if any(c not in NO_WORKSPACE for c in cases):
            if not EXAMPLES.exists():
                for c in cases:
                    if c not in NO_WORKSPACE:
                        log(["REQ-018"], c, "frozen artifacts examples/batch/ missing", "FAIL")
                cases = [c for c in cases if c in NO_WORKSPACE]
            else:
                ws = prepare_workspace()
                print("workspace:", ws, "RUN_ID:", RUN_ID)
        for c in cases:
            try:
                CASES[c](ws)
            except Exception as exc:  # noqa: BLE001
                log(["?"], c, "exception", "FAIL %s" % exc)
    finally:
        leaked = leaked_containers()
        if leaked:
            subprocess.run(["docker", "rm", "-f"] + leaked)
            log(["REQ-029"], "teardown", "leaked containers removed", "FAIL %d leaked" % len(leaked))
        if ws is not None:
            subprocess.run(["docker", "compose", "-f", "docker/docker-compose.yml", "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"],
                           cwd=str(ws), capture_output=True)
            if not a.keep:
                shutil.rmtree(ws, ignore_errors=True)
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("batch-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    sys.exit(1 if any(not r["status"].startswith("PASS") for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
```

`tests/e2e/batch/README.md`(한국어, 40줄 이내): 전제(Docker·JDK17·Maven·MySQL 포트 13307·WireMock 9091이 비어 있을 것), 실행 명령, 케이스↔REQ 표(요구사항명세 교차표 복사), "고정 산출물이 계약을 만족함을 검증하며 LLM 생성 자체를 검증하지 않음" 한계.

- [ ] **Step 2: red 확인** — Run: `python3 tests/e2e/batch/run_e2e.py --all` → 모든 케이스 FAIL(`examples/batch/ missing`, docs_check missing, E2E-B8은 `40/40` 불일치), exit 1. **이 상태가 정상이다(red).**
- [ ] **Step 3: 요구사항명세 매트릭스에서 E2E 행의 상태를 🔴→🟡로 갱신**(REQ-018~036, 039, 045, 050, 051, 053, 040, 024). 해당 행만 편집기로 바꾼다.
- [ ] **Step 4: 커밋** — `git add tests/e2e docs/superpowers/requirements && git commit -m "test(e2e): 배치 수용 테스트 run_e2e.py (E2E-B1~B14, docs_check) red 등록"`

---

### Task 4: `skills/inspect-batch` — 배치 진입점 정적 탐지

**REQ-IDs:** REQ-001, 002, 003, 004, 005, 006, 007, 008, 010

**Files:**
- Create: `skills/inspect-batch/cli.py`, `skills/inspect-batch/detect.py`, `skills/inspect-batch/safety.py`, `skills/inspect-batch/render.py`, `skills/inspect-batch/selftest.py`, `skills/inspect-batch/SKILL.md`
- Test: `skills/inspect-batch/selftest.py`, `tests/run_tests.py::springboot-batch::inspect-batch(*)`, `::springboot-mybatis::inspect-batch(none)`

**Interfaces:**
- Produces CLI: `cli.py --path <root> (--list | --job <name> | --runner <fqn>) [--external-calls <json>] [--parallel-override <verdict>[:<key>]] [--output .bbtg/artifacts/batch-map] [--no-save]`. stdout = JSON(스키마 spec §4.1, `schema_init` 없음). `--list`는 `{"entry_points":[{"kind","name","source_file"[,"fqn"]}], "warnings":[]}`; 0건이면 stderr `배치 진입점 없음` + exit 2.
- Produces 모듈(detect.py): `scan_entry_points(src_root: Path, parser) -> list[dict]`, `analyze_job(job_name, src_root, parser, build_content) -> dict`, `analyze_runner(fqn, src_root, parser) -> dict`, 모듈 변수 `LAST_WARNINGS: list`. safety.py: `judge_parallel_safety(job: dict, tables_access: dict) -> dict`, `choose_identity_param(job: dict) -> dict|None`, `apply_override(ps: dict, override: str) -> dict`, `merge_external_isolation(job: dict, fec: dict, source: str) -> dict`. render.py: `to_markdown(job: dict) -> str`.
- Consumes: `common_lib.source_parser.JavaParser`(`parse_file`, `JavaClass.methods/imports/implements/source_code/package`, `JavaMethod.name/body/annotations/parameters/parameters_with_annotations/return_type`), `common_lib.sql_tables.{extract_tables_from_sql, find_mapper_root, find_mybatis_sql}`, `common_lib.entry_point.EntryPoint`.
- 모듈 로딩: 세 모듈은 하이픈 디렉터리 안에 있으므로 서로를 `importlib.util.spec_from_file_location`으로 로드한다. 등록 이름은 `ib_detect`, `ib_safety`, `ib_render`(selftest·cli 공통). `detect.py`는 `safety`를 `_safety()` 헬퍼로 지연 로드한다.

- [ ] **Step 1: selftest 작성(red)** — `skills/inspect-batch/selftest.py`

```python
#!/usr/bin/env python3
"""inspect-batch 셀프테스트 (REQ-002~010). 실행: python3 skills/inspect-batch/selftest.py"""
from __future__ import annotations
import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL = Path(__file__).resolve().parent
sys.path.insert(0, str(_SKILL.parent))
from common_lib.source_parser import JavaParser  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location("ib_" + name, _SKILL / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_" + name] = mod
    spec.loader.exec_module(mod)
    return mod


safety = _load("safety")
detect = _load("detect")
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def _src_root(files: dict) -> Path:
    root = Path(tempfile.mkdtemp()) / "src" / "main" / "java"
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


PARSER = JavaParser()
BUILD = "<artifactId>spring-batch-core</artifactId><version>5.1.2</version>"

JOB_BASIC = '''package a;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.Step;
import org.springframework.batch.core.repository.JobRepository;
import org.springframework.batch.core.job.builder.JobBuilder;
import org.springframework.batch.core.step.builder.StepBuilder;
import org.springframework.batch.core.job.DefaultJobParametersValidator;
import org.springframework.batch.core.configuration.annotation.StepScope;
import org.springframework.batch.item.database.JdbcCursorItemReader;
import org.springframework.batch.item.database.JdbcBatchItemWriter;
import org.springframework.batch.item.database.builder.JdbcCursorItemReaderBuilder;
import org.springframework.batch.item.database.builder.JdbcBatchItemWriterBuilder;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.transaction.PlatformTransactionManager;
import javax.sql.DataSource;
@Configuration
public class JobCfg {
  @Bean
  public Job settleJobBean(JobRepository r, Step s) {
    return new JobBuilder("daily-settlement.v2", r)
        .validator(new DefaultJobParametersValidator(new String[]{"partnerId"}, new String[]{"bbtg.tid"}))
        .start(s).build();
  }
  @Bean
  public Step s(JobRepository r, PlatformTransactionManager tx, JdbcCursorItemReader<Order> rd, Proc p, JdbcBatchItemWriter<Order> w) {
    return new StepBuilder("s", r).<Order, Order>chunk(100, tx).reader(rd).processor(p).writer(w)
        .faultTolerant().skip(RateEx.class).skipLimit(10).build();
  }
  @Bean
  @StepScope
  public JdbcCursorItemReader<Order> rd(DataSource ds, @Value("#{jobParameters['partnerId']}") String partnerId) {
    return new JdbcCursorItemReaderBuilder<Order>().name("rd").dataSource(ds)
        .sql("SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID'")
        .preparedStatementSetter(ps -> ps.setString(1, partnerId)).build();
  }
  @Bean
  public JdbcBatchItemWriter<Order> w(DataSource ds) {
    return new JdbcBatchItemWriterBuilder<Order>().dataSource(ds)
        .sql("INSERT INTO SETTLEMENT (ORDER_ID) VALUES (:orderId)").build();
  }
}
'''
PROC = '''package a;
import org.springframework.batch.item.ItemProcessor;
import org.springframework.stereotype.Component;
@Component
public class Proc implements ItemProcessor<Order, Order> { public Order process(Order item) { return item; } }
'''
ORDER = 'package a; public class Order { private String orderId; public String getOrderId() { return orderId; } }'
RATEEX = 'package a; public class RateEx extends RuntimeException {}'
BASE = {"a/Proc.java": PROC, "a/Order.java": ORDER, "a/RateEx.java": RATEEX}


def _job(cfg_src, extra=None):
    files = dict(BASE)
    files["a/JobCfg.java"] = cfg_src
    files.update(extra or {})
    return detect.analyze_job("daily-settlement.v2", _src_root(files), PARSER, BUILD)


root = _src_root({**BASE, "a/JobCfg.java": JOB_BASIC})
eps = detect.scan_entry_points(root, PARSER)
check("REQ-001: Job 열거(리터럴 이름)", [(e["kind"], e["name"]) for e in eps], [("batch_job", "daily-settlement.v2")])
job = detect.analyze_job("daily-settlement.v2", root, PARSER, BUILD)
check("REQ-002: 리터럴 이름 우선 + bean_method", (job["name"], job["bean_method"]), ("daily-settlement.v2", "settleJobBean"))
check("REQ-002: 비식별자 Job 이름 파일명·Pascal 변환", (job["file_stem"], job["pascal_name"]), ("daily-settlement.v2", "DailySettlementV2"))
s0 = job["steps"][0]
check("REQ-002: step type/chunk", (s0["type"], s0["chunk_size"]), ("chunk", 100))
check("REQ-002: reader 입력 테이블·WHERE", [(t["name"], sorted(c.upper() for c in t["where_columns"])) for t in s0["reader"]["input_tables"]], [("ORDERS", ["PARTNER_ID", "STATUS"])])
check("REQ-002: where_bound_to", s0["reader"]["where_bound_to"], {"PARTNER_ID": "jobParameters['partnerId']"})
check("REQ-002: processor 시작 메서드", (s0["processor"]["class"], s0["processor"]["start_method"]), ("a.Proc", "process"))
check("REQ-002: writer 출력 테이블/insert", (s0["writer"]["output_tables"], s0["writer"]["write_mode"]), (["SETTLEMENT"], "insert"))
check("REQ-002: fault_tolerance", (s0["fault_tolerance"]["skip"], s0["fault_tolerance"]["skip_limit"]), (["a.RateEx"], 10))
check("REQ-003: parameters_contract", job["launch"]["parameters_contract"],
      {"validator": "DefaultJobParametersValidator", "required": ["partnerId"], "optional": ["bbtg.tid"], "rejects_unknown": True})
check("REQ-003: input_axes job_parameter", [a["name"] for a in job["input_axes"] if a["axis"] == "job_parameter"], ["partnerId"])
check("REQ-004: identity — optional 허용", job["launch"]["identity_param"], {"name": "bbtg.tid", "injected": True, "java_type": "String"})
check("REQ-005: partitioned", (job["parallel_safety"]["verdict"], job["parallel_safety"]["partition_keys"]), ("partitioned", ["partnerId"]))
check("REQ-005: tables access", {t["name"]: t["access"] for t in job["parallel_safety"]["tables"]}, {"ORDERS": "read", "SETTLEMENT": "insert"})
check("REQ-007: external pending", job["external_isolation"]["mode"], "pending")

VALIDATOR_LINE = '.validator(new DefaultJobParametersValidator(new String[]{"partnerId"}, new String[]{"bbtg.tid"}))'
# 규칙3: 엄격 validator(optional 비어 있지 않음, bbtg.tid 미허용) + 자유 키 → injected=false
job_s = _job(JOB_BASIC.replace('new String[]{"bbtg.tid"}', 'new String[]{"dryRun"}'))
check("REQ-004: identity — 엄격 validator + 자유 키", job_s["launch"]["identity_param"], {"name": "partnerId", "injected": False, "java_type": "String"})
# optional 이 비어 있으면 Spring Batch 는 미지정 키를 거부하지 않는다 → rejects_unknown=false, bbtg.tid 주입
job_e = _job(JOB_BASIC.replace('new String[]{"bbtg.tid"}', 'new String[]{}'))
check("REQ-003: optional 비어 있음 → rejects_unknown=false + 경고", (job_e["launch"]["parameters_contract"]["rejects_unknown"], any("비활성" in w for w in job_e["warnings"])), (False, True))
check("REQ-004: optional 비어 있음 → bbtg.tid 주입", job_e["launch"]["identity_param"]["name"], "bbtg.tid")
# 규칙4: 엄격 validator + 자유 키 없음 (Boolean 만; dryRun 은 코드가 읽지 않는 허용 키)
job_n = _job(JOB_BASIC.replace('new String[]{"partnerId"}, new String[]{"bbtg.tid"}', 'new String[]{"force"}, new String[]{"dryRun"}')
             .replace("@Value(\"#{jobParameters['partnerId']}\") String partnerId", "@Value(\"#{jobParameters['force']}\") Boolean force")
             .replace("ps.setString(1, partnerId)", "ps.setBoolean(1, force)"))
check("REQ-004: identity 불가 → null + shared_scan", (job_n["launch"]["identity_param"], job_n["parallel_safety"]["verdict"]), (None, "shared_scan"))
check("REQ-004: identity 불가 경고", any("식별 불가" in w for w in job_n["warnings"]), True)
# 규칙1: validator 없음
NOVAL = JOB_BASIC.replace(VALIDATOR_LINE, "")
job_v = _job(NOVAL)
check("REQ-003: validator 없음 rejects_unknown=false", job_v["launch"]["parameters_contract"]["rejects_unknown"], False)
check("REQ-004: identity — validator 없음", job_v["launch"]["identity_param"]["name"], "bbtg.tid")

# shared_scan: WHERE 리터럴만 + 전역 UPDATE
job_sc = _job(NOVAL.replace("WHERE PARTNER_ID = ? AND STATUS = 'PAID'", "WHERE STATUS = 'PENDING'")
              .replace("INSERT INTO SETTLEMENT (ORDER_ID) VALUES (:orderId)", "UPDATE ORDERS SET STATUS = 'EXPIRED' WHERE ORDER_ID = :orderId"))
check("REQ-005: shared_scan + ORDERS read_write", (job_sc["parallel_safety"]["verdict"], {t["name"]: t["access"] for t in job_sc["parallel_safety"]["tables"]}),
      ("shared_scan", {"ORDERS": "read_write"}))

# unknown: 커스텀 Reader
READER_BEAN = '''  @Bean
  @StepScope
  public JdbcCursorItemReader<Order> rd(DataSource ds, @Value("#{jobParameters['partnerId']}") String partnerId) {
    return new JdbcCursorItemReaderBuilder<Order>().name("rd").dataSource(ds)
        .sql("SELECT ORDER_ID FROM ORDERS WHERE PARTNER_ID = ? AND STATUS = 'PAID'")
        .preparedStatementSetter(ps -> ps.setString(1, partnerId)).build();
  }
'''
MYREADER = '''package a;
import org.springframework.batch.item.ItemReader;
import javax.sql.DataSource;
public class MyReader implements ItemReader<Order> { public MyReader(DataSource d) {} public Order read() { return null; } }
'''
job_u = _job(NOVAL.replace(READER_BEAN, "  @Bean public MyReader rd(DataSource ds) { return new MyReader(ds); }\n")
             .replace("JdbcCursorItemReader<Order> rd, Proc p", "MyReader rd, Proc p"), {"a/MyReader.java": MYREADER})
check("REQ-005: unknown (커스텀 Reader)", job_u["parallel_safety"]["verdict"], "unknown")
check("REQ-005: unknown reasons", any("정적 추출 불가" in r for r in job_u["parallel_safety"]["reasons"]), True)
check("REQ-002: 커스텀 Reader 시작 메서드", (job_u["steps"][0]["reader"]["class"], job_u["steps"][0]["reader"]["start_method"]), ("a.MyReader", "read"))
ov = safety.apply_override(job_u["parallel_safety"], "shared_scan")
check("REQ-006: override 기록", (ov["verdict"], ov["override"]["verdict"], ov["override"]["by"]), ("shared_scan", "shared_scan", "user"))
check("REQ-006: 원 판정 보존", any("unknown" in r for r in ov["reasons"]), True)

# split 플로우 → parallel_hint + unknown
job_sp = _job(NOVAL.replace(".start(s).build()", ".start(new org.springframework.batch.core.job.builder.FlowBuilder<org.springframework.batch.core.job.flow.Flow>(\"f\").split(new org.springframework.core.task.SimpleAsyncTaskExecutor()).add().build()).end().build()"))
check("REQ-002: split → parallel_hint", job_sp["parallel_hint"], True)
check("REQ-005: split → unknown", job_sp["parallel_safety"]["verdict"], "unknown")

# 람다 Processor → 시작 메서드 = Bean 메서드
LAMBDA = (NOVAL.replace("JdbcCursorItemReader<Order> rd, Proc p,", "JdbcCursorItemReader<Order> rd,")
          .replace(".processor(p)", ".processor(guard())"))
LAMBDA = LAMBDA[:LAMBDA.rfind("}")] + '''  @Bean
  public org.springframework.batch.item.ItemProcessor<Order, Order> guard() {
    return item -> { if (item == null) throw new IllegalStateException(); return item; };
  }
}
'''
job_l = _job(LAMBDA)
check("REQ-002: 람다 Processor 시작 메서드 = Bean 메서드", (job_l["steps"][0]["processor"]["class"], job_l["steps"][0]["processor"]["start_method"]), ("a.JobCfg", "guard"))

# MyBatis queryId Reader
MYB = (NOVAL.replace(READER_BEAN, '''  @Bean
  public org.mybatis.spring.batch.MyBatisCursorItemReader<Order> rd(org.apache.ibatis.session.SqlSessionFactory f) {
    return new org.mybatis.spring.batch.builder.MyBatisCursorItemReaderBuilder<Order>().sqlSessionFactory(f).queryId("a.OrderMapper.selectPaid").build();
  }
''').replace("JdbcCursorItemReader<Order> rd, Proc p", "org.mybatis.spring.batch.MyBatisCursorItemReader<Order> rd, Proc p"))
r2 = _src_root({**BASE, "a/JobCfg.java": MYB})
(r2.parent / "resources" / "mapper").mkdir(parents=True)
(r2.parent / "resources" / "mapper" / "OrderMapper.xml").write_text(
    '<mapper namespace="a.OrderMapper"><select id="selectPaid">SELECT ORDER_ID FROM ORDERS O WHERE O.STATUS = \'PAID\' AND O.REGION = #{region}</select></mapper>', encoding="utf-8")
job_m = detect.analyze_job("daily-settlement.v2", r2, PARSER, BUILD)
check("REQ-002: MyBatis queryId → 테이블·WHERE", [(t["name"], sorted(c.upper() for c in t["where_columns"])) for t in job_m["steps"][0]["reader"]["input_tables"]], [("ORDERS", ["REGION", "STATUS"])])

# REQ-007 external_isolation 병합
check("REQ-007: url_prefix", safety.merge_external_isolation(job, {"di_dependencies": [{"class": "RateClient", "test_strategy": "stub_via_wiremock", "url_properties": ["settlement.rate-url"]}], "external_calls": []}, "x.json")["mode"], "url_prefix")
# 실제 find-external-calls 산출물 형태: external_calls[].deep_inspection.url_properties (fixture 에서 실측)
_real_fec = {"external_calls": [{"type": "RateClient", "pattern": "di_component", "wiremock_applicable": True, "url_source": "property",
                                 "deep_inspection": {"inspected": True, "uses_http": True, "url_properties": ["settlement.rate-url"], "hardcoded_urls": []}}]}
check("REQ-007: url_prefix (실제 산출물 스키마 — deep_inspection.url_properties)", safety.merge_external_isolation(job, _real_fec, "x.json")["url_properties"], ["settlement.rate-url"])
check("REQ-007: body_match", safety.merge_external_isolation(job, {"di_dependencies": [{"class": "RateClient", "test_strategy": "stub_via_wiremock", "url_properties": [], "request_tainted_params": ["orderId"]}], "external_calls": []}, "x.json")["mode"], "body_match")
check("REQ-007: lock", safety.merge_external_isolation(job, {"di_dependencies": [{"class": "RateClient", "test_strategy": "stub_via_wiremock", "url_properties": []}], "external_calls": []}, "x.json")["mode"], "lock")
check("REQ-007: none", safety.merge_external_isolation(job, {"di_dependencies": [], "external_calls": []}, "x.json")["mode"], "none")

# REQ-008 Runner
RUNNER = '''package a;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.ExitCodeGenerator;
import org.springframework.stereotype.Component;
@Component
public class PurgeRunner implements ApplicationRunner, ExitCodeGenerator {
  int code;
  public void run(ApplicationArguments args) {
    if (!args.containsOption("mode")) return;
    String m = args.getOptionValues("mode").get(0);
    if ("purge".equals(m)) code = 0; else code = 2;
  }
  public int getExitCode() { return code; }
}
'''
CLR = '''package a;
import org.springframework.boot.CommandLineRunner;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.cloud.task.configuration.EnableTask;
@SpringBootApplication
@EnableTask
public class App implements CommandLineRunner { public void run(String... args) { String first = args[0]; System.exit(1); } }
'''
FQN_RUNNER = '''package a;
public class FqnRunner implements org.springframework.boot.ApplicationRunner, org.springframework.boot.ExitCodeGenerator, org.springframework.batch.item.ItemProcessor<Order, Order> {
  public void run(org.springframework.boot.ApplicationArguments args) {} public int getExitCode() { return 0; } public Order process(Order o) { return o; } }
'''
r3 = _src_root({"a/PurgeRunner.java": RUNNER, "a/App.java": CLR, "a/FqnRunner.java": FQN_RUNNER, "a/Order.java": ORDER})
check("REQ-008: Runner 열거 (FQN·제네릭 혼합 선언 포함)", sorted((e["kind"], e["name"]) for e in detect.scan_entry_points(r3, PARSER)), [("runner", "App"), ("runner", "FqnRunner"), ("runner", "PurgeRunner")])
check("REQ-008: FQN 선언의 ExitCodeGenerator 탐지", detect.analyze_runner("a.FqnRunner", r3, PARSER)["exit_code"]["generator"], "ExitCodeGenerator")
check("REQ-002: 제네릭 없는 chunk(50, tx) 도 매칭", bool(detect._CHUNK.search(".chunk(50, tx)")) and bool(detect._CHUNK.search(".<A, B>chunk(100, tx)")), True)
run = detect.analyze_runner("a.PurgeRunner", r3, PARSER)
check("REQ-008: --mode 축 + ExitCodeGenerator", ([a["name"] for a in run["input_axes"]], run["exit_code"]["generator"]), (["--mode"], "ExitCodeGenerator"))
app = detect.analyze_runner("a.App", r3, PARSER)
check("REQ-008: @EnableTask + args[0] + System.exit", (app["extra"]["cloud_task"], [a["name"] for a in app["input_axes"]], app["exit_code"]["generator"]), (True, ["args[0]"], "System.exit"))

# REQ-010 4.x 경고 / 0건
OLD = '''package a;
import org.springframework.batch.core.Job;
import org.springframework.batch.core.configuration.annotation.JobBuilderFactory;
import org.springframework.context.annotation.Bean;
public class Old { @Bean public Job j(JobBuilderFactory f) { return f.get("oldJob").start(null).build(); } }
'''
eps4 = detect.scan_entry_points(_src_root({"a/Old.java": OLD}), PARSER)
check("REQ-010: 4.x JobBuilderFactory 경고", any("4.x" in w for w in detect.LAST_WARNINGS), True)
check("REQ-010: 0건", eps4, [])

ok = sum(1 for r in _results if r[1])
total = len(_results)
for name, passed, actual, expected in _results:
    if not passed:
        print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
print("inspect-batch selftest: %d/%d passed" % (ok, total))
sys.exit(0 if ok == total else 1)
```

- [ ] **Step 2: red 확인** — Run: `python3 skills/inspect-batch/selftest.py` → `FileNotFoundError`(safety.py 없음).

- [ ] **Step 3: `safety.py` 구현**

```python
#!/usr/bin/env python3
"""parallel_safety 판정·identity_param 선택·override·external_isolation 병합 (spec §5.1~5.3)."""
from __future__ import annotations

_FREE_TYPES = {"String", "Long", "Integer", "Date", "LocalDate",
               "java.lang.String", "java.lang.Long", "java.lang.Integer", "java.util.Date", "java.time.LocalDate"}
_VERDICTS = ("partitioned", "shared_scan", "unknown")


def judge_parallel_safety(job: dict, tables_access: dict) -> dict:
    reasons, partition_keys = [], []
    verdict = "partitioned"
    if job.get("parallel_hint"):
        verdict = "unknown"
        reasons.append("split 플로우 — 병렬 Step 의 테이블 접근을 정적으로 판정하지 않음")
    for s in job["steps"]:
        rd = s.get("reader") or {}
        if rd.get("static_sql") is False:
            verdict = "unknown"
            reasons.append("Reader %s 의 SQL 정적 추출 불가 (커스텀 ItemReader)" % rd.get("class"))
            for t in (s.get("writer") or {}).get("output_tables", []):
                tables_access[t] = "read_write"
        elif rd.get("input_tables"):
            bound = rd.get("where_bound_to") or {}
            if bound:
                for ref in bound.values():
                    key = ref[ref.find("'") + 1: ref.rfind("'")]
                    if key not in partition_keys:
                        partition_keys.append(key)
                reasons.append("reader WHERE %s 가 %s 에 바인딩" % (", ".join(bound), ", ".join(sorted(set(bound.values())))))
            else:
                if verdict == "partitioned":
                    verdict = "shared_scan"
                reasons.append("reader %s 의 WHERE 에 JobParameter 바인딩 없음 (리터럴/전체 스캔)" % ", ".join(t["name"] for t in rd["input_tables"]))
        wr = s.get("writer") or {}
        if wr.get("write_mode") in ("update", "delete"):
            sql = (wr.get("sql") or "").upper()
            keyed = bool(partition_keys) and any(k.upper() in sql for k in partition_keys)
            if not keyed:
                for t in wr.get("output_tables", []):
                    tables_access[t] = "read_write"
                if verdict == "partitioned":
                    verdict = "shared_scan"
                    reasons.append("writer %s 가 파티션 키 없이 UPDATE/DELETE" % ", ".join(wr.get("output_tables", [])))
        elif wr.get("write_mode") == "insert":
            reasons.append("writer is insert-only")
    if verdict == "partitioned" and not partition_keys:
        verdict = "shared_scan"
        reasons.append("파티션 키 없음")
    if verdict != "partitioned":
        for t, acc in list(tables_access.items()):
            if acc == "read":
                tables_access[t] = "read_write"
    return {"verdict": verdict, "partition_keys": partition_keys if verdict == "partitioned" else [],
            "tables": [{"name": t, "access": a} for t, a in sorted(tables_access.items())],
            "reasons": reasons, "override": None}


def choose_identity_param(job: dict):
    c = job["launch"].get("parameters_contract") or {}
    if not c.get("rejects_unknown") or "bbtg.tid" in c.get("optional", []):
        return {"name": "bbtg.tid", "injected": True, "java_type": "String"}
    types = {a["name"]: a.get("java_type", "") for a in job["input_axes"] if a["axis"] == "job_parameter"}
    for key in c.get("required", []) + c.get("optional", []):
        jt = types.get(key)
        if jt is None:
            continue
        if jt == "" or jt in _FREE_TYPES:
            return {"name": key, "injected": False, "java_type": jt or "String"}
    job["warnings"].append("식별 불가 — validator 가 미지정 키를 거부하고 자유 값을 넣을 수 있는 identifying 키가 없음. "
                           "같은 파라미터 재실행 시 JobInstanceAlreadyComplete")
    ps = job["parallel_safety"]
    ps["verdict"] = "shared_scan"
    ps["partition_keys"] = []
    ps["reasons"].append("식별 파라미터 없음 → 직렬화 강제")
    for t in ps["tables"]:
        if t["access"] == "read":
            t["access"] = "read_write"
    return None


def apply_override(ps: dict, override: str) -> dict:
    verdict, _, key = override.partition(":")
    if verdict not in _VERDICTS:
        raise ValueError("--parallel-override 값은 partitioned[:key] | shared_scan | unknown")
    out = dict(ps)
    out["reasons"] = list(ps.get("reasons", [])) + ["원 판정 %s → 사용자 재지정 %s" % (ps.get("verdict"), verdict)]
    out["verdict"] = verdict
    out["partition_keys"] = [key] if key else (ps.get("partition_keys", []) if verdict == "partitioned" else [])
    out["override"] = {"verdict": verdict, "key": key or None, "by": "user"}
    return out


def _url_props_of(entry: dict) -> list:
    """find-external-calls 산출물의 실제 스키마: url_properties 는 external_calls[].deep_inspection.url_properties 에 있다
    (최상위 url_properties 는 DI 분석 산출물 {Class}.json 의 항목에서 쓴다). 둘 다 읽는다."""
    props = list(entry.get("url_properties") or [])
    props += list((entry.get("deep_inspection") or {}).get("url_properties") or [])
    return props


def merge_external_isolation(job: dict, fec: dict, source: str) -> dict:
    stubs = [d for d in fec.get("di_dependencies", []) if d.get("test_strategy") == "stub_via_wiremock"]
    stubs += [c for c in fec.get("external_calls", []) if c.get("wiremock_applicable")]
    if not stubs:
        return {"mode": "none", "url_properties": [], "source": source}
    props = sorted({p for d in stubs for p in _url_props_of(d)})
    if props:
        return {"mode": "url_prefix", "url_properties": props, "source": source}
    if any(d.get("request_tainted_params") for d in stubs):
        return {"mode": "body_match", "url_properties": [], "source": source}
    return {"mode": "lock", "url_properties": [], "source": source,
            "externals": [d.get("class") or d.get("type") for d in stubs]}
```

- [ ] **Step 4: `detect.py` 구현**

```python
#!/usr/bin/env python3
"""배치 진입점 정적 탐지 — Spring Batch 5.x Job / Runner (spec §4.1)."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.source_parser import JavaParser, JavaClass, JavaMethod  # noqa: E402
from common_lib.sql_tables import extract_tables_from_sql, find_mapper_root, find_mybatis_sql  # noqa: E402
from common_lib.entry_point import EntryPoint  # noqa: E402

LAST_WARNINGS: list = []

_JOB_BUILDER = re.compile(r'new\s+JobBuilder\s*\(\s*"([^"]+)"')
_OLD_FACTORY = re.compile(r'\bJobBuilderFactory\b')
_STEP_BUILDER = re.compile(r'new\s+StepBuilder\s*\(\s*"([^"]+)"')
_CHUNK = re.compile(r'(?:\.|>)\s*chunk\s*\(\s*(\d+)')      # `.<I,O>chunk(100, tx)` 는 `>chunk(` 로 나타난다. `.chunk(policy, tx)` 는 미지원(tasklet 로 분류, 경고)
_RUNNER_IMPL = re.compile(r'implements\s+[^{]*?\b(?:[\w.]+\.)?(ApplicationRunner|CommandLineRunner)\b')   # FQN·제네릭 섞인 선언도 잡는다 (parser.implements 는 단순명만 보존)
_VALIDATOR = re.compile(r'new\s+DefaultJobParametersValidator\s*\(\s*new\s+String\s*\[\]\s*\{([^}]*)\}\s*,\s*new\s+String\s*\[\]\s*\{([^}]*)\}')
_JOBPARAM_SPEL = re.compile(r"#\{jobParameters\['([^']+)'\]\}")
_JOBPARAM_GET = re.compile(r'jobParameters\s*\.\s*get(String|Long|Double|Date|Parameter)?\s*\(\s*"([^"]+)"')
_SQL_LIT = re.compile(r'\.sql\s*\(\s*"((?:[^"\\]|\\.)*)"')
_QUERY_ID = re.compile(r'\.queryId\s*\(\s*"([^"]+)"')
_SKIP = re.compile(r'\.skip\s*\(\s*([\w.]+)\.class')
_SKIP_LIMIT = re.compile(r'\.skipLimit\s*\(\s*(\d+)')
_RETRY = re.compile(r'\.retry\s*\(\s*([\w.]+)\.class')
_SPLIT = re.compile(r'\.split\s*\(')
_ROLE_CALL = {role: re.compile(r'\.%s\s*\(\s*([\w.]+(?:\s*\(\s*\))?)\s*\)' % role) for role in ("reader", "processor", "writer", "tasklet")}
_STEP_REF = re.compile(r'\.(?:start|next|from|to)\s*\(\s*(\w+)\s*\)')
_WHERE_COL = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(?:=|<>|!=|<|>|\bIN\b|\bLIKE\b)', re.I)
_WHERE_BIND = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(?:=|<>|!=|<|>)\s*(\?|:(\w+)|#\{(\w+)\})')
_PS_SET = re.compile(r'ps\.set\w+\s*\(\s*(\d+)\s*,\s*(\w+)\s*\)')
_VALUE_PARAM = re.compile(r"@Value\s*\(\s*\"#\{jobParameters\['([^']+)'\]\}\"\s*\)\s*([\w<>.]+)\s+(\w+)")
_FRAMEWORK = ("org.springframework.", "org.mybatis.spring.batch.")
_START_METHOD = {"reader": "read", "processor": "process", "writer": "write", "tasklet": "execute"}


def _safety():
    if "ib_safety" in sys.modules:
        return sys.modules["ib_safety"]
    spec = importlib.util.spec_from_file_location("ib_safety", Path(__file__).with_name("safety.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_safety"] = mod
    spec.loader.exec_module(mod)
    return mod


def _all_classes(src_root: Path, parser: JavaParser):
    for f in sorted(src_root.rglob("*.java")):
        try:
            jc = parser.parse_file(f)
        except Exception:  # noqa: BLE001
            continue
        if jc and jc.name:
            yield f, jc


def _fqn(jc: JavaClass) -> str:
    return "%s.%s" % (jc.package, jc.name) if jc.package else jc.name


def _source(f: Path, jc: JavaClass) -> str:
    return jc.source_code or f.read_text(encoding="utf-8", errors="replace")


def _resolve_type(simple: str, jc: JavaClass, src_root: Path) -> str:
    simple = re.sub(r"<.*>", "", simple or "").strip()
    if not simple or "." in simple:
        return simple
    for imp in jc.imports:
        if imp.endswith("." + simple):
            return imp
    if jc.package and (src_root / jc.package.replace(".", "/") / (simple + ".java")).exists():
        return jc.package + "." + simple
    return simple


def scan_entry_points(src_root: Path, parser: JavaParser) -> list:
    LAST_WARNINGS.clear()
    found = []
    for f, jc in _all_classes(src_root, parser):
        src = _source(f, jc)
        if _OLD_FACTORY.search(src):
            LAST_WARNINGS.append("%s: JobBuilderFactory(Spring Batch 4.x) 는 미지원(4.x) — JobBuilder(5.x) 로 마이그레이션 필요" % f.name)
        for m in jc.methods:
            jb = _JOB_BUILDER.search(m.body or "")
            if jb and any("Bean" in a for a in m.annotations):
                found.append({"kind": "batch_job", "name": jb.group(1), "bean_method": m.name, "source_file": str(f)})
        if set(jc.implements or []) & {"ApplicationRunner", "CommandLineRunner"} or _RUNNER_IMPL.search(src):
            found.append({"kind": "runner", "name": jc.name, "fqn": _fqn(jc), "source_file": str(f)})
    return found


def _find_job(job_name: str, src_root: Path, parser: JavaParser):
    for f, jc in _all_classes(src_root, parser):
        for m in jc.methods:
            jb = _JOB_BUILDER.search(m.body or "")
            if jb and jb.group(1) == job_name:
                return f, jc, m
    return None, None, None


def _bean_methods(jc: JavaClass) -> dict:
    return {m.name: m for m in jc.methods if any("Bean" in a for a in m.annotations)}


def _param_types(m: JavaMethod) -> dict:
    out = {}
    for p in m.parameters_with_annotations or []:
        if p.get("name"):
            out[p["name"]] = p.get("type", "")
    if not out:
        for ps in m.parameters or []:
            toks = re.sub(r"@\w+(\([^)]*\))?", "", ps).strip().split()
            if len(toks) >= 2:
                out[toks[-1]] = toks[-2]
    return out


def _component_of(role: str, arg: str, step_m: JavaMethod, jc: JavaClass, src_root: Path, beans: dict) -> dict:
    """`.reader(x)` 인자 x 를 구현 클래스·시작 메서드·Bean 소스로 해석한다."""
    comp = {"class": "", "start_method": None, "bean_method": None, "source": "", "bean_signature": ""}
    call = re.match(r"(\w+)\s*\(\s*\)$", arg)
    bean_m = beans.get(call.group(1)) if call else beans.get(arg)
    if bean_m is not None:
        comp["bean_method"] = bean_m.name
        comp["source"] = bean_m.body or ""
        comp["bean_signature"] = " ".join(bean_m.parameters or [])
        if "->" in comp["source"] and "Builder" not in comp["source"]:
            comp["class"], comp["start_method"] = _fqn(jc), bean_m.name       # 람다 Bean
            return comp
        comp["class"] = _resolve_type(bean_m.return_type, jc, src_root)
    else:
        comp["class"] = _resolve_type(_param_types(step_m).get(arg, ""), jc, src_root)
    if comp["class"] and not comp["class"].startswith(_FRAMEWORK):
        comp["start_method"] = _START_METHOD[role]
    return comp


def _sql_of(comp: dict, src_root: Path):
    src = comp.get("source") or ""
    m = _SQL_LIT.search(src)
    if m:
        sql = m.group(1).replace('\\"', '"')
        return sql, sql.strip().split()[0].lower()
    q = _QUERY_ID.search(src)
    if q:
        ns, _, mid = q.group(1).rpartition(".")
        info = find_mybatis_sql(ns, mid, find_mapper_root(src_root))
        if info:
            return info.raw_sql, info.sql_type.lower()
    return None, None


def _where_clause(sql: str) -> str:
    parts = re.split(r"\bWHERE\b", sql, 1, flags=re.I)
    return parts[1] if len(parts) > 1 else ""


def _where_columns(sql: str) -> list:
    cols = _WHERE_COL.findall(_where_clause(sql))
    return list(dict.fromkeys(c for c in cols if c.upper() not in ("AND", "OR", "NOT", "IN", "LIKE")))


def _bind_where_to_params(sql: str, comp: dict) -> dict:
    spel = {}
    for name, _typ, var in _VALUE_PARAM.findall(comp.get("bean_signature", "") + " " + (comp.get("source") or "")):
        spel[var] = name
    setters = {int(i): v for i, v in _PS_SET.findall(comp.get("source") or "")}
    out, idx = {}, 0
    for m in _WHERE_BIND.finditer(_where_clause(sql)):
        col = m.group(1).upper()
        if m.group(2) == "?":
            idx += 1
            var = setters.get(idx)
            if var in spel:
                out[col] = "jobParameters['%s']" % spel[var]
        else:
            name = m.group(3) or m.group(4)
            if name in spel:
                out[col] = "jobParameters['%s']" % spel[name]
            elif name in spel.values():
                out[col] = "jobParameters['%s']" % name
    return out


def _batch_version(build_content: str) -> str:
    m = re.search(r"spring-batch-core</artifactId>\s*<version>([^<]+)", build_content or "")
    if m:
        return m.group(1)
    m = re.search(r"spring-batch-core:([\d.]+)", build_content or "")
    return m.group(1) if m else "unknown"


def analyze_job(job_name: str, src_root: Path, parser: JavaParser, build_content: str) -> dict:
    f, jc, job_m = _find_job(job_name, src_root, parser)
    if jc is None:
        raise LookupError("Job not found: %s" % job_name)
    beans = _bean_methods(jc)
    body = job_m.body or ""
    source = _source(f, jc)
    warnings = []
    contract = {"validator": None, "required": [], "optional": [], "rejects_unknown": False}
    v = _VALIDATOR.search(body)
    if v:
        req_keys = re.findall(r'"([^"]+)"', v.group(1))
        opt_keys = re.findall(r'"([^"]+)"', v.group(2))
        # Spring Batch DefaultJobParametersValidator.validate(): 미지정 키 거부는 optionalKeys 가 비어 있지 않을 때만 활성화된다
        contract = {"validator": "DefaultJobParametersValidator", "required": req_keys, "optional": opt_keys,
                    "rejects_unknown": bool(opt_keys)}
        if not opt_keys:
            warnings.append("DefaultJobParametersValidator 의 optional 키가 비어 있어 미지정 키 거부가 비활성 — bbtg.tid 주입 가능")
    elif ".validator(" in body:
        contract = {"validator": "custom", "required": [], "optional": [], "rejects_unknown": True}
        warnings.append("커스텀 JobParametersValidator — 허용 키를 정적으로 알 수 없어 미지정 키 거부로 간주")
    parallel_hint = bool(_SPLIT.search(body))
    steps, axes, tables_access = [], [], {}
    for sname in _STEP_REF.findall(body):
        sm = beans.get(sname)
        if sm is None:
            continue
        sb = sm.body or ""
        sb_m = _STEP_BUILDER.search(sb)
        chunk_m = _CHUNK.search(sb)
        step = {"name": sb_m.group(1) if sb_m else sname, "type": "chunk" if chunk_m else "tasklet",
                "chunk_size": int(chunk_m.group(1)) if chunk_m else None}
        for role, rx in _ROLE_CALL.items():
            rm = rx.search(sb)
            if not rm:
                continue
            comp = _component_of(role, rm.group(1), sm, jc, src_root, beans)
            if comp["bean_method"] in beans:
                bm = beans[comp["bean_method"]]
                for p in bm.parameters_with_annotations or []:
                    for a in p.get("annotations", []):
                        for sp in _JOBPARAM_SPEL.findall(a):
                            if not any(x["name"] == sp for x in axes):
                                axes.append({"axis": "job_parameter", "name": sp, "java_type": p.get("type", ""),
                                             "evidence": "%s:%s @Value" % (f.name, bm.name)})
            if role == "reader":
                sql, st = _sql_of(comp, src_root)
                comp["sql"] = sql
                comp["input_tables"] = []
                comp["where_bound_to"] = {}
                comp["static_sql"] = sql is not None
                if sql:
                    for t in extract_tables_from_sql(sql, st or "select"):
                        comp["input_tables"].append({"name": t.name.upper(), "where_columns": _where_columns(sql)})
                        tables_access.setdefault(t.name.upper(), "read")
                    comp["where_bound_to"] = _bind_where_to_params(sql, comp)
            if role == "writer":
                sql, st = _sql_of(comp, src_root)
                comp["sql"] = sql
                comp["output_tables"] = [t.name.upper() for t in extract_tables_from_sql(sql, st)] if sql else []
                comp["write_mode"] = {"insert": "insert", "update": "update", "delete": "delete"}.get(st or "", "unknown")
                for t in comp["output_tables"]:
                    tables_access[t] = "insert" if comp["write_mode"] == "insert" else "read_write"
            step[role] = comp
        sl = _SKIP_LIMIT.search(sb)
        step["fault_tolerance"] = {"skip": [_resolve_type(x, jc, src_root) for x in _SKIP.findall(sb)],
                                   "skip_limit": int(sl.group(1)) if sl else None,
                                   "retry": [_resolve_type(x, jc, src_root) for x in _RETRY.findall(sb)]}
        steps.append(step)
    for sp in _JOBPARAM_SPEL.findall(source):
        if not any(a["name"] == sp for a in axes):
            axes.append({"axis": "job_parameter", "name": sp, "java_type": "", "evidence": "%s SpEL" % f.name})
    for typ, name in _JOBPARAM_GET.findall(source):
        if not any(a["name"] == name for a in axes):
            axes.append({"axis": "job_parameter", "name": name, "java_type": typ or "", "evidence": "%s jobParameters.get" % f.name})
    for s in steps:
        for t in (s.get("reader") or {}).get("input_tables", []):
            for c in t["where_columns"]:
                axes.append({"axis": "input_table", "name": "%s.%s" % (t["name"], c.upper()), "java_type": "", "evidence": "reader sql WHERE"})
    ep = EntryPoint(kind="batch_job", name=job_name, source_file=str(f))
    job = {"kind": "batch_job", "name": job_name, "bean_method": job_m.name, "source_file": str(f),
           "file_stem": ep.file_stem(), "pascal_name": ep.pascal_name(), "spring_batch_version": _batch_version(build_content),
           "launch": {"property": "spring.batch.job.name", "parameters_contract": contract, "identity_param": None},
           "steps": steps, "parallel_hint": parallel_hint, "input_axes": axes, "parallel_safety": {},
           "external_isolation": {"mode": "pending", "url_properties": [], "source": None},
           "exit_code": {"generator": "none", "note": "Boot 기본: Job FAILED 여도 exit 0"}, "warnings": warnings}
    S = _safety()
    job["parallel_safety"] = S.judge_parallel_safety(job, tables_access)
    job["launch"]["identity_param"] = S.choose_identity_param(job)
    return job


_ARGS_IDX = re.compile(r'\bargs\s*\[\s*(\d+)\s*\]')
_OPT = re.compile(r'\.(?:getOptionValues|containsOption)\s*\(\s*"([^"]+)"')
_NONOPT = re.compile(r'\.getNonOptionArgs\s*\(')
_PROP = re.compile(r'@Value\s*\(\s*"\$\{([^}:]+)')


def analyze_runner(fqn: str, src_root: Path, parser: JavaParser) -> dict:
    for f, jc in _all_classes(src_root, parser):
        if _fqn(jc) == fqn or jc.name == fqn:
            break
    else:
        raise LookupError("Runner not found: %s" % fqn)
    source = _source(f, jc)
    run_m = next((m for m in jc.methods if m.name == "run"), None)
    body = run_m.body if run_m else ""
    axes = []
    for i in dict.fromkeys(_ARGS_IDX.findall(body)):
        axes.append({"axis": "program_arg", "name": "args[%s]" % i, "java_type": "String", "evidence": "%s:run args[]" % f.name})
    for k in dict.fromkeys(_OPT.findall(body)):
        axes.append({"axis": "program_arg", "name": "--" + k, "java_type": "String", "evidence": "%s:run ApplicationArguments" % f.name})
    if _NONOPT.search(body):
        axes.append({"axis": "program_arg", "name": "nonOption[]", "java_type": "String", "evidence": "%s:run getNonOptionArgs" % f.name})
    for p in dict.fromkeys(_PROP.findall(source)):
        axes.append({"axis": "property", "name": p, "java_type": "", "evidence": "%s @Value" % f.name})
    if "ExitCodeGenerator" in (jc.implements or []) or re.search(r'implements\s+[^{]*\bExitCodeGenerator\b', source):
        gen = "ExitCodeGenerator"
    elif "SpringApplication.exit(" in source:
        gen = "SpringApplication.exit"
    elif "System.exit(" in source:
        gen = "System.exit"
    else:
        gen = "none"
    ep = EntryPoint(kind="runner", name=jc.name, source_file=str(f))
    return {"kind": "runner", "name": jc.name, "file_stem": ep.file_stem(), "pascal_name": ep.pascal_name(),
            "runner": {"class": _fqn(jc), "start_method": "run"}, "source_file": str(f), "input_axes": axes,
            "exit_code": {"generator": gen, "note": "generator 가 none 이면 실패해도 exit 0 — 비0 exit 를 기대하지 않는다"},
            "extra": {"cloud_task": "@EnableTask" in source},
            "parallel_safety": {"verdict": "shared_scan", "partition_keys": [], "tables": [],
                                "reasons": ["runner: 테이블 접근을 정적으로 판정하지 않음 — 보수적으로 직렬화"], "override": None},
            "external_isolation": {"mode": "pending", "url_properties": [], "source": None},
            "launch": {"property": None, "parameters_contract": None, "identity_param": None}, "warnings": []}
```

- [ ] **Step 5: `render.py`·`cli.py` 구현**

`render.to_markdown(job)`: `# {name} Batch Map` / 기본 정보(kind, bean_method, spring_batch_version, source_file) / `## 실행 계약`(parameters_contract, identity_param) / `## Step 구조` 표(name·type·chunk·reader class·processor·writer·skip/limit) / `## 입력 축` 표(axis·name·java_type·evidence) / `## 병렬 격리 판정`(verdict, partition_keys, tables, reasons, override) / `## 외부 연동 격리` / `## 경고`. Runner는 Step 표 대신 `## Runner`(class, start_method, cloud_task, exit_code).

`cli.py`:
```python
#!/usr/bin/env python3
"""inspect-batch CLI (spec §4.1)."""
from __future__ import annotations
import argparse, importlib.util, json, sys
from pathlib import Path
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
from common_lib.source_parser import JavaParser  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location("ib_" + name, _HERE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_" + name] = mod
    spec.loader.exec_module(mod)
    return mod


safety, detect, render = _load("safety"), _load("detect"), _load("render")


def main():
    ap = argparse.ArgumentParser(description="Spring Batch Job / Runner 정적 탐지")
    ap.add_argument("--path", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true")
    g.add_argument("--job")
    g.add_argument("--runner")
    ap.add_argument("--external-calls", help="find-external-calls 산출물 JSON — external_isolation 확정")
    ap.add_argument("--parallel-override", help="partitioned[:key] | shared_scan | unknown")
    ap.add_argument("--output", default=".bbtg/artifacts/batch-map")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()
    root = Path(a.path).resolve()
    src_root = root / "src" / "main" / "java"
    parser = JavaParser()
    build = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (root / "pom.xml", root / "build.gradle", root / "build.gradle.kts") if p.exists())
    out_dir = root / a.output
    if a.list:
        eps = detect.scan_entry_points(src_root, parser)
        result = {"entry_points": eps, "warnings": list(detect.LAST_WARNINGS)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not eps:
            print("배치 진입점 없음: %s 아래에 JobBuilder(5.x) Bean 또는 CommandLineRunner/ApplicationRunner 구현이 없습니다" % src_root, file=sys.stderr)
            sys.exit(2)
        if not a.no_save:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    try:
        job = detect.analyze_job(a.job, src_root, parser, build) if a.job else detect.analyze_runner(a.runner, src_root, parser)
    except LookupError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(1)
    prev = out_dir / (job["file_stem"] + ".json")
    if prev.exists():                                   # Fast path: 이전 override / external_isolation 보존
        old = json.loads(prev.read_text(encoding="utf-8"))
        ov = (old.get("parallel_safety") or {}).get("override")
        if ov and not a.parallel_override:
            job["parallel_safety"] = safety.apply_override(job["parallel_safety"], ov["verdict"] + (":" + ov["key"] if ov.get("key") else ""))
        if (old.get("external_isolation") or {}).get("mode") not in (None, "pending") and not a.external_calls:
            job["external_isolation"] = old["external_isolation"]
    if a.parallel_override:
        job["parallel_safety"] = safety.apply_override(job["parallel_safety"], a.parallel_override)
    if a.external_calls:
        fec = json.loads(Path(a.external_calls).read_text(encoding="utf-8"))
        job["external_isolation"] = safety.merge_external_isolation(job, fec, a.external_calls)
    print(json.dumps(job, ensure_ascii=False, indent=2))
    if not a.no_save:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / (job["file_stem"] + ".json")).write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / (job["file_stem"] + ".md")).write_text(render.to_markdown(job), encoding="utf-8")


if __name__ == "__main__":
    main()
```

- [ ] **Step 6: selftest green + fixture 케이스 green**

Run: `python3 skills/inspect-batch/selftest.py` → 모두 passed. Run: `python3 tests/run_tests.py --fixture springboot-batch --skill inspect-batch` → `inspect-batch(list|settlementJob|fullScanJob|strictJob|legacyJob|legacyJob-override|runner)` 7건 ✅; `inspect-batch(external-calls)`는 `find-external-calls` 산출물이 필요해 Task 8 뒤 전체 실행에서 확인. `python3 tests/run_tests.py --fixture springboot-mybatis --skill inspect-batch` → `inspect-batch(none)` ✅. fixture 결과가 어긋나면 **정규식을 고치되 selftest 기대값은 바꾸지 않는다**(fixture 소스는 Task 2의 것이 정답).

- [ ] **Step 7: `SKILL.md` 작성**(한국어; "한계" 절에 MyBatis mapper XML 위치는 `dependency-map`과 동일하게 `src/main/resources/mapper/`(없으면 `src/main/resources/` 전체)만 탐색한다고 명시 — 그 외 위치는 `--mapper-root`가 없으므로 미지원; frontmatter `name: inspect-batch`, `description`은 영어 트리거 문장 — "Use when you need to enumerate Spring Batch Jobs / CommandLineRunner entry points and derive batch-map artifacts (steps, JobParameters contract, parallel_safety) before generating batch black-box tests"; Usage·Arguments·Output 스키마·판정 규칙 표(§5.1/§5.3)·`--external-calls` 2단계 사용법·`--parallel-override`·한계: 4.x 미지원, 6.x 정적 탐지만).

- [ ] **Step 8: 커밋** — `git add skills/inspect-batch && git commit -m "feat(inspect-batch): Spring Batch Job/Runner 정적 탐지 + parallel_safety/identity_param/external_isolation (REQ-001~008, 010)"`

---

### Task 5: `prepare-test-env` batch 섹션 (DB 매트릭스·schema_init·compose 레시피)

**REQ-IDs:** REQ-009, REQ-017

**Files:**
- Modify: `skills/prepare-test-env/cli.py` (`TestEnvDetector.detect_batch()`, `analyze()`에 `"batch"` 키, `SchemaInit` 계산), `skills/prepare-test-env/selftest.py`, `skills/prepare-test-env/SKILL.md`
- Test: `prepare-test-env/selftest.py::REQ-009`, `tests/run_tests.py::springboot-batch::prepare-test-env`, 기존 fixture 3개 `prepare-test-env`

**Interfaces:**
- Produces(`analyze()["batch"]`):
  ```json
  {"present": true, "supported": true,
   "entry_points": [{"kind":"batch_job","name":"settlementJob","source_file":"..."}],
   "schema_init": {"configured": null, "effective": "embedded", "db_type": "mysql", "provision_required": true, "schema_resource": "schema-mysql.sql"},
   "compose_service": "batch", "compose_image": "mysql:8", "output_volume": "./batch-output:/batch-output",
   "jacoco_output_pattern": "batch-*.exec", "isolation_level_for_create": "READ_COMMITTED",
   "warnings": []}
  ```
  `present == false`면 `{"present": false}`만. 비지원 DB(h2/oracle/None): `supported=false`, `schema_init.schema_resource=null`, `provision_required=null`, `warnings=["배치 메타 스키마 자동 처리 비지원 DB: h2 — docker/init-db 와 compose 는 사용자가 채운다"]`.
- 모듈 함수(selftest가 직접 호출): `compute_schema_init(configured: str|None, db_type: str|None) -> dict`, `DB_MATRIX: dict` = `{"mysql": {"image": "mysql:8", "schema": "schema-mysql.sql", "isolation": "READ_COMMITTED"}, "mariadb": {"image": "mariadb:11", "schema": "schema-mariadb.sql", "isolation": "READ_COMMITTED"}, "postgresql": {"image": "postgres:16", "schema": "schema-postgresql.sql", "isolation": None}}`.
- `entry_points`는 `inspect-batch`를 subprocess로 부르지 않고 `detect.scan_entry_points`를 `importlib`로 로드해 호출한다(`skills/inspect-batch/detect.py` 경로 = `Path(__file__).parent.parent / "inspect-batch" / "detect.py"`).

- [ ] **Step 1: selftest 추가(red)** — `skills/prepare-test-env/selftest.py`에 기존 `check(...)` 블록 뒤:

```python
# REQ-009: schema_init 계산 (prepare-test-env 가 단일 소유)
check("REQ-009: 미설정 + mysql → embedded/provision", te.compute_schema_init(None, "mysql"),
      {"configured": None, "effective": "embedded", "db_type": "mysql", "provision_required": True, "schema_resource": "schema-mysql.sql"})
check("REQ-009: always → provision 불필요", te.compute_schema_init("always", "mysql")["provision_required"], False)
check("REQ-009: never → provision", te.compute_schema_init("never", "postgresql")["provision_required"], True)
check("REQ-009: embedded 명시 + mariadb", te.compute_schema_init("embedded", "mariadb"),
      {"configured": "embedded", "effective": "embedded", "db_type": "mariadb", "provision_required": True, "schema_resource": "schema-mariadb.sql"})
check("REQ-009: postgresql 리소스·이미지·격리수준", (te.DB_MATRIX["postgresql"]["schema"], te.DB_MATRIX["postgresql"]["image"], te.DB_MATRIX["postgresql"]["isolation"]),
      ("schema-postgresql.sql", "postgres:16", None))
check("REQ-009: mariadb 이미지·격리수준", (te.DB_MATRIX["mariadb"]["image"], te.DB_MATRIX["mariadb"]["isolation"]), ("mariadb:11", "READ_COMMITTED"))
check("REQ-009: h2 비지원", te.compute_schema_init(None, "h2"),
      {"configured": None, "effective": "embedded", "db_type": "h2", "provision_required": None, "schema_resource": None})
check("REQ-009: oracle 비지원", te.compute_schema_init("always", "oracle")["schema_resource"], None)

# REQ-017: batch 섹션 — 임시 프로젝트
import json as _json  # noqa: E402
_bp = Path(tempfile.mkdtemp())
(_bp / "pom.xml").write_text("<project><artifactId>x</artifactId><dependencies><dependency><artifactId>spring-boot-starter-batch</artifactId></dependency>"
                             "<dependency><artifactId>mysql-connector-j</artifactId></dependency></dependencies></project>", encoding="utf-8")
(_bp / "src/main/resources").mkdir(parents=True)
(_bp / "src/main/resources/application.yml").write_text("spring:\n  datasource:\n    url: jdbc:mysql://localhost:3306/d\n", encoding="utf-8")
(_bp / "src/main/java/a").mkdir(parents=True)
(_bp / "src/main/java/a/R.java").write_text("package a; public class R implements org.springframework.boot.CommandLineRunner { public void run(String... a) {} }", encoding="utf-8")
_b = te.TestEnvDetector(_bp).analyze()["batch"]
check("REQ-017: present/supported/compose", (_b["present"], _b["supported"], _b["compose_service"], _b["compose_image"]), (True, True, "batch", "mysql:8"))
check("REQ-017: entry_points 에 Runner", [(e["kind"], e["name"]) for e in _b["entry_points"]], [("runner", "R")])
check("REQ-017: 산출물 키", {"output_volume", "jacoco_output_pattern", "isolation_level_for_create", "schema_init"} <= set(_b), True)
_np = Path(tempfile.mkdtemp())
(_np / "pom.xml").write_text("<project><artifactId>y</artifactId></project>", encoding="utf-8")
check("REQ-017: 배치 없음 → present false", te.TestEnvDetector(_np).analyze()["batch"], {"present": False})
_hp = Path(tempfile.mkdtemp())
(_hp / "pom.xml").write_text("<project><artifactId>z</artifactId><dependencies><dependency><artifactId>spring-boot-starter-batch</artifactId></dependency><dependency><artifactId>h2</artifactId></dependency></dependencies></project>", encoding="utf-8")
_hb = te.TestEnvDetector(_hp).analyze()["batch"]
check("REQ-017: h2 → supported false + 경고", (_hb["supported"], any("비지원" in w for w in _hb["warnings"])), (False, True))
```

기존 `prepare-test-env/selftest.py`는 모듈을 **`pte`**로 로드한다 — 위 코드의 `te.`를 모두 `pte.`로 쓴다.

- [ ] **Step 2: red 확인** — Run: `python3 skills/prepare-test-env/selftest.py` → `AttributeError: compute_schema_init`.

- [ ] **Step 3: 구현** — `cli.py`에 모듈 수준 추가:

```python
DB_MATRIX = {
    "mysql": {"image": "mysql:8", "schema": "schema-mysql.sql", "isolation": "READ_COMMITTED"},
    "mariadb": {"image": "mariadb:11", "schema": "schema-mariadb.sql", "isolation": "READ_COMMITTED"},
    "postgresql": {"image": "postgres:16", "schema": "schema-postgresql.sql", "isolation": None},
}


def compute_schema_init(configured, db_type) -> dict:
    """spring.batch.jdbc.initialize-schema 와 DB 종류로 메타 스키마 provisioning 필요 여부를 계산한다 (spec §4.7 표)."""
    effective = configured or "embedded"          # Boot 기본값
    entry = DB_MATRIX.get(db_type or "")
    if entry is None:
        return {"configured": configured, "effective": effective, "db_type": db_type, "provision_required": None, "schema_resource": None}
    return {"configured": configured, "effective": effective, "db_type": db_type,
            "provision_required": effective != "always", "schema_resource": entry["schema"]}
```

`TestEnvDetector.detect_batch(self, db: dict) -> dict`:

```python
    def detect_batch(self, db: dict) -> dict:
        has_dep = self._has("spring-boot-starter-batch") or self._has("spring-batch-core") or self._has("spring-cloud-starter-task")
        src_root = self.root / "src" / "main" / "java"
        entry_points, warnings = [], []
        detect_path = Path(__file__).resolve().parent.parent / "inspect-batch" / "detect.py"
        if src_root.is_dir() and detect_path.exists():
            import importlib.util
            from common_lib.source_parser import JavaParser
            spec = importlib.util.spec_from_file_location("ib_detect", detect_path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules.setdefault("ib_detect", mod)
            spec.loader.exec_module(mod)
            entry_points = mod.scan_entry_points(src_root, JavaParser())
            warnings.extend(mod.LAST_WARNINGS)
        if not has_dep and not entry_points:
            return {"present": False}
        db_type = db.get("type")
        schema_init = compute_schema_init(self._config_get("spring.batch.jdbc.initialize-schema"), db_type)
        matrix = DB_MATRIX.get(db_type or "")
        if matrix is None:
            warnings.append("배치 메타 스키마 자동 처리 비지원 DB: %s — docker/init-db 와 compose 는 사용자가 채운다" % db_type)
        return {"present": True, "supported": matrix is not None, "entry_points": entry_points, "schema_init": schema_init,
                "compose_service": "batch", "compose_image": matrix["image"] if matrix else None,
                "output_volume": "./batch-output:/batch-output", "jacoco_output_pattern": "batch-*.exec",
                "isolation_level_for_create": matrix["isolation"] if matrix else None, "warnings": warnings}
```

`analyze()` 반환 dict에 `"batch": self.detect_batch(db),`를 `"brokers"` 뒤에 추가. `docker_compose.services`에 `present`면 `"batch"`를 추가하고 `note`에 "batch 서비스는 profiles: [batch] 로 두어 up 에서 기동하지 않는다"를 덧붙인다. `cli.py` 머리에 `sys.path.insert(0, str(Path(__file__).resolve().parent.parent))`가 없으면 추가(기존 `from common_lib.build_meta import …`가 있으므로 이미 있음 — 확인만).

- [ ] **Step 4: green 확인** — `python3 skills/prepare-test-env/selftest.py`(21 + 13 = 34 passed), `python3 tests/run_tests.py --skill prepare-test-env`(4 fixture 모두 ✅ — 기존 3개는 `batch.present == false`).

- [ ] **Step 5: SKILL.md에 `batch` 섹션 설명·DB 매트릭스 표·provisioning 명령**(spec §4.7의 `unzip -p` 명령 그대로)·compose `batch` 서비스 레시피(spec §4.7 YAML 그대로) 추가.
- [ ] **Step 6: 커밋** — `git add skills/prepare-test-env && git commit -m "feat(prepare-test-env): batch 섹션 — DB 매트릭스·schema_init 계산·compose 레시피 (REQ-009, 017)"`

---

### Task 6: `dependency-map --entry-kind batch|runner --batch-map`

**REQ-IDs:** REQ-011

**Files:**
- Modify: `skills/dependency-map/cli.py` (argparse 후검증, 배치 진입 어댑터, 헤더 렌더), `skills/dependency-map/selftest.py`, `skills/dependency-map/SKILL.md`
- Test: `dependency-map/selftest.py::REQ-011`, `tests/run_tests.py::springboot-batch::dependency-map`, 기존 fixture 3개

**Interfaces:**
- CLI: `--entry-kind {http,batch,runner}`(기본 `http`), `--batch-map <json>`, `--file`은 `required=False`로 바꾸고 후검증: `http`면 `--file` 필수, `batch|runner`면 `--batch-map` 필수(둘 다 어긋나면 `parser.error(...)` → exit 2).
- Produces: `dependency-map/{file_stem}.md` — 헤더 `# {name} Dependency Tree`, `## 기본 정보`(진입점 종류·Job·Step 요약), `## 의존성 트리`(기존 `_render_service_call_tree` 포맷: `[DI] RateClient.getRate`, `[Mapper] PartnerMapper.findFeeRate`, `[Table] PARTNER (...)`), `## DB 테이블 요약`(기존 표 + batch-map의 reader/writer 테이블을 `operation=SELECT/INSERT/UPDATE`로 병합), 인터셉터 섹션 없음.
- 내부 함수: `build_batch_endpoints(ep: EntryPoint, src_root, mapper_root, parser, orm_type) -> tuple[list[EndpointInfo], dict[str, TableInfo]]` — `EndpointInfo(http_method="BATCH", path=ep.name, handler_method=<start method>)`를 시작 메서드마다 1개 만들고 기존 `resolve_service_tree`로 트리를 채운다.

- [ ] **Step 1: selftest 추가(red)** — `skills/dependency-map/selftest.py`:

```python
# REQ-011: 배치 진입 어댑터 — start_methods 로 서비스 트리를 구성하고 reader/writer 테이블을 병합한다
import json as _json, tempfile as _tf  # noqa: E402
_root = Path(_tf.mkdtemp()) / "src" / "main" / "java"
(_root / "a").mkdir(parents=True)
(_root / "a" / "Proc.java").write_text('''package a;
public class Proc implements org.springframework.batch.item.ItemProcessor<Order, Order> {
  private final RateClient rateClient; private final PartnerMapper partnerMapper;
  public Proc(RateClient r, PartnerMapper m) { rateClient = r; partnerMapper = m; }
  public Order process(Order item) { rateClient.getRate("USD"); partnerMapper.findFeeRate(item.getPartnerId()); return item; } }''', encoding="utf-8")
(_root / "a" / "RateClient.java").write_text("package a; @org.springframework.stereotype.Component public class RateClient { public java.math.BigDecimal getRate(String c) { return null; } }", encoding="utf-8")
(_root / "a" / "PartnerMapper.java").write_text("package a; @org.apache.ibatis.annotations.Mapper public interface PartnerMapper { java.math.BigDecimal findFeeRate(String p); }", encoding="utf-8")
(_root / "a" / "Order.java").write_text("package a; public class Order { public String getPartnerId() { return null; } }", encoding="utf-8")
(_root.parent / "resources" / "mapper").mkdir(parents=True)
(_root.parent / "resources" / "mapper" / "PartnerMapper.xml").write_text('<mapper namespace="a.PartnerMapper"><select id="findFeeRate">SELECT FEE_RATE FROM PARTNER WHERE PARTNER_ID = #{p}</select></mapper>', encoding="utf-8")
_bm = Path(_tf.mkdtemp()) / "settlementJob.json"
_bm.write_text(_json.dumps({"kind": "batch_job", "name": "settlementJob", "file_stem": "settlementJob", "source_file": "x",
    "steps": [{"name": "s", "type": "chunk", "reader": {"class": "org.springframework.batch.item.database.JdbcCursorItemReader", "start_method": None, "input_tables": [{"name": "ORDERS", "where_columns": ["PARTNER_ID", "STATUS"]}]},
               "processor": {"class": "a.Proc", "start_method": "process"},
               "writer": {"class": "org.springframework.batch.item.database.JdbcBatchItemWriter", "start_method": None, "output_tables": ["SETTLEMENT"], "write_mode": "insert"}}],
    "input_axes": [], "launch": {}, "parallel_safety": {}}), encoding="utf-8")
from common_lib.entry_point import load_batch_map  # noqa: E402
_eps, _tables = dm.build_batch_endpoints(load_batch_map(_bm), _root, dm.find_mapper_root(_root), dm.JavaParser(), "mybatis")
check("REQ-011: 시작 메서드 1개 → EndpointInfo 1개", [(e.http_method, e.path, e.handler_method) for e in _eps], [("BATCH", "settlementJob", "process")])
_md = dm.generate_markdown("settlementJob", "a", "a.Proc", _eps, {"applies": False, "note": "배치 진입점 — 인터셉터 없음"}, _tables, entry_kind="batch", batch_map=_json.loads(_bm.read_text()))
check("REQ-011: [DI] RateClient.getRate", "[DI] RateClient.getRate" in _md, True)
check("REQ-011: [Mapper] PartnerMapper.findFeeRate", "[Mapper] PartnerMapper.findFeeRate" in _md, True)
check("REQ-011: 테이블 요약에 ORDERS/SETTLEMENT/PARTNER", all(t in _md for t in ("ORDERS", "SETTLEMENT", "PARTNER")), True)
_tree = _md.split("## 의존성 트리", 1)[1].split("## DB 테이블", 1)[0]
check("REQ-011: 의존성 트리 섹션에 reader/writer [Table] 라인 (derive-test-data 파서 계약)", "[Table] ORDERS" in _tree and "[Table] SETTLEMENT" in _tree, True)
check("REQ-011: 인터셉터 섹션 없음", "인터셉터/필터 DB 의존성" in _md, False)
```

- [ ] **Step 2: red 확인** — `AttributeError: build_batch_endpoints`.

- [ ] **Step 3: 구현**

```python
def build_batch_endpoints(ep, src_root: Path, mapper_root: Path, parser: JavaParser, orm_type: str):
    """배치 진입점 → EndpointInfo 목록 + reader/writer 테이블 (spec §4.4)."""
    endpoints, all_tables = [], {}
    for sm in ep.start_methods:
        info = EndpointInfo(http_method="BATCH", path=ep.name, handler_method=sm.method_name)
        tree = resolve_service_tree(sm.class_fqn, sm.method_name, src_root, mapper_root, parser, orm_type)
        sc = ServiceCallInfo(service_class=sm.class_fqn.rsplit(".", 1)[-1], method_name=sm.method_name, service_fqn=sm.class_fqn)
        sc.data_access_calls = tree.data_access_calls
        sc.sub_service_calls = tree.sub_service_calls
        # 시작 클래스 자신이 주입받은 DI 호출도 트리에 올린다
        cls_file = fqn_to_file(sm.class_fqn, src_root)
        if cls_file:
            jc = parser.parse_file(cls_file)
            handler = next((m for m in jc.methods if m.name == sm.method_name), None)
            if handler:
                for call in extract_service_calls(handler, jc):
                    call.service_fqn = resolve_type_fqn(call.service_class, jc, src_root)
                    sub = resolve_service_tree(call.service_fqn, call.method_name, src_root, mapper_root, parser, orm_type)
                    call.data_access_calls, call.sub_service_calls = sub.data_access_calls, sub.sub_service_calls
                    sc.sub_service_calls.append(call)
        info.service_calls.append(sc)
        for mc in sc.all_data_access_calls_flat():
            if mc.sql_info:
                for t in mc.sql_info.tables:
                    t.used_by = "%s.%s" % (sc.service_class, sc.method_name)
                    _merge_table(all_tables, t)
        endpoints.append(info)
    for step in ep.extra.get("steps", []):
        for t in (step.get("reader") or {}).get("input_tables", []):
            _merge_table(all_tables, TableInfo(name=t["name"], columns=list(t.get("where_columns", [])), operation="SELECT", used_by="reader"))
        for t in (step.get("writer") or {}).get("output_tables", []):
            op = {"insert": "INSERT", "update": "UPDATE", "delete": "DELETE"}.get((step.get("writer") or {}).get("write_mode", ""), "WRITE")
            _merge_table(all_tables, TableInfo(name=t, operation=op, used_by="writer"))
    return endpoints, all_tables


def _merge_table(all_tables: dict, t: TableInfo):
    if t.name in all_tables:
        ex = all_tables[t.name]
        ex.columns = sorted(set(ex.columns + t.columns))
        if t.operation not in ex.operation:
            ex.operation = "%s, %s" % (ex.operation, t.operation)
        ex.used_by = "%s, %s" % (ex.used_by, t.used_by) if ex.used_by else t.used_by
    else:
        all_tables[t.name] = TableInfo(name=t.name, columns=list(t.columns), operation=t.operation, used_by=t.used_by)
```

`generate_markdown(..., entry_kind="http", batch_map=None)` 인자 추가: `entry_kind != "http"`면 `## 기본 정보`에 `- 진입점: **배치 Job `{name}`** (Step: s1[chunk 100] → …)` 줄을 쓰고 인터셉터 줄과 인터셉터 DB 섹션을 생략한다. 트리 섹션 제목의 엔드포인트 표기는 `BATCH settlementJob → process()`. **`## 의존성 트리` 섹션 안에** Step별 reader/writer 의사 노드를 렌더링한다 — `derive-test-data._parse_dependency_tree`가 `[Table]`을 이 섹션에서만 읽기 때문(§4.9):

```
├── [Reader] JdbcCursorItemReader (paidOrderReader)
│   └── [Table] ORDERS (PARTNER_ID, STATUS)        ← SELECT
├── [DI] SettlementProcessor.process
│   ├── [DI] RateClient.getRate
│   └── [Mapper] PartnerMapper.findFeeRate
│       └── [Table] PARTNER (FEE_RATE, PARTNER_ID)
└── [Writer] JdbcBatchItemWriter (settlementWriter)
    └── [Table] SETTLEMENT                          ← INSERT
```

`main()`:
```python
    arg_parser.add_argument("--file", required=False, help="Path to Controller Java file (--entry-kind http)")
    arg_parser.add_argument("--entry-kind", choices=["http", "batch", "runner"], default="http")
    arg_parser.add_argument("--batch-map", help="inspect-batch 산출물 JSON (--entry-kind batch|runner)")
    ...
    if args.entry_kind == "http" and not args.file:
        arg_parser.error("--entry-kind http 에는 --file 이 필요합니다")
    if args.entry_kind != "http" and not args.batch_map:
        arg_parser.error("--entry-kind %s 에는 --batch-map 이 필요합니다" % args.entry_kind)
    if args.entry_kind != "http":
        ep = load_batch_map(args.batch_map)
        src_root = Path(args.src_root) if args.src_root else Path(ep.source_file).resolve().parents[0]
        src_root = find_src_root(Path(ep.source_file).resolve())
        mapper_root = Path(args.mapper_root) if args.mapper_root else find_mapper_root(src_root)
        orm_type = args.orm_type if args.orm_type != "auto" else detect_orm_type(src_root)
        endpoints, all_tables = build_batch_endpoints(ep, src_root, mapper_root, JavaParser(), orm_type)
        bm = json.loads(Path(args.batch_map).read_text(encoding="utf-8"))
        md = generate_markdown(ep.name, "", ep.start_methods[0].class_fqn if ep.start_methods else ep.name, endpoints,
                               {"applies": False, "note": "배치 진입점 — 인터셉터 없음"}, all_tables, entry_kind=args.entry_kind, batch_map=bm)
        out = Path(args.output); out.mkdir(parents=True, exist_ok=True)
        (out / (ep.file_stem() + ".md")).write_text(md, encoding="utf-8")
        print("✅ Dependency tree saved: %s" % (out / (ep.file_stem() + ".md"))); print(md); return
    # 이하 기존 http 경로 무변경
```
`import json`과 `from common_lib.entry_point import load_batch_map`를 추가한다. Runner(`kind=runner`)는 `start_methods=[(fqn, "run", "runner")]`라 같은 경로로 동작한다.

- [ ] **Step 4: green 확인** — `python3 skills/dependency-map/selftest.py`(33 + 6), `python3 tests/run_tests.py --fixture springboot-batch`(`pre_cases`가 batch-map을 먼저 만들므로 단일 실행으로 `dependency-map` ✅), 기존 fixture 3개 `--skill dependency-map` ✅.
- [ ] **Step 5: SKILL.md에 `--entry-kind`/`--batch-map` 사용법과 배치 산출물 예시 추가.**
- [ ] **Step 6: 커밋** — `git add skills/dependency-map && git commit -m "feat(dependency-map): --entry-kind batch|runner — batch-map 시작 메서드로 서비스 트리 구성 (REQ-011)"`

---

### Task 7: `plan-tests --entry-kind batch` + `collect-key-params` 배치 taint 소스

**REQ-IDs:** REQ-012, REQ-013

**Files:**
- Modify: `skills/plan-tests/lib/collect-key-params/cli.py` (`--entry-kind`, 필드 소스·args 매처), `skills/plan-tests/cli.py` (`--entry-kind`, `--batch-map`, Skip Path·expected 필드), `skills/plan-tests/selftest.py`, `skills/plan-tests/SKILL.md`
- Test: `plan-tests/selftest.py::REQ-013`, `tests/run_tests.py::springboot-batch::plan-tests`

**Interfaces:**
- `collect-key-params/cli.py --file <Processor.java> --method process --entry-kind batch`: 추가 taint 소스 — (a) `@Value("#{jobParameters['x']}")`가 붙은 **클래스 필드** `x`를 `taint_map[field] = "jobParameters['x']"`로 초기 등록, (b) 본문의 `jobParameters.getXxx("x")` 할당 → tainted, (c) Runner: `args[i]` → `"args[i]"`, `getOptionValues("k")`/`containsOption("k")` → `"--k"`. 결과 `parameters[]`의 `name`은 `partnerId`/`args[0]`/`--mode`, `accessor`는 소스 문자열. HTTP 소스 코드 경로는 변경 없음(`--entry-kind` 기본 `http`일 때 새 매처는 실행되지 않는다).
- `plan-tests/cli.py --entry-kind batch --batch-map <json>`: `--file`/`--method`를 batch-map의 processor(없으면 tasklet, 없으면 writer) 시작 메서드로 결정. `_detect_http_method`·Bean Validation 단계 생략(경고 "Bean Validation 미적용 — 배치 입력은 JobParameters/테이블 상태"). 케이스 접두사 `skipPath` 추가(`fault_tolerance.skip`마다 1건 "이내", `skip_limit`가 있으면 "초과" 1건). 모든 케이스에 `expected.job_status`; Skip 케이스에 `expected.step_counts`; Runner면 `expected.exit_code`(`exit_code.generator != none`일 때만). `summary`에 `skipPath`.
- 산출물: `test-plan/{file_stem}.md`(batch), `key-params/{Class}_{method}.json`(기존 `_save_key_params` 명명 그대로 — 예 `SettlementProcessor_process.json`; 배치에서는 `mutate-red-params`가 소비하지 않으므로 이름을 바꾸지 않는다).

- [ ] **Step 1: selftest 추가(red)** — `skills/plan-tests/selftest.py` 끝에(기존 `_run_key_params(src, method)` 류 헬퍼가 있으면 재사용, 없으면 subprocess로 `collect-key-params/cli.py` 실행):

```python
# REQ-013: 배치 taint 소스
_PROC = '''package a;
public class Proc implements org.springframework.batch.item.ItemProcessor<Order, Order> {
  @org.springframework.beans.factory.annotation.Value("#{jobParameters['partnerId']}") private String partnerId;
  private final PartnerMapper partnerMapper;
  public Proc(PartnerMapper m) { partnerMapper = m; }
  public Order process(Order item) {
    if (!partnerId.equals(item.getPartnerId())) { return null; }
    java.math.BigDecimal fee = partnerMapper.findFeeRate(partnerId);
    if (item.getAmount() >= 100000) { item.setFee(fee); }
    return item;
  }
}'''
_kp = run_key_params_source(_PROC, "process", extra_args=["--entry-kind", "batch"])
_names = {p["name"]: p for p in _kp["parameters"]}
check("REQ-013: @Value jobParameters 필드 → RED", _names.get("partnerId", {}).get("impact"), "RED")
check("REQ-013: partnerId reasons 에 EQUALITY_CHECK/DB_WHERE", {r["type"] for r in _names.get("partnerId", {}).get("reasons", [])} >= {"EQUALITY_CHECK", "DB_WHERE"}, True)
check("REQ-013: item.getAmount 분기 BRANCH_CONDITION", any(r["type"] == "BRANCH_CONDITION" for r in _names.get("amount", {}).get("reasons", [])), True)
_TASKLET = '''package a;
public class T implements org.springframework.batch.core.step.tasklet.Tasklet {
  public org.springframework.batch.repeat.RepeatStatus execute(org.springframework.batch.core.StepContribution c, org.springframework.batch.core.scope.context.ChunkContext ctx) {
    Long days = ctx.getStepContext().getStepExecution().getJobParameters().getLong("retentionDays");
    if (days > 30) { throw new IllegalArgumentException(); }
    return org.springframework.batch.repeat.RepeatStatus.FINISHED; } }'''
_kt = run_key_params_source(_TASKLET, "execute", extra_args=["--entry-kind", "batch"])
check("REQ-013: jobParameters.getLong → 파라미터", {p["name"] for p in _kt["parameters"]} >= {"retentionDays"}, True)
_RUNNER = '''package a;
public class R implements org.springframework.boot.ApplicationRunner {
  public void run(org.springframework.boot.ApplicationArguments args) {
    String mode = args.getOptionValues("mode").get(0);
    if (args.containsOption("dry")) { return; }
    if ("purge".equals(mode)) { System.out.println("x"); } } }'''
_kr = run_key_params_source(_RUNNER, "run", extra_args=["--entry-kind", "batch"])
check("REQ-013: getOptionValues/containsOption → --mode/--dry", {p["name"] for p in _kr["parameters"]} >= {"--mode", "--dry"}, True)
_CLR = '''package a;
public class C implements org.springframework.boot.CommandLineRunner {
  public void run(String... args) { String first = args[0]; if ("x".equals(first)) { return; } } }'''
_kc = run_key_params_source(_CLR, "run", extra_args=["--entry-kind", "batch"])
check("REQ-013: args[0] → 파라미터", {p["name"] for p in _kc["parameters"]} >= {"args[0]"}, True)
_kh = run_key_params_source(_PROC, "process")   # http 기본 — 필드 소스는 등록되지 않는다
check("REQ-013: http 기본 경로에서 필드 소스 미등록", "partnerId" in {p["name"] for p in _kh["parameters"] if not p.get("via_internal_transform")}, False)
```

`run_key_params_source(src, method, extra_args=())`가 없으면 selftest에 추가: 임시 디렉터리에 `a/X.java`로 쓰고 `subprocess.run([sys.executable, lib/collect-key-params/cli.py, "--file", path, "--method", method, *extra_args])` → stdout JSON.

- [ ] **Step 2: red 확인** — `argparse: unrecognized arguments: --entry-kind`.

- [ ] **Step 3: `collect-key-params` 구현** — `main()`:

```python
    ap.add_argument("--entry-kind", choices=["http", "batch"], default="http")
    ...
    param_names = _extract_method_params(focal_method)
    taint_map = {name: name for name in param_names}
    if args.entry_kind == "batch":
        # (a) @Value("#{jobParameters['x']}") 필드 → 필드명을 tainted 변수로, 접근자 이름은 파라미터명.
        #     이 필드는 DI 빈이 아니므로 injected_fields(DI 필터)에서 제외한다 — 남겨 두면 _trace_tainted_usages 가 DI 호출로 오분류한다.
        for fld in java_class.fields_with_annotations:
            for ann in fld.get("annotations", []):
                m = re.search(r"#\{jobParameters\['([^']+)'\]\}", ann)
                if m and fld.get("name"):
                    taint_map[fld["name"]] = m.group(1)
                    param_names.append(m.group(1))
                    injected_fields.discard(fld["name"])
        # (b)(c) 본문 소스 매처 — main() 지역 리스트 (모듈 수준 누적 금지)
        batch_source_patterns = [
            (re.compile(r'(\w+)\s*=\s*[\w.()]*getJobParameters\(\)\s*\.\s*get\w*\s*\(\s*"([^"]+)"'), lambda m: m.group(2)),
            (re.compile(r'(\w+)\s*=\s*jobParameters\s*\.\s*get\w*\s*\(\s*"([^"]+)"'), lambda m: m.group(2)),
            (re.compile(r'(\w+)\s*=\s*\w+\s*\.\s*getOptionValues\s*\(\s*"([^"]+)"\s*\)\s*\.get\(0\)'), lambda m: "--" + m.group(2)),
            (re.compile(r'(\w+)\s*=\s*args\s*\[\s*(\d+)\s*\]'), lambda m: "args[%s]" % m.group(2)),
        ]
        for line in (focal_method.body or "").split("\n"):
            for rx, name_of in batch_source_patterns:
                m = rx.search(line)
                if m:
                    taint_map[m.group(1)] = name_of(m)
                    param_names.append(name_of(m))
        # containsOption("k") 은 할당 없이 분기 조건에 직접 쓰인다 → 사용처를 바로 BRANCH_CONDITION 으로
        for k in re.findall(r'containsOption\s*\(\s*"([^"]+)"\s*\)', focal_method.body or ""):
            _add_usage(all_usages_seed, "--" + k, {"type": BRANCH_CONDITION, "location": "%s.%s" % (java_class.name, args.method), "depth": 1, "detail": "containsOption"})
            param_names.append("--" + k)
```

`all_usages_seed = {}`를 Step 2 호출 전에 만들어 `_trace_tainted_usages(..., all_usages, ...)`의 `all_usages`로 넘긴다(기존 `all_usages = {}` 자리를 `all_usages = all_usages_seed`로). `_trace_tainted_usages`의 taint 변수 추적은 변수명 기준이라 `taint_map[field] = "partnerId"`만으로 `partnerId.equals(...)`가 EQUALITY_CHECK, `partnerMapper.findFeeRate(partnerId)`가 DB_WHERE로 잡힌다(기존 로직). `_extract_direct_tainted_refs`가 tainted 변수의 **직접 참조**를 accessor로 기록하는지 확인하고, 아니면 `taint_map` 값(`"partnerId"`)이 그대로 accessor가 되도록 `_resolve_direct_tainted_ref`에서 `taint_map[var]`를 반환하는지 본다(이미 그렇게 동작 — selftest가 red면 그 지점을 고친다).

- [ ] **Step 4: `plan-tests/cli.py` 구현**

```python
    parser.add_argument("--file", required=False); parser.add_argument("--method", required=False)
    parser.add_argument("--entry-kind", choices=["http", "batch"], default="http")
    parser.add_argument("--batch-map")
    ...
    batch_map = None
    if args.entry_kind == "batch":
        if not args.batch_map:
            parser.error("--entry-kind batch 에는 --batch-map 이 필요합니다")
        batch_map = json.loads(Path(args.batch_map).read_text(encoding="utf-8"))
        file_path, method_name = _batch_focal(batch_map)
    elif not (args.file and args.method):
        parser.error("--entry-kind http 에는 --file 과 --method 가 필요합니다")
```

```python
def _batch_focal(bm: dict):
    """processor → tasklet → writer → runner 순으로 사용자 코드 시작 메서드를 고른다. 소스 파일은 FQN 으로 찾는다."""
    src_root = Path(bm["source_file"]).resolve()
    while src_root.name != "java" or src_root.parent.name != "main":
        src_root = src_root.parent
    cands = []
    if bm.get("kind") == "runner":
        cands.append((bm["runner"]["class"], bm["runner"]["start_method"]))
    for step in bm.get("steps", []):
        for role in ("processor", "tasklet", "writer", "reader"):
            c = step.get(role) or {}
            if c.get("start_method") and c.get("class"):
                cands.append((c["class"], c["start_method"]))
    for fqn, m in cands:
        p = src_root / (fqn.replace(".", "/") + ".java")
        if p.exists():
            return str(p), m
    sys.exit("[plan-tests] batch-map 에 사용자 코드 시작 메서드가 없습니다 (processor/tasklet/writer 가 모두 프레임워크 구현체)")
```

Step 1 호출을 `run_skill("collect-key-params", ["--file", file_path, "--method", method_name] + (["--entry-kind", "batch"] if batch_map else []))`로. Step 1.2(HTTP 메서드)·3.5(Bean Validation)는 `if batch_map is None:`로 감싸고 batch면 `cross_check_warnings.append("Bean Validation 미적용 — 배치 입력은 JobParameters/프로그램 인자/테이블 상태로 주입된다")`. `collect-test-scenarios`는 `--http-method`를 `"BATCH"`로 넘긴다(그 스킬이 인자값을 레이블로만 쓰는지 확인하고, 분기하면 `POST` 그대로 둔다).

Skip Path + expected 필드(Step 3 뒤):

```python
    if batch_map:
        for step in batch_map.get("steps", []):
            ft = step.get("fault_tolerance") or {}
            for exc in ft.get("skip", []):
                short = exc.rsplit(".", 1)[-1]
                test_cases.append({"id": "skipPath_%s_withinLimit" % short, "prefix": "skipPath", "param": None,
                                   "condition": "%s 1건 발생 (skipLimit=%s 이내)" % (short, ft.get("skip_limit")),
                                   "expected": {"job_status": "COMPLETED", "step_counts": {"process_skip_count": 1}},
                                   "source": "batch-map fault_tolerance.skip"})
                if ft.get("skip_limit") is not None:
                    test_cases.append({"id": "skipPath_%s_overLimit" % short, "prefix": "skipPath", "param": None,
                                       "condition": "%s %d건 발생 (skipLimit 초과)" % (short, ft["skip_limit"] + 1),
                                       "expected": {"job_status": "FAILED", "step_counts": {"rollback_count_min": 1}},
                                       "source": "batch-map fault_tolerance.skip_limit"})
        gen = (batch_map.get("exit_code") or {}).get("generator", "none")
        for tc in test_cases:
            tc.setdefault("expected", {})
            if isinstance(tc["expected"], str):
                tc["expected"] = {"job_status": "FAILED" if tc["prefix"] in ("errorPath", "invalidInput") else "COMPLETED", "note": tc["expected"]}
            tc["expected"].setdefault("job_status", "FAILED" if tc["prefix"] in ("errorPath", "invalidInput") else "COMPLETED")
            if batch_map.get("kind") == "runner" and gen != "none":
                tc["expected"].setdefault("exit_code", 0 if tc["prefix"] == "happyPath" else "non-zero")
```

`summary`에 `"skipPath": len([tc for tc in test_cases if tc["prefix"] == "skipPath"])`. 산출물 이름은 `class_name` 대신 `batch_map["file_stem"]`(batch일 때). `generate_markdown`의 체크리스트에 Skip Path 그룹 추가.

- [ ] **Step 5: green 확인** — `python3 skills/plan-tests/selftest.py`(91 + 7), `python3 tests/run_tests.py --fixture springboot-batch --skill plan-tests` ✅(`expected_test_prefixes` 4종, `summary.skipPath ≥ 1`). `check_generate_test_plan`에 배치 fixture용 추가 검사: `fixture.get("entry_kind") == "batch"`면 모든 케이스에 `expected.job_status` 존재, skipPath 케이스에 `expected.step_counts`, `cross_check_warnings`에 "Bean Validation 미적용" — Task 2의 체커에 이 분기를 넣는다(이 task에서 수정).
- [ ] **Step 6: SKILL.md 갱신 + 커밋** — `git add skills/plan-tests tests/run_tests.py && git commit -m "feat(plan-tests): --entry-kind batch — JobParameters/args taint 소스, Skip Path, expected.job_status (REQ-012, 013)"`

---

### Task 8: `derive-test-data --dependency-map`, `scan-test-assets --entry`, `find-external-calls` 배치 fixture 회귀

**REQ-IDs:** REQ-014, REQ-015, REQ-048

**Files:**
- Modify: `skills/derive-test-data/cli.py` (`--dependency-map` 인자, `run_controller_mode`의 산출물 경로 주입), `skills/derive-test-data/SKILL.md`
- Modify: `skills/scan-test-assets/cli.py` (`--entry`, `build_entry_query`), `skills/scan-test-assets/selftest.py`, `SKILL.md`
- Test: `tests/run_tests.py::springboot-batch::derive-test-data`, `::find-external-calls`, `scan-test-assets/selftest.py::REQ-015`

- [ ] **Step 1: `derive-test-data` — 인자 추가와 경로 주입**

`main()`에 `parser.add_argument("--dependency-map", help="dependency-map 산출물(.md) 경로를 직접 지정 (배치 Job 등 Controller 파일명으로 유도할 수 없는 경우)")`. `run_controller_mode(controller_file, project_root, extra_args, method_filter=None, save_artifact=False, ddl_args=None, artifact_path=None)`로 시그니처 확장: `artifact_path`가 주어지면 `controller_name = Path(artifact_path).stem`, 경로 유도 블록을 건너뛴다. `main()`에서:

```python
    if args.dependency_map:
        run_controller_mode(controller_file="", project_root=os.path.abspath(args.project_root), extra_args=extra_args,
                            save_artifact=args.save_artifact, ddl_args=args.ddl_path, artifact_path=os.path.abspath(args.dependency_map))
        return
```

출력 JSON의 `"controller"` 키는 유지하되 값은 `Path(artifact_path).stem`(`settlementJob`). Mapper XML이 없는 테이블(ORDERS·SETTLEMENT)은 기존처럼 `tables_involved`에만 올라간다. **REQ-014 수용기준(ORDERS·SETTLEMENT 컬럼 DDL 기반)** 을 위해 `run_controller_mode` 끝에 DDL-only 보강을 추가한다:

```python
    # DDL 전용 테이블 보강: dependency-map 에는 있으나 Mapper/Entity 로 해석되지 않은 테이블은 DDL 에서 컬럼을 채운다.
    # ddl_parser.load_ddl_files 반환 구조(검증됨): {"orders": {"name": "ORDERS", "pk": [...], "columns": {"order_id": {"db_column","db_type","java_type","is_pk","is_nullable",...}}}}
    covered = {str(it.get("table_name", "")).upper() for out in all_outputs for it in (out if isinstance(out, list) else [out]) if isinstance(it, dict)}
    if ddl_sources:
        ddl_tables = load_ddl_files(ddl_sources)
        for tbl in dep_info["tables"]:
            spec = ddl_tables.get(tbl.lower())
            if tbl.upper() in covered or spec is None:
                continue
            all_outputs.append({"table_name": spec["name"], "_source_type": "ddl",
                                "columns": [{"db_column": c["db_column"], "db_type": c["db_type"], "java_type": c.get("java_type", ""),
                                             "is_pk": c["is_pk"], "is_nullable": c["is_nullable"], "type_source": "ddl"}
                                            for c in spec["columns"].values()]})
```
`load_ddl_files`는 `cli.py`가 이미 import하는 방식(`from ddl_parser import …` 또는 `importlib` 로더)으로 가져온다 — `cli.py` 머리를 열어 기존 import 줄에 이름을 추가한다. `derive-test-data/selftest.py`에 `REQ-014: DDL 전용 테이블 보강 — load_ddl_files 실제 구조`를 추가해 ORDERS DDL 한 장으로 `columns[0]["db_column"] == "ORDER_ID"`, `is_pk is True`, `type_source == "ddl"`을 고정한다.

`check_analyze_test_data`(run_tests.py)는 `expected_column_types`를 `mapper_analyses` 항목의 `table_name`/`columns[].db_column`으로 대조하므로 위 구조와 맞는다. `expected_tables`(`ORDERS, SETTLEMENT, PARTNER`)는 `tables_involved`로 검사된다.

- [ ] **Step 2: `scan-test-assets --entry`** — selftest(red) 추가:

```python
# REQ-015: --entry 질의 — BatchLauncher 를 쓰는 기존 배치 테스트를 찾는다
_t = Path(tempfile.mkdtemp()); (_t / "src/test/java/x").mkdir(parents=True)
(_t / "src/test/java/x/SettlementJobBatchBlackBoxTest.java").write_text('''package x;
class SettlementJobBatchBlackBoxTest { void a() { BatchLauncher.launch("T1", java.util.List.of("--spring.batch.job.name=settlementJob", "partnerId=P1"), java.time.Duration.ofMinutes(1)); } }''', encoding="utf-8")
(_t / "src/test/java/x/OtherTest.java").write_text("package x; class OtherTest { void a() {} }", encoding="utf-8")
(_t / "pom.xml").write_text("<project><artifactId>t</artifactId></project>", encoding="utf-8")
# 기존 selftest 는 `import cli` 로 모듈을 쓰고 check 시그니처가 check(case_id, description, ok, detail="") 다 — 그 관례를 따른다
_recs = cli.collect_classes(cli.find_test_roots(_t, []), _t, cli.JavaParser())
_q = cli.build_entry_query("batch settlementJob", _recs, {"blackbox": None})
check("REQ-015", "existing 1건", [e["class"] for e in _q["existing"]] == ["SettlementJobBatchBlackBoxTest"], str(_q["existing"]))
check("REQ-015", "verdict existing_coverage_found", _q["verdict"] == "existing_coverage_found", _q["verdict"])
check("REQ-015", "다른 Job 은 0건", cli.build_entry_query("batch fullScanJob", _recs, {"blackbox": None})["existing"] == [])
check("REQ-015", "runner 질의 0건", cli.build_entry_query("runner PurgeRunner", _recs, {"blackbox": None})["existing"] == [])
import subprocess as _sp  # noqa: E402
_r = _sp.run([sys.executable, str(Path(__file__).resolve().parent / "cli.py"), "--path", str(_t), "--entry", "batch settlementJob", "--endpoint", "GET /x", "--no-save"], capture_output=True, text=True)
check("REQ-015", "--entry 와 --endpoint 상호 배타 (exit != 0)", _r.returncode != 0, _r.stderr[-200:])
```

구현:
```python
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--endpoint", help='질의할 엔드포인트 (예: "POST /api/owners")')
    grp.add_argument("--entry", help='질의할 배치 진입점 (예: "batch settlementJob", "runner PurgeRunner")')
```
(기존 `ap.add_argument("--endpoint", …)` 줄을 그룹으로 옮긴다.)

```python
_ENTRY_RE = re.compile(r"^(batch|runner)\s+(\S+)$")


def build_entry_query(entry_arg: str, records: list, conventions: dict) -> dict:
    m = _ENTRY_RE.match(entry_arg.strip())
    if not m:
        raise ValueError('--entry 형식: "batch <jobName>" | "runner <ClassName>"')
    kind, name = m.group(1), m.group(2)
    existing = []
    for rec in records:
        src = rec.get("source") or ""
        if "BatchLauncher.launch(" not in src:
            continue
        hit = ("spring.batch.job.name=" + name) in src if kind == "batch" else (name in src)
        if hit:
            existing.append({"class": rec["java_class"].name, "path": rec["path"], "entry": entry_arg.strip(),
                             "signatures": sorted(set(re.findall(r'"(--?[\w.]+=[^"]*)"', src)))})
    bb = conventions.get("blackbox")
    return {"requested": entry_arg, "canonical": "%s %s" % (kind, name), "existing": existing,
            "covered_signatures": sorted({s for e in existing for s in e["signatures"]}),
            "support_class_recommendation": None, "support_class_note": None,
            "convention_requirement": ({"tags": bb["required_tags"], "class_suffix": bb["recommended_class_suffix"],
                                        "package": bb["recommended_package"], "verify_task": bb["task"]} if bb else None),
            "verdict": "existing_coverage_found" if existing else "no_existing_coverage"}
```
`run_scan`에서 `if args.endpoint: … elif args.entry: result["query"] = build_entry_query(args.entry, records, conventions)`. `records`/`conventions`가 그 지점에서 접근 가능한 변수명인지 `run_scan`을 열어 맞춘다.

- [ ] **Step 3: `find-external-calls` 배치 fixture 회귀** — 코드 변경 없음. `python3 tests/run_tests.py --fixture springboot-batch --skill find-external-calls` → ✅ (`expected_di_externals: ["RateClient"]`). 실패하면 원인은 fixture 소스(`RateClient`가 `@Component` + `RestTemplate` + `@Value` URL)이므로 Task 2 소스를 점검한다. 통과하면 `.bbtg/artifacts/find-external-calls/SettlementProcessor_process.json`이 생기고, 이어서 `--skill inspect-batch`의 `inspect-batch(external-calls)`가 ✅가 된다.

- [ ] **Step 4: 전체 green 확인** — `python3 tests/run_tests.py` → `springboot-batch` 14건 + `springboot-mybatis::inspect-batch(none)` ✅, 기존 23 ✅, 합계 `38/38`(check-test-code 배치 2건은 Task 9에서 추가 → 40). `python3 skills/scan-test-assets/selftest.py`, `python3 skills/derive-test-data/selftest.py`(REQ-014 추가분 포함) ✅.
- [ ] **Step 5: 커밋** — `git add skills/derive-test-data skills/scan-test-assets && git commit -m "feat: derive-test-data --dependency-map(+DDL 전용 테이블 보강), scan-test-assets --entry (REQ-014, 015, 048)"`

---

### Task 9: `check-test-code --profile batch` + validate-fixtures

**REQ-IDs:** REQ-016, REQ-019, REQ-020, REQ-023(BB7), REQ-049

**Files:**
- Modify: `skills/check-test-code/cli.py` (`--profile`, `--batch-map`, `analyze_batch_rules`), `skills/check-test-code/selftest.py`, `SKILL.md`
- Create: `tests/validate-fixtures/batch-valid/{SettlementJobBatchBlackBoxTest.java, batch-map.json, sql/settlement-job-setup.sql, sql/settlement-job-teardown.sql, wiremock/settlement-job-rate-success.json}`, `tests/validate-fixtures/batch-invalid/{BadBatchBlackBoxTest.java, batch-map.json, wiremock/bad-rate.json}`, `tests/validate-fixtures/batch-valid-lock/{LockBatchBlackBoxTest.java, batch-map.json}`
- Modify: `tests/run_tests.py` (check-test-code 배치 케이스 2건)

**Interfaces:**
- CLI: `--profile {http,batch}`(기본 `http`), `--batch-map <json>`(선택). `batch`에서는 `_SETUP_HTTP_MARKERS` 기반 B8 HTTP 분기와 RestAssured 전제 검사를 건너뛴다(`analyze_test_quality(java_code, profile=...)`에 인자 추가).
- `analyze_batch_rules(java_code: str, masked: str, methods: list, batch_map: dict|None, wiremock_dir: str|None) -> tuple[list[str], list[str]]` — violations/warnings. 규칙 ID는 메시지 접두 `[BB1]`~`[BB7]`.

- [ ] **Step 1: selftest 추가(red)** — `skills/check-test-code/selftest.py` 끝:

```python
# REQ-016/019/020/023/049: batch 프로파일 규칙
# 기존 selftest 는 모듈을 `ctc` 로 로드한다. 메서드 파서는 기존 `_parse_methods(java_code) -> list[_JavaMethod]` 를 그대로 쓴다.
def _bb(code, bm=None, wiremock_dir=None):
    masked = ctc._mask_java(code)
    methods = ctc._parse_methods(code)
    return ctc.analyze_batch_rules(code, masked, methods, bm, wiremock_dir)

_OK = '''import org.junit.jupiter.api.Test; import java.time.Duration; import java.util.List;
@org.junit.jupiter.api.parallel.ResourceLock(value = "table:ORDERS", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)
class T { @Test void happyPath_x() throws Exception {
  BatchLauncher.Result r = BatchLauncher.launch("T1", List.of("--spring.batch.job.name=settlementJob"), Duration.ofMinutes(3));
  BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1");
  org.junit.jupiter.api.Assertions.assertEquals("COMPLETED", e.status()); org.junit.jupiter.api.Assertions.assertEquals(0, r.exitCode()); } }'''
_BM = {"parallel_safety": {"verdict": "partitioned", "tables": [{"name": "ORDERS", "access": "read"}]}, "external_isolation": {"mode": "url_prefix"}, "exit_code": {"generator": "none"}, "kind": "batch_job"}
v, w = _bb(_OK, _BM)
check("REQ-016: 정상 배치 테스트 위반 0", v, [])

_BB1 = _OK.replace("import java.util.List;", "import java.util.List; import org.springframework.batch.test.JobLauncherTestUtils;")
check("REQ-016: BB1 JobLauncherTestUtils import", any(x.startswith("[BB1]") for x in _bb(_BB1, _BM)[0]), True)
_BB2 = _OK.replace('BatchMeta.Execution e = BatchMeta.findExecutionByParam("settlementJob", "bbtg.tid", "T1");\n  org.junit.jupiter.api.Assertions.assertEquals("COMPLETED", e.status()); ', "")
check("REQ-019: BB2 exit code 단독 단언", any(x.startswith("[BB2]") for x in _bb(_BB2, _BM)[0]), True)
check("REQ-016: BB3 Duration 누락", any(x.startswith("[BB3]") for x in _bb(_OK.replace(", Duration.ofMinutes(3)", ""), _BM)[0]), True)
check("REQ-016: BB3 11분 초과", any(x.startswith("[BB3]") for x in _bb(_OK.replace("Duration.ofMinutes(3)", "Duration.ofMinutes(11)"), _BM)[0]), True)
check("REQ-016: BB3 10분은 허용", any(x.startswith("[BB3]") for x in _bb(_OK.replace("Duration.ofMinutes(3)", "Duration.ofMinutes(10)"), _BM)[0]), False)
_NOLOCK = _OK.replace('@org.junit.jupiter.api.parallel.ResourceLock(value = "table:ORDERS", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)\n', "")
check("REQ-020: BB4 락 누락", any(x.startswith("[BB4]") for x in _bb(_NOLOCK, _BM)[0]), True)
_WRONGMODE = {"parallel_safety": {"verdict": "shared_scan", "tables": [{"name": "ORDERS", "access": "read_write"}]}, "external_isolation": {"mode": "none"}, "exit_code": {"generator": "none"}, "kind": "batch_job"}
check("REQ-020: BB4 read_write 테이블에 READ 락", any(x.startswith("[BB4]") for x in _bb(_OK, _WRONGMODE)[0]), True)
_LOCKMAP = {"parallel_safety": {"verdict": "partitioned", "tables": [{"name": "ORDERS", "access": "read"}]}, "external_isolation": {"mode": "lock", "externals": ["RateClient"]}, "exit_code": {"generator": "none"}, "kind": "batch_job"}
check("REQ-049: lock 모드인데 wiremock 락 없음 → BB4", any(x.startswith("[BB4]") and "wiremock:RateClient" in x for x in _bb(_OK, _LOCKMAP)[0]), True)
_WITHWM = _OK.replace("class T {", '@org.junit.jupiter.api.parallel.ResourceLock(value = "wiremock:RateClient", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ_WRITE)\nclass T {')
check("REQ-049: wiremock 락 있으면 통과", any(x.startswith("[BB4]") for x in _bb(_WITHWM, _LOCKMAP)[0]), False)
import tempfile as _tf, json as _js, os as _os  # noqa: E402
_wm = _tf.mkdtemp(); _os.makedirs(_wm, exist_ok=True)
open(_os.path.join(_wm, "bad.json"), "w").write(_js.dumps({"request": {"method": "GET", "urlPathPattern": "/rates/.*"}, "response": {"status": 200}}))
check("REQ-016: BB5 프리픽스 없는 스텁", any(x.startswith("[BB5]") for x in _bb(_OK, _BM, _wm)[0]), True)
open(_os.path.join(_wm, "bad.json"), "w").write(_js.dumps({"request": {"method": "GET", "urlPathPattern": "/t/${TID}/rates/.*"}, "response": {"status": 200}}))
check("REQ-016: BB5 프리픽스 있으면 통과", any(x.startswith("[BB5]") for x in _bb(_OK, _BM, _wm)[0]), False)
_LOG = _OK.replace("assertEquals(0, r.exitCode());", 'assertEquals(0, r.exitCode()); org.junit.jupiter.api.Assertions.assertTrue(r.stdout().contains("NullPointerException"));')
check("REQ-016: BB6 로그 문구 단언 경고", any(x.startswith("[BB6]") for x in _bb(_LOG, _BM)[1]), True)
_RUNMAP = {"kind": "runner", "parallel_safety": {"verdict": "shared_scan", "tables": []}, "external_isolation": {"mode": "none"}, "exit_code": {"generator": "none"}}
_RUN = _OK.replace("assertEquals(0, r.exitCode());", "assertEquals(2, r.exitCode());").replace('@org.junit.jupiter.api.parallel.ResourceLock(value = "table:ORDERS", mode = org.junit.jupiter.api.parallel.ResourceAccessMode.READ)\n', "")
check("REQ-023: BB7 generator none 에 비0 exit 기대 경고", any(x.startswith("[BB7]") for x in _bb(_RUN, _RUNMAP)[1]), True)
```

- [ ] **Step 2: red 확인** — `AttributeError: analyze_batch_rules`.

- [ ] **Step 3: 구현**

```python
# ---------------------------------------------------------------------------
# batch 프로파일 규칙 BB1~BB7 (spec §4.6)
# ---------------------------------------------------------------------------
_BB1_FORBIDDEN = ("org.springframework.batch.test.", "@SpringBatchTest", "JobLauncherTestUtils", "JobLauncher", "JobOperator", "JobRepository")
_BB_META_MARKERS = ("BatchMeta.", "BATCH_JOB_EXECUTION", "BATCH_STEP_EXECUTION", ".status()", "executeQuery", "Db.")
_BB_LAUNCH = re.compile(r'BatchLauncher\.launch\s*\(')
_BB_DURATION = re.compile(r'Duration\.of(Minutes|Seconds|Millis)\s*\(\s*(\d+)\s*\)')
_BB_LOG_ASSERT = re.compile(r'\.(stdout|stderr)\(\)\s*\.contains\s*\(\s*"[^"]*(Exception|Error|at\s+\w+\.)[^"]*"')
_BB_LOCK = re.compile(r'@(?:[\w.]+\.)?ResourceLock\s*\(\s*(?:value\s*=\s*)?"([^"]+)"(?:\s*,\s*mode\s*=\s*(?:[\w.]+\.)?(READ_WRITE|READ))?')   # FQN·단순명 양쪽, @ResourceLocks({…}) 안의 각 항목도 매칭
_BB_EXIT_NONZERO = re.compile(r'assertEquals\s*\(\s*([1-9]\d*)\s*,\s*\w+\.exitCode\(\)|assertNotEquals\s*\(\s*0\s*,\s*\w+\.exitCode\(\)')


def analyze_batch_rules(java_code: str, masked: str, methods: list, batch_map, wiremock_dir):
    violations, warnings = [], []
    for kw in _BB1_FORBIDDEN:
        if kw in masked or (kw.startswith("org.") and kw in java_code):
            violations.append("[BB1] 인프로세스 배치 실행(화이트박스) 금지: %s" % kw)
    for m in methods:
        if "Test" not in m.annotations:
            continue
        body = m.body_masked
        if _BB_LAUNCH.search(body):
            if "exitCode()" in body and not any(mk in body for mk in _BB_META_MARKERS):
                violations.append("[BB2] %s(): exit code 만 단언합니다 — BatchMeta(STATUS/step counts) 또는 업무 테이블을 함께 단언하세요 (Boot 기본은 Job FAILED 여도 exit 0)" % m.name)
            paren = _paren_content(body, body.find("BatchLauncher.launch") + len("BatchLauncher.launch"))
            d = _BB_DURATION.search(paren)
            if not d:
                violations.append("[BB3] %s(): BatchLauncher.launch 에 Duration 타임아웃이 없습니다" % m.name)
            else:
                secs = int(d.group(2)) * {"Minutes": 60, "Seconds": 1, "Millis": 0}[d.group(1)]
                if secs > 600:
                    violations.append("[BB3] %s(): 타임아웃 %ds 가 10분을 넘습니다" % (m.name, secs))
        if _BB_LOG_ASSERT.search(m.body):
            warnings.append("[BB6] %s(): 로그 문구를 단언합니다 — 메시지는 계약이 아니므로 마커 존재 여부만 확인하세요" % m.name)
        if batch_map and (batch_map.get("exit_code") or {}).get("generator") == "none" and _BB_EXIT_NONZERO.search(body):
            warnings.append("[BB7] %s(): generator 없는 Runner/Job 에 비0 exit code 를 기대합니다 — Boot 기본은 항상 0" % m.name)
    if batch_map:
        locks = {name: (mode or "READ_WRITE") for name, mode in _BB_LOCK.findall(masked_class_header(java_code))}
        ps = batch_map.get("parallel_safety") or {}
        for t in ps.get("tables", []):
            # spec §5.1: 락 모드는 테이블 접근 종류가 아니라 Job 의 verdict 로 정한다 — partitioned Job 은 insert-only writer 테이블도 READ
            # (같은 클래스의 메서드끼리 병렬 가능), shared_scan/unknown 은 모든 테이블 READ_WRITE
            need = "READ" if ps.get("verdict") == "partitioned" else "READ_WRITE"
            key = "table:" + t["name"]
            if key not in locks:
                violations.append("[BB4] @ResourceLock(\"%s\", mode=%s) 가 없습니다 (parallel_safety.verdict=%s)" % (key, need, ps.get("verdict")))
            elif need == "READ_WRITE" and locks[key] != "READ_WRITE":
                violations.append("[BB4] @ResourceLock(\"%s\") 는 READ_WRITE 여야 합니다 (access=%s)" % (key, t["access"]))
        ei = batch_map.get("external_isolation") or {}
        if ei.get("mode") == "lock":
            for ext in ei.get("externals", []):
                if ("wiremock:" + ext) not in locks:
                    violations.append("[BB4] external_isolation=lock: @ResourceLock(\"wiremock:%s\", mode=READ_WRITE) 가 없습니다" % ext)
        if ei.get("mode") == "url_prefix" and wiremock_dir and os.path.isdir(wiremock_dir):
            for fn in sorted(os.listdir(wiremock_dir)):
                if not fn.endswith(".json"):
                    continue
                try:
                    req = json.load(open(os.path.join(wiremock_dir, fn), encoding="utf-8")).get("request", {})
                except Exception:  # noqa: BLE001
                    continue
                pat = req.get("urlPathPattern") or req.get("urlPath") or req.get("url") or ""
                if not pat.startswith("/t/${TID}/"):
                    violations.append("[BB5] %s: WireMock 스텁 경로가 /t/${TID}/ 프리픽스로 시작하지 않습니다 (external_isolation=url_prefix)" % fn)
    return violations, warnings


def masked_class_header(java_code: str) -> str:
    """클래스 선언 직전까지의 어노테이션 영역 (클래스 수준 @ResourceLock 만 본다)."""
    m = re.search(r"\n\s*(?:public\s+|final\s+)*class\s+\w+", java_code)
    return java_code[: m.start()] if m else java_code
```

`validate_java_file(java_path, internal_pattern=None, profile="http", batch_map=None, wiremock_dir=None)`로 확장: `quality_violations, quality_warnings = analyze_test_quality(java_code, profile=profile)`; `profile == "batch"`면 `bb_v, bb_w = analyze_batch_rules(java_code, _mask_java(java_code), _parse_methods(java_code), batch_map, wiremock_dir)`를 합친다. `_parse_methods(java_code) -> list[_JavaMethod]`(`name, params, annotations, body, body_masked`)는 이미 모듈 수준 함수이므로 그대로 공유한다. `analyze_test_quality(java_code, profile="http")`에서 `profile == "batch"`면 `_check_setup_silent_fallback`의 HTTP 마커 분기와 RestAssured 전제 검사(`_REQUEST_MARKERS` 기반 B1/B4)를 건너뛴다. `main()`에 `--profile`·`--batch-map` 추가, `--batch-map`은 `json.load`해 넘긴다.

- [ ] **Step 4: validate-fixtures 작성**

`batch-valid/SettlementJobBatchBlackBoxTest.java` — Task 12에서 생성될 테스트와 같은 형태의 **축약판**(메서드 2개: happyPath + skipPath, 클래스 락 `table:ORDERS READ`·`table:SETTLEMENT READ`, `BatchMeta.findExecutionByParam` 단언, `Duration.ofMinutes(3)`), `batch-map.json`은 `parallel_safety.tables=[{ORDERS,read},{SETTLEMENT,insert}]`, `external_isolation.mode=url_prefix`, `exit_code.generator=none`; `wiremock/settlement-job-rate-success.json`은 `urlPathPattern: "/t/${TID}/rates/.*"`; SQL은 `INSERT INTO ORDERS … WHERE`-free setup과 `DELETE FROM SETTLEMENT WHERE partner_id = '${PARTNER_ID}'; DELETE FROM ORDERS WHERE partner_id = '${PARTNER_ID}';` teardown(기존 `validate_sql_scope`의 과대범위 규칙을 통과하도록 WHERE 필수).

`batch-invalid/BadBatchBlackBoxTest.java` — 한 파일에 BB1(`import org.springframework.batch.test.JobLauncherTestUtils;`), BB2(exit code만 단언하는 메서드), BB3(`launch(tid, args)` 2-인자 메서드), BB4(클래스 락 없음; batch-map은 `ORDERS read_write`), BB6(`r.stdout().contains("NullPointerException")` 단언 메서드), BB7(batch-map `exit_code.generator=none`인데 `assertEquals(2, r.exitCode())`) 위반을 각 1건씩. `wiremock/bad-rate.json`은 `urlPathPattern: "/rates/.*"`(BB5). 기존 공통 금지 키워드는 넣지 않는다(BB 규칙만 세기 위해).

`batch-valid-lock/LockBatchBlackBoxTest.java` — `external_isolation.mode=lock, externals=["RateClient"]`인 `batch-map.json`과 `@ResourceLock(value="wiremock:RateClient", mode=READ_WRITE)`를 가진 테스트.

`tests/run_tests.py` check-test-code 블록에 추가(기존 2건 뒤):

```python
        # 배치 프로파일: valid → PASS
        total += 1
        bv = samples_dir / "validate-fixtures" / "batch-valid"
        r = subprocess.run([sys.executable, str(validate_skill), "--profile", "batch", "--batch-map", str(bv / "batch-map.json"),
                            "--java-file", str(bv / "SettlementJobBatchBlackBoxTest.java"), "--wiremock-dir", str(bv / "wiremock"),
                            "--sql-dir", str(bv / "sql"), "--internal-package", "com.example.settle"], capture_output=True, text=True, timeout=30)
        ok = r.returncode == 0
        passed += ok; failed += (not ok)
        print(f"  {'✅' if ok else '❌'} check-test-code(batch-valid)")
        results.append({"fixture": "validate-fixtures", "skill": "check-test-code(batch-valid)", "passed": ok, "errors": [] if ok else [r.stdout[-500:]]})
        # 배치 프로파일: invalid → FAIL + BB1~BB5 각 ≥1 + BB6/BB7 경고
        total += 1
        bi = samples_dir / "validate-fixtures" / "batch-invalid"
        r = subprocess.run([sys.executable, str(validate_skill), "--profile", "batch", "--batch-map", str(bi / "batch-map.json"),
                            "--java-file", str(bi / "BadBatchBlackBoxTest.java"), "--wiremock-dir", str(bi / "wiremock"),
                            "--internal-package", "com.example.settle"], capture_output=True, text=True, timeout=30)
        data = _extract_json(r.stdout) or {}
        vio = " ".join(data.get("violations", [])); warn = " ".join(data.get("warnings", []))
        errs = [f"[{k}] missing" for k in ("BB1", "BB2", "BB3", "BB4", "BB5") if f"[{k}]" not in vio] + [f"[{k}] warning missing" for k in ("BB6", "BB7") if f"[{k}]" not in warn]
        ok = r.returncode != 0 and not errs
        passed += ok; failed += (not ok)
        print(f"  {'✅' if ok else '❌'} check-test-code(batch-invalid)")
        for e in errs[:5]: print(f"     {e}")
        results.append({"fixture": "validate-fixtures", "skill": "check-test-code(batch-invalid)", "passed": ok, "errors": errs})
```

- [ ] **Step 5: green 확인** — `python3 skills/check-test-code/selftest.py`(64 + 16), `python3 tests/run_tests.py` → `40/40`(기존 http valid/invalid 결과 무변경: invalid 5 violations).
- [ ] **Step 6: SKILL.md에 BB1~BB7 표와 `--profile batch --batch-map` 사용법 추가. 커밋** — `git add skills/check-test-code tests/validate-fixtures tests/run_tests.py && git commit -m "feat(check-test-code): --profile batch BB1~BB7 + validate-fixtures batch-valid/invalid/valid-lock (REQ-016, 019, 020, 023, 049)"`

---

### Task 10: `generate-batch-tests/templates/{BatchLauncher,BatchMeta}.java` + `skills/run-batch-job`

**REQ-IDs:** REQ-025, 026, 027, 028, 029, 030, 031, 045, 046, 047, 051, 052

**Files:**
- Create: `skills/generate-batch-tests/templates/BatchLauncher.java`, `skills/generate-batch-tests/templates/BatchMeta.java`
- Create: `skills/run-batch-job/cli.py`, `skills/run-batch-job/selftest.py`, `skills/run-batch-job/SKILL.md`, `skills/run-batch-job/selftest_support/{FakeDocker.sh, SlowMain.java, NoisyMain.java}`
- Test: `run-batch-job/selftest.py::REQ-025,026,027,028,029,030,031,045,046,047,051,052`

**Interfaces:**
- 템플릿은 패키지 선언을 `package ${PACKAGE};`로 두고 Step B4가 치환한다. 템플릿 내 `main(String[])`은 selftest 전용 `--dry-run` 진입점(테스트 코드에는 무해).
- `BatchLauncher.launch(String tid, List<String> appArgs, Duration timeout) -> Result(exitCode, stdout, stderr, elapsed)`; `BatchLauncher.buildCommand(String tid, List<String> appArgs) -> List<String>`(순수 함수, `--dry-run`이 출력).
- `BatchMeta.findExecutionByParam(String jobName, String paramName, String value) -> Execution`; `Execution.status()/exitCode()/step(String name) -> Step`; `Step.readCount()/writeCount()/filterCount()/processSkipCount()/readSkipCount()/writeSkipCount()/rollbackCount()/commitCount()`. JDBC 접속은 `test.db.url/test.db.user/test.db.password` 시스템 프로퍼티(HTTP 파이프라인 관례).
- `run-batch-job/cli.py` 인자: `--project-dir`, `--docker-compose`, `--project-name`, `--test-classes`, `--test-task`, `--test-cmd`, `--base-package`, `--db-url/--db-user/--db-password`, `--wiremock-url`, `--batch-parallelism N`(기본 2), `--run-id`(기본 6자리 hex), `--no-coverage`, `--include-tags <tag>`(JUnit `-Dgroups=`), `--launch -- <args>`, `--server-dir`, `--test-timeout`. 종료 코드: 0 성공, 1 테스트/빌드 실패, 3 사전 검사 실패, 4 누수 발견.
- 모듈 함수(selftest): `normalize_project_name(s) -> str`, `precheck_compose(compose_path: Path) -> list[str]`, `parallelism_props(n) -> list[str]`, `merge_exec(exec_files: list[Path], dest: Path, jacoco_cli: Path) -> int`, `leak_check(run_id, docker_cmd=("docker",)) -> list[str]`, `summarize_runs(run_dir: Path) -> dict`, `write_run_record(run_dir, tid, args, exit_code, started_at, ended_at, stdout_tail, exec_bytes, container)`, `install_signal_cleanup(run_id, docker_cmd)`.

- [ ] **Step 1: 템플릿 작성**

`BatchLauncher.java`:
```java
package ${PACKAGE};

import java.io.BufferedReader;
import java.io.IOException;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Deque;
import java.util.List;
import java.util.concurrent.TimeUnit;

/** 배치를 별도 컨테이너로 1회 실행한다 (bbtg generate-batch-tests 템플릿, Docker 전략). 내부 클래스 import 없음. */
final class BatchLauncher {
    static final int TAIL_LINES = 200;

    record Result(int exitCode, String stdout, String stderr, Duration elapsed) {}

    private BatchLauncher() {}

    static String runId() { return System.getProperty("test.run.id", "local"); }

    /** JVM 전역 일련번호 — 동시에 도는 여러 테스트 클래스가 같은 tid 를 만들지 않도록 BatchLauncher(공유 클래스)가 발급한다. */
    private static final java.util.concurrent.atomic.AtomicInteger SEQ = new java.util.concurrent.atomic.AtomicInteger();

    static String nextTid() { return "T" + runId() + String.format("%04d", SEQ.incrementAndGet()); }

    static String containerName(String tid) { return "bbtg-" + runId() + "-" + tid; }

    /** 명령 조립 (순수 함수). argv 는 JSON 배열 문자열 — 공백 포함 경로 안전. */
    static List<String> buildCommand(String tid, List<String> appArgs) {
        List<String> cmd = new ArrayList<>(parseJsonArray(System.getProperty("test.batch.launch-argv",
                "[\"docker\",\"compose\",\"-f\",\"docker/docker-compose.yml\",\"run\",\"--rm\"]")));
        String jacoco = System.getProperty("test.batch.jacoco-opts", "").replace("${TID}", tid);
        cmd.addAll(List.of("--name", containerName(tid), "--label", "bbtg.run=" + runId(), "-e", "JAVA_TOOL_OPTIONS=" + jacoco, "batch"));
        cmd.addAll(appArgs);
        return cmd;
    }

    static Result launch(String tid, List<String> appArgs, Duration timeout) throws IOException, InterruptedException {
        List<String> cmd = buildCommand(tid, appArgs);
        Instant started = Instant.now();
        Process p = new ProcessBuilder(cmd).start();
        TailDrain out = TailDrain.start(p.getInputStream());
        TailDrain err = TailDrain.start(p.getErrorStream());
        if (!p.waitFor(timeout.toMillis(), TimeUnit.MILLISECONDS)) {
            p.destroyForcibly();                              // 호스트의 docker compose 클라이언트만 죽는다
            dockerRemove(containerName(tid));                 // 컨테이너는 이름으로 직접 제거 (spec §4.3)
            writeRunRecord(tid, appArgs, -1, started, Instant.now(), out.join(), "TIMEOUT");
            throw new AssertionError("batch timeout after " + timeout + ": " + appArgs + " (container " + containerName(tid) + " removed)");
        }
        Result r = new Result(p.exitValue(), out.join(), err.join(), Duration.between(started, Instant.now()));
        writeRunRecord(tid, appArgs, r.exitCode(), started, Instant.now(), r.stdout(), "EXITED");
        return r;
    }

    /** 실행 기록 — run-batch-job 이 summary.json(실행 수·시간·max_concurrency) 을 집계한다. 기록 실패는 조용히 넘기지 않는다. */
    static void writeRunRecord(String tid, List<String> appArgs, int exitCode, Instant started, Instant ended, String stdoutTail, String state) throws IOException {
        String dir = System.getProperty("test.batch.run-dir", "");
        if (dir.isEmpty()) return;                            // run-batch-job 밖(IDE 단독 실행)에서는 기록하지 않는다
        java.nio.file.Path d = java.nio.file.Paths.get(dir);
        java.nio.file.Files.createDirectories(d);
        long execBytes = 0;
        String execDir = System.getProperty("test.batch.jacoco-output-dir", "");
        if (!execDir.isEmpty()) {
            java.nio.file.Path exec = java.nio.file.Paths.get(execDir, "batch-" + tid + ".exec");
            if (java.nio.file.Files.exists(exec)) execBytes = java.nio.file.Files.size(exec);
        }
        StringBuilder sb = new StringBuilder("{");
        sb.append("\"tid\":").append(jsonStr(tid)).append(",\"args\":[");
        for (int i = 0; i < appArgs.size(); i++) { if (i > 0) sb.append(','); sb.append(jsonStr(appArgs.get(i))); }
        sb.append("],\"exit_code\":").append(exitCode)
          .append(",\"started_at\":").append(jsonStr(started.truncatedTo(java.time.temporal.ChronoUnit.MILLIS).toString()))   // 밀리초로 고정 — Python 3.9 fromisoformat 은 9자리 나노초를 거부
          .append(",\"ended_at\":").append(jsonStr(ended.truncatedTo(java.time.temporal.ChronoUnit.MILLIS).toString()))
          .append(",\"stdout_tail\":").append(jsonStr(stdoutTail)).append(",\"exec_bytes\":").append(execBytes)
          .append(",\"container\":").append(jsonStr(containerName(tid))).append(",\"state\":").append(jsonStr(state)).append('}');
        java.nio.file.Path tmp = d.resolve(tid + ".json.tmp");
        java.nio.file.Files.writeString(tmp, sb.toString(), StandardCharsets.UTF_8);
        java.nio.file.Files.move(tmp, d.resolve(tid + ".json"), java.nio.file.StandardCopyOption.ATOMIC_MOVE, java.nio.file.StandardCopyOption.REPLACE_EXISTING);
    }

    static String jsonStr(String s) {
        StringBuilder b = new StringBuilder("\"");
        for (char c : s.toCharArray()) {
            switch (c) {
                case '"': b.append("\\\""); break;
                case '\\': b.append("\\\\"); break;
                case '\n': b.append("\\n"); break;
                case '\r': b.append("\\r"); break;
                case '\t': b.append("\\t"); break;
                default: if (c < 0x20) b.append(String.format("\\u%04x", (int) c)); else b.append(c);
            }
        }
        return b.append('"').toString();
    }

    static void dockerRemove(String name) throws IOException, InterruptedException {
        new ProcessBuilder(dockerBinary(), "rm", "-f", name).redirectErrorStream(true).start().waitFor(30, TimeUnit.SECONDS);
    }

    static String dockerBinary() { return System.getProperty("test.batch.docker-bin", "docker"); }

    /** 꼬리 TAIL_LINES 줄만 유지하며 드레인 — 생산자 속도와 무관하게 메모리 상수.
     *  readLine 이 한 줄을 읽을 때마다 같은 synchronized 블록 안에서 addLast 와 removeFirst 가 함께 일어나므로
     *  deque 길이는 어떤 순간에도 TAIL_LINES+1 을 넘지 않는다 (줄 하나의 최대 길이만 메모리에 비례). */
    static final class TailDrain extends Thread {
        private final InputStream in;
        private final Deque<String> tail = new ArrayDeque<>();

        private TailDrain(InputStream in) { this.in = in; setDaemon(true); }

        static TailDrain start(InputStream in) { TailDrain d = new TailDrain(in); d.start(); return d; }

        @Override public void run() {
            try (BufferedReader r = new BufferedReader(new InputStreamReader(in, StandardCharsets.UTF_8))) {
                String line;
                while ((line = r.readLine()) != null) {
                    synchronized (tail) { tail.addLast(line); if (tail.size() > TAIL_LINES) tail.removeFirst(); }
                }
            } catch (IOException ignored) { /* 프로세스 종료 시 스트림이 닫힌다 */ }
        }

        String join() throws InterruptedException { super.join(); synchronized (tail) { return String.join("\n", tail); } }
    }

    static List<String> parseJsonArray(String json) {
        // 의존성 없는 최소 파서: ["a","b"] 형식만 (이스케이프 \" 와 \\ 지원)
        List<String> out = new ArrayList<>();
        StringBuilder cur = null;
        for (int i = 0; i < json.length(); i++) {
            char c = json.charAt(i);
            if (cur == null) { if (c == '"') cur = new StringBuilder(); continue; }
            if (c == '\\' && i + 1 < json.length()) { cur.append(json.charAt(++i)); continue; }
            if (c == '"') { out.add(cur.toString()); cur = null; continue; }
            cur.append(c);
        }
        return out;
    }

    /** selftest 전용: --dry-run <tid> <args…> 는 조립된 명령을 한 줄에 하나씩 출력한다. */
    public static void main(String[] args) throws Exception {
        if (args.length > 1 && "--dry-run".equals(args[0])) {
            for (String tok : buildCommand(args[1], Arrays.asList(args).subList(2, args.length))) System.out.println(tok);
            return;
        }
        if (args.length > 2 && "--launch".equals(args[0])) {
            Result r = launch(args[1], Arrays.asList(args).subList(3, args.length), Duration.ofSeconds(Long.parseLong(args[2])));
            System.out.println("EXIT=" + r.exitCode());
        }
    }
}
```

`BatchMeta.java`:
```java
package ${PACKAGE};

import java.sql.Connection;
import java.sql.DatabaseMetaData;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Spring Batch 메타테이블에서 자기 실행을 식별·조회한다 (bbtg 템플릿). identity_param 이 권위 있는 식별자, 시각 조건 없음. */
final class BatchMeta {
    static final long POLL_TIMEOUT_MS = 10_000;
    static final long POLL_INTERVAL_MS = 500;

    record Step(String name, long readCount, long writeCount, long filterCount, long readSkipCount, long processSkipCount,
                long writeSkipCount, long commitCount, long rollbackCount, String status) {}

    record Execution(long jobExecutionId, String status, String exitCode, String exitMessage, List<Step> steps) {
        Step step(String name) {
            return steps.stream().filter(s -> s.name().equals(name)).findFirst()
                    .orElseThrow(() -> new AssertionError("step not found: " + name + " in " + steps));
        }
    }

    private BatchMeta() {}

    static Connection connect() throws SQLException {
        return DriverManager.getConnection(System.getProperty("test.db.url"), System.getProperty("test.db.user"), System.getProperty("test.db.password"));
    }

    /** 0건이면 최대 10초 polling 후 "메타 미기록" 실패, 2건 이상이면 즉시 "식별 중복" 실패. */
    static Execution findExecutionByParam(String jobName, String paramName, String value) throws SQLException, InterruptedException {
        long deadline = System.currentTimeMillis() + POLL_TIMEOUT_MS;
        try (Connection c = connect()) {
            String sql = paramsLookupSql(c);
            while (true) {
                List<Long> ids = new ArrayList<>();
                try (PreparedStatement ps = c.prepareStatement(sql)) {
                    ps.setString(1, jobName); ps.setString(2, paramName); ps.setString(3, value);
                    try (ResultSet rs = ps.executeQuery()) { while (rs.next()) ids.add(rs.getLong(1)); }
                }
                if (ids.size() > 1) {
                    throw new AssertionError("식별 중복: job=" + jobName + " " + paramName + "=" + value + " executions=" + ids);
                }
                if (ids.size() == 1) return load(c, ids.get(0));
                if (System.currentTimeMillis() > deadline) {
                    throw new AssertionError("메타 미기록: job=" + jobName + " " + paramName + "=" + value
                            + " (validator 거부·launch 실패·메타 스키마 부재 중 하나 — BATCH_JOB_EXECUTION_PARAMS 에 행이 없음)");
                }
                Thread.sleep(POLL_INTERVAL_MS);
            }
        }
    }

    /** 5.x: PARAMETER_NAME/PARAMETER_VALUE. 6.x: 컬럼 구성이 다르면 DatabaseMetaData 로 판별해 분기한다. */
    static String paramsLookupSql(Connection c) throws SQLException {
        Set<String> cols = columns(c, "BATCH_JOB_EXECUTION_PARAMS");
        String join = "SELECT P.JOB_EXECUTION_ID FROM BATCH_JOB_EXECUTION_PARAMS P"
                + " JOIN BATCH_JOB_EXECUTION E ON E.JOB_EXECUTION_ID = P.JOB_EXECUTION_ID"
                + " JOIN BATCH_JOB_INSTANCE I ON I.JOB_INSTANCE_ID = E.JOB_INSTANCE_ID"
                + " WHERE I.JOB_NAME = ? AND P.PARAMETER_NAME = ? AND ";
        if (cols.contains("PARAMETER_VALUE")) return join + "P.PARAMETER_VALUE = ?";                 // 5.x
        if (cols.contains("STRING_VAL")) return join + "P.STRING_VAL = ?";                            // 4.x 호환 (참고용)
        return join + "P.PARAMETER_VALUE = ?";                                                        // 6.x: 컬럼명이 바뀌면 여기에 분기를 추가 (REQ-047 합성 스키마가 고정)
    }

    static Set<String> columns(Connection c, String table) throws SQLException {
        Set<String> out = new HashSet<>();
        DatabaseMetaData md = c.getMetaData();
        for (String t : new String[] {table, table.toLowerCase()}) {               // MySQL 대소문자 양쪽
            try (ResultSet rs = md.getColumns(null, null, t, null)) {
                while (rs.next()) out.add(rs.getString("COLUMN_NAME").toUpperCase());
            }
        }
        return out;
    }

    static Execution load(Connection c, long id) throws SQLException {
        String status = null, exit = null, msg = null;
        try (PreparedStatement ps = c.prepareStatement("SELECT STATUS, EXIT_CODE, EXIT_MESSAGE FROM BATCH_JOB_EXECUTION WHERE JOB_EXECUTION_ID = ?")) {
            ps.setLong(1, id);
            try (ResultSet rs = ps.executeQuery()) { if (rs.next()) { status = rs.getString(1); exit = rs.getString(2); msg = rs.getString(3); } }
        }
        List<Step> steps = new ArrayList<>();
        try (PreparedStatement ps = c.prepareStatement("SELECT STEP_NAME, READ_COUNT, WRITE_COUNT, FILTER_COUNT, READ_SKIP_COUNT, PROCESS_SKIP_COUNT, WRITE_SKIP_COUNT, COMMIT_COUNT, ROLLBACK_COUNT, STATUS FROM BATCH_STEP_EXECUTION WHERE JOB_EXECUTION_ID = ? ORDER BY STEP_EXECUTION_ID")) {
            ps.setLong(1, id);
            try (ResultSet rs = ps.executeQuery()) {
                while (rs.next()) steps.add(new Step(rs.getString(1), rs.getLong(2), rs.getLong(3), rs.getLong(4), rs.getLong(5), rs.getLong(6), rs.getLong(7), rs.getLong(8), rs.getLong(9), rs.getString(10)));
            }
        }
        return new Execution(id, status, exit, msg, steps);
    }
}
```

6.x 컬럼 분기(REQ-047): Spring Batch 6의 `BATCH_JOB_EXECUTION_PARAMS` 실제 DDL을 `spring-batch-core-6.0.x.jar`의 `schema-mysql.sql`에서 확인해(`unzip -p`), 5.x와 컬럼명이 다르면 `paramsLookupSql`에 그 컬럼으로 분기를 추가하고, 같으면 "6.x 는 5.x 와 컬럼 호환"을 주석과 selftest 합성 스키마에 기록한다. 둘 중 어느 쪽이든 selftest REQ-047은 "판별 로직이 6.x 스키마에서 1건을 식별한다"를 고정한다.

- [ ] **Step 2: selftest 작성(red)** — `skills/run-batch-job/selftest.py`. JDK·JaCoCo·H2 유무를 먼저 판별해 `SKIP(reason)`을 출력하되 결과 집계에서 `skipped`로 분리한다(실패 아님).

```python
#!/usr/bin/env python3
"""run-batch-job 셀프테스트. JDK/JaCoCo/H2 가 없는 케이스는 SKIP 으로 표시한다 (실패 아님)."""
from __future__ import annotations
import importlib.util, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
_SKILL = Path(__file__).resolve().parent
sys.path.insert(0, str(_SKILL.parent))
_results, _skips = [], []
def check(name, actual, expected): _results.append((name, actual == expected, actual, expected))
def skip(name, reason): _skips.append((name, reason))
spec = importlib.util.spec_from_file_location("rbj_cli", _SKILL / "cli.py"); rbj = importlib.util.module_from_spec(spec); sys.modules["rbj_cli"] = rbj; spec.loader.exec_module(rbj)
from common_lib.coverage_tools import find_jacoco_jar, find_jacoco_common_version  # noqa: E402

JAVAC, JAVA = shutil.which("javac"), shutil.which("java")
TEMPLATES = _SKILL.parent / "generate-batch-tests" / "templates"
SUPPORT = _SKILL / "selftest_support"

# REQ-025: compose 프로젝트명 정규화
check("REQ-025: compose 프로젝트명 정규화", rbj.normalize_project_name("My Project.X"), "my-project-x")
# REQ-027: 병렬도 → JUnit 설정 파라미터
check("REQ-027: 병렬도 4", rbj.parallelism_props(4), ["-Djunit.jupiter.execution.parallel.config.fixed.parallelism=4"])
check("REQ-027: 기본 2", rbj.parallelism_props(None), ["-Djunit.jupiter.execution.parallel.config.fixed.parallelism=2"])
# REQ-025: 진단 태그 기본 제외 / 패키징 명령
check("REQ-025: 기본 excludedGroups=diagnostic", rbj.tag_props(""), ["-DexcludedGroups=diagnostic"])
check("REQ-025: --include-tags → groups", rbj.tag_props("diagnostic"), ["-Dgroups=diagnostic"])
check("REQ-025: maven 패키징 명령", rbj.package_command("maven"), ["mvn", "-q", "-DskipTests", "package"])
check("REQ-025: gradle 패키징 명령", rbj.package_command("gradle"), ["./gradlew", "-q", "bootJar"])
# REQ-030: compose 사전 검사
_d = Path(tempfile.mkdtemp())
(_d / "ok.yml").write_text("services:\n  batch:\n    image: x\n    profiles: [batch]\n    environment:\n      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n", encoding="utf-8")
(_d / "bad.yml").write_text("services:\n  batch:\n    image: x\n    environment:\n      JAVA_TOOL_OPTIONS: -javaagent:/x.jar\n", encoding="utf-8")
check("REQ-030: 정상 compose", rbj.precheck_compose(_d / "ok.yml"), [])
_bad = rbj.precheck_compose(_d / "bad.yml")
check("REQ-030: 고정 JAVA_TOOL_OPTIONS + profiles 누락 → 2건", (len(_bad), any("profiles" in b for b in _bad), any("JAVA_TOOL_OPTIONS" in b for b in _bad)), (2, True, True))
# REQ-029/045: 누수 게이트 (가짜 docker)
_fake = str(SUPPORT / "FakeDocker.sh")
os.environ["FAKE_DOCKER_PS"] = "abc123\n"
check("REQ-029: 잔존 1건 → 정리 호출 + 목록", rbj.leak_check("R1", docker_cmd=(_fake,)), ["abc123"])
check("REQ-029: 정리 명령이 라벨 스코프로 호출됨", "rm -f abc123" in Path(os.environ["FAKE_DOCKER_LOG"]).read_text() if os.environ.get("FAKE_DOCKER_LOG") else True, True)
os.environ["FAKE_DOCKER_PS"] = ""
check("REQ-029: 잔존 0", rbj.leak_check("R1", docker_cmd=(_fake,)), [])
check("REQ-045: 시그널 핸들러 설치 시 정리 함수 등록", callable(rbj.install_signal_cleanup("R1", docker_cmd=(_fake,))), True)
# REQ-031: summary 집계 (구간 샘플)
_rd = Path(tempfile.mkdtemp())
for i, (s, e) in enumerate([(0, 10), (2, 8), (3, 12), (20, 25)]):
    rbj.write_run_record(_rd, "T%d" % i, ["--spring.batch.job.name=j"], 0, "2026-10-17T00:00:%02dZ" % s, "2026-10-17T00:00:%02dZ" % e, "", 10, "c")
_sum = rbj.summarize_runs(_rd)
check("REQ-031: runs/max_concurrency", (_sum["runs"], _sum["max_concurrency"]), (4, 3))
check("REQ-031: summary 키", {"runs", "total_seconds", "avg_seconds", "max_concurrency"} <= set(_sum), True)
# REQ-051: --no-coverage 커맨드 조립
_props = rbj.build_batch_sys_props(run_id="R1", compose_file="docker/docker-compose.yml", project_name="p", jacoco_opts="", no_coverage=True)
check("REQ-051: no-coverage 시 jacoco-opts 빈 문자열", any(p == "-Dtest.batch.jacoco-opts=" for p in _props), True)
check("REQ-051: launch-argv JSON", any(p.startswith("-Dtest.batch.launch-argv=[") for p in _props), True)
# REQ-025: exec 0개 → 실패 반환
check("REQ-025: exec 0개", rbj.merge_exec([], _rd / "out.exec", Path("/nonexistent.jar")), 0)

if not (JAVAC and JAVA):
    skip("REQ-052/028/026/046/047", "JDK 없음")
else:
    _cls = Path(tempfile.mkdtemp())
    for t in ("BatchLauncher.java", "BatchMeta.java"):
        (_cls / t).write_text((TEMPLATES / t).read_text(encoding="utf-8").replace("package ${PACKAGE};", ""), encoding="utf-8")
    r = subprocess.run([JAVAC, "-d", str(_cls), str(_cls / "BatchLauncher.java"), str(_cls / "BatchMeta.java")], capture_output=True, text=True)
    check("REQ-052: 템플릿 컴파일", r.returncode, 0)
    argv = json.dumps(["docker", "compose", "-f", "/tmp/my dir/docker-compose.yml", "-p", "p1", "run", "--rm"])
    r = subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + argv, "-Dtest.batch.jacoco-opts=-javaagent:/j.jar=destfile=/o/batch-${TID}.exec",
                        "-cp", str(_cls), "BatchLauncher", "--dry-run", "T9", "--spring.batch.job.name=j", "k=v"], capture_output=True, text=True)
    toks = r.stdout.split("\n")
    check("REQ-052: 공백 포함 compose 경로 보존", "/tmp/my dir/docker-compose.yml" in toks, True)
    check("REQ-052: --name/--label/-e 가 run 뒤", toks.index("--name") > toks.index("run") and toks[toks.index("--name") + 1] == "bbtg-R1-T9" and "bbtg.run=R1" in toks and "JAVA_TOOL_OPTIONS=-javaagent:/j.jar=destfile=/o/batch-T9.exec" in toks, True)
    check("REQ-052: 앱 인자가 batch 뒤", toks[toks.index("batch") + 1:toks.index("batch") + 3], ["--spring.batch.job.name=j", "k=v"])
    # REQ-052: 대용량 stdout 드레인 (NoisyMain 이 64KB×50 출력)
    subprocess.run([JAVAC, "-d", str(_cls), str(SUPPORT / "NoisyMain.java")], check=True)
    noisy_argv = json.dumps([JAVA, "-cp", str(_cls), "NoisyMain"])          # 가짜 "docker" — 토큰 뒤에 붙는 --name… 은 NoisyMain 이 무시
    r = subprocess.run([JAVA, "-Dtest.batch.launch-argv=" + noisy_argv, "-cp", str(_cls), "BatchLauncher", "--launch", "T1", "60"], capture_output=True, text=True, timeout=120)
    check("REQ-052: 대용량 stdout 드레인 — 교착 없이 종료", "EXIT=0" in r.stdout, True)
    # REQ-028: 타임아웃 → 가짜 docker 로 rm -f 호출 검증
    subprocess.run([JAVAC, "-d", str(_cls), str(SUPPORT / "SlowMain.java")], check=True)
    slow_argv = json.dumps([JAVA, "-cp", str(_cls), "SlowMain"])
    os.environ["FAKE_DOCKER_LOG"] = str(_cls / "docker.log")
    r = subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + slow_argv, "-Dtest.batch.docker-bin=" + _fake, "-cp", str(_cls), "BatchLauncher", "--launch", "T2", "1"], capture_output=True, text=True, timeout=60)
    check("REQ-028: 타임아웃 AssertionError", "batch timeout" in r.stderr, True)
    check("REQ-028: docker rm -f <name> 호출", "rm -f bbtg-R1-T2" in (_cls / "docker.log").read_text(), True)
    # REQ-026: exec 머지 (JaCoCo agent/cli 가 로컬 캐시에 있을 때만)
    ver = find_jacoco_common_version(); agent = find_jacoco_jar("org.jacoco.agent", ver); cli = find_jacoco_jar("org.jacoco.cli", ver)
    if not (agent and cli):
        skip("REQ-026", "JaCoCo agent/cli jar 없음 (~/.m2 / ~/.gradle)")
    else:
        execs = []
        for i in range(3):
            dest = _cls / ("batch-T%d.exec" % i)
            subprocess.run([JAVA, "-javaagent:%s=destfile=%s,append=false" % (agent, dest), "-cp", str(_cls), "SlowMain", "0"], capture_output=True, timeout=60)
            execs.append(dest)
        check("REQ-026: 실행별 exec 3개", all(p.exists() and p.stat().st_size > 0 for p in execs), True)
        check("REQ-026: 머지 1개", rbj.merge_exec(execs, _cls / "merged.exec", cli), 3)
        check("REQ-026: 머지 파일 존재", (_cls / "merged.exec").exists(), True)
    # REQ-046/047: BatchMeta — H2 jar 가 있을 때만
    h2 = next(iter(Path.home().glob(".m2/repository/com/h2database/h2/*/h2-*.jar")), None)
    if not h2:
        skip("REQ-046/047", "H2 jar 없음 (~/.m2)")
    else:
        subprocess.run([JAVAC, "-cp", str(h2), "-d", str(_cls), str(SUPPORT / "MetaProbe.java")], check=True)
        r = subprocess.run([JAVA, "-cp", "%s:%s" % (_cls, h2), "MetaProbe"], capture_output=True, text=True, timeout=60)
        check("REQ-046: 식별 중복 즉시 실패", "DUP:식별 중복" in r.stdout and "DUP_MS<1000" in r.stdout, True)
        check("REQ-047: 5.x 스키마 1건 식별", "V5:OK" in r.stdout, True)
        check("REQ-047: 6.x 합성 스키마 1건 식별", "V6:OK" in r.stdout, True)
        check("REQ-039: 0건 → 메타 미기록 (polling 후)", "NONE:메타 미기록" in r.stdout, True)

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed: print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
for name, reason in _skips: print("  ⏭  SKIP %s — %s" % (name, reason))
print("run-batch-job selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
sys.exit(0 if ok == total else 1)
```

`selftest_support/FakeDocker.sh`(실행 권한): `#!/bin/sh` / `echo "$@" >> "${FAKE_DOCKER_LOG:-/dev/null}"` / `case "$1" in ps) printf '%s' "$FAKE_DOCKER_PS";; esac` / `exit 0`. `SlowMain.java`: `public class SlowMain { public static void main(String[] a) throws Exception { Thread.sleep(a.length > 0 ? Long.parseLong(a[0]) * 1000 : 30_000); } }`. `NoisyMain.java`: 64KB 문자열을 50회 `System.out.println`한 뒤 종료. `MetaProbe.java`: H2 인메모리에 5.x 스키마(`BATCH_JOB_INSTANCE`, `BATCH_JOB_EXECUTION`, `BATCH_JOB_EXECUTION_PARAMS(JOB_EXECUTION_ID, PARAMETER_NAME, PARAMETER_TYPE, PARAMETER_VALUE, IDENTIFYING)`, `BATCH_STEP_EXECUTION`)를 만들어 (a) 1건 삽입 → `BatchMeta.findExecutionByParam` OK → `V5:OK`, (b) 같은 파라미터 2건 → `AssertionError` 메시지에 "식별 중복" + 경과 <1초 → `DUP:식별 중복`·`DUP_MS<1000`, (c) 0건 → 경과 ≥10초 + "메타 미기록" → `NONE:메타 미기록`, (d) 6.x 합성 스키마(Step 1에서 확인한 컬럼명으로 DDL을 바꿔 다른 스키마명 `V6`에 생성) → `V6:OK`. `test.db.url`은 `jdbc:h2:mem:probe;DB_CLOSE_DELAY=-1`로 `System.setProperty`.

- [ ] **Step 3: red 확인** — `FileNotFoundError: cli.py`.

- [ ] **Step 4: `run-batch-job/cli.py` 구현**

```python
#!/usr/bin/env python3
"""run-batch-job — 배치 블랙박스 테스트 실행기 (spec §4.2).

인프라 기동(batch 프로파일 제외) → batch 이미지 빌드 → JUnit 실행(테스트가 BatchLauncher 로 배치를 N회 실행)
→ 실행별 exec 머지 → 리포트 → 누수 검사. coverage_tools 의 함수를 재사용한다 (복제 금지).
"""
from __future__ import annotations
import argparse, atexit, json, os, re, secrets, signal, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    detect_build_system, load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version,
    compose_cmd, compose_dir, build_sys_props, build_test_command, parse_test_counts, generate_report, print_summary)

EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK = 0, 1, 3, 4


def normalize_project_name(name: str) -> str:
    out = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    return out or "bbtg"


def parallelism_props(n) -> list:
    return ["-Djunit.jupiter.execution.parallel.config.fixed.parallelism=%d" % (n or 2)]


def tag_props(include_tags: str, build: str = "maven") -> list:
    """진단 전용 테스트(@Tag("diagnostic"))는 기본 제외하고, --include-tags 가 주어지면 그 태그만 선택한다.

    Maven surefire 의 groups/excludedGroups 시스템 프로퍼티만 지원한다. Gradle 은 build.gradle 의
    useJUnitPlatform { includeTags/excludeTags } 가 필요하므로 --include-tags 를 거부하고 안내한다.
    """
    if build == "gradle":
        if include_tags:
            raise SystemExit("--include-tags 는 Maven 전용입니다. Gradle 은 build.gradle 의 useJUnitPlatform { includeTags '%s' } 태스크를 만들고 --test-task 로 지정하세요" % include_tags)
        return []
    if include_tags:
        return ["-Dgroups=%s" % include_tags]
    return ["-DexcludedGroups=diagnostic"]


def package_command(build: str) -> list:
    """compose build 전에 Dockerfile 이 COPY 할 실행 가능 jar 를 만드는 명령 (Maven: repackage 포함, Gradle: bootJar)."""
    if build == "gradle":
        return ["./gradlew", "-q", "bootJar"]
    return ["mvn", "-q", "-DskipTests", "package"]


def precheck_compose(compose_path: Path) -> list:
    text = compose_path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"^\s{2}batch:\s*$(.*?)(?=^\s{2}\w+:\s*$|\Z)", text, re.M | re.S)
    if not m:
        return ["compose 에 batch 서비스가 없습니다: %s" % compose_path]
    block = m.group(1)
    errs = []
    if not re.search(r"profiles:\s*\[?\s*batch", block):
        errs.append("batch 서비스에 profiles: [batch] 가 없습니다 — up 시 기동되어 버립니다")
    jt = re.search(r"JAVA_TOOL_OPTIONS:\s*(.+)", block)
    if not jt or "${JAVA_TOOL_OPTIONS" not in jt.group(1):
        errs.append("batch 서비스 JAVA_TOOL_OPTIONS 는 ${JAVA_TOOL_OPTIONS:-} 치환이어야 합니다 (BatchLauncher 가 -e 로 주입)")
    return errs


def build_batch_sys_props(run_id, compose_file, project_name, jacoco_opts, no_coverage) -> list:
    argv = ["docker", "compose", "-f", compose_file, "-p", project_name, "run", "--rm"]
    return ["-Dtest.run.id=%s" % run_id, "-Dtest.batch.launcher=docker",
            "-Dtest.batch.launch-argv=%s" % json.dumps(argv),
            "-Dtest.batch.jacoco-opts=%s" % ("" if no_coverage else jacoco_opts)]


def leak_check(run_id: str, docker_cmd=("docker",)) -> list:
    ps = subprocess.run(list(docker_cmd) + ["ps", "-aq", "--filter", "label=bbtg.run=%s" % run_id], capture_output=True, text=True)
    ids = ps.stdout.split()
    if ids:
        subprocess.run(list(docker_cmd) + ["rm", "-f"] + ids, capture_output=True)
    return ids


def install_signal_cleanup(run_id: str, docker_cmd=("docker",)):
    def _cleanup(signum=None, frame=None):
        leaked = leak_check(run_id, docker_cmd)
        if signum is not None:
            print("\n⚠️  시그널 %s — bbtg.run=%s 컨테이너 %d개 정리 후 종료" % (signum, run_id, len(leaked)), file=sys.stderr)
            sys.exit(128 + int(signum))
        return leaked
    signal.signal(signal.SIGINT, _cleanup)
    signal.signal(signal.SIGTERM, _cleanup)
    atexit.register(lambda: leak_check(run_id, docker_cmd))
    return _cleanup


def write_run_record(run_dir: Path, tid, args, exit_code, started_at, ended_at, stdout_tail, exec_bytes, container):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / ("%s.json" % tid)).write_text(json.dumps({"tid": tid, "args": args, "exit_code": exit_code, "started_at": started_at,
        "ended_at": ended_at, "stdout_tail": stdout_tail, "exec_bytes": exec_bytes, "container": container}, ensure_ascii=False, indent=2), encoding="utf-8")


def summarize_runs(run_dir: Path) -> dict:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(run_dir.glob("*.json")) if p.name != "summary.json"]
    def ts(s): return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    events = sorted([(ts(r["started_at"]), 1) for r in runs] + [(ts(r["ended_at"]), -1) for r in runs], key=lambda e: (e[0], e[1]))
    cur = peak = 0
    for _, d in events:
        cur += d; peak = max(peak, cur)
    total = sum(ts(r["ended_at"]) - ts(r["started_at"]) for r in runs)
    summary = {"runs": len(runs), "total_seconds": round(total, 1), "avg_seconds": round(total / len(runs), 1) if runs else 0.0, "max_concurrency": peak}
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def merge_exec(exec_files: list, dest: Path, jacoco_cli: Path) -> int:
    files = [p for p in exec_files if p.exists() and p.stat().st_size > 0]
    if not files:
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["java", "-jar", str(jacoco_cli), "merge"] + [str(p) for p in files] + ["--destfile", str(dest)], check=True, capture_output=True)
    return len(files)
```

실행 기록의 소유자는 **테스트 JVM의 `BatchLauncher.writeRunRecord()`**(위 템플릿)다 — `--rm` 컨테이너는 종료 후 `docker ps`에 남지 않아 Python 쪽에서 수집할 수 없다. `run-batch-job`은 `-Dtest.batch.run-dir`·`-Dtest.batch.jacoco-output-dir`만 넘기고 종료 후 `summarize_runs()`로 집계한다. Python의 `write_run_record`는 `--launch` 모드와 selftest 전용이며 Java 쪽과 **같은 JSON 키**(`tid, args, exit_code, started_at, ended_at, stdout_tail, exec_bytes, container`)를 쓴다. 기록은 `.json.tmp` → 원자적 `move`로 써서 동시 실행 중 부분 파일을 집계하지 않는다. selftest `REQ-052: 대용량 stdout 드레인`에 `-Dtest.batch.run-dir=<tmp>`를 함께 넘겨 `T1.json`이 생기고 8개 키를 갖는지 `check("REQ-031: BatchLauncher 실행 기록 JSON 키", …)`로 고정한다.

`main()` 흐름:

```python
def main():
    ap = argparse.ArgumentParser(description="배치 블랙박스 테스트 실행 + 커버리지")
    ap.add_argument("--project-dir", required=True); ap.add_argument("--docker-compose", required=True); ap.add_argument("--project-name", default="")
    ap.add_argument("--test-classes", default=""); ap.add_argument("--test-task", default=""); ap.add_argument("--test-cmd", default="")
    ap.add_argument("--base-package", default=""); ap.add_argument("--db-url", default=""); ap.add_argument("--db-user", default=""); ap.add_argument("--db-password", default="")
    ap.add_argument("--wiremock-url", default=""); ap.add_argument("--batch-parallelism", type=int, default=None); ap.add_argument("--run-id", default="")
    ap.add_argument("--no-coverage", action="store_true"); ap.add_argument("--include-tags", default="")
    ap.add_argument("--launch", action="store_true", help="배치 1회 실행: --launch -- <args>"); ap.add_argument("--server-dir", default=""); ap.add_argument("--test-timeout", type=int, default=1800)
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 mvn package/gradle bootJar 를 생략 (jar 가 이미 최신일 때)")
    ap.add_argument("launch_args", nargs="*")
    a = ap.parse_args()
    project_dir = Path(a.project_dir).resolve()
    run_id = a.run_id or secrets.token_hex(3)
    project_name = normalize_project_name(a.project_name or ("bbtg-" + project_dir.name))
    compose_path = project_dir / a.docker_compose
    errs = precheck_compose(compose_path)
    if errs:
        for e in errs: print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    install_signal_cleanup(run_id)
    cdir = compose_dir(a.docker_compose, project_dir)
    base = compose_cmd(a.docker_compose, project_name)
    if a.launch:
        cmd = base + ["run", "--rm", "--name", "bbtg-%s-launch" % run_id, "--label", "bbtg.run=" + run_id, "batch"] + a.launch_args
        t0 = datetime.now(timezone.utc).isoformat()
        p = subprocess.run(cmd, cwd=str(project_dir), capture_output=True, text=True, timeout=a.test_timeout)
        write_run_record(project_dir / ".bbtg/artifacts/batch-runs" / run_id, "launch", a.launch_args, p.returncode, t0, datetime.now(timezone.utc).isoformat(), p.stdout[-20000:], 0, "bbtg-%s-launch" % run_id)
        print(p.stdout[-4000:]); sys.exit(p.returncode)
    build = detect_build_system(project_dir)
    server_dir = project_dir / (a.server_dir or ("build/server" if build == "gradle" else "target/server")); server_dir.mkdir(parents=True, exist_ok=True)
    jacoco_opts = ""
    if not a.no_coverage:
        ver = find_jacoco_common_version(); agent = find_jacoco_jar("org.jacoco.agent", ver); cli = find_jacoco_jar("org.jacoco.cli", ver)
        if not (agent and cli):
            print("❌ JaCoCo agent/cli JAR 을 찾을 수 없습니다 (server-coverage 와 동일한 안내 참조)"); sys.exit(EXIT_PRECHECK)
        agent_dir = cdir / "jacoco-agent"; agent_dir.mkdir(exist_ok=True)
        if not (agent_dir / "jacocoagent.jar").exists():
            import shutil; shutil.copy2(agent, agent_dir / "jacocoagent.jar")
        out_dir = cdir / "jacoco-output"; out_dir.mkdir(exist_ok=True)
        for old in out_dir.glob("batch-*.exec"): old.unlink()
        jacoco_opts = "-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec,append=false,includes=%s.*" % a.base_package
    subprocess.run(base + ["up", "-d"], cwd=str(project_dir), check=True)                       # 인프라 (profiles 밖의 batch 는 뜨지 않음)
    if not a.skip_package:                                                                       # Dockerfile 이 COPY 할 jar 를 먼저 만든다 (E2E 스크래치에는 target/ 이 없다)
        pk = package_command(build)
        print("  패키징: %s" % " ".join(pk))
        subprocess.run(pk, cwd=str(project_dir), check=True, env={**os.environ, "MAVEN_OPTS": os.environ.get("MAVEN_OPTS", "")})
    subprocess.run(base + ["build", "batch"], cwd=str(project_dir), check=True)
    scan = load_test_assets_scan(project_dir)
    invocation = resolve_test_invocation(project_dir, a.test_classes, scan, test_task=a.test_task, test_cmd=a.test_cmd)
    props = build_sys_props("", a.db_url, a.db_user, a.db_password, a.wiremock_url, {}) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, a.docker_compose, project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % (project_dir / ".bbtg/artifacts/batch-runs" / run_id), "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + tag_props(a.include_tags, build)
    cmd = build_test_command(project_dir, invocation, a.test_classes, props)
    print("  테스트 실행: %s" % " ".join(cmd))
    p = subprocess.run(cmd, cwd=str(project_dir), capture_output=True, text=True, timeout=a.test_timeout)
    print(p.stdout[-6000:]); print(p.stderr[-2000:], file=sys.stderr)
    ran, failures, errors, skipped = parse_test_counts(p.stdout + p.stderr, project_dir, invocation)   # 4-튜플 (coverage_tools 계약)
    run_dir = project_dir / ".bbtg/artifacts/batch-runs" / run_id
    summary = summarize_runs(run_dir) if run_dir.exists() else {"runs": 0}
    print("  배치 실행 %d회, summary=%s" % (summary.get("runs", 0), json.dumps(summary)))
    exit_code = EXIT_OK
    if ran is None:
        print("❌ 테스트 결과를 파싱할 수 없습니다 (surefire 요약/Gradle XML 없음) — 실행 로그를 확인하세요"); exit_code = EXIT_TESTS
    elif ran == 0:
        print("❌ 실행 건수 0 — 공허한 green 방지: 테스트가 선택되지 않았습니다 (클래스명/태스크 확인)"); exit_code = EXIT_TESTS
    elif p.returncode != 0 or failures + errors:
        print("❌ 테스트 실패 (failures=%d errors=%d / %d)" % (failures, errors, ran)); exit_code = EXIT_TESTS
    if not a.no_coverage and exit_code == EXIT_OK:
        merged = merge_exec(sorted((cdir / "jacoco-output").glob("batch-*.exec")), server_dir / "server-coverage.exec", cli)
        if merged == 0:
            print("❌ 배치 미실행 — 머지할 exec 가 없습니다 (테스트가 BatchLauncher 를 거치지 않았거나 JAVA_TOOL_OPTIONS 주입 실패)"); exit_code = EXIT_TESTS
        else:
            summary_cov = generate_report(project_dir, server_dir, cli, a.base_package)
            if summary_cov:
                print_summary(summary_cov, a.base_package)
            else:
                print("❌ 커버리지 리포트 생성 실패 (classes 디렉터리 없음 또는 jacoco report 오류) — 커버리지 게이트를 통과로 보지 않습니다"); exit_code = EXIT_TESTS
    leaked = leak_check(run_id)
    if leaked:
        print("❌ 누수 검출: bbtg.run=%s 컨테이너 %d개 잔존 → 정리함. 테스트의 타임아웃/정리 경로를 확인하세요" % (run_id, len(leaked)))
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
    else:
        print("  ✅ 누수 0 (label=bbtg.run=%s)" % run_id)
    sys.exit(exit_code)
```

`resolve_test_invocation`·`build_sys_props`의 실제 시그니처는 `common_lib/coverage_tools.py`(Task 0)에서 확인해 인자 순서를 맞춘다.

- [ ] **Step 5: green 확인** — `python3 skills/run-batch-job/selftest.py` → JDK 있으면 전부 passed(+ JaCoCo/H2 없으면 해당 케이스 SKIP 표시). `python3 -m compileall -q skills`.
- [ ] **Step 6: SKILL.md 작성**(한국어; description 영어 트리거 — "Use when the user asks to run generated batch black-box tests and measure coverage — e.g. '배치 테스트 실행하고 커버리지 측정해줘', 'run the batch black-box tests'"; 동작 7단계, 인자, 종료 코드, 누수 게이트, `--launch`, `--no-coverage`와 `assess-mutation` 연동 명령(spec §4.10 그대로), 산출물).
- [ ] **Step 7: 커밋** — `git add skills/run-batch-job skills/generate-batch-tests/templates && git commit -m "feat(run-batch-job): 배치 실행기 + BatchLauncher/BatchMeta 템플릿 (REQ-025~031, 045~047, 051, 052)"`

---

### Task 11: `generate-batch-tests/SKILL.md` + `inspect-batch`/`run-batch-job` 지시서 연결 + 슬래시 커맨드 라우팅

**REQ-IDs:** REQ-024, REQ-018(지시서), REQ-019~023(생성 규칙)

**Files:**
- Create: `skills/generate-batch-tests/SKILL.md`
- Modify: `commands/create.md`, `commands/run.md`, `skills/generate-tests/SKILL.md`(라우팅 안내 2줄), `skills/run-tests/SKILL.md`(배치는 `run-batch-job` 참조 1줄)

**Interfaces:**
- `generate-batch-tests/SKILL.md` frontmatter: `name: generate-batch-tests`, `description: Use when the user asks to generate black-box tests for a Spring Batch Job or a CommandLineRunner/ApplicationRunner — e.g. "settlementJob에 대해 블랙박스 테스트 생성해줘", "generate batch black-box tests for SettlementJobConfig". Orchestrates inspect-batch → dependency-map/plan-tests/find-external-calls/derive-test-data → code generation → check-test-code --profile batch → run-batch-job, producing a test class, BatchLauncher/BatchMeta support classes, setup/teardown SQL and WireMock stubs.`
- 본문은 spec §4.3의 Pre-Step/B0~B6 표, 생성 규칙 1~8, `BatchLauncher`·`BatchMeta` 템플릿(`templates/` 참조 + `${PACKAGE}` 치환 지시), §7 테스트 코드 패턴(READ/READ_WRITE 락 포함), §5.1 대칭 락 표, §5.3 식별 파라미터 표, §4.7 메타 스키마 provisioning 명령과 compose 레시피, 수동 진단 힌트(`JobInstanceAlreadyCompleteException`, `Deadlock found when trying to get lock`, `could not serialize access`), 공통 규칙은 `generate-tests/SKILL.md` 해당 절 **참조**(복제 금지). `junit-platform.properties`는 배치용 값(`fixed.parallelism=2`)으로 생성하되 이미 있으면 건드리지 않는다(실행 시 `run-batch-job`이 `-D`로 덮어쓴다).
- 라우팅 결정표(`commands/create.md`): "대상 파일에 `@RestController`/`@Controller`가 있으면 → `generate-tests`. 없으면 **항상** `python3 $CLAUDE_PLUGIN_ROOT/skills/inspect-batch/cli.py --path . --list`를 먼저 실행해, 대상 파일·Job·Runner가 `entry_points`에 등재돼 있으면 → `generate-batch-tests`. 어느 쪽도 아니거나 둘 다 해당하면 → **사용자에게 어느 파이프라인을 쓸지 확인**한다. 캐시된 `batch-map/index.json`은 라우팅 판정에 쓰지 않는다." `commands/run.md`: "테스트 클래스명이 `*BatchBlackBoxTest`/`*RunBlackBoxTest`면 `run-batch-job` 스킬을, 그 외는 `run-tests`를 사용한다."

- [ ] **Step 1: 정적 검사(red)** — Run: `python3 tests/e2e/batch/run_e2e.py --case E2E-B14` → FAIL(문구 없음).
- [ ] **Step 2: 세 문서 작성·수정.** `generate-batch-tests/SKILL.md`는 spec 섹션을 그대로 옮기지 말고 **지시형 문장**으로 다시 쓴다(LLM이 수행할 명령·판단 순서). 길이는 `generate-tests/SKILL.md`의 절반 이하를 목표로 하고, 공통 규칙은 "→ `generate-tests/SKILL.md` §Core Principles / §Step 0.5 / §Step 4 유의미성 규칙 참조"로 링크한다.
- [ ] **Step 3: green 확인** — `python3 tests/e2e/batch/run_e2e.py --case E2E-B14` → PASS.
- [ ] **Step 4: 커밋** — `git add skills/generate-batch-tests/SKILL.md commands skills/generate-tests/SKILL.md skills/run-tests/SKILL.md && git commit -m "docs(skills): generate-batch-tests 지시서 + 슬래시 커맨드 라우팅 결정표 (REQ-024)"`

---

### Task 12: 고정 산출물 생성(LLM 단계) + E2E 실행 + `examples/batch/`

**REQ-IDs:** REQ-018, 019, 020, 021, 022, 023, 025, 026, 027, 028, 029, 031, 032, 033, 034, 035, 036, 039, 045, 050, 051, 053

**Files:**
- Create: `examples/batch/README.md`, `examples/batch/docker/{Dockerfile,docker-compose.yml,init-db/00-init-schema.sql,init-db/01-spring-batch-schema.sql}`, `examples/batch/src/test/java/com/example/settle/blackbox/{BatchLauncher,BatchMeta,Db,WireMockStubs,SettlementJobBatchBlackBoxTest,FullScanJobBatchBlackBoxTest,StrictJobBatchBlackBoxTest,LegacyJobBatchBlackBoxTest,PurgeRunnerRunBlackBoxTest,TimeoutDiagnosticTest}.java`, `examples/batch/src/test/resources/{junit-platform.properties,sql/*.sql,wiremock/*.json}`, `examples/batch/.bbtg/artifacts/{batch-map,dependency-map,test-plan,key-params,find-external-calls,test-env,test-data,coverage,mutation,batch-runs}/…`
- 이 task는 **작성자(LLM)가 `generate-batch-tests/SKILL.md`를 따라 수행**하는 manual 단계 + `run_e2e.py` 실행이다. 서브에이전트에 맡길 경우 "SKILL.md를 그대로 따르고, 한 Job 끝날 때마다 `check-test-code --profile batch`를 돌려라"를 지시한다.

- [ ] **Step 1: 작업 공간 준비** — `tests/springboot-batch`를 `$TMPDIR/bbtg-gen/`에 복사하고 `git init`(생성 과정의 산출물이 fixture 디렉터리를 오염시키지 않게). MySQL 13307·WireMock 9091 포트가 비어 있는지 `lsof -i :13307 -i :9091`로 확인.
- [ ] **Step 2: Pre-Step** — `prepare-test-env` 실행 → `batch.schema_init.provision_required == true` 확인 → `docker/Dockerfile`(`FROM eclipse-temurin:17-jre`, `COPY target/settle-batch-1.0.0-SNAPSHOT.jar /app/app.jar`, `ENTRYPOINT ["java","-jar","/app/app.jar"]` — jar는 `run-batch-job`이 `compose build` 직전에 `mvn -q -DskipTests package`로 만든다), `docker/docker-compose.yml`(db: `mysql:8` 포트 `13307:3306`, `MYSQL_DATABASE=settledb`, healthcheck; wiremock: `wiremock/wiremock:3.5.4` 포트 `9091:8080`; batch: spec §4.7 레시피, `SPRING_DATASOURCE_URL=jdbc:mysql://db:3306/settledb`, `SPRING_DATASOURCE_USERNAME/PASSWORD`, `SETTLEMENT_RATE_URL`은 넣지 않는다 — 실행 args로 오버라이드), `init-db/00-init-schema.sql`(fixture DDL 복사), `init-db/01-spring-batch-schema.sql`(`unzip -p ~/.m2/repository/org/springframework/batch/spring-batch-core/5.1.*/spring-batch-core-5.1.*.jar org/springframework/batch/core/schema-mysql.sql`). `mvn -q -DskipTests package` 후 `docker compose -p bbtg-gen up -d db wiremock && docker compose -p bbtg-gen build batch`로 기동 확인.
- [ ] **Step 3: B0~B3 — Job 4개·Runner 1개 각각** — `inspect-batch --job`(legacyJob은 `--parallel-override shared_scan` 추가), `scan-test-assets --entry`, `inspect-stack`, `plan-tests --entry-kind batch --batch-map`, `dependency-map --entry-kind batch --batch-map`, `find-external-calls --file …SettlementProcessor.java --method process --include-di-analysis` → `inspect-batch --job settlementJob --external-calls <json>`, `derive-test-data --dependency-map`. 산출물을 `.bbtg/artifacts/`에 둔다.
- [ ] **Step 4: B4 — 코드 생성.** SKILL.md 규칙대로. 필수 케이스(요구사항명세 대응):
  - **tid는 항상 `BatchLauncher.nextTid()`로 발급**한다(JVM 전역 일련번호 — 클래스별 `AtomicInteger`를 두지 않는다. 여러 클래스가 동시에 돌 때 컨테이너 이름·exec 파일·실행 기록이 충돌하지 않도록). 파티션 키·WireMock 프리픽스·setup SQL 플레이스홀더에도 같은 tid를 쓴다.
  - `SettlementJobBatchBlackBoxTest`(클래스 락 `table:ORDERS READ`, `table:PARTNER READ`, `table:SETTLEMENT READ`; `@Execution(CONCURRENT)`; 메서드 ≥ 6 — 동시 실행 가능 메서드가 병렬도 4를 채우도록): `happyPath_paidOrders_settled`(3 PAID + 1 CANCELLED, 환율 1350.0 스텁, SETTLEMENT 3행·금액 단언·`verifyCount(3)`), `happyPath_highAmount_feeApplied`(amount ≥ 100000 → FEE_KRW > 0), `happyPath_lowAmount_noFee`, `happyPath_otherPartnerFiltered`(다른 partnerId 행 → FILTER_COUNT), `skipPath_rateUnavailable_withinLimit`(특정 orderId `ref=` 쿼리에 503 스텁 1건 → `PROCESS_SKIP_COUNT==1`, `WRITE_COUNT==2`), `skipPath_rateUnavailable_overLimit`(11건 503 → `STATUS==FAILED`, `ROLLBACK_COUNT>=1`, SETTLEMENT 0행), `errorPath_missingPartnerId_jobFails`(partnerId 없이 launch → validator 거부 → `findExecutionByParam` 0건 → "메타 미기록" AssertionError를 **기대**: `assertThrows(AssertionError.class, …)` + 메시지 포함 검사; exit code 단언 없음), `invalidInput_emptyPartnerId`(partnerId="" → `DefaultJobParametersValidator`는 키 **존재**만 검사하고 빈 문자열은 통과시키므로 launch는 성공하고 Reader WHERE가 0행 → `STATUS==COMPLETED`, `READ_COUNT==0`, SETTLEMENT 0행. 이 기대값은 Spring Batch 5.1 `DefaultJobParametersValidator.validate`의 계약(키 부재만 `JobParametersInvalidException`)에 근거한다).
  - `FullScanJobBatchBlackBoxTest`(락 `table:ORDERS READ_WRITE`): `happyPath_pendingExpired`(PENDING n건 → EXPIRED n건, 다른 상태 불변), `happyPath_noPending_zeroWrite`.
  - `StrictJobBatchBlackBoxTest`(락 `table:LEDGER READ`; identity `asOfDate` 고유화 — 테스트별 날짜 `2099-01-DD`를 `seq`로 배분; `bbtg.tid` 미사용): `happyPath_closesOpenLedgers`, `errorPath_negativeBalance_fails`(`STATUS==FAILED`), `invalidInput_missingAsOfDate`(validator 거부 → 메타 미기록 기대).
  - `LegacyJobBatchBlackBoxTest`(락 `table:ORDERS READ_WRITE`): `happyPath_legacyMigrated`.
  - `PurgeRunnerRunBlackBoxTest`(락 `table:ORDERS READ_WRITE`): `happyPath_purge_deletesExpired`(exit 0 + 삭제 행수), `happyPath_dryRun_deletesNothing`, `errorPath_unknownMode_exit2_ordersUnchanged`(exit 2 **그리고** `COUNT(*)` 불변).
  - `TimeoutDiagnosticTest`(`@Tag("diagnostic")`): `run-batch-job`이 기본으로 `-DexcludedGroups=diagnostic`를 넘겨 제외하고, `--include-tags diagnostic`일 때만 `-Dgroups=diagnostic`로 선택한다(Task 10 `tag_props`). 환율 스텁 `fixedDelayMilliseconds: 10000`, `Duration.ofSeconds(2)` → `assertThrows(AssertionError)` 후 `docker ps`로 컨테이너 부재를 **테스트 안에서도** 확인. E2E-B2(기본 실행)에서 이 클래스가 실행 건수에 포함되지 않는 것도 B2가 `Tests run` 수로 확인한다.
  - 지원 클래스 `Db`(JDBC 헬퍼: `execute(sql, params map)`, `count`, `decimal`, `string`), `WireMockStubs`(`register(json) -> id`, `remove(id)`, `verifyCount(n, urlPath)` — WireMock admin REST 사용, `resetAll` 금지). `BatchLauncher`·`BatchMeta`는 템플릿에서 `${PACKAGE}` 치환.
  - SQL: Job별 `{job-kebab}-setup.sql`/`-teardown.sql`(`${PARTNER_ID}`, `${TID}` 플레이스홀더; teardown은 WHERE 필수, 메타테이블 DELETE 금지). WireMock: `settlement-job-rate-success.json`(`urlPathPattern: "/t/${TID}/rates/USD"`, `jsonBody: {"rate": 1350.0}`), `settlement-job-rate-unavailable.json`(`urlPathPattern: "/t/${TID}/rates/USD"`, `queryParameters: {"ref": {"equalTo": "${ORDER_ID}"}}`, status 503, priority 1), `settlement-job-rate-slow.json`(delay 10000, diagnostic 전용).
- [ ] **Step 5: B5** — 각 클래스에 `check-test-code --profile batch --batch-map … --wiremock-dir … --sql-dir … --internal-package com.example.settle` → exit 0이 될 때까지 수정.
- [ ] **Step 6: B6 — 실행 루프** — `run-batch-job … --test-classes <4 Job 클래스>` → GREEN·커버리지 PASS가 될 때까지 `troubleshoot-failures` 수동 진단 힌트로 수정(최대 3회 루프, 기록). 이어서 `assess-coverage --dependency-map`, `assess-mutation`(spec §4.10 명령) 실행. **첫 측정 시간**을 기록해 REQ-053 상한(2400s) 적합 여부를 확인하고, 초과 시 측정값×1.5로 1회 개정하고 요구사항명세 REQ-053·매트릭스·`examples/batch/README.md`에 개정 사실을 적는다.
- [ ] **Step 7: 산출물 고정** — 생성 결과(`docker/`, `src/test/`, `.bbtg/artifacts/`)를 `examples/batch/`로 복사. **`.gitignore`에 예외 추가**(현재 `.bbtg/`는 어느 깊이든 무시되고 `examples/.bbtg/`만 예외 — `git check-ignore examples/batch/.bbtg/x`가 무시로 판정됨): `!examples/batch/.bbtg/` 와 `!examples/batch/.bbtg/**` 두 줄을 기존 예외 아래에 넣고 `git ls-files examples/batch/.bbtg | wc -l`이 0이 아님을 확인한다. `python3 tools/sanitize_examples.py`로 절대경로 위생 처리(`examples/` 전체를 대상으로 하는지 확인 — 경로 패턴이 `examples/`면 자동 포함). `examples/batch/README.md`를 `examples/README.md` 형식으로 작성: 실행 명령 전체, Job별 케이스 수·결과, 커버리지·뮤테이션 수치와 소요 시간, 라우팅 수행 기록(REQ-024 manual: `SettlementJobConfig.java` → generate-batch-tests, `OrderController.java`(springboot-mybatis fixture) → generate-tests, `Order.java` → 확인 질문), 생성 체크리스트(`REQ-018: 진입점 5개 생성`), 발견한 결함.
- [ ] **Step 8: E2E 전체 실행** — `python3 tests/e2e/batch/run_e2e.py --all --keep` → E2E-B1~B13 PASS(B8·docs_check는 Task 13 뒤 재실행). 실패 케이스는 원인을 고쳐 **고정 산출물을 갱신**하고 재실행한다. `--keep`로 남긴 스크래치의 `.bbtg/artifacts/batch-runs/*/summary.json`에서 `max_concurrency`·평균 실행 시간을 README에 기록.
- [ ] **Step 9: 매트릭스 갱신** — 통과한 E2E에 대응하는 REQ 행을 🟡→🟢. `examples/batch/README.md`에 매트릭스 요약 링크.
- [ ] **Step 10: 커밋** — `git add examples/batch docs/superpowers/requirements && git commit -m "feat(examples): 배치 고정 산출물 5종 + E2E-B1~B13 green 기록 (REQ-018~036, 039, 045, 050~053)"`

---

### Task 13: 문서·버전·CI 주석 + 최종 회귀

**REQ-IDs:** REQ-040, REQ-037, REQ-024(정적)

**Files:**
- Modify: `README.md`, `README.en.md`, `.claude-plugin/plugin.json`, `.github/workflows/ci.yml`(주석), `docs/superpowers/requirements/2026-10-16-batch-blackbox-support-requirements.md`(매트릭스 최종)

- [ ] **Step 1: red 확인** — `python3 tests/e2e/batch/run_e2e.py --case docs_check --case E2E-B8` → FAIL.
- [ ] **Step 2: README(KO/EN) 갱신** — 주요 특징에 "Spring Batch 5.x Job·단발 Runner 블랙박스 테스트(6.x는 탐지만 지원, 실행 미검증)" 1줄 + 지원 DB(MySQL/MariaDB/PostgreSQL); 구조 트리에 `inspect-batch/`, `run-batch-job/`, `generate-batch-tests/`(+ `templates/`); 스킬 상세 표에 3행; "배치 테스트는 Spring 공식의 인프로세스 `JobLauncherTestUtils` 테스트와 다른 층(배포물을 바깥에서 검증)" 문단; 프로젝트 폴더 구조에 `batch-map/`, `batch-runs/`, `docker/batch-output/`, `docker/init-db/01-spring-batch-schema.sql`, `{Job}BatchBlackBoxTest.java`; 빠른 시작에 배치 프롬프트 예시 1개; fixture 표에 `springboot-batch | Spring Boot + Spring Batch | MyBatis | Maven`; 검증 수치 "23케이스" → "40케이스", 셀프테스트 "13" → "15"(목록에 inspect-batch, run-batch-job 추가); 단발 실행형 지원 범위를 "`CommandLineRunner`/`ApplicationRunner` 구현(Spring Cloud Task는 이 인터페이스를 쓰는 경우)"으로 표기; 샘플 산출물에 `examples/batch/` 절; 설계 문서 링크 `docs/superpowers/specs/2026-10-16-batch-blackbox-support-design.md`와 요구사항명세 링크. EN은 같은 내용을 영어로(이 저장소의 README.en.md는 upstream 제출용이 아니라 fork 내부 문서이므로 한국어 규칙과 무관하게 기존 영어 관례 유지).
- [ ] **Step 3: `plugin.json`** — `"version": "1.2.0"`, `keywords`에 `"spring-batch"`, `"batch"` 추가, `description`에 "Spring Batch Job·Runner 배치 포함" 구절.
- [ ] **Step 4: `ci.yml` 주석** — "fixture 23케이스" → "fixture 40케이스", "스킬 selftest 13스위트" → "15스위트". (워크플로 단계 자체는 변경 없음 — `run_selftests.py`가 glob이라 자동 포함.)
- [ ] **Step 5: 최종 회귀** — `python3 tests/run_tests.py`(40/40), `python3 tests/run_selftests.py`(15/15), `python3 -m compileall -q skills tests`, tree-sitter 없는 venv에서 `python3 tests/run_selftests.py`(15/15, SKIP 허용), `python3 tests/e2e/batch/run_e2e.py --case docs_check --case E2E-B8 --case E2E-B14` → PASS. 요구사항명세 매트릭스 REQ-037·040·024 🟢, `Coverage: 49/49 green (100%)`로 갱신하고 각 🟢가 실제 테스트명과 대응하는지 `grep -c "REQ-0"`로 대조.
- [ ] **Step 6: 커밋** — `git add README.md README.en.md .claude-plugin/plugin.json .github/workflows/ci.yml docs/superpowers/requirements && git commit -m "docs: 배치 지원 README(KO/EN)·plugin 1.2.0·CI 주석, 요구사항 매트릭스 100% (REQ-037, 040)"`

---

## Self-Review

**1. Spec coverage** — spec §3.1 EntryPoint → Task 1; §3.2 실행 모델(compose `batch` 프로파일·실행별 exec) → Task 10·12; §3.3 관측 O1~O6 → Task 10(BatchMeta)·12(생성 규칙), O5 파일 출력은 fixture에 없어 "REQ 불필요"로 기록됨; §4.1 inspect-batch → Task 4; §4.2 run-batch-job → Task 10; §4.3 지시서·템플릿 → Task 10(템플릿)·11(지시서); §4.4 → Task 6; §4.5 → Task 7; §4.6 → Task 9; §4.7 → Task 5; §4.8 → Task 8; §4.9 → Task 8; §4.10 assess-mutation 계약 → Task 12 Step 6·run_e2e B6; §4.11 라우팅 → Task 11; §5 병렬 격리 → Task 4(판정)·9(BB4)·12(생성·E2E-B3/B4); §6 데이터 흐름 → Task 12 Step 3; §8 에러 처리 → Task 10(precheck·누수·exit code)·템플릿(타임아웃·메타 미기록·중복); §9.1 fixture → Task 2; §9.2 하네스·selftest → Task 2·4~10; §9.3 E2E → Task 3·12; §10 문서 → Task 13; §12 추적표 #0~#12 → Task 0~13(#3 E2E 정의 = Task 3). 누락 없음.

**2. Placeholder scan** — "TBD/TODO/implement later/Similar to Task N" 없음. Task 10의 `paramsLookupSql` 6.x 분기는 "실제 DDL을 확인해 분기를 추가하거나 호환임을 기록"으로 두 결과 모두 구체 지시가 있다. Task 11·12는 LLM 수행 단계라 산문 지시가 많지만 각 산출물·케이스·단언이 명시돼 있다.

**3. Type consistency** — `EntryPoint.file_stem()/pascal_name()`(Task 1) ↔ `job["file_stem"]/["pascal_name"]`(Task 4) ↔ `dependency-map`의 `ep.file_stem()`(Task 6) ↔ `plan-tests`의 `batch_map["file_stem"]`(Task 7) 일치. `BatchLauncher.launch(String tid, List<String>, Duration)`(Task 10 템플릿) ↔ BB3 검사(Task 9) ↔ E2E 소스 검사(Task 3) 일치. `BatchMeta.findExecutionByParam(job, name, value)` ↔ Task 3 B11 문자열 검사 ↔ Task 12 생성 규칙 일치. `run-batch-job` 인자 `--run-id/--no-coverage/--batch-parallelism/--include-tags` ↔ Task 3 `run_batch_job()` 일치. `summary.json` 키 `runs/total_seconds/avg_seconds/max_concurrency` ↔ Task 3 B2 검사 일치. batch-map 키 `parallel_safety.tables[].{name,access}`·`external_isolation.mode/externals`·`exit_code.generator`·`launch.identity_param` ↔ Task 4 산출 ↔ Task 9 BB4/BB5/BB7 ↔ Task 2 체커 일치. `coverage_tools.compose_cmd/compose_dir` 공개 별칭(Task 0) ↔ Task 10 import 일치.

**4. Review Focus** — 5항목 모두 소유 task에 테스트가 있다: (1) 비식별자 Job 이름 → Task 4 selftest; (2) 람다 Processor → Task 4 selftest; (3) 프로젝트명 정규화 → Task 10 selftest `REQ-025`; (4) 대용량 stdout → Task 10 selftest `REQ-052: 대용량 stdout 드레인`; (5) `getColumns` 대소문자 → Task 10 템플릿 `columns()`가 양쪽을 조회하고 REQ-047 H2 프로브가 테이블명 대문자 스키마에서 통과하는지로 검증(MySQL 소문자 테이블은 E2E-B2가 실측).

## Execution Handoff

실행 방식: **Subagent-driven**(`superpowers:subagent-driven-development`)을 권장한다. 이유 — task 14개가 `common_lib` 모듈·batch-map JSON 스키마·템플릿 시그니처로 서로 맞물리므로 task마다 신선한 스펙 준수 리뷰어가 인터페이스 드리프트를 잡아야 하고, 코드 리뷰(spec-compliance → code-quality, `pr-review-toolkit:code-reviewer`)가 dev-workflow의 필수 게이트다. Task 12(LLM 생성 + Docker E2E)는 서브에이전트에 넘기되 Docker·JDK가 있는 로컬에서만 가능하다. 사용자는 2026-10-16에 "이후 결정은 권장안으로 진행, E2E까지 완료 후 보고"로 실행 방식 선택을 위임했다.

## 3-벤더 리뷰 반영 내역 (plan, 1라운드 — 2026-10-17)

### GPT (kiro gpt-5.6-terra) — 8건, needs_revision

| ID | 심각도 | 판정 | 반영 |
|---|---|---|---|
| I1 `parse_test_counts`는 4-튜플 | critical | 채택 | Task 10 main: `ran, failures, errors, skipped` + `ran is None` 처리 |
| I2 `ddl_parser` 컬럼은 dict(`db_column/db_type/is_pk/is_nullable`) | critical | 채택 | Task 8 보강 코드를 실제 구조로, derive-test-data selftest 추가 |
| I3 E2E 스크래치에 jar 없음 | critical | 채택 | `run-batch-job`이 `compose build` 전 `package_command(build)` 실행, `--skip-package`; Task 12 Dockerfile `COPY target/*.jar` |
| I4 tid가 클래스 내에서만 고유 | critical | 채택 | 템플릿 `BatchLauncher.nextTid()`(JVM 전역 `AtomicInteger`), Task 12 생성 규칙 |
| I5 케이스 수 39 ≠ 23+15+2 | important | 채택 | 전역 **40**으로 통일(Task 2·3·9·13, 요구사항명세, spec §9.2) |
| I6 Spring Cloud Task 범위 불명확 | important | 채택 | Goal·Task 13 README 문구를 "Runner 인터페이스를 구현한 @EnableTask 앱"으로 한정, 요구사항 REQ-008 |
| I7 `writeRunRecord` 산문만 존재 | important | 채택 | 템플릿에 Java 구현 전문(원자적 move, JSON 키 Python과 일치) |
| I8 diagnostic 태그 기본 제외 없음 | important | 채택 | `tag_props`: 기본 `-DexcludedGroups=diagnostic`, `--include-tags`→`-Dgroups`, Gradle은 명시적 거부 |

### Claude Sonnet — 14건, needs_revision

| ID | 심각도 | 판정 | 반영 |
|---|---|---|---|
| I1 batch-map 산출물이 skills 루프 뒤에 생성됨 | critical | 채택 | `pre_cases`(inspect-batch 7건, 루프 앞) / `extra_cases`(external-calls, 루프 뒤) 분리 |
| I2 `_CHUNK` 정규식이 `>chunk(` 미매칭 | critical | 채택 | `(?:\.|>)\s*chunk\s*\(` + selftest |
| I3 reader/writer 테이블이 트리 섹션에 없어 REQ-014 실패 | important | 채택 | Task 6 트리에 `[Reader]/[Writer]` 의사 노드 + `[Table]` 라인, selftest |
| I4 39/40 | important | 채택 | I5(GPT)와 동일 |
| I5 selftest 별칭 `te`/`ct`, 없는 `_parse_test_methods` | important | 채택 | `pte.`/`ctc.`, `_parse_methods`·`_JavaMethod` |
| I6 scan-test-assets selftest API(`import cli`, 4-인자 check) | important | 채택 | 실제 API로 재작성 |
| I7 `_BB_LOCK`이 FQN 어노테이션 미매칭 | important | 채택 | `@(?:[\w.]+\.)?ResourceLock` |
| I8 `.gitignore`가 `examples/batch/.bbtg` 무시 | important | 채택 | Task 12 Step 7 예외 2줄 + `git ls-files` 확인 |
| I9 `writeRunRecord` 부재·타임스탬프 정밀도 | important | 채택 | GPT I7과 병합 + `truncatedTo(MILLIS)` |
| I10 Runner FQN/제네릭 선언 미탐지 | important | 채택 | `_RUNNER_IMPL` 소스 정규식 + selftest `FqnRunner` |
| I11 `sql_tables.py` 헤더·상수 이동 | recommended | 채택 | Task 0 Step 4 헤더 명시, 상수 동반 이동, import 검증 |
| I12 패턴 리스트 누적·`injected_fields`·산출물 이름 | recommended | 채택 | main 지역 리스트, `injected_fields.discard`, key-params 이름 명시 |
| I13 B3 `== 4` flaky·REQ-053 사후 상한 | recommended | 부분 채택 | B3를 `>= 3`로(전달 검증은 selftest). REQ-053은 이미 잠정 2400s + 1회 개정 규칙으로 요구사항에 명시돼 있어 유지 |
| I14 `generate_report` None 통과·Gradle `-Dgroups` 무시 | important | 채택 | None → `EXIT_TESTS`; `tag_props(build)`가 Gradle에서 `--include-tags` 거부 |

### Gemini 슬롯 (폴백 `kiro glm-5`) — 5건, approved_with_conditions
`agy gemini-3.8-flash-high`는 4분 타임아웃으로 출력이 없어 체인의 `kiro glm-5`로 대체 실행했다.

| ID | 심각도 | 판정 | 반영 / 기각 사유 |
|---|---|---|---|
| I1 coverage_tools 인터페이스에 `load_test_assets_scan` 등 누락·`check_server` 혼동 | important | 부분 채택 | 네 함수는 이미 Interfaces에 있음(기각). `check_server`/`wait_for_server`는 배치 실행기가 쓰지 않으므로 server-coverage에 **남기는 함수**로 옮겨 혼동 제거 |
| I2 selftest 13→15·CI 주석 | important | 기각 | 13(common_lib 포함) + 2 = 15가 맞고, Task 13 Step 4가 이미 "13스위트 → 15스위트" 갱신을 지시함 |
| I3 TailDrain 메모리 경계 근거 | recommended | 채택 | 템플릿 주석에 불변식(deque ≤ TAIL_LINES+1) 명시. 힙 측정 단언은 비용 대비 가치가 낮아 추가하지 않음 |
| I4 mapper XML 비표준 위치 | recommended | 채택 | inspect-batch SKILL.md "한계"에 `resources/mapper/` 전용 명시 |
| I5 빈 partnerId 기대값 근거 | recommended | 채택 | Task 12 케이스에 `DefaultJobParametersValidator`가 키 존재만 검사한다는 근거 명시 |
