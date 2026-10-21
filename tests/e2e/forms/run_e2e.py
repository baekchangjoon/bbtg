#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""배치 실행 형태 확장 4a E2E 수용 테스트 (spec §12.3: E2E-F1·F2·F6·F11·F12·F13).

Docker + JDK17 + Maven 이 있는 로컬에서 실행한다. 케이스마다 자기 compose 프로젝트를 올리고 모든 종료 경로에서
`down -v --remove-orphans` 로 내린다. 각 단언은 `REQ-ID: 케이스 설명 ... PASS|FAIL` 형식이다.
외부 루프 테스트이므로 구현 전에는 FAIL(red)이 정상이다 — 단언을 약화하지 않는다.

모드: --all (F1 F2 F6 F11 F12) / --regression (F13) / --case <id> (반복) / --self-check (Docker 불필요)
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
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
SKILLS = REPO / "skills"
PLAIN = REPO / "tests" / "spring-batch-plain"
RESIDENT = REPO / "tests" / "springboot-resident"
STATIC = REPO / "tests" / "forms-static"
EX_F2 = REPO / "examples" / "forms" / "f2"
EX_F6A = REPO / "examples" / "forms" / "f6a"
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
PROJECT = {"f2": "bbtg-e2e-f2-" + RUN_ID, "f6": "bbtg-e2e-f6-" + RUN_ID}
COMPOSE_FILE = "docker/docker-compose.yml"
ADMIN_USER, ADMIN_PASS = "root", "root_pass"
WIREMOCK = "http://localhost:9091"
PLAIN_DB = ("jdbc:mysql://localhost:13307/plaindb?connectionTimeZone=UTC", "plain_user", "plain_pass", "plaindb")
RES_DB = ("jdbc:mysql://localhost:13307/residentdb?connectionTimeZone=UTC", "resident_user", "resident_pass", "residentdb")
JAVA_HOME_CANDIDATE = "/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home"
BUDGET = 1800                                                 # REQ-596a: --all(F1 F2 F6 F11 F12) 상한
CASE_BUDGET = {"f1": 10, "f2": 90, "f6": 210, "f11": 10, "f12": 10}     # 참고값(INFO) — 2026-10-21 첫 --all 실측 f1 5·f2 59·f6 136·f11 2·f12 0초의 1.5배(10초 올림)
# ↑ 케이스별 참고 상한 — 강제하지 않는다(3b 와 같음, 결과는 INFO 줄). 강제는 BUDGET(REQ-596, --all 합계) 하나뿐.
#   값은 Task 17 Step 5b 에서 첫 green --all 실측의 약 1.5배로 정했다. 부분 단계 시한은 케이스 상한이 아니라
#   남은 전체 예산(BUDGET - 경과, 하한 SH_MIN_TIMEOUT)으로 자른다 (Task 17 fix round 1).
SH_MIN_TIMEOUT = 30                                           # 남은 전체 예산이 이보다 작아도 부분 단계에 최소 이만큼 준다
DOWN_TIMEOUT = 300                                            # compose down — 예산과 무관한 고정 시한 (정리가 잘리지 않게)
RUN_START = {"t": None}                                       # main 이 케이스 루프 시작 시각을 넣는다
EXISTING = ("springboot-batch", "springboot-scheduled", "springboot-listener", "springboot-dbjob")
EXISTING_FORMS = {"springboot-batch": {"batch_job": ("F1", "terminating"), "runner": ("F1r", "terminating")},
                  "springboot-scheduled": {"quartz_job": ("F4", "resident"), "scheduled_method": (("F6b", "F6c"), "resident")},
                  "springboot-listener": {"message_listener": ("ext", "resident"),
                                          "scheduled_method": (("F6b", "F6c"), "resident")},     # OutboxPublisher#publishPending
                  "springboot-dbjob": {"db_job": ("ext", "resident")}}
# 실제 --list 에 반드시 나타나야 하는 kind (2026-10-20 실측). EXISTING_FORMS 는 허용 상한, 이것은 하한 — scheduled 에는 batch_job·runner 행이 없다.
EXISTING_REQUIRED_KINDS = {"springboot-batch": {"batch_job", "runner"}, "springboot-scheduled": {"scheduled_method", "quartz_job"},
                           "springboot-listener": {"message_listener", "scheduled_method"}, "springboot-dbjob": {"db_job"}}
