#!/usr/bin/env python3
"""
Detect non-DI external calls in Java source files.

Complements analyze-mock-targets by finding:
1. new-instance external adapters (e.g., new CouponEnablerUnionAdaptor())
2. Static method calls to external services (e.g., CASAdapter.requestToCASByPHONE())
3. Direct HTTP/HTTPS client creation (e.g., new PosaHttpsClient())
"""
from __future__ import annotations


import argparse
import json
import re
import sys
from pathlib import Path
from dataclasses import dataclass, field, asdict
from typing import Optional

# Add common_lib to path: skills/common_lib
_plugin_root = Path(__file__).resolve().parent.parent.parent
sys.path.append(str(_plugin_root / "skills"))

try:
    from common_lib.source_parser import JavaParser, JavaClass, JavaMethod
    from common_lib.log_util import debug, info, warning
    PARSER_AVAILABLE = True
except ImportError:
    PARSER_AVAILABLE = False


# ---------------------------------------------------------------------------
# Known external-call indicators
# ---------------------------------------------------------------------------

# Packages that indicate external integration (adapter, client, gateway, etc.)
EXTERNAL_PACKAGE_PATTERNS = [
    r"\.adapter\.",
    r"\.client\.",
    r"\.gateway\.",
    r"\.external\.",
    r"\.integration\.",
    r"\.mms\.",
    r"\.sms\.",
    r"\.mail\.",
]

# Class name patterns that strongly suggest external communication
EXTERNAL_CLASS_PATTERNS = [
    r".*Adapt(or|er)$",
    r".*Client$",
    r".*Gateway$",
    r".*Connector$",
    r".*Proxy$",
    r".*HttpsClient$",
    r".*HttpClient$",
    r".*RestTemplate$",
    r".*WebClient$",
    r".*MmsAdapter$",
    r".*SmsAdapter$",
    r".*ApimService.*",
]

# HTTP / network related classes (direct connection creation)
HTTP_CLIENT_CLASSES = {
    "HttpURLConnection", "HttpsURLConnection",
    "CloseableHttpClient", "HttpClient", "HttpClientBuilder",
    "BasicHttpClientConnectionManager", "PoolingHttpClientConnectionManager",
    "URL", "Socket", "SSLSocket",
    "OkHttpClient", "AsyncHttpClient",
}

# Types that should NOT be flagged (internal models, DTOs, exceptions, utils)
SAFE_TYPE_PATTERNS = [
    r".*Model$", r".*DTO$", r".*Dto$",
    r".*Vo$", r".*VO$", r".*InVO$", r".*OutVO$",
    r".*Result\d*$", r".*Res$",
    r".*Param$", r".*Param\w+$",
    r".*Request$", r".*Response$",
    r".*Exception$", r".*Error$",
    r".*Util$", r".*Utils$", r".*Helper$",
    r".*Config$", r".*Properties$",
    r".*Mapper$", r".*Repository$", r".*Dao$",
    r".*Enum$", r".*Code$", r".*Type$", r".*Status$",
    r".*Contents$", r".*ContentsModel$",
    r".*Builder$", r".*Factory$", r".*Converter$",
    r".*Validator$", r".*Formatter$",
    r"^String$", r"^Integer$", r"^Long$", r"^Boolean$",
    r"^HashMap$", r"^ArrayList$", r"^LinkedList$",
    r"^List$", r"^Map$", r"^Set$", r"^HashSet$",
    r"^StringBuilder$", r"^StringBuffer$",
    r"^ObjectMapper$", r"^JsonParser$", r"^JsonObject$",
    r"^Date$", r"^Calendar$", r"^SimpleDateFormat$",
    r"^LocalDate$", r"^LocalDateTime$", r"^Instant$",
    r"^Base64$", r"^UUID$",
]


@dataclass
class DeepInspectionResult:
    """Result of tracing an external class's source to find HTTP usage."""
    inspected: bool = False
    source_file: Optional[str] = None
    uses_http: bool = False
    http_evidence: list[str] = field(default_factory=list)  # e.g. ["CloseableHttpClient", "HttpURLConnection"]
    url_properties: list[str] = field(default_factory=list)  # e.g. ["APIM.PUBLIC.HOST", "CASURL"]
    hardcoded_urls: list[str] = field(default_factory=list)  # e.g. ["https://sms.example.com/send"]
    url_source: str = ""  # "property" | "hardcoded" | "property+hardcoded" | "unknown"
    swallows_exceptions: bool = False  # catch block that silently ignores failures
    bypass_patterns: list[str] = field(default_factory=list)  # e.g. ["ROAD_RUNNER=Y → returns mock data"]
    call_chain: list[str] = field(default_factory=list)  # e.g. ["ErpAdaptor → ApimService_025838 → Apim"]


@dataclass
class ExternalCall:
    type: str
    fqn: Optional[str]
    pattern: str  # "new_instance", "static_call", "http_client", "di_component", "event_publish"
    variable_name: Optional[str]
    methods_called: list[str] = field(default_factory=list)
    location: dict = field(default_factory=dict)
    url_source: str = ""  # "property" | "hardcoded" | "property+hardcoded" | "unknown"
    mockable_with_di: bool = False
    recommendation: str = ""
    wiremock_applicable: bool = False
    wiremock_strategy: str = ""
    deep_inspection: Optional[DeepInspectionResult] = None
    # --- event_publish 전용 (Kafka / Spring ApplicationEvent / MQ) ---
    integration_kind: str = "http"     # "http" | "event" | "unknown"
    event_channel: str = ""            # 토픽/목적지/이벤트 클래스 (예: "diary.created")
    event_channel_source: str = ""     # "literal" | "constant" | "property" | "event_class" | "unknown"
    event_payload_type: str = ""       # 발행 페이로드 타입 (제네릭/인자에서 추출)
    event_verification: str = ""       # 블랙박스 테스트에서 검증하는 방법


def _resolve_fqn(type_name: str, imports: list[str]) -> Optional[str]:
    """Resolve FQN from import statements."""
    for imp in imports:
        if imp.endswith(f".{type_name}") or imp.endswith(f".{type_name};"):
            return imp.rstrip(";")
    return None


def _is_external_by_fqn(fqn: Optional[str]) -> bool:
    """Check if FQN belongs to an external integration package."""
    if not fqn:
        return False
    return any(re.search(p, fqn) for p in EXTERNAL_PACKAGE_PATTERNS)


def _is_external_by_classname(class_name: str) -> bool:
    """Check if class name matches external integration patterns."""
    return any(re.match(p, class_name) for p in EXTERNAL_CLASS_PATTERNS)


def _is_http_client(class_name: str) -> bool:
    """Check if class is a known HTTP/network client."""
    return class_name in HTTP_CLIENT_CLASSES


def _is_safe_type(class_name: str) -> bool:
    """Check if class is a known safe (non-external) type."""
    return any(re.match(p, class_name) for p in SAFE_TYPE_PATTERNS)


