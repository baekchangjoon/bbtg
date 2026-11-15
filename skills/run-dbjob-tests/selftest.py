#!/usr/bin/env python3
"""run-dbjob-tests 셀프테스트 (가짜 docker·가짜 테스트 — 실제 컨테이너를 띄우지 않는다).

batch-map 은 커밋된 사본(skills/plan-tests/selftest_support/dbjob/*.json — 픽스처 tests/springboot-dbjob 의 inspect-batch 결과)을 쓴다(C16).
가짜 어댑터 케이스(REQ-305b·c)는 같은 프로세스에서 `cli.main([...])` 을 부른다(사전 점검 #20 — 서브프로세스에는 레지스트리 주입이 보이지 않는다).
"""
from __future__ import annotations
import collections, contextlib, copy, importlib.util, io, json, os, shlex, shutil, signal, subprocess, sys, tempfile, time
from pathlib import Path

_SKILL = Path(__file__).resolve().parent
_REPO = _SKILL.parent.parent
sys.path.insert(0, str(_REPO / "skills"))
sys.path.insert(0, str(_REPO / "skills/common_lib/selftest_support/fake_dbjob"))
_results, _skips = [], []
def check(name, actual, expected): _results.append((name, actual == expected, actual, expected))
def skip(name, reason): _skips.append((name, reason))
import fake_v1                                               # noqa: E402
from common_lib.dbjob_adapters import registry               # noqa: E402
from common_lib import shared_sut, coverage_tools, run_resources   # noqa: E402
from common_lib.startup_probe import ProbeError   # noqa: E402
_spec = importlib.util.spec_from_file_location("rdt_cli", _SKILL / "cli.py"); rdt = importlib.util.module_from_spec(_spec); sys.modules["rdt_cli"] = rdt
_spec.loader.exec_module(rdt)

SUPPORT = _SKILL / "selftest_support"
_TMP = Path(tempfile.mkdtemp(prefix="rdt-selftest-"))

# ---------------------------------------------------------------- 가짜 docker (PATH 앞에 둔다 — 실제 docker 호출 금지, 같은 프로세스 호출 포함)
_BIN = _TMP / "bin"; _BIN.mkdir()
(_BIN / "docker").write_text("#!/bin/sh\nexec %s %s \"$@\"\n" % (shlex.quote(sys.executable), shlex.quote(str(SUPPORT / "fake_docker.py"))), encoding="utf-8")
(_BIN / "docker").chmod(0o755)
if not os.access(_BIN / "docker", os.X_OK):
    print("❌ 가짜 docker 실행 권한 없음 — 실제 docker 호출을 막기 위해 중단"); sys.exit(1)
os.environ["PATH"] = str(_BIN) + os.pathsep + os.environ["PATH"]

# ---------------------------------------------------------------- 입력: 커밋된 batch-map 사본·프로브 결과
_BM_SRC = _REPO / "skills/plan-tests/selftest_support/dbjob"
def _bm(stem):
    return json.loads((_BM_SRC / (stem + ".json")).read_text(encoding="utf-8"))
NOTIFY, PURGE, MAIL, SETTLE = (_bm(s) for s in ("dbscheduler-notify-user", "dbscheduler-purge-expired", "dbscheduler-send-mail", "jobrunr-settle-daily"))
SUFFIX = "DbJobBlackBoxTest"
NOTIFY_T, PURGE_T, MAIL_T, SETTLE_T = (m["pascal_name"] + SUFFIX for m in (NOTIFY, PURGE, MAIL, SETTLE))
STARTUP = json.loads((_REPO / "tests/springboot-dbjob/.bbtg-fixture/dbjob-startup.json").read_text(encoding="utf-8"))
LOADER = "org.springframework.boot.loader.launch.PropertiesLauncher"
DB_URL = "jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC"
PG_URL = "jdbc:postgresql://localhost:15432/dbjobdb"
RUN = "ab12"
DBJ = "dbjobdb_T%sdbj" % RUN
TEST_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(str(SUPPORT / "fake_tests.py")))
GREEN_RULES = [["table_name = 'scheduled_tasks'", "1\n"],
               ["SELECT task_name FROM scheduled_tasks WHERE task_instance", "purge-expired\npartner-sync\n"],
               ["SELECT COUNT(*) FROM scheduled_tasks", "0\n"],
               ["SELECT picked", "0\tNULL\tNULL\t0\n"]]


def _services(db="mysql", dbjob=True, isolated=True):
    url = "jdbc:mysql://db:3306/dbjobdb?connectionTimeZone=UTC" if db == "mysql" else "jdbc:postgresql://db:5432/dbjobdb?options=-c%20TimeZone=UTC"
    env = {"TZ": "UTC", "JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}", "SPRING_DATASOURCE_URL": url,
           "SPRING_DATASOURCE_USERNAME": "dbjob_user", "SPRING_DATASOURCE_PASSWORD": "dbjob_pass"}
    s = {"db": {"image": "mysql:8.0", "environment": {"MYSQL_ROOT_PASSWORD": "root_pass"}} if db == "mysql" else
         {"image": "postgres:16", "environment": {"POSTGRES_PASSWORD": "pg_pass"}},
         "wiremock": {"image": "wiremock/wiremock:3.5.4"}}
    if dbjob:
        s["dbjob"] = {"profiles": ["dbjob"], "environment": env, "entrypoint": ["java", "-jar", "/app/app.jar"]}
    if isolated:
        s["dbjob-isolated"] = {"profiles": ["dbjob"], "environment": env, "volumes": [{"type": "bind", "source": "./bbtg-override", "target": "/bbtg"}],
                               "entrypoint": ["java", "-cp", "/app/app.jar", "-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib", LOADER]}
    return s


def _proj(maps=(NOTIFY, PURGE, MAIL, SETTLE), services=None, override=True, startup=STARTUP, test_env=None):
    d = Path(tempfile.mkdtemp(prefix="rdt-proj-", dir=_TMP)).resolve()
    (d / "docker" / "init-db").mkdir(parents=True)
    (d / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (d / "docker" / "init-db" / "00-init-schema.sql").write_text("CREATE TABLE MAIL_LOG (id VARCHAR(40));\n", encoding="utf-8")
    (d / "docker" / "init-db" / "04-dbscheduler-mysql.sql").write_text("-- infra ddl\n", encoding="utf-8")
    bm = d / ".bbtg" / "artifacts" / "batch-map"; bm.mkdir(parents=True)
    for m in maps:
        (bm / (m["file_stem"] + ".json")).write_text(json.dumps(m), encoding="utf-8")
    (bm / "settle-daily-sched.json").write_text(json.dumps({"kind": "scheduled_method", "name": "x.Y#z"}), encoding="utf-8")   # 다른 kind 는 무시
    if override:
        (d / "docker" / "bbtg-override").mkdir()
        (d / "docker" / "bbtg-override" / "override.jar").write_bytes(b"PK")
    env_dir = d / ".bbtg/artifacts/test-env"; env_dir.mkdir(parents=True)
    if startup is not None:
        (env_dir / "dbjob-startup.json").write_text(startup if isinstance(startup, str) else json.dumps(startup), encoding="utf-8")
    if test_env is not None:
        (env_dir / "dbjob-app.json").write_text(json.dumps(test_env), encoding="utf-8")
    (d / "pom.xml").write_text("<project><properties><java.version>17</java.version></properties></project>\n", encoding="utf-8")
    (d / "compose.json").write_text(json.dumps({"name": "p", "services": services if services is not None else _services()}), encoding="utf-8")
    return d


_FAKE_KEYS = ("FAKE_SQL_RULES", "FAKE_DOCKER_PS", "FAKE_TESTS_MODE", "FAKE_COMPOSE_RUNNING", "FAKE_INSPECT", "FAKE_INSPECT_AFTER", "FAKE_LOGS",
              "FAKE_TESTS_ARGV", "FAKE_TESTS_MARKER", "FAKE_REGISTRY", "FAKE_COMPOSE_JSON", "FAKE_DOCKER_LOG", "FAKE_STATE_DIR")


def _env(proj, rules=GREEN_RULES, run=RUN, **extra):
    env = {k: v for k, v in os.environ.items() if k not in _FAKE_KEYS}
    env.update(FAKE_COMPOSE_JSON=str(proj / "compose.json"), FAKE_DOCKER_LOG=str(proj / "docker.log"), FAKE_STATE_DIR=str(proj),
               FAKE_REGISTRY=str(proj / ".bbtg/artifacts/batch-runs" / run / "schemas.txt"), FAKE_SQL_RULES=json.dumps(rules))
    env.update({k: str(v) for k, v in extra.items()})
    return env


def _args(classes=NOTIFY_T, run_id=RUN, db_url=DB_URL, admin="root", project="p"):
    return ["--project-name", project, "--run-id", run_id, "--db-url", db_url, "--db-admin-user", admin, "--db-admin-password", "hunter2",
            "--no-coverage", "--skip-package", "--test-classes", classes, "--test-cmd", TEST_CMD, "--ready-poll-seconds", "0.05"]


Result = collections.namedtuple("Result", "rc out argv_log proj")


def _log(proj):
    p = proj / "docker.log"
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()] if p.exists() else []


def _cli(proj, args, rules=GREEN_RULES, timeout=90, **extra):
    r = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(proj), "--docker-compose", "docker/docker-compose.yml"] + list(args),
                       capture_output=True, text=True, env=_env(proj, rules, **extra), timeout=timeout)
    return Result(r.returncode, r.stdout + r.stderr, _log(proj), proj)


def _signalled(proj, args, sig, rules=GREEN_RULES, **extra):
    """테스트 JVM(가짜)이 마커를 만든 뒤 실행기에 시그널을 보낸다 (3a REQ-237a 와 같은 방식)."""
    marker = proj / "hang.marker"
    proc = subprocess.Popen([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(proj), "--docker-compose", "docker/docker-compose.yml"] + list(args),
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            env=_env(proj, rules, FAKE_TESTS_MODE="hang", FAKE_TESTS_MARKER=str(marker), **extra))
    for _ in range(600):
        if marker.exists() or proc.poll() is not None:
            break
        time.sleep(0.05)
    time.sleep(0.2)
    proc.send_signal(sig)
    try:
        o, e = proc.communicate(timeout=60)
    except subprocess.TimeoutExpired:
        proc.kill(); o, e = proc.communicate()
    return Result(proc.returncode, o + e, _log(proj), proj)


def _joined(entry):
    return " ".join(str(x) for x in entry)


def _idx(log, needle, start=0):
    return next((i for i, e in enumerate(log) if i >= start and needle in _joined(e)), -1)


def _variant(m, **kw):
    out = copy.deepcopy(m)
    for k, v in kw.items():
        if k == "isolation":
            out["isolation"].update(v)
        else:
            out[k] = v
    return out


# ---------------------------------------------------------------- 시나리오 (FAKE_SCENARIO 대신 이름 → 프로젝트·인자·환경 구성)
NOTIFY_PG = _variant(NOTIFY, isolation={"mode": "serialized", "run_schema": False, "db": "postgresql", "iso_ok": False})
PURGE_SER = _variant(PURGE, isolation={"mode": "serialized"})
SETTLE_SER = _variant(SETTLE, isolation={"mode": "serialized"}, coexisting=[c for c in SETTLE["coexisting"] if c["lib"] == "jobrunr"])
FAKE_MAP = json.loads((_REPO / "skills/generate-dbjob-tests/selftest_support/fake_batch_map/fake-onetime.json").read_text(encoding="utf-8"))
FAKE_MAP["isolation"] = {"mode": "shared_correlated", "run_schema": True}
FAKE_MAP["trigger"].update(path="db", mode="insert")
FAKE_MAP["data"]["encoding"] = "void"
FAKE_T = FAKE_MAP["pascal_name"] + SUFFIX
FAKE_STARTUP = dict(STARTUP, libs={"fakesched": {"version": "1.0.0", "adapter": "fake_v1", "nudge_ok": True}})
DIED_LOGS = "Started DbJobApp in 3.1 seconds (process running for 4.0)\nboom password=hunter2\nOutOfMemoryError: Java heap space"


