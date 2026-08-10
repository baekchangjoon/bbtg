"""
check-test-code: 생성된 테스트 코드(.java)와 관련 리소스 파일을 정적 검증합니다.

검증 항목:
  1. 금지 키워드: @MockBean, @Mock, mockStatic, @SpringBootTest, @Autowired, stubFor( 등
  2. 내부 클래스 import 금지: com.example.demo.* import 탐지
  3. WireMock JSON 매핑 파일 유효성 (JSON 파싱 + request/response 키)
  4. SQL 파일 존재 여부

girihan 원본과의 차이:
  - LLM 마크다운 응답 파싱 제거 → .java 파일 직접 검증
  - extends TestBase 체크 제거 (우리 패턴은 TestBase 미사용)
  - 내부 패키지 import 검사 추가
"""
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


def validate_java_file(java_path, internal_pattern=None):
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

    return len(violations) == 0, violations, _find_assertion_warnings(java_code)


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


def validate_sql_files(sql_dir, prefix=None):
    """SQL setup/teardown 파일 존재 여부를 확인합니다.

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
    if not teardown_files:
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
    args = parser.parse_args()

    # Build internal import pattern from --internal-package if provided
    internal_pattern = None
    if args.internal_package:
        escaped = re.escape(args.internal_package)
        internal_pattern = _build_internal_import_pattern([escaped + r'\.'])

    all_issues = []
    all_warnings = []
    exit_code = 0

    # Java 검증
    is_valid, java_violations, java_warnings = validate_java_file(args.java_file, internal_pattern)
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
        sql_issues = validate_sql_files(args.sql_dir)
        sql_issues.extend(validate_sql_scope(args.sql_dir))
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
