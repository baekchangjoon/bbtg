#!/usr/bin/env python3
"""DB 저장 잡 판정 — tid 상관·격리 모드·trigger.path/mode·동거 잡·대상 재실행·SUT 오버라이드·주입 가능성
(spec §2.5·§2.6·§2.7·§3.1·§6.2, REQ-304·315c·317~326·404d).

`detect_dbjob._entries` 가 만든 판정 전 entry 를 받아 판정 필드를 채운다. 분기는 어댑터 능력값
(`adapter.capabilities(trigger.kind)`)과 어댑터 메서드 결과로만 한다 — 이 파일에는 테이블 이름·프로퍼티 키·상태 값·
trigger.kind 리터럴을 쓰지 않는다(격리 lint, spec §4.5). 상관 추적은 3a `listener_judge` 의 데이터 흐름 추적을 재사용한다.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.dbjob_adapters import registry  # noqa: E402
from common_lib.dbjob_adapters.base import Capabilities, Schedule  # noqa: E402

REASON_PREFIXES = ("unsupported_version:", "nudge_failed:", "unresolved_property:", "no_isolation:", "injection_unavailable:",
                   "coexisting_conflict:", "target_reexec:", "persistent_schedule:", "non_sql_storage:", "schedule_disabled:",
                   "unsupported_time_type:")
INJECTION_SUB_REASONS = ("unprobed", "json", "loader", "override")
CORRELATED = ("payload_field", "numeric_range", "instance_id")
_DATA, _INSTANCE = "$data", "$instance"
_TIME_TYPES_OK = re.compile(r"^(datetime|timestamp)\b", re.I)


class IsolationRejected(Exception):
    """--dbjob-isolation 강제값을 받아들일 수 없음 (CLI exit 2, REQ-319a·b)."""


# ─── 공용 ─────────────────────────────────────────────────────────────────────

def _sibling(name: str):
    """같은 디렉터리 모듈(cli 가 `ib_<name>` 으로 이미 올렸으면 그것)."""
    mod = sys.modules.get("ib_" + name)
    if mod is not None:
        return mod
    spec = importlib.util.spec_from_file_location("ib_" + name, Path(__file__).with_name(name + ".py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_" + name] = mod
    spec.loader.exec_module(mod)
    return mod


def _adapter_of(entry: dict):
    cls = registry.by_id(entry.get("adapter") or "")
    return cls() if cls is not None else None


def cap(entry: dict, ctx: dict) -> Capabilities:
    """= registry.by_id(entry["adapter"]).capabilities(entry["trigger"]["kind"])."""
    return registry.by_id(entry["adapter"])().capabilities(entry["trigger"]["kind"])


def _sched_obj(parsed):
    if not parsed:
        return None
    return Schedule(**{k: parsed.get(k) for k in ("kind", "period_s", "cron6", "zone", "immediate_initial", "min_gap_s") if k in parsed})


def _cls_of(ctx: dict, fqn):
    return next((c for c in ctx["classes"] or [] if c.fqn == fqn), None) if fqn else None


def _window(ctx: dict) -> int:
    return int(ctx["sched"].OBS_WINDOW_SECONDS)


def _lctx(ctx: dict) -> dict:
    """listener_judge 의 흐름 추적·상관 함수가 쓰는 ctx 부분집합."""
    cache = ctx.setdefault("cache", {})
    if "ddl_columns" not in cache:
        cache["ddl_columns"] = _sibling("listener_judge").ddl_columns(ctx["root"])
    return {"sched": ctx["sched"], "classes": ctx["classes"], "src_root": ctx["src_root"], "ddl_columns": cache["ddl_columns"]}


# ─── 테이블 (시작 메서드 + 감싼 메서드, 호출 1단계) ────────────────────────────

def _tables(entry: dict, ctx: dict) -> list:
    cache = ctx.setdefault("cache", {}).setdefault("tables", {})
    if entry["name"] in cache:
        return cache[entry["name"]]
    sched, classes, src_root = ctx["sched"], ctx["classes"], ctx["src_root"]
    acc = {}
    raw = (ctx.get("raw_by_name") or {}).get(entry["name"]) or {}
    sm = entry.get("start_method") or {}
    for fqn, mname in ((sm.get("class"), sm.get("method")), (raw.get("class"), raw.get("method"))):
        cls = _cls_of(ctx, fqn)
        method = cls.method(mname) if cls is not None and mname else None
        if method is None:
            continue
        for t in sched._method_tables(cls, method, classes, src_root):
            prev = acc.get(t["name"])
            acc[t["name"]] = t["access"] if prev in (None, t["access"]) else "read_write"
    out = [{"name": n, "access": a} for n, a in acc.items()]
    cache[entry["name"]] = out
    return out


# ─── 상관 (spec §3.1 — 3a 흐름 추적 재사용) ────────────────────────────────────

def _walk_seed(entry: dict, ctx: dict, adapter):
    """→ (walk 본문, 클래스, 시드 변수 사전, 데이터 필드 목록, 데이터 시드 값) | None.

    시드: 어댑터가 인스턴스 접근자(`signals.instance_accessors`)를 알리면 `<inst>.<data>()` → 데이터, `<inst>.<id>()` → `$instance`.
    알리지 않으면 시작 메서드의 첫 파라미터가 데이터 파라미터다."""
    raw = (ctx.get("raw_by_name") or {}).get(entry["name"]) or {}
    cls = _cls_of(ctx, raw.get("class"))
    if cls is None:
        return None
    start = raw.get("start") or {}
    method = cls.method(raw.get("method")) if raw.get("method") else None
    if start.get("kind") == "lambda":
        body, params = start.get("body") or "", list(start.get("params") or [])
    elif method is not None:
        body, params = method["body"], [p["name"] for p in method.get("params") or []]
    else:
        return None
    data = entry.get("data") or {}
    dclass = data.get("class")
    scalar = bool(dclass) and dclass.startswith("java.")
    fields = []
    if dclass and not scalar:
        _fqn, fields = _sibling("detect_listener").fields_for(dclass, cls, ctx["sched"], ctx["src_root"])
        fields = [dict(f) for f in fields]
    elif dclass:
        fields = [{"name": _DATA, "java_type": re.sub(r"<.*>", "", dclass).split(".")[-1]}]
    seed = (_DATA if scalar else "*") if dclass else None
    acc = ((adapter.signals or {}).get("instance_accessors") or {})
    vars_ = {}
    if acc and params:
        inst = params[0]
        if seed and acc.get("data"):
            vars_["%s.%s()" % (inst, acc["data"])] = seed
            for alias in re.findall(r"\b(\w+)\s*=\s*%s\s*\.\s*%s\s*\(\s*\)" % (re.escape(inst), re.escape(acc["data"])), body):
                vars_[alias] = seed
        if acc.get("id") and re.search(r"\b%s\s*\.\s*%s\s*\(\s*\)" % (re.escape(inst), re.escape(acc["id"])), body):
            vars_["%s.%s()" % (inst, acc["id"])] = _INSTANCE
            fields.append({"name": _INSTANCE, "java_type": "String"})
    elif params and seed:
        vars_[params[0]] = seed                          # 데이터 파라미터
    return body, cls, vars_, fields


def correlation(entry: dict, ctx: dict, adapter, c: Capabilities, warnings: list) -> dict:
    none = {"mode": "none", "field": None, "column": None, "candidates": [], "numeric_fields": [], "reason": None}
    if c.schedule != "onetime":
        return dict(none, reason="recurring — 실행마다 데이터가 없어 tid 상관 대상 아님")
    seeded = _walk_seed(entry, ctx, adapter)
    if seeded is None:
        return dict(none, reason="시작 메서드 본문을 찾지 못함 — 상관 판정 불가")
    body, cls, vars_, fields = seeded
    if not fields:
        return dict(none, reason="데이터 없음(void) + 인스턴스 id 미사용 — 상관 후보 없음")
    lj = _sibling("listener_judge")
    lctx = _lctx(ctx)
    flow = lj._Flow()
    lj._walk(body, cls, vars_, {f["name"] for f in fields}, lctx, flow, 0)
    out = lj.correlation(entry, lctx, flow, fields, warnings)
    if out.get("field") == _INSTANCE and out["mode"] == "payload_field":
        out["mode"] = "instance_id"
        out["reason"] = "taskInstance id(= tid) → %s.%s" % (out["column"]["table"], out["column"]["name"])
    if [f for f in fields if f["name"] != _INSTANCE] and not (entry.get("data") or {}).get("fields"):
        entry["data"]["fields"] = [f for f in fields if f["name"] not in (_DATA, _INSTANCE)]
    return out


# ─── 격리 가능(iso_ok) ─────────────────────────────────────────────────────────

def _migrations(root: Path, project=None) -> list:
    """리소스 루트의 *.sql — project(레이아웃으로 스캔, 4d §5.6)가 있으면 그 리소스 루트들, 아니면 <root>/src/main/resources."""
    roots = tuple(getattr(project, "resource_roots", ()) or ()) if project is not None else ()
    out = []
    files = []
    for res in [Path(r) for r in roots] or [Path(root) / "src" / "main" / "resources"]:
        files += sorted(res.rglob("*.sql")) if res.is_dir() else []
    for f in files:
        try:
            out.append(f.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return out


def iso_base(entry: dict, ctx: dict, adapter, warnings: list) -> dict:
    """스키마 격리 가능 여부(2차 `_isolation` 조건 + MySQL/MariaDB + 어댑터 DDL 판정 + 스케줄러 primary DataSource)."""
    sched, props = ctx["sched"], ctx["props"]
    url = props.get("spring.datasource.url")[0] or ""
    flat = dict(sched._load_props(ctx["root"], ctx.get("project")))
    if url:
        flat["spring.datasource.url"] = url
    tmp = []
    base = sched._isolation(ctx["root"], ctx["classes"], flat, ctx.get("build") or "", _cls_of(ctx, (entry.get("start_method") or {}).get("class")),
                            None, False, None, tmp)
    warnings.extend(w for w in tmp if w not in warnings)
    scheme, _db = sched._db_scheme(flat, {})
    reasons = []
    if not base.get("supported") and base.get("reason"):
        reasons.append(base["reason"])
    if scheme not in ("mysql", "mariadb") and scheme != "postgresql":     # PostgreSQL 은 _isolation 이 이미 사유를 냈다
        reasons.append("%s — 테스트별 스키마 불가" % (scheme or "datasource URL 미발견"))
    ds_key = (adapter.prop_keys or {}).get("datasource")
    if ds_key and props.has(ds_key):
        reasons.append("%s=%s — 스케줄러가 별도 DataSource 사용(스키마 URL 오버라이드가 미치지 않음)" % (ds_key, props.get(ds_key)[0]))
    customizer, ds_method = (adapter.signals or {}).get("customizer"), (adapter.signals or {}).get("customizer_datasource")
    if customizer and ds_method:
        for cls in ctx["classes"] or []:
            if customizer in cls.src and re.search(r"\b%s\s*\(\s*\)\s*\{" % re.escape(ds_method), cls.masked):
                reasons.append("%s.%s() 재정의(%s) — 스케줄러가 별도 DataSource 사용" % (customizer, ds_method, cls.fqn))
                break
    if scheme in ("mysql", "mariadb"):
        strategy = adapter.ddl(scheme, props, _migrations(ctx["root"], ctx.get("project"))).get("strategy")
        if strategy == "unknown":
            reasons.append("%s 테이블 DDL 전략을 판정할 수 없음" % entry["lib"])
    return {"iso_ok": not reasons, "iso_reason": "; ".join(reasons) or None, "run_schema": scheme in ("mysql", "mariadb"), "db": scheme,
            "schema_template": base.get("schema_template"), "ddl_strategy": base.get("ddl_strategy"), "ddl": list(base.get("ddl") or [])}


# ─── 주입 가능성 (spec §2.7, REQ-325, C11) ─────────────────────────────────────

def injection(ctx: dict) -> dict:
    startup = ctx.get("startup")
    if not startup:
        return {"supported": "unknown", "loader_ok": None, "override_ok": None, "json_ok": None}
    return {"supported": bool(startup.get("injection_ok")) and bool(startup.get("injection_json_ok")),
            "loader_ok": startup.get("injection_loader_ok"), "override_ok": startup.get("injection_override_ok"), "json_ok": startup.get("injection_json_ok")}


def injection_sub_reason(c: Capabilities, inj: dict) -> str:
    """C11: 하위 사유 결정 순서 — 프로브 전 → 어댑터 미지원·override 기동 실패 → 비-Boot → JSON 바인딩."""
    if inj["supported"] == "unknown":
        return "unprobed"
    if not c.supports_inject or inj.get("override_ok") is False:
        return "override"
    if inj.get("loader_ok") is False:
        return "loader"
    if inj.get("override_ok") is None or inj.get("json_ok") is None:
        return "unprobed"                                    # 주입 실측(⑤)을 실행하지 않았다 (None = 미실측, False 는 실측 실패)
    return "json"                                            # injection_json_ok == False


# ─── 동거 잡·대상 재실행 (spec §2.5) ───────────────────────────────────────────

def coexisting(entry: dict, ctx: dict, target_tables: set, reasons: list, warnings: list) -> tuple:
    """→ (coexisting 목록, 주차 불가 동거가 대상 테이블을 쓰는가). 충돌은 reasons 에, 창 위험 경고는 warnings 에."""
    w = _window(ctx)
    out, unparkable_overlap = [], False
    for other in ctx.get("entries") or []:
        if other["name"] == entry["name"]:
            continue
        oad = _adapter_of(other)
        if oad is None:
            continue
        try:
            oc = oad.capabilities(other["trigger"]["kind"])
        except ValueError:
            continue
        if oc.schedule != "recurring":
            continue
        sch = (other.get("trigger") or {}).get("schedule") or {}
        parsed = sch.get("parsed") or {}
        externalized = bool(sch.get("externalized"))
        disable = oad.disable_schedule_value(_sched_obj(parsed)) if externalized and sch.get("property") else None
        server_disabled = other["lib"] != entry["lib"] and bool(oad.disable_server_args())
        immediate, period, gap = bool(parsed.get("immediate_initial")), parsed.get("period_s"), parsed.get("min_gap_s")
        risk = (not externalized) and bool(parsed) and (immediate or (period is not None and period <= w) or (gap is not None and gap <= w))
        tables = [t["name"] for t in _tables(other, ctx)]
        item = {"lib": other["lib"], "id": other["name"].split(":", 1)[1], "name": other["name"], "kind": oc.schedule,
                "trigger_kind": other["trigger"]["kind"], "schedule": sch.get("resolved") if sch.get("resolved") is not None else sch.get("raw"),
                "externalized": externalized, "property": sch.get("property"), "disabled_by_override": disable is not None,
                "parkable": bool(other.get("parkable", True)), "server_disabled": server_disabled, "cron6": list(parsed.get("cron6") or []),
                "zone": sch.get("zone") or parsed.get("zone"), "period_s": period, "immediate_initial": immediate, "min_gap_s": gap,
                "window_risk": risk, "tables": tables}
        out.append(item)
        active = not server_disabled and disable is None
        overlap = sorted({t.upper() for t in tables} & target_tables)
        if not active:
            continue
        if risk and overlap:
            reasons.append("coexisting_conflict: 동거 하드코딩 잡 %s 이 주차 전 관측 창(%ds) 안에 대상 테이블을 씀 (%s)" % (other["name"], w, ", ".join(overlap)))
        elif risk:
            warnings.append("동거 하드코딩 잡 %s 이 관측 창(%ds) 안에 발화할 수 있음(window_risk) — 대상 테이블과 겹치지 않아 진행" % (other["name"], w))
        if overlap and not externalized and not oc.non_target_probe:
            reasons.append("coexisting_conflict: 동거 하드코딩 잡 %s 이 대상 테이블(%s)을 씀 — 어댑터가 비대상 실행 사후 검사(non_target_probe)를 제공하지 않음"
                           % (other["name"], ", ".join(overlap)))
        if overlap and not item["parkable"]:
            unparkable_overlap = True
    return out, unparkable_overlap


def target_reexec(entry: dict, ctx: dict, c: Capabilities):
    """대상 하드코딩 스케줄의 고정 주기·최소 발화 간격 ≤ W → 관측 중 재실행(spec §2.5 표). 외부화 대상은 오버라이드로 늦춘다."""
    if c.schedule != "recurring":
        return None
    sch = (entry.get("trigger") or {}).get("schedule") or {}
    parsed = sch.get("parsed") or {}
    if not parsed or sch.get("externalized") or parsed.get("kind") == "disabled":
        return None
    w = _window(ctx)
    for label, value in (("주기", parsed.get("period_s")), ("최소 발화 간격", parsed.get("min_gap_s"))):
        if value is not None and value <= w:
            return "target_reexec: 하드코딩 스케줄 %s(%s) %s %ds ≤ 관측 창 %ds — 대상이 관측 중 재실행" % (sch.get("raw"), parsed.get("kind"), label, value, w)
    return None


# ─── 격리 모드 (spec §3.1 표) ──────────────────────────────────────────────────

def isolation_mode(entry, ctx, c, corr, iso_ok, inj, unparkable_overlap):
    reasons, reason = entry["generation_reasons"], None
    if reasons:                                              # 행 1: 앞 단계 사유가 있으면 판정 없음
        return None, "unsupported"
    if c.schedule == "recurring":
        if iso_ok:
            return "isolated_instance", "db"                 # 행 2
        if not c.retriggerable_in_same_instance:
            reasons.append("no_isolation: %s" % ctx["iso_reason"])
            return None, "unsupported"                       # 행 3
        return "serialized", "db"                            # 행 4
    writable = c.data_writable.get(entry["data"]["encoding"], False)
    if not writable:
        if c.supports_inject and inj["supported"] is True and iso_ok:
            return "isolated_instance", "inject"             # 행 5
        if c.supports_inject and inj["supported"] is True:   # 주입은 가능하지만 테스트별 스키마가 없다 — 하위 사유 json 은 거짓이 된다
            reasons.append("no_isolation: %s — 주입 경로는 테스트별 인스턴스(isolated_instance)만 가능" % ctx["iso_reason"])
            return None, "unsupported"
        reasons.append("injection_unavailable: %s" % injection_sub_reason(c, inj))
        return None, "unsupported"                           # 행 6
    if corr["mode"] in CORRELATED and not unparkable_overlap:
        return "shared_correlated", "db"                     # 행 7
    if corr["mode"] == "uncertain":
        entry["isolation"]["pending_choice"] = True
        return "serialized", "db"                            # 행 8
    if iso_ok:
        return "isolated_instance", "db"                     # 행 9
    return "serialized", "db"                                # 행 10


def _forced_mode(entry, c, forced, corr, iso_ok, iso_reason, inj, writable, warnings):
    """강제 모드(검증은 호출 전에 끝남) → (mode, path)."""
    reasons = entry["generation_reasons"]
    if forced == "isolated_instance":
        if not iso_ok:
            warnings.append("isolated_instance 강제 — 조건 불충족(%s)" % iso_reason)
        if c.schedule == "onetime" and not writable:
            if not (c.supports_inject and inj["supported"] is True):
                reasons.append("injection_unavailable: %s" % injection_sub_reason(c, inj))
                return None, "unsupported"
            return forced, "inject"
        return forced, "db"
    if forced == "shared_correlated" and corr["mode"] not in CORRELATED:
        warnings.append("shared_correlated 강제 — 상관 %s — 거짓 실패 가능" % corr["mode"])
    return forced, "db"


def _validate_forced(entry, c, forced, writable):
    name = entry["name"]
    if forced == "shared_correlated" and c.schedule == "recurring":
        raise IsolationRejected("--dbjob-isolation shared_correlated 거부 — recurring 은 tid 상관 불가 (%s)" % name)
    if forced == "serialized" and c.schedule == "recurring" and not c.retriggerable_in_same_instance:
        raise IsolationRejected("--dbjob-isolation serialized 거부 — 같은 인스턴스에서 재트리거 불가(R1, 메모이즈) — isolated_instance 만 가능 (%s)" % name)
    if forced in ("shared_correlated", "serialized") and c.schedule == "onetime" and not writable:
        raise IsolationRejected("--dbjob-isolation %s 거부 — 테스트가 만들 수 없는 데이터(%s) — 주입 경로는 isolated_instance 만 가능 (%s)"
                                % (forced, (entry.get("data") or {}).get("encoding"), name))


def _supported_modes(c, corr, iso_ok, inj, writable, unparkable_overlap) -> list:
    if c.schedule == "recurring":
        return [m for m, ok in (("isolated_instance", iso_ok), ("serialized", c.retriggerable_in_same_instance)) if ok]
    if not writable:
        return ["isolated_instance"] if c.supports_inject and inj["supported"] is True and iso_ok else []
    return [m for m, ok in (("shared_correlated", corr["mode"] in CORRELATED and not unparkable_overlap), ("isolated_instance", iso_ok),
                            ("serialized", True)) if ok]


# ─── trigger.mode (G4) ─────────────────────────────────────────────────────────

def trigger_mode(entry: dict, adapter, c: Capabilities, mode, path):
    if mode is None:
        return None
    if c.schedule == "onetime":
        return "inject" if path == "inject" else "insert"
    if mode == "serialized":
        return "nudge"                                       # 공유 SUT 는 항상 당기기(기동 즉시 실행분은 준비 게이트가 기다린다)
    sch = (entry.get("trigger") or {}).get("schedule") or {}
    effective = sch.get("effective")                         # 외부화 대상은 target_schedule_override 적용 뒤 원문(#14)
    steps = adapter.trigger_steps(entry["trigger"]["kind"], adapter.parse_schedule(effective) if effective is not None else None)
    return "startup" if steps and steps[0] == "startup_wait" else "nudge"


# ─── SUT 오버라이드 (spec §2.6) ────────────────────────────────────────────────

def overrides(entry: dict, ctx: dict, adapter, path, shared: bool) -> list:
    store = {}

    def add(args):
        for arg in args or []:
            store.setdefault(arg.split("=", 1)[0], arg)

    add(adapter.overrides(entry, "shared" if shared else ("inject" if path == "inject" else "target")))
    sch = (entry.get("trigger") or {}).get("schedule") or {}
    if not shared and sch.get("externalized") and sch.get("property"):
        target_value = adapter.target_schedule_override(_sched_obj(sch.get("parsed")))
        if target_value is not None:
            add(["--%s=%s" % (sch["property"], target_value)])
    for lib, adapter_id in sorted((ctx.get("lib_adapters") or {}).items()):
        cls = registry.by_id(adapter_id) if lib != entry["lib"] and adapter_id else None
        if cls is not None:
            add(cls().overrides(entry, "shared" if shared else "no_target"))
    for other in [] if shared else ctx.get("entries") or []:   # 비대상 외부화 스케줄 비활성 (공유 SUT 는 구조화 기록 — shared_schedules)
        osch = (other.get("trigger") or {}).get("schedule") or {}
        if other["name"] == entry["name"] or not osch.get("externalized") or not osch.get("property"):
            continue
        oad = _adapter_of(other)
        value = oad.disable_schedule_value(_sched_obj(osch.get("parsed"))) if oad is not None else None
        if value is not None:
            add(["--%s=%s" % (osch["property"], value)])
    add(["--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false"])     # 2차 공통
    sched = ctx["sched"]
    for item in sched._coexisting_scheduled(ctx["classes"] or [], None)[1]:
        pub, internal = item["triggers"][0]
        add(sched._disable_overrides(pub, internal))
    return list(store.values())


def shared_schedules(entry: dict, ctx: dict, adapter, c: Capabilities, mode) -> list:
    """공유 SUT 용 외부화 dbjob 스케줄 기록 `{property, entry, disable_value, target_value}` (spec §2.6·§3.2, REQ-323f).

    앱의 외부화 recurring 진입점마다 1건. `target_value` 는 이 진입점 자신이 공유 SUT 에서 트리거되는 recurring 대상
    (serialized)일 때만 채운다 — 다른 진입점이 공유 대상인지는 이 진입점이 알 수 없으므로, 실행기가 run 의 공유 진입점 기록을
    모아 `shared_sut.compose_schedule_overrides` 규칙(공유 대상의 자기 값 > 비활성 값)으로 합친다."""
    out = []
    for other in ctx.get("entries") or []:
        osch = (other.get("trigger") or {}).get("schedule") or {}
        if not osch.get("externalized") or not osch.get("property"):
            continue
        oad = adapter if other["name"] == entry["name"] else _adapter_of(other)
        if oad is None:
            continue
        try:
            if oad.capabilities(other["trigger"]["kind"]).schedule != "recurring":
                continue
        except ValueError:
            continue
        parsed = _sched_obj(osch.get("parsed"))
        own = other["name"] == entry["name"] and c.schedule == "recurring" and mode == "serialized"
        out.append({"property": osch["property"], "entry": other["name"], "disable_value": oad.disable_schedule_value(parsed),
                    "target_value": oad.target_schedule_override(parsed) if own else None})
    return out


# ─── 공개 API ──────────────────────────────────────────────────────────────────

_PS_REASONS = {"shared_correlated": "tid 상관 %s → 단언 범위 한정", "isolated_instance": "테스트별 인스턴스 — 테스트별 스키마",
               "serialized": "serialized — 공유 SUT 직렬화, 기준선 차분 단언"}


def judge(entry: dict, ctx: dict) -> dict:
    """판정 필드를 채운 entry 를 돌려준다. ctx: detect_dbjob 의 판정 훅 ctx(+ entries, raw_by_name, lib_adapters, cache, target_name).
    강제값이 받아들여질 수 없으면 IsolationRejected."""
    warnings = list(entry.get("warnings") or [])
    reasons = entry["generation_reasons"] = list(entry.get("generation_reasons") or [])
    adapter = _adapter_of(entry)
    reasons_text = ""
    try:
        c = adapter.capabilities(entry["trigger"]["kind"]) if adapter is not None else None
    except ValueError as exc:                                # 강제 어댑터가 이 trigger.kind 를 모름
        c, reasons_text = None, str(exc)
    if c is None:
        reasons.append("unsupported_version: %s" % (reasons_text if adapter is not None else "어댑터 %s 미등록" % entry.get("adapter")))
        entry["generation_reasons"] = list(dict.fromkeys(reasons))
        entry["trigger"].update({"path": "unsupported", "mode": None})
        entry["isolation"] = dict(entry.get("isolation") or {}, mode=None, reason="판정 없음 — 어댑터 능력 없음")
        entry.update({"generation": "unsupported", "warnings": warnings, "shared_overrides": [], "shared_schedule_overrides": [],
                      "correlation": {"mode": "none", "field": None, "column": None, "candidates": [], "numeric_fields": [], "reason": None},
                      "parallel_safety": {"verdict": "unknown", "partition_keys": [], "tables": [], "reasons": ["판정 없음"], "override": None}})
        return entry
    forced = ctx.get("forced_isolation") if entry["name"] == ctx.get("target_name") else None
    writable = c.schedule == "recurring" or bool(c.data_writable.get((entry.get("data") or {}).get("encoding"), False))
    if forced:
        _validate_forced(entry, c, forced, writable)
    inj = injection(ctx)
    entry["injection"] = dict(entry.get("injection") or {}, **inj)
    if inj["supported"] == "unknown" and c.supports_inject:
        warnings.append("injection 미판정 — dbjob-startup.json 없음(`run-dbjob-tests --probe-startup` 필요)")
    probe_lib = (((ctx.get("startup") or {}).get("libs") or {}).get(entry["lib"])) or {}
    if writable:                                             # DB 경로 진입점만 — 주입 경로는 SQL 트리거·시각 리터럴을 쓰지 않는다
        if probe_lib.get("nudge_ok") is False:
            reasons.append("nudge_failed: DB 트리거 발화 실측 실패 (%s)" % (probe_lib.get("error") or "run-dbjob-tests --probe-startup ④"))
        time_type = probe_lib.get("time_type")
        if time_type and not _TIME_TYPES_OK.match(str(time_type)):
            reasons.append("unsupported_time_type: %s 시각 컬럼 형 %s — datetime/timestamp 아님" % (entry["lib"], time_type))
    tables = _tables(entry, ctx)
    co, unparkable_overlap = coexisting(entry, ctx, {t["name"].upper() for t in tables}, reasons, warnings)
    reexec = target_reexec(entry, ctx, c)
    if reexec:
        reasons.append(reexec)
    corr = correlation(entry, ctx, adapter, c, warnings)
    base = iso_base(entry, ctx, adapter, warnings)
    jctx = dict(ctx, iso_reason=base["iso_reason"])
    entry["isolation"] = dict(entry.get("isolation") or {}, forced=forced, pending_choice=False)
    if forced and not reasons:
        mode, path = _forced_mode(entry, c, forced, corr, base["iso_ok"], base["iso_reason"], inj, writable, warnings)
    else:
        mode, path = isolation_mode(entry, jctx, c, corr, base["iso_ok"], inj, unparkable_overlap)
    if forced:
        iso_reason_text = "--dbjob-isolation %s 강제" % forced
    elif mode == "shared_correlated":
        iso_reason_text = "tid 상관 %s" % corr.get("reason")
    elif mode == "isolated_instance":
        iso_reason_text = "테스트별 인스턴스(스키마 격리 가능)" + (" — 주입 경로" if path == "inject" else "")
    elif mode == "serialized":
        iso_reason_text = ("상관 uncertain — 지시서 확인 질문 전까지 보수적으로 serialized" if entry["isolation"]["pending_choice"]
                           else "스키마 격리 불가(%s) — 공유 SUT 직렬화" % base["iso_reason"] if not base["iso_ok"] else "상관 없음 — 공유 SUT 직렬화")
    else:
        iso_reason_text = "판정 없음 — generation_reasons 참조"
    if base["db"] == "postgresql":
        warnings.append("PostgreSQL — run 스키마 없이 기본 DB 를 공유(상관 범위 teardown), isolated_instance 불가")
    entry["isolation"].update({"mode": mode, "reason": iso_reason_text,
                               "supported_modes": _supported_modes(c, corr, base["iso_ok"], inj, writable, unparkable_overlap),
                               "iso_ok": base["iso_ok"], "iso_reason": base["iso_reason"], "run_schema": base["run_schema"], "db": base["db"],
                               "schema_template": base["schema_template"], "ddl_strategy": base["ddl_strategy"], "ddl": base["ddl"]})
    trig = entry["trigger"]
    trig["path"] = path
    trig["mode"] = trigger_mode(entry, adapter, c, mode, path)
    trig["overrides"] = overrides(entry, ctx, adapter, path, shared=False)
    shared_mode = mode in ("shared_correlated", "serialized")
    entry["shared_overrides"] = overrides(entry, ctx, adapter, path, shared=True) if shared_mode else []
    entry["shared_schedule_overrides"] = shared_schedules(entry, ctx, adapter, c, mode) if shared_mode else []
    entry["correlation"] = corr
    entry["coexisting"] = co
    verdict = {"shared_correlated": "partitioned", "isolated_instance": "partitioned", "serialized": "shared_scan"}.get(mode, "unknown")
    keys = [corr["column"]["name"]] if mode == "shared_correlated" and corr.get("column") else []
    ps_reason = _PS_REASONS.get(mode, "판정 없음")
    entry["parallel_safety"] = {"verdict": verdict, "partition_keys": keys, "tables": tables,
                                "reasons": [ps_reason % corr.get("reason") if "%s" in ps_reason else ps_reason], "override": None}
    entry["generation_reasons"] = list(dict.fromkeys(reasons))
    entry["generation"] = "unsupported" if entry["generation_reasons"] else "supported"
    entry["warnings"] = list(dict.fromkeys(warnings))
    return entry
