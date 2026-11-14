#!/usr/bin/env python3
"""메시지 리스너 판정 — tid 상관·완료 장벽·격리 모드·경쟁 소비자·fanout·미지원 형태 (spec §2.2~2.4, §3.1, §4.1; REQ-208~216, 274).

detect_listener 가 만든 탐지 필드(판정 전 entry)를 받아 판정 필드를 채운다. 소스 스캔 헬퍼는 ctx["sched"](detect_sched)를,
페이로드 필드 해석은 ctx["dl"](detect_listener)을 재사용한다.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.sql_tables import find_mapper_root, find_mybatis_sql  # noqa: E402

STARTUP_REL = Path(".bbtg") / "artifacts" / "test-env" / "listener-startup.json"
WIDTH_MIN = 24                       # tid(T<runId><nonce4><seq4>) + "-<n>" 접미사를 담을 최소 문자열 폭
_ID_NAME = re.compile(r"(?i)(id|no|key|code|sku|ref)$")
_STRING_TYPES = ("String", "UUID")
_LONG_TYPES = ("Long", "long")
_INT_TYPES = ("Integer", "int", "Short", "short")
_CHAR_TYPES = ("VARCHAR", "CHAR", "NVARCHAR", "NCHAR", "VARCHAR2", "NVARCHAR2", "CHARACTER", "TEXT", "TINYTEXT",
               "MEDIUMTEXT", "LONGTEXT", "CLOB", "STRING")
_SMALL_INT = ("INT", "INTEGER", "SMALLINT", "TINYINT", "MEDIUMINT", "INT4", "INT2", "SERIAL")
_WRITE = re.compile(r"^\s*(INSERT|UPDATE|DELETE|MERGE|REPLACE)\b", re.I)
_INCREMENT = re.compile(r"(?i)\b(\w+)\s*=\s*(?:\w+\.)?\1\s*[+-]")
_UPSERT = re.compile(r"(?i)ON\s+DUPLICATE\s+KEY\s+UPDATE|ON\s+CONFLICT\b|^\s*MERGE\b")
_IDEMPOTENT = re.compile(r"(?i)ON\s+DUPLICATE\s+KEY|INSERT\s+IGNORE|\bMERGE\b|FOR\s+UPDATE|ON\s+CONFLICT")
_SKIP_DIRS = {"target", "build", "node_modules", ".bbtg", ".git", ".gradle", "test"}
_TX_WARNING = "Kafka 트랜잭션 — 원자성은 검증하지 않음(spring.kafka.producer.transaction-id-prefix)"
_COMPETING = "경쟁 소비자 — 대상을 특정할 수 없음 (%s)"


class IsolationRejected(Exception):
    """--listener-isolation 강제값을 받아들일 수 없음 (CLI exit 2, REQ-210f)."""


# ─── DDL 컬럼 ─────────────────────────────────────────────────────────────────

def _split_commas(text: str) -> list:
    parts, depth, start = [], 0, 0
    for k, ch in enumerate(text):
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(text[start:k])
            start = k + 1
    parts.append(text[start:])
    return [p.strip() for p in parts if p.strip()]


def parse_ddl(text: str, out: dict) -> dict:
    """CREATE TABLE 문 → {TABLE: {column: TYPE}} (타입은 대문자, 폭 포함 예 VARCHAR(20))."""
    for m in re.finditer(r"(?is)CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?(?:[`\"\[]?\w+[`\"\]]?\s*\.\s*)?[`\"\[]?(\w+)[`\"\]]?\s*\(", text):
        depth, k = 1, m.end()
        while k < len(text) and depth:
            depth += (text[k] == "(") - (text[k] == ")")
            k += 1
        cols = out.setdefault(m.group(1).upper(), {})
        for part in _split_commas(text[m.end():k - 1]):
            if re.match(r"(?i)(PRIMARY|CONSTRAINT|UNIQUE|KEY|INDEX|FOREIGN|CHECK|FULLTEXT)\b", part):
                continue
            cm = re.match(r"[`\"\[]?(\w+)[`\"\]]?\s+(\w+(?:\s+VARYING)?(?:\s*\(\s*\d+(?:\s*,\s*\d+)?\s*\))?)", part)
            if cm:
                cols[cm.group(1).lower()] = re.sub(r"\s+", "", cm.group(2).upper())
    return out


def ddl_columns(root, ddl_files=()) -> dict:
    """프로젝트의 DDL(.sql) 에서 컬럼 타입을 모은다. test-env 의 ddl 목록이 있으면 그것도 함께 본다."""
    root = Path(root)
    files = [root / f for f in ddl_files]
    for f in root.rglob("*.sql"):
        rel = f.relative_to(root).parts
        if not any(p in _SKIP_DIRS for p in rel[:-1]):
            files.append(f)
    out: dict = {}
    for f in dict.fromkeys(files):
        try:
            if f.is_file() and f.stat().st_size < 2_000_000:
                parse_ddl(f.read_text(encoding="utf-8", errors="replace"), out)
        except OSError:
            continue
    return out


def _col_kind(typ):
    """→ ("char", 폭|None) | ("bigint", None) | ("int", None) | ("other", None) | (None, None)(미상)."""
    if not typ:
        return None, None
    m = re.match(r"([A-Z0-9]+(?:VARYING)?)(?:\((\d+)(?:,\d+)?\))?", typ)
    base, width = (m.group(1), m.group(2)) if m else (typ, None)
    if base in _CHAR_TYPES or base == "CHARACTERVARYING":
        return "char", (int(width) if width and base not in ("TEXT", "CLOB", "LONGTEXT", "MEDIUMTEXT") else None)
    if base in ("BIGINT", "INT8", "BIGSERIAL"):
        return "bigint", None
    if base in _SMALL_INT:
        return "int", None
    return "other", None


# ─── SQL 바인딩 ────────────────────────────────────────────────────────────────

def _first_table(sql: str):
    m = re.search(r"(?is)^\s*(?:INSERT\s+(?:IGNORE\s+)?INTO|REPLACE\s+INTO|MERGE\s+INTO|UPDATE|DELETE\s+FROM|SELECT\b.*?\bFROM)\s+"
                  r"(?:[`\"\[]?\w+[`\"\]]?\s*\.\s*)?[`\"\[]?(\w+)", sql)
    return m.group(1).upper() if m else None


WRITE_ACCESS = ("insert", "update_set", "update_where", "delete_where")


def _access(sql: str, pos: int) -> str:
    """바인딩 위치의 접근 종류: insert | update_set | update_where | delete_where | select."""
    vm = re.match(r"\s*(\w+)", sql)
    verb = vm.group(1).upper() if vm else ""
    if verb in ("INSERT", "REPLACE", "MERGE"):
        return "insert"                                   # VALUES 와 ON DUPLICATE KEY UPDATE SET 모두 쓰기
    if verb == "UPDATE":
        where = re.search(r"(?i)\bWHERE\b", sql)
        return "update_where" if where and pos > where.start() else "update_set"
    if verb == "DELETE":
        return "delete_where"
    return "select"


def _bindings(sql: str) -> list:
    """SQL 의 파라미터 → [(table, column, param, access)]. MyBatis `#{p}` 와 JDBC `?`(→ "?0", "?1" …) 를 모두 본다."""
    counter = iter(range(1000))
    sql = re.sub(r"\?", lambda _m: "#{?%d}" % next(counter), sql)
    table = _first_table(sql)
    out = []
    ins = re.search(r"(?is)INSERT\s+(?:IGNORE\s+)?INTO\s+[\w.`\"\[\]]+\s*\(([^)]*)\)\s*VALUES\s*\(", sql)
    if ins:
        depth, k = 1, ins.end()
        while k < len(sql) and depth:
            depth += (sql[k] == "(") - (sql[k] == ")")
            k += 1
        cols = [c.strip(" `\"[]").lower() for c in ins.group(1).split(",")]
        for col, val in zip(cols, _split_commas(sql[ins.end():k - 1])):
            pm = re.search(r"#\{\s*([\w.?]+)", val)
            if pm:
                out.append((table, col, pm.group(1), "insert"))
    for m in re.finditer(r"(?:\w+\.)?(\w+)\s*=\s*#\{\s*([\w.?]+)", sql):
        out.append((table, m.group(1).lower(), m.group(2), _access(sql, m.start())))
    return out


def _is_increment(sql: str) -> bool:
    return bool(_INCREMENT.search(sql))


# ─── 데이터 흐름 (시작 메서드 + 호출 트리 1단계) ──────────────────────────────

def _mapper_source(fqn: str, simple: str, classes: list, src_root: Path):
    path = src_root / (fqn.replace(".", "/") + ".java") if "." in fqn else None
    if path is not None and path.exists():
        return path.read_text(encoding="utf-8", errors="replace")
    for c in classes:
        if re.search(r"\binterface\s+%s\b" % re.escape(simple), c.src):
            return c.src
    return None


def _decl_params(src: str, method: str, sched) -> list:
    """인터페이스·클래스 소스의 메서드 선언 파라미터 이름(@Param 우선)."""
    masked = sched._mask(src)
    m = re.search(r"[\w>\]]\s+%s\s*\(" % re.escape(method), masked)
    if not m:
        return []
    close = sched._match(masked, m.end() - 1, "(", ")")
    names = []
    for p in _split_commas(src[m.end():close]):
        pa = re.search(r'@Param\s*\(\s*(?:value\s*=\s*)?"([^"]+)"', p)
        words = re.findall(r"\w+", re.sub(r"@\w+(?:\s*\([^)]*\))?", " ", p))
        names.append(pa.group(1) if pa else (words[-1] if words else ""))
    return names


def _annotation_sql(src: str, method: str, sched):
    masked = sched._mask(src)
    for m in re.finditer(r"@(Insert|Update|Delete|Select)\s*\(", masked):
        close = sched._match(masked, m.end() - 1, "(", ")")
        after = masked[close + 1:close + 400]
        decl = re.match(r"(?:\s*@\w+(?:\s*\([^)]*\))?)*\s*[\w<>,.\s\[\]?]+?\s+(\w+)\s*\(", after)
        if decl and decl.group(1) == method:
            return " ".join(re.findall(r'"((?:[^"\\]|\\.)*)"', src[m.end():close]))
    return None


def _arg_field(arg: str, vars_: dict, fields: set):
    """인자 식 → 페이로드 필드 이름 | "*"(페이로드 객체 자체) | None."""
    arg = arg.strip()
    if arg in vars_:
        return vars_[arg]
    m = re.fullmatch(r"(\w+)\s*\.\s*(\w+)\s*(\(\s*\))?", arg)
    if m and vars_.get(m.group(1)) == "*":
        name = m.group(2)
        if m.group(3) and re.match(r"(?:get|is)[A-Z]", name):
            name = re.sub(r"^(?:get|is)", "", name)
            name = name[:1].lower() + name[1:]
        return name if name in fields else None
    return None


class _Flow:
    def __init__(self):
        self.flows: dict = {}          # field → [(table, column, sql, access)]
        self.writes: list = []         # [(sql, [(table, column, field|None)])]
        self.sqls: list = []

    def add_sql(self, sql: str, binds: list, param_field):
        sql = " ".join(sql.split())
        self.sqls.append(sql)
        mapped = []
        for table, col, param, access in binds:
            field = param_field(param)
            mapped.append((table, col, field))
            if field and field != "*" and table:
                self.flows.setdefault(field, []).append((table, col, sql, access))
        if _WRITE.match(sql):
            self.writes.append((sql, mapped))


def _walk(body: str, cls, vars_: dict, fields: set, ctx: dict, flow: _Flow, depth: int):
    sched, classes, src_root = ctx["sched"], ctx["classes"], ctx["src_root"]
    masked = sched._mask(body)
    field_types = {}
    for typ, var in sched._FIELD_TYPE.findall(cls.masked):
        field_types.setdefault(var, typ)
    by_fqn = {c.fqn: c for c in classes}
    def split_args(open_end, close):
        inner = body[open_end:close]
        return [a.strip() for a in sched._split_top(inner, sched._mask(inner)) if a.strip()]

    for m in re.finditer(r"\b\w+\s*\.\s*(?:update|query\w*|execute|batchUpdate)\s*\(", masked):   # JdbcTemplate SQL 리터럴
        args = split_args(m.end(), sched._match(masked, m.end() - 1, "(", ")"))
        if not args or not args[0].startswith('"'):
            continue
        sql = " ".join(re.findall(r'"((?:[^"\\]|\\.)*)"', args[0]))
        if not re.match(r"\s*(SELECT|INSERT|UPDATE|DELETE|MERGE|REPLACE)\b", sql, re.I):
            continue
        rest = args[1:]
        flow.add_sql(sql, _bindings(sql), lambda p, a=rest: _arg_field(a[int(p[1:])], vars_, fields)
                     if p.startswith("?") and int(p[1:]) < len(a) else None)
    for m in re.finditer(r"\b(\w+)\s*\.\s*(\w+)\s*\(", masked):
        recv, meth = m.group(1), m.group(2)
        args = split_args(m.end(), sched._match(masked, m.end() - 1, "(", ")"))
        carried = [_arg_field(a, vars_, fields) for a in args]
        typ = field_types.get(recv)
        if not typ:
            continue
        fqn = sched._detect._resolve_type(typ, cls.jc, src_root)
        simple = typ.split(".")[-1]
        target = by_fqn.get(fqn)
        if target is not None and target is not cls and target.method(meth) is not None and depth == 0:
            tm = target.method(meth)
            sub = {p["name"]: c for p, c in zip(tm["params"], carried) if c}
            _walk(tm["body"], target, sub, fields, ctx, flow, depth + 1)
            continue
        src = _mapper_source(fqn, simple, classes, src_root)
        if src is None:
            continue
        sql = _annotation_sql(src, meth, sched)
        if sql is None:
            info = find_mybatis_sql(fqn if "." in fqn else "", meth, find_mapper_root(src_root))
            sql = info.raw_sql if info else None
        if not sql:
            continue
        names = _decl_params(src, meth, sched)
        by_name = {n: c for n, c in zip(names, carried) if n}
        whole = next((c for c in carried if c == "*"), None) if len(carried) == 1 else None

        def param_field(p, by_name=by_name, whole=whole):
            head, _dot, tail = p.partition(".")
            if head in by_name:
                c = by_name[head]
                return tail if c == "*" and tail in fields else (c if not tail else None)
            return p if whole == "*" and p in fields else None

        flow.add_sql(sql, _bindings(sql), param_field)
    for m in re.finditer(r"(?<![.\w])(\w+)\s*\(", masked):           # 같은 클래스 메서드 1단계
        if depth > 0:
            break
        tm = cls.method(m.group(1))
        if tm is None or tm["body"] == body:
            continue
        carried = [_arg_field(a, vars_, fields) for a in split_args(m.end(), sched._match(masked, m.end() - 1, "(", ")"))]
        _walk(tm["body"], cls, {p["name"]: c for p, c in zip(tm["params"], carried) if c}, fields, ctx, flow, depth + 1)


def _payload_context(entry: dict, ctx: dict):
    """→ (fields, 페이로드 변수 사전 {var: "*"|field}). String 페이로드면 readValue 대상 타입의 필드를 쓴다 (REQ-208d)."""
    cls, method, sched, dl = ctx["cls"], ctx["method"], ctx["sched"], ctx["dl"]
    payload = entry.get("payload") or {}
    fields, param = list(payload.get("fields") or []), payload.get("param")
    vars_ = {param: "*"} if param else {}
    body = method["body"]
    if param and not fields:
        rv = re.search(r"(?:(\w+)\s*=\s*)?\w+\s*\.\s*readValue\s*\(\s*%s\s*,\s*([\w.]+)\s*\.\s*class" % re.escape(param), body)
        if rv:
            _fqn, fields = dl.fields_for(rv.group(2), cls, sched, ctx["src_root"])
            vars_ = {rv.group(1): "*"} if rv.group(1) else {}
    names = {f["name"] for f in fields}
    for var, expr in re.findall(r"\b(\w+)\s*=\s*([\w.]+\s*\.\s*\w+\s*\(\s*\))\s*;", body):   # 지역 변수 별칭
        f = _arg_field(expr, vars_, names)
        if f and f != "*":
            vars_[var] = f
    return fields, vars_


# ─── 상관 (§2.4) ───────────────────────────────────────────────────────────────

def _score(f: dict, flows: dict) -> int:
    return 1 + (2 if _ID_NAME.search(f["name"]) else 0) + (3 if flows.get(f["name"]) else 0)


def _aggregate(flow: _Flow, usable: set) -> bool:
    """모든 쓰기 SQL 이 증감(c = c ± …) 이고, 일반 UPDATE 의 키가 상관 후보 흐름이 아님."""
    if not flow.writes:
        return False
    for sql, mapped in flow.writes:
        if not _is_increment(sql):
            return False
        if not _UPSERT.search(sql) and any(f in usable for _t, _c, f in mapped):
            return False
    return True


def correlation(entry: dict, ctx: dict, flow: _Flow, fields: list, warnings: list) -> dict:
    ddl = ctx["ddl_columns"]
    flows = flow.flows
    str_c = sorted((f for f in fields if f["java_type"] in _STRING_TYPES), key=lambda f: -_score(f, flows))
    num_c = [f for f in fields if f["java_type"] in _LONG_TYPES + _INT_TYPES]
    out = {"mode": "none", "field": None, "column": None, "candidates": [f["name"] for f in str_c],
           "numeric_fields": [f["name"] for f in num_c], "reason": None}

    def kinds(name):
        """쓰기 접근(insert 값·UPDATE SET/WHERE 키·DELETE WHERE 키) 흐름만 — SELECT 로만 흐르면 범위를 한정할 수 없다."""
        return [(t, c, _col_kind((ddl.get(t) or {}).get(c))) for t, c, _s, a in flows.get(name, []) if a in WRITE_ACCESS]

    read_only = [f["name"] for f in str_c + num_c if flows.get(f["name"]) and not kinds(f["name"])]

    usable = set()
    for f in str_c:
        ks = kinds(f["name"])
        if ks and any(k[0] in (None, "char") and (k[1] is None or k[1] >= WIDTH_MIN) for _t, _c, k in ks):
            usable.add(f["name"])
    if _aggregate(flow, usable):
        out["reason"] = "집계형 — 같은 행을 증감(c = c ± …)하므로 단언 범위 한정 불가"
        return out
    rejected = False
    for f in str_c:
        for table, col, (kind, width) in kinds(f["name"]):
            if kind == "char" and width is not None and width < WIDTH_MIN:
                warnings.append("상관 필드 %s 컬럼 폭 %d < %d — tid 접미사 포함 불가 (%s.%s)" % (f["name"], width, WIDTH_MIN, table, col))
                rejected = True
            elif kind not in (None, "char"):
                warnings.append("상관 필드 %s 컬럼 타입 %s — 문자열 tid 를 담을 수 없음 (%s.%s)" % (f["name"], ddl[table][col], table, col))
                rejected = True
            else:
                out.update({"mode": "payload_field", "field": f["name"], "column": {"table": table, "name": col},
                            "reason": "%s → %s.%s" % (f["name"], table, col)})
                return out
    for f in num_c:
        for table, col, (kind, _w) in kinds(f["name"]):
            if f["java_type"] in _INT_TYPES:
                warnings.append("숫자 상관 필드 %s 가 %s — tid 해시 범위(10^12)가 넘침, numeric_range 미사용" % (f["name"], f["java_type"]))
                rejected = True
            elif kind in ("bigint", None):
                out.update({"mode": "numeric_range", "field": f["name"], "column": {"table": table, "name": col},
                            "reason": "%s(Long) → %s.%s — ListenerEnv.numericId(tid, n)" % (f["name"], table, col)})
                return out
            else:
                warnings.append("숫자 상관 필드 %s 의 컬럼 %s.%s 가 %s — BIGINT 아님(INT 범위 초과), numeric_range 미사용" % (f["name"], table, col, ddl[table][col]))
                rejected = True
            break
    if rejected:
        out["reason"] = "상관 후보가 컬럼 폭·타입 조건을 만족하지 않음"
    elif read_only:
        out["mode"] = "uncertain"
        out["reason"] = "상관 필드가 DB 쓰기에 쓰이지 않음(%s 는 SELECT 로만 흐름) — 지시서 B4 확인 질문" % ", ".join(read_only)
    elif str_c or num_c:
        out["mode"] = "uncertain"
        out["reason"] = "상관 후보 필드가 DB 에 기록되는지 정적으로 확인하지 못함 — 지시서 B4 확인 질문"
    elif not fields and (entry.get("payload") or {}).get("type") not in (None, "String", "byte[]"):
        out["mode"] = "uncertain"
        out["reason"] = "페이로드 필드를 해석하지 못함"
    else:
        out["reason"] = "상관 후보 필드 없음"
    return out


# ─── 완료 장벽 (§2.2·§2.3) ─────────────────────────────────────────────────────

def _escapes(body: str, var: str, sched) -> bool:
    """ack 변수가 람다·다른 호출 인자로 넘어가는가 (비동기 ack). 조건식 비교는 제외."""
    masked = sched._mask(body)
    for m in re.finditer(r"\b%s\b" % re.escape(var), masked):
        if re.match(r"\s*[!=]=", masked[m.end():]) or re.search(r"[!=]=\s*$", masked[:m.start()]):
            continue
        before = masked[:m.start()]
        if before.count("(") - before.count(")") >= 1 or "->" in before[before.rfind(";") + 1:]:
            return True
    return False


def completion(entry: dict, ctx: dict, warnings: list) -> dict:
    cls, method, sched, props = ctx["cls"], ctx["method"], ctx["sched"], ctx["props"]
    body, broker = method["body"], entry["broker"]
    container = entry.get("container") or {}
    fac = ctx["beans"].get(container.get("factory") or "")
    fac_body = fac[1]["body"] if fac else ""
    # 팩토리 본문, 또는 사용자 팩토리가 없을 때(Boot 기본 팩토리) 컨테이너 커스터마이저 등 빈 본문
    scope = fac_body if fac else "\n".join(m["body"] for _c, m in ctx["beans"].values())
    out = {"mode": "offset_commit", "reason": None, "extra_timeout_ms": 0}
    if broker == "kafka" and re.search(r"AssignmentCommitOption\s*\.\s*NEVER", scope):
        warnings.append("assignmentCommitOption=NEVER — 준비 게이트 휴리스틱(할당 확인 후 고정 5초 대기)")
    eh = entry.get("error_handling") or {}
    if eh.get("retryable_topic"):
        out.update({"mode": "terminal_topic", "reason": "@RetryableTopic — 원본 오프셋은 즉시 커밋, DLT(%s) 또는 DB 성공 상태로 판정" % (eh.get("dlt") or {}).get("topic")})
        return out
    ack_type = "Acknowledgment" if broker == "kafka" else "Channel"
    ack_param = next((p["name"] for p in method["params"] if re.sub(r"<.*>", "", p["type"]).strip().split(".")[-1] == ack_type), None)
    if (entry.get("start_method") or {}).get("async"):
        out.update({"mode": "poll_only", "reason": "@Async 위임 — 리스너 반환이 처리 완료가 아님"})
        return out
    if ack_param and _escapes(body, ack_param, sched):
        out.update({"mode": "poll_only", "reason": "%s 를 람다·다른 호출로 넘김(비동기 ack)" % ack_type})
        return out
    if re.search(r"\b(?:\w*[eE]xecutor\w*|CompletableFuture)\s*\.\s*(?:submit|execute|runAsync|supplyAsync)\s*\(", sched._mask(body)):
        out.update({"mode": "poll_only", "reason": "리스너 안에서 실행기로 제출 — 리스너 반환이 처리 완료가 아님"})
        return out
    ack_mode = str(container.get("ack_mode") or "").upper()
    if broker == "kafka":
        kprops = entry.get("consumer_properties") or {}
        auto = str(kprops.get("enable.auto.commit", "")).lower() == "true" \
            or str(props.get("spring.kafka.consumer.enable-auto-commit")[0] or "").lower() == "true" \
            or bool(re.search(r"(?:ENABLE_AUTO_COMMIT_CONFIG|\"enable\.auto\.commit\")\s*,\s*(?:true|\"true\"|Boolean\.TRUE)",
                              fac_body + "\n" + "\n".join(m["body"] for _c, m in ctx["beans"].values())))
        if auto:
            out.update({"mode": "poll_only", "reason": "enable.auto.commit=true — 커밋이 리스너 반환과 무관"})
            return out
        if ack_mode in ("TIME", "COUNT", "COUNT_TIME"):
            lit = re.search(r"setAckTime\s*\(\s*(\d+)", fac_body)
            prop = re.fullmatch(r"(\d+)(ms)?", str(props.get("spring.kafka.listener.ack-time")[0] or ""))
            out.update({"extra_timeout_ms": int(lit.group(1)) if lit else (int(prop.group(1)) if prop else 5000),
                        "reason": "AckMode.%s — 커밋 지연만큼 타임아웃 가산" % ack_mode})
            return out
        if ack_mode in ("MANUAL", "MANUAL_IMMEDIATE"):
            warnings.append("AckMode.%s — ack 미호출 가능성: ack 를 호출하지 않는 경로에서는 장벽이 타임아웃" % ack_mode)
            out["reason"] = "AckMode.%s + 동기 acknowledge" % ack_mode
        return out
    if ack_mode == "UNKNOWN":
        out.update({"mode": "poll_only", "reason": "ackMode 미해석 — 보수적으로 poll_only"})
        return out
    if ack_mode == "NONE":
        out.update({"mode": "poll_only", "reason": "AcknowledgeMode.NONE — 수신 즉시 ack(장벽이 거짓 완료)"})
        return out
    if ack_mode == "MANUAL":
        warnings.append("AcknowledgeMode.MANUAL — ack 미호출 가능성: basicAck 를 호출하지 않는 경로에서는 큐가 소진되지 않음")
    out["reason"] = "Rabbit 큐 소진 장벽(§2.3) — confirm 후 ready·unacked 0"
    return out


# ─── 경쟁 소비자·fanout ────────────────────────────────────────────────────────

def _topics(e: dict) -> set:
    d = e.get("destination") or {}
    return {t for t in [d.get("name")] + list(d.get("extra_topics") or []) if t and t != "unknown"}


def peers(entry: dict, all_listeners: list) -> tuple:
    competing, fanout = [], []
    cls_name = entry["name"].split("#")[0]
    for o in all_listeners:
        if o["name"] == entry["name"] or o.get("broker") != entry["broker"]:
            continue
        if entry.get("class_level") and o.get("class_level") and o["name"].split("#")[0] == cls_name:
            continue                                  # 같은 클래스 수준 리스너의 Handler 형제 — 한 컨테이너
        rec = {"name": o["name"], "destination": (o.get("destination") or {}).get("name"), "group": (o.get("group") or {}).get("id")}
        if entry["broker"] == "kafka" and _topics(entry) & _topics(o):
            g1, g2 = (entry.get("group") or {}).get("id"), (o.get("group") or {}).get("id")
            if g1 == g2 and g1 not in (None, "unknown"):
                competing.append(rec)
            elif g1 not in (None, "unknown") and g2 not in (None, "unknown"):
                fanout.append(rec)
        elif entry["broker"] == "rabbitmq":
            q = (entry.get("destination") or {}).get("name")
            if q not in (None, "", "unknown") and q == (o.get("destination") or {}).get("name"):
                competing.append(rec)
    return competing, fanout


# ─── 격리 (§3.1) ───────────────────────────────────────────────────────────────

def load_startup(root):
    path = Path(root) / STARTUP_REL
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"_error": "listener-startup.json 읽기 실패"}
    return data if isinstance(data, dict) else {"_error": "listener-startup.json 형식 오류"}


def _injection(startup, warnings: list) -> dict:
    inj = {"supported": "unknown", "isolation_ok": None, "launcher_class": None, "loader_path": None,
           "grant_ok": None, "recommended_allowance_seconds": None}
    if not startup or "injection_ok" not in startup:
        warnings.append("injection 미판정 — listener-startup.json 없음(`run-listener-tests --probe-startup` 필요)"
                        if not (startup or {}).get("_error") else startup["_error"])
        return inj
    inj.update({"supported": bool(startup.get("injection_ok")), "isolation_ok": bool(startup.get("isolation_ok")),
                "launcher_class": startup.get("launcher_class"), "loader_path": startup.get("loader_path"),
                "grant_ok": startup.get("grant_ok"), "recommended_allowance_seconds": startup.get("recommended_allowance_seconds")})
    return inj


def _isolated_unmet(entry: dict, inj: dict, scheme) -> list:
    unmet = []
    if not (entry.get("destination") or {}).get("externalized"):
        unmet.append("목적지 하드코딩 — 폴백 목적지 <원래>.<tid> 주입 불가")
    route = ((entry.get("rabbit") or {}).get("routes") or {}).get("input") or {}
    if entry["broker"] == "rabbitmq" and route.get("exchange"):
        unmet.append("공유 exchange 바인딩(@QueueBinding) — 폴백 큐가 공유 테스트 발행까지 받음")
    if inj["supported"] == "unknown":
        unmet.append("주입 미판정(listener-startup.json 없음)")
    elif inj["supported"] is not True:
        unmet.append("injection_ok=false")
    elif inj["isolation_ok"] is not True:
        unmet.append("isolation_ok=false")
    if scheme == "postgresql":
        unmet.append("PostgreSQL — 테스트별 스키마 불가")
    elif scheme not in ("mysql", "mariadb"):
        unmet.append("%s — 테스트별 스키마 불가" % (scheme or "datasource URL 미발견"))
    return unmet


def isolation(entry: dict, ctx: dict, corr: dict, competing: list, warnings: list, reasons: list) -> tuple:
    inj = _injection(ctx.get("startup"), warnings)
    url = ctx["props"].get("spring.datasource.url")[0] or ""
    sm = re.search(r"jdbc:(\w+):", url)
    scheme = sm.group(1).lower() if sm else None
    run_schema = scheme in ("mysql", "mariadb")
    corr_ok = corr["mode"] in ("payload_field", "numeric_range")
    unmet = _isolated_unmet(entry, inj, scheme)
    forced = ctx.get("forced")
    names = ", ".join(p["name"].split(".")[-1] for p in competing)
    supported = [m for m, ok in (("shared_correlated", corr_ok and not competing), ("isolated_instance", not unmet),
                                 ("serialized", not competing)) if ok]
    pending, reason = False, None
    if forced == "shared_correlated":
        if competing:
            raise IsolationRejected("shared_correlated 강제 거부 — 경쟁 소비자 %s 가 있어 대상 메서드를 특정할 수 없음" % names)
        mode = forced
        if not corr_ok:
            warnings.append("shared_correlated 강제 — 상관 없음 — 거짓 실패 가능")
    elif forced == "isolated_instance":
        mode = forced
        if unmet:
            warnings.append("isolated_instance 강제 — 조건 불충족(%s)" % "; ".join(unmet))
    elif forced == "serialized":
        mode = forced
        if competing:
            reasons.append(_COMPETING % names)
            warnings.append("serialized 강제 — 경쟁 소비자 %s 가 있어 generation unsupported 유지" % names)
    elif competing:
        if not unmet:
            mode, reason = "isolated_instance", "경쟁 소비자 %s — 폴백 인스턴스로 대상 컨테이너만 기동" % names
        else:
            mode, reason = "serialized", "경쟁 소비자 + 폴백 불가: %s" % "; ".join(unmet)
            reasons.append(_COMPETING % names)
    elif corr_ok:
        mode, reason = "shared_correlated", "tid 상관 %s" % corr.get("reason")
    elif corr["mode"] == "uncertain":
        mode, pending, reason = "serialized", True, "상관 uncertain — 지시서 확인 질문 전까지 보수적으로 serialized"
    elif not unmet:
        mode, reason = "isolated_instance", "상관 none + 목적지 외부화 + 주입·격리 확인"
    else:
        mode, reason = "serialized", "상관 none + 폴백 불가: %s" % "; ".join(unmet)
    if forced:
        reason = "--listener-isolation %s 강제" % forced
    if scheme == "postgresql":
        warnings.append("PostgreSQL — run 스키마 없이 기본 DB 를 공유(상관 범위 teardown), isolated_instance 불가")
    iso = {"mode": mode, "forced": forced, "pending_choice": pending, "reason": reason, "supported_modes": supported,
           "run_schema": run_schema, "db": scheme}
    try:
        base = ctx["sched"]._isolation(ctx["root"], ctx["classes"], ctx["sched"]._load_props(ctx["root"], ctx.get("project")), ctx.get("build") or "",
                                       ctx["cls"], None, False, None, [])
        iso.update({"schema_template": base.get("schema_template"), "ddl_strategy": base.get("ddl_strategy"), "ddl": base.get("ddl") or []})
    except Exception as exc:                          # noqa: BLE001 — 스키마 메타는 보조 정보
        warnings.append("스키마 메타 해석 실패(%s)" % exc)
    return iso, inj


# ─── 미지원 형태 (§4.1, REQ-214) ───────────────────────────────────────────────

def _batch_listener(entry: dict, ctx: dict) -> bool:
    method = ctx["method"]
    if any(re.sub(r"<.*>", "", p["type"]).strip().split(".")[-1] in ("List", "ConsumerRecords") for p in method["params"]):
        return True
    fac = ctx["beans"].get((entry.get("container") or {}).get("factory") or "")
    attrs_batch = re.search(r'\bbatch\s*=\s*"true"', " ".join(method["annotations"]))
    default_batch = str(ctx["props"].get("spring.kafka.listener.type")[0] or "").lower() == "batch" and fac is None
    return bool(attrs_batch or default_batch or (fac and re.search(r"setBatchListener\s*\(\s*true", fac[1]["body"])))


def extra_rows(classes: list, props, sched) -> list:
    """Kafka Streams / Spring Cloud Stream 함수형 바인딩 / Reactor Kafka → `--list` 행 (unsupported, REQ-214)."""
    rows = []

    def row(cls, member, broker, dest, reason):
        rows.append({"kind": "message_listener", "name": "%s#%s" % (cls.fqn, member), "broker": broker, "destination": dest,
                     "isolation.mode": None, "completion.mode": None, "runtime_verified": False, "generation": "unsupported",
                     "generation_reasons": [reason], "source_file": str(cls.path)})

    stream_keys = [k for k in props.keys() if k.startswith("spring.cloud.stream.bindings.")]
    for cls in classes:
        if "@EnableKafkaStreams" in cls.src:
            members = [m for m in cls.methods if "KStream" in m["ret"] or "KTable" in m["ret"]] or [{"name": "streams", "body": ""}]
            for m in members:
                src = re.search(r'\.\s*stream\s*\(\s*"([^"]+)"', m["body"])
                row(cls, m["name"], "kafka-streams", src.group(1) if src else None, "Kafka Streams(@EnableKafkaStreams) — 이번 릴리스 미지원")
        for m in cls.methods:
            ret = re.sub(r"<.*>", "", m["ret"]).strip().split(".")[-1]
            if stream_keys and ret in ("Consumer", "Function") and sched._find_annot(m["annotations"], "Bean"):
                dest_key = next((k for k in stream_keys if re.match(r"spring\.cloud\.stream\.bindings\.%s-in-\d+\.destination$" % re.escape(m["name"]), k)), None)
                row(cls, m["name"], "cloud-stream", props.get(dest_key)[0] if dest_key else None,
                    "Spring Cloud Stream 함수형 바인딩 — 이번 릴리스 미지원")
            elif "KafkaReceiver" in m["body"]:
                topic = re.search(r'subscription\s*\(\s*[\w.]*(?:List\s*\.\s*of|singleton(?:List)?|asList)\s*\(\s*"([^"]+)"', m["body"])
                row(cls, m["name"], "reactor-kafka", topic.group(1) if topic else None, "Reactor Kafka(KafkaReceiver) — 이번 릴리스 미지원")
    return rows


# ─── batch-map 보조 필드 (Task 6·9 소비) ──────────────────────────────────────

def _kebab(name: str) -> str:
    return re.sub(r"(?<=[a-z0-9])([A-Z])", r"-\1", name).lower()


def external_calls(cls, method: dict, sched) -> list:
    field_types = {}
    for typ, var in sched._FIELD_TYPE.findall(cls.masked):
        field_types.setdefault(var, typ)
    out = []
    for var in dict.fromkeys(re.findall(r"\b(\w+)\s*\.\s*\w+\s*\(", sched._mask(method["body"]))):
        typ = field_types.get(var, "")
        if typ in ("RestClient", "RestTemplate", "WebClient") or (typ.endswith("Client") and typ != "Client"):
            out.append(_kebab(re.sub(r"Client$", "", var) or var))
    return list(dict.fromkeys(out))


def _validation_branch(body: str, sched) -> bool:
    masked = sched._mask(body)
    return bool(re.search(r"\bthrow\b", masked) or re.search(r"\bif\s*\((?:[^()]|\([^()]*\))*\)\s*(?:\{[^{}]*?\breturn\b|return\b)", masked))


def shared_overrides(entry: dict, ctx: dict, warnings: list) -> list:
    sched, classes = ctx["sched"], ctx["classes"]
    out = []
    _entries, internals = sched._coexisting_scheduled(classes, None)
    for item in internals:
        pub, internal = item["triggers"][0]
        args = sched._disable_overrides(pub, internal)
        if args:
            out.extend(args)
        else:
            warnings.append("동거 스케줄 작업 %s 는 하드코딩 트리거 — 공유 SUT 에서 무력화 불가" % item["name"])
    if sched._batch_job_entries(classes):
        out.append("--spring.batch.job.enabled=false")
    if sched._quartz_jobs(classes, ctx["src_root"]):
        out.append("--spring.quartz.auto-startup=false")
    return list(dict.fromkeys(out))


# ─── 공개 API ──────────────────────────────────────────────────────────────────

def judge(entry: dict, ctx: dict) -> dict:
    """판정 필드를 채운 entry 를 돌려준다. ctx: classes, src_root, root, all_listeners, startup, ddl_columns, forced
    + sched, dl, props, beans, build, cls, method. 강제값이 받아들여질 수 없으면 IsolationRejected."""
    if entry["broker"] in ("jms", "sqs"):              # 정적 탐지 전용 — 장벽·격리 판정 없음
        entry["completion"] = {"mode": None, "reason": "정적 탐지 전용(런타임 미검증)", "extra_timeout_ms": 0}
        entry["isolation"] = dict(entry.get("isolation") or {}, mode=None, pending_choice=False, reason="정적 탐지 전용(런타임 미검증)")
        return entry
    warnings, reasons = list(entry.get("warnings") or []), list(entry.get("generation_reasons") or [])
    sched, cls, method = ctx["sched"], ctx["cls"], ctx["method"]
    if _batch_listener(entry, ctx):
        reasons.append("배치 리스너(List<…>/ConsumerRecords 파라미터 또는 batchListener 팩토리) — 이번 릴리스 미지원")
    if entry["broker"] == "kafka" and ctx["props"].get("spring.kafka.producer.transaction-id-prefix")[0]:
        warnings.append(_TX_WARNING)
    fields, vars_ = _payload_context(entry, ctx)
    flow = _Flow()
    _walk(method["body"], cls, vars_, {f["name"] for f in fields}, ctx, flow, 0)
    corr = correlation(entry, ctx, flow, fields, warnings)
    comp = completion(entry, ctx, warnings)
    competing, fanout = peers(entry, ctx["all_listeners"])
    iso, inj = isolation(entry, ctx, corr, competing, warnings, reasons)
    verdict = "shared_scan" if iso["mode"] == "serialized" else "partitioned"
    ps_reasons = {"shared_correlated": ["tid 상관 필드 %s 로 단언 범위 한정" % corr.get("field")],
                  "isolated_instance": ["폴백 인스턴스 — 테스트별 스키마·목적지·group"],
                  "serialized": ["serialized — 목적지 WRITE 락으로 직렬화, 차분 단언"]}[iso["mode"]]
    tables = sched._method_tables(cls, method, ctx["classes"], ctx["src_root"])
    prev = entry.get("parallel_safety") or {}
    entry.update({
        "correlation": corr, "completion": comp, "isolation": iso, "injection": inj,
        "competing_peers": competing, "fanout_peers": fanout,
        "parallel_safety": {"verdict": verdict, "partition_keys": [corr["field"]] if iso["mode"] == "shared_correlated" and corr.get("field") else [],
                            "tables": tables, "reasons": ps_reasons, "override": prev.get("override")},
        "validation_branch": _validation_branch(method["body"], sched),
        "idempotent": bool(any(_IDEMPOTENT.search(s) for s in flow.sqls) or re.search(r"\bexistsBy\w*\s*\(", method["body"])),
        "external_calls": external_calls(cls, method, sched),
        "shared_overrides": shared_overrides(entry, ctx, warnings),
    })
    if fanout:
        warnings.append("fanout 동료 %s — 같은 토픽을 다른 group 이 함께 처리(두 리스너 결과를 함께 단언)" % ", ".join(p["name"] for p in fanout))
    reasons = list(dict.fromkeys(reasons))
    entry["generation_reasons"] = reasons
    entry["generation"] = "unsupported" if reasons else "supported"
    entry["warnings"] = list(dict.fromkeys(warnings + reasons))
    return entry
