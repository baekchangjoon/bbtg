"""
check-test-code: 생성된 테스트 코드(.java)와 관련 리소스 파일을 정적 검증합니다.

검증 항목:
  1. 금지 키워드: @MockBean, @Mock, mockStatic, @SpringBootTest, @Autowired, stubFor( 등
  2. 내부 클래스 import 금지: com.example.demo.* import 탐지
  3. WireMock JSON 매핑 파일 유효성 (JSON 파싱 + request/response 키)
  4. SQL 파일 존재 여부

  5. 생성 테스트 품질 검증 (R2 감사 결함 B1/B2/B4/B7/B8)

girihan 원본과의 차이:
  - LLM 마크다운 응답 파싱 제거 → .java 파일 직접 검증
  - extends TestBase 체크 제거 (우리 패턴은 TestBase 미사용)
  - 내부 패키지 import 검사 추가
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys


# 금지 키워드 목록
FORBIDDEN_KEYWORDS = [
    "@MockBean",
    "@Mock",
    "@InjectMocks",
    "org.mockito.",
    "Mockito.mock",
    "BDDMockito.",
    "@SpringBootTest",
    "@Autowired",
    "mockStatic",
    "MockedConstruction",
    "MockedStatic",
    "stubFor(",
    "WireMock.stubFor",
    ".stubFor(",
    "mockConstruction",
]

# 내부 패키지 import 패턴 (프로젝트 내부 클래스 import 금지)
# Auto-detect from --internal-package arg, or fallback to common patterns
_DEFAULT_INTERNAL_PACKAGES = [
    r'com\.example\.demo\.',
]


def _build_internal_import_pattern(packages: list[str]) -> re.Pattern:
    """Build regex pattern for internal package import detection."""
    if not packages:
        packages = _DEFAULT_INTERNAL_PACKAGES
    alternation = "|".join(packages)
    return re.compile(rf'^import\s+(?:{alternation})', re.MULTILINE)


INTERNAL_IMPORT_PATTERN = _build_internal_import_pattern(_DEFAULT_INTERNAL_PACKAGES)


def strip_java_comments(source: str) -> str:
    """Java 소스에서 주석 본문만 공백으로 치환한다 (줄 수·문자 오프셋 보존) — D3.

    금지 키워드 검사는 **실행되는 코드**를 대상으로 해야 한다. Step 0.5는 "기존 자산이
    in-process(@SpringBootTest / MockMvc)라서 재사용하지 않는다"는 판정 근거를 Javadoc에
    남기라고 요구하는데, 주석 본문까지 검사하면 그 설명이 곧바로 exit 1이 되어
    두 지침이 정면으로 충돌한다.

    문자열 리터럴은 보존한다 — 리터럴 안의 `//`·`/*`를 주석 시작으로 오인하면
    그 뒤 실제 코드가 통째로 사라져 진짜 위반을 놓치기 때문이다.
    """
    out = []
    i, n = 0, len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        # 문자열 / 문자 리터럴 (텍스트 블록 포함) — 그대로 통과
        if ch == '"' and source[i:i + 3] == '"""':
            out.append('"""')
            i += 3
            while i < n and source[i:i + 3] != '"""':
                out.append(source[i])
                i += 1
            out.append(source[i:i + 3])
            i += 3
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(ch)
            i += 1
            while i < n:
                out.append(source[i])
                if source[i] == "\\" and i + 1 < n:
                    out.append(source[i + 1])
                    i += 2
                    continue
                if source[i] == quote:
                    i += 1
                    break
                i += 1
            continue

        # 줄 주석
        if ch == "/" and nxt == "/":
            while i < n and source[i] != "\n":
                out.append(" ")
                i += 1
            continue

        # 블록 주석 (Javadoc 포함)
        if ch == "/" and nxt == "*":
            while i < n and source[i:i + 2] != "*/":
                out.append("\n" if source[i] == "\n" else " ")
                i += 1
            out.append("  ")
            i += 2
            continue

        out.append(ch)
        i += 1
    return "".join(out)


