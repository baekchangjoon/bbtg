#!/usr/bin/env python3
"""배치 진입점 정적 탐지 — Spring Batch 5.x Job / Runner (spec §4.1)."""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.source_parser import JavaParser, JavaClass, JavaMethod  # noqa: E402
from common_lib.sql_tables import extract_tables_from_sql, find_mapper_root, find_mybatis_sql  # noqa: E402
from common_lib.entry_point import EntryPoint  # noqa: E402

LAST_WARNINGS: list = []


class JobNotFound(Exception):
    """--job/--runner 대상이 소스에 없을 때만 쓰는 예외. LookupError 를 쓰지 않는다 — IndexError/KeyError 같은 버그가
    "not found" 로 삼켜지지 않게 CLI 는 이 예외만 잡는다."""


_JOB_BUILDER = re.compile(r'new\s+JobBuilder\s*\(\s*"([^"]+)"')
_STEP_BUILDER = re.compile(r'new\s+StepBuilder\s*\(\s*"([^"]+)"')
# Spring Batch 4.x: `jobBuilderFactory.get("x")` / `stepBuilderFactory.get("x")` — 두 번째 분기는 그 식별자가 Factory 타입일 때만 인정한다(map.get("k") 배제)
_JOB_BUILDER_ANY = re.compile(r'(?:new\s+JobBuilder\s*\(\s*"([^"]+)"|\b(\w+)\s*\.\s*get\s*\(\s*"([^"]+)"\s*\))')
_STEP_BUILDER_ANY = re.compile(r'(?:new\s+StepBuilder\s*\(\s*"([^"]+)"|\b(\w+)\s*\.\s*get\s*\(\s*"([^"]+)"\s*\))')
_CHUNK = re.compile(r'(?:\.|>)\s*chunk\s*\(\s*(\d+)')      # `.<I,O>chunk(100, tx)` 는 `>chunk(` 로 나타난다. `.chunk(policy, tx)` 는 미지원(tasklet 로 분류, 경고)
_RUNNER_IMPL = re.compile(r'implements\s+[^{]*?\b(?:[\w.]+\.)?(ApplicationRunner|CommandLineRunner)\b')   # FQN·제네릭 섞인 선언도 잡는다 (parser.implements 는 단순명만 보존)
_VALIDATOR = re.compile(r'new\s+DefaultJobParametersValidator\s*\(\s*new\s+String\s*\[\]\s*\{([^}]*)\}\s*,\s*new\s+String\s*\[\]\s*\{([^}]*)\}')
_JOBPARAM_SPEL = re.compile(r"#\{jobParameters\['([^']+)'\]\}")
_JOBPARAM_GET = re.compile(r'jobParameters\s*\.\s*get(String|Long|Double|Date|Parameter)?\s*\(\s*"([^"]+)"')
# `.sql("…")` 또는 Java 15+ 텍스트 블록 `.sql("""\n…""")` — 텍스트 블록은 여는 """ 뒤 줄바꿈부터 닫는 """ 까지
_SQL_LIT = re.compile(r'\.sql\s*\(\s*(?:"""[ \t]*\r?\n(.*?)"""|"((?:[^"\\]|\\.)*)")', re.S)
_QUERY_ID = re.compile(r'\.(?:queryId|statementId)\s*\(\s*"([^"]+)"')   # MyBatis reader queryId / MyBatisBatchItemWriter statementId
_JAVA_STR = re.compile(r'"""[ \t]*\r?\n(.*?)"""|"((?:[^"\\\n]|\\.)*)"', re.S)
_SQL_VERB = re.compile(r'^\s*(SELECT|INSERT|UPDATE|DELETE|MERGE|REPLACE|TRUNCATE|WITH)\b', re.I)
_JOBPARAM_CTX = re.compile(r'getJobParameters\s*\(\s*\)\s*\.\s*get(String|Long|Double|Date|LocalDate|Parameter)?\s*\(\s*"([^"]+)"')
_MAPPER_FIELD = re.compile(r'\b([A-Z]\w*Mapper)\s+(\w+)\s*[;=,)]')
_RUNNER_GUARD = re.compile(r'\b(?:containsOption|getOptionValues|getOptionNames|getNonOptionArgs|getSourceArgs)\s*\(|\bargs\s*\.\s*length\b|\bargs\s*\[')
_DB_CALL = re.compile(r'\b\w*(?:jdbc|Jdbc|Template|Mapper|mapper|Repository|repository|entityManager|EntityManager)\w*\s*\.\s*\w+\s*\(')
_CHUNK_ANY = re.compile(r'(?:\.|>)\s*chunk\s*\(')
_SKIP = re.compile(r'\.skip\s*\(\s*([\w.]+)\.class')
_SKIP_LIMIT = re.compile(r'\.skipLimit\s*\(\s*(\d+)')
_RETRY = re.compile(r'\.retry\s*\(\s*([\w.]+)\.class')
_SPLIT = re.compile(r'\.split\s*\(')
_ROLE_CALL = {role: re.compile(r'\.%s\s*\(\s*([\w.]+(?:\s*\(\s*\))?)\s*(?:,\s*\w+\s*)?\)' % role) for role in ("reader", "processor", "writer", "tasklet")}   # `.tasklet(t, tx)` 2인자 포함
_STEP_REF = re.compile(r'\.(?:start|next|from|to)\s*\(\s*(\w+)\s*(?:\(\s*\))?\s*\)')
_WHERE_COL = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(?:=|<>|!=|<|>|\bIN\b|\bLIKE\b)', re.I)
_PS_SET = re.compile(r'ps\.set\w+\s*\(\s*(\d+)\s*,\s*(\w+)\s*\)')
_VALUE_PARAM = re.compile(r"@Value\s*\(\s*\"#\{jobParameters\['([^']+)'\]\}\"\s*\)\s*([\w<>.]+)\s+(\w+)")
_FRAMEWORK = ("org.springframework.", "org.mybatis.spring.batch.")
_START_METHOD = {"reader": "read", "processor": "process", "writer": "write", "tasklet": "execute"}


