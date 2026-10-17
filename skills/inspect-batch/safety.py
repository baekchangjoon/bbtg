#!/usr/bin/env python3
"""parallel_safety 판정·identity_param 선택·override·external_isolation 병합 (spec §5.1~5.3)."""
from __future__ import annotations
import re

# 식별 파라미터로 고유화할 수 있는 자유 값 타입 — spec §5.3 표("String/Long/Date 키"). Integer/LocalDate 등은 고유값 생성 규칙이 없어 제외
_FREE_TYPES = {"String", "Long", "Date", "java.lang.String", "java.lang.Long", "java.util.Date"}
_VERDICTS = ("partitioned", "shared_scan", "unknown")
_RANK = {"partitioned": 0, "shared_scan": 1, "unknown": 2}
_STR_LIT = re.compile(r"'(?:[^']|'')*'")


def _writer_keyed(sql: str, partition_columns: list) -> bool:
    """UPDATE/DELETE writer 가 파티션 키로 한정되는가. writer 의 WHERE 절만 보고, reader 에서 JobParameter 에
    바인딩된 **모든** 파티션 컬럼이 `COL =` 또는 `COL IN` 술어로 나타나야 한다 (단어 경계, 문자열 리터럴 제외).
    WHERE 가 없거나 OR / `NOT (` 가 있으면 한정되지 않은 것으로 본다 — 거짓 partitioned 회피."""
    if not sql or not partition_columns:
        return False
    parts = re.split(r"\bWHERE\b", _STR_LIT.sub("''", sql), 1, flags=re.I)
    if len(parts) < 2:
        return False
    where = parts[1]
    if re.search(r"\bOR\b|\bNOT\s*\(", where, re.I):
        return False
    return all(re.search(r"\b%s\b\s*(?:=|\bIN\b)" % re.escape(col), where, re.I) for col in partition_columns)


def judge_parallel_safety(job: dict, tables_access: dict, issues=None) -> dict:
    """spec §5.1 판정. 거짓 partitioned 가 가장 위험하므로 정적으로 확신할 수 없는 경로는 모두 unknown/shared_scan 으로 내린다."""
    reasons, partition_keys, partition_columns = [], [], []
    state = {"verdict": "partitioned"}

    def demote(to: str, why: str):
        if _RANK[to] > _RANK[state["verdict"]]:
            state["verdict"] = to
        reasons.append(why)

    def mark_rw(tables):
        for t in tables or []:
            tables_access[t] = "read_write"

    if job.get("parallel_hint"):
        demote("unknown", "split 플로우 — 병렬 Step 의 테이블 접근을 정적으로 판정하지 않음")
    for why in issues or []:
        demote("unknown", why)
    for s in job["steps"]:
        mark_rw(s.get("source_tables"))
        rd = s.get("reader") or {}
        wr = s.get("writer") or {}
        if s.get("type") == "chunk":
            if not rd:
                demote("unknown", "Step %s: reader 를 해석하지 못함 — 입력 범위 미상" % s.get("name"))
            if not wr:
                demote("unknown", "Step %s: writer 를 해석하지 못함 — 출력 범위 미상" % s.get("name"))
        if rd.get("static_sql") is False:
            demote("unknown", "Reader %s 의 SQL 정적 추출 불가 (커스텀 ItemReader)" % rd.get("class"))
            mark_rw(wr.get("output_tables"))
            mark_rw(rd.get("source_tables"))
        elif rd.get("static_sql") and not rd.get("input_tables"):
            demote("unknown", "Reader %s 의 SQL 에서 테이블을 추출하지 못함 (서브셀렉트/동적 SQL)" % rd.get("class"))
        elif rd.get("input_tables"):
            bound = rd.get("where_bound_to") or {}
            pbound = rd.get("partition_bound_to")
            if pbound is None:                       # 이전 산출물 호환: 연산자 정보가 없으면 바인딩 전체를 쓴다
                pbound = bound
            if pbound:
                for col in pbound:
                    if col not in partition_columns:
                        partition_columns.append(col)
                for ref in pbound.values():
                    key = ref[ref.find("'") + 1: ref.rfind("'")]
                    if key not in partition_keys:
                        partition_keys.append(key)
                reasons.append("reader WHERE %s 가 %s 에 바인딩" % (", ".join(pbound), ", ".join(sorted(set(pbound.values())))))
            elif bound:
                demote("shared_scan", "reader WHERE %s 의 JobParameter 바인딩이 비등호/OR 술어 — 파티션 키로 세지 않음 "
                       "(근거가 있으면 --parallel-override partitioned:<key>)" % ", ".join(bound))
            else:
                demote("shared_scan", "reader %s 의 WHERE 에 JobParameter 바인딩 없음 (리터럴/전체 스캔)" % ", ".join(t["name"] for t in rd["input_tables"]))
        if not wr:
            continue
        mode = wr.get("write_mode")
        if wr.get("static_sql") is False:
            mark_rw(wr.get("source_tables"))
            demote("unknown", "writer %s 의 SQL 정적 추출 불가 (커스텀/람다/JPA ItemWriter)%s" % (
                wr.get("class") or "?", " — 본문 SQL 테이블 %s 을 READ_WRITE 로 합산" % ", ".join(wr["source_tables"]) if wr.get("source_tables") else ""))
        elif not wr.get("output_tables"):
            demote("unknown", "writer SQL 에서 대상 테이블을 추출하지 못함")
        elif mode in ("update", "delete"):
            if not _writer_keyed(wr.get("sql") or "", partition_columns):
                mark_rw(wr.get("output_tables"))
                demote("shared_scan", "writer %s 가 파티션 키 없이 UPDATE/DELETE — WHERE 에 파티션 컬럼 %s 의 `=`/`IN` 술어 없음" % (
                    ", ".join(wr.get("output_tables", [])), ", ".join(partition_columns) or "(없음)"))
        elif mode == "insert":
            reasons.append("writer is insert-only")
        elif mode == "truncate":
            mark_rw(wr.get("output_tables"))
            demote("shared_scan", "writer %s 가 TRUNCATE (전역)" % ", ".join(wr.get("output_tables", [])))
        else:
            mark_rw(wr.get("output_tables"))
            demote("unknown", "writer write_mode=%s — INSERT 또는 파티션 키를 포함한 UPDATE/DELETE 가 아니면 partitioned 불가" % mode)
    verdict = state["verdict"]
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
        job["warnings"].append("식별 파라미터 후보 %s 제외 — 타입 %s 는 고유값 생성 규칙이 없음 (String/Long/Date 만)" % (key, jt))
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
