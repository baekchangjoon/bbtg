"""런타임 어댑터 레지스트리와 앱 단위 분류 (spec §4.1). ADAPTERS 는 클래스 목록이고 제자리에서 바뀐다(selftest 가 가짜를 끼운다)."""
from __future__ import annotations

from common_lib.runtime_adapters.boot import Boot3Adapter
from common_lib.runtime_adapters.plain import PlainJava17Adapter
from common_lib.runtime_adapters.spring import Spring6Adapter

ADAPTERS: list = [Boot3Adapter, Spring6Adapter, PlainJava17Adapter]


def register(adapter_cls):
    existing = by_id(adapter_cls.id)
    if existing is adapter_cls:
        return
    if existing is not None:
        raise ValueError("런타임 어댑터 id 중복: %s" % adapter_cls.id)
    ADAPTERS.append(adapter_cls)


def unregister(adapter_id: str):
    ADAPTERS[:] = [c for c in ADAPTERS if c.id != adapter_id]


def by_id(adapter_id: str):
    return next((c for c in ADAPTERS if c.id == adapter_id), None)


def by_runtime(runtime: str):
    return next((c for c in ADAPTERS if c.runtime == runtime), None)


def classify(project) -> dict:
    """최고 점수 어댑터 하나. 동점이 둘 이상이거나 근거가 없으면 runtime=None + reason=runtime_unknown:… (REQ-501d)."""
    scored = []
    for cls in ADAPTERS:
        ev = cls().matches(project)
        if ev is not None:
            scored.append((ev.score, cls, ev))
    cands = [{"adapter": c.id, "score": s} for s, c, _e in sorted(scored, key=lambda x: (-x[0], x[1].id))]
    if not scored:
        return {"runtime": None, "adapter": None, "score": 0, "reasons": [], "candidates": [], "reason": "runtime_unknown: no startup path (main) found"}
    top = max(s for s, _c, _e in scored)
    best = [(c, e) for s, c, e in scored if s == top]
    if len(best) > 1:
        return {"runtime": None, "adapter": None, "score": top, "reasons": [r for _c, e in best for r in e.reasons], "candidates": cands,
                "reason": "runtime_unknown: tie between %s" % ", ".join(sorted(c.id for c, _e in best))}
    cls, ev = best[0]
    return {"runtime": cls.runtime, "adapter": cls.id, "score": ev.score, "reasons": list(ev.reasons), "candidates": cands, "reason": None}
