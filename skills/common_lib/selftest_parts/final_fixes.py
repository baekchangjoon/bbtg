# -*- coding: utf-8 -*-
"""4d 최종 리뷰 수정 selftest (final-fix I-1·I-2·I-3·m-1·m-3) — executor_build 공통 흐름·빌드 어댑터 runner env."""
from __future__ import annotations

import contextlib
import io
import shutil
import tempfile
import traceback
from pathlib import Path


def _err(call):
    try:
        return call()
    except BaseException as exc:  # noqa: BLE001 — SystemExit 포함
        return "%s: %s" % (type(exc).__name__, exc)


def run(check, skips, jdk):
    tmp = Path(tempfile.mkdtemp(prefix="4d-ff-")).resolve()
    try:
        for name, part in (("I-1", lambda: _module_mismatch(check, tmp)), ("I-2", lambda: _runner_env(check, tmp)),
                           ("I-3", lambda: _package_unsupported(check, tmp)), ("m-1", lambda: _package_print_redacted(check, tmp)),
                           ("m-3", lambda: _boot_tool_build(check, tmp))):
            try:
                part()
            except Exception:  # noqa: BLE001 — 미구현·회귀를 실패 한 줄로
                check("final-fix part %s runs without exception" % name, traceback.format_exc()[-600:], None)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _module_mismatch(check, tmp):
    from common_lib import executor_build as eb
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.selftest_parts import mm_fixture
    root = mm_fixture.materialize(tmp / "mm")

    def mod(opt_module, rt_module):
        rt = {"module": rt_module} if rt_module else {}
        return eb.resolve(root, BuildOptions(module=opt_module), rt, "R1", check_tool=False).module.path
    check("final-fix I-1: --module differs from runtime.json module → BuildPrecheck naming both and the prepare-test-env re-run; equal/one-sided keep working",
          (_err(lambda: mod("batch-app", "cron-app")), _err(lambda: mod("batch-app", "batch-app")), _err(lambda: mod("cron-app", None)),
           _err(lambda: mod(None, "cron-app")), _err(lambda: mod("./batch-app/", "batch-app"))),
          ("BuildPrecheck: --module batch-app differs from runtime.json module cron-app — re-run prepare-test-env --module batch-app",
           "batch-app", "cron-app", "cron-app", "batch-app"))


