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
check("REQ-344f: 공유 매핑(사본 없음, #3)", rdt.exit_code is __import__("common_lib.shared_sut", fromlist=["exit_code"]).exit_code, True)
check("REQ-350a: HOOKS shared_suffixes == ('dbj',) (키 누락이면 공유 스키마 정확 일치 누수 검사가 조용히 꺼진다)", rdt.HOOKS.get("shared_suffixes"), ("dbj",))
check("REQ-344f: 같은 입력에서 run-listener-tests 와 같은 종료 코드 (130>3·1>4, 사망 0→1)",
      [rdt.exit_code(*x) for x in ((0, True, False, True), (1, False, False, True), (0, False, True, False), (3, False, True, False), (0, False, False, True))],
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
check("#4: 게이트 SQL argv 는 run 스키마 대상 -N -B", next((e[e.index("mysql"):e.index("mysql") + 7] for e in _gl if "SELECT COUNT(*) FROM scheduled_tasks" in _joined(e)), None),
      ["mysql", "-uroot", "-phunter2", DBJ, "-N", "-B", "-e"])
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

# ================================================================ 격리 lint (REQ-303 — 실행기 소스에 어댑터 리터럴 0)
from common_lib.dbjob_adapters import lint as _lint   # noqa: E402
check("REQ-303: run-dbjob-tests/cli.py 격리 lint 0건", [h for h in _lint.scan(_REPO, registry.ADAPTERS) if h[0] == "skills/run-dbjob-tests/cli.py"], [])

# ---------------------------------------------------------------- 정리 (RDT_DUMP=<시나리오,…> 이면 그 출력을 덤프 — 디버깅용)
for _name in [x for x in os.environ.get("RDT_DUMP", "").split(",") if x]:
    print("===== %s (rc=%s)\n%s" % (_name, _run_scenario(_name).rc, _run_scenario(_name).out))
shutil.rmtree(_TMP, ignore_errors=True)
ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed:
        print("  ❌ FAIL %s\n     actual=%r\n     expected=%r" % (name, actual, expected))
for name, reason in _skips:
    print("  SKIP  %s: %s" % (name, reason))
print("run-dbjob-tests selftest: %d/%d passed%s" % (ok, total, (", %d skipped" % len(_skips)) if _skips else ""))
sys.exit(0 if ok == total else 1)
