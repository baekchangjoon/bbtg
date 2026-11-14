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
from common_lib import forms  # noqa: E402
from common_lib import config_sources  # noqa: E402
from common_lib import readiness  # noqa: E402
from common_lib.runtime_adapters import registry as runtime_registry  # noqa: E402
from common_lib.runtime_adapters.base import PROBE_JSON as _PROBE_REL, RUNTIME_JSON, artifact_sha256, scan_project  # noqa: E402

PROBE_JSON = Path(_PROBE_REL)                                  # 경로 상수 정본은 runtime_adapters.base (#15)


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
detect_plain_batch = _load("detect_plain_batch")
detect_resident = _load("detect_resident")
detect_quartz_plain = _load("detect_quartz_plain")
detect_executor = _load("detect_executor")
detect_cron_main = _load("detect_cron_main")


def _dbjob_rejected() -> tuple:
    """dbjob_judge.IsolationRejected (판정기 파일이 없으면 빈 튜플 — except 가 아무것도 잡지 않는다)."""
    judge = detect_dbjob._judge_module()
    return (judge.IsolationRejected,) if judge is not None else ()


def _runtime_info(root: Path) -> dict:
    """앱 단위 런타임 분류 (spec §4) — 모든 진입점에 같은 값을 복사한다."""
    return runtime_registry.classify(scan_project(root))


def _scan_resident_safe(src_root: Path, parser, root: Path, build: str, batch_jobs) -> dict:
    """detect_resident.scan_resident — 예외가 나면 경고(detect_resident.LAST_WARNINGS)를 남기고 상주 루프 없음으로 본다.
    Boot 앱의 1·2단계 inspect(--list·--job·--runner·--scheduled·--quartz)가 F6a 탐지기 결함으로 traceback 이 되지 않게 한다 (최종 리뷰 후속 F10)."""
    try:
        return detect_resident.scan_resident(src_root, parser, root, build, batch_jobs=batch_jobs)
    except Exception as exc:                                     # noqa: BLE001 — 탐지기 결함은 경고로 드러내고 기존 진입점 판정은 그대로 둔다
        msg = "resident-loop detection failed (%s: %s) — treated as no resident loops; F6a/inline-loop blocking not evaluated" % (type(exc).__name__, exc)
        detect_resident.LAST_WARNINGS.append(msg)
        print("WARNING: %s" % msg, file=sys.stderr)
        return {"rows": [], "blocked": {}, "runner_fqns": set()}


def _nonboot_quartz_rows_safe(root: Path, src_root: Path, parser, runtime, build: str) -> list:
    """detect_quartz_plain.rows — 예외가 나면 경고(detect_quartz_plain.LAST_WARNINGS + stderr)를 남기고 비 Boot Quartz 행 없음으로 본다.
    F3·F5 탐지기 결함이 --list 전체(다른 형태 진입점 포함)를 traceback 으로 끝내지 않게 한다 (_scan_resident_safe 와 같은 원칙, task-8 #10)."""
    try:
        return detect_quartz_plain.rows(root, src_root, parser, runtime, build)
    except Exception as exc:                                     # noqa: BLE001 — 탐지기 결함은 경고로 드러내고 다른 진입점 판정은 그대로 둔다
        msg = "non-Boot quartz detection failed (%s: %s) — no F3/F5 quartz rows listed; inspect them with --quartz after fixing" % (type(exc).__name__, exc)
        detect_quartz_plain.LAST_WARNINGS.append(msg)
        print("WARNING: %s" % msg, file=sys.stderr)
        return []


