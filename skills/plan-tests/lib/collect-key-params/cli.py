#!/usr/bin/env python3
"""
collect-key-params: API 요청 파라미터의 비즈니스 로직 영향도를 정적 분석으로 자동 분류.

핵심 전략: Focal method의 입력 파라미터에서 파생된 변수만 추적 (Taint Analysis).
  - 입력 DTO에서 getter로 꺼낸 값 → tainted variable
  - tainted variable의 getter 호출 → 파라미터 접근자
  - Enum 상수, loop 변수, DB 결과 변수는 제외

분류 기준:
  🔴 RED    — if/switch 분기 조건, DB WHERE 조건, 에러 트리거, stream filter
  🟡 YELLOW — 하위 메서드에 전달만 됨 (setter), 오버라이드됨
  ⚪ WHITE  — Mapper 매핑 → DB 저장만, 분기 로직 없음

Usage:
  python3 cli.py --file <SERVICE_JAVA_FILE> --method <METHOD_NAME>
"""
from __future__ import annotations


import argparse
import json
import re
import sys
from pathlib import Path

# Add skills/ to path for common_lib access
sys.path.append(str(Path(__file__).resolve().parent.parent))

from common_lib.source_parser import JavaParser, JavaClass, JavaMethod


# ─── Usage pattern types ───
BRANCH_CONDITION = "BRANCH_CONDITION"
ERROR_TRIGGER = "ERROR_TRIGGER"
DB_WHERE = "DB_WHERE"
DB_WRITE = "DB_WRITE"
EQUALITY_CHECK = "EQUALITY_CHECK"
STREAM_FILTER = "STREAM_FILTER"
OVERRIDDEN = "OVERRIDDEN"
MAPPER_ONLY = "MAPPER_ONLY"
PASSED_TO_SUBMETHODS = "PASSED_TO_SUBMETHODS"


def main():
    ap = argparse.ArgumentParser(description="Extract key parameters with business impact classification")
    ap.add_argument("--file", required=True, help="Path to the Service Java file")
    ap.add_argument("--method", required=True, help="Target method name")
    ap.add_argument("--entry-kind", choices=["http", "batch"], default="http",
                    help="batch: JobParameters/프로그램 인자를 추가 taint 소스로 등록")
    ap.add_argument("--batch-map", default=None,
                    help="batch: inspect-batch 산출물 — reader where_bound_to 를 해당 JobParameter 의 DB_WHERE 근거로 등록 (spec §4.5(3))")
    args = ap.parse_args()

    file_path = Path(args.file)
    if not file_path.exists():
        print(json.dumps({"error": f"File not found: {file_path}"}))
        sys.exit(1)

    parser = JavaParser()
    java_class = parser.parse_file(file_path)

    focal_method = _find_method(java_class, args.method)
    if not focal_method:
        print(json.dumps({"error": f"Method '{args.method}' not found in {java_class.name}"}))
        sys.exit(1)

    method_map = {}
    for m in java_class.methods:
        if m.name not in method_map:
            method_map[m.name] = m
        else:
            # Handle overloaded methods: keep the first one (usually the public one)
            # but also store all overloads for comprehensive analysis
            pass
    # Build overload map for methods with multiple definitions
    overload_map = {}
    for m in java_class.methods:
        if m.name not in overload_map:
            overload_map[m.name] = []
        overload_map[m.name].append(m)
    injected_fields = {f.get("name") for f in java_class.fields_with_annotations if f.get("name")}

    # Step 1: Extract focal method's parameter names and build initial taint set
    param_names = _extract_method_params(focal_method)
    # taint_map: variable_name -> source_accessor (how it was derived from input)
    taint_map = {name: name for name in param_names}

    all_usages = {}
    batch_ctx = None
    if args.entry_kind == "batch":
        batch_ctx = {"protected": set(), "kinds": {}}
        _register_batch_taint_sources(
            java_class, focal_method, args.method, taint_map, param_names, injected_fields, all_usages, batch_ctx)

    # Step 2: Trace through call chain, collecting usages of tainted variables only
    visited = set()
    _trace_tainted_usages._map_put_sources = {}  # reset Map.put tracking
    _trace_tainted_usages(
        parser, args.method, method_map, injected_fields,
        taint_map, all_usages, visited, depth=1, max_depth=6, batch_ctx=batch_ctx
    )

    # Step 3: Classify — separate input-accessible params from internal transformation results
    input_usages = {}
    internal_usages = {}
    for accessor, usage_list in all_usages.items():
        if accessor.startswith("[return:") or accessor.startswith("("):
            internal_usages[accessor] = usage_list
        else:
            input_usages[accessor] = usage_list

    classified = _classify_params(input_usages)
    if args.entry_kind == "batch":
        for p in classified:
            kind = batch_ctx["kinds"].get(p.get("accessor"))
            if kind:
                p["batch_source"] = kind
        if args.batch_map:
            _apply_batch_map_where(classified, json.loads(Path(args.batch_map).read_text(encoding="utf-8")))

    # Step 3b: Promote important internal params that map to input DTO fields
    # These are fields accessed through internal transformation (mapper conversion)
    # but originally come from the input DTO
    input_field_names = {p["name"] for p in classified}
    promoted = []
    for accessor, usage_list in internal_usages.items():
        field_name = _simplify_accessor(accessor)
        # Skip if already covered by direct input access
        if field_name in input_field_names:
            # Merge reasons into existing param
            for p in classified:
                if p["name"] == field_name:
                    for u in usage_list:
                        p["reasons"].append(u)
                    # Re-evaluate impact
                    types_found = {r["type"] for r in p["reasons"]}
                    red_types = {BRANCH_CONDITION, ERROR_TRIGGER, DB_WHERE, DB_WRITE, EQUALITY_CHECK, STREAM_FILTER}
                    if types_found & red_types:
                        p["impact"] = "RED"
                    p["also_used_in_deep_path"] = True
                    break
            continue

        # Check if this internal field has RED-level usage (branch/error/DB)
        types_found = {u["type"] for u in usage_list}
        red_types = {BRANCH_CONDITION, ERROR_TRIGGER, DB_WHERE, DB_WRITE, EQUALITY_CHECK, STREAM_FILTER}
        if types_found & red_types:
            # This is an important field accessed through internal transformation
            dto_name = _extract_dto_from_accessor(accessor)
            # Clean up the accessor for display
            display_accessor = accessor
            if accessor.startswith("[return:"):
                # Try to map back to input DTO
                display_accessor = f"(내부변환) {field_name}"

            reasons = []
            seen = set()
            for u in usage_list:
                key = f"{u['type']}_{u['location']}_{u.get('detail', '')}"
                if key not in seen:
                    seen.add(key)
                    reasons.append({
                        "type": u["type"],
                        "location": u["location"],
                        "depth": u["depth"],
                        "detail": u.get("detail", ""),
                    })

            promoted.append({
                "name": field_name,
                "accessor": display_accessor,
                "dto": dto_name,
                "impact": "RED",
                "reasons": reasons,
                "depth_used": sorted({u["depth"] for u in usage_list}),
                "test_suggestion": _generate_test_suggestion("RED", usage_list),
                "via_internal_transform": True,
            })
            input_field_names.add(field_name)

    classified.extend(promoted)
    # Re-sort: direct input first, then internal transform
    order = {"RED": 0, "YELLOW": 1, "WHITE": 2}
    classified.sort(key=lambda p: (
        1 if p.get("via_internal_transform") else 0,  # direct input first
        order.get(p["impact"], 3),
        p["name"]
    ))

    # Step 3c: Enrich parameters with type metadata from method signatures and DDL
    _enrich_param_type_metadata(classified, focal_method, java_class, parser, file_path)

    # Step 4: Output
    direct_params = [p for p in classified if not p.get("via_internal_transform")]
    indirect_params = [p for p in classified if p.get("via_internal_transform")]

    result = {
        "class": java_class.name,
        "method": args.method,
        "input_params": param_names,
        "parameters": classified,
        "methods_analyzed": sorted(visited),
        "summary": {
            "direct_input": {
                "RED": len([p for p in direct_params if p["impact"] == "RED"]),
                "YELLOW": len([p for p in direct_params if p["impact"] == "YELLOW"]),
                "WHITE": len([p for p in direct_params if p["impact"] == "WHITE"]),
                "total": len(direct_params),
            },
            "via_internal_transform": {
                "RED": len([p for p in indirect_params if p["impact"] == "RED"]),
                "YELLOW": len([p for p in indirect_params if p["impact"] == "YELLOW"]),
                "WHITE": len([p for p in indirect_params if p["impact"] == "WHITE"]),
                "total": len(indirect_params),
            },
            "total": len(classified),
        },
    }

    print(json.dumps(result, indent=2, ensure_ascii=False))