def _build_recommendation(pattern: str, type_name: str) -> str:
    if pattern == "new_instance":
        return (
            f"[MockMvc] Use Mockito MockedConstruction<{type_name}> (Mockito 3.5+) to intercept new-instance creation. "
            f"[REST Assured] If {type_name} makes external HTTP calls internally (e.g., via HttpsClient), "
            f"use WireMock to stub the external server endpoint instead of mocking the adapter. "
            f"Configure posa_config or equivalent properties to point to WireMock URL, "
            f"and add WireMock mapping JSON files under docker/wiremock/mappings/."
        )
    elif pattern == "static_call":
        return (
            f"[REST Assured] Trace {type_name} implementation to check if it makes HTTP calls internally. "
            f"If HTTP-based, use WireMock to stub the external endpoint by overriding the target URL property. "
            f"If non-HTTP, use server-side profile/property bypass (e.g., ROAD_RUNNER=Y). "
            f"[MockMvc only] Use Mockito mockStatic({type_name}.class) (Mockito 3.4+)."
        )
    elif pattern == "http_client":
        return (
            f"[MockMvc] Wrap {type_name} in an injectable adapter class and use MockedConstruction. "
            f"[REST Assured] Use WireMock to intercept HTTP calls by configuring the target URL "
            f"to point to WireMock server (e.g., https://wiremock:8443). "
            f"Add WireMock mapping JSON files under docker/wiremock/mappings/."
        )
    elif pattern == "di_component":
        return (
            f"{type_name} is a DI-injected component. "
            f"[MockMvc] Use @MockBean {type_name} to replace the bean. "
            f"[REST Assured] Do NOT mock the bean — if {type_name} makes HTTP calls internally "
            f"(RestTemplate/WebClient/HttpClient), stub the external endpoint with WireMock: "
            f"override its URL property (@Value key) to point to WireMock and add mapping JSON "
            f"files under docker/wiremock/mappings/. If the URL is hardcoded, see wiremock_strategy."
        )
    elif pattern == "event_publish":
        return (
            f"{type_name} publishes events/messages — this is usually the API's biggest side effect. "
            f"Do NOT mock it in a black-box test. [REST Assured] Subscribe to the target topic/destination "
            f"with a test-only consumer (embedded broker or Testcontainers) and assert the PAYLOAD fields "
            f"after calling the API. For in-process ApplicationEvents, assert the observable outcome the "
            f"listener produces (DB row, outbound call, downstream message). "
            f"Coverage alone does not prove the event was correct."
        )
    return ""


# ---------------------------------------------------------------------------
# Deep Inspection: trace external class source for HTTP usage
# ---------------------------------------------------------------------------

# HTTP-related import patterns (classes that indicate HTTP communication)
HTTP_IMPORT_INDICATORS = {
    "java.net.HttpURLConnection",
    "java.net.URL",
    "javax.net.ssl.HttpsURLConnection",
    "org.apache.hc.client5",  # Apache HttpClient 5
    "org.apache.http",  # Apache HttpClient 4
    "okhttp3",
    "java.net.http.HttpClient",  # Java 11+ HttpClient
    "org.springframework.web.client.RestTemplate",
    "org.springframework.web.reactive.function.client.WebClient",
}

# Regex patterns to find HTTP client usage in source code
HTTP_CODE_PATTERNS = [
    r'\bCloseableHttpClient\b',
    r'\bHttpClient\b',
    r'\bHttpClientBuilder\b',
    r'\bHttpURLConnection\b',
    r'\bHttpsURLConnection\b',
    r'\bURL\s*\(\s*["\w]',  # new URL("...")
    r'\bopenConnection\s*\(',
    r'\bRestTemplate\b',
    r'\bWebClient\b',
    r'\bOkHttpClient\b',
    r'\bHttpRequest\b',
    r'\bHttpUriRequestBase\b',
    r'\bHttpPost\b',
    r'\bHttpGet\b',
    # RestTemplate / WebClient call-site methods (DI-injected HTTP clients)
    r'\.postForEntity\s*\(',
    r'\.postForObject\s*\(',
    r'\.getForEntity\s*\(',
    r'\.getForObject\s*\(',
    r'\.exchange\s*\(',
    r'\.retrieve\s*\(',
]

# Hardcoded URL literals in source (cannot be overridden via properties)
HARDCODED_URL_PATTERN = re.compile(r'"(https?://[^"\s]+)"')

# Patterns to find URL/host property keys in source
PROPERTY_KEY_PATTERNS = [
    r'getProperty\s*\(\s*"([^"]*(?:URL|HOST|PORT|ENDPOINT|SERVER|BASE_URL|URI)[^"]*)"\s*[,)]',
    r'getProperty\s*\(\s*"([^"]*(?:url|host|port|endpoint|server|base_url|uri)[^"]*)"\s*[,)]',
    r'@Value\s*\(\s*"\$\{([^}]*(?:url|host|port|endpoint)[^}]*)}"',
]

# Patterns to detect server-side bypass mechanisms
BYPASS_PATTERNS = [
    # ROAD_RUNNER pattern: if (roadRunner != null && "Y".equals(roadRunner)) { return mockData; }
    (r'getProperty\s*\(\s*"(ROAD_RUNNER|LOAD_RUNNER|TEST_MODE|MOCK_MODE|BYPASS)[^"]*"',
     "Server-side bypass via property flag"),
    # isLoadRunner pattern
    (r'\bisLoadRunner\b.*==\s*true',
     "LoadRunner bypass mode"),
    # loadrunnerResult pattern
    (r'\bloadrunnerResult\s*\(',
     "LoadRunner mock result method"),
]


def _fqn_to_source_file(fqn: str, src_root: Path) -> Optional[Path]:
    """Convert a fully qualified class name to its source file path."""
    if not fqn or not src_root:
        return None
    rel_path = fqn.replace(".", "/") + ".java"
    candidate = src_root / rel_path
    if candidate.exists():
        return candidate
    return None


_ACTIVE_LAYOUT = None       # main() 이 --layout / runtime.json 으로 채운다 (4d R-12). None 이면 지금 동작.


def _layout_source_root(file_path: Path, layout) -> Optional[Path]:
    """레이아웃의 모듈 소스 루트 중 file_path 를 품은 것 (여러 루트는 모두 후보)."""
    target = Path(file_path).resolve()
    for module in layout.modules:
        base = module.root(layout.root)
        for relative in module.source_roots:
            candidate = (base / relative).resolve()
            if candidate == target or candidate in target.parents:
                return candidate
    return None


def _find_src_root(file_path: Path, layout=None) -> Optional[Path]:
    """Find the src/main/java root from a file path (4d: 레이아웃이 있으면 모듈의 소스 루트)."""
    layout = layout or _ACTIVE_LAYOUT
    if layout is not None:
        found = _layout_source_root(file_path, layout)
        if found is not None:
            return found
    for parent in file_path.parents:
        if parent.name == "java" and parent.parent.name == "main":
            return parent
    return None


def _project_root_of(file_path: Path) -> Path:
    """`.bbtg` 가 있는 가장 가까운 조상, 없으면 현재 디렉터리."""
    for parent in Path(file_path).resolve().parents:
        if (parent / ".bbtg").is_dir():
            return parent
    return Path.cwd()


