#!/usr/bin/env python3
"""run-dbjob-tests — DB 기반 분산 스케줄러(JobRunr · db-scheduler) 블랙박스 테스트 실행기 (3b spec §3.2, §6.5, §6.10, §9).

  (기본)            정적 precheck → 기반 서비스 기동(이미 떠 있으면 손대지 않음) → 런타임 precheck(스키마 권한·PostgreSQL 테이블)
                    → 패키징·이미지 빌드 → 공유 SUT(run 스키마 `<base>_T<runId>dbj` + `dbjob`) + 준비 게이트 ①~⑤ → JUnit
                    → (finally) 공유 SUT 종료 보고·정지 → JaCoCo 머지 → 라벨 컨테이너 정리 → [중단이면 레지스트리 스키마 DROP]
                    → 누수 검사(컨테이너·스키마, exit 4 — 삭제하지 않음) → 실행기가 띄운 기반 서비스만 내림
  --build-override / --probe-startup  pre-step (Task 15 — 이 버전에서는 안내 후 exit 3)
  종료 코드: 0 green, 1 테스트 실패(타임아웃·0건·공유 SUT 테스트 중 종료 포함), 3 precheck·준비 실패·예기치 않은 예외, 4 누수, 130 중단.
  우선순위·매핑은 common_lib.shared_sut.exit_code 하나만 쓴다(사본 없음).

버전 지침(격리 lint, REQ-303): 이 파일에는 어댑터의 테이블 이름·프로퍼티 키·상태 값·trigger kind 리터럴이 없다. 게이트·주차 SQL 은
`registry.by_id(m["adapter"])().sql_templates(meta, keep)` 에서 받고, 분기는 `capabilities(kind)` 값으로만 한다.
정리 소유권: 실행기는 자기가 띄운 것(공유 SUT, 라벨 컨테이너, run 스키마, 직접 `up` 한 기반 서비스)만 내린다.
"""
from __future__ import annotations
import argparse, json, os, re, secrets, shutil, sys, time
from collections import OrderedDict
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    detect_build_system, load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version, compose_dir,
    build_sys_props, build_test_command, parse_test_counts, redact_sys_props, redact_text, precheck_compose, EXIT_OK, EXIT_TESTS,
    EXIT_PRECHECK, normalize_project_name, valid_run_id, parallelism_props, tag_props, package_command, prepare_run_dir, run_exec_files,
    build_batch_sys_props, run_step)
from common_lib.startup_probe import ProbeError, parse_started_seconds  # noqa: E402
from common_lib.run_resources import schema_prefix, mysql_command, schema_precheck, _SCHEMA_NAME_RX  # noqa: E402
from common_lib.shared_sut import (  # noqa: E402
    READY_GATE_MSG, merge_sut_args, compose_schedule_overrides, rewrite_db, parse_db_url, compose_config, service_env, literal,
    load_json_artifact, SharedState, container_state, logs_tail, diagnostic_lines, run_tests_interruptible, report_shared_exit, stop_shared,
    schema_sys_props, ddl_files_for, db_exec_command, up_base_services, create_run_schema, start_shared, merge_coverage, run_entry, exit_code,
    fail, run_cmd)
from common_lib.dbjob_adapters import registry  # noqa: E402
from common_lib.dbjob_adapters.base import valid_identifier, select_columns  # noqa: E402

BOOT_LAUNCHERS = ("org.springframework.boot.loader.launch.JarLauncher", "org.springframework.boot.loader.launch.PropertiesLauncher",
                  "org.springframework.boot.loader.launch.WarLauncher", "org.springframework.boot.loader.JarLauncher",
                  "org.springframework.boot.loader.PropertiesLauncher", "org.springframework.boot.loader.WarLauncher")
STARTUP_JSON = ".bbtg/artifacts/test-env/dbjob-startup.json"
TEST_ENV_DIR = ".bbtg/artifacts/test-env"
# inspect-batch detect_dbjob.STARTUP_REQUIRED 와 같은 목록 — 하나라도 없으면 손상·구버전으로 본다(REQ-399)
STARTUP_REQUIRED = ("startup_seconds", "recommended_allowance_seconds", "grant_ok", "tables_ok", "injection_ok", "injection_json_ok",
                    "injection_loader_ok", "injection_override_ok", "loader_path", "launcher_class", "libs")
RUNS_DIR = ".bbtg/artifacts/batch-runs"
BATCH_MAP_DIR = ".bbtg/artifacts/batch-map"
MAP_KIND = "db_job"
TEST_SUFFIX = "DbJobBlackBoxTest"
SHARED_MODES = ("shared_correlated", "serialized")
BASE_SERVICES = ("db", "wiremock")
SERVICE, INJECT_SERVICE = "dbjob", "dbjob-isolated"
SHARED_SUFFIX = "dbj"                            # run 스키마 <base>_T<runId>dbj (R5)
SHARED_EXEC_TID = "DBJS0000"                     # 공유 SUT exec 이름 batch-T<runId>DBJS0000.exec — run_exec_files 의 tid 형식과 맞춘다
DISABLE_ARGS = ["--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false"]   # 동거 작업 무력화 (2차 §2.2)
PG_TZ_PARAM = "options=-c%20TimeZone=UTC"
EXIT_USAGE = 2


# ---------------------------------------------------------------- 입력 해석

