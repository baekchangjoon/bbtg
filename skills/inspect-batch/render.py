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


def _scheduled_markdown(job: dict) -> str:
    """@Scheduled / Quartz 진입점 (kind scheduled_method | quartz_job) 의 batch-map Markdown."""
    t = job.get("trigger") or {}
    sm = job.get("start_method") or {}
    L = ["# %s Batch Map" % job.get("name"), "", "- kind: %s" % job.get("kind"),
         "- source_file: %s" % job.get("source_file"), "- file_stem: %s" % job.get("file_stem"),
         "- start_method: %s.%s (async=%s, transactional=%s)" % (sm.get("class"), sm.get("method"), sm.get("async"), sm.get("transactional")), ""]
    L += ["## 트리거", ""]
    L += _table(["항목", "값"], [["kind", t.get("kind")], ["attribute", t.get("attribute")], ["value", t.get("value")],
                               ["property", t.get("property")], ["default", t.get("default")], ["zone", t.get("zone") or t.get("zone_property")],
                               ["prefer", t.get("prefer")], ["paths", ", ".join(t.get("paths", [])) or "-"],
                               ["property_path", t.get("property_path")], ["unsupported_reason", t.get("unsupported_reason")],
                               ["extra_await_seconds", t.get("extra_await_seconds")]])
    for alt in t.get("alternatives", []):
        L += ["- 대안 트리거: %s %s=%s" % (alt.get("kind"), alt.get("attribute"), alt.get("value"))]
    L += [""]
    if t.get("overrides"):
        L += ["프로퍼티 경로 overrides:", ""] + ["- `%s`" % o for o in t["overrides"]] + [""]
    q = job.get("quartz")
    if q:
        L += ["## Quartz", ""]
        L += _table(["항목", "값"], [[k, q.get(k)] for k in ("job_key", "job_class", "job_class_kind", "trigger_key", "cron", "cron_property",
                                                            "job_store_type", "table_prefix", "clustered", "datasource")])
        L += [""]
    if q and "sched_name" in q:        # 비 Boot Quartz(F3·F5, spec §5.1·§5.2)
        L += ["## 비 Boot Quartz", ""]
        L += _table(["항목", "값"], [[k, q.get(k)] for k in ("sched_name", "sched_name_source", "scheduler_bean", "config_file", "idle_wait_ms",
                                                            "registered_after_start", "site")])
        rm = (job.get("launch") or {}).get("runtime_main") or {}
        rd = job.get("readiness") or {}
        L += ["", "- runtime_main: %s (%s)" % (rm.get("main"), rm.get("style")), "- readiness: %s = %s" % (rd.get("kind"), rd.get("value")),
              "- injection.mode: %s" % (job.get("injection") or {}).get("mode"), ""]
        L += ["재정의(overrides):", ""] + ["- `%s` role=%s via=%s" % (o.get("key"), o.get("role"), o.get("via")) for o in job.get("overrides") or []] + [""]
        for g in (job.get("agent") or {}).get("quartz") or []:
            L += ["- agent quartz sched=%s fire=%s pause=%s" % (g.get("sched"), ",".join(g.get("fire") or []) or "-", ",".join(g.get("pause") or []) or "-")]
        L += ["", "동거 작업:", ""]
        L += _table(["name", "form", "controllable", "via"], [[c.get("name"), c.get("form"), c.get("controllable"), c.get("via")] for c in job.get("cohabitants") or []])
        if job.get("generation_reasons"):
            L += ["", "- generation: %s — %s" % (job.get("generation"), "; ".join(job["generation_reasons"]))]
        L += [""]
    sl = job.get("shedlock")
    if sl:
        L += ["## ShedLock", ""]
        L += _table(["항목", "값"], [[k, sl.get(k)] for k in ("name", "lock_at_most_for", "lock_at_least_for", "provider", "using_db_time", "datasource")])
        L += [""]
    inj = job.get("injection") or {}
    L += ["## 주입(injection)", "", "- supported: %s" % inj.get("supported"), "- hint: %s" % inj.get("hint"),
          "- launcher_class: %s" % (inj.get("launcher_class") or "-"), "- loader_path: %s" % (inj.get("loader_path") or "-"),
          "- boot_version: %s" % inj.get("boot_version"), ""]
    iso = job.get("isolation") or {}
    L += ["## 격리", "", "- mode: %s" % iso.get("mode"), "- supported: %s" % iso.get("supported")]
    if iso.get("reason"):
        L += ["- reason: %s" % iso["reason"]]
    L += ["- components: %s" % ", ".join("%s=%s" % kv for kv in (iso.get("components") or {}).items()),
          "- ddl_strategy: %s" % iso.get("ddl_strategy"), "- schema_template: %s" % (iso.get("schema_template") or "-")]
    if iso.get("ddl"):
        L += ["- ddl: %s" % ", ".join(iso["ddl"])]
    L += [""]
    L += ["## 동거 작업", ""]
    L += _table(["kind", "name", "trigger", "cron", "zone", "cron_dialect"],
                [[c.get("kind"), c.get("name"), c.get("trigger"), c.get("cron"), c.get("zone"), c.get("cron_dialect")] for c in job.get("coexisting", [])])
    L += [""]
    ps = job.get("parallel_safety") or {}
    L += ["## 병렬 격리 판정", "", "- verdict: %s" % ps.get("verdict")]
    for tb in ps.get("tables", []):
        L += ["- 테이블 %s: %s" % (tb["name"], tb["access"])]
    for r in ps.get("reasons", []):
        L += ["- 근거: %s" % r]
    if ps.get("override"):
        L += ["- override: %s" % ps["override"]]
    L += [""]
    L += ["## 경고", ""]
    L += ["- %s" % w for w in job.get("warnings", [])] or ["- 없음"]
    return "\n".join(L) + "\n"


