# -*- coding: utf-8 -*-
"""실행기 빌드 어댑터 이행 selftest (4d Task 16, REQ-599b·c, 602a, 600a + carry T4·T5·T14, P-5·P-8)."""
from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

_COMMON = Path(__file__).resolve().parent.parent
_SKILLS = _COMMON.parent
_REPO = _SKILLS.parent


def _err(call):
    try:
        return call()
    except BaseException as exc:  # noqa: BLE001 — SystemExit 포함
        return "%s: %s" % (type(exc).__name__, exc)


def _write(root: Path, files: dict) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            p.write_bytes(body)
        else:
            p.write_text(body, encoding="utf-8")
    return root


def _xml(tests, failures=0, errors=0, skipped=0):
    return ('<?xml version="1.0" encoding="UTF-8"?><testsuite name="x" tests="%d" failures="%d" errors="%d" skipped="%d"></testsuite>\n'
            % (tests, failures, errors, skipped))


def run(check, skips, jdk):
    from common_lib import coverage_tools as ct
    tmp = Path(tempfile.mkdtemp(prefix="t16-bw-")).resolve()
    import traceback
    for name, part in (("lint", lambda: _lint(check, tmp)), ("counts", lambda: _counts_unchanged(check, ct, tmp)),
                       ("report", lambda: _report_unchanged(check, ct, tmp)), ("module_aware", lambda: _module_aware(check, ct, tmp)),
                       ("carries", lambda: _carries(check, ct, tmp))):
        try:
            part()
        except Exception:  # noqa: BLE001 — 미구현·회귀를 실패 한 줄로
            check("Task 16 build_wiring part %s runs without exception" % name, traceback.format_exc()[-600:], None)


def _lint(check, tmp):
    from common_lib.runtime_adapters import lint
    check("REQ-599b: lint.scan_build(repo) == []", _err(lambda: lint.scan_build(_REPO)), [])
    explicit = ["skills/run-batch-job/cli.py", "skills/run-scheduled-job/cli.py", "skills/run-listener-tests/cli.py", "skills/run-dbjob-tests/cli.py",
                "skills/prepare-test-env/cli.py", "skills/common_lib/runtime_adapters/base.py", "skills/common_lib/startup_probe.py",
                "skills/common_lib/run_resources.py", "skills/common_lib/source_layout.py", "skills/common_lib/toolchain.py", "skills/common_lib/build_cli.py",
                "skills/common_lib/executor_build.py", "skills/common_lib/junit_runner.py"]   # fix round 1: 실행기 공통 흐름도 빌드 lint 대상; Task 21: junit_runner
    targets = getattr(lint, "BUILD_TARGETS", [])
    fake = _write(tmp / "lintrepo", {"skills/run-batch-job/cli.py": "x = 1\n"})
    check("REQ-599b: lint.missing_targets includes new BUILD_TARGETS",
          (set(explicit) <= set(targets), [t for t in targets if not t.endswith(".py")],
           sorted(set(t for t in targets if t.endswith(".py")) - set(explicit))
           == sorted(set(t for t in lint.RUNTIME_TARGETS + lint.FORMS_TARGETS if t.endswith(".py")) - set(explicit)),
           targets == sorted(set(targets)), "skills/common_lib/build_cli.py" in _err(lambda: lint.missing_targets(fake)),
           "skills/run-batch-job/cli.py" in _err(lambda: lint.missing_targets(fake)), _err(lambda: lint.missing_targets(_REPO))),
          (True, [], True, True, True, False, []))
    planted = _write(tmp / "lintrepo2", {
        "skills/run-batch-job/cli.py": "# mvn package in a comment is fine\nCMD = ['mvn', '-q']\nW = './mvnw'\n",
        "skills/common_lib/startup_probe.py": "p = root / '.classpath'\nq = adapter.classpath_strategy\nr = 'build.xml'\n",
        "skills/common_lib/toolchain.py": "a = 'dependency:copy-dependencies'\nb = '--init-script'\nc = 'ANT_HOME'\nd = 'gradlew'\n"})
    check("REQ-599b: scan_build masks comments, matches tokens on identifier boundaries and .classpath literally (not .classpath_strategy)",
          _err(lambda: sorted((h[0].rsplit("/", 1)[-1], h[1], h[2]) for h in lint.scan_build(planted))),
          sorted([("cli.py", 2, "mvn"), ("cli.py", 3, "mvnw"), ("startup_probe.py", 1, ".classpath"), ("startup_probe.py", 3, "build.xml"),
                  ("toolchain.py", 1, "dependency:copy-dependencies"), ("toolchain.py", 1, "copy-dependencies"), ("toolchain.py", 2, "--init-script"),
                  ("toolchain.py", 3, "ANT_HOME"), ("toolchain.py", 4, "gradlew")]))
    offenders = [str(p.relative_to(_REPO)) for p in sorted(list(_SKILLS.glob("run-*/cli.py")) + list((_SKILLS / "inspect-batch").glob("*.py")))
                 if "detect_build_system" in p.read_text(encoding="utf-8")]
    check("P-8: no skills/run-*/cli.py and no skills/inspect-batch/*.py references detect_build_system (0 hits)", offenders, [])


