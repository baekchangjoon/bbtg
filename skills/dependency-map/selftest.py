#!/usr/bin/env python3
"""dependency-map 단위 셀프테스트 (S1: DAO 라벨 계약).

실행: python3 skills/dependency-map/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent
sys.path.append(str(_SKILL_DIR.parent))


def _load():
    spec = importlib.util.spec_from_file_location("dm_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dm_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


dm = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


# S1: DAO가 컨트롤러/서비스에 직접 주입되면 [DI]가 아니라 DAO 라벨로 표기해야
# derive-test-data가 같은 계약으로 파싱할 수 있다.
check("Repository 접미사 → Repository", dm._di_call_label("OwnerRepository"), "Repository")
check("Mapper 접미사 → Mapper", dm._di_call_label("OrderMapper"), "Mapper")
check("Dao 접미사 → Dao", dm._di_call_label("UserDao"), "Dao")
check("DAO 접미사 → Dao", dm._di_call_label("UserDAO"), "Dao")
check("Service는 DI 유지", dm._di_call_label("OrderService"), "DI")
check("빈 문자열은 DI", dm._di_call_label(""), "DI")
check("None도 DI", dm._di_call_label(None), "DI")


# ---------------------------------------------------------------------------
# D9: import 문이 없는 같은 패키지 의존성도 FQN이 해석돼야 한다.
#     import만 보던 기존 구현은 컨트롤러·서비스가 한 패키지면 FQN을 못 만들어
#     Service/Mapper/SQL/테이블 트리가 통째로 비었다.
# ---------------------------------------------------------------------------
class _FakeClass:
    def __init__(self, package, imports):
        self.package = package
        self.imports = list(imports)


_d9_root = Path(tempfile.mkdtemp()) / "src" / "main" / "java"
(_d9_root / "com" / "example" / "app").mkdir(parents=True)
for _n in ("OrderService", "OrderMapper"):
    (_d9_root / "com" / "example" / "app" / f"{_n}.java").write_text(
        f"package com.example.app;\npublic class {_n} {{}}\n", encoding="utf-8")

same_pkg = _FakeClass("com.example.app", [])          # import 문이 하나도 없다
check("D9 import 없는 같은 패키지 Service 해석",
      dm.resolve_type_fqn("OrderService", same_pkg, _d9_root),
      "com.example.app.OrderService")
check("D9 import 없는 같은 패키지 Mapper 해석",
      dm.resolve_type_fqn("OrderMapper", same_pkg, _d9_root),
      "com.example.app.OrderMapper")

imported = _FakeClass("com.example.web", ["com.example.svc.OrderService"])
check("D9 import가 있으면 import를 우선",
      dm.resolve_type_fqn("OrderService", imported, _d9_root),
      "com.example.svc.OrderService")
check("D9 제네릭/배열 표기 정규화",
      dm.resolve_type_fqn("List<OrderService>", same_pkg, _d9_root), "")
check("D9 해석 불가 타입은 빈 문자열 (기존 계약 유지)",
      dm.resolve_type_fqn("UnknownType", same_pkg, _d9_root), "")
check("D9 빈 타입명 방어", dm.resolve_type_fqn("", same_pkg, _d9_root), "")


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\ndependency-map selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
