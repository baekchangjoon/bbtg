"""비 Boot 상주 진입점의 준비 신호 선택과 `.bbtg/forms-readiness.json` 설정 (spec §7.1, REQ-520b·c).

- `select(entry, project, facts)`는 우선순위 ①~⑤(`runtime_adapters.base.NONBOOT_READINESS_KINDS` 순서)에서 첫 번째 가능한 신호를 고른다.
  하나도 없으면 None — 호출자(탐지기)가 `forms.add_reason(entry, UNKNOWN_REASON)`을 붙인다.
- 설정 파일은 손상·알 수 없는 키·범위 밖 값을 조용히 무시하지 않고 `ReadinessConfigError`로 거부한다.
- 쓰기는 같은 디렉터리 임시 파일 → `os.replace`(원자). 실패하면 원본은 그대로이고 임시 파일은 지운다.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Optional

from common_lib.runtime_adapters.base import NONBOOT_READINESS_KINDS

SETTINGS = Path(".bbtg/forms-readiness.json")
VERSION = 1
ENTRY_KEYS = ("marker", "timeout_s", "fire_lead_s")
TIMEOUT_RANGE = (10, 600)
FIRE_LEAD_RANGE = (5, 300)
DEFAULT_TIMEOUT_S = 120
DEFAULT_FIRE_LEAD_S = 30
LITERAL_MIN_LEN = 8
UNKNOWN_REASON = "readiness_unknown: no readiness signal; set one with inspect-batch --readiness-marker <selector>=<literal>"


class ReadinessConfigError(ValueError):
    """`.bbtg/forms-readiness.json` 이 손상됐거나 스키마·범위를 벗어났다."""


def _empty() -> dict:
    return {"version": VERSION, "entries": {}}


def _check_int(selector: str, key: str, value, bounds: tuple) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int):
        raise ReadinessConfigError("%s.%s must be an integer (got %r)" % (selector, key, value))
    if not bounds[0] <= value <= bounds[1]:
        raise ReadinessConfigError("%s.%s out of range %d..%d (got %d)" % (selector, key, bounds[0], bounds[1], value))


def _check_marker(selector: str, value) -> None:
    if value is None:
        return
    if not isinstance(value, str) or not value.strip() or "\n" in value or "\r" in value:
        raise ReadinessConfigError("%s.marker must be a non-empty single-line string (got %r)" % (selector, value))


def validate(data) -> dict:
    """스키마 검사 — 통과하면 data 를 그대로 돌려준다."""
    if not isinstance(data, dict):
        raise ReadinessConfigError("top level must be an object")
    unknown = sorted(set(data) - {"version", "entries"})
    if unknown:
        raise ReadinessConfigError("unknown top-level keys: %s" % ", ".join(unknown))
    if data.get("version") != VERSION or isinstance(data.get("version"), bool):
        raise ReadinessConfigError("version must be %d (got %r)" % (VERSION, data.get("version")))
    entries = data.get("entries")
    if not isinstance(entries, dict):
        raise ReadinessConfigError("entries must be an object")
    for selector, item in entries.items():
        if not isinstance(selector, str) or not selector:
            raise ReadinessConfigError("entry selector must be a non-empty string")
        if not isinstance(item, dict):
            raise ReadinessConfigError("%s must be an object" % selector)
        bad = sorted(set(item) - set(ENTRY_KEYS))
        if bad:
            raise ReadinessConfigError("%s has unknown keys: %s" % (selector, ", ".join(bad)))
        _check_marker(selector, item.get("marker"))
        _check_int(selector, "timeout_s", item.get("timeout_s"), TIMEOUT_RANGE)
        _check_int(selector, "fire_lead_s", item.get("fire_lead_s"), FIRE_LEAD_RANGE)
    return data


def load(project) -> dict:
    """설정을 읽는다. 파일이 없으면 빈 설정, 손상·스키마 위반이면 ReadinessConfigError."""
    path = Path(project) / SETTINGS
    if not path.is_file():
        return _empty()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReadinessConfigError("%s: %s" % (SETTINGS, exc)) from exc
    return validate(data)


def _dump(data: dict) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def update(project, selector: str, *, marker=None, timeout_s=None, fire_lead_s=None) -> None:
    """선택자 항목에 주어진 값(None 이 아닌 것)만 병합하고 원자적으로 쓴다."""
    if not isinstance(selector, str) or not selector:
        raise ReadinessConfigError("selector must be a non-empty string")
    data = load(project)
    item = dict(data["entries"].get(selector) or {})
    for key in ENTRY_KEYS:
        item.setdefault(key, None)
    for key, value in (("marker", marker), ("timeout_s", timeout_s), ("fire_lead_s", fire_lead_s)):
        if value is not None:
            item[key] = value
    data["entries"][selector] = item
    validate(data)
    _atomic_write(Path(project) / SETTINGS, _dump(data))


def _atomic_write(path: Path, text: str) -> None:
    """같은 디렉터리 임시 파일 → os.replace. 실패하면 임시 파일을 지우고 원본은 그대로 둔다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".forms-readiness.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def snapshot(project) -> Optional[str]:
    """설정 파일 원문(없으면 None) — inspect 가 선택자 검증 실패 시 restore 로 되돌린다."""
    path = Path(project) / SETTINGS
    return path.read_text(encoding="utf-8") if path.is_file() else None


