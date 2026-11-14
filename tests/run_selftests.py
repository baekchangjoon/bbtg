#!/usr/bin/env python3
"""스킬 단위 셀프테스트 러너.

`skills/*/selftest.py`를 모두 찾아 실행하고 결과를 집계한다.
run_tests.py(픽스처 통합 검증)와 상호 보완 관계다 — 이쪽은 외부 의존성 없이
순수 함수 단위의 회귀를 고정한다.

사용법:
    python3 tests/run_selftests.py [--skill <name>] [--with-docker]

assess-mutation 의 Docker 케이스는 기본 제외한다(--no-docker 전달) — 이미지 빌드가
자원 경합 환경에서 타임아웃을 넘겨 오탐 실패를 내고, 러너의 강제 종료가 teardown 을
건너뛰어 컨테이너를 누수시킨 실측 사례가 있다. Docker 경로까지 검증하려면
--with-docker 를 주거나 `python3 skills/assess-mutation/selftest.py` 를 직접 실행한다.
"""
import argparse
import shutil
import signal
import subprocess
import sys
from pathlib import Path

DOCKER_SWEEP_PREFIX = "bbtg-q2-selftest"
DEFAULT_TIMEOUT = 120
# 스위트별 시한(초) — 실측 × 1.5 이상, 최소 300 (4c Task 9). 실측(JDK17, 단독): generate-scheduled-tests 102초,
# run-scheduled-job 51초(4c cron agent JVM 시나리오 포함). 나머지는 DEFAULT_TIMEOUT. CI selftest 단계 시한
# (.github/workflows/ci.yml)은 이 표의 합(= 19 × 120 + 300 + 300 = 2880초)보다 커야 한다.
SUITE_TIMEOUTS = {"run-scheduled-job": 300, "generate-scheduled-tests": 300,
                  # 4d R-3: 새 selftest_parts(build_adapters·source_layout·java_level·junit_runner)와 템플릿 Java 8 컴파일 검사가 소유 스위트에 붙는다
                  "common_lib": 300, "run-batch-job": 300, "generate-listener-tests": 300, "generate-dbjob-tests": 300}


def _sweep_selftest_docker():
    """타임아웃 강제 종료로 selftest 의 teardown 이 건너뛰어졌을 때의 사후 정리.

    assess-mutation selftest 전용 접두어(bbtg-q2-selftest-*)로만 스코프한다 —
    다른 컨테이너·공유 인프라는 건드리지 않는다.
    """
    if not shutil.which("docker"):
        return
    ids = subprocess.run(
        ["docker", "ps", "-aq", "--filter", f"name={DOCKER_SWEEP_PREFIX}"],
        capture_output=True, text=True).stdout.split()
    if ids:
        subprocess.run(["docker", "rm", "-f", *ids], capture_output=True)
        print(f"  ⚠️  타임아웃 잔여 컨테이너 {len(ids)}개 정리 (name={DOCKER_SWEEP_PREFIX}*)")
    for kind in ("network", "volume"):
        names = subprocess.run(
            ["docker", kind, "ls", "-q", "--filter", f"name={DOCKER_SWEEP_PREFIX}"],
            capture_output=True, text=True).stdout.split()
        if names:
            subprocess.run(["docker", kind, "rm", *names], capture_output=True)


def _run_with_grace(cmd, timeout):
    """SIGTERM 유예 후 kill — selftest 가 자체 teardown(시그널 핸들러)을 수행할 기회를 준다."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err, False
    except subprocess.TimeoutExpired:
        proc.send_signal(signal.SIGTERM)
        try:
            out, err = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            proc.kill()
            out, err = proc.communicate()
        return proc.returncode if proc.returncode is not None else -9, out or "", (err or "") + "\n[TIMEOUT]", True


def main():
    parser = argparse.ArgumentParser(description="BBTG 스킬 셀프테스트 러너")
    parser.add_argument("--skill", default=None, help="특정 스킬만 실행 (예: check-test-code)")
    parser.add_argument("--skills-dir", default=None, help="스킬 디렉토리 경로")
    parser.add_argument("--with-docker", action="store_true",
                        help="assess-mutation 의 Docker 케이스 포함 (기본 제외, 한도 600초)")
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
        cmd = [sys.executable, str(path)]
        timeout = SUITE_TIMEOUTS.get(name, DEFAULT_TIMEOUT)
        if name == "assess-mutation":
            if args.with_docker:
                timeout = 600
            else:
                cmd.append("--no-docker")
        rc, out, err, timed_out = _run_with_grace(cmd, timeout)
        if timed_out and name == "assess-mutation":
            _sweep_selftest_docker()
        if rc == 0:
            passed += 1
            summary = [ln for ln in out.strip().split("\n") if "selftest:" in ln]
            print(f"  ✅ {name:<24} {summary[-1].split(':', 1)[1].strip() if summary else ''}")
        else:
            failed += 1
            failures.append((name, out + err))
            print(f"  ❌ {name}" + ("  (TIMEOUT)" if timed_out else ""))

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
