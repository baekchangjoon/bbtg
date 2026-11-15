# -*- coding: utf-8 -*-
"""Ant 빌드 어댑터 (4d spec §4.1~§4.3·§4.6, R-17·R-24, Task 19).

정적 모델은 `ant_model`(build 파일 해석·대상 선택·산출물·classpath). 패키징만 실제 Ant 를 부른다(빌드 JDK env).
실행 classpath 는 순서 보존 `<module>/.bbtg/build/lib/NNN-…`(base.ordered_lib — Eclipse 와 공용). bbtg 는 Ant 산출물을 다시 컴파일하지 않으므로
JaCoCo classfiles 는 build 파일의 `<javac destdir>`(R-17). 테스트 실행은 junit_runner(Task 21) — test_step 이 call BuildStep 으로 감싼다(copier=maven.copy_artifacts, R-29).
"""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

from common_lib import source_layout as sl
from common_lib.build_adapters import ant_model, reasons
from common_lib.build_adapters.base import (BuildAdapter, BuildFailed, BuildStep, BuildUnsupported, ClasspathResult, evidence,
                                            module_prefix, ordered_lib, ordered_names)

LIB_DIR = ".bbtg/build/lib"
TEST_REPORTS_DIR = ".bbtg/build/test-reports"
COVERAGE_DIR = ".bbtg/build/reports/server-coverage"
LEGACY = ["ant", "-noinput", "-buildfile", "build.xml"]          # R-20 호환 고정 argv (안내 문구용 — 대상 이름은 정적 모델이 정한다)
_JAR_VERSION = re.compile(r"^(?P<a>.+?)-(?P<v>\d[\w.\-]*)\.jar$")

# dependencies(root, module) 계약에는 opts 가 없다 — 같은 프로세스에서 layout(root, opts) 가 본 옵션(--ant-file·--ant-property·--ant-target)을 루트별로 기억한다.
_OPTS_BY_ROOT: dict = {}


def ant_file_of(root, opts=None):
    """R-24: `--ant-file`(루트 기준 상대 또는 절대)이 있으면 그 파일 — 없는 파일이면 BuildUnsupported(ant build file unreadable: <값>),
    루트 build.xml 로 물러나지 않는다(fix round 1). 옵션이 없으면 루트 build.xml (없으면 None)."""
    root = Path(root)
    if opts is not None and getattr(opts, "ant_file", None):
        candidate = Path(opts.ant_file)
        candidate = candidate if candidate.is_absolute() else root / candidate
        if candidate.is_file():
            return candidate
        raise BuildUnsupported(reasons.reason(reasons.ANT_BUILD_UNREADABLE, opts.ant_file))
    default = root / "build.xml"
    return default if default.is_file() else None


def _rel(root: Path, path) -> str:
    """프로젝트 루트 기준 posix 상대 경로 (밖이면 절대 경로 그대로)."""
    try:
        return Path(os.path.normpath(str(path))).relative_to(Path(os.path.normpath(str(root.resolve())))).as_posix() or "."
    except ValueError:
        try:
            return Path(path).resolve().relative_to(root.resolve()).as_posix() or "."
        except ValueError:
            return str(path)


def _cli_props(opts) -> dict:
    return {str(k): str(v) for k, v in ((opts.ant_properties if opts is not None else ()) or ())}


class _Resolved:
    """정적 해석 한 벌: 모델·선택 대상·<javac>·산출물."""

    def __init__(self, root: Path, build_file: Path, model, target: str, javac, kind: str, artifact_path: str):
        self.root, self.build_file, self.model, self.target, self.javac = root, build_file, model, target, javac
        self.kind, self.artifact_path = kind, artifact_path


def _g_has_lines(arg: str):
    """javac -g 계열 인자 → 줄 번호 여부(True/False), -g 계열이 아니면 None. `-g` 전체, `-g:none` 없음, `-g:a,b` 목록에 lines."""
    if arg == "-g":
        return True
    if arg.startswith("-g:"):
        return "lines" in [x.strip() for x in arg[3:].split(",")]
    return None