def _safety():
    if "ib_safety" in sys.modules:
        return sys.modules["ib_safety"]
    spec = importlib.util.spec_from_file_location("ib_safety", Path(__file__).with_name("safety.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ib_safety"] = mod
    spec.loader.exec_module(mod)
    return mod


def _all_classes(src_root: Path, parser: JavaParser):
    for f in sorted(src_root.rglob("*.java")):
        try:
            jc = parser.parse_file(f)
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            print("WARN: %s 파싱 실패 — 건너뜀 (%s)" % (f, exc), file=sys.stderr)
            continue
        if jc and jc.name:
            yield f, jc


def _fqn(jc: JavaClass) -> str:
    return "%s.%s" % (jc.package, jc.name) if jc.package else jc.name


def _source(f: Path, jc: JavaClass) -> str:
    return jc.source_code or f.read_text(encoding="utf-8", errors="replace")


def _resolve_type(simple: str, jc: JavaClass, src_root: Path) -> str:
    simple = re.sub(r"<.*>", "", simple or "").strip()
    if not simple or "." in simple:
        return simple
    for imp in jc.imports:
        if imp.endswith("." + simple):
            return imp
    if jc.package and (src_root / jc.package.replace(".", "/") / (simple + ".java")).exists():
        return jc.package + "." + simple
    return simple


def scan_entry_points(src_root: Path, parser: JavaParser) -> list:
    LAST_WARNINGS.clear()
    found = []
    for f, jc in _all_classes(src_root, parser):
        src = _source(f, jc)
        for m in jc.methods:
            job_name = job_name_of(m.body or "", src)
            if job_name and any("Bean" in a for a in m.annotations):
                found.append({"kind": "batch_job", "name": job_name, "bean_method": m.name, "source_file": str(f)})
        if set(jc.implements or []) & {"ApplicationRunner", "CommandLineRunner"} or _RUNNER_IMPL.search(src):
            found.append({"kind": "runner", "name": jc.name, "fqn": _fqn(jc), "source_file": str(f)})
    return found


def _factory_idents(class_src: str, factory_type: str) -> set:
    """클래스 소스에서 `<factory_type> <ident>` 로 선언된 필드·파라미터·지역 변수 식별자 (생성자 주입·@Autowired·Lombok final 필드 모두 같은 꼴)."""
    return set(re.findall(r'\b%s\s+(\w+)' % factory_type, class_src or ""))


_IDENT_CACHE: dict = {}


def _builder_name(rx, factory_type: str, method_body: str, class_src: str):
    idents = None
    for m in rx.finditer(method_body or ""):
        if m.group(1):
            return m.group(1)
        if idents is None:
            key = (factory_type, hash(class_src))          # 클래스당 1회 — 메서드마다 소스 전체를 다시 훑지 않는다
            idents = _IDENT_CACHE.get(key)
            if idents is None:
                idents = _IDENT_CACHE[key] = _factory_idents(class_src, factory_type)
        if m.group(2) in idents:
            return m.group(3)
    return None


def job_name_of(method_body: str, class_src: str):
    """`new JobBuilder("x", …)` 또는 `JobBuilderFactory.get("x")` 의 Job 이름 (없으면 None)."""
    return _builder_name(_JOB_BUILDER_ANY, "JobBuilderFactory", method_body, class_src)


def step_name_of(method_body: str, class_src: str):
    """`new StepBuilder("x", …)` 또는 `StepBuilderFactory.get("x")` 의 Step 이름 (없으면 None)."""
    return _builder_name(_STEP_BUILDER_ANY, "StepBuilderFactory", method_body, class_src)


def _find_job(job_name: str, src_root: Path, parser: JavaParser):
    for f, jc in _all_classes(src_root, parser):
        for m in jc.methods:
            if job_name_of(m.body or "", _source(f, jc)) == job_name:
                return f, jc, m
    return None, None, None


def _bean_methods(jc: JavaClass) -> dict:
    return {m.name: m for m in jc.methods if any("Bean" in a for a in m.annotations)}


def _param_types(m: JavaMethod) -> dict:
    out = {}
    for p in m.parameters_with_annotations or []:
        if p.get("name"):
            out[p["name"]] = p.get("type", "")
    if not out:
        for ps in m.parameters or []:
            toks = re.sub(r"@\w+(\([^)]*\))?", "", ps).strip().split()
            if len(toks) >= 2:
                out[toks[-1]] = toks[-2]
    return out


def _component_of(role: str, arg: str, step_m: JavaMethod, jc: JavaClass, src_root: Path, beans: dict) -> dict:
    """`.reader(x)` 인자 x 를 구현 클래스·시작 메서드·Bean 소스로 해석한다."""
    comp = {"class": "", "start_method": None, "bean_method": None, "source": "", "bean_signature": ""}
    call = re.match(r"(\w+)\s*\(\s*\)$", arg)
    bean_m = beans.get(call.group(1)) if call else beans.get(arg)
    if bean_m is not None:
        comp["bean_method"] = bean_m.name
        comp["source"] = bean_m.body or ""
        comp["bean_signature"] = " ".join(bean_m.parameters or [])
        if "->" in comp["source"] and "Builder" not in comp["source"]:
            comp["class"], comp["start_method"] = _fqn(jc), bean_m.name       # 람다 Bean
            return comp
        comp["class"] = _resolve_type(bean_m.return_type, jc, src_root)
    else:
        comp["class"] = _resolve_type(_param_types(step_m).get(arg, ""), jc, src_root)
    if comp["class"] and not comp["class"].startswith(_FRAMEWORK):
        comp["start_method"] = _START_METHOD[role]
    return comp


def _sql_of(comp: dict, src_root: Path):
    """Bean 소스의 `.sql(...)`/`queryId`/`statementId` 에서 SQL 과 첫 키워드를 얻는다. 빈 SQL 은 None (→ unknown)."""
    src = comp.get("source") or ""
    m = _SQL_LIT.search(src)
    if m:
        raw = m.group(1) if m.group(1) is not None else m.group(2).replace('\\"', '"')
        sql = " ".join(raw.split())
        if not sql:
            return None, None
        return sql, sql.split()[0].lower()
    q = _QUERY_ID.search(src)
    if q:
        ns, _, mid = q.group(1).rpartition(".")
        info = find_mybatis_sql(ns, mid, find_mapper_root(src_root))
        if info:
            return info.raw_sql, info.sql_type.lower()
    return None, None


def _read_source(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except (OSError, UnicodeDecodeError, ValueError) as exc:
        print("WARN: %s 읽기 실패 — 건너뜀 (%s)" % (path, exc), file=sys.stderr)
        return ""


def _user_class_source(fqn: str, src_root: Path) -> str:
    """사용자 클래스 FQN → 소스 (프레임워크·미해결이면 빈 문자열)."""
    if not fqn or fqn.startswith(_FRAMEWORK) or "." not in fqn:
        return ""
    path = src_root / (fqn.replace(".", "/") + ".java")
    return _read_source(path) if path.exists() else ""


def _sql_literals(src: str) -> list:
    """소스의 문자열 리터럴(텍스트 블록 포함) 중 SQL 로 시작하는 것."""
    out = []
    for m in _JAVA_STR.finditer(src or ""):
        raw = m.group(1) if m.group(1) is not None else m.group(2)
        sql = " ".join((raw or "").split())
        vm = _SQL_VERB.match(sql)
        if vm:
            out.append((sql, vm.group(1).lower()))
    return out


def _mapper_call_tables(src: str, src_root: Path) -> list:
    """`fooMapper.method(` 호출을 MyBatis XML 로 해석해 테이블을 모은다 (필드 타입 import 로 namespace 결정)."""
    tables = []
    mapper_root = find_mapper_root(src_root)
    for typ, var in dict.fromkeys(_MAPPER_FIELD.findall(src or "")):
        imp = re.search(r'import\s+([\w.]+\.%s)\s*;' % re.escape(typ), src)
        ns = imp.group(1) if imp else ""
        for mid in dict.fromkeys(re.findall(r'\b%s\s*\.\s*(\w+)\s*\(' % re.escape(var), src)):
            info = find_mybatis_sql(ns, mid, mapper_root)
            if info:
                tables += [t.name.upper() for t in info.tables]
    return list(dict.fromkeys(tables))


def _source_tables(src: str, src_root: Path) -> list:
    """사용자 코드(커스텀 writer·tasklet 등) 본문의 SQL 리터럴·매퍼 호출이 건드리는 테이블 (READ_WRITE 로 합산할 후보)."""
    tables = []
    for sql, verb in _sql_literals(src):
        tables += [t.name.upper() for t in extract_tables_from_sql(sql, verb)] + _extra_write_tables(sql)
    tables += _mapper_call_tables(src, src_root)
    return list(dict.fromkeys(tables))


def _extra_write_tables(sql: str) -> list:
    """extract_tables_from_sql 이 다루지 않는 MERGE/REPLACE INTO·TRUNCATE 대상."""
    ident = r'(?:[`"\[]?\w+[`"\]]?\.)*[`"\[]?(\w+)[`"\]]?'
    out = re.findall(r'\b(?:MERGE|REPLACE)\s+INTO\s+' + ident, sql, re.I)
    out += re.findall(r'\bTRUNCATE\s+(?:TABLE\s+)?' + ident, sql, re.I)
    return [t.upper() for t in out]


def _write_mode(sql: str, verb: str) -> str:
    if verb == "insert":
        return "upsert" if re.search(r'\bON\s+(?:DUPLICATE\s+KEY|CONFLICT)\b', sql, re.I) else "insert"
    if verb in ("update", "delete", "truncate"):
        return verb
    if verb in ("merge", "replace", "upsert"):
        return "upsert"
    return "unknown"


def _where_clause(sql: str) -> str:
    parts = re.split(r"\bWHERE\b", sql, 1, flags=re.I)
    return parts[1] if len(parts) > 1 else ""


def _where_columns(sql: str) -> list:
    cols = _WHERE_COL.findall(_where_clause(sql))
    return list(dict.fromkeys(c for c in cols if c.upper() not in ("AND", "OR", "NOT", "IN", "LIKE")))


_COL_BEFORE = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(?:=|<>|!=|<=|>=|<|>|\bLIKE\b|\bIN\s*\(|\bBETWEEN\b|\bAND\b)', re.I)
_NOT_COL = {"AND", "OR", "NOT", "IN", "LIKE", "BETWEEN", "WHERE"}


_STR_LIT = re.compile(r"'(?:[^']|'')*'")
_OP_TAIL = re.compile(r'(\bNOT\s+IN\s*\(|\bIN\s*\(|<>|!=|<=|>=|=|<|>|\bLIKE\b|\bBETWEEN\b|\bAND\b|,)\s*$', re.I)
_WHERE_NAMED = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(\bNOT\s+IN\s*\(|\bIN\s*\(|<>|!=|<=|>=|=|<|>)\s*(:(\w+)|#\{(\w+)\})', re.I)


def _norm_op(op: str) -> str:
    op = " ".join(op.upper().split())
    if op == "=":
        return "="
    if op.startswith("IN"):
        return "IN"
    return op.rstrip("(").strip() or op


def _where_bindings(sql: str, comp: dict) -> list:
    """reader WHERE 의 (컬럼, 연산자, JobParameter 키) 목록. `?` 는 ps.setXxx 서수 + @Value SpEL 로, `:name`/`#{name}` 은 이름으로 잇는다."""
    spel = {}
    for name, _typ, var in _VALUE_PARAM.findall(comp.get("bean_signature", "") + " " + (comp.get("source") or "")):
        spel[var] = name
    setters = {int(i): v for i, v in _PS_SET.findall(comp.get("source") or "")}
    masked = _STR_LIT.sub(lambda m: "'" + "x" * (len(m.group(0)) - 2) + "'", sql or "")   # 리터럴 안의 ? / OR 무시 (위치 보존)
    head = re.split(r"\bWHERE\b", masked, 1, flags=re.I)
    where = head[1] if len(head) > 1 else ""
    offset = head[0].count("?") if len(head) > 1 else 0      # ps.setXxx 서수는 문장 전체 기준 — WHERE 앞(SET·SELECT 목록·JOIN ON)의 `?` 를 더한다
    out = []
    for ordinal, m in enumerate(re.finditer(r"\?", where), offset + 1):
        before = where[:m.start()]
        cols = [c for c in _COL_BEFORE.findall(before) if c.upper() not in _NOT_COL]
        var = setters.get(ordinal)
        if cols and var in spel:
            op = _OP_TAIL.search(before)
            out.append((cols[-1].upper(), _norm_op(op.group(1)) if op else "?", spel[var]))
    for m in _WHERE_NAMED.finditer(where):
        name = m.group(4) or m.group(5)
        key = spel.get(name) or (name if name in spel.values() else None)
        if key:
            out.append((m.group(1).upper(), _norm_op(m.group(2)), key))
    return out


def _bind_where_to_params(sql: str, comp: dict) -> dict:
    """WHERE 컬럼 → jobParameters 바인딩 전체 (연산자 무관 — plan-tests DB_WHERE 근거)."""
    return {col: "jobParameters['%s']" % key for col, _op, key in _where_bindings(sql, comp)}


def _partition_bindings(sql: str, comp: dict) -> dict:
    """파티션 키 후보: **최상위 AND 결합의 `=`/`IN` 술어**만. WHERE 에 OR 또는 `NOT (` 가 있으면 하나도 세지 않는다 (spec §5.1 — 거짓 partitioned 회피)."""
    where = _STR_LIT.sub("''", _where_clause(sql))
    if re.search(r'\bOR\b|\bNOT\s*\(', where, re.I):
        return {}
    return {col: "jobParameters['%s']" % key for col, op, key in _where_bindings(sql, comp) if op in ("=", "IN")}


def _batch_version(build_content: str) -> str:
    m = re.search(r"spring-batch-core</artifactId>\s*<version>([^<]+)", build_content or "")
    if m:
        return m.group(1)
    m = re.search(r"spring-batch-core:([\d.]+)", build_content or "")
    return m.group(1) if m else "unknown"


def analyze_job(job_name: str, src_root: Path, parser: JavaParser, build_content: str) -> dict:
    f, jc, job_m = _find_job(job_name, src_root, parser)
    if jc is None:
        raise JobNotFound("Job not found: %s" % job_name)
    beans = _bean_methods(jc)
    body = job_m.body or ""
    source = _source(f, jc)
    warnings = []
    contract = {"validator": None, "required": [], "optional": [], "rejects_unknown": False}
    v = _VALIDATOR.search(body)
    if v:
        req_keys = re.findall(r'"([^"]+)"', v.group(1))
        opt_keys = re.findall(r'"([^"]+)"', v.group(2))
        # Spring Batch DefaultJobParametersValidator.validate(): 미지정 키 거부는 optionalKeys 가 비어 있지 않을 때만 활성화된다
        contract = {"validator": "DefaultJobParametersValidator", "required": req_keys, "optional": opt_keys,
                    "rejects_unknown": bool(opt_keys)}
        if not opt_keys:
            warnings.append("DefaultJobParametersValidator 의 optional 키가 비어 있어 미지정 키 거부가 비활성 — bbtg.tid 주입 가능")
    elif ".validator(" in body:
        contract = {"validator": "custom", "required": [], "optional": [], "rejects_unknown": True}
        warnings.append("커스텀 JobParametersValidator — 허용 키를 정적으로 알 수 없어 미지정 키 거부로 간주")
    parallel_hint = bool(_SPLIT.search(body))
    steps, axes, tables_access = [], [], {}
    issues = []                          # 정적 판정 불가 사유 → parallel_safety unknown (spec §5.1 "의심스러우면 내린다")
    user_sources = []                    # 사용자 컴포넌트 소스 — JobParameter 참조 탐지용
    for sname in dict.fromkeys(_STEP_REF.findall(body)):
        sm = beans.get(sname)
        if sm is None:
            issues.append("Step/Flow Bean %s 을 이 설정 클래스에서 해석하지 못함 — 테이블 접근 미상" % sname)
            continue
        sb = sm.body or ""
        if "FlowBuilder" in sb or re.search(r'\bFlow\b', sm.return_type or ""):
            issues.append("Flow Bean %s — 하위 Step 의 테이블 접근을 정적으로 판정하지 않음" % sname)
            continue
        step_label = step_name_of(sb, source)
        chunk_m = _CHUNK.search(sb)
        is_chunk = bool(chunk_m or _CHUNK_ANY.search(sb))
        step = {"name": step_label or sname, "type": "chunk" if is_chunk else "tasklet",
                "chunk_size": int(chunk_m.group(1)) if chunk_m else None}
        if is_chunk and not chunk_m:
            warnings.append("Step %s: chunk 크기를 정적으로 읽을 수 없음 (상수/변수) — chunk_size=null" % step["name"])
        for role, rx in _ROLE_CALL.items():
            rm = rx.search(sb)
            if not rm:
                continue
            comp = _component_of(role, rm.group(1), sm, jc, src_root, beans)
            if comp["bean_method"] in beans:
                bm = beans[comp["bean_method"]]
                vtypes = {name: typ for name, typ, _var in _VALUE_PARAM.findall(" ".join(bm.parameters or []))}   # 파서가 FQN 타입을 비우는 경우 보강
                for p in bm.parameters_with_annotations or []:
                    for a in p.get("annotations", []):
                        for sp in _JOBPARAM_SPEL.findall(a):
                            if not any(x["name"] == sp for x in axes):
                                axes.append({"axis": "job_parameter", "name": sp, "java_type": p.get("type", "") or vtypes.get(sp, ""),
                                             "evidence": "%s:%s @Value" % (f.name, bm.name)})
            cls_src = _user_class_source(comp["class"], src_root)
            if cls_src:
                user_sources.append((comp["class"].rsplit(".", 1)[-1] + ".java", cls_src))
            if role == "reader":
                sql, st = _sql_of(comp, src_root)
                comp["sql"] = sql
                comp["input_tables"] = []
                comp["where_bound_to"] = {}
                comp["static_sql"] = sql is not None
                if sql:
                    for t in extract_tables_from_sql(sql, st or "select"):
                        comp["input_tables"].append({"name": t.name.upper(), "where_columns": _where_columns(sql)})
                        tables_access.setdefault(t.name.upper(), "read")
                    comp["where_bound_to"] = _bind_where_to_params(sql, comp)
                    comp["partition_bound_to"] = _partition_bindings(sql, comp)
                else:
                    comp["source_tables"] = _source_tables((comp.get("source") or "") + "\n" + cls_src, src_root)
            if role == "writer":
                sql, st = _sql_of(comp, src_root)
                comp["sql"] = sql
                comp["static_sql"] = sql is not None
                comp["output_tables"] = list(dict.fromkeys([t.name.upper() for t in extract_tables_from_sql(sql, st)] + _extra_write_tables(sql))) if sql else []
                comp["write_mode"] = _write_mode(sql, st) if sql else "unknown"
                for t in comp["output_tables"]:
                    tables_access[t] = "insert" if comp["write_mode"] == "insert" else "read_write"
                if not sql:          # 커스텀·람다·JPA 등 SQL 없는 writer — 본문 SQL 리터럴·매퍼 호출 테이블을 READ_WRITE 후보로
                    comp["source_tables"] = _source_tables((comp.get("source") or "") + "\n" + cls_src, src_root)
            if role == "tasklet":
                comp["source_tables"] = _source_tables((comp.get("source") or "") + "\n" + cls_src, src_root)
            step[role] = comp
        if not is_chunk:
            tk = step.get("tasklet")
            if not tk:
                step["source_tables"] = _source_tables(sb, src_root)       # 인라인 람다 tasklet 등
                issues.append("Step %s: tasklet 구현을 해석하지 못함 (인라인 람다/미해결) — 테이블 접근 미상" % step["name"])
            elif not (tk.get("class") or "").startswith(_FRAMEWORK):
                issues.append("Step %s: 사용자 Tasklet %s — 테이블 접근을 정적으로 판정하지 않음" % (step["name"], tk.get("class") or "?"))
            for t in (tk or step).get("source_tables", []):
                tables_access[t] = "read_write"
        sl = _SKIP_LIMIT.search(sb)
        step["fault_tolerance"] = {"skip": [_resolve_type(x, jc, src_root) for x in _SKIP.findall(sb)],
                                   "skip_limit": int(sl.group(1)) if sl else None,
                                   "retry": [_resolve_type(x, jc, src_root) for x in _RETRY.findall(sb)]}
        steps.append(step)
    if not steps and not issues:
        issues.append("Job %s 에서 Step 을 하나도 해석하지 못함" % job_name)
    for fname, src in [(f.name, source)] + user_sources:     # 설정 클래스 + 사용자 컴포넌트(Processor/Tasklet 등) 소스
        for sp in _JOBPARAM_SPEL.findall(src):
            if not any(a["name"] == sp for a in axes):
                axes.append({"axis": "job_parameter", "name": sp, "java_type": "", "evidence": "%s SpEL" % fname})
        for rx, label in ((_JOBPARAM_GET, "jobParameters.get"), (_JOBPARAM_CTX, "getJobParameters().get")):
            for typ, name in rx.findall(src):
                if not any(a["name"] == name for a in axes):
                    axes.append({"axis": "job_parameter", "name": name, "java_type": typ or "", "evidence": "%s %s" % (fname, label)})
    for s in steps:
        for t in (s.get("reader") or {}).get("input_tables", []):
            for c in t["where_columns"]:
                axes.append({"axis": "input_table", "name": "%s.%s" % (t["name"], c.upper()), "java_type": "", "evidence": "reader sql WHERE"})
    ep = EntryPoint(kind="batch_job", name=job_name, source_file=str(f))
    job = {"kind": "batch_job", "name": job_name, "bean_method": job_m.name, "source_file": str(f),
           "file_stem": ep.file_stem(), "pascal_name": ep.pascal_name(), "spring_batch_version": _batch_version(build_content),
           "launch": {"property": "spring.batch.job.name", "parameters_contract": contract, "identity_param": None},
           "steps": steps, "parallel_hint": parallel_hint, "input_axes": axes, "parallel_safety": {},
           "external_isolation": {"mode": "pending", "url_properties": [], "source": None},
           "exit_code": {"generator": "none", "note": "Boot 기본: Job FAILED 여도 exit 0"}, "warnings": warnings}
    S = _safety()
    warnings.extend(_unguarded_runner_warnings(src_root, parser))
    job["parallel_safety"] = S.judge_parallel_safety(job, tables_access, issues)
    job["launch"]["identity_param"] = S.choose_identity_param(job)
    return job


def _unguarded_runner_warnings(src_root: Path, parser: JavaParser) -> list:
    """Boot 는 Job launch 때도 모든 Runner 를 실행한다 — 옵션/args 가드 없이 run() 에서 바로 DB 를 쓰는 Runner 는 경고 (heuristic)."""
    out = []
    for f, jc in _all_classes(src_root, parser):
        src = _source(f, jc)
        if not (set(jc.implements or []) & {"ApplicationRunner", "CommandLineRunner"} or _RUNNER_IMPL.search(src)):
            continue
        run_m = next((m for m in jc.methods if m.name == "run"), None)
        body = (run_m.body if run_m else "") or ""
        if not _RUNNER_GUARD.search(body) and (_DB_CALL.search(body) or _sql_literals(body)):
            out.append("가드 없는 Runner %s 공존 — Spring Boot 는 Job 실행마다 이 Runner 의 run() 도 실행한다 (옵션/args 가드 없이 DB 접근). "
                       "테스트가 Runner 부수효과까지 관측하거나 경합할 수 있음" % _fqn(jc))
    return out


_ARGS_IDX = re.compile(r'\bargs\s*\[\s*(\d+)\s*\]')
_OPT = re.compile(r'\.(?:getOptionValues|containsOption)\s*\(\s*"([^"]+)"')
_NONOPT = re.compile(r'\.getNonOptionArgs\s*\(')
_PROP = re.compile(r'@Value\s*\(\s*"\$\{([^}:]+)')


def analyze_runner(fqn: str, src_root: Path, parser: JavaParser) -> dict:
    for f, jc in _all_classes(src_root, parser):
        if _fqn(jc) == fqn or jc.name == fqn:
            break
    else:
        raise JobNotFound("Runner not found: %s" % fqn)
    source = _source(f, jc)
    run_m = next((m for m in jc.methods if m.name == "run"), None)
    body = run_m.body if run_m else ""
    axes = []
    for i in dict.fromkeys(_ARGS_IDX.findall(body)):
        axes.append({"axis": "program_arg", "name": "args[%s]" % i, "java_type": "String", "evidence": "%s:run args[]" % f.name})
    for k in dict.fromkeys(_OPT.findall(body)):
        axes.append({"axis": "program_arg", "name": "--" + k, "java_type": "String", "evidence": "%s:run ApplicationArguments" % f.name})
    if _NONOPT.search(body):
        axes.append({"axis": "program_arg", "name": "nonOption[]", "java_type": "String", "evidence": "%s:run getNonOptionArgs" % f.name})
    for p in dict.fromkeys(_PROP.findall(source)):
        axes.append({"axis": "property", "name": p, "java_type": "", "evidence": "%s @Value" % f.name})
    if "ExitCodeGenerator" in (jc.implements or []) or re.search(r'implements\s+[^{]*\bExitCodeGenerator\b', source):
        gen = "ExitCodeGenerator"
    elif "SpringApplication.exit(" in source:
        gen = "SpringApplication.exit"
    elif "System.exit(" in source:
        gen = "System.exit"
    else:
        gen = "none"
    ep = EntryPoint(kind="runner", name=jc.name, source_file=str(f))
    return {"kind": "runner", "name": jc.name, "file_stem": ep.file_stem(), "pascal_name": ep.pascal_name(),
            "runner": {"class": _fqn(jc), "start_method": "run"}, "source_file": str(f), "input_axes": axes,
            "exit_code": {"generator": gen, "note": "generator 가 none 이면 실패해도 exit 0 — 비0 exit 를 기대하지 않는다"},
            "extra": {"cloud_task": "@EnableTask" in source},
            "parallel_safety": {"verdict": "shared_scan", "partition_keys": [], "tables": [],
                                "reasons": ["runner: 테이블 접근을 정적으로 판정하지 않음 — 보수적으로 직렬화"], "override": None},
            "external_isolation": {"mode": "pending", "url_properties": [], "source": None},
            "launch": {"property": None, "parameters_contract": None, "identity_param": None}, "warnings": []}
