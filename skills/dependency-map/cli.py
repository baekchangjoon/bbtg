#!/usr/bin/env python3
"""
dependency-map: Controller의 전체 의존성 트리를 정적 분석하여 마크다운 산출물로 저장.
Controller → Service → DataAccess(Mapper/Repository) → SQL/Query → DB 테이블 경로를 추적.
MyBatis(XML Mapper)와 JPA(Repository @Query / derived query) 모두 지원.
"""
from __future__ import annotations


import argparse
import json
import re
import sys
from pathlib import Path
from dataclasses import dataclass, field

# Add common_lib to path
_plugin_root = Path(__file__).resolve().parent.parent.parent  # bbtg plugin root
sys.path.append(str(_plugin_root / "skills"))

from common_lib.source_parser import JavaParser, JavaClass, JavaMethod
from common_lib.inspector import resolve_same_package_fqn
from common_lib.entry_point import load_batch_map
from common_lib.sql_tables import (  # noqa: E402
    TableInfo, MapperSqlInfo, find_src_root, find_mapper_root, fqn_to_file, find_mybatis_sql,
    extract_tables_from_sql, extract_columns_for_table, extract_insert_columns,
    extract_update_columns, _detect_query_type, _extract_tables_from_jpql, _resolve_entity_table_name,
)


def resolve_type_fqn(type_name: str, owner_class: JavaClass, src_root: Path) -> str:
    """참조 타입의 FQN을 해석한다: import → 같은 패키지(소스 디렉토리 기준) (D9).

    import 문이 없는 타입은 같은 패키지의 타입이다. import만 보던 기존 구현은
    컨트롤러와 서비스가 한 패키지에 있는 프로젝트에서 FQN을 못 만들어
    의존성 트리(Service/Mapper/SQL/테이블)가 통째로 비었다.
    """
    base = (type_name or "").split("<")[0].replace("[]", "").strip()
    if not base:
        return ""
    for imp in (getattr(owner_class, "imports", None) or []):
        if imp.endswith(f".{base}"):
            return imp
    return resolve_same_package_fqn(
        base, getattr(owner_class, "package", "") or "", src_root) or ""


# ---------------------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------------------

@dataclass
class DataAccessCallInfo:
    """Unified data access call info for both MyBatis Mapper and JPA Repository."""
    dao_class: str          # class name (e.g. UserMapper, UserRepository)
    method_name: str
    dao_fqn: str = ""
    dao_type: str = ""      # "mybatis" or "jpa"
    sql_info: MapperSqlInfo | None = None


# Keep backward-compatible alias
MapperCallInfo = DataAccessCallInfo


@dataclass
class ServiceCallInfo:
    service_class: str
    method_name: str
    service_fqn: str = ""
    data_access_calls: list[DataAccessCallInfo] = field(default_factory=list)
    sub_service_calls: list = field(default_factory=list)  # list[ServiceCallInfo] (recursive)

    @property
    def mapper_calls(self) -> list[DataAccessCallInfo]:
        """Backward-compatible alias."""
        return self.data_access_calls

    @mapper_calls.setter
    def mapper_calls(self, value):
        self.data_access_calls = value

    def all_data_access_calls_flat(self) -> list[DataAccessCallInfo]:
        """Recursively collect all data access calls from this and sub-calls."""
        result = list(self.data_access_calls)
        for sub in self.sub_service_calls:
            result.extend(sub.all_data_access_calls_flat())
        return result


@dataclass
class StaticCallInfo:
    class_name: str
    method_name: str
    fqn: str = ""
    has_external_http: bool = False
    note: str = ""


@dataclass
class CryptoCallInfo:
    """암복호화 패턴 정보."""
    location: str = ""          # 발견 위치: "ClassName.methodName"
    algorithm: str = ""         # AES256, AES128, RSA, etc.
    operation: str = ""         # encrypt, decrypt, encode, decode
    encoding: str = ""          # Base64, Hex, etc.
    key_source: str = ""        # 키 출처: "partnerModel.getEnc_key() → PARTNER.ENC_KEY"
    affected_params: list[str] = field(default_factory=list)  # 영향받는 파라미터
    direction: str = ""         # client→server (decrypt), server→client (encrypt)
    raw_pattern: str = ""       # 원본 코드 패턴 (매칭된 라인)
    depth: str = ""             # controller, service, util


@dataclass
class EndpointInfo:
    http_method: str
    path: str
    handler_method: str
    service_calls: list[ServiceCallInfo] = field(default_factory=list)
    static_calls: list[StaticCallInfo] = field(default_factory=list)
    new_instance_calls: list[StaticCallInfo] = field(default_factory=list)
    external_calls: list[dict] = field(default_factory=list)
    crypto_calls: list[CryptoCallInfo] = field(default_factory=list)


# ---------------------------------------------------------------------------
# Parser helpers
# ---------------------------------------------------------------------------

def detect_orm_type(src_root: Path) -> str:
    """Auto-detect ORM type by scanning for MyBatis XML or JPA Repository patterns.
    Returns: 'mybatis', 'jpa', or 'both'."""
    has_mybatis = False
    has_jpa = False

    # Check for MyBatis XML mapper files
    mapper_root = find_mapper_root(src_root)
    if mapper_root.exists():
        for xml_file in mapper_root.rglob("*.xml"):
            try:
                content = xml_file.read_text(encoding="utf-8")
                if 'namespace' in content and ('<select' in content or '<insert' in content):
                    has_mybatis = True
                    break
            except Exception:
                continue

    # Check for JPA Repository interfaces
    for java_file in src_root.rglob("*.java"):
        try:
            content = java_file.read_text(encoding="utf-8")
        except Exception:
            continue
        if re.search(r'extends\s+(?:JpaRepository|CrudRepository|PagingAndSortingRepository)', content):
            has_jpa = True
            break

    if has_mybatis and has_jpa:
        return "both"
    elif has_jpa:
        return "jpa"
    return "mybatis"


# ---------------------------------------------------------------------------
# Endpoint extraction
# ---------------------------------------------------------------------------

def extract_endpoints(java_class: JavaClass) -> list[EndpointInfo]:
    """Extract REST endpoints from controller class."""
    # Class-level @RequestMapping prefix
    class_prefix = ""
    for ann in java_class.annotations:
        m = re.search(r'@RequestMapping\s*\(\s*(?:value\s*=\s*)?["\']([^"\']+)["\']', ann)
        if m:
            class_prefix = m.group(1)

    endpoints = []
    for method in java_class.methods:
        for ann in method.annotations:
            http_method = None
            path = ""

            if "@RequestMapping" in ann:
                # Extract method
                mm = re.search(r'method\s*=\s*RequestMethod\.(\w+)', ann)
                if mm:
                    http_method = mm.group(1)
                else:
                    http_method = "GET"
                # Extract path
                pm = re.search(r'value\s*=\s*["\']([^"\']+)["\']', ann)
                if pm:
                    path = pm.group(1)
            elif "@GetMapping" in ann:
                http_method = "GET"
                pm = re.search(r'["\']([^"\']+)["\']', ann)
                if pm:
                    path = pm.group(1)
            elif "@PostMapping" in ann:
                http_method = "POST"
                pm = re.search(r'["\']([^"\']+)["\']', ann)
                if pm:
                    path = pm.group(1)
            elif "@PutMapping" in ann:
                http_method = "PUT"
                pm = re.search(r'["\']([^"\']+)["\']', ann)
                if pm:
                    path = pm.group(1)
            elif "@DeleteMapping" in ann:
                http_method = "DELETE"
                pm = re.search(r'["\']([^"\']+)["\']', ann)
                if pm:
                    path = pm.group(1)

            if http_method:
                full_path = class_prefix + path
                endpoints.append(EndpointInfo(
                    http_method=http_method,
                    path=full_path,
                    handler_method=method.name,
                ))
    return endpoints


# ---------------------------------------------------------------------------
# Service call extraction
# ---------------------------------------------------------------------------

def extract_service_calls(method: JavaMethod, java_class: JavaClass) -> list[ServiceCallInfo]:
    """Extract service method calls from a controller method body."""
    if not method.body:
        return []

    # Get @Autowired fields
    service_fields = {}
    for fname, ftype in java_class.fields:
        if any(kw in ftype for kw in ("Service", "Mapper", "Repository", "Dao", "DAO")):
            service_fields[fname] = ftype

    calls = []
    # Pattern: fieldName.methodName(...)
    for fname, ftype in service_fields.items():
        pattern = rf'{re.escape(fname)}\.(\w+)\s*\('
        for m in re.finditer(pattern, method.body):
            calls.append(ServiceCallInfo(
                service_class=ftype,
                method_name=m.group(1),
            ))

    return calls


