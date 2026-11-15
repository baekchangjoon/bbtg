#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""REQ-594·REQ-526c 골든: 11 fixture(기존 Boot 4 + 4a 2 + 4b 5)의 inspect-batch 산출(--list + 진입점별 분석)과 prepare-test-env 산출을
4a 변경 전후로 비교한다. 입력은 커밋된 fixture 만 쓴다(임시 사본, .bbtg-fixture/*-startup.json 은 test-env 로 복사).

  python3 tests/forms_golden.py --capture [--force] [--fixture NAME]   기준선 채취(결과 커밋)
  python3 tests/forms_golden.py --compare inspect      REQ-594a·b
  python3 tests/forms_golden.py --compare env          REQ-526c (Boot 산출 불변)
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent
os.environ.setdefault("BBTG_FIXED_NOW", "2026-01-01T12:00:00Z")   # 4d Task 23: 결정적 cron guard 판정 (tests/run_tests.py 와 같은 값)
REPO = TESTS.parent
SKILLS = REPO / "skills"
GOLDEN = TESTS / "golden" / "forms-baseline"
FIXTURES_BOOT = ("springboot-batch", "springboot-scheduled", "springboot-listener", "springboot-dbjob")
FIXTURES_4A = ("spring-batch-plain", "springboot-resident")           # 4a 가 만든 fixture — 4b 변경 전 HEAD 에서 기준선을 채취했다
FIXTURES_4B = ("spring-quartz-plain", "java-quartz", "springboot-executor", "java-executor", "forms-mixed")   # 4b 가 만든 fixture — 4c 변경 전 HEAD 에서 기준선을 채취했다
FIXTURES = FIXTURES_BOOT + FIXTURES_4A + FIXTURES_4B
PROBE_INPUT = "forms-probe.input.json"                               # 골든 전용 --probe-forms 결과 입력 (있는 fixture 만, Task 14)
# 4차가 추가하는 필드 — 진입점·--list 행의 최상위에서만 뺀다 (REQ-594a 목록 ∪ spec §6.1)
EXCLUDED_TOP = ("runtime", "runtime_evidence", "form", "lifecycle", "effects", "readiness", "overrides", "observe",
                "cohabitants", "cohabitants_uncontrolled", "classpath", "probe",
                "agent", "task", "site", "external_hosts", "lock_key")          # 마지막 5개: 4b 신규
EXCLUDED_NESTED = (("launch", "runtime_main"), ("injection", "mode"), ("isolation", "components.scheduler"), ("isolation", "components.business"))
# 4a fixture 는 4a 필드(runtime·form·overrides …)를 이미 가진다 — 4b 가 새로 만드는 필드만 뺀다
EXCLUDED_TOP_4B = ("readiness", "agent", "task", "site", "external_hosts", "lock_key")
EXCLUDED_NESTED_4B = (("injection", "mode"), ("isolation", "components.scheduler"), ("isolation", "components.business"))   # components 의 기존 값(primary·quartz·shedlock)은 비교한다
# 4b fixture 는 4b 필드(agent·readiness·injection.mode …)를 이미 가진다 — 4c 가 새로 만드는 필드는 없으므로 제외 없음(전 필드 비교)
EXCLUDED_TOP_4C_BASE = ()
EXCLUDED_NESTED_4C_BASE = ()
# spec §15: 4b 가 4a fixture 산출에서 바꿔도 되는 경로. {(fixture, 변경 이름): [diff 경로 패턴]} — 패턴은 `$.` 뒤 전체 경로와 통째로 맞춘다(앵커).
# `[*]` 는 아무 인덱스, `[3]` 은 그 인덱스만. 여기에 없는 diff 는 모두 실패다.
# strictExport(setLocalOverride(true)): --probe-forms 가 overlay_file 폴백으로 검증(골든 입력 forms-probe.input.json) → inspect 가 via 를 overlay_file 로,
# probe.verified 를 true 로 기록한다(spec §8.3·§15, Task 14). generation·generation_reasons 는 기준선도 supported·[] 라 바뀌지 않는다.
# list.entry_points[3] = --list 의 strictExport 행(이름순 fixedMain·legacyExport·settle·strictExport, XML Job archiveJob 은 끝).
ALLOWED_4B_DIFFS: dict = {
    ("spring-batch-plain", "strictExport"): ["entries.--job strictExport.overrides[*].via", "entries.--job strictExport.probe.verified",
                                             "list.entry_points[3].overrides[*].via", "list.entry_points[3].probe.verified"],
}
# 4d (R-18): prepare-test-env 의 허용 추가 키 — 정본은 skills/prepare-test-env/cli.py 의 RUNTIME_FIELDS_4D·PROJECT_FIELDS_4D(여기 리터럴 금지)
sys.path.insert(0, str(SKILLS))
_pte_spec = importlib.util.spec_from_file_location("pte_cli_golden", SKILLS / "prepare-test-env" / "cli.py")
_pte_cli = importlib.util.module_from_spec(_pte_spec)
_pte_spec.loader.exec_module(_pte_cli)
EXCLUDED_RUNTIME_4D = _pte_cli.RUNTIME_FIELDS_4D
EXCLUDED_PROJECT_4D = _pte_cli.PROJECT_FIELDS_4D
# REQ-594b: 판정 필드는 따로 단언한다 (점 경로)
VERDICT_PATHS = ("trigger.kind", "trigger.mode", "trigger.unsupported_reason", "isolation.mode", "parallel_safety.verdict",
                 "external_isolation.mode", "generation", "generation_reasons")
FLAG_BY_KIND = {"batch_job": "--job", "runner": "--runner", "scheduled_method": "--scheduled", "quartz_job": "--quartz",
                "message_listener": "--listener", "db_job": "--dbjob", "executor_task": "--executor", "resident_loop": "--resident",
                "cron_main": "--cron-main"}


def _copy(name: str, probe_input: bool = False) -> Path:
    """probe_input: GOLDEN/<name>/forms-probe.input.json(골든 전용 프로브 결과)을 test-env/forms-probe.json 으로 둔다 — inspect 스냅숏만.
    spring-batch-plain 의 입력은 strictExport 의 overlay_file 폴백 결과 하나뿐이라 다른 진입점의 산출은 그대로다(spec §8.3·§15)."""
    d = Path(tempfile.mkdtemp(prefix="bbtg-golden-")) / name
    shutil.copytree(TESTS / name, d, ignore=shutil.ignore_patterns("target", ".bbtg"))
    fx = d / ".bbtg-fixture"
    env = d / ".bbtg" / "artifacts" / "test-env"
    if fx.is_dir():
        env.mkdir(parents=True, exist_ok=True)
        for f in sorted(fx.glob("*-startup.json")):
            shutil.copy(f, env / f.name)
    if probe_input and (GOLDEN / name / PROBE_INPUT).is_file():
        env.mkdir(parents=True, exist_ok=True)
        shutil.copy(GOLDEN / name / PROBE_INPUT, env / "forms-probe.json")
    return d


def _norm(obj, root: Path):
    text = json.dumps(obj, ensure_ascii=False, sort_keys=True)
    for needle, token in ((str(root.resolve()), "<ROOT>"), (str(root), "<ROOT>"), (str(Path.home()), "<HOME>")):
        text = text.replace(needle, token)
    return json.loads(text)


def _run(cmd: list) -> str:
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if p.returncode != 0:
        raise RuntimeError("rc=%d %s\n%s" % (p.returncode, " ".join(cmd[1:4]), (p.stderr or p.stdout)[-800:]))
    return p.stdout


def _ib(root: Path, *args) -> dict:
    out = _run([sys.executable, str(SKILLS / "inspect-batch" / "cli.py"), "--path", str(root), "--no-save"] + list(args))
    return json.JSONDecoder().raw_decode(out.lstrip())[0]


def snapshot_inspect(name: str) -> dict:
    root = _copy(name, probe_input=True)
    try:
        lst = _ib(root, "--list")
        jobs = []
        for row in lst["entry_points"]:
            flag = FLAG_BY_KIND.get(row["kind"])
            if flag is None:
                continue                      # 기존 fixture 에 새 kind 가 생기면 --list 비교에서 드러난다
            key = row.get("fqn") if row["kind"] == "runner" else row["name"]
            jobs.append(("%s %s" % (flag, key), flag, key))
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda j: (j[0], _ib(root, j[1], j[2])), jobs))
        return {"list": _norm(lst, root), "entries": _norm(dict(results), root)}
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)


def strip_env(data: dict) -> dict:
    """4d 허용 추가(runtime 7종·project 2종)만 뺀다 — 기존 키는 그대로 비교한다 (R-18)."""
    out = dict(data)
    for key, fields in (("runtime", EXCLUDED_RUNTIME_4D), ("project", EXCLUDED_PROJECT_4D)):
        if isinstance(out.get(key), dict):
            out[key] = {k: v for k, v in out[key].items() if k not in fields}
    return out


def snapshot_env(name: str) -> dict:
    root = _copy(name)
    try:
        out = _run([sys.executable, str(SKILLS / "prepare-test-env" / "cli.py"), "--path", str(root)])
        data = json.JSONDecoder().raw_decode(out.lstrip())[0]
        data.pop("analysis_meta", None)
        return _norm(data, root)
    finally:
        shutil.rmtree(root.parent, ignore_errors=True)


def _exclusions(fixture: str):
    """셋째 분류(F-I1·S-I1): 4B → 제외 없음, 4A → 4b 신규 필드만, 그 밖(Boot) → 전체 4차 필드."""
    if fixture in FIXTURES_4B:
        return EXCLUDED_TOP_4C_BASE, EXCLUDED_NESTED_4C_BASE
    if fixture in FIXTURES_4A:
        return EXCLUDED_TOP_4B, EXCLUDED_NESTED_4B
    return EXCLUDED_TOP, EXCLUDED_NESTED


def strip_entry(d: dict, fixture: str = "") -> dict:
    top, nested = _exclusions(fixture)
    out = {k: v for k, v in d.items() if k not in top and not (k == "module" and v == ".")}     # 4d §5.5: 단일 모듈 module "." 는 정규화
    for parent, child in nested:
        if isinstance(out.get(parent), dict):
            head, _, rest = child.partition(".")
            sub = {k: v for k, v in out[parent].items() if k != head or rest}
            if rest and isinstance(sub.get(head), dict):
                sub[head] = {k: v for k, v in sub[head].items() if k != rest}
            out[parent] = sub
    return out


LIST_FIELDS_4D = ("build", "modules")   # 4d Task 15: --list 최상위 빌드 판정·모듈 목록 (plan Task 15 Interfaces — 기존 키는 그대로 비교)


def strip_inspect(snap: dict, fixture: str = "") -> dict:
    lst = {k: v for k, v in snap["list"].items() if k not in LIST_FIELDS_4D}
    lst["entry_points"] = [strip_entry(r, fixture) for r in lst["entry_points"]]
    return {"list": lst, "entries": {k: strip_entry(v, fixture) for k, v in snap["entries"].items()}}


def _dig(d, path: str):
    cur = d
    for part in path.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return "<absent>"
        cur = cur[part]
    return cur


def verdicts(snap: dict) -> dict:
    return {k: {p: _dig(v, p) for p in VERDICT_PATHS} for k, v in snap["entries"].items()}


def excluded_present(snap: dict, fixture: str = "") -> list:
    """기준선에 이미 있는 제외 키 — 있으면 제외가 기존 데이터의 변화를 가린다(채취 거부)."""
    top, nested = _exclusions(fixture)
    hits = []
    for label, d in [("list[%d]" % i, r) for i, r in enumerate(snap["list"]["entry_points"])] + list(snap["entries"].items()):
        # 3b db_job 의 기존 최상위 form(선언 형식 annotation/builder/subclass)은 4a form 과 이름만 같다 — 히트로 세지 않는다 (spec E-11)
        hits += ["%s.%s" % (label, k) for k in top if k in d and not (k == "form" and d.get("kind") == "db_job")]
        if fixture not in FIXTURES_4A and fixture not in FIXTURES_4B and d.get("kind") == "db_job" and d.get("form") not in ("annotation", "builder", "subclass", None):
            hits.append("%s.form=%r (3b 선언 형식 값이 아님)" % (label, d.get("form")))
        hits += ["%s.%s.%s" % (label, p, c) for p, c in nested if _dig(d, p + "." + c) != "<absent>"]
    return hits


def diff(a, b, path="$", out=None, limit=6) -> list:
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append("%s.%s: %s" % (path, k, "added" if k not in a else "removed"))
            else:
                diff(a[k], b[k], "%s.%s" % (path, k), out, limit)
    elif isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, "%s[%d]" % (path, i), out, limit)
    elif a != b:
        out.append("%s: %r -> %r" % (path, a if not isinstance(a, (dict, list)) else "…", b if not isinstance(b, (dict, list)) else "…"))
    return out


def _pattern_rx(pat: str):
    """허용 패턴 → 앵커 정규식: 전체 경로 일치, `[*]` 만 아무 인덱스 (리뷰: 짧은 패턴이 중첩 경로 끝에 맞지 않게)."""
    return re.compile("".join(r"\[\d+\]" if part == "[*]" else re.escape(part) for part in re.split(r"(\[\*\])", pat)) + r"\Z")


def unexpected(fixture: str, diffs: list) -> list:
    """diff 문자열("<경로>: …") 중 ALLOWED_4B_DIFFS 가 허용하지 않는 것만 돌려준다 — 허용 표에 없으면 전부 실패다."""
    allowed = [_pattern_rx(p) for (fx, _), pats in ALLOWED_4B_DIFFS.items() if fx == fixture for p in pats]
    out = []
    for line in diffs:
        path = line.split(": ", 1)[0]
        path = path[2:] if path.startswith("$.") else path
        if not any(rx.match(path) for rx in allowed):
            out.append(line)
    return out


def capture(force: bool, only=None) -> int:
    for name in (only or FIXTURES):
        target = GOLDEN / name
        if (target / "inspect.json").exists() and not force:
            print("GOLDEN FAIL %s 기준선이 이미 있음 (--force 로만 덮는다)" % name)
            return 1
        first, second = snapshot_inspect(name), snapshot_inspect(name)
        if first != second:
            print("GOLDEN FAIL %s inspect 산출이 비결정적: %s" % (name, diff(first, second)))
            return 1
        hits = excluded_present(first, name)
        if hits:
            print("GOLDEN FAIL %s 기준선에 제외 키 존재: %s" % (name, hits))
            return 1
        env = snapshot_env(name)
        if env != snapshot_env(name):
            print("GOLDEN FAIL %s prepare-test-env 산출이 비결정적" % name)
            return 1
        target.mkdir(parents=True, exist_ok=True)
        (target / "inspect.json").write_text(json.dumps(first, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        (target / "prepare-test-env.json").write_text(json.dumps(env, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        print("captured %s: %d entries" % (name, len(first["entries"])))
    print("GOLDEN OK capture")
    return 0


NONVACUOUS_4B = ("java-executor", "spring-quartz-plain")
NONVACUOUS_FIELDS = (("agent",), ("readiness",), ("injection", "mode"))


def nonvacuous_4b(snap: dict) -> list:
    """REQ-594a: 4B 골든 스냅숏에 agent/readiness/injection.mode 가 각각 하나 이상 있다 — 제외 분류가 4b 필드를 가리면 공허한 골든이 된다."""
    errs = []
    for field in NONVACUOUS_FIELDS:
        if not any(_dig(d, ".".join(field)) != "<absent>" for d in snap["entries"].values()):
            errs.append(".".join(field))
    return errs


def compare(mode: str) -> int:
    errs = []
    for name in FIXTURES:
        base_path = GOLDEN / name / ("inspect.json" if mode == "inspect" else "prepare-test-env.json")
        base = json.loads(base_path.read_text(encoding="utf-8"))
        if mode == "inspect":
            if name in NONVACUOUS_4B:
                missing = nonvacuous_4b(base)
                if missing:
                    errs.append("REQ-594a: 4B golden snapshots contain agent/readiness/injection.mode — %s 기준선에 없음: %s" % (name, missing))
            now = snapshot_inspect(name)
            if name in FIXTURES_4B:
                if _exclusions(name) != ((), ()):
                    errs.append("REQ-594a: 4B fixture %s 에 제외 집합이 적용됨 (4b 필드가 비교에서 빠진다): %r" % (name, _exclusions(name)))
                for label, raw, stripped in (("기준선", base, strip_inspect(base, name)), ("현재", now, strip_inspect(now, name))):
                    lost = sorted(set(nonvacuous_4b(stripped)) - set(nonvacuous_4b(raw)))
                    if lost:
                        errs.append("REQ-594a: 4B %s %s 제외 후 필드 소실 (공허한 비교): %s" % (name, label, lost))
            if verdicts(now) != verdicts(base):
                found = unexpected(name, diff(verdicts(base), verdicts(now), limit=10 ** 6))
                if found:
                    errs.append("REQ-594b %s 판정 필드 변경: %s" % (name, found[:6]))
            if strip_inspect(now, name) != strip_inspect(base, name):
                found = unexpected(name, diff(strip_inspect(base, name), strip_inspect(now, name), limit=10 ** 6))
                if found:
                    errs.append("REQ-594a %s: %s" % (name, found[:6]))
        else:
            now, base = strip_env(snapshot_env(name)), strip_env(base)
            if now != base:
                found = unexpected(name, diff(base, now, limit=10 ** 6))
                if found:
                    errs.append("REQ-526c %s prepare-test-env 산출 변경: %s" % (name, found[:6]))
    if errs:
        print("GOLDEN FAIL %s\n%s" % (mode, "\n".join(errs)))
        return 1
    print("GOLDEN OK %s" % mode)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--capture", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--fixture", action="append", choices=FIXTURES, help="--capture 대상 fixture (기본: 전부)")
    ap.add_argument("--compare", choices=["inspect", "env"])
    a = ap.parse_args(argv)
    if a.capture:
        return capture(a.force, a.fixture)
    if a.compare:
        return compare(a.compare)
    ap.error("--capture 또는 --compare 가 필요합니다")
    return 2


if __name__ == "__main__":
    sys.exit(main())
