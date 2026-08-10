#!/usr/bin/env python3
"""
param_mutations.py — RED 파라미터에 적용할 변조 타입을 결정하는 룰 엔진.

Rules (직접 제어 — HTTP 파라미터):
| Rule            | 조건                              | 이유                    |
|-----------------|-----------------------------------|-------------------------|
| NULL            | RED 전체                           | 거의 항상 분기 존재       |
| EMPTY           | RED 전체                           | isEmpty 체크 보편적      |
| WHITE_SPACE     | DB_WHERE 또는 EQUALITY_CHECK       | trim 누락 버그 탐지      |
| SPECIAL_CHAR    | DB_WHERE                          | SQL injection 방어 검증  |
| LENGTH_EXCEEDED | boundary 힌트 또는 DDL 컬럼 길이    | 길이 제약 있을 때만       |
| LENGTH_SHRUNK   | 위와 동일                          | 동일                    |
| INVALID_FORMAT  | 날짜/숫자 파싱 로직이 있는 경우       | String 파라미터엔 무의미  |

Rules (간접 제어 — accessor 패턴 기반 자동 판별):
| Rule              | 조건                                        | 이유                        |
|-------------------|---------------------------------------------|-----------------------------|
| DB_DATA_NULL      | accessor가 (db-derived) 접두사               | DB 조회 결과가 null인 경우    |
| DB_DATA_EMPTY     | accessor가 (db-derived) 접두사               | DB 조회 결과가 빈 문자열      |
| DB_DATA_INVALID   | accessor가 (db-derived) + BRANCH_CONDITION   | DB 데이터가 비정상 상태       |
| EXTERNAL_ERROR    | accessor에 외부 호출 흔적 (reason detail 기반) | 외부 API 에러 응답           |
| EXTERNAL_INVALID  | 위와 동일                                    | 외부 API 잘못된 응답         |
| EXTERNAL_EMPTY    | 위와 동일                                    | 외부 API 빈 응답             |
"""
from __future__ import annotations


import re

# collect-key-params reason types
BRANCH_CONDITION = "BRANCH_CONDITION"
ERROR_TRIGGER = "ERROR_TRIGGER"
DB_WHERE = "DB_WHERE"
EQUALITY_CHECK = "EQUALITY_CHECK"
STREAM_FILTER = "STREAM_FILTER"
PASSED_TO_SUBMETHODS = "PASSED_TO_SUBMETHODS"

FORMAT_PARSE_PATTERNS = re.compile(
    r'(parse|format|toDate|toInt|toLong|Integer\.valueOf|Long\.valueOf'
    r'|DateTimeFormat|SimpleDateFormat|LocalDate\.parse|NumberFormat'
    r'|Double\.parseDouble|Float\.parseFloat)',
    re.IGNORECASE,
)

CAMEL_TO_SNAKE_RE1 = re.compile(r'(.)([A-Z][a-z]+)')
CAMEL_TO_SNAKE_RE2 = re.compile(r'([a-z0-9])([A-Z])')

# 숫자형 Java 타입 — 문자열 변조(EMPTY/WHITE_SPACE/SPECIAL_CHAR/LENGTH_*) 대신
# 숫자형 변조(NEGATIVE/ZERO/OVERFLOW/INVALID_FORMAT)를 적용한다
NUMERIC_JAVA_TYPES = {
    "int", "Integer", "long", "Long", "short", "Short", "byte", "Byte",
    "double", "Double", "float", "Float", "BigDecimal", "BigInteger", "Number",
}

# 타입별 오버플로 값 (해당 타입의 최대값 + 1)
NUMERIC_OVERFLOW_VALUES = {
    "int": 2147483648, "Integer": 2147483648,
    "long": 9223372036854775808, "Long": 9223372036854775808,
    "short": 32768, "Short": 32768,
    "byte": 128, "Byte": 128,
}


def is_numeric_param(param: dict) -> bool:
    """collect-key-params가 부여한 java_type 기준으로 숫자형 파라미터인지 판별."""
    return param.get("java_type") in NUMERIC_JAVA_TYPES

# 외부 호출 흔적을 reason detail에서 감지하는 패턴 (범용)
EXTERNAL_CALL_DETAIL_PATTERNS = re.compile(
    r'(RestTemplate|WebClient|FeignClient|HttpClient|OkHttp'
    r'|\.exchange\(|\.getForObject\(|\.postForObject\('
    r'|\.retrieve\(\)|\.bodyToMono\('
    r'|wiremock|stub|mock.*server'
    r'|apim|external.*api|api.*call|http.*call)',
    re.IGNORECASE,
)


