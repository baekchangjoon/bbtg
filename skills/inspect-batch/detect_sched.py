#!/usr/bin/env python3
"""@Scheduled / ShedLock / Quartz 진입점 정적 탐지 (spec §3.1·§4.1, REQ-101~113·163·164).

detect.py 의 소스·테이블 헬퍼를 재사용한다. 메서드·어노테이션은 JavaParser 대신 이 모듈의 소스 스캐너로 읽는다 —
tree-sitter 유무에 따라 어노테이션·@Bean 메서드 추출 결과가 달라지는 것을 피하기 위해서다(파서는 클래스명·패키지·import 에만 쓴다).
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import cron_eval, entry_point  # noqa: E402
from common_lib.entry_point import EntryPoint  # noqa: E402,F401  (kind 모델 — load_batch_map 이 같은 JSON 을 읽는다)
from common_lib.sql_tables import extract_tables_from_sql, find_mapper_root, find_mybatis_sql  # noqa: E402

# 정적 판정용 최대 관측 창: 최소 allowance 10s + SB3 최대 awaitDb 10분 + 종료 여유 30s
OBS_WINDOW_SECONDS = 10 + 600 + 30
INITIAL_DELAY_LIMIT_MS = 30000
LAST_WARNINGS: list = []

_detect = sys.modules.get("ib_detect")        # cli.py 가 먼저 로드한다; 단독 import 시 아래에서 로드
if _detect is None:
    _spec = importlib.util.spec_from_file_location("ib_detect", Path(__file__).with_name("detect.py"))
    _detect = importlib.util.module_from_spec(_spec)
    sys.modules["ib_detect"] = _detect
    _spec.loader.exec_module(_detect)

_ATTR = re.compile(r'(\w+)\s*=\s*("(?:[^"\\]|\\.)*"|[\w.]+)')
_PLACEHOLDER = re.compile(r'^\$\{([^}:]+)(?::(.*))?\}$', re.S)
_VALUE_FIELD = re.compile(r'@Value\s*\(\s*"\$\{([^}:]+)(?::([^}]*))?\}"\s*\)\s*(?:private\s+|final\s+)*String\s+(\w+)')
_JOB_DETAIL = re.compile(r'\bJobBuilder\s*\.\s*newJob\s*\(\s*([\w.]+)\.class\s*\)')
_IDENTITY = re.compile(r'withIdentity\s*\(\s*"([^"]+)"(?:\s*,\s*"([^"]+)")?\s*\)')
_FOR_JOB = re.compile(r'forJob\s*\(\s*(?:(\w+)\s*(?:\(\s*\))?|"([^"]+)"\s*,\s*"([^"]+)"|"([^"]+)")\s*\)')
_CRON_CALL = re.compile(r'cronSchedule\s*\(')
_SIMPLE_INTERVAL = re.compile(r'withInterval(?:InMilliseconds|InSeconds|InMinutes|InHours)\s*\(\s*(\d+)\s*\)')
_FIELD_TYPE = re.compile(r'\b([A-Z]\w*)(?:<[^>;{}]*>)?\s+(\w+)\s*[;=,)]')
_PLUGIN_TYPES = ("ThreadPoolTaskExecutor", "ThreadPoolTaskScheduler")
_UNIT_MS = {"MILLISECONDS": 1, "SECONDS": 1000, "MINUTES": 60000, "HOURS": 3600000, "DAYS": 86400000}
_MODIFIERS = r'(?:public|protected|private|static|final|abstract|synchronized|default|native)'
_FAR_FUTURE_QUARTZ_CRON = "0 0 0 1 1 ? 2099"


# ─── 소스 스캐너 ────────────────────────────────────────────────────────────────

def _mask(src: str) -> str:
    """주석·문자열 리터럴 내용을 공백으로 지운 같은 길이의 텍스트 (중괄호·괄호 매칭용)."""
    out = list(src)
    n = len(src)
    i = 0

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
            blank(i + 3, j)
            i = j + 3
        elif src[i] in "\"'":
            quote = src[i]
            j = i + 1
            while j < n and src[j] != quote and src[j] != "\n":
                j += 2 if src[j] == "\\" else 1
            blank(i + 1, j)
            i = j + 1
        else:
            i += 1
    return "".join(out)


def _match(masked: str, start: int, open_ch: str, close_ch: str) -> int:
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


def _leading_annotations(src: str, masked: str, pos: int = 0):
    """src[pos:] 앞쪽의 어노테이션들(인자 괄호 포함)을 읽어 (목록, 다음 위치) 를 돌려준다."""
    annots = []
    n = len(masked)
    while True:
        while pos < n and masked[pos].isspace():
            pos += 1
        if masked[pos:pos + 1] != "@" or masked.startswith("@interface", pos):
            break
        m = re.compile(r"@[\w.]+").match(masked, pos)
        if not m:
            break
        end = m.end()
        k = end
        while k < n and masked[k].isspace():
            k += 1
        if masked[k:k + 1] == "(":
            end = _match(masked, k, "(", ")") + 1
        annots.append(src[pos:end])
        pos = end
    return annots, pos


def _split_top(src: str, masked: str) -> list:
    parts, depth, start = [], 0, 0
    for k, ch in enumerate(masked):
        if ch in "(<{[":
            depth += 1
        elif ch in ")>}]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(src[start:k])
            start = k + 1
    if src[start:].strip():
        parts.append(src[start:])
    return parts


def _parse_params(params_src: str, params_masked: str) -> list:
    out = []
    for part_src, part_masked in zip(_split_top(params_src, params_masked), _split_top(params_masked, params_masked)):
        annots, pos = _leading_annotations(part_src, part_masked)
        tokens = [t for t in part_src[pos:].split() if t != "final"]
        if len(tokens) >= 2:
            out.append({"name": tokens[-1], "type": " ".join(tokens[:-1]), "annotations": annots})
    return out


def _strip_type_params(text: str) -> str:
    """메서드 앞 제네릭 선언 `<T extends X<Y>>` 를 중첩까지 제거한다 (가장 안쪽 `<…>` 부터 반복)."""
    text = text.strip()
    if not text.startswith("<"):
        return text
    depth = 0
    for k, ch in enumerate(text):
        depth += (ch == "<") - (ch == ">")
        if depth == 0:
            return text[k + 1:].strip()
    return text


def _parse_header(header_src: str, header_masked: str):
    annots, pos = _leading_annotations(header_src, header_masked)
    rest_src, rest_masked = header_src[pos:], header_masked[pos:]
    paren = rest_masked.find("(")
    if paren < 0:
        return None
    before = rest_masked[:paren]
    name_match = re.search(r"(\w+)\s*$", before)
    if not name_match:
        return None
    pre = before[:name_match.start()]
    close = _match(rest_masked, paren, "(", ")")
    ret = re.sub(r"\b%s\b" % _MODIFIERS, "", pre)
    ret = _strip_type_params(ret)
    if not ret:
        return None                                   # 생성자
    params = _parse_params(rest_src[paren + 1:close], rest_masked[paren + 1:close])
    return {"name": name_match.group(1), "annotations": annots, "ret": ret,
            "mods": re.findall(r"\b%s\b" % _MODIFIERS, pre), "params": params,
            "signature": "%s %s(%s)" % (ret, name_match.group(1), ", ".join("%s %s" % (p["type"], p["name"]) for p in params))}


def _parse_methods(src: str, masked: str, brace: int, end: int) -> list:
    methods = []
    i = brace + 1
    header_start = i
    seen_eq = False
    while i < end:
        ch = masked[i]
        if ch == ";":
            header_start, seen_eq = i + 1, False
            i += 1
        elif ch == "(":
            i = _match(masked, i, "(", ")") + 1
        elif ch == "=":
            seen_eq = True
            i += 1
        elif ch == "{":
            close = _match(masked, i, "{", "}")
            header_masked = masked[header_start:i]
            first_paren = header_masked.find("(")
            lead = header_masked if first_paren < 0 else header_masked[:first_paren]
            if not seen_eq and first_paren >= 0 and not re.search(r"\b(?:class|interface|enum|record)\b", lead):
                parsed = _parse_header(src[header_start:i], header_masked)
                if parsed:
                    parsed["body"] = src[i + 1:close]
                    methods.append(parsed)
            header_start, seen_eq = close + 1, False
            i = close + 1
        else:
            i += 1
    return methods


class _Cls:
    """소스 한 파일(클래스 하나)의 스캔 결과."""

    def __init__(self, path: Path, jc, src: str):
        self.path, self.jc, self.src = path, jc, src
        self.name, self.package = jc.name, jc.package
        self.fqn = _detect._fqn(jc)
        self.masked = _mask(src)
        self.methods, self.annots, self.extends, self.implements = [], "", None, []
        m = re.search(r"\b(?:class|interface|enum|record)\s+%s\b" % re.escape(jc.name), self.masked)
        if not m:
            return
        brace = self.masked.find("{", m.end())
        if brace < 0:
            return
        end = _match(self.masked, brace, "{", "}")
        head_start = self.masked.rfind(";", 0, m.start()) + 1
        self.annots = src[head_start:m.start()]
        decl = self.masked[m.end():brace]
        ext = re.search(r"\bextends\s+([\w.]+)", decl)
        self.extends = ext.group(1).split(".")[-1] if ext else None
        impl = re.search(r"\bimplements\s+(.+)", decl, re.S)
        if impl:
            self.implements = [re.sub(r"<.*>", "", t).strip().split(".")[-1] for t in _split_top(impl.group(1), impl.group(1)) if t.strip()]
        self.methods = _parse_methods(src, self.masked, brace, end)

    def method(self, name: str):
        return next((m for m in self.methods if m["name"] == name), None)


def _index(src_root: Path, parser) -> list:
    out = []
    for f, jc in _detect._all_classes(src_root, parser):
        out.append(_Cls(f, jc, _detect._source(f, jc)))
    return out


# ─── 어노테이션·속성 ────────────────────────────────────────────────────────────

def _annot_name(annot: str) -> str:
    return re.match(r"@([\w.]+)", annot).group(1).split(".")[-1]


def _annot_args(annot: str) -> str:
    start = annot.find("(")
    if start < 0:
        return ""
    return annot[start + 1:_match(_mask(annot), start, "(", ")")]


def _parse_attrs(args: str) -> dict:
    return {k: v for k, v in _ATTR.findall(args)}


def _find_annot(annots: list, name: str):
    return next((a for a in annots if _annot_name(a) == name), None)


def _scheduled_attr_sets(method: dict) -> list:
    """메서드의 @Scheduled / @Schedules 속성 사전 목록 (선언 순서)."""
    out = []
    for annot in method["annotations"]:
        name = _annot_name(annot)
        if name == "Scheduled":
            out.append(_parse_attrs(_annot_args(annot)))
        elif name == "Schedules":
            args = _annot_args(annot)
            masked = _mask(args)
            for m in re.finditer(r"@Scheduled\s*\(", masked):
                close = _match(masked, m.end() - 1, "(", ")")
                out.append(_parse_attrs(args[m.end():close]))
    return out


def _attr_value(raw: str, cls: "_Cls"):
    """리터럴 → 문자열, 같은 클래스 static final 상수 → 1단계 해석, 실패 → ("unknown", True)."""
    if raw.startswith('"'):
        return raw[1:-1].replace('\\"', '"'), False
    if re.fullmatch(r"\d[\d_]*L?", raw):
        return raw.rstrip("L").replace("_", ""), False
    parts = raw.split(".")
    if len(parts) > 1 and parts[-2] != cls.name:
        return "unknown", True
    m = re.search(r'static\s+final\s+(?:String|long|Long|int|Integer)\s+%s\s*=\s*"?([^";]+?)"?\s*;' % re.escape(parts[-1]), cls.src)
    return (m.group(1), False) if m else ("unknown", True)


def _to_ms(value: str, unit_ms: int = 1):
    """`5000`(timeUnit 적용) / ISO-8601 `PT1H30M5S` → 밀리초. 해석 불가면 None."""
    text = (value or "").strip()
    if re.fullmatch(r"\d+", text):
        return int(text) * unit_ms
    m = re.fullmatch(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?", text, re.I)
    if m and any(m.groups()):
        d, h, mi, s = m.groups()
        return int((int(d or 0) * 86400 + int(h or 0) * 3600 + int(mi or 0) * 60 + float(s or 0)) * 1000)
    return None


def _classify(attrs: dict, cls: "_Cls"):
    """@Scheduled 속성 → (공개 trigger 필드, 내부 정보). 내부 정보에는 initialDelay·시간 단위가 있다."""
    unit_raw = attrs.get("timeUnit", "")
    unit_ms = _UNIT_MS.get(unit_raw.split(".")[-1].upper(), 1) if unit_raw else 1
    pub = {"kind": "scheduled.hardcoded", "attribute": None, "value": "unknown", "property": None, "default": None,
           "zone": None, "zone_property": None}
    internal = {"unit_ms": unit_ms, "initial": None}
    for attr in ("cron", "fixedDelayString", "fixedRateString", "fixedDelay", "fixedRate"):
        if attr in attrs:
            value, unresolved = _attr_value(attrs[attr], cls)
            ph = _PLACEHOLDER.match(value) if not unresolved else None
            pub.update({"kind": "scheduled.externalized" if ph else "scheduled.hardcoded", "attribute": attr.replace("String", ""),
                        "value": value, "property": ph.group(1) if ph else None,
                        "default": ph.group(2) if ph and ph.group(2) is not None else None})
            break
    for attr in ("initialDelayString", "initialDelay"):
        if attr in attrs:
            value, unresolved = _attr_value(attrs[attr], cls)
            ph = _PLACEHOLDER.match(value) if not unresolved else None
            internal["initial"] = ({"externalized": True, "property": ph.group(1), "default": ph.group(2)} if ph else
                                   {"externalized": False, "ms": None if unresolved else _to_ms(value, unit_ms), "value": value})
            break
    if "zone" in attrs:
        value, unresolved = _attr_value(attrs["zone"], cls)
        ph = _PLACEHOLDER.match(value) if not unresolved else None
        if ph:
            pub["zone_property"] = ph.group(1)
        elif not unresolved:
            pub["zone"] = value
    return pub, internal


# ─── 속성 파일 ────────────────────────────────────────────────────────────────

def _props_dir(root: Path, project=None) -> Path:
    """application.* 를 읽을 리소스 루트 — 레이아웃으로 스캔한 Project 면 그 루트 중 application.* 가 처음 있는 것(없으면 첫 루트), 아니면 src/main/resources."""
    roots = tuple(getattr(project, "resource_roots", ()) or ()) if project is not None else ()
    if not roots:
        return Path(root) / "src" / "main" / "resources"
    for d in roots:
        if any((Path(d) / n).exists() for n in ("application.yml", "application.yaml", "application.properties")):
            return Path(d)
    return Path(roots[0])


def _load_props(root: Path, project=None) -> dict:
    """application.yml / .yaml / .properties 를 점(.) 구분 평탄 키로 읽는다 (PyYAML 없이 들여쓰기 기반 최소 파서).
    project: 레이아웃으로 스캔한 Project(4d §5.6) — None 이면 <root>/src/main/resources (바이트 불변)."""
    props: dict = {}
    res = _props_dir(root, project)
    for name in ("application.yml", "application.yaml"):
        path = res / name
        if not path.exists():
            continue
        stack = []                       # [(indent, key)]
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = re.sub(r"(?:^|\s)#.*$", "", raw).rstrip()
            if not line.strip() or line.strip() in ("---", "..."):
                continue
            m = re.match(r"^(\s*)([^\s:#-][^:]*?|\"[^\"]+\"):\s*(.*)$", line)
            if not m or line.lstrip().startswith("- "):
                continue
            indent, key, value = len(m.group(1)), m.group(2).strip().strip('"'), m.group(3).strip()
            while stack and stack[-1][0] >= indent:
                stack.pop()
            if value == "":
                stack.append((indent, key))
            else:
                props[".".join([k for _i, k in stack] + [key])] = value.strip("'\"")
    path = res / "application.properties"
    if path.exists():
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", "!")) or not re.search(r"[=:]", line):
                continue
            key, value = re.split(r"\s*[=:]\s*", line, maxsplit=1)
            props[key.strip()] = value.strip()
    return props


_kebab = entry_point.kebab                     # file_stem 규칙의 단일 정의 (derive-test-data 와 공유)


def _pascal(text: str) -> str:
    return "".join(p[0].upper() + p[1:] for p in re.split(r"[^A-Za-z0-9]+", text) if p)


def _root_of(src_root: Path) -> Path:
    parts = src_root.parts
    if len(parts) >= 3 and parts[-3:] == ("src", "main", "java"):
        return src_root.parents[2]
    return src_root


# ─── 테이블 수집 ────────────────────────────────────────────────────────────────

_RANK = {"read": 0, "insert": 1, "read_write": 2}


def _merge_access(acc: dict, table: str, access: str):
    prev = acc.get(table)
    if prev is None:
        acc[table] = access
    elif prev != access:
        acc[table] = "read_write"        # read+insert, read+update, insert+update … 는 모두 read_write


def _sql_access(sql: str, verb: str) -> dict:
    tables = [t.name.upper() for t in extract_tables_from_sql(sql, verb)]
    extra = _detect._extra_write_tables(sql)
    for t in extra:
        if t not in tables:
            tables.append(t)
    ident = r'(?:[`"\[]?\w+[`"\]]?\s*\.\s*)*[`"\[]?(\w+)[`"\]]?'
    insert_t = [t.upper() for t in re.findall(r'\bINSERT\s+(?:IGNORE\s+)?INTO\s+' + ident, sql, re.I)]
    update_t = [t.upper() for t in re.findall(r'\bUPDATE\s+' + ident, sql, re.I)]
    delete_t = [t.upper() for t in re.findall(r'\bDELETE\s+FROM\s+' + ident, sql, re.I)]
    upsert = _detect._write_mode(sql, verb) == "upsert"
    out = {}
    for t in tables:
        if t in update_t or t in delete_t or t in extra or (t in insert_t and upsert):
            out[t] = "read_write"
        elif t in insert_t:
            out[t] = "insert"
        elif verb in ("update", "delete", "merge", "replace", "truncate") and not (update_t or delete_t or extra):
            out[t] = "read_write"
        else:
            out[t] = "read"
    return out


def _direct_tables(body: str, cls: "_Cls", src_root: Path, acc: dict):
    for sql, verb in _detect._sql_literals(body):
        for t, a in _sql_access(sql, verb).items():
            _merge_access(acc, t, a)
    mapper_root = None
    for typ, var in dict.fromkeys(_detect._MAPPER_FIELD.findall(cls.src)):
        calls = list(dict.fromkeys(re.findall(r"\b%s\s*\.\s*(\w+)\s*\(" % re.escape(var), body)))
        if not calls:
            continue
        mapper_root = mapper_root or find_mapper_root(src_root)
        imp = re.search(r"import\s+([\w.]+\.%s)\s*;" % re.escape(typ), cls.src)
        ns = imp.group(1) if imp else ""
        for mid in calls:
            info = find_mybatis_sql(ns, mid, mapper_root)
            if info:
                access = {"select": "read", "insert": "insert"}.get(info.sql_type.lower(), "read_write")
                for t in info.tables:
                    _merge_access(acc, t.name.upper(), access)


def _method_tables(cls: "_Cls", method: dict, classes: list, src_root: Path) -> list:
    """시작 메서드 본문 + 호출 트리 1단계(필드로 주입된 협력 객체·같은 클래스 메서드)의 테이블."""
    acc: dict = {}
    body = method["body"]
    _direct_tables(body, cls, src_root, acc)
    by_fqn = {c.fqn: c for c in classes}
    field_types = {}
    for typ, var in _FIELD_TYPE.findall(cls.masked):
        field_types.setdefault(var, typ)
    for var, called in dict.fromkeys(re.findall(r"\b(\w+)\s*\.\s*(\w+)\s*\(", body)):
        typ = field_types.get(var)
        if not typ:
            continue
        target = by_fqn.get(_detect._resolve_type(typ, cls.jc, src_root))
        if target is None or target is cls:
            continue
        for m in target.methods:
            if m["name"] == called:
                _direct_tables(m["body"], target, src_root, acc)
    for called in dict.fromkeys(re.findall(r"(?<![.\w])(\w+)\s*\(", body)):
        m = cls.method(called)
        if m is not None and m is not method:
            _direct_tables(m["body"], cls, src_root, acc)
    return [{"name": t, "access": a} for t, a in acc.items()]


def _parallel_safety(tables: list) -> dict:
    if tables:
        return {"verdict": "shared_scan", "partition_keys": [], "tables": tables,
                "reasons": ["JobParameters 없음 — 데이터 범위를 한정할 수 없어 shared_scan"], "override": None}
    return {"verdict": "unknown", "partition_keys": [], "tables": [],
            "reasons": ["시작 메서드(및 호출 1단계)에서 테이블 접근을 정적으로 찾지 못함 — 보수적으로 unknown"], "override": None}


# ─── Quartz ────────────────────────────────────────────────────────────────────

def parse_job_detail(text: str):
    """JobBuilder.newJob(X.class)…withIdentity("name"[, "group"]) 식 → {job_class_simple, name|None, group} 또는 None (순수 함수 — F5 탐지기도 쓴다)."""
    detail = _JOB_DETAIL.search(text or "")
    if not detail:
        return None
    ident = _IDENTITY.search(text[detail.end():])
    return {"job_class_simple": detail.group(1).split(".")[-1], "name": ident.group(1) if ident else None,
            "group": ident.group(2) if ident and ident.group(2) else "DEFAULT"}


def parse_trigger(body: str, values: dict, params: list, cls_src: str, default_key: str) -> dict:
    """TriggerBuilder 식(또는 그 식을 담은 메서드 본문) → 트리거 정보 (순수 함수 — F5 탐지기도 쓴다).
    values: 클래스 @Value 필드 {변수: (키, 기본값)}, params: 메서드 파라미터 목록. cron 인자를 해석하지 못하면 cron="unknown"이고
    원문 인자는 cron_arg 에 둔다(호출자가 더 따라갈 수 있게). for_job: forJob 참조 (bean, key)."""
    fj = _FOR_JOB.search(body)
    ident = _IDENTITY.search(body[fj.end():] if fj else body)
    job_bean = target_key = None
    if fj and fj.group(1):
        job_bean = fj.group(1)
    elif fj:
        target_key = "%s.%s" % (fj.group(3), fj.group(2)) if fj.group(2) else "DEFAULT.%s" % fj.group(4)
    info = {"key": ("%s.%s" % (ident.group(2) or "DEFAULT", ident.group(1))) if ident else default_key, "cron": None,
            "cron_property": None, "default": None, "kind": "simple", "cron_arg": None, "for_job": (job_bean, target_key)}
    cm = _CRON_CALL.search(body)
    if cm:
        close = _match(_mask(body), cm.end() - 1, "(", ")")
        arg = body[cm.end():close].strip()
        info["kind"] = "cron"
        info["cron_arg"] = arg
        if arg.startswith('"'):
            info["cron"] = arg[1:-1]
            ph = _PLACEHOLDER.match(info["cron"])
            if ph:
                info.update({"cron_property": ph.group(1), "default": ph.group(2)})
        elif arg in values or any(p["name"] == arg for p in params):
            prop = values.get(arg)
            if prop is None:
                pa = next((p for p in params if p["name"] == arg), None)
                vm = re.search(r'@Value\s*\(\s*"\$\{([^}:]+)(?::([^}]*))?\}"', " ".join(pa["annotations"])) if pa else None
                prop = (vm.group(1), vm.group(2)) if vm else None
            if prop:
                info.update({"cron": "${%s}" % prop[0], "cron_property": prop[0], "default": prop[1]})
            else:
                info["cron"] = "unknown"
        else:
            const = re.search(r'static\s+final\s+String\s+%s\s*=\s*"([^"]*)"' % re.escape(arg.split(".")[-1]), cls_src)
            info["cron"] = const.group(1) if const else "unknown"
    else:
        sm = _SIMPLE_INTERVAL.search(body)
        info["interval"] = sm.group(0) if sm else None
    return info


def _quartz_jobs(classes: list, src_root: Path) -> list:
    """JobDetail/Trigger 빈에서 Quartz Job 목록을 만든다 (Trigger 빈이 없는 durable Job 도 포함)."""
    jobs, triggers = {}, []
    for cls in classes:
        values = {var: (prop, default) for prop, default, var in _VALUE_FIELD.findall(cls.src)}
        for m in cls.methods:
            body = m["body"]
            detail = parse_job_detail(body)
            if detail:
                name = detail["name"] or m["name"]
                group = detail["group"]
                jobs[m["name"]] = {"bean": m["name"], "group": group, "name": name, "key": "%s.%s" % (group, name),
                                   "job_class_simple": detail["job_class_simple"], "config": cls, "trigger": None, "triggers": 0}
            if "TriggerBuilder" in body and re.search(r"\bnewTrigger\s*\(", body):
                triggers.append((cls, m, values))
    for cls, m, values in triggers:
        info = parse_trigger(m["body"], values, m["params"], cls.src, m["name"])
        job_bean, target_key = info.pop("for_job")
        info.pop("cron_arg")
        for job in jobs.values():
            if (job_bean and job["bean"] == job_bean) or (target_key and job["key"] == target_key):
                job["triggers"] += 1
                if job["trigger"] is None:
                    job["trigger"] = info
    ordered = {}
    for job in jobs.values():
        ordered.setdefault(job["key"], job)
    return list(ordered.values())


def _quartz_kind(props: dict) -> str:
    return "quartz.jdbc" if props.get("spring.quartz.job-store-type", "memory").strip().lower() == "jdbc" else "quartz.ram"


# ─── 공용 판정 ──────────────────────────────────────────────────────────────────

def _cron_fixed_daily(cron: str, dialect: str) -> bool:
    """분·시 필드가 모두 고정값이면 하루 ≤ 1회 — 런타임 가드(REQ-162)에 맡기고 정적으로는 허용한다."""
    fields = (cron or "").split()
    if len(fields) < 6:
        return False
    try:
        cron_eval.parse(cron, dialect)
    except cron_eval.CronUnsupported:
        return False
    return bool(re.fullmatch(r"\d{1,2}", fields[1]) and re.fullmatch(r"\d{1,2}", fields[2]))


def _window_reason(pub: dict, internal: dict):
    """하드코딩 동거 작업이 정적 관측 창 안에서 발화할 수 있으면 사유 문자열, 아니면 None."""
    if pub["kind"] != "scheduled.hardcoded":
        return None
    attr, value = pub["attribute"], pub["value"]
    if attr == "cron":
        if value == "-":
            return None                                           # CRON_DISABLED
        return None if _cron_fixed_daily(value, "spring") else "cron %s — 하루 2회 이상 또는 판정 불가" % value
    if attr in ("fixedDelay", "fixedRate"):
        window_ms = OBS_WINDOW_SECONDS * 1000
        period = _to_ms(value, internal["unit_ms"])
        initial = internal.get("initial")
        if initial is None:
            initial_ms = 0
        elif initial["externalized"]:
            initial_ms = float("inf")                             # 외부화 initialDelay 는 PT24H 로 무력화된다
        else:
            initial_ms = initial["ms"] if initial["ms"] is not None else 0
        if period is None or period <= window_ms or initial_ms <= window_ms:
            return "%s=%s (관측 창 %ds 이내 발화)" % (attr, value, OBS_WINDOW_SECONDS)
        return None
    return "트리거 속성 해석 불가"


def _initial_window_reason(pub: dict, internal: dict):
    """외부화 fixedDelay/fixedRate 동거 작업은 delay 를 PT24H 로 늦춰도 첫 발화는 initialDelay 뒤다 — initialDelay 가 없거나(Spring 기본 0)
    리터럴 ≤ 관측 창이면 기동 직후 발화하므로 사유 문자열, 외부화된 initialDelay(→ PT24H)나 창보다 긴 리터럴이면 None."""
    if pub["kind"] != "scheduled.externalized" or pub["attribute"] not in ("fixedDelay", "fixedRate"):
        return None
    initial = internal.get("initial")
    if initial is None:
        return "initialDelay 없음(기본 0)"
    if initial["externalized"]:
        return None
    if initial["ms"] is None:
        return "initialDelay 리터럴 %s 해석 불가" % initial["value"]
    if initial["ms"] <= OBS_WINDOW_SECONDS * 1000:
        return "initialDelay %s ≤ 관측 창 %ds" % (initial["value"], OBS_WINDOW_SECONDS)
    return None


def _initial_warnings(sched_internals: list) -> list:
    """동거 외부화 fixedDelay/fixedRate 중 initialDelay 때문에 관측 창 안에 첫 발화하는 것 → 경고 목록 (작업명·외부화 안내 포함)."""
    out = []
    for item in sched_internals:
        for pub, internal in item["triggers"]:
            reason = _initial_window_reason(pub, internal)
            if reason:
                out.append("동거 외부화 작업 기동 직후 발화: %s — %s=%s 는 PT24H 로 늦추지만 %s 이라 첫 발화가 관측 창 안 — "
                           "initialDelayString = \"${…}\" 로 initialDelay 를 외부화하면 PT24H 로 함께 늦출 수 있다"
                           % (item["name"], pub["attribute"], pub["value"], reason))
                break
    return out


def _disable_overrides(pub: dict, internal: dict) -> list:
    """동거 외부화 @Scheduled 를 무력화하는 인자. 하드코딩 delay 라도 외부화된 initialDelay 는 PT24H 로 늦춘다."""
    if pub["kind"] != "scheduled.externalized":
        initial = internal.get("initial")
        if pub["attribute"] in ("fixedDelay", "fixedRate") and initial and initial["externalized"]:
            return ["--%s=PT24H" % initial["property"]]
        return []
    if pub["attribute"] == "cron":
        return ["--%s=-" % pub["property"]]
    out = ["--%s=PT24H" % pub["property"]]
    initial = internal.get("initial")
    if initial and initial["externalized"]:
        out.append("--%s=PT24H" % initial["property"])
    return out


def _add_override(store: dict, arg: str):
    store.setdefault(arg.split("=", 1)[0], arg)


def _build_hint(build: str) -> str:
    if "spring-boot-maven-plugin" in build:
        return "boot-maven-plugin"
    if re.search(r"""['"]org\.springframework\.boot['"]""", build):
        return "boot-gradle"
    if "maven-shade-plugin" in build or "shadowJar" in build:
        return "shade"
    return "none"


