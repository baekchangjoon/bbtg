#!/usr/bin/env python3
"""
plan-tests: collect-key-params + collect-test-scenarios 출력을 합쳐서
필수 테스트 케이스 매핑 산출물을 자동 생성한다.

Usage:
    python3 cli.py --file <SERVICE_FILE> --method <METHOD_NAME> [--output <OUTPUT_DIR>]

산출물: .bbtg/artifacts/test-plan/{ClassName}_{MethodName}.md
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from datetime import datetime

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import build_cli, forms  # noqa: E402  (4d R-12·P-11: --layout 은 build_cli 하나)
from common_lib.build_adapters.base import has_legacy_build_marker  # noqa: E402


def run_skill(skill_name: str, args: list) -> dict:
    """Run a sub-skill and return parsed JSON output.

    Looks for the skill in two locations:
    1. lib/ subdirectory (for bundled sub-skills: collect-key-params, collect-test-scenarios)
    2. Sibling directory (for other skills in skills/)
    """
    # Try lib/ first (bundled sub-skills)
    lib_dir = Path(__file__).parent / "lib" / skill_name
    lib_main = lib_dir / "cli.py"
    if lib_main.exists():
        main_py = lib_main
    else:
        # Check for scripts/ pattern (collect-test-scenarios)
        lib_script = lib_dir / "scripts" / "collect_scenarios.py"
        if lib_script.exists():
            main_py = lib_script
        else:
            # Fallback: sibling directory
            skill_dir = Path(__file__).parent.parent / skill_name
            main_py = skill_dir / "cli.py"

    if not main_py.exists():
        print(f"[WARN] Skill not found: {main_py}", file=sys.stderr)
        return {}

    env = os.environ.copy()
    # Ensure common_lib is importable
    env["PYTHONPATH"] = str(Path(__file__).parent.parent) + ":" + env.get("PYTHONPATH", "")

    cmd = [sys.executable, str(main_py)] + args
    result = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)
    if result.returncode != 0:
        print(f"[WARN] {skill_name} failed: {result.stderr[:500]}", file=sys.stderr)
        return {}
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        # Some skills output multiple JSON blocks or extra text.
        # Try to extract the first valid JSON object.
        import re
        for m in re.finditer(r'\{[\s\S]*?\n\}', result.stdout):
            try:
                return json.loads(m.group())
            except json.JSONDecodeError:
                continue
        print(f"[WARN] {skill_name} returned non-JSON output", file=sys.stderr)
        return {}


def extract_branch_values(detail: str) -> list:
    """Parse a BRANCH_CONDITION or EQUALITY_CHECK detail string to extract
    the comparison values that define distinct code paths.

    Examples:
        'MblEncnStusCd.C.getCode().equals(mblEncnStusCd)' → ['C']
        'MblSvcCd.MOBILE.getCode().equals(svcCd) || MblSvcCd.M2M.getCode().equals(svcCd)' → ['MOBILE', 'M2M']
        'BLANK.equals(svcCd)' → ['BLANK']
        'CstYn.CST_Y.getCode().equals(rsvSrchMode)' → ['CST_Y']
        'ProdKdCd.P.getCode().equals(rsvSrchType)' → ['P']
        'NullUtil.isNone(entrId)' → ['null/empty']
        'StringUtil.isEmpty(x)' → ['null/empty']
    """
    import re
    values = []

    # Pattern: EnumClass.VALUE.getCode().equals(param)
    for m in re.finditer(r'(\w+)\.(\w+)\.getCode\(\)\.equals\(', detail):
        values.append(m.group(2))

    # Pattern: CONSTANT.equals(param)
    for m in re.finditer(r'(\b[A-Z_]+)\b\.equals\(', detail):
        val = m.group(1)
        if val not in ('NullUtil', 'StringUtil', 'ObjectUtils'):
            values.append(val)

    # Pattern: param.equals(EnumClass.VALUE.getCode())
    for m in re.finditer(r'\.equals\(\s*(\w+)\.(\w+)\.getCode\(\)', detail):
        values.append(m.group(2))

    # Null check patterns
    if re.search(r'(NullUtil\.isNone|StringUtil\.isEmpty|ObjectUtils\.isEmpty)\(', detail):
        values.append('null/empty')

    # Plain null/empty checks: 'x == null', 'x.isEmpty()', 'x.isBlank()'
    if re.search(r'==\s*null|\.isEmpty\(\)|\.isBlank\(\)', detail):
        values.append('null/empty')

    # Pattern: "literal".equals(param)
    for m in re.finditer(r'"([^"]+)"\.equals\(', detail):
        values.append(m.group(1))

    return list(dict.fromkeys(values))  # dedupe preserving order


DB_READ_VERBS = ("find", "select", "get", "retrieve", "search", "query",
                 "count", "list", "exists", "load", "fetch", "read", "check")
DB_WRITE_VERBS = ("insert", "create", "save", "add", "register", "update",
                  "modify", "merge", "upsert", "delete", "remove", "write",
                  "send", "put")

# 복합 관용구: findAndModify / getOrCreate 처럼 write 동사가 이름 "중간"에 오는 경우
# (collect-key-params _has_compound_write_idiom 과 동일 기준).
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


def _extract_db_call_name(detail: str) -> str:
    """DB_WHERE reason detail에서 호출 표기를 추출. 'orderMapper.insertOrder(...)' → 'orderMapper.insertOrder'"""
    m = re.search(r'(\w+)\.(\w+)\s*\(', detail)
    if m:
        return f"{m.group(1)}.{m.group(2)}"
    return detail.strip() or "unknown"


def _classify_db_call(detail: str) -> str:
    """DB_WHERE reason detail의 호출 메서드명으로 read(SELECT형)/write(INSERT형)를 판별.

    예: 'orderMapper.findByGiftNo(...)' → read
        'orderMapper.insertOrder(...)' / 'orderService.createOrder(...)' → write
    판별 불가하면 read로 간주(기존 동작 유지).
    """
    m = re.search(r'\w+\.(\w+)\s*\(', detail)
    original_name = m.group(1) if m else detail
    method_name = original_name.lower()
    for verb in DB_WRITE_VERBS:
        if method_name.startswith(verb):
            return "write"
    if _has_compound_write_idiom(original_name):
        return "write"
    for verb in DB_READ_VERBS:
        if method_name.startswith(verb):
            return "read"
    return "read"


def build_required_test_cases(params: list, scenarios: dict) -> list:
    """From collect-key-params output, generate required test case entries.

    Each RED parameter with BRANCH_CONDITION/EQUALITY_CHECK generates
    one test case per distinct branch value.
    """
    test_cases = []
    seen_keys = set()

    for param in params:
        if param.get("impact") != "RED":
            continue
        if param.get("via_internal_transform"):
            continue

        name = param["name"]
        reasons = param.get("reasons", [])

        # --- Invalid Input: null/empty checks with ERROR_TRIGGER ---
        has_null_check = any(
            r["type"] == "BRANCH_CONDITION" and "null/empty" in extract_branch_values(r.get("detail", ""))
            for r in reasons
        )
        has_error_trigger = any(r["type"] == "ERROR_TRIGGER" for r in reasons)

        if has_null_check and has_error_trigger:
            key = f"invalidInput_{name}_null"
            if key not in seen_keys:
                seen_keys.add(key)
                # Find the error message from scenarios if available
                error_msg = _find_error_message(name, scenarios)
                test_cases.append({
                    "id": f"invalidInput_missing_{name}",
                    "prefix": "invalidInput",
                    "param": name,
                    "condition": f"{name} = null/empty",
                    "branch_value": "null/empty",
                    "expected": error_msg or f"BizException for missing {name}",
                    "source": "collect-key-params (BRANCH_CONDITION + ERROR_TRIGGER)",
                })

        # --- Happy Path/Error Path: distinct branch values ---
        branch_reasons = [r for r in reasons if r["type"] in ("BRANCH_CONDITION", "EQUALITY_CHECK")]
        all_values = []
        for r in branch_reasons:
            vals = extract_branch_values(r.get("detail", ""))
            all_values.extend(vals)

        # Dedupe and remove null/empty (already handled as Invalid Input)
        distinct_values = list(dict.fromkeys(v for v in all_values if v != "null/empty"))

        for val in distinct_values:
            key = f"happyPath_{name}_{val}"
            if key not in seen_keys:
                seen_keys.add(key)
                test_cases.append({
                    "id": f"happyPath_{name}_{val}",
                    "prefix": "happyPath",
                    "param": name,
                    "condition": f"{name} = {val}",
                    "branch_value": val,
                    "expected": f"분기 진입: {name}={val} 경로",
                    "source": "collect-key-params (BRANCH_CONDITION/EQUALITY_CHECK)",
                })

        # --- Also check for "else" / complement branch ---
        # If there are specific values, the "else" branch (none of those values) is also a path
        if len(distinct_values) >= 2:
            key = f"happyPath_{name}_else"
            if key not in seen_keys:
                seen_keys.add(key)
                test_cases.append({
                    "id": f"happyPath_{name}_other",
                    "prefix": "happyPath",
                    "param": name,
                    "condition": f"{name} ≠ {', '.join(distinct_values)}",
                    "branch_value": "other",
                    "expected": f"else 분기 경로 ({name}이 {', '.join(distinct_values)} 어디에도 해당하지 않을 때)",
                    "source": "collect-key-params (complement branch)",
                })

        # --- DB_WHERE: existence/non-existence ---
        # noData 케이스는 조회형(SELECT) DB 사용에만 유효하다.
        # INSERT/생성형 호출(insertOrder, createXxx, save 등)만 있는 파라미터에
        # "데이터 없음" 케이스를 만드는 것은 부적합하므로 제외한다.
        db_reasons = [r for r in reasons if r["type"] == "DB_WHERE"]
        read_db_reasons = [r for r in db_reasons
                           if _classify_db_call(r.get("detail", "")) == "read"]
        if read_db_reasons and not has_null_check:
            # 조회 결과 null 검사의 "방향" (collect-key-params result_check):
            #   throw_if_present → 데이터가 이미 존재(중복)할 때 예외 (happy = 미존재)
            #   throw_if_absent  → 데이터가 없을 때 예외 (happy = 존재)
            # 방향을 무시하고 noData만 내면 존재 검사 분기(existing != null → throw)의
            # 케이스가 정반대로 나온다.
            result_checks = set()
            for r in read_db_reasons:
                for rc in r.get("result_check", "").split(","):
                    if rc:
                        result_checks.add(rc)
            read_calls = ", ".join(sorted({
                _extract_db_call_name(r.get("detail", "")) for r in read_db_reasons
            }))

            if "throw_if_present" in result_checks:
                key = f"errorPath_{name}_duplicate"
                if key not in seen_keys:
                    seen_keys.add(key)
                    test_cases.append({
                        "id": f"errorPath_{name}_duplicate",
                        "prefix": "errorPath",
                        "param": name,
                        "condition": f"DB에 {name} 조건에 맞는 데이터가 이미 존재 ({read_calls})",
                        "branch_value": "duplicate_data",
                        "expected": "데이터 존재(중복) 시 예외 — Happy Path는 미존재 상태에서 진행",
                        "source": "collect-key-params (DB_WHERE, result_check=throw_if_present)",
                    })

            # noData 케이스는 미존재가 실제로 에러 경로일 때(throw_if_absent),
            # 또는 방향 정보가 없을 때(기존 폴백)만 낸다.
            if "throw_if_absent" in result_checks or not result_checks:
                key = f"errorPath_{name}_no_data"
                if key not in seen_keys:
                    seen_keys.add(key)
                    if "throw_if_absent" in result_checks:
                        expected = "데이터 미존재 시 예외 — Happy Path는 존재 상태에서 진행"
                        source = "collect-key-params (DB_WHERE, result_check=throw_if_absent)"
                    else:
                        expected = "데이터 미존재 시 예외 또는 빈 응답"
                        source = "collect-key-params (DB_WHERE)"
                    test_cases.append({
                        "id": f"errorPath_{name}_noData",
                        "prefix": "errorPath",
                        "param": name,
                        "condition": f"DB에 {name} 조건에 맞는 데이터 없음 ({read_calls})",
                        "branch_value": "no_data",
                        "expected": expected,
                        "source": source,
                    })

        # --- STREAM_FILTER ---
        filter_reasons = [r for r in reasons if r["type"] == "STREAM_FILTER"]
        if filter_reasons:
            key = f"errorPath_{name}_filter_miss"
            if key not in seen_keys:
                seen_keys.add(key)
                test_cases.append({
                    "id": f"errorPath_{name}_filterMiss",
                    "prefix": "errorPath",
                    "param": name,
                    "condition": f"stream filter에서 {name} 조건 미통과",
                    "branch_value": "filter_miss",
                    "expected": "필터 미통과 시 빈 결과 또는 예외",
                    "source": "collect-key-params (STREAM_FILTER)",
                })

    return test_cases


# ---------------------------------------------------------------------------
# S5: DTO Bean Validation 제약 → Invalid Input 케이스
#
# @NotNull/@NotBlank/@Size/@Min 등은 컨트롤러 진입 시점에 거부되는 **관측 가능한 계약**이다.
# 정적 taint 분석(collect-key-params)은 이 제약을 보지 못하므로 별도로 수집한다.
# ---------------------------------------------------------------------------

_JDK_TYPES = {
    "String", "Integer", "Long", "Short", "Byte", "Double", "Float", "Boolean",
    "Character", "Object", "BigDecimal", "BigInteger", "Number",
    "int", "long", "short", "byte", "double", "float", "boolean", "char", "void",
    "List", "Map", "Set", "Collection", "Optional", "Date", "LocalDate",
    "LocalDateTime", "Instant", "UUID", "MultipartFile", "HttpServletRequest",
    "HttpServletResponse", "Model", "ModelMap", "BindingResult", "Principal",
}

# 어노테이션 → (변조 설명, 변조값 표현, 접미사)
_CONSTRAINT_RULES = {
    "NotNull": [("필드 자체를 생략(null)", "null", "null")],
    "NotEmpty": [("빈 값 전송", '""', "empty")],
    "NotBlank": [("공백만 전송", '"   "', "blank")],
    "Email": [("이메일 형식 위반", '"not-an-email"', "badEmail")],
    "Positive": [("0 또는 음수 전송", "0", "nonPositive")],
    "PositiveOrZero": [("음수 전송", "-1", "negative")],
    "Negative": [("0 또는 양수 전송", "0", "nonNegative")],
    "NegativeOrZero": [("양수 전송", "1", "positive")],
    "AssertTrue": [("false 전송", "false", "false")],
    "AssertFalse": [("true 전송", "true", "true")],
    "Past": [("미래 날짜 전송", "(오늘+1일)", "future")],
    "PastOrPresent": [("미래 날짜 전송", "(오늘+1일)", "future")],
    "Future": [("과거 날짜 전송", "(오늘-1일)", "past")],
    "FutureOrPresent": [("과거 날짜 전송", "(오늘-1일)", "past")],
}

_CONSTRAINT_ANNOTATIONS = set(_CONSTRAINT_RULES) | {
    "Size", "Min", "Max", "DecimalMin", "DecimalMax", "Pattern", "Digits", "Length",
}


def _annotation_attr(args: str, key: str) -> str:
    """어노테이션 인자 문자열에서 key=value 추출. key가 없고 값이 하나면 그 값."""
    if not args:
        return ""
    m = re.search(rf'\b{key}\s*=\s*"([^"]*)"', args)
    if m:
        return m.group(1)
    m = re.search(rf'\b{key}\s*=\s*([^,)\s]+)', args)
    if m:
        return m.group(1).strip()
    if "=" not in args:
        return args.strip().strip('"')
    return ""


def _find_project_root(start_path: str) -> Path:
    p = Path(start_path).resolve()
    if p.is_file():
        p = p.parent
    while p != p.parent:
        if (p / "pom.xml").exists() or (p / "build.gradle").exists() \
                or (p / "build.gradle.kts").exists():
            return p
        p = p.parent
    return Path(start_path).resolve().parent


_ACTIVE_LAYOUT = None          # main() 이 --layout / runtime.json(R-12)으로 채운다. None 이면 지금 동작(src/main/java 하나).
_UNSET = object()


def _src_roots(project_root, layout=_UNSET) -> list:
    """프로덕션 소스 루트 목록 — plan-tests 의 모든 소스 루트 탐색이 이 함수 하나를 거친다 (4d).
    레이아웃이 없으면 [project_root/src/main/java], 있으면 모든 모듈의 source_roots (모듈 루트 기준)."""
    if layout is _UNSET:
        layout = _ACTIVE_LAYOUT
    if layout is None:
        return [Path(project_root) / "src" / "main" / "java"]
    return [module.root(layout.root) / relative for module in layout.modules for relative in module.source_roots]


def _existing_roots(project_root) -> list:
    return [root for root in _src_roots(project_root) if root.exists()]


def _as_roots(src_root) -> list:
    return [Path(src_root)] if isinstance(src_root, (str, Path)) else [Path(r) for r in src_root]


def _find_class_file(class_name: str, src_root) -> Path:
    for root in _as_roots(src_root):
        if not root.exists():
            continue
        for f in root.rglob(f"{class_name}.java"):
            return f
    return None


_ANNOTATION_RE = re.compile(r"@(\w+)\s*(\(([^)]*)\))?")


def _split_top_level(text: str) -> list:
    """괄호/제네릭/문자열 안의 쉼표를 무시하고 최상위 쉼표로 자른다."""
    parts, buf = [], []
    depth = angle = 0
    in_str = in_char = False
    for ch in text:
        if in_str:
            buf.append(ch)
            if ch == '"':
                in_str = False
            continue
        if in_char:
            buf.append(ch)
            if ch == "'":
                in_char = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "'":
            in_char = True
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif ch == "<":
            angle += 1
        elif ch == ">":
            angle = max(0, angle - 1)
        if ch == "," and depth == 0 and angle == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    if "".join(buf).strip():
        parts.append("".join(buf))
    return [p for p in parts if p.strip()]


def _record_header_params(source: str, target_class: str) -> str:
    """`record Foo(...)` 헤더의 컴포넌트 선언부를 통째로 돌려준다 (없으면 "")."""
    m = re.search(rf"\brecord\s+{re.escape(target_class)}\s*\(", source)
    if not m:
        return ""
    start = m.end() - 1          # '(' 위치
    depth = 0
    for i in range(start, len(source)):
        ch = source[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return source[start + 1:i]
    return ""


def _parse_record_constraints(source: str, target_class: str) -> list:
    """Java record 컴포넌트의 Bean Validation 제약을 추출 (D2).

    record DTO는 필드 선언(`private String x;`)이 없고 헤더의 컴포넌트 목록
    (`record Req(@NotBlank String userId, @NotNull @Min(1) Integer score)`)이 계약이다.
    접근제어자 기반 필드 정규식만으로는 제약이 0건으로 잡혀 invalidInput 계획이 통째로 빈다.

    Returns: [{"field","type","annotation","args"[,"nested_type"]}]
    """
    header = _record_header_params(source, target_class)
    if not header.strip():
        return []

    constraints = []
    for comp in _split_top_level(header):
        comp = comp.strip()
        if not comp:
            continue
        anns = [(m.group(1), m.group(3) or "") for m in _ANNOTATION_RE.finditer(comp)]
        rest = _ANNOTATION_RE.sub(" ", comp).strip()
        rest = re.sub(r"\bfinal\b", " ", rest).strip()
        tokens = rest.split()
        if len(tokens) < 2:
            continue
        comp_name = tokens[-1]
        comp_type = " ".join(tokens[:-1]).replace("...", "[]")
        if not comp_name.isidentifier():
            continue

        nested_marked = any(a == "Valid" for a, _ in anns)
        for ann, args in anns:
            if ann in _CONSTRAINT_ANNOTATIONS:
                constraints.append({
                    "field": comp_name,
                    "type": comp_type,
                    "annotation": ann,
                    "args": args,
                })
        if nested_marked:
            base_type = comp_type.split("<")[0].replace("[]", "").strip()
            inner = re.search(r"<\s*([\w.]+)\s*>", comp_type)
            nested_type = (inner.group(1).split(".")[-1] if inner
                           else base_type.split(".")[-1])
            if nested_type and nested_type not in _JDK_TYPES:
                constraints.append({
                    "field": comp_name,
                    "type": comp_type,
                    "annotation": "Valid",
                    "args": "",
                    "nested_type": nested_type,
                })
    return constraints


def _parse_validation_constraints(java_file: Path, target_class: str = None) -> list:
    """DTO 소스에서 필드별 Bean Validation 제약을 추출.

    **중첩 클래스 경계를 추적한다.** 중괄호 depth를 세어 대상 클래스(=파일의 최상위 타입)의
    본문에 있는 필드만 수집한다. static 중첩 클래스(`public static class Inner { ... }`)의
    필드를 바깥 DTO의 필드로 오수집하면, 존재하지 않는 요청 필드에 대한 케이스가 만들어진다.

    **record DTO도 지원한다** (D2) — 컴포넌트 목록은 필드 선언이 아니므로 별도로 파싱한다.

    Returns: [{"field","type","annotation","args","nested_type"}]
    """
    try:
        source = java_file.read_text(encoding="utf-8")
    except OSError:
        return []

    target_class = target_class or java_file.stem
    constraints = _parse_record_constraints(source, target_class)
    pending = []            # [(annotation, args)]
    nested_marked = False
    depth = 0
    body_depth = None       # 대상 클래스 본문의 depth
    type_decl = re.compile(r"\b(?:class|interface|enum|record)\s+(\w+)")
    field_decl = re.compile(
        r"\b(?:private|protected|public)\s+"
        r"((?:\w+\.)*\w+(?:<[^>]*>)?(?:\[\])?)\s+(\w+)\s*[;=]")

    for raw in source.split("\n"):
        line = raw.strip()
        opens = line.count("{")
        closes = line.count("}")

        if not line or line.startswith("//") or line.startswith("*"):
            depth += opens - closes
            continue

        decl = type_decl.search(line)
        if decl:
            if body_depth is None and decl.group(1) == target_class:
                body_depth = depth + 1          # 대상 클래스 본문 진입
            # 중첩 타입이든 대상 타입이든, 선언 라인 자체에서는 필드를 수집하지 않는다
            depth += opens - closes
            pending = []
            nested_marked = False
            continue

        # 필드는 대상 클래스 본문 depth에서만 수집한다 (중첩 클래스 본문은 depth가 더 깊다)
        at_field_level = body_depth is not None and depth == body_depth

        if at_field_level:
            for m in re.finditer(r"@(\w+)\s*(\(([^)]*)\))?", line):
                ann, args = m.group(1), (m.group(3) or "")
                if ann == "Valid":
                    nested_marked = True
                elif ann in _CONSTRAINT_ANNOTATIONS:
                    pending.append((ann, args))

            fm = field_decl.search(line)
            if fm:
                field_type, field_name = fm.group(1), fm.group(2)
                base_type = field_type.split("<")[0].replace("[]", "")
                inner = re.search(r"<\s*([\w.]+)\s*>", field_type)
                nested_type = ""
                if nested_marked:
                    nested_type = (inner.group(1).split(".")[-1] if inner
                                   else base_type.split(".")[-1])
                for ann, args in pending:
                    constraints.append({
                        "field": field_name,
                        "type": field_type,
                        "annotation": ann,
                        "args": args,
                    })
                if nested_type and nested_type not in _JDK_TYPES:
                    constraints.append({
                        "field": field_name,
                        "type": field_type,
                        "annotation": "Valid",
                        "args": "",
                        "nested_type": nested_type,
                    })
                pending = []
                nested_marked = False
            elif re.match(r".*\b\w+\s+\w+\s*\(", line) and pending:
                # getter/메서드 선언을 만나면 보류 중인 어노테이션은 버린다
                pending = []
                nested_marked = False

        depth += opens - closes

    return constraints



def _constraint_cases(c: dict) -> list:
    """제약 1건 → (rule 표기, 변조 설명, 변조값, id 접미사) 목록.

    한 케이스에는 위반을 정확히 하나만 주입한다 (단축평가로 첫 조건만 검증되는 문제 방지).
    """
    ann, args = c["annotation"], c["args"]
    rule = f"@{ann}" + (f"({args})" if args else "")
    out = []

    if ann in _CONSTRAINT_RULES:
        for desc, value, suffix in _CONSTRAINT_RULES[ann]:
            out.append((rule, desc, value, suffix))
        return out

    if ann in ("Size", "Length"):
        min_v, max_v = _annotation_attr(args, "min"), _annotation_attr(args, "max")
        if max_v and max_v.isdigit():
            out.append((rule, f"최대 길이 초과({int(max_v) + 1}자)",
                        f'"A" x {int(max_v) + 1}', "tooLong"))
        if min_v and min_v.isdigit() and int(min_v) > 0:
            out.append((rule, f"최소 길이 미만({int(min_v) - 1}자)",
                        f'"A" x {int(min_v) - 1}', "tooShort"))
        return out

    if ann in ("Min", "DecimalMin"):
        v = _annotation_attr(args, "value")
        if v:
            out.append((rule, f"최소값 미만 전송", f"{v} 미만", "belowMin"))
        return out

    if ann in ("Max", "DecimalMax"):
        v = _annotation_attr(args, "value")
        if v:
            out.append((rule, f"최대값 초과 전송", f"{v} 초과", "aboveMax"))
        return out

    if ann == "Pattern":
        regexp = _annotation_attr(args, "regexp")
        out.append((rule, f"정규식 위반 (regexp={regexp or '?'})",
                    '"___INVALID___"', "badPattern"))
        return out

    if ann == "Digits":
        integer = _annotation_attr(args, "integer")
        out.append((rule, f"정수부 자릿수 초과(integer={integer or '?'})",
                    "자릿수 초과 값", "tooManyDigits"))
        return out

    return out


def _method_parameter_types(file_path: str, method_name: str) -> dict:
    """대상 메서드 시그니처에서 {변수명: 타입} 추출."""
    try:
        source = Path(file_path).read_text(encoding="utf-8")
    except OSError:
        return {}
    result = {}
    for m in re.finditer(rf'\b{re.escape(method_name)}\s*\(([^)]*)\)', source):
        for part in m.group(1).split(","):
            part = part.strip()
            if not part:
                continue
            part = re.sub(r'@\w+(\([^)]*\))?\s*', '', part).strip()
            tokens = part.split()
            if len(tokens) >= 2:
                result[tokens[-1]] = tokens[-2]
    return result


def _method_body(source: str, start: int) -> str:
    """start(여는 중괄호 이후 인덱스)부터 중괄호를 매칭해 메서드 본문을 잘라낸다."""
    depth = 0
    for i in range(start, len(source)):
        if source[i] == "{":
            depth += 1
        elif source[i] == "}":
            depth -= 1
            if depth == 0:
                return source[start:i]
    return source[start:]


def _validation_enforced(src_root, dto_types: set, service_method: str) -> str:
    """이 **엔드포인트**에서 DTO 제약이 실제로 강제되는지 판별.

    프로젝트 전역에서 `@Valid`를 찾으면, 같은 DTO가 다른 엔드포인트에서만 검증될 때도
    "강제됨"으로 잘못 보고해 필요한 경고를 숨긴다. 그래서 **대상 서비스 메서드를 호출하는
    핸들러 메서드**를 찾아, 그 핸들러의 파라미터에 @Valid/@Validated가 있는지만 본다.

    Returns: "enforced" | "not_enforced" | "unknown"(핸들러를 찾지 못함)
    """
    roots = [r for r in _as_roots(src_root) if r.exists()]
    if not roots:
        return "unknown"

    handler_found = False
    method_sig = re.compile(r'\b(\w+)\s*\(([^)]*)\)\s*(?:throws\s+[\w,\s.]+)?\{')

    for ctrl in (c for root in roots for c in root.rglob("*Controller.java")):
        try:
            src = ctrl.read_text(encoding="utf-8")
        except OSError:
            continue
        if service_method not in src:
            continue
        for m in method_sig.finditer(src):
            params = m.group(2)
            if not any(re.search(rf'\b{re.escape(d)}\b', params) for d in dto_types):
                continue
            brace = src.find("{", m.end() - 1)
            body = _method_body(src, brace)
            if not re.search(rf'\.\s*{re.escape(service_method)}\s*\(', body):
                continue
            handler_found = True
            if re.search(r'@(?:Valid|Validated)\b', params):
                return "enforced"

    return "not_enforced" if handler_found else "unknown"


def collect_bean_validation_cases(file_path: str, method_name: str,
                                  params: list) -> tuple:
    """DTO Bean Validation 제약에서 Invalid Input 케이스를 생성한다 (S5).

    Returns: (test_cases, warnings)
    """
    project_root = _find_project_root(file_path)
    src_root = _src_roots(project_root)

    # 1. 후보 DTO 타입 수집 — 메서드 시그니처 + collect-key-params의 dto 변수명
    sig_types = _method_parameter_types(file_path, method_name)
    dto_vars = {p.get("dto") for p in params if p.get("dto")}

    named, all_dto_types = set(), set()
    for var, typ in sig_types.items():
        base = typ.split("<")[0].replace("[]", "").split(".")[-1]
        if base in _JDK_TYPES or not base[:1].isupper():
            continue
        all_dto_types.add(base)
        if var in dto_vars:
            named.add(base)
    # collect-key-params가 지목한 DTO 변수를 우선하되, 매칭이 없으면 시그니처의 DTO 전체를 본다
    candidates = named or all_dto_types

    # 2. 각 DTO의 제약 수집 (중첩 @Valid는 1단계 더 추적)
    all_constraints = []
    visited = set()
    queue = [(c, "") for c in sorted(candidates)]
    while queue:
        cls, prefix = queue.pop(0)
        if cls in visited or cls in _JDK_TYPES:
            continue
        visited.add(cls)
        f = _find_class_file(cls, src_root)
        if not f:
            continue
        for c in _parse_validation_constraints(f):
            if c["annotation"] == "Valid":
                nested = c.get("nested_type")
                if nested and nested not in visited:
                    queue.append((nested, f"{prefix}{c['field']}."))
                continue
            c = dict(c)
            c["owner"] = cls
            c["path"] = f"{prefix}{c['field']}"
            all_constraints.append(c)

    if not all_constraints:
        return [], []

    # 3. 제약 → 테스트 케이스 (위반 1건당 1케이스)
    test_cases = []
    seen = set()
    for c in all_constraints:
        for rule, desc, value, suffix in _constraint_cases(c):
            case_id = f"invalidInput_{c['path'].replace('.', '_')}_{suffix}"
            if case_id in seen:
                continue
            seen.add(case_id)
            test_cases.append({
                "id": case_id,
                "prefix": "invalidInput",
                "param": c["path"],
                "condition": f"{c['path']} = {value} ({desc})",
                "branch_value": suffix,
                "case_rule": rule,
                "expected": "Bean Validation 거부 — 실제 상태코드/에러 본문은 실측 후 확정",
                "source": f"bean-validation ({c['owner']}.{c['field']} {rule})",
            })

    enforcement = _validation_enforced(src_root, visited, method_name)
    messages = {
        "enforced": (
            f"이 엔드포인트의 핸들러에서 DTO 제약 {len(all_constraints)}건이 "
            f"@Valid/@Validated로 강제됩니다. 실패 응답 본문이 프레임워크 기본 ProblemDetail이면 "
            f"SUT의 커스텀 예외 핸들러가 동작하지 않는 것일 수 있으니, 기본값을 계약으로 "
            f"고정하기 전에 확인하세요."),
        "not_enforced": (
            f"DTO에 제약 {len(all_constraints)}건이 선언되어 있으나, **이 엔드포인트의 핸들러** "
            f"파라미터에는 @Valid/@Validated가 없습니다(다른 엔드포인트에 있어도 이 API에는 "
            f"적용되지 않습니다). 제약이 강제되지 않을 가능성이 높으므로 각 케이스의 기대 응답을 "
            f"반드시 실측하고, 그대로 통과해 버린다면 SUT 결함으로 보고하세요."),
        "unknown": (
            f"DTO 제약 {len(all_constraints)}건을 찾았으나, 이 서비스 메서드를 호출하는 핸들러를 "
            f"특정하지 못해 @Valid 적용 여부를 확인할 수 없습니다. 컨트롤러에서 직접 확인한 뒤 "
            f"기대 응답을 실측하세요."),
    }
    warnings = [{
        "category": "Bean Validation",
        "message": messages[enforcement],
        "source_skill": "plan-tests (bean-validation)",
    }]

    return test_cases, warnings


def _find_error_message(param_name: str, scenarios: dict) -> str:
    """Try to find the error message for a missing param from collect-test-scenarios output."""
    if not scenarios:
        return ""
    exception_paths = scenarios.get("test_scenarios", {}).get("exception_paths", [])
    for ep in exception_paths:
        cond = ep.get("condition", "")
        if param_name.lower() in cond.lower() and (
                "isNone" in cond or "isEmpty" in cond
                or "isBlank" in cond or "== null" in cond):
            exc = ep.get("exception", "")
            code = ep.get("error_code", "")
            if exc:
                return f"{exc} code={code}" if code else exc
            return f"BizException code={code}" if code else "BizException"
    return ""


def _normalize_condition(cond: str) -> set:
    """Extract normalized parameter names from a condition string for dedup matching.

    Maps patterns like:
      'NullUtil.isNone(entrId)' → {'entrId_null'}
      'StringUtil.isEmpty(svcCd)' → {'svcCd_null'}
      'MblSvcCd.MOBILE.getCode().equals(svcCd)' → {'svcCd_MOBILE'}
      'BLANK.equals(svcCd)' → {'svcCd_BLANK'}
      'MblEncnStusCd.C.getCode().equals(mblEncnStusCd)' → {'mblEncnStusCd_C'}
    """
    import re
    tokens = set()

    # Null check: NullUtil.isNone(X), StringUtil.isEmpty(X), ObjectUtils.isEmpty(X)
    for m in re.finditer(r'(?:NullUtil\.isNone|StringUtil\.isEmpty|ObjectUtils\.isEmpty)\((\w+)\)', cond):
        tokens.add(f"{m.group(1)}_null")

    # Plain null/empty checks: 'x == null', 'x.isEmpty()', 'x.isBlank()'
    for m in re.finditer(r'(\w+)\s*==\s*null', cond):
        tokens.add(f"{m.group(1)}_null")
    for m in re.finditer(r'(\w+)\.(?:isEmpty|isBlank)\(\)', cond):
        tokens.add(f"{m.group(1)}_null")

    # Getter-chain null/empty checks:
    # 'dto.getFieldX() == null', 'dto.getFieldX().isEmpty()' → fieldX_null
    for m in re.finditer(r'get(\w+)\(\)\s*==\s*null', cond):
        field = m.group(1)
        tokens.add(f"{field[0].lower()}{field[1:]}_null")
    for m in re.finditer(r'get(\w+)\(\)\.(?:isEmpty|isBlank)\(\)', cond):
        field = m.group(1)
        tokens.add(f"{field[0].lower()}{field[1:]}_null")

    # Enum.VALUE.getCode().equals(param)
    for m in re.finditer(r'(\w+)\.(\w+)\.getCode\(\)\.equals\((\w+)\)', cond):
        tokens.add(f"{m.group(3)}_{m.group(2)}")

    # CONSTANT.equals(param)
    for m in re.finditer(r'(\b[A-Z_]+)\b\.equals\((\w+)\)', cond):
        val = m.group(1)
        if val not in ('NullUtil', 'StringUtil', 'ObjectUtils'):
            tokens.add(f"{m.group(2)}_{val}")

    return tokens


def _is_covered_by_existing(cond: str, existing_cases: list) -> bool:
    """Check if a scenario condition is already covered by existing test cases.

    Uses normalized token matching: if ALL tokens from the new condition
    are already present in some existing case, it's a duplicate.
    """
    new_tokens = _normalize_condition(cond)
    if not new_tokens:
        # Can't normalize → fall back to substring matching
        for tc in existing_cases:
            existing_cond = tc.get("condition", "")
            # Check if the param name appears in existing condition
            for part in cond.split(" && "):
                part = part.strip()
                if len(part) > 5 and part in existing_cond:
                    return True
        return False

    # Check if every token is covered by some existing case
    existing_tokens = set()
    for tc in existing_cases:
        existing_tokens.update(_normalize_condition(tc.get("condition", "")))
        # Also add tokens from the structured fields
        param = tc.get("param", "")
        bval = tc.get("branch_value", "")
        if param and bval:
            if bval == "null/empty":
                existing_tokens.add(f"{param}_null")
            elif bval not in ("other", "no_data", "duplicate_data", "filter_miss", "business_branch"):
                existing_tokens.add(f"{param}_{bval}")

    return new_tokens.issubset(existing_tokens)


def _is_api_param_controllable(cond: str, api_params: set) -> bool:
    """Check if a business branch condition involves an API-controllable parameter.

    Only branches that depend on input parameters (directly or via taint) should
    be included. Internal data-dependent branches (e.g., prodCd.equals(prodRatDTO.getProdCd()))
    are not controllable from the API request.
    """
    import re
    # Extract all variable names used in the condition
    vars_in_cond = set(re.findall(r'\b([a-z][a-zA-Z0-9]*)\b', cond))

    # Check if any API param (or its derivative) appears
    for param in api_params:
        if param.lower() in {v.lower() for v in vars_in_cond}:
            return True

    # Common patterns that reference API params indirectly
    api_param_patterns = [
        r'(?:NullUtil\.isNone|StringUtil\.isEmpty)\((\w+)\)',
        r'\.equals\((\w+)\)',
    ]
    for pattern in api_param_patterns:
        for m in re.finditer(pattern, cond):
            if m.group(1).lower() in {p.lower() for p in api_params}:
                return True

    return False


def enrich_from_scenarios(test_cases: list, scenarios: dict, api_params: set = None) -> list:
    """Add test cases from collect-test-scenarios that aren't already covered
    by collect-key-params analysis.

    Dedup strategy:
    1. Normalize conditions to tokens (param_value pairs)
    2. If all tokens of a new condition exist in existing cases → skip (duplicate)
    3. For business_branches: only include if the condition involves an API-controllable param
    4. Filter out deep internal method branches (call_path depth > 0)
    """
    if not scenarios:
        return test_cases

    if api_params is None:
        api_params = set()

    exception_paths = scenarios.get("test_scenarios", {}).get("exception_paths", [])

    for ep in exception_paths:
        cond = ep.get("condition", "")
        description = ep.get("description", cond)
        error_code = ep.get("error_code", "")
        prefix = ep.get("test_prefix", "invalidInput")
        source_method = ep.get("source_method", "")
        call_path = ep.get("call_path", "")

        # Skip if already covered by collect-key-params cases
        if _is_covered_by_existing(cond, test_cases):
            continue

        # Build a meaningful ID from the condition or error code
        scenario_idx = len(test_cases)
        exc_type = ep.get("exception", "Exception")
        id_suffix = f"code{error_code}" if error_code else f"scenario_{scenario_idx}"
        test_id = f"{prefix}_{id_suffix}"

        source_info = "collect-test-scenarios (exception_paths)"
        if call_path:
            source_info += f" [{call_path}]"

        test_cases.append({
            "id": test_id,
            "prefix": prefix,
            "param": "(from scenarios)",
            "condition": cond,
            "description": description,
            "branch_value": error_code or "exception",
            "expected": f"{exc_type}" + (f" code={error_code}" if error_code else ""),
            "source": source_info,
        })

    # Add business branch Happy Path cases not covered
    business_branches = scenarios.get("test_scenarios", {}).get("business_branches", [])
    for bb in business_branches:
        cond = bb.get("condition", "")
        source_method = bb.get("source_method", "")
        call_path = bb.get("call_path", "")

        # Skip if already covered
        if _is_covered_by_existing(cond, test_cases):
            continue

        # Only include branches from the focal method itself (depth 0)
        # Branches in sub-methods (retrieveUseProdInfo, retrieveRsvProdInfo etc.)
        # are internal data-dependent and not controllable via API params
        if call_path.count("→") > 0:
            # For sub-method branches, only include if condition involves an API param
            if api_params and not _is_api_param_controllable(cond, api_params):
                continue

        test_cases.append({
            "id": f"happyPath_branch_{source_method}_{len(test_cases)}",
            "prefix": "happyPath",
            "param": "(from scenarios)",
            "condition": cond,
            "branch_value": "business_branch",
            "expected": f"분기 진입: {bb.get('description', cond)}",
            "source": f"collect-test-scenarios (business_branch in {source_method})",
        })

    return test_cases


def _load_or_run_skill(artifact_path: Path, skill_name: str, skill_args: list) -> dict:
    """Load cached artifact if it exists, otherwise run the skill.

    This avoids duplicate execution when skills have already been run
    (e.g., in a prior pipeline step) and saved their artifacts.
    """
    if artifact_path.exists():
        try:
            result = json.loads(artifact_path.read_text(encoding="utf-8"))
            print(f"  [CACHE] Loaded {artifact_path}", file=sys.stderr)
            return result
        except (json.JSONDecodeError, OSError):
            pass  # Parse failure → fall through to re-run
    result = run_skill(skill_name, skill_args)
    return result


def _external_call_warnings(ec: dict) -> list:
    """find-external-calls의 external_calls 항목 1건 → cross-check warning 목록 (D1).

    **`deep_inspection`은 null일 수 있다.** find-external-calls는 이벤트 발행
    (`pattern: "event_publish"`) 항목에 deep inspection을 수행하지 않고 `null`을 넣는다.
    `ec.get("deep_inspection", {})`는 **키가 존재하고 값이 None이면 None을 돌려주므로**
    뒤이은 `.get(...)`이 AttributeError로 죽는다 — Kafka/ApplicationEvent를 쓰는 모든
    프로젝트에서 Step 2가 중단됐다. 값 기준(`or {}`)으로 정규화한다.

    아울러 이벤트 발행 항목은 HTTP 연동이 아니므로 "외부 HTTP 연동"으로 뭉뚱그리지 않고
    브로커/리스너 검증 지침을 별도 카테고리로 낸다.
    """
    if not isinstance(ec, dict):
        return []

    call_type = ec.get("type", "") or ""
    methods = [m for m in (ec.get("methods_called") or []) if m]
    deep = ec.get("deep_inspection") or {}
    if not isinstance(deep, dict):
        deep = {}
    bypass = deep.get("bypass_patterns") or []
    url_props = deep.get("url_properties") or []
    wiremock = ec.get("wiremock_applicable", False)
    call_label = f"{call_type}.{', '.join(methods)}" if methods else call_type

    # --- 이벤트/메시지 발행 ---
    if ec.get("integration_kind") == "event" or ec.get("pattern") == "event_publish":
        parts = [f"{call_label}: 이벤트/메시지 발행 (관측 가능한 부수효과)"]
        channel = ec.get("event_channel") or ""
        payload = ec.get("event_payload_type") or ""
        if channel:
            parts.append(f"채널/토픽: {channel}")
        if payload:
            parts.append(f"페이로드 타입: {payload}")
        verification = ec.get("event_verification") or ec.get("recommendation") or ""
        if verification:
            parts.append(verification)
        return [{
            "category": "이벤트 발행 검증",
            "message": " → ".join(parts),
            "source_skill": "find-external-calls",
        }]

    # --- HTTP/기타 외부 연동 ---
    msg_parts = [f"{call_label}: 외부 HTTP 연동"]
    if bypass:
        msg_parts.append(f"bypass 가능: {'; '.join(bypass)}")
    if wiremock and url_props:
        msg_parts.append(f"WireMock 대상 URL 프로퍼티: {', '.join(url_props)}")
    return [{
        "category": "외부 연동 전략",
        "message": " → ".join(msg_parts),
        "source_skill": "find-external-calls",
    }]


def collect_cross_check_warnings(file_path: str, method_name: str, class_name: str) -> list:
    """Collect cross-check warnings from sibling skill artifacts and outputs.

    Reads outputs from:
    - dependency-map artifact → interceptor DB dependencies
    - inspect-auth (cached or run inline) → required headers, state_value_checks
    - find-external-calls (cached or run inline) → bypass patterns, wiremock targets

    Returns a list of warning dicts: {category, message, source_skill}
    """
    warnings = []
    project_root = Path(file_path)
    while project_root != project_root.parent:
        if (project_root / "pom.xml").exists() or (project_root / "build.gradle").exists():
            break
        project_root = project_root.parent

    # --- 1. Dependency-tree artifact: interceptor info ---
    dep_tree_dir = project_root / ".bbtg/artifacts" / "dependency-map"
    dep_tree_file = dep_tree_dir / f"{class_name}.md"
    if dep_tree_file.exists():
        dep_content = dep_tree_file.read_text(encoding="utf-8")
        if "인터셉터 적용: **Y**" in dep_content:
            warnings.append({
                "category": "인증 데이터 필수 조건",
                "message": "인터셉터가 적용된 API입니다. API_CREDENTIAL + PARTNER 데이터가 setup SQL에 필요합니다.",
                "source_skill": "dependency-map",
            })

    # --- 2. inspect-auth (run inline) ---
    src_root = next(iter(_existing_roots(project_root)), _src_roots(project_root)[0])
    ddl_path = project_root / "db" / "00-init-schema.sql"

    # Detect endpoint from source file
    endpoint = _detect_endpoint(file_path, method_name)

    if src_root.exists() and endpoint:
        auth_args = [
            "--src-root", str(src_root),
            "--endpoint", endpoint,
        ]
        if ddl_path.exists():
            auth_args += ["--ddl-path", str(ddl_path)]

        # Build artifact cache path: endpoint slug matching inspect-auth's save logic
        endpoint_slug = endpoint.strip("/").replace("/", "_").replace("*", "").replace("{", "").replace("}", "")
        if not endpoint_slug:
            endpoint_slug = "default"
        auth_artifact = project_root / ".bbtg/artifacts" / "inspect-auth" / f"{endpoint_slug}.json"

        auth_result = _load_or_run_skill(auth_artifact, "inspect-auth", auth_args)
        if auth_result:
            # Required headers
            required_headers = auth_result.get("required_headers", [])
            if required_headers:
                header_names = [h["name"] for h in required_headers if h.get("required")]
                if header_names:
                    warnings.append({
                        "category": "인증 헤더",
                        "message": f"필수 인증 헤더: {', '.join(header_names)}. RestAssured 요청에 반드시 포함해야 합니다.",
                        "source_skill": "inspect-auth",
                    })

            # State value checks → setup SQL 조건
            state_checks = auth_result.get("state_value_checks", [])
            sql_conditions = []
            for sc in state_checks:
                var = sc.get("variable", "")
                expected = sc.get("expected_value", "")
                obj = sc.get("object_name", "")
                comparison = sc.get("comparison_method", "")
                if expected and comparison == "equals":
                    # These are FAILURE conditions in interceptor (throw if equals)
                    # So setup data must NOT have these values
                    sql_conditions.append(f"{obj}.{var} != '{expected}'")
            if sql_conditions:
                warnings.append({
                    "category": "인증 데이터 필수 조건",
                    "message": "인터셉터 통과 조건 (이 값이면 에러 발생): " + "; ".join(sql_conditions),
                    "source_skill": "inspect-auth",
                })

            # Auth DB dependencies → tables needed
            auth_db = auth_result.get("auth_db_dependencies", [])
            for dep in auth_db:
                tables = dep.get("tables", [])
                columns = dep.get("table_columns", {})
                if tables:
                    col_info = []
                    for t in tables:
                        cols = columns.get(t, [])
                        if cols:
                            col_info.append(f"{t}({', '.join(cols)})")
                    if col_info:
                        warnings.append({
                            "category": "인증 데이터 필수 조건",
                            "message": f"인터셉터 DB 의존 테이블: {', '.join(col_info)}. setup SQL에 INSERT 필수.",
                            "source_skill": "inspect-auth",
                        })

    # --- 3. find-external-calls (cached or run inline) ---
    ext_artifact = project_root / ".bbtg/artifacts" / "find-external-calls" / f"{class_name}.json"
    ext_result = _load_or_run_skill(ext_artifact, "find-external-calls", [
        "--file", file_path, "--include-di-analysis"
    ])
    if ext_result:
        external_calls = ext_result.get("external_calls", [])
        for ec in external_calls:
            warnings.extend(_external_call_warnings(ec))

    return warnings


def _detect_endpoint(file_path: str, method_name: str) -> str:
    """Extract the @RequestMapping endpoint path from a Controller source file."""
    import re
    try:
        source = Path(file_path).read_text(encoding="utf-8")
    except Exception:
        return ""

    lines = source.split("\n")
    for i, line in enumerate(lines):
        if method_name in line and ("public" in line or "Object" in line or "void" in line):
            # Look backward for @RequestMapping
            for j in range(max(0, i - 5), i + 1):
                m = re.search(r'value\s*=\s*"([^"]+)"', lines[j])
                if m:
                    return m.group(1)
                m = re.search(r'@(?:Get|Post|Put|Delete|Patch|Request)Mapping\(\s*"([^"]+)"', lines[j])
                if m:
                    return m.group(1)
    return ""


def _batch_focal(bm: dict):
    """processor → tasklet → writer → reader (runner 는 runner) 순으로 사용자 코드 시작 메서드를 고른다.

    소스 파일은 FQN 으로 src/main/java 아래에서 찾는다.
    """
    src_root = _src_java_root(bm["source_file"])
    if src_root is None:
        sys.exit("[plan-tests] batch-map source_file 에서 소스 루트(src/main/java 또는 --layout 의 source_roots)를 찾을 수 없습니다: %s" % bm["source_file"])
    cands = []
    if bm.get("kind") == "cron_main" and bm.get("lifecycle") == "terminating":     # 4c 1회 실행형 F9: 작업 메서드(start_method)가 포컬
        sm = bm.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            cands.append((sm["class"], sm["method"]))
    if bm.get("kind") == "runner":
        runner = bm.get("runner") or {}
        if runner.get("class") and runner.get("start_method"):
            cands.append((runner["class"], runner["start_method"]))
    # 역할 우선: 모든 step 의 processor → tasklet → writer → reader
    for role in ("processor", "tasklet", "writer", "reader"):
        for step in bm.get("steps", []):
            c = step.get(role) or {}
            if c.get("start_method") and c.get("class"):
                cands.append((c["class"], c["start_method"]))
    for fqn, method in cands:
        path = src_root / (fqn.replace(".", "/") + ".java")
        if path.exists():
            return str(path), method
    return None, None          # reader/writer 모두 프레임워크 구현체 — 호출자가 batch-map 만으로 케이스를 만든다 (E5)


FRAMEWORK_ONLY_NOTE = "프레임워크 reader/writer — 사용자 코드 없음"


def build_framework_only_batch_plan(bm: dict) -> tuple:
    """사용자 코드 시작 메서드가 없는 Job(예: JdbcCursorItemReader → JdbcBatchItemWriter)의 케이스를 batch-map 만으로 만든다.

    happyPath 1건 + validator required 키별 invalidInput_<key>_missing + fault_tolerance 기반 Skip Path.
    Returns: (test_cases, params) — params 는 key-params 산출물로 저장할 합성 파라미터.
    """
    contract = ((bm.get("launch") or {}).get("parameters_contract")) or {}
    required = list(contract.get("required") or [])
    tables = [t["name"] for s in bm.get("steps", []) for t in (s.get("reader") or {}).get("input_tables", [])]
    test_cases = [{
        "id": "happyPath_%s_completes" % re.sub(r"\W+", "_", bm.get("file_stem") or bm.get("name") or "job").strip("_"),
        "prefix": "happyPath", "param": None,
        "condition": "reader 조건(%s)에 맞는 행을 setup 으로 넣고 필수 JobParameter 를 채워 실행" % (", ".join(tables) or "입력 없음"),
        "expected": {"job_status": "COMPLETED", "note": FRAMEWORK_ONLY_NOTE + " — step_counts·업무 테이블은 setup 데이터로 결정"},
        "source": "batch-map (%s)" % FRAMEWORK_ONLY_NOTE}]
    params = [{"name": k, "accessor": k, "impact": "RED", "batch_source": "job_parameter",
               "reasons": [{"type": "VALIDATOR_REQUIRED", "location": "batch-map parameters_contract", "depth": 0,
                            "detail": "DefaultJobParametersValidator required"}],
               "test_suggestion": "필수 JobParameter 누락 → launch 거부"} for k in required]
    _add_batch_cases(test_cases, bm, params)
    return test_cases, params


def _add_batch_cases(test_cases: list, bm: dict, params: list = None) -> None:
    """Skip Path·누락 입력 케이스를 추가하고 모든 케이스에 expected.job_status(+step_counts/exit_code)를 채운다."""
    # JobParameters/프로그램 인자로 주입되는 RED 입력의 누락 → Invalid Input (배치판 null/empty 입력)
    existing_ids = {tc["id"] for tc in test_cases}
    required = set((((bm.get("launch") or {}).get("parameters_contract")) or {}).get("required") or [])
    for p in params or []:
        if p.get("impact") != "RED" or not p.get("batch_source"):
            continue
        reasons = p.get("reasons", [])
        if reasons and all(str(r.get("detail", "")).startswith("containsOption") for r in reasons):
            continue   # 플래그(boolean 토글) — 부재는 정상 분기
        tc_id = "invalidInput_%s_missing" % re.sub(r"\W+", "_", p["name"]).strip("_")
        if tc_id in existing_ids:
            continue
        label = "JobParameter" if p["batch_source"] == "job_parameter" else "프로그램 인자"
        if p["name"] in required:
            exp = {"job_status": "NOT_LAUNCHED",
                   "note": "validator 가 필수 파라미터 부재를 launch 전에 거부 — 메타 행 없음 ('메타 미기록' 실패를 기대)"}
        else:
            exp = {"job_status": "FAILED", "note": "실측 후 확정"}
        existing_ids.add(tc_id)
        test_cases.append({
            "id": tc_id, "prefix": "invalidInput", "param": p["name"],
            "condition": "%s `%s` 누락 또는 공란" % (label, p["name"]),
            "case_rule": "missing",
            "expected": exp,
            "source": "collect-key-params (%s)" % p["batch_source"]})
    def _unique_skip_id(base: str, step_name: str):
        """같은 skip 예외가 여러 Step 에 있으면 ID 충돌 — 첫 Step 은 그대로, 이후는 `_<stepName>`(그래도 겹치면 `_2`, `_3`…)."""
        if base not in existing_ids:
            return base, False
        stem = "%s_%s" % (base, re.sub(r"\W+", "_", step_name or "").strip("_")) if step_name else base
        cand, n = stem, 2
        while cand in existing_ids:
            cand = "%s_%d" % (stem, n)
            n += 1
        return cand, True

    for step in bm.get("steps", []):
        ft = step.get("fault_tolerance") or {}
        skip_limit = ft.get("skip_limit")
        step_name = step.get("name") or ""
        for exc in ft.get("skip", []):
            short = exc.rsplit(".", 1)[-1]
            tc_id, dup = _unique_skip_id("skipPath_%s_withinLimit" % short, step_name)
            where = " — Step %s" % step_name if dup and step_name else ""
            existing_ids.add(tc_id)
            test_cases.append({
                "id": tc_id, "prefix": "skipPath", "param": None,
                "condition": "%s 1건 발생 (skipLimit=%s 이내)%s" % (short, skip_limit, where),
                "expected": {"job_status": "COMPLETED", "step_counts": {"process_skip_count": 1}},
                "source": "batch-map fault_tolerance.skip"})
            if skip_limit is not None:
                tc_id, dup = _unique_skip_id("skipPath_%s_overLimit" % short, step_name)
                where = " — Step %s" % step_name if dup and step_name else ""
                existing_ids.add(tc_id)
                test_cases.append({
                    "id": tc_id, "prefix": "skipPath", "param": None,
                    "condition": "%s %d건 발생 (skipLimit 초과)%s" % (short, skip_limit + 1, where),
                    "expected": {"job_status": "FAILED", "step_counts": {"rollback_count_min": 1}},
                    "source": "batch-map fault_tolerance.skip_limit"})
    gen = (bm.get("exit_code") or {}).get("generator", "none")
    for tc in test_cases:
        failing = tc["prefix"] in ("errorPath", "invalidInput")
        exp = tc.get("expected")
        if isinstance(exp, str) or exp is None:
            exp = {"note": exp} if exp else {}
        exp.setdefault("job_status", "FAILED" if failing else "COMPLETED")
        if exp["job_status"] == "NOT_LAUNCHED":
            tc["expected"] = exp
            continue
        if bm.get("kind") == "runner" and gen != "none":
            exp.setdefault("exit_code", 0 if tc["prefix"] in ("happyPath", "skipPath") and exp["job_status"] == "COMPLETED" else "non-zero")
        tc["expected"] = exp


def _fmt_expected(expected) -> str:
    """expected 가 문자열(HTTP)이면 그대로, dict(batch)면 key=value 나열로 표시한다."""
    if not isinstance(expected, dict):
        return str(expected)
    parts = ["%s=%s" % (k, json.dumps(v, ensure_ascii=False) if isinstance(v, dict) else v)
             for k, v in expected.items() if k != "note"]
    if expected.get("note"):
        parts.append(str(expected["note"]))
    return ", ".join(parts)


def generate_markdown(class_name: str, method_name: str, params_output: dict,
                      scenarios_output: dict, test_cases: list,
                      cross_check_warnings: list = None) -> str:
    """Generate the test plan markdown artifact."""
    lines = []
    lines.append(f"# {class_name}.{method_name} 필수 테스트 케이스 매핑\n")
    lines.append(f"> 생성 시각: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    lines.append(f"> 생성 스킬: plan-tests (collect-key-params + collect-test-scenarios 통합)\n")

    # --- Parameter Summary ---
    lines.append("## 파라미터 영향도 요약\n")
    params = params_output.get("parameters", [])
    direct = [p for p in params if not p.get("via_internal_transform")]
    internal = [p for p in params if p.get("via_internal_transform")]

    lines.append("| 파라미터 | 영향도 | 분기값 | 테스트 제안 |")
    lines.append("|---------|--------|-------|-----------|")
    for p in direct:
        branch_vals = []
        for r in p.get("reasons", []):
            if r["type"] in ("BRANCH_CONDITION", "EQUALITY_CHECK"):
                branch_vals.extend(extract_branch_values(r.get("detail", "")))
        branch_vals = list(dict.fromkeys(branch_vals))
        impact_icon = {"RED": "🔴", "YELLOW": "🟡", "WHITE": "⚪"}.get(p["impact"], "")
        lines.append(f"| `{p['name']}` | {impact_icon} {p['impact']} | {', '.join(branch_vals) or '-'} | {p.get('test_suggestion', '')} |")

    if internal:
        lines.append("\n### 내부 변환 파라미터 (via_internal_transform)\n")
        lines.append("| 파라미터 | 영향도 | 비고 |")
        lines.append("|---------|--------|------|")
        for p in internal:
            impact_icon = {"RED": "🔴", "YELLOW": "🟡", "WHITE": "⚪"}.get(p["impact"], "")
            lines.append(f"| `{p['name']}` | {impact_icon} {p['impact']} | setup SQL에서 맞춰야 함 |")

    # --- Required Test Cases ---
    lines.append("\n## 필수 테스트 케이스 목록\n")
    lines.append("아래 목록의 모든 케이스가 테스트 코드에 존재해야 합니다.\n")

    # Group by prefix
    for prefix, label in [("happyPath", "Happy Path (정상 흐름)"), ("invalidInput", "Invalid Input (입력 검증)"), ("errorPath", "Error Path (예외·인증 실패)"), ("skipPath", "Skip Path (fault tolerance)"), ("lockHeld", "Lock Held (ShedLock 선점)")]:
        group = [tc for tc in test_cases if tc["prefix"] == prefix]
        if not group:
            continue
        lines.append(f"### {label} — {len(group)}건\n")
        if prefix == "invalidInput":
            lines.append("| # | ID | 파라미터 | Invalid Input Rule | 조건 | 기대 결과 | 출처 |")
            lines.append("|---|-----|---------|----------|------|----------|------|")
            for i, tc in enumerate(group, 1):
                case_rule = tc.get("case_rule", "-")
                lines.append(f"| {i} | `{tc['id']}` | `{tc['param']}` | {case_rule} | {tc['condition']} | {_fmt_expected(tc['expected'])} | {tc['source']} |")
        else:
            lines.append("| # | ID | 파라미터 | 조건 | 기대 결과 | 출처 |")
            lines.append("|---|-----|---------|------|----------|------|")
            for i, tc in enumerate(group, 1):
                lines.append(f"| {i} | `{tc['id']}` | `{tc['param'] or '-'}` | {tc['condition']} | {_fmt_expected(tc['expected'])} | {tc['source']} |")
        lines.append("")

    # --- Summary ---
    happy_count = len([tc for tc in test_cases if tc["prefix"] == "happyPath"])
    invalid_count = len([tc for tc in test_cases if tc["prefix"] == "invalidInput"])
    error_count = len([tc for tc in test_cases if tc["prefix"] == "errorPath"])
    skip_count = len([tc for tc in test_cases if tc["prefix"] == "skipPath"])
    lock_count = len([tc for tc in test_cases if tc["prefix"] == "lockHeld"])
    lines.append(f"## 요약\n")
    lines.append(f"- Happy Path: {happy_count}건")
    lines.append(f"- Invalid Input: {invalid_count}건")
    lines.append(f"- Error Path: {error_count}건")
    if skip_count:
        lines.append(f"- Skip Path: {skip_count}건")
    if lock_count:
        lines.append(f"- Lock Held: {lock_count}건")
    lines.append(f"- **총 {happy_count + invalid_count + error_count + skip_count + lock_count}건 필수**\n")

    # --- Cross-Check Warnings ---
    if cross_check_warnings:
        lines.append("## ⚠️ Cross-Check Warnings\n")
        lines.append("다른 스킬 분석 결과에서 도출된 주의사항입니다. 테스트 코드 생성 시 반드시 확인하세요.\n")

        # Group by category
        categories = {}
        for w in cross_check_warnings:
            cat = w["category"]
            if cat not in categories:
                categories[cat] = []
            categories[cat].append(w)

        for cat, items in categories.items():
            lines.append(f"### {cat}\n")
            for item in items:
                lines.append(f"- {item['message']} _(source: {item['source_skill']})_")
            lines.append("")

    # --- Checklist ---
    lines.append("## 테스트 코드 생성 시 체크리스트\n")
    for tc in test_cases:
        lines.append(f"- [ ] `{tc['id']}`: {tc['condition']} → {_fmt_expected(tc['expected'])}")

    return "\n".join(lines)


# 메서드 시그니처처럼 보이지만 메서드가 아닌 제어문 키워드 (B1)
_NON_METHOD_KEYWORDS = {"if", "for", "while", "switch", "catch", "synchronized",
                        "return", "new", "throw", "else", "do", "try"}


def _annotation_block_above(lines: list, sig_line_idx: int) -> str:
    """시그니처 줄 바로 위의 어노테이션 블록 텍스트를 반환 (B1).

    위로 거슬러 올라가며 주석/공백은 건너뛰고, 이전 멤버의 끝(`{`/`}`/`;`로 끝나는 줄)을
    만나면 멈춘다. 멀티라인 `@RequestMapping(value = ..., method = RequestMethod.X)`도
    블록에 포함된다.
    """
    block = []
    for j in range(sig_line_idx - 1, max(-1, sig_line_idx - 15), -1):
        stripped = lines[j].strip()
        if not stripped or stripped.startswith("//") or stripped.startswith("*") \
                or stripped.startswith("/*"):
            continue
        if stripped.endswith("{") or stripped.endswith("}") or stripped.endswith(";"):
            break
        block.append(stripped)
    return "\n".join(reversed(block))


def _http_method_from_annotations(annotation_text: str) -> str:
    """어노테이션 블록 텍스트에서 HTTP 메서드를 추출. 없으면 ""."""
    m = re.search(r'RequestMethod\.(\w+)', annotation_text)
    if m:
        return m.group(1).upper()
    m = re.search(r'@(Get|Post|Put|Delete|Patch)Mapping\b', annotation_text)
    if m:
        return m.group(1).upper()
    return ""


def _declared_handler_http_method(source: str, method_name: str) -> str:
    """소스에서 `method_name`이라는 핸들러 메서드 선언을 찾아 **그 선언 바로 위**의
    매핑 어노테이션에서 HTTP 메서드를 읽는다 (B1). 없으면 ""."""
    lines = source.split("\n")
    decl_re = re.compile(rf'\b(?:public|protected|private)\b[^=;]*\b{re.escape(method_name)}\s*\(')
    for i, line in enumerate(lines):
        if decl_re.search(line):
            verb = _http_method_from_annotations(_annotation_block_above(lines, i))
            if verb:
                return verb
    return ""


def _caller_handler_http_method(ctrl_src: str, service_method: str) -> str:
    """컨트롤러 소스에서 `service_method`를 **본문에서 호출하는 핸들러**를 찾아
    그 핸들러의 매핑 어노테이션에서 HTTP 메서드를 읽는다 (B1). 없으면 ""."""
    lines = ctrl_src.split("\n")
    # 시그니처 정규식은 _METHOD_SIG_RE 재사용 — 지역 정규식([^)]*)은
    # @RequestParam("q_text")처럼 괄호 든 파라미터 어노테이션에서 매치 실패해
    # POST 폴백을 유발했다 (1단계 중첩 괄호 허용 버전을 써야 한다).
    for m in _METHOD_SIG_RE.finditer(ctrl_src):
        if m.group(1) in _NON_METHOD_KEYWORDS:
            continue
        brace = ctrl_src.find("{", m.end() - 1)
        body = _method_body(ctrl_src, brace)
        if not re.search(rf'\.\s*{re.escape(service_method)}\s*\(', body):
            continue
        sig_line_idx = ctrl_src[:m.start()].count("\n")
        verb = _http_method_from_annotations(_annotation_block_above(lines, sig_line_idx))
        if verb:
            return verb
    return ""


def _detect_http_method(file_path: str, method_name: str) -> str:
    """대상 메서드의 HTTP 메서드를 자동 감지한다 (B1).

    파일 전체에서 첫 매핑 어노테이션을 줍던 예전 방식은 컨트롤러에 핸들러가 여러 개면
    엉뚱한 메서드(예: 첫 @PostMapping)를 돌려줬다. 반드시 **대상 핸들러에 붙은**
    어노테이션만 본다:
      1. 대상 파일이 `method_name` 핸들러를 직접 선언하면 그 선언 위의 어노테이션.
      2. (Service 파일이면) 프로젝트의 *Controller.java 중 `method_name`을 본문에서
         호출하는 핸들러를 찾아 그 핸들러의 어노테이션.
      3. 못 찾으면 기본 'POST'.
    """
    try:
        source = Path(file_path).read_text(encoding="utf-8")
    except Exception:
        return "POST"

    verb = _declared_handler_http_method(source, method_name)
    if verb:
        return verb

    # Service 파일이면 이 메서드를 호출하는 컨트롤러 핸들러에서 감지
    project_root = Path(file_path).resolve().parent
    while project_root != project_root.parent:
        if (project_root / "pom.xml").exists() or (project_root / "build.gradle").exists():
            break
        project_root = project_root.parent

    controller_dirs = _existing_roots(project_root)
    if controller_dirs:
        for ctrl_file in (c for root in controller_dirs for c in root.rglob("*Controller.java")):
            try:
                ctrl_src = ctrl_file.read_text(encoding="utf-8")
            except Exception:
                continue
            if method_name not in ctrl_src:
                continue
            verb = _caller_handler_http_method(ctrl_src, method_name)
            if not verb:
                # 컨트롤러가 같은 이름의 핸들러를 직접 선언한 경우
                verb = _declared_handler_http_method(ctrl_src, method_name)
            if verb:
                return verb

    return "POST"


def _call_args_text(source: str, open_paren_idx: int) -> str:
    """`open_paren_idx`의 여는 괄호부터 짝이 맞는 닫는 괄호까지의 인자 텍스트 (B4)."""
    depth = 0
    for i in range(open_paren_idx, len(source)):
        ch = source[i]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return source[open_paren_idx + 1:i]
    return ""


# 어노테이션 인자 괄호를 허용하는 메서드 시그니처 (1단계 중첩 괄호까지)
_METHOD_SIG_RE = re.compile(
    r'\b(\w+)\s*\(((?:[^()]|\([^()]*\))*)\)\s*(?:throws\s+[\w,\s.]+)?\{')


def _find_service_call_handler(source: str, service_method: str) -> tuple:
    """`service_method`를 본문에서 호출하는 메서드의 (시그니처 파라미터, 본문)을 반환 (B4)."""
    for m in _METHOD_SIG_RE.finditer(source):
        if m.group(1) in _NON_METHOD_KEYWORDS:
            continue
        brace = source.find("{", m.end() - 1)
        body = _method_body(source, brace)
        if re.search(rf'\.\s*{re.escape(service_method)}\s*\(', body):
            return m.group(2), body
    return None, None


def _var_http_name_map(handler_params: str, handler_body: str) -> dict:
    """핸들러의 지역 변수/시그니처 변수 → HTTP 파라미터명 매핑 (B4).

    - 시그니처: `@RequestParam("q") String query`, `@RequestParam(value="q")`,
      이름 생략(`@RequestParam String page`)은 변수명 그대로. `@PathVariable` 동일.
    - 본문: `String orderId = request.getParameter("order_id");`
    """
    mapping = {}
    for part in _split_top_level(handler_params or ""):
        part = part.strip()
        if not part:
            continue
        ann = re.search(r'@(?:RequestParam|PathVariable)\s*(?:\(([^)]*)\))?', part)
        rest = re.sub(r'@\w+(\([^)]*\))?\s*', '', part).strip()
        tokens = rest.split()
        if ann is None or len(tokens) < 2:
            continue
        var_name = tokens[-1]
        ann_args = ann.group(1) or ""
        ann_name = (_annotation_attr(ann_args, "value")
                    or _annotation_attr(ann_args, "name"))
        mapping[var_name] = ann_name or var_name

    for gm in re.finditer(
            r'(\w+)\s*=\s*\w+\s*\.\s*getParameter\s*\(\s*"([^"]+)"\s*\)',
            handler_body or ""):
        mapping[gm.group(1)] = gm.group(2)
    return mapping


def _resolve_http_param_names(file_path: str, method_name: str,
                              input_params: list) -> dict:
    """서비스 메서드 파라미터명 → 컨트롤러 HTTP 파라미터명 매핑 (B4).

    mutate-red-params가 서비스 시그니처 이름(orderId)으로 요청 스니펫을 만들면 실제
    쿼리 파라미터명(order_id)과 어긋난다. 이 메서드를 호출하는 컨트롤러 핸들러를 찾아
    핸들러의 @RequestParam/@PathVariable/request.getParameter 이름을 서비스 호출 인자와
    위치 기준으로 대응시킨다. key-params JSON의 각 파라미터에 `http_name`으로 실린다.
    """
    if not input_params:
        return {}
    try:
        source = Path(file_path).read_text(encoding="utf-8")
    except Exception:
        return {}

    # 자기 파일 후보(this.xxx() 위임 래퍼)와 컨트롤러 후보를 모두 모은다.
    # 자기 파일에서 호출자를 찾았다고 컨트롤러 탐색을 건너뛰면 위임 메서드만
    # 잡혀 빈 매핑({})으로 끝난다 — HTTP 이름 매핑이 실제로 나온 후보를 채택한다.
    candidates = []
    params_str, body = _find_service_call_handler(source, method_name)
    if body:
        candidates.append((params_str, body))
    project_root = _find_project_root(file_path)
    ctrl_roots = _existing_roots(project_root)
    if ctrl_roots:
        for ctrl in sorted(c for root in ctrl_roots for c in root.rglob("*Controller.java")):
            try:
                ctrl_src = ctrl.read_text(encoding="utf-8")
            except OSError:
                continue
            if method_name not in ctrl_src:
                continue
            params_str, body = _find_service_call_handler(ctrl_src, method_name)
            if body:
                candidates.append((params_str, body))

    for params_str, body in candidates:
        var_map = _var_http_name_map(params_str, body)
        call = re.search(rf'\.\s*{re.escape(method_name)}\s*\(', body)
        if not call:
            continue
        arg_exprs = [a.strip()
                     for a in _split_top_level(_call_args_text(body, call.end() - 1))]
        result = {}
        for i, svc_param in enumerate(input_params):
            if i >= len(arg_exprs):
                break
            if arg_exprs[i] in var_map:
                result[svc_param] = var_map[arg_exprs[i]]
        if result:
            return result
    return {}


def _key_params_dir(output_dir: str, override: str = None) -> Path:
    """collect-key-params JSON을 저장할 디렉토리 (D8).

    기본값은 --output(`.bbtg/artifacts/test-plan`)의 형제 `key-params` 디렉토리다.
    generate-tests Step 2-B가 지시하는 경로와 일치한다.
    """
    if override:
        return Path(override)
    out = Path(output_dir)
    parent = out.parent
    # --output이 상대 단일 세그먼트면 parent가 '.'이 되므로 그 옆에 만든다
    return parent / "key-params"


def _save_key_params(params_output: dict, output_dir: str, override: str,
                     class_name: str, method_name: str) -> Path:
    """collect-key-params 결과를 `key-params/{Class}_{Method}.json`으로 저장한다 (D8)."""
    target_dir = _key_params_dir(output_dir, override)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"{class_name}_{method_name}.json"
    target.write_text(json.dumps(params_output, ensure_ascii=False, indent=2),
                      encoding="utf-8")
    print(f"[OK] key-params artifact saved: {target}", file=sys.stderr)
    return target


def _normalize_scenarios_output(scenarios_output: dict, method_name: str) -> dict:
    """collect-test-scenarios 원본 {"scenarios": [...]}을
    enrich_from_scenarios가 기대하는 {"test_scenarios": {...}} 형태로 정규화한다.

    business_branches에도 `source`를 실어 조기 return 분기(early_return) 마커가
    최종 산출물에서 식별되게 한다.
    """
    if not (scenarios_output and "scenarios" in scenarios_output
            and "test_scenarios" not in scenarios_output):
        return scenarios_output
    raw_scenarios = scenarios_output["scenarios"]
    exception_paths = []
    business_branches = []
    for s in raw_scenarios:
        s_type = s.get("type", "")
        # Use the actual if-condition text if available, fallback to description
        condition_text = s.get("condition", s.get("description", ""))
        description = s.get("description", "")
        if s_type in ("invalidInput", "errorPath"):
            exception_paths.append({
                "condition": condition_text,
                "description": description,
                "exception": s.get("exception_type", ""),
                "error_code": s.get("error_code", str(s.get("expected_status", ""))),
                "test_prefix": s_type,
                "source": s.get("source", ""),
                "source_method": s.get("source_method", ""),
                "call_path": s.get("call_path", ""),
                "validation_hints": s.get("validation_hints", []),
            })
        elif s_type == "happyPath":
            business_branches.append({
                "condition": condition_text,
                "description": description,
                "source": s.get("source", ""),
                "source_method": s.get("source_method", method_name),
                "call_path": s.get("call_path", ""),
            })
    scenarios_output["test_scenarios"] = {
        "exception_paths": exception_paths,
        "business_branches": business_branches,
    }
    return scenarios_output


def _emit_framework_only_plan(bm: dict, args) -> None:
    """E5: 사용자 코드가 없는 배치 Job — rc 0 으로 batch-map 기반 계획을 저장·출력한다 (note 에 사유 기록)."""
    print("[plan-tests] %s: batch-map 만으로 케이스를 만듭니다" % FRAMEWORK_ONLY_NOTE, file=sys.stderr)
    test_cases, params = build_framework_only_batch_plan(bm)
    stem = bm.get("file_stem") or bm.get("name") or "job"
    warnings = [{"category": "Bean Validation",
                 "message": "Bean Validation 미적용 — 배치 입력은 JobParameters/프로그램 인자/테이블 상태로 주입된다",
                 "source_skill": "plan-tests"},
                {"category": "Batch", "message": FRAMEWORK_ONLY_NOTE + " — collect-key-params/collect-test-scenarios 를 건너뛰고 "
                 "batch-map(parameters_contract, fault_tolerance, reader 테이블)만으로 케이스를 도출", "source_skill": "plan-tests"}]
    params_output = {"class": stem, "method": "job", "input_params": [], "parameters": params, "note": FRAMEWORK_ONLY_NOTE}
    key_params_file = _save_key_params(params_output, args.output, args.key_params_output, stem, "job")
    md = generate_markdown(stem, "job", params_output, {}, test_cases, warnings)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    output_file = out_dir / ("%s.md" % stem)
    output_file.write_text(md, encoding="utf-8")
    print("[OK] Artifact saved: %s" % output_file, file=sys.stderr)
    print(json.dumps({
        "class": stem, "method": "job", "artifact_path": str(output_file), "key_params_path": str(key_params_file),
        "note": FRAMEWORK_ONLY_NOTE, "test_cases": test_cases,
        "summary": {k: len([tc for tc in test_cases if tc["prefix"] == k]) for k in ("happyPath", "invalidInput", "errorPath", "skipPath")}
                   | {"total": len(test_cases)},
        "cross_check_warnings": warnings}, ensure_ascii=False, indent=2))


SCHEDULED_KINDS = forms.kinds_of("scheduled")   # kind 만으로 충분: 이 게이트는 family 진입만 본다 — cron_main 1회 실행형은 뒤의 lifecycle·모드 검사(4c Task 14, spec §11)가 거른다


_EXTERNAL_SUFFIX_RE = re.compile(r"(Client|Gateway|Api|Adapter)$")
_URL_WORD_RE = re.compile(r"^(base-?url|endpoint-?url|url|base-?uri|uri|endpoint)$", re.IGNORECASE)
_URL_TAIL_RE = re.compile(r"(-base-url|-endpoint-url|-url|-base-uri|-uri|-endpoint|BaseUrl|Url|Uri)$")


def _short_external(name: str) -> str:
    """camel/Pascal 이름에서 Client|Gateway|Api|Adapter 접미사를 반복 제거(빈 문자열이 되면 직전 형태 유지)하고 첫 글자를 소문자로."""
    cur = name
    while True:
        nxt = _EXTERNAL_SUFFIX_RE.sub("", cur)
        if not nxt or nxt == cur:
            break
        cur = nxt
    return cur[:1].lower() + cur[1:]


def _kebab_to_camel(text: str) -> str:
    parts = [x for x in text.split("-") if x]
    return (parts[0] + "".join(x[:1].upper() + x[1:] for x in parts[1:])) if parts else ""


def _external_names(ei: dict) -> list:
    """external_isolation → errorPath 케이스용 짧은 외부 이름 목록 (순서 유지·중복 제거).

    `externals`(lock 모드, 클래스명)가 있으면 접미사를 떼고 소문자 시작(RateApiClient → rate).
    없으면 `url_properties` 에서 파생한다: 마지막 점 구간이 순수 URL 단어(base-url|url|endpoint-url|uri|…)면
    직전 구간을 이름으로(rate.base-url → rate), 아니면 마지막 구간에서 -url 류 꼬리를 뗀다(settlement.rate-url → rate).
    kebab → camel 후 클래스명과 같은 접미사 제거를 적용한다(payment-gateway.url → payment).
    """
    names = []
    for cls in (ei or {}).get("externals") or []:
        simple = str(cls).rsplit(".", 1)[-1]
        names.append(_short_external(simple))
    if not names:
        for prop in (ei or {}).get("url_properties") or []:
            segs = [x for x in str(prop).split(".") if x]
            if not segs:
                continue
            if len(segs) > 1 and _URL_WORD_RE.match(segs[-1]):
                base = segs[-2]
            else:
                base = _URL_TAIL_RE.sub("", segs[-1]) or segs[-1]
            camel = _kebab_to_camel(base)
            if camel:
                names.append(_short_external(camel))
    return list(dict.fromkeys(names))


def _event_callee(ev: dict) -> str:
    """`callee`("KafkaTemplate.send") — 없으면 find-external-calls 실제 형식 `type` + `methods_called[0]` 로 만든다."""
    if ev.get("callee"):
        return str(ev["callee"])
    methods = ev.get("methods_called") or []
    return "%s.%s" % (ev.get("type") or "", methods[0]) if methods else str(ev.get("type") or "")


def _event_publishes(external_calls) -> list:
    """find-external-calls 산출물에서 event_publish 항목을 모은다 (전체 출력 dict 또는 항목 리스트 모두 허용)."""
    if isinstance(external_calls, dict):
        items = list(external_calls.get("event_publishes") or []) + list(external_calls.get("external_calls") or [])
    else:
        items = list(external_calls or [])
    seen, out = set(), []
    for it in items:
        if isinstance(it, dict) and it.get("pattern") == "event_publish":
            key = (_event_callee(it), it.get("event_channel"))
            if key not in seen:
                seen.add(key)
                out.append(it)
    return out


def _target_text(t: dict) -> str:
    if (t or {}).get("kind") == "wiremock":
        return "wiremock %s %s%s" % (t.get("method"), t.get("url_property"), t.get("path_suffix") or "")
    return "%s%s" % ((t or {}).get("table"), (" WHERE " + t["predicate"]) if (t or {}).get("predicate") else "")


def _ms(value):
    try:
        return int(str(value).strip().rstrip("Ll"))
    except (TypeError, ValueError):
        return None


def build_resident_plan(bm: dict) -> tuple:
    """상주형(F6a) 진입점 (spec §5.2·§8.2): 발화 시각 대신 observe.target·min_effects 축. 주기 키가 있으면 주기 축소 케이스."""
    obs = bm.get("observe") or {}
    target = obs.get("target") or {}
    window, need = int(obs.get("window_s") or 60), int(obs.get("min_effects") or 1)
    method = (bm.get("start_method") or {}).get("method") or "run"
    short = re.sub(r"\W+", "_", method).strip("_")
    disabled = [c["name"] for c in bm.get("cohabitants") or [] if c.get("controllable")]
    uncontrolled = list(bm.get("cohabitants_uncontrolled") or [])
    cases = [{"id": "happyPath_%s_observed" % short, "prefix": "happyPath", "path": "property", "param": None,
              "condition": "TestSchema → startResident → awaitEffect(%s ≥ %d, %ds)" % (_target_text(target), need, window),
              "expected": {"await_effect": target, "min_effects": need, "window_s": window, "base_schema_unchanged": True,
                           "coexisting_effect_zero": disabled, "uncontrolled": uncontrolled},
              "source": "batch-map (resident_loop)"}]
    period = ((bm.get("loop") or {}).get("period") or {}).get("source")
    skip_note = ""
    if period:
        default_ms = _ms(period.get("default"))
        if period.get("unit") and str(period["unit"]).upper() != "MILLISECONDS":
            skip_note = "; periodShrink 생략: 주기 단위 %s 가 ms 가 아니라 축소 값을 ms 로 줄 수 없음" % period["unit"]
        elif default_ms is None or default_ms <= window * 1000:   # S-I3: 재정의 없이도 2회가 나오면 이 케이스는 실패할 수 없다
            skip_note = ("; periodShrink 생략: 기본 주기를 알 수 없음" if default_ms is None else
                         "; periodShrink 생략: 기본 주기 %d ms 가 관측 창 %d ms 이하" % (default_ms, window * 1000))
        else:
            shrink = "--%s=%d" % (period["key"], window * 1000 // 4)
            cases.append({"id": "periodShrink_%s_twice" % short, "prefix": "periodShrink", "path": "property", "param": None,
                          "condition": "%s → awaitEffect(%s ≥ 2, %ds)" % (shrink, _target_text(target), window),
                          "expected": {"await_effect": target, "min_effects": 2, "window_s": window, "period_override": shrink,
                                       "coexisting_effect_zero": disabled},
                          "source": "batch-map (resident_loop)"})
    note = "resident_loop: observe.target=%s; 무력화 불가 동거=%s%s" % (_target_text(target), ", ".join(uncontrolled) or "없음", skip_note)
    return cases, note


# ─── 4b: executor_task(F7·F8)·비 Boot quartz_job(F3·F5) (spec §8.4·§8.6·§11.1) ───
AGENT_PERIOD_MS = 2000            # 실패·대조군의 짧은 주기 (spec §8.6) — 런처 전용 토큰으로 전달 (plan Task 7 "주기 축소 채널")
AGENT_PERIOD_TOKEN = "--bbtg.agent.period-ms=%d"
AGENT_FIRE_TOKEN = "--bbtg.agent.fire=%s"
FAILURE_QUIET_PERIODS = 3         # 실패 쪽: 첫 시도 관측 뒤 3 × 주기 동안 추가 0
_MARKER_TABLE_RX = re.compile(r"(?i)marker|poison|fault|flag")
_ERROR_TABLE_RX = re.compile(r"(?i)error|fail")
_FAILING_APIS = ("executor", "timer")    # TaskScheduler 반복 작업은 Spring ErrorHandler 가 예외를 삼켜 계속 돈다 — 실패 시나리오 없음


def _case_token(text: str) -> str:
    return re.sub(r"\W+", "_", str(text or "")).strip("_") or "job"


def _assertable_disabled(bm: dict) -> list:
    """무력화한 동거 작업 중 효과 0 을 단언할 수 있는 것. 효과 테이블을 무력화 불가 동거 작업(controllable false)도 쓰면
    그 테이블 행 수는 무력화와 무관하게 늘 수 있으므로 뺀다(대소문자 무시) — forms-mixed LedgerPoller(mix_ledger)·LedgerLoop (Task 19 E2E-F10)."""
    def tables(c):
        return {str(t.get("name") or "").lower() for t in (c.get("effects") or {}).get("tables") or [] if t.get("name")}
    cohabs = bm.get("cohabitants") or []
    shared = set().union(*[tables(c) for c in cohabs if not c.get("controllable")])
    return [c["name"] for c in cohabs if c.get("controllable") and c.get("name") and not (tables(c) & shared)]


def _effect_expected(bm: dict, path: str, override_args, **extra) -> dict:
    """4b 상주 진입점 케이스의 공통 expected — trigger_path·min_effects·window_s·override_args (+agent 면 agent_period_ms)."""
    obs = bm.get("observe") or {}
    exp = {"trigger_path": path, "await_effect": obs.get("target") or {}, "min_effects": int(obs.get("min_effects") or 1),
           "window_s": int(obs.get("window_s") or 30), "override_args": list(override_args),
           "coexisting_effect_zero": _assertable_disabled(bm),
           "uncontrolled": list(bm.get("cohabitants_uncontrolled") or []), "baseline_delta": True, "base_schema_unchanged": True}
    if path == "agent":
        exp["agent_period_ms"] = None
    exp.update(extra)
    return exp


def _site_receiver(source_file: str, line) -> str:
    """등록 사이트 줄의 수신자 식별자 (`timer.<등록 메서드>(` → timer). 체인 둘째 줄이면 앞 줄의 식별자. 인라인 `new Timer(…)` 등은 ''."""
    try:
        lines = Path(source_file).read_text(encoding="utf-8").splitlines()
        text = lines[int(line) - 1]
    except (OSError, ValueError, TypeError, IndexError):
        return ""
    if text.lstrip().startswith(".") and int(line) >= 2:
        text = lines[int(line) - 2].rstrip() + text.strip()
    text = re.sub(r"\bthis\s*\.\s*", "", text)          # this.timer.<등록>( → timer.<등록>(
    m = re.search(r"(?:^|[^\w.$)])([A-Za-z_$][\w$]*)\s*\.\s*schedule\w*\s*\(", text)
    return m.group(1) if m else ""


def _timer_siblings(bm: dict) -> tuple:
    """같은 Timer 객체(같은 메서드·같은 수신자 변수)에 등록된 agent 무력화 동거 작업 (536c).
    반환 ([(cohabitant, agent site id)], 판정 근거 문장) — 근거는 계획 note 에 남긴다."""
    site = (bm.get("task") or {}).get("site") or bm.get("site") or {}
    src = bm.get("source_file") or ""
    recv = _site_receiver(src, site.get("line"))
    if not recv:
        return [], "대상 사이트 %s:%s 의 수신자가 변수가 아님(인라인 new Timer 등) — 같은 Timer 형제 없음" % (Path(src).name, site.get("line"))
    ids = {s.get("of"): s.get("id") for s in (bm.get("agent") or {}).get("sites") or [] if s.get("role") == "cohabitant"}
    out = []
    for c in bm.get("cohabitants") or []:
        cs = c.get("site") or {}
        if (str(c.get("trigger_kind") or "").startswith("timer.") and c.get("via") == "agent" and ids.get(c.get("name"))
                and (cs.get("class"), cs.get("method")) == (site.get("class"), site.get("method")) and _site_receiver(src, cs.get("line")) == recv):
            out.append((c, ids[c["name"]]))
    if out:
        return out, "같은 Timer 형제: 수신자 변수 %s (%s)" % (recv, ", ".join(c["name"] for c, _i in out))
    return out, "수신자 변수 %s 에 등록된 agent 무력화 Timer 동거 작업 없음 — 같은 Timer 형제 없음" % recv


def _write_tables(effects: dict) -> list:
    return [t["name"] for t in (effects or {}).get("tables") or [] if t.get("name") and (t.get("access") or "") != "read"]


def build_executor_plan(bm: dict) -> tuple:
    """executor_task(F7·F8) 등록 작업 (spec §8.4 표·§8.6·§11.1). 반환 (test_cases, note)."""
    t, task = bm.get("trigger") or {}, bm.get("task") or {}
    tkind = str(t.get("kind") or "")
    run = task.get("runnable") or {}
    sm = bm.get("start_method") or {}
    short = _case_token(sm.get("method") or run.get("method") or ((task.get("site") or {}).get("method")))
    base = list(t.get("overrides") or [])
    window = int((bm.get("observe") or {}).get("window_s") or 30)
    target = (bm.get("observe") or {}).get("target") or {}
    cases, notes = [], []

    def add(cid, prefix, path, condition, expected):
        cases.append({"id": cid, "prefix": prefix, "path": path, "param": None, "condition": condition, "expected": expected,
                      "source": "batch-map (executor_task)"})

    if tkind.endswith(".externalized"):
        path = "property"
        add("executorProperty_%s" % short, "happyPath", path, "%s → startResident → awaitEffect(%s)" % (" ".join(base) or "재정의 없음", _target_text(target)),
            _effect_expected(bm, path, base, assert_fired_within=True))
    elif tkind.endswith(".hardcoded"):
        path = "agent"
        add("executorAgent_%s" % short, "happyPath", path, "agent fire(첫 실행만 당김) → awaitEffect(기준선 대비 증가 ≥ N_R, %s)" % _target_text(target),
            _effect_expected(bm, path, base))
    else:
        return [], "unsupported: trigger.kind=%s — 테스트를 생성하지 않는다" % (tkind or "없음")

    # periodShrink (4a E-3): 주기 키가 ms 로 재정의 가능하고 기본 주기가 관측 창보다 길 때만 — 재정의가 안 먹으면 창 안 2회가 불가능해야 실패할 수 있다
    period = task.get("period") or {}
    period_override = t.get("period_override")
    if path == "property":
        default_ms = period.get("default_ms")
        if not period_override:
            notes.append("periodShrink 생략: 주기가 ms 단위 설정값이 아님")
        elif not isinstance(default_ms, int) or default_ms <= window * 1000:
            notes.append("periodShrink 생략: 기본 주기를 알 수 없음" if not isinstance(default_ms, int) else
                         "periodShrink 생략: 기본 주기 %d ms 가 관측 창 %d ms 이하" % (default_ms, window * 1000))
        else:
            shrink = period_override.replace("${PERIOD_MS}", str(window * 1000 // 4))
            add("periodShrink_%s" % short, "periodShrink", path, "%s → awaitEffect(%s ≥ 2, %ds)" % (shrink, _target_text(target), window),
                _effect_expected(bm, path, base + [shrink], min_effects=2, period_override=shrink))

    # 실패 시나리오·대조군 (spec §8.6 536b·c): 대상이 시도 기록 테이블에 쓰고 오류 표식 테이블을 읽을 때
    api = task.get("api") or t.get("api")
    attempt = target.get("table") if target.get("kind") == "db_write" and "insert" in (target.get("access") or "") else None
    markers = [x["name"] for x in (bm.get("effects") or {}).get("tables") or [] if x.get("access") == "read" and _MARKER_TABLE_RX.search(x.get("name") or "")]
    if not (attempt and markers):
        notes.append("실패·대조군 생략: 시도 기록(INSERT 대상)·오류 표식(읽기) 테이블 쌍이 없음")
        return cases, "; ".join(notes)
    if api not in _FAILING_APIS:
        notes.append("실패·대조군 생략: %s 반복 작업은 예외 뒤에도 계속 실행된다(Spring ErrorHandler)" % api)
        return cases, "; ".join(notes)
    siblings, why = _timer_siblings(bm) if api == "timer" else ([], None)
    if why:
        notes.append(why)
    if path == "agent":
        fast = [AGENT_PERIOD_TOKEN % AGENT_PERIOD_MS]
        agent_ms = AGENT_PERIOD_MS
    elif period_override:
        fast = [period_override.replace("${PERIOD_MS}", str(AGENT_PERIOD_MS))] + ([AGENT_PERIOD_TOKEN % AGENT_PERIOD_MS] if siblings else [])
        agent_ms = AGENT_PERIOD_MS if siblings else None
    else:
        notes.append("실패·대조군 생략: 주기를 %d ms 로 줄일 경로가 없음(주기 키 없음)" % AGENT_PERIOD_MS)
        return cases, "; ".join(notes)
    quiet = FAILURE_QUIET_PERIODS * AGENT_PERIOD_MS // 1000
    common = {"marker_table": markers[0], "attempt_table": attempt, "period_ms": AGENT_PERIOD_MS, "agent_period_ms": agent_ms}
    if siblings:
        sib, sid = siblings[0]
        sib_tables = _write_tables(sib.get("effects"))
        args = base + fast + [AGENT_FIRE_TOKEN % sid]
        zero = [n for n in _effect_expected(bm, path, [])["coexisting_effect_zero"] if n != sib["name"]]
        sib_common = dict(common, sibling=sib["name"], sibling_effect=sib_tables[0] if sib_tables else None, coexisting_effect_zero=zero)
        add("timerSiblingStopsOnFailure_%s" % short, "errorPath", path,
            "%s 행 setup → 같은 Timer 형제(%s) fire·주기 %dms → %s 시도 관측 뒤 %ds 동안 형제 효과 증가 0" % (markers[0], sib["name"], AGENT_PERIOD_MS, attempt, quiet),
            _effect_expected(bm, path, args, **dict(sib_common, marker_present=True, quiet_s=quiet, sibling_increase=0)))
        add("timerSiblingControl_%s" % short, "happyPath", path,
            "표식 없음 → 같은 Timer 형제(%s) 효과가 창 안 ≥ 2 (대조군)" % sib["name"],
            _effect_expected(bm, path, args, **dict(sib_common, marker_present=False, min_effects=2)))
    else:
        args = base + fast
        add("failureStops_%s" % short, "errorPath", path,
            "%s 행 setup → 주기 %dms → %s 첫 시도 관측 뒤 %ds 동안 추가 시도 0 (예외로 이후 실행 중단)" % (markers[0], AGENT_PERIOD_MS, attempt, quiet),
            _effect_expected(bm, path, args, **dict(common, marker_present=True, quiet_s=quiet, additional_attempts=0)))
        add("failureControl_%s" % short, "happyPath", path, "표식 없음 → 주기 %dms → %s 창 안 ≥ 2 (대조군)" % (AGENT_PERIOD_MS, attempt),
            _effect_expected(bm, path, args, **dict(common, marker_present=False, min_effects=2)))
    return cases, "; ".join(notes)


def quartz_shared_store_peers(bm: dict) -> list:
    """같은 테이블 접두의 JDBC JobStore 를 쓰는 다른 SCHED_NAME 스케줄러 (spec §11.1 sharedStoreIsolation).

    batch-map 하나만으로 정한다 — 동거 항목 `quartz`의 sched_name·job_store_type·table_prefix(inspect-batch 가 기록).
    index.json 같은 batch-map 밖 산출물에 기대지 않으므로 `--list --no-save` 여부와 무관하게 같은 계획이 나온다.
    저장 정보가 없는 동거 항목은 peer 로 보지 않는다(모르는 저장소를 공유로 단정하지 않는다)."""
    q = bm.get("quartz") or {}
    mine, prefix = q.get("sched_name"), q.get("table_prefix") or "QRTZ_"
    if (bm.get("trigger") or {}).get("kind") != "quartz.jdbc" or not mine:
        return []
    peers = set()
    for c in bm.get("cohabitants") or []:
        cq = c.get("quartz") if isinstance(c, dict) else None
        if not isinstance(cq, dict) or not cq.get("sched_name") or cq["sched_name"] == mine:
            continue
        if cq.get("job_store_type") == "jdbc" and (cq.get("table_prefix") or "QRTZ_") == prefix:
            peers.add(cq["sched_name"])
    return sorted(peers)


def build_nonboot_quartz_plan(bm: dict, peers=None) -> tuple:
    """비 Boot Quartz Job (F3·F5, spec §8.4 표·§8.2·§8.6 536a). 반환 (test_cases, note). peers 를 주지 않으면 batch-map 에서 정한다."""
    if peers is None:
        peers = quartz_shared_store_peers(bm)
    t, q = bm.get("trigger") or {}, bm.get("quartz") or {}
    job = _case_token(str(q.get("job_key") or bm.get("name") or "job").split(".", 1)[-1])
    base = list(t.get("overrides") or [])
    target = (bm.get("observe") or {}).get("target") or {}
    cases, notes = [], []

    def add(cid, prefix, path, condition, expected):
        cases.append({"id": cid, "prefix": prefix, "path": path, "param": None, "condition": condition, "expected": expected,
                      "source": "batch-map (quartz_job non-Boot)"})

    sched = {"sched_name": q.get("sched_name"), "job_key": q.get("job_key"), "trigger_key": q.get("trigger_key"), "table_prefix": q.get("table_prefix") or "QRTZ_"}
    primary = None
    for p in t.get("paths") or []:
        if p == "jdbc_nudge":
            add("quartzNudge_%s" % job, "happyPath", p,
                "준비(④ QRTZ_TRIGGERS 행) → nudge(SCHED_NAME=%s, %s) → awaitEffect(%s) + firedTriggers(schedName)" % (q.get("sched_name"), q.get("trigger_key"), _target_text(target)),
                _effect_expected(bm, p, base, fired_triggers_sched=q.get("sched_name"), **sched))
        elif p == "property":
            add("quartzProperty_%s" % job, "happyPath", p, "%s(fireAt = 기동 + fire_lead_s) → awaitEffect(%s) + assertFiredWithin" % (" ".join(base), _target_text(target)),
                _effect_expected(bm, p, base, assert_fired_within=True, **sched))
        elif p == "agent":
            add("quartzAgent_%s" % job, "happyPath", p, "agent quartz_fire(%s/%s) → awaitEffect(기준선 대비 증가 ≥ N_R, %s)" % (q.get("sched_name"), q.get("job_key"), _target_text(target)),
                _effect_expected(bm, p, base, **sched))
        else:
            continue
        primary = primary or p
    if primary is None:
        return [], "unsupported: %s — 테스트를 생성하지 않는다" % (t.get("unsupported_reason") or "경로 없음")
    if peers:
        peer_tables = sorted({tb for c in bm.get("cohabitants") or [] if ((c.get("quartz") or {}).get("sched_name") in peers)
                              for tb in _write_tables(c.get("effects"))})
        add("sharedStoreIsolation_%s" % job, "happyPath", primary,
            "같은 접두 %s 를 쓰는 다른 스케줄러 %s — 대상만 당겨지고 그 Job 효과 0 (사후 단언)" % (sched["table_prefix"], ", ".join(peers)),
            _effect_expected(bm, primary, base, peer_schedulers=list(peers), peer_effect_zero=peer_tables, **sched))
    # 536a: 입력(읽기) 테이블의 오류 표식 행 → JobExecutionException — 업무 행 롤백, 오류 기록 1행, 외부 호출 0
    reads = [x["name"] for x in (bm.get("effects") or {}).get("tables") or [] if x.get("access") == "read"]
    errors = [x for x in (bm.get("observe") or {}).get("others") or [] if _ERROR_TABLE_RX.search(str(x))]
    if reads and errors and target.get("table"):
        urls = list((bm.get("effects") or {}).get("url_properties") or [])
        add("jobFailure_%s" % job, "errorPath", primary,
            "%s 에 오류 표식 행 setup → 실행 → %s 불변(롤백)·%s 1행·외부 호출 0" % (reads[0], target["table"], errors[0]),
            _effect_expected(bm, primary, base, input_table=reads[0], error_table=errors[0], error_rows=1, target_unchanged=target["table"],
                             external_calls={u: 0 for u in urls}, marker="입력 행의 오류 표식 컬럼(DDL 확인)", **sched))
    else:
        notes.append("jobFailure 생략: 입력(읽기) 테이블과 오류 기록 테이블(observe.others) 쌍이 없음")
    return cases, "; ".join(notes)


# ─── 4c: cron_main(F9) — 상주형(scheduled 모드)·1회 실행형(batch 모드) (spec §9·§11) ───
CRON_MAIN_LIFECYCLE_BY_MODE = {"scheduled": "resident", "batch": "terminating"}
CRON_MAIN_MODE_ERROR = "cron_main lifecycle %s not plannable with --entry-kind %s"
CRON_LIB_SCHEDULERS = ("cron-utils", "cron4j")
NOTE_HAND_ROLLED_CAUGHT = "failure continuation not observable for hand_rolled caught loop"
NOTE_HANDLING_UNKNOWN = "failure case not generated: exception handling unknown"
NOTE_EXTERNALIZED_CRON = "failure continuation not observable for externalized %s entry (fires once)"    # R-6
NOTE_NO_MARKER = "failure case not generated: no marker table (read table matching marker|poison|fault|flag)"


class CronMainModeError(ValueError):
    """cron_main lifecycle 과 --entry-kind 가 어긋남 (spec §11) — CLI 는 stderr + exit 2."""


def cron_main_mode_error(bm: dict, mode: str):
    """상주형은 scheduled 모드에서만, 1회 실행형은 batch 모드에서만 계획한다. 어긋나면 오류 문구, 맞으면 None.
    lifecycle 이 없거나 다른 값이면 어느 모드에도 맞지 않는다(fail closed)."""
    lifecycle = bm.get("lifecycle")
    if CRON_MAIN_LIFECYCLE_BY_MODE.get(mode) == lifecycle:
        return None
    return CRON_MAIN_MODE_ERROR % (lifecycle, mode)


def _cron_main_short(bm: dict) -> str:
    """케이스 접미 <m> = 엔트리 이름 `<main FQN>#<job method>@<k>` 의 작업 메서드 (1회 실행형 start_method 는 main 이므로 이름을 쓴다)."""
    name = str(bm.get("name") or "")
    if "#" in name:
        return _case_token(name.split("#", 1)[1].split("@", 1)[0])
    return _case_token((bm.get("start_method") or {}).get("method"))


def _cron_main_tables(bm: dict) -> tuple:
    """(표식 테이블 | None, 시도 기록 테이블 | None) — 4b `_MARKER_TABLE_RX`·`_ERROR_TABLE_RX` 규칙.
    시도 기록은 쓰기 테이블 중 오류·실패 기록 테이블, 없으면 대상 효과(observe.target) 테이블 (spec §9 끝 문단)."""
    tables = (bm.get("effects") or {}).get("tables") or []
    markers = [x["name"] for x in tables if x.get("name") and x.get("access") == "read" and _MARKER_TABLE_RX.search(x["name"])]
    errors = [x["name"] for x in tables if x.get("name") and (x.get("access") or "") != "read" and _ERROR_TABLE_RX.search(x["name"])]
    target = (bm.get("observe") or {}).get("target") or {}
    attempt = errors[0] if errors else (target.get("table") if target.get("kind") == "db_write" else None)
    return (markers[0] if markers else None), attempt


def _cron_main_failure_code(mapping: dict):
    """1회 실행형 실패 케이스의 기대 종료 코드: 가장 작은 비0 리터럴 `System.exit(<n>)`, 없으면 잡히지 않은 예외 1, 그것도 없으면 None."""
    literal = sorted(int(k) for k, v in (mapping or {}).items() if str(k).lstrip("-").isdigit() and int(k) != 0 and str(v).startswith("System.exit("))
    if literal:
        return literal[0]
    return 1 if "1" in (mapping or {}) else None


def _cron_main_cases(bm: dict, mode: str) -> tuple:
    """cron_main 케이스 (spec §11 이름·§9 실패 표·R-6·R-7). 반환 (test_cases, notes 목록). 모드 불일치는 CronMainModeError."""
    err = cron_main_mode_error(bm, mode)
    if err:
        raise CronMainModeError(err)
    t = bm.get("trigger") or {}
    tkind = str(t.get("kind") or "")
    scheduler = bm.get("scheduler")
    handling = (bm.get("job") or {}).get("exception_handling") or "unknown"
    short = _cron_main_short(bm)
    base = list(t.get("overrides") or [])           # placeholder(${FIRE_CRON_UNIX}·${FIRE_TIME} …) 는 런처가 치환 — 그대로 싣는다
    target = (bm.get("observe") or {}).get("target") or {}
    cases, notes = [], []

    def add(cid, prefix, path, condition, expected):
        cases.append({"id": cid, "prefix": prefix, "path": path, "param": None, "condition": condition, "expected": expected,
                      "source": "batch-map (cron_main)"})

    marker, attempt = _cron_main_tables(bm)
    if mode == "batch":                              # 1회 실행형 (spec §8.2·§9 one_shot 행)
        iso = (bm.get("isolation") or {}).get("mode")
        mapping = (bm.get("exit_code") or {}).get("mapping") or {}
        urls = list((bm.get("effects") or {}).get("url_properties") or [])
        obs = bm.get("observe") or {}
        common = {"trigger_path": "oneshot", "override_args": base, "await_effect": target, "min_effects": int(obs.get("min_effects") or 1),
                  "window_s": int(obs.get("window_s") or 30), "isolation": iso, "base_schema_unchanged": True}
        add("oneShot_%s" % short, "happyPath", "oneshot", "setup → launchPlainMain → 종료 코드 0 + %s ≥ %d" % (_target_text(target), common["min_effects"]),
            dict(common, exit_code=0, exit_label=mapping.get("0", "success"), external_calls={u: 1 for u in urls}, marker_present=False))
        code = _cron_main_failure_code(mapping)
        if handling == "unknown":                    # spec §9 "어느 것이든 · unknown" — 1회 실행형도 실패 케이스 없음
            notes.append(NOTE_HANDLING_UNKNOWN)
        elif not marker:
            notes.append(NOTE_NO_MARKER)
        elif code is None:
            notes.append("failure case not generated: exit_code.mapping has no non-zero code")
        else:
            fail_common = {k: v for k, v in common.items() if k != "await_effect"}    # Ruling T14-c: target_unchanged 가 판정 — 효과 대기 없음
            add("oneShotFailure_%s" % short, "errorPath", "oneshot",
                "%s 행 setup → launchPlainMain → 종료 코드 %d, %s 불변(롤백), 외부 호출 0" % (marker, code, target.get("table")),
                dict(fail_common, min_effects=0, exit_code=code, exit_label=mapping.get(str(code)), marker_table=marker, marker_present=True,
                     target_unchanged=target.get("table"), external_calls={u: 0 for u in urls},
                     error_table=attempt if attempt and attempt != target.get("table") else None))
        return cases, notes

    # 상주형 — 트리거 경로별 기본 케이스 (spec §6.1·§11)
    agent_sites = [s for s in (bm.get("agent") or {}).get("sites") or [] if s.get("role") == "target"]
    action = agent_sites[0].get("action") if agent_sites else None
    clock = None
    if tkind in ("cronutils.externalized", "cron4j.externalized"):
        path, cid = "property", "cronProperty_%s" % short
        first = _effect_expected(bm, path, base, assert_fired_within=True)
        cond = "%s → startResident → assertFiredWithin + awaitEffect(%s)" % (" ".join(base) or "재정의 없음", _target_text(target))
    elif tkind in ("cronutils.hardcoded", "cron4j.hardcoded"):
        if not action:
            return [], ["unsupported: trigger.kind=%s 인데 agent 대상 사이트가 없음 — 테스트를 생성하지 않는다" % tkind]
        path, cid = "agent", "cronAgent_%s" % short
        first = _effect_expected(bm, path, base, agent={"action": action, "period_ms": None}, increase_only=True, min_effects=1)
        cond = "agent %s(첫 발화만 당김) → awaitEffect(기준선 대비 증가 ≥ 1, %s)" % (action, _target_text(target))
    elif tkind == "clock.externalized":
        path, cid = "property", "clockProperty_%s" % short
        first = _effect_expected(bm, path, base, assert_fired_within=True)
        cond = "%s → startResident → assertFiredWithin + awaitEffect(%s)" % (" ".join(base) or "재정의 없음", _target_text(target))
    elif tkind == "clock.hardcoded":
        ac = (bm.get("agent") or {}).get("clock") or {}
        if not (ac.get("target") and ac.get("scope") and ac.get("lead_ms") is not None):
            return [], ["unsupported: trigger.kind=clock.hardcoded 인데 agent.clock 이 없음 — 테스트를 생성하지 않는다"]
        clock = {"target": ac["target"], "scope": list(ac["scope"]), "lead_eff": ac["lead_ms"]}
        path, cid = "agent", "clockShift_%s" % short
        first = _effect_expected(bm, path, base, clock=clock, increase_only=True, min_effects=1)
        cond = "agent 시계 이동(target %s, lead %s ms) → awaitEffect(기준선 대비 증가 ≥ 1, %s)" % (clock["target"], clock["lead_eff"], _target_text(target))
    else:
        return [], ["unsupported: trigger.kind=%s — 테스트를 생성하지 않는다" % (tkind or "없음")]
    add(cid, "happyPath", path, cond, first)

    # 실패 관측 (spec §9 + R-6·R-7) — 생성하지 않는 행은 notes 에 사유를 남긴다(조용한 누락 금지)
    if handling == "unknown":
        notes.append(NOTE_HANDLING_UNKNOWN)
        return cases, notes
    if scheduler in CRON_LIB_SCHEDULERS and tkind.endswith(".externalized"):
        notes.append(NOTE_EXTERNALIZED_CRON % scheduler)
        return cases, notes
    if scheduler == "hand_rolled" and handling != "propagates":
        notes.append(NOTE_HAND_ROLLED_CAUGHT)
        return cases, notes
    if not marker:
        notes.append(NOTE_NO_MARKER)
        return cases, notes
    common = {"marker_table": marker, "attempt_table": attempt}
    if clock:
        common["clock"] = clock
    if scheduler in CRON_LIB_SCHEDULERS:
        period_s = AGENT_PERIOD_MS // 1000
        quiet = FAILURE_QUIET_PERIODS * period_s
        args = base + [AGENT_PERIOD_TOKEN % AGENT_PERIOD_MS]
        lib = dict(common, agent={"action": action, "period_ms": AGENT_PERIOD_MS}, period_ms=AGENT_PERIOD_MS, agent_period_ms=AGENT_PERIOD_MS)
        if scheduler == "cron4j" or handling == "caught":        # cron4j 는 라이브러리가 예외를 잡는다(항상 caught)
            add("failureContinues_%s" % short, "errorPath", path,
                "%s 행 setup → %s·주기 %dms → 실패 뒤 %ds 동안 %s 다음 시도 ≥ 1 (루프 지속)" % (marker, action, AGENT_PERIOD_MS, quiet, attempt),
                _effect_expected(bm, path, args, **dict(lib, marker_present=True, continue_s=quiet, additional_attempts_min=1)))
        else:                                                     # cron-utils propagates: 예외가 루프·JVM 을 끝낸다
            add("failureStops_%s" % short, "errorPath", path,
                "%s 행 setup → %s·주기 %dms → %s 첫 시도 뒤 %ds 추가 0 + 컨테이너 종료·종료 코드 ≠ 0" % (marker, action, AGENT_PERIOD_MS, attempt, quiet),
                _effect_expected(bm, path, args, **dict(lib, marker_present=True, quiet_s=quiet, additional_attempts=0,
                                                        expect_container_exit=True, expect_exit_nonzero=True)))
        add("failureControl_%s" % short, "happyPath", path, "표식 없음 → %s·주기 %dms → %s 창 안 ≥ 2 (대조군)" % (action, AGENT_PERIOD_MS, attempt),
            _effect_expected(bm, path, args, **dict(lib, marker_present=False, min_effects=2)))
    else:                                                         # hand_rolled propagates: 1회 발화 → 프로세스 종료가 중단의 직접 증거
        add("failureStops_%s" % short, "errorPath", path,
            "%s 행 setup → 1회 발화(%s) → 컨테이너 종료·종료 코드 ≠ 0" % (marker, "시계 이동" if clock else " ".join(base)),
            _effect_expected(bm, path, base, **dict(common, marker_present=True, expect_container_exit=True, expect_exit_nonzero=True)))
        add("failureControl_%s" % short, "happyPath", path, "표식 없음 → 1회 발화 → %s ≥ 1 + 컨테이너 계속 실행 (대조군)" % attempt,
            _effect_expected(bm, path, base, **dict(common, marker_present=False, min_effects=1, expect_running=True)))
    return cases, notes


def build_cron_main_plan(bm: dict, mode: str) -> tuple:
    """cron_main(F9) 진입점 (spec §11). mode = plan-tests --entry-kind(scheduled|batch). 반환 (test_cases, note).
    상주형은 scheduled, 1회 실행형은 batch 에서만 — 어긋나면 CronMainModeError."""
    cases, notes = _cron_main_cases(bm, mode)
    return cases, "; ".join(notes)


def _require_cron_main_mode(bm: dict, mode: str) -> None:
    err = cron_main_mode_error(bm, mode)
    if err:
        print("[plan-tests] " + err, file=sys.stderr)
        sys.exit(2)


def _emit_cron_main_plan(bm: dict, args, mode: str) -> None:
    """cron_main — 소스 분석 없이 batch-map 만으로 계획을 저장·출력한다 (notes 는 목록으로도 싣는다)."""
    test_cases, notes = _cron_main_cases(bm, mode)
    note = "; ".join(notes)
    stem = bm.get("file_stem") or bm.get("name") or "cron-main"
    class_name = bm.get("pascal_name") or stem
    method = _cron_main_short(bm)
    warnings = [{"category": "Bean Validation",
                 "message": "Bean Validation 미적용 — main 크론 진입점은 인자가 없고 입력은 테이블 상태로 주입된다",
                 "source_skill": "plan-tests"}]
    params_output = {"class": class_name, "method": method, "input_params": [], "parameters": [], "note": note}
    key_params_file = _save_key_params(params_output, args.output, args.key_params_output, class_name, method)
    md = generate_markdown(class_name, method, params_output, {}, test_cases, warnings)
    if notes:
        md += "\n## 비고\n\n" + "\n".join("- %s" % n for n in notes) + "\n"
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    output_file = out_dir / ("%s.md" % stem)
    output_file.write_text(md, encoding="utf-8")
    print("[OK] Artifact saved: %s" % output_file, file=sys.stderr)
    summary = {k: len([tc for tc in test_cases if tc["prefix"] == k]) for k in ("happyPath", "errorPath")}
    summary["total"] = len(test_cases)
    print(json.dumps({
        "class": class_name, "method": method, "entry": bm.get("name"), "mode": mode, "artifact_path": str(output_file),
        "key_params_path": str(key_params_file), "note": note, "notes": notes, "test_cases": test_cases, "summary": summary,
        "cross_check_warnings": warnings}, ensure_ascii=False, indent=2))


def _src_java_root(source_file: str, layout=_UNSET):
    """source_file 의 소스 루트를 찾는다.
    레이아웃(4d)이 있으면 그 모듈의 source_roots 중 파일을 품은 것(리소스 루트의 XML 이면 그 모듈의 source_roots[0]).
    없으면 지금 규칙(src/main/java; XML Job(F2)은 src/main/resources/… 이므로 형제 java 디렉터리 — S-I1) + M-I6 보강:
    (a) src/java 조상(multimodule batch-app), (b) src 조상이고 그 부모가 Ant·Eclipse 프로젝트 루트 표지를 가질 때(legacy-ant·legacy-eclipse)."""
    if layout is _UNSET:
        layout = _ACTIVE_LAYOUT
    p = Path(source_file).resolve()
    if layout is not None:
        found = _layout_src_root(p, layout)
        if found is not None:
            return found
    for anc in [p] + list(p.parents):
        parent_name = anc.parent.name
        if anc.name == "java" and parent_name == "main":
            return anc
        if anc.name == "java" and parent_name == "src":                    # (a)
            return anc
        if anc.name == "main" and parent_name == "src" and (anc / "java").is_dir():
            return anc / "java"
        if anc.name != "java" and parent_name == "src" and (anc.parent / "java").is_dir() and anc != p:     # src/res/jobs.xml → 형제 src/java
            return anc.parent / "java"
        if anc.name == "src" and has_legacy_build_marker(anc.parent):   # (b) Ant·Eclipse 프로젝트 루트 표지
            return anc / "java" if p.suffix == ".xml" and (anc / "java").is_dir() else anc
    return None


def _layout_src_root(path: Path, layout):
    """레이아웃 모듈 중 path 를 품은 소스 루트, 리소스 루트 안이면 그 모듈의 source_roots[0]."""
    for module in layout.modules:
        base = module.root(layout.root)
        for relative in module.source_roots:
            root = (base / relative).resolve()
            if root == path or root in path.parents:
                return root
    for module in layout.modules:
        base = module.root(layout.root)
        for relative in module.resource_roots:
            root = (base / relative).resolve()
            if (root == path or root in path.parents) and module.source_roots:
                return (base / module.source_roots[0]).resolve()
    return None


def _skip_unsupported(bm: dict) -> bool:
    """REQ-503c: generation=unsupported 진입점은 케이스를 만들지 않고 건너뜀 목록·사유를 출력한다."""
    if bm.get("generation") != "unsupported":
        return False
    print(json.dumps({"class": bm.get("pascal_name") or bm.get("name"), "test_cases": [],
                      "skipped": [{"name": bm.get("name"), "reasons": list(bm.get("generation_reasons") or [])}],
                      "summary": {"total": 0}, "note": "generation=unsupported — 테스트를 생성하지 않는다"}, ensure_ascii=False, indent=2))
    return True


def build_scheduled_plan(bm: dict, external_calls=None, peers=None) -> tuple:
    """스케줄/Quartz 진입점 케이스 (spec §4.6). 반환 (test_cases, note).

    external_calls: find-external-calls 산출물(선택). KafkaTemplate event_publish 가 있으면 scheduledPublish_<method> 를 만들고,
    RabbitTemplate 이면 케이스 없이 note "관측 미지원 — DB 단언만" 을 남긴다 (spec §6, REQ-252a/d).
    peers: (4b 비 Boot Quartz JDBC) 같은 테이블 접두를 쓰는 다른 SCHED_NAME 목록 — 생략하면 batch-map 동거 항목에서 정한다.
    """
    if bm.get("kind") == "cron_main":                 # 4c (spec §11): 상주형만 — 1회 실행형은 batch 모드
        return build_cron_main_plan(bm, "scheduled")
    if bm.get("kind") == "resident_loop":
        return build_resident_plan(bm)
    if bm.get("kind") == "executor_task":
        return build_executor_plan(bm)
    if bm.get("kind") == "quartz_job" and forms.is_nonboot(bm):
        return build_nonboot_quartz_plan(bm, peers)
    t = bm.get("trigger") or {}
    paths = list(t.get("paths") or [])
    if not paths:
        return [], "unsupported: %s — 테스트를 생성하지 않는다 (inspect-batch 경고 참조)" % (t.get("unsupported_reason") or "경로 없음")
    prefer = t.get("prefer") or "inject"
    iso = (bm.get("isolation") or {}).get("mode", "db_per_test")
    sm = bm.get("start_method") or {}
    method = sm.get("method") or "run"
    short = re.sub(r"\W+", "_", method).strip("_")
    is_quartz = bm.get("kind") == "quartz_job"
    tables = [x["name"] for x in (bm.get("parallel_safety") or {}).get("tables", [])]
    cases = []
    notes = []
    # prefer=property 면 주입 경로 케이스를 전혀 만들지 않는다 (spec §2.1 rule 2)
    use_inject = "inject" in paths and prefer != "property"

    def add(cid, prefix, path, condition, expected):
        cases.append({"id": cid, "prefix": prefix, "path": path, "param": None, "condition": condition,
                      "expected": expected, "source": "batch-map (scheduled)"})

    if is_quartz:
        name = bm["quartz"]["job_key"].split(".")[-1]
        if use_inject:
            add("quartzHappyPath_%s_invoke" % name, "happyPath", "inject",
                "대상 행 setup 후 InvokeLauncher(bbtg.quartz.trigger=%s)" % bm["quartz"]["job_key"],
                {"invoke_ok": True, "db_assertions": tables, "trigger_state_restored": True})
            add("triggerStateRestored_%s" % name, "happyPath", "inject",
                "호출 전 %sTRIGGERS 상태 스냅샷 후 InvokeLauncher(bbtg.quartz.trigger=%s)" % ((bm["quartz"].get("table_prefix") or "QRTZ_"), bm["quartz"]["job_key"]),
                {"invoke_ok": True, "trigger_state_restored": True, "note": "빈 스키마는 트리거 행이 없다 — 1회 호출로 job store 를 채운 뒤 스냅샷 (pause/resume 복원 확인)"})
        if "property" in paths:
            add("quartzHappyPath_%s_property" % name, "happyPath", "property",
                "setup → ScheduledLauncher.start(${FIRE_CRON_QUARTZ}) → awaitDb", {"await_db": tables})
        if "jdbc_nudge" in paths:
            add("quartzJdbcNudge_%s" % name, "happyPath", "jdbc_nudge",
                "start → QuartzMeta.awaitTriggerRow → nudgeTrigger → awaitDb (Should, best-effort)",
                {"await_db": tables, "note": "5회 중 ≥4회 green 허용 — flake 율 기록"})
    else:
        # F6c 대상 + F7 동거(injection.mode=agent): InvokeLauncher 가 agent 로 동거를 suppress 한다 — 무력화 효과 0 을 계획에 싣는다(2차 batch-map 은 키 없음 → 그대로)
        inj_zero = {"coexisting_effect_zero": _assertable_disabled(bm)} if (bm.get("injection") or {}).get("mode") == "agent" else {}
        if use_inject:
            add("happyPath_%s_invoke" % short, "happyPath", "inject",
                "대상 행 n건 setup 후 InvokeLauncher.launch(…#%s)" % method, {"invoke_ok": True, "db_assertions": tables, **inj_zero})
        if "property" in paths:
            add("happyPath_%s_property" % short, "happyPath", "property",
                "setup → ScheduledLauncher.start(overrides) → awaitDb → 1회 처리 흔적",
                {"await_db": tables, "note": "exactly-once 는 주기 1회분 추가 대기 후 측정; 흔적 컬럼 없으면 note"})
        inj_or_prop = "inject" if use_inject else "property"
        # "대상 0행" 은 대상이 읽는 테이블이 있을 때만 정의된다 — insert 전용(입력 없는 작업: RATE_CACHE·REPORT 쓰기만)은 항상 쓰므로 만들지 않는다
        ps_tables = (bm.get("parallel_safety") or {}).get("tables")
        if ps_tables is None:
            notes.append("noTarget 미생성: batch-map parallel_safety.tables 없음 — 입력 테이블을 읽는지 판정할 수 없다(inspect-batch 재실행 권장)")
        elif any((x.get("access") or "") != "insert" for x in ps_tables):
            add("noTarget_%s" % short, "happyPath", inj_or_prop, "대상 0행", {"invoke_ok": True, "db_unchanged": tables, **(inj_zero if use_inject else {})})
        if bm.get("shedlock") and use_inject:
            udt = (bm.get("shedlock") or {}).get("using_db_time")
            lock_until = "NOW(3) + INTERVAL 10 MINUTE" if udt else "UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE"
            add("lockHeld_%s" % short, "lockHeld", "inject",
                "INSERT INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('%s', %s, %s, 'other-node') 선점 후 InvokeLauncher"
                % (bm["shedlock"]["name"], lock_until, lock_until.replace(" + INTERVAL 10 MINUTE", "")),
                {"invoke_ok": True, "lock_row_unchanged": True, "db_unchanged": tables,
                 "note": "ShedLock skip 은 예외가 아님 — DB 불변으로 판정 (주입 경로 전용)"})
        ei = bm.get("external_isolation") or {}
        for ext in _external_names(ei):
            add("errorPath_%s_%s" % (short, ext), "errorPath", inj_or_prop, "WireMock %s 5xx" % ext,
                {"invoke_error": True, "exception_fqn": "실측 후 확정", "db_unchanged": tables} if inj_or_prop == "inject"
                else {"db_unchanged": tables, "note": "프로퍼티 경로 역단언은 타임아웃 기반 — 한계"})
        if sm.get("async") and use_inject:
            add("asyncPath_%s" % short, "happyPath", "inject", "@Async 대상 — 호출기 드레인 후 종료",
                {"invoke_ok": True, "async": True, "db_assertions": tables, "note": "awaitDb 필수(드레인 불가 실행기 대비)"})
    # SKILL 규칙 12: coexisting[] 에 외부화된 작업이 있으면 주입 경로로 호출하고 그 작업들이 쓰는 테이블이 불변임을 단언한다
    ext = [c.get("name") for c in (bm.get("coexisting") or []) if str(c.get("trigger") or "").endswith("externalized") or c.get("cron") is None]
    if ext and use_inject:
        cname = name if is_quartz else short
        add("noInterference_%s" % cname, "happyPath", "inject", "주입 경로 호출 (동거 외부화 작업: %s)" % ", ".join(ext),
            {"invoke_ok": True, "coexisting_unchanged": ext, "note": "동거 작업이 쓰는 테이블 불변 (no-op 스케줄러·Quartz 일시정지 확인)"})
    pub_name = name if is_quartz else short
    for ev in _event_publishes(external_calls):
        callee = _event_callee(ev)
        channel = ev.get("event_channel") or "?"
        if callee.startswith("KafkaTemplate") and use_inject:
            add("scheduledPublish_%s" % pub_name, "happyPath", "inject",
                "subscribe(%s) → 주입 호출(InvokeLauncher) → awaitRecord(tid 범위 setup 값 포함)" % channel,
                {"invoke_ok": True, "published_to": channel, "probe": "KafkaProbe", "db_assertions": tables,
                 "note": "페이로드 단언 + DB 상태 단언(SB2) 병행"})
        elif callee.startswith("RabbitTemplate"):
            notes.append("scheduledPublish_%s 미생성 (%s → %s): 관측 미지원 — DB 단언만" % (pub_name, callee, channel))
        elif callee.startswith("KafkaTemplate"):
            notes.append("scheduledPublish_%s 미생성: 주입 경로 없음 — 프로퍼티 경로에서는 프로브 관측 순서를 보장할 수 없다" % pub_name)
    note = "; ".join(notes + ["isolation=%s" % iso]) + ("" if iso == "db_per_test" else
                                   " — TestSchema 미사용; 락: " + ", ".join("table:%s READ_WRITE" % x for x in tables) + ", batch:global READ")
    return cases, note


def _emit_scheduled_plan(bm: dict, args) -> None:
    """스케줄/Quartz 진입점 — 소스 분석 없이 batch-map 만으로 계획을 저장·출력한다 (스케줄 메서드는 인자가 없다)."""
    external_calls = None
    if getattr(args, "external_calls", None):
        external_calls = json.loads(Path(args.external_calls).read_text(encoding="utf-8"))
    test_cases, note = build_scheduled_plan(bm, external_calls)
    stem = bm.get("file_stem") or bm.get("name") or "scheduled"
    class_name = bm.get("pascal_name") or stem
    method = (bm.get("start_method") or {}).get("method") or "run"
    warnings = [{"category": "Bean Validation",
                 "message": "Bean Validation 미적용 — 스케줄 진입점은 인자가 없고 입력은 테이블 상태로 주입된다",
                 "source_skill": "plan-tests"}]
    params_output = {"class": class_name, "method": method, "input_params": [], "parameters": [], "note": note}
    key_params_file = _save_key_params(params_output, args.output, args.key_params_output, class_name, method)
    md = generate_markdown(class_name, method, params_output, {}, test_cases, warnings)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    output_file = out_dir / ("%s.md" % stem)
    output_file.write_text(md, encoding="utf-8")
    print("[OK] Artifact saved: %s" % output_file, file=sys.stderr)
    summary = {k: len([tc for tc in test_cases if tc["prefix"] == k])
               for k in ("happyPath", "invalidInput", "errorPath", "skipPath", "lockHeld")}
    summary["asyncPath"] = len([tc for tc in test_cases if tc["id"].startswith("asyncPath_")])
    summary["total"] = len(test_cases)
    print(json.dumps({
        "class": class_name, "method": method, "artifact_path": str(output_file), "key_params_path": str(key_params_file),
        "note": note, "test_cases": test_cases, "summary": summary, "cross_check_warnings": warnings},
        ensure_ascii=False, indent=2))


def build_listener_plan(bm: dict) -> tuple:
    """메시지 리스너 진입점 케이스 (spec §4.6). 반환 (plan, notes). 소스 분석 없이 batch-map 만으로 만든다."""
    cases, notes = [], []
    gen = bm.get("generation", "supported")
    m = (bm.get("start_method") or {}).get("method") or "handle"
    eh = bm.get("error_handling") or {}
    comp = (bm.get("completion") or {}).get("mode", "offset_commit")
    iso = (bm.get("isolation") or {}).get("mode", "shared_correlated")
    broker = bm.get("broker")
    dlt_topic = (eh.get("dlt") or {}).get("topic")

    def add(name, **kw):
        cases.append(dict(name=name, id=name, kind=name.split("_", 1)[0], barrier=comp, isolation=iso, generation=gen, **kw))

    if iso == "isolated_instance":
        add("isolatedHappyPath_" + m, expect=["db_exact"], observe=["db"])
    elif iso == "serialized":
        add("serializedDelta_" + m, expect=["db_delta"], observe=["db"])
    else:
        add("happyPath_" + m, expect=["db_row_tid"], observe=["db"])
    if bm.get("validation_branch") and comp != "poll_only":
        has_dlt = bool(dlt_topic or ((bm.get("rabbit") or {}).get("routes") or {}).get("dlq"))
        add("invalidPayload_" + m, expect=["db_unchanged"] + (["dlt_tid"] if has_dlt else []), observe=["db", "dlt"])
    fmt = bm.get("serialization") or {}
    if broker == "kafka" and (fmt.get("error_handling_deserializer") or fmt.get("format") in ("string", "bytes")) and comp != "poll_only":
        add("poisonMessage_" + m, expect=["db_unchanged", "dlt_tid"], observe=["db", "dlt"])
    elif broker == "kafka" and fmt.get("format") == "json":
        notes.append("poisonMessage_%s 미생성: ErrorHandlingDeserializer 없음 — 독성 메시지가 공유 SUT 컨슈머를 무한 재시도에 빠뜨릴 수 있음" % m)
    for ext in bm.get("external_calls") or []:
        if dlt_topic:
            add("retryThenDlt_%s_%s" % (m, ext), expect=["dlt_tid", "wiremock_count=max_attempts"], observe=["dlt", "wiremock"])
        if ((eh.get("backoff") or {}).get("max_attempts") or 1) >= 2:              # null(미상) 이면 1 로 본다 (D78)
            add("retryRecovers_%s_%s" % (m, ext), expect=["db_row_tid", "wiremock_count=2"], observe=["db", "wiremock"])
    reply = bm.get("reply") or {}
    if reply.get("destination") and reply.get("observe") != "unsupported":
        add("reply_" + m, expect=["reply_payload_tid"], observe=["reply"])
    if bm.get("idempotent") and comp != "poll_only":
        add("duplicateDelivery_" + m, expect=["db_single_row"], observe=["db"])
    if bm.get("fanout_peers"):
        add("fanout_" + m, expect=["db_row_tid", "peer_effect"], observe=["db"])
    if gen == "unsupported":
        notes.append("generation=unsupported (%s) — 케이스는 제안만 하며 테스트를 생성하지 않는다" % ", ".join(bm.get("generation_reasons") or [broker or "?"]))
    return {"entry": bm.get("name"), "cases": cases}, notes


def _emit_listener_plan(bm: dict, args) -> None:
    plan, notes = build_listener_plan(bm)
    stem = bm.get("file_stem") or bm.get("name") or "listener"
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# %s Test Plan (listener)\n" % bm.get("name"),
             "- broker: `%s` / generation: `%s`" % (bm.get("broker"), bm.get("generation", "supported")), "",
             "## 필수 테스트 케이스\n", "| 케이스 | 장벽 | 격리 | 기대 | 관측 | generation |", "|---|---|---|---|---|---|"]
    for c in plan["cases"]:
        lines.append("| `%s` | %s | %s | %s | %s | %s |" % (c["name"], c["barrier"], c["isolation"], ", ".join(c["expect"]),
                                                          ", ".join(c["observe"]), c["generation"]))
    if notes:
        lines += ["", "## 비고\n"] + ["- %s" % n for n in notes]
    output_file = out_dir / ("%s.md" % stem)
    output_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[OK] Artifact saved: %s" % output_file, file=sys.stderr)
    print(json.dumps({"entry": plan["entry"], "artifact_path": str(output_file), "test_cases": plan["cases"], "notes": notes,
                      "generation": bm.get("generation", "supported"),
                      "summary": {"total": len(plan["cases"])}}, ensure_ascii=False, indent=2))


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:] if text else text


def _dbjob_method_body(bm: dict, src_root) -> str:
    """시작 메서드 본문을 소스에서 읽는다. 소스를 못 찾으면 빈 문자열(= throw 분기 판정 불가)."""
    sm = bm.get("start_method") or {}
    cls, method = sm.get("class"), sm.get("method")
    if not cls or not method or src_root is None:
        return ""
    path = Path(src_root) / (cls.replace(".", "/") + ".java")
    if not path.is_file():
        return ""
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r"\b%s\s*\([^)]*\)\s*(?:throws\s+[\w.,\s]+)?\{" % re.escape(method), text)
    if not m:
        return ""
    depth, i = 1, m.end()
    while i < len(text) and depth:
        depth += {"{": 1, "}": -1}.get(text[i], 0)
        i += 1
    return text[m.end():i]


def _dbjob_src_root(args_src_root, batch_map_path):
    """--src-root > batch-map 위치(<root>/.bbtg/artifacts/batch-map/x.json)에서 추론한 <root>/src/main/java > None."""
    if args_src_root:
        return Path(args_src_root)
    if batch_map_path:
        parts = Path(batch_map_path).resolve().parents
        if len(parts) >= 4 and parts[0].name == "batch-map" and parts[2].name == ".bbtg":
            for cand in _src_roots(parts[3]):
                if cand.is_dir():
                    return cand
    return None


def _dbjob_schedule(bm: dict, notes: list):
    """batch-map 의 어댑터 capabilities(trigger.kind).schedule ("recurring"|"onetime"). kind 이름 규칙에 기대지 않는다(최종 리뷰 #3).
    어댑터를 못 찾거나 kind 를 지원하지 않으면 note 를 남기고 None."""
    skills_dir = str(Path(__file__).resolve().parent.parent)
    if skills_dir not in sys.path:
        sys.path.insert(0, skills_dir)
    from common_lib.dbjob_adapters import registry
    adapter_id, kind = bm.get("adapter"), (bm.get("trigger") or {}).get("kind")
    cls = registry.by_id(adapter_id) if adapter_id else None
    if cls is None:
        notes.append("어댑터 %r 를 찾지 못해 one-time 여부를 판정할 수 없음 — dataVariant_ 케이스를 만들지 않는다" % (adapter_id,))
        return None
    try:
        return cls().capabilities(kind).schedule
    except ValueError as exc:
        notes.append("%s — dataVariant_ 케이스를 만들지 않는다" % exc)
        return None


def _dbjob_data_variants(bm: dict, notes: list = None) -> list:
    """one-time(어댑터 capabilities.schedule) + 데이터 필드(json|java_builtin) 경계값 이름 최대 2개 (값은 derive-test-data 가 고른다)."""
    if _dbjob_schedule(bm, notes if notes is not None else []) != "onetime":
        return []
    data = bm.get("data") or {}
    enc = data.get("encoding")
    if enc == "java_builtin":
        return ["empty", "maxLength"]
    if enc == "json" and data.get("fields"):
        return ["nullField", "maxLength"]
    return []


def build_dbjob_plan(bm: dict, ext_calls=None, src_root=None) -> tuple:
    """DB 저장 잡(db_job) 진입점 케이스 (spec §6.3). 반환 (cases, notes). 소스는 throw 분기 판정에만 쓴다."""
    cases, notes = [], []
    gen = bm.get("generation", "supported")
    if gen == "unsupported":
        notes.append("generation=unsupported (%s) — 케이스 0개, 테스트를 생성하지 않는다" % ", ".join(bm.get("generation_reasons") or ["?"]))
        return cases, notes
    x = _lower_first(bm.get("pascal_name") or "")
    if not x:
        x = _lower_first("".join(w[:1].upper() + w[1:] for w in re.split(r"[^A-Za-z0-9]+", bm.get("file_stem") or bm.get("name") or "dbjob")))
    iso = (bm.get("isolation") or {}).get("mode", "shared_correlated")
    trig = bm.get("trigger") or {}
    path = trig.get("path") or "db"

    def add(case_id, expect, **kw):
        cases.append(dict(id=case_id, name=case_id, prefix=case_id.split("_", 1)[0], isolation=iso, path=path,
                          generation=gen, expect=expect, **kw))

    add("success_" + x, ["succeeded", "db_result"])
    body = _dbjob_method_body(bm, src_root)
    if re.search(r"\bthrow\b", body):
        add("failure_" + x, ["failed", "db_unchanged"])
    elif not body:
        notes.append("failure_%s 미생성: 시작 메서드 소스를 찾지 못해 throw 분기를 판정할 수 없다 (--src-root 지정 권장)" % x)
    ps_tables = (bm.get("parallel_safety") or {}).get("tables")
    if ps_tables is None:
        notes.append("noTarget_%s 미생성: batch-map parallel_safety.tables 없음 — 입력 테이블을 읽는지 판정할 수 없다" % x)
    elif any((t.get("access") or "") != "insert" for t in ps_tables):
        add("noTarget_" + x, ["succeeded", "db_unchanged"])
    names = _external_names(bm.get("external_isolation") or {})
    if not names and ext_calls:
        items = ext_calls.get("external_calls") if isinstance(ext_calls, dict) else ext_calls
        for it in items or []:
            if isinstance(it, dict) and it.get("pattern") != "event_publish" and it.get("type"):
                names.append(_short_external(str(it["type"]).rsplit(".", 1)[-1]))
        names = list(dict.fromkeys(names))
    for ext in names:
        add("externalDependencyError_%s_%s" % (x, ext), ["failed", "db_unchanged", "wiremock_count"])
    for variant in _dbjob_data_variants(bm, notes):
        add("dataVariant_%s_%s" % (x, variant), ["defined_result"])
    if path == "inject":
        add("injectSuccess_" + x, ["invoke_ok", "db_result"])
        add("injectFailure_" + x, ["invoke_error", "exception_fqn", "db_unchanged"])
    if iso == "serialized":
        add("serializedDelta_" + x, ["db_delta"])
    return cases, notes


def _emit_dbjob_plan(bm: dict, args) -> None:
    ext_calls = None
    if getattr(args, "external_calls", None):
        ext_calls = json.loads(Path(args.external_calls).read_text(encoding="utf-8"))
    src_root = _dbjob_src_root(getattr(args, "src_root", None), args.batch_map)
    cases, notes = build_dbjob_plan(bm, ext_calls, src_root)
    stem = bm.get("file_stem") or bm.get("name") or "dbjob"
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    lines = ["# %s Test Plan (dbjob)\n" % bm.get("name"),
             "- lib: `%s` / trigger: `%s` (%s) / 격리: `%s` / generation: `%s`"
             % (bm.get("lib"), (bm.get("trigger") or {}).get("kind"), (bm.get("trigger") or {}).get("path"),
                (bm.get("isolation") or {}).get("mode"), bm.get("generation", "supported")), "",
             "## 필수 테스트 케이스\n", "| 케이스 | 기대 |", "|---|---|"]
    for c in cases:
        lines.append("| `%s` | %s |" % (c["id"], ", ".join(c["expect"])))
    if notes:
        lines += ["", "## 비고\n"] + ["- %s" % n for n in notes]
    output_file = out_dir / ("%s.md" % stem)
    output_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("[OK] Artifact saved: %s" % output_file, file=sys.stderr)
    print(json.dumps({"entry": bm.get("name"), "artifact_path": str(output_file), "test_cases": cases, "notes": notes,
                      "generation": bm.get("generation", "supported"), "summary": {"total": len(cases)}},
                     ensure_ascii=False, indent=2))


def _layout_root(args) -> Path:
    """레이아웃 기준 프로젝트 루트 — batch-map 위치(<root>/.bbtg/artifacts/batch-map/x.json)가 있으면 그 루트, 없으면 --file 의 프로젝트 루트."""
    if args.batch_map:
        parts = Path(args.batch_map).resolve().parents
        if len(parts) >= 4 and parts[0].name == "batch-map" and parts[2].name == ".bbtg":
            return parts[3]
    if args.file:
        return _find_project_root(args.file)
    return Path.cwd()


def main():
    parser = argparse.ArgumentParser(description="Generate required test case mapping from param analysis + test scenarios")
    parser.add_argument("--file", required=False, help="Service Java file path (--entry-kind http)")
    parser.add_argument("--method", required=False, help="Method name to analyze (--entry-kind http)")
    parser.add_argument("--entry-kind", choices=["http", "batch", "scheduled", "listener", "dbjob"], default="http",
                        help="batch: --batch-map 의 시작 메서드를 대상으로 JobParameters/args taint + Skip Path 도출; "
                             "scheduled: @Scheduled/Quartz batch-map 기반 케이스 도출 (소스 분석 없음); "
                             "listener: @KafkaListener/@RabbitListener batch-map 기반 케이스 도출 (소스 분석 없음); "
                             "dbjob: JobRunr/db-scheduler(db_job) batch-map 기반 케이스 도출 (소스는 throw 분기 판정에만 사용)")
    parser.add_argument("--src-root", help="Java 소스 루트 (--entry-kind dbjob: throw 분기 판정; 생략 시 batch-map 위치에서 추론)")
    parser.add_argument("--external-calls", help="find-external-calls 산출물 JSON (--entry-kind scheduled: event_publish → scheduledPublish)")
    parser.add_argument("--batch-map", help="inspect-batch 산출물(batch-map JSON) 경로 (--entry-kind batch)")
    parser.add_argument("--http-method", default=None, help="HTTP method (GET, POST, PUT, DELETE). Auto-detected from Controller if omitted.")
    parser.add_argument("--output", default=".bbtg/artifacts/test-plan", help="Output directory")
    parser.add_argument("--key-params-output", default=None,
                        help="collect-key-params 원본 JSON 저장 디렉토리 "
                             "(기본: --output의 형제 디렉토리 key-params). "
                             "mutate-red-params --params-json이 이 파일을 참조한다.")
    build_cli.add_layout_arg(parser)
    args = parser.parse_args()

    global _ACTIVE_LAYOUT
    try:
        _ACTIVE_LAYOUT = build_cli.layout_from_args(_layout_root(args), args)
    except ValueError as exc:
        parser.error(str(exc))
    if _ACTIVE_LAYOUT is not None:
        print("[plan-tests] layout 사용: modules=%s source_roots=%s"
              % (",".join(m.path for m in _ACTIVE_LAYOUT.modules), ",".join(str(r) for r in _src_roots(_layout_root(args)))), file=sys.stderr)

    batch_map = None
    if args.entry_kind == "dbjob":
        if not args.batch_map:
            parser.error("--entry-kind dbjob 에는 --batch-map 이 필요합니다")
        dbjob_map = json.loads(Path(args.batch_map).read_text(encoding="utf-8"))
        if dbjob_map.get("kind") != "db_job":
            parser.error("--entry-kind dbjob 에는 kind 가 db_job 인 batch-map 이 필요합니다 (got %s)" % dbjob_map.get("kind"))
        _emit_dbjob_plan(dbjob_map, args)
        return
    if args.entry_kind == "listener":
        if not args.batch_map:
            parser.error("--entry-kind listener 에는 --batch-map 이 필요합니다")
        listener_map = json.loads(Path(args.batch_map).read_text(encoding="utf-8"))
        if listener_map.get("kind") != "message_listener":
            parser.error("--entry-kind listener 에는 kind 가 message_listener 인 batch-map 이 필요합니다 (got %s)" % listener_map.get("kind"))
        _emit_listener_plan(listener_map, args)
        return
    if args.entry_kind == "scheduled":
        if not args.batch_map:
            parser.error("--entry-kind scheduled 에는 --batch-map 이 필요합니다")
        scheduled_map = json.loads(Path(args.batch_map).read_text(encoding="utf-8"))
        if scheduled_map.get("kind") not in SCHEDULED_KINDS:
            parser.error("--entry-kind scheduled 에는 kind 가 %s 인 batch-map 이 필요합니다 (got %s)"
                         % ("|".join(SCHEDULED_KINDS), scheduled_map.get("kind")))
        if scheduled_map.get("kind") == "cron_main":     # 4c (spec §11): lifecycle·모드 검사 → build_cron_main_plan
            _require_cron_main_mode(scheduled_map, "scheduled")
            if _skip_unsupported(scheduled_map):
                return
            _emit_cron_main_plan(scheduled_map, args, "scheduled")
            return
        if _skip_unsupported(scheduled_map):
            return
        _emit_scheduled_plan(scheduled_map, args)
        return
    if args.entry_kind == "batch":
        if not args.batch_map:
            parser.error("--entry-kind batch 에는 --batch-map 이 필요합니다")
        batch_map = json.loads(Path(args.batch_map).read_text(encoding="utf-8"))
        if batch_map.get("kind") == "cron_main":         # 4c (spec §11): 1회 실행형만 — batch-map 만으로 계획 (collect-key-params 를 거치지 않음)
            _require_cron_main_mode(batch_map, "batch")
            if _skip_unsupported(batch_map):
                return
            _emit_cron_main_plan(batch_map, args, "batch")
            return
        if _skip_unsupported(batch_map):
            return
        file_path, method_name = _batch_focal(batch_map)
        if file_path is None:
            _emit_framework_only_plan(batch_map, args)
            return
    elif not (args.file and args.method):
        parser.error("--entry-kind http 에는 --file 과 --method 가 필요합니다")
    else:
        file_path = args.file
        method_name = args.method

    # --- Step 1: Run collect-key-params ---
    print(f"[1/4] Running collect-key-params on {file_path}::{method_name}...", file=sys.stderr)
    params_output = run_skill("collect-key-params", ["--file", file_path, "--method", method_name]
                              + (["--entry-kind", "batch", "--batch-map", args.batch_map] if batch_map else []))
    if not params_output:
        print("[ERROR] collect-key-params returned no output", file=sys.stderr)
        sys.exit(1)

    class_name = params_output.get("class", "Unknown")

    # --- Step 1.2: HTTP 메서드 + 컨트롤러 파라미터명 해석 (B1/B4) ---
    # key-params JSON에 http_method와 파라미터별 http_name을 실어
    # mutate-red-params가 요청 메서드/파라미터명을 컨트롤러 기준으로 쓰게 한다.
    if batch_map is None:
        http_method = args.http_method or _detect_http_method(file_path, method_name)
        params_output["http_method"] = http_method
        http_names = _resolve_http_param_names(
            file_path, method_name, params_output.get("input_params", []))
        for p in params_output.get("parameters", []):
            if p.get("name") in http_names:
                p["http_name"] = http_names[p["name"]]
    else:
        http_method = "BATCH"   # collect-test-scenarios 는 이 값을 설명 레이블로만 쓴다

    # --- Step 1.5: collect-key-params 원본을 아티팩트로 저장 (D8) ---
    # generate-tests Step 2-B가 `--params-json .bbtg/artifacts/key-params/{Class}_{Method}.json`을
    # 지시하는데 그 파일을 만드는 주체가 없었다. plan-tests가 이미 실행한 결과를 그대로 남긴다.
    key_params_file = _save_key_params(params_output, args.output, args.key_params_output,
                                       class_name, method_name)

    # --- Step 2: Run collect-test-scenarios ---
    # Auto-detect if this is a Controller file → use depth=2 to trace into Services
    is_controller = "Controller" in Path(file_path).stem
    depth = "2" if is_controller else "1"
    print(f"[2/4] Running collect-test-scenarios on {file_path}::{method_name} (HTTP {http_method}, depth={depth})...", file=sys.stderr)
    scenarios_output = run_skill("collect-test-scenarios", [
        "--file", file_path, "--method", method_name, "--http-method", http_method,
        "--depth", depth
    ])
    scenarios_output = _normalize_scenarios_output(scenarios_output, method_name)

    # --- Step 3: Build required test cases ---
    print("[3/4] Building required test case mapping...", file=sys.stderr)
    params = params_output.get("parameters", [])
    test_cases = build_required_test_cases(params, scenarios_output)

    # Collect API-controllable param names for filtering business branches
    api_params = set()
    for p in params:
        if not p.get("via_internal_transform"):
            api_params.add(p["name"])
    test_cases = enrich_from_scenarios(test_cases, scenarios_output, api_params)

    # --- Step 3.5: DTO Bean Validation 제약 반영 (S5) ---
    if batch_map is None:
        bv_cases, bv_warnings = collect_bean_validation_cases(file_path, method_name, params)
    else:
        bv_cases = []
        bv_warnings = [{
            "category": "Bean Validation",
            "message": "Bean Validation 미적용 — 배치 입력은 JobParameters/프로그램 인자/테이블 상태로 주입된다",
            "source_skill": "plan-tests"}]
    if bv_cases:
        existing_ids = {tc["id"] for tc in test_cases}
        added = [tc for tc in bv_cases if tc["id"] not in existing_ids]
        test_cases.extend(added)
        print(f"  Bean Validation 제약 기반 Invalid Input {len(added)}건 추가", file=sys.stderr)

    if batch_map is not None:
        _add_batch_cases(test_cases, batch_map, params)

    # --- Step 4: Cross-check warnings ---
    print("[4/4] Collecting cross-check warnings from sibling skills...", file=sys.stderr)
    cross_check_warnings = collect_cross_check_warnings(file_path, method_name, class_name)
    cross_check_warnings.extend(bv_warnings)
    if cross_check_warnings:
        print(f"  Found {len(cross_check_warnings)} warnings", file=sys.stderr)

    # --- Generate markdown ---
    md_content = generate_markdown(class_name, method_name, params_output, scenarios_output,
                                   test_cases, cross_check_warnings)

    # --- Save artifact ---
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    artifact_stem = batch_map["file_stem"] if batch_map else f"{class_name}_{method_name}"
    output_file = output_dir / f"{artifact_stem}.md"
    output_file.write_text(md_content, encoding="utf-8")
    print(f"[OK] Artifact saved: {output_file}", file=sys.stderr)

    # --- Also output JSON to stdout for pipeline use ---
    json_output = {
        "class": class_name,
        "method": method_name,
        "artifact_path": str(output_file),
        "key_params_path": str(key_params_file),
        "test_cases": test_cases,
        "summary": {
            "happyPath": len([tc for tc in test_cases if tc["prefix"] == "happyPath"]),
            "invalidInput": len([tc for tc in test_cases if tc["prefix"] == "invalidInput"]),
            "errorPath": len([tc for tc in test_cases if tc["prefix"] == "errorPath"]),
            "skipPath": len([tc for tc in test_cases if tc["prefix"] == "skipPath"]),
            "total": len(test_cases),
        },
        "cross_check_warnings": cross_check_warnings,
    }
    print(json.dumps(json_output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
