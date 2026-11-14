#!/usr/bin/env python3
"""스케줄 배치 블랙박스 지원 E2E 수용 테스트 (요구사항명세 §E2E, spec §9.3).

Docker + JDK17 + Maven 이 있는 로컬에서 실행한다. CI 는 정적 경로만 돈다.
각 케이스는 요구사항명세 매트릭스의 REQ-ID 를 접두어로 출력한다.
"""
from __future__ import annotations

import argparse
from collections import namedtuple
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
import xml.etree.ElementTree
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
import expected_counts as COUNTS  # noqa: E402  — 수치 단일 출처 (4b Task 21)
import expected_red as RED  # noqa: E402  — 기대 red 매니페스트 (4d R-19)
import variant_profile as VP  # noqa: E402  — 4d variants 프로필 (--fixture)
SKILLS = REPO / "skills"
FIXTURE = REPO / "tests" / "springboot-scheduled"
EXAMPLES = REPO / "examples" / "scheduled"
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
os.environ["BBTG_E2E_RUN_ID"] = RUN_ID                 # S10 이 import 하는 1차 모듈이 같은 RUN_ID 를 쓰도록
COMPOSE_PROJECT = "bbtg-e2e-s-" + RUN_ID
DB_URL = "jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC"
DB_USER, DB_PASS = "settle_user", "settle_pass"
ADMIN_USER, ADMIN_PASS = "root", "root_pass"
WIREMOCK = "http://localhost:9091"
RESULTS = []
LABEL_S12 = "run_tests %s, selftests %s, compileall" % (COUNTS.HARNESS_RATIO, COUNTS.SELFTEST_RATIO)
# 4d R-19: 이 하네스가 남기는 라벨 중 tests/expected_red.py 가 키로 쓸 수 있는 것 (렌더된 "<case>: <msg>" 그대로 — variants --self-check 가 정확히 대조)
RED_LABELS = {"E2E-S12: " + LABEL_S12}


# ── 4d --fixture <tests/variants/X> (spec §12.4, R-15·R-16) ──
# fixture·고정 산출물·DB·패키지·기대 어댑터 id·Dockerfile FROM(runtime_image)·Java 수준·잡 실행 접두를 Variant 에서 읽는다.
# 기본 Variant 의 값은 위 상수 그대로라 플래그가 없으면 명령·단언이 바뀌지 않는다(self-check 가 고정).
PKG = "com.example.settle"
PKG_PATH = PKG.replace(".", "/")


# namedtuple: 다른 하네스가 importlib(spec_from_file_location)로 이 모듈을 읽어도 동작한다 (dataclass 는 sys.modules 등록을 요구한다)
_VARIANT_DEFAULTS = (("name", "springboot-scheduled"), ("fixture", FIXTURE), ("examples", EXAMPLES), ("db_url", DB_URL), ("db_user", DB_USER),
                     ("db_pass", DB_PASS), ("db_name", "settledb"), ("base_package", PKG), ("adapter", "boot3"),
                     ("runtime_image", "eclipse-temurin:17-jre"), ("java_release", 17), ("job_launch_prefix", "spring.batch.job.name="),
                     ("profile", None))                       # profile = variant_profile.Variant (--fixture 일 때만)
Variant = namedtuple("Variant", [k for k, _ in _VARIANT_DEFAULTS], defaults=[v for _, v in _VARIANT_DEFAULTS])
DEFAULT_VARIANT = Variant()
V = DEFAULT_VARIANT


def load_variant(path=None) -> Variant:
    """tests/variants/<name> → Variant. path None → 기본(지금 상수). variant.json 에 없는 값(DB 등)은 기본값을 쓴다."""
    if path is None:
        return DEFAULT_VARIANT
    v = VP.load_variant(path)
    db = v.expect.get("db") or [DB_URL, DB_USER, DB_PASS, DEFAULT_VARIANT.db_name]
    return Variant(name=v.name, fixture=v.dir, examples=v.frozen if v.frozen is not None else REPO / "examples" / "variants" / v.name,
                   db_url=db[0], db_user=db[1], db_pass=db[2], db_name=db[3], base_package=v.base_package or PKG,
                   adapter=v.adapter, runtime_image=v.runtime_image, java_release=v.java_release,
                   job_launch_prefix=v.expect.get("job_launch_prefix") or DEFAULT_VARIANT.job_launch_prefix, profile=v)


def apply_variant(var: Variant) -> None:
    """모듈 상수를 Variant 값으로 바꾼다 (main 이 --fixture 일 때만 부른다)."""
    global V, FIXTURE, EXAMPLES, DB_URL, DB_USER, DB_PASS, PKG, PKG_PATH
    V, FIXTURE, EXAMPLES = var, var.fixture, var.examples
    DB_URL, DB_USER, DB_PASS = var.db_url, var.db_user, var.db_pass
    PKG = var.base_package
    PKG_PATH = PKG.replace(".", "/")


WORKSPACE_LINE_RX = re.compile(r"^workspace: (\S+)$", re.M)   # variants 하네스 run_child_harness 가 파싱한다 (P-22)


def workspace_line(ws) -> str:
    return "workspace: %s" % Path(ws).resolve()


def selected_cases(all_flag, case_args):
    """실행할 케이스 id 목록 — Variant 와 무관하다(R-16: 기준·변형 실행의 케이스 id 집합이 같다)."""
    return list(CASES) if all_flag or not case_args else list(case_args)


def docs_mode(var: Variant) -> str:
    return "SKIP (docs checked by baseline run)" if var.profile is not None else "check"


