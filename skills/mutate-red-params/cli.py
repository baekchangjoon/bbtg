#!/usr/bin/env python3
"""
mutate-red-params: RED 파라미터에 대한 Invalid Input 변조 테스트 계획 + Java 코드 스니펫 자동 생성.

Usage:
  # collect-key-params JSON 직접 사용
  python3 skills/mutate-red-params/cli.py \
    --params-json .bbtg/artifacts/key-params/MyService_myMethod.json

  # Service 파일에서 직접 추출
  python3 skills/mutate-red-params/cli.py \
    --file src/main/java/.../MyService.java --method myMethod

  # DDL + API 레벨 변조 포함
  python3 skills/mutate-red-params/cli.py \
    --params-json params.json \
    --ddl-path docker/init-db/00-schema.sql \
    --api-path /api/myEndpoint \
    --http-method POST \
    --content-type URLENC
"""
from __future__ import annotations


import argparse
import json
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

# Add current skill dir to path
SKILL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SKILL_DIR))

from param_mutations import (
    determine_mutations,
    generate_api_level_mutations,
    parse_ddl_column_lengths,
)
from snippet_builder import (
    SnippetContract,
    generate_param_case_snippet,
    generate_api_level_snippets,
    _simplify_param_name,
)


# ---------------------------------------------------------------------------
# S0: 프로젝트별 계약(인증 헤더 / 응답 엔벨로프) 주입
#     — 하드코딩 금지. 실측 산출물이 없으면 "미확인"으로 두고 TODO 주석 처리한다.
# ---------------------------------------------------------------------------

def _endpoint_slug(api_path: str) -> str:
    """inspect-auth의 artifact 파일명 규칙과 동일한 슬러그 생성."""
    slug = (api_path or "").strip("/").replace("/", "_")
    for ch in ("*", "{", "}"):
        slug = slug.replace(ch, "")
    return slug or "default"


def _find_project_root(start: str) -> Path:
    p = Path(start).resolve()
    if p.is_file():
        p = p.parent
    while p != p.parent:
        if (p / "pom.xml").exists() or (p / "build.gradle").exists() \
                or (p / "build.gradle.kts").exists() or (p / ".bbtg").exists():
            return p
        p = p.parent
    return Path(".").resolve()


