# -*- coding: utf-8 -*-
"""기대 red 매니페스트 (4d Ruling R-19, 계획 부록 B) — 아직 기능이 없어 실패가 정상인 하네스 케이스와 E2E 라벨의 정본.

`EXPECTED_RED = {case_id_or_label: owner_task}`.
- `tests/run_tests.py`: 실패한 케이스 id 가 여기 있으면 `⚠️ XFAIL <id> (owner Task n)` 로 찍고 total 에서 뺀다.
  여기 있는 id 가 통과하면 `❌ <id>: unexpected pass — remove from tests/expected_red.py` 로 실패한다.
- 다섯 E2E 하네스·variants 하네스의 `log()`: 라벨 `"<case>: <msg>"` 가 여기 있으면 FAIL 을 `XFAIL` 로 바꾼다(통과하면 unexpected pass 실패).
  variants 하네스는 케이스 id(`E2E-V1` …) 자체도 키로 쓴다 — 그 케이스의 단언 줄 중 하나라도 실패하면 케이스가 XFAIL 이다.
- 소유 task 는 자기 항목을 지운 뒤 green 을 보인다. Task 23 끝에 run_tests 항목 0, Task 24 끝에 `EXPECTED_RED == {}`.
- 소유 번호는 "그 케이스가 초록이 되는 데 필요한 마지막 task"다(부록 B 의 여러 소유자 중 가장 늦은 것). 더 이른 task 가 초록으로
  만들면 unexpected pass 실패가 그 task 에서 항목 삭제를 강제한다.
- 개수 의존 라벨(HARNESS_RATIO "161/161")은 run_tests 통과 수가 바뀌는 Task 23 이 지운다(P-19: Task 3~22 는 기존 하네스를 `--case` 로만 돌린다).
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import expected_counts as _C  # noqa: E402
import expected_java_release as _J  # noqa: E402

# ── run_tests: variants/<name> 정적 케이스 (Task 2 등록) ──
_INSPECT_OWNER = {   # 단일 모듈은 엔트리 `module == "."`(Task 15)까지 본다; multimodule 18, Ant 19, Eclipse 20
    # Task 15 완료(2026-11-15): owner-15 6종 + multimodule(Maven, 모듈 단위 탐지) + legacy-ant(임시 "src" 레이아웃 폴백 — Task 19 가 실제 모델로 바꾼 뒤에도 green 유지) green → 제외.
    # Task 18(2026-11-15): multimodule-gradle — source_layout._gradle_packaging 이 루트 subprojects{} java 적용·자체 리터럴 sourceSets 를 jar 로 보아 green → 제외.
    # Task 20(2026-11-15): EclipseAdapter.layout + interim 제거로 레이아웃·runtime(spring5)·사유 green, fix round 1(Ruling: F9 runtimes 에
    # spring 추가 — one_shot 만)으로 OneShotMain F9 가 나와 forms [F2, F9] green → legacy-eclipse 제외
    # Task 15 fix round 1: Ant 임시 사유(build_unsupported: ant build not implemented yet)가 생성 판정을 막는다 — 처음 green 은 잘못된 이유(폴백)였다 → 19
    # Task 19(2026-11-15): AntAdapter.layout(실제 build 파일 모델, 폴백 아님) + interim 사유 제거로 legacy-ant green → 제외
}
_PREPARE_OWNER = {   # Gradle 비 Boot classpath(17), 멀티 모듈 Gradle(18), Ant(19), Eclipse(20)
    # Task 14 완료(2026-11-15): springboot2-batch·springboot2-scheduled·spring5-batch-plain·spring5-quartz-plain green → 제외
    # Task 15(2026-11-15): forms.SUPPORTED_BUILDS 에 gradle 이 들어가 정적 예측(build/bbtg-lib·build/libs/<name>.jar)이 green → gradle-* 2종 제외
    # (실제 classpath 확정 — init script bbtgCopyRuntimeLibs — 은 Task 17 selftest 가 본다)
    # Task 19(2026-11-15): Ant 정적 classpath 예측(.bbtg/build/lib, build/legacy-ant.jar)·java_release 8 green → legacy-ant 제외
    # Task 20(2026-11-15): Eclipse 정적 classpath(classes_dir, .bbtg/build/classes, .bbtg/build/lib)·java_release 8 green → legacy-eclipse 제외
}
RUN_TESTS_RED = {
    **{"inspect-batch(variants/%s)" % n: o for n, o in _INSPECT_OWNER.items()},
    # Task 20(2026-11-15): "inspect-batch(variants/legacy-eclipse var)" green(레이아웃 사유가 나도 src 에서 탐지해 eclipse classpath variable MYLIB 를 단다) → 제외
    **{"prepare-test-env(variants/%s)" % n: o for n, o in _PREPARE_OWNER.items()},
    # Task 14(--module·R-11)이 Maven multimodule 세 케이스를, Task 15 가 Gradle --module 두 케이스를, Task 18 이 Gradle 모듈 없는 판정
    # (_gradle_packaging 결함 수정 → exit 2 + 후보 batch-app, cron-app)을 green 으로 만들었다 → 제외
    # Task 15: derive-test-data(variants/multimodule) 는 inspect --module 이 batch-map 을 만들면서 green(체크가 출력의 "settleJob" 만 본다) → 제외
    # Task 22(2026-11-15): plan-tests(variants/multimodule)·scan-test-assets(variants/legacy-eclipse) green → 제외; 두 케이스와 derive-test-data(variants/multimodule) 의 체크를 --layout 사용 증거
    # (plan-tests stderr 의 layout 줄 / derive layout.source_roots·mapper_dirs / scan test_roots=[bbtg-test/java])로 강화했다 — --layout 지원을 빼면 셋 다 red
}

# ── run_tests: expected_java_release(<key>) — Boot·배치 없는 앱(runtime 섹션 없음)은 Task 5(java_level.parse_release(project.java_version)),
#    비 Boot runtime 섹션은 Task 14(runtime.java_release·runtime_image / java_level_unknown:, multimodule 은 --module batch-app), Ant 19, Eclipse 20 ──
# Task 5 완료(2026-11-15): runtime 섹션이 없는 키(_JR_PROJECT_PATH — Boot 앱 + 배치 없는 앱)는 java_level.parse_release 로 green → 매니페스트에서 제외.
_JR_PROJECT_PATH = {
    "springboot-batch", "springboot-scheduled", "springboot-listener", "springboot-dbjob", "springboot-resident", "springboot-executor",
    "forms-mixed", "springboot-jpa", "spring-mybatis",
    "forms-static/overlap-loops", "forms-static/plain-java", "forms-static/postconstruct-inline", "forms-static/read-only-loop",
    "forms-static/ready-ready-unordered", "forms-static/runner-inline", "forms-static/runtime-conflict",
    "java-cron-main/cron-expression", "variants/springboot2-batch", "variants/springboot2-scheduled",
}
_JR_SPECIAL = {}   # Task 19(2026-11-15): variants/legacy-ant green(<javac release="8">) → 제외; Task 20(2026-11-15): variants/legacy-eclipse green(prefs targetPlatform 1.8) → 제외
# Task 14 완료(2026-11-15): 비 Boot runtime 섹션 키(runtime.java_release·runtime_image / java_level_unknown:, multimodule --module batch-app 포함)는
# 모두 green → Ant(19)·Eclipse(20)만 남는다. Task 19 뒤 Eclipse(20)만, Task 20 뒤 없음.
JAVA_RELEASE_RED = {"expected_java_release(%s)" % k: _JR_SPECIAL[k] for k in _J.EXPECTED if k not in _JR_PROJECT_PATH and k in _JR_SPECIAL}

# ── E2E: variants 하네스 케이스 id (케이스 단위) ──
# Task 20(2026-11-15): E2E-V7(정적 음성 판정 6건) green — 도구 JDK 사유·no build file·ant 대상 모호를 inspect-batch/prepare-test-env 판정 단계에서도 낸다 → 제외
VARIANTS_RED = {**{"E2E-V%d" % i: 23 for i in (1, 2, 3, 4, 5, 6, 8)}, "E2E-V-ALL": 23, "E2E-V-DOCS": 24,
                # P-23: variants --self-check 의 상태 검사 — Task 23 이 run_tests·V1~V8 항목을 지우면 참이 된다
                "SELF: REQ-605a: EXPECTED_RED keys ⊆ {Task 24 owned}": 23}

# ── E2E: 기존 다섯 하네스의 라벨 "<case>: <msg>" (log() 의 case·msg 그대로) ──
E2E_LABEL_RED = {
    # HARNESS_RATIO 의존 (`grep -n HARNESS_RATIO tests/e2e/*/run_e2e.py`, forms 는 expected_counts 를 직접 읽는 F13)
    "E2E-B8: run_tests %s, selftests %s, compileall" % (_C.HARNESS_RATIO, _C.SELFTEST_RATIO): 23,
    "E2E-S12: run_tests %s, selftests %s, compileall" % (_C.HARNESS_RATIO, _C.SELFTEST_RATIO): 23,
    "E2E-L16: run_tests %s" % _C.HARNESS_RATIO: 23,
    "E2E-D17: run_tests %s" % _C.HARNESS_RATIO: 23,
    "E2E-F13: run_tests %s (tests/expected_counts.py)" % _C.HARNESS_RATIO: 23,
    # forms E2E-F12 — FIXTURES 에 variants 10 키가 늘어 README fixture 표가 어긋남 / 수치·버전 갱신은 Task 24
    "E2E-F12: README KO/EN fixture table = run_tests FIXTURES (REQ-570b)": 24,
    "E2E-F12: version/counts consistent (README, plugin.json, CI, 4 E2E docs_check)": 24,
}

EXPECTED_RED: dict = {**RUN_TESTS_RED, **JAVA_RELEASE_RED, **VARIANTS_RED, **E2E_LABEL_RED}


def is_expected_red(case_id: str) -> bool:
    return case_id in EXPECTED_RED


def owner(case_id: str):
    return EXPECTED_RED.get(case_id)


def xfail_summary(ids) -> str:
    """XFAIL 로 처리된 id 목록 → 한 줄 요약 (`x xfail: id(owner Task n), …`)."""
    ids = list(ids)
    return "%d xfail%s" % (len(ids), (": " + ", ".join("%s (owner Task %s)" % (i, EXPECTED_RED.get(i, "?")) for i in ids)) if ids else "")


def xfail_status(label: str, status: str):
    """E2E 하네스 log() 용: 라벨이 매니페스트에 있으면 FAIL → `XFAIL (owner Task n) …`, PASS → unexpected pass 실패. 아니면 그대로."""
    if label not in EXPECTED_RED:
        return status
    if status.startswith("PASS"):
        return "FAIL unexpected pass — remove from tests/expected_red.py (%s)" % label
    if status.startswith("FAIL"):
        return "XFAIL (owner Task %s) %s" % (EXPECTED_RED[label], status[4:].strip())
    return status


def ok_status(status: str) -> bool:
    """하네스 종료 코드 판정: PASS·INFO·XFAIL·SKIP 은 실패가 아니다."""
    return status.startswith(("PASS", "INFO", "XFAIL", "SKIP"))
