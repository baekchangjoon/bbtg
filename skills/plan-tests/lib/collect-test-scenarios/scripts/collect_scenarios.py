from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

# common_lib 모듈 import (유저 원본의 tree-sitter 기반 고수준 파서 사용)
# 스크립트 위치: skills/collect-test-scenarios/scripts/collect_scenarios.py
# common_lib 위치: skills/common_lib/
# scripts → collect-test-scenarios → skills → powers/bbtg → project_root
_project_root = Path(__file__).resolve().parent.parent.parent.parent.parent
_skills_dir = str(_project_root / "skills")
sys.path.insert(0, _skills_dir)
from common_lib.source_parser import JavaParser

# ============================================================
# 예외 클래스명 → HTTP 상태 코드 휴리스틱 (범용)
# ============================================================

EXCEPTION_STATUS_HEURISTICS = {
    "notfound":       404,
    "nosuch":         404,
    "unauthorized":   401,
    "authentication": 401,
    "forbidden":      403,
    "accessdenied":   403,
    "badrequest":     400,
    "validation":     400,
    "illegal":        400,
    "conflict":       409,
    "duplicate":      409,
    "timeout":        504,
    "unavailable":    503,
}


def _infer_status_from_classname(exc_type):
    """예외 클래스명에서 HTTP 상태 코드를 휴리스틱으로 추론"""
    lower = exc_type.lower()
    for keyword, status in EXCEPTION_STATUS_HEURISTICS.items():
        if keyword in lower:
            return status
    return 500


# ============================================================
# Invalid Input (Validation Test Case) 분류
# ============================================================

VALIDATION_PATTERNS = [
    r'isEmpty', r'isBlank', r'isNotBlank', r'isNotEmpty',
    r'\.length\(\)', r'\.size\(\)',
    r'isNumber', r'isPhoneNumber', r'isValid', r'isNumeric',
    r'matches\(', r'Pattern\.',
]

VALIDATION_HINT_TYPES = {"boundary", "empty_check", "blank_check"}


def _is_validation_scenario(condition, validation_hints):
    """조건식과 힌트를 기반으로 Invalid Input 여부를 판별"""
    if validation_hints:
        for h in validation_hints:
            if h.get("hint") in VALIDATION_HINT_TYPES:
                return True
    if condition:
        for pattern in VALIDATION_PATTERNS:
            if re.search(pattern, condition):
                return True
    return False


# ============================================================
# 에러 코드 추출 유틸리티
# ============================================================

def _extract_error_code_from_context(block_text):
    """블록 텍스트에서 code = "3032" 같은 에러 코드 할당 패턴을 추출"""
    matches = re.findall(r'(?:code|errCode|resultCode)\s*=\s*"(\d+)"', block_text)
    return matches[-1] if matches else ""


def _extract_http_status_and_codes(throw_info):
    """throw_info dict에서 HTTP 상태 코드, 에러 카테고리, 에러 코드를 추출

    throw_info.arguments 파싱:
      - 3자리 정수 → HTTP 상태 코드
      - "AUTH.ERROR" 같은 점 포함 문자열 → 에러 카테고리
      - "3032" 같은 4자리 숫자 문자열 → 에러 코드
    """
    http_status = None
    error_category = None
    constructor_code = None

    for arg in throw_info.get("arguments", []):
        arg = arg.strip()
        # 3자리 정수 → HTTP 상태 코드
        if http_status is None and re.match(r'^\d{3}$', arg):
            http_status = int(arg)
        # 문자열 리터럴
        elif arg.startswith('"') and arg.endswith('"'):
            val = arg[1:-1]
            if '.' in val and error_category is None:
                error_category = val
            elif re.match(r'^\d{4}$', val) and constructor_code is None:
                constructor_code = val

    exc_type = throw_info.get("exception_type", "Exception")
    if http_status is None:
        http_status = _infer_status_from_classname(exc_type)

    # error_constant (ErrorCode.CONSTANT) 도 에러 코드로 사용
    error_code = constructor_code or throw_info.get("error_constant", "")

    return http_status, error_category, error_code


# ============================================================
# validation_hints 추출 (girihan 로직)
# ============================================================

