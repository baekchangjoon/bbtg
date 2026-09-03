#!/usr/bin/env python3
"""
snippet_builder.py — Invalid Input 테스트용 Java 코드 스니펫 생성기.

기존 BlackBoxTest 패턴을 따름:
- @Test @Order(N) @DisplayName("invalidInput_...")
- RestAssured given/when/then
- URLENC: .formParam(), JSON: .body()

품질 규칙:
- **프로젝트 계약 하드코딩 금지 (S0)**: 인증 헤더와 응답 엔벨로프(성공/실패 필드,
  에러코드 필드)는 이 모듈이 임의로 가정하지 않는다. `SnippetContract`로 주입된
  값(= inspect-auth 산출물의 `required_headers`, 실측된 응답 스키마)만 사용하고,
  미확인이면 헤더·단언을 **생성하지 않고** "실측 후 확정" TODO 주석으로 대체한다.
- anyOf() matcher 금지 (bbtg 규칙: 기대값은 정확히 하나) — 단정 불가한 기대값은
  notNullValue() + "실측 후 확정" TODO 주석으로 처리한다.
- 생성되는 모든 스니펫은 컴파일 가능해야 한다 (괄호/따옴표 짝 보장).
- 요청 Content-Type(JSON/URLENC)에 맞는 전송 방식을 사용한다.
- 숫자형 파라미터는 JSON에서 따옴표 없이, 정상값 필러도 숫자로 채운다.
"""
from __future__ import annotations


import json
import re
from dataclasses import dataclass
from typing import Optional

# 숫자형 Java 타입 (param_mutations.NUMERIC_JAVA_TYPES와 동일 기준)
_NUMERIC_JAVA_TYPES = {
    "int", "Integer", "long", "Long", "short", "Short", "byte", "Byte",
    "double", "Double", "float", "Float", "BigDecimal", "BigInteger", "Number",
}

_TODO_HEADERS = (
    "        // TODO: 실측 후 확정 — 이 API의 인증/필수 헤더가 확인되지 않았습니다.\n"
    "        //       inspect-auth 산출물(.bbtg/artifacts/inspect-auth/<endpoint>.json)의\n"
    "        //       required_headers를 --auth-artifact 로 주입하거나 실측 후 .header(...)를 추가하세요."
)


# ---------------------------------------------------------------------------
# 주입 계약 (S0: 프로젝트별 인증 헤더 / 응답 엔벨로프)
# ---------------------------------------------------------------------------

@dataclass
class SnippetContract:
    """스니펫 생성에 필요한 **프로젝트별 실측 계약**.

    모든 필드는 "미확인"을 표현할 수 있어야 한다. 미확인 필드는 코드로 생성하지 않고
    TODO 주석으로 남긴다 (환각 산출물 방지).

    Attributes:
        auth_headers: 필수 헤더 이름 목록. `None` = 미확인(=TODO 주석),
            `[]` = 확인 결과 필수 헤더 없음(=주석·헤더 모두 생략).
        error_status: 검증 실패 시의 실측 HTTP 상태코드. `None` = 미확인.
        envelope_field: 성공/실패 판정 필드명 (예: "Result"). `None` = 미확인/미사용.
        failure_value: `envelope_field`의 실패 값 (예: "fail").
        code_field: 에러코드 필드명 (예: "ResultCode"). `None` = 미확인/미사용.
        wiremock_reset: 테스트 서두에 `resetWireMock();`을 넣을지 여부.
            WireMock을 쓰지 않는 프로젝트에서 컴파일 실패를 유발하므로 기본 False.
    """
    auth_headers: Optional[list] = None
    error_status: Optional[int] = None
    envelope_field: Optional[str] = None
    failure_value: Optional[str] = None
    code_field: Optional[str] = None
    wiremock_reset: bool = False

    @property
    def headers_known(self) -> bool:
        return self.auth_headers is not None

    @property
    def envelope_known(self) -> bool:
        return bool(self.envelope_field) and self.failure_value is not None

    def to_dict(self) -> dict:
        return {
            "auth_headers": self.auth_headers,
            "error_status": self.error_status,
            "envelope_field": self.envelope_field,
            "failure_value": self.failure_value,
            "code_field": self.code_field,
            "wiremock_reset": self.wiremock_reset,
        }


UNKNOWN_CONTRACT = SnippetContract()


def header_constant_name(header_name: str) -> str:
    """헤더명을 Java 상수명으로 변환. 'Access-Key' → ACCESS_KEY, 'X-Api-Key' → X_API_KEY."""
    const = re.sub(r"[^0-9A-Za-z]+", "_", header_name).strip("_").upper()
    if not const:
        return "HEADER_VALUE"
    if const[0].isdigit():
        const = "H_" + const
    return const