def _java_level_violations(java_path, java_code, java_release, runtime_image, test_source_root, dockerfile):
    """4d §10.3 — [JL] 수준별 정적 검사. 입력이 하나도 없으면 호출되지 않는다(기존 동작 불변). (violations, warnings) 반환."""
    sys.path.insert(0, str(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    from common_lib import java_level

    found, warned = [], []
    if java_release is not None:
        for line_no, label, minimum in java_level.scan_forbidden(_mask_java(java_code), java_release):
            found.append("[JL] %d행: %s 는 Java %d+ API — 대상 java_release=%d (docs/java-level-compat.md)"
                         % (line_no, label, minimum, java_release))
    if dockerfile and not runtime_image:
        warned.append("[JL] --dockerfile 은 runtime_image 없이는 비교할 수 없어 건너뜁니다 (runtime_image skipped)")
    elif dockerfile and runtime_image:
        base = _dockerfile_final_base(dockerfile)
        if base is None:
            found.append("[JL] Dockerfile 에서 FROM 을 읽을 수 없습니다: %s" % dockerfile)
        elif re.search(r"\$", base):
            warned.append("[JL] Dockerfile FROM %s 를 해석할 수 없어 runtime_image 비교를 건너뜁니다 (unresolved)" % base)
        elif base != runtime_image:
            found.append("[JL] Dockerfile FROM %s != runtime_image %s" % (base, runtime_image))
    if test_source_root and not _under_test_root(java_path, test_source_root):
        found.append("[JL] 테스트 파일이 test_source_root(%s) 밖입니다" % test_source_root)
    return found, warned


def _dockerfile_final_base(dockerfile):
    """마지막 `FROM` 단계(런타임 이미지)의 이미지 토큰. `--platform=…` 옵션·주석은 건너뛰고, `${VAR}`·`$VAR` 는 앞선
    `ARG VAR=default` 로 치환한다(기본값이 없으면 `$` 가 남아 호출부가 unresolved 경고로 처리). 못 읽으면 None."""
    try:
        with open(dockerfile, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except OSError:
        return None
    base, defaults = None, {}
    for line in lines:
        tokens = line.split("#", 1)[0].split()
        if not tokens:
            continue
        if tokens[0].upper() == "ARG" and len(tokens) >= 2 and "=" in tokens[1]:
            name, _, value = tokens[1].partition("=")
            defaults[name] = value.strip("'\"")
        elif tokens[0].upper() == "FROM" and len(tokens) >= 2:
            rest = [token for token in tokens[1:] if not token.startswith("--")]
            if rest:
                base = re.sub(r"\$\{(\w+)\}|\$(\w+)", lambda m: defaults.get(m.group(1) or m.group(2), m.group(0)), rest[0])
    return base


def _under_test_root(java_path, test_source_root):
    """절대 루트는 접두 비교, 상대 루트(모듈 경로 포함)는 java_path 의 연속 경로 구간으로 비교한다."""
    from pathlib import Path, PurePosixPath
    actual = Path(java_path).resolve()
    root = Path(test_source_root)
    if root.is_absolute():
        resolved_root = root.resolve()
        return resolved_root == actual or resolved_root in actual.parents
    wanted = [part for part in PurePosixPath(str(test_source_root).replace("\\", "/")).parts if part not in (".", "")]
    parts = list(actual.parent.parts)
    if not wanted:
        return True
    return any(parts[start:start + len(wanted)] == wanted for start in range(len(parts) - len(wanted) + 1))


def validate_java_file(java_path, internal_pattern=None, profile="http", batch_map=None, wiremock_dir=None, base_package=None, sql_dir=None,
                       java_release=None, runtime_image=None, test_source_root=None, dockerfile=None):
    """Java 테스트 파일을 정적 검증합니다.

    Returns:
        (is_valid, violations, warnings): bool, list[str], list[str]
        — warnings는 exit code에 영향을 주지 않는 '사람이 판단할 항목'이다.
    """
    if not os.path.exists(java_path):
        return False, [f"파일이 존재하지 않습니다: {java_path}"], []

    with open(java_path, 'r', encoding='utf-8') as f:
        raw_code = f.read()

    # D3: 주석/Javadoc 본문은 검사 대상에서 제외한다 (실행 코드만 검사)
    java_code = strip_java_comments(raw_code)

    violations = []
    pattern = internal_pattern or INTERNAL_IMPORT_PATTERN

    # 1. 금지 키워드 검사
    for kw in FORBIDDEN_KEYWORDS:
        if kw in java_code:
            violations.append(f"금지 키워드 발견: {kw}")

    # 2. 내부 클래스 import 검사
    internal_imports = pattern.findall(java_code)
    if internal_imports:
        for line in java_code.split('\n'):
            line = line.strip()
            if pattern.match(line):
                violations.append(f"내부 클래스 import 금지: {line}")

    # 3. 항상 참인 단언 검사 (S13)
    violations.extend(_find_always_true_assertions(java_code))

    warnings = _find_assertion_warnings(java_code)

    # 4. 생성 테스트 품질 검증 (R2 B1/B2/B4/B7/B8)
    quality_violations, quality_warnings = analyze_test_quality(java_code, profile=profile)
    violations.extend(quality_violations)
    warnings.extend(quality_warnings)

    # 5. batch 프로파일 규칙 BB1~BB7
    if profile == "scheduled":
        sb_violations, sb_warnings = analyze_scheduled_rules(
            java_code, _mask_java(java_code), _parse_methods(java_code), batch_map)
        violations.extend(sb_violations)
        warnings.extend(sb_warnings)
        violations.extend(analyze_forms_4b_rules(java_code, _mask_java(java_code), batch_map))

    if profile == "listener":
        lb_violations, lb_warnings = analyze_listener_rules(
            java_code, _mask_java(java_code), _parse_methods(java_code), batch_map, base_package=base_package)
        violations.extend(lb_violations)
        warnings.extend(lb_warnings)

    if profile == "dbjob":
        db_violations, db_warnings = analyze_dbjob_rules(
            java_code, _mask_java(java_code), _parse_methods(java_code), batch_map, base_package, sql_dir)
        violations.extend(db_violations)
        warnings.extend(db_warnings)

    if profile in ("batch", "scheduled"):
        violations.extend(_sql1_java(java_code))

    if profile == "batch":
        bb_violations, bb_warnings = analyze_batch_rules(
            java_code, _mask_java(java_code), _parse_methods(java_code), batch_map, wiremock_dir)
        violations.extend(bb_violations)
        warnings.extend(bb_warnings)

    if java_release is not None or test_source_root or dockerfile:
        level_violations, level_warnings = _java_level_violations(java_path, java_code, java_release, runtime_image, test_source_root, dockerfile)
        violations.extend(level_violations)
        warnings.extend(level_warnings)

    return len(violations) == 0, violations, warnings


# ---------------------------------------------------------------------------
# 테스트 유의미성 정적 검증 (S12/S13)
# ---------------------------------------------------------------------------

# 컨텍스트와 무관하게 **구조적으로 절대 실패할 수 없는** 단언만 위반으로 처리한다.
# (`assertFalse(rs.next())`는 술어가 PK/unique인지에 따라 유효할 수도 있으므로 제외 —
#  아래 _find_assertion_warnings의 경고 대상이다.)
_ALWAYS_TRUE_ASSERTIONS = [
    (re.compile(r'assert(?:True|That)\s*\([^;]*\.size\s*\(\s*\)\s*>=\s*0'),
     "항상 참인 단언: size() >= 0 은 언제나 참입니다. 정확한 건수를 assertEquals로 검증하세요"),
    (re.compile(r'assertTrue\s*\(\s*true\s*\)|assertFalse\s*\(\s*false\s*\)'
                r'|assertNotNull\s*\(\s*"[^"]*"\s*\)'),
     "항상 참인 단언: 리터럴에 대한 단언은 아무것도 검증하지 않습니다"),
]

# `assertFalse(<rs>.next())` 탐지 — 변수명을 캡처한다
_ASSERT_FALSE_NEXT = re.compile(r'assertFalse\s*\(\s*(?:!\s*)?(\w+)\s*\.\s*next\s*\(\s*\)\s*\)')
# 같은 ResultSet에 대한 선행 next() 소비 (assertTrue/if/while/단독 호출 모두 포함)
_NEXT_CONSUMED = r'(?<!assertFalse\()\b{var}\s*\.\s*next\s*\(\s*\)'


def _find_always_true_assertions(java_code: str) -> list:
    found = []
    for pattern, message in _ALWAYS_TRUE_ASSERTIONS:
        if pattern.search(java_code):
            found.append(message)
    return found


def _find_assertion_warnings(java_code: str) -> list:
    """실패 처리하지 않는 경고 — 정적으로 유효성을 단정할 수 없는 단언.

    `assertFalse(rs.next())`는 두 가지 의미를 모두 가질 수 있다:
      (a) 선행 next() 소비 없음 → "행이 존재하지 않음/삭제됨" 검증. **유효하다**(행이 남아 있으면 실패).
      (b) 선행 next() 소비 있음 → "추가 행 없음"(중복 없음) 검증.
          술어가 **PK/unique**면 DB가 이미 보장하므로 공허하고(S13),
          non-unique 키면 중복 INSERT 결함을 잡는 **유효한** cardinality 단언이다.
    술어 컬럼이 PK인지 여부는 정적으로 알 수 없으므로 (b)만 경고로 남기고 위반 처리하지 않는다.
    """
    warnings = []
    for m in _ASSERT_FALSE_NEXT.finditer(java_code):
        var = m.group(1)
        preceding = java_code[:m.start()]
        # 같은 메서드/블록 범위로 좁히기 위해 직전 executeQuery 이후 구간만 본다
        last_query = max(preceding.rfind("executeQuery"), preceding.rfind("execute("))
        window = preceding[last_query:] if last_query >= 0 else preceding
        if re.search(_NEXT_CONSUMED.format(var=re.escape(var)), window):
            warnings.append(
                f"[warn] assertFalse({var}.next()): 선행 {var}.next() 소비가 있는 "
                f"cardinality 단언입니다. 조회 술어가 PK/unique 컬럼이면 DB가 유일성을 이미 "
                f"보장하므로 이 단언은 공허합니다(항상 참). non-unique 키에 대한 중복 검증이면 "
                f"유효하니 그대로 두세요 — 술어 컬럼을 확인하세요")
    return warnings


# ---------------------------------------------------------------------------
# 생성 테스트 품질 정적 검증 (R2 감사 결함 B1/B2/B4/B7/B8)
#
# 설계 원칙 — 오탐을 만들지 않는다:
#   1) 모든 구조 스캔은 **문자열 리터럴/주석을 공백으로 마스킹한 사본** 위에서 한다.
#      (Javadoc 안의 `@SpringBootTest` 언급을 위반으로 잡았던 D3 류의 오탐 방지)
#   2) 정적으로 단정할 수 없는 항목은 violation이 아니라 warning으로 낸다.
#   3) 판단 근거가 메서드 밖에 있으면(파라미터로 넘어온 값 등) 검사를 **건너뛴다**.
# ---------------------------------------------------------------------------

_JAVA_BLOCK_KEYWORDS = {
    "if", "for", "while", "switch", "catch", "try", "do", "else", "return",
    "new", "case", "synchronized", "assert", "throw", "yield",
}

# 단일 인자를 받는 JUnit/Hamcrest 단언 — "No/Not"이 이름에 들어가지만 부수효과 부재 단언이 아니다
_JUNIT_NEGATIVE_ASSERTIONS = {
    "assertNotNull", "assertNotSame", "assertNotEquals", "assertDoesNotThrow",
    "assertNull", "assertNotEmpty",
}


def _mask_java(code: str) -> str:
    """문자열/문자 리터럴과 주석의 **내용**을 공백으로 치환한 사본을 만든다.

    길이와 오프셋이 원본과 1:1로 보존되므로, 마스킹된 사본에서 찾은 위치를
    원본에 그대로 적용할 수 있다. 구분자(`"`, `/*`)는 남겨 구조 파싱을 돕는다.
    """
    out = []
    i = 0
    n = len(code)
    while i < n:
        ch = code[i]
        nxt = code[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            out.append("  ")
            i += 2
            while i < n and code[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if ch == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (code[i] == "*" and i + 1 < n and code[i + 1] == "/"):
                out.append("\n" if code[i] == "\n" else " ")
                i += 1
            out.append("  ")
            i += 2
            continue
        if ch == '"' and code[i:i + 3] == '"""':
            out.append('"""')
            i += 3
            while i < n and code[i:i + 3] != '"""':
                out.append("\n" if code[i] == "\n" else " ")
                i += 1
            out.append('"""')
            i += 3
            continue
        if ch in ('"', "'"):
            quote = ch
            out.append(quote)
            i += 1
            while i < n and code[i] != quote:
                if code[i] == "\\" and i + 1 < n:
                    out.append("  ")
                    i += 2
                    continue
                out.append("\n" if code[i] == "\n" else " ")
                i += 1
            out.append(quote)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _match_brace(masked: str, open_idx: int) -> int:
    """`{`(또는 `(`)의 짝이 되는 닫는 위치를 반환한다. 못 찾으면 len(masked)."""
    pairs = {"{": "}", "(": ")", "[": "]"}
    opener = masked[open_idx]
    closer = pairs[opener]
    depth = 0
    for i in range(open_idx, len(masked)):
        if masked[i] == opener:
            depth += 1
        elif masked[i] == closer:
            depth -= 1
            if depth == 0:
                return i
    return len(masked)


def _paren_content(masked: str, open_idx: int) -> str:
    end = _match_brace(masked, open_idx)
    return masked[open_idx + 1:end]


class _JavaMethod:
    """정적 분석용 최소 메서드 표현 (마스킹된 본문 + 원본 본문)."""

    def __init__(self, name, params, annotations, body, body_masked):
        self.name = name
        self.params = params            # set[str] — 파라미터 이름
        self.annotations = annotations  # set[str]
        self.body = body                # 원본 텍스트 (SQL 리터럴 검사용)
        self.body_masked = body_masked  # 리터럴/주석 마스킹된 텍스트 (구조 검사용)


_METHOD_HEAD = re.compile(r'\b([A-Za-z_]\w*)\s*\(([^()]*)\)\s*(?:throws\s+[\w.,\s]+?)?\{')


def _param_names(params_src: str) -> set:
    names = set()
    for part in params_src.split(","):
        tokens = re.findall(r'[A-Za-z_]\w*', part)
        if tokens:
            names.add(tokens[-1])
    return names


def _parse_methods(java_code: str) -> list:
    """메서드 선언을 추출한다. 중첩 클래스의 메서드도 포함한다."""
    masked = _mask_java(java_code)
    methods = []
    for m in _METHOD_HEAD.finditer(masked):
        name = m.group(1)
        if name in _JAVA_BLOCK_KEYWORDS:
            continue
        prefix = masked[:m.start()].rstrip()
        if prefix.endswith(".") or prefix.endswith("new"):
            continue
        brace = masked.index("{", m.end() - 1)
        end = _match_brace(masked, brace)
        # 애노테이션: 직전 `;`/`{`/`}` 이후 ~ 메서드 헤드 시작까지
        cut = max(prefix.rfind(";"), prefix.rfind("{"), prefix.rfind("}"))
        window = masked[cut + 1:m.start()]
        annotations = {a.rsplit('.', 1)[-1] for a in re.findall(r'@([\w.]+)', window)}   # FQN 어노테이션(@org.junit…Test)도 단순명으로
        methods.append(_JavaMethod(
            name=name,
            params=_param_names(m.group(2)),
            annotations=annotations,
            body=java_code[brace + 1:end],
            body_masked=masked[brace + 1:end],
        ))
    return methods


# ── 요청(request) 영역 추출 ────────────────────────────────────────────────
#
# "이 메서드가 서버에 실제로 보낸 것"에 등장하는 식별자 집합을 구한다.
# 요청이 헬퍼를 통해 나가는 경우(petclinic `postJsonExpectingError(body, …)`)를
# 놓치지 않도록, 같은 파일의 요청 수행 헬퍼는 **호출 인자 + 헬퍼 본문**을 함께 본다.

_REQUEST_MARKERS = ("given(", ".when(", ".post(", ".put(", ".patch(",
                    ".delete(", ".get(", ".body(")


_CHAIN_MARKERS = (".when(", ".post(", ".put(", ".patch(", ".delete(")


def _statements(body_masked: str) -> list:
    """괄호/중괄호 depth 0의 `;` 기준으로 문장을 자른다."""
    stmts = []
    depth = 0
    start = 0
    for i, ch in enumerate(body_masked):
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == ";" and depth == 0:
            stmts.append(body_masked[start:i])
            start = i + 1
    if start < len(body_masked):
        stmts.append(body_masked[start:])
    return stmts


def _request_chains(body_masked: str) -> list:
    """요청을 보내는 문장의 **요청 쪽**(`.then(` 이전) 텍스트.

    체인 시작점 이름에 의존하지 않는다. 지원 클래스를 상속해 쓰는 정상 패턴
    (`authenticated().contentType(...).body(...)`, 시작 헬퍼가 **다른 파일**에 있음)에서
    요청 본문을 통째로 놓치는 오탐을 막기 위해, 문장 단위로 판별한다.
    """
    parts = []
    for stmt in _statements(body_masked):
        if not any(mark in stmt for mark in _CHAIN_MARKERS):
            continue
        cut = stmt.find(".then(")
        parts.append(stmt if cut < 0 else stmt[:cut])
    return parts


def _is_request_helper(method: _JavaMethod) -> bool:
    return any(mark in method.body_masked for mark in _REQUEST_MARKERS)


def _request_region(method: _JavaMethod, by_name: dict, depth: int = 2) -> str:
    parts = list(_request_chains(method.body_masked))
    if depth > 0:
        for m in re.finditer(r'\b([A-Za-z_]\w*)\s*\(', method.body_masked):
            callee = by_name.get(m.group(1))
            if callee is None or callee.name == method.name:
                continue
            if not _is_request_helper(callee):
                continue
            parts.append(_paren_content(method.body_masked, m.end() - 1))
            parts.append(_request_region(callee, by_name, depth - 1))
    return " ".join(parts)


_LOCAL_DECL = re.compile(
    r'(?<![.\w])(?:final\s+)?[A-Za-z_][\w.]*(?:<[^<>;{}]*>)?(?:\s*\[\s*\])?\s+(\w+)\s*=')
_ASSIGNMENT = re.compile(r'\b([A-Za-z_]\w*)\s*=(?!=)([^;]*);')


def _declared_locals(method: _JavaMethod) -> set:
    return set(_LOCAL_DECL.findall(method.body_masked)) - method.params


def _expand_region(region: str, method: _JavaMethod, rounds: int = 2) -> set:
    """요청 영역이 참조하는 지역변수의 초기화식을 펼쳐 식별자 집합을 만든다.

    `String malformed = "{…" + f.lastName + "\"";` 처럼 요청 본문이 지역변수를 거쳐
    조립되는 정상 패턴을 오탐하지 않기 위해 필요하다.
    """
    assignments = {}
    for m in _ASSIGNMENT.finditer(method.body_masked):
        assignments.setdefault(m.group(1), []).append(m.group(2))
    ids = set(re.findall(r'[A-Za-z_]\w*', region))
    for _ in range(rounds):
        added = set()
        for name in list(ids):
            for rhs in assignments.get(name, []):
                added |= set(re.findall(r'[A-Za-z_]\w*', rhs))
        if added <= ids:
            break
        ids |= added
    return ids


# ── B2: 실패 경로의 "행 미생성" 단언이 요청에 담긴 값을 키로 쓰는가 ──────────

_NO_SIDE_EFFECT_HELPER = re.compile(
    r'\b((?:verify|assert|expect|check)[A-Za-z]*(?:No|Not|Zero)[A-Za-z]*)\s*'
    r'\(\s*([A-Za-z_]\w*(?:\.\w+)*)\s*\)')
_ZERO_COUNT_CALL = re.compile(
    r'assertEquals\s*\(\s*0\s*,\s*[A-Za-z_]\w*\s*\(\s*([A-Za-z_]\w*(?:\.\w+)*)\s*\)')
_NONZERO_COUNT_CALL = re.compile(
    r'assertEquals\s*\(\s*[1-9]\d*\s*,\s*[A-Za-z_]\w*\s*\(\s*([A-Za-z_]\w*(?:\.\w+)*)\s*\)')
_JDBC_BIND = re.compile(r'\.\s*set[A-Za-z]+\s*\(\s*1\s*,\s*([A-Za-z_]\w*(?:\.\w+)*)\s*\)')


def _side_effect_keys(method: _JavaMethod) -> tuple:
    """(zero_keys, nonzero_keys) — 부수효과 부재 단언이 사용한 키 표현식."""
    body = method.body_masked
    zero, nonzero = set(), set()

    for m in _NO_SIDE_EFFECT_HELPER.finditer(body):
        if m.group(1) in _JUNIT_NEGATIVE_ASSERTIONS:
            continue
        zero.add(m.group(2))
    zero |= set(_ZERO_COUNT_CALL.findall(body))
    nonzero |= set(_NONZERO_COUNT_CALL.findall(body))

    # 인라인 JDBC: `SELECT COUNT(*) …` + `ps.setXxx(1, KEY)` + `assertEquals(0, …)`
    for m in re.finditer(r'COUNT\s*\(', method.body):
        window_src = method.body[m.start():m.start() + 900]
        window_masked = body[m.start():m.start() + 900]
        bind = _JDBC_BIND.search(window_masked)
        if not bind:
            continue
        if re.search(r'assertEquals\s*\(\s*0\s*,', window_masked):
            zero.add(bind.group(1))
        elif re.search(r'assertEquals\s*\(\s*[1-9]\d*\s*,', window_masked):
            nonzero.add(bind.group(1))
        del window_src
    return zero, nonzero


def _key_in_region(key: str, region_ids: set) -> bool:
    """키 표현식(`f.lastName`)의 **모든** 토큰이 요청 영역에 등장하는가.

    베이스 식별자만 보면 `f.lastName`을 보낸 요청에서 `f.sentinelLastName`을 세는
    (=다른 행을 세는) 경우를 놓친다.
    """
    return set(key.split(".")) <= region_ids


_FAILURE_PATH_PREFIXES = ("invalidinput", "errorpath")


def _is_failure_path(method: _JavaMethod, by_name: dict) -> bool:
    """실패 경로 케이스인가 — 이름 규약 또는 4xx/5xx 상태코드 단언으로 판정.

    성공 경로에서 count==0을 세는 것은 "갱신되었고 복제되지 않았다"처럼 시드된 행을
    대상으로 하는 정당한 단언일 수 있으므로 B2 위반 대상에서 제외한다.
    """
    lowered = method.name.lower()
    if lowered.startswith(_FAILURE_PATH_PREFIXES):
        return True
    for status in _STATUS_LITERAL.findall(_effective_body(method, by_name)):
        if int(status) >= 400:
            return True
    return False


def _check_side_effect_keys(methods: list, by_name: dict) -> tuple:
    violations, warnings = [], []
    for method in methods:
        zero_keys, nonzero_keys = _side_effect_keys(method)
        if not zero_keys and not nonzero_keys:
            continue
        region = _request_region(method, by_name)
        if not region.strip():
            continue  # 이 메서드에서 나가는 요청을 특정할 수 없음 → 판단 보류
        region_ids = _expand_region(region, method)
        locals_ = _declared_locals(method)
        failure_path = _is_failure_path(method, by_name)

        for key in sorted(zero_keys):
            base = key.split(".")[0]
            if base not in locals_:
                continue  # 파라미터/상수/필드 → 요청과의 관계를 정적으로 알 수 없음
            if _key_in_region(key, region_ids):
                continue
            if not failure_path:
                warnings.append(
                    f"[warn][B2] {method.name}(): count=0 단언의 키 `{key}`가 요청에 실려 "
                    f"있지 않습니다. setup이 심은 행이 사라졌음을 보는 단언이면 정상입니다")
                continue
            violations.append(
                f"[B2] {method.name}(): '행 미생성' 단언의 키 `{key}`가 이 메서드가 보낸 "
                f"요청 어디에도 실려 있지 않습니다 — 그 키의 행은 애초에 만들어질 수 없으므로 "
                f"이 단언은 구조적으로 항상 참입니다. 요청 본문/경로/쿼리에 실제로 담은 값을 "
                f"키로 쓰거나, 요청에 식별자가 없으면 총행수 델타로 검증하고 그것도 불가능하면 "
                f"'상태코드 전용 테스트'로 라벨하세요")
        for key in sorted(nonzero_keys):
            base = key.split(".")[0]
            if base not in locals_ or _key_in_region(key, region_ids):
                continue
            warnings.append(
                f"[warn][B2] {method.name}(): 부수효과 단언의 키 `{key}`가 이 메서드가 보낸 "
                f"요청에 실려 있지 않습니다. 대조군 행 불변 검증이면 정상이지만, 실패 경로의 "
                f"'행 미생성' 검증 의도였다면 요청에 담긴 값을 키로 바꾸세요")
    return violations, warnings


# ── B1: 음성(부재) 이벤트 단언에 관측 장치 생존 센티널이 있는가 ─────────────

_NEGATIVE_EVENT_METHOD = re.compile(
    r'^(?:assert|verify|expect|check)[A-Za-z]*?(?:No|Not)[A-Za-z]*?'
    r'(?:Event|Message|Record|Publish|Kafka|Topic)[A-Za-z]*$')
_EMPTY_ASSERTIONS = (
    re.compile(r'assertTrue\s*\(\s*[A-Za-z_][\w.]*\s*\.\s*isEmpty\s*\(\s*\)'),
    re.compile(r'assertEquals\s*\(\s*0\s*,\s*[A-Za-z_][\w.]*\s*\.\s*size\s*\(\s*\)'),
)
_SENTINEL_MARKERS = ("sentinel", "livenessprobe", "canarymessage")
_PRODUCER_MARKERS = ("KafkaProducer", "ProducerRecord", "RabbitTemplate", "JmsTemplate")


def _check_negative_event_sentinel(java_code: str, masked: str, methods: list) -> list:
    negative = []
    for method in methods:
        if _NEGATIVE_EVENT_METHOD.match(method.name):
            negative.append(method.name)
            continue
        if ".poll(" in method.body_masked and any(
                p.search(method.body_masked) for p in _EMPTY_ASSERTIONS):
            negative.append(method.name)
    if not negative:
        return []

    lowered = masked.lower()
    has_sentinel = any(marker in lowered for marker in _SENTINEL_MARKERS)
    has_producer = any(marker in masked for marker in _PRODUCER_MARKERS)
    if has_sentinel or has_producer:
        return []
    return [
        f"[B1] 이벤트 미발행(음성) 단언 {sorted(set(negative))} 이 있는데 관측 장치 생존을 "
        f"증명하는 센티널이 없습니다 — 브로커 주소가 틀리거나 컨슈머가 죽어도 '수신 0건'은 "
        f"그대로 참이 되어 단언이 전부 GREEN이 됩니다. 관측 창 종료 직후 테스트가 직접 "
        f"알려진 센티널 메시지를 같은 토픽에 발행하고 그 센티널을 수신했는지 단언하세요 "
        f"(수신하지 못하면 '이벤트가 없다'가 아니라 '관측 장치가 죽었다'이므로 실패해야 합니다)"
    ]


# ── B4: 같은 상태코드를 기대하는 케이스가 둘 이상인데 본문 구분 단언이 없는가 ──

_STATUS_LITERAL = re.compile(r'\.statusCode\s*\(\s*(\d{3})\s*\)')
_BODY_CALL = re.compile(r'\.body\s*\(')


def _has_body_discriminator(body_masked: str) -> bool:
    if "jsonPath(" in body_masked or "extract(" in body_masked:
        return True
    for m in _BODY_CALL.finditer(body_masked):
        args = _paren_content(body_masked, m.end() - 1)
        depth = 0
        top_level_commas = 0
        for ch in args:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth -= 1
            elif ch == "," and depth == 0:
                top_level_commas += 1
        if top_level_commas >= 1:  # .body("path", matcher) → 응답 본문 단언
            return True
    return False


def _effective_body(method: _JavaMethod, by_name: dict) -> str:
    """메서드 본문 + **응답 단언을 대신 수행하는** 같은 파일 헬퍼의 본문.

    상태코드 단언이 헬퍼에 위임된 정상 패턴(`postJsonExpectingError(body, 400, …)`)을
    오탐하지 않기 위해 인라인한다. 단 `.statusCode(`가 없는 헬퍼(스텁 등록, SQL 실행 등)는
    인라인하지 않는다 — 무관한 헬퍼의 `.body(...)`가 구분 단언으로 오인되면 미탐이 된다.
    """
    parts = [method.body_masked]
    for m in re.finditer(r'\b([A-Za-z_]\w*)\s*\(', method.body_masked):
        callee = by_name.get(m.group(1))
        if callee is None or callee.name == method.name:
            continue
        if ".statusCode(" not in callee.body_masked:
            continue
        parts.append(callee.body_masked)
    return "\n".join(parts)


_WHEN_CALL = re.compile(r'\.\s*when\s*\(\s*\)')
_HTTP_VERB_CALL = re.compile(r'\.\s*(post|put|patch|delete|get|head|options)\s*\(')


def _endpoints(method: _JavaMethod, by_name: dict, depth: int = 1) -> set:
    """이 메서드가 때리는 (HTTP 메서드, 경로 표현식) 집합.

    `.when()` 바로 뒤의 호출만 본다 — `map.get(...)` 같은 무관한 호출을 엔드포인트로
    오인하지 않기 위해서다. 경로 표현식은 **원본 소스**에서 읽는다(마스킹하면 서로 다른
    경로 리터럴이 같은 길이의 공백으로 뭉개져 다른 엔드포인트가 한 덩어리가 된다).
    """
    keys = set()
    body_m = method.body_masked
    for m in _WHEN_CALL.finditer(body_m):
        vm = _HTTP_VERB_CALL.search(body_m, m.end())
        if not vm:
            continue
        open_idx = vm.end() - 1
        close = _match_brace(body_m, open_idx)
        arg = re.sub(r'\s+', '', method.body[open_idx + 1:close])
        keys.add((vm.group(1), arg))
    if depth > 0:
        for m in re.finditer(r'\b([A-Za-z_]\w*)\s*\(', body_m):
            callee = by_name.get(m.group(1))
            # 응답 단언까지 대신 수행하는 헬퍼만 따라간다. WireMock 스텁 등록처럼
            # 테스트 인프라를 때리는 헬퍼의 경로가 대상 엔드포인트로 섞이면 안 된다.
            if (callee is not None and callee.name != method.name
                    and ".statusCode(" in callee.body_masked):
                keys |= _endpoints(callee, by_name, depth - 1)
    return keys


def _check_status_discriminators(methods: list, by_name: dict) -> list:
    """같은 엔드포인트에서 같은 상태코드를 기대하는 케이스가 둘 이상인데
    응답 본문의 구분 필드를 단언하지 않으면 위반.

    엔드포인트가 다르면 요청 자체가 케이스를 구분하므로 묶지 않는다
    (`GET /x` 404 와 `PUT /x` 404 는 서로 혼동될 수 없다).
    """
    by_key = {}
    missing = {}
    for method in methods:
        if "Test" not in method.annotations and "ParameterizedTest" not in method.annotations:
            continue
        effective = _effective_body(method, by_name)
        statuses = set(_STATUS_LITERAL.findall(effective))
        if not statuses:
            continue
        endpoints = _endpoints(method, by_name)
        if not endpoints:
            continue  # 엔드포인트를 특정할 수 없으면 판단 보류
        discriminated = _has_body_discriminator(effective)
        for status in statuses:
            for endpoint in endpoints:
                key = (status, endpoint)
                by_key.setdefault(key, []).append(method.name)
                if not discriminated:
                    missing.setdefault(key, []).append(method.name)

    violations = []
    for key in sorted(missing):
        status, (verb, path) = key
        if len(set(by_key.get(key, []))) < 2:
            continue  # 같은 상태코드를 기대하는 케이스가 하나뿐이면 구분할 대상이 없다
        violations.append(
            f"[B4] {verb.upper()} {path} 에서 상태코드 {status}을(를) 기대하는 케이스가 "
            f"{len(set(by_key[key]))}건인데 {sorted(set(missing[key]))} 은(는) 응답 본문 "
            f"구분 필드를 단언하지 않습니다 — 서로 다른 분기가 같은 상태코드로 수렴하면 "
            f"상태코드만으로는 어느 분기를 탔는지 판별할 수 없어 분기 로직을 바꿔도 GREEN입니다. "
            f"에러 코드/메시지 등 분기별로 달라지는 응답 필드를 함께 단언하세요")
    return violations


# ── B8: @BeforeAll이 셋업 실패를 삼키고 더미값으로 진행하는가 ────────────────

_DUMMY_LITERAL = re.compile(
    r'\b[A-Za-z_]\w*\s*=\s*"([^"]*)"', re.IGNORECASE)
_DUMMY_WORDS = re.compile(r'(?i)(dummy|fake|placeholder|todo|changeme|xxxx|not-?a-?token)')
_SETUP_HTTP_MARKERS = ("given(", "RestAssured", "HttpClient", "HttpURLConnection",
                       "WebClient", "HttpRequest")
_FAILURE_SIGNALS = ("throw ", "throw\n", "fail(", "Assumptions.", "assumeTrue",
                    "assertTrue", "assertNotNull", "assertEquals", "requireNonNull")


def _check_setup_silent_fallback(methods: list, check_http: bool = True) -> list:
    violations = []
    for method in methods:
        if not ({"BeforeAll", "BeforeEach"} & method.annotations):
            continue
        body_masked = method.body_masked
        # 위치는 **마스킹된 본문**에서 찾고(주석 속 언급은 이미 지워졌다), 리터럴 내용은
        # 같은 오프셋의 원본에서 읽는다 — Javadoc의 "dummy-token" 설명을 오탐하지 않는다.
        for m in _DUMMY_LITERAL.finditer(body_masked):
            literal = method.body[m.start(1):m.end(1)]
            if _DUMMY_WORDS.search(literal):
                violations.append(
                    f"[B8] {method.name}(): 셋업에서 더미 리터럴 \"{literal}\"을(를) "
                    f"대입합니다 — 셋업 실패가 더미값으로 위장되어 이후 테스트가 인증/권한 오류 "
                    f"폭탄으로 바뀝니다. 셋업이 실패하면 그 자리에서 즉시 실패시키세요 "
                    f"(fail(...) 또는 예외 전파)")
                break
        if not check_http or not any(marker in body_masked for marker in _SETUP_HTTP_MARKERS):
            continue
        if any(signal in body_masked for signal in _FAILURE_SIGNALS):
            continue
        swallows = False
        for m in re.finditer(r'\bcatch\s*\(', body_masked):
            brace = body_masked.find("{", m.end())
            if brace >= 0 and _ASSIGNMENT.search(
                    body_masked[brace:_match_brace(body_masked, brace)]):
                swallows = True
        for m in re.finditer(r'\belse\s*\{', body_masked):
            brace = body_masked.index("{", m.start())
            if _ASSIGNMENT.search(body_masked[brace:_match_brace(body_masked, brace)]):
                swallows = True
        if swallows:
            violations.append(
                f"[B8] {method.name}(): 셋업에서 HTTP 호출을 하고 그 실패를 catch/else "
                f"분기에서 대입으로 흡수하는데, 실패 시 중단시키는 코드(fail/throw/assert)가 "
                f"없습니다 — 셋업 실패가 조용히 통과되어 이후 전 테스트가 잘못된 이유로 "
                f"실패합니다. 실패하면 즉시 fail(...)로 중단하세요")
    return violations


# ── B7: testId가 실행 간 불변인가 (동시 실행 시 서로의 데이터 삭제) ──────────

_RUN_SCOPED_MARKERS = ("UUID", "nanoTime", "currentTimeMillis", "RUN_ID", "runId",
                       "nextLong", "nextInt", "randomUUID", "Random")


def _check_testid_determinism(methods: list) -> list:
    warnings = []
    for method in methods:
        if method.name != "testId":
            continue
        if "hashCode" not in method.body_masked:
            continue
        if any(marker in method.body_masked for marker in _RUN_SCOPED_MARKERS):
            continue
        warnings.append(
            "[warn][B7] testId()가 메서드명 해시만으로 만들어져 실행 간 불변입니다. "
            "테스트 시작 시 선제 DELETE를 하는 패턴과 결합하면 같은 스위트를 동시에 2회 "
            "실행할 때 서로의 데이터를 지웁니다 — 실행 단위 난수 접두어(RUN_ID)를 섞으세요")
    return warnings


# ── SQLSPLIT: SQL 실행 문맥의 naive `.split(";")` 금지 (독푸딩 실측 결함) ────
#
# 생성 테스트의 executeSqlTemplate 류 헬퍼가 따옴표를 무시하고 `;` 로 문장을 자르면,
# SPECIAL_CHAR 변조값('a;b') 같은 리터럴 안의 세미콜론에서 문장이 끊겨 teardown 이
# 부분 실행되고 다른 테스트의 행까지 삭제된 실측 사례가 있다.
#
# 오탐 방지 — 판정 근거를 좁게 잡는다 (모두 **같은 메서드 안**에서):
#   1) split 인자에 세미콜론이 든 문자열 리터럴 (";", "\\s*;\\s*" 류)일 것
#   2) SQL 실행 증거(Statement / execute*/addBatch)가 있을 것
#   3) split 대상이 SQL 과 연결될 것 — 수신자 식별자(대입 추적 포함)가 sql/ddl/script
#      류 이름이거나, 메서드가 .sql 리소스를 읽을 것(getResourceAsStream / ".sql")
#   → 일반 문자열 split(헤더 `application/json;charset=...` 등)은 잡지 않는다.

_SPLIT_CALL = re.compile(r'\.\s*split\s*\(')
_SQLISH_NAME = re.compile(r'(?i)(sql|ddl|script|stmt|query)')
_SQL_EXEC_EVIDENCE = re.compile(
    r'\bStatement\b|\.\s*execute(?:Update|Query|Batch|LargeUpdate|LargeBatch)?\s*\(|\.\s*addBatch\s*\(')
_QUOTED_SEMICOLON = re.compile(r'["\'][^"\']*;')
# 체인 수신자가 리소스 읽기에서 직접 나온 경우(new String(is.readAllBytes()) 류)의 증거 토큰
_RESOURCE_READ_TOKEN = re.compile(
    r'getResourceAsStream|readAllBytes|readString|readAllLines')


def _chain_receiver_start(masked: str, close_idx: int) -> int:
    """`.split(` 앞이 `)` 로 끝나는 체인일 때, 체인 표현식의 시작 인덱스를 되짚는다.

    close_idx 는 체인 마지막 호출의 닫는 괄호 위치다. `x.trim()`, `a.b(c).d()`,
    `new String(is.readAllBytes(), UTF_8)` 같은 체인을 왼쪽으로 균형 괄호 단위로 걷는다.
    """
    k = close_idx
    while k >= 0:
        if masked[k] == ')':
            depth = 0
            while k >= 0:
                if masked[k] == ')':
                    depth += 1
                elif masked[k] == '(':
                    depth -= 1
                    if depth == 0:
                        break
                k -= 1
            k -= 1
        while k >= 0 and masked[k] in " \t\n\r":
            k -= 1
        while k >= 0 and (masked[k].isalnum() or masked[k] in "_$"):
            k -= 1
        while k >= 0 and masked[k] in " \t\n\r":
            k -= 1
        if k >= 0 and masked[k] == '.':
            k -= 1
            continue
        break
    return k + 1


def _check_naive_sql_split(methods: list) -> list:
    violations = []
    for method in methods:
        bm = method.body_masked
        if not _SQL_EXEC_EVIDENCE.search(bm):
            continue
        reads_sql_resource = ("getResourceAsStream" in bm) or (".sql" in method.body)
        for m in _SPLIT_CALL.finditer(bm):
            open_idx = m.end() - 1
            close = _match_brace(bm, open_idx)
            arg_src = method.body[open_idx + 1:close]
            if not _QUOTED_SEMICOLON.search(arg_src):
                continue  # 세미콜론 분할이 아니거나 리터럴 인자가 아님 → 판단 보류

            # 수신자: 식별자면 대입을 추적해 sql 계열인지 본다. 체인 호출(`...).split`)이면
            # 체인 표현식을 되짚어 기저 식별자/토큰이 SQL 계열이거나 체인 자체가 리소스
            # 읽기(getResourceAsStream/readAllBytes 류)에서 나온 경우에만 연결로 판정한다 —
            # "메서드가 .sql 을 읽는다"는 사실만으로 무관한 체인 split(헤더 파싱 등)을
            # 위반으로 모는 오탐(Claude 재현)을 막는다.
            j = m.start() - 1
            while j >= 0 and bm[j] in " \t\n\r":
                j -= 1
            if j >= 0 and bm[j] == ")":
                chain_start = _chain_receiver_start(bm, j)
                chain_text = bm[chain_start:m.start()]
                chain_ids = _expand_region(chain_text, method)
                connected = (any(_SQLISH_NAME.search(cid) for cid in chain_ids)
                             or (reads_sql_resource
                                 and bool(_RESOURCE_READ_TOKEN.search(chain_text))))
            else:
                end = j + 1
                while j >= 0 and (bm[j].isalnum() or bm[j] in "_$"):
                    j -= 1
                receiver = bm[j + 1:end]
                if not receiver:
                    continue
                receiver_ids = _expand_region(receiver, method)
                connected = (any(_SQLISH_NAME.search(rid) for rid in receiver_ids)
                             or reads_sql_resource)
            if not connected:
                continue

            violations.append(
                f"[SQLSPLIT] {method.name}(): SQL 문장을 따옴표를 무시한 채 "
                f"`.split(\";\")`(류)로 분할합니다 — SPECIAL_CHAR 변조값 등 문자열 리터럴 "
                f"안의 세미콜론에서 문장이 끊겨 setup/teardown 이 부분 실행되고, 잘린 "
                f"teardown 이 다른 테스트의 행까지 삭제한 실측 사례가 있습니다. 따옴표 인지 "
                f"분할 헬퍼 splitSqlStatements(generate-tests SKILL.md 참조)를 사용하세요")
            break  # 메서드당 1건이면 충분하다
    return violations


# ---------------------------------------------------------------------------
# batch 프로파일 규칙 BB1~BB7 (spec §4.6)
# ---------------------------------------------------------------------------
_BB1_FORBIDDEN = ("org.springframework.batch.test.", "@SpringBatchTest", "JobLauncherTestUtils", "JobLauncher", "JobOperator", "JobRepository")
# BB2: 단언 인자 안에서만 인정하는 메타/업무 테이블 조회 마커 (셋업용 Db.execute/update 는 해당 없음)
_BB_QUERY = re.compile(r'\bBatchMeta\s*\.|\bDb\s*\.\s*(?:count|decimal|string|query\w*|select\w*|list\w*)\s*\(|\.db\s*\(\s*\)\s*\.\s*(?:count|decimal|string|query\w*|select\w*|list\w*)\s*\(|\bBATCH_(?:JOB|STEP)_EXECUTION|\bexecuteQuery\s*\(')
_BB_ASSERT = re.compile(r'(?<![\w.])(?:Assertions\s*\.\s*|[\w.]*Assertions\s*\.\s*)?(assert\w*)\s*\(')
_BB_ASSIGN = re.compile(r'\b([A-Za-z_]\w*)\s*=(?!=)\s*([^;]*);')
_BB_TEST_ANN = {"Test", "ParameterizedTest", "RepeatedTest", "TestFactory"}
_BB_LAUNCH = re.compile(r'BatchLauncher\.(launch|launchPlainMain)\s*\(')
_BB_PLAIN = re.compile(r'BatchLauncher\.launchPlainMain\s*\(')
_BB_DURATION = re.compile(r'Duration\.of(Minutes|Seconds|Millis)\s*\(\s*(\d+)\s*\)')
_BB_LOG_ASSERT = re.compile(r'\.(stdout|stderr)\(\)\s*\.contains\s*\(\s*"[^"]*(Exception|Error|at\s+\w+\.)[^"]*"')
_BB_LOCK = re.compile(r'@(?:[\w.]+\.)?ResourceLock\s*\(\s*(?:value\s*=\s*)?"([^"]+)"(?:\s*,\s*mode\s*=\s*(?:[\w.]+\.)?(READ_WRITE|READ))?')   # FQN·단순명 양쪽, @ResourceLocks({…}) 안의 각 항목도 매칭
_BB_EXIT_NONZERO = re.compile(r'assertEquals\s*\(\s*([1-9]\d*)\s*,\s*\w+\.exitCode\(\)|assertNotEquals\s*\(\s*0\s*,\s*\w+\.exitCode\(\)')


def _bb_query_helpers(methods: list) -> set:
    """테스트가 아닌 같은 클래스 메서드 중 메타/업무 테이블을 조회해 값을 돌려주는 헬퍼 (예: settlementRows → Db.count)."""
    helpers = set()
    changed = True
    while changed:
        changed = False
        for m in methods:
            if m.name in helpers or _BB_TEST_ANN & m.annotations:
                continue
            if _BB_QUERY.search(m.body) or any(re.search(r'\b%s\s*\(' % h, m.body_masked) for h in helpers):
                helpers.add(m.name)
                changed = True
    return helpers


def _split_top_args(masked: str, body: str, open_idx: int) -> list:
    """`(` 위치의 호출 인자를 최상위 쉼표로 나눠 원본 텍스트 목록을 돌려준다 (마스킹은 오프셋을 보존한다)."""
    end = _match_brace(masked, open_idx)
    parts, depth, start = [], 0, open_idx + 1
    for i in range(open_idx + 1, end):
        c = masked[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        elif c == "," and depth == 0:
            parts.append(body[start:i].strip())
            start = i + 1
    tail = body[start:end].strip()
    if tail:
        parts.append(tail)
    return parts


_CTRL_OR_LAMBDA = re.compile(r'\b(?:if|else|while|for|switch|case)\b|->')


def _plain_wiremock_evidence(m) -> bool:
    """launchPlainMain 테스트의 BB2 WireMock 근거 (REQ-534d, S-I2). 다음을 모두 만족하는 호출이 하나 있어야 한다.
    1. launchPlainMain 호출 뒤에 있다.  2. 경로 인자가 `"/t/` 로 시작하거나 launch 의 tid 식을 담는다(변수면 그 대입식에서 같은 검사).
    3. verifyCount 의 기대값이 리터럴 0 이 아니다.  4. launch 와 같거나 얕은 블록 깊이에서 if/loop/람다 안에 있지 않다.
    5. count* 는 그 값(또는 호출 자체)이 assert 인자에 쓰인다."""
    masked, body = m.body_masked, m.body
    launch = _BB_PLAIN.search(masked)
    if not launch:
        return False
    launch_args = _split_top_args(masked, body, launch.end() - 1)
    tid_expr = launch_args[0] if launch_args else ""
    launch_end = _match_brace(masked, launch.end() - 1)
    launch_depth = masked.count("{", 0, launch.start()) - masked.count("}", 0, launch.start())

    def path_ok(expr: str, depth: int = 0) -> bool:
        expr = expr.strip()
        if expr.startswith('"/t/'):
            return True
        if tid_expr and re.search(r'(?<![\w])%s(?![\w])' % re.escape(tid_expr), expr):
            return True
        if depth < 3 and re.fullmatch(r'[A-Za-z_]\w*', expr):
            for a in re.finditer(r'\b%s\s*=(?!=)\s*([^;]*);' % re.escape(expr), body):
                if path_ok(a.group(1), depth + 1):
                    return True
        return False

    def top_level(pos: int) -> bool:
        if pos < launch_end:
            return False
        depth = masked.count("{", 0, pos) - masked.count("}", 0, pos)
        if depth > launch_depth:                        # launch 보다 깊은 블록(if/람다 본문 등)은 거절
            return False
        i = max(masked.rfind(c, 0, pos) for c in ";{}")
        return not _CTRL_OR_LAMBDA.search(masked[i + 1:pos])

    assert_spans = []
    for a in _BB_ASSERT.finditer(masked):
        if a.start() >= launch_end:
            assert_spans.append((a.end() - 1, _match_brace(masked, a.end() - 1)))
    for c in re.finditer(r'(?<![\w.])WireMockStubs\s*\.\s*(verifyCount|count\w*|requestCount\w*|findAll\w*)\s*\(', masked):
        if not top_level(c.start()):
            continue
        args = _split_top_args(masked, body, c.end() - 1)
        name = c.group(1)
        if name == "verifyCount":
            if len(args) >= 2 and args[0] != "0" and path_ok(args[1]):
                return True
            continue
        path_arg = args[1] if len(args) >= 2 and args[0].strip().startswith('"') and not args[0].strip().startswith('"/') else (args[0] if args else "")
        if not path_ok(path_arg):                       # count("<method>", path) — 경로는 둘째 인자 (verifyCount 는 GET 전용, T17-c)
            continue
        if any(o < c.start() < e for o, e in assert_spans):          # assert 인자 안의 직접 조회
            return True
        i = max(masked.rfind(ch, 0, c.start()) for ch in ";{}")
        decl = re.search(r'\b([A-Za-z_]\w*)\s*=\s*(?:\([\w<>]+\)\s*)?$', masked[i + 1:c.start()])
        if decl and any(re.search(r'\b%s\b' % decl.group(1), masked[o + 1:e]) for o, e in assert_spans if o > c.start()):
            return True
    return False


def _bb_asserts_observation(m, helpers: set, plain: bool = False) -> bool:
    """BB2: assert* 호출의 인자에 BatchMeta 결과·Db 조회 결과(또는 그것을 담은 변수/헬퍼 호출)가 하나라도 있으면 True.
    plain(launchPlainMain, 4c): 위에 더해 WireMock 요청 수 근거(`_plain_wiremock_evidence`)도 인정한다."""
    masked = m.body_masked                              # 리터럴 내용이 지워진 본문만 본다 (문자열 속 마커는 근거가 아님)
    if plain and _plain_wiremock_evidence(m):
        return True
    query = _BB_QUERY.search
    qvars = set()
    changed = True
    while changed:                                      # BatchMeta/Db 조회 결과에서 파생된 지역 변수 (exec → step)
        changed = False
        for a in _BB_ASSIGN.finditer(masked):
            name = a.group(1)
            if name in qvars:
                continue
            if (query(a.group(2)) or any(re.search(r'\b%s\b' % v, a.group(2)) for v in qvars)
                    or any(re.search(r'\b%s\s*\(' % h, a.group(2)) for h in helpers)):
                qvars.add(name)
                changed = True
    for call in _BB_ASSERT.finditer(masked):
        open_idx = call.end() - 1
        end = _match_brace(masked, open_idx)
        arg_masked = masked[open_idx + 1:end]           # 문자열 리터럴 내용 제외 — assert 메시지 "BatchMeta.status" 같은 우회 차단
        if (query(arg_masked) or any(re.search(r'\b%s\b' % v, arg_masked) for v in qvars)
                or any(re.search(r'\b%s\s*\(' % h, arg_masked) for h in helpers)):
            return True
    return False


def _job_kebab(file_stem: str) -> str:
    s = re.sub(r'([a-z0-9])([A-Z])', r'\1-\2', file_stem or "")
    return re.sub(r'[^A-Za-z0-9]+', '-', s).strip('-').lower()


def analyze_batch_rules(java_code: str, masked: str, methods: list, batch_map, wiremock_dir):
    violations, warnings = [], []
    for kw in _BB1_FORBIDDEN:
        if kw in masked or (kw.startswith("org.") and kw in java_code):
            violations.append("[BB1] 인프로세스 배치 실행(화이트박스) 금지: %s" % kw)
    helpers = _bb_query_helpers(methods)
    for m in methods:
        if not (_BB_TEST_ANN & m.annotations):
            continue
        body = m.body_masked
        if _BB_LAUNCH.search(body):
            if not _bb_asserts_observation(m, helpers, plain=bool(_BB_PLAIN.search(body))):
                violations.append("[BB2] %s(): BatchMeta(STATUS/step counts) 또는 업무 테이블 조회 결과를 assert 인자로 단언하지 않습니다 — exit code·셋업 SQL 만으로는 판정할 수 없습니다 (Boot 기본은 Job FAILED 여도 exit 0)" % m.name)
            for nth, call in enumerate(_BB_LAUNCH.finditer(body), 1):     # 메서드 안의 모든 launch 호출을 각각 검사
                where = "" if nth == 1 else " (%d번째 호출)" % nth
                d = _BB_DURATION.search(_paren_content(body, call.end() - 1))
                if not d:
                    violations.append("[BB3] %s(): BatchLauncher.%s%s 에 Duration 타임아웃이 없습니다" % (m.name, call.group(1), where))
                    continue
                secs = int(d.group(2)) * 60 if d.group(1) == "Minutes" else int(d.group(2)) if d.group(1) == "Seconds" else int(d.group(2)) // 1000
                if secs > 600:
                    violations.append("[BB3] %s(): BatchLauncher.%s%s 타임아웃 %ds 가 10분을 넘습니다" % (m.name, call.group(1), where, secs))
        if _BB_LOG_ASSERT.search(m.body):
            warnings.append("[BB6] %s(): 로그 문구를 단언합니다 — 메시지는 계약이 아니므로 마커 존재 여부만 확인하세요" % m.name)
        if batch_map and (batch_map.get("exit_code") or {}).get("generator") == "none" and _BB_EXIT_NONZERO.search(body):
            warnings.append("[BB7] %s(): generator 없는 Runner/Job 에 비0 exit code 를 기대합니다 — Boot 기본은 항상 0" % m.name)
    locks = {name: (mode or "READ_WRITE") for name, mode in _BB_LOCK.findall(masked_class_header(java_code))}
    # 4c(S-I2): 1회 실행형(launchPlainMain 만 사용)은 테스트별 스키마(db_per_test) 또는 /t/<tid>/ 격리(none)라 공유 자원이 없다 — 전역·테이블 락을 요구하지 않는다
    only_plain = bool(_BB_PLAIN.search(masked)) and not re.search(r'BatchLauncher\.launch\s*\(', masked)
    iso_mode = ((batch_map or {}).get("isolation") or {}).get("mode")
    ei0 = (batch_map or {}).get("external_isolation") or {}
    http_effects = bool(ei0.get("externals") or ((batch_map or {}).get("effects") or {}).get("url_properties"))
    # HTTP effects 가 있으면 /t/<tid>/ 격리(url_prefix)까지 갖춰야 면제 — 아니면 외부 mock 이 공유 자원이다
    lock_exempt = only_plain and iso_mode in ("db_per_test", "none") and (not http_effects or ei0.get("mode") == "url_prefix")
    if _BB_LAUNCH.search(masked) and not lock_exempt:
        # 전역 락: 모든 배치 테스트 클래스는 batch:global 을 선언한다. 기본은 READ(서로 동시 실행),
        # 테이블을 정적으로 모르는 진입점은 READ_WRITE(모든 배치 테스트와 상호 배제). 필요보다 강한 READ_WRITE 는 허용.
        ps0 = (batch_map or {}).get("parallel_safety") or {}
        need_global = "READ_WRITE" if batch_map and ps0.get("verdict") != "partitioned" and not ps0.get("tables") else "READ"
        have = locks.get("batch:global")
        if have is None:
            violations.append("[BB4] @ResourceLock(\"batch:global\", mode=%s) 가 없습니다 — 모든 배치 테스트 클래스는 전역 락을 선언해야 합니다%s"
                              % (need_global, " (parallel_safety.verdict=%s, tables 비어 있음 — READ_WRITE 필수)" % ps0.get("verdict") if need_global == "READ_WRITE" else " (기본 READ)"))
        elif need_global == "READ_WRITE" and have != "READ_WRITE":
            violations.append("[BB4] @ResourceLock(\"batch:global\") 는 READ_WRITE 여야 합니다 (parallel_safety.verdict=%s, tables 비어 있음)" % ps0.get("verdict"))
    if batch_map:
        ps = batch_map.get("parallel_safety") or {}
        for t in ([] if lock_exempt else ps.get("tables", [])):
            need = "READ" if ps.get("verdict") == "partitioned" else "READ_WRITE"
            key = "table:" + t["name"]
            if key not in locks:
                violations.append("[BB4] @ResourceLock(\"%s\", mode=%s) 가 없습니다 (parallel_safety.verdict=%s)" % (key, need, ps.get("verdict")))
            elif need == "READ_WRITE" and locks[key] != "READ_WRITE":
                violations.append("[BB4] @ResourceLock(\"%s\") 는 READ_WRITE 여야 합니다 (access=%s)" % (key, t["access"]))
        ei = batch_map.get("external_isolation") or {}
        if ei.get("mode") == "lock":
            for ext in ei.get("externals", []):
                if ("wiremock:" + ext) not in locks:
                    violations.append("[BB4] external_isolation=lock: @ResourceLock(\"wiremock:%s\", mode=READ_WRITE) 가 없습니다" % ext)
        if ei.get("mode") == "url_prefix" and wiremock_dir and os.path.isdir(wiremock_dir):
            kebab = _job_kebab(batch_map.get("file_stem") or "")
            for fn in sorted(os.listdir(wiremock_dir)):
                if not fn.endswith(".json"):
                    continue
                if kebab and not fn.startswith(kebab + "-"):
                    continue                    # 다른 Job 의 매핑 — JSON 유효성은 validate_wiremock_files 가 본다
                try:
                    req = json.load(open(os.path.join(wiremock_dir, fn), encoding="utf-8")).get("request", {})
                except Exception:  # noqa: BLE001
                    continue
                pat = req.get("urlPathPattern") or req.get("urlPath") or req.get("url") or ""
                if not pat.startswith("/t/${TID}/"):
                    violations.append("[BB5] %s: WireMock 스텁 경로가 /t/${TID}/ 프리픽스로 시작하지 않습니다 (external_isolation=url_prefix)" % fn)
    overlay_users = [m for m in methods if (_BB_TEST_ANN & m.annotations) and (_BB_OVERLAY_WRITE.search(m.body_masked) or "test.batch.overlay-dir" in m.body)]
    after_each = any("AfterEach" in m.annotations and _BB_OVERLAY_REMOVE.search(m.body_masked) for m in methods)
    for m in overlay_users:
        if not after_each and not _BB_OVERLAY_REMOVE.search(_sb_finally_bodies(m.body_masked)):
            violations.append("[R-F2] %s(): overlay 파일(BatchLauncher.writeOverlay)을 쓰는 테스트는 finally 또는 @AfterEach 에서 "
                              "BatchLauncher.removeOverlay(tid) 를 직접 호출해야 합니다 — 호출이 finally/@AfterEach 안에 인라인이어야 하며 헬퍼 메서드 안의 호출은 인식하지 않습니다 (REQ-552b)" % m.name)
    return violations, warnings


# ---------------------------------------------------------------------------
# scheduled 프로파일 규칙 SB1~SB7 (spec §6)
# ---------------------------------------------------------------------------
_SB1_FORBIDDEN = ("@SpringBootTest", "SpringApplication.run(", "@EnableScheduling", "@EnableAsync", "SchedulerFactoryBean")
_SB_LAUNCH = re.compile(r'(InvokeLauncher\.launch|ScheduledLauncher\.startResident|ScheduledLauncher\.start|\.awaitDb|\.awaitEffect)\s*\(')
_SB_RESIDENT = re.compile(r'ScheduledLauncher\.startResident\s*\(')
_BB_OVERLAY_WRITE = re.compile(r'BatchLauncher\s*\.\s*writeOverlay\s*\(')
_BB_OVERLAY_REMOVE = re.compile(r'BatchLauncher\s*\.\s*removeOverlay\s*\(')
_SB_SETUP = re.compile(r'\.(executeFile|execute|subscribe)\s*\(|WireMockStubs\.register\s*\(')
_SB_LOG_ASSERT = re.compile(r'\.(stdout|stderr|awaitLog)\s*\(')
_SB_SCHEMA_CREATE = re.compile(r'TestSchema\.create\s*\(')
_SB_SCHEMA_TRY = re.compile(r'\bTestSchema\s+\w+\s*=\s*TestSchema\.create')
_SB_SCHEMA_DROP = re.compile(r'\.(drop|close)\s*\(\s*\)')
_SB_LAUNCHER_TRY = re.compile(r'\bScheduledLauncher\s+\w+\s*=')
_SB_TRY_OPEN = re.compile(r'\btry\s*\(')
_SB_FINALLY_OPEN = re.compile(r'\bfinally\s*\{')
# assert* 의 "값" 인자 개수 — 그 뒤 인자는 메시지로 보고 SB6 검사에서 제외한다
_SB_ASSERT_ARITY = {"assertTrue": 1, "assertFalse": 1, "assertNull": 1, "assertNotNull": 1,
                    "assertEquals": 2, "assertNotEquals": 2, "assertSame": 2, "assertNotSame": 2,
                    "assertArrayEquals": 2, "assertThrows": 2}
_SB_LAUNCHER_VAR = re.compile(r'ScheduledLauncher\s+(\w+)\s*=\s*ScheduledLauncher\.start')
_SB_DB_ACCESS = re.compile(r'\bDb\.(execute|executeFile|count|decimal|string|update)\s*\(')
_SB_ENTRY_CLASS = re.compile(r'"([\w.]+)#\w+"')


def _split_top_level_args(arg_src: str) -> list:
    """괄호/중괄호/대괄호 깊이를 고려해 최상위 쉼표로 인자를 나눈다."""
    parts, depth, cur = [], 0, []
    for ch in arg_src:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    if "".join(cur).strip():
        parts.append("".join(cur))
    return parts


def _sb_try_resources(body: str) -> str:
    """try-with-resources 의 자원 선언부 텍스트(괄호 균형 기준)를 모두 이어 붙인다."""
    return "\n".join(_paren_content(body, m.end() - 1) for m in _SB_TRY_OPEN.finditer(body))


def _sb_finally_bodies(body: str) -> str:
    """finally { … } 블록 본문(중괄호 균형 기준)을 모두 이어 붙인다."""
    return "\n".join(body[m.end():_match_brace(body, m.end() - 1)] for m in _SB_FINALLY_OPEN.finditer(body))


_RF3_PREFIX_TAIL = r'http://wiremock:8080/t/(?:"\s*\+\s*\w*[tT][iI][dD]\w*|\$\{TID\}|%s)'


def _rf3_url_keys(batch_map) -> list:
    """R-F3(a) 대상 키 — effects.url_properties ∪ 무력화 불가 동거 작업의 url_properties (Boot 상주형 F6a·F7만)."""
    bm = batch_map or {}
    if bm.get("form") not in ("F6a", "F7") and not (bm.get("runtime") == "boot" and bm.get("lifecycle") == "resident"):
        return []
    keys = list((bm.get("effects") or {}).get("url_properties") or [])
    for coh in bm.get("cohabitants") or []:
        if not coh.get("controllable", True):
            keys += list((coh.get("effects") or {}).get("url_properties") or [])
    return sorted(set(keys))


# 4c: 시계 이동 키로 시작하는 리터럴 (`--bbtg.clock…`, `bbtg.clock.scope`, `clock.target=` …). 4b 허용 토큰 --bbtg.agent.* 는 해당 없음.
_RF4_CLOCK_KEY = re.compile(r'(?:--)?(?:bbtg\.clock|clock\.)')


def analyze_forms_4b_rules(java_code: str, masked: str, batch_map):
    """R-F3(Boot 상주형 외부 URL 재정의 + lock 키)·R-F4(agent 설정 직접 작성 금지) — spec §11.2."""
    violations = []
    code = strip_java_comments(java_code)
    bm = batch_map or {}
    keys = _rf3_url_keys(bm)
    if keys:
        for nth, call in enumerate(_SB_RESIDENT.finditer(masked), 1):
            args = java_code[call.end():_match_brace(masked, call.end() - 1)]
            missing = [k for k in keys if not re.search(r'--%s=%s' % (re.escape(k), _RF3_PREFIX_TAIL), args)]
            if missing:
                violations.append("[R-F3] startResident(...)%s 호출 인자에 외부 URL 재정의가 없습니다: %s — "
                                  "`--<key>=http://wiremock:8080/t/` + tid 가 필요합니다(없으면 외부 호출이 실제 외부로 샌다, REQ-541a)"
                                  % ("" if nth == 1 else " (%d번째)" % nth, ", ".join(missing)))
    ei = bm.get("external_isolation") or {}
    lock_key = bm.get("lock_key")
    if ei.get("mode") == "lock" and lock_key and _SB_LAUNCH.search(masked):
        held = {name: (mode or "READ_WRITE") for name, mode in _BB_LOCK.findall(code)}
        if held.get(lock_key) != "READ_WRITE":
            violations.append("[R-F3] external_isolation=lock: @ResourceLock(\"%s\", mode=READ_WRITE) 가 클래스 또는 메서드에 없습니다 "
                              "— 같은 호스트를 쓰는 테스트가 같은 키로 직렬화돼야 합니다 (REQ-541b)" % lock_key)
    for lit in re.finditer(r'"((?:[^"\\\n]|\\.)*)"', code):
        text = lit.group(1)
        if "bbtg-agent" in text:
            violations.append("[R-F4] 테스트 소스가 agent 경로/설정(bbtg-agent·bbtg-agent-cfg)을 직접 참조합니다: \"%s\" — "
                              "agent 설정·해제는 ScheduledLauncher 전용입니다 (REQ-552b)" % text[:80])
            break
        if _RF4_CLOCK_KEY.match(text):
            violations.append("[R-F4] 테스트 소스가 시계 이동 설정(clock.*·bbtg.clock*)을 직접 다룹니다: \"%s\" — "
                              "agent 설정·시계 이동 설정은 ScheduledLauncher 전용입니다 (REQ-552b)" % text[:80])
            break
    return violations


def analyze_scheduled_rules(java_code: str, masked: str, methods: list, batch_map):
    violations, warnings = [], []
    for kw in _SB1_FORBIDDEN:
        if kw in masked:
            violations.append("[SB1] 인프로세스 실행(화이트박스) 금지: %s" % kw)
    target_classes = set()
    start_cls = ((batch_map or {}).get("start_method") or {}).get("class", "")
    if start_cls:
        target_classes.add(start_cls.rsplit(".", 1)[-1])
    quartz_cls = ((batch_map or {}).get("quartz") or {}).get("job_class", "")
    if quartz_cls:
        target_classes.add(quartz_cls.rsplit(".", 1)[-1])
    for fq in _SB_ENTRY_CLASS.findall(java_code):         # 런처에 넘기는 "pkg.Class#method" 의 클래스
        target_classes.add(fq.rsplit(".", 1)[-1])
    for cls in sorted(target_classes):
        if re.search(r'\bnew\s+(?:[\w.]+\.)?%s\s*\(' % re.escape(cls), masked):
            violations.append("[SB1] 대상 스케줄러 클래스를 직접 생성합니다: new %s(…)" % cls)
    helpers = _bb_query_helpers(methods)
    iso_mode = ((batch_map or {}).get("isolation") or {}).get("mode", "db_per_test")
    for m in methods:
        if not (_BB_TEST_ANN & m.annotations):
            continue
        body = m.body_masked
        launches = list(_SB_LAUNCH.finditer(body))
        if not launches:
            continue
        if not _bb_asserts_observation(m, helpers):
            if _lb_asserts_probe(m):       # 3a차: 프로브 수신값은 관측으로 인정하되 DB 관측 1개 이상은 계속 요구
                violations.append("[SB2] %s(): 프로브 수신값만 단언합니다 — TestSchema/Db 조회 결과 단언이 1개 이상 필요합니다" % m.name)
            else:
                violations.append("[SB2] %s(): TestSchema/Db 조회 결과를 assert 인자로 단언하지 않습니다 — exitCode()/invoke().ok() 만으로는 판정할 수 없습니다" % m.name)
        for nth, call in enumerate(launches, 1):
            if call.group(1) == "ScheduledLauncher.startResident":
                continue                                   # Duration 은 awaitEffect 가 갖는다
            d = _BB_DURATION.search(_paren_content(body, call.end() - 1))
            label = "%s%s" % (call.group(1).lstrip("."), "" if nth == 1 else " (%d번째 호출)" % nth)
            if not d:
                violations.append("[SB3] %s(): %s 에 Duration 타임아웃 리터럴이 없습니다" % (m.name, label))
                continue
            secs = int(d.group(2)) * 60 if d.group(1) == "Minutes" else int(d.group(2)) if d.group(1) == "Seconds" else int(d.group(2)) // 1000
            if secs > 600:
                violations.append("[SB3] %s(): %s 타임아웃 %ds 가 10분을 넘습니다" % (m.name, label, secs))
        for a in _BB_ASSERT.finditer(body):
            parts = _split_top_level_args(body[a.end():_match_brace(body, a.end() - 1)])
            arity = _SB_ASSERT_ARITY.get(a.group(1))
            checked = parts[:arity] if arity else parts      # 값 인자 개수를 넘는 뒤쪽 인자는 메시지 — 제외
            if any(_SB_LOG_ASSERT.search(x) for x in checked):
                violations.append("[SB6] %s(): 로그/출력(stdout·stderr·awaitLog)을 단언합니다 — 메시지는 계약이 아닙니다" % m.name)
                break
        starts = [c.start() for c in launches if c.group(1) not in (".awaitDb", ".awaitEffect")]
        if starts and any(s.start() > min(starts) for s in _SB_SETUP.finditer(body)):
            violations.append("[SB5] %s(): setup(executeFile/execute/WireMockStubs.register)이 런처 호출 뒤에 있습니다 — 발화 시점에 대상 행이 없습니다" % m.name)
        resources, finals = _sb_try_resources(body), _sb_finally_bodies(body)
        twr_ranges = [(t.end(), t.end() + len(_paren_content(body, t.end() - 1))) for t in _SB_TRY_OPEN.finditer(body)]
        for nth_res, res in enumerate(_SB_RESIDENT.finditer(body), 1):
            if any(a <= res.start() < b for a, b in twr_ranges):
                continue                                    # try-with-resources 자원 — close() 가 보장된다
            assigned = re.search(r'(\w+)\s*=\s*$', body[:res.start()])
            var = assigned.group(1) if assigned else None
            if var and re.search(r'\b%s\s*\.\s*(?:stop|close)\s*\(\s*\)' % re.escape(var), finals):
                continue
            violations.append("[R-F1] %s(): ScheduledLauncher.startResident(...)%s 결과%s는 try-with-resources 자원이거나 그 변수의 stop()/close() 가 "
                              "finally 블록 안에 직접 있어야 합니다(헬퍼 메서드 안의 정지는 인식하지 않습니다) — "
                              "정지(SIGTERM→SIGKILL·rm)가 실패·예외·타임아웃 경로에서도 실행되게 (REQ-552a)"
                              % (m.name, "" if nth_res == 1 else " (%d번째)" % nth_res, " '%s'" % var if var else ""))
        if not _SB_RESIDENT.search(body) and _SB_LAUNCHER_VAR.search(body) and not _SB_LAUNCHER_TRY.search(resources) and not re.search(r'\.stop\s*\(\s*\)', finals):
            violations.append("[SB5] %s(): ScheduledLauncher 는 try-with-resources 또는 finally { stop(); } 안에서만 사용합니다" % m.name)
        if iso_mode == "db_per_test":
            if not _SB_SCHEMA_CREATE.search(body) and _SB_DB_ACCESS.search(body):
                violations.append("[SB4] %s(): db_per_test 격리인데 TestSchema.create 없이 DB 에 접근합니다" % m.name)
            if _SB_SCHEMA_CREATE.search(body) and not _SB_SCHEMA_TRY.search(resources) and not _SB_SCHEMA_DROP.search(finals):
                violations.append("[SB4] %s(): TestSchema 는 try-with-resources 또는 finally 안의 drop()/close() 로 정리해야 합니다" % m.name)
    locks = {name: (mode or "READ_WRITE") for name, mode in _BB_LOCK.findall(masked_class_header(java_code))}
    if _SB_LAUNCH.search(masked):
        if "batch:global" not in locks:
            violations.append("[SB7] @ResourceLock(\"batch:global\", mode=READ) 가 없습니다 — 스케줄 테스트 클래스는 전역 락을 선언해야 합니다")
        if iso_mode == "lock":
            for t in ((batch_map or {}).get("parallel_safety") or {}).get("tables", []):
                key = "table:" + t["name"]
                if locks.get(key) != "READ_WRITE":
                    violations.append("[SB4] lock 모드: @ResourceLock(\"%s\", mode=READ_WRITE) 가 없습니다" % key)
    return violations, warnings


_LB1_FORBIDDEN = (re.compile(r'@(?:[\w.]+\.)?SpringBootTest\b'), re.compile(r'@(?:[\w.]+\.)?EmbeddedKafka\b'),
                  re.compile(r'@(?:[\w.]+\.)?SpringRabbitTest\b'), re.compile(r'@(?:[\w.]+\.)?KafkaListener\b'),
                  re.compile(r'@(?:[\w.]+\.)?RabbitListener\b'), re.compile(r'\bSpringApplication\s*\.\s*run\s*\('))
_LB_ENTRY = re.compile(r'\b(?:KafkaProbe|RabbitProbe|ListenerLauncher|ListenerEnv)\b')
_LB_PROBE_RECV = re.compile(r'\.\s*(?:awaitRecord|awaitMessage|recordsWithTid|messagesWithTid)\s*\(')
_LB_DB = re.compile(r'\bsharedDb\s*\(|\bdb\s*\(\s*\)|\bDb\s*\.')
_LB_SEND = re.compile(r'\.\s*(send|publish)\s*\(')
_LB_TIMED = re.compile(r'\.\s*(awaitProcessed|awaitRecord|awaitMessage|awaitDb)\s*\(|\bListenerLauncher\s*\.\s*startIsolated\s*\(')
_LB_DB_ASSERT_CALL = re.compile(r'(?:sharedDb\s*\(\s*\)|\bdb\s*\(\s*\)|\bDb)\s*\.\s*(?:count|string|decimal)\s*\(')
_LB_TID = re.compile(r'\b(?:tid|TID)\b|\$\{TID\}')
_LB_NEG_INLINE = re.compile(r'\bisEmpty\s*\(\s*\)')
# AssertJ 체인 부정형: assertThat(x).isZero() / isEqualTo(0|0L) / isEmpty() / hasSize(0) / isNull() / isFalse() (D84)
_LB_NEG_CHAIN = re.compile(r'\.\s*(?:isZero\s*\(\s*\)|isEqualTo\s*\(\s*0[lL]?\s*\)|isEmpty\s*\(\s*\)|hasSize\s*\(\s*0\s*\)|isNull\s*\(\s*\)|isFalse\s*\(\s*\))')
_LB_ZERO_CMP = re.compile(r'(?<![\w.])0[lL]?\s*==|==\s*0[lL]?(?![\w.])')
# 공유 모드에서 금지하는 1차 정적 Db 의 DB 접근 (I1: Db 는 test.db.url 기준 — 공유 SUT run 스키마와 어긋날 수 있다)
_LB_STATIC_DB = re.compile(r'(?<![\w.])Db\s*\.\s*(count|string|decimal|execute|executeFile|update)\s*\(')
# DB 수신자 별칭: `SchemaDb x = ListenerEnv.sharedDb();` · `x = s.db();` · `x = TestSchema.db()` (D84 LB4(b))
_LB_DB_RECEIVER_RHS = re.compile(r'\s*(?:\w+\s*\.\s*)*(?:sharedDb|db)\s*\(\s*\)\s*')
_LB_LOG = re.compile(r'\.\s*(?:stdout|stderr|awaitLog|logs)\s*\(')
_LB_DOCKER_LOGS = re.compile(r'docker\s+logs')
_LB_BASELINE = re.compile(r'\b(\w+)\s*=(?!=)\s*[^;{}]*\bcount\s*\(')
_LB_ASSIGN = re.compile(r'\b([A-Za-z_]\w*)\s*=(?!=)\s*([^;{}]*)')   # `{`·`}` 에서 끊어 try 자원 선언이 다음 대입을 삼키지 않게 한다
_LB_LIFECYCLE = ("KafkaProbe", "RabbitProbe", "ListenerLauncher", "TestSchema")
_LB_PACKAGE = re.compile(r'^\s*package\s+([\w.]+)\s*;', re.M)
_LB_IMPORT = re.compile(r'^\s*import\s+(?:static\s+)?([\w.]+?)(?:\.\*)?\s*;', re.M)


def _lb_derived_vars(body: str, seed) -> set:
    """seed(rhs) 가 참인 대입의 변수와, 그 변수에서 파생된 변수를 모은다."""
    found, changed = set(), True
    while changed:
        changed = False
        for a in _LB_ASSIGN.finditer(body):
            name = a.group(1)
            if name not in found and (seed(a.group(2)) or any(re.search(r'\b%s\b' % v, a.group(2)) for v in found)):
                found.add(name)
                changed = True
    return found


def _lb_asserts_probe(m) -> bool:
    """assert 인자가 프로브 수신값(awaitRecord/awaitMessage/recordsWithTid/messagesWithTid 결과)을 포함하면 True."""
    body = m.body_masked
    pvars = _lb_derived_vars(body, lambda rhs: bool(_LB_PROBE_RECV.search(rhs)))
    for a in _BB_ASSERT.finditer(body):
        args = body[a.end():_match_brace(body, a.end() - 1)]
        if _LB_PROBE_RECV.search(args) or any(re.search(r'\b%s\b' % v, args) for v in pvars):
            return True
    return False


def _lb_tid_in(raw: str, masked: str, tid_vars: set) -> bool:
    """raw(리터럴 포함) 에 tid 가 있거나, masked 의 식별자 중 tid 가 담긴 변수가 있으면 True."""
    return bool(_LB_TID.search(raw)) or any(re.search(r'\b%s\b' % v, masked) for v in tid_vars)


def _lb_asserts(m):
    """(이름, 인자(마스킹), 인자(원본), assert 시작 오프셋, 체인 꼬리(마스킹, 닫는 괄호 뒤 `;` 까지)) 목록."""
    out = []
    for a in _BB_ASSERT.finditer(m.body_masked):
        end = _match_brace(m.body_masked, a.end() - 1)
        semi = m.body_masked.find(";", end)
        tail = m.body_masked[end + 1:semi if semi >= 0 else len(m.body_masked)]
        out.append((a.group(1), m.body_masked[a.end():end], m.body[a.end():end], a.start(), tail))
    return out


def _lb_is_negative(name: str, args: str, tail: str = "") -> bool:
    """부정 단언(0·불변·없음) 여부. JUnit: assertFalse·assertNull·assertEquals(0, x)/(x, 0)·assertEquals(before, x)·assertTrue(x == 0),
    인자 안 isEmpty(). AssertJ: assertThat(x) 뒤 체인 isZero()/isEqualTo(0)/isEmpty()/hasSize(0)/isNull()/isFalse()."""
    parts = [x.strip() for x in (_split_top_level_args(args) or [""])]
    if name in ("assertFalse", "assertNull") or _LB_NEG_INLINE.search(args):
        return True
    if name == "assertThat":
        return bool(_LB_NEG_CHAIN.search(tail))
    if name in ("assertEquals", "assertSame"):
        zero_or_before = lambda x: bool(re.fullmatch(r'0[lL]?', x) or re.fullmatch(r'(?:\w*Before|before)', x))
        return zero_or_before(parts[0]) or (len(parts) >= 2 and bool(re.fullmatch(r'0[lL]?', parts[1])))
    if name == "assertTrue":
        return bool(_LB_ZERO_CMP.search(parts[0]))
    return False


def _lb_db_aliases(body: str) -> set:
    """DB 수신자(sharedDb()/db()/TestSchema.db())를 그대로 담은 변수 이름."""
    return set(a.group(1) for a in _LB_ASSIGN.finditer(body) if _LB_DB_RECEIVER_RHS.fullmatch(a.group(2)))


def analyze_listener_rules(java_code: str, masked: str, methods: list, batch_map, base_package=None):
    """listener 프로파일 LB1~LB8 (정본: 설계 spec §4.4). 메시지는 `[LBn] …` 로 시작한다."""
    violations, warnings = [], []
    iso_mode = ((batch_map or {}).get("isolation") or {}).get("mode", "shared_correlated")
    comp_mode = ((batch_map or {}).get("completion") or {}).get("mode", "offset_commit")
    dest = ((batch_map or {}).get("destination") or {}).get("name")
    start_cls = ((batch_map or {}).get("start_method") or {}).get("class", "")

    # LB1 — 인프로세스·SUT 결합 금지
    for pat in _LB1_FORBIDDEN:
        hit = pat.search(masked)
        if hit:
            violations.append("[LB1] 인프로세스/브로커 내장 결합 금지: %s" % hit.group(0).strip())
    if start_cls:
        simple = start_cls.rsplit(".", 1)[-1]
        if re.search(r'\bnew\s+(?:[\w.]+\.)?%s\s*\(' % re.escape(simple), masked):
            violations.append("[LB1] 대상 리스너 클래스를 직접 생성합니다: new %s(…)" % simple)
    own = _LB_PACKAGE.search(java_code)
    own_pkg = own.group(1) if own else ""
    sut_pkg = base_package or (start_cls.rsplit(".", 1)[0] if "." in start_cls else "")
    if sut_pkg:
        for imp in _LB_IMPORT.findall(java_code):
            in_own = own_pkg and (imp == own_pkg or imp.startswith(own_pkg + "."))
            if imp.startswith(sut_pkg + ".") and not in_own:
                violations.append("[LB1] SUT 패키지 DTO/클래스 import 금지: %s" % imp)

    tests = [m for m in methods if (_BB_TEST_ANN & m.annotations) and _LB_ENTRY.search(m.body_masked)]
    for m in tests:
        body = m.body_masked
        asserts = _lb_asserts(m)
        # LB2 — 관측 단언 필수
        dvars = _lb_derived_vars(body, lambda rhs: bool(_LB_DB.search(rhs) or _LB_PROBE_RECV.search(rhs)))
        observed = any(_LB_DB.search(am) or _LB_PROBE_RECV.search(am) or any(re.search(r'\b%s\b' % v, am) for v in dvars)
                       for _n, am, _ar, _o, _t in asserts)
        if not observed:
            violations.append("[LB2] %s(): DB 조회 결과나 프로브 수신값을 assert 인자로 단언하지 않습니다 — Sent/offset 만으로는 판정할 수 없습니다" % m.name)
        # LB3 — 타임아웃 리터럴
        for call in _LB_TIMED.finditer(body):
            label = call.group(1) or "startIsolated"
            d = _BB_DURATION.search(_paren_content(body, call.end() - 1))
            if not d:
                violations.append("[LB3] %s(): %s 에 Duration 타임아웃 리터럴이 없습니다" % (m.name, label))
                continue
            secs = int(d.group(2)) * 60 if d.group(1) == "Minutes" else int(d.group(2)) if d.group(1) == "Seconds" else int(d.group(2)) // 1000
            if secs > 600:
                violations.append("[LB3] %s(): %s 타임아웃 %ds 가 10분을 넘습니다" % (m.name, label, secs))
        # LB4 — 상관
        if iso_mode == "shared_correlated":
            tid_vars = set(a.group(1) for a in _LB_ASSIGN.finditer(body) if _LB_TID.search(m.body[a.start(2):a.end(2)]))
            for s in _LB_SEND.finditer(body):
                o = s.end() - 1
                if not _lb_tid_in(m.body[o:_match_brace(body, o)], body[o:_match_brace(body, o)], tid_vars):
                    violations.append("[LB4] %s(): %s 인자에 tid 가 없습니다 — 상관 필드/키에 tid 를 담아야 합니다" % (m.name, s.group(1)))
                    break
            aliases = _lb_db_aliases(body)
            alias_rx = re.compile(r'\b(?:%s)\s*\.\s*(?:count|string|decimal)\s*\(' % "|".join(re.escape(v) for v in sorted(aliases))) if aliases else None
            calls = list(_LB_DB_ASSERT_CALL.finditer(body)) + (list(alias_rx.finditer(body)) if alias_rx else [])
            for c in sorted(calls, key=lambda x: x.start()):
                o = c.end() - 1
                if not _lb_tid_in(m.body[o:_match_brace(body, o)], body[o:_match_brace(body, o)], tid_vars):
                    violations.append("[LB4] %s(): DB 단언 SQL/바인딩 인자에 tid 가 없습니다 — tid 로 범위를 한정해야 합니다" % m.name)
                    break
        elif iso_mode == "serialized":
            bases = set(a.group(1) for a in _LB_BASELINE.finditer(body))
            used = any(re.search(r'-\s*%s\b|\b%s\s*\+' % (v, v), am) for v in bases for _n, am, _ar, _o, _t in asserts)
            if not used:
                violations.append("[LB4] %s(): serialized 진입점은 기준선 변수(before = count(…)) 대비 증분을 단언해야 합니다" % m.name)
        # LB5 — 완료 모드별 장벽 선행
        for name, am, _ar, off, tail in asserts:
            if not _lb_is_negative(name, am, tail):
                continue
            before = body[:off]
            if comp_mode == "poll_only":
                violations.append("[LB5] %s(): poll_only 진입점에서는 부정 단언(0·불변·assertFalse·isEmpty)을 쓸 수 없습니다" % m.name)
            elif comp_mode == "terminal_topic":
                if not re.search(r'\.\s*(?:awaitRecord|awaitMessage|awaitDb)\s*\(', before):
                    violations.append("[LB5] %s(): terminal_topic 은 부정 단언 앞에 종단 관측(awaitRecord/awaitDb)이 필요합니다 — awaitProcessed 만으로는 부족합니다" % m.name)
            elif not re.search(r'\.\s*awaitProcessed\s*\(', before):
                violations.append("[LB5] %s(): 부정 단언 앞에 awaitProcessed( 장벽이 없습니다" % m.name)
            break
        # LB6 — 수명
        resources, finals = _sb_try_resources(body), _sb_finally_bodies(body)
        for cls in _LB_LIFECYCLE:
            if re.search(r'\b%s\s*\.\s*(?:open|create|start\w*)\s*\(' % cls, body):
                in_try = re.search(r'\b%s\s+\w+\s*=\s*%s\s*\.' % (cls, cls), resources)
                if not in_try and not re.search(r'\.\s*(?:close|stop|drop)\s*\(\s*\)', finals):
                    violations.append("[LB6] %s(): %s 는 try-with-resources 또는 finally { close(); } 안에서만 사용합니다" % (m.name, cls))
        # LB8 — 로그 단언 금지
        for name, am, ar, _o, _t in asserts:
            arity = _SB_ASSERT_ARITY.get(name)
            parts_m, parts_r = _split_top_level_args(am), _split_top_level_args(ar)
            if arity:
                parts_m, parts_r = parts_m[:arity], parts_r[:arity]
            if any(_LB_LOG.search(x) for x in parts_m) or any(_LB_DOCKER_LOGS.search(x) for x in parts_r):
                violations.append("[LB8] %s(): 로그/출력(docker logs·stdout·stderr)을 단언합니다 — 메시지는 계약이 아닙니다" % m.name)
                break

    # LB4 — 공유 모드 DB 접근 경로 (I1): 1차 정적 Db 는 test.db.url 기준이라 공유 SUT run 스키마와 어긋날 수 있다.
    # 클래스 전체(@BeforeEach·헬퍼 포함, 주석·문자열 제외)에서 찾는다. Db.resource(…) 같은 리소스 읽기는 허용한다.
    if iso_mode in ("shared_correlated", "serialized") and (tests or _LB_ENTRY.search(masked)):
        for meth in dict.fromkeys(h.group(1) for h in _LB_STATIC_DB.finditer(masked)):
            violations.append("[LB4] %s 모드에서 Db.%s( 사용 금지 — 공유 SUT 의 run 스키마는 ListenerEnv.sharedDb().%s(…) 로 접근하세요 "
                              "(isolated_instance 테스트는 TestSchema.db())" % (iso_mode, meth, meth))

    # LB7 — 락
    if tests or _LB_ENTRY.search(masked):
        locks = {name: (mode or "READ_WRITE") for name, mode in _BB_LOCK.findall(masked_class_header(java_code))}
        if locks.get("batch:global") != "READ":
            violations.append("[LB7] @ResourceLock(\"batch:global\", mode=READ) 가 없습니다 — listener 테스트 클래스는 전역 READ 락을 선언해야 합니다")
        want = {"shared_correlated": "READ", "serialized": "READ_WRITE"}.get(iso_mode)
        if want:
            keys = ["listener:" + dest] if dest else [k for k in locks if k.startswith("listener:")]
            if not keys or not all(locks.get(k) == want for k in keys):
                violations.append("[LB7] %s 모드: @ResourceLock(\"listener:%s\", mode=%s) 가 없습니다" % (iso_mode, dest or "<목적지>", want))
    return violations, warnings


# ---------------------------------------------------------------------------
# dbjob 프로파일 규칙 DB1~DB7 (정본: 설계 spec §6.6). 메시지는 `[DBn] …` 로 시작한다.
# 대상 메서드는 테스트 어노테이션(@Test 등)이 붙은 메서드다. 헬퍼 메서드 안의 호출은 추적하지 않는다(1·2·3a와 같은 한계).
# 어댑터(JobRunr·db-scheduler)의 테이블 이름은 검사기에 두지 않고 batch-map `meta.tables` 에서 읽는다.
# ---------------------------------------------------------------------------
_DB1_FORBIDDEN = (re.compile(r'@(?:[\w.]+\.)?SpringBootTest\b'), re.compile(r'@(?:[\w.]+\.)?EnableScheduling\b'),
                  re.compile(r'\bSpringApplication\s*\.\s*run\s*\('))
_DB1_LIB_IMPORT = ("org.jobrunr.", "com.github.kagkarlsson.")
_DB1_JAVA_LANG = frozenset(("String", "Integer", "Long", "Double", "Float", "Short", "Byte", "Boolean", "Character", "Object", "StringBuilder"))
_DB_SERIAL_NEW = re.compile(r'\bJavaSerial\s*\.\s*of\s*\(')
_DB_BARRIER = re.compile(r'\.\s*awaitCompletion\s*\(|\bDbJobEnv\s*\.\s*(?:invoke|awaitJobsDone)\s*\(')
_DB_TRIGGER = re.compile(r'\bDbJobEnv\s*\.\s*(?:startInstance|insertOneTime|nudge|invoke)\s*\(')
_DB_SETUP = re.compile(r'\.\s*(?:executeFile|execute|update)\s*\(|\bWireMockStubs\s*\.\s*register\s*\(')
_DB_RECEIVER = r'(?:sharedDb\s*\(\s*\)|\bdb\s*\(\s*\)%s)'
_DB_QUERY_METHOD = r'\s*\.\s*(?:count|string|decimal|query\w*|select\w*|list\w*)\s*\('
_DB_COMPLETION_RHS = re.compile(r'\bawaitCompletion\s*\(|\bDbJobEnv\s*\.\s*invoke\s*\(')
_DB_COMPLETION_USE = re.compile(r'\.\s*(?:succeeded|failed)\s*\(\s*\)|\.\s*invoke\s*\(\s*\)\s*\.\s*(?:ok|error)\s*\(\s*\)|\bDONE_(?:OK|ERR)\b')
_DB_TARGET_CALL = re.compile(r'\bDbJobEnv\s*\.\s*(startInstance|insertOneTime|nudge|awaitCompletion|invoke|awaitJobsDone)\s*\(|\.\s*(trigger|awaitCompletion)\s*\(')
_DB_DURATION_REQUIRED = frozenset(("startInstance", "awaitCompletion", "invoke", "awaitJobsDone"))   # 마지막 인자가 Duration 자리
_DB_DURATION_LITERAL = re.compile(r'Duration\s*\.\s*of(Seconds|Minutes|Millis)\s*\(\s*(\d[\d_]*)\s*\)')
_DB_STRING_LITERAL = re.compile(r'"""(.*?)"""|"((?:[^"\\\n]|\\.)*)"', re.S)
_DB_CHAR_LITERAL = re.compile(r"'(?:\\.|[^'\\])'")


def _db_without_finally(body: str) -> str:
    """finally { … } 블록 내용을 공백으로 지운다(오프셋 유지) — teardown 호출을 setup 순서 판정에서 제외한다."""
    out = list(body)
    for m in _SB_FINALLY_OPEN.finditer(body):
        for i in range(m.end(), _match_brace(body, m.end() - 1)):
            if out[i] != "\n":
                out[i] = " "
    return "".join(out)


def _db_string_literals(java_code: str) -> list:
    """문자열 리터럴(텍스트 블록 포함)의 내용 목록. 주석은 호출자가 이미 제거했다."""
    code = _DB_CHAR_LITERAL.sub("''", java_code)
    return [(m.group(1) if m.group(1) is not None else m.group(2)) for m in _DB_STRING_LITERAL.finditer(code)]


def _db_meta_tables(batch_map) -> list:
    tables = (((batch_map or {}).get("meta") or {}).get("tables")) or {}
    return sorted(set(v for v in tables.values() if isinstance(v, str) and v))


def _db_job_lock_key(batch_map):
    name, lib = (batch_map or {}).get("name") or "", (batch_map or {}).get("lib") or ""
    if not name:
        return None
    return "dbjob:" + (name if (not lib or name.startswith(lib + ":")) else lib + ":" + name)


def _db_java_type(type_name: str, imports: list) -> bool:
    """`JavaSerial.of(new X(…))` 의 X 가 JDK 타입이면 True. 점이 있으면 `java.` 접두, 단순 이름이면 java.* import 또는 java.lang 이름."""
    if "." in type_name:
        return type_name.startswith("java.")
    if type_name in _DB1_JAVA_LANG:
        return True
    return any(i.startswith("java.") and (i.endswith("." + type_name) or i.endswith(".*")) for i in imports) or \
        any(i.startswith("java.") and i.rsplit(".", 1)[-1] == type_name for i in imports)


def analyze_dbjob_rules(java_code: str, masked: str, methods: list, batch_map, base_package=None, sql_dir=None):
    """dbjob 프로파일 DB1~DB7. `(violations, warnings)` — 경고는 없다."""
    violations, warnings = [], []
    bm = batch_map or {}
    iso_mode = (bm.get("isolation") or {}).get("mode", "shared_correlated")
    start_cls = (bm.get("start_method") or {}).get("class", "")
    tests = [m for m in methods if _BB_TEST_ANN & m.annotations]
    in_scope = bool(tests) or bool(re.search(r'\bDbJobEnv\b', masked))
    imports = _LB_IMPORT.findall(java_code)

    # DB1 — 인프로세스·SUT 결합 금지
    for pat in _DB1_FORBIDDEN:
        hit = pat.search(masked)
        if hit:
            violations.append("[DB1] 인프로세스 결합 금지: %s" % hit.group(0).strip())
    own = _LB_PACKAGE.search(java_code)
    own_pkg = own.group(1) if own else ""
    sut_pkg = base_package or (start_cls.rsplit(".", 1)[0] if "." in start_cls else "")
    for imp in imports:
        in_own = own_pkg and (imp == own_pkg or imp.startswith(own_pkg + "."))
        if imp.startswith(_DB1_LIB_IMPORT):
            violations.append("[DB1] 스케줄러 라이브러리 import 금지: %s" % imp)
        elif sut_pkg and imp.startswith(sut_pkg + ".") and not in_own:
            violations.append("[DB1] SUT 패키지 클래스 import 금지: %s" % imp)
    for call in _DB_SERIAL_NEW.finditer(masked):
        args = _paren_content(masked, call.end() - 1)
        for new in re.finditer(r'\bnew\s+([\w.]+)', args):
            if not _db_java_type(new.group(1), imports):
                violations.append("[DB1] JavaSerial.of(new %s(…)): SUT/비JDK 타입 데이터 금지 — 리터럴 JSON 이나 JDK 타입만 씁니다" % new.group(1))

    for m in tests:
        body = m.body_masked
        asserts = _lb_asserts(m)
        db_alias = _lb_db_aliases(body)
        receiver = re.compile(_DB_RECEIVER % ("|\\b(?:%s)" % "|".join(re.escape(v) for v in sorted(db_alias)) if db_alias else "") + _DB_QUERY_METHOD)
        # DB2 — 관측 단언: 업무 DB 단언 + 완료 결과 단언, 로그 단언 금지
        dvars = _lb_derived_vars(body, lambda rhs: bool(receiver.search(rhs)))
        cvars = _lb_derived_vars(body, lambda rhs: bool(_DB_COMPLETION_RHS.search(rhs)))
        saw_db = saw_completion = False
        for _n, am, _ar, _o, tail in asserts:
            full = am + tail
            saw_db = saw_db or bool(receiver.search(full)) or any(re.search(r'\b%s\b' % v, full) for v in dvars)
            saw_completion = saw_completion or bool(_DB_COMPLETION_USE.search(full) and (
                _DB_COMPLETION_RHS.search(full) or any(re.search(r'\b%s\b' % v, full) for v in cvars)))
        if not saw_db:
            violations.append("[DB2] %s(): 업무 DB 조회 결과를 assert 인자로 단언하지 않습니다" % m.name)
        if not saw_completion:
            violations.append("[DB2] %s(): 완료 결과(awaitCompletion 반환의 succeeded()/failed(), 주입의 invoke().ok()/error())를 단언하지 않습니다" % m.name)
        for name, am, ar, _o, _t in asserts:
            arity = _SB_ASSERT_ARITY.get(name)
            parts_m, parts_r = _split_top_level_args(am), _split_top_level_args(ar)
            if arity:
                parts_m, parts_r = parts_m[:arity], parts_r[:arity]
            if any(_LB_LOG.search(x) for x in parts_m) or any(_LB_DOCKER_LOGS.search(x) for x in parts_r):
                violations.append("[DB2] %s(): 로그/출력(docker logs·stdout·stderr)을 단언합니다 — 메시지는 계약이 아닙니다" % m.name)
                break
        # DB3 — 부정 단언 앞 완료 장벽
        for name, am, _ar, off, tail in asserts:
            if _lb_is_negative(name, am, tail):
                if not _DB_BARRIER.search(body[:off]):
                    violations.append("[DB3] %s(): 부정 단언(0·불변·assertFalse·isEmpty) 앞에 awaitCompletion(/invoke( 장벽이 없습니다" % m.name)
                break
        # DB4 — setup 선행·수명
        eff = _db_without_finally(body)
        trig = _DB_TRIGGER.search(eff)
        if trig:
            late = [s for s in _DB_SETUP.finditer(eff) if s.start() > trig.start()]
            if late:
                violations.append("[DB4] %s(): setup 호출(%s)이 트리거(startInstance/insertOneTime/nudge/invoke) 뒤에 있습니다 — setup 은 트리거 앞에서 끝내야 합니다"
                                  % (m.name, re.sub(r'\W', '', late[0].group(0)) or "register"))
        resources, finals = _sb_try_resources(body), _sb_finally_bodies(body)
        for label, create, in_res in (
                ("TestSchema", r'\bTestSchema\s*\.\s*create\s*\(', r'\bTestSchema\s+\w+\s*=\s*TestSchema\s*\.\s*create'),
                ("DbJobEnv.Instance", r'\bDbJobEnv\s*\.\s*startInstance\s*\(', r'\bDbJobEnv\s*\.\s*startInstance')):
            if re.search(create, body) and not re.search(in_res, resources) and not re.search(r'\.\s*(?:close|stop|drop)\s*\(\s*\)', finals):
                violations.append("[DB4] %s(): %s 는 try-with-resources 또는 finally { close(); } 안에서만 사용합니다" % (m.name, label))
        if re.search(r'\bDbJobEnv\s*\.\s*insertOneTime\s*\(', body) and not re.search(r'\bcleanup\s*\(', finals):
            violations.append("[DB4] %s(): insertOneTime 핸들은 finally 에서 cleanup( 해야 합니다" % m.name)
        # DB5 — 공유 모드 상관(tid)
        if iso_mode == "shared_correlated":
            tid_vars = set(a.group(1) for a in _LB_ASSIGN.finditer(body) if _LB_TID.search(m.body[a.start(2):a.end(2)]))
            for call in re.finditer(r'\bDbJobEnv\s*\.\s*insertOneTime\s*\(', body):
                o = call.end() - 1
                parts_m = _split_top_level_args(body[o + 1:_match_brace(body, o)])
                parts_r = _split_top_level_args(m.body[o + 1:_match_brace(body, o)])
                if len(parts_m) >= 3 and not _lb_tid_in(parts_r[2], parts_m[2], tid_vars):
                    violations.append("[DB5] %s(): insertOneTime 인스턴스 인자에 tid 가 없습니다 — 인스턴스 이름에 tid 를 담아야 합니다" % m.name)
                    break
            for c in sorted(receiver.finditer(body), key=lambda x: x.start()):
                o = c.end() - 1
                if not _lb_tid_in(m.body[o:_match_brace(body, o)], body[o:_match_brace(body, o)], tid_vars):
                    violations.append("[DB5] %s(): DB 조회 SQL/바인딩 인자에 tid 가 없습니다 — tid 로 범위를 한정해야 합니다" % m.name)
                    break
        elif iso_mode == "serialized":
            bases = set(a.group(1) for a in _LB_BASELINE.finditer(body))
            used = any(re.search(r'-\s*%s\b|\b%s\s*\+' % (v, v), am) for v in bases for _n, am, _ar, _o, _t in asserts)
            if not used:
                violations.append("[DB5] %s(): serialized 진입점은 기준선 변수(before = count(…)) 대비 증분을 단언해야 합니다" % m.name)
        # DB7 — 대기 시한은 Duration 리터럴, 각각 10분 이하
        for call in _DB_TARGET_CALL.finditer(body):
            label = call.group(1) or call.group(2)
            o = call.end() - 1
            args = [a.strip() for a in _split_top_level_args(body[o + 1:_match_brace(body, o)])]
            if not args:
                continue
            slots = [a for a in args if "Duration" in a]
            if label in _DB_DURATION_REQUIRED and args[-1] not in slots:
                slots.append(args[-1])
            for slot in slots:
                lit = _DB_DURATION_LITERAL.fullmatch(slot)
                if not lit:
                    violations.append("[DB7] %s(): %s 의 대기 시한 `%s` 이(가) Duration.ofSeconds/ofMinutes/ofMillis(정수 리터럴)이 아닙니다 — 상수·계산식 금지" % (m.name, label, slot))
                    continue
                n = int(lit.group(2).replace("_", ""))
                millis = n * 60000 if lit.group(1) == "Minutes" else n * 1000 if lit.group(1) == "Seconds" else n
                if millis > 600000:
                    violations.append("[DB7] %s(): %s 의 대기 시한 %ds 가 10분을 넘습니다" % (m.name, label, millis // 1000))

    # DB5 — 락 (클래스 수준) + 공유 모드 정적 Db 금지 + isolated_instance 의 TestSchema.create
    if in_scope:
        locks = {name: (mode or "READ_WRITE") for name, mode in _BB_LOCK.findall(masked_class_header(java_code))}
        if locks.get("batch:global") != "READ":
            violations.append("[DB5] @ResourceLock(\"batch:global\", mode=READ) 가 없습니다 — dbjob 테스트 클래스는 전역 READ 락을 선언해야 합니다")
        want = {"shared_correlated": "READ", "serialized": "READ_WRITE"}.get(iso_mode)
        if want:
            key = _db_job_lock_key(bm)
            keys = [key] if key else [k for k in locks if k.startswith("dbjob:")] or ["dbjob:<lib>:<name>"]
            tables = ["table:" + t["name"] for t in ((bm.get("parallel_safety") or {}).get("tables") or []) if isinstance(t, dict) and t.get("name")]
            for k in keys + tables:
                if locks.get(k) != want:
                    violations.append("[DB5] %s 모드: @ResourceLock(\"%s\", mode=%s) 가 없습니다" % (iso_mode, k, want))
            for meth in dict.fromkeys(h.group(1) for h in _LB_STATIC_DB.finditer(masked)):
                violations.append("[DB5] %s 모드에서 Db.%s( 사용 금지 — 공유 SUT 의 run 스키마는 DbJobEnv.sharedDb() 로 접근하세요" % (iso_mode, meth))
        elif iso_mode == "isolated_instance" and not re.search(r'\bTestSchema\s*\.\s*create\s*\(', masked):
            violations.append("[DB5] isolated_instance 모드: TestSchema.create( 로 테스트별 스키마를 만들어야 합니다")

    # DB6 — 메타 SQL 은 어댑터 경유만: batch-map meta.tables 값이 문자열 리터럴·진입점 SQL 파일에 나오면 위반
    # batch-map meta.tables 값을 가공 없이(접두 포함) 단어 경계·대소문자 무시로 맞춘다 — 어댑터 이름을 검사기에 두지 않는다
    forbidden = _db_meta_tables(bm)
    if forbidden and in_scope:
        literals = _db_string_literals(java_code)
        for table in forbidden:
            pat = re.compile(r'(?<!\w)%s(?!\w)' % re.escape(table), re.I)
            if any(pat.search(lit) for lit in literals):
                violations.append("[DB6] 메타 테이블 `%s` 이(가) 문자열 리터럴에 있습니다 — 어댑터 경유(DbJobEnv)로만 접근하세요" % table)
        stem = bm.get("file_stem")
        if sql_dir and stem and os.path.isdir(sql_dir):
            for fname in sorted(os.listdir(sql_dir)):
                if not (fname.startswith(stem + "-") and fname.endswith(".sql")):
                    continue
                with open(os.path.join(sql_dir, fname), encoding="utf-8") as f:
                    text = _strip_sql_comments(f.read())
                for table in forbidden:
                    if re.search(r'(?<!\w)%s(?!\w)' % re.escape(table), text, re.I):
                        violations.append("[DB6] %s: 메타 테이블 `%s` 을(를) SQL 파일에서 직접 다룹니다 — 어댑터 경유로만 접근하세요" % (fname, table))
    return violations, warnings


def masked_class_header(java_code: str) -> str:
    """클래스 선언 직전까지의 어노테이션 영역 (클래스 수준 @ResourceLock 만 본다)."""
    stripped = strip_java_comments(java_code)
    m = re.search(r"^\s*(?:public\s+|final\s+|abstract\s+)*class\s+\w+", stripped, re.M)
    return stripped[: m.start()] if m else stripped


def analyze_test_quality(java_code: str, profile: str = "http") -> tuple:
    """R2 감사 결함(B1/B2/B4/B7/B8)에 대한 정적 검증. (violations, warnings) 반환.

    profile="batch": RestAssured/HTTP 마커 전제 검사(B2 side-effect key, B4 status
    discriminator, B8 의 HTTP 셋업 분기)는 건너뛴다. 나머지(B1 sentinel, B8 더미 리터럴,
    B7 testId, SQLSPLIT)는 유지한다.
    """
    masked = _mask_java(java_code)
    methods = _parse_methods(java_code)
    by_name = {m.name: m for m in methods}

    violations = []
    warnings = []

    violations.extend(_check_negative_event_sentinel(java_code, masked, methods))
    is_http = profile not in ("batch", "scheduled", "listener", "dbjob")
    if is_http:
        b2_violations, b2_warnings = _check_side_effect_keys(methods, by_name)
        violations.extend(b2_violations)
        warnings.extend(b2_warnings)
        violations.extend(_check_status_discriminators(methods, by_name))
    violations.extend(_check_setup_silent_fallback(methods, check_http=is_http))
    violations.extend(_check_naive_sql_split(methods))
    warnings.extend(_check_testid_determinism(methods))

    return violations, warnings


def _strip_sql_comments(sql: str) -> str:
    sql = re.sub(r'--[^\n]*', '', sql)
    return re.sub(r'/\*.*?\*/', '', sql, flags=re.DOTALL)


# ---------------------------------------------------------------------------
# SQL 구조 파싱 (괄호 depth / 문자열 리터럴 인지)
# ---------------------------------------------------------------------------

def _sql_char_context(sql: str) -> list:
    """각 문자 인덱스의 (괄호 depth, 문자열 리터럴 내부 여부)를 계산한다.

    최상위(depth 0, 문자열 밖) 키워드만 골라내기 위해 사용한다.
    - 서브쿼리의 WHERE/OR은 depth >= 1이므로 자동으로 제외된다.
    - `'${ID}'` 같은 리터럴 안의 토큰도 제외된다.
    """
    ctx = []
    depth = 0
    in_str = False
    i = 0
    while i < len(sql):
        ch = sql[i]
        if in_str:
            ctx.append((depth, True))
            if ch == "'":
                if i + 1 < len(sql) and sql[i + 1] == "'":
                    ctx.append((depth, True))  # escaped quote
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if ch == "'":
            in_str = True
            ctx.append((depth, True))
            i += 1
            continue
        if ch == "(":
            ctx.append((depth, False))
            depth += 1
        elif ch == ")":
            depth = max(0, depth - 1)
            ctx.append((depth, False))
        else:
            ctx.append((depth, False))
        i += 1
    return ctx


def _top_level_matches(sql: str, keyword: str) -> list:
    """문자열 밖 + 괄호 depth 0 위치의 키워드 매치 목록."""
    ctx = _sql_char_context(sql)
    out = []
    for m in re.finditer(rf'\b{keyword}\b', sql, re.IGNORECASE):
        pos = m.start()
        if pos < len(ctx) and ctx[pos] == (0, False):
            out.append(m)
    return out


def _split_statements(sql: str) -> list:
    """문자열 리터럴 안의 세미콜론을 무시하고 문장을 분리한다."""
    ctx = _sql_char_context(sql)
    statements = []
    start = 0
    for i, ch in enumerate(sql):
        if ch == ";" and i < len(ctx) and not ctx[i][1]:
            statements.append(sql[start:i])
            start = i + 1
    if start < len(sql):
        statements.append(sql[start:])
    return statements


def validate_sql_scope(sql_dir):
    """teardown/setup SQL의 스코프·내용을 검증한다 (S12/S13).

    - teardown: 이 테스트가 만든 키(`${PLACEHOLDER}`)로만 한정되어야 한다.
      WHERE 없는 DELETE/UPDATE, TRUNCATE, 플레이스홀더 없는 OR 조건은 위반.
    - setup: 최소 1건의 INSERT가 있어야 한다 (DELETE만 있으면 시드 0건).
    """
    issues = []
    if not sql_dir or not os.path.isdir(sql_dir):
        return issues

    for fname in sorted(os.listdir(sql_dir)):
        if not fname.endswith(".sql"):
            continue
        fpath = os.path.join(sql_dir, fname)
        try:
            with open(fpath, "r", encoding="utf-8") as f:
                raw = f.read()
        except OSError as e:
            issues.append(f"{fname}: 읽기 실패 — {e}")
            continue

        body = _strip_sql_comments(raw)
        lower = body.lower()
        is_teardown = "teardown" in fname.lower()
        is_setup = "setup" in fname.lower()

        if is_teardown or is_setup:
            if re.search(r'\btruncate\b', lower):
                issues.append(f"{fname}: TRUNCATE 금지 — 이 테스트가 만든 키만 삭제하세요 (스코프 격리)")

            for stmt in _split_statements(body):
                s = stmt.strip()
                if not s:
                    continue
                verb = s.split()[0].lower() if s.split() else ""
                if verb not in ("delete", "update"):
                    continue

                # 바깥 WHERE = 문자열 밖 + 괄호 depth 0의 첫 WHERE
                # (서브쿼리의 WHERE는 depth >= 1이므로 자동 제외된다)
                where_matches = _top_level_matches(s, "where")
                if not where_matches:
                    issues.append(
                        f"{fname}: WHERE 없는 {verb.upper()} 금지 — "
                        f"테이블 전체가 삭제/변경됩니다: {' '.join(s.split())[:80]}")
                    continue

                where_clause = s[where_matches[0].end():]
                # 최상위 OR만 검사한다. `AND (status='A' OR status='B')`처럼 괄호 안의 OR은
                # 바깥 AND 조건으로 이미 한정되어 있으므로 과대범위가 아니다.
                or_matches = _top_level_matches(where_clause, "or")
                if not or_matches:
                    continue

                terms = []
                prev = 0
                for m in or_matches:
                    terms.append(where_clause[prev:m.start()])
                    prev = m.end()
                terms.append(where_clause[prev:])

                unscoped = [t.strip() for t in terms if "${" not in t and t.strip()]
                if unscoped:
                    issues.append(
                        f"{fname}: 과대범위 삭제 조건 — 최상위 OR 항 `{unscoped[0][:60]}`이(가) "
                        f"이 테스트의 ${{PLACEHOLDER}} 키로 한정되지 않았습니다. "
                        f"도메인 값 전역 삭제는 병렬/공유 DB에서 다른 테스트 데이터를 파괴합니다")

        if is_setup and "insert" not in lower:
            issues.append(
                f"{fname}: setup SQL에 INSERT가 없습니다 — 시드 데이터가 0건이면 "
                f"조회 단언이 공허해집니다 (대조군 데이터를 실제로 심으세요)")

    return issues


def validate_wiremock_files(wiremock_dir):
    """WireMock JSON 매핑 파일들을 검증합니다.

    Returns:
        list[str]: 발견된 문제 목록
    """
    issues = []
    if not wiremock_dir or not os.path.isdir(wiremock_dir):
        return issues

    for fname in os.listdir(wiremock_dir):
        if not fname.endswith('.json'):
            continue
        fpath = os.path.join(wiremock_dir, fname)
        try:
            with open(fpath, 'r', encoding='utf-8') as f:
                content = f.read()
        except Exception as e:
            issues.append(f"{fname}: 읽기 실패 — {e}")
            continue

        if not content.strip():
            issues.append(f"{fname}: 빈 파일")
            continue

        try:
            parsed = json.loads(content)
        except json.JSONDecodeError as e:
            issues.append(f"{fname}: 유효하지 않은 JSON — {e}")
            continue

        if "request" not in parsed:
            issues.append(f"{fname}: 'request' 최상위 키 누락")
        if "response" not in parsed:
            issues.append(f"{fname}: 'response' 최상위 키 누락")

    return issues


# SQL1 (batch·scheduled): Db.execute·SchemaDb.executeFile 템플릿은 `${KEY}` 를 문자열 치환하지 않고 PreparedStatement `?` 로
# 바인딩한다. 따옴표 안의 `?` 는 리터럴이라 "Parameter index out of range" 로 실패한다 (Task 17 실측).
# API 파이프라인(http)의 문자열 치환 헬퍼 관례(`'${KEY}'`)와 다르므로 http 프로필에는 적용하지 않는다.
_SQL1_PLACEHOLDER = re.compile(r"\$\{[A-Z_]+\}")
_JAVA_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')
_SQL1_HINT = ("${KEY} 는 PreparedStatement ? 로 바인딩되므로 따옴표로 감싸지 않는다 — "
              "문자열 조합은 CONCAT('…', ${KEY}, '…')")


def _quoted_placeholders(sql):
    """SQL 텍스트의 작은따옴표 문자열 리터럴(`''`·`\\'` 이스케이프 인지) 중 `${KEY}` 를 담은 것 목록.
    `--` 줄 주석과 `/* */` 블록 주석 안은 보지 않는다. 닫히지 않은 리터럴은 판정하지 않는다."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if c == "-" and sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j + 1
            continue
        if c == "/" and sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c == "'":
            j = i + 1
            while j < n:
                if sql[j] == "\\":
                    j += 2
                    continue
                if sql[j] == "'":
                    if sql.startswith("''", j):
                        j += 2
                        continue
                    break
                j += 1
            if j >= n:
                return out
            lit = sql[i:j + 1]
            if _SQL1_PLACEHOLDER.search(lit):
                out.append(lit)
            i = j + 1
            continue
        i += 1
    return out


def validate_sql_placeholders(sql_dir):
    """[SQL1] sql_dir 의 *.sql 에서 따옴표 안 `${KEY}` 를 파일마다 하나의 위반으로 낸다 (주석 제외)."""
    issues = []
    if not sql_dir or not os.path.isdir(sql_dir):
        return issues
    for fname in sorted(os.listdir(sql_dir)):
        if not fname.endswith(".sql"):
            continue
        try:
            with open(os.path.join(sql_dir, fname), encoding="utf-8") as f:
                hits = _quoted_placeholders(f.read())
        except OSError:
            continue
        if hits:
            issues.append("[SQL1] %s: 따옴표 안 플레이스홀더 %s — %s" % (fname, ", ".join(hits[:3]), _SQL1_HINT))
    return issues


def _sql1_java(java_code):
    """[SQL1] 테스트 소스(주석 제거본)의 Java 문자열 리터럴 안에서 따옴표로 감싼 `${KEY}`."""
    hits = [h for s in _JAVA_STRING.finditer(java_code) for h in _quoted_placeholders(s.group(0)[1:-1].replace('\\"', '"'))]
    return ["[SQL1] 테스트 소스 SQL 문자열의 따옴표 안 플레이스홀더 %s — %s" % (", ".join(hits[:3]), _SQL1_HINT)] if hits else []


def validate_sql_files(sql_dir, prefix=None, require_teardown=True):
    """SQL setup/teardown 파일 존재 여부를 확인합니다.

    require_teardown=False: scheduled 프로파일의 db_per_test 격리 — 테스트별 스키마 DROP 이 teardown 을 대신한다
    (generate-scheduled-tests SKILL.md B4 산출물 표: "teardown 불필요").

    Returns:
        list[str]: 발견된 문제 목록
    """
    issues = []
    if not sql_dir or not os.path.isdir(sql_dir):
        issues.append(f"SQL 디렉토리가 존재하지 않습니다: {sql_dir}")
        return issues

    sql_files = [f for f in os.listdir(sql_dir) if f.endswith('.sql')]
    if not sql_files:
        issues.append(f"SQL 파일이 없습니다: {sql_dir}")
        return issues

    setup_files = [f for f in sql_files if 'setup' in f.lower()]
    teardown_files = [f for f in sql_files if 'teardown' in f.lower()]

    if not setup_files:
        issues.append("setup SQL 파일이 없습니다")
    if not teardown_files and require_teardown:
        issues.append("teardown SQL 파일이 없습니다")

    return issues


def main():
    parser = argparse.ArgumentParser(
        description="Validate generated black-box test code and resources"
    )
    parser.add_argument("--java-file", required=True,
                        help="Path to the Java test file to validate")
    parser.add_argument("--wiremock-dir", default=None,
                        help="Directory containing WireMock JSON mapping files")
    parser.add_argument("--sql-dir", default=None,
                        help="Directory containing SQL setup/teardown files")
    parser.add_argument("--internal-package", default=None,
                        help="Internal package prefix to forbid importing (e.g. 'com.example.myapp'). "
                             "Auto-detected from project if omitted.")
    parser.add_argument("--profile", choices=["http", "batch", "scheduled", "listener", "dbjob"], default="http",
                        help="검증 프로파일 (기본 http). batch 는 BB1~BB7, scheduled 는 SB1~SB7, listener 는 LB1~LB8, dbjob 은 DB1~DB7 규칙을 추가한다 (dbjob 은 --batch-map 필수).")
    parser.add_argument("--batch-map", default=None,
                        help="batch-map JSON (선택). 없으면 BB4/BB5/BB7 은 건너뛴다.")
    parser.add_argument("--java-release", type=int, default=None,
                        help="대상 모듈 Java release(8·11·17·21). 주어지면 그보다 높은 문법·API 토큰을 [JL] ERROR 로 보고한다.")
    parser.add_argument("--runtime-json", default=None,
                        help="runtime.json — java_release·runtime_image·module·modules(test_source_root)를 읽어 자동 채운다(명시 플래그가 우선).")
    parser.add_argument("--dockerfile", default=None,
                        help="Dockerfile 경로. runtime_image 와 함께 주어지면 마지막 FROM 값을 비교한다.")
    args = parser.parse_args()
    java_release, runtime_image, test_source_root = args.java_release, None, None
    if args.runtime_json:
        try:
            with open(args.runtime_json, encoding="utf-8") as f:
                runtime_data = json.load(f)
            if not isinstance(runtime_data, dict):
                raise ValueError("not an object")
        except (OSError, ValueError) as exc:
            print("--runtime-json 을 읽을 수 없습니다 (%s): %s" % (args.runtime_json, exc), file=sys.stderr)
            sys.exit(2)
        runtime_image = runtime_data.get("runtime_image")
        module_row = None
        rows = [row for row in runtime_data.get("modules") or [] if isinstance(row, dict)]
        wanted_module = runtime_data.get("module")
        if wanted_module is not None:
            module_row = next((row for row in rows if wanted_module in (row.get("path"), row.get("name"))), None)
        else:                                   # module 미지정: 경로 "." 행, 없으면 모듈이 하나뿐일 때 그것 (None 으로 행을 찾지 않는다)
            module_row = next((row for row in rows if row.get("path") in (".", "")), rows[0] if len(rows) == 1 else None)
        if java_release is None:
            from_runtime = runtime_data.get("java_release")
            if from_runtime is None and module_row:
                from_runtime = module_row.get("java_release")
            java_release = from_runtime if isinstance(from_runtime, int) and not isinstance(from_runtime, bool) else None
        if module_row and module_row.get("test_source_root"):
            module_path = str(module_row.get("path") or ".")
            test_source_root = str(module_row["test_source_root"]) if module_path in (".", "") else module_path.rstrip("/") + "/" + str(module_row["test_source_root"])
    batch_map = None
    if args.profile == "dbjob":
        # DB5(락)·DB6(금지 테이블 목록)의 판정 근거가 batch-map 이다 — 없거나 읽을 수 없으면 판정하지 않고 exit 2
        try:
            with open(args.batch_map, encoding="utf-8") as f:
                batch_map = json.load(f)
        except (TypeError, OSError, ValueError):
            print("dbjob 프로필은 --batch-map 필요(DB5·DB6 판정 근거): 없거나 읽을 수 없는 JSON 입니다 (%s)" % args.batch_map, file=sys.stderr)
            sys.exit(2)
    elif args.batch_map:
        with open(args.batch_map, encoding="utf-8") as f:
            batch_map = json.load(f)

    # Build internal import pattern from --internal-package if provided
    internal_pattern = None
    if args.internal_package:
        escaped = re.escape(args.internal_package)
        internal_pattern = _build_internal_import_pattern([escaped + r'\.'])

    all_issues = []
    all_warnings = []
    exit_code = 0

    # Java 검증
    is_valid, java_violations, java_warnings = validate_java_file(
        args.java_file, internal_pattern, profile=args.profile,
        batch_map=batch_map, wiremock_dir=args.wiremock_dir,
        base_package=args.internal_package, sql_dir=args.sql_dir,
        java_release=java_release, runtime_image=runtime_image,
        test_source_root=test_source_root, dockerfile=args.dockerfile)
    all_warnings.extend(java_warnings)
    if not is_valid:
        all_issues.extend(java_violations)
        exit_code = 1

    # WireMock 검증
    if args.wiremock_dir:
        wm_issues = validate_wiremock_files(args.wiremock_dir)
        if wm_issues:
            all_issues.extend(wm_issues)
            exit_code = 1

    # SQL 검증 (존재 여부 + 스코프/내용)
    if args.sql_dir:
        # 면제는 batch-map 이 db_per_test 를 명시할 때만 — 모드를 모르면(batch-map 없음) 보수적으로 teardown 을 요구한다
        schema_dropped = ((args.profile == "scheduled" and ((batch_map or {}).get("isolation") or {}).get("mode") == "db_per_test")
                          or (args.profile == "dbjob" and ((batch_map or {}).get("isolation") or {}).get("mode") == "isolated_instance"))
        sql_issues = validate_sql_files(args.sql_dir, require_teardown=not schema_dropped)
        sql_issues.extend(validate_sql_scope(args.sql_dir))
        if args.profile in ("batch", "scheduled"):
            sql_issues.extend(validate_sql_placeholders(args.sql_dir))
        if sql_issues:
            all_issues.extend(sql_issues)
            exit_code = 1

    # 결과 출력 (JSON)
    result = {
        "valid": exit_code == 0,
        "java_file": args.java_file,
        "violations": all_issues,
        "warnings": all_warnings,
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if exit_code == 0:
        print("\n✅ 검증 통과", file=sys.stderr)
    else:
        print(f"\n❌ 검증 실패: {len(all_issues)}건의 위반 발견", file=sys.stderr)
    if all_warnings:
        print(f"⚠️  경고 {len(all_warnings)}건 (실패 처리하지 않음 — 사람이 판단할 항목)",
              file=sys.stderr)

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
