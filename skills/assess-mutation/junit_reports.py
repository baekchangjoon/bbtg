#!/usr/bin/env python3
"""
assess-mutation: JUnit/surefire XML 리포트 파서

왜 필요한가 (A3 실측):
  뮤턴트의 KILLED 판정 근거가 "스위트 종료코드 != 0" 하나뿐이면, 컴파일 오류·
  인프라 장애·환경 문제로 스위트가 죽은 것도 KILLED 로 집계된다. 실제로
  petclinic 감사에서 "9 KILLED" 의 상당수가 **신규 테스트가 아니라 기존 테스트**가
  죽인 것이었는데, 어떤 테스트가 왜 실패했는지 산출물에 없어 사후 감사가 불가능했다.

이 모듈은 표준 JUnit XML(`TEST-*.xml`)을 읽어
  - 실행/실패/에러 수
  - 실패한 테스트의 클래스·메서드명·실패 유형
을 뽑아 뮤턴트별 결과에 붙인다. 리포트가 없으면(파이썬 스위트 등) 조용히 빈 결과를
돌려주고, 호출자는 "exit-code-only" 근거임을 산출물에 남긴다.
"""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Dict, List, Optional

# XML 파서: defusedxml 이 있으면 그것을 쓴다(XXE/entity 폭탄 방어). 없으면 표준
# ElementTree 로 폴백한다 — 이 스킬은 외부 의존성 없이 동작해야 하고, 파싱 대상은
# 같은 머신의 빌드가 방금 만든 리포트다. 어느 쪽이든 파싱 실패는 예외로 잡아
# unreadable_files 로 집계하고 게이트를 죽이지 않는다.
try:  # pragma: no cover - 환경 의존
    from defusedxml import ElementTree as ET  # type: ignore
except ImportError:  # pragma: no cover - 환경 의존
    import xml.etree.ElementTree as ET  # type: ignore

# 흔한 빌드 도구의 표준 리포트 경로
DEFAULT_REPORT_GLOBS = (
    "**/target/surefire-reports/TEST-*.xml",
    "**/target/failsafe-reports/TEST-*.xml",
    "**/build/test-results/**/TEST-*.xml",
)

# 저장소 전체를 훑다가 폭주하지 않도록 상한을 둔다
MAX_REPORT_FILES = 2000


def discover_reports(work_dir: Path, globs=None, since_ts: Optional[float] = None
                     ) -> List[Path]:
    """리포트 XML 파일을 찾는다.

    since_ts 를 주면 그 시각 이후에 쓰인 파일만 본다 — 이전 뮤턴트(혹은 이전 실행)의
    리포트를 이번 뮤턴트의 근거로 잘못 쓰는 것을 막는다.
    """
    patterns = tuple(globs) if globs else DEFAULT_REPORT_GLOBS
    found: List[Path] = []
    seen = set()
    for pattern in patterns:
        try:
            for path in work_dir.glob(pattern):
                if len(found) >= MAX_REPORT_FILES:
                    return found
                if not path.is_file():
                    continue
                key = str(path.resolve())
                if key in seen:
                    continue
                try:
                    mtime = path.stat().st_mtime
                except OSError:
                    continue
                if since_ts is not None and mtime < since_ts - 1.0:
                    continue
                seen.add(key)
                found.append(path)
        except (OSError, ValueError):
            continue
    return found


def _iter_testsuites(root):
    if root.tag == "testsuite":
        yield root
    for suite in root.iter("testsuite"):
        if suite is not root:
            yield suite


