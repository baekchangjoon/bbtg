#!/usr/bin/env python3
"""F7·F8 — Timer·Executor·Spring 작업 스케줄러·스케줄링 설정자(등록기) 등록 작업 탐지 (spec §5.3·§5.4·§6.3·§7.1·§9.1).

- 사이트 = 등록 호출 하나. 수신자 타입(필드·지역 변수·파라미터 선언 또는 팩토리 초기화)으로 API 를 정한다:
  executor(STPE 계열)·timer·task_scheduler(F7)·configurer(F7, 등록기 파라미터).
- site.line = 등록 메서드 이름 토큰의 소스 줄(1부터, 여러 줄 체인이면 `.메서드(` 가 있는 줄) — agent 의 StackWalker 줄과 같다(§4.3).
- 진입점은 사이트마다: name = <FQN>#<method>@<k>, file_stem·pascal_name 은 그 메서드의 사이트가 둘 이상일 때만 k 를 붙인다.
- 등록 위치: F7(Boot) 은 초기화 메서드·생성자·Runner.run·Ready 리스너·@Bean·configureTasks, F8(plain·spring) 은 main 또는 main 이
  직접 부르는 메서드(1단계). 그 밖의 위치는 진입점을 만들지 않는다. 람다·익명 클래스 본문 안 등록은 trigger_unavailable:.
- 타이밍 인자는 config_sources.trace_java_expr 로 역추적한다(지역 변수·필드 1단계). 효과는 4a detect_resident 의 _effects·_target.
형태 리터럴(타입·메서드·어노테이션 이름)은 common_lib.forms 의 F7·F6a 신호에서만 읽는다(형태 lint).
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import agent_plan, config_sources, entry_point, forms, readiness  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import AmbiguousMain, scan_project  # noqa: E402

LAST_WARNINGS: list = []
WINDOW_S, MIN_EFFECTS = 30, 1                       # spec §14.1: 4b fixture observe.window_s = 30초
FAR_INT = 2 ** 31 - 1                               # 동거 작업 첫 지연 재정의 값(int·long 파서 모두 받는 최대값, ms 기준 약 24일)
FAR_ISO = "PT8760H"
CRON_DISABLED = "-"                                 # 등록기 크론 작업의 비활성 값 (Spring CRON_DISABLED)
_LIST_KEYS = ("kind", "name", "source_file", "file_stem", "trigger_kind", "site_line", "task", "cohabitants_uncontrolled",
              "generation", "generation_reasons")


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
_dqp = _load("ib_detect_quartz_plain", "detect_quartz_plain.py")
_detect = _ds._detect


def _cron_main():
    """F9 탐지기 — 같은 main 의 F9 등록을 F8 동거로 싣는다(4c spec §10). detect_cron_main 이 이 모듈을 로드하므로 처음 쓸 때 로드한다."""
    return _load("ib_detect_cron_main", "detect_cron_main.py")

_SIG = forms.FORMS["F7"].signals
_F6A = forms.FORMS["F6a"].signals
_STPE_TYPES = tuple(_SIG["stpe_types"])
_STPE_METHODS = tuple(_SIG["stpe_methods"])          # (단발, 고정 비율, 고정 지연) 순
_TIMER = _SIG["timer_type"]
_TIMER_METHODS = tuple(_SIG["timer_methods"])        # (schedule, 고정 비율) 순
_TS_TYPES = tuple(_SIG["task_scheduler_types"])
_CONFIGURER = _SIG["configurer"]
_REG_METHODS = tuple(_SIG["registrar_methods"])      # (크론, 고정 비율, 고정 지연, 트리거) 순
_EXECUTOR_FACTORIES = tuple(_SIG["executors"])
_REGISTRAR_TYPE = "ScheduledTaskRegistrar"
_CALL = re.compile(r"\.\s*(%s)\s*\(" % "|".join(re.escape(x) for x in sorted(set(_STPE_METHODS + _TIMER_METHODS + _REG_METHODS), key=len, reverse=True)))
_POST = re.compile(r"@(?:[\w.]+\.)?%s\b" % re.escape(_F6A["post_construct"]))
_BEAN = re.compile(r"@(?:[\w.]+\.)?Bean\b")
_ANON = re.compile(r"\bnew\s+[\w.]+(?:\s*<[^>]*>)?\s*\(")
_ARROW = re.compile(r"->")
_CASE_ARROW = re.compile(r"(?:\bcase\b[^;{}:]*|\bdefault\s*)$")
_DUR = re.compile(r"\s*(?:java\.time\.)?Duration\s*\.\s*of(Millis|Seconds|Minutes|Hours|Days)\s*\((.*)\)\s*", re.S)
_DUR_MS = {"Millis": 1, "Seconds": 1000, "Minutes": 60000, "Hours": 3600000, "Days": 86400000}
_NEW_TRIGGER = re.compile(r"\s*new\s+(?:[\w.]+\.)?(CronTrigger|PeriodicTrigger)\s*\((.*)\)\s*", re.S)
_DATE_ARG = re.compile(r"\s*new\s+(?:java\.util\.)?Date\s*\(|.*\b(?:Instant|Date)\b")
_METHOD_REF = re.compile(r"\s*([\w.]+)\s*::\s*(\w+)\s*")
_NEW_CLASS = re.compile(r"\s*new\s+([\w.]+)\s*(?:<[^>]*>)?\s*\(")
_DB_ROLES = ("db_url", "db_user", "db_password")


# ─── 구조 헬퍼 ───

def _members(cls) -> list:
    """클래스 본문 깊이 1의 메서드·생성자 → [{name, annotations, params, header, body, start, end, ctor}] (start/end = 본문 중괄호 안쪽 오프셋)."""
    masked, src = cls.masked, cls.src
    m = re.search(r"\b(?:class|interface|enum|record)\s+%s\b" % re.escape(cls.name), masked)
    brace = masked.find("{", m.end()) if m else -1
    if brace < 0:
        return []
    end = _ds._match(masked, brace, "{", "}")
    out, i, header_start, seen_eq = [], brace + 1, brace + 1, False
    while i < end:
        ch = masked[i]
        if ch == ";":
            header_start, seen_eq = i + 1, False
            i += 1
        elif ch == "(":
            i = _ds._match(masked, i, "(", ")") + 1
        elif ch == "=":
            seen_eq = True
            i += 1
        elif ch == "{":
            close = _ds._match(masked, i, "{", "}")
            hm = masked[header_start:i]
            fp = hm.find("(")
            lead = hm if fp < 0 else hm[:fp]
            if not seen_eq and fp >= 0 and not re.search(r"\b(?:class|interface|enum|record)\b", lead):
                hs = src[header_start:i]
                parsed = _ds._parse_header(hs, hm)
                if parsed is None:                                   # 생성자: 이름이 클래스 이름이고 반환형이 없다
                    annots, pos = _ds._leading_annotations(hs, hm)
                    nm = re.search(r"(\w+)\s*$", hm[:fp])
                    if nm and nm.group(1) == cls.name:
                        pc = _ds._match(hm, fp, "(", ")")
                        parsed = {"name": "<init>", "annotations": annots, "params": _ds._parse_params(hs[fp + 1:pc], hm[fp + 1:pc]), "ctor": True}
                if parsed:
                    parsed.update({"header": hs, "body": src[i + 1:close], "start": i + 1, "end": close})
                    parsed.setdefault("ctor", False)
                    out.append(parsed)
            header_start, seen_eq = close + 1, False
            i = close + 1
        else:
            i += 1
    return out


def _receiver(masked: str, dot: int) -> tuple:
    """`.메서드(` 앞 수신자 식의 (시작, 끝) — 식별자 체인 또는 `new X(…)`·`f(…)` 호출 결과."""
    j = dot - 1
    while j >= 0 and masked[j].isspace():
        j -= 1
    if j < 0:
        return dot, dot
    end = j + 1
    if masked[j] == ")":
        k = _dr._back_paren(masked, j)
        if k < 0:
            return dot, dot
        head = re.search(r"(?:\bnew\s+)?[\w.]+\s*$", masked[:k])
        return (head.start() if head else k), end
    head = re.search(r"[\w.]+$", masked[:end])
    return (head.start() if head else end), end


def _lambda_spans(masked: str) -> list:
    """람다 본문(블록·식)과 익명 클래스 본문 구간."""
    spans = []
    for a in _ARROW.finditer(masked):
        if _CASE_ARROW.search(masked[:a.start()]):
            continue                                              # `case X ->`·`default ->` (switch 규칙) 는 람다 본문이 아니다
        j = a.end()
        while j < len(masked) and masked[j].isspace():
            j += 1
        if masked[j:j + 1] == "{":
            spans.append((a.start(), _ds._match(masked, j, "{", "}")))
            continue
        depth, k = 0, j
        while k < len(masked):
            ch = masked[k]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                if depth == 0:
                    break
                depth -= 1
            elif ch in ",;" and depth == 0:
                break
            k += 1
        spans.append((a.start(), k))
    for n in _ANON.finditer(masked):
        close = _ds._match(masked, n.end() - 1, "(", ")")
        blk = _dr._block_after(masked, close + 1)
        if blk:
            spans.append(blk)
    return spans


def _decl(name: str, cls, mem, before: int) -> tuple:
    """식별자 name 의 (선언 타입 단순명|None, 초기화 식 원문|None) — 지역 변수(사이트 앞) → 파라미터 → 필드 순."""
    rx = re.compile(r"(?<![\w.])([A-Z][\w.]*|var)(?:\s*<[^;{}()]*?>)?\s+%s\s*(=|;|:|\))" % re.escape(name))
    body_masked = cls.masked[mem["start"]:mem["start"] + before]
    hits = list(rx.finditer(body_masked))
    if hits:
        h = hits[-1]
        init = None
        if h.group(2) == "=":
            init = config_sources._split_top(mem["body"][h.end():], ";")[0]
        return h.group(1).split(".")[-1], init
    for p in mem.get("params") or []:
        if p.get("name") == name:
            return re.sub(r"<.*>", "", p.get("type") or "").strip().split(".")[-1], None
    level = _dr._class_level(cls)                       # 클래스 본문 첫 `{` 부터의 깊이 1 텍스트 — 원문 오프셋은 그 위치만큼 밀린다
    decl = re.search(r"\b(?:class|interface|enum|record)\s+%s\b" % re.escape(cls.name), cls.masked)
    base = cls.masked.find("{", decl.end()) if decl else 0
    for h in rx.finditer(level):
        init = config_sources._split_top(cls.src[base + h.end():], ";")[0] if h.group(2) == "=" else None
        return h.group(1).split(".")[-1], init
    return None, None


def _type_api(typ, init) -> str:
    if typ in _STPE_TYPES:
        return "executor"
    if typ == _TIMER:
        return "timer"
    if typ in _TS_TYPES:
        return "task_scheduler"
    if typ == _REGISTRAR_TYPE:
        return "configurer"
    text = init or ""
    if any(re.search(r"\.\s*%s\s*\(" % re.escape(f), text) for f in _EXECUTOR_FACTORIES) or re.search(r"\bnew\s+(?:%s)\s*\(" % "|".join(_STPE_TYPES), text):
        return "executor"
    if re.search(r"\bnew\s+(?:java\.util\.)?%s\s*\(" % re.escape(_TIMER), text):
        return "timer"
    return None


def _api(cls, mem, recv: str, before: int):
    r = re.sub(r"^this\s*\.\s*", "", recv.strip())
    n = re.match(r"new\s+([\w.]+)\s*\(", r)
    if n:
        return _type_api(n.group(1).split(".")[-1], r)
    if r.endswith(")"):
        return _type_api(None, r)
    if not re.fullmatch(r"\w+", r):
        return None
    typ, init = _decl(r, cls, mem, before)
    return _type_api(typ, init)


_API_METHODS = {"executor": _STPE_METHODS, "timer": _TIMER_METHODS, "task_scheduler": _STPE_METHODS, "configurer": _REG_METHODS}


def _raw_sites(cls, mem) -> list:
    body_masked = cls.masked[mem["start"]:mem["end"]]
    spans = _lambda_spans(body_masked)
    out = []
    for c in _CALL.finditer(body_masked):
        a, b = _receiver(body_masked, c.start())
        recv = mem["body"][a:b]
        api = _api(cls, mem, recv, a)
        if api is None or c.group(1) not in _API_METHODS[api]:
            continue
        open_i = c.end() - 1
        close = _ds._match(body_masked, open_i, "(", ")")
        abs_name = mem["start"] + c.start(1)
        out.append({"cls": cls, "mem": mem, "api": api, "call": c.group(1), "args": [x.strip() for x in config_sources._split_top(mem["body"][open_i + 1:close], ",")],
                    "line": cls.src.count("\n", 0, abs_name) + 1, "in_lambda": any(s <= c.start() <= e for s, e in spans), "pos": c.start(),
                    "recv": recv.strip()})
    return out


# ─── 등록 위치 ───

def _allowed_boot(cls, mem) -> bool:
    ann = " ".join(mem.get("annotations") or [])
    if mem.get("ctor") or _POST.search(ann) or _BEAN.search(ann):
        return True
    if mem["name"] == "configureTasks" and _CONFIGURER in cls.implements:
        return True
    if set(cls.implements) & set(_F6A["runners"]) and mem["name"] == "run":
        return True
    if re.search(r"@(?:[\w.]+\.)?%s\b" % re.escape(_F6A["event_listener"]), ann) or (
            mem["name"] == "onApplicationEvent" and re.search(r"\b%s\b" % re.escape(_F6A["app_listener"]), cls.src)):
        return True
    return False


def _main_calls(body: str, cls, name: str, same: bool) -> bool:
    """main 본문이 cls.name 을 1단계로 부르는가 — 같은 클래스 무수식 호출, `Cls.m(`, `new Cls(…).m(`, `Cls` 타입·`new Cls` 로 초기화된 변수의 `v.m(`."""
    masked = _ds._mask(body)
    n, c = re.escape(name), re.escape(cls.name)
    if same and re.search(r"(?<![\w.])%s\s*\(" % n, masked):
        return True
    if re.search(r"(?<![\w.])%s\s*\.\s*%s\s*\(" % (c, n), masked) or re.search(r"\bnew\s+%s\s*\([^;]*?\)\s*\.\s*%s\s*\(" % (c, n), masked):
        return True
    for var in dict.fromkeys(re.findall(r"(?<![\w.])(\w+)\s*\.\s*%s\s*\(" % n, masked)):
        v = re.escape(var)
        if re.search(r"\b%s(?:\s*<[^;{}()]*?>)?\s+%s\s*[=;]" % (c, v), masked) or re.search(r"\b%s\s*=\s*new\s+%s\b" % (v, c), masked):
            return True
    return False


def _allowed_plain(ctx, cls, mem) -> bool:
    if mem["name"] == "main" and any(m.fqn == cls.fqn for m in ctx.project.mains):
        return True
    return any(_main_calls(m.body, cls, mem["name"], m.fqn == cls.fqn) for m in ctx.project.mains)


# ─── 타이밍 ───

def _eval_ms(expr: str, unit_ms, site) -> dict:
    """{"literal_ms", "format"} | {"source", "key", "default_ms", "format", "unit_ms"} | None(정적 아님)."""
    if unit_ms is None:
        return None
    e = expr or ""
    d = _DUR.fullmatch(e)
    if d:
        unit_ms, e = _DUR_MS[d.group(1)], d.group(2)
    r = config_sources.trace_java_expr(site["mem"]["header"] + site["mem"]["body"], site["cls"].src, e)
    if r is None:
        return None
    if r["kind"] == "literal":
        return {"literal_ms": int(r["ms"] * unit_ms), "format": r.get("format", "ms")} if isinstance(r.get("ms"), (int, float)) else None
    src = dict(r["source"])
    if src.get("kind") in ("sysprop", "sysenv"):
        src["default"] = r.get("default")
    dft = r.get("default")
    return {"source": src, "key": r["key"], "default_ms": int(dft * unit_ms) if isinstance(dft, (int, float)) and not isinstance(dft, bool) else None,
            "format": r.get("format", "ms"), "unit_ms": unit_ms}


def _eval_cron(expr: str, site) -> dict:
    r = config_sources.trace_java_expr(site["mem"]["header"] + site["mem"]["body"], site["cls"].src, expr or "")
    if r is None:
        return None
    if r["kind"] == "literal":
        return {"literal": r["value"]} if "value" in r else None
    src = dict(r["source"])
    if src.get("kind") in ("sysprop", "sysenv"):
        src["default"] = r.get("default")
    return {"source": src, "key": r["key"], "default": r.get("default")}


def _unit(arg: str):
    name = (arg or "").strip().split(".")[-1]
    return name, _ds._UNIT_MS.get(name)


def _trigger_arg(arg: str, site) -> dict:
    """Spring 작업 스케줄러·등록기 트리거 인자 → {cron}|{period}|None."""
    t = _NEW_TRIGGER.fullmatch(arg or "")
    if not t:
        return None
    args = [x.strip() for x in config_sources._split_top(t.group(2), ",")]
    if t.group(1) == "CronTrigger":
        return {"cron": _eval_cron(args[0], site)} if args else None
    if len(args) == 2:
        _n, ms = _unit(args[1])
        return {"period": _eval_ms(args[0], ms, site), "unit": _n}
    return {"period": _eval_ms(args[0], 1, site), "unit": "MILLISECONDS"} if args else None


def _timing(site) -> dict:
    """사이트 → {mode, initial_delay, period, cron, unit, problems[]} (spec §5.3 task 필드)."""
    api, call, args = site["api"], site["call"], site["args"]
    out = {"mode": None, "initial_delay": None, "period": None, "cron": None, "unit": "MILLISECONDS", "problems": []}

    def need(label, value, expr):
        if value is None:
            out["problems"].append("%s %s" % (label, expr))
        return value

    if api == "executor":
        n = len(args)
        if call == _STPE_METHODS[0] and n == 3:
            uname, ums = _unit(args[2])
            out.update(mode="one_shot", unit=uname)
            if ums is None:
                out["problems"].append("unknown TimeUnit %s" % args[2])
            else:
                out["initial_delay"] = need("initial delay", _eval_ms(args[1], ums, site), args[1])
        elif call in _STPE_METHODS[1:] and n == 4:
            uname, ums = _unit(args[3])
            out.update(mode="fixed_rate" if call == _STPE_METHODS[1] else "fixed_delay", unit=uname)
            if ums is None:
                out["problems"].append("unknown TimeUnit %s" % args[3])
            else:
                out["initial_delay"] = need("initial delay", _eval_ms(args[1], ums, site), args[1])
                out["period"] = need("period", _eval_ms(args[2], ums, site), args[2])
        else:
            out["problems"].append("unrecognized %s arity %d" % (call, n))
    elif api == "timer":
        n = len(args)
        if n in (2, 3):
            out["mode"] = "one_shot" if n == 2 else ("fixed_rate" if call == _TIMER_METHODS[1] else "fixed_delay")
            first = _eval_ms(args[1], 1, site)
            if first is None and _DATE_ARG.match(args[1]):
                first = {"date": args[1]}
            out["initial_delay"] = need("initial delay", first, args[1])
            if n == 3:
                out["period"] = need("period", _eval_ms(args[2], 1, site), args[2])
        else:
            out["problems"].append("unrecognized %s arity %d" % (call, n))
    elif api == "task_scheduler":
        if call == _STPE_METHODS[0] and len(args) == 2:
            trig = _trigger_arg(args[1], site)
            if trig is not None:
                out["mode"] = "cron" if "cron" in trig else "fixed_rate"
                out["cron"] = need("cron", trig.get("cron"), args[1]) if "cron" in trig else None
                if "period" in trig:
                    out["period"] = need("period", trig["period"], args[1])
                    out["unit"] = trig["unit"]
            elif _DATE_ARG.match(args[1]):
                out.update(mode="one_shot", initial_delay={"date": args[1]})
            else:
                out["problems"].append("trigger %s" % args[1])
        elif call in _STPE_METHODS[1:] and len(args) in (2, 3):
            out["mode"] = "fixed_rate" if call == _STPE_METHODS[1] else "fixed_delay"
            if len(args) == 3:
                out["initial_delay"] = {"date": args[1]}
            out["period"] = need("period", _eval_ms(args[-1], 1, site), args[-1])
        else:
            out["problems"].append("unrecognized %s arity %d" % (call, len(args)))
    elif api == "configurer":
        if call == _REG_METHODS[0] and len(args) == 2:
            out["mode"] = "cron"
            out["cron"] = need("cron", _eval_cron(args[1], site), args[1])
        elif call in _REG_METHODS[1:3] and len(args) == 2:
            out["mode"] = "fixed_rate" if call == _REG_METHODS[1] else "fixed_delay"
            out["period"] = need("period", _eval_ms(args[1], 1, site), args[1])
        elif call == _REG_METHODS[3] and len(args) == 2:
            trig = _trigger_arg(args[1], site)
            if trig is None:
                out["problems"].append("trigger %s" % args[1])
            elif "cron" in trig:
                out.update(mode="cron", cron=need("cron", trig["cron"], args[1]))
            else:
                out.update(mode="fixed_rate", period=need("period", trig["period"], args[1]), unit=trig["unit"])
        else:
            out["problems"].append("unrecognized %s arity %d" % (call, len(args)))
    return out


def _key_timing(t: dict):
    """대상을 W_R 안에 실행하는 데 필요한 값(spec §5.3 externalized 정의): 크론 → 첫 지연 → 주기."""
    if t["cron"] is not None or t["mode"] == "cron":
        return t["cron"]
    if t["initial_delay"] is not None:
        return t["initial_delay"]
    return t["period"]


def _via(ctx, timing: dict):
    """출처 → 실제 실행 경로의 주입 수단 또는 None (spec §9.1 실행 경로 제약).
    Boot F7 은 앱 인자만 넘기므로 boot_property(@Value·Environment)만 바뀐다 — System.getProperty·getenv·Properties 파일은 None.
    비 Boot 크론(공백이 있는 문자열)은 JAVA_TOOL_OPTIONS 로 못 넘기므로 overlay_file·env 만 (ruling: cron via)."""
    src = timing.get("source") or {}
    via = config_sources.checked_via(ctx.adapter, src, timing.get("key"))
    if ctx.boot:
        return via if src.get("kind") == "boot_property" else None
    if "unit_ms" not in timing and via not in ("overlay_file", "env"):
        return None                                               # 크론 값(문자열) — 현재 비 Boot 에는 크론 등록 API 가 없어 방어 규칙(selftest 가 직접 고정)
    return via


def _overridable(ctx, timing) -> bool:
    return isinstance(timing, dict) and "source" in timing and _via(ctx, timing) is not None


def _externalized(ctx, t: dict) -> bool:
    return _overridable(ctx, _key_timing(t))


# ─── 실행 가능 대상(runnable)과 효과 ───

def _anon_run(text: str):
    """`new X(…) { … run() { BODY } … }` → BODY 원문 또는 None."""
    masked = _ds._mask(text)
    n = _ANON.search(masked)
    if not n:
        return None
    close = _ds._match(masked, n.end() - 1, "(", ")")
    blk = _dr._block_after(masked, close + 1)
    if not blk:
        return None
    inner = masked[blk[0]:blk[1] + 1]
    run = _dr._ANON_RUN.search(inner)
    if not run:
        return None
    ob = blk[0] + run.end() - 1
    return text[ob + 1:_ds._match(masked, ob, "{", "}")]


def _nested_run(cls, simple: str):
    """같은 파일의 중첩 클래스 simple 의 run()/call() 본문."""
    m = re.search(r"\bclass\s+%s\b" % re.escape(simple), cls.masked)
    brace = cls.masked.find("{", m.end()) if m else -1
    if brace < 0:
        return None
    end = _ds._match(cls.masked, brace, "{", "}")
    inner = cls.masked[brace:end + 1]
    run = _dr._ANON_RUN.search(inner)
    if not run:
        return None
    ob = brace + run.end() - 1
    return cls.src[ob + 1:_ds._match(cls.masked, ob, "{", "}")]


def _class_of(ctx, cls, simple: str):
    fqn = _detect._resolve_type(simple, cls.jc, ctx.src_root)
    return ctx.by_fqn.get(fqn) or next((c for c in ctx.classes if c.name == simple.split(".")[-1]), None)


def _runnable(ctx, site, expr: str, hops: int = 1) -> tuple:
    """(runnable {class, method}|None, [(cls, 메서드 dict)] 효과 시작점)."""
    cls, e = site["cls"], (expr or "").strip()
    ref = _METHOD_REF.fullmatch(e)
    if ref:
        holder, meth = ref.group(1), ref.group(2)
        if holder in ("this", cls.name, cls.fqn):
            target = cls
        else:
            typ, _init = _decl(holder, cls, site["mem"], site["pos"]) if re.fullmatch(r"\w+", holder) else (None, None)
            target = _class_of(ctx, cls, typ or holder)
        mm = target.method(meth) if target is not None else None
        return ({"class": target.fqn, "method": meth} if target is not None else None), ([(target, mm)] if mm is not None else [])
    if "->" in e:
        arrow = e.find("->")
        rest = e[arrow + 2:].strip()
        body = rest[1:-1] if rest.startswith("{") and rest.endswith("}") else rest
        return None, [(cls, {"name": "<lambda@%d>" % site["line"], "body": body})]
    new = _NEW_CLASS.match(e)
    if new:
        anon = _anon_run(e)
        if anon is not None:
            return None, [(cls, {"name": "<anon@%d>" % site["line"], "body": anon})]
        simple = new.group(1).split(".")[-1]
        target = _class_of(ctx, cls, new.group(1))
        if target is not None:
            mm = target.method("run") or target.method("call")
            return {"class": target.fqn, "method": mm["name"] if mm else "run"}, ([(target, mm)] if mm is not None else [])
        nested = _nested_run(cls, simple)
        if nested is not None:
            return {"class": "%s$%s" % (cls.fqn, simple), "method": "run"}, [(cls, {"name": "<%s.run>" % simple, "body": nested})]
        return None, []
    if re.fullmatch(r"(?:this\s*\.\s*)?\w+", e) and hops > 0:
        _typ, init = _decl(re.sub(r"^this\s*\.\s*", "", e), cls, site["mem"], site["pos"])
        if init:
            return _runnable(ctx, site, init, hops - 1)
    return None, []


def _texts(ctx, starts) -> list:
    app = SimpleNamespace(by_fqn=ctx.by_fqn, classes=ctx.classes, src_root=ctx.src_root)
    out = []
    for c, m in starts:
        for item in _dqp._job_texts(app, c, m):
            if item not in out:
                out.append(item)
    return out


# ─── 앱 컨텍스트 ───

class _Ctx:
    def __init__(self, root, src_root, parser, runtime: str, build: str, classes=None, proj=None):
        self.root, self.src_root, self.runtime, self.build = Path(root), Path(src_root), runtime, build or ""
        self.parser = parser
        self.classes = classes if classes is not None else _ds._index(self.src_root, parser)
        self.by_fqn = {c.fqn: c for c in self.classes}
        self.project = proj if proj is not None else scan_project(self.root)     # 4d §5.6: 레이아웃으로 스캔한 Project(None 이면 src/main/*)
        self.proj = proj
        self.index = config_sources.scan(self.project)
        self.all_origins = config_sources.all_origins(self.index) | {str(f) for f in self.project.files.values()}
        self.adapter = (registry.by_runtime(runtime) or registry.by_runtime("plain"))()
        self.boot = runtime == "boot"
        self.all_sites = []                                       # 프로젝트의 모든 등록 사이트 — 동거 판정용 (리뷰 #5)
        self._mains, self._quartz = {}, None
        for cls in self.classes:
            for mem in _members(cls):
                raw = _raw_sites(cls, mem)
                if not raw:
                    continue
                allowed = _allowed_boot(cls, mem) if self.boot else _allowed_plain(self, cls, mem)
                for k, s in enumerate(raw, 1):
                    s.update(ordinal=k, count=len(raw), entry=allowed)
                    s["name"] = "%s#%s@%d" % (cls.fqn, mem["name"], k)
                    self.all_sites.append(s)
        self.sites = [s for s in self.all_sites if s["entry"]]     # 진입점이 되는 사이트(등록 위치 조건, spec §5.3)
        for s in self.all_sites:
            s["timing"] = _timing(s)
            s["runnable"], starts = _runnable(self, s, s["args"][0] if s["args"] else "")
            s["texts"] = _texts(self, starts)
            s["eff"] = _dr._effects(s["texts"], self.src_root)
            s["urls"] = self._url_keys(s["texts"])

    def _url_keys(self, texts) -> list:
        keys = list(_dr._url_props(texts)) if self.boot else []
        if not self.boot:
            for k in config_sources.keys_used([t for _c, t in texts]):
                if config_sources.role_of(k) == "base_url" and k not in keys:
                    keys.append(k)
        return keys

    def quartz_cohabitants(self, main_fqn: str) -> list:
        """같은 main 이 시작하는 F5 Quartz Job → 동거 작업 (agent quartz_pause, spec §9.1 규칙은 detect_quartz_plain 과 같다)."""
        if self._quartz is None:
            self._quartz = []
            if self.parser is not None and any(forms.signal("F5", "factory") in c.src for c in self.classes):
                app = _dqp._App(self.root, self.src_root, self.parser, "plain", self.build, self.proj)
                guard_s = readiness.DEFAULT_TIMEOUT_S + WINDOW_S
                for job in app.jobs:
                    try:
                        info = registry.by_runtime("plain")().resident_main(self.project, {"quartz": {"site": job["sched"].get("site") or {}}})
                    except AmbiguousMain:
                        info = None
                    eff, urls, _t = _dqp._effects(app, job)
                    ok = job["trigger"] is not None and job["sched"]["sched_name"] is not None and not (job["post_start"] and _dqp._fires_soon(job, guard_s))
                    self._quartz.append((info.main if info is not None else None, {
                        "name": job["entry_name"], "form": "F5", "controllable": ok or job["trigger"] is None, "via": "agent" if ok else "none",
                        "effects": _dr._effects_json(eff, urls), "blocked_by": None,
                        "quartz": {"sched_name": job["sched"]["sched_name"], "job_key": job["job_key"]},
                        "_unknown": eff["db_calls"] and not eff["order"] and not urls, "_overrides": [], "_args": [], "_api": "quartz"}))
        return [dict(c) for m, c in self._quartz if m is None or m == main_fqn]

    def main_of(self, site):
        """F8: (MainInfo|None, 사유|None) — 사이트를 실행하는 main (spec §5.5)."""
        key = (site["cls"].fqn, site["mem"]["name"])
        if key not in self._mains:
            try:
                adapter = self.adapter if self.runtime == "plain" else registry.by_runtime("plain")()   # spring 런타임 Executor 는 form_unknown: 이지만 main 은 같은 규칙으로 찾는다
                info = adapter.resident_main(self.project, {"task": {"site": {"class": key[0], "method": key[1]}}})
                self._mains[key] = (info, None if info is not None else "trigger_unavailable: no main starts this scheduler (%s#%s)" % key)
            except AmbiguousMain as exc:
                self._mains[key] = (None, "runtime_unknown: %s" % exc)
        return self._mains[key]


def _site_json(s) -> dict:
    out = {"class": s["cls"].fqn, "method": s["mem"]["name"], "line": s["line"], "ordinal": s["ordinal"]}
    if s["in_lambda"]:
        out["in_lambda"] = True
    return out


def _trigger_kind(ctx, s) -> str:
    return "%s.%s" % (s["api"], "externalized" if _externalized(ctx, s["timing"]) else "hardcoded")


def _names(s) -> tuple:
    stem = entry_point.scheduled_file_stem(s["cls"].name, s["mem"]["name"])
    pascal = _ds._pascal(s["cls"].name) + _ds._pascal(s["mem"]["name"])
    if s["count"] > 1:
        stem, pascal = "%s-%d" % (stem, s["ordinal"]), "%s%d" % (pascal, s["ordinal"])
    return stem, pascal


def _timings(t: dict) -> list:
    return [(label, t[label]) for label in ("initial_delay", "period", "cron") if isinstance(t.get(label), dict)]


def _source_override(ctx, timing: dict, role: str):
    o = {"key": timing["key"], "source": dict(timing["source"]), "via": _via(ctx, timing), "role": role}
    if timing.get("format"):
        o["format"] = timing["format"]
    return o


def _far_arg(timing: dict) -> str:
    if timing.get("format") == "iso_duration":
        return "--%s=%s" % (timing["key"], FAR_ISO)
    return "--%s=%d" % (timing["key"], FAR_INT // max(1, int(timing.get("unit_ms") or 1)))


def _cohabitant(ctx, s, injection=None) -> dict:
    """사이트 s 를 동거 작업으로 본 판정 (spec §9.1): 재정의(첫 지연·등록기 크론) → agent suppress → 불가."""
    t = s["timing"]
    c = {"name": s["name"], "form": "F7" if ctx.boot else "F8", "controllable": True, "via": "none",
         "effects": _dr._effects_json(s["eff"], s["urls"]), "blocked_by": None, "site": _site_json(s), "trigger_kind": _trigger_kind(ctx, s),
         "_unknown": s["eff"]["db_calls"] and not s["eff"]["order"] and not s["urls"], "_overrides": [], "_args": []}
    key = _key_timing(t)
    if s["in_lambda"] or t["problems"]:
        c["controllable"] = False
    elif s["api"] == "configurer":
        if t["mode"] == "cron" and _overridable(ctx, key):
            c["via"] = "override"
            c["_overrides"].append(_source_override(ctx, key, "cohabitant_schedule"))
            c["_args"].append("--%s=%s" % (key["key"], CRON_DISABLED))
        else:
            c["controllable"] = False                             # 고정 비율·지연 등록기 작업은 기동 직후 첫 실행 — 재정의로도 agent 로도 막지 못한다
    elif _overridable(ctx, key) and key is not t["cron"] and key is t["initial_delay"]:
        c["via"] = "override"
        c["_overrides"].append(_source_override(ctx, key, "cohabitant_schedule"))
        c["_args"].append(_far_arg(key))
    else:
        c["via"] = "agent"
    if c["_args"]:
        c["disable_args"] = list(c["_args"])
    c["_api"] = s["api"]
    return c


def _to_agent(c: dict) -> None:
    """재정의 키가 대상·다른 동거 작업과 겹치는 동거 작업 → agent suppress, 쓸 수 없으면(등록기·람다) 통제 불가 (리뷰 #4)."""
    c["_overrides"], c["_args"] = [], []
    c.pop("disable_args", None)
    if c["_api"] in ("executor", "timer", "task_scheduler") and not (c.get("site") or {}).get("in_lambda"):
        c["via"] = "agent"
    else:
        c["controllable"], c["via"] = False, "none"


def _merge_cohabitants(cohabs: list, used: set) -> None:
    """동거 작업 재정의 키 충돌 해소 — used 는 대상이 이미 쓰는 키(제자리 갱신)."""
    for c in cohabs:
        keys = [o["key"] for o in c.get("_overrides") or []]
        if c.get("via") == "override" and any(k in used for k in keys):
            _to_agent(c)
        used.update(o["key"] for o in c.get("_overrides") or [])


def _strip(c: dict) -> dict:
    return {k: v for k, v in c.items() if not k.startswith("_")}


# ─── 진입점 조립 ───

def _external(ctx, s, origins, reasons) -> dict:
    """(external_isolation, external_hosts, lock_key) — spec §6.3."""
    urls = s["urls"]
    hosts = config_sources.external_hosts(ctx.index, origins)
    lock_key = None
    if hosts:
        aliases = config_sources.wiremock_aliases(hosts)
        if ctx.boot:
            reasons.append("external_url_hardcoded: HTTP URL literal %s in task %s (Boot F7 runs outside the sandbox)" % (", ".join(hosts), s["name"]))
        elif len(hosts) == 1 and len(aliases) == 1:
            lock_key = "bbtg.wiremock.host:%s:%d" % (aliases[0], config_sources.WIREMOCK_PORT)
        else:
            reasons.append("external_url_hardcoded: HTTP URL literal %s in task %s (only one http host on port %d can be aliased to WireMock)"
                           % (", ".join(hosts), s["name"], config_sources.WIREMOCK_PORT))
    mode = "lock" if lock_key else ("url_prefix" if urls else "none")
    return {"mode": mode, "url_properties": list(urls), "source": "detect_executor"}, hosts, lock_key


def _db_overrides(ctx, s, origins, reasons) -> tuple:
    """비 Boot: 효과 코드가 읽는 DB 키 → overrides·isolation.components.business (spec §8.1)."""
    keys = [k for k in config_sources.keys_used([t for _c, t in s["texts"]]) if config_sources.role_of(k) in _DB_ROLES]
    comp = {"url_key": None, "user_key": None, "password_key": None}
    ovs = []
    for key in keys:
        role = config_sources.role_of(key)
        slot = {"db_url": "url_key", "db_user": "user_key", "db_password": "password_key"}[role]
        info = config_sources.resolve(ctx.index, key, ctx.all_origins)
        if info is None or comp[slot] is not None:
            continue
        comp[slot] = key
        ovs.append({"key": key, "source": info["source"], "via": config_sources.checked_via(ctx.adapter, info["source"], key), "role": role})
    url_ov = next((o for o in ovs if o["role"] == "db_url"), None)
    comp["via"] = url_ov["via"] if url_ov else None
    uses_db = bool(s["eff"]["order"]) or s["eff"]["db_calls"] or bool(keys)
    if uses_db and (url_ov is None or url_ov["via"] is None):
        if any(_dqp._JDBC_LIT.search(t or "") for _c, t in s["texts"]):
            reasons.append("jdbc_url_hardcoded: business datasource URL is hardcoded (task %s)" % s["name"])
        else:
            reasons.append("config_source_dynamic: business datasource URL source not resolved statically (task %s)" % s["name"])
    return ovs, ({"business": {k: v for k, v in comp.items() if v is not None}} if uses_db else {})


def _readiness_facts(ctx, s, main, agent) -> dict:
    facts = {"agent": agent_plan.fires_target(agent), "listen_port": None, "quartz_jdbc": None, "log_literal": None}
    main_cls = ctx.by_fqn.get(main.main) if main is not None else None
    main_mem = next((m for m in _members(main_cls) if m["name"] == "main"), None) if main_cls is not None else None
    if main_mem is None:
        return facts
    body = main_mem["body"]
    facts["listen_port"] = _dqp._listen_port(body)
    if main_cls is s["cls"] and s["mem"]["name"] == "main":
        anchor = s["pos"]
    else:
        call = re.search(r"(?<![\w])%s\s*\(" % re.escape(s["mem"]["name"]), _ds._mask(body))
        anchor = call.end() if call else None
    if anchor is not None:
        for m in _dqp._PRINT.finditer(body, anchor):
            if readiness.literal_prefix(m.group(1)):
                facts["log_literal"] = m.group(1)
                break
    return facts


def _boot_cohabitants(ctx, s, injection) -> tuple:
    """Boot F7 대상의 4a 동거 작업(F6a 루프·F1r Runner·@Scheduled·Boot Quartz).
    F7 은 프로퍼티 경로(`scheduled` 서비스)로 돌므로 하드코딩 @Scheduled(F6c)는 NoopTaskScheduler 로도, agent(앱 프레임 없음)로도 막지 못한다
    → 통제 불가(ruling, spec §9.1 실행 경로 제약). 서비스는 scheduled 그대로."""
    loops = _dr._loops(ctx.classes)
    blocked = _dr.blocking(loops, ctx.classes)
    _se, sched_internals = _ds._coexisting_scheduled(ctx.classes, None)
    quartz_jobs = _ds._quartz_jobs(ctx.classes, ctx.src_root)
    coh, disable, service = _dr._cohabitants(None, loops, ctx.classes, ctx.src_root, sched_internals, quartz_jobs, dict(injection, supported=False), blocked)
    for c in coh:
        c["via"] = "override" if c["controllable"] else "none"
    return coh, disable, service, blocked


def _build(ctx, s, isolation=None) -> dict:
    cls, mem, t = s["cls"], s["mem"], s["timing"]
    warnings, reasons = [], []
    stem, pascal = _names(s)
    tkind = _trigger_kind(ctx, s)
    ext = _externalized(ctx, t)
    if t["problems"]:
        reasons.append("trigger_unavailable: timing expression not static (%s) at %s:%d" % ("; ".join(t["problems"]), cls.name, s["line"]))
    if s["api"] == "configurer" and not ext:
        reasons.append("trigger_unavailable: %s task with a hardcoded trigger cannot be overridden (%s)" % (_CONFIGURER, s["name"]))
    if s["in_lambda"]:
        reasons.append("trigger_unavailable: registration inside lambda or anonymous class body (%s:%d)" % (cls.name, s["line"]))
    if any(o is not s and o["cls"].fqn == cls.fqn and o["mem"]["name"] == mem["name"] and o["line"] == s["line"] for o in ctx.all_sites):
        reasons.append("trigger_unavailable: multiple registrations on one source line (%s.%s:%d) — the agent identifies sites by (class, method, line)"
                       % (cls.name, mem["name"], s["line"]))
    # ── 효과 ──
    eff, urls, texts = s["eff"], s["urls"], s["texts"]
    target, others = _dr._target(eff, urls, _dr._url_call(texts)) if texts else (None, [])
    origins = {str(c.path) for c, _t in texts} | {str(cls.path)}
    # ── 재정의 ──
    overrides, trig_args = [], []
    for label, timing in _timings(t):
        if "source" not in timing:
            continue
        if _overridable(ctx, timing):
            overrides.append(_source_override(ctx, timing, "schedule"))
        else:
            warnings.append("%s key %s (source %s) is not overridable on this launch path — treated as hardcoded" % (label, timing["key"], timing["source"].get("kind")))
    key = _key_timing(t)
    if not ctx.boot and key is t["cron"] and isinstance(key, dict) and "source" in key and not ext:
        reasons.append("trigger_unavailable: cron key %s can only be overridden via overlay_file or env (values with spaces cannot go through JAVA_TOOL_OPTIONS)"
                       % key["key"])
    if ext:
        if key is t["cron"]:
            trig_args.append("--%s=${FIRE_CRON}" % key["key"])
        elif key is t["initial_delay"]:
            trig_args.append("--%s=%s" % (key["key"], "PT0S" if key.get("format") == "iso_duration" else "0"))
    period = t["period"] if isinstance(t["period"], dict) else {}
    period_override = ("--%s=${PERIOD_MS}" % period["key"]) if (_overridable(ctx, period) and period.get("format") == "ms"
                                                                  and period.get("unit_ms") == 1) else None
    # ── 동거 작업 ──
    main, main_reason = (None, None)
    if ctx.boot:
        injection = _ds._injection(ctx.root, ctx.build, warnings)
        coh, disable, service, blocked = _boot_cohabitants(ctx, s, injection)
        peers = [o for o in ctx.all_sites if o is not s]
    else:
        injection, disable, service, blocked = {}, [], None, {}
        coh = []
        main, main_reason = ctx.main_of(s)
        if main_reason:
            reasons.append(main_reason)
        peers = []
        for o in ctx.all_sites:
            if o is s or main is None:
                continue
            o_main = ctx.main_of(o)[0]
            if o_main is not None and o_main.main == main.main:
                peers.append(o)
            elif o_main is None and not o["entry"]:
                peers.append(o)                                   # main 을 정할 수 없는 등록(요청 처리 중 등록 등) — 같은 JVM 일 수 있다 → 통제 불가로 본다
    exec_coh = []
    for o in peers:
        c = _cohabitant(ctx, o)
        if not ctx.boot and not o["entry"] and ctx.main_of(o)[0] is None:
            c["controllable"], c["via"], c["_overrides"], c["_args"] = False, "none", [], []
            c.pop("disable_args", None)
        exec_coh.append(c)
    _merge_cohabitants(exec_coh, {o["key"] for o in overrides})
    if not ctx.boot and main is not None:
        exec_coh += ctx.quartz_cohabitants(main.main)
        exec_coh += _cron_main().f8_cohabitants(ctx.root, main.main, ctx.project)   # F9 등록: cron 라이브러리 → agent *_suppress, 자체 루프 → 통제 불가
    for c in exec_coh:
        coh.append(c)
        for ov in c.get("_overrides") or []:
            if ov["key"] not in {x["key"] for x in overrides}:
                overrides.append(ov)
        disable += c.get("_args") or []
    # ── 외부·DB ──
    ext_iso, hosts, lock_key = _external(ctx, s, origins, reasons)
    if ctx.boot:
        db_ovs = [{"key": "spring.datasource.url", "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "db_url"}]
        base_ovs = [{"key": u, "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "base_url"} for u in urls]
        props = _ds._load_props(ctx.root, project=ctx.proj)
        quartz_present = bool(_ds._quartz_jobs(ctx.classes, ctx.src_root)) or "quartz" in ctx.build.lower()
        iso = _ds._isolation(ctx.root, ctx.classes, props, ctx.build, cls, None, quartz_present, isolation, warnings)
    else:
        db_ovs, comps = _db_overrides(ctx, s, origins, reasons)
        base_ovs = []
        for u in urls:
            info = config_sources.resolve(ctx.index, u, ctx.all_origins)
            if info is not None:
                base_ovs.append({"key": u, "source": info["source"], "via": config_sources.checked_via(ctx.adapter, info["source"], u), "role": "base_url"})
        iso = {"mode": "db_per_test", "supported": True, "reason": None, "components": comps}
        for r in config_sources.entry_reasons(ctx.index, origins, db_ovs + base_ovs):
            if not r.startswith(("external_url_hardcoded:", "jdbc_url_hardcoded:")) and r != "config_source_dynamic: DB URL source not resolved statically":
                reasons.append(r)
    all_ovs = db_ovs + base_ovs + [o for o in overrides if o["key"] not in {x["key"] for x in db_ovs + base_ovs}]
    if ctx.boot:
        trig_args += ["--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false"]
    trigger = {"kind": tkind, "api": s["api"], "mode": t["mode"], "paths": [] if reasons else (["property"] if ext else ["agent"]),
               "property_path": "supported" if ext else "unsupported", "prefer": "property" if ext else "agent", "unsupported_reason": None,
               "alternatives": [], "extra_await_seconds": 0, "overrides": list(dict.fromkeys(trig_args[:1] + disable + trig_args[1:])),
               "period_override": period_override}
    if ctx.boot:
        trigger["service"] = service
    task = {"api": s["api"], "call": s["call"], "site": _site_json(s), "runnable": s["runnable"], "mode": t["mode"],
            "initial_delay": t["initial_delay"], "unit": t["unit"]}
    task["cron" if t["mode"] == "cron" else "period"] = t["cron"] if t["mode"] == "cron" else t["period"]
    start_cls = (s["runnable"] or {}).get("class") or cls.fqn
    start_m = (s["runnable"] or {}).get("method") or mem["name"]
    entry = {"kind": "executor_task", "name": s["name"], "source_file": str(cls.path), "file_stem": stem, "pascal_name": pascal,
             "task": task, "site": dict(task["site"]), "trigger": trigger,
             "start_method": {"class": start_cls, "method": start_m, "signature": "void %s()" % start_m, "async": False, "transactional": False},
             "overrides": all_ovs, "effects": _dr._effects_json(eff, urls),
             "observe": {"target": target, "others": others, "window_s": WINDOW_S, "min_effects": MIN_EFFECTS},
             "cohabitants": [_strip(c) for c in coh], "cohabitants_uncontrolled": sorted(c["name"] for c in coh if not c["controllable"]),
             "injection": dict(injection), "isolation": iso,
             "parallel_safety": _ds._parallel_safety([{"name": x.upper(), "access": _dr._ps_access(eff["kinds"][x])} for x in eff["order"]]),
             "input_axes": [], "external_isolation": ext_iso, "generation": "supported", "generation_reasons": [], "warnings": warnings}
    if hosts:
        entry["external_hosts"] = hosts
    if lock_key:
        entry["lock_key"] = lock_key
    if ctx.boot:
        entry["coexisting"] = _ds._coexisting_scheduled(ctx.classes, None)[0] + _ds._coexisting_quartz(_ds._quartz_jobs(ctx.classes, ctx.src_root), _ds._load_props(ctx.root, project=ctx.proj), None)[0]
    else:
        entry["launch"] = {"runtime_main": main.to_json() if main is not None else None}
    # ── agent 계획 (spec §4.4) — 등록기 작업은 앱 프레임 없이 등록되므로 대상 fire 를 계획하지 않는다 ──
    plan_entry = entry if s["api"] != "configurer" else dict(entry, trigger=dict(trigger, kind="configurer.externalized"))
    agent = agent_plan.plan(plan_entry, entry["cohabitants"])
    entry["injection"]["mode"] = "agent" if agent else "none"
    if agent:
        entry["agent"] = agent
    for r in agent_plan.reasons(plan_entry if agent is None else dict(plan_entry, agent=agent), ctx.root):
        if "lambda" in r and s["in_lambda"]:
            continue                                                   # 같은 사실을 위에서 이미 적었다
        reasons.append(r)
    # ── 효과·동거 판정 ──
    if target is None:
        reasons.append("trigger_unavailable: no observable effect in task %s (reads only, or no DB/HTTP write within the runnable's calls)" % s["name"])
    else:
        for c in coh:
            if not c["controllable"] and _dr._overlaps(target, c):
                reasons.append("coexisting_conflict: %s may write the same effect (%s)" % (c["name"], target.get("table") or target.get("url_property")))
    # ── 준비 신호 (비 Boot) ──
    if ctx.runtime == "plain":                                # spring 런타임 Executor 는 form_unknown: 하나로 충분하다(F7 은 Boot, F8 은 plain)
        entry["readiness"] = readiness.select(entry, ctx.root, _readiness_facts(ctx, s, main, agent))
        if entry["readiness"] is None:
            reasons.append(readiness.UNKNOWN_REASON)
        db_reasons = [r for r in reasons if r.startswith(("jdbc_url_hardcoded:", "config_source_dynamic:"))]
        if db_reasons:
            entry["isolation"].update({"supported": False, "reason": db_reasons[0]})
    if not ctx.boot and ctx.runtime != "plain":
        reasons = [r for r in reasons if not r.startswith(("config_source_dynamic:", "jdbc_url_hardcoded:", "trigger_unavailable: no main"))]
    for r in reasons:
        forms.add_reason(entry, r)
    if ctx.boot:
        _dr.apply_blocking([entry], blocked)
    if entry["generation_reasons"]:
        trigger["paths"] = []
        trigger["unsupported_reason"] = entry["generation_reasons"][0]
    return entry


# ─── 공개 API ───

def list_row(task: dict) -> dict:
    """`--list` 행: {kind, name, source_file, file_stem, trigger_kind, site_line, task.site} + 동거·생성 판정."""
    site = (task.get("task") or {}).get("site") or task.get("site") or {}
    row = {"kind": "executor_task", "name": task.get("name"), "source_file": task.get("source_file"), "file_stem": task.get("file_stem"),
           "trigger_kind": (task.get("trigger") or {}).get("kind") or task.get("trigger_kind"), "site_line": site.get("line"),
           "task": {"site": dict(site)}}
    for k in ("cohabitants_uncontrolled", "generation", "generation_reasons"):
        if k in task:
            row[k] = task[k]
    return {k: row[k] for k in _LIST_KEYS if k in row}


def scan(project, src_root, parser, runtime: str, proj=None) -> list:
    """사이트별 요약(분석 전) — [{kind, name, trigger_kind, source_file, site_line}]. proj: 레이아웃으로 스캔한 Project(None 이면 scan_project)."""
    LAST_WARNINGS.clear()
    ctx = _Ctx(project, src_root, parser, runtime, "", proj=proj)
    return [{"kind": "executor_task", "name": s["name"], "trigger_kind": _trigger_kind(ctx, s), "source_file": str(s["cls"].path), "site_line": s["line"]}
            for s in ctx.sites]


def rows(project, src_root, parser, runtime: str, build: str, proj=None) -> list:
    """`--list` 행 재료 — 사이트마다 분석한 결과의 list_row (생성 판정 포함)."""
    LAST_WARNINGS.clear()
    ctx = _Ctx(project, src_root, parser, runtime, build, proj=proj)
    return [list_row(_build(ctx, s)) for s in ctx.sites]


def analyze(name: str, project, src_root, parser, runtime: str, build: str, root=None, isolation=None, proj=None) -> dict:
    """`--executor "<FQN>#<method>@<k>"` 진입점 batch-map. 없으면 detect.JobNotFound (cli 가 exit 1)."""
    LAST_WARNINGS.clear()
    ctx = _Ctx(root or project, src_root, parser, runtime, build, proj=proj)
    s = next((x for x in ctx.sites if x["name"] == name), None)
    if s is None:
        raise _detect.JobNotFound("Executor task not found: %s (known: %s)" % (name, ", ".join(x["name"] for x in ctx.sites) or "-"))
    return _build(ctx, s, isolation)


def f6a_cohabitants(root, src_root, classes, build: str = "", proj=None) -> list:
    """F6a(4a 상주 루프) 대상의 F7 동거 작업 — 4a 루프 테스트는 agent 를 쓰지 않으므로 통제 불가(via none)로 둔다(효과 겹침 판정만)."""
    ctx = _Ctx(root, src_root, None, "boot", build, classes=classes, proj=proj)
    out = []
    for s in ctx.all_sites:
        c = _cohabitant(ctx, s)
        out.append({"name": c["name"], "form": "F7", "controllable": False, "via": "none", "effects": c["effects"], "blocked_by": None,
                    "_unknown": c["_unknown"]})
    return out


def _scheduled_tables(ctx, name: str) -> list:
    fqn, _h, meth = name.partition("#")
    c = ctx.by_fqn.get(fqn)
    m = c.method(meth) if c is not None else None
    if m is None:
        return []
    return [t["name"].lower() for t in _ds._method_tables(c, m, ctx.classes, ctx.src_root) if t.get("access") not in ("read", None)]


def _f6a_loop_cohabitants(ctx) -> list:
    """앱의 F6a 상주 루프(4a) — 스케줄러가 없어 agent·재정의로 막을 수 없다(통제 불가, via none). 효과 겹침 판정 재료만 싣는다 (task-19 #3)."""
    loops = _dr._loops(ctx.classes)
    blocked = _dr.blocking(loops, ctx.classes)
    out = []
    for loop in loops:
        texts = _dr._scope_texts(loop["scope"], loop["cls"], ctx.classes, ctx.src_root)
        eff, urls = _dr._effects(texts, ctx.src_root), _dr._url_props(texts)
        out.append({"name": loop["name"], "form": "F6a", "controllable": False, "via": "none", "effects": _dr._effects_json(eff, urls),
                    "blocked_by": blocked.get(loop["name"]), "_unknown": eff["db_calls"] and not eff["order"] and not urls})
    return out


def _scheduled_verdict(ctx, name: str, used=()) -> tuple:
    """@Scheduled 대상의 F7 동거 판정 → (cohabitants, reasons). 대상의 재정의 키와 겹치는 동거 재정의는 agent 로 돌린다.
    F6a 상주 루프도 동거로 넣는다 — 통제 불가이므로 효과가 겹치면 coexisting_conflict:, 아니면 cohabitants_uncontrolled (task-19 #3)."""
    coh = [_cohabitant(ctx, s) for s in ctx.all_sites]
    _merge_cohabitants(coh, set(used or ()))
    coh += _f6a_loop_cohabitants(ctx)
    tables = set(_scheduled_tables(ctx, name))
    reasons = []
    for c in coh:
        writes = {t["name"].lower() for t in c["effects"]["tables"] if t.get("access") not in ("read", None)}
        if not c["controllable"] and (c["_unknown"] or tables & writes):
            reasons.append("coexisting_conflict: %s may write the same effect (%s)" % (c["name"], ", ".join(sorted(tables & writes)) or "unknown"))
    return coh, reasons


def augment_scheduled(job: dict, root, src_root, parser, build: str, proj=None) -> dict:
    """Boot @Scheduled 대상(F6b·F6c) batch-map 에 F7 동거 작업(agent suppress)을 더한다 (spec §9.1, REQ-542a). F7 사이트가 없으면 그대로."""
    ctx = _Ctx(root, src_root, parser, "boot", build, proj=proj)
    if not ctx.all_sites:
        return job
    used = {a[2:].split("=", 1)[0] for a in (job.get("trigger") or {}).get("overrides") or [] if a.startswith("--")}
    coh, reasons = _scheduled_verdict(ctx, job.get("name", ""), used)
    job["cohabitants"] = [_strip(c) for c in coh]
    job["cohabitants_uncontrolled"] = sorted(c["name"] for c in coh if not c["controllable"])
    agent = agent_plan.plan(job, job["cohabitants"])
    if isinstance(job.get("injection"), dict):
        job["injection"]["mode"] = "agent" if agent else "none"
    if agent:
        job["agent"] = agent
        reasons += agent_plan.reasons(dict(job, agent=agent), ctx.root)
    for r in reasons:
        forms.add_reason(job, r)
    return job


def annotate_scheduled_rows(rows_: list, root, src_root, parser, build: str, proj=None) -> None:
    """`--list` 의 @Scheduled 행에 F7 동거 판정을 싣는다(F7 사이트가 있을 때만 — 그 밖의 앱 행은 그대로, REQ-594)."""
    targets = [r for r in rows_ if r.get("kind") == "scheduled_method"]
    if not targets:
        return
    ctx = _Ctx(root, src_root, parser, "boot", build, proj=proj)
    if not ctx.all_sites:
        return
    for r in targets:
        _coh, reasons = _scheduled_verdict(ctx, r.get("name", ""))
        r.setdefault("generation", "supported")
        r.setdefault("generation_reasons", [])
        for reason in reasons:
            forms.add_reason(r, reason)