_WHERE_OP_RE = r"(?<!\w)(?:\w+\.)?%s\s*(NOT\s+IN\b|IN\b|<>|!=|<=|>=|=|<|>|NOT\s+LIKE\b|LIKE\b|BETWEEN\b)"


def _where_operator(sql: str, col: str) -> str:
    """reader SQL 의 WHERE 절에서 col 에 걸린 연산자. SQL 이 없거나 못 찾으면 '=' (이전 batch-map 호환)."""
    parts = re.split(r"\bWHERE\b", re.sub(r"'(?:[^']|'')*'", "''", sql or ""), maxsplit=1, flags=re.I)
    if len(parts) < 2:
        return "="
    m = re.search(_WHERE_OP_RE % re.escape(col), parts[1], re.I)
    return " ".join(m.group(1).upper().split()) if m else "="


def _where_detail(col: str, op: str, key: str) -> str:
    if op in ("IN", "NOT IN"):
        return "reader WHERE %s %s (:%s)" % (col, op, key)
    if op == "BETWEEN":
        return "reader WHERE %s BETWEEN … :%s …" % (col, key)
    return "reader WHERE %s %s :%s" % (col, op, key)


def _apply_batch_map_where(classified: list, batch_map: dict) -> None:
    """batch-map 의 reader where_bound_to(컬럼 → jobParameters['k'])를 파라미터 k 의 DB_WHERE 사용처로 등록한다.

    바인딩은 inspect-batch 결과를 그대로 쓰고, 근거 문구의 연산자만 reader SQL 에서 찾는다(`<>`/`<`/`IN` 등).
    파라미터가 아직 없으면(코드에서 직접 참조하지 않는 JobParameter) batch_source=job_parameter 로 새로 추가한다.
    """
    by_name = {}
    for p in classified:          # 같은 이름이 둘이면(item.getPartnerId() 와 JobParameter 필드) JobParameter 쪽에 붙인다
        if p["name"] not in by_name or p.get("batch_source") == "job_parameter":
            by_name[p["name"]] = p
    for step in batch_map.get("steps", []):
        reader = step.get("reader") or {}
        for col, ref in (reader.get("where_bound_to") or {}).items():
            m = re.search(r"jobParameters\['([^']+)'\]", ref or "")
            if not m:
                continue
            key = m.group(1)
            reason = {"type": DB_WHERE, "location": "batch-map %s reader" % step.get("name", "?"), "depth": 0,
                      "detail": _where_detail(col, _where_operator(reader.get("sql"), col), key)}
            p = by_name.get(key)
            if p is None:
                p = {"name": key, "accessor": key, "dto": None, "impact": "RED", "reasons": [], "depth_used": [0],
                     "test_suggestion": "reader WHERE 조건 — 일치/불일치 행을 setup 으로 넣어 처리 범위를 검증",
                     "batch_source": "job_parameter"}
                classified.append(p)
                by_name[key] = p
            if not any(r.get("type") == DB_WHERE and r.get("detail") == reason["detail"] for r in p["reasons"]):
                p["reasons"].append(reason)
            p["impact"] = "RED"
            p.setdefault("batch_source", "job_parameter")


_JOBPARAM_FIELD_RE = re.compile(r"#\{\s*jobParameters\[\s*'([^']+)'\s*\]\s*\}")
_BATCH_SOURCE_PATTERNS = [
    # ...getJobParameters().getXxx("k")  /  jobParameters.getXxx("k")
    (re.compile(r'(\w+)\s*=\s*[\w.()]*getJobParameters\(\)\s*\.\s*get\w*\s*\(\s*"([^"]+)"'), lambda m: m.group(2)),
    (re.compile(r'(\w+)\s*=\s*jobParameters\s*\.\s*get\w*\s*\(\s*"([^"]+)"'), lambda m: m.group(2)),
    # ApplicationArguments.getOptionValues("k").get(0)
    (re.compile(r'(\w+)\s*=\s*\w+\s*\.\s*getOptionValues\s*\(\s*"([^"]+)"\s*\)\s*\.get\(0\)'), lambda m: "--" + m.group(2)),
    # String... args
    (re.compile(r'(\w+)\s*=\s*args\s*\[\s*(\d+)\s*\]'), lambda m: "args[%s]" % m.group(2)),
]


# 배치 변수에 jobParameters 값이 대입되면 일반 getter 전파(Phase 1)가 덮어쓰지 못하게 보호한다.
# (상태는 호출별 batch_ctx = {"protected": set(), "kinds": {}} 로 전달한다 — 모듈 수준 누적 금지)
# 배치 소스 이름 → 종류("job_parameter" | "program_arg"). 결과 parameters[].batch_source 로 노출된다.

_BATCH_FRAMEWORK_PARAM_TYPES = {
    "StepContribution", "ChunkContext", "ApplicationArguments", "StepExecution", "JobExecution"}


def _register_batch_taint_sources(java_class, focal_method, method_name, taint_map,
                                  param_names, injected_fields, all_usages, batch_ctx):
    """배치 진입점의 추가 taint 소스를 등록한다 (--entry-kind batch 에서만 호출).

    (a) @Value("#{jobParameters['x']}") 필드 — DI 빈이 아니므로 injected_fields 에서 제외한다.
    (b)(c) 본문의 jobParameters.getXxx("x") / getOptionValues("k") / args[i] 할당,
    containsOption("k") 는 분기 조건에 직접 쓰이므로 BRANCH_CONDITION 으로 바로 기록한다.
    """
    # 프레임워크 컨텍스트 파라미터(ChunkContext 등)와 프로그램 인자 배열은 입력값이 아니다 —
    # 실제 입력은 아래 소스 매처가 이름(jobParameters 키 / args[i] / --opt)으로 등록한다.
    typed_params = []
    for raw in focal_method.parameters or []:
        tokens = re.sub(r'@\w+(\([^)]*\))?\s*', '', raw).strip().split()
        if len(tokens) >= 2:
            typed_params.append((" ".join(tokens[:-1]), tokens[-1]))
    for raw_type, pname in typed_params:
        ptype = raw_type.rsplit(".", 1)[-1]
        if ptype in _BATCH_FRAMEWORK_PARAM_TYPES or ptype.startswith("String...") or ptype.startswith("String["):
            taint_map.pop(pname, None)
            if pname in param_names:
                param_names.remove(pname)
    for fld in java_class.fields_with_annotations:
        for ann in fld.get("annotations", []):
            m = _JOBPARAM_FIELD_RE.search(str(ann))
            if m and fld.get("name"):
                taint_map[fld["name"]] = m.group(1)
                param_names.append(m.group(1))
                batch_ctx["kinds"][m.group(1)] = "job_parameter"
                injected_fields.discard(fld["name"])
    body = focal_method.body or ""
    for line in body.split("\n"):
        for rx, name_of in _BATCH_SOURCE_PATTERNS:
            m = rx.search(line)
            if m:
                taint_map[m.group(1)] = name_of(m)
                param_names.append(name_of(m))
                batch_ctx["protected"].add(m.group(1))
                batch_ctx["kinds"][name_of(m)] = (
                    "program_arg" if name_of(m).startswith(("--", "args[")) else "job_parameter")
    for key in re.findall(r'containsOption\s*\(\s*"([^"]+)"\s*\)', body):
        _add_usage(all_usages, "--" + key, {
            "type": BRANCH_CONDITION, "location": method_name, "depth": 1,
            "detail": 'containsOption("%s")' % key})
        param_names.append("--" + key)
        batch_ctx["kinds"]["--" + key] = "program_arg"