def _scenario(name):
    if name == "green":
        p = _proj(); return _cli(p, _args(), FAKE_TESTS_ARGV=str(p / "argv.json"))
    if name == "fail+leak":
        p = _proj(); return _cli(p, _args(), FAKE_TESTS_MODE="fail", FAKE_DOCKER_PS="deadbeef\n")
    if name == "leak":
        p = _proj()
        return _cli(p, _args(), GREEN_RULES + [["SHOW DATABASES", "%s\ndbjobdb_T%sAAAA0001\ndbjobdb_Tab123dbj\ndbjobdb_T%sdbjx\n" % (DBJ, RUN, RUN)]],
                    FAKE_DOCKER_PS="deadbeef\n")
    if name == "sigint+leak":
        p = _proj(); return _signalled(p, _args(), signal.SIGINT, FAKE_DOCKER_PS="deadbeef\n")
    if name == "sigterm":
        p = _proj(); return _signalled(p, _args(), signal.SIGTERM)
    if name == "died+green":
        p = _proj(); return _cli(p, _args(), FAKE_INSPECT_AFTER="exited 137 true", FAKE_LOGS=DIED_LOGS)
    if name == "died+precheck":
        p = _proj(); return _cli(p, _args(), FAKE_INSPECT="exited 1 false", FAKE_LOGS=DIED_LOGS)
    if name == "no-startup":
        p = _proj(startup=None); return _cli(p, _args())
    if name == "bad-startup":
        p = _proj(startup="{not json"); return _cli(p, _args())
    if name == "partial-startup":
        p = _proj(startup={"startup_seconds": 3.0, "libs": {}}); return _cli(p, _args())
    if name == "gate-timeout":
        p = _proj()
        return _cli(p, _args() + ["--ready-timeout", "1"], [["table_name = 'scheduled_tasks'", ""], ["SELECT task_name FROM scheduled_tasks", "partner-sync\n"],
                                                          ["SELECT COUNT(*) FROM scheduled_tasks", "2\n"]])
    if name == "jobrunr-only-gate-timeout":
        p = _proj(maps=(SETTLE_SER,)); return _cli(p, _args(classes=SETTLE_T) + ["--ready-timeout", "1"], [])
    if name == "picked":
        p = _proj(maps=(PURGE_SER, NOTIFY))
        return _cli(p, _args(classes=PURGE_T) + ["--ready-timeout", "1"], [["SELECT picked", "1\tNULL\tNULL\t0\n"]] + GREEN_RULES)
    if name == "pg":
        p = _proj(maps=(NOTIFY_PG,), services=_services(db="pg", isolated=False))
        return _cli(p, _args(db_url=PG_URL, admin="postgres", project="bbtgproj"), FAKE_TESTS_ARGV=str(p / "argv.json"))
    if name == "pg-notables":
        p = _proj(maps=(NOTIFY_PG,), services=_services(db="pg", isolated=False))
        return _cli(p, _args(db_url=PG_URL, admin="postgres", project="bbtgproj"), [["table_name = 'scheduled_tasks'", ""]])
    if name == "pg-dry-run":
        p = _proj(maps=(NOTIFY_PG,), services=_services(db="pg", isolated=False))
        return _cli(p, _args(db_url=PG_URL, admin="postgres", project="bbtgproj") + ["--dry-run"])
    if name in ("pg-perlib-auto", "pg-perlib-files"):
        strategy = "library_auto" if name.endswith("auto") else "files"
        p = _proj(maps=(NOTIFY_PG,), services=_services(db="pg", isolated=False),
                  test_env={"dbjob": {"present": True, "libs": [{"lib": "dbscheduler"}], "ddl": {"per_lib": {"dbscheduler": strategy}}}})
        return _cli(p, _args(db_url=PG_URL, admin="postgres", project="bbtgproj") + ["--ready-timeout", "1"], [["table_name = 'scheduled_tasks'", ""]])
    if name == "pg-isolated":
        p = _proj(maps=(NOTIFY_PG, PURGE), services=_services(db="pg", isolated=False))
        return _cli(p, _args(classes=PURGE_T, db_url=PG_URL, admin="postgres", project="bbtgproj"))
    if name == "schema-denied":
        p = _proj(); return _cli(p, _args(), [["bbtg_precheck", {"rc": 1, "err": "ERROR 1044 (42000): Access denied for user 'root'"}]] + GREEN_RULES)
    if name == "no-shared":
        p = _proj(); return _cli(p, _args() + ["--no-shared"])
    if name == "zero":
        p = _proj(); return _cli(p, _args(), FAKE_TESTS_MODE="zero")
    if name == "no-batchmap":
        p = _proj(maps=()); return _cli(p, _args())
    if name == "no-dbjob-service":
        p = _proj(services=_services(dbjob=False)); return _cli(p, _args())
    if name == "inject-no-override":
        p = _proj(override=False); return _cli(p, _args(classes=MAIL_T))
    if name == "inject-no-isolated-service":
        p = _proj(services=_services(isolated=False)); return _cli(p, _args(classes=MAIL_T))
    if name == "unsupported":
        p = _proj(maps=(_variant(NOTIFY, generation="unsupported", generation_reasons=["coexisting_conflict: 동거 잡 x"]),)); return _cli(p, _args())
    if name == "version-mismatch":
        st = copy.deepcopy(STARTUP); st["libs"]["dbscheduler"]["version"] = "16.11.0"
        p = _proj(startup=st); return _cli(p, _args())
    if name == "no-adapter-env":
        p = _proj(test_env={"dbjob": {"present": True, "libs": [], "warnings": ["db-scheduler 9.0 어댑터 없음"]}}); return _cli(p, _args())
    if name == "unknown-adapter":
        p = _proj(maps=(_variant(NOTIFY, adapter="nope_v0"),)); return _cli(p, _args())
    if name == "sched-compose":
        sync = _variant(PURGE, name="dbscheduler:sync", file_stem="dbscheduler-sync", pascal_name="DbschedulerSync", isolation={"mode": "serialized"},
                        shared_schedule_overrides=[{"property": "app.dbs.sync-schedule", "entry": "dbscheduler:sync", "disable_value": "-", "target_value": "FIXED_DELAY|86400s"},
                                                   {"property": "app.dbs.other-schedule", "entry": "dbscheduler:other", "disable_value": "-", "target_value": None},
                                                   {"property": "app.jobs.settle-cron", "entry": "jobrunr:settle-daily", "disable_value": "-", "target_value": None}])
        other = _variant(PURGE, name="dbscheduler:other", file_stem="dbscheduler-other", pascal_name="DbschedulerOther", isolation={"mode": "serialized"},
                         shared_schedule_overrides=[{"property": "app.dbs.sync-schedule", "entry": "dbscheduler:sync", "disable_value": "-", "target_value": None},
                                                    {"property": "app.dbs.other-schedule", "entry": "dbscheduler:other", "disable_value": "-", "target_value": "FIXED_DELAY|86400s"},
                                                    {"property": "app.jobs.settle-cron", "entry": "jobrunr:settle-daily", "disable_value": "-", "target_value": None}])
        iso = _variant(PURGE, shared_schedule_overrides=[{"property": "app.dbs.sync-schedule", "entry": "dbscheduler:sync", "disable_value": "-", "target_value": None},
                                                         {"property": "app.dbs.other-schedule", "entry": "dbscheduler:other", "disable_value": "-", "target_value": None}])
        p = _proj(maps=(sync, other, iso))
        return _cli(p, _args(classes="DbschedulerSync%s,DbschedulerOther%s,%s" % (SUFFIX, SUFFIX, PURGE_T)) + ["--dry-run"])
    if name == "dry-run":
        p = _proj(); return _cli(p, _args() + ["--dry-run", "--prop", "app.extra=1"])
    if name == "fake-dry-run":
        p = _proj(maps=(FAKE_MAP,), startup=FAKE_STARTUP)
        rc, out = _rdt_inproc(p, "--project-dir", str(p), "--docker-compose", "docker/docker-compose.yml", *(_args(classes=FAKE_T) + ["--dry-run"]))
        return Result(rc, out, _log(p), p)
    if name == "fake-unregistered":
        p = _proj(maps=(FAKE_MAP,), startup=FAKE_STARTUP); return _cli(p, _args(classes=FAKE_T) + ["--dry-run"])
    if name == "abort":
        p = _proj()
        orig = rdt.gate_pending
        rdt.gate_pending = lambda *a, **k: (_ for _ in ()).throw(ValueError("게이트 조회 중 예기치 않은 오류"))
        try:
            rc, out = _rdt_inproc(p, "--project-dir", str(p), "--docker-compose", "docker/docker-compose.yml", *_args())
        finally:
            rdt.gate_pending = orig
        return Result(rc, out, _log(p), p)
    raise KeyError(name)


_CACHE = {}
def _run_scenario(name) -> Result:
    if name not in _CACHE:
        _CACHE[name] = _scenario(name)
    return _CACHE[name]


# ---------------------------------------------------------------- 같은 프로세스 호출 (가짜 어댑터, #20)
@contextlib.contextmanager
def _registered(cls):
    registry.register(cls)
    try:
        yield
    finally:
        registry.unregister(cls.id)


def _rdt_inproc(proj, *args):
    """cli.main 을 같은 프로세스에서 호출 (가짜 docker 환경변수 설정, 종료 후 시그널 처리기 복원 — teardown 이 SIG_IGN 으로 둔다)."""
    saved = dict(os.environ)
    os.environ.update(_env(proj))
    out = io.StringIO()
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                rdt.main(list(args)); rc = 0
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 0
    finally:
        os.environ.clear(); os.environ.update(saved)
        signal.signal(signal.SIGINT, signal.default_int_handler)
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
    return rc, out.getvalue()


# ---------------------------------------------------------------- 추출 헬퍼
def _registry_before_create(r):
    return any(e[0] == "REGISTRY-AT-CREATE" and ("+" + DBJ) in e[1] for e in r.argv_log) and any("CREATE DATABASE `%s`" % DBJ in _joined(e) for e in r.argv_log)


def _shared_cmd(r, name="bbtg-%s-dbjob" % RUN):
    for e in r.argv_log:
        if e[0] == "docker" and "run" in e and name in e and "-d" in e:
            return e[e.index("run"):]
    for line in r.out.splitlines():                       # --dry-run: 출력의 "공유 SUT: <명령>" 줄 (인자에 공백 없음)
        if line.strip().startswith("공유 SUT: ") and name in line:
            argv = line.strip()[len("공유 SUT: "):].split()
            return argv[argv.index("run"):]
    return []


def _gate_missing(r):
    for line in r.out.splitlines():
        if shared_sut.READY_GATE_MSG in line and "미준비 " in line:
            return [x.strip() for x in line.split("미준비 ", 1)[1].split(", ")]
    return None


def _psql_argv(r):
    return next((e for e in r.argv_log if e[0] == "docker" and "psql" in e and str(e[-1]).startswith("SELECT 1 FROM information_schema.tables")), None)


def _test_props(r):
    p = r.proj / "argv.json"
    if not p.exists():
        return {}
    return {a[2:].split("=", 1)[0]: a.split("=", 1)[1] for a in json.loads(p.read_text(encoding="utf-8")) if a.startswith("-D") and "=" in a}


def _seq(counts, deadline_after=None):
    """(park, count, now, deadline, sleep) — count 는 counts 를 차례로 돌려주고 "E" 면 RuntimeError, now 는 deadline_after 회 뒤 deadline 을 넘는다."""
    state = {"i": 0, "now": 0}

    def park():
        pass

    def count():
        v = counts[min(state["i"], len(counts) - 1)]
        state["i"] += 1
        if v == "E":
            raise RuntimeError("fake SQL error")
        return v

    def now():
        state["now"] += 1
        return 100.0 if deadline_after is not None and state["now"] > deadline_after else 0.0

    return park, count, now, 10.0, (lambda _s: None)


def _park_timeout_message(seq):
    try:
        rdt.park_until_converged(*seq)
    except rdt.ParkTimeout as exc:
        return exc.item
    return None


# ================================================================ 순수 함수
check("REQ-334c: Python park 수렴 [1,0,1,0,0] → 5", rdt.park_until_converged(*_seq([1, 0, 1, 0, 0])), 5)
check("REQ-334c2: Python SQL 오류 [0,E,0,0] → 4", rdt.park_until_converged(*_seq([0, "E", 0, 0])), 4)
check("REQ-334d: 시한 초과 park:<n>", _park_timeout_message(_seq([1, 1, 1], deadline_after=2)), "park:1")
check("REQ-344f: 공유 매핑(사본 없음, #3) — 종료는 shared_sut.run_entry 가 shared_sut.exit_code 로 정하고 cli 는 자체 매핑이 없다",
      (rdt.run_entry is shared_sut.run_entry, "def exit_code" in (_SKILL / "cli.py").read_text(encoding="utf-8"), hasattr(rdt, "exit_code")),
      (True, False, False))
check("REQ-350a: HOOKS shared_suffixes == ('dbj',) (키 누락이면 공유 스키마 정확 일치 누수 검사가 조용히 꺼진다)", rdt.HOOKS.get("shared_suffixes"), ("dbj",))
check("REQ-344f: 같은 입력에서 run-listener-tests 와 같은 종료 코드 (130>3·1>4, 사망 0→1)",
      [shared_sut.exit_code(*x) for x in ((0, True, False, True), (1, False, False, True), (0, False, True, False), (3, False, True, False), (0, False, False, True))],
      [130, 1, 1, 3, 4])
check("공유 SUT 기동 인자 picked 해석: 0/1/t/f/true/false 모두 받음", [rdt.truthy(v) for v in ("0", "1", "t", "f", "true", "false", "TRUE", "x")],
      [False, True, True, False, True, False, True, None])
check("bind: ? 자리에 따옴표 리터럴(' 이중화), 따옴표 안 ? 는 그대로", rdt.bind({"sql": "SELECT '?' FROM t WHERE a = ? AND b IN (?,?)", "params": [
      {"type": "string", "value": "$name"}, {"type": "string", "value": "x'y"}, {"type": "string", "value": "z"}]}, {"name": "n1"}),
      "SELECT '?' FROM t WHERE a = 'n1' AND b IN ('x''y','z')")
def _exc(fn):
    try:
        fn()
    except Exception as exc:                                  # noqa: BLE001
        return type(exc).__name__
    return None
check("bind: 인자 수 불일치·역슬래시·미지정 $값은 ValueError (fail-closed)",
      [_exc(lambda: rdt.bind({"sql": "a = ?", "params": []}, {})), _exc(lambda: rdt.bind({"sql": "a = ?", "params": [{"type": "string", "value": "a\\b"}]}, {})),
       _exc(lambda: rdt.bind({"sql": "a = ?", "params": [{"type": "string", "value": "$nope"}]}, {}))], ["ValueError", "ValueError", "ValueError"])
_EXEC = _TMP / "exec"; _EXEC.mkdir()
(_EXEC / ("batch-T%sDBJS0000.exec" % RUN)).write_bytes(b"x"); (_EXEC / "batch-TzzDBJS0000.exec").write_bytes(b"x")
check("REQ-346e: 공유 SUT exec 이름 batch-T<runId>DBJS0000.exec 이 이 run 의 머지 대상", (
      rdt.shared_jacoco("-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec", RUN),
      [p.name for p in coverage_tools.run_exec_files(_EXEC, RUN)]),
      ("-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-T%sDBJS0000.exec" % RUN, ["batch-T%sDBJS0000.exec" % RUN]))
_sel, _um = rdt.select_maps([NOTIFY, PURGE, MAIL, SETTLE], MAIL_T + "Copy1," + NOTIFY_T)
check("select_maps: 접미사 DbJobBlackBoxTest(Copy 변형 포함), 미대응 클래스면 지원 batch-map 전체",
      ([m["name"] for m in _sel], _um, rdt.select_maps([NOTIFY, PURGE], "HeartbeatFirstRunDiagnosticTest")[1], len(rdt.select_maps([NOTIFY, PURGE], "")[0])),
      (["dbscheduler:send-mail", "dbscheduler:notify-user"], [], ["HeartbeatFirstRunDiagnosticTest"], 2))
