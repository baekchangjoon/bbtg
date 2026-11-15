# -*- coding: utf-8 -*-
"""build_adapters selftest (4d Task 4, REQ-599a·b·c·d, REQ-587b, REQ-604b, REQ-597c·598c 탐지; Task 19 Ant, Task 20 Eclipse REQ-598a·b·c·600a·b)."""
from __future__ import annotations

import ast
import dataclasses
import inspect
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_COMMON = _HERE.parent
_SKILLS = _COMMON.parent
_REPO = _SKILLS.parent

_INIT = (_SKILLS / "common_lib" / "build_adapters" / "gradle" / "bbtg-init.gradle").resolve()
_TEST_INIT = (_SKILLS / "common_lib" / "build_adapters" / "gradle" / "bbtg-test-init.gradle").resolve()


def _gradle_test_suffix(props):
    """4d Task 23: Gradle 테스트 argv 꼬리 — -D 는 Gradle JVM 의 프로퍼티라 init script 가 테스트 JVM 으로 옮긴다(SUT 빌드 파일 무수정)."""
    keys = [x[2:].split("=", 1)[0] for x in props if x.startswith("-D")]
    return ["--init-script", str(_TEST_INIT), "-Dbbtg.test.forward=" + ",".join(keys)]

EXPECTED_MESSAGES = (
    "build_unsupported: no build file",
    "build_unsupported: boot app requires maven or gradle (%s)",
    "build_unsupported: gradle not found",
    "build_unsupported: gradle jar ambiguous",
    "build_unsupported: maven property unresolved: %s",
    "build_unsupported: maven pom unreadable: %s",
    "build_unsupported: gradle sourceSets dynamic",
    "build_unsupported: ant property unresolved: %s",
    "build_unsupported: ant target ambiguous (candidates: %s; use --ant-target)",
    "build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)",
    "build_unsupported: ant build file unreadable: %s",                    # Task 19 판정 (spec 정오표 Task 24)
    "build_unsupported: eclipse project managed by m2e/buildship but build file missing",
    "build_unsupported: eclipse project reference %s (use --eclipse-workspace)",
    "build_unsupported: eclipse lib missing: %s",
    "build_unsupported: eclipse classpath variable %s",
    "build_unsupported: eclipse user library %s",
    "build_unsupported: eclipse container %s",
    "build_unsupported: eclipse classpath unreadable: %s",                 # Task 20 판정 (ANT_BUILD_UNREADABLE 과 같은 꼴, spec 정오표 Task 24)
    "build_unsupported: tool JDK %d < required %d (use --tool-java-home)",
    "build_unsupported: tool JDK javac not found (use --tool-java-home)",   # Task 16 carry T5
    "build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)",
    "build_unsupported: %s build does not support --test-task/--test-cmd (ant/eclipse test task option)",
)                                                                          # interim "build not implemented yet" — removed by Task 21
EXPECTED_WARNINGS = ("build_ambiguous", "gradle_settings_dynamic", "maven_parent_outside_repo", "boot_version_unknown",
                     "entry_name_qualified", "unverified_runtime")
JAVA_NATURE_PROJECT = ('<?xml version="1.0"?><projectDescription><name>x</name><natures>'
                       '<nature>org.eclipse.jdt.core.javanature</nature></natures></projectDescription>')


def _pom(artifact="app", body="", parent="", packaging=None):
    pack = "<packaging>%s</packaging>" % packaging if packaging else ""
    return ('<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
            "%s<groupId>g</groupId><artifactId>%s</artifactId><version>1</version>%s%s</project>" % (parent, artifact, pack, body))


def _write(base, rel, text=""):
    target = Path(base) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def _err(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)
    return None


def run(check, skips, jdk):
    tmp_dirs = []

    def tmp(files=None):
        directory = Path(tempfile.mkdtemp(prefix="cl-build-"))
        tmp_dirs.append(directory)
        for rel, text in (files or {}).items():
            _write(directory, rel, text)
        return directory

    def guard(name, fn):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 — 한 묶음의 예외가 다른 묶음 검사를 막지 않게 (red 단계에서도 개별 실패로 보인다)
            check(name, "EXC %s: %s" % (type(exc).__name__, exc), "no exception")

    ctx = {"check": check, "skips": skips, "tmp": tmp}
    try:
        for name, fn in _SECTIONS:
            guard(name, lambda fn=fn: fn(ctx))
    finally:
        for directory in tmp_dirs:
            shutil.rmtree(directory, ignore_errors=True)


# ───────────────────────── 묶음 ─────────────────────────

def _classify_table(ctx):
    from common_lib.build_adapters import registry
    from common_lib.build_adapters.base import BuildOptions
    check, tmp = ctx["check"], ctx["tmp"]
    eclipse = {".classpath": "<classpath/>", ".project": JAVA_NATURE_PROJECT}
    rows = [
        ("{pom}", {"pom.xml": _pom()}, None, None, ("maven", [], None)),
        ("{build.gradle}", {"build.gradle": ""}, None, None, ("gradle", [], None)),
        ("{pom, build.gradle}", {"pom.xml": _pom(), "build.gradle": ""}, None, None,
         ("gradle", ["build_ambiguous: gradle and maven build files both present (gradle chosen)"], None)),
        ("{build.xml}", {"build.xml": "<project/>"}, None, None, ("ant", [], None)),
        ("{build.xml, .classpath+.project}", dict(eclipse, **{"build.xml": "<project/>"}), None, None, ("ant", [], None)),
        ("{.classpath+.project}", eclipse, None, None, ("eclipse", [], None)),
        ("{}", {}, None, None, (None, [], "build_unsupported: no build file")),
        ("override=ant + {pom}", {"pom.xml": _pom()}, "ant", None, ("ant", [], None)),
        ("{subdir/custom.xml} + --ant-file", {"subdir/custom.xml": "<project/>"}, None, BuildOptions(ant_file="subdir/custom.xml"),
         ("ant", [], None)),
        ("{subdir/custom.xml} without opts", {"subdir/custom.xml": "<project/>"}, None, None, (None, [], "build_unsupported: no build file")),
    ]
    for label, files, override, opts, expected in rows:
        got = registry.classify(tmp(files), override, opts)
        check("REQ-599a: classify priority table %s" % label, (got["build"], got["warnings"], got["reason"]), expected)
    got = registry.classify(tmp({"pom.xml": _pom()}), "ant")
    check("REQ-599a: classify priority table — override evidence user_flag", "user_flag" in got["evidence"].get("ant", []), True)
    got = registry.classify(tmp({"subdir/custom.xml": "<project/>"}), None, BuildOptions(ant_file="subdir/custom.xml"))
    check("REQ-599a: classify priority table — --ant-file evidence ant_file (R-24)", got["evidence"].get("ant"), ["ant_file: subdir/custom.xml"])
    absolute = tmp({"subdir/custom.xml": "<project/>"})
    got = registry.classify(absolute, None, BuildOptions(ant_file=str(absolute / "subdir/custom.xml")))
    check("REQ-599a: classify priority table — --ant-file absolute path → ant", got["build"], "ant")
    check("REQ-599a: classify priority table — adapter class matches build id", registry.classify(tmp({"pom.xml": _pom()}))["adapter"].id, "maven")
    check("REQ-599a: classify priority table — unknown override → ValueError", (_err(lambda: registry.classify(tmp(), "nope")) or "").startswith("ValueError"), True)


def _eclipse_m2e(ctx):
    from common_lib.build_adapters.eclipse import EclipseAdapter
    from common_lib.build_adapters import registry
    from common_lib.build_adapters.base import BuildOptions
    check, tmp = ctx["check"], ctx["tmp"]
    root = tmp({".classpath": '<classpath><classpathentry kind="con" path="org.eclipse.m2e.MAVEN2_CLASSPATH_CONTAINER"/></classpath>',
                ".project": JAVA_NATURE_PROJECT})
    check("REQ-599a: eclipse m2e container without pom → build_unsupported: eclipse project managed by m2e/buildship but build file missing — detect is eclipse", registry.classify(root)["build"], "eclipse")
    check("REQ-599a: eclipse m2e container without pom → build_unsupported: eclipse project managed by m2e/buildship but build file missing — layout raises",
          _err(lambda: EclipseAdapter().layout(root, BuildOptions())),
          "BuildUnsupported: build_unsupported: eclipse project managed by m2e/buildship but build file missing")
    root = tmp({".classpath": '<classpath><classpathentry kind="con" path="org.eclipse.buildship.core.gradleclasspathcontainer"/></classpath>',
                ".project": JAVA_NATURE_PROJECT})
    check("REQ-599a: eclipse m2e container without pom → build_unsupported: eclipse project managed by m2e/buildship but build file missing — buildship container without build.gradle",
          _err(lambda: EclipseAdapter().layout(root, BuildOptions())),
          "BuildUnsupported: build_unsupported: eclipse project managed by m2e/buildship but build file missing")
    check("REQ-599a: eclipse m2e container without pom → build_unsupported: eclipse project managed by m2e/buildship but build file missing — .classpath without java nature is not eclipse",
          registry.classify(tmp({".classpath": "<classpath/>", ".project": "<projectDescription/>"}))["build"], None)
    for cls_id in ("ant", "eclipse"):
        cls = registry.by_id(cls_id)
        check("REQ-597c/598c: %s boot_fat_jar → boot app requires maven or gradle (%s)" % (cls_id, cls_id),
              _err(lambda cls=cls: cls().package(tmp(), None, "boot_fat_jar", BuildOptions())),
              "BuildUnsupported: build_unsupported: boot app requires maven or gradle (%s)" % cls_id)


def _fake_adapter(ctx):
    from common_lib.build_adapters import registry
    from common_lib.build_adapters.base import evidence
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]

    class FakeBuild(MavenAdapter):
        id = "fake_build"

        def detect(self, root, opts=None):
            return evidence(10, ["bbtg-fake.build"]) if (Path(root) / "bbtg-fake.build").is_file() else None

    root = tmp({"bbtg-fake.build": ""})
    registry.register(FakeBuild)
    try:
        got = registry.classify(root)["build"]
    finally:
        registry.unregister("fake_build")
    check("REQ-599b: fake build adapter registered → classify picks it without changing executor code",
          (got, registry.by_id("fake_build")), ("fake_build", None))
    check("REQ-599b: fake build adapter registered → classify picks it without changing executor code — register duplicate id → ValueError",
          (_err(lambda: registry.register(type("Dup", (MavenAdapter,), {"id": "maven"}))) or "").startswith("ValueError"), True)


def _contract(ctx):
    from common_lib.build_adapters import registry
    from common_lib.build_adapters.base import CONTRACT_METHODS, BuildAdapter
    check = ctx["check"]
    declared = {name for name, value in vars(BuildAdapter).items() if callable(value) and not name.startswith("_")} | {"id"}
    expected = {"detect", "legacy_argv", "layout", "java_release", "package", "runtime_classpath", "test_step", "test_reports_dir",
                "class_output_dirs", "coverage_report_dir", "dependencies", "id"}
    check("REQ-599b: every BuildAdapter contract method present on all ADAPTERS with identical parameter names — contract = 12 names", (declared == expected, set(CONTRACT_METHODS) | {"id"} == expected, len(expected)),
          (True, True, 12))
    check("REQ-599b: every BuildAdapter contract method present on all ADAPTERS with identical parameter names — ADAPTERS order (D10)", [c.id for c in registry.ADAPTERS], ["gradle", "maven", "ant", "eclipse"])
    for cls in registry.ADAPTERS:
        mismatched = []
        for name in CONTRACT_METHODS:
            want = tuple(inspect.signature(getattr(BuildAdapter, name)).parameters)
            have = tuple(inspect.signature(getattr(cls, name)).parameters) if hasattr(cls, name) else None
            if have != want:
                mismatched.append((name, have))
        check("REQ-599b: every BuildAdapter contract method present on all ADAPTERS with identical parameter names (%s)" % cls.id,
              (bool(cls.id), sorted(getattr(cls, "__abstractmethods__", ())), mismatched), (True, [], []))


def _options(ctx):
    from common_lib.build_adapters.base import FLAG_TO_FIELD, BuildOptions
    check = ctx["check"]
    fields = {f.name for f in dataclasses.fields(BuildOptions)}
    check("REQ-599c: BuildOptions field names == spec §10.1 flag snake_case + run_id/dialect; defaults (dialect \"mysql\", run_id None) — field names",
          set(FLAG_TO_FIELD.values()) | {"run_id", "dialect"}, fields)
    check("REQ-599c: BuildOptions field names == spec §10.1 flag snake_case + run_id/dialect; defaults (dialect \"mysql\", run_id None) — FLAG_TO_FIELD canonical map (P-4)", FLAG_TO_FIELD, {
        "--build": "build", "--module": "module", "--maven-profile": "maven_profiles", "--ant-file": "ant_file", "--ant-target": "ant_target",
        "--ant-property": "ant_properties", "--eclipse-workspace": "eclipse_workspace", "--eclipse-var": "eclipse_vars",
        "--eclipse-userlib": "eclipse_userlibs", "--test-root": "test_root", "--test-lib-dir": "test_lib_dir", "--java-release": "java_release",
        "--boot-major": "boot_major", "--build-java-home": "build_java_home", "--tool-java-home": "tool_java_home"})
    opts = BuildOptions()
    check("REQ-599c: BuildOptions field names == spec §10.1 flag snake_case + run_id/dialect; defaults (dialect \"mysql\", run_id None) — defaults",
          (opts.dialect, opts.run_id, opts.maven_profiles, opts.eclipse_vars, opts.build), ("mysql", None, (), {}, None))


def _invocations(root, test_task_system):
    from common_lib.coverage_tools import resolve_test_invocation
    scan = {"conventions": {"blackbox": {"task_id": "%s:blackboxTest" % test_task_system}}}
    return [("task default", resolve_test_invocation(root, "X,Y")),
            ("--test-task", resolve_test_invocation(root, "X,Y", test_task="maven:verify@it" if test_task_system == "maven" else "gradle:integrationTest")),
            ("--test-cmd raw", resolve_test_invocation(root, "X,Y", test_cmd="mvn x {tests}")),
            ("scan blackbox", resolve_test_invocation(root, "X,Y", scan=scan))]


def _maven_single(ctx):
    from common_lib import coverage_tools as ct
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    root = tmp({"pom.xml": _pom()})
    adapter = MavenAdapter()
    module = adapter.layout(root, BuildOptions()).module(".")
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — package boot_fat_jar",
          adapter.package(root, module, "boot_fat_jar", BuildOptions()).argv, ["mvn", "-q", "-DskipTests", "package"])
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — package plain_jar (R-2)",
          adapter.package(root, module, "plain_jar", BuildOptions()).argv, ["mvn", "-q", "-DskipTests", "package"])
    for wrapper in (False, True):
        if wrapper:
            _write(root, "mvnw", "#!/bin/sh\n")
        for label, inv in _invocations(root, "maven"):
            step = adapter.test_step(root, module, "X,Y", inv, ["-Da=b"], {}, BuildOptions())
            check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — test (%s%s)" % (label, ", mvnw" if wrapper else ""),
                  (step.argv, step.cwd), (ct.build_test_command(root, inv, "X,Y", ["-Da=b"]), root))
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — package stays mvn even with mvnw",
          adapter.package(root, module, "boot_fat_jar", BuildOptions()).argv[0], "mvn")
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — copy_deps_argv == COPY_DEPS (R-2)",
          adapter.copy_deps_argv(root, module, BuildOptions()),
          ["mvn", "-q", "dependency:copy-dependencies", "-DincludeScope=runtime", "-DoutputDirectory=target/bbtg-lib"])
    from common_lib.runtime_adapters import base as rt_base
    from common_lib.build_adapters import maven as maven_mod
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — runtime_adapters.base.COPY_DEPS re-exports build_adapters.maven.COPY_DEPS", rt_base.COPY_DEPS is maven_mod.COPY_DEPS, True)
    # 호환 함수 (green before and after, R-20: 파일 시스템을 보지 않는다)
    before = os.getcwd()
    os.chdir(str(tmp()))
    try:
        got = (ct.package_command("maven", "boot"), ct.package_command("maven", "spring"),
               ct.package_command("gradle", "boot"), ct.package_command("gradle", "plain"))
    finally:
        os.chdir(before)
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — coverage_tools.package_command compat (cwd without gradlew, green before and after)", got,
          (["mvn", "-q", "-DskipTests", "package"], ["mvn", "-q", "-DskipTests", "package"],
           ["./gradlew", "-q", "bootJar"], ["./gradlew", "-q", "jar"]))
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — package_command default runtime (boot) unchanged",
          (ct.package_command("maven"), ct.package_command("gradle")), (["mvn", "-q", "-DskipTests", "package"], ["./gradlew", "-q", "bootJar"]))
    from common_lib.runtime_adapters import registry as rt_registry
    check("REQ-599c: maven module \".\" package/test argv byte-equal to 4c — runtime adapter packaging() intent",
          {c.id: c().packaging() for c in rt_registry.ADAPTERS}, {"boot3": "boot_fat_jar", "boot2": "boot_fat_jar", "spring6": "plain_jar", "spring5": "plain_jar", "plain_java17": "plain_jar"})