def _find_method(java_class: JavaClass, method_name: str):
    for m in java_class.methods:
        if m.name == method_name:
            return m
    return None


def _extract_method_params(method: JavaMethod) -> list:
    """Extract parameter names from method.
    Uses parameters_with_annotations if available, falls back to parsing parameters list.
    Includes HttpServletRequest/Response as taint sources.
    """
    # Skip types that are not useful for taint analysis
    SKIP_TYPES = {"HttpServletResponse"}

    if method.parameters_with_annotations:
        return [p["name"] for p in method.parameters_with_annotations
                if p.get("name") and p.get("type", "") not in SKIP_TYPES]

    # Fallback: parse from parameters list like ['MblProdChgApimDTO prodChgApimDTO']
    params = []
    for param_str in (method.parameters or []):
        param_str = re.sub(r'@\w+(\([^)]*\))?\s*', '', param_str).strip()
        tokens = param_str.split()
        if len(tokens) >= 2:
            param_type = tokens[-2]
            param_name = tokens[-1]
            if param_type not in SKIP_TYPES:
                params.append(param_name)
    return params


def _trace_tainted_usages(
    parser, method_name, method_map, injected_fields,
    taint_map, all_usages, visited, depth, max_depth, batch_ctx=None
):
    """Trace usages of tainted variables through the call chain.

    taint_map: dict of variable_name -> root_accessor
      e.g. {'prodChgApimDTO': 'prodChgApimDTO', 'entrInfo': 'prodChgApimDTO.getMblProdChgEntrApimDTO()'}

    Only getter calls on tainted variables are recorded as parameter usages.
    """
    if method_name in visited or depth > max_depth:
        return

    visited.add(method_name)
    method = method_map.get(method_name)
    if not method or not method.body:
        return

    body = method.body
    lines = body.split("\n")

    # Phase 1: Discover new tainted variables (assignments from tainted sources)
    # Pattern: Type varName = taintedVar.getXxx();
    local_taint = dict(taint_map)  # copy for this scope
    assign_pattern = re.compile(
        r'(?:(?:final\s+)?[\w<>\[\],\s]+)\s+(\w+)\s*=\s*(\w+)\s*\.\s*(get\w+)\s*\(\s*\)',
    )
    for line in lines:
        line_stripped = line.strip()
        m = assign_pattern.search(line_stripped)
        if m:
            new_var = m.group(1)
            source_var = m.group(2)
            getter = m.group(3)
            if batch_ctx and new_var in batch_ctx["protected"]:
                continue
            if source_var in local_taint:
                # new_var is derived from a tainted variable
                root = local_taint[source_var]
                local_taint[new_var] = f"{root}.{getter}()"

    # Phase 1a: request.getAttribute() → tainted variable
    # Pattern: varName = StringUtils.defaultString((String)request.getAttribute("KEY"));
    # Pattern: varName = (String) request.getAttribute("KEY");
    # Pattern: varName = request.getAttribute("KEY");
    req_attr_pattern = re.compile(
        r'(\w+)\s*=\s*(?:StringUtils\.defaultString\s*\(\s*)?'
        r'(?:\(\s*String\s*\)\s*)?'
        r'(\w+)\s*\.\s*getAttribute\s*\(\s*"([^"]+)"\s*\)'
    )
    for line in lines:
        line_stripped = line.strip()
        m_ra = req_attr_pattern.search(line_stripped)
        if m_ra:
            new_var = m_ra.group(1)
            source_obj = m_ra.group(2)
            attr_key = m_ra.group(3)
            # If source is a tainted param (e.g., request), propagate taint
            if source_obj in local_taint:
                local_taint[new_var] = f"{source_obj}.getAttribute(\"{attr_key}\")"
            elif source_obj == "request":
                # request is a common parameter name — always taint
                local_taint[new_var] = f"request.getAttribute(\"{attr_key}\")"

    # Phase 1a2: request.getParameter("key") → tainted variable
    # Pattern: paramMap.put("key", request.getParameter("key"));
    # Pattern: String val = request.getParameter("key");
    # Pattern: varName = request.getParameter("key");
    get_param_pattern = re.compile(
        r'(\w+)\s*=\s*(\w+)\s*\.\s*getParameter\s*\(\s*"([^"]+)"\s*\)'
    )
    for line in lines:
        line_stripped = line.strip()
        m_gp = get_param_pattern.search(line_stripped)
        if m_gp:
            new_var = m_gp.group(1)
            source_obj = m_gp.group(2)
            param_key = m_gp.group(3)
            if source_obj in local_taint or source_obj == "request":
                local_taint[new_var] = f"request.getParameter(\"{param_key}\")"

    # Phase 1a3: Map.put("key", expr) → taint propagation through Map
    # Pattern: paramMap.put("key", request.getParameter("xxx"));
    # Pattern: paramMap.put("key", taintedVar);
    # Pattern: paramMap.put("key", taintedVar.getXxx());
    # When a tainted value is put into a Map, the Map itself becomes tainted,
    # and the key name becomes a tainted accessor.
    map_put_pattern = re.compile(
        r'(\w+)\s*\.\s*put\s*\(\s*"([^"]+)"\s*,\s*(.+?)\s*\)\s*;'
    )
    for line in lines:
        line_stripped = line.strip()
        m_mp = map_put_pattern.search(line_stripped)
        if m_mp:
            map_var = m_mp.group(1)
            put_key = m_mp.group(2)
            put_value = m_mp.group(3).strip()

            value_is_tainted = False
            taint_source = None

            # Case 1: value is request.getParameter("xxx")
            gp_match = re.search(
                r'(\w+)\s*\.\s*getParameter\s*\(\s*"([^"]+)"\s*\)', put_value
            )
            if gp_match:
                req_obj = gp_match.group(1)
                gp_key = gp_match.group(2)
                if req_obj in local_taint or req_obj == "request":
                    value_is_tainted = True
                    taint_source = f"request.getParameter(\"{gp_key}\")"

            # Case 2: value is a tainted variable (direct ref)
            if not value_is_tainted and put_value in local_taint:
                value_is_tainted = True
                taint_source = local_taint[put_value]

            # Case 3: value is taintedVar.getXxx()
            if not value_is_tainted:
                getter_match = re.match(r'(\w+)((?:\.\w+\(\))+)', put_value)
                if getter_match:
                    src_var = getter_match.group(1)
                    getter_chain = getter_match.group(2)
                    if src_var in local_taint:
                        value_is_tainted = True
                        taint_source = f"{local_taint[src_var]}{getter_chain}"

            # Case 4: value is taintedVar.get("key").toString() etc
            if not value_is_tainted:
                get_str_match = re.match(r'(\w+)\s*\.\s*get\s*\(\s*"([^"]+)"\s*\)', put_value)
                if get_str_match:
                    src_var = get_str_match.group(1)
                    get_key = get_str_match.group(2)
                    if src_var in local_taint:
                        value_is_tainted = True
                        taint_source = f"{local_taint[src_var]}.get(\"{get_key}\")"

            if value_is_tainted and taint_source:
                # The Map variable itself becomes tainted
                if map_var not in local_taint:
                    local_taint[map_var] = map_var
                # Track which taint sources were put into this Map variable
                # so we can propagate the Map's usages back to these sources later
                if not hasattr(_trace_tainted_usages, '_map_put_sources'):
                    _trace_tainted_usages._map_put_sources = {}
                _trace_tainted_usages._map_put_sources.setdefault(map_var, []).append(taint_source)
                # Record the put key as a tainted accessor reachable through the map
                _add_usage(all_usages, taint_source, {
                    "type": PASSED_TO_SUBMETHODS,
                    "location": method_name,
                    "depth": depth,
                    "detail": f"{map_var}.put(\"{put_key}\", ...)",
                })

    # Phase 1a4: Taint propagation through wrapper calls
    # Pattern: varName = StringUtils.defaultString(taintedVar.getXxx());
    # Pattern: varName = StringUtils.defaultIfEmpty(taintedVar.getXxx(), "default");
    wrapper_pattern = re.compile(
        r'(\w+)\s*=\s*(?:StringUtils\.(?:defaultString|defaultIfEmpty))\s*\(\s*'
        r'(\w+)\s*\.\s*(get\w+)\s*\(\s*\)'
    )
    for line in lines:
        line_stripped = line.strip()
        m_w = wrapper_pattern.search(line_stripped)
        if m_w:
            new_var = m_w.group(1)
            source_var = m_w.group(2)
            getter = m_w.group(3)
            if source_var in local_taint:
                root = local_taint[source_var]
                local_taint[new_var] = f"{root}.{getter}()"
            # Also handle non-tainted model objects (e.g., partnerModel.getEnc_key())
            # These are DB-derived variables but still important for branch analysis
            elif not _is_constant_pattern(source_var, f".{getter}()"):
                local_taint[new_var] = f"(db-derived){source_var}.{getter}()"

    # Phase 1a3: Direct reassignment of tainted variables
    # Pattern: taintedVar = someTransform(taintedVar);
    # Pattern: taintedVar = new String(Base64.decodeBase64(taintedVar));
    # Pattern: taintedVar = aes.decrypt(taintedVar, key);
    # Keep the original taint root when a tainted variable is reassigned
    reassign_pattern = re.compile(
        r'(\w+)\s*=\s*(?:new\s+\w+\s*\(|[\w.]+\s*\().*?(\w+).*?\)'
    )
    for line in lines:
        line_stripped = line.strip()
        m_re = reassign_pattern.search(line_stripped)
        if m_re:
            target_var = m_re.group(1)
            # Check if target is already tainted and appears in the RHS
            if target_var in local_taint:
                # Variable is being transformed in-place, keep taint
                pass  # taint already exists, no change needed

    # Phase 1b: Handle for-each loops over tainted lists
    # Pattern: for (Type item : taintedList) { ... }
    foreach_pattern = re.compile(
        r'for\s*\(\s*(?:final\s+)?[\w<>\[\]]+\s+(\w+)\s*:\s*(\w+)\s*\)'
    )
    for m_fe in foreach_pattern.finditer(body):
        loop_var = m_fe.group(1)
        list_var = m_fe.group(2)
        if list_var in local_taint:
            # Loop variable inherits taint from the list (represents each element)
            local_taint[loop_var] = local_taint[list_var] + "[*]"

    # Phase 1c: Handle stream operations on tainted lists
    # Pattern: taintedList.stream()...forEach(item -> ...) or .map(item -> ...)
    # Also: taintedList.stream().filter(item -> ...).collect(...)
    # The lambda parameter inherits taint from the list

    # Also handle: taintedVar.getMblProdChgEntrApimDTO() used inline without assignment
    # These are captured in the getter extraction below

    # Phase 2: Scan for usages of tainted variables
    tainted_var_names = set(local_taint.keys())

    # 2a. if-conditions
    if_conditions = parser.extract_if_conditions(body)
    for cond in if_conditions:
        cond_text = cond.get("condition_text", "")
        # Check for getter-style accessors on tainted vars
        accessors = _extract_tainted_accessors(cond_text, tainted_var_names, local_taint)
        # Also check for direct variable references (for primitive/String params)
        direct_refs = _extract_direct_tainted_refs(cond_text, tainted_var_names, local_taint)
        all_refs = accessors + direct_refs

        for full_accessor in all_refs:
            _add_usage(all_usages, full_accessor, {
                "type": BRANCH_CONDITION,
                "location": method_name,
                "depth": depth,
                "detail": cond_text[:120],
                "has_throw": cond.get("has_throw", False),
            })

            if cond.get("has_throw") and cond.get("throw_info"):
                error_code = cond["throw_info"].get("error_constant", "")
                if not error_code:
                    error_code = _extract_error_code_from_text(cond.get("consequence_text", ""))
                _add_usage(all_usages, full_accessor, {
                    "type": ERROR_TRIGGER,
                    "location": method_name,
                    "depth": depth,
                    "detail": error_code,
                })

    # 2b. .equals() comparisons
    equals_pattern = re.compile(
        r'(\w+(?:\.\w+\(\))*)\s*\.equals\s*\(\s*(\w+(?:\.\w+\(\))*)\s*\)'
    )
    for m in equals_pattern.finditer(body):
        left, right = m.group(1), m.group(2)
        for side in [left, right]:
            acc = _resolve_tainted_accessor(side, tainted_var_names, local_taint)
            if not acc:
                # Check direct variable reference
                acc = _resolve_direct_tainted_ref(side, tainted_var_names, local_taint)
            if acc:
                _add_usage(all_usages, acc, {
                    "type": EQUALITY_CHECK,
                    "location": method_name,
                    "depth": depth,
                    "detail": f"{left}.equals({right})",
                })

    # 2c. stream().filter() patterns
    filter_pattern = re.compile(r'\.filter\s*\(\s*\w+\s*->\s*([^)]+(?:\([^)]*\))*[^)]*)\)')
    for m in filter_pattern.finditer(body):
        filter_body = m.group(1)
        accessors = _extract_tainted_accessors(filter_body, tainted_var_names, local_taint)
        for acc in accessors:
            _add_usage(all_usages, acc, {
                "type": STREAM_FILTER,
                "location": method_name,
                "depth": depth,
                "detail": filter_body.strip()[:120],
            })

    # 2d. Overrides (tainted var reassigned)
    override_pattern = re.compile(
        r'(\w+)\s*\.\s*(set\w+)\s*\(\s*(.+?)\s*\)'
    )
    for m in override_pattern.finditer(body):
        target_obj = m.group(1)
        setter = m.group(2)
        value = m.group(3).strip()

        # Check if value is a tainted accessor
        value_acc = _resolve_tainted_accessor(value, tainted_var_names, local_taint)
        if value_acc:
            # If target is also tainted, it's an override
            if target_obj in tainted_var_names:
                _add_usage(all_usages, value_acc, {
                    "type": OVERRIDDEN,
                    "location": method_name,
                    "depth": depth,
                    "detail": f"{target_obj}.{setter}({value})",
                })
            else:
                _add_usage(all_usages, value_acc, {
                    "type": PASSED_TO_SUBMETHODS,
                    "location": method_name,
                    "depth": depth,
                    "detail": f"{target_obj}.{setter}({value})",
                })

    # 2e. Mapper calls
    mapper_pattern = re.compile(r'(\w+Mapper)\s*\.\s*(to\w+)\s*\(([^)]*)\)')
    for m in mapper_pattern.finditer(body):
        mapper_name = m.group(1)
        mapper_method = m.group(2)
        mapper_args = m.group(3)
        accessors = _extract_tainted_accessors(mapper_args, tainted_var_names, local_taint)
        for acc in accessors:
            _add_usage(all_usages, acc, {
                "type": MAPPER_ONLY,
                "location": method_name,
                "depth": depth,
                "detail": f"{mapper_name}.{mapper_method}(...)",
            })

    # 2f. Repository/Service calls (DB WHERE)
    method_invocations = parser.extract_method_invocations(body)
    for inv in method_invocations:
        obj = inv.get("object", "")
        meth = inv.get("method", "")
        args = inv.get("args", [])

        is_db_call = any(kw in obj.lower() for kw in ["repository", "rservice", "cservice", "mapper", "service"]) or \
                     any(kw in meth.lower() for kw in ["find", "select", "retrieve", "search", "query", "count", "get", "insert", "update", "delete", "create", "process"])

        if is_db_call:
            # 조회(read)형 호출 인자만 "DB 조회 조건"(DB_WHERE)이다.
            # insert/update/delete 같은 쓰기형 호출 인자는 저장 값(DB_WRITE)으로,
            # WHERE 조건이 아니다 — 이를 섞으면 amount 같은 저장 인자가
            # "DB 조회 조건 → 존재/미존재 데이터 케이스"로 오분류된다 (E2).
            usage_type = DB_WRITE if _classify_db_call_kind(meth) == "write" else DB_WHERE
            result_check = ""
            if usage_type == DB_WHERE:
                result_check = _db_result_null_check(parser, body, obj, meth)
            for arg_text in args:
                accessors = _extract_tainted_accessors(arg_text, tainted_var_names, local_taint)
                direct_refs = _extract_direct_tainted_refs(arg_text, tainted_var_names, local_taint)
                for acc in accessors + direct_refs:
                    usage = {
                        "type": usage_type,
                        "location": method_name,
                        "depth": depth,
                        "detail": f"{obj}.{meth}(...)",
                    }
                    if result_check:
                        usage["result_check"] = result_check
                    _add_usage(all_usages, acc, usage)

    # Phase 3: Handle return-value taint propagation
    # Pattern: Type result = internalMethod(taintedVar, ...);
    # If any arg is tainted, the return value is also tainted
    ret_assign_pattern = re.compile(
        r'(?:(?:final\s+)?[\w<>\[\],\s]+)\s+(\w+)\s*=\s*(\w+)\s*\(\s*([^)]*)\s*\)'
    )
    class_method_names = set(method_map.keys())
    for m_ret in ret_assign_pattern.finditer(body):
        result_var = m_ret.group(1)
        called_method = m_ret.group(2)
        call_args = m_ret.group(3)
        # Check if it's an internal call with tainted args
        if called_method in class_method_names:
            for tvar in tainted_var_names:
                if tvar in call_args:
                    # Return value is tainted
                    local_taint[result_var] = f"[return:{called_method}]"
                    tainted_var_names.add(result_var)
                    break

    # Also handle: Type result = this.internalMethod(taintedVar);
    ret_assign_this_pattern = re.compile(
        r'(?:(?:final\s+)?[\w<>\[\],\s]+)\s+(\w+)\s*=\s*(?:this\.)?(\w+)\s*\(\s*([^)]*)\s*\)'
    )
    for m_ret in ret_assign_this_pattern.finditer(body):
        result_var = m_ret.group(1)
        called_method = m_ret.group(2)
        call_args = m_ret.group(3)
        if called_method in class_method_names and result_var not in local_taint:
            for tvar in tainted_var_names:
                if tvar in call_args:
                    local_taint[result_var] = f"[return:{called_method}]"
                    tainted_var_names.add(result_var)
                    break

    # Phase 4: Recurse into internal method calls, propagating taint
    for inv in method_invocations:
        obj = inv.get("object", "")
        meth = inv.get("method", "")
        is_internal = (not obj or obj == "this") and meth in class_method_names
        if obj and obj in injected_fields:
            is_internal = False
        if is_internal:
            sub_method = method_map.get(meth)
            if sub_method:
                sub_params = _extract_method_params(sub_method)
                sub_taint = {}
                args = inv.get("args", [])
                for i, arg_text in enumerate(args):
                    for tvar in tainted_var_names:
                        if tvar in arg_text:
                            if i < len(sub_params):
                                sub_taint[sub_params[i]] = local_taint.get(tvar, tvar)
                            break

                if sub_taint:
                    _trace_tainted_usages(
                        parser, meth, method_map, injected_fields,
                        sub_taint, all_usages, visited, depth + 1, max_depth, batch_ctx
                    )

    # Phase 5: Propagate Map variable usages back to put sources
    # If paramMap is used as BRANCH_CONDITION/DB_WHERE, the values put into it
    # (e.g. request.getParameter("cpn_id")) should inherit those same usages
    map_put_sources = getattr(_trace_tainted_usages, '_map_put_sources', {})
    for map_var, sources in map_put_sources.items():
        map_usages = all_usages.get(map_var, [])
        for usage in map_usages:
            # DB_WRITE 도 역전파한다 — insertOrder(paramMap) 같은 Map 기반 쓰기에서
            # put 원본 파라미터가 YELLOW 로 남는 결함(독푸딩 실측)의 재발 방지.
            if usage["type"] in (BRANCH_CONDITION, ERROR_TRIGGER, DB_WHERE, DB_WRITE,
                                 EQUALITY_CHECK, STREAM_FILTER):
                for source_accessor in sources:
                    propagated = {
                        "type": usage["type"],
                        "location": usage["location"],
                        "depth": usage["depth"],
                        "detail": usage.get("detail", ""),
                    }
                    # Map 기반 조회의 null 검사 방향(result_check)도 함께 역전파한다 —
                    # 없으면 throw_if_present/throw_if_absent 정보가 유실된다.
                    if usage.get("result_check"):
                        propagated["result_check"] = usage["result_check"]
                    _add_usage(all_usages, source_accessor, propagated)


