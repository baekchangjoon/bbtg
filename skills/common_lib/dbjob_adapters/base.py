"""DB 기반 스케줄러 버전 어댑터 계약 (spec §4.1).

버전별 사실(테이블·컬럼·상태 이름, 프로퍼티 키, 스케줄 문법, 탐지 신호, SQL 템플릿, 능력값)은 전부
`DbJobAdapter` 구현 클래스에만 둔다. 판정기·실행기·`DbJobEnv`는 이 계약의 값만 소비한다(격리 lint, REQ-303).

이 모듈에는 라이브러리 중립 헬퍼(Java 소스 최소 스캐너, 스케줄 최소 간격 계산, 버전 비교)도 있다.
Python 3.9 호환.
"""
from __future__ import annotations

import abc
import re
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from typing import Optional

from common_lib import cron_eval

FAR_PAST = "TIMESTAMP '2000-01-01 00:00:00'"
FAR_FUTURE = "TIMESTAMP '2099-01-01 00:00:00'"
ROLES = ("target", "no_target", "shared", "inject")
_IDENT = re.compile(r"[A-Za-z0-9_$.]+")
_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_TIMESTAMP_LITERAL = re.compile(r"TIMESTAMP '[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}:[0-9]{2}'")
_PLACEHOLDER = re.compile(r"^\$\{([^}:]+)(?::(.*))?\}$", re.S)


# ─── 계약 데이터 ────────────────────────────────────────────────────────────────

@dataclass
class Capabilities:
    """판정기·실행기·DbJobEnv 가 소비하는 능력 데이터(C-I5). kind 문자열 분기 대신 이 값으로 분기한다."""
    schedule: str                                  # "recurring" | "onetime"
    retriggerable_in_same_instance: bool
    supports_inject: bool
    data_writable: dict                            # encoding → bool
    trigger_steps: list
    completion_baseline: str                       # "row" | "none"
    first_failure_marker: Optional[str]
    non_target_probe: bool

    def to_json(self) -> dict:
        out = {}
        for f in sorted(fields(self), key=lambda x: x.name):
            value = getattr(self, f.name)
            if isinstance(value, dict):
                value = {k: value[k] for k in sorted(value)}
            elif isinstance(value, list):
                value = list(value)
            out[f.name] = value
        return out


@dataclass
class Schedule:
    """parse_schedule 결과. kind: cron | interval | fixed_delay | daily | disabled | unknown."""
    kind: str
    period_s: Optional[int] = None
    cron6: list = field(default_factory=list)
    zone: Optional[str] = None
    immediate_initial: bool = False
    min_gap_s: Optional[int] = None                # 연속 발화 사이 최소 간격(초). unknown/미지원 토큰은 0(발화 가능 — 보수)


def not_in(col: str, keep: list):
    """keep 이 비면 절을 생략한다(`NOT IN ()` 문법 오류 방지, C-I7)."""
    if not keep:
        return "", []
    return " AND %s NOT IN (%s)" % (col, ",".join("?" * len(keep))), [{"type": "string", "value": k} for k in keep]


def select_columns(sql: str) -> list:
    """`SELECT a, b AS c, CASE … END AS d FROM …` → 결과 컬럼 이름 목록(별칭 우선, 소문자). 최상위 쉼표로만 나눈다.
    SELECT … FROM 꼴이 아니면 ValueError."""
    m = re.match(r"^\s*SELECT\s+(?:DISTINCT\s+)?(.*?)\s+FROM\s", sql or "", re.I | re.S)
    if not m:
        raise ValueError("SELECT … FROM 꼴이 아님: %r" % sql)
    cols, depth, cur, quote = [], 0, "", None
    for ch in m.group(1) + ",":
        if quote:
            cur += ch
            quote = None if ch == quote else quote
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            text = cur.strip()
            alias = re.search(r"\s+AS\s+([A-Za-z0-9_$]+)$", text, re.I)
            cols.append((alias.group(1) if alias else text.split(".")[-1]).lower())
            cur = ""
        else:
            cur += ch
    return cols


