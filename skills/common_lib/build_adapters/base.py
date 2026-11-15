# -*- coding: utf-8 -*-
"""빌드 어댑터 계약 (4d spec §3.1·§3.2).

빌드 도구별 사실(탐지 근거, 패키징·classpath·테스트 argv, 산출물·리포트 경로, 의존 선언)은 이 패키지의 어댑터에만 둔다.
실행기·prepare-test-env 는 계약 메서드만 부른다. Python 3.9 호환.

import 방향(P-6): 이 모듈은 module top 에서 runtime_adapters 를 import 하지 않는다 — `Evidence` 는 지연 import 로 재사용한다.
"""
from __future__ import annotations

import abc
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional

from common_lib.source_layout import Layout, LayoutError, Module

if TYPE_CHECKING:  # pragma: no cover — 타입 표기 전용
    from common_lib.runtime_adapters.base import Evidence


# Ant·Eclipse 빌드 정의 파일 — 런타임 어댑터 build_text 가 이어 붙인다(§6.2a). 토큰 정본은 이 패키지다(빌드 lint, §3.2).
ANT_ECLIPSE_TEXT_FILES = ("build.xml", ".classpath")


# 공통 인자 플래그 → BuildOptions 필드 (P-4 정본). Task 14 의 build_cli 가 이 표를 import 해 argparse 결과를 BuildOptions 로 바꾼다.
FLAG_TO_FIELD = {
    "--build": "build", "--module": "module", "--maven-profile": "maven_profiles", "--ant-file": "ant_file",
    "--ant-target": "ant_target", "--ant-property": "ant_properties", "--eclipse-workspace": "eclipse_workspace",
    "--eclipse-var": "eclipse_vars", "--eclipse-userlib": "eclipse_userlibs", "--test-root": "test_root",
    "--test-lib-dir": "test_lib_dir", "--java-release": "java_release", "--boot-major": "boot_major",
    "--build-java-home": "build_java_home", "--tool-java-home": "tool_java_home",
}

PACKAGINGS = ("boot_fat_jar", "plain_jar")                     # R-23: 어댑터가 받는 패키징 의도는 둘뿐
STRATEGIES = ("boot_fat_jar", "runnable_jar", "copy_dependencies", "classes_dir")

# 계약 메서드 이름 (selftest 가 모든 어댑터에서 존재·매개변수 이름 일치를 단언한다 — R-28)
CONTRACT_METHODS = ("detect", "legacy_argv", "layout", "java_release", "package", "runtime_classpath", "test_step",
                    "test_reports_dir", "class_output_dirs", "coverage_report_dir", "dependencies")


@dataclass
class BuildStep:
    """argv 또는 call 중 하나. 비밀값은 env 로만 넘긴다(argv 금지 — REQ-599d)."""
    argv: Optional[list]
    cwd: Path
    env: dict = field(default_factory=dict)
    timeout: int = 900
    call: Optional[Callable[[], None]] = None
    label: str = ""


@dataclass
class ClasspathResult:
    strategy: str                      # boot_fat_jar | runnable_jar | copy_dependencies | classes_dir
    app_artifact: Optional[str]        # 프로젝트 루트 기준 상대, 모듈 접두 포함 (R-22)
    lib_dir: Optional[str]             # 프로젝트 루트 기준 상대, 모듈 접두 포함 (R-22)
    entries: tuple = ()                # Ant·Eclipse 순서 보존 항목, Maven·Gradle 은 ()
    checks: dict = field(default_factory=dict)


