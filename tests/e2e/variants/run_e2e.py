#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""배치 실행 형태 확장 4d — 빌드·Java/Spring 버전·멀티 모듈 variants E2E 수용 테스트 (4d spec §12.2: E2E-V1~V8, E2E-V-DOCS, E2E-V-ALL).

바깥 루프 테스트다. 기능(Task 3~22)과 고정 산출물(`examples/variants/*`, Task 23)이 생기기 전에는 red 가 정상이며,
기대 red 는 `tests/expected_red.py` 의 `EXPECTED_RED`(R-19)에 케이스 id 로 등록돼 `XFAIL` 로 찍힌다(exit 0). 단언을 약화하지 않는다.

모드: --all (V1~V8 + V-DOCS, 끝에 E2E-V-ALL 예산) / --case <id> (반복) / --keep (스크래치 보존) / --self-check (Docker 불필요)
환경: BBTG_E2E_RUN_ID (없으면 임의 6자리). 자식 하네스(batch·scheduled·forms)에도 같은 RUN_ID 를 넘긴다.
로그: `REQ-ID: 케이스 설명 ... PASS|FAIL|XFAIL|SKIP` (기존 하네스와 같은 형식). 케이스마다 fixture 원본 불변(REQ-535)과
RUN_ID 잔여 0(REQ-595)을 `common` 줄로 따로 단언한다(이 두 줄은 XFAIL 대상이 아니다).
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parents[3]
SKILLS = REPO / "skills"
sys.path.insert(0, str(REPO / "tests"))
import expected_counts as COUNTS  # noqa: E402,F401  — 수치 단일 출처
import expected_java_release as EJR  # noqa: E402
import expected_red as RED  # noqa: E402
import variant_profile as VP  # noqa: E402

RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
VARIANTS_DIR = REPO / "tests" / "variants"
EXAMPLES_DIR = REPO / "examples" / "variants"
WIREMOCK = "http://localhost:9091"
ADMIN_USER, ADMIN_PASS = "root", "root_pass"
BUDGET = 5400                                                   # REQ-605a: --all 합계 상한 (V1 ≈1266s + V8 ≈1246s 포함)
# 케이스별 참고값(INFO, 강제 아님 — 강제는 BUDGET 하나, forms 하네스 CASE_BUDGET 과 같은 성격). Task 23 실측 --all RUN_ID t23all3(합계 3589s).
CASE_BUDGET = {"E2E-V1": 1473, "E2E-V8": 1401, "E2E-V4": 254, "E2E-V2": 252, "E2E-V3": 153, "E2E-V6": 30, "E2E-V5": 23, "E2E-V7": 3, "E2E-V-DOCS": 0}
CHILD_TIMEOUT = 3600

# Apache Ant (spec D11·§15 — 하네스만 받는다. 제품 코드는 Ant 를 받지 않는다). sha512 = Task 0 baseline.md 실측.
ANT_VERSION = "1.10.15"
ANT_URL = "https://archive.apache.org/dist/ant/binaries/apache-ant-1.10.15-bin.tar.gz"
ANT_SHA512 = "d78427aff207592c024ff1552dc04f7b57065a195c42d398fcffe7a0145e8d00cd46786f5aa52e77ab0fdf81334f065eb8011eecd2b48f7228e97ff4cb20d16c"
ANT_CACHE = Path.home() / ".cache/bbtg/ant"

# README 지원 빌드·버전 표 (REQ-606a, R-26) — 섹션 제목과 셀 낱말. Task 24 가 README 를 이 형식으로 쓴다.
DOCS_SECTION = {"README.md": "지원 빌드·버전", "README.en.md": "Supported builds and versions"}
DOCS_SUPPORTED = {"README.md": "지원", "README.en.md": "supported"}
RUNTIME_LABEL = {"boot2": "Boot 2", "boot3": "Boot 3", "spring5": "Spring 5", "spring6": "Spring 6", "plain_java17": "plain Java"}
BUILD_LABEL = {"maven": "Maven", "gradle": "Gradle", "ant": "Ant", "eclipse": "Eclipse"}
# 기존 하네스가 실제로 돌리는 조합 (batch·scheduled·listener·dbjob = Maven Boot 3 Java 17, forms f2·f3 = Maven Spring 6, f5·f8·f9 = Maven plain)
BASELINE_CELLS = {("maven", "boot3", 17), ("maven", "spring6", 17), ("maven", "plain_java17", 17)}

RESULT_RX = re.compile(r"^(\S+): (\S+) (.*) \.\.\. (PASS|FAIL|XFAIL|SKIP|INFO)\b(.*)$")
WORKSPACE_RX = re.compile(r"^workspace: (\S+)$")              # P-22: batch·scheduled 하네스의 독립된 한 줄
RESULTS = []
CASE_STATE: dict = {}                                           # case → {"lines": n, "xfail": n}
TMP_DIRS: list = []
CHILD_WS: list = []                                             # 자식 하네스가 --keep 으로 남긴 작업공간 (main 바깥 finally 가 정리)
DOCKER_USED = {"on": False}
KEEP = {"on": False}


# ---------------------------------------------------------------- 로그·공통

def log(req_ids, case, msg, status):
    """기존 하네스 형식. 라벨 "<case>: <msg>" 가 EXPECTED_RED 에 있으면 XFAIL/unexpected pass (R-19);
    케이스 id 자체가 EXPECTED_RED 에 있으면 그 케이스의 FAIL 줄은 XFAIL 이고, 케이스가 끝날 때 FAIL 이 하나도 없으면 unexpected pass 다."""
    label = "%s: %s" % (case, msg)
    status = RED.xfail_status(label, status)
    st = CASE_STATE.setdefault(case, {"lines": 0, "xfail": 0})
    if case in RED.EXPECTED_RED and status.startswith("FAIL") and "unexpected pass" not in status:   # final-fix m-4: 라벨 unexpected pass 는 그대로 실패
        status = "XFAIL (owner Task %s) %s" % (RED.EXPECTED_RED[case], status[4:].strip())
    st["lines"] += 1
    st["xfail"] += status.startswith("XFAIL")
    line = "%s: %s %s ... %s" % (",".join(req_ids), case, msg, status)
    print(line, flush=True)
    RESULTS.append({"reqs": req_ids, "case": case, "msg": msg, "status": status})


def finish_case(case):
    """케이스 단위 기대 red: EXPECTED_RED 에 든 케이스가 XFAIL 줄 없이 끝나면 unexpected pass (항목을 지워야 한다)."""
    st = CASE_STATE.get(case, {"lines": 0, "xfail": 0})
    if case in RED.EXPECTED_RED and st["lines"] and not st["xfail"]:
        RESULTS.append({"reqs": ["REQ-605a"], "case": case, "msg": "expected red", "status": "FAIL unexpected pass — remove from tests/expected_red.py"})
        print("REQ-605a: %s expected red ... FAIL unexpected pass — remove from tests/expected_red.py (%s)" % (case, case), flush=True)


def verdict(errs):
    return "PASS" if not errs else "FAIL %s" % errs


def sh(cmd, cwd, timeout=1800, env=None, input_text=None):
    try:
        return subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                              env={**os.environ, **(env or {})}, input=input_text)
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(exc.cmd, 124, (exc.stdout or b"").decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""),
                                           "TIMEOUT %ss" % timeout)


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


def mk_tmp(prefix="bbtg-e2e-v-") -> Path:
    d = Path(tempfile.mkdtemp(prefix=prefix))
    TMP_DIRS.append(d)
    return d


def cleanup_tmp():
    if KEEP["on"]:
        print("kept scratch: %s" % [str(d) for d in TMP_DIRS], flush=True)
        TMP_DIRS.clear()
        return
    while TMP_DIRS:
        shutil.rmtree(TMP_DIRS.pop(), ignore_errors=True)


def tool(name, *args, cwd, env=None, timeout=900):
    """skills/<name>/cli.py 실행 → (CompletedProcess, JSON)."""
    p = sh([sys.executable, SKILLS / name / "cli.py"] + [str(a) for a in args], cwd, timeout=timeout, env=env)
    return p, extract_json(p.stdout)


def runtime_json(ws) -> dict:
    f = Path(ws) / ".bbtg/artifacts/test-env/runtime.json"
    try:
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    except ValueError:
        return {}


def text_hits(roots, needle) -> list:
    """roots 아래 텍스트 파일(.txt·.xml·.log·.json) 중 needle 이 든 파일 목록."""
    hits = []
    for r in roots:
        r = Path(r)
        if not r.is_dir():
            continue
        for f in sorted(r.rglob("*")):
            if f.is_file() and f.suffix in (".txt", ".xml", ".log", ".json"):
                try:
                    if needle in f.read_text(encoding="utf-8", errors="replace"):
                        hits.append(str(f))
                except OSError:
                    pass
    return hits


def surefire(ws) -> dict:
    """<ws>/target/surefire-reports/TEST-*.xml (R-10: Ant·Eclipse 정규화 리포트도 이 위치) + Gradle <ws>/build/test-results/test/TEST-*.xml
    → {(class 단순명, method): status}. (Task 23: multimodule-gradle 은 Gradle 위치에 쓴다 — 메서드 이름의 "()" 는 아래 split 이 뗀다.)"""
    out = {}
    files = [f for d in (Path(ws) / "target" / "surefire-reports", Path(ws) / "build" / "test-results" / "test") for f in sorted(d.glob("TEST-*.xml"))]
    for f in files:
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            continue
        for tc in root.iter("testcase"):
            cls = (tc.get("classname") or "").rsplit(".", 1)[-1]
            status = "fail" if tc.find("failure") is not None else "error" if tc.find("error") is not None else "skip" if tc.find("skipped") is not None else "pass"
            out[(cls, (tc.get("name") or "").split("(")[0])] = status
    return out


def green(res: dict, classes) -> list:
    errs = []
    for c in classes:
        rows = {k: v for k, v in res.items() if k[0] == c}
        if not rows:
            errs.append("%s: no test results" % c)
        errs += ["%s#%s=%s" % (k[0], k[1], v) for k, v in sorted(rows.items()) if v != "pass"]
    return errs


def test_classes(ws, test_root, suffix) -> list:
    root = Path(ws) / test_root
    return sorted(p.stem for p in root.rglob("*%s.java" % suffix)) if root.is_dir() else []


_COMPOSE_DB_RX = {k: re.compile(r"%s:\s*\"?([^\"\s,}]+)" % k) for k in ("MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD")}


def compose_db(compose_file: Path) -> tuple:
    """고정 compose(db 서비스 environment) → (호스트 JDBC URL, user, password, db) — forms 하네스 compose_db 와 같은 규칙."""
    text = compose_file.read_text(encoding="utf-8") if compose_file.exists() else ""
    got = {}
    for k, rx in _COMPOSE_DB_RX.items():
        m = rx.search(text)
        got[k] = m.group(1) if m else ""
    db = got["MYSQL_DATABASE"]
    return ("jdbc:mysql://localhost:13307/%s?connectionTimeZone=UTC" % db, got["MYSQL_USER"], got["MYSQL_PASSWORD"], db)