def _deep_inspect_class(fqn: Optional[str], class_name: str, src_root: Optional[Path],
                        max_depth: int = 2, _visited: Optional[set] = None) -> DeepInspectionResult:
    """Trace an external class's source code to determine if it uses HTTP.

    Recursively follows:
    - new SomeClass().execute() calls
    - SomeClass.getInstance().run() calls
    - Static method delegations

    Up to max_depth levels deep.
    """
    result = DeepInspectionResult()

    if _visited is None:
        _visited = set()

    if not src_root:
        return result

    # Resolve source file
    source_file = _fqn_to_source_file(fqn, src_root) if fqn else None
    if not source_file:
        return result

    if str(source_file) in _visited:
        return result
    _visited.add(str(source_file))

    result.inspected = True
    result.source_file = str(source_file)

    try:
        source = source_file.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return result

    # 1. Check imports for HTTP indicators
    imports = re.findall(r'import\s+([\w.]+)\s*;', source)
    for imp in imports:
        for indicator in HTTP_IMPORT_INDICATORS:
            if imp.startswith(indicator) or imp == indicator:
                result.http_evidence.append(f"import: {imp}")

    # 2. Check code for HTTP client usage patterns
    for pattern in HTTP_CODE_PATTERNS:
        matches = re.findall(pattern, source)
        if matches:
            result.http_evidence.append(f"code: {pattern.strip(chr(92)).strip('b')} found")

    # 3. Extract URL/host property keys
    for pattern in PROPERTY_KEY_PATTERNS:
        for match in re.finditer(pattern, source, re.IGNORECASE):
            prop_key = match.group(1)
            if prop_key not in result.url_properties:
                result.url_properties.append(prop_key)

    # 3.5. Extract hardcoded URL literals (not overridable via properties)
    for match in HARDCODED_URL_PATTERN.finditer(source):
        url = match.group(1)
        if url not in result.hardcoded_urls:
            result.hardcoded_urls.append(url)

    # 3.6. Detect exception-swallowing catch blocks (silent failure —
    # the external call's failure does not propagate to the API response)
    for m in re.finditer(r'catch\s*\([^)]*\)\s*\{([^{}]*)\}', source):
        catch_body = re.sub(r'//[^\n]*', '', m.group(1))
        catch_body = re.sub(r'/\*.*?\*/', '', catch_body, flags=re.DOTALL)
        if not catch_body.strip():
            result.swallows_exceptions = True
            break

    # 4. Detect bypass patterns
    for pattern, description in BYPASS_PATTERNS:
        if re.search(pattern, source):
            # Try to extract the property name
            m = re.search(pattern, source)
            if m and m.lastindex:
                result.bypass_patterns.append(f"{description}: {m.group(1)}")
            else:
                result.bypass_patterns.append(description)

    # 5. If no direct HTTP evidence, trace deeper (follow new/static calls)
    if not result.http_evidence and max_depth > 0:
        # Find classes instantiated with 'new' that might be HTTP wrappers
        new_calls = re.findall(r'new\s+([A-Z]\w+)\s*\(', source)
        for called_class in set(new_calls):
            if _is_safe_type(called_class):
                continue
            called_fqn = _resolve_fqn(called_class, imports)
            if not called_fqn:
                # Try same package
                pkg_match = re.search(r'package\s+([\w.]+)\s*;', source)
                if pkg_match:
                    called_fqn = f"{pkg_match.group(1)}.{called_class}"

            sub_result = _deep_inspect_class(called_fqn, called_class, src_root,
                                             max_depth - 1, _visited)
            if sub_result.uses_http or sub_result.http_evidence:
                result.http_evidence.extend(
                    [f"via {called_class}: {e}" for e in sub_result.http_evidence]
                )
                result.url_properties.extend(sub_result.url_properties)
                result.hardcoded_urls.extend(sub_result.hardcoded_urls)
                result.swallows_exceptions = result.swallows_exceptions or sub_result.swallows_exceptions
                result.bypass_patterns.extend(sub_result.bypass_patterns)
                result.call_chain.append(called_class)
                result.call_chain.extend(sub_result.call_chain)

        # Follow static calls like Apim.getInstance().run()
        static_calls = re.findall(r'(\b[A-Z]\w+)\.(?:getInstance|get)\s*\(', source)
        for called_class in set(static_calls):
            if _is_safe_type(called_class):
                continue
            called_fqn = _resolve_fqn(called_class, imports)
            if not called_fqn:
                pkg_match = re.search(r'package\s+([\w.]+)\s*;', source)
                if pkg_match:
                    # Try sibling packages
                    base_pkg = pkg_match.group(1)
                    # Search in src_root for the class
                    for f in src_root.rglob(f"{called_class}.java"):
                        called_fqn = str(f.relative_to(src_root)).replace("/", ".").replace(".java", "")
                        break

            sub_result = _deep_inspect_class(called_fqn, called_class, src_root,
                                             max_depth - 1, _visited)
            if sub_result.uses_http or sub_result.http_evidence:
                result.http_evidence.extend(
                    [f"via {called_class}: {e}" for e in sub_result.http_evidence]
                )
                result.url_properties.extend(sub_result.url_properties)
                result.hardcoded_urls.extend(sub_result.hardcoded_urls)
                result.swallows_exceptions = result.swallows_exceptions or sub_result.swallows_exceptions
                result.bypass_patterns.extend(sub_result.bypass_patterns)
                result.call_chain.append(called_class)
                result.call_chain.extend(sub_result.call_chain)

    # Deduplicate
    result.http_evidence = list(dict.fromkeys(result.http_evidence))
    result.url_properties = list(dict.fromkeys(result.url_properties))
    result.hardcoded_urls = list(dict.fromkeys(result.hardcoded_urls))
    result.bypass_patterns = list(dict.fromkeys(result.bypass_patterns))
    result.call_chain = list(dict.fromkeys(result.call_chain))

    result.uses_http = len(result.http_evidence) > 0

    # Classify where the target URL comes from
    if result.url_properties and result.hardcoded_urls:
        result.url_source = "property+hardcoded"
    elif result.url_properties:
        result.url_source = "property"
    elif result.hardcoded_urls:
        result.url_source = "hardcoded"
    elif result.uses_http:
        result.url_source = "unknown"

    return result


# ---------------------------------------------------------------------------
# Core analysis functions
# ---------------------------------------------------------------------------

def _find_new_instance_externals(source: str, imports: list[str], methods: list[JavaMethod]) -> list[ExternalCall]:
    """Find external classes instantiated with 'new' keyword."""
    results = []
    # Pattern: TypeName varName = new TypeName(...)
    new_pattern = re.compile(
        r'(\w+)\s+(\w+)\s*=\s*new\s+(\w+)\s*\(',
        re.MULTILINE
    )

    for method in methods:
        body = method.body
        if not body:
            continue

        for match in new_pattern.finditer(body):
            declared_type = match.group(1)
            var_name = match.group(2)
            constructed_type = match.group(3)

            # Use the constructed type for analysis
            type_name = constructed_type

            if _is_safe_type(type_name):
                continue

            fqn = _resolve_fqn(type_name, imports)
            is_external = (
                _is_external_by_fqn(fqn)
                or _is_external_by_classname(type_name)
                or _is_http_client(type_name)
            )

            if not is_external:
                continue

            # Find methods called on this variable
            methods_called = _find_methods_called_on_var(body, var_name)

            pattern = "http_client" if _is_http_client(type_name) else "new_instance"

            # Determine WireMock applicability
            # new_instance adapters that internally make HTTP calls are WireMock candidates
            wiremock_applicable = (pattern == "http_client") or _is_external_by_classname(type_name)
            wiremock_strategy = ""
            if wiremock_applicable:
                wiremock_strategy = (
                    f"Add WireMock mapping JSON for the external endpoint that {type_name} calls. "
                    f"Configure the target URL property to point to WireMock server. "
                    f"See docker/wiremock/mappings/ for examples."
                )

            results.append(ExternalCall(
                type=type_name,
                fqn=fqn,
                pattern=pattern,
                variable_name=var_name,
                methods_called=methods_called,
                location={"method": method.name,
                          "line": _invocation_line(source, method, match.start())},
                mockable_with_di=False,
                recommendation=_build_recommendation(pattern, type_name),
                wiremock_applicable=wiremock_applicable,
                wiremock_strategy=wiremock_strategy,
            ))

    return results


def _find_static_call_externals(source: str, imports: list[str], methods: list[JavaMethod]) -> list[ExternalCall]:
    """Find external classes called via static methods."""
    results = []
    # Pattern: ClassName.methodName(...)
    static_pattern = re.compile(
        r'(\b[A-Z]\w+)\.(\w+)\s*\(',
        re.MULTILINE
    )

    # Collect known field names to exclude instance method calls
    # (e.g., log.info, result.setXxx are not static calls)
    for method in methods:
        body = method.body
        if not body:
            continue

        seen_types = set()
        for match in static_pattern.finditer(body):
            class_name = match.group(1)
            method_name = match.group(2)

            if class_name in seen_types:
                continue

            if _is_safe_type(class_name):
                continue

            # Skip common non-static patterns
            if class_name in {"Arrays", "Collections", "Objects", "Math",
                              "System", "Thread", "Class", "Optional",
                              "Stream", "Collectors", "Pattern", "Matcher",
                              "Logger", "LoggerFactory", "Integer", "Long",
                              "Double", "Float", "Boolean", "Byte", "Short",
                              "Character", "String", "StringUtils",
                              "HttpURLConnection", "HttpsURLConnection",
                              "MediaType", "ResponseEntity", "HttpStatus",
                              "JsonParser", "Files", "Paths", "URI",
                              "Duration", "TimeUnit", "Instant",
                              "Base64", "UUID", "BigDecimal", "BigInteger"}:
                continue

            fqn = _resolve_fqn(class_name, imports)
            is_external = (
                _is_external_by_fqn(fqn)
                or _is_external_by_classname(class_name)
            )

            if not is_external:
                continue

            seen_types.add(class_name)

            # Find all static methods called on this class
            all_methods = re.findall(
                rf'\b{re.escape(class_name)}\.(\w+)\s*\(', body
            )
            unique_methods = list(dict.fromkeys(all_methods))

            # Determine WireMock applicability for static calls.
            # Static call pattern alone does NOT mean non-HTTP.
            # If the class is an external adapter/client, it likely makes HTTP calls internally.
            wiremock_applicable = _is_external_by_classname(class_name) or _is_external_by_fqn(fqn)
            if wiremock_applicable:
                wiremock_strategy = (
                    f"Static call to {class_name} — likely wraps HTTP calls internally. "
                    f"Trace the implementation to find the target URL/host property, "
                    f"then configure it to point to WireMock server."
                )
            else:
                wiremock_strategy = (
                    f"Static call to {class_name} — inspect implementation to determine "
                    f"if it makes HTTP calls. If yes, use WireMock; if not, use server-side profile bypass."
                )

            results.append(ExternalCall(
                type=class_name,
                fqn=fqn,
                pattern="static_call",
                variable_name=None,
                methods_called=unique_methods,
                location={"method": method.name,
                          "line": _invocation_line(source, method, match.start())},
                mockable_with_di=False,
                recommendation=_build_recommendation("static_call", class_name),
                wiremock_applicable=wiremock_applicable,
                wiremock_strategy=wiremock_strategy,
            ))

    return results


