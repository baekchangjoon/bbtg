"""Boot·Spring 메이저 버전 판정 (4d spec §6.2) — 런타임 어댑터의 관문(gating) 입력.

버전은 점수가 아니라 관문이다: Boot2/Boot3, Spring5/Spring6 어댑터는 이 모듈이 정한 메이저가 자기 것이 아니면 `matches` 에서 None 을 낸다.
Python 3.9 호환. 다른 common_lib 모듈을 import 하지 않는다.
"""
from __future__ import annotations

import re
from typing import Optional

BOOT_VERSION_UNKNOWN = "boot_version_unknown"
SPRING_VERSION_REASON = "runtime_unknown: spring version"

_COMMENT = re.compile(r"<!--.*?-->", re.S)
_BOOT_DEP_KEYS = ("spring-boot-starter-parent", "spring-boot-dependencies", "spring-boot-gradle-plugin", "spring-boot-maven-plugin", "spring-boot-starter")
_MAJOR = re.compile(r"\s*(\d+)")


def _resolve(value: str, text: str, depth: int = 0) -> Optional[str]:
    """`${prop}` → `<properties>` 의 값(재귀 3단계). 못 찾으면 None."""
    value = (value or "").strip()
    m = re.fullmatch(r"\$\{([^}]+)\}", value)
    if not m:
        return value or None
    if depth > 3:
        return None
    prop = re.search(r"<%s>\s*([^<]+?)\s*</%s>" % (re.escape(m.group(1)), re.escape(m.group(1))), text)
    return _resolve(prop.group(1), text, depth + 1) if prop else None


def _major_of(value: Optional[str]) -> Optional[int]:
    m = _MAJOR.match(value or "")
    return int(m.group(1)) if m else None


def boot_major(build_text: str, dependencies: Optional[dict] = None, user_flag: Optional[int] = None) -> tuple:
    """Spring Boot 메이저 → (major | None, source). source ∈ {"user_flag","parent","bom","gradle_plugin","dependencies",None}.

    `--boot-major N`(user_flag)이 증거보다 앞선다. 증거는 부모 pom → BOM → Gradle 플러그인 → 의존 증거(dependencies) 순이다."""
    if user_flag is not None:
        return int(user_flag), "user_flag"
    text = _COMMENT.sub("", build_text or "")
    candidates = (
        ("parent", re.search(r"spring-boot-starter-parent</artifactId>\s*<version>([^<]+)", text)),
        ("bom", re.search(r"spring-boot-dependencies</artifactId>\s*<version>([^<]+)", text)),
        ("gradle_plugin", re.search(r"""['"]org\.springframework\.boot['"]\)?\s*version\s*['"]([^'"]+)['"]""", text)),
        ("gradle_plugin", re.search(r"spring-boot-gradle-plugin:([\w.\-]+)", text)),
    )
    for source, m in candidates:
        if not m:
            continue
        major = _major_of(_resolve(m.group(1), text))
        if major is not None:
            return major, source
    for key in _BOOT_DEP_KEYS:
        major = _major_of((dependencies or {}).get(key))
        if major is not None:
            return major, "dependencies"
    return None, None


_SPRING_ARTIFACTS = ("spring-context", "spring-core", "spring-beans")
_JAR_RX = re.compile(r"^spring-(?:context|core|beans)-(\d+)\.[\w.\-]*\.jar$")


def spring_major(build_text: str, dependencies: Optional[dict] = None, jar_names=()) -> Optional[int]:
    """비 Boot Spring Framework 메이저. 의존 선언(spring-context·spring-core 버전) → `spring.version` 속성 → spring-framework-bom →
    classpath jar 이름(`spring-context-5.3.39.jar`). 판정할 수 없으면 None."""
    deps = dependencies or {}
    for key in _SPRING_ARTIFACTS + ("spring-framework-bom",):
        major = _major_of(deps.get(key))
        if major is not None:
            return major
    text = _COMMENT.sub("", build_text or "")
    for rx in (r"spring-context</artifactId>\s*<version>([^<]+)", r"spring-core</artifactId>\s*<version>([^<]+)",
               r"""org\.springframework:spring-(?:context|core):([\w.\-]+)""",
               r"<spring(?:-framework)?\.version>\s*([^<]+?)\s*</spring(?:-framework)?\.version>",
               r"spring-framework-bom</artifactId>\s*<version>([^<]+)", r"""org\.springframework:spring-framework-bom:([\w.\-]+)"""):
        m = re.search(rx, text)
        if m:
            major = _major_of(_resolve(m.group(1), text))
            if major is not None:
                return major
    for name in jar_names or ():
        m = _JAR_RX.match(str(name).replace("\\", "/").rsplit("/", 1)[-1])
        if m:
            return int(m.group(1))
    return None