def _gradle_root(tmp, wrapper, files=None):
    base = {"build.gradle": "plugins { id 'java' }\n", "gradle/wrapper/gradle-wrapper.properties":
            "distributionUrl=https\\://services.gradle.org/distributions/gradle-8.5-bin.zip\n"}
    if wrapper:
        base["gradlew"] = "#!/bin/sh\n"
    base.update(files or {})
    return tmp(base)


def _gradle_single(ctx):
    from common_lib import coverage_tools as ct
    from common_lib.build_adapters.base import BuildOptions, BuildUnsupported
    from common_lib.build_adapters.gradle import GradleAdapter, gradle_cmd
    check, tmp = ctx["check"], ctx["tmp"]
    adapter = GradleAdapter()
    bare = _gradle_root(tmp, wrapper=False)
    module = adapter.layout(bare, BuildOptions()).module(".")
    expected = "gradle" if shutil.which("gradle") else "BuildUnsupported"
    got = _err(lambda: adapter.package(bare, module, "boot_fat_jar", BuildOptions()))
    argv0 = adapter.package(bare, module, "boot_fat_jar", BuildOptions()).argv[0] if got is None else got.split(":")[0]
    check("REQ-599c: GradleAdapter.package in a root without gradlew → PATH gradle; with gradlew → ./gradlew — without gradlew", argv0, expected)
    check("REQ-599c: GradleAdapter.package in a root without gradlew → PATH gradle; with gradlew → ./gradlew — neither → build_unsupported: gradle not found",
          _err(lambda: gradle_cmd(bare, which=lambda name: None)), "BuildUnsupported: build_unsupported: gradle not found")
    check("REQ-599c: GradleAdapter.package in a root without gradlew → PATH gradle; with gradlew → ./gradlew — BuildUnsupported type", issubclass(BuildUnsupported, Exception), True)
    wrapped = _gradle_root(tmp, wrapper=True)
    module = adapter.layout(wrapped, BuildOptions()).module(".")
    check("REQ-599c: GradleAdapter.package in a root without gradlew → PATH gradle; with gradlew → ./gradlew — with gradlew (module \".\" byte-equal to 4c)",
          (adapter.package(wrapped, module, "boot_fat_jar", BuildOptions()).argv, adapter.package(wrapped, module, "plain_jar", BuildOptions()).argv),
          (["./gradlew", "-q", "bootJar"], ["./gradlew", "-q", "--init-script", str(_INIT), "bbtgCopyRuntimeLibs"]))
    check("REQ-599c: GradleAdapter.package in a root without gradlew → PATH gradle; with gradlew → ./gradlew — legacy_argv fixed literals (R-20)",
          (adapter.legacy_argv("boot_fat_jar"), adapter.legacy_argv("plain_jar")), (["./gradlew", "-q", "bootJar"], ["./gradlew", "-q", "jar"]))
    for root, tag in ((wrapped, "wrapper"), (_gradle_root(tmp, wrapper=False), "no wrapper")):
        for label, inv in _invocations(root, "gradle"):
            step = adapter.test_step(root, module, "X,Y", inv, ["-Da=b"], {}, BuildOptions())
            check("REQ-599c: gradle module \".\" test argv = 4c argv + test-JVM -D forwarding init script (wrapper, --rerun flag, --tests) — %s, %s" % (tag, label),
                  step.argv, ct.build_test_command(root, inv, "X,Y", ["-Da=b"]) + ([] if inv.get("mode") == "raw" else _gradle_test_suffix(["-Da=b"])))
    inv = _invocations(wrapped, "gradle")[0][1]
    check("REQ-599c: gradle module \".\" test argv = 4c argv + test-JVM -D forwarding init script (wrapper, --rerun flag, --tests) — argv shape",
          adapter.test_step(wrapped, module, "X,Y", inv, ["-Da=b"], {}, BuildOptions()).argv,
          ["./gradlew", "test", "--rerun", "--tests", "X", "--tests", "Y", "-Da=b", "--init-script", str(_TEST_INIT), "-Dbbtg.test.forward=a"])


def _j17_home() -> str:
    """BBTG_JDK17_HOME → 호스트 기본(BBTG_JVM_DIR) → JAVA_HOME(CI 의 setup-java 17) 중 javac 가 있는 첫 홈 (final-fix C-1). 없으면 기본 경로(→ SKIP)."""
    default = str(Path(os.environ.get("BBTG_JVM_DIR") or (Path.home() / "Library/Java/JavaVirtualMachines")) / "corretto-17.0.18/Contents/Home")
    from common_lib.toolchain import _make
    for cand in (os.environ.get("BBTG_JDK17_HOME"), default, os.environ.get("JAVA_HOME")):
        if cand and (Path(cand) / "bin" / "javac").exists() and _make(cand).major >= 17:   # JAVA_HOME 11 → SKIP, not FAIL
            return cand
    return default


_J17 = _j17_home()


def _sha(path):
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _count_after(ran, call):
    before = len(ran)
    call()
    return len(ran) - before


def _gradle_init(ctx):
    from common_lib.build_adapters import reasons
    from common_lib.build_adapters.base import BuildOptions, BuildUnsupported
    from common_lib.build_adapters.gradle import GradleAdapter
    check, tmp, skips = ctx["check"], ctx["tmp"], ctx["skips"]
    adapter = GradleAdapter()
    root = _gradle_root(tmp, wrapper=True, files={"settings.gradle": "rootProject.name = 'multi'\ninclude 'batch-app'\n", "batch-app/build.gradle": ""})
    layout = adapter.layout(root, BuildOptions())
    check("REQ-587b: gradle plain package argv == [gradle|./gradlew, -q, --init-script, <abs bbtg-init.gradle>, bbtgCopyRuntimeLibs]; module batch-app → :batch-app:bbtgCopyRuntimeLibs",
          (adapter.package(root, layout.module("."), "plain_jar", BuildOptions()).argv, adapter.package(root, layout.module("batch-app"), "plain_jar", BuildOptions()).argv,
           _INIT.is_absolute() and _INIT.is_file()),
          (["./gradlew", "-q", "--init-script", str(_INIT), "bbtgCopyRuntimeLibs"], ["./gradlew", "-q", "--init-script", str(_INIT), ":batch-app:bbtgCopyRuntimeLibs"], True))
    from common_lib import coverage_tools as ct
    check("REQ-587b: gradle plain package argv == [gradle|./gradlew, -q, --init-script, <abs bbtg-init.gradle>, bbtgCopyRuntimeLibs]; module batch-app → :batch-app:bbtgCopyRuntimeLibs — legacy literals unchanged (R-20)",
          (adapter.legacy_argv("plain_jar"), ct.package_command("gradle", "plain")), (["./gradlew", "-q", "jar"], ["./gradlew", "-q", "jar"]))

    # jar 선택
    libs = _gradle_root(tmp, wrapper=True, files={"settings.gradle": "rootProject.name = 'sel'\n"})
    module = adapter.layout(libs, BuildOptions()).module(".")
    ran = []

    def runner(cmd, cwd, timeout=900):
        ran.append(list(cmd))
        return 0, ""
    _write(libs, "build/libs/sel-1.0.jar", "x")
    _write(libs, "build/libs/sel-1.0-plain.jar", "x")
    _write(libs, "build/libs/sel-1.0-sources.jar", "x")
    one = adapter.runtime_classpath(libs, module, BuildOptions(), True, runner=runner)
    check("REQ-587b: jar selection — one jar ok, two jars → build_unsupported: gradle jar ambiguous, -plain excluded — one jar, -plain/-sources excluded",
          (one.strategy, one.app_artifact, one.lib_dir, ran[-1:]),
          ("copy_dependencies", "build/libs/sel-1.0.jar", "build/bbtg-lib", [["./gradlew", "-q", "--init-script", str(_INIT), "bbtgCopyRuntimeLibs"]]))
    _write(libs, "build/libs/sel-2.0.jar", "x")
    check("REQ-587b: jar selection — one jar ok, two jars → build_unsupported: gradle jar ambiguous, -plain excluded — two jars",
          _err(lambda: adapter.runtime_classpath(libs, module, BuildOptions(), True, runner=runner)),
          "BuildUnsupported: " + reasons.reason(reasons.GRADLE_JAR_AMBIGUOUS))
    empty = _gradle_root(tmp, wrapper=True, files={"settings.gradle": "rootProject.name = 'e'\ninclude 'batch-app'\n", "batch-app/build.gradle": ""})
    _write(empty, "batch-app/build/libs/batch-app-plain.jar", "x")
    emod = adapter.layout(empty, BuildOptions()).module("batch-app")
    check("REQ-587b: jar selection — one jar ok, two jars → build_unsupported: gradle jar ambiguous, -plain excluded — zero jars → build_failed",
          _err(lambda: adapter.runtime_classpath(empty, emod, BuildOptions(), True, runner=runner)),
          "BuildFailed: build_failed: no jar under batch-app/build/libs")
    check("REQ-587b: jar selection — one jar ok, two jars → build_unsupported: gradle jar ambiguous, -plain excluded — resolve=False runs nothing, lib_dir only",
          (_count_after(ran, lambda: adapter.runtime_classpath(empty, emod, BuildOptions(), False, runner=runner)), adapter.runtime_classpath(empty, emod, BuildOptions(), False).lib_dir),
          (0, "batch-app/build/bbtg-lib"))

    # gradle 없음
    nogradle = _gradle_root(tmp, wrapper=False)
    nmod = adapter.layout(nogradle, BuildOptions()).module(".")
    saved = os.environ.get("PATH")
    os.environ["PATH"] = ""
    try:
        got = (_err(lambda: adapter.package(nogradle, nmod, "plain_jar", BuildOptions())), _err(lambda: adapter.runtime_classpath(nogradle, nmod, BuildOptions(), True)))
    finally:
        os.environ["PATH"] = saved if saved is not None else ""
    check("REQ-587b: gradle not found → build_unsupported: gradle not found (PATH empty)", got, ("BuildUnsupported: build_unsupported: gradle not found",) * 2)

    # 실제 gradle
    name = "REQ-587b: init script registers bbtgCopyRuntimeLibs on a real gradle 9 project (copies runtime jars incl. sibling :common to build/bbtg-lib), build.gradle/settings.gradle sha256 unchanged"
    gradle = shutil.which("gradle")
    if not gradle or not Path(_J17).is_dir():
        skips.append((name, "host gradle or J17 missing"))
        return
    proj = tmp({"settings.gradle": "rootProject.name = 'bbtg-real'\ninclude 'common', 'batch-app'\n",
                "common/build.gradle": "plugins { id 'java-library' }\ngroup = 'x'\nversion = '1.0'\n",
                "common/src/main/java/c/C.java": "package c; public class C { public static int v() { return 1; } }\n",
                "batch-app/build.gradle": "plugins { id 'java' }\nversion = '2.0'\ndependencies { implementation project(':common') }\n",
                "batch-app/src/main/java/a/A.java": "package a; public class A { public static int v() { return c.C.v(); } }\n"})
    before = {n: _sha(proj / n) for n in ("settings.gradle", "batch-app/build.gradle", "common/build.gradle")}
    amod = adapter.layout(proj, BuildOptions()).module("batch-app")
    step = adapter.package(proj, amod, "plain_jar", BuildOptions())
    argv = [gradle if step.argv[0] == "gradle" else step.argv[0]] + step.argv[1:] + ["--offline", "--no-daemon"]
    env = dict(os.environ, JAVA_HOME=_J17, PATH=_J17 + "/bin:" + os.environ.get("PATH", ""))
    proc = subprocess.run(argv, cwd=str(proj), env=env, capture_output=True, text=True, timeout=420)
    names = sorted(p.name for p in (proj / "batch-app/build/bbtg-lib").glob("*.jar")) if (proj / "batch-app/build/bbtg-lib").is_dir() else []
    cp = None
    if proc.returncode == 0:
        cp = adapter.runtime_classpath(proj, amod, BuildOptions(), True, runner=runner)
    after = {n: _sha(proj / n) for n in before}
    check(name, (proc.returncode, names, cp.app_artifact if cp else None, cp.lib_dir if cp else None, after == before, (proc.stdout + proc.stderr)[-300:] if proc.returncode else ""),
          (0, ["common-1.0.jar"], "batch-app/build/libs/batch-app-2.0.jar", "batch-app/build/bbtg-lib", True, ""))

    # 4d Task 23 (E2E-V3 재현): gradle 의 -D 는 Gradle JVM 프로퍼티다 — test_step 의 init script 가 테스트 JVM 으로 옮겨야 생성 테스트가 test.* 를 읽는다
    fname = "REQ-587a: gradle test_step forwards -D sys props (incl. JSON/space values) to the forked test JVM via init script — real gradle 9, SUT build files unchanged"
    fproj = tmp({"settings.gradle": "rootProject.name = 'bbtg-fwd'\n",
                 "build.gradle": ("plugins { id 'java' }\nrepositories { mavenLocal() }\n"
                                  "dependencies { testImplementation 'org.junit.jupiter:junit-jupiter:5.10.2'\n"
                                  "  testRuntimeOnly 'org.junit.platform:junit-platform-launcher:1.10.2' }\n"
                                  "test { useJUnitPlatform() }\n"),
                 "src/test/java/f/FwdTest.java": ("package f;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.assertEquals;\n"
                                                  "class FwdTest { @Test void sees() { assertEquals(\"rid1\", System.getProperty(\"test.run.id\"));\n"
                                                  "  assertEquals(\"[\\\"docker\\\", \\\"run\\\"]\", System.getProperty(\"test.batch.launch-argv\")); } }\n")})
    fbefore = {n: _sha(fproj / n) for n in ("settings.gradle", "build.gradle")}
    fmod = adapter.layout(fproj, BuildOptions()).module(".")
    from common_lib.coverage_tools import resolve_test_invocation as _rti
    fstep = adapter.test_step(fproj, fmod, "FwdTest", _rti(fproj, "FwdTest"), ["-Dtest.run.id=rid1", '-Dtest.batch.launch-argv=["docker", "run"]'], {}, BuildOptions())
    fargv = [gradle if fstep.argv[0] == "gradle" else fstep.argv[0]] + fstep.argv[1:] + ["--offline", "--no-daemon"]
    fproc = subprocess.run(fargv, cwd=str(fproj), env=env, capture_output=True, text=True, timeout=420)
    fxml = sorted((fproj / "build/test-results/test").glob("TEST-*.xml")) if (fproj / "build/test-results/test").is_dir() else []
    check(fname, (fproc.returncode, len(fxml), {n: _sha(fproj / n) for n in fbefore} == fbefore, (fproc.stdout + fproc.stderr)[-500:] if fproc.returncode else ""),
          (0, 1, True, ""))


def _multi_maven(tmp):
    return tmp({"pom.xml": _pom("parent", "<modules><module>batch-app</module><module>common</module></modules>", packaging="pom"),
                "batch-app/pom.xml": _pom("batch-app", parent="<parent><groupId>g</groupId><artifactId>parent</artifactId><version>1</version></parent>"),
                "common/pom.xml": _pom("common", parent="<parent><groupId>g</groupId><artifactId>parent</artifactId><version>1</version></parent>")})


