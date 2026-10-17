#!/usr/bin/env python3
"""Spring 6필드 cron(초 분 시 일 월 요일)의 다음 발화 시각 — 런타임 가드(ScheduledLauncher 와 동일 알고리즘)와 inspect-batch 정적 판정용.
지원: * ? */n a-b a,b a-b/n, 요일 0-7(0·7=SUN)·MON..SUN, 월 1-12·JAN..DEC. 미지원(L W # 등) → CronUnsupported.
Quartz 방언(dialect="quartz"): 7번째 연도 필드 허용, 숫자 요일 1=SUN..7=SAT.
Python 3.9: zoneinfo 표준 모듈."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo


class CronUnsupported(ValueError):
    pass


_DOW = {"SUN": 0, "MON": 1, "TUE": 2, "WED": 3, "THU": 4, "FRI": 5, "SAT": 6}
_MON = {m: i + 1 for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_RANGES = [(0, 59), (0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


def _expand(field: str, lo: int, hi: int, names: dict) -> set:
    out = set()
    for raw in field.split(","):
        part = raw.upper()
        if names is _DOW:
            part = re.sub(r"-\s*SUN\b", "-7", part)              # 범위 끝의 SUN 은 7 (MON-SUN)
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
            start, end = lo, hi
        elif "-" in part:
            start_text, end_text = part.split("-", 1)
            start, end = _val(start_text, names), _val(end_text, names)
        else:
            start = _val(part, names)
            end = hi if step > 1 else start
        if start < lo or end > hi or start > end:
            raise CronUnsupported("범위 밖: %s" % raw)
        for value in range(start, end + 1, step):
            out.add(0 if (hi == 7 and value == 7) else value)    # 요일 7 == SUN(0)
    return out


def _val(token: str, names: dict) -> int:
    text = token.strip().upper()
    if text in names:
        return names[text]
    if not text.isdigit():
        raise CronUnsupported("미지원 cron 토큰: %s" % token)
    return int(text)


def _quartz_dow(field: str) -> str:
    def shift(match):
        day = int(match.group(0))
        if not 1 <= day <= 7:
            raise CronUnsupported("quartz 요일은 1-7: %s" % field)
        return str(day - 1)

    parts = []
    for raw in field.split(","):
        head, sep, step = raw.partition("/")
        parts.append(re.sub(r"\d+", shift, head) + sep + step)
    return ",".join(parts)


def parse(cron6: str, dialect: str = "spring"):
    """반환 (sets[6], years|None). dialect quartz: 7번째 연도 필드 허용, 숫자 요일 1..7 = SUN..SAT 를 0..6 으로 변환."""
    fields = cron6.split()
    years = None
    if dialect == "quartz" and len(fields) == 7:
        years = _expand(fields[6], 1970, 2099, {})
        fields = fields[:6]
    if len(fields) != 6:
        raise CronUnsupported("6필드 cron 이 아님: %r" % cron6)
    sets = []
    for index, field in enumerate(fields):
        lo, hi = _RANGES[index]
        names = _MON if index == 4 else _DOW if index == 5 else {}
        if index == 5 and dialect == "quartz":
            field = _quartz_dow(field)                          # 숫자 토큰만 Quartz(1=SUN) → Spring(0=SUN) 으로 변환
        values = _expand(field, lo, hi, names)
        sets.append(values)
    return sets, years


def next_fire(cron6: str, now: datetime, zone: str = "UTC", dialect: str = "spring") -> Optional[datetime]:
    """now 이후(strictly after) 첫 발화 시각(UTC aware). 1년 안에 없으면 None."""
    (sec, minute, hour, dom, mon, dow), years = parse(cron6, dialect)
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
        if t.day not in dom or ((t.weekday() + 1) % 7) not in dow:      # Python weekday Mon=0 → cron Sun=0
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
