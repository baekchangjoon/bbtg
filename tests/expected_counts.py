"""E2E 기대 수치의 단일 출처 (4b Task 21, 계획 리뷰 S-I3).

다섯 E2E(batch·scheduled·listener·dbjob·forms)의 회귀 단언과 docs_check 가 이 모듈을 읽는다.
수치가 바뀌면 여기와 README KO/EN·`.github/workflows/ci.yml` 주석·`.claude-plugin/plugin.json` 만 고친다.
"""

HARNESS_CASES = 241          # python3 tests/run_tests.py — "Results: 241/241 passed, 0 xfail" (4d Task 23 실측: 4c 161 + 4d 하네스 80)
SELFTEST_SUITES = 21         # python3 tests/run_selftests.py — 21/21
PLUGIN_VERSION = "1.8.0"     # .claude-plugin/plugin.json version
SKILLS = 29                  # skills/*/SKILL.md (오케스트레이션 6, 분석·실행·운영 20, 부하 테스트 3)
# 4c spec §3.4 — E2E-F12 "README KO/EN fixture 표 = run_tests FIXTURES": README 표 행 − README_FIXTURE_EXCLUDES == FIXTURES 키 − FIXTURE_KEY_EXCLUDES
README_FIXTURE_EXCLUDES = ("inspect-stack", "validate-fixtures")   # 하네스 밖 디렉터리(README 표에만 있음)
FIXTURE_KEY_EXCLUDES = ("golden",)                                  # README 표에 없는 내부 골든 묶음(run_tests FIXTURES 에만 있음)


def ratio(n: int) -> str:
    """'n/n' — run_tests·run_selftests 요약 줄에서 찾는 문자열."""
    return "%d/%d" % (n, n)


HARNESS_RATIO = ratio(HARNESS_CASES)
SELFTEST_RATIO = ratio(SELFTEST_SUITES)
CI_HARNESS = "%d케이스" % HARNESS_CASES      # ci.yml 주석·README 문구
CI_SUITES = "%d스위트" % SELFTEST_SUITES
