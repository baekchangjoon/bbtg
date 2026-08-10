#!/usr/bin/env python3
"""
snippet_builder.py — Invalid Input 테스트용 Java 코드 스니펫 생성기.

기존 BlackBoxTest 패턴을 따름:
- @Test @Order(N) @DisplayName("invalidInput_...")
- RestAssured given/when/then
- URLENC: .formParam(), JSON: .body()
- 어설션: .statusCode(200).body("ResultCode", equalTo("XXXX"))

품질 규칙:
- anyOf() matcher 금지 (bbtg 규칙: 기대값은 정확히 하나) — 단정 불가한 기대값은
  notNullValue() + "실측 후 확정" TODO 주석으로 처리한다.
- 생성되는 모든 스니펫은 컴파일 가능해야 한다 (괄호/따옴표 짝 보장).
- 요청 Content-Type(JSON/URLENC)에 맞는 전송 방식을 사용한다.
- 숫자형 파라미터는 JSON에서 따옴표 없이, 정상값 필러도 숫자로 채운다.
"""
from __future__ import annotations


import json

# 숫자형 Java 타입 (param_mutations.NUMERIC_JAVA_TYPES와 동일 기준)
_NUMERIC_JAVA_TYPES = {
    "int", "Integer", "long", "Long", "short", "Short", "byte", "Byte",
    "double", "Double", "float", "Float", "BigDecimal", "BigInteger", "Number",
}

URLENC_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("{display_name}")
    void {method_name}() throws Exception {{
        resetWireMock();
        {stub_lines}
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
{param_lines}
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode({status_code})
            .body("Result", equalTo("{result}"))
{result_code_line}
    }}"""

JSON_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("{display_name}")
    void {method_name}() throws Exception {{
        resetWireMock();
        {stub_lines}
        String body = {json_body};

        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode({status_code})
            .body("Result", equalTo("{result}"))
{result_code_line}
    }}"""

# API-level tampering templates (content-type aware)