def log(req_ids, case, msg, status):
    status = RED.xfail_status("%s: %s" % (case, msg), status)       # 4d R-19: tests/expected_red.py 라벨 → XFAIL / unexpected pass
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
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-s-" + RUN_ID)
    if ws.exists():
        shutil.rmtree(ws)
    if V.profile is None:
        shutil.copytree(FIXTURE, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    else:                                                   # 4d --fixture: base 복사 + drop + fixture 덮기 (R-4·R-5) — 고정 산출물은 아래 루프
        VP.materialize(V.profile, ws, frozen=False)
        VP.fill_lib(ws, V.profile)
    for sub in ("docker", "src/test", ".bbtg", "lock-mode"):
        src = EXAMPLES / sub
        if src.exists():
            shutil.copytree(src, ws / sub, dirs_exist_ok=True)
    # 실행마다 다시 쓰이는 산출물은 스크래치 저장소에서 추적하지 않는다 — 고정 측정 기록(batch-runs/coverage/mutation)이 커밋되면
    # 재측정이 추적 파일을 덮어써 E2E-B6 의 `status --porcelain`(소스 복원 검사)이 더러워진다.
    (ws / ".gitignore").write_text("target/\ndocker/jacoco-*\ndocker/batch-output/\n"
                                   ".bbtg/artifacts/batch-runs/\n.bbtg/artifacts/coverage/\n.bbtg/artifacts/mutation/\n.bbtg/artifacts/e2e/\n",
                                   encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    sh(g + ["init", "-q"], ws, check=True)
    sh(g + ["add", "-A"], ws, check=True)
    sh(g + ["commit", "-q", "-m", "fixture + frozen artifacts"], ws, check=True)
    return ws


def run_scheduled_job(ws, test_classes, extra=()):
    cmd = [sys.executable, str(SKILLS / "run-scheduled-job" / "cli.py"),
           "--project-dir", ".", "--docker-compose", "docker/docker-compose.yml", "--project-name", COMPOSE_PROJECT,
           "--test-classes", test_classes, "--base-package", PKG,
           "--db-url", DB_URL, "--db-user", DB_USER, "--db-password", DB_PASS,
           "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--wiremock-url", WIREMOCK,
           "--run-id", RUN_ID] + list(extra)
    return sh(cmd, ws, timeout=3600)


def leaked_containers():
    p = sh(["docker", "ps", "-aq", "--filter", "label=bbtg.run=" + RUN_ID], REPO)
    if p.returncode != 0:                                # docker 오류를 "누수 0" 으로 오인하지 않는다
        raise RuntimeError("docker ps 실패 rc=%s: %s" % (p.returncode, p.stderr.strip()[-500:]))
    return p.stdout.split()


def docker_available():
    try:
        return subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def load_runs(ws):
    d = ws / ".bbtg" / "artifacts" / "batch-runs" / RUN_ID
    runs = [json.loads(f.read_text()) for f in sorted(d.glob("*.json")) if f.name != "summary.json"]
    summary = json.loads((d / "summary.json").read_text()) if (d / "summary.json").exists() else {}
    return runs, summary


def _ts(s):
    """ISO-8601 → datetime (Instant.toString() 은 밀리초가 0 이면 .000 을 생략하므로 문자열 비교는 틀린다)."""
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def surefire_counts(out):
    # 마지막 매치 = surefire "Results:" 집계 줄 (병렬 실행 시 클래스별 줄은 순서·건수가 섞여 첫 매치는 집계가 아니다)
    ms = re.findall(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", out)
    return (int(ms[-1][0]), int(ms[-1][1]) + int(ms[-1][2])) if ms else (0, -1)



def surefire_method_result(ws, cls, method):
    for f in (ws / "target/surefire-reports").glob("TEST-*%s.xml" % cls):
        root = xml.etree.ElementTree.parse(f).getroot()
        for tc in root.iter("testcase"):
            if tc.get("name", "").split("(")[0] == method:
                return "fail" if (tc.find("failure") is not None or tc.find("error") is not None) else ("skipped" if tc.find("skipped") is not None else "pass")
    return "missing"

def surefire_failure_text(ws, cls, method):
    for f in (ws / "target/surefire-reports").glob("TEST-*%s.xml" % cls):
        for tc in xml.etree.ElementTree.parse(f).getroot().iter("testcase"):
            if tc.get("name", "").split("(")[0] == method:
                node = tc.find("failure") if tc.find("failure") is not None else tc.find("error")
                return (node.get("message") or "") + (node.text or "") if node is not None else ""
    return ""

def mysql(ws, sql, user=ADMIN_USER, password=ADMIN_PASS, db=""):
    p = sh(["docker", "compose", "-f", "docker/docker-compose.yml", "-p", COMPOSE_PROJECT, "exec", "-T", "db", "mysql", "-u" + user, "-p" + password, "-N", "-e", sql] + ([db] if db else []), ws, timeout=120)
    if p.returncode != 0:                                # mysql 실행 실패를 "누수 0" 으로 오인하지 않는다
        raise RuntimeError("mysql exec 실패 rc=%s: %s" % (p.returncode, (p.stderr or p.stdout).strip()[-500:]))
    return p

def leaked_schemas(ws):
    p = mysql(ws, "SHOW DATABASES LIKE '%s\\_T%s%%'" % (V.db_name, RUN_ID))
    return p.stdout.split()

def registry_residual(ws):
    f = ws / ".bbtg/artifacts/batch-runs" / RUN_ID / "schemas.txt"
    live = set()
    for l in (f.read_text().splitlines() if f.exists() else []):
        (live.add if l.startswith("+") else live.discard)(l[1:])
    return live

def kebab(pascal):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", pascal).lower()


# ---------------------------------------------------------------- cases

def case_s1(ws):   # REQ-118, 119, 126, 156a
    bb = "src/test/java/" + PKG_PATH + "/blackbox/"
    expected = [bb + c + ".java" for c in ("SettleSchedulerSettleDailyScheduledBlackBoxTest", "CleanupSchedulerPurgeExpiredScheduledBlackBoxTest",
                "RateRefresherRefreshScheduledBlackBoxTest", "ReportMailerSendAsyncScheduledBlackBoxTest", "SettleNightlyQuartzBlackBoxTest",
                "HealthPingQuartzBlackBoxTest", "BatchLauncher", "BatchMeta", "Db", "SchemaDb", "TestSchema", "ScheduledLauncher", "InvokeLauncher", "QuartzMeta", "MiniJson", "CronEval", "WireMockStubs")] + [
                "docker/docker-compose.yml", "docker/bbtg-override/override.jar", "docker/init-db/02-shedlock.sql", "docker/init-db/03-quartz-mysql.sql",
                ".bbtg/artifacts/test-env/scheduled-startup.json"]
    missing = [e for e in expected if not (ws / e).exists()]
    if missing:
        return log(["REQ-156"], "E2E-S1", "frozen artifacts present", "FAIL missing=%s" % missing)
    cfg = json.loads(sh(["docker", "compose", "-f", "docker/docker-compose.yml", "config", "--no-interpolate", "--format", "json"], ws, check=True).stdout)
    inj = cfg["services"].get("scheduled-inject") or {}
    ep = " ".join(inj.get("entrypoint") or [])
    ok_ep = "-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib" in ep and "PropertiesLauncher" in ep and any("/bbtg" in v for v in map(str, inj.get("volumes") or []))
    log(["REQ-119"], "E2E-S1", "scheduled-inject entrypoint/loader.path/volume", "PASS" if ok_ep else "FAIL %s" % ep)
    probe = json.loads((ws / ".bbtg/artifacts/test-env/scheduled-startup.json").read_text())
    ok_probe = all(k in probe for k in ("injection_ok", "startup_seconds", "loader_path", "launcher_class", "grant_ok", "shedlock_lock_held_ok")) and probe["injection_ok"] is True and probe["startup_seconds"] > 0
    log(["REQ-126"], "E2E-S1", "probe file 6 fields", "PASS" if ok_probe else "FAIL %s" % probe)
    absolute = sh(["grep", "-rln", "/Users/", str(ws / "src/test"), str(ws / "docker"), str(ws / ".bbtg")], ws).stdout.strip()
    for cls in ("SettleSchedulerSettleDaily", "CleanupSchedulerPurgeExpired", "RateRefresherRefresh", "ReportMailerSendAsync"):
        p = sh([sys.executable, str(SKILLS / "check-test-code/cli.py"), "--profile", "scheduled",
                "--batch-map", str(ws / ".bbtg/artifacts/batch-map" / (kebab(cls) + ".json")),
                "--java-file", str(ws / (bb + cls + "ScheduledBlackBoxTest.java")), "--wiremock-dir", str(ws / "src/test/resources/wiremock"),
                "--sql-dir", str(ws / "src/test/resources/sql"), "--internal-package", PKG], ws)
        if p.returncode != 0:
            return log(["REQ-156"], "E2E-S1", "check-test-code --profile scheduled " + cls, "FAIL\n" + p.stdout[-1500:])
    for cls, stem in (("SettleNightly", "settle-nightly"), ("HealthPing", "health-ping")):
        p = sh([sys.executable, str(SKILLS / "check-test-code/cli.py"), "--profile", "scheduled", "--batch-map", str(ws / ".bbtg/artifacts/batch-map" / (stem + ".json")),
                "--java-file", str(ws / (bb + cls + "QuartzBlackBoxTest.java")), "--internal-package", PKG], ws)
        if p.returncode != 0:
            return log(["REQ-156"], "E2E-S1", "check-test-code " + cls, "FAIL\n" + p.stdout[-1500:])
    log(["REQ-156"], "E2E-S1", "frozen artifacts pass scheduled profile; no absolute paths", "PASS" if not absolute else "FAIL abs=%s" % absolute)


COVERAGE_TARGETS = (("settle-scheduler-settle-daily", "SettleScheduler"), ("cleanup-scheduler-purge-expired", "CleanupScheduler"),
                    ("rate-refresher-refresh", "RateRefresher,RateClient"), ("report-mailer-send-async", "ReportMailer"),
                    ("settle-nightly", "NightlyReportJob"), ("health-ping", "HealthPingJob"))


def case_s2(ws):   # REQ-147e, 156b, 166
    classes = ",".join(c + "ScheduledBlackBoxTest" for c in ("SettleSchedulerSettleDaily", "CleanupSchedulerPurgeExpired", "RateRefresherRefresh", "ReportMailerSendAsync")) \
              + ",SettleNightlyQuartzBlackBoxTest,HealthPingQuartzBlackBoxTest"
    p = run_scheduled_job(ws, classes); out = p.stdout + p.stderr
    if p.returncode != 0:
        return log(["REQ-156"], "E2E-S2", "run green", "FAIL rc=%s\n%s" % (p.returncode, out[-3000:]))
    n, bad = surefire_counts(out)
    if n < 14 or bad != 0:
        return log(["REQ-156"], "E2E-S2", "tests run>=14 failures=0", "FAIL run=%s bad=%s" % (n, bad))
    # assess-coverage 는 --classes(필수)·--dependency-map(파일 1개) 인터페이스다 — 진입점마다 대상 클래스·dependency-map 으로 판정한다
    # (이전 호출 `--project-dir . --dependency-map <dir> --server-dir …` 는 존재하지 않는 인자라 항상 rc=2 였다)
    bad_cov = []
    for stem, classes in COVERAGE_TARGETS:
        q = sh([sys.executable, str(SKILLS / "assess-coverage/cli.py"), "--classes", classes,
                "--dependency-map", ".bbtg/artifacts/dependency-map/%s.md" % stem], ws)
        if not (q.returncode == 0 and re.search(r"Overall: (\d+)/\1 PASS, 0/\1 FAIL", q.stdout)):
            bad_cov.append("%s rc=%s\n%s" % (stem, q.returncode, q.stdout[-800:]))
    log(["REQ-156"], "E2E-S2", "assess-coverage >=70%% PASS (%d entries)" % len(COVERAGE_TARGETS), "PASS" if not bad_cov else "FAIL\n" + "\n".join(bad_cov))
    neg = run_scheduled_job(ws, "NoSuchTest", extra=["--no-coverage"])
    log(["REQ-147"], "E2E-S2", "zero tests -> exit 1 + '실행 건수 0'", "PASS" if neg.returncode == 1 and "실행 건수 0" in (neg.stdout + neg.stderr) else "FAIL rc=%s" % neg.returncode)

def case_s3(ws):   # REQ-116d, 132c, 165
    p = run_scheduled_job(ws, "SettleSchedulerSettleDailyScheduledBlackBoxTest", extra=["--no-coverage"])
    out = p.stdout + p.stderr; n, bad = surefire_counts(out)
    runs, _ = load_runs(ws)
    prop = [r for r in runs if any("app.settle.cron=" in a for a in r["args"])]
    ok = p.returncode == 0 and bad == 0 and n >= 2 and prop and all(r["state"] == "STOPPED" for r in prop) and not leaked_containers()
    log(["REQ-165", "REQ-116", "REQ-132"], "E2E-S3", "invoke+property both green, property record STOPPED, no leaked containers",
        "PASS" if ok else "FAIL rc=%s n=%s bad=%s states=%s" % (p.returncode, n, bad, [r.get("state") for r in prop]))


def case_s4(ws):   # REQ-168b
    cls = "SettleSchedulerSettleDailyScheduledBlackBoxTest"
    p = run_scheduled_job(ws, cls + "#lockHeld_settleDaily", extra=["--no-coverage"])          # build_test_command 는 값을 -Dtest= 로 그대로 넘긴다
    log(["REQ-168"], "E2E-S4", "lockHeld: shedlock row + business DB unchanged", "PASS" if p.returncode == 0 and surefire_method_result(ws, cls, "lockHeld_settleDaily") == "pass" else "FAIL rc=%s %s" % (p.returncode, surefire_failure_text(ws, cls, "lockHeld_settleDaily")[-800:]))

def case_s5(ws):   # REQ-124f, 129c, 167
    cls = "SettleNightlyQuartzBlackBoxTest"
    p = run_scheduled_job(ws, cls, extra=["--no-coverage"])
    ok = p.returncode == 0 and all(surefire_method_result(ws, cls, m) == "pass" for m in ("quartzHappyPath_nightly_invoke", "quartzHappyPath_nightly_property", "triggerStateRestored_nightly"))
    log(["REQ-124", "REQ-167"], "E2E-S5", "quartz invoke+property green, trigger state restored", "PASS" if ok else "FAIL rc=%s" % p.returncode)
    passes = 0
    for i in range(5):
        q = run_scheduled_job(ws, cls + "#quartzJdbcNudge_nightly", extra=["--no-coverage", "--include-tags", "nudge"])
        passes += surefire_method_result(ws, cls, "quartzJdbcNudge_nightly") == "pass"
    log(["REQ-129"], "E2E-S5", "jdbc nudge %d/5 green (flake %.0f%%)" % (passes, (5 - passes) * 20), "PASS" if passes >= 4 else "FAIL")

def case_s6(ws):   # REQ-130f, 159
    classes = ",".join(c + "ScheduledBlackBoxTest" for c in ("SettleSchedulerSettleDaily", "CleanupSchedulerPurgeExpired", "RateRefresherRefresh", "ReportMailerSendAsync")) + ",SettleNightlyQuartzBlackBoxTest,HealthPingQuartzBlackBoxTest"
    maxc, created_ms = 0, []
    for i in range(5):
        p = run_scheduled_job(ws, classes, extra=["--no-coverage", "--batch-parallelism", "4"])
        if p.returncode != 0:
            return log(["REQ-159"], "E2E-S6", "repeat %d/5 green" % (i + 1), "FAIL\n" + (p.stdout + p.stderr)[-2000:])
        _, summary = load_runs(ws); maxc = max(maxc, summary.get("max_concurrency", 0))
        created_ms += [int(x) for x in re.findall(r"TestSchema created \S+ in (\d+)ms", p.stdout + p.stderr)]
    leaked = leaked_schemas(ws); residual = registry_residual(ws)
    avg = sum(created_ms) / len(created_ms) if created_ms else -1
    log(["REQ-159", "REQ-130"], "E2E-S6", "5 repeats green, max_concurrency=%d, leaked schemas=%s, registry residual=%s, schema create avg=%.0fms" % (maxc, leaked, sorted(residual), avg),
        "PASS" if maxc >= 3 and not leaked and not residual else "FAIL")

def case_s7(ws):   # REQ-121, 123, 166
    p = run_scheduled_job(ws, "CleanupSchedulerPurgeExpiredScheduledBlackBoxTest,ReportMailerSendAsyncScheduledBlackBoxTest", extra=["--no-coverage"])
    ok = p.returncode == 0 and surefire_method_result(ws, "CleanupSchedulerPurgeExpiredScheduledBlackBoxTest", "happyPath_purgeExpired_invoke") == "pass" and surefire_method_result(ws, "ReportMailerSendAsyncScheduledBlackBoxTest", "asyncPath_sendAsync") == "pass"
    log(["REQ-121", "REQ-123", "REQ-166"], "E2E-S7", "hardcoded invoke + asyncPath green", "PASS" if ok else "FAIL rc=%s" % p.returncode)

def case_s8(ws):   # REQ-115d, 132c
    p = run_scheduled_job(ws, "TimeoutDiagnosticTest", extra=["--no-coverage", "--include-tags", "diagnostic"])
    # 테스트는 ScheduledLauncher.startExact(…, Duration.ofSeconds(1)) 로 띄우고 assertThrows 로 통과한다 — 메시지는 테스트가 stdout 에 echo 한 줄로 확인
    msg_ok = "스케줄 미발화" in (p.stdout + p.stderr) and "실측 기동" in (p.stdout + p.stderr)
    log(["REQ-115", "REQ-132"], "E2E-S8", "timeout -> '스케줄 미발화' + measured startup, no leaks", "PASS" if p.returncode == 0 and msg_ok and not leaked_containers() and not leaked_schemas(ws) else "FAIL rc=%s" % p.returncode)

def case_s9(ws):   # REQ-133c, 132c
    cmd = [sys.executable, str(SKILLS / "run-scheduled-job/cli.py"), "--project-dir", ".", "--docker-compose", "docker/docker-compose.yml", "--project-name", COMPOSE_PROJECT,
           "--test-classes", "SettleSchedulerSettleDailyScheduledBlackBoxTest,CleanupSchedulerPurgeExpiredScheduledBlackBoxTest", "--base-package", PKG,
           "--db-url", DB_URL, "--db-user", DB_USER, "--db-password", DB_PASS, "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--wiremock-url", WIREMOCK, "--run-id", RUN_ID, "--no-coverage", "--skip-package"]
    logf = ws / ".e2e-s9.log"                            # PIPE 는 Maven 출력이 가득 차면 자식을 막는다 — 파일로 받는다
    with open(logf, "w") as fh:
        proc = subprocess.Popen(cmd, cwd=str(ws), stdout=fh, stderr=subprocess.STDOUT, text=True)
        return _s9_watch(ws, proc, logf)

def _s9_watch(ws, proc, logf):
    try:
        return _s9_poll(ws, proc, logf)
    finally:
        if proc.poll() is None:                          # 예외 시에도 Maven/JVM 고아를 남기지 않는다
            proc.kill(); proc.wait()


def _s9_poll(ws, proc, logf):
    seen = False
    for _ in range(360):
        if leaked_containers(): seen = True; break
        if proc.poll() is not None: break
        time.sleep(0.5)
    if not seen:
        proc.kill(); proc.wait()
        return log(["REQ-133"], "E2E-S9", "container observed before SIGINT", "FAIL (none observed, rc=%s)\n%s" % (proc.returncode, logf.read_text(errors="replace")[-1500:]))
    proc.send_signal(signal.SIGINT)
    try:
        proc.wait(timeout=300)
    except subprocess.TimeoutExpired:
        proc.kill(); proc.wait()
    log(["REQ-133", "REQ-132"], "E2E-S9", "SIGINT -> containers 0, registered schemas dropped, exit != 0",
        "PASS" if proc.returncode != 0 and not leaked_containers() and not leaked_schemas(ws) and not registry_residual(ws) else "FAIL rc=%s leaked=%s schemas=%s\n%s" % (proc.returncode, leaked_containers(), leaked_schemas(ws), logf.read_text(errors="replace")[-1500:]))

def case_s10(ws):   # REQ-147a, 160
    sys.path.insert(0, str(REPO / "tests/e2e/batch")); import run_e2e as batch_e2e            # 1차 스크래치 준비 함수 재사용 (RUN_ID 는 환경변수로 동일하게)
    bws = batch_e2e.prepare_workspace()
    batch_down = ["docker", "compose", "-f", "docker/docker-compose.yml", "-p", batch_e2e.COMPOSE_PROJECT, "down", "-v", "--remove-orphans"]
    try:
        # 두 compose 프로젝트가 같은 호스트 포트(13307·9091)를 쓴다 — 스케줄 프로젝트를 내린 뒤 1차를 돌리고, 1차를 내린 뒤 스케줄을 돌린다
        sh(["docker", "compose", "-f", "docker/docker-compose.yml", "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"], ws, timeout=300)
        p1 = batch_e2e.run_batch_job(bws, "SettlementJobBatchBlackBoxTest", extra=["--server-dir", "target/server"])
        sh(batch_down, bws, timeout=300)
        p2 = run_scheduled_job(ws, "SettleSchedulerSettleDailyScheduledBlackBoxTest", extra=["--server-dir", str(bws / "target/server")])
        execs = list((bws / "target/server").glob("server-coverage.exec"))
        schemas = leaked_schemas(ws)
        log(["REQ-160", "REQ-147"], "E2E-S10", "batch then scheduled with shared run-id/server-dir; merged exec; no leaks",
            "PASS" if p1.returncode == 0 and p2.returncode == 0 and len(execs) == 1 and not leaked_containers() and not schemas
            else "FAIL rc=%s/%s execs=%d schemas=%s" % (p1.returncode, p2.returncode, len(execs), schemas))
    finally:
        subprocess.run(batch_down, cwd=str(bws), capture_output=True)

def case_s13(ws):   # REQ-114, 120, 125, 158, 162e
    compose = ws / "docker/docker-compose.yml"; backup = compose.read_text()
    variant = backup.replace("      TZ: UTC\n", "      TZ: UTC\n      APP_RATE_DELAY: PT5S\n      APP_RATE_INITIAL: PT0S\n")
    if variant == backup:
        raise RuntimeError("S13 compose 변형 실패: '      TZ: UTC' 줄이 없다 (변형 없이 측정하면 공허하다)")
    compose.write_text(variant)
    try:
        cls = "SettleSchedulerSettleDailyScheduledBlackBoxTest"
        p = run_scheduled_job(ws, cls, extra=["--no-coverage"])
        ok = p.returncode == 0 and surefire_method_result(ws, cls, "noInterference_settleDaily") == "pass" and surefire_method_result(ws, cls, "happyPath_settleDaily_property") == "pass"
        log(["REQ-158", "REQ-114", "REQ-120", "REQ-125"], "E2E-S13", "co-resident refresh(5s) does not touch RATE_CACHE; REPORT untouched in property path", "PASS" if ok else "FAIL rc=%s" % p.returncode)
        soon = (datetime.now(timezone.utc) + timedelta(seconds=20))
        cron = "%d %d %d %d %d *" % (soon.second, soon.minute, soon.hour, soon.day, soon.month)
        q = run_scheduled_job(ws, cls + "#happyPath_settleDaily_property", extra=["--no-coverage", "--extra-sys-prop", "test.scheduled.coexisting-crons=" + PKG + ".schedule.CleanupScheduler#purgeExpired=" + cron])
        log(["REQ-162"], "E2E-S13", "runtime guard: coexisting cron inside window -> '관측 창 안에 발화'", "PASS" if q.returncode != 0 and "관측 창 안에 발화" in surefire_failure_text(ws, cls, "happyPath_settleDaily_property") and not leaked_containers() else "FAIL rc=%s" % q.returncode)
    finally:
        compose.write_text(backup)

def case_s14(ws):   # REQ-132a, 134c
    lock_src = ws / "lock-mode/src/test/java"; shutil.copytree(lock_src, ws / "src/test/java", dirs_exist_ok=True)
    cls = "SettleSchedulerSettleDailyLockModeScheduledBlackBoxTest"
    p = run_scheduled_job(ws, cls, extra=["--no-coverage"])
    log(["REQ-134"], "E2E-S14", "lock-mode class green", "PASS" if p.returncode == 0 and surefire_method_result(ws, cls, "happyPath_settleDaily_invoke") == "pass" else "FAIL rc=%s" % p.returncode)
    q = run_scheduled_job(ws, "LeakDiagnosticTest", extra=["--no-coverage", "--include-tags", "diagnostic"])
    leaked = leaked_schemas(ws)
    log(["REQ-132"], "E2E-S14", "deliberate drop() omission -> exit 4 + schema listed + not deleted", "PASS" if q.returncode == 4 and leaked and all(s in (q.stdout + q.stderr) for s in leaked) else "FAIL rc=%s leaked=%s" % (q.returncode, leaked))
    for s in leaked: mysql(ws, "DROP DATABASE IF EXISTS `%s`" % s)


def _read(rel):
    p = REPO / rel
    return p.read_text(encoding="utf-8") if p.exists() else ""


BEST_EFFORT = "프로퍼티 경로는 best-effort, 주입 경로가 기본"
BEST_EFFORT_EN = "the property path is best-effort and the injection path is the default"


def case_s11(ws):
    need_create = ["inspect-batch --list", "scheduled_method", "quartz_job", "generate-scheduled-tests", "둘 다", "사용자에게", "캐시된", "index.json"]
    need_run = ["ScheduledBlackBoxTest", "QuartzBlackBoxTest", "run-scheduled-job", "혼합", "--server-dir"]
    need_skill = ["Pre-Step", "B0", "B6", "SB1", "SB7", "그레이박스", "--build-override", "--probe-startup", "${FIRE_CRON}", "${FIRE_CRON_QUARTZ}",
                  "batch:global", "scheduled-inject", "TestSchema", "test.scheduled.coexisting-crons", "lockHeld", "fixedDelay", BEST_EFFORT]
    errs = []
    for name, need in (("commands/create.md", need_create), ("commands/run.md", need_run), ("skills/generate-scheduled-tests/SKILL.md", need_skill)):
        text = _read(name)
        if not text:
            errs.append("%s 없음" % name)
            continue
        miss = [n for n in need if n not in text]
        if miss:
            errs.append("%s missing=%s" % (name, miss))
    log(["REQ-150", "REQ-155", "REQ-170", "REQ-117"], "E2E-S11", "routing/skill phrases + best-effort sentence", "PASS" if not errs else "FAIL %s" % errs)


SKIP_UNIT = False

def regression_commands(skip_unit):
    """단위 회귀 단계의 명령 목록 (순수 함수, --self-check 대상). skip_unit 이면 run_tests·run_selftests 를 뺀다."""
    cmds = []
    if not skip_unit:
        cmds += [[sys.executable, str(REPO / "tests" / "run_tests.py")], [sys.executable, str(REPO / "tests" / "run_selftests.py")]]
    cmds.append([sys.executable, "-m", "compileall", "-q", "skills", "tests"])
    return cmds


def self_check_variant():
    """4d --fixture (R-16): 기본 Variant 의 모든 필드 = 지금 상수, tests/variants/springboot2-scheduled Variant 는 variant.json 값을 쓰되
    케이스 id 집합(--all)·docs 라벨은 기본과 같다. workspace 줄 형식(P-22)."""
    d = DEFAULT_VARIANT
    want_default = {"name": "springboot-scheduled", "fixture": REPO / "tests" / "springboot-scheduled", "examples": REPO / "examples/scheduled", "db_url": "jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC",
                    "db_user": "settle_user", "db_pass": "settle_pass", "db_name": "settledb", "base_package": "com.example.settle", "adapter": "boot3",
                    "runtime_image": "eclipse-temurin:17-jre", "java_release": 17, "job_launch_prefix": "spring.batch.job.name=", "profile": None}
    got_default = {k: getattr(d, k) for k in want_default}
    v = load_variant(REPO / "tests" / "variants" / "springboot2-scheduled")
    want_v = {"fixture": REPO / "tests" / "variants" / "springboot2-scheduled", "examples": REPO / "examples" / "variants" / "springboot2-scheduled", "adapter": "boot2",
              "runtime_image": "eclipse-temurin:8-jre", "java_release": 8, "job_launch_prefix": "spring.batch.job.name=", "base_package": "com.example.settle",
              "db_url": d.db_url}
    got_v = {k: getattr(v, k) for k in want_v}
    ws_line = workspace_line(Path(tempfile.gettempdir()) / "bbtg-e2e-x")
    m = WORKSPACE_LINE_RX.search("noise\n" + ws_line + "\nworkspace: /x RUN_ID: y\n")
    return [
        ("4d: 기본 Variant 필드 = 지금 상수", got_default, want_default),
        ("4d: load_variant(None) is 기본", load_variant(None) is DEFAULT_VARIANT and V is DEFAULT_VARIANT, True),
        ("4d: springboot2-scheduled Variant 값 = variant.json", got_v, want_v),
        ("4d: 케이스 id 집합 기본 == 변형 (--all)", selected_cases(True, []), list(CASES)),
        ("4d: docs_check 기본 check / --fixture SKIP", (docs_mode(d), docs_mode(v)), ("check", "SKIP (docs checked by baseline run)")),
        ("4d: workspace 줄 = 독립 한 줄 ^workspace: (\\S+)$", (m.group(1) if m else None), str((Path(tempfile.gettempdir()) / "bbtg-e2e-x").resolve())),
    ]


def self_check():
    """--self-check: --skip-unit 경로가 run_tests·run_selftests 를 부르지 않고 compileall 은 유지하는지 (Docker 불필요)."""
    skip, full = regression_commands(True), regression_commands(False)
    flat_skip = " ".join(" ".join(c) for c in skip)
    checks = [
        ("skip-unit: 명령 1개(compileall)", len(skip), 1),
        ("skip-unit: compileall 유지", "compileall" in flat_skip, True),
        ("skip-unit: run_tests 미호출", "run_tests.py" in flat_skip, False),
        ("skip-unit: run_selftests 미호출", "run_selftests.py" in flat_skip, False),
        ("기본: run_tests·run_selftests·compileall 3개", len(full), 3),
    ] + self_check_variant()
    bad = [c for c in checks if c[1] != c[2]]
    for n, a, e in checks:
        print("self-check: %s ... %s" % (n, "PASS" if a == e else "FAIL actual=%r expected=%r" % (a, e)))
    print("self-check: %d/%d passed" % (len(checks) - len(bad), len(checks)))
    return 0 if not bad else 1


def case_s12(ws):
    procs = [sh(c, REPO, timeout=1800) for c in regression_commands(SKIP_UNIT)]
    if SKIP_UNIT:                                          # 상위 E2E(L16)가 run_tests·run_selftests 를 따로 판정한다 — 여기서는 compileall 만
        p3 = procs[0]
        log(["REQ-148", "REQ-152"], "E2E-S12", "compileall (run_tests·selftests re-run skipped by --skip-unit)", "PASS" if p3.returncode == 0 else "FAIL\n" + (p3.stdout + p3.stderr)[-600:])
        return
    p1, p2, p3 = procs
    ok = (p1.returncode == 0 and p2.returncode == 0 and p3.returncode == 0 and COUNTS.HARNESS_RATIO in p1.stdout
          and COUNTS.SELFTEST_RATIO in p2.stdout)
    log(["REQ-148", "REQ-152"], "E2E-S12", LABEL_S12,
        "PASS" if ok else "FAIL\n" + p1.stdout[-800:] + p2.stdout[-800:])


def case_docs(ws):
    if docs_mode(V) != "check":                             # R-15: --fixture 실행은 docs 를 기준 실행에 맡긴다
        return log(["REQ-151", "REQ-171"], "docs_check", "README/plugin.json/ci.yml updated", docs_mode(V))
    ko, en = _read("README.md"), _read("README.en.md")
    try:
        plugin = json.loads(_read(".claude-plugin/plugin.json"))
    except ValueError:
        plugin = {}
    ci = _read(".github/workflows/ci.yml")
    common = ["generate-scheduled-tests", "run-scheduled-job", "scheduled-inject", "springboot-scheduled", "examples/scheduled", "best-effort", "MySQL/MariaDB",
              "docs/superpowers/specs/2026-10-17-scheduled-blackbox-support-design.md",
              "docs/superpowers/requirements/2026-10-17-scheduled-blackbox-support-requirements.md"]
    errs = []
    for name, text, gray in (("README.md", ko, "그레이박스"), ("README.en.md", en, "gray-box")):
        miss = [n for n in common + [gray] if n not in text]
        if miss:
            errs.append("%s missing=%s" % (name, miss))
        for link in re.findall(r"docs/superpowers/(?:specs|requirements)/2026-10-17-scheduled-blackbox-support[\w-]*\.md", text):
            if not (REPO / link).exists():
                errs.append("broken link %s" % link)
    if plugin.get("version") != COUNTS.PLUGIN_VERSION:
        errs.append("version=%s" % plugin.get("version"))
    if not {"scheduled", "quartz", "shedlock"} <= set(plugin.get("keywords", [])):
        errs.append("keywords")
    for n in (COUNTS.CI_HARNESS, COUNTS.CI_SUITES):
        if n not in ci:
            errs.append("ci.yml " + n)
    if BEST_EFFORT not in ko or BEST_EFFORT_EN not in en:
        errs.append("best-effort sentence (REQ-117d)")
    log(["REQ-151", "REQ-171"], "docs_check", "README/plugin.json/ci.yml updated", "PASS" if not errs else "FAIL %s" % errs)


CASES = {"E2E-S1": case_s1, "E2E-S2": case_s2, "E2E-S3": case_s3, "E2E-S4": case_s4, "E2E-S5": case_s5, "E2E-S6": case_s6,
         "E2E-S7": case_s7, "E2E-S8": case_s8, "E2E-S9": case_s9, "E2E-S10": case_s10, "E2E-S11": case_s11, "E2E-S12": case_s12,
         "E2E-S13": case_s13, "E2E-S14": case_s14, "docs_check": case_docs}
NO_WORKSPACE = {"E2E-S11", "E2E-S12", "docs_check"}
INFRA_FREE = NO_WORKSPACE | {"E2E-S1"}     # compose 를 기동하지 않는 정적 케이스 (S1 은 `compose config` 만 쓴다)


def main():
    global SKIP_UNIT
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--keep", action="store_true", help="스크래치 저장소 보존")
    ap.add_argument("--skip-unit", action="store_true", help="E2E-S12 의 run_tests·run_selftests 재실행을 건너뜀(compileall 만)")
    ap.add_argument("--self-check", action="store_true", help="--skip-unit 명령 조립 순수 검사만 실행 (Docker 불필요)")
    ap.add_argument("--fixture", default=None, help="4d: tests/variants/<name> — fixture·고정 산출물·패키지·기대값을 variant.json 에서 읽는다")
    a = ap.parse_args()
    if a.self_check:
        sys.exit(self_check())
    if a.fixture:
        apply_variant(load_variant(a.fixture))
    SKIP_UNIT = a.skip_unit
    cases = selected_cases(a.all, a.case)
    unknown = [c for c in cases if c not in CASES]
    if unknown:
        print("알 수 없는 케이스: %s" % unknown, file=sys.stderr)
        sys.exit(2)
    if any(c not in NO_WORKSPACE for c in cases) and EXAMPLES.exists() and not docker_available():
        print("❌ Docker 를 사용할 수 없습니다 (docker info 실패) — Docker 가 필요한 케이스를 실행할 수 없습니다: %s"
              % [c for c in cases if c not in NO_WORKSPACE], file=sys.stderr)
        sys.exit(2)
    ws = None
    infra_used = any(c not in INFRA_FREE for c in cases)      # 정적 케이스만 돌면 db 를 올리지 않으므로 스키마 누수 검사를 건너뛴다
    try:
        if any(c not in NO_WORKSPACE for c in cases):
            if not EXAMPLES.exists():
                for c in cases:
                    if c not in NO_WORKSPACE:
                        log(["REQ-156"], c, "frozen artifacts %s/ missing" % EXAMPLES.relative_to(REPO).as_posix(), "FAIL")
                cases = [c for c in cases if c in NO_WORKSPACE]
            else:
                ws = prepare_workspace()
                print(workspace_line(ws), flush=True)           # 4d P-22: 독립된 한 줄 (variants 하네스가 --keep 자식의 작업공간을 찾는다)
                print("workspace:", ws, "RUN_ID:", RUN_ID)
        for c in cases:
            try:
                CASES[c](ws)
            except Exception as exc:  # noqa: BLE001
                log(["?"], c, "exception", "FAIL %s" % exc)
    finally:
        if ws is not None:                                   # docker 케이스를 실제로 돌렸을 때만 docker 를 부른다
            leaked = []
            try:
                leaked = leaked_containers()
            except (RuntimeError, OSError) as exc:
                log(["REQ-133"], "teardown", "leak check", "FAIL %s" % exc)
            if leaked:
                subprocess.run(["docker", "rm", "-f"] + leaked)
                log(["REQ-133"], "teardown", "leaked containers removed", "FAIL %d leaked" % len(leaked))
            schemas = []
            try:
                if infra_used:                               # 인프라를 올린 적이 있으면 엄격하게 검사한다 (db 가 없으면 FAIL)
                    schemas = leaked_schemas(ws)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                log(["REQ-132"], "teardown", "schema leak check", "FAIL %s" % exc)
            for s in schemas:
                try:
                    mysql(ws, "DROP DATABASE IF EXISTS `%s`" % s)
                except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                    log(["REQ-132"], "teardown", "drop leaked schema %s" % s, "FAIL %s" % exc)
            if schemas:
                log(["REQ-132"], "teardown", "leaked schemas dropped", "FAIL %s" % schemas)
            subprocess.run(["docker", "compose", "-f", "docker/docker-compose.yml", "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"],
                           cwd=str(ws), capture_output=True)
            if not a.keep:
                shutil.rmtree(ws, ignore_errors=True)
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("scheduled-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    sys.exit(1 if any(not RED.ok_status(r["status"]) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