def valid_identifier(name: str) -> bool:
    return bool(name) and bool(_IDENT.fullmatch(name))


def check_tables(meta: dict):
    """SQL 템플릿에 이어 붙는 meta 값이 규칙 밖이면 ValueError(fail-closed — 주입 방지). Java `DbJobAdapter.checkTables` 와 같은 규칙.
    - tables 값: `^[A-Za-z0-9_$.]+$`
    - far_past·far_future: `^TIMESTAMP 'yyyy-mm-dd hh:mm:ss'$`
    - states 값·instance_recurring(None 허용): `^[A-Za-z0-9_]+$`"""
    bad = [t for t in (meta.get("tables") or {}).values() if not valid_identifier(t)]
    if bad:
        raise ValueError("잘못된 테이블 식별자 %r (허용 ^[A-Za-z0-9_$.]+$)" % bad)
    for key in ("far_past", "far_future"):
        if not isinstance(meta.get(key), str) or not _TIMESTAMP_LITERAL.fullmatch(meta[key]):
            raise ValueError("잘못된 %s 리터럴 %r (허용 TIMESTAMP 'yyyy-mm-dd hh:mm:ss')" % (key, meta.get(key)))
    bad = [v for v in (meta.get("states") or {}).values() if not isinstance(v, str) or not _TOKEN.fullmatch(v)]
    if bad:
        raise ValueError("잘못된 상태 값 %r (허용 ^[A-Za-z0-9_]+$)" % bad)
    inst = meta.get("instance_recurring")
    if inst is not None and (not isinstance(inst, str) or not _TOKEN.fullmatch(inst)):
        raise ValueError("잘못된 instance_recurring %r (허용 ^[A-Za-z0-9_]+$)" % inst)


def placeholder(raw: Optional[str]):
    """`${key[:default]}` → (key, default) | None."""
    if raw is None:
        return None
    m = _PLACEHOLDER.match(raw.strip())
    return (m.group(1).strip(), m.group(2)) if m else None


# ─── 버전 비교 ─────────────────────────────────────────────────────────────────

def version_tuple(text: str) -> tuple:
    nums = [int(n) for n in re.findall(r"\d+", text or "")]
    return tuple(nums + [0] * max(0, 4 - len(nums)))


def in_range(version: str, supported: tuple) -> bool:
    """supported = (하한 포함, 상한 미포함)."""
    v = version_tuple(version)
    return version_tuple(supported[0]) <= v < version_tuple(supported[1])


# ─── 스케줄 최소 간격 ──────────────────────────────────────────────────────────

_GAP_REF = datetime(2026, 1, 4, 0, 0, 0, tzinfo=timezone.utc)      # 고정 기준 시각(결정적)


def cron_min_gap(cron6_list: list, zone: Optional[str] = None) -> int:
    """6필드 cron 목록의 연속 발화 최소 간격(초). 미지원 토큰(L·W·#)·발화 없음은 0(발화 가능 — 보수)."""
    fires = []
    try:
        for expr in cron6_list:
            t, span_end = _GAP_REF, None
            for _ in range(60):
                nxt = cron_eval.next_fire(expr, t, zone or "UTC")
                if nxt is None:
                    break
                fires.append(nxt)
                span_end = span_end or nxt
                t = nxt
                if (nxt - span_end).total_seconds() > 8 * 86400 and len(fires) >= 2:
                    break
    except (cron_eval.CronUnsupported, ValueError, KeyError):
        return 0
    fires = sorted(set(fires))
    if len(fires) < 2:
        return 0
    return int(min((b - a).total_seconds() for a, b in zip(fires, fires[1:])))


_ISO = re.compile(r"^P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$", re.I)


def iso_duration_seconds(text: str) -> Optional[int]:
    m = _ISO.match(text.strip())
    if not m or not any(m.groups()) or text.strip().upper().endswith("T"):
        return None
    d, h, mi, s = (int(g) if g else 0 for g in m.groups())
    return d * 86400 + h * 3600 + mi * 60 + s


