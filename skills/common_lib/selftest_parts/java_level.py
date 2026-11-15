# -*- coding: utf-8 -*-
"""java_level / toolchain selftest (4d Task 5, REQ-600a·b, REQ-503)."""
from __future__ import annotations

import ast
import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_COMMON = _HERE.parent
_JAVA_ROOT = Path(os.environ.get("BBTG_JVM_DIR") or (Path.home() / "Library" / "Java" / "JavaVirtualMachines"))
_J8_DEFAULT = _JAVA_ROOT / "corretto-1.8.0_382" / "Contents" / "Home"
_J17_DEFAULT = _JAVA_ROOT / "corretto-17.0.18" / "Contents" / "Home"


def _err(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)
    return None


def run(check, skips, jdk):
    from common_lib import java_level as jl
    from common_lib import toolchain as tc

    table = [("1.8", 8), ("8", 8), ("17", 17), ("JavaSE-1.8", 8), ("JavaSE-17", 17), ("J2SE-1.5", 5), ("VERSION_1_8", 8),
             ("VERSION_17", 17), ("21-ea", 21), ("1.8.0_382", 8), ("JavaVersion.VERSION_11", 11), (" '11' ", 11),
             ("abc", None), ("", None), (None, None), ("${java.version}", None)]
    check("REQ-600a: parse_release table", [(text, jl.parse_release(text)) for text, _ in table], table)
    check("REQ-600a: constants", (jl.LTS, jl.MIN_TARGET_RELEASE, jl.MAX_TARGET_RELEASE, jl.MIN_TOOL_JAVAC), ((8, 11, 17, 21), 8, 21, 17))

    pairs = [(8, 8), (9, 11), (11, 11), (12, 17), (17, 17), (18, 21), (21, 21)]
    check("REQ-600a: lts/runtime_image 8→8, 9→11, 11→11, 12→17, 17→17, 18→21, 21→21; 22 → java_level_unsupported: 22; 7 → java_level_unsupported: 7",
          ([(n, jl.lts(n), jl.runtime_image(n)) for n, _ in pairs], _err(lambda: jl.lts(22)), _err(lambda: jl.lts(7)), _err(lambda: jl.runtime_image(22))),
          ([(n, want, "eclipse-temurin:%d-jre" % want) for n, want in pairs],
           "JavaLevelError: java_level_unsupported: 22", "JavaLevelError: java_level_unsupported: 7", "JavaLevelError: java_level_unsupported: 22"))
    check("REQ-600a: JavaLevelError is a ValueError", issubclass(jl.JavaLevelError, ValueError), True)

    check("REQ-600b: level_reason None → java_level_unknown: batch-app; resolve_release(None, 8) == (8, \"user_flag\"); (17, None) == (17, \"build\")",
          (jl.level_reason(None, "batch-app"), jl.level_reason(7, "m"), jl.level_reason(22, "m"), jl.level_reason(8, "m"), jl.level_reason(21, "m"),
           jl.resolve_release(None, 8), jl.resolve_release(17, None), jl.resolve_release(11, 8), jl.resolve_release(None, None)),
          ("java_level_unknown: batch-app", "java_level_unsupported: 7 (m)", "java_level_unsupported: 22 (m)", None, None,
           (8, "user_flag"), (17, "build"), (8, "user_flag"), (None, None)))

    check("REQ-600b: tool_jdk_reason(Jdk(None, 11), 8) == \"build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)\"; (17, 8) None; (17, 21) == \"... 17 < required 21 ...\"; (21, 21) None",
          (tc.tool_jdk_reason(tc.Jdk(None, 11), 8), tc.tool_jdk_reason(tc.Jdk(None, 17), 8),
           tc.tool_jdk_reason(tc.Jdk(None, 17), 21), tc.tool_jdk_reason(tc.Jdk(None, 21), 21)),
          ("build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)", None,
           "build_unsupported: tool JDK 17 < required 21 (use --tool-java-home)", None))

    check("REQ-600b: javac_common_flags (17,8)→[\"-Xlint:-options\"], (21,8)→[\"-proc:full\",\"-Xlint:-options\"], (21,17)→[\"-proc:full\"], (17,17)→[]",
          (jl.javac_common_flags(17, 8), jl.javac_common_flags(21, 8), jl.javac_common_flags(21, 17), jl.javac_common_flags(17, 17), jl.javac_common_flags(17, 11)),
          (["-Xlint:-options"], ["-proc:full", "-Xlint:-options"], ["-proc:full"], [], []))
    check("REQ-600b: toolchain re-exports java_level.javac_common_flags (single definition)", tc.javac_common_flags is jl.javac_common_flags, True)

    fake17 = tc.Jdk("/fake/jdk17", 17)
    argv = tc.javac_argv(fake17, 8, ["-d", "out", "A.java"])
    check("REQ-600b: javac_argv = javac --release N -encoding UTF-8 + common flags + extra (encoding exactly once)",
          (argv, tc.javac_argv(tc.Jdk("/fake/jdk21", 21), 17, ["X.java"], encoding="MS949")),
          (["/fake/jdk17/bin/javac", "--release", "8", "-encoding", "UTF-8", "-Xlint:-options", "-d", "out", "A.java"],
           ["/fake/jdk21/bin/javac", "--release", "17", "-encoding", "MS949", "-proc:full", "X.java"]))
    check("REQ-600b: javac_argv has -encoding exactly once", argv.count("-encoding"), 1)

    # 우선순위 flag > env > host — 가짜 홈(존재하지 않는 경로, major 0)으로 home 만 비교한다
    env = {"BBTG_BUILD_JAVA_HOME": "/env/build", "BBTG_TOOL_JAVA_HOME": "/env/tool"}
    check("REQ-600b: build_jdk/tool_jdk precedence flag > env > host; jdk_env prepends PATH",
          (tc.build_jdk("/flag/b", env).home, tc.build_jdk(None, env).home, tc.tool_jdk("/flag/t", env).home, tc.tool_jdk(None, env).home,
           tc.build_jdk(None, {}).home, tc.tool_jdk(None, {}).home,
           tc.jdk_env(tc.Jdk("/h", 8), {"PATH": "/usr/bin", "X": "1"}), tc.jdk_env(tc.Jdk(None, 17), {"PATH": "/usr/bin"}),
           tc.javac(tc.Jdk("/h", 8)), tc.java(tc.Jdk("/h", 8)), (tc.ENV_BUILD, tc.ENV_TOOL)),
          ("/flag/b", "/env/build", "/flag/t", "/env/tool", None, None,
           {"PATH": "/h/bin" + os.pathsep + "/usr/bin", "X": "1", "JAVA_HOME": "/h"}, {"PATH": "/usr/bin"},
           "/h/bin/javac", "/h/bin/java", ("BBTG_BUILD_JAVA_HOME", "BBTG_TOOL_JAVA_HOME")))

    j8 = Path(os.environ.get("BBTG_JDK8_HOME") or _J8_DEFAULT)
    j17 = Path(os.environ.get("BBTG_JDK17_HOME") or _J17_DEFAULT)
    name = "REQ-600b: \"build JDK 8 + tool JDK 17\" — jdk_env(build_jdk(J8)) JAVA_HOME is the J8 home, javac(tool_jdk(J17)) major 17"
    if not (j8 / "bin" / "javac").exists() or not (j17 / "bin" / "javac").exists():
        skips.append((name, "JDK 8 또는 17 없음 (BBTG_JDK8_HOME / BBTG_JDK17_HOME)"))
    else:
        from common_lib import run_resources
        build = tc.build_jdk(str(j8), {})
        tool = tc.tool_jdk(None, {"BBTG_TOOL_JAVA_HOME": str(j17)})
        envd = tc.jdk_env(build, {"PATH": "/usr/bin"})
        check(name, (envd["JAVA_HOME"], envd["PATH"].startswith(str(j8 / "bin") + os.pathsep), build.major, tool.major,
                     run_resources.javac_major(tc.javac(tool)), tc.tool_jdk_reason(tool, 8)),
              (str(j8), True, 8, 17, 17, None))

    # 모듈 import 규칙: java_level 은 표준 라이브러리만, toolchain 은 build_adapters.reasons 만 (어댑터 모듈 top import 금지)
    def top_imports(file_name):
        tree = ast.parse((_COMMON / file_name).read_text(encoding="utf-8"))
        mods = []
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                mods.append((node.module or "") + ":" + ",".join(a.name for a in node.names))
            elif isinstance(node, ast.Import):
                mods += [a.name for a in node.names]
        return mods
    check("REQ-600a: java_level.py imports no common_lib module", [m for m in top_imports("java_level.py") if "common_lib" in m], [])
    check("REQ-600b: toolchain.py top-level common_lib imports are reasons + java_level only",
          sorted(m for m in top_imports("toolchain.py") if "common_lib" in m),
          ["common_lib.build_adapters:reasons", "common_lib.java_level:MIN_TOOL_JAVAC,javac_common_flags"])

    run_resources_checks(check)
    template_token_lint(check)
    from common_lib import forms
    check("REQ-503: java_level reasons come from the closed prefix set",
          [r.split(":")[0] + ":" in forms.REASON_PREFIXES_FORMS for r in (jl.level_reason(None, "m"), jl.level_reason(30, "m"))], [True, True])


