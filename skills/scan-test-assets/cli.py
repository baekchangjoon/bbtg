#!/usr/bin/env python3
"""
scan-test-assets: 대상 저장소에 이미 존재하는 테스트 자산을 정적으로 스캔한다.

수집 대상:
  - 기존 테스트 클래스/메서드와 그 메서드가 커버하는 엔드포인트(HTTP method + path)
  - 공용 지원 클래스(abstract 베이스, *Support/*Base 등)와 재사용 가능한 멤버
  - 태그/네이밍 규약(@Tag 상속 포함, 클래스명 접미사 분포)
  - 빌드 태스크의 include/exclude 필터(Gradle useJUnitPlatform, Maven surefire/failsafe)
  - 위 필터로 각 테스트 클래스가 실제로 선택되는지에 대한 정적 예측

설계: docs/design/existing-test-asset-scan.md
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Add common_lib to path
_plugin_root = Path(__file__).resolve().parent.parent.parent  # bbtg plugin root
sys.path.append(str(_plugin_root / "skills"))

from common_lib.source_parser import JavaParser, TREE_SITTER_AVAILABLE  # noqa: E402
from common_lib import build_cli  # noqa: E402  (4d: --layout / runtime.json 은 build_cli 하나)
from common_lib.entry_point import dbjob_pascal_name  # noqa: E402  (inspect-batch 와 같은 pascal_name 단일 정의)
from common_lib.entry_point import EXECUTOR_SELECTOR_RE, QUARTZ_SCHED_SELECTOR_RE, find_batch_map  # noqa: E402  (4b — 저장 pascal_name 조회)
from common_lib.entry_point import CRON_SELECTOR_ERROR, CRON_SELECTOR_RE  # noqa: E402  (4c 선택자 cron <main FQN>#<method>@<k>)

SCHEMA_VERSION = "1.0"

DEFAULT_TEST_ROOTS = [
    "src/test/java",
    "src/it/java",
    "src/integration-test/java",
    "src/integrationTest/java",
    "src/blackboxTest/java",
]

TEST_METHOD_ANNOTATIONS = ("@Test", "@ParameterizedTest", "@RepeatedTest", "@TestFactory", "@TestTemplate")

HTTP_VERBS = ("get", "post", "put", "patch", "delete", "head", "options")

# TestRestTemplate style: getForEntity / postForObject / ...
_REST_TEMPLATE_RE = re.compile(r"^(get|post|put|patch|delete|head|options)For(?:Entity|Object)$")

# MockMvc ResultMatcher: status().isNotFound()
MOCKMVC_STATUS_NAMES = {
    "isOk": 200, "isCreated": 201, "isAccepted": 202, "isNoContent": 204,
    "isMovedPermanently": 301, "isFound": 302, "isNotModified": 304,
    "isBadRequest": 400, "isUnauthorized": 401, "isPaymentRequired": 402,
    "isForbidden": 403, "isNotFound": 404, "isMethodNotAllowed": 405,
    "isNotAcceptable": 406, "isRequestTimeout": 408, "isConflict": 409,
    "isGone": 410, "isPreconditionFailed": 412, "isPayloadTooLarge": 413,
    "isUriTooLong": 414, "isUnsupportedMediaType": 415, "isUnprocessableEntity": 422,
    "isTooManyRequests": 429, "isInternalServerError": 500, "isNotImplemented": 501,
    "isBadGateway": 502, "isServiceUnavailable": 503, "isGatewayTimeout": 504,
}

# HttpStatus.OK / HttpStatus.SC_OK / Response.Status.OK
HTTP_STATUS_CONSTANTS = {
    "OK": 200, "CREATED": 201, "ACCEPTED": 202, "NO_CONTENT": 204,
    "BAD_REQUEST": 400, "UNAUTHORIZED": 401, "PAYMENT_REQUIRED": 402,
    "FORBIDDEN": 403, "NOT_FOUND": 404, "METHOD_NOT_ALLOWED": 405,
    "NOT_ACCEPTABLE": 406, "REQUEST_TIMEOUT": 408, "CONFLICT": 409,
    "GONE": 410, "PRECONDITION_FAILED": 412, "PAYLOAD_TOO_LARGE": 413,
    "URI_TOO_LONG": 414, "UNSUPPORTED_MEDIA_TYPE": 415, "UNPROCESSABLE_ENTITY": 422,
    "TOO_MANY_REQUESTS": 429, "INTERNAL_SERVER_ERROR": 500, "NOT_IMPLEMENTED": 501,
    "BAD_GATEWAY": 502, "SERVICE_UNAVAILABLE": 503, "GATEWAY_TIMEOUT": 504,
}

# 블랙박스 원칙 위반 키워드 (지원 클래스 재사용 가능 여부 판정용)
BLACK_BOX_VIOLATION_KEYWORDS = (
    "@SpringBootTest", "@WebMvcTest", "@DataJpaTest", "@MockBean", "@MockitoBean",
    "@Autowired", "@Mock", "@InjectMocks", "@Transactional",
    "mockStatic", "mockConstruction", "MockedConstruction", "@TestConfiguration",
)

# Surefire / Failsafe 기본 include 패턴
SUREFIRE_DEFAULT_INCLUDES = ["**/Test*.java", "**/*Test.java", "**/*Tests.java", "**/*TestCase.java"]
FAILSAFE_DEFAULT_INCLUDES = ["**/IT*.java", "**/*IT.java", "**/*ITCase.java"]

_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


# ---------------------------------------------------------------------------
# 저수준 소스 스캐닝 유틸
# ---------------------------------------------------------------------------

def _read_balanced(text: str, start: int, open_ch: str = "(", close_ch: str = ")"):
    """text[start:] 를 여는 괄호 직후로 보고 짝이 맞는 닫는 괄호까지의 내용을 반환.

    Returns:
        (content, index_after_close). 짝을 못 찾으면 (text[start:], len(text)).
    """
    depth = 1
    i = start
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == '"' or ch == "'":
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    break
                i += 1
            i += 1
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return text[start:i], i + 1
        i += 1
    return text[start:], n


def strip_comments(source: str) -> str:
    """문자열 리터럴은 보존하면서 `//` 와 `/* */` 주석을 제거한다.

    주석 처리된 코드를 살아있는 코드로 오인하면(예: 주석 안의 `get("/old")` 나
    `excludeTags 'slow'`) 커버리지 맵과 빌드 필터가 그대로 오염된다.
    줄바꿈은 보존해 줄 단위 파싱(`_parse_test_patterns`)이 깨지지 않게 한다.
    """
    out = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        if ch == '"' or ch == "'":
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(source[i])
                if source[i] == "\\":
                    i += 1
                    if i < n:
                        out.append(source[i])
                    i += 1
                    continue
                if source[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            while i < n and source[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            i += 2
            while i + 1 < n and not (source[i] == "*" and source[i + 1] == "/"):
                if source[i] == "\n":
                    out.append("\n")
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _split_top_level(expr: str, sep: str) -> list:
    """문자열 리터럴과 괄호 중첩을 존중하며 최상위 레벨에서만 분리."""
    parts = []
    buf = []
    depth = 0
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == '"' or ch == "'":
            quote = ch
            buf.append(ch)
            i += 1
            while i < n:
                buf.append(expr[i])
                if expr[i] == "\\":
                    i += 1
                    if i < n:
                        buf.append(expr[i])
                    i += 1
                    continue
                if expr[i] == quote:
                    i += 1
                    break
                i += 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    parts.append("".join(buf))
    return parts


def _unescape_java_string(s: str) -> str:
    return (s.replace('\\"', '"').replace("\\\\", "\\")
             .replace("\\n", "\n").replace("\\t", "\t").replace("\\r", "\r"))


def collect_string_constants(source: str) -> dict:
    """클래스 소스에서 `... final String NAME = "literal";` 상수를 수집."""
    source = strip_comments(source)
    constants = {}
    # 값 부분은 문자열 리터럴을 하나의 토큰으로 소비한다. 단순 `[^;]+` 는 값 안에 세미콜론이
    # 들어간 상수("a;b" 같은 구분자 상수)를 중간에서 끊어버린다.
    pattern = re.compile(
        r"\b(?:public|protected|private)?\s*(?:static\s+)?final\s+String\s+(\w+)\s*=\s*"
        r"((?:\"(?:[^\"\\]|\\.)*\"|[^;\"])+);")
    for m in pattern.finditer(source):
        name = m.group(1)
        value = _resolve_string_expr(m.group(2), constants, allow_unknown=False)
        if value is not None:
            constants[name] = value
    return constants


def _resolve_string_expr(expr: str, constants: dict, allow_unknown: bool = True):
    """문자열 연결 표현식을 최대한 해석. 미해석 조각은 '{}' 로 축약.

    allow_unknown=False 이면 하나라도 해석 불가 시 None 을 반환한다.
    """
    pieces = []
    for raw in _split_top_level(expr, "+"):
        part = raw.strip()
        if not part:
            continue
        if len(part) >= 2 and part.startswith('"') and part.endswith('"'):
            pieces.append(_unescape_java_string(part[1:-1]))
            continue
        if re.fullmatch(r"\w+", part) and part in constants:
            pieces.append(constants[part])
            continue
        # System.getProperty("x", "http://...") 같은 형태는 기본값을 사용
        m = re.match(r'System\.getProperty\(\s*"[^"]*"\s*,\s*"([^"]*)"\s*\)', part)
        if m:
            pieces.append(m.group(1))
            continue
        if not allow_unknown:
            return None
        pieces.append("{}")
    return "".join(pieces)


def canonical_path(path: str) -> str:
    """경로를 중복 판정용 정규 형태로 변환.

    - 쿼리스트링 제거(별도 반환은 extract_endpoints 에서 처리)
    - scheme://host 제거
    - 가변 세그먼트({id}, 숫자, UUID, 미해석 '{}')를 모두 '{}' 로 통일
    """
    path = path.split("?", 1)[0].split("#", 1)[0]
    m = re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://[^/]*(/.*)?$", path)
    if m:
        path = m.group(1) or "/"
    if not path.startswith("/"):
        path = "/" + path
    segments = []
    for seg in path.split("/"):
        if seg == "":
            segments.append(seg)
        elif seg.startswith("{") and seg.endswith("}"):
            segments.append("{}")
        elif re.fullmatch(r"-?\d+(?:\.\d+)?", seg):
            segments.append("{}")
        elif _UUID_RE.match(seg):
            segments.append("{}")
        elif "{}" in seg or "%" in seg:
            segments.append("{}")
        elif not re.fullmatch(r"[A-Za-z0-9_.~-]+", seg):
            # 인코딩되지 않은 특수문자를 담은 세그먼트는 변조용 리터럴로 간주
            segments.append("{}")
        else:
            segments.append(seg)
    result = "/".join(segments)
    if len(result) > 1 and result.endswith("/"):
        result = result[:-1]
    return result or "/"


_QUERY_PARAM_RE = re.compile(r"\.(?:queryParam|queryParams|param)\s*\(\s*\"([^\"]+)\"")


def _statement_bounds(body: str, pos: int) -> tuple:
    """pos 를 포함하는 '문장'(세미콜론 구분)의 [시작, 끝) 범위."""
    start = body.rfind(";", 0, pos)
    start = 0 if start < 0 else start + 1
    end = body.find(";", pos)
    end = len(body) if end < 0 else end + 1
    return start, end


def _query_keys(path: str, body: str, call_start: int) -> list:
    """경로의 쿼리스트링 + 같은 문장의 queryParam(...) 호출에서 쿼리 키를 수집.

    REST Assured 는 verb 호출 *앞*에 `.queryParam(...)` 이 오고
    (`given().queryParam("lastName", "Davis").when().get(path)`),
    MockMvc 는 verb 호출 *뒤*에 온다
    (`get("/api/owners").param("lastName", "Davis")`).
    한쪽만 보면 필터 있는 검색이 필터 없는 전체 조회와 같은 서명이 되어,
    나중에 전체 조회 케이스가 오탐 duplicate 로 생략될 수 있다.
    따라서 앞뒤 모두 보되, 범위는 같은 문장으로 한정해 옆 문장의 파라미터를 끌어오지 않는다.
    """
    keys = set()
    if "?" in path:
        for pair in path.split("?", 1)[1].split("&"):
            if pair:
                keys.add(pair.split("=", 1)[0])
    start, end = _statement_bounds(body, call_start)
    for m in _QUERY_PARAM_RE.finditer(body, start, end):
        keys.add(m.group(1))
    return sorted(keys)


def extract_endpoints(body: str, constants: dict) -> list:
    """메서드 본문에서 (HTTP method, path) 쌍을 추출."""
    body = strip_comments(body)
    endpoints = []
    seen = set()
    pattern = re.compile(r"(?:\.\s*|\b)(\w+)\s*\(")
    for m in pattern.finditer(body):
        name = m.group(1)
        verb = None
        arg_index = 0
        if name in HTTP_VERBS:
            verb = name.upper()
        elif _REST_TEMPLATE_RE.match(name):
            verb = _REST_TEMPLATE_RE.match(name).group(1).upper()
        elif name == "exchange":
            verb = None  # 2번째 인자에서 결정
        elif name == "request":
            verb = None  # RestAssured request(Method.GET, "/x")
            arg_index = 1
        else:
            continue

        args_src, _end = _read_balanced(body, m.end())
        args = _split_top_level(args_src, ",")

        if name == "exchange":
            if len(args) < 2:
                continue
            vm = re.search(r"HttpMethod\.(\w+)", args[1])
            if not vm:
                continue
            verb = vm.group(1).upper()
        elif name == "request":
            if len(args) < 2:
                continue
            vm = re.search(r"(?:Method\.)?([A-Z]+)", args[0])
            if not vm or vm.group(1).lower() not in HTTP_VERBS:
                continue
            verb = vm.group(1).upper()

        # WebTestClient: .get().uri("/x")
        if name in HTTP_VERBS and args_src.strip() == "":
            tail = body[m.end():m.end() + 200]
            um = re.match(r"\s*\)?\s*\.\s*uri\s*\(", tail)
            if um:
                uri_args, _ = _read_balanced(body, m.end() + um.end())
                args = _split_top_level(uri_args, ",")
                arg_index = 0
            else:
                continue

        if arg_index >= len(args):
            continue
        raw = _resolve_string_expr(args[arg_index], constants)
        if raw is None:
            continue
        raw = raw.strip()
        if not (raw.startswith("/") or "://" in raw):
            continue

        canon = canonical_path(raw)
        qkeys = _query_keys(raw, body, m.start())
        key = (verb, canon, tuple(qkeys))
        if key in seen:
            continue
        seen.add(key)
        endpoints.append({
            "http_method": verb,
            "path": canon,
            "raw_path": raw,
            "query_keys": qkeys,
            # 상태 매처를 위치로 귀속시키기 위한 소스 오프셋(주석 제거 후 좌표계).
            "pos": m.start(),
        })
    return endpoints


def _status_codes_from(expr: str) -> list:
    found = []
    for token in re.finditer(r"\b(\d{3})\b", expr):
        code = int(token.group(1))
        if 100 <= code <= 599:
            found.append(code)
    for token in re.finditer(r"(?:HttpStatus|Status|SC)\.(?:SC_)?([A-Z_]+)", expr):
        if token.group(1) in HTTP_STATUS_CONSTANTS:
            found.append(HTTP_STATUS_CONSTANTS[token.group(1)])
    return found


def extract_status_matchers(body: str) -> list:
    """메서드 본문의 상태코드 매처를 **소스 위치와 함께** 수집.

    위치를 보존해야 상태코드를 올바른 엔드포인트에 귀속시킬 수 있다.
    위치를 버리고 전역 집계만 하면, 사전조건 호출의 상태코드가 대상 엔드포인트에
    조작되어 붙어 실제로 검증되지 않은 시나리오가 '이미 커버됨'으로 오판된다.

    Returns:
        [{"pos": int, "codes": [int], "ambiguous": bool}, ...] (위치 오름차순)
    """
    body = strip_comments(body)
    matchers = []

    # RestAssured: statusCode(...)
    for m in re.finditer(r"\bstatusCode\s*\(", body):
        args, _ = _read_balanced(body, m.end())
        codes = _status_codes_from(args)
        if not codes:
            continue
        ambiguous = len(codes) > 1 or any(k in args for k in ("anyOf", "either", "oneOf", "in("))
        matchers.append({"pos": m.start(), "codes": codes, "ambiguous": ambiguous})

    # MockMvc: status().isNotFound() / status().is(404)
    for m in re.finditer(r"\bstatus\s*\(\s*\)\s*\.\s*(\w+)\s*\(", body):
        name = m.group(1)
        if name in MOCKMVC_STATUS_NAMES:
            matchers.append({"pos": m.start(), "codes": [MOCKMVC_STATUS_NAMES[name]],
                             "ambiguous": False})
        elif name in ("is", "isEqualTo"):
            args, _ = _read_balanced(body, m.end())
            codes = _status_codes_from(args)
            if codes:
                matchers.append({"pos": m.start(), "codes": codes, "ambiguous": len(codes) > 1})

    # WebTestClient: expectStatus().isOk()
    for m in re.finditer(r"\bexpectStatus\s*\(\s*\)\s*\.\s*(\w+)\s*\(", body):
        name = m.group(1)
        if name in MOCKMVC_STATUS_NAMES:
            matchers.append({"pos": m.start(), "codes": [MOCKMVC_STATUS_NAMES[name]],
                             "ambiguous": False})

    # assertEquals(404, response.getStatusCode()) 형태
    for m in re.finditer(r"\bassert(?:Equals|That)\s*\(", body):
        args, _ = _read_balanced(body, m.end())
        if "tatus" not in args:
            continue
        codes = _status_codes_from(args)
        if codes:
            matchers.append({"pos": m.start(), "codes": codes, "ambiguous": len(codes) > 1})

    matchers.sort(key=lambda x: x["pos"])
    return matchers


def extract_expected_status(body: str) -> tuple:
    """메서드 전체의 기대 상태코드 집계.

    Returns:
        (sorted_status_list, certain) — certain 은 단일 확정값일 때만 True.
    """
    matchers = extract_status_matchers(body)
    statuses = []
    certain = True
    for mt in matchers:
        statuses.extend(mt["codes"])
        if mt["ambiguous"]:
            certain = False
    unique = sorted(set(statuses))
    if len(unique) > 1:
        certain = False
    return unique, certain


def attribute_statuses(endpoints: list, matchers: list) -> None:
    """상태 매처를 **가장 가까운 선행 엔드포인트**에 귀속시킨다 (in-place).

    각 엔드포인트에 `expected_status` 와 `status_certain` 을 채운다.

    안전 규칙(비대칭 비용 원칙): 메서드가 엔드포인트를 2개 이상 호출하면 귀속이
    맞더라도 `status_certain` 을 False 로 강등한다. 다단계 메서드에서 귀속이 어긋나면
    곧바로 오탐 duplicate(조용한 커버리지 구멍)로 이어지는데, 강등의 대가는 중복 생성
    한 건뿐이기 때문이다.
    """
    for ep in endpoints:
        ep["expected_status"] = []
        ep["status_certain"] = False
    if not endpoints:
        return
    ordered = sorted(endpoints, key=lambda e: e["pos"])
    for mt in matchers:
        owner = None
        for ep in ordered:
            if ep["pos"] <= mt["pos"]:
                owner = ep
            else:
                break
        if owner is None:
            # 어떤 엔드포인트보다도 앞선 매처는 귀속시키지 않는다(조작 방지).
            continue
        owner["expected_status"].extend(mt["codes"])
        owner.setdefault("_ambiguous", False)
        if mt["ambiguous"]:
            owner["_ambiguous"] = True

    multi = len(ordered) > 1
    for ep in ordered:
        codes = sorted(set(ep["expected_status"]))
        ep["expected_status"] = codes
        ep["status_certain"] = (
            len(codes) == 1 and not ep.pop("_ambiguous", False) and not multi
        )
        ep.pop("_ambiguous", None)


_INTENT_STOPWORDS = frozenset({
    "test", "tests", "it", "the", "a", "an", "and", "or", "of", "to", "for", "with", "is",
    "are", "was", "returns", "return", "should", "when", "then", "given", "api", "http",
    "case", "verify", "verifies", "check", "checks", "happypath", "happy", "path",
    "invalidinput", "invalid", "input", "errorpath", "error", "ntc", "vtc", "atc",
    # 어떤 시나리오에도 붙을 수 있는 무의미한 수식어 — 변별력이 없다.
    "success", "successful", "successfully", "valid", "ok", "works", "work", "correctly",
})

# HTTP 메서드에서 자연히 파생되는 동사 — 같은 엔드포인트의 모든 시나리오가 공유하므로 변별력이 없다.
_VERB_SYNONYMS = {
    "GET": {"get", "list", "find", "fetch", "retrieve", "read", "load", "lookup"},
    "POST": {"post", "create", "add", "register", "insert", "save", "submit"},
    "PUT": {"put", "update", "modify", "replace", "edit"},
    "PATCH": {"patch", "update", "modify", "edit"},
    "DELETE": {"delete", "remove", "destroy", "erase"},
    "HEAD": {"head"},
    "OPTIONS": {"options"},
}


def endpoint_vocabulary(http_method: str, path: str) -> set:
    """엔드포인트 자체에서 파생되는 토큰 집합.

    `/api/owners` 의 POST 시나리오는 정상 생성이든 경계 길이든 XSS 든 전부
    'create', 'owner' 를 이름에 갖는다. 이런 토큰으로 의도 일치를 판정하면
    서로 다른 시나리오가 같은 것으로 오인되어 오탐 duplicate 가 발생한다.
    """
    vocab = set(_VERB_SYNONYMS.get((http_method or "").upper(), set()))
    for seg in (path or "").split("/"):
        for token in _name_tokens(seg):
            vocab.add(token)
            if token.endswith("s") and len(token) > 3:
                vocab.add(token[:-1])   # owners -> owner
            else:
                vocab.add(token + "s")  # owner -> owners
    return vocab


def intent_matches(plan_tokens: set, existing_tokens: set, vocab: set) -> bool:
    """엔드포인트 파생 토큰을 제거한 뒤 **변별 토큰**으로 의도 일치를 판정.

    - 양쪽 다 변별 토큰이 없으면(둘 다 '기본 시나리오') 일치로 본다.
    - 한쪽만 변별 토큰을 가지면 다른 시나리오다 → 불일치(생성).
    - 둘 다 가지면 교집합이 있어야 일치.
    """
    plan_disc = {t for t in plan_tokens if t not in vocab}
    existing_disc = {t for t in existing_tokens if t not in vocab}
    if not plan_disc and not existing_disc:
        return True
    if not plan_disc or not existing_disc:
        return False
    return bool(plan_disc & existing_disc)


def intent_tokens(*texts) -> list:
    """메서드명/@DisplayName 에서 시나리오 의도 토큰을 뽑는다.

    중복 판정 2단계(시나리오 의도 일치)의 기계적 비교 근거로 쓴다.
    camelCase/snake_case 를 분해하고 불용어와 경로/숫자 토큰을 제거한다.
    """
    tokens = set()
    for text in texts:
        if not text:
            continue
        chunks = re.split(r"[^A-Za-z0-9]+", text)
        for chunk in chunks:
            for part in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+", chunk):
                low = part.lower()
                if len(low) < 3 or low in _INTENT_STOPWORDS or low.isdigit():
                    continue
                tokens.add(low)
    return sorted(tokens)


def scenario_class_for(status: int) -> str:
    if 200 <= status < 300:
        return "happy_path"
    if status in (400, 415, 422):
        return "invalid_input"
    return "error_path"


# ---------------------------------------------------------------------------
# 빌드 필터 파싱
# ---------------------------------------------------------------------------

def _quoted_list(text: str) -> list:
    return [m.group(1) for m in re.finditer(r"""['"]([^'"]+)['"]""", text)]


def _read_block(text: str, start_index: int):
    """start_index 이후 첫 '{' 부터 짝이 맞는 '}' 까지의 내용을 반환. 없으면 None."""
    brace = text.find("{", start_index)
    if brace < 0:
        return None
    # 같은 줄 근처가 아니면(다른 구문이 끼면) 무시
    if "\n" in text[start_index:brace] and text[start_index:brace].strip() not in ("", ")"):
        return None
    content, _ = _read_balanced(text, brace + 1, "{", "}")
    return content


def _parse_junit_platform_filters(block: str) -> tuple:
    include_tags, exclude_tags = [], []
    for m in re.finditer(r"\buseJUnitPlatform\b", block):
        inner = _read_block(block, m.end())
        if not inner:
            continue
        for tm in re.finditer(r"\bincludeTags\b\s*\(?([^\n)]*)", inner):
            include_tags.extend(_quoted_list(tm.group(1)))
        for tm in re.finditer(r"\bexcludeTags\b\s*\(?([^\n)]*)", inner):
            exclude_tags.extend(_quoted_list(tm.group(1)))
    return include_tags, exclude_tags


def _logical_lines(block: str) -> list:
    """괄호 균형을 맞춰 논리 라인을 재조립한다.

    Gradle 은 인자를 여러 줄에 걸쳐 쓸 수 있다:
        include(
          '**/*IT.class'
        )
    줄 단위로만 보면 이 필터를 통째로 놓쳐, 실제로는 제외될 클래스가
    '선택됨'으로 예측된다 — Step 5-B 가 막으려는 공허한 green 을 반대로 통과시킨다.
    """
    lines = []
    buf = []
    depth = 0
    for raw in block.splitlines():
        stripped = raw.strip()
        if not stripped:
            continue
        buf.append(stripped)
        depth += stripped.count("(") - stripped.count(")")
        if depth <= 0:
            lines.append(" ".join(buf))
            buf = []
            depth = 0
    if buf:
        lines.append(" ".join(buf))
    return lines


def _parse_test_patterns(block: str) -> tuple:
    """Test 태스크 블록에서 클래스 include/exclude 글롭 패턴만 뽑는다.

    `include` / `exclude` 뒤에는 반드시 단어 경계를 요구한다. 그러지 않으면
    `includeEngines('junit-jupiter')` 같은 JUnit Platform 옵션이 클래스 글롭으로 오인되어,
    어떤 클래스도 매칭되지 않아 전 클래스가 '선택 안 됨'으로 뒤집힌다.
    """
    includes, excludes = [], []
    for stripped in _logical_lines(block):
        if "Tags" in stripped or "Engines" in stripped:
            continue
        m = re.match(r"^includes?\b\s*[\(=]?\s*(.+)$", stripped, re.S)
        if m:
            includes.extend(_quoted_list(m.group(1)))
            continue
        m = re.match(r"^excludes?\b\s*[\(=]?\s*(.+)$", stripped, re.S)
        if m:
            excludes.extend(_quoted_list(m.group(1)))
            continue
        # filter { includeTestsMatching '...' } 및 filter.includeTestsMatching('...') 양쪽
        for fm in re.finditer(r"\b(include|exclude)TestsMatching\s*\(?\s*([^\n]*)", stripped):
            (includes if fm.group(1) == "include" else excludes).extend(_quoted_list(fm.group(2)))
    return includes, excludes


# (pattern, certainly_a_Test_task)
_GRADLE_TASK_PATTERNS = [
    # tasks.register('blackboxTest', Test) { ... } / tasks.register<Test>("x") { ... }
    (re.compile(r"""tasks\.register\s*\(\s*['"](\w+)['"]\s*,\s*Test\b"""), True),
    (re.compile(r"""tasks\.register<Test>\s*\(\s*['"](\w+)['"]"""), True),
    # task blackboxTest(type: Test) { ... }
    (re.compile(r"""\btask\s+(\w+)\s*\(\s*type\s*:\s*Test"""), True),
    # val x by tasks.registering(Test::class)
    (re.compile(r"""\bval\s+(\w+)\s+by\s+tasks\.registering\s*\(\s*Test::class"""), True),
    # tasks.named<Test>("x") / tasks.named("x", Test::class) — 타입이 명시됐으므로 확실하다.
    (re.compile(r"""tasks\.named\s*<Test>\s*\(\s*['"](\w+)['"]"""), True),
    (re.compile(r"""tasks\.named\s*\(\s*['"](\w+)['"]\s*,\s*Test(?:::class|\.class|\b)"""), True),
    # tasks.named('test') { ... } / tasks.test { ... } / bare `test { ... }`
    # 여는 중괄호는 lookahead 로만 확인한다. 정규식이 '{' 를 소비해 버리면 m.end() 가 중괄호를
    # 지나쳐, _read_block 이 *다음* 블록의 '{' 를 찾다가 실패해 태스크가 통째로 누락된다.
    (re.compile(r"""tasks\.named\s*\(\s*['"](\w+)['"]\s*\)"""), False),
    (re.compile(r"""\btasks\.(test)\s*(?=\{)"""), False),
    (re.compile(r"""(?m)^\s*(test)\s*(?=\{)"""), False),
]