def _multi(ctx):
    from common_lib.coverage_tools import resolve_test_invocation
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.gradle import GradleAdapter
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    root = _multi_maven(tmp)
    maven = MavenAdapter()
    module = maven.layout(root, BuildOptions()).module("batch-app")
    inv = resolve_test_invocation(root, "X,Y")
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — maven package",
          maven.package(root, module, "boot_fat_jar", BuildOptions()).argv, ["mvn", "-q", "-DskipTests", "-pl", "batch-app", "-am", "package"])
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — maven test",
          maven.test_step(root, module, "X,Y", inv, ["-Da=b"], {}, BuildOptions()).argv,
          ["mvn", "-pl", "batch-app", "-am", "test", "-Dtest=X,Y", "-Dsurefire.failIfNoSpecifiedTests=false", "-Da=b"])
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — maven copy-dependencies",
          maven.copy_deps_argv(root, module, BuildOptions()),
          # Task 18 실측: 패키징 없는 copy-dependencies 단독 reactor 는 형제 common 을 풀지 못한다 → 같은 reactor 에서 package 후 복사 (spec §3.5)
          ["mvn", "-q", "-DskipTests", "-pl", "batch-app", "-am", "package", "dependency:copy-dependencies", "-DincludeScope=runtime",
           "-DoutputDirectory=target/bbtg-lib"])
    calls = []

    def runner(cmd, cwd, timeout=900):
        calls.append((list(cmd), Path(cwd)))
        return 0, ""
    cp = maven.runtime_classpath(root, module, BuildOptions(), True, runner=runner)
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — maven runtime_classpath(resolve=True) runs copy-dependencies from the root",
          (cp.strategy, cp.lib_dir, [c for c in calls if "dependency:copy-dependencies" in c[0]][-1:]),
          ("copy_dependencies", "batch-app/target/bbtg-lib", [(maven.copy_deps_argv(root, module, BuildOptions()), root)]))
    _write(root, "mvnw", "#!/bin/sh\n")
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — maven uses ./mvnw when present",
          (maven.package(root, module, "boot_fat_jar", BuildOptions()).argv[0], maven.test_step(root, module, "X,Y", inv, [], {}, BuildOptions()).argv[0]),
          ("./mvnw", "./mvnw"))
    groot = _gradle_root(tmp, wrapper=True, files={"settings.gradle": "rootProject.name = 'multi'\ninclude 'batch-app'\n",
                                                   "batch-app/build.gradle": "plugins { id 'java' }\n"})
    gradle = GradleAdapter()
    gmod = gradle.layout(groot, BuildOptions()).module("batch-app")
    ginv = resolve_test_invocation(groot, "X,Y")
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — gradle package",
          (gradle.package(groot, gmod, "boot_fat_jar", BuildOptions()).argv, gradle.package(groot, gmod, "plain_jar", BuildOptions()).argv),
          (["./gradlew", "-q", ":batch-app:bootJar"], ["./gradlew", "-q", "--init-script", str(_INIT), ":batch-app:bbtgCopyRuntimeLibs"]))
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — gradle test",
          gradle.test_step(groot, gmod, "X,Y", ginv, ["-Da=b"], {}, BuildOptions()).argv,
          ["./gradlew", ":batch-app:test", "--rerun", "--tests", "X", "--tests", "Y", "-Da=b", "--init-script", str(_TEST_INIT), "-Dbbtg.test.forward=a"])
    check("REQ-604b: maven multi-module argv -pl batch-app -am for package and test, -Dsurefire.failIfNoSpecifiedTests=false; gradle :batch-app:bootJar / :batch-app:test — module paths carry the module prefix",
          ([str(p.relative_to(root)) for p in (maven.test_reports_dir(root, module, "r1"), maven.class_output_dirs(root, module)[0],
                                               maven.coverage_report_dir(root, module))],
           [str(p.relative_to(groot)) for p in (gradle.test_reports_dir(groot, gmod, "r1"), gradle.class_output_dirs(groot, gmod)[0],
                                                gradle.coverage_report_dir(groot, gmod))]),
          (["batch-app/target/surefire-reports", "batch-app/target/classes", "batch-app/target/site/server-coverage"],
           ["batch-app/build/test-results/test", "batch-app/build/classes/java/main", "batch-app/build/reports/server-coverage"]))


def _profiles(ctx):
    from common_lib.coverage_tools import resolve_test_invocation
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    prod = BuildOptions(maven_profiles=("prod",))
    maven = MavenAdapter()
    single = tmp({"pom.xml": _pom()})
    smod = maven.layout(single, prod).module(".")
    sinv = resolve_test_invocation(single, "X,Y")
    multi = _multi_maven(tmp)
    mmod = maven.layout(multi, prod).module("batch-app")
    minv = resolve_test_invocation(multi, "X,Y")
    check("REQ-599c: maven profile -Pprod in package/test argv",
          (maven.package(single, smod, "boot_fat_jar", prod).argv, maven.test_step(single, smod, "X,Y", sinv, ["-Da=b"], {}, prod).argv,
           maven.package(multi, mmod, "plain_jar", prod).argv, maven.test_step(multi, mmod, "X,Y", minv, [], {}, prod).argv,
           maven.copy_deps_argv(single, smod, prod)),
          (["mvn", "-q", "-DskipTests", "-Pprod", "package"], ["mvn", "test", "-pl", ".", "-Pprod", "-Dtest=X,Y", "-Da=b"],
           ["mvn", "-q", "-DskipTests", "-pl", "batch-app", "-am", "-Pprod", "package"],
           ["mvn", "-pl", "batch-app", "-am", "test", "-Pprod", "-Dtest=X,Y", "-Dsurefire.failIfNoSpecifiedTests=false"],
           ["mvn", "-q", "dependency:copy-dependencies", "-Pprod", "-DincludeScope=runtime", "-DoutputDirectory=target/bbtg-lib"]))
    tinv = resolve_test_invocation(single, "X,Y", test_task="maven:verify@prod")
    check("REQ-599c: maven profile -Pprod in package/test argv — profile from --test-task is not duplicated",
          maven.test_step(single, smod, "X,Y", tinv, [], {}, prod).argv, ["mvn", "verify", "-pl", ".", "-Pprod", "-Dtest=X,Y"])


def _secrets(ctx):
    from common_lib.coverage_tools import build_sys_props, resolve_test_invocation
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.gradle import GradleAdapter
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    props = build_sys_props("http://h:8080", "jdbc:mysql://h:13307/db", "u", "secret", password_env=True)
    env = {"BBTG_DB_PASSWORD": "secret"}
    cases = []
    single = tmp({"pom.xml": _pom()})
    multi = _multi_maven(tmp)
    groot = _gradle_root(tmp, wrapper=True, files={"settings.gradle": "include 'batch-app'\n", "batch-app/build.gradle": ""})
    for adapter, root, path in ((MavenAdapter(), single, "."), (MavenAdapter(), multi, "batch-app"), (GradleAdapter(), groot, "."),
                                (GradleAdapter(), groot, "batch-app")):
        module = adapter.layout(root, BuildOptions()).module(path)
        step = adapter.test_step(root, module, "X,Y", resolve_test_invocation(root, "X,Y"), props, env, BuildOptions())
        pkg = adapter.package(root, module, "boot_fat_jar", BuildOptions())
        cases.append(("secret" in " ".join(step.argv + pkg.argv), step.env.get("BBTG_DB_PASSWORD")))
    check("REQ-599d: no secret in any BuildStep argv (maven/gradle × single/multi); env carries BBTG_DB_PASSWORD",
          cases, [(False, "secret")] * 4)


def _maven_deps(ctx):
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    parent = _pom("parent", "<modules><module>app</module></modules>"
                  "<properties><spring.version>6.1.14</spring.version></properties>"
                  "<dependencyManagement><dependencies>"
                  "<dependency><groupId>org.springframework.batch</groupId><artifactId>spring-batch-core</artifactId><version>5.1.1</version></dependency>"
                  "<dependency><groupId>g</groupId><artifactId>managed-lib</artifactId><version>2.0</version></dependency>"
                  "<dependency><groupId>g</groupId><artifactId>unused-managed</artifactId><version>9.9</version></dependency>"
                  "<dependency><groupId>org.springframework</groupId><artifactId>spring-framework-bom</artifactId><version>${spring.version}</version>"
                  "<type>pom</type><scope>import</scope></dependency>"
                  "</dependencies></dependencyManagement>", packaging="pom")
    child = _pom("app", "<dependencies>"
                 "<dependency><groupId>org.springframework.batch</groupId><artifactId>spring-batch-core</artifactId></dependency>"
                 "<dependency><groupId>org.springframework</groupId><artifactId>spring-context</artifactId><version>${spring.version}</version></dependency>"
                 "<dependency><groupId>g</groupId><artifactId>managed-lib</artifactId></dependency>"
                 "<dependency><groupId>g</groupId><artifactId>ghost</artifactId><version>${x}</version></dependency>"
                 "</dependencies>",
                 parent="<parent><groupId>g</groupId><artifactId>parent</artifactId><version>1</version></parent>")
    root = tmp({"pom.xml": parent, "app/pom.xml": child})
    adapter = MavenAdapter()
    module = adapter.layout(root, BuildOptions()).module("app")
    deps = adapter.dependencies(root, module)
    check("REQ-599c: maven dependencies() resolves <properties>, parent, dependencyManagement; unresolved → \"\"",
          {k: deps.get(k) for k in ("spring-batch-core", "spring-context", "managed-lib", "ghost", "parent", "spring-framework-bom", "unused-managed")},
          {"spring-batch-core": "5.1.1", "spring-context": "6.1.14", "managed-lib": "2.0", "ghost": "", "parent": "1",
           "spring-framework-bom": "6.1.14", "unused-managed": None})
    boot = tmp({"pom.xml": _pom("b", "<build><plugins><plugin><groupId>org.springframework.boot</groupId>"
                                     "<artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build>",
                                parent="<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>"
                                       "<version>2.7.18</version><relativePath/></parent>")})
    bdeps = adapter.dependencies(boot, adapter.layout(boot, BuildOptions()).module("."))
    check("REQ-599c: maven dependencies() resolves <properties>, parent, dependencyManagement; unresolved → \"\" — external parent and plugins",
          (bdeps.get("spring-boot-starter-parent"), bdeps.get("spring-boot-maven-plugin")), ("2.7.18", ""))


def _gradle_deps(ctx):
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.gradle import GradleAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    build = ("plugins {\n  id 'java'\n  id 'org.springframework.boot' version '2.7.18'\n}\n"
             "ext { springBatchVersion = '4.3.10' }\n"
             "dependencies {\n"
             "  implementation \"org.springframework.batch:spring-batch-core:${springBatchVersion}\"\n"
             "  implementation \"org.springframework:spring-context:$springVersion\"\n"
             "  runtimeOnly('com.mysql:mysql-connector-j:8.3.0')\n"
             "  compileOnly 'org.projectlombok:lombok'\n"
             "  api group: 'org.quartz-scheduler', name: 'quartz', version: '2.3.2'\n"
             "  implementation platform('org.springframework.boot:spring-boot-dependencies:2.7.18')\n"
             "  implementation \"x:y:${undefinedVersion}\"\n"
             "  // implementation 'commented:out:1.0'\n"
             "}\n")
    root = tmp({"build.gradle": build, "gradle.properties": "springVersion=5.3.39\n"})
    adapter = GradleAdapter()
    deps = adapter.dependencies(root, adapter.layout(root, BuildOptions()).module("."))
    check("REQ-587b: gradle dependencies() literals and boot plugin version",
          {k: deps.get(k) for k in ("spring-boot", "spring-batch-core", "spring-context", "mysql-connector-j", "lombok", "quartz",
                                    "spring-boot-dependencies", "y", "out")},
          {"spring-boot": "2.7.18", "spring-batch-core": "4.3.10", "spring-context": "5.3.39", "mysql-connector-j": "8.3.0", "lombok": "",
           "quartz": "2.3.2", "spring-boot-dependencies": "2.7.18", "y": "", "out": None})
    kts = tmp({"build.gradle.kts": 'plugins {\n  java\n  id("org.springframework.boot") version "3.2.5"\n}\n'
                                   'dependencies { implementation("org.springframework.boot:spring-boot-starter-batch") }\n'})
    kdeps = adapter.dependencies(kts, adapter.layout(kts, BuildOptions()).module("."))
    check("REQ-587b: gradle dependencies() literals and boot plugin version — kts, versionless starter",
          (kdeps.get("spring-boot"), kdeps.get("spring-boot-starter-batch")), ("3.2.5", ""))


def _reasons(ctx):
    from common_lib.build_adapters import reasons
    check = ctx["check"]
    check("REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; reason() rejects unknown template — message list", reasons.BUILD_UNSUPPORTED_MESSAGES, EXPECTED_MESSAGES)
    check("REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; reason() rejects unknown template — reason() rejects unknown",
          (_err(lambda: reasons.reason("build_unsupported: made up")) or "").startswith("AssertionError"), True)
    check("REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; reason() rejects unknown template — reason() formats listed templates",
          (reasons.reason(reasons.BOOT_REQUIRES_MAVEN_OR_GRADLE, "ant"), reasons.reason(reasons.TOOL_JDK_TOO_OLD, 11, 17),
           reasons.reason(reasons.NO_BUILD_FILE)),
          ("build_unsupported: boot app requires maven or gradle (ant)", "build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)",
           "build_unsupported: no build file"))
    check("REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; reason() rejects unknown template — TEST_LIBS_UNAVAILABLE literal (P-3)",
          (reasons.TEST_LIBS_UNAVAILABLE, reasons.TEST_LIBS_UNAVAILABLE in reasons.BUILD_UNSUPPORTED_MESSAGES, "%" in reasons.TEST_LIBS_UNAVAILABLE),
          ("build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)", True, False))
    check("REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; reason() rejects unknown template — WARNINGS", reasons.WARNINGS, EXPECTED_WARNINGS)
    check("REQ-599a: reasons.BUILD_UNSUPPORTED_MESSAGES enumerates spec §3~§4 texts; reason() rejects unknown template — build_unsupported: prefix",
          [m for m in reasons.BUILD_UNSUPPORTED_MESSAGES if not m.startswith("build_unsupported: ")], [])


def _no_build_file_alignment(ctx):
    from common_lib import source_layout as sl
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.gradle import GradleAdapter
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    empty = tmp()
    check("REQ-599a: source_layout / adapter layout without build file → build_unsupported: no build file (closed list)",
          (_err(lambda: sl.maven_layout(empty)), _err(lambda: sl.gradle_layout(empty)),
           _err(lambda: MavenAdapter().layout(empty, BuildOptions())), _err(lambda: GradleAdapter().layout(empty, BuildOptions()))),
          ("LayoutError: build_unsupported: no build file", "LayoutError: build_unsupported: no build file",
           "BuildUnsupported: build_unsupported: no build file", "BuildUnsupported: build_unsupported: no build file"))


def _broken_pom(ctx):
    from common_lib import source_layout as sl
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    root = tmp({"pom.xml": "<project><unclosed></project>"})
    adapter = MavenAdapter()
    module = sl.single_module("maven", root, "x").module(".")
    want = "BuildUnsupported: build_unsupported: maven pom unreadable: pom.xml"
    check("REQ-599a: broken pom.xml → layout/dependencies/java_release/package-prediction raise BuildUnsupported (closed-list wording)",
          (_err(lambda: adapter.layout(root, BuildOptions())), _err(lambda: adapter.dependencies(root, module)),
           _err(lambda: adapter.java_release(root, module, BuildOptions())),
           _err(lambda: adapter.runtime_classpath(root, module, BuildOptions(), False))),
          (want, want, want, want))
    check("REQ-599a: source_layout pom unreadable message is in the closed list",
          _err(lambda: sl.maven_layout(root)), "LayoutError: build_unsupported: maven pom unreadable: pom.xml")
    warnings = []
    agg = tmp({"pom.xml": _pom("p", packaging="pom")})
    check("REQ-599a: module pom missing → no build file + maven_module_missing warning naming the module",
          (_err(lambda: sl._maven_module(agg, "gone", warnings)), warnings),
          ("LayoutError: build_unsupported: no build file", ["maven_module_missing: gone"]))