_DURATION = re.compile(r"^(?:java\.time\.)?Duration\s*\.\s*of(Millis|Seconds|Minutes|Hours|Days)\s*\(\s*(\d+)L?\s*\)$")
_DURATION_UNIT = {"Millis": 0.001, "Seconds": 1, "Minutes": 60, "Hours": 3600, "Days": 86400}


def java_duration_seconds(text: str) -> Optional[int]:
    m = _DURATION.match(text.strip())
    return int(int(m.group(2)) * _DURATION_UNIT[m.group(1)]) if m else None


# ─── Java 소스 최소 스캐너 (어댑터 detect 공용) ─────────────────────────────────

def mask_java(src: str, strings: bool = True) -> str:
    """주석(그리고 strings=True 면 문자열 리터럴 내용)을 공백으로 지운 같은 길이의 텍스트. 줄바꿈은 보존."""
    out, n, i = list(src), len(src), 0

    def blank(a, b):
        for k in range(a, min(b, n)):
            if out[k] != "\n":
                out[k] = " "

    while i < n:
        if src.startswith("//", i):
            j = src.find("\n", i)
            j = n if j < 0 else j
            blank(i, j)
            i = j
        elif src.startswith("/*", i):
            j = src.find("*/", i + 2)
            j = n if j < 0 else j + 2
            blank(i, j)
            i = j
        elif src.startswith('"""', i):
            j = src.find('"""', i + 3)
            j = n if j < 0 else j
            if strings:
                blank(i + 3, j)
            i = j + 3
        elif src[i] in "\"'":
            quote, j = src[i], i + 1
            while j < n and src[j] != quote and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            if strings:
                blank(i + 1, j)
            i = j + 1
        else:
            i += 1
    return "".join(out)


def match_close(masked: str, start: int, open_ch: str = "(", close_ch: str = ")") -> int:
    depth = 0
    for k in range(start, len(masked)):
        ch = masked[k]
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return k
    return len(masked) - 1


def split_args(src: str, masked: str) -> list:
    """최상위 쉼표로 나눈 인자 원문 목록(앞뒤 공백 제거)."""
    parts, depth, start = [], 0, 0
    for k, ch in enumerate(masked):
        if ch in "(<{[":
            depth += 1
        elif ch == ">" and k > 0 and masked[k - 1] == "-":
            continue                                       # 람다 화살표 `->` — 괄호 닫힘이 아니다
        elif ch in ")>}]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(src[start:k].strip())
            start = k + 1
    if src[start:].strip():
        parts.append(src[start:].strip())
    return parts


