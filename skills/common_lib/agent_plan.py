"""즉시 실행 agent 계획과 설정 직렬화 (4b spec §4.3·§4.4·§9.1, 4c spec §5.2~§5.4·§7.3, REQ-531d·533b·534b·537a·542a·552b·516f).

입력 계약(탐지기 Task 8·9 가 batch-map 에 두는 필드):
- 대상 executor_task: `trigger.kind`(`<api>.hardcoded|externalized`), `task.site`(또는 최상위 `site`) = {class, method, line[, in_lambda]}.
  `hardcoded` 이면 대상 사이트를 `fire` 로 둔다.
- 대상 quartz_job: `trigger.kind == "quartz.ram"` 이고 대상 스케줄 재정의(`overrides[].role == "schedule"`)·`quartz.cron_property` 가
  없으면 하드코딩 → `quartz_fire`. `quartz.sched_name`(None 이면 계획하지 않음), `quartz.job_key`("group.name" 또는 {group, name}).
- 대상 cron_main(4c F9): `trigger.kind == "cronutils.hardcoded"|"cron4j.hardcoded"` → `job.site` = {class, method, line[, in_lambda]} 와
  `cron.expr` 로 `<lib>_fire` 사이트. `trigger.kind == "clock.hardcoded"` → `clock` = {target, compare, zone, scope[], loop_sleep_ms} 로
  `clock` 블록(`lead_ms` = clock_lead_ms(readiness.fire_lead_s×1000 또는 30000, loop_sleep_ms, target, compare), 못 정하면 None).
- 동거 작업(4a `cohabitants[]` + `via`): `via == "agent"` 인 것만 쓴다.
  - Executor·Timer 동거: `site` = {class, method, line[, in_lambda]}, 선택 `trigger_kind`(사이트 id 접두) 또는 `site_id` → `suppress`.
  - cron 라이브러리 동거(`scheduler ∈ {cron-utils, cron4j}`): `site` + `expr`(또는 `cron.expr`) → `<lib>_suppress`(expr 필수).
  - Quartz 동거: `quartz` = {sched_name, job_key} → 그 스케줄러의 `pause`.
반환 스키마(정본, ledger Ruling): {"sites": [{id, class, method, line, action, role, of?, expr?}], "quartz": [{sched, fire[], pause[]}]}
+ cron_main 엔트리에 한해 "clock": {scope[], target, zone, lead_ms} | None (4b 엔트리는 clock 키를 만들지 않는다 — 골든 불변).
`sites` 는 (class, line, method, expr) 로 안정 정렬, `quartz` 는 처음 나타난 순서(대상 → 동거 입력 순서), 각 JobKey 목록은 중복 없이 입력 순서.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Optional
import zipfile

KEY_RE = re.compile(r"[A-Za-z0-9._]+")                 # AgentConfig.KEY 와 같다 (selftest 가 Java 원문과 대조)
VALUE_RE = re.compile(r"[A-Za-z0-9._$#:,-]*")          # AgentConfig.VALUE
ID_RE = re.compile(r"[A-Za-z0-9._$#:,@-]{1,200}")      # site.N.id 만 — cronutils 식 판별자 `@<8hex>` (Ruling PF-2)
EXPR_RE = re.compile(r"[0-9A-Za-z*/,?#\- ]{1,120}")    # site.N.expr 만 (4c spec §5.3)
CLOCK_TARGET_RE = re.compile(r"([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?")
CLOCK_ZONE_RE = re.compile(r"[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*")
SITE_KEY_RE = re.compile(r"site\.([1-9][0-9]{0,5})\.(id|class|method|line|action|expr|period_ms)")
QUARTZ_KEY_RE = re.compile(r"quartz\.([1-9][0-9]{0,5})\.(sched|fire|pause)")
CLOCK_KEY_RE = re.compile(r"clock\.(scope|target|zone|lead_ms)")
SITE_FIELDS = ("id", "class", "method", "line", "action", "expr", "period_ms")
CLOCK_FIELDS = ("scope", "target", "zone", "lead_ms")
ACTIONS = ("fire", "suppress", "cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress")
FIRE_ACTIONS = ("fire", "cron4j_fire", "cronutils_fire")
CRON_ACTIONS = ("cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress")
_FIRE_OF = {"fire": "fire", "suppress": "fire", "cron4j_fire": "cron4j_fire", "cron4j_suppress": "cron4j_fire",
            "cronutils_fire": "cronutils_fire", "cronutils_suppress": "cronutils_fire"}
# clock.scope 금지 접두 — JDK·agent 자신·cron 라이브러리 클래스는 변환하지 않는다 (4c spec §5.3)
SCOPE_FORBIDDEN = ("java.", "javax.", "jdk.", "sun.", "io.bbtg.", "com.cronutils.", "it.sauronsoftware.")
# 지원 버전(실측한 버전만, spec §5.4·R-2 — Task 0 에서 9.2.0 확보 성공). 판정 함수는 아래 cron_lib_versions·declared_cron_lib_versions.
CRON_LIB_VERSIONS = {"cron4j": ("2.2.5",), "cron-utils": ("9.2.0", "9.2.1")}
CRON_LIB_COORDS = {"cron4j": ("it.sauronsoftware.cron4j", "cron4j"), "cron-utils": ("com.cronutils", "cron-utils")}
CRONUTILS_FIRE_LEAD_MS = 2000                          # R-3: cronutils_fire 첫 ttn/nextExecution 반환 지연 (Java 상수 대조는 Task 9)
CLOCK_BASE_LEAD_MS = 30000                             # R-4: readiness.DEFAULT_FIRE_LEAD_S × 1000 (selftest 가 같음을 단언)
READY_MARGIN_MS = 5000                                 # ScheduledLauncher.READY_MARGIN_S × 1000 (selftest 원문 대조) — 준비와 fireAt 사이 최소 여유
_LIB_PREFIX = {"cron-utils": "cronutils", "cron4j": "cron4j"}       # scheduler → 사이트 id·액션 접두
_NO_LINES_RE = re.compile(r"-g:none|<debug>\s*false\s*</debug>")
_MIDNIGHT_REASON = "trigger_unavailable: clock target too close to midnight for poll interval"


def _job_key(value) -> Optional[str]:
    if isinstance(value, dict):
        group, name = value.get("group"), value.get("name")
        return "%s.%s" % (group, name) if group and name else None
    return value if isinstance(value, str) and value else None


def site_id(prefix: str, site: dict) -> str:
    """spec §4.3 예시 형식 `<api>:<SimpleClass>#<method>:<line>`."""
    simple = str(site["class"]).rsplit(".", 1)[-1]
    return "%s:%s#%s:%s" % (prefix, simple, site["method"], site["line"])


def normalize_expr(expr: str) -> str:
    """식 원문 공백 정규화(앞뒤 제거 + 연속 공백류 → 공백 하나, spec §5.1) — cronutils 식별·중복 판정의 기준."""
    return " ".join(str(expr).split())


def cronutils_site_id(site: dict, expr: str) -> str:
    """`cronutils:<Simple>#<method>:<line>@<sha1(공백 정규화 expr) 앞 8 hex>` (S-I3) — 같은 줄 공용 헬퍼의 식 둘을 구분한다."""
    digest = hashlib.sha1(normalize_expr(expr).encode("utf-8")).hexdigest()[:8]
    return "%s@%s" % (site_id("cronutils", site), digest)


def _api(trigger_kind) -> str:
    return str(trigger_kind or "executor").split(".", 1)[0] or "executor"


def _valid_site(site) -> bool:
    return isinstance(site, dict) and bool(site.get("class") and site.get("method") and site.get("line"))


def _target_site(entry: dict) -> Optional[dict]:
    if entry.get("kind") == "cron_main":
        site = (entry.get("job") or {}).get("site")
    else:
        site = ((entry.get("task") or {}).get("site")) or entry.get("site")
    return site if _valid_site(site) else None


def _schedule_overridden(entry: dict) -> bool:
    if ((entry.get("quartz") or {}).get("cron_property")):
        return True
    return any((o or {}).get("role") == "schedule" for o in entry.get("overrides") or [])


def _site_row(site: dict, sid: str, action: str, role: str, of: Optional[str] = None, expr: Optional[str] = None) -> dict:
    row = {"id": sid, "class": site["class"], "method": site["method"], "line": int(site["line"]), "action": action, "role": role}
    if of:
        row["of"] = of
    if expr is not None:
        row["expr"] = expr
    return row


def _cron_site_row(lib: str, site: dict, expr, action_kind: str, role: str, of: Optional[str] = None, sid: Optional[str] = None) -> dict:
    prefix = _LIB_PREFIX[lib]
    if not isinstance(expr, str) or not expr.strip():
        raise ValueError("%s site without expr: %r" % (lib, of or site))
    if prefix == "cronutils":
        sid = cronutils_site_id(site, expr)          # 탐지기가 준 id 는 쓰지 않는다 — S-I3 판별자 `@<8hex>` 를 항상 보장 (Task 5 fix #7)
    elif sid is None:
        sid = site_id(prefix, site)
    return _site_row(site, sid, "%s_%s" % (prefix, action_kind), role, of, expr)


def _cohab_expr(cohabitant: dict):
    expr = cohabitant.get("expr")
    if expr is None:
        expr = (cohabitant.get("cron") or {}).get("expr")
    return expr


def ms_since_midnight(target: str) -> int:
    """`HH:mm` 또는 `HH:mm:ss` → 하루 중 경과 ms. 형식 밖이면 ValueError."""
    if not isinstance(target, str) or not CLOCK_TARGET_RE.fullmatch(target):
        raise ValueError("clock target must be HH:mm or HH:mm:ss (got %r)" % (target,))
    parts = [int(p) for p in target.split(":")] + [0]
    return ((parts[0] * 60 + parts[1]) * 60 + parts[2]) * 1000


def clock_lead_ms(base_lead_ms: int, loop_sleep_ms: int, target: str, compare: str) -> tuple:
    """spec §7.3 lead_eff → (lead_ms, None) 또는 (None, trigger_unavailable 사유).

    lead_eff = max(base, loop_sleep_ms + 1000). compare ∈ {window, after}(LocalTime 비교)이면 T − lead_eff 가 전날로 넘어가지 않게
    lead_eff = min(lead_eff, ms_since_midnight(T) − 1000)이고, 그 값이 loop_sleep_ms + 1000 보다 작거나 보정으로 줄어 READY_MARGIN_MS + 2000 보다
    작으면 자정 경계 사유."""
    for name, value in (("base_lead_ms", base_lead_ms), ("loop_sleep_ms", loop_sleep_ms)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("%s must be a non-negative integer (got %r)" % (name, value))
    floor = loop_sleep_ms + 1000
    lead = max(base_lead_ms, floor)
    if compare in ("window", "after"):
        clamped = min(lead, ms_since_midnight(target) - 1000)
        # 자정 보정으로 줄면 launcher 의 "ready too close"(준비 + READY_MARGIN 이 fireAt 뒤)를 --fire-lead 로 피할 수 없다 → 같은 자정 사유로 미리 (final review #6)
        if clamped < floor or (clamped < lead and clamped < READY_MARGIN_MS + 2000):
            return None, _MIDNIGHT_REASON
        lead = clamped
    return lead, None


_OFFSET_ZONE_RE = re.compile(r"(UTC|GMT|UT)?([+-])([0-9]{1,2}|[0-9]{4}|[0-9]{6})")    # Java ZoneOffset.of 의 +h·+hh·+hhmm·+hhmmss


def resolve_zone(zone: str) -> tzinfo:
    """Java `ZoneId.of` 가 받는 형식 중 CLOCK_ZONE_RE 안의 것 — 지역 id(`Asia/Seoul`), `UTC`·`GMT`·`Z`, 접두 오프셋(`UTC+9`·`GMT-0530`·`+09`).
    해석할 수 없으면 ValueError."""
    if not isinstance(zone, str) or not CLOCK_ZONE_RE.fullmatch(zone):
        raise ValueError("clock zone outside %s: %r" % (CLOCK_ZONE_RE.pattern, zone))
    if zone in ("Z", "UTC", "GMT", "UT"):
        return timezone.utc
    m = _OFFSET_ZONE_RE.fullmatch(zone)
    if m:
        digits = m.group(3)
        hours = int(digits[:2] if len(digits) > 2 else digits)
        minutes, seconds = int(digits[2:4] or 0), int(digits[4:6] or 0)
        if hours > 18 or minutes > 59 or seconds > 59:
            raise ValueError("clock zone offset out of range: %r" % zone)
        delta = timedelta(hours=hours, minutes=minutes, seconds=seconds)
        return timezone(-delta if m.group(2) == "-" else delta)
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(zone)
    except Exception as exc:                      # ZoneInfoNotFoundError·ValueError — 표현 불가로 통일
        raise ValueError("clock zone not resolvable: %r (%s)" % (zone, exc))


def clock_offset_ms(target: str, zone: str, lead_ms: int, now_ms: int) -> tuple:
    """(offset_ms, fire_real_ms, target_iso) — spec §7.3. T = zone 기준 (now + lead_ms) 이상에서 처음 도래하는 target,
    offset = T − lead_ms − now, fire_real = now + lead_ms, target_iso = T 의 UTC Instant 문자열(`…T02:00:00Z`).
    Java Installer(Task 10)와 `clock_parity_cases.txt` 로 대조한다(DST 없는 존 기준)."""
    if isinstance(lead_ms, bool) or not isinstance(lead_ms, int) or lead_ms <= 0:
        raise ValueError("lead_ms must be a positive integer (got %r)" % (lead_ms,))
    of_day = ms_since_midnight(target)
    tz = resolve_zone(zone)
    base_ms = now_ms + lead_ms
    local = datetime.fromtimestamp(base_ms / 1000.0, tz=timezone.utc).astimezone(tz)
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    for shift in range(0, 3):
        candidate = (day + timedelta(days=shift)).replace(tzinfo=None)
        candidate = (candidate + timedelta(milliseconds=of_day)).replace(tzinfo=tz)
        t_ms = int(round(candidate.astimezone(timezone.utc).timestamp() * 1000))
        if t_ms >= base_ms:
            iso = datetime.fromtimestamp(t_ms // 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return t_ms - lead_ms - now_ms, base_ms, iso
    raise ValueError("no next occurrence of %s in %s" % (target, zone))   # 도달 불가(방어)


def _clock_block(entry: dict) -> dict:
    clock = entry.get("clock") or {}
    base = (entry.get("readiness") or {}).get("fire_lead_s")
    base_ms = base * 1000 if isinstance(base, int) and not isinstance(base, bool) else CLOCK_BASE_LEAD_MS
    lead = None
    try:
        lead, _reason = clock_lead_ms(base_ms, clock.get("loop_sleep_ms"), clock.get("target"), clock.get("compare"))
    except ValueError:
        lead = None                               # loop_sleep_ms unknown·target 형식 밖 → reasons/탐지기가 사유를 단다
    scope = clock.get("scope")
    zone = clock.get("zone")
    # list 가 아닌 scope(문자열 등)는 쪼개지 않고 그대로 넘겨 _scope_problems 가 사유를 단다(fail closed, fix #2).
    # zone 이 없으면 앱이 ZoneId 리터럴을 쓰지 않은 것 → 컨테이너 TZ UTC (spec §5.3·§6.3, fix #6 Ruling)
    return {"scope": list(scope) if isinstance(scope, list) else scope, "target": clock.get("target"),
            "zone": "UTC" if zone is None else zone, "lead_ms": lead}


def _collect(entry: dict, cohabitants: list) -> tuple:
    """(사이트 원본 목록 — 중복 제거 전, quartz dict, quartz 순서, clock 블록 | None)."""
    sites, quartz, order, clock = [], {}, [], None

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
    elif entry.get("kind") == "cron_main" and trigger_kind in ("cronutils.hardcoded", "cron4j.hardcoded"):
        site = _target_site(entry)
        if site is None:
            raise ValueError("hardcoded cron_main without job.site: %r" % (entry.get("name"),))
        lib = "cron-utils" if trigger_kind.startswith("cronutils.") else "cron4j"
        sites.append(_cron_site_row(lib, site, (entry.get("cron") or {}).get("expr"), "fire", "target", sid=site.get("id")))
    elif entry.get("kind") == "cron_main" and trigger_kind == "clock.hardcoded":
        clock = _clock_block(entry)
    for cohabitant in cohabitants or []:
        if (cohabitant or {}).get("via") != "agent":
            continue
        name = cohabitant.get("name")
        site, qz = cohabitant.get("site"), cohabitant.get("quartz")
        if _valid_site(site) and cohabitant.get("scheduler") in _LIB_PREFIX:
            sites.append(_cron_site_row(cohabitant["scheduler"], site, _cohab_expr(cohabitant), "suppress", "cohabitant", name,
                                        sid=cohabitant.get("site_id") or site.get("id")))
        elif _valid_site(site):
            sid = cohabitant.get("site_id") or site.get("id") or site_id(_api(cohabitant.get("trigger_kind")), site)
            sites.append(_site_row(site, sid, "suppress", "cohabitant", name))
        elif isinstance(qz, dict) and qz.get("sched_name") and _job_key(qz.get("job_key")):
            slot = _quartz_slot(qz["sched_name"])
            key = _job_key(qz["job_key"])
            if key not in slot["pause"] and key not in slot["fire"]:
                slot["pause"].append(key)
        else:
            raise ValueError("cohabitant via agent without site or quartz: %r" % (name,))
    return sites, quartz, order, clock


def plan(entry: dict, cohabitants: list) -> Optional[dict]:
    """batch-map `agent` 또는 None(agent 불필요 — injection.mode none). 4b spec §4.4 표 + 4c spec §5.2."""
    raw, quartz, order, clock = _collect(entry, cohabitants)
    sites, seen = [], set()
    for row in raw:                                    # 사이트 중복 제거는 id 기준(대상 먼저) — 같은 id 의 모호성은 reasons 가 원본으로 판정
        if row["id"] not in seen:
            seen.add(row["id"])
            sites.append(row)
    if not sites and not order and clock is None:
        return None
    sites.sort(key=lambda s: (s["class"], s["line"], s["method"], s.get("expr") or ""))
    out = {"sites": sites, "quartz": [quartz[s] for s in order]}
    if entry.get("kind") == "cron_main":
        out["clock"] = clock
    return out


def fires_target(agent: Optional[dict]) -> bool:
    """readiness facts.agent — 대상이 agent 로 발화되는 경우만 True(pause·suppress 전용·clock 전용이면 False, 4c spec §5.2)."""
    if not agent:
        return False
    if any(s.get("role") == "target" and s.get("action") in FIRE_ACTIONS for s in agent.get("sites") or []):
        return True
    return any(group.get("fire") for group in agent.get("quartz") or [])


def _build_text(project) -> str:
    root = Path(project)
    return "".join(p.read_text(encoding="utf-8", errors="replace") for p in (root / "pom.xml", root / "build.gradle", root / "build.gradle.kts")
                   if p.is_file())


def _agent_values(agent: dict) -> list:
    """(값, 정규식) — 키별 문자 집합 (4c spec §5.3). clock.zone·clock.scope 는 reasons 가 따로 본다."""
    values = []
    for site in agent.get("sites") or []:
        values.append((str(site.get("id", "")), ID_RE))
        values += [(str(site.get(k, "")), VALUE_RE) for k in ("class", "method", "line")]
        if site.get("action") in CRON_ACTIONS or "expr" in site:
            values.append((str(site.get("expr", "")), EXPR_RE))
    for group in agent.get("quartz") or []:
        values += [(str(group.get("sched", "")), VALUE_RE)] + [(str(k), VALUE_RE) for k in list(group.get("fire") or []) + list(group.get("pause") or [])]
    clock = agent.get("clock")
    if clock:
        values.append((str(clock.get("target", "")), CLOCK_TARGET_RE))
    return values


_LABELS = {VALUE_RE.pattern: "[A-Za-z0-9._$#:,-]", EXPR_RE.pattern: EXPR_RE.pattern + " without leading/trailing whitespace"}


def value_ok(pattern, value) -> bool:
    """키별 값 규칙. expr 는 EXPR_RE + 앞뒤 공백 없음(Java Properties.load 가 앞 공백을 잘라 다른 값이 되므로 — fix #3 Ruling, Task 9·11 같은 규칙)."""
    if not isinstance(value, str) or not pattern.fullmatch(value):
        return False
    return pattern is not EXPR_RE or value == value.strip()


def _scope_forbidden(prefix: str) -> bool:
    """금지 접두로 시작하거나, 금지 접두를 덮는 더 넓은 접두(`com`·`it`·`java`·`j`)면 True (fix #4 Ruling)."""
    return prefix.startswith(SCOPE_FORBIDDEN) or any(f.startswith(prefix) for f in SCOPE_FORBIDDEN)


def _scope_problems(scope) -> list:
    """clock.scope 항목 중 VALUE_RE 밖·빈 값·',' 포함·금지(또는 금지를 덮는) 접두인 것. list 가 아니면 그 값 자체가 문제."""
    if not isinstance(scope, list) or not scope:
        return [repr(scope)]
    return [repr(s) for s in scope
            if not isinstance(s, str) or not s or "," in s or not VALUE_RE.fullmatch(s) or _scope_forbidden(s)]


def _site_dup_key(site: dict) -> tuple:
    frame = "%s#%s:%s" % (site.get("class"), site.get("method"), site.get("line"))
    if str(site.get("action") or "").startswith("cronutils_"):
        return "cronutils", frame, normalize_expr(site.get("expr") or "")
    return "frame", frame, None


def _duplicate_reasons(sites: list) -> list:
    """AgentConfig.parse 가 거부하는 중복 — fire·suppress·cron4j_* 는 (class, method, line), cronutils_* 는 (class, method, line, expr)."""
    seen, frame_dups, ambiguous = set(), [], []
    for site in sites:
        key = _site_dup_key(site)
        if key in seen:
            if key[0] == "cronutils":
                text = "trigger_unavailable: cron-utils site ambiguous (%s @ %s)" % (key[2], key[1])
                if text not in ambiguous:
                    ambiguous.append(text)
            elif key[1] not in frame_dups:
                frame_dups.append(key[1])
        seen.add(key)
    out = list(ambiguous)
    if frame_dups:
        out.insert(0, "trigger_unavailable: agent config duplicate site — the agent identifies sites by (class, method, line): %s" % ", ".join(frame_dups))
    return out


def reasons(entry: dict, project) -> list:
    """정적 미지원 사유(모두 `trigger_unavailable:`) — 호출자가 forms.add_reason 으로 붙인다 (4b spec §4.4, 4c spec §5.3·§7.3)."""
    agent = entry.get("agent")
    if agent is None:
        agent = plan(entry, entry.get("cohabitants") or [])
    if not agent:
        return []
    out = []
    by_pattern = {}
    for value, pattern in _agent_values(agent):
        if not value_ok(pattern, value):
            by_pattern.setdefault(pattern.pattern, []).append(value)
    for pattern, bad in by_pattern.items():                       # VALUE_RE 문구는 4b 그대로(바이트 불변)
        out.append("trigger_unavailable: agent config charset — value outside %s: %s" % (_LABELS.get(pattern, pattern), ", ".join(repr(v) for v in bad)))
    clock = agent.get("clock")
    if clock:
        bad_scope = _scope_problems(clock.get("scope"))
        if bad_scope:
            out.append("trigger_unavailable: agent config charset — clock.scope entry empty, outside %s or with a forbidden prefix (%s): %s"
                       % (VALUE_RE.pattern, " ".join(SCOPE_FORBIDDEN), ", ".join(bad_scope)))
        zone = clock.get("zone")
        try:
            resolve_zone(zone)
        except ValueError:
            out.append("trigger_unavailable: clock zone %s not representable" % (zone,))
        if clock.get("lead_ms") is None:
            src = entry.get("clock") or {}
            try:
                _lead, why = clock_lead_ms(0, src.get("loop_sleep_ms"), src.get("target"), src.get("compare"))
            except ValueError:
                why = None                            # loop_sleep_ms unknown 은 탐지기(§4.3 poll interval) 사유, target 형식은 위 charset
            if why:
                out.append(why)
    bad_keys = [k for g in agent.get("quartz") or [] for k in list(g.get("fire") or []) + list(g.get("pause") or []) if not _is_group_name(k)]
    if bad_keys:                                                     # serialize 의 _check_job_keys 와 같은 규칙 — 지원 판정 entry 가 실행 시점 ValueError 로 깨지지 않게
        out.append("trigger_unavailable: agent config job key — not group.name (one '.' separator, no ','): %s" % ", ".join(repr(k) for k in bad_keys))
    # 중복 판정 대상: cron_main 은 id 중복 제거 전 원본(같은 id 로 접힌 대상·동거도 모호성이다), 그 밖은 계획 사이트(4b 그대로)
    dup_sites = agent.get("sites") or []
    if entry.get("kind") == "cron_main":                            # 탐지기가 dict(entry, agent=…) 로 넘겨도 원본으로 판정
        try:
            dup_sites = _collect(entry, entry.get("cohabitants") or [])[0]
        except ValueError:
            pass                                                    # 계획 불가 입력은 plan 이 이미 ValueError — 주어진 agent 사이트로 판정
    out += _duplicate_reasons(dup_sites)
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


def _value_pattern(key: str):
    if key.endswith(".id") and key.startswith("site."):
        return ID_RE
    if key.endswith(".expr") and key.startswith("site."):
        return EXPR_RE
    if key == "clock.target":
        return CLOCK_TARGET_RE
    if key == "clock.zone":
        return CLOCK_ZONE_RE
    return VALUE_RE


def _check(key: str, value: str) -> str:
    if not KEY_RE.fullmatch(key):
        raise ValueError("agent config key outside [A-Za-z0-9._]+: %r" % key)
    pattern = _value_pattern(key)
    if not value_ok(pattern, value):
        if pattern is VALUE_RE:
            raise ValueError("agent config value outside [A-Za-z0-9._$#:,-]*: %s=%r" % (key, value))
        raise ValueError("agent config value outside %s: %s=%r" % (_LABELS.get(pattern.pattern, pattern.pattern), key, value))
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


def _is_v2(sites: list, clock) -> bool:
    """R-1: v2 키(cron 액션·site.N.expr·clock.*)가 하나라도 있으면 version=2, 없으면 4b 와 바이트 단위로 같은 version=1."""
    if clock:
        return True
    return any(s.get("action") in CRON_ACTIONS or "expr" in s for s in sites)


def _clock_lines(clock: dict) -> list:
    missing = [f for f in CLOCK_FIELDS if clock.get(f) is None]
    if missing:
        raise ValueError("clock block needs all of %s (missing %s)" % (", ".join(CLOCK_FIELDS), ", ".join(missing)))
    scope = clock["scope"]
    bad = _scope_problems(scope)
    if bad:
        raise ValueError("clock.scope entries must be non-empty package prefixes outside %s: %s" % (" ".join(SCOPE_FORBIDDEN), ", ".join(bad)))
    lead = clock["lead_ms"]
    if isinstance(lead, bool) or not isinstance(lead, int) or lead <= 0:
        raise ValueError("clock.lead_ms must be a positive integer (got %r)" % (lead,))
    return [_check("clock.scope", ",".join(scope)), _check("clock.target", clock["target"]),
            _check("clock.zone", clock["zone"]), _check("clock.lead_ms", str(lead))]


def serialize(agent: dict, period_ms: Optional[int] = None, fire_sites: tuple = ()) -> str:
    """4b spec §4.3·4c spec §5.3 properties — 키 순서 고정, 줄 끝 `\\n`. Java ScheduledLauncher 직렬화와 같은 바이트(v1 4b Task 12, v2 4c Task 11).

    v1(R-1): version → site.<n>.{id,class,method,line,action,period_ms} → quartz.<n>.{sched,fire,pause}.
    v2: version → site.<n>.{id,class,method,line,action,expr(cron 액션만),period_ms} → quartz → clock.{scope,target,zone,lead_ms}.
    fire_sites 의 사이트는 같은 라이브러리의 fire 액션으로(suppress→fire, <lib>_suppress→<lib>_fire), period_ms 는 (바꾼 뒤) fire 액션에만."""
    if period_ms is not None and (isinstance(period_ms, bool) or not isinstance(period_ms, int) or period_ms <= 0):
        raise ValueError("period_ms must be a positive integer (got %r)" % (period_ms,))
    sites = list((agent or {}).get("sites") or [])
    clock = (agent or {}).get("clock")
    known = {s.get("id") for s in sites}
    missing = [sid for sid in fire_sites if sid not in known]
    if missing:
        raise ValueError("fire_sites not in agent sites: %s" % ", ".join(map(str, missing)))
    out = [_check("version", "2" if _is_v2(sites, clock) else "1")]
    for n, site in enumerate(sites, 1):
        action = site.get("action")
        if site.get("id") in fire_sites:
            action = _FIRE_OF.get(action, action)
        if action not in ACTIONS:
            raise ValueError("site.%d.action must be one of %s (got %r)" % (n, "|".join(ACTIONS), action))
        line = site.get("line")
        if isinstance(line, bool) or not isinstance(line, int) or line <= 0:
            raise ValueError("site.%d.line must be a positive integer (got %r)" % (n, line))
        is_cron = action in CRON_ACTIONS
        if not is_cron and "expr" in site:
            raise ValueError("site.%d.expr is only for cron actions (action %r)" % (n, action))
        values = {"id": site.get("id"), "class": site.get("class"), "method": site.get("method"), "line": str(line), "action": action,
                  "expr": site.get("expr"), "period_ms": str(period_ms) if period_ms is not None and action in FIRE_ACTIONS else ""}
        for field in SITE_FIELDS:
            if field == "expr" and not is_cron:
                continue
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
    if clock:
        out += _clock_lines(clock)
    return "".join(out)


# ─── 크론 라이브러리 버전 판정 (spec §5.4) ───
_CLASS_PREFIX = {"cron4j": "it/sauronsoftware/cron4j/", "cron-utils": "com/cronutils/"}


_ORDERED_PREFIX = re.compile(r"^\d{3}-")               # 4d §4.6 Ant·Eclipse 순서 보존 lib 이름 `NNN-<basename>` (build_adapters.base.ordered_names)


def _jar_file_version(lib: str, file_name: str) -> Optional[str]:
    file_name = _ORDERED_PREFIX.sub("", file_name, count=1)
    m = re.match(r"^%s-(\d[\w.\-]*?)\.jar$" % re.escape(CRON_LIB_COORDS[lib][1]), file_name)
    return m.group(1) if m else None


def cron_lib_versions(jars: list) -> dict:
    """classpath jar 목록 → {"cron4j": "2.2.5", "cron-utils": "9.2.1"}. 결정 순서(spec §5.4):
    ① jar 안 `META-INF/maven/<group>/<artifact>/pom.properties` 의 version(shaded 실행 jar 포함) ② jar 파일명 `<artifact>-<ver>.jar` ③ `"unknown"`.
    jar 안에 라이브러리 클래스나 pom.properties·파일명 흔적이 있는데 버전을 못 읽으면 unknown. 앱이 쓰지 않는 라이브러리는 키를 두지 않는다.
    한 라이브러리의 버전이 jar 마다 다르면(충돌) fail-closed 로 unknown. 파일명은 `-SNAPSHOT`·classifier 를 떼지 않는다(목록 밖 → 미지원)."""
    from_props, from_name, present = {}, {}, set()

    def note(table: dict, lib: str, ver: str) -> None:
        table.setdefault(lib, set()).add(ver)

    for jar in jars or []:
        path = Path(jar)
        for lib in CRON_LIB_COORDS:
            ver = _jar_file_version(lib, path.name)
            if ver:
                note(from_name, lib, ver)
            if _ORDERED_PREFIX.sub("", path.name, count=1).startswith(CRON_LIB_COORDS[lib][1] + "-"):
                present.add(lib)
        try:
            with zipfile.ZipFile(path) as z:
                names = z.namelist()
                for lib, (group, artifact) in CRON_LIB_COORDS.items():
                    entry = "META-INF/maven/%s/%s/pom.properties" % (group, artifact)
                    if entry in names or any(n.startswith(_CLASS_PREFIX[lib]) for n in names):
                        present.add(lib)
                    if entry in names:
                        text = z.read(entry).decode("utf-8", errors="replace")
                        m = re.search(r"^\s*version\s*[=:]\s*(\S+)\s*$", text, re.M)
                        if m:
                            note(from_props, lib, m.group(1))
                for name in names:                                  # 중첩 jar(예: BOOT-INF/lib/…) 는 파일명만 본다
                    if name.endswith(".jar"):
                        base = name.rsplit("/", 1)[-1]
                        for lib in CRON_LIB_COORDS:
                            ver = _jar_file_version(lib, base)
                            if ver:
                                note(from_name, lib, ver)
                                present.add(lib)
        except Exception:                                           # noqa: BLE001 — 깨진·암호화·미지원 압축 jar 가 prepare-test-env 를 죽이지 않게(파일명 판정만)
            continue
    out = {}
    for lib in CRON_LIB_COORDS:
        if lib not in present and lib not in from_name and lib not in from_props:
            continue
        found = from_props.get(lib) or from_name.get(lib) or set()
        out[lib] = next(iter(found)) if len(found) == 1 else "unknown"
    return out


def agent_cron_libs(agent) -> set:
    """agent 계획 사이트의 크론 라이브러리 액션(cron4j_*·cronutils_*) → {"cron4j", "cron-utils"} (agent 가 None 이면 빈 집합)."""
    prefix_lib = {prefix: lib for lib, prefix in _LIB_PREFIX.items()}
    return {prefix_lib[str(site.get("action")).split("_", 1)[0]] for site in (agent or {}).get("sites") or []
            if str(site.get("action")).split("_", 1)[0] in prefix_lib}


def declared_cron_lib_versions(build_text: str) -> dict:
    """pom.xml `<dependency>` 의 `<version>` → {lib: version}. `${x}` 는 `<properties>` 에서 1단계 해석, 못 풀면 "unknown".
    Gradle `group:artifact:version` 표기도 읽는다. 선언이 없는 라이브러리는 키가 없다."""
    text = re.sub(r"<!--.*?-->", " ", build_text or "", flags=re.S)
    props = {m.group(1): m.group(2).strip() for pm in re.finditer(r"<properties>(.*?)</properties>", text, re.S)
             for m in re.finditer(r"<([\w.\-]+)>([^<]*)</\1>", pm.group(1))}
    out = {}
    for dep in re.finditer(r"<dependency>(.*?)</dependency>", text, re.S):
        body = dep.group(1)
        gid = re.search(r"<groupId>\s*([^<\s]+)\s*</groupId>", body)
        aid = re.search(r"<artifactId>\s*([^<\s]+)\s*</artifactId>", body)
        for lib, (group, artifact) in CRON_LIB_COORDS.items():
            if gid and aid and gid.group(1) == group and aid.group(1) == artifact:
                ver = re.search(r"<version>\s*([^<]*?)\s*</version>", body)
                value = ver.group(1) if ver else ""
                ref = re.fullmatch(r"\$\{([^}]+)\}", value)
                if ref:
                    value = props.get(ref.group(1), "")
                    if re.search(r"\$\{", value):
                        value = ""
                out.setdefault(lib, value or "unknown")
    for lib, (group, artifact) in CRON_LIB_COORDS.items():
        m = re.search(r"[\"']%s:%s:([^\"':\s]+)[\"']" % (re.escape(group), re.escape(artifact)), text)
        if m and lib not in out:
            out[lib] = m.group(1)
    return out
