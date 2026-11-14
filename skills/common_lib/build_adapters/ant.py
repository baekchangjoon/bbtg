# -*- coding: utf-8 -*-
"""Ant 빌드 어댑터 — Task 4 는 탐지만 (spec §4.1~§4.3, R-24). 나머지 계약은 Task 19 가 채운다."""
from __future__ import annotations

from pathlib import Path

from common_lib.build_adapters import reasons
from common_lib.build_adapters.base import BuildAdapter, BuildUnsupported, evidence

_TODO = "Task 19"


def ant_file_of(root, opts=None):
    """R-24: `--ant-file`(루트 기준 상대 또는 절대)이 가리키는 파일이 있으면 그것, 아니면 루트 build.xml (없으면 None)."""
    root = Path(root)
    if opts is not None and getattr(opts, "ant_file", None):
        candidate = Path(opts.ant_file)
        candidate = candidate if candidate.is_absolute() else root / candidate
        if candidate.is_file():
            return candidate
    default = root / "build.xml"
    return default if default.is_file() else None


class AntAdapter(BuildAdapter):
    id = "ant"

    def detect(self, root, opts=None):
        root = Path(root)
        found = ant_file_of(root, opts)
        if found is None:
            return None
        if opts is not None and getattr(opts, "ant_file", None) and found != root / "build.xml":
            return evidence(10, ["ant_file: %s" % opts.ant_file])
        return evidence(10, ["build.xml"])

    def legacy_argv(self, packaging):
        raise NotImplementedError(_TODO)

    def layout(self, root, opts):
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