def load_dbjob_maps(batch_map_dir: Path) -> list:
    """batch-map 디렉터리의 kind == db_job 만 (파일명 순). 각 dict 에 `_stem` 을 붙인다."""
    out = []
    for f in sorted(Path(batch_map_dir).glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("kind") == MAP_KIND:
            data["_stem"] = f.stem
            out.append(data)
    return out


def _class_names(test_classes: str) -> list:
    return [c.strip().split("#")[0].split(".")[-1] for c in (test_classes or "").split(",") if c.strip()]


def select_maps(maps: list, test_classes: str):
    """테스트 클래스 → 대상 batch-map. 클래스명은 `<pascal_name>DbJobBlackBoxTest`(접미 변형 `…Copy1` 포함).
    지정한 클래스에 대응하는 batch-map 은 generation 과 무관하게 고른다(정적 precheck 가 unsupported 를 exit 3 으로 거른다).
    지정이 없거나 대응하지 않는 클래스(진단 테스트 등)가 있으면 지원(supported) batch-map 전체를 대상으로 본다(보수적).
    Returns: (selected, unmatched_class_names)"""
    supported = [m for m in maps if m.get("generation") != "unsupported"]
    names = _class_names(test_classes)
    if not names:
        return supported, []
    picked, unmatched = [], []
    for n in names:
        hits = [m for m in maps if m.get("pascal_name") and n.startswith(m["pascal_name"] + TEST_SUFFIX)]
        if not hits:
            unmatched.append(n)
        for m in hits:
            if m not in picked:
                picked.append(m)
    if unmatched:
        return supported + [m for m in picked if m not in supported], unmatched
    return picked, unmatched


def mode_of(m: dict) -> str:
    return (m.get("isolation") or {}).get("mode") or "serialized"


def shared_maps_of(maps: list) -> list:
    return [m for m in maps if mode_of(m) in SHARED_MODES]


def isolated_maps_of(maps: list) -> list:
    return [m for m in maps if mode_of(m) == "isolated_instance"]


def inject_maps_of(maps: list) -> list:
    return [m for m in maps if (m.get("trigger") or {}).get("path") == "inject"]


def entry_id(m: dict) -> str:
    """batch-map name `<lib>:<id>` 의 id."""
    name = m.get("name") or ""
    return name.split(":", 1)[1] if ":" in name else name


def adapter_of(adapter_id):
    """어댑터 인스턴스 (등록되지 않았으면 None) — 사용처가 cls() 로 만든다(C4)."""
    cls = registry.by_id(adapter_id) if adapter_id else None
    return cls() if cls is not None else None


def shared_sut_args(shared: list, props) -> tuple:
    """공유 SUT 인자 = 무력화 인자 + 공유 모드 batch-map shared_overrides[] 합집합 + 외부화 스케줄 합성(spec §2.6, REQ-323f) + --prop.
    합성은 **공유 모드 맵만** 넘긴다(isolated 맵의 기록은 결과에 영향이 없어야 한다). --prop 은 같은 키를 대체한다.
    Returns: (args, warnings)"""
    composed, w1 = compose_schedule_overrides(shared)
    args, w2 = merge_sut_args(DISABLE_ARGS, list(shared) + [{"name": "외부화 스케줄 합성", "shared_overrides": composed}], props)
    return args, w1 + w2


def shared_jacoco(jacoco_opts: str, run_id: str) -> str:
    return jacoco_opts.replace("${TID}", "T%s%s" % (run_id, SHARED_EXEC_TID)) if jacoco_opts else ""


def load_startup(project_dir: Path):
    """dbjob-startup.json → (data | None, 오류 문구 | None). 없으면 (None, None), 손상·필수 필드 누락이면 (None, 사유)."""
    data = load_json_artifact(project_dir, STARTUP_JSON)
    if data is None:
        return None, None
    if data.get("_invalid"):
        return None, "JSON 으로 읽을 수 없음"
    missing = [k for k in STARTUP_REQUIRED if k not in data]
    if missing or not isinstance(data.get("libs"), dict):
        return None, "필수 필드 누락: %s" % ", ".join(missing or ["libs"])
    return data, None


def load_test_env_dbjob(project_dir: Path, explicit: str = ""):
    """prepare-test-env 산출물의 dbjob 섹션 (없으면 None). --test-env 가 있으면 그 파일만, 없으면 test-env/*.json 중 dbjob 키가 있는 첫 파일."""
    files = [Path(explicit) if Path(explicit).is_absolute() else project_dir / explicit] if explicit else \
        sorted(f for f in (project_dir / TEST_ENV_DIR).glob("*.json") if not f.name.endswith("-startup.json"))
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and isinstance(data.get("dbjob"), dict):
            return data["dbjob"]
    return None


def pg_url_with_tz(url: str) -> tuple:
    """PostgreSQL 호스트 URL 에 세션 TZ 파라미터가 없으면 붙인다(spec §3.2 매트릭스). Returns: (url, 붙였는가)."""
    if not url or "TimeZone" in url:
        return url, False
    return url + ("&" if "?" in url else "?") + PG_TZ_PARAM, True


# ---------------------------------------------------------------- SQL 바인딩·실행 (게이트·주차 — 어댑터 템플릿만)

def sql_literal(value) -> str:
    """문자열 바인딩 값 → SQL 리터럴. 역슬래시·NUL 은 방언마다 해석이 달라 거부한다(fail-closed)."""
    text = str(value)
    if "\\" in text or "\x00" in text:
        raise ValueError("바인딩 값에 역슬래시/NUL 이 있습니다: %r" % text)
    return "'" + text.replace("'", "''") + "'"


def bind(tmpl: dict, values: dict) -> str:
    """어댑터 SQL 템플릿 {sql, params} 의 `?` 를 리터럴로 채운다. params[i] = {type: string, value: <리터럴 | $키>}.
    따옴표 안의 `?` 는 건드리지 않는다. 인자 수가 맞지 않거나 $키가 없거나 문자열이 아닌 형이면 ValueError."""
    params = list(tmpl.get("params") or [])
    out, i, quote = [], 0, None
    for ch in tmpl["sql"]:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            out.append(ch)
            continue
        if ch == "?":
            if i >= len(params):
                raise ValueError("SQL 바인딩 인자 부족: %s" % tmpl["sql"])
            p = params[i]
            if p.get("type") != "string":
                raise ValueError("실행기는 문자열 바인딩만 지원합니다 (type=%s)" % p.get("type"))
            v = p.get("value")
            if isinstance(v, str) and v.startswith("$"):
                if v[1:] not in values:
                    raise ValueError("바인딩 값 %s 없음" % v)
                v = values[v[1:]]
            out.append(sql_literal(v))
            i += 1
            continue
        out.append(ch)
    if i != len(params):
        raise ValueError("SQL 바인딩 인자 수 불일치 (? %d개, params %d개)" % (i, len(params)))
    return "".join(out)


def tables_sql(table: str, dialect: str) -> str:
    """information_schema 로 테이블 존재 확인. PostgreSQL 은 spec §3.2 정본 문자열 그대로(REQ-354c), MySQL 은 현재 DB 로 한정."""
    name = table.split(".")[-1]
    if not valid_identifier(name):
        raise ValueError("잘못된 테이블 식별자 %r" % table)
    if dialect == "postgresql":
        return "SELECT 1 FROM information_schema.tables WHERE table_name = '%s'" % name
    return "SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = '%s'" % name


def make_sql_exec(st, admin_user: str, admin_password: str, db: str):
    """SQL 1개 → 행 목록(list[list[str]]). 명령은 shared_sut.db_exec_command(dialect) + [sql] (MySQL -N -B -e, PostgreSQL -tA -c).
    종료 코드 ≠ 0 이면 RuntimeError."""
    dialect = st.dialect if st.dialect in ("mysql", "mariadb", "postgresql") else "mysql"
    cmd = db_exec_command(st.base, dialect, admin_user, admin_password, db)
    sep = "|" if dialect == "postgresql" else "\t"

    def run(sql: str) -> list:
        p = run_cmd(cmd + [sql], st.cwd, timeout=60)
        if p.returncode != 0:
            raise RuntimeError("SQL 실패 rc=%d: %s" % (p.returncode, redact_text((p.stderr or p.stdout or "").strip()[-200:])))
        return [ln.split(sep) for ln in (p.stdout or "").splitlines() if ln.strip()]
    return run


def truthy(value):
    """picked 등 불리언 컬럼 텍스트 (MySQL 0/1, PostgreSQL psql -tA t/f, true/false). 해석 불가면 None."""
    v = str(value).strip().lower()
    if v in ("1", "t", "true"):
        return True
    if v in ("0", "f", "false"):
        return False
    return None


# ---------------------------------------------------------------- 주차 수렴 (spec §2.5 의사코드 C-I4 — DbJobEnv.parkUntilConverged 와 같다)

class ParkTimeout(Exception):
    def __init__(self, item: str):
        super().__init__(item)
        self.item = item


def park_step(park, count) -> int:
    """park 를 한 번 실행하고 unparkedCount 를 읽는다. SQL 오류는 -1 ("0 아님")."""
    try:
        park()
        return int(count())
    except Exception:                                  # noqa: BLE001 — SQL 오류는 0 아님으로 센다 (REQ-334c2)
        return -1


def park_until_converged(park, count, now, deadline, sleep) -> int:
    """unparkedCount 가 연속 2회 0 이 될 때까지 park → count 를 반복한다. Returns: park 실행 횟수.
    시한(now() > deadline)을 넘기면 ParkTimeout("park:<마지막 count>")."""
    streak, runs, last = 0, 0, "?"
    while streak < 2:
        if now() > deadline:
            raise ParkTimeout("park:%s" % last)
        last = park_step(park, count)
        runs += 1
        streak = streak + 1 if last == 0 else 0
        if streak < 2:
            sleep(1.0)
    return runs


# ---------------------------------------------------------------- 준비 게이트 (spec §3.2 ①~⑤, REQ-347)

class State(SharedState):
    def __init__(self):
        super().__init__()
        self.shared_args = []          # 공유 SUT 기동 인자 (서버·스케줄 비활성 판정 근거)
        self.maps_all = []             # 로드한 db_job batch-map 전체 (동거 lib 의 meta 출처)
        self.startup = None
        self.gate_plan = None
        self.gate_started = False
        self.park_streak = {}


def _caps(adapter, kind):
    try:
        return adapter.capabilities(kind)
    except (ValueError, TypeError):
        return None


def gate_plan(shared: list, shared_args: list, maps_all=(), startup=None) -> "OrderedDict":
    """공유 SUT 게이트 계획 {lib: {adapter, meta, tables, expect, keep, picked, server_off}}.
      tables  — 공유 모드 대상이 있는 lib 만 required_tables 를 본다(Review Focus 5: 앱에 없는 lib 의 테이블을 기다리지 않는다)
      expect  — 활성 recurring 행: 공유 recurring 대상 + coexisting[] 의 recurring. 서버를 끈 lib·프로퍼티로 비활성화한 것은 제외
      keep    — 주차 제외(공유 recurring 대상)
      picked  — 어댑터 stuck_column 이 있는 serialized recurring 대상(그 컬럼이 거짓이어야 준비). 컬럼 위치는 targetRow SELECT 목록에서
                이름으로 찾고(stuck_index), 없으면 ValueError(fail-closed, Task 14 리뷰 I1)
    서버를 끈 lib(어댑터 disable_server_args 가 모두 공유 인자에 있음)는 계획에 넣지 않는다(행 생성·실행 없음).
    lib 의 어댑터는 batch-map → 프로브 결과(startup.libs.<lib>.adapter) → 레지스트리 단일 후보(경고) 순으로 정한다."""
    args = set(shared_args)
    disabled_props = set()
    for m in shared:
        for rec in m.get("shared_schedule_overrides") or []:
            if rec.get("property") and rec.get("disable_value") is not None and "--%s=%s" % (rec["property"], rec["disable_value"]) in args:
                disabled_props.add(rec["property"])
    sources = list(shared) + [m for m in maps_all if m not in shared]
    plan = OrderedDict()
    off, resolved = {}, {}

    def resolve(lib, adapter_id=None):
        """lib → 어댑터 id (못 정하면 None). 레지스트리 단일 후보로 떨어지면 경고(M6)."""
        if adapter_id:
            return adapter_id
        if lib not in resolved:
            src = next((m for m in sources if m.get("lib") == lib), None)
            aid = (src or {}).get("adapter") or ((((startup or {}).get("libs") or {}).get(lib) or {}).get("adapter"))
            if not aid:
                cands = registry.for_lib(lib)
                if len(cands) == 1:
                    aid = cands[0].id
                    print("⚠️  lib %s 의 어댑터를 batch-map·프로브 결과에서 정하지 못해 레지스트리 단일 후보 %s 를 씁니다 — "
                          "inspect-batch --dbjob / --probe-startup 재실행 권장" % (lib, aid))
            resolved[lib] = aid
        return resolved[lib]

    def lib_entry(lib, adapter_id=None):
        if lib in plan:
            return plan[lib]
        aid = resolve(lib, adapter_id)
        adapter = adapter_of(aid)
        if adapter is None:
            raise ValueError("lib %s 의 어댑터를 정할 수 없습니다 (adapter=%s) — inspect-batch --dbjob 재실행" % (lib, aid))
        src = next((m for m in sources if m.get("lib") == lib and m.get("adapter") == adapter.id), None)
        plan[lib] = {"adapter": adapter, "meta": (src or {}).get("meta") or adapter.meta(None), "tables": False, "expect": [], "keep": [],
                     "picked": [], "stuck_index": None}
        return plan[lib]

    def server_off(lib, adapter_id=None):
        if lib not in off:
            adapter = adapter_of(resolve(lib, adapter_id))
            dis = list(adapter.disable_server_args()) if adapter else []
            off[lib] = bool(dis) and all(a in args for a in dis)
        return off[lib]

    def stuck_index(e):
        col = (e["adapter"].stuck_column or "").lower()
        sql = e["adapter"].sql_templates(e["meta"], e["keep"])["targetRow"]["sql"]
        cols = select_columns(sql)
        if col not in cols:
            raise ValueError("어댑터 %s 의 stuck_column %r 이 targetRow SELECT 목록 %s 에 없습니다 (계약 위반 — 게이트 picked 확인 불가)"
                             % (e["adapter"].id, e["adapter"].stuck_column, cols))
        return cols.index(col)

    for m in shared:
        e = lib_entry(m.get("lib"), m.get("adapter"))
        e["tables"] = True
        cap = _caps(e["adapter"], (m.get("trigger") or {}).get("kind"))
        if cap is not None and cap.schedule == "recurring":
            ident = entry_id(m)
            for key in ("expect", "keep"):
                if ident not in e[key]:
                    e[key].append(ident)
            if e["adapter"].stuck_column and mode_of(m) == "serialized" and ident not in e["picked"]:
                e["picked"].append(ident)
    for m in shared:
        for c in m.get("coexisting") or []:
            lib = c.get("lib")
            if not lib or c.get("server_disabled") or server_off(lib, c.get("adapter")):
                continue
            if (c.get("property") and c["property"] in disabled_props) or (c.get("disabled_by_override") and not c.get("property")):
                continue
            e = lib_entry(lib, c.get("adapter"))
            cap = _caps(e["adapter"], c.get("trigger_kind"))
            if cap is None or cap.schedule != "recurring":
                continue
            if c.get("id") and c["id"] not in e["expect"]:
                e["expect"].append(c["id"])
    for e in plan.values():
        if e["picked"]:
            e["stuck_index"] = stuck_index(e)
    return plan


def render_gate_sql(plan, dialect: str = "mysql") -> dict:
    """dry-run·진단용: lib 별 게이트·주차 SQL (어댑터 템플릿을 바인딩한 결과, 테이블 확인 SQL 은 실제 방언)."""
    out = OrderedDict()
    for lib, e in plan.items():
        t = e["adapter"].sql_templates(e["meta"], e["keep"])
        sqls = OrderedDict()
        if e["tables"]:
            sqls["tables"] = [tables_sql(x, dialect) for x in e["adapter"].required_tables(e["meta"])]
        if e["expect"] and "recurringRows" in t:
            sqls["recurringRows"] = bind(t["recurringRows"], {})
        sqls["park"] = bind(t["park"], {})
        sqls["unparkedCount"] = bind(t["unparkedCount"], {})
        if e["picked"]:
            sqls["targetRow"] = [bind(t["targetRow"], {"name": i, "id": i}) for i in e["picked"]]
        out[lib] = sqls
    return out


def _count_of(rows) -> int:
    return int(str(rows[0][0]).strip())


def gate_pending(st, maps: list, sql_exec) -> list:
    """게이트 1회 평가 → 미준비 항목 이름 목록 (`container`, `started`, `tables:<t>`, `recurring:<id>`, `park:<n>`, `picked:<id>`).
    컨테이너가 exited/dead 면 즉시 ProbeError(REQ-347c). 주차는 호출마다 park → unparkedCount 를 1회 하고 lib 별 연속 0 횟수를 st 에 쌓는다."""
    name = st.shared["name"]
    status, code, oom = container_state(name)
    if status in ("exited", "dead"):
        raise ProbeError("공유 SUT 컨테이너 %s 가 준비 전에 종료됨: exit=%s OOMKilled=%s — 준비 게이트를 기다리지 않고 중단\n%s"
                         % (name, code, oom, logs_tail(name)))
    if status != "running":
        st.park_streak = {}                                               # I2: 앞 항목 미준비 → 주차 연속 0 횟수 초기화
        return ["container"]
    if st.gate_plan is None:
        st.gate_plan = gate_plan(maps, st.shared_args, st.maps_all, st.startup)
    pend = []
    if not st.gate_started:
        p = run_cmd(["docker", "logs", name], timeout=60)
        if parse_started_seconds((p.stdout or "") + (p.stderr or "")) is None:
            pend.append("started")
        else:
            st.gate_started = True
    plan = st.gate_plan
    templates = {lib: e["adapter"].sql_templates(e["meta"], e["keep"]) for lib, e in plan.items()}
    for lib, e in plan.items():                                           # ③
        if not e["tables"]:
            continue
        for t in e["adapter"].required_tables(e["meta"]):
            try:
                rows = sql_exec(tables_sql(t, st.dialect))
            except RuntimeError:
                rows = []
            if not rows:
                pend.append("tables:%s" % t)
    for lib, e in plan.items():                                           # ④
        if not e["expect"]:
            continue
        try:
            have = {r[0].strip() for r in sql_exec(bind(templates[lib]["recurringRows"], {})) if r}
        except (RuntimeError, KeyError):
            have = set()
        pend += ["recurring:%s" % i for i in e["expect"] if i not in have]
    earlier_ready = not pend                                              # ①~④ 충족 여부 (I2)
    for lib, e in plan.items():                                           # ⑤ 주차 — 매 회 실행하되, 연속 0 은 ①~④ 가 충족된 폴링에서만 센다
        t = templates[lib]
        n = park_step(lambda: sql_exec(bind(t["park"], {})), lambda: _count_of(sql_exec(bind(t["unparkedCount"], {}))))
        st.park_streak[lib] = st.park_streak.get(lib, 0) + 1 if (n == 0 and earlier_ready) else 0
        if st.park_streak[lib] < 2:
            pend.append("park:%d" % n)
    for lib, e in plan.items():                                           # ⑤ serialized recurring 대상 picked=0
        for ident in e["picked"]:
            try:
                rows = sql_exec(bind(templates[lib]["targetRow"], {"name": ident, "id": ident}))
            except RuntimeError:
                rows = []
            idx = e["stuck_index"]
            if not rows or len(rows[0]) <= idx or truthy(rows[0][idx]) is not False:
                pend.append("picked:%s" % ident)
    return pend


def run_gate(st, maps: list, sql_exec, timeout: float, poll: float) -> float:
    """준비까지 걸린 초. 시한 초과 → ProbeError(정본 문구 + 미준비 항목 + 로그 tail, REQ-347b)."""
    t0 = time.time()
    deadline = t0 + timeout
    while True:
        pend = gate_pending(st, maps, sql_exec)
        if not pend:
            return time.time() - t0
        if time.time() >= deadline:
            raise ProbeError("%s (%ds): 미준비 %s\n%s" % (READY_GATE_MSG, int(timeout), ", ".join(pend), logs_tail(st.shared["name"])))
        time.sleep(poll)


# ---------------------------------------------------------------- 인자·sys prop

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="DB 기반 스케줄러(JobRunr·db-scheduler) 블랙박스 테스트 실행 + 커버리지 (공유 SUT·준비 게이트·주차·누수 검사)")
    ap.add_argument("--project-dir", required=True); ap.add_argument("--docker-compose", required=True); ap.add_argument("--project-name", default="")
    ap.add_argument("--test-classes", default=""); ap.add_argument("--test-task", default=""); ap.add_argument("--test-cmd", default="")
    ap.add_argument("--base-package", default=""); ap.add_argument("--db-url", default=""); ap.add_argument("--db-user", default=""); ap.add_argument("--db-password", default="")
    ap.add_argument("--db-admin-user", default="root", help="스키마 CREATE/DROP·게이트 SQL 용 admin 사용자 (기본 root)")
    ap.add_argument("--db-admin-password", default="", help="admin 비밀번호 (기본: compose db 의 MYSQL_ROOT_PASSWORD)")
    ap.add_argument("--wiremock-url", default=""); ap.add_argument("--batch-parallelism", type=int, default=None); ap.add_argument("--run-id", default="")
    ap.add_argument("--no-coverage", action="store_true"); ap.add_argument("--include-tags", default="")
    ap.add_argument("--build-override", action="store_true", help="pre-step: 2차 오버라이드 + DbJobInvokeRunner → docker/bbtg-override/override.jar")
    ap.add_argument("--javac", default=""); ap.add_argument("--java-release", type=int, default=None)
    ap.add_argument("--probe-startup", action="store_true", help="pre-step: 별도 compose 프로젝트 실측 → .bbtg/artifacts/test-env/dbjob-startup.json")
    ap.add_argument("--adapter", action="append", default=[], metavar="LIB=ID", help="--probe-startup 강제 어댑터 (등록되지 않은 id 면 exit 2)")
    ap.add_argument("--ready-timeout", type=int, default=120, help="공유 SUT 준비 게이트 시한(초, 기본 120)")
    ap.add_argument("--ready-poll-seconds", type=float, default=1.0, help="준비 게이트 조회 간격(초, 기본 1)")
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 mvn package/gradle bootJar 를 생략")
    ap.add_argument("--test-timeout", type=int, default=1800)
    ap.add_argument("--no-shared", action="store_true", help="공유 SUT 를 띄우지 않음 (공유 모드 테스트 클래스가 있으면 exit 3)")
    ap.add_argument("--keep-infra", action="store_true", help="실행기가 띄운 기반 서비스(db·wiremock)도 종료 시 남긴다")
    ap.add_argument("--prop", action="append", default=[], metavar="KEY=VALUE", help="공유 SUT 기동 인자 추가 (반복 가능, 같은 키는 대체)")
    ap.add_argument("--extra-sys-prop", action="append", default=[], metavar="KEY=VALUE", help="테스트 JVM 에 -DKEY=VALUE 추가 (반복 가능)")
    ap.add_argument("--server-dir", default="")
    ap.add_argument("--batch-map-dir", default=BATCH_MAP_DIR, help="batch-map 디렉터리 (기본 .bbtg/artifacts/batch-map)")
    ap.add_argument("--test-env", default="", help="prepare-test-env 산출물 경로 (기본: .bbtg/artifacts/test-env/*.json 중 dbjob 섹션이 있는 것)")
    ap.add_argument("--dry-run", action="store_true", help="precheck 후 공유 SUT 명령·게이트 SQL·테스트 명령·sys props 를 (비밀값 마스킹해) 출력하고 종료")
    return ap.parse_args(argv)