def _find_di_external_calls(java_class) -> list[ExternalCall]:
    """Find DI-injected external components (e.g. @Component clients wrapping RestTemplate/WebClient).

    These are missed by the new/static scans because they are injected fields, yet they still
    represent external HTTP integrations that need WireMock stubbing in black-box tests.
    Deep inspection (step 3 of analyze_external_calls) later confirms actual HTTP usage and
    locates the URL source (@Value property key or hardcoded literal).
    """
    results: list[ExternalCall] = []
    fields = getattr(java_class, "fields", None) or []
    imports = getattr(java_class, "imports", None) or []

    for field_name, field_type in fields:
        base_type = field_type.split("<")[0].strip()
        if not base_type or not _is_di_external_type(base_type):
            continue
        if _is_safe_type(base_type):
            continue
        # 이벤트/메시지 퍼블리셔는 HTTP 연동이 아니다. _DI_EXTERNAL_TYPE_PATTERNS에
        # KafkaTemplate 등이 남아 있어도 여기서 걸러야, 발행 메서드명이
        # EVENT_PUBLISH_METHODS에 없는 호출(예: executeInTransaction)까지
        # di_component + wiremock_applicable=true로 오분류되지 않는다.
        if _is_event_publisher_type(base_type):
            continue

        fqn = _resolve_fqn(base_type, imports)

        # Collect methods called on the injected field across all method bodies
        methods_called: list[str] = []
        location: dict = {}
        for method in java_class.methods:
            if not method.body:
                continue
            called = _find_methods_called_on_var(method.body, field_name)
            if called and not location:
                location = {
                    "method": method.name,
                    "line": _invocation_line(
                        getattr(java_class, "source_code", "") or "",
                        method, _first_call_offset(method.body, field_name)),
                }
            for c in called:
                if c not in methods_called:
                    methods_called.append(c)

        if not methods_called:
            continue  # injected but never used

        results.append(ExternalCall(
            type=base_type,
            fqn=fqn,
            pattern="di_component",
            variable_name=field_name,
            methods_called=methods_called,
            location=location,
            mockable_with_di=True,
            recommendation=_build_recommendation("di_component", base_type),
            wiremock_applicable=True,
            wiremock_strategy=(
                f"DI component {base_type} — deep inspection follows to confirm HTTP usage "
                f"and locate the target URL source (@Value property or hardcoded literal)."
            ),
        ))

    return results


# ---------------------------------------------------------------------------
# 이벤트/메시지 발행 탐지 (S11)
#
# Kafka·RabbitMQ·JMS 발행과 Spring ApplicationEventPublisher는 HTTP가 아니지만
# **API의 가장 큰 부수효과**인 경우가 많다. 탐지되지 않으면 "커버는 됐는데 검증은
# 0건"인 테스트가 만들어지므로, pattern="event_publish"로 별도 수집한다.
# ---------------------------------------------------------------------------

# 발행 클라이언트 타입 (정확 일치)
EVENT_PUBLISHER_TYPES = {
    "KafkaTemplate", "ReplyingKafkaTemplate", "KafkaProducer",
    "ApplicationEventPublisher", "ApplicationEventMulticaster",
    "RabbitTemplate", "AmqpTemplate", "JmsTemplate",
    "StreamBridge", "SqsTemplate", "SnsTemplate", "SnsAsyncClient",
    "EventBus", "OutboxRepository",
}

# 발행 래퍼 클래스 이름 접미사 (예: DiaryEventPublisher, OrderEventProducer)
EVENT_PUBLISHER_SUFFIXES = ("EventPublisher", "EventProducer", "EventEmitter",
                            "MessagePublisher", "MessageProducer",
                            "Publisher", "Producer", "Emitter", "Dispatcher")

# 발행 메서드명
EVENT_PUBLISH_METHODS = {
    "send", "sendDefault", "sendAndReceive", "publish", "publishEvent",
    "convertAndSend", "convertAndSendToDestination", "emit", "dispatch",
    "sendMessage", "produce", "post",
}

# 리스너(컨슈머) 어노테이션 — 페이로드 단언 지점을 알려주기 위해 수집
EVENT_LISTENER_ANNOTATIONS = (
    "KafkaListener", "TransactionalEventListener", "EventListener",
    "RabbitListener", "JmsListener", "SqsListener", "StreamListener",
)


def _is_event_publisher_type(type_name: str) -> bool:
    if type_name in EVENT_PUBLISHER_TYPES:
        return True
    return type_name.endswith(EVENT_PUBLISHER_SUFFIXES)


def _value_property_of_field(source: str, field_name: str) -> str:
    """필드에 붙은 @Value("${key}")의 프로퍼티 키를 반환 (없으면 "")."""
    m = re.search(
        rf'@Value\s*\(\s*"\$\{{([^}}:]+)(?::[^}}]*)?}}"\s*\)[^;]{{0,200}}?\b{re.escape(field_name)}\b',
        source, re.DOTALL,
    )
    return m.group(1) if m else ""


def _extract_publish_args(body: str, var_name: str, method_name: str) -> list:
    """`var.method(...)` 호출의 인자 문자열 목록(최상위 콤마 기준)을 반환."""
    results = []
    for m in re.finditer(rf'\b{re.escape(var_name)}\.{re.escape(method_name)}\s*\(', body):
        start = m.end()
        depth = 1
        i = start
        while i < len(body) and depth > 0:
            ch = body[i]
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            i += 1
        inner = body[start:i - 1]
        args, depth, current = [], 0, ""
        for ch in inner:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            if ch == "," and depth == 0:
                args.append(current.strip())
                current = ""
            else:
                current += ch
        if current.strip():
            args.append(current.strip())
        results.append(args)
    return results


def _classify_channel(arg: str, source: str) -> tuple:
    """발행 대상(토픽/목적지/이벤트 클래스)과 그 출처를 판별."""
    arg = (arg or "").strip()
    if not arg:
        return "", "unknown"
    lit = re.fullmatch(r'"([^"]*)"', arg)
    if lit:
        return lit.group(1), "literal"
    new_evt = re.match(r'new\s+(\w+)\s*\(', arg)
    if new_evt:
        return new_evt.group(1), "event_class"
    ident = re.fullmatch(r'[\w.]+', arg)
    if ident:
        name = arg.split(".")[-1]
        prop = _value_property_of_field(source, name)
        if prop:
            return prop, "property"
        const = re.search(rf'\b{re.escape(name)}\s*=\s*"([^"]+)"', source)
        if const:
            return const.group(1), "constant"
        return arg, "constant"
    return arg, "unknown"


