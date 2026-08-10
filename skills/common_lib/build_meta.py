#!/usr/bin/env python3
"""build_meta: 빌드 스크립트에서 메타데이터를 읽는 공용 헬퍼.

inspect-stack과 prepare-test-env가 동일한 탐지 로직을 각자 복제하지 않도록 여기에 모은다.
표준 라이브러리만 사용하며 Python 3.9 호환이다.
"""
from __future__ import annotations

import re

# 탐지 순서: toolchain > release > sourceCompatibility/targetCompatibility.
# Groovy DSL과 Kotlin DSL을 모두 인식한다.
_GRADLE_JAVA_VERSION_PATTERNS = [
    # java { toolchain { languageVersion = JavaLanguageVersion.of(21) } }  (Groovy/Kotlin 공통)
    r"JavaLanguageVersion\.of\s*\(\s*['\"]?(\d+)['\"]?\s*\)",
    # Kotlin DSL: jvmToolchain(21)
    r"jvmToolchain\s*\(\s*['\"]?(\d+)['\"]?\s*\)",
    # options.release.set(21) / release = 21
    r"release\s*(?:\.set\s*\(|=)\s*['\"]?(\d+)['\"]?",
    # Kotlin DSL: sourceCompatibility = JavaVersion.VERSION_17
    r"(?:source|target)Compatibility\s*=\s*JavaVersion\.VERSION_(\d+(?:_\d+)?)",
    # Groovy DSL: sourceCompatibility = '17' / sourceCompatibility = 17
    r"(?:source|target)Compatibility\s*=\s*['\"]?([0-9.]+)['\"]?",
    # Kotlin DSL: sourceCompatibility = JavaVersion.toVersion(17)
    r"JavaVersion\.toVersion\s*\(\s*['\"]?([0-9.]+)['\"]?\s*\)",
]


def detect_gradle_java_version(build_content: str) -> str:
    """Gradle 빌드 스크립트에서 Java 버전을 탐지한다 (Groovy DSL + Kotlin DSL).

    `sourceCompatibility`만 보면 최근 Spring 프로젝트의 표준인 toolchain 선언
    (`java { toolchain { languageVersion = JavaLanguageVersion.of(23) } }`)을 놓친다.

    Returns: "23", "17", "1.8" 등. 탐지 실패 시 "unknown".
    """
    if not build_content:
        return "unknown"
    for pat in _GRADLE_JAVA_VERSION_PATTERNS:
        m = re.search(pat, build_content)
        if m:
            # VERSION_1_8 → 1.8
            return m.group(1).replace("_", ".")
    return "unknown"
