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


# ─────────────────────────────────────────────
# 3. C1/C2/C3 — 미커버 3분류 + metric type 라벨 + 클래스 BRANCH 병기
# ─────────────────────────────────────────────

# petclinic 실측 재현: 클래스 INSTRUCTION 22.7%(40/176), BRANCH 0/6, METHOD 3/7(42.9%).
# "메서드 81.9%"가 INSTRUCTION 값인데 METHOD 카운터는 42.9%였던 order-service 오보와
# 같은 부류다 — metric type을 밝히지 않으면 숫자가 거짓말을 한다.
C_XML = """<?xml version="1.0" encoding="UTF-8"?>
<report name="Server Coverage">
  <package name="com/example/app">
    <class name="com/example/app/OwnerRestController" sourcefilename="OwnerRestController.java">
      <method name="createOwner" desc="()V" line="10">
        <counter type="INSTRUCTION" missed="10" covered="30"/>
        <counter type="BRANCH" missed="4" covered="2"/>
        <counter type="LINE" missed="3" covered="7"/>
        <counter type="METHOD" missed="0" covered="1"/>
      </method>
      <method name="getAllOwners" desc="()V" line="40">
        <counter type="INSTRUCTION" missed="18" covered="0"/>
        <counter type="LINE" missed="5" covered="0"/>
        <counter type="METHOD" missed="1" covered="0"/>
      </method>
      <counter type="INSTRUCTION" missed="136" covered="40"/>
      <counter type="BRANCH" missed="6" covered="0"/>
      <counter type="LINE" missed="30" covered="10"/>
      <counter type="METHOD" missed="4" covered="3"/>
    </class>
  </package>
</report>
"""

# 임계값은 넘기지만(90%) 미커버가 남아 있는 클래스 — 분류 게이트가 커버리지 판정과
# 독립적으로 동작하는지 보기 위한 픽스처.
C_PASSING_XML = """<?xml version="1.0" encoding="UTF-8"?>
<report name="Server Coverage">
  <package name="com/example/app">
    <class name="com/example/app/EnvelopeCryptoService" sourcefilename="EnvelopeCryptoService.java">
      <method name="decrypt" desc="()V" line="10">
        <counter type="INSTRUCTION" missed="10" covered="90"/>
        <counter type="BRANCH" missed="1" covered="9"/>
      </method>
      <counter type="INSTRUCTION" missed="10" covered="90"/>
      <counter type="BRANCH" missed="1" covered="9"/>
    </class>
  </package>
</report>
"""


