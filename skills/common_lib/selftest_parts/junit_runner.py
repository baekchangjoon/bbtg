# -*- coding: utf-8 -*-
"""junit_runner selftest (4d Task 21, REQ-602a·b·c, REQ-599b·d).

캐시는 임시 디렉터리 아래에서만 쓴다(~/.cache/bbtg/test-lib 를 건드리지 않는다). 실제 Console Standalone jar 는 ~/.m2 에서 읽기만 한다.
"""
from __future__ import annotations

import json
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
_JAVA_ROOT = Path(os.environ.get("BBTG_JVM_DIR") or (Path.home() / "Library" / "Java" / "JavaVirtualMachines"))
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
    """도구 JDK 후보(JAVA_HOME → J17 기본) 중 javac 메이저 ≥ 17 인 첫 홈. 없으면 None → SKIP (호스트 JAVA_HOME 이 11 이면 FAIL 이 아니라 J17 기본/SKIP)."""
    from common_lib.run_resources import javac_major
    home = os.environ.get("JAVA_HOME", "")
    for cand in (home, str(_J17_DEFAULT)):
        javac = Path(cand) / "bin" / "javac" if cand else None
        if javac is not None and javac.exists() and (javac_major(str(javac)) or 0) >= 17:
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

        # ── Fix round 1 ──
        _fix_round_1(check, jr, base, maven_mod, unavailable)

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


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _fix_round_1(check, jr, base: Path, maven_mod, unavailable):
    """Task 21 fix round 1: 테스트 타임아웃(call 단계), manifest 형식, 예외 경로, 임시 디렉터리. 부분마다 예외를 실패 한 줄로."""
    import traceback
    for part in (_fr1_timeout, _fr1_manifest, _fr1_exceptions, _fr1_tmpdir):
        try:
            part(check, jr, base, maven_mod, unavailable)
        except Exception:  # noqa: BLE001
            check("Task 21 fix round 1 part %s runs without exception" % part.__name__, traceback.format_exc()[-600:], None)


def _fr1_timeout(check, jr, base, maven_mod, unavailable):
    import sys
    from common_lib import executor_build
    from common_lib.build_adapters.base import BuildOptions, BuildStep
    from common_lib import source_layout as sl

    # 1. 잠자는 가짜 Console → TestTimeout, 프로세스 그룹 종료
    marker = base / "sleeper.pid"
    sleeper = [sys.executable, "-c", "import os,time; open(%r,'w').write(str(os.getpid())); print('started', flush=True); time.sleep(60)" % str(marker)]
    started = time.time()
    err = None
    try:
        jr._run_console(sleeper, base, dict(os.environ), timeout=2)
    except jr.TestTimeout as exc:
        err = exc
    elapsed = time.time() - started
    pid = int(marker.read_text()) if marker.exists() else -1
    check("REQ-602c: junit_runner._run_console timeout → TestTimeout carrying output, process group killed (sleeping fake Console)",
          (type(err).__name__, "started" in (err.output if err else ""), pid > 0 and not _pid_alive(pid), elapsed < 20),
          ("TestTimeout", True, True, True))

    seen = {}

    def hung_call(timeout=None):
        seen["timeout"] = timeout
        raise jr.TestTimeout("partial output\n")
    step = BuildStep(argv=None, cwd=base, call=hung_call, label="ant junit")
    got = executor_build.run_test(step, None, timeout=7, run_id=None)
    ok_step = BuildStep(argv=None, cwd=base, call=lambda timeout=None: 0, label="x")
    check("REQ-602c: executor_build.run_test passes timeout into step.call and maps TestTimeout → timed_out True (existing timeout branches run)",
          (seen.get("timeout"), got[1], got[3], got[4], executor_build.run_test(ok_step, None, timeout=5, run_id=None)),
          (7, "partial output\n", True, [], (0, "", "", False, [])))

    from common_lib.build_adapters.ant import AntAdapter
    from common_lib.build_adapters.eclipse import EclipseAdapter
    module = sl.Module(".", "demo", ("src",), (), sl.BBTG_TEST_ROOT, sl.BBTG_TEST_RESOURCES, "bin", 8, "jar")
    captured = []
    original = jr.run
    jr.run = lambda *args, **kw: captured.append(kw.get("timeout")) or 0
    try:
        for cls in (AntAdapter, EclipseAdapter):
            cls().test_step(base, module, "x.YTest", {"mode": "task", "source": "fallback"}, [], {}, BuildOptions()).call(timeout=42)
    finally:
        jr.run = original
    check("REQ-602c: ant/eclipse test_step call(timeout) forwards timeout to junit_runner.run", captured, [42, 42])



