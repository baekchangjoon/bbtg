#!/usr/bin/env python3
"""inspect-batch CLI (spec §4.1) — Spring Batch Job / Runner + @Scheduled / Quartz 진입점."""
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
detect_sched = _load("detect_sched")


def main():
    ap = argparse.ArgumentParser(description="Spring Batch Job / Runner / @Scheduled / Quartz 정적 탐지")
    ap.add_argument("--path", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true")
    g.add_argument("--job")
    g.add_argument("--runner")
    g.add_argument("--scheduled", help="@Scheduled 진입점 FQN#method")
    g.add_argument("--quartz", help="Quartz Job key group.name")
    ap.add_argument("--external-calls", help="find-external-calls 산출물 JSON — external_isolation 확정")
    ap.add_argument("--parallel-override", help="partitioned[:key] | shared_scan | unknown")
    ap.add_argument("--prefer-property", action="store_true", help="externalized 진입점의 주입 경로 테스트를 생성하지 않는다")
    ap.add_argument("--isolation", choices=["db-per-test", "lock"], help="병렬 격리 모드 강제 (기본: 판정값)")
    ap.add_argument("--output", default=".bbtg/artifacts/batch-map")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args()
    root = Path(a.path).resolve()
    src_root = root / "src" / "main" / "java"
    parser = JavaParser()
    build = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (root / "pom.xml", root / "build.gradle", root / "build.gradle.kts") if p.exists())
    out_dir = root / a.output
    if a.list:
        eps = detect.scan_entry_points(src_root, parser) + detect_sched.scan_scheduled(src_root, parser, root)
        kinds = {k: sum(1 for e in eps if e["kind"] == k) for k in ("batch_job", "runner", "scheduled_method", "quartz_job")}
        result = {"entry_points": eps, "kinds": kinds, "warnings": list(detect.LAST_WARNINGS) + list(detect_sched.LAST_WARNINGS)}
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if not eps:
            print("배치 진입점 없음: %s 아래에 JobBuilder(5.x) Bean, CommandLineRunner/ApplicationRunner 구현, @Scheduled 메서드, Quartz JobDetail 빈이 없습니다" % src_root, file=sys.stderr)
            sys.exit(2)
        if not a.no_save:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    try:
        if a.scheduled or a.quartz:
            fn = detect_sched.analyze_scheduled if a.scheduled else detect_sched.analyze_quartz
            job = fn(a.scheduled or a.quartz, src_root, parser, build, root, prefer_property=a.prefer_property, isolation=a.isolation)
        else:
            job = detect.analyze_job(a.job, src_root, parser, build) if a.job else detect.analyze_runner(a.runner, src_root, parser)
    except detect.JobNotFound as exc:            # IndexError 등 LookupError 하위 버그는 삼키지 않고 traceback 으로 드러낸다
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