def camel_to_snake(name: str) -> str:
    s = CAMEL_TO_SNAKE_RE1.sub(r'\1_\2', name)
    return CAMEL_TO_SNAKE_RE2.sub(r'\1_\2', s).upper()


def parse_ddl_column_lengths(ddl_path: str) -> dict:
    """DDL 파일에서 컬럼명 → 최대 길이 매핑을 추출.

    VARCHAR(100), CHAR(20), NVARCHAR(50) 등을 파싱.
    Returns: {"PHONE": 50, "GIFT_NO": 20, ...}
    """
    col_re = re.compile(
        r'`?(\w+)`?\s+(?:VAR)?(?:N)?CHAR\s*\(\s*(\d+)\s*\)',
        re.IGNORECASE,
    )
    lengths = {}
    try:
        with open(ddl_path, encoding='utf-8') as f:
            for line in f:
                for m in col_re.finditer(line):
                    col_name = m.group(1).upper()
                    lengths[col_name] = int(m.group(2))
    except (OSError, IOError):
        pass
    return lengths


def _get_column_length(param_name: str, ddl_columns: dict | None) -> int | None:
    if not ddl_columns:
        return None
    snake = camel_to_snake(param_name)
    if snake in ddl_columns:
        return ddl_columns[snake]
    upper = param_name.upper()
    if upper in ddl_columns:
        return ddl_columns[upper]
    return None


def _has_format_parsing(param: dict) -> bool:
    """Check if param has format parsing constraints.

    Uses enriched metadata (java_type, has_format_constraint) from collect-key-params
    when available, falling back to reason detail text scanning.
    """
    # Prefer enriched metadata from collect-key-params
    if param.get("has_format_constraint") is True:
        return True
    # Check java_type for inherent format types
    java_type = param.get("java_type", "")
    if java_type in ("Date", "LocalDate", "LocalDateTime", "Timestamp"):
        return True
    if java_type in ("int", "Integer", "long", "Long", "double", "Double",
                     "float", "Float", "BigDecimal"):
        return True
    # Fallback: scan reason detail text
    for r in param.get("reasons", []):
        detail = str(r.get("detail", ""))
        if FORMAT_PARSE_PATTERNS.search(detail):
            return True
    return False


def _has_boundary_hint(param: dict) -> bool:
    for r in param.get("reasons", []):
        detail = str(r.get("detail", "")).lower()
        if "boundary" in detail or "length" in detail or "max" in detail or "min" in detail:
            return True
    return False


# ---------------------------------------------------------------------------
# 간접 제어 파라미터 판별 (범용 — accessor 패턴 기반)
# ---------------------------------------------------------------------------

def _is_db_derived_param(param: dict) -> bool:
    """DB 조회 결과에서 파생된 파라미터인지 판별.

    collect-key-params가 accessor에 '(db-derived)' 접두사를 붙이거나,
    accessor 패턴이 service/repository/mapper 호출 결과인 경우.
    """
    accessor = param.get("accessor", "")
    # collect-key-params가 명시적으로 표시한 경우
    if accessor.startswith("(db-derived)"):
        return True
    # [return:methodName] 패턴 — 내부 메서드 반환값 (DB 조회 가능성)
    if accessor.startswith("[return:"):
        return True
    # reason detail에서 service/repository/mapper 호출 흔적
    # 단, DB_WHERE 타입은 "이 파라미터가 DB 쿼리에 사용된다"는 뜻이므로
    # 직접 제어 파라미터임 → 제외해야 함
    for r in param.get("reasons", []):
        if r.get("type") in (DB_WHERE, PASSED_TO_SUBMETHODS):
            continue
        detail = str(r.get("detail", "")).lower()
        if any(kw in detail for kw in
               ("service.", "repository.", "mapper.", "dao.",
                ".find", ".select", ".get", ".query")):
            return True
    return False


def _is_external_call_param(param: dict) -> bool:
    """외부 API 호출 결과에서 파생된 파라미터인지 판별.

    reason detail에서 외부 호출 관련 패턴을 감지.
    """
    accessor = param.get("accessor", "")
    for r in param.get("reasons", []):
        detail = str(r.get("detail", ""))
        if EXTERNAL_CALL_DETAIL_PATTERNS.search(detail):
            return True
        if EXTERNAL_CALL_DETAIL_PATTERNS.search(accessor):
            return True
    return False


def _is_request_attribute_param(param: dict) -> bool:
    """request.getAttribute()로 주입되는 파라미터인지 판별.

    인터셉터/필터에서 세팅되는 값으로, DB 데이터 변조로 간접 제어.
    """
    accessor = param.get("accessor", "")
    return "getAttribute(" in accessor