def _classpath(ctx):
    from common_lib.build_adapters.base import BuildOptions, ClasspathResult, app_artifact_path
    from common_lib.build_adapters.gradle import GradleAdapter
    from common_lib.build_adapters.maven import MavenAdapter
    check, tmp = ctx["check"], ctx["tmp"]
    maven = MavenAdapter()
    single = tmp({"pom.xml": _pom()})
    multi = _multi_maven(tmp)
    scp = maven.runtime_classpath(single, maven.layout(single, BuildOptions()).module("."), BuildOptions(), False)
    mcp = maven.runtime_classpath(multi, maven.layout(multi, BuildOptions()).module("batch-app"), BuildOptions(), False)
    check("REQ-599a: runtime_classpath(resolve=False) lib_dir \"target/bbtg-lib\" for module \".\" and \"batch-app/target/bbtg-lib\" for module batch-app — lib_dir",
          (scp.strategy, scp.lib_dir, mcp.lib_dir, scp.checks.get("resolved")), ("copy_dependencies", "target/bbtg-lib", "batch-app/target/bbtg-lib", False))
    check("REQ-599a: runtime_classpath(resolve=False) lib_dir \"target/bbtg-lib\" for module \".\" and \"batch-app/target/bbtg-lib\" for module batch-app — predicted app jar (R-22)",
          (scp.app_artifact, mcp.app_artifact), ("target/app-1.jar", "batch-app/target/batch-app-1.jar"))
    groot = _gradle_root(tmp, wrapper=True, files={"settings.gradle": "include 'batch-app'\n", "batch-app/build.gradle": ""})
    gradle = GradleAdapter()
    check("REQ-599a: runtime_classpath(resolve=False) lib_dir \"target/bbtg-lib\" for module \".\" and \"batch-app/target/bbtg-lib\" for module batch-app — gradle build/bbtg-lib",
          (gradle.runtime_classpath(groot, gradle.layout(groot, BuildOptions()).module("."), BuildOptions(), False).lib_dir,
           gradle.runtime_classpath(groot, gradle.layout(groot, BuildOptions()).module("batch-app"), BuildOptions(), False).lib_dir),
          ("build/bbtg-lib", "batch-app/build/bbtg-lib"))
    check("REQ-599a: runtime_classpath(resolve=False) lib_dir \"target/bbtg-lib\" for module \".\" and \"batch-app/target/bbtg-lib\" for module batch-app — app_artifact_path",
          (app_artifact_path(single, ClasspathResult("copy_dependencies", "target/a.jar", None)), app_artifact_path(single, ClasspathResult("x", None, None))),
          (single / "target/a.jar", None))


def _copy_artifacts(ctx):
    from common_lib.build_adapters import maven as maven_mod
    check, tmp = ctx["check"], ctx["tmp"]
    dest = tmp() / "lib"
    calls = []

    def runner(cmd, cwd, timeout=900):
        calls.append(list(cmd))
        return 0, ""
    got = maven_mod.copy_artifacts(["org.junit.platform:junit-platform-console-standalone:1.10.2"], dest, runner=runner)
    check("REQ-599c: maven.copy_artifacts argv per coordinate + returned paths (R-29, runner injected)",
          (calls, got), ([["mvn", "-q", "dependency:copy", "-Dartifact=org.junit.platform:junit-platform-console-standalone:1.10.2",
                           "-DoutputDirectory=%s" % dest]], [dest / "junit-platform-console-standalone-1.10.2.jar"]))
    original = maven_mod.shutil.which
    maven_mod.shutil.which = lambda name: None
    try:
        missing = _err(lambda: maven_mod.copy_artifacts(["a:b:1"], dest))
    finally:
        maven_mod.shutil.which = original
    check("REQ-599c: maven.copy_artifacts without mvn → TEST_LIBS_UNAVAILABLE",
          missing, "BuildUnsupported: build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)")


def _fixture_parity(ctx):
    from common_lib.build_adapters import registry
    from common_lib.coverage_tools import detect_build_system
    check = ctx["check"]
    markers = ("pom.xml", "build.gradle", "build.gradle.kts", "gradlew", "mvnw")
    roots = set()
    for marker in markers:
        for found in (_REPO / "tests").rglob(marker):
            rel = found.relative_to(_REPO / "tests").parts
            if any(p in ("target", "build", ".bbtg", "node_modules") for p in rel[:-1]):
                continue
            roots.add(found.parent)
    mismatched = [(str(r.relative_to(_REPO)), registry.classify(r)["build"], detect_build_system(r)) for r in sorted(roots)
                  if registry.classify(r)["build"] != detect_build_system(r)]
    check("REQ-599c: classify(root)[\"build\"] == coverage_tools.detect_build_system(root) for every maven/gradle fixture under tests/",
          (len(roots) > 40, mismatched), (True, []))


def _import_graph(ctx):
    check = ctx["check"]
    pkg = _COMMON / "build_adapters"
    check("REQ-599b: build_adapters/__init__.py is empty (P-6 a)", (pkg / "__init__.py").read_text(encoding="utf-8").strip(), "")
    reasons_tree = ast.parse((pkg / "reasons.py").read_text(encoding="utf-8"))
    check("REQ-599b: reasons.py imports nothing from common_lib (P-6 d)",
          [n.module for n in ast.walk(reasons_tree) if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("common_lib")]
          + [a.name for n in ast.walk(reasons_tree) if isinstance(n, ast.Import) for a in n.names if a.name.startswith("common_lib")], [])
    top = []
    for name in ("base.py", "maven.py", "gradle.py", "ant.py", "eclipse.py", "registry.py"):
        tree = ast.parse((pkg / name).read_text(encoding="utf-8"))
        for node in tree.body:
            mods = [node.module or ""] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names] if isinstance(node, ast.Import) else []
            top += ["%s: %s" % (name, m) for m in mods if "runtime_adapters" in m]
    check("REQ-599b: build_adapters modules do not import runtime_adapters at module top (P-6 b)", top, [])
    first = ["common_lib.runtime_adapters.base", "common_lib.build_adapters.registry"]
    for extra in ("java_level", "toolchain", "build_cli"):
        if (_COMMON / (extra + ".py")).is_file():
            first.append("common_lib." + extra)
    results = []
    for order in (first, [first[1], first[0]] + first[2:]):
        code = "import sys; sys.path.insert(0, %r)\n" % str(_SKILLS) + "".join("import %s\n" % m for m in order) + \
               "from common_lib.runtime_adapters.base import COPY_DEPS\nprint(COPY_DEPS[2])\n"
        proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
        results.append((proc.returncode, proc.stdout.strip(), proc.stderr.strip()[-300:]))
    check("REQ-599b: clean-process imports succeed in both orders (runtime_adapters.base first / build_adapters.registry first) (P-6 e)",
          results, [(0, "dependency:copy-dependencies", "")] * 2)


def _build_cli(ctx):
    """Task 14: 공통 인자 모듈 — 플래그 집합 = spec §10.1(실행기 고유 --skip-package 제외), K=V 반복 → dict·쌍, R-12 --layout."""
    import argparse
    import json
    check, tmp = ctx["check"], ctx["tmp"]
    from common_lib import build_cli
    from common_lib.build_adapters.base import FLAG_TO_FIELD, BuildOptions
    parser = argparse.ArgumentParser()
    build_cli.add_build_args(parser)
    flags = sorted(o for a in parser._actions for o in a.option_strings if o.startswith("--") and o != "--help")
    check("REQ-599a: add_build_args flag names == spec §10.1 list (FLAG_TO_FIELD keys + --layout)", flags, sorted(list(FLAG_TO_FIELD) + ["--layout"]))
    args = parser.parse_args(["--build", "ant", "--maven-profile", "a", "--maven-profile", "b", "--ant-property", "x=1", "--ant-property", "y=a=b",
                              "--eclipse-var", "LIB=/opt/lib", "--eclipse-userlib", "SPRING=/opt/spring", "--eclipse-userlib", "X=/x",
                              "--java-release", "8", "--boot-major", "2", "--module", "batch-app", "--test-root", "bbtg-test/java"])
    opts = build_cli.build_options(args)
    check("REQ-599a: build_options maps repeated K=V into dicts (eclipse) / ordered pairs (ant), profiles tuple, ints",
          (isinstance(opts, BuildOptions), opts.build, opts.maven_profiles, opts.ant_properties, opts.eclipse_vars, opts.eclipse_userlibs,
           opts.java_release, opts.boot_major, opts.module, opts.test_root, opts.run_id, opts.dialect),
          (True, "ant", ("a", "b"), (("x", "1"), ("y", "a=b")), {"LIB": "/opt/lib"}, {"SPRING": "/opt/spring", "X": "/x"}, 8, 2, "batch-app",
           "bbtg-test/java", None, "mysql"))
    check("REQ-599a: build_options on empty args == BuildOptions() defaults",
          build_cli.build_options(parser.parse_args([])), BuildOptions())
    bad = []
    for argv in (["--ant-property", "novalue"], ["--boot-major", "4"], ["--build", "sbt"], ["--java-release", "x"]):
        try:
            argparse_err = argparse.ArgumentParser()
            build_cli.add_build_args(argparse_err)
            argparse_err.error = lambda msg: (_ for _ in ()).throw(ValueError(msg))
            argparse_err.parse_args(argv)
            bad.append(argv)
        except ValueError:
            pass
    check("REQ-599a: invalid K=V / --boot-major / --build / --java-release rejected by argparse", bad, [])
    # R-12: --layout 없음 → <root>/.bbtg/artifacts/test-env/runtime.json 의 modules (module 이 있으면 그 모듈만), 없으면 None
    root = tmp()
    check("REQ-589c: layout_from_args → None without --layout and without runtime.json", build_cli.layout_from_args(root, parser.parse_args([])), None)
    mod = {"path": "batch-app", "name": "batch-app", "source_roots": ["src/java"], "resource_roots": ["src/res"], "test_source_root": "src/test/java",
           "test_resource_root": "src/test/resources", "output_dir": "target/classes", "java_release": 11, "packaging": "jar"}
    agg = dict(mod, path=".", name="parent", source_roots=["src/main/java"], resource_roots=["src/main/resources"], packaging="pom")
    rt = root / ".bbtg" / "artifacts" / "test-env" / "runtime.json"
    rt.parent.mkdir(parents=True)
    rt.write_text(json.dumps({"build": "maven", "modules": [agg, mod], "module": "batch-app"}), encoding="utf-8")
    auto = build_cli.layout_from_args(root, parser.parse_args([]))
    other = root / "other.json"
    other.write_text(json.dumps({"build": "maven", "modules": [agg, mod]}), encoding="utf-8")
    explicit = build_cli.layout_from_args(root, parser.parse_args(["--layout", str(other)]))
    check("REQ-589c: layout_from_args auto-reads runtime.json modules restricted to its module; explicit --layout keeps all modules",
          ([m.path for m in auto.modules] if auto else None, auto.modules[0].source_roots if auto else None,
           [m.path for m in explicit.modules] if explicit else None),
          (["batch-app"], ("src/java",), [".", "batch-app"]))
    norm = build_cli.layout_from_args(root, parser.parse_args(["--layout", str(other), "--module", "./batch-app/"]))
    check("REQ-589c: layout_from_args normalises --module (./batch-app/ → batch-app)", [m.path for m in norm.modules] if norm else None, ["batch-app"])
    try:
        build_cli.layout_from_args(root, parser.parse_args(["--layout", str(other), "--module", "nope"]))
        missing = "no error"
    except ValueError as exc:
        missing = str(exc)
    check("REQ-589c: layout_from_args unknown --module → ValueError listing module paths", missing,
          "--module nope is not in the layout (modules: ., batch-app)")




def _gradle_empty_lib(ctx):
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.gradle import GradleAdapter
    check, tmp, skips = ctx["check"], ctx["tmp"], ctx["skips"]
    adapter = GradleAdapter()
    name = "REQ-587b: dependency-free module → build/bbtg-lib still exists (empty) after runtime_classpath(resolve=True), real gradle"
    gradle = shutil.which("gradle")
    if not gradle or not Path(_J17).is_dir():
        skips.append((name, "host gradle or J17 missing"))
        return
    proj = tmp({"settings.gradle": "rootProject.name = 'nodeps'\n", "build.gradle": "plugins { id 'java' }\nversion = '1.0'\n",
                "src/main/java/a/A.java": "package a; public class A { }\n"})
    module = adapter.layout(proj, BuildOptions()).module(".")
    env = dict(os.environ, JAVA_HOME=_J17, PATH=_J17 + "/bin:" + os.environ.get("PATH", ""))

    def runner(cmd, cwd, timeout=900):
        argv = [gradle if cmd[0] == "gradle" else cmd[0]] + list(cmd[1:]) + ["--offline", "--no-daemon"]
        proc = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=420)
        return proc.returncode, proc.stdout + proc.stderr
    cp = adapter.runtime_classpath(proj, module, BuildOptions(), True, runner=runner)
    lib = proj / "build" / "bbtg-lib"
    check(name, (cp.app_artifact, cp.lib_dir, lib.is_dir(), list(lib.iterdir()) if lib.is_dir() else None), ("build/libs/nodeps-1.0.jar", "build/bbtg-lib", True, []))


def _real_runner(tool, env, log):
    """실제 mvn·gradle 실행 runner — mvn 은 -o(offline), gradle 은 --offline --no-daemon 을 붙인다. log 에 (argv, rc) 를 남긴다."""
    def runner(cmd, cwd, timeout=900):
        if Path(str(cmd[0])).name not in ("mvn", "gradle"):          # jar_checks 의 jdeps 등 다른 도구는 그대로
            proc = subprocess.run(list(cmd), cwd=str(cwd), env=env, capture_output=True, text=True, timeout=600)
            return proc.returncode, proc.stdout + proc.stderr
        argv = [tool] + list(cmd[1:]) + (["-o"] if Path(tool).name == "mvn" else ["--offline", "--no-daemon"])
        proc = subprocess.run(argv, cwd=str(cwd), env=env, capture_output=True, text=True, timeout=600)
        log.append((list(cmd), proc.returncode))
        return proc.returncode, proc.stdout + proc.stderr
    return runner