def _extract_validation_hints(condition_text):
    """if 조건식에서 경계값/동등 분할 힌트를 추출"""
    if not condition_text:
        return []

    hints = []

    # 패턴 1: length 비교 → 경계값
    for m in re.finditer(r'(\w+)\.length\(\)\s*([!=<>]+)\s*(\d+)', condition_text):
        hints.append({
            "field": m.group(1), "operator": m.group(2),
            "value": m.group(3), "hint": "boundary"
        })

    # 패턴 2: getter 수량 비교
    for m in re.finditer(r'(\w+\.get\w+\(\))\s*([><=!]+)\s*(\w+\.get\w+\(\)|\d+)', condition_text):
        hints.append({
            "field": m.group(1), "operator": m.group(2),
            "value": m.group(3), "hint": "boundary"
        })

    # 패턴 3: isEmpty / isBlank
    for m in re.finditer(r'(?:isEmpty|isBlank)\((\w+)\)', condition_text):
        hints.append({"field": m.group(1), "hint": "empty_check"})

    # 패턴 4: "00".equals(expr) → 상태 값 (expr의 1단계 중첩 괄호 허용 —
    # [^)]+는 order.get("STATUS") 같은 인자에서 잘린 field를 만들었다)
    for m in re.finditer(r'"([^"]+)"\.equals\(((?:[^()]|\([^()]*\))+)\)', condition_text):
        hints.append({
            "field": m.group(2).strip(), "operator": "==",
            "value": m.group(1), "hint": "state_value"
        })
    # expr.equals("value") 패턴
    for m in re.finditer(r'([\w.]+(?:\(\))?)\.equals\("([^"]+)"\)', condition_text):
        hints.append({
            "field": m.group(1), "operator": "==",
            "value": m.group(2), "hint": "state_value"
        })

    return hints


# ============================================================
# 같은 클래스 내 private 메서드 재귀 추적 (유저 원본 로직)
# ============================================================

def _is_injected_field(obj_name, field_names):
    """DI 주입 필드인지 확인"""
    return obj_name in field_names


def _find_internal_calls(method_invocations, injected_fields, class_method_names):
    """메서드 호출 중 같은 클래스 내부 호출을 식별

    내부 호출 조건:
    - 객체 없이 호출 (unqualified) + 클래스 메서드명과 일치
    - this.method() 호출
    DI 필드 호출은 제외
    """
    internal = []
    seen = set()
    for inv in method_invocations:
        obj = inv.get("object", "")
        method = inv.get("method", "")
        if not method:
            continue
        is_internal = (not obj or obj == "this") and method in class_method_names
        if obj and _is_injected_field(obj, injected_fields):
            is_internal = False
        if is_internal and method not in seen:
            seen.add(method)
            internal.append(method)
    return internal


def _collect_branches_recursive(parser, method_name, method_map, injected_fields,
                                visited, max_depth=5):
    """메서드와 내부 호출 메서드의 if/catch/throw 분기를 재귀적으로 수집

    유저 원본의 핵심 로직: 같은 클래스 내 private 헬퍼 메서드까지 따라감
    """
    if method_name in visited or len(visited) >= max_depth:
        return {"if_conditions": [], "catch_clauses": [],
                "method_invocations": [], "call_chain": []}

    visited.add(method_name)
    method = method_map.get(method_name)
    if not method or not method.body:
        return {"if_conditions": [], "catch_clauses": [],
                "method_invocations": [], "call_chain": []}

    body = method.body
    if_conditions = parser.extract_if_conditions(body)
    catch_clauses = parser.extract_catch_clauses(body)
    method_invocations = parser.extract_method_invocations(body)

    # 출처 메서드 태깅
    for cond in if_conditions:
        cond["source_method"] = method_name
    for catch in catch_clauses:
        catch["source_method"] = method_name

    # 내부 호출 재귀 추적
    class_method_names = set(method_map.keys())
    internal_calls = _find_internal_calls(method_invocations, injected_fields, class_method_names)

    call_chain = []
    for callee in internal_calls:
        call_chain.append((method_name, callee))
        sub = _collect_branches_recursive(
            parser, callee, method_map, injected_fields, visited, max_depth
        )
        if_conditions.extend(sub["if_conditions"])
        catch_clauses.extend(sub["catch_clauses"])
        method_invocations.extend(sub["method_invocations"])
        call_chain.extend(sub["call_chain"])

    return {
        "if_conditions": if_conditions,
        "catch_clauses": catch_clauses,
        "method_invocations": method_invocations,
        "call_chain": call_chain,
    }