check("모드 필터: shared/isolated/inject", ([m["name"] for m in rdt.shared_maps_of([NOTIFY, PURGE, MAIL, SETTLE])], [m["name"] for m in rdt.isolated_maps_of([NOTIFY, PURGE, MAIL])],
      [m["name"] for m in rdt.inject_maps_of([NOTIFY, PURGE, MAIL])], rdt.mode_of({})),
      (["dbscheduler:notify-user"], ["dbscheduler:purge-expired", "dbscheduler:send-mail"], ["dbscheduler:send-mail"], "serialized"))
check("dbjob_sys_props: spec §6.5 6. 의 test.dbjob.* 7종", [p.split("=")[0] for p in rdt.dbjob_sys_props(Path("/bm"), "jdbc:x", "c", 18, LOADER)],
      ["-Dtest.dbjob.batch-map-dir", "-Dtest.dbjob.shared.db-url", "-Dtest.dbjob.shared.container", "-Dtest.dbjob.service", "-Dtest.dbjob.inject-service",
       "-Dtest.dbjob.startup-allowance", "-Dtest.dbjob.launcher-class"])

# ---- 게이트 항목(순수: sql_exec 주입, 컨테이너·로그는 가짜 docker)
@contextlib.contextmanager
def _fake(**kv):
    saved = dict(os.environ)
    os.environ.update({k: str(v) for k, v in kv.items()})
    try:
        yield
    finally:
        os.environ.clear(); os.environ.update(saved)


def _gate_state(maps, shared_args=()):
    st = rdt.State()
    st.shared, st.dialect, st.cwd = {"name": "bbtg-x-dbjob"}, "mysql", _TMP
    st.shared_args, st.maps_all, st.startup = list(shared_args), list(maps), STARTUP
    return st


def _sql_from(table):
    def run(sql):
        for needle, rows in table:
            if needle in sql:
                if rows == "E":
                    raise RuntimeError("SQL 오류")
                return rows
        return []
    return run


_SHARED_ARGS_NOTIFY = rdt.shared_sut_args([NOTIFY], [])[0]
_OK_SQL = [("information_schema", [["1"]]), ("SELECT task_name FROM", [["purge-expired"]]), ("COUNT(*)", [["0"]]), ("SELECT picked", [["0", "NULL", "NULL", "0"]])]
with _fake(FAKE_INSPECT="created 0 false"):
    check("REQ-347a: ① 컨테이너 running 아님 → container", rdt.gate_pending(_gate_state([NOTIFY], _SHARED_ARGS_NOTIFY), [NOTIFY], _sql_from(_OK_SQL)), ["container"])
with _fake(FAKE_LOGS="booting…"):
    check("REQ-347a: ② Started 로그 없음 → started", rdt.gate_pending(_gate_state([NOTIFY], _SHARED_ARGS_NOTIFY), [NOTIFY], _sql_from(_OK_SQL)), ["started", "park:0"])
_st = _gate_state([NOTIFY], _SHARED_ARGS_NOTIFY)
_g1 = rdt.gate_pending(_st, [NOTIFY], _sql_from(_OK_SQL)); _g2 = rdt.gate_pending(_st, [NOTIFY], _sql_from(_OK_SQL))
check("REQ-347a: ③④⑤ 충족 — 주차는 연속 2회 0 이어야 준비 (1회째 park:0, 2회째 [])", (_g1, _g2), (["park:0"], []))
_st = _gate_state([NOTIFY], _SHARED_ARGS_NOTIFY)
check("REQ-347a: ③ 테이블·④ recurring 행·⑤ 주차 미충족 항목 이름 (서버 끈 lib·프로퍼티로 비활성화한 recurring 제외)",
      rdt.gate_pending(_st, [NOTIFY], _sql_from([("information_schema", []), ("SELECT task_name FROM", [["partner-sync"]]), ("COUNT(*)", [["3"]])])),
      ["tables:scheduled_tasks", "recurring:purge-expired", "park:3"])
_PS_ARGS = rdt.shared_sut_args([PURGE_SER, NOTIFY], [])[0]
check("REQ-347a: ⑤ serialized recurring 대상 picked=1(또는 t) → picked:<id>, f/0 이면 통과 (게이트 1회 평가, park 1회째는 park:0)",
      [rdt.gate_pending(_gate_state([PURGE_SER, NOTIFY], _PS_ARGS), [PURGE_SER, NOTIFY], _sql_from([("SELECT picked", [[v, "NULL", "NULL", "0"]])] + _OK_SQL))
       for v in ("1", "t", "f", "0")],
      [["park:0", "picked:purge-expired"], ["park:0", "picked:purge-expired"], ["park:0"], ["park:0"]])
_plan = rdt.gate_plan([PURGE_SER, NOTIFY], rdt.shared_sut_args([PURGE_SER, NOTIFY], [])[0], [PURGE_SER, NOTIFY], STARTUP)
check("gate_plan: keep = serialized recurring 대상, park SQL 에 NOT IN(대상) — 어댑터 템플릿 경유", (
      list(_plan), _plan["dbscheduler"]["keep"], "NOT IN ('purge-expired')" in rdt.render_gate_sql(_plan)["dbscheduler"]["park"]),
      (["dbscheduler"], ["purge-expired"], True))
with _fake(FAKE_INSPECT="exited 137 true", FAKE_LOGS="OOM"):
    try:
        rdt.gate_pending(_gate_state([NOTIFY], _SHARED_ARGS_NOTIFY), [NOTIFY], _sql_from(_OK_SQL)); _died = None
    except ProbeError as exc:
        _died = str(exc)
check("REQ-347c: 게이트 중 컨테이너 사망 → 즉시 예외(로그 tail·exit code 포함)", bool(_died) and "137" in _died and "OOM" in _died, True)

# ---- Task 14 리뷰 I2: 주차 연속 0 은 ①~④ 충족 뒤에만 센다 (행이 늦게 생기면 그 뒤 연속 2회 0 이 다시 필요)
_st = _gate_state([NOTIFY], _SHARED_ARGS_NOTIFY)
_NO_ROWS = [("information_schema", [["1"]]), ("SELECT task_name FROM", []), ("COUNT(*)", [["0"]])]
_seq_i2 = [rdt.gate_pending(_st, [NOTIFY], _sql_from(t)) for t in (_NO_ROWS, _NO_ROWS, _OK_SQL, _OK_SQL)]
check("I2: 행 미생성 중 count 0 두 번 → 행 생긴 뒤에도 연속 0 두 번 더 필요",
      _seq_i2, [["recurring:purge-expired", "park:0"], ["recurring:purge-expired", "park:0"], ["park:0"], []])
with _fake(FAKE_LOGS="booting…"):
    _st = _gate_state([NOTIFY], _SHARED_ARGS_NOTIFY)
    _a1 = [rdt.gate_pending(_st, [NOTIFY], _sql_from(_OK_SQL)) for _ in range(3)]
check("I2: Started 전에는 count 0 이 계속돼도 준비로 보지 않음 (streak 0 유지)", (_a1[-1], _st.park_streak), (["started", "park:0"], {"dbscheduler": 0}))

# ---- Task 14 리뷰 I1: picked 확인은 어댑터 stuck_column(이름)으로, 위치는 targetRow SELECT 목록에서
from common_lib.dbjob_adapters.dbscheduler_v16 import DbSchedulerV16 as _DS16   # noqa: E402
class _NoStuck(_DS16):
    id = "ds_nostuck"; stuck_column = None
class _BadStuck(_DS16):
    id = "ds_badstuck"; stuck_column = "nope"
class _Reordered(_DS16):
    id = "ds_reordered"
    def sql_templates(self, meta, keep):
        t = super().sql_templates(meta, keep)
        t["targetRow"] = dict(t["targetRow"], sql=t["targetRow"]["sql"].replace("SELECT picked, last_success", "SELECT last_success, picked"))
        return t
def _ser(adapter_id):
    return _variant(PURGE_SER, adapter=adapter_id)
with _registered(_NoStuck), _registered(_BadStuck), _registered(_Reordered):
    _pn = rdt.gate_plan([_ser("ds_nostuck")], [], [_ser("ds_nostuck")], STARTUP)
    try:
        rdt.gate_plan([_ser("ds_badstuck")], [], [_ser("ds_badstuck")], STARTUP); _bad = None
    except ValueError as exc:
        _bad = str(exc)
    _m = _ser("ds_reordered")
    _pr = rdt.gate_plan([_m], [], [_m], STARTUP)
    _rows = lambda v: _sql_from([("SELECT last_success, picked", [["2026-01-01", v, "NULL", "0"]])] + _OK_SQL)
    _rr = [rdt.gate_pending(_gate_state([_m], rdt.shared_sut_args([_m], [])[0]), [_m], _rows(v))[-1:] for v in ("1", "0")]
check("I1: stuck_column 없는 어댑터 → picked 확인 없음 (재트리거 가능 여부를 대리로 쓰지 않음)", _pn["dbscheduler"]["picked"], [])
check("I1: stuck_column 이 targetRow 에 없으면 ValueError(어댑터 id 포함, fail-closed)", bool(_bad) and "ds_badstuck" in _bad and "nope" in _bad, True)
check("I1: picked 컬럼 위치는 이름으로 (targetRow 2번째 컬럼) — 1 이면 picked:<id>, 0 이면 통과",
      (_pr["dbscheduler"]["stuck_index"], _rr), (1, [["picked:purge-expired"], ["park:0"]]))

# ---- M6: lib 어댑터를 레지스트리 단일 후보로 정하면 경고
_m6 = _variant(NOTIFY, coexisting=[dict(NOTIFY["coexisting"][0], server_disabled=False)])      # jobrunr 동거 recurring, batch-map·프로브에 jobrunr 없음
_buf = io.StringIO()
with contextlib.redirect_stdout(_buf):
    _p6 = rdt.gate_plan([_m6], [], [_m6], dict(STARTUP, libs={}))          # 공유 인자에 jobrunr 서버 끄기 없음 → 계획에 포함
check("M6: 레지스트리 단일 후보 대체 시 경고 (lib·어댑터 id 표시) + 계획에 포함", ("jobrunr" in _buf.getvalue() and "jobrunr_v9" in _buf.getvalue() and "⚠️" in _buf.getvalue(),
      "jobrunr" in _p6), (True, True))

# ---- M5: PostgreSQL 테이블 precheck 는 DDL 전략 files 인 lib 만 (prepare-test-env ddl.per_lib 우선, 없으면 어댑터 ddl)
from common_lib.dbjob_adapters.jobrunr_v9 import JobRunrV9 as _JR9   # noqa: E402
check("M5: ddl_strategy_of — per_lib 우선, 없으면 어댑터 ddl(postgresql)",
      [rdt.ddl_strategy_of("dbscheduler", _DS16(), {"ddl": {"per_lib": {"dbscheduler": "library_auto"}}}, "postgresql"),
       rdt.ddl_strategy_of("dbscheduler", _DS16(), None, "postgresql"), rdt.ddl_strategy_of("jobrunr", _JR9(), {"ddl": {"per_lib": {}}}, "postgresql")],
      ["library_auto", "files", "library_auto"])

# ================================================================ REQ-344a --help
_h = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--help"], capture_output=True, text=True)
_FLAGS = ["--project-dir", "--docker-compose", "--project-name", "--test-classes", "--base-package", "--db-url", "--db-admin-user", "--db-admin-password",
          "--db-user", "--db-password", "--wiremock-url", "--batch-parallelism", "--run-id", "--no-coverage", "--include-tags", "--build-override",
          "--probe-startup", "--adapter", "--ready-timeout", "--ready-poll-seconds", "--skip-package", "--test-timeout", "--no-shared", "--keep-infra",
          "--prop", "--extra-sys-prop", "--server-dir", "--test-task", "--test-cmd", "--batch-map-dir", "--dry-run"]
check("REQ-344a: --help 에 spec §6.5 인자 전부", (_h.returncode, [f for f in _FLAGS if f not in _h.stdout]), (0, []))
_r = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(_TMP), "--docker-compose", "x.yml", "--adapter", "dbscheduler=nope_v0"],
                    capture_output=True, text=True, env=_env(_TMP))
check("spec §9: 실행기의 등록되지 않은 --adapter id → exit 2", _r.returncode, 2)

# ================================================================ 경로별 종료 코드 (REQ-344b·d·e·f, 351b, 356a)
check("REQ-344b: green 0", _run_scenario("green").rc, 0)
check("REQ-344d: 중단+누수 → 130", _run_scenario("sigint+leak").rc, 130)
check("REQ-344d: 실패+누수 → 1", _run_scenario("fail+leak").rc, 1)
check("REQ-344e: 사망+green → 1", _run_scenario("died+green").rc, 1)
check("REQ-344f: 사망+precheck 실패 → 3", _run_scenario("died+precheck").rc, 3)
check("REQ-351b: SIGTERM 130", _run_scenario("sigterm").rc, 130)
check("REQ-344b: 누수만 → 4", _run_scenario("leak").rc, 4)
_z = _run_scenario("zero")
check("REQ-344c: 실행 건수 0 → exit 1 + '실행 건수 0'", (_z.rc, "실행 건수 0" in _z.out), (1, True))
_d = _run_scenario("died+green")
check("REQ-356a: 공유 SUT 사망 → exit code·OOMKilled·로그 tail 출력(비밀값 마스킹)",
      ("exit=137" in _d.out, "OOMKilled=true" in _d.out, "OutOfMemoryError" in _d.out, "hunter2" in _d.out), (True, True, True, False))