def _counts_unchanged(check, ct, tmp):
    g = _write(tmp / "gcounts", {"build.gradle": "plugins { id 'java' }\n", "build/test-results/test/TEST-a.xml": _xml(3, 1),
                                 "build/test-results/blackboxTest/TEST-b.xml": _xml(5, 0, 1)})
    m = _write(tmp / "mcounts", {"pom.xml": "<project/>\n"})
    got = (ct.parse_test_counts("x\nTests run: 4, Failures: 1, Errors: 0, Skipped: 2\n", m, {"system": "maven"}),
           ct.parse_test_counts("No tests to run.\n", m, {"system": "maven"}),
           ct.parse_test_counts("", g, {"system": "gradle", "task": "test"}),
           ct.parse_test_counts("", g, {"system": "gradle", "task": "blackboxTest"}),
           ct.parse_test_counts("", g, {"system": "gradle", "task": "nope"}),
           ct.parse_test_counts("", m, {"system": "maven"}),
           ct.parse_test_counts("> Task :test NO-SOURCE", tmp / "empty", {"system": "gradle", "task": "x"}))
    check("REQ-599c: parse_test_counts/generate_report with module=None unchanged — parse_test_counts",
          got, ((4, 1, 0, 2), (0, 0, 0, 0), (3, 1, 0, 0), (5, 0, 1, 0), (3, 1, 0, 0), (None, 0, 0, 0), (0, 0, 0, 0)))


class _Run:
    def __init__(self):
        self.cmds = []

    def __call__(self, cmd, **kw):
        self.cmds.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 0, "Analyzing 2 classes", "")


def _report_unchanged(check, ct, tmp):
    m = _write(tmp / "mrep", {"pom.xml": "<project/>\n", "target/classes/com/example/A.class": b"\xca\xfe", "srv/server-coverage.exec": b"x"})
    g = _write(tmp / "grep", {"build.gradle": "", "build/classes/java/main/x/B.class": b"\xca\xfe", "srv/server-coverage.exec": b"x"})
    fake = _Run()
    old = ct.subprocess.run
    ct.subprocess.run = fake
    try:
        ct.generate_report(m, m / "srv", Path("/j/cli.jar"), "com.example")
        ct.generate_report(g, g / "srv", Path("/j/cli.jar"), "com.example")
    finally:
        ct.subprocess.run = old
    check("REQ-599c: parse_test_counts/generate_report with module=None unchanged — generate_report",
          fake.cmds,
          [["java", "-jar", "/j/cli.jar", "report", str(m / "srv/server-coverage.exec"), "--classfiles", str(m / "target/classes/com/example"),
            "--sourcefiles", str(m / "src/main/java"), "--html", str(m / "target/site/server-coverage"),
            "--xml", str(m / "target/site/server-coverage/server-coverage.xml"), "--name", "Server Coverage"],
           ["java", "-jar", "/j/cli.jar", "report", str(g / "srv/server-coverage.exec"), "--classfiles", str(g / "build/classes/java/main"),
            "--sourcefiles", str(g / "src/main/java"), "--html", str(g / "build/reports/server-coverage"),
            "--xml", str(g / "build/reports/server-coverage/server-coverage.xml"), "--name", "Server Coverage"]])


class _AntStub:
    """Task 19 전까지 AntAdapter.test_reports_dir 는 미구현 — id·test_reports_dir 만 가진 가짜 (정규화 XML 디렉터리)."""
    id = "ant"

    def __init__(self, reports):
        self.reports = reports

    def test_reports_dir(self, root, module, run_id, task=None):
        return self.reports / (run_id or "none")