def _brace_depth_at(text: str, index: int) -> int:
    """index 위치의 중괄호 깊이(문자열 리터럴 제외)."""
    depth = 0
    i = 0
    n = min(index, len(text))
    while i < n:
        ch = text[i]
        if ch == '"' or ch == "'":
            quote = ch
            i += 1
            while i < n:
                if text[i] == "\\":
                    i += 2
                    continue
                if text[i] == quote:
                    break
                i += 1
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        i += 1
    return depth


def parse_gradle_build(path: Path) -> list:
    text = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    tasks = {}
    for pattern, certain in _GRADLE_TASK_PATTERNS:
        for m in pattern.finditer(text):
            name = m.group(1)
            block = _read_block(text, m.end())
            if block is None:
                continue
            # 확실한 Test 타입이 아니면 JUnit 설정이 있는 블록만 테스트 태스크로 취급한다
            # (checkstyle 의 formatMain 같은 무관한 tasks.named 블록 제외)
            if not certain and "useJUnitPlatform" not in block and name != "test":
                continue
            # 최상위(depth 0)에 있는 선언만 태스크로 본다. sourceSets { test { ... } } 의
            # 중첩 블록은 Test 태스크가 아니라 소스셋 정의다.
            if not certain and _brace_depth_at(text, m.start()) != 0:
                continue
            inc_tags, exc_tags = _parse_junit_platform_filters(block)
            inc_pat, exc_pat = _parse_test_patterns(block)
            existing = tasks.get(name)
            if existing:
                existing["include_tags"] = sorted(set(existing["include_tags"] + inc_tags))
                existing["exclude_tags"] = sorted(set(existing["exclude_tags"] + exc_tags))
                existing["include_patterns"] = sorted(set(existing["include_patterns"] + inc_pat))
                existing["exclude_patterns"] = sorted(set(existing["exclude_patterns"] + exc_pat))
            else:
                tasks[name] = {
                    "name": name,
                    "kind": "gradle-test",
                    "profile": None,
                    "include_tags": inc_tags,
                    "exclude_tags": exc_tags,
                    "include_patterns": inc_pat,
                    "exclude_patterns": exc_pat,
                    "source": path.name,
                }
    return list(tasks.values())


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1]