# ============================================================
# if 분기 → Invalid Input/Error Path 시나리오 변환
# ============================================================

def _build_early_return_scenario(cond, focal_method_name):
    """상태값 동등 비교 + 조기 return 분기 → Happy Path 분기 진입 시나리오 (B2).

    예: `if (order != null && "CANCELLED".equals(order.get("STATUS"))) return null;`
    throw가 없어 기존 로직에서는 통째로 빠졌다. 과잉 일반화를 피하기 위해
    **조기 return이 있고, 조건에 상태값 동등 비교(state_value 힌트)가 있는 경우만** 낸다.
    반환값이 없으면 None.
    """
    if cond.get("has_throw"):
        return None
    consequence = cond.get("consequence_text") or ""
    if not re.search(r'\breturn\b', consequence):
        return None
    condition = cond.get("condition_text") or ""
    state_hints = [h for h in _extract_validation_hints(condition)
                   if h.get("hint") == "state_value"]
    if not state_hints:
        return None

    hint = state_hints[0]
    scenario = {
        "type": "happyPath",
        "description": f'조기 return 분기: {hint["field"]} == "{hint["value"]}"',
        "expected_status": 200,
        "status_confirmed": False,
        "source": "early_return",
        "condition": condition,
        "validation_hints": state_hints,
    }
    source_method = cond.get("source_method", focal_method_name)
    if source_method != focal_method_name:
        scenario["source_method"] = source_method
        scenario["call_path"] = f"{focal_method_name} → {source_method}"
    return scenario


def _build_scenarios_from_if_conditions(if_conditions, focal_method_name):
    """if 조건문 중 throw가 있는 것을 Invalid Input/Error Path 시나리오로 변환.

    상태값 동등 비교 + 조기 return 분기(throw 없음)도 Happy Path 시나리오로 낸다 (B2).
    """
    scenarios = []
    seen_codes = set()
    seen_early_returns = set()

    for cond in if_conditions:
        if not cond["has_throw"]:
            early = _build_early_return_scenario(cond, focal_method_name)
            if early and early["condition"] not in seen_early_returns:
                seen_early_returns.add(early["condition"])
                scenarios.append(early)
            continue

        throw_info = cond["throw_info"] or {}
        exc_type = throw_info.get("exception_type", "Exception")

        # 에러 코드: AST 추출 > 컨텍스트 할당 패턴
        http_status, error_category, error_code = _extract_http_status_and_codes(throw_info)
        if not error_code:
            error_code = _extract_error_code_from_context(cond["consequence_text"])

        # 중복 제거
        code_key = f"{error_code}_{exc_type}_{cond['condition_text']}"
        if code_key in seen_codes:
            continue
        seen_codes.add(code_key)

        # 조건식 + 힌트
        condition = cond["condition_text"]
        validation_hints = _extract_validation_hints(condition)

        # Invalid Input/Error Path 분류
        scenario_type = "invalidInput" if _is_validation_scenario(condition, validation_hints) else "errorPath"

        scenario = {
            "type": scenario_type,
            "description": f"{exc_type} (code={error_code or 'unknown'})",
            "expected_status": http_status,
            "exception_type": exc_type,
            "source": "controller",
        }
        if error_code:
            scenario["error_code"] = error_code
        if error_category:
            scenario["error_category"] = error_category
        if condition:
            scenario["condition"] = condition
        if validation_hints:
            scenario["validation_hints"] = validation_hints

        # 하위 메서드 출처 태깅
        source_method = cond.get("source_method", focal_method_name)
        if source_method != focal_method_name:
            scenario["source_method"] = source_method
            scenario["call_path"] = f"{focal_method_name} → {source_method}"

        scenarios.append(scenario)

    return scenarios


# ============================================================
# catch 절 → Error Path 시나리오 변환 (유저 원본 로직)
# ============================================================

