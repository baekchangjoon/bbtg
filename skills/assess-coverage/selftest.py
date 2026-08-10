#!/usr/bin/env python3
"""assess-coverage 단위 셀프테스트 (S9: 산출 범위 표기 + BRANCH 병기).

실행: python3 skills/assess-coverage/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("ac_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["ac_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


ac = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


XML = '''<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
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

_xml_path = Path(tempfile.mkdtemp()) / "server-coverage.xml"
_xml_path.write_text(XML, encoding="utf-8")

# --- 메서드 필터 적용 시: 필터 수치와 클래스 전체 수치를 모두 반환해야 한다 ---
res = ac.parse_class_coverage(_xml_path, ["OrderService"],
                              {"OrderService": ["createOrder"]})[0]
check("S9 scope 라벨", res["scope"], "method-filtered")
check("S9 필터 INSTRUCTION", (res["covered"], res["total"]), (135, 145))
check("S9 필터 BRANCH", (res["branch_covered"], res["branch_total"]), (19, 26))
check("S9 클래스 전체 INSTRUCTION 병기",
      (res["class_covered"], res["class_total"]), (140, 210))
check("S9 클래스 전체 BRANCH 병기",
      (res["class_branch_covered"], res["class_branch_total"]), (19, 38))
check("S9 필터 수치 != 클래스 수치 (오표기 방지 근거)",
      res["covered"] == res["class_covered"], False)

# --- 필터 없이: 클래스 전체가 곧 판정 대상 ---
res_all = ac.parse_class_coverage(_xml_path, ["OrderService"], None)[0]
check("S9 필터 미적용 scope", res_all["scope"], "class")
check("S9 필터 미적용 INSTRUCTION", (res_all["covered"], res_all["total"]), (140, 210))
check("S9 필터 미적용 BRANCH",
      (res_all["branch_covered"], res_all["branch_total"]), (19, 38))

check("S9 퍼센트 계산", round(ac._pct(135, 145), 1), 93.1)
check("S9 0 분모 방어", ac._pct(0, 0), 0.0)

# --- dependency-map 메서드 필터 파싱: DAO 라벨(S1)도 인식해야 한다 ---
def _dep_md(body: str) -> dict:
    d = Path(tempfile.mkdtemp())
    f = d / "C.md"
    f.write_text("# C\n\n- 클래스: `com.example.C`\n\n## 의존성 트리\n\n"
                 "### create (POST /x)\n\n```\ncreate\n" + body + "```\n", encoding="utf-8")
    return ac.parse_dependency_tree(f)


check("[DI] 서비스 메서드 수집",
      _dep_md("├── [DI] OrderService.createOrder\n").get("OrderService"), ["createOrder"])
check("[Repository] 라벨도 수집 (S1 계약)",
      _dep_md("├── [Repository] OwnerRepository.save\n").get("OwnerRepository"), ["save"])
check("[Mapper] 라벨도 수집",
      _dep_md("├── [Mapper] OrderMapper.insertOrder\n").get("OrderMapper"), ["insertOrder"])


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nassess-coverage selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
