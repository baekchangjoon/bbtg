#!/usr/bin/env python3
"""inspect-batch CLI (spec §4.1) — Spring Batch Job / Runner + @Scheduled / Quartz + 메시지 리스너 진입점."""
from __future__ import annotations
import argparse, importlib.util, json, sys
from pathlib import Path
_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))
from common_lib.source_parser import JavaParser  # noqa: E402
from common_lib import spring_props  # noqa: E402
from common_lib.dbjob_adapters import registry as dbjob_registry  # noqa: E402


def _load(name):
    spec = importlib.util.spec_from_file_location("ib_" + name, _HERE / (name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_" + name] = mod
    spec.loader.exec_module(mod)
    return mod


safety, detect, render = _load("safety"), _load("detect"), _load("render")
detect_sched = _load("detect_sched")
listener_judge = _load("listener_judge")
detect_listener = _load("detect_listener")
detect_dbjob = _load("detect_dbjob")


def _dbjob_rejected() -> tuple:
    """dbjob_judge.IsolationRejected (판정기 파일이 없으면 빈 튜플 — except 가 아무것도 잡지 않는다)."""
    judge = detect_dbjob._judge_module()
    return (judge.IsolationRejected,) if judge is not None else ()


def _list_json(result: dict) -> str:
    """`--list` stdout: entry_points 의 각 행을 한 줄 JSON 으로 쓴다(행 단위 grep 가능, 전체는 여전히 JSON 하나)."""
    rows = ",\n".join("    " + json.dumps(e, ensure_ascii=False) for e in result["entry_points"])
    rest = {k: v for k, v in result.items() if k != "entry_points"}
    tail = json.dumps(rest, ensure_ascii=False, indent=2)[1:]
    return '{\n  "entry_points": [\n%s\n  ],%s' % (rows, tail) if rows else '{\n  "entry_points": [],%s' % tail


def main(argv=None):
    ap = argparse.ArgumentParser(description="Spring Batch Job / Runner / @Scheduled / Quartz / 메시지 리스너 정적 탐지")
    ap.add_argument("--path", required=True)
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--list", action="store_true")
    g.add_argument("--job")
    g.add_argument("--runner")
    g.add_argument("--scheduled", help="@Scheduled 진입점 FQN#method")
    g.add_argument("--quartz", help="Quartz Job key group.name")
    g.add_argument("--listener", help="@KafkaListener/@RabbitListener 진입점 FQN#method")
    g.add_argument("--dbjob", help="DB 저장 잡 진입점 <lib>:<id> (JobRunr recurring / db-scheduler task)")
    ap.add_argument("--external-calls", help="find-external-calls 산출물 JSON — external_isolation 확정")
    ap.add_argument("--parallel-override", help="partitioned[:key] | shared_scan | unknown")
    ap.add_argument("--prefer-property", action="store_true", help="externalized 진입점의 주입 경로 테스트를 생성하지 않는다")
    ap.add_argument("--isolation", choices=["db-per-test", "lock"], help="병렬 격리 모드 강제 (기본: 판정값)")
    ap.add_argument("--listener-isolation", choices=["shared_correlated", "isolated_instance", "serialized"],
                    help="리스너 격리 모드 강제 (--listener 와 함께만)")
    ap.add_argument("--dbjob-isolation", choices=["shared_correlated", "isolated_instance", "serialized"],
                    help="DB 저장 잡 격리 모드 강제 (--dbjob 과 함께만)")
    ap.add_argument("--adapter", action="append", default=[], help="버전 어댑터 강제 <lib>=<id> (반복 가능, --dbjob 의 범위 밖 버전 허용 경로)")
    ap.add_argument("--spring-profile", action="append", default=[], help="설정 해석 프로필 (반복 가능, 뒤가 우선)")
    ap.add_argument("--prop", action="append", default=[], help="설정 값 지정 key=value (반복 가능, 최우선)")
    ap.add_argument("--output", default=".bbtg/artifacts/batch-map")
    ap.add_argument("--no-save", action="store_true")
    a = ap.parse_args(argv)
    if a.listener_isolation and not a.listener:
        ap.error("--listener-isolation 은 --listener 와 함께만 쓸 수 있습니다")
    if a.dbjob_isolation and not a.dbjob:
        ap.error("--dbjob-isolation 은 --dbjob 과 함께만 쓸 수 있습니다")
    if a.adapter and not a.dbjob:
        ap.error("--adapter 는 --dbjob 과 함께만 쓸 수 있습니다")
    forced_adapters = {}
    for item in a.adapter:
        lib, sep, adapter_id = item.partition("=")
        adapter_cls = dbjob_registry.by_id(adapter_id.strip()) if sep else None
        if adapter_cls is None or adapter_cls.lib != lib.strip():
            ap.error("--adapter 는 등록된 <lib>=<id> 여야 합니다 (받은 값: %r)" % item)
        forced_adapters[lib.strip()] = adapter_id.strip()
    try:
        cli_props = spring_props.parse_cli_props(a.prop)
    except ValueError as exc:
        ap.error(str(exc))
    root = Path(a.path).resolve()
    props = spring_props.resolve(root, a.spring_profile, cli_props)
    src_root = root / "src" / "main" / "java"
    parser = JavaParser()
    build = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (root / "pom.xml", root / "build.gradle", root / "build.gradle.kts") if p.exists())
    out_dir = root / a.output
    if a.list:
        eps = detect.scan_entry_points(src_root, parser) + detect_sched.scan_scheduled(src_root, parser, root)
        eps += detect_listener.scan_listeners(src_root, parser, root, detect_sched, props)
        eps += detect_dbjob.scan_dbjobs(src_root, parser, root, detect_sched, props, build, a.spring_profile)
        kinds = {k: sum(1 for e in eps if e["kind"] == k) for k in ("batch_job", "runner", "scheduled_method", "quartz_job")}
        listeners = sum(1 for e in eps if e["kind"] == "message_listener")
        if listeners:                                   # 1·2차 앱의 kinds 집계는 그대로 둔다 (REQ-215a)
            kinds["message_listener"] = listeners
        dbjobs = sum(1 for e in eps if e["kind"] == "db_job")
        if dbjobs:                                      # 1·2·3a차 앱에는 db_job 키가 없다 (REQ-314b)
            kinds["db_job"] = dbjobs
        result = {"entry_points": eps, "kinds": kinds,
                  "warnings": list(detect.LAST_WARNINGS) + list(detect_sched.LAST_WARNINGS) + list(detect_listener.LAST_WARNINGS) + list(detect_dbjob.LAST_WARNINGS)}
        print(_list_json(result))
        if not eps:
            print("배치 진입점 없음: %s 아래에 JobBuilder(5.x) Bean, CommandLineRunner/ApplicationRunner 구현, @Scheduled 메서드, Quartz JobDetail 빈, 메시지 리스너, JobRunr @Recurring / db-scheduler Tasks 가 없습니다" % src_root, file=sys.stderr)
            sys.exit(2)
        if not a.no_save:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    try:
        if a.dbjob:
            job = detect_dbjob.analyze_dbjob(a.dbjob, src_root, parser, build, root, detect_sched, props, a.spring_profile,
                                             isolation=a.dbjob_isolation, forced_adapters=forced_adapters)
        elif a.listener:
            job = detect_listener.analyze_listener(a.listener, src_root, parser, build, root, detect_sched, props, isolation=a.listener_isolation)
        elif a.scheduled or a.quartz:
            fn = detect_sched.analyze_scheduled if a.scheduled else detect_sched.analyze_quartz
            job = fn(a.scheduled or a.quartz, src_root, parser, build, root, prefer_property=a.prefer_property, isolation=a.isolation)
        else:
            job = detect.analyze_job(a.job, src_root, parser, build) if a.job else detect.analyze_runner(a.runner, src_root, parser)
    except (listener_judge.IsolationRejected,) + _dbjob_rejected() as exc:   # REQ-210f·REQ-319a·b: 받아들일 수 없는 격리 강제값
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(2)
    except detect.JobNotFound as exc:            # IndexError 등 LookupError 하위 버그는 삼키지 않고 traceback 으로 드러낸다
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(1)
    prev = out_dir / (job["file_stem"] + ".json")
    if prev.exists() and not a.dbjob:                                   # Fast path: 이전 override / external_isolation 보존
        old = json.loads(prev.read_text(encoding="utf-8"))
        ov = (old.get("parallel_safety") or {}).get("override")
        if ov and not a.parallel_override:
            job["parallel_safety"] = safety.apply_override(job["parallel_safety"], ov["verdict"] + (":" + ov["key"] if ov.get("key") else ""))
        if (old.get("external_isolation") or {}).get("mode") not in (None, "pending") and not a.external_calls:
            job["external_isolation"] = old["external_isolation"]
    if a.dbjob and (a.parallel_override or a.external_calls):          # 병렬 판정·외부 연동 병합은 Task 7(dbjob_judge) 범위 — 1부는 무시하고 알린다
        job["warnings"].append("--parallel-override / --external-calls 는 --dbjob 에 아직 적용되지 않음 (무시)")
    elif a.parallel_override:
        job["parallel_safety"] = safety.apply_override(job["parallel_safety"], a.parallel_override)
    if a.external_calls and not a.dbjob:
        fec = json.loads(Path(a.external_calls).read_text(encoding="utf-8"))
        job["external_isolation"] = safety.merge_external_isolation(job, fec, a.external_calls)
    print(json.dumps(job, ensure_ascii=False, indent=2))
    if not a.no_save:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / (job["file_stem"] + ".json")).write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / (job["file_stem"] + ".md")).write_text(render.to_markdown(job), encoding="utf-8")


if __name__ == "__main__":
    main()
