# -*- coding: utf-8 -*-
"""네 실행기 공통 selftest (4d Task 16, REQ-599a·c·d, 604b, 589c, 600a, 587a) — 실행기 selftest 가 자기 이름으로 부른다.

`run(check, skips, executor)`:
  · REQ-599c: Step 0 캡처(`<skill>/selftest_support/argv_before_4d.json`, 4d 이행 전 실행기 — P-13)와 이행 뒤 package/test argv 바이트 대조.
    유일한 허용 차이 = spec §10.1 이 더한 `-Dbbtg.resource.roots=src/main/resources`(모듈 "." — 런처 폴백과 같은 문자열, 동작 불변)를 떼고 비교한다.
  · run-batch-job·run-scheduled-job 은 main 전체를 가짜 run_step·run_test_process 로 돌린다(실행된 argv). run-listener-tests·run-dbjob-tests 는
    --dry-run 에서 executor_build.TRACE 가 기록한 package/test 단계 argv 를 본다(캡처도 같은 지점 — 테스트 argv 는 build_test_command 반환값).
경로는 <P>(스크래치)로 정규화한다. 실제 docker·mvn·gradle 은 부르지 않는다.
"""
from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

_COMMON = Path(__file__).resolve().parent.parent
_SKILLS = _COMMON.parent
_REPO = _SKILLS.parent
RES_DOT = "-Dbbtg.resource.roots=src/main/resources"
SECRET = "s3cr3tPW"
FAKE_OK = "Tests run: 1, Failures: 0, Errors: 0, Skipped: 0\n"
FAKE_EMPTY = "No tests to run.\n"
MODNAME = {"run-batch-job": "rbj_cli", "run-scheduled-job": "rsj_cli", "run-listener-tests": "rlt_cli", "run-dbjob-tests": "rdt_cli"}
FULL = ("run-batch-job", "run-scheduled-job")
DB_URL = {"run-batch-job": "jdbc:mysql://localhost:13307/settledb", "run-scheduled-job": "jdbc:mysql://localhost:13307/settledb",
          "run-listener-tests": "jdbc:mysql://localhost:13307/orderdb", "run-dbjob-tests": "jdbc:mysql://localhost:13307/dbjobdb"}
CLS = {"run-batch-job": "SettlementJobBatchBlackBoxTest", "run-scheduled-job": "SettleDailyScheduledBlackBoxTest",
       "run-listener-tests": "InventoryListenerOnStockListenerBlackBoxTest", "run-dbjob-tests": "DbschedulerSendMailJsonDbJobBlackBoxTest"}
BOOT_FIXTURE = {"run-batch-job": ("springboot-batch", "examples/batch"), "run-scheduled-job": ("springboot-scheduled", "examples/scheduled"),
                "run-listener-tests": ("springboot-listener", "examples/listener"), "run-dbjob-tests": ("springboot-dbjob", "examples/dbjob")}
CASE_EXTRA = {"boot": [], "test_task": ["--test-task", "maven:verify@bb"], "test_cmd": ["--test-cmd", "echo {tests}"],
              "include_tags": ["--include-tags", "slow"], "empty": []}


