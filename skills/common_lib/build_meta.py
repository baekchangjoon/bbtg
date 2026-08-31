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


# ---------------------------------------------------------------------------
# 프로젝트 버전 탐지 — 실제 빌드 산출물 파일명 계산용
#
# Maven은 <finalName> 미지정 시 기본 finalName이 `${artifactId}-${version}`이고,
# Gradle(bootJar 포함)도 기본 jar 이름이 `{name}-{version}.jar`다. 따라서 실제
# JAR/WAR 파일명을 알려면 프로젝트 버전이 필요하다.
# ---------------------------------------------------------------------------

# 프로젝트 레벨 <version>을 찾을 때 제거해야 하는 중첩 블록
# (dependencies/build 등의 <version>은 프로젝트 버전이 아니다)
_MAVEN_NESTED_BLOCKS = (
    "parent", "dependencies", "dependencyManagement", "build",
    "profiles", "reporting", "properties",
)


def detect_maven_project_version(pom_content: str) -> str:
    """pom.xml 내용에서 프로젝트 버전을 탐지한다 (주석 제거된 내용 기준).

    자체 <version>이 없으면 Maven 상속 규칙대로 <parent>의 <version>을 반환한다.
    탐지 실패 시 ""(빈 문자열). `${...}` 프로퍼티는 호출자가 해석한다.
    """
    if not pom_content:
        return ""
    parent_m = re.search(
        r"<parent>.*?<version>\s*([^<]+?)\s*</version>.*?</parent>",
        pom_content, re.DOTALL)
    parent_version = parent_m.group(1) if parent_m else ""
    stripped = pom_content
    for block in _MAVEN_NESTED_BLOCKS:
        stripped = re.sub(rf"<{block}>.*?</{block}>", "", stripped, flags=re.DOTALL)
    own_m = re.search(r"<version>\s*([^<]+?)\s*</version>", stripped)
    if own_m:
        return own_m.group(1)
    return parent_version


def detect_gradle_project_version(build_content: str) -> str:
    """Gradle 빌드 스크립트에서 프로젝트 버전을 탐지한다 (Groovy/Kotlin DSL).

    `version = '1.0.0-SNAPSHOT'` 형태만 인정한다 — 플러그인 선언의
    `id '...' version '3.2.5'`(= 없음)와는 구분된다. 실패 시 "".
    """
    if not build_content:
        return ""
    m = re.search(r"(?m)^\s*version\s*=\s*['\"]([^'\"]+)['\"]", build_content)
    return m.group(1) if m else ""