def run_resources_checks(check):
    """run_resources: MIN_* 분리·호환 별칭, build_override 의 javac 공통 규칙."""
    import inspect
    from common_lib import run_resources as rr
    check("REQ-600b: run_resources MIN_TOOL_JAVAC=17, MIN_TARGET_RELEASE=8, MIN_RELEASE alias == MIN_TOOL_JAVAC",
          (rr.MIN_TOOL_JAVAC, rr.MIN_TARGET_RELEASE, rr.MIN_RELEASE), (17, 8, 17))
    check("REQ-600b: build_override(..., tool_major=None) signature",
          list(inspect.signature(rr.build_override).parameters)[:6], ["project_dir", "build", "release", "javac", "extra_sources", "tool_major"])   # Task 15 가 module·artifact_dir 를 뒤에 더한다


_REPO = _COMMON.parent.parent


def template_files():
    """지원 클래스 템플릿(skills/*/templates/**·common_lib/java_templates) + agent 소스 — 4d Task 12 lint 대상."""
    skills = _REPO / "skills"
    templates = sorted(path for path in skills.glob("*/templates/**/*.java"))
    helpers = sorted((skills / "common_lib" / "java_templates").glob("*.java"))
    agent = sorted((skills / "run-scheduled-job" / "agent" / "src").rglob("*.java"))
    return templates, helpers, agent