def build_header_lines(contract: SnippetContract, indent: str = "            ") -> str:
    """인증 헤더 라인 생성. 미확인이면 코드 대신 TODO 주석을 반환."""
    if not contract.headers_known:
        return _TODO_HEADERS
    lines = []
    for name in contract.auth_headers:
        lines.append(
            f'{indent}.header("{_escape_java_string(name)}", {header_constant_name(name)})')
    return "\n".join(lines)


def java_literal(value) -> str:
    """실측값을 **타입에 맞는 Java 리터럴**로 변환한다.

    응답 계약의 실패 값이 JSON boolean/number이면 문자열로 감싸면 안 된다
    (`equalTo("False")`는 절대 매칭되지 않는다). 문자열은 반드시 이스케이프한다 —
    따옴표·역슬래시가 그대로 들어가면 생성 코드가 컴파일되지 않는다.
    """
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # Java float 리터럴 모호성 방지: double로 명시
        return f"{value}d"
    if value is None:
        return "null"
    return f'"{_escape_java_string(value)}"'


def build_failure_assertions(contract: SnippetContract,
                             expected_error=None,
                             indent: str = "            ") -> str:
    """`.then().log().all()` 뒤에 붙는 실패 응답 단언 블록 생성.

    반환 문자열은 항상 `.then().log().all()` 직후에 이어붙여도 컴파일되는 형태다
    (세미콜론 포함). 계약이 미확인이면 단언 대신 TODO 주석만 남긴다.
    """
    asserts = []
    todos = []

    if contract.error_status is not None:
        asserts.append(f"{indent}.statusCode({contract.error_status})")
    else:
        todos.append(
            "        // TODO: 실측 후 확정 — 검증 실패 시의 실제 HTTP 상태코드를 확인한 뒤\n"
            "        //       .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)"
        )

    if contract.envelope_known:
        asserts.append(
            f'{indent}.body("{_escape_java_string(contract.envelope_field)}", '
            f'equalTo({java_literal(contract.failure_value)}))'
        )
    else:
        todos.append(
            "        // TODO: 실측 후 확정 — 이 API의 실패 응답 스키마가 확인되지 않았습니다.\n"
            "        //       실제 응답 body를 확인한 뒤 .body(\"<필드>\", equalTo(\"<실측값>\"))를 추가하세요."
        )

    if contract.code_field:
        code_field = _escape_java_string(contract.code_field)
        if _is_known_error_code(expected_error):
            asserts.append(
                f'{indent}.body("{code_field}", equalTo({java_literal(str(expected_error))}))'
            )
        else:
            asserts.append(f'{indent}.body("{code_field}", notNullValue())')
            todos.append(
                '        // TODO: 실측 후 확정 — 기대 에러코드를 실제 응답으로 확인 후 '
                'equalTo("<실측값>")로 교체'
            )
    elif _is_known_error_code(expected_error):
        todos.append(
            f"        // 참고: 정적 분석이 추정한 에러코드 = {expected_error} "
            "(에러코드 필드명 미확인 — 실측 후 단언 추가)"
        )

    if asserts:
        block = "\n".join(asserts) + ";"
    else:
        block = f"{indent};"

    if todos:
        block += "\n" + "\n".join(todos)
    return block


URLENC_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("{display_name}")
    void {method_name}() throws Exception {{
{prelude}        given().log().all()
{content_type_line}{header_lines}
{param_lines}
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
    }}"""

JSON_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("{display_name}")
    void {method_name}() throws Exception {{
{prelude}        String body = {json_body};

        given().log().all()
            .contentType(ContentType.JSON)
{header_lines}
            .body(body)
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
    }}"""

# API-level tampering templates (content-type aware)

EMPTY_BODY_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_emptyBody - 요청 body 없이 전송")
    void invalidInput_api_emptyBody() throws Exception {{
        given().log().all()
{content_type_line}{header_lines}
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
    }}"""

OVERFLOW_URLENC_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_overflow - 과도하게 큰 데이터 전송")
    void invalidInput_api_overflow() throws Exception {{
        String oversized = "A".repeat(10240);
        given().log().all()
{content_type_line}{header_lines}
            .{param_call}("{first_param}", oversized)
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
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
{header_lines}
            .body(body)
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
    }}"""