def _boot_version(build: str) -> str:
    for rx in (r"spring-boot-starter-parent</artifactId>\s*<version>([^<]+)",
               r"""['"]org\.springframework\.boot['"]\)?\s*version\s*['"]([^'"]+)['"]""",
               r"spring-boot-gradle-plugin:([\w.\-]+)"):
        m = re.search(rx, build or "")
        if m:
            return m.group(1).strip()
    return "unknown"


def _injection(root: Path, build: str, warnings: list) -> dict:
    inj = {"supported": "unknown", "hint": _build_hint(build), "launcher_class": None, "loader_path": None,
           "boot_version": _boot_version(build)}
    probe_path = root / ".bbtg" / "artifacts" / "test-env" / "scheduled-startup.json"
    probe = None
    if probe_path.exists():
        try:
            probe = json.loads(probe_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            warnings.append("scheduled-startup.json 읽기 실패(%s) — probe 필요" % exc)
    if isinstance(probe, dict) and "injection_ok" in probe:
        inj.update({"supported": bool(probe["injection_ok"]), "launcher_class": probe.get("launcher_class"),
                    "loader_path": probe.get("loader_path")})
    else:
        warnings.append("injection 미판정(probe 필요) — `run-scheduled-job --probe-startup` 필요")
    return inj


def _lock_provider(classes: list) -> dict:
    """저장소 전체에서 LockProvider 빈 생성식을 찾아 provider·usingDbTime·DataSource 를 읽는다."""
    for cls in classes:
        for m in cls.methods:
            if "LockProvider" not in m["ret"]:
                continue
            body = m["body"]
            pm = re.search(r"new\s+(\w*LockProvider)\s*\(", body) or re.search(r"(\w*LockProvider)\s*\.\s*Configuration", body)
            provider = pm.group(1) if pm and pm.group(1) != "LockProvider" else None
            datasource = "primary"
            for p in m["params"]:
                if re.search(r"(?:DataSource|JdbcTemplate)$", p["type"]) and _find_annot(p["annotations"], "Qualifier"):
                    datasource = "separate"
            return {"provider": provider, "using_db_time": bool(re.search(r"\.\s*usingDbTime\s*\(", body)), "datasource": datasource}
    return {"provider": None, "using_db_time": False, "datasource": "primary"}


def _shedlock(method: dict, classes: list, cls: "_Cls", warnings: list):
    annot = _find_annot(method["annotations"], "SchedulerLock")
    if annot is None:
        return None
    attrs = _parse_attrs(_annot_args(annot))

    def pick(*keys, default):
        for key in keys:
            if key in attrs:
                return _attr_value(attrs[key], cls)[0]
        return default

    enable = next((c for c in classes if "@EnableSchedulerLock" in c.src), None)
    default_most = None
    if enable:
        em = re.search(r'@EnableSchedulerLock\s*\([^)]*defaultLockAtMostFor(?:String)?\s*=\s*"([^"]+)"', enable.src)
        default_most = em.group(1) if em else None
    else:
        warnings.append("@EnableSchedulerLock 미발견 — @SchedulerLock 이 적용되지 않을 수 있음")
    provider = _lock_provider(classes)
    if provider["provider"] is None:
        warnings.append("LockProvider 빈 생성식을 찾지 못함 — shedlock.provider 미상")
    return {"name": pick("name", default="unknown"),
            "lock_at_most_for": pick("lockAtMostFor", "lockAtMostForString", default=default_most),
            "lock_at_least_for": pick("lockAtLeastFor", "lockAtLeastForString", default="PT0S"),
            "provider": provider["provider"], "using_db_time": provider["using_db_time"], "datasource": provider["datasource"]}


def _db_scheme(props: dict, test_env: dict):
    url = props.get("spring.datasource.url") or ((test_env or {}).get("database") or {}).get("url") or ""
    m = re.search(r"jdbc:(\w+):", url)
    name = re.search(r"jdbc:\w+://[^/]+/(\w+)", url)
    return (m.group(1).lower() if m else None), (name.group(1) if name else None)


def _isolation(root: Path, classes: list, props: dict, build: str, target_cls, shedlock_ds, quartz_present: bool,
               forced, warnings: list) -> dict:
    env_dir = root / ".bbtg" / "artifacts" / "test-env"
    # prepare-test-env 는 `{project-name}.json` 으로 저장한다 — 프로브 결과를 뺀 유일한 *.json 이 산출물이다
    env_files = sorted(f for f in env_dir.glob("*.json") if f.name not in ("scheduled-startup.json", "listener-startup.json", "dbjob-startup.json",
                                                                          "runtime.json", "forms-probe.json")) if env_dir.is_dir() else []
    test_env = {}
    if len(env_files) > 1:
        warnings.append("test-env 산출물이 여러 개 — 자체 탐지로 대체")
    elif env_files:
        try:
            test_env = json.loads(env_files[0].read_text(encoding="utf-8")) or {}
        except (OSError, ValueError):
            warnings.append("%s 읽기 실패 — 자체 탐지로 대체" % env_files[0].name)
    scheme, schema = _db_scheme(props, test_env)
    all_src = "\n".join(c.src for c in classes)
    quartz_ds = "none"
    if quartz_present:
        separate = "@QuartzDataSource" in all_src or any("SchedulerFactoryBeanCustomizer" in c.src and "setDataSource" in c.src for c in classes)
        multi = sum(1 for c in classes for m in c.methods if m["ret"].split(".")[-1] == "DataSource" and _find_annot(m["annotations"], "Bean")) >= 2
        quartz_ds = "separate" if separate or multi else "primary"
    shedlock_component = "none" if shedlock_ds is None else shedlock_ds
    env_quartz = (test_env.get("quartz") or {}).get("datasource")
    env_shedlock = (test_env.get("shedlock") or {}).get("datasource")
    components = {"primary": "spring.datasource", "quartz": env_quartz or quartz_ds, "shedlock": env_shedlock or shedlock_component}
    reasons = [name for name, value in (("Quartz", components["quartz"]), ("ShedLock", components["shedlock"])) if value == "separate"]
    if target_cls is not None and re.search(r"@Qualifier\s*\([^)]*\)\s*(?:final\s+)?(?:DataSource|\w*JdbcTemplate|EntityManager\w*)\b", target_cls.src):
        reasons.append("업무 코드")
    reason_parts = []
    if reasons:
        reason_parts.append("%s 이 별도 DataSource 사용 — 스키마 URL 오버라이드가 미치지 않음" % ", ".join(reasons))
    if scheme == "postgresql":
        reason_parts.append("postgresql db_per_test 미지원")
    supported, reason = (not reason_parts), ("; ".join(reason_parts) or None)
    db_env = (test_env.get("isolation") or {}).get("db_per_test")
    if db_env is not None and "supported" in db_env:
        supported, reason = bool(db_env["supported"]), db_env.get("reason")
    ddl_strategy = (db_env or {}).get("ddl_strategy")
    if not ddl_strategy:
        flyway = re.search(r"flyway-core|liquibase-core", build or "")
        init = props.get("spring.sql.init.mode") == "always"     # Quartz initialize-schema=always 는 QRTZ_* 만 만든다 — 업무 스키마 전략과 무관
        ddl_strategy = "app_migration" if flyway or init else "files"
    ddl = (db_env or {}).get("ddl_files") or (db_env or {}).get("ddl") or (test_env.get("database") or {}).get("ddl_files") or []
    if forced == "lock":
        mode = "lock"
    elif forced == "db-per-test":
        mode = "db_per_test"
        if not supported:
            warnings.append("격리 미보장 강제 — --isolation db-per-test 로 지정했지만 db_per_test 가 지원되지 않음 (%s)" % reason)
    else:
        mode = "db_per_test" if supported else "lock"
    return {"mode": mode, "supported": supported, "reason": reason, "components": components, "ddl_strategy": ddl_strategy,
            "schema_template": ("%s_${TID}" % schema) if schema else None, "ddl": list(ddl)}


def _async_warnings(cls: "_Cls", method: dict, classes: list) -> list:
    out = []
    annot = _find_annot(method["annotations"], "Async") or _find_annot([a.strip() for a in re.findall(r"@\w+(?:\([^)]*\))?", cls.annots)], "Async")
    if annot is None:
        return out
    qual = re.search(r'"([^"]+)"', _annot_args(annot))
    if not qual:
        return out
    name = qual.group(1)
    for other in classes:
        for m in other.methods:
            bean = _find_annot(m["annotations"], "Bean")
            if bean is None:
                continue
            bean_names = re.findall(r'"([^"]+)"', _annot_args(bean)) or [m["name"]]
            if name not in bean_names:
                continue
            if m["ret"].split(".")[-1] in _PLUGIN_TYPES or any(t in m["body"] for t in _PLUGIN_TYPES):
                return out
            return ["@Async(\"%s\") 실행기 %s — 비-Spring 실행기 — 드레인 불가 (반환 타입 %s)" % (name, m["name"], m["ret"])]
    for other in classes:
        stereo = re.search(r'@(?:Component|Service)\s*\(\s*"%s"\s*\)' % re.escape(name), other.annots)
        if stereo:
            if other.extends in _PLUGIN_TYPES:
                return out
            return ["@Async(\"%s\") 실행기 %s — 비-Spring 실행기 — 드레인 불가" % (name, other.fqn)]
    return ["@Async(\"%s\") 실행기 빈을 찾지 못함 — 드레인 가능 여부 확인 필요" % name]


def _coexisting_scheduled(classes: list, skip_key):
    """대상 외 @Scheduled 진입점 → (coexisting 항목, 내부 정보 목록)."""
    entries, internals = [], []
    for cls in classes:
        for m in cls.methods:
            sets = _scheduled_attr_sets(m)
            if not sets:
                continue
            name = "%s#%s" % (cls.fqn, m["name"])
            if name == skip_key:
                continue
            triggers = [_classify(a, cls) for a in sets]
            pub, internal = triggers[0]
            entries.append({"kind": "scheduled_method", "name": name, "trigger": pub["kind"],
                            "cron": pub["value"] if pub["attribute"] == "cron" and pub["kind"] == "scheduled.hardcoded" and pub["value"] != "-" else None,   # "-" = CRON_DISABLED
                            "zone": pub["zone"], "cron_dialect": "spring", "attribute": pub["attribute"], "value": pub["value"]})
            internals.append({"name": name, "triggers": triggers})
    return entries, internals


def _coexisting_quartz(jobs: list, props: dict, skip_key):
    entries, internals = [], []
    kind = _quartz_kind(props)
    for job in jobs:
        if job["key"] == skip_key:
            continue
        t = job["trigger"]
        hard_cron = t["cron"] if t and t["kind"] == "cron" and not t["cron_property"] else None
        entries.append({"kind": "quartz_job", "name": job["key"], "trigger": kind, "cron": hard_cron, "zone": None,
                        "cron_dialect": "quartz", "attribute": "cron" if t and t["kind"] == "cron" else None,
                        "value": t["cron"] if t else None})
        internals.append({"name": job["key"], "job": job})
    return entries, internals


def _batch_job_entries(classes: list) -> list:
    out = []
    for cls in classes:
        for m in cls.methods:
            job_name = _detect.job_name_of(m["body"], cls.src)
            if job_name and _find_annot(m["annotations"], "Bean"):
                out.append({"kind": "batch_job", "name": job_name, "trigger": "batch.job", "cron": None, "zone": None, "cron_dialect": None})
    return out


def _quartz_window_reason(job: dict):
    t = job["trigger"]
    if t is None or t["cron_property"]:
        return None
    if t["kind"] != "cron":
        return "cron 이 아닌 트리거(%s) — 주기 정적 판정 불가" % (t.get("interval") or "SimpleSchedule")
    return None if _cron_fixed_daily(t["cron"], "quartz") else "cron %s — 하루 2회 이상 또는 판정 불가" % t["cron"]


def _window_warnings(sched_internals: list, quartz_internals: list):
    """동거 하드코딩 작업 중 관측 창 안 발화 가능한 것 → 경고 목록."""
    out = []
    for item in sched_internals:
        for pub, internal in item["triggers"]:
            reason = _window_reason(pub, internal)
            if reason:
                out.append("동거 하드코딩 작업 주기 관측 창 내: %s — %s" % (item["name"], reason))
                break
    for item in quartz_internals:
        reason = _quartz_window_reason(item["job"])
        if reason:
            out.append("동거 하드코딩 작업 주기 관측 창 내: %s — %s" % (item["name"], reason))
    return out


def _paths(injection, externalized: bool, property_path: str, jdbc_nudge: bool) -> list:
    paths = []
    if injection["supported"] is True:
        paths.append("inject")
    if externalized and property_path == "supported":
        paths.append("property")
    if jdbc_nudge:
        paths.append("jdbc_nudge")
    return paths


def _trigger_tail(injection: dict, property_path: str, prop_reasons: list, paths: list, hardcoded: bool,
                  prefer_property: bool, guide, warnings: list) -> dict:
    """trigger 의 경로 관련 공통 필드와 사유·가이드 경고."""
    reason = None
    if not paths:
        base = "하드코딩 + 주입 불가" if hardcoded else "주입 불가 + 프로퍼티 경로 unsupported"
        suffix = "" if injection["supported"] is False else " (주입 판정 불가 — probe 필요)"
        reason = base + suffix + ((" — " + "; ".join(prop_reasons)) if prop_reasons and not hardcoded else "")
        if hardcoded and guide:
            warnings.append("외부화 가이드: %s 형태로 외부화하면 프로퍼티 경로를 쓸 수 있다" % guide)
    elif property_path == "unsupported" and prop_reasons:
        reason = "; ".join(prop_reasons)
    if prefer_property and "property" not in paths:
        warnings.append("--prefer-property 를 지정했지만 property 경로를 쓸 수 없음 (paths=%s)" % paths)
    return {"prefer": "property" if prefer_property else "inject", "paths": paths, "property_path": property_path,
            "unsupported_reason": reason}


def _dedupe(items: list) -> list:
    return list(dict.fromkeys(items))


# ─── 공개 API ──────────────────────────────────────────────────────────────────

def scan_scheduled(src_root: Path, parser, root=None, project=None) -> list:
    """`--list` 행: @Scheduled 메서드와 Quartz JobDetail 빈. project: 레이아웃으로 스캔한 Project(None 이면 src/main/resources)."""
    LAST_WARNINGS.clear()
    root = Path(root) if root else _root_of(src_root)
    classes = _index(src_root, parser)
    props = _load_props(root, project)
    rows, found_scheduled = [], False
    for cls in classes:
        for m in cls.methods:
            sets = _scheduled_attr_sets(m)
            if not sets:
                continue
            found_scheduled = True
            pub, _internal = _classify(sets[0], cls)
            rows.append({"kind": "scheduled_method", "name": "%s#%s" % (cls.fqn, m["name"]), "trigger_kind": pub["kind"], "source_file": str(cls.path)})
    kind = _quartz_kind(props)
    for job in _quartz_jobs(classes, src_root):
        rows.append({"kind": "quartz_job", "name": job["key"], "trigger_kind": kind, "source_file": str(job["config"].path)})
    if found_scheduled and not any("@EnableScheduling" in c.src for c in classes):
        LAST_WARNINGS.append("@EnableScheduling 미발견 — @Scheduled 가 활성화되지 않을 수 있음")
    return rows


def _common_warnings(classes: list, src_root: Path, parser) -> list:
    out = []
    if not any("@EnableScheduling" in c.src for c in classes):
        out.append("@EnableScheduling 미발견 — @Scheduled 가 활성화되지 않을 수 있음")
    out.extend(_detect._unguarded_runner_warnings(src_root, parser))
    return out


def analyze_scheduled(name: str, src_root: Path, parser, build_text: str, root, prefer_property: bool = False, isolation=None, project=None) -> dict:
    root = Path(root)
    fqn, _hash, method_name = name.partition("#")
    classes = _index(src_root, parser)
    cls = next((c for c in classes if c.fqn == fqn or c.name == fqn), None)
    method = cls.method(method_name) if cls and method_name else None
    attr_sets = _scheduled_attr_sets(method) if method else []
    if not attr_sets:
        raise _detect.JobNotFound("Scheduled method not found: %s" % name)
    full_name = "%s#%s" % (cls.fqn, method["name"])
    props = _load_props(root, project)
    warnings = _common_warnings(classes, src_root, parser)
    triggers = [_classify(a, cls) for a in attr_sets]
    pub, internal = triggers[0]
    alternatives = [t[0] for t in triggers[1:]]
    for attrs in attr_sets:
        if "scheduler" in attrs:
            warnings.append("@Scheduled(scheduler = %s) — scheduler 속성은 no-op 차단 대상이 아님 (사용자 정의 스케줄러가 직접 실행)" % attrs["scheduler"])
    # ── property_path ──
    prop_reasons = []
    externalized = pub["kind"] == "scheduled.externalized"
    if not externalized:
        prop_reasons.append("트리거 하드코딩(%s=%s)" % (pub["attribute"], pub["value"]))
    extra_await = 0
    initial = internal["initial"]
    if externalized and pub["attribute"] in ("fixedDelay", "fixedRate") and initial and not initial["externalized"]:
        ms = initial["ms"]
        if ms is None:
            prop_reasons.append("initialDelay 리터럴 해석 불가")
        elif ms > INITIAL_DELAY_LIMIT_MS:
            prop_reasons.append("initialDelay %ds > 30s (테스트 시간 과다)" % (ms // 1000))
        else:
            extra_await = int(math.ceil(ms / 1000.0))
    for alt_pub, alt_internal in triggers[1:]:
        reason = _window_reason(alt_pub, alt_internal)
        if reason:
            prop_reasons.append("같은 메서드의 하드코딩 대안 트리거 주기 관측 창 내 (%s)" % reason)
            warnings.append("동거 하드코딩 작업 주기 관측 창 내: %s 의 대안 트리거 — %s" % (full_name, reason))
        initial_reason = _initial_window_reason(alt_pub, alt_internal)
        if initial_reason:
            prop_reasons.append("같은 메서드의 외부화 대안 트리거 첫 발화 관측 창 내 (%s)" % initial_reason)
            warnings.extend(_initial_warnings([{"name": full_name + " 의 대안 트리거", "triggers": [(alt_pub, alt_internal)]}]))
    sched_entries, sched_internals = _coexisting_scheduled(classes, full_name)
    quartz_jobs = _quartz_jobs(classes, src_root)
    quartz_entries, quartz_internals = _coexisting_quartz(quartz_jobs, props, None)
    window_warnings = _window_warnings(sched_internals, quartz_internals)
    if window_warnings:
        prop_reasons.append("동거 하드코딩 작업 주기 관측 창 내")
        warnings.extend(window_warnings)
    initial_warnings = _initial_warnings(sched_internals)
    if initial_warnings:
        prop_reasons.append("동거 외부화 fixedDelay/fixedRate 의 initialDelay 미외부화 — 기동 직후 발화")
        warnings.extend(initial_warnings)
    property_path = "unsupported" if prop_reasons else "supported"
    # ── overrides ──
    overrides: dict = {}
    if property_path == "supported":
        if pub["attribute"] == "cron":
            _add_override(overrides, "--%s=${FIRE_CRON}" % pub["property"])
        else:
            _add_override(overrides, "--%s=PT1H" % pub["property"])
            if initial and initial["externalized"]:
                _add_override(overrides, "--%s=${FIRE_INITIAL_DELAY}" % initial["property"])
        if pub["zone_property"]:
            _add_override(overrides, "--%s=UTC" % pub["zone_property"])
        _add_override(overrides, "--spring.batch.job.enabled=false")
        for alt_pub, alt_internal in triggers[1:]:
            for arg in _disable_overrides(alt_pub, alt_internal):
                _add_override(overrides, arg)
        for item in sched_internals:
            for co_pub, co_internal in item["triggers"]:
                for arg in _disable_overrides(co_pub, co_internal):
                    _add_override(overrides, arg)
        _add_override(overrides, "--spring.quartz.auto-startup=false")
    # ── 부가 정보 ──
    injection = _injection(root, build_text, warnings)
    shedlock = _shedlock(method, classes, cls, warnings)
    shedlock_ds = shedlock["datasource"] if shedlock else (_lock_provider(classes)["datasource"] if any("@EnableSchedulerLock" in c.src for c in classes) else None)
    quartz_present = bool(quartz_jobs) or "quartz" in (build_text or "").lower()
    iso = _isolation(root, classes, props, build_text, cls, shedlock_ds, quartz_present, isolation, warnings)
    warnings.extend(_async_warnings(cls, method, classes))
    guide = None
    if not externalized:
        prop_name = "app.%s.%s" % (_kebab(method["name"]), "cron" if pub["attribute"] == "cron" else "delay")
        attr_key = "cron" if pub["attribute"] == "cron" else "%sString" % (pub["attribute"] or "fixedDelay")
        guide = '@Scheduled(%s = "${%s:%s}")' % (attr_key, prop_name, pub["value"])
    paths = _paths(injection, externalized, property_path, False)
    trigger = dict(pub)
    trigger["alternatives"] = [{k: a[k] for k in ("kind", "attribute", "value", "property", "default", "zone", "zone_property")} for a in alternatives]
    trigger.update(_trigger_tail(injection, property_path, prop_reasons, paths, not externalized, prefer_property, guide, warnings))
    trigger["extra_await_seconds"] = extra_await
    trigger["overrides"] = list(overrides.values())
    start = {"class": cls.fqn, "method": method["name"], "signature": method["signature"],
             "async": bool(_find_annot(method["annotations"], "Async") or re.search(r"@Async\b", cls.annots)),
             "transactional": bool(_find_annot(method["annotations"], "Transactional") or re.search(r"@Transactional\b", cls.annots))}
    coexisting = sched_entries + quartz_entries + _batch_job_entries(classes)
    return {"kind": "scheduled_method", "name": full_name, "source_file": str(cls.path),
            "file_stem": entry_point.scheduled_file_stem(cls.name, method["name"]), "pascal_name": _pascal(cls.name) + _pascal(method["name"]),
            "trigger": trigger, "start_method": start, "shedlock": shedlock, "injection": injection, "isolation": iso,
            "coexisting": coexisting, "parallel_safety": _parallel_safety(_method_tables(cls, method, classes, src_root)),
            "input_axes": [], "external_isolation": {"mode": "pending", "url_properties": [], "source": None},
            "warnings": _dedupe(warnings)}


def analyze_quartz(job_key: str, src_root: Path, parser, build_text: str, root, prefer_property: bool = False, isolation=None, project=None) -> dict:
    root = Path(root)
    classes = _index(src_root, parser)
    jobs = _quartz_jobs(classes, src_root)
    job = next((j for j in jobs if j["key"] == job_key), None)
    if job is None:
        raise _detect.JobNotFound("Quartz job not found: %s" % job_key)
    props = _load_props(root, project)
    warnings = _common_warnings(classes, src_root, parser)
    kind = _quartz_kind(props)
    trig = job["trigger"]
    config = job["config"]
    job_fqn = _detect._resolve_type(job["job_class_simple"], config.jc, src_root)
    job_cls = next((c for c in classes if c.fqn == job_fqn), None) or next((c for c in classes if c.name == job["job_class_simple"]), None)
    if job_cls is None:
        warnings.append("Job 클래스 %s 의 소스를 찾지 못함 — start_method 추정" % job["job_class_simple"])
        class_kind, method_name = "Job", "execute"
    else:
        job_fqn = job_cls.fqn
        if job_cls.extends == "QuartzJobBean" or job_cls.method("executeInternal"):
            class_kind, method_name = "QuartzJobBean", "executeInternal"
        else:
            class_kind, method_name = "Job", "execute"
            if not job_cls.method("execute"):
                warnings.append("Job 클래스 %s 에서 execute/executeInternal 을 찾지 못함" % job_cls.fqn)
    start_m = job_cls.method(method_name) if job_cls else None
    clustered = str(props.get("spring.quartz.properties.org.quartz.jobStore.isClustered", "false")).lower() == "true"
    if clustered:
        warnings.append("Quartz 클러스터 모드(isClustered=true) — 다른 노드가 트리거를 가로챌 수 있어 단일 노드 가정이 깨진다")
    if job["triggers"] > 1:
        warnings.append("Job %s 에 Trigger 빈 %d개 — 첫 트리거만 기록" % (job_key, job["triggers"]))
    if trig is None:
        warnings.append("Job %s 를 가리키는 Trigger 빈 없음 — DB 에 영속된 트리거(또는 프로그램적 등록)로만 발화" % job_key)
    cron_property = trig["cron_property"] if trig else None
    # ── property_path ──
    prop_reasons = []
    if trig is None:
        prop_reasons.append("Trigger 빈 없음")
    elif not cron_property:
        prop_reasons.append("트리거 cron 하드코딩(%s)" % (trig["cron"] if trig["kind"] == "cron" else "cron 아님"))
    sched_entries, sched_internals = _coexisting_scheduled(classes, None)
    quartz_entries, quartz_internals = _coexisting_quartz(jobs, props, job_key)
    window_warnings = _window_warnings(sched_internals, quartz_internals)
    if window_warnings:
        prop_reasons.append("동거 하드코딩 작업 주기 관측 창 내")
        warnings.extend(window_warnings)
    initial_warnings = _initial_warnings(sched_internals)
    if initial_warnings:
        prop_reasons.append("동거 외부화 fixedDelay/fixedRate 의 initialDelay 미외부화 — 기동 직후 발화")
        warnings.extend(initial_warnings)
    property_path = "unsupported" if prop_reasons else "supported"
    overrides: dict = {}
    if property_path == "supported":
        _add_override(overrides, "--%s=${FIRE_CRON_QUARTZ}" % cron_property)
        _add_override(overrides, "--spring.batch.job.enabled=false")
        for item in sched_internals:
            for co_pub, co_internal in item["triggers"]:
                for arg in _disable_overrides(co_pub, co_internal):
                    _add_override(overrides, arg)
        for item in quartz_internals:
            other = item["job"]["trigger"]
            if other and other["cron_property"]:
                _add_override(overrides, "--%s=%s" % (other["cron_property"], _FAR_FUTURE_QUARTZ_CRON))
    injection = _injection(root, build_text, warnings)
    provider_used = any("@EnableSchedulerLock" in c.src or "@SchedulerLock" in c.src for c in classes)
    shedlock_ds = _lock_provider(classes)["datasource"] if provider_used else None
    iso = _isolation(root, classes, props, build_text, job_cls, shedlock_ds, True, isolation, warnings)
    quartz_ds = iso["components"]["quartz"]
    paths = _paths(injection, trig is not None and bool(cron_property), property_path, kind == "quartz.jdbc" and trig is not None)
    hardcoded = trig is not None and not cron_property
    guide = None
    if hardcoded:
        guide = 'CronScheduleBuilder.cronSchedule(cron) + @Value("${app.%s.cron:%s}") String cron' % (_kebab("%s-%s" % (job["group"], job["name"])), trig["cron"])
    trigger = {"kind": kind, "attribute": "cron" if trig and trig["kind"] == "cron" else None, "value": trig["cron"] if trig else None,
               "property": cron_property, "default": trig["default"] if trig else None, "zone": None, "zone_property": None, "alternatives": []}
    trigger.update(_trigger_tail(injection, property_path, prop_reasons, paths, hardcoded, prefer_property, guide, warnings))
    trigger["extra_await_seconds"] = 0
    trigger["overrides"] = list(overrides.values())
    tables = _method_tables(job_cls, start_m, classes, src_root) if job_cls and start_m else []
    start = {"class": job_fqn, "method": method_name, "signature": start_m["signature"] if start_m else "void %s(JobExecutionContext context)" % method_name,
             "async": False, "transactional": bool(start_m and _find_annot(start_m["annotations"], "Transactional"))}
    coexisting = sched_entries + quartz_entries + _batch_job_entries(classes)
    stem = entry_point.quartz_file_stem(job["group"], job["name"])
    return {"kind": "quartz_job", "name": job_key, "source_file": str(config.path), "file_stem": stem,
            "pascal_name": _pascal(job["group"]) + _pascal(job["name"]),
            "trigger": trigger, "start_method": start,
            "quartz": {"job_key": job_key, "job_class": job_fqn, "job_class_kind": class_kind, "trigger_key": trig["key"] if trig else None,
                       "cron": trig["cron"] if trig else None, "cron_property": cron_property, "job_store_type": props.get("spring.quartz.job-store-type", "memory"),
                       "table_prefix": props.get("spring.quartz.properties.org.quartz.jobStore.tablePrefix", "QRTZ_"),
                       "clustered": clustered, "datasource": quartz_ds},
            "shedlock": None, "injection": injection, "isolation": iso, "coexisting": coexisting,
            "parallel_safety": _parallel_safety(tables), "input_axes": [],
            "external_isolation": {"mode": "pending", "url_properties": [], "source": None}, "warnings": _dedupe(warnings)}
