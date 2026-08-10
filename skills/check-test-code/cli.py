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


def validate_java_file(java_path, internal_pattern=None):
    """Java 테스트 파일을 정적 검증합니다.

    Returns:
        (is_valid, violations): bool, list[str]
    """
    if not os.path.exists(java_path):
        return False, [f"파일이 존재하지 않습니다: {java_path}"]

    with open(java_path, 'r', encoding='utf-8') as f:
        java_code = f.read()

    violations = []
    pattern = internal_pattern or INTERNAL_IMPORT_PATTERN

    violations = []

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

    return len(violations) == 0, violations


# ---------------------------------------------------------------------------
# 테스트 유의미성 정적 검증 (S12/S13)
# ---------------------------------------------------------------------------

# 구조적으로 절대 실패할 수 없는 단언 패턴
_ALWAYS_TRUE_ASSERTIONS = [
    (re.compile(r'assertFalse\s*\(\s*\w*\.?next\s*\(\s*\)\s*\)'),
     "항상 참인 단언: PK/단건 조회 후 assertFalse(rs.next())는 구조적으로 항상 성립합니다. "
     "assertTrue(rs.next()) 후 각 컬럼 값을 assertEquals로 검증하세요"),
    (re.compile(r'assert(?:True|That)\s*\([^;]*\.size\s*\(\s*\)\s*>=\s*0'),
     "항상 참인 단언: size() >= 0 은 언제나 참입니다. 정확한 건수를 assertEquals로 검증하세요"),
    (re.compile(r'assertTrue\s*\(\s*true\s*\)|assertNotNull\s*\(\s*"[^"]*"\s*\)'),
     "항상 참인 단언: 리터럴에 대한 단언은 아무것도 검증하지 않습니다"),
]


def _find_always_true_assertions(java_code: str) -> list:
    found = []
    for pattern, message in _ALWAYS_TRUE_ASSERTIONS:
        if pattern.search(java_code):
            found.append(message)
    return found


def _strip_sql_comments(sql: str) -> str:
    sql = re.sub(r'--[^\n]*', '', sql)
    return re.sub(r'/\*.*?\*/', '', sql, flags=re.DOTALL)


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
            if re.search(r'\btruncate\s+table\b|\btruncate\b', lower):
                issues.append(f"{fname}: TRUNCATE 금지 — 이 테스트가 만든 키만 삭제하세요 (스코프 격리)")

            for stmt in body.split(";"):
                s = stmt.strip()
                if not s:
                    continue
                sl = s.lower()
                if sl.startswith("delete") or sl.startswith("update"):
                    if " where " not in sl.replace("\n", " "):
                        issues.append(
                            f"{fname}: WHERE 없는 {sl.split()[0].upper()} 금지 — "
                            f"테이블 전체가 삭제/변경됩니다: {' '.join(s.split())[:80]}")
                        continue
                    where_clause = re.split(r'\bwhere\b', s, flags=re.IGNORECASE)[-1]
                    if re.search(r'\bor\b', where_clause, re.IGNORECASE):
                        # OR로 묶인 각 항이 이 테스트의 플레이스홀더를 쓰는지 확인
                        terms = re.split(r'\bor\b', where_clause, flags=re.IGNORECASE)
                        unscoped = [t.strip() for t in terms if "${" not in t]
                        if unscoped:
                            issues.append(
                                f"{fname}: 과대범위 삭제 조건 — OR 항 `{unscoped[0][:60]}`이(가) "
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
    exit_code = 0

    # Java 검증
    is_valid, java_violations = validate_java_file(args.java_file, internal_pattern)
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
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))

    if exit_code == 0:
        print("\n✅ 검증 통과", file=sys.stderr)
    else:
        print(f"\n❌ 검증 실패: {len(all_issues)}건의 위반 발견", file=sys.stderr)

    sys.exit(exit_code)


if __name__ == "__main__":
    main()
