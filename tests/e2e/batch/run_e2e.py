#!/usr/bin/env python3
"""배치 블랙박스 지원 E2E 수용 테스트 (요구사항명세 §E2E, spec §9.3).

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
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
import expected_counts as COUNTS  # noqa: E402  — 수치 단일 출처 (4b Task 21)
import expected_red as RED  # noqa: E402  — 기대 red 매니페스트 (4d R-19)
import variant_profile as VP  # noqa: E402  — 4d variants 프로필 (--fixture)
SKILLS = REPO / "skills"
FIXTURE = REPO / "tests" / "springboot-batch"
EXAMPLES = REPO / "examples" / "batch"
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
COMPOSE_PROJECT = "bbtg-e2e-" + RUN_ID
DB_URL = "jdbc:mysql://localhost:13307/settledb"
DB_USER, DB_PASS = "settle_user", "settle_pass"
WIREMOCK = "http://localhost:9091"
RESULTS = []
LABEL_B8 = "run_tests %s, selftests %s, compileall" % (COUNTS.HARNESS_RATIO, COUNTS.SELFTEST_RATIO)
# 4d R-19: 이 하네스가 남기는 라벨 중 tests/expected_red.py 가 키로 쓸 수 있는 것 (렌더된 "<case>: <msg>" 그대로 — variants --self-check 가 정확히 대조)
RED_LABELS = {"E2E-B8: " + LABEL_B8}


# ── 4d --fixture <tests/variants/X> (spec §12.4, R-15·R-16) ──
# fixture·고정 산출물·DB·패키지·기대 어댑터 id·Dockerfile FROM(runtime_image)·Java 수준·잡 실행 접두를 Variant 에서 읽는다.
# 기본 Variant 의 값은 위 상수 그대로라 플래그가 없으면 명령·단언이 바뀌지 않는다(self-check 가 고정).
PKG = "com.example.settle"
PKG_PATH = PKG.replace(".", "/")


# namedtuple: 다른 하네스가 importlib(spec_from_file_location)로 이 모듈을 읽어도 동작한다 (dataclass 는 sys.modules 등록을 요구한다)
_VARIANT_DEFAULTS = (("name", "springboot-batch"), ("fixture", FIXTURE), ("examples", EXAMPLES), ("db_url", DB_URL), ("db_user", DB_USER),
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
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-" + RUN_ID)
    if ws.exists():
        shutil.rmtree(ws)
    if V.profile is None:
        shutil.copytree(FIXTURE, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    else:                                                   # 4d --fixture: base 복사 + drop + fixture 덮기 (R-4·R-5) — 고정 산출물은 아래 루프
        VP.materialize(V.profile, ws, frozen=False)
        VP.fill_lib(ws, V.profile)
    for sub in ("docker", "src/test", ".bbtg"):
        src = EXAMPLES / sub
        if src.exists():
            shutil.copytree(src, ws / sub, dirs_exist_ok=True)
    # 실행마다 다시 쓰이는 산출물은 스크래치 저장소에서 추적하지 않는다 — 고정 측정 기록(batch-runs/coverage/mutation)이 커밋되면
    # 재측정이 추적 파일을 덮어써 E2E-B6 의 `status --porcelain`(소스 복원 검사)이 더러워진다.
    (ws / ".gitignore").write_text("target/\ndocker/jacoco-agent/\ndocker/jacoco-output/\ndocker/batch-output/\n"
                                   ".bbtg/artifacts/batch-runs/\n.bbtg/artifacts/coverage/\n.bbtg/artifacts/mutation/\n.bbtg/artifacts/e2e/\n",
                                   encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    sh(g + ["init", "-q"], ws, check=True)
    sh(g + ["add", "-A"], ws, check=True)
    sh(g + ["commit", "-q", "-m", "fixture + frozen artifacts"], ws, check=True)
    return ws


def run_batch_job(ws, test_classes, extra=()):
    cmd = [sys.executable, str(SKILLS / "run-batch-job" / "cli.py"),
           "--project-dir", ".", "--docker-compose", "docker/docker-compose.yml", "--project-name", COMPOSE_PROJECT,
           "--test-classes", test_classes, "--base-package", PKG,
           "--db-url", DB_URL, "--db-user", DB_USER, "--db-password", DB_PASS, "--wiremock-url", WIREMOCK,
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


def job_intervals(runs, job):
    return [(_ts(r["started_at"]), _ts(r["ended_at"])) for r in runs if (V.job_launch_prefix + job) in " ".join(r["args"])]


def intervals_overlap(runs, job_a, job_b):
    for a0, a1 in job_intervals(runs, job_a):
        for b0, b1 in job_intervals(runs, job_b):
            if a0 < b1 and b0 < a1:
                return True
    return False


def surefire_counts(out):
    # 마지막 매치 = surefire "Results:" 집계 줄 (병렬 실행 시 클래스별 줄은 순서·건수가 섞여 첫 매치는 집계가 아니다)
    ms = re.findall(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", out)
    return (int(ms[-1][0]), int(ms[-1][1]) + int(ms[-1][2])) if ms else (0, -1)


# ---------------------------------------------------------------- cases

def case_b1(ws):
    reqs = ["REQ-018", "REQ-019"]
    bb = "src/test/java/" + PKG_PATH + "/blackbox/"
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
                "--internal-package", PKG], ws)
        if p.returncode != 0:
            return log(reqs, "E2E-B1", "check-test-code --profile batch " + cls, "FAIL\n" + p.stdout[-1500:])
    p = sh([sys.executable, str(SKILLS / "check-test-code" / "cli.py"), "--profile", "batch",
            "--batch-map", str(ws / ".bbtg/artifacts/batch-map/PurgeRunner.json"),
            "--java-file", str(ws / (bb + "PurgeRunnerRunBlackBoxTest.java")), "--internal-package", PKG], ws)
    log(reqs, "E2E-B1", "frozen artifacts exist and pass batch profile", "PASS" if p.returncode == 0 else "FAIL\n" + p.stdout[-1500:])


def case_b2(ws):
    reqs = ["REQ-021", "REQ-022", "REQ-025", "REQ-026", "REQ-031", "REQ-039", "REQ-050", "REQ-051"]
    p = run_batch_job(ws, "SettlementJobBatchBlackBoxTest,FullScanJobBatchBlackBoxTest,StrictJobBatchBlackBoxTest,LegacyJobBatchBlackBoxTest")
    out = p.stdout + p.stderr
    if p.returncode != 0:
        return log(reqs, "E2E-B2", "coverage loop green", "FAIL rc=%s\n%s" % (p.returncode, out[-3000:]))
    n, bad = surefire_counts(p.stdout)
    if n < 12 or bad != 0:
        return log(reqs, "E2E-B2", "tests run>=12 failures=0", "FAIL run=%s bad=%s" % (n, bad))
    runs, summary = load_runs(ws)
    if len(runs) != summary.get("runs") or not {"runs", "total_seconds", "avg_seconds", "max_concurrency"} <= set(summary):
        return log(reqs, "E2E-B2", "batch-runs summary", "FAIL %s" % summary)
    q = sh([sys.executable, str(SKILLS / "assess-coverage" / "cli.py"), "--classes", "SettlementProcessor,RateClient",
            "--dependency-map", str(ws / ".bbtg/artifacts/dependency-map/settlementJob.md")], ws)
    log(reqs, "E2E-B2", "assess-coverage >=70% PASS", "PASS" if q.returncode == 0 and re.search(r"Overall: (\d+)/\1 PASS, 0/\1 FAIL", q.stdout) else "FAIL\n" + q.stdout[-1500:])
    neg = run_batch_job(ws, "NoSuchBatchTest")
    nout = neg.stdout + neg.stderr
    zero_ok = neg.returncode == 1 and "실행 건수 0" in nout          # EXIT_TESTS + run-batch-job 의 0건 실행 메시지
    log(["REQ-025"], "E2E-B2", "zero tests -> EXIT_TESTS(1) + '실행 건수 0'", "PASS" if zero_ok else "FAIL rc=%s\n%s" % (neg.returncode, nout[-1500:]))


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
    n_full, n_settle = len(job_intervals(runs, "fullScanJob")), len(job_intervals(runs, "settlementJob"))
    if n_full < 1 or n_settle < 1:                     # 기록이 없으면 비겹침은 공허하다
        return log(reqs, "E2E-B4", "run records per job >= 1", "FAIL fullScanJob=%d settlementJob=%d" % (n_full, n_settle))
    log(reqs, "E2E-B4", "fullScanJob(%d)/settlementJob(%d) intervals do not overlap" % (n_full, n_settle),
        "FAIL overlap" if intervals_overlap(runs, "fullScanJob", "settlementJob") else "PASS")


def case_b5(ws):
    p = run_batch_job(ws, "PurgeRunnerRunBlackBoxTest", extra=["--no-coverage"])
    n, bad = surefire_counts(p.stdout)
    ok = p.returncode == 0 and n >= 3 and bad == 0
    log(["REQ-023"], "E2E-B5", "runner happy/dry-run/error(exit 2 + ORDERS unchanged) green", "PASS" if ok else "FAIL\n" + (p.stdout + p.stderr)[-2000:])


def case_b6(ws):
    test_cmd = ("%s %s --project-dir . --docker-compose docker/docker-compose.yml --project-name %s "
                "--test-classes SettlementJobBatchBlackBoxTest --no-coverage --base-package %s "
                "--db-url %s --db-user %s --db-password %s --wiremock-url %s --run-id %s"
                % (sys.executable, SKILLS / "run-batch-job" / "cli.py", COMPOSE_PROJECT, PKG, DB_URL, DB_USER, DB_PASS, WIREMOCK, RUN_ID))
    t0 = time.time()
    p = sh([sys.executable, str(SKILLS / "assess-mutation" / "cli.py"), "run",
            "--file", "src/main/java/" + PKG_PATH + "/batch/SettlementProcessor.java", "--method", "process", "--max-mutants", "8",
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


SKIP_UNIT = False

def regression_commands(skip_unit):
    """단위 회귀 단계의 명령 목록 (순수 함수, --self-check 대상). skip_unit 이면 run_tests·run_selftests 를 뺀다."""
    cmds = []
    if not skip_unit:
        cmds += [[sys.executable, str(REPO / "tests" / "run_tests.py")], [sys.executable, str(REPO / "tests" / "run_selftests.py")]]
    cmds.append([sys.executable, "-m", "compileall", "-q", "skills", "tests"])
    return cmds


def self_check_variant():
    """4d --fixture (R-16): 기본 Variant 의 모든 필드 = 지금 상수, tests/variants/springboot2-batch Variant 는 variant.json 값을 쓰되
    케이스 id 집합(--all)·docs 라벨은 기본과 같다. workspace 줄 형식(P-22)."""
    d = DEFAULT_VARIANT
    want_default = {"name": "springboot-batch", "fixture": REPO / "tests" / "springboot-batch", "examples": REPO / "examples/batch", "db_url": "jdbc:mysql://localhost:13307/settledb",
                    "db_user": "settle_user", "db_pass": "settle_pass", "db_name": "settledb", "base_package": "com.example.settle", "adapter": "boot3",
                    "runtime_image": "eclipse-temurin:17-jre", "java_release": 17, "job_launch_prefix": "spring.batch.job.name=", "profile": None}
    got_default = {k: getattr(d, k) for k in want_default}
    v = load_variant(REPO / "tests" / "variants" / "springboot2-batch")
    want_v = {"fixture": REPO / "tests" / "variants" / "springboot2-batch", "examples": REPO / "examples" / "variants" / "springboot2-batch", "adapter": "boot2",
              "runtime_image": "eclipse-temurin:8-jre", "java_release": 8, "job_launch_prefix": "--spring.batch.job.names=", "base_package": "com.example.settle",
              "db_url": d.db_url}
    got_v = {k: getattr(v, k) for k in want_v}
    ws_line = workspace_line(Path(tempfile.gettempdir()) / "bbtg-e2e-x")
    m = WORKSPACE_LINE_RX.search("noise\n" + ws_line + "\nworkspace: /x RUN_ID: y\n")
    return [
        ("4d: 기본 Variant 필드 = 지금 상수", got_default, want_default),
        ("4d: load_variant(None) is 기본", load_variant(None) is DEFAULT_VARIANT and V is DEFAULT_VARIANT, True),
        ("4d: springboot2-batch Variant 값 = variant.json", got_v, want_v),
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


def case_b8(ws):
    procs = [sh(c, REPO, timeout=1800) for c in regression_commands(SKIP_UNIT)]
    if SKIP_UNIT:                                          # 상위 E2E(L16)가 run_tests·run_selftests 를 따로 판정한다 — 여기서는 compileall 만
        p3 = procs[0]
        log(["REQ-037"], "E2E-B8", "compileall (run_tests·selftests re-run skipped by --skip-unit)", "PASS" if p3.returncode == 0 else "FAIL\n" + (p3.stdout + p3.stderr)[-600:])
        return
    p1, p2, p3 = procs
    ok = (p1.returncode == 0 and p2.returncode == 0 and p3.returncode == 0 and COUNTS.HARNESS_RATIO in p1.stdout
          and COUNTS.SELFTEST_RATIO in p2.stdout)
    log(["REQ-037"], "E2E-B8", LABEL_B8,
        "PASS" if ok else "FAIL\n" + p1.stdout[-800:] + p2.stdout[-800:])


def case_b9(ws):
    p = run_batch_job(ws, "TimeoutDiagnosticTest", extra=["--no-coverage", "--include-tags", "diagnostic"])
    out = p.stdout + p.stderr
    timed_out = "batch timeout" in out and p.returncode != 0
    named = sh(["docker", "ps", "-aq", "--filter", "name=bbtg-%s-" % RUN_ID], REPO).stdout.split()
    log(["REQ-028"], "E2E-B9", "timeout test fails with AssertionError and container removed",
        "PASS" if timed_out and not named else "FAIL leaked=%s timed_out=%s" % (named, timed_out))


def case_b10(ws):
    cmd = [sys.executable, str(SKILLS / "run-batch-job" / "cli.py"), "--project-dir", ".", "--docker-compose", "docker/docker-compose.yml",
           "--project-name", COMPOSE_PROJECT, "--test-classes", "SettlementJobBatchBlackBoxTest", "--base-package", PKG,
           "--db-url", DB_URL, "--db-user", DB_USER, "--db-password", DB_PASS, "--wiremock-url", WIREMOCK, "--run-id", RUN_ID, "--no-coverage"]
    proc = subprocess.Popen(cmd, cwd=str(ws), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    deadline = time.time() + 300                       # 첫 배치 컨테이너가 실제로 뜰 때까지 대기 (고정 sleep 은 빠른 실행에서 종료 후 SIGINT 가 된다)
    observed = False
    while time.time() < deadline and proc.poll() is None:
        if leaked_containers():
            observed = True
            break
        time.sleep(0.5)
    if not observed:                                   # 컨테이너를 보기 전에 끝났거나 시간 초과 — SIGINT 경로를 검증하지 못했다
        if proc.poll() is None:
            proc.kill()
        out = proc.communicate()[0]
        return log(["REQ-045"], "E2E-B10", "batch container observed before SIGINT", "FAIL rc=%s exited_early=%s\n%s" % (proc.returncode, proc.returncode is not None, (out or "")[-1500:]))
    proc.send_signal(signal.SIGINT)
    try:
        proc.communicate(timeout=120)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
    leaked = leaked_containers()
    log(["REQ-045"], "E2E-B10", "container observed, SIGINT -> non-zero exit + leak 0",
        "PASS" if proc.returncode != 0 and not leaked else "FAIL rc=%s leaked=%s" % (proc.returncode, leaked))


def case_b11(ws):
    src = (ws / ("src/test/java/" + PKG_PATH + "/blackbox/StrictJobBatchBlackBoxTest.java")).read_text()
    ok_src = "bbtg.tid" not in src and 'findExecutionByParam("strictJob", "asOfDate"' in src
    p = run_batch_job(ws, "StrictJobBatchBlackBoxTest", extra=["--no-coverage"])
    log(["REQ-033"], "E2E-B11", "strictJob: no bbtg.tid, identity=asOfDate, green", "PASS" if ok_src and p.returncode == 0 else "FAIL src_ok=%s rc=%s" % (ok_src, p.returncode))


def case_b12(ws):
    bm = json.loads((ws / ".bbtg/artifacts/batch-map/legacyJob.json").read_text())
    ps = bm.get("parallel_safety", {})
    src = (ws / ("src/test/java/" + PKG_PATH + "/blackbox/LegacyJobBatchBlackBoxTest.java")).read_text()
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
        reports = "".join(f.read_text(errors="replace") for f in (ws / "target" / "surefire-reports").glob("*.txt")) if (ws / "target" / "surefire-reports").exists() else ""
        waited = [int(x) for x in re.findall(r"메타 미기록:[^\n]*?waited=(\d+)ms", out + reports)]
        # REQ-032: 스키마 부재는 "10초 이내" 에 '메타 미기록' 으로 실패해야 한다 (BatchMeta 는 테이블 부재를 즉시 보고 — MetaProbe EMPTY)
        ok = p.returncode != 0 and bool(waited) and max(waited) <= 11_000
        log(reqs, "E2E-B13", "without schema -> '메타 미기록' within 10±1s (waited=%s ms)" % (sorted(set(waited))[:5]),
            "PASS" if ok else "FAIL rc=%s waited=%s\n%s" % (p.returncode, waited, out[-1500:]))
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
    if docs_mode(V) != "check":                             # R-15: --fixture 실행은 docs 를 기준 실행에 맡긴다
        return log(["REQ-040", "REQ-024"], "docs_check", "README/plugin.json/ci.yml updated", docs_mode(V))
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
    if plugin.get("version") != COUNTS.PLUGIN_VERSION:
        errs.append("version=%s" % plugin.get("version"))
    if not {"spring-batch", "batch"} <= set(plugin.get("keywords", [])):
        errs.append("keywords")
    if str(COUNTS.SELFTEST_SUITES) not in ko or str(COUNTS.HARNESS_CASES) not in ko:
        errs.append("counts %d/%d in README.md" % (COUNTS.SELFTEST_SUITES, COUNTS.HARNESS_CASES))
    if COUNTS.CI_HARNESS not in ci:
        errs.append("ci.yml " + COUNTS.CI_HARNESS)
    log(["REQ-040", "REQ-024"], "docs_check", "README/plugin.json/ci.yml updated", "PASS" if not errs else "FAIL %s" % errs)


CASES = {"E2E-B1": case_b1, "E2E-B2": case_b2, "E2E-B3": case_b3, "E2E-B4": case_b4, "E2E-B5": case_b5, "E2E-B6": case_b6,
         "E2E-B7": case_b7, "E2E-B8": case_b8, "E2E-B9": case_b9, "E2E-B10": case_b10, "E2E-B11": case_b11, "E2E-B12": case_b12,
         "E2E-B13": case_b13, "E2E-B14": case_b14, "docs_check": case_docs}
NO_WORKSPACE = {"E2E-B8", "E2E-B14", "docs_check"}


def main():
    global SKIP_UNIT
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--keep", action="store_true", help="스크래치 저장소 보존")
    ap.add_argument("--skip-unit", action="store_true", help="E2E-B8 의 run_tests·run_selftests 재실행을 건너뜀(compileall 만)")
    ap.add_argument("--self-check", action="store_true", help="--skip-unit 명령 조립 순수 검사만 실행 (Docker 불필요)")
    ap.add_argument("--fixture", default=None, help="4d: tests/variants/<name> — fixture·고정 산출물·패키지·기대값을 variant.json 에서 읽는다")
    a = ap.parse_args()
    if a.self_check:
        sys.exit(self_check())
    if a.fixture:
        apply_variant(load_variant(a.fixture))
    SKIP_UNIT = a.skip_unit
    cases = selected_cases(a.all, a.case)
    if any(c not in NO_WORKSPACE for c in cases) and not docker_available():
        print("❌ Docker 를 사용할 수 없습니다 (docker info 실패) — Docker 가 필요한 케이스를 실행할 수 없습니다: %s"
              % [c for c in cases if c not in NO_WORKSPACE], file=sys.stderr)
        sys.exit(2)
    ws = None
    try:
        if any(c not in NO_WORKSPACE for c in cases):
            if not EXAMPLES.exists():
                for c in cases:
                    if c not in NO_WORKSPACE:
                        log(["REQ-018"], c, "frozen artifacts %s/ missing" % EXAMPLES.relative_to(REPO).as_posix(), "FAIL")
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
        leaked = []
        if any(c not in NO_WORKSPACE for c in cases):     # docker 케이스를 실제로 돌렸을 때만 (docs_check/B14 단독이면 docker 를 부르지 않는다)
            try:
                leaked = leaked_containers()
            except (RuntimeError, OSError) as exc:
                log(["REQ-029"], "teardown", "leak check", "FAIL %s" % exc)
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
    sys.exit(1 if any(not RED.ok_status(r["status"]) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