def _cron_main_rows_safe(root: Path, src_root: Path, parser, runtime, build: str) -> list:
    """detect_cron_main.list_rows — 예외가 나면 경고(detect_cron_main.LAST_WARNINGS + stderr)를 남기고 F9 행 없음으로 본다
    (_nonboot_quartz_rows_safe 와 같은 원칙 — F9 탐지기 결함이 다른 형태 진입점의 --list 를 깨지 않게)."""
    try:
        return detect_cron_main.list_rows(root, src_root, parser, runtime, build)
    except Exception as exc:                                     # noqa: BLE001 — 탐지기 결함은 경고로 드러내고 다른 진입점 판정은 그대로 둔다
        msg = "main cron detection failed (%s: %s) — no F9 cron_main rows listed; inspect them with --cron-main after fixing" % (type(exc).__name__, exc)
        detect_cron_main.LAST_WARNINGS.append(msg)
        print("WARNING: %s" % msg, file=sys.stderr)
        return []


def _spring_cron_rows_safe(root: Path) -> list:
    """detect_cron_main.spring_rows — 예외가 나면 경고(detect_cron_main.LAST_WARNINGS + stderr)를 남기고 행 없음으로 본다
    (_cron_main_rows_safe 와 같은 원칙 — CronExpression 인식기 결함이 spring 앱의 --list 전체를 깨지 않게)."""
    try:
        return detect_cron_main.spring_rows(scan_project(root))
    except Exception as exc:                                     # noqa: BLE001 — 탐지기 결함은 경고로 드러내고 다른 진입점 판정은 그대로 둔다
        msg = "spring CronExpression detection failed (%s: %s) — no cron_main rows listed" % (type(exc).__name__, exc)
        detect_cron_main.LAST_WARNINGS.append(msg)
        print("WARNING: %s" % msg, file=sys.stderr)
        return []


def _f9(rt: dict) -> bool:
    """그 런타임의 cron_main 형태가 F9(plain main 크론 탐지기 몫)인가 — 형태 레지스트리로 정한다(런타임 리터럴 분기 없음)."""
    return forms.form_of({"kind": "cron_main"}, rt.get("runtime")) == "F9"


def _load_probe(root: Path) -> dict:
    """forms-probe.json → {"entries": {...}, "stale": bool}. 기록된 jar 해시가 지금 jar 와 다르면 stale (S-I5: 프로브 뒤 재빌드)."""
    p = root / PROBE_JSON
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        return {}
    try:                                              # 프로브가 검증한 classpath 전략과 지금 runtime.json 의 전략 (Task 12 리뷰 §B: 폴백 뒤 재판정으로 되돌아간 경우)
        rt = json.loads((root / RUNTIME_JSON).read_text(encoding="utf-8")) if (root / RUNTIME_JSON).is_file() else {}
    except (OSError, ValueError):
        rt = {}
    return {"entries": data["entries"], "stale": data.get("jar_sha256") != artifact_sha256(root),
            "strategy": rt.get("strategy") if isinstance(rt, dict) else None}


def _finish(entry: dict, rt: dict, probe: dict) -> dict:
    """runtime·form·lifecycle 주석(REQ-501·502) + forms-probe 결과 소비(REQ-525d)."""
    forms.annotate(entry, rt)
    result = (probe.get("entries") or {}).get(entry.get("name"))
    if isinstance(entry.get("probe"), dict) and isinstance(result, dict) and probe.get("stale"):
        entry["probe"]["verified"] = False
        forms.add_reason(entry, "override_unverified: application jar changed since forms-probe — re-run run-batch-job --probe-forms")
    elif (isinstance(entry.get("probe"), dict) and isinstance(result, dict) and result.get("classpath_strategy") and probe.get("strategy")
          and result["classpath_strategy"] != probe["strategy"]):
        entry["probe"]["verified"] = False
        forms.add_reason(entry, "override_unverified: forms-probe verified classpath %s but runtime.json now uses %s — re-run run-batch-job --probe-forms"
                         % (result["classpath_strategy"], probe["strategy"]))
    elif isinstance(entry.get("probe"), dict) and isinstance(result, dict):
        entry["probe"]["verified"] = bool(result.get("verified"))
        if result.get("verified") and result.get("via") == "overlay_file":   # 4b §8.3: 프로브가 overlay 로 검증 → classpath 파일 출처의 -D 키를 overlay_file 로
            entry["overrides"] = config_sources.overlay_fallback(entry.get("overrides")) or entry.get("overrides")
        if not result.get("verified"):
            reason = result.get("reason")                    # 4c: 프로브가 사유를 적었으면 그 문구(1회 실행형 spec §8.4) — 아니면 4a 문구
            forms.add_reason(entry, reason if isinstance(reason, str) and reason.startswith("override_unverified:") else
                             "override_unverified: forms-probe did not confirm overrides (exit %s, external_checked=%s)"
                             % (result.get("exit_code"), result.get("external_checked")))
    return entry