# 프로퍼티 접근자(getter)가 아닌 일반 메서드 호출들.
# 이런 호출이 accessor 체인에 끼면 요청 파라미터가 아니라 메서드 호출 결과이므로
# 파라미터로 오인하지 않도록 체인에서 제거한다. (예: phone.isEmpty() → phone)
NON_ACCESSOR_METHODS = {
    "isEmpty", "isBlank", "isPresent", "isNull", "isNone",
    "length", "size", "trim", "strip", "toString", "toUpperCase", "toLowerCase",
    "intValue", "longValue", "doubleValue", "floatValue", "booleanValue",
    "charValue", "stream", "iterator", "hashCode", "getClass", "getBytes",
    "values", "keySet", "entrySet", "split", "chars", "equals", "matches",
    "contains", "startsWith", "endsWith",
}


def _is_property_accessor(method_name: str) -> bool:
    """getXxx()/isXxx() 형태의 진짜 프로퍼티 접근자인지 판별.

    String.isEmpty(), Object.toString() 같은 일반 메서드는 제외.
    """
    if method_name in NON_ACCESSOR_METHODS:
        return False
    if method_name.startswith("get") and len(method_name) > 3 and method_name[3].isupper():
        return True
    if method_name.startswith("is") and len(method_name) > 2 and method_name[2].isupper():
        return True
    return False