def _build_scenarios_from_catch_clauses(catch_clauses, focal_method_name):
    """catch 블록 안의 re-throw를 Error Path 시나리오로 변환"""
    scenarios = []
    seen_codes = set()

    for catch in catch_clauses:
        for throw_info in catch["throw_statements"]:
            exc_type = throw_info.get("exception_type", "Exception")
            http_status, error_category, error_code = _extract_http_status_and_codes(throw_info)
            if not error_code:
                error_code = _extract_error_code_from_context(catch["body_text"])

            code_key = f"{error_code}_{exc_type}_catch"
            if code_key in seen_codes:
                continue
            seen_codes.add(code_key)

            scenario = {
                "type": "errorPath",
                "description": f"catch({catch['exception_type']}) → {exc_type} (code={error_code or 'unknown'})",
                "expected_status": http_status,
                "exception_type": exc_type,
                "source": "catch_rethrow",
                "caught_exception": catch["exception_type"],
            }
            if error_code:
                scenario["error_code"] = error_code
            if error_category:
                scenario["error_category"] = error_category

            source_method = catch.get("source_method", focal_method_name)
            if source_method != focal_method_name:
                scenario["source_method"] = source_method
                scenario["call_path"] = f"{focal_method_name} → {source_method}"

            scenarios.append(scenario)

    return scenarios


# ============================================================
# Happy Path (정상 케이스) 추출 (girihan 로직)
# ============================================================

def extract_ntc_scenarios(method_body, http_method):
    """메서드 body에서 정상 경로 Happy Path 시나리오를 추출

    전략 (우선순위):
      1. ResponseEntity.ok() / ResponseEntity.status(2xx)
      2. result.set*("success") / map.put("Result*", "success") → 레거시 패턴
      3. Fallback: 기본 Happy Path 1개 생성
    """
    ntc_scenarios = []

    # 전략 1: ResponseEntity.ok() / ResponseEntity.status(2xx)
    for m in re.finditer(r'ResponseEntity\.ok\(', method_body):
        if not any(s["source"] == "ResponseEntity" for s in ntc_scenarios):
            ntc_scenarios.append({
                "type": "happyPath",
                "description": "Happy Path (ResponseEntity.ok → 200 확정)",
                "expected_status": 200,
                "status_confirmed": True,
                "source": "ResponseEntity"
            })
    for m in re.finditer(r'ResponseEntity\.status\((\d{3})\)', method_body):
        status = int(m.group(1))
        if 200 <= status < 300:
            ntc_scenarios.append({
                "type": "happyPath",
                "description": f"Happy Path (ResponseEntity.status({status}))",
                "expected_status": status,
                "source": "ResponseEntity"
            })
    for m in re.finditer(r'ResponseEntity\.status\(HttpStatus\.(\w+)\)', method_body):
        status_map = {"OK": 200, "CREATED": 201, "ACCEPTED": 202, "NO_CONTENT": 204}
        status = status_map.get(m.group(1), 200)
        if 200 <= status < 300:
            ntc_scenarios.append({
                "type": "happyPath",
                "description": f"Happy Path (HttpStatus.{m.group(1)})",
                "expected_status": status,
                "source": "ResponseEntity"
            })

    # 전략 2: setter/put 기반 성공 패턴 (레거시)
    success_positions = [m.start() for m in re.finditer(
        r'\w+\.set\w*\(\s*"success"\s*\)', method_body, re.IGNORECASE
    )]
    success_positions += [m.start() for m in re.finditer(
        r'\w+\.put\(\s*"[^"]*[Rr]esult[^"]*"\s*,\s*"success"\s*\)', method_body
    )]

    if success_positions:
        messages = []
        all_msg_matches = list(re.finditer(
            r'set[Rr]esult_?[Mm]essage\(\s*"([^"]+)"\s*\)', method_body
        ))
        all_msg_matches += list(re.finditer(
            r'\.put\(\s*"[Rr]esult[Mm]essage"\s*,\s*"([^"]+)"\s*\)', method_body
        ))
        for spos in success_positions:
            for mm in all_msg_matches:
                if abs(mm.start() - spos) < 300:
                    messages.append(mm.group(1))

        seen_msgs = set()
        for msg in messages:
            if msg not in seen_msgs:
                seen_msgs.add(msg)
                ntc_scenarios.append({
                    "type": "happyPath", "description": msg,
                    "expected_status": 200, "source": "setter_pattern"
                })
        if not messages and not ntc_scenarios:
            ntc_scenarios.append({
                "type": "happyPath",
                "description": f"Happy Path ({http_method} success)",
                "expected_status": 200, "source": "setter_pattern"
            })

    # 전략 3: Fallback
    # 주의: POST=201, DELETE=204 같은 REST 관례 추정을 하지 않는다.
    # 코드에서 상태코드를 확정할 수 없으면 200으로 두고 "실측 필요"를 표기한다.
    # (ResponseEntity.ok(...)가 소스에 보이면 전략 1에서 이미 200으로 확정됨)
    if not ntc_scenarios:
        ntc_scenarios.append({
            "type": "happyPath",
            "description": f"Happy Path ({http_method} — 상태코드 실측 필요, 코드에서 확정 불가)",
            "expected_status": 200,
            "status_confirmed": False,
            "source": "fallback"
        })

    return ntc_scenarios