# ---------------------------------------------------------------- 인터페이스 (계획 Task 2)

def ensure_ant() -> Path:
    """Apache Ant 1.10.15 를 ~/.cache/bbtg/ant 에 받아 sha512 를 대조하고 추출 → ANT_HOME. 불일치면 파일을 지우고 RuntimeError."""
    ANT_CACHE.mkdir(parents=True, exist_ok=True)
    tgz = ANT_CACHE / ("apache-ant-%s-bin.tar.gz" % ANT_VERSION)
    home = ANT_CACHE / ("apache-ant-%s" % ANT_VERSION)
    if not tgz.is_file():
        part = tgz.with_suffix(".part")
        with urllib.request.urlopen(ANT_URL, timeout=300) as r, open(part, "wb") as f:   # noqa: S310 — 고정 https URL
            shutil.copyfileobj(r, f)
        part.replace(tgz)
    digest = hashlib.sha512(tgz.read_bytes()).hexdigest()
    if digest != ANT_SHA512:
        tgz.unlink()
        shutil.rmtree(home, ignore_errors=True)
        raise RuntimeError("Ant %s sha512 mismatch: %s (want %s)" % (ANT_VERSION, digest, ANT_SHA512))
    if not (home / "bin" / "ant").is_file():
        with tarfile.open(tgz) as tf:
            for m in tf.getmembers():                          # 경로 탈출 방지 — 추출 대상이 ANT_CACHE 안인지 확인
                dest = (ANT_CACHE / m.name).resolve()
                if ANT_CACHE.resolve() not in dest.parents and dest != ANT_CACHE.resolve():
                    raise RuntimeError("Ant tarball member escapes cache: %s" % m.name)
            tf.extractall(ANT_CACHE)
        (home / "bin" / "ant").chmod(0o755)
    return home


def ant_env(base: dict) -> dict:
    home = ensure_ant()
    return {**base, "ANT_HOME": str(home), "PATH": str(home / "bin") + ":" + base.get("PATH", os.environ.get("PATH", ""))}


def ensure_image(name) -> list:
    """`docker image inspect` 실패 시 `docker pull`. 실패면 오류 목록(FAIL 근거)."""
    DOCKER_USED["on"] = True
    if sh(["docker", "image", "inspect", name], REPO, timeout=60).returncode == 0:
        return []
    p = sh(["docker", "pull", name], REPO, timeout=900)
    return [] if p.returncode == 0 else ["docker pull %s rc=%s %s" % (name, p.returncode, (p.stdout + p.stderr)[-300:])]


def fill_lib(ws, variant) -> list:
    """lib.txt → mvn dependency:copy(또는 ~/.m2 사본) → ws/lib/ (원본 fixture 는 건드리지 않는다)."""
    return VP.fill_lib(Path(ws), variant)


def materialize(variant_dir, frozen=True) -> Path:
    """variant 디렉터리 → 스크래치(base 복사 + drop + fixture 덮기 + frozen 덮기, R-4·R-5) + lib 채우기. 정리는 cleanup_tmp."""
    v = VP.load_variant(variant_dir)
    ws = mk_tmp("bbtg-e2e-v-%s-%s-" % (v.name, RUN_ID)) / v.name
    VP.materialize(v, ws, frozen=frozen)
    fill_lib(ws, v)
    return ws


def jdk_env(variant) -> dict:
    """jdk.build/jdk.tool → BBTG_BUILD_JAVA_HOME·BBTG_TOOL_JAVA_HOME·JAVA_HOME·PATH."""
    return VP.jdk_env(variant, strict=True)


def run_child_harness(argv, env) -> tuple:
    """자식 하네스를 **항상 --keep 으로** 실행한다(자식은 --keep 이 없으면 finally 에서 작업공간을 지운다).
    반환 (rc, 결과 튜플 목록 (reqs, case, msg, status, rest), workspace: Optional[Path]) — workspace 는 stdout 의 독립된
    `workspace: <path>` 줄(P-22). 파싱한 작업공간은 CHILD_WS 에 등록해 main 의 바깥 finally 도 지운다(Ctrl-C·SIGTERM)."""
    argv = [str(a) for a in argv]
    if "--keep" not in argv:
        argv.append("--keep")
    DOCKER_USED["on"] = True
    p = sh(argv, REPO, timeout=CHILD_TIMEOUT, env={**env, "BBTG_E2E_RUN_ID": RUN_ID})
    try:                                                       # Task 23: 자식의 전체 출력(FAIL 줄 뒤 여러 줄 진단 포함)을 남긴다 — 결과 줄 재로그는 첫 줄만 옮긴다
        out_dir = REPO / ".bbtg" / "artifacts" / "e2e"
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / ("child-%s-%s-%s.log" % (Path(argv[1]).parent.name, RUN_ID, time.strftime("%H%M%S")))).write_text(
            (p.stdout or "") + "\n--- stderr ---\n" + (p.stderr or ""), encoding="utf-8")
    except OSError:
        pass
    rows, ws = [], None
    for ln in (p.stdout or "").splitlines():
        m = RESULT_RX.match(ln)
        if m:
            rows.append(m.groups())
            continue
        w = WORKSPACE_RX.match(ln)
        if w:
            ws = register_child_ws(Path(w.group(1)))
    return p.returncode, rows, ws


def relog_child(reqs, case, rc, lines, label):
    """자식의 결과 줄을 그대로 다시 로그한다(케이스 id 아래). 자식 FAIL 이 하나라도 있으면 FAIL 이 남는다."""
    for _reqs, ccase, cmsg, cstatus, crest in lines:
        log(reqs, case, "child %s: %s %s" % (label, ccase, cmsg), cstatus + crest)
    bad = [row for row in lines if row[3] == "FAIL"]
    log(reqs, case, "child %s exit 0, %d result lines, no FAIL" % (label, len(lines)),
        verdict([] if rc == 0 and lines and not bad else ["rc=%s lines=%d fails=%d" % (rc, len(lines), len(bad))]))


def _norm_ws(path) -> Path:
    """작업공간 경로 정규화 — 부모만 resolve(/var → /private/var 중복 제거), 마지막 구성요소는 그대로 둬 symlink 를 따라가지 않는다."""
    p = Path(os.path.abspath(str(path)))
    return p.parent.resolve() / p.name


def _safe_to_remove(path: Path) -> bool:
    """삭제 전 가드 — symlink 가 아니고 시스템 임시 디렉터리 바로 아래의 bbtg-e2e* 디렉터리일 때만 지운다."""
    tmp = Path(tempfile.gettempdir()).resolve()
    return (not path.is_symlink()) and path.parent == tmp and path.name.startswith("bbtg-e2e")


def register_child_ws(path: Path) -> Path:
    """자식이 --keep 으로 남길 작업공간을 등록한다 — 케이스가 중단돼도 main 의 바깥 finally(drop_all_child_ws)가 지운다."""
    path = _norm_ws(path)                                      # 부모 디렉터리만 resolve — 최종 구성요소의 symlink 는 따라가지 않는다
    if path not in CHILD_WS:
        CHILD_WS.append(path)
    return path


def drop_child_ws(*paths):
    """자식이 --keep 으로 남긴 작업공간을 지운다(variants 실행에 --keep 이 있으면 남긴다)."""
    for p in paths:
        if p is None:
            continue
        q = _norm_ws(p)
        if not KEEP["on"] and _safe_to_remove(q):
            shutil.rmtree(q, ignore_errors=True)
        if q in CHILD_WS:
            CHILD_WS.remove(q)


def drop_all_child_ws():
    drop_child_ws(*list(CHILD_WS))


# 자식 하네스 작업공간 경로 규칙 — prepare_workspace 의 `Path(tempfile.gettempdir()) / (<접두> + RUN_ID)` 와 같다
# (부모가 넘기는 BBTG_E2E_RUN_ID = RUN_ID). --self-check 가 자식 소스에 같은 식이 있는지 대조한다.
CHILD_WS_PREFIX = {"batch": "bbtg-e2e-", "scheduled": "bbtg-e2e-s-"}


def child_ws(kind) -> Path:
    """batch·scheduled 자식 작업공간의 예측 경로 — 자식을 띄우기 **전에** 등록해 Ctrl-C·SIGTERM 에도 바깥 finally 가 지운다."""
    return register_child_ws(Path(tempfile.gettempdir()) / (CHILD_WS_PREFIX[kind] + RUN_ID))


def forms_ws(kind) -> Path:
    """forms 하네스 작업공간 경로 규칙 (tests/e2e/forms/run_e2e.py prepare_workspace) — 등록해서 돌려준다."""
    return register_child_ws(Path(tempfile.gettempdir()) / ("bbtg-e2e-%s-%s" % (kind, RUN_ID)))


def j17_env() -> dict:
    return VP.java_env_for("J17", strict=True)


# ---------------------------------------------------------------- 공통 단언 (REQ-535, REQ-595)

def fixture_changes(repo=None) -> list:
    r = sh(["git", "status", "--porcelain", "--ignored", "--", "tests/variants"], repo or REPO, timeout=60)   # final-fix I-6: gitignored 쓰기(.bbtg/·build/·target/)도
    return [ln for ln in r.stdout.splitlines() if ln.strip()] if r.returncode == 0 else ["git status rc=%s" % r.returncode]


def run_leaks() -> list:
    """RUN_ID 잔여: label bbtg.run=<RUN_ID> 컨테이너, compose 프로젝트 이름이 -<RUN_ID> 로 끝나는 컨테이너·네트워크·볼륨. docker 실패는 누수 0 이 아니다."""
    out = []
    p = sh(["docker", "ps", "-aq", "--filter", "label=bbtg.run=" + RUN_ID], REPO, timeout=60)
    if p.returncode != 0:
        raise RuntimeError("docker ps rc=%s %s" % (p.returncode, p.stderr[-200:]))
    out += ["container:" + c for c in p.stdout.split()]
    p = sh(["docker", "ps", "-a", "--format", '{{.ID}} {{.Label "com.docker.compose.project"}}'], REPO, timeout=60)
    out += ["container:%s(%s)" % tuple(ln.split()[:2]) for ln in p.stdout.splitlines() if len(ln.split()) == 2 and ln.split()[1].endswith("-" + RUN_ID)]
    for kind in ("network", "volume"):
        p = sh(["docker", kind, "ls", "--format", "{{.Name}}"], REPO, timeout=60)
        out += ["%s:%s" % (kind, n) for n in p.stdout.split() if re.search(r"-%s(_|$)" % re.escape(RUN_ID), n)]
    return sorted(set(out))


