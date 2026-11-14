# -*- coding: utf-8 -*-
"""레이아웃 소비자 selftest (4d Task 15, REQ-589c·599a·601b) — config_sources·spring_props·inspector·sql_tables·run_resources·forms."""
from __future__ import annotations

import inspect
import tempfile
from pathlib import Path

_COMMON = Path(__file__).resolve().parent.parent
_SKILLS = _COMMON.parent


def _err(call):
    try:
        return call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    return root


def run(check, skips, jdk):
    from common_lib import config_sources, forms, inspector, run_resources, spring_props, sql_tables, source_layout, startup_probe
    from common_lib.runtime_adapters.base import Project, scan_project

    tmp = Path(tempfile.mkdtemp(prefix="t15-cl-"))
    proj = _write(tmp / "app", {
        "src/main/resources/app.properties": "k=main\n",
        "src/main/resources/application.properties": "p=main\n",
        "batch-app/src/res/app.properties": "k=alt\n",
        "batch-app/src/res/application.properties": "p=alt\n",
    })
    cfg = '@PropertySource("classpath:app.properties")\nclass Cfg {}\n'
    project = Project(root=proj, build_text="", classes={"a.Cfg": cfg}, files={"a.Cfg": proj / "Cfg.java"})
    alt = ("batch-app/src/res",)
    ovs = [{"key": "k", "source": {"kind": "property_source", "file": "app.properties"}, "via": "overlay_file", "role": "db_url"}]
    miss = [{"key": "k", "source": {"kind": "property_source", "file": "nope.properties"}, "via": "overlay_file", "role": "db_url"}]

    def _vals(index):
        return [s["values"] for s in index["sources"] if s["kind"] == "property_source"]

    check("REQ-589c: config_sources.scan/overlay_files, spring_props, inspector accept resource_roots/layout and keep default when None — None keeps src/main/resources (green before and after)",
          (_vals(config_sources.scan(project)), config_sources.overlay_files(ovs, {"db_url": "X"}, proj),
           _err(lambda: config_sources.overlay_files(miss, {"db_url": "X"}, proj)), spring_props.resolve(proj).get("p"),
           inspector.MockTypeAnalyzer(proj / "src/main/java").src_root),
          ([{"k": "main"}], {"app.properties": "k=X\n"},
           "ValueError: override_unverified: original nope.properties not found under src/main/resources (cannot build a full overlay)",
           ("main", "application"), proj / "src/main/java"))

    lay = source_layout.single_module("maven", proj, "app", source_roots=("batch-app/src/java",), resource_roots=alt)
    scanned = scan_project(proj, lay, lay.modules[0])
    scanned.classes["a.Cfg"], scanned.files["a.Cfg"] = cfg, proj / "Cfg.java"
    check("REQ-589c: config_sources.scan/overlay_files, spring_props, inspector accept resource_roots/layout and keep default when None",
          (_err(lambda: _vals(config_sources.scan(project, resource_roots=alt))), _err(lambda: _vals(config_sources.scan(scanned))),
           _err(lambda: config_sources.overlay_files(ovs, {"db_url": "Y"}, proj, resource_roots=("x/res",) + alt)),
           _err(lambda: config_sources.overlay_files(miss, {"db_url": "Y"}, proj, resource_roots=("x/res",) + alt)),
           _err(lambda: spring_props.resolve(proj, resource_roots=alt).get("p")),
           _err(lambda: inspector.MockTypeAnalyzer(None, layout=lay).src_root),
           (getattr(scanned, "source_roots", None), getattr(scanned, "resource_roots", None))),
          ([{"k": "alt"}], [{"k": "alt"}], {"app.properties": "k=Y\n"},
           "ValueError: override_unverified: original nope.properties not found under x/res, batch-app/src/res (cannot build a full overlay)",
           ("alt", "application"), proj / "batch-app/src/java",
           ((proj / "batch-app/src/java",), (proj / "batch-app/src/res",))))
    legacy = scan_project(proj)
    check("REQ-589c: scan_project without layout fills source_roots/resource_roots with src/main/*",
          (getattr(legacy, "source_roots", None), getattr(legacy, "resource_roots", None)),
          ((proj / "src/main/java",), (proj / "src/main/resources",)))

    rt_rows = {"modules": [m.to_json() for m in source_layout.single_module("maven", proj, "app").modules]
               + [dict(lay.modules[0].to_json(), path="batch-app", resource_roots=["src/res", "conf"])], "module": "batch-app"}
    check("REQ-589c: source_layout.runtime_resource_roots — module prefix (none for '.'), None without modules",
          (_err(lambda: source_layout.runtime_resource_roots(rt_rows, proj)),
           _err(lambda: source_layout.runtime_resource_roots(dict(rt_rows, module="."), proj)),
           _err(lambda: source_layout.runtime_resource_roots({"runtime": "spring"}, proj))),
          (("batch-app/src/res", "batch-app/conf"), ("src/main/resources",), None))

    # ── sql_tables (M-I6) ──
    m = tmp / "mapper"
    a = _write(m / "a", {"src/main/java/x/A.java": "", "src/main/resources/mapper/A.xml": ""})
    b = _write(m / "b", {"src/java/x/A.java": "", "src/res/mapper/A.xml": ""})
    c = _write(m / "c", {"src/java/x/A.java": "", "src/res/A.xml": ""})
    d = _write(m / "d", {"src/x/A.java": "", "src/mapper/A.xml": ""})
    e = _write(m / "e", {"src/x/A.java": "", "conf/A.xml": ""})
    f = _write(m / "f", {"src/x/A.java": ""})
    g = _write(m / "g", {"src/main/java/x/A.java": "", "src/main/resources/A.xml": ""})
    check("REQ-589c: find_mapper_root probes res/mapper, res, src_root/mapper, conf; existing resources/mapper first — existing branches (green before and after)",
          (sql_tables.find_mapper_root(a / "src/main/java"), sql_tables.find_mapper_root(g / "src/main/java")),
          (a / "src/main/resources/mapper", g / "src/main/resources"))
    check("REQ-589c: find_mapper_root probes res/mapper, res, src_root/mapper, conf; existing resources/mapper first",
          [sql_tables.find_mapper_root(x) for x in (b / "src/java", c / "src/java", d / "src", e / "src", f / "src")],
          [b / "src/res/mapper", c / "src/res", d / "src/mapper", e / "conf", f / "src"])
    mv = _write(m / "mv", {"src/main/java/x/A.java": ""})
    check("REQ-589c: find_mapper_root — Maven project without src/main/resources falls back to src_root (src/main/java) (M-I6 final candidate)",
          sql_tables.find_mapper_root(mv / "src/main/java"), mv / "src/main/java")
    h = _write(tmp / "srcroot" / "h", {"src/java/com/x/A.java": ""})
    i = _write(tmp / "srcroot" / "i", {"src/com/x/A.java": "", "build.xml": "<project/>"})
    k = _write(tmp / "srcroot" / "k", {"src/com/x/A.java": "", ".classpath": "<classpath/>"})
    j = _write(tmp / "srcroot" / "j", {"src/com/x/A.java": ""})
    n = _write(tmp / "srcroot" / "n", {"src/main/java/com/x/A.java": ""})
    check("REQ-589c: find_src_root returns src/java and src (ant/eclipse marker) ancestors",
          [sql_tables.find_src_root(x) for x in (n / "src/main/java/com/x/A.java", h / "src/java/com/x/A.java", i / "src/com/x/A.java",
                                                  k / "src/com/x/A.java", j / "src/com/x/A.java")],
          [n / "src/main/java", h / "src/java", i / "src", k / "src", j / "src/com/x"])

    # ── run_resources (REQ-601b) ──
    tpl = (_SKILLS / "generate-batch-tests" / "templates" / "BatchLauncher.java").read_text(encoding="utf-8")
    stale = "package com.example;\n" + "\n".join(l for l in tpl.split("\n")[1:] if l != run_resources.SUPPORT_VERSION_LINE)
    st = _write(tmp / "stale", {"bbtg-test/java/com/example/BatchLauncher.java": stale})
    got = run_resources.stale_support_classes(st, test_root="bbtg-test/java")
    check("REQ-601b: stale_support_classes(test_root=\"bbtg-test/java\") scans that root",
          (len(got), "BatchLauncher.java" in (got[0] if got else ""), run_resources.stale_support_classes(st)), (1, True, []))
    check("REQ-589a: build_override / find_app_jar callers accept module·artifact_dir (None = 4c behaviour)",
          [sorted(p for p in ("module", "artifact_dir") if p in inspect.signature(fn).parameters)
           for fn in (run_resources.build_override, startup_probe.probe_startup)],
          [["artifact_dir", "module"], ["artifact_dir", "module"]])

    # ── 임시 사유 (fix round 1): 어댑터 NotImplementedError → 문구, 구현된 경로는 None ──
    from common_lib.build_adapters import registry as _breg
    from common_lib.build_adapters.base import BuildOptions as _BO
    ir = getattr(_breg, "interim_reason", None)
    calls = []
    check("REQ-599a: build_adapters.registry.interim_reason — gradle resolve / ant / eclipse not implemented → reason; maven and gradle static → None",
          [_err(lambda b=b, r=r: ir(_breg.by_id(b), proj, None, _BO(), resolve=r)) if ir else "missing"
           for b, r in (("gradle", True), ("gradle", False), ("ant", False), ("eclipse", True), ("maven", True))],
          ["build_unsupported: gradle runtime classpath not implemented yet", None, "build_unsupported: ant build not implemented yet",
           "build_unsupported: eclipse build not implemented yet", None])

    # ── forms.scope_reasons (§4.5) ──
    check("REQ-599a: scope_reasons — maven/gradle/ant/eclipse supported; boot + ant/eclipse → build_unsupported: boot app requires maven or gradle (<build>); unknown id keeps 4a text",
          (forms.SUPPORTED_BUILDS, [forms.scope_reasons(b, None) for b in ("maven", "gradle", "ant", "eclipse")],
           _err(lambda: forms.scope_reasons("ant", None, runtime="boot")), _err(lambda: forms.scope_reasons("eclipse", "postgresql", form="F9", runtime="boot")),
           _err(lambda: forms.scope_reasons("gradle", None, runtime="boot")), _err(lambda: forms.scope_reasons("ant", None, runtime="spring")),
           forms.scope_reasons("sbt", None)),
          (("maven", "gradle", "ant", "eclipse"), [[], [], [], []], ["build_unsupported: boot app requires maven or gradle (ant)"],
           ["build_unsupported: boot app requires maven or gradle (eclipse)", "dialect_unsupported: postgresql (F9 supports MySQL/MariaDB only)"],
           [], [], ["build_unsupported: sbt build (4a F2 supports Maven only)"]))
