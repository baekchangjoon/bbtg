#!/usr/bin/env python3
"""F3·F5 — 비 Boot Quartz 진입점 탐지 (spec §5.1·§5.2·§7.1·§8.2·§9.1).

- F3(runtime spring): Spring 스케줄러 팩토리 빈(JavaConfig @Bean·XML <bean>) — JobDetail·Cron/Simple 트리거 팩토리 빈과 스케줄러 빈의
  설정(configLocation·quartzProperties·dataSource·schedulerName)을 읽어 quartz_props.merge_spring 으로 병합한다.
- F5(runtime plain): 순수 Java 스케줄러 팩토리(new …(파일|Properties|없음).getScheduler())와 Job·Trigger 빌더 식(2차
  detect_sched.parse_job_detail·parse_trigger 재사용) — 설정 파일은 quartz_props.read.
- 진입점은 스케줄러마다 그 스케줄러의 Job 마다 하나: name = <SCHED_NAME>/<group>.<name>, file_stem·pascal_name 도 SCHED_NAME 을 포함한다.
  스케줄러 이름이 정적이 아니면 SCHED_NAME 대신 그 스케줄러 빈 이름을 쓰고 quartz.sched_name = null + quartz_sched_ambiguous:.
- 효과·관측 대상은 4a detect_resident 의 _effects·_url_props·_target, 준비 신호는 common_lib.readiness, agent 계획은 common_lib.agent_plan.
형태 리터럴(팩토리 빈·팩토리·빌더·컨텍스트 이름)은 common_lib.forms 의 F3·F5·F2 신호에서만 읽는다(형태 lint).
같은 (SCHED_NAME, JobKey) 를 가진 진입점이 둘이면(공유 JobStore 모호성, §8.2) 두 행을 그대로 두고 둘 다 quartz_sched_ambiguous: 로 표시한다 —
--quartz 선택은 첫 행을 돌려준다(어느 쪽이든 미지원).
"""
from __future__ import annotations

import importlib.util
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import agent_plan, config_sources, cron_eval, entry_point, forms, quartz_props, readiness  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import AmbiguousMain, ResourceRoots, scan_project  # noqa: E402
from common_lib.runtime_adapters.spring import resident_closure  # noqa: E402

LAST_WARNINGS: list = []
FORMS_HANDLED = ("F3", "F5")                 # inspect-batch cli 가 forms.form_of(quartz_job, runtime) 로 이 탐지기를 고른다
WINDOW_S, MIN_EFFECTS = 30, 1                # spec §14.1: 비 Boot fixture observe.window_s = 30초
IDLE_WAIT_KEY = "org.quartz.scheduler.idleWaitTime"
IDLE_WAIT_DEFAULT_MS, IDLE_WAIT_OVERLAY_MS = 30000, 1000      # plan Task 2 "Quartz JDBC 폴링 지연"
_LIST_KEYS = ("kind", "name", "source_file", "file_stem", "trigger_kind", "sched_name", "generation", "generation_reasons")


def _load(mod_name: str, file_name: str):
    mod = sys.modules.get(mod_name)                  # cli.py 가 먼저 로드한다; 단독 import 시 여기서
    if mod is None:
        spec = importlib.util.spec_from_file_location(mod_name, Path(__file__).with_name(file_name))
        mod = importlib.util.module_from_spec(spec)
        sys.modules[mod_name] = mod
        spec.loader.exec_module(mod)
    return mod


_ds = _load("ib_detect_sched", "detect_sched.py")
_dr = _load("ib_detect_resident", "detect_resident.py")
_detect = _ds._detect
_FAR_CRON = _ds._FAR_FUTURE_QUARTZ_CRON

_F3 = forms.FORMS["F3"].signals
_SFB, _JDFB, _CTFB, _STFB = _F3["factory_beans"]
_FACTORY_KIND = {_SFB: "sfb", _JDFB: "jd", _CTFB: "ct", _STFB: "st"}
_STD = forms.signal("F5", "factory")
_BUILDERS = forms.signal("F5", "builders")
_CTX_NEW = re.compile(r"\bnew\s+(?:[\w.]+\.)?(?:%s)\s*\(" % "|".join(re.escape(c) for c in forms.signal("F2", "contexts")))

_BEAN_ANN = re.compile(r"@(?:[\w.]+\.)?Bean\b")
_BEAN_NAMED = re.compile(r"\b(?:name|value)\s*=\s*\{?\s*\"([^\"]+)\"")
_BEAN_BARE = re.compile(r"@(?:[\w.]+\.)?Bean\s*\(\s*\{?\s*\"([^\"]+)\"")
_PRIMARY = re.compile(r"@(?:[\w.]+\.)?Primary\b")
_SETTER = re.compile(r"\.\s*(set\w+)\s*\(")
_VALUE_ANN = re.compile(r'@Value\s*\(\s*"\$\{\s*([^}:\s]+)\s*(?::([^}]*))?\}"')
_VALUE_FIELD = re.compile(r'@Value\s*\(\s*"\$\{\s*([^}:\s]+)\s*(?::([^}]*))?\}"\s*\)\s*(?:(?:private|protected|public|final|static)\s+)*[\w<>\[\].]+\s+(\w+)\s*[;=]')
_PLACEHOLDER = re.compile(r"\$\{\s*([^}:\s]+)\s*(?::(.*))?\}", re.S)
_STR_LIT = re.compile(r'"((?:[^"\\]|\\.)*)"')
_NUM_LIT = re.compile(r"(\d[\d_]*)[lL]?")
_CPR = re.compile(r"new\s+(?:[\w.]+\.)?ClassPathResource\s*\(\s*\"([^\"]+)\"")
_FSR = re.compile(r"new\s+(?:[\w.]+\.)?(?:FileSystemResource|FileUrlResource|UrlResource)\s*\(")
_SETPROP = r"\b%s\s*\.\s*(?:setProperty|put)\s*\(\s*\"([^\"]+)\"\s*,\s*([^;]+?)\)\s*;"
_JDBC_LIT = re.compile(r'"jdbc:[a-z0-9]+:[^"]+"')
_XML_BEAN_EL = re.compile(r"<bean\b([^>]*?)(?:/>|>(.*?)</bean>)", re.S)
_XML_PROP_EL = re.compile(r"<property\b([^>]*?)(?:/>|>(.*?)</property>)", re.S)
_XML_ATTR = re.compile(r"([\w:-]+)\s*=\s*\"([^\"]*)\"")
_XML_REF = re.compile(r"<ref\s+bean\s*=\s*\"([^\"]+)\"")
_XML_PROPS = re.compile(r"<prop\s+key\s*=\s*\"([^\"]+)\"\s*>(.*?)</prop>", re.S)
_XML_VALUE = re.compile(r"<value>(.*?)</value>", re.S)
_PRINT = re.compile(r"(?:\bSystem\s*\.\s*(?:out|err)\s*\.\s*println|\b\w+\s*\.\s*info)\s*\(\s*\"((?:[^\"\\]|\\.)*)\"")
_PORT = re.compile(r"\bnew\s+ServerSocket\s*\(\s*(\d+)\s*[,)]|\bHttpServer\s*\.\s*create\s*\(\s*new\s+InetSocketAddress\s*\(\s*(\d+)\s*\)")
_QUARTZ_PROPS_SYS = re.compile(r"System\s*\.\s*setProperty\s*\(\s*\"org\.quartz\.properties\"")
_STATIC_CALL = re.compile(r"\b([A-Z]\w*)\s*\.\s*(\w+)\s*\(")
_DB_ROLES = ("db_url", "db_user", "db_password")


FIXED_NOW_ENV = "BBTG_FIXED_NOW"                     # 4d Task 23: 하네스·골든 실행용 결정적 시계 (ISO-8601, 예: 2026-01-01T12:00:00Z)


def _now() -> datetime:
    """현재 UTC 시각. `BBTG_FIXED_NOW` 가 있으면 그 값(테스트·골든 결정성 — 벽시계가 cron guard 창에 들면 판정이 흔들린다).
    형식이 틀리면 조용히 벽시계로 돌아가지 않고 ValueError 로 알린다."""
    raw = os.environ.get(FIXED_NOW_ENV, "").strip()
    if not raw:
        return datetime.now(timezone.utc)
    try:
        fixed = datetime.fromisoformat(raw[:-1] + "+00:00" if raw.endswith("Z") else raw)
    except ValueError:
        raise ValueError("%s=%r is not an ISO-8601 timestamp (e.g. 2026-01-01T12:00:00Z)" % (FIXED_NOW_ENV, raw)) from None
    return fixed.replace(tzinfo=timezone.utc) if fixed.tzinfo is None else fixed.astimezone(timezone.utc)


