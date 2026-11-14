# -*- coding: utf-8 -*-
"""Java 수준 해석·정규화 (4d spec §6, REQ-600a·b). 표준 라이브러리만 쓴다(common_lib 다른 모듈 import 금지 — 순환 방지).

  · parse_release: 빌드 파일 표기("1.8", "JavaSE-17", "VERSION_1_8" …) → 정수 release
  · lts / runtime_image: 지원 LTS(8·11·17·21)로 올림, 런타임 이미지 이름
  · level_reason / resolve_release: 판정 사유(java_level_unknown:/java_level_unsupported:)와 사용자 플래그 우선순위
  · javac_common_flags: bbtg 가 내는 모든 javac 호출의 공통 플래그 (정의는 여기 하나)
"""
from __future__ import annotations

import re
from typing import Optional

LTS = (8, 11, 17, 21)
MIN_TARGET_RELEASE = 8
MAX_TARGET_RELEASE = 21
MIN_TOOL_JAVAC = 17

_PREFIX_RX = re.compile(r"^(?:JavaVersion\.)?VERSION_|^(?:JavaSE|J2SE)-", re.I)
_LEGACY_RX = re.compile(r"1[._](\d+)(?:[._]\d+)*(?:-[A-Za-z0-9]+)?")
_MODERN_RX = re.compile(r"(\d+)(?:[._]\d+)*(?:-[A-Za-z0-9]+)?")


class JavaLevelError(ValueError):
    """메시지 = java_level_unknown: <module> | java_level_unsupported: <n> (<module>) (lts() 는 모듈 없이 `java_level_unsupported: <n>`)."""


def parse_release(text) -> Optional[int]:
    """"1.8"→8, "8"→8, "JavaSE-1.8"→8, "J2SE-1.5"→5, "VERSION_1_8"→8, "21-ea"→21. 해석 불가면 None."""
    if text is None or isinstance(text, bool):
        return None
    cleaned = str(text).strip().strip("'\"").strip()
    if not cleaned:
        return None
    cleaned = _PREFIX_RX.sub("", cleaned, count=1)
    match = _LEGACY_RX.fullmatch(cleaned)
    if match:
        return int(match.group(1))
    match = _MODERN_RX.fullmatch(cleaned)
    return int(match.group(1)) if match else None


def lts(n: int) -> int:
    """LTS 중 n 이상 최솟값. n < 8 또는 n > 21 이면 JavaLevelError(java_level_unsupported)."""
    if n < MIN_TARGET_RELEASE or n > MAX_TARGET_RELEASE:
        raise JavaLevelError("java_level_unsupported: %d" % n)
    return next(level for level in LTS if level >= n)


def runtime_image(n: int) -> str:
    return "eclipse-temurin:%d-jre" % lts(n)


def level_reason(n: Optional[int], module_path: str) -> Optional[str]:
    if n is None:
        return "java_level_unknown: %s" % module_path
    if n < MIN_TARGET_RELEASE or n > MAX_TARGET_RELEASE:
        return "java_level_unsupported: %d (%s)" % (n, module_path)
    return None


def resolve_release(detected: Optional[int], user_flag: Optional[int]) -> tuple:
    """(release, source) — 사용자 플래그가 있으면 우선(`user_flag`), 없으면 빌드 파일 값(`build`), 둘 다 없으면 (None, None)."""
    if user_flag is not None:
        return user_flag, "user_flag"
    if detected is not None:
        return detected, "build"
    return None, None


def javac_common_flags(tool_major: int, release: int) -> list:
    """도구 javac ≥ 21 이면 `-proc:full`, release < 11 이면 `-Xlint:-options` (순서 그대로)."""
    flags = []
    if tool_major >= 21:
        flags.append("-proc:full")
    if release < 11:
        flags.append("-Xlint:-options")
    return flags
