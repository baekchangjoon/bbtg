# -*- coding: utf-8 -*-
"""빌드 어댑터 레지스트리와 판정 (4d spec §3.1, D10). ADAPTERS 는 클래스 목록이고 제자리에서 바뀐다(selftest 가 가짜를 끼운다).

D10 우선순위: `--build`(override) → Gradle → Maven → Ant → Eclipse. Gradle·Maven 공존이면 `build_ambiguous` 경고 + Gradle.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from common_lib.build_adapters import reasons
from common_lib.build_adapters.ant import AntAdapter
from common_lib.build_adapters.base import BuildOptions
from common_lib.build_adapters.eclipse import EclipseAdapter
from common_lib.build_adapters.gradle import GradleAdapter
from common_lib.build_adapters.maven import MavenAdapter

ADAPTERS: list = [GradleAdapter, MavenAdapter, AntAdapter, EclipseAdapter]

AMBIGUOUS_GRADLE_MAVEN = "build_ambiguous: gradle and maven build files both present (gradle chosen)"


def register(adapter_cls):
    existing = by_id(adapter_cls.id)
    if existing is adapter_cls:
        return
    if existing is not None:
        raise ValueError("빌드 어댑터 id 중복: %s" % adapter_cls.id)
    ADAPTERS.append(adapter_cls)


def unregister(adapter_id: str):
    ADAPTERS[:] = [c for c in ADAPTERS if c.id != adapter_id]


def by_id(adapter_id: str):
    return next((c for c in ADAPTERS if c.id == adapter_id), None)


def classify(root: Path, override: Optional[str] = None, opts: Optional[BuildOptions] = None) -> dict:
    """{"build", "adapter", "evidence": {id: [reasons]}, "warnings", "reason"} — 빌드 파일이 없으면 reason = no build file."""
    root = Path(root)
    found = []
    evidence = {}
    for cls in ADAPTERS:
        ev = cls().detect(root, opts)
        if ev is not None:
            found.append(cls)
            evidence[cls.id] = list(ev.reasons)
    warnings = []
    if override:
        cls = by_id(override)
        if cls is None:
            raise ValueError("unknown build adapter: %s (known: %s)" % (override, ", ".join(c.id for c in ADAPTERS)))
        evidence[cls.id] = ["user_flag"] + evidence.get(cls.id, [])
        return {"build": cls.id, "adapter": cls, "evidence": evidence, "warnings": warnings, "reason": None}
    if not found:
        return {"build": None, "adapter": None, "evidence": evidence, "warnings": warnings,
                "reason": reasons.reason(reasons.NO_BUILD_FILE)}
    ids = {c.id for c in found}
    if {"gradle", "maven"} <= ids:
        warnings.append(AMBIGUOUS_GRADLE_MAVEN)
    cls = found[0]
    return {"build": cls.id, "adapter": cls, "evidence": evidence, "warnings": warnings, "reason": None}