def remove_leaks(leaks):
    """이 RUN_ID 의 잔여만 지운다 (라벨·프로젝트 이름으로 한정 — 무차별 정리 금지)."""
    for item in leaks:
        kind, _, rest = item.partition(":")
        ident = rest.split("(")[0]
        if kind == "container":
            subprocess.run(["docker", "rm", "-f", ident], capture_output=True)
        elif kind in ("network", "volume"):
            subprocess.run(["docker", kind, "rm", ident], capture_output=True)


def common_checks(case, removed=()):
    log(["REQ-535"], "common", "%s: fixture originals unchanged (git status --porcelain --ignored tests/variants)" % case, verdict(fixture_changes()))
    if not DOCKER_USED["on"]:
        log(["REQ-595"], "common", "%s: RUN_ID %s leftovers 0 (static case — docker not started; %d scratch dirs removed)" % (case, RUN_ID, len(removed)),
            verdict([str(d) for d in removed if Path(d).exists()] if not KEEP["on"] else []))
        return
    try:
        leaks = run_leaks()
    except (RuntimeError, OSError) as exc:
        return log(["REQ-595"], "common", "%s: RUN_ID %s leftovers 0" % (case, RUN_ID), "FAIL leak check could not run: %s" % exc)
    if leaks:
        remove_leaks(leaks)
    log(["REQ-595"], "common", "%s: RUN_ID %s leftovers 0 (containers·compose projects·networks·volumes)" % (case, RUN_ID), verdict(leaks))


# ---------------------------------------------------------------- 케이스

def case_v1():
    """E2E-V1: batch --all --fixture springboot2-batch (Boot 2 / Batch 4 / Java 8)."""
    reqs = ["REQ-586a", "REQ-588a", "REQ-603a", "REQ-603b"]
    v = VP.load_variant(VARIANTS_DIR / "springboot2-batch")
    log(reqs, "E2E-V1", "runtime image %s available" % v.runtime_image, verdict(ensure_image(v.runtime_image)))
    pre = child_ws("batch")                                   # 실행 전 등록 (중단돼도 정리)
    rc, lines, ws = run_child_harness([sys.executable, REPO / "tests/e2e/batch/run_e2e.py", "--all", "--keep", "--fixture", "tests/variants/springboot2-batch"],
                                      {**j17_env()})
    try:
        relog_child(reqs, "E2E-V1", rc, lines, "batch --all --fixture springboot2-batch")
        if ws is None or not ws.is_dir():
            return log(reqs, "E2E-V1", "child workspace line (workspace: <path>) present", "FAIL workspace=%s" % ws)
        runs = text_hits([ws / ".bbtg/artifacts/batch-runs", ws / "target/surefire-reports"], v.expect.get("job_launch_prefix", "--spring.batch.job.names="))
        log(["REQ-586a"], "E2E-V1", "run records/launch logs carry --spring.batch.job.names=", verdict([] if runs else ["no --spring.batch.job.names= in batch-runs/surefire output"]))
        df = ws / "docker/Dockerfile"
        frm = df.read_text(encoding="utf-8").splitlines()[0].strip() if df.is_file() and df.read_text(encoding="utf-8").strip() else ""
        log(["REQ-588a"], "E2E-V1", "Dockerfile FROM eclipse-temurin:8-jre", verdict([] if frm == "FROM eclipse-temurin:8-jre" else ["FROM=%r" % frm]))
    finally:
        drop_child_ws(ws, pre)


def case_v8():
    """E2E-V8: scheduled --all --fixture springboot2-scheduled (V1 과 같은 방식)."""
    reqs = ["REQ-586b", "REQ-588a"]
    v = VP.load_variant(VARIANTS_DIR / "springboot2-scheduled")
    log(reqs, "E2E-V8", "runtime image %s available" % v.runtime_image, verdict(ensure_image(v.runtime_image)))
    pre = [child_ws("scheduled"), child_ws("batch")]          # 실행 전 등록 — scheduled S10 은 batch 작업공간(bbtg-e2e-<RUN_ID>)도 만든다
    rc, lines, ws = run_child_harness([sys.executable, REPO / "tests/e2e/scheduled/run_e2e.py", "--all", "--keep", "--fixture", "tests/variants/springboot2-scheduled"],
                                      {**j17_env()})
    try:
        relog_child(reqs, "E2E-V8", rc, lines, "scheduled --all --fixture springboot2-scheduled")
        if ws is None or not ws.is_dir():
            return log(reqs, "E2E-V8", "child workspace line (workspace: <path>) present", "FAIL workspace=%s" % ws)
        df = ws / "docker/Dockerfile"
        frm = df.read_text(encoding="utf-8").splitlines()[0].strip() if df.is_file() and df.read_text(encoding="utf-8").strip() else ""
        log(["REQ-588a"], "E2E-V8", "Dockerfile FROM eclipse-temurin:8-jre", verdict([] if frm == "FROM eclipse-temurin:8-jre" else ["FROM=%r" % frm]))
    finally:
        drop_child_ws(ws, *pre)


def _forms_child(case, reqs, cases, mapping) -> tuple:
    for k in mapping:
        forms_ws(k.lower())                                    # 실행 중 중단돼도 바깥 finally 가 지우도록 먼저 등록
    fmap = ",".join("%s=tests/variants/%s" % (k, n) for k, n in mapping.items())
    argv = [sys.executable, REPO / "tests/e2e/forms/run_e2e.py"] + sum((["--case", c] for c in cases), []) + ["--keep", "--fixture-map", fmap]
    rc, lines, _ws = run_child_harness(argv, {**j17_env()})
    relog_child(reqs, case, rc, lines, "forms %s --fixture-map %s" % (" ".join(cases), fmap))
    return rc, lines


def case_v2():
    """E2E-V2: forms case_f2·case_f3 를 spring5-* fixture 로 (Java 11 / Spring 5)."""
    reqs = ["REQ-585a"]
    log(reqs, "E2E-V2", "runtime image eclipse-temurin:11-jre available", verdict(ensure_image("eclipse-temurin:11-jre")))
    try:
        _forms_child("E2E-V2", reqs, ["E2E-F2", "E2E-F3"], {"F2": "spring5-batch-plain", "F3": "spring5-quartz-plain"})
        for kind in ("f2", "f3"):
            rt = runtime_json(forms_ws(kind))
            got = (rt.get("java_release"), rt.get("runtime_image"), rt.get("adapter"))
            log(reqs, "E2E-V2", "%s runtime.json java_release 11, runtime_image eclipse-temurin:11-jre, adapter spring5" % kind,
                verdict([] if got == (11, "eclipse-temurin:11-jre", "spring5") else ["got=%s" % (got,)]))
    finally:
        drop_child_ws(forms_ws("f2"), forms_ws("f3"))


def _artifact_ids(lib_dir: Path) -> dict:
    """<artifactId>-<version>.jar → {artifactId: version} (버전 = 숫자로 시작하는 마지막 '-' 뒤 부분)."""
    out = {}
    for f in sorted(lib_dir.glob("*.jar")) if lib_dir.is_dir() else []:
        m = re.match(r"^(.+?)-(\d[^-]*(?:-[A-Za-z0-9.]+)*)\.jar$", f.name)
        out[m.group(1) if m else f.stem] = m.group(2) if m else ""
    return out


