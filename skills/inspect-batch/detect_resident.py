#!/usr/bin/env python3
"""F6a — Boot 앱이 기동 직후 시작해 스스로 끝나지 않는 루프 (spec §6.3).

후보(초기화 메서드 · Runner.run · Ready 리스너) → 루프(본문, 또는 스레드 인계 람다·메서드 참조. 1단계 호출까지)
→ 기동 차단 그래프 → 관측 대상(observe.target) → 동거 작업(무력화 가능 여부·효과 겹침).
형태 리터럴(어노테이션·인터페이스·이벤트 이름)은 common_lib.forms 의 F6a 신호에서만 읽는다(형태 lint).
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import config_sources, entry_point, forms  # noqa: E402
from common_lib.runtime_adapters.base import match_brace  # noqa: E402

LAST_WARNINGS: list = []
WINDOW_S, MIN_EFFECTS = 60, 1
LOWEST = 2 ** 31 - 1                 # @Order 없음 = Ordered.LOWEST_PRECEDENCE
_SIG = forms.FORMS["F6a"].signals


def _load_ds():
    mod = sys.modules.get("ib_detect_sched")             # cli.py 가 먼저 로드한다; 단독 import 시 여기서
    if mod is None:
        spec = importlib.util.spec_from_file_location("ib_detect_sched", Path(__file__).with_name("detect_sched.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["ib_detect_sched"] = mod
        spec.loader.exec_module(mod)
    return mod


_ds = _load_ds()
_detect = _ds._detect


def _ann(name: str):
    return re.compile(r"@(?:[\w.]+\.)?%s\b" % re.escape(name))


_POST = _ann(_SIG["post_construct"])
_PRE_DESTROY = _ann(_SIG["pre_destroy"])
_EVENT_ANN = _ann(_SIG["event_listener"])
_EVENT = re.compile(r"@(?:[\w.]+\.)?%s\s*\(\s*(?:classes\s*=\s*|value\s*=\s*)?\{?\s*(?:[\w.]+\.)?%s\s*\.\s*class"
                    % (re.escape(_SIG["event_listener"]), re.escape(_SIG["ready_event"])))
_APP_LISTENER = re.compile(r"\b%s\s*<\s*(?:[\w.]+\.)?%s\s*>" % (re.escape(_SIG["app_listener"]), re.escape(_SIG["ready_event"])))
_ORDER = re.compile(r"@(?:[\w.]+\.)?%s\s*\(\s*(?:value\s*=\s*)?(-?\d+)\s*\)" % re.escape(_SIG["order"]))
_LOOP = re.compile(r"\bwhile\s*\(\s*true\s*\)|\bfor\s*\(\s*;\s*;\s*\)"
                   r"|\bwhile\s*\(\s*!\s*Thread\s*\.\s*currentThread\s*\(\s*\)\s*\.\s*isInterrupted\s*\(\s*\)\s*\)|\bwhile\s*\(\s*(?:this\s*\.\s*)?(\w+)\s*\)")
_HANDOFF = re.compile(r"\bnew\s+Thread\s*\(|\.\s*(?:submit|execute)\s*\(|\bCompletableFuture\s*\.\s*runAsync\s*\("
                      r"|\bThread\s*\.\s*startVirtualThread\s*\("
                      r"|\bThread\s*\.\s*of(?:Virtual|Platform)\s*\(\s*\)(?:\s*\.\s*\w+\s*\([^()]*\))*?\s*\.\s*start\s*\(")
_NON_EXECUTOR_TYPE = re.compile(r"^\w*Template$")             # TransactionTemplate·JdbcTemplate·RestTemplate … — 콜백을 호출 스레드에서 실행한다
_ANON_CLASS = re.compile(r"\bnew\s+[\w.]+(?:\s*<[^>]*>)?\s*\(")
_ANON_RUN = re.compile(r"\b(?:run|call)\s*\(\s*\)\s*(?:throws\s+[\w.,\s]+)?\{")
_SLEEP = re.compile(r"(?:\bThread\s*\.\s*sleep|\bTimeUnit\s*\.\s*(\w+)\s*\.\s*sleep|\b(\w+)\s*\.\s*sleep)\s*\(\s*([^()]+?)\s*\)")
_CATCH_INTERRUPTED = re.compile(r"\bcatch\s*\(([^)]*)\)\s*\{")
_SHUTDOWN_HOOK = re.compile(r"\baddShutdownHook\s*\(")
_VALUE_FIELD = re.compile(r"@Value\s*\(\s*\"\$\{([^}:]+)(?::([^}]*))?\}\"\s*\)\s*(?:private\s+|protected\s+|public\s+)?(?:final\s+)?[\w<>]+\s+(\w+)")
_SQL_INSERT = re.compile(r"\bINSERT\s+(?:IGNORE\s+)?INTO\s+[`\"]?(\w+)", re.I)
_SQL_UPDATE = re.compile(r"\bUPDATE\s+[`\"]?(\w+)[`\"]?\s+SET\s+(.*?)(?:\bWHERE\b|$)", re.I | re.S)
_SQL_DELETE = re.compile(r"\bDELETE\s+FROM\s+[`\"]?(\w+)", re.I)
_SQL_FROM = re.compile(r"\bFROM\s+[`\"]?(\w+)", re.I)
_CONST_SET = re.compile(r"^\s*(\w+)\s*=\s*('(?:[^']|'')*'|-?\d+)\s*$")
_TS_SET = re.compile(r"^\s*(\w+)\s*=\s*(?:NOW|CURRENT_TIMESTAMP|SYSDATE|UTC_TIMESTAMP|LOCALTIMESTAMP)\b", re.I)
_URL_SUFFIX = re.compile(r"\b\w*(?:[Uu]rl|URL)\w*\s*\+\s*\"(/[^\"]*)\"")
_HTTP_VERB = re.compile(r"\.\s*(POST|PUT|PATCH|DELETE|GET)\s*\(|\b(post|put|patch|delete|get)For\w+\s*\(")
_LIST_KEYS = ("kind", "name", "source_file", "file_stem", "loop", "observe", "effects", "cohabitants_uncontrolled", "generation", "generation_reasons")


def _order(text: str):
    m = _ORDER.search(text or "")
    return int(m.group(1)) if m else None


def _ready_param(m: dict) -> bool:
    return any(re.search(r"(?:^|\.)%s$" % re.escape(_SIG["ready_event"]), (p.get("type") or "").strip()) for p in m.get("params") or [])


def _candidates(classes) -> list:
    """(hook, cls, method, order): 초기화 메서드 · Runner.run · Ready 리스너 (spec §6.3). 어노테이션·인터페이스 이름은 _SIG 에서만 읽는다."""
    out = []
    for cls in classes:
        runner = bool(set(cls.implements) & set(_SIG["runners"]))
        cls_order = _order(cls.annots)
        for m in cls.methods:
            ann = " ".join(m["annotations"])
            if _POST.search(ann):
                out.append(("post_construct", cls, m, cls_order))
            elif runner and m["name"] == "run":
                out.append(("runner", cls, m, cls_order))
            elif _EVENT.search(ann) or (_EVENT_ANN.search(ann) and _ready_param(m)):
                out.append(("ready", cls, m, _order(ann) if _order(ann) is not None else cls_order))
            elif m["name"] == "onApplicationEvent" and _APP_LISTENER.search(cls.src):
                out.append(("ready", cls, m, cls_order))
    return out


# ─── 구조 헬퍼 (주석·문자열을 지운 같은 길이 텍스트 위에서 위치를 구하고 원문을 자른다) ───

def _blank(text: str, a: int, b: int) -> str:
    return text[:a] + "".join("\n" if ch == "\n" else " " for ch in text[a:b]) + text[b:]


def _block_after(masked: str, pos: int):
    """pos 뒤 첫 비공백이 `{` 이면 (여는 위치, 닫는 위치), 아니면 None."""
    j = pos
    while j < len(masked) and masked[j].isspace():
        j += 1
    if j < len(masked) and masked[j] == "{":
        return j, _ds._match(masked, j, "{", "}")
    return None


def _blank_blocks(masked: str, rx, after_paren: bool, keep=None) -> str:
    """rx 매치(괄호 인자가 있으면 그 뒤) 바로 다음 `{…}` 블록을 지운다. keep(match) 가 False 인 매치는 건너뛴다."""
    pos = 0
    while True:
        m = rx.search(masked, pos)
        if m is None:
            return masked
        pos = m.end()
        if keep is not None and not keep(m):
            continue
        end = _ds._match(masked, m.end() - 1, "(", ")") + 1 if after_paren else m.end()
        blk = _block_after(masked, end) if not masked[m.end() - 1:m.end()] == "{" else (m.end() - 1, _ds._match(masked, m.end() - 1, "{", "}"))
        if blk:
            masked = _blank(masked, blk[0], blk[1] + 1)


_NESTED_LOOP = re.compile(r"\b(?:while|for|switch)\s*\(")
_DO = re.compile(r"\bdo\s*\{")
_LAMBDA_BLOCK = re.compile(r"->\s*\{")


def _local_scopes_blanked(masked: str, for_break: bool) -> str:
    """루프 본문에서 그 루프를 끝내지 않는 break/return 위치를 지운다: 람다·익명 클래스 본문, InterruptedException catch,
    (break 만) 중첩 루프·switch."""
    masked = _blank_blocks(masked, _LAMBDA_BLOCK, False)
    masked = _blank_blocks(masked, _ANON_CLASS, True)
    masked = _blank_blocks(masked, _CATCH_INTERRUPTED, False, keep=lambda m: "InterruptedException" in m.group(1))
    if for_break:
        masked = _blank_blocks(masked, _NESTED_LOOP, True)
        masked = _blank_blocks(masked, _DO, False)
    return masked


def _exits(masked_body: str) -> bool:
    """루프 본문에 그 루프를 끝내는 최상위 break 또는 return 이 있는가 (spec §6.3 '종료 조건 없는 루프')."""
    return bool(re.search(r"\bbreak\b", _local_scopes_blanked(masked_body, True))
                or re.search(r"\breturn\b", _local_scopes_blanked(masked_body, False)))


def _class_level(cls) -> str:
    """클래스 본문 중 멤버 선언 수준(깊이 1)만 남긴 마스크 텍스트 — 필드 선언 판정용."""
    masked = cls.masked
    m = re.search(r"\b(?:class|interface|enum|record)\s+%s\b" % re.escape(cls.name), masked)
    start = masked.find("{", m.end()) if m else -1
    if start < 0:
        return ""
    out, depth = [], 0
    for ch in masked[start:]:
        if ch == "{":
            depth += 1
            out.append(" ")
        elif ch == "}":
            depth -= 1
            out.append(" ")
            if depth == 0:
                break
        else:
            out.append(ch if depth == 1 else " ")
    return "".join(out)


def _hook_spans(masked_body: str) -> list:
    return [(h.end() - 1, _ds._match(masked_body, h.end() - 1, "(", ")")) for h in _SHUTDOWN_HOOK.finditer(masked_body)]


def _running_flag(var: str, cls) -> bool:
    """while(<var>) 가 종료 조건 없는 루프인가: <var> 가 boolean 필드이고, `= true` 를 뺀 모든 대입이 종료 훅(소멸 콜백 메서드 _SIG["pre_destroy"] 또는
    shutdown 훅 인자) 안에 있다 (spec §6.3)."""
    if not re.search(r"\b(?:boolean|Boolean)\s+%s\s*[;=]" % re.escape(var), _class_level(cls)):
        return False
    assign = re.compile(r"(?<![.\w])(?:this\s*\.\s*)?%s\s*=(?!=)(?!\s*true\b)" % re.escape(var))   # = true 는 루프를 끝내지 않는다
    for mm in cls.methods:
        masked = _ds._mask(mm["body"])
        hits = [a.start() for a in assign.finditer(masked)]
        if not hits or _PRE_DESTROY.search(" ".join(mm["annotations"])):
            continue
        spans = _hook_spans(masked)
        if not all(any(a < pos < b for a, b in spans) for pos in hits):
            return False
    return True


def _loop_pattern(text: str, cls):
    """첫 종료 조건 없는 루프 → (pattern, 루프 본문 원문) 또는 None."""
    masked = _ds._mask(text or "")
    for m in _LOOP.finditer(masked):
        if m.group(1) is None:
            s = m.group(0)
            pat = "while_true" if "true" in s else ("for_ever" if s.startswith("for") else "while_not_interrupted")
        elif _running_flag(m.group(1), cls):
            pat = "while_flag"
        else:
            continue
        blk = _block_after(masked, m.end())
        if blk:
            body, mbody = text[blk[0] + 1:blk[1]], masked[blk[0] + 1:blk[1]]
        else:
            semi = masked.find(";", m.end())
            semi = len(masked) if semi < 0 else semi + 1
            body, mbody = text[m.end():semi], masked[m.end():semi]
        if _exits(mbody):
            continue
        return pat, body
    return None


def _same_class_calls(text: str, cls, exclude) -> list:
    out = []
    for name in dict.fromkeys(re.findall(r"(?<![.\w])(\w+)\s*\(", _ds._mask(text or ""))):
        mm = cls.method(name)
        if mm is not None and mm is not exclude:
            out.append(mm)
    return out


def _back_paren(masked: str, close: int) -> int:
    depth = 0
    for k in range(close, -1, -1):
        if masked[k] == ")":
            depth += 1
        elif masked[k] == "(":
            depth -= 1
            if depth == 0:
                return k
    return -1


def _executor_receiver(masked_body: str, dot: int, cls) -> bool:
    """`.submit(`/`.execute(` 를 스레드 인계로 볼 것인가. 수신자가 확실히 비 Executor 타입(`*Template`)일 때만 False 다 —
    getter 호출·상속 필드·미상 타입처럼 해석하지 못하면 인계로 본다(inline 오분류는 다른 진입점을 잘못 막는다)."""
    pre = masked_body[:dot].rstrip()
    var = re.search(r"(?:\bthis\s*\.\s*)?(\w+)$", pre)
    if pre.endswith(")") or not var:
        return True
    name = var.group(1)
    types = [t for t, v in _ds._FIELD_TYPE.findall(cls.masked) if v == name]
    for init in re.findall(r"\bvar\s+%s\s*=\s*new\s+([\w.]+)" % re.escape(name), cls.masked):   # var x = new …(…)
        types.append(init.split(".")[-1])
    return not types or not all(_NON_EXECUTOR_TYPE.match(t) for t in types)


def _handoff_spans(body: str, cls) -> list:
    """후보 본문의 스레드 인계 호출 → [(시작, 끝, 인계된 코드 원문|None, 루프 메서드 이름|None)].
    인계 = new Thread(…)(익명 하위 클래스 포함), CompletableFuture.runAsync(…), Executor 계열 수신자의 submit/execute(…)."""
    masked = _ds._mask(body)
    out = []
    for h in _HANDOFF.finditer(masked):
        if h.group(0).startswith(".") and not _executor_receiver(masked, h.start(), cls):
            continue
        open_idx = h.end() - 1
        close = _ds._match(masked, open_idx, "(", ")")
        end = close + 1
        sub = h.group(0).startswith("new") and _block_after(masked, end)          # new Thread(…) { public void run() {…} }
        if sub:
            end = sub[1] + 1
        a, b = open_idx + 1, end
        margs = masked[a:b]
        code, label = None, None
        lam, anon = re.search(r"->\s*", margs), _ANON_CLASS.search(margs)
        if lam and anon:                                                       # 먼저 나오는 쪽이 인계 대상 (익명 클래스 안의 람다·람다 안의 new 는 무시)
            lam, anon = (None, anon) if anon.start() < lam.start() else (lam, None)
        if sub or anon:
            run = _ANON_RUN.search(margs)
            if run:
                ob = a + run.end() - 1
                code = body[ob + 1:_ds._match(masked, ob, "{", "}")]
        elif lam:
            lb = a + lam.end()
            if masked[lb:lb + 1] == "{":
                code = body[lb + 1:_ds._match(masked, lb, "{", "}")]
            else:
                code = body[lb:close]                                         # 식 람다: () -> m() — m 은 1단계 호출로 따라간다
        else:
            ref = re.search(r"\b\w+\s*::\s*(\w+)", margs)
            if ref and cls.method(ref.group(1)) is not None:
                code, label = cls.method(ref.group(1))["body"], ref.group(1)
        out.append((h.start(), end, code, label))
    return out


def _threaded_in(m, cls, exclude):
    """m 본문의 인계 호출 → (threaded 결과|None, 인계 구간을 지운 본문)."""
    spans = _handoff_spans(m["body"], cls)
    hit = None
    for _a, _b, scope, label in spans:
        if scope is None or hit:
            continue
        found = _loop_pattern(scope, cls)
        if found:
            hit = ("threaded", label or m["name"], scope, found[0], found[1])
            continue
        for callee in _same_class_calls(scope, cls, exclude):
            found = _loop_pattern(callee["body"], cls)
            if found:
                hit = ("threaded", callee["name"], callee["body"], found[0], found[1])
                break
    body = m["body"]
    for a, b, _s, _l in spans:
        body = _blank(body, a, b)
    return hit, body


def _find_loop(cls, m):
    """(threading, loop_method, scope, pattern, loop_body) 또는 None — 인계된 코드·본문과 그 1단계 같은 클래스 호출까지만 본다(spec §14).
    inline 검색은 인계 호출 구간을 지운 본문에서 한다(인계된 코드가 inline 으로 잡히지 않게). 1단계 호출 안의 인계도 threaded 다."""
    hit, body = _threaded_in(m, cls, m)
    if hit:
        return hit
    found = _loop_pattern(body, cls)
    if found:
        return "inline", m["name"], body, found[0], found[1]
    for callee in _same_class_calls(body, cls, m):
        chit, cbody = _threaded_in(callee, cls, m)
        if chit:
            return chit
        found = _loop_pattern(cbody, cls)
        if found:
            return "inline", callee["name"], cbody, found[0], found[1]
    return None


def _loops(classes) -> list:
    out = []
    for hook, cls, m, order in _candidates(classes):
        found = _find_loop(cls, m)
        if found is None:
            continue
        threading, loop_method, scope, pattern, loop_body = found
        out.append({"name": "%s#%s" % (cls.fqn, m["name"]), "cls": cls, "method": m, "hook": hook, "order": order,
                    "threading": threading, "loop_method": loop_method, "scope": scope, "pattern": pattern, "loop_body": loop_body})
    return out


def _scope_texts(scope: str, cls, classes, src_root) -> list:
    """루프 범위 + 1단계 호출(같은 클래스 메서드, 필드 타입 협력 객체의 메서드) → [(cls, text)]."""
    out = [(cls, scope)] + [(cls, mm["body"]) for mm in _same_class_calls(scope, cls, None)]
    field_types = {}
    for typ, var in _ds._FIELD_TYPE.findall(cls.masked):
        field_types.setdefault(var, typ)
    by_fqn = {c.fqn: c for c in classes}
    for var, called in dict.fromkeys(re.findall(r"\b(\w+)\s*\.\s*(\w+)\s*\(", scope or "")):
        typ = field_types.get(var)
        target = by_fqn.get(_detect._resolve_type(typ, cls.jc, src_root)) if typ else None
        if target is None or target is cls:
            continue
        mm = target.method(called)
        if mm is not None:
            out.append((target, mm["body"]))
    return out


def _split_set(clause: str) -> list:
    return [p for p in re.split(r",(?![^(]*\))", clause or "") if p.strip()]


def _effects(texts, src_root) -> dict:
    eff = {"order": [], "kinds": {}, "predicate": {}, "ts": {}, "db_calls": False}

    def add(t, kind):
        if t not in eff["kinds"]:
            eff["order"].append(t)
            eff["kinds"][t] = set()
        eff["kinds"][t].add(kind)

    for c, text in texts:
        if _detect._DB_CALL.search(text or ""):
            eff["db_calls"] = True
        for sql, verb in _detect._sql_literals(text):
            for t in _SQL_INSERT.findall(sql):
                add(t, "insert")
            for t, clause in _SQL_UPDATE.findall(sql):
                add(t, "update")
                for part in _split_set(clause):
                    const, ts = _CONST_SET.match(part), _TS_SET.match(part)
                    if const and t not in eff["predicate"]:
                        eff["predicate"][t] = "%s = %s" % (const.group(1), const.group(2))
                    if ts and t not in eff["ts"]:
                        eff["ts"][t] = ts.group(1)
            for t in _SQL_DELETE.findall(sql):
                add(t, "delete")
            if verb == "select":
                for t in _SQL_FROM.findall(sql):
                    add(t, "read")
        mapper_acc = {}                                        # MyBatis 매퍼 호출(2차 _direct_tables) — SQL 리터럴로 이미 잡힌 테이블은 건너뛴다
        _ds._direct_tables(text or "", c, src_root, mapper_acc)
        for t, a in mapper_acc.items():
            if t.lower() not in {x.lower() for x in eff["kinds"]}:
                add(t, {"read": "read", "insert": "insert"}.get(a, "update"))
    return eff


def _url_props(texts) -> list:
    keys = []
    for c, _t in texts:
        for k, _d, _f in _VALUE_FIELD.findall(c.src):
            if config_sources.role_of(k) == "base_url" and k not in keys:
                keys.append(k)
    return keys


def _url_call(texts):
    for _c, text in texts:
        suffix = _URL_SUFFIX.search(text or "")
        verb = _HTTP_VERB.search(text or "")
        if suffix or verb:
            return ((verb.group(1) or verb.group(2)).upper() if verb else "ANY"), (suffix.group(1) if suffix else "")
    return "ANY", ""


def _target(eff: dict, urls: list, url_call):
    writes = [t for t in eff["order"] if eff["kinds"][t] & {"insert", "update"}]
    inserts = [t for t in writes if "insert" in eff["kinds"][t]]
    if inserts:
        return {"kind": "db_write", "table": inserts[0], "access": "insert", "predicate": None}, [t for t in writes if t != inserts[0]]
    for t in writes:
        pred = eff["predicate"].get(t) or (("%s IS NOT NULL" % eff["ts"][t]) if t in eff["ts"] else None)
        if pred:
            return {"kind": "db_write", "table": t, "access": "update", "predicate": pred}, [x for x in writes if x != t]
    if urls and not any(eff["kinds"][t] - {"read"} for t in eff["order"]):   # wiremock 은 DB 쓰기가 없을 때만 (spec §6.3)
        method, suffix = url_call
        return {"kind": "wiremock", "url_property": urls[0], "method": method, "path_suffix": suffix}, []
    return None, writes


def _period(loop_body: str, cls) -> dict:
    """루프 본문 안 첫 sleep 의 주기. 리터럴은 ms 로 환산하고, @Value 필드는 키·기본값(ms 가 아니면 unit)을 기록한다.
    단위를 정적으로 알 수 없으면(TimeUnit 변수 등) source·literal_ms 모두 None."""
    none = {"source": None, "literal_ms": None}
    s = _SLEEP.search(loop_body or "")
    if not s or (s.group(2) and not s.group(1)):
        return none
    unit = s.group(1) or "MILLISECONDS"
    unit_ms, expr = _ds._UNIT_MS.get(unit), s.group(3).strip()
    if unit_ms is None:
        return none
    if re.fullmatch(r"\d+L?", expr):
        return {"source": None, "literal_ms": int(expr.rstrip("L")) * unit_ms}
    for k, d, f in _VALUE_FIELD.findall(cls.src):
        if f == expr:
            src = {"key": k, "default": d or None}
            if unit != "MILLISECONDS":
                src["unit"] = unit
            return {"source": src, "literal_ms": None}
    return none


def _ms_period_key(period: dict):
    """ms 단위 주기 키 — 재정의(`--<key>=${PERIOD_MS}`)를 만들 수 있을 때만."""
    src = period.get("source")
    return src["key"] if src and "unit" not in src else None


def _effects_json(eff: dict, urls: list) -> dict:
    return {"tables": [{"name": t, "access": "+".join(sorted(eff["kinds"][t]))} for t in eff["order"]], "url_properties": urls}


def _ps_access(kinds: set) -> str:
    return "insert" if kinds == {"insert"} else ("read" if kinds == {"read"} else "read_write")


def _runner_nodes(classes, loops) -> list:
    by_cls = {l["cls"].fqn: l for l in loops if l["hook"] == "runner"}
    out = []
    for c in classes:
        if set(c.implements) & set(_SIG["runners"]):
            l = by_cls.get(c.fqn)
            out.append((l["name"] if l else "runner:" + c.fqn, l["order"] if l else _order(c.annots)))
    return out


BATCH_AUTORUN_ORDER = 0             # Boot Batch 자동 실행 Runner 의 순서 (spec §6.3 표 — 1차 F1 테스트는 실행 시 자동 실행을 켠다)


def blocking(loops, classes, batch_jobs=()) -> dict:
    """inline 루프가 막는 진입점 → 사유 (spec §6.3 표 + 정오표 E-4). "*" = 앱 전체(inline 초기화 메서드 루프 — batch_job·quartz_job 포함).
    batch_jobs: 앱의 Batch Job 이름 — 순서 0 의 Batch 자동 실행 Runner 노드("batch_job:<이름>")로 넣어, 순서가 그 앞(≤ 0)인 inline Runner 루프가 막는다."""
    blocked = {}
    inline = [l for l in loops if l["threading"] == "inline"]
    pc = sorted(l["name"] for l in inline if l["hook"] == "post_construct")
    if pc:
        blocked["*"] = "trigger_unavailable: inline @%s loop blocks context refresh: %s" % (_SIG["post_construct"], ", ".join(pc))
        return blocked
    runners = _runner_nodes(classes, loops) + [("batch_job:" + n, BATCH_AUTORUN_ORDER) for n in batch_jobs]
    readies = [(l["name"], l["order"]) for l in loops if l["hook"] == "ready"]
    for l in inline:
        mine = l["order"] if l["order"] is not None else LOWEST
        if l["hook"] == "runner":
            for key, order in runners:
                if key != l["name"] and (order if order is not None else LOWEST) >= mine:
                    blocked.setdefault(key, "trigger_unavailable: blocked by inline runner loop %s" % l["name"])
            for key, _o in readies:
                blocked.setdefault(key, "trigger_unavailable: blocked by inline runner loop %s" % l["name"])
        elif l["hook"] == "ready":
            for key, order in readies:
                if key != l["name"] and (order if order is not None else LOWEST) >= mine:
                    blocked.setdefault(key, "trigger_unavailable: blocked by inline ready-listener loop %s" % l["name"])
    return blocked


def _row_key(row: dict) -> str:
    kind = row.get("kind")
    if kind == "runner":
        return "runner:" + (row.get("fqn") or (row.get("runner") or {}).get("class") or row.get("name", ""))
    if kind == "batch_job":
        return "batch_job:" + row.get("name", "")
    return row.get("name", "")


def apply_blocking(rows: list, blocked: dict) -> None:
    app = blocked.get("*")
    for row in rows:
        # 엔트리 술어(spec §3.1): --list 는 annotate 전 행을 넘기므로 is_resident 가 레지스트리 lifecycle 로 폴백한다(Review Focus 2)
        reason = blocked.get(_row_key(row)) or (app if row.get("kind") in ("batch_job", "runner") or forms.is_resident(row) else None)
        if reason:
            forms.add_reason(row, reason)


def _cohabitants(me, loops, classes, src_root, sched_internals, quartz_jobs, injection, blocked, exec_cohabs=()) -> tuple:
    coh, disable, service = [], [], "scheduled"
    for l in loops:
        if l is me:
            continue
        texts = _scope_texts(l["scope"], l["cls"], classes, src_root)
        eff, urls = _effects(texts, src_root), _url_props(texts)
        coh.append({"name": l["name"], "form": "F6a", "controllable": False, "effects": _effects_json(eff, urls), "blocked_by": blocked.get(l["name"]),
                    "_unknown": eff["db_calls"] and not eff["order"] and not urls})
    loop_runners = {l["cls"].fqn for l in loops if l["hook"] == "runner"}
    for c in classes:
        if set(c.implements) & set(_SIG["runners"]) and c.fqn not in loop_runners and c.method("run") is not None:
            texts = _scope_texts(c.method("run")["body"], c, classes, src_root)
            eff, urls = _effects(texts, src_root), _url_props(texts)
            coh.append({"name": "runner:" + c.fqn, "form": "F1r", "controllable": False, "effects": _effects_json(eff, urls),
                        "blocked_by": blocked.get("runner:" + c.fqn), "_unknown": eff["db_calls"] and not eff["order"] and not urls})
    by_fqn = {c.fqn: c for c in classes}
    for item in sched_internals:
        fqn, _h, mname = item["name"].partition("#")
        c = by_fqn.get(fqn)
        tables = _ds._method_tables(c, c.method(mname), classes, src_root) if c is not None and c.method(mname) is not None else []
        urls = _url_props(_scope_texts(c.method(mname)["body"], c, classes, src_root)) if c is not None and c.method(mname) is not None else []
        pub = item["triggers"][0][0]
        if pub["kind"] == "scheduled.externalized":
            args = list(dict.fromkeys(a for p, i in item["triggers"] for a in _ds._disable_overrides(p, i)))
            coh.append({"name": item["name"], "form": "F6b", "controllable": True, "disable_args": args,
                        "effects": {"tables": tables, "url_properties": urls}, "blocked_by": None})
            disable += args
        else:
            ok = injection.get("supported") is True
            coh.append({"name": item["name"], "form": "F6c", "controllable": ok, "effects": {"tables": tables, "url_properties": urls}, "blocked_by": None,
                        "_unknown": not tables and not urls})
            if ok:
                service = "scheduled-inject"
    for job in quartz_jobs:
        coh.append({"name": job["key"], "form": "F4", "controllable": True, "disable_args": ["--spring.quartz.auto-startup=false"],
                    "effects": {"tables": [], "url_properties": []}, "blocked_by": None})
    coh += [dict(c) for c in exec_cohabs]                 # 4b F7 등록 사이트 (detect_executor.f6a_cohabitants — 루프 대상은 agent 를 쓰지 않아 통제 불가)
    return coh, disable, service


def _overlaps(target: dict, coh: dict) -> bool:
    if coh.get("_unknown"):
        return True
    if target["kind"] == "db_write":
        return target["table"].lower() in {t["name"].lower() for t in coh["effects"]["tables"] if t.get("access") not in ("read", None)}
    return target.get("url_property") in coh["effects"]["url_properties"]


def _build(me, loops, classes, src_root, build, root, isolation, blocked, exec_cohabs=(), project=None) -> dict:
    cls, m = me["cls"], me["method"]
    warnings = []
    texts = _scope_texts(me["scope"], cls, classes, src_root)
    eff, urls = _effects(texts, src_root), _url_props(texts)
    target, others = _target(eff, urls, _url_call(texts))
    period = _period(me["loop_body"], cls)
    props = _ds._load_props(root, project)
    quartz_jobs = _ds._quartz_jobs(classes, src_root)
    injection = _ds._injection(root, build, warnings)
    sched_entries, sched_internals = _ds._coexisting_scheduled(classes, None)
    quartz_entries, _qi = _ds._coexisting_quartz(quartz_jobs, props, None)
    coh, disable, service = _cohabitants(me, loops, classes, src_root, sched_internals, quartz_jobs, injection, blocked, exec_cohabs)
    overrides = [{"key": "spring.datasource.url", "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "db_url"}]
    overrides += [{"key": u, "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "base_url"} for u in urls]
    if _ms_period_key(period):
        overrides.append({"key": _ms_period_key(period), "source": {"kind": "boot_property"}, "via": "cli_arg", "role": "period"})
    trigger = {"kind": "resident.loop", "attribute": None, "value": None, "property": None, "default": None, "zone": None, "zone_property": None,
               "prefer": "property", "paths": ["property"], "property_path": "supported", "unsupported_reason": None, "alternatives": [],
               "extra_await_seconds": 0, "overrides": list(dict.fromkeys(disable + ["--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false"])),
               "service": service, "period_override": ("--%s=${PERIOD_MS}" % _ms_period_key(period)) if _ms_period_key(period) else None}
    ps_tables = [{"name": t.upper(), "access": _ps_access(eff["kinds"][t])} for t in eff["order"]]
    job = {"kind": "resident_loop", "name": me["name"], "source_file": str(cls.path),
           "file_stem": entry_point.scheduled_file_stem(cls.name, m["name"]), "pascal_name": _ds._pascal(cls.name) + _ds._pascal(m["name"]),
           "start_method": {"class": cls.fqn, "method": m["name"], "loop_method": me["loop_method"], "signature": m["signature"], "async": False, "transactional": False},
           "loop": {"hook": me["hook"], "threading": me["threading"], "pattern": me["pattern"], "order": me["order"], "period": period},
           "observe": {"target": target, "others": others, "window_s": WINDOW_S, "min_effects": MIN_EFFECTS},
           "effects": _effects_json(eff, urls), "trigger": trigger,
           "cohabitants": [{k: v for k, v in c.items() if not k.startswith("_")} for c in coh],
           "cohabitants_uncontrolled": sorted(c["name"] for c in coh if not c["controllable"]),
           "coexisting": sched_entries + quartz_entries, "injection": injection,
           "isolation": _ds._isolation(root, classes, props, build, cls, None, bool(quartz_jobs) or "quartz" in (build or "").lower(), isolation, warnings),
           "parallel_safety": _ds._parallel_safety(ps_tables), "input_axes": [],
           "external_isolation": {"mode": "url_prefix" if urls else "none", "url_properties": urls, "source": "detect_resident"},
           "overrides": overrides, "generation": "supported", "generation_reasons": [], "warnings": warnings}
    reason = blocked.get(me["name"]) or blocked.get("*")
    if reason:
        forms.add_reason(job, reason)
    unobservable = [t for t in eff["order"] if eff["kinds"][t] & {"update"} and not eff["kinds"][t] & {"insert"}]
    if target is None and unobservable:
        forms.add_reason(job, "trigger_unavailable: update in loop %s has no constant or timestamp SET assignment to observe (%s)" % (me["name"], ", ".join(unobservable)))
    elif target is None:
        forms.add_reason(job, "trigger_unavailable: no observable effect in loop %s (reads only, or no DB/HTTP write within 1 call level)" % me["name"])
    else:
        for c in coh:
            if not c["controllable"] and _overlaps(target, c):
                forms.add_reason(job, "coexisting_conflict: %s may write the same effect (%s)" % (c["name"], target.get("table") or target.get("url_property")))
    return job


def list_row(job: dict) -> dict:
    return {k: job[k] for k in _LIST_KEYS if k in job}


def _exec_cohabs(src_root, root, build: str, classes, project=None) -> list:
    """같은 앱의 F7 등록 사이트를 F6a 동거 작업으로 (사이트가 없으면 빈 목록 — 4a 산출은 그대로, REQ-594)."""
    mod = sys.modules.get("ib_detect_executor")
    if mod is None:
        spec = importlib.util.spec_from_file_location("ib_detect_executor", Path(__file__).with_name("detect_executor.py"))
        mod = importlib.util.module_from_spec(spec)
        sys.modules["ib_detect_executor"] = mod
        spec.loader.exec_module(mod)
    return mod.f6a_cohabitants(root, src_root, classes, build, proj=project)


def analyze_resident(name: str, src_root: Path, parser, build: str, root, isolation=None, project=None) -> dict:
    LAST_WARNINGS.clear()
    classes = _ds._index(src_root, parser)
    loops = _loops(classes)
    me = next((l for l in loops if l["name"] == name or l["name"].endswith("." + name)), None)
    if me is None:
        raise _detect.JobNotFound("Resident loop not found: %s" % name)
    return _build(me, loops, classes, src_root, build, Path(root), isolation, blocking(loops, classes), _exec_cohabs(src_root, root, build, classes, project), project)


def scan_resident(src_root: Path, parser, root, build: str, batch_jobs=(), project=None) -> dict:
    LAST_WARNINGS.clear()
    classes = _ds._index(src_root, parser)
    loops = _loops(classes)
    blocked = blocking(loops, classes, batch_jobs)
    exec_cohabs = _exec_cohabs(src_root, root, build, classes, project) if loops else []
    rows = [list_row(_build(l, loops, classes, src_root, build, Path(root), None, blocked, exec_cohabs, project)) for l in loops]
    return {"rows": rows, "blocked": blocked, "runner_fqns": {l["cls"].fqn for l in loops if l["hook"] == "runner"}}
