# -*- coding: utf-8 -*-
"""`build_unsupported:` 닫힌 문구 목록 (4d spec §3~§4, §11). common_lib 의 다른 모듈을 import 하지 않는다(P-6 d).

새 문구는 spec 에 먼저 적고 여기에 더한다 — selftest 가 이 목록을 대조한다. 사유 생성은 `reason(template, *args)` 만 쓴다.
"""
from __future__ import annotations

NO_BUILD_FILE = "build_unsupported: no build file"
BOOT_REQUIRES_MAVEN_OR_GRADLE = "build_unsupported: boot app requires maven or gradle (%s)"
GRADLE_NOT_FOUND = "build_unsupported: gradle not found"
GRADLE_JAR_AMBIGUOUS = "build_unsupported: gradle jar ambiguous"
MAVEN_PROPERTY_UNRESOLVED = "build_unsupported: maven property unresolved: %s"
MAVEN_POM_UNREADABLE = "build_unsupported: maven pom unreadable: %s"     # Task 4 fix round 1 판정 — spec 정오표는 Task 24
GRADLE_SOURCESETS_DYNAMIC = "build_unsupported: gradle sourceSets dynamic"
ANT_PROPERTY_UNRESOLVED = "build_unsupported: ant property unresolved: %s"
ANT_TARGET_AMBIGUOUS = "build_unsupported: ant target ambiguous (candidates: %s; use --ant-target)"
ANT_NOT_FOUND = "build_unsupported: ant not found (install Apache Ant 1.10+ or set ANT_HOME)"
ANT_BUILD_UNREADABLE = "build_unsupported: ant build file unreadable: %s"   # Task 19 판정(MAVEN_POM_UNREADABLE 과 같은 꼴) — spec 정오표는 Task 24
ECLIPSE_MANAGED_BUILD_MISSING = "build_unsupported: eclipse project managed by m2e/buildship but build file missing"
ECLIPSE_PROJECT_REFERENCE = "build_unsupported: eclipse project reference %s (use --eclipse-workspace)"
ECLIPSE_LIB_MISSING = "build_unsupported: eclipse lib missing: %s"
ECLIPSE_CLASSPATH_VARIABLE = "build_unsupported: eclipse classpath variable %s"
ECLIPSE_USER_LIBRARY = "build_unsupported: eclipse user library %s"
ECLIPSE_CONTAINER = "build_unsupported: eclipse container %s"
ECLIPSE_CLASSPATH_UNREADABLE = "build_unsupported: eclipse classpath unreadable: %s"   # Task 20 판정(ANT_BUILD_UNREADABLE 과 같은 꼴) — spec 정오표는 Task 24
TOOL_JDK_TOO_OLD = "build_unsupported: tool JDK %d < required %d (use --tool-java-home)"
TOOL_JDK_JAVAC_NOT_FOUND = "build_unsupported: tool JDK javac not found (use --tool-java-home)"   # Task 16 (carry T5) — spec 정오표는 Task 24
TEST_LIBS_UNAVAILABLE = "build_unsupported: test libraries unavailable (mvn not found; use --test-lib-dir)"   # P-3: 자리표시자 없음
TEST_TASK_OPTION_UNSUPPORTED = "build_unsupported: %s build does not support --test-task/--test-cmd (ant/eclipse test task option)"
# interim — removed by Task 21: Ant(Task 19)·Eclipse(Task 20) 의 layout·package·classpath 는 구현됐다. 남은 경로는 Ant·Eclipse test_step 하나
# (junit_runner 가 없어 NotImplementedError("Task 21") → executor_build._interim 이 이 문구로 매핑, fail closed).
INTERIM_BUILD_NOT_IMPLEMENTED = "build_unsupported: %s build not implemented yet"                  # interim — removed by Task 21 (ant/eclipse test_step only)

BUILD_UNSUPPORTED_MESSAGES = (
    NO_BUILD_FILE,
    BOOT_REQUIRES_MAVEN_OR_GRADLE,
    GRADLE_NOT_FOUND,
    GRADLE_JAR_AMBIGUOUS,
    MAVEN_PROPERTY_UNRESOLVED,
    MAVEN_POM_UNREADABLE,
    GRADLE_SOURCESETS_DYNAMIC,
    ANT_PROPERTY_UNRESOLVED,
    ANT_TARGET_AMBIGUOUS,
    ANT_NOT_FOUND,
    ANT_BUILD_UNREADABLE,
    ECLIPSE_MANAGED_BUILD_MISSING,
    ECLIPSE_PROJECT_REFERENCE,
    ECLIPSE_LIB_MISSING,
    ECLIPSE_CLASSPATH_VARIABLE,
    ECLIPSE_USER_LIBRARY,
    ECLIPSE_CONTAINER,
    ECLIPSE_CLASSPATH_UNREADABLE,
    TOOL_JDK_TOO_OLD,
    TOOL_JDK_JAVAC_NOT_FOUND,
    TEST_LIBS_UNAVAILABLE,
    TEST_TASK_OPTION_UNSUPPORTED,
    INTERIM_BUILD_NOT_IMPLEMENTED,
)

WARNINGS = ("build_ambiguous", "gradle_settings_dynamic", "maven_parent_outside_repo", "boot_version_unknown",
            "entry_name_qualified", "unverified_runtime")


def reason(template: str, *args) -> str:
    """닫힌 목록의 템플릿만 받는다(목록 밖이면 AssertionError). args 가 있으면 % 치환."""
    if template not in BUILD_UNSUPPORTED_MESSAGES:
        raise AssertionError("build_unsupported template not in closed list: %r" % (template,))
    return template % args if args else template
