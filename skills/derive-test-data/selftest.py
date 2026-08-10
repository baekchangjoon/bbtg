#!/usr/bin/env python3
"""derive-test-data 단위 셀프테스트 (S1: dependency-map 산출물 파싱 계약).

실행: python3 skills/derive-test-data/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("dtd_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dtd_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


dtd = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def _parse(md: str) -> dict:
    d = Path(tempfile.mkdtemp())
    f = d / "X.md"
    f.write_text(md, encoding="utf-8")
    return dtd._parse_dependency_tree(str(f))


HEADER = "# X\n\n## 의존성 트리\n\n### create (POST /x)\n\n```\ncreate\n"

# S1-a: 현재 계약 — DAO 라벨
info = _parse(HEADER + "├── [Repository] OwnerRepository.findByLastName\n```\n")
check("[Repository] 라벨 인식",
      [(r["class"], r["method"]) for r in info["repositories"]],
      [("OwnerRepository", "findByLastName")])

# S1-b: 구버전 산출물 호환 — DAO가 [DI]로 찍힌 경우도 인식해야 exit 1이 나지 않는다
info = _parse(HEADER + "├── [DI] OwnerRepository.findByLastName\n```\n")
check("[DI] + Repository 접미사 인식",
      [(r["class"], r["method"]) for r in info["repositories"]],
      [("OwnerRepository", "findByLastName")])

info = _parse(HEADER + "├── [Call] OrderMapper.insertOrder\n```\n")
check("[Call] + Mapper 접미사 인식",
      [(m["class"], m["method"]) for m in info["mappers"]],
      [("OrderMapper", "insertOrder")])

# 일반 서비스는 DAO로 오인하지 않는다
info = _parse(HEADER + "├── [DI] OrderService.createOrder\n```\n")
check("[DI] 서비스는 DAO 아님",
      (info["mappers"], info["repositories"]), ([], []))

# 라벨 오분류 보정: [Mapper] 라벨인데 클래스명이 Repository면 repositories로 이동
info = _parse(HEADER + "├── [Mapper] OwnerRepository.save\n```\n")
check("라벨 오분류 보정 (Mapper 라벨 + Repository 이름)",
      ([m["class"] for m in info["mappers"]], [r["class"] for r in info["repositories"]]),
      ([], ["OwnerRepository"]))

# 인터셉터 섹션과 의존성 트리 섹션을 구분해서 수집한다
md = ("# X\n\n## 인터셉터/필터 DB 의존성\n\n```\n"
      "[Interceptor] → AuthService.validateApiKey\n"
      "  └── [Repository] AuthRepository.findByApiKey\n```\n\n"
      + HEADER + "├── [Repository] OwnerRepository.save\n```\n")
info = _parse(md)
check("인터셉터 DAO는 별도 수집",
      [r["class"] for r in info["interceptor_repositories"]], ["AuthRepository"])
check("트리 DAO는 repositories에",
      [r["class"] for r in info["repositories"]], ["OwnerRepository"])

# 테이블 추출
info = _parse(HEADER + "├── [Repository] R.f\n│   └── [Table] ORDERS (ID, NAME)\n```\n")
check("[Table] 추출", info["tables"], ["ORDERS"])


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nderive-test-data selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
