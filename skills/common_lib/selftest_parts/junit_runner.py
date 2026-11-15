# -*- coding: utf-8 -*-
"""junit_runner selftest (4d Task 21, REQ-602a·b·c, REQ-599b·d).

캐시는 임시 디렉터리 아래에서만 쓴다(~/.cache/bbtg/test-lib 를 건드리지 않는다). 실제 Console Standalone jar 는 ~/.m2 에서 읽기만 한다.
"""
from __future__ import annotations

import multiprocessing
import os
import shutil
import tempfile
import time
import zipfile
from pathlib import Path

_HERE = Path(__file__).resolve().parent
_COMMON = _HERE.parent
_SKILLS = _COMMON.parent
_REPO = _SKILLS.parent
_M2 = Path.home() / ".m2" / "repository"
_JAVA_ROOT = Path.home() / "Library" / "Java" / "JavaVirtualMachines"
_J17_DEFAULT = _JAVA_ROOT / "corretto-17.0.18" / "Contents" / "Home"
CONSOLE_JAR = _M2 / "org/junit/platform/junit-platform-console-standalone/1.10.2/junit-platform-console-standalone-1.10.2.jar"


def _err(call):
    try:
        call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)
    return None


def _empty_jar(path: Path) -> None:
    with zipfile.ZipFile(str(path), "w") as zf:
        zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n")


def _fake_copier(counter: Path):
    """좌표마다 빈 jar 를 쓰고 counter 파일에 한 줄 덧붙인다(O_APPEND — 프로세스 간 원자적)."""
    def copier(coords, dest):
        with open(str(counter), "a", encoding="utf-8") as fh:
            fh.write("call\n")
        time.sleep(0.3)                                       # 경쟁 창을 넓힌다
        dest = Path(dest)
        dest.mkdir(parents=True, exist_ok=True)
        out = []
        for coord in coords:
            parts = coord.split(":")
            jar = dest / ("%s-%s.jar" % (parts[1], parts[2]))
            _empty_jar(jar)
            out.append(jar)
        return out
    return copier


def _calls(counter: Path) -> int:
    return len(counter.read_text(encoding="utf-8").splitlines()) if counter.exists() else 0


def _mp_worker(cache, counter, barrier, result_file):
    """fork 자식: 동시에 같은 키를 ensure 한다."""
    from common_lib import junit_runner as jr
    barrier.wait(10)
    got = jr.ensure_test_lib(17, "mysql", copier=_fake_copier(Path(counter)), cache=Path(cache))
    manifest = (got / jr.MANIFEST).is_file()
    Path(result_file).write_text("%s|%s" % (got, manifest), encoding="utf-8")


def _java_home():
    home = os.environ.get("JAVA_HOME", "")
    for cand in (home, str(_J17_DEFAULT)):
        if cand and (Path(cand) / "bin" / "javac").exists():
            return cand
    return None


class _FakeAdapter:
    """junit_runner.run 이 부르는 어댑터 메서드만 (runtime_classpath·test_reports_dir)."""
    id = "eclipse"

    def runtime_classpath(self, root, module, opts, resolve, runner=None):
        from common_lib.build_adapters.base import ClasspathResult
        return ClasspathResult("classes_dir", "app/classes", "app/lib", ("classes", "lib/000-extra"), {"resolved": resolve})

    def test_reports_dir(self, root, module, run_id, task=None):
        return Path(root) / ".bbtg/build/test-reports" / str(run_id)


_APP_SRC = "package app;\npublic class Greeter { public static String hi() { return \"hi\"; } }\n"
_PASS_A = ("package demo;\nimport org.junit.jupiter.api.*;\nclass AlphaBlackBoxTest {\n"
           "  @Test void greets() { Assertions.assertEquals(\"hi\", app.Greeter.hi()); }\n"
           "  @Test void resource() { Assertions.assertNotNull(getClass().getResource(\"/demo/data.txt\")); }\n"
           "  @Test @Tag(\"diagnostic\") void diag() { Assertions.fail(\"diagnostic must be excluded\"); }\n}\n")
_PASS_B = ("package demo;\nimport org.junit.jupiter.api.*;\nclass BetaBlackBoxTest {\n"
           "  @Test void env() { Assertions.assertEquals(\"s3cr3t-pw\", System.getenv(\"BBTG_DB_PASSWORD\")); }\n"
           "  @Test void prop() { Assertions.assertEquals(\"jdbc:x\", System.getProperty(\"test.db.url\")); }\n}\n")