def _fr1_manifest(check, jr, base, maven_mod, unavailable):
    # 2. manifest 가 dict 가 아니면 무효 → 다시 받기
    counter = base / "counter-fr1.txt"
    copier = _fake_copier(counter)
    cache = base / "cache-fr1"
    target = jr.ensure_test_lib(11, "mysql", copier=copier, cache=cache)
    (target / jr.MANIFEST).write_text("[1, 2]", encoding="utf-8")
    again = _err(lambda: jr.ensure_test_lib(11, "mysql", copier=copier, cache=cache))
    check("REQ-602b: manifest that is not a JSON object → invalid cache → re-download (no AttributeError)",
          (again, _calls(counter), json.loads((target / jr.MANIFEST).read_text(encoding="utf-8")).get("coordinates") is not None),
          (None, 2, True))



def _fr1_exceptions(check, jr, base, maven_mod, unavailable):
    import subprocess
    copier = _fake_copier(base / "counter-fr1e.txt")
    # 3. 예외 경로
    blocker = base / "not-a-dir"
    blocker.write_text("x", encoding="utf-8")
    check("REQ-602b: cache directory not creatable (OSError) → build_unsupported: test libraries unavailable (… use --test-lib-dir)",
          _err(lambda: jr.ensure_test_lib(17, "mysql", copier=copier, cache=blocker / "cache")), unavailable)

    def slow_runner(cmd, cwd, timeout=900):
        raise subprocess.TimeoutExpired(cmd, timeout)
    check("REQ-602b: maven.copy_artifacts per-coordinate timeout → BuildFailed build_failed: (no traceback)",
          _err(lambda: maven_mod.copy_artifacts(["g:a:1"], base / "slow-dest", runner=slow_runner)),
          "BuildFailed: build_failed: mvn dependency:copy g:a:1 timed out after 900s")

    trunc = base / "trunc-rep"
    trunc.mkdir()
    (trunc / jr.JUPITER_REPORT).write_text('<?xml version="1.0"?>\n<testsuite name="JUnit Jupiter" tests="1"><testcase name="a()" classname="p.A"', encoding="utf-8")
    report_err = _err(lambda: jr.normalize_reports(trunc, base / "trunc-sure"))
    check("REQ-602a: truncated Console report → BuildFailed build_failed: test report unreadable: <path> (no ParseError traceback)",
          (report_err or "").split(" (")[0], "BuildFailed: build_failed: test report unreadable: %s" % (trunc / jr.JUPITER_REPORT))



def _fr1_tmpdir(check, jr, base, maven_mod, unavailable):
    copier = _fake_copier(base / "counter-fr1t.txt")
    # 4. 임시 디렉터리: mkdtemp(prefix=".tmp-"), 잠금 아래 1시간 넘은 .tmp-* 정리
    cache4 = base / "cache-tmp"
    cache4.mkdir()
    old, fresh = cache4 / ".tmp-stale", cache4 / ".tmp-recent"
    old.mkdir()
    fresh.mkdir()
    two_hours = time.time() - 7200
    os.utime(str(old), (two_hours, two_hours))
    made = []
    real_mkdtemp = jr.tempfile.mkdtemp

    def spy(*args, **kw):
        path = real_mkdtemp(*args, **kw)
        made.append((kw.get("prefix"), Path(kw.get("dir")) == cache4, Path(path).parent == cache4))
        return path
    jr.tempfile.mkdtemp = spy
    try:
        jr.ensure_test_lib(21, "mariadb", copier=copier, cache=cache4)
    finally:
        jr.tempfile.mkdtemp = real_mkdtemp
    check("REQ-602b: download dir = tempfile.mkdtemp(prefix=\".tmp-\", dir=cache); stale .tmp-* (> 1h) removed under the lock, recent kept",
          (made, old.exists(), fresh.exists()), ([(".tmp-", True, True)], False, True))
