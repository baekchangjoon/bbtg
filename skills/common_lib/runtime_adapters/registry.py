"""런타임 어댑터 레지스트리와 앱 단위 분류 (spec §4.1). ADAPTERS 는 클래스 목록이고 제자리에서 바뀐다(selftest 가 가짜를 끼운다)."""
from __future__ import annotations

from common_lib.runtime_adapters import spring as _spring
from common_lib.runtime_adapters.boot import Boot2Adapter, Boot3Adapter
from common_lib.runtime_adapters.patterns import BOOT_RUN as _BOOT_RUN, NONBOOT_CTX_NEW as _NONBOOT_CTX   # 동점 판정 패턴 정본 (spec §3.5)
from common_lib.runtime_adapters.plain import PlainJavaAdapter
from common_lib.runtime_adapters.spring import Spring5Adapter, Spring6Adapter

ADAPTERS: list = [Boot3Adapter, Boot2Adapter, Spring6Adapter, Spring5Adapter, PlainJavaAdapter]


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


def _boot_priority(project, best):
    """F9 판정(spec §18 E-19): 어떤 main 이 Boot 기동(SpringApplication.run / new SpringApplication(Builder)(…))만 하면 앱은 boot 다.
    다른 비 Boot main(보조 도구 등)은 동점 사유가 아니라 runtime_evidence.reasons 의 경고로 남긴다. Boot 기동 main 이 같은 본문에서
    비 Boot 컨텍스트도 만들면(분기) 정적으로 정할 수 없으므로 우선하지 않는다 → 기존 동점 규칙(runtime_unknown:)."""
    found = next(((c, e) for c, e in best if c.runtime == "boot"), None)   # Boot3·Boot2 중 관문을 통과한 하나 (§7.1)
    if found is None:
        return None
    boot_cls, boot = found
    boot_mains = [m for m in project.mains if _BOOT_RUN.search(m.body)]
    if not boot_mains or any(_NONBOOT_CTX.search(m.body) for m in boot_mains):
        return None
    aux = [m.fqn for m in project.mains if not _BOOT_RUN.search(m.body)]
    return boot_cls, list(boot.reasons) + ["warning: auxiliary non-Boot main %s ignored for runtime (Boot main %s wins)" % (fqn, boot_mains[0].fqn) for fqn in aux]


def classify(project) -> dict:
    """최고 점수 어댑터 하나. 동점이 둘 이상이거나 근거가 없으면 runtime=None + reason=runtime_unknown:… (REQ-501d)."""
    scored = []
    for cls in ADAPTERS:
        ev = cls().matches(project)
        if ev is not None:
            scored.append((ev.score, cls, ev))
    cands = [{"adapter": c.id, "score": s} for s, c, _e in sorted(scored, key=lambda x: (-x[0], x[1].id))]
    if not scored:
        if (any(_NONBOOT_CTX.search(m.body) for m in project.mains)
                or (_spring.xml_job_ids(project) and _spring._has(project, "spring-batch-core"))):   # 비 Boot 컨텍스트 증거는 있는데 Spring 5·6 어느 쪽도 고를 수 없다
            return {"runtime": None, "adapter": None, "score": 0, "reasons": [], "candidates": [], "reason": _spring.LAST_REASON}
        return {"runtime": None, "adapter": None, "score": 0, "reasons": [], "candidates": [], "reason": "runtime_unknown: no startup path (main) found"}
    top = max(s for s, _c, _e in scored)
    best = [(c, e) for s, c, e in scored if s == top]
    if len(best) > 1:
        picked = _boot_priority(project, best)
        if picked is not None:
            boot_cls, reasons = picked
            score = next(e.score for c, e in best if c is boot_cls)
            return {"runtime": boot_cls.runtime, "adapter": boot_cls.id, "score": score, "reasons": reasons, "candidates": cands, "reason": None}
        return {"runtime": None, "adapter": None, "score": top, "reasons": [r for _c, e in best for r in e.reasons], "candidates": cands,
                "reason": "runtime_unknown: tie between %s" % ", ".join(sorted(c.id for c, _e in best))}
    cls, ev = best[0]
    return {"runtime": cls.runtime, "adapter": cls.id, "score": ev.score, "reasons": list(ev.reasons), "candidates": cands, "reason": None}