XSS_URLENC_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_xss - XSS/SQL injection 문자열 전송")
    void invalidInput_api_xss() throws Exception {{
        given().log().all()
{content_type_line}{header_lines}
            .{param_call}("{first_param}", "<script>alert('xss')</script>")
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
    }}"""

XSS_JSON_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_xss - XSS/SQL injection 문자열 전송")
    void invalidInput_api_xss() throws Exception {{
        String body = "{{\\"{first_param}\\": \\"<script>alert('xss')</script>\\"}}";
        given().log().all()
            .contentType(ContentType.JSON)
{header_lines}
            .body(body)
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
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
{header_lines}
{bad_header_body_line}        .when()
            .{http_call}(API_PATH)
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
{header_lines}
        .when()
            .{wrong_method_call}(API_PATH)
        .then().log().all();
        // TODO: 실측 후 확정 — 미지원 메서드에 대한 실제 상태코드(예: 405 또는 200)를
        // 확인한 뒤 .statusCode(<실측값>) 단일 어설션을 추가할 것 (복수 값 허용 matcher 금지)
    }}"""

# GET/DELETE(query 스타일)는 body를 보낼 수 없으므로 query 기반 구조 변조:
# 예상치 못한 필드 주입 + 중첩 스타일 키 전송
STRUCTURE_TAMPER_QUERY_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_structureTamper - 필드 구조 변조 (query)")
    void invalidInput_api_structureTamper() throws Exception {{
        given().log().all()
{header_lines}
            .queryParam("__injected__", "true")
            .queryParam("{first_param}[nested]", "1")
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
    }}"""

STRUCTURE_TAMPER_TEMPLATE = """\
    @Test
    @Order({order})
    @DisplayName("invalidInput_api_structureTamper - 필드 구조 변조")
    void invalidInput_api_structureTamper() throws Exception {{
        String tampered = "{{\\"__injected__\\": true, \\"nested\\": {{\\"deep\\": 1}}}}";
        given().log().all()
            .contentType(ContentType.JSON)
{header_lines}
            .body(tampered)
        .when()
            .{http_call}(API_PATH)
        .then().log().all()
{assert_block}
    }}"""


def _simplify_param_name(accessor: str) -> str:
    """accessor 체인에서 leaf 파라미터명 추출.
    예: orderApimDTO.getOrderDetailDTO().getMrktId() → mrktId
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


# body 없는 요청으로 취급하는 HTTP 메서드 — query param 전송 + contentType 생략 (B3)
_QUERY_STYLE_METHODS = {"GET", "DELETE"}
_KNOWN_HTTP_METHODS = {"GET", "POST", "PUT", "DELETE", "PATCH"}


def _normalize_http_method(http_method: str) -> str:
    m = (http_method or "POST").strip().upper()
    return m if m in _KNOWN_HTTP_METHODS else "POST"


def _http_call(http_method: str) -> str:
    """RestAssured 요청 메서드 호출명. 예: 'GET' → 'get' (B3)."""
    return _normalize_http_method(http_method).lower()


def _is_query_style(http_method: str) -> bool:
    """GET/DELETE는 body 대신 query param으로 전송한다 (B3)."""
    return _normalize_http_method(http_method) in _QUERY_STYLE_METHODS


def _prelude(contract: SnippetContract) -> str:
    """테스트 본문 서두 (WireMock reset 등). 비어 있으면 빈 문자열."""
    if contract.wiremock_reset:
        return "        resetWireMock();\n"
    return ""


def _valid_filler(param_name: str, param_types: Optional[dict]):
    """정상값 필러: 숫자형이면 숫자, 그 외 문자열 상수."""
    java_type = (param_types or {}).get(param_name, "")
    if java_type in _NUMERIC_JAVA_TYPES:
        return 100
    return f"VALID_{param_name.upper()}"