def _find_event_listeners(source: str) -> list:
    """@KafkaListener/@TransactionalEventListener 등 컨슈머 지점 수집."""
    listeners = []
    for ann in EVENT_LISTENER_ANNOTATIONS:
        for m in re.finditer(rf'@{ann}\b(\s*\(([^)]*)\))?', source):
            attrs = (m.group(2) or "").strip()
            topics = re.findall(r'"([^"]+)"', attrs)
            listeners.append({
                "annotation": ann,
                "topics": topics,
                "attributes": attrs,
            })
    return listeners


def _event_verification_hint(type_name: str, channel: str, payload: str) -> str:
    """블랙박스 테스트에서 이벤트 발행을 검증하는 방법 안내."""
    target = channel or "(대상 미확인 — 실측 필요)"
    payload_hint = payload or "(페이로드 타입 미확인)"
    if type_name in ("ApplicationEventPublisher", "ApplicationEventMulticaster"):
        return (
            f"in-process ApplicationEvent 발행({target}). 블랙박스(out-of-process)에서는 직접 관측할 수 "
            f"없으므로, 이 이벤트를 받는 @TransactionalEventListener/@EventListener가 만들어내는 "
            f"**관측 가능한 결과**(DB row, 외부 호출, 메시지 발행)를 단언하라. "
            f"리스너가 다시 Kafka/MQ로 중계하면 그 토픽을 컨슈머로 단언한다. payload={payload_hint}"
        )
    return (
        f"메시지 발행({target}) 검증: 테스트에서 해당 토픽/목적지를 구독하는 **테스트 전용 컨슈머**를 "
        f"띄우고(예: Testcontainers Kafka + KafkaConsumer, 또는 임베디드 브로커), API 호출 후 "
        f"타임아웃 내 수신한 메시지의 페이로드 필드를 단언하라(payload={payload_hint}). "
        f"'발행됐다'만 확인하고 페이로드를 단언하지 않으면 회귀를 잡지 못한다."
    )


def _field_generic_args(source: str, field_name: str, base_type: str) -> list:
    """원문 소스에서 필드 선언의 제네릭 인자를 복원한다.

    common_lib의 JavaParser는 필드 타입에서 제네릭을 제거하므로
    (`_extract_all_fields`의 `field_type.split('<')[0]`), 제네릭 기반 페이로드 타입은
    파서 출력만으로는 알 수 없다. 공용 파서는 7개 스킬이 공유하므로 수정하지 않고,
    여기서 원문을 직접 읽어 보완한다. 복원 실패 시 빈 목록을 반환한다.
    """
    if not source or not base_type:
        return []
    m = re.search(
        rf'\b{re.escape(base_type)}\s*<([^<>]*(?:<[^<>]*>[^<>]*)*)>\s+{re.escape(field_name)}\b',
        source)
    if not m:
        return []
    depth = 0
    args = []
    current = ""
    for ch in m.group(1):
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            args.append(current.strip())
            current = ""
        else:
            current += ch
    if current.strip():
        args.append(current.strip())
    return [a.split(".")[-1] for a in args if a]


def _find_event_publish_calls(java_class) -> list:
    """Kafka/AMQP/JMS/ApplicationEvent 발행을 event_publish 유형으로 수집.

    **호출 지점(=둘러싼 메서드)별로 분리해서** 반환한다. 한 퍼블리셔 필드가 여러 메서드에서
    쓰일 때 하나로 합치면, 이후 method_filter가 첫 메서드만 비교하므로 대상 메서드의 이벤트가
    누락되거나 다른 메서드의 채널이 잘못 섞여 들어간다.
    """
    results = []
    fields = getattr(java_class, "fields", None) or []
    imports = getattr(java_class, "imports", None) or []
    source = getattr(java_class, "source_code", "") or ""

    for field_name, field_type in fields:
        base_type = field_type.split("<")[0].strip()
        if not base_type or not _is_event_publisher_type(base_type):
            continue

        # 제네릭 인자에서 페이로드 타입 추출: KafkaTemplate<String, DiaryCreatedEvent>
        # (파서가 제네릭을 지우므로 원문에서 복원한다 — 실패하면 인자에서 추론한다)
        generic_args = _field_generic_args(source, field_name, base_type)
        declared_payload = generic_args[-1] if generic_args else ""

        for method in java_class.methods:
            if not method.body:
                continue
            called = _find_methods_called_on_var(method.body, field_name)
            if not called:
                continue

            publish_calls = [c for c in called if c in EVENT_PUBLISH_METHODS]
            other_calls = [c for c in called if c not in EVENT_PUBLISH_METHODS]

            channels = []
            channel_source = ""
            payload_type = declared_payload
            for c in publish_calls:
                for args in _extract_publish_args(method.body, field_name, c):
                    if not args:
                        continue
                    ch, src = _classify_channel(args[0], source)
                    if ch and ch not in channels:
                        channels.append(ch)
                        channel_source = channel_source or src
                    if src == "event_class" and not payload_type:
                        payload_type = ch
                    elif len(args) > 1 and not payload_type:
                        new_p = re.match(r'new\s+(\w+)\s*\(', args[-1])
                        if new_p:
                            payload_type = new_p.group(1)

            channel = ", ".join(channels)
            note = ""
            if not publish_calls:
                # 발행 메서드 목록에 없는 호출만 있는 경우(예: executeInTransaction).
                # HTTP가 아니므로 di_component로 넘기지 않고, 여기서 '수동 확인' 대상으로 남긴다.
                note = (f"알려진 발행 메서드가 아닌 호출만 탐지됨: {', '.join(other_calls)}. "
                        f"이 호출이 실제로 메시지를 발행하는지 구현을 확인하세요")
                channel_source = "unknown"

            results.append(ExternalCall(
                type=base_type,
                fqn=_resolve_fqn(base_type, imports),
                pattern="event_publish",
                variable_name=field_name,
                methods_called=publish_calls + other_calls,
                location={"method": method.name,
                          "line": _invocation_line(
                              source, method,
                              _first_call_offset(method.body, field_name))},
                mockable_with_di=True,
                recommendation=_build_recommendation("event_publish", base_type),
                wiremock_applicable=False,
                wiremock_strategy=(
                    "WireMock 비대상 — HTTP가 아닌 이벤트/메시지 발행입니다. "
                    "브로커(또는 리스너의 관측 가능한 결과)로 검증하세요."
                ),
                integration_kind="event",
                event_channel=channel,
                event_channel_source=channel_source or "unknown",
                event_payload_type=payload_type,
                event_verification=(
                    note + " / " if note else "") + _event_verification_hint(
                        base_type, channel, payload_type),
            ))

    return results


def _invocation_line(source: str, method, offset_in_body) -> int:
    """메서드 본문 내 문자 오프셋을 소스 전체의 1-based 행 번호로 변환한다.

    method.body 는 파서가 source 에서 그대로 잘라낸 부분 문자열이므로, source 에서
    본문 시작 위치를 찾아 실제 호출 지점의 행을 계산한다. 본문을 소스에서 찾지 못하면
    (예: 재구성된 본문을 쓰는 셀프테스트 스텁) method.start_line 으로 폴백한다.
    기존 구현은 항상 method.start_line(선언/어노테이션 행)을 기록해, DI 의존성
    호출 위치가 전부 핸들러 선언부 행으로 뭉개졌다 (독푸딩 실측).
    """
    body = getattr(method, "body", "") or ""
    if source and body and offset_in_body is not None and offset_in_body >= 0:
        base = source.find(body)
        if base >= 0:
            return source[:base + offset_in_body].count("\n") + 1
    return getattr(method, "start_line", 0)


def _first_call_offset(body: str, var_name: str):
    """본문에서 var_name.method( 형태 첫 호출의 문자 오프셋 (없으면 None)."""
    m = re.search(rf'\b{re.escape(var_name)}\.\w+\s*\(', body or "")
    return m.start() if m else None