def maven_baseline_ids() -> tuple:
    """기준 fixture tests/spring-batch-plain 을 스크래치에서 mvn package + copy-dependencies(runtime) → target/bbtg-lib 의 artifactId (R-25)."""
    ws = mk_tmp("bbtg-e2e-v-mvnbase-") / "spring-batch-plain"
    shutil.copytree(REPO / "tests" / "spring-batch-plain", ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    p = sh(["mvn", "-q", "-DskipTests", "package", "dependency:copy-dependencies", "-DincludeScope=runtime", "-DoutputDirectory=target/bbtg-lib"],
           ws, timeout=1200, env=j17_env())
    return (_artifact_ids(ws / "target/bbtg-lib"), [] if p.returncode == 0 else ["baseline mvn rc=%s %s" % (p.returncode, (p.stdout + p.stderr)[-400:])])


def case_v3():
    """E2E-V3: forms case_f2(gradle-batch-plain)·case_f8(gradle-java-executor, Java 21)."""
    reqs = ["REQ-587a", "REQ-600a"]
    for img in ("eclipse-temurin:17-jre", "eclipse-temurin:21-jre"):
        log(reqs, "E2E-V3", "runtime image %s available" % img, verdict(ensure_image(img)))
    try:
        _forms_child("E2E-V3", reqs, ["E2E-F2", "E2E-F8"], {"F2": "gradle-batch-plain", "F8": "gradle-java-executor"})
        f2, f8 = forms_ws("f2"), forms_ws("f8")
        rt = runtime_json(f2)
        log(["REQ-587a"], "E2E-V3", "f2 runtime.json build gradle, strategy copy_dependencies, build/bbtg-lib exists",
            verdict([] if (rt.get("build"), rt.get("strategy"), (f2 / "build/bbtg-lib").is_dir()) == ("gradle", "copy_dependencies", True)
                    else ["build=%s strategy=%s lib=%s" % (rt.get("build"), rt.get("strategy"), (f2 / "build/bbtg-lib").is_dir())]))
        base, berrs = maven_baseline_ids()
        got = _artifact_ids(f2 / "build/bbtg-lib")
        diff = sorted(set(base) ^ set(got))
        log(["REQ-587a"], "E2E-V3", "build/bbtg-lib artifactId set == maven target/bbtg-lib artifactId set (R-25)",
            verdict(berrs + ([] if base and not diff else ["only-maven=%s only-gradle=%s" % (sorted(set(base) - set(got)), sorted(set(got) - set(base)))])))
        vers = ["%s (%s vs %s)" % (a, base[a], got[a]) for a in sorted(set(base) & set(got)) if base[a] != got[a]]
        log(["REQ-587a"], "E2E-V3", "version differences: %s" % (", ".join(vers) or "none"), "INFO")
        rt8 = runtime_json(f8)
        log(["REQ-600a"], "E2E-V3", "f8 runtime.json runtime_image eclipse-temurin:21-jre", verdict([] if rt8.get("runtime_image") == "eclipse-temurin:21-jre" else ["got=%s" % rt8.get("runtime_image")]))
        ready = text_hits([f8 / "target/surefire-reports", f8 / "build/test-results", f8 / ".bbtg/artifacts/batch-runs"], "BBTG_AGENT ready")
        rerun_errs = [] if ready else _agent_ready_rerun(f8, VP.load_variant(VARIANTS_DIR / "gradle-java-executor"))
        if not ready:
            ready = text_hits([f8 / ".bbtg/artifacts/batch-runs"], "BBTG_AGENT ready")
        log(["REQ-587a"], "E2E-V3", "f8 agent signal 'BBTG_AGENT ready' in test/SUT logs", verdict(rerun_errs + ([] if ready else ["no BBTG_AGENT ready"])))
        rep = f8 / "build/reports/server-coverage"
        log(["REQ-600a"], "E2E-V3", "f8 coverage report dir build/reports/server-coverage exists (JaCoCo on class major 65)", verdict([] if rep.is_dir() else ["missing %s" % rep]))
    finally:
        drop_child_ws(forms_ws("f2"), forms_ws("f8"))


def _agent_ready_rerun(ws, v) -> list:
    """Task 23: forms case_f8 의 마지막 실행(IgnoreMain 진단, agent 없음)이 실행 기록·리포트를 지운다(run-scheduled-job 은 실행마다 batch-runs/<RUN_ID> 를
    새로 쓴다) — agent 경로 테스트(executorAgent_ 메서드가 있는 클래스)만 같은 작업공간에서 다시 돌려 run record stdout_tail 의 agent 준비 신호를 본다.
    compose 프로젝트는 forms 하네스와 같은 bbtg-e2e-f8-<RUN_ID>(누수 검사 대상) — 끝나면 down -v."""
    classes = sorted(f.stem for f in (ws / v.test_source_root).rglob("*ScheduledBlackBoxTest.java") if "executorAgent_" in f.read_text(encoding="utf-8"))
    if not classes:
        return ["no frozen test with executorAgent_ under %s" % v.test_source_root]
    project, compose_file = "bbtg-e2e-f8-%s" % RUN_ID, "docker/docker-compose.yml"
    db = compose_db(ws / compose_file)
    env = {**jdk_env(v)}
    try:
        DOCKER_USED["on"] = True
        up = sh(["docker", "compose", "-f", compose_file, "-p", project, "up", "-d", "--wait", "db", "wiremock"], ws, timeout=600)
        r, _ = tool("run-scheduled-job", "--project-dir", ".", "--docker-compose", compose_file, "--project-name", project, "--base-package", v.base_package,
                    "--db-url", db[0], "--db-user", db[1], "--db-password", db[2], "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS,
                    "--wiremock-url", WIREMOCK, "--run-id", RUN_ID, "--skip-package", "--no-coverage", "--test-classes", ",".join(classes), cwd=ws, env=env, timeout=1800)
        return (["infra up rc=%s" % up.returncode] if up.returncode else []) + ([] if r.returncode == 0 else ["agent rerun rc=%s %s" % (r.returncode, (r.stdout + r.stderr)[-400:])])
    finally:
        sh(["docker", "compose", "-f", compose_file, "-p", project, "down", "-v", "--remove-orphans"], ws, timeout=300)


def _layout_tools(ws, env, case, reqs, name):
    """plan-tests·derive-test-data·scan-test-assets 를 --layout 으로 → src/java 엔트리(SettleMain·settleJob)를 찾는다."""
    layout = ".bbtg/artifacts/test-env/runtime.json"
    tool("inspect-batch", "--path", ".", "--job", "settleJob", "--module", "batch-app", cwd=ws, env=env)
    bm = ws / ".bbtg/artifacts/batch-map/settleJob.json"
    tool("dependency-map", "--entry-kind", "batch", "--batch-map", bm, cwd=ws, env=env)
    outs = {
        "plan-tests": tool("plan-tests", "--entry-kind", "batch", "--batch-map", bm, "--layout", layout, cwd=ws, env=env)[0],
        "derive-test-data": tool("derive-test-data", "--entry", "batch settleJob", "--project-root", ".", "--layout", layout, cwd=ws, env=env)[0],
        "scan-test-assets": tool("scan-test-assets", "--path", ".", "--entry", "batch settleJob", "--layout", layout, "--no-save", cwd=ws, env=env)[0],
    }
    for t, p in outs.items():
        text = p.stdout + p.stderr
        log(reqs, case, "%s: %s --layout finds the src/java entry (SettleMain|settleJob)" % (name, t),
            verdict([] if p.returncode == 0 and ("SettleMain" in text or "settleJob" in text) else ["rc=%s %s" % (p.returncode, text[-400:])]))


def _v4_one(name):
    case = "E2E-V4"
    reqs_a = ["REQ-589a"] if name == "multimodule" else ["REQ-589b"]
    v = VP.load_variant(VARIANTS_DIR / name)
    env = {**jdk_env(v)}
    ws = materialize(VARIANTS_DIR / name)
    p, d = tool("inspect-batch", "--path", ".", "--list", "--no-save", cwd=ws, env=env)
    rows = d.get("entry_points") or []
    mods = {r.get("module") for r in rows}
    log(reqs_a, case, "%s: inspect-batch --list entries carry module ∈ {batch-app, cron-app}, none from common" % name,
        verdict([] if p.returncode == 0 and mods == {"batch-app", "cron-app"} else ["rc=%s modules=%s" % (p.returncode, sorted(map(str, mods)))]))
    want = {(m, n) for m, ns in (v.expect.get("entries") or {}).items() for n in ns}
    got = {(r.get("module"), r.get("name")) for r in rows}
    log(reqs_a, case, "%s: entries per module = expect.entries" % name, verdict([] if want and want <= got else ["missing=%s" % sorted(want - got)]))
    p, _d = tool("prepare-test-env", "--path", ".", cwd=ws, env=env)
    log(["REQ-604a"], case, "%s: prepare-test-env without --module → exit 2 listing batch-app, cron-app" % name,
        verdict([] if p.returncode == 2 and "batch-app, cron-app" in p.stderr else ["rc=%s %s" % (p.returncode, p.stderr[-300:])]))
    p, _d = tool("prepare-test-env", "--path", ".", "--module", "batch-app", "--resolve-classpath", cwd=ws, env=env)
    rt = runtime_json(ws)
    log(["REQ-604b"], case, "%s: prepare-test-env --module batch-app → runtime.module batch-app, adapter spring5, java_release 11" % name,
        verdict([] if p.returncode == 0 and (rt.get("module"), rt.get("adapter"), rt.get("java_release")) == ("batch-app", "spring5", 11)
                else ["rc=%s module=%s adapter=%s release=%s" % (p.returncode, rt.get("module"), rt.get("adapter"), rt.get("java_release"))]))
    _layout_tools(ws, env, case, ["REQ-589c"], name)
    project = "bbtg-e2e-v4-%s-%s" % (name, RUN_ID)
    compose_file = "docker/docker-compose.yml"
    db = compose_db(ws / compose_file)
    base = ["--project-dir", ".", "--docker-compose", compose_file, "--project-name", project, "--base-package", v.base_package,
            "--db-url", db[0], "--db-user", db[1], "--db-password", db[2], "--wiremock-url", WIREMOCK, "--run-id", RUN_ID]
    try:
        up = sh(["docker", "compose", "-f", compose_file, "-p", project, "up", "-d", "--wait", "db", "wiremock"], ws, timeout=600)
        DOCKER_USED["on"] = True
        classes = test_classes(ws, "batch-app/src/test/java", "BatchBlackBoxTest")
        pr, _ = tool("run-batch-job", *base, "--module", "batch-app", "--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS,
                     cwd=ws, env=env, timeout=1800)
        tool("inspect-batch", "--path", ".", "--job", "settleJob", "--module", "batch-app", cwd=ws, env=env)
        r, _ = tool("run-batch-job", *base, "--module", "batch-app", "--test-classes", ",".join(classes), cwd=ws, env=env, timeout=1800)
        res = surefire(ws / "batch-app")
        execs = list((ws / "docker/jacoco-output").glob("*.exec")) if (ws / "docker/jacoco-output").is_dir() else []
        report = ws / "batch-app" / ("target/site/server-coverage" if v.build == "maven" else "build/reports/server-coverage")
        log(["REQ-589a" if name == "multimodule" else "REQ-589b", "REQ-604b"], case,
            "%s: --module batch-app F2 tests green + JaCoCo exec + %s" % (name, report.relative_to(ws)),
            verdict((["infra up rc=%s" % up.returncode] if up.returncode else []) + (["probe rc=%s" % pr.returncode] if pr.returncode else [])
                    + (["no frozen *BatchBlackBoxTest under batch-app/src/test/java"] if not classes else green(res, classes))
                    + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, (r.stdout + r.stderr)[-600:])])
                    + ([] if execs else ["no docker/jacoco-output/*.exec"]) + ([] if report.is_dir() else ["missing %s" % report.relative_to(ws)])))
        p, _d = tool("prepare-test-env", "--path", ".", "--module", "cron-app", "--resolve-classpath", cwd=ws, env=env)
        rt = runtime_json(ws)
        sclasses = test_classes(ws, "cron-app/src/test/java", "ScheduledBlackBoxTest")
        sbase = base + ["--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS]
        ag, _ = tool("run-scheduled-job", *sbase, "--module", "cron-app", "--build-agent", cwd=ws, env=env, timeout=1800)
        r, _ = tool("run-scheduled-job", *sbase, "--module", "cron-app", "--test-classes", ",".join(sclasses), cwd=ws, env=env, timeout=1800)
        res = surefire(ws / "cron-app")
        log(["REQ-589a" if name == "multimodule" else "REQ-589b", "REQ-604b"], case, "%s: --module cron-app → runtime.module cron-app + --build-agent + F9 tests green" % name,
            verdict(([] if p.returncode == 0 and rt.get("module") == "cron-app" else ["prepare rc=%s module=%s" % (p.returncode, rt.get("module"))])
                    + ([] if ag.returncode == 0 else ["build-agent rc=%s" % ag.returncode])
                    + (["no frozen *ScheduledBlackBoxTest under cron-app/src/test/java"] if not sclasses else green(res, sclasses))
                    + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, (r.stdout + r.stderr)[-600:])])))
    finally:
        sh(["docker", "compose", "-f", compose_file, "-p", project, "down", "-v", "--remove-orphans"], ws, timeout=300)


def case_v4():
    """E2E-V4: multimodule·multimodule-gradle — module 필드, --module 오류·선택, --layout 공용 도구, F2·F9 green + JaCoCo."""
    log(["REQ-589a"], "E2E-V4", "runtime image eclipse-temurin:11-jre available", verdict(ensure_image("eclipse-temurin:11-jre")))
    for name in ("multimodule", "multimodule-gradle"):
        try:
            _v4_one(name)
        except Exception as exc:  # noqa: BLE001 — 한 fixture 의 예외가 다른 fixture 단언을 막지 않게
            log(["REQ-589a" if name == "multimodule" else "REQ-589b"], "E2E-V4", "%s: exception" % name, "FAIL %s" % exc)


def _entrypoint_cp(rt: dict) -> str:
    ep = rt.get("entrypoint") or []
    return ep[ep.index("-cp") + 1] if "-cp" in ep and ep.index("-cp") + 1 < len(ep) else ""


