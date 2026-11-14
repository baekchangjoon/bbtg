#!/usr/bin/env python3
"""브로커 무관 공유 SUT 수명주기 (3b spec §6.10 — run-listener-tests/cli.py 에서 옮겨 왔다, REQ-352).

run-listener-tests(3a)와 run-dbjob-tests(3b)가 함께 쓴다. 3a 는 같은 이름으로 다시 import 해 selftest 의 `rlt.<이름>` 접근과
가짜 docker(PATH) 방식이 그대로 동작한다. 브로커·리스너 고유 단계(LAG 경고, 토픽 사전 생성, 브로커 자원 정리·목록)는 실행기에 남고,
`teardown(st, hooks)`·`run_entry(main_fn, st, hooks)` 의 훅으로 끼어든다.

  · 입력 해석: option_key, merge_sut_args, compose_schedule_overrides, rewrite_db, parse_db_url, compose_config, service_env, literal, published_ports, host_port,
    port_open, load_json_artifact, schema_sys_props, ddl_files_for, db_exec_command
  · 실행 상태·출력: SharedState, fail, interrupt_once, run_cmd, container_state, logs_tail, diagnostic_lines, run_tests_interruptible, step
  · 공유 SUT: up_base_services, create_run_schema, start_shared, report_shared_exit, stop_shared, merge_coverage
  · 종료 경로: leak_scan_base, registered_schemas, teardown, exit_code, run_entry
"""
from __future__ import annotations
import json, re, signal, socket, subprocess, sys, urllib.parse
from pathlib import Path
from typing import NoReturn
from .coverage_tools import (
    redact_text, redact_sys_props, tail_lines, kill_process_group, drain_after_kill, run_step, run_exec_files, generate_report, print_summary,
    leak_check, EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK, DRAIN_TIMEOUT)
from .run_resources import (
    schema_prefix, show_databases_sql, filter_run_schemas, read_registry, mysql_command, drop_registered_schemas, merge_run_exec, _mysql,
    run_env, with_args, ENV_DB_ADMIN_PASSWORD)
from .startup_probe import append_registry

READY_GATE_MSG = "준비 게이트 시한 초과"          # E2E-L19 가 찾는 정본 문구 (REQ-232c)
LOG_TAIL = 80
EXIT_INTERRUPTED = 130
DIAG_PREFIX = "bbtg "                             # 지원 클래스(ListenerLauncher·RabbitProbe 등)의 진단 출력 접두어


# ---------------------------------------------------------------- 입력 해석

def option_key(arg: str):
    eq = arg.find("=") if arg else -1
    return arg[:eq + 1] if arg and arg.startswith("--") and eq > 2 else None


def merge_sut_args(base_args: list, maps: list, props) -> tuple:
    """공유 SUT 인자 = base_args + maps 의 shared_overrides[] 합집합 + --prop (3a REQ-231d 의 일반형).
    같은 키·같은 값은 1개만, 다른 값이면 먼저 나온 값을 쓰고 경고. --prop 은 같은 키를 대체한다(경고). Returns: (args, warnings)"""
    out, warns, by_key = [], [], {}

    def add(arg, origin, replace=False):
        key = option_key(arg)
        if key is None:
            if arg not in out:
                out.append(arg)
            return
        if key in by_key:
            prev = out[by_key[key]]
            if prev == arg:
                return
            if not replace:
                warns.append("공유 SUT 인자 충돌 %s: %s 유지, %s(%s) 무시" % (key, prev, arg, origin))
                return
            warns.append("공유 SUT 인자 %s 를 --prop 값으로 대체: %s → %s" % (key, prev, arg))
            out[by_key[key]] = arg
            return
        by_key[key] = len(out)
        out.append(arg)

    for arg in base_args:
        add(arg, "기본")
    for m in maps:
        for arg in m.get("shared_overrides") or []:
            add(str(arg), m.get("_stem") or m.get("name"))
    for p in props or []:
        add(p if p.startswith("--") else "--" + p, "--prop", replace=True)
    return out, warns


