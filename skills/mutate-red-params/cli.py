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
    generate_param_case_snippet,
    generate_api_level_snippets,
    _simplify_param_name,
)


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


def generate_markdown(class_name: str, method_name: str,
                       param_cases: list, api_cases: list, summary: dict) -> str:
    """Markdown artifact 생성."""
    lines = [
        f"# {class_name}.{method_name} Invalid Input Mutation Test Plan",
        "",
        f"> Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "> Source: mutate-red-params",
        "",
        "## RED Parameter Mutations",
        "",
        "| # | Param | Mutation | Mutated Value | Expected Error | Reason |",
        "|---|-------|----------|---------------|----------------|--------|",
    ]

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
    ap.add_argument("--http-method", default="POST", help="HTTP 메서드 (기본: POST)")
    ap.add_argument("--content-type", default=None, choices=["URLENC", "JSON", "MULTIPART"],
                     help="Content-Type (기본: 소스에서 자동 감지 — @RequestBody→JSON, "
                          "@RequestParam/getParameter→URLENC. 감지 실패 시 URLENC)")
    ap.add_argument("--output", default=".bbtg/artifacts/invalid-input-plan",
                     help="Markdown artifact 출력 디렉토리")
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
        simple = _simplify_param_name(p.get("accessor", p.get("name", "")))
        if p.get("java_type"):
            param_types[simple] = p["java_type"]

    if not red_params:
        result = {
            "class": class_name,
            "method": method_name,
            "content_type": content_type,
            "content_type_source": content_type_source,
            "case_cases": [],
            "api_level_cases": [],
            "summary": {"param_cases": 0, "api_level_cases": 0, "total": 0},
        }
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return

    # 2. DDL 컬럼 길이 로드 (옵션)
    ddl_columns = None
    if args.ddl_path:
        ddl_columns = parse_ddl_column_lengths(args.ddl_path)

    # 3. 전체 파라미터명 목록 (코드 생성용)
    all_param_names = [_simplify_param_name(p.get("accessor", p.get("name", ""))) for p in red_params]

    # 4. 각 RED 파라미터에 대해 변조 결정 + 코드 생성
    case_cases = []
    order_counter = 10
    by_mutation = {}

    for param in red_params:
        param_name = _simplify_param_name(param.get("accessor", param.get("name", "")))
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
                param_types=param_types,
            )
            case_cases.append(case_case)
            by_mutation[mut["mutation"]] = by_mutation.get(mut["mutation"], 0) + 1
            order_counter += 1

    # 5. API 레벨 변조 (옵션)
    api_cases = []
    if args.api_path:
        api_mutations = generate_api_level_mutations(
            args.api_path, args.http_method, content_type,
        )
        first_param = all_param_names[0] if all_param_names else "param"
        api_snippets = generate_api_level_snippets(
            first_param, start_order=order_counter,
            content_type=content_type, http_method=args.http_method,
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
    md_content = generate_markdown(class_name, method_name, case_cases, api_cases, summary)
    artifact_path.write_text(md_content, encoding='utf-8')

    # 8. JSON 출력
    result = {
        "class": class_name,
        "method": method_name,
        "content_type": content_type,
        "content_type_source": content_type_source,
        "case_cases": case_cases,
        "api_level_cases": api_cases,
        "summary": summary,
        "artifact_path": str(artifact_path),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