def _load(executor):
    name = MODNAME[executor]
    for k in [k for k in sys.modules if k in ("rbj_cli", name)]:
        del sys.modules[k]
    spec = importlib.util.spec_from_file_location(name, _SKILLS / executor / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def _norm(x, ws):
    if isinstance(x, dict):
        return {k: _norm(v, ws) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_norm(i, ws) for i in x]
    return str(x).replace(str(ws), "<P>") if isinstance(x, (str, Path)) else x


def _denorm(x, ws):
    if isinstance(x, dict):
        return {k: _denorm(v, ws) for k, v in x.items()}
    if isinstance(x, list):
        return [_denorm(i, ws) for i in x]
    return x.replace("<P>", str(ws)) if isinstance(x, str) else x


def strip_res(argv):
    """spec §10.1 이 더한 모듈 "." 리소스 루트 프로퍼티만 뗀다 (argv 원소 또는 bash -c 문자열 안)."""
    if len(argv) == 3 and argv[:2] == ["bash", "-c"]:
        return ["bash", "-c", argv[2].replace(" " + RES_DOT, "")]
    return [a for a in argv if a != RES_DOT]


def _scratch(tmp, name, fixture, overlay, base_dir="tests"):
    ws = Path(tmp) / name
    shutil.copytree(_REPO / base_dir / fixture, ws, ignore=shutil.ignore_patterns("target", ".bbtg", "build"))
    for sub in ("docker", "src/test", ".bbtg"):
        src = _REPO / overlay / sub
        if src.exists():
            shutil.copytree(src, ws / sub, dirs_exist_ok=True)
    return ws


def boot_scratch(tmp, executor, name=None, fixture=None):
    fx, ov = BOOT_FIXTURE[executor]
    ws = _scratch(tmp, name or (executor + "-boot"), fixture or fx, ov, "tests" if fixture is None else "tests/variants")
    if executor == "run-scheduled-job":
        (ws / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
        (ws / ".bbtg/artifacts/test-env/scheduled-startup.json").write_text(json.dumps({"injection_ok": True, "startup_seconds": 5}), encoding="utf-8")
        (ws / "docker/bbtg-override").mkdir(parents=True, exist_ok=True)
        (ws / "docker/bbtg-override/override.jar").write_bytes(b"PK")
    return ws


def plain_scratch(tmp):
    ws = Path(tmp) / "rbj-plain"
    shutil.copytree(_REPO / "tests/spring-batch-plain", ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for sub in ("docker", "src"):
        shutil.copytree(_REPO / "examples/forms/f2" / sub, ws / sub, dirs_exist_ok=True)
    rt = ws / ".bbtg/artifacts/test-env"
    rt.mkdir(parents=True, exist_ok=True)
    (rt / "runtime.json").write_text(json.dumps({"runtime": "spring", "adapter": "spring", "build": "maven", "db_type": "mysql",
                                                 "jar": "target/app.jar", "services": ["batch"]}), encoding="utf-8")
    return ws


class Rec:
    def __init__(self, ws, out_text):
        self.ws, self.out_text, self.calls = ws, out_text, []

    def run_step(self, cmd, cwd, label, env=None):
        self.calls.append({"kind": "run_step", "label": label, "argv": _norm(list(cmd), self.ws)})

    def run_test_process(self, cmd, cwd, timeout, run_id, docker_cmd=("docker",), drain_timeout=None, graceful=False, env=None, **kw):
        self.calls.append({"kind": "test", "argv": _norm(list(cmd), self.ws), "env": dict(env or {})})
        return 0, self.out_text, "", False, []


class Patch:
    """(obj, attr, value) 목록을 걸고 되돌린다."""

    def __init__(self, items):
        self.items, self.saved = items, []

    def __enter__(self):
        for obj, attr, value in self.items:
            self.saved.append((obj, attr, getattr(obj, attr, None), hasattr(obj, attr)))
            setattr(obj, attr, value)
        return self

    def __exit__(self, *exc):
        for obj, attr, old, had in reversed(self.saved):
            if had:
                setattr(obj, attr, old)
            else:
                delattr(obj, attr)
        return False


def _common_patches(mod, executor, ws, rec, cfg=None):
    from common_lib import coverage_tools, executor_build
    items = [(coverage_tools, "run_step", rec.run_step), (executor_build, "refresh_runtime_json", lambda ctx, runner=None: None)]
    names = {"precheck_compose": lambda *a, **k: [], "install_signal_cleanup": lambda *a, **k: None, "leak_check": lambda *a, **k: [],
             "stale_support_classes": lambda *a, **k: [], "run_step": rec.run_step, "run_test_process": rec.run_test_process}
    if executor == "run-batch-job":
        names.update({"forms_precheck": lambda *a, **k: [], "forms_sys_props": lambda *a, **k: ([], {}, []),
                      "oneshot_config": lambda *a, **k: {"props": [], "env": {}, "errors": [], "schema": None}, "probe_stale": lambda *a, **k: ""})
    elif executor == "run-scheduled-job":
        scfg = {"services": {"db": {"environment": {"MYSQL_ROOT_PASSWORD": "rootpw"}},
                             "scheduled": {"environment": {"SPRING_DATASOURCE_USERNAME": "u", "SPRING_DATASOURCE_PASSWORD": SECRET}}}}
        names.update({"build_services": lambda *a, **k: ["scheduled"], "compose_config": lambda *a, **k: scfg, "leaked_schemas": lambda *a, **k: [],
                      "agent_precheck": lambda *a, **k: [], "load_test_env": lambda *a, **k: {}})
    else:
        names.update({"compose_config": lambda *a, **k: _denorm(cfg, ws)})
    items += [(mod, k, v) for k, v in names.items() if hasattr(mod, k) or k in ("run_step", "run_test_process")]
    return items


def base_argv(executor, ws, classes=None):
    argv = ["--project-dir", str(ws), "--docker-compose", "docker/docker-compose.yml", "--project-name", "p16", "--run-id", "R16",
            "--base-package", "com.example", "--db-url", DB_URL[executor], "--db-user", "u", "--db-password", SECRET,
            "--wiremock-url", "http://localhost:9091", "--test-classes", classes or CLS[executor]]
    if executor == "run-scheduled-job":
        argv += ["--isolation", "lock"]
    if executor in ("run-listener-tests", "run-dbjob-tests"):
        argv += ["--db-admin-password", "rootpw", "--dry-run"]
    return argv


def drive(executor, ws, extra, out_text=FAKE_OK, cfg=None, extra_patches=(), coverage=False):
    """main 실행 → {"exit", "calls", "trace", "stdout"}. calls = 실행된 run_step/test, trace = executor_build.TRACE."""
    from common_lib import executor_build
    mod = _load(executor)
    rec = Rec(ws, out_text)
    argv = base_argv(executor, ws) + ([] if coverage else ["--no-coverage"]) + list(extra)
    trace = []
    buf = io.StringIO()
    code = None
    xp = [(mod if obj == "__mod__" else obj, attr, value) for obj, attr, value in extra_patches]
    with Patch(_common_patches(mod, executor, ws, rec, cfg) + [(executor_build, "TRACE", trace)] + xp):
        old = sys.argv
        sys.argv = ["cli.py"] + argv
        try:
            with contextlib.redirect_stdout(buf):
                if executor in FULL:
                    mod.main()
                else:
                    code = mod.main(argv)
        except SystemExit as exc:
            code = exc.code
        finally:
            sys.argv = old
    return {"exit": code, "calls": rec.calls, "trace": [(k, _norm(v, ws)) for k, v in trace], "stdout": buf.getvalue(), "mod": mod}


def argv_pairs(executor, res):
    """(package argv, test argv) — 실행기 종류별로 실제 실행 지점(run_step·run_test_process) 또는 TRACE."""
    if executor in FULL:
        pk = [c["argv"] for c in res["calls"] if c["kind"] == "run_step" and c["label"] == "패키징"]
        ts = [c["argv"] for c in res["calls"] if c["kind"] == "test"]
    else:
        pk = [v for k, v in res["trace"] if k == "package"]
        ts = [v for k, v in res["trace"] if k == "test"]
    return pk, ts


def run(check, skips, executor):
    from common_lib import coverage_tools, executor_build, source_layout
    from common_lib.build_adapters.base import BuildFailed
    from common_lib.runtime_adapters.base import ClasspathError
    from common_lib.toolchain import Jdk
    before = json.loads((_SKILLS / executor / "selftest_support/argv_before_4d.json").read_text(encoding="utf-8"))
    cfg = before.get("_compose_config")
    tmp = Path(tempfile.mkdtemp(prefix="t16-%s-" % executor)).resolve()
    tool_seen = []
    tool11 = (executor_build, "tool_jdk", lambda *a, **k: tool_seen.append(1) or Jdk(None, 11))   # fix round 1: Maven 은 도구 JDK 를 보지 않는다 (spec §6.4)
    try:
        boot = boot_scratch(tmp, executor)
        # ── REQ-599c: 이행 전 캡처와 바이트 대조 ──
        cases = [c for c in ("boot", "nonboot", "test_task", "test_cmd", "include_tags", "empty") if c in before]
        got, want, results = {}, {}, {}
        plain = plain_scratch(tmp) if "nonboot" in before else None
        for case in cases:
            ws = plain if case == "nonboot" else boot
            extra = ["--test-classes", "PlainJobBatchBlackBoxTest"] if case == "nonboot" else CASE_EXTRA[case]
            res = drive(executor, ws, extra, FAKE_EMPTY if case == "empty" else FAKE_OK, cfg, [tool11])
            results[case] = res
            pk, ts = argv_pairs(executor, res)
            got[case] = (res["exit"], pk, [strip_res(a) for a in ts])
            bpk = [c["argv"] for c in before[case]["calls"] if c["kind"] in ("run_step", "package_expr")]
            bts = [c["argv"] for c in before[case]["calls"] if c["kind"] == "test"]
            want[case] = (before[case]["exit"], bpk, bts)
        check("Fix1: maven boot with tool JDK 11 → no tool-JDK precheck (tool_jdk never consulted), argv byte-equal to capture (%s)" % executor,
              (len(tool_seen), [got[c][0] for c in cases]), (0, [want[c][0] for c in cases]))
        check("REQ-599c: executor package/test argv for maven single module byte-equal to pre-4d capture (%s, cases %s)" % (executor, ",".join(cases)),
              got, want)
        # ── REQ-589c: 모듈 "." 리소스 루트 — 접두 없음, 정확히 한 번 ──
        _, ts = argv_pairs(executor, results["boot"])
        flat = [a for a in (ts[0] if ts else [])]
        check("REQ-589c: module \".\" → -Dbbtg.resource.roots=src/main/resources (no \"./\" prefix); two resource roots joined with os.pathsep (%s)" % executor,
              (flat.count(RES_DOT), any("bbtg.resource.roots=./" in a for a in flat),
               executor_build.resource_root_props(source_layout.Module("batch-app", "b", ("src/java",), ("src/res", "conf"), "src/test/java",
                                                                       "src/test/resources", "target/classes", 11, "jar")),
               executor_build.resource_root_props(source_layout.Module(".", "b", ("src/main/java",), ("src/main/resources", "conf"), "src/test/java",
                                                                       "src/test/resources", "target/classes", 17, "jar"))),
              (1, False, ["-Dbbtg.resource.roots=batch-app/src/res" + os.pathsep + "batch-app/conf"],
               ["-Dbbtg.resource.roots=src/main/resources" + os.pathsep + "conf"]))
        # ── REQ-599d: 비밀은 env 로만 ──
        in_argv = [case for case, res in results.items() for argv in (argv_pairs(executor, res)[0] + argv_pairs(executor, res)[1])
                   if any(SECRET in a for a in argv)]
        if executor in FULL:
            env_ok = all(any(c["env"].get("BBTG_DB_PASSWORD") == SECRET for c in res["calls"] if c["kind"] == "test") for res in results.values())
        else:
            env_ok = results["boot"]["mod"].admin_env("rootpw", SECRET).get("BBTG_DB_PASSWORD") == SECRET
        check("REQ-599d: executor passes BBTG_DB_PASSWORD via env, never in argv (%s)" % executor, (in_argv, env_ok), ([], True))
        # ── REQ-604b: 멀티 모듈 --module batch-app ──
        mm = boot_scratch(tmp, executor, name=executor + "-mm", fixture="multimodule")
        res = drive(executor, mm, ["--module", "batch-app"], FAKE_OK, cfg, [tool11])
        pk, ts = argv_pairs(executor, res)
        tsv = ts[0] if ts else []
        check("REQ-604b: --module batch-app → argv -pl batch-app -am, server_dir batch-app/target/server, -Dbbtg.resource.roots=batch-app/src/res (%s)" % executor,
              (res["exit"], pk, tsv[:5], "-Dsurefire.failIfNoSpecifiedTests=false" in tsv, tsv.count("-Dbbtg.resource.roots=batch-app/src/res"),
               [v for k, v in res["trace"] if k == "server_dir"]),
              (0, [["mvn", "-q", "-DskipTests", "-pl", "batch-app", "-am", "package"]], ["mvn", "-pl", "batch-app", "-am", "test"], True, 1,
               ["<P>/batch-app/target/server"]))
        # ── REQ-599a: 빌드 사유 → EXIT_PRECHECK + 사유 문구 (빌드 파일 없음 · Ant 대상 판정 불가 — <javac>·<jar> 없는 build 파일, Task 19) ──
        nob = boot_scratch(tmp, executor, name=executor + "-nobuild")
        (nob / "pom.xml").unlink()
        r1 = drive(executor, nob, [], FAKE_OK, cfg, [tool11])
        ant = boot_scratch(tmp, executor, name=executor + "-ant")
        (ant / "pom.xml").unlink()
        (ant / "build.xml").write_text('<project name="x" default="jar"><target name="jar"/></project>\n', encoding="utf-8")
        r2 = drive(executor, ant, [], FAKE_OK, cfg, [tool11])
        check("REQ-599a: unsupported build reason → EXIT_PRECHECK with the reason text (%s)" % executor,
              (r1["exit"], "❌ build_unsupported: no build file" in r1["stdout"], argv_pairs(executor, r1),
               r2["exit"], "❌ build_unsupported: ant target ambiguous (candidates: none; use --ant-target)" in r2["stdout"], argv_pairs(executor, r2)),
              (3, True, ([], []), 3, True, ([], [])))
        # ── Carry T5 / Fix1: 도구 JDK 검사는 bbtg 가 javac·런처를 직접 쓰는 빌드(ant·eclipse)만 — 가짜 ant 어댑터(Maven 계약 재사용) ──
        from common_lib.build_adapters import registry as _breg
        from common_lib.build_adapters.maven import MavenAdapter as _MA

        class _FakeAnt(_MA):
            id = "ant"
        fake_cls = (_breg, "classify", lambda root, override=None, opts=None: {"build": "ant", "adapter": _FakeAnt, "evidence": {}, "warnings": [], "reason": None})
        r3 = drive(executor, boot, [], FAKE_OK, cfg, [fake_cls, (executor_build, "tool_jdk", lambda *a, **k: Jdk("/no/such/jdk", 0))])
        r3b = drive(executor, boot, [], FAKE_OK, cfg, [fake_cls, tool11])
        check("Carry T5: tool JDK without javac → EXIT_PRECHECK 'build_unsupported: tool JDK javac not found (use --tool-java-home)' (%s)" % executor,
              (r3["exit"], "❌ build_unsupported: tool JDK javac not found (use --tool-java-home)" in r3["stdout"], "< required" in r3["stdout"]), (3, True, False))
        check("Fix1: ant/eclipse build with tool JDK 11 → EXIT_PRECHECK 'tool JDK 11 < required 17' (%s)" % executor,
              (r3b["exit"], "❌ build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)" in r3b["stdout"]), (3, True))
        # ── Fix1 #2: --build-java-home 은 테스트 단계 env 에도 (spec §6.4) ──
        bjh = tmp / "fake-jdk8"
        (bjh / "bin").mkdir(parents=True, exist_ok=True)
        r5 = drive(executor, boot, ["--build-java-home", str(bjh)], FAKE_OK, cfg, [tool11])
        if executor in FULL:
            envs = [c["env"] for c in r5["calls"] if c["kind"] == "test"]
            base_envs = [sorted(c["env"]) for c in results["boot"]["calls"] if c["kind"] == "test"]
            got5 = ([e.get("JAVA_HOME") for e in envs], [e.get("PATH", "").split(os.pathsep)[0] for e in envs], base_envs)
            want5 = ([str(bjh)], [str(bjh / "bin")], [[k for k in before["boot"]["calls"][-1]["env_keys"]]])
        else:
            got5 = ([v for k, v in r5["trace"] if k == "test_java_home"], [v for k, v in results["boot"]["trace"] if k == "test_java_home"])
            want5 = ([str(bjh)], [None])
        check("Fix1: --build-java-home → test step env JAVA_HOME/PATH = build JDK; absent → test env unchanged vs capture (%s)" % executor, got5, want5)
        # ── REQ-600a: JaCoCo < 0.8.11 × Java 21 ──
        r4 = drive(executor, boot, ["--java-release", "21"], FAKE_OK, cfg,
                   [(executor_build, "tool_jdk", lambda *a, **k: Jdk(None, 21)), (coverage_tools, "find_jacoco_common_version", lambda: "0.8.10")], coverage=True)
        line = next((ln for ln in r4["stdout"].splitlines() if "0.8.11" in ln), "")
        check("REQ-600a: jacoco precheck rejects < 0.8.11 when java_release >= 21 (EXIT_PRECHECK, not a reason) (%s)" % executor,
              (r4["exit"], line.startswith("❌ "), "build_unsupported" in line, argv_pairs(executor, r4)), (3, True, False, ([], [])))
        if executor in FULL:
            # ── Carry T4: BuildFailed·ClasspathError → exit 2 (실행기 경계) ──
            codes = []
            for exc in (BuildFailed("build_failed: maven package\nboom"), ClasspathError("tail")):
                def _raise(step, _exc=exc):
                    raise _exc
                codes.append(drive(executor, boot, [], FAKE_OK, cfg, [tool11, (executor_build, "run_build_step", _raise)])["exit"])
            check("Carry T4: BuildFailed and ClasspathError → exit 2 at the executor boundary; BuildFailed is not a ClasspathError (%s)" % executor,
                  (codes, issubclass(BuildFailed, ClasspathError)), ([2, 2], False))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return tmp


def _zip(path: Path, entries: dict):
    import zipfile
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as z:
        for name, body in entries.items():
            z.writestr(name, body)


def run_repackage_digest(check, executor, stale_jar_error=None):
    """REQ-599c(M-I5): 비 Boot 재패키징 직후 runtime_classpath(resolve=True) 를 다시 돌려 runtime.json jar_digest·lib_dir 갱신."""
    from common_lib import executor_build
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.coverage_tools import jar_content_digest
    from common_lib.toolchain import Jdk
    tmp = Path(tempfile.mkdtemp(prefix="t16-dig-")).resolve()
    try:
        (tmp / "pom.xml").write_text("<project><artifactId>app</artifactId><version>1</version></project>\n", encoding="utf-8")
        jar = tmp / "target/app-1.jar"
        _zip(jar, {"a/A.class": "old"})
        old = jar_content_digest(jar)
        rtp = tmp / ".bbtg/artifacts/test-env/runtime.json"
        rtp.parent.mkdir(parents=True)
        runtime = {"runtime": "spring", "adapter": "spring", "build": "maven", "db_type": "mysql", "jar": "target/app-1.jar", "jar_digest": old,
                   "strategy": "copy_dependencies", "lib_dir": "target/bbtg-lib", "services": ["batch", "scheduled"]}
        rtp.write_text(json.dumps(runtime), encoding="utf-8")
        runs = []

        def fake_build(step):
            runs.append(list(step.argv))
            _zip(jar, {"a/A.class": "new", "a/B.class": "added"})        # mvn package 가 jar 를 다시 쓴 효과

        def fake_runner(cmd, cwd, timeout=900):
            runs.append([str(c) for c in cmd][:3])
            return 0, ""
        with Patch([(executor_build, "tool_jdk", lambda *a, **k: Jdk(None, 17)), (executor_build, "run_build_step", fake_build),
                    (executor_build, "CLASSPATH_RUNNER", fake_runner)]):
            def go():
                ctx = executor_build.resolve(tmp, BuildOptions(), runtime, "R16")
                with contextlib.redirect_stdout(io.StringIO()):
                    ctx.run_package()
                return json.loads(rtp.read_text(encoding="utf-8"))
            try:
                after = go()
            except Exception as exc:  # noqa: BLE001
                after = {"error": "%s: %s" % (type(exc).__name__, exc)}
        new = jar_content_digest(jar)
        stale = stale_jar_error(tmp, after) if stale_jar_error and "error" not in after else None
        check("REQ-599c: after non-Boot repackage runtime.json jar_digest matches the new jar (no \"stale jar\" precheck) (%s)" % executor,
              (after.get("jar_digest") == new, new != old, after.get("lib_dir"), runs[:1], stale if stale_jar_error else ""),
              (True, True, "target/bbtg-lib", [["mvn", "-q", "-DskipTests", "package"]], ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_scheduled_plain_gradle(check):
    """REQ-587a(M-I5·R-28): run-scheduled-job 비 Boot(plain) Gradle → adapter.package(plain_jar), bootJar 아님; test_step 전에 opts.run_id·dialect."""
    from common_lib import executor_build
    from common_lib.build_adapters import registry
    from common_lib.toolchain import Jdk
    tmp = Path(tempfile.mkdtemp(prefix="t16-587-")).resolve()
    try:
        ws = boot_scratch(tmp, "run-scheduled-job", name="plain-gradle")
        (ws / "pom.xml").unlink()
        (ws / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
        (ws / "settings.gradle").write_text("rootProject.name = 'sched'\n", encoding="utf-8")
        (ws / "gradlew").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        (ws / "gradlew").chmod(0o755)
        rt = ws / ".bbtg/artifacts/test-env/runtime.json"
        rt.write_text(json.dumps({"runtime": "plain", "adapter": "plain", "build": "gradle", "db_type": "mariadb", "services": ["scheduled"],
                                  "jar": "build/libs/sched.jar", "container_db": {"user": "u", "password": "pw", "url": "jdbc:mariadb://db:3306/settledb"}}),
                      encoding="utf-8")
        built = []
        mod_patches = []
        cp_calls = []

        def fake_cp(cmd, cwd, timeout=900):
            cp_calls.append(list(cmd))
            jar = Path(cwd) / "build/libs/sched.jar"
            jar.parent.mkdir(parents=True, exist_ok=True)
            jar.write_bytes(b"PK")
            return 0, ""
        res = drive("run-scheduled-job", ws, [], FAKE_OK, None,
                    [(executor_build, "tool_jdk", lambda *a, **k: Jdk(None, 17)),
                     (executor_build, "run_build_step", lambda step: built.append(list(step.argv))),
                     (executor_build, "CLASSPATH_RUNNER", fake_cp)] + mod_patches + [
                        ("__mod__", "nonboot_precheck", lambda *a, **k: []), ("__mod__", "stale_jar_error", lambda *a, **k: ""),
                        ("__mod__", "forms_run_config", lambda *a, **k: ([], {}))])
        opts = [v for k, v in res["trace"] if k == "opts"]
        check("REQ-587a: run-scheduled-job on a plain-runtime gradle project packages with adapter.package(plain_jar) (jar / bbtgCopyRuntimeLibs), never bootJar; "
              "opts.run_id/opts.dialect filled before test_step",
              (res["exit"], len(built), bool(built) and built[0][-1].rsplit(":", 1)[-1] in ("jar", "bbtgCopyRuntimeLibs"), any("bootJar" in a for b in built for a in b),
               opts[:1]),
              (0, 1, True, False, [{"run_id": "R16", "dialect": "mariadb"}]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_repackage_renamed(check, executor, stale_jar_error=None):
    """Fix1 #4: 재패키징으로 산출물 이름이 바뀌면(버전 올림) 새로 해석한 app_artifact 의 다이제스트·jar 로 갱신한다."""
    from common_lib import executor_build
    from common_lib.build_adapters.base import BuildOptions
    from common_lib.coverage_tools import jar_content_digest
    from common_lib.toolchain import Jdk
    tmp = Path(tempfile.mkdtemp(prefix="t16-ren-")).resolve()
    try:
        (tmp / "pom.xml").write_text("<project><artifactId>app</artifactId><version>2</version></project>\n", encoding="utf-8")
        _zip(tmp / "target/app-1.jar", {"a/A.class": "old"})
        rtp = tmp / ".bbtg/artifacts/test-env/runtime.json"
        rtp.parent.mkdir(parents=True)
        runtime = {"runtime": "spring", "adapter": "spring", "build": "maven", "db_type": "mysql", "jar": "target/app-1.jar",
                   "jar_digest": jar_content_digest(tmp / "target/app-1.jar"), "strategy": "copy_dependencies", "lib_dir": "target/bbtg-lib",
                   "services": ["batch", "scheduled"]}
        rtp.write_text(json.dumps(runtime), encoding="utf-8")
        with Patch([(executor_build, "tool_jdk", lambda *a, **k: Jdk(None, 17)),
                    (executor_build, "run_build_step", lambda step: _zip(tmp / "target/app-2.jar", {"a/A.class": "v2"})),
                    (executor_build, "CLASSPATH_RUNNER", lambda cmd, cwd, timeout=900: (0, ""))]):
            try:
                ctx = executor_build.resolve(tmp, BuildOptions(), runtime, "R16")
                with contextlib.redirect_stdout(io.StringIO()):
                    ctx.run_package()
                after = json.loads(rtp.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                after = {"error": "%s: %s" % (type(exc).__name__, exc)}
        check("Fix1: after repackage with a renamed artifact (version bump) runtime.json jar/jar_digest follow the freshly resolved app_artifact (%s)" % executor,
              (after.get("jar"), after.get("jar_digest") == jar_content_digest(tmp / "target/app-2.jar"),
               stale_jar_error(tmp, after) if stale_jar_error and "error" not in after else ""),
              ("target/app-2.jar", True, ""))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_final_fixes(check, executor):
    """4d 최종 리뷰 수정 (final-fix I-4·I-5). run-batch-job: 패키징 뒤 probe_stale 재검사는 범위 안 probe.required 맵이 있을 때만.
    run-listener-tests·run-dbjob-tests: stale_support_classes 에 모듈 테스트 루트를 넘긴다(<root>/src/test/java 가 없을 때 fail-open 방지)."""
    from common_lib.toolchain import Jdk
    from common_lib import executor_build
    before = json.loads((_SKILLS / executor / "selftest_support/argv_before_4d.json").read_text(encoding="utf-8"))
    cfg = before.get("_compose_config")
    tmp = Path(tempfile.mkdtemp(prefix="ff-%s-" % executor)).resolve()
    tool17 = (executor_build, "tool_jdk", lambda *a, **k: Jdk(None, 17))
    try:
        if executor == "run-batch-job":
            boot = boot_scratch(tmp, executor)
            res = drive(executor, boot, [], FAKE_OK, cfg, [tool17, ("__mod__", "probe_stale", lambda *a, **k: "STALE-PROBE-X")])
            check("final-fix I-4: run-batch-job post-packaging probe_stale only when an in-scope batch-map has probe.required "
                  "(Boot / no probe-required maps → a stale forms-probe.json does not block)",
                  (res["exit"], "STALE-PROBE-X" in res["stdout"]), (0, False))
        if executor in ("run-listener-tests", "run-dbjob-tests"):
            mm = boot_scratch(tmp, executor, name=executor + "-mm", fixture="multimodule")
            seen = []
            res = drive(executor, mm, ["--module", "batch-app"], FAKE_OK, cfg,
                        [tool17, ("__mod__", "stale_support_classes", lambda *a, **k: seen.append(_norm([str(x) for x in a], mm)) or [])])
            check("final-fix I-5: %s stale_support_classes gets the module test root (--module batch-app → <root>/batch-app/src/test/java)" % executor,
                  (res["exit"], seen), (0, [["<P>", "<P>/batch-app/src/test/java"]]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