@dataclass
class BuildOptions:
    """build_cli(Task 14)가 argparse → 이 객체로 바꾼다. 필드 이름 = FLAG_TO_FIELD 값 + run_id·dialect(R-28, 실행기가 채움)."""
    build: Optional[str] = None
    module: Optional[str] = None
    maven_profiles: tuple = ()
    ant_file: Optional[str] = None
    ant_target: Optional[str] = None
    ant_properties: tuple = ()
    eclipse_workspace: Optional[str] = None
    eclipse_vars: dict = field(default_factory=dict)
    eclipse_userlibs: dict = field(default_factory=dict)
    test_root: Optional[str] = None
    test_lib_dir: Optional[str] = None
    java_release: Optional[int] = None
    boot_major: Optional[int] = None
    build_java_home: Optional[str] = None
    tool_java_home: Optional[str] = None
    run_id: Optional[str] = None
    dialect: str = "mysql"


class BuildUnsupported(Exception):
    """str(exc) 는 build_unsupported: 전문 (reasons.BUILD_UNSUPPORTED_MESSAGES 중 하나)."""


class BuildFailed(Exception):
    """str(exc) 는 build_failed: 전문 + 출력 꼬리."""


def evidence(score: int, reasons) -> "Evidence":
    """런타임 어댑터 Evidence 재사용 (지연 import — P-6)."""
    from common_lib.runtime_adapters.base import Evidence
    return Evidence(score, tuple(reasons))


def has_legacy_build_marker(directory) -> bool:
    """Ant 빌드 파일 또는 Eclipse .classpath 가 있는 디렉터리인가 — legacy-ant·legacy-eclipse 프로젝트 루트 표지.
    (plan-tests `_src_java_root` 의 `src` 조상 판정이 쓴다 — 이 리터럴은 build lint 대상 밖인 여기에만 둔다.)"""
    base = Path(directory)
    return (base / "build.xml").is_file() or (base / ".classpath").is_file()


def build_jdk_env(opts) -> Optional[dict]:
    """--build-java-home(또는 BBTG_BUILD_JAVA_HOME)가 있으면 그 JDK 의 JAVA_HOME·PATH env (toolchain.jdk_env), 없으면 None(상속 그대로, spec §6.4).
    Maven·Gradle package()·classpath 재빌드 runner 에 쓴다 (final-fix I-2, Ant 와 같은 규칙). javac 를 띄우지 않는다."""
    from common_lib import toolchain                                   # 지연 import (toolchain → run_resources)
    home = getattr(opts, "build_java_home", None) or os.environ.get(toolchain.ENV_BUILD) or None
    return toolchain.jdk_env(toolchain.Jdk(home, 0)) if home else None


def module_prefix(module: Module) -> str:
    """R-22: 프로젝트 루트 기준 상대 경로의 모듈 접두 ("." 이면 "")."""
    return "" if module.path in (".", "") else module.path.rstrip("/") + "/"


def as_unsupported(exc: LayoutError) -> BuildUnsupported:
    return BuildUnsupported(str(exc))