def _is_indirect_param(param: dict) -> bool:
    """HTTP 요청으로 직접 변조할 수 없는 간접 제어 파라미터인지 판별.

    accessor 패턴과 reason 정보를 기반으로 범용적으로 판단:
    - (db-derived) 접두사 → DB 조회 결과
    - request.getAttribute() → 인터셉터/필터에서 DB 조회 후 세팅
    - 외부 호출 관련 패턴 → WireMock/외부 API 응답
    """
    return (_is_db_derived_param(param)
            or _is_request_attribute_param(param)
            or _is_external_call_param(param))


def _is_internal_only(param: dict) -> bool:
    """순수 내부 계산 결과로, 어떤 방식으로도 제어 불가능한 파라미터."""
    name = param.get("name", "")
    accessor = param.get("accessor", "")
    # length()는 다른 파라미터에서 파생 → 원본 파라미터로 간접 테스트 가능
    if name == "length" and ".length()" in accessor:
        return True
    # toUpperCase, toLowerCase 등 변환 결과
    if name in ("toUpperCase", "toLowerCase", "trim"):
        return True
    return False


# ---------------------------------------------------------------------------
# 변조 결정 로직
# ---------------------------------------------------------------------------

def determine_mutations(param: dict, ddl_columns: dict | None = None) -> list[dict]:
    """RED 파라미터에 적용할 변조 목록을 결정.

    파라미터 유형별로 다른 변조 전략을 적용:
    - 직접 제어: HTTP 파라미터 → NULL/EMPTY/WHITE_SPACE/SPECIAL_CHAR 등
    - 간접 제어: DB 데이터 → DB_DATA_NULL/EMPTY/INVALID
    - 외부 연동: WireMock → EXTERNAL_ERROR/INVALID/EMPTY
    - 내부 전용: 제외 (length, toUpperCase 등)
    """
    if param.get("impact") != "RED":
        return []

    if _is_internal_only(param):
        return []

    reason_types = {r["type"] for r in param.get("reasons", [])}

    # 간접 제어 파라미터 (DB/외부연동/request attribute)
    if _is_indirect_param(param):
        return _determine_indirect_mutations(param, reason_types)

    # === 직접 제어 파라미터 (HTTP 요청으로 변조) ===
    mutations = []

    # Rule 1: NULL — 모든 RED
    mutations.append({
        "mutation": "NULL",
        "mutated_value": None,
        "reason": "RED 전체: 거의 항상 분기 존재",
        "control_type": "direct",
    })

    # === 숫자형 파라미터: 문자열 변조 대신 숫자형 변조 적용 ===
    if is_numeric_param(param):
        java_type = param.get("java_type", "")
        mutations.append({
            "mutation": "NEGATIVE",
            "mutated_value": -1,
            "reason": f"숫자형({java_type}): 음수 경계값",
            "control_type": "direct",
        })
        mutations.append({
            "mutation": "ZERO",
            "mutated_value": 0,
            "reason": f"숫자형({java_type}): 0 경계값",
            "control_type": "direct",
        })
        mutations.append({
            "mutation": "OVERFLOW",
            "mutated_value": NUMERIC_OVERFLOW_VALUES.get(java_type, 2147483648),
            "reason": f"숫자형({java_type}): 타입 최대값 초과(오버플로)",
            "control_type": "direct",
        })
        mutations.append({
            "mutation": "INVALID_FORMAT",
            "mutated_value": "NOT_A_NUMBER",
            "reason": f"숫자형({java_type}): 숫자가 아닌 값(타입 불일치)",
            "control_type": "direct",
        })
        # EMPTY/WHITE_SPACE/SPECIAL_CHAR/LENGTH_* 는 문자열 전용이므로 제외
        return mutations

    # Rule 2: EMPTY — 모든 RED (문자열형)
    mutations.append({
        "mutation": "EMPTY",
        "mutated_value": "",
        "reason": "RED 전체: isEmpty 체크 보편적",
        "control_type": "direct",
    })

    # Rule 3: WHITE_SPACE — DB_WHERE 또는 EQUALITY_CHECK
    if reason_types & {DB_WHERE, EQUALITY_CHECK}:
        triggers = reason_types & {DB_WHERE, EQUALITY_CHECK}
        mutations.append({
            "mutation": "WHITE_SPACE",
            "mutated_value": "   ",
            "reason": f"{'/'.join(sorted(triggers))}: trim 누락 버그 탐지",
            "control_type": "direct",
        })

    # Rule 4: SPECIAL_CHAR — DB_WHERE
    if DB_WHERE in reason_types:
        mutations.append({
            "mutation": "SPECIAL_CHAR",
            "mutated_value": "'; DROP TABLE --",
            "reason": "DB_WHERE: SQL injection 방어 검증",
            "control_type": "direct",
        })

    # Rule 5 & 6: LENGTH_EXCEEDED / LENGTH_SHRUNK
    # Prefer enriched ddl_max_length from collect-key-params metadata
    col_len = param.get("ddl_max_length") or _get_column_length(param.get("name", ""), ddl_columns)
    has_hint = _has_boundary_hint(param)
    if col_len or has_hint:
        max_len = col_len or 255
        mutations.append({
            "mutation": "LENGTH_EXCEEDED",
            "mutated_value": "A" * (max_len + 10),
            "reason": f"길이 제약: {max_len}자 초과",
            "control_type": "direct",
        })
        mutations.append({
            "mutation": "LENGTH_SHRUNK",
            "mutated_value": "A",
            "reason": "길이 제약: 최소값 테스트",
            "control_type": "direct",
        })

    # Rule 7: INVALID_FORMAT — 날짜/숫자 파싱 로직 있는 경우
    if _has_format_parsing(param):
        mutations.append({
            "mutation": "INVALID_FORMAT",
            "mutated_value": "NOT_A_VALID_FORMAT",
            "reason": "날짜/숫자 파싱 로직 감지",
            "control_type": "direct",
        })

    return mutations