# static/new 수집 공통: 진짜 프로젝트 의존성이 아닌 JDK/프레임워크 타입
_COMMON_SKIP_TYPES = frozenset((
    "String", "Integer", "Long", "Double", "Boolean",
    "Map", "List", "Set", "Arrays", "Collections",
    "HashMap", "ArrayList", "HashSet", "LinkedList",
    "Date", "Calendar", "System", "Math", "Objects", "Optional",
    "ContentType", "RestAssured", "Exception", "RuntimeException",
    "StringBuilder", "StringBuffer", "BigDecimal", "BigInteger",
    "Log", "Reader", "Builder", "Param", "Maker",
    "ObjectMapper", "TypeReference",
    "ResponseEntity",
))


def extract_static_calls(method: JavaMethod, java_class: JavaClass = None) -> list[StaticCallInfo]:
    """Extract static method calls from method body."""
    if not method.body:
        return []

    # Build set of known field names (instance variables) to exclude
    field_names = set()
    if java_class:
        for fname, ftype in java_class.fields:
            field_names.add(fname)
            # Also add UPPER_CASE constant names
            field_names.add(fname.upper())

    calls = []
    # Pattern: ClassName.methodName(...)
    # 수신자는 독립된 대문자 시작 식별자여야 한다. 좌측 경계가 없으면
    # orderRequest.getPartnerId() 같은 소문자 시작 변수의 인스턴스 호출이
    # 식별자 내부의 대문자 부분 문자열("Request")로 오매칭돼 [Static]으로
    # 오분류된다.
    pattern = r'(?<![\w$])([A-Z]\w+)\.(\w+)\s*\('
    seen = set()
    for m in re.finditer(pattern, method.body):
        cls_name = m.group(1)
        meth_name = m.group(2)

        # 매치 직전 문자가 '.'이고 수신자가 ALL_CAPS면 enum/상수 체인
        # (OrderStatus.CANCELLED.equals(...))이므로 static 호출로 보지 않는다.
        # 선행 '.' 없는 ALL_CAPS(UUID.randomUUID())와 FQN 끝 CamelCase
        # (com.example.util.StringUtil.trim())는 유지한다.
        if (m.start() > 0 and method.body[m.start() - 1] == '.'
                and re.fullmatch(r'[A-Z][A-Z0-9_]*', cls_name)):
            continue

        key = f"{cls_name}.{meth_name}"
        if key in seen:
            continue
        seen.add(key)

        # Skip if cls_name is a known field name (instance method call, not static)
        if cls_name in field_names:
            continue

        # Skip common JDK / framework types (not real static calls)
        if cls_name in _COMMON_SKIP_TYPES:
            continue

        calls.append(StaticCallInfo(
            class_name=cls_name,
            method_name=meth_name,
        ))

    return calls


def extract_new_instance_calls(method: JavaMethod,
                               java_class: JavaClass = None) -> list[StaticCallInfo]:
    """비-DI 인스턴스 생성 호출을 [New] 분류로 수집한다 (N1).

    기존 [Static] 수집(extract_static_calls)은 `ClassName.method(` 수신자만 보므로
    `new AES256Api().decrypt(...)` 같은 체인 호출과
    `SmsAdapter s = new SmsAdapter(); s.send(...)` 같은 변수 대입형 호출이
    의존성 트리에서 통째로 빠졌다 (독푸딩 실측: OrderController 42행 누락).

    수집 형태:
    1. 체인 호출: `new X(...).m(...)` — 생성자 인자는 중첩 괄호가 없는 단순형만 매칭
    2. 변수 대입형: `x = new X(...);` 이후 같은 본문의 `x.m(...)` 호출

    메서드 호출이 하나도 없는 단순 생성(DTO 조립 등)은 수집하지 않는다.
    """
    body = method.body
    if not body:
        return []

    calls = []
    seen = set()

    def _add(cls_name: str, meth_name: str):
        if cls_name in _COMMON_SKIP_TYPES:
            return
        key = f"{cls_name}.{meth_name}"
        if key in seen:
            return
        seen.add(key)
        calls.append(StaticCallInfo(class_name=cls_name, method_name=meth_name,
                                    note="new_instance"))

    # 1. 체인 호출: new X(...).m( — 제네릭 표기(new X<>()/new X<String>())도 허용
    for m in re.finditer(r'new\s+([A-Z]\w+)\s*(?:<[^<>]*>)?\s*\(([^()]*)\)\s*\.\s*(\w+)\s*\(', body):
        _add(m.group(1), m.group(3))

    # 2. 변수 대입형: x = new X(...); ... x.m( — 제네릭 표기도 허용
    for m in re.finditer(r'(\w+)\s*=\s*new\s+([A-Z]\w+)\s*(?:<[^<>]*>)?\s*\(', body):
        var_name, cls_name = m.group(1), m.group(2)
        if cls_name in _COMMON_SKIP_TYPES:
            continue
        for call in re.finditer(rf'\b{re.escape(var_name)}\.(\w+)\s*\(', body):
            _add(cls_name, call.group(1))

    return calls


# ---------------------------------------------------------------------------
# Crypto pattern detection
# ---------------------------------------------------------------------------

# Regex patterns for crypto class instantiation and method calls
_CRYPTO_CLASS_PATTERNS = re.compile(
    r'new\s+(AES256Api|AES128Api|AES256Util|AES128Util|AESUtil|RSAUtil|'
    r'CryptoUtil|EncryptUtil|DecryptUtil|CipherUtil|SEED128|ARIA128|'
    r'SHA256Util|HmacUtil)\s*\(',
    re.IGNORECASE,
)

_CRYPTO_CIPHER_PATTERN = re.compile(
    r'Cipher\.getInstance\s*\(\s*["\']([^"\']+)["\']',
)

_CRYPTO_METHOD_PATTERNS = re.compile(
    r'(\w+)\.(encrypt|decrypt|doFinal|encryptAES|decryptAES|'
    r'aesEncrypt|aesDecrypt|rsaEncrypt|rsaDecrypt|encode|decode)\s*\(',
    re.IGNORECASE,
)

_BASE64_PATTERNS = re.compile(
    r'(Base64)\.(decodeBase64|encodeBase64|getEncoder|getDecoder|'
    r'encode|decode|encodeToString)\s*\(',
)

_KEY_SOURCE_PATTERNS = re.compile(
    r'(\w+)\.(getEnc_key|getEncKey|getSecretKey|getApiKey|'
    r'getPrivateKey|getPublicKey|get_enc_key|getKey)\s*\(\s*\)',
)

_PARAM_DECRYPT_PATTERN = re.compile(
    r'(\w+)\s*=\s*(?:new\s+\w+\(\)\s*\.\s*)?(?:decrypt|decryptAES|aesDecrypt)\s*\(\s*(\w+)',
)

_PARAM_ENCRYPT_PATTERN = re.compile(
    r'(\w+)\s*=\s*(?:new\s+\w+\(\)\s*\.\s*)?(?:encrypt|encryptAES|aesEncrypt)\s*\(\s*(\w+)',
)

# Also match: var = obj.decrypt(param, key) where obj is a local variable
_PARAM_DECRYPT_VIA_VAR_PATTERN = re.compile(
    r'(\w+)\s*=\s*(\w+)\s*\.\s*(?:decrypt|decryptAES|aesDecrypt)\s*\(\s*(\w+)',
)

_PARAM_ENCRYPT_VIA_VAR_PATTERN = re.compile(
    r'(\w+)\s*=\s*(\w+)\s*\.\s*(?:encrypt|encryptAES|aesEncrypt)\s*\(\s*(\w+)',
)