def _listener_markdown(job: dict) -> str:
    """메시지 리스너 진입점 (kind message_listener) 의 batch-map Markdown — 목적지·group·격리·완료·상관·경고."""
    sm, d = job.get("start_method") or {}, job.get("destination") or {}
    L = ["# %s Batch Map" % job.get("name"), "", "- kind: message_listener", "- broker: %s" % job.get("broker"),
         "- source_file: %s" % job.get("source_file"), "- file_stem: %s" % job.get("file_stem"),
         "- start_method: %s (async=%s, transactional=%s)" % (sm.get("signature"), sm.get("async"), sm.get("transactional")),
         "- generation: %s%s" % (job.get("generation"), (" — " + "; ".join(job.get("generation_reasons") or [])) if job.get("generation_reasons") else ""),
         "- runtime_verified: %s" % job.get("runtime_verified"), ""]
    L += ["## 목적지", ""]
    L += _table(["항목", "값"], [["name", d.get("name")], ["externalized", d.get("externalized")], ["property", d.get("property")],
                               ["source", d.get("source")], ["extra_topics", ", ".join(d.get("extra_topics") or []) or "-"]])
    g = job.get("group") or {}
    if g:
        L += ["", "- group: %s (source=%s, auto_offset_reset=%s)" % (g.get("id"), g.get("source"), g.get("auto_offset_reset"))]
    routes = (job.get("rabbit") or {}).get("routes") or {}
    for key in ("input", "dlq", "reply"):
        r = routes.get(key)
        if r:
            L += ["- rabbit %s: exchange=%s type=%s key=%s queue=%s%s" % (key, r.get("exchange"), r.get("exchange_type"), r.get("routing_key"),
                                                                         r.get("queue"), " (observe=%s)" % r["observe"] if r.get("observe") else "")]
    L += [""]
    iso, inj = job.get("isolation") or {}, job.get("injection") or {}
    L += ["## 격리", "", "- mode: %s" % iso.get("mode"), "- forced: %s" % (iso.get("forced") or "-"),
          "- pending_choice: %s" % iso.get("pending_choice"), "- reason: %s" % (iso.get("reason") or "-"),
          "- supported_modes: %s" % (", ".join(iso.get("supported_modes") or []) or "-"),
          "- run_schema: %s (db=%s, schema_template=%s)" % (iso.get("run_schema"), iso.get("db"), iso.get("schema_template") or "-"),
          "- injection: supported=%s isolation_ok=%s" % (inj.get("supported"), inj.get("isolation_ok"))]
    for key in ("competing_peers", "fanout_peers"):
        for p in job.get(key) or []:
            L += ["- %s: %s" % (key, p.get("name") if isinstance(p, dict) else p)]
    L += [""]
    comp = job.get("completion") or {}
    L += ["## 완료 장벽", "", "- mode: %s" % comp.get("mode"), "- extra_timeout_ms: %s" % comp.get("extra_timeout_ms"),
          "- reason: %s" % (comp.get("reason") or "-"), ""]
    corr = job.get("correlation") or {}
    L += ["## tid 상관", "", "- mode: %s" % corr.get("mode"), "- field: %s" % (corr.get("field") or "-"),
          "- candidates: %s" % (", ".join(corr.get("candidates") or []) or "-"),
          "- numeric_fields: %s" % (", ".join(corr.get("numeric_fields") or []) or "-"), "- reason: %s" % (corr.get("reason") or "-"), ""]
    eh = job.get("error_handling") or {}
    L += ["## 오류 처리", "", "- handler: %s (source=%s)" % (eh.get("handler"), eh.get("source")),
          "- backoff: %s" % (eh.get("backoff") or "-"), "- dlt: %s" % ((eh.get("dlt") or {}).get("topic") or "-"), ""]
    L += ["## 동거 작업", ""]
    L += _table(["kind", "name"], [[c.get("kind"), c.get("name")] for c in job.get("coexisting", [])])
    L += ["", "- shared_overrides: %s" % (" ".join(job.get("shared_overrides") or []) or "-"), ""]
    ps = job.get("parallel_safety") or {}
    L += ["## 병렬 격리 판정", "", "- verdict: %s" % ps.get("verdict"), "- partition_keys: %s" % (", ".join(ps.get("partition_keys", [])) or "-")]
    for tb in ps.get("tables", []):
        L += ["- 테이블 %s: %s" % (tb["name"], tb["access"])]
    L += ["", "## 경고", ""]
    L += ["- %s" % w for w in job.get("warnings", [])] or ["- 없음"]
    return "\n".join(L) + "\n"