def _determine_indirect_mutations(param: dict, reason_types: set) -> list[dict]:
    """간접 제어 파라미터에 대한 변조 목록 (범용).

    accessor 패턴과 reason 정보를 기반으로 판단하며,
    특정 프로젝트의 도메인 용어(enc_key, partner 등)에 의존하지 않음.

    판별 기준:
    - (db-derived) / getAttribute() → DB 데이터 변조 (SQL setup)
    - 외부 호출 패턴 → WireMock/Mock 서버 응답 변조
    """
    name = param.get("name", "")
    accessor = param.get("accessor", "")
    mutations = []

    # --- DB 데이터 변조 (DB에서 조회되는 값을 SQL setup으로 조작) ---
    if _is_db_derived_param(param) or _is_request_attribute_param(param):
        # 원본 accessor에서 필드명 추출 (로그/힌트용)
        field_hint = _extract_field_hint(accessor, name)

        mutations.append({
            "mutation": "DB_DATA_NULL",
            "mutated_value": f"DB record with {field_hint}=NULL",
            "reason": f"DB 데이터 변조: {field_hint}가 null인 레코드로 테스트",
            "control_type": "indirect_db",
            "setup_hint": f"INSERT/UPDATE record so that {field_hint} is NULL",
        })
        mutations.append({
            "mutation": "DB_DATA_EMPTY",
            "mutated_value": f"DB record with {field_hint}=''",
            "reason": f"DB 데이터 변조: {field_hint}가 빈 문자열인 레코드로 테스트",
            "control_type": "indirect_db",
            "setup_hint": f"INSERT/UPDATE record so that {field_hint} is empty string",
        })

        # BRANCH_CONDITION이 있으면 비정상 상태 테스트도 추가
        if BRANCH_CONDITION in reason_types:
            mutations.append({
                "mutation": "DB_DATA_INVALID",
                "mutated_value": f"DB record with {field_hint} in invalid state",
                "reason": f"DB 데이터 변조: {field_hint}가 비정상 상태인 레코드로 테스트",
                "control_type": "indirect_db",
                "setup_hint": f"INSERT/UPDATE record so that {field_hint} has invalid/inactive state",
            })

    # --- 외부 연동 변조 (WireMock/Mock 서버 응답 조작) ---
    if _is_external_call_param(param):
        call_hint = _extract_external_call_hint(param)

        mutations.append({
            "mutation": "EXTERNAL_ERROR",
            "mutated_value": "Mock returns HTTP 500",
            "reason": f"외부 연동 에러: {call_hint}가 500 에러를 반환하는 경우",
            "control_type": "indirect_wiremock",
            "setup_hint": f"Stub {call_hint} with status:500 response",
        })
        mutations.append({
            "mutation": "EXTERNAL_INVALID",
            "mutated_value": "Mock returns malformed response",
            "reason": f"외부 연동 변조: {call_hint}가 잘못된 응답을 반환하는 경우",
            "control_type": "indirect_wiremock",
            "setup_hint": f"Stub {call_hint} with body:'not-valid-json'",
        })
        mutations.append({
            "mutation": "EXTERNAL_EMPTY",
            "mutated_value": "Mock returns empty body",
            "reason": f"외부 연동 변조: {call_hint}가 빈 응답을 반환하는 경우",
            "control_type": "indirect_wiremock",
            "setup_hint": f"Stub {call_hint} with body:''",
        })

    return mutations