def _nonboot_quartz(rt: dict) -> bool:
    """그 런타임의 quartz_job 형태가 비 Boot 탐지기(F3·F5) 몫인가 — 형태 레지스트리로 정한다(런타임 리터럴 분기 없음)."""
    return forms.form_of({"kind": "quartz_job"}, rt.get("runtime")) in detect_quartz_plain.FORMS_HANDLED


def _list_json(result: dict) -> str:
    """`--list` stdout: entry_points 의 각 행을 한 줄 JSON 으로 쓴다(행 단위 grep 가능, 전체는 여전히 JSON 하나)."""
    rows = ",\n".join("    " + json.dumps(e, ensure_ascii=False) for e in result["entry_points"])
    rest = {k: v for k, v in result.items() if k != "entry_points"}
    tail = json.dumps(rest, ensure_ascii=False, indent=2)[1:]
    return '{\n  "entry_points": [\n%s\n  ],%s' % (rows, tail) if rows else '{\n  "entry_points": [],%s' % tail


def _readiness_updates(ap, a) -> dict:
    """--readiness-marker·--readiness-timeout·--fire-lead → {selector: {marker|timeout_s|fire_lead_s: 값}} (spec §7.1). 형식·범위 오류는 exit 2."""
    updates = {}
    specs = (("--readiness-marker", a.readiness_marker, "marker", None), ("--readiness-timeout", a.readiness_timeout, "timeout_s", readiness.TIMEOUT_RANGE),
             ("--fire-lead", a.fire_lead, "fire_lead_s", readiness.FIRE_LEAD_RANGE))
    for flag, items, field, bounds in specs:
        for item in items:
            selector, sep, value = item.partition("=")
            if not sep or not selector.strip() or not value:
                ap.error("%s 는 <selector>=<값> 형식이어야 합니다 (받은 값: %r)" % (flag, item))
            if bounds is not None:
                try:
                    value = int(value)
                except ValueError:
                    ap.error("%s 값은 정수 초여야 합니다 (받은 값: %r)" % (flag, item))
                if not bounds[0] <= value <= bounds[1]:
                    ap.error("%s 값은 %d~%d 초여야 합니다 (받은 값: %r)" % (flag, bounds[0], bounds[1], item))
            updates.setdefault(selector.strip(), {})[field] = value
    return updates


def _readiness_error(exc) -> None:
    print("readiness config error: %s" % exc, file=sys.stderr)
    sys.exit(2)