def extra_props(items):
    out = []
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[\w.\-]+", key):
            return None
        out.append("-D%s=%s" % (key, value))
    return out


def dbjob_sys_props(batch_map_dir, shared_db_url, shared_container, startup_allowance, launcher_class) -> list:
    """spec §6.5 6. 의 신규 test.dbjob.* (DbJobEnv 가 읽는다 — startup-allowance 는 invoke 가드 창 W 의 근거)."""
    return ["-Dtest.dbjob.batch-map-dir=%s" % batch_map_dir, "-Dtest.dbjob.shared.db-url=%s" % (shared_db_url or ""),
            "-Dtest.dbjob.shared.container=%s" % (shared_container or ""), "-Dtest.dbjob.service=%s" % SERVICE,
            "-Dtest.dbjob.inject-service=%s" % INJECT_SERVICE, "-Dtest.dbjob.startup-allowance=%d" % int(startup_allowance or 0),
            "-Dtest.dbjob.launcher-class=%s" % (launcher_class or "")]


def compose_base(compose_file: str, project_name: str) -> list:
    """`docker compose -f <compose> -p <project>` (REQ-354c 정본 argv 순서)."""
    return ["docker", "compose", "-f", compose_file, "-p", project_name]


def ddl_strategy_of(lib: str, adapter, test_env, dialect: str) -> str:
    """lib 의 DDL 전략: prepare-test-env dbjob.ddl.per_lib 우선, 없으면 어댑터 ddl(dialect) 판정."""
    per_lib = (((test_env or {}).get("ddl") or {}).get("per_lib")) or {}
    if lib in per_lib:
        return per_lib[lib]
    try:
        return adapter.ddl(dialect, None, []).get("strategy") or "unknown"
    except (OSError, ValueError, KeyError):
        return "unknown"