def compose_schedule_overrides(maps: list) -> tuple:
    """공유 SUT 의 외부화 스케줄 인자(3b spec §2.6·§3.2 합성 규칙, REQ-323f). maps 의 `shared_schedule_overrides[]`
    `{property, entry, disable_value, target_value}` 를 property 별로 모은다.

    1. 그 property 의 기록 중 `target_value` 가 있고 `entry` 가 이 run 의 공유 진입점(maps 의 name)이면 → `--<property>=<target_value>`
       (공유 대상의 자기 값이 다른 진입점의 비활성 값을 이긴다). 서로 다른 target_value 가 둘 이상이면 먼저 나온 값 + 경고.
    2. 그 밖은 `disable_value` 가 있으면 → `--<property>=<disable_value>`, 없으면 인자 없음.
    출력 순서는 property 첫 등장 순. Returns: (args, warnings)"""
    names = {m.get("name") for m in maps}
    order, records = [], {}
    for m in maps:
        for rec in m.get("shared_schedule_overrides") or []:
            prop = rec.get("property")
            if not prop:
                continue
            if prop not in records:
                order.append(prop)
                records[prop] = []
            records[prop].append(rec)
    args, warns = [], []
    for prop in order:
        recs = records[prop]
        owners = [r for r in recs if r.get("target_value") is not None and r.get("entry") in names]
        if owners:
            values = list(dict.fromkeys(r["target_value"] for r in owners))
            if len(values) > 1:
                warns.append("공유 SUT 스케줄 %s: 대상 값 충돌 %s — %s 사용" % (prop, values, values[0]))
            args.append("--%s=%s" % (prop, values[0]))
            continue
        disable = next((r.get("disable_value") for r in recs if r.get("disable_value") is not None), None)
        if disable is not None:
            args.append("--%s=%s" % (prop, disable))
    return args, warns


def rewrite_db(url: str, name: str) -> str:
    """JDBC URL 의 DB 명을 바꾸고 세션 TZ 를 UTC 로 고정 (Java TestSchema.rewriteDb 와 같은 규칙)."""
    new = re.sub(r"(jdbc:(?:mysql|mariadb)://[^/]+/)[^?]+", lambda mo: mo.group(1) + name, url or "", count=1)
    if "connectionTimeZone=" not in new and "timezone=" not in new:
        new += ("&" if "?" in new else "?") + "connectionTimeZone=UTC"
    return new


def parse_db_url(url: str):
    m = re.match(r"jdbc:(\w+)://[^/]+/([^?;/]+)", url or "")
    return (None, None) if not m else (("mariadb" if m.group(1) == "mariadb" else m.group(1)), m.group(2))


def compose_config(compose_path: Path, docker_cmd=("docker",), extra_files=(), profiles=()) -> dict:
    files = []
    for f in [compose_path] + list(extra_files):
        files += ["-f", str(f)]
    prof = [x for p in profiles for x in ("--profile", p)]          # 버전에 따라 빠질 수 있는 프로필 서비스를 확실히 모델에 넣는다 (4a I1)
    try:
        p = subprocess.run(list(docker_cmd) + ["compose"] + files + prof + ["config", "--no-interpolate", "--format", "json"],
                           capture_output=True, text=True, timeout=120)
        return json.loads(p.stdout) if p.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def service_env(cfg: dict, service: str) -> dict:
    env = ((cfg.get("services") or {}).get(service) or {}).get("environment") or {}
    if isinstance(env, list):
        env = dict(e.split("=", 1) if "=" in e else (e, "") for e in env)
    return env


def literal(value) -> str:
    return value if isinstance(value, str) and "${" not in value else ""


def published_ports(cfg: dict, service: str) -> dict:
    """{컨테이너 포트: 호스트 포트} (compose 정규화 모델의 long 문법)."""
    out = {}
    for p in ((cfg.get("services") or {}).get(service) or {}).get("ports") or []:
        if isinstance(p, dict) and p.get("published"):
            try:
                out[int(p.get("target"))] = int(str(p["published"]).split("-")[0])
            except (TypeError, ValueError):
                continue
    return out


