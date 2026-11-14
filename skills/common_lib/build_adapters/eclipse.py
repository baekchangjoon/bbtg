# -*- coding: utf-8 -*-
"""Eclipse(.classpath) 빌드 어댑터 — Task 4 는 탐지와 m2e/buildship 차단만 (spec §4.4, D9). 나머지 계약은 Task 20 이 채운다."""
from __future__ import annotations

import re
from pathlib import Path

from common_lib.build_adapters import reasons
from common_lib.build_adapters.base import BuildAdapter, BuildUnsupported, evidence

_TODO = "Task 20"
JAVA_NATURE = "org.eclipse.jdt.core.javanature"
M2E_CONTAINER = "org.eclipse.m2e.MAVEN2_CLASSPATH_CONTAINER"
BUILDSHIP_CONTAINER = "org.eclipse.buildship.core.gradleclasspathcontainer"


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
        raise NotImplementedError(_TODO)

    def layout(self, root, opts):
        if managed_build_missing(root):
            raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_MANAGED_BUILD_MISSING))
        raise NotImplementedError(_TODO)

    def java_release(self, root, module, opts):
        raise NotImplementedError(_TODO)

    def package(self, root, module, packaging, opts):
        if packaging == "boot_fat_jar":
            raise BuildUnsupported(reasons.reason(reasons.BOOT_REQUIRES_MAVEN_OR_GRADLE, self.id))
        raise NotImplementedError(_TODO)

    def runtime_classpath(self, root, module, opts, resolve, runner=None):
        raise NotImplementedError(_TODO)

    def test_step(self, root, module, test_classes, invocation, sys_props, env, opts):
        raise NotImplementedError(_TODO)

    def test_reports_dir(self, root, module, run_id, task=None):
        raise NotImplementedError(_TODO)

    def class_output_dirs(self, root, module):
        raise NotImplementedError(_TODO)

    def coverage_report_dir(self, root, module):
        raise NotImplementedError(_TODO)

    def dependencies(self, root, module):
        raise NotImplementedError(_TODO)