def _classpath_order_errs(ws, rt, prefix) -> list:
    cpf = ws / ".bbtg/build/lib/classpath.txt"
    lines = [ln.strip() for ln in cpf.read_text(encoding="utf-8").splitlines() if ln.strip()] if cpf.is_file() else []
    # Task 23 매칭 보정: build_adapters.base.ordered_lib 는 줄마다 `lib/NNN-…`(lib 디렉터리 기준 이름 = /app/lib/NNN-…) 를 쓴다 — 접두 `lib/` 를 떼고 본다
    lines = [ln[len("lib/"):] if ln.startswith("lib/") else ln for ln in lines]
    errs = [] if lines else ["missing/empty .bbtg/build/lib/classpath.txt"]
    errs += [] if lines and lines[0].startswith("000-") else ["classpath.txt first line %r (want 000-…)" % (lines[0] if lines else None)]
    errs += ["test-only jar in classpath.txt: %s" % x for x in lines if re.match(r"^\d+-(junit|hamcrest)", x)]
    cp = _entrypoint_cp(rt)
    want = prefix + ":".join("/app/lib/" + x for x in lines)
    errs += [] if cp == want else ["entrypoint -cp %r != %r" % (cp[:200], want[:200])]
    return errs


def _recipe_dockerfile(out: dict) -> str:
    return next((v for v in (out.get("recipes") or {}).values() if isinstance(v, str) and v.lstrip().startswith("FROM ")), "")


def case_v5():
    """E2E-V5: legacy-ant — build=ant(.classpath 공존), release 8, classpath.txt 순서 -cp, agent ready(clock = batch-map agent.clock 유무) on Java 8, JaCoCo(class_output_dirs)."""
    reqs = ["REQ-597a", "REQ-588a", "REQ-588b", "REQ-600c", "REQ-602a"]
    v = VP.load_variant(VARIANTS_DIR / "legacy-ant")
    log(reqs, "E2E-V5", "runtime image %s available" % v.runtime_image, verdict(ensure_image(v.runtime_image)))
    try:
        env = ant_env(jdk_env(v))
    except Exception as exc:  # noqa: BLE001
        return log(["REQ-597a"], "E2E-V5", "Apache Ant %s download + sha512" % ANT_VERSION, "FAIL %s" % exc)
    log(["REQ-597a"], "E2E-V5", "Apache Ant %s download + sha512 %s…" % (ANT_VERSION, ANT_SHA512[:12]), "PASS")
    ws = materialize(VARIANTS_DIR / "legacy-ant")
    p, out = tool("prepare-test-env", "--path", ".", "--resolve-classpath", cwd=ws, env=env)
    rt = runtime_json(ws)
    got = {k: rt.get(k) for k in ("build", "java_release", "runtime_image", "strategy", "lib_dir")}
    want = {"build": "ant", "java_release": 8, "runtime_image": "eclipse-temurin:8-jre", "strategy": "copy_dependencies", "lib_dir": ".bbtg/build/lib"}
    log(["REQ-597a", "REQ-588a"], "E2E-V5", "prepare-test-env --resolve-classpath → build ant, java_release 8, eclipse-temurin:8-jre, copy_dependencies, .bbtg/build/lib",
        verdict([] if p.returncode == 0 and got == want else ["rc=%s got=%s" % (p.returncode, got)]))
    log(["REQ-602a"], "E2E-V5", "classpath.txt starts 000-, no junit/hamcrest, entrypoint -cp = classpath.txt order",
        verdict(_classpath_order_errs(ws, rt, "/bbtg-overlay:/app/app.jar:")))
    df = _recipe_dockerfile(out)
    log(["REQ-588a"], "E2E-V5", "rendered Dockerfile FROM eclipse-temurin:8-jre", verdict([] if df.startswith("FROM eclipse-temurin:8-jre") else ["dockerfile=%r" % df[:80]]))
    project = "bbtg-e2e-v5-%s" % RUN_ID
    compose_file = "docker/docker-compose.yml"
    db = compose_db(ws / compose_file)
    base = ["--project-dir", ".", "--docker-compose", compose_file, "--project-name", project, "--base-package", v.base_package,
            "--db-url", db[0], "--db-user", db[1], "--db-password", db[2], "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS,
            "--wiremock-url", WIREMOCK, "--run-id", RUN_ID]
    try:
        DOCKER_USED["on"] = True
        up = sh(["docker", "compose", "-f", compose_file, "-p", project, "up", "-d", "--wait", "db", "wiremock"], ws, timeout=600)
        ag, _ = tool("run-scheduled-job", *base, "--build-agent", cwd=ws, env=env, timeout=1800)
        classes = test_classes(ws, v.test_source_root, "ScheduledBlackBoxTest")
        r, _ = tool("run-scheduled-job", *base, "--test-classes", ",".join(classes), cwd=ws, env=env, timeout=2400)
        res = surefire(ws)
        log(["REQ-597a", "REQ-602a"], "E2E-V5", "F8·F9 tests under bbtg-test/java green + target/surefire-reports/TEST-*.xml",
            verdict((["infra up rc=%s" % up.returncode] if up.returncode else []) + ([] if ag.returncode == 0 else ["build-agent rc=%s" % ag.returncode])
                    + (["no frozen *ScheduledBlackBoxTest under bbtg-test/java"] if not classes else green(res, classes))
                    + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, (r.stdout + r.stderr)[-600:])])
                    + ([] if list((ws / "target/surefire-reports").glob("TEST-*.xml")) else ["no target/surefire-reports/TEST-*.xml"])))
        # Task 23 판정 보정: agent 의 준비 신호는 `BBTG_AGENT ready version=… sites=… clock=yes|no` — clock 은 batch-map agent.clock 이 있을 때(4c hand_rolled F9)만 yes 다.
        # legacy-ant 의 F9 는 cron4j(agent cron4j_fire, clock 없음)라 clock=no 가 정답이다 → 고정 batch-map 에 agent.clock 이 있으면 clock=yes, 없으면 clock=no 를 요구한다
        # (spec E2E-V5·REQ-588b 문구 "clock=yes" 는 Task 24 정오표). 신호는 run record stdout_tail 에 남는다(ScheduledLauncher.stop, Task 23).
        want_clock = "yes" if any(((json.loads(f.read_text(encoding="utf-8")).get("agent") or {}).get("clock")) for f in (ws / ".bbtg/artifacts/batch-map").glob("*.json")
                                   if f.name != "index.json") else "no"
        rx = re.compile(r"BBTG_AGENT ready version=\S+ sites=\S+ clock=%s\b" % want_clock)
        rdy = [h for h in text_hits([ws / "target/surefire-reports", ws / ".bbtg/build/test-reports", ws / ".bbtg/artifacts/batch-runs"], "BBTG_AGENT ready")
               if rx.search(Path(h).read_text(encoding="utf-8", errors="replace"))]
        log(["REQ-588b", "REQ-600c"], "E2E-V5", "SUT log 'BBTG_AGENT ready … clock=<yes if batch-map agent.clock else no>' on Java 8 JVM (want clock=%s)" % want_clock,
            verdict([] if rdy else ["no 'BBTG_AGENT ready … clock=%s'" % want_clock]))
        execs = list((ws / "docker/jacoco-output").glob("*.exec")) if (ws / "docker/jacoco-output").is_dir() else []
        rep = ws / ".bbtg/build/reports/server-coverage/index.html"
        log(["REQ-597a"], "E2E-V5", "JaCoCo exec + report over adapter class_output_dirs (build/classes, R-17) at .bbtg/build/reports/server-coverage",
            verdict(([] if execs else ["no docker/jacoco-output/*.exec"]) + ([] if rep.is_file() else ["missing %s" % rep.relative_to(ws)])
                    + ([] if (ws / "build/classes").is_dir() else ["no build/classes (Ant destdir)"])))
    finally:
        sh(["docker", "compose", "-f", compose_file, "-p", project, "down", "-v", "--remove-orphans"], ws, timeout=300)


def _write_empty_jar(path: Path):
    import zipfile
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")


def eclipse_var_variant(ws: Path) -> Path:
    """legacy-eclipse 스크래치 사본의 .classpath 에 var 항목을 넣은 변형 (원본은 건드리지 않는다)."""
    cp = ws / ".classpath"
    text = cp.read_text(encoding="utf-8")
    cp.write_text(text.replace('\t<classpathentry kind="output" path="bin"/>', '\t<classpathentry kind="var" path="MYLIB/extra.jar"/>\n\t<classpathentry kind="output" path="bin"/>'),
                  encoding="utf-8")
    return ws


