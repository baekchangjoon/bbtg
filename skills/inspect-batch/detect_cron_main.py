#!/usr/bin/env python3
"""F9 — 순수 Java `main` 크론 진입점 탐지 (4c spec §3.2·§4·§6.1·§7.2·§7.3·§8·§9·§10, REQ-516·505a·534·536d·537a·540c·542).

- 패턴(닫힌 집합, spec §4.2): cron-utils(`ExecutionTime.forCron(<parser>.parse(<expr>))` + 루프 안 ttn/nextExecution → 대기 → 작업),
  cron4j(`new Scheduler()` → `schedule(<pattern>, <Runnable|Task>)` → `start()`), hand_rolled(무한 루프 + 현재 시각 비교 + 작업 호출),
  one_shot(루프·스케줄러·스레드·블로킹 없이 작업 후 종료 + effects ≥ 1 → lifecycle terminating).
- 사이트 수집(`sites`·`rows`)은 파서 없이 `runtime_adapters.base.scan_project` 결과(주석을 지운 소스)만 쓴다 — prepare-test-env(Task 13)와
  CI compat-py39(tree-sitter 없음)가 그대로 부른다. effects 도 같은 경량 모델 위에서 `detect_resident._effects` 로 센다.
- 이름 = `<main FQN>#<작업 라벨>@<k>`(k = 같은 main 안 F9 등록 순서, 0부터 — Ruling PF-1). file_stem·pascal_name 은 같은 (main, 라벨)
  쌍이 둘 이상일 때만 k 를 붙인다(spec §3.2). 작업 라벨: cron4j = Runnable `run`·Task `execute`(람다·메서드 참조는 `run`, S-I11),
  cron-utils = 루프를 가진 메서드 이름에서 접미 `Loop` 를 뗀 것(main 안 루프면 대기 뒤 첫 작업 호출), hand_rolled = 비교 블록의 첫 작업 호출,
  작업이 main 본문에 인라인이면 main 클래스 단순명에서 접미 `Main`·`App`·`Application`·`Job` 을 뗀 소문자 시작 이름(one_shot `ExportMain` → `export`).
- 라이브러리 사이트는 main 자신 또는 main 이 부르는 메서드(람다 본문 안 호출 포함 — Ruling T1-b)에서만 기동 main 을 정한다
  (`PlainJava17Adapter.resident_main`). `in_lambda`(agent 사이트 람다 사유)는 등록·ttn 호출 자체가 람다 안일 때만이다.
형태 토큰(라이브러리 FQN·다른 형태의 스케줄러 이름)은 common_lib.forms 신호에서만 읽는다(형태 lint).
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import agent_plan, config_sources, cron_eval, entry_point, forms, readiness  # noqa: E402
from common_lib.build_adapters import registry as build_registry  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import RUNTIME_JSON, AmbiguousMain, MainInfo, scan_project  # noqa: E402

LAST_WARNINGS: list = []
WINDOW_S, MIN_EFFECTS = 30, 1                       # 4b 비 Boot 와 같은 관측 창
SCHEDULERS = ("cron-utils", "cron4j", "hand_rolled", "one_shot")
_LIST_KEYS = ("kind", "name", "source_file", "file_stem", "scheduler", "lifecycle", "trigger_kind", "generation", "generation_reasons")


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
_de = _load("ib_detect_executor", "detect_executor.py")
_detect = _ds._detect

# ─── 형태 토큰 (forms 레지스트리에서만) ───
_ET_FQN = forms.signal("F9", "cronutils_execution_time")
_ET = _ET_FQN.rsplit(".", 1)[-1]
_C4J_FQN = forms.signal("F9", "cron4j_scheduler")
_C4J = _C4J_FQN.rsplit(".", 1)[-1]
_CU_ROOT = _ET_FQN.split(".", 2)[0] + "." + _ET_FQN.split(".", 2)[1] + "."          # 라이브러리 루트 패키지(와일드카드 import 판정)
_F5_FACTORY = forms.signal("F5", "factory")
_TIMER = forms.signal("F8", "timer_type")
_JDK = agent_plan.SCOPE_FORBIDDEN[:4]               # JDK 접두 (java./javax./jdk./sun.) — 문자열 리터럴로 두지 않는다(런타임 lint)

_DIALECTS = {"UNIX": "unix", "QUARTZ": "quartz", "SPRING": "spring", "SPRING53": "spring", "CRON4J": "cron4j"}
_PLACEHOLDER = {"unix": "${FIRE_CRON_UNIX}", "cron4j": "${FIRE_CRON_UNIX}", "spring": "${FIRE_CRON}", "quartz": "${FIRE_CRON_QUARTZ}"}
_TTN = re.compile(r"(?<![\w])(\w+)\s*\.\s*(timeToNextExecution|nextExecution)\s*\(")
_SLEEP = re.compile(r"\bThread\s*\.\s*sleep\s*\(|\bTimeUnit\s*\.\s*(\w+)\s*\.\s*sleep\s*\(")
_LOOP_KW = re.compile(r"\b(while|for)\s*\(|\bdo\s*\{")
_INFINITE = re.compile(r"\bwhile\s*\(\s*true\s*\)|\bfor\s*\(\s*;\s*;\s*\)")
_IF = re.compile(r"\bif\s*\(")
_TRY = re.compile(r"\btry\s*(?:\([^{]*?\)\s*)?\{")
_CATCH = re.compile(r"\s*catch\s*\(\s*(?:final\s+)?([\w.|\s]+?)\s+\w+\s*\)\s*\{")
_CALL = re.compile(r"(?<![\w.])(\w+)\s*\(")
_STATIC = re.compile(r"(?<![\w.])([A-Z]\w*)\s*\.\s*(\w+)\s*\(")
_INST = re.compile(r"(?<![\w.])([a-z]\w*)\s*\.\s*(\w+)\s*\(")
_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "new", "throw", "synchronized", "try", "super", "this", "else", "do"}
_TIME_READ = re.compile(r"\b(?:LocalTime|LocalDateTime|ZonedDateTime|OffsetDateTime|Instant)\s*\.\s*now\s*\(|\bSystem\s*\.\s*currentTimeMillis\s*\("
                        r"|\bCalendar\s*\.\s*getInstance\s*\(|\bnew\s+(?:java\s*\.\s*util\s*\.\s*)?Date\s*\(\s*\)|\bClock\s*\.\s*system\w*\s*\(")
_JDK_SIMPLE = {"LocalTime", "LocalDateTime", "ZonedDateTime", "OffsetDateTime", "Instant", "LocalDate", "Clock", "System", "Calendar", "Date",
               "Thread", "TimeUnit", "Duration", "ZoneId", "ZoneOffset", "Math", "Objects", "String", "Integer", "Long"}
_EXT_READ = re.compile(r"(?<![\w.])((?:[a-z]\w*\.)+[A-Z]\w*|[A-Z]\w*)\s*\.\s*(now|current\w*)\s*\(\s*\)")
_LT_OF = re.compile(r"\bLocalTime\s*\.\s*of\s*\(\s*(\d{1,2})\s*,\s*(\d{1,2})\s*(?:,\s*(\d{1,2})\s*)?\)")
_LT_PARSE = re.compile(r"\bLocalTime\s*\.\s*parse\s*\(\s*\"(\d{2}:\d{2}(?::\d{2})?)\"\s*\)")
_LT_PARSE_ANY = re.compile(r"\s*LocalTime\s*\.\s*parse\s*\((.*)\)\s*", re.S)
_HHMM = re.compile(r"\"((?:[01]\d|2[0-3]):[0-5]\d(?::[0-5]\d)?)\"")
_HOUR_EQ = re.compile(r"(?:\bgetHours?\s*\(\s*\)|\bget\s*\(\s*(?:Calendar\s*\.\s*)?HOUR_OF_DAY\s*\))\s*==\s*(\d{1,2})")
_MIN_EQ = re.compile(r"(?:\bgetMinutes?\s*\(\s*\)|\bget\s*\(\s*(?:Calendar\s*\.\s*)?MINUTE\s*\))\s*==\s*(\d{1,2})")
_SEC_EQ = re.compile(r"(?:\bgetSeconds?\s*\(\s*\)|\bget\s*\(\s*(?:Calendar\s*\.\s*)?SECOND\s*\))\s*==\s*(\d{1,2})")
_ZONE = re.compile(r"\bZoneId\s*\.\s*of\s*\(\s*\"([^\"]+)\"\s*\)|\bTimeZone\s*\.\s*getTimeZone\s*\(\s*\"([^\"]+)\"\s*\)|\bZoneOffset\s*\.\s*(UTC)\b")
_EXIT = re.compile(r"\bSystem\s*\.\s*exit\s*\(\s*(\d+)\s*\)")
_TAIL_EXIT = re.compile(r"(?:\bSystem\s*\.\s*exit\s*\([^;]*\)|\bthrow\s+[^;]*)\s*;\s*$")
_THREADING = re.compile(r"\bnew\s+Thread\s*\(|\bExecutors\s*\.|\bCompletableFuture\s*\.|\.\s*submit\s*\(")
_BLOCKING = re.compile(r"\.\s*join\s*\(\s*(?:\d+L?)?\s*\)|\.\s*await\s*\(|\bCountDownLatch\b")
_HTTP = re.compile(r"\bopenConnection\s*\(|\bHttpClient\b|\bHttpRequest\b|\bRestTemplate\b|\bWebClient\b|\bOkHttpClient\b")
_PARSE = re.compile(r"\s*(\w+)\s*\.\s*parse\s*\((.*)\)\s*", re.S)
_FORCRON = re.compile(r"\b%s\s*\.\s*forCron\s*\(" % re.escape(_ET))
_DEF_TYPE = re.compile(r"\binstanceDefinitionFor\s*\(\s*(?:[\w.]*\.)?CronType\s*\.\s*(\w+)\s*\)")
_NEW_C4J = re.compile(r"(?:\b(\w+)\s*=\s*)?\bnew\s+(?:[\w.]+\.)?%s\s*\(\s*\)" % re.escape(_C4J))
_C4J_CALL = re.compile(r"(?<![\w.])(\w+)\s*\.\s*(schedule|scheduleFile|addTaskCollector|start|setDaemon|setTimeZone)\s*\(")
_NEW_PATTERN = re.compile(r"\s*new\s+(?:[\w.]+\.)?SchedulingPattern\s*\((.*)\)\s*", re.S)
_UNSUPPORTED_C4J = "trigger_unavailable: cron4j scheduleFile/addTaskCollector not supported"
_COMPOSITE = "trigger_unavailable: cron-utils CompositeExecutionTime not supported"
_NO_MAIN = "trigger_unavailable: no main starts this scheduler"
_POLL = "trigger_unavailable: clock poll interval ≥ comparison window"
_DYNAMIC = "config_source_dynamic: cron/clock source not statically resolvable"
_WINDOW_MS = {"minute": 60000, "second": 1000}


# ─── 경량 클래스 모델 (파서 없음) ───

class _K:
    """scan_project 의 클래스 하나 — src 는 주석을 지운 원문(문자열 유지, 같은 길이), masked 는 문자열까지 지운 텍스트."""

    def __init__(self, project, fqn: str):
        self.fqn, self.name = fqn, fqn.rsplit(".", 1)[-1]
        self.package = fqn.rsplit(".", 1)[0] if "." in fqn else ""
        self.path, self.src = project.files[fqn], project.classes[fqn]
        self.masked = _ds._mask(self.src)
        self.imports = re.findall(r"^\s*import\s+(?:static\s+)?([\w.]+(?:\.\*)?)\s*;", self.src, re.M)
        self.jc = SimpleNamespace(imports=[i for i in self.imports if not i.endswith("*")], package=self.package, name=self.name)
        self.methods = _de._members(self)

    def method(self, name: str):
        return next((m for m in self.methods if m["name"] == name and not m.get("ctor")), None)

    def uses(self, fqn: str) -> bool:
        """그 라이브러리 타입을 쓰는가 — import(정확·와일드카드) 또는 FQN 직접 사용."""
        pkg = fqn.rsplit(".", 1)[0]
        return fqn in self.imports or (pkg + ".*") in self.imports or fqn in self.src

    def line(self, mem: dict, pos: int) -> int:
        return self.src.count("\n", 0, mem["start"] + pos) + 1


def _blocks(masked: str) -> list:
    """루프 블록 [(키워드 시작, 여는 `{`, 닫는 `}`)] — while·for·do."""
    out = []
    for m in _LOOP_KW.finditer(masked):
        if m.group(0).startswith("do"):
            ob = m.end() - 1
        else:
            close = _ds._match(masked, m.end() - 1, "(", ")")
            blk = _dr._block_after(masked, close + 1)
            if not blk:
                continue
            ob = blk[0]
        out.append((m.start(), ob, _ds._match(masked, ob, "{", "}")))
    return out


def _inner_loop(loops: list, pos: int):
    best = None
    for lp in loops:
        if lp[1] < pos < lp[2] and (best is None or lp[1] > best[1]):
            best = lp
    return best


def _in_spans(spans, pos) -> bool:
    return any(a <= pos <= b for a, b in spans)


def _args(text: str, masked: str, open_i: int) -> list:
    close = _ds._match(masked, open_i, "(", ")")
    inner = text[open_i + 1:close]
    return [x.strip() for x in config_sources._split_top(inner, ",")] if inner.strip() else []


def _subst(body: str, params: list, args: list) -> str:
    """호출 인자가 문자열 리터럴인 파라미터를 본문에 넣고 인접 리터럴 연결을 합친다 — `insert("t")` → `"INSERT INTO " + table` 의 테이블."""
    reps = {}
    for p, a in zip(params or [], args or []):
        ok, value = config_sources._literal(a)
        if ok and isinstance(value, str) and re.fullmatch(r"\w+", p.get("name") or ""):
            reps[p["name"]] = a.strip()
    if not reps:
        return body
    masked = _ds._mask(body)
    out, last = [], 0
    for m in re.finditer(r"(?<![\w.])(%s)(?![\w(])" % "|".join(re.escape(k) for k in reps), masked):
        out += [body[last:m.start()], reps[m.group(1)]]
        last = m.end()
    out.append(body[last:])
    return re.sub(r"\"\s*\+\s*\"", "", "".join(out))


class _Ctx:
    """앱 한 개의 F9 사이트 수집·판정 재료 (파서 없음). parser·build 는 analyze 의 F8·F5 동거 판정(detect_executor)에만 쓴다."""

    def __init__(self, project, root=None, parser=None, build: str = "", opts=None):
        self.project = project
        self.root = Path(root or project.root)
        roots = getattr(project, "source_roots", ())                 # 4d §5.6: 레이아웃으로 스캔한 Project 면 첫 소스 루트, 아니면 src/main/java
        self.src_root = Path(roots[0]) if roots else self.root / "src" / "main" / "java"
        self.parser, self.build, self.opts = parser, build or "", opts
        self.classes = [_K(project, fqn) for fqn in sorted(project.classes)]
        self.by_fqn = {k.fqn: k for k in self.classes}
        self.adapter = registry.by_runtime("plain")()
        self._index = self._exec = None
        self._mains = {}
        self.sites = _collect(self)

    @property
    def index(self):
        if self._index is None:
            self._index = config_sources.scan(self.project)
        return self._index

    @property
    def all_origins(self):
        return config_sources.all_origins(self.index) | {str(f) for f in self.project.files.values()}

    def resolve(self, simple: str, k: _K):
        fqn = self.project.resolve(simple, k.fqn) if simple else None
        return self.by_fqn.get(fqn) if fqn else None

    def main_k(self, fqn):
        k = self.by_fqn.get(fqn or "")
        return (k, k.method("main")) if k is not None and k.method("main") is not None else (None, None)

    def main_of(self, cls_fqn: str, method: str):
        key = (cls_fqn, method)
        if key not in self._mains:
            try:
                info = self.adapter.resident_main(self.project, {"task": {"site": {"class": cls_fqn, "method": method}}})
                self._mains[key] = (info, None if info is not None else "%s (%s#%s)" % (_NO_MAIN, cls_fqn, method))
            except AmbiguousMain as exc:
                self._mains[key] = (None, "runtime_unknown: %s" % exc)
        return self._mains[key]

    def executor_ctx(self):
        """F8·F5 동거 판정용 detect_executor 컨텍스트 (parser 가 있을 때만, 한 번)."""
        if self._exec is None and self.parser is not None:
            self._exec = _de._Ctx(self.root, self.src_root, self.parser, "plain", self.build, proj=self.project)
        return self._exec

    # ── 도달 범위 (effects·스레드 판정) ──
    def reach(self, seeds: list, depth: int = 3) -> list:
        """[(K, text)] — 시작 텍스트 + 같은 클래스 호출·정적 헬퍼·필드/지역 협력 객체 호출(3단계). 문자열 리터럴 인자는 본문에 넣는다."""
        out, seen = [], set()

        def visit(k, text, d, key):
            if key in seen:
                return
            seen.add(key)
            out.append((k, text))
            if d >= depth:
                return
            masked = _ds._mask(text)
            for m in _CALL.finditer(masked):
                name = m.group(1)
                mm = k.method(name) if name not in _KEYWORDS else None
                if mm is not None:
                    body = _subst(mm["body"], mm.get("params"), _args(text, masked, m.end() - 1))
                    visit(k, body, d + 1, (k.fqn, name, body))
            for m in _STATIC.finditer(masked):
                target = k if m.group(1) == k.name else self.resolve(m.group(1), k)
                mm = target.method(m.group(2)) if target is not None else None
                if mm is not None:
                    body = _subst(mm["body"], mm.get("params"), _args(text, masked, m.end() - 1))
                    visit(target, body, d + 1, (target.fqn, m.group(2), body))
            for m in _INST.finditer(masked):
                typ = self._var_type(k, m.group(1), text)
                target = self.resolve(typ, k) if typ else None
                mm = target.method(m.group(2)) if target is not None and target is not k else None
                if mm is not None:
                    body = _subst(mm["body"], mm.get("params"), _args(text, masked, m.end() - 1))
                    visit(target, body, d + 1, (target.fqn, m.group(2), body))

        for k, text in seeds:
            visit(k, text, 0, ("seed", k.fqn, text))
        return out

    @staticmethod
    def _var_type(k: _K, var: str, text: str):
        rx = re.compile(r"(?<![\w.])([A-Z]\w*)(?:\s*<[^;{}()]*?>)?\s+%s\s*[=;,)]" % re.escape(var))
        hit = rx.search(_ds._mask(text)) or rx.search(_dr._class_level(k))
        if hit:
            return hit.group(1)
        new = re.search(r"\b%s\s*=\s*new\s+([A-Z]\w*)" % re.escape(var), _ds._mask(text))
        return new.group(1) if new else None

    def effects(self, seeds: list, depth: int = 3) -> tuple:
        """(eff, urls, texts) — detect_resident._effects 와 같은 판정, base URL 키는 비 Boot 규칙(config_sources.keys_used 역할)."""
        texts = self.reach(seeds, depth)
        eff = _dr._effects(texts, self.src_root)
        urls = []
        for key in config_sources.keys_used([t for _c, t in texts]):
            if config_sources.role_of(key) == "base_url" and key not in urls:
                urls.append(key)
        return eff, urls, texts


# ─── 공통 헬퍼 ───

def _strip_suffix(name: str) -> str:
    for suffix in ("Application", "Main", "App", "Job"):
        if name.endswith(suffix) and len(name) > len(suffix):
            name = name[:-len(suffix)]
            break
    return name[:1].lower() + name[1:]


def _work_call(ctx: _Ctx, k: _K, text: str, exclude=()):
    """작업 영역의 첫 작업 호출 → (K, 메서드 dict) 또는 None — 같은 클래스 무수식 호출, 그다음 프로젝트 클래스의 정적 호출."""
    masked = _ds._mask(text)
    hits = []
    for m in _CALL.finditer(masked):
        mm = k.method(m.group(1)) if m.group(1) not in _KEYWORDS and m.group(1) not in exclude else None
        if mm is not None:
            hits.append((m.start(), k, mm))
    for m in _STATIC.finditer(masked):
        target = k if m.group(1) == k.name else ctx.resolve(m.group(1), k)
        mm = target.method(m.group(2)) if target is not None else None
        if mm is not None and m.group(2) not in exclude:
            hits.append((m.start(), target, mm))
    if not hits:
        return None
    hits.sort(key=lambda h: h[0])
    return hits[0][1], hits[0][2]


def _catch_all_trys(masked: str, lo: int = 0, hi=None) -> list:
    """[(try 본문 여는 위치, 닫는 위치, 다시 던짐 여부)] — catch 가 Exception·RuntimeException·Throwable 을 잡는 try (시작이 [lo, hi) 안).
    다시 던짐 = 그 catch 본문에 throw 가 있다(리뷰 #1 — 잡았다가 다시 던지면 루프가 끝난다)."""
    out = []
    for t in _TRY.finditer(masked):
        if t.start() < lo or (hi is not None and t.start() >= hi):
            continue
        ob = t.end() - 1
        close = _ds._match(masked, ob, "{", "}")
        j = close + 1
        while True:
            c = _CATCH.match(masked, j)
            if not c:
                break
            cend = _ds._match(masked, c.end() - 1, "{", "}")
            if {x.strip().split(".")[-1] for x in c.group(1).split("|")} & {"Exception", "RuntimeException", "Throwable"}:
                out.append((ob, close, bool(re.search(r"\bthrow\b", masked[c.end():cend]))))
                break
            j = cend + 1
    return out


def _catch_state(masked: str, pos: int, lo: int = 0, hi=None):
    """pos 를 감싸는 catch-all try 중 가장 안쪽의 상태 — "caught" | "rethrow" | None."""
    hits = [t for t in _catch_all_trys(masked, lo, hi) if t[0] < pos < t[1]]
    if not hits:
        return None
    return "rethrow" if max(hits, key=lambda t: t[0])[2] else "caught"


_NOT_WORK_CALLS = {"exit", "println", "print", "printf", "printStackTrace"}


def _all_calls_caught(masked: str) -> bool:
    """본문의 모든 작업 호출이 다시 던지지 않는 catch-all try 본문 안인가 (one_shot 이 모든 예외를 잡아 종료 — 리뷰 #5)."""
    trys = [(a, b) for a, b, rethrow in _catch_all_trys(masked) if not rethrow]
    calls = [m.start() for m in re.finditer(r"(?<![\w])(\w+)\s*\(", masked) if m.group(1) not in _KEYWORDS | _NOT_WORK_CALLS]
    return bool(trys) and bool(calls) and all(any(a < c < b for a, b in trys) for c in calls)


def _nondaemon_threads(ctx: _Ctx, texts: list) -> list:
    """R-7 첫 조건: main 도달 범위의 데몬이 아닌 스레드 시작 — new Thread(setDaemon(true) 없음)·Executors·cron4j Scheduler(setDaemon(true) 없음)·
    Quartz 팩토리·Timer(daemon 인자 없음)."""
    out = []
    for k, text in texts:
        masked = _ds._mask(text)
        for m in re.finditer(r"(?:\b(\w+)\s*=\s*)?\bnew\s+Thread\s*\(", masked):
            var = m.group(1)
            if not (var and re.search(r"\b%s\s*\.\s*setDaemon\s*\(\s*true\s*\)" % re.escape(var), masked)):
                out.append("Thread")
        for ex in re.finditer(r"\bExecutors\s*\.\s*\w+\s*\(", masked):
            factory = text[ex.end():_ds._match(masked, ex.end() - 1, "(", ")")]
            if not re.search(r"\.\s*setDaemon\s*\(\s*true\s*\)", factory):
                out.append("Executors")                  # daemon ThreadFactory 를 넘긴 executor 는 데몬 (리뷰 #8)
        if k.uses(_C4J_FQN):
            for m in _NEW_C4J.finditer(masked):
                var = m.group(1)
                if not (var and re.search(r"\b%s\s*\.\s*setDaemon\s*\(\s*true\s*\)" % re.escape(var), masked)):
                    out.append(_C4J)
        if re.search(forms.token_regex(_F5_FACTORY), masked):
            out.append("Quartz")
        if re.search(r"\bnew\s+%s\s*\(\s*(?:\"[^\"]*\"\s*)?\)" % re.escape(_TIMER), text):      # Timer()·Timer(name) — daemon 인자 없음
            out.append(_TIMER)
    return out


def _main_texts(ctx: _Ctx, main_fqn) -> list:
    k, mem = ctx.main_k(main_fqn)
    return ctx.reach([(k, mem["body"])]) if k is not None else []


def _spawned(ctx: _Ctx, s: dict) -> bool:
    """R-7 둘째 조건: 작업 루프가 main 스레드 밖(스레드·Runnable·람다·executor 경계 너머)에서 도는가."""
    mk, mmem = ctx.main_k(s.get("main"))
    if mk is None:
        return True
    if s["cls"] is mk and s["mem"]["name"] == "main":
        return _in_spans(_de._lambda_spans(mk.masked[mmem["start"]:mmem["end"]]), s["pos"])
    masked = mk.masked[mmem["start"]:mmem["end"]]
    calls = [m.start() for m in re.finditer(r"(?<![\w])%s\s*\(" % re.escape(s["mem"]["name"]), masked)]
    spans = _de._lambda_spans(masked)
    return not calls or all(_in_spans(spans, c) for c in calls) or _in_spans(_de._lambda_spans(s["cls"].masked[s["mem"]["start"]:s["mem"]["end"]]), s["pos"])


def _exception_handling(ctx: _Ctx, s: dict) -> str:
    """spec §4.2 + R-7: caught(루프 안 try/catch) · propagates(감싸지 않음 + throws + main 스레드 + 데몬 아닌 스레드 없음) · unknown."""
    if s["scheduler"] == "cron4j":
        return "caught"                                  # cron4j 는 라이브러리가 작업 예외를 잡는다
    masked = s["cls"].masked[s["mem"]["start"]:s["mem"]["end"]]
    if s["scheduler"] == "one_shot":
        if _all_calls_caught(masked):
            return "caught"
        return "propagates" if re.search(r"\bthrows\b", s["mem"]["header"]) else "unknown"
    if s.get("work_pos") is not None:
        state = _catch_state(masked, s["work_pos"], s.get("loop_start", 0))
        if state == "caught":
            return "caught"
        if state == "rethrow":
            return "unknown"                             # 잡았다가 다시 던짐 — 루프가 끝나지만 main 까지 가는지 정적으로 단정하지 않는다
    if _catch_state(masked, s.get("loop_start", 0), 0, s.get("loop_start", 0)) == "caught":
        return "unknown"                                 # 루프 전체를 감싼 바깥 try — 예외가 잡혀 main 이 정상 반환할 수 있다 (리뷰 #2)
    mk, mmem = ctx.main_k(s.get("main"))
    if mk is not None and not (s["cls"] is mk and s["mem"]["name"] == "main"):
        mmasked = mk.masked[mmem["start"]:mmem["end"]]
        for call in re.finditer(r"(?<![\w])%s\s*\(" % re.escape(s["mem"]["name"]), mmasked):
            if _catch_state(mmasked, call.start()) == "caught":
                return "unknown"                         # main 이 루프 메서드 호출을 감싸 잡는다
    if _spawned(ctx, s):
        return "unknown"
    if not re.search(r"\bthrows\b", s["mem"]["header"]):
        return "unknown"
    if mk is not None and s["mem"]["name"] != "main" and not re.search(r"\bthrows\b", mmem["header"]):
        return "unknown"
    if _nondaemon_threads(ctx, _main_texts(ctx, s.get("main"))):
        return "unknown"
    return "propagates"


# ─── 사이트 수집 ───

def _anchor(ctx: _Ctx, s: dict, main_fqn: str) -> int:
    """k 정렬 키 — main 본문 안 위치(사이트가 main 이면 그 위치, 아니면 그 메서드를 처음 부르는 위치)."""
    mk, mmem = ctx.main_k(main_fqn)
    if mk is None:
        return s["pos"]
    if s["cls"] is mk and s["mem"]["name"] == "main":
        return s["pos"]
    masked = mk.masked[mmem["start"]:mmem["end"]]
    m = re.search(r"(?<![\w])%s\s*\(" % re.escape(s["mem"]["name"]), masked)
    return m.start() if m else len(masked)


def _caller_arg(ctx: _Ctx, k: _K, mem: dict, pname: str):
    """파라미터 pname 의 호출 인자 식과 호출 쪽 (K, 메서드) — 같은 클래스의 첫 호출(람다 안 포함). 없으면 None."""
    idx = next((i for i, p in enumerate(mem.get("params") or []) if p.get("name") == pname), None)
    if idx is None:
        return None
    for caller in k.methods:
        if caller is mem:
            continue
        masked = k.masked[caller["start"]:caller["end"]]
        for m in re.finditer(r"(?<![\w.])%s\s*\(" % re.escape(mem["name"]), masked):
            args = _args(caller["body"], masked, m.end() - 1)
            if idx < len(args):
                return args[idx], caller
    return None


def _resolve_expr(ctx: _Ctx, k: _K, mem: dict, expr: str, pos: int, hops: int = 3):
    """식별자 → 초기화 식(지역 → 파라미터의 호출 인자 → 필드). (식, 그 식의 메서드) — 식별자가 아니면 그대로."""
    e = (expr or "").strip()
    while hops > 0 and re.fullmatch(r"(?:this\s*\.\s*)?\w+", e):
        name = re.sub(r"^this\s*\.\s*", "", e)
        if any(p.get("name") == name for p in mem.get("params") or []):
            hit = _caller_arg(ctx, k, mem, name)
            if hit is None:
                return e, mem
            e, mem = hit[0], hit[1]
            pos = len(mem["body"])
        else:
            _typ, init = _de._decl(name, k, mem, pos)
            if not init:
                return e, mem
            e = init.strip()
        hops -= 1
    return e, mem


def _trace(ctx: _Ctx, k: _K, mem: dict, expr: str, pos: int):
    """설정·리터럴 출처 (config_sources.trace_java_expr) — 파라미터면 호출 쪽 인자 식으로 다시 추적한다."""
    e, m2 = _resolve_expr(ctx, k, mem, expr, pos)
    r = config_sources.trace_java_expr(m2["header"] + m2["body"], k.src, e)
    if r is None and m2 is not mem:
        r = config_sources.trace_java_expr(mem["header"] + mem["body"], k.src, expr)
    return r


def _dialect(ctx: _Ctx, k: _K, mem: dict, parser_var: str, pos: int):
    e, m2 = _resolve_expr(ctx, k, mem, parser_var, pos)
    new = re.search(r"\bnew\s+(?:[\w.]+\.)?CronParser\s*\((.*)\)", e or "", re.S)
    if new:
        d, _m3 = _resolve_expr(ctx, k, m2, new.group(1), len(m2["body"]))
        hit = _DEF_TYPE.search(d or "")
        if hit:
            return _DIALECTS.get(hit.group(1))
    found = {h.group(1) for h in _DEF_TYPE.finditer(k.masked)}
    return _DIALECTS.get(found.pop()) if len(found) == 1 else None


def _cronutils_sites(ctx: _Ctx, k: _K) -> list:
    if not k.uses(_ET_FQN):
        return []
    out = []
    for mem in k.methods:
        masked = k.masked[mem["start"]:mem["end"]]
        body = mem["body"]
        loops = _blocks(masked)
        spans = _de._lambda_spans(masked)
        per_loop = {}
        for t in _TTN.finditer(masked):
            loop = _inner_loop(loops, t.start())
            if loop is None:
                continue
            sl = next((m for m in _SLEEP.finditer(masked, t.end()) if m.start() < loop[2]), None)
            if sl is None:
                continue
            per_loop.setdefault(loop, []).append((t, sl))
        for loop, hits in sorted(per_loop.items()):
            first_sleep = min(sl.start() for _t, sl in hits)
            before = [t for t, _sl in hits if t.end() <= first_sleep] or [hits[0][0]]
            t = before[-1]                                     # 대기 직전 ttn/nextExecution (앞선 로깅 호출이 아니라)
            recv = t.group(1)
            sleep_m = next(sl for tt, sl in hits if tt is t)
            work_lo = _ds._match(masked, sleep_m.end() - 1, "(", ")") + 1
            s = {"scheduler": "cron-utils", "cls": k, "mem": mem, "pos": t.start(), "line": k.line(mem, t.start(2)),
                 "in_lambda": _in_spans(spans, t.start()), "loop_start": loop[1], "problems": [], "recv": recv}
            work = body[work_lo:loop[2]]
            s["work_text"] = work
            wc = _work_call(ctx, k, work)
            s["work_pos"] = work_lo + (_ds._mask(work).find(wc[1]["name"]) if wc else 0)
            s["job_k"], s["job_m"] = (wc[0], wc[1]["name"]) if wc else (k, mem["name"])
            if mem["name"] != "main" and mem["name"].endswith("Loop") and len(mem["name"]) > 4:
                s["label"] = mem["name"][:-4]
            elif wc:
                s["label"] = wc[1]["name"]
            else:
                s["label"] = mem["name"] if mem["name"] != "main" else _strip_suffix(k.name)
            init, m_init = _resolve_expr(ctx, k, mem, recv, t.start())
            if "CompositeExecutionTime" in (init or ""):
                s["problems"].append(_COMPOSITE)
            fc = _FORCRON.search(init or "")
            s["expr_src"] = None
            if fc is None:
                if not s["problems"]:
                    s["problems"].append("trigger_unavailable: cron-utils %s not statically resolvable (%s at %s:%d)" % (_ET, recv, k.name, s["line"]))
            else:
                arg = (init[fc.end():_ds._match(init, fc.end() - 1, "(", ")")] or "").strip()
                arg_e, m_arg = _resolve_expr(ctx, k, m_init, arg, len(m_init["body"]))
                p = _PARSE.fullmatch(arg_e or "")
                if p is None:
                    s["problems"].append("trigger_unavailable: cron-utils cron expression not statically resolvable (%s)" % arg)
                else:
                    s["dialect"] = _dialect(ctx, k, m_arg, p.group(1), len(m_arg["body"]))
                    s["expr_src"] = _trace(ctx, k, m_arg, p.group(2), len(m_arg["body"]))
                    s["expr_text"] = p.group(2).strip()
                    if s["dialect"] is None:
                        s["problems"].append("trigger_unavailable: cron-utils cron definition not statically resolvable (CronType at %s:%d)" % (k.name, s["line"]))
            s["zone"] = _loop_zone(body[loop[1]:loop[2]], body)
            out.append(s)
    return out


_NOW_ZONE_VAR = re.compile(r"\bnow\s*\(\s*([A-Za-z_]\w*)\s*\)")


def _loop_zone(loop_src: str, body: str) -> str:
    """루프의 비교식·now(zone) 에 쓰인 존만 (final review #7): 루프 안 리터럴 → 루프 안 now(<변수>) 의 그 메서드 안 대입 리터럴 → UTC.
    루프 밖 로깅용 ZoneId.of 는 보지 않는다."""
    if _ZONE.search(loop_src or ""):
        return _zone_of(loop_src)
    for v in _NOW_ZONE_VAR.finditer(_ds._mask(loop_src or "")):
        a = re.search(r"\b%s\s*=(?!=)\s*([^;]*);" % re.escape(v.group(1)), body or "")
        if a and _ZONE.search(a.group(1)):
            return _zone_of(a.group(1))
    return "UTC"


def _zone_of(text: str) -> str:
    z = _ZONE.search(text or "")
    if not z:
        return "UTC"                                  # 컨테이너 TZ 는 UTC 로 고정 (spec §6.3)
    return z.group(1) or z.group(2) or "UTC"


def _task_job(ctx: _Ctx, k: _K, mem: dict, expr: str, pos: int, line: int):
    """cron4j 작업 인자 → (job K, job 메서드, 라벨, effects 시작 [(K, text)], problem|None)."""
    e = (expr or "").strip()
    ref = _de._METHOD_REF.fullmatch(e)
    if ref:
        holder = ref.group(1)
        target = k if holder in ("this", k.name, k.fqn) else ctx.resolve(holder, k)
        mm = target.method(ref.group(2)) if target is not None else None
        return k, "run", "run", ([(target, mm["body"])] if mm else []), None
    if "->" in e:
        rest = e[e.find("->") + 2:].strip()
        return k, "run", "run", [(k, rest[1:-1] if rest.startswith("{") and rest.endswith("}") else rest)], None
    new = _de._NEW_CLASS.match(e)
    if new:
        masked = _ds._mask(e)
        n = _de._ANON.search(masked)
        blk = _dr._block_after(masked, _ds._match(masked, n.end() - 1, "(", ")") + 1) if n else None
        if blk:
            inner = e[blk[0] + 1:blk[1]]
            meth = "execute" if re.search(r"\bexecute\s*\(", _ds._mask(inner)) else "run"
            return k, meth, meth, [(k, inner)], None
        target = ctx.resolve(new.group(1).split(".")[-1], k) or ctx.by_fqn.get(new.group(1))
        if target is not None:
            mm = target.method("execute") or target.method("run")
            if mm is not None:
                return target, mm["name"], mm["name"], [(target, mm["body"])], None
        nested = _nested_task(k, new.group(1).split(".")[-1])
        if nested is not None:                         # 4d Task 23: `static class NightlyTask extends Task` 처럼 바깥 클래스 안의 중첩 작업 클래스 — 본문은 바깥 클래스 문맥(정적 호출)으로 푼다
            return k, nested[0], nested[0], [(k, nested[1])], None
        return None, None, "run", [], "trigger_unavailable: cron4j task class %s not found in sources (%s:%d)" % (new.group(1), k.name, line)
    if re.fullmatch(r"(?:this\s*\.\s*)?\w+", e):
        init, m2 = _resolve_expr(ctx, k, mem, e, pos)
        if init and init != e:
            return _task_job(ctx, k, m2, init, len(m2["body"]), line)
    return None, None, "run", [], "trigger_unavailable: cron4j task not statically resolvable (%s at %s:%d)" % (e, k.name, line)


_NESTED_CLASS = r"\bclass\s+%s\b[^{;]*"
_TASK_METHOD = re.compile(r"\b(?:public\s+|protected\s+)?void\s+(execute|run)\s*\(")


def _nested_task(k: _K, simple: str):
    """바깥 클래스 k 안의 중첩 클래스 simple 의 execute(…)·run() 본문 → (메서드 이름, 본문) | None. 첫 매치만, 중첩 클래스는 한 단계."""
    m = re.search(_NESTED_CLASS % re.escape(simple), k.masked)
    blk = _dr._block_after(k.masked, m.end()) if m else None
    if not blk:
        return None
    inner = k.masked[blk[0] + 1:blk[1]]
    mm = _TASK_METHOD.search(inner)
    body = _dr._block_after(inner, _ds._match(inner, inner.find("(", mm.end() - 1), "(", ")") + 1) if mm else None
    if body is None:
        j = inner.find("{", mm.end()) if mm else -1          # throws 절이 있으면 { 까지 건너뛴다
        body = (j, _ds._match(inner, j, "{", "}")) if j >= 0 else None
    if not body:
        return None
    off = blk[0] + 1
    return mm.group(1), k.src[off + body[0] + 1:off + body[1]]


def _cron4j_sites(ctx: _Ctx, k: _K) -> list:
    if not k.uses(_C4J_FQN):
        return []
    out = []
    level = _dr._class_level(k)
    fields = {m.group(1) for m in _NEW_C4J.finditer(level) if m.group(1)}
    for mem in k.methods:
        masked = k.masked[mem["start"]:mem["end"]]
        body = mem["body"]
        spans = _de._lambda_spans(masked)
        vars_ = {m.group(1) for m in _NEW_C4J.finditer(masked) if m.group(1)} | fields
        vars_ |= {m.group(1) for m in re.finditer(r"\b%s\s+(\w+)\s*[=;,)]" % re.escape(_C4J), masked)}
        calls = [c for c in _C4J_CALL.finditer(masked) if c.group(1) in vars_]
        started = {c.group(1) for c in calls if c.group(2) == "start"}
        for c in calls:
            call = c.group(2)
            if call not in ("schedule", "scheduleFile", "addTaskCollector"):
                continue
            line = k.line(mem, c.start(2))
            s = {"scheduler": "cron4j", "cls": k, "mem": mem, "pos": c.start(), "line": line, "in_lambda": _in_spans(spans, c.start()),
                 "loop_start": 0, "problems": [], "dialect": "cron4j", "zone": _zone_of(body), "work_pos": None}
            if c.group(1) not in started:
                s["problems"].append("%s (%s#%s: %s.start() not called)" % (_NO_MAIN, k.name, mem["name"], c.group(1)))
            if call != "schedule":
                s.update(label=call, job_k=k, job_m=mem["name"], seeds=[], expr_src=None, expr_text=None)
                s["problems"].append(_UNSUPPORTED_C4J)
                out.append(s)
                continue
            args = _args(body, masked, c.end() - 1)
            if len(args) != 2:
                s.update(label="run", job_k=k, job_m=mem["name"], seeds=[], expr_src=None, expr_text=None)
                s["problems"].append("trigger_unavailable: unrecognized cron4j schedule arity %d (%s:%d)" % (len(args), k.name, line))
                out.append(s)
                continue
            pat = args[0]
            wrap = _NEW_PATTERN.fullmatch(pat)
            if wrap:
                pat = wrap.group(1)
            s["expr_text"] = pat.strip()
            s["expr_src"] = _trace(ctx, k, mem, pat, c.start())
            jk, jm, label, seeds, problem = _task_job(ctx, k, mem, args[1], c.start(), line)
            s.update(job_k=jk or k, job_m=jm or "run", label=label, seeds=seeds)
            if problem:
                s["problems"].append(problem)
            out.append(s)
    return out


# ── hand_rolled ──

def _ext_reads(ctx: _Ctx, k: _K, text: str) -> list:
    """JDK 밖 정적 `<X>.now()`·`<X>.current*()` → [(X FQN, X K|None)] (F-I6)."""
    out = []
    for m in _EXT_READ.finditer(_ds._mask(text)):
        q = m.group(1)
        if "." in q:
            fqn = q
        else:
            if q in _JDK_SIMPLE and not any(i.endswith("." + q) and not i.startswith(_JDK) for i in k.imports):
                continue
            fqn = next((i for i in k.imports if i.endswith("." + q)), None)
            if fqn is None:
                cand = "%s.%s" % (k.package, q) if k.package else q
                fqn = cand if cand in ctx.by_fqn else next((i[:-1] + q for i in k.imports if i.endswith(".*") and not i.startswith(_JDK)), cand)
        if fqn.startswith(_JDK):
            continue
        out.append((fqn, ctx.by_fqn.get(fqn), m.group(2)))
    return out


def _cond_target(ctx: _Ctx, k: _K, mem: dict, cond_src: str, cond_pos: int):
    """비교식의 목표 시각 → ({"target", "seconds", "source"}, None) | (None, None)(목표 없음) — source None 이면 리터럴."""
    def literal(text):
        lt = _LT_OF.search(text) or None
        if lt:
            h, mi, se = int(lt.group(1)), int(lt.group(2)), lt.group(3)
            if h < 24 and mi < 60:
                return "%02d:%02d" % (h, mi) + (":%02d" % int(se) if se else ""), bool(se)
        p = _LT_PARSE.search(text) or _HHMM.search(text)
        if p:
            return p.group(1), p.group(1).count(":") == 2
        return None

    hit = literal(cond_src)
    if hit:
        return {"target": hit[0], "seconds": hit[1], "source": None}
    hh, mm = _HOUR_EQ.search(cond_src), _MIN_EQ.search(cond_src)
    if hh and mm and int(hh.group(1)) < 24 and int(mm.group(1)) < 60:
        ss = _SEC_EQ.search(cond_src)
        return {"target": "%02d:%02d" % (int(hh.group(1)), int(mm.group(1))) + (":%02d" % int(ss.group(1)) if ss else ""), "seconds": bool(ss), "source": None}
    masked = _ds._mask(cond_src)
    for idm in re.finditer(r"(?<![\w.])([A-Za-z_]\w*)\b(?!\s*\()", masked):
        name = idm.group(1)
        if name in _KEYWORDS or name in ("true", "false", "null") or (name[:1].isupper() and masked[idm.end():].lstrip().startswith(".")):
            continue
        rhs = config_sources._assignment(name, (mem["body"][:cond_pos], k.src))
        if rhs is not None:
            lit = literal(rhs)
            if lit:
                return {"target": lit[0], "seconds": lit[1], "source": None, "ident": name}
            inner = _LT_PARSE_ANY.fullmatch(rhs)
            if inner:
                rhs = inner.group(1)
        r = config_sources.trace_java_expr(mem["header"] + mem["body"][:cond_pos], k.src, rhs if rhs is not None else name)
        if r and r.get("kind") == "source":
            return {"target": None, "seconds": False, "source": r, "ident": name}
        if r and r.get("kind") == "literal" and isinstance(r.get("value"), str) and _HHMM.fullmatch('"%s"' % r["value"]):
            return {"target": r["value"], "seconds": r["value"].count(":") == 2, "source": None, "ident": name}
    return None


_TIMEISH = re.compile(r"\.\s*(?:equals|isAfter|isBefore|compareTo)\s*\(|\bget(?:Hour|Minute|Second)s?\s*\(|\bHOUR_OF_DAY\b|\bMINUTE\b")


def _timeish(k: _K, mem: dict, cond_src: str, cond_pos: int) -> bool:
    """비교식이 현재 시각 값을 비교하는가 — 시각 API 를 직접 부르거나, 시각 API 로 초기화된 식별자를 비교한다."""
    cm = _ds._mask(cond_src)
    if not _TIMEISH.search(cm):
        return False
    if _TIME_READ.search(cm) or _EXT_READ.search(cm):
        return True
    for idm in re.finditer(r"(?<![\w.])([a-z_]\w*)\b(?!\s*\()", cm):
        rhs = config_sources._assignment(idm.group(1), (mem["body"][:cond_pos], ""))
        if rhs and (_TIME_READ.search(_ds._mask(rhs)) or _EXT_READ.search(_ds._mask(rhs))):
            return True
    return False


def _window_ms(cond_src: str):
    """window 비교의 폭(ms) — 비교식의 시각 리터럴 두 개(하한·상한) 차. 정하지 못하면 None."""
    vals = []
    for m in _LT_OF.finditer(cond_src):
        vals.append(((int(m.group(1)) * 60 + int(m.group(2))) * 60 + int(m.group(3) or 0)) * 1000)
    for m in _HHMM.finditer(cond_src):
        parts = [int(x) for x in m.group(1).split(":")] + [0]
        vals.append(((parts[0] * 60 + parts[1]) * 60 + parts[2]) * 1000)
    return (max(vals) - min(vals)) if len(vals) >= 2 else None


def _compare(cond_masked: str) -> str:
    after = re.search(r"\bisAfter\s*\(", cond_masked)
    before = re.search(r"\bisBefore\s*\(", cond_masked)
    neg_before = re.search(r"!\s*[\w.()\s]*?\bisBefore\s*\(", cond_masked)
    if after and before and not neg_before:
        return "window"
    if neg_before or after or re.search(r"\bcompareTo\s*\([^;]*?\)\s*>=?\s*0", cond_masked) or re.search(r">=", cond_masked):
        return "after"
    return "equals"


def _granularity(target: dict, text: str) -> str:
    if target.get("seconds") or re.search(r"\bSECONDS?\b|\bgetSeconds?\s*\(|\"HH:mm:ss\"", text):
        return "second"
    return "minute"


def _sleep_ms(ctx: _Ctx, k: _K, mem: dict, loop_masked: str, loop_src: str, loop_pos: int):
    sl = _SLEEP.search(loop_masked)
    if sl is None:
        return "unknown"
    unit_ms = _ds._UNIT_MS.get(sl.group(1) or "MILLISECONDS")
    args = _args(loop_src, loop_masked, sl.end() - 1)
    if unit_ms is None or len(args) != 1:
        return "unknown"
    r = config_sources.trace_java_expr(mem["header"] + mem["body"][:loop_pos + sl.start()], k.src, args[0])
    if r and r.get("kind") == "literal" and isinstance(r.get("ms"), int):
        return int(r["ms"] * unit_ms)
    if r and r.get("kind") == "source" and isinstance(r.get("default"), int) and not isinstance(r.get("default"), bool):
        return int(r["default"] * unit_ms)
    return "unknown"


def _holders(ctx: _Ctx, mk: _K, mmem: dict) -> list:
    """hand_rolled 루프를 찾을 메서드: main 과 main 이 (람다 안 포함) 부르는 같은 클래스 메서드."""
    out = [mmem]
    masked = mk.masked[mmem["start"]:mmem["end"]]
    for m in _CALL.finditer(masked):
        mm = mk.method(m.group(1)) if m.group(1) not in _KEYWORDS else None
        if mm is not None and mm not in out and mm["name"] != "main":
            out.append(mm)
    return out


def _hand_rolled_sites(ctx: _Ctx, mk: _K, mmem: dict) -> list:
    out = []
    for mem in _holders(ctx, mk, mmem):
        masked = mk.masked[mem["start"]:mem["end"]]
        body = mem["body"]
        for lp in _INFINITE.finditer(masked):
            blk = _dr._block_after(masked, lp.end())
            if not blk:
                continue
            lo, hi = blk
            loop_masked, loop_src = masked[lo:hi + 1], body[lo:hi + 1]
            if _TTN.search(loop_masked):
                continue                                   # cron-utils 루프
            reads = bool(_TIME_READ.search(loop_masked))
            ext = _ext_reads(ctx, mk, loop_src)
            for (_fqn, xk, meth) in ext:
                xm = xk.method(meth) if xk is not None else None
                if xm is not None and _TIME_READ.search(_ds._mask(xm["body"])):
                    reads = True
            for c in _CALL.finditer(loop_masked):                # 같은 클래스 헬퍼가 시각을 읽는 경우(1단계)
                hm = mk.method(c.group(1)) if c.group(1) not in _KEYWORDS else None
                if hm is not None and _TIME_READ.search(_ds._mask(hm["body"])):
                    reads = True
            if not reads and not ext:
                continue
            ifs = []
            for iff in _IF.finditer(loop_masked):
                cclose = _ds._match(loop_masked, iff.end() - 1, "(", ")")
                cond_src = loop_src[iff.end():cclose]
                ifs.append((iff, cclose, cond_src, _cond_target(ctx, mk, mem, cond_src, lo + iff.end())))
            picked = [x for x in ifs if x[3] is not None]
            if not picked:                               # 리뷰 #4: 시각 비교인데 목표를 추적하지 못함 → 목표 None 사이트(사유 config_source_dynamic:)
                picked = [(iff, cclose, cond_src, {"target": None, "seconds": False, "source": None}) for iff, cclose, cond_src, _t in ifs
                          if _timeish(mk, mem, cond_src, lo + iff.end())][:1]
            for iff, cclose, cond_src, target in picked:
                ib = _dr._block_after(loop_masked, cclose + 1)
                if ib:
                    work_lo, work_hi = lo + ib[0] + 1, lo + ib[1]
                else:
                    work_lo = lo + cclose + 1
                    work_hi = work_lo + len(config_sources._split_top(body[work_lo:lo + hi], ";")[0]) + 1
                work = body[work_lo:work_hi]
                wc = _work_call(ctx, mk, work, exclude=(mem["name"],))
                if target["target"] is None and target["source"] is None and wc is None:
                    break
                cm = _ds._mask(cond_src)
                s = {"scheduler": "hand_rolled", "cls": mk, "mem": mem, "pos": lp.start(), "line": mk.line(mem, lp.start()),
                     "in_lambda": False, "loop_start": lo, "problems": [], "work_text": work,
                     "work_pos": work_lo + (_ds._mask(work).find(wc[1]["name"]) if wc else 0),
                     "job_k": wc[0] if wc else mk, "job_m": wc[1]["name"] if wc else mem["name"],
                     "label": wc[1]["name"] if wc else (mem["name"] if mem["name"] != "main" else _strip_suffix(mk.name)),
                     "target": target, "compare": _compare(cm), "granularity": _granularity(target, cond_src + " " + loop_src),
                     "zone": _loop_zone(loop_src, body), "loop_sleep_ms": _sleep_ms(ctx, mk, mem, loop_masked, loop_src, lo),
                     "ext_reads": ext, "jdk_read": bool(_TIME_READ.search(loop_masked)), "window_ms": _window_ms(cond_src)}
                out.append(s)
                break
    return out


# ── one_shot ──

def _one_shot_site(ctx: _Ctx, mk: _K, mmem: dict):
    texts = ctx.reach([(mk, mmem["body"])])
    pats = forms.signal_patterns("plain")
    for k, text in texts:
        masked = _ds._mask(text)
        if _dr._LOOP.search(masked) or _THREADING.search(masked) or _BLOCKING.search(masked):
            return None
    for k in {id(k): k for k, _t in texts}.values():
        if any(p.search(k.masked) for p in pats):
            return None                                     # F5·F8·F9 스케줄러 (Review Focus 3)
    eff, urls, _texts = ctx.effects([(mk, mmem["body"])])
    writes = [t for t in eff["order"] if eff["kinds"][t] & {"insert", "update", "delete"}]
    if not writes and not urls and not any(_HTTP.search(_ds._mask(t)) for _k, t in texts):
        return None                                         # effects 0 인 main 은 F9 가 아니다 (plain-java Tool 등)
    return {"scheduler": "one_shot", "cls": mk, "mem": mmem, "pos": 0, "line": _main_line(mk, mmem),
            "in_lambda": False, "loop_start": 0, "problems": [], "work_text": mmem["body"], "work_pos": None,
            "job_k": mk, "job_m": "main", "label": _strip_suffix(mk.name), "exit_texts": texts}


def _main_line(k: _K, mem: dict) -> int:
    """main 선언(`main(` 토큰)의 소스 줄 — header 는 본문 `{` 바로 앞까지의 원문이다."""
    base = mem["start"] - 1 - len(mem["header"])
    m = re.search(r"\bmain\s*\(", mem["header"])
    return k.src.count("\n", 0, base + (m.start() if m else len(mem["header"]))) + 1


def _collect(ctx: _Ctx) -> list:
    """앱의 F9 사이트 — 이름·k·main 까지 정한다."""
    lib = []
    for k in ctx.classes:
        lib += _cronutils_sites(ctx, k) + _cron4j_sites(ctx, k)
    by_main, orphans = {}, []
    for s in lib:
        info, why = ctx.main_of(s["cls"].fqn, s["mem"]["name"])
        s["main"] = info.main if info is not None else None
        s["main_info"], s["main_reason"] = info, why
        if s["main"]:
            by_main.setdefault(s["main"], []).append(s)
        else:
            orphans.append(s)
    for jm in ctx.project.mains:
        mk, mmem = ctx.main_k(jm.fqn)
        if mk is None:
            continue
        hr = _hand_rolled_sites(ctx, mk, mmem)
        for s in hr:
            s.update(main=mk.fqn, main_info=MainInfo(mk.fqn, "plain", ""), main_reason=None)
        group = by_main.setdefault(mk.fqn, []) if (hr or mk.fqn in by_main) else None
        if group is not None:
            group += hr
            continue
        os_site = _one_shot_site(ctx, mk, mmem)
        if os_site is not None:
            os_site.update(main=mk.fqn, main_info=MainInfo(mk.fqn, "plain", ""), main_reason=None)
            by_main[mk.fqn] = [os_site]
    out = []
    for main_fqn, group in by_main.items():
        group.sort(key=lambda s: (_anchor(ctx, s, main_fqn), s["pos"]))
        _name(group, main_fqn)
        out += group
    by_cls = {}
    for s in orphans:
        by_cls.setdefault(s["cls"].fqn, []).append(s)
    for cls_fqn, group in by_cls.items():
        group.sort(key=lambda s: (s["mem"]["start"], s["pos"]))
        _name(group, cls_fqn)
        out += group
    return out


def _name(group: list, owner_fqn: str) -> None:
    simple = owner_fqn.rsplit(".", 1)[-1]
    counts = {}
    for s in group:
        counts[s["label"]] = counts.get(s["label"], 0) + 1
    for k, s in enumerate(group):
        s["k"] = k
        s["name"] = "%s#%s@%d" % (owner_fqn, s["label"], k)
        stem = entry_point.scheduled_file_stem(simple, s["label"])
        pascal = _ds._pascal(simple) + _ds._pascal(s["label"])
        if counts[s["label"]] > 1:
            stem, pascal = "%s-%d" % (stem, k), "%s%d" % (pascal, k)
        s["file_stem"], s["pascal_name"] = stem, pascal


def _lifecycle(s: dict) -> str:
    return "terminating" if s["scheduler"] == "one_shot" else "resident"


# ─── 판정 재료 ───

def _site_json(s: dict) -> dict:
    out = {"class": s["cls"].fqn, "method": s["mem"]["name"], "line": s["line"]}
    if s.get("in_lambda"):
        out["in_lambda"] = True
    return out


def _source_info(ctx: _Ctx, r: dict, origins) -> dict:
    """trace 결과(source) → {kind, (file), key, default, via, value} — value 는 지금 설정값(classpath 파일·sysprop/env 기본값)."""
    src = dict(r["source"])
    info = config_sources.resolve(ctx.index, r["key"], origins) if src.get("kind") == "classpath_file" else None
    default = r.get("default")
    if src.get("kind") in ("sysprop", "sysenv"):
        src["default"] = default
    via = config_sources.checked_via(ctx.adapter, src, r["key"])
    value = (info or {}).get("value") if info else default
    return {"source": src, "key": r["key"], "default": default, "via": via, "value": value if isinstance(value, str) else (str(value) if value is not None else None)}


def _source_json(si: dict) -> dict:
    out = {"kind": si["source"].get("kind")}
    if si["source"].get("file"):
        out["file"] = si["source"]["file"]
    out.update(key=si["key"], default=si["default"], via=si["via"])
    return out


def _facts(ctx: _Ctx, s: dict) -> dict:
    """사이트별 판정 재료(캐시): seeds·effects·cron/clock 출처·trigger.kind."""
    if "_facts" in s:
        return s["_facts"]
    k = s["cls"]
    seeds, depth = s.get("seeds"), 3
    if seeds is None:                                   # 작업 영역(호출 지점)에서 시작 — 작업 메서드 본문이 0단계가 되도록 한 단계 더 (spec §4.2 "작업 본문 3단계")
        seeds, depth = [(k, s.get("work_text") or "")], (4 if s["scheduler"] in ("cron-utils", "hand_rolled") else 3)
    eff, urls, texts = ctx.effects(seeds, depth)
    origins = {str(c.path) for c, _t in texts} | {str(k.path)}
    f = {"eff": eff, "urls": urls, "texts": texts, "origins": origins, "problems": list(s["problems"]), "expr": None, "source": None, "ext": False}
    if s["scheduler"] in ("cron-utils", "cron4j"):
        r = s.get("expr_src")
        if s.get("expr_text") is not None and r is None and not f["problems"]:
            f["problems"].append("trigger_unavailable: %s cron expression is built dynamically and not statically resolvable (%s at %s:%d)"
                                 % (s["scheduler"], s["expr_text"], k.name, s["line"]))
            f["problems"].append(_DYNAMIC)
        elif r is not None and r.get("kind") == "literal":
            f["expr"] = r.get("value") if isinstance(r.get("value"), str) else (str(r["ms"]) if "ms" in r else None)
        elif r is not None and r.get("kind") == "source":
            si = _source_info(ctx, r, ctx.all_origins)
            f["source"], f["expr"] = si, si["value"]
            f["ext"] = si["via"] in ("overlay_file", "env")
        lib = "cronutils" if s["scheduler"] == "cron-utils" else "cron4j"
        f["tkind"] = "%s.%s" % (lib, "externalized" if r is not None and r.get("kind") == "source" else "hardcoded")
    elif s["scheduler"] == "hand_rolled":
        t = s["target"]
        if t["source"] is not None:
            si = _source_info(ctx, t["source"], ctx.all_origins)
            f["source"] = si
            f["ext"] = si["via"] is not None
            f["target"] = si["value"] if isinstance(si["value"], str) and _HHMM.fullmatch('"%s"' % si["value"]) else None
        else:
            f["target"] = t["target"]
        f["tkind"] = "clock.externalized" if t["source"] is not None else "clock.hardcoded"
        pkgs = {s["job_k"].package, k.package}
        if s.get("main_info") is not None:
            pkgs.add(s["main_info"].main.rsplit(".", 1)[0])
        f["scope"] = sorted(p for p in pkgs if p)            # spec §7.2: 작업 클래스와 main 클래스의 패키지
    else:
        f["tkind"] = "oneshot"
    s["_facts"] = f
    return f


def _f9_cohabitant(ctx: _Ctx, o: dict) -> dict:
    """F9 사이트 o 를 동거 작업으로 본 판정 (spec §10): cron 라이브러리 → agent *_suppress, 자체 루프 → 통제 불가."""
    f = _facts(ctx, o)
    c = {"name": o["name"], "form": "F9", "scheduler": o["scheduler"], "controllable": False, "via": "none",
         "effects": _dr._effects_json(f["eff"], f["urls"]), "blocked_by": None, "site": _site_json(o), "trigger_kind": f["tkind"],
         "_unknown": f["eff"]["db_calls"] and not f["eff"]["order"] and not f["urls"], "_overrides": [], "_args": []}
    if o["scheduler"] in ("cron-utils", "cron4j") and not o.get("in_lambda") and not f["problems"] and isinstance(f["expr"], str) and f["expr"].strip():
        c.update(controllable=True, via="agent", neutralized_by="agent", expr=f["expr"],
                 cron_dialect=o.get("dialect"), zone=o.get("zone") or "UTC")   # 가드가 무력화 해제 시에도 방언·존으로 계산 (final review #3)
    return c


def f8_cohabitants(root, main_fqn: str, project=None) -> list:
    """F8 대상(detect_executor)의 같은 main F9 등록 → 동거 작업 (spec §10 "F9 등록도 동거 목록에"). F9 사이트가 없으면 []."""
    project = project or scan_project(root)
    libs = (_ET_FQN.rsplit(".", 1)[0], _C4J_FQN.rsplit(".", 1)[0])
    if not any(any(x in t for x in libs) or _TIME_READ.search(t) for t in project.classes.values()):
        return []                                         # F9 사이트가 될 수 없는 앱 — 경량 모델도 만들지 않는다
    ctx = _Ctx(project, root)
    return [_f9_cohabitant(ctx, s) for s in ctx.sites if s.get("main") == main_fqn and s["scheduler"] != "one_shot"]


def _readiness_facts(ctx: _Ctx, s: dict, agent) -> dict:
    facts = {"agent": agent_plan.fires_target(agent), "listen_port": None, "quartz_jdbc": None, "log_literal": None}
    mk, mmem = ctx.main_k(s.get("main"))
    if mk is None:
        return facts
    body = mmem["body"]
    facts["listen_port"] = _dqp._listen_port(body)
    masked = _ds._mask(body)
    if s["scheduler"] == "hand_rolled" and s["cls"] is mk and s["mem"]["name"] == "main":
        before = [m for m in _dqp._PRINT.finditer(body) if m.start() < s["pos"] and readiness.literal_prefix(m.group(1))]
        if before:
            facts["log_literal"] = before[-1].group(1)
            return facts
        anchor = s["pos"]
    else:
        anchors = [m.end() for m in re.finditer(r"\.\s*start\s*\(", masked)] + [_anchor(ctx, s, mk.fqn)]
        anchor = max(anchors)
    for m in _dqp._PRINT.finditer(body, min(anchor, len(body))):
        if readiness.literal_prefix(m.group(1)):
            facts["log_literal"] = m.group(1)
            break
    return facts


def _exit_mapping(s: dict) -> dict:
    """Global Constraints `exit_code.mapping` 표기 규칙 — 리터럴 System.exit(0)·정상 반환 → "0": "success", 그 밖 리터럴 → "System.exit(n)",
    잡히지 않은 예외 → "1": "uncaught exception"(리터럴 System.exit(1) 이 있으면 그 표기가 이긴다)."""
    codes = set()
    for _k, text in s.get("exit_texts") or []:
        codes |= {int(x) for x in _EXIT.findall(_ds._mask(text))}
    if not _TAIL_EXIT.search(_ds._mask(s["mem"]["body"]).rstrip()):
        codes.add(0)                                      # main 끝이 System.exit·throw 가 아니면 정상 반환이 있다
    mapping = {str(n): ("success" if n == 0 else "System.exit(%d)" % n) for n in codes}
    if 1 not in codes and not _all_calls_caught(_ds._mask(s["mem"]["body"])):
        mapping["1"] = "uncaught exception"              # main 이 모든 예외를 잡으면 잡히지 않은 예외 경로가 없다 (리뷰 #5)
    return dict(sorted(mapping.items(), key=lambda kv: int(kv[0])))


def _in_clock_scope(fqn: str, prefix: str) -> bool:
    """clock.scope 경계 — agent ClockInstaller 와 같다: 같은 이름 · prefix + "." · prefix + "$" (final review #1)."""
    return fqn == prefix or fqn.startswith(prefix + ".") or fqn.startswith(prefix + "$")


def _clock_reasons(ctx: _Ctx, s: dict, f: dict) -> list:
    """시각 읽기 범위(§4.3, F-I6) → 폴링 간격(§7.3) 순 (Ruling T1-a)."""
    out = []
    scope = f["scope"]
    for fqn, xk, meth in s.get("ext_reads") or []:
        in_scope = any(_in_clock_scope(fqn, p) for p in scope)
        xm = xk.method(meth) if xk is not None else None
        if xk is None or not in_scope or xm is None or not _TIME_READ.search(_ds._mask(xm["body"])):
            out.append("trigger_unavailable: clock read outside app scope (%s)" % fqn)
    sleep = s["loop_sleep_ms"]
    if sleep == "unknown" or (s["compare"] == "equals" and sleep >= _WINDOW_MS[s["granularity"]]):
        out.append(_POLL)
    elif s["compare"] == "window" and (s.get("window_ms") is None or sleep >= s["window_ms"]):
        out.append(_POLL)                                # Ruling T6-e: 창 폭 ≤ 폴링 간격(또는 폭을 모름)이면 창 안 폴링을 보장하지 못한다
    return out


# ─── 진입점 조립 ───

def _cron_lib_version(ctx: _Ctx, sched: str) -> str:
    """라이브러리 버전 — prepare-test-env 가 잰 runtime.json `cron_libs` 가 있으면 그 값, 없으면 pom.xml 선언 버전, 둘 다 없으면 unknown."""
    try:
        data = json.loads((ctx.root / RUNTIME_JSON).read_text(encoding="utf-8")) if (ctx.root / RUNTIME_JSON).is_file() else {}
    except (OSError, ValueError):
        data = {}
    measured = data.get("cron_libs") if isinstance(data, dict) else None
    if isinstance(measured, dict) and isinstance(measured.get(sched), str):
        return measured[sched]
    return agent_plan.declared_cron_lib_versions(agent_plan._build_text(getattr(ctx.project, "module_root", None) or ctx.root)).get(sched, "unknown")


def _build(ctx: _Ctx, s: dict, isolation=None) -> dict:
    k, f = s["cls"], _facts(ctx, s)
    reasons, warnings = [], []
    if isolation:                                        # Ruling T6-f: F9 격리는 spec 이 정한다(상주 db_per_test, 1회 실행형 DB effects 유무) — 강제값은 쓰지 않고 남긴다
        warnings.append("isolation %s ignored for cron_main" % isolation)
    main_info = s.get("main_info")
    if s.get("main_reason"):
        reasons.append(s["main_reason"])
    reasons += f["problems"]
    sched = s["scheduler"]
    tkind = f["tkind"]
    item = readiness.load(ctx.root)["entries"].get(s["name"]) or {}
    fire_lead_s = item.get("fire_lead_s") or readiness.DEFAULT_FIRE_LEAD_S
    # ── 재정의(스케줄) ──
    overrides, trig_args = [], []
    si = f.get("source")
    if si is not None:
        ov = {"key": si["key"], "source": dict(si["source"]), "via": si["via"], "role": "schedule"}
        overrides.append(ov)
        if sched in ("cron-utils", "cron4j"):
            if si["via"] in ("overlay_file", "env"):
                trig_args.append("--%s=%s" % (si["key"], _PLACEHOLDER.get(s.get("dialect") or "", "${FIRE_CRON}")))
            elif si["via"] == "jvm_sysprop":
                reasons.append("trigger_unavailable: cron key %s can only be overridden via overlay_file or env (values with spaces cannot go through JAVA_TOOL_OPTIONS)"
                               % si["key"])
            else:
                reasons.append("config_source_dynamic: no override path for %s (source %s)" % (si["key"], si["source"].get("kind")))
        elif si["via"] is not None:
            trig_args.append("--%s=${FIRE_TIME}" % si["key"])
        else:
            reasons.append("config_source_dynamic: no override path for %s (source %s)" % (si["key"], si["source"].get("kind")))
    if sched == "hand_rolled" and si is None and f["target"] is None:
        reasons.append(_DYNAMIC)
    # ── 효과·DB·외부 ──
    eff, urls, texts = f["eff"], f["urls"], f["texts"]
    target, others = _dr._target(eff, urls, _dr._url_call(texts)) if texts else (None, [])
    sd = {"name": s["name"], "texts": texts, "eff": eff, "urls": urls}
    ext_iso, hosts, lock_key = _de._external(SimpleNamespace(index=ctx.index, boot=False), sd, f["origins"], reasons)
    ext_iso["source"] = "detect_cron_main"
    db_ovs, comps = _de._db_overrides(SimpleNamespace(index=ctx.index, all_origins=ctx.all_origins, adapter=ctx.adapter), sd, f["origins"], reasons)
    base_ovs = []
    for u in urls:
        info = config_sources.resolve(ctx.index, u, ctx.all_origins)
        if info is not None:
            base_ovs.append({"key": u, "source": info["source"], "via": config_sources.checked_via(ctx.adapter, info["source"], u), "role": "base_url"})
    for r in config_sources.entry_reasons(ctx.index, f["origins"], db_ovs + base_ovs):
        if not r.startswith(("external_url_hardcoded:", "jdbc_url_hardcoded:")) and r != "config_source_dynamic: DB URL source not resolved statically":
            reasons.append(r)
    uses_db = bool(eff["order"]) or eff["db_calls"] or bool(comps)
    # ── 동거 작업 (같은 main: 다른 F9 + F8·F5, spec §10) ──
    coh = []
    if s.get("main"):
        for o in ctx.sites:
            if o is s or o["scheduler"] == "one_shot":
                continue
            if o.get("main") == s["main"]:
                coh.append(_f9_cohabitant(ctx, o))
            elif o.get("main") is None:                        # main 을 정할 수 없는 F9 사이트 — 같은 JVM 일 수 있다 → 통제 불가(4b F8 규칙)
                c = _f9_cohabitant(ctx, o)
                c.update(controllable=False, via="none")
                c.pop("neutralized_by", None)
                c.pop("expr", None)
                c.pop("cron_dialect", None)
                c.pop("zone", None)
                coh.append(c)
        ex = ctx.executor_ctx()
        if ex is not None:
            exec_coh = []
            for o in ex.all_sites:
                o_main = ex.main_of(o)[0]
                if o_main is not None and o_main.main == s["main"]:
                    exec_coh.append(_de._cohabitant(ex, o))
            _de._merge_cohabitants(exec_coh, {o["key"] for o in overrides})
            exec_coh += ex.quartz_cohabitants(s["main"])
            for c in exec_coh:
                coh.append(c)
                for ov in c.get("_overrides") or []:
                    if ov["key"] not in {x["key"] for x in overrides}:
                        overrides.append(ov)
                trig_args += c.get("_args") or []
    all_ovs = db_ovs + base_ovs + [o for o in overrides if o["key"] not in {x["key"] for x in db_ovs + base_ovs}]
    # ── 엔트리 ──
    jk = s.get("job_k") or k
    jm = s.get("job_m") or s["mem"]["name"]
    job = {"class": jk.fqn, "method": jm, "site": _site_json(s), "exception_handling": _exception_handling(ctx, s)}
    if sched == "one_shot":
        job["site"] = {"class": k.fqn, "method": "main", "line": s["line"]}
    trigger = {"kind": tkind, "overrides": list(dict.fromkeys(trig_args)), "paths": [], "prefer": None, "unsupported_reason": None,
               "alternatives": [], "extra_await_seconds": 0}
    entry = {"kind": "cron_main", "name": s["name"], "source_file": str(k.path), "file_stem": s["file_stem"], "pascal_name": s["pascal_name"],
             "scheduler": sched, "lifecycle": _lifecycle(s)}
    if sched in ("cron-utils", "cron4j"):
        entry["cron"] = {"dialect": s.get("dialect"), "expr": f["expr"], "zone": s.get("zone") or "UTC",
                         "source": _source_json(si) if si is not None else ({"kind": "literal"} if f["expr"] is not None else None)}
    if sched == "hand_rolled":
        entry["clock"] = {"target": f["target"], "granularity": s["granularity"], "compare": s["compare"], "zone": s["zone"], "scope": f["scope"],
                          "loop_sleep_ms": s["loop_sleep_ms"], "source": _source_json(si) if si is not None else {"kind": "literal"}}
        reasons += _clock_reasons(ctx, s, f)
    entry.update({"job": job, "trigger": trigger,
                  "start_method": {"class": jk.fqn, "method": jm, "signature": "void %s()" % jm, "async": False, "transactional": False},
                  "launch": {"runtime_main": main_info.to_json() if main_info is not None else None},
                  "overrides": all_ovs, "effects": _dr._effects_json(eff, urls),
                  "observe": {"target": target, "others": others, "window_s": WINDOW_S, "min_effects": MIN_EFFECTS},
                  "cohabitants": [_de._strip(c) for c in coh], "cohabitants_uncontrolled": sorted(c["name"] for c in coh if not c["controllable"]),
                  "injection": {"mode": "none"}, "parallel_safety": _ds._parallel_safety([{"name": x.upper(), "access": _dr._ps_access(eff["kinds"][x])} for x in eff["order"]]),
                  "input_axes": [], "external_isolation": ext_iso, "generation": "supported", "generation_reasons": [], "warnings": warnings})
    if hosts:
        entry["external_hosts"] = hosts
    if lock_key:
        entry["lock_key"] = lock_key
    db_reasons = [r for r in reasons if r.startswith(("jdbc_url_hardcoded:", "config_source_dynamic: business"))]
    if sched == "one_shot":
        entry["exit_code"] = {"mapping": _exit_mapping(s)}
        if any(re.search(r"\bSystem\s*\.\s*exit\s*\((?!\s*\d+\s*\))", _ds._mask(t)) for _k, t in s.get("exit_texts") or []):
            reasons.append("config_source_dynamic: one_shot exit code not statically resolvable")    # Ruling T6-d (리뷰 #3)
        entry["isolation"] = {"mode": "db_per_test" if uses_db else "none", "supported": not db_reasons, "reason": db_reasons[0] if db_reasons else None,
                              "components": comps}
        entry["probe"] = {"required": True, "verified": None}
    else:
        entry["isolation"] = {"mode": "db_per_test", "supported": not db_reasons, "reason": db_reasons[0] if db_reasons else None, "components": comps}
    # ── agent 계획 (spec §5.2) + 준비 신호 (R-4: lead 기준값 = readiness.fire_lead_s) ──
    agent = None
    if sched != "one_shot":
        plan_entry = entry                               # 식을 모르는 하드코딩 대상은 발화 사이트를 만들 수 없다 — 동거 무력화만 계획(사유는 위에서)
        if (sched in ("cron-utils", "cron4j") and tkind.endswith(".hardcoded") and f["expr"] is None) or (tkind == "clock.hardcoded" and f["target"] is None):
            plan_entry = dict(entry, trigger=dict(trigger, kind=tkind.replace(".hardcoded", ".externalized")))
        try:
            agent = agent_plan.plan(plan_entry, entry["cohabitants"])
        except ValueError as exc:
            reasons.append("trigger_unavailable: agent plan not representable (%s)" % exc)
        entry["readiness"] = readiness.select(dict(entry, agent=agent), ctx.root, _readiness_facts(ctx, s, agent))
        if entry["readiness"] is None:
            reasons.append(readiness.UNKNOWN_REASON)
            entry_lead = {"fire_lead_s": fire_lead_s}
        else:
            entry_lead = entry["readiness"]
        if agent is not None and agent.get("clock") is not None:
            agent = agent_plan.plan(dict(plan_entry, readiness=entry_lead), entry["cohabitants"])
        if agent:
            entry["agent"] = agent
            entry["injection"]["mode"] = "agent"
            reasons += agent_plan.reasons(dict(entry, agent=agent), ctx.root)
    # ── 관측 창 (spec §6.3, F-I4) ──
    lead_eff = ((entry.get("agent") or {}).get("clock") or {}).get("lead_ms")
    minute_unit = (sched in ("cron-utils", "cron4j") and s.get("dialect") in cron_eval.UNIX_DIALECTS) or (sched == "hand_rolled" and s["granularity"] == "minute")
    if tkind == "clock.hardcoded" and isinstance(lead_eff, int):
        entry["observe"]["window_s"] = max(WINDOW_S, int(math.ceil(lead_eff / 1000.0)) + 30)
    elif tkind.endswith(".externalized") and minute_unit and f["ext"]:
        entry["observe"]["window_s"] = cron_eval.minute_window_s(fire_lead_s)
    # ── 효과·동거 판정 ──
    if target is None:
        reasons.append("trigger_unavailable: no observable effect in job %s (reads only, or no DB/HTTP write within the job's calls)" % s["name"])
    else:
        for c in coh:
            if not c["controllable"] and _dr._overlaps(target, c):
                reasons.append("coexisting_conflict: %s may write the same effect (%s)" % (c["name"], target.get("table") or target.get("url_property")))
    if tkind == "clock.hardcoded":                       # D8 (R-8): 시계 이동이 같은 범위의 시각 기반 동거를 함께 움직인다
        for c in coh:
            in_scope = any(_in_clock_scope(str((c.get("site") or {}).get("class") or ""), p) for p in f["scope"])
            timed = c.get("scheduler") == "hand_rolled" or (c.get("scheduler") == "cron-utils" and c.get("via") != "agent")
            if c.get("form") == "F9" and timed and in_scope:
                reasons.append("coexisting_conflict: clock shift would move cohabitant %s" % c["name"])
    if sched in ("cron-utils", "cron4j") and tkind.endswith(".hardcoded") and f["expr"] is None and not f["problems"]:
        reasons.append(_DYNAMIC)
    gated = {x for x in agent_plan.CRON_LIB_COORDS if x in agent_plan.agent_cron_libs(entry.get("agent"))}   # Ruling T8-a: agent 계획에 라이브러리 사이트(발화·동거 무력화)가 있는 모든 진입점
    if sched in ("cron-utils", "cron4j") and tkind.endswith(".hardcoded"):
        gated.add(sched)
    for lib in sorted(gated):                                                      # 4c spec §5.4: 측정한 라이브러리 버전만
        version = _cron_lib_version(ctx, lib)
        if version not in agent_plan.CRON_LIB_VERSIONS[lib]:
            reasons.append("trigger_unavailable: cron library version %s not supported" % version)
    dialect = None
    for o in db_ovs:
        if o.get("role") == "db_url":
            m = re.match(r"jdbc:(\w+):", (config_sources.resolve(ctx.index, o["key"], ctx.all_origins) or {}).get("value") or "")
            dialect = m.group(1) if m else None
    reasons += forms.scope_reasons(build_registry.classify(ctx.root, getattr(ctx.opts, "build", None), ctx.opts)["build"], dialect, form="F9")   # 4d P-8
    for r in reasons:
        forms.add_reason(entry, r)
    if entry["generation_reasons"]:
        trigger["unsupported_reason"] = entry["generation_reasons"][0]
    else:
        trigger["paths"] = ["property"] if tkind.endswith(".externalized") else (["agent"] if tkind != "oneshot" else ["oneshot"])
        trigger["prefer"] = trigger["paths"][0]
    return entry


# ─── 공개 API ───

def sites(project) -> list:
    """파서 없는 정적 사이트 수집 — [{main, scheduler, k, job: {class, method, site: {class, method, line}}, lifecycle}]."""
    ctx = _Ctx(project)
    return [{"main": s.get("main"), "scheduler": s["scheduler"], "k": s["k"], "name": s["name"],
             "job": {"class": (s.get("job_k") or s["cls"]).fqn, "method": s.get("job_m") or s["mem"]["name"],
                     "site": {"class": s["cls"].fqn, "method": s["mem"]["name"], "line": s["line"]}},
             "lifecycle": _lifecycle(s)} for s in ctx.sites]


def rows(project) -> list:
    """`sites()` 의 가벼운 행 [{name, scheduler, lifecycle, main}] — prepare-test-env(Task 13)가 서비스 렌더링을 정한다(파서 불필요)."""
    return [{"name": s["name"], "scheduler": s["scheduler"], "lifecycle": s["lifecycle"], "main": s["main"]} for s in sites(project)]


# ─── Spring 런타임: CronExpression 자체 스케줄링 루프 (REQ-502c) ───
_CE_FQN = forms.F9_UNKNOWN_TOKENS["spring_cron_expression"]
_CE_SIMPLE = _CE_FQN.rsplit(".", 1)[-1]
_CE_PARSE = re.compile(r"\b(\w+)\s*=\s*(?:[\w.]+\.)?%s\s*\.\s*parse\s*\(" % re.escape(_CE_SIMPLE))
_CE_DIRECT = re.compile(r"\b%s\s*\.\s*parse\s*\([^;]*?\)\s*\.\s*next\s*\(" % re.escape(_CE_SIMPLE))
SPRING_CE_REASON = "form_unknown: spring CronExpression self-scheduling loop"


def spring_rows(project) -> list:
    """spring 런타임 앱의 `CronExpression.parse(..).next(..)` 자체 스케줄링 루프 → form unknown 행(생성 불가). 파서 불필요.
    main 또는 main 이 부르는 같은 클래스 메서드의 루프 안 `.next(` + 대기 + 작업 호출을 본다."""
    by_fqn = {fqn: _K(project, fqn) for fqn in sorted(project.classes)}
    stub = SimpleNamespace(resolve=lambda simple, k: by_fqn.get(project.resolve(simple, k.fqn)) if simple else None)
    out = []
    for jm in project.mains:
        mk = by_fqn.get(jm.fqn)
        mmem = mk.method("main") if mk is not None else None
        if mk is None or mmem is None or not mk.uses(_CE_FQN):          # 값싼 선필터(아래 수신 변수·직접 체인 검사가 실제 판정)
            continue
        recvs = set(m.group(1) for m in _CE_PARSE.finditer(mk.masked))
        found = []
        for mem in _holders(stub, mk, mmem):
            masked = mk.masked[mem["start"]:mem["end"]]
            loops = _blocks(masked)
            for t in re.finditer(r"(?:(?<![\w.])(\w+)\s*|\))\.\s*next\s*\(", masked):
                if t.group(1) is not None:
                    if t.group(1) not in recvs:
                        continue
                elif not _CE_DIRECT.search(masked, max(0, t.start() - 300), t.end()):
                    continue
                loop = _inner_loop(loops, t.start())
                sl = next((m for m in _SLEEP.finditer(masked, t.end()) if loop is not None and m.start() < loop[2]), None) if loop else None
                if sl is None:
                    continue
                work_lo = _ds._match(masked, sl.end() - 1, "(", ")") + 1
                wc = _work_call(stub, mk, mem["body"][work_lo:loop[2]])
                if mem["name"] != "main" and mem["name"].endswith("Loop") and len(mem["name"]) > 4:
                    label = mem["name"][:-4]
                elif wc:
                    label = wc[1]["name"]
                else:
                    label = mem["name"] if mem["name"] != "main" else _strip_suffix(mk.name)
                found.append((mem["start"] + t.start(), label))
                break
        for idx, (_pos, label) in enumerate(sorted(found)):
            out.append(forms.add_reason({
                "kind": "cron_main", "name": "%s#%s@%d" % (mk.fqn, label, idx), "source_file": str(mk.path),
                "file_stem": entry_point.scheduled_file_stem(mk.name, label), "scheduler": "spring_cron_expression",
                "lifecycle": "resident", "trigger_kind": None}, SPRING_CE_REASON))
    return out


def list_row(entry: dict) -> dict:
    row = dict(entry, trigger_kind=(entry.get("trigger") or {}).get("kind"))
    return {k: row[k] for k in _LIST_KEYS if k in row}


def list_rows(root, src_root, parser, runtime, build, project=None, opts=None) -> list:
    """`--list` 행 — 사이트마다 분석한 결과의 list_row (생성 판정 포함). project 가 None 이면 scan_project(root)(src/main/*)."""
    LAST_WARNINGS.clear()
    ctx = _Ctx(project if project is not None else scan_project(root), root, parser, build, opts)
    return [list_row(_build(ctx, s)) for s in ctx.sites]


def analyze(name, root, src_root, parser, runtime, build, isolation=None, project=None, opts=None) -> dict:
    """`--cron-main "<main FQN>#<method>@<k>"` 진입점 batch-map. 없으면 detect.JobNotFound (cli 가 exit 1)."""
    LAST_WARNINGS.clear()
    ctx = _Ctx(project if project is not None else scan_project(root), root, parser, build, opts)
    s = next((x for x in ctx.sites if x["name"] == name), None)
    if s is None:
        raise _detect.JobNotFound("cron main entry not found: %s (known: %s)" % (name, ", ".join(x["name"] for x in ctx.sites) or "-"))
    return _build(ctx, s, isolation)