# ─── Java 식 평가 (ctx = {cls, m, subst: {파라미터: (인자 원문, 호출자 ctx)}}) ───

def _follow(text: str, ctx: dict):
    t = (text or "").strip()
    for _ in range(6):
        if re.fullmatch(r"\w+", t) and t in ctx.get("subst", {}):
            t, ctx = ctx["subst"][t]
            t = t.strip()
        else:
            break
    return t, ctx


def _placeholder_spec(s: str) -> dict:
    ph = _PLACEHOLDER.fullmatch((s or "").strip())
    return {"property": ph.group(1).strip(), "default": ph.group(2)} if ph else {"literal": s}


def _param(ctx: dict, name: str):
    m = ctx.get("m")
    return next((p for p in (m or {}).get("params") or [] if p["name"] == name), None)


def _str_spec(text: str, ctx: dict) -> dict:
    """문자열 인자 → {"literal": v} | {"property": k, "default": d} | {"dynamic": 식}."""
    t, ctx = _follow(text, ctx)
    lit = _STR_LIT.fullmatch(t)
    if lit:
        return _placeholder_spec(lit.group(1))
    if re.fullmatch(r"\w+", t):
        p = _param(ctx, t)
        if p is not None:
            vm = _VALUE_ANN.search(" ".join(p["annotations"]))
            return {"property": vm.group(1), "default": vm.group(2)} if vm else {"dynamic": t}
        src = ctx["cls"].src
        for key, default, var in _VALUE_FIELD.findall(src):
            if var == t:
                return {"property": key, "default": default or None}
        const = re.search(r"static\s+final\s+String\s+%s\s*=\s*\"((?:[^\"\\]|\\.)*)\"\s*;" % re.escape(t), src)
        if const:
            return {"literal": const.group(1)}
        local = re.search(r"\b%s\s*=\s*\"((?:[^\"\\]|\\.)*)\"\s*;" % re.escape(t), (ctx.get("m") or {}).get("body") or "")
        if local:
            return {"literal": local.group(1)}
    return {"dynamic": t}


def _num_spec(text: str, ctx: dict) -> dict:
    t, ctx = _follow(text, ctx)
    n = _NUM_LIT.fullmatch(t)
    return {"literal": int(n.group(1).replace("_", ""))} if n else _str_spec(t, ctx)


def _class_simple(text: str, ctx: dict):
    t, _ctx = _follow(text, ctx)
    m = re.fullmatch(r"([\w.]+)\s*\.\s*class", t)
    return m.group(1) if m else None


def _resource_spec(text: str, ctx: dict) -> dict:
    """configLocation 인자 → {"classpath": rel} | {"file": path} | {"dynamic": 식}."""
    t, ctx = _follow(text, ctx)
    cpr = _CPR.search(t)
    if cpr:
        return {"classpath": cpr.group(1).lstrip("/")}
    if _FSR.search(t):
        return {"file": t}
    spec = _str_spec(t, ctx)
    return _location_spec(spec["literal"]) if "literal" in spec else {"dynamic": t}


def _location_spec(loc: str) -> dict:
    loc = (loc or "").strip()
    if loc.startswith("file:"):
        return {"file": loc[len("file:"):]}
    for prefix in ("classpath*:", "classpath:"):
        if loc.startswith(prefix):
            return {"classpath": loc[len(prefix):].lstrip("/")}
    return {"classpath": loc.lstrip("/")} if loc else {"dynamic": loc}


def _setters(body: str) -> list:
    """본문의 .setX(인자…) 호출 → [(setter, [인자 원문])] (소스 순서)."""
    masked = _ds._mask(body or "")
    out = []
    for m in _SETTER.finditer(masked):
        open_i = m.end() - 1
        close = _ds._match(masked, open_i, "(", ")")
        args = _ds._split_top(body[open_i + 1:close], masked[open_i + 1:close])
        out.append((m.group(1), [a.strip() for a in args if a.strip()]))
    return out


def _call_args(body: str, masked: str, open_i: int) -> list:
    close = _ds._match(masked, open_i, "(", ")")
    return [a.strip() for a in _ds._split_top(body[open_i + 1:close], masked[open_i + 1:close]) if a.strip()]


# ─── F3: Spring 팩토리 빈 ───

def _ret_simple(m: dict) -> str:
    return re.sub(r"<.*>", "", (m.get("ret") or "")).strip().split(".")[-1]


def _bean_kind(cls, m) -> str:
    ret = _ret_simple(m)
    if ret in _FACTORY_KIND:
        return _FACTORY_KIND[ret]
    for name, kind in _FACTORY_KIND.items():
        if re.search(r"\bnew\s+(?:[\w.]+\.)?%s\s*\(" % re.escape(name), m["body"]):
            return kind
    if re.search(r"\bDataSource\b", ret or "") or re.search(r"\bnew\s+(?:[\w.]+\.)?\w*DataSource\s*\(", m["body"]):
        return "ds"
    helper = re.match(r"\s*return\s+(\w+)\s*\(", _ds._mask(m["body"]))
    hm = cls.method(helper.group(1)) if helper else None
    if hm is not None and hm is not m:
        return _FACTORY_KIND.get(_ret_simple(hm), "other")
    return "other"


def _bean_name(m) -> str:
    for a in m["annotations"]:
        if _BEAN_ANN.match(a):
            named = _BEAN_NAMED.search(a) or _BEAN_BARE.match(a)
            if named:
                return named.group(1)
    return m["name"]


def _java_setters(cls, m) -> list:
    """[(setter, [인자], ctx)] — `return helper(…)` 본문이면 helper 본문을 파라미터 치환과 함께 펼친다."""
    ctx = {"cls": cls, "m": m, "subst": {}}
    out = [(s, args, ctx) for s, args in _setters(m["body"])]
    masked = _ds._mask(m["body"])
    helper = re.match(r"\s*return\s+(\w+)\s*\(", masked)
    hm = cls.method(helper.group(1)) if helper else None
    if hm is not None and hm is not m:
        args = _call_args(m["body"], masked, helper.end() - 1)
        hctx = {"cls": cls, "m": hm, "subst": {p["name"]: (a, ctx) for p, a in zip(hm["params"], args)}}
        out += [(s, a, hctx) for s, a in _setters(hm["body"])]
    return out


def _xml_props(body: str) -> dict:
    out = {}
    for attrs, inner in _XML_PROP_EL.findall(body or ""):
        a = dict(_XML_ATTR.findall(attrs))
        name = a.get("name")
        if not name:
            continue
        if "value" in a:
            out[name] = {"value": a["value"]}
        elif "ref" in a:
            out[name] = {"refs": [a["ref"]]}
        elif _XML_PROPS.search(inner or ""):
            out[name] = {"props": {k: v.strip() for k, v in _XML_PROPS.findall(inner)}}
        elif _XML_REF.search(inner or ""):
            out[name] = {"refs": _XML_REF.findall(inner)}
        elif _XML_VALUE.search(inner or ""):
            out[name] = {"value": _XML_VALUE.search(inner).group(1).strip()}
    return out