def _dbjob_markdown(job: dict) -> str:
    """DB 저장 잡 진입점 (kind db_job) 의 batch-map Markdown — 어댑터·버전·트리거·시작 메서드·데이터·격리·경고."""
    t, sm, d = job.get("trigger") or {}, job.get("start_method") or {}, job.get("data") or {}
    v, iso, inj = job.get("version") or {}, job.get("isolation") or {}, job.get("injection") or {}
    L = ["# %s Batch Map" % job.get("name"), "", "- kind: db_job", "- lib: %s" % job.get("lib"),
         "- adapter: %s (%s)" % (job.get("adapter"), job.get("adapter_java_class")),
         "- version: %s (source=%s, confirmed=%s)" % (v.get("value"), v.get("source"), v.get("confirmed")),
         "- source_file: %s" % job.get("source_file"), "- file_stem: %s" % job.get("file_stem"),
         "- start_method: %s.%s (lambda=%s, async=%s, transactional=%s)" % (sm.get("class"), sm.get("method"), sm.get("lambda"), sm.get("async"), sm.get("transactional")),
         "- generation: %s%s" % (job.get("generation"), (" — " + "; ".join(job.get("generation_reasons") or [])) if job.get("generation_reasons") else ""), ""]
    sch = t.get("schedule") or {}
    L += ["## 트리거", ""]
    L += _table(["항목", "값"], [["kind", t.get("kind")], ["path", t.get("path")], ["mode", t.get("mode")], ["job_retries", t.get("job_retries")],
                               ["schedule.raw", sch.get("raw")], ["schedule.resolved", sch.get("resolved")], ["schedule.effective", sch.get("effective")],
                               ["externalized", sch.get("externalized")], ["property", sch.get("property")],
                               ["parsed.kind", (sch.get("parsed") or {}).get("kind")], ["zone", sch.get("zone")]])
    if t.get("overrides"):
        L += ["", "SUT 오버라이드:", ""] + ["- `%s`" % o for o in t["overrides"]]
    L += ["", "## 데이터", ""]
    L += _table(["항목", "값"], [["encoding", d.get("encoding")], ["class", d.get("class")], ["type", d.get("type")], ["serializer", d.get("serializer")]])
    L += ["", "## 저장소 meta", ""]
    L += _table(["항목", "값"], [["tables", ", ".join("%s=%s" % kv for kv in ((job.get("meta") or {}).get("tables") or {}).items())],
                               ["far_future", (job.get("meta") or {}).get("far_future")]])
    L += ["", "## 격리", "", "- mode: %s" % iso.get("mode"), "- forced: %s" % (iso.get("forced") or "-"),
          "- injection: supported=%s launcher_class=%s" % (inj.get("supported"), inj.get("launcher_class") or "-"), ""]
    L += ["## 경고", ""]
    L += ["- %s" % w for w in job.get("warnings", [])] or ["- 없음"]
    return "\n".join(L) + "\n"