def host_port(addr: str, default_port: int):
    addr = (addr or "").strip()
    if "://" in addr:
        u = urllib.parse.urlsplit(addr)
        return u.hostname or "localhost", u.port or default_port
    host, _, port = addr.rpartition(":")
    return (host or "localhost"), int(port) if port.isdigit() else default_port


def port_open(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def load_json_artifact(project_dir: Path, rel: str):
    """프로젝트 기준 JSON 산출물. 없으면 None, JSON 으로 못 읽으면 {"_invalid": True} (3a load_startup 의 일반형)."""
    f = project_dir / rel
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return {"_invalid": True}


def schema_sys_props(db_url, admin_user, admin_password, schema_base, ddl_files, ddl_strategy, registry, container_url, dialect, launcher_class) -> list:
    """2차 부록 A.2 의 test.schema.*·test.db.admin.*·test.scheduled.launcher-class (TestSchema·ListenerLauncher 가 쓴다).
    관리자 비밀번호는 argv 에 싣지 않는다(4c Ruling T12-c) — 호출자가 테스트 프로세스 env ENV_DB_ADMIN_PASSWORD 로 넘긴다(admin_env)."""
    return ["-Dtest.db.admin.url=%s" % db_url, "-Dtest.db.admin.user=%s" % admin_user,
            "-Dtest.schema.base=%s" % schema_base, "-Dtest.schema.ddl=%s" % ",".join(str(f) for f in ddl_files),
            "-Dtest.schema.ddl-strategy=%s" % (ddl_strategy or "files"), "-Dtest.schema.registry=%s" % registry,
            "-Dtest.schema.container-url=%s" % container_url, "-Dtest.schema.dialect=%s" % (dialect or "mysql"), "-Dtest.schema.grant=true",
            "-Dtest.scheduled.launcher-class=%s" % (launcher_class or "")]


def ddl_files_for(maps: list, project_dir: Path, cdir: Path) -> list:
    """run 스키마 DDL: batch-map isolation.ddl(프로젝트 기준), 없으면 init-db/*.sql. app_migration 이면 인프라 DDL 만."""
    iso = next(((m.get("isolation") or {}) for m in maps if (m.get("isolation") or {}).get("ddl")), {})
    files = [Path(f) if Path(f).is_absolute() else project_dir / f for f in iso.get("ddl") or []] or sorted((cdir / "init-db").glob("*.sql"))
    if iso.get("ddl_strategy") == "app_migration":
        from .startup_probe import is_infra_ddl
        files = [f for f in files if is_infra_ddl(f.name)]
    return files


def db_exec_command(base: list, dialect: str, admin_user: str, admin_password: str, db: str) -> list:
    """compose db 컨테이너에서 SQL 1개를 실행하는 argv (SQL 은 호출자가 마지막 인자 하나로 붙인다 — 정본, C6).
    mysql/mariadb: 2차 mysql_command + [db, -N, -B, -e], postgresql: psql -U … -d … -tA -c (`-tAc` 합친 형태는 쓰지 않는다)."""
    if dialect == "postgresql":
        return list(base) + ["exec", "-T", "db", "psql", "-U", admin_user, "-d", db, "-tA", "-c"]
    return mysql_command(base, admin_user, admin_password, dialect) + [db, "-N", "-B", "-e"]


# ---------------------------------------------------------------- 실행 상태·출력

class SharedState:
    """브로커 무관 실행 상태 (C19). 실행기는 상속해 고유 필드를 더한다 (3a State: precreated·mgmt·shared_maps)."""

    def __init__(self):
        self.base = None                # compose 기본 명령
        self.cwd = None
        self.run_id = ""
        self.registry = None            # schemas.txt
        self.resources = None           # resources.txt
        self.mysql_cmd = None
        self.dialect = None
        self.schema_base = ""
        self.services = set()
        self.owned = []                 # 실행기가 up 한 기반 서비스
        self.keep_infra = False
        self.shared = None              # {"name", "schema", "stopped", "dropped"}
        self.infra_ready = False        # 런타임 precheck 통과 → 누수 검사 대상
        self.interrupted = False
        self.timed_out = False
        self.aborted = False            # 예기치 않은 예외 → 중단 경로 정리 (D100)
        self.label_leaks = []
        self.leaks = []
        self.active = False             # 기반 서비스 단계 진입 — 이후 종료 경로는 컨테이너 정리·누수 검사를 거친다


def fail(msg: str, code: int = EXIT_PRECHECK) -> NoReturn:
    print("❌ %s" % redact_text(msg))
    sys.exit(code)


def interrupt_once(signum, frame):
    """SIGINT/SIGTERM → 이후 시그널을 무시하고 KeyboardInterrupt 로 finally teardown 을 거치게 한다 (2차 run-scheduled-job 과 같은 패턴)."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt()


def admin_env(admin_password, db_password="") -> dict:
    """테스트 JVM 에 넘길 비밀 env — 관리자(TestSchema.adminConnection 폴백, T12-c)·앱 DB 비밀번호(Db·SchemaDb 계열 폴백, T12-e). 빈 값은 빼고 {}."""
    from .run_resources import secret_env
    return secret_env(db_password, admin_password)


def run_cmd(cmd, cwd=None, timeout=300, input_text=None):
    """cmd 가 SecretArgv(mysql_command 등)면 그 비밀 env 를 subprocess env 로 넘긴다 (Ruling T12-a)."""
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout, input=input_text, env=run_env(cmd))


def container_state(name: str):
    """(status, exit_code, oom_killed) — inspect 실패면 (None, None, None)."""
    try:
        p = run_cmd(["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}", name], timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None, None, None
    parts = (p.stdout or "").split()
    if p.returncode != 0 or len(parts) < 3:
        return None, None, None
    return parts[0], parts[1], parts[2]


def logs_tail(name: str, n: int = LOG_TAIL) -> str:
    try:
        p = run_cmd(["docker", "logs", "--tail", str(n), name], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return redact_text(tail_lines((p.stdout or "") + (p.stderr or ""), n))


def diagnostic_lines(text: str, limit: int = 200) -> list:
    """테스트 출력에서 지원 클래스 진단 줄('bbtg ' 시작)만 (최대 limit 줄, 마지막 것 우선)."""
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.startswith(DIAG_PREFIX)]
    return lines[-limit:]


def run_tests_interruptible(cmd, cwd: Path, timeout: int, st: SharedState, echo=None, env=None):
    """테스트 프로세스를 새 세션으로 실행. 타임아웃·중단이면 프로세스 그룹을 먼저 죽인다 (REQ-237a 첫 단계).
    echo(line) 를 주면 stdout 을 줄 단위로 읽으며 그때그때 넘긴다(실시간 진행·진단 마커 관측, REQ-351c). 기본(None)은 3a 와 같은 communicate.
    env: 현재 환경에 더할 변수(관리자 비밀번호 등 비밀은 argv 대신 여기로, Ruling T12-c). None 이면 현재 환경 그대로.
    Returns: (rc, out, err, timed_out). KeyboardInterrupt 는 그룹 kill 뒤 다시 던진다."""
    import os
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
                            env={**os.environ, **env} if env else None)
    if echo is not None:
        return _run_echoing(proc, timeout, echo)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err, False
    except subprocess.TimeoutExpired:
        kill_process_group(proc)
        out, err = drain_after_kill(proc)
        return proc.returncode, out, err, True
    except KeyboardInterrupt:
        kill_process_group(proc)
        drain_after_kill(proc, 5)
        raise



def _run_echoing(proc, timeout: int, echo):
    """stdout 은 줄마다 echo + 수집, stderr 는 수집만(각각 스레드). 그룹 kill 뒤 파이프를 쥔 손자가 있어도 유계 시간에 끝낸다."""
    import threading
    out, err = [], []

    def pump(stream, sink, cb):
        try:
            for line in iter(stream.readline, ""):
                sink.append(line)
                if cb is not None:
                    try:
                        cb(line)
                    except Exception:                 # noqa: BLE001 — echo 실패가 테스트 실행을 막지 않게
                        pass
        except (ValueError, OSError):                 # 파이프가 닫힘
            pass

    threads = [threading.Thread(target=pump, args=(proc.stdout, out, echo), daemon=True),
               threading.Thread(target=pump, args=(proc.stderr, err, None), daemon=True)]
    for th in threads:
        th.start()

    def finish(join_timeout):
        for th in threads:
            th.join(join_timeout)
        return "".join(list(out)), "".join(list(err))      # 시한 안에 못 끝난 pump 가 append 중이어도 스냅샷을 잇는다
    try:
        proc.wait(timeout=timeout)
        o, e = finish(DRAIN_TIMEOUT)
        return proc.returncode, o, e, False
    except subprocess.TimeoutExpired:
        kill_process_group(proc)
        o, e = finish(DRAIN_TIMEOUT)
        return proc.returncode, o, e, True
    except KeyboardInterrupt:
        kill_process_group(proc)
        finish(5)
        raise

def step(label, fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except Exception as exc:                          # noqa: BLE001 — 앞 단계 실패가 뒤 단계를 막지 않게
        print("⚠️  정리 단계 실패(%s): %s" % (label, redact_text(str(exc))), file=sys.stderr)
        return None


# ---------------------------------------------------------------- 공유 SUT

def up_base_services(st: SharedState, present: list, label: str) -> None:
    """기반 서비스: 이미 떠 있으면 손대지 않고, 실행기가 up 한 것만 st.owned 에 기록한다 (종료 시 그것만 내린다).
    label 은 출력의 서비스 묶음 이름(3a: "기반 서비스")."""
    ps = run_cmd(st.base + ["ps", "--services", "--status", "running"], st.cwd, timeout=120)
    running = set((ps.stdout or "").split()) if ps.returncode == 0 else set()
    to_start = [s for s in present if s not in running]
    if to_start:
        st.owned = list(to_start)                                     # up 이 중간에 실패해도 정리 대상
        run_step(st.base + ["up", "-d", "--wait"] + to_start, st.cwd, "%s 기동(compose up --wait %s)" % (label, " ".join(to_start)))
    else:
        print("  %s %s 이미 기동 중 — 실행기가 내리지 않습니다" % (label, ", ".join(present)))


def create_run_schema(st: SharedState, schema: str, db_user: str, ddl_files: list) -> None:
    """run 스키마: 레지스트리 '+' → DROP/CREATE/GRANT → DDL 적용. 실패는 exit 3.
    db_user 는 GRANT 문자열 리터럴에 들어가므로 먼저 `[\\w.@-]+`(기동 프로브와 같은 규칙)로 검사한다 — 위반이면 아무것도 하지 않고 exit 3."""
    if not re.fullmatch(r"[\w.@-]+", db_user or ""):
        fail("앱 DB 사용자명이 없거나 허용되지 않는 문자가 있음: %r (허용 [\\w.@-]+)" % (db_user,))
    append_registry(st.registry, "+" + schema)                        # CREATE 보다 먼저 (REQ-130a 와 같은 규칙)
    p = _mysql(st.mysql_cmd, "DROP DATABASE IF EXISTS `%s`; CREATE DATABASE `%s`; GRANT ALL ON `%s`.* TO '%s'@'%%'"
               % (schema, schema, schema, db_user), st.cwd)
    if p.returncode != 0:
        fail("run 스키마 %s 생성 실패: %s" % (schema, (p.stderr or "").strip()[-300:]))
    for f in ddl_files:
        if not f.is_file():
            fail("DDL 파일 없음: %s" % f)
        q = subprocess.run(with_args(st.mysql_cmd, [schema]), cwd=str(st.cwd), capture_output=True, text=True, timeout=300,
                           input=f.read_text(encoding="utf-8"), env=run_env(st.mysql_cmd))
        if q.returncode != 0:
            fail("run 스키마 DDL 적용 실패(%s): %s" % (f.name, (q.stderr or "").strip()[-300:]))


def start_shared(st: SharedState, cmd: list) -> None:
    """공유 SUT `docker compose run -d` (명령은 비밀값 마스킹해 출력). 실패는 exit 3."""
    print("  공유 SUT: %s" % " ".join(redact_sys_props(cmd)))
    r = run_cmd(cmd, st.cwd, timeout=600)
    if r.returncode != 0:
        fail("공유 SUT 기동 실패 (rc=%d): %s" % (r.returncode, (r.stderr or r.stdout).strip()[-400:]))


def report_shared_exit(st: SharedState) -> None:
    """REQ-231c: 공유 SUT 가 테스트 중 종료됐으면 exit code·OOMKilled 를 보고 (컨테이너 제거 전)."""
    if not st.shared or st.shared.get("stopped") or st.shared.get("reported"):
        return
    st.shared["reported"] = True
    status, code, oom = container_state(st.shared["name"])
    if status and status != "running":
        st.shared["died"] = True                       # M1: 테스트가 green 이어도 실패로 본다 (run_entry 가 exit 1 로 올린다)
        print("❌ 공유 SUT 컨테이너 %s 가 테스트 중 종료됨: status=%s exit=%s OOMKilled=%s\n%s"
              % (st.shared["name"], status, code, oom, logs_tail(st.shared["name"])))


def stop_shared(st: SharedState, drop_schema: bool) -> None:
    """docker stop -t 10 → docker rm → (drop_schema 이면) run 스키마 DROP + 레지스트리 '-'. 중단 경로는 스키마를 레지스트리 DROP 단계에 맡긴다."""
    if not st.shared:
        return
    name = st.shared["name"]
    if not st.shared.get("stopped"):
        run_cmd(["docker", "stop", "-t", "10", name], timeout=120)
        run_cmd(["docker", "rm", "-f", name], timeout=120)
        st.shared["stopped"] = True
    if drop_schema and not st.shared.get("dropped") and st.shared.get("schema"):
        p = _mysql(st.mysql_cmd, "DROP DATABASE IF EXISTS `%s`" % st.shared["schema"], st.cwd)
        if p.returncode == 0:
            append_registry(st.registry, "-" + st.shared["schema"])
            st.shared["dropped"] = True
        else:
            print("⚠️  run 스키마 %s DROP 실패: %s" % (st.shared["schema"], redact_text((p.stderr or "").strip()[-200:])), file=sys.stderr)


def merge_coverage(st: SharedState, out_dir: Path, server_dir: Path, cli_jar, base_package: str, include_previous: bool, module=None, adapter=None) -> int:
    """이 run 의 exec(공유 SUT·폴백 인스턴스) → server-coverage.exec 머지 → 리포트. Returns: EXIT_OK / EXIT_TESTS.
    공유 SUT 는 호출 전에 내려 둔다 (dumponexit)."""
    dest = server_dir / "server-coverage.exec"
    server_dir.mkdir(parents=True, exist_ok=True)
    inputs = run_exec_files(out_dir, st.run_id)
    merged_ok, merge_msg = merge_run_exec(inputs, dest, cli_jar, include_previous=include_previous) if inputs else (False, "")
    if not inputs:
        print("❌ 머지할 exec 가 없습니다 (공유 SUT·폴백 인스턴스에 JAVA_TOOL_OPTIONS 주입 실패)")
        return EXIT_TESTS
    if not merged_ok:
        print("❌ %s — 커버리지 게이트를 통과로 보지 않습니다" % merge_msg)
        return EXIT_TESTS
    print("  %s" % merge_msg)
    summary_cov = generate_report(st.cwd, server_dir, cli_jar, base_package, module, adapter)   # 4d: 모듈 인지 (None 이면 지금 경로)
    if not summary_cov:
        print("❌ 커버리지 리포트 생성 실패 — 커버리지 게이트를 통과로 보지 않습니다")
        return EXIT_TESTS
    print_summary(summary_cov, base_package)
    return EXIT_OK


# ---------------------------------------------------------------- 종료 경로 (모든 exit 0/1/3/4/130 에서 같은 순서)

def registered_schemas(registry_path) -> set:
    """레지스트리 잔존 스키마 = 중단 경로 DROP 대상 (2차 read_registry 재노출 — 크래시 뒤 다음 정리에서도 같은 집합)."""
    return set(read_registry(registry_path))


def leak_scan_base(st: SharedState, shared_suffixes: tuple, show_databases=None) -> list:
    """REQ-236·353: 컨테이너(라벨 증거) + 스키마(레지스트리 ∪ SHOW DATABASES 중 tid 형식 ∪ 정확히 `<prefix><sfx>`, sfx ∈ shared_suffixes).
    삭제하지 않는다. show_databases: 테스트 주입용 callable() -> list[str] (None 이면 st.mysql_cmd 로 SHOW DATABASES)."""
    leaks = ["container:%s" % c for c in st.label_leaks]
    if st.registry is not None:
        schemas = set(read_registry(st.registry))
        if st.dialect in ("mysql", "mariadb"):
            rows = None
            if show_databases is not None:
                rows = [r.strip() for r in show_databases()]
            else:
                p = _mysql(st.mysql_cmd, show_databases_sql(st.schema_base, st.run_id), st.cwd)
                if p.returncode != 0:
                    leaks.append("check-error:SHOW DATABASES 실패 rc=%d %s" % (p.returncode, redact_text((p.stderr or "").strip()[-200:])))
                else:
                    rows = [r.strip() for r in p.stdout.splitlines()]
            if rows is not None:
                schemas |= set(filter_run_schemas(rows, st.schema_base, st.run_id))
                exact = {schema_prefix(st.schema_base, st.run_id) + sfx for sfx in shared_suffixes}
                schemas |= {r for r in rows if r in exact}
        leaks += ["schema:%s" % s for s in sorted(schemas)]
    return leaks


def _drop_registered(st: SharedState) -> None:
    if st.mysql_cmd is not None and st.registry is not None and st.dialect in ("mysql", "mariadb"):
        res = drop_registered_schemas(st.mysql_cmd, st.registry, st.cwd)
        print("⚠️  레지스트리 잔존 스키마 DROP %d건%s" % (len(res["dropped"]), (" (실패: %s)" % ", ".join(res["failed"])) if res["failed"] else ""),
              file=sys.stderr)


def teardown(st: SharedState, hooks: dict) -> None:
    """종료 경로. hooks(모두 선택): before_stop(st) — 정상 경로에서 공유 SUT 정지 전, interrupt_cleanup(st) — 중단 경로 자원 정리
    (그 뒤 레지스트리 스키마 DROP 은 여기서 한다), normal_cleanup(st) — 정상 경로 정리, extra_leaks(st) -> list — 누수 검사 추가분,
    ok_message(st) -> str — 누수 0 문구, shared_suffixes — leak_scan_base 의 공유 스키마 접미사, leak_notice — 누수 머리말(%d)."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)       # 정리 중 시그널이 정리를 끊지 않게
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if st.base is None or not st.active:
        return
    hooks = hooks or {}
    interrupted = st.interrupted or st.timed_out or st.aborted
    if st.shared:
        step("공유 SUT 종료 보고", report_shared_exit, st)
        if not interrupted and hooks.get("before_stop"):
            step("공유 SUT 정지 전 점검", hooks["before_stop"], st)
        step("공유 SUT 정지", stop_shared, st, not interrupted)
    st.label_leaks = step("라벨 컨테이너 정리", leak_check, st.run_id) or []
    if interrupted and st.label_leaks:
        print("⚠️  bbtg.run=%s 컨테이너 %d개 정리 (중단 경로)" % (st.run_id, len(st.label_leaks)), file=sys.stderr)
    if interrupted:
        if hooks.get("interrupt_cleanup"):
            step("중단 경로 자원 정리", hooks["interrupt_cleanup"], st)
        step("중단 경로 레지스트리 스키마 DROP", _drop_registered, st)
        st.label_leaks = []
    else:
        if hooks.get("normal_cleanup"):
            step("정상 경로 정리", hooks["normal_cleanup"], st)
        if st.infra_ready:
            extra = hooks.get("extra_leaks")
            st.leaks = step("누수 검사", lambda: leak_scan_base(st, tuple(hooks.get("shared_suffixes") or ())) + (list(extra(st)) if extra else [])) or []
            if st.leaks:
                notice = hooks.get("leak_notice") or "❌ 누수 검출 (이 run 의 잔존 자원 %d개 — 컨테이너는 정리했고 스키마는 삭제하지 않음):"
                print(notice % len(st.leaks))
                for x in st.leaks:
                    print("     %s" % x)
            elif hooks.get("ok_message"):
                print(hooks["ok_message"](st))
            else:
                print("  ✅ 누수 0 (label=bbtg.run=%s, 스키마 %s*)" % (st.run_id, schema_prefix(st.schema_base, st.run_id)))
    if st.owned and not st.keep_infra:
        step("기반 서비스 정리", run_cmd, st.base + ["rm", "-s", "-f", "-v"] + st.owned, st.cwd, 300)
        print("  실행기가 띄운 기반 서비스 정리: %s" % ", ".join(st.owned))


def exit_code(rc: int, interrupted: bool, died: bool, leaks: bool) -> int:
    """종료 코드 매핑: 130 > 3·1(먼저 정해진 값) > 4. 공유 SUT 가 테스트 중 죽었으면 0 → 1."""
    if interrupted:
        return EXIT_INTERRUPTED
    if died and rc == EXIT_OK:
        rc = EXIT_TESTS
    if leaks and rc == EXIT_OK:
        return EXIT_LEAK
    return rc


def run_entry(main_fn, st: SharedState, hooks: dict) -> NoReturn:
    """main_fn(st) -> int 를 시그널 핸들러·try/except/finally 로 감싸 실행하고 teardown(st, hooks) 뒤 exit_code 로 끝낸다.
    인자 파싱·run_id 검증·pre-step 분기는 호출자가 하고 클로저로 main_fn 에 넘긴다.
    hooks 추가 키: interrupt_notice(중단 안내), abort_notice(예외 안내, %s 2개 = 예외 타입·메시지)."""
    hooks = hooks or {}
    signal.signal(signal.SIGINT, interrupt_once)
    signal.signal(signal.SIGTERM, interrupt_once)
    rc = EXIT_OK
    try:
        rc = main_fn(st)
    except KeyboardInterrupt:
        st.interrupted = True
        print("\n" + (hooks.get("interrupt_notice") or "⚠️  중단 — 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 스키마 DROP"), file=sys.stderr)
    except SystemExit as exc:
        rc = exc.code if isinstance(exc.code, int) else (EXIT_OK if exc.code is None else EXIT_TESTS)
    except Exception as exc:                             # noqa: BLE001 — D100: 예기치 않은 예외(예: 게이트 호출 TimeoutExpired)도 정리 후 exit 3
        st.aborted = True
        rc = EXIT_PRECHECK
        print((hooks.get("abort_notice") or "❌ 예기치 않은 오류로 중단 (%s): %s — 중단 경로 정리(컨테이너·레지스트리 스키마) 후 exit 3")
              % (type(exc).__name__, redact_text(str(exc))[-1500:]))
    finally:
        teardown(st, hooks)
    died = bool(st.shared and st.shared.get("died"))
    if not st.interrupted and died and rc == EXIT_OK:
        print("❌ 공유 SUT 가 테스트 중 종료됐습니다 — 테스트 결과와 무관하게 실패(exit 1)로 봅니다")
    sys.exit(exit_code(rc, st.interrupted, died, bool(st.leaks)))