def _plugin_filters(config_node) -> dict:
    def _values(name):
        out = []
        for child in config_node:
            if _strip_ns(child.tag) != name:
                continue
            if len(child):
                for gc in child:
                    if gc.text and gc.text.strip():
                        out.append(gc.text.strip())
            elif child.text and child.text.strip():
                out.extend([v.strip() for v in child.text.split(",") if v.strip()])
        return out

    return {
        "include_tags": _values("groups"),
        "exclude_tags": _values("excludedGroups"),
        "include_patterns": _values("includes"),
        "exclude_patterns": _values("excludes"),
    }


def parse_maven_build(path: Path) -> list:
    try:
        root = ET.parse(str(path)).getroot()
    except ET.ParseError:
        return []

    tasks = []

    def _scan_plugins(plugins_node, profile_id):
        if plugins_node is None:
            return
        for plugin in plugins_node:
            if _strip_ns(plugin.tag) != "plugin":
                continue
            artifact = ""
            base_config = None
            executions = []  # [(execution_id, configuration_node_or_None)]
            for child in plugin:
                name = _strip_ns(child.tag)
                if name == "artifactId":
                    artifact = (child.text or "").strip()
                elif name == "configuration":
                    base_config = child
                elif name == "executions":
                    for ex in child:
                        if _strip_ns(ex.tag) != "execution":
                            continue
                        ex_id, ex_cfg = "", None
                        for exc in ex:
                            if _strip_ns(exc.tag) == "id":
                                ex_id = (exc.text or "").strip()
                            elif _strip_ns(exc.tag) == "configuration":
                                ex_cfg = exc
                        executions.append((ex_id or "default", ex_cfg))
            if artifact == "maven-surefire-plugin":
                kind, task_name = "surefire", "test"
            elif artifact == "maven-failsafe-plugin":
                kind, task_name = "failsafe", "verify"
            else:
                continue

            base_filters = _plugin_filters(base_config) if base_config is not None else {
                "include_tags": [], "exclude_tags": [],
                "include_patterns": [], "exclude_patterns": []}

            def _emit(filters, suffix):
                display = task_name
                if profile_id:
                    display += "@" + profile_id
                if suffix:
                    display += "#" + suffix
                tasks.append({
                    "name": display, "kind": kind, "profile": profile_id,
                    "execution": suffix or None, "source": path.name,
                    **{k: sorted(set(v)) for k, v in filters.items()},
                })

            # Maven 은 execution 별로 독립 실행된다. 여러 execution 의 필터를 하나로 합치면
            # 한 execution 의 exclude 가 전체에 적용된 것처럼 보여, 실제로는 실행되는 클래스를
            # 미선택으로 오판한다. 따라서 execution 마다 별도 태스크로 낸다.
            if not executions:
                _emit(base_filters, "")
            else:
                for ex_id, ex_cfg in executions:
                    filters = {k: list(v) for k, v in base_filters.items()}
                    if ex_cfg is not None:
                        # execution 설정이 해당 항목을 정의하면 그것이 우선한다.
                        for k, v in _plugin_filters(ex_cfg).items():
                            if v:
                                filters[k] = v
                    _emit(filters, "" if len(executions) == 1 and ex_id == "default" else ex_id)

    for child in root:
        if _strip_ns(child.tag) == "build":
            for gc in child:
                if _strip_ns(gc.tag) == "plugins":
                    _scan_plugins(gc, None)
        elif _strip_ns(child.tag) == "profiles":
            for profile in gc_iter(child, "profile"):
                pid = ""
                build_node = None
                for pc in profile:
                    if _strip_ns(pc.tag) == "id":
                        pid = (pc.text or "").strip()
                    elif _strip_ns(pc.tag) == "build":
                        build_node = pc
                if build_node is not None:
                    for bc in build_node:
                        if _strip_ns(bc.tag) == "plugins":
                            _scan_plugins(bc, pid or "unnamed")

    # surefire/failsafe 플러그인 선언이 아예 없으면 기본 test 태스크를 가정
    if not any(t["kind"] == "surefire" for t in tasks):
        tasks.insert(0, {
            "name": "test", "kind": "surefire", "profile": None, "source": path.name,
            "include_tags": [], "exclude_tags": [],
            "include_patterns": [], "exclude_patterns": [],
        })
    return tasks