_FAIL_B = _PASS_B.replace('"jdbc:x"', '"jdbc:other"')
_BROKEN = "package demo;\nclass AlphaBlackBoxTest { void x() { int y = ; } }\n"


def _project(base: Path, alpha: str, beta: str) -> Path:
    root = Path(tempfile.mkdtemp(prefix="jr-proj-", dir=str(base)))
    (root / "app/classes/app").mkdir(parents=True)
    (root / "app/lib/000-extra").mkdir(parents=True)
    (root / "app/src/app").mkdir(parents=True)
    (root / "app/src/app/Greeter.java").write_text(_APP_SRC, encoding="utf-8")
    (root / "bbtg-test/java/demo").mkdir(parents=True)
    (root / "bbtg-test/resources/demo").mkdir(parents=True)
    (root / "bbtg-test/resources/demo/data.txt").write_text("x", encoding="utf-8")
    (root / "bbtg-test/java/demo/AlphaBlackBoxTest.java").write_text(alpha, encoding="utf-8")
    (root / "bbtg-test/java/demo/BetaBlackBoxTest.java").write_text(beta, encoding="utf-8")
    return root


def run(check, skips, jdk):
    from common_lib import junit_runner as jr
    from common_lib import test_compat
    from common_lib.build_adapters import maven as maven_mod
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.runtime_adapters import lint
    from common_lib import source_layout as sl

    base = Path(tempfile.mkdtemp(prefix="bbtg-jr-"))
    try:
        # ── 좌표 ──
        coords = jr.coordinates(8, "mysql")
        check("REQ-602b: coordinates from test_compat (equal to SKILL guidance list, no rest-assured)",
              (coords == test_compat.test_lib_coordinates(8, "mysql"), coords, any("rest-assured" in c for c in coords)),
              (True, sorted([
                  "com.github.tomakehurst:wiremock-jre8-standalone:2.35.2", "com.mysql:mysql-connector-j:8.3.0",
                  "org.apiguardian:apiguardian-api:1.1.2", "org.junit.jupiter:junit-jupiter-api:5.10.2",
                  "org.junit.jupiter:junit-jupiter-engine:5.10.2", "org.junit.jupiter:junit-jupiter-params:5.10.2",
                  "org.junit.platform:junit-platform-commons:1.10.2", "org.junit.platform:junit-platform-console-standalone:1.10.2",
                  "org.junit.platform:junit-platform-engine:1.10.2", "org.junit.platform:junit-platform-launcher:1.10.2",
                  "org.opentest4j:opentest4j:1.3.0"]), False))

        # ── 캐시: 두 프로세스 동시 ensure ──
        cache = base / "cache"
        counter = base / "counter.txt"
        ctx = multiprocessing.get_context("fork")             # selftest.py 는 최상위 코드라 spawn 이면 자식이 스위트를 다시 돈다
        barrier = ctx.Barrier(2)
        results = [base / "r1.txt", base / "r2.txt"]
        procs = [ctx.Process(target=_mp_worker, args=(str(cache), str(counter), barrier, str(r))) for r in results]
        for p in procs:
            p.start()
        for p in procs:
            p.join(60)
        outs = [r.read_text(encoding="utf-8") if r.exists() else "" for r in results]
        key = test_compat.coordinates_key(jr.coordinates(17, "mysql"))
        check("REQ-602b: cache — two processes concurrently ensure the same key → one download (copier call counter in a shared file), both see manifest",
              ([p.exitcode for p in procs], _calls(counter), outs[0] == outs[1], outs[0].endswith("|True"),
               outs[0].split("|")[0] == str(cache / key), sorted(x.name for x in cache.iterdir() if x.name.startswith(".tmp-"))),
              ([0, 0], 1, True, True, True, []))

        # ── 손상된 캐시 → 다시 받기 ──
        copier = _fake_copier(counter)
        target = jr.ensure_test_lib(17, "mysql", copier=copier, cache=cache)
        reuse = _calls(counter)
        jar = sorted(target.glob("*.jar"))[0]
        jar.write_bytes(b"corrupted")
        jr.ensure_test_lib(17, "mysql", copier=copier, cache=cache)
        after_sha = _calls(counter)
        (target / jr.MANIFEST).unlink()
        again = jr.ensure_test_lib(17, "mysql", copier=copier, cache=cache)
        after_manifest = _calls(counter)
        check("REQ-602b: corrupted cache (sha mismatch / missing manifest) → re-download",
              (reuse, after_sha, after_manifest, (again / jr.MANIFEST).is_file(), zipfile.is_zipfile(str(again / jar.name))),
              (1, 2, 3, True, True))

        # ── copier 없음·--test-lib-dir ──
        unavailable = "BuildUnsupported: build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)"
        empty_dir = base / "empty-lib"
        empty_dir.mkdir()
        check("REQ-602b: copier None and no --test-lib-dir → build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)",
              (_err(lambda: jr.ensure_test_lib(17, "mysql", copier=None, cache=base / "cache-none")),
               _err(lambda: jr.ensure_test_lib(17, "mysql", explicit_dir=empty_dir, copier=copier, cache=base / "cache-none")),
               (base / "cache-none").exists()),
              (unavailable, unavailable, False))
        explicit = base / "my-lib"
        explicit.mkdir()
        _empty_jar(explicit / "x-1.jar")
        before = _calls(counter)
        check("REQ-602b: --test-lib-dir used as-is",
              (jr.ensure_test_lib(17, "mysql", explicit_dir=explicit, copier=copier, cache=base / "cache-x"), _calls(counter) - before,
               (base / "cache-x").exists()),
              (explicit, 0, False))

        # ── maven.copy_artifacts (runner 주입 — 가짜 mvn) ──
        dest = base / "copy-dest"
        seen = []

        def runner(cmd, cwd, timeout=900):
            seen.append(list(cmd))
            return 0, ""
        got = maven_mod.copy_artifacts(["g:a:1", "org.x:y:2.0"], dest, runner=runner)
        original = maven_mod.shutil.which
        maven_mod.shutil.which = lambda name: None
        try:
            absent = _err(lambda: maven_mod.copy_artifacts(["g:a:1"], dest))
        finally:
            maven_mod.shutil.which = original
        check("REQ-602b: maven.copy_artifacts argv per coordinate == [mvn, -q, dependency:copy, -Dartifact=g:a:v, -DoutputDirectory=<dest>] (runner injected); mvn absent → same reason",
              (seen, got, absent),
              ([["mvn", "-q", "dependency:copy", "-Dartifact=g:a:1", "-DoutputDirectory=%s" % dest],
                ["mvn", "-q", "dependency:copy", "-Dartifact=org.x:y:2.0", "-DoutputDirectory=%s" % dest]],
               [dest / "a-1.jar", dest / "y-2.0.jar"], unavailable))

        # ── 빌드 lint ──
        rel = "skills/common_lib/junit_runner.py"
        check("REQ-599b: junit_runner.py has 0 BUILD_TOKENS hits (lint.scan_build on that file)",
              (rel in lint.BUILD_TARGETS, rel in lint.missing_targets(_REPO), [h for h in lint.scan_build(_REPO) if h[0] == rel]),
              (True, False, []))

        # ── console_argv ──
        from common_lib.toolchain import Jdk
        tool = Jdk("/jdk17", 17)
        argv = jr.console_argv(Path("/lib/cs.jar"), tool, ["/t/classes", "/lib/a.jar"], ["demo.ATest", "demo.BTest"], Path("/r/run1"),
                               ["-Dtest.db.url=jdbc:x"], include_tags=["slow"], exclude_tags=("diagnostic",))
        check("REQ-602a: console_argv exact list incl. --include-tag/--exclude-tag diagnostic",
              (argv, jr.console_argv(Path("/lib/cs.jar"), tool, ["/t/classes"], ["demo.ATest"], Path("/r/run1"), [])[-2:]),
              (["/jdk17/bin/java", "-Dtest.db.url=jdbc:x", "-jar", "/lib/cs.jar", "execute", "--class-path", os.pathsep.join(["/t/classes", "/lib/a.jar"]),
                "--select-class", "demo.ATest", "--select-class", "demo.BTest", "--reports-dir", "/r/run1", "--details=tree", "--disable-banner",
                "--include-tag", "slow", "--exclude-tag", "diagnostic"],
               ["--exclude-tag", "diagnostic"]))

        # ── normalize_reports (합성 XML 2클래스) ──
        rep = base / "rep"
        rep.mkdir()
        (rep / "TEST-junit-jupiter.xml").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n<testsuite name="JUnit Jupiter" tests="5" skipped="1" failures="1" errors="1" time="0.1">\n'
            '<properties><property name="java.version" value="17"/></properties>\n'
            '<testcase name="a()" classname="p.ATest" time="0.01"/>\n'
            '<testcase name="b()" classname="p.ATest" time="0.01"><failure message="boom" type="X"><![CDATA[trace]]></failure></testcase>\n'
            '<testcase name="c()" classname="p.ATest" time="0"><skipped><![CDATA[disabled]]></skipped></testcase>\n'
            '<testcase name="d()" classname="p.BTest" time="0.02"><error message="npe" type="Y">t</error></testcase>\n'
            '<testcase name="e()" classname="p.BTest" time="0.02"><system-out>hello</system-out></testcase>\n'
            '</testsuite>\n', encoding="utf-8")
        (rep / "TEST-junit-vintage.xml").write_text('<testsuite name="JUnit Vintage" tests="0" skipped="0" failures="0" errors="0"/>', encoding="utf-8")
        sure = base / "surefire-reports"
        sure.mkdir()
        (sure / "TEST-stale.Old.xml").write_text("<testsuite tests='9'/>", encoding="utf-8")
        written = jr.normalize_reports(rep, sure)
        import xml.etree.ElementTree as ET

        def attrs(path):
            r = ET.parse(str(path)).getroot()
            return (r.get("name"), r.get("tests"), r.get("failures"), r.get("errors"), r.get("skipped"),
                    [(c.get("classname"), c.get("name")) for c in r.findall("testcase")])
        from common_lib.coverage_tools import _parse_gradle_test_results
        check("REQ-602a: normalize_reports splits TEST-junit-jupiter.xml into TEST-<FQN>.xml per class with recomputed counts",
              ([p.name for p in written], sorted(p.name for p in sure.glob("TEST-*.xml")), [attrs(p) for p in written],
               _parse_gradle_test_results(sure)),
              (["TEST-p.ATest.xml", "TEST-p.BTest.xml"], ["TEST-p.ATest.xml", "TEST-p.BTest.xml"],
               [("p.ATest", "3", "1", "0", "1", [("p.ATest", "a()"), ("p.ATest", "b()"), ("p.ATest", "c()")]),
                ("p.BTest", "2", "0", "1", "0", [("p.BTest", "d()"), ("p.BTest", "e()")])],
               (5, 1, 1, 1)))

        # ── 컴파일 classpath 순서 ──
        compile_cp, run_cp = jr.classpaths([Path("/tl/a.jar"), Path("/tl/b.jar")], Path("/app/classes"), [Path("/lib/000-x.jar"), Path("/lib/001-y")],
                                           Path("/m/.bbtg/build/test-classes"))
        check("REQ-602a: compile classpath order test-lib, app, runtime lib",
              (compile_cp, run_cp),
              (["/tl/a.jar", "/tl/b.jar", "/app/classes", "/lib/000-x.jar", "/lib/001-y"],
               ["/m/.bbtg/build/test-classes", "/tl/a.jar", "/tl/b.jar", "/app/classes", "/lib/000-x.jar", "/lib/001-y"]))

        # ── test_step: --test-task 거부, 그 밖은 call 단계 ──
        from common_lib.build_adapters.ant import AntAdapter
        from common_lib.build_adapters.eclipse import EclipseAdapter
        module = sl.Module(".", "demo", ("src",), (), sl.BBTG_TEST_ROOT, sl.BBTG_TEST_RESOURCES, "bin", 8, "jar")
        task_inv = {"mode": "task", "source": "--test-task", "task": "t"}
        steps = []
        for cls in (AntAdapter, EclipseAdapter):
            refused = _err(lambda: cls().test_step(base, module, "x.YTest", task_inv, [], {}, BuildOptions()))
            step = cls().test_step(base, module, "x.YTest", {"mode": "task", "source": "fallback"}, ["-Dtest.db.url=u"],
                                   {"BBTG_DB_PASSWORD": "pw"}, BuildOptions())
            steps.append((refused, step.argv, callable(step.call), step.env, step.label))
        check("REQ-602a: ant/eclipse test_step with --test-task → build_unsupported: … test task option",
              steps,
              [("BuildUnsupported: build_unsupported: ant build does not support --test-task/--test-cmd (ant/eclipse test task option)", None, True,
                {"BBTG_DB_PASSWORD": "pw"}, "ant junit"),
               ("BuildUnsupported: build_unsupported: eclipse build does not support --test-task/--test-cmd (ant/eclipse test task option)", None, True,
                {"BBTG_DB_PASSWORD": "pw"}, "eclipse junit")])

        # ── 종료 코드 (J17·실제 Console Standalone) ──
        home = _java_home()
        if home is None or not CONSOLE_JAR.is_file():
            skips.append(("REQ-602c: exit codes", "JDK 17 or %s missing" % CONSOLE_JAR))
            return
        _exit_codes(check, jr, base, home, module)
    finally:
        shutil.rmtree(str(base), ignore_errors=True)