def extract_crypto_calls(method: JavaMethod, class_name: str,
                         depth: str = "controller") -> list[CryptoCallInfo]:
    """Extract encryption/decryption patterns from a method body.

    Detects:
    - new AES256Api() / Cipher.getInstance("AES") instantiation
    - .encrypt() / .decrypt() / .doFinal() calls
    - Base64 encode/decode calls
    - Key source (e.g., partnerModel.getEnc_key())
    - Affected parameter names (variable being encrypted/decrypted)
    """
    if not method.body:
        return []

    body = method.body
    location = f"{class_name}.{method.name}"
    calls: list[CryptoCallInfo] = []

    # --- 1. Detect crypto class instantiation ---
    algorithms_found: list[str] = []
    for m in _CRYPTO_CLASS_PATTERNS.finditer(body):
        crypto_class = m.group(1)
        algo = "AES256" if "256" in crypto_class else \
               "AES128" if "128" in crypto_class else \
               "RSA" if "RSA" in crypto_class.upper() else \
               "SEED128" if "SEED" in crypto_class.upper() else \
               "ARIA128" if "ARIA" in crypto_class.upper() else \
               "SHA256" if "SHA" in crypto_class.upper() else \
               "HMAC" if "HMAC" in crypto_class.upper() else \
               crypto_class
        algorithms_found.append(algo)

    # Cipher.getInstance("AES") pattern
    for m in _CRYPTO_CIPHER_PATTERN.finditer(body):
        cipher_algo = m.group(1)  # e.g., "AES", "AES/ECB/PKCS5Padding"
        algo = cipher_algo.split("/")[0].upper()
        algorithms_found.append(algo)

    # --- 2. Detect encrypt/decrypt method calls ---
    operations_found: list[tuple[str, str]] = []  # (variable, operation)
    for m in _CRYPTO_METHOD_PATTERNS.finditer(body):
        obj_name = m.group(1)
        op = m.group(2).lower()
        if op in ("encode", "decode"):
            continue  # handled separately as encoding
        if op == "dofinal":
            op = "encrypt/decrypt"
        operations_found.append((obj_name, op))

    # --- 3. Detect Base64 encoding ---
    encodings_found: list[str] = []
    for m in _BASE64_PATTERNS.finditer(body):
        encodings_found.append("Base64")

    # --- 4. Detect key source ---
    key_sources: list[str] = []
    for m in _KEY_SOURCE_PATTERNS.finditer(body):
        obj = m.group(1)
        getter = m.group(2)
        key_sources.append(f"{obj}.{getter}()")

    # --- 5. Detect affected parameters (decrypt direction) ---
    decrypt_params: list[str] = []
    # Pattern 1: var = new AES256Api().decrypt(var, key)
    for m in _PARAM_DECRYPT_PATTERN.finditer(body):
        param_name = m.group(1)
        decrypt_params.append(param_name)
    # Pattern 2: var = obj.decrypt(var, key) where obj is a local variable
    for m in _PARAM_DECRYPT_VIA_VAR_PATTERN.finditer(body):
        param_name = m.group(1)
        if param_name not in decrypt_params:
            decrypt_params.append(param_name)

    # Also detect params from request.getParameter() that are later decrypted
    request_params = set()
    for m in re.finditer(r'(\w+)\s*=\s*request\.getParameter\s*\(\s*["\'](\w+)["\']\s*\)', body):
        request_params.add(m.group(1))  # variable name
    # Cross-reference: if a request param variable appears in decrypt_params, keep it
    # If decrypt_params is empty but we found crypto operations, check if request params
    # are used as arguments to decrypt calls
    if not decrypt_params and request_params:
        for rp in request_params:
            # Check if this request param is passed to a decrypt-like call
            if re.search(rf'\.(?:decrypt|decryptAES|aesDecrypt)\s*\(\s*{re.escape(rp)}\b', body):
                decrypt_params.append(rp)

    encrypt_params: list[str] = []
    # Pattern 1: var = new AES256Api().encrypt(param, key)
    for m in _PARAM_ENCRYPT_PATTERN.finditer(body):
        param_name = m.group(2)  # source param being encrypted
        encrypt_params.append(param_name)
    # Pattern 2: var = obj.encrypt(param, key)
    for m in _PARAM_ENCRYPT_VIA_VAR_PATTERN.finditer(body):
        param_name = m.group(3)  # source param being encrypted
        if param_name not in encrypt_params:
            encrypt_params.append(param_name)

    # --- 6. Build CryptoCallInfo entries ---
    if not algorithms_found and not operations_found and not encodings_found:
        return []

    # Group decrypt operations
    if any(op in ("decrypt", "decryptaes", "aesdecrypt", "encrypt/decrypt")
           for _, op in operations_found):
        algo = algorithms_found[0] if algorithms_found else "UNKNOWN"
        encoding = encodings_found[0] if encodings_found else ""
        key_src = key_sources[0] if key_sources else ""
        calls.append(CryptoCallInfo(
            location=location,
            algorithm=algo,
            operation="decrypt",
            encoding=encoding,
            key_source=key_src,
            affected_params=decrypt_params if decrypt_params else [],
            direction="client→server",
            raw_pattern=f"new {algo}Api().decrypt(...)",
            depth=depth,
        ))

    # Group encrypt operations
    if any(op in ("encrypt", "encryptaes", "aesencrypt", "encrypt/decrypt")
           for _, op in operations_found):
        algo = algorithms_found[0] if algorithms_found else "UNKNOWN"
        encoding = encodings_found[0] if encodings_found else ""
        key_src = key_sources[0] if key_sources else ""
        calls.append(CryptoCallInfo(
            location=location,
            algorithm=algo,
            operation="encrypt",
            encoding=encoding,
            key_source=key_src,
            affected_params=encrypt_params if encrypt_params else [],
            direction="server→client",
            raw_pattern=f"new {algo}Api().encrypt(...)",
            depth=depth,
        ))

    # If only Base64 encoding found (no encrypt/decrypt), still record it
    if encodings_found and not operations_found:
        calls.append(CryptoCallInfo(
            location=location,
            algorithm="",
            operation="encode/decode",
            encoding="Base64",
            key_source="",
            affected_params=[],
            direction="bidirectional",
            raw_pattern="Base64.encode/decode",
            depth=depth,
        ))

    return calls


def extract_crypto_from_service(service_fqn: str, service_method: str,
                                 src_root: Path, parser: JavaParser,
                                 _visited: set = None) -> list[CryptoCallInfo]:
    """Recursively extract crypto patterns from Service call chain.

    Traces: Service method → internal methods → sub-service methods.
    """
    if _visited is None:
        _visited = set()

    visit_key = f"{service_fqn}.{service_method}"
    if visit_key in _visited:
        return []
    _visited.add(visit_key)

    service_file = fqn_to_file(service_fqn, src_root)
    if not service_file:
        return []

    try:
        service_class = parser.parse_file(service_file)
    except Exception:
        return []

    target_method = None
    for m in service_class.methods:
        if m.name == service_method:
            target_method = m
            break

    if not target_method or not target_method.body:
        return []

    class_name = service_fqn.split(".")[-1] if service_fqn else ""
    calls = extract_crypto_calls(target_method, class_name, depth="service")

    # Recurse into internal method calls
    field_names = {fname for fname, _ in service_class.fields}
    all_method_names = {m.name for m in service_class.methods}
    skip_names = {"if", "for", "while", "switch", "catch", "return",
                  "new", "throw", "super", "log", "logger"}

    for m in re.finditer(r'(?:this\.)?(\w+)\s*\(', target_method.body):
        called_name = m.group(1)
        if called_name == service_method or called_name in field_names:
            continue
        if called_name not in all_method_names or called_name in skip_names:
            continue
        sub_calls = extract_crypto_from_service(
            service_fqn, called_name, src_root, parser, _visited
        )
        calls.extend(sub_calls)

    # Recurse into cross-service DI calls
    svc_fields = {}
    for fname, ftype in service_class.fields:
        if any(kw in ftype for kw in ("Service",)) and not _is_data_access_field(ftype):
            svc_fields[fname] = ftype

    for fname, ftype in svc_fields.items():
        pattern = rf'{re.escape(fname)}\.(\w+)\s*\('
        for m in re.finditer(pattern, target_method.body):
            svc_method_name = m.group(1)
            svc_fqn = resolve_type_fqn(ftype, service_class, src_root)
            if svc_fqn:
                sub_calls = extract_crypto_from_service(
                    svc_fqn, svc_method_name, src_root, parser, _visited
                )
                calls.extend(sub_calls)

    return calls


# ---------------------------------------------------------------------------
# Data access resolution (MyBatis + JPA)
# ---------------------------------------------------------------------------

def _is_data_access_field(ftype: str) -> str:
    """Determine if a field type is a data access layer component.
    Returns: 'mybatis', 'jpa', or '' (not a data access field)."""
    if "Mapper" in ftype:
        return "mybatis"
    if "Repository" in ftype or "Dao" in ftype or "DAO" in ftype:
        return "jpa"
    return ""