class _Beans:
    """F3 빈 레지스트리: JavaConfig @Bean 메서드와 XML <bean>."""

    def __init__(self, app):
        self.app, self.by_name, self.method_bean = app, {}, {}
        for cls in app.classes:
            for m in cls.methods:
                if not any(_BEAN_ANN.match(a) for a in m["annotations"]):
                    continue
                name = _bean_name(m)
                self.method_bean[(cls.fqn, m["name"])] = name
                self.by_name.setdefault(name, {"name": name, "kind": _bean_kind(cls, m), "cls": cls, "m": m, "xml": None,
                                               "setters": _java_setters(cls, m), "source_file": str(cls.path), "order": len(self.by_name)})
        res = app.res
        pkg = _F3["quartz_pkg"] + "."
        for rel, text in sorted(app.project.xml.items()):
            for attrs, body in _XML_BEAN_EL.findall(text):
                a = dict(_XML_ATTR.findall(attrs))
                name, klass = a.get("id") or a.get("name"), a.get("class") or ""
                if not name:
                    continue
                simple = klass.rsplit(".", 1)[-1]
                if klass.startswith(pkg) and simple in _FACTORY_KIND:
                    kind = _FACTORY_KIND[simple]
                elif "DataSource" in simple:
                    kind = "ds"
                else:
                    kind = "other"
                self.by_name.setdefault(name, {"name": name, "kind": kind, "cls": None, "m": None, "xml": rel, "xml_class": klass,
                                               "props": _xml_props(body), "source_file": str(res / rel), "order": len(self.by_name)})

    def of_kind(self, kind: str) -> list:
        return sorted((b for b in self.by_name.values() if b["kind"] == kind), key=lambda b: b["order"])

    # ── 빈 속성 접근 (Java setter 와 XML property 공통) ──
    @staticmethod
    def _prop_name(setter: str) -> str:
        return setter[3].lower() + setter[4:]

    def calls(self, bean: dict, setter: str) -> list:
        return [(args, ctx) for s, args, ctx in bean.get("setters") or [] if s == setter]

    def has(self, bean: dict, setter: str) -> bool:
        return bool(self.calls(bean, setter)) if bean["xml"] is None else self._prop_name(setter) in bean["props"]

    def str_spec(self, bean: dict, setter: str):
        if bean["xml"] is None:
            calls = self.calls(bean, setter)
            return _str_spec(calls[-1][0][0], calls[-1][1]) if calls and calls[-1][0] else None
        p = bean["props"].get(self._prop_name(setter))
        if p is None:
            return None
        return _placeholder_spec(p["value"]) if "value" in p else {"dynamic": "ref " + ",".join(p.get("refs") or [])}

    def num_spec(self, bean: dict, setter: str):
        if bean["xml"] is None:
            calls = self.calls(bean, setter)
            return _num_spec(calls[-1][0][0], calls[-1][1]) if calls and calls[-1][0] else None
        spec = self.str_spec(bean, setter)
        if spec and "literal" in spec and re.fullmatch(r"\d+", spec["literal"].strip()):
            return {"literal": int(spec["literal"].strip())}
        return spec

    def refs(self, bean: dict, setter: str) -> list:
        if bean["xml"] is not None:
            p = bean["props"].get(self._prop_name(setter)) or {}
            return [r for r in p.get("refs") or []]
        out = []
        for args, ctx in self.calls(bean, setter):
            out += [self.ref(a, ctx) for a in args]
        return out

    def ref(self, text: str, ctx: dict, depth: int = 0):
        """빈 참조 식 → 빈 이름 또는 None. x().getObject()·x()·파라미터(이름 = 빈 이름, 아니면 타입이 유일한 빈)·치환."""
        t, ctx = _follow(text, ctx)
        if depth > 4:
            return None
        g = re.fullmatch(r"(.+?)\s*\.\s*getObject\s*\(\s*\)", t, re.S)
        if g:
            return self.ref(g.group(1), ctx, depth + 1)
        c = re.fullmatch(r"(?:this\s*\.\s*)?(\w+)\s*\((.*)\)", t, re.S)
        if c:
            return self.method_bean.get((ctx["cls"].fqn, c.group(1)))
        if re.fullmatch(r"\w+", t):
            if t in self.by_name:
                return t
            local = re.search(r"\b%s\s*=\s*([^;]+);" % re.escape(t), (ctx.get("m") or {}).get("body") or "")
            if local:
                return self.ref(local.group(1), ctx, depth + 1)
        return None

    def class_fqn(self, bean: dict):
        if bean["xml"] is not None:
            v = (bean["props"].get("jobClass") or {}).get("value")
            return v.strip() if v else None
        calls = self.calls(bean, "setJobClass")
        simple = _class_simple(calls[-1][0][0], calls[-1][1]) if calls and calls[-1][0] else None
        if not simple:
            return None
        return _detect._resolve_type(simple.split(".")[-1], bean["cls"].jc, self.app.src_root) if "." not in simple else simple

    def resource(self, bean: dict, setter: str):
        if bean["xml"] is not None:
            p = bean["props"].get(self._prop_name(setter))
            return _location_spec(p["value"]) if p and "value" in p else ({"dynamic": "ref"} if p else None)
        calls = self.calls(bean, setter)
        return _resource_spec(calls[-1][0][0], calls[-1][1]) if calls and calls[-1][0] else None

    def quartz_properties(self, bean: dict):
        """setQuartzProperties → ({리터럴 키: 값}, 파일|None, [동적 키/사유], localOverride). 파일은 PropertiesFactoryBean 의 setLocation."""
        if bean["xml"] is not None:
            p = bean["props"].get("quartzProperties")
            if not p:
                return {}, None, [], False
            if "props" in p:
                return dict(p["props"]), None, [], False
            return {}, None, ["quartzProperties %s" % ",".join(p.get("refs") or ["?"])], False
        calls = self.calls(bean, "setQuartzProperties")
        if not calls or not calls[-1][0]:
            return {}, None, [], False
        text, ctx = _follow(calls[-1][0][0], calls[-1][1])
        target = self.ref(text, ctx)
        tb = self.by_name.get(target) if target else None
        if tb is not None and tb.get("m") is not None:              # PropertiesFactoryBean 빈 — setLocation(classpath) + setProperty
            body, var = tb["m"]["body"], r"\w+"
            cpr = re.search(r"\.\s*setLocations?\s*\(\s*" + _CPR.pattern, body)
            values, dyn = self._set_props(body, var, tb["cls"], tb["m"])
            local_override = bool(re.search(r"\.\s*setLocalOverride\s*\(\s*true\s*\)", body))
            return values, (cpr.group(1).lstrip("/") if cpr else None), dyn, local_override
        if re.fullmatch(r"\w+", text):
            values, dyn = self._set_props((ctx.get("m") or {}).get("body") or "", re.escape(text), ctx["cls"], ctx.get("m"))
            return values, None, dyn, False
        return {}, None, ["quartzProperties %s" % text], False

    @staticmethod
    def _set_props(body: str, var: str, cls, m):
        values, dyn = {}, []
        for key, raw in re.findall(_SETPROP % var, body):
            spec = _str_spec(raw, {"cls": cls, "m": m, "subst": {}})
            if "literal" in spec:
                values[key] = spec["literal"]
            else:
                dyn.append(key)
        return values, dyn


def _f3_schedulers(app) -> list:
    beans = _Beans(app)
    app.beans = beans
    scheds = []
    for sfb in beans.of_kind("sfb"):
        reasons, warnings = [], []
        cfg_spec = beans.resource(sfb, "setConfigLocation")
        cfg_values, config_file = None, None
        if cfg_spec is not None:
            if "classpath" in cfg_spec:
                path = app.res / cfg_spec["classpath"]
                if path.is_file():
                    config_file, cfg_values = cfg_spec["classpath"], config_sources.read_properties(path)
                else:
                    reasons.append("config_source_dynamic: Quartz configLocation %s not found on the classpath" % cfg_spec["classpath"])
            elif "file" in cfg_spec:
                reasons.append("config_source_dynamic: file system config %s" % cfg_spec["file"])
            else:
                reasons.append("config_source_dynamic: Quartz configLocation not static (%s)" % cfg_spec["dynamic"])
        qlit, qfile, qdyn, q_local = beans.quartz_properties(sfb)
        # Spring 병합: configLocation 파일 < quartzProperties. PropertiesFactoryBean 은 파일이 로컬 값을 이긴다(localOverride=true 면 반대).
        key_files = {k: config_file for k in (cfg_values or {})} if config_file else {}
        if qfile:
            path = app.res / qfile
            file_values = config_sources.read_properties(path) if path.is_file() else {}
            qprops = dict(file_values, **qlit) if q_local else dict(qlit, **file_values)
            file_keys = (set(file_values) - set(qlit)) if q_local else set(file_values)
            key_files.update({k: qfile for k in file_keys})
            config_file = config_file or qfile
        else:
            qprops, file_keys = dict(qlit), set()
        literal_keys = set(qprops) - file_keys
        for k in literal_keys:
            key_files.pop(k, None)
        for key in qdyn:
            reasons.append("config_source_dynamic: Quartz property %s not static" % key)
        has_ds = beans.has(sfb, "setDataSource")
        ds_refs = beans.refs(sfb, "setDataSource") if has_ds else []
        name_spec = beans.str_spec(sfb, "setSchedulerName")
        sched_literal, dynamic_expr = None, None
        if name_spec is not None:
            if "literal" in name_spec:
                sched_literal = name_spec["literal"]
            elif "property" in name_spec:
                info = config_sources.resolve(app.index, name_spec["property"], app.all_origins)
                value = info["value"] if info and info.get("value") else name_spec.get("default")
                if value:
                    sched_literal = value
                else:
                    dynamic_expr = "${%s}" % name_spec["property"]
            else:
                dynamic_expr = name_spec["dynamic"]
        merged = quartz_props.merge_spring(cfg_values, qprops, has_ds, sched_literal, sfb["name"])
        jobs = []
        for jd_name in beans.refs(sfb, "setJobDetails"):
            if jd_name and jd_name not in jobs:
                jobs.append(jd_name)
        triggers = []
        for tname in beans.refs(sfb, "setTriggers"):
            tb = beans.by_name.get(tname) if tname else None
            if tb is None or tb["kind"] not in ("ct", "st"):
                warnings.append("scheduler %s: trigger reference not resolved (%s)" % (sfb["name"], tname))
                continue
            jd = (beans.refs(tb, "setJobDetail") or [None])[0]
            triggers.append((tb, jd))
            if jd and jd not in jobs:
                jobs.append(jd)
        sched = {"form": "F3", "bean": sfb["name"], "merged": merged, "sched_name": None if dynamic_expr else merged["sched_name"],
                 "sched_name_source": None if dynamic_expr else merged["sched_name_source"], "dynamic_name": dynamic_expr,
                 "config_file": config_file, "config_values": dict(cfg_values or {}, **qprops), "key_files": key_files, "literal_keys": literal_keys,
                 "quartz_props": qprops, "has_ds": has_ds, "ds_ref": ds_refs[0] if ds_refs else None, "reasons": reasons, "warnings": warnings,
                 "source_file": sfb["source_file"], "config_class": sfb["cls"].fqn if sfb["cls"] is not None else None, "xml": sfb["xml"],
                 "site": None, "jobs": []}
        for jd_name in jobs:
            jd = beans.by_name.get(jd_name)
            if jd is None or jd["kind"] != "jd":
                warnings.append("scheduler %s: job detail reference not resolved (%s)" % (sfb["name"], jd_name))
                continue
            sched["jobs"].append(_f3_job(app, beans, sched, jd, [tb for tb, j in triggers if j == jd_name]))
        scheds.append(sched)
    return scheds