def _runner_env(check, tmp):
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.build_adapters.gradle import GradleAdapter
    from common_lib.build_adapters.maven import MavenAdapter
    from common_lib.source_layout import Module
    jdk8 = str(tmp / "jdk8")
    seen = {}

    def runner_for(key, make_jar=None):
        def runner(cmd, cwd, timeout=900, env=None):
            seen[key] = (env or {}).get("JAVA_HOME")
            if make_jar:
                make_jar()
            return 0, ""
        return runner

    groot = tmp / "g"
    groot.mkdir()
    (groot / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    (groot / "settings.gradle").write_text("rootProject.name = 'g'\n", encoding="utf-8")
    (groot / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
    gmod = Module(".", "g", ("src/main/java",), ("src/main/resources",), "src/test/java", "src/test/resources", "build/classes/java/main", 17, "jar")

    def gjar():
        (groot / "build/libs").mkdir(parents=True, exist_ok=True)
        (groot / "build/libs/g.jar").write_bytes(b"PK")
    GradleAdapter().runtime_classpath(groot, gmod, BuildOptions(build_java_home=jdk8), True, runner_for("gradle", gjar))
    GradleAdapter().runtime_classpath(groot, gmod, BuildOptions(), True, runner_for("gradle-none", gjar))
    mroot = tmp / "m"
    mroot.mkdir()
    (mroot / "pom.xml").write_text("<project><artifactId>a</artifactId><version>1</version></project>\n", encoding="utf-8")
    mmod = Module(".", "a", ("src/main/java",), ("src/main/resources",), "src/test/java", "src/test/resources", "target/classes", 17, "jar")
    MavenAdapter().copy_runtime_libs(mroot, mmod, BuildOptions(build_java_home=jdk8), runner_for("maven"))
    legacy = []
    MavenAdapter().copy_runtime_libs(mroot, mmod, BuildOptions(build_java_home=jdk8), lambda cmd, cwd, timeout=900: legacy.append(1) or (0, ""))
    gstep = GradleAdapter().package(groot, gmod, "plain_jar", BuildOptions(build_java_home=jdk8))
    mstep = MavenAdapter().package(mroot, mmod, "plain_jar", BuildOptions(build_java_home=jdk8))
    check("final-fix I-2: --build-java-home reaches the runtime_classpath(resolve=True) rebuild runner (Gradle package step, Maven copy-dependencies) "
          "and Gradle/Maven package() env; no flag → env unchanged; legacy 3-arg runners still work",
          (seen.get("gradle"), seen.get("maven"), seen.get("gradle-none") in (None, __import__("os").environ.get("JAVA_HOME")), legacy,
           (gstep.env or {}).get("JAVA_HOME"), (mstep.env or {}).get("JAVA_HOME")),
          (jdk8, jdk8, True, [1], jdk8, jdk8))


def _package_unsupported(check, tmp):
    from common_lib import executor_build as eb
    from common_lib.build_adapters import reasons
    from common_lib.build_adapters.base import BuildUnsupported

    class _Ctx:
        def run_package(self):
            raise BuildUnsupported(reasons.reason(reasons.GRADLE_JAR_AMBIGUOUS))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = _err(lambda: eb.package_or_exit(_Ctx()))
    check("final-fix I-3: package_or_exit maps BuildUnsupported (gradle jar ambiguous after packaging) → ❌ <reason> + EXIT_PRECHECK (3), no traceback",
          (code, out.getvalue().strip()), ("SystemExit: 3", "❌ " + reasons.reason(reasons.GRADLE_JAR_AMBIGUOUS)))


def _package_print_redacted(check, tmp):
    from common_lib import executor_build as eb
    from common_lib.build_adapters.base import BuildOptions, BuildStep

    class _Adapter:
        def package(self, root, module, packaging, opts):
            return BuildStep(argv=["ant", "-Ddb.password=s3cretX", "jar"], cwd=root, env={})
    ctx = eb.BuildContext(tmp, "ant", type(_Adapter()), _Adapter(), None, None, BuildOptions(), {"runtime": "plain"}, 8)
    saved = (eb.run_build_step, eb.refresh_runtime_json)
    out = io.StringIO()
    try:
        eb.run_build_step = lambda step: None
        eb.refresh_runtime_json = lambda c, runner=None: None
        with contextlib.redirect_stdout(out):
            ctx.run_package()
    finally:
        eb.run_build_step, eb.refresh_runtime_json = saved
    check("final-fix m-1: run_package '패키징:' line is redacted (secret -D value not printed)",
          ("s3cretX" in out.getvalue(), "패키징:" in out.getvalue()), (False, True))


def _boot_tool_build(check, tmp):
    from common_lib import executor_build as eb
    from common_lib.build_adapters import reasons
    from common_lib.build_adapters.base import BuildOptions
    root = tmp / "ant"
    root.mkdir()
    (root / "build.xml").write_text('<project name="a" default="jar"><target name="jar"><javac srcdir="src" destdir="build/classes" debug="true"/>'
                                    '<jar destfile="dist/a.jar" basedir="build/classes"/></target></project>\n', encoding="utf-8")
    (root / "src").mkdir()

    def res(rt):
        return eb.resolve(root, BuildOptions(), rt, "R3", check_tool=False).build
    check("final-fix m-3: Ant/Eclipse with runtime.json runtime boot → BuildPrecheck boot app requires maven or gradle at resolve; "
          "no runtime.json (static lookups) or non-Boot runtime passes",
          (_err(lambda: res({"runtime": "boot"})), _err(lambda: res({})), _err(lambda: res({"runtime": "plain"}))),
          ("BuildPrecheck: " + reasons.reason(reasons.BOOT_REQUIRES_MAVEN_OR_GRADLE, "ant"), "ant", "ant"))
    skills = Path(__file__).resolve().parent.parent.parent
    want = "ctx.test_step(a.test_classes, invocation, props, admin_env(admin_password, db_password) if ctx.build in executor_build.TOOL_JDK_BUILDS else {})"
    check("final-fix m-3: run-listener-tests / run-dbjob-tests merge admin env into Ant/Eclipse test_step (call step keeps the admin/app DB password env)",
          [want in (skills / x / "cli.py").read_text(encoding="utf-8") for x in ("run-listener-tests", "run-dbjob-tests")], [True, True])