def gc_iter(node, name):
    for child in node:
        if _strip_ns(child.tag) == name:
            yield child


def parse_build(project_root: Path) -> dict:
    tasks = []
    system = "unknown"
    warnings = []
    for fname in ("build.gradle", "build.gradle.kts"):
        f = project_root / fname
        if f.exists():
            system = "gradle"
            tasks.extend(parse_gradle_build(f))
    if system == "gradle" and not any(t["name"] == "test" for t in tasks):
        tasks.insert(0, {
            "name": "test", "kind": "gradle-test", "profile": None, "source": "default",
            "include_tags": [], "exclude_tags": [],
            "include_patterns": [], "exclude_patterns": [],
        })
    pom = project_root / "pom.xml"
    if pom.exists():
        maven_tasks = parse_maven_build(pom)
        if system == "unknown":
            system = "maven"
        elif system == "gradle":
            system = "gradle+maven"
        tasks.extend(maven_tasks)
    if not tasks:
        warnings.append("빌드 파일(build.gradle / pom.xml)을 찾지 못해 선택 여부를 예측할 수 없다.")
    systems = [s for s in ("gradle", "maven") if s in system]
    # Gradle 의 'test' 와 Maven surefire 의 'test' 처럼 이름이 겹칠 수 있으므로
    # 빌드 시스템을 접두사로 붙인 고유 id 를 부여한다(선택 결과 키로 사용).
    for t in tasks:
        prefix = "gradle" if t["kind"] == "gradle-test" else "maven"
        t["id"] = "%s:%s" % (prefix, t["name"])
    return {"system": system, "systems": systems, "tasks": tasks, "warnings": warnings}


# ---------------------------------------------------------------------------
# 패턴 매칭 (Ant 스타일)
# ---------------------------------------------------------------------------