def _exit_codes(check, jr, base: Path, home: str, module):
    import subprocess
    from common_lib.build_adapters.base import BuildOptions

    lib = base / "test-lib"
    lib.mkdir()
    shutil.copy2(str(CONSOLE_JAR), str(lib / CONSOLE_JAR.name))
    for rel in ("org/junit/jupiter/junit-jupiter-api/5.10.2/junit-jupiter-api-5.10.2.jar",
                "org/junit/jupiter/junit-jupiter-engine/5.10.2/junit-jupiter-engine-5.10.2.jar",
                "org/opentest4j/opentest4j/1.3.0/opentest4j-1.3.0.jar"):
        if (_M2 / rel).is_file():                              # 실제 캐시처럼 jupiter jar 가 Console jar 와 함께 있어도 엔진 중복 없이 돈다
            shutil.copy2(str(_M2 / rel), str(lib / Path(rel).name))
    javac = str(Path(home) / "bin" / "javac")

    def project(alpha, beta):
        root = _project(base, alpha, beta)
        subprocess.run([javac, "--release", "8", "-Xlint:-options", "-d", str(root / "app/classes"), str(root / "app/src/app/Greeter.java")],
                       check=True, capture_output=True)
        return root

    def go(root, selection, run_id):
        opts = BuildOptions(test_lib_dir=str(lib), tool_java_home=home, run_id=run_id, dialect="mysql")
        jr.TRACE = []
        try:
            rc = jr.run(root, module, _FakeAdapter(), selection, {"mode": "task", "source": "fallback"},
                        ["-Dtest.db.url=jdbc:x", "-DexcludedGroups=diagnostic"], {"BBTG_DB_PASSWORD": "s3cr3t-pw"}, opts, java_release=8)
            return rc, list(jr.TRACE)
        finally:
            jr.TRACE = None

    import contextlib
    import io
    ok_root = project(_PASS_A, _PASS_B)
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc_ok, trace = go(ok_root, "", "r1")
    out_ok = buf.getvalue()
    sure = sorted(p.name for p in (ok_root / "target/surefire-reports").glob("TEST-*.xml"))
    fail_root = project(_PASS_A, _FAIL_B)
    with contextlib.redirect_stdout(io.StringIO()):
        rc_fail, _ = go(fail_root, "demo.*BlackBoxTest", "r2")
    broken_root = project(_BROKEN, _PASS_B)
    buf_b = io.StringIO()
    with contextlib.redirect_stdout(buf_b):
        rc_broken, _ = go(broken_root, "", "r3")
    with contextlib.redirect_stdout(io.StringIO()):
        rc_zero, _ = go(project(_PASS_A, _PASS_B), "NoSuchTest", "r4")
    check("REQ-602c: exit codes — passing suite 0, failing test 1, compile error 2 (build_failed:), zero tests 1",
          (rc_ok, rc_fail, rc_broken, "build_failed: test compile failed:" in buf_b.getvalue(), rc_zero,
           "Tests run: 4, Failures: 0, Errors: 0, Skipped: 0" in out_ok, sure,
           (ok_root / ".bbtg/build/test-reports/r1/TEST-junit-jupiter.xml").is_file()),
          (0, 1, 2, True, 1, True, ["TEST-demo.AlphaBlackBoxTest.xml", "TEST-demo.BetaBlackBoxTest.xml"], True))

    javac_argv = next((a for kind, a, _e in trace if kind == "javac"), [])
    console = next(((a, e) for kind, a, e in trace if kind == "console"), ([], {}))
    cp = javac_argv[javac_argv.index("-cp") + 1].split(os.pathsep) if "-cp" in javac_argv else []
    check("REQ-602a: compile classpath order test-lib, app, runtime lib (real run: javac --release 8 -encoding UTF-8 once)",
          ([Path(x).parent.name for x in cp], javac_argv[1:5], javac_argv.count("-encoding")),
          (["test-lib"] * len(list((base / "test-lib").glob("*.jar"))) + ["app", "lib"], ["--release", "8", "-encoding", "UTF-8"], 1))
    joined = " ".join(str(a) for a in console[0])
    check("REQ-599d: console env carries BBTG_DB_PASSWORD, argv does not",
          (console[1].get("BBTG_DB_PASSWORD"), "s3cr3t-pw" in joined, "-DexcludedGroups=diagnostic" in console[0],
           console[0][-2:]),
          ("s3cr3t-pw", False, False, ["--exclude-tag", "diagnostic"]))
