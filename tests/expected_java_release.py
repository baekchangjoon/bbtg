# -*- coding: utf-8 -*-
"""fixture 별 기대 Java 수준·런타임 이미지 표 (4d spec §6.1 "기존 fixture 회귀 위험", Ruling R-10 → 계획 Task 2).

값 = (java_release, runtime_image) 또는 None(Java 수준 선언이 없음 → `java_level_unknown:` 기대).
`tests/run_tests.py` 의 `expected_java_release(<key>)` 케이스와 `source_layout` selftest(Task 3 `REQ-600a: expected_java_release table …`)가 읽는다.

- 골든 11종(`tests/forms_golden.py FIXTURES`)과 `springboot-jpa`(Gradle `sourceCompatibility = '17'`)는 17, `spring-mybatis`(`java.version 11`)는 11.
- `forms-static/*` 22개 앱은 어느 빌드 파일에도 Java 수준 선언이 없다(2026-11-14 실측: `java.version`·`maven.compiler.*`·`<release>` 0건) → None.
  Boot 부모(3.2.5)의 기본 `java.version` 은 저장소 밖이라 정적 판정에 쓰지 않는다(§6.1 "저장소 안 부모에서 상속").
- `java-cron-main/*` 7개 앱은 `maven.compiler.release 17`.
- `variants/*` 10개는 `tests/variants/<name>/variant.json` 의 `java_release`·`runtime_image` 와 같다(아래 `_variants()` 가 읽어 대조한다).
"""
from __future__ import annotations

import json
from pathlib import Path

_TESTS = Path(__file__).resolve().parent
J17 = (17, "eclipse-temurin:17-jre")
J11 = (11, "eclipse-temurin:11-jre")
J8 = (8, "eclipse-temurin:8-jre")
J21 = (21, "eclipse-temurin:21-jre")

GOLDEN = ("springboot-batch", "springboot-scheduled", "springboot-listener", "springboot-dbjob", "spring-batch-plain", "springboot-resident",
          "spring-quartz-plain", "java-quartz", "springboot-executor", "java-executor", "forms-mixed")
FORMS_STATIC_APPS = ("executor-https-hardcoded", "executor-lambda-register", "executor-no-debug", "executor-no-signal", "executor-spring-runtime",
                     "fs-config", "hardcoded-jdbc", "job-operator", "overlap-loops", "plain-java", "postconstruct-inline", "quartz-ambiguous",
                     "quartz-clustered", "quartz-default-file", "quartz-dynamic-name", "quartz-local-override", "quartz-prefix", "read-only-loop",
                     "ready-ready-unordered", "remote-config", "runner-inline", "runtime-conflict")
JCM_APPS = ("cron-expression", "cron-unsupported", "cron-utils", "cron4j", "hand-rolled", "hand-rolled-config", "one-shot")
VARIANTS = {
    "springboot2-batch": J8, "springboot2-scheduled": J8, "spring5-batch-plain": J11, "spring5-quartz-plain": J11,
    "gradle-batch-plain": J17, "gradle-java-executor": J21, "multimodule": J11, "multimodule-gradle": J11,
    "legacy-ant": J8, "legacy-eclipse": J8,
}

EXPECTED = {
    **{name: J17 for name in GOLDEN},
    "springboot-jpa": J17,
    "spring-mybatis": J11,
    **{"forms-static/" + app: None for app in FORMS_STATIC_APPS},
    **{"java-cron-main/" + app: J17 for app in JCM_APPS},
    **{"variants/" + name: v for name, v in VARIANTS.items()},
}


def variant_json_mismatches() -> list:
    """`variants/*` 행이 variant.json 의 java_release·runtime_image 와 다르면 그 목록 (빈 목록이면 일치)."""
    errs = []
    for name, want in VARIANTS.items():
        data = json.loads((_TESTS / "variants" / name / "variant.json").read_text(encoding="utf-8"))
        got = (data.get("java_release"), data.get("runtime_image"))
        if got != want:
            errs.append("%s: table %s != variant.json %s" % (name, want, got))
    return errs


if __name__ == "__main__":
    import sys
    bad = variant_json_mismatches()
    print("expected_java_release: %d rows, variant.json mismatches %s" % (len(EXPECTED), bad or "none"))
    sys.exit(1 if bad else 0)