def _multi_real(ctx):
    """Task 18: 실제 fixture(tests/variants/multimodule·multimodule-gradle 사본)에서 모듈 범위 argv·산출물·실 도구 실행."""
    from common_lib.coverage_tools import resolve_test_invocation
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.gradle import GradleAdapter
    from common_lib.build_adapters.maven import MavenAdapter
    from common_lib.selftest_parts import mm_fixture
    from common_lib.startup_probe import find_app_jar
    check, tmp, skips = ctx["check"], ctx["tmp"], ctx["skips"]
    maven = MavenAdapter()
    mm = mm_fixture.materialize(tmp() / "mm")
    layout = maven.layout(mm, BuildOptions())
    bmod, cmod = layout.module("batch-app"), layout.module("cron-app")
    inv = resolve_test_invocation(mm, "NoSuchTest")
    tstep = maven.test_step(mm, bmod, "NoSuchTest", inv, ["-Dbbtg.x=1"], {}, BuildOptions())
    check("REQ-604b: maven multi-module test argv = [mvn, -pl, batch-app, -am, test, -Dtest=…, -Dsurefire.failIfNoSpecifiedTests=false] + props",
          (tstep.argv, tstep.cwd), (["mvn", "-pl", "batch-app", "-am", "test", "-Dtest=NoSuchTest", "-Dsurefire.failIfNoSpecifiedTests=false", "-Dbbtg.x=1"], mm))
    # 루트 target/ 에 더 새로운 jar 를 두어도 모듈 범위 탐색은 <module>/target 만 본다
    _write(mm, "batch-app/target/batch-app-1.0.0-SNAPSHOT.jar", "app")
    _write(mm, "target/zzz-root-9.jar", "root")
    os.utime(str(mm / "target/zzz-root-9.jar"), (4102444800, 4102444800))
    found = find_app_jar(mm, module=bmod)
    cron_found = find_app_jar(mm, module=cmod)
    check("REQ-604b: app artifact resolved under <module>/target only (root target ignored)",
          (str(found.relative_to(mm)) if found else None, cron_found, maven.runtime_classpath(mm, bmod, BuildOptions(), False).app_artifact,
           maven._find_jar(mm, bmod, None), maven._find_jar(mm, cmod, None)),
          ("batch-app/target/batch-app-1.0.0-SNAPSHOT.jar", None, "batch-app/target/batch-app-1.0.0-SNAPSHOT.jar",
           "batch-app/target/batch-app-1.0.0-SNAPSHOT.jar", None))
    check("REQ-604b: maven multi-module copy-dependencies runs package in the same reactor (-DskipTests -pl batch-app -am package dependency:copy-dependencies)",
          maven.copy_deps_argv(mm, bmod, BuildOptions()),
          ["mvn", "-q", "-DskipTests", "-pl", "batch-app", "-am", "package", "dependency:copy-dependencies", "-DincludeScope=runtime",
           "-DoutputDirectory=target/bbtg-lib"])
    env = dict(os.environ, JAVA_HOME=_J17, PATH=_J17 + "/bin:" + os.environ.get("PATH", ""))
    mvn = shutil.which("mvn")
    names = ("REQ-604b: real mvn -pl batch-app -am test -Dtest=NoSuchTest passes with failIfNoSpecifiedTests=false on tests/variants/multimodule copy",
             "REQ-604b: real mvn package + runtime_classpath(resolve=True) on multimodule copy → batch-app/target/bbtg-lib has sibling common jar, app_artifact under batch-app/target")
    if not mvn or not Path(_J17).is_dir():
        skips.extend((n, "host mvn or J17 missing") for n in names)
    else:
        real = mm_fixture.materialize(tmp() / "mm-real")
        log = []
        runner = _real_runner(mvn, env, log)
        rlay = maven.layout(real, BuildOptions())
        rmod = rlay.module("batch-app")
        step = maven.test_step(real, rmod, "NoSuchTest", resolve_test_invocation(real, "NoSuchTest"), [], {}, BuildOptions())
        rc, out = runner(step.argv, real)
        bare = [a for a in step.argv if a != "-Dsurefire.failIfNoSpecifiedTests=false"]
        rc_bare, _ = runner(bare, real)
        check(names[0], (rc, rc_bare != 0, out[-400:] if rc else ""), (0, True, ""))
        prc, pout = runner(maven.package(real, rmod, "plain_jar", BuildOptions()).argv, real)
        try:
            cp = maven.runtime_classpath(real, rmod, BuildOptions(), True, runner=runner)
            got = (cp.strategy, cp.app_artifact, cp.lib_dir, "common-1.0.0-SNAPSHOT.jar" in [p.name for p in (real / "batch-app/target/bbtg-lib").glob("*.jar")],
                   (real / "batch-app/target/bbtg-lib/spring-batch-core-4.3.10.jar").is_file())
        except Exception as exc:  # noqa: BLE001
            got = ("%s: %s" % (type(exc).__name__, str(exc)[-300:]),)
        check(names[1], (prc, got), (0, ("copy_dependencies", "batch-app/target/batch-app-1.0.0-SNAPSHOT.jar", "batch-app/target/bbtg-lib", True, True)))
    # Gradle — :batch-app:bbtgCopyRuntimeLibs(형제 :common jar 복사) + :batch-app:test
    gname = "REQ-589b: gradle multi-module :batch-app:test and :batch-app:bbtgCopyRuntimeLibs copy sibling common jar"
    gradle = shutil.which("gradle")
    if not gradle or not Path(_J17).is_dir():
        skips.append((gname, "host gradle or J17 missing"))
        return
    gadapter = GradleAdapter()
    mmg = mm_fixture.materialize(tmp() / "mmg", gradle=True)
    before = {n: _sha(mmg / n) for n in ("settings.gradle", "build.gradle", "batch-app/build.gradle", "cron-app/build.gradle")}
    gmod = gadapter.layout(mmg, BuildOptions()).module("batch-app")
    glog = []
    grunner = _real_runner(gradle, env, glog)
    try:
        gcp = gadapter.runtime_classpath(mmg, gmod, BuildOptions(), True, runner=grunner)
        gres = (gcp.app_artifact, gcp.lib_dir)
    except Exception as exc:  # noqa: BLE001
        gres = ("%s: %s" % (type(exc).__name__, str(exc)[-300:]),)
    libs = sorted(p.name for p in (mmg / "batch-app/build/bbtg-lib").glob("*.jar")) if (mmg / "batch-app/build/bbtg-lib").is_dir() else []
    gstep = gadapter.test_step(mmg, gmod, "NoSuchTest", resolve_test_invocation(mmg, "NoSuchTest"), [], {}, BuildOptions())
    grc, gout = grunner(gstep.argv, mmg)
    check(gname, ([c[0][-1] for c in glog[:1]], gres, "common-1.0.0-SNAPSHOT.jar" in libs, "spring-batch-core-4.3.10.jar" in libs, gstep.argv[1], grc,
                  gout[-400:] if grc else "", {n: _sha(mmg / n) for n in before} == before),
          ([":batch-app:bbtgCopyRuntimeLibs"], ("batch-app/build/libs/batch-app-1.0.0-SNAPSHOT.jar", "batch-app/build/bbtg-lib"), True, True,
           ":batch-app:test", 0, "", True))


# ───────────────────────── Ant (Task 19, spec §4.2·§4.3·§4.6) ─────────────────────────

_ANT_JAR_XML = ('<project name="demo" default="jar" basedir=".">\n'
                '  <property name="build.dir" value="build"/>\n'
                '  <path id="cp"><fileset dir="lib" includes="*.jar"/></path>\n'
                '  <target name="clean"><delete dir="${build.dir}"/></target>\n'
                '  <target name="compile"><javac srcdir="src" destdir="${build.dir}/classes" release="8" classpathref="cp"/></target>\n'
                '  <target name="jar" depends="compile"><jar destfile="${build.dir}/demo.jar" basedir="${build.dir}/classes"/></target>\n'
                '</project>\n')


def _ant_value(fn):
    """실행 결과 또는 예외 문자열 — red 단계에서 import 실패도 개별 검사 실패로 보이게."""
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return "EXC %s: %s" % (type(exc).__name__, exc)


def _ant_env(path_dirs, ant_home=None):
    """os.environ 의 PATH·ANT_HOME 을 잠시 바꾼다 (복원 함수 반환)."""
    saved = {k: os.environ.get(k) for k in ("PATH", "ANT_HOME")}
    os.environ["PATH"] = os.pathsep.join(str(d) for d in path_dirs)
    if ant_home is None:
        os.environ.pop("ANT_HOME", None)
    else:
        os.environ["ANT_HOME"] = str(ant_home)

    def restore():
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return restore


def _fake_ant_dir(base):
    bindir = Path(base) / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    script = bindir / "ant"
    script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    script.chmod(0o755)
    return bindir


def _rel(root, path):
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return str(path)


