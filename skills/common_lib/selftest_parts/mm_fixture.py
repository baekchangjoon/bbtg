# -*- coding: utf-8 -*-
"""멀티 모듈 fixture 스크래치 조립 (4d Task 18 selftest 공용) — `tests/variants/multimodule(-gradle)` 을 읽기만 한다.

`tests/variant_profile.materialize` 와 같은 순서(base 복사 → drop 삭제 → fixture 덮기)를 selftest 안에서 재현한다
(selftest 는 tests/ 의 하네스 모듈을 import 하지 않는다). 고정 산출물(frozen)은 덮지 않는다.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

_REPO = Path(__file__).resolve().parent.parent.parent.parent
VARIANTS = _REPO / "tests" / "variants"
_IGNORE = shutil.ignore_patterns("target", "build", ".bbtg", "bin", ".gradle", "variant.json")


def materialize(dest, gradle: bool = False) -> Path:
    """`dest` 에 multimodule(Maven) 또는 multimodule-gradle 사본을 만든다. `dest` 는 없어야 한다."""
    dest = Path(dest)
    shutil.copytree(VARIANTS / "multimodule", dest, ignore=_IGNORE)
    if gradle:
        gdir = VARIANTS / "multimodule-gradle"
        spec = json.loads((gdir / "variant.json").read_text(encoding="utf-8"))
        for rel in spec.get("drop") or []:
            target = dest / rel
            if target.is_file():
                target.unlink()
        shutil.copytree(gdir, dest, ignore=_IGNORE, dirs_exist_ok=True)
    return dest
