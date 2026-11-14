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


class _ProbeRunner(Exception):
    """interim_reason 의 가짜 runner 가 불렸다 = 어댑터가 resolve 를 구현했다 (실제 명령은 돌지 않는다)."""


def _probe_runner(*_args, **_kwargs):
    raise _ProbeRunner()


def interim_reason(adapter_cls, root, module, opts=None, resolve: bool = False) -> Optional[str]:
    """interim — removed by Task 17 / 19 / 20. 비 Boot 런타임의 classpath 경로를 어댑터가 아직 구현하지 않았으면(NotImplementedError) 닫힌 문구,
    구현됐으면 None. Maven 은 항상 None. Gradle 은 resolve(--resolve-classpath)일 때만 본다 — 정적 예측(resolve=False)은 이미 구현돼 있다.
    resolve 탐침은 실행하지 않는 가짜 runner 로 부른다: NotImplementedError → 사유, 그 밖(가짜 runner 호출·다른 오류) → None(실제 경로가 판단)."""
    if adapter_cls is None or adapter_cls.id == "maven" or (adapter_cls.id == "gradle" and not resolve):
        return None
    try:
        adapter_cls().runtime_classpath(Path(root), module, opts or BuildOptions(), resolve if adapter_cls.id == "gradle" else False, runner=_probe_runner)
    except NotImplementedError:
        if adapter_cls.id == "gradle":
            return reasons.reason(reasons.INTERIM_GRADLE_CLASSPATH)
        return reasons.reason(reasons.INTERIM_BUILD_NOT_IMPLEMENTED, adapter_cls.id)
    except Exception:                                        # noqa: BLE001 — 구현된 경로의 실제 오류는 그 경로가 보고한다
        return None
    return None