def _f3_job(app, beans, sched, jd, trigger_beans) -> dict:
    reasons = []
    name_spec, group_spec = beans.str_spec(jd, "setName"), beans.str_spec(jd, "setGroup")
    name = name_spec["literal"] if name_spec and "literal" in name_spec else jd["name"]
    group = group_spec["literal"] if group_spec and "literal" in group_spec else "DEFAULT"
    if (name_spec and "literal" not in name_spec) or (group_spec and "literal" not in group_spec):
        reasons.append("trigger_unavailable: job detail %s name/group not static" % jd["name"])
    trig = _f3_trigger(beans, trigger_beans[0]) if trigger_beans else None
    if len(trigger_beans) > 1:
        sched["warnings"].append("Job %s.%s 에 트리거 빈 %d개 — 첫 트리거만 기록" % (group, name, len(trigger_beans)))
    job_class = beans.class_fqn(jd)
    ctx_cls = jd["cls"]
    return {"sched": sched, "group": group, "name": name, "job_key": "%s.%s" % (group, name), "job_class": job_class,
            "ctx_cls": ctx_cls, "trigger": trig, "reasons": reasons, "post_start": False, "source_file": jd["source_file"]}


def _f3_trigger(beans, tb) -> dict:
    name_spec, group_spec = beans.str_spec(tb, "setName"), beans.str_spec(tb, "setGroup")
    name = name_spec["literal"] if name_spec and "literal" in name_spec else tb["name"]
    group = group_spec["literal"] if group_spec and "literal" in group_spec else "DEFAULT"
    info = {"key": "%s.%s" % (group, name), "type": "cron" if tb["kind"] == "ct" else "simple", "cron": None, "cron_property": None,
            "default": None, "start_delay": None, "start_delay_property": None}
    if tb["kind"] == "ct":
        spec = beans.str_spec(tb, "setCronExpression")
        if spec is None or "dynamic" in spec:
            info["cron"] = "unknown"
        elif "property" in spec:
            info.update({"cron": "${%s}" % spec["property"], "cron_property": spec["property"], "default": spec.get("default")})
        else:
            info["cron"] = spec["literal"]
    else:
        spec = beans.num_spec(tb, "setStartDelay")
        if spec is None:
            info["start_delay"] = {"literal_ms": 0}
        elif "literal" in spec:
            info["start_delay"] = {"literal_ms": spec["literal"]}
        elif "property" in spec:
            info["start_delay"] = {"property": spec["property"], "default": spec.get("default")}
            info["start_delay_property"] = spec["property"]
        else:
            info["start_delay"] = {"dynamic": spec.get("dynamic")}
    return info


# ─── F5: 순수 Java 스케줄러 팩토리 ───

def _statement(body: str, masked: str, pos: int):
    """pos 를 포함하는 문장의 (시작, 끝) — 앞쪽 `;`·`{`·`}` 다음부터 깊이 0 의 `;` 까지."""
    start = max(masked.rfind(";", 0, pos), masked.rfind("{", 0, pos), masked.rfind("}", 0, pos)) + 1
    depth, i = 0, pos
    while i < len(masked):
        ch = masked[i]
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth < 0:
                break
        elif ch == ";" and depth == 0:
            break
        i += 1
    return start, i


def _assigned(var: str, body: str, masked: str):
    m = re.search(r"(?<![\w.])%s\s*=(?!=)" % re.escape(var), masked)
    if not m:
        return None
    _s, end = _statement(body, masked, m.end())
    return body[m.end():end].strip()


def _expr_of(arg: str, body: str, masked: str) -> str:
    a = arg.strip()
    return (_assigned(a, body, masked) or a) if re.fullmatch(r"\w+", a) else a


def _f5_factory(app, cls, m, rhs: str, body: str, masked: str):
    """getScheduler 식 → (설정 파일 rel|None, 이유|None). None 파일 + 이유 None = 번들 기본."""
    std = re.escape(_STD)
    if re.search(r"\b%s\s*\.\s*getDefaultScheduler\s*\(" % std, rhs):
        args = ""
    else:
        new = re.search(r"\bnew\s+(?:[\w.]+\.)?%s\s*\((.*?)\)\s*\.\s*getScheduler" % std, rhs, re.S)
        if new:
            args = new.group(1).strip()
        else:
            var = re.match(r"\s*(\w+)\s*\.\s*getScheduler", rhs)
            init = _assigned(var.group(1), body, masked) if var else None
            fm = re.search(r"\bnew\s+(?:[\w.]+\.)?%s\s*\((.*)\)\s*$" % std, init or "", re.S)
            if not fm:
                return None, "config_source_dynamic: Quartz scheduler factory not resolved statically (%s)" % rhs.strip()
            args = fm.group(1).strip()
    if not args:
        return ("quartz.properties" if (app.res / "quartz.properties").is_file() else None), None
    lit = _STR_LIT.fullmatch(args)
    if lit:
        rel = lit.group(1).lstrip("/")
        return (rel, None) if (app.res / rel).is_file() else (None, "config_source_dynamic: Quartz config %s not found on the classpath" % rel)
    if re.fullmatch(r"\w+", args):
        rel = config_sources._props_file(args, [body, cls.src])
        if rel and (app.res / rel).is_file():
            return rel, None
    return None, "config_source_dynamic: Quartz properties not loaded from a classpath file (%s)" % args