def _resident_markdown(job: dict) -> str:
    """시작 시 무한루프 진입점 (kind resident_loop, F6a) — 트리거 대신 관측 대상·동거 작업을 보여 준다."""
    lp, ob, sm = job.get("loop") or {}, job.get("observe") or {}, job.get("start_method") or {}
    t = ob.get("target") or {}
    L = ["# %s Batch Map" % job.get("name"), "", "- kind: resident_loop (F6a)", "- source_file: %s" % job.get("source_file"),
         "- file_stem: %s" % job.get("file_stem"), "- start_method: %s.%s (loop %s)" % (sm.get("class"), sm.get("method"), sm.get("loop_method")),
         "- loop: hook=%s, threading=%s, pattern=%s, period=%s" % (lp.get("hook"), lp.get("threading"), lp.get("pattern"), lp.get("period")),
         "- generation: %s%s" % (job.get("generation"), (" — " + "; ".join(job.get("generation_reasons") or [])) if job.get("generation_reasons") else ""), ""]
    L += ["## 관측 대상", ""]
    L += _table(["항목", "값"], [["kind", t.get("kind")], ["table", t.get("table")], ["access", t.get("access")], ["predicate", t.get("predicate")],
                               ["url_property", t.get("url_property")], ["window_s", ob.get("window_s")], ["min_effects", ob.get("min_effects")]])
    L += ["", "## 동거 작업", ""]
    L += _table(["name", "form", "controllable", "disable_args", "blocked_by"],
                [[c.get("name"), c.get("form"), c.get("controllable"), ", ".join(c.get("disable_args") or []), c.get("blocked_by")] for c in job.get("cohabitants", [])])
    L += ["", "프로퍼티 경로 overrides:", ""] + ["- `%s`" % o for o in (job.get("trigger") or {}).get("overrides", [])] + [""]
    return "\n".join(L) + "\n"


def _timing_cell(v) -> str:
    if not isinstance(v, dict):
        return "-"
    if "literal_ms" in v:
        return "%s ms" % v["literal_ms"]
    if "literal" in v:
        return str(v["literal"])
    if "date" in v:
        return "date %s" % v["date"]
    if "key" in v:
        return "${%s} (%s, default %s, %s)" % (v["key"], (v.get("source") or {}).get("kind"), v.get("default_ms", v.get("default")), v.get("format") or "-")
    return "-"


def _executor_markdown(job: dict) -> str:
    """Timer·Executor·TaskScheduler 등록 사이트 진입점 (kind executor_task, F7·F8, spec §5.3) — 사이트·타이밍·재정의·agent·동거 작업."""
    task, tr, ob = job.get("task") or {}, job.get("trigger") or {}, job.get("observe") or {}
    site, t = task.get("site") or {}, ob.get("target") or {}
    rn = task.get("runnable") or {}
    L = ["# %s Batch Map" % job.get("name"), "", "- kind: executor_task (%s)" % job.get("form", "-"), "- source_file: %s" % job.get("source_file"),
         "- file_stem: %s / pascal_name: %s" % (job.get("file_stem"), job.get("pascal_name")),
         "- site: %s#%s line %s (@%s%s)" % (site.get("class"), site.get("method"), site.get("line"), site.get("ordinal"), ", in lambda" if site.get("in_lambda") else ""),
         "- runnable: %s" % (("%s.%s" % (rn.get("class"), rn.get("method"))) if rn else "inline (lambda/anonymous)"),
         "- generation: %s%s" % (job.get("generation"), (" — " + "; ".join(job.get("generation_reasons") or [])) if job.get("generation_reasons") else ""), ""]
    L += ["## 트리거", ""]
    L += _table(["항목", "값"], [["kind", tr.get("kind")], ["api", task.get("api")], ["call", task.get("call")], ["mode", task.get("mode")],
                               ["initial_delay", _timing_cell(task.get("initial_delay"))], ["period", _timing_cell(task.get("period"))],
                               ["cron", _timing_cell(task.get("cron"))], ["unit", task.get("unit")], ["paths", ", ".join(tr.get("paths") or []) or "-"],
                               ["period_override", tr.get("period_override")]])
    L += ["", "트리거 overrides:", ""] + ["- `%s`" % o for o in tr.get("overrides") or []] + [""]
    L += ["재정의(overrides):", ""] + ["- `%s` role=%s via=%s" % (o.get("key"), o.get("role"), o.get("via")) for o in job.get("overrides") or []] + [""]
    L += ["## 관측 대상", ""]
    L += _table(["항목", "값"], [["kind", t.get("kind")], ["table", t.get("table")], ["access", t.get("access")], ["url_property", t.get("url_property")],
                               ["window_s", ob.get("window_s")], ["min_effects", ob.get("min_effects")]])
    ext = job.get("external_isolation") or {}
    L += ["", "- external_isolation: %s%s" % (ext.get("mode"), (" (lock_key %s, hosts %s)" % (job.get("lock_key"), ", ".join(job.get("external_hosts") or []))) if job.get("lock_key") else "")]
    rm, rd = (job.get("launch") or {}).get("runtime_main") or {}, job.get("readiness") or {}
    if rm or rd:
        L += ["- runtime_main: %s (%s)" % (rm.get("main"), rm.get("style")), "- readiness: %s = %s" % (rd.get("kind"), rd.get("value"))]
    L += ["- injection.mode: %s" % (job.get("injection") or {}).get("mode")]
    for st in (job.get("agent") or {}).get("sites") or []:
        L += ["- agent site %s action=%s role=%s" % (st.get("id"), st.get("action"), st.get("role"))]
    L += ["", "## 동거 작업", ""]
    L += _table(["name", "form", "controllable", "via"], [[c.get("name"), c.get("form"), c.get("controllable"), c.get("via")] for c in job.get("cohabitants") or []])
    return "\n".join(L) + "\n"


