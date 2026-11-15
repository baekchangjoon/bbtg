# -*- coding: utf-8 -*-
"""Gradle 빌드 어댑터 (4d spec §3.3·§3.4, R-1·R-20·R-21).

모듈 "." 의 테스트 argv 는 기존 `coverage_tools.build_test_command` 결과 그대로다. 비 Boot classpath 는 init script
`gradle/bbtg-init.gradle`(`bbtgCopyRuntimeLibs`, jar 에 의존)을 `--init-script` 로 붙여 만든다 — SUT 빌드 파일은 쓰지 않는다(REQ-587b).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

from common_lib import source_layout as sl
from common_lib.build_adapters import reasons
from common_lib.build_adapters.base import (BuildAdapter, BuildFailed, BuildStep, BuildUnsupported, ClasspathResult, as_unsupported, build_jdk_env,
                                            evidence, module_prefix)

LEGACY = {"boot_fat_jar": ["./gradlew", "-q", "bootJar"], "plain_jar": ["./gradlew", "-q", "jar"]}   # R-20 고정 리터럴 (영구)
LIB_DIR = "build/bbtg-lib"
INIT_SCRIPT = Path(__file__).resolve().parent / "gradle" / "bbtg-init.gradle"
TEST_INIT_SCRIPT = Path(__file__).resolve().parent / "gradle" / "bbtg-test-init.gradle"   # 4d Task 23: -D → 테스트 JVM 전달
FORWARD_PROP = "bbtg.test.forward"
COPY_TASK = "bbtgCopyRuntimeLibs"
_NOT_APP_JAR = ("-plain.jar", "-sources.jar", "-javadoc.jar")
_CONFIGS = ("implementation", "api", "runtimeOnly", "compileOnly")


def wrapper_or_cli(root) -> str:
    """사용자 안내용 실행 명령 이름 (래퍼 파일이 있으면 래퍼, 없으면 gradle) — 탐지 실패를 사유로 바꾸지 않는다(gradle_cmd 와 다름)."""
    return "./gradlew" if (Path(root) / "gradlew").is_file() else "gradle"


def gradle_cmd(root, which=shutil.which) -> str:
    """`./gradlew`(래퍼가 있으면) → PATH `gradle` → BuildUnsupported(gradle not found)."""
    if (Path(root) / "gradlew").exists():
        return "./gradlew"
    if which("gradle"):
        return "gradle"
    raise BuildUnsupported(reasons.reason(reasons.GRADLE_NOT_FOUND))


def forward_argv(sys_props) -> list:
    """`gradle -Dk=v` 는 Gradle JVM 의 프로퍼티다 — 생성 테스트(포크된 Test JVM)가 읽도록 init script 로 같은 키를 옮긴다 (4d Task 23,
    E2E-V3 에서 드러남: 이전에는 test.run.id 등이 테스트 JVM 에 없었다). argv 꼬리 = --init-script <bbtg-test-init.gradle> -Dbbtg.test.forward=<keys>.
    값은 이미 -D 로 넘어가므로 키 이름만 싣는다(비밀값은 애초에 -D 가 아니라 env 로만 간다)."""
    keys = [str(x)[2:].split("=", 1)[0] for x in sys_props if str(x).startswith("-D")]
    return ["--init-script", str(TEST_INIT_SCRIPT), "-D%s=%s" % (FORWARD_PROP, ",".join(keys))]


class GradleAdapter(BuildAdapter):
    id = "gradle"

    def detect(self, root, opts=None):
        root = Path(root)
        score, why = 0, []
        for name in ("build.gradle", "build.gradle.kts"):
            if (root / name).is_file():
                score, why = 10, [name]
                break
        if (root / "gradlew").exists():
            score += 1
            why.append("gradlew")
        return evidence(score, why) if score else None

    def legacy_argv(self, packaging):
        if packaging not in LEGACY:
            raise ValueError("packaging must be boot_fat_jar|plain_jar: %s" % packaging)
        return list(LEGACY[packaging])

    def layout(self, root, opts):
        try:
            return sl.gradle_layout(Path(root))
        except sl.LayoutError as exc:
            raise as_unsupported(exc) from exc

    def java_release(self, root, module, opts):
        if opts is not None and opts.java_release:
            return int(opts.java_release)
        try:
            return sl.java_release_of(Path(root), module, "gradle")
        except sl.LayoutError as exc:
            raise as_unsupported(exc) from exc

    def package(self, root, module, packaging, opts):
        if packaging not in ("boot_fat_jar", "plain_jar"):
            raise ValueError("packaging must be boot_fat_jar|plain_jar: %s" % packaging)
        if packaging == "boot_fat_jar":
            return BuildStep(argv=[gradle_cmd(root), "-q", sl.gradle_task_path(module, "bootJar")], cwd=Path(root),
                             env=build_jdk_env(opts) or {}, label="gradle bootJar")
        return BuildStep(argv=[gradle_cmd(root), "-q", "--init-script", str(INIT_SCRIPT), sl.gradle_task_path(module, COPY_TASK)],
                         cwd=Path(root), env=build_jdk_env(opts) or {}, label="gradle " + COPY_TASK)

    @staticmethod
    def _select_jar(root: Path, module) -> str:
        """`build/libs/*.jar` 에서 -plain·-sources·-javadoc 을 뺀 정확히 하나 (둘 이상 → jar ambiguous, 없음 → build_failed)."""
        libs = module.root(root) / "build" / "libs"
        jars = sorted(j.name for j in libs.glob("*.jar") if not j.name.endswith(_NOT_APP_JAR)) if libs.is_dir() else []
        if len(jars) > 1:
            raise BuildUnsupported(reasons.reason(reasons.GRADLE_JAR_AMBIGUOUS))
        if not jars:
            raise BuildFailed("build_failed: no jar under %sbuild/libs" % module_prefix(module))
        return module_prefix(module) + "build/libs/" + jars[0]

    def runtime_classpath(self, root, module, opts, resolve, runner=None):
        lib = module_prefix(module) + LIB_DIR
        if not resolve:
            return ClasspathResult("copy_dependencies", None, lib, (), {"resolved": False})
        from common_lib.runtime_adapters import base as rt               # 지연 import (P-6)
        root = Path(root)
        step = self.package(root, module, "plain_jar", opts)           # gradle 없음 → BuildUnsupported (실행 전)
        rc, out = rt.call_runner(runner or rt.default_runner, step.argv, root, 900, step.env or None)   # 최신이면 UP-TO-DATE — jar + build/bbtg-lib 를 보장한다 (빌드 JDK env — I-2)
        if rc != 0:
            raise BuildFailed("build_failed: gradle %s\n" % COPY_TASK + "\n".join(str(out).splitlines()[-30:]))
        jar = self._select_jar(root, module)
        (root / lib).mkdir(parents=True, exist_ok=True)               # 의존이 없으면 Copy 가 NO-SOURCE 로 건너뛰어 디렉터리가 없다 — Docker COPY 대상 보장
        return ClasspathResult("copy_dependencies", jar, lib, (), {"resolved": True})

    def test_step(self, root, module, test_classes, invocation, sys_props, env, opts):
        from common_lib.coverage_tools import build_test_command, gradle_rerun_flag
        root = Path(root)
        invocation = invocation or {}
        if module.path in (".", "") or invocation.get("mode") == "raw":
            argv = build_test_command(root, invocation, test_classes, list(sys_props))
        else:
            task = invocation.get("task") or "test"
            argv = [gradle_cmd(root), sl.gradle_task_path(module, task), gradle_rerun_flag(root)]
            for cls in test_classes.split(","):
                if cls.strip():
                    argv.extend(["--tests", cls.strip()])
            argv += list(sys_props)
        if invocation.get("mode") != "raw":
            argv += forward_argv(sys_props)
        return BuildStep(argv=argv, cwd=root, env=dict(env or {}), label="gradle test")

    def test_reports_dir(self, root, module, run_id, task=None):
        return module.root(Path(root)) / "build" / "test-results" / (task or "test")     # 사용자 태스크(--test-task gradle:X) → build/test-results/X

    def class_output_dirs(self, root, module):
        return [module.root(Path(root)) / "build" / "classes" / "java" / "main"]

    def coverage_report_dir(self, root, module):
        return module.root(Path(root)) / "build" / "reports" / "server-coverage"

    # ── 의존 증거 (§6.2a) ──
    def dependencies(self, root, module):
        root = Path(root)
        texts = []
        for directory in ([root] if module.path in (".", "") else [root, module.root(root)]):
            build_file = sl.gradle_file(directory, "build")
            if build_file is not None:
                texts.append(sl.strip_comments(sl.read_text(build_file)))
        if not texts:
            return {}
        variables = _gradle_properties(root)
        for text in texts:
            variables.update(_gradle_variables(text))
        out = {}
        for text in texts:
            for group, artifact, version in _declarations(text):
                out[artifact] = _substitute(version, variables)
            boot = re.search(r"""id\s*\(?\s*['"]org\.springframework\.boot['"]\s*\)?\s+version\s*\(?\s*['"]([^'"]+)['"]""", text)
            if boot:
                out["spring-boot"] = _substitute(boot.group(1), variables)
        return out


def _gradle_properties(root: Path) -> dict:
    props = {}
    path = root / "gradle.properties"
    if path.is_file():
        for line in sl.read_text(path).splitlines():
            match = re.match(r"\s*([\w.\-]+)\s*[=:]\s*(\S.*?)\s*$", line)
            if match and not line.lstrip().startswith(("#", "!")):
                props[match.group(1)] = match.group(2)
    return props


def _gradle_variables(text: str) -> dict:
    """`ext { x = '1' }`·`ext.x = '1'`·`def x = '1'`·`val x = "1"`·`ext['x'] = '1'`·`set("x", "1")` 의 리터럴."""
    out = {}
    for match in re.finditer(r"""(?:\bext\.|\bdef\s+|\bval\s+|\bvar\s+)?\b([A-Za-z_][\w.]*)\s*=\s*['"]([^'"$]+)['"]""", text):
        out[match.group(1)] = match.group(2)
    for match in re.finditer(r"""\bext\s*\[\s*['"]([\w.\-]+)['"]\s*\]\s*=\s*['"]([^'"$]+)['"]""", text):
        out[match.group(1)] = match.group(2)
    for match in re.finditer(r"""\bset\s*\(\s*['"]([\w.\-]+)['"]\s*,\s*['"]([^'"$]+)['"]\s*\)""", text):
        out[match.group(1)] = match.group(2)
    return out


def _declarations(text: str):
    """(group, artifact, version-literal) — `implementation 'g:a:v'`, `api("g:a:v")`, `platform('g:a:v')` 래퍼, map 표기."""
    configs = "|".join(_CONFIGS)
    string_form = re.compile(r"""\b(?:%s)\s*\(?\s*(?:(?:enforcedPlatform|platform)\s*\(\s*)?['"]([^'":\s]+):([^'":\s]+)(?::([^'"\s]*))?['"]""" % configs)
    for match in string_form.finditer(text):
        yield match.group(1), match.group(2), match.group(3) or ""
    map_form = re.compile(r"""\b(?:%s)\s*\(?\s*group\s*:\s*['"]([^'"]+)['"]\s*,\s*name\s*:\s*['"]([^'"]+)['"](?:\s*,\s*version\s*:\s*['"]([^'"]*)['"])?""" % configs)
    for match in map_form.finditer(text):
        yield match.group(1), match.group(2), match.group(3) or ""


def _substitute(version: str, variables: dict) -> str:
    """`${x}`·`$x` 를 리터럴 변수로 치환. 하나라도 못 풀면 ""."""
    unresolved = []

    def repl(match):
        name = match.group(1) or match.group(2)
        if name in variables:
            return variables[name]
        unresolved.append(name)
        return ""
    value = re.sub(r"\$\{([\w.]+)\}|\$([A-Za-z_]\w*)", repl, version or "")
    return "" if unresolved or "$" in value else value