EMPTY_BODY_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_emptyBody - 요청 body 없이 전송")
    void invalidInput_api_emptyBody() throws Exception {{
        given().log().all()
            .contentType(ContentType.{content_type})
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""

OVERFLOW_URLENC_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_overflow - 과도하게 큰 데이터 전송")
    void invalidInput_api_overflow() throws Exception {{
        String oversized = "A".repeat(10240);
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("{first_param}", oversized)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""

OVERFLOW_JSON_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_overflow - 과도하게 큰 데이터 전송")
    void invalidInput_api_overflow() throws Exception {{
        String oversized = "A".repeat(10240);
        String body = "{{\\"{first_param}\\": \\"" + oversized + "\\"}}";
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""

XSS_URLENC_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_xss - XSS/SQL injection 문자열 전송")
    void invalidInput_api_xss() throws Exception {{
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("{first_param}", "<script>alert('xss')</script>")
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""

XSS_JSON_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_xss - XSS/SQL injection 문자열 전송")
    void invalidInput_api_xss() throws Exception {{
        String body = "{{\\"{first_param}\\": \\"<script>alert('xss')</script>\\"}}";
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(body)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""

# anyOf() 금지 규칙: Content-Type 오류 시 서버 반환 코드는 코드만으로 단정할 수
# 없으므로(415 또는 200+fail) 상태코드 어설션은 실측 후 확정한다.
BAD_HEADER_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_badHeader - 잘못된 Content-Type 전송")
    void invalidInput_api_badHeader() throws Exception {{
        given().log().all()
            .contentType("{wrong_content_type}")
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body("invalid-content")
        .when()
            .post(API_PATH)
        .then().log().all();
        // TODO: 실측 후 확정 — 잘못된 Content-Type에 대한 실제 상태코드(예: 415 또는 200)를
        // 확인한 뒤 .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
    }}"""

WRONG_METHOD_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_wrongMethod - 잘못된 HTTP 메서드 ({wrong_method}) 전송")
    void invalidInput_api_wrongMethod() throws Exception {{
        given().log().all()
            .contentType(ContentType.{content_type})
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
        .when()
            .{wrong_method_call}(API_PATH)
        .then().log().all();
        // TODO: 실측 후 확정 — 미지원 메서드에 대한 실제 상태코드(예: 405 또는 200)를
        // 확인한 뒤 .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
    }}"""

STRUCTURE_TAMPER_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_structureTamper - 필드 구조 변조")
    void invalidInput_api_structureTamper() throws Exception {{
        String tampered = "{{\\"__injected__\\": true, \\"nested\\": {{\\"deep\\": 1}}}}";
        given().log().all()
            .contentType(ContentType.JSON)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body(tampered)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""


def _simplify_param_name(accessor: str) -> str:
    """accessor 체인에서 leaf 파라미터명 추출.
    예: prodChgApimDTO.getMblProdChgEntrApimDTO().getMrktId() → mrktId
    """
    parts = accessor.replace("()", "").split(".")
    last = parts[-1]
    if last.startswith("get") and len(last) > 3:
        return last[3].lower() + last[4:]
    return last


def _mutation_description(mutation: str, param_name: str) -> str:
    descs = {
        "NULL": f"{param_name} 파라미터 누락(null)",
        "EMPTY": f"{param_name} 빈 값 전송",
        "WHITE_SPACE": f"{param_name} 공백만 전송",
        "SPECIAL_CHAR": f"{param_name} SQL injection 문자열 전송",
        "LENGTH_EXCEEDED": f"{param_name} 길이 초과 전송",
        "LENGTH_SHRUNK": f"{param_name} 최소 길이 전송",
        "INVALID_FORMAT": f"{param_name} 잘못된 형식 전송",
        "NEGATIVE": f"{param_name} 음수 값 전송",
        "ZERO": f"{param_name} 0 전송",
        "OVERFLOW": f"{param_name} 타입 최대값 초과 전송",
    }
    return descs.get(mutation, f"{param_name} {mutation}")


def _is_known_error_code(expected_error) -> bool:
    """어설션에 그대로 넣어도 안전한 확정 에러코드인지 판별."""
    if not expected_error or expected_error == "UNKNOWN":
        return False
    s = str(expected_error)
    return len(s) <= 30 and all(c.isalnum() or c in "._-" for c in s)


def _build_result_code_line(expected_error) -> str:
    """ResultCode 어설션 라인 생성.

    확정 에러코드가 없으면 문법 오류를 유발하는 문자열 짜깁기 대신
    notNullValue() + '실측 후 확정' TODO 주석으로 컴파일 가능하게 처리.
    """
    if _is_known_error_code(expected_error):
        return f'            .body("ResultCode", equalTo("{expected_error}"));'
    return ('            .body("ResultCode", notNullValue()); '
            '// TODO: 실측 후 확정 — 기대 에러코드를 실제 응답으로 확인 후 equalTo("<실측값>")로 교체')


def _valid_filler(param_name: str, param_types: dict | None):
    """정상값 필러: 숫자형이면 숫자, 그 외 문자열 상수."""
    java_type = (param_types or {}).get(param_name, "")
    if java_type in _NUMERIC_JAVA_TYPES:
        return 100
    return f"VALID_{param_name.upper()}"


def generate_param_case_snippet(case_case: dict, all_params: list[str],
                                content_type: str = "URLENC",
                                order: int = 10,
                                param_types: dict | None = None) -> str:
    """파라미터 레벨 Invalid Input Java 코드 스니펫 생성.

    Args:
        case_case: {"id": str, "param": str, "mutation": str,
                   "mutated_value": any, "expected_error": str}
        all_params: 전체 파라미터명 목록 (정상값으로 채울 다른 파라미터들)
        content_type: "URLENC" | "JSON"
        order: @Order 값
        param_types: {param_name: java_type} — 숫자형 필러/비인용 값 처리용
    """
    param = case_case["param"]
    mutation = case_case["mutation"]
    mutated = case_case.get("mutated_value")
    expected_error = case_case.get("expected_error", "UNKNOWN")
    method_name = case_case["id"]
    display_name = f"{method_name} - {_mutation_description(mutation, param)}"
    result_code_line = _build_result_code_line(expected_error)

    if content_type == "URLENC":
        lines = []
        for p in all_params:
            if p == param:
                if mutation == "NULL":
                    lines.append(f"            // {p} 파라미터 제외 (NULL 테스트)")
                elif isinstance(mutated, (int, float)) and not isinstance(mutated, bool):
                    lines.append(f'            .formParam("{p}", "{mutated}")')
                else:
                    val = _escape_java_string(mutated)
                    lines.append(f'            .formParam("{p}", "{val}")')
            else:
                filler = _valid_filler(p, param_types)
                if isinstance(filler, int):
                    lines.append(f'            .formParam("{p}", "{filler}")')
                else:
                    lines.append(f'            .formParam("{p}", {p.upper()}_VALID)')
        param_lines = "\n".join(lines)

        return URLENC_TEMPLATE.format(
            order=order,
            display_name=display_name,
            method_name=method_name,
            stub_lines="",
            param_lines=param_lines,
            status_code=200,
            result="fail",
            result_code_line=result_code_line,
        )
    else:
        return _generate_json_snippet(case_case, all_params, order, display_name,
                                       method_name, result_code_line, param_types)


def _generate_json_snippet(case_case, all_params, order, display_name,
                            method_name, result_code_line, param_types=None):
    param = case_case["param"]
    mutation = case_case["mutation"]
    mutated = case_case.get("mutated_value")

    body_obj = {}
    for p in all_params:
        if p == param:
            if mutation == "NULL":
                # JSON 요청에서 '누락(null)'은 필드 자체를 생략
                continue
            body_obj[p] = mutated
        else:
            body_obj[p] = _valid_filler(p, param_types)
    json_str = json.dumps(body_obj, ensure_ascii=False, indent=8)
    json_body = f'"""\n{json_str}\n"""'

    return JSON_TEMPLATE.format(
        order=order,
        display_name=display_name,
        method_name=method_name,
        stub_lines="",
        json_body=json_body,
        status_code=200,
        result="fail",
        result_code_line=result_code_line,
    )


def generate_api_level_snippets(first_param: str = "param",
                                 start_order: int = 50,
                                 content_type: str = "URLENC",
                                 http_method: str = "POST") -> list[dict]:
    """API 레벨 변조 패턴 6개의 Java 스니펫 생성 (요청 방식에 맞춰 생성)."""
    ct = "JSON" if content_type == "JSON" else "URLENC"
    wrong_ct = ("application/x-www-form-urlencoded" if ct == "JSON"
                else "application/xml")
    wrong_method = "GET" if http_method.upper() == "POST" else "POST"
    wrong_method_call = wrong_method.lower()

    overflow_tmpl = OVERFLOW_JSON_TEMPLATE if ct == "JSON" else OVERFLOW_URLENC_TEMPLATE
    xss_tmpl = XSS_JSON_TEMPLATE if ct == "JSON" else XSS_URLENC_TEMPLATE

    templates = [
        ("invalidInput_api_emptyBody", EMPTY_BODY_TEMPLATE),
        ("invalidInput_api_overflow", overflow_tmpl),
        ("invalidInput_api_xss", xss_tmpl),
        ("invalidInput_api_badHeader", BAD_HEADER_TEMPLATE),
        ("invalidInput_api_structureTamper", STRUCTURE_TAMPER_TEMPLATE),
        ("invalidInput_api_wrongMethod", WRONG_METHOD_TEMPLATE),
    ]
    result = []
    for i, (name, tmpl) in enumerate(templates):
        snippet = tmpl.format(
            order=start_order + i,
            first_param=first_param,
            content_type=ct,
            wrong_content_type=wrong_ct,
            wrong_method=wrong_method,
            wrong_method_call=wrong_method_call,
        )
        result.append({"id": name, "java_snippet": snippet})
    return result


def _escape_java_string(value) -> str:
    if value is None:
        return "null"
    s = str(value)
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