def _normalize_accessor_chain(getter_chain: str) -> str | None:
    """accessor 체인에서 끝쪽의 비-접근자 메서드 호출을 제거.

    '.getPhone().isEmpty()' → '.getPhone()'
    '.isEmpty()' → '' (남는 접근자 없음 → None 대신 빈 문자열)
    비-접근자가 중간에 끼어 있으면(체인 재구성 불가) None을 반환한다.
    """
    calls = re.findall(r'\.(\w+)\(\)', getter_chain)
    while calls and not _is_property_accessor(calls[-1]):
        calls.pop()
    if any(not _is_property_accessor(c) for c in calls):
        return None
    return "".join(f".{c}()" for c in calls)


def _extract_tainted_accessors(text: str, tainted_vars: set, taint_map: dict) -> list:
    """Extract full accessor paths for tainted variables from a text fragment.

    Returns list of resolved accessor paths like:
      'prodChgApimDTO.getMblProdChgEntrApimDTO().getMrktId()'
      'paramMap.get("gift_no")'
    """
    results = []
    # Match: taintedVar.getXxx() or taintedVar.getXxx().getYyy()
    pattern = re.compile(r'(\w+)((?:\.\w+\(\))+)')
    for m in pattern.finditer(text):
        var_name = m.group(1)
        getter_chain = m.group(2)
        if var_name in tainted_vars:
            root = taint_map.get(var_name, var_name)
            if _is_constant_pattern(var_name, getter_chain):
                continue
            # 비-접근자 메서드 호출(isEmpty 등)을 체인에서 제거 —
            # 실제 요청 파라미터 accessor만 남긴다
            normalized_chain = _normalize_accessor_chain(getter_chain)
            if normalized_chain is None:
                continue
            if normalized_chain:
                results.append(f"{root}{normalized_chain}")
            else:
                # phone.isEmpty() 같은 순수 메서드 호출 → 변수 자체를 참조로 기록
                results.append(root)

    # Match: taintedMap.get("key") — Map-style keyed access with optional chaining
    # e.g. paramMap.get("gift_no").toString(), checkMap.get("ISSUE_DATE")
    map_get_pattern = re.compile(r'(\w+)\s*\.\s*get\s*\(\s*"([^"]+)"\s*\)')
    for m in map_get_pattern.finditer(text):
        map_var = m.group(1)
        get_key = m.group(2)
        if map_var in tainted_vars:
            root = taint_map.get(map_var, map_var)
            full_accessor = f'{root}.get("{get_key}")'
            if not _is_constant_pattern(map_var, ""):
                results.append(full_accessor)

    return list(set(results))


