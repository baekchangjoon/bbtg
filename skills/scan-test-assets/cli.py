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
    pattern = re.compile(
        r"\b(?:public|protected|private)?\s*(?:static\s+)?final\s+String\s+(\w+)\s*=\s*([^;]+);")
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


def _query_keys(path: str, body: str, call_start: int) -> list:
    """경로의 쿼리스트링 + 주변 queryParam(...) 호출에서 쿼리 키를 수집."""
    keys = set()
    if "?" in path:
        for pair in path.split("?", 1)[1].split("&"):
            if pair:
                keys.add(pair.split("=", 1)[0])
    # 같은 체인에 있는 queryParam("k", ...) / param("k", ...) 를 앞쪽 1500자 범위에서 탐색
    window = body[max(0, call_start - 1500):call_start]
    for m in re.finditer(r"\.(?:queryParam|queryParams|param)\s*\(\s*\"([^\"]+)\"", window):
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
        })
    return endpoints


def extract_expected_status(body: str) -> tuple:
    """메서드 본문에서 기대 HTTP 상태 코드를 추출.

    Returns:
        (sorted_status_list, certain) — certain 은 단일 확정값일 때만 True.
    """
    body = strip_comments(body)
    statuses = []
    certain = True

    def _codes_from(expr: str) -> list:
        found = []
        for token in re.finditer(r"\b(\d{3})\b", expr):
            code = int(token.group(1))
            if 100 <= code <= 599:
                found.append(code)
        for token in re.finditer(r"(?:HttpStatus|Status|SC)\.(?:SC_)?([A-Z_]+)", expr):
            if token.group(1) in HTTP_STATUS_CONSTANTS:
                found.append(HTTP_STATUS_CONSTANTS[token.group(1)])
        return found

    # RestAssured: statusCode(...)
    for m in re.finditer(r"\bstatusCode\s*\(", body):
        args, _ = _read_balanced(body, m.end())
        codes = _codes_from(args)
        if not codes:
            continue
        if len(codes) > 1 or "anyOf" in args or "either" in args or "oneOf" in args:
            certain = False
        statuses.extend(codes)

    # MockMvc: status().isNotFound() / status().is(404)
    for m in re.finditer(r"\bstatus\s*\(\s*\)\s*\.\s*(\w+)\s*\(", body):
        name = m.group(1)
        if name in MOCKMVC_STATUS_NAMES:
            statuses.append(MOCKMVC_STATUS_NAMES[name])
        elif name in ("is", "isEqualTo"):
            args, _ = _read_balanced(body, m.end())
            statuses.extend(_codes_from(args))

    # WebTestClient: expectStatus().isOk()
    for m in re.finditer(r"\bexpectStatus\s*\(\s*\)\s*\.\s*(\w+)\s*\(", body):
        name = m.group(1)
        if name in MOCKMVC_STATUS_NAMES:
            statuses.append(MOCKMVC_STATUS_NAMES[name])

    # assertEquals(404, response.getStatusCode()) 형태
    for m in re.finditer(r"\bassert(?:Equals|That)\s*\(", body):
        args, _ = _read_balanced(body, m.end())
        if "tatus" not in args:
            continue
        statuses.extend(_codes_from(args))

    unique = sorted(set(statuses))
    if len(unique) > 1:
        certain = False
    return unique, certain


_INTENT_STOPWORDS = frozenset({
    "test", "tests", "it", "the", "a", "an", "and", "or", "of", "to", "for", "with", "is",
    "are", "was", "returns", "return", "should", "when", "then", "given", "api", "http",
    "case", "verify", "verifies", "check", "checks", "happypath", "happy", "path",
    "invalidinput", "invalid", "input", "errorpath", "error", "ntc", "vtc", "atc",
})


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