def _module_aware(check, ct, tmp):
    from common_lib import source_layout as sl
    from common_lib.build_adapters.gradle import GradleAdapter
    from common_lib.build_adapters.maven import MavenAdapter
    dot = sl.Module(".", "x", ("src/main/java",), ("src/main/resources",), "src/test/java", "src/test/resources", "target/classes", 17, "jar")
    ba = sl.Module("batch-app", "batch-app", ("src/java",), ("src/res",), "src/test/java", "src/test/resources", "target/classes", 11, "jar")
    rep = _write(tmp / "antrep", {"R9/TEST-a.xml": _xml(2), "R9/TEST-b.xml": _xml(3, 1, 0, 1), "R9/other.xml": _xml(50)})
    check("REQ-602a: parse_test_counts(adapter=ant) aggregates normalized TEST-*.xml",
          (_err(lambda: ct.parse_test_counts("[ 5 tests found ]", tmp, {"run_id": "R9"}, dot, _AntStub(rep))),
           _err(lambda: ct.parse_test_counts("", tmp, {"run_id": "R0"}, dot, _AntStub(rep)))),
          ((5, 1, 0, 1), (None, 0, 0, 0)))
    mm = _write(tmp / "mmcounts", {"pom.xml": "<project/>\n", "batch-app/target/surefire-reports/TEST-a.xml": _xml(7, 0, 2),
                                   "build.gradle": "", "batch-app/build/test-results/blackboxTest/TEST-c.xml": _xml(4)})
    check("REQ-602a: parse_test_counts(module=batch-app) reads <module>/target/surefire-reports (maven) and <module>/build/test-results/<task> (gradle)",
          (_err(lambda: ct.parse_test_counts("", mm, {"system": "maven"}, ba, MavenAdapter())),
           _err(lambda: ct.parse_test_counts("", mm, {"system": "gradle", "task": "blackboxTest"}, ba, GradleAdapter()))),
          ((7, 0, 2, 0), (4, 0, 0, 0)))
    groot = tmp / "gtrd"
    check("Carry T4: gradle test_reports_dir with a custom --test-task points at build/test-results/<task>",
          (_err(lambda: str(GradleAdapter().test_reports_dir(groot, dot, "r1", "blackboxTest").relative_to(groot))),
           _err(lambda: str(GradleAdapter().test_reports_dir(groot, ba, "r1", None).relative_to(groot))),
           _err(lambda: str(MavenAdapter().test_reports_dir(groot, ba, "r1", "verify").relative_to(groot)))),
          ("build/test-results/blackboxTest", "batch-app/build/test-results/test", "batch-app/target/surefire-reports"))
    # maven 모듈 "." + 어댑터 = module=None (R-1)
    m = _write(tmp / "mrep2", {"pom.xml": "<project/>\n", "target/classes/com/example/A.class": b"\xca\xfe", "srv/server-coverage.exec": b"x"})
    mm2 = _write(tmp / "mmrep", {"pom.xml": "<project/>\n", "batch-app/target/classes/com/example/A.class": b"\xca\xfe", "srv/server-coverage.exec": b"x"})
    fake = _Run()
    old = ct.subprocess.run
    ct.subprocess.run = fake
    try:
        ct.generate_report(m, m / "srv", Path("/j/cli.jar"), "com.example")
        _err(lambda: ct.generate_report(m, m / "srv", Path("/j/cli.jar"), "com.example", dot, MavenAdapter()))
        _err(lambda: ct.generate_report(mm2, mm2 / "srv", Path("/j/cli.jar"), "com.example", ba, MavenAdapter()))
    finally:
        ct.subprocess.run = old
    check("REQ-599c: generate_report(module='.', adapter=maven) == module=None; module batch-app uses class_output_dirs·coverage_report_dir·source_roots",
          (len(fake.cmds) == 3 and fake.cmds[0] == fake.cmds[1], fake.cmds[2] if len(fake.cmds) == 3 else None),
          (True, ["java", "-jar", "/j/cli.jar", "report", str(mm2 / "srv/server-coverage.exec"), "--classfiles", str(mm2 / "batch-app/target/classes/com/example"),
                  "--sourcefiles", str(mm2 / "batch-app/src/java"), "--html", str(mm2 / "batch-app/target/site/server-coverage"),
                  "--xml", str(mm2 / "batch-app/target/site/server-coverage/server-coverage.xml"), "--name", "Server Coverage"]))