def _extract_direct_tainted_refs(text: str, tainted_vars: set, taint_map: dict) -> list:
    """Extract direct references to tainted variables (no getter chain).
    For primitive/String parameters used directly in conditions.
    e.g. 'StringUtil.isEmpty(entrId)' -> 'entrId'
    """
    results = []
    # Match word boundaries for variable names
    for var_name in tainted_vars:
        # Check if variable is used directly (not as part of a getter chain)
        pattern = re.compile(r'\b' + re.escape(var_name) + r'\b(?!\s*\.)')
        if pattern.search(text):
            root = taint_map.get(var_name, var_name)
            if root and not _is_constant_pattern(var_name, ""):
                results.append(root)
        # Also match: var used as argument in method call like isEmpty(var)
        arg_pattern = re.compile(r'\(\s*' + re.escape(var_name) + r'\s*\)')
        if arg_pattern.search(text):
            root = taint_map.get(var_name, var_name)
            if root and root not in results and not _is_constant_pattern(var_name, ""):
                results.append(root)
    return list(set(results))


def _resolve_tainted_accessor(text: str, tainted_vars: set, taint_map: dict) -> str:
    """Resolve a single expression to a tainted accessor, or return empty string."""
    text = text.strip()
    pattern = re.compile(r'^(\w+)((?:\.\w+\(\))+)$')
    m = pattern.match(text)
    if m:
        var_name = m.group(1)
        getter_chain = m.group(2)
        if var_name in tainted_vars and not _is_constant_pattern(var_name, getter_chain):
            root = taint_map.get(var_name, var_name)
            normalized_chain = _normalize_accessor_chain(getter_chain)
            if normalized_chain is None:
                return ""
            if normalized_chain:
                return f"{root}{normalized_chain}"
            return root
    return ""


def _resolve_direct_tainted_ref(text: str, tainted_vars: set, taint_map: dict) -> str:
    """Resolve a direct variable reference to a tainted param."""
    text = text.strip()
    if text in tainted_vars and not _is_constant_pattern(text, ""):
        return taint_map.get(text, text)
    return ""


def _is_constant_pattern(var_name: str, getter_chain: str) -> bool:
    """Check if this looks like an enum constant access, not a parameter.
    e.g. MblEncnStusCd.A.getCode(), CstYn.CST_Y.getCode()
    """
    # Enum-like: starts with uppercase (but not for empty getter_chain — could be a variable)
    if getter_chain and var_name[0].isupper():
        return True
    # Known constant prefixes (always skip regardless of getter_chain)
    constant_prefixes = [
        "MblEncnStusCd", "MblSvcCd", "ProdMode", "MblOdrEvetCd", "CstYn",
        "CustChnlCd", "MblOdrRcptStusCd", "MblOdrEvetDetlCd", "MsgType",
        "ProdKdCd", "OpenMrktCd", "TrmMode", "MblTrmKdCd", "ProdDpndRelCd",
        "System", "log", "String", "Integer", "Long", "Boolean",
        "Collections", "Arrays", "Optional", "Math", "Objects",
        "Base64", "DateTimeUtils", "NullUtil", "StringUtil", "StringUtils",
        "MessageUtil", "RequestScopeUtil", "OnmUtil", "CodeUtil",
        "PropMng", "TLOUtils", "SmsMessage",
    ]
    if var_name in constant_prefixes:
        return True
    return False


def _classify_params(usages: dict) -> list:
    """Classify each parameter as RED/YELLOW/WHITE based on usage patterns."""
    classified = []

    for accessor, usage_list in usages.items():
        types_found = {u["type"] for u in usage_list}
        depths = sorted({u["depth"] for u in usage_list})

        red_types = {BRANCH_CONDITION, ERROR_TRIGGER, DB_WHERE, DB_WRITE, EQUALITY_CHECK, STREAM_FILTER}
        yellow_types = {OVERRIDDEN, PASSED_TO_SUBMETHODS}
        white_types = {MAPPER_ONLY}

        has_red = bool(types_found & red_types)
        is_overridden = OVERRIDDEN in types_found
        only_white = types_found <= white_types
        only_yellow = types_found <= (yellow_types | white_types)

        if has_red and not is_overridden:
            impact = "RED"
        elif has_red and is_overridden:
            branch_usages = [u for u in usage_list if u["type"] == BRANCH_CONDITION]
            only_null_check = all(_is_null_check(u.get("detail", "")) for u in branch_usages)
            impact = "YELLOW" if only_null_check else "RED"
        elif only_white:
            impact = "WHITE"
        elif only_yellow:
            impact = "YELLOW"
        else:
            impact = "YELLOW"

        # Extract readable field name from accessor
        field_name = _simplify_accessor(accessor)
        dto_name = _extract_dto_from_accessor(accessor)

        # Build deduplicated reasons
        reasons = []
        seen = set()
        for u in usage_list:
            key = f"{u['type']}_{u['location']}_{u.get('detail', '')}"
            if key not in seen:
                seen.add(key)
                reason = {
                    "type": u["type"],
                    "location": u["location"],
                    "depth": u["depth"],
                    "detail": u.get("detail", ""),
                }
                if u.get("result_check"):
                    reason["result_check"] = u["result_check"]
                reasons.append(reason)

        test_suggestion = _generate_test_suggestion(impact, usage_list)

        classified.append({
            "name": field_name,
            "accessor": accessor,
            "dto": dto_name,
            "impact": impact,
            "reasons": reasons,
            "depth_used": depths,
            "test_suggestion": test_suggestion,
        })

    order = {"RED": 0, "YELLOW": 1, "WHITE": 2}
    classified.sort(key=lambda p: (order.get(p["impact"], 3), p["name"]))
    return classified


