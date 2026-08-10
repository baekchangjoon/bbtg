#!/usr/bin/env python3
"""
assess-coverage 자체 검증

합성 JaCoCo XML 리포트로 다음을 검증한다 (docs/design/mutation-score-gate.md AC-8):
  - 분기 0개 + INSTRUCTION 100% 메서드에 TAUTOLOGY 경고가 출력된다
  - 분기가 있는 메서드에 BRANCH 커버리지가 병기된다
  - 경고가 PASS/FAIL 판정과 종료 코드를 바꾸지 않는다 (기존 게이트 비파괴)

사용법:
    python3 skills/assess-coverage/selftest.py
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLI = HERE / "cli.py"

# PostService.createPost  : 분기 0개 + INSTRUCTION 100%  → TAUTOLOGY
# AuthService.validate    : 분기 8개 중 2개만 커버        → BRANCH 병기 대상
# LegacyService.oldMethod : INSTRUCTION 50%              → FAIL 유지
JACOCO_XML = """<?xml version="1.0" encoding="UTF-8"?>
<report name="Server Coverage">
  <package name="com/example/app">
    <class name="com/example/app/PostService" sourcefilename="PostService.java">
      <method name="createPost" desc="()V" line="10">
        <counter type="INSTRUCTION" missed="0" covered="24"/>
        <counter type="LINE" missed="0" covered="6"/>
        <counter type="METHOD" missed="0" covered="1"/>
      </method>
      <counter type="INSTRUCTION" missed="0" covered="24"/>
      <counter type="LINE" missed="0" covered="6"/>
    </class>
    <class name="com/example/app/AuthService" sourcefilename="AuthService.java">
      <method name="validate" desc="(Ljava/lang/String;)Z" line="20">
        <counter type="INSTRUCTION" missed="4" covered="36"/>
        <counter type="BRANCH" missed="6" covered="2"/>
        <counter type="LINE" missed="1" covered="9"/>
      </method>
      <counter type="INSTRUCTION" missed="4" covered="36"/>
      <counter type="BRANCH" missed="6" covered="2"/>
    </class>
    <class name="com/example/app/LegacyService" sourcefilename="LegacyService.java">
      <method name="oldMethod" desc="()V" line="30">
        <counter type="INSTRUCTION" missed="50" covered="50"/>
        <counter type="BRANCH" missed="3" covered="1"/>
      </method>
      <counter type="INSTRUCTION" missed="50" covered="50"/>
      <counter type="BRANCH" missed="3" covered="1"/>
    </class>
  </package>
</report>
"""

# 0/0 카운터 회귀 픽스처:
# JaCoCo는 빈 마커 클래스·인터페이스에도 INSTRUCTION 0/0 카운터를 낸다.
# 이런 항목을 판정 집합에서 빼면 FAIL이 PASS로 뒤집힌다(기존 게이트 파괴).
ZERO_COUNTER_XML = """<?xml version="1.0" encoding="UTF-8"?>
<report name="Server Coverage">
  <package name="com/example/app">
    <class name="com/example/app/GoodService" sourcefilename="GoodService.java">
      <method name="work" desc="()V" line="10">
        <counter type="INSTRUCTION" missed="10" covered="90"/>
        <counter type="BRANCH" missed="1" covered="9"/>
      </method>
      <counter type="INSTRUCTION" missed="10" covered="90"/>
      <counter type="BRANCH" missed="1" covered="9"/>
    </class>
    <class name="com/example/app/MarkerService" sourcefilename="MarkerService.java">
      <method name="noop" desc="()V" line="5">
        <counter type="INSTRUCTION" missed="0" covered="0"/>
      </method>
      <counter type="INSTRUCTION" missed="0" covered="0"/>
    </class>
  </package>
</report>
"""


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="bbtg-coverage-selftest-"))
    report_dir = root / "target" / "site" / "server-coverage"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "server-coverage.xml").write_text(JACOCO_XML, encoding="utf-8")

    passed, failed = [], []

    def check(name, ok, detail=""):
        (passed if ok else failed).append(name)
        print("  {} {}{}".format("✅" if ok else "❌", name, ("  — " + detail) if (detail and not ok) else ""))

    print("=" * 72)
    print("  assess-coverage 자체 검증 (AC-8)")
    print("=" * 72)

    try:
        r = subprocess.run(
            [sys.executable, str(CLI),
             "--classes", "PostService,AuthService,LegacyService",
             "--report-dir", str(report_dir)],
            capture_output=True, text=True, cwd=str(root), timeout=120)
        out = r.stdout + r.stderr

        check("TAUTOLOGY 경고 출력", "TAUTOLOGY" in out)
        check("tautology 대상 메서드 지목", "PostService.createPost" in out,
              "출력에 메서드명이 없음")
        check("분기 없음 표기", "분기 없음" in out or "분기 0개" in out)
        check("BRANCH 커버리지 병기", "2/8" in out, "AuthService 분기 2/8이 보이지 않음")
        check("assess-mutation 후속 단계 안내", "assess-mutation" in out)
        check("판정 기준은 INSTRUCTION 유지 (LegacyService FAIL)",
              "LegacyService" in out and "FAIL" in out)
        # 경고는 종료 코드를 바꾸지 않는다: LegacyService가 50%라 FAIL → exit 1
        check("경고가 종료 코드를 바꾸지 않음 (FAIL → exit 1)", r.returncode == 1,
              "exit={}".format(r.returncode))

        # tautology 항목만 있으면 PASS(exit 0) 여야 한다
        r2 = subprocess.run(
            [sys.executable, str(CLI), "--classes", "PostService",
             "--report-dir", str(report_dir)],
            capture_output=True, text=True, cwd=str(root), timeout=120)
        check("tautology 경고에도 PASS면 exit 0", r2.returncode == 0,
              "exit={}".format(r2.returncode))
        check("PASS 상태에서도 TAUTOLOGY 경고는 출력", "TAUTOLOGY" in r2.stdout)

        # ── 회귀 방지: INSTRUCTION 0/0 항목이 판정 집합에서 빠지면 안 된다
        zero_dir = root / "zero" / "target" / "site" / "server-coverage"
        zero_dir.mkdir(parents=True, exist_ok=True)
        (zero_dir / "server-coverage.xml").write_text(ZERO_COUNTER_XML, encoding="utf-8")
        r3 = subprocess.run(
            [sys.executable, str(CLI), "--classes", "GoodService,MarkerService",
             "--report-dir", str(zero_dir)],
            capture_output=True, text=True, cwd=str(root), timeout=120)
        check("0/0 클래스가 판정 집합에 포함됨", "MarkerService" in r3.stdout,
              "0/0 항목이 조용히 제외되면 FAIL이 PASS로 뒤집힌다")
        check("0/0 클래스가 있으면 FAIL → exit 1 (기존 게이트 동작 보존)",
              r3.returncode == 1, "exit={}".format(r3.returncode))
        check("0/0 클래스는 tautology로 오분류되지 않음",
              "MarkerService.noop" not in r3.stdout.split("TAUTOLOGY")[-1]
              if "TAUTOLOGY" in r3.stdout else True)

        if failed:
            print("\n--- 0/0 회귀 출력 ---")
            print(r3.stdout)

        if failed:
            print("\n--- 출력 ---")
            print(out)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    print("\n" + "=" * 72)
    print("  Results: {}/{} passed, {} failed".format(
        len(passed), len(passed) + len(failed), len(failed)))
    print("=" * 72)
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