def ant_to_regex(pattern: str) -> re.Pattern:
    pattern = pattern.strip()
    for suffix in (".java", ".class", ".groovy", ".kt"):
        if pattern.endswith(suffix):
            pattern = pattern[: -len(suffix)]
            break
    out = []
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if pattern.startswith("**/", i):
            out.append(r"(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(r".*")
            i += 2
        elif ch == "*":
            out.append(r"[^/]*")
            i += 1
        elif ch == "?":
            out.append(r".")
            i += 1
        elif ch == ".":
            out.append(r"[./]")  # 패키지 구분자를 경로 구분자와 호환 처리
            i += 1
        else:
            out.append(re.escape(ch))
            i += 1
    return re.compile("^" + "".join(out) + "$")


def _strip_source_suffix(path: str) -> str:
    for suffix in (".java", ".class", ".groovy", ".kt"):
        if path.endswith(suffix):
            return path[: -len(suffix)]
    return path


def pattern_matches(pattern: str, rel_path: str, class_name: str, fqn: str,
                    root_rel: str = "") -> bool:
    """Ant 글롭이 이 클래스를 가리키는지 검사.

    Surefire/Failsafe/Gradle 은 패턴을 **테스트 소스 루트 기준**으로 평가하므로
    루트 상대 경로(`com/example/FooIT.java`)를 반드시 후보에 포함해야 한다.
    프로젝트 루트 상대 경로만 보면 `com/example/**/*IT.java` 같은 패키지 한정 패턴이
    `src/test/java/` 접두사 때문에 절대 매칭되지 않아 전부 '선택 안 됨'으로 뒤집힌다.
    """
    rx = ant_to_regex(pattern)
    candidates = [rel_path, class_name, fqn, _strip_source_suffix(rel_path)]
    if root_rel:
        candidates.append(root_rel)
        candidates.append(_strip_source_suffix(root_rel))
    return any(rx.match(c) for c in candidates if c)


def default_includes_for(kind: str) -> list:
    if kind == "surefire":
        return SUREFIRE_DEFAULT_INCLUDES
    if kind == "failsafe":
        return FAILSAFE_DEFAULT_INCLUDES
    return []


def predict_selection(task: dict, class_name: str, rel_path: str, fqn: str, tags: list,
                      root_rel: str = "", is_abstract: bool = False):
    """해당 태스크가 이 클래스를 선택하는지 예측. Returns (selected, reason)."""
    if is_abstract:
        # Surefire/Gradle 은 태그·네이밍과 무관하게 abstract 클래스를 테스트 탐색에서 제외한다.
        return False, "abstract 클래스 — 빌드 도구가 직접 실행하지 않음(하위 클래스로만 실행)"
    tagset = set(tags)
    if task["include_tags"] and not (tagset & set(task["include_tags"])):
        return False, "includeTags %s 중 어느 것도 없음" % task["include_tags"]
    overlap = tagset & set(task["exclude_tags"])
    if overlap:
        return False, "excludeTags %s 에 해당" % sorted(overlap)
    includes = task["include_patterns"] or default_includes_for(task["kind"])
    if includes and not any(pattern_matches(p, rel_path, class_name, fqn, root_rel) for p in includes):
        return False, "include 패턴 %s 에 매칭되지 않음" % includes
    for p in task["exclude_patterns"]:
        if pattern_matches(p, rel_path, class_name, fqn, root_rel):
            return False, "exclude 패턴 '%s' 에 매칭" % p
    return True, "선택됨"


# ---------------------------------------------------------------------------
# 클래스 수집
# ---------------------------------------------------------------------------

def find_test_roots(project_root: Path, explicit: list, layout=None) -> list:
    if explicit:
        return [project_root / r for r in explicit if (project_root / r).is_dir()]
    if layout is None:
        return [project_root / r for r in DEFAULT_TEST_ROOTS if (project_root / r).is_dir()]
    found, seen = [], set()           # 4d: 모듈의 test_source_root 가 먼저, 그다음 모듈 루트 기준 표준 위치
    for module in layout.modules:
        base = module.root(layout.root)
        for relative in [module.test_source_root] + DEFAULT_TEST_ROOTS:
            candidate = base / relative
            if candidate.is_dir() and candidate not in seen:
                seen.add(candidate)
                found.append(candidate)
    return found


def _main_roots(project_root: Path, layout=None) -> list:
    """프로덕션 소스 루트 목록 — 레이아웃이 없으면 [src/main/java] 하나 (지금 동작)."""
    if layout is None:
        return [project_root / "src" / "main" / "java"]
    return [module.root(layout.root) / relative for module in layout.modules for relative in module.source_roots]


def _main_chain_package(project_root: Path, layout=None) -> str:
    """소스 루트 아래에서 단일 체인으로 이어지는 최상위 패키지."""
    for main_root in _main_roots(project_root, layout):
        chain = _chain_package_under(main_root)
        if chain:
            return chain
    return ""


def _chain_package_under(main_root: Path) -> str:
    if not main_root.is_dir():
        return ""
    parts = []
    current = main_root
    while True:
        subdirs = [d for d in sorted(current.iterdir()) if d.is_dir() and not d.name.startswith(".")]
        has_java = any(f.suffix == ".java" for f in current.iterdir() if f.is_file())
        if len(subdirs) == 1 and not has_java:
            parts.append(subdirs[0].name)
            current = subdirs[0]
            continue
        break
    return ".".join(parts)


def detect_base_package(project_root: Path, test_packages: list, layout=None) -> str:
    """프로덕션 내부 패키지 접두사를 추정한다.

    테스트 클래스 패키지들의 최장 공통 접두사를 우선 사용한다(예: petclinic 의
    org.springframework.samples.petclinic). 그 패키지가 소스 루트(기본 src/main/java)에 실재할 때만
    채택하고, 아니면 소스 루트의 단일 체인으로 폴백한다.
    """
    packages = [p for p in test_packages if p]
    if packages:
        for main_root in _main_roots(project_root, layout):
            if not main_root.is_dir():
                continue
            split = [p.split(".") for p in packages]
            common = []
            for parts in zip(*split):
                if len(set(parts)) == 1:
                    common.append(parts[0])
                else:
                    break
            while len(common) >= 2:
                candidate = main_root.joinpath(*common)
                if candidate.is_dir():
                    return ".".join(common)
                common.pop()
    return _main_chain_package(project_root, layout)


def _class_visibility(source: str, class_name: str) -> str:
    m = re.search(
        r"(?m)^[ \t]*((?:public|protected|private)\s+)?(?:(?:abstract|final|static|sealed|non-sealed)\s+)*"
        r"(?:class|interface|enum|record)\s+" + re.escape(class_name) + r"\b",
        source)
    if not m:
        return "unknown"
    mod = (m.group(1) or "").strip()
    return mod if mod else "package-private"


def _tags_from_annotations(annotations: list) -> list:
    tags = []
    for ann in annotations:
        for m in re.finditer(r'@Tag\s*\(\s*"([^"]+)"', ann):
            tags.append(m.group(1))
    return tags


def _extensions_from_annotations(annotations: list) -> list:
    exts = []
    for ann in annotations:
        for m in re.finditer(r"@ExtendWith\s*\(([^)]*)\)", ann):
            for cm in re.finditer(r"(\w+)\.class", m.group(1)):
                exts.append(cm.group(1))
    return exts


def _display_name(annotations: list):
    for ann in annotations:
        m = re.search(r'@DisplayName\s*\(\s*"(.*)"\s*\)\s*$', ann, re.S)
        if m:
            return _unescape_java_string(m.group(1))
    return None


def collect_classes(test_roots: list, project_root: Path, parser: JavaParser):
    """테스트 루트의 모든 .java 파일을 파싱해 원시 레코드로 만든다."""
    records = []
    for root in test_roots:
        for java_file in sorted(root.rglob("*.java")):
            try:
                jc = parser.parse_file(java_file)
            except Exception as exc:  # noqa: BLE001 - 파싱 실패는 경고로 계속 진행
                records.append({"parse_error": "%s: %s" % (java_file.name, exc),
                                "path": str(java_file.relative_to(project_root))})
                continue
            if not jc or not jc.name:
                continue
            source = jc.source_code or java_file.read_text(encoding="utf-8", errors="replace")
            records.append({
                "java_class": jc,
                "source": source,
                "path": str(java_file.relative_to(project_root)),
                # 빌드 필터는 테스트 소스 루트 기준으로 평가되므로 함께 보관한다.
                "root_rel": str(java_file.relative_to(root)),
            })
    return records


def build_asset_model(records: list, project_root: Path, base_package: str):
    by_name = {}
    for rec in records:
        if "java_class" not in rec:
            continue
        by_name.setdefault(rec["java_class"].name, []).append(rec)

    by_fqn = {}
    for rec in records:
        jc = rec.get("java_class")
        if jc is None:
            continue
        by_fqn["%s.%s" % (jc.package, jc.name) if jc.package else jc.name] = rec

    def _resolve_super(rec):
        """`extends` 의 단순명을 **FQN 기준**으로 해석한다.

        단순 클래스명으로 색인하면 서로 다른 패키지의 동명 베이스가 서로를 덮어써,
        엉뚱한 태그·상수·계보가 유입되고 선택 여부와 커버리지가 오염된다.
        해석 순서: (1) 명시적 import, (2) 같은 패키지, (3) 전역에서 유일할 때만.
        """
        jc = rec["java_class"]
        simple = (jc.extends or "").split("<")[0].strip()
        if not simple:
            return None, ""
        for imp in jc.imports:
            if imp.rsplit(".", 1)[-1] == simple and imp in by_fqn:
                return by_fqn[imp], imp
        same_pkg = "%s.%s" % (jc.package, simple) if jc.package else simple
        if same_pkg in by_fqn:
            return by_fqn[same_pkg], same_pkg
        candidates = by_name.get(simple, [])
        if len(candidates) == 1:
            c = candidates[0].get("java_class")
            fq = "%s.%s" % (c.package, c.name) if c.package else c.name
            return candidates[0], fq
        # 동명이 여러 개면 임의로 고르지 않는다 (오염 방지).
        return None, simple

    extended_fqns = set()
    for rec in records:
        if "java_class" not in rec:
            continue
        parent_rec, parent_fqn = _resolve_super(rec)
        rec["_super_rec"] = parent_rec
        rec["_super_fqn"] = parent_fqn
        if parent_rec is not None:
            extended_fqns.add(parent_fqn)

    def _own_tags(rec) -> list:
        jc = rec["java_class"]
        tags = _tags_from_annotations(jc.annotations)
        # tree-sitter 가 어노테이션을 못 잡는 경우를 대비한 소스 헤더 보조 탐색.
        # `class` 와 클래스명 사이의 공백은 여러 개이거나 개행일 수 있으므로 정규식으로 찾는다
        # (문자열 split 은 그 경우 실패해 소스 전체를 헤더로 오인한다).
        decl = re.search(r"\b(?:class|interface|enum|record)\s+" + re.escape(jc.name) + r"\b",
                         rec["source"])
        if decl:
            header = rec["source"][max(0, decl.start() - 600):decl.start()]
            tags.extend(re.findall(r'@Tag\s*\(\s*"([^"]+)"', header))
        return sorted(set(tags))

    def _effective_tags(rec):
        """superclass 체인을 따라 클래스 레벨 @Tag 를 합집합으로 계산."""
        tags, sources = [], {}
        seen = set()
        cursor = rec
        while cursor is not None:
            jc = cursor["java_class"]
            key = "%s.%s" % (jc.package, jc.name)
            if key in seen:
                break
            seen.add(key)
            for tag in _own_tags(cursor):
                if tag not in sources:
                    sources[tag] = jc.name
                    tags.append(tag)
            cursor = cursor.get("_super_rec")
        return sorted(set(tags)), sources

    def _super_chain(rec) -> list:
        """조상 FQN 목록(가까운 순). 해석 실패 시 단순명으로 한 단계만 기록."""
        chain = []
        cursor = rec
        seen = set()
        while cursor is not None:
            parent_fqn = cursor.get("_super_fqn") or ""
            if not parent_fqn or parent_fqn in seen:
                break
            seen.add(parent_fqn)
            chain.append(parent_fqn)
            cursor = cursor.get("_super_rec")
        return chain

    def _constants_with_inheritance(rec) -> dict:
        merged = {}
        cursor = rec
        seen = set()
        while cursor is not None:
            jc = cursor["java_class"]
            key = "%s.%s" % (jc.package, jc.name)
            if key in seen:
                break
            seen.add(key)
            for k, v in collect_string_constants(cursor["source"]).items():
                merged.setdefault(k, v)
            cursor = cursor.get("_super_rec")
        return merged

    def _black_box_violations(rec) -> list:
        violations = []
        source = rec["source"]
        for kw in BLACK_BOX_VIOLATION_KEYWORDS:
            if kw in source:
                violations.append(kw)
        if base_package:
            for imp in rec["java_class"].imports:
                # 테스트 소스에 존재하는 클래스(= 스캔 대상)는 내부 프로덕션 import 가 아니다.
                if imp.startswith(base_package + ".") and imp not in by_fqn:
                    violations.append("internal import: %s" % imp)
        return sorted(set(violations))

    test_classes = []
    support_classes = []
    endpoint_coverage = {}
    warnings = []

    for rec in records:
        if "java_class" not in rec:
            warnings.append("파싱 실패: %s" % rec.get("parse_error"))
            continue
        jc = rec["java_class"]
        rel_path = rec["path"]
        fqn = "%s.%s" % (jc.package, jc.name) if jc.package else jc.name
        eff_tags, tag_sources = _effective_tags(rec)
        constants = _constants_with_inheritance(rec)

        test_methods = [m for m in jc.methods
                        if any(a.split("(")[0].strip() in TEST_METHOD_ANNOTATIONS for a in m.annotations)]

        is_support = (
            jc.is_abstract
            or fqn in extended_fqns
            or (not test_methods and re.search(r"(Support|Base|Fixture|Helper|Extension)$", jc.name))
            or (not test_methods and jc.name.startswith("Abstract"))
        )

        if is_support:
            reusable = []
            for m in jc.methods:
                if "private" in m.modifiers:
                    continue
                if any(a.split("(")[0].strip() in TEST_METHOD_ANNOTATIONS for a in m.annotations):
                    continue
                mods = [x for x in m.modifiers if x in ("public", "protected", "static", "final", "abstract")]
                reusable.append({
                    "name": m.name,
                    "return_type": m.return_type,
                    "parameters": m.parameters,
                    "modifiers": mods,
                })
            violations = _black_box_violations(rec)
            support_classes.append({
                "name": jc.name,
                "fqn": fqn,
                "path": rel_path,
                "package": jc.package,
                "visibility": _class_visibility(rec["source"], jc.name),
                "is_abstract": jc.is_abstract,
                "tags": eff_tags,
                "extensions": _extensions_from_annotations(jc.annotations),
                "reusable_members": reusable,
                "black_box_safe": not violations,
                "black_box_violations": violations,
                "subclass_count": 0,
            })

        if not test_methods:
            continue

        methods_out = []
        method_tags = set()
        for m in test_methods:
            method_tags.update(_tags_from_annotations(m.annotations))
            body_src = m.body or ""
            endpoints = extract_endpoints(body_src, constants)
            matchers = extract_status_matchers(body_src)
            # 상태코드는 위치로 각 엔드포인트에 귀속시킨다(전역 교차곱 금지).
            attribute_statuses(endpoints, matchers)
            statuses, certain = extract_expected_status(body_src)
            display = _display_name(m.annotations)
            tokens = intent_tokens(m.name, display)

            signatures = []
            for ep in endpoints:
                qs = ("?" + ",".join(ep["query_keys"])) if ep["query_keys"] else ""
                if ep["expected_status"]:
                    for st in ep["expected_status"]:
                        signatures.append("%s %s%s#%d" % (ep["http_method"], ep["path"], qs, st))
                else:
                    signatures.append("%s %s%s#?" % (ep["http_method"], ep["path"], qs))
            klass = scenario_class_for(statuses[0]) if statuses else "unknown"
            methods_out.append({
                "name": m.name,
                "display_name": display,
                "intent_tokens": tokens,
                "tags": sorted(_tags_from_annotations(m.annotations)),
                "endpoints": endpoints,
                "expected_status": statuses,
                "status_certain": certain and len(statuses) == 1,
                "scenario_class": klass,
                "signatures": signatures,
            })
            for ep in endpoints:
                key = "%s %s" % (ep["http_method"], ep["path"])
                entries = endpoint_coverage.setdefault(key, [])
                for st in (ep["expected_status"] or [None]):
                    entries.append({
                        "class": jc.name,
                        "fqn": fqn,
                        "method": m.name,
                        "status": st,
                        "scenario_class": scenario_class_for(st) if st else "unknown",
                        "certain": bool(ep["status_certain"]),
                        "query_keys": ep["query_keys"],
                        "intent_tokens": tokens,
                    })

        source = rec["source"]
        in_process_markers = [kw for kw in ("@SpringBootTest", "@WebMvcTest", "@DataJpaTest",
                                            "@AutoConfigureMockMvc", "@MockBean", "@Autowired")
                              if kw in source]
        http_style = "unknown"
        if "io.restassured" in source or "RestAssured" in source:
            http_style = "restassured"
        elif "MockMvc" in source:
            http_style = "mockmvc"
        elif "WebTestClient" in source:
            http_style = "webtestclient"
        elif "TestRestTemplate" in source:
            http_style = "testresttemplate"

        test_classes.append({
            "name": jc.name,
            "fqn": fqn,
            "path": rel_path,
            "root_rel": rec.get("root_rel", ""),
            "is_abstract": jc.is_abstract,
            "package": jc.package,
            "extends": (jc.extends or "").split("<")[0].strip() or None,
            "super_chain": _super_chain(rec),
            "declared_tags": _own_tags(rec),
            "effective_tags": eff_tags,
            "all_tags": sorted(set(eff_tags) | method_tags),
            "tag_sources": tag_sources,
            "http_style": http_style,
            "in_process": bool(in_process_markers),
            "in_process_markers": in_process_markers,
            "test_method_count": len(test_methods),
            "methods": methods_out,
        })

    # subclass_count 채우기
    support_by_fqn = {s["fqn"]: s for s in support_classes}
    for tc in test_classes:
        for ancestor_fqn in tc["super_chain"]:
            if ancestor_fqn in support_by_fqn:
                support_by_fqn[ancestor_fqn]["subclass_count"] += 1

    return test_classes, support_classes, endpoint_coverage, warnings


# ---------------------------------------------------------------------------
# 규약 추론 / 선택 예측
# ---------------------------------------------------------------------------

def _suffix_of(class_name: str) -> str:
    for suffix in ("ITCase", "TestCase", "Tests", "IT", "Test", "Spec"):
        if class_name.endswith(suffix):
            return suffix
    return ""


def _most_common(values: list):
    counts = {}
    for v in values:
        if v:
            counts[v] = counts.get(v, 0) + 1
    if not counts:
        return None
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]