def _find_methods_called_on_var(body: str, var_name: str) -> list[str]:
    """Find all methods called on a given variable in a method body."""
    pattern = re.compile(rf'\b{re.escape(var_name)}\.(\w+)\s*\(')
    methods = []
    seen = set()
    for match in pattern.finditer(body):
        m = match.group(1)
        if m not in seen:
            seen.add(m)
            methods.append(m)
    return methods


def _deduplicate(calls: list[ExternalCall]) -> list[ExternalCall]:
    """Deduplicate by (type, pattern, method)."""
    seen = set()
    unique = []
    for c in calls:
        key = (c.type, c.pattern, c.location.get("method"))
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def _enrich_empty_bodies(java_class) -> None:
    """
    If tree-sitter failed to extract method bodies (e.g. due to 'throws' clause),
    fall back to extracting bodies from source_code using brace matching.
    """
    source = java_class.source_code
    if not source:
        return

    lines = source.split('\n')

    for method in java_class.methods:
        if method.body:
            continue  # already has body, skip

        # Find the opening brace of the method body.
        # We need to skip braces inside annotations and strings.
        # Strategy: find the ')' that closes the parameter list, then find
        # the first '{' after any 'throws' clause.
        search_start = max(0, method.start_line - 1)
        search_end = min(len(lines), method.start_line + 20)  # look ahead more lines

        # Build the text from search_start to search_end
        region = '\n'.join(lines[search_start:search_end])

        # Find the method body opening brace:
        # Look for pattern: ) ... throws ... { or just ) ... {
        # We need to find the closing ')' of parameters first, skipping annotation parens
        brace_pos = None
        paren_depth = 0
        in_string = False
        string_char = None
        found_close_paren = False
        region_offset = sum(len(lines[i]) + 1 for i in range(search_start))

        i = 0
        while i < len(region):
            ch = region[i]

            # Handle string literals
            if ch in ('"', "'") and (i == 0 or region[i-1] != '\\'):
                if in_string and ch == string_char:
                    in_string = False
                elif not in_string:
                    in_string = True
                    string_char = ch
                i += 1
                continue

            if in_string:
                i += 1
                continue

            # Track parentheses
            if ch == '(':
                paren_depth += 1
            elif ch == ')':
                paren_depth -= 1
                if paren_depth == 0:
                    found_close_paren = True

            # After closing paren, find the first '{' at depth 0
            if found_close_paren and ch == '{' and paren_depth == 0:
                brace_pos = region_offset + i
                break

            i += 1

        if brace_pos is None:
            continue

        # Match braces to find end of method body
        depth = 0
        i = brace_pos
        while i < len(source):
            ch = source[i]
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    method.body = source[brace_pos:i + 1]
                    break
            i += 1


# ---------------------------------------------------------------------------
# Recursive dependency chain traversal
# ---------------------------------------------------------------------------

_MAX_CHAIN_DEPTH = 10


def _fqn_to_file_resolve(fqn: str, src_root: Path) -> Optional[Path]:
    """Resolve FQN to source file: exact → *Impl → package search."""
    if not fqn or not src_root:
        return None
    f = src_root / (fqn.replace(".", "/") + ".java")
    if f.exists():
        return f
    f2 = src_root / ((fqn + "Impl").replace(".", "/") + ".java")
    if f2.exists():
        return f2
    parts = fqn.rsplit(".", 1)
    if len(parts) == 2:
        pkg_dir = src_root / parts[0].replace(".", "/")
        if pkg_dir.is_dir():
            for c in pkg_dir.rglob(f"*{parts[1]}Impl.java"):
                return c
    return None


def _collect_dependency_files(file_path: Path, src_root: Path,
                              visited: set, depth: int = 0) -> list[tuple[Path, str, int]]:
    """Recursively collect internal dependency files via DI (@Autowired) analysis.

    Follows Controller → Service → SubService → ... chain.
    Returns [(file_path, class_name, depth), ...].
    """
    if depth > _MAX_CHAIN_DEPTH or str(file_path) in visited:
        return []
    visited.add(str(file_path))

    result = [(file_path, file_path.stem, depth)]

    if not PARSER_AVAILABLE:
        return result

    try:
        from common_lib.inspector import MockTypeAnalyzer
        p = JavaParser()
        java_class = p.parse_file(file_path)
        analyzer = MockTypeAnalyzer(src_root)
        deps = analyzer.analyze(java_class)
    except Exception:
        return result

    for dep in deps:
        # Skip external types — they are leaf nodes (targets, not traversal candidates)
        if _is_external_by_classname(dep.name) or _is_http_client(dep.name):
            continue
        # Skip Mapper/Repository/Dao — MyBatis interfaces, no further Java deps
        if any(dep.name.endswith(s) for s in ("Mapper", "Repository", "Dao")):
            continue
        if not dep.fqn:
            continue
        dep_file = _fqn_to_file_resolve(dep.fqn, src_root)
        if dep_file and str(dep_file) not in visited:
            result.extend(_collect_dependency_files(dep_file, src_root, visited, depth + 1))

    return result


def _analyze_single_file(file_path: Path, src_root: Optional[Path]):
    """Analyze one Java file for static/new external calls. Returns (java_class, calls)."""
    if PARSER_AVAILABLE:
        p = JavaParser()
        java_class = p.parse_file(file_path)
    else:
        source = file_path.read_text(encoding="utf-8", errors="replace")
        java_class = _minimal_parse(source, file_path)

    if not java_class.source_code:
        java_class.source_code = file_path.read_text(encoding="utf-8", errors="replace")
    _enrich_empty_bodies(java_class)

    new_calls = _find_new_instance_externals(java_class.source_code, java_class.imports, java_class.methods)
    static_calls = _find_static_call_externals(java_class.source_code, java_class.imports, java_class.methods)
    di_calls = _find_di_external_calls(java_class)
    event_calls = _find_event_publish_calls(java_class)
    # 이벤트 발행 클라이언트가 di_component로도 잡혔다면 event_publish 쪽을 우선한다
    event_types = {c.type for c in event_calls}
    di_calls = [c for c in di_calls if c.type not in event_types]
    return java_class, _deduplicate(new_calls + static_calls + di_calls + event_calls)