def _ant(ctx):
    check, tmp = ctx["check"], ctx["tmp"]
    from common_lib.build_adapters import registry
    from common_lib.build_adapters.base import BuildOptions

    def am():
        from common_lib.build_adapters import ant_model
        return ant_model

    def adapter():
        from common_lib.build_adapters.ant import AntAdapter
        return AntAdapter()

    # 1. 속성 불변 규칙
    root = tmp({"build.xml": '<project name="p" default="t">\n'
                             '  <property name="a" value="first"/>\n  <property name="a" value="second"/>\n'
                             '  <property file="p.properties"/>\n  <property name="c" value="xml"/>\n'
                             '  <target name="init"><property name="b" value="init"/><property name="d" value="init"/></target>\n'
                             '  <target name="t" depends="init"/>\n</project>\n',
                "p.properties": "# comment\na=file\nb = file\n"})
    check("REQ-597b: property immutability (first definition wins, -D highest)",
          _ant_value(lambda: (lambda m: tuple(m.properties.get(k) for k in "abcd"))(am().parse(root / "build.xml", {"c": "cli"}))),
          ("first", "file", "cli", "init"))

    # 2. <import file> 깊이
    root = tmp({"build.xml": '<project name="p"><import file="a.xml"/><target name="t0"/></project>',
                "a.xml": '<project name="a"><import file="sub/b.xml"/><target name="t1"/></project>',
                "sub/b.xml": '<project name="b"><include file="c.xml"/><target name="t2"/></project>',
                "sub/c.xml": '<project name="c"><import file="d.xml"/><target name="t3"/></project>',
                "sub/d.xml": '<project name="d"><target name="t4"/></project>'})
    check("REQ-597b: <import file> depth 3 merges targets; depth 4 ignored",
          _ant_value(lambda: (lambda m: (sorted(m.targets), len(m.imports)))(am().parse(root / "build.xml", {}))),
          (["t0", "t1", "t2", "t3"], 3))

    # 3. depends 폐포
    root = tmp({"build.xml": '<project name="p"><target name="a" depends="b, c"/><target name="b" depends="d"/>'
                             '<target name="c" depends="d"/><target name="d"/></project>'})
    check("REQ-597b: depends closure order", _ant_value(lambda: am().closure(am().parse(root / "build.xml", {}), "a")), ["d", "b", "c", "a"])

    # 4. select_target 5분기
    def sel(xml, explicit=None):
        directory = tmp({"build.xml": xml})
        return _ant_value(lambda: am().select_target(am().parse(directory / "build.xml", {}), explicit))
    compile_t = '<target name="compile"><javac srcdir="src" destdir="build/classes"/></target>'
    several = ('<target name="jar2" depends="compile"><jar destfile="b.jar"/></target>'
               '<target name="jar1" depends="compile"><jar destfile="a.jar"/></target>')
    check("REQ-597b: select_target 5-way — explicit; single jar target; no jar → single javac target; several → default if among them; otherwise ambiguous reason with sorted candidates",
          (sel('<project name="p">%s<target name="x"/></project>' % compile_t, "x"),
           sel('<project name="p"><target name="clean"/>%s<target name="jar" depends="compile"><jar destfile="a.jar"/></target></project>' % compile_t),
           sel('<project name="p"><target name="clean"/>%s</project>' % compile_t),
           sel('<project name="p" default="jar2">%s%s</project>' % (compile_t, several)),
           sel('<project name="p" default="clean"><target name="clean"/>%s%s</project>' % (compile_t, several))),
          ("x", "jar", "compile", "jar2",
           "EXC BuildUnsupported: build_unsupported: ant target ambiguous (candidates: jar1, jar2; use --ant-target)"))

    # 5. 산출물
    jar_root = tmp({"build.xml": _ANT_JAR_XML})
    cls_root = tmp({"build.xml": '<project name="p" default="all">'
                                 '<target name="compile"><javac srcdir="src" destdir="build/classes"/></target>'
                                 '<target name="compile-tests" depends="compile"><javac srcdir="test" destdir="build/test-classes"/></target>'
                                 '<target name="all" depends="compile, compile-tests"/></project>'})

    def art(directory, target):
        m = am()
        model = m.parse(directory / "build.xml", {})
        kind, path = m.artifact(model, target)
        return kind, _rel(directory, path), _rel(directory, m.javac_of(model, target).destdir)
    check("REQ-597b: artifact jar destfile / classes destdir; test javac excluded",
          (_ant_value(lambda: art(jar_root, "jar")), _ant_value(lambda: art(cls_root, "all"))),
          (("jar", "build/demo.jar", "build/classes"), ("classes", "build/classes", "build/classes")))

    # 6. classpath_entries
    cp_root = tmp({"build.xml": '<project name="p" default="compile">'
                                '<path id="base"><fileset dir="lib" includes="*.jar" excludes="skip*.jar"/></path>'
                                '<path id="cp"><pathelement location="extra/x.jar"/><path refid="base"/><pathelement location="lib/a.jar"/></path>'
                                '<target name="compile"><javac srcdir="src" destdir="build/classes" classpath="extra/y.jar" classpathref="cp">'
                                '<classpath><pathelement path="extra/z.jar"/></classpath></javac></target></project>',
                   "lib/a.jar": "", "lib/b.jar": "", "lib/skip-1.jar": "", "lib/sub/c.jar": "", "extra/x.jar": "", "extra/y.jar": "",
                   "extra/z.jar": ""})

    def cpe():
        m = am()
        model = m.parse(cp_root / "build.xml", {})
        return [_rel(cp_root, p) for p in m.classpath_entries(model, m.javac_of(model, "compile"), cp_root)]
    check("REQ-597b: classpath_entries glob after build (fileset includes/excludes, pathelement, refid), declaration order, duplicate once",
          _ant_value(cpe), ["extra/y.jar", "extra/x.jar", "lib/a.jar", "lib/b.jar", "extra/z.jar"])

    # 7. ${env.X} 미해석
    env_root = tmp({"build.xml": '<project name="p" default="jar"><property environment="env"/>'
                                 '<target name="compile"><javac srcdir="src" destdir="build/classes"/></target>'
                                 '<target name="jar" depends="compile"><jar destfile="${env.X}/app.jar"/></target></project>'})
    check("REQ-597b: unresolved ${env.X} in destfile → build_unsupported: ant property unresolved: env.X",
          _err(lambda: adapter().layout(env_root, BuildOptions())), "BuildUnsupported: build_unsupported: ant property unresolved: env.X")

    # 8. Java 수준
    def rel_of(release=None, target=None, source=None, props=None):
        m = am()
        return m.java_release(m.JavacTask((), "", (), (), release, target, source), props or {})
    check("REQ-600a: java_release release>target>source>ant.build.javac.target (\"1.8\"→8)",
          _ant_value(lambda: (rel_of("11", "1.8", "1.7"), rel_of(None, "1.8", "11"), rel_of(None, None, "1.7"),
                              rel_of(props={"ant.build.javac.target": "1.8", "ant.build.javac.source": "11"}),
                              rel_of(props={"ant.build.javac.source": "1.8"}), rel_of())),
          (11, 8, 7, 8, 8, None))

    # 9·10. ant 실행 파일 · package argv
    empty_dir = tmp()
    restore = _ant_env([empty_dir])
    try:
        got9 = (_err(lambda: adapter().package(jar_root, adapter().layout(jar_root, BuildOptions()).module("."), "plain_jar", BuildOptions())),
                _err(lambda: adapter().ant_executable({"PATH": str(empty_dir)})))
    finally:
        restore()
    want9 = "BuildUnsupported: build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)"
    check("REQ-597c: ant not found → build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)", got9, (want9, want9))

    fake_bin = _fake_ant_dir(tmp())
    fake_jdk = tmp()
    (fake_jdk / "bin").mkdir()
    ant_home = tmp()
    _fake_ant_dir(ant_home)

    def pkg(directory, opts, path_dirs, home=None):
        restore_env = _ant_env(path_dirs, home)
        try:
            a = adapter()
            step = a.package(directory, a.layout(directory, opts).module("."), "plain_jar", opts)
            return step.argv, step.cwd == directory, (step.env or {}).get("JAVA_HOME"), (step.env or {}).get("PATH", "").split(os.pathsep)[0]
        finally:
            restore_env()
    opts10 = BuildOptions(ant_properties=(("k", "v"),), build_java_home=str(fake_jdk))
    check("REQ-597a: package argv [ant, -noinput, -buildfile, build.xml, -Dk=v, jar] with build JDK env",
          (_ant_value(lambda: pkg(jar_root, opts10, [fake_bin])),
           _ant_value(lambda: pkg(jar_root, BuildOptions(ant_target="compile"), [empty_dir], ant_home)[0])),
          ((["ant", "-noinput", "-buildfile", "build.xml", "-Dk=v", "jar"], True, str(fake_jdk), str(fake_jdk / "bin")),
           [str(ant_home / "bin" / "ant"), "-noinput", "-buildfile", "build.xml", "compile"]))

    # 11. 순서 보존 lib
    ol_root = tmp({"build.xml": '<project name="p" default="jar">'
                                '<path id="cp"><pathelement location="lib/a.jar"/><fileset dir="lib2" includes="*.jar"/>'
                                '<pathelement location="extra-classes"/><pathelement location="other/a.jar"/>'
                                '<pathelement location="lib/a.jar"/></path>'
                                '<target name="compile"><javac srcdir="src" destdir="build/classes" classpathref="cp"/></target>'
                                '<target name="jar" depends="compile"><jar destfile="build/app.jar"/></target></project>',
                   "lib/a.jar": "A1", "lib2/b.jar": "B", "lib2/junit-4.13.2.jar": "", "lib2/hamcrest-core-1.3.jar": "",
                   "lib2/mockito-core-4.jar": "", "extra-classes/x/Y.class": "Y", "other/a.jar": "A2", "build/app.jar": "PK"})

    def ordered():
        a = adapter()
        module = a.layout(ol_root, BuildOptions()).module(".")
        static = a.runtime_classpath(ol_root, module, BuildOptions(), False)
        cp = a.runtime_classpath(ol_root, module, BuildOptions(), True)
        lib = ol_root / ".bbtg/build/lib"
        return (cp.strategy, cp.app_artifact, cp.lib_dir, cp.entries, static.entries == cp.entries, static.checks.get("resolved"),
                sorted(p.name for p in lib.iterdir()), (lib / "000-a.jar").read_text(), (lib / "003-a.jar").read_text(),
                (lib / "002-extra-classes/x/Y.class").read_text(), (lib / "classpath.txt").read_text().splitlines())
    names = ["lib/000-a.jar", "lib/001-b.jar", "lib/002-extra-classes", "lib/003-a.jar"]
    check("REQ-602a: ordered_lib — order preserved, same basename twice → 000-a.jar/003-a.jar, classes dir copied whole, classpath.txt lines, junit/hamcrest excluded",
          _ant_value(ordered),
          ("copy_dependencies", "build/app.jar", ".bbtg/build/lib", tuple(["app.jar"] + names), True, False,
           ["000-a.jar", "001-b.jar", "002-extra-classes", "003-a.jar", "classpath.txt"], "A1", "A2", "Y", names))

    # 12. ant + .classpath 공존
    check("REQ-599a: ant + .classpath coexist → ant",
          registry.classify(tmp({"build.xml": _ANT_JAR_XML, ".classpath": "<classpath/>", ".project": JAVA_NATURE_PROJECT}))["build"], "ant")

    # 13. --ant-file (R-24)
    af_root = tmp({"subdir/custom.xml": '<project name="c" default="jar">'
                                        '<target name="compile"><javac srcdir="src2" destdir="out"/></target>'
                                        '<target name="jar" depends="compile"><jar destfile="out.jar"/></target></project>'})
    af_opts = BuildOptions(ant_file="subdir/custom.xml")

    def antfile():
        a = adapter()
        module = a.layout(af_root, af_opts).module(".")
        return registry.classify(af_root, None, af_opts)["build"], module.source_roots, module.output_dir, pkg(af_root, af_opts, [fake_bin])[0]
    check("REQ-597a: --ant-file subdir/custom.xml with no root build.xml → classify ant, layout source_roots from that file, package argv -buildfile subdir/custom.xml",
          _ant_value(antfile), ("ant", ("subdir/src2",), "subdir/out", ["ant", "-noinput", "-buildfile", "subdir/custom.xml", "jar"]))

    # 14. legacy-ant fixture (읽기만 — 사본)
    legacy = tmp()
    shutil.copytree(_REPO / "tests" / "variants" / "legacy-ant", legacy / "legacy-ant")

    def legacy_layout():
        module = adapter().layout(legacy / "legacy-ant", BuildOptions()).module(".")
        return (module.source_roots, module.test_source_root, module.java_release, module.output_dir, module.resource_roots,
                module.test_resource_root, module.packaging, module.name)
    check("REQ-597a: legacy-ant fixture layout == (src,), test_source_root bbtg-test/java, java_release 8",
          _ant_value(legacy_layout), (("src",), "bbtg-test/java", 8, "build/classes", ("src",), "bbtg-test/resources", "jar", "legacy-ant"))

    # ── 계약 나머지 ──
    def rest():
        a = adapter()
        module = a.layout(jar_root, BuildOptions()).module(".")
        _write(jar_root, "lib/spring-context-5.3.39.jar")
        _write(jar_root, "lib/cron4j.jar")
        return (_rel(jar_root, a.test_reports_dir(jar_root, module, "R1")), [_rel(jar_root, p) for p in a.class_output_dirs(jar_root, module)],
                _rel(jar_root, a.coverage_report_dir(jar_root, module)), a.dependencies(jar_root, module),
                a.jar_names(jar_root, module), a.java_release(jar_root, module, BuildOptions()), a.java_release(jar_root, module, BuildOptions(java_release=11)))
    check("REQ-597a: ant test_reports_dir .bbtg/build/test-reports/<run_id>, class_output_dirs [<javac destdir>] (R-17), coverage_report_dir, dependencies from classpath jar names",
          _ant_value(rest),
          (".bbtg/build/test-reports/R1", ["build/classes"], ".bbtg/build/reports/server-coverage", {"cron4j": "", "spring-context": "5.3.39"},
           ("cron4j.jar", "spring-context-5.3.39.jar"), 8, 11))

    calls23 = []
    ant_home23 = tmp()
    _fake_ant_dir(ant_home23)

    def with_ant(fn):                                                   # 4d Task 23: resolve=True 가 Ant 를 실행하므로 가짜 ANT_HOME 아래에서 (실제 실행은 runner 주입)
        def wrapped():
            restore_env = _ant_env(os.environ.get("PATH", "").split(os.pathsep), ant_home23)
            try:
                return fn()
            finally:
                restore_env()
        return wrapped

    @with_ant
    def missing():
        a = adapter()
        return _err(lambda: a.runtime_classpath(jar_root, a.layout(jar_root, BuildOptions()).module("."), BuildOptions(), True,
                                                runner=lambda cmd, cwd, timeout=900: (calls23.append(list(cmd)), (0, ""))[1]))
    check("REQ-597a: ant runtime_classpath(resolve=True) without built artifact → build_failed: ant artifact missing: build/demo.jar",
          _ant_value(missing), "BuildFailed: build_failed: ant artifact missing: build/demo.jar")

    # 4d Task 23 (E2E-V5 재현): prepare-test-env --resolve-classpath 는 실행기 패키징 전에 불린다 — Gradle(bbtgCopyRuntimeLibs)·Eclipse(컴파일)처럼
    # 산출물이 없으면 Ant 대상을 실행한 뒤 확인한다 (spec D8: bbtg 가 Ant 를 직접 실행). 실행 실패는 build_failed: ant <target>
    @with_ant
    def runs_ant():
        a = adapter()
        module = a.layout(jar_root, BuildOptions()).module(".")
        want = a.package(jar_root, module, "plain_jar", BuildOptions()).argv

        def build(cmd, cwd, timeout=900):
            _write(Path(cwd), "build/demo.jar")
            return 0, ""
        cp = a.runtime_classpath(jar_root, module, BuildOptions(), True, runner=build)
        failed = _err(lambda: a.runtime_classpath(jar_root, module, BuildOptions(), True))      # 산출물이 이제 있으니 다시 돌리지 않는다
        (jar_root / "build" / "demo.jar").unlink()
        bad = _err(lambda: a.runtime_classpath(jar_root, module, BuildOptions(), True, runner=lambda cmd, cwd, timeout=900: (1, "BUILD FAILED\nboom")))
        return calls23[:1] == [want], cp.app_artifact, cp.strategy, failed is None, (bad or "").splitlines()[0] if bad else bad
    check("REQ-597a: ant runtime_classpath(resolve=True) runs the Ant package step when the artifact is missing (runner), then copies ordered lib; ant failure → build_failed: ant <target>",
          _ant_value(runs_ant), (True, "build/demo.jar", "copy_dependencies", True, "BuildFailed: build_failed: ant jar"))

    # fix round 1 (M3): opts=None 으로 불려도 layout 이 캐시한 옵션(--ant-target)으로 Ant 를 돌린다
    @with_ant
    def cached_target():
        a = adapter()
        root2 = tmp({"build.xml": _ANT_JAR_XML.replace("</project>", '  <target name="jar2" depends="compile"><jar destfile="${build.dir}/demo2.jar" basedir="${build.dir}/classes"/></target>\n</project>')})
        opts2 = BuildOptions(ant_target="jar2")
        module = a.layout(root2, opts2).module(".")
        seen = []

        def build(cmd, cwd, timeout=900):
            seen.append(list(cmd))
            _write(Path(cwd), "build/demo2.jar")
            return 0, ""
        cp = a.runtime_classpath(root2, module, None, True, runner=build)
        return [c[-1] for c in seen], cp.app_artifact
    check("REQ-597a(fix M3): ant runtime_classpath(opts=None) after layout(--ant-target jar2) runs target jar2 (cached options) and resolves build/demo2.jar",
          _ant_value(cached_target), (["jar2"], "build/demo2.jar"))

    def tests_step():
        a = adapter()
        module = a.layout(jar_root, BuildOptions()).module(".")
        task = _err(lambda: a.test_step(jar_root, module, "x.YTest", {"mode": "task", "source": "--test-task", "task": "t"}, [], {}, BuildOptions()))
        raw = _err(lambda: a.test_step(jar_root, module, "x.YTest", {"mode": "raw", "source": "--test-cmd", "raw_cmd": "x"}, [], {}, BuildOptions()))
        plain = a.test_step(jar_root, module, "x.YTest", {"mode": "task", "source": "fallback"}, [], {}, BuildOptions())
        return task, raw, (plain.argv, callable(plain.call), plain.label)
    opt_reason = "BuildUnsupported: build_unsupported: ant build does not support --test-task/--test-cmd (ant/eclipse test task option)"
    check("REQ-597a: ant test_step — --test-task/--test-cmd → test task option reason; otherwise junit_runner call step (Task 21)",
          _ant_value(tests_step), (opt_reason, opt_reason, (None, True, "ant junit")))

    bad_root = tmp({"build.xml": "<project name='p'><target"})
    check("REQ-597a: unreadable build.xml → build_unsupported: ant build file unreadable: build.xml; no build file → no build file",
          (_err(lambda: adapter().layout(bad_root, BuildOptions())), _err(lambda: adapter().layout(tmp(), BuildOptions()))),
          ("BuildUnsupported: build_unsupported: ant build file unreadable: build.xml", "BuildUnsupported: build_unsupported: no build file"))

    def cron_prefixed():
        from common_lib import agent_plan
        d = tmp({"lib/000-cron4j-2.2.5.jar": "", "lib/001-cron-utils-9.2.1.jar": ""})
        return agent_plan.cron_lib_versions([d / "lib/000-cron4j-2.2.5.jar", d / "lib/001-cron-utils-9.2.1.jar"])
    check("REQ-602a: ordered lib NNN- prefix keeps the cron library version from the file name (agent_plan.cron_lib_versions)",
          _ant_value(cron_prefixed), {"cron4j": "2.2.5", "cron-utils": "9.2.1"})

    from common_lib.build_adapters import reasons as _reasons
    check("REQ-599a: interim reason removed (Task 21) — registry.interim_reason and reasons.INTERIM_BUILD_NOT_IMPLEMENTED gone",
          (hasattr(registry, "interim_reason"), hasattr(_reasons, "INTERIM_BUILD_NOT_IMPLEMENTED"),
           any("not implemented yet" in m for m in _reasons.BUILD_UNSUPPORTED_MESSAGES)), (False, False, False))

    # ── Fix round 1 ──
    miss_root = tmp({"build.xml": _ANT_JAR_XML})
    miss_opts = BuildOptions(ant_file="nosuch/custom.xml")
    check("REQ-597a: --ant-file set but missing → build_unsupported: ant build file unreadable: <path> (no fallback to root build.xml)",
          (_err(lambda: adapter().layout(miss_root, miss_opts)), registry.classify(miss_root, None, miss_opts)["build"]),
          ("BuildUnsupported: build_unsupported: ant build file unreadable: nosuch/custom.xml", "ant"))

    dx_root = tmp({"build.xml": '<project name="p" default="compile">'
                                '<path id="cp"><fileset dir="lib"/></path>'
                                '<path id="raw"><fileset dir="lib" defaultexcludes="no" includes="**/.DS_Store"/></path>'
                                '<target name="compile"><javac srcdir="src" destdir="build/classes" classpathref="cp"/></target></project>',
                   "lib/a.jar": "", "lib/.DS_Store": "", "lib/._a.jar": "", "lib/b.jar~": "", "lib/#c#": "", "lib/.#d": "", "lib/%e%": "",
                   "lib/CVS/x.jar": "", "lib/.svn/x.jar": "", "lib/.git/x.jar": "", "lib/.hg/x.jar": "", "lib/.bzr/x.jar": ""})

    def dx():
        m = am()
        model = m.parse(dx_root / "build.xml", {})
        return ([_rel(dx_root, p) for p in m.classpath_entries(model, m.javac_of(model, "compile"), dx_root)],
                [_rel(dx_root, p) for p in m._fileset(model, model.paths["raw"][0] if isinstance(model.paths["raw"], tuple) else list(model.paths["raw"])[0])])
    check("REQ-602a: fileset applies Ant default excludes (.DS_Store, ._*, *~, #*#, .#*, %*%, CVS/.svn/.git/.hg/.bzr); defaultexcludes=\"no\" keeps them",
          _ant_value(dx), (["lib/a.jar"], ["lib/.DS_Store"]))

    def drift():
        from common_lib import executor_build as eb
        from common_lib.build_adapters.ant import AntAdapter
        a = AntAdapter()
        layout = a.layout(ol_root, BuildOptions())
        module = layout.module(".")
        static = a.runtime_classpath(ol_root, module, BuildOptions(), False)
        rt = {"runtime": "plain", "adapter": "plain_java17", "build": "ant", "strategy": "copy_dependencies", "jar": None,
              "lib_dir": ".bbtg/build/lib", "entrypoint": ["java", "-cp", "/bbtg-overlay:" + ":".join("/app/" + e for e in static.entries)]}
        path = ol_root / ".bbtg/artifacts/test-env/runtime.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rt), encoding="utf-8")
        ctx = eb.BuildContext(ol_root, "ant", AntAdapter, a, layout, module, BuildOptions(), rt, 8)
        same = eb.refresh_runtime_json(ctx) is not None
        _write(ol_root, "lib2/c.jar", "C")                       # 빌드가 classpath 에 jar 를 더 만들었다 (Ivy retrieve 등)
        changed = _err(lambda: eb.refresh_runtime_json(ctx))
        (ol_root / "lib2/c.jar").unlink()
        return same, changed
    check("REQ-602a: executor refresh_runtime_json — ordered entries equal to the stored compose -cp pass; a drifted ant classpath → precheck 'ant classpath changed after build — re-run prepare-test-env --resolve-classpath'",
          _ant_value(drift), (True, "BuildPrecheck: ant classpath changed after build — re-run prepare-test-env --resolve-classpath"))

    xxe_root = tmp({"build.xml": '<?xml version="1.0"?>\n<!DOCTYPE project [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>\n'
                                 '<project name="p" default="t"><target name="t"/></project>'})
    xxe_imp = tmp({"build.xml": '<project name="p" default="compile"><import file="x.xml"/>'
                                '<target name="compile"><javac srcdir="src" destdir="build/classes"/></target></project>',
                   "x.xml": '<!DOCTYPE project [<!ENTITY a "a">]><project name="x"/>'})
    check("REQ-597a: <!ENTITY in a DOCTYPE (build file or import) → build_unsupported: ant build file unreadable (billion-laughs guard)",
          (_err(lambda: adapter().layout(xxe_root, BuildOptions())), _err(lambda: adapter().layout(xxe_imp, BuildOptions()))),
          ("BuildUnsupported: build_unsupported: ant build file unreadable: build.xml", "BuildUnsupported: build_unsupported: ant build file unreadable: build.xml"))

    tj_root = tmp({"build.xml": '<project name="p" default="all">'
                                '<target name="compile"><javac srcdir="src" destdir="build/classes"/></target>'
                                '<target name="all" depends="compile"><jar destfile="build/latest-app.jar"/><jar destfile="build/app-tests.jar"/>'
                                '<jar destfile="build/attestation.jar"/><jar destfile="build/app-sources.jar"/><jar destfile="build/test_app.jar"/></target></project>'})
    check("REQ-597b: artifact test-jar filter is anchored (-tests/test_ excluded; latest-app.jar, attestation.jar kept)",
          _ant_value(lambda: (lambda m: _rel(tj_root, m.artifact(m.parse(tj_root / "build.xml", {}), "all")[1]))(am())), "build/attestation.jar")

    ln_root = tmp({"build.xml": '<project name="p" default="jar"><path id="cp"><pathelement location="loopdir"/></path>'
                                '<target name="compile"><javac srcdir="src" destdir="build/classes" classpathref="cp"/></target>'
                                '<target name="jar" depends="compile"><jar destfile="build/app.jar"/></target></project>',
                   "loopdir/x.txt": "x", "build/app.jar": "PK"})
    os.symlink(str(ln_root / "loopdir"), str(ln_root / "loopdir" / "self"))

    def loop():
        a = adapter()
        cp = a.runtime_classpath(ln_root, a.layout(ln_root, BuildOptions()).module("."), BuildOptions(), True)
        copied = ln_root / ".bbtg/build/lib/000-loopdir"
        return cp.entries, (copied / "self").is_symlink(), (copied / "x.txt").read_text()
    check("REQ-602a: ordered_lib copies directory entries with symlinks preserved (no loop recursion)",
          _ant_value(loop), (("app.jar", "lib/000-loopdir"), True, "x"))