# ============================================================
# 인터셉터 분기 병합 (--auth-flow 옵션, girihan 로직)
# ============================================================

def merge_interceptor_scenarios(auth_flow_path, endpoint_path):
    """auth_flow.json의 throw_branches를 인터셉터 Error Path 시나리오로 변환"""
    try:
        with open(auth_flow_path, 'r', encoding='utf-8') as f:
            auth_data = json.load(f)
    except Exception:
        return []
    if not auth_data:
        return []

    # URL 패턴 매칭 확인
    if endpoint_path:
        registrations = auth_data.get("registrations", [])
        matched = False
        for reg in registrations:
            for pattern in reg.get("url_patterns", []):
                prefix = pattern.replace("/**", "/").replace("/*", "/")
                if endpoint_path.startswith(prefix) or \
                   endpoint_path.startswith("/" + prefix.lstrip("/")):
                    matched = True
                    break
            if matched:
                break
        if not matched:
            return []

    scenarios = []
    seen = set()
    for branch in auth_data.get("throw_branches", []):
        exc_type = branch.get("exception_type", "Exception")
        status = branch.get("http_status", 500)
        error_code = branch.get("error_code", "")
        error_category = branch.get("error_category", "")

        dedup_key = (exc_type, status, error_code)
        if dedup_key in seen:
            continue
        seen.add(dedup_key)

        scenario = {
            "type": "errorPath",
            "description": f"Interceptor: {exc_type} (code={error_code})",
            "expected_status": status,
            "exception_type": exc_type,
            "source": "interceptor",
        }
        if error_code:
            scenario["error_code"] = error_code
        if error_category:
            scenario["error_category"] = error_category
        scenarios.append(scenario)

    return scenarios


# ============================================================
# depth=2: Service 레이어 throw 추적 (girihan 로직 + 유저 파서)
# ============================================================

def _find_service_file(project_root, service_type_name):
    """서비스 클래스명으로 실제 파일 경로를 탐색 (Impl 포함)"""
    src_root = os.path.join(project_root, "src/main/java")
    if not os.path.isdir(src_root):
        return None

    candidates = [f"{service_type_name}.java", f"{service_type_name}Impl.java"]
    for root, _, files in os.walk(src_root):
        for candidate in candidates:
            if candidate in files:
                return os.path.join(root, candidate)
    return None


def extract_service_scenarios(parser, project_root, java_class, method_name):
    """depth=2: 컨트롤러에서 호출하는 Service 메서드의 throw 분기 추출

    java_class.fields_with_annotations에서 DI 필드를 찾고,
    해당 Service 파일을 파싱하여 throw 분기를 추출
    """
    focal_method = None
    for m in java_class.methods:
        if m.name == method_name:
            focal_method = m
            break
    if not focal_method or not focal_method.body:
        return []

    # 메서드 body에서 서비스 호출 추출
    method_invocations = parser.extract_method_invocations(focal_method.body)

    # DI 필드 맵: field_name → type_name
    field_type_map = {}
    for f_name, f_type in java_class.fields:
        field_type_map[f_name] = f_type

    scenarios = []
    seen_services = set()

    for inv in method_invocations:
        obj = inv.get("object", "")
        svc_method = inv.get("method", "")
        if not obj or not svc_method:
            continue
        # Service 필드인지 확인
        svc_type = field_type_map.get(obj)
        if not svc_type:
            continue

        call_key = (obj, svc_method)
        if call_key in seen_services:
            continue
        seen_services.add(call_key)

        svc_file = _find_service_file(project_root, svc_type)
        if not svc_file:
            continue

        try:
            svc_class = parser.parse_file(Path(svc_file))
        except Exception:
            continue

        # 서비스 메서드 찾기
        svc_method_obj = None
        for sm in svc_class.methods:
            if sm.name == svc_method:
                svc_method_obj = sm
                break
        if not svc_method_obj or not svc_method_obj.body:
            continue

        # 서비스 메서드의 if 분기 추출
        svc_if_conditions = parser.extract_if_conditions(svc_method_obj.body)
        for cond in svc_if_conditions:
            cond["source_method"] = f"{svc_type}.{svc_method}"

        svc_catch_clauses = parser.extract_catch_clauses(svc_method_obj.body)
        for catch in svc_catch_clauses:
            catch["source_method"] = f"{svc_type}.{svc_method}"

        svc_basename = os.path.basename(svc_file).replace('.java', '')
        source_tag = f"service:{svc_basename}.{svc_method}"

        # if 분기 → 시나리오 (early_return 마커는 보존 — 최종 산출물에서
        # 조기 return 분기를 식별하는 데 쓰이므로 service 태그로 덮어쓰지 않는다)
        for s in _build_scenarios_from_if_conditions(svc_if_conditions, method_name):
            if s.get("source") != "early_return":
                s["source"] = source_tag
            scenarios.append(s)

        # catch 분기 → 시나리오
        for s in _build_scenarios_from_catch_clauses(svc_catch_clauses, method_name):
            s["source"] = source_tag
            scenarios.append(s)

    return scenarios


