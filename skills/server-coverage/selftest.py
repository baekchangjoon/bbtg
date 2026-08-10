#!/usr/bin/env python3
"""server-coverage 단위 셀프테스트 (S2/S3/C9/C10).

실행: python3 skills/server-coverage/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("sc_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["sc_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


sc = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


JACOCO = "-javaagent:/jacoco/jacocoagent.jar=destfile=/o.exec"

# --- S2: 기존 JAVA_TOOL_OPTIONS 보존 + append ---
check("S2 OTEL agent 보존",
      sc.merge_java_tool_options(
          {"JAVA_TOOL_OPTIONS": "-javaagent:/otel/oa.jar -Dotel.service.name=app"}, JACOCO),
      "-javaagent:/otel/oa.jar -Dotel.service.name=app " + JACOCO)

check("S2 빈 환경에서는 agent만",
      sc.merge_java_tool_options({}, JACOCO), JACOCO)

check("S2 기존 jacoco agent만 제거(중복 방지)",
      sc.merge_java_tool_options(
          {"JAVA_TOOL_OPTIONS": "-javaagent:/otel/oa.jar "
                                "-javaagent:/x/jacocoagent.jar=destfile=/old.exec"}, JACOCO),
      "-javaagent:/otel/oa.jar " + JACOCO)

# C10: 케이싱이 달라도 기존 jacoco agent를 제거해야 한다
check("C10 대문자 JaCoCo 경로도 제거",
      sc.merge_java_tool_options(
          {"JAVA_TOOL_OPTIONS": "-javaagent:/opt/JaCoCo/JacocoAgent.jar=destfile=/old.exec"},
          JACOCO),
      JACOCO)

# --- S3: Gradle 버전별 재실행 플래그 ---
def _gradle_dir(version):
    d = Path(tempfile.mkdtemp())
    (d / "gradle" / "wrapper").mkdir(parents=True)
    (d / "gradle" / "wrapper" / "gradle-wrapper.properties").write_text(
        "distributionUrl=https\\://services.gradle.org/distributions/"
        "gradle-%s-bin.zip\n" % version)
    return d


for version, expected in [("9.0.0", "--rerun-tasks"), ("8.7", "--rerun"),
                          ("7.6.4", "--rerun"), ("7.5", "--rerun-tasks"),
                          ("6.9", "--rerun-tasks")]:
    check(f"S3 gradle {version}", sc.gradle_rerun_flag(_gradle_dir(version)), expected)

# --- C9: compose가 JAVA_TOOL_OPTIONS를 직접 선언하면 경고 ---
def _compose(text):
    d = Path(tempfile.mkdtemp())
    f = d / "docker-compose.yml"
    f.write_text(text, encoding="utf-8")
    return f


hardcoded = _compose(
    "services:\n  app:\n    environment:\n"
    "      JAVA_TOOL_OPTIONS: -javaagent:/jacoco/jacocoagent.jar=destfile=/o.exec\n")
check("C9 직접 선언 → 경고 1건", len(sc.check_compose_java_tool_options(hardcoded)), 1)

interpolated = _compose(
    "services:\n  app:\n    environment:\n"
    "      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n")
check("C9 보간 형태 → 경고 없음", sc.check_compose_java_tool_options(interpolated), [])

absent = _compose("services:\n  app:\n    image: demo\n")
check("C9 미선언 → 경고 없음", sc.check_compose_java_tool_options(absent), [])


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nserver-coverage selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
