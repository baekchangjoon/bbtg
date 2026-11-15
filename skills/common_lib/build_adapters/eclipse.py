# -*- coding: utf-8 -*-
"""Eclipse(.classpath) 빌드 어댑터 (4d spec §4.1·§4.4·§4.6, R-22·R-23, Task 20).

정적 모델·컴파일은 `eclipse_model`. bbtg 가 직접 도구 JDK javac 로 `<module>/.bbtg/build/classes` 에 컴파일한다(IDE `output`(bin/) 불변).
실행기·prepare-test-env 가 넘기는 패키징 의도는 `plain_jar` 하나다(R-23 — `classes` 의도는 없다). 실행 classpath 는 순서 보존
`<module>/.bbtg/build/lib/NNN-…`(base.ordered_lib — Ant 와 공용), 앱 산출물은 클래스 디렉터리(strategy `classes_dir`).
테스트 실행은 junit_runner(Task 21) — 그 전까지 NotImplementedError(P-14).
"""
from __future__ import annotations

import re
from pathlib import Path

from common_lib import source_layout as sl
from common_lib.build_adapters import eclipse_model, reasons
from common_lib.build_adapters.base import (BuildAdapter, BuildFailed, BuildStep, BuildUnsupported, ClasspathResult, evidence,
                                            module_prefix, ordered_lib, ordered_names)

JAVA_NATURE = "org.eclipse.jdt.core.javanature"
M2E_CONTAINER = "org.eclipse.m2e.MAVEN2_CLASSPATH_CONTAINER"
BUILDSHIP_CONTAINER = "org.eclipse.buildship.core.gradleclasspathcontainer"
CLASSES_DIR = ".bbtg/build/classes"
LIB_DIR = ".bbtg/build/lib"
TEST_REPORTS_DIR = ".bbtg/build/test-reports"
COVERAGE_DIR = ".bbtg/build/reports/server-coverage"
PACKAGE_LABEL = "eclipse javac → .bbtg/build/classes"
LEGACY = ["javac", "-d", CLASSES_DIR, "@sources.txt"]          # R-20 호환 고정 argv (안내 문구용 — 실제 argv 는 eclipse_model.compile)
_JAR_VERSION = re.compile(r"^(?P<a>.+?)-(?P<v>\d[\w.\-]*)\.jar$")

# dependencies(root, module) 계약에는 opts 가 없다 — 같은 프로세스에서 layout(root, opts) 가 본 옵션(--eclipse-*)을 루트별로 기억한다(Ant 와 같은 방식).
_OPTS_BY_ROOT: dict = {}


def _read(path: Path) -> str:
    try:
        return re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8", errors="replace"), flags=re.S)
    except OSError:
        return ""


def managed_build_missing(root) -> bool:
    """`.classpath` 에 m2e/buildship 컨테이너가 있는데 해당 빌드 파일이 없다 (spec §4.4)."""
    root = Path(root)
    text = _read(root / ".classpath")
    if M2E_CONTAINER in text and not (root / "pom.xml").is_file():
        return True
    if BUILDSHIP_CONTAINER in text and not any((root / n).is_file() for n in ("build.gradle", "build.gradle.kts")):
        return True
    return False


