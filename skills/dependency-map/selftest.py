#!/usr/bin/env python3
"""dependency-map 단위 셀프테스트 (S1: DAO 라벨 계약).

실행: python3 skills/dependency-map/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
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
