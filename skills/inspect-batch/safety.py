#!/usr/bin/env python3
"""parallel_safety 판정·identity_param 선택·override·external_isolation 병합 (spec §5.1~5.3)."""
from __future__ import annotations

_FREE_TYPES = {"String", "Long", "Integer", "Date", "LocalDate",
               "java.lang.String", "java.lang.Long", "java.lang.Integer", "java.util.Date", "java.time.LocalDate"}
_VERDICTS = ("partitioned", "shared_scan", "unknown")


def judge_parallel_safety(job: dict, tables_access: dict) -> dict:
    reasons, partition_keys = [], []
    verdict = "partitioned"
    if job.get("parallel_hint"):
        verdict = "unknown"
        reasons.append("split 플로우 — 병렬 Step 의 테이블 접근을 정적으로 판정하지 않음")
    for s in job["steps"]:
        rd = s.get("reader") or {}
        if rd.get("static_sql") is False:
            verdict = "unknown"
            reasons.append("Reader %s 의 SQL 정적 추출 불가 (커스텀 ItemReader)" % rd.get("class"))
            for t in (s.get("writer") or {}).get("output_tables", []):
                tables_access[t] = "read_write"
        elif rd.get("input_tables"):
            bound = rd.get("where_bound_to") or {}
            if bound:
                for ref in bound.values():
                    key = ref[ref.find("'") + 1: ref.rfind("'")]
                    if key not in partition_keys:
                        partition_keys.append(key)
                reasons.append("reader WHERE %s 가 %s 에 바인딩" % (", ".join(bound), ", ".join(sorted(set(bound.values())))))
            else:
                if verdict == "partitioned":
                    verdict = "shared_scan"
                reasons.append("reader %s 의 WHERE 에 JobParameter 바인딩 없음 (리터럴/전체 스캔)" % ", ".join(t["name"] for t in rd["input_tables"]))
        wr = s.get("writer") or {}
        if wr.get("write_mode") in ("update", "delete"):
            sql = (wr.get("sql") or "").upper()
            keyed = bool(partition_keys) and any(k.upper() in sql for k in partition_keys)
            if not keyed:
                for t in wr.get("output_tables", []):
                    tables_access[t] = "read_write"
                if verdict == "partitioned":
                    verdict = "shared_scan"
                    reasons.append("writer %s 가 파티션 키 없이 UPDATE/DELETE" % ", ".join(wr.get("output_tables", [])))
        elif wr.get("write_mode") == "insert":
            reasons.append("writer is insert-only")
    if verdict == "partitioned" and not partition_keys:
        verdict = "shared_scan"
        reasons.append("파티션 키 없음")
    if verdict != "partitioned":
        for t, acc in list(tables_access.items()):
            if acc == "read":
                tables_access[t] = "read_write"
    return {"verdict": verdict, "partition_keys": partition_keys if verdict == "partitioned" else [],
            "tables": [{"name": t, "access": a} for t, a in sorted(tables_access.items())],
            "reasons": reasons, "override": None}


def choose_identity_param(job: dict):
    c = job["launch"].get("parameters_contract") or {}
    if not c.get("rejects_unknown") or "bbtg.tid" in c.get("optional", []):
        return {"name": "bbtg.tid", "injected": True, "java_type": "String"}
    types = {a["name"]: a.get("java_type", "") for a in job["input_axes"] if a["axis"] == "job_parameter"}
    for key in c.get("required", []) + c.get("optional", []):
        jt = types.get(key)
        if jt is None:
            continue
        if jt == "" or jt in _FREE_TYPES:
            return {"name": key, "injected": False, "java_type": jt or "String"}
    job["warnings"].append("식별 불가 — validator 가 미지정 키를 거부하고 자유 값을 넣을 수 있는 identifying 키가 없음. "
                           "같은 파라미터 재실행 시 JobInstanceAlreadyComplete")
    ps = job["parallel_safety"]
    ps["verdict"] = "shared_scan"
    ps["partition_keys"] = []
    ps["reasons"].append("식별 파라미터 없음 → 직렬화 강제")
    for t in ps["tables"]:
        if t["access"] == "read":
            t["access"] = "read_write"
    return None


def apply_override(ps: dict, override: str) -> dict:
    verdict, _, key = override.partition(":")
    if verdict not in _VERDICTS:
        raise ValueError("--parallel-override 값은 partitioned[:key] | shared_scan | unknown")
    out = dict(ps)
    out["reasons"] = list(ps.get("reasons", [])) + ["원 판정 %s → 사용자 재지정 %s" % (ps.get("verdict"), verdict)]
    out["verdict"] = verdict
    out["partition_keys"] = [key] if key else (ps.get("partition_keys", []) if verdict == "partitioned" else [])
    out["override"] = {"verdict": verdict, "key": key or None, "by": "user"}
    return out


def _url_props_of(entry: dict) -> list:
    top = entry.get("url_properties") or []
    deep = (entry.get("deep_inspection") or {}).get("url_properties") or []
    return list(top) + [p for p in deep if p not in top]


def _tainted_of(entry: dict) -> list:
    top = entry.get("request_tainted_params") or []
    deep = (entry.get("deep_inspection") or {}).get("request_tainted_params") or []
    return list(top) + list(deep)


def merge_external_isolation(job: dict, fec: dict, source: str) -> dict:
    stubs = [d for d in fec.get("di_dependencies", []) if d.get("test_strategy") == "stub_via_wiremock"]
    stubs += [c for c in fec.get("external_calls", []) if c.get("wiremock_applicable")]
    if not stubs:
        return {"mode": "none", "url_properties": [], "source": source}
    props = sorted({p for d in stubs for p in _url_props_of(d)})
    if props:
        return {"mode": "url_prefix", "url_properties": props, "source": source}
    if any(_tainted_of(d) for d in stubs):
        return {"mode": "body_match", "url_properties": [], "source": source}
    return {"mode": "lock", "url_properties": [], "source": source,
            "externals": [d.get("class") or d.get("type") for d in stubs]}