def analyze_external_calls(file_path: Path, src_root: Optional[Path] = None, method_filter: str = None):
    """Analyze a Java file AND all its internal DI dependencies for non-DI external calls.

    Recursively follows the DI chain (Controller → Service → SubService → ...)
    and collects static method calls and new-instance external calls from every file.
    """
    if not src_root:
        src_root = _find_src_root(file_path)

    # 1. Collect all internal files in the dependency chain
    visited = set()
    if src_root:
        chain_files = _collect_dependency_files(file_path, src_root, visited)
    else:
        chain_files = [(file_path, file_path.stem, 0)]

    # 2. Scan each file for external calls
    all_calls: list[ExternalCall] = []
    seen_call_keys: set[tuple] = set()
    files_analyzed = []
    entry_class = None
    event_listeners: list = []

    for dep_file, dep_class, dep_depth in chain_files:
        java_class, calls = _analyze_single_file(dep_file, src_root)
        if dep_depth == 0 and entry_class is None:
            entry_class = java_class

        for lst in _find_event_listeners(java_class.source_code or ""):
            lst["class"] = java_class.name
            lst["file"] = str(dep_file)
            event_listeners.append(lst)

        files_analyzed.append({
            "class": java_class.name,
            "file": str(dep_file),
            "depth": dep_depth,
            "external_calls_found": len(calls),
        })

        for call in calls:
            # event_publish는 호출 지점(메서드)별로 구분해서 보존한다 —
            # (type, pattern)만으로 dedup하면 method_filter가 다른 메서드의 발행을 놓친다.
            if call.pattern == "event_publish":
                key = (call.type, call.pattern, call.variable_name,
                       java_class.name, call.location.get("method"))
            else:
                key = (call.type, call.pattern)
            if key in seen_call_keys:
                continue
            seen_call_keys.add(key)
            call.location["discovered_in"] = java_class.name
            call.location["discovered_depth"] = dep_depth
            all_calls.append(call)

    # 3. Deep inspection: trace each external call to verify HTTP usage
    if src_root:
        for call in all_calls:
            if call.pattern == "event_publish":
                continue  # HTTP가 아니므로 URL 추적 대상이 아니다
            inspection = _deep_inspect_class(call.fqn, call.type, src_root)
            call.deep_inspection = inspection

            if inspection.inspected and inspection.uses_http:
                call.wiremock_applicable = True
                call.url_source = inspection.url_source or "unknown"
                chain = " → ".join([call.type] + inspection.call_chain) if inspection.call_chain else call.type
                strategy = f"CONFIRMED HTTP via call chain: {chain}. "

                if inspection.url_properties:
                    props = ", ".join(inspection.url_properties)
                    strategy += (
                        f"url_source: {call.url_source} — override URL properties [{props}] "
                        f"to point to WireMock server."
                    )
                    if inspection.hardcoded_urls:
                        strategy += (
                            f" Additionally, hardcoded URL literal(s) found "
                            f"[{', '.join(inspection.hardcoded_urls)}] — these CANNOT be "
                            f"overridden via properties."
                        )
                elif inspection.hardcoded_urls:
                    urls = ", ".join(inspection.hardcoded_urls)
                    strategy += (
                        f"url_source: hardcoded — the target URL is a hardcoded literal [{urls}]; "
                        f"no property key exists, so it CANNOT be overridden via properties. "
                        f"Stub options: (1) verify whether the caller swallows exceptions "
                        f"(silent-failure catch block) — if so, the external call may be left "
                        f"unstubbed in tests; (2) redirect the host to WireMock via DNS/hosts "
                        f"or an HTTP proxy; (3) refactor the URL into a @Value property."
                    )
                    if inspection.swallows_exceptions:
                        strategy += (
                            " NOTE: exception-swallowing catch block detected — the external "
                            "failure does NOT propagate to the API response, so stubbing may be optional."
                        )
                else:
                    strategy += (
                        "url_source: unknown — no URL property key or hardcoded literal found; "
                        "trace the implementation manually to locate the target URL."
                    )

                if inspection.bypass_patterns:
                    strategy += (
                        f" NOTE: Server has bypass mechanism(s): "
                        f"{'; '.join(inspection.bypass_patterns)}. "
                        f"If bypass is active, WireMock may not be needed."
                    )
                call.wiremock_strategy = strategy

    # Filter by method if specified
    if method_filter:
        all_calls = [c for c in all_calls if c.location.get("method") == method_filter]

    # 3.5. 이벤트 발행이 있으면 프로젝트 전역에서 컨슈머(리스너)를 찾아 검증 지점을 알려준다.
    #      리스너는 보통 DI 체인 밖의 별도 @Component이므로 체인 스캔만으로는 놓친다.
    event_calls = [c for c in all_calls if c.pattern == "event_publish"]
    if event_calls and src_root:
        for jf in Path(src_root).rglob("*.java"):
            try:
                src_text = jf.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "Listener" not in src_text:
                continue
            for lst in _find_event_listeners(src_text):
                lst["class"] = jf.stem
                lst["file"] = str(jf)
                event_listeners.append(lst)

    seen_listeners = set()
    unique_listeners = []
    for lst in event_listeners:
        key = (lst.get("class"), lst.get("annotation"), tuple(lst.get("topics", [])))
        if key in seen_listeners:
            continue
        seen_listeners.add(key)
        unique_listeners.append(lst)

    result = {
        "class": entry_class.name if entry_class else file_path.stem,
        "package": entry_class.package if entry_class else "",
        "files_analyzed": files_analyzed,
        "max_depth_traversed": max((f["depth"] for f in files_analyzed), default=0),
        "external_calls": [asdict(c) for c in all_calls],
        "event_publishes": [asdict(c) for c in event_calls],
        "event_listeners": unique_listeners,
    }
    if event_calls:
        result["event_verification_required"] = True
        result["event_note"] = (
            "이벤트/메시지 발행이 탐지되었습니다. 이는 API의 관측 가능한 부수효과이므로 "
            "generate-tests의 '이벤트 발행 검증' 규칙에 따라 컨슈머로 페이로드를 단언하는 "
            "케이스를 반드시 생성하세요. 커버리지가 100%여도 페이로드 단언이 없으면 회귀를 잡지 못합니다."
        )
    if method_filter:
        result["method_filter"] = method_filter

    # Auto-save artifact to standard cache path
    class_name = result["class"]
    if class_name:
        artifact_dir = Path(".bbtg/artifacts/find-external-calls")
        artifact_dir.mkdir(parents=True, exist_ok=True)
        suffix = f"_{method_filter}" if method_filter else ""
        artifact_file = artifact_dir / f"{class_name}{suffix}.json"
        artifact_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] Artifact saved: {artifact_file}", file=sys.stderr)

    print(json.dumps(result, indent=2, ensure_ascii=False))


def _minimal_parse(source: str, file_path: Path):
    """Fallback parser when common_lib is not available."""
    from dataclasses import dataclass as dc, field as f

    @dc
    class MinJavaMethod:
        name: str = ""
        return_type: str = ""
        parameters: list = f(default_factory=list)
        modifiers: list = f(default_factory=list)
        is_public: bool = True
        start_line: int = 0
        end_line: int = 0
        body: str = ""
        annotations: list = f(default_factory=list)
        parameters_with_annotations: list = f(default_factory=list)

    @dc
    class MinJavaClass:
        name: str = ""
        package: str = ""
        path: Path = None
        imports: list = f(default_factory=list)
        methods: list = f(default_factory=list)
        source_code: str = ""

    pkg_match = re.search(r'package\s+([\w.]+)\s*;', source)
    pkg = pkg_match.group(1) if pkg_match else ""

    class_match = re.search(r'class\s+(\w+)', source)
    cls_name = class_match.group(1) if class_match else file_path.stem

    imports = re.findall(r'import\s+([\w.]+)\s*;', source)

    # Simple method body extraction
    method_pattern = re.compile(
        r'(?:public|private|protected)\s+\w+\s+(\w+)\s*\([^)]*\)[^{]*\{',
        re.MULTILINE
    )
    methods = []
    for m in method_pattern.finditer(source):
        name = m.group(1)
        start = m.start()
        # Find matching brace
        brace_count = 0
        body_start = source.index('{', m.start())
        i = body_start
        while i < len(source):
            if source[i] == '{':
                brace_count += 1
            elif source[i] == '}':
                brace_count -= 1
                if brace_count == 0:
                    break
            i += 1
        body = source[body_start:i+1]
        line_num = source[:start].count('\n') + 1
        methods.append(MinJavaMethod(
            name=name, body=body, start_line=line_num, end_line=line_num
        ))

    return MinJavaClass(
        name=cls_name, package=pkg, path=file_path,
        imports=imports, methods=methods, source_code=source
    )


# ---------------------------------------------------------------------------
# DI-based dependency analysis (absorbed from analyze-mock-targets)
# ---------------------------------------------------------------------------

# Well-known external types that should ALWAYS be mocked
_DI_EXTERNAL_TYPE_PATTERNS = {
    "RestTemplate", "WebClient", "FeignClient",
    "KafkaTemplate", "RabbitTemplate", "JmsTemplate",
    "AmazonS3", "SqsTemplate",
}
_DI_EXTERNAL_SUFFIX_PATTERNS = {"Adapter", "Adaptor", "Client", "Gateway", "Proxy"}
_DI_INTERNAL_SUFFIX_PATTERNS = {"Service", "Repository", "Mapper", "Dao"}


def _is_di_external_type(type_name: str) -> bool:
    if type_name in _DI_EXTERNAL_TYPE_PATTERNS:
        return True
    for suffix in _DI_EXTERNAL_SUFFIX_PATTERNS:
        if type_name.endswith(suffix):
            return True
    return False