def _f5_schedulers(app) -> list:
    scheds = []
    dyn_sys = any(_QUARTZ_PROPS_SYS.search(t) for t in app.project.classes.values())
    for cls in app.classes:
        values = {var: (prop, default) for prop, default, var in _ds._VALUE_FIELD.findall(cls.src)}
        for m in cls.methods:
            body = m["body"]
            if _STD not in body:
                continue
            masked = _ds._mask(body)
            for g in re.finditer(r"\.\s*(?:getScheduler|getDefaultScheduler)\s*\(", masked):
                s, e = _statement(body, masked, g.start())
                stmt = body[s:e]
                am = re.match(r"\s*(?:[\w.<>\[\]]+\s+)?(\w+)\s*=\s*(.*)$", stmt, re.S)
                if not am:
                    continue
                var, rhs = am.group(1), am.group(2)
                rel, why = _f5_factory(app, cls, m, rhs, body, masked)
                merged = quartz_props.read(app.res / rel if rel else None)
                reasons = [why] if why else []
                if dyn_sys:
                    reasons.append("config_source_dynamic: system property org.quartz.properties set in code")
                sched = {"form": "F5", "bean": var, "merged": merged, "sched_name": merged["sched_name"], "sched_name_source": merged["sched_name_source"],
                         "dynamic_name": None, "config_file": rel, "config_values": config_sources.read_properties(app.res / rel) if rel else {},
                         "key_files": {k: rel for k in (config_sources.read_properties(app.res / rel) if rel else {})}, "literal_keys": set(),
                         "quartz_props": {}, "has_ds": False, "ds_ref": None, "reasons": reasons, "warnings": [], "source_file": str(cls.path),
                         "config_class": None, "xml": None, "site": {"class": cls.fqn, "method": m["name"]}, "jobs": []}
                calls = list(re.finditer(r"(?<![\w.])%s\s*\.\s*(scheduleJob|addJob|start)\s*\(" % re.escape(var), masked))
                starts = [c.start() for c in calls if c.group(1) == "start"]
                added = {}
                for c in calls:
                    if c.group(1) == "start":
                        continue
                    args = _call_args(body, masked, c.end() - 1)
                    if c.group(1) == "addJob" and args:
                        detail = _ds.parse_job_detail(_expr_of(args[0], body, masked))
                        if detail:
                            added[(detail["group"], detail["name"])] = detail
                        continue
                    if len(args) >= 2:
                        detail = _ds.parse_job_detail(_expr_of(args[0], body, masked))
                        trig_text = _expr_of(args[1], body, masked)
                    elif args:
                        trig_text, detail = _expr_of(args[0], body, masked), None
                        fj = _ds.parse_trigger(trig_text, values, m["params"], cls.src, None)["for_job"]
                        if fj[1]:
                            g_, _d, n_ = fj[1].partition(".")
                            detail = added.get((g_, n_))
                    else:
                        continue
                    if detail is None:
                        sched["warnings"].append("scheduler %s: job detail of scheduleJob not resolved statically" % var)
                        continue
                    sched["jobs"].append(_f5_job(app, sched, cls, m, detail, trig_text, values, any(p < c.start() for p in starts)))
                for (g_, n_), detail in added.items():
                    if not any(j["group"] == g_ and j["name"] == n_ for j in sched["jobs"]):
                        sched["jobs"].append(_f5_job(app, sched, cls, m, detail, None, values, False))
                scheds.append(sched)
    return scheds


def _f5_job(app, sched, cls, m, detail, trig_text, values, post_start) -> dict:
    reasons = []
    if detail["name"] is None:
        reasons.append("trigger_unavailable: job identity not static (%s without withIdentity)" % _BUILDERS[0])
    name = detail["name"] or "?"
    trig = None
    if trig_text:
        info = _ds.parse_trigger(trig_text, values, m["params"], cls.src, None)
        trig = {"key": info["key"], "type": info["kind"], "cron": info["cron"], "cron_property": info["cron_property"], "default": info["default"],
                "start_delay": None, "start_delay_property": None, "cron_source": None}
        if info["kind"] == "cron" and info["cron"] == "unknown" and info.get("cron_arg"):
            traced = config_sources.trace_java_expr(m["body"], cls.src, info["cron_arg"])
            if traced and traced["kind"] == "source":
                trig.update({"cron": "${%s}" % traced["key"], "cron_property": traced["key"], "default": traced.get("default"), "cron_source": traced["source"]})
            elif traced and traced["kind"] == "literal" and "value" in traced:
                trig["cron"] = traced["value"]
        if info["kind"] == "simple":
            trig["start_delay"] = {"literal_ms": 0}
        if trig["key"] is None:
            reasons.append("trigger_unavailable: trigger identity not static (%s without withIdentity)" % _BUILDERS[1])
    simple = detail["job_class_simple"]
    job_class = _detect._resolve_type(simple, cls.jc, app.src_root)
    return {"sched": sched, "group": detail["group"], "name": name, "job_key": "%s.%s" % (detail["group"], name), "job_class": job_class,
            "ctx_cls": cls, "trigger": trig, "reasons": reasons, "post_start": post_start, "source_file": str(cls.path)}


# ─── 앱 컨텍스트 ───

class _App:
    def __init__(self, root, src_root, parser, runtime: str, build: str, proj=None):
        self.root, self.src_root, self.runtime, self.build = Path(root), Path(src_root), runtime, build or ""
        self.project = proj if proj is not None else scan_project(self.root)
        # 리소스 루트: 레이아웃으로 스캔한 Project 는 그 루트들(`res / rel` = rel 이 처음 있는 루트, 4d §5.6), 아니면 src/main/resources (바이트 불변)
        self.res = ResourceRoots(self.project.resource_roots) if proj is not None and getattr(proj, "resource_roots", ()) else self.root / "src" / "main" / "resources"
        self.classes = _ds._index(self.src_root, parser)
        self.by_fqn = {c.fqn: c for c in self.classes}
        self.adapter = (registry.by_runtime(runtime) or registry.by_runtime("plain"))()
        self.index = config_sources.scan(self.project)
        self.local_files = set(config_sources.local_override(self.project))
        self.all_origins = config_sources.all_origins(self.index) | {str(f) for f in self.project.files.values()} | {"xml:" + x for x in self.project.xml}
        self.beans = None
        code = forms.form_of({"kind": "quartz_job"}, runtime)
        self.form = code
        scheds = _f3_schedulers(self) if code == "F3" else (_f5_schedulers(self) if code == "F5" else [])
        self.scheds = scheds
        self.jobs = []
        for s in scheds:
            LAST_WARNINGS.extend(s["warnings"])
            for j in s["jobs"]:
                j["display"] = s["sched_name"] if s["sched_name"] is not None else s["bean"]
                j["entry_name"] = "%s/%s" % (j["display"], j["job_key"])
                self.jobs.append(j)
        self._ambiguity()
        counts = {}
        for j in self.jobs:
            counts[j["entry_name"]] = counts.get(j["entry_name"], 0) + 1
        for j in self.jobs:
            if counts[j["entry_name"]] > 1 and not any(r.startswith("quartz_sched_ambiguous:") for r in j["reasons"]):
                j["reasons"].append("quartz_sched_ambiguous: %d schedulers resolve to entry %s (same SCHED_NAME and JobKey)" % (counts[j["entry_name"]], j["entry_name"]))

    def _ds_identity(self, sched):
        if sched["merged"]["job_store"] != "jdbc":
            return None
        if sched["has_ds"]:
            return ("bean", sched["ds_ref"] or "?")
        ds = sched["merged"].get("datasource") or {}
        return ("quartz", ds.get("url") or ds.get("url_key") or "?")

    def _ambiguity(self):
        """spec §8.2: JDBC 스케줄러 둘 이상이 같은 DataSource·tablePrefix·SCHED_NAME 을 쓰고 대상 JobKey 가 겹치면 quartz_sched_ambiguous:."""
        groups = {}
        for s in self.scheds:
            ident = self._ds_identity(s)
            if ident is not None and s["sched_name"] is not None:
                groups.setdefault((ident, s["merged"]["table_prefix"], s["sched_name"]), []).append(s)
        for (_ident, prefix, name), members in groups.items():
            if len(members) < 2:
                continue
            for job in [j for s in members for j in s["jobs"]]:
                owners = [s["bean"] for s in members if any(o["job_key"] == job["job_key"] for o in s["jobs"])]
                if len(owners) > 1:
                    job["reasons"].append("quartz_sched_ambiguous: schedulers %s share SCHED_NAME %s, datasource and table prefix %s with job %s"
                                          % (", ".join(owners), name, prefix, job["job_key"]))


# ─── 진입점 조립 ───

def _job_texts(app, job_cls, start_m) -> list:
    """Job 본문 + 같은 클래스 호출(깊이 우선, 3단계까지) + 정적 호출 대상 클래스의 메서드 + 필드 협력 객체 (4a §6.3 규칙의 확장)."""
    out, seen = [], set()

    def visit(cls, m, depth):
        key = (cls.fqn, m["name"])
        if key in seen:
            return
        seen.add(key)
        out.append((cls, m["body"]))
        if depth >= 3:
            return
        for callee in _dr._same_class_calls(m["body"], cls, None):
            visit(cls, callee, depth + 1)
        for simple, called in dict.fromkeys(_STATIC_CALL.findall(_ds._mask(m["body"]))):
            target = app.by_fqn.get(_detect._resolve_type(simple, cls.jc, app.src_root) or "")
            mm = target.method(called) if target is not None and target is not cls else None
            if mm is not None:
                visit(target, mm, depth + 1)

    visit(job_cls, start_m, 0)
    extra = []
    for c, text in list(out):
        for tc, tt in _dr._scope_texts(text, c, app.classes, app.src_root):
            if tc is not c and (tc.fqn, tt) not in {(x.fqn, y) for x, y in out + extra}:
                extra.append((tc, tt))
    return out + extra


