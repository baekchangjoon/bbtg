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
    pattern: str  # "new_instance", "static_call", "http_client", "di_component"
    variable_name: Optional[str]
    methods_called: list[str] = field(default_factory=list)
    location: dict = field(default_factory=dict)
    url_source: str = ""  # "property" | "hardcoded" | "property+hardcoded" | "unknown"
    mockable_with_di: bool = False
    recommendation: str = ""
    wiremock_applicable: bool = False
    wiremock_strategy: str = ""
    deep_inspection: Optional[DeepInspectionResult] = None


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


def _find_src_root(file_path: Path) -> Optional[Path]:
    """Find the src/main/java root from a file path."""
    for parent in file_path.parents:
        if parent.name == "java" and parent.parent.name == "main":
            return parent
    return None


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
                location={"method": method.name, "line": method.start_line},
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
                location={"method": method.name, "line": method.start_line},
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

        fqn = _resolve_fqn(base_type, imports)

        # Collect methods called on the injected field across all method bodies
        methods_called: list[str] = []
        location: dict = {}
        for method in java_class.methods:
            if not method.body:
                continue
            called = _find_methods_called_on_var(method.body, field_name)
            if called and not location:
                location = {"method": method.name, "line": method.start_line}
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
    return java_class, _deduplicate(new_calls + static_calls + di_calls)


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

    for dep_file, dep_class, dep_depth in chain_files:
        java_class, calls = _analyze_single_file(dep_file, src_root)
        if dep_depth == 0 and entry_class is None:
            entry_class = java_class

        files_analyzed.append({
            "class": java_class.name,
            "file": str(dep_file),
            "depth": dep_depth,
            "external_calls_found": len(calls),
        })

        for call in calls:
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

    result = {
        "class": entry_class.name if entry_class else file_path.stem,
        "package": entry_class.package if entry_class else "",
        "files_analyzed": files_analyzed,
        "max_depth_traversed": max((f["depth"] for f in files_analyzed), default=0),
        "external_calls": [asdict(c) for c in all_calls],
    }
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


def _fqn_to_file_di(fqn: str, src_root: Path):
    if not fqn:
        return None
    rel_path = fqn.replace(".", "/") + ".java"
    file_path = src_root / rel_path
    return file_path if file_path.exists() else None


def analyze_di_dependencies(file_path: Path, src_root=None):
    """Analyze DI-based dependencies (absorbed from analyze-mock-targets).

    Returns JSON with dependencies classified as MOCK (external) or REAL (internal).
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
        dep_entry = {
            "type": dep.name,
            "fqn": dep.fqn,
            "source": str(dep.source),
            "is_interface": dep.is_interface,
            "field_name": dep.field_name,
            "depth": 0,
            "injected_via": java_class.name,
            "mock_recommendation": "MOCK" if _is_di_external_type(dep.name) else "REAL",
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
            all_deps.append({
                "type": sdep.name,
                "fqn": sdep.fqn,
                "source": str(sdep.source),
                "is_interface": sdep.is_interface,
                "field_name": sdep.field_name,
                "depth": 1,
                "injected_via": service_class.name,
                "mock_recommendation": "MOCK" if _is_di_external_type(sdep.name) else "REAL",
            })

    return {
        "class": java_class.name,
        "package": java_class.package,
        "dependencies": all_deps,
        "mock_summary": {
            "must_mock": [d["type"] for d in all_deps if d["mock_recommendation"] == "MOCK"],
            "real": [d["type"] for d in all_deps if d["mock_recommendation"] == "REAL"],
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
    args = parser.parse_args()

    src_root = Path(args.src_root) if args.src_root else None
    analyze_external_calls(Path(args.file), src_root, method_filter=args.method)

    if args.include_di_analysis:
        di_result = analyze_di_dependencies(Path(args.file), src_root)
        print("\n--- DI Dependencies ---")
        print(json.dumps(di_result, indent=2, ensure_ascii=False))