def _scenario_dedup_key(s):
    """depth=2/인터셉터 병합 시 중복 제거 키.

    happyPath는 (exception_type, expected_status, error_code)가 전부
    (None, 200, None)이라 조기 return 분기가 generic happyPath와 충돌해
    탈락했다 — happyPath는 조건식 기준으로 별도 dedup한다.
    """
    if s.get("type") == "happyPath":
        return ("happyPath", s.get("condition"))
    return (s.get("exception_type"), s.get("expected_status"), s.get("error_code"))


# ============================================================
# 메인 오케스트레이션
# ============================================================

def collect_scenarios(target_file, method_name, http_method,
                      project_root=None, depth=1,
                      auth_flow_path=None, endpoint_path=None):
    """컨트롤러 메서드의 Happy Path/Invalid Input/Error Path 시나리오를 추출

    Args:
        target_file: 컨트롤러 Java 파일 경로
        method_name: 대상 메서드명
        http_method: HTTP 메서드 (GET, POST, PUT, DELETE 등)
        project_root: 프로젝트 루트 (depth=2 시 Service 파일 탐색용)
        depth: 분석 깊이 (1=컨트롤러만, 2=Service 레이어까지)
        auth_flow_path: auth_flow.json 경로 (인터셉터 분기 병합용)
        endpoint_path: API 엔드포인트 경로 (인터셉터 URL 매칭용)
    """
    parser = JavaParser()

    try:
        java_class = parser.parse_file(Path(target_file))
    except Exception as e:
        print(f"Parse failed: {e}", file=sys.stderr)
        return _fallback_scenarios(http_method)

    # 대상 메서드 찾기
    focal_method = None
    for m in java_class.methods:
        if m.name == method_name:
            focal_method = m
            break

    if not focal_method or not focal_method.body:
        return _fallback_scenarios(http_method)

    all_scenarios = []

    # 1. Happy Path 추출
    ntc = extract_ntc_scenarios(focal_method.body, http_method)
    all_scenarios.extend(ntc)

    # 2. 컨트롤러 내부 분기 추출 (같은 클래스 내 private 메서드 재귀 추적 포함)
    injected_fields = set()
    for f_name, f_type in java_class.fields:
        injected_fields.add(f_name)

    method_map = {m.name: m for m in java_class.methods}
    visited = set()
    collected = _collect_branches_recursive(
        parser, method_name, method_map, injected_fields, visited, max_depth=5
    )

    # if 분기 → Invalid Input/Error Path 시나리오
    if_scenarios = _build_scenarios_from_if_conditions(
        collected["if_conditions"], method_name
    )
    all_scenarios.extend(if_scenarios)

    # catch 분기 → Error Path 시나리오 (유저 원본 로직)
    catch_scenarios = _build_scenarios_from_catch_clauses(
        collected["catch_clauses"], method_name
    )
    all_scenarios.extend(catch_scenarios)

    # 3. depth=2: Service 레이어 throw 추적
    if depth >= 2 and project_root:
        svc_scenarios = extract_service_scenarios(
            parser, project_root, java_class, method_name
        )
        # 컨트롤러 시나리오와 중복 제거
        existing_keys = {_scenario_dedup_key(s) for s in all_scenarios}
        for s in svc_scenarios:
            key = _scenario_dedup_key(s)
            if key not in existing_keys:
                all_scenarios.append(s)
                existing_keys.add(key)

    # 4. 인터셉터 분기 병합
    if auth_flow_path and os.path.exists(auth_flow_path):
        interceptor_atc = merge_interceptor_scenarios(auth_flow_path, endpoint_path)
        existing_keys = {_scenario_dedup_key(s) for s in all_scenarios}
        for s in interceptor_atc:
            key = _scenario_dedup_key(s)
            if key not in existing_keys:
                all_scenarios.append(s)
                existing_keys.add(key)

    # Error Path/Invalid Input가 하나도 없으면 최소 방어 시나리오 추가
    if not any(s["type"] in ("errorPath", "invalidInput") for s in all_scenarios):
        all_scenarios.append({
            "type": "errorPath",
            "description": "General Bad Request (400)",
            "expected_status": 400,
            "source": "fallback"
        })

    return all_scenarios