def _di_test_strategy(type_name: str) -> tuple[str, str]:
    """DI 의존성 1건의 블랙박스 테스트 전략 라벨과 안내문.

    bbtg 블랙박스 원칙: 내부 bean 은 절대 mock 하지 않고(@MockBean 금지),
    외부 HTTP 연동은 WireMock 으로 스텁한다. 과거의 "MOCK/must_mock" 라벨은
    DI 컴포넌트(bean) 자체를 mock 하라는 뜻으로 오독되어 원칙과 충돌했다.

    이벤트/메시지 퍼블리셔(KafkaTemplate 류)는 HTTP 가 아니므로 WireMock 대상이
    아니다 — event_publish 계약(실제/임베디드 브로커 + 테스트 컨슈머 페이로드 단언)과
    일치하는 verify_via_broker_or_consumer 로 분류한다.
    """
    if _is_event_publisher_type(type_name):
        return (
            "verify_via_broker_or_consumer",
            f"{type_name} 은(는) 이벤트/메시지 퍼블리셔 — WireMock 대상이 아니며 "
            f"bean 을 mock 하지도 않는다. event_publish 계약대로 실제(또는 임베디드/"
            f"Testcontainers) 브로커를 띄우고 테스트 컨슈머로 발행 페이로드를 단언한다 "
            f"(generate-tests 테스트 유의미성 규칙 (8)). 토픽/목적지는 external_calls 의 "
            f"event_publish 항목(event_channel)을 참조.",
        )
    if _is_di_external_type(type_name):
        return (
            "stub_via_wiremock",
            f"{type_name} 은(는) 외부 연동 후보 — bean 을 mock 하지 말 것. "
            f"이 타입이 호출하는 외부 HTTP 를 WireMock 으로 스텁하고, "
            f"URL 프로퍼티(@Value 키)를 WireMock 서버 주소로 오버라이드한다. "
            f"실제 HTTP 사용 여부와 프로퍼티 키는 external_calls 항목의 "
            f"deep_inspection(url_properties/url_source)을 참조.",
        )
    return (
        "use_real_bean",
        f"{type_name} 은(는) 내부 컴포넌트 — 실제 bean 으로 동작시킨다 (mock 금지).",
    )


# [deprecated] 구 스키마 별칭 — 이미 배포된 소비자를 위한 하위 호환.
# 새 test_strategy 값에서 유도해 병기한다: stub_via_wiremock → MOCK("이 연동의
# 외부 HTTP 를 WireMock 으로 대체"라는 뜻으로만 읽을 것 — bean mocking 금지),
# use_real_bean/verify_via_broker_or_consumer → REAL. 신규 소비자는
# test_strategy/strategy_summary 를 사용한다.
_DI_STRATEGY_MOCK_ALIAS = {
    "stub_via_wiremock": "MOCK",
    "use_real_bean": "REAL",
    "verify_via_broker_or_consumer": "REAL",
}


def _fqn_to_file_di(fqn: str, src_root: Path):
    if not fqn:
        return None
    rel_path = fqn.replace(".", "/") + ".java"
    file_path = src_root / rel_path
    return file_path if file_path.exists() else None


def analyze_di_dependencies(file_path: Path, src_root=None):
    """Analyze DI-based dependencies (absorbed from analyze-mock-targets).

    Returns JSON with dependencies classified by black-box test strategy:
    stub_via_wiremock (외부 HTTP 연동 — WireMock 스텁 + URL 프로퍼티 오버라이드)
    또는 use_real_bean (내부 bean — 실제 구현으로 동작, mock 금지).
    """
    if not PARSER_AVAILABLE:
        return {"error": "common_lib not available"}

    from common_lib.inspector import MockTypeAnalyzer

    p = JavaParser()
    java_class = p.parse_file(file_path)

    if not src_root:
        src_root = _find_src_root(file_path)
    if not src_root:
        src_root = file_path.parent

    mock_analyzer = MockTypeAnalyzer(src_root)
    controller_deps = mock_analyzer.analyze(java_class)

    all_deps = []
    seen_types = set()

    for dep in controller_deps:
        strategy, strategy_note = _di_test_strategy(dep.name)
        dep_entry = {
            "type": dep.name,
            "fqn": dep.fqn,
            "source": str(dep.source),
            "is_interface": dep.is_interface,
            "field_name": dep.field_name,
            "depth": 0,
            "injected_via": java_class.name,
            "test_strategy": strategy,
            "strategy_note": strategy_note,
            # [deprecated] 별칭 — test_strategy 에서 유도 (하위 호환)
            "mock_recommendation": _DI_STRATEGY_MOCK_ALIAS[strategy],
        }
        all_deps.append(dep_entry)
        seen_types.add(dep.name)

    # Level 1: Service dependencies (1-depth traversal)
    for dep in controller_deps:
        if not dep.fqn or _is_di_external_type(dep.name):
            continue
        service_file = _fqn_to_file_di(dep.fqn, src_root)
        if not service_file:
            impl_fqn = dep.fqn + "Impl"
            service_file = _fqn_to_file_di(impl_fqn, src_root)
            if not service_file and dep.fqn:
                pkg_path = "/".join(dep.fqn.rsplit(".", 1)[0].split("."))
                pkg_dir = src_root / pkg_path
                if pkg_dir.is_dir():
                    for f in pkg_dir.rglob(f"*{dep.name}Impl.java"):
                        service_file = f
                        break
        if not service_file:
            continue
        try:
            service_class = p.parse_file(service_file)
        except Exception:
            continue
        service_deps = mock_analyzer.analyze(service_class)
        for sdep in service_deps:
            if sdep.name in seen_types:
                continue
            seen_types.add(sdep.name)
            sstrategy, sstrategy_note = _di_test_strategy(sdep.name)
            all_deps.append({
                "type": sdep.name,
                "fqn": sdep.fqn,
                "source": str(sdep.source),
                "is_interface": sdep.is_interface,
                "field_name": sdep.field_name,
                "depth": 1,
                "injected_via": service_class.name,
                "test_strategy": sstrategy,
                "strategy_note": sstrategy_note,
                # [deprecated] 별칭 — test_strategy 에서 유도 (하위 호환)
                "mock_recommendation": _DI_STRATEGY_MOCK_ALIAS[sstrategy],
            })

    return {
        "class": java_class.name,
        "package": java_class.package,
        "dependencies": all_deps,
        "strategy_summary": {
            "stub_via_wiremock": [d["type"] for d in all_deps
                                  if d["test_strategy"] == "stub_via_wiremock"],
            "use_real_bean": [d["type"] for d in all_deps
                              if d["test_strategy"] == "use_real_bean"],
            "verify_via_broker_or_consumer": [
                d["type"] for d in all_deps
                if d["test_strategy"] == "verify_via_broker_or_consumer"],
        },
        # [deprecated] 구 스키마 별칭 — strategy_summary 에서 유도 (하위 호환).
        # must_mock = stub_via_wiremock, real = use_real_bean + 브로커 검증 전략.
        "mock_summary": {
            "must_mock": [d["type"] for d in all_deps
                          if d["mock_recommendation"] == "MOCK"],
            "real": [d["type"] for d in all_deps
                     if d["mock_recommendation"] == "REAL"],
        }
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Detect external calls in Java source files (non-DI + optional DI analysis)"
    )
    parser.add_argument("--file", required=True, help="Path to Java file")
    parser.add_argument("--method", required=False, help="Filter external calls to a single handler method")
    parser.add_argument("--src-root", required=False, help="Source root directory")
    parser.add_argument("--include-di-analysis", action="store_true",
                        help="Include DI-based dependency analysis (absorbed from analyze-mock-targets)")
    from common_lib import build_cli      # 4d P-11: --layout 은 build_cli 하나
    build_cli.add_layout_arg(parser)
    args = parser.parse_args()
    try:
        _ACTIVE_LAYOUT = build_cli.layout_from_args(_project_root_of(Path(args.file)), args)
    except ValueError as exc:
        parser.error(str(exc))

    src_root = Path(args.src_root) if args.src_root else None
    analyze_external_calls(Path(args.file), src_root, method_filter=args.method)

    if args.include_di_analysis:
        di_result = analyze_di_dependencies(Path(args.file), src_root)
        print("\n--- DI Dependencies ---")
        print(json.dumps(di_result, indent=2, ensure_ascii=False))