# ───────────────────────── Task 20: Eclipse 어댑터 (REQ-598a·b·c, 600a·b, 589c) ─────────────────────────
_JAVA_ROOT = Path(os.environ.get("BBTG_JVM_DIR") or (Path.home() / "Library" / "Java" / "JavaVirtualMachines"))
_J11_DEFAULT = _JAVA_ROOT / "corretto-11.0.20" / "Contents" / "Home"
_J17_DEFAULT = _JAVA_ROOT / "corretto-17.0.18" / "Contents" / "Home"
_MS949_SUPPORT = _COMMON / "selftest_support" / "eclipse_ms949"
LEGACY_ECLIPSE_JARS = ["spring-context-5.3.39.jar", "spring-beans-5.3.39.jar", "spring-core-5.3.39.jar", "spring-jdbc-5.3.39.jar",
                       "spring-tx-5.3.39.jar", "spring-aop-5.3.39.jar", "spring-expression-5.3.39.jar", "spring-batch-core-4.3.10.jar",
                       "spring-batch-infrastructure-4.3.10.jar", "spring-retry-1.3.4.jar", "mysql-connector-j-8.0.33.jar", "slf4j-api-1.7.36.jar",
                       "slf4j-simple-1.7.36.jar", "commons-logging-1.2.jar", "micrometer-core-1.9.17.jar", "jackson-databind-2.11.4.jar", "jackson-core-2.11.4.jar", "jackson-annotations-2.11.4.jar", "javax.batch-api-1.0.jar", "HdrHistogram-2.1.12.jar", "LatencyUtils-2.0.3.jar"]   # 4d Task 23: Batch 4.3 런타임 클로저 (fixture lib.txt)


def _jdk_home(env_name, default):
    home = Path(os.environ.get(env_name) or default)
    return home if (home / "bin" / "javac").exists() else None


def _empty_zip(path):
    """javac 가 classpath 에서 읽을 수 있는 빈 jar (0바이트 파일은 zip 이 아니다)."""
    import zipfile
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    zipfile.ZipFile(str(path), "w").close()


def _ecl_files(entries_xml, name="p", extra=None):
    files = {".project": ('<?xml version="1.0"?><projectDescription><name>%s</name><natures>'
                          '<nature>org.eclipse.jdt.core.javanature</nature></natures></projectDescription>' % name),
             ".classpath": '<?xml version="1.0" encoding="UTF-8"?>\n<classpath>\n%s\n</classpath>\n' % entries_xml}
    files.update(extra or {})
    return files


