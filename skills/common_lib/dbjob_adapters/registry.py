"""어댑터 레지스트리와 버전 결정(spec §4.3, C4).

`ADAPTERS` 는 어댑터 **클래스** 목록이다(사용처가 `cls()` 로 인스턴스를 만든다). selftest 는 `register`/`unregister` 로
가짜 어댑터를 런타임 주입한다. 목록은 제자리에서 바뀐다(다른 모듈이 같은 객체를 참조).
"""
from __future__ import annotations

from typing import Optional

from common_lib.dbjob_adapters.base import in_range, version_tuple
from common_lib.dbjob_adapters.dbscheduler_v16 import DbSchedulerV16
from common_lib.dbjob_adapters.jobrunr_v9 import JobRunrV9

ADAPTERS: list = [JobRunrV9, DbSchedulerV16]


def register(adapter_cls):
    existing = by_id(adapter_cls.id)
    if existing is adapter_cls:
        return
    if existing is not None:
        raise ValueError("어댑터 id 중복: %s" % adapter_cls.id)
    ADAPTERS.append(adapter_cls)


def unregister(adapter_id: str):
    ADAPTERS[:] = [c for c in ADAPTERS if c.id != adapter_id]


def by_id(adapter_id: str):
    return next((c for c in ADAPTERS if c.id == adapter_id), None)


def for_lib(lib: str) -> list:
    return [c for c in ADAPTERS if c.lib == lib]


def _range_text(cls) -> str:
    return ">=%s,<%s" % cls.supported


def select(lib: str, version: Optional[str], boot_major: Optional[int], forced_id=None, startup=None) -> dict:
    """어댑터 선택. 반환 {adapter(id|None), generation_reasons, warnings, confirmed}.

    - version 은 호출자가 정한 값(프로브 실측이 있으면 그것, 없으면 빌드 값, 둘 다 없으면 None).
    - confirmed = 프로브(`startup.libs.<lib>.version`)가 그 버전을 실측했다.
    - 범위 밖이어도 `adapter` 는 채운다(강제 id 또는 그 lib 의 최신 어댑터) — 사유가 있으면 생성은 unsupported.
    - forced_id 가 등록되지 않았거나 lib 가 다르면 ValueError(호출자가 exit 2 로 바꾼다).
    """
    reasons, warnings = [], []
    probe = (((startup or {}).get("libs") or {}).get(lib)) or {}
    forced = None
    if forced_id is not None:
        forced = by_id(forced_id)
        if forced is None or forced.lib != lib:
            raise ValueError("등록되지 않은 --adapter %s=%s" % (lib, forced_id))
    cands = for_lib(lib)
    if not cands:
        return {"adapter": None, "generation_reasons": ["unsupported_version: %s 등록 어댑터 없음" % lib], "warnings": [], "confirmed": False}
    latest = max(cands, key=lambda c: version_tuple(c.supported[0]))
    confirmed = version is not None and probe.get("version") == version
    if version is None:
        chosen = forced or latest
        warnings.append("version_unknown: %s 버전 미확정 — %s 잠정 선택 (run-dbjob-tests --probe-startup 으로 확정)" % (lib, chosen.id))
    else:
        inrange = [c for c in cands if in_range(version, c.supported)]
        chosen = forced or (inrange[0] if inrange else latest)
        if in_range(version, chosen.supported):
            if version_tuple(version) not in {version_tuple(v) for v in chosen.verified}:
                warnings.append("adapter_unverified_minor: %s %s (검증 %s)" % (lib, version, ", ".join(chosen.verified)))
        else:
            reason = "unsupported_version: %s %s (지원 %s)" % (lib, version, _range_text(chosen))
            if forced is None:
                reasons.append(reason)
            elif probe.get("adapter") == forced.id and probe.get("nudge_ok") is True:
                warnings.append("forced_adapter: %s %s 은 %s 지원 범위(%s) 밖 — 같은 id 실측(nudge_ok) 통과로 허용" % (lib, version, forced.id, _range_text(forced)))
            else:
                reasons.append(reason + " — 강제 어댑터는 `run-dbjob-tests --probe-startup --adapter %s=%s` 실측 통과가 필요" % (lib, forced.id))
    if boot_major is not None and boot_major not in chosen.runtime_boot_majors:
        reasons.append("unsupported_version: spring-boot %d 런타임 미지원" % boot_major)
    return {"adapter": chosen.id, "generation_reasons": reasons, "warnings": warnings, "confirmed": bool(confirmed)}
