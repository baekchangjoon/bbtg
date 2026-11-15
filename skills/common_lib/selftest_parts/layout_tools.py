# -*- coding: utf-8 -*-
"""공용 배치 생성 도구 `--layout` selftest (4d Task 22, REQ-589c·594a) — 각 스킬 selftest 가 자기 이름으로 부른다.

합성 프로젝트(비표준 소스 루트 `javasrc`·리소스 루트 `conf`·테스트 루트 `bbtg-test/java`)와 합성 runtime.json 만 쓴다
(실제 docker·mvn 호출 없음, tree-sitter 불필요 — CI compat-py39 에서도 돈다).
`run_<tool>(check, skill_dir)` 가 세 가지를 본다:
  · `<skill> --layout uses module source/test root`      — `--layout` 으로 모듈 루트를 쓴다
  · `<skill> without --layout and without runtime.json unchanged` — 입력이 없으면 지금 동작 (green before and after)
  · `<skill> runtime.json auto-recognized when present`   — R-12: 플래그 없이도 <root>/.bbtg/artifacts/test-env/runtime.json 을 읽는다
`run_p11(check)` 는 P-11 (runtime.json 탐색 코드는 build_cli 에만) 을 grep 으로 고정한다.
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from argparse import Namespace
from pathlib import Path

_SKILLS = Path(__file__).resolve().parent.parent.parent
RUNTIME_REL = Path(".bbtg") / "artifacts" / "test-env" / "runtime.json"
RUNTIME_LITERAL = "test-env/" + "runtime.json"


def _module_row(path: str = "batch-app") -> dict:
    return {"path": path, "name": path, "source_roots": ["javasrc"], "resource_roots": ["conf"],
            "test_source_root": "bbtg-test/java", "test_resource_root": "bbtg-test/resources",
            "output_dir": "target/classes", "java_release": 8, "packaging": "jar"}


def make_project(write_runtime: bool = True) -> Path:
    """root/batch-app/{javasrc,conf,bbtg-test} + root/.bbtg/artifacts/test-env/runtime.json (write_runtime)."""
    root = Path(tempfile.mkdtemp(prefix="bbtg-t22-"))
    java = root / "batch-app" / "javasrc" / "com" / "ex"
    java.mkdir(parents=True)
    (java / "SettleMain.java").write_text("package com.ex;\npublic class SettleMain { public static void main(String[] a) {} }\n", encoding="utf-8")
    (root / "batch-app" / "conf" / "mapper").mkdir(parents=True)
    (root / ".bbtg" / "artifacts" / "test-env").mkdir(parents=True)
    if write_runtime:
        write_runtime_json(root, RUNTIME_REL)
    return root


def write_runtime_json(root: Path, rel) -> Path:
    path = Path(root) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"build": "maven", "module": "batch-app", "modules": [_module_row()]}), encoding="utf-8")
    return path


def layout_file(root: Path) -> Path:
    """`--layout` 으로 줄 별도 위치의 runtime.json (자동 인식 위치 밖)."""
    return write_runtime_json(root, Path(".bbtg") / "elsewhere-layout.json")


def _run(skill_dir: Path, argv: list, cwd=None):
    return subprocess.run([sys.executable, str(Path(skill_dir) / "cli.py")] + argv, cwd=cwd, capture_output=True, text=True)


def _json(proc) -> dict:
    try:
        return json.loads(proc.stdout)
    except ValueError:
        return {"_stdout": proc.stdout[-300:], "_stderr": proc.stderr[-300:]}


# ───────────────────────── plan-tests ─────────────────────────

def _plan_bm(root: Path) -> Path:
    path = root / ".bbtg" / "artifacts" / "batch-map" / "settleJob.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kind": "batch_job", "name": "settleJob", "file_stem": "settleJob", "pascal_name": "SettleJob",
                                "source_file": str(root / "batch-app" / "javasrc" / "com" / "ex" / "SettleMain.java"),
                                "steps": [], "launch": {"parameters_contract": {"required": []}}}), encoding="utf-8")
    return path


def run_plan_tests(check, skill_dir: Path) -> None:
    skill = "plan-tests"
    base = lambda root, bm: ["--entry-kind", "batch", "--batch-map", str(bm), "--output", str(root / "out")]
    root = make_project(write_runtime=False)
    bm = _plan_bm(root)
    layout = layout_file(root)
    with_layout = _run(skill_dir, base(root, bm) + ["--layout", str(layout)], cwd=root)
    check("REQ-589c: %s --layout uses module source/test root (src/java, bbtg-test/java)" % skill,
          (with_layout.returncode, _json(with_layout).get("note")), (0, "프레임워크 reader/writer — 사용자 코드 없음"))
    bare = _run(skill_dir, base(root, bm), cwd=root)
    check("REQ-589c: %s without --layout and without runtime.json unchanged" % skill,
          (bare.returncode != 0, "소스 루트" in bare.stderr), (True, True))      # 비표준 루트는 레이아웃 없이는 못 찾는다 — 기본 동작 그대로
    write_runtime_json(root, RUNTIME_REL)
    auto = _run(skill_dir, base(root, bm), cwd=root)
    check("REQ-589c: runtime.json auto-recognized when present (%s)" % skill,
          (auto.returncode, _json(auto).get("note")), (0, "프레임워크 reader/writer — 사용자 코드 없음"))


def run_plan_tests_roots(check, pt) -> None:
    """_src_java_root 규칙 + `_src_roots` 단일 경유 (grep)."""
    import os
    d = Path(tempfile.mkdtemp(prefix="bbtg-t22-pt-"))

    def mk(rel: str) -> str:
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("x", encoding="utf-8")
        return str(p)

    std = mk("std/src/main/java/com/a/A.java")
    std_xml = mk("std/src/main/resources/jobs.xml")
    (d / "std/src/main/java").mkdir(parents=True, exist_ok=True)
    mm = mk("mm/batch-app/src/java/com/a/B.java")
    mm_xml = mk("mm/batch-app/src/res/jobs.xml")
    ant = mk("ant/src/com/a/C.java")
    (d / "ant/build.xml").write_text("<project/>", encoding="utf-8")
    ecl = mk("ecl/src/com/a/D.java")
    (d / "ecl/.classpath").write_text("<classpath/>", encoding="utf-8")
    ecl_xml = mk("ecl/src/jobs.xml")
    bare = mk("bare/src/com/a/E.java")            # build.xml·.classpath 없음 — (b) 가 아니다
    got = lambda p, lay=None: (str(pt._src_java_root(p, lay)) if pt._src_java_root(p, lay) else None)
    r = lambda rel: str((d / rel).resolve())
    check("REQ-589c: _src_java_root — src/main/java (unchanged), src/java ancestor, src ancestor with build.xml|.classpath sibling, XML source_file under src/res → layout source root",
          [got(std), got(std_xml), got(mm), got(mm_xml), got(ant), got(ecl), got(ecl_xml), got(bare)],
          [r("std/src/main/java"), r("std/src/main/java"), r("mm/batch-app/src/java"), r("mm/batch-app/src/java"),
           r("ant/src"), r("ecl/src"), r("ecl/src"), None])
    # 레이아웃: 소스 루트 중 하나를 품은 파일 → 그 루트, 리소스 루트 XML → source_roots[0]
    sys.path.insert(0, str(_SKILLS))
    from common_lib import source_layout
    from common_lib.source_layout import Layout, Module
    lay_root = d / "lay"
    row = _module_row()
    row["source_roots"] = ["javasrc", "gen"]
    lay = Layout(build="maven", root=lay_root, modules=(Module(**row),), warnings=())
    in_java = mk("lay/batch-app/javasrc/com/a/F.java")
    in_gen = mk("lay/batch-app/gen/com/a/G.java")
    in_conf = mk("lay/batch-app/conf/jobs.xml")
    check("REQ-589c: _src_java_root with layout — either source root, XML under resource root → source_roots[0]",
          [got(in_java, lay), got(in_gen, lay), got(in_conf, lay)],
          [str((lay_root / "batch-app/javasrc").resolve()), str((lay_root / "batch-app/gen").resolve()), str((lay_root / "batch-app/javasrc").resolve())])
    check("REQ-589c: _src_roots — default [root/src/main/java] without layout, every module source root with layout",
          ([str(x) for x in pt._src_roots(d / "q", None)], [str(x) for x in pt._src_roots(d / "q", lay)]),
          ([str(d / "q" / "src" / "main" / "java")], [str(lay_root / "batch-app" / "javasrc"), str(lay_root / "batch-app" / "gen")]))
    text = (Path(pt.__file__)).read_text(encoding="utf-8")
    hits = [m.start() for m in re.finditer(r'"src"\s*/\s*"main"\s*/\s*"java"', text)]
    fn_start = text.index("def _src_roots(")
    fn_end = text.index("\ndef ", fn_start + 1)
    check("REQ-589c: all 7 src/main/java sites go through _src_roots (grep of plan-tests/cli.py for '\"src\" / \"main\" / \"java\"' == 1 hit inside _src_roots)",
          (len(hits), bool(hits) and fn_start < hits[0] < fn_end), (1, True))


# ───────────────────────── derive-test-data ─────────────────────────

_DEP_MAP = ("# settleJob\n\n## 의존성 트리\n\n### settleJob (batch)\n\n```\nsettleJob\n├── [Mapper] SettleMapper.selectOpen\n```\n")
_MAPPER_XML = ('<?xml version="1.0" encoding="UTF-8"?>\n<mapper namespace="com.ex.SettleMapper">\n'
               '  <select id="selectOpen" resultType="map">SELECT id, amount FROM settle_item WHERE status = #{status}</select>\n</mapper>\n')


def run_derive_test_data(check, skill_dir: Path) -> None:
    skill = "derive-test-data"
    root = make_project(write_runtime=False)
    dep = root / ".bbtg" / "artifacts" / "dependency-map" / "settleJob.md"
    dep.parent.mkdir(parents=True, exist_ok=True)
    dep.write_text(_DEP_MAP, encoding="utf-8")
    (root / "batch-app" / "conf" / "mapper" / "SettleMapper.xml").write_text(_MAPPER_XML, encoding="utf-8")
    base = ["--dependency-map", str(dep), "--project-root", str(root), "--format", "json"]
    layout = layout_file(root)
    with_layout = _json(_run(skill_dir, base + ["--layout", str(layout)], cwd=root))
    want_dir = str(root / "batch-app" / "conf" / "mapper")
    check("REQ-589c: %s --layout uses module source/test root (src/java, bbtg-test/java)" % skill,
          (with_layout.get("mappers_analyzed"), (with_layout.get("layout") or {}).get("mapper_dirs"),
           (with_layout.get("layout") or {}).get("source_roots")),
          (["SettleMapper"], [want_dir], [str(root / "batch-app" / "javasrc")]))
    bare = _json(_run(skill_dir, base, cwd=root))
    check("REQ-589c: %s without --layout and without runtime.json unchanged" % skill,
          (bare.get("mappers_analyzed"), "layout" in bare), ([], False))
    write_runtime_json(root, RUNTIME_REL)
    auto = _json(_run(skill_dir, base, cwd=root))
    check("REQ-589c: runtime.json auto-recognized when present (%s)" % skill,
          (auto.get("mappers_analyzed"), (auto.get("layout") or {}).get("mapper_dirs")), (["SettleMapper"], [want_dir]))


# ───────────────────────── find-external-calls ─────────────────────────

def run_find_external_calls(check, fec, skill_dir: Path) -> None:
    skill = "find-external-calls"
    sys.path.insert(0, str(_SKILLS))
    from common_lib import build_cli
    root = make_project(write_runtime=False)
    java_file = root / "batch-app" / "javasrc" / "com" / "ex" / "SettleMain.java"
    layout_path = layout_file(root)
    lay = build_cli.layout_from_args(root, Namespace(layout=str(layout_path), module=None))
    check("REQ-589c: %s --layout uses module source/test root (src/java, bbtg-test/java)" % skill,
          (str(fec._find_src_root(java_file, lay)), "--layout" in _run(skill_dir, ["--help"]).stdout),
          (str((root / "batch-app" / "javasrc").resolve()), True))
    check("REQ-589c: %s without --layout and without runtime.json unchanged" % skill,
          (fec._find_src_root(java_file), build_cli.layout_from_args(fec._project_root_of(java_file), Namespace(layout=None, module=None)),
           str(fec._find_src_root(root / "x" / "src" / "main" / "java" / "A.java"))),
          (None, None, str(root / "x" / "src" / "main" / "java")))
    write_runtime_json(root, RUNTIME_REL)
    auto = build_cli.layout_from_args(fec._project_root_of(java_file), Namespace(layout=None, module=None))
    check("REQ-589c: runtime.json auto-recognized when present (%s)" % skill,
          (auto is not None and str(fec._find_src_root(java_file, auto)) == str((root / "batch-app" / "javasrc").resolve())), True)


# ───────────────────────── scan-test-assets ─────────────────────────

_TEST_SRC = ("package com.ex;\nimport org.junit.jupiter.api.Test;\npublic class SettleBatchBlackBoxTest {\n"
             "  @Test void happy() { }\n}\n")


def run_scan_test_assets(check, skill_dir: Path) -> None:
    skill = "scan-test-assets"
    root = make_project(write_runtime=False)
    test_file = root / "batch-app" / "bbtg-test" / "java" / "com" / "ex" / "SettleBatchBlackBoxTest.java"
    test_file.parent.mkdir(parents=True)
    test_file.write_text(_TEST_SRC, encoding="utf-8")
    base = ["--path", str(root), "--no-save"]
    layout = layout_file(root)
    got = _json(_run(skill_dir, base + ["--layout", str(layout)], cwd=root))
    check("REQ-589c: %s --layout uses module source/test root (src/java, bbtg-test/java)" % skill,
          (got.get("test_roots"), [t.get("name") for t in got.get("test_classes", [])], got.get("base_package")),
          (["batch-app/bbtg-test/java"], ["SettleBatchBlackBoxTest"], "com.ex"))
    bare = _json(_run(skill_dir, base, cwd=root))
    check("REQ-589c: %s without --layout and without runtime.json unchanged" % skill,
          (bare.get("test_roots"), bare.get("test_classes")), ([], []))
    write_runtime_json(root, RUNTIME_REL)
    auto = _json(_run(skill_dir, base, cwd=root))
    check("REQ-589c: runtime.json auto-recognized when present (%s)" % skill,
          (auto.get("test_roots"), [t.get("name") for t in auto.get("test_classes", [])]), (["batch-app/bbtg-test/java"], ["SettleBatchBlackBoxTest"]))


# ───────────────────────── troubleshoot-failures ─────────────────────────

_CONCURRENT_SRC = ("package com.ex;\nimport org.junit.jupiter.api.parallel.*;\n@Execution(ExecutionMode.CONCURRENT)\n"
                   "public class SettleBatchBlackBoxTest { }\n")


def run_troubleshoot_failures(check, skill_dir: Path) -> None:
    skill = "troubleshoot-failures"
    root = make_project(write_runtime=False)
    java = root / "batch-app" / "bbtg-test" / "java" / "com" / "ex" / "SettleBatchBlackBoxTest.java"
    java.parent.mkdir(parents=True)
    java.write_text(_CONCURRENT_SRC, encoding="utf-8")
    log = root / "mvn.log"
    log.write_text("[INFO] Tests run: 1, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS\n", encoding="utf-8")
    base = ["--maven-log", str(log), "--java-file", str(java)]
    props = "batch-app/bbtg-test/resources/junit-platform.properties"
    layout = layout_file(root)
    got = _json(_run(skill_dir, base + ["--layout", str(layout)], cwd=root))
    hint = " ".join(d.get("hint", "") for d in got.get("diagnostics", []))
    check("REQ-589c: %s --layout uses module source/test root (src/java, bbtg-test/java)" % skill,
          (props in hint.replace("\\", "/"), [d["category"] for d in got.get("diagnostics", [])]), (True, ["PARALLEL_NOT_ENABLED"]))
    bare = _json(_run(skill_dir, base, cwd=root))
    bare_hint = " ".join(d.get("hint", "") for d in bare.get("diagnostics", []))
    check("REQ-589c: %s without --layout and without runtime.json unchanged" % skill,
          (props in bare_hint.replace("\\", "/"), "src/test/resources/junit-platform.properties" in bare_hint), (False, True))
    write_runtime_json(root, RUNTIME_REL)
    auto = _json(_run(skill_dir, base, cwd=root))
    auto_hint = " ".join(d.get("hint", "") for d in auto.get("diagnostics", []))
    check("REQ-589c: runtime.json auto-recognized when present (%s)" % skill,
          props in auto_hint.replace("\\", "/"), True)


# ───────────────────────── run-batch-job 테스트 탐색 ─────────────────────────

def run_run_batch_job(check, rbj) -> None:
    skill = "run-batch-job"
    root = make_project(write_runtime=False)
    bm_dir = root / ".bbtg" / "artifacts" / "batch-map"
    bm_dir.mkdir(parents=True, exist_ok=True)
    (bm_dir / "settleJob.json").write_text(json.dumps({"kind": "batch_job", "name": "settleJob", "file_stem": "settleJob", "pascal_name": "SettleJob",
                                                       "generation": "unsupported", "generation_reasons": ["x"]}), encoding="utf-8")
    t_root = root / "batch-app" / "bbtg-test" / "java" / "com" / "ex"
    t_root.mkdir(parents=True)
    (t_root / "SettleJobBatchBlackBoxTest.java").write_text("package com.ex;\npublic class SettleJobBatchBlackBoxTest {}\n", encoding="utf-8")
    custom = root / "batch-app" / "bbtg-test" / "java"
    check("REQ-589c: %s --layout uses module source/test root (src/java, bbtg-test/java)" % skill,
          (len(rbj.unsupported_test_errors(root, "", test_root=custom)), len(rbj.unsupported_test_errors(root, "", test_root=custom / "none"))), (1, 0))
    std = root / "src" / "test" / "java"
    std.mkdir(parents=True)
    (std / "SettleJobBatchBlackBoxTest.java").write_text("class SettleJobBatchBlackBoxTest {}\n", encoding="utf-8")
    check("REQ-589c: %s without --layout and without runtime.json unchanged" % skill,
          (len(rbj.unsupported_test_errors(root, "")), len(rbj.unsupported_test_errors(root, "", test_root=None))), (1, 1))
    # 자동 인식: run-batch-job 은 executor_build(--layout|runtime.json 의 module → ctx.module.test_source_root) 를 거친다 — main 의 호출 지점을 고정
    text = Path(rbj.__file__).read_text(encoding="utf-8")
    check("REQ-589c: runtime.json auto-recognized when present (%s)" % skill,
          "test_root=ctx.module.root(project_dir) / ctx.module.test_source_root" in text, True)


# ───────────────────────── P-11 ─────────────────────────

# 이 리터럴을 읽어도 되는 곳: build_cli(정본 읽기)·prepare-test-env(쓰기)·실행기·inspect-batch·check-test-code·
# common_lib 내부(runtime_adapters·executor_build·config_sources·source_layout)와 그 selftest — 모두 Task 22 이전부터 있던 정당한 사용처.
_P11_TOOLS = ("plan-tests", "derive-test-data", "find-external-calls", "scan-test-assets", "troubleshoot-failures")


def run_p11(check) -> None:
    offenders = []
    for tool in _P11_TOOLS:
        for path in sorted((_SKILLS / tool).rglob("*.py")):
            if path.name.startswith("selftest"):
                continue
            if RUNTIME_LITERAL in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(_SKILLS)))
    check("P-11: occurrences of runtime.json discovery in plan-tests·derive-test-data·find-external-calls·scan-test-assets·troubleshoot-failures == 0 (build_cli only)",
          offenders, [])
    own = []
    for tool in _P11_TOOLS:
        text = (_SKILLS / tool / "cli.py").read_text(encoding="utf-8")
        own.append((tool, text.count("add_layout_arg("), text.count("layout_from_args("), text.count('"--layout"')))
    check("P-11: each CLI calls add_layout_arg + layout_from_args exactly once and defines no --layout of its own",
          own, [(t, 1, 1, 0) for t in _P11_TOOLS])