def resolve_data_access_calls(service_fqn: str, service_method: str,
                               src_root: Path, mapper_root: Path,
                               parser: JavaParser, orm_type: str = "auto",
                               _visited: set = None) -> list[DataAccessCallInfo]:
    """Trace Service method → Mapper/Repository → SQL/Query → Tables.
    Supports both MyBatis XML and JPA Repository patterns.
    Recursively traces internal method calls within the same class."""
    if _visited is None:
        _visited = set()

    # Prevent infinite recursion
    visit_key = f"{service_fqn}.{service_method}"
    if visit_key in _visited:
        return []
    _visited.add(visit_key)

    service_file = fqn_to_file(service_fqn, src_root)
    if not service_file:
        return []

    try:
        service_class = parser.parse_file(service_file)
    except Exception:
        return []

    # Find the target method
    target_method = None
    for m in service_class.methods:
        if m.name == service_method:
            target_method = m
            break

    if not target_method or not target_method.body:
        return []

    # Find data access fields in service (Mapper, Repository, Dao)
    da_fields = {}
    for fname, ftype in service_class.fields:
        da_type = _is_data_access_field(ftype)
        if da_type:
            da_fields[fname] = (ftype, da_type)

    # Find DI service fields (for cross-service calls)
    svc_fields = {}
    for fname, ftype in service_class.fields:
        if any(kw in ftype for kw in ("Service",)) and not _is_data_access_field(ftype):
            svc_fields[fname] = ftype

    calls = []

    # 1. Direct data access field calls (Mapper/Repository)
    for fname, (ftype, da_type) in da_fields.items():
        pattern = rf'{re.escape(fname)}\.(\w+)\s*\('
        for m in re.finditer(pattern, target_method.body):
            da_method = m.group(1)

            # Resolve FQN (import → 같은 패키지, D9)
            da_fqn = resolve_type_fqn(ftype, service_class, src_root)

            # Determine actual ORM type for this field
            effective_type = da_type
            if orm_type != "auto" and orm_type != "both":
                effective_type = orm_type

            sql_info = None
            if effective_type == "mybatis":
                sql_info = find_mybatis_sql(da_fqn, da_method, mapper_root)
            elif effective_type == "jpa":
                sql_info = find_jpa_query(da_fqn, da_method, src_root, parser)

            # If auto/both and first attempt failed, try the other
            if sql_info is None and (orm_type == "auto" or orm_type == "both"):
                if effective_type == "mybatis":
                    sql_info = find_jpa_query(da_fqn, da_method, src_root, parser)
                    if sql_info:
                        effective_type = "jpa"
                elif effective_type == "jpa":
                    sql_info = find_mybatis_sql(da_fqn, da_method, mapper_root)
                    if sql_info:
                        effective_type = "mybatis"

            calls.append(DataAccessCallInfo(
                dao_class=ftype,
                method_name=da_method,
                dao_fqn=da_fqn,
                dao_type=effective_type,
                sql_info=sql_info,
            ))

    # 2. Internal method calls within the same class (recursive)
    # Build set of known field names to exclude from internal method detection
    field_names = {fname for fname, _ in service_class.fields}
    all_method_names = {m.name for m in service_class.methods}

    for m in re.finditer(r'(?:this\.)?(\w+)\s*\(', target_method.body):
        called_name = m.group(1)
        # Skip if it's a field method call, constructor, or the same method
        if called_name == service_method:
            continue
        if called_name in field_names:
            continue
        if called_name not in all_method_names:
            continue
        # Skip common non-method patterns
        if called_name in ("if", "for", "while", "switch", "catch", "return",
                           "new", "throw", "super", "log", "logger"):
            continue

        # Recurse into this internal method
        sub_calls = resolve_data_access_calls(
            service_fqn, called_name, src_root, mapper_root, parser, orm_type, _visited
        )
        calls.extend(sub_calls)

    # 3. Cross-service DI field calls (e.g. otherService.someMethod())
    for fname, ftype in svc_fields.items():
        pattern = rf'{re.escape(fname)}\.(\w+)\s*\('
        for m in re.finditer(pattern, target_method.body):
            svc_method_name = m.group(1)
            # Resolve FQN of the other service (import → 같은 패키지, D9)
            svc_fqn = resolve_type_fqn(ftype, service_class, src_root)
            if svc_fqn:
                sub_calls = resolve_data_access_calls(
                    svc_fqn, svc_method_name, src_root, mapper_root, parser, orm_type, _visited
                )
                calls.extend(sub_calls)

    return calls


# Backward-compatible alias
resolve_mapper_calls = resolve_data_access_calls


def resolve_service_tree(service_fqn: str, service_method: str,
                         src_root: Path, mapper_root: Path,
                         parser: JavaParser, orm_type: str = "auto",
                         _visited: set = None) -> ServiceCallInfo:
    """Build a tree of ServiceCallInfo showing internal method call hierarchy.
    Returns a single ServiceCallInfo with sub_service_calls populated recursively."""
    if _visited is None:
        _visited = set()

    service_class_name = service_fqn.split(".")[-1] if service_fqn else ""
    result = ServiceCallInfo(
        service_class=service_class_name,
        method_name=service_method,
        service_fqn=service_fqn,
    )

    visit_key = f"{service_fqn}.{service_method}"
    if visit_key in _visited:
        return result
    _visited.add(visit_key)

    service_file = fqn_to_file(service_fqn, src_root)
    if not service_file:
        return result

    try:
        service_class = parser.parse_file(service_file)
    except Exception:
        return result

    target_method = None
    for m in service_class.methods:
        if m.name == service_method:
            target_method = m
            break

    if not target_method or not target_method.body:
        return result

    # Data access fields
    da_fields = {}
    for fname, ftype in service_class.fields:
        da_type = _is_data_access_field(ftype)
        if da_type:
            da_fields[fname] = (ftype, da_type)

    # DI service fields
    svc_fields = {}
    for fname, ftype in service_class.fields:
        if any(kw in ftype for kw in ("Service",)) and not _is_data_access_field(ftype):
            svc_fields[fname] = ftype

    # 1. Direct data access calls
    for fname, (ftype, da_type) in da_fields.items():
        pattern = rf'{re.escape(fname)}\.(\w+)\s*\('
        for m in re.finditer(pattern, target_method.body):
            da_method = m.group(1)
            da_fqn = resolve_type_fqn(ftype, service_class, src_root)  # D9

            effective_type = da_type
            if orm_type not in ("auto", "both"):
                effective_type = orm_type

            sql_info = None
            if effective_type == "mybatis":
                sql_info = find_mybatis_sql(da_fqn, da_method, mapper_root)
            elif effective_type == "jpa":
                sql_info = find_jpa_query(da_fqn, da_method, src_root, parser)

            if sql_info is None and orm_type in ("auto", "both"):
                if effective_type == "mybatis":
                    sql_info = find_jpa_query(da_fqn, da_method, src_root, parser)
                    if sql_info:
                        effective_type = "jpa"
                elif effective_type == "jpa":
                    sql_info = find_mybatis_sql(da_fqn, da_method, mapper_root)
                    if sql_info:
                        effective_type = "mybatis"

            result.data_access_calls.append(DataAccessCallInfo(
                dao_class=ftype, method_name=da_method,
                dao_fqn=da_fqn, dao_type=effective_type, sql_info=sql_info,
            ))

    # 2. Internal method calls (same class) → recurse as sub_service_calls
    field_names = {fname for fname, _ in service_class.fields}
    all_method_names = {m.name for m in service_class.methods}
    skip_names = {"if", "for", "while", "switch", "catch", "return",
                  "new", "throw", "super", "log", "logger"}

    for m in re.finditer(r'(?:this\.)?(\w+)\s*\(', target_method.body):
        called_name = m.group(1)
        if called_name == service_method or called_name in field_names:
            continue
        if called_name not in all_method_names or called_name in skip_names:
            continue
        sub_tree = resolve_service_tree(
            service_fqn, called_name, src_root, mapper_root, parser, orm_type, _visited
        )
        if sub_tree.data_access_calls or sub_tree.sub_service_calls:
            result.sub_service_calls.append(sub_tree)

    # 3. Cross-service DI calls → recurse as sub_service_calls
    for fname, ftype in svc_fields.items():
        pattern = rf'{re.escape(fname)}\.(\w+)\s*\('
        for m in re.finditer(pattern, target_method.body):
            svc_method_name = m.group(1)
            svc_fqn = resolve_type_fqn(ftype, service_class, src_root)  # D9
            if svc_fqn:
                sub_tree = resolve_service_tree(
                    svc_fqn, svc_method_name, src_root, mapper_root, parser, orm_type, _visited
                )
                if sub_tree.data_access_calls or sub_tree.sub_service_calls:
                    result.sub_service_calls.append(sub_tree)

    return result


def find_jpa_query(repo_fqn: str, method_name: str,
                   src_root: Path, parser: JavaParser) -> MapperSqlInfo | None:
    """Find SQL/JPQL from JPA Repository: @Query annotation or derived query method."""
    repo_file = fqn_to_file(repo_fqn, src_root)
    if not repo_file:
        return None

    try:
        repo_class = parser.parse_file(repo_file)
    except Exception:
        return None

    if not repo_class:
        return None

    # 1. Try @Query annotation
    for method in repo_class.methods:
        if method.name != method_name:
            continue
        for ann in method.annotations:
            query_match = re.search(
                r'@Query\s*\(\s*(?:value\s*=\s*)?["\'](.+?)["\']',
                ann, re.DOTALL
            )
            if query_match:
                raw_query = query_match.group(1).strip()
                is_native = "nativeQuery" in ann and "true" in ann

                if is_native:
                    # Native SQL — parse directly
                    tables = extract_tables_from_sql(raw_query, _detect_query_type(raw_query))
                else:
                    # JPQL — extract entity names, resolve to table names
                    tables = _extract_tables_from_jpql(raw_query, src_root, parser)

                return MapperSqlInfo(
                    mapper_id=method_name,
                    sql_type=_detect_query_type(raw_query),
                    tables=tables,
                    raw_sql=raw_query,
                )

    # 2. Try derived query method name (e.g. findByUserIdAndStatus)
    entity_class_name = _resolve_entity_from_repo(repo_class)
    if entity_class_name:
        sql_info = _parse_derived_query(method_name, entity_class_name, src_root, parser)
        if sql_info:
            return sql_info

    return None