def _eclipse(ctx):
    check, tmp, skips = ctx["check"], ctx["tmp"], ctx["skips"]
    from common_lib.build_adapters import registry
    from common_lib.build_adapters.base import BuildOptions

    def em():
        from common_lib.build_adapters import eclipse_model
        return eclipse_model

    def adapter():
        from common_lib.build_adapters.eclipse import EclipseAdapter
        return EclipseAdapter()

    def res(directory, opts=None):
        m = em()
        return m.resolve(m.parse(directory), directory, opts or BuildOptions())

    def cp_rel(directory, resolved):
        return [_rel(directory, p) for p in resolved.classpath]

    j17 = _jdk_home("BBTG_JDK17_HOME", _J17_DEFAULT)
    j11 = _jdk_home("BBTG_JDK11_HOME", _J11_DEFAULT)

    # ── 표 11행 + test=true + 양성 3건 (REQ-598b) ──
    d = tmp(_ecl_files('<classpathentry kind="src" path="src" output="bin2" including="**/*.java|*.xml" excluding="skip/"/>',
                       extra={"src/a/A.java": "class A {}", "src/skip/S.java": "class S {}", "src/b.xml": "<b/>", "src/c.txt": "c"}))
    check("REQ-598b: .classpath src (relative) → source root with output/including/excluding filters",
          _ant_value(lambda: (lambda r: (r.source_roots, r.filters, [x[1] for x in em()._walk(d, r, True)], [x[1] for x in em()._walk(d, r, False)]))(res(d))),
          (("src",), {"src": (("**/*.java", "*.xml"), ("skip/",))}, ["a/A.java"], ["b.xml"]))
    d = tmp(_ecl_files('<classpathentry kind="src" path="src"/><classpathentry kind="src" path="/Other"/>'))
    check("REQ-598b: .classpath src (/Other) without --eclipse-workspace → build_unsupported: eclipse project reference /Other (use --eclipse-workspace)",
          _err(lambda: res(d)), "BuildUnsupported: build_unsupported: eclipse project reference /Other (use --eclipse-workspace)")
    d = tmp(_ecl_files('<classpathentry kind="lib" path="lib/a.jar"/><classpathentry kind="lib" path="extra-classes"/>',
                       extra={"lib/a.jar": "", "extra-classes/x/Y.class": "Y"}))
    check("REQ-598b: .classpath lib (relative) → jar or class folder on classpath, declaration order",
          _ant_value(lambda: cp_rel(d, res(d))), ["lib/a.jar", "extra-classes"])
    d = tmp(_ecl_files('<classpathentry kind="lib" path="/Other/lib/x.jar"/>'))
    check("REQ-598b: .classpath lib (/Other/…) without --eclipse-workspace → build_unsupported: eclipse project reference /Other (use --eclipse-workspace)",
          _err(lambda: res(d)), "BuildUnsupported: build_unsupported: eclipse project reference /Other (use --eclipse-workspace)")
    missing_abs = str(tmp() / "nope" / "x.jar")
    d = tmp(_ecl_files('<classpathentry kind="lib" path="%s"/>' % missing_abs))
    check("REQ-598b: .classpath lib (absolute, missing) → build_unsupported: eclipse lib missing: <path>",
          _err(lambda: res(d)), "BuildUnsupported: build_unsupported: eclipse lib missing: %s" % missing_abs)
    d = tmp(_ecl_files('<classpathentry kind="var" path="MYLIB/extra.jar"/>'))
    check("REQ-598b: .classpath var without --eclipse-var → build_unsupported: eclipse classpath variable MYLIB",
          _err(lambda: res(d)), "BuildUnsupported: build_unsupported: eclipse classpath variable MYLIB")
    d = tmp(_ecl_files('<classpathentry kind="con" path="org.eclipse.jdt.launching.JRE_CONTAINER/org.eclipse.jdt.internal.debug.ui.launcher.StandardVMType/JavaSE-17"/>'))
    check("REQ-598b: .classpath con JRE_CONTAINER → Java level evidence only (no classpath entry)",
          _ant_value(lambda: (lambda r: (r.classpath, r.java_release))(res(d))), ((), 17))
    d = tmp(_ecl_files('<classpathentry kind="con" path="org.eclipse.jdt.USER_LIBRARY/SPRING"/>'))
    check("REQ-598b: .classpath con USER_LIBRARY without --eclipse-userlib → build_unsupported: eclipse user library SPRING",
          _err(lambda: res(d)), "BuildUnsupported: build_unsupported: eclipse user library SPRING")
    d = tmp(_ecl_files('<classpathentry kind="src" path="src"/><classpathentry kind="con" path="org.eclipse.jdt.junit.JUNIT_CONTAINER/5"/>'))
    check("REQ-598b: .classpath con JUNIT_CONTAINER → ignored", _ant_value(lambda: (lambda r: (r.source_roots, r.classpath))(res(d))), (("src",), ()))
    d = tmp(_ecl_files('<classpathentry kind="con" path="org.example.SOME_CONTAINER/x"/>'))
    check("REQ-598b: .classpath con other → build_unsupported: eclipse container <path>",
          _err(lambda: res(d)), "BuildUnsupported: build_unsupported: eclipse container org.example.SOME_CONTAINER/x")
    d = tmp(_ecl_files('<classpathentry kind="src" path="src"/><classpathentry kind="output" path="bin"/>'))
    check("REQ-598b: .classpath output → default output only (bbtg compiles to .bbtg/build/classes, not bin)",
          _ant_value(lambda: (em().parse(d).default_output, res(d).classpath,
                              adapter().layout(d, BuildOptions()).module(".").output_dir)), ("bin", (), ".bbtg/build/classes"))
    d = tmp(_ecl_files('<classpathentry kind="src" path="src"/><classpathentry kind="src" path="test">'
                       '<attributes><attribute name="test" value="true"/></attributes></classpathentry>'))
    check("REQ-598b: .classpath src test=true → excluded", _ant_value(lambda: res(d).source_roots), ("src",))

    ws = tmp({"Other/.project": _ecl_files("", name="Other")[".project"],
              "Other/.classpath": '<classpath><classpathentry kind="src" path="src"/>'
                                  '<classpathentry kind="lib" path="lib/o.jar" exported="true"/><classpathentry kind="lib" path="lib/private.jar"/>'
                                  '<classpathentry kind="output" path="bin"/></classpath>',
              "Other/src/o/O.java": "package o; public class O { public static String v() { return \"o\"; } }\n",
              "Other/lib/o.jar": "", "Other/lib/private.jar": "", "Other/lib/w.jar": ""})
    main = tmp(_ecl_files('<classpathentry kind="src" path="src"/><classpathentry kind="src" path="/Other"/>'
                          '<classpathentry kind="lib" path="/Other/lib/w.jar"/><classpathentry kind="output" path="bin"/>',
                          extra={"src/m/M.java": "package m; public class M { String x = o.O.v(); }\n"}))
    ws_opts = BuildOptions(eclipse_workspace=str(ws), tool_java_home=str(j17) if j17 else None, java_release=8)

    def ws_case():
        for jar in ("o.jar", "private.jar", "w.jar"):
            _empty_zip(ws / "Other" / "lib" / jar)
        r = res(main, ws_opts)
        cp = [_rel(main, p) if str(p).startswith(str(main)) else "WS/" + _rel(ws, p) for p in r.classpath]
        built = None
        if j17:
            a = adapter()
            step = a.package(main, a.layout(main, ws_opts).module("."), "plain_jar", ws_opts)
            step.call()
            built = ((main / ".bbtg/build/classes/m/M.class").is_file(), (main / ".bbtg/build/projects/Other/classes/o/O.class").is_file(),
                     (ws / "Other/.bbtg").exists(), (ws / "Other/bin").exists())
        return cp, [p[0] for p in r.projects], built
    check("REQ-598b: .classpath src (/Other) and lib (/Other/…) with --eclipse-workspace → referenced project compiled first, its output + exported libs on classpath",
          _ant_value(ws_case),
          ([".bbtg/build/projects/Other/classes", "WS/Other/lib/o.jar", "WS/Other/lib/w.jar"], ["Other"], (True, True, False, False) if j17 else None))
    vdir = tmp({"extra.jar": ""})
    d = tmp(_ecl_files('<classpathentry kind="var" path="MYLIB/extra.jar"/>'))
    check("REQ-598b: .classpath var with --eclipse-var MYLIB=DIR → DIR/rest",
          _ant_value(lambda: [str(p) for p in res(d, BuildOptions(eclipse_vars={"MYLIB": str(vdir)})).classpath]), [str(vdir / "extra.jar")])
    udir = tmp({"b.jar": "", "a.jar": "", "notes.txt": ""})
    d = tmp(_ecl_files('<classpathentry kind="con" path="org.eclipse.jdt.USER_LIBRARY/SPRING"/>'))
    check("REQ-598b: .classpath con USER_LIBRARY with --eclipse-userlib SPRING=DIR → DIR/*.jar (sorted)",
          _ant_value(lambda: [p.name for p in res(d, BuildOptions(eclipse_userlibs={"SPRING": str(udir)})).classpath]), ["a.jar", "b.jar"])

    # ── 인코딩 우선순위 (REQ-598a, P-20 수정: 가장 구체적인 키 우선) ──
    def enc_case(prefs, file_rel="src/a/b/A.java"):
        directory = tmp({".settings/org.eclipse.core.resources.prefs": "eclipse.preferences.version=1\n" + prefs})
        return em().encoding_of_file(directory, "p", "src", file_rel)
    full = "encoding/p=ISO-8859-1\nencoding/src=UTF-16\nencoding//src/a=EUC-KR\nencoding//src/a/b=Shift_JIS\nencoding//src/a/b/A.java=MS949\n"
    check("REQ-598a: encoding priority file > folder > src path > project > UTF-8",
          _ant_value(lambda: (enc_case(full),
                              enc_case("encoding/p=ISO-8859-1\nencoding/src=UTF-16\nencoding//src/a=EUC-KR\nencoding//src/a/b=Shift_JIS\n"),
                              enc_case("encoding/p=ISO-8859-1\nencoding/src=UTF-16\nencoding//src/a=EUC-KR\n"),
                              enc_case("encoding/p=ISO-8859-1\nencoding//src=UTF-16\n"),
                              enc_case("encoding/p=ISO-8859-1\nencoding/src=UTF-16\n"),
                              enc_case("encoding/p=ISO-8859-1\n"), enc_case(""),
                              enc_case("encoding/p=UTF-8\nencoding//src/a/b/A.java=MS949\n"),
                              enc_case("encoding//src/a=EUC-KR\n", "src/a/x/y/Deep.java"),
                              enc_case("encoding//src/a=EUC-KR\n", "src/ab/Other.java"))),
          ("MS949", "Shift_JIS", "EUC-KR", "UTF-16", "UTF-16", "ISO-8859-1", "UTF-8", "MS949", "EUC-KR", "UTF-8"))

    def xml_decl():
        directory = tmp(_ecl_files(""))
        (directory / ".classpath").write_bytes('<?xml version="1.0" encoding="ISO-8859-1"?>\n<classpath><classpathentry kind="src" path="caf\u00e9"/></classpath>'
                                               .encode("latin-1"))
        (directory / ".project").write_bytes('<?xml version="1.0" encoding="ISO-8859-1"?><projectDescription><name>\u00e9t\u00e9</name></projectDescription>'
                                             .encode("latin-1"))
        model = em().parse(directory)
        return model.project_name, [e.path for e in model.entries]
    check("REQ-598b: .classpath/.project parsed from bytes honouring the XML declaration encoding (ISO-8859-1)",
          _ant_value(xml_decl), ("\u00e9t\u00e9", ["caf\u00e9"]))

    # ── MS949 실제 바이트 컴파일 (selftest_support 합성 프로젝트, J17) ──
    def ms949_project():
        directory = tmp()
        shutil.copytree(_MS949_SUPPORT, directory / "ms949app")
        root = directory / "ms949app"
        for rel, text in _ecl_files('<classpathentry kind="src" path="src"/>'
                                    '<classpathentry kind="con" path="org.eclipse.jdt.launching.JRE_CONTAINER/org.eclipse.jdt.internal.debug.ui.launcher.StandardVMType/JavaSE-1.8"/>'
                                    '<classpathentry kind="output" path="bin"/>', name="ms949app",
                                    extra={"src/ms949/Main.java": "package ms949;\npublic class Main {\n    public static void main(String[] a) {\n"
                                                                  "        System.out.println(Messages.DONE);\n    }\n}\n",
                                           "src/app.properties": "k=v\n", "bin/keep.txt": "ide"}).items():
            _write(root, rel, text)
        return root
    done_utf8 = "완료".encode("utf-8")
    ms949_name = "REQ-598a: compile MS949 source with .settings encoding (real MS949 bytes, javac --release 8 ok)"
    neg_name = "REQ-598a: compiling the MS949 file as UTF-8 → build_failed: eclipse compile failed"
    out_name = "REQ-598a: output goes to .bbtg/build/classes, IDE bin/ untouched, resources copied"
    exe_name = 'REQ-598a: executor call EclipseAdapter().package(root, module, "plain_jar", opts) compiles to .bbtg/build/classes and copies resources; package(..., "classes", ...) → ValueError'
    if j17 is None:
        for name in (ms949_name, neg_name, out_name, exe_name):
            skips.append((name, "JDK 17 없음 (BBTG_JDK17_HOME)"))
    else:
        from common_lib import toolchain
        tool = toolchain.tool_jdk(str(j17), {})

        def ms949_ok():
            root = ms949_project()
            m = em()
            r = m.resolve(m.parse(root), root, BuildOptions())
            enc, per_file = m.source_encodings(root, "ms949app", r)
            out = root / ".bbtg/build/classes"
            m.compile(r, root, out, tool, 8, enc, per_file)
            data = (out / "ms949/Messages.class").read_bytes()
            return enc, per_file, data[6:8], done_utf8 in data, (out / "ms949/Main.class").is_file()
        check(ms949_name, _ant_value(ms949_ok), ("UTF-8", {"src/ms949/Messages.java": "MS949"}, b"\x00\x34", True, True))

        def ms949_bad():
            root = ms949_project()
            m = em()
            r = m.resolve(m.parse(root), root, BuildOptions())
            msg = _err(lambda: m.compile(r, root, root / ".bbtg/build/classes", tool, 8, "UTF-8", {}))
            return (msg or "").startswith("BuildFailed: build_failed: eclipse compile failed:\n"), "Messages.java" in (msg or ""), len((msg or "").splitlines()) <= 41
        check(neg_name, _ant_value(ms949_bad), (True, True, True))

        def output_case():
            root = ms949_project()
            before = sorted(p.name for p in (root / "bin").iterdir())
            a = adapter()
            opts = BuildOptions(tool_java_home=str(j17))
            step = a.package(root, a.layout(root, opts).module("."), "plain_jar", opts)
            step.call()
            out = root / ".bbtg/build/classes"
            return (before, sorted(p.name for p in (root / "bin").iterdir()), (root / "bin/keep.txt").read_text(),
                    (out / "ms949/Messages.class").is_file(), (out / "app.properties").read_text(), (out / "ms949/Messages.java").exists())
        check(out_name, _ant_value(output_case), (["keep.txt"], ["keep.txt"], "ide", True, "k=v\n", False))

        def executor_case():
            root = ms949_project()
            a = adapter()
            opts = BuildOptions(tool_java_home=str(j17))
            module = a.layout(root, opts).module(".")
            step = a.package(root, module, "plain_jar", opts)
            shape = (step.argv, step.label, callable(step.call), step.cwd == root)
            step.call()
            cp = a.runtime_classpath(root, module, opts, True)
            return (shape, (root / ".bbtg/build/classes/ms949/Main.class").is_file(), (root / ".bbtg/build/classes/app.properties").is_file(),
                    (cp.strategy, cp.app_artifact, cp.lib_dir, cp.entries),
                    _err(lambda: a.package(root, module, "classes", opts)).split(":")[0])
        check(exe_name, _ant_value(executor_case),
              ((None, "eclipse javac → .bbtg/build/classes", True, True), True, True,
               ("classes_dir", ".bbtg/build/classes", ".bbtg/build/lib", ("classes",)), "ValueError"))

    # ── Java 수준 (REQ-600a) ──
    def jr_case():
        m = em()
        from common_lib import java_level
        a = m.java_release(m.EclipseModel("p", (), None, None, {"org.eclipse.jdt.core.compiler.release": "enabled",
                                                                  "org.eclipse.jdt.core.compiler.compliance": "1.8",
                                                                  "org.eclipse.jdt.core.compiler.codegen.targetPlatform": "11"}))
        b = m.java_release(m.EclipseModel("p", (), None, "org.eclipse.jdt.launching.JRE_CONTAINER/org.eclipse.jdt.internal.debug.ui.launcher.StandardVMType/JavaSE-17", {}))
        c = m.java_release(m.EclipseModel("p", (), None, "org.eclipse.jdt.launching.JRE_CONTAINER/org.eclipse.jdt.internal.debug.ui.launcher.StandardVMType/J2SE-1.5", {}))
        e = m.java_release(m.EclipseModel("p", (), None, None, {"org.eclipse.jdt.core.compiler.compliance": "1.8",
                                                                  "org.eclipse.jdt.core.compiler.codegen.targetPlatform": "11"}))
        none = m.java_release(m.EclipseModel("p", (), None, "org.eclipse.jdt.launching.JRE_CONTAINER", {}))
        return a, b, c, java_level.level_reason(c, "."), e, none
    check("REQ-600a: java_release prefs release=enabled compliance 1.8→8; JRE_CONTAINER JavaSE-17 → 17; J2SE-1.5 → 5 → java_level_unsupported",
          _ant_value(jr_case), (8, 17, 5, "java_level_unsupported: 5 (.)", 11, None))

    # ── legacy-eclipse fixture (사본 + 빈 jar 15개) ──
    legacy = tmp()
    shutil.copytree(_REPO / "tests" / "variants" / "legacy-eclipse", legacy / "legacy-eclipse")
    lroot = legacy / "legacy-eclipse"
    for jar in LEGACY_ECLIPSE_JARS:
        _write(lroot, "lib/" + jar)

    def legacy_case():
        a = adapter()
        module = a.layout(lroot, BuildOptions()).module(".")
        cp = a.runtime_classpath(lroot, module, BuildOptions(), False)
        return (module.source_roots, module.java_release, module.resource_roots, module.output_dir, module.test_source_root, module.name,
                cp.strategy, cp.app_artifact, cp.lib_dir, cp.entries[0], [e.split("-", 1)[1] for e in cp.entries[1:]],
                [e.split("-", 1)[0] for e in cp.entries[1:]] == ["lib/%03d" % i for i in range(len(LEGACY_ECLIPSE_JARS))])
    check("REQ-598a: legacy-eclipse fixture layout == (src,), java_release 8, lib entries == exact ordered basename list of LEGACY_ECLIPSE_JARS (spring-context-5.3.39.jar, "
          "spring-beans-5.3.39.jar, spring-core-5.3.39.jar, spring-jdbc-5.3.39.jar, spring-tx-5.3.39.jar, spring-aop-5.3.39.jar, spring-expression-5.3.39.jar, "
          "spring-batch-core-4.3.10.jar, spring-batch-infrastructure-4.3.10.jar, spring-retry-1.3.4.jar, mysql-connector-j-8.0.33.jar, slf4j-api-1.7.36.jar, "
          "slf4j-simple-1.7.36.jar, commons-logging-1.2.jar, micrometer-core-1.9.17.jar)",
          _ant_value(legacy_case),
          (("src",), 8, ("src",), ".bbtg/build/classes", "bbtg-test/java", "legacy-eclipse", "classes_dir", ".bbtg/build/classes", ".bbtg/build/lib",
           "classes", LEGACY_ECLIPSE_JARS, True))
    check("REQ-598a: legacy-eclipse dependencies() from .classpath jar names (spring-context 5.3.39, spring-batch-core 4.3.10) — replaces the Task 14 stand-in",
          _ant_value(lambda: (lambda deps: (deps.get("spring-context"), deps.get("spring-batch-core"), deps.get("mysql-connector-j"), len(deps)))(
              adapter().dependencies(lroot, adapter().layout(lroot, BuildOptions()).module(".")))),
          ("5.3.39", "4.3.10", "8.0.33", len(LEGACY_ECLIPSE_JARS)))

    # ── m2e 재확인 · 도구 JDK 11 ──
    m2e = tmp(_ecl_files('<classpathentry kind="con" path="org.eclipse.m2e.MAVEN2_CLASSPATH_CONTAINER"/>'))
    check("REQ-599a: eclipse m2e without pom → reason", _err(lambda: adapter().layout(m2e, BuildOptions())),
          "BuildUnsupported: build_unsupported: eclipse project managed by m2e/buildship but build file missing")
    tool_name = "REQ-600b: tool JDK 11 for eclipse compile → build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)"
    if j11 is None:
        skips.append((tool_name, "JDK 11 없음 (BBTG_JDK11_HOME)"))
    else:
        def tool11():
            root = tmp(_ecl_files('<classpathentry kind="src" path="src"/>', extra={"src/A.java": "class A {}",
                                  ".settings/org.eclipse.jdt.core.prefs": "org.eclipse.jdt.core.compiler.codegen.targetPlatform=1.8\n"}))
            a = adapter()
            opts = BuildOptions(tool_java_home=str(j11))
            return _err(lambda: a.package(root, a.layout(root, opts).module("."), "plain_jar", opts)), (root / ".bbtg").exists()
        check(tool_name, _ant_value(tool11), ("BuildUnsupported: build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)", False))

    # ── 계약 나머지 ──
    croot = tmp(_ecl_files('<classpathentry kind="src" path="src"/><classpathentry kind="lib" path="lib/spring-context-5.3.39.jar"/>'
                           '<classpathentry kind="lib" path="lib/cron4j.jar"/><classpathentry kind="lib" path="classes-dir"/>'
                           '<classpathentry kind="output" path="bin"/>',
                           extra={"src/A.java": "class A {}", "lib/spring-context-5.3.39.jar": "S", "lib/cron4j.jar": "C", "classes-dir/x/Y.class": "Y",
                                  ".settings/org.eclipse.jdt.core.prefs": "org.eclipse.jdt.core.compiler.source=11\n"}))

    def rest():
        a = adapter()
        module = a.layout(croot, BuildOptions()).module(".")
        static = a.runtime_classpath(croot, module, BuildOptions(), False)
        return (_rel(croot, a.test_reports_dir(croot, module, "R1")), [_rel(croot, p) for p in a.class_output_dirs(croot, module)],
                _rel(croot, a.coverage_report_dir(croot, module)), a.dependencies(croot, module), a.jar_names(croot, module),
                a.java_release(croot, module, BuildOptions()), a.java_release(croot, module, BuildOptions(java_release=17)),
                static.entries, static.checks.get("resolved"), a.legacy_argv("plain_jar")[0])
    check("REQ-598a: eclipse test_reports_dir .bbtg/build/test-reports/<run_id>, class_output_dirs [.bbtg/build/classes], coverage_report_dir, dependencies/jar_names from classpath jar names, java_release",
          _ant_value(rest),
          (".bbtg/build/test-reports/R1", [".bbtg/build/classes"], ".bbtg/build/reports/server-coverage", {"cron4j": "", "spring-context": "5.3.39"},
           ("cron4j.jar", "spring-context-5.3.39.jar"), 11, 17,
           ("classes", "lib/000-spring-context-5.3.39.jar", "lib/001-cron4j.jar", "lib/002-classes-dir"), False, "javac"))
    if j17 is not None:
        def resolved_cp():
            for jar in ("spring-context-5.3.39.jar", "cron4j.jar"):
                _empty_zip(croot / "lib" / jar)
            a = adapter()
            opts = BuildOptions(tool_java_home=str(j17))
            module = a.layout(croot, opts).module(".")
            cp = a.runtime_classpath(croot, module, opts, True)          # 클래스 디렉터리가 없으면 먼저 컴파일한다
            lib = croot / ".bbtg/build/lib"
            return (cp.strategy, cp.entries, cp.checks.get("resolved"), (croot / ".bbtg/build/classes/A.class").is_file(),
                    sorted(p.name for p in lib.iterdir()), (lib / "classpath.txt").read_text().splitlines(), (lib / "002-classes-dir/x/Y.class").read_text())
        check("REQ-602a: eclipse runtime_classpath(resolve=True) — compiles when .bbtg/build/classes is missing, ordered_lib copy + classpath.txt",
              _ant_value(resolved_cp),
              ("classes_dir", ("classes", "lib/000-spring-context-5.3.39.jar", "lib/001-cron4j.jar", "lib/002-classes-dir"), True, True,
               ["000-spring-context-5.3.39.jar", "001-cron4j.jar", "002-classes-dir", "classpath.txt"],
               ["lib/000-spring-context-5.3.39.jar", "lib/001-cron4j.jar", "lib/002-classes-dir"], "Y"))

    def tests_step():
        a = adapter()
        module = a.layout(croot, BuildOptions()).module(".")
        task = _err(lambda: a.test_step(croot, module, "x.YTest", {"mode": "task", "source": "--test-task", "task": "t"}, [], {}, BuildOptions()))
        plain = a.test_step(croot, module, "x.YTest", {"mode": "task", "source": "fallback"}, [], {}, BuildOptions())
        return task, (plain.argv, callable(plain.call), plain.label)
    check("REQ-598a: eclipse test_step — --test-task → test task option reason; otherwise junit_runner call step (Task 21)",
          _ant_value(tests_step),
          ("BuildUnsupported: build_unsupported: eclipse build does not support --test-task/--test-cmd (ant/eclipse test task option)", (None, True, "eclipse junit")))
    xxe = tmp(_ecl_files("", extra={".classpath": '<?xml version="1.0"?>\n<!DOCTYPE classpath [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]>\n'
                                                  '<classpath><classpathentry kind="src" path="src"/></classpath>'}))
    bad = tmp(_ecl_files("", extra={".classpath": "<classpath><classpathentry"}))
    check("REQ-598b: <!ENTITY in .classpath DOCTYPE or broken XML → build_unsupported: eclipse classpath unreadable: .classpath (billion-laughs guard)",
          (_err(lambda: adapter().layout(xxe, BuildOptions())), _err(lambda: adapter().layout(bad, BuildOptions()))),
          ("BuildUnsupported: build_unsupported: eclipse classpath unreadable: .classpath",) * 2)

    from common_lib import executor_build
    check("Carry T16: executor_build.BuildContext.uses_jar removed (unused — every jar check is on a Boot-only path, Task 20)",
          hasattr(executor_build.BuildContext, "uses_jar"), False)


_SECTIONS = [
    ("REQ-599a: classify priority table", _classify_table),
    ("REQ-599a: eclipse m2e container without pom", _eclipse_m2e),
    ("REQ-599b: fake build adapter", _fake_adapter),
    ("REQ-599b: contract", _contract),
    ("REQ-599c: BuildOptions", _options),
    ("REQ-599c: maven module \".\" byte-equal", _maven_single),
    ("REQ-599c: gradle module \".\" byte-equal", _gradle_single),
    ("REQ-587b: gradle init script / jar selection", _gradle_init),
    ("REQ-587b: gradle empty lib dir", _gradle_empty_lib),
    ("REQ-604b: multi-module argv", _multi),
    ("REQ-604b: multi-module real fixture / tools (Task 18)", _multi_real),
    ("REQ-599c: maven profile", _profiles),
    ("REQ-599d: no secret in BuildStep argv", _secrets),
    ("REQ-599c: maven dependencies()", _maven_deps),
    ("REQ-587b: gradle dependencies()", _gradle_deps),
    ("REQ-599a: reasons", _reasons),
    ("REQ-599a: no build file alignment", _no_build_file_alignment),
    ("REQ-599a: broken pom → BuildUnsupported", _broken_pom),
    ("REQ-599a: runtime_classpath(resolve=False)", _classpath),
    ("REQ-599c: maven.copy_artifacts", _copy_artifacts),
    ("REQ-599c: classify == detect_build_system for fixtures", _fixture_parity),
    ("REQ-599b: import graph (P-6)", _import_graph),
    ("REQ-599a: build_cli", _build_cli),
    ("REQ-597: ant adapter (Task 19)", _ant),
    ("REQ-598: eclipse adapter (Task 20)", _eclipse),
]