# ---------------------------------------------------------------- 기본 모드

def run_main(a, project_dir: Path, run_id: str, st: State) -> int:
    project_name = normalize_project_name(a.project_name or ("bbtg-" + project_dir.name))
    compose_path = project_dir / a.docker_compose
    cdir = compose_dir(a.docker_compose, project_dir)
    base = compose_base(a.docker_compose, project_name)
    st.base, st.cwd, st.run_id, st.keep_infra = base, project_dir, run_id, a.keep_infra

    # ---- 정적 precheck (비용 큰 단계 전에 전부, REQ-345) ----
    maps = load_dbjob_maps(project_dir / a.batch_map_dir)
    if not maps:
        fail("batch-map(kind=%s) 없음: %s — 먼저 inspect-batch --dbjob <lib>:<id> 를 실행하세요" % (MAP_KIND, project_dir / a.batch_map_dir))
    st.maps_all = maps
    selected, unmatched = select_maps(maps, a.test_classes)
    if unmatched:
        print("  ℹ️  batch-map 에 대응하지 않는 테스트 클래스 %s — 지원 batch-map 전체를 대상으로 준비합니다" % ", ".join(unmatched))
    skipped = [m.get("name") for m in maps if m not in selected and m.get("generation") == "unsupported"]
    if skipped and not _class_names(a.test_classes):
        print("  ℹ️  generation=unsupported 진입점 제외: %s" % ", ".join(skipped))
    shared, isolated, inject = shared_maps_of(selected), isolated_maps_of(selected), inject_maps_of(selected)
    needs_shared = bool(shared)
    errs = []
    for m in selected:
        if m.get("generation") != "supported":
            errs.append("대상 진입점 %s 는 generation=%s — 사유: %s" % (m.get("name"), m.get("generation"), "; ".join(m.get("generation_reasons") or []) or "없음"))
        if adapter_of(m.get("adapter")) is None:
            errs.append("batch-map %s 의 어댑터 %s 가 등록되어 있지 않습니다 — inspect-batch --dbjob 재실행 또는 어댑터 등록" % (m.get("name"), m.get("adapter")))
    test_env = load_test_env_dbjob(project_dir, a.test_env)
    if test_env is not None and test_env.get("present") and not test_env.get("libs"):
        errs.append("prepare-test-env: DB 잡 라이브러리를 탐지했으나 등록된 어댑터가 없습니다 (%s) — 지원 버전 확인 또는 어댑터 추가가 필요합니다"
                    % ("; ".join(test_env.get("warnings") or []) or "dbjob.libs 비어 있음"))
    cfg = compose_config(compose_path)
    st.services = set((cfg.get("services") or {}).keys())
    errs += precheck_compose(compose_path, service=SERVICE, require_profiles=(SERVICE,))
    if inject:
        errs += precheck_compose(compose_path, service=INJECT_SERVICE, require_profiles=(SERVICE,), require_bbtg_volume=True, launcher_classes=BOOT_LAUNCHERS)
        if not (cdir / "bbtg-override" / "override.jar").is_file():
            errs.append("%s 없음 — 주입(inject) 테스트가 있으므로 먼저 run-dbjob-tests --build-override 를 실행하세요" % (cdir / "bbtg-override" / "override.jar"))
    if a.no_shared and needs_shared:
        errs.append("--no-shared 인데 공유 모드(shared_correlated/serialized) 테스트가 있습니다: %s"
                    % ", ".join(m.get("pascal_name", "?") + TEST_SUFFIX for m in shared))
    startup, startup_err = load_startup(project_dir)
    st.startup = startup
    if startup_err:
        errs.append("%s 손상(%s) — --probe-startup 재실행이 필요합니다" % (STARTUP_JSON, startup_err))
    elif startup is None:
        errs.append("%s 없음 — 라이브러리 버전 확정·allowance 근거입니다. 먼저 run-dbjob-tests --probe-startup 을 실행하세요" % STARTUP_JSON)
    else:
        for m in selected:
            want = (m.get("version") or {}).get("value")
            got = ((startup.get("libs") or {}).get(m.get("lib")) or {}).get("version")
            if want != got:
                errs.append("batch-map %s 의 %s 버전 %s ≠ 프로브 실측 %s — inspect-batch --dbjob %s 재실행"
                            % (m.get("name"), m.get("lib"), want, got, m.get("name")))
    dialect, schema_base = parse_db_url(a.db_url)
    st.dialect, st.schema_base = dialect, schema_base or ""
    mysqlish = dialect in ("mysql", "mariadb")
    pg = dialect == "postgresql"
    run_schema = needs_shared and mysqlish and all((m.get("isolation") or {}).get("run_schema", True) is not False for m in shared)
    if (needs_shared or isolated) and not a.db_url:
        errs.append("--db-url 이 필요합니다 — 호스트에서 접속하는 JDBC URL(예: jdbc:mysql://localhost:13307/dbjobdb). run 스키마·게이트 SQL·test.db.url 의 기준입니다")
    elif (needs_shared or isolated) and dialect is None:
        errs.append("--db-url 을 JDBC URL 로 읽을 수 없습니다 (jdbc:<db>://host:port/<db>, 받은 값 %s)" % a.db_url)
    elif dialect is not None and not (mysqlish or pg):
        errs.append("지원하지 않는 DB 종류 %s (MySQL/MariaDB/PostgreSQL)" % dialect)
    if isolated and dialect is not None and not mysqlish:
        errs.append("isolated_instance 테스트(%s)는 MySQL/MariaDB 에서만 실행됩니다 (현재 %s) — PostgreSQL 은 스키마 격리 불가(spec §3.2 매트릭스)"
                    % (", ".join(m.get("name", "?") for m in isolated), dialect))
    if (run_schema or isolated) and schema_base and not _SCHEMA_NAME_RX.match(schema_base):
        errs.append("--db-url 의 DB 이름이 스키마 이름 규칙을 벗어납니다: %s" % schema_base)
    denv = service_env(cfg, SERVICE)
    db_user = a.db_user or literal(denv.get("SPRING_DATASOURCE_USERNAME"))
    db_password = a.db_password or literal(denv.get("SPRING_DATASOURCE_PASSWORD"))
    if (run_schema or isolated) and not db_user:
        errs.append("앱 DB 사용자가 필요합니다 — --db-user 를 주거나 compose dbjob 서비스에 SPRING_DATASOURCE_USERNAME(리터럴)을 두세요 (스키마 GRANT 대상)")
    extras = extra_props(a.extra_sys_prop)
    if extras is None:
        errs.append("--extra-sys-prop 는 KEY=VALUE 형식이어야 합니다: %r" % a.extra_sys_prop)
    scan = load_test_assets_scan(project_dir)
    invocation = resolve_test_invocation(project_dir, a.test_classes, scan, test_task=a.test_task, test_cmd=a.test_cmd)
    errs += invocation["errors"]
    if errs:
        for e in dict.fromkeys(errs):
            print("❌ %s" % redact_text(e))
        sys.exit(EXIT_PRECHECK)

    # ---- 명령·sys prop 조립 ----
    admin_password = a.db_admin_password or literal(service_env(cfg, "db").get("MYSQL_ROOT_PASSWORD"))
    st.mysql_cmd = mysql_command(base, a.db_admin_user, admin_password, dialect) if mysqlish else None
    host_url = a.db_url
    if pg:
        host_url, attached = pg_url_with_tz(a.db_url)
        if attached:
            print("⚠️  --db-url 에 세션 TimeZone 파라미터가 없어 %s 를 붙입니다 (spec §3.2 — 컨테이너·테스트 JVM 시계 기준 UTC)" % PG_TZ_PARAM)
    build = detect_build_system(project_dir)
    server_dir = project_dir / (a.server_dir or ("build/server" if build == "gradle" else "target/server"))
    jacoco_opts, cli_jar = "", None
    if not a.no_coverage:
        ver = find_jacoco_common_version(); agent = find_jacoco_jar("org.jacoco.agent", ver); cli_jar = find_jacoco_jar("org.jacoco.cli", ver)
        if not (agent and cli_jar):
            fail("JaCoCo agent/cli JAR 을 찾을 수 없습니다 (server-coverage 와 동일한 안내 참조)")
        if not a.dry_run:
            agent_dir = cdir / "jacoco-agent"; agent_dir.mkdir(exist_ok=True)
            if not (agent_dir / "jacocoagent.jar").exists():
                shutil.copy2(agent, agent_dir / "jacocoagent.jar")
        jacoco_opts = "-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec,append=false,includes=%s.*" % a.base_package
    run_dir_path = project_dir / RUNS_DIR / run_id
    st.registry, st.resources = run_dir_path / "schemas.txt", run_dir_path / "resources.txt"
    shared_name = "bbtg-%s-%s" % (run_id, SERVICE)
    dbj_schema = schema_prefix(schema_base or "", run_id) + SHARED_SUFFIX if run_schema else None
    container_base_url = literal(denv.get("SPRING_DATASOURCE_URL")) or \
        ("jdbc:%s://db:3306/%s?%s" % (dialect, schema_base, "timezone=UTC" if dialect == "mariadb" else "connectionTimeZone=UTC") if schema_base and mysqlish else "")
    shared_container_url = rewrite_db(container_base_url, dbj_schema) if dbj_schema else ""
    test_db_url = rewrite_db(a.db_url, dbj_schema) if dbj_schema else host_url
    shared_host_url = test_db_url if needs_shared else ""
    sargs, swarn = shared_sut_args(shared, a.prop)
    for w in swarn:
        print("⚠️  %s" % w)
    st.shared_args = sargs
    shared_cmd = base + ["run", "-d", "--name", shared_name, "--label", "bbtg.run=" + run_id, "-e",
                         "JAVA_TOOL_OPTIONS=" + ("" if a.no_coverage else shared_jacoco(jacoco_opts, run_id)), SERVICE] \
        + (["--spring.datasource.url=" + shared_container_url] if dbj_schema else []) + sargs
    plan = None
    if needs_shared:
        try:
            plan = gate_plan(shared, sargs, maps, startup)
        except ValueError as exc:
            fail(str(exc))
    ddl_files = ddl_files_for(selected, project_dir, cdir)
    ddl_strategy = next(((m.get("isolation") or {}).get("ddl_strategy") for m in selected if (m.get("isolation") or {}).get("ddl_strategy")), "files")
    allowance = int((startup or {}).get("recommended_allowance_seconds") or 0)
    launcher_class = (startup or {}).get("launcher_class") or ""
    props = build_sys_props("", test_db_url, db_user, db_password, a.wiremock_url, {}) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, a.docker_compose, project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % run_dir_path, "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + dbjob_sys_props(project_dir / a.batch_map_dir, shared_host_url, shared_name if needs_shared else "", allowance, launcher_class) \
        + schema_sys_props(host_url, a.db_admin_user, admin_password, schema_base or "", ddl_files, ddl_strategy, st.registry,
                           container_base_url, dialect if mysqlish else "mysql", launcher_class) \
        + extras + tag_props(a.include_tags, build)
    cmd = build_test_command(project_dir, invocation, a.test_classes, props)
    if a.dry_run:
        print("  [dry-run] 대상 batch-map %d개 (공유 %d, 테스트별 %d, 주입 %d), run 스키마=%s"
              % (len(selected), len(shared), len(isolated), len(inject), dbj_schema or "없음"))
        if needs_shared:
            print("  공유 SUT: %s" % " ".join(redact_sys_props(shared_cmd)))
            print("  준비 게이트 SQL (어댑터 템플릿):")
            for lib, sqls in render_gate_sql(plan, "postgresql" if pg else "mysql").items():
                for key, sql in sqls.items():
                    for one in (sql if isinstance(sql, list) else [sql]):
                        print("    [%s] %s: %s" % (lib, key, one))
        print("  테스트 실행: %s" % " ".join(redact_sys_props(cmd)))
        for p in redact_sys_props(props):
            print("    %s" % p)
        return EXIT_OK

    # ---- 기반 서비스 (이미 떠 있으면 손대지 않음) ----
    st.active = True
    run_dir = prepare_run_dir(run_dir_path, False)
    out_dir = cdir / "jacoco-output"
    if not a.no_coverage:
        out_dir.mkdir(exist_ok=True)
        for old in run_exec_files(out_dir, run_id):
            old.unlink()
    up_base_services(st, [s for s in BASE_SERVICES if s in st.services], "기반 서비스")

    # ---- 런타임 precheck (REQ-354c·355) ----
    gate_db = dbj_schema or schema_base or ""
    if pg:
        pg_exec = make_sql_exec(st, a.db_admin_user, admin_password, schema_base or "")
        for lib in dict.fromkeys(m.get("lib") for m in selected):
            adapter = adapter_of(next(m.get("adapter") for m in selected if m.get("lib") == lib))
            if ddl_strategy_of(lib, adapter, test_env, "postgresql") != "files":
                continue
            meta = next((m.get("meta") for m in selected if m.get("lib") == lib and m.get("meta")), None) or adapter.meta(None)
            for t in adapter.required_tables(meta):
                try:
                    rows = pg_exec(tables_sql(t, "postgresql"))
                except RuntimeError as exc:
                    fail("PostgreSQL 테이블 %s 확인 실패: %s" % (t, exc))
                if not rows:
                    fail("PostgreSQL 기본 DB %s 에 %s 테이블이 없습니다 — 볼륨 재생성(`down -v`) 또는 DDL 수동 적용(init-db 04-…-postgresql.sql)이 필요합니다"
                         % (schema_base, t))
    if mysqlish and (run_schema or isolated):
        ok, why = schema_precheck(st.mysql_cmd, run_id, project_dir, registry=st.registry)
        if not ok:
            fail("스키마 생성 권한 precheck 실패 (admin=%s: CREATE DATABASE bbtg_precheck_%s): %s — 권한을 주거나 "
                 "inspect-batch --dbjob-isolation serialized 로 다시 판정하세요 (같은 인스턴스 재트리거 불가 라이브러리, 예: JobRunr recurring 은 대안 없음)"
                 % (a.db_admin_user, run_id, why))
    st.infra_ready = True

    # ---- 패키징·이미지 빌드 ----
    if not a.skip_package:
        pk = package_command(build)
        print("  패키징: %s" % " ".join(pk))
        run_step(pk, project_dir, "패키징", env={**os.environ, "MAVEN_OPTS": os.environ.get("MAVEN_OPTS", "")})
    run_step(base + ["build", SERVICE] + ([INJECT_SERVICE] if inject else []), project_dir, "%s 이미지 빌드" % SERVICE)

    # ---- 공유 SUT + 준비 게이트 (spec §3.2) ----
    if needs_shared:
        st.shared = {"name": shared_name, "schema": dbj_schema, "stopped": False, "dropped": not dbj_schema}
        if dbj_schema:
            create_run_schema(st, dbj_schema, db_user, ddl_files)
        start_shared(st, shared_cmd)
        st.gate_plan = plan
        try:
            secs = run_gate(st, shared, make_sql_exec(st, a.db_admin_user, admin_password, gate_db), a.ready_timeout, a.ready_poll_seconds)
        except ProbeError as exc:
            fail(str(exc))
        print("  ✅ 공유 SUT 준비 (shared_ready_seconds=%.1f)" % secs)
        (run_dir / "shared.json").write_text(json.dumps({"container": shared_name, "schema": dbj_schema, "shared_ready_seconds": round(secs, 1)}),
                                             encoding="utf-8")

    # ---- 테스트 ----
    print("  테스트 실행: %s" % " ".join(redact_sys_props(cmd)))
    rc, out, err, timed_out = run_tests_interruptible(cmd, project_dir, a.test_timeout, st)
    print(redact_text(out[-6000:])); print(redact_text(err[-2000:]), file=sys.stderr)
    diag = diagnostic_lines(out[:-6000] if len(out) > 6000 else "")
    if diag:
        print("  지원 클래스 진단 출력 %d줄 (로그 tail 밖):" % len(diag))
        for line in diag:
            print("    %s" % redact_text(line))
    if timed_out:
        st.timed_out = True
        print("❌ 테스트 타임아웃 (%ds) — 프로세스 그룹 종료, 중단 경로 정리(컨테이너·레지스트리 스키마)" % a.test_timeout)
        return EXIT_TESTS
    ran, failures, errors, _skipped = parse_test_counts(out + err, project_dir, invocation)
    result = EXIT_OK
    if ran is None:
        print("❌ 테스트 결과를 파싱할 수 없습니다 (surefire 요약/Gradle XML 없음) — 실행 로그를 확인하세요"); result = EXIT_TESTS
    elif ran == 0:
        print("❌ 실행 건수 0 — 공허한 green 방지: 테스트가 선택되지 않았습니다 (클래스명/태스크/태그 확인)"); result = EXIT_TESTS
    elif rc != 0 or failures + errors:
        print("❌ 테스트 실패 (failures=%d errors=%d / %d)" % (failures, errors, ran)); result = EXIT_TESTS
    if not a.no_coverage and result == EXIT_OK:
        report_shared_exit(st)
        stop_shared(st, drop_schema=True)                                # dumponexit → exec 를 머지하려면 먼저 내린다
        result = merge_coverage(st, out_dir, server_dir, cli_jar, a.base_package, include_previous=bool(a.server_dir))
    return result