def case_v6():
    """E2E-V6: legacy-eclipse — .bbtg/build/classes 컴파일(MS949), classes_dir, -cp 순서, F2(Batch 4 메타)·F9 one_shot green, check-test-code, var 변형."""
    reqs = ["REQ-598a", "REQ-588a", "REQ-589c", "REQ-603a", "REQ-602a"]
    v = VP.load_variant(VARIANTS_DIR / "legacy-eclipse")
    env = {**jdk_env(v)}
    log(reqs, "E2E-V6", "runtime image %s available" % v.runtime_image, verdict(ensure_image(v.runtime_image)))
    ws = materialize(VARIANTS_DIR / "legacy-eclipse")
    p, out = tool("prepare-test-env", "--path", ".", "--resolve-classpath", cwd=ws, env=env)
    rt = runtime_json(ws)
    got = {k: rt.get(k) for k in ("build", "strategy", "app_artifact", "java_release", "runtime_image")}
    want = {"build": "eclipse", "strategy": "classes_dir", "app_artifact": ".bbtg/build/classes", "java_release": 8, "runtime_image": "eclipse-temurin:8-jre"}
    log(["REQ-598a", "REQ-588a"], "E2E-V6", "prepare-test-env → build eclipse, classes_dir, app_artifact .bbtg/build/classes, java_release 8",
        verdict([] if p.returncode == 0 and got == want else ["rc=%s got=%s" % (p.returncode, got)]))
    log(["REQ-598a"], "E2E-V6", ".bbtg/build/classes/com/example/eclipse/Messages.class compiled (MS949), IDE bin/ not created",
        verdict(([] if (ws / ".bbtg/build/classes/com/example/eclipse/Messages.class").is_file() else ["no Messages.class"]) + (["bin/ created"] if (ws / "bin").exists() else [])))
    df = _recipe_dockerfile(out)
    log(["REQ-598a"], "E2E-V6", "Dockerfile COPY .bbtg/build/classes/ /app/classes/ + COPY .bbtg/build/lib /app/lib",
        verdict([x for x in ("COPY .bbtg/build/classes/ /app/classes/", "COPY .bbtg/build/lib /app/lib") if x not in df]))
    log(["REQ-602a"], "E2E-V6", "entrypoint -cp = /bbtg-overlay:/app/classes: + classpath.txt order", verdict(_classpath_order_errs(ws, rt, "/bbtg-overlay:/app/classes:")))
    project = "bbtg-e2e-v6-%s" % RUN_ID
    compose_file = "docker/docker-compose.yml"
    db = compose_db(ws / compose_file)
    base = ["--project-dir", ".", "--docker-compose", compose_file, "--project-name", project, "--base-package", v.base_package,
            "--db-url", db[0], "--db-user", db[1], "--db-password", db[2], "--wiremock-url", WIREMOCK, "--run-id", RUN_ID]
    try:
        DOCKER_USED["on"] = True
        up = sh(["docker", "compose", "-f", compose_file, "-p", project, "up", "-d", "--wait", "db", "wiremock"], ws, timeout=600)
        pr, _ = tool("run-batch-job", *base, "--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, cwd=ws, env=env, timeout=1800)
        tool("inspect-batch", "--path", ".", "--job", "exportJob", cwd=ws, env=env)
        classes = test_classes(ws, v.test_source_root, "BlackBoxTest")
        r, _ = tool("run-batch-job", *base, "--test-classes", ",".join(classes), cwd=ws, env=env, timeout=2400)
        res = surefire(ws)
        log(["REQ-598a", "REQ-603a"], "E2E-V6", "run-batch-job --probe-forms → F2 (Batch 4 meta dialect) + F9 one_shot tests green + TEST-*.xml",
            verdict((["infra up rc=%s" % up.returncode] if up.returncode else []) + ([] if pr.returncode == 0 else ["probe rc=%s" % pr.returncode])
                    + (["no frozen *BlackBoxTest under bbtg-test/java"] if not classes else green(res, classes))
                    + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, (r.stdout + r.stderr)[-600:])])
                    + ([] if list((ws / "target/surefire-reports").glob("TEST-*.xml")) else ["no target/surefire-reports/TEST-*.xml"])))
        execs = list((ws / "docker/jacoco-output").glob("*.exec")) if (ws / "docker/jacoco-output").is_dir() else []
        rep = ws / ".bbtg/build/reports/server-coverage/index.html"
        log(["REQ-598a"], "E2E-V6", "JaCoCo exec + report .bbtg/build/reports/server-coverage/index.html (classfiles .bbtg/build/classes)",
            verdict(([] if execs else ["no docker/jacoco-output/*.exec"]) + ([] if rep.is_file() else ["missing %s" % rep.relative_to(ws)])))
        ctc = []
        for java in sorted((ws / v.test_source_root).rglob("*.java")) if (ws / v.test_source_root).is_dir() else []:
            q = sh([sys.executable, SKILLS / "check-test-code" / "cli.py", "--java-file", java, "--java-release", "8",
                    "--runtime-json", ws / ".bbtg/artifacts/test-env/runtime.json", "--internal-package", v.base_package], ws, timeout=120)
            if "ERROR" in q.stdout or q.returncode != 0:          # Task 23: 위반은 exit 1 + "❌ 검증 실패"(ERROR 낱말 없음) — rc 2 만 보던 가정 수정
                ctc.append("%s rc=%s" % (java.name, q.returncode))
        log(["REQ-601c"], "E2E-V6", "check-test-code --java-release 8 --runtime-json: ERROR 0 on every test file",
            verdict(ctc if (ws / v.test_source_root).is_dir() else ["no %s" % v.test_source_root]))
    finally:
        sh(["docker", "compose", "-f", compose_file, "-p", project, "down", "-v", "--remove-orphans"], ws, timeout=300)
    vws = eclipse_var_variant(materialize(VARIANTS_DIR / "legacy-eclipse", frozen=False))
    _p, d = tool("inspect-batch", "--path", ".", "--list", "--no-save", cwd=vws, env=env)
    reasons = sorted({r for e in d.get("entry_points") or [] for r in e.get("generation_reasons") or []})
    log(["REQ-598c"], "E2E-V6", "var entry → build_unsupported: eclipse classpath variable MYLIB",
        verdict([] if "build_unsupported: eclipse classpath variable MYLIB" in reasons else ["reasons=%s" % reasons[:6]]))
    libdir = mk_tmp("bbtg-e2e-v-mylib-")
    _write_empty_jar(libdir / "extra.jar")
    _p, d = tool("inspect-batch", "--path", ".", "--list", "--no-save", "--eclipse-var", "MYLIB=%s" % libdir, cwd=vws, env=env)
    rows = d.get("entry_points") or []
    bad = [(e.get("name"), e.get("generation_reasons")) for e in rows if any(str(r).startswith("build_unsupported:") for r in e.get("generation_reasons") or [])]
    log(["REQ-598c"], "E2E-V6", "--eclipse-var MYLIB=<dir> (extra.jar) → supported (no build_unsupported)", verdict([] if rows and not bad else ["rows=%d bad=%s" % (len(rows), bad[:3])]))


def _reason_emitted(ws, reason, env, *extra) -> list:
    """사유가 inspect-batch --list 엔트리 generation_reasons 또는 prepare-test-env runtime.unsupported 에 나오는가."""
    _p, d = tool("inspect-batch", "--path", ".", "--list", "--no-save", *extra, cwd=ws, env=env)
    _q, o = tool("prepare-test-env", "--path", ".", *extra, cwd=ws, env=env)
    got = {str(r) for e in d.get("entry_points") or [] for r in e.get("generation_reasons") or []} | {str(r) for r in (dig(o, "runtime", "unsupported") or [])}
    return [] if any(g.startswith(reason) for g in got) else ["%r not in reasons %s" % (reason, sorted(got)[:6])]


def case_v7():
    """E2E-V7: 음성 판정 묶음 6건 (정적, Docker 불필요)."""
    base_env = {**j17_env()}
    # 1) 도구 JDK 11 < required 17
    ant = VP.load_variant(VARIANTS_DIR / "legacy-ant")
    ws = materialize(VARIANTS_DIR / "legacy-ant", frozen=False)
    env11 = {**jdk_env(ant), "BBTG_TOOL_JAVA_HOME": VP.jdk_home("J11")}
    log(["REQ-600b"], "E2E-V7", "BBTG_TOOL_JAVA_HOME=J11 + legacy-ant → build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)",
        verdict(_reason_emitted(ws, "build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)", env11)))
    # 2) 빌드 파일 없음
    nb = mk_tmp("bbtg-e2e-v7-nobuild-") / "app"
    (nb / "src/main/java").mkdir(parents=True)
    (nb / "src/main/java/A.java").write_text("public class A { public static void main(String[] a) { } }\n", encoding="utf-8")
    log(["REQ-599a"], "E2E-V7", "empty project + src/main/java/A.java → build_unsupported: no build file",
        verdict(_reason_emitted(nb, "build_unsupported: no build file", base_env)))
    # 3) Boot + Ant → generation unsupported
    bw = materialize(VARIANTS_DIR / "springboot2-batch", frozen=False)
    (bw / "pom.xml").unlink()
    shutil.copy(VARIANTS_DIR / "legacy-ant" / "build.xml", bw / "build.xml")
    (bw / "build.properties").write_text("src.dir=src/main/java\nbuild.dir=build\nlib.dir=lib\n", encoding="utf-8")
    _p, d = tool("inspect-batch", "--path", ".", "--list", "--no-save", cwd=bw, env=base_env)
    rows = d.get("entry_points") or []
    bad = [e.get("name") for e in rows if e.get("generation") != "unsupported"
           or "build_unsupported: boot app requires maven or gradle (ant)" not in (e.get("generation_reasons") or [])]
    log(["REQ-599a"], "E2E-V7", "springboot2-batch + build.xml − pom.xml → every entry generation unsupported + build_unsupported: boot app requires maven or gradle (ant)",
        verdict([] if rows and not bad else ["rows=%d not-blocked=%s" % (len(rows), bad[:5])]))
    # 4) Java 수준 불명 Ant → java_level_unknown: . / --java-release 8 → supported + user_flag
    jw = materialize(VARIANTS_DIR / "legacy-ant", frozen=False)
    bx = jw / "build.xml"
    bx.write_text(bx.read_text(encoding="utf-8").replace(' release="8"', ""), encoding="utf-8")
    env_ant = {**jdk_env(ant)}
    log(["REQ-600b"], "E2E-V7", "legacy-ant without <javac release> → java_level_unknown: .", verdict(_reason_emitted(jw, "java_level_unknown: .", env_ant)))
    _p, d = tool("inspect-batch", "--path", ".", "--list", "--no-save", "--java-release", "8", cwd=jw, env=env_ant)
    q, _o = tool("prepare-test-env", "--path", ".", "--java-release", "8", cwd=jw, env=env_ant)
    rt = runtime_json(jw)
    rows = d.get("entry_points") or []
    lvl = [e.get("name") for e in rows if any(str(r).startswith(("java_level_unknown:", "build_unsupported:")) for r in e.get("generation_reasons") or [])]
    log(["REQ-600b"], "E2E-V7", "--java-release 8 → supported, runtime java_release 8 + java_release_source user_flag",
        verdict([] if rows and not lvl and q.returncode == 0 and (rt.get("java_release"), rt.get("java_release_source")) == (8, "user_flag")
                else ["rows=%d blocked=%s rc=%s release=%s source=%s" % (len(rows), lvl[:3], q.returncode, rt.get("java_release"), rt.get("java_release_source"))]))
    # 5) <jar> 대상 둘 → ant target ambiguous
    aw = materialize(VARIANTS_DIR / "legacy-ant", frozen=False)
    bx = aw / "build.xml"
    bx.write_text(bx.read_text(encoding="utf-8").replace(' default="jar"', "").replace(
        "</project>", '    <target name="jar2" depends="compile">\n        <jar destfile="${build.dir}/legacy-ant-2.jar" basedir="${build.dir}/classes"/>\n    </target>\n</project>'),
        encoding="utf-8")
    log(["REQ-597c"], "E2E-V7", "build.xml with two <jar> targets → build_unsupported: ant target ambiguous (candidates: jar, jar2; use --ant-target)",
        verdict(_reason_emitted(aw, "build_unsupported: ant target ambiguous (candidates: jar, jar2; use --ant-target)", env_ant)))
    # 6) pom + build.gradle → gradle + build_ambiguous 경고
    gw = mk_tmp("bbtg-e2e-v7-ambig-") / "spring-batch-plain"
    shutil.copytree(REPO / "tests" / "spring-batch-plain", gw, ignore=shutil.ignore_patterns("target", ".bbtg"))
    shutil.copy(VARIANTS_DIR / "gradle-batch-plain" / "build.gradle", gw / "build.gradle")
    q, o = tool("prepare-test-env", "--path", ".", cwd=gw, env=base_env)
    rts = o.get("runtime") or {}
    log(["REQ-599a"], "E2E-V7", "spring-batch-plain + build.gradle → runtime build gradle + warning build_ambiguous",
        verdict([] if rts.get("build") == "gradle" and "build_ambiguous" in json.dumps(rts) else ["rc=%s build=%s warnings=%s" % (q.returncode, rts.get("build"), rts.get("warnings"))]))


