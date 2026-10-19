"""SQL·능력 parity 정규 덤프 형식(spec §4.1, REQ-302a·f).

UTF-8 JSON Lines, 한 줄에 한 객체, `sort_keys=True`, 구분자 `(",", ":")`. Java 어댑터 `main --dump-sql` 이 같은 형식을 낸다.
"""
from __future__ import annotations

import json


def _line(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_lines(adapter, meta, keeps, schedules):
    out = []
    for keep in keeps:                                   # [[], ["keep-a", "keep-b"]] 두 변형
        variant = "keep0" if not keep else "keep%d" % len(keep)
        for key, t in sorted(adapter.sql_templates(meta, keep).items()):
            out.append(_line({"key": key, "variant": variant, "sql": t["sql"], "params": t["params"]}))
    for kind in adapter.trigger_kinds:
        out.append(_line({"key": "capabilities:" + kind, "value": adapter.capabilities(kind).to_json()}))
    for raw in schedules:                                # G4: 스케줄별 연산 parity
        sch = adapter.parse_schedule(raw)
        out.append(_line({"key": "startup:" + raw, "value": {"immediate": adapter.startup_fires_immediately(sch)}}))
    return out


_FIELDS_SQL, _FIELDS_CAP = {"key", "variant", "sql", "params"}, {"key", "value"}
_FIELDS_PARAM = {"type", "value"}


def parse_canonical(text):
    """정규 덤프를 객체 목록으로. 깨진 줄·알 수 없는/누락 필드는 ValueError(json.JSONDecodeError 포함)."""
    objs = []
    for n, line in enumerate(text.splitlines(), 1):
        obj = json.loads(line)                           # 깨진 줄 → ValueError
        if not isinstance(obj, dict):
            raise ValueError("line %d: 객체가 아님" % n)
        fields = set(obj)
        if fields not in (_FIELDS_SQL, _FIELDS_CAP):
            raise ValueError("line %d: 알 수 없는/누락 필드 %s" % (n, sorted(fields)))
        if fields == _FIELDS_SQL:
            if not isinstance(obj["params"], list):
                raise ValueError("line %d: params 는 목록이어야 함" % n)
            for k, p in enumerate(obj["params"]):
                if not isinstance(p, dict) or set(p) != _FIELDS_PARAM:
                    raise ValueError("line %d: params[%d] 필드는 정확히 type·value 여야 함: %r" % (n, k, p))
        objs.append(obj)
    return objs