def _resolve_entity_from_repo(repo_class: JavaClass) -> str | None:
    """Extract entity class name from Repository<Entity, ID> generic type."""
    # Check class declaration for extends JpaRepository<Entity, ID>
    for ann_or_ext in (repo_class.annotations or []):
        pass  # annotations don't help here

    # Look at imports and class source for generic type
    # Pattern: extends JpaRepository<UserEntity, Long>
    # We need to check the raw source or class body
    # Since JavaParser may not capture generics, scan imports for entity candidates
    entity_candidates = []
    for imp in repo_class.imports:
        # Skip framework imports
        if imp.startswith("org.") or imp.startswith("java.") or imp.startswith("javax."):
            continue
        class_name = imp.split(".")[-1]
        if class_name.endswith(("Entity", "VO", "Dto", "DTO")):
            entity_candidates.append(class_name)

    # Return first entity candidate
    return entity_candidates[0] if entity_candidates else None


def _parse_derived_query(method_name: str, entity_class_name: str,
                         src_root: Path, parser: JavaParser) -> MapperSqlInfo | None:
    """Parse Spring Data derived query method name to extract table/column info.
    e.g. findByUserIdAndStatusOrderByCreatedAt → table, columns: [USER_ID, STATUS, CREATED_AT]"""

    # Determine query type
    if method_name.startswith("find") or method_name.startswith("get") or method_name.startswith("read"):
        sql_type = "SELECT"
    elif method_name.startswith("count"):
        sql_type = "SELECT"
    elif method_name.startswith("delete") or method_name.startswith("remove"):
        sql_type = "DELETE"
    elif method_name.startswith("exists"):
        sql_type = "SELECT"
    else:
        return None  # Not a recognized derived query pattern

    # Extract the "By" clause
    by_match = re.search(r'(?:find|get|read|count|delete|remove|exists)(?:All|First|Top\d*)?By(.+)', method_name)
    if not by_match:
        # Simple methods like findAll() — just return table info
        table_name = _resolve_entity_table_name(entity_class_name, src_root, parser)
        if table_name:
            return MapperSqlInfo(
                mapper_id=method_name,
                sql_type=sql_type,
                tables=[TableInfo(name=table_name, operation=sql_type)],
                raw_sql=f"-- derived query: {method_name}",
            )
        return None

    by_clause = by_match.group(1)

    # Remove OrderBy suffix
    order_match = re.search(r'OrderBy(.+)$', by_clause)
    if order_match:
        by_clause = by_clause[:order_match.start()]

    # Split by And/Or to get field names
    parts = re.split(r'(?:And|Or)', by_clause)
    columns = []
    for part in parts:
        # Remove comparison suffixes
        part = re.sub(r'(GreaterThan|LessThan|Between|Like|NotLike|In|NotIn|'
                      r'IsNull|IsNotNull|Not|True|False|Before|After|'
                      r'StartingWith|EndingWith|Containing|IgnoreCase)$', '', part)
        if part:
            # Convert camelCase to UPPER_SNAKE_CASE
            col = re.sub(r'([a-z])([A-Z])', r'\1_\2', part).upper()
            columns.append(col)

    table_name = _resolve_entity_table_name(entity_class_name, src_root, parser)
    if not table_name:
        return None

    return MapperSqlInfo(
        mapper_id=method_name,
        sql_type=sql_type,
        tables=[TableInfo(name=table_name, columns=columns, operation=sql_type)],
        raw_sql=f"-- derived query: {method_name}",
    )


# ---------------------------------------------------------------------------
# Interceptor detection
# ---------------------------------------------------------------------------

def detect_interceptor_coverage(src_root: Path, controller_path: str) -> dict:
    """Check if the controller path is covered by interceptors."""
    # Find ServletContext or WebMvcConfigurer
    result = {"applies": False, "patterns": [], "note": "", "interceptor_classes": []}

    for config_file in src_root.rglob("*.java"):
        try:
            content = config_file.read_text(encoding="utf-8")
        except Exception:
            continue

        if "addInterceptors" not in content:
            continue

        # Extract mapping paths
        paths = re.findall(r'["\']([^"\']+/\*\*)["\']', content)
        result["patterns"] = paths

        # Check if controller path matches any pattern
        for pattern in paths:
            prefix = pattern.replace("/**", "")
            if controller_path.startswith(prefix):
                result["applies"] = True
                break

        if not result["applies"]:
            result["note"] = f"컨트롤러 경로 '{controller_path}'는 인터셉터 매핑 범위({paths}) 밖"

    # Find interceptor implementation classes
    interceptor_keywords = [
        "implements HandlerInterceptor",
        "implements Filter",
        "extends OncePerRequestFilter",
    ]
    for java_file in src_root.rglob("*.java"):
        try:
            content = java_file.read_text(encoding="utf-8")
        except Exception:
            continue
        for kw in interceptor_keywords:
            if kw in content:
                class_match = re.search(r'class\s+(\w+)', content)
                if class_match:
                    result["interceptor_classes"].append({
                        "class_name": class_match.group(1),
                        "file": str(java_file),
                    })
                break

    return result


def trace_interceptor_db_dependencies(interceptor_info: dict, src_root: Path,
                                       mapper_root: Path, parser: JavaParser,
                                       orm_type: str = "auto") -> tuple[list, dict]:
    """인터셉터/필터가 DI로 주입받은 Service/DAO를 통해 호출하는 DB 쿼리의 테이블/컬럼을 추적.
    Returns: (interceptor_service_calls, interceptor_tables)"""
    interceptor_svc_calls = []
    interceptor_tables: dict[str, TableInfo] = {}

    if not interceptor_info.get("applies") or not interceptor_info.get("interceptor_classes"):
        return interceptor_svc_calls, interceptor_tables

    for ic in interceptor_info["interceptor_classes"]:
        ic_file = Path(ic["file"])
        try:
            ic_class = parser.parse_file(ic_file)
        except Exception:
            continue
        if not ic_class:
            continue

        # DI 주입 필드 식별
        di_fields = {}
        for fname, ftype in ic_class.fields:
            if any(kw in ftype for kw in ("Service", "Dao", "DAO", "Repository", "Mapper")):
                di_fields[fname] = ftype

        if not di_fields:
            continue

        # 인터셉터 메서드에서 DI 필드 호출 추출
        for method in ic_class.methods:
            if not method.body:
                continue
            for fname, ftype in di_fields.items():
                for m in re.finditer(rf'{re.escape(fname)}\.(\w+)\s*\(', method.body):
                    svc_method = m.group(1)

                    # FQN 해석 (import → 같은 패키지, D9)
                    svc_fqn = resolve_type_fqn(ftype, ic_class, src_root)

                    # Data access 호출 추적 (MyBatis/JPA)
                    da_calls = resolve_data_access_calls(
                        svc_fqn, svc_method, src_root, mapper_root, parser, orm_type
                    )

                    svc_call = ServiceCallInfo(
                        service_class=ftype,
                        method_name=svc_method,
                        service_fqn=svc_fqn,
                        data_access_calls=da_calls,
                    )
                    interceptor_svc_calls.append(svc_call)

                    # 테이블 정보 수집
                    for mc in da_calls:
                        if mc.sql_info:
                            for t in mc.sql_info.tables:
                                t.used_by = f"[Interceptor] {ic_class.name} → {ftype}.{svc_method}"
                                if t.name in interceptor_tables:
                                    existing = interceptor_tables[t.name]
                                    existing.columns = sorted(set(existing.columns + t.columns))
                                    if existing.operation != t.operation:
                                        existing.operation = f"{existing.operation}, {t.operation}"
                                    existing.used_by = f"{existing.used_by}, {t.used_by}"
                                else:
                                    interceptor_tables[t.name] = TableInfo(
                                        name=t.name,
                                        columns=t.columns,
                                        operation=t.operation,
                                        used_by=t.used_by,
                                    )

    return interceptor_svc_calls, interceptor_tables


def _di_call_label(type_name: str) -> str:
    """DI로 주입된 호출 대상의 라벨을 결정한다.

    컨트롤러/서비스가 DAO를 직접 주입받아 호출하면 그 라인도 `[Repository]`/`[Mapper]`로
    표기해야 derive-test-data가 동일한 계약으로 파싱할 수 있다 (S1: JPA 프로젝트에서
    `[DI] XxxRepository.findBy...`만 남아 derive-test-data가 DAO를 0건으로 보고 exit 1).
    """
    name = type_name or ""
    if name.endswith("Repository"):
        return "Repository"
    if name.endswith("Mapper"):
        return "Mapper"
    if name.endswith(("Dao", "DAO")):
        return "Dao"
    return "DI"


def _render_service_call_tree(lines: list, sc: ServiceCallInfo, indent: str = "│   "):
    """Recursively render a ServiceCallInfo tree into markdown lines."""
    # Direct data access calls at this level
    for mc in sc.data_access_calls:
        dao_label = "Repository" if getattr(mc, 'dao_type', '') == "jpa" else "Mapper"
        lines.append(f"{indent}└── [{dao_label}] {mc.dao_class}.{mc.method_name}")
        if mc.sql_info:
            table_names = ", ".join(t.name for t in mc.sql_info.tables)
            lines.append(f"{indent}    └── [{mc.sql_info.sql_type}] {table_names}")
            for t in mc.sql_info.tables:
                col_str = ", ".join(t.columns[:8])
                if len(t.columns) > 8:
                    col_str += ", ..."
                lines.append(f"{indent}        └── [Table] {t.name} ({col_str})")

    # Sub-service calls (internal methods or cross-service)
    for sub in sc.sub_service_calls:
        sub_label = _di_call_label(sub.service_class)
        sub_label = "Call" if sub_label == "DI" else sub_label
        lines.append(f"{indent}├── [{sub_label}] {sub.service_class}.{sub.method_name}")
        _render_service_call_tree(lines, sub, indent=indent + "│   ")