_INTEGRATION_NAME_HINTS = ("blackbox", "black-box", "black_box", "e2e", "integration", "acceptance")


def _name_tokens(text: str) -> set:
    """camelCase / snake / kebab 를 소문자 토큰 집합으로 분해."""
    tokens = set()
    for chunk in re.split(r"[^A-Za-z0-9]+", text or ""):
        for part in re.findall(r"[A-Z]+(?![a-z])|[A-Z][a-z0-9]*|[a-z0-9]+", chunk):
            tokens.add(part.lower())
    return tokens


def _task_is_integration_hint(task: dict) -> bool:
    """태스크 이름/태그가 통합·블랙박스 계열을 가리키는가.

    'it' 는 부분문자열로 보면 'unitTest' 같은 단위테스트 태스크까지 걸린다.
    따라서 'it' 는 **토큰 일치**로만 인정하고, 나머지 긴 힌트만 부분문자열로 본다.
    """
    haystack = (task["name"] + " " + " ".join(task.get("include_tags") or [])).lower()
    if any(k in haystack for k in _INTEGRATION_NAME_HINTS):
        return True
    tokens = _name_tokens(task["name"]) | {t.lower() for t in (task.get("include_tags") or [])}
    return bool(tokens & {"it", "api"})


def _blackbox_convention(chosen, members, suffixes, test_classes, build, evidence) -> dict:
    return {
        "task": chosen["name"],
        "task_id": chosen["id"],
        "equivalent_tasks": [t["id"] for t in build["tasks"]
                             if t["id"] != chosen["id"]
                             and set(t["include_tags"]) == set(chosen["include_tags"])
                             and t["include_tags"]],
        "required_tags": chosen["include_tags"],
        "recommended_class_suffix": (_most_common([_suffix_of(tc["name"]) for tc in members])
                                     or _most_common(list(suffixes.keys()))),
        "recommended_package": (_most_common([tc["package"] for tc in members])
                                or _most_common([tc["package"] for tc in test_classes])),
        "member_classes": sorted(tc["name"] for tc in members),
        "evidence": [evidence],
    }


def infer_conventions(test_classes: list, build: dict) -> dict:
    suffixes = {}
    tags = {}
    for tc in test_classes:
        s = _suffix_of(tc["name"])
        if s:
            suffixes[s] = suffixes.get(s, 0) + 1
        for t in tc["all_tags"]:
            tags[t] = tags.get(t, 0) + 1

    blackbox = None
    tagged_tasks = [t for t in build["tasks"] if t["include_tags"]]
    if tagged_tasks:
        chosen = sorted(tagged_tasks,
                        key=lambda t: (-int(_task_is_integration_hint(t)),
                                       -sum(tags.get(x, 0) for x in t["include_tags"]),
                                       t["id"]))[0]
        members = [tc for tc in test_classes if set(tc["all_tags"]) & set(chosen["include_tags"])]
        blackbox = _blackbox_convention(
            chosen, members, suffixes, test_classes, build,
            "%s: %s includeTags %s" % (chosen["source"], chosen["name"], chosen["include_tags"]))
    else:
        # 태그를 안 쓰고 include 패턴이나 전용 소스셋으로만 구성한 통합테스트 태스크도
        # 규약 후보다. 이걸 놓치면 conventions.blackbox 가 null 이 되어 Step 5-B/6-0
        # 검증이 통째로 생략된다 — 공허한 green 을 막을 마지막 장치가 사라진다.
        dedicated = [t for t in build["tasks"]
                     if t["kind"] == "gradle-test" and t["name"] != "test"
                     and (t["include_patterns"] or _task_is_integration_hint(t))]
        failsafe = [t for t in build["tasks"] if t["kind"] == "failsafe"]
        if dedicated:
            chosen = sorted(dedicated,
                            key=lambda t: (-int(_task_is_integration_hint(t)), t["id"]))[0]
            members = [tc for tc in test_classes
                       if any(pattern_matches(p, tc["path"], tc["name"], tc["fqn"],
                                              tc.get("root_rel", ""))
                              for p in chosen["include_patterns"])] if chosen["include_patterns"] else []
            blackbox = _blackbox_convention(
                chosen, members, suffixes, test_classes, build,
                "%s: 전용 Test 태스크 '%s' (include=%s, 태그 없음)"
                % (chosen["source"], chosen["name"], chosen["include_patterns"]))
        elif failsafe:
            chosen = sorted(failsafe, key=lambda t: t["id"])[0]
            blackbox = _blackbox_convention(
                chosen, [], suffixes, test_classes, build,
                "%s: maven-failsafe-plugin 선언" % chosen["source"])
            blackbox["recommended_class_suffix"] = "IT"

    return {
        "class_suffixes": suffixes,
        "tags": tags,
        "blackbox": blackbox,
    }


def apply_selection(test_classes: list, build: dict, conventions: dict) -> list:
    warnings = []
    bb = conventions.get("blackbox")
    for tc in test_classes:
        selected, not_selected, reasons = [], [], {}
        for task in build["tasks"]:
            ok, reason = predict_selection(task, tc["name"], tc["path"], tc["fqn"], tc["all_tags"],
                                           tc.get("root_rel", ""), tc.get("is_abstract", False))
            (selected if ok else not_selected).append(task["id"])
            reasons[task["id"]] = reason
        tc["selected_by"] = selected
        tc["not_selected_by"] = not_selected
        tc["selection_reasons"] = reasons

        if tc.get("is_abstract"):
            # abstract 베이스는 하위 클래스를 통해서만 실행된다. 경고 대상이 아니다.
            continue
        if build["tasks"] and not selected:
            warnings.append("%s: 어떤 빌드 태스크에서도 선택되지 않음 — 실행되지 않는 테스트" % tc["name"])
        if bb and bb["task_id"] in not_selected and _looks_black_box(tc):
            missing = sorted(set(bb["required_tags"]) - set(tc["all_tags"]))
            detail = ("%s 태그 없음" % missing) if missing else reasons.get(bb["task_id"], "")
            warnings.append(
                "%s: 블랙박스 테스트로 보이지만 %s — '%s' 태스크에서 선택되지 않음(공허한 green 위험)"
                % (tc["name"], detail, bb["task"]))
    return warnings


def _looks_black_box(tc: dict) -> bool:
    """out-of-process 블랙박스 테스트로 보이는가.

    @SpringBootTest 계열로 컨텍스트를 띄우는 in-process 통합 테스트는 제외한다 —
    그것들은 애초에 블랙박스 태그 규약의 대상이 아니다.
    """
    if tc.get("in_process"):
        return False
    haystack = "%s %s %s" % (tc["name"], tc["package"], tc.get("extends") or "")
    if re.search(r"black[_-]?box", haystack, re.I):
        return True
    if tc["http_style"] in ("restassured", "webtestclient", "testresttemplate"):
        return bool(tc["methods"])
    return False


# ---------------------------------------------------------------------------
# 엔드포인트 질의
# ---------------------------------------------------------------------------

def parse_endpoint_arg(value: str) -> tuple:
    value = value.strip()
    parts = value.split(None, 1)
    if len(parts) == 2 and parts[0].upper() in [v.upper() for v in HTTP_VERBS]:
        return parts[0].upper(), canonical_path(parts[1])
    return None, canonical_path(value)


_ENTRY_RE = re.compile(r"^(batch|runner|scheduled|resident|quartz|listener|dbjob|executor|cron)\s+(\S+)$")
_ENTRY_FORMS = ('"batch <jobName>" | "runner <ClassName>" | "scheduled <FQN#method>" | "resident <FQN#method>" | "quartz <group.name>" | '
                '"quartz <SCHED_NAME>/<group>.<name>" | "listener <FQN#method>" | "dbjob <lib>:<id>" | "executor <FQN>#<method>@<k>" | '
                '"cron <main FQN>#<method>@<k>"')
_INSPECT_FLAG = {"cron": "cron-main"}      # 선택자 kind → inspect-batch 옵션 (그 밖은 같은 이름)


def _stored_map(kind: str, name: str, batch_map_dir) -> dict:
    """4b·4c 선택자의 batch-map — 테스트 클래스 접두는 저장 pascal_name 을 그대로 쓴다(spec §11.1 재조합 금지). 없으면 ValueError."""
    found = find_batch_map(batch_map_dir, name) if batch_map_dir is not None else None
    if not found or not found[1].get("pascal_name"):
        raise ValueError('batch-map 을 찾을 수 없습니다: %s %s (먼저 inspect-batch --%s "%s" 를 실행하세요 — 테스트 클래스명은 batch-map 의 pascal_name 을 씁니다)'
                         % (kind, name, _INSPECT_FLAG.get(kind, kind), name))
    return found[1]


def _stored_pascal(kind: str, name: str, batch_map_dir) -> str:
    return _stored_map(kind, name, batch_map_dir)["pascal_name"]