def _parse_test_patterns(block: str) -> tuple:
    """Test 태스크 블록에서 클래스 include/exclude 글롭 패턴만 뽑는다.

    `include` / `exclude` 뒤에는 반드시 단어 경계를 요구한다. 그러지 않으면
    `includeEngines('junit-jupiter')` 같은 JUnit Platform 옵션이 클래스 글롭으로 오인되어,
    어떤 클래스도 매칭되지 않아 전 클래스가 '선택 안 됨'으로 뒤집힌다.
    """
    includes, excludes = [], []
    for line in block.splitlines():
        stripped = line.strip()
        if "Tags" in stripped or "Engines" in stripped:
            continue
        m = re.match(r"^includes?\b\s*[\(=]?\s*(.+)$", stripped)
        if m:
            includes.extend(_quoted_list(m.group(1)))
            continue
        m = re.match(r"^excludes?\b\s*[\(=]?\s*(.+)$", stripped)
        if m:
            excludes.extend(_quoted_list(m.group(1)))
            continue
        m = re.match(r"^includeTestsMatching\s*[\(]?\s*(.+)$", stripped)
        if m:
            includes.extend(_quoted_list(m.group(1)))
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
    # tasks.named('test') { ... } / tasks.test { ... } / bare `test { ... }`
    # 여는 중괄호는 lookahead 로만 확인한다. 정규식이 '{' 를 소비해 버리면 m.end() 가 중괄호를
    # 지나쳐, _read_block 이 *다음* 블록의 '{' 를 찾다가 실패해 태스크가 통째로 누락된다.
    (re.compile(r"""tasks\.named\s*(?:<Test>)?\s*\(\s*['"](\w+)['"]\s*\)"""), False),
    (re.compile(r"""\btasks\.(test)\s*(?=\{)"""), False),
    (re.compile(r"""(?m)^\s*(test)\s*(?=\{)"""), False),
]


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
            configs = []
            for child in plugin:
                name = _strip_ns(child.tag)
                if name == "artifactId":
                    artifact = (child.text or "").strip()
                elif name == "configuration":
                    configs.append(child)
                elif name == "executions":
                    for ex in child:
                        for exc in ex:
                            if _strip_ns(exc.tag) == "configuration":
                                configs.append(exc)
            if artifact == "maven-surefire-plugin":
                kind, task_name = "surefire", "test"
            elif artifact == "maven-failsafe-plugin":
                kind, task_name = "failsafe", "verify"
            else:
                continue
            merged = {"include_tags": [], "exclude_tags": [],
                      "include_patterns": [], "exclude_patterns": []}
            for cfg in configs:
                for k, v in _plugin_filters(cfg).items():
                    merged[k] = sorted(set(merged[k] + v))
            display = task_name if not profile_id else "%s@%s" % (task_name, profile_id)
            tasks.append({
                "name": display,
                "kind": kind,
                "profile": profile_id,
                "source": path.name,
                **merged,
            })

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

def find_test_roots(project_root: Path, explicit: list) -> list:
    if explicit:
        return [project_root / r for r in explicit if (project_root / r).is_dir()]
    return [project_root / r for r in DEFAULT_TEST_ROOTS if (project_root / r).is_dir()]


def _main_chain_package(project_root: Path) -> str:
    """src/main/java 아래에서 단일 체인으로 이어지는 최상위 패키지."""
    main_root = project_root / "src" / "main" / "java"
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