PL = "com.example.plain."
CLJR = "org.springframework.batch.core.launch.support.CommandLineJobRunner"
F2_EXPECT = {   # 진입점 → (form, launch.runtime_main.main, args_format, via 집합, generation, 사유 접두)
    "settle": ("F2", PL + "SettleMain", "<jobName> k=v...", {"jvm_sysprop"}, "supported", None),
    "archiveJob": ("F2", CLJR, "<xml> <jobId> k=v...", {"jvm_sysprop"}, "supported", None),
    "legacyExport": ("F2", PL + "LegacyMain", "k=v...", {"overlay_file"}, "supported", None),
    "strictExport": ("F2", PL + "StrictMain", "k=v...", {"jvm_sysprop"}, "supported", None),       # 정적 판정 — 프로브 후 override_unverified
    "fixedMain": ("F2", PL + "FixedMain", "k=v...", {"jvm_sysprop"}, "unsupported", "trigger_unavailable:"),
}
F2_CLASSES = ("SettleBatchBlackBoxTest", "ArchiveJobBatchBlackBoxTest", "LegacyExportBatchBlackBoxTest")
RP = "com.example.resident.loop."
F6A_EXPECT = {  # 진입점 → (observe.target, hook, threading)
    RP + "HeartbeatRunner#run": ({"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}, "runner", "threaded"),
    RP + "OutboxPoller#start": ({"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}, "post_construct", "threaded"),
    RP + "MetricsReporter#onReady": ({"kind": "db_write", "table": "metrics_snapshot", "access": "insert", "predicate": None}, "ready", "inline"),
}
F6A_CLASSES = ("HeartbeatRunnerRunScheduledBlackBoxTest", "OutboxPollerStartScheduledBlackBoxTest", "MetricsReporterOnReadyScheduledBlackBoxTest")
F6A_METHODS = {"HeartbeatRunnerRunScheduledBlackBoxTest": {"happyPath_run_observed", "periodShrink_run_twice"},
               "OutboxPollerStartScheduledBlackBoxTest": {"happyPath_start_observed"},
               "MetricsReporterOnReadyScheduledBlackBoxTest": {"happyPath_onReady_observed"}}
CLEANUP = "com.example.resident.schedule.CleanupScheduler#purge"
STATIC_EXPECT = {   # forms-static 앱 → (대상 진입점 이름 또는 "*"(모든 진입점), 사유 접두)
    "runtime-conflict": ("*", "runtime_unknown:"),
    "remote-config": ("*", "config_source_dynamic:"),
    "overlap-loops": ("*", "coexisting_conflict:"),
    "runner-inline": ("com.example.st.TickerListener#onReady", "trigger_unavailable:"),
    "postconstruct-inline": ("*", "trigger_unavailable:"),
    "ready-ready-unordered": ("*", "trigger_unavailable:"),
    "job-operator": ("*", "form_unknown:"),
    "hardcoded-jdbc": ("*", "jdbc_url_hardcoded:"),
    "fs-config": ("*", "config_source_dynamic:"),
    "read-only-loop": ("*", "trigger_unavailable:"),
}
NOT_OBSERVED_RX = re.compile(r"resident effect not observed within \d+s")
EXITED_RX = re.compile(r"SUT exited before effect \(exit \d+\)")
RESULTS = []
CURRENT = {"case": None}                                   # sh() 시한 상한용 — main 루프가 케이스마다 바꾼다
SESSION_RUN_IDS = {RUN_ID}
SESSION_PROJECTS = set()
CASE_TIMES = {}
DOCKER_USED = {"on": False}


def log(req_ids, case, msg, status):
    line = "%s: %s %s ... %s" % (",".join(req_ids), case, msg, status)
    print(line, flush=True)
    RESULTS.append({"reqs": req_ids, "case": case, "msg": msg, "status": status})


def verdict(errs):
    return "PASS" if not errs else "FAIL %s" % errs


def sh(cmd, cwd, timeout=1800, env=None, input_text=None, budgeted=True):
    """부분 단계 실행. budgeted 이고 --all 예산 대상 케이스(CASE_BUDGET 키)이면 시한 ≤ max(SH_MIN_TIMEOUT, BUDGET - 경과).
    케이스 상한(CASE_BUDGET)으로는 자르지 않는다 — 그 값은 INFO 참고값이다 (spec §634). F13 등 예산 밖 케이스는 그대로."""
    if budgeted and CURRENT["case"] in CASE_BUDGET and RUN_START["t"] is not None:
        timeout = min(timeout, max(SH_MIN_TIMEOUT, int(BUDGET - (time.time() - RUN_START["t"]))))
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **(env or {})}, input=input_text)


def java_env():
    home = os.environ.get("BBTG_E2E_JAVA_HOME") or (JAVA_HOME_CANDIDATE if Path(JAVA_HOME_CANDIDATE).exists() else "")
    return {"JAVA_HOME": home, "PATH": home + "/bin:" + os.environ.get("PATH", "")} if home else {}


def extract_json(text):
    i = (text or "").find("{")
    if i < 0:
        return {}
    try:
        return json.JSONDecoder().raw_decode(text[i:])[0]
    except ValueError:
        return {}


def dig(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def ib(path, *args):
    p = sh([sys.executable, SKILLS / "inspect-batch" / "cli.py", "--path", path] + list(args), REPO, timeout=300)
    return p.returncode, extract_json(p.stdout), p.stdout + p.stderr


def reasons_of(row):
    return list(row.get("generation_reasons") or [])


def prepare_workspace(kind: str) -> Path:
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-%s-%s" % (kind, RUN_ID))
    try:
        return _prepare_workspace(kind)
    except BaseException:
        shutil.rmtree(ws, ignore_errors=True)             # 실패한 준비의 작업공간을 남기지 않는다 (#7)
        raise


def _prepare_workspace(kind: str) -> Path:
    """fixture + 고정 산출물 → 스크래치 git 저장소 (clean). kind = 'f2' | 'f6'."""
    fixture, example = (PLAIN, EX_F2) if kind == "f2" else (RESIDENT, EX_F6A)
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-%s-%s" % (kind, RUN_ID))
    if ws.exists():
        shutil.rmtree(ws)
    shutil.copytree(fixture, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for sub in ("docker", "src/test", ".bbtg"):
        if (example / sub).exists():
            shutil.copytree(example / sub, ws / sub, dirs_exist_ok=True)
    (ws / ".gitignore").write_text("target/\ndocker/jacoco-*\ndocker/bbtg-overlay/\n.bbtg/artifacts/\n", encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "fixture + frozen artifacts"]):
        r = sh(g + args, ws)
        if r.returncode != 0:
            raise RuntimeError("git %s: %s" % (args[0], r.stderr[-400:]))
    r = sh(["mvn", "-q", "-B", "-DskipTests", "package"], ws, timeout=1200, env=java_env())
    if r.returncode != 0:
        raise RuntimeError("mvn package: %s" % (r.stdout + r.stderr)[-1500:])
    return ws


def compose(ws, kind, *args, timeout=900, input_text=None):
    SESSION_PROJECTS.add(PROJECT[kind])
    DOCKER_USED["on"] = True
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", PROJECT[kind]] + list(args), ws, timeout=timeout, input_text=input_text)


def down(ws, kind):
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", PROJECT[kind], "down", "-v", "--remove-orphans"], ws, timeout=DOWN_TIMEOUT, budgeted=False)


TMP_DIRS = []


def mk_tmp(prefix="bbtg-e2e-"):
    """mkdtemp + 등록 — main 의 finally(teardown_all)·self_check 끝에서 cleanup_tmp() 가 지운다 (#7)."""
    d = tempfile.mkdtemp(prefix=prefix)
    TMP_DIRS.append(d)
    return d


def cleanup_tmp():
    while TMP_DIRS:
        shutil.rmtree(TMP_DIRS.pop(), ignore_errors=True)


def leaked_containers(rid):
    p = subprocess.run(["docker", "ps", "-aq", "--filter", "label=bbtg.run=%s" % rid], capture_output=True, text=True, timeout=60)
    if p.returncode != 0:                                 # docker 실패를 '누수 0' 으로 읽지 않는다 (#4)
        raise RuntimeError("docker ps rc=%s %s" % (p.returncode, p.stderr[-200:]))
    return p.stdout.split()


def probe_leaks(rids):
    """`--probe-forms` 컨테이너는 bbtg.run 이 아니라 bbtg.probe=<schema>·bbtg.probe.run=<RUN_ID> 라벨을 단다 (Task 12).
    label=bbtg.probe 전체를 조회하고, 이 세션 RUN_ID 의 것(bbtg.probe.run ∈ rids 또는 스키마 접두 bbtg_probe_<run12>_)만 누수로 본다."""
    p = subprocess.run(["docker", "ps", "-a", "--filter", "label=bbtg.probe", "--format", '{{.ID}} {{.Label "bbtg.probe"}} {{.Label "bbtg.probe.run"}}'],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:                                 # docker 실패를 '누수 0' 으로 읽지 않는다 (#4)
        raise RuntimeError("docker ps (bbtg.probe) rc=%s %s" % (p.returncode, p.stderr[-200:]))
    prefixes = tuple("bbtg_probe_%s_" % re.sub(r"[^a-z0-9]", "", r.lower())[:12] for r in rids)
    out = []
    for line in p.stdout.splitlines():
        cid, schema, run = (line.split(" ") + ["", "", ""])[:3]
        if cid and (run in rids or schema.startswith(prefixes)):
            out.append(cid)
    return out


def project_leaks():
    p = subprocess.run(["docker", "compose", "ls", "-a", "--format", "json"], capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError("docker compose ls rc=%s %s" % (p.returncode, p.stderr[-200:]))
    names = [x.get("Name", "") for x in json.loads(p.stdout or "[]")]
    return [n for n in names if n in SESSION_PROJECTS]


def source_unchanged(ws) -> list:
    """REQ-535a: fixture 의 src/main·pom.xml·resources 가 그대로인가 (src/test·docker·.bbtg·target 은 제외)."""
    r = sh(["git", "status", "--porcelain", "--", "src/main", "pom.xml", "build.gradle", "build.gradle.kts"], ws)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


def surefire(ws) -> dict:
    """target/surefire-reports/TEST-*.xml → {(class 단순명, method): (status, message)} (status: pass|fail|error|skip)."""
    out = {}
    for f in sorted((ws / "target" / "surefire-reports").glob("TEST-*.xml")):
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            continue
        for tc in root.iter("testcase"):
            cls = (tc.get("classname") or "").rsplit(".", 1)[-1]
            status, msg = "pass", ""
            for tag in ("failure", "error", "skipped"):
                el = tc.find(tag)
                if el is not None:
                    status = {"failure": "fail", "error": "error", "skipped": "skip"}[tag]
                    msg = (el.get("message") or "") + "\n" + (el.text or "")
            out[(cls, tc.get("name"))] = (status, msg)
    return out


def clear_reports(ws):
    shutil.rmtree(ws / "target" / "surefire-reports", ignore_errors=True)


def overlay_residue(ws) -> list:
    d = ws / "docker" / "bbtg-overlay"
    return sorted(p.name for p in d.iterdir() if p.is_dir() and (p.name.startswith("T" + RUN_ID) or p.name.startswith("PROBE-"))) if d.is_dir() else []


def java_bin():
    home = java_env().get("JAVA_HOME")
    return str(Path(home) / "bin" / "java") if home else "java"


def load_rbj():
    """run-batch-job cli 모듈(스킬 코드 — 다른 E2E 모듈이 아니다). forms_sys_props 로 실제 실행과 같은 sys props 를 얻는다."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("e2e_rbj", SKILLS / "run-batch-job" / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mysql(ws, kind, sql, db=""):
    return compose(ws, kind, "exec", "-T", "db", "mysql", "-u" + ADMIN_USER, "-p" + ADMIN_PASS, "-N", "-B", "-e", sql, *([db] if db else []), timeout=120)


def case_f1(_ws=None):
    # 기존 4 fixture: 골든(REQ-594a) + form·lifecycle 기대값(REQ-502a)
    g = sh([sys.executable, REPO / "tests" / "forms_golden.py", "--compare", "inspect"], REPO, timeout=600)
    log(["REQ-594a", "REQ-594b"], "E2E-F1", "existing 4 fixtures golden (new fields stripped)", verdict([] if g.returncode == 0 else [g.stdout[-800:]]))
    for name in EXISTING:
        rc_l, d, _out = ib(REPO / "tests" / name, "--list", "--no-save")
        errs = [] if rc_l == 0 else ["--list rc=%s" % rc_l]
        seen_kinds = {r.get("kind") for r in d.get("entry_points", [])}
        errs += ["kind never listed: %s" % k for k in sorted(EXISTING_REQUIRED_KINDS[name] - seen_kinds)]
        for row in d.get("entry_points", []):
            want = EXISTING_FORMS[name].get(row["kind"])
            if want is None:
                errs.append("unexpected kind %s" % row["kind"])
                continue
            forms_ok = row.get("form") in (want[0] if isinstance(want[0], tuple) else (want[0],))
            if not forms_ok or row.get("lifecycle") != want[1] or row.get("runtime") != "boot":
                errs.append("%s: %s/%s/%s" % (row["name"], row.get("runtime"), row.get("form"), row.get("lifecycle")))
        log(["REQ-502a", "REQ-501a", "REQ-513b"], "E2E-F1", "%s form/lifecycle/runtime" % name, verdict(errs))
    # spring-batch-plain (REQ-501b, 502a, 504a·b, 505a, 510a·b, 521a)
    _rc, d, out = ib(PLAIN, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == sorted(F2_EXPECT) else ["entries=%s" % sorted(rows)]
    for name, (form, main, fmt, vias, gen, prefix) in F2_EXPECT.items():
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"), dig(e, "launch", "runtime_main", "main"),
               dig(e, "launch", "runtime_main", "args_format"), {o.get("via") for o in e.get("overrides") or []}, e.get("generation"))
        if got != ("spring", form, "batch_job", "terminating", main, fmt, vias, gen):
            errs.append("%s: %s" % (name, got))
        if prefix and not any(r.startswith(prefix) for r in reasons_of(e)):
            errs.append("%s reasons=%s" % (name, reasons_of(e)))
    log(["REQ-501b", "REQ-502a", "REQ-504a", "REQ-504b", "REQ-505a", "REQ-510a", "REQ-510b", "REQ-521a"], "E2E-F1", "spring-batch-plain F2 rows", verdict(errs))
    # springboot-resident (REQ-501a, 502a, 505a, 513a)
    _rc, d, out = ib(RESIDENT, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = []
    for name, (target, hook, threading) in F6A_EXPECT.items():
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"), dig(e, "observe", "target"), dig(e, "loop", "hook"),
               dig(e, "loop", "threading"), e.get("generation"))
        if got != ("boot", "F6a", "resident_loop", "resident", target, hook, threading, "supported"):
            errs.append("%s: %s" % (name, got))
    c = rows.get(CLEANUP) or {}
    if (c.get("form"), c.get("lifecycle")) != ("F6b", "resident"):
        errs.append("CleanupScheduler: %s/%s" % (c.get("form"), c.get("lifecycle")))
    if any(e.get("kind") == "runner" for e in rows.values()):
        errs.append("runner rows remain: %s" % [n for n, e in rows.items() if e.get("kind") == "runner"])
    log(["REQ-501a", "REQ-502a", "REQ-505a", "REQ-513a", "REQ-513b"], "E2E-F1", "springboot-resident F6a rows", verdict(errs))
    # forms-static 10 앱 (REQ-503a) + plain-java (REQ-501c)
    errs = []
    for app, (target, prefix) in STATIC_EXPECT.items():
        rc, d, out = ib(STATIC / app, "--list", "--no-save")
        rows = d.get("entry_points", [])
        pick = rows if target == "*" else [r for r in rows if r["name"] == target]
        if not pick or any(r.get("generation") != "unsupported" or not any(x.startswith(prefix) for x in reasons_of(r)) for r in pick):
            errs.append("%s: %s" % (app, [(r["name"], r.get("generation"), reasons_of(r)) for r in rows]))
    log(["REQ-503a"], "E2E-F1", "forms-static unsupported reasons", verdict(errs))
    rc, _d, out = ib(STATIC / "plain-java", "--list", "--no-save")
    log(["REQ-501c"], "E2E-F1", "plain-java runtime=plain (no entry point)", verdict([] if rc == 2 and "runtime=plain" in out else ["rc=%s %s" % (rc, out[-300:])]))


def run_batch_job(ws, classes, extra=(), timeout=1800):
    cmd = [sys.executable, SKILLS / "run-batch-job" / "cli.py", "--project-dir", ".", "--docker-compose", COMPOSE_FILE,
           "--project-name", PROJECT["f2"], "--base-package", "com.example.plain", "--db-url", PLAIN_DB[0], "--db-user", PLAIN_DB[1],
           "--db-password", PLAIN_DB[2], "--wiremock-url", WIREMOCK, "--run-id", RUN_ID, "--skip-package"]
    if classes:
        cmd += ["--test-classes", classes]
    return sh(cmd + list(extra), ws, timeout=timeout, env=java_env())


def case_f2(ws):
    errs = []
    p = sh([sys.executable, SKILLS / "prepare-test-env" / "cli.py", "--path", ".", "--resolve-classpath"], ws, timeout=900, env=java_env())
    rt = json.loads((ws / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8")) if (ws / ".bbtg/artifacts/test-env/runtime.json").exists() else {}
    env_out = extract_json(p.stdout)
    frozen_compose = (ws / COMPOSE_FILE).read_text(encoding="utf-8") if (ws / COMPOSE_FILE).exists() else ""
    frozen_docker = (ws / "docker/Dockerfile").read_text(encoding="utf-8") if (ws / "docker/Dockerfile").exists() else ""
    errs = [] if (p.returncode, rt.get("runtime"), rt.get("strategy"), (ws / "target/bbtg-lib").is_dir()) == (0, "spring", "copy_dependencies", True) else \
        ["rc=%s runtime.json=%s" % (p.returncode, rt)]
    if dig(env_out, "recipes", "compose_batch_plain") != frozen_compose or dig(env_out, "recipes", "dockerfile_batch_plain") != frozen_docker:
        errs.append("recipe != frozen docker files")
    log(["REQ-526a", "REQ-526b"], "E2E-F2", "prepare-test-env --resolve-classpath copy_dependencies + recipe == frozen", verdict(errs))
    for name in F2_EXPECT:
        ib(ws, "--job", name)
    up = compose(ws, "f2", "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    pr = run_batch_job(ws, "", ["--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS])
    probe = json.loads((ws / ".bbtg/artifacts/test-env/forms-probe.json").read_text(encoding="utf-8")) if (ws / ".bbtg/artifacts/test-env/forms-probe.json").exists() else {}
    got = {k: dig(probe, "entries", k, "verified") for k in ("settle", "archiveJob", "legacyExport", "strictExport")}
    log(["REQ-525a", "REQ-525c", "REQ-540d"], "E2E-F2", "forms-probe verified settle/archive/legacy true, strict false, exit 1 (one unverified), jar sha256 recorded",
        verdict([] if got == {"settle": True, "archiveJob": True, "legacyExport": True, "strictExport": False} and pr.returncode == 1
                and len(probe.get("jar_sha256") or "") == 64 else ["rc=%s %s %s" % (pr.returncode, got, pr.stdout[-800:])]))
    left = mysql(ws, "f2", "SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME LIKE 'bbtg\\_probe\\_%'; SELECT COUNT(*) FROM mysql.user WHERE user LIKE 'bbtg\\_probe\\_%'")
    reg = sorted(p.name for p in (ws / ".bbtg/artifacts/test-env/probe-resources").glob("*.json"))
    log(["REQ-595a"], "E2E-F2", "probe schema/account removed + cleanup registry empty + no PROBE-* overlay",
        verdict(([] if left.stdout.split() == ["0", "0"] else [left.stdout + left.stderr]) + reg + [x for x in overlay_residue(ws) if x.startswith("PROBE-")]))
    _rc, d, out = ib(ws, "--list")
    strict = next((e for e in d.get("entry_points", []) if e["name"] == "strictExport"), {})
    log(["REQ-525d"], "E2E-F2", "strictExport → override_unverified on re-run --list",
        verdict([] if strict.get("generation") == "unsupported" and any(r.startswith("override_unverified:") for r in reasons_of(strict)) else [reasons_of(strict)]))
    for name in F2_EXPECT:
        ib(ws, "--job", name)                                    # 프로브 반영 batch-map 저장
    clear_reports(ws)
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID
    r = run_batch_job(ws, ",".join(F2_CLASSES))
    res = surefire(ws)
    expect = {("SettleBatchBlackBoxTest", "happyPath_settle_completes"), ("ArchiveJobBatchBlackBoxTest", "happyPath_archiveJob_completes"),
              ("ArchiveJobBatchBlackBoxTest", "errorPath_archiveJob_badRow_failed"), ("LegacyExportBatchBlackBoxTest", "happyPath_legacyExport_completes")}
    bad = sorted("%s#%s=%s" % (k[0], k[1], res.get(k, ("missing",))[0]) for k in expect if res.get(k, ("missing",))[0] != "pass")
    log(["REQ-530a", "REQ-526a", "REQ-551a", "REQ-550a", "REQ-540a"], "E2E-F2", "F2 tests green (different mains on one batch service)",
        verdict(bad + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1200:])])))
    log(["REQ-530b", "REQ-553a"], "E2E-F2", "archiveJob failure scenario observes exit 1 + STATUS=FAILED",
        verdict([] if res.get(("ArchiveJobBatchBlackBoxTest", "errorPath_archiveJob_badRow_failed"), ("missing",))[0] == "pass" else ["archive failure test not green"]))
    records = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(run_dir.glob("T*.json"))] if run_dir.is_dir() else []
    rec_errs = [] if records and all({"tid", "exit_code", "started_at", "ended_at", "state", "forced", "leak"} <= set(x) for x in records) else ["records=%d" % len(records)]
    log(["REQ-551b"], "E2E-F2", "run records keep 1~3b format + forced/leak", verdict(rec_errs))
    blob = "\n".join(f.read_text(encoding="utf-8") for f in run_dir.glob("*.json")) + r.stdout + r.stderr if run_dir.is_dir() else r.stdout
    pw_evidence = [] if records and r.stdout.strip() else ["no evidence the run executed (records=%d stdout_len=%d)" % (len(records), len(r.stdout.strip()))]
    log(["REQ-523a"], "E2E-F2", "test DB password never in plain text (run records + runner output)", verdict(pw_evidence + ([] if PLAIN_DB[2] not in blob else ["plain_pass leaked"])))
    execs = list((ws / "docker/jacoco-output").glob("batch-T%s*.exec" % RUN_ID))
    log(["REQ-523b"], "E2E-F2", "JaCoCo exec created alongside -D props", verdict([] if execs else ["no exec"]))
    ov_evidence = [] if (ws / "docker" / "bbtg-overlay").is_dir() else ["overlay root never created — no evidence overlay was used"]
    log(["REQ-524a", "REQ-552b"], "E2E-F2", "legacyExport overlay dir removed", verdict(ov_evidence + overlay_residue(ws)))
    wm = subprocess.run(["curl", "-s", WIREMOCK + "/__admin/requests"], capture_output=True, text=True, timeout=60)
    urls = [x.get("request", {}).get("url", "") for x in (extract_json(wm.stdout).get("requests") or [])]
    log(["REQ-541a", "REQ-525c"], "E2E-F2", "all WireMock requests under /t/<tid>/",
        verdict([] if urls and all(u.startswith("/t/T" + RUN_ID) for u in urls) else ["urls=%s" % urls[:5]]))
    # JVM 옵션 위치(REQ-523a): BatchLauncher 가 실제로 조립한 명령을 본다 — run-batch-job.forms_sys_props 가 만든 sys props 그대로 dry-run
    fprops, fenv, ferrs = load_rbj().forms_sys_props(ws, ws / "docker", RUN_ID, [])     # 비밀이 든 값은 env 로 (spec §18 E-20)
    dtid = "T%sDRY1" % RUN_ID
    dry = sh([java_bin()] + fprops + ["-Dtest.run.id=" + RUN_ID, "-cp", ws / "target" / "test-classes", "com.example.plain.blackbox.BatchLauncher",
              "--dry-run", dtid, PL + "SettleMain", "settle", "bbtg.tid=" + dtid], ws, timeout=120, env=fenv)
    toks = [t for t in dry.stdout.split("\n") if t]
    jto = next((t for t in toks if t.startswith("ENV JAVA_TOOL_OPTIONS=")), "")     # dry-run: env 줄(마스킹) 먼저, 그다음 argv 토큰
    argv = [t for t in toks if not t.startswith("ENV ")]
    after = argv[argv.index("batch") + 1:] if "batch" in argv else []
    ok_cmd = (not ferrs and "-Dbatch.db.url=jdbc:mysql://db:3306/" in jto and after == [PL + "SettleMain", "settle", "bbtg.tid=" + dtid]
              and not any("-D" in x for x in argv) and "-e" in argv and argv[argv.index("-e") + 1] == "JAVA_TOOL_OPTIONS"
              and PLAIN_DB[2] not in dry.stdout + " ".join(str(x) for x in fprops))
    log(["REQ-523a"], "E2E-F2", "BatchLauncher-built command: -D only in JAVA_TOOL_OPTIONS env (argv has -e JAVA_TOOL_OPTIONS name only, no DB password), app args = main + job + bbtg.tid",
        verdict([] if ok_cmd else ["errs=%s jto_has_db=%s after=%s rc=%s %s" % (ferrs, "-Dbatch.db.url=" in jto, after, dry.returncode, dry.stderr[-300:])]))
    net = subprocess.run(["docker", "network", "inspect", "-f", "{{.Internal}}", PROJECT["f2"] + "_bbtg-sandbox"], capture_output=True, text=True, timeout=60)
    def tcp(target):                                  # DNS 가 아니라 TCP 연결을 본다 (G-I3) — 1 = 연결 실패, 124 = 5초 시한, 0 = 연결됨
        return compose(ws, "f2", "run", "--rm", "--no-deps", "--label", "bbtg.run=" + RUN_ID, "--entrypoint", "bash", "batch", "-c",
                       "timeout 5 bash -c '</dev/tcp/%s'" % target, timeout=120).returncode
    egress, control = tcp("1.1.1.1/443"), tcp("db/3306")
    cfgp = sh(["docker", "compose", "-f", COMPOSE_FILE, "--profile", "batch", "config", "--format", "json"], ws, timeout=120)   # 실제 compose 모델 (I1)
    model = extract_json(cfgp.stdout)
    bnets = sorted(dig(model, "services", "batch", "networks") or {})
    log(["REQ-526d"], "E2E-F2", "real `docker compose --profile batch config`: batch only on internal bbtg-sandbox",
        verdict([] if cfgp.returncode == 0 and bnets == ["bbtg-sandbox"] and dig(model, "networks", "bbtg-sandbox", "internal") is True
                else ["rc=%s nets=%s %s" % (cfgp.returncode, bnets, cfgp.stderr[-300:])]))
    log(["REQ-526d"], "E2E-F2", "sandbox internal; TCP 1.1.1.1:443 fails (rc 1|124) while db:3306 connects (control); DNS not judged",
        verdict([] if net.stdout.strip() == "true" and egress in (1, 124) and control == 0 else ["internal=%s egress_rc=%s control_rc=%s" % (net.stdout.strip(), egress, control)]))
    log(["REQ-535a"], "E2E-F2", "fixture source untouched", verdict(source_unchanged(ws)))
    # F2b: -Pshaded → runnable_jar
    b = sh(["mvn", "-q", "-B", "-Pshaded", "-DskipTests", "package"], ws, timeout=1200, env=java_env())
    p2 = sh([sys.executable, SKILLS / "prepare-test-env" / "cli.py", "--path", ".", "--resolve-classpath"], ws, timeout=900, env=java_env())
    rt2 = json.loads((ws / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    (ws / "docker/Dockerfile").write_text(dig(extract_json(p2.stdout), "recipes", "dockerfile_batch_plain") or "", encoding="utf-8")
    (ws / COMPOSE_FILE).write_text(dig(extract_json(p2.stdout), "recipes", "compose_batch_plain") or "", encoding="utf-8")   # runnable_jar 엔트리포인트로 실제 실행 (#21)
    compose(ws, "f2", "build", "batch", timeout=900)
    stale = run_batch_job(ws, "SettleBatchBlackBoxTest")              # 재빌드로 jar 해시가 바뀜 → 이전 프로브 결과로는 실행하지 않는다 (S-I5)
    log(["REQ-525d"], "E2E-F2", "after rebuild, run-batch-job refuses stale forms-probe (exit 3, sha256 mismatch)",
        verdict([] if stale.returncode == 3 and "sha256" in stale.stdout else ["rc=%s %s" % (stale.returncode, stale.stdout[-600:])]))
    pr2 = run_batch_job(ws, "", ["--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS])
    for name in F2_EXPECT:
        ib(ws, "--job", name)
    clear_reports(ws)
    r2 = run_batch_job(ws, "SettleBatchBlackBoxTest")
    ok = b.returncode == 0 and pr2.returncode == 1 and rt2.get("strategy") == "runnable_jar" and rt2.get("entrypoint") == ["java", "-cp", "/bbtg-overlay:/app/app.jar"] and surefire(ws).get(("SettleBatchBlackBoxTest", "happyPath_settle_completes"), ("x",))[0] == "pass"
    log(["REQ-526a"], "E2E-F2", "F2b -Pshaded → runnable_jar, settle green", verdict([] if ok else ["strategy=%s rc=%s %s" % (rt2.get("strategy"), r2.returncode, r2.stdout[-800:])]))


def run_scheduled_job(ws, classes, extra=(), timeout=1800):
    cmd = [sys.executable, SKILLS / "run-scheduled-job" / "cli.py", "--project-dir", ".", "--docker-compose", COMPOSE_FILE,
           "--project-name", PROJECT["f6"], "--base-package", "com.example.resident", "--db-url", RES_DB[0], "--db-user", RES_DB[1],
           "--db-password", RES_DB[2], "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--wiremock-url", WIREMOCK,
           "--run-id", RUN_ID, "--skip-package"]
    if classes:
        cmd += ["--test-classes", classes]
    return sh(cmd + list(extra), ws, timeout=timeout, env=java_env())


def independent_f6(ws) -> list:
    """S-I8: 생성 테스트와 독립된 관측. E2E 가 직접 스키마를 만들고 batch-map 의 인자로 SUT 를 띄워 동거 무력화(REQ-542a)와
    외부 호출 접두(REQ-525c·541a)를 DB·WireMock 에서 직접 센다 — 테스트가 통과했다는 사실을 다시 읽지 않는다."""
    schema, name, tid = "bbtg_e2e_obs_%s" % RUN_ID, "bbtg-%s-obs" % RUN_ID, "OBS%s" % RUN_ID
    bm = json.loads((ws / ".bbtg/artifacts/batch-map/heartbeat-runner-run.json").read_text(encoding="utf-8"))
    errs = []
    try:
        for sql in ("CREATE DATABASE `%s`" % schema, "GRANT ALL ON `%s`.* TO '%s'@'%%'" % (schema, RES_DB[1])):
            r = mysql(ws, "f6", sql)
            if r.returncode != 0:
                return ["obs schema: %s" % r.stderr[-300:]]
        ddl = (ws / "docker/init-db/00-init-schema.sql").read_text(encoding="utf-8")
        compose(ws, "f6", "exec", "-T", "db", "mysql", "-u" + ADMIN_USER, "-p" + ADMIN_PASS, schema, timeout=120, input_text=ddl)
        mysql(ws, "f6", "INSERT INTO purge_queue (created_at) VALUES (NOW(3) - INTERVAL 2 DAY), (NOW(3) - INTERVAL 3 DAY); "
                        "INSERT INTO outbox (payload, status) VALUES ('{\"id\":\"obs\"}', 'PENDING')", schema)
        args = list((bm.get("trigger") or {}).get("overrides") or []) + [
            "--spring.datasource.url=jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % schema, "--partner.base-url=http://wiremock:8080/t/%s" % tid]
        up = compose(ws, "f6", "run", "-d", "--name", name, "--label", "bbtg.run=" + RUN_ID, "scheduled", *args, timeout=300)
        if up.returncode != 0:
            return ["obs run: %s" % (up.stdout + up.stderr)[-400:]]
        time.sleep(30)                                  # cron */5 가 살아 있으면 30초 안에 purge_queue 를 비운다
        purge = mysql(ws, "f6", "SELECT COUNT(*) FROM purge_queue", schema).stdout.split()
        beats = mysql(ws, "f6", "SELECT COUNT(*) FROM heartbeat", schema).stdout.split()
        wm = subprocess.run(["curl", "-s", "-X", "POST", WIREMOCK + "/__admin/requests/count", "-H", "Content-Type: application/json",
                             "-d", json.dumps({"method": "POST", "urlPathPattern": "/t/%s/notify" % tid})], capture_output=True, text=True, timeout=60)
        notify = extract_json(wm.stdout).get("count", 0)
        if purge[-1:] != ["2"]:
            errs.append("purge_queue=%s (CleanupScheduler not disabled)" % purge)
        if not beats or not beats[-1].isdigit() or int(beats[-1]) < 1:
            errs.append("heartbeat=%s" % beats)
        if notify < 1:
            errs.append("WireMock POST /t/%s/notify count=%s" % (tid, notify))
    finally:
        subprocess.run(["docker", "stop", "-t", "10", name], capture_output=True, timeout=60)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        mysql(ws, "f6", "DROP DATABASE IF EXISTS `%s`" % schema)
    return errs


def case_f6(ws):
    up = compose(ws, "f6", "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    pre = [run_scheduled_job(ws, "", ["--build-override"]), run_scheduled_job(ws, "", ["--probe-startup"])]
    log(["REQ-532a"], "E2E-F6", "build-override + probe-startup", verdict(["rc=%s %s" % (x.returncode, x.stdout[-600:]) for x in pre if x.returncode != 0]))
    for name in F6A_EXPECT:
        ib(ws, "--resident", name)
    base_before = mysql(ws, "f6", "SELECT (SELECT COUNT(*) FROM heartbeat)+(SELECT COUNT(*) FROM outbox)+(SELECT COUNT(*) FROM metrics_snapshot)", RES_DB[3]).stdout.strip()
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(F6A_CLASSES))
    res = surefire(ws)
    bad = ["%s#%s=%s" % (c, m, res.get((c, m), ("missing",))[0]) for c, ms in F6A_METHODS.items() for m in sorted(ms) if res.get((c, m), ("missing",))[0] != "pass"]
    log(["REQ-532a", "REQ-532b", "REQ-550a", "REQ-551a"], "E2E-F6", "three resident loops observed (+period shrink ≥2)",
        verdict(bad + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1200:])])))
    log(["REQ-542a"], "E2E-F6", "CleanupScheduler effect 0 (asserted inside tests)",
        verdict([] if res.get(("HeartbeatRunnerRunScheduledBlackBoxTest", "periodShrink_run_twice"), ("x",))[0] == "pass" else ["periodShrink not green"]))
    base_after = mysql(ws, "f6", "SELECT (SELECT COUNT(*) FROM heartbeat)+(SELECT COUNT(*) FROM outbox)+(SELECT COUNT(*) FROM metrics_snapshot)", RES_DB[3]).stdout.strip()
    log(["REQ-525a", "REQ-540a", "REQ-540d"], "E2E-F6", "effects only in test schemas, base schema row counts unchanged",
        verdict([] if base_before == base_after and base_before != "" else ["before=%s after=%s" % (base_before, base_after)]))
    log(["REQ-525c", "REQ-541a"], "E2E-F6", "OutboxPoller external call under /t/<tid>/ (asserted inside test)",
        verdict([] if res.get(("OutboxPollerStartScheduledBlackBoxTest", "happyPath_start_observed"), ("x",))[0] == "pass" else ["outbox test not green"]))
    log(["REQ-542a", "REQ-525c", "REQ-541a"], "E2E-F6", "independent: purge_queue untouched (cohabitant disabled), heartbeat written, WireMock POST /t/<tid>/notify ≥ 1",
        verdict(independent_f6(ws)))
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID                  # run-scheduled-job RUNS_DIR (cli.py:42)
    recs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(run_dir.glob("T*.json"))] if run_dir.is_dir() else []
    log(["REQ-522a", "REQ-595a"], "E2E-F6", "no RUN_ID container left, every run record STOPPED",
        verdict(leaked_containers(RUN_ID) + ["%s=%s" % (x.get("tid"), x.get("state")) for x in recs if x.get("state") != "STOPPED"] + ([] if recs else ["no run records"])))
    for cls, rx, reqs in (("ResidentNotObservedDiagnosticTest", NOT_OBSERVED_RX, ["REQ-532c"]), ("ResidentExitDiagnosticTest", EXITED_RX, ["REQ-553a", "REQ-522b"])):
        clear_reports(ws)
        rr = run_scheduled_job(ws, cls, ["--include-tags", "diagnostic", "--no-coverage"])
        msgs = [v[1] for k, v in surefire(ws).items() if k[0] == cls and v[0] in ("fail", "error")]
        log(reqs, "E2E-F6", "%s fails with %s; no container left" % (cls, rx.pattern),
            verdict(([] if rr.returncode != 0 and any(rx.search(m) for m in msgs) else ["rc=%s msgs=%s" % (rr.returncode, [m[:200] for m in msgs])]) + leaked_containers(RUN_ID)))
    log(["REQ-535a"], "E2E-F6", "fixture source untouched", verdict(source_unchanged(ws)))


def _fresh_maps(src: Path, flag: str, names) -> Path:
    tmp = Path(mk_tmp("bbtg-e2e-f11-")) / src.name
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for n in names:
        ib(tmp, flag, n)
    return tmp / ".bbtg" / "artifacts" / "batch-map"


def _test_methods(java: Path) -> set:
    text = java.read_text(encoding="utf-8")
    arg = r'\((?:[^()"]|"(?:[^"\\]|\\.)*")*\)'                # 괄호 인자 — 문자열 리터럴 안의 ')' 허용
    return set(re.findall(r"@Test\b(?:\s*" + arg + r")?\s*(?:@\w+(?:" + arg + r")?\s*)*(?:(?:public|protected|private)\s+)?void\s+(\w+)\s*\(", text))


def case_f11(_ws=None):
    ctc = SKILLS / "check-test-code" / "cli.py"
    bm2 = _fresh_maps(PLAIN, "--job", F2_EXPECT)
    errs, classes = [], sorted(p.stem for p in (EX_F2 / "src/test/java").rglob("*BatchBlackBoxTest.java"))
    if classes != sorted(F2_CLASSES):
        errs.append("f2 classes=%s" % classes)
    for java in sorted((EX_F2 / "src/test/java").rglob("*BatchBlackBoxTest.java")):
        stem = {"SettleBatchBlackBoxTest": "settle", "ArchiveJobBatchBlackBoxTest": "archiveJob", "LegacyExportBatchBlackBoxTest": "legacyExport"}[java.stem]
        c = sh([sys.executable, ctc, "--profile", "batch", "--batch-map", bm2 / (stem + ".json"), "--java-file", java,
                "--wiremock-dir", EX_F2 / "src/test/resources/wiremock", "--internal-package", "com.example.plain"], REPO)
        if c.returncode != 0:
            errs.append("%s: %s" % (java.name, c.stdout[-400:]))
        plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "batch", "--batch-map", bm2 / (stem + ".json"),
                                "--output", mk_tmp()], REPO, timeout=300).stdout)
        prefixes = {tc.get("prefix") for tc in plan.get("test_cases", [])}
        if not _test_methods(java):
            errs.append("%s: no @Test methods parsed" % java.stem)
        errs += ["%s#%s prefix not in plan %s" % (java.stem, m, sorted(prefixes)) for m in _test_methods(java) if m.split("_")[0] not in prefixes]
    bm6 = _fresh_maps(RESIDENT, "--resident", F6A_EXPECT)
    for java in sorted((EX_F6A / "src/test/java").rglob("*ScheduledBlackBoxTest.java")):
        stem = {"HeartbeatRunnerRunScheduledBlackBoxTest": "heartbeat-runner-run", "OutboxPollerStartScheduledBlackBoxTest": "outbox-poller-start",
                "MetricsReporterOnReadyScheduledBlackBoxTest": "metrics-reporter-on-ready"}.get(java.stem)
        if stem is None:
            errs.append("unexpected %s" % java.name)
            continue
        c = sh([sys.executable, ctc, "--profile", "scheduled", "--batch-map", bm6 / (stem + ".json"), "--java-file", java,
                "--internal-package", "com.example.resident"], REPO)
        if c.returncode != 0:
            errs.append("%s: %s" % (java.name, c.stdout[-400:]))
        plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "scheduled", "--batch-map", bm6 / (stem + ".json"),
                                "--output", mk_tmp()], REPO, timeout=300).stdout)
        ids = {tc["id"] for tc in plan.get("test_cases", [])}
        if _test_methods(java) != ids or ids != F6A_METHODS[java.stem]:
            errs.append("%s methods=%s plan=%s" % (java.stem, sorted(_test_methods(java)), sorted(ids)))
    log(["REQ-571a", "REQ-552a", "REQ-552b", "REQ-550b"], "E2E-F11", "frozen examples pass check-test-code + match plan", verdict(errs))
    neg = []
    for profile, bm, java, tag in (("scheduled", bm6 / "heartbeat-runner-run.json", REPO / "tests/validate-fixtures/resident-invalid/BadResidentScheduledBlackBoxTest.java", "[R-F1]"),
                                   ("batch", REPO / "tests/validate-fixtures/forms-batch-invalid/batch-map.json", REPO / "tests/validate-fixtures/forms-batch-invalid/BadOverlayBatchBlackBoxTest.java", "[R-F2]")):
        c = sh([sys.executable, ctc, "--profile", profile, "--batch-map", bm, "--java-file", java, "--internal-package", "com.example"], REPO)
        if c.returncode == 0 or tag not in c.stdout:
            neg.append("%s rc=%s" % (tag, c.returncode))
    log(["REQ-552a", "REQ-552b"], "E2E-F11", "R-F1/R-F2 negative copies report violations", verdict(neg))


def _table_rows(text: str, first_cell: str) -> dict:
    """README 표에서 첫 셀이 F코드인 행 → {F코드: [셀…]}."""
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and re.fullmatch(r"F\d[a-c]?", cells[0]) and first_cell in text:
            rows[cells[0]] = cells
    return rows


def case_f12(_ws=None):
    read = lambda rel: (REPO / rel).read_text(encoding="utf-8") if (REPO / rel).exists() else ""
    ko, en, ci = read("README.md"), read("README.en.md"), read(".github/workflows/ci.yml")
    plugin = json.loads(read(".claude-plugin/plugin.json") or "{}")
    kr, er = _table_rows(ko, "지원 배치 형태"), _table_rows(en, "Supported batch forms")
    cell_errs = [] if sorted(kr) == ["F1", "F2", "F3", "F4", "F5", "F6a", "F6b", "F6c", "F7", "F8", "F9"] and sorted(kr) == sorted(er) else ["codes ko=%s en=%s" % (sorted(kr), sorted(er))]
    for code in kr:
        k, e = kr[code], er.get(code, [])
        if len(e) != len(k) or (k[2], k[4], k[5]) != (e[2], e[4], e[5]):        # runtime·격리 모드·상태 셀
            cell_errs.append("%s ko=%s en=%s" % (code, k, e))
    log(["REQ-570a"], "E2E-F12", "README KO/EN supported-forms table cells match", verdict(cell_errs))
    nums = []
    nums += [] if plugin.get("version") == "1.6.0" else ["plugin version=%s" % plugin.get("version")]
    nums += ["%s missing %r" % (lab, s) for lab, txt, ss in (("README.md", ko, ["1.6.0", "90케이스", "21스위트", "스킬 29개"]),
                                                            ("README.en.md", en, ["1.6.0", "90 cases", "21 suites", "29 skills"]),
                                                            ("ci.yml", ci, ["90케이스", "21스위트"])) for s in ss if s not in txt]
    for e2e in ("batch", "scheduled", "listener", "dbjob"):
        t = read("tests/e2e/%s/run_e2e.py" % e2e)
        nums += ["%s E2E still expects %s" % (e2e, old) for old in ('"1.5.0"', "70/70", "70케이스") if old in t]
    log(["REQ-570b"], "E2E-F12", "version/counts consistent (README, plugin.json, CI, 4 E2E docs_check)", verdict(nums))
    guide = read("docs/batch-forms.md")
    need = ["형태 레지스트리", "런타임 어댑터", "탐지기", "컨테이너화", "생성 패턴", "실행기", "fixture", "E2E", "python3 tests/run_tests.py",
            "python3 tests/run_selftests.py --skill common_lib", "python3 tests/e2e/forms/run_e2e.py --all"]
    log(["REQ-580a"], "E2E-F12", "docs/batch-forms.md steps + commands", verdict([n for n in need if n not in guide]))
    lint = sh([sys.executable, "-c", "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; "
               "print(lint.missing_targets('.')); print(lint.scan_runtime('.')); print(lint.scan_forms('.'))"], REPO)
    log(["REQ-580b", "REQ-581a"], "E2E-F12", "runtime/forms lint 0 hits + no missing targets",
        verdict([] if lint.returncode == 0 and lint.stdout.split("\n")[:3] == ["[]", "[]", "[]"] else [lint.stdout + lint.stderr]))
    create, run = read("commands/create.md"), read("commands/run.md")
    route = [n for n in ("resident_loop", "F2", "F6a", "runtime", "--probe-forms", "배치 → 스케줄 → 리스너 → db_job") if n not in create]
    route += [n for n in ("F2는 `*BatchBlackBoxTest`", "F6a는 `*ScheduledBlackBoxTest`", "*BatchBlackBoxTest", "*ScheduledBlackBoxTest") if n not in run]
    log(["REQ-550a", "REQ-551a"], "E2E-F12", "routing tables carry form/runtime", verdict(route))


def case_f13():
    DOCKER_USED["on"] = True                                  # 자식 E2E 의 RUN_ID 누수 검사를 켠다 (#4)
    p1 = sh([sys.executable, REPO / "tests" / "run_tests.py"], REPO, timeout=1800)
    log(["REQ-594a"], "E2E-F13", "run_tests 90/90", verdict([] if p1.returncode == 0 and "90/90" in p1.stdout else [p1.stdout[-600:]]))
    p2 = sh([sys.executable, REPO / "tests" / "run_selftests.py"], REPO, timeout=3600, env=java_env())
    log(["REQ-581b"], "E2E-F13", "run_selftests 21/21", verdict([] if p2.returncode == 0 and "21/21" in p2.stdout else [p2.stdout[-600:]]))
    p3 = sh([sys.executable, "-m", "compileall", "-q", "skills", "tests"], REPO)
    log(["REQ-590a"], "E2E-F13", "compileall", verdict([] if p3.returncode == 0 else [(p3.stdout + p3.stderr)[-400:]]))
    for name, req in (("listener", "REQ-592a"), ("scheduled", "REQ-591a"), ("batch", "REQ-590a"), ("dbjob", "REQ-593a")):
        rid = uuid.uuid4().hex[:6]
        SESSION_RUN_IDS.add(rid)
        r = subprocess.run([sys.executable, str(REPO / "tests/e2e" / name / "run_e2e.py"), "--case", "docs_check"], cwd=str(REPO),
                           capture_output=True, text=True, timeout=1200, env={**os.environ, "BBTG_E2E_RUN_ID": rid})
        log([req], "E2E-F13", "%s docs_check (quick subset)" % name, verdict([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-600:])]))


def self_check():
    """Docker 없이 도는 순수 함수 검사."""
    sample = ('<testsuite><testcase classname="a.b.X" name="ok"/><testcase classname="a.b.X" name="bad">'
              '<failure message="resident effect not observed within 20s (allowance 12s): observed=0"/></testcase></testsuite>')
    d = Path(mk_tmp()) / "target" / "surefire-reports"
    d.mkdir(parents=True)
    (d / "TEST-a.b.X.xml").write_text(sample, encoding="utf-8")
    res = surefire(d.parent.parent)
    log(["SELF"], "SELF", "surefire parser", verdict([] if res.get(("X", "ok"), ("",))[0] == "pass" and NOT_OBSERVED_RX.search(res[("X", "bad")][1]) else [res]))
    log(["SELF"], "SELF", "STATIC_EXPECT covers 10 apps", verdict([] if len(STATIC_EXPECT) == 10 else [len(STATIC_EXPECT)]))
    kind_errs = []
    for name in EXISTING:                              # S-I2: 기대표가 실제 --list 의 kind 를 모두 덮는가 (Docker 불필요)
        rc, d, _o = ib(REPO / "tests" / name, "--list", "--no-save")
        extra = sorted({e["kind"] for e in d.get("entry_points", [])} - set(EXISTING_FORMS[name]))
        extra += ["missing:" + k for k in sorted(EXISTING_REQUIRED_KINDS[name] - {e["kind"] for e in d.get("entry_points", [])})]
        if rc != 0 or extra:
            kind_errs.append("%s rc=%s kinds not in EXISTING_FORMS: %s" % (name, rc, extra))
    log(["SELF"], "SELF", "EXISTING_FORMS covers every kind of the 4 existing fixtures (real --list)", verdict(kind_errs))
    table = "## 지원 배치 형태\n| 형태 | 내용 | runtime | 트리거 | 격리 | 상태 | 한계 |\n|---|---|---|---|---|---|---|\n| F2 | x | spring | y | 공유 DB + tid | 지원(4a) | z |\n"
    log(["SELF"], "SELF", "README table parser", verdict([] if _table_rows(table, "지원 배치 형태") == {"F2": ["F2", "x", "spring", "y", "공유 DB + tid", "지원(4a)", "z"]} else ["parser"]))
    log(["SELF"], "SELF", "EXITED_RX", verdict([] if EXITED_RX.search("x SUT exited before effect (exit 137) y") and not EXITED_RX.search("SUT exited before effect") else ["rx"]))
    java = Path(mk_tmp()) / "T.java"
    java.write_text('class T {\n @Test void a_one() {}\n @Test public void b_two() {}\n'
                    ' @Test @DisplayName("x (y) z") void c_three() {}\n @Test\n @DisplayName("p)q") public void d_four() {}\n void notTest() {}\n}\n', encoding="utf-8")
    got = _test_methods(java)
    log(["SELF"], "SELF", "_test_methods: plain, public, DisplayName with ')'", verdict([] if got == {"a_one", "b_two", "c_three", "d_four"} else [sorted(got)]))
    ws = Path(mk_tmp())
    for n in ("T%sA" % RUN_ID, "PROBE-x-1", "Tother", "keep"):
        (ws / "docker" / "bbtg-overlay" / n).mkdir(parents=True)
    (ws / "docker" / "bbtg-overlay" / ("T%sFILE" % RUN_ID)).write_text("", encoding="utf-8")
    log(["SELF"], "SELF", "overlay_residue filter (dirs T<RUN_ID>*/PROBE-* only)", verdict([] if overlay_residue(ws) == sorted(["T%sA" % RUN_ID, "PROBE-x-1"]) else [overlay_residue(ws)]))
    real_run, calls = subprocess.run, []
    FAKE = {"rc": 0, "out": "a\nb\n"}

    class _P:
        def __init__(self, rc, out):
            self.returncode, self.stdout, self.stderr = rc, out, ""

    def fake(cmd, **kw):
        calls.append((list(cmd), kw))
        return _P(FAKE["rc"], FAKE["out"])

    subprocess.run = fake
    try:
        ids = leaked_containers("zz")
        filt = "label=bbtg.run=zz" in calls[-1][0]
        FAKE["rc"] = 1
        try:
            leaked_containers("zz")
            raised = False
        except RuntimeError:
            raised = True
        FAKE["rc"], FAKE["out"] = 0, "c1 bbtg_probe_zz_abc123 zz\nc2 bbtg_probe_other_def456 other\nc3 bbtg_probe_zz_0a0a0a \n"
        probes = probe_leaks(["zz"])
        probe_filt = "label=bbtg.probe" in calls[-1][0]
        FAKE["rc"], FAKE["out"] = 1, ""
        try:
            probe_leaks(["zz"])
            probe_raised = False
        except RuntimeError:
            probe_raised = True
        saved_start = RUN_START["t"]
        CURRENT["case"] = "f12"
        RUN_START["t"] = time.time()                       # 남은 전체 예산 ≈ BUDGET — 케이스 상한(f12)에 잘리면 안 된다
        sh(["x"], ".", timeout=1000)
        not_case_capped = calls[-1][1]["timeout"]
        RUN_START["t"] = time.time() - (BUDGET - 100)      # 남은 전체 예산 ≈ 100초 → 그 값으로 잘린다
        sh(["x"], ".", timeout=1000)
        remaining_capped = calls[-1][1]["timeout"]
        RUN_START["t"] = time.time() - (BUDGET + 500)      # 예산 소진 → 하한 SH_MIN_TIMEOUT
        sh(["x"], ".", timeout=1000)
        floor_capped = calls[-1][1]["timeout"]
        down(Path("."), "f2")                              # finally 정리는 예산과 무관한 고정 시한
        down_timeout = calls[-1][1]["timeout"]
        CURRENT["case"] = "f13"
        sh(["x"], ".", timeout=1000)
        uncapped = calls[-1][1]["timeout"]
    finally:
        subprocess.run = real_run
        CURRENT["case"] = None
        RUN_START["t"] = saved_start
    log(["SELF"], "SELF", "leaked_containers filter + docker failure raises", verdict([] if ids == ["a", "b"] and filt and raised else [ids, filt, raised]))
    log(["SELF"], "SELF", "probe_leaks: label=bbtg.probe, own RUN_ID/schema prefix only, docker failure raises",
        verdict([] if probes == ["c1", "c3"] and probe_filt and probe_raised else [probes, probe_filt, probe_raised]))
    budget_ok = (not_case_capped > CASE_BUDGET["f12"] and not_case_capped == 1000 and 95 <= remaining_capped <= 100
                 and floor_capped == SH_MIN_TIMEOUT and down_timeout == DOWN_TIMEOUT and uncapped == 1000)
    log(["SELF"], "SELF", "sh(): not cut at case cap (f12=%s); cut at remaining total budget (BUDGET %ss, floor %ss); down() fixed %ss; f13 untouched"
        % (CASE_BUDGET["f12"], BUDGET, SH_MIN_TIMEOUT, DOWN_TIMEOUT),
        verdict([] if budget_ok else [not_case_capped, remaining_capped, floor_capped, down_timeout, uncapped]))
    cons = [] if all(s in STEPS for v in CASE_IDS.values() for s in v) and set(ORDER) <= set(STEPS) and set(NEEDS_WS) <= set(STEPS) else ["CASE_IDS/ORDER/NEEDS_WS vs STEPS"]
    cons += [] if set(F6A_METHODS) == set(F6A_CLASSES) else ["F6A_METHODS keys != F6A_CLASSES"]
    cons += [] if set(CASE_BUDGET) == set(ORDER) else ["CASE_BUDGET keys != ORDER"]
    apps = {"runtime-conflict", "remote-config", "overlap-loops", "runner-inline", "postconstruct-inline", "ready-ready-unordered",
            "job-operator", "hardcoded-jdbc", "fs-config", "read-only-loop"}
    cons += [] if set(STATIC_EXPECT) == apps else ["STATIC_EXPECT keys %s" % sorted(set(STATIC_EXPECT) ^ apps)]
    log(["SELF"], "SELF", "table consistency (CASE_IDS/STEPS/ORDER, F6A_METHODS, CASE_BUDGET, STATIC_EXPECT app names)", verdict(cons))
    cleanup_tmp()
    return 1 if any(not r["status"].startswith("PASS") for r in RESULTS) else 0


STEPS = {"f1": case_f1, "f2": case_f2, "f6": case_f6, "f11": case_f11, "f12": case_f12, "f13": case_f13}
ORDER = ["f1", "f2", "f6", "f11", "f12"]
CASE_IDS = {"E2E-F1": ["f1"], "E2E-F2": ["f2"], "E2E-F6": ["f6"], "E2E-F11": ["f11"], "E2E-F12": ["f12"], "docs_check": ["f12"], "E2E-F13": ["f13"]}
NEEDS_WS = {"f2": "f2", "f6": "f6"}


def teardown_all(workspaces: dict, keep: bool):
    CURRENT["case"] = None                                    # 마지막 케이스의 시한 상한이 정리를 자르지 않게 한다 (#3)
    problems = []
    for kind, ws in workspaces.items():
        problems += ["overlay[%s]=%s" % (kind, x) for x in overlay_residue(ws)]
        problems += ["probe-registry[%s]=%s" % (kind, p.name) for p in sorted((ws / ".bbtg/artifacts/test-env/probe-resources").glob("*.json"))]   # (#11)
        try:
            down(ws, kind)
        except Exception as exc:  # noqa: BLE001
            problems.append("down[%s] failed: %s" % (kind, exc))
        if not keep:
            shutil.rmtree(ws, ignore_errors=True)
    cleanup_tmp()
    if DOCKER_USED["on"]:
        try:
            for rid in sorted(SESSION_RUN_IDS):
                left = leaked_containers(rid)
                if left:
                    problems.append("containers[%s]=%s" % (rid, left))
                    subprocess.run(["docker", "rm", "-f"] + left, capture_output=True)
            probe_left = probe_leaks(sorted(SESSION_RUN_IDS))
            if probe_left:
                problems.append("probe-containers(label bbtg.probe)=%s" % probe_left)
                subprocess.run(["docker", "rm", "-f"] + probe_left, capture_output=True)
            problems += ["project=%s" % p for p in project_leaks()]
        except Exception as exc:  # noqa: BLE001
            problems.append("leak check could not run: %s" % exc)
    log(["REQ-595a"], "teardown", "leak check (RUN_ID %s / projects %s): containers(bbtg.run + bbtg.probe)·projects·overlay·probe registry 0" % (sorted(SESSION_RUN_IDS), sorted(SESSION_PROJECTS)),
        verdict(problems))


def main():
    signal.signal(signal.SIGTERM, lambda s, f: sys.exit(143))
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--regression", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--self-check", action="store_true")
    a = ap.parse_args()
    if a.self_check:
        sys.exit(self_check())
    ids = list(a.case) + (["E2E-F1", "E2E-F2", "E2E-F6", "E2E-F11", "E2E-F12"] if a.all else []) + (["E2E-F13"] if a.regression else [])
    if not ids:
        ap.error("--all, --regression, --case, --self-check 중 하나가 필요합니다")
    unknown = [c for c in ids if c not in CASE_IDS]
    if unknown:
        print("알 수 없는 케이스: %s" % unknown, file=sys.stderr)
        sys.exit(2)
    steps = sorted({s for c in ids for s in CASE_IDS[c]}, key=lambda s: ORDER.index(s) if s in ORDER else 99)
    start, workspaces = time.time(), {}
    RUN_START["t"] = start
    try:
        for s in steps:
            t0 = time.time()
            CURRENT["case"] = s
            try:
                if s in NEEDS_WS:
                    if not (EX_F2 if s == "f2" else EX_F6A).exists():
                        log(["REQ-571a"], "E2E-" + s.upper(), "frozen examples missing (examples/forms/…)", "FAIL")
                        continue
                    workspaces[s] = prepare_workspace(s)
                    try:
                        STEPS[s](workspaces[s])
                    finally:
                        down(workspaces[s], s)                    # 다음 케이스가 같은 호스트 포트를 쓴다
                else:
                    STEPS[s]()
            except Exception as exc:  # noqa: BLE001
                log(["?"], "E2E-" + s.upper(), "exception", "FAIL %s" % exc)
            CASE_TIMES[s] = time.time() - t0
            log(["REQ-596a"], "E2E-" + s.upper(), "elapsed %.0fs (budget %ss)" % (CASE_TIMES[s], CASE_BUDGET.get(s, "-")), "INFO")
    finally:
        teardown_all(workspaces, a.keep)
        if a.all:
            total = time.time() - start
            log(["REQ-596a"], "E2E-ALL", "total %.0fs (limit %ds): %s" % (total, BUDGET, ", ".join("%s %.0f" % (k, v) for k, v in CASE_TIMES.items())),
                "PASS" if total <= BUDGET else "FAIL")
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("forms-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(1 if any(not r["status"].startswith(("PASS", "INFO")) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