def parse_reports(paths: List[Path], max_failures: int = 25) -> Dict:
    """리포트 파일 목록을 집계한다.

    Returns:
        {parsed_files, tests, failures, errors, skipped, failing_tests[], suites[]}
    """
    summary = {
        "parsed_files": 0,
        "unreadable_files": 0,
        "tests": 0,
        "failures": 0,
        "errors": 0,
        "skipped": 0,
        "failing_tests": [],
        "suites": [],
    }
    for path in paths:
        try:
            root = ET.parse(str(path)).getroot()
        except Exception:  # noqa: BLE001 - 파서 종류에 따라 예외 타입이 다르다
            summary["unreadable_files"] += 1
            continue
        summary["parsed_files"] += 1
        for suite in _iter_testsuites(root):
            def _int(attr):
                try:
                    return int(suite.get(attr, "0") or 0)
                except ValueError:
                    return 0
            s_tests, s_fail = _int("tests"), _int("failures")
            s_err, s_skip = _int("errors"), _int("skipped")
            summary["tests"] += s_tests
            summary["failures"] += s_fail
            summary["errors"] += s_err
            summary["skipped"] += s_skip
            summary["suites"].append({
                "name": suite.get("name", path.stem),
                "tests": s_tests, "failures": s_fail,
                "errors": s_err, "skipped": s_skip,
            })
            for case in suite.iter("testcase"):
                for kind in ("failure", "error"):
                    node = case.find(kind)
                    if node is None:
                        continue
                    if len(summary["failing_tests"]) < max_failures:
                        summary["failing_tests"].append({
                            "class": case.get("classname", suite.get("name", "")),
                            "test": case.get("name", ""),
                            "kind": kind,
                            "type": node.get("type", ""),
                            "message": (node.get("message") or "").strip()[:300],
                        })
    return summary


def collect(work_dir: Path, globs=None, since_ts: Optional[float] = None) -> Dict:
    """discover + parse 한 번에."""
    paths = discover_reports(work_dir, globs, since_ts)
    result = parse_reports(paths)
    result["files"] = [str(p) for p in paths]
    return result


def has_test_level_failure(summary: Dict) -> bool:
    """리포트가 '테스트 단언/에러로 실패'했음을 증명하는가."""
    return bool(summary.get("failures", 0) or summary.get("errors", 0))


def preserve(paths: List[Path], work_dir: Path, dest_dir: Path) -> List[str]:
    """리포트 파일을 산출물 디렉토리로 복사해 보존한다 (A9).

    뮤턴트 루프는 같은 리포트 경로를 N회 덮어쓴다. 베이스라인 리포트를 남겨두지
    않으면 저장소에 남는 유일한 실행 기록이 **마지막 뮤턴트의 RED 리포트**가 되어,
    "게이트 시작 시점에 스위트가 GREEN 이었다"는 증거가 사라진다.
    """
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved: List[str] = []
    for path in paths:
        try:
            rel = path.resolve().relative_to(work_dir.resolve())
            name = str(rel).replace("/", "__")
        except (ValueError, OSError):
            name = path.name
        target = dest_dir / name
        try:
            shutil.copy2(str(path), str(target))
        except OSError:
            continue
        saved.append(str(target))
    return saved


# ─────────────────────────────────────────────
# --test-cmd 범위 판정 (A2)
# ─────────────────────────────────────────────

# 테스트 선택 플래그. 이게 없으면 스위트 전체(=기존 테스트 포함)를 돌린 것이고,
# 그 결과로 나온 KILLED 는 신규 테스트의 성과로 귀속할 수 없다.
_TEST_SELECTORS = (
    "-Dtest=", "-Dit.test=", "-Dtest ", "--tests", "-Dgroups=",
    "-Dsurefire.includes", "-Dincludes=", "-Dfailsafe.includes",
    "-k ", "--include", "--filter", "-run ", "-Dcucumber.filter",
)


def classify_test_cmd(test_cmd: str) -> Dict:
    """`--test-cmd` 가 특정 테스트만 고르는지, 스위트 전체를 도는지 판정한다.

    "전체"로 판정되면 KILLED 가 신규 테스트 때문인지 기존 테스트 때문인지
    구분할 수 없다 — 실측 사고(A2)가 정확히 이 경우였다.
    """
    cmd = test_cmd or ""
    matched = [s for s in _TEST_SELECTORS if s in cmd]
    return {
        "command": cmd,
        "scope": "targeted" if matched else "unrestricted",
        "selectors": [s.strip() for s in matched],
        "warning": ("" if matched else
                    "테스트 선택 플래그가 없습니다 — 기존 테스트가 함께 실행되면 "
                    "KILLED 를 신규 테스트의 성과로 귀속할 수 없습니다."),
    }
