"""
inspect-auth: 인터셉터/필터 체인의 인증 흐름을 정적 분석하여
테스트에 필요한 헤더, throw 분기, 인증 타입을 추출합니다.

범용 추출 가능 항목 (스킬 담당):
  - 인터셉터/필터 클래스 탐색
  - request.getHeader() 기반 필수 헤더 추출
  - throw 분기 추출 (에러 코드, HTTP 상태)
  - 인증 타입 추론
  - WebMvcConfigurer URL 패턴 매핑
  - 상태값 비교 추출 + DDL 주석 교차 검증

프로젝트 특화 항목 (LLM 위임):
  - URL 세그먼트 검증 로직 해석
  - DB 인증 쿼리 패턴 해석
  → 인터셉터 소스 원문을 출력에 포함하여 LLM이 분석

Required: tree-sitter, tree-sitter-java
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

# common_lib import
_plugin_root = Path(__file__).resolve().parent.parent.parent  # bbtg plugin root
sys.path.append(str(_plugin_root / "skills"))
from common_lib.source_parser import JavaParser

_parser = JavaParser()


def find_interceptor_classes(src_root):
    """HandlerInterceptor, Filter, OncePerRequestFilter, SecurityFilterChain 구현체를 탐색"""
    type_keywords = [
        ("implements HandlerInterceptor", "HandlerInterceptor"),
        ("implements Filter", "Filter"),
        ("extends OncePerRequestFilter", "OncePerRequestFilter"),
        ("SecurityFilterChain", "SecurityFilterChain"),
        ("WebSecurityConfigurerAdapter", "WebSecurityConfigurerAdapter"),
    ]
    results = []
    for root, _, files in os.walk(src_root):
        for f in files:
            if not f.endswith(".java"):
                continue
            path = os.path.join(root, f)
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    content = fh.read()
            except Exception:
                continue
            for keyword, class_type in type_keywords:
                if keyword in content:
                    class_match = re.search(r'class\s+(\w+)', content)
                    class_name = class_match.group(1) if class_match else f.replace(".java", "")
                    results.append({
                        "file": path,
                        "class_name": class_name,
                        "class_type": class_type,
                    })
                    break
    return results


def find_interceptor_registration(src_root):
    """WebMvcConfigurer.addInterceptors()에서 URL 패턴 매핑 추출"""
    registrations = []
    for root, _, files in os.walk(src_root):
        for f in files:
            if not f.endswith(".java"):
                continue
            path = os.path.join(root, f)
            try:
                with open(path, 'r', encoding='utf-8') as fh:
                    content = fh.read()
            except Exception:
                continue
            if "addInterceptors" not in content:
                continue

            method_match = re.search(
                r'(?:public\s+)?void\s+addInterceptors\s*\([^)]*\)\s*\{(.*?)\n\s*\}',
                content, re.DOTALL
            )
            method_body = method_match.group(1) if method_match else content

            url_patterns = []
            for pattern_source in [
                re.findall(r'"(/[^"]+)"', m)
                for m in re.findall(r'(?:Arrays\.asList|addPathPatterns|List\.of)\(([^)]+)\)', method_body)
            ]:
                url_patterns.extend(pattern_source)
            if not url_patterns:
                url_patterns = re.findall(r'"(/[^"]+)"', method_body)

            interceptor_refs = re.findall(r'addInterceptor\(\s*(\w+)\s*\(\s*\)', method_body)

            registrations.append({
                "config_file": path,
                "url_patterns": list(dict.fromkeys(url_patterns)),
                "interceptor_refs": interceptor_refs,
            })
    return registrations


def extract_required_headers(file_path):
    """인터셉터/필터 소스에서 request.getHeader("...") 호출을 추출 (tree-sitter 기반)"""
    java_class = _parser.parse_file(Path(file_path))
    if not java_class or not java_class.methods:
        # fallback: regex
        return _extract_headers_regex(file_path)

    headers = []
    seen = set()
    for method in java_class.methods:
        if not method.body:
            continue
        # tree-sitter로 메서드 호출 추출
        invocations = _parser.extract_method_invocations(method.body)
        for inv in invocations:
            if inv.get("method_name") == "getHeader" and inv.get("arguments"):
                for arg in inv["arguments"]:
                    header_val = arg.strip('"').strip("'")
                    if header_val and header_val not in seen:
                        seen.add(header_val)
                        headers.append({"name": header_val, "required": True})
    if not headers:
        return _extract_headers_regex(file_path)
    return headers


def _extract_headers_regex(file_path):
    """Fallback: regex로 getHeader 추출"""
    try:
        with open(file_path, 'r', encoding='utf-8') as fh:
            content = fh.read()
    except Exception:
        return []
    headers = []
    seen = set()
    for m in re.finditer(r'\.getHeader\s*\(\s*"([^"]+)"\s*\)', content):
        header_val = m.group(1)
        if header_val not in seen:
            seen.add(header_val)
            headers.append({"name": header_val, "required": True})
    return headers


def extract_throw_branches(file_path):
    """throw new XxxException(...) 패턴에서 에러 코드와 HTTP 상태를 추출"""
    try:
        with open(file_path, 'r', encoding='utf-8') as fh:
            content = fh.read()
    except Exception:
        return []

    source_lines = content.split('\n')
    java_class = _parser.parse_file(Path(file_path))

    branches = []
    if java_class:
        # 동일한 throw 문이 여러 번 나올 때 순서대로 다음 위치를 찾기 위한 상태
        line_search_state = {}
        for method in java_class.methods:
            if not method.body:
                continue
            throws = _parser.extract_throw_statements(method.body)
            for t in throws:
                exc_type = t.get("exception_type", "")
                arguments = t.get("arguments", [])
                line = _locate_throw_line(content, t.get("full_text", ""), line_search_state)

                http_status, error_code, error_category = _parse_throw_arguments(arguments)

                if not error_code and line is not None:
                    error_code = _backtrack_code_assignment(source_lines, line - 1)
                if http_status is None and line is not None:
                    http_status = _backtrack_status_call(source_lines, line - 1)

                branches.append({
                    "exception_type": exc_type,
                    "http_status": http_status,
                    "error_code": error_code,
                    "error_category": error_category,
                    "line": line,
                })

    if not branches:
        branches = _extract_throws_regex(content, source_lines)

    return branches


def _locate_throw_line(content, full_text, search_state):
    """throw 문 원문(full_text)을 파일 내용에서 찾아 1-based 라인 번호를 반환.
    동일한 원문이 여러 번 등장하면 순서대로 다음 위치를 매칭. 못 찾으면 None."""
    if not full_text:
        return None
    start_from = search_state.get(full_text, 0)
    idx = content.find(full_text, start_from)
    if idx == -1:
        idx = content.find(full_text)
    if idx == -1:
        return None
    search_state[full_text] = idx + 1
    return content[:idx].count('\n') + 1


def _parse_throw_arguments(arguments):
    """예외 생성자 인자 리스트에서 리터럴만 추출 (추측 금지):
    - http_status: 정수 리터럴(100~599)
    - error_code: 4자리 숫자 문자열 리터럴
    - error_category: 첫 번째 문자열 리터럴
    리터럴이 아닌 인자(변수, enum, 메서드 호출 등)는 무시하고 None을 유지한다."""
    http_status = None
    string_literals = []
    for raw_arg in arguments:
        arg = raw_arg.strip()
        if http_status is None and re.fullmatch(r'\d+', arg):
            val = int(arg)
            if 100 <= val <= 599:
                http_status = val
                continue
        m = re.fullmatch(r'"((?:[^"\\]|\\.)*)"', arg, re.DOTALL)
        if m:
            string_literals.append(m.group(1))
    error_category = string_literals[0] if string_literals else None
    error_code = None
    for s in string_literals:
        if re.fullmatch(r'\d{4}', s):
            error_code = s
            break
    return http_status, error_code, error_category


def _split_top_level_args(args_text):
    """생성자 인자 텍스트를 최상위 콤마 기준으로 분리 (문자열/괄호 내부 콤마는 무시)"""
    parts = []
    current = ''
    depth = 0
    in_string = False
    prev_char = ''
    for ch in args_text:
        if in_string:
            current += ch
            if ch == '"' and prev_char != '\\':
                in_string = False
        elif ch == '"':
            in_string = True
            current += ch
        elif ch in '([':
            depth += 1
            current += ch
        elif ch in ')]':
            depth -= 1
            current += ch
        elif ch == ',' and depth == 0:
            parts.append(current.strip())
            current = ''
        else:
            current += ch
        prev_char = ch
    if current.strip():
        parts.append(current.strip())
    return parts


def _backtrack_status_call(source_lines, throw_line_idx, max_lookback=5):
    """throw 문 위쪽에서 response.setStatus(<정수 리터럴>) 호출을 역추적.
    블록 경계(})나 다른 throw 문을 만나면 중단 — 다른 분기의 상태코드를 가져오지 않는다."""
    for offset in range(1, max_lookback + 1):
        line_idx = throw_line_idx - offset
        if line_idx < 0:
            break
        line = source_lines[line_idx].strip()
        if line.startswith('}') or 'throw ' in line:
            break
        m = re.search(r'\.setStatus\s*\(\s*(\d{3})\s*\)', line)
        if m:
            val = int(m.group(1))
            if 100 <= val <= 599:
                return val
    return None


def _extract_throws_regex(content, source_lines):
    """Fallback: regex로 throw 추출"""
    branches = []
    for m in re.finditer(r'throw\s+new\s+(\w+)\s*\(([^)]*)\)', content):
        exc_type = m.group(1)
        args_text = m.group(2)
        line = content[:m.start()].count('\n') + 1

        arguments = _split_top_level_args(args_text)
        http_status, error_code, error_category = _parse_throw_arguments(arguments)

        if not error_code:
            error_code = _backtrack_code_assignment(source_lines, line - 1)
        if http_status is None:
            http_status = _backtrack_status_call(source_lines, line - 1)

        branches.append({
            "exception_type": exc_type,
            "http_status": http_status,
            "error_code": error_code,
            "error_category": error_category,
            "line": line,
        })
    return branches


def _backtrack_code_assignment(source_lines, throw_line_idx, max_lookback=5):
    """throw 문 위쪽으로 최대 max_lookback 줄을 역추적하여 code = "XXXX" 할당을 찾음"""
    for offset in range(1, max_lookback + 1):
        line_idx = throw_line_idx - offset
        if line_idx < 0:
            break
        line = source_lines[line_idx].strip()
        m = re.match(r'code\s*=\s*"(\d{4})"', line)
        if m:
            return m.group(1)
        m2 = re.search(r'code\s*=\s*.*\?\s*"(\d{4})"\s*:\s*"(\d{4})"', line)
        if m2:
            return f"{m2.group(1)}|{m2.group(2)}"
    return None


def extract_interceptor_source(file_path, max_lines=300):
    """인터셉터/필터 소스 코드 원문을 추출하여 LLM 위임용으로 반환"""
    try:
        with open(file_path, 'r', encoding='utf-8') as fh:
            lines = fh.readlines()
    except Exception:
        return None

    if len(lines) > max_lines:
        content = ''.join(lines)
        method_patterns = [
            r'(public\s+boolean\s+preHandle\s*\([^)]*\)[^{]*\{)',
            r'(public\s+void\s+doFilter\s*\([^)]*\)[^{]*\{)',
            r'(protected\s+void\s+doFilterInternal\s*\([^)]*\)[^{]*\{)',
        ]
        for pattern in method_patterns:
            m = re.search(pattern, content)
            if m:
                start = m.start()
                brace_count = 0
                end = start
                for idx in range(m.end() - 1, len(content)):
                    if content[idx] == '{':
                        brace_count += 1
                    elif content[idx] == '}':
                        brace_count -= 1
                        if brace_count == 0:
                            end = idx + 1
                            break
                return content[start:end]
        return ''.join(lines[:max_lines]) + f"\n// ... truncated ({len(lines)} lines total)"

    return ''.join(lines)


def infer_auth_type(headers, branches):
    """추출된 헤더와 분기 정보로 인증 방식을 추론"""
    header_names = {h["name"].lower() for h in headers}
    if "authorization" in header_names:
        return "jwt_or_bearer"
    if any(kw in header_names for kw in ["api-id", "api-key", "access-key", "x-api-key"]):
        return "custom_header"
    if not headers and not branches:
        return "none"
    if headers:
        return "custom_header"
    return "unknown"


def extract_state_value_checks(file_path):
    """인터셉터/필터 소스에서 .equals("값"), .equalsIgnoreCase("값") 패턴을 추출"""
    try:
        with open(file_path, 'r', encoding='utf-8') as fh:
            content = fh.read()
    except Exception:
        return []

    checks = []
    seen = set()

    # 패턴 1: xxx.getYyy().equals("값")
    getter_equals = re.compile(
        r'(\w+)\.get(\w+)\(\)\s*\.\s*(equals(?:IgnoreCase)?)\s*\(\s*"([^"]+)"\s*\)',
    )
    for m in getter_equals.finditer(content):
        obj_name, getter_name, method, value = m.group(1), m.group(2), m.group(3), m.group(4)
        variable = getter_name[0].lower() + getter_name[1:]
        key = (variable, value)
        if key not in seen:
            seen.add(key)
            line_num = content[:m.start()].count('\n') + 1
            checks.append({
                "variable": variable, "expected_value": value,
                "comparison_method": method, "object_name": obj_name,
                "code_location": "%s:%d" % (os.path.basename(file_path), line_num),
            })

    # 패턴 2: "값".equals(xxx.getYyy())
    reverse_equals = re.compile(
        r'"([^"]+)"\s*\.\s*(equals(?:IgnoreCase)?)\s*\(\s*(\w+)\.get(\w+)\(\)\s*\)',
    )
    for m in reverse_equals.finditer(content):
        value, method, obj_name, getter_name = m.group(1), m.group(2), m.group(3), m.group(4)
        variable = getter_name[0].lower() + getter_name[1:]
        key = (variable, value)
        if key not in seen:
            seen.add(key)
            line_num = content[:m.start()].count('\n') + 1
            checks.append({
                "variable": variable, "expected_value": value,
                "comparison_method": method, "object_name": obj_name,
                "code_location": "%s:%d" % (os.path.basename(file_path), line_num),
            })

    # 패턴 3: 단순 변수.equals("값")
    simple_equals = re.compile(
        r'(?<!\.)(\w+)\s*\.\s*(equals(?:IgnoreCase)?)\s*\(\s*"([^"]+)"\s*\)',
    )
    for m in simple_equals.finditer(content):
        variable, method, value = m.group(1), m.group(2), m.group(3)
        if variable in ('String', 'Objects', 'Optional'):
            continue
        key = (variable, value)
        if key not in seen:
            seen.add(key)
            line_num = content[:m.start()].count('\n') + 1
            checks.append({
                "variable": variable, "expected_value": value,
                "comparison_method": method,
                "code_location": "%s:%d" % (os.path.basename(file_path), line_num),
            })

    return checks


def parse_ddl_column_comments(ddl_path):
    """DDL 파일에서 컬럼 COMMENT의 상태값 정의를 파싱"""
    if not ddl_path or not os.path.exists(ddl_path):
        return {}
    with open(ddl_path, 'r', encoding='utf-8') as f:
        content = f.read()

    result = {}
    current_table = None
    table_pattern = re.compile(
        r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?'
        r'(?:[`"\[]?\w+[`"\]]?\s*\.\s*)?[`"\[]?(\w+)[`"\]]?',
        re.IGNORECASE
    )
    state_values_pattern = re.compile(r'[{(](.*?)[})]', re.DOTALL)
    item_pattern = re.compile(r'([A-Za-z0-9_]+)\s*[-:]\s*([^,})\n]+)')

    for line in content.split('\n'):
        tm = table_pattern.search(line)
        if tm:
            current_table = tm.group(1).lower()
            continue
        if not current_table:
            continue
        comment_match = re.search(
            r'[`"\[]?(\w+)[`"\]]?\s+\w+.*?COMMENT\s+\'(.*?)\'', line, re.IGNORECASE
        )
        if not comment_match:
            continue
        col_name = comment_match.group(1).lower()
        comment_text = comment_match.group(2)
        sv_match = state_values_pattern.search(comment_text)
        if not sv_match:
            continue
        items = item_pattern.findall(sv_match.group(1))
        if not items:
            continue
        values = {code.strip(): desc.strip() for code, desc in items}
        if values:
            result[(current_table, col_name)] = {"values": values, "raw_comment": comment_text}
    return result


def cross_validate_state_values(state_checks, ddl_comments):
    """코드의 .equals() 비교값과 DDL 주석의 상태값 정의를 교차 검증"""
    warnings = []
    for check in state_checks:
        variable = check["variable"].lower()
        expected = check["expected_value"]
        matched_entries = [
            (table, col, info) for (table, col), info in ddl_comments.items() if col == variable
        ]
        if not matched_entries:
            continue
        best_match = None
        mismatches = []
        for table, col, info in matched_entries:
            ddl_values = set(info["values"].keys())
            if expected in ddl_values:
                best_match = (table, col, info, "matched")
                break
            ddl_values_lower = {v.lower(): v for v in ddl_values}
            if expected.lower() in ddl_values_lower:
                best_match = (table, col, info, "case_mismatch")
                break
            mismatches.append((table, col, info))

        if best_match:
            table, col, info, match_type = best_match
            check["source_table"] = table.upper()
            check["source_column"] = col.upper()
            check["ddl_defined_values"] = info["values"]
            check["ddl_match"] = match_type
            if match_type == "matched":
                check["ddl_description"] = info["values"].get(expected, "")
        elif mismatches:
            obj_name = check.get("object_name", "").lower()
            selected = mismatches[0]
            for table, col, info in mismatches:
                table_parts = table.replace("tb_", "").split("_")
                if any(part in obj_name for part in table_parts if len(part) > 2):
                    selected = (table, col, info)
                    break
            table, col, info = selected
            check["source_table"] = table.upper()
            check["source_column"] = col.upper()
            check["ddl_defined_values"] = info["values"]
            check["ddl_match"] = "not_in_ddl"
            warnings.append(
                "Warning: Code expects %s.%s='%s' but DDL comment defines %s. "
                "DDL comment may be outdated." % (table.upper(), col.upper(), expected, info["values"])
            )
    return state_checks, warnings


def extract_auth_db_dependencies(interceptor_file, src_root):
    """인터셉터/필터가 DI로 주입받은 Service/DAO를 통해 호출하는 DB 쿼리의 테이블/컬럼을 추출.
    프레임워크 중립: @Autowired 필드 → Service 메서드 → Repository/Mapper 쿼리 경로를 추적."""
    java_class = _parser.parse_file(Path(interceptor_file))
    if not java_class:
        return []

    # 1. DI 주입 필드 식별 (Service, DAO, Repository 등)
    di_fields = {}
    for fname, ftype in java_class.fields:
        # Service, DAO, Repository, Mapper 등 데이터 접근 가능한 타입
        if any(kw in ftype for kw in ("Service", "Dao", "DAO", "Repository", "Mapper")):
            di_fields[fname] = ftype

    if not di_fields:
        return []

    # 2. 인터셉터 메서드에서 DI 필드의 메서드 호출 추출
    service_calls = []
    for method in java_class.methods:
        if not method.body:
            continue
        for fname, ftype in di_fields.items():
            for m in re.finditer(rf'{re.escape(fname)}\.(\w+)\s*\(', method.body):
                service_calls.append({
                    "field_name": fname,
                    "field_type": ftype,
                    "method_name": m.group(1),
                    "caller_method": method.name,
                })

    if not service_calls:
        return []

    # 3. Service → 하위 쿼리 추적 (Mapper/Repository 메서드 호출)
    src_root_path = Path(src_root)
    dependencies = []

    for sc in service_calls:
        ftype = sc["field_type"]
        # FQN 해석
        fqn = ""
        for imp in java_class.imports:
            if imp.endswith(f".{ftype}"):
                fqn = imp
                break

        service_file = None
        if fqn:
            rel = fqn.replace(".", "/") + ".java"
            candidate = src_root_path / rel
            if candidate.exists():
                service_file = candidate

        if not service_file:
            # 파일을 못 찾아도 호출 정보는 기록
            dependencies.append({
                "interceptor_class": java_class.name,
                "service_type": ftype,
                "service_method": sc["method_name"],
                "caller_method": sc["caller_method"],
                "tables": [],
                "columns": [],
                "resolution": "service_file_not_found",
            })
            continue

        # Service 파일 파싱
        try:
            svc_class = _parser.parse_file(service_file)
        except Exception:
            dependencies.append({
                "interceptor_class": java_class.name,
                "service_type": ftype,
                "service_method": sc["method_name"],
                "caller_method": sc["caller_method"],
                "tables": [],
                "columns": [],
                "resolution": "service_parse_failed",
            })
            continue

        # Service 메서드에서 Mapper/Repository 호출 추출
        target_method = None
        for m in svc_class.methods:
            if m.name == sc["method_name"]:
                target_method = m
                break

        if not target_method or not target_method.body:
            dependencies.append({
                "interceptor_class": java_class.name,
                "service_type": ftype,
                "service_method": sc["method_name"],
                "caller_method": sc["caller_method"],
                "tables": [],
                "columns": [],
                "resolution": "method_not_found",
            })
            continue

        # Mapper/Repository/DAO 필드 호출 추적
        data_fields = {}
        for fn, ft in svc_class.fields:
            if any(kw in ft for kw in ("Mapper", "Repository", "Dao", "DAO")):
                data_fields[fn] = ft

        mapper_calls = []
        for fn, ft in data_fields.items():
            for mm in re.finditer(rf'{re.escape(fn)}\.(\w+)\s*\(', target_method.body):
                mapper_calls.append({"field_type": ft, "method_name": mm.group(1)})

        # Mapper XML에서 SQL 추출 또는 JPA Repository @Query에서 SQL 추출
        mapper_root = src_root_path.parent / "resources" / "mapper"
        if not mapper_root.exists():
            mapper_root = src_root_path.parent / "resources"

        tables_found = []
        # table_columns: maps table_name -> set of columns referenced with that table's alias
        table_columns = {}
        # alias_to_table: maps SQL alias -> real table name
        alias_to_table = {}

        for mc in mapper_calls:
            # Mapper FQN 해석
            mapper_fqn = ""
            for imp in svc_class.imports:
                if imp.endswith(f".{mc['field_type']}"):
                    mapper_fqn = imp
                    break

            raw_sql = None

            # Strategy 1: MyBatis XML 매퍼에서 SQL 찾기
            if mapper_root.exists():
                for xml_file in mapper_root.rglob("*.xml"):
                    try:
                        xml_content = xml_file.read_text(encoding="utf-8")
                    except Exception:
                        continue
                    ns_match = re.search(r'namespace\s*=\s*["\']([^"\']+)["\']', xml_content)
                    if ns_match and mapper_fqn and ns_match.group(1) != mapper_fqn:
                        continue
                    sql_pattern = rf'<(select|insert|update|delete)\s+[^>]*id\s*=\s*["\']({re.escape(mc["method_name"])})["\'][^>]*>(.*?)</\1>'
                    sql_match = re.search(sql_pattern, xml_content, re.DOTALL)
                    if sql_match:
                        raw_sql = sql_match.group(3).strip()
                        break

            # Strategy 2: JPA Repository @Query에서 SQL 찾기 (MyBatis에서 못 찾은 경우)
            if raw_sql is None and mapper_fqn:
                repo_rel = mapper_fqn.replace(".", "/") + ".java"
                repo_file = src_root_path / repo_rel
                if repo_file.exists():
                    try:
                        repo_content = repo_file.read_text(encoding="utf-8")
                        # Find method with @Query annotation
                        # Pattern: @Query("...") ... methodName(
                        query_pattern = re.compile(
                            rf'@Query\s*\(\s*(?:value\s*=\s*)?["\'](.+?)["\']\s*\).*?{re.escape(mc["method_name"])}\s*\(',
                            re.DOTALL
                        )
                        qm = query_pattern.search(repo_content)
                        if qm:
                            raw_sql = qm.group(1).strip()
                    except Exception:
                        pass

            if raw_sql is None:
                continue

            # 테이블 추출 (공통 로직)
            clean_sql = re.sub(r'<[^>]+>', ' ', raw_sql)
            clean_sql = re.sub(r'#\{[^}]+\}', '?', clean_sql)
            clean_sql = re.sub(r'\$\{[^}]+\}', '?', clean_sql)
            clean_sql = re.sub(r':\w+', '?', clean_sql)  # JPA named params :paramName

            # FROM/JOIN 테이블 + alias 매핑
            table_alias_pattern = re.compile(
                r'\b(?:FROM|JOIN|INTO|UPDATE)\s+(\w+)(?:\s+(\w+))?',
                re.IGNORECASE
            )
            for tm in table_alias_pattern.finditer(clean_sql):
                tname = tm.group(1).upper()
                alias = tm.group(2).upper() if tm.group(2) else None
                if tname in ("SELECT", "WHERE", "AND", "OR", "SET", "VALUES",
                             "LEFT", "RIGHT", "INNER", "OUTER", "CROSS"):
                    continue
                tables_found.append(tname)
                if tname not in table_columns:
                    table_columns[tname] = set()
                if alias and alias not in ("ON", "SET", "WHERE", "LEFT", "RIGHT",
                                           "INNER", "OUTER", "CROSS", "JOIN"):
                    alias_to_table[alias] = tname

            # SELECT 절 컬럼 추출 — alias.COLUMN 매핑
            sel_match = re.search(r'SELECT\s+(.*?)\s+FROM', clean_sql, re.IGNORECASE | re.DOTALL)
            if sel_match:
                sel_part = sel_match.group(1)
                for cm in re.finditer(r'(\w+)\.(\w+)', sel_part):
                    alias = cm.group(1).upper()
                    col = cm.group(2).upper()
                    real_table = alias_to_table.get(alias)
                    if real_table and real_table in table_columns:
                        table_columns[real_table].add(col)

        dependencies.append({
            "interceptor_class": java_class.name,
            "service_type": ftype,
            "service_method": sc["method_name"],
            "caller_method": sc["caller_method"],
            "tables": sorted(set(tables_found)),
            "table_columns": {t: sorted(cols) for t, cols in table_columns.items()},
            "columns": sorted(set(c for cols in table_columns.values() for c in cols)),
            "resolution": "resolved" if tables_found else "no_sql_found",
        })

    return dependencies


def _discover_ddl_paths(src_root):
    """--ddl-path 미지정 시 표준 경로에서 DDL(*.sql)을 자동 탐색.
    src_root의 상위 디렉터리를 거슬러 올라가 프로젝트 루트를 찾고,
    .bbtg/references/*.sql, docker/init-db/*.sql, db/*.sql 순으로 수집한다."""
    try:
        start = Path(src_root).resolve()
    except Exception:
        return []
    for ancestor in [start] + list(start.parents):
        found = []
        for rel in (".bbtg/references", "docker/init-db", "db"):
            candidate_dir = ancestor / rel
            if candidate_dir.is_dir():
                found.extend(sorted(str(p) for p in candidate_dir.glob("*.sql")))
        if found:
            return found
        # 프로젝트 루트 표식이 있는데 DDL이 없으면 더 올라가지 않음
        if (ancestor / "pom.xml").exists() or (ancestor / "build.gradle").exists() \
                or (ancestor / "build.gradle.kts").exists() or (ancestor / ".git").exists():
            return []
    return []


def validate_auth_db_against_ddl(auth_db_deps, ddl_paths):
    """인터셉터 DB 의존성의 테이블/컬럼이 DDL에 실제 존재하는지 교차 검증.
    누락된 테이블이나 컬럼을 경고로 반환. ddl_paths는 단일 경로 또는 경로 리스트."""
    if isinstance(ddl_paths, (str, Path)):
        ddl_paths = [ddl_paths]
    ddl_paths = [p for p in (ddl_paths or []) if p and os.path.exists(p)]
    if not ddl_paths:
        return [], []

    # DDL(복수 파일 병합)에서 테이블별 컬럼 파싱
    ddl_tables = {}
    table_pattern = re.compile(
        r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?'
        r'(?:[`"\[]?\w+[`"\]]?\s*\.\s*)?[`"\[]?(\w+)[`"\]]?',
        re.IGNORECASE
    )
    for ddl_path in ddl_paths:
        try:
            with open(ddl_path, 'r', encoding='utf-8') as f:
                ddl_content = f.read().upper()
        except Exception:
            continue

        current_table = None
        for line in ddl_content.split('\n'):
            tm = table_pattern.search(line)
            if tm:
                current_table = tm.group(1).upper()
                ddl_tables.setdefault(current_table, set())
                continue
            if current_table and line.strip().startswith(')'):
                current_table = None
                continue
            if current_table:
                # 컬럼 정의: 컬럼명 타입 ...
                col_match = re.match(r'\s*[`"\[]?(\w+)[`"\]]?\s+\w+', line.strip())
                if col_match:
                    col_name = col_match.group(1).upper()
                    if col_name not in ("PRIMARY", "KEY", "INDEX", "UNIQUE", "CONSTRAINT", "ENGINE", "DEFAULT", "FOREIGN"):
                        ddl_tables[current_table].add(col_name)

    missing_tables = []
    missing_columns = []

    for dep in auth_db_deps:
        ref_by = f"{dep['interceptor_class']}.{dep['caller_method']} → {dep['service_type']}.{dep['service_method']}"

        # Use table_columns (per-table column mapping) if available, fallback to flat columns
        tc = dep.get("table_columns", {})

        for tname in dep.get("tables", []):
            if tname not in ddl_tables:
                missing_tables.append({
                    "table": tname,
                    "referenced_by": ref_by,
                })
            else:
                # Validate only the columns that belong to this specific table
                cols_for_table = tc.get(tname, [])
                if not cols_for_table and not tc:
                    # Fallback: old format without table_columns — check all columns against all tables
                    cols_for_table = dep.get("columns", [])
                for col in cols_for_table:
                    if col not in ddl_tables[tname]:
                        missing_columns.append({
                            "table": tname,
                            "column": col,
                            "referenced_by": ref_by,
                        })

    return missing_tables, missing_columns


def analyze_auth_flow(src_root, target_endpoint=None, ddl_path=None):
    """메인 분석 로직"""
    interceptors = find_interceptor_classes(src_root)
    registrations = find_interceptor_registration(src_root)

    if not interceptors:
        return {
            "auth_type": "none",
            "interceptors": [],
            "registrations": [],
            "required_headers": [],
            "throw_branches": [],
            "interceptor_sources": [],
            "state_value_checks": [],
            "state_value_warnings": [],
            "llm_analysis_required": False,
            "message": "No interceptor/filter/security classes found",
        }

    all_headers = []
    all_branches = []
    all_state_checks = []
    interceptor_details = []
    interceptor_sources = []

    for ic in interceptors:
        file_path = ic["file"]
        headers = extract_required_headers(file_path)
        branches = extract_throw_branches(file_path)
        state_checks = extract_state_value_checks(file_path)
        source_text = extract_interceptor_source(file_path)

        all_headers.extend(headers)
        all_branches.extend(branches)
        all_state_checks.extend(state_checks)

        interceptor_details.append({
            "class_name": ic["class_name"],
            "class_type": ic["class_type"],
            "file": ic["file"],
            "headers_extracted": len(headers),
            "throw_branches": len(branches),
            "state_value_checks": len(state_checks),
        })

        if source_text:
            interceptor_sources.append({
                "class_name": ic["class_name"],
                "file": ic["file"],
                "source": source_text,
            })

    # 중복 헤더 제거
    seen_headers = set()
    unique_headers = []
    for h in all_headers:
        if h["name"] not in seen_headers:
            seen_headers.add(h["name"])
            unique_headers.append(h)

    auth_type = infer_auth_type(unique_headers, all_branches)

    # LLM 위임 필요 여부 판단
    llm_analysis_hints = []
    for src in interceptor_sources:
        source = src["source"]
        if '.split(' in source:
            llm_analysis_hints.append("URL_SEGMENT_VALIDATION")
        if 'paramMap' in source or 'HashMap' in source or '.put(' in source:
            llm_analysis_hints.append("DB_AUTH_QUERY_PATTERN")
        if '.getShort' in source or 'Service.' in source:
            llm_analysis_hints.append("AUTH_SERVICE_CALL")

    # DDL 경로: 명시된 --ddl-path 우선, 없으면 표준 경로 자동 탐색
    ddl_paths = [ddl_path] if ddl_path else _discover_ddl_paths(src_root)

    # 상태값 교차 검증
    ddl_comments = {}
    for p in ddl_paths:
        ddl_comments.update(parse_ddl_column_comments(p))
    enriched_checks, state_warnings = cross_validate_state_values(all_state_checks, ddl_comments)

    # 인터셉터/필터의 DB 의존성 추출 + DDL 교차 검증
    all_auth_db_deps = []
    ddl_missing_tables = []
    ddl_missing_columns = []
    for ic in interceptors:
        deps = extract_auth_db_dependencies(ic["file"], src_root)
        all_auth_db_deps.extend(deps)

    if all_auth_db_deps and ddl_paths:
        ddl_missing_tables, ddl_missing_columns = validate_auth_db_against_ddl(
            all_auth_db_deps, ddl_paths
        )

    return {
        "auth_type": auth_type,
        "interceptors": interceptor_details,
        "registrations": registrations,
        "required_headers": unique_headers,
        "throw_branches": all_branches,
        "target_endpoint": target_endpoint,
        "state_value_checks": enriched_checks,
        "state_value_warnings": state_warnings,
        "interceptor_sources": interceptor_sources,
        "auth_db_dependencies": all_auth_db_deps,
        "ddl_missing_tables": ddl_missing_tables,
        "ddl_missing_columns": ddl_missing_columns,
        "llm_analysis_required": len(llm_analysis_hints) > 0,
        "llm_analysis_hints": list(dict.fromkeys(llm_analysis_hints)),
        "llm_delegation_guide": (
            "이 인터셉터 소스에서 다음을 분석하세요:\n"
            "1. URL 세그먼트 검증 규칙 (split 후 length 체크 등)\n"
            "2. DB 인증 조회 패턴 (어떤 테이블/컬럼으로 인증하는지)\n"
            "3. 인증 통과 조건 (어떤 값이 일치해야 하는지)\n"
            "4. 테스트 데이터 INSERT에 필요한 테이블과 필수 컬럼\n"
            "5. auth_db_dependencies의 테이블/컬럼이 DDL에 모두 존재하는지 확인\n"
            "6. ddl_missing_tables/ddl_missing_columns가 있으면 DDL 보강 필요"
        ) if llm_analysis_hints else None,
    }


def main():
    parser = argparse.ArgumentParser(
        description="Analyze auth/interceptor flow for black-box API testing"
    )
    parser.add_argument("--src-root", required=True,
                        help="Source root (e.g., src/main/java)")
    parser.add_argument("--endpoint", default=None,
                        help="Target endpoint path (e.g., /api/issue/{issue_no}/{phone}/**)")
    parser.add_argument("--ddl-path", default=None,
                        help="Path to schema.sql for DDL comment cross-validation")
    parser.add_argument("--save-artifact", default=None,
                        help="Save output to file (e.g., .bbtg/artifacts/inspect-auth/result.json)")
    args = parser.parse_args()

    result = analyze_auth_flow(args.src_root, args.endpoint, ddl_path=args.ddl_path)

    output_json = json.dumps(result, ensure_ascii=False, indent=2)

    if args.save_artifact:
        os.makedirs(os.path.dirname(os.path.abspath(args.save_artifact)), exist_ok=True)
        with open(args.save_artifact, 'w', encoding='utf-8') as f:
            f.write(output_json)
        print(f"Artifact saved to {args.save_artifact}", file=sys.stderr)
    # Auto-save to the standard cache path ONLY when --save-artifact is not given.
    # (독푸딩 실측: 지정 경로 외에 기본 네이밍으로 한 번 더 저장하는 이중 저장 결함 수정)
    elif args.endpoint:
        endpoint_slug = args.endpoint.strip("/").replace("/", "_").replace("*", "").replace("{", "").replace("}", "")
        if not endpoint_slug:
            endpoint_slug = "default"
        artifact_dir = Path(".bbtg/artifacts/inspect-auth")
        artifact_dir.mkdir(parents=True, exist_ok=True)
        artifact_file = artifact_dir / f"{endpoint_slug}.json"
        artifact_file.write_text(output_json, encoding="utf-8")
        print(f"[OK] Artifact saved: {artifact_file}", file=sys.stderr)

    # stdout으로 JSON 출력
    print(output_json)


if __name__ == "__main__":
    main()