def detect_base_package(project_root: Path, test_packages: list) -> str:
    """프로덕션 내부 패키지 접두사를 추정한다.

    테스트 클래스 패키지들의 최장 공통 접두사를 우선 사용한다(예: petclinic 의
    org.springframework.samples.petclinic). 그 패키지가 src/main/java 에 실재할 때만
    채택하고, 아니면 src/main/java 의 단일 체인으로 폴백한다.
    """
    main_root = project_root / "src" / "main" / "java"
    packages = [p for p in test_packages if p]
    if packages and main_root.is_dir():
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
    return _main_chain_package(project_root)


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
        by_name[rec["java_class"].name] = rec

    extended_names = set()
    for rec in records:
        jc = rec.get("java_class")
        if jc is not None and jc.extends:
            extended_names.add(jc.extends.split("<")[0].strip())

    def _own_tags(rec) -> list:
        jc = rec["java_class"]
        tags = _tags_from_annotations(jc.annotations)
        # tree-sitter 가 어노테이션을 못 잡는 경우를 대비한 소스 헤더 보조 탐색
        header = rec["source"].split("class %s" % jc.name)[0][-600:]
        tags.extend(re.findall(r'@Tag\s*\(\s*"([^"]+)"', header))
        return sorted(set(tags))

    def _effective_tags(rec):
        """superclass 체인을 따라 클래스 레벨 @Tag 를 합집합으로 계산."""
        tags, sources = [], {}
        seen = set()
        cursor = rec
        while cursor is not None:
            jc = cursor["java_class"]
            if jc.name in seen:
                break
            seen.add(jc.name)
            for tag in _own_tags(cursor):
                if tag not in sources:
                    sources[tag] = jc.name
                    tags.append(tag)
            parent = (jc.extends or "").split("<")[0].strip()
            cursor = by_name.get(parent) if parent else None
        return sorted(set(tags)), sources

    def _super_chain(rec) -> list:
        chain = []
        cursor = rec
        seen = set()
        while cursor is not None:
            jc = cursor["java_class"]
            parent = (jc.extends or "").split("<")[0].strip()
            if not parent or parent in seen:
                break
            seen.add(parent)
            chain.append(parent)
            cursor = by_name.get(parent)
        return chain

    def _constants_with_inheritance(rec) -> dict:
        merged = {}
        cursor = rec
        seen = set()
        while cursor is not None:
            jc = cursor["java_class"]
            if jc.name in seen:
                break
            seen.add(jc.name)
            for k, v in collect_string_constants(cursor["source"]).items():
                merged.setdefault(k, v)
            parent = (jc.extends or "").split("<")[0].strip()
            cursor = by_name.get(parent) if parent else None
        return merged

    def _black_box_violations(rec) -> list:
        violations = []
        source = rec["source"]
        for kw in BLACK_BOX_VIOLATION_KEYWORDS:
            if kw in source:
                violations.append(kw)
        if base_package:
            for imp in rec["java_class"].imports:
                simple = imp.rsplit(".", 1)[-1]
                if imp.startswith(base_package + ".") and simple not in by_name:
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
            or jc.name in extended_names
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
            endpoints = extract_endpoints(m.body or "", constants)
            statuses, certain = extract_expected_status(m.body or "")
            signatures = []
            for ep in endpoints:
                qs = ("?" + ",".join(ep["query_keys"])) if ep["query_keys"] else ""
                if statuses:
                    for st in statuses:
                        signatures.append("%s %s%s#%d" % (ep["http_method"], ep["path"], qs, st))
                else:
                    signatures.append("%s %s%s#?" % (ep["http_method"], ep["path"], qs))
            klass = scenario_class_for(statuses[0]) if statuses else "unknown"
            display = _display_name(m.annotations)
            methods_out.append({
                "name": m.name,
                "display_name": display,
                "intent_tokens": intent_tokens(m.name, display),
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
                for st in (statuses or [None]):
                    entries.append({
                        "class": jc.name,
                        "fqn": fqn,
                        "method": m.name,
                        "status": st,
                        "scenario_class": scenario_class_for(st) if st else "unknown",
                        "certain": bool(certain and len(statuses) == 1),
                        "query_keys": ep["query_keys"],
                        "intent_tokens": intent_tokens(m.name, display),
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
    support_by_name = {s["name"]: s for s in support_classes}
    for tc in test_classes:
        for ancestor in tc["super_chain"]:
            if ancestor in support_by_name:
                support_by_name[ancestor]["subclass_count"] += 1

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
        def _score(task):
            name_hint = any(k in task["name"].lower() for k in ("blackbox", "black-box", "e2e", "integration", "it"))
            tag_hint = any(k in " ".join(task["include_tags"]).lower()
                           for k in ("blackbox", "black-box", "e2e", "integration", "api"))
            usage = sum(tags.get(t, 0) for t in task["include_tags"])
            return (name_hint or tag_hint, usage)
        chosen = sorted(tagged_tasks, key=_score, reverse=True)[0]
        members = [tc for tc in test_classes if set(tc["all_tags"]) & set(chosen["include_tags"])]
        blackbox = {
            "task": chosen["name"],
            "task_id": chosen["id"],
            "equivalent_tasks": [t["id"] for t in build["tasks"]
                                 if t["id"] != chosen["id"]
                                 and set(t["include_tags"]) == set(chosen["include_tags"])],
            "required_tags": chosen["include_tags"],
            "recommended_class_suffix": _most_common([_suffix_of(tc["name"]) for tc in members])
                                        or _most_common(list(suffixes.keys())),
            "recommended_package": _most_common([tc["package"] for tc in members]),
            "member_classes": [tc["name"] for tc in members],
            "evidence": ["%s: %s includeTags %s" % (chosen["source"], chosen["name"], chosen["include_tags"])],
        }
    else:
        failsafe = [t for t in build["tasks"] if t["kind"] == "failsafe"]
        if failsafe:
            blackbox = {
                "task": failsafe[0]["name"],
                "task_id": failsafe[0]["id"],
                "equivalent_tasks": [],
                "required_tags": [],
                "recommended_class_suffix": "IT",
                "recommended_package": _most_common([tc["package"] for tc in test_classes]),
                "member_classes": [],
                "evidence": ["%s: maven-failsafe-plugin 선언" % failsafe[0]["source"]],
            }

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
    candidates = [s for s in support_classes if s["black_box_safe"] and s["subclass_count"] > 0]
    if bb:
        tagged = [s for s in candidates if set(s["tags"]) & set(bb["required_tags"] or [])]
        if tagged:
            candidates = tagged
    if candidates:
        best = sorted(candidates, key=lambda s: -s["subclass_count"])[0]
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
        "convention_requirement": ({
            "tags": bb["required_tags"],
            "class_suffix": bb["recommended_class_suffix"],
            "package": bb["recommended_package"],
            "verify_task": bb["task"],
        } if bb else None),
        "verdict": "existing_coverage_found" if existing else "no_existing_coverage",
    }


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------

def run_scan(args) -> dict:
    project_root = Path(args.path).resolve()
    parser = JavaParser()
    test_roots = find_test_roots(project_root, args.test_root)
    records = collect_classes(test_roots, project_root, parser)
    test_packages = [r["java_class"].package for r in records if "java_class" in r]
    base_package = detect_base_package(project_root, test_packages)
    test_classes, support_classes, endpoint_coverage, warnings = build_asset_model(
        records, project_root, base_package)
    build = parse_build(project_root)
    conventions = infer_conventions(test_classes, build)
    warnings.extend(apply_selection(test_classes, build, conventions))
    warnings.extend(build["warnings"])
    if not TREE_SITTER_AVAILABLE:
        # regex 폴백에서는 메서드 어노테이션/본문을 못 뽑아 결과가 조용히 비어 보인다.
        # 빈 결과를 "기존 테스트 없음"으로 오해하지 않도록 명시적으로 알린다.
        warnings.insert(0, "tree-sitter-java 미설치 — regex 폴백으로 동작하여 테스트 메서드·엔드포인트 "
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
        "warnings": sorted(set(warnings)),
    }
    if args.endpoint:
        result["query"] = build_query(args.endpoint, endpoint_coverage, support_classes, conventions)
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

    key = target.rsplit(".", 1)[-1].replace(".java", "")
    tc = next((c for c in result["test_classes"] if c["fqn"] == target or c["name"] == key
               or c["path"] == target), None)
    if tc is None:
        return {"selected": False, "task": task_name,
                "reason": ("테스트 루트 %s 에서 '%s' 를 찾지 못했다. 생성한 파일이 저장됐는지, "
                           "@Test 메서드가 있는지 확인하라." % (result["test_roots"], target))}, 2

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
    ap.add_argument("--endpoint", help='질의할 엔드포인트 (예: "POST /api/owners")')
    ap.add_argument("--verify-selection", metavar="CLASS",
                    help="이 클래스(FQN/클래스명/경로)가 빌드 태스크에서 선택되는지 검증 후 exit code 반환")
    ap.add_argument("--task", help="--verify-selection 대상 빌드 태스크 (기본: 추론된 블랙박스 태스크)")
    ap.add_argument("--output", default=".bbtg/artifacts/test-assets",
                    help="산출물 저장 디렉토리 (기본: .bbtg/artifacts/test-assets)")
    ap.add_argument("--no-save", action="store_true", help="산출물 파일을 저장하지 않는다")
    args = ap.parse_args()

    project_root = Path(args.path)
    if not project_root.is_dir():
        print(json.dumps({"error": "Invalid path: %s" % args.path}, ensure_ascii=False))
        return 2

    result = run_scan(args)

    if args.verify_selection:
        # 캐시된 산출물이 아니라 방금 수행한 스캔 결과를 사용한다.
        # (Step 4 에서 새로 생성된 클래스를 반드시 다시 파싱해야 하므로)
        report, code = verify_selection(result, args.verify_selection, args.task)
        if not TREE_SITTER_AVAILABLE:
            report["environment_warning"] = result["warnings"][0]
        print(json.dumps(report, indent=2, ensure_ascii=False))
        return code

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