def _generate_test_suggestion(impact: str, usage_list: list) -> str:
    if impact == "WHITE":
        return "분기 로직 없음 — 별도 테스트 불필요"

    suggestions = []
    types_found = {u["type"] for u in usage_list}

    if ERROR_TRIGGER in types_found:
        codes = [u["detail"] for u in usage_list if u["type"] == ERROR_TRIGGER and u["detail"]]
        if codes:
            suggestions.append(f"에러 트리거: {', '.join(set(codes))}")

    if BRANCH_CONDITION in types_found:
        has_throw = any(u.get("has_throw") for u in usage_list if u["type"] == BRANCH_CONDITION)
        if has_throw:
            suggestions.append("빈값/null → Invalid Input 에러 케이스")
        else:
            suggestions.append("값에 따라 다른 코드 경로 → Happy Path 변형 필요")

    if STREAM_FILTER in types_found:
        suggestions.append("stream filter 조건 → 필터 통과/미통과 케이스")

    if EQUALITY_CHECK in types_found:
        suggestions.append("equals 비교 → 일치/불일치 케이스")

    if DB_WHERE in types_found:
        suggestions.append("DB 조회 조건 → 존재/미존재 데이터 케이스")

    if DB_WRITE in types_found:
        suggestions.append("DB 저장/변경 인자 → 저장 결과 검증 케이스")

    if OVERRIDDEN in types_found:
        suggestions.append("⚠️ 입력값이 오버라이드됨")

    return " | ".join(suggestions) if suggestions else "하위 메서드에서 참조됨"


# ─── Helpers ───

def _add_usage(usages: dict, accessor: str, usage: dict):
    accessor = accessor.strip()
    if not accessor:
        return
    if accessor not in usages:
        usages[accessor] = []
    usages[accessor].append(usage)


# DB 호출 메서드명 동사 기반 read/write 판별 (plan-tests _classify_db_call과 동일 기준)
_DB_READ_VERBS = ("find", "select", "get", "retrieve", "search", "query",
                  "count", "list", "exists", "load", "fetch", "read", "check")
_DB_WRITE_VERBS = ("insert", "create", "save", "add", "register", "update",
                   "modify", "merge", "upsert", "delete", "remove", "write",
                   "send", "put")

# 복합 관용구: findAndModify / getOrCreate 처럼 write 동사가 이름 "중간"에 오는 경우.
# And/Or 바로 뒤에 카멜케이스 write 동사가 오고, 동사 뒤가 대문자/숫자/끝이어야 한다
# (AndCreated·AndModified 처럼 동사가 소문자로 이어지는 필드명 표기는 제외).
_COMPOUND_WRITE_IDIOM = re.compile(
    r'(?:And|Or)(?:Insert|Create|Save|Register|Update|Modify|Merge|Upsert|'
    r'Delete|Remove|Write|Put)(?=[A-Z0-9_]|$)')


def _has_compound_write_idiom(meth: str) -> bool:
    """이름 중간의 write 동사(findAndModify, getOrCreate 류) 판별.

    findByModifiedDate / findByStatusAndCreateDate 같은 파생 쿼리는 첫 `By` 이후가
    프로퍼티 절(필드명)이므로, `By` 앞부분만 검사해 write 로 과잉 일반화하지 않는다.
    """
    name = meth or ""
    by_match = re.search(r'By(?=[A-Z0-9_]|$)', name)
    head = name[:by_match.start()] if by_match else name
    return bool(_COMPOUND_WRITE_IDIOM.search(head))


def _classify_db_call_kind(meth: str) -> str:
    """DB 호출 메서드명으로 read(SELECT형)/write(INSERT/UPDATE/DELETE형)를 판별.

    판별 불가하면 read로 간주한다(보수적 — 기존 DB_WHERE 동작 유지).
    """
    method_name = (meth or "").lower()
    for verb in _DB_WRITE_VERBS:
        if method_name.startswith(verb):
            return "write"
    if _has_compound_write_idiom(meth):
        return "write"
    for verb in _DB_READ_VERBS:
        if method_name.startswith(verb):
            return "read"
    return "read"


def _db_result_null_check(parser, body: str, obj: str, meth: str) -> str:
    """DB 조회 결과 변수의 null 검사 "방향"을 감지한다.

    `var existing = orderMapper.findByGiftNo(...)` 뒤에
      - `if (existing != null) { throw ... }` → "throw_if_present" (데이터 존재/중복 시 에러)
      - `if (existing == null) { throw ... }` → "throw_if_absent"  (데이터 미존재 시 에러)
    를 찾아 돌려준다. 두 방향이 모두 있으면 콤마로 연결하고, 검사가 없으면 ""이다.
    이 방향이 없으면 plan-tests가 존재/미존재 케이스를 정반대로 낼 수 있다.
    """
    result_vars = re.findall(
        rf'(\w+)\s*=\s*{re.escape(obj)}\s*\.\s*{re.escape(meth)}\s*\(', body)
    if not result_vars:
        return ""
    try:
        if_conditions = parser.extract_if_conditions(body)
    except Exception:
        return ""
    checks = []
    for cond in if_conditions:
        if not cond.get("has_throw"):
            continue
        text = cond.get("condition_text") or ""
        for var in result_vars:
            v = re.escape(var)
            if re.search(rf'\b{v}\s*!=\s*null\b|\bnull\s*!=\s*{v}\b', text):
                if "throw_if_present" not in checks:
                    checks.append("throw_if_present")
            elif re.search(rf'\b{v}\s*==\s*null\b|\bnull\s*==\s*{v}\b'
                           rf'|(?:isNone|isNull|isEmpty)\(\s*{v}\s*\)', text):
                if "throw_if_absent" not in checks:
                    checks.append("throw_if_absent")
    return ",".join(checks)


def _is_null_check(condition_text: str) -> bool:
    null_patterns = [
        r'isNull\s*\(', r'isNone\s*\(', r'isEmpty\s*\(',
        r'==\s*null', r'!=\s*null', r'null\s*==', r'null\s*!=',
    ]
    return any(re.search(p, condition_text) for p in null_patterns)


def _simplify_accessor(accessor: str) -> str:
    """Extract the last getter field name.
    e.g. 'prodChgApimDTO.getMblProdChgEntrApimDTO().getMrktId()' -> 'mrktId'
    """
    match = re.search(r'\.get(\w+)\(\)$', accessor)
    if match:
        field = match.group(1)
        return field[0].lower() + field[1:] if field else accessor
    match = re.search(r'\.is(\w+)\(\)$', accessor)
    if match:
        return "is" + match.group(1)
    return accessor


def _extract_dto_from_accessor(accessor: str) -> str:
    """Extract the DTO path from accessor.
    e.g. 'prodChgApimDTO.getMblProdChgEntrApimDTO().getMrktId()' -> 'MblProdChgEntrApimDTO'
    """
    # Get all getter calls except the last one
    getters = re.findall(r'\.get(\w+)\(\)', accessor)
    if len(getters) >= 2:
        return getters[-2]  # The DTO that contains the final field
    elif len(getters) == 1:
        # Direct field on root param
        root = accessor.split(".")[0]
        return root
    return accessor.split(".")[0]


