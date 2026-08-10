#!/usr/bin/env python3
"""스킬 단위 셀프테스트 러너.

`skills/*/selftest.py`를 모두 찾아 실행하고 결과를 집계한다.
run_tests.py(픽스처 통합 검증)와 상호 보완 관계다 — 이쪽은 외부 의존성 없이
순수 함수 단위의 회귀를 고정한다.

사용법:
    python3 tests/run_selftests.py [--skill <name>]
"""
import argparse
import subprocess
import sys
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description="BBTG 스킬 셀프테스트 러너")
    parser.add_argument("--skill", default=None, help="특정 스킬만 실행 (예: check-test-code)")
    parser.add_argument("--skills-dir", default=None, help="스킬 디렉토리 경로")
    args = parser.parse_args()

    repo_root = Path(__file__).resolve().parent.parent
    skills_dir = Path(args.skills_dir).resolve() if args.skills_dir else repo_root / "skills"

    selftests = sorted(skills_dir.glob("*/selftest.py"))
    if args.skill:
        selftests = [p for p in selftests if p.parent.name == args.skill]
        if not selftests:
            print(f"❌ selftest 없음: {args.skill}")
            return 1

    if not selftests:
        print(f"⚠️  selftest.py를 찾지 못했습니다: {skills_dir}")
        return 1

    print("=" * 70)
    print("  BBTG Skill Selftests")
    print("=" * 70)

    passed, failed = 0, 0
    failures = []
    for path in selftests:
        name = path.parent.name
        result = subprocess.run([sys.executable, str(path)],
                                capture_output=True, text=True, timeout=120)
        if result.returncode == 0:
            passed += 1
            summary = [ln for ln in result.stdout.strip().split("\n") if "selftest:" in ln]
            print(f"  ✅ {name:<24} {summary[-1].split(':', 1)[1].strip() if summary else ''}")
        else:
            failed += 1
            failures.append((name, result.stdout + result.stderr))
            print(f"  ❌ {name}")

    for name, output in failures:
        print(f"\n--- {name} ---")
        for line in output.strip().split("\n"):
            if line.strip().startswith("FAIL") or "actual=" in line or "expected=" in line:
                print(f"  {line}")

    print("\n" + "=" * 70)
    print(f"  Results: {passed}/{passed + failed} selftest suites passed")
    print("=" * 70)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