# ---------------------------------------------------------------------------
# Batch entry adapter (spec §4.4)
# ---------------------------------------------------------------------------

def _merge_table(all_tables: dict, t: TableInfo):
    if t.name in all_tables:
        ex = all_tables[t.name]
        ex.columns = sorted(set(ex.columns + t.columns))
        if t.operation not in ex.operation:
            ex.operation = "%s, %s" % (ex.operation, t.operation)
        if t.used_by and t.used_by not in ex.used_by:
            ex.used_by = "%s, %s" % (ex.used_by, t.used_by) if ex.used_by else t.used_by
    else:
        all_tables[t.name] = TableInfo(name=t.name, columns=list(t.columns),
                                       operation=t.operation, used_by=t.used_by)


def build_batch_endpoints(ep, src_root: Path, mapper_root: Path, parser: JavaParser, orm_type: str):
    """배치 진입점 → EndpointInfo 목록 + reader/writer 테이블 병합."""
    endpoints, all_tables = [], {}
    for sm in ep.start_methods:
        info = EndpointInfo(http_method="BATCH", path=ep.name, handler_method=sm.method_name)
        tree = resolve_service_tree(sm.class_fqn, sm.method_name, src_root, mapper_root, parser, orm_type)
        sc = ServiceCallInfo(service_class=sm.class_fqn.rsplit(".", 1)[-1],
                             method_name=sm.method_name, service_fqn=sm.class_fqn)
        sc.data_access_calls = tree.data_access_calls
        sc.sub_service_calls = tree.sub_service_calls
        # 시작 클래스 자신이 주입받은 DI 호출도 트리에 올린다
        cls_file = fqn_to_file(sm.class_fqn, src_root)
        if cls_file:
            jc = parser.parse_file(cls_file)
            handler = next((m for m in jc.methods if m.name == sm.method_name), None)
            if handler:
                seen = {(x.service_class, x.method_name) for x in sc.sub_service_calls}
                for fname, ftype in jc.fields:
                    if _is_data_access_field(ftype):
                        continue   # Mapper/Repository 는 resolve_service_tree 가 이미 [Mapper] 로 올린다
                    cls_fqn = resolve_type_fqn(ftype, jc, src_root)
                    if not cls_fqn or not fqn_to_file(cls_fqn, src_root):
                        continue   # 프로젝트 소스에 없는 타입(JDK/프레임워크)은 제외
                    for m in re.finditer(rf'\b{re.escape(fname)}\.(\w+)\s*\(', handler.body or ""):
                        if (ftype, m.group(1)) in seen:
                            continue
                        seen.add((ftype, m.group(1)))
                        call = ServiceCallInfo(service_class=ftype, method_name=m.group(1), service_fqn=cls_fqn)
                        sub = resolve_service_tree(cls_fqn, call.method_name, src_root,
                                                   mapper_root, parser, orm_type)
                        call.data_access_calls = sub.data_access_calls
                        call.sub_service_calls = sub.sub_service_calls
                        sc.sub_service_calls.append(call)
        info.service_calls.append(sc)
        for mc in sc.all_data_access_calls_flat():
            if mc.sql_info:
                for t in mc.sql_info.tables:
                    t.used_by = "%s.%s" % (sc.service_class, sc.method_name)
                    _merge_table(all_tables, t)
        endpoints.append(info)
    for step in ep.extra.get("steps", []):
        for t in (step.get("reader") or {}).get("input_tables", []):
            _merge_table(all_tables, TableInfo(name=t["name"], columns=list(t.get("where_columns", [])),
                                               operation="SELECT", used_by="reader"))
        writer = step.get("writer") or {}
        for t in writer.get("output_tables", []):
            op = {"insert": "INSERT", "update": "UPDATE", "delete": "DELETE"}.get(
                writer.get("write_mode", ""), "WRITE")
            _merge_table(all_tables, TableInfo(name=t, operation=op, used_by="writer"))
    return endpoints, all_tables


_SCHED_ACCESS_OP = {"insert": "INSERT", "update": "UPDATE", "delete": "DELETE", "read": "SELECT", "read_write": "READ_WRITE"}


def build_scheduled_endpoints(ep, src_root: Path, mapper_root: Path, parser: JavaParser, orm_type: str):
    """스케줄/Quartz 진입점 → 1차 Runner 경로와 같은 호출 트리 + batch-map parallel_safety.tables 병합.

    JdbcTemplate 직접 SQL 처럼 호출 트리로 잡히지 않는 테이블을 batch-map(inspect-batch 정적 분석)으로 보강한다.
    """
    endpoints, all_tables = build_batch_endpoints(ep, src_root, mapper_root, parser, orm_type)
    for t in (ep.extra.get("parallel_safety") or {}).get("tables", []):
        _merge_table(all_tables, TableInfo(name=t["name"], operation=_SCHED_ACCESS_OP.get(t.get("access", ""), "WRITE"),
                                           used_by="scheduled"))
    return endpoints, all_tables


def _is_cron_main(batch_map) -> bool:
    return (batch_map or {}).get("kind") == "cron_main"


def _render_scheduled_io(lines: list, batch_map: dict):
    """스케줄 진입점의 접근 테이블 의사 노드 — derive-test-data 가 이 섹션의 [Table] 도 읽는다."""
    tabs = ((batch_map or {}).get("parallel_safety") or {}).get("tables") or []
    if not tabs:
        return
    label = {"quartz_job": "Quartz", "resident_loop": "Resident", "executor_task": "Executor", "cron_main": "CronMain"}.get((batch_map or {}).get("kind"), "Scheduled")
    lines.append(f"**[{label}] 접근 테이블 (batch-map parallel_safety)**\n")
    lines.append("```")
    lines.append(f"[{label}] {(batch_map or {}).get('name', '?')}")
    for i, t in enumerate(tabs):
        op = _SCHED_ACCESS_OP.get(t.get("access", ""), "WRITE")
        lines.append(f"{'└──' if i == len(tabs) - 1 else '├──'} [Table] {t['name']}  # {op}")
    lines.append("```\n")


# ---------------------------------------------------------------------------
# Markdown generation
# ---------------------------------------------------------------------------

def _batch_step_summary(batch_map: dict) -> str:
    parts = []
    for step in (batch_map or {}).get("steps", []):
        chunk = (step.get("chunk_size") or (step.get("chunk") or {}).get("size")
                 if isinstance(step.get("chunk"), dict) else step.get("chunk_size"))
        parts.append("%s[%s%s]" % (step.get("name", "?"), step.get("type", "?"),
                                   " %s" % chunk if chunk else ""))
    return " → ".join(parts) if parts else "(Step 없음)"


def _batch_component_label(comp: dict) -> str:
    cls = (comp.get("class") or "").rsplit(".", 1)[-1] or "?"
    bean = comp.get("bean_method")
    return "%s (%s)" % (cls, bean) if bean else cls


def _render_batch_step_io(lines: list, batch_map: dict):
    """Step 별 [Reader]/[Writer] 의사 노드 — derive-test-data 가 이 섹션의 [Table] 만 읽는다."""
    for step in (batch_map or {}).get("steps", []):
        reader = step.get("reader") or {}
        writer = step.get("writer") or {}
        rtabs = reader.get("input_tables") or []
        wtabs = writer.get("output_tables") or []
        if not rtabs and not wtabs:
            continue
        lines.append(f"**Step `{step.get('name', '?')}` 입출력 ({step.get('type', '?')})**\n")
        lines.append("```")
        nodes = []
        if reader.get("class"):
            nodes.append(("Reader", reader, [(t["name"], ", ".join(t.get("where_columns", [])), "SELECT")
                                             for t in rtabs]))
        if writer.get("class"):
            op = {"insert": "INSERT", "update": "UPDATE", "delete": "DELETE"}.get(
                writer.get("write_mode", ""), "WRITE")
            nodes.append(("Writer", writer, [(t, "", op) for t in wtabs]))
        for idx, (label, comp, tabs) in enumerate(nodes):
            last = idx == len(nodes) - 1
            lines.append(f"{'└──' if last else '├──'} [{label}] {_batch_component_label(comp)}")
            pad = "    " if last else "│   "
            for t_name, cols, op in tabs:
                col_part = f" ({cols})" if cols else ""
                lines.append(f"{pad}└── [Table] {t_name}{col_part}  # {op}")
        lines.append("```\n")


