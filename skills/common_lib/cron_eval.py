#!/usr/bin/env python3
"""Spring 6필드 cron(초 분 시 일 월 요일)의 다음 발화 시각 — 런타임 가드(ScheduledLauncher 와 동일 알고리즘)와 inspect-batch 정적 판정용.
지원: * ? */n a-b a,b a-b/n, 요일 0-7(0·7=SUN)·MON..SUN, 월 1-12·JAN..DEC. 미지원(L W # 등) → CronUnsupported.
Quartz 방언(dialect="quartz"): 7번째 연도 필드 허용, 요일 1=SUN..7=SAT(역순 범위 감싸기).
unix·cron4j 방언: 5필드(분 시 일 월 요일) — 초 필드 `0` 을 앞에 붙여 6필드 경로로 계산, 요일 0·7=SUN(spring 요일 의미론). cron4j `|` 다중 패턴은 미지원.
  `?` 는 거부. 요일 `*/n` 은 0(SUN)부터. 일·요일이 둘 다 제한(`*` 로 시작하지 않음)되면 unix 는 vixie cron 의미론(OR — cron-utils UNIX 와 같음),
  cron4j(SchedulingPattern.match)·spring·quartz 는 AND.
교차 검증 표: skills/common_lib/cron_parity_cases.txt (Python selftest·Java JVM selftest 가 같은 파일을 읽는다).
Python 3.9: zoneinfo 표준 모듈."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo


class CronUnsupported(ValueError):
    pass


_DOW = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}
_QDOW = {name: value + 1 for name, value in _DOW.items()}          # Quartz: 1=SUN .. 7=SAT
_MON = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_RANGES = [(0, 59), (0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def _expand(field: str, lo: int, hi: int, names: dict, dow: Optional[str] = None) -> set:
    """한 필드를 값 집합으로 펼친다. dow: None | "spring" | "quartz" | "unix" (요일 필드 의미론, 결과는 항상 0=SUN..6=SAT).
    unix(unix·cron4j): spring 과 같되 `*` 가 0(SUN)부터라 `*/2` = SUN,TUE,THU,SAT.

    spring 요일: 이름 SUN=0..SAT=6, 범위 끝의 SUN 은 7(MON-SUN), `*`/`?` 는 1..7(Spring CronExpression 과 같은 시작값 — `*/2` = MON,WED,FRI,SUN), 7 → 0.
    quartz 요일: 1..7(1=SUN) 공간에서 펼친 뒤 −1 — 이름은 SUN=1..SAT=7, 역순 범위(FRI-MON, MON-SUN)는 감싸기, 이름+step 은 미지원.
    Java CronEval.expand 와 같은 알고리즘이다 — 두 구현은 skills/common_lib/cron_parity_cases.txt 표로 교차 검증된다."""
    out = set()
    for raw in field.split(","):
        part = raw.strip().upper()
        if dow in ("spring", "unix"):
            part = re.sub(r"-\s*SUN\b", "-7", part)              # 범위 끝의 SUN 은 7 (MON-SUN) — 이름 치환보다 먼저
        if dow == "quartz" and "/" in part and re.search(r"[A-Z]", part.split("/", 1)[0]):
            raise CronUnsupported("quartz 요일 이름 + step 미지원: %s" % raw)
        for name, value in names.items():
            part = part.replace(name, str(value))              # 이름 → 숫자 치환 후 L/W/# 검사 (WED·JUL 오탐 방지)
        if re.search(r"[LW#]", part):
            raise CronUnsupported("미지원 cron 문법: %s" % raw)
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = _val(step_text, {})
            if step <= 0:
                raise CronUnsupported("step 0: %s" % raw)
        if part in ("*", "?"):
            start, end = (1 if dow == "spring" else lo), hi
        elif "-" in part:
            start_text, end_text = part.split("-", 1)
            start, end = _val(start_text, names), _val(end_text, names)
        else:
            start = _val(part, names)
            end = hi if step > 1 else start
        if dow == "quartz" and start > end and step == 1 and lo <= end and start <= hi:
            values = list(range(start, hi + 1)) + list(range(lo, end + 1))   # Quartz 역순 범위는 주를 감싼다
        elif start < lo or end > hi or start > end:
            raise CronUnsupported("범위 밖: %s" % raw)
        else:
            values = range(start, end + 1, step)
        for value in values:
            if dow == "quartz":
                out.add(value - 1)                             # Quartz 1..7 → 0..6
            else:
                out.add(0 if (dow in ("spring", "unix") and value == 7) else value)    # 요일 7 == SUN(0)
    return out


def _val(token: str, names: dict) -> int:
    text = token.strip().upper()
    if text in names:
        return names[text]
    if not text.isdigit():
        raise CronUnsupported("미지원 cron 토큰: %s" % token)
    return int(text)


UNIX_DIALECTS = ("unix", "cron4j")


def _to_six(expr: str, dialect: str) -> str:
    """unix·cron4j 5필드 → 초 `0` 을 앞에 붙인 6필드. 그 밖 방언은 그대로. 5필드가 아니거나 `|` 다중 패턴이면 CronUnsupported."""
    if dialect not in UNIX_DIALECTS:
        return expr
    if "|" in expr:
        raise CronUnsupported("다중 패턴 미지원: %r" % expr)
    if len(expr.split()) != 5:
        raise CronUnsupported("5필드 cron 이 아님: %r" % expr)
    if "?" in expr:
        raise CronUnsupported("unix·cron4j 는 `?` 미지원: %r" % expr)
    return "0 " + expr


def dom_dow_or(expr: str, dialect: str) -> bool:
    """unix 에서 일·요일 필드가 둘 다 제한됐는가(`*` 로 시작하면 제한 아님 — vixie) → OR 의미론. cron4j 는 AND(SchedulingPattern.match)."""
    if dialect != "unix":
        return False
    fields = expr.split()
    return len(fields) == 5 and not fields[2].startswith("*") and not fields[4].startswith("*")


def parse(cron6: str, dialect: str = "spring"):
    """반환 (sets[6], years|None). dialect quartz: 7번째 연도 필드 허용, 요일은 Quartz 의미론(1=SUN..7=SAT)으로 펼쳐 0..6 으로 변환.
    unix·cron4j: 5필드 → 초 0 접두 후 spring 요일 의미론."""
    fields = _to_six(cron6, dialect).split()
    years = None
    if dialect == "quartz" and len(fields) == 7:
        years = _expand(fields[6], 1970, 2099, {})
        fields = fields[:6]
    if len(fields) != 6:
        raise CronUnsupported("6필드 cron 이 아님: %r" % cron6)
    sets = []
    for index, field in enumerate(fields):
        if index == 5:
            quartz = dialect == "quartz"
            values = _expand(field, 1 if quartz else 0, 7, _QDOW if quartz else _DOW,
                             "quartz" if quartz else "unix" if dialect in UNIX_DIALECTS else "spring")
        else:
            lo, hi = _RANGES[index]
            values = _expand(field, lo, hi, _MON if index == 4 else {})
        sets.append(values)
    return sets, years


def next_fire(cron6: str, now: datetime, zone: str = "UTC", dialect: str = "spring") -> Optional[datetime]:
    """now 이후(strictly after) 첫 발화 시각(UTC aware). 1년 안에 없으면 None. 미지원 문법은 CronUnsupported."""
    (sec, minute, hour, dom, mon, dow), years = parse(cron6, dialect)
    use_or = dom_dow_or(cron6, dialect)
    tz = ZoneInfo(zone or "UTC")
    t = (now.astimezone(tz) + timedelta(seconds=1)).replace(microsecond=0)
    end = t + timedelta(days=366)
    while t < end:
        if years is not None and t.year not in years:
            t = t.replace(month=1, day=1, hour=0, minute=0, second=0).replace(year=t.year + 1)
            continue
        if t.month not in mon:
            t = (t.replace(day=1, hour=0, minute=0, second=0) + timedelta(days=32)).replace(day=1)
            continue
        day_ok = t.day in dom
        dow_ok = ((t.weekday() + 1) % 7) in dow                           # Python weekday Mon=0 → cron Sun=0
        if not (day_ok or dow_ok if use_or else day_ok and dow_ok):
            t = (t + timedelta(days=1)).replace(hour=0, minute=0, second=0)
            continue
        if t.hour not in hour:
            t = (t + timedelta(hours=1)).replace(minute=0, second=0)
            continue
        if t.minute not in minute:
            t = (t + timedelta(minutes=1)).replace(second=0)
            continue
        if t.second not in sec:
            t = t + timedelta(seconds=1)
            continue
        return t.astimezone(ZoneInfo("UTC"))
    return None


def fires_within(cron6: str, now: datetime, window_seconds: int, zone: str = "UTC", dialect: str = "spring") -> bool:
    """관측 창 안에 발화하는가. 미지원 문법은 보수적으로 True."""
    try:
        next_time = next_fire(cron6, now, zone, dialect)
    except CronUnsupported:
        return True
    return next_time is not None and (next_time - now.astimezone(ZoneInfo("UTC"))).total_seconds() <= window_seconds


PARITY_CASES = Path(__file__).with_name("cron_parity_cases.txt")


def parity_cases(path=None) -> list:
    """교차 검증 표 → [(cron, dialect, now_iso, zone, expected)] (주석·빈 줄·FIRE 행 제외). Java LauncherProbe 도 같은 파일을 읽는다."""
    rows = []
    for line in Path(path or PARITY_CASES).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and not line.startswith("FIRE|"):
            row = tuple(line.split("|"))
            rows.append((row[0].replace("{PIPE}", "|"),) + row[1:])             # 크론 칸의 '|' 는 {PIPE} 로 쓴다
    return rows


def fire_cases(path=None) -> list:
    """표의 FIRE 행 → [(nowIso, lead_s, unit, zone, expectedFireAtIso, expectedCron, expectedTime)]. Java LauncherProbe 도 같은 분리를 한다."""
    rows = []
    for line in Path(path or PARITY_CASES).read_text(encoding="utf-8").splitlines():
        if line.startswith("FIRE|"):
            rows.append(tuple(line.split("|")[1:]))
    return rows


def evaluate_case(cron: str, dialect: str, now_iso: str, zone: str) -> str:
    """표 한 행의 실제 결과: 다음 발화 UTC ISO(초) | NONE | UNSUPPORTED — Java CronEval 출력과 같은 표기."""
    try:
        nf = next_fire(cron, datetime.fromisoformat(now_iso.replace("Z", "+00:00")), zone, dialect)
    except CronUnsupported:
        return "UNSUPPORTED"
    return "NONE" if nf is None else nf.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ─── 분 경계 1회 발화값 (spec §6.3, REQ-534a) — Java ScheduledLauncher.ceilToMinute/oneShotUnixCron/fireTime 과 같은 값 ───

def ceil_to_minute(now: datetime) -> datetime:
    """초·마이크로초가 0이면 그대로, 아니면 다음 분 경계."""
    floor = now.replace(second=0, microsecond=0)
    return now if floor == now else floor + timedelta(minutes=1)


def fire_at(now: datetime, lead_s: int, unit: str) -> datetime:
    """unit == "minute" → ceil_to_minute(now + lead), "second" → now + lead."""
    target = now + timedelta(seconds=lead_s)
    return ceil_to_minute(target) if unit == "minute" else target


def one_shot_unix_cron(fire: datetime, zone: str) -> str:
    """fire 시각의 존 로컬 분·시·일·월로 만든 1회 unix 크론 `m h d M *`."""
    local = fire.astimezone(ZoneInfo(zone or "UTC"))
    return "%d %d %d %d *" % (local.minute, local.hour, local.day, local.month)


def fire_time(fire: datetime, zone: str, granularity: str) -> str:
    """존 로컬 `HH:mm`(granularity "minute") 또는 `HH:mm:ss`(그 밖)."""
    local = fire.astimezone(ZoneInfo(zone or "UTC"))
    return local.strftime("%H:%M" if granularity == "minute" else "%H:%M:%S")


def minute_window_s(fire_lead_s: int) -> int:
    """분 단위 발화의 관측 창: lead + 분 올림 최대 60s + 여유 30s."""
    return fire_lead_s + 60 + 30
