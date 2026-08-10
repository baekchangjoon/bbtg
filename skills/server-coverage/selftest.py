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


# ---------------------------------------------------------------------------
# D4: 테스트 태스크 결정 — "공허한 green" 방지
#
# petclinic 실측 재현: gradlew가 있으므로 detect_build_system()은 gradle을 고르지만,
# gradle의 `test` 태스크는 excludeTags 'blackbox'라 대상 IT를 0건 선택하고 green이 된다.
# ---------------------------------------------------------------------------
import json as _json  # noqa: E402


def _petclinic_like_project() -> Path:
    """gradlew + pom.xml 둘 다 있고, test는 blackbox를 제외하는 프로젝트."""
    d = Path(tempfile.mkdtemp())
    (d / "gradlew").write_text("#!/bin/sh\n", encoding="utf-8")
    (d / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
    (d / "pom.xml").write_text("<project/>", encoding="utf-8")
    scan = {
        "build": {
            "system": "gradle+maven",
            "tasks": [
                {"name": "blackboxTest", "kind": "gradle-test",
                 "include_tags": ["blackbox"], "exclude_tags": [],
                 "id": "gradle:blackboxTest"},
                {"name": "test", "kind": "gradle-test",
                 "include_tags": [], "exclude_tags": ["blackbox"], "id": "gradle:test"},
                {"name": "test@blackbox", "kind": "surefire", "profile": "blackbox",
                 "include_tags": ["blackbox"], "exclude_tags": [],
                 "id": "maven:test@blackbox"},
            ],
        },
        "conventions": {
            "blackbox": {
                "task": "blackboxTest",
                "task_id": "gradle:blackboxTest",
                "equivalent_tasks": ["maven:test@blackbox"],
                "required_tags": ["blackbox"],
            }
        },
        "test_classes": [{
            "name": "OwnerApiBlackBoxIT",
            "fqn": "com.example.api.OwnerApiBlackBoxIT",
            "selected_by": ["gradle:blackboxTest", "maven:test@blackbox"],
            "not_selected_by": ["gradle:test", "maven:test"],
            "selection_reasons": {"gradle:test": "excludeTags ['blackbox'] 에 해당"},
        }],
    }
    art = d / ".bbtg/artifacts/test-assets"
    art.mkdir(parents=True)
    (art / "scan.json").write_text(_json.dumps(scan), encoding="utf-8")
    return d


pc = _petclinic_like_project()
pc_scan = sc.load_test_assets_scan(pc)
check("D4 scan.json 로드", bool(pc_scan), True)
check("D4 빌드 시스템 감지는 여전히 gradle", sc.detect_build_system(pc), "gradle")
check("D4 gradle/maven 둘 다 가용", sc.available_build_systems(pc), ["gradle", "maven"])

inv = sc.resolve_test_invocation(pc, "OwnerApiBlackBoxIT", pc_scan)
check("D4 scan의 blackbox 태스크를 고른다", inv["task_id"], "gradle:blackboxTest")
check("D4 태스크명", inv["task"], "blackboxTest")
check("D4 에러 없음", inv["errors"], [])
check("D4 gradle 커맨드에 blackboxTest 포함",
      sc.build_test_command(pc, inv, "OwnerApiBlackBoxIT", ["-Dx=1"])[1], "blackboxTest")

# scan이 없으면 기본 test 태스크로 폴백하되 반드시 경고한다
inv_nos = sc.resolve_test_invocation(pc, "OwnerApiBlackBoxIT", {})
check("D4 scan 없으면 기본 test 폴백", inv_nos["task_id"], "gradle:test")
check("D4 폴백 시 경고 1건", len(inv_nos["warnings"]), 1)

# 사용자가 0건 선택되는 태스크를 명시하면 하드 에러로 잡는다
inv_bad = sc.resolve_test_invocation(pc, "OwnerApiBlackBoxIT", pc_scan,
                                     test_task="gradle:test")
check("D4 0건 선택 태스크는 errors로 차단", len(inv_bad["errors"]), 1)
check("D4 차단 사유에 excludeTags 근거 포함",
      "excludeTags" in inv_bad["errors"][0], True)

# --test-task: system 접두어 / maven 프로파일 형식
check("D4 task-id 파싱 gradle", sc.parse_task_id("gradle:blackboxTest"),
      ("gradle", "blackboxTest", ""))
check("D4 task-id 파싱 maven 프로파일", sc.parse_task_id("maven:test@blackbox"),
      ("maven", "test", "blackbox"))
check("D4 task-id 파싱 접두어 없음", sc.parse_task_id("blackboxTest"),
      ("", "blackboxTest", ""))

inv_mvn = sc.resolve_test_invocation(pc, "OwnerApiBlackBoxIT", pc_scan,
                                     test_task="maven:test@blackbox")
check("D4 maven 프로파일 커맨드",
      sc.build_test_command(pc, inv_mvn, "OwnerApiBlackBoxIT", []),
      ["mvn", "test", "-pl", ".", "-Pblackbox", "-Dtest=OwnerApiBlackBoxIT"])

# --test-cmd: {tests} 치환 + 시스템 프로퍼티 자동 추가
inv_raw = sc.resolve_test_invocation(pc, "OwnerApiBlackBoxIT", pc_scan,
                                     test_cmd="./gradlew blackboxTest --tests {tests}")
check("D4 raw 모드", inv_raw["mode"], "raw")
check("D4 raw 커맨드 치환 + sysprop 추가",
      sc.build_test_command(pc, inv_raw, "OwnerApiBlackBoxIT", ["-Dtest.server.url=u"]),
      ["bash", "-c", "./gradlew blackboxTest --tests OwnerApiBlackBoxIT -Dtest.server.url=u"])

# Gradle 결과 디렉토리는 태스크명을 따른다 (예전엔 'test'로 하드코딩되어 있었다)
check("D4 gradle 결과 디렉토리는 태스크명",
      sc.gradle_test_results_dir(pc, "blackboxTest").name, "blackboxTest")

# 실행 건수 파싱: 0건과 '알 수 없음'을 구분한다
check("D4 maven 요약 파싱",
      sc.parse_test_counts("Tests run: 23, Failures: 0, Errors: 0, Skipped: 0",
                           pc, {"system": "gradle", "task": "blackboxTest"}),
      (23, 0, 0, 0))
check("D4 'No tests to run'은 0건",
      sc.parse_test_counts("No tests to run.", pc,
                           {"system": "maven", "task": "test"}), (0, 0, 0, 0))
check("D4 파싱 불가는 None(0건과 구분)",
      sc.parse_test_counts("something else", pc,
                           {"system": "maven", "task": "test"})[0], None)
check("D4 gradle NO-SOURCE는 0건",
      sc.parse_test_counts("> Task :test NO-SOURCE", pc,
                           {"system": "gradle", "task": "test"}), (0, 0, 0, 0))

# XML 집계
_res_dir = pc / "build" / "test-results" / "blackboxTest"
_res_dir.mkdir(parents=True)
(_res_dir / "TEST-a.xml").write_text(
    '<testsuite tests="8" failures="1" errors="0" skipped="0"/>', encoding="utf-8")
check("D4 gradle XML 집계", sc._parse_gradle_test_results(_res_dir), (8, 1, 0, 0))
_empty_dir = pc / "build" / "test-results" / "emptyTask"
_empty_dir.mkdir(parents=True)
check("D4 XML이 없으면 판단 불가(None)",
      sc._parse_gradle_test_results(_empty_dir)[0], None)

# --- D7: 브로커 접속 정보가 테스트 시스템 프로퍼티로 전달된다 ---
props = sc.build_sys_props("http://localhost:8080", "", "", "", "",
                           {"test.kafka.bootstrap": "localhost:9092",
                            "test.broker.url": ""})
check("D7 kafka bootstrap 프로퍼티 전달",
      "-Dtest.kafka.bootstrap=localhost:9092" in props, True)
check("D7 빈 값은 전달하지 않음",
      any(p.startswith("-Dtest.broker.url") for p in props), False)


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
