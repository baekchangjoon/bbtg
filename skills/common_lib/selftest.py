#!/usr/bin/env python3
"""common_lib 단위 셀프테스트 (S6/C11: Gradle Java 버전 탐지 공용화).

실행: python3 skills/common_lib/selftest.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from common_lib.build_meta import detect_gradle_java_version  # noqa: E402

_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


# S6: toolchain 선언 (Groovy/Kotlin DSL 공통) — 기존에는 unknown이었다
check("Kotlin DSL toolchain",
      detect_gradle_java_version(
          'java {\n    toolchain {\n        languageVersion = JavaLanguageVersion.of(23)\n    }\n}'),
      "23")
check("Groovy DSL toolchain",
      detect_gradle_java_version(
          "java { toolchain { languageVersion = JavaLanguageVersion.of(21) } }"), "21")
check("jvmToolchain(17)", detect_gradle_java_version("kotlin { jvmToolchain(17) }"), "17")
check("options.release.set(20)",
      detect_gradle_java_version("tasks.withType<JavaCompile> { options.release.set(20) }"), "20")
check("JavaVersion.VERSION_17",
      detect_gradle_java_version("sourceCompatibility = JavaVersion.VERSION_17"), "17")
check("JavaVersion.VERSION_1_8 → 1.8",
      detect_gradle_java_version("sourceCompatibility = JavaVersion.VERSION_1_8"), "1.8")
check("Groovy sourceCompatibility 문자열",
      detect_gradle_java_version("sourceCompatibility = '11'"), "11")
check("JavaVersion.toVersion(17)",
      detect_gradle_java_version("sourceCompatibility = JavaVersion.toVersion(17)"), "17")
check("탐지 실패 시 unknown", detect_gradle_java_version("plugins { id 'java' }"), "unknown")
check("빈 입력 방어", detect_gradle_java_version(""), "unknown")
check("None 방어", detect_gradle_java_version(None), "unknown")

# toolchain이 sourceCompatibility보다 우선한다 (둘 다 있는 경우)
check("toolchain 우선순위",
      detect_gradle_java_version(
          "sourceCompatibility = '8'\njava { toolchain { "
          "languageVersion = JavaLanguageVersion.of(21) } }"),
      "21")


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\ncommon_lib selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