def _render_batch_start_tree(lines: list, sc: ServiceCallInfo):
    """배치 시작 메서드 트리. 시작 클래스가 주입받은 호출은 컨트롤러와 같은 라벨([DI]/[Mapper])을 쓴다."""
    own_only = ServiceCallInfo(service_class=sc.service_class, method_name=sc.method_name,
                               service_fqn=sc.service_fqn)
    own_only.data_access_calls = sc.data_access_calls
    for sub in sc.sub_service_calls:
        if sub.service_class == sc.service_class:
            label = "Call"   # 같은 클래스 내부 호출
        else:
            label = _di_call_label(sub.service_class)
        lines.append(f"│   ├── [{label}] {sub.service_class}.{sub.method_name}")
        _render_service_call_tree(lines, sub, indent="│   │   ")
    _render_service_call_tree(lines, own_only, indent="│   ")


def generate_markdown(class_name: str, package: str, fqn: str,
                      endpoints: list[EndpointInfo],
                      interceptor_info: dict,
                      all_tables: dict[str, TableInfo],
                      interceptor_svc_calls: list = None,
                      interceptor_tables: dict = None,
                      entry_kind: str = "http",
                      batch_map: dict = None) -> str:
    is_batch = entry_kind != "http"
    lines = []
    lines.append(f"# {class_name} Dependency Tree\n")
    lines.append(f"Generated by `dependency-map` skill\n")

    # Basic info
    lines.append("## 기본 정보\n")
    if is_batch:
        kind_label = {"runner": "단발 Runner", "listener": "[Listener] 메시지 리스너",
                      "dbjob": "[DbJob] DB 스케줄러 잡"}.get(entry_kind, "배치 Job")
        if entry_kind == "scheduled":    # 2차: 루트 라벨 [Scheduled]/[Quartz]
            bkind = (batch_map or {}).get("kind")
            kind_label = {"quartz_job": "[Quartz] Quartz Job", "resident_loop": "[Resident] 시작 시 루프",
                          "executor_task": "[Executor] Timer·Executor 등록 작업",
                          "cron_main": "[CronMain] main 크론(상주형)"}.get(bkind, "[Scheduled] @Scheduled 메서드")
        elif _is_cron_main(batch_map):   # 4c: 1회 실행형 F9 는 batch 모드
            kind_label = "[CronMain] main 1회 실행형"
        lines.append(f"- 진입점: **{kind_label} `{class_name}`** (Step: {_batch_step_summary(batch_map)})")
        lines.append(f"- 시작 클래스: `{fqn}`")
        lines.append("")
    else:
        lines.append(f"- 클래스: `{fqn}`")
        lines.append(f"- 패키지: `{package}`")
        if interceptor_info["applies"]:
            lines.append(f"- 인터셉터 적용: **Y** (패턴: {interceptor_info['patterns']})")
            if interceptor_info.get("interceptor_classes"):
                ic_names = ", ".join(ic["class_name"] for ic in interceptor_info["interceptor_classes"])
                lines.append(f"- 인터셉터 클래스: {ic_names}")
        else:
            lines.append(f"- 인터셉터 적용: **N** ({interceptor_info.get('note', '미적용')})")
        lines.append("")

    # Interceptor DB dependencies section
    if interceptor_svc_calls:
        lines.append("## 인터셉터/필터 DB 의존성\n")
        lines.append("인터셉터/필터가 요청 처리 전에 호출하는 Service/DAO의 DB 의존성입니다.")
        lines.append("이 테이블/컬럼이 DDL에 누락되면 인증 단계에서 모든 API 호출이 실패합니다.\n")
        lines.append("```")
        for sc in interceptor_svc_calls:
            lines.append(f"[Interceptor] → {sc.service_class}.{sc.method_name}")
            for mc in sc.mapper_calls:
                dao_label = "Repository" if getattr(mc, 'dao_type', '') == "jpa" else "Mapper"
                lines.append(f"  └── [{dao_label}] {mc.dao_class}.{mc.method_name}")
                if mc.sql_info:
                    for t in mc.sql_info.tables:
                        col_str = ", ".join(t.columns[:10])
                        if len(t.columns) > 10:
                            col_str += ", ..."
                        lines.append(f"      └── [Table] {t.name} ({col_str})")
        lines.append("```\n")

    # Endpoint list
    lines.append("## 엔드포인트 목록\n")
    lines.append("| Method | Path | Handler Method |")
    lines.append("|--------|------|----------------|")
    for ep in endpoints:
        lines.append(f"| {ep.http_method} | {ep.path} | {ep.handler_method} |")
    lines.append("")

    # Dependency tree per endpoint
    lines.append("## 의존성 트리\n")
    if is_batch:
        _render_batch_step_io(lines, batch_map)
        if entry_kind == "scheduled" or _is_cron_main(batch_map):
            _render_scheduled_io(lines, batch_map)
    for ep in endpoints:
        lines.append(f"### {ep.handler_method} ({ep.http_method} {ep.path})\n")
        lines.append("```")
        lines.append(ep.handler_method)

        for sc in ep.service_calls:
            if is_batch:
                lines.append(f"├── [DI] {sc.service_class}.{sc.method_name}")
                _render_batch_start_tree(lines, sc)
                continue
            # 컨트롤러가 DAO(Mapper/Repository/Dao)를 직접 주입받아 호출하는 경우가 있다.
            # 이때도 [DI]로만 찍으면 derive-test-data가 DAO를 인식하지 못한다 (S1).
            lines.append(f"├── [{_di_call_label(sc.service_class)}] "
                         f"{sc.service_class}.{sc.method_name}")
            _render_service_call_tree(lines, sc, indent="│   ")

        for stc in ep.static_calls:
            lines.append(f"├── [Static] {stc.class_name}.{stc.method_name}")

        for nic in ep.new_instance_calls:
            lines.append(f"├── [New] {nic.class_name}.{nic.method_name}")

        if ep.crypto_calls:
            for cc in ep.crypto_calls:
                op_label = cc.operation
                algo_label = cc.algorithm if cc.algorithm else cc.encoding
                lines.append(f"├── [Crypto] {cc.location} → {op_label} ({algo_label})")
                if cc.affected_params:
                    lines.append(f"│   ├── affected_params: {cc.affected_params}")
                if cc.encoding:
                    lines.append(f"│   ├── encoding: {cc.encoding}")
                if cc.key_source:
                    lines.append(f"│   ├── key_source: {cc.key_source}")
                lines.append(f"│   └── direction: {cc.direction}")

        if ep.external_calls:
            for ext in ep.external_calls:
                lines.append(f"├── [External] {ext.get('type', 'unknown')}: {ext.get('target', '')}")

        lines.append("```\n")

    # Crypto pattern summary
    all_crypto = []
    for ep in endpoints:
        all_crypto.extend(ep.crypto_calls)
    if all_crypto:
        lines.append("## 암복호화 패턴 요약\n")
        lines.append("테스트 코드에서 API 파라미터를 암호화하여 전송하거나, 응답을 복호화해야 할 수 있습니다.\n")
        lines.append("| 위치 | 알고리즘 | 연산 | 인코딩 | 키 출처 | 영향 파라미터 | 방향 |")
        lines.append("|------|---------|------|--------|---------|-------------|------|")
        for cc in all_crypto:
            params = ", ".join(cc.affected_params) if cc.affected_params else "-"
            lines.append(
                f"| {cc.location} | {cc.algorithm or '-'} | {cc.operation} "
                f"| {cc.encoding or '-'} | {cc.key_source or '-'} "
                f"| {params} | {cc.direction} |"
            )
        lines.append("")
        lines.append("> **테스트 작성 시 주의**: `direction: client→server`인 항목은 테스트에서 해당 파라미터를")
        lines.append("> 동일한 알고리즘/인코딩으로 암호화하여 전송해야 합니다.")
        lines.append("> `key_source`가 DB 테이블을 가리키면 setup SQL에 해당 키 값을 포함해야 합니다.\n")

    # DB table summary
    lines.append("## DB 테이블 요약\n")
    lines.append("| 테이블명 | 사용 컬럼 | 연산 | 사용 메서드 |")
    lines.append("|----------|----------|------|------------|")
    for tname, tinfo in sorted(all_tables.items()):
        cols = ", ".join(tinfo.columns[:6])
        if len(tinfo.columns) > 6:
            cols += ", ..."
        lines.append(f"| {tname} | {cols} | {tinfo.operation} | {tinfo.used_by} |")
    lines.append("")

    # External integration note
    lines.append("## 외부 연동 분석\n")
    lines.append("> ⚠️ 외부 HTTP 연동 여부는 이 산출물로 판단할 수 없습니다.")
    lines.append("> `find-external-calls` 스킬을 별도 실행하여 정확한 외부 연동 목록을 확인하세요.")
    lines.append("> ```bash")
    lines.append("> python3 skills/find-external-calls/cli.py \\")
    lines.append(">   --file <CONTROLLER_FILE> --method <HANDLER_METHOD> --include-di-analysis")
    lines.append("> ```\n")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _main_batch(args):
    ep = load_batch_map(args.batch_map)
    src_root = Path(args.src_root) if args.src_root else find_src_root(Path(ep.source_file).resolve())
    mapper_root = Path(args.mapper_root) if args.mapper_root else find_mapper_root(src_root)
    orm_type = args.orm_type
    if orm_type == "auto":
        orm_type = detect_orm_type(src_root)
        print(f"[dependency-map] Detected ORM type: {orm_type}", file=sys.stderr)
    # 4c cron_main(1회 실행형은 batch 모드): 직접 JDBC 라 호출 트리에 안 잡히는 테이블을 batch-map parallel_safety 로 보강한다
    build = build_scheduled_endpoints if args.entry_kind == "scheduled" or ep.kind == "cron_main" else build_batch_endpoints
    endpoints, all_tables = build(ep, src_root, mapper_root, JavaParser(), orm_type)
    if args.method:
        endpoints = [e for e in endpoints if e.handler_method == args.method]
        if not endpoints:
            print(f"ERROR: Method '{args.method}' not found in {ep.name}", file=sys.stderr)
            sys.exit(1)
    batch_map = json.loads(Path(args.batch_map).read_text(encoding="utf-8"))
    start_fqn = ep.start_methods[0].class_fqn if ep.start_methods else ep.name
    md = generate_markdown(ep.name, "", start_fqn, endpoints,
                           {"applies": False, "note": "배치 진입점 — 인터셉터 없음"}, all_tables,
                           entry_kind=args.entry_kind, batch_map=batch_map)
    out_dir = Path(args.output)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_file = out_dir / (ep.file_stem() + ".md")
    out_file.write_text(md, encoding="utf-8")
    print(f"✅ Dependency tree saved: {out_file}")
    print(md)