def _carries(check, ct, tmp):
    from common_lib import toolchain
    from common_lib.build_adapters import reasons
    from common_lib.build_adapters.base import BuildFailed, BuildStep
    from common_lib.runtime_adapters.base import ClasspathError
    msg = "build_unsupported: tool JDK javac not found (use --tool-java-home)"
    check("Carry T5: tool home without javac (Jdk.major == 0) → listed reason 'tool JDK javac not found', not 'tool JDK 0 < required 17'",
          (_err(lambda: toolchain.tool_jdk_reason(toolchain.Jdk("/x", 0), 8)), _err(lambda: toolchain.tool_jdk_reason(toolchain.Jdk(None, 0), 21)),
           msg in reasons.BUILD_UNSUPPORTED_MESSAGES, toolchain.tool_jdk_reason(toolchain.Jdk(None, 11), 8)),
          (msg, msg, True, "build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)"))
    saved = ct.find_jacoco_common_version
    out = []
    try:
        for ver, rel in (("0.8.10", 21), ("0.8.11", 21), ("0.8.10", 17), ("0.8.12", 25), ("0.8.9", None), (None, 21), ("0.8.8", 21)):
            ct.find_jacoco_common_version = (lambda v=ver: v)
            out.append(_err(lambda r=rel: ct.jacoco_precheck(r)))
    finally:
        ct.find_jacoco_common_version = saved
    check("REQ-600a: coverage_tools.jacoco_precheck(java_release) — message only when JaCoCo < 0.8.11 and java_release >= 21 (plain message, not build_unsupported:)",
          ([x is None for x in out[1:6]], [isinstance(x, str) and "0.8.11" in x and not x.startswith("build_unsupported") for x in (out[0], out[6])],
           isinstance(out[0], str) and "0.8.10" in out[0]),
          ([True] * 5, [True, True], True))
    from common_lib import executor_build
    calls = []

    def boom(step):
        calls.append(step.argv)
        raise BuildFailed("build_failed: maven package\ntail")

    class _Ctx:
        def run_package(self):
            boom(BuildStep(argv=["mvn"], cwd=tmp))

    class _Ctx2:
        def run_package(self):
            raise ClasspathError("cp tail")
    check("Carry T4: executor_build.package_or_exit maps BuildFailed and ClasspathError to exit 2; BuildFailed is not a ClasspathError",
          (_err(lambda: executor_build.package_or_exit(_Ctx())), _err(lambda: executor_build.package_or_exit(_Ctx2())), issubclass(BuildFailed, ClasspathError),
           executor_build.EXIT_BUILD),
          ("SystemExit: 2", "SystemExit: 2", False, 2))
    # R-F5: resolve_nonboot_classpath 의 복사 단계·lib_dir 은 Maven 어댑터 위임, jar_checks·runnable·force 유지, BuildFailed → ClasspathError
    from common_lib.runtime_adapters import base as rt
    from common_lib.build_adapters.maven import COPY_DEPS
    proj = _write(tmp / "rnc", {"pom.xml": "<project><artifactId>a</artifactId><version>1</version></project>\n", "target/a-1.jar": b"PK"})
    project = rt.scan_project(proj)
    seen = []

    def runner(cmd, cwd, timeout=900):
        seen.append([str(c) for c in cmd])
        return (1, "e1\ne2") if "fail" in str(cwd) else (0, "")
    cp_static = rt.resolve_nonboot_classpath(project, proj / "target/a-1.jar", resolve=False)
    cp_force = rt.resolve_nonboot_classpath(project, proj / "target/a-1.jar", force="copy_dependencies", runner=runner)
    fproj = _write(tmp / "fail", {"pom.xml": "<project><artifactId>a</artifactId><version>1</version></project>\n"})
    exc = _err(lambda: rt.resolve_nonboot_classpath(rt.scan_project(fproj), None, force="copy_dependencies", runner=runner))
    check("R-F5: resolve_nonboot_classpath delegates copy step / lib_dir to the maven adapter (COPY_DEPS argv for module '.'), keeps force, maps BuildFailed → ClasspathError",
          ((cp_static.strategy, cp_static.lib_dir), (cp_force.strategy, cp_force.lib_dir, cp_force.checks.get("runtime_fallback")), seen[:1], exc),
          (("copy_dependencies", "target/bbtg-lib"), ("copy_dependencies", "target/bbtg-lib", True), [list(COPY_DEPS)], "ClasspathError: e1\ne2"))
    from common_lib import startup_probe
    src = (_COMMON / "startup_probe.py").read_text(encoding="utf-8")
    check("R-F5: startup_probe 'no jar' message takes the adapter package hint (no hardcoded build tool command)",
          ("package_hint" in src, "-DskipTests" in src), (True, False))
    _ = startup_probe