# ================================================================ 정적 precheck (REQ-345, 399b)
check("REQ-345a: batch-map(kind db_job) 없음 → exit 3", _run_scenario("no-batchmap").rc, 3)
_r = _run_scenario("no-dbjob-service")
check("REQ-345b: compose 에 dbjob 없음 → exit 3, docker 기동 0", (_r.rc, "dbjob" in _r.out, [e for e in _r.argv_log if "config" not in e]), (3, True, []))
_r1, _r2 = _run_scenario("inject-no-override"), _run_scenario("inject-no-isolated-service")
check("REQ-345b: 주입 테스트인데 override.jar·dbjob-isolated 없음 → exit 3", (_r1.rc, "override.jar" in _r1.out, _r2.rc, "dbjob-isolated" in _r2.out), (3, True, 3, True))
_r = _run_scenario("no-startup")
check("REQ-345c: startup.json 없음 exit 3", (_r.rc, "--probe-startup" in _r.out), (3, True))
check("REQ-399b: startup.json 손상 exit 3", ("--probe-startup 재실행" in _run_scenario("bad-startup").out, _run_scenario("bad-startup").rc), (True, 3))
check("REQ-399b: 필수 필드 누락(구버전)도 exit 3 + 재실행 안내", ("--probe-startup 재실행" in _run_scenario("partial-startup").out, _run_scenario("partial-startup").rc), (True, 3))
_r = _run_scenario("unsupported")
check("REQ-345d: 대상 진입점 generation != supported → exit 3 + 사유", (_r.rc, "coexisting_conflict: 동거 잡 x" in _r.out), (3, True))
_r = _run_scenario("version-mismatch")
check("REQ-345e: batch-map 버전 ≠ 프로브 실측 → exit 3 + inspect-batch 재실행", (_r.rc, "inspect-batch" in _r.out and "16.11.0" in _r.out), (3, True))
_r = _run_scenario("no-adapter-env")
check("prepare-test-env dbjob.present + libs [] (어댑터 없음) → exit 3 명확한 메시지", (_r.rc, "어댑터" in _r.out), (3, True))
_r = _run_scenario("unknown-adapter")
check("batch-map 의 등록되지 않은 어댑터 id → exit 3", (_r.rc, "nope_v0" in _r.out), (3, True))

# ================================================================ 공유 SUT 수명주기 (REQ-346)
_g = _run_scenario("green"); _gl = _g.argv_log
_pe12 = _proj()
_re12 = _cli(_pe12, _args(), FAKE_TESTS_ARGV=str(_pe12 / "argv.json"), FAKE_TESTS_ENV=str(_pe12 / "tenv.json"))
_targv12 = json.loads((_pe12 / "argv.json").read_text(encoding="utf-8")) if (_pe12 / "argv.json").exists() else ["<no argv>"]
_tenv12 = json.loads((_pe12 / "tenv.json").read_text(encoding="utf-8")) if (_pe12 / "tenv.json").exists() else {}
check("REQ-523a(T12-c·e): 테스트 JVM argv 에 관리자·앱 DB 비밀번호 없음, env 로만 전달 (BBTG_DB_ADMIN_PASSWORD·BBTG_DB_PASSWORD)",
      (_re12.rc, [a for a in _targv12 if "hunter2" in a or "dbjob_pass" in a or a.startswith(("-Dtest.db.admin.password", "-Dtest.db.password"))],
       _tenv12.get("BBTG_DB_ADMIN_PASSWORD"), _tenv12.get("BBTG_DB_PASSWORD")), (0, [], "hunter2", "dbjob_pass"))
