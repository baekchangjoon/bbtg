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

_JOB_BUILDER = re.compile(r'new\s+JobBuilder\s*\(\s*"([^"]+)"')
_OLD_FACTORY = re.compile(r'\bJobBuilderFactory\b')
_STEP_BUILDER = re.compile(r'new\s+StepBuilder\s*\(\s*"([^"]+)"')
_CHUNK = re.compile(r'(?:\.|>)\s*chunk\s*\(\s*(\d+)')      # `.<I,O>chunk(100, tx)` 는 `>chunk(` 로 나타난다. `.chunk(policy, tx)` 는 미지원(tasklet 로 분류, 경고)
_RUNNER_IMPL = re.compile(r'implements\s+[^{]*?\b(?:[\w.]+\.)?(ApplicationRunner|CommandLineRunner)\b')   # FQN·제네릭 섞인 선언도 잡는다 (parser.implements 는 단순명만 보존)
_VALIDATOR = re.compile(r'new\s+DefaultJobParametersValidator\s*\(\s*new\s+String\s*\[\]\s*\{([^}]*)\}\s*,\s*new\s+String\s*\[\]\s*\{([^}]*)\}')
_JOBPARAM_SPEL = re.compile(r"#\{jobParameters\['([^']+)'\]\}")
_JOBPARAM_GET = re.compile(r'jobParameters\s*\.\s*get(String|Long|Double|Date|Parameter)?\s*\(\s*"([^"]+)"')
_SQL_LIT = re.compile(r'\.sql\s*\(\s*"((?:[^"\\]|\\.)*)"')
_QUERY_ID = re.compile(r'\.queryId\s*\(\s*"([^"]+)"')
_CHUNK_ANY = re.compile(r'(?:\.|>)\s*chunk\s*\(')
_SKIP = re.compile(r'\.skip\s*\(\s*([\w.]+)\.class')
_SKIP_LIMIT = re.compile(r'\.skipLimit\s*\(\s*(\d+)')
_RETRY = re.compile(r'\.retry\s*\(\s*([\w.]+)\.class')
_SPLIT = re.compile(r'\.split\s*\(')
_ROLE_CALL = {role: re.compile(r'\.%s\s*\(\s*([\w.]+(?:\s*\(\s*\))?)\s*\)' % role) for role in ("reader", "processor", "writer", "tasklet")}
_STEP_REF = re.compile(r'\.(?:start|next|from|to)\s*\(\s*(\w+)\s*(?:\(\s*\))?\s*\)')
_WHERE_COL = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(?:=|<>|!=|<|>|\bIN\b|\bLIKE\b)', re.I)
_WHERE_BIND = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(?:=|<>|!=|<|>)\s*(\?|:(\w+)|#\{(\w+)\})')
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
        except Exception:  # noqa: BLE001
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
        if _OLD_FACTORY.search(src):
            LAST_WARNINGS.append("%s: JobBuilderFactory(Spring Batch 4.x) 는 미지원(4.x) — JobBuilder(5.x) 로 마이그레이션 필요" % f.name)
        for m in jc.methods:
            jb = _JOB_BUILDER.search(m.body or "")
            if jb and any("Bean" in a for a in m.annotations):
                found.append({"kind": "batch_job", "name": jb.group(1), "bean_method": m.name, "source_file": str(f)})
        if set(jc.implements or []) & {"ApplicationRunner", "CommandLineRunner"} or _RUNNER_IMPL.search(src):
            found.append({"kind": "runner", "name": jc.name, "fqn": _fqn(jc), "source_file": str(f)})
    return found


def _find_job(job_name: str, src_root: Path, parser: JavaParser):
    for f, jc in _all_classes(src_root, parser):
        for m in jc.methods:
            jb = _JOB_BUILDER.search(m.body or "")
            if jb and jb.group(1) == job_name:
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
    src = comp.get("source") or ""
    m = _SQL_LIT.search(src)
    if m:
        sql = m.group(1).replace('\\"', '"')
        return sql, sql.strip().split()[0].lower()
    q = _QUERY_ID.search(src)
    if q:
        ns, _, mid = q.group(1).rpartition(".")
        info = find_mybatis_sql(ns, mid, find_mapper_root(src_root))
        if info:
            return info.raw_sql, info.sql_type.lower()
    return None, None


def _where_clause(sql: str) -> str:
    parts = re.split(r"\bWHERE\b", sql, 1, flags=re.I)
    return parts[1] if len(parts) > 1 else ""


def _where_columns(sql: str) -> list:
    cols = _WHERE_COL.findall(_where_clause(sql))
    return list(dict.fromkeys(c for c in cols if c.upper() not in ("AND", "OR", "NOT", "IN", "LIKE")))


_COL_BEFORE = re.compile(r'(?:\w+\.)?([A-Za-z_]\w*)\s*(?:=|<>|!=|<=|>=|<|>|\bLIKE\b|\bIN\s*\(|\bBETWEEN\b|\bAND\b)', re.I)
_NOT_COL = {"AND", "OR", "NOT", "IN", "LIKE", "BETWEEN", "WHERE"}


def _bind_where_to_params(sql: str, comp: dict) -> dict:
    spel = {}
    for name, _typ, var in _VALUE_PARAM.findall(comp.get("bean_signature", "") + " " + (comp.get("source") or "")):
        spel[var] = name
    setters = {int(i): v for i, v in _PS_SET.findall(comp.get("source") or "")}
    where = _where_clause(sql)
    out = {}
    for ordinal, m in enumerate(re.finditer(r"\?", where), 1):
        cols = [c for c in _COL_BEFORE.findall(where[:m.start()]) if c.upper() not in _NOT_COL]
        var = setters.get(ordinal)
        if cols and var in spel:
            out[cols[-1].upper()] = "jobParameters['%s']" % spel[var]
    for m in _WHERE_BIND.finditer(where):
        if m.group(2) == "?":
            continue
        col = m.group(1).upper()
        name = m.group(3) or m.group(4)
        if name in spel:
            out[col] = "jobParameters['%s']" % spel[name]
        elif name in spel.values():
            out[col] = "jobParameters['%s']" % name
    return out


def _batch_version(build_content: str) -> str:
    m = re.search(r"spring-batch-core</artifactId>\s*<version>([^<]+)", build_content or "")
    if m:
        return m.group(1)
    m = re.search(r"spring-batch-core:([\d.]+)", build_content or "")
    return m.group(1) if m else "unknown"


def analyze_job(job_name: str, src_root: Path, parser: JavaParser, build_content: str) -> dict:
    f, jc, job_m = _find_job(job_name, src_root, parser)
    if jc is None:
        raise LookupError("Job not found: %s" % job_name)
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
    for sname in dict.fromkeys(_STEP_REF.findall(body)):
        sm = beans.get(sname)
        if sm is None:
            continue
        sb = sm.body or ""
        sb_m = _STEP_BUILDER.search(sb)
        chunk_m = _CHUNK.search(sb)
        is_chunk = bool(chunk_m or _CHUNK_ANY.search(sb))
        step = {"name": sb_m.group(1) if sb_m else sname, "type": "chunk" if is_chunk else "tasklet",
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
                for p in bm.parameters_with_annotations or []:
                    for a in p.get("annotations", []):
                        for sp in _JOBPARAM_SPEL.findall(a):
                            if not any(x["name"] == sp for x in axes):
                                axes.append({"axis": "job_parameter", "name": sp, "java_type": p.get("type", ""),
                                             "evidence": "%s:%s @Value" % (f.name, bm.name)})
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
            if role == "writer":
                sql, st = _sql_of(comp, src_root)
                comp["sql"] = sql
                comp["output_tables"] = [t.name.upper() for t in extract_tables_from_sql(sql, st)] if sql else []
                comp["write_mode"] = {"insert": "insert", "update": "update", "delete": "delete"}.get(st or "", "unknown")
                for t in comp["output_tables"]:
                    tables_access[t] = "insert" if comp["write_mode"] == "insert" else "read_write"
            step[role] = comp
        sl = _SKIP_LIMIT.search(sb)
        step["fault_tolerance"] = {"skip": [_resolve_type(x, jc, src_root) for x in _SKIP.findall(sb)],
                                   "skip_limit": int(sl.group(1)) if sl else None,
                                   "retry": [_resolve_type(x, jc, src_root) for x in _RETRY.findall(sb)]}
        steps.append(step)
    for sp in _JOBPARAM_SPEL.findall(source):
        if not any(a["name"] == sp for a in axes):
            axes.append({"axis": "job_parameter", "name": sp, "java_type": "", "evidence": "%s SpEL" % f.name})
    for typ, name in _JOBPARAM_GET.findall(source):
        if not any(a["name"] == name for a in axes):
            axes.append({"axis": "job_parameter", "name": name, "java_type": typ or "", "evidence": "%s jobParameters.get" % f.name})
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
    job["parallel_safety"] = S.judge_parallel_safety(job, tables_access)
    job["launch"]["identity_param"] = S.choose_identity_param(job)
    return job


_ARGS_IDX = re.compile(r'\bargs\s*\[\s*(\d+)\s*\]')
_OPT = re.compile(r'\.(?:getOptionValues|containsOption)\s*\(\s*"([^"]+)"')
_NONOPT = re.compile(r'\.getNonOptionArgs\s*\(')
_PROP = re.compile(r'@Value\s*\(\s*"\$\{([^}:]+)')


def analyze_runner(fqn: str, src_root: Path, parser: JavaParser) -> dict:
    for f, jc in _all_classes(src_root, parser):
        if _fqn(jc) == fqn or jc.name == fqn:
            break
    else:
        raise LookupError("Runner not found: %s" % fqn)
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