# ---------------------------------------------------------------- 종료 경로 (shared_sut.teardown·run_entry 훅)

HOOKS = {
    "shared_suffixes": (SHARED_SUFFIX,),           # 정확히 <base>_T<runId>dbj — 키가 없으면 공유 스키마 누수 검사가 조용히 꺼진다
    "leak_notice": "❌ 누수 검출 (이 run 의 잔존 자원 %d개 — 컨테이너는 정리했고 스키마는 삭제하지 않음):",
    "ok_message": lambda st: "  ✅ 누수 0 (label=bbtg.run=%s%s)"
                             % (st.run_id, (", 스키마 %s*" % schema_prefix(st.schema_base, st.run_id)) if st.dialect in ("mysql", "mariadb") else ", 컨테이너만"),
    "interrupt_notice": "⚠️  중단 — 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 스키마 DROP",
    "abort_notice": "❌ 예기치 않은 오류로 중단 (%s): %s — 중단 경로 정리(컨테이너·레지스트리 스키마) 후 exit 3",
}


def _check_adapter_flags(items) -> None:
    """--adapter LIB=ID: 형식 오류·등록되지 않은 id 면 exit 2 (spec §9)."""
    for item in items or []:
        lib, sep, aid = item.partition("=")
        cls = registry.by_id(aid.strip()) if sep else None
        if cls is None or cls.lib != lib.strip():
            print("❌ 등록되지 않은 --adapter %s (형식 LIB=ID, 등록 id: %s)" % (item, ", ".join(c.id for c in registry.ADAPTERS)))
            sys.exit(EXIT_USAGE)


def main(argv=None):
    a = parse_args(argv)
    project_dir = Path(a.project_dir).resolve()
    _check_adapter_flags(a.adapter)
    if a.run_id and not valid_run_id(a.run_id):
        fail("--run-id 는 영숫자 1~10자여야 합니다 (받은 값: %r)" % a.run_id)
    run_id = a.run_id or secrets.token_hex(3)

    def run_main_dispatch(st: State) -> int:
        if a.build_override or a.probe_startup:
            fail("--build-override/--probe-startup pre-step 은 아직 이 실행기에 구현되지 않았습니다")
        return run_main(a, project_dir, run_id, st)

    run_entry(run_main_dispatch, State(), HOOKS)


if __name__ == "__main__":
    main()