def _job_class(app, job):
    fqn = job["job_class"]
    return app.by_fqn.get(fqn or "") or next((c for c in app.classes if fqn and c.name == fqn.split(".")[-1]), None)


def _start(job_cls, warnings: list, fqn):
    if job_cls is None:
        warnings.append("Job 클래스 %s 의 소스를 찾지 못함 — start_method 추정" % fqn)
        return "Job", "execute", None
    if job_cls.extends == "QuartzJobBean" or job_cls.method("executeInternal"):
        return "QuartzJobBean", "executeInternal", job_cls.method("executeInternal")
    if not job_cls.method("execute"):
        warnings.append("Job 클래스 %s 에서 execute/executeInternal 을 찾지 못함" % job_cls.fqn)
    return "Job", "execute", job_cls.method("execute")


def _effects(app, job):
    job_cls = _job_class(app, job)
    _kind, method, start_m = _start(job_cls, [], job["job_class"])
    if job_cls is None or start_m is None:
        return {"order": [], "kinds": {}, "predicate": {}, "ts": {}, "db_calls": False}, [], []
    texts = _job_texts(app, job_cls, start_m)
    return _dr._effects(texts, app.src_root), _dr._url_props(texts), texts


def _schedule_key(job):
    t = job["trigger"] or {}
    return t.get("cron_property") or t.get("start_delay_property")


def _source(app, key: str, origins, sched):
    info = config_sources.resolve(app.index, key, origins)
    if info is not None:
        return info["source"]
    rel = (sched.get("key_files") or {}).get(key)
    if rel:
        return {"kind": "classpath_file", "file": rel}
    return None


CRON_NEEDS_FILE = "cron_needs_classpath_file"


def _override(app, key: str, role: str, origins, sched, cron: bool = False):
    """{key, source, via, role[, via_reason]} 또는 None(출처 없음). cron=True(크론 값 — 공백이 있어 JAVA_TOOL_OPTIONS -D 로 못 보낸다,
    Task 12 Ruling): classpath 파일 출처면 overlay_file(via_reason cron_value), 시스템 프로퍼티·env 뿐이면 via None + via_reason cron_needs_classpath_file."""
    src = _source(app, key, origins, sched)
    if src is None:
        return None
    o = {"key": key, "source": src, "via": config_sources.checked_via(app.adapter, src, key), "role": role}
    if src.get("file") and src["file"] in app.local_files:          # spec §8.3: local override 파일의 키는 -D 가 진다 → overlay
        o["via"], o["via_reason"] = "overlay_file", "local_override"
    elif cron and src.get("file"):
        o["via"], o["via_reason"] = "overlay_file", "cron_value"
    elif cron:
        o["via"], o["via_reason"] = None, CRON_NEEDS_FILE
    return o


def _keys_component(keys, literal: bool, label: str, bean=None) -> dict:
    comp = {"url_key": None, "user_key": None, "password_key": None, "literal_url": literal}
    for key in keys:
        role = config_sources.role_of(key)
        slot = {"db_url": "url_key", "db_user": "user_key", "db_password": "password_key"}.get(role)
        if slot and comp[slot] is None:
            comp[slot] = key
    if bean:
        comp["bean"] = bean
    comp["label"] = label
    return comp


def _ds_bean_component(app, name: str, label: str):
    b = app.beans.by_name.get(name) if app.beans else None
    if b is None:
        return {"url_key": None, "user_key": None, "password_key": None, "literal_url": False, "bean": name, "label": label}
    if b["xml"] is not None:
        values = [p.get("value") or "" for p in b["props"].values()]
        keys = [k for v in values for k, _d in config_sources._VALUE_KEY.findall(v)]
        return _keys_component(keys, any(v.strip().startswith("jdbc:") for v in values), label, name)
    m, cls = b["m"], b["cls"]
    texts = [" ".join(m["annotations"]), " ".join(" ".join(p["annotations"]) for p in m["params"]), m["body"]]
    keys = config_sources.keys_used(texts)
    for key, _default, var in _VALUE_FIELD.findall(cls.src):
        if re.search(r"\b%s\b" % re.escape(var), m["body"]) and key not in keys:
            keys.append(key)
    return _keys_component(keys, bool(_JDBC_LIT.search(m["body"])), label, name)


def _business_components(app, job, texts, closure_classes, closure_xmls) -> dict:
    """업무 쓰기 DataSource 컴포넌트들 {이름: 컴포넌트} (spec §5.1 "모든 쓰기 컴포넌트", fail closed).
    F3: 컨텍스트 폐포의 DataSource 빈 전부 — 하나는 business(하나뿐·@Primary·이름 dataSource 순), 나머지는 ds:<빈>. 어느 것이 업무 쓰기에
    쓰이는지 정적으로 가르지 않으므로 하나라도 재정의할 수 없으면 막힌다. F5: Job 코드가 읽는 DB 키 + Job 코드의 JDBC URL 리터럴
    (리터럴 연결이 있으면 키가 재정의돼도 업무가 실제 DB 로 간다 → literal_conn)."""
    if job["sched"]["form"] == "F3":
        cands = [b for b in app.beans.of_kind("ds")
                 if (b["cls"] is not None and (not closure_classes or b["cls"].fqn in closure_classes)) or (b["xml"] is not None and (not closure_xmls or b["xml"] in closure_xmls))]
        pick = cands[0] if len(cands) == 1 else (next((b for b in cands if b["m"] is not None and any(_PRIMARY.match(a) for a in b["m"]["annotations"])), None)
                                                 or next((b for b in cands if b["name"] == "dataSource"), None))
        out = {}
        if pick is not None:
            out["business"] = _ds_bean_component(app, pick["name"], "business")
        elif cands:
            LAST_WARNINGS.append("DataSource 빈 %d개 중 업무 DataSource 를 정하지 못함: %s — 모두 쓰기 컴포넌트로 본다" % (len(cands), ", ".join(b["name"] for b in cands)))
        for b in cands:
            if b is not pick:
                out["ds:" + b["name"]] = _ds_bean_component(app, b["name"], "datasource " + b["name"])
        return out
    keys = [k for k in config_sources.keys_used([t for _c, t in texts]) if config_sources.role_of(k) in _DB_ROLES]
    literal = any(_JDBC_LIT.search(config_sources._strip_defaults(t or "")) for _c, t in texts)
    if not keys and not literal:
        return {}
    comp = _keys_component(keys, literal, "business")
    comp["literal_conn"] = literal
    return {"business": comp}


def _scheduler_component(app, sched):
    if sched["merged"]["job_store"] != "jdbc":
        return None
    if sched["has_ds"]:
        if not sched["ds_ref"]:
            return {"url_key": None, "user_key": None, "password_key": None, "literal_url": False, "label": "scheduler"}
        return _ds_bean_component(app, sched["ds_ref"], "scheduler")
    ds = sched["merged"].get("datasource") or {}
    if not ds:
        return {"url_key": None, "user_key": None, "password_key": None, "literal_url": False, "label": "scheduler"}
    comp = _keys_component([ds["url_key"], ds["user_key"], ds["password_key"]], False, "scheduler")
    if ds["url_key"] not in (sched.get("key_files") or {}):          # quartzProperties 리터럴(파일 아님, 또는 파일 키를 덮음) → 재정의 수단 없음
        comp["literal_url"] = bool((ds.get("url") or "").startswith("jdbc:"))
    return comp


def _same_component(a, b) -> bool:
    if a is None or b is None:
        return False
    if a.get("bean") and a.get("bean") == b.get("bean"):
        return True
    return bool(a.get("url_key")) and a.get("url_key") == b.get("url_key")


def _main_info(app, job, reasons):
    sched = job["sched"]
    probe = {"config_class": sched["config_class"], "xml": sched["xml"]} if sched["form"] == "F3" else {"quartz": {"site": sched["site"]}}
    try:
        info = app.adapter.resident_main(app.project, probe)
    except AmbiguousMain as exc:
        reasons.append("runtime_unknown: %s" % exc)
        return None
    if info is None:
        reasons.append("trigger_unavailable: no main starts this scheduler (%s)" % sched["bean"])
    return info


