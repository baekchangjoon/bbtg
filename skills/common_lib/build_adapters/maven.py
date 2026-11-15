# -*- coding: utf-8 -*-
"""Maven 빌드 어댑터 (4d spec §3.3·§3.5, R-2·R-20·R-29).

모듈 "." 의 argv 는 4c 와 바이트 동일하다: 패키징 `mvn -q -DskipTests package`(mvn 고정 — 기존 package_command),
테스트 = 기존 `coverage_tools.build_test_command` 결과 그대로. 멀티 모듈만 `-pl <M> -am` 을 더한다.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from common_lib import source_layout as sl
from common_lib.build_adapters import reasons
from common_lib.build_adapters.base import (BuildAdapter, BuildFailed, BuildOptions, BuildStep, BuildUnsupported, build_jdk_env,
                                            ClasspathResult, as_unsupported, evidence, module_prefix)

COPY_DEPS = ["mvn", "-q", "dependency:copy-dependencies", "-DincludeScope=runtime", "-DoutputDirectory=target/bbtg-lib"]
LEGACY_PACKAGE = ["mvn", "-q", "-DskipTests", "package"]          # R-20: coverage_tools.package_command 호환 고정 argv
LIB_DIR = "target/bbtg-lib"


def wrapper_or_cli(root) -> str:
    """사용자 안내용 실행 명령 이름 (래퍼 파일이 있으면 래퍼, 없으면 PATH 의 mvn) — prepare-test-env start_cmd 등."""
    return "./mvnw" if (Path(root) / "mvnw").is_file() else "mvn"


def _default_runner(cmd, cwd, timeout=900):
    from common_lib.runtime_adapters.base import default_runner     # 지연 import (P-6)
    return default_runner(cmd, cwd, timeout)


COPY_TIMEOUT = 900                     # 좌표 하나의 dependency:copy 시한(초)


def copy_artifacts(coords: list, dest: Path, runner=None) -> list:
    """R-29: 좌표(g:a:v)마다 `mvn dependency:copy` 로 dest 에 받는다. mvn 부재면 BuildUnsupported(TEST_LIBS_UNAVAILABLE).
    반환 = 받은 파일 경로 목록. runner(cmd, cwd, timeout) -> (rc, output) 주입 가능(selftest 의 가짜 mvn)."""
    if runner is None:
        if shutil.which("mvn") is None:
            raise BuildUnsupported(reasons.reason(reasons.TEST_LIBS_UNAVAILABLE))
        runner = _default_runner
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    out = []
    for coord in coords:
        parts = str(coord).split(":")
        if len(parts) < 3:
            raise ValueError("maven coordinate needs g:a:v — %s" % coord)
        try:
            rc, text = runner(["mvn", "-q", "dependency:copy", "-Dartifact=%s" % coord, "-DoutputDirectory=%s" % dest], dest, COPY_TIMEOUT)
        except subprocess.TimeoutExpired as exc:
            raise BuildFailed("build_failed: mvn dependency:copy %s timed out after %ds" % (coord, COPY_TIMEOUT)) from exc
        if rc != 0:
            raise BuildFailed("build_failed: mvn dependency:copy %s\n%s" % (coord, "\n".join(str(text).splitlines()[-30:])))
        out.append(dest / ("%s-%s.jar" % (parts[1], parts[2])))
    return out


class MavenAdapter(BuildAdapter):
    id = "maven"

    # ── 탐지·레이아웃 ──
    def detect(self, root, opts=None):
        root = Path(root)
        score, why = 0, []
        if (root / "pom.xml").is_file():
            score, why = 10, ["pom.xml"]
        if (root / "mvnw").exists():
            score += 1
            why.append("mvnw")
        return evidence(score, why) if score else None

    def legacy_argv(self, packaging):
        return list(LEGACY_PACKAGE)

    def layout(self, root, opts):
        try:
            return sl.maven_layout(Path(root), tuple((opts.maven_profiles if opts else ()) or ()))
        except sl.LayoutError as exc:
            raise as_unsupported(exc) from exc

    def java_release(self, root, module, opts):
        if opts is not None and opts.java_release:
            return int(opts.java_release)
        try:
            return sl.java_release_of(Path(root), module, "maven")
        except sl.LayoutError as exc:
            raise as_unsupported(exc) from exc

    # ── argv ──
    @staticmethod
    def _wrapper(root: Path) -> str:
        return "./mvnw" if (Path(root) / "mvnw").exists() else "mvn"

    @staticmethod
    def _pl(module) -> list:
        return [] if module.path in (".", "") else ["-pl", module.path, "-am"]

    @staticmethod
    def _profiles(opts, extra: str = "") -> list:
        names: list = list((opts.maven_profiles if opts else ()) or ())
        if extra and extra not in names:
            names.append(extra)
        return ["-P%s" % p for p in names]

    def _cmd(self, root, module) -> str:
        # 모듈 "." 은 기존 package_command 와 같이 mvn 고정, 멀티 모듈은 build_test_command 의 래퍼 규칙(mvnw 우선)
        return "mvn" if module.path in (".", "") else self._wrapper(root)

    def package(self, root, module, packaging, opts):
        if packaging not in ("boot_fat_jar", "plain_jar"):
            raise ValueError("packaging must be boot_fat_jar|plain_jar: %s" % packaging)
        argv = [self._cmd(root, module), "-q", "-DskipTests"] + self._pl(module) + self._profiles(opts) + ["package"]
        return BuildStep(argv=argv, cwd=Path(root), env=build_jdk_env(opts) or {}, label="maven package")

    def copy_deps_argv(self, root, module, opts) -> list:
        """R-2: 비 Boot 2단계의 두 번째 — 모듈 "." 이고 프로필이 없으면 COPY_DEPS 바이트 동일(모듈 "." + 프로필은 -P 만 더한다).

        멀티 모듈은 spec §3.5 대로 같은 reactor 에서 `package` 뒤에 복사한다 — 실측(Task 18, mvn 3.9.9): lifecycle 단계 없는
        `-pl M -am dependency:copy-dependencies` 단독 실행은 reactor 형제(common)를 풀지 못해 "Could not find artifact" 로 실패한다."""
        if module.path in (".", ""):
            extra = self._profiles(opts)
            return list(COPY_DEPS) if not extra else COPY_DEPS[:3] + extra + COPY_DEPS[3:]
        return ([self._cmd(root, module), "-q", "-DskipTests"] + self._pl(module) + self._profiles(opts)
                + ["package", COPY_DEPS[2]] + COPY_DEPS[3:])

    # ── classpath ──
    def _predict_jar(self, root: Path, module) -> Optional[str]:
        """<module>/target/<finalName | artifactId-version>.jar (버전·이름 해석 불가면 None). 깨진 pom 은 BuildUnsupported."""
        try:
            chain = sl.pom_chain(root, module.root(root), None)
        except sl.LayoutError as exc:
            raise as_unsupported(exc) from exc
        if not chain:
            return None
        props = sl.pom_properties(chain)
        own = chain[0].el
        try:
            final = sl.xml_text(own, "build/finalName")
            if final:
                name = sl.resolve_property(final, props)
            else:
                artifact = sl.xml_text(own, "artifactId")
                version = sl.xml_text(own, "version") or sl.xml_text(own, "parent/version")
                if not artifact or not version:
                    return None
                props.setdefault("project.version", version)
                name = "%s-%s" % (sl.resolve_property(artifact, props), sl.resolve_property(version, props))
        except sl.LayoutError:
            return None
        return module_prefix(module) + "target/%s.jar" % name

    @staticmethod
    def _find_jar(root: Path, module, predicted: Optional[str]) -> Optional[str]:
        if predicted and (root / predicted).is_file():
            return predicted
        target = module.root(root) / "target"
        jars = [j for j in target.glob("*.jar")
                if not j.name.endswith(("-plain.jar", "-sources.jar", "-javadoc.jar", "-tests.jar")) and not j.name.startswith("original-")]
        if not jars:
            return predicted
        best = max(jars, key=lambda j: (j.stat().st_mtime, j.name))
        return module_prefix(module) + "target/" + best.name

    def runtime_classpath(self, root, module, opts, resolve, runner=None):
        from common_lib.runtime_adapters import base as rt               # 지연 import (P-6)
        root = Path(root)
        lib = module_prefix(module) + LIB_DIR
        project = rt.scan_project(module.root(root))
        if not resolve:
            predicted = self._predict_jar(root, module)
            checks = rt.jar_checks(project, None)
            checks.update({"resolved": False, "jar": Path(predicted).name if predicted else None})
            return ClasspathResult("copy_dependencies", predicted, lib, (), checks)
        runner = runner or rt.default_runner
        jar_rel = self._find_jar(root, module, self._predict_jar(root, module))
        checks = rt.jar_checks(project, (root / jar_rel) if jar_rel else None, runner)
        checks["resolved"] = True
        if rt.runnable(checks):
            return ClasspathResult("runnable_jar", jar_rel, None, (), checks)
        return ClasspathResult("copy_dependencies", jar_rel, self.copy_runtime_libs(root, module, opts, runner), (), checks)

    def copy_runtime_libs(self, root, module, opts, runner=None) -> str:
        """비 Boot 2단계의 복사 단계만 (copy_deps_argv 를 루트에서 실행) → lib_dir(R-22). 실패는 BuildFailed.
        runtime_adapters.base.resolve_nonboot_classpath 의 프로브 폴백(force=copy_dependencies)이 jar 판정 없이 이 단계만 부른다(R-F5)."""
        from common_lib.runtime_adapters import base as rt               # 지연 import (P-6)
        root = Path(root)
        rc, out = rt.call_runner(runner or rt.default_runner, self.copy_deps_argv(root, module, opts), root, 900, build_jdk_env(opts))   # 빌드 JDK env (I-2)
        if rc != 0:
            raise BuildFailed("build_failed: maven copy-dependencies\n" + "\n".join(str(out).splitlines()[-30:]))
        return module_prefix(module) + LIB_DIR

    # ── 테스트 ──
    def test_step(self, root, module, test_classes, invocation, sys_props, env, opts):
        from common_lib.coverage_tools import build_test_command
        root = Path(root)
        invocation = invocation or {}
        if module.path in (".", "") or invocation.get("mode") == "raw":
            argv = build_test_command(root, invocation, test_classes, list(sys_props))
            if opts is not None and opts.maven_profiles and invocation.get("mode") != "raw":
                have = [a for a in argv if a.startswith("-P")]
                add = [p for p in self._profiles(opts) if p not in have]
                at = next((i for i, a in enumerate(argv) if a.startswith("-Dtest=")), len(argv))
                argv = argv[:at] + add + argv[at:]
        else:
            task = invocation.get("task") or "test"
            argv = ([self._wrapper(root), "-pl", module.path, "-am", task] + self._profiles(opts, invocation.get("profile") or "")
                    + ["-Dtest=%s" % test_classes, "-Dsurefire.failIfNoSpecifiedTests=false"] + list(sys_props))
        return BuildStep(argv=argv, cwd=root, env=dict(env or {}), label="maven test")

    def test_reports_dir(self, root, module, run_id, task=None):
        return module.root(Path(root)) / "target" / "surefire-reports"

    def class_output_dirs(self, root, module):
        return [module.root(Path(root)) / "target" / "classes"]

    def coverage_report_dir(self, root, module):
        return module.root(Path(root)) / "target" / "site" / "server-coverage"

    # ── 의존 증거 (§6.2a) ──
    def dependencies(self, root, module):
        root = Path(root)
        try:
            chain = sl.pom_chain(root, module.root(root), None)
        except sl.LayoutError as exc:
            raise as_unsupported(exc) from exc
        if not chain:
            return {}
        props = sl.pom_properties(chain)
        own = chain[0].el
        own_version = sl.xml_text(own, "version") or sl.xml_text(own, "parent/version")
        if own_version:
            props.setdefault("project.version", own_version)

        def val(text) -> str:
            if not text:
                return ""
            try:
                return sl.resolve_property(text, props).strip()
            except sl.LayoutError:
                return ""

        managed, boms = {}, {}
        for pom in reversed(chain):                       # 자식 선언이 부모를 덮는다
            for dep in pom.el.findall("dependencyManagement/dependencies/dependency"):
                artifact = val(sl.xml_text(dep, "artifactId"))
                if not artifact:
                    continue
                managed[artifact] = val(sl.xml_text(dep, "version"))
                if sl.xml_text(dep, "scope") == "import":      # BOM import 는 선언 자체가 증거 (spring-framework-bom 등)
                    boms[artifact] = managed[artifact]
        out = {}
        parent = own.find("parent")
        if parent is not None and sl.xml_text(parent, "artifactId"):
            out[val(sl.xml_text(parent, "artifactId"))] = val(sl.xml_text(parent, "version"))
        out.update(boms)
        for pom in reversed(chain):
            for section in ("dependencies/dependency", "build/plugins/plugin"):
                for dep in pom.el.findall(section):
                    artifact = val(sl.xml_text(dep, "artifactId"))
                    if not artifact:
                        continue
                    version = val(sl.xml_text(dep, "version")) or managed.get(artifact, "")
                    if version or artifact not in out:
                        out[artifact] = version
        return {k: v for k, v in out.items() if k and not re.search(r"\$\{", k)}