def string_literal(text: Optional[str]) -> Optional[str]:
    """`"abc"` → abc, 그 밖 → None."""
    if text is None:
        return None
    t = text.strip()
    if len(t) >= 2 and t[0] == '"' and t[-1] == '"':
        return t[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return None


_ATTR = re.compile(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|[\w.\-]+)')
_KEYWORDS = {"if", "for", "while", "switch", "catch", "synchronized", "return", "new", "else", "try", "do", "throw", "super", "this"}


def annotation_args(annots_src: str, name: str) -> Optional[dict]:
    """헤더 원문에서 `@name(...)` 속성 사전. 단일 값은 "value". 없으면 None."""
    masked = mask_java(annots_src)
    m = re.search(r"@(?:[\w.]+\.)?%s\b" % re.escape(name), masked)
    if not m:
        return None
    k = m.end()
    while k < len(masked) and masked[k].isspace():
        k += 1
    if k >= len(masked) or masked[k] != "(":
        return {}
    close = match_close(masked, k)
    args = annots_src[k + 1:close].strip()
    attrs = {key: (string_literal(v) if string_literal(v) is not None else v) for key, v in _ATTR.findall(args)}
    if not attrs and args:
        attrs["value"] = string_literal(args) if string_literal(args) is not None else args
    return attrs


class JavaFile:
    """한 .java 파일의 클래스·메서드 구간. 한 파일에 여러 최상위/중첩 클래스가 있어도 위치로 소속 클래스를 찾는다."""

    def __init__(self, path, src: str):
        self.path, self.src = path, src
        self.masked = mask_java(src)
        pkg = re.search(r"^\s*package\s+([\w.]+)\s*;", self.masked, re.M)
        self.package = pkg.group(1) if pkg else ""
        self.classes = []                         # (name, decl_start, body_start, body_end, decl_text)
        for m in re.finditer(r"\b(class|interface|enum|record)\s+(\w+)", self.masked):
            brace = self.masked.find("{", m.end())
            if brace < 0:
                continue
            head = self.masked.rfind(";", 0, m.start())
            head = max(head, self.masked.rfind("}", 0, m.start()), self.masked.rfind("{", 0, m.start())) + 1
            self.classes.append((m.group(2), head, brace, match_close(self.masked, brace, "{", "}"), src[m.end():brace]))
        self.methods = self._methods()

    def _methods(self) -> list:
        out = []
        for m in re.finditer(r"\b(\w+)\s*\(", self.masked):
            name = m.group(1)
            if name in _KEYWORDS:
                continue
            before = self.masked[:m.start()].rstrip()
            if before.endswith(".") or before.endswith("new") or before.endswith("->") or before.endswith("@"):
                continue
            close = match_close(self.masked, m.end() - 1)
            rest = self.masked[close + 1:]
            t = re.match(r"\s*(?:throws\s+[\w.,\s<>]+?)?\s*\{", rest)
            if not t:
                continue
            body_start = close + 1 + t.end() - 1
            body_end = match_close(self.masked, body_start, "{", "}")
            head = max(self.masked.rfind(";", 0, m.start()), self.masked.rfind("{", 0, m.start()), self.masked.rfind("}", 0, m.start())) + 1
            out.append({"name": name, "head": head, "name_pos": m.start(), "params": self.src[m.end():close],
                        "annots": self.src[head:m.start()], "body_start": body_start, "body_end": body_end,
                        "body": self.src[body_start + 1:body_end]})
        return out

    def class_at(self, pos: int):
        """pos 를 감싸는 가장 안쪽 클래스 (name, ...) 또는 None."""
        inner = None
        for c in self.classes:
            if c[2] <= pos <= c[3] and (inner is None or c[2] >= inner[2]):
                inner = c
        return inner

    def class_annots(self, cls) -> str:
        return self.src[cls[1]:cls[2]]

    def fqn(self, cls) -> str:
        return ("%s.%s" % (self.package, cls[0])) if self.package else cls[0]

    def method_at(self, pos: int):
        inner = None
        for m in self.methods:
            if m["body_start"] <= pos <= m["body_end"] and (inner is None or m["body_start"] >= inner["body_start"]):
                inner = m
        return inner

    def call_args(self, open_paren: int):
        """open_paren 위치의 `(`부터 짝 `)`까지의 인자 목록과 닫는 위치."""
        close = match_close(self.masked, open_paren)
        return split_args(self.src[open_paren + 1:close], self.masked[open_paren + 1:close]), close


def lambda_start(text: str) -> dict:
    """람다/메서드 참조 원문 → 시작점 기술. 해석기는 라이브러리 중립(detect_dbjob 이 첫 빈 호출을 고른다)."""
    t = text.strip()
    ref = re.match(r"^([\w.]+)\s*::\s*(\w+)$", t)
    if ref:
        return {"kind": "method_ref", "target": ref.group(1), "method": ref.group(2), "params": [], "body": t}
    masked = mask_java(t)
    arrow = masked.find("->")
    if arrow < 0:
        return {"kind": "expression", "params": [], "body": t}
    params = [p.strip().split()[-1] for p in t[:arrow].strip().strip("()").split(",") if p.strip()]
    body = t[arrow + 2:].strip()
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    return {"kind": "lambda", "params": params, "body": body}


def value_property(jf: JavaFile, method: Optional[dict], ident: str):
    """식별자 ident 에 붙은 `@Value("${k[:d]}")`(메서드 파라미터 또는 필드) → (k, d) | None."""
    pat = re.compile(r'@Value\s*\(\s*"\$\{([^}:]+)(?::([^}]*))?\}"\s*\)\s*(?:final\s+)?[\w.<>]+\s+%s\b' % re.escape(ident))
    for text in ((method or {}).get("params", ""), jf.src):
        m = pat.search(text)
        if m:
            return m.group(1).strip(), m.group(2)
    return None


def schedule_record(raw: Optional[str], zone: Optional[str] = None) -> dict:
    ph = placeholder(raw)
    return {"raw": raw, "externalized": ph is not None, "property": ph[0] if ph else None, "default": ph[1] if ph else None, "zone": zone}


def java_files(classes) -> list:
    """클래스 인덱스(src·path 를 가진 객체) → 파일 단위 JavaFile 목록(경로 중복 제거)."""
    seen, out = set(), []
    for c in classes:
        key = str(getattr(c, "path", id(c)))
        if key in seen:
            continue
        seen.add(key)
        out.append(JavaFile(getattr(c, "path", None), getattr(c, "src", "") or ""))
    return out


def profile_active(annots_src: str, profiles) -> bool:
    """`@Profile("a")`/`@Profile({"a","!b"})` 평가. 어노테이션이 없으면 활성."""
    m = re.search(r"@(?:[\w.]+\.)?Profile\s*\(([^)]*)\)", annots_src)
    if not m:
        return True
    names = re.findall(r'"([^"]*)"', m.group(1))
    active = set(profiles or ())
    return any((n[1:].strip() not in active) if n.startswith("!") else (n.strip() in active) for n in names)


def entry(adapter, jf: JavaFile, pos: int, **kw) -> dict:
    cls = jf.class_at(pos)
    meth = jf.method_at(pos)
    out = {"lib": adapter.lib, "adapter": adapter.id, "id": None, "kind": None, "class": jf.fqn(cls) if cls else jf.package,
           "source_file": str(jf.path) if jf.path is not None else None, "method": meth["name"] if meth else None, "form": None,
           "schedule": None, "start": None, "data_class": None, "data_type": None, "job_retries": None, "unsupported": None, "parkable": True}
    out.update(kw)
    return out


# ─── 어댑터 기반 클래스 ────────────────────────────────────────────────────────

class DbJobAdapter(abc.ABC):
    """버전 어댑터 계약. 클래스 속성은 하위 클래스가 모두 채운다(계약에서 nullable 은 inject_runner 하나, REQ-301e).
    선택 멤버 stuck_column(기본 None)은 Task 14 리뷰 판정 I1 로 추가했다 — 아래 주석 참조."""

    id: str = None
    lib: str = None
    java_class: str = None
    artifacts: tuple = None
    jar_pattern: str = None
    supported: tuple = None                        # (하한 포함, 상한 미포함) 예: ("9.0", "10.0")
    verified: tuple = None
    runtime_boot_majors: tuple = None
    trigger_kinds: tuple = None
    signals: dict = None
    prop_keys: dict = None
    inject_runner: Optional[str] = None
    # 선택(Task 14 리뷰 I1): targetRow SELECT 목록의 "실행 중" 불리언 컬럼 이름(Java hints().stuck_column 과 같은 값).
    # 실행기 게이트의 picked 확인은 이 값이 있을 때만 하고, 컬럼 위치는 targetRow SELECT 목록에서 이름으로 찾는다.
    stuck_column: Optional[str] = None

    # 탐지 ─────────────────────────────────────────────────────────────
    @abc.abstractmethod
    def detect(self, classes, props, sched) -> list:
        """진입점 원본 목록. classes 는 `src`·`path` 를 가진 클래스 인덱스(detect_sched._index 결과 등).
        props·sched 는 계약상 전달만 받고 현재 어댑터는 쓰지 않는다(스케줄 `${}` 해석은 호출자 몫)."""

    @abc.abstractmethod
    def parse_schedule(self, raw: str) -> Schedule:
        ...

    def startup_fires_immediately(self, schedule: Schedule) -> bool:
        return False

    def trigger_steps(self, kind: str, schedule: Optional[Schedule]) -> list:
        cap = self.capabilities(kind)
        if cap.schedule == "recurring" and schedule is not None and self.startup_fires_immediately(schedule):
            return ["startup_wait", "repark_after"]
        return list(cap.trigger_steps)

    # SUT 인자 ─────────────────────────────────────────────────────────
    @abc.abstractmethod
    def overrides(self, entry: dict, role: str) -> list:
        ...

    @abc.abstractmethod
    def disable_server_args(self) -> list:
        ...

    def disable_schedule_value(self, sch: Optional[Schedule]) -> Optional[str]:
        return "-"

    @abc.abstractmethod
    def target_schedule_override(self, sch: Optional[Schedule]) -> Optional[str]:
        ...

    # 저장소 ───────────────────────────────────────────────────────────
    @abc.abstractmethod
    def meta(self, props) -> dict:
        ...

    @abc.abstractmethod
    def required_tables(self, meta: dict) -> list:
        ...

    @abc.abstractmethod
    def ddl(self, dialect: str, props, migrations: list) -> dict:
        ...

    @abc.abstractmethod
    def encoding(self, entry: dict, beans, profiles) -> str:
        ...

    @abc.abstractmethod
    def sql_templates(self, meta: dict, keep: list) -> dict:
        ...

    # 완료 해석 (run-dbjob-tests --probe-startup ④ 가 쓴다 — Python 쪽 최소 해석, Java interpret 와 별개) ─────────
    def completion_state(self, kind: str, row, baseline, meta: dict = None) -> str:
        """completionProbe 결과 1행(없으면 None)과 트리거 직후 기준선 → "PENDING" | "DONE_OK" | "DONE_ERR" | "GONE".
        기본 구현은 어댑터 중립: 행이 없으면 GONE, 기준선과 다르면 DONE_OK, 같으면 PENDING. 어댑터가 종단 판정을 재정의한다."""
        if row is None:
            return "GONE"
        return "DONE_OK" if row != baseline else "PENDING"

    # 능력 ─────────────────────────────────────────────────────────────
    _CAPS: dict = {}

    def capabilities(self, kind: str) -> Capabilities:
        if kind not in self._CAPS:
            raise ValueError("어댑터 %s 는 trigger.kind %r 를 지원하지 않음 (지원: %s)" % (self.id, kind, ", ".join(self.trigger_kinds)))
        c = self._CAPS[kind]
        return Capabilities(**{f.name: (dict(getattr(c, f.name)) if isinstance(getattr(c, f.name), dict) else
                                        list(getattr(c, f.name)) if isinstance(getattr(c, f.name), list) else getattr(c, f.name))
                               for f in fields(c)})

    # 공용 ─────────────────────────────────────────────────────────────
    @staticmethod
    def _check_role(role: str):
        if role not in ROLES:
            raise ValueError("알 수 없는 역할 %r (허용: %s)" % (role, ", ".join(ROLES)))

    @staticmethod
    def _prop(props, key: str):
        if props is None:
            return None
        if hasattr(props, "expand"):                    # spring_props.PropSource: get() 은 (값, 출처) 튜플이라 expand 로 읽는다. 미해석은 없음(None)
            value, _src, missing = props.expand("${%s}" % key)
            return None if value is None or missing else str(value).strip()
        value = props.get(key) if hasattr(props, "get") else None
        return None if value is None else str(value).strip()

    def _base_meta(self, tables: dict, states: dict, instance_recurring, poll_seconds: int) -> dict:
        return {"tables": tables, "states": states, "instance_recurring": instance_recurring, "far_past": FAR_PAST,
                "far_future": FAR_FUTURE, "poll_seconds": poll_seconds, "column_flags": {}}

    def _imports_present(self, jf: JavaFile) -> bool:
        prefixes = (self.signals or {}).get("imports") or []
        return not prefixes or any(p in jf.src for p in prefixes)