class _ReadinessTxn:
    """선택자를 검증하기 전에 설정을 먼저 써 두고(탐지기가 새 값을 읽는다), 진입점 이름을 안 뒤 확정하거나 원래 파일로 되돌린다."""

    def __init__(self, root: Path, updates: dict):
        self.root, self.updates, self.pending = root, updates, False
        try:
            readiness.load(root)                                          # 손상된 설정은 옵션이 없어도 거부 (조용히 무시하지 않음)
            self.saved = readiness.snapshot(root)
            for selector, fields in updates.items():
                readiness.update(root, selector, **fields)
                self.pending = True
        except readiness.ReadinessConfigError as exc:
            self.rollback()
            _readiness_error(exc)

    def confirm(self, names) -> None:
        unknown = sorted(set(self.updates) - set(names))
        if unknown:
            self.rollback()
            print("ERROR: readiness selector is not an entry point of this inspect run: %s (known: %s)"
                  % (", ".join(unknown), ", ".join(sorted(names)) or "-"), file=sys.stderr)
            sys.exit(2)
        self.pending = False

    def rollback(self) -> None:
        if self.pending:
            readiness.restore(self.root, self.saved)
            self.pending = False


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
    g.add_argument("--resident", help="시작 시 무한루프 진입점 FQN#method (F6a)")
    g.add_argument("--dbjob", help="DB 저장 잡 진입점 <lib>:<id> (JobRunr recurring / db-scheduler task)")
    g.add_argument("--executor", help="Timer·Executor·TaskScheduler 등록 사이트 <FQN>#<method>@<k> (F7·F8)")
    g.add_argument("--cron-main", help="F9 main 크론 진입점 <main FQN>#<method>@<k>")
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
    ap.add_argument("--readiness-marker", action="append", default=[], metavar="SEL=LIT",
                    help="비 Boot 상주 진입점 준비 로그 리터럴 (반복 가능, .bbtg/forms-readiness.json 에 병합)")
    ap.add_argument("--readiness-timeout", action="append", default=[], metavar="SEL=SEC", help="준비 대기 시한 10~600초 (반복 가능)")
    ap.add_argument("--fire-lead", action="append", default=[], metavar="SEL=SEC", help="재정의 크론 발화 선행 시간 5~300초 (반복 가능)")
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
    updates = _readiness_updates(ap, a)
    root = Path(a.path).resolve()
    txn = _ReadinessTxn(root, updates)
    try:
        _run(a, root, forced_adapters, cli_props, txn)
    finally:                                                             # 확정 전 종료(예외·exit)면 설정 파일을 되돌린다
        txn.rollback()