def build_entry_query(entry_arg: str, records: list, conventions: dict, batch_map_dir=None) -> dict:
    """배치 진입점(batch <jobName> | runner <ClassName>) 질의 — BatchLauncher.launch 를 쓰는 기존 테스트를 찾는다.

    2차: scheduled <FQN#method> | quartz <group.name> 은 테스트 클래스명(<Class><Method>ScheduledBlackBoxTest /
    <Group><Name>QuartzBlackBoxTest)의 단어 경계 일치로 판정한다 — 메서드명 단독 일치는 오탐이라 쓰지 않는다.
    4b: executor <FQN>#<method>@<k> | quartz <SCHED_NAME>/<group>.<name> 은 batch_map_dir 의 저장 pascal_name 으로
    <pascal_name>ScheduledBlackBoxTest 를 찾는다(batch-map 이 없으면 ValueError).
    4c: cron <main FQN>#<method>@<k> 는 저장 pascal_name 에 상주형 ScheduledBlackBoxTest·1회 실행형 BatchBlackBoxTest 를 붙인다.
    """
    m = _ENTRY_RE.match(entry_arg.strip())
    if not m:
        raise ValueError("--entry 형식: " + _ENTRY_FORMS)
    kind, name = m.group(1), m.group(2)
    class_name_match = kind in ("scheduled", "resident", "quartz", "listener", "dbjob", "executor", "cron")
    batch_class = None
    if kind == "cron":                   # 4c F9: 저장 pascal_name + 상주형 ScheduledBlackBoxTest / 1회 실행형 BatchBlackBoxTest
        if not CRON_SELECTOR_RE.match(name):
            raise ValueError(CRON_SELECTOR_ERROR)
        bm = _stored_map(kind, name, batch_map_dir)
        suffix = "BatchBlackBoxTest" if bm.get("lifecycle") == "terminating" else "ScheduledBlackBoxTest"
        patterns = [re.compile(r"\b%s%s\b" % (re.escape(bm["pascal_name"]), suffix))]
    elif kind == "executor" or (kind == "quartz" and "/" in name):     # 4b: 저장 pascal_name
        rx = EXECUTOR_SELECTOR_RE if kind == "executor" else QUARTZ_SCHED_SELECTOR_RE
        if not rx.match(name):
            raise ValueError('--entry 형식: "executor <FQN>#<method>@<k>" | "quartz <SCHED_NAME>/<group>.<name>" '
                             '(예: executor com.example.jx.Main#main@3, quartz schedA/report.dailyReport)')
        patterns = [re.compile(r"\b%sScheduledBlackBoxTest\b" % re.escape(_stored_pascal(kind, name, batch_map_dir)))]
    elif kind in ("scheduled", "resident", "listener"):    # "scheduled|listener com.example.X#method"
        if "#" not in name:
            raise ValueError('--entry 형식: "%s <FQN#method>" (예: %s com.example.SettleScheduler#settleDaily)' % (kind, kind))
        cls, method = name.rsplit("#", 1)
        simple = cls.rsplit(".", 1)[-1]
        suffix = "ListenerBlackBoxTest" if kind == "listener" else "ScheduledBlackBoxTest"
        patterns = [re.compile(r"\b%s\b" % re.escape(simple + method[:1].upper() + method[1:] + suffix))]
    elif kind == "dbjob":                # "dbjob <lib>:<id>" → <pascal_name>DbJobBlackBoxTest (inspect-batch 와 같은 dbjob_pascal_name)
        if not re.match(r"^[a-z0-9_]+:[\w.:-]+$", name):
            raise ValueError('--entry 형식: "dbjob <lib>:<id>" (예: dbjob jobrunr:settle-daily)')
        lib, job_id = name.split(":", 1)
        pascal = dbjob_pascal_name(lib, job_id)
        patterns = [re.compile(r"\b%sDbJobBlackBoxTest\b" % re.escape(pascal))]
    elif kind == "quartz":               # "quartz group.name"
        if "." not in name:
            raise ValueError('--entry 형식: "quartz <group.name>" (예: quartz settle.nightly)')
        group, jname = name.split(".", 1)
        patterns = [re.compile(r"\b%s%sQuartzBlackBoxTest\b" % (group[:1].upper() + group[1:], jname[:1].upper() + jname[1:]))]
    elif kind == "batch":                # Job 이름 뒤에 식별자 문자가 이어지면 다른 Job (settle ≠ settlementJob)
        patterns = [re.compile(r'spring\.batch\.job\.name=%s(?![\w.-])' % re.escape(name))]
        # 4a F2: 테스트에 --spring.batch.job.name 이 없으므로 클래스명 <Name>BatchBlackBoxTest 도 인정한다 (#19)
        batch_class = re.compile(r"\b%sBatchBlackBoxTest\b" % re.escape(name[:1].upper() + name[1:]))
    else:                                # Runner 는 단어 경계 일치 (Purge ≠ PurgeRunner). FQN 이면 FQN 과 단순 이름 둘 다
        names = [name] + ([name.rsplit(".", 1)[1]] if "." in name else [])
        patterns = [re.compile(r'\b%s\b' % re.escape(n)) for n in names]
    existing = []
    for rec in records:
        src = rec.get("source") or ""
        if class_name_match:             # 스케줄/Quartz: 테스트 클래스명 경계 일치
            if not any(p.search(rec["java_class"].name) for p in patterns):
                continue
        elif "BatchLauncher.launch(" not in src:
            continue
        if class_name_match or any(p.search(src) for p in patterns) or (batch_class is not None and batch_class.search(rec["java_class"].name)):
            existing.append({"class": rec["java_class"].name, "path": rec["path"], "entry": entry_arg.strip(),
                             "signatures": sorted(set(re.findall(r'"(--?[\w.]+=[^"]*)"', src)))})
    bb = conventions.get("blackbox")
    return {"requested": entry_arg, "canonical": "%s %s" % (kind, name), "existing": existing,
            "covered_signatures": sorted({s for e in existing for s in e["signatures"]}),
            "support_class_recommendation": None, "support_class_note": None,
            "convention_requirement": ({"tags": bb["required_tags"], "class_suffix": bb["recommended_class_suffix"],
                                        "package": bb["recommended_package"], "verify_task": bb["task"]} if bb else None),
            "verdict": "existing_coverage_found" if existing else "no_existing_coverage"}


def build_query(endpoint_arg: str, endpoint_coverage: dict, support_classes: list,
                conventions: dict) -> dict:
    verb, path = parse_endpoint_arg(endpoint_arg)
    existing = []
    for key, entries in endpoint_coverage.items():
        key_verb, key_path = key.split(" ", 1)
        if key_path != path:
            continue
        if verb and key_verb != verb:
            continue
        for e in entries:
            item = dict(e)
            item["endpoint"] = key
            existing.append(item)

    signatures = []
    for e in existing:
        qs = ("?" + ",".join(e.get("query_keys") or [])) if e.get("query_keys") else ""
        signatures.append("%s%s#%s" % (e["endpoint"], qs, e["status"] if e["status"] else "?"))

    bb = conventions.get("blackbox")
    recommendation = None
    recommendation_note = None
    candidates = [s for s in support_classes if s["black_box_safe"] and s["subclass_count"] > 0]
    if bb and bb.get("required_tags"):
        # 블랙박스 태그 규약이 있으면 그 태그를 가진 지원 클래스만 후보다.
        # 맞는 후보가 없는데도 '하위 클래스가 가장 많은 아무 지원 클래스'를 추천하면
        # 일반 단위테스트 베이스를 상속하게 만들어 컴파일 실패나 잘못된 서버/인증 설정을 낳는다.
        tagged = [s for s in candidates if set(s["tags"]) & set(bb["required_tags"])]
        if not tagged:
            recommendation_note = (
                "재사용 가능한 지원 클래스 없음 — '%s' 태그를 가진 black-box 안전 베이스가 없다. "
                "자체 하네스를 생성하라." % ", ".join(bb["required_tags"]))
        candidates = tagged
    if candidates:
        best = sorted(candidates, key=lambda s: (-s["subclass_count"], s["fqn"]))[0]
        recommendation = {
            "fqn": best["fqn"],
            "name": best["name"],
            "package": best["package"],
            "visibility": best["visibility"],
            "reusable_members": [m["name"] for m in best["reusable_members"]],
            "note": ("visibility 가 package-private 이므로 생성 클래스를 같은 패키지에 두어야 상속할 수 있다. "
                     "같은 패키지에 두면 import 문이 필요 없어 '내부 클래스 import 금지' 규칙과도 충돌하지 않는다."
                     if best["visibility"] == "package-private" else
                     "생성 클래스를 같은 패키지(%s)에 두어 import 없이 상속한다." % best["package"]),
        }

    return {
        "requested": endpoint_arg,
        "canonical": ("%s %s" % (verb, path)) if verb else path,
        "existing": existing,
        "covered_signatures": sorted(set(signatures)),
        "covered_scenario_classes": sorted({e["scenario_class"] for e in existing}),
        "support_class_recommendation": recommendation,
        "support_class_note": recommendation_note,
        "convention_requirement": ({
            "tags": bb["required_tags"],
            "class_suffix": bb["recommended_class_suffix"],
            "package": bb["recommended_package"],
            "verify_task": bb["task"],
        } if bb else None),
        "verdict": "existing_coverage_found" if existing else "no_existing_coverage",
    }


# ---------------------------------------------------------------------------
# 중복 판정 (3단)
# ---------------------------------------------------------------------------

def check_duplicates(planned_cases: list, endpoint_coverage: dict) -> dict:
    """계획 케이스 목록을 기존 커버리지와 대조해 duplicate / partial / new 로 판정.

    설계 문서 §4.2 의 3단 판정을 코드로 고정한다. 산문 지시로 LLM 에게 맡기면
    "이미 소비된 후보" 같은 상태 추적이 매번 수동이 되고, 판정이 재현되지 않아
    회귀로 고정할 수도 없다.

    입력 케이스 형식:
        {"case_id": str, "http_method": str, "path": str,
         "query_keys": [str]?, "expected_status": int?}

    확신이 없으면 `partial`(생성)로 떨어뜨린다 — 오탐(조용한 커버리지 구멍)이
    미탐(중복 생성)보다 훨씬 비싸기 때문이다.
    """
    consumed = set()  # (fqn, method) — 기존 메서드 1개는 계획 케이스 1개만 소비한다
    results = []

    for case in planned_cases:
        case_id = case.get("case_id") or ""
        verb = (case.get("http_method") or "").upper()
        path = canonical_path(case.get("path") or "")
        qkeys = sorted(case.get("query_keys") or [])
        status = case.get("expected_status")
        key = "%s %s" % (verb, path)

        # 1단계 — 엔드포인트 후보 축소
        candidates = list(endpoint_coverage.get(key, []))
        if not candidates:
            results.append({"case_id": case_id, "endpoint": key, "expected_status": status,
                            "verdict": "new", "reason": "일치하는 엔드포인트 커버리지 없음",
                            "matched": None})
            continue

        # 2단계 — 서명 비교 (쿼리 키 + 상태코드)
        signature_matched = [
            c for c in candidates
            if sorted(c.get("query_keys") or []) == qkeys
            and status is not None and c.get("status") == status
        ]
        if not signature_matched:
            results.append({
                "case_id": case_id, "endpoint": key, "expected_status": status,
                "verdict": "partial",
                "reason": "엔드포인트는 겹치나 서명(쿼리키+상태코드) 일치 없음",
                "matched": None,
                "nearby": sorted({"%s#%s" % (key, c.get("status")) for c in candidates}),
            })
            continue

        # 3단계 — 의도 일치 + 확정성 + 1:1 소비
        tokens = set(intent_tokens(case_id))
        vocab = endpoint_vocabulary(verb, path)
        qualified = []
        for c in signature_matched:
            ref = (c.get("fqn"), c.get("method"))
            if ref in consumed:
                continue
            if not c.get("certain"):
                continue
            if not intent_matches(tokens, set(c.get("intent_tokens") or []), vocab):
                continue
            qualified.append(c)

        if len(qualified) == 1:
            c = qualified[0]
            consumed.add((c.get("fqn"), c.get("method")))
            results.append({
                "case_id": case_id, "endpoint": key, "expected_status": status,
                "verdict": "duplicate",
                "reason": "서명 일치 + 상태코드 확정 + 의도 토큰 일치 후보 정확히 1건",
                "matched": {"fqn": c.get("fqn"), "method": c.get("method")},
                "signature": "%s%s#%s" % (key, ("?" + ",".join(qkeys)) if qkeys else "", status),
            })
        else:
            if not qualified:
                reason = "서명은 일치하나 상태코드 미확정이거나 의도 토큰이 겹치지 않음"
            else:
                reason = "조건을 만족하는 후보가 %d건 — 어느 것과 대응하는지 확정 불가" % len(qualified)
            results.append({
                "case_id": case_id, "endpoint": key, "expected_status": status,
                "verdict": "partial", "reason": reason, "matched": None,
                "nearby": sorted({"%s#%s <- %s" % (key, c.get("status"), c.get("method"))
                                  for c in signature_matched}),
            })

    counts = {"duplicate": 0, "partial": 0, "new": 0}
    for r in results:
        counts[r["verdict"]] += 1
    return {
        "cases": results,
        "counts": counts,
        "skipped_cases": [r for r in results if r["verdict"] == "duplicate"],
        "generate_cases": [r["case_id"] for r in results if r["verdict"] != "duplicate"],
    }