def restore(project, text: Optional[str]) -> None:
    path = Path(project) / SETTINGS
    if text is None:
        if path.is_file():
            path.unlink()
        return
    _atomic_write(path, text)


def literal_prefix(text) -> Optional[str]:
    """로그 리터럴을 포맷 자리표시자(`{}`·`%`) 앞까지 자르고, 8자 미만이면 None (spec §7.1 ⑤)."""
    if not isinstance(text, str):
        return None
    cut = len(text)
    for token in ("{}", "%"):
        pos = text.find(token)
        if pos != -1:
            cut = min(cut, pos)
    head = text[:cut]
    return head if len(head.strip()) >= LITERAL_MIN_LEN else None


def agent_signal(agent: dict) -> Optional[str]:
    """대상 발화 신호 한 줄의 부분 문자열 (spec §4.3). 대상 fire 사이트가 우선, 없으면 Quartz fire.
    4c: 대상 액션이 cron4j_fire·cronutils_fire 이면 그 액션 이름을 그대로 쓴다(Review Focus 1, Java ScheduledLauncher.agentSignal 과 같음)."""
    from common_lib.agent_plan import FIRE_ACTIONS     # agent_plan 은 readiness 를 import 하지 않지만 모듈 경계를 얇게 둔다
    for site in (agent or {}).get("sites") or []:
        if site.get("role") == "target" and site.get("action") in FIRE_ACTIONS:
            return "BBTG_AGENT applied site=%s action=%s" % (site["id"], site["action"])
    for group in (agent or {}).get("quartz") or []:
        if group.get("fire"):
            return "BBTG_AGENT quartz sched=%s action=fire keys=%s result=ok" % (group["sched"], ",".join(group["fire"]))
    return None


def _candidate(kind: str, entry: dict, facts: dict, item: dict):
    """(value, source) 또는 None."""
    if kind == "log_marker":
        return (item["marker"], str(SETTINGS)) if item.get("marker") else None
    if kind == "agent_marker":
        if not facts.get("agent"):
            return None
        signal = agent_signal(entry.get("agent") or {})
        if signal is None:
            raise ValueError("facts.agent is true but entry.agent has no target fire: %r" % (entry.get("agent"),))
        return signal, "agent"
    if kind == "listen_port":
        port = facts.get("listen_port")
        if isinstance(port, int) and not isinstance(port, bool) and 0 < port < 65536:
            return port, "main"
        return None
    if kind == "db_write":
        jdbc = facts.get("quartz_jdbc")
        if isinstance(jdbc, dict) and all(jdbc.get(k) for k in ("sched", "group", "name", "prefix")):
            return {k: jdbc[k] for k in ("sched", "group", "name", "prefix")}, "quartz_jdbc"
        return None
    if kind == "log_literal":
        literal = literal_prefix(facts.get("log_literal"))
        return (literal, "main") if literal else None
    raise ValueError("unknown readiness kind: %s" % kind)


def select(entry: dict, project, facts: dict) -> Optional[dict]:
    """batch-map `readiness` 또는 None (spec §7.1). 설정 파일이 손상되면 ReadinessConfigError."""
    item = (load(project)["entries"].get(entry.get("name")) or {})
    timeout_s = item.get("timeout_s") or DEFAULT_TIMEOUT_S
    fire_lead_s = item.get("fire_lead_s") or DEFAULT_FIRE_LEAD_S
    for kind in NONBOOT_READINESS_KINDS:
        found = _candidate(kind, entry, facts or {}, item)
        if found is not None:
            return {"kind": kind, "value": found[0], "source": found[1], "timeout_s": timeout_s, "fire_lead_s": fire_lead_s}
    return None