check("REQ-346a: + 가 CREATE 보다 먼저", _registry_before_create(_run_scenario("green")), True)
check("REQ-346b: 공유 SUT 명령", _shared_cmd(_run_scenario("green"))[:6], ["run", "-d", "--name", "bbtg-ab12-dbjob", "--label", "bbtg.run=ab12"])
_sc = _shared_cmd(_g)
check("REQ-346b: … dbjob --spring.datasource.url=<run 스키마> <shared_overrides 합집합> (서비스 dbjob 바로 뒤)",
      (_sc[_sc.index("dbjob") + 1] if "dbjob" in _sc else None, [a for a in NOTIFY["shared_overrides"] if a not in _sc], "--app.jobs.settle-cron=-" in _sc,
       "--app.dbs.sync-schedule=-" in _sc),
      ("--spring.datasource.url=jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % DBJ, [], True, True))
_tp = _test_props(_g)
check("REQ-346c: 테스트 JVM sys prop (test.dbjob.* + test.db.url = run 스키마)", (
      _tp.get("test.dbjob.shared.db-url"), _tp.get("test.dbjob.shared.container"), _tp.get("test.db.url"), _tp.get("test.dbjob.service"),
      _tp.get("test.dbjob.inject-service"), _tp.get("test.dbjob.startup-allowance"), _tp.get("test.dbjob.launcher-class"),
      (_tp.get("test.dbjob.batch-map-dir") or "").endswith(".bbtg/artifacts/batch-map")),
      ("jdbc:mysql://localhost:13307/%s?connectionTimeZone=UTC" % DBJ, "bbtg-ab12-dbjob", "jdbc:mysql://localhost:13307/%s?connectionTimeZone=UTC" % DBJ,
       "dbjob", "dbjob-isolated", "18", LOADER, True))
_ts = _idx(_gl, "TESTS-START")
_ord = [_idx(_gl, "stop -t 10 bbtg-ab12-dbjob", _ts), _idx(_gl, "rm -f bbtg-ab12-dbjob", _ts), _idx(_gl, "DROP DATABASE IF EXISTS `%s`" % DBJ, _ts)]
check("REQ-346d: 정상 종료 stop -t 10 → rm → run 스키마 DROP → 레지스트리 '-'",
      (all(i > 0 for i in _ord), _ord == sorted(_ord), run_resources.read_registry(_g.proj / ".bbtg/artifacts/batch-runs" / RUN / "schemas.txt")), (True, True, set()))
check("REQ-346: 게이트 → 테스트 순서 (주차 park·unparkedCount 가 TESTS-START 앞)",
      0 < _idx(_gl, "UPDATE scheduled_tasks SET execution_time") < _ts and 0 < _idx(_gl, "SELECT COUNT(*) FROM scheduled_tasks") < _ts, True)
check("REQ-334a(실행기): 공유 대상에 recurring 이 없으면 park 의 NOT IN 생략", any("NOT IN" in _joined(e) for e in _gl if "UPDATE scheduled_tasks" in _joined(e)), False)
check("#4: MySQL 게이트·주차 SQL 은 db_exec_command(-N -B -e) + [sql]", next((e[-2:] for e in _gl if "SELECT COUNT(*) FROM scheduled_tasks" in _joined(e)), None),
      ["-e", "SELECT COUNT(*) FROM scheduled_tasks WHERE task_instance = 'recurring' AND execution_time <> TIMESTAMP '2099-01-01 00:00:00'"])
check("#4: 게이트 SQL argv 는 run 스키마 대상 -N -B (4c T12-c: 비밀번호는 -e MYSQL_PWD 이름만, -p 없음)",
      next((e[e.index("mysql") - 3:e.index("mysql") + 6] for e in _gl if "SELECT COUNT(*) FROM scheduled_tasks" in _joined(e)), None),
      ["-e", "MYSQL_PWD", "db", "mysql", "-uroot", DBJ, "-N", "-B", "-e"])
check("REQ-523a(T12-c): 관리자 비밀번호(hunter2)는 실행기 docker argv 어디에도 없다 (게이트·스키마·DDL·누수 조회)",
      [_joined(e) for e in _gl if "hunter2" in _joined(e)], [])
check("REQ-346f: --no-shared + 공유 모드 → exit 3", _run_scenario("no-shared").rc, 3)
_r = _run_scenario("sched-compose")
_sc = _shared_cmd(_r)
check("REQ-323f: 공유 SUT 스케줄 합성", [a for a in _sc if a.startswith("--app.")], ["--app.dbs.sync-schedule=FIXED_DELAY|86400s", "--app.dbs.other-schedule=FIXED_DELAY|86400s", "--app.jobs.settle-cron=-"])
_r = _run_scenario("dry-run")
check("--dry-run: docker 기동 0 (config 외 호출 0) + 공유 SUT 명령에 --prop + 게이트 SQL 출력",
      ([e for e in _r.argv_log if "config" not in e], _r.rc, "--app.extra=1" in _r.out, "준비 게이트 SQL" in _r.out), ([], 0, True, True))

# ================================================================ 준비 게이트 (REQ-347)
check("REQ-347a: 미충족 항목 이름", _gate_missing(_run_scenario("gate-timeout")), ["tables:scheduled_tasks", "recurring:purge-expired", "park:2"])
check("REQ-347a: JobRunr 단독 앱은 scheduled_tasks 미요구 (Review Focus 5)", "tables:scheduled_tasks" in _gate_missing(_run_scenario("jobrunr-only-gate-timeout")), False)
_jm = _gate_missing(_run_scenario("jobrunr-only-gate-timeout"))
check("Review Focus 5: JobRunr 단독 공유 SUT 게이트는 JobRunr required_tables 만 + scheduled_tasks 조회 0",
      ([x for x in _jm if x.startswith("tables:")], any("scheduled_tasks" in _joined(e) for e in _run_scenario("jobrunr-only-gate-timeout").argv_log)),
      (["tables:jobrunr_jobs", "tables:jobrunr_recurring_jobs", "tables:jobrunr_backgroundjobservers"], False))
_gt = _run_scenario("gate-timeout")
check("REQ-347b: 시한 초과 → exit 3 + 정본 문구 + 로그 tail + 컨테이너·run 스키마 정리",
      (_gt.rc, shared_sut.READY_GATE_MSG in _gt.out, "Started DbJobApp" in _gt.out, _idx(_gt.argv_log, "rm -f bbtg-ab12-dbjob") > 0,
       _idx(_gt.argv_log, "DROP DATABASE IF EXISTS `%s`" % DBJ, _idx(_gt.argv_log, "run -d")) > 0, _idx(_gt.argv_log, "TESTS-START")), (3, True, True, True, True, -1))
check("REQ-347a: serialized recurring 대상 picked=1 지속 → picked:<id>", (_run_scenario("picked").rc, "picked:purge-expired" in (_gate_missing(_run_scenario("picked")) or [])), (3, True))
_dp = _run_scenario("died+precheck")
check("REQ-347c: 게이트 중 컨테이너 사망 → 즉시 exit 3 + 로그 tail (시한까지 기다리지 않음, 테스트 미실행)",
      (_dp.rc, "준비 전에 종료" in _dp.out, "OutOfMemoryError" in _dp.out, _idx(_dp.argv_log, "TESTS-START")), (3, True, True, -1))

# ================================================================ 누수 (REQ-350)
_lk = _run_scenario("leak")
check("REQ-350a: 라벨 컨테이너·tid 형식·정확히 <base>_T<run>dbj 스키마 보고 (다른 run-id·접두 겹침 제외)",
      ("container:deadbeef" in _lk.out, "schema:%s" % DBJ in _lk.out, "schema:dbjobdb_T%sAAAA0001" % RUN in _lk.out, "dbjobdb_Tab123dbj" in _lk.out, "%sx" % DBJ in _lk.out),
      (True, True, True, False, False))
_sd = _idx(_lk.argv_log, "SHOW DATABASES")
check("REQ-350b: 누수는 삭제하지 않음 (SHOW DATABASES 뒤 DROP 0, 컨테이너는 rm)",
      (_sd > 0, [e for e in _lk.argv_log[_sd:] if "DROP DATABASE" in _joined(e)], _idx(_lk.argv_log, "rm -f deadbeef") > 0), (True, [], True))

# ================================================================ 중단 (REQ-351)
_si = _run_scenario("sigint+leak"); _sl = _si.argv_log; _ts = _idx(_sl, "TESTS-START")
_o = [_idx(_sl, "stop -t 10 bbtg-ab12-dbjob", _ts), _idx(_sl, "ps -aq --filter label=bbtg.run=ab12", _ts), _idx(_sl, "DROP DATABASE IF EXISTS `dbjobdb_Tab12AAAA0001`", _ts),
      _idx(_sl, "DROP DATABASE IF EXISTS `%s`" % DBJ, _ts)]
check("REQ-351a: SIGINT 순서 = 프로세스 그룹 kill → 컨테이너 정리(공유 SUT stop·라벨 ps) → 레지스트리 스키마 DROP(dbj 포함)",
      (all(i > 0 for i in _o), _o[0] < _o[1] < _o[2], _o[1] < _o[3]), (True, True, True))
check("REQ-351a: 중단 경로는 누수 검사(SHOW DATABASES) 없음, 레지스트리 잔존 ∅",
      (any("SHOW DATABASES" in _joined(e) for e in _sl[_ts:]), run_resources.read_registry(_si.proj / ".bbtg/artifacts/batch-runs" / RUN / "schemas.txt")), (False, set()))
_ab = _run_scenario("abort")
check("REQ-351b: 예기치 않은 예외 → 정리(레지스트리 dbj DROP) 후 exit 3",
      (_ab.rc, "예기치 않은 오류" in _ab.out, _idx(_ab.argv_log, "DROP DATABASE IF EXISTS `%s`" % DBJ, _idx(_ab.argv_log, "run -d")) > 0), (3, True, True))

# ================================================================ PostgreSQL (REQ-354)
_pg = _run_scenario("pg"); _pl = _pg.argv_log
check("REQ-354c: psql argv(C6 정본)", _psql_argv(_run_scenario("pg")), ["docker", "compose", "-f", "docker/docker-compose.yml", "-p", "bbtgproj", "exec", "-T", "db", "psql",
      "-U", "postgres", "-d", "dbjobdb", "-tA", "-c", "SELECT 1 FROM information_schema.tables WHERE table_name = 'scheduled_tasks'"])
check("REQ-354a: PostgreSQL → run 스키마 생성 0, 공유 SUT 에 --spring.datasource.url 없음, green",
      (_pg.rc, any("CREATE DATABASE" in _joined(e) for e in _pl), any(a.startswith("--spring.datasource.url") for a in _shared_cmd(_pg))), (0, False, False))
_pp = _test_props(_pg)
check("REQ-354b: 호스트 URL 에 TimeZone 없으면 경고 후 부착 (test.db.url·shared db-url)",
      ("TimeZone" in _pg.out and "⚠️" in _pg.out, _pp.get("test.db.url"), _pp.get("test.dbjob.shared.db-url")),
      (True, PG_URL + "?options=-c%20TimeZone=UTC", PG_URL + "?options=-c%20TimeZone=UTC"))
_pn = _run_scenario("pg-notables")
check("REQ-354c: 테이블 조회 결과 비면 exit 3 + 볼륨 재생성 안내 (공유 SUT 미기동)", (_pn.rc, "볼륨 재생성" in _pn.out, _shared_cmd(_pn)), (3, True, []))
check("REQ-354d: 게이트·주차 SQL 은 psql -tA -c <sql> (argv 대조)",
      next((e[:16] for e in _pl if "UPDATE scheduled_tasks" in _joined(e)), None),
      ["docker", "compose", "-f", "docker/docker-compose.yml", "-p", "bbtgproj", "exec", "-T", "db", "psql", "-U", "postgres", "-d", "dbjobdb", "-tA", "-c"])
_pd = _run_scenario("pg-dry-run")
check("M4: PostgreSQL dry-run 게이트 SQL 은 실제 방언 (table_schema = DATABASE() 없음)",
      (_pd.rc, "tables: SELECT 1 FROM information_schema.tables WHERE table_name = 'scheduled_tasks'" in _pd.out, "DATABASE()" in _pd.out), (0, True, False))
def _psql_before_shared(r):
    run_i = next((i for i, e in enumerate(r.argv_log) if e[0] == "docker" and "run" in e and "-d" in e), len(r.argv_log))
    return [e[-1] for e in r.argv_log[:run_i] if e[0] == "docker" and "psql" in e]
_pa, _pf = _run_scenario("pg-perlib-auto"), _run_scenario("pg-perlib-files")
check("M5: per_lib library_auto → psql 테이블 precheck 없음 (빈 결과여도 precheck 통과, 게이트에서 판정)",
      (_psql_before_shared(_pa), "볼륨 재생성" in _pa.out), ([], False))
check("M5: per_lib files → psql 테이블 precheck 실행, 빈 결과면 exit 3",
      (_psql_before_shared(_pf), _pf.rc, "볼륨 재생성" in _pf.out), (["SELECT 1 FROM information_schema.tables WHERE table_name = 'scheduled_tasks'"], 3, True))
_pi = _run_scenario("pg-isolated")
check("REQ-354e: PostgreSQL + isolated_instance → exit 3, 스키마 권한 precheck 생략", (_pi.rc, any("bbtg_precheck" in _joined(e) for e in _pi.argv_log)), (3, False))
check("REQ-354f: PostgreSQL 누수 검사는 컨테이너만 (SHOW DATABASES 0, 라벨 ps 1+)",
      (any("SHOW DATABASES" in _joined(e) for e in _pl), _idx(_pl, "ps -aq --filter label=bbtg.run=ab12") > 0), (False, True))

# ================================================================ 스키마 권한 (REQ-355)
_sd = _run_scenario("schema-denied")
check("REQ-355a: CREATE DATABASE bbtg_precheck_<run> 실패 → exit 3 (공유 SUT 미기동)", (_sd.rc, any("CREATE DATABASE bbtg_precheck_ab12" in _joined(e) for e in _sd.argv_log), _shared_cmd(_sd)),
      (3, True, []))
check("REQ-355b: 메시지에 --dbjob-isolation serialized 안내 + 'JobRunr recurring 은 대안 없음'",
      ("inspect-batch --dbjob-isolation serialized" in _sd.out, "JobRunr recurring 은 대안 없음" in _sd.out), (True, True))

# ================================================================ 가짜 어댑터 (REQ-305b·c, 같은 프로세스 #20)
with _registered(fake_v1.FakeV1):
    _fr = _run_scenario("fake-dry-run")
    out = _fr.out
    check("REQ-305b: 가짜 템플릿 SQL", "fake_runs" in out, True)
    check("REQ-305c: 실제 라이브러리 문자열 0", [t for t in ("jobrunr", "scheduled_tasks", "db-scheduler.") if t in out], [])
    check("REQ-305b: 가짜 dry-run exit 0 + 게이트·주차 SQL 이 가짜 어댑터 템플릿 (UPDATE fake_runs … run_at)", (_fr.rc, "UPDATE fake_runs SET run_at" in out), (0, True))
_fu = _run_scenario("fake-unregistered")
check("REQ-305: 등록되지 않은 어댑터(서브프로세스엔 주입 안 보임) → exit 3 (조용히 진행 금지)", (_fu.rc, "fake_v1" in _fu.out), (3, True))

# ================================================================ --probe-startup / --build-override (Task 15: REQ-335, 348, 349)
import zipfile                                                  # noqa: E402
sys.path.insert(0, str(_REPO / "skills/run-scheduled-job/selftest_support/FakeJar"))
import fake_jar                                                  # noqa: E402


def _find_jdk_tool(name):
    jh = os.environ.get("JAVA_HOME", "")
    if jh and (Path(jh) / "bin" / name).exists():
        return str(Path(jh) / "bin" / name)
    return shutil.which(name)


JAVAC = _find_jdk_tool("javac")
_JDK17 = bool(JAVAC) and run_resources.javac_major(JAVAC) >= 17
FIXTURE_JAR = [j for j in sorted((_REPO / "tests/springboot-dbjob/target").glob("dbjob-app-*.jar")) if not j.name.endswith(("-plain.jar", ".original"))]
LIB_JARS = ("jobrunr-9.0.1.jar", "db-scheduler-16.12.0.jar", "db-scheduler-spring-boot-starter-16.12.0.jar")
PROBE_RUN = "pr12"
PROBE_DB = "dbjobdb_probe"

check("REQ-335a: datetime → 2099", rdt.far_future_for("datetime"), "TIMESTAMP '2099-01-01 00:00:00'")
check("REQ-335b: timestamp → 2037", rdt.far_future_for("timestamp"), "TIMESTAMP '2037-12-31 00:00:00'")
check("REQ-335c: bigint → None", rdt.far_future_for("bigint"), None)
check("REQ-335a: PostgreSQL timestamp 계열 → 2099", (rdt.far_future_for("timestamp with time zone"), rdt.far_future_for("timestamp without time zone")),
      ("TIMESTAMP '2099-01-01 00:00:00'", "TIMESTAMP '2099-01-01 00:00:00'"))
check("REQ-335: 대소문자·공백 무시, None/빈 문자열 → None", (rdt.far_future_for(" DATETIME "), rdt.far_future_for(None), rdt.far_future_for("")),
      ("TIMESTAMP '2099-01-01 00:00:00'", None, None))


def _probe_jar(path, libs=LIB_JARS, shaded=False):
    (fake_jar.shaded_jar if shaded else fake_jar.boot_jar)(path)
    if not shaded:
        with zipfile.ZipFile(path, "a") as z:
            for lib in libs:
                z.writestr("BOOT-INF/lib/" + lib, b"x")
    return path


def _probe_rules(**over):
    """프로브 ok 시나리오의 SQL 응답. over 로 규칙 이름별 대체(없던 이름은 앞에 추가)."""
    rules = {
        "rowcount": ["ROW_COUNT", "1\n"],                       # nudge UPDATE 영향 행 수 (MySQL; PostgreSQL 은 명령 태그)
        "tables": ["information_schema.tables", "1\n"],
        "dtype": ["DATA_TYPE", "datetime\n"],
        "nullable": ["IS_NULLABLE", ""],
        "dbs_target": ["FROM scheduled_tasks WHERE task_name = 'purge-expired'", {"seq": ["0\tNULL\tNULL\t0\n", "0\tNULL\tNULL\t0\n", "0\t2026-10-20 00:00:01\tNULL\t0\n"]}],
        "dbs_onetime": ["FROM scheduled_tasks WHERE task_name = 'notify-user'", {"seq": ["0\tNULL\tNULL\t0\n", "0\tNULL\tNULL\t0\n", ""]}],   # 행 소실 = 성공
        "jr_row": ["FROM jobrunr_jobs WHERE recurringJobId = 'settle-daily'", "job-1\t2026-10-21 03:00:00\n"],
        "jr_done": ["FROM jobrunr_jobs WHERE id = 'job-1'", {"seq": ["SCHEDULED\t0\n", "SCHEDULED\t0\n", "SUCCEEDED\t0\n"]}],
    }
    extra = [v for k, v in over.items() if k not in rules]
    rules.update({k: v for k, v in over.items() if k in rules})
    return extra + list(rules.values())


def _pproj(maps=(NOTIFY, PURGE, MAIL, SETTLE), jar="boot", services=None, override=True):
    p = _proj(maps=maps, services=services, override=override, startup=None)
    if jar == "boot":
        _probe_jar(p / "target" / "app.jar")
    elif jar == "shaded":
        _probe_jar(p / "target" / "app.jar", shaded=True)
    elif jar == "nodbs":
        _probe_jar(p / "target" / "app.jar", libs=("jobrunr-9.0.1.jar",))
    return p


def _pargs(*extra):
    return ["--project-name", "p", "--run-id", PROBE_RUN, "--db-url", DB_URL, "--db-admin-user", "root", "--db-admin-password", "hunter2",
            "--ready-timeout", "3", "--ready-poll-seconds", "0.05", "--probe-startup"] + list(extra)


ProbeResult = collections.namedtuple("ProbeResult", "rc out json argv_log proj")
_PROBE_CACHE = {}


def _probe(name):
    """시나리오 이름 → ProbeResult (캐시 — 같은 시나리오를 여러 check 가 읽는다). json = dbjob-startup.json 내용(없으면 None)."""
    if name in _PROBE_CACHE:
        return _PROBE_CACHE[name]
    env, rules, args, sig = {}, _probe_rules(), [], None
    maps, jar, services = (NOTIFY, PURGE, MAIL, SETTLE), "boot", None
    if name == "no-batch-map":
        maps = ()
    elif name == "nudge-fail":
        rules = _probe_rules(jr_done=["FROM jobrunr_jobs WHERE id = 'job-1'", "SCHEDULED\t0\n"])
    elif name == "non-boot":
        jar = "shaded"
    elif name == "fail-startup":
        env = dict(FAKE_INSPECT="exited 1 false", FAKE_LOGS="boot failed password=hunter2\nCaused by: ConnectException")
    elif name == "fail-grant":
        rules = _probe_rules(grant=["grant_probe", {"rc": 1, "err": "ERROR 1044 (42000): Access denied"}])
    elif name == "fail-jar":
        jar = "nodbs"
    elif name == "fail-inject":
        env = dict(FAKE_INJECT_EXIT="1", FAKE_INJECT_OUT="BBTG_INVOKE target=dbscheduler:probe result=ERROR durationMs=3 exception=ClassNotFoundException message=x\n")
    elif name == "fail-tables":
        rules = _probe_rules(tables=["information_schema.tables", ""])
    elif name == "json-missing":
        env = dict(FAKE_INJECT_EXIT="1", FAKE_INJECT_OUT="BBTG_INVOKE target=dbscheduler:probe result=ERROR durationMs=3 exception=JacksonMissing message=none\n")
    elif name == "sigint":
        sig = "logs bbtg-%s-probe-dbjob" % PROBE_RUN
    elif name == "sigterm":
        sig, env = "logs bbtg-%s-probe-dbjob" % PROBE_RUN, dict(FAKE_SIGNAL_NAME="TERM")
    elif name == "sigint-in-cleanup":
        sig = "rm -f bbtg-%s-probe-iso" % PROBE_RUN
    elif name == "timestamp":
        rules = _probe_rules(dtype=["DATA_TYPE", "timestamp\n"])
    elif name == "bigint":
        rules = _probe_rules(dtype=["DATA_TYPE", "bigint\n"])
    elif name == "not-null-flag":
        rules = _probe_rules(nullable=["IS_NULLABLE", "priority\nversion\n"])
    elif name == "no-isolated-service":
        maps, services = (NOTIFY, PURGE, SETTLE), _services(isolated=False)
    elif name == "inject-needs-service":
        services = _services(isolated=False)
    elif name == "target-sort":
        a_map = _variant(PURGE, name="dbscheduler:aaa", file_stem="dbscheduler-aaa", pascal_name="DbschedulerAaa",
                         start_method=dict(PURGE["start_method"], **{"class": "com.a.A", "method": "run"}))
        b_map = _variant(PURGE, name="dbscheduler:bbb", file_stem="dbscheduler-bbb", pascal_name="DbschedulerBbb",
                         start_method=dict(PURGE["start_method"], **{"class": "com.b.B", "method": "run"}))
        maps = (b_map, a_map, SETTLE)
        rules = _probe_rules(dbs_a=["FROM scheduled_tasks WHERE task_name = 'aaa'", {"seq": ["0\tNULL\tNULL\t0\n", "0\tNULL\tNULL\t0\n", "0\t2026\tNULL\t0\n"]}])
    elif name == "forced-adapter":
        args = ["--adapter", "jobrunr=jobrunr_v9"]
    elif name == "onetime-target":
        maps = (NOTIFY,)
    elif name == "startup-mode-only":
        maps = (_variant(PURGE, trigger=dict(PURGE["trigger"], mode="startup")), SETTLE)
    elif name == "nudge-zero-rows":
        rules = _probe_rules(rowcount=["ROW_COUNT", "0\n"])
    elif name == "nudge-retry":
        _a = "0\tNULL\tNULL\t0\n"                              # 재시도는 targetRow·기준선을 다시 읽는다 → 변화 행은 5번째 조회부터
        rules = _probe_rules(rowcount=["ROW_COUNT", {"seq": ["0\n", "1\n"]}],
                             dbs_target=["FROM scheduled_tasks WHERE task_name = 'purge-expired'", {"seq": [_a] * 4 + ["0\t2026\tNULL\t0\n"]}])
    elif name == "stop-sigkill":
        env = dict(FAKE_STOP_CODE="137")
    elif name == "dbs-recurring-failure":
        rules = _probe_rules(dbs_target=["FROM scheduled_tasks WHERE task_name = 'purge-expired'",
                                         {"seq": ["0\tNULL\tNULL\t0\n", "0\tNULL\tNULL\t0\n", "1\tNULL\tNULL\t0\n", "0\tNULL\t2026-10-20 00:00:02\t1\n"]}])
    elif name == "jr-failed-marker":
        rules = _probe_rules(jr_done=["FROM jobrunr_jobs WHERE id = 'job-1'", {"seq": ["SCHEDULED\t0\n", "SCHEDULED\t0\n", "SCHEDULED\t1\n"]}])
    elif name == "pg":
        maps, services, args = (NOTIFY_PG,), _services(db="pg"), ["--db-admin-user", "postgres"]
        rules = _probe_rules(dtype=["DATA_TYPE", "timestamp with time zone\n"], rowcount=["UPDATE scheduled_tasks", "UPDATE 1\n"],
                             # psql -tA 는 '|' 구분·NULL 빈 칸·불리언 t/f 다(완료 해석이 fail-closed 라 MySQL 탭 행을 쓰면 안 된다)
                             dbs_onetime=["FROM scheduled_tasks WHERE task_name = 'notify-user'", {"seq": ["f|||0\n", "f|||0\n", ""]}])
    elif name != "ok":
        raise KeyError(name)
    p = _pproj(maps=maps, jar=jar, services=services)
    run_env = _env(p, rules, run=PROBE_RUN, **env)
    if sig:
        run_env["FAKE_SIGNAL_ON"] = sig
    cmd = [sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(p), "--docker-compose", "docker/docker-compose.yml"] + _pargs(*args)
    r = subprocess.run(cmd, capture_output=True, text=True, env=run_env, timeout=120)
    f = p / ".bbtg/artifacts/test-env/dbjob-startup.json"
    res = ProbeResult(r.returncode, r.stdout + r.stderr, json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None, _log(p), p)
    _PROBE_CACHE[name] = res
    return res


def _tracked(proj, kind):
    f = proj / (kind + ".log")
    return [l.strip() for l in f.read_text(encoding="utf-8").splitlines() if l.strip()] if f.is_file() else []


def _probe_leftovers(name):
    """가짜 docker 가 추적한 생성-미삭제 자원: 컨테이너·compose 프로젝트·스키마(CREATE/DROP 순서 적용) + 레지스트리 잔존."""
    proj = _probe(name).proj
    left, live, down = [], {}, set()
    for line in _tracked(proj, "containers"):
        if line.startswith("+"):
            n, _, pj = line[1:].partition("@")
            live[n] = pj
        elif line.startswith("-@"):
            down.add(line[2:])
        else:
            live.pop(line[1:], None)
    left += ["container:%s" % n for n, pj in live.items() if pj not in down]
    pj_state = set()
    for line in _tracked(proj, "projects"):
        (pj_state.add if line[0] == "+" else pj_state.discard)(line[1:])
    left += ["project:%s" % x for x in sorted(pj_state)]
    sch = set()
    for line in _tracked(proj, "schemas"):
        (sch.add if line[0] == "+" else sch.discard)(line[1:])
    left += ["schema:%s" % x for x in sorted(sch)]
    left += ["registry:%s" % x for x in sorted(run_resources.read_registry(proj / ".bbtg/artifacts/batch-runs" / PROBE_RUN / "schemas.txt"))]
    return left


_ok = _probe("ok")
_okj = _ok.json or {}
check("sanity: 프로브 ok 는 컨테이너·프로젝트·스키마를 실제로 만들었다(추적기 작동)",
      (any(l.startswith("+") for l in _tracked(_ok.proj, "containers")), _tracked(_ok.proj, "projects")[:1] != [], "+%s" % PROBE_DB in _tracked(_ok.proj, "schemas")),
      (True, True, True))
_nb0 = _probe("no-batch-map")
check("REQ-348a: batch-map 없음 exit 3 + 안내 + docker 기동 0", (_nb0.rc, "inspect-batch --dbjob" in _nb0.out, [e for e in _nb0.argv_log if "config" not in e]), (3, True, []))
check("REQ-348: ok exit 0", _ok.rc, 0)
check("REQ-348c: jar_pattern 버전", {l: (_okj.get("libs") or {}).get(l, {}).get("version") for l in ("jobrunr", "dbscheduler")}, {"jobrunr": "9.0.1", "dbscheduler": "16.12.0"})
_TOP = ("startup_seconds", "recommended_allowance_seconds", "grant_ok", "tables_ok", "injection_ok", "injection_json_ok", "injection_loader_ok",
        "injection_override_ok", "loader_path", "launcher_class", "libs")
_LIBF = ("version", "adapter", "time_type", "far_future", "column_flags", "nudge_ok", "fire_seconds")
check("REQ-348b: 최상위 필드 집합", sorted(k for k in _TOP if k in _okj), sorted(_TOP))
check("REQ-348b: libs.<lib> 필드 집합", {l: sorted(k for k in _LIBF if k in (_okj.get("libs") or {}).get(l, {})) for l in ("jobrunr", "dbscheduler")},
      {l: sorted(_LIBF) for l in ("jobrunr", "dbscheduler")})
check("REQ-348b: 값 — 기동 3.1초 → allowance clamp(ceil(3.1×2×1.5),10,120)=10, grant/tables/loader/launcher",
      (_okj.get("startup_seconds"), _okj.get("recommended_allowance_seconds"), _okj.get("grant_ok"), _okj.get("tables_ok"), _okj.get("loader_path"), _okj.get("launcher_class"),
       (_okj.get("failed_step"), _okj.get("probe_fatal"))), (3.1, 10, True, True, "/bbtg,BOOT-INF/classes,BOOT-INF/lib", LOADER, (None, False)))
check("REQ-348b: libs 값 — adapter·time_type·far_future·nudge_ok·fire_seconds(숫자)",
      {l: (v.get("adapter"), v.get("time_type"), v.get("far_future"), v.get("nudge_ok"), isinstance(v.get("fire_seconds"), (int, float)))
       for l, v in (_okj.get("libs") or {}).items()},
      {"jobrunr": ("jobrunr_v9", "datetime", "TIMESTAMP '2099-01-01 00:00:00'", True, True),
       "dbscheduler": ("dbscheduler_v16", "datetime", "TIMESTAMP '2099-01-01 00:00:00'", True, True)})
check("REQ-348b/#18: loader·override 필드", {k: _ok.json[k] for k in ("injection_loader_ok", "injection_override_ok")}, {"injection_loader_ok": True, "injection_override_ok": True})
check("REQ-348b: injection_ok = loader ∧ override, json_ok", (_okj.get("injection_ok"), _okj.get("injection_json_ok")), (True, True))
check("REQ-348f: ok 잔존 0 (컨테이너·프로젝트·<base>_probe 스키마·레지스트리)", _probe_leftovers("ok"), [])
check("REQ-348b: 프로브 compose 프로젝트(bbtgprobe*) + bbtg.run 라벨 + down -v --remove-orphans",
      (all(("-p" in e and e[e.index("-p") + 1].startswith("bbtgprobe")) for e in _ok.argv_log if e[:2] == ["docker", "compose"] and "config" not in e),
       any("--label bbtg.run=%s" % PROBE_RUN in _joined(e) for e in _ok.argv_log), _idx(_ok.argv_log, "down -v --remove-orphans") > 0), (True, True, True))
_okmy = [_joined(e) for e in _ok.argv_log if isinstance(e, list) and ("mysql" in e or "mariadb" in e)]
check("REQ-523a(T12-c): 기동 프로브 mysql 호출 — 비밀번호(hunter2)는 argv 에 없고 -e MYSQL_PWD 이름만",
      (bool(_okmy), [x for x in _okmy if "hunter2" in x or " -p" in x.split(" mysql ")[-1]], all("-e MYSQL_PWD db" in x for x in _okmy)), (True, [], True))
check("REQ-348: 레지스트리 + 가 CREATE 보다 먼저", (next((e[1] for e in _ok.argv_log if e[0] == "REGISTRY-AT-CREATE"), "") or "").startswith("+%s" % PROBE_DB), True)
_iso_cmd = next((e for e in _ok.argv_log if "dbjob-isolated" in e and "run" in e), [])
check("REQ-348: 주입 실측 ⑤ 인자 (block-only·probe=json·main.sources·probe 스키마 URL)",
      ("--bbtg.invoke.mode=block-only" in _iso_cmd, "--bbtg.dbjob.probe=json" in _iso_cmd,
       "--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.DbJobInvokeRunner" in _iso_cmd,
       "--spring.datasource.url=jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % PROBE_DB in _iso_cmd), (True, True, True, True))
check("REQ-348: 앱 기동 ① 은 probe 스키마 URL + 라벨",
      any("run -d --name bbtg-%s-probe-dbjob --label bbtg.run=%s dbjob --spring.datasource.url=jdbc:mysql://db:3306/%s" % (PROBE_RUN, PROBE_RUN, PROBE_DB) in _joined(e) for e in _ok.argv_log), True)
check("REQ-348: 앱 정상 종료 확인 docker stop -t 10", _idx(_ok.argv_log, "stop -t 10 bbtg-%s-probe-dbjob" % PROBE_RUN) > 0, True)
check("REQ-348: nudge SQL 실행 (dbscheduler recurring 대상 UPDATE, JobRunr id 바인딩)",
      (any("UPDATE scheduled_tasks SET execution_time = TIMESTAMP '2000-01-01 00:00:00' WHERE task_name = 'purge-expired'" in _joined(e) for e in _ok.argv_log),
       any("UPDATE jobrunr_jobs SET scheduledAt" in _joined(e) and "id = 'job-1'" in _joined(e) for e in _ok.argv_log)), (True, True))
_ts = _probe("target-sort")
check("#19: 같은 lib 두 진입점(정렬 순 A<B, external_calls 없음) → 선택 A", ((_ts.json or {}).get("libs") or {}).get("dbscheduler", {}).get("target"), "dbscheduler:aaa")
check("#19: ok 의 대상 = start_method 정렬 첫 번째 (ExpiringMapper#deleteExpired < MailService#send < NotifyService#notify)",
      {l: v.get("target") for l, v in _okj["libs"].items()}, {"jobrunr": "jobrunr:settle-daily", "dbscheduler": "dbscheduler:purge-expired"})
_few = _variant(PURGE, name="dbscheduler:zzz", external_calls=[{"x": 1}])
_many = _variant(PURGE, name="dbscheduler:aaa", external_calls=[{"x": 1}, {"x": 2}])
check("#19: external_calls 가 있으면 수가 최소인 것 우선, 동률은 정렬 순",
      (rdt.probe_targets([_many, _few])["dbscheduler"]["name"], rdt.probe_targets([_variant(_many, name="dbscheduler:bbb"), _many])["dbscheduler"]["name"]),
      ("dbscheduler:zzz", "dbscheduler:aaa"))
check("#19: 잠정 판정(version.confirmed=false, 사유 unprobed 뿐)도 대상이 되고 unsupported_version 같은 사유는 제외",
      (rdt.probe_targets([_variant(PURGE, generation="unsupported", generation_reasons=["injection_unavailable: unprobed"],
                                   version={"value": "16.12.0", "confirmed": False})]).get("dbscheduler", {}).get("name"),
       rdt.probe_targets([_variant(PURGE, generation="unsupported", generation_reasons=["unsupported_version: x"],
                                   version={"value": "1", "confirmed": False})]).get("dbscheduler")),
      ("dbscheduler:purge-expired", None))
_fa = _probe("forced-adapter")
check("--adapter lib=id: 그 어댑터로 실측하고 libs.<lib>.adapter 에 기록", (_fa.rc, ((_fa.json or {}).get("libs") or {}).get("jobrunr", {}).get("adapter")), (0, "jobrunr_v9"))
_nd = _probe("nudge-fail")
check("REQ-348d: 발화 실패 exit 3 + nudge_ok false + error",
      (_nd.rc, _nd.json["libs"]["jobrunr"]["nudge_ok"], bool(_nd.json["libs"]["jobrunr"].get("error")), _nd.json["libs"]["dbscheduler"]["nudge_ok"],
       _nd.json["failed_step"], _nd.json["probe_fatal"]), (3, False, True, True, "nudge", False))
check("REQ-348d/i: 발화 실패 뒤에도 정리 0", _probe_leftovers("nudge-fail"), [])
_nb = _probe("non-boot")
check("REQ-348e/I1: 비-Boot jar exit 0 + injection_ok false, ⑤ 미실행이라 override·json 은 None, 사유는 injection_skipped (error 아님)",
      (_nb.rc, _nb.json["injection_ok"], _nb.json["injection_loader_ok"], _nb.json["injection_override_ok"], _nb.json["injection_json_ok"],
       bool(_nb.json.get("injection_skipped")), "error" in _nb.json, any("dbjob-isolated" in _joined(e) and "run" in e for e in _nb.argv_log)),
      (0, False, False, None, None, True, False, False))
check("REQ-348e: 비-Boot 도 startup_seconds·nudge 는 실측", (_nb.json["startup_seconds"], _nb.json["libs"]["dbscheduler"]["nudge_ok"]), (3.1, True))
check("REQ-348f: 비-Boot 잔존 0", _probe_leftovers("non-boot"), [])
for _step in ("startup", "grant", "jar", "inject", "tables"):
    check("REQ-348h: %s 실패 exit 3" % _step, _probe("fail-" + _step).rc, 3)
    check("REQ-348i: %s 실패 후 정리 0" % _step, _probe_leftovers("fail-" + _step), [])
check("REQ-348h: 단계별 필드 false + error 기록 (startup null / grant / jar version null / injection_override / tables)",
      (_probe("fail-startup").json["startup_seconds"], _probe("fail-grant").json["grant_ok"], _probe("fail-jar").json["libs"]["dbscheduler"]["version"],
       _probe("fail-inject").json["injection_override_ok"], _probe("fail-inject").json["injection_ok"], _probe("fail-tables").json["tables_ok"],
       all(bool(_probe("fail-" + s).json.get("error") or any(v.get("error") for v in _probe("fail-" + s).json["libs"].values()))
           for s in ("startup", "grant", "jar", "inject", "tables"))),
      (None, False, None, False, False, False, True))
check("REQ-348h: 실패 기록은 비밀값 마스킹", "hunter2" in json.dumps(_probe("fail-startup").json), False)
check("I2: failed_step·probe_fatal — startup/grant/jar/inject 는 fatal, tables/nudge 는 아님",
      {s: (_probe("fail-" + s).json["failed_step"], _probe("fail-" + s).json["probe_fatal"]) for s in ("startup", "grant", "jar", "inject", "tables")} | {"nudge": (_nd.json["failed_step"], _nd.json["probe_fatal"])},
      {"startup": ("startup", True), "grant": ("grant", True), "jar": ("jar", True), "inject": ("inject", True), "tables": ("tables", False), "nudge": ("nudge", False)})
check("I2: probe_ok 필드는 더 이상 없다", "probe_ok" in _okj, False)
check("I2: 실행기 precheck 는 fatal 기록만 거부 (--probe-startup 재실행), tables·nudge 실패 기록은 소비",
      ([(rdt.load_startup(_probe("fail-" + s).proj)[0] is None, "프로브 실패" in (rdt.load_startup(_probe("fail-" + s).proj)[1] or "")) for s in ("startup", "grant", "jar", "inject")],
       [rdt.load_startup(_probe(n).proj)[0] is not None for n in ("fail-tables", "nudge-fail")]), ([(True, True)] * 4, [True, True]))
_jm = _probe("json-missing")
check("REQ-348: JacksonMissing 은 실패가 아니라 실측 결과 — override_ok true, json_ok false, injection_ok true, exit 0",
      (_jm.rc, _jm.json["injection_override_ok"], _jm.json["injection_json_ok"], _jm.json["injection_ok"]), (0, True, False, True))
check("REQ-348: ⑤ 실패(exit≠0, JacksonMissing 아님)는 override_ok false(실측 실패), json_ok 는 None(미측정)",
      (_probe("fail-inject").json["injection_override_ok"], _probe("fail-inject").json["injection_json_ok"]), (False, None))
check("REQ-348: 주입 대상 있는데 dbjob-isolated 서비스 없음 → exit 3 + 정리 0", (_probe("inject-needs-service").rc, _probe_leftovers("inject-needs-service")), (3, []))
_ni = _probe("no-isolated-service")
check("REQ-348: 주입 대상이 없고 dbjob-isolated 도 없으면 ⑤ 건너뜀 (exit 0, injection_ok false, override_ok None)",
      (_ni.rc, _ni.json["injection_ok"], _ni.json["injection_override_ok"], bool(_ni.json.get("injection_skipped"))), (0, False, None, True))
# I3a: startup 모드 대상 제외
_sm = _probe("startup-mode-only")
check("I3a: lib 에 startup 모드 대상뿐이면 nudge_ok null + 사유(미측정), 실패 아님 (exit 0)",
      (_sm.rc, _sm.json["libs"]["dbscheduler"]["nudge_ok"], "미측정" in (_sm.json["libs"]["dbscheduler"].get("nudge_skipped") or ""), _sm.json["failed_step"]), (0, None, True, None))
check("I3a: 프로브 대상은 nudge/insert 모드만 (startup·inject 모드 제외, one-time 은 insert)",
      (rdt.probe_targets([_variant(PURGE, trigger=dict(PURGE["trigger"], mode="startup"))]), rdt.probe_targets([MAIL]).get("dbscheduler"),
       rdt.probe_targets([NOTIFY])["dbscheduler"]["name"], rdt.probe_targets([_variant(PURGE, name="dbscheduler:aaa", trigger=dict(PURGE["trigger"], mode="startup")), PURGE])["dbscheduler"]["name"]),
      ({}, None, "dbscheduler:notify-user", "dbscheduler:purge-expired"))
# I3b: 영향 행 0 → 재시도
_z = _probe("nudge-zero-rows")
_z_upd = [e for e in _z.argv_log if "UPDATE scheduled_tasks SET execution_time = TIMESTAMP '2000" in _joined(e)]
_z_sel = [e for e in _z.argv_log if "FROM scheduled_tasks WHERE task_name = 'purge-expired'" in _joined(e)]
check("I3b: nudge 0행 → targetRow 재조회 + 최대 5회 재시도 뒤 nudge 실패 (exit 3, failed_step nudge)",
      (_z.rc, len(_z_upd), len(_z_sel) >= 5 + 4, _z.json["libs"]["dbscheduler"]["nudge_ok"], _z.json["failed_step"], "0행" in _z.json["libs"]["dbscheduler"]["error"]),
      (3, 5, True, False, "nudge", True))
check("I3b: 영향 행 0 직후 재시도에서 1행이면 성공 (UPDATE 2회)",
      (_probe("nudge-retry").rc, len([e for e in _probe("nudge-retry").argv_log if "UPDATE scheduled_tasks SET execution_time = TIMESTAMP '2000" in _joined(e)])), (0, 2))
check("I3b: nudge SQL 은 ROW_COUNT 로 영향 행 수를 읽는다 (MySQL)", any("UPDATE scheduled_tasks SET execution_time" in _joined(e) and e[-1].endswith("SELECT ROW_COUNT()") for e in _ok.argv_log), True)
# I3c: 종단 완료 해석
check("I3c: 완료 = 어댑터 해석 종단 — db-scheduler picked 참이면 대기, last_failure 변화는 DONE_ERR 로 종단 (발화 성공)",
      (_probe("dbs-recurring-failure").rc, _probe("dbs-recurring-failure").json["libs"]["dbscheduler"]["nudge_ok"]), (0, True))
check("I3c: JobRunr FailedState 마커(failed_once=1)도 종단", (_probe("jr-failed-marker").rc, _probe("jr-failed-marker").json["libs"]["jobrunr"]["nudge_ok"]), (0, True))
_ad = registry.by_id("dbscheduler_v16")(); _jr = registry.by_id("jobrunr_v9")()
_base_row = ["0", "NULL", "NULL", "0"]
check("I3c: completion_state — db-scheduler recurring (picked 참=PENDING, 변화 없음=PENDING, success 변화=DONE_OK, failure 변화=DONE_ERR) / one-time (행 없음=DONE_OK — spec §2.1·Java interpret, 실패 ≥1=DONE_ERR)",
      (_ad.completion_state("dbscheduler.recurring", ["1", "NULL", "NULL", "0"], _base_row), _ad.completion_state("dbscheduler.recurring", _base_row, _base_row),
       _ad.completion_state("dbscheduler.recurring", ["0", "2026", "NULL", "0"], _base_row), _ad.completion_state("dbscheduler.recurring", ["0", "NULL", "2026", "1"], _base_row),
       _ad.completion_state("dbscheduler.onetime", None, None), _ad.completion_state("dbscheduler.onetime", ["0", "NULL", "NULL", "1"], None),
       _ad.completion_state("dbscheduler.onetime", ["0", "NULL", "NULL", "0"], None)),
      ("PENDING", "PENDING", "DONE_OK", "DONE_ERR", "DONE_OK", "DONE_ERR", "PENDING"))
check("I3c: completion_state — JobRunr (SCHEDULED=PENDING, SUCCEEDED=DONE_OK, FAILED·FailedState 마커=DONE_ERR, 행 없음=GONE)",
      tuple(_jr.completion_state("jobrunr.recurring", r, None) for r in (["SCHEDULED", "0"], ["SUCCEEDED", "0"], ["FAILED", "0"], ["SCHEDULED", "1"], None)),
      ("PENDING", "DONE_OK", "DONE_ERR", "DONE_ERR", "GONE"))
# ---- 최종 리뷰 #1: 주입 러너는 어댑터 inject_runner 에서 온다 (실행기에 러너 클래스·lib 하드코딩 없음)
class _InjectOnlyFake(fake_v1.FakeV1):
    """fakesched 와 다른 lib·다른 러너 이름을 선언하는 가짜 어댑터(실 라이브러리 문자열 없음)."""
    id, lib, inject_runner = "fake_inject", "fakeinject", "FakeAltInvokeRunner"
    trigger_kinds = ("fakeinject.recurring", "fakeinject.onetime")
    jar_pattern = r"^fakeinject-(\d+\.\d+\.\d+)\.jar$"


with _registered(_InjectOnlyFake):
    _srcs = [p.name for p in rdt.dbjob_override_sources()]
    check("#1: --build-override 소스 목록은 registry.ADAPTERS 의 inject_runner 에서 (가짜 러너 포함, 3a 소스 유지)",
          ("FakeAltInvokeRunner.java" in _srcs, _DS16.inject_runner + ".java" in _srcs, _srcs[-1], len(_srcs) == len(set(_srcs))),
          (True, True, "ListenerIsolationConfig.java", True))
    _plan_adapters = {"jobrunr": _JR9(), "fakeinject": _InjectOnlyFake()}
    check("#1: 주입 프로브 대상 = inject_runner 를 가진 어댑터 (lib, 러너)",
          rdt.inject_probe_plan(["jobrunr", "fakeinject"], _plan_adapters, []), ("fakeinject", "FakeAltInvokeRunner"))
check("#1: 등록 해제 후 소스 목록에 가짜 러너 없음", "FakeAltInvokeRunner.java" in [p.name for p in rdt.dbjob_override_sources()], False)
check("#1: inject_runner 가진 어댑터가 없으면 프로브 계획 None", rdt.inject_probe_plan(["jobrunr"], {"jobrunr": _JR9()}, []), None)
check("#1: 주입 대상 map 의 lib 를 먼저 고른다",
      rdt.inject_probe_plan(["dbscheduler", "fakeinject"], {"dbscheduler": _DS16(), "fakeinject": _InjectOnlyFake()},
                            [{"lib": "fakeinject", "trigger": {"path": "inject"}}]), ("fakeinject", "FakeAltInvokeRunner"))
_rx = rdt.invoke_rx("fakeinject")
check("#1: 결과 줄 정규식은 대상 lib 접두 (다른 lib 줄은 무시)",
      (bool(_rx.search("BBTG_INVOKE target=fakeinject:probe result=OK durationMs=1 json=bean")),
       bool(_rx.search("BBTG_INVOKE target=dbscheduler:probe result=OK durationMs=1"))), (True, False))
for _bad in ("Bad Runner", "../x", "", "a;b"):
    try:
        rdt.inject_probe_sources(_bad); _ok_bad = False
    except ValueError:
        _ok_bad = True
    check("#1: 러너 이름 규칙 밖 → ValueError (%r)" % _bad, _ok_bad, True)


def _inject_probe_with(lib, runner, out, rc=0):
    """_ProbeRun._probe_inject 를 가짜 run 으로 직접 부른다 → (result, argv)."""
    pr = rdt._ProbeRun.__new__(rdt._ProbeRun)
    pr.base, pr.names, pr.run_id, pr.failures, pr.extra = ["docker", "compose"], {"iso": "iso"}, "r1", [], {}
    pr.result = {"injection_loader_ok": True}
    seen = []

    def _fake_run(cmd, timeout=300, input_text=None):
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, rc, out, "")
    pr.run = _fake_run
    with contextlib.redirect_stdout(io.StringIO()):
        pr._probe_inject("jdbc:mysql://db:3306/x_probe", [], 10, lib, runner)
    return pr.result, seen[0]


_res, _argv = _inject_probe_with("fakeinject", "FakeAltInvokeRunner", "BBTG_INVOKE target=fakeinject:probe result=OK durationMs=1 json=bean\n")
check("#1: ⑤ 주입 프로브 — sources·결과 줄이 가짜 어댑터 러너·lib 를 따른다",
      (_res["injection_override_ok"], _res["injection_json_ok"],
       "--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.FakeAltInvokeRunner" in _argv,
       any(_DS16.inject_runner in a for a in _argv)), (True, True, True, False))
_res2, _ = _inject_probe_with("fakeinject", "FakeAltInvokeRunner", "BBTG_INVOKE target=dbscheduler:probe result=OK durationMs=1\n")
check("#1: ⑤ 다른 lib 의 결과 줄은 성공으로 세지 않는다", _res2["injection_override_ok"], False)
check("#1: run-dbjob-tests/cli.py 는 exit_code 를 import 하지 않는다(미사용)",
      "exit_code," in (_SKILL / "cli.py").read_text(encoding="utf-8").split("from common_lib.dbjob_adapters import registry")[0], False)

# 정상 종료 확인
check("Minor: docker stop 뒤 종료 코드 137(SIGKILL)이면 warning, 0 이면 없음", ("137" in (_probe("stop-sigkill").json.get("warning") or ""), _probe("stop-sigkill").rc, "warning" in _okj), (True, 0, False))
check("REQ-348j: 프로브 SIGINT 130 + 정리", (_probe("sigint").rc, _probe_leftovers("sigint")), (130, []))
check("REQ-348j: 프로브 SIGTERM 130 + 정리", (_probe("sigterm").rc, _probe_leftovers("sigterm")), (130, []))
check("REQ-348j: 정리 중 SIGINT 도 정리를 끊지 않음 (130, 잔존 0)", (_probe("sigint-in-cleanup").rc, _probe_leftovers("sigint-in-cleanup")), (130, []))
check("REQ-348j: 중단된 프로브는 dbjob-startup.json 을 쓰지 않는다 (이전 기록을 가짜 실패로 덮지 않음)", (_probe("sigint").json, _probe("sigterm").json), (None, None))
check("REQ-335: timestamp 컬럼 → far_future 2037 이 기록되고 nudge 는 계속",
      (_probe("timestamp").rc, _probe("timestamp").json["libs"]["dbscheduler"]["far_future"], _probe("timestamp").json["libs"]["dbscheduler"]["time_type"]),
      (0, "TIMESTAMP '2037-12-31 00:00:00'", "timestamp"))
_bg = _probe("bigint")
check("REQ-335c: bigint → time_type 기록 + far_future null, nudge 건너뜀(nudge_ok null), exit 0 (inspect-batch 가 unsupported_time_type)",
      (_bg.rc, _bg.json["libs"]["dbscheduler"]["time_type"], _bg.json["libs"]["dbscheduler"]["far_future"], _bg.json["libs"]["dbscheduler"]["nudge_ok"]),
      (0, "bigint", None, None))
check("REQ-348: NOT NULL 기본값 없는 생략 컬럼 → column_flags <col>_not_null (insertOneTime 템플릿 컬럼 제외)",
      _probe("not-null-flag").json["libs"]["dbscheduler"]["column_flags"], {"priority_not_null": True})
_ot = _probe("onetime-target")
check("REQ-348d: one-time 대상 — NULL 데이터 INSERT 후 완료 판정 행 변화 = 발화", (_ot.rc, _ot.json["libs"]["dbscheduler"]["nudge_ok"], _ot.json["libs"]["dbscheduler"]["target"],
      any("INSERT INTO scheduled_tasks" in _joined(e) and "NULL" in _joined(e) and "'bbtg-probe-%s-1'" % PROBE_RUN in _joined(e) for e in _ot.argv_log)),
      (0, True, "dbscheduler:notify-user", True))
_pg = _probe("pg")
check("REQ-348 PostgreSQL: 프로브 DB 생성(CREATE DATABASE … OWNER)·psql argv·시각 컬럼 형·정리 0",
      (_pg.rc, any('CREATE DATABASE "dbjobdb_probe" OWNER "dbjob_user"' in _joined(e) and "psql" in e for e in _pg.argv_log),
       (_pg.json or {}).get("libs", {}).get("dbscheduler", {}).get("time_type"), (_pg.json or {}).get("libs", {}).get("dbscheduler", {}).get("nudge_ok"),
       _probe_leftovers("pg")), (0, True, "timestamp with time zone", True, []))
check("REQ-348: 정상 시 column_flags 는 빈 dict", {l: v["column_flags"] for l, v in _okj["libs"].items()}, {"jobrunr": {}, "dbscheduler": {}})

# ---- I1 교차 검증: 실제 프로브 출력을 inspect-batch 판정기에 먹인다
def _judge_with(startup_json, name="dbscheduler:send-mail"):
    d = Path(tempfile.mkdtemp(prefix="rdt-ib-", dir=_TMP)) / "p"
    shutil.copytree(_REPO / "tests/springboot-dbjob", d, ignore=shutil.ignore_patterns("target", ".bbtg"))
    env_dir = d / ".bbtg/artifacts/test-env"; env_dir.mkdir(parents=True)
    (env_dir / "dbjob-startup.json").write_text(json.dumps(startup_json), encoding="utf-8")
    r = subprocess.run([sys.executable, str(_REPO / "skills/inspect-batch/cli.py"), "--path", str(d), "--dbjob", name, "--no-save"], capture_output=True, text=True, timeout=300)
    return json.loads(r.stdout) if r.returncode == 0 else {"_error": r.stderr[-300:]}


_jb = _judge_with(_nb.json)
check("I1 교차: 비-Boot 실제 프로브 출력 → inspect-batch 주입 대상은 injection_unavailable: loader",
      (_jb.get("generation"), _jb.get("generation_reasons")), ("unsupported", ["injection_unavailable: loader"]))
_unp = dict(_ni.json)                                                   # Boot 인데 ⑤ 를 실행하지 않은 기록(override·json None)
_ju = _judge_with(_unp)
check("I1 교차: ⑤ 미실행 기록(override·json None) → injection_unavailable: unprobed (json 으로 오분류 금지)",
      (_ju.get("generation"), _ju.get("generation_reasons")), ("unsupported", ["injection_unavailable: unprobed"]))
_jf = _judge_with(_probe("fail-grant").json)
check("I2 교차: fatal 프로브 기록 → inspect-batch 는 프로브 없음 + 경고 (unprobed)",
      (_jf.get("generation_reasons"), any("치명 실패" in w for w in _jf.get("warnings", [])), (_jf.get("version") or {}).get("confirmed")),
      (["injection_unavailable: unprobed"], True, False))
_jn = _judge_with(_nd.json, "jobrunr:settle-daily")
check("I2 교차: nudge 실패 기록(비치명) → inspect-batch 가 그 lib 만 nudge_failed 로 소비", (_jn.get("generation"), [r.split(":")[0] for r in _jn.get("generation_reasons", [])]),
      ("unsupported", ["nudge_failed"]))

# ---- bind: bytes 바인딩은 값이 None(NULL) 일 때만
check("bind: bytes 파라미터 $data=None → NULL 리터럴",
      rdt.bind({"sql": "INSERT INTO t (a, b) VALUES (?, ?)", "params": [{"type": "string", "value": "$n"}, {"type": "bytes", "value": "$data"}]}, {"n": "x", "data": None}),
      "INSERT INTO t (a, b) VALUES ('x', NULL)")
try:
    rdt.bind({"sql": "SELECT ?", "params": [{"type": "bytes", "value": "$data"}]}, {"data": b"x"})
    _bad = "no-error"
except ValueError:
    _bad = "ValueError"
check("bind: bytes 파라미터에 실제 값은 거부", _bad, "ValueError")


# ---- --build-override (REQ-349)
BuildResult = collections.namedtuple("BuildResult", "rc out jar proj")


def _build_override(name):
    """시나리오 → BuildResult. 프로젝트에 픽스처 jar(또는 변형)를 복사해 --build-override 서브프로세스를 실행한다."""
    p = _proj(startup=None)
    (p / "target").mkdir(exist_ok=True)
    javac = JAVAC or "javac"
    if name == "no-dbs-on-classpath":
        with zipfile.ZipFile(FIXTURE_JAR[-1]) as zin, zipfile.ZipFile(p / "target" / "app.jar", "w") as zout:
            for info in zin.infolist():
                if not info.filename.startswith("BOOT-INF/lib/db-scheduler-"):
                    zout.writestr(info, zin.read(info.filename))
    else:
        shutil.copy2(FIXTURE_JAR[-1], p / "target" / "app.jar")
    if name == "javac-fail":
        fake = p / "fakejavac.sh"
        fake.write_text('#!/bin/sh\nif [ "$1" = "-version" ]; then echo "javac 17.0.1"; exit 0; fi\n'
                        'i=0; while [ $i -lt 60 ]; do echo "Foo.java:$i: error: boom $i"; i=$((i+1)); done >&2\nexit 1\n', encoding="utf-8")
        fake.chmod(0o755)
        javac = str(fake)
    r = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(p), "--docker-compose", "docker/docker-compose.yml",
                        "--build-override", "--javac", javac], capture_output=True, text=True, env=_env(p), timeout=180)
    jar = p / "docker" / "bbtg-override" / "override.jar"
    return BuildResult(r.returncode, r.stdout + r.stderr, jar if jar.is_file() and jar.stat().st_size > 10 else None, p)


def _jar_tf(jar):
    return zipfile.ZipFile(jar).namelist() if jar else []


_p = _proj(startup=None)
_r = _cli(_p, ["--build-override"] + (["--javac", JAVAC] if JAVAC else []))
check("REQ-349: 빌드 산출물 jar 없음 → exit 3 + 패키징 안내", (_r.rc, "jar" in _r.out), (3, True))
if not _JDK17:
    skip("REQ-349a~d", "JDK 17 없음 — 완료 판정 실행에서는 SKIP 금지(REQ-395)")
elif not FIXTURE_JAR:
    skip("REQ-349a~d", "픽스처 jar 없음 — mvn -q -f tests/springboot-dbjob/pom.xml -DskipTests package")
else:
    _bo = _build_override("ok")
    names = _jar_tf(_bo.jar)
    check("REQ-349a: build exit 0", _bo.rc, 0)
    check("REQ-349a: 클래스 목록", {"io/bbtg/override/BbtgOverrideConfig.class", "io/bbtg/override/NoopTaskScheduler.class",
                                    "io/bbtg/override/InvokeRunner.class", "io/bbtg/override/DbJobInvokeRunner.class"} <= set(names), True)
    check("REQ-349b: 3a 소스 포함", "io/bbtg/override/ListenerIsolationConfig.class" in names, True)
    check("REQ-349a: 소스 docker/bbtg-override/src 복사 (DbJobInvokeRunner·ListenerIsolationConfig 포함)",
          {"DbJobInvokeRunner.java", "ListenerIsolationConfig.java", "BbtgOverrideConfig.java"} <= {x.name for x in (_bo.proj / "docker/bbtg-override/src/io/bbtg/override").glob("*.java")}, True)
    _nd2 = _build_override("no-dbs-on-classpath")
    check("REQ-349c: db-scheduler jar 없이 컴파일", (_nd2.rc, "io/bbtg/override/DbJobInvokeRunner.class" in _jar_tf(_nd2.jar)), (0, True))
    _jf = _build_override("javac-fail")
    _err_lines = [l for l in _jf.out.splitlines() if "error:" in l]
    check("REQ-349d: javac 실패 exit 3 + 로그 tail", (_jf.rc, "error:" in _jf.out), (3, True))
    check("REQ-349d: 컴파일 로그 마지막 40줄만 출력 (마지막 줄 있음, 첫 줄 없음, 40줄 이하)",
          (any(l.endswith("boom 59") for l in _err_lines), any(l.endswith("boom 0") for l in _err_lines), len(_err_lines) <= 40), (True, False, True))
    _jp = _find_jdk_tool("javap")
    if _jp and _bo.jar:
        _v = subprocess.run([_jp, "-v", "-cp", str(_bo.jar), "io.bbtg.override.DbJobInvokeRunner"], capture_output=True, text=True)
        check("REQ-349: javap major version 61 (--release 17)", "major version: 61" in _v.stdout, True)


# ================================================================ 격리 lint (REQ-303 — 실행기 소스에 어댑터 리터럴 0)
from common_lib.dbjob_adapters import lint as _lint   # noqa: E402
check("REQ-303: run-dbjob-tests/cli.py 격리 lint 0건", [h for h in _lint.scan(_REPO, registry.ADAPTERS) if h[0] == "skills/run-dbjob-tests/cli.py"], [])

# ---------------------------------------------------------------- 정리 (RDT_DUMP=<시나리오,…> 이면 그 출력을 덤프 — 디버깅용)
for _name in [x for x in os.environ.get("RDT_DUMP", "").split(",") if x]:
    _d = _probe(_name[len("probe:"):]) if _name.startswith("probe:") else _run_scenario(_name)
    print("===== %s (rc=%s)\n%s" % (_name, _d.rc, _d.out))
shutil.rmtree(_TMP, ignore_errors=True)

# ---------------------------------------------------------------- REQ-600b: --build-override 사전 검사 분리 (4d Task 5)
def _bo_precheck_5(module, fail_name, javac_major_value, release):
    """run_build_override 를 가짜 build_override 로 실행 → (build_override 도달 여부, 출력). javac·jar 탐지는 monkeypatch."""
    import contextlib as _cl, io as _io, types as _ty
    reached = []

    class _Reached(Exception):
        pass

    def _fake_build(*args, **kwargs):
        reached.append((args, kwargs))
        raise _Reached()

    names = ("find_javac", "javac_major", "_build_ctx", "build_override")   # 4d Task 16: 빌드 판정·jar 탐색은 executor_build 컨텍스트(_build_ctx)
    saved = {name: getattr(module, name) for name in names}
    module.find_javac = lambda explicit="": "/fake/javac"
    module.javac_major = lambda javac: javac_major_value
    module._build_ctx = lambda *a, **k: _ty.SimpleNamespace(build="maven", module=None, find_jar=lambda: Path("app.jar"), artifact_dir=lambda: None,
                                                           artifact_hint=lambda: "target/app.jar", package_text=lambda: "mvn -q -DskipTests package")
    module.build_override = _fake_build
    out = _io.StringIO()
    try:
        with _cl.redirect_stdout(out):
            module.run_build_override(_ty.SimpleNamespace(javac="", java_release=release), Path(tempfile.mkdtemp()))
    except (_Reached, SystemExit):
        pass
    finally:
        for name, value in saved.items():
            setattr(module, name, value)
    return bool(reached), out.getvalue(), (reached[0][1].get("tool_major") if reached else None)


_bo_ok5 = _bo_precheck_5(rdt, "fail", 17, 8)
_bo_old5 = _bo_precheck_5(rdt, "fail", 11, 17)
_bo_r7 = _bo_precheck_5(rdt, "fail", 17, 7)
check("REQ-600b: --build-override precheck accepts release 8 with javac 17 (reaches build_override), rejects javac 11, rejects release 7",
      (_bo_ok5[0], _bo_ok5[2], _bo_old5[0], "17" in _bo_old5[1] and "javac 11" in _bo_old5[1], _bo_r7[0], "SUT 대상 Java 7 < 8" in _bo_r7[1]),
      (True, 17, False, True, False, True))
check("REQ-600b: rdt MIN_TOOL_JAVAC/MIN_TARGET_RELEASE split (17 / 8)", (rdt.MIN_TOOL_JAVAC, rdt.MIN_TARGET_RELEASE), (17, 8))

_b2_cls = registry.for_lib("jobrunr")[0]
_b2_sel = registry.select("jobrunr", _b2_cls.supported[0], 2)
check("REQ-586c: boot2 still blocked by runtime_boot_majors (green before and after)",
      (_b2_cls.runtime_boot_majors, any("spring-boot 2" in r for r in _b2_sel["generation_reasons"]), registry.select("jobrunr", _b2_cls.supported[0], 3)["generation_reasons"]),
      ((3,), True, []))

# 4d Task 16: 실행기 빌드 어댑터 이행 (REQ-599a·c·d, 604b, 589c, 600a — 공통 정의 common_lib/selftest_parts/executors.py)
from common_lib.selftest_parts import executors as _sp_exec  # noqa: E402
try:
    _sp_exec.run(check, _skips, "run-dbjob-tests")
    _sp_exec.run_final_fixes(check, "run-dbjob-tests")   # 4d 최종 리뷰 수정 (final-fix I-4·I-5)
except Exception:  # noqa: BLE001 — 미구현·회귀를 실패 한 줄로 남긴다 (traceback 꼬리)
    import traceback as _tb16
    check("Task 16 executor selftest part runs without exception (run-dbjob-tests)", _tb16.format_exc()[-1200:], None)

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed:
        print("  ❌ FAIL %s\n     actual=%r\n     expected=%r" % (name, actual, expected))
for name, reason in _skips:
    print("  SKIP  %s: %s" % (name, reason))
print("run-dbjob-tests selftest: %d/%d passed%s" % (ok, total, (", %d skipped" % len(_skips)) if _skips else ""))
sys.exit(0 if ok == total else 1)