def generate_param_case_snippet(case_case: dict, all_params: list,
                                content_type: str = "URLENC",
                                order: int = 10,
                                param_types: Optional[dict] = None,
                                contract: Optional[SnippetContract] = None,
                                http_method: str = "POST") -> str:
    """파라미터 레벨 Invalid Input Java 코드 스니펫 생성.

    Args:
        case_case: {"id": str, "param": str, "mutation": str,
                   "mutated_value": any, "expected_error": str}
        all_params: 전체 파라미터명 목록 (정상값으로 채울 다른 파라미터들)
        content_type: "URLENC" | "JSON"
        order: @Order 값
        param_types: {param_name: java_type} — 숫자형 필러/비인용 값 처리용
        contract: 실측된 인증 헤더 / 응답 계약. 미지정 시 전부 "미확인"으로 처리.
        http_method: 요청 HTTP 메서드 (B3). GET/DELETE면 query param + `.get()/.delete()`,
            그 외는 form/body + 해당 메서드 호출.
    """
    contract = contract or UNKNOWN_CONTRACT
    param = case_case["param"]
    mutation = case_case["mutation"]
    mutated = case_case.get("mutated_value")
    expected_error = case_case.get("expected_error", "UNKNOWN")
    method_name = case_case["id"]
    display_name = f"{method_name} - {_mutation_description(mutation, param)}"
    assert_block = build_failure_assertions(contract, expected_error)
    http_call = _http_call(http_method)
    query_style = _is_query_style(http_method)

    if content_type == "URLENC" or query_style:
        param_call = "queryParam" if query_style else "formParam"
        content_type_line = ("" if query_style
                             else "            .contentType(ContentType.URLENC)\n")
        lines = []
        for p in all_params:
            if p == param:
                if mutation == "NULL":
                    lines.append(f"            // {p} 파라미터 제외 (NULL 테스트)")
                elif isinstance(mutated, (int, float)) and not isinstance(mutated, bool):
                    lines.append(f'            .{param_call}("{p}", "{mutated}")')
                else:
                    val = _escape_java_string(mutated)
                    lines.append(f'            .{param_call}("{p}", "{val}")')
            else:
                filler = _valid_filler(p, param_types)
                if isinstance(filler, int):
                    lines.append(f'            .{param_call}("{p}", "{filler}")')
                else:
                    lines.append(f'            .{param_call}("{p}", {p.upper()}_VALID)')
        param_lines = "\n".join(lines)

        return URLENC_TEMPLATE.format(
            order=order,
            display_name=display_name,
            method_name=method_name,
            prelude=_prelude(contract),
            content_type_line=content_type_line,
            header_lines=build_header_lines(contract),
            param_lines=param_lines,
            http_call=http_call,
            assert_block=assert_block,
        )
    else:
        return _generate_json_snippet(case_case, all_params, order, display_name,
                                      method_name, assert_block, param_types, contract,
                                      http_call=http_call)


def _generate_json_snippet(case_case, all_params, order, display_name,
                           method_name, assert_block, param_types=None,
                           contract: Optional[SnippetContract] = None,
                           http_call: str = "post"):
    contract = contract or UNKNOWN_CONTRACT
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
        prelude=_prelude(contract),
        header_lines=build_header_lines(contract),
        json_body=json_body,
        http_call=http_call,
        assert_block=assert_block,
    )


def generate_api_level_snippets(first_param: str = "param",
                                start_order: int = 50,
                                content_type: str = "URLENC",
                                http_method: str = "POST",
                                contract: Optional[SnippetContract] = None) -> list:
    """API 레벨 변조 패턴 6개의 Java 스니펫 생성 (요청 방식·HTTP 메서드에 맞춰 생성)."""
    contract = contract or UNKNOWN_CONTRACT
    query_style = _is_query_style(http_method)
    ct = "JSON" if content_type == "JSON" and not query_style else "URLENC"
    wrong_ct = ("application/x-www-form-urlencoded" if ct == "JSON"
                else "application/xml")
    wrong_method = "GET" if _normalize_http_method(http_method) == "POST" else "POST"
    wrong_method_call = wrong_method.lower()
    http_call = _http_call(http_method)
    param_call = "queryParam" if query_style else "formParam"
    # query 스타일(GET/DELETE)은 contentType/body 자체를 내보내지 않는다
    content_type_line = ("" if query_style
                         else f"            .contentType(ContentType.{ct})\n")
    bad_header_body_line = ("" if query_style
                            else '            .body("invalid-content")\n')

    overflow_tmpl = OVERFLOW_JSON_TEMPLATE if ct == "JSON" else OVERFLOW_URLENC_TEMPLATE
    xss_tmpl = XSS_JSON_TEMPLATE if ct == "JSON" else XSS_URLENC_TEMPLATE
    structure_tamper_tmpl = (STRUCTURE_TAMPER_QUERY_TEMPLATE if query_style
                             else STRUCTURE_TAMPER_TEMPLATE)

    templates = [
        ("invalidInput_api_emptyBody", EMPTY_BODY_TEMPLATE),
        ("invalidInput_api_overflow", overflow_tmpl),
        ("invalidInput_api_xss", xss_tmpl),
        ("invalidInput_api_badHeader", BAD_HEADER_TEMPLATE),
        ("invalidInput_api_structureTamper", structure_tamper_tmpl),
        ("invalidInput_api_wrongMethod", WRONG_METHOD_TEMPLATE),
    ]
    header_lines = build_header_lines(contract)
    assert_block = build_failure_assertions(contract)
    result = []
    for i, (name, tmpl) in enumerate(templates):
        snippet = tmpl.format(
            order=start_order + i,
            first_param=first_param,
            content_type=ct,
            content_type_line=content_type_line,
            bad_header_body_line=bad_header_body_line,
            wrong_content_type=wrong_ct,
            wrong_method=wrong_method,
            wrong_method_call=wrong_method_call,
            http_call=http_call,
            param_call=param_call,
            header_lines=header_lines,
            assert_block=assert_block,
        )
        result.append({"id": name, "java_snippet": snippet})
    return result


def _escape_java_string(value) -> str:
    if value is None:
        return "null"
    s = str(value)
    return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