class BuildAdapter(abc.ABC):
    """빌드 어댑터 계약 (spec §3.1). 실행기·prepare-test-env 는 이 메서드만 부른다."""
    id = ""

    @abc.abstractmethod
    def detect(self, root: Path, opts: Optional[BuildOptions] = None) -> Optional["Evidence"]:
        """이 빌드라는 근거 (없으면 None). opts 는 --ant-file 등 탐지에 영향을 주는 옵션 (R-24)."""

    @abc.abstractmethod
    def legacy_argv(self, packaging: str) -> list:
        """R-20: coverage_tools.package_command 호환용 고정 argv (파일 시스템을 보지 않는다)."""

    @abc.abstractmethod
    def layout(self, root: Path, opts: BuildOptions) -> Layout:
        """모듈·소스 루트 (spec §5). 확정 불가면 BuildUnsupported."""

    @abc.abstractmethod
    def java_release(self, root: Path, module: Module, opts: BuildOptions) -> Optional[int]:
        """선언된 Java 수준 (spec §6.1)."""

    @abc.abstractmethod
    def package(self, root: Path, module: Module, packaging: str, opts: BuildOptions) -> BuildStep:
        """packaging ∈ PACKAGINGS (R-23)."""

    @abc.abstractmethod
    def runtime_classpath(self, root: Path, module: Module, opts: BuildOptions, resolve: bool, runner=None) -> ClasspathResult:
        """비 Boot classpath (spec §3.2·§3.3). resolve=False 는 빌드 전 정적 예측."""

    @abc.abstractmethod
    def test_step(self, root: Path, module: Module, test_classes: str, invocation: dict, sys_props: list, env: dict,
                  opts: BuildOptions) -> BuildStep:
        """resolve_test_invocation 계약 + 대상 클래스 → 테스트 실행 단계. 비밀은 env 로만."""

    @abc.abstractmethod
    def test_reports_dir(self, root: Path, module: Module, run_id: str, task: Optional[str] = None) -> Path:
        """테스트 결과 XML 디렉터리. task = 테스트 태스크 이름(Gradle --test-task 사용자 태스크의 build/test-results/<task>, 나머지는 무시)."""

    @abc.abstractmethod
    def class_output_dirs(self, root: Path, module: Module) -> list:
        """JaCoCo classfiles (빌드 뒤)."""

    @abc.abstractmethod
    def coverage_report_dir(self, root: Path, module: Module) -> Path:
        """커버리지 리포트 디렉터리."""

    @abc.abstractmethod
    def dependencies(self, root: Path, module: Module) -> dict:
        """artifactId → version ("" 이면 버전 미상) — 런타임 어댑터 증거 (spec §6.2a)."""


def run_build_step(step: BuildStep) -> None:
    """argv → coverage_tools.run_step(실패 시 EXIT_TESTS), call → call()."""
    if step.call is not None:
        step.call()
        return
    from common_lib.coverage_tools import run_step
    from common_lib.secret_argv import run_env
    run_step(step.argv, step.cwd, step.label or " ".join(str(a) for a in (step.argv or [])[:3]),
             env=run_env(step.argv, {**os.environ, **(step.env or {})}))


CLASSPATH_LIST = "classpath.txt"


def ordered_names(entries) -> tuple:
    """spec §4.6 순서 보존 이름 — 같은 경로는 첫 번째만, 남은 항목의 0부터 3자리 순번: `lib/NNN-<basename>`(jar·파일)
    또는 `lib/NNN-<dirname>`(디렉터리). 복사하지 않는다(정적 예측과 ordered_lib 가 같은 이름을 쓴다)."""
    seen, out = set(), []
    for entry in entries:
        key = os.path.normpath(str(entry))
        if key in seen:
            continue
        seen.add(key)
        out.append("lib/%03d-%s" % (len(out), Path(key).name))
    return tuple(out)


def ordered_lib(entries, dest) -> tuple:
    """Ant·Eclipse 공용 (spec §4.6): entries(선언 순서 경로)를 dest(`<module>/.bbtg/build/lib`)에 `NNN-<basename>`(jar) /
    `NNN-<dirname>/`(디렉터리 통째 복사)로 두고 `classpath.txt`(한 줄에 하나, 반환값과 같은 `lib/NNN-…` 순서)를 쓴다.
    dest 는 매번 비우고 다시 만든다(이전 실행의 남은 jar 가 classpath 에 섞이지 않게). 반환 = ordered_names(entries)."""
    import shutil
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    seen, uniq = set(), []
    for entry in entries:
        key = os.path.normpath(str(entry))
        if key not in seen:
            seen.add(key)
            uniq.append(Path(key))
    names = ordered_names(uniq)
    for src, name in zip(uniq, names):
        target = dest / name.split("/", 1)[1]
        if src.is_dir():
            shutil.copytree(src, target, symlinks=True)        # 심볼릭 링크는 링크로 (자기 참조 루프 재귀 방지)
        else:
            shutil.copy2(src, target)
    (dest / CLASSPATH_LIST).write_text("".join(n + "\n" for n in names), encoding="utf-8")
    return names


def app_artifact_path(root, cp: ClasspathResult) -> Optional[Path]:
    return Path(root) / cp.app_artifact if cp.app_artifact else None