def _fallback_scenarios(http_method):
    """파싱 실패 시 최소 Fallback 시나리오.

    POST=201 같은 REST 관례 추정 금지 — 확정 불가 시 200 + '실측 필요' 표기.
    """
    return [
        {"type": "happyPath",
         "description": f"Happy Path ({http_method} — 상태코드 실측 필요, 코드에서 확정 불가)",
         "expected_status": 200, "status_confirmed": False, "source": "fallback"},
        {"type": "errorPath", "description": "General Bad Request (400)",
         "expected_status": 400, "source": "fallback"}
    ]


def main():
    arg_parser = argparse.ArgumentParser(
        description="컨트롤러 메서드의 Happy Path/Invalid Input/Error Path 테스트 시나리오를 정적 분석으로 추출"
    )
    arg_parser.add_argument("--file", required=True,
                            help="Target Controller java file path")
    arg_parser.add_argument("--method", required=True,
                            help="Target method name in Controller")
    arg_parser.add_argument("--http-method", required=True,
                            help="HTTP method (GET, POST, PUT, DELETE ...)")
    arg_parser.add_argument("--project-root", default=".",
                            help="Project root (for depth=2 Service lookup)")
    arg_parser.add_argument("--depth", type=int, default=1, choices=[1, 2],
                            help="Analysis depth: 1=controller only, 2=include Service")
    arg_parser.add_argument("--auth-flow", default=None,
                            help="Path to auth_flow.json (merge interceptor scenarios)")
    arg_parser.add_argument("--path", default=None,
                            help="API endpoint path (for interceptor URL matching)")
    arg_parser.add_argument("--output", default=None,
                            help="Output JSON path (default: stdout)")
    args = arg_parser.parse_args()

    print(f"Extracting scenarios for {args.method} ({args.http_method}), "
          f"depth={args.depth}...", file=sys.stderr)

    scenarios = collect_scenarios(
        target_file=args.file,
        method_name=args.method,
        http_method=args.http_method,
        project_root=args.project_root,
        depth=args.depth,
        auth_flow_path=args.auth_flow,
        endpoint_path=args.path,
    )

    ntc_count = sum(1 for s in scenarios if s["type"] == "happyPath")
    case_count = sum(1 for s in scenarios if s["type"] == "invalidInput")
    atc_count = sum(1 for s in scenarios if s["type"] == "errorPath")

    output = {
        "method": args.method,
        "http_method": args.http_method,
        "depth": args.depth,
        "summary": {
            "total": len(scenarios),
            "ntc_count": ntc_count,
            "case_count": case_count,
            "atc_count": atc_count,
        },
        "scenarios": scenarios,
    }

    if args.output:
        os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
        with open(args.output, 'w', encoding='utf-8') as f:
            json.dump(output, f, indent=2, ensure_ascii=False)
        print(f"Written to {args.output}", file=sys.stderr)
    else:
        print(json.dumps(output, indent=2, ensure_ascii=False))

    print(f"Extracted {ntc_count} Happy Path + {case_count} Invalid Input + {atc_count} Error Path "
          f"= {len(scenarios)} scenarios.", file=sys.stderr)


if __name__ == "__main__":
    main()