def main():
    arg_parser = argparse.ArgumentParser(description="Generate dependency tree for a Java Controller")
    arg_parser.add_argument("--file", required=False, help="Path to Controller Java file (--entry-kind http)")
    arg_parser.add_argument("--entry-kind", choices=["http", "batch", "runner", "scheduled", "listener", "dbjob"], default="http",
                            help="진입점 종류 (default: http). scheduled: @Scheduled/Quartz batch-map, listener: Kafka/Rabbit 리스너 batch-map, dbjob: JobRunr/db-scheduler db_job batch-map (호출 트리는 batch 와 동일, 시작 메서드 1개)")
    arg_parser.add_argument("--batch-map", help="inspect-batch 산출물 JSON (--entry-kind batch|runner|scheduled|listener|dbjob)")
    arg_parser.add_argument("--method", help="Filter to a single handler method (API endpoint)")
    arg_parser.add_argument("--src-root", help="Java source root (auto-detected if omitted)")
    arg_parser.add_argument("--mapper-root", help="MyBatis XML mapper root")
    arg_parser.add_argument("--orm-type", choices=["auto", "mybatis", "jpa"], default="auto",
                            help="ORM type: auto (detect), mybatis, or jpa (default: auto)")
    arg_parser.add_argument("--output", help="Output directory", default=".bbtg/artifacts/dependency-map")
    args = arg_parser.parse_args()

    if args.entry_kind == "http" and not args.file:
        arg_parser.error("--entry-kind http 에는 --file 이 필요합니다")
    if args.entry_kind != "http" and not args.batch_map:
        arg_parser.error("--entry-kind %s 에는 --batch-map 이 필요합니다" % args.entry_kind)
    if args.entry_kind != "http":
        _main_batch(args)
        return

    file_path = Path(args.file)
    if not file_path.exists():
        print(f"ERROR: File not found: {file_path}", file=sys.stderr)
        sys.exit(1)

    parser = JavaParser()
    java_class = parser.parse_file(file_path)

    src_root = Path(args.src_root) if args.src_root else find_src_root(file_path)
    mapper_root = Path(args.mapper_root) if args.mapper_root else find_mapper_root(src_root)

    # Detect ORM type
    orm_type = args.orm_type
    if orm_type == "auto":
        orm_type = detect_orm_type(src_root)
        print(f"[dependency-map] Detected ORM type: {orm_type}", file=sys.stderr)

    # 1. Extract endpoints
    endpoints = extract_endpoints(java_class)
    if args.method:
        endpoints = [ep for ep in endpoints if ep.handler_method == args.method]
        if not endpoints:
            print(f"ERROR: Method '{args.method}' not found in {java_class.name}", file=sys.stderr)
            sys.exit(1)
    if not endpoints:
        print(f"WARNING: No endpoints found in {java_class.name}", file=sys.stderr)

    # 2. For each endpoint, trace dependencies
    all_tables: dict[str, TableInfo] = {}

    for ep in endpoints:
        # Find the handler method
        handler = None
        for m in java_class.methods:
            if m.name == ep.handler_method:
                handler = m
                break
        if not handler:
            continue

        # Also check methods called from handler (e.g., pinStatus called from posaCallback)
        internal_methods = {}
        for m in java_class.methods:
            if m.name != ep.handler_method:
                internal_methods[m.name] = m

        # Collect all method bodies to analyze (handler + internal calls)
        methods_to_analyze = [handler]
        if handler.body:
            for im_name, im_method in internal_methods.items():
                # Check if handler calls this internal method
                if re.search(rf'\b{re.escape(im_name)}\s*\(', handler.body):
                    methods_to_analyze.append(im_method)

        # Extract service calls from all relevant methods
        for method in methods_to_analyze:
            svc_calls = extract_service_calls(method, java_class)
            for sc in svc_calls:
                # Resolve service FQN (import → 같은 패키지, D9)
                sc.service_fqn = resolve_type_fqn(sc.service_class, java_class, src_root)

                # Build service call tree (recursive: internal methods + cross-service)
                svc_tree = resolve_service_tree(
                    sc.service_fqn, sc.method_name,
                    src_root, mapper_root, parser, orm_type
                )
                # Copy tree results into the ServiceCallInfo
                sc.data_access_calls = svc_tree.data_access_calls
                sc.sub_service_calls = svc_tree.sub_service_calls

                # Collect table info (recursively from tree)
                for mc in sc.all_data_access_calls_flat():
                    if mc.sql_info:
                        for t in mc.sql_info.tables:
                            t.used_by = f"{sc.service_class}.{sc.method_name}"
                            if t.name in all_tables:
                                # Merge columns and operations
                                existing = all_tables[t.name]
                                existing.columns = sorted(set(existing.columns + t.columns))
                                if existing.operation != t.operation:
                                    existing.operation = f"{existing.operation}, {t.operation}"
                                existing.used_by = f"{existing.used_by}, {t.used_by}"
                            else:
                                all_tables[t.name] = TableInfo(
                                    name=t.name,
                                    columns=t.columns,
                                    operation=t.operation,
                                    used_by=t.used_by,
                                )

                ep.service_calls.append(sc)

            # Extract static calls
            static_calls = extract_static_calls(method, java_class)
            for stc in static_calls:
                # Resolve FQN (import → 같은 패키지, D9)
                stc.fqn = resolve_type_fqn(stc.class_name, java_class, src_root)

                ep.static_calls.append(stc)

            # Extract non-DI new-instance calls (N1: new X().m(), x = new X(); x.m())
            for nic in extract_new_instance_calls(method, java_class):
                nic.fqn = resolve_type_fqn(nic.class_name, java_class, src_root)
                ep.new_instance_calls.append(nic)

            # Extract crypto patterns from controller method
            crypto_calls = extract_crypto_calls(method, java_class.name, depth="controller")
            ep.crypto_calls.extend(crypto_calls)

        # Extract crypto patterns from service call chain
        for sc in ep.service_calls:
            if sc.service_fqn:
                svc_crypto = extract_crypto_from_service(
                    sc.service_fqn, sc.method_name, src_root, parser
                )
                ep.crypto_calls.extend(svc_crypto)

    # 3. Detect interceptor coverage
    first_path = endpoints[0].path if endpoints else ""
    interceptor_info = detect_interceptor_coverage(src_root, first_path)

    # 3.5. Trace interceptor DB dependencies
    interceptor_svc_calls, interceptor_tables = trace_interceptor_db_dependencies(
        interceptor_info, src_root, mapper_root, parser, orm_type
    )

    # Merge interceptor tables into all_tables
    for tname, tinfo in interceptor_tables.items():
        if tname in all_tables:
            existing = all_tables[tname]
            existing.columns = sorted(set(existing.columns + tinfo.columns))
            if tinfo.operation not in existing.operation:
                existing.operation = f"{existing.operation}, {tinfo.operation}"
            existing.used_by = f"{existing.used_by}, {tinfo.used_by}"
        else:
            all_tables[tname] = tinfo

    # 4. Generate markdown
    fqn = f"{java_class.package}.{java_class.name}" if java_class.package else java_class.name
    md = generate_markdown(
        java_class.name, java_class.package or "", fqn,
        endpoints, interceptor_info, all_tables,
        interceptor_svc_calls=interceptor_svc_calls,
        interceptor_tables=interceptor_tables,
    )

    # 5. Save output
    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = f"_{args.method}" if args.method else ""
    output_file = output_dir / f"{java_class.name}{suffix}.md"
    output_file.write_text(md, encoding="utf-8")

    print(f"✅ Dependency tree saved: {output_file}")
    print(md)


if __name__ == "__main__":
    main()
