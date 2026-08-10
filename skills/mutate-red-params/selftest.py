#!/usr/bin/env python3
"""mutate-red-params 단위 셀프테스트 (S0 / C5 / C6).

실행: python3 skills/mutate-red-params/selftest.py
"""
from __future__ import annotations

import importlib.util
import json
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(_SKILL_DIR))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


sb = _load("snippet_builder", _SKILL_DIR / "snippet_builder.py")
mrp = _load("mrp_cli", _SKILL_DIR / "cli.py")
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


# ---------------------------------------------------------------------------
# S0: 계약 미확인이면 헤더/단언을 생성하지 않고 TODO 주석만 남긴다
# ---------------------------------------------------------------------------
unknown = sb.SnippetContract()
snippet = sb.generate_param_case_snippet(
    {"id": "invalidInput_x_NULL", "param": "x", "mutation": "NULL",
     "mutated_value": None, "expected_error": "UNKNOWN"},
    ["x"], "URLENC", 10, contract=unknown)
check("S0 미확인 시 하드코딩 헤더 없음",
      any(h in snippet for h in ("Api-Id", "Access-Key", "Service-Id")), False)
check("S0 미확인 시 응답 엔벨로프 단언 없음",
      any(f in snippet for f in ('"Result"', '"ResultCode"')), False)
check("S0 미확인 시 TODO 주석 존재", "실측 후 확정" in snippet, True)
check("S0 기본은 resetWireMock 미삽입", "resetWireMock" in snippet, False)

# 실측 계약을 주입하면 그 값만 코드로 생성된다
measured = sb.SnippetContract(auth_headers=["X-Api-Key"], error_status=400,
                              envelope_field="status", failure_value="ERROR",
                              code_field="code")
snippet = sb.generate_param_case_snippet(
    {"id": "invalidInput_x_NULL", "param": "x", "mutation": "NULL",
     "mutated_value": None, "expected_error": "E1001"},
    ["x"], "URLENC", 10, contract=measured)
check("S0 주입된 헤더만 생성", '.header("X-Api-Key", X_API_KEY)' in snippet, True)
check("S0 주입된 상태코드 단언", ".statusCode(400)" in snippet, True)
check("S0 주입된 엔벨로프 단언", '.body("status", equalTo("ERROR"))' in snippet, True)
check("S0 에러코드 단언", '.body("code", equalTo("E1001"))' in snippet, True)

check("헤더 상수명 일반화 (X-Api-Key)", sb.header_constant_name("X-Api-Key"), "X_API_KEY")
check("헤더 상수명 일반화 (Authorization)",
      sb.header_constant_name("Authorization"), "AUTHORIZATION")
check("숫자로 시작하는 헤더명 보정", sb.header_constant_name("1st-Header"), "H_1ST_HEADER")

# S4: RED 파라미터가 0건이어도 API 레벨 변조는 생성된다
check("S4 API 레벨 스니펫 6건",
      len(sb.generate_api_level_snippets("param", 50, "JSON", "POST", measured)), 6)

# ---------------------------------------------------------------------------
# C6: 실측값의 JSON 타입을 보존하고 Java 문자열을 이스케이프한다
# ---------------------------------------------------------------------------
check("C6 boolean은 따옴표 없이", sb.java_literal(False), "false")
check("C6 정수는 따옴표 없이", sb.java_literal(0), "0")
check("C6 문자열은 따옴표", sb.java_literal("fail"), '"fail"')
check("C6 따옴표 이스케이프", sb.java_literal('a"b'), '"a\\"b"')
check("C6 역슬래시 이스케이프", sb.java_literal("a\\b"), '"a\\\\b"')
check("C6 개행 이스케이프", sb.java_literal("a\nb"), '"a\\nb"')

bool_contract = sb.SnippetContract(auth_headers=[], error_status=200,
                                   envelope_field="success", failure_value=False)
block = sb.build_failure_assertions(bool_contract)
check("C6 boolean 실패값이 문자열로 감싸이지 않음",
      '.body("success", equalTo(false))' in block, True)
check("C6 잘못된 \"False\" 문자열 미생성", '"False"' in block, False)

quoted = sb.SnippetContract(auth_headers=[], error_status=400,
                            envelope_field='mes"sage', failure_value='say "hi"')
block = sb.build_failure_assertions(quoted)
check("C6 필드명/값 모두 이스케이프",
      '.body("mes\\"sage", equalTo("say \\"hi\\""))' in block, True)

# ---------------------------------------------------------------------------
# C5: inspect-auth 산출물의 required_headers가 null이어도 크래시하지 않는다
# ---------------------------------------------------------------------------
def _auth_artifact(payload) -> str:
    d = Path(tempfile.mkdtemp())
    f = d / "ep.json"
    f.write_text(json.dumps(payload), encoding="utf-8")
    return str(f)


check("C5 required_headers=null → 미확인(None)",
      mrp.load_auth_headers(_auth_artifact({"required_headers": None}))[0], None)
check("C5 required_headers 미존재 → 미확인(None)",
      mrp.load_auth_headers(_auth_artifact({}))[0], None)
check("C5 required_headers=[] → 확인됨(빈 목록)",
      mrp.load_auth_headers(_auth_artifact({"required_headers": []}))[0], [])
check("C5 리스트가 아닌 형식 → 미확인(None)",
      mrp.load_auth_headers(_auth_artifact({"required_headers": {"a": 1}}))[0], None)
check("C5 정상 파싱",
      mrp.load_auth_headers(_auth_artifact(
          {"required_headers": [{"name": "X-Api-Key", "required": True},
                                {"name": "Skip", "required": False},
                                {"noname": 1}]}))[0],
      ["X-Api-Key"])


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nmutate-red-params selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