def _run(a, root: Path, forced_adapters: dict, cli_props, txn) -> None:
    rt, probe = _runtime_info(root), _load_probe(root)
    props = spring_props.resolve(root, a.spring_profile, cli_props)
    src_root = root / "src" / "main" / "java"
    parser = JavaParser()
    build = "".join(p.read_text(encoding="utf-8", errors="replace") for p in (root / "pom.xml", root / "build.gradle", root / "build.gradle.kts") if p.exists())
    out_dir = root / a.output
    if a.list:
        eps = detect.scan_entry_points(src_root, parser) + detect_sched.scan_scheduled(src_root, parser, root)
        eps += detect_listener.scan_listeners(src_root, parser, root, detect_sched, props)
        eps += detect_dbjob.scan_dbjobs(src_root, parser, root, detect_sched, props, build, a.spring_profile)
        if rt.get("runtime") == "spring":          # F2: JavaConfig Job 행을 F2 판정 행으로 바꾸고 XML Job 행을 더한다 (Boot 출력은 그대로)
            rows = [detect_plain_batch.list_row(detect_plain_batch.analyze_plain_job(e["name"], src_root, parser, build, root, rt))
                    if e["kind"] == "batch_job" else e for e in eps]
            rows += [detect_plain_batch.list_row(detect_plain_batch.analyze_plain_job(x["name"], src_root, parser, build, root, rt))
                     for x in detect_plain_batch.xml_rows(scan_project(root))]
            eps = rows
        if _nonboot_quartz(rt):                     # F3·F5: 비 Boot Quartz 행은 스케줄러별 탐지기로 (Boot F4 행은 그대로 detect_sched)
            eps = [e for e in eps if e["kind"] != "quartz_job"] + _nonboot_quartz_rows_safe(root, src_root, parser, rt["runtime"], build)
        if rt.get("runtime") == "boot":            # F6a: 루프 Runner 는 resident_loop 행으로 바꾸고, inline 루프가 막는 진입점에 사유를 단다
            res = _scan_resident_safe(src_root, parser, root, build, [e["name"] for e in eps if e["kind"] == "batch_job"])
            eps = [e for e in eps if not (e["kind"] == "runner" and e.get("fqn") in res["runner_fqns"])] + res["rows"]
            detect_resident.apply_blocking(eps, res["blocked"])
        exec_rows = detect_executor.rows(root, src_root, parser, rt.get("runtime"), build)   # F7·F8 (spring 런타임이면 form_unknown: 행)
        if exec_rows:
            if rt.get("runtime") == "boot":        # @Scheduled 행에 F7 동거 판정을 싣는다 (F7 사이트가 있는 앱만 — REQ-594)
                detect_executor.annotate_scheduled_rows(eps, root, src_root, parser, build)
            eps += exec_rows
        if _f9(rt):                                 # F9: plain main 크론(cron-utils·cron4j·hand_rolled·one_shot) 행
            eps += _cron_main_rows_safe(root, src_root, parser, rt.get("runtime"), build)
        if rt.get("runtime") == "spring":           # REQ-502c: CronExpression 자체 스케줄링 루프 → form unknown 행 (rc 0, 생성 불가)
            eps += _spring_cron_rows_safe(root)
        eps = [_finish(e, rt, probe) for e in eps]
        kinds = {k: sum(1 for e in eps if e["kind"] == k) for k in forms.LIST_BASE_KINDS}   # kind 만으로 충분: 개수 요약일 뿐 라우팅이 아니다
        listeners = sum(1 for e in eps if e["kind"] == "message_listener")
        if listeners:                                   # 1·2차 앱의 kinds 집계는 그대로 둔다 (REQ-215a)
            kinds["message_listener"] = listeners
        dbjobs = sum(1 for e in eps if e["kind"] == "db_job")
        if dbjobs:                                      # 1·2·3a차 앱에는 db_job 키가 없다 (REQ-314b)
            kinds["db_job"] = dbjobs
        for extra_kind in forms.ALL_KINDS:               # 기본 4종 밖의 형태 kind(resident_loop … cron_main)는 개수가 있을 때만 — 기존 fixture 의 kinds 는 그대로 (REQ-594). 개수 요약이라 kind 만으로 충분
            if extra_kind not in forms.LIST_BASE_KINDS:
                extra_count = sum(1 for e in eps if e["kind"] == extra_kind)
                if extra_count:
                    kinds[extra_kind] = extra_count
        result = {"entry_points": eps, "kinds": kinds,
                  "warnings": list(detect.LAST_WARNINGS) + list(detect_sched.LAST_WARNINGS) + list(detect_listener.LAST_WARNINGS) + list(detect_dbjob.LAST_WARNINGS)
                  + list(detect_plain_batch.LAST_WARNINGS) + list(detect_resident.LAST_WARNINGS) + list(detect_quartz_plain.LAST_WARNINGS)
                  + list(detect_executor.LAST_WARNINGS) + list(detect_cron_main.LAST_WARNINGS)}
        txn.confirm([e.get("name") for e in eps])
        print(_list_json(result))
        if not eps:
            print("배치 진입점 없음 (runtime=%s): %s 아래에 JobBuilder / JobBuilderFactory Bean, CommandLineRunner/ApplicationRunner 구현, @Scheduled 메서드, Quartz JobDetail 빈, 메시지 리스너, JobRunr @Recurring / db-scheduler Tasks 가 없습니다"
                  % (rt.get("runtime") or "unknown", src_root), file=sys.stderr)
            sys.exit(2)
        if not a.no_save:
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "index.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return
    try:
        if a.resident:
            job = detect_resident.analyze_resident(a.resident, src_root, parser, build, root, isolation=a.isolation)
        elif a.dbjob:
            job = detect_dbjob.analyze_dbjob(a.dbjob, src_root, parser, build, root, detect_sched, props, a.spring_profile,
                                             isolation=a.dbjob_isolation, forced_adapters=forced_adapters)
        elif a.listener:
            job = detect_listener.analyze_listener(a.listener, src_root, parser, build, root, detect_sched, props, isolation=a.listener_isolation)
        elif a.executor:
            job = detect_executor.analyze(a.executor, root, src_root, parser, rt.get("runtime"), build, root, isolation=a.isolation)
        elif a.cron_main:
            job = detect_cron_main.analyze(a.cron_main, root, src_root, parser, rt.get("runtime"), build, isolation=a.isolation)
        elif a.quartz and _nonboot_quartz(rt):
            job = detect_quartz_plain.analyze(a.quartz, root, src_root, parser, rt["runtime"], build)
        elif a.scheduled or a.quartz:
            fn = detect_sched.analyze_scheduled if a.scheduled else detect_sched.analyze_quartz
            job = fn(a.scheduled or a.quartz, src_root, parser, build, root, prefer_property=a.prefer_property, isolation=a.isolation)
            if a.scheduled and rt.get("runtime") == "boot":                  # F7 동거 작업 → agent suppress (spec §9.1, REQ-542a)
                detect_executor.augment_scheduled(job, root, src_root, parser, build)
        elif a.job and rt.get("runtime") == "spring":
            job = detect_plain_batch.analyze_plain_job(a.job, src_root, parser, build, root, rt)
        else:
            job = detect.analyze_job(a.job, src_root, parser, build) if a.job else detect.analyze_runner(a.runner, src_root, parser)
    except (listener_judge.IsolationRejected,) + _dbjob_rejected() as exc:   # REQ-210f·REQ-319a·b: 받아들일 수 없는 격리 강제값
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(2)
    except detect.JobNotFound as exc:            # IndexError 등 LookupError 하위 버그는 삼키지 않고 traceback 으로 드러낸다
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(1)
    _finish(job, rt, probe)
    if rt.get("runtime") == "boot" and job.get("kind") in forms.LIST_BASE_KINDS:   # 단일 진입점 분석 대상 4종(resident_loop 는 --job/--runner 등 단일 경로로 나오지 않는다). Boot 전용 F6a 차단 검사라 kind 만으로 충분(cron_main 은 plain)
        jobs = [job["name"]] if job.get("kind") == "batch_job" else []
        res = _scan_resident_safe(src_root, parser, root, build, jobs)
        detect_resident.apply_blocking([job], res["blocked"])
        runner_fqn = (job.get("runner") or {}).get("class")
        if job.get("kind") == "runner" and runner_fqn in res["runner_fqns"]:     # 루프 Runner 는 F1r 로 분석하지 않는다 (fail closed — --list 는 resident_loop 행)
            forms.add_reason(job, "trigger_unavailable: runner %s starts a resident loop; analyze with --resident %s#run" % (runner_fqn, runner_fqn))
    prev = out_dir / (job["file_stem"] + ".json")
    if prev.exists():                                                   # Fast path: 이전 override / external_isolation 보존 (dbjob 포함, REQ-405d)
        old = json.loads(prev.read_text(encoding="utf-8"))
        ov = (old.get("parallel_safety") or {}).get("override")
        if ov and not a.parallel_override:
            job["parallel_safety"] = safety.apply_override(job["parallel_safety"], ov["verdict"] + (":" + ov["key"] if ov.get("key") else ""))
        if (old.get("external_isolation") or {}).get("mode") not in (None, "pending") and not a.external_calls:
            job["external_isolation"] = old["external_isolation"]
    if a.parallel_override:                                             # 모든 kind 공통 (dbjob 포함, REQ-405c)
        job["parallel_safety"] = safety.apply_override(job["parallel_safety"], a.parallel_override)
    if a.external_calls:                                                # find-external-calls 산출물 병합 (dbjob 포함, spec §7 D3·REQ-405b)
        fec = json.loads(Path(a.external_calls).read_text(encoding="utf-8"))
        job["external_isolation"] = safety.merge_external_isolation(job, fec, a.external_calls)
    txn.confirm([job.get("name")])
    print(json.dumps(job, ensure_ascii=False, indent=2))
    if not a.no_save:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / (job["file_stem"] + ".json")).write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")
        (out_dir / (job["file_stem"] + ".md")).write_text(render.to_markdown(job), encoding="utf-8")


if __name__ == "__main__":
    main()