def load_planned_cases(path: Path) -> list:
    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, dict):
        data = data.get("cases") or data.get("test_cases") or []
    if not isinstance(data, list):
        raise ValueError("계획 케이스 파일은 리스트이거나 {'cases': [...]} 형태여야 한다.")
    return data


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def run_scan(args) -> dict:
    project_root = Path(args.path).resolve()
    parser = JavaParser()
    layout = getattr(args, "_layout", None)
    test_roots = find_test_roots(project_root, args.test_root, layout)
    records = collect_classes(test_roots, project_root, parser)
    test_packages = [r["java_class"].package for r in records if "java_class" in r]
    base_package = detect_base_package(project_root, test_packages, layout)
    test_classes, support_classes, endpoint_coverage, warnings = build_asset_model(
        records, project_root, base_package)
    build = parse_build(project_root)
    conventions = infer_conventions(test_classes, build)
    warnings.extend(apply_selection(test_classes, build, conventions))
    warnings.extend(build["warnings"])
    # 환경 경고는 별도 목록으로 분리해 정렬에 묻히지 않게 하고, warnings 맨 앞에도 유지한다.
    environment_warnings = []
    if not TREE_SITTER_AVAILABLE:
        # regex 폴백에서는 메서드 어노테이션/본문을 못 뽑아 결과가 조용히 비어 보인다.
        # 빈 결과를 "기존 테스트 없음"으로 오해하지 않도록 명시적으로 알린다.
        environment_warnings.append(
            "tree-sitter-java 미설치 — regex 폴백으로 동작하여 테스트 메서드·엔드포인트 "
            "추출이 불완전하다. `pip install tree-sitter tree-sitter-java` 후 다시 실행하라.")

    result = {
        "schema_version": SCHEMA_VERSION,
        "project_root": str(project_root),
        "base_package": base_package,
        "test_roots": [str(r.relative_to(project_root)) for r in test_roots],
        "build": {"system": build["system"], "systems": build["systems"],
                  "tasks": build["tasks"], "warnings": build["warnings"]},
        "conventions": conventions,
        "support_classes": support_classes,
        "test_classes": test_classes,
        "endpoint_coverage": endpoint_coverage,
        "environment_warnings": environment_warnings,
        "warnings": environment_warnings + sorted(set(warnings)),
    }
    if args.endpoint:
        result["query"] = build_query(args.endpoint, endpoint_coverage, support_classes, conventions)
    elif args.entry:
        result["query"] = build_entry_query(args.entry, records, conventions,
                                            batch_map_dir=project_root / ".bbtg" / "artifacts" / "batch-map")
    return result


def verify_selection(result: dict, target: str, task_name: str) -> tuple:
    """새로 생성된 클래스가 목표 빌드 태스크에서 선택되는지 확인. Returns (report, exit_code)."""
    conventions = result["conventions"]
    if not task_name:
        bb = conventions.get("blackbox")
        task_name = bb["task_id"] if bb else None
    if not task_name:
        return {"selected": False, "task": None,
                "reason": "검증할 빌드 태스크를 결정할 수 없다 (--task 로 명시하라)."}, 2

    matches = [t for t in result["build"]["tasks"]
               if task_name in (t["id"], t["name"])]
    if not matches:
        return {"selected": False, "task": task_name,
                "reason": "빌드 파일에서 '%s' 태스크를 찾지 못했다." % task_name,
                "available_tasks": [t["id"] for t in result["build"]["tasks"]]}, 2
    if len(matches) > 1:
        return {"selected": False, "task": task_name,
                "reason": "'%s' 가 여러 빌드 시스템에 존재한다. --task 에 id 를 지정하라." % task_name,
                "candidates": [t["id"] for t in matches]}, 2
    task = matches[0]
    task_name = task["id"]

    # FQN / 클래스명 / 파일 경로 / 확장자 포함 파일명 모두 받는다.
    # 확장자를 먼저 떼지 않으면 'OwnerApiBlackBoxIT.java' 에서 rsplit('.') 이
    # 클래스명 대신 'java' 를 뽑아 매칭이 실패한다.
    normalized = _strip_source_suffix(target.replace("\\", "/"))
    simple_key = normalized.rsplit("/", 1)[-1].rsplit(".", 1)[-1]
    exact = [c for c in result["test_classes"]
             if c["fqn"] == normalized or c["path"] == target
             or _strip_source_suffix(c["path"]) == normalized
             or c.get("root_rel") == target]
    matches_cls = exact or [c for c in result["test_classes"] if c["name"] == simple_key]
    if not matches_cls:
        return {"selected": False, "task": task_name,
                "reason": ("테스트 루트 %s 에서 '%s' 를 찾지 못했다. 생성한 파일이 저장됐는지, "
                           "@Test 메서드가 있는지 확인하라." % (result["test_roots"], target))}, 2
    if len(matches_cls) > 1:
        # --task 의 모호성 방어와 동일하게, 조용히 첫 번째를 고르지 않는다.
        return {"selected": False, "task": task_name,
                "reason": "'%s' 와 이름이 같은 클래스가 여러 패키지에 있다. FQN 을 지정하라." % target,
                "candidates": sorted(c["fqn"] for c in matches_cls)}, 2
    tc = matches_cls[0]

    selected = task_name in tc["selected_by"]
    report = {
        "selected": selected,
        "task": task_name,
        "class": tc["fqn"],
        "path": tc["path"],
        "effective_tags": tc["effective_tags"],
        "all_tags": tc["all_tags"],
        "reason": tc["selection_reasons"].get(task_name, ""),
        "task_filters": {
            "include_tags": task["include_tags"], "exclude_tags": task["exclude_tags"],
            "include_patterns": task["include_patterns"], "exclude_patterns": task["exclude_patterns"],
        },
        "selected_by": tc["selected_by"],
        "not_selected_by": tc["not_selected_by"],
    }
    if not selected:
        required = conventions.get("blackbox") or {}
        report["remedy"] = {
            "add_tags": sorted(set(task["include_tags"]) - set(tc["all_tags"])),
            "rename_suffix": required.get("recommended_class_suffix"),
            "move_package": required.get("recommended_package"),
        }
    return report, (0 if selected else 1)


def main():
    ap = argparse.ArgumentParser(
        description="대상 저장소의 기존 테스트 자산(클래스/엔드포인트/지원클래스/태그규약/빌드필터)을 스캔")
    ap.add_argument("--path", required=True, help="프로젝트 루트 경로")
    ap.add_argument("--test-root", action="append", default=[],
                    help="테스트 소스 루트 (반복 지정 가능, 기본: src/test/java 등 자동 탐지)")
    grp = ap.add_mutually_exclusive_group()
    grp.add_argument("--endpoint", help='질의할 엔드포인트 (예: "POST /api/owners")')
    grp.add_argument("--entry", help='질의할 배치 진입점 (예: "batch settlementJob", "runner PurgeRunner", '
                                      '"scheduled com.example.SettleScheduler#settleDaily", "quartz settle.nightly", '
                                      '"listener com.example.order.listener.OrderEventListener#onOrderCreated", '
                                      '"dbjob jobrunr:settle-daily", "executor com.example.jx.Main#main@3", "quartz schedA/report.dailyReport", "cron com.example.cu.ReportMain#settle@2")')
    ap.add_argument("--verify-selection", metavar="CLASS",
                    help="이 클래스(FQN/클래스명/경로)가 빌드 태스크에서 선택되는지 검증 후 exit code 반환")
    ap.add_argument("--task", help="--verify-selection 대상 빌드 태스크 (기본: 추론된 블랙박스 태스크)")
    ap.add_argument("--check-duplicate", metavar="PLAN_JSON",
                    help="계획 케이스 JSON 을 기존 커버리지와 대조해 duplicate/partial/new 판정")
    ap.add_argument("--output", default=".bbtg/artifacts/test-assets",
                    help="산출물 저장 디렉토리 (기본: .bbtg/artifacts/test-assets)")
    ap.add_argument("--no-save", action="store_true", help="산출물 파일을 저장하지 않는다")
    build_cli.add_layout_arg(ap)
    args = ap.parse_args()

    project_root = Path(args.path)
    if not project_root.is_dir():
        print(json.dumps({"error": "Invalid path: %s" % args.path}, ensure_ascii=False))
        return 2

    try:
        args._layout = build_cli.layout_from_args(project_root.resolve(), args)       # 4d R-12·P-11
        result = run_scan(args)
    except ValueError as exc:                       # --entry 형식 오류·batch-map 없음 — 추적 대신 오류 JSON
        print(json.dumps({"error": str(exc)}, ensure_ascii=False))
        return 2

    if args.verify_selection:
        # 캐시된 산출물이 아니라 방금 수행한 스캔 결과를 사용한다.
        # (Step 4 에서 새로 생성된 클래스를 반드시 다시 파싱해야 하므로)
        report, code = verify_selection(result, args.verify_selection, args.task)
        if result["environment_warnings"]:
            report["environment_warnings"] = result["environment_warnings"]
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return code

    if args.check_duplicate:
        plan_path = Path(args.check_duplicate)
        if not plan_path.is_file():
            print(json.dumps({"error": "계획 케이스 파일 없음: %s" % args.check_duplicate},
                             ensure_ascii=False))
            return 2
        try:
            planned = load_planned_cases(plan_path)
        except (ValueError, json.JSONDecodeError) as exc:
            print(json.dumps({"error": "계획 케이스 파일 파싱 실패: %s" % exc}, ensure_ascii=False))
            return 2
        report = check_duplicates(planned, result["endpoint_coverage"])
        if result["environment_warnings"]:
            report["environment_warnings"] = result["environment_warnings"]
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return 0

    if not args.no_save:
        out_dir = Path(args.path) / args.output if not Path(args.output).is_absolute() else Path(args.output)
        out_dir.mkdir(parents=True, exist_ok=True)
        out_file = out_dir / "scan.json"
        out_file.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
        result["_artifact"] = str(out_file)

    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
