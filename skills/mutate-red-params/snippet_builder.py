#!/usr/bin/env python3
"""
snippet_builder.py — VTC 테스트용 Java 코드 스니펫 생성기.

기존 BlackBoxTest 패턴을 따름:
- @Test @Order(N) @DisplayName("VTC_...")
- RestAssured given/when/then
- URLENC: .formParam(), JSON: .body()
- 어설션: .statusCode(200).body("ResultCode", equalTo("XXXX"))
"""

import json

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
            .body("ResultCode", equalTo("{result_code}"));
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
            .body("ResultCode", equalTo("{result_code}"));
    }}"""

# API-level tampering templates

EMPTY_BODY_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("VTC_api_emptyBody - 요청 body 없이 전송")
    void VTC_api_emptyBody() throws Exception {{
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""

OVERFLOW_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("VTC_api_overflow - 과도하게 큰 데이터 전송")
    void VTC_api_overflow() throws Exception {{
        String oversized = "A".repeat(10240);
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .formParam("overflow_field", oversized)
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(200)
            .body("Result", equalTo("fail"));
    }}"""

XSS_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("VTC_api_xss - XSS/SQL injection 문자열 전송")
    void VTC_api_xss() throws Exception {{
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

BAD_HEADER_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("VTC_api_badHeader - 잘못된 Content-Type 전송")
    void VTC_api_badHeader() throws Exception {{
        given().log().all()
            .contentType("application/xml")
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
            .body("<xml>invalid</xml>")
        .when()
            .post(API_PATH)
        .then().log().all()
            .statusCode(anyOf(equalTo(200), equalTo(415)));
    }}"""

WRONG_METHOD_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("VTC_api_wrongMethod - 잘못된 HTTP 메서드 (GET) 전송")
    void VTC_api_wrongMethod() throws Exception {{
        given().log().all()
            .contentType(ContentType.URLENC)
            .header("Api-Id", API_ID)
            .header("Access-Key", ACCESS_KEY)
            .header("Service-Id", SERVICE_ID)
        .when()
            .get(API_PATH)
        .then().log().all()
            .statusCode(anyOf(equalTo(405), equalTo(200)));
    }}"""

STRUCTURE_TAMPER_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("VTC_api_structureTamper - 필드 구조 변조")
    void VTC_api_structureTamper() throws Exception {{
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
    }
    return descs.get(mutation, f"{param_name} {mutation}")


def generate_param_vtc_snippet(vtc_case: dict, all_params: list[str],
                                content_type: str = "URLENC",
                                order: int = 10) -> str:
    """파라미터 레벨 VTC Java 코드 스니펫 생성.

    Args:
        vtc_case: {"id": str, "param": str, "mutation": str,
                   "mutated_value": any, "expected_error": str}
        all_params: 전체 파라미터명 목록 (정상값으로 채울 다른 파라미터들)
        content_type: "URLENC" | "JSON"
        order: @Order 값
    """
    param = vtc_case["param"]
    mutation = vtc_case["mutation"]
    mutated = vtc_case.get("mutated_value")
    expected_error = vtc_case.get("expected_error", "UNKNOWN")
    method_name = vtc_case["id"]
    display_name = f"{method_name} - {_mutation_description(mutation, param)}"

    if expected_error == "UNKNOWN":
        result_code = "UNKNOWN\" /* TODO: verify expected error code */"
    else:
        result_code = expected_error

    if content_type == "URLENC":
        lines = []
        for p in all_params:
            if p == param:
                if mutation == "NULL":
                    lines.append(f"            // {p} 파라미터 제외 (NULL 테스트)")
                else:
                    val = _escape_java_string(mutated)
                    lines.append(f'            .formParam("{p}", "{val}")')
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
            result_code=result_code,
        )
    else:
        return _generate_json_snippet(vtc_case, all_params, order, display_name,
                                       method_name, result_code)


def _generate_json_snippet(vtc_case, all_params, order, display_name,
                            method_name, result_code):
    param = vtc_case["param"]
    mutation = vtc_case["mutation"]
    mutated = vtc_case.get("mutated_value")

    body_obj = {}
    for p in all_params:
        if p == param:
            if mutation == "NULL":
                body_obj[p] = None
            else:
                body_obj[p] = mutated
        else:
            body_obj[p] = f"VALID_{p.upper()}"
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
        result_code=result_code,
    )


def generate_api_level_snippets(first_param: str = "param",
                                 start_order: int = 50) -> list[dict]:
    """API 레벨 변조 패턴 6개의 Java 스니펫 생성."""
    templates = [
        ("VTC_api_emptyBody", EMPTY_BODY_TEMPLATE),
        ("VTC_api_overflow", OVERFLOW_TEMPLATE),
        ("VTC_api_xss", XSS_TEMPLATE),
        ("VTC_api_badHeader", BAD_HEADER_TEMPLATE),
        ("VTC_api_structureTamper", STRUCTURE_TAMPER_TEMPLATE),
        ("VTC_api_wrongMethod", WRONG_METHOD_TEMPLATE),
    ]
    result = []
    for i, (name, tmpl) in enumerate(templates):
        snippet = tmpl.format(order=start_order + i, first_param=first_param)
        result.append({"id": name, "java_snippet": snippet})
    return result


def _escape_java_string(value) -> str:
    if value is None:
        return "null"
    s = str(value)
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
