# -*- coding: utf-8 -*-
"""빌드 JDK / 도구 JDK 분리 (4d spec §4.4, REQ-600b).

  · 빌드 JDK: 대상 앱을 빌드하는 JDK (Ant·Eclipse 레거시는 JDK 8 가능)
  · 도구 JDK: bbtg 가 쓰는 javac(오버라이드·테스트 컴파일)·java — 17 이상이고 대상 release 이상이어야 한다
우선순위: 플래그 > 환경변수(BBTG_BUILD_JAVA_HOME / BBTG_TOOL_JAVA_HOME) > 호스트(JAVA_HOME 또는 PATH 의 javac).

import 방향(P-6): build_adapters 의 어댑터 모듈은 import 하지 않는다(`build_adapters.reasons` 만 허용). run_resources 는 지연 import.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from common_lib.build_adapters import reasons
from common_lib.java_level import MIN_TOOL_JAVAC, javac_common_flags  # noqa: F401 — javac_common_flags 재노출 (정의는 java_level.py)

ENV_BUILD = "BBTG_BUILD_JAVA_HOME"
ENV_TOOL = "BBTG_TOOL_JAVA_HOME"
TOOL_JDK_BUILDS = ("ant", "eclipse")           # 도구 JDK(javac ≥ 17)가 필요한 빌드 — junit_runner·Console Launcher·Eclipse 내부 컴파일 (spec §6.4)


@dataclass(frozen=True)
class Jdk:
    home: Optional[str]          # None = 호스트 PATH
    major: int


def _run_resources():
    from common_lib import run_resources
    return run_resources


def _make(home: Optional[str]) -> Jdk:
    resources = _run_resources()
    if home:
        javac_path = str(Path(home) / "bin" / "javac")
        return Jdk(home, resources.javac_major(javac_path) if Path(javac_path).exists() else 0)
    javac_path = resources.find_javac()
    return Jdk(None, resources.javac_major(javac_path) if javac_path else 0)


def _pick(flag, env_name, env) -> Jdk:
    source = os.environ if env is None else env
    return _make(flag or source.get(env_name) or None)


def build_jdk(flag: Optional[str] = None, env=None) -> Jdk:
    return _pick(flag, ENV_BUILD, env)


def tool_jdk(flag: Optional[str] = None, env=None) -> Jdk:
    return _pick(flag, ENV_TOOL, env)


def jdk_env(jdk: Jdk, base: Optional[dict] = None) -> dict:
    """home 이 있으면 JAVA_HOME=home, PATH=home/bin:<base PATH>. 없으면 base 사본. base 기본 = os.environ."""
    result = dict(os.environ if base is None else base)
    if jdk.home:
        result["JAVA_HOME"] = jdk.home
        old_path = result.get("PATH", "")
        result["PATH"] = str(Path(jdk.home) / "bin") + (os.pathsep + old_path if old_path else "")
    return result


def javac(jdk: Jdk) -> str:
    return str(Path(jdk.home) / "bin" / "javac") if jdk.home else _run_resources().find_javac()


def java(jdk: Jdk) -> str:
    if jdk.home:
        return str(Path(jdk.home) / "bin" / "java")
    import shutil
    home = os.environ.get("JAVA_HOME", "")
    if home and (Path(home) / "bin" / "java").exists():
        return str(Path(home) / "bin" / "java")
    return shutil.which("java") or ""


def tool_jdk_reason(tool: Jdk, java_release: int) -> Optional[str]:
    if tool.major == 0:                                   # 도구 홈에 javac 가 없다 — "tool JDK 0 < required" 대신 별도 사유 (Task 16 carry T5)
        return reasons.reason(reasons.TOOL_JDK_JAVAC_NOT_FOUND)
    need = max(MIN_TOOL_JAVAC, java_release)
    if tool.major < need:
        return reasons.reason(reasons.TOOL_JDK_TOO_OLD, tool.major, need)
    return None


def build_tool_reason(build: Optional[str], java_release: Optional[int], flag: Optional[str] = None, env=None) -> Optional[str]:
    """빌드가 TOOL_JDK_BUILDS 면 tool_jdk_reason(tool_jdk(flag), java_release or MIN_TOOL_JAVAC), 아니면 None.
    실행기(executor_build)·정적 판정(inspect-batch·prepare-test-env)이 같은 사유를 낸다 (Task 20, E2E-V7)."""
    if build not in TOOL_JDK_BUILDS:
        return None
    return tool_jdk_reason(tool_jdk(flag, env), java_release or MIN_TOOL_JAVAC)


def javac_argv(tool: Jdk, release: int, extra: list, encoding: str = "UTF-8") -> list:
    """javac 호출 argv. `-encoding` 은 정확히 한 번 — 호출자는 extra 에 넣지 않는다(P-18)."""
    return [javac(tool), "--release", str(release), "-encoding", encoding] + javac_common_flags(tool.major, release) + list(extra)