def _enrich_param_type_metadata(classified: list, focal_method, java_class, parser, file_path: Path):
    """Enrich classified parameters with Java type info and DDL column length.

    Adds to each param dict:
      - java_type: str | None (e.g. "String", "int", "Date", "Long")
      - ddl_max_length: int | None (from DDL VARCHAR(N) if found)
      - has_format_constraint: bool (true if Date/Number parsing detected in code)
    """
    # --- 1. Extract type info from method parameters and DTO getters ---
    param_type_map = {}
    if focal_method.parameters_with_annotations:
        for p in focal_method.parameters_with_annotations:
            if p.get("name") and p.get("type"):
                param_type_map[p["name"]] = p["type"]
    else:
        for param_str in (focal_method.parameters or []):
            cleaned = re.sub(r'@\w+(\([^)]*\))?\s*', '', param_str).strip()
            tokens = cleaned.split()
            if len(tokens) >= 2:
                param_type_map[tokens[-1]] = tokens[-2]

    # Find project root
    project_root = file_path.parent
    while project_root != project_root.parent:
        if (project_root / "pom.xml").exists() or (project_root / "build.gradle").exists():
            break
        project_root = project_root.parent

    # Scan DTO classes for getter return types
    getter_type_map = {}
    src_root = project_root / "src" / "main" / "java"
    if src_root.exists():
        JDK_TYPES = {
            "String", "Integer", "Long", "Short", "Byte", "Double", "Float",
            "Boolean", "Character", "Object", "BigDecimal", "BigInteger",
            "Date", "LocalDate", "LocalDateTime", "Timestamp",
            "Map", "List", "Set", "HttpServletRequest", "HttpServletResponse",
        }
        dto_names = set()
        for p in classified:
            dto = p.get("dto", "")
            if dto and dto[0].isupper():
                dto_names.add(dto)
            # accessor 루트 변수(예: request.getAmount()의 'request')를
            # 메서드 시그니처의 선언 타입(예: OrderRequest)으로 해석해
            # 해당 DTO 클래스도 getter 타입 스캔 대상에 포함한다
            accessor_root = p.get("accessor", "").split(".")[0]
            root_type = param_type_map.get(accessor_root, "")
            if root_type and root_type[0].isupper() and root_type not in JDK_TYPES:
                dto_names.add(re.sub(r'<.*>', '', root_type))

        for dto_name in dto_names:
            for java_file in src_root.rglob(f"{dto_name}.java"):
                try:
                    dto_source = java_file.read_text(encoding="utf-8")
                    for m in re.finditer(
                            r'public\s+([\w<>\[\]]+)\s+(?:get|is)(\w+)\s*\(\s*\)',
                            dto_source
                    ):
                        ret_type = m.group(1)
                        field = m.group(2)
                        field_name = field[0].lower() + field[1:] if field else ""
                        if field_name:
                            getter_type_map[field_name] = ret_type
                except Exception:
                    continue

    # Detect format-constrained fields from code body
    body = focal_method.body or ""
    format_fields = set()
    date_patterns = [
        r'SimpleDateFormat.*?\.parse\s*\(\s*(\w+)',
        r'LocalDate\.parse\s*\(\s*(\w+)',
        r'LocalDateTime\.parse\s*\(\s*(\w+)',
        r'DateTimeFormatter.*?\.parse\s*\(\s*(\w+)',
        r'DateTimeUtils\.\w+\s*\(\s*(\w+)',
    ]
    for pat in date_patterns:
        for m_d in re.finditer(pat, body):
            format_fields.add(m_d.group(1))

    number_patterns = [
        r'Integer\.parseInt\s*\(\s*(\w+)',
        r'Long\.parseLong\s*\(\s*(\w+)',
        r'Double\.parseDouble\s*\(\s*(\w+)',
        r'Float\.parseFloat\s*\(\s*(\w+)',
        r'NumberUtils\.toInt\s*\(\s*(\w+)',
    ]
    for pat in number_patterns:
        for m_n in re.finditer(pat, body):
            format_fields.add(m_n.group(1))

    # --- 2. Try to load DDL for column length info ---
    ddl_col_lengths = {}
    ddl_paths = []
    refs_dir = project_root / ".bbtg" / "references"
    if refs_dir.exists():
        ddl_paths.extend(refs_dir.glob("*.sql"))
    init_db = project_root / "docker" / "init-db"
    if init_db.exists():
        ddl_paths.extend(init_db.glob("*.sql"))
    db_dir = project_root / "db"
    if db_dir.exists():
        ddl_paths.extend(db_dir.glob("*.sql"))

    for ddl_file in ddl_paths:
        try:
            ddl_text = ddl_file.read_text(encoding="utf-8")
            table_pattern = re.compile(
                r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`"]?(\w+)[`"]?\s*\((.*?)\)\s*(?:ENGINE|;)',
                re.IGNORECASE | re.DOTALL
            )
            for t_match in table_pattern.finditer(ddl_text):
                table_name = t_match.group(1).upper()
                cols_block = t_match.group(2)
                col_pattern = re.compile(
                    r'[`"]?(\w+)[`"]?\s+(?:VAR)?CHAR\s*\(\s*(\d+)\s*\)',
                    re.IGNORECASE
                )
                for c_match in col_pattern.finditer(cols_block):
                    col_name = c_match.group(1).upper()
                    length = int(c_match.group(2))
                    ddl_col_lengths[f"{table_name}.{col_name}"] = length
        except Exception:
            continue

    # --- 3. Apply metadata to classified params ---
    for p in classified:
        name = p["name"]
        accessor = p.get("accessor", "")

        # Determine java_type
        java_type = None
        if name in param_type_map:
            java_type = param_type_map[name]
        elif name in getter_type_map:
            java_type = getter_type_map[name]
        if not java_type and "getParameter" in accessor:
            java_type = "String"
        if not java_type and "getAttribute" in accessor:
            java_type = "String"

        p["java_type"] = java_type

        # Determine DDL max length
        ddl_length = None
        upper_name = name.upper()
        snake_name = re.sub(r'([a-z])([A-Z])', r'\1_\2', name).upper()
        for key, length in ddl_col_lengths.items():
            col_name = key.split(".")[-1]
            if col_name == upper_name or col_name == snake_name:
                ddl_length = length
                break
        if ddl_length is None:
            for r in p.get("reasons", []):
                if r["type"] in ("DB_WHERE", "DB_WRITE"):
                    for key, length in ddl_col_lengths.items():
                        col_name = key.split(".")[-1]
                        if col_name == upper_name or col_name == snake_name:
                            ddl_length = length
                            break
                    if ddl_length:
                        break

        p["ddl_max_length"] = ddl_length

        # Determine format constraint
        has_format = name in format_fields
        if java_type in ("Date", "LocalDate", "LocalDateTime", "Timestamp"):
            has_format = True
        if java_type in ("int", "Integer", "long", "Long", "double", "Double",
                         "float", "Float", "BigDecimal"):
            has_format = True

        p["has_format_constraint"] = has_format


def _extract_error_code_from_text(text: str) -> str:
    match = re.search(r'"(nucm\.err\.\d+)"', text)
    if match:
        return match.group(1)
    # throw new XxxException("3010") 같이 예외 생성자에 문자열 코드가 직접 오는 경우
    match = re.search(r'(?:Exception|Error)\s*\(\s*"([\w.\-]{1,30})"', text)
    if match:
        return match.group(1)
    return ""


if __name__ == "__main__":
    main()
