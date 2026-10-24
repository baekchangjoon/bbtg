"""즉시 실행 agent 계획과 설정 직렬화 (spec §4.3·§4.4·§9.1, REQ-531d·533b·542a·552b).

입력 계약(탐지기 Task 8·9 가 batch-map 에 두는 필드):
- 대상 executor_task: `trigger.kind`(`<api>.hardcoded|externalized`), `task.site`(또는 최상위 `site`) = {class, method, line[, in_lambda]}.
  `hardcoded` 이면 대상 사이트를 `fire` 로 둔다.
- 대상 quartz_job: `trigger.kind == "quartz.ram"` 이고 대상 스케줄 재정의(`overrides[].role == "schedule"`)·`quartz.cron_property` 가
  없으면 하드코딩 → `quartz_fire`. `quartz.sched_name`(None 이면 계획하지 않음), `quartz.job_key`("group.name" 또는 {group, name}).
- 동거 작업(4a `cohabitants[]` + `via`): `via == "agent"` 인 것만 쓴다.
  - Executor·Timer 동거: `site` = {class, method, line[, in_lambda]}, 선택 `trigger_kind`(사이트 id 접두) 또는 `site_id` → `suppress`.
  - Quartz 동거: `quartz` = {sched_name, job_key} → 그 스케줄러의 `pause`.
반환 스키마(정본, ledger Ruling): {"sites": [{id, class, method, line, action, role, of?}], "quartz": [{sched, fire[], pause[]}]}.
`sites` 는 (class, line, method) 로 안정 정렬, `quartz` 는 처음 나타난 순서(대상 → 동거 입력 순서), 각 JobKey 목록은 중복 없이 입력 순서.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

KEY_RE = re.compile(r"[A-Za-z0-9._]+")                 # AgentConfig.KEY 와 같다 (selftest 가 Java 원문과 대조)
VALUE_RE = re.compile(r"[A-Za-z0-9._$#:,-]*")          # AgentConfig.VALUE
SITE_KEY_RE = re.compile(r"site\.([1-9][0-9]{0,5})\.(id|class|method|line|action|period_ms)")
QUARTZ_KEY_RE = re.compile(r"quartz\.([1-9][0-9]{0,5})\.(sched|fire|pause)")
SITE_FIELDS = ("id", "class", "method", "line", "action", "period_ms")
ACTIONS = ("fire", "suppress")
_NO_LINES_RE = re.compile(r"-g:none|<debug>\s*false\s*</debug>")


def _job_key(value) -> Optional[str]:
    if isinstance(value, dict):
        group, name = value.get("group"), value.get("name")
        return "%s.%s" % (group, name) if group and name else None
    return value if isinstance(value, str) and value else None


def site_id(prefix: str, site: dict) -> str:
    """spec §4.3 예시 형식 `<api>:<SimpleClass>#<method>:<line>`."""
    simple = str(site["class"]).rsplit(".", 1)[-1]
    return "%s:%s#%s:%s" % (prefix, simple, site["method"], site["line"])


def _api(trigger_kind) -> str:
    return str(trigger_kind or "executor").split(".", 1)[0] or "executor"


def _target_site(entry: dict) -> Optional[dict]:
    site = ((entry.get("task") or {}).get("site")) or entry.get("site")
    return site if isinstance(site, dict) and site.get("class") and site.get("method") and site.get("line") else None


def _schedule_overridden(entry: dict) -> bool:
    if ((entry.get("quartz") or {}).get("cron_property")):
        return True
    return any((o or {}).get("role") == "schedule" for o in entry.get("overrides") or [])


def _site_row(site: dict, sid: str, action: str, role: str, of: Optional[str] = None) -> dict:
    row = {"id": sid, "class": site["class"], "method": site["method"], "line": int(site["line"]), "action": action, "role": role}
    if of:
        row["of"] = of
    return row


def plan(entry: dict, cohabitants: list) -> Optional[dict]:
    """batch-map `agent` 또는 None(agent 불필요 — injection.mode none). spec §4.4 표."""
    sites, quartz = [], {}
    order = []

    def _quartz_slot(sched: str) -> dict:
        if sched not in quartz:
            quartz[sched] = {"sched": sched, "fire": [], "pause": []}
            order.append(sched)
        return quartz[sched]

    trigger_kind = str((entry.get("trigger") or {}).get("kind") or "")
    if entry.get("kind") == "executor_task" and trigger_kind.endswith(".hardcoded"):
        site = _target_site(entry)
        if site is None:
            raise ValueError("hardcoded executor_task without task.site: %r" % (entry.get("name"),))
        sites.append(_site_row(site, site.get("id") or site_id(_api(trigger_kind), site), "fire", "target"))
    elif entry.get("kind") == "quartz_job" and trigger_kind == "quartz.ram" and not _schedule_overridden(entry):
        qz = entry.get("quartz") or {}
        key = _job_key(qz.get("job_key"))
        if qz.get("sched_name") and key:
            slot = _quartz_slot(qz["sched_name"])
            if key not in slot["fire"]:
                slot["fire"].append(key)
    for cohabitant in cohabitants or []:
        if (cohabitant or {}).get("via") != "agent":
            continue
        name = cohabitant.get("name")
        site, qz = cohabitant.get("site"), cohabitant.get("quartz")
        if isinstance(site, dict) and site.get("class") and site.get("method") and site.get("line"):
            sid = cohabitant.get("site_id") or site.get("id") or site_id(_api(cohabitant.get("trigger_kind")), site)
            if sid not in {s["id"] for s in sites}:
                sites.append(_site_row(site, sid, "suppress", "cohabitant", name))
        elif isinstance(qz, dict) and qz.get("sched_name") and _job_key(qz.get("job_key")):
            slot = _quartz_slot(qz["sched_name"])
            key = _job_key(qz["job_key"])
            if key not in slot["pause"] and key not in slot["fire"]:
                slot["pause"].append(key)
        else:
            raise ValueError("cohabitant via agent without site or quartz: %r" % (name,))
    if not sites and not order:
        return None
    sites.sort(key=lambda s: (s["class"], s["line"], s["method"]))
    return {"sites": sites, "quartz": [quartz[s] for s in order]}


def fires_target(agent: Optional[dict]) -> bool:
    """readiness facts.agent — 대상이 agent 로 발화되는 경우만 True(pause·suppress 전용이면 False)."""
    if not agent:
        return False
    if any(s.get("role") == "target" and s.get("action") == "fire" for s in agent.get("sites") or []):
        return True
    return any(group.get("fire") for group in agent.get("quartz") or [])


def _build_text(project) -> str:
    root = Path(project)
    return "".join(p.read_text(encoding="utf-8", errors="replace") for p in (root / "pom.xml", root / "build.gradle", root / "build.gradle.kts")
                   if p.is_file())


def _agent_values(agent: dict) -> list:
    values = []
    for site in agent.get("sites") or []:
        values += [str(site.get(k, "")) for k in ("id", "class", "method", "line")]
    for group in agent.get("quartz") or []:
        values += [str(group.get("sched", ""))] + [str(k) for k in group.get("fire") or []] + [str(k) for k in group.get("pause") or []]
    return values


def reasons(entry: dict, project) -> list:
    """정적 미지원 사유(모두 `trigger_unavailable:`) — 호출자가 forms.add_reason 으로 붙인다 (spec §4.4)."""
    agent = entry.get("agent")
    if agent is None:
        agent = plan(entry, entry.get("cohabitants") or [])
    if not agent:
        return []
    out = []
    bad =[v for v in _agent_values(agent) if not VALUE_RE.fullmatch(v)]
    if bad:
        out.append("trigger_unavailable: agent config charset — value outside [A-Za-z0-9._$#:,-]: %s" % ", ".join(repr(v) for v in bad))
    bad_keys = [k for g in agent.get("quartz") or [] for k in list(g.get("fire") or []) + list(g.get("pause") or []) if not _is_group_name(k)]
    if bad_keys:                                                     # serialize 의 _check_job_keys 와 같은 규칙 — 지원 판정 entry 가 실행 시점 ValueError 로 깨지지 않게
        out.append("trigger_unavailable: agent config job key — not group.name (one '.' separator, no ','): %s" % ", ".join(repr(k) for k in bad_keys))
    frames, dups = set(), []
    for site in agent.get("sites") or []:                         # AgentConfig.parse 가 거부하는 중복 프레임 — 실행 시점 fail closed 전에 정적으로 막는다
        frame = "%s#%s:%s" % (site.get("class"), site.get("method"), site.get("line"))
        if frame in frames and frame not in dups:
            dups.append(frame)
        frames.add(frame)
    if dups:
        out.append("trigger_unavailable: agent config duplicate site — the agent identifies sites by (class, method, line): %s" % ", ".join(dups))
    if agent.get("sites") and _NO_LINES_RE.search(_build_text(project)):
        out.append("trigger_unavailable: agent needs class files with line numbers but the build compiles without them (-g:none or <debug>false</debug>)")
    lambda_sites = []
    target = _target_site(entry)
    if target is not None and target.get("in_lambda"):
        lambda_sites.append("%s#%s:%s" % (target["class"], target["method"], target["line"]))
    for cohabitant in entry.get("cohabitants") or []:
        site = (cohabitant or {}).get("site")
        if (cohabitant or {}).get("via") == "agent" and isinstance(site, dict) and site.get("in_lambda"):
            lambda_sites.append("%s#%s:%s" % (site.get("class"), site.get("method"), site.get("line")))
    if lambda_sites:
        out.append("trigger_unavailable: agent registration inside lambda or anonymous class body: %s" % ", ".join(lambda_sites))
    return out


def _check(key: str, value: str) -> str:
    if not KEY_RE.fullmatch(key):
        raise ValueError("agent config key outside [A-Za-z0-9._]+: %r" % key)
    if not VALUE_RE.fullmatch(value):
        raise ValueError("agent config value outside [A-Za-z0-9._$#:,-]*: %s=%r" % (key, value))
    return "%s=%s\n" % (key, value)


def _is_group_name(job_key) -> bool:
    if not isinstance(job_key, str):
        return False
    dot = job_key.find(".")
    return 0 < dot < len(job_key) - 1 and "," not in job_key


def _check_job_keys(key: str, keys) -> str:
    for job_key in keys:
        if not isinstance(job_key, str):
            raise ValueError("%s entries must be strings: %r" % (key, job_key))
        if not _is_group_name(job_key):
            raise ValueError("%s entries must be group.name (got %r)" % (key, job_key))
    return ",".join(keys)


def serialize(agent: dict, period_ms: Optional[int] = None, fire_sites: tuple = ()) -> str:
    """spec §4.3 properties — 키 순서 고정, 줄 끝 `\\n`. Java ScheduledLauncher 직렬화와 같은 바이트(Task 12)."""
    if period_ms is not None and (isinstance(period_ms, bool) or not isinstance(period_ms, int) or period_ms <= 0):
        raise ValueError("period_ms must be a positive integer (got %r)" % (period_ms,))
    sites = list((agent or {}).get("sites") or [])
    known = {s.get("id") for s in sites}
    missing = [sid for sid in fire_sites if sid not in known]
    if missing:
        raise ValueError("fire_sites not in agent sites: %s" % ", ".join(map(str, missing)))
    out = [_check("version", "1")]
    for n, site in enumerate(sites, 1):
        action = "fire" if site.get("id") in fire_sites else site.get("action")
        if action not in ACTIONS:
            raise ValueError("site.%d.action must be fire|suppress (got %r)" % (n, action))
        line = site.get("line")
        if isinstance(line, bool) or not isinstance(line, int) or line <= 0:
            raise ValueError("site.%d.line must be a positive integer (got %r)" % (n, line))
        values = {"id": site.get("id"), "class": site.get("class"), "method": site.get("method"), "line": str(line), "action": action,
                  "period_ms": str(period_ms) if period_ms is not None and action == "fire" else ""}
        for field in SITE_FIELDS:
            value = values[field]
            if field != "period_ms" and (not isinstance(value, str) or not value):
                raise ValueError("site.%d.%s is required" % (n, field))
            out.append(_check("site.%d.%s" % (n, field), value))
    for n, group in enumerate((agent or {}).get("quartz") or [], 1):
        sched = group.get("sched")
        if not isinstance(sched, str) or not sched:
            raise ValueError("quartz.%d.sched is required" % n)
        out.append(_check("quartz.%d.sched" % n, sched))
        out.append(_check("quartz.%d.fire" % n, _check_job_keys("quartz.%d.fire" % n, group.get("fire") or [])))
        out.append(_check("quartz.%d.pause" % n, _check_job_keys("quartz.%d.pause" % n, group.get("pause") or [])))
    return "".join(out)