def run_c_checks(root: Path):
    """C1(미커버 3분류) / C2(metric type 라벨) / C3(클래스 BRANCH 병기)."""
    report_dir = root / "c" / "target" / "site" / "server-coverage"
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "server-coverage.xml").write_text(C_XML, encoding="utf-8")

    # --- C2/C3: 함수 단위 ---
    entry = ac.parse_class_coverage(report_dir / "server-coverage.xml",
                                    ["OwnerRestController"], None)[0]
    summary = ac._metric_summary(entry)
    for metric in ("INSTRUCTION", "BRANCH", "LINE", "METHOD"):
        check(f"C2 보고용 요약에 {metric} 라벨 명시", metric in summary, summary)
    check("C2 INSTRUCTION 22.7% 표기", "40/176 (22.7%)" in summary, summary)
    check("C2 METHOD 카운터는 INSTRUCTION과 다른 값(42.9%)으로 병기",
          "3/7 (42.9%)" in summary, summary)
    check("C3 클래스 BRANCH 0/6 병기 (0/6을 '분기 없음'으로 뭉개지 않음)",
          "BRANCH 0/6 (0.0%)" in summary, summary)
    eq("C3 카운터가 아예 없을 때만 '해당 없음'", ac._ratio(0, 0), "해당 없음(카운터 없음)")
    eq("C3 0/6은 0.0%로 표기", ac._ratio(0, 6), "0/6 (0.0%)")

    # --- C2/C3: CLI 출력 ---
    r = subprocess.run(
        [sys.executable, str(CLI), "--classes", "OwnerRestController",
         "--report-dir", str(report_dir), "--uncovered"],
        capture_output=True, text=True, cwd=str(root), timeout=120)
    out = r.stdout + r.stderr
    check("C2/C3 보고용 요약 줄 출력", "보고용 요약" in out)
    check("C3 CLI 출력에도 클래스 BRANCH 0/6 병기", "BRANCH 0/6 (0.0%)" in out)
    check("C2 메서드 커버리지에 INSTRUCTION 라벨", "INSTRUCTION   30/40" in out
          or "INSTRUCTION 30/40" in out, out[-800:])
    # --- C1: 분류 슬롯 ---
    check("C1 미커버 3분류 슬롯 출력", "미커버 분류 슬롯" in out)
    for cat in ac.UNCOVERED_CATEGORIES:
        check(f"C1 분류 {cat} 안내", cat in out)
    check("C1 '도달 불가는 기본값이 아니다' 판정 기준 명시",
          "기본값이 아니다" in out)
    check("C1 채울 항목이 클래스#메서드 단위로 제시됨",
          "OwnerRestController#getAllOwners" in out)

    # --- C1: 분류 파일 검증 ---
    pass_dir = root / "cpass" / "target" / "site" / "server-coverage"
    pass_dir.mkdir(parents=True, exist_ok=True)
    (pass_dir / "server-coverage.xml").write_text(C_PASSING_XML, encoding="utf-8")

    def run_with(classification: str):
        cf = pass_dir.parent / "classification.txt"
        cf.write_text(classification, encoding="utf-8")
        return subprocess.run(
            [sys.executable, str(CLI), "--classes", "EnvelopeCryptoService",
             "--report-dir", str(pass_dir), "--classification", str(cf)],
            capture_output=True, text=True, cwd=str(root), timeout=120)

    baseline = subprocess.run(
        [sys.executable, str(CLI), "--classes", "EnvelopeCryptoService",
         "--report-dir", str(pass_dir)],
        capture_output=True, text=True, cwd=str(root), timeout=120)
    check("C1 분류 미지정이면 기존 게이트 그대로 (90% → exit 0)",
          baseline.returncode == 0, "exit={}".format(baseline.returncode))

    ok = run_with("EnvelopeCryptoService#decrypt = MISSING_TEST : "
                  "setup 대조군 행이 GCM 태그보다 짧아 복호화 500을 유도할 수 있다\n")
    check("C1 분류가 완결되면 exit 0 유지", ok.returncode == 0,
          "exit={} out={}".format(ok.returncode, ok.stdout[-400:]))
    check("C1 분류 통과 메시지", "모두 분류되었습니다" in ok.stdout)

    missing = run_with("# 아무것도 분류하지 않음\n")
    check("C1 미분류가 있으면 exit 1", missing.returncode == 1,
          "exit={}".format(missing.returncode))
    check("C1 미분류 클래스 지목", "EnvelopeCryptoService" in missing.stdout
          and "분류가 없다" in missing.stdout)

    unreachable = run_with("EnvelopeCryptoService#decrypt = UNREACHABLE : "
                           "블랙박스로는 도달할 수 없다고 판단했다\n")
    check("C1 전부 UNREACHABLE 이면 재확인 요구 + exit 1",
          unreachable.returncode == 1 and "도달 불가는 기본값이" in unreachable.stdout,
          unreachable.stdout[-400:])

    bad_format = run_with("EnvelopeCryptoService#decrypt = TODO_LATER : 나중에\n")
    check("C1 알 수 없는 분류 라벨 거부", bad_format.returncode == 1
          and "알 수 없는 분류" in bad_format.stdout, bad_format.stdout[-400:])

    no_rationale = run_with("EnvelopeCryptoService#decrypt = MISSING_TEST\n")
    check("C1 근거 없는 분류 거부", no_rationale.returncode == 1
          and "근거가 비었" in no_rationale.stdout, no_rationale.stdout[-400:])

    return {"C 기본": out}


def main() -> int:
    root = Path(tempfile.mkdtemp(prefix="bbtg-coverage-selftest-"))
    outputs = {}
    print("=" * 72)
    print("  assess-coverage 셀프테스트 (S9 산출범위 + E1/TAUTOLOGY + C1~C3 보고규칙)")
    print("=" * 72)
    try:
        run_s9_checks(root)
        outputs = run_cli_checks(root)
        outputs.update(run_c_checks(root))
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