def readme_cells(text: str, section: str, supported_word: str) -> tuple:
    """README 의 `## <section>` 아래 첫 표 → ({(build, runtime, java): status 셀}, 오류). 열: 빌드 | 런타임 | Java | 상태 | …"""
    m = re.search(r"^##+\s*%s\s*$" % re.escape(section), text, re.M)
    if not m:
        return {}, ["section '## %s' missing" % section]
    cells, errs = {}, []
    rows = [ln for ln in text[m.end():].split("\n## ")[0].splitlines() if ln.strip().startswith("|")]
    rev_build = {v.lower(): k for k, v in BUILD_LABEL.items()}
    rev_rt = {v.lower(): k for k, v in RUNTIME_LABEL.items()}
    for ln in rows[2:]:
        cols = [c.strip() for c in ln.strip().strip("|").split("|")]
        if len(cols) < 4:
            continue
        b, r, j = rev_build.get(cols[0].lower()), rev_rt.get(cols[1].lower()), cols[2]
        if b is None or r is None or not j.isdigit():
            errs.append("unparsable row %r" % ln.strip()[:80])
            continue
        cells[(b, r, int(j))] = cols[3]
    return cells, errs


def verified_cells() -> set:
    """R-26: 기존 하네스 조합 + tests/variants/*/variant.json (multimodule 은 모듈별 adapter)."""
    cells = set(BASELINE_CELLS)
    for v in VP.all_variants():
        adapters = [v.adapter] if v.adapter else sorted(set((v.expect.get("module_adapters") or {}).values()))
        cells |= {(v.build, a, v.java_release) for a in adapters}
    return cells


def case_docs():
    """E2E-V-DOCS: README KO/EN 지원 빌드·버전 표 셀 동일 + `지원` 셀 집합 = VERIFIED_CELLS (REQ-606a, R-26)."""
    parsed = {}
    for name in ("README.md", "README.en.md"):
        text = (REPO / name).read_text(encoding="utf-8")
        parsed[name] = readme_cells(text, DOCS_SECTION[name], DOCS_SUPPORTED[name])
    ko, en = parsed["README.md"], parsed["README.en.md"]
    log(["REQ-606a"], "E2E-V-DOCS", "README KO/EN supported build/version tables parse", verdict(ko[1] + en[1]))
    same = sorted(set(ko[0]) ^ set(en[0]))
    status_diff = [k for k in set(ko[0]) & set(en[0]) if (ko[0][k] == DOCS_SUPPORTED["README.md"]) != (en[0][k] == DOCS_SUPPORTED["README.en.md"])]
    log(["REQ-606a"], "E2E-V-DOCS", "README KO/EN cells identical (same rows, same supported cells)", verdict([] if ko[0] and not same and not status_diff else ["rows-diff=%s status-diff=%s" % (same[:5], status_diff[:5])]))
    sup = {k for k, s in ko[0].items() if s == DOCS_SUPPORTED["README.md"]}
    want = verified_cells()
    log(["REQ-606a"], "E2E-V-DOCS", "README '지원' cells == VERIFIED_CELLS (R-26)",
        verdict([] if sup == want else ["only-readme=%s only-verified=%s" % (sorted(sup - want), sorted(want - sup))]))


CASES = {"E2E-V1": case_v1, "E2E-V2": case_v2, "E2E-V3": case_v3, "E2E-V4": case_v4, "E2E-V5": case_v5, "E2E-V6": case_v6,
         "E2E-V7": case_v7, "E2E-V8": case_v8, "E2E-V-DOCS": case_docs}
STATIC_CASES = {"E2E-V7", "E2E-V-DOCS"}                     # Docker 불필요
# 요구사항 매트릭스 4d 행(2026-10-20 요구사항명세 §매트릭스)과 대조하는 케이스별 REQ 태그 (--self-check)
CASE_REQS = {
    "E2E-V1": ["REQ-586a", "REQ-588a", "REQ-603a", "REQ-603b"],
    "E2E-V2": ["REQ-585a"],
    "E2E-V3": ["REQ-587a", "REQ-600a"],
    "E2E-V4": ["REQ-589a", "REQ-589b", "REQ-589c", "REQ-604a", "REQ-604b"],
    "E2E-V5": ["REQ-597a", "REQ-588a", "REQ-588b", "REQ-600c", "REQ-602a"],
    "E2E-V6": ["REQ-598a", "REQ-598c", "REQ-588a", "REQ-589c", "REQ-603a", "REQ-602a", "REQ-601c"],
    "E2E-V7": ["REQ-597c", "REQ-599a", "REQ-600b"],
    "E2E-V8": ["REQ-586b", "REQ-588a"],
    "E2E-V-DOCS": ["REQ-606a"],
    "E2E-V-ALL": ["REQ-605a"],
}
REQ_MATRIX = REPO / "docs/superpowers/requirements/2026-10-20-batch-forms-expansion-requirements.md"


def matrix_cases() -> dict:
    """요구사항 매트릭스 4d 행 → {REQ 번호(예: "REQ-586"): {E2E-V 케이스}}."""
    out = {}
    for ln in REQ_MATRIX.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\| (REQ-(?:58[5-9]|59[7-9]|60[0-6])) \|", ln)
        if m:
            out[m.group(1)] = set(re.findall(r"E2E-V(?:-ALL|-DOCS|\d)", ln))
    return out


def self_check() -> int:
    """Docker 불필요. 케이스 표·REQ 태그·Ant sha512·EXPECTED_RED 실재성·variant.json 스키마·materialize·run_child_harness."""
    checks = []
    checks.append(("CASES keys == {E2E-V1..V8, E2E-V-DOCS}", sorted(CASES), sorted(["E2E-V%d" % i for i in range(1, 9)] + ["E2E-V-DOCS"])))
    mc = matrix_cases()
    miss = sorted("%s→%s" % (req, c) for req, cs in mc.items() for c in cs if not any(t.startswith(req) for t in CASE_REQS.get(c, [])))
    checks.append(("CASE_REQS covers every (REQ, E2E-V case) pair of the 4d matrix rows (%d REQs)" % len(mc), miss, []))
    bad_tags = sorted(t for ts in CASE_REQS.values() for t in ts if not re.match(r"^REQ-(58[5-9]|59[4-9]|60[0-6])[a-z]$", t))
    checks.append(("CASE_REQS tags are 4d REQ-5xx/6xx[a-z]", bad_tags, []))
    checks.append(("ANT_SHA512 is 128 hex", bool(re.fullmatch(r"[0-9a-f]{128}", ANT_SHA512)), True))
    checks.append(("ANT_URL names ANT_VERSION", ANT_VERSION in ANT_URL and ANT_URL.startswith("https://archive.apache.org/"), True))
    # EXPECTED_RED 실재성 (R-19): run_tests 케이스 id, variants 케이스 id, 기존 하네스 라벨
    import importlib.util
    spec = importlib.util.spec_from_file_location("bbtg_run_tests_selfcheck", REPO / "tests" / "run_tests.py")
    rt_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(rt_mod)
    rt_ids = {c["id"] for fx in rt_mod.FIXTURES.values() for key in ("pre_cases", "extra_cases") for c in fx.get(key, [])}
    harness_labels, load_errs = set(), []
    for hname in ("batch", "scheduled", "listener", "dbjob", "forms"):   # 각 하네스의 모듈 수준 RED_LABELS (렌더된 라벨, log() 가 같은 상수를 쓴다)
        try:
            hspec = importlib.util.spec_from_file_location("bbtg_%s_e2e_selfcheck" % hname, REPO / "tests/e2e" / hname / "run_e2e.py")
            hmod = importlib.util.module_from_spec(hspec)
            hspec.loader.exec_module(hmod)
            harness_labels |= set(getattr(hmod, "RED_LABELS", set()))
        except Exception as exc:  # noqa: BLE001
            load_errs.append("%s: %s" % (hname, exc))
    checks.append(("five harness modules load and expose RED_LABELS", load_errs, []))
    unknown = []
    for key in RED.EXPECTED_RED:
        if key in rt_ids or key in CASES or key == "E2E-V-ALL":
            continue
        case, sep, msg = key.partition(": ")
        if case == "SELF" and msg in SELF_LABELS:
            continue
        if sep and key in harness_labels:                       # 정확히 렌더된 라벨만 (부분 문자열 대조 아님)
            continue
        unknown.append(key)
    checks.append(("EXPECTED_RED keys all exist (run_tests ids, variants cases, harness labels; %d keys)" % len(RED.EXPECTED_RED), unknown, []))
    checks.append(("EXPECTED_RED owners are Task 3..24", sorted(k for k, o in RED.EXPECTED_RED.items() if not (isinstance(o, int) and 3 <= o <= 24)), []))
    # variant.json 스키마 (R-5, P-16) + expected_java_release 대조
    keys_bad = []
    for d in sorted(VARIANTS_DIR.iterdir()):
        if (d / "variant.json").is_file():
            extra = set(json.loads((d / "variant.json").read_text(encoding="utf-8"))) - VP.R5_KEYS
            if extra:
                keys_bad.append("%s: %s" % (d.name, sorted(extra)))
    checks.append(("variant.json top-level keys ⊆ R-5 keys (10 fixtures)", (keys_bad, len(VP.all_variants())), ([], 10)))
    checks.append(("expected_java_release variants rows == variant.json", EJR.variant_json_mismatches(), []))
    # materialize: base 복사 + drop + fixture 덮기 (variant.json 은 스크래치에 두지 않는다)
    gws = materialize(VARIANTS_DIR / "gradle-batch-plain", frozen=False)
    mws = materialize(VARIANTS_DIR / "multimodule-gradle", frozen=False)
    got = ((gws / "build.gradle").is_file(), (gws / "pom.xml").exists(), (gws / "src/main/java/com/example/plain").is_dir(), (gws / "variant.json").exists(),
           (mws / "settings.gradle").is_file(), (mws / "batch-app/pom.xml").exists(), (mws / "batch-app/src/java").is_dir(), (mws / "variant.json").exists())
    checks.append(("materialize: gradle-batch-plain (base src + build.gradle, pom dropped) / multimodule-gradle (poms dropped, src/java kept, no variant.json)",
                   got, (True, False, True, False, True, False, True, False)))
    # run_child_harness: --keep 강제 + workspace 줄 파싱 (P-22)
    fake = mk_tmp("bbtg-e2e-v-fake-") / "child.py"
    fake.write_text("import sys\nprint('argv=' + ' '.join(sys.argv[1:]))\nprint('workspace: /tmp/bbtg-e2e-zz')\nprint('workspace: /tmp/x RUN_ID: y')\n"
                    "print('REQ-001: E2E-B1 a b ... PASS')\nprint('REQ-002: E2E-B2 c ... XFAIL (owner Task 23) x')\nprint('noise')\n", encoding="utf-8")
    saved = DOCKER_USED["on"]
    rc, lines, ws = run_child_harness([sys.executable, fake, "--all"], {})
    DOCKER_USED["on"] = saved
    CHILD_WS[:] = [d for d in CHILD_WS if d != ws]            # 가짜 자식 경로는 정리 대상에서 뺀다
    checks.append(("run_child_harness: rc, result lines, workspace from '^workspace: (\\S+)$' (resolved, registered)",
                   (rc, len(lines), str(ws)), (0, 2, str(Path("/tmp/bbtg-e2e-zz").resolve()))))
    argv_line = sh([sys.executable, fake, "--all"], REPO).stdout.splitlines()[0]
    checks.append(("run_child_harness appends --keep when missing", "--keep" not in argv_line, True))
    rules = {k: ('Path(tempfile.gettempdir()) / ("%s" + RUN_ID)' % pfx) in (REPO / "tests/e2e" / k / "run_e2e.py").read_text(encoding="utf-8")
             for k, pfx in CHILD_WS_PREFIX.items()}
    checks.append(("CHILD_WS_PREFIX == child prepare_workspace rule (batch bbtg-e2e-, scheduled bbtg-e2e-s-)", rules, {"batch": True, "scheduled": True}))
    saved_ws = list(CHILD_WS)
    a1, a2 = child_ws("batch"), register_child_ws((Path(tempfile.gettempdir()) / ("bbtg-e2e-" + RUN_ID)).resolve())
    dedup = (a1 == a2, CHILD_WS.count(a1))
    CHILD_WS[:] = saved_ws
    checks.append(("child_ws pre-registration dedupes with the parsed workspace path", dedup, (True, 1)))
    # 삭제 가드: symlink·임시 디렉터리 밖·bbtg-e2e 접두가 아닌 경로는 지우지 않는다
    victim = Path(tempfile.mkdtemp(prefix="bbtg-guard-victim-"))
    (victim / "keep.txt").write_text("x", encoding="utf-8")
    link = Path(tempfile.gettempdir()) / ("bbtg-e2e-guard-" + RUN_ID)
    try:
        if link.is_symlink() or link.exists():
            link.unlink()
        link.symlink_to(victim, target_is_directory=True)
        saved_keep = KEEP["on"]
        KEEP["on"] = False
        drop_child_ws(link)
        KEEP["on"] = saved_keep
        guard = ((victim / "keep.txt").is_file(), _safe_to_remove(_norm_ws(link)), _safe_to_remove(Path("/etc")),
                 _safe_to_remove(_norm_ws(Path(tempfile.gettempdir()) / ("bbtg-e2e-" + RUN_ID))))
    finally:
        if link.is_symlink():
            link.unlink()
        shutil.rmtree(victim, ignore_errors=True)
    checks.append(("drop_child_ws never follows a symlinked workspace; removes only <tmp>/bbtg-e2e* dirs", guard, (True, False, False, True)))
    # readme_cells 파서·verified_cells
    sample = "## 지원 빌드·버전\n| 빌드 | 런타임 | Java | 상태 |\n|---|---|---|---|\n| Maven | Boot 2 | 8 | 지원 |\n| Gradle | Boot 2 | 8 | 지원(미검증) |\n"
    checks.append(("readme_cells parser", readme_cells(sample, "지원 빌드·버전", "지원"), ({("maven", "boot2", 8): "지원", ("gradle", "boot2", 8): "지원(미검증)"}, [])))
    vc = verified_cells()
    checks.append(("verified_cells ⊇ baseline + (maven,boot2,8),(ant,plain_java17,8),(eclipse,spring5,8),(gradle,plain_java17,21)",
                   {("maven", "boot2", 8), ("ant", "plain_java17", 8), ("eclipse", "spring5", 8), ("gradle", "plain_java17", 21)} | BASELINE_CELLS <= vc, True))
    # R-19 끝 상태(Task 24 완료): 기대 red 매니페스트가 비어 있다 — 새 항목은 새 기능 작업이 red 를 먼저 등록할 때만 생긴다
    checks.append(("R-19: tests/expected_red.py EXPECTED_RED == {} (4d complete)", dict(RED.EXPECTED_RED), {}))
    checks.append(("final-fix I-6: fixture_changes sees gitignored writes (.bbtg/, build/, target/) under tests/variants", _selfcheck_ignored_writes(), (True, [])))
    checks.append(("final-fix m-4: a label + case both in EXPECTED_RED that passes stays 'FAIL unexpected pass' (not turned into XFAIL)",
                   _selfcheck_unexpected_pass(), (True, False)))
    cleanup_tmp()
    bad = 0
    for name, actual, expected in checks:
        ok = actual == expected
        bad += not ok
        print("self-check: %s ... %s" % (name, "PASS" if ok else "FAIL actual=%r expected=%r" % (actual, expected)))
    # P-23 REQ-605a: Task 23 완료 시점의 상태 검사 — 그 전에는 EXPECTED_RED 에 등록된 기대 red(XFAIL, 실패로 세지 않음)
    rest = sorted(k for k, o in RED.EXPECTED_RED.items() if o != 24)
    label = SELF_605A
    status = RED.xfail_status("SELF: " + label, "PASS" if not rest else "FAIL %d non-Task-24 keys left (e.g. %s)" % (len(rest), rest[:3]))
    print("self-check: %s ... %s" % (label, status))
    xf = status.startswith("XFAIL")
    bad += not RED.ok_status(status)
    total = len(checks) + 1 - xf                              # XFAIL 은 통과·실패 어디에도 세지 않는다 (R-19)
    print("self-check: %d/%d passed, %d xfail" % (total - bad, total, xf))
    return 0 if not bad else 1