def javac_has_lines(javac) -> bool:
    """<javac> 가 줄 번호를 남기는가 (4d Task 23). 중첩 <compilerarg> 의 -g 계열이 있으면 마지막 것이 정한다(javac 뒤 인자가 이긴다).
    아니면 debug="true|on|yes" 이고 debuglevel 이 없거나 lines 를 포함할 때. Ant 기본(debug off)은 -g:none."""
    if javac is None:
        return False
    decided = None
    for arg in getattr(javac, "compiler_args", ()) or ():
        got = _g_has_lines(str(arg).strip())
        if got is not None:
            decided = got
    if decided is not None:
        return decided
    if str(javac.debug or "").strip().lower() not in ("true", "on", "yes"):
        return False
    level = getattr(javac, "debuglevel", None)
    return level is None or "lines" in [x.strip() for x in str(level).split(",")]


class AntAdapter(BuildAdapter):
    id = "ant"

    def detect(self, root, opts=None):
        root = Path(root)
        if opts is not None and getattr(opts, "ant_file", None):           # 사용자가 지정한 build 파일 — 없으면 layout 이 사유를 낸다(물러나지 않음)
            found = Path(opts.ant_file) if Path(opts.ant_file).is_absolute() else root / opts.ant_file
            if not found.is_file() or found != root / "build.xml":
                return evidence(10, ["ant_file: %s" % opts.ant_file])
            return evidence(10, ["build.xml"])
        return evidence(10, ["build.xml"]) if ant_file_of(root, None) is not None else None

    def legacy_argv(self, packaging):
        if packaging not in ("boot_fat_jar", "plain_jar"):
            raise ValueError("packaging must be boot_fat_jar|plain_jar: %s" % packaging)
        return list(LEGACY)

    # ── 정적 해석 ──
    @staticmethod
    def _opts(root: Path, opts):
        if opts is not None:
            return opts
        return _OPTS_BY_ROOT.get(str(Path(root).resolve()))

    def _build_file(self, root, opts) -> Path:
        found = ant_file_of(root, opts)
        if found is None:
            raise BuildUnsupported(reasons.reason(reasons.NO_BUILD_FILE))
        return found

    def _resolve(self, root, opts) -> _Resolved:
        root = Path(root)
        build_file = self._build_file(root, opts)
        try:
            model = ant_model.parse(build_file, _cli_props(opts))
        except ant_model.AntModelError as exc:
            raise BuildUnsupported(reasons.reason(reasons.ANT_BUILD_UNREADABLE, _rel(root, build_file))) from exc
        target = ant_model.select_target(model, getattr(opts, "ant_target", None) if opts is not None else None)
        kind, path = ant_model.artifact(model, target)
        javac = ant_model.javac_of(model, target)
        return _Resolved(root, build_file, model, target, javac, kind, path)

    def _entries(self, res: _Resolved) -> list:
        """실행 classpath (선언 순서) — 테스트 전용 jar(TEST_ONLY_JAR_PREFIXES) 제외."""
        out = []
        for path in ant_model.classpath_entries(res.model, res.javac, res.root):
            name = path.name.lower()
            if path.is_file() and name.endswith(".jar") and name.startswith(ant_model.TEST_ONLY_JAR_PREFIXES):
                continue
            out.append(path)
        return out

    def line_numbers(self, root, opts) -> bool:
        """대상 <javac> 가 줄 번호를 남기는가 (debug="true|on|yes"). Ant 기본은 off(-g:none) — bbtg agent 는 호출 프레임의 소스 줄로 사이트를 찾는다 (4d Task 23)."""
        res = self._resolve(Path(root), self._opts(Path(root), opts))
        return javac_has_lines(res.javac)

    def layout(self, root, opts):
        root = Path(root)
        _OPTS_BY_ROOT[str(root.resolve())] = opts
        res = self._resolve(root, opts)
        self._entries(res)                                    # classpath 의 미해석 ${…} → BuildUnsupported (spec §4.2)
        sources = tuple(_rel(root, s) for s in res.javac.srcdirs)
        resources = tuple(_rel(root, r) for r in ant_model.resource_roots(res.model, res.target, res.javac.destdir))
        return sl.single_module("ant", root, res.model.project_name or root.resolve().name,
                                source_roots=sources,
                                resource_roots=resources or sources,      # spec §4.2: <copy> 가 없으면 소스 루트의 비 Java 파일 (Task 19 판정)
                                test_source_root=(getattr(opts, "test_root", None) or sl.BBTG_TEST_ROOT),
                                test_resource_root=sl.BBTG_TEST_RESOURCES,
                                output_dir=_rel(root, res.javac.destdir) if res.javac.destdir else "",
                                java_release=ant_model.java_release(res.javac, res.model.properties),
                                packaging="jar" if res.kind == "jar" else "unknown")

    def java_release(self, root, module, opts):
        if opts is not None and opts.java_release:
            return int(opts.java_release)
        if module is not None and module.java_release is not None:
            return module.java_release
        res = self._resolve(Path(root), self._opts(root, opts))
        return ant_model.java_release(res.javac, res.model.properties)

    # ── 실행 ──
    @staticmethod
    def ant_executable(env=None) -> str:
        """spec §4.3: PATH 의 ant → $ANT_HOME/bin/ant → BuildUnsupported(ant not found …)."""
        env = os.environ if env is None else env
        if shutil.which("ant", path=env.get("PATH", "")):
            return "ant"
        home = env.get("ANT_HOME")
        if home:
            candidate = Path(home) / "bin" / "ant"
            if candidate.is_file() and os.access(str(candidate), os.X_OK):
                return str(candidate)
        raise BuildUnsupported(reasons.reason(reasons.ANT_NOT_FOUND))

    def package(self, root, module, packaging, opts):
        if packaging == "boot_fat_jar":
            raise BuildUnsupported(reasons.reason(reasons.BOOT_REQUIRES_MAVEN_OR_GRADLE, self.id))
        if packaging != "plain_jar":
            raise ValueError("packaging must be boot_fat_jar|plain_jar: %s" % packaging)
        from common_lib.toolchain import build_jdk, jdk_env               # 지연 import (toolchain → run_resources)
        root = Path(root)
        res = self._resolve(root, opts)
        ant = self.ant_executable()
        props = ["-D%s=%s" % (k, v) for k, v in ((opts.ant_properties if opts is not None else ()) or ())]
        argv = [ant, "-noinput", "-buildfile", _rel(root, res.build_file)] + props + [res.target]
        return BuildStep(argv=argv, cwd=root, env=jdk_env(build_jdk(getattr(opts, "build_java_home", None))), label="ant " + res.target)

    def runtime_classpath(self, root, module, opts, resolve, runner=None):
        """spec §4.2·§4.6: 실행 classpath = 컴파일 classpath(테스트 전용 jar 제외) + 산출물. resolve=False 는 지금 디스크 기준 이름 예측(복사 없음),
        resolve=True 는 산출물이 없으면 먼저 Ant 대상(package)을 실행하고(4d Task 23 — prepare-test-env --resolve-classpath 는 실행기 패키징 전에 불린다,
        Gradle bbtgCopyRuntimeLibs·Eclipse 컴파일과 같다; spec D8) 산출물 존재 확인(없으면 build_failed: ant artifact missing) 뒤 ordered_lib 복사.
        runner(argv, cwd, timeout) → (rc, out) 를 주면 그것으로, 없으면 빌드 JDK env 로 직접 실행한다."""
        root = Path(root)
        res = self._resolve(root, self._opts(root, opts))
        app_rel = _rel(root, res.artifact_path)
        strategy, head = ("copy_dependencies", "app.jar") if res.kind == "jar" else ("classes_dir", "classes")
        lib_rel = module_prefix(module) + LIB_DIR if module is not None else LIB_DIR
        entries = self._entries(res)
        if not resolve:
            return ClasspathResult(strategy, app_rel, lib_rel, (head,) + ordered_names(entries), {"resolved": False})
        if not Path(res.artifact_path).exists():
            self._run_package(root, module, opts, runner)
        if not Path(res.artifact_path).exists():
            raise BuildFailed("build_failed: ant artifact missing: %s" % app_rel)
        names = ordered_lib(entries, root / lib_rel)
        return ClasspathResult(strategy, app_rel, lib_rel, (head,) + names, {"resolved": True})

    def _run_package(self, root, module, opts, runner=None):
        """Ant 대상 실행 (ant 없음 → BuildUnsupported, 실패 → build_failed: ant <target> + 출력 꼬리)."""
        import os
        import subprocess
        step = self.package(root, module, "plain_jar", self._opts(root, opts))   # fix M3: opts=None 이면 layout 이 캐시한 옵션(대상·JDK)
        if runner is not None:
            rc, out = runner(step.argv, root, 900)
        else:
            try:
                proc = subprocess.run(step.argv, cwd=str(root), env={**os.environ, **(step.env or {})}, capture_output=True, text=True, timeout=900)
                rc, out = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
            except subprocess.TimeoutExpired:
                rc, out = 124, "timeout 900s"
        if rc != 0:
            raise BuildFailed("build_failed: ant %s\n" % step.argv[-1] + "\n".join(str(out).splitlines()[-30:]))

    def test_step(self, root, module, test_classes, invocation, sys_props, env, opts):
        inv = dict(invocation or {})
        if inv.get("mode") == "raw" or inv.get("source") in ("--test-task", "--test-cmd"):
            raise BuildUnsupported(reasons.reason(reasons.TEST_TASK_OPTION_UNSUPPORTED, self.id))
        from common_lib import junit_runner                                # P-14: 지연 import (모듈 top 순환 방지)
        from common_lib.build_adapters import maven
        root = Path(root)
        release = (opts.java_release if opts is not None and opts.java_release else None) or (module.java_release if module is not None else None)   # --java-release 우선 (Eclipse 와 같은 순서)

        def call(timeout=None):                                            # timeout = 실행기 --test-timeout (executor_build.run_test)
            return junit_runner.run(root, module, self, test_classes, inv, list(sys_props or []), dict(env or {}), opts,
                                    java_release=release, copier=maven.copy_artifacts, timeout=timeout)
        return BuildStep(argv=None, cwd=root, env=dict(env or {}), call=call, label="ant junit")

    def test_reports_dir(self, root, module, run_id, task=None):
        return module.root(Path(root)) / TEST_REPORTS_DIR / str(run_id)

    def class_output_dirs(self, root, module):
        """R-17: build 파일의 <javac destdir> (bbtg 는 Ant 를 다시 컴파일하지 않는다)."""
        return [Path(root) / module.output_dir] if module.output_dir else []

    def coverage_report_dir(self, root, module):
        return module.root(Path(root)) / COVERAGE_DIR

    # ── 의존 증거 (§6.2a) ──
    def jar_names(self, root, module) -> tuple:
        """정적 classpath(지금 디스크 glob)의 jar 파일 이름 — 런타임 어댑터 spring_major 증거(Project.jar_names). 해석 불가면 ()."""
        try:
            res = self._resolve(Path(root), self._opts(root, None))
            paths = ant_model.classpath_entries(res.model, res.javac, res.root)
        except BuildUnsupported:
            return ()
        return tuple(sorted({p.name for p in paths if p.is_file() and p.name.endswith(".jar")}))

    def dependencies(self, root, module):
        """classpath jar 이름 `<artifactId>-<version>.jar` → {artifactId: version} (버전 없으면 "")."""
        out = {}
        for name in self.jar_names(root, module):
            match = _JAR_VERSION.match(name)
            if match:
                out.setdefault(match.group("a"), match.group("v"))
            else:
                out.setdefault(name[:-4], "")
        return out