def load_auth_headers(auth_artifact: str = None, api_path: str = None,
                      source_file: str = None):
    """inspect-auth 산출물에서 required_headers를 로드.

    Returns:
        (headers, source) — headers가 None이면 '미확인'(TODO 주석 대상),
        빈 리스트면 '확인 결과 필수 헤더 없음'.
    """
    candidates = []
    if auth_artifact:
        candidates.append(Path(auth_artifact))
    else:
        root = _find_project_root(source_file or ".")
        auth_dir = root / ".bbtg" / "artifacts" / "inspect-auth"
        if api_path:
            candidates.append(auth_dir / f"{_endpoint_slug(api_path)}.json")
        # 엔드포인트 슬러그가 안 맞을 수 있으므로, 디렉토리에 산출물이 하나뿐이면 그것을 사용
        if auth_dir.is_dir():
            found = sorted(auth_dir.glob("*.json"))
            if len(found) == 1:
                candidates.append(found[0])

    for cand in candidates:
        try:
            if not cand.is_file():
                continue
            data = json.loads(cand.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        # required_headers는 (a) 리스트면 확인됨, (b) 없거나 null이거나 다른 타입이면
        # **미확인**(None)이다. `data.get(key, [])`는 키가 명시적 null일 때 None을 돌려주어
        # 리스트 컴프리헨션에서 TypeError를 냈고, `or []`로 흡수하면 이번엔 '미확인'이
        # '확인 결과 헤더 없음'으로 둔갑해 TODO 주석이 사라진다. 둘을 구분한다.
        raw_headers = data.get("required_headers")
        if not isinstance(raw_headers, list):
            if raw_headers is not None:
                print(f"[WARN] {cand}: required_headers 형식이 리스트가 아닙니다 — 미확인으로 처리",
                      file=sys.stderr)
            return None, None
        headers = [h.get("name") for h in raw_headers
                   if isinstance(h, dict) and h.get("name") and h.get("required", True)]
        return headers, str(cand)
    return None, None


def load_response_contract(path: str = None) -> dict:
    """실측 응답 계약 JSON 로드.

    형식 예:
        {"error_status": 200, "envelope_field": "Result",
         "failure_value": "fail", "code_field": "ResultCode"}
    """
    if not path:
        return {}
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as e:
        print(f"[WARN] --response-contract 로드 실패: {e}", file=sys.stderr)
        return {}
    if not isinstance(data, dict):
        return {}
    allowed = {"error_status", "envelope_field", "failure_value", "code_field"}
    return {k: v for k, v in data.items() if k in allowed}


def run_extract_key_params(file_path: str, method: str) -> dict:
    """collect-key-params 스킬을 실행하여 JSON 결과를 반환."""
    skill_path = Path(__file__).resolve().parent.parent / "plan-tests" / "lib" / "collect-key-params" / "cli.py"
    if not skill_path.exists():
        return {"error": f"collect-key-params not found: {skill_path}"}

    env = dict(__import__('os').environ)
    skills_dir = str(skill_path.resolve().parent.parent.parent.parent)
    env["PYTHONPATH"] = skills_dir + (":" + env["PYTHONPATH"] if "PYTHONPATH" in env else "")

    result = subprocess.run(
        [sys.executable, str(skill_path), "--file", file_path, "--method", method],
        capture_output=True, text=True, timeout=60, env=env,
    )
    if result.returncode != 0:
        return {"error": f"collect-key-params failed: {result.stderr}"}

    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError:
        return {"error": f"Invalid JSON from collect-key-params: {result.stdout[:200]}"}


# 파라미터 추출 오염 방어: 소스의 메서드 호출이 파라미터로 오인된 경우 제외
# (예: phone.isEmpty() → 'isEmpty'). 실제 요청 파라미터만 변조 대상으로 한다.
NON_REQUEST_PARAM_NAMES = {
    "isEmpty", "isBlank", "isPresent", "isNull", "isNone",
    "length", "size", "trim", "strip", "toString", "toUpperCase", "toLowerCase",
    "intValue", "longValue", "doubleValue", "floatValue", "booleanValue",
    "hashCode", "getClass", "getBytes", "equals", "values", "keySet", "entrySet",
}


def is_request_param(param: dict) -> bool:
    """실제 요청 파라미터인지 판별 (메서드 호출 오염 방어)."""
    name = param.get("name", "")
    accessor = param.get("accessor", "")
    if name in NON_REQUEST_PARAM_NAMES:
        return False
    # accessor가 비-접근자 메서드 호출로 끝나는 경우 (예: phone.isEmpty())
    m = re.search(r'\.(\w+)\(\)$', accessor)
    if m and m.group(1) in NON_REQUEST_PARAM_NAMES:
        return False
    return True


def _param_display_name(param: dict) -> str:
    """스니펫에 쓸 요청 파라미터명 (B3).

    key-params 산출물에 컨트롤러의 HTTP 파라미터명(`http_name` —
    @RequestParam/@PathVariable/request.getParameter 이름)이 있으면 그것을 쓴다.
    서비스 시그니처 이름(orderId)과 실제 쿼리 파라미터명(order_id)이 다른 경우를
    바로잡는다. 없으면 기존대로 accessor 체인의 leaf 이름을 쓴다.
    """
    http_name = param.get("http_name")
    if http_name:
        return http_name
    return _simplify_param_name(param.get("accessor", param.get("name", "")))


def _resolve_http_method(explicit: str | None, params_data: dict) -> tuple:
    """HTTP 메서드 해석 (B3): 명시 `--http-method` > key-params JSON의 `http_method` > POST.

    Returns: (http_method, source) — source는 "explicit" | "key-params" | "default".
    """
    if explicit:
        return explicit.upper(), "explicit"
    from_params = (params_data or {}).get("http_method")
    if from_params:
        return str(from_params).upper(), "key-params"
    print("[WARN] HTTP 메서드 미지정 + key-params JSON에도 http_method 없음 — "
          "POST로 폴백 (GET API면 --http-method GET을 명시할 것)", file=sys.stderr)
    return "POST", "default"


def detect_content_type(file_path: str, method_name: str) -> str | None:
    """소스에서 요청 방식(Content-Type)을 감지.

    우선순위:
      1. 대상 파일에서 method 시그니처 주변의 @RequestBody / consumes=JSON → JSON
      2. 대상 파일에서 @RequestParam / request.getParameter → URLENC
      3. (Service 파일인 경우) 프로젝트의 *Controller.java 중 method_name을
         호출하는 컨트롤러에서 1·2 재시도
    감지 실패 시 None.
    """
    def _scan_source(source: str) -> str | None:
        if method_name not in source:
            return None
        lines = source.split("\n")
        for i, line in enumerate(lines):
            if method_name in line and "(" in line:
                window = "\n".join(lines[max(0, i - 6):i + 8])
                if "@RequestBody" in window or "APPLICATION_JSON" in window \
                        or 'consumes = "application/json"' in window:
                    return "JSON"
                if "@RequestParam" in window or ".getParameter(" in window \
                        or "@ModelAttribute" in window:
                    return "URLENC"
        # 메서드 단위로 못 찾으면 파일 전체 힌트
        if "@RequestBody" in source:
            return "JSON"
        return None

    try:
        source = Path(file_path).read_text(encoding="utf-8")
    except OSError:
        return None

    detected = _scan_source(source)
    if detected:
        return detected

    # Service 파일이면 컨트롤러에서 재탐색
    project_root = Path(file_path).resolve().parent
    while project_root != project_root.parent:
        if (project_root / "pom.xml").exists() or (project_root / "build.gradle").exists():
            break
        project_root = project_root.parent
    src_root = project_root / "src" / "main" / "java"
    if src_root.exists():
        for ctrl_file in src_root.rglob("*Controller.java"):
            try:
                ctrl_src = ctrl_file.read_text(encoding="utf-8")
            except OSError:
                continue
            detected = _scan_source(ctrl_src)
            if detected:
                return detected
    return None


def extract_error_code(param: dict) -> str:
    """파라미터의 reasons에서 에러코드를 추론."""
    for r in param.get("reasons", []):
        if r.get("type") == "ERROR_TRIGGER":
            detail = r.get("detail", "")
            # "nucm.err.004" 같은 에러코드 패턴 추출
            import re
            codes = re.findall(r'[\w.]+err[.\w]*\d+|E?\d{4}|code\s*[:=]\s*(\d+)', detail, re.IGNORECASE)
            if codes:
                return codes[0] if isinstance(codes[0], str) and codes[0] else detail
            if detail:
                return detail
    # test_suggestion에서 에러코드 추출 시도
    suggestion = param.get("test_suggestion", "")
    if suggestion:
        import re
        codes = re.findall(r'\d{4}', suggestion)
        if codes:
            return codes[0]
    return "UNKNOWN"


def _contract_section(contract_info: dict) -> list:
    """실측 계약(인증 헤더/응답 엔벨로프) 요약 섹션.

    미확인 항목은 스니펫에 코드로 생성되지 않았음을 명시한다 (S0).
    """
    if not contract_info:
        return []
    lines = ["## 적용된 실측 계약 (Contract)", ""]
    headers = contract_info.get("auth_headers")
    if headers is None:
        lines.append("- 인증 헤더: ❓ **미확인** — 스니펫에 헤더를 생성하지 않고 TODO 주석으로 남겼습니다. "
                     "`inspect-auth` 실행 후 `--auth-artifact`로 주입하세요.")
    elif not headers:
        lines.append("- 인증 헤더: 없음 (확인됨)")
    else:
        src = contract_info.get("auth_headers_source") or "unknown"
        lines.append(f"- 인증 헤더: {', '.join(headers)} _(source: {src})_")

    if contract_info.get("envelope_field") and contract_info.get("failure_value") is not None:
        lines.append(f"- 실패 응답 엔벨로프: `{contract_info['envelope_field']}` "
                     f"== `{contract_info['failure_value']}`")
    else:
        lines.append("- 실패 응답 엔벨로프: ❓ **미확인** — 응답 body 단언을 생성하지 않았습니다. "
                     "실측 후 `--envelope-field`/`--failure-value`로 주입하세요.")

    if contract_info.get("code_field"):
        lines.append(f"- 에러코드 필드: `{contract_info['code_field']}`")
    else:
        lines.append("- 에러코드 필드: ❓ 미확인 (단언 생략)")

    if contract_info.get("error_status") is not None:
        lines.append(f"- 실패 상태코드: `{contract_info['error_status']}`")
    else:
        lines.append("- 실패 상태코드: ❓ 미확인 (`.statusCode(...)` 생략)")
    lines.append("")
    return lines


def generate_markdown(class_name: str, method_name: str,
                       param_cases: list, api_cases: list, summary: dict,
                       contract_info: dict = None) -> str:
    """Markdown artifact 생성."""
    lines = [
        f"# {class_name}.{method_name} Invalid Input Mutation Test Plan",
        "",
        f"> Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "> Source: mutate-red-params",
        "",
    ]
    lines.extend(_contract_section(contract_info or {}))
    lines.extend([
        "## RED Parameter Mutations",
        "",
        "| # | Param | Mutation | Mutated Value | Expected Error | Reason |",
        "|---|-------|----------|---------------|----------------|--------|",
    ])

    for i, case in enumerate(param_cases, 1):
        val = case.get("mutated_value")
        val_str = "(omitted)" if val is None else f'`"{val}"`' if len(str(val)) < 30 else f'`"{str(val)[:27]}..."`'
        lines.append(
            f"| {i} | {case['param']} | {case['mutation']} | {val_str} | {case['expected_error']} | {case['reason']} |"
        )

    if api_cases:
        lines.extend([
            "",
            "## API-Level Tampering Tests",
            "",
            "| # | Pattern | Description | Expected |",
            "|---|---------|-------------|----------|",
        ])
        for i, case in enumerate(api_cases, 1):
            lines.append(f"| {i} | {case['mutation']} | {case['description']} | {case['expected']} |")

    lines.extend([
        "",
        "## Java Code Snippets",
        "",
    ])
    for case in param_cases:
        lines.extend([f"### {case['id']}", "", "```java", case.get("java_snippet", "// TODO"), "```", ""])

    if api_cases:
        for case in api_cases:
            snippet = case.get("java_snippet", "// TODO")
            lines.extend([f"### {case['id']}", "", "```java", snippet, "```", ""])

    lines.extend([
        "## Summary",
        "",
        f"- Parameter cases: {summary['param_cases']}",
        f"- API-level cases: {summary['api_level_cases']}",
        f"- Total: {summary['total']}",
    ])
    if summary.get("by_mutation"):
        lines.append(f"- By mutation: {json.dumps(summary['by_mutation'], ensure_ascii=False)}")

    return "\n".join(lines)


def main():
    ap = argparse.ArgumentParser(description="RED 파라미터 Invalid Input 변조 테스트 생성")
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--params-json", help="collect-key-params JSON 파일 경로")
    group.add_argument("--file", help="Service Java 파일 경로 (collect-key-params 내부 실행)")
    ap.add_argument("--method", help="분석 대상 메서드명 (--file 사용 시 필수)")
    ap.add_argument("--ddl-path", help="DDL SQL 파일 경로 (컬럼 길이 추출)")
    ap.add_argument("--test-plan", help="기존 test-plan artifact 경로 (중복 방지)")
    ap.add_argument("--api-path", help="API 엔드포인트 경로")
    ap.add_argument("--http-method", default=None,
                     help="HTTP 메서드 (기본: key-params JSON의 http_method → 없으면 POST)")
    ap.add_argument("--content-type", default=None, choices=["URLENC", "JSON", "MULTIPART"],
                     help="Content-Type (기본: 소스에서 자동 감지 — @RequestBody→JSON, "
                          "@RequestParam/getParameter→URLENC. 감지 실패 시 URLENC)")
    ap.add_argument("--output", default=".bbtg/artifacts/invalid-input-plan",
                     help="Markdown artifact 출력 디렉토리")
    # S0: 프로젝트별 계약 주입 (미지정 시 '미확인' → 헤더/단언 생략 + TODO 주석)
    ap.add_argument("--auth-artifact",
                     help="inspect-auth 산출물 JSON 경로 (required_headers 주입). "
                          "미지정 시 .bbtg/artifacts/inspect-auth 에서 자동 탐색")
    ap.add_argument("--no-auth-headers", action="store_true",
                     help="이 API에 필수 헤더가 없음을 명시 (헤더·TODO 모두 생략)")
    ap.add_argument("--response-contract",
                     help="실측 응답 계약 JSON 경로 "
                          "{error_status, envelope_field, failure_value, code_field}")
    ap.add_argument("--error-status", type=int, default=None,
                     help="검증 실패 시 실측 HTTP 상태코드 (예: 400)")
    ap.add_argument("--envelope-field", default=None,
                     help="성공/실패 판정 응답 필드명 (예: Result)")
    ap.add_argument("--failure-value", default=None,
                     help="envelope-field의 실패 값 (예: fail)")
    ap.add_argument("--code-field", default=None,
                     help="에러코드 응답 필드명 (예: ResultCode)")
    ap.add_argument("--wiremock-reset", action="store_true",
                     help="스니펫 서두에 resetWireMock(); 삽입 (WireMock 사용 프로젝트만)")
    args = ap.parse_args()

    # 1. RED 파라미터 획득
    if args.params_json:
        try:
            with open(args.params_json, encoding='utf-8') as f:
                params_data = json.load(f)
        except (OSError, json.JSONDecodeError) as e:
            print(json.dumps({"error": f"Failed to load params JSON: {e}"}))
            sys.exit(1)
    else:
        if not args.method:
            print(json.dumps({"error": "--method is required when using --file"}))
            sys.exit(1)
        params_data = run_extract_key_params(args.file, args.method)
        if "error" in params_data:
            print(json.dumps(params_data))
            sys.exit(1)

    class_name = params_data.get("class", "Unknown")
    method_name = params_data.get("method", "unknown")
    all_parameters = params_data.get("parameters", [])

    # HTTP 메서드 해석 (B3): 명시 인자 > key-params JSON(plan-tests가 기록) > POST
    http_method, http_method_source = _resolve_http_method(args.http_method, params_data)

    # Content-Type 해석: 명시 인자 > 소스 자동 감지 > URLENC 기본
    if args.content_type:
        content_type = args.content_type
        content_type_source = "explicit"
    else:
        detected = detect_content_type(args.file, args.method) if args.file else None
        if detected:
            content_type = detected
            content_type_source = "detected"
        else:
            content_type = "URLENC"
            content_type_source = "default"

    # RED 파라미터만 필터링 + 메서드 호출 오염(isEmpty 등) 제외 —
    # 실제 요청 파라미터만 변조 대상으로 한다
    red_params = [p for p in all_parameters
                  if p.get("impact") == "RED" and is_request_param(p)]

    # 파라미터명 → Java 타입 매핑 (타입 인지 스니펫 생성용)
    param_types = {}
    for p in all_parameters:
        simple = _param_display_name(p)
        if p.get("java_type"):
            param_types[simple] = p["java_type"]

    # 1.5. S0: 실측 계약(인증 헤더 / 응답 엔벨로프) 구성
    if args.no_auth_headers:
        auth_headers, auth_source = [], "explicit(--no-auth-headers)"
    else:
        auth_headers, auth_source = load_auth_headers(
            args.auth_artifact, args.api_path, args.file or args.params_json,
        )
    resp = load_response_contract(args.response_contract)
    if args.error_status is not None:
        resp["error_status"] = args.error_status
    if args.envelope_field is not None:
        resp["envelope_field"] = args.envelope_field
    if args.failure_value is not None:
        resp["failure_value"] = args.failure_value
    if args.code_field is not None:
        resp["code_field"] = args.code_field

    contract = SnippetContract(
        auth_headers=auth_headers,
        error_status=resp.get("error_status"),
        envelope_field=resp.get("envelope_field"),
        failure_value=resp.get("failure_value"),
        code_field=resp.get("code_field"),
        wiremock_reset=args.wiremock_reset,
    )
    if auth_headers is None:
        print("[WARN] 인증 헤더 미확인 — 스니펫에 헤더를 생성하지 않고 TODO 주석으로 남깁니다. "
              "inspect-auth 실행 후 --auth-artifact 로 주입하세요.", file=sys.stderr)
    if not contract.envelope_known:
        print("[WARN] 응답 엔벨로프 미확인 — 응답 body 단언을 생성하지 않고 TODO 주석으로 남깁니다. "
              "실측 후 --envelope-field/--failure-value(또는 --response-contract)로 주입하세요.",
              file=sys.stderr)

    contract_info = contract.to_dict()
    contract_info["auth_headers_source"] = auth_source

    # 2. DDL 컬럼 길이 로드 (옵션)
    ddl_columns = None
    if args.ddl_path:
        ddl_columns = parse_ddl_column_lengths(args.ddl_path)

    # 3. 전체 파라미터명 목록 (코드 생성용) — 컨트롤러 HTTP 파라미터명 우선 (B3)
    all_param_names = [_param_display_name(p) for p in red_params]

    # 4. 각 RED 파라미터에 대해 변조 결정 + 코드 생성
    case_cases = []
    order_counter = 10
    by_mutation = {}

    for param in red_params:
        param_name = _param_display_name(param)
        mutations = determine_mutations(param, ddl_columns)
        error_code = extract_error_code(param)

        for mut in mutations:
            case_id = f"invalidInput_{param_name}_{mut['mutation']}"
            case_case = {
                "id": case_id,
                "param": param_name,
                "accessor": param.get("accessor", ""),
                "mutation": mut["mutation"],
                "mutated_value": mut["mutated_value"],
                "reason": mut["reason"],
                "expected_error": error_code,
                "source_reasons": [r["type"] for r in param.get("reasons", [])],
            }
            case_case["java_snippet"] = generate_param_case_snippet(
                case_case, all_param_names, content_type, order_counter,
                param_types=param_types, contract=contract, http_method=http_method,
            )
            case_cases.append(case_case)
            by_mutation[mut["mutation"]] = by_mutation.get(mut["mutation"], 0) + 1
            order_counter += 1

    # 5. API 레벨 변조 (옵션)
    api_cases = []
    if args.api_path:
        api_mutations = generate_api_level_mutations(
            args.api_path, http_method, content_type,
        )
        first_param = all_param_names[0] if all_param_names else "param"
        api_snippets = generate_api_level_snippets(
            first_param, start_order=order_counter,
            content_type=content_type, http_method=http_method,
            contract=contract,
        )
        for mut, snippet in zip(api_mutations, api_snippets):
            mut["java_snippet"] = snippet["java_snippet"]
        api_cases = api_mutations

    # 6. 요약
    summary = {
        "param_cases": len(case_cases),
        "api_level_cases": len(api_cases),
        "total": len(case_cases) + len(api_cases),
        "by_mutation": by_mutation,
    }

    # 7. Markdown artifact 저장
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = output_dir / f"{class_name}_{method_name}.md"
    md_content = generate_markdown(class_name, method_name, case_cases, api_cases, summary,
                                   contract_info)
    artifact_path.write_text(md_content, encoding='utf-8')

    # 8. JSON 출력
    result = {
        "class": class_name,
        "method": method_name,
        "http_method": http_method,
        "http_method_source": http_method_source,
        "content_type": content_type,
        "content_type_source": content_type_source,
        "contract": contract_info,
        "case_cases": case_cases,
        "api_level_cases": api_cases,
        "summary": summary,
        "artifact_path": str(artifact_path),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