class EclipseAdapter(BuildAdapter):
    id = "eclipse"

    def detect(self, root, opts=None):
        root = Path(root)
        if not (root / ".classpath").is_file() or not (root / ".project").is_file():
            return None
        if JAVA_NATURE not in _read(root / ".project"):
            return None
        return evidence(10, [".classpath", ".project " + JAVA_NATURE])

    def legacy_argv(self, packaging):
        if packaging not in ("boot_fat_jar", "plain_jar"):
            raise ValueError("packaging must be boot_fat_jar|plain_jar: %s" % packaging)
        return list(LEGACY)

    # ── 정적 해석 ──
    @staticmethod
    def _opts(root, opts):
        if opts is not None:
            return opts
        return _OPTS_BY_ROOT.get(str(Path(root).resolve()))

    @staticmethod
    def _model(root: Path):
        if managed_build_missing(root):
            raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_MANAGED_BUILD_MISSING))
        try:
            return eclipse_model.parse(root)
        except eclipse_model.EclipseModelError as exc:
            name = ".project" if str(exc).startswith(".project") else ".classpath"
            raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_CLASSPATH_UNREADABLE, name)) from exc

    def _resolve(self, root, opts):
        root = Path(root)
        model = self._model(root)
        return model, eclipse_model.resolve(model, root, opts)

    def layout(self, root, opts):
        root = Path(root)
        _OPTS_BY_ROOT[str(root.resolve())] = opts
        model, res = self._resolve(root, opts)
        return sl.single_module("eclipse", root, model.project_name,
                                source_roots=res.source_roots,
                                resource_roots=res.source_roots,                 # 비 Java 파일은 소스 루트에서 복사 (§4.4)
                                test_source_root=(getattr(opts, "test_root", None) or sl.BBTG_TEST_ROOT),
                                test_resource_root=sl.BBTG_TEST_RESOURCES,
                                output_dir=CLASSES_DIR,
                                java_release=res.java_release,
                                packaging="jar")

    def java_release(self, root, module, opts):
        if opts is not None and opts.java_release:
            return int(opts.java_release)
        if module is not None and module.java_release is not None:
            return module.java_release
        return eclipse_model.java_release(self._model(Path(root)))

    # ── 실행 ──
    def _release(self, root, module, opts) -> int:
        release = self.java_release(root, module, opts)
        if release is None:
            from common_lib.java_level import level_reason
            raise BuildUnsupported(level_reason(None, module.path if module is not None else "."))
        return release

    def _build(self, root: Path, module, opts, tool, release: int) -> int:
        model, res = self._resolve(root, opts)
        out_dir = (module.root(root) if module is not None else root) / CLASSES_DIR
        return eclipse_model.build_into(res, root, out_dir, tool, release, model.project_name)

    def package(self, root, module, packaging, opts):
        if packaging == "boot_fat_jar":
            raise BuildUnsupported(reasons.reason(reasons.BOOT_REQUIRES_MAVEN_OR_GRADLE, self.id))
        if packaging != "plain_jar":
            raise ValueError("packaging must be boot_fat_jar|plain_jar: %s" % packaging)
        from common_lib.toolchain import tool_jdk, tool_jdk_reason       # 지연 import (toolchain → run_resources)
        root = Path(root)
        release = self._release(root, module, opts)
        tool = tool_jdk(getattr(opts, "tool_java_home", None) if opts is not None else None)
        reason = tool_jdk_reason(tool, release)                           # 컴파일보다 먼저 (spec §6.4)
        if reason:
            raise BuildUnsupported(reason)
        self._resolve(root, opts)                                         # 미해석 .classpath 항목은 단계를 만들기 전에 사유로

        def call():
            self._build(root, module, opts, tool, release)
        return BuildStep(argv=None, cwd=root, env={}, call=call, label=PACKAGE_LABEL)

    def runtime_classpath(self, root, module, opts, resolve, runner=None):
        """spec §4.4·§4.6: 앱 산출물 = `.bbtg/build/classes`(classes_dir), lib = 해석한 classpath 의 순서 보존 복사.
        resolve=False 는 이름 예측(복사·컴파일 없음). resolve=True 는 클래스 디렉터리가 없으면 먼저 컴파일하고(prepare-test-env
        --resolve-classpath 가 실행기 패키징 전에 불릴 수 있다 — Task 20 판정 5) ordered_lib 복사. runner 는 쓰지 않는다."""
        root = Path(root)
        opts = self._opts(root, opts)
        _model, res = self._resolve(root, opts)
        prefix = module_prefix(module) if module is not None else ""
        classes_rel, lib_rel = prefix + CLASSES_DIR, prefix + LIB_DIR
        if not resolve:
            return ClasspathResult("classes_dir", classes_rel, lib_rel, ("classes",) + ordered_names(res.classpath), {"resolved": False})
        if not (root / classes_rel).is_dir():
            from common_lib.toolchain import tool_jdk, tool_jdk_reason
            release = self._release(root, module, opts)
            tool = tool_jdk(getattr(opts, "tool_java_home", None) if opts is not None else None)
            reason = tool_jdk_reason(tool, release)
            if reason:
                raise BuildUnsupported(reason)
            self._build(root, module, opts, tool, release)
        if not (root / classes_rel).is_dir():
            raise BuildFailed("build_failed: eclipse classes missing: %s" % classes_rel)
        names = ordered_lib(res.classpath, root / lib_rel)
        return ClasspathResult("classes_dir", classes_rel, lib_rel, ("classes",) + names, {"resolved": True})

    def test_step(self, root, module, test_classes, invocation, sys_props, env, opts):
        inv = dict(invocation or {})
        if inv.get("mode") == "raw" or inv.get("source") in ("--test-task", "--test-cmd"):
            raise BuildUnsupported(reasons.reason(reasons.TEST_TASK_OPTION_UNSUPPORTED, self.id))
        try:
            from common_lib import junit_runner                            # P-14: Task 21 이 만든다
        except ImportError as exc:                                         # `from pkg import mod` 은 모듈이 없을 때 ImportError 로 온다
            import importlib.util
            if importlib.util.find_spec("common_lib.junit_runner") is not None:
                raise                                                      # 모듈은 있는데 그 안의 import 가 깨졌다 — 숨기지 않는다
            raise NotImplementedError("Task 21") from exc
        from common_lib.build_adapters import maven
        root = Path(root)
        release = (opts.java_release if opts is not None and opts.java_release else None) or (module.java_release if module is not None else None)

        def call():
            return junit_runner.run(root, module, self, test_classes, inv, list(sys_props or []), dict(env or {}), opts,
                                    java_release=release, copier=maven.copy_artifacts)
        return BuildStep(argv=None, cwd=root, env=dict(env or {}), call=call, label="eclipse junit")

    def test_reports_dir(self, root, module, run_id, task=None):
        return module.root(Path(root)) / TEST_REPORTS_DIR / str(run_id)

    def class_output_dirs(self, root, module):
        return [module.root(Path(root)) / CLASSES_DIR]

    def coverage_report_dir(self, root, module):
        return module.root(Path(root)) / COVERAGE_DIR

    # ── 의존 증거 (§6.2a) ──
    def jar_names(self, root, module) -> tuple:
        """`.classpath` 가 가리키는 jar 중 지금 디스크에 있는 것의 파일 이름 — 런타임 어댑터 spring_major 증거(Project.jar_names).
        해석할 수 없는 항목(var·user library·누락 lib)은 건너뛴다(사유는 layout 이 낸다 — 미해석 var 가 있어도 Spring 판정은 남긴다)."""
        root = Path(root)
        opts = self._opts(root, None)
        try:
            model = self._model(root)
        except BuildUnsupported:
            return ()
        names = set()
        for entry in model.entries:
            try:
                if entry.kind == "lib" and not entry.test:
                    paths = [eclipse_model._lib_path(entry.path, root, opts)]
                elif entry.kind == "var":
                    paths = [eclipse_model._var_path(entry.path, opts)]
                elif entry.kind == "con" and entry.path.startswith(eclipse_model.USER_LIBRARY):
                    paths = eclipse_model._user_library(entry.path[len(eclipse_model.USER_LIBRARY):], opts)
                else:
                    continue
            except BuildUnsupported:
                continue
            names |= {p.name for p in paths if p.is_file() and p.name.endswith(".jar")}
        return tuple(sorted(names))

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