def _cron_main_markdown(job: dict) -> str:
    """순수 Java main 크론 진입점 (kind cron_main, F9, 4c spec §3.2) — scheduler·cron/clock/exit_code·작업·agent·동거 작업."""
    tr, ob, jb = job.get("trigger") or {}, job.get("observe") or {}, job.get("job") or {}
    site, t = jb.get("site") or {}, ob.get("target") or {}
    L = ["# %s Batch Map" % job.get("name"), "", "- kind: cron_main (%s, %s, %s)" % (job.get("form", "-"), job.get("scheduler"), job.get("lifecycle")),
         "- source_file: %s" % job.get("source_file"), "- file_stem: %s / pascal_name: %s" % (job.get("file_stem"), job.get("pascal_name")),
         "- job: %s.%s (site %s#%s line %s%s, exception_handling %s)" % (jb.get("class"), jb.get("method"), site.get("class"), site.get("method"),
                                                                       site.get("line"), ", in lambda" if site.get("in_lambda") else "", jb.get("exception_handling")),
         "- generation: %s%s" % (job.get("generation"), (" — " + "; ".join(job.get("generation_reasons") or [])) if job.get("generation_reasons") else ""), ""]
    L += ["## 트리거", ""]
    rows = [["kind", tr.get("kind")], ["paths", ", ".join(tr.get("paths") or []) or "-"]]
    for key in ("cron", "clock", "exit_code"):
        if isinstance(job.get(key), dict):
            rows += [["%s.%s" % (key, k), v] for k, v in job[key].items()]
    L += _table(["항목", "값"], rows)
    L += ["", "트리거 overrides:", ""] + ["- `%s`" % o for o in tr.get("overrides") or []] + [""]
    L += ["재정의(overrides):", ""] + ["- `%s` role=%s via=%s" % (o.get("key"), o.get("role"), o.get("via")) for o in job.get("overrides") or []] + [""]
    L += ["## 관측 대상", ""]
    L += _table(["항목", "값"], [["kind", t.get("kind")], ["table", t.get("table")], ["access", t.get("access")], ["url_property", t.get("url_property")],
                               ["window_s", ob.get("window_s")], ["min_effects", ob.get("min_effects")]])
    rm, rd = (job.get("launch") or {}).get("runtime_main") or {}, job.get("readiness") or {}
    L += ["", "- runtime_main: %s (%s)" % (rm.get("main"), rm.get("style")), "- readiness: %s = %s" % (rd.get("kind"), rd.get("value")),
          "- isolation: %s" % (job.get("isolation") or {}).get("mode"), "- injection.mode: %s" % (job.get("injection") or {}).get("mode")]
    agent = job.get("agent") or {}
    for st in agent.get("sites") or []:
        L += ["- agent site %s action=%s role=%s" % (st.get("id"), st.get("action"), st.get("role"))]
    if agent.get("clock"):
        L += ["- agent clock: %s" % agent["clock"]]
    L += ["", "## 동거 작업", ""]
    L += _table(["name", "form", "controllable", "via"], [[c.get("name"), c.get("form"), c.get("controllable"), c.get("via")] for c in job.get("cohabitants") or []])
    return "\n".join(L) + "\n"


def to_markdown(job: dict) -> str:
    if job.get("kind") == "cron_main":
        return _cron_main_markdown(job)
    if job.get("kind") == "executor_task":
        return _executor_markdown(job)
    if job.get("kind") == "resident_loop":
        return _resident_markdown(job)
    if job.get("kind") == "db_job":
        return _dbjob_markdown(job)
    if job.get("kind") in ("scheduled_method", "quartz_job"):
        return _scheduled_markdown(job)
    if job.get("kind") == "message_listener":
        return _listener_markdown(job)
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