def _extract_field_hint(accessor: str, name: str) -> str:
    """accessor에서 사람이 읽을 수 있는 필드 힌트를 추출.

    예:
    - '(db-derived)partnerModel.getEnc_key()' → 'enc_key'
    - 'request.getAttribute("PARTNER_SEQ")' → 'PARTNER_SEQ'
    - '[return:getPartner]' → 'getPartner result'
    """
    # (db-derived) 접두사 제거
    clean = accessor.replace("(db-derived)", "")

    # getAttribute("KEY") 패턴
    attr_match = re.search(r'getAttribute\s*\(\s*"([^"]+)"\s*\)', clean)
    if attr_match:
        return attr_match.group(1)

    # getter 패턴: .getXxx() → xxx
    getter_match = re.search(r'\.(get\w+)\(\)$', clean)
    if getter_match:
        getter = getter_match.group(1)
        # getEnc_key → enc_key, getStatus → status
        if getter.startswith("get") and len(getter) > 3:
            return getter[3].lower() + getter[4:]
        return getter

    # [return:methodName] 패턴
    ret_match = re.match(r'\[return:(\w+)\]', clean)
    if ret_match:
        return f"{ret_match.group(1)} result"

    return name or "unknown_field"


def _extract_external_call_hint(param: dict) -> str:
    """외부 호출 대상의 힌트를 reason detail에서 추출.

    예: 'erpService.callApi(...)' → 'erpService.callApi'
    """
    for r in param.get("reasons", []):
        detail = str(r.get("detail", ""))
        # service.method(...) 패턴
        svc_match = re.search(r'(\w+(?:Service|Client|Api)\w*\.\w+)', detail, re.IGNORECASE)
        if svc_match:
            return svc_match.group(1)
        # 일반 외부 호출 패턴
        if EXTERNAL_CALL_DETAIL_PATTERNS.search(detail):
            return detail[:60]

    accessor = param.get("accessor", "")
    if EXTERNAL_CALL_DETAIL_PATTERNS.search(accessor):
        return accessor[:60]

    return "external API call"


# ---------------------------------------------------------------------------
# API 레벨 변조
# ---------------------------------------------------------------------------

def generate_api_level_mutations(api_path: str, http_method: str = "POST",
                                  content_type: str = "URLENC") -> list[dict]:
    """API 레벨 변조 패턴 6개 생성.

    Args:
        api_path: API 엔드포인트 경로
        http_method: 기대 HTTP 메서드
        content_type: URLENC | JSON | MULTIPART
    """
    wrong_method = "GET" if http_method.upper() == "POST" else "POST"
    wrong_ct = "application/xml" if content_type == "URLENC" else "application/x-www-form-urlencoded"

    return [
        {
            "id": "invalidInput_api_emptyBody",
            "mutation": "EMPTY_BODY",
            "description": "요청 body 없이/빈 body 전송",
            "mutated_value": "",
            "expected": "validation error",
        },
        {
            "id": "invalidInput_api_overflow",
            "mutation": "OVERFLOW",
            "description": "정상보다 훨씬 큰 데이터 전송 (10KB+ 반복 파라미터)",
            "mutated_value": "A" * 10240,
            "expected": "400 or validation error",
        },
        {
            "id": "invalidInput_api_xss",
            "mutation": "XSS_INJECTION",
            "description": "XSS/SQL injection 공격 문자열 전송",
            "mutated_value": "<script>alert('xss')</script>",
            "expected": "validation error or sanitized",
        },
        {
            "id": "invalidInput_api_badHeader",
            "mutation": "BAD_HEADER",
            "description": f"잘못된 Content-Type 전송 ({wrong_ct})",
            "mutated_value": wrong_ct,
            "expected": "415 or validation error",
        },
        {
            "id": "invalidInput_api_structureTamper",
            "mutation": "STRUCTURE_TAMPER",
            "description": "필드 타입 변경 / 추가 필드 삽입",
            "mutated_value": '{"__injected__": true, "nested": {"deep": 1}}',
            "expected": "validation error",
        },
        {
            "id": "invalidInput_api_wrongMethod",
            "mutation": "WRONG_METHOD",
            "description": f"잘못된 HTTP 메서드 전송 ({wrong_method} instead of {http_method})",
            "mutated_value": wrong_method,
            "expected": "405 Method Not Allowed",
        },
    ]