def _selfcheck_ignored_writes() -> tuple:
    """임시 git 저장소(.gitignore: .bbtg/ build/ target/)에 tests/variants/x/.bbtg/a 를 쓴다 → fixture_changes(repo) 가 보고해야 한다. 깨끗한 저장소는 []."""
    tmp = mk_tmp("bbtg-e2e-v-ign-")
    sh(["git", "init", "-q"], tmp, timeout=60)
    (tmp / ".gitignore").write_text(".bbtg/\nbuild/\ntarget/\n", encoding="utf-8")
    (tmp / "tests/variants/x").mkdir(parents=True)
    (tmp / "tests/variants/x/variant.json").write_text("{}", encoding="utf-8")
    sh(["git", "add", "-A"], tmp, timeout=60)
    sh(["git", "-c", "user.email=s@c", "-c", "user.name=sc", "commit", "-qm", "base"], tmp, timeout=60)
    clean = fixture_changes(tmp)
    (tmp / "tests/variants/x/.bbtg").mkdir()
    (tmp / "tests/variants/x/.bbtg/a").write_text("x", encoding="utf-8")
    return bool(fixture_changes(tmp)), clean


def _selfcheck_unexpected_pass() -> tuple:
    """EXPECTED_RED 에 케이스 id 와 그 라벨이 함께 있을 때 PASS 줄 → log() 결과가 unexpected pass 실패로 남는가 (XFAIL 로 바뀌면 안 된다)."""
    case, msg = "E2E-SELFCHECK-M4", "m4 probe"
    saved = dict(RED.EXPECTED_RED)
    n = len(RESULTS)
    try:
        RED.EXPECTED_RED.update({case: 24, "%s: %s" % (case, msg): 24})
        with contextlib.redirect_stdout(io.StringIO()):
            log(["REQ-605a"], case, msg, "PASS")
        status = RESULTS[-1]["status"] if len(RESULTS) > n else ""
    finally:
        RED.EXPECTED_RED.clear()
        RED.EXPECTED_RED.update(saved)
        del RESULTS[n:]
        CASE_STATE.pop(case, None)
    return "unexpected pass" in status and status.startswith("FAIL"), status.startswith("XFAIL")


SELF_605A = "REQ-605a: EXPECTED_RED keys ⊆ {Task 24 owned}"
SELF_LABELS = {SELF_605A}


def main():
    ap = argparse.ArgumentParser(description="4d variants E2E (E2E-V1~V8, V-DOCS, V-ALL)")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--keep", action="store_true", help="스크래치·자식 작업공간 보존")
    ap.add_argument("--self-check", action="store_true", help="Docker 없이 도는 표·파서 검사")
    a = ap.parse_args()
    KEEP["on"] = a.keep
    if a.self_check:
        sys.exit(self_check())
    ids = list(CASES) if a.all else list(a.case)
    if not ids:
        ap.error("--all, --case, --self-check 중 하나가 필요합니다")
    unknown = [c for c in ids if c not in CASES]
    if unknown:
        print("알 수 없는 케이스: %s" % unknown, file=sys.stderr)
        sys.exit(2)
    signal.signal(signal.SIGTERM, lambda s, f: sys.exit(143))   # SIGTERM → SystemExit → finally 정리
    print("RUN_ID: %s" % RUN_ID, flush=True)
    start, times = time.time(), {}
    try:
        for cid in ids:
            t0 = time.time()
            DOCKER_USED["on"] = False
            try:
                CASES[cid]()
            except Exception as exc:  # noqa: BLE001
                log(CASE_REQS[cid], cid, "exception", "FAIL %s: %s" % (type(exc).__name__, exc))
            finally:
                removed = list(TMP_DIRS)                       # cleanup_tmp 가 TMP_DIRS 를 비우므로 먼저 떠 둔다
                cleanup_tmp()
                common_checks(cid, removed)
                finish_case(cid)
            times[cid] = time.time() - t0
            log(["REQ-605a"], "timing", "%s elapsed %.0fs (reference %ss, t23all3)" % (cid, times[cid], CASE_BUDGET.get(cid, "?")), "INFO")
    finally:
        cleanup_tmp()
        drop_all_child_ws()                                    # Ctrl-C·SIGTERM 으로 케이스가 끊겨도 자식 작업공간을 남기지 않는다 (--keep 이면 남김)
        if a.all:
            total = time.time() - start
            # Task 23 보정: 다른 task 소유로 EXPECTED_RED 에 남은 케이스(E2E-V-DOCS → Task 24)의 XFAIL 은 V-ALL 의 red 로 세지 않는다 — 그 케이스의 FAIL(unexpected pass 포함)은 센다
            red = sorted({r["case"] for r in RESULTS if r["case"] in CASES and (r["status"].startswith("FAIL")
                                                                                 or (r["status"].startswith("XFAIL") and r["case"] not in RED.EXPECTED_RED))})
            log(CASE_REQS["E2E-V-ALL"], "E2E-V-ALL", "total %.0fs (limit %ds): %s" % (total, BUDGET, ", ".join("%s %.0f" % (k, v) for k, v in times.items())),
                "PASS" if total <= BUDGET and not red else "FAIL total %.0fs, red cases %s" % (total, red))
            finish_case("E2E-V-ALL")
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("variants-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
        xf = [r for r in RESULTS if r["status"].startswith("XFAIL")]
        print("Results: %d PASS, %d XFAIL, %d FAIL, %d SKIP" % (sum(r["status"].startswith("PASS") for r in RESULTS), len(xf),
                                                              sum(r["status"].startswith("FAIL") for r in RESULTS), sum(r["status"].startswith("SKIP") for r in RESULTS)), flush=True)
    sys.exit(1 if any(not RED.ok_status(r["status"]) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
