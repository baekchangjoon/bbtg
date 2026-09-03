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


# ---------------------------------------------------------------------------
# B3: GET 엔드포인트 지원 — GET이면 `.get(API_PATH)` + query param 스니펫을 내야 하고,
#     파라미터명은 서비스 시그니처(orderId)가 아니라 컨트롤러의 HTTP 파라미터명
#     (order_id, key-params 산출물의 http_name)을 써야 한다.
# ---------------------------------------------------------------------------
get_case = {"id": "invalidInput_order_id_EMPTY", "param": "order_id",
            "mutation": "EMPTY", "mutated_value": "", "expected_error": "2010"}
get_snippet = sb.generate_param_case_snippet(
    get_case, ["order_id"], "URLENC", 10, contract=measured, http_method="GET")
check("B3 GET은 .get(API_PATH) 호출", ".get(API_PATH)" in get_snippet, True)
check("B3 GET은 .post(API_PATH) 미사용", ".post(API_PATH)" in get_snippet, False)
check("B3 GET은 queryParam 전송", '.queryParam("order_id", "")' in get_snippet, True)
check("B3 GET은 formParam 미사용", ".formParam(" in get_snippet, False)
check("B3 GET은 URLENC contentType 미지정",
      "contentType(ContentType.URLENC)" in get_snippet, False)

null_snippet = sb.generate_param_case_snippet(
    {"id": "invalidInput_order_id_NULL", "param": "order_id", "mutation": "NULL",
     "mutated_value": None, "expected_error": "2010"},
    ["order_id"], "URLENC", 11, contract=measured, http_method="GET")
check("B3 GET NULL 변조는 파라미터 생략", "order_id 파라미터 제외" in null_snippet, True)
check("B3 GET NULL도 .get 호출", ".get(API_PATH)" in null_snippet, True)

post_snippet = sb.generate_param_case_snippet(
    get_case, ["order_id"], "URLENC", 10, contract=measured, http_method="POST")
check("B3 POST는 기존대로 .post + formParam (회귀 없음)",
      ".post(API_PATH)" in post_snippet and '.formParam("order_id", "")' in post_snippet,
      True)

api_get = sb.generate_api_level_snippets("order_id", 50, "URLENC", "GET", measured)
api_by_id = {s["id"]: s["java_snippet"] for s in api_get}
check("B3 API 레벨 overflow: GET + queryParam",
      ".get(API_PATH)" in api_by_id["invalidInput_api_overflow"]
      and '.queryParam("order_id", oversized)' in api_by_id["invalidInput_api_overflow"],
      True)
check("B3 API 레벨 xss: GET + queryParam",
      ".get(API_PATH)" in api_by_id["invalidInput_api_xss"]
      and ".queryParam(" in api_by_id["invalidInput_api_xss"], True)
check("B3 API 레벨 emptyBody: GET 호출", ".get(API_PATH)" in api_by_id["invalidInput_api_emptyBody"], True)
check("B3 API 레벨 wrongMethod: GET의 잘못된 메서드는 POST",
      ".post(API_PATH)" in api_by_id["invalidInput_api_wrongMethod"], True)

# ---------------------------------------------------------------------------
# R7: GET/DELETE(query 스타일)에서 emptyBody가 contentType을 내보내거나
#     badHeader/structureTamper가 .body(...)를 내보내면 안 된다.
# ---------------------------------------------------------------------------
check("R7 emptyBody GET은 contentType 미지정",
      ".contentType(" in api_by_id["invalidInput_api_emptyBody"], False)
check("R7 badHeader GET은 body 미전송",
      ".body(" in api_by_id["invalidInput_api_badHeader"], False)
# 응답 단언 .body("status", ...)는 허용 — 요청 body(.body(tampered))만 금지
check("R7 structureTamper GET은 요청 body 미전송",
      ".body(tampered)" in api_by_id["invalidInput_api_structureTamper"]
      or "String tampered" in api_by_id["invalidInput_api_structureTamper"], False)
check("R7 structureTamper GET은 query 기반 변조",
      ".queryParam(" in api_by_id["invalidInput_api_structureTamper"], True)
check("R7 structureTamper GET도 .get 호출",
      ".get(API_PATH)" in api_by_id["invalidInput_api_structureTamper"], True)

# 회귀 없음: POST에서는 기존 형태 유지
_api_post_json = {s["id"]: s["java_snippet"]
                  for s in sb.generate_api_level_snippets("p", 50, "JSON", "POST", measured)}
check("R7 emptyBody POST(JSON)는 ContentType.JSON 유지",
      ".contentType(ContentType.JSON)" in _api_post_json["invalidInput_api_emptyBody"], True)
check("R7 badHeader POST는 body 유지",
      '.body("invalid-content")' in _api_post_json["invalidInput_api_badHeader"], True)
check("R7 structureTamper POST는 JSON body 변조 유지",
      "__injected__" in _api_post_json["invalidInput_api_structureTamper"]
      and ".body(tampered)" in _api_post_json["invalidInput_api_structureTamper"], True)
_api_post_urlenc = {s["id"]: s["java_snippet"]
                    for s in sb.generate_api_level_snippets("p", 50, "URLENC", "POST", measured)}
check("R7 emptyBody POST(URLENC)는 ContentType.URLENC 유지",
      ".contentType(ContentType.URLENC)" in _api_post_urlenc["invalidInput_api_emptyBody"], True)

# cli 레벨: http_name 우선 + http_method 해석 (key-params 계약 확장)
check("B3 http_name이 있으면 우선 사용",
      mrp._param_display_name({"http_name": "order_id", "accessor": "orderId",
                               "name": "orderId"}), "order_id")
check("B3 http_name 없으면 accessor 단순화",
      mrp._param_display_name({"accessor": "req.getOrderId()", "name": "orderId"}),
      "orderId")
check("B3 명시 --http-method가 최우선",
      mrp._resolve_http_method("GET", {"http_method": "POST"}), ("GET", "explicit"))
check("B3 key-params JSON의 http_method 사용",
      mrp._resolve_http_method(None, {"http_method": "GET"}), ("GET", "key-params"))
check("B3 아무 정보도 없으면 기본 POST",
      mrp._resolve_http_method(None, {}), ("POST", "default"))

# R8: default(POST) 폴백 시 stderr 경고 1줄
import contextlib
import io
_r8_buf = io.StringIO()
with contextlib.redirect_stderr(_r8_buf):
    mrp._resolve_http_method(None, {})
check("R8 default 폴백 시 stderr 경고", "WARN" in _r8_buf.getvalue(), True)
_r8_buf = io.StringIO()
with contextlib.redirect_stderr(_r8_buf):
    mrp._resolve_http_method("GET", {})
check("R8 explicit이면 경고 없음", _r8_buf.getvalue(), "")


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
