#!/usr/bin/env python3
"""batch-map Markdown 렌더러 (spec §4.1)."""
from __future__ import annotations


def _cell(value) -> str:
    return str(value if value not in (None, "") else "-").replace("|", "\\|")


def _table(headers, rows) -> list:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    for r in rows:
        out.append("| " + " | ".join(_cell(c) for c in r) + " |")
    return out


def to_markdown(job: dict) -> str:
    L = ["# %s Batch Map" % job.get("name"), ""]
    L += ["- kind: %s" % job.get("kind")]
    if job.get("bean_method"):
        L += ["- bean_method: %s" % job["bean_method"]]
    if job.get("spring_batch_version"):
        L += ["- spring_batch_version: %s" % job["spring_batch_version"]]
    L += ["- source_file: %s" % job.get("source_file"), ""]

    launch = job.get("launch") or {}
    contract = launch.get("parameters_contract")
    if contract is not None or launch.get("identity_param") is not None or launch.get("property"):
        L += ["## 실행 계약", ""]
        if launch.get("property"):
            L += ["- 실행 프로퍼티: `%s=<job name>`" % launch["property"]]
        if contract:
            L += ["- validator: %s" % contract.get("validator"),
                  "- required: %s" % (", ".join(contract.get("required", [])) or "-"),
                  "- optional: %s" % (", ".join(contract.get("optional", [])) or "-"),
                  "- rejects_unknown: %s" % contract.get("rejects_unknown")]
        ident = launch.get("identity_param")
        if ident:
            L += ["- identity_param: %s (injected=%s, type=%s)" % (ident["name"], ident["injected"], ident["java_type"])]
        else:
            L += ["- identity_param: 없음 (식별 불가)"]
        L += [""]

    if job.get("kind") == "runner":
        r = job.get("runner") or {}
        ex = job.get("exit_code") or {}
        L += ["## Runner", "", "- class: %s" % r.get("class"), "- start_method: %s" % r.get("start_method"),
              "- cloud_task: %s" % (job.get("extra") or {}).get("cloud_task"),
              "- exit_code: %s (%s)" % (ex.get("generator"), ex.get("note")), ""]
    else:
        rows = []
        for s in job.get("steps", []):
            ft = s.get("fault_tolerance") or {}
            rows.append([s.get("name"), s.get("type"), s.get("chunk_size"),
                         (s.get("reader") or {}).get("class"), (s.get("processor") or {}).get("class"),
                         (s.get("writer") or {}).get("class"),
                         "%s / %s" % (",".join(ft.get("skip", [])) or "-", ft.get("skip_limit"))])
        L += ["## Step 구조", ""]
        L += _table(["name", "type", "chunk", "reader", "processor", "writer", "skip / limit"], rows)
        L += [""]

    L += ["## 입력 축", ""]
    L += _table(["axis", "name", "java_type", "evidence"],
                [[a.get("axis"), a.get("name"), a.get("java_type"), a.get("evidence")] for a in job.get("input_axes", [])])
    L += [""]

    ps = job.get("parallel_safety") or {}
    L += ["## 병렬 격리 판정", "", "- verdict: %s" % ps.get("verdict"),
          "- partition_keys: %s" % (", ".join(ps.get("partition_keys", [])) or "-")]
    for t in ps.get("tables", []):
        L += ["- 테이블 %s: %s" % (t["name"], t["access"])]
    for r in ps.get("reasons", []):
        L += ["- 근거: %s" % r]
    if ps.get("override"):
        L += ["- override: %s" % ps["override"]]
    L += [""]

    ei = job.get("external_isolation") or {}
    L += ["## 외부 연동 격리", "", "- mode: %s" % ei.get("mode"),
          "- url_properties: %s" % (", ".join(ei.get("url_properties", [])) or "-"),
          "- source: %s" % (ei.get("source") or "-"), ""]

    L += ["## 경고", ""]
    L += ["- %s" % w for w in job.get("warnings", [])] or ["- 없음"]
    return "\n".join(L) + "\n"