def _readiness_literal(app, job, main_body: str):
    """spec §7.1 ⑤: 스케줄러를 시작하거나 작업을 등록하는 호출 뒤 main 의 출력 리터럴(8자 이상, 자리표시자 앞까지)."""
    masked = _ds._mask(main_body or "")
    if job["sched"]["form"] == "F3":
        anchors = [m.end() for m in _CTX_NEW.finditer(masked) if masked[m.end():].lstrip()[:1] != ")"]          # 인자 없는 생성자는 refresh 하지 않는다
        anchors += [m.end() for m in re.finditer(r"\.\s*(?:refresh|start)\s*\(", masked)]
    else:
        site = job["sched"]["site"] or {}
        anchors = [m.end() for m in re.finditer(r"\.\s*(?:start|scheduleJob)\s*\(", masked)]
        if site.get("method") and site["method"] != "main":
            anchors += [m.end() for m in re.finditer(r"(?<![\w.])%s\s*\(" % re.escape(site["method"]), masked)]
    if not anchors:
        return None
    pos = max(anchors)
    for m in _PRINT.finditer(main_body, pos):
        lit = readiness.literal_prefix(m.group(1))
        if lit:
            return m.group(1)
    return None


def _listen_port(main_body: str):
    m = _PORT.search(main_body or "")
    return int(m.group(1) or m.group(2)) if m else None


def _fires_soon(job, window_s: int) -> bool:
    t = job["trigger"] or {}
    if t.get("type") != "cron" or not t.get("cron") or t.get("cron") == "unknown":
        return True                                    # Simple(즉시 시작)·해석 불가 → 보장할 수 없다
    try:
        return cron_eval.fires_within(t["cron"], _now(), window_s, dialect="quartz")
    except cron_eval.CronUnsupported:
        return True


def _idle_wait(sched):
    """(overlay|None, idle_wait_ms) — 값이 설정 파일에서 오거나(파일 키가 이긴다) 키가 없고 설정 파일이 로드되면 overlay 로 1000ms,
    리터럴(quartzProperties)이면 그 값, 아무 데도 없으면 Quartz 기본 30000ms (plan Task 2 "Quartz JDBC 폴링 지연")."""
    rel = (sched.get("key_files") or {}).get(IDLE_WAIT_KEY)
    if IDLE_WAIT_KEY in (sched.get("literal_keys") or set()):
        raw = str((sched.get("config_values") or {}).get(IDLE_WAIT_KEY) or "").strip()
        return None, int(raw) if raw.isdigit() else IDLE_WAIT_DEFAULT_MS
    target = rel or sched.get("config_file")
    if target:
        return {"file": target, "props": {IDLE_WAIT_KEY: str(IDLE_WAIT_OVERLAY_MS)}}, IDLE_WAIT_OVERLAY_MS
    return None, IDLE_WAIT_DEFAULT_MS


def _form(job) -> str:
    return job["sched"]["form"]