def template_token_lint(check):
    """REQ-601a: §10.3 토큰 표를 java_release=8 로 템플릿 원본에 적용해 0건 (회귀 방지)."""
    from common_lib import java_level as jl
    from common_lib.dbjob_adapters.base import mask_java
    templates, helpers, agent = template_files()
    overrides = [path for path in templates if "override" in path.parts]
    names = {path.name for path in helpers}
    findings = []
    for path in templates + helpers + agent:
        for line_no, label, minimum in jl.scan_forbidden(mask_java(path.read_text(encoding="utf-8")), 8):
            findings.append("%s:%d %s (%d+)" % (path.relative_to(_REPO), line_no, label, minimum))
    total = len(templates) + len(helpers) + len(agent)
    check("REQ-601a: templates (26 incl. 6 overrides + J8/J8Http + 9 agent sources) have 0 forbidden tokens at java_release=8 "
          "(37 files = 24 skill templates incl. 6 overrides + 4 common_lib java_templates incl. J8/J8Http + 9 agent sources)",
          (len(templates), len(overrides), len(helpers), {"J8.java", "J8Http.java"} <= names, len(agent), total, findings),
          (24, 6, 4, True, 9, 37, []))
    # 린트 자체의 자기 점검: 금지 토큰이 든 합성 소스는 잡힌다(빈 lint 가 통과로 보이는 일 방지)
    synthetic = "class X { void m() { var a = List.of(1); } }"
    check("REQ-601a: lint self-check — scan_forbidden finds var and List.of in a synthetic source at release 8, nothing at 17 for these",
          ([label for _, label, _ in jl.scan_forbidden(mask_java(synthetic), 8)], jl.scan_forbidden(mask_java(synthetic), 17)),
          (["List.of(", "var"], []))
