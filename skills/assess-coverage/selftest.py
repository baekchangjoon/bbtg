#!/usr/bin/env python3
"""assess-coverage 셀프테스트.

두 갈래의 회귀를 한 파일에서 고정한다.

1. S9 — 산출 범위 표기 + 클래스 전체 수치 병기 (함수 단위)
   `parse_class_coverage`가 메서드 필터 수치를 "대상 클래스" 커버리지로
   오표기하지 않도록, `scope`와 `class_*` 실측치를 항상 병기하는지 검증한다.
   dependency-map 메서드 필터 파싱(DAO 라벨 포함)도 함께 고정한다.

2. E1 / TAUTOLOGY — 판정 집합 보존 + 경고 출력 (CLI 단위)
   합성 JaCoCo XML으로 CLI를 실제 실행하여 (docs/design/mutation-score-gate.md AC-8):
     - 분기 0개 + INSTRUCTION 100% 메서드에 TAUTOLOGY 경고가 출력된다
     - 분기가 있는 메서드에 BRANCH 커버리지가 병기된다
     - 경고가 PASS/FAIL 판정과 종료 코드를 바꾸지 않는다 (기존 게이트 비파괴)
     - INSTRUCTION 0/0 클래스가 판정 집합에서 빠지지 않는다 (FAIL→PASS 뒤집힘 방지)

사용법:
    python3 skills/assess-coverage/selftest.py
"""
from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent
CLI = _SKILL_DIR / "cli.py"


def _load():
    spec = importlib.util.spec_from_file_location("ac_cli", CLI)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ac_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


ac = _load()

# (name, ok, detail)
_results: list[tuple[str, bool, str]] = []


def check(name, ok, detail=""):
    """불리언 조건 검증."""
    _results.append((name, bool(ok), detail))


def eq(name, actual, expected):
    """값 비교 검증 — 실패 시 actual/expected를 함께 남긴다."""
    ok = actual == expected
    _results.append((name, ok, "" if ok else f"actual={actual!r} expected={expected!r}"))


# ─────────────────────────────────────────────
# 1. S9 — 산출 범위 표기 + 클래스 전체 수치 병기
# ─────────────────────────────────────────────

S9_XML = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<report name="demo">
  <package name="com/example/order/service">
    <class name="com/example/order/service/OrderService" sourcefilename="OrderService.java">
      <method name="createOrder" desc="(...)V" line="20">
        <counter type="INSTRUCTION" missed="10" covered="135"/>
        <counter type="BRANCH" missed="7" covered="19"/>
      </method>
      <method name="cancelOrder" desc="(...)V" line="80">
        <counter type="INSTRUCTION" missed="60" covered="5"/>
        <counter type="BRANCH" missed="12" covered="0"/>
      </method>
      <counter type="INSTRUCTION" missed="70" covered="140"/>
      <counter type="BRANCH" missed="19" covered="19"/>
    </class>
  </package>
</report>
'''

# ─────────────────────────────────────────────
# 2. TAUTOLOGY 경고 픽스처
# ─────────────────────────────────────────────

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

# 0/0 카운터 회귀 픽스처 (E1):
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


def run_s9_checks(root: Path):
    """S9: parse_class_coverage / parse_dependency_tree 함수 단위 검증."""
    xml_path = root / "s9" / "server-coverage.xml"
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    xml_path.write_text(S9_XML, encoding="utf-8")

    # 메서드 필터 적용 시: 필터 수치와 클래스 전체 수치를 모두 반환해야 한다
    res = ac.parse_class_coverage(xml_path, ["OrderService"],
                                  {"OrderService": ["createOrder"]})[0]
    eq("S9 scope 라벨", res["scope"], "method-filtered")
    eq("S9 필터 INSTRUCTION", (res["covered"], res["total"]), (135, 145))
    eq("S9 필터 BRANCH", (res["branch_covered"], res["branch_total"]), (19, 26))
    eq("S9 클래스 전체 INSTRUCTION 병기",
       (res["class_covered"], res["class_total"]), (140, 210))
    eq("S9 클래스 전체 BRANCH 병기",
       (res["class_branch_covered"], res["class_branch_total"]), (19, 38))
    eq("S9 필터 수치 != 클래스 수치 (오표기 방지 근거)",
       res["covered"] == res["class_covered"], False)
    # TAUTOLOGY 경고는 필터 적용 시에도 all_methods를 필요로 한다
    eq("필터 적용 시에도 all_methods 보존",
       [m["name"] for m in res.get("all_methods", [])], ["createOrder"])

    # 필터 없이: 클래스 전체가 곧 판정 대상
    res_all = ac.parse_class_coverage(xml_path, ["OrderService"], None)[0]
    eq("S9 필터 미적용 scope", res_all["scope"], "class")
    eq("S9 필터 미적용 INSTRUCTION", (res_all["covered"], res_all["total"]), (140, 210))
    eq("S9 필터 미적용 BRANCH",
       (res_all["branch_covered"], res_all["branch_total"]), (19, 38))
    eq("필터 미적용 시 all_methods 보존",
       sorted(m["name"] for m in res_all.get("all_methods", [])),
       ["cancelOrder", "createOrder"])

    eq("S9 퍼센트 계산", round(ac._pct(135, 145), 1), 93.1)
    eq("S9 0 분모 방어", ac._pct(0, 0), 0.0)

    # dependency-map 메서드 필터 파싱: DAO 라벨(S1)도 인식해야 한다
    def _dep_md(body: str) -> dict:
        d = Path(tempfile.mkdtemp(dir=str(root)))
        f = d / "C.md"
        f.write_text("# C\n\n- 클래스: `com.example.C`\n\n## 의존성 트리\n\n"
                     "### create (POST /x)\n\n```\ncreate\n" + body + "```\n",
                     encoding="utf-8")
        return ac.parse_dependency_tree(f)

    eq("[DI] 서비스 메서드 수집",
       _dep_md("├── [DI] OrderService.createOrder\n").get("OrderService"), ["createOrder"])
    eq("[Repository] 라벨도 수집 (S1 계약)",
       _dep_md("├── [Repository] OwnerRepository.save\n").get("OwnerRepository"), ["save"])
    eq("[Mapper] 라벨도 수집",
       _dep_md("├── [Mapper] OrderMapper.insertOrder\n").get("OrderMapper"), ["insertOrder"])


def run_cli_checks(root: Path):
    """TAUTOLOGY 경고 + 0/0 판정 집합 보존 — CLI를 실제 실행해 검증."""
    report_dir = root / "target" / "site" / "server-coverage"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "server-coverage.xml").write_text(JACOCO_XML, encoding="utf-8")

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

    # 회귀 방지(E1): INSTRUCTION 0/0 항목이 판정 집합에서 빠지면 안 된다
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

    # S9 산출 범위 표기가 CLI 출력에도 남아 있어야 한다
    check("산출 범위 라벨 출력", "산출 범위" in out, "S9 산출 범위 헤더가 없음")

    return {"기본": out, "0/0 회귀": r3.stdout}


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="bbtg-coverage-selftest-"))
    outputs = {}
    print("=" * 72)
    print("  assess-coverage 셀프테스트 (S9 산출범위 + E1/TAUTOLOGY)")
    print("=" * 72)
    try:
        run_s9_checks(root)
        outputs = run_cli_checks(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    failed = [r for r in _results if not r[1]]
    for name, ok, detail in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok and detail:
            print(f"        {detail}")

    if failed:
        for label, text in outputs.items():
            print(f"\n--- {label} 출력 ---")
            print(text)

    print(f"\nassess-coverage selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