def _build(app, job) -> dict:
    sched = job["sched"]
    warnings = list(sched["warnings"])
    reasons = list(sched["reasons"]) + list(job["reasons"])
    merged = sched["merged"]
    jdbc = merged["job_store"] == "jdbc"
    trig = job["trigger"]
    job_cls = _job_class(app, job)
    class_kind, method_name, start_m = _start(job_cls, warnings, job["job_class"])
    stem = entry_point.quartz_file_stem(job["group"], job["name"]) + "-" + entry_point.kebab(job["display"])
    pascal = _ds._pascal(job["group"]) + _ds._pascal(job["name"]) + _ds._pascal(job["display"])
    if sched["dynamic_name"] is not None:
        reasons.append("quartz_sched_ambiguous: scheduler name not static: %s (bean %s)" % (sched["dynamic_name"], sched["bean"]))
    if merged["table_prefix"] != quartz_props.DEFAULT_TABLE_PREFIX:
        reasons.append("trigger_unavailable: non-default Quartz table prefix %s" % merged["table_prefix"])
    if merged["clustered"]:
        reasons.append("trigger_unavailable: clustered Quartz not supported")
    if trig is None:
        reasons.append("trigger_unavailable: job %s has no trigger (durable job without schedule)" % job["job_key"])
    # ── 실행 main·설정 출처 범위 ──
    main = _main_info(app, job, reasons)
    main_src = next((m for m in app.project.mains if main is not None and m.fqn == main.main), None)
    closure_classes, closure_xmls = set(), set()
    if main_src is not None and sched["form"] == "F3":
        closure_classes, closure_xmls = resident_closure(app.project, main_src)
        origins = {str(app.project.files[c]) for c in closure_classes if c in app.project.files} | {"xml:" + x for x in closure_xmls} | {str(main_src.path)}
    else:
        origins = set(app.all_origins)
    # ── 효과 ──
    eff, urls, texts = _effects(app, job)
    target, others = _dr._target(eff, urls, _dr._url_call(texts)) if texts else (None, [])
    # ── DB 컴포넌트 ──
    comps = _business_components(app, job, texts, closure_classes, closure_xmls)
    scheduler = _scheduler_component(app, sched)
    if scheduler is not None:
        same = [k for k, c in comps.items() if _same_component(scheduler, c)]
        if not same:
            comps["scheduler"] = scheduler
        elif same[0].startswith("ds:"):                                   # JobStore 에 연결된 DataSource 빈은 scheduler 컴포넌트로 부른다
            comp = comps.pop(same[0])
            comp["label"] = "scheduler"
            comps["scheduler"] = comp
    roles = {}
    for comp in comps.values():
        for slot, role in (("url_key", "db_url"), ("user_key", "db_user"), ("password_key", "db_password")):
            if comp.get(slot):
                roles.setdefault(comp[slot], role)
    for key in urls + [k for k in config_sources.keys_used([t for _c, t in texts]) if config_sources.role_of(k) == "base_url"]:
        roles.setdefault(key, "base_url")
    own_key = _schedule_key(job)
    if own_key:
        roles[own_key] = "schedule"
    # ── 동거 작업 (spec §9.1) ──
    item = (readiness.load(app.root)["entries"].get(job["entry_name"]) or {})
    guard_s = (item.get("timeout_s") or readiness.DEFAULT_TIMEOUT_S) + WINDOW_S
    cohabitants, trigger_overrides = [], []
    for other in sorted((o for o in app.jobs if o is not job), key=lambda o: o["entry_name"]):
        o_eff, o_urls, _t = _effects(app, other)
        c = {"name": other["entry_name"], "form": _form(other), "controllable": True, "via": "none",
             "effects": _dr._effects_json(o_eff, o_urls), "blocked_by": None,
             # job_store_type·table_prefix: plan-tests 가 공유 JobStore peer(sharedStoreIsolation)를 batch-map 만으로 판정한다(spec §11.1)
             "quartz": {"sched_name": other["sched"]["sched_name"], "job_key": other["job_key"],
                        "job_store_type": other["sched"]["merged"]["job_store"], "table_prefix": other["sched"]["merged"]["table_prefix"]}, "_unknown": o_eff["db_calls"] and not o_eff["order"] and not o_urls}
        o_key = _schedule_key(other)
        o_ov = _override(app, o_key, "cohabitant_schedule", origins, other["sched"], cron=True) if o_key and o_key != own_key and other["trigger"].get("cron_property") else None
        if other["trigger"] is None:
            pass                                                             # 트리거 없음 — 발화하지 않는다
        elif o_ov is not None and o_ov["via"] is not None:
            c["via"] = "override"
            roles.setdefault(o_key, "cohabitant_schedule")
            trigger_overrides.append("--%s=%s" % (o_key, _FAR_CRON))
        elif other["sched"]["sched_name"] is not None and not (other["post_start"] and _fires_soon(other, guard_s)):
            c["via"] = "agent"
        else:
            c["controllable"] = False
        cohabitants.append(c)
    # ── 재정의 목록 ──
    overrides, missing = [], []
    for key in sorted(roles):
        cron = roles[key] == "cohabitant_schedule" or (roles[key] == "schedule" and (trig or {}).get("cron_property") == key)
        o = _override(app, key, roles[key], origins, sched if roles[key] != "cohabitant_schedule" else
                      next((x["sched"] for x in app.jobs if _schedule_key(x) == key), sched), cron=cron)
        if o is None:
            missing.append(key)
        elif o.get("via_reason") == CRON_NEEDS_FILE:
            reasons.append("trigger_unavailable: cron override needs a classpath properties source (%s comes from %s)" % (key, o["source"].get("kind")))
        else:
            overrides.append(o)
    by_key = {o["key"]: o for o in overrides}
    if own_key and own_key in missing:
        reasons.append("config_source_dynamic: schedule property %s source not resolved statically" % own_key)
    for comp in comps.values():
        ov = by_key.get(comp.get("url_key") or "")
        comp["via"] = ov["via"] if ov else None
        if comp.get("literal_conn"):
            reasons.append("jdbc_url_hardcoded: %s code opens a JDBC URL literal (job %s)" % (comp["label"], job["job_key"]))
        elif ov is None or ov["via"] is None:
            if comp.get("literal_url"):
                reasons.append("jdbc_url_hardcoded: %s datasource URL is hardcoded%s" % (comp["label"], (" (bean %s)" % comp["bean"]) if comp.get("bean") else ""))
            else:
                reasons.append("config_source_dynamic: %s datasource URL source not resolved statically" % comp["label"])
    for r in config_sources.entry_reasons(app.index, origins, overrides):
        reasons.append(r)
    # ── 트리거 경로 ──
    sched_ov = by_key.get(own_key or "")
    overridable = sched_ov is not None and sched_ov["via"] is not None
    if jdbc:
        paths = ["jdbc_nudge"] if trig is not None else []
        if overridable and trig.get("cron_property"):
            trigger_overrides.insert(0, "--%s=%s" % (own_key, _FAR_CRON))            # nudge 로만 발화 (2차 규칙)
    elif trig is None:
        paths = []
    elif overridable:
        paths = ["property"]
        trigger_overrides.insert(0, "--%s=${FIRE_CRON_QUARTZ}" % own_key if trig.get("cron_property") else "--%s=0" % own_key)
    else:
        paths = ["agent"]
    trigger = {"kind": "quartz.jdbc" if jdbc else "quartz.ram", "attribute": (trig or {}).get("type"), "value": (trig or {}).get("cron"),
               "property": own_key, "default": (trig or {}).get("default"), "zone": None, "zone_property": None, "prefer": "property",
               "paths": paths, "property_path": "supported" if overridable else "unsupported", "unsupported_reason": None, "alternatives": [],
               "extra_await_seconds": 0, "overrides": list(dict.fromkeys(trigger_overrides))}
    # ── Quartz 블록 ──
    overlay, idle_ms = _idle_wait(sched) if jdbc else (None, None)
    window_s = WINDOW_S if not jdbc or overlay else max(WINDOW_S, -(-idle_ms // 1000) + 30)
    quartz = {"sched_name": sched["sched_name"], "sched_name_source": sched["sched_name_source"], "job_key": job["job_key"], "job_class": job["job_class"],
              "job_class_kind": class_kind, "trigger_key": (trig or {}).get("key"), "trigger_type": (trig or {}).get("type"),
              "cron": (trig or {}).get("cron"), "cron_property": (trig or {}).get("cron_property"), "start_delay": (trig or {}).get("start_delay"),
              "job_store_type": merged["job_store"], "table_prefix": merged["table_prefix"], "clustered": merged["clustered"],
              "datasource": (sched["ds_ref"] if sched["has_ds"] else ((merged.get("datasource") or {}).get("name"))),
              "config_file": sched["config_file"], "idle_wait_ms": idle_ms, "overlay": overlay, "registered_after_start": job["post_start"],
              "scheduler_bean": sched["bean"]}
    if sched["form"] == "F5":
        quartz["site"] = dict(sched["site"])
    # ── 진입점 ──
    entry = {"kind": "quartz_job", "name": job["entry_name"], "source_file": job["source_file"], "file_stem": stem, "pascal_name": pascal,
             "trigger": trigger,
             "start_method": {"class": job["job_class"], "method": method_name,
                              "signature": start_m["signature"] if start_m else "void %s(JobExecutionContext context)" % method_name,
                              "async": False, "transactional": bool(start_m and _ds._find_annot(start_m["annotations"], "Transactional"))},
             "quartz": quartz, "launch": {"runtime_main": main.to_json() if main is not None else None},
             "overrides": overrides,
             "isolation": {"mode": "db_per_test", "supported": True, "reason": None,
                           "components": {k: {kk: v.get(kk) for kk in ("url_key", "user_key", "password_key", "via", "bean") if v.get(kk) is not None}
                                          for k, v in comps.items()}},
             "effects": _dr._effects_json(eff, urls), "observe": {"target": target, "others": others, "window_s": window_s, "min_effects": MIN_EFFECTS},
             "cohabitants": [{k: v for k, v in c.items() if not k.startswith("_")} for c in cohabitants],
             "cohabitants_uncontrolled": sorted(c["name"] for c in cohabitants if not c["controllable"]),
             "parallel_safety": _ds._parallel_safety([{"name": t.upper(), "access": _dr._ps_access(eff["kinds"][t])} for t in eff["order"]]),
             "input_axes": [],
             "external_isolation": {"mode": "url_prefix" if urls else "none", "url_properties": urls, "source": "detect_quartz_plain"},
             "generation": "supported", "generation_reasons": [], "warnings": warnings}
    agent = agent_plan.plan(entry, entry["cohabitants"])
    entry["injection"] = {"mode": "agent" if agent else "none"}
    if agent:
        entry["agent"] = agent
    reasons += agent_plan.reasons(entry, app.root)
    # ── 효과·동거 판정 ──
    if target is None:
        reasons.append("trigger_unavailable: no observable effect in job %s (reads only, or no DB/HTTP write within the job's calls)" % job["job_key"])
    else:
        for c in cohabitants:
            if not c["controllable"] and _dr._overlaps(target, c):
                reasons.append("coexisting_conflict: %s may write the same effect (%s)" % (c["name"], target.get("table") or target.get("url_property")))
    # ── 준비 신호 ──
    main_body = main_src.body if main_src is not None else ""
    facts = {"agent": agent_plan.fires_target(agent), "listen_port": _listen_port(main_body),
             "quartz_jdbc": ({"sched": sched["sched_name"], "group": trig["key"].split(".", 1)[0], "name": trig["key"].split(".", 1)[1],
                              "prefix": merged["table_prefix"]} if jdbc and trig and trig.get("key") and sched["sched_name"] else None),
             "log_literal": _readiness_literal(app, job, main_body)}
    entry["readiness"] = readiness.select(entry, app.root, facts)
    if entry["readiness"] is None:
        reasons.append(readiness.UNKNOWN_REASON)
    db_reasons = [r for r in reasons if r.startswith(("jdbc_url_hardcoded:", "config_source_dynamic:"))]
    if db_reasons:
        entry["isolation"].update({"supported": False, "reason": db_reasons[0]})
    for r in reasons:
        forms.add_reason(entry, r)
    return entry


def list_row(job: dict) -> dict:
    """`--list` 행: {kind, name, source_file, file_stem, trigger_kind, sched_name} + 생성 판정."""
    row = {"kind": job.get("kind"), "name": job.get("name"), "source_file": job.get("source_file"), "file_stem": job.get("file_stem"),
           "trigger_kind": (job.get("trigger") or {}).get("kind") or job.get("trigger_kind"),
           "sched_name": (job.get("quartz") or {}).get("sched_name") if job.get("quartz") else job.get("sched_name")}
    for k in ("generation", "generation_reasons"):
        if k in job:
            row[k] = job[k]
    return {k: row[k] for k in _LIST_KEYS if k in row}


def scan(project, src_root, parser, runtime: str, proj=None) -> list:
    """스케줄러별 Job 목록(분석 전 요약) — [{kind, name, trigger_kind, source_file, sched_name}]. proj: 레이아웃으로 스캔한 Project(None 이면 scan_project)."""
    LAST_WARNINGS.clear()
    app = _App(project, src_root, parser, runtime, "", proj)
    return [{"kind": "quartz_job", "name": j["entry_name"], "trigger_kind": "quartz.jdbc" if j["sched"]["merged"]["job_store"] == "jdbc" else "quartz.ram",
             "source_file": j["source_file"], "sched_name": j["sched"]["sched_name"]} for j in app.jobs]


def rows(project, src_root, parser, runtime: str, build: str, proj=None) -> list:
    """`--list` 행 재료 — 진입점마다 분석한 결과의 list_row (생성 판정 포함)."""
    LAST_WARNINGS.clear()
    app = _App(project, src_root, parser, runtime, build, proj)
    return [list_row(_build(app, j)) for j in app.jobs]


def analyze(name: str, project, src_root, parser, runtime: str, build: str, proj=None) -> dict:
    """`--quartz "<SCHED_NAME>/<group>.<name>"` 진입점 batch-map. 없으면 detect.JobNotFound (cli 가 exit 1)."""
    LAST_WARNINGS.clear()
    app = _App(project, src_root, parser, runtime, build, proj)
    job = next((j for j in app.jobs if j["entry_name"] == name), None)
    if job is None:
        raise _detect.JobNotFound("Quartz job not found: %s (known: %s)" % (name, ", ".join(sorted(j["entry_name"] for j in app.jobs)) or "-"))
    return _build(app, job)
