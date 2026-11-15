#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""배치 실행 형태 확장 4a·4b·4c E2E 수용 테스트 (4a spec §12.3: E2E-F1·F2·F6·F11·F12·F13, 4b spec §14.3: E2E-F3·F5·F7·F8·F10 + F1·F2·F11·F12 확장,
4c spec §12.2: E2E-F9(앱별 E2E-F9-CU·C4J·HR·HRC·OS·STATIC) + F1·F11·F12 확장).

Docker + JDK17 + Maven 이 있는 로컬에서 실행한다. 케이스마다 자기 compose 프로젝트를 올리고 모든 종료 경로에서
`down -v --remove-orphans` 로 내린다. 각 단언은 `REQ-ID: 케이스 설명 ... PASS|FAIL` 형식이다.
외부 루프 테스트이므로 구현 전에는 FAIL(red)이 정상이다 — 단언을 약화하지 않는다.

모드: --all (F1 F2 F3 F5 F6 F7 F8 F9-CU F9-C4J F9-HR F9-HRC F9-OS F9-STATIC F10 F11 F12) / --regression (F13) / --case <id> (반복) / --self-check (Docker 불필요)
"""
from __future__ import annotations

import argparse
import calendar
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
import expected_red as RED  # noqa: E402  — 기대 red 매니페스트 (4d R-19)
import variant_profile as VP  # noqa: E402  — 4d variants 프로필 (--fixture-map)
import expected_counts as _COUNTS  # noqa: E402  — RED_LABELS 렌더용 (F13 은 실행 시 expected_counts() 를 다시 읽는다)
LABEL_F12_COUNTS = "version/counts consistent (README, plugin.json, CI, 4 E2E docs_check)"
LABEL_F12_FIXTURES = "README KO/EN fixture table = run_tests FIXTURES (REQ-570b)"
LABEL_F13_RUN_TESTS = "run_tests %s (tests/expected_counts.py)"
LABEL_F11_DRIFT = "%s support classes = current templates (package line only differs)"   # %s = examples/forms/<key>
# 4d R-19: 이 하네스가 남기는 라벨 중 tests/expected_red.py 가 키로 쓸 수 있는 것 (렌더된 "<case>: <msg>" 그대로 — variants --self-check 가 정확히 대조)
RED_LABELS = {"E2E-F12: " + LABEL_F12_COUNTS, "E2E-F12: " + LABEL_F12_FIXTURES, "E2E-F13: " + LABEL_F13_RUN_TESTS % _COUNTS.HARNESS_RATIO}
SKILLS = REPO / "skills"
PLAIN = REPO / "tests" / "spring-batch-plain"
RESIDENT = REPO / "tests" / "springboot-resident"
STATIC = REPO / "tests" / "forms-static"
EX_F2 = REPO / "examples" / "forms" / "f2"
EX_F6A = REPO / "examples" / "forms" / "f6a"
# 4b fixture·고정 예제 (fixture: Task 3·4, 예제: Task 17·18·19 — 없으면 해당 케이스가 red)
SQP = REPO / "tests" / "spring-quartz-plain"                 # com.example.sq, main com.example.sq.QuartzApp (F3)
JQ = REPO / "tests" / "java-quartz"                          # com.example.jq, main com.example.jq.QuartzMain (F5)
SBX = REPO / "tests" / "springboot-executor"                 # com.example.exec (F7, Boot)
JX = REPO / "tests" / "java-executor"                        # com.example.jx, mains Main·IgnoreMain (F8)
MIX = REPO / "tests" / "forms-mixed"                         # com.example.mix (E2E-F10, Boot)
EX_F3, EX_F5, EX_F7, EX_F8, EX_F10 = (REPO / "examples" / "forms" / k for k in ("f3", "f5", "f7", "f8", "f10"))
# 4c fixture·고정 예제 (fixture: Task 1 — 하위 앱 7개, 예제: Task 17 — 없으면 해당 앱 케이스가 red)
JCM = REPO / "tests" / "java-cron-main"
EX_F9 = REPO / "examples" / "forms" / "f9"
F9_APPS = ("cron-utils", "cron4j", "hand-rolled", "hand-rolled-config", "one-shot")
F9_STATIC_APPS = ("cron-expression", "cron-unsupported")              # --list 만 (작업공간 없음)
F9_KEY = {"cron-utils": "f9-cu", "cron4j": "f9-c4j", "hand-rolled": "f9-hr", "hand-rolled-config": "f9-hrc", "one-shot": "f9-os"}
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
KIND_SRC = {"f2": (PLAIN, EX_F2), "f6": (RESIDENT, EX_F6A), "f3": (SQP, EX_F3), "f5": (JQ, EX_F5), "f7": (SBX, EX_F7),
            "f8": (JX, EX_F8), "f10": (MIX, EX_F10)}               # 작업공간 kind → (fixture, 고정 예제)
# 4c E2E-F9 앱별 작업공간 (F-I8) — 단계 키가 곧 작업공간 키다. KIND_SRC 와 따로 두고 작업공간·compose 기구는 ALL_WS 를 본다.
# (plan 의 `KIND_SRC["f9-<app>"]` 는 이 표로 대신한다 — 같은 작업공간에 키 두 벌을 두면 NEEDS_WS·PROJECT 가 갈라진다, pre-flight (a) T2 CONFLICT)
EXTRA_WORKSPACES = {F9_KEY[a]: (JCM / a, EX_F9 / a) for a in F9_APPS}
ALL_WS = {**KIND_SRC, **EXTRA_WORKSPACES}
BASE_PKG = {"f2": "com.example.plain", "f6": "com.example.resident", "f3": "com.example.sq", "f5": "com.example.jq",
            "f7": "com.example.exec", "f8": "com.example.jx", "f10": "com.example.mix",
            "f9-cu": "com.example.cu", "f9-c4j": "com.example.c4j", "f9-hr": "com.example.hr", "f9-hrc": "com.example.hrc", "f9-os": "com.example.os"}
PROJECT = {k: "bbtg-e2e-%s-%s" % (k, RUN_ID) for k in ALL_WS}       # 기존 규칙 "bbtg-e2e-<kind>-<RUN_ID>" (4c: bbtg-e2e-f9-cu-<RUN_ID> …)
COMPOSE_FILE = "docker/docker-compose.yml"
ADMIN_USER, ADMIN_PASS = "root", "root_pass"
WIREMOCK = "http://localhost:9091"
PLAIN_DB = ("jdbc:mysql://localhost:13307/plaindb?connectionTimeZone=UTC", "plain_user", "plain_pass", "plaindb")
RES_DB = ("jdbc:mysql://localhost:13307/residentdb?connectionTimeZone=UTC", "resident_user", "resident_pass", "residentdb")
JAVA_HOME_CANDIDATE = "/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home"
# 4d --fixture-map F2=<dir>,F3=<dir>,F8=<dir> (spec §12.4, R-15·R-16): 키는 늘리지 않고 f2·f3·f8 작업공간의 값만 variant 로 덮는다.
# 덮는 값: KIND_SRC·ALL_WS(fixture, 고정 산출물), BASE_PKG, F2_DB, EXPECT_RT(runtime_image·adapter·java_release·build·lib_dir), TEST_CLASSES.
# 플래그가 없으면 아래 기본값 = 지금 상수(Java 17 시대) 그대로라 명령·단언이 바뀌지 않는다.
FIXTURE_MAP_KINDS = ("f2", "f3", "f8")
VARIANT: dict = {}                                            # kind → variant_profile.Variant (--fixture-map 이 있을 때만)
EXPECT_RT = {"f2": {"runtime_image": "eclipse-temurin:17-jre", "adapter": "spring6", "java_release": 17, "build": "maven", "lib_dir": "target/bbtg-lib"},
             "f3": {"runtime_image": "eclipse-temurin:17-jre", "adapter": "spring6", "java_release": 17, "build": "maven", "lib_dir": "target/bbtg-lib"},
             "f8": {"runtime_image": "eclipse-temurin:17-jre", "adapter": "plain_java17", "java_release": 17, "build": "maven", "lib_dir": "target/bbtg-lib"}}
F2_DB = {"f2": PLAIN_DB}                                      # case_f2·run_batch_job(kind="f2") 의 앱 DB (variant expect.db 가 있으면 덮는다)
TEST_CLASSES = {"f2": "target/test-classes", "f3": "target/test-classes", "f8": "target/test-classes"}   # BatchLauncher dry-run classpath (Gradle: build/classes/java/test)
BUDGET = 1800                                                 # REQ-596a: --all(4a + 4b 케이스) 상한
CASE_BUDGET = {"f1": 20, "f2": 110, "f6": 210, "f11": 20, "f12": 10,    # 참고값(INFO) — 2026-10-23 Task 21 최종 --all(RUN_ID t21for1946, 638초) 실측
               "f3": 250, "f5": 50, "f7": 140, "f8": 120, "f10": 80,    # f1 12·f2 68·f3 161·f5 31·f6 139·f7 92·f8 75·f10 48·f11 9·f12 2초의 1.5배(10초 올림)
               # 4c(PF-5): 앱별 f9-* 키 = Task 18 최종 --all 실측(RUN_ID t18fa1·t18fa2 중 큰 값: cu 137·c4j 120·hr 111·hrc 67·os 30·static 0초)의 1.5배(10초 올림, 하한 10)
               "f9-cu": 210, "f9-c4j": 180, "f9-hr": 170, "f9-hrc": 110, "f9-os": 50, "f9-static": 10}
# ↑ 케이스별 참고 상한 — 강제하지 않는다(3b 와 같음, 결과는 INFO 줄). 강제는 BUDGET(REQ-596, --all 합계) 하나뿐.
#   값은 Task 17 Step 5b 에서 첫 green --all 실측의 약 1.5배로 정했다. 부분 단계 시한은 케이스 상한이 아니라
#   남은 전체 예산(BUDGET - 경과, 하한 SH_MIN_TIMEOUT)으로 자른다 (Task 17 fix round 1).
SH_MIN_TIMEOUT = 30                                           # 남은 전체 예산이 이보다 작아도 부분 단계에 최소 이만큼 준다
DOWN_TIMEOUT = 300                                            # compose down — 예산과 무관한 고정 시한 (정리가 잘리지 않게)
RUN_START = {"t": None}                                       # main 이 케이스 루프 시작 시각을 넣는다
EXISTING = ("springboot-batch", "springboot-scheduled", "springboot-listener", "springboot-dbjob")
EXISTING_FORMS = {"springboot-batch": {"batch_job": ("F1", "terminating"), "runner": ("F1r", "terminating")},
                  "springboot-scheduled": {"quartz_job": ("F4", "resident"), "scheduled_method": (("F6b", "F6c"), "resident")},
                  "springboot-listener": {"message_listener": ("ext", "resident"),
                                          "scheduled_method": (("F6b", "F6c"), "resident")},     # OutboxPublisher#publishPending
                  "springboot-dbjob": {"db_job": ("ext", "resident")}}
# 실제 --list 에 반드시 나타나야 하는 kind (2026-10-20 실측). EXISTING_FORMS 는 허용 상한, 이것은 하한 — scheduled 에는 batch_job·runner 행이 없다.
EXISTING_REQUIRED_KINDS = {"springboot-batch": {"batch_job", "runner"}, "springboot-scheduled": {"scheduled_method", "quartz_job"},
                           "springboot-listener": {"message_listener", "scheduled_method"}, "springboot-dbjob": {"db_job"}}
PL = "com.example.plain."
CLJR = "org.springframework.batch.core.launch.support.CommandLineJobRunner"
F2_EXPECT = {   # 진입점 → (form, launch.runtime_main.main, args_format, via 집합, generation, 사유 접두)
    "settle": ("F2", PL + "SettleMain", "<jobName> k=v...", {"jvm_sysprop"}, "supported", None),
    "archiveJob": ("F2", CLJR, "<xml> <jobId> k=v...", {"jvm_sysprop"}, "supported", None),
    "legacyExport": ("F2", PL + "LegacyMain", "k=v...", {"overlay_file"}, "supported", None),
    "strictExport": ("F2", PL + "StrictMain", "k=v...", {"jvm_sysprop"}, "supported", None),       # 정적 판정 — 4b: 프로브가 overlay_file 폴백으로 verified (REQ-521)
    "fixedMain": ("F2", PL + "FixedMain", "k=v...", {"jvm_sysprop"}, "unsupported", "trigger_unavailable:"),
}
F2_CLASSES = ("SettleBatchBlackBoxTest", "ArchiveJobBatchBlackBoxTest", "LegacyExportBatchBlackBoxTest", "StrictExportBatchBlackBoxTest")   # 4b: strictExport 지원
F2_STEMS = {"SettleBatchBlackBoxTest": "settle", "ArchiveJobBatchBlackBoxTest": "archiveJob", "LegacyExportBatchBlackBoxTest": "legacyExport",
            "StrictExportBatchBlackBoxTest": "strictExport"}
RP = "com.example.resident.loop."
F6A_EXPECT = {  # 진입점 → (observe.target, hook, threading)
    RP + "HeartbeatRunner#run": ({"kind": "db_write", "table": "heartbeat", "access": "insert", "predicate": None}, "runner", "threaded"),
    RP + "OutboxPoller#start": ({"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}, "post_construct", "threaded"),
    RP + "MetricsReporter#onReady": ({"kind": "db_write", "table": "metrics_snapshot", "access": "insert", "predicate": None}, "ready", "inline"),
}
F6A_CLASSES = ("HeartbeatRunnerRunScheduledBlackBoxTest", "OutboxPollerStartScheduledBlackBoxTest", "MetricsReporterOnReadyScheduledBlackBoxTest")
F6A_METHODS = {"HeartbeatRunnerRunScheduledBlackBoxTest": {"happyPath_run_observed", "periodShrink_run_twice"},
               "OutboxPollerStartScheduledBlackBoxTest": {"happyPath_start_observed"},
               "MetricsReporterOnReadyScheduledBlackBoxTest": {"happyPath_onReady_observed"}}
CLEANUP = "com.example.resident.schedule.CleanupScheduler#purge"
STATIC_EXPECT = {   # forms-static 앱 → (대상 진입점 이름 또는 "*"(모든 진입점), 사유 접두)
    "runtime-conflict": ("*", "runtime_unknown:"),
    "remote-config": ("*", "config_source_dynamic:"),
    "overlap-loops": ("*", "coexisting_conflict:"),
    "runner-inline": ("com.example.st.TickerListener#onReady", "trigger_unavailable:"),
    "postconstruct-inline": ("*", "trigger_unavailable:"),
    "ready-ready-unordered": ("*", "trigger_unavailable:"),
    "job-operator": ("*", "form_unknown:"),
    "hardcoded-jdbc": ("*", "jdbc_url_hardcoded:"),
    "fs-config": ("*", "config_source_dynamic:"),
    "read-only-loop": ("*", "trigger_unavailable:"),
}
# ---- 4b (spec §14.1 표) ----
SQ_SETTLE, SQ_ARCHIVE, SQ_PURGE = "settleScheduler/settle.settleJob", "archiveSched/archive.archiveJob", "purgeScheduler/purge.purgeJob"
SQ_SCHED_A, SQ_SCHED_B = "schedA/report.dailyReport", "schedB/report.dailyReport"
JQ_HB, JQ_LEDGER = "QuartzScheduler/ram.heartbeatJob", "ledgerSched/jdbc.ledgerJob"
EXN = "com.example.exec."
SBX_POLL, SBX_AUDIT, SBX_REPORT = EXN + "PollService#start@1", EXN + "AuditTimer#init@1", EXN + "ReportScheduler#register@1"
SBX_METRICS, SBX_TICK = EXN + "MetricsConfig#configureTasks@1", EXN + "TickConfig#configureTasks@1"
JX_MAIN = {k: "com.example.jx.Main#main@%d" % k for k in range(1, 8)}
JX_IGNORE = "com.example.jx.IgnoreMain#main@1"
MIX_CLEANUP, MIX_LEDGER_POLLER, MIX_STATS = "com.example.mix.CleanupJob#", "com.example.mix.LedgerPoller#", "com.example.mix.StatsPoller#"   # '#' 로 끝나면 --list 행에서 클래스 접두로 찾는다
MIX_LOOP = "com.example.mix.LedgerLoop#init"
MIX_AUDIT = "com.example.mix.AuditPoller#"          # fix wave B: 첫 지연 0초 F7 동거 — agent 가 suppress 하지 않으면 CleanupJob·StatsPoller 의 mix_audit 0 단언이 실패한다


def _q(form, runtime, tkind, sched, readiness, stem, mode="agent"):
    return {"runtime": runtime, "form": form, "kind": "quartz_job", "trigger.kind": tkind, "quartz.sched_name": sched,
            "injection.mode": mode, "readiness.kind": readiness, "file_stem": stem}


def _x(form, runtime, tkind, stem, mode="agent", readiness=None):
    d = {"runtime": runtime, "form": form, "kind": "executor_task", "trigger.kind": tkind, "injection.mode": mode, "file_stem": stem}
    if readiness:
        d["readiness.kind"] = readiness
    return d


# 진입점 이름 → 기대 필드(batch-map 기준). 키 이름은 dotted path. "quartz.sched_name" 은 Quartz 만, "readiness.kind" 는 비 Boot 만.
# injection.mode: spec §4.4·§9.1 — 하드코딩 크론·지연의 동거 작업이 같은 JVM 에 있으면 무력화에 agent(quartz_pause·suppress)가 필요하므로 agent.
# readiness.kind: spec §7.1 우선순위(① 사용자 마커 ② agent 발화 대상 ③ 포트 ④ Quartz JDBC ⑤ 기동 로그 리터럴).
F4B_EXPECT = {
    "spring-quartz-plain": {
        SQ_SETTLE: _q("F3", "spring", "quartz.ram", "settleScheduler", "log_literal", "settle-settle-job-settle-scheduler"),
        SQ_ARCHIVE: _q("F3", "spring", "quartz.jdbc", "archiveSched", "db_write", "archive-archive-job-archive-sched"),
        SQ_PURGE: _q("F3", "spring", "quartz.ram", "purgeScheduler", "agent_marker", "purge-purge-job-purge-scheduler"),
        SQ_SCHED_A: _q("F3", "spring", "quartz.jdbc", "schedA", "db_write", "report-daily-report-sched-a"),
        SQ_SCHED_B: _q("F3", "spring", "quartz.jdbc", "schedB", "db_write", "report-daily-report-sched-b"),
    },
    "java-quartz": {
        JQ_HB: _q("F5", "plain", "quartz.ram", "QuartzScheduler", "agent_marker", "ram-heartbeat-job-quartz-scheduler"),
        JQ_LEDGER: _q("F5", "plain", "quartz.jdbc", "ledgerSched", "db_write", "jdbc-ledger-job-ledger-sched"),   # 동거 heartbeatJob(하드코딩 RAM) → quartz_pause
    },
    "springboot-executor": {
        SBX_POLL: _x("F7", "boot", "executor.externalized", "poll-service-start"),
        SBX_AUDIT: _x("F7", "boot", "timer.hardcoded", "audit-timer-init"),
        SBX_REPORT: _x("F7", "boot", "task_scheduler.hardcoded", "report-scheduler-register"),
        SBX_METRICS: _x("F7", "boot", "configurer.externalized", "metrics-config-configure-tasks"),
        SBX_TICK: {"runtime": "boot", "form": "F7", "kind": "executor_task", "file_stem": "tick-config-configure-tasks",
                   "generation": "unsupported", "reason": "trigger_unavailable:"},
    },
    "java-executor": {
        JX_MAIN[1]: _x("F8", "plain", "executor.externalized", "main-main-1", readiness="log_literal"),
        JX_MAIN[2]: _x("F8", "plain", "executor.externalized", "main-main-2", readiness="log_literal"),
        JX_MAIN[3]: _x("F8", "plain", "executor.externalized", "main-main-3", readiness="log_literal"),
        JX_MAIN[4]: _x("F8", "plain", "timer.hardcoded", "main-main-4", readiness="agent_marker"),
        JX_MAIN[5]: _x("F8", "plain", "executor.hardcoded", "main-main-5", readiness="agent_marker"),
        JX_MAIN[6]: _x("F8", "plain", "timer.hardcoded", "main-main-6", readiness="agent_marker"),
        JX_MAIN[7]: _x("F8", "plain", "timer.hardcoded", "main-main-7", readiness="agent_marker"),
        JX_IGNORE: _x("F8", "plain", "executor.externalized", "ignore-main-main", mode="none", readiness="log_literal"),   # IgnoreMain JVM 에는 동거 없음
    },
    "forms-mixed": {
        MIX_CLEANUP: {"runtime": "boot", "form": "F6c", "kind": "scheduled_method", "injection.mode": "agent", "generation": "supported",
                      "cohabitants_uncontrolled": [MIX_LOOP]},                 # fix wave C: F6a 루프 = F6c 대상의 통제 불가 동거
        MIX_AUDIT: {"runtime": "boot", "form": "F7", "kind": "executor_task", "trigger.kind": "executor.hardcoded", "injection.mode": "agent",
                    "generation": "supported", "cohabitants_uncontrolled": [MIX_CLEANUP + "purge", MIX_LOOP]},
        MIX_STATS: {"runtime": "boot", "form": "F7", "kind": "executor_task", "trigger.kind": "executor.hardcoded", "injection.mode": "agent",
                    "generation": "supported", "cohabitants_uncontrolled": [MIX_CLEANUP + "purge", MIX_LOOP]},
        MIX_LEDGER_POLLER: {"runtime": "boot", "form": "F7", "kind": "executor_task", "generation": "unsupported", "reason": "coexisting_conflict:"},
        MIX_LOOP: {"runtime": "boot", "form": "F6a", "kind": "resident_loop", "generation": "unsupported", "reason": "coexisting_conflict:"},
    },
}
F4B_FIXTURES = {"spring-quartz-plain": SQP, "java-quartz": JQ, "springboot-executor": SBX, "java-executor": JX, "forms-mixed": MIX}
F4B_FIELDS = ("runtime", "form", "kind", "trigger.kind", "quartz.sched_name", "injection.mode", "readiness.kind", "file_stem",
              "generation", "reason", "cohabitants_uncontrolled")
SELECTOR_FLAG = {"quartz_job": "--quartz", "executor_task": "--executor", "scheduled_method": "--scheduled", "resident_loop": "--resident",
                 "cron_main": "--cron-main"}
# forms-static 4b 앱 → (대상 "*", 사유 접두) — 하네스 _STATIC_EXPECT(Task 5)와 같은 값 (spec §14.1 "forms-static 추가")
STATIC_EXPECT_4B = {
    "quartz-clustered": ("*", "trigger_unavailable:"),
    "quartz-ambiguous": ("*", "quartz_sched_ambiguous:"),
    "quartz-dynamic-name": ("*", "quartz_sched_ambiguous:"),
    "quartz-prefix": ("*", "trigger_unavailable:"),
    "executor-no-signal": ("*", "readiness_unknown:"),
    "executor-https-hardcoded": ("*", "external_url_hardcoded:"),
    "executor-spring-runtime": ("*", "form_unknown:"),
    "executor-lambda-register": ("*", "trigger_unavailable:"),
    "executor-no-debug": ("*", "trigger_unavailable:"),
}
# 사유가 아니라 필드 기대인 forms-static 4b 앱 (하네스 _chk_static_fields 와 같은 값)
STATIC_FIELDS_4B = {
    "quartz-default-file": {"quartz.sched_name": "DefaultQuartzScheduler", "trigger.kind": "quartz.ram"},
    "quartz-local-override": {"overrides.via_reason": ("overlay_file", "local_override")},
}
# ---- 4c (spec §12.1 표, fixture tests/java-cron-main — 엔트리 이름 <main FQN>#<작업 메서드>@<k>, k = 같은 main 안 등록 순서(PF-1)) ----
CU_MAIN, C4J_MAIN = "com.example.cu.ReportMain", "com.example.c4j.Cron4jMain"
CU_REPORT, CU_AUDIT, CU_SETTLE = CU_MAIN + "#report@0", CU_MAIN + "#audit@1", CU_MAIN + "#settle@2"
C4J_ARCHIVE, C4J_PURGE, C4J_AUDIT = C4J_MAIN + "#execute@0", C4J_MAIN + "#run@1", C4J_MAIN + "#run@2"
HR_CLOSE, HRC_CLOSE, OS_EXPORT = "com.example.hr.HrMain#close@0", "com.example.hrc.HrcMain#close@0", "com.example.os.ExportMain#export@0"
CX_FILE, CX_VENDOR = "com.example.cx.FileCronMain#", "com.example.cx.VendorClockMain#"   # '#' 로 끝남 = 클래스 접두로 한 행 (작업 메서드 이름은 탐지기가 정한다)
CRON_SELECTOR_RE = re.compile(r"^[\w.$]+#\w+@\d+$")                  # Global Constraints 명명 (EXECUTOR_SELECTOR_RE 와 같은 형식)
F9_FIRE_LEAD_S = 10                                                    # 모든 F9 inspect 호출: --fire-lead <selector>=10 (분 단위 창 = 10 + 90 = 100초)


def _c(sched, tkind, mode, readiness, stem, lifecycle="resident"):
    return {"runtime": "plain", "form": "F9", "kind": "cron_main", "scheduler": sched, "lifecycle": lifecycle, "trigger.kind": tkind,
            "injection.mode": mode, "readiness.kind": readiness, "file_stem": stem}


# 앱 → {진입점 이름: 기대 필드(batch-map dotted path)} — Task 1 기대 판정 + 4c plan Task 2 하네스 값.
# readiness.kind 의 set 값은 "그중 하나"(plan: hand_rolled 는 db_write|log_literal, agent_marker 아님 — clock 만으로는 agent 발화 대상이 아니다, spec §5.2).
# injection.mode: 같은 앱 cron 라이브러리 동거는 출처와 무관하게 agent *_suppress (spec §6.1 마지막 줄·§10) → externalized 대상도 agent.
# one_shot 은 준비 신호 개념이 없는 1회 실행형(F2 와 같음)이라 readiness 블록이 없다(None).
F4C_EXPECT = {
    "cron-utils": {
        CU_REPORT: _c("cron-utils", "cronutils.externalized", "agent", "log_literal", "report-main-report"),
        CU_AUDIT: _c("cron-utils", "cronutils.hardcoded", "agent", "agent_marker", "report-main-audit"),
        CU_SETTLE: _c("cron-utils", "cronutils.hardcoded", "agent", "agent_marker", "report-main-settle"),
    },
    "cron4j": {
        C4J_ARCHIVE: _c("cron4j", "cron4j.hardcoded", "agent", "agent_marker", "cron4j-main-execute"),
        C4J_PURGE: _c("cron4j", "cron4j.externalized", "agent", "log_literal", "cron4j-main-run-1"),
        C4J_AUDIT: _c("cron4j", "cron4j.hardcoded", "agent", "agent_marker", "cron4j-main-run-2"),
    },
    "hand-rolled": {HR_CLOSE: _c("hand_rolled", "clock.hardcoded", "agent", {"db_write", "log_literal"}, "hr-main-close")},
    "hand-rolled-config": {HRC_CLOSE: _c("hand_rolled", "clock.externalized", "none", "log_literal", "hrc-main-close")},
    "one-shot": {OS_EXPORT: _c("one_shot", "oneshot", "none", None, "export-main-export", lifecycle="terminating")},
}
F4C_FIELDS = ("runtime", "form", "kind", "scheduler", "lifecycle", "trigger.kind", "injection.mode", "readiness.kind", "file_stem")
# 사유 행 기대 (앱 → [(진입점 이름 또는 "*" 또는 '#' 로 끝나는 클래스 접두, 사유 접두)])
F4C_REASONS = {
    "cron-expression": [("*", "form_unknown: spring CronExpression self-scheduling loop")],
    "cron-unsupported": [(CX_FILE, "trigger_unavailable:"), (CX_VENDOR, "trigger_unavailable: clock read outside app scope (com.vendor.timeutil.WallClock)")],
}
F4C_ROWS = {"cron-expression": 1, "cron-unsupported": 2}               # --list 행 수
F4C_RUNTIME = {"cron-expression": ("spring", "unknown"), "cron-unsupported": ("plain", None)}   # (runtime, form) — None = 판정 안 함
# 고정 예제(Task 17)의 테스트 클래스 = batch-map pascal_name + 접미 (상주형 Scheduled, 1회 실행형 Batch — Global Constraints 명명)
F9_CLASS_SUFFIX = {"resident": "ScheduledBlackBoxTest", "terminating": "BatchBlackBoxTest"}
F9_DIAG_STEM = "hr-main-close-diag"                                     # ClockNotEffectiveDiagnosticTest 용 batch-map 사본 (agent.clock.scope 범위 밖)
F9_DIAG_SCOPE = ["com.example.nothing"]
CLOCK_NOT_EFFECTIVE_RX = re.compile(r"clock shift not effective: no app-scope time read \(scope=com\.example\.nothing\)")
HRC_CAUGHT_NOTE = "failure continuation not observable for hand_rolled caught loop"
CU_EXTERNALIZED_NOTE = "failure continuation not observable for externalized cron-utils entry (fires once)"   # R-6 (controller ruling, fix round 1)
CLOCK_RESTORE_TOLERANCE_S = 300                                         # REQ-537b: 하트비트 started_at 이 실제 UTC ±5분
COHAB_OBS_S = 65                                                        # REQ-542a: 매분 동거가 한 번은 도래하는 관측 길이
EXACT_ONCE_S = 30                                                       # REQ-533c: 첫 효과 뒤 W_R(30초) 동안 추가 0
AGENT_FIRE_RX = "BBTG_AGENT quartz sched=purgeScheduler action=fire keys=purge.purgeJob result=ok"
READINESS_TIMEOUT_RX = re.compile(r"SUT readiness timeout")
STARTUP_FAILED_RX = re.compile(r"SUT startup failed")
OVERRIDE_NOT_EFFECTIVE_RX = re.compile(r"override not effective")
PERIOD_NOT_EFFECTIVE_RX = re.compile(r"override not effective: only \d+ of \d+ effects within \d+s")   # 런처 awaitEffect 소유 메시지 (fix wave A, 원장 2026-10-23)
FAIL_METHOD_RX = re.compile(r"^(failureStops|timerSiblingStopsOnFailure|jobFailure)_")   # 실패 시나리오 테스트 메서드 (536a·b·c) — plan-tests 케이스 id 접두 (메서드 이름의 "Fail" 은 인정하지 않는다)
F9_FAIL_METHOD_RX = re.compile(r"^(failureStops|failureContinues|oneShotFailure)_")   # 4c 실패 시나리오 메서드 (536d, spec §11) — 4b 정규식과 분리 (4b 양성 단언을 넓히지 않는다)
CONTROL_METHOD_RX = re.compile(r"(?i)control|baseline")         # 대조군 테스트 메서드 (536b·c)
WM_LOCK_KEY = "bbtg.wiremock.host:legacy-partner:8080"           # REQ-541b lock 키 (spec §6.3)
F3_DIAG_SELECTOR = SQ_SETTLE                                     # ReadinessTimeoutDiagnosticTest 가 쓰는 진입점 (log_literal 대상)
# 생성 테스트 패턴 계약 (generate-scheduled-tests SKILL.md forms 절 — Task 16 이 정의, Task 17~19 예제가 따른다).
# 4a f6a 예제와 같은 모양: 동거 무력화 사후 단언은 메시지에 "무력화"를 담은 assert 호출,
# 대상 증가분 단언은 `<관측값> - sut.baseline() >= N`. 생성 패턴이 달라지면 SKILL.md 와 이 정규식을 함께 맞춘다(단언 약화 금지).
COHAB_ZERO_RX = re.compile(r'assert\w*\([^;]*"[^"]*무력화')            # REQ-542a: 동거 작업 효과 0 사후 단언
AUDIT_ZERO_RX = re.compile(r'assertEquals\(0,[^;]*FROM mix_audit"\)[^;]*AuditPoller#start@1 무력화')   # fix wave B: 음성 대조 동거의 효과 0 단언
DELTA_RX = re.compile(r"-\s*sut\.baseline\(\)\s*>=")                  # REQ-542c·533c: 기준선 대비 증가분 단언
# Task 18 이 실제 산출 이름으로 조정할 수 있는 관측 상수 (추정값 — 4a batch 서비스 규칙·fixture 계약 경로)
JACOCO_EXEC_GLOB = "batch-T%s*.exec"                                     # % RUN_ID — 비 Boot scheduled 서비스의 JaCoCo exec 이름 — run-scheduled-job destfile=/jacoco-output/batch-${TID}.exec (Task 18 실측: batch-Tt18cX0LV0001.exec …)
POLL_URL_RX = r"^/t/T%s[^/]*/poll"                                       # % RUN_ID — PollService 외부 호출 경로 baseUrl + "/poll", baseUrl = http://wiremock:8080/t/<tid> (Task 18 E2E-F7 실측 일치)
IDLE_WAIT_DEFAULT_S = 30                                                 # Quartz idleWaitTime 기본 30초 — batch-map quartz.idle_wait_ms 가 없을 때
LABEL_REQ_RX = re.compile(r"^(REQ-\d{3}[a-z]?\d?|SELF|\?)$")
NOT_OBSERVED_RX = re.compile(r"resident effect not observed within \d+s")
EXITED_RX = re.compile(r"SUT exited before effect \(exit \d+\)")
RESULTS = []
CURRENT = {"case": None}                                   # sh() 시한 상한용 — main 루프가 케이스마다 바꾼다
SESSION_RUN_IDS = {RUN_ID}
SESSION_PROJECTS = set()
CASE_TIMES = {}
DOCKER_USED = {"on": False}


def log(req_ids, case, msg, status):
    status = RED.xfail_status("%s: %s" % (case, msg), status)       # 4d R-19: tests/expected_red.py 라벨 → XFAIL / unexpected pass
    line = "%s: %s %s ... %s" % (",".join(req_ids), case, msg, status)
    print(line, flush=True)
    RESULTS.append({"reqs": req_ids, "case": case, "msg": msg, "status": status})


def verdict(errs):
    return "PASS" if not errs else "FAIL %s" % errs


def sh(cmd, cwd, timeout=1800, env=None, input_text=None, budgeted=True):
    """부분 단계 실행. budgeted 이고 --all 예산 대상 케이스(CASE_BUDGET 키)이면 시한 ≤ max(SH_MIN_TIMEOUT, BUDGET - 경과).
    케이스 상한(CASE_BUDGET)으로는 자르지 않는다 — 그 값은 INFO 참고값이다 (spec §634). F13 등 예산 밖 케이스는 그대로."""
    if budgeted and CURRENT["case"] in CASE_BUDGET and RUN_START["t"] is not None:
        timeout = min(timeout, max(SH_MIN_TIMEOUT, int(BUDGET - (time.time() - RUN_START["t"]))))
    return subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **(env or {})}, input=input_text)


def java_env():
    if CURRENT["case"] in VARIANT:                         # 4d --fixture-map: 그 작업공간 variant 의 jdk.build/jdk.tool (J8·J11·J17·J21)
        return VP.jdk_env(VARIANT[CURRENT["case"]], strict=True)
    home = os.environ.get("BBTG_E2E_JAVA_HOME") or (JAVA_HOME_CANDIDATE if Path(JAVA_HOME_CANDIDATE).exists() else "")
    return {"JAVA_HOME": home, "PATH": home + "/bin:" + os.environ.get("PATH", "")} if home else {}


def extract_json(text):
    i = (text or "").find("{")
    if i < 0:
        return {}
    try:
        return json.JSONDecoder().raw_decode(text[i:])[0]
    except ValueError:
        return {}


def dig(d, *keys):
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def ib(path, *args):
    p = sh([sys.executable, SKILLS / "inspect-batch" / "cli.py", "--path", path] + list(args), REPO, timeout=300)
    return p.returncode, extract_json(p.stdout), p.stdout + p.stderr


def reasons_of(row):
    return list(row.get("generation_reasons") or [])


def prepare_workspace(kind: str) -> Path:
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-%s-%s" % (kind, RUN_ID))
    try:
        return _prepare_workspace(kind)
    except BaseException:
        shutil.rmtree(ws, ignore_errors=True)             # 실패한 준비의 작업공간을 남기지 않는다 (#7)
        raise


def _prepare_workspace(kind: str) -> Path:
    """fixture + 고정 산출물 → 스크래치 git 저장소 (clean). kind ∈ ALL_WS (f2·f6·f3·f5·f7·f8·f10 + 4c f9-cu·f9-c4j·f9-hr·f9-hrc·f9-os)."""
    fixture, example = ALL_WS[kind]
    variant = VARIANT.get(kind)                           # 4d --fixture-map
    if not fixture.is_dir():
        raise RuntimeError("fixture missing: %s" % fixture.relative_to(REPO))
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-%s-%s" % (kind, RUN_ID))
    if ws.exists():
        shutil.rmtree(ws)
    if variant is None:
        shutil.copytree(fixture, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    else:                                                 # base 복사 + drop + fixture 덮기 (R-4·R-5) — 고정 산출물은 아래 루프가 덮는다
        VP.materialize(variant, ws, frozen=False)
        VP.fill_lib(ws, variant)
    subs = ("docker", "src/test", ".bbtg") + ((variant.test_source_root.split("/")[0],) if variant is not None and not variant.test_source_root.startswith("src/test") else ())
    for sub in subs:
        if (example / sub).exists():
            shutil.copytree(example / sub, ws / sub, dirs_exist_ok=True)
    (ws / ".gitignore").write_text("target/\ndocker/jacoco-*\ndocker/bbtg-overlay/\ndocker/bbtg-agent/\ndocker/bbtg-agent-cfg/\n.bbtg/artifacts/\n", encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "fixture + frozen artifacts"]):
        r = sh(g + args, ws)
        if r.returncode != 0:
            raise RuntimeError("git %s: %s" % (args[0], r.stderr[-400:]))
    argv = _build_argv(variant, ws)
    if argv is not None:                                  # ant·eclipse: 사전 패키징 생략 (prepare-test-env --resolve-classpath 가 Ant 대상·javac 를 맡는다)
        r = sh(argv, ws, timeout=1200, env=VP.java_env_for(variant.jdk_build, strict=True) if variant is not None else java_env())
        if r.returncode != 0:
            raise RuntimeError("%s package: %s" % (argv[0], (r.stdout + r.stderr)[-1500:]))
    return ws


def gradle_cmd(ws=None) -> str:
    """Gradle 래퍼가 있으면 ./gradlew, 없으면 PATH 의 gradle (R-1: 호스트 Gradle 9.5.1, 래퍼 없는 fixture)."""
    return "./gradlew" if ws is not None and (Path(ws) / "gradlew").exists() else "gradle"


def _build_argv(variant, ws=None):
    """작업공간 사전 패키징 argv (4d --fixture-map). None variant·maven → 지금 명령 그대로, gradle → [gradle, -q, jar|bootJar],
    ant·eclipse → None(생략)."""
    if variant is None or variant.build == "maven":
        return ["mvn", "-q", "-B", "-DskipTests", "package"]
    if variant.build == "gradle":
        return [gradle_cmd(ws), "-q", "bootJar" if variant.runtime == "boot" else "jar"]
    if variant.build in ("ant", "eclipse"):
        return None
    raise ValueError("unknown build %r" % variant.build)


def parse_fixture_map(text: str) -> dict:
    """"F2=tests/variants/a,F3=tests/variants/b" → {"f2": Path, "f3": Path}. f2·f3·f8 밖의 키나 형식 오류는 ValueError."""
    out = {}
    for part in [x for x in (text or "").split(",") if x.strip()]:
        key, sep, val = part.partition("=")
        kind = key.strip().lower()
        if not sep or not val.strip():
            raise ValueError("--fixture-map entry %r (want F2=<dir>)" % part)
        if kind not in FIXTURE_MAP_KINDS:
            raise ValueError("--fixture-map key %s not allowed (only %s)" % (key.strip(), ", ".join(k.upper() for k in FIXTURE_MAP_KINDS)))
        p = Path(val.strip())
        out[kind] = p if p.is_absolute() else (REPO / p)
    return out


def fixture_map_tables(mapping: dict) -> dict:
    """mapping {kind: variant dir} → 덮은 표들의 사본 (순수). 키 집합은 그대로 두고 f2·f3·f8 의 값만 바꾼다."""
    t = {"KIND_SRC": dict(KIND_SRC), "ALL_WS": dict(ALL_WS), "BASE_PKG": dict(BASE_PKG), "F2_DB": dict(F2_DB),
         "EXPECT_RT": {k: dict(v) for k, v in EXPECT_RT.items()}, "TEST_CLASSES": dict(TEST_CLASSES), "VARIANT": dict(VARIANT)}
    for kind, path in mapping.items():
        if kind not in FIXTURE_MAP_KINDS:
            raise ValueError("--fixture-map key %s not allowed" % kind)
        v = VP.load_variant(path)
        src = (v.dir, v.frozen if v.frozen is not None else REPO / "examples" / "variants" / v.name)
        t["KIND_SRC"][kind] = src
        t["ALL_WS"][kind] = src
        t["BASE_PKG"][kind] = v.base_package or BASE_PKG[kind]
        lib_dir = v.expect.get("lib_dir") or {"gradle": "build/bbtg-lib", "ant": ".bbtg/build/lib", "eclipse": ".bbtg/build/lib"}.get(v.build, "target/bbtg-lib")
        t["EXPECT_RT"][kind] = {"runtime_image": v.runtime_image, "adapter": v.adapter, "java_release": v.java_release, "build": v.build, "lib_dir": lib_dir}
        t["TEST_CLASSES"][kind] = "build/classes/java/test" if v.build == "gradle" else "target/test-classes"
        if kind == "f2" and v.expect.get("db"):
            t["F2_DB"]["f2"] = tuple(v.expect["db"])
        t["VARIANT"][kind] = v
    return t


def apply_fixture_map(mapping: dict) -> None:
    """fixture_map_tables 결과로 모듈 표를 제자리에서 덮는다 (dict 객체 정체성 유지 — 다른 표가 같은 객체를 참조한다)."""
    for name, table in fixture_map_tables(mapping).items():
        globals()[name].update(table)


def compose(ws, kind, *args, timeout=900, input_text=None, env=None):
    SESSION_PROJECTS.add(PROJECT[kind])
    DOCKER_USED["on"] = True
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", PROJECT[kind]] + list(args), ws, timeout=timeout, input_text=input_text, env=env)


def down(ws, kind):
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", PROJECT[kind], "down", "-v", "--remove-orphans"], ws, timeout=DOWN_TIMEOUT, budgeted=False)


TMP_DIRS = []


def mk_tmp(prefix="bbtg-e2e-"):
    """mkdtemp + 등록 — main 의 finally(teardown_all)·self_check 끝에서 cleanup_tmp() 가 지운다 (#7)."""
    d = tempfile.mkdtemp(prefix=prefix)
    TMP_DIRS.append(d)
    return d


def cleanup_tmp():
    while TMP_DIRS:
        shutil.rmtree(TMP_DIRS.pop(), ignore_errors=True)


def leaked_containers(rid):
    p = subprocess.run(["docker", "ps", "-aq", "--filter", "label=bbtg.run=%s" % rid], capture_output=True, text=True, timeout=60)
    if p.returncode != 0:                                 # docker 실패를 '누수 0' 으로 읽지 않는다 (#4)
        raise RuntimeError("docker ps rc=%s %s" % (p.returncode, p.stderr[-200:]))
    return p.stdout.split()


def probe_leaks(rids):
    """`--probe-forms` 컨테이너는 bbtg.run 이 아니라 bbtg.probe=<schema>·bbtg.probe.run=<RUN_ID> 라벨을 단다 (Task 12).
    label=bbtg.probe 전체를 조회하고, 이 세션 RUN_ID 의 것(bbtg.probe.run ∈ rids 또는 스키마 접두 bbtg_probe_<run12>_)만 누수로 본다."""
    p = subprocess.run(["docker", "ps", "-a", "--filter", "label=bbtg.probe", "--format", '{{.ID}} {{.Label "bbtg.probe"}} {{.Label "bbtg.probe.run"}}'],
                       capture_output=True, text=True, timeout=60)
    if p.returncode != 0:                                 # docker 실패를 '누수 0' 으로 읽지 않는다 (#4)
        raise RuntimeError("docker ps (bbtg.probe) rc=%s %s" % (p.returncode, p.stderr[-200:]))
    prefixes = tuple("bbtg_probe_%s_" % re.sub(r"[^a-z0-9]", "", r.lower())[:12] for r in rids)
    out = []
    for line in p.stdout.splitlines():
        cid, schema, run = (line.split(" ") + ["", "", ""])[:3]
        if cid and (run in rids or schema.startswith(prefixes)):
            out.append(cid)
    return out


def project_leaks():
    p = subprocess.run(["docker", "compose", "ls", "-a", "--format", "json"], capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError("docker compose ls rc=%s %s" % (p.returncode, p.stderr[-200:]))
    names = [x.get("Name", "") for x in json.loads(p.stdout or "[]")]
    return [n for n in names if n in SESSION_PROJECTS]


def agent_cfg_residue(ws) -> list:
    """4b: launcher 가 tid 마다 쓰고 close() 에서 지우는 agent 설정 `docker/bbtg-agent-cfg/T<RUN_ID>*` 잔존 (spec §10 누수 검사)."""
    d = ws / "docker" / "bbtg-agent-cfg"
    return sorted(p.name for p in d.iterdir() if p.name.startswith("T" + RUN_ID)) if d.is_dir() else []


_COMPOSE_DB_RX = {k: re.compile(r"\b%s:\s*\"?([A-Za-z0-9_]+)\"?" % k) for k in ("MYSQL_DATABASE", "MYSQL_USER", "MYSQL_PASSWORD")}


def compose_db(ws) -> tuple:
    """고정 compose(db 서비스 environment)의 앱 DB → (호스트 JDBC URL, user, password, db). 4b fixture 의 DB 이름은 prepare-test-env 산출이 정한다."""
    text = (ws / COMPOSE_FILE).read_text(encoding="utf-8") if (ws / COMPOSE_FILE).exists() else ""
    got = {k: (rx.search(text).group(1) if rx.search(text) else "") for k, rx in _COMPOSE_DB_RX.items()}
    db = got["MYSQL_DATABASE"]
    return ("jdbc:mysql://localhost:13307/%s?connectionTimeZone=UTC" % db, got["MYSQL_USER"], got["MYSQL_PASSWORD"], db)


def source_unchanged(ws) -> list:
    """REQ-535a: fixture 의 src/main·pom.xml·resources 가 그대로인가 (src/test·docker·.bbtg·target 은 제외)."""
    r = sh(["git", "status", "--porcelain", "--", "src/main", "pom.xml", "build.gradle", "build.gradle.kts"], ws)
    return [ln for ln in r.stdout.splitlines() if ln.strip()]


# 테스트 리포트 위치: Maven surefire(target/surefire-reports — Ant·Eclipse 정규화 리포트도 여기, R-10) + Gradle(build/test-results/test).
# 4d Task 23: --fixture-map 의 Gradle variant(E2E-V3)는 Gradle 위치에 JUnit XML 을 쓴다 — 기본(Maven) 실행에는 build/test-results 가 없어 결과가 같다.
REPORT_DIRS = (Path("target") / "surefire-reports", Path("build") / "test-results" / "test")


def surefire_output(ws, cls) -> str:
    """테스트 클래스(단순명)의 surefire system-out/err + `*-output.txt` — launcher 로그 대조용."""
    parts = []
    for rep_dir in (ws / d for d in REPORT_DIRS):
        for f in sorted(rep_dir.glob("TEST-*%s.xml" % cls)) + sorted(rep_dir.glob("*%s-output.txt" % cls)):
            parts.append(f.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(parts)


def class_green(res, cls, prefix=None, need=()) -> list:
    """클래스의 모든 메서드 pass + (prefix 있으면) 그 접두 메서드 ≥ 1 + need 의 각 정규식에 맞는 메서드 ≥ 1. 실패 사유 목록."""
    ms = {m: v for (c, m), v in res.items() if c == cls}
    if not ms:
        return ["%s: no test results" % cls]
    errs = ["%s#%s=%s" % (cls, m, v[0]) for m, v in sorted(ms.items()) if v[0] != "pass"]
    if prefix and not any(m.startswith(prefix) for m in ms):
        errs.append("%s: no %s* method (%s)" % (cls, prefix, sorted(ms)))
    errs += ["%s: no method matching %s (%s)" % (cls, rx.pattern, sorted(ms)) for rx in need if not any(rx.search(m) for m in ms)]
    return errs


def diag_messages(ws, cls) -> list:
    return [v[1] for k, v in surefire(ws).items() if k[0] == cls and v[0] in ("fail", "error")]


def surefire(ws) -> dict:
    """REPORT_DIRS 의 TEST-*.xml → {(class 단순명, method): (status, message)} (status: pass|fail|error|skip). Gradle 은 메서드 이름에 "()" 를 붙인다 — 뗀다."""
    out = {}
    for f in [x for d in REPORT_DIRS for x in sorted((ws / d).glob("TEST-*.xml"))]:
        try:
            root = ET.parse(f).getroot()
        except ET.ParseError:
            continue
        for tc in root.iter("testcase"):
            cls = (tc.get("classname") or "").rsplit(".", 1)[-1]
            status, msg = "pass", ""
            for tag in ("failure", "error", "skipped"):
                el = tc.find(tag)
                if el is not None:
                    status = {"failure": "fail", "error": "error", "skipped": "skip"}[tag]
                    msg = (el.get("message") or "") + "\n" + (el.text or "")
            name = tc.get("name") or ""
            out[(cls, name[:-2] if name.endswith("()") else name)] = (status, msg)
    return out


def clear_reports(ws):
    for d in REPORT_DIRS:
        shutil.rmtree(ws / d, ignore_errors=True)


def overlay_residue(ws) -> list:
    d = ws / "docker" / "bbtg-overlay"
    return sorted(p.name for p in d.iterdir() if p.is_dir() and (p.name.startswith("T" + RUN_ID) or p.name.startswith("PROBE-"))) if d.is_dir() else []


def java_bin():
    home = java_env().get("JAVA_HOME")
    return str(Path(home) / "bin" / "java") if home else "java"


def load_rbj():
    """run-batch-job cli 모듈(스킬 코드 — 다른 E2E 모듈이 아니다). forms_sys_props 로 실제 실행과 같은 sys props 를 얻는다."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("e2e_rbj", SKILLS / "run-batch-job" / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def mysql(ws, kind, sql, db=""):
    return compose(ws, kind, "exec", "-T", "db", "mysql", "-u" + ADMIN_USER, "-p" + ADMIN_PASS, "-N", "-B", "-e", sql, *([db] if db else []), timeout=120)


def case_f1(_ws=None):
    # 기존 4 fixture: 골든(REQ-594a) + form·lifecycle 기대값(REQ-502a)
    g = sh([sys.executable, REPO / "tests" / "forms_golden.py", "--compare", "inspect"], REPO, timeout=600)
    log(["REQ-594a", "REQ-594b"], "E2E-F1", "existing 4 fixtures golden (new fields stripped)", verdict([] if g.returncode == 0 else [g.stdout[-800:]]))
    for name in EXISTING:
        rc_l, d, _out = ib(REPO / "tests" / name, "--list", "--no-save")
        errs = [] if rc_l == 0 else ["--list rc=%s" % rc_l]
        seen_kinds = {r.get("kind") for r in d.get("entry_points", [])}
        errs += ["kind never listed: %s" % k for k in sorted(EXISTING_REQUIRED_KINDS[name] - seen_kinds)]
        for row in d.get("entry_points", []):
            want = EXISTING_FORMS[name].get(row["kind"])
            if want is None:
                errs.append("unexpected kind %s" % row["kind"])
                continue
            forms_ok = row.get("form") in (want[0] if isinstance(want[0], tuple) else (want[0],))
            if not forms_ok or row.get("lifecycle") != want[1] or row.get("runtime") != "boot":
                errs.append("%s: %s/%s/%s" % (row["name"], row.get("runtime"), row.get("form"), row.get("lifecycle")))
        log(["REQ-502a", "REQ-501a", "REQ-513b"], "E2E-F1", "%s form/lifecycle/runtime" % name, verdict(errs))
    # spring-batch-plain (REQ-501b, 502a, 504a·b, 505a, 510a·b, 521a)
    _rc, d, out = ib(PLAIN, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if sorted(rows) == sorted(F2_EXPECT) else ["entries=%s" % sorted(rows)]
    for name, (form, main, fmt, vias, gen, prefix) in F2_EXPECT.items():
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"), dig(e, "launch", "runtime_main", "main"),
               dig(e, "launch", "runtime_main", "args_format"), {o.get("via") for o in e.get("overrides") or []}, e.get("generation"))
        if got != ("spring", form, "batch_job", "terminating", main, fmt, vias, gen):
            errs.append("%s: %s" % (name, got))
        if prefix and not any(r.startswith(prefix) for r in reasons_of(e)):
            errs.append("%s reasons=%s" % (name, reasons_of(e)))
    log(["REQ-501b", "REQ-502a", "REQ-504a", "REQ-504b", "REQ-505a", "REQ-510a", "REQ-510b", "REQ-521a"], "E2E-F1", "spring-batch-plain F2 rows", verdict(errs))
    # springboot-resident (REQ-501a, 502a, 505a, 513a)
    _rc, d, out = ib(RESIDENT, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = []
    for name, (target, hook, threading) in F6A_EXPECT.items():
        e = rows.get(name) or {}
        got = (e.get("runtime"), e.get("form"), e.get("kind"), e.get("lifecycle"), dig(e, "observe", "target"), dig(e, "loop", "hook"),
               dig(e, "loop", "threading"), e.get("generation"))
        if got != ("boot", "F6a", "resident_loop", "resident", target, hook, threading, "supported"):
            errs.append("%s: %s" % (name, got))
    c = rows.get(CLEANUP) or {}
    if (c.get("form"), c.get("lifecycle")) != ("F6b", "resident"):
        errs.append("CleanupScheduler: %s/%s" % (c.get("form"), c.get("lifecycle")))
    if any(e.get("kind") == "runner" for e in rows.values()):
        errs.append("runner rows remain: %s" % [n for n, e in rows.items() if e.get("kind") == "runner"])
    log(["REQ-501a", "REQ-502a", "REQ-505a", "REQ-513a", "REQ-513b"], "E2E-F1", "springboot-resident F6a rows", verdict(errs))
    # forms-static 10 앱 (REQ-503a) + plain-java (REQ-501c)
    errs = []
    for app, (target, prefix) in STATIC_EXPECT.items():
        rc, d, out = ib(STATIC / app, "--list", "--no-save")
        rows = d.get("entry_points", [])
        pick = rows if target == "*" else [r for r in rows if r["name"] == target]
        if not pick or any(r.get("generation") != "unsupported" or not any(x.startswith(prefix) for x in reasons_of(r)) for r in pick):
            errs.append("%s: %s" % (app, [(r["name"], r.get("generation"), reasons_of(r)) for r in rows]))
    log(["REQ-503a"], "E2E-F1", "forms-static unsupported reasons", verdict(errs))
    rc, _d, out = ib(STATIC / "plain-java", "--list", "--no-save")
    log(["REQ-501c"], "E2E-F1", "plain-java runtime=plain (no entry point)", verdict([] if rc == 2 and "runtime=plain" in out else ["rc=%s %s" % (rc, out[-300:])]))

    case_f1_4b()
    case_f1_4c()


def field_errors(bm: dict, want: dict) -> list:
    """batch-map 한 개를 기대 필드(dotted path)와 대조. 특수 키: reason(사유 접두), cohabitants_uncontrolled(정렬 목록),
    overrides.via_reason((via, via_reason) 쌍이 overrides[] 에 있음). 4c: 기대값이 set 이면 "그중 하나"."""
    errs = []
    for key, val in want.items():
        if key == "reason":
            ok, got = any(r.startswith(val) for r in reasons_of(bm)), reasons_of(bm)
        elif key == "cohabitants_uncontrolled":
            got = sorted(bm.get(key) or [])
            ok = got == sorted(val)
        elif key == "overrides.via_reason":
            got = [(o.get("via"), o.get("via_reason")) for o in bm.get("overrides") or []]
            ok = tuple(val) in got
        else:
            got = dig(bm, *key.split("."))
            ok = got in val if isinstance(val, (set, frozenset)) else got == val
        if not ok:
            errs.append("%s=%r (want %r)" % (key, got, val))
    return errs


def entry_errors(bm: dict, want: dict) -> list:
    """field_errors + 지원 기본값: 기대 표에 generation 이 없으면 supported 로 보고, 지원이면 generation_reasons == [] 도 단언한다
    (전부 unsupported 로 판정된 fixture 가 F1 을 통과하지 못하게)."""
    eff = dict(want)
    eff.setdefault("generation", "supported")
    errs = field_errors(bm, eff)
    if eff["generation"] == "supported" and reasons_of(bm):
        errs.append("supported entry has reasons %s" % reasons_of(bm))
    return errs


def resolve_names(rows: dict, names) -> dict:
    """기대 표 이름 → 실제 --list 이름. '#' 로 끝나는 이름은 클래스 접두로 정확히 한 행을 찾는다(메서드명은 fixture 가 정함)."""
    out = {}
    for n in names:
        if n.endswith("#"):
            hits = [r for r in rows if r.startswith(n)]
            out[n] = hits[0] if len(hits) == 1 else None
        else:
            out[n] = n if n in rows else None
    return out


def check_4b_fixture(path: Path, expect: dict, save=False) -> tuple:
    """--list 행 판정 + 진입점별 batch-map 필드 + file_stem 고유성. (errs, {기대 이름: batch-map})."""
    rc, d, out = ib(path, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if rc == 0 else ["--list rc=%s %s" % (rc, out[-300:])]
    names, maps, stems = resolve_names(rows, expect), {}, {}
    for want_name, want in expect.items():
        name = names[want_name]
        if name is None:
            errs.append("row missing: %s (rows=%s)" % (want_name, sorted(rows)[:12]))
            continue
        row = rows[name]
        if (row.get("runtime"), row.get("form"), row.get("kind"), row.get("lifecycle")) != (want["runtime"], want["form"], want["kind"], "resident"):
            errs.append("%s list row %s/%s/%s/%s" % (name, row.get("runtime"), row.get("form"), row.get("kind"), row.get("lifecycle")))
        brc, bm, bout = ib(path, SELECTOR_FLAG[want["kind"]], name, *([] if save else ["--no-save"]))
        if brc != 0 or not bm:
            errs.append("%s analyze rc=%s %s" % (name, brc, bout[-300:]))
            continue
        maps[want_name] = bm
        # 2차 형식 batch-map(scheduled_method·quartz_job Boot)에는 최상위 generation 키가 없다 — 판정은 --list 행에 있다 (Task 19 실측:
        # forms-mixed CleanupJob#purge batch-map generation=None, --list 행 generation=supported). Boot 골든(REQ-594)이 그 키를 막으므로 batch-map 에 넣지 않고,
        # 키가 없을 때만 --list 행의 generation·generation_reasons 로 본다(있으면 batch-map 값 그대로 — 느슨해지지 않음).
        fallback = "generation" not in bm and bm.get("kind") in ("scheduled_method", "quartz_job")   # 2차 형식 kind 만 (task-19 #5: 4b 형식이 키를 잃는 회귀를 감추지 않게)
        judged = {**bm, "generation": row.get("generation"), "generation_reasons": row.get("generation_reasons")} if fallback else bm
        errs += ["%s: %s" % (name, e) for e in entry_errors(judged, want)]
        stems.setdefault(bm.get("file_stem"), []).append(name)
    errs += ["file_stem %s shared by %s" % (k, v) for k, v in stems.items() if len(v) > 1 or not k]
    return errs, maps


def case_f1_4b():
    """4b: 신규 fixture 5종 + forms-static 4b 앱 판정 (spec §14.3 E2E-F1 확장)."""
    reqs = {"spring-quartz-plain": ["REQ-501b", "REQ-502b", "REQ-505a", "REQ-511c", "REQ-511d", "REQ-520b"],
            "java-quartz": ["REQ-501c", "REQ-502b", "REQ-504d2", "REQ-505a", "REQ-512b", "REQ-520b"],
            "springboot-executor": ["REQ-501a", "REQ-502b", "REQ-505a", "REQ-514a", "REQ-514c"],
            "java-executor": ["REQ-501c", "REQ-502b", "REQ-504e2", "REQ-505a", "REQ-515a", "REQ-520b", "REQ-521a"],
            "forms-mixed": ["REQ-502b", "REQ-505a", "REQ-542a", "REQ-542c"]}
    for fx, expect in F4B_EXPECT.items():
        if not F4B_FIXTURES[fx].is_dir():
            log(reqs[fx], "E2E-F1", "%s fixture present" % fx, "FAIL fixture missing: tests/%s" % fx)
            continue
        errs, _maps = check_4b_fixture(F4B_FIXTURES[fx], expect)
        log(reqs[fx] + ["REQ-511d", "REQ-515a"], "E2E-F1", "%s runtime/form/kind/trigger.kind/sched_name/injection.mode/readiness.kind + distinct file_stem" % fx,
            verdict(errs))
    errs = []
    for app, (target, prefix) in STATIC_EXPECT_4B.items():
        if not (STATIC / app).is_dir():
            errs.append("%s: app missing" % app)
            continue
        rc, d, out = ib(STATIC / app, "--list", "--no-save")
        rows = d.get("entry_points", [])
        pick = rows if target == "*" else [r for r in rows if r["name"] == target]
        if not pick or any(r.get("generation") != "unsupported" or not any(x.startswith(prefix) for x in reasons_of(r)) for r in pick):
            errs.append("%s: %s" % (app, [(r["name"], r.get("generation"), reasons_of(r)) for r in rows] or out[-200:]))
    log(["REQ-503a", "REQ-511c", "REQ-511d", "REQ-514c", "REQ-520c", "REQ-541b"], "E2E-F1", "forms-static 4b apps unsupported reasons", verdict(errs))
    errs = []
    for app, want in STATIC_FIELDS_4B.items():
        if not (STATIC / app).is_dir():
            errs.append("%s: app missing" % app)
            continue
        _rc, d, out = ib(STATIC / app, "--list", "--no-save")
        rows = [r for r in d.get("entry_points", []) if r.get("kind") == "quartz_job"]
        if not rows:
            errs.append("%s: no quartz_job row %s" % (app, out[-200:]))
        for r in rows:
            _brc, bm, _o = ib(STATIC / app, "--quartz", r["name"], "--no-save")
            errs += ["%s %s: %s" % (app, r["name"], e) for e in field_errors(bm, want)]
    log(["REQ-512b", "REQ-521a"], "E2E-F1", "forms-static quartz-default-file (DefaultQuartzScheduler, ram) / quartz-local-override (overlay_file, local_override)",
        verdict(errs))


def f9_fire_lead(name) -> list:
    return ["--fire-lead", "%s=%d" % (name, F9_FIRE_LEAD_S)]


def check_4c_app(path: Path, expect: dict, save=False, fire_lead=False) -> tuple:
    """4c 실행 앱 한 개: --list 행(runtime·form·kind·scheduler·lifecycle) + 진입점별 --cron-main batch-map 필드(F4C_FIELDS) + file_stem 고유성.
    (errs, {기대 이름: batch-map}). fire_lead 이면 E2E-F9 와 같은 --fire-lead <selector>=10 으로 분석한다."""
    rc, d, out = ib(path, "--list", *([] if save else ["--no-save"]))
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if rc == 0 else ["--list rc=%s %s" % (rc, out[-300:])]
    errs += [] if sorted(rows) == sorted(expect) else ["rows=%s (want %s)" % (sorted(rows), sorted(expect))]
    maps, stems = {}, {}
    for name, want in expect.items():
        row = rows.get(name)
        if row is None:
            continue
        got = tuple(row.get(k) for k in ("runtime", "form", "kind", "scheduler", "lifecycle"))
        if got != tuple(want[k] for k in ("runtime", "form", "kind", "scheduler", "lifecycle")):
            errs.append("%s list row %s" % (name, "/".join(str(x) for x in got)))
        brc, bm, bout = ib(path, SELECTOR_FLAG["cron_main"], name, *(f9_fire_lead(name) if fire_lead else []), *([] if save else ["--no-save"]))
        if brc != 0 or not bm:
            errs.append("%s analyze rc=%s %s" % (name, brc, bout[-300:]))
            continue
        maps[name] = bm
        errs += ["%s: %s" % (name, e) for e in entry_errors(bm, want)]
        stems.setdefault(bm.get("file_stem"), []).append(name)
    errs += ["file_stem %s shared by %s" % (k, v) for k, v in stems.items() if len(v) > 1 or not k]
    return errs, maps


def check_4c_static(app) -> list:
    """사유 행 앱(cron-expression·cron-unsupported): --list rc 0, 행 수, (runtime, form), 대상 행마다 generation unsupported + 사유 접두."""
    rc, d, out = ib(JCM / app, "--list", "--no-save")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    errs = [] if rc == 0 else ["%s --list rc=%s %s" % (app, rc, out[-300:])]
    if len(rows) != F4C_ROWS[app]:
        errs.append("%s rows=%s (want %d)" % (app, sorted(rows), F4C_ROWS[app]))
    runtime, form = F4C_RUNTIME[app]
    for name, r in rows.items():
        if r.get("runtime") != runtime or (form is not None and r.get("form") != form):
            errs.append("%s %s runtime/form=%s/%s (want %s/%s)" % (app, name, r.get("runtime"), r.get("form"), runtime, form))
    for target, prefix in F4C_REASONS[app]:
        pick = list(rows.values()) if target == "*" else [rows[n] for n in [resolve_names(rows, [target])[target]] if n]
        if not pick:
            errs.append("%s: no row for %s (rows=%s)" % (app, target, sorted(rows)))
        for r in pick:
            if r.get("generation") != "unsupported" or not any(x.startswith(prefix) for x in reasons_of(r)):
                errs.append("%s %s: generation=%s reasons=%s (want %r)" % (app, r.get("name"), r.get("generation"), reasons_of(r), prefix))
    return errs


def case_f1_4c():
    """4c: tests/java-cron-main 7앱 판정 (spec §12.2 E2E-F1 확장). 실행 앱 5개는 --list 행 + batch-map, 사유 앱 2개는 사유 행."""
    reqs = {"cron-utils": ["REQ-502c", "REQ-505a", "REQ-516a", "REQ-534a", "REQ-534b", "REQ-542a"],
            "cron4j": ["REQ-502c", "REQ-505a", "REQ-516b", "REQ-534a", "REQ-534b", "REQ-542a"],
            "hand-rolled": ["REQ-502c", "REQ-505a", "REQ-516c", "REQ-537a"],
            "hand-rolled-config": ["REQ-502c", "REQ-505a", "REQ-516c", "REQ-534c"],
            "one-shot": ["REQ-502c", "REQ-505a", "REQ-516d", "REQ-534d", "REQ-540a"]}
    for app in F9_APPS:
        if not (JCM / app).is_dir():
            log(reqs[app], "E2E-F1", "java-cron-main %s fixture present" % app, "FAIL fixture missing: tests/java-cron-main/%s" % app)
            continue
        errs, _maps = check_4c_app(JCM / app, F4C_EXPECT[app])
        log(reqs[app], "E2E-F1", "java-cron-main %s rows (runtime/form/kind/scheduler/lifecycle/trigger.kind/injection.mode/readiness.kind) + distinct file_stem per app" % app,
            verdict(errs))
    for app, reqs_s in (("cron-expression", ["REQ-502c"]), ("cron-unsupported", ["REQ-534e"])):
        log(reqs_s, "E2E-F1", "java-cron-main %s rows (runtime/form + reasons %s)" % (app, [p for _t, p in F4C_REASONS[app]]),
            verdict(check_4c_static(app) if (JCM / app).is_dir() else ["fixture missing: tests/java-cron-main/%s" % app]))


def run_batch_job(ws, classes, extra=(), timeout=1800, kind="f2"):
    """kind 의 compose 프로젝트·기본 패키지·앱 DB 로 run-batch-job 실행 (4c f9-os 는 고정 compose 의 DB — compose_db)."""
    db = F2_DB["f2"] if kind == "f2" else compose_db(ws)
    cmd = [sys.executable, SKILLS / "run-batch-job" / "cli.py", "--project-dir", ".", "--docker-compose", COMPOSE_FILE,
           "--project-name", PROJECT[kind], "--base-package", BASE_PKG[kind], "--db-url", db[0], "--db-user", db[1],
           "--db-password", db[2], "--wiremock-url", WIREMOCK, "--run-id", RUN_ID, "--skip-package"]
    if classes:
        cmd += ["--test-classes", classes]
    return sh(cmd + list(extra), ws, timeout=timeout, env=java_env())


def case_f2(ws):
    errs = []
    p = sh([sys.executable, SKILLS / "prepare-test-env" / "cli.py", "--path", ".", "--resolve-classpath"], ws, timeout=900, env=java_env())
    rt = json.loads((ws / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8")) if (ws / ".bbtg/artifacts/test-env/runtime.json").exists() else {}
    env_out = extract_json(p.stdout)
    frozen_compose = (ws / COMPOSE_FILE).read_text(encoding="utf-8") if (ws / COMPOSE_FILE).exists() else ""
    frozen_docker = (ws / "docker/Dockerfile").read_text(encoding="utf-8") if (ws / "docker/Dockerfile").exists() else ""
    errs = [] if (p.returncode, rt.get("runtime"), rt.get("strategy"), (ws / EXPECT_RT["f2"]["lib_dir"]).is_dir()) == (0, "spring", "copy_dependencies", True) else \
        ["rc=%s runtime.json=%s" % (p.returncode, rt)]
    if dig(env_out, "recipes", "compose_batch_plain") != frozen_compose or dig(env_out, "recipes", "dockerfile_batch_plain") != frozen_docker:
        errs.append("recipe != frozen docker files")
    log(["REQ-526a", "REQ-526b"], "E2E-F2", "prepare-test-env --resolve-classpath copy_dependencies + recipe == frozen", verdict(errs))
    for name in F2_EXPECT:
        ib(ws, "--job", name)
    up = compose(ws, "f2", "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    pr = run_batch_job(ws, "", ["--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS])
    probe = json.loads((ws / ".bbtg/artifacts/test-env/forms-probe.json").read_text(encoding="utf-8")) if (ws / ".bbtg/artifacts/test-env/forms-probe.json").exists() else {}
    got = {k: dig(probe, "entries", k, "verified") for k in ("settle", "archiveJob", "legacyExport", "strictExport")}
    log(["REQ-525a", "REQ-525c", "REQ-540d"], "E2E-F2", "forms-probe verified settle/archive/legacy/strict all true, exit 0, jar sha256 recorded",
        verdict([] if got == {"settle": True, "archiveJob": True, "legacyExport": True, "strictExport": True} and pr.returncode == 0
                and len(probe.get("jar_sha256") or "") == 64 else ["rc=%s %s %s" % (pr.returncode, got, pr.stdout[-800:])]))
    strict_probe = {k: dig(probe, "entries", "strictExport", k) for k in ("verified", "via", "via_fallback_from")}
    log(["REQ-521a", "REQ-525d"], "E2E-F2", "forms-probe entries.strictExport = {verified:true, via:overlay_file, via_fallback_from:jvm_sysprop}",
        verdict([] if strict_probe == {"verified": True, "via": "overlay_file", "via_fallback_from": "jvm_sysprop"} else [strict_probe]))
    left = mysql(ws, "f2", "SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME LIKE 'bbtg\\_probe\\_%'; SELECT COUNT(*) FROM mysql.user WHERE user LIKE 'bbtg\\_probe\\_%'")
    reg = sorted(p.name for p in (ws / ".bbtg/artifacts/test-env/probe-resources").glob("*.json"))
    log(["REQ-595a"], "E2E-F2", "probe schema/account removed + cleanup registry empty + no PROBE-* overlay",
        verdict(([] if left.stdout.split() == ["0", "0"] else [left.stdout + left.stderr]) + reg + [x for x in overlay_residue(ws) if x.startswith("PROBE-")]))
    _rc, d, out = ib(ws, "--list")
    strict = next((e for e in d.get("entry_points", []) if e["name"] == "strictExport"), {})
    log(["REQ-521a", "REQ-525d"], "E2E-F2", "strictExport supported with no reason on re-run --list (overlay fallback)",
        verdict([] if strict and strict.get("generation") == "supported" and not reasons_of(strict) else [strict.get("generation"), reasons_of(strict)]))
    for name in F2_EXPECT:
        ib(ws, "--job", name)                                    # 프로브 반영 batch-map 저장
    clear_reports(ws)
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID
    r = run_batch_job(ws, ",".join(F2_CLASSES))
    res = surefire(ws)
    expect = {("SettleBatchBlackBoxTest", "happyPath_settle_completes"), ("ArchiveJobBatchBlackBoxTest", "happyPath_archiveJob_completes"),
              ("ArchiveJobBatchBlackBoxTest", "errorPath_archiveJob_badRow_failed"), ("LegacyExportBatchBlackBoxTest", "happyPath_legacyExport_completes")}
    bad = sorted("%s#%s=%s" % (k[0], k[1], res.get(k, ("missing",))[0]) for k in expect if res.get(k, ("missing",))[0] != "pass")
    log(["REQ-530a", "REQ-526a", "REQ-551a", "REQ-550a", "REQ-540a"], "E2E-F2", "F2 tests green (different mains on one batch service)",
        verdict(bad + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1200:])])))
    log(["REQ-521a", "REQ-525d"], "E2E-F2", "StrictExportBatchBlackBoxTest green (overlay_file fallback)", verdict(class_green(res, "StrictExportBatchBlackBoxTest")))
    log(["REQ-530b", "REQ-553a"], "E2E-F2", "archiveJob failure scenario observes exit 1 + STATUS=FAILED",
        verdict([] if res.get(("ArchiveJobBatchBlackBoxTest", "errorPath_archiveJob_badRow_failed"), ("missing",))[0] == "pass" else ["archive failure test not green"]))
    records = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(run_dir.glob("T*.json"))] if run_dir.is_dir() else []
    rec_errs = [] if records and all({"tid", "exit_code", "started_at", "ended_at", "state", "forced", "leak"} <= set(x) for x in records) else ["records=%d" % len(records)]
    log(["REQ-551b"], "E2E-F2", "run records keep 1~3b format + forced/leak", verdict(rec_errs))
    blob = "\n".join(f.read_text(encoding="utf-8") for f in run_dir.glob("*.json")) + r.stdout + r.stderr if run_dir.is_dir() else r.stdout
    pw_evidence = [] if records and r.stdout.strip() else ["no evidence the run executed (records=%d stdout_len=%d)" % (len(records), len(r.stdout.strip()))]
    log(["REQ-523a"], "E2E-F2", "test DB password never in plain text (run records + runner output)", verdict(pw_evidence + ([] if F2_DB["f2"][2] not in blob else ["plain_pass leaked"])))
    execs = list((ws / "docker/jacoco-output").glob("batch-T%s*.exec" % RUN_ID))
    log(["REQ-523b"], "E2E-F2", "JaCoCo exec created alongside -D props", verdict([] if execs else ["no exec"]))
    ov_evidence = [] if (ws / "docker" / "bbtg-overlay").is_dir() else ["overlay root never created — no evidence overlay was used"]
    log(["REQ-524a", "REQ-552b"], "E2E-F2", "legacyExport overlay dir removed", verdict(ov_evidence + overlay_residue(ws)))
    wm = subprocess.run(["curl", "-s", WIREMOCK + "/__admin/requests"], capture_output=True, text=True, timeout=60)
    urls = [x.get("request", {}).get("url", "") for x in (extract_json(wm.stdout).get("requests") or [])]
    log(["REQ-541a", "REQ-525c"], "E2E-F2", "all WireMock requests under /t/<tid>/",
        verdict([] if urls and all(u.startswith("/t/T" + RUN_ID) for u in urls) else ["urls=%s" % urls[:5]]))
    # JVM 옵션 위치(REQ-523a): BatchLauncher 가 실제로 조립한 명령을 본다 — run-batch-job.forms_sys_props 가 만든 sys props 그대로 dry-run
    fprops, fenv, ferrs = load_rbj().forms_sys_props(ws, ws / "docker", RUN_ID, [])     # 비밀이 든 값은 env 로 (spec §18 E-20)
    dtid = "T%sDRY1" % RUN_ID
    dry = sh([java_bin()] + fprops + ["-Dtest.run.id=" + RUN_ID, "-cp", ws / TEST_CLASSES["f2"], "com.example.plain.blackbox.BatchLauncher",
              "--dry-run", dtid, PL + "SettleMain", "settle", "bbtg.tid=" + dtid], ws, timeout=120, env=fenv)
    toks = [t for t in dry.stdout.split("\n") if t]
    jto = next((t for t in toks if t.startswith("ENV JAVA_TOOL_OPTIONS=")), "")     # dry-run: env 줄(마스킹) 먼저, 그다음 argv 토큰
    argv = [t for t in toks if not t.startswith("ENV ")]
    after = argv[argv.index("batch") + 1:] if "batch" in argv else []
    ok_cmd = (not ferrs and "-Dbatch.db.url=jdbc:mysql://db:3306/" in jto and after == [PL + "SettleMain", "settle", "bbtg.tid=" + dtid]
              and not any("-D" in x for x in argv) and "-e" in argv and argv[argv.index("-e") + 1] == "JAVA_TOOL_OPTIONS"
              and F2_DB["f2"][2] not in dry.stdout + " ".join(str(x) for x in fprops))
    log(["REQ-523a"], "E2E-F2", "BatchLauncher-built command: -D only in JAVA_TOOL_OPTIONS env (argv has -e JAVA_TOOL_OPTIONS name only, no DB password), app args = main + job + bbtg.tid",
        verdict([] if ok_cmd else ["errs=%s jto_has_db=%s after=%s rc=%s %s" % (ferrs, "-Dbatch.db.url=" in jto, after, dry.returncode, dry.stderr[-300:])]))
    net = subprocess.run(["docker", "network", "inspect", "-f", "{{.Internal}}", PROJECT["f2"] + "_bbtg-sandbox"], capture_output=True, text=True, timeout=60)
    def tcp(target):                                  # DNS 가 아니라 TCP 연결을 본다 (G-I3) — 1 = 연결 실패, 124 = 5초 시한, 0 = 연결됨
        return compose(ws, "f2", "run", "--rm", "--no-deps", "--label", "bbtg.run=" + RUN_ID, "--entrypoint", "bash", "batch", "-c",
                       "timeout 5 bash -c '</dev/tcp/%s'" % target, timeout=120).returncode
    egress, control = tcp("1.1.1.1/443"), tcp("db/3306")
    cfgp = sh(["docker", "compose", "-f", COMPOSE_FILE, "--profile", "batch", "config", "--format", "json"], ws, timeout=120)   # 실제 compose 모델 (I1)
    model = extract_json(cfgp.stdout)
    bnets = sorted(dig(model, "services", "batch", "networks") or {})
    log(["REQ-526d"], "E2E-F2", "real `docker compose --profile batch config`: batch only on internal bbtg-sandbox",
        verdict([] if cfgp.returncode == 0 and bnets == ["bbtg-sandbox"] and dig(model, "networks", "bbtg-sandbox", "internal") is True
                else ["rc=%s nets=%s %s" % (cfgp.returncode, bnets, cfgp.stderr[-300:])]))
    log(["REQ-526d"], "E2E-F2", "sandbox internal; TCP 1.1.1.1:443 fails (rc 1|124) while db:3306 connects (control); DNS not judged",
        verdict([] if net.stdout.strip() == "true" and egress in (1, 124) and control == 0 else ["internal=%s egress_rc=%s control_rc=%s" % (net.stdout.strip(), egress, control)]))
    log(["REQ-535a"], "E2E-F2", "fixture source untouched", verdict(source_unchanged(ws)))
    # F2b: -Pshaded → runnable_jar
    if EXPECT_RT["f2"]["build"] != "maven":                # 4d --fixture-map: -Pshaded 는 Maven pom 프로필 — 같은 라벨을 SKIP 으로 남긴다 (라벨 집합 불변, R-16)
        why = "SKIP (maven -Pshaded profile only; build=%s)" % EXPECT_RT["f2"]["build"]
        log(["REQ-525d"], "E2E-F2", "after rebuild, run-batch-job refuses stale forms-probe (exit 3, sha256 mismatch)", why)
        log(["REQ-526a"], "E2E-F2", "F2b -Pshaded → runnable_jar, settle green", why)
        return
    b = sh(["mvn", "-q", "-B", "-Pshaded", "-DskipTests", "package"], ws, timeout=1200, env=java_env())
    p2 = sh([sys.executable, SKILLS / "prepare-test-env" / "cli.py", "--path", ".", "--resolve-classpath"], ws, timeout=900, env=java_env())
    rt2 = json.loads((ws / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    (ws / "docker/Dockerfile").write_text(dig(extract_json(p2.stdout), "recipes", "dockerfile_batch_plain") or "", encoding="utf-8")
    (ws / COMPOSE_FILE).write_text(dig(extract_json(p2.stdout), "recipes", "compose_batch_plain") or "", encoding="utf-8")   # runnable_jar 엔트리포인트로 실제 실행 (#21)
    compose(ws, "f2", "build", "batch", timeout=900)
    stale = run_batch_job(ws, "SettleBatchBlackBoxTest")              # 재빌드로 jar 해시가 바뀜 → 이전 프로브 결과로는 실행하지 않는다 (S-I5)
    log(["REQ-525d"], "E2E-F2", "after rebuild, run-batch-job refuses stale forms-probe (exit 3, sha256 mismatch)",
        verdict([] if stale.returncode == 3 and "sha256" in stale.stdout else ["rc=%s %s" % (stale.returncode, stale.stdout[-600:])]))
    pr2 = run_batch_job(ws, "", ["--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS])
    for name in F2_EXPECT:
        ib(ws, "--job", name)
    clear_reports(ws)
    r2 = run_batch_job(ws, "SettleBatchBlackBoxTest")
    ok = b.returncode == 0 and pr2.returncode == 0 and rt2.get("strategy") == "runnable_jar" and rt2.get("entrypoint") == ["java", "-cp", "/bbtg-overlay:/app/app.jar"] and surefire(ws).get(("SettleBatchBlackBoxTest", "happyPath_settle_completes"), ("x",))[0] == "pass"
    log(["REQ-526a"], "E2E-F2", "F2b -Pshaded → runnable_jar, settle green", verdict([] if ok else ["strategy=%s rc=%s %s" % (rt2.get("strategy"), r2.returncode, r2.stdout[-800:])]))


def run_scheduled_job(ws, classes, extra=(), timeout=1800, kind="f6"):
    """kind 의 compose 프로젝트·기본 패키지·앱 DB 로 run-scheduled-job 실행. 4b fixture 의 DB 는 고정 compose 에서 읽는다(compose_db)."""
    db = RES_DB if kind == "f6" else compose_db(ws)
    cmd = [sys.executable, SKILLS / "run-scheduled-job" / "cli.py", "--project-dir", ".", "--docker-compose", COMPOSE_FILE,
           "--project-name", PROJECT[kind], "--base-package", BASE_PKG[kind], "--db-url", db[0], "--db-user", db[1],
           "--db-password", db[2], "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--wiremock-url", WIREMOCK,
           "--run-id", RUN_ID, "--skip-package"]
    if classes:
        cmd += ["--test-classes", classes]
    return sh(cmd + list(extra), ws, timeout=timeout, env=java_env())


def independent_f6(ws) -> list:
    """S-I8: 생성 테스트와 독립된 관측. E2E 가 직접 스키마를 만들고 batch-map 의 인자로 SUT 를 띄워 동거 무력화(REQ-542a)와
    외부 호출 접두(REQ-525c·541a)를 DB·WireMock 에서 직접 센다 — 테스트가 통과했다는 사실을 다시 읽지 않는다."""
    schema, name, tid = "bbtg_e2e_obs_%s" % RUN_ID, "bbtg-%s-obs" % RUN_ID, "OBS%s" % RUN_ID
    bm = json.loads((ws / ".bbtg/artifacts/batch-map/heartbeat-runner-run.json").read_text(encoding="utf-8"))
    errs = []
    try:
        for sql in ("CREATE DATABASE `%s`" % schema, "GRANT ALL ON `%s`.* TO '%s'@'%%'" % (schema, RES_DB[1])):
            r = mysql(ws, "f6", sql)
            if r.returncode != 0:
                return ["obs schema: %s" % r.stderr[-300:]]
        ddl = (ws / "docker/init-db/00-init-schema.sql").read_text(encoding="utf-8")
        compose(ws, "f6", "exec", "-T", "db", "mysql", "-u" + ADMIN_USER, "-p" + ADMIN_PASS, schema, timeout=120, input_text=ddl)
        mysql(ws, "f6", "INSERT INTO purge_queue (created_at) VALUES (NOW(3) - INTERVAL 2 DAY), (NOW(3) - INTERVAL 3 DAY); "
                        "INSERT INTO outbox (payload, status) VALUES ('{\"id\":\"obs\"}', 'PENDING')", schema)
        args = list((bm.get("trigger") or {}).get("overrides") or []) + [
            "--spring.datasource.url=jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % schema, "--partner.base-url=http://wiremock:8080/t/%s" % tid]
        up = compose(ws, "f6", "run", "-d", "--name", name, "--label", "bbtg.run=" + RUN_ID, "scheduled", *args, timeout=300)
        if up.returncode != 0:
            return ["obs run: %s" % (up.stdout + up.stderr)[-400:]]
        time.sleep(30)                                  # cron */5 가 살아 있으면 30초 안에 purge_queue 를 비운다
        purge = mysql(ws, "f6", "SELECT COUNT(*) FROM purge_queue", schema).stdout.split()
        beats = mysql(ws, "f6", "SELECT COUNT(*) FROM heartbeat", schema).stdout.split()
        wm = subprocess.run(["curl", "-s", "-X", "POST", WIREMOCK + "/__admin/requests/count", "-H", "Content-Type: application/json",
                             "-d", json.dumps({"method": "POST", "urlPathPattern": "/t/%s/notify" % tid})], capture_output=True, text=True, timeout=60)
        notify = extract_json(wm.stdout).get("count", 0)
        if purge[-1:] != ["2"]:
            errs.append("purge_queue=%s (CleanupScheduler not disabled)" % purge)
        if not beats or not beats[-1].isdigit() or int(beats[-1]) < 1:
            errs.append("heartbeat=%s" % beats)
        if notify < 1:
            errs.append("WireMock POST /t/%s/notify count=%s" % (tid, notify))
    finally:
        subprocess.run(["docker", "stop", "-t", "10", name], capture_output=True, timeout=60)
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
        mysql(ws, "f6", "DROP DATABASE IF EXISTS `%s`" % schema)
    return errs


def case_f6(ws):
    up = compose(ws, "f6", "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    pre = [run_scheduled_job(ws, "", ["--build-override"]), run_scheduled_job(ws, "", ["--probe-startup"])]
    log(["REQ-532a"], "E2E-F6", "build-override + probe-startup", verdict(["rc=%s %s" % (x.returncode, x.stdout[-600:]) for x in pre if x.returncode != 0]))
    for name in F6A_EXPECT:
        ib(ws, "--resident", name)
    base_before = mysql(ws, "f6", "SELECT (SELECT COUNT(*) FROM heartbeat)+(SELECT COUNT(*) FROM outbox)+(SELECT COUNT(*) FROM metrics_snapshot)", RES_DB[3]).stdout.strip()
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(F6A_CLASSES))
    res = surefire(ws)
    bad = ["%s#%s=%s" % (c, m, res.get((c, m), ("missing",))[0]) for c, ms in F6A_METHODS.items() for m in sorted(ms) if res.get((c, m), ("missing",))[0] != "pass"]
    log(["REQ-532a", "REQ-532b", "REQ-550a", "REQ-551a"], "E2E-F6", "three resident loops observed (+period shrink ≥2)",
        verdict(bad + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1200:])])))
    log(["REQ-542a"], "E2E-F6", "CleanupScheduler effect 0 (asserted inside tests)",
        verdict([] if res.get(("HeartbeatRunnerRunScheduledBlackBoxTest", "periodShrink_run_twice"), ("x",))[0] == "pass" else ["periodShrink not green"]))
    base_after = mysql(ws, "f6", "SELECT (SELECT COUNT(*) FROM heartbeat)+(SELECT COUNT(*) FROM outbox)+(SELECT COUNT(*) FROM metrics_snapshot)", RES_DB[3]).stdout.strip()
    log(["REQ-525a", "REQ-540a", "REQ-540d"], "E2E-F6", "effects only in test schemas, base schema row counts unchanged",
        verdict([] if base_before == base_after and base_before != "" else ["before=%s after=%s" % (base_before, base_after)]))
    log(["REQ-525c", "REQ-541a"], "E2E-F6", "OutboxPoller external call under /t/<tid>/ (asserted inside test)",
        verdict([] if res.get(("OutboxPollerStartScheduledBlackBoxTest", "happyPath_start_observed"), ("x",))[0] == "pass" else ["outbox test not green"]))
    log(["REQ-542a", "REQ-525c", "REQ-541a"], "E2E-F6", "independent: purge_queue untouched (cohabitant disabled), heartbeat written, WireMock POST /t/<tid>/notify ≥ 1",
        verdict(independent_f6(ws)))
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID                  # run-scheduled-job RUNS_DIR (cli.py:42)
    recs = [json.loads(f.read_text(encoding="utf-8")) for f in sorted(run_dir.glob("T*.json"))] if run_dir.is_dir() else []
    log(["REQ-522a", "REQ-595a"], "E2E-F6", "no RUN_ID container left, every run record STOPPED",
        verdict(leaked_containers(RUN_ID) + ["%s=%s" % (x.get("tid"), x.get("state")) for x in recs if x.get("state") != "STOPPED"] + ([] if recs else ["no run records"])))
    for cls, rx, reqs in (("ResidentNotObservedDiagnosticTest", NOT_OBSERVED_RX, ["REQ-532c"]), ("ResidentExitDiagnosticTest", EXITED_RX, ["REQ-553a", "REQ-522b"])):
        clear_reports(ws)
        rr = run_scheduled_job(ws, cls, ["--include-tags", "diagnostic", "--no-coverage"])
        msgs = [v[1] for k, v in surefire(ws).items() if k[0] == cls and v[0] in ("fail", "error")]
        log(reqs, "E2E-F6", "%s fails with %s; no container left" % (cls, rx.pattern),
            verdict(([] if rr.returncode != 0 and any(rx.search(m) for m in msgs) else ["rc=%s msgs=%s" % (rr.returncode, [m[:200] for m in msgs])]) + leaked_containers(RUN_ID)))
    log(["REQ-535a"], "E2E-F6", "fixture source untouched", verdict(source_unchanged(ws)))


# ======================= 4b 케이스 (spec §14.3) =======================

def load_agent_plan():
    """common_lib.agent_plan(스킬 코드, Task 7) — 독립 관측이 launcher 와 같은 agent 설정 바이트를 쓰게 한다."""
    if str(SKILLS) not in sys.path:
        sys.path.insert(0, str(SKILLS))
    from common_lib import agent_plan   # noqa: E402 — 4b 모듈, 없으면 독립 관측이 예외로 FAIL
    return agent_plan


def nonboot_prepare(ws) -> list:
    """비 Boot(F3·F5·F8): prepare-test-env --resolve-classpath → runtime.json (run-scheduled-job 비 Boot 사전 검사가 요구)."""
    p = sh([sys.executable, SKILLS / "prepare-test-env" / "cli.py", "--path", ".", "--resolve-classpath"], ws, timeout=900, env=java_env())
    rt_path = ws / ".bbtg/artifacts/test-env/runtime.json"
    rt = json.loads(rt_path.read_text(encoding="utf-8")) if rt_path.exists() else {}
    return [] if p.returncode == 0 and rt.get("runtime") in ("spring", "plain") and not rt.get("unsupported") else \
        ["prepare-test-env rc=%s runtime.json=%s %s" % (p.returncode, rt, (p.stdout + p.stderr)[-600:])]


def infra_and_agent(ws, kind, boot=False) -> list:
    """케이스 공통 앞부분: compose up db wiremock → --build-agent → (Boot) --build-override → --probe-startup."""
    up = compose(ws, kind, "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    steps = [["--build-agent"]] + ([["--build-override"], ["--probe-startup"]] if boot else [])
    errs = []
    for extra in steps:
        r = run_scheduled_job(ws, "", extra, kind=kind)
        if r.returncode != 0:
            errs.append("%s rc=%s %s" % (extra[0], r.returncode, (r.stdout + r.stderr)[-600:]))
    if not (ws / "docker" / "bbtg-agent" / "build.json").exists():
        errs.append("docker/bbtg-agent/build.json missing after --build-agent")
    return errs


def analyze_all(ws, expect: dict) -> tuple:
    """진입점별 inspect(저장) → ({기대 이름: batch-map}, {기대 이름: 테스트 클래스}). 클래스명은 batch-map pascal_name 그대로."""
    _rc, d, _o = ib(ws, "--list")
    rows = {e["name"]: e for e in d.get("entry_points", [])}
    names, maps, classes = resolve_names(rows, expect), {}, {}
    for want_name, want in expect.items():
        name = names.get(want_name)
        if name is None:
            continue
        _rc, bm, _out = ib(ws, SELECTOR_FLAG[want["kind"]], name)
        if bm:
            maps[want_name] = bm
            if bm.get("pascal_name"):
                classes[want_name] = bm["pascal_name"] + "ScheduledBlackBoxTest"
    return maps, classes


def missing_maps(expect_names, maps, classes) -> list:
    return ["no batch-map/pascal_name for %s" % n for n in expect_names if n not in maps or n not in classes]


def test_sources(ws) -> dict:
    """src/test/java 의 클래스 단순명 → 소스 텍스트."""
    return {p.stem: p.read_text(encoding="utf-8") for p in (ws / "src" / "test" / "java").rglob("*.java")}


def tail_errs(ws) -> tuple:
    """케이스 끝 공통: (소스 무수정 위반, 누수(RUN_ID 컨테이너·agent cfg·overlay))."""
    leaks = leaked_containers(RUN_ID) + ["agent-cfg:%s" % x for x in agent_cfg_residue(ws)] + ["overlay:%s" % x for x in overlay_residue(ws)]
    return source_unchanged(ws), leaks


def run_records(ws) -> list:
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID
    return [json.loads(f.read_text(encoding="utf-8")) for f in sorted(run_dir.glob("T*.json"))] if run_dir.is_dir() else []


def run_blob(ws, r) -> str:
    """run record + 실행기 출력 + surefire 출력 전부 — 로그 문자열 대조용."""
    parts = [r.stdout or "", r.stderr or ""]
    run_dir = ws / ".bbtg/artifacts/batch-runs" / RUN_ID
    if run_dir.is_dir():
        parts += [f.read_text(encoding="utf-8", errors="replace") for f in sorted(run_dir.glob("*")) if f.is_file()]
    for rep_dir in (ws / d for d in REPORT_DIRS):
        if rep_dir.is_dir():
            parts += [f.read_text(encoding="utf-8", errors="replace") for f in sorted(rep_dir.glob("*")) if f.is_file()]
    return "\n".join(parts)


def obs_schema(ws, kind, schema, db) -> list:
    """독립 관측 스키마: 생성 + 앱 사용자 권한 + docker/init-db/*.sql(앱 DDL·Quartz DDL) 적재."""
    for sql in ("CREATE DATABASE `%s`" % schema, "GRANT ALL ON `%s`.* TO '%s'@'%%'" % (schema, db[1])):
        r = mysql(ws, kind, sql)
        if r.returncode != 0:
            return ["obs schema: %s" % r.stderr[-300:]]
    for f in sorted((ws / "docker" / "init-db").glob("*.sql")):
        r = compose(ws, kind, "exec", "-T", "db", "mysql", "-u" + ADMIN_USER, "-p" + ADMIN_PASS, schema, timeout=120,
                    input_text=f.read_text(encoding="utf-8"))
        if r.returncode != 0:
            return ["obs ddl %s: %s" % (f.name, r.stderr[-300:])]
    return []


def obs_jvm_props(bm, schema, db) -> tuple:
    """batch-map overrides[] 의 DB role → -D 목록 (독립 관측은 jvm_sysprop DB 키만 지원 — 아니면 오류)."""
    vals = {"db_url": "jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % schema, "db_user": db[1], "db_password": db[2]}
    props, errs = [], []
    for o in bm.get("overrides") or []:
        if o.get("role") in vals:
            if o.get("via") != "jvm_sysprop":
                errs.append("obs supports jvm_sysprop DB keys only: %s via=%s" % (o.get("key"), o.get("via")))
            else:
                props.append("-D%s=%s" % (o["key"], vals[o["role"]]))
    if not props:
        errs.append("no db override in batch-map (overrides=%s)" % bm.get("overrides"))
    return props, errs


def count(ws, kind, schema, table) -> int:
    out = mysql(ws, kind, "SELECT COUNT(*) FROM `%s`" % table, schema).stdout.split()
    return int(out[-1]) if out and out[-1].isdigit() else -1


def wait_log(name, needle, timeout_s) -> str:
    """컨테이너 로그에 needle 이 나올 때까지(최대 timeout_s) — 로그 전체를 돌려준다."""
    end, text = time.time() + timeout_s, ""
    while time.time() < end:
        p = subprocess.run(["docker", "logs", name], capture_output=True, text=True, timeout=60)
        text = p.stdout + p.stderr
        if needle in text:
            return text
        time.sleep(1)
    return text


def stop_obs(ws, kind, name, schema, cfg=None):
    subprocess.run(["docker", "stop", "-t", "10", name], capture_output=True, timeout=60)
    subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)
    mysql(ws, kind, "DROP DATABASE IF EXISTS `%s`" % schema)
    if cfg is not None and cfg.exists():
        cfg.unlink()


def obs_agent_cfg(ws, bm, tid) -> Path:
    """독립 관측용 agent 설정 — launcher 와 같은 직렬화(agent_plan.serialize), 이름 T<RUN_ID>… 라 누수 검사 대상."""
    d = ws / "docker" / "bbtg-agent-cfg"
    d.mkdir(parents=True, exist_ok=True)
    cfg = d / ("%s.properties" % tid)
    cfg.write_text(load_agent_plan().serialize(bm["agent"]), encoding="utf-8")
    return cfg


def obs_run_nonboot(ws, kind, bm, name, props, cfg=None):
    """비 Boot scheduled 서비스를 직접 띄운다: main FQN 이 앱 인자 첫 값, -D 는 JAVA_TOOL_OPTIONS env(이름만 -e)."""
    jto = list(props)
    vols = []
    if cfg is not None:
        jto.insert(0, "-javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties")
        vols = ["-v", "%s:/bbtg-agent:ro" % (ws / "docker" / "bbtg-agent"), "-v", "%s:/bbtg-agent-cfg.properties:ro" % cfg]
    main_fqn = dig(bm, "launch", "runtime_main", "main")
    return compose(ws, kind, "run", "-d", "--name", name, "--label", "bbtg.run=" + RUN_ID, "-e", "JAVA_TOOL_OPTIONS", *vols,
                   "scheduled", main_fqn, timeout=300, env={"JAVA_TOOL_OPTIONS": " ".join(jto)})


def independent_f3_shared_store(ws, bm_a) -> list:
    """REQ-531c 독립 관측: 직접 만든 스키마로 SUT 를 띄워 schedA/report.dailyReport 만 nudge → report_b 0, report_a ≥ 1.
    대기 = max(observe.window_s, quartz.idle_wait_ms/1000 + 30) (JavaConfig setDataSource 경로는 idleWaitTime 기본 30초)."""
    db = compose_db(ws)
    schema, name = "bbtg_e2e_obsa_%s" % RUN_ID, "bbtg-%s-obsa" % RUN_ID
    idle_ms = dig(bm_a, "quartz", "idle_wait_ms")
    idle_s = int(idle_ms / 1000) if isinstance(idle_ms, (int, float)) else IDLE_WAIT_DEFAULT_S   # 키 없음 = Quartz 기본 30초
    wait_s = max(int(dig(bm_a, "observe", "window_s") or 30), idle_s + 30)
    try:
        errs = obs_schema(ws, "f3", schema, db)
        props, perrs = obs_jvm_props(bm_a, schema, db)
        if errs or perrs:
            return errs + perrs
        up = obs_run_nonboot(ws, "f3", bm_a, name, props)
        if up.returncode != 0:
            return ["obs run: %s" % (up.stdout + up.stderr)[-400:]]
        where = "SCHED_NAME='schedA' AND JOB_GROUP='report' AND JOB_NAME='dailyReport'"
        rows, end = "0", time.time() + 120
        while time.time() < end:                         # 준비 ④: 이번 스키마에 대상 트리거 행(WAITING)
            rows = (mysql(ws, "f3", "SELECT COUNT(*) FROM QRTZ_TRIGGERS WHERE %s AND TRIGGER_STATE='WAITING'" % where, schema).stdout.split() or ["0"])[-1]
            if rows == "1":
                break
            time.sleep(1)
        if rows != "1":
            return ["schedA trigger row not WAITING within 120s (rows=%s)" % rows]
        nudge = mysql(ws, "f3", "UPDATE QRTZ_TRIGGERS SET NEXT_FIRE_TIME = ROUND(UNIX_TIMESTAMP(NOW(3)) * 1000) WHERE %s AND TRIGGER_STATE='WAITING'; "
                                "SELECT ROW_COUNT()" % where, schema).stdout.split()
        if nudge[-1:] != ["1"]:
            return ["nudge updated rows=%s (expected 1)" % nudge]
        time.sleep(wait_s)
        a, b = count(ws, "f3", schema, "report_a"), count(ws, "f3", schema, "report_b")
        return ([] if a >= 1 else ["report_a=%s (schedA job not fired in %ss)" % (a, wait_s)]) + ([] if b == 0 else ["report_b=%s (schedB fired)" % b])
    finally:
        stop_obs(ws, "f3", name, schema)


def independent_f3_purge_agent(ws, bm_p) -> list:
    """REQ-531d: purgeJob(하드코딩 0 0 3 * * ?)을 agent 로 띄워 컨테이너 로그의 quartz fire 신호 + purge_log ≥ 1 을 직접 본다."""
    db = compose_db(ws)
    schema, name, tid = "bbtg_e2e_obsp_%s" % RUN_ID, "bbtg-%s-obsp" % RUN_ID, "T%sOBSP" % RUN_ID
    cfg = None
    try:
        errs = obs_schema(ws, "f3", schema, db)
        props, perrs = obs_jvm_props(bm_p, schema, db)
        if errs or perrs:
            return errs + perrs
        cfg = obs_agent_cfg(ws, bm_p, tid)
        up = obs_run_nonboot(ws, "f3", bm_p, name, props, cfg)
        if up.returncode != 0:
            return ["obs run: %s" % (up.stdout + up.stderr)[-400:]]
        logs = wait_log(name, AGENT_FIRE_RX, 120)
        if AGENT_FIRE_RX not in logs:
            return ["container log lacks %r: %s" % (AGENT_FIRE_RX, logs[-600:])]
        end, n = time.time() + int(dig(bm_p, "observe", "window_s") or 30), 0
        while time.time() < end and n < 1:
            n = count(ws, "f3", schema, "purge_log")
            time.sleep(1)
        return [] if n >= 1 else ["purge_log=%s after agent fire" % n]
    finally:
        stop_obs(ws, "f3", name, schema, cfg)


def readiness_used(blob, stem, kind_value) -> list:
    """REQ-520a·b: launcher 준비 로그에 진입점(batch-map file_stem)과 batch-map readiness.kind 가 함께 찍혔는가.
    병렬 surefire(JUnit 5 CONCURRENT)는 테스트 출력을 다른 클래스 보고서에 붙이므로(Task 17 실측: 다섯 클래스의 준비 줄이 한 XML 에 모임)
    클래스별 보고서가 아니라 실행 전체 출력(run_blob)에서 진입점 토큰으로 찾는다 — kind 와 진입점을 묶어 보므로 이전 대조보다 느슨하지 않다."""
    rx = re.compile(r"readiness=%s, entry=%s\)" % (re.escape(str(kind_value)), re.escape(str(stem))))
    return [] if kind_value and stem and rx.search(blob) else ["%s: readiness kind %r not in launcher output" % (stem, kind_value)]


def per_method_errs(res, cls, per_method) -> list:
    """진단 클래스의 메서드별 기대 — {method: ("pass", None) | ("fail", rx)}. fail 은 failure/error 이면서 메시지가 rx 에 맞아야 한다
    (클래스 안 다른 메서드의 실패 메시지로 통과하지 않게 — task-18 #2)."""
    errs = []
    for m, (want, rx) in sorted(per_method.items()):
        status, msg = res.get((cls, m), ("missing", ""))
        if want == "pass" and status != "pass":
            errs.append("%s#%s=%s (want pass) %s" % (cls, m, status, msg[:200]))
        elif want == "fail" and (status not in ("fail", "error") or not rx.search(msg)):
            errs.append("%s#%s=%s (want fail matching %s) %s" % (cls, m, status, rx.pattern, msg[:200]))
    return errs


def run_diag(ws, kind, cls, rx, also=None, per_method=None) -> list:
    clear_reports(ws)
    # Maven 은 기본 -DexcludedGroups=diagnostic 이라 --include-tags 로 연다. Gradle 은 태그 기본 제외가 없어 --tests 로 고른 진단 클래스가 그대로 돌고,
    # --include-tags 는 Maven 전용이라 exit 3 으로 거부된다(coverage_tools.tag_props) — 4d --fixture-map Gradle variant(Task 23)는 플래그 없이 부른다.
    tags = ["--include-tags", "diagnostic"] if (EXPECT_RT.get(kind) or {}).get("build", "maven") == "maven" else []
    rr = run_scheduled_job(ws, cls, tags + ["--no-coverage"], kind=kind)
    msgs = diag_messages(ws, cls)
    blob = "\n".join(msgs) + run_blob(ws, rr)
    errs = [] if rr.returncode != 0 and any(rx.search(m) for m in msgs) else ["rc=%s msgs=%s" % (rr.returncode, [m[:200] for m in msgs])]
    if per_method is not None:
        errs += per_method_errs(surefire(ws), cls, per_method)
    if also is not None and also not in blob:
        errs.append("%r not in diagnostic output/log" % also)
    return errs + leaked_containers(RUN_ID)


def source_has(src: dict, cls, rx, what) -> list:
    """생성 테스트 소스(클래스 단순명)에 패턴 계약 rx 가 있는가 — green 만으로는 사후 단언 존재를 알 수 없다."""
    text = src.get(cls)
    if text is None:
        return ["%s: test source missing" % cls]
    return [] if rx.search(text) else ["%s: no %s (%s)" % (cls, what, rx.pattern)]


def all_green(res, classes, names, r) -> list:
    return sum((class_green(res, classes.get(n, "?")) for n in names), []) + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1000:])])


def case_f3(ws):
    exp = F4B_EXPECT["spring-quartz-plain"]
    log(["REQ-526a", "REQ-520a"], "E2E-F3", "prepare-test-env --resolve-classpath (runtime=spring)", verdict(nonboot_prepare(ws)))
    log(["REQ-552b", "REQ-531d"], "E2E-F3", "infra up + run-scheduled-job --build-agent", verdict(infra_and_agent(ws, "f3")))
    maps, classes = analyze_all(ws, exp)
    log(["REQ-511d"], "E2E-F3", "five entry points analyzed; test classes from batch-map pascal_name", verdict(missing_maps(exp, maps, classes)))
    base_db = compose_db(ws)[3]
    base_before = mysql(ws, "f3", "SELECT COUNT(*) FROM settle_result", base_db).stdout.strip()
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(classes[n] for n in exp if n in classes), kind="f3")
    res, src = surefire(ws), test_sources(ws)
    c = classes.get
    settle = class_green(res, c(SQ_SETTLE, "?"), "quartzProperty_")
    settle += [] if "assertFiredWithin(" in src.get(c(SQ_SETTLE, "?"), "") else ["settle test lacks assertFiredWithin("]
    log(["REQ-531e", "REQ-525b"], "E2E-F3", "settleJob override path green + assertFiredWithin inside test", verdict(settle))
    archive = class_green(res, c(SQ_ARCHIVE, "?"), "quartzNudge_")
    archive += [] if "firedTriggers(" in src.get(c(SQ_ARCHIVE, "?"), "") else ["archive test lacks firedTriggers(schedName)"]
    log(["REQ-531a"], "E2E-F3", "archiveJob nudge green + test uses firedTriggers(schedName) (row count = 1 is a launcher selftest concern)", verdict(archive))
    purge = class_green(res, c(SQ_PURGE, "?"), "quartzAgent_")
    if AGENT_FIRE_RX not in run_blob(ws, r):          # 테스트가 run record 에 로그 tail 을 남기지 않으면 직접 띄워 확인
        purge += independent_f3_purge_agent(ws, maps[SQ_PURGE]) if SQ_PURGE in maps else ["no purge batch-map"]
    log(["REQ-531d"], "E2E-F3", "purgeJob agent green (hardcoded 0 0 3 * * ?) + %r" % AGENT_FIRE_RX, verdict(purge))
    shared = class_green(res, c(SQ_SCHED_A, "?"), "quartzNudge_") + class_green(res, c(SQ_SCHED_B, "?"), "quartzNudge_")
    shared += independent_f3_shared_store(ws, maps[SQ_SCHED_A]) if SQ_SCHED_A in maps else ["no schedA batch-map"]
    log(["REQ-531c", "REQ-531a"], "E2E-F3", "schedA/schedB green; independent: nudge schedA only → report_a ≥ 1, report_b = 0", verdict(shared))
    log(["REQ-536a", "REQ-553a"], "E2E-F3", "settleJob failure scenario green (rollback, error row, no external call)",
        verdict(class_green(res, c(SQ_SETTLE, "?"), need=(FAIL_METHOD_RX,))))
    ready, blob = [], run_blob(ws, r)
    for n in exp:
        ready += readiness_used(blob, maps[n].get("file_stem"), dig(maps[n], "readiness", "kind")) if n in maps else ["%s: no batch-map" % n]
    log(["REQ-520a", "REQ-520b"], "E2E-F3", "launcher used batch-map readiness.kind per entry point", verdict(ready))
    cohab = all_green(res, classes, exp, r) + sum((source_has(src, c(n, "?"), COHAB_ZERO_RX, "cohabitant effect-0 post-assertion") for n in exp), [])
    log(["REQ-542a"], "E2E-F3", "cohabitant jobs effect 0: every test source has the post-assertion (COHAB_ZERO_RX) and all classes green", verdict(cohab))
    base_after = mysql(ws, "f3", "SELECT COUNT(*) FROM settle_result", base_db).stdout.strip()
    log(["REQ-540a", "REQ-540d"], "E2E-F3", "base schema settle_result unchanged (effects only in test schemas)",
        verdict([] if base_before == base_after and base_before != "" else ["before=%s after=%s" % (base_before, base_after)]))
    # 진단 2종. 준비 시한은 예제 준비 단계처럼 inspect-batch --readiness-timeout <selector>=10 으로 줄인다(기본 120초를 기다리지 않음)
    ib(ws, "--quartz", F3_DIAG_SELECTOR, "--readiness-marker", "%s=bbtg-e2e-marker-never-printed" % F3_DIAG_SELECTOR,
       "--readiness-timeout", "%s=10" % F3_DIAG_SELECTOR)
    try:
        log(["REQ-520e", "REQ-553a"], "E2E-F3", "ReadinessTimeoutDiagnosticTest: missing marker → 'SUT readiness timeout' + 'Full thread dump'; no container left",
            verdict(run_diag(ws, "f3", "ReadinessTimeoutDiagnosticTest", READINESS_TIMEOUT_RX, also="Full thread dump")))
    finally:
        readiness_file = ws / ".bbtg" / "forms-readiness.json"
        if readiness_file.exists():
            readiness_file.unlink()
        ib(ws, "--quartz", F3_DIAG_SELECTOR)                     # 원래 readiness(log_literal)로 batch-map 복원
    log(["REQ-520d", "REQ-553a"], "E2E-F3", "StartupFailedDiagnosticTest: bad DB credentials → 'SUT startup failed'; no container left",
        verdict(run_diag(ws, "f3", "StartupFailedDiagnosticTest", STARTUP_FAILED_RX)))
    unchanged, leaks = tail_errs(ws)
    log(["REQ-535a"], "E2E-F3", "fixture source untouched", verdict(unchanged))
    log(["REQ-595a", "REQ-522a"], "E2E-F3", "no RUN_ID container, no docker/bbtg-agent-cfg/T<RUN_ID>*, no docker/bbtg-overlay/T<RUN_ID>*; run records STOPPED",
        verdict(leaks + ["%s=%s" % (x.get("tid"), x.get("state")) for x in run_records(ws) if x.get("state") != "STOPPED"]))


def sandbox_tcp(ws, kind, service, target) -> int:
    """DNS 가 아니라 TCP 연결을 본다 (4a G-I3) — 1 = 연결 실패, 124 = 5초 시한, 0 = 연결됨."""
    return compose(ws, kind, "run", "--rm", "--no-deps", "--label", "bbtg.run=" + RUN_ID, "--entrypoint", "bash", service, "-c",
                   "timeout 5 bash -c '</dev/tcp/%s'" % target, timeout=120).returncode


def sandbox_errs(ws, kind, service) -> list:
    net = subprocess.run(["docker", "network", "inspect", "-f", "{{.Internal}}", PROJECT[kind] + "_bbtg-sandbox"], capture_output=True, text=True, timeout=60)
    egress, control = sandbox_tcp(ws, kind, service, "1.1.1.1/443"), sandbox_tcp(ws, kind, service, "db/3306")
    return [] if net.stdout.strip() == "true" and egress in (1, 124) and control == 0 else \
        ["internal=%s egress_rc=%s control_rc=%s" % (net.stdout.strip(), egress, control)]


def case_f5(ws):
    exp = F4B_EXPECT["java-quartz"]
    log(["REQ-526a", "REQ-520a"], "E2E-F5", "prepare-test-env --resolve-classpath (runtime=plain)", verdict(nonboot_prepare(ws)))
    log(["REQ-552b", "REQ-531d"], "E2E-F5", "infra up + run-scheduled-job --build-agent", verdict(infra_and_agent(ws, "f5")))
    maps, classes = analyze_all(ws, exp)
    errs = missing_maps(exp, maps, classes)
    ledger_vias = {(o.get("role"), o.get("via")) for o in (maps.get(JQ_LEDGER) or {}).get("overrides") or []}
    errs += [] if ledger_vias and all(v == "overlay_file" for _r, v in ledger_vias) else ["ledger overrides via=%s (want overlay_file)" % sorted(ledger_vias)]
    log(["REQ-504d2", "REQ-512b", "REQ-521a"], "E2E-F5", "heartbeat/ledger analyzed; ledger overrides via=overlay_file (quartz-jdbc.properties)", verdict(errs))
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(classes[n] for n in exp if n in classes), kind="f5")
    res, src = surefire(ws), test_sources(ws)
    c = classes.get
    log(["REQ-531d", "REQ-512a"], "E2E-F5", "heartbeatJob agent green (start() before scheduleJob)", verdict(class_green(res, c(JQ_HB, "?"), "quartzAgent_")))
    ov_evidence = [] if (ws / "docker" / "bbtg-overlay").is_dir() else ["overlay root never created — no evidence overlay was used"]
    log(["REQ-531a", "REQ-524a"], "E2E-F5", "ledgerJob nudge green (via=overlay_file) + overlay dir removed",
        verdict(class_green(res, c(JQ_LEDGER, "?"), "quartzNudge_") + ov_evidence + overlay_residue(ws)))
    log(["REQ-536a", "REQ-553a"], "E2E-F5", "ledgerJob failure scenario green", verdict(class_green(res, c(JQ_LEDGER, "?"), need=(FAIL_METHOD_RX,))))
    cohab = all_green(res, classes, exp, r) + sum((source_has(src, c(n, "?"), COHAB_ZERO_RX, "cohabitant effect-0 post-assertion") for n in exp), [])
    log(["REQ-540a", "REQ-542a"], "E2E-F5", "all F5 tests green; each test source asserts the paused cohabitant's effect 0 (COHAB_ZERO_RX)", verdict(cohab))
    log(["REQ-526d"], "E2E-F5", "sandbox internal; TCP 1.1.1.1:443 fails (rc 1|124) while db:3306 connects (control)", verdict(sandbox_errs(ws, "f5", "scheduled")))
    unchanged, leaks = tail_errs(ws)
    log(["REQ-535a"], "E2E-F5", "fixture source untouched", verdict(unchanged))
    log(["REQ-595a"], "E2E-F5", "no RUN_ID container, agent cfg or overlay left", verdict(leaks))


def wm_requests() -> list:
    wm = subprocess.run(["curl", "-s", WIREMOCK + "/__admin/requests"], capture_output=True, text=True, timeout=60)
    return [x.get("request", {}).get("url", "") for x in (extract_json(wm.stdout).get("requests") or [])]


def independent_f7_audit(ws, bm) -> list:
    """REQ-533c: AuditTimer(하드코딩 10분)를 agent 로 직접 띄워, agent applied 뒤 W_R=30초 동안 audit_log 증가가 정확히 1."""
    db = compose_db(ws)
    schema, name, tid = "bbtg_e2e_obsx_%s" % RUN_ID, "bbtg-%s-obsx" % RUN_ID, "T%sOBSX" % RUN_ID
    cfg = None
    try:
        errs = obs_schema(ws, "f7", schema, db)
        if errs:
            return errs
        cfg = obs_agent_cfg(ws, bm, tid)
        args = list((bm.get("trigger") or {}).get("overrides") or []) + ["--spring.datasource.url=jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % schema,
                                                                       "--partner.base-url=http://wiremock:8080/t/%s" % tid]
        up = compose(ws, "f7", "run", "-d", "--name", name, "--label", "bbtg.run=" + RUN_ID, "-e", "JAVA_TOOL_OPTIONS",
                     "-v", "%s:/bbtg-agent:ro" % (ws / "docker" / "bbtg-agent"), "-v", "%s:/bbtg-agent-cfg.properties:ro" % cfg,
                     "scheduled", *args, timeout=300, env={"JAVA_TOOL_OPTIONS": "-javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties"})
        if up.returncode != 0:
            return ["obs run: %s" % (up.stdout + up.stderr)[-400:]]
        site_ids = [x.get("id") for x in dig(bm, "agent", "sites") or [] if x.get("role") == "target" and x.get("action") == "fire"]
        if len(site_ids) != 1:
            return ["AuditTimer batch-map agent target fire sites=%s (want exactly 1)" % site_ids]
        needle = "BBTG_AGENT applied site=%s " % site_ids[0]      # 동거 suppress 사이트의 applied 줄로 창을 시작하지 않는다
        logs = wait_log(name, needle, 180)
        if needle not in logs:
            return ["agent applied signal for %s missing: %s" % (site_ids[0], logs[-600:])]
        time.sleep(30)                                    # W_R = 30초 (fixture observe.window_s)
        n = count(ws, "f7", schema, "audit_log")
        return [] if n == 1 else ["audit_log=%s in W_R (want exactly 1 — agent must not change the 10-minute period)" % n]
    finally:
        stop_obs(ws, "f7", name, schema, cfg)


def neg_copy(dirname, tag) -> list:
    """검증 사본(tests/validate-fixtures/<dirname>) → check-test-code 가 tag 위반을 낸다. 사본에 batch-map 이 없으면
    springboot-executor PollService 를 새로 분석한 batch-map 을 쓴다(rf3·rf4 사본은 PollService 테스트 기반 — Task 5)."""
    d = REPO / "tests" / "validate-fixtures" / dirname
    javas = sorted(d.glob("**/*.java")) if d.is_dir() else []
    if not javas:
        return ["%s: no java file" % dirname]
    bms = sorted(d.glob("**/*.json"))
    bm = bms[0] if bms else _fresh_maps(SBX, "--executor", [SBX_POLL]) / "poll-service-start.json"
    c = sh([sys.executable, SKILLS / "check-test-code" / "cli.py", "--profile", "scheduled", "--batch-map", bm, "--java-file", javas[0],
            "--internal-package", "com.example"], REPO)
    return [] if c.returncode != 0 and tag in c.stdout else ["%s rc=%s %s" % (tag, c.returncode, c.stdout[-300:])]


def case_f7(ws):
    exp = F4B_EXPECT["springboot-executor"]
    log(["REQ-552b", "REQ-532a"], "E2E-F7", "infra up + --build-agent + --build-override + --probe-startup", verdict(infra_and_agent(ws, "f7", boot=True)))
    supported = [SBX_POLL, SBX_AUDIT, SBX_REPORT, SBX_METRICS]
    maps, classes = analyze_all(ws, {n: exp[n] for n in supported})
    log(["REQ-514a", "REQ-514b", "REQ-514c", "REQ-514d"], "E2E-F7", "four supported F7 entry points analyzed", verdict(missing_maps(supported, maps, classes)))
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(classes[n] for n in supported if n in classes), kind="f7")
    res = surefire(ws)
    c = classes.get
    poll_urls = [u for u in wm_requests() if re.match(POLL_URL_RX % RUN_ID, u)]
    log(["REQ-533a", "REQ-541a", "REQ-525c"], "E2E-F7", "PollService override green + external call under /t/<tid>/poll",
        verdict(class_green(res, c(SBX_POLL, "?"), "executorProperty_") + ([] if poll_urls else ["no WireMock request matching %s" % (POLL_URL_RX % RUN_ID)])))
    audit = class_green(res, c(SBX_AUDIT, "?"), "executorAgent_")
    audit += independent_f7_audit(ws, maps[SBX_AUDIT]) if SBX_AUDIT in maps else ["no AuditTimer batch-map"]
    log(["REQ-533b", "REQ-533c"], "E2E-F7", "AuditTimer agent green + independent: exactly 1 run of the 10-minute Timer in W_R=30s", verdict(audit))
    log(["REQ-533b", "REQ-514c"], "E2E-F7", "ReportScheduler (TaskScheduler hardcoded cron) agent green", verdict(class_green(res, c(SBX_REPORT, "?"), "executorAgent_")))
    log(["REQ-533a", "REQ-514d"], "E2E-F7", "MetricsConfig (Environment.getProperty) override green",
        verdict(class_green(res, c(SBX_METRICS, "?"), "executorProperty_") + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1000:])])))
    _rc, tick, _o = ib(ws, "--executor", SBX_TICK)
    log(["REQ-514c", "REQ-503a"], "E2E-F7", "TickConfig hardcoded SchedulingConfigurer → trigger_unavailable: in batch-map",
        verdict([] if tick.get("generation") == "unsupported" and any(x.startswith("trigger_unavailable:") for x in reasons_of(tick)) else [reasons_of(tick)]))
    log(["REQ-552a", "REQ-541a"], "E2E-F7", "R-F3 negative copy (rf3-invalid) → check-test-code [R-F3]", verdict(neg_copy("rf3-invalid", "[R-F3]")))
    unchanged, leaks = tail_errs(ws)
    log(["REQ-535a"], "E2E-F7", "fixture source untouched", verdict(unchanged))
    log(["REQ-595a"], "E2E-F7", "no RUN_ID container, agent cfg or overlay left", verdict(leaks))


def case_f8(ws):
    exp = F4B_EXPECT["java-executor"]
    log(["REQ-526a", "REQ-520a"], "E2E-F8", "prepare-test-env --resolve-classpath (runtime=plain)", verdict(nonboot_prepare(ws)))
    log(["REQ-552b", "REQ-533b"], "E2E-F8", "infra up + run-scheduled-job --build-agent", verdict(infra_and_agent(ws, "f8")))
    main_names = [JX_MAIN[k] for k in range(1, 8)]
    maps, classes = analyze_all(ws, exp)
    errs = missing_maps(list(exp), maps, classes)
    for k, via in ((1, "jvm_sysprop"), (2, "env"), (3, "overlay_file")):
        vias = {o.get("via") for o in (maps.get(JX_MAIN[k]) or {}).get("overrides") or [] if o.get("role") == "schedule"}
        if vias != {via}:
            errs.append("Main#main@%d schedule override via=%s (want %s)" % (k, sorted(v or "" for v in vias), via))
    log(["REQ-515a", "REQ-515b", "REQ-521a"], "E2E-F8", "eight entry points analyzed; schedule via jvm_sysprop/env/overlay_file for @1/@2/@3", verdict(errs))
    jdir = ws / "docker" / "jacoco-output"
    exec_before = {p.name for p in jdir.glob("*.exec")} if jdir.is_dir() else set()
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(classes[n] for n in main_names if n in classes), kind="f8")
    res, src = surefire(ws), test_sources(ws)
    c = classes.get
    via3 = sum((class_green(res, c(JX_MAIN[k], "?"), "executorProperty_") for k in (1, 2, 3)), [])
    log(["REQ-521a", "REQ-524b", "REQ-533a"], "E2E-F8", "via jvm_sysprop/env/overlay_file tests green (Main#main@1..3)", verdict(via3))
    cleanup = class_green(res, c(JX_MAIN[4], "?"), "executorAgent_")
    wm = subprocess.run(["curl", "-s", "-X", "POST", WIREMOCK + "/__admin/requests/count", "-H", "Content-Type: application/json",
                         "-d", json.dumps({"method": "ANY", "url": "/cleanup"})], capture_output=True, text=True, timeout=60)
    n_cleanup = extract_json(wm.stdout).get("count", 0)
    cleanup += [] if n_cleanup >= 1 else ["WireMock /cleanup (no prefix) count=%s" % n_cleanup]
    lock_src = src.get(c(JX_MAIN[4], "?"), "")
    cleanup += [] if "@ResourceLock" in lock_src and '"%s"' % WM_LOCK_KEY in lock_src else ["test class lacks @ResourceLock(\"%s\")" % WM_LOCK_KEY]
    log(["REQ-541b", "REQ-533b"], "E2E-F8", "Main#main@4 agent Timer green + hardcoded http://legacy-partner:8080/cleanup reached WireMock alias + @ResourceLock key",
        verdict(cleanup))
    log(["REQ-536b"], "E2E-F8", "Main#main@5 STPE exception: control + failure scenario green",
        verdict(class_green(res, c(JX_MAIN[5], "?"), need=(CONTROL_METHOD_RX, FAIL_METHOD_RX))))
    pair_methods = [m for (cl, m) in res if cl in (c(JX_MAIN[6]), c(JX_MAIN[7]))]
    pair = class_green(res, c(JX_MAIN[6], "?")) + class_green(res, c(JX_MAIN[7], "?"))
    pair += [] if any(CONTROL_METHOD_RX.search(m) for m in pair_methods) and any(FAIL_METHOD_RX.search(m) for m in pair_methods) else \
        ["no control+failure methods in @6/@7 classes: %s" % sorted(pair_methods)]
    log(["REQ-536c"], "E2E-F8", "Main#main@6/@7 same Timer: control + failure scenario green", verdict(pair))
    log(["REQ-533b"], "E2E-F8", "all Main#main@1..7 tests green", verdict(all_green(res, classes, main_names, r)))
    execs = sorted({p.name for p in jdir.glob(JACOCO_EXEC_GLOB % RUN_ID)} - exec_before) if jdir.is_dir() else []
    log(["REQ-523b"], "E2E-F8", "JaCoCo exec created with bbtg agent attached", verdict([] if execs else ["no new docker/jacoco-output/" + JACOCO_EXEC_GLOB % RUN_ID]))
    ign = c(JX_IGNORE, "IgnoreMainMainScheduledBlackBoxTest")
    log(["REQ-525b", "REQ-553a"], "E2E-F8", "IgnoreMain (diagnostic): executorProperty_tick pass, periodShrink_tick fails with the launcher's 'override not effective: only N of M effects'",
        verdict(run_diag(ws, "f8", ign, PERIOD_NOT_EFFECTIVE_RX,
                         per_method={"executorProperty_tick": ("pass", None), "periodShrink_tick": ("fail", PERIOD_NOT_EFFECTIVE_RX)})))
    unchanged, leaks = tail_errs(ws)
    log(["REQ-535a"], "E2E-F8", "fixture source untouched", verdict(unchanged))
    log(["REQ-595a"], "E2E-F8", "no RUN_ID container, agent cfg or overlay left", verdict(leaks))


def case_f10(ws):
    exp = F4B_EXPECT["forms-mixed"]
    log(["REQ-552b"], "E2E-F10", "infra up + --build-agent + --build-override + --probe-startup", verdict(infra_and_agent(ws, "f10", boot=True)))
    sp = ws / ".bbtg" / "artifacts" / "test-env" / "scheduled-startup.json"
    probe = json.loads(sp.read_text(encoding="utf-8")) if sp.is_file() else {}
    seed_keys = ("injection_ok", "launcher_class", "loader_path")             # E2E-F11 계획 대조 seed(F11_STARTUP_PROBE) 가 실측과 같은가 (task-19 #6)
    log(["SELF"], "E2E-F10", "real --probe-startup scheduled-startup.json %s = F11_STARTUP_PROBE['f10'] seed" % "/".join(seed_keys),
        verdict([] if probe and all(probe.get(k) == F11_STARTUP_PROBE["f10"][k] for k in seed_keys) else
                ["probe %s != seed %s" % ({k: probe.get(k) for k in seed_keys}, {k: F11_STARTUP_PROBE["f10"][k] for k in seed_keys})]))
    errs, _maps = check_4b_fixture(ws, exp)
    log(["REQ-502b", "REQ-542b", "REQ-542c"], "E2E-F10",
        "forms-mixed verdicts: LedgerPoller/LedgerLoop coexisting_conflict:, StatsPoller/AuditPoller cohabitants_uncontrolled=[CleanupJob#purge, LedgerLoop#init], "
        "CleanupJob agent + cohabitants_uncontrolled=[LedgerLoop#init]", verdict(errs))
    targets = [MIX_CLEANUP, MIX_STATS]
    maps, classes = analyze_all(ws, {n: exp[n] for n in targets})
    clear_reports(ws)
    r = run_scheduled_job(ws, ",".join(classes[n] for n in targets if n in classes), kind="f10")
    res, src = surefire(ws), test_sources(ws)
    log(["REQ-542a"], "E2E-F10", "CleanupJob (invoke path + bbtg agent) green + source asserts suppressed F7 cohabitants' effect 0 incl. the 0s-delay AuditPoller (mix_audit)",
        verdict(missing_maps([MIX_CLEANUP], maps, classes) + class_green(res, classes.get(MIX_CLEANUP, "?"))
                + source_has(src, classes.get(MIX_CLEANUP, "?"), COHAB_ZERO_RX, "cohabitant effect-0 post-assertion")
                + source_has(src, classes.get(MIX_CLEANUP, "?"), AUDIT_ZERO_RX, "mix_audit (AuditPoller) effect-0 post-assertion")))
    log(["REQ-542c"], "E2E-F10", "StatsPoller test green + source asserts target delta over baseline (DELTA_RX)",
        verdict(missing_maps([MIX_STATS], maps, classes) + all_green(res, classes, [MIX_STATS], r)
                + source_has(src, classes.get(MIX_STATS, "?"), DELTA_RX, "baseline-delta assertion")))
    unchanged, leaks = tail_errs(ws)
    log(["REQ-535a"], "E2E-F10", "fixture source untouched", verdict(unchanged))
    log(["REQ-595a"], "E2E-F10", "no RUN_ID container, agent cfg or overlay left", verdict(leaks))


# ======================= 4c 케이스 E2E-F9 (spec §12.2, 앱별 분할 — F-I3 Ruling) =======================
# 순서(앱별, 직렬): 작업공간 준비(fixture + 고정 예제, mvn package) → compose up db wiremock → prepare-test-env --resolve-classpath
# → (상주형) run-scheduled-job --build-agent / (1회 실행형) run-batch-job --probe-forms → inspect --list + --cron-main … --fire-lead <sel>=10
# → run-scheduled-job / run-batch-job → surefire 대조 → 독립 관측 → 진단 → 소스 무수정 → 누수.
# 독립 관측 컨테이너(S-I7)는 모두 f9_docker_run(라벨 bbtg.run=<RUN_ID>, 이름 bbtg-e2e-f9-<app>-<RUN_ID>-<n>)으로만 띄운다 — --self-check 가 정적으로 검사한다.

def f9_app(key) -> str:
    return next(a for a, k in F9_KEY.items() if k == key)


def f9_case(key) -> str:
    return "E2E-" + key.upper()


def f9_analyze(ws, key) -> tuple:
    """--list(저장) + 진입점별 --cron-main <name> --fire-lead <name>=10(저장) → (errs, {이름: batch-map}, {이름: 테스트 클래스})."""
    expect = F4C_EXPECT[f9_app(key)]
    errs, maps = check_4c_app(ws, expect, save=True, fire_lead=True)
    classes = {n: bm["pascal_name"] + F9_CLASS_SUFFIX.get(bm.get("lifecycle"), "?") for n, bm in maps.items() if bm.get("pascal_name")}
    errs += missing_maps(expect, maps, classes)
    return errs, maps, classes


def f9_run_sched(ws, key, classes, extra=()):
    """JUnit 병렬은 4b 규칙대로 끈다(--batch-parallelism 1) — 앱별 compose 프로젝트·DB."""
    return run_scheduled_job(ws, classes, ["--batch-parallelism", "1"] + list(extra), kind=key)


def f9_window(bm) -> int:
    return int(dig(bm, "observe", "window_s") or 100)


def f9_obs_overrides(ws, bm, schema, db, tid) -> tuple:
    """batch-map overrides[] 의 DB·외부 URL role → (-D 목록, {classpath 파일: {key: value}}, {env: value}, errs).
    독립 관측은 launcher 와 같은 채널을 쓴다(jvm_sysprop → JAVA_TOOL_OPTIONS, overlay_file → /bbtg-overlay 의 파일 사본, env → -e)."""
    vals = {"db_url": "jdbc:mysql://db:3306/%s?connectionTimeZone=UTC" % schema, "db_user": db[1], "db_password": db[2],
            "base_url": "http://wiremock:8080/t/%s" % tid}
    props, files, envs, errs = [], {}, {}, []
    for o in bm.get("overrides") or []:
        role, via, key = o.get("role"), o.get("via"), o.get("key")
        if role not in vals:
            continue
        if via == "jvm_sysprop":
            props.append("-D%s=%s" % (key, vals[role]))
        elif via == "overlay_file" and (o.get("source") or {}).get("file"):
            files.setdefault(o["source"]["file"], {})[key] = vals[role]
        elif via == "env":
            envs[key] = vals[role]
        else:
            errs.append("obs: unsupported override %s via=%s source=%s" % (key, via, o.get("source")))
    if not any(o.get("role") == "db_url" for o in bm.get("overrides") or []):
        errs.append("no db_url override in batch-map (overrides=%s)" % bm.get("overrides"))
    return props, files, envs, errs


def f9_overlay(ws, tid, files) -> Path:
    """overlay_file 재정의 → docker/bbtg-overlay/<tid>/<file> (원본 classpath 파일 사본에서 키만 바꾼다). 없으면 None."""
    if not files:
        return None
    d = ws / "docker" / "bbtg-overlay" / tid
    d.mkdir(parents=True, exist_ok=True)
    for name, kv in files.items():
        src = ws / "src" / "main" / "resources" / name
        lines, seen = [], set()
        for line in (src.read_text(encoding="utf-8").splitlines() if src.exists() else []):
            k = line.split("=", 1)[0].strip()
            if "=" in line and k in kv:
                lines.append("%s=%s" % (k, kv[k]))
                seen.add(k)
            else:
                lines.append(line)
        lines += ["%s=%s" % (k, v) for k, v in kv.items() if k not in seen]
        (d / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return d


def f9_entrypoint(ws) -> list:
    rt_path = ws / ".bbtg/artifacts/test-env/runtime.json"
    rt = json.loads(rt_path.read_text(encoding="utf-8")) if rt_path.exists() else {}
    return list(rt.get("entrypoint") or ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"])


def f9_docker_run(ws, key, n, main_fqn, jto, envs=None, overlay=None, cfg=None, service="scheduled"):
    """S-I7: 독립 관측 컨테이너 — docker run --rm --label bbtg.run=<RUN_ID> --name bbtg-e2e-f9-<app>-<RUN_ID>-<n>. 이미지 = compose 가 만든
    <project>-<service>, 네트워크 = <project>_bbtg-sandbox(내부). -D 는 JAVA_TOOL_OPTIONS env 로(이름만 -e — REQ-523a). → (컨테이너 이름, CompletedProcess)."""
    DOCKER_USED["on"] = True
    name = "%s-%d" % (PROJECT[key], n)
    opts = list(jto)
    vols = []
    if cfg is not None:
        opts.insert(0, "-javaagent:/bbtg-agent/bbtg-agent.jar=/bbtg-agent-cfg.properties")
        vols += ["-v", "%s:/bbtg-agent:ro" % (ws / "docker" / "bbtg-agent"), "-v", "%s:/bbtg-agent-cfg.properties:ro" % cfg]
    if overlay is not None:
        vols += ["-v", "%s:/bbtg-overlay:ro" % overlay]
    ep = f9_entrypoint(ws)
    env_names = []
    for k in sorted(envs or {}):
        env_names += ["-e", k]
    cmd = ["docker", "run", "-d", "--rm", "--label", "bbtg.run=" + RUN_ID, "--name", name, "--network", PROJECT[key] + "_bbtg-sandbox",
           "-e", "TZ=UTC", "-e", "JAVA_TOOL_OPTIONS", *env_names, *vols, "--entrypoint", ep[0], "%s-%s" % (PROJECT[key], service), *ep[1:], main_fqn]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=300, env={**os.environ, "JAVA_TOOL_OPTIONS": " ".join(opts), **(envs or {})})
    return name, p


def f9_stop(ws, key, st):
    """독립 관측 정리(finally): 컨테이너(이름 = 이 세션 RUN_ID) 정지·삭제, 관측 스키마 DROP, agent cfg·overlay 삭제 — st 에 기록된 것만."""
    subprocess.run(["docker", "stop", "-t", "10", st["name"]], capture_output=True, timeout=60)
    subprocess.run(["docker", "rm", "-f", st["name"]], capture_output=True, timeout=60)
    mysql(ws, key, "DROP DATABASE IF EXISTS `%s`" % st["schema"])
    if st.get("cfg") is not None and st["cfg"].exists():
        st["cfg"].unlink()
    if st.get("overlay") is not None:
        shutil.rmtree(st["overlay"], ignore_errors=True)


def f9_wait_count(ws, key, schema, table, at_least, timeout_s) -> int:
    end, n = time.time() + timeout_s, count(ws, key, schema, table)
    while time.time() < end and n < at_least:
        time.sleep(1)
        n = count(ws, key, schema, table)
    return n


def f9_obs_state(key, n) -> dict:
    """독립 관측 자원 이름(정리 대상)을 기동 전에 정한다 — 호출자는 이것을 만든 뒤 try 안에서 f9_obs_start 를 부르고 finally 에서 f9_stop(st) (#8)."""
    return {"n": n, "name": "%s-%d" % (PROJECT[key], n), "schema": "bbtg_e2e_f9obs%d_%s" % (n, RUN_ID), "tid": "T%sobs%d" % (RUN_ID, n),
            "cfg": None, "overlay": None}


def f9_obs_start(ws, key, bm, st, agent=True) -> list:
    """독립 관측 공통 앞부분: 관측 스키마(앱 DDL 적재) + 재정의 + (agent) batch-map agent 설정(launcher 와 같은 직렬화) + 컨테이너 기동.
    만든 자원은 만드는 즉시 st 에 기록한다(예외·시한 초과에도 finally 의 f9_stop 이 지운다). → errs."""
    db = compose_db(ws)
    errs = obs_schema(ws, key, st["schema"], db)
    props, files, envs, oerrs = f9_obs_overrides(ws, bm, st["schema"], db, st["tid"])
    if errs or oerrs:
        return errs + oerrs
    st["overlay"] = f9_overlay(ws, st["tid"], files)
    if agent:
        st["cfg"] = obs_agent_cfg(ws, bm, st["tid"])
    build = compose(ws, key, "build", "scheduled", timeout=900)
    if build.returncode != 0:
        return ["compose build scheduled: %s" % (build.stdout + build.stderr)[-400:]]
    _name, up = f9_docker_run(ws, key, st["n"], dig(bm, "launch", "runtime_main", "main"), props, envs, st["overlay"], st["cfg"])
    return [] if up.returncode == 0 else ["obs docker run: %s" % (up.stdout + up.stderr)[-400:]]


def f9_once_cohab_verdict(target, total, cohab_counts) -> tuple:
    """REQ-533c·542a 판정(순수 함수 — self-check 음성 표본 대상): 대상 총 효과 == 1, 동거 효과 테이블은 모두 0 (조회 실패 -1 도 실패)."""
    once = [] if total == 1 else ["%s=%s in %ss after first effect (want exactly 1 — agent must not change the original period)" % (target, total, EXACT_ONCE_S)]
    cohab = ["%s=%s after %ss (cohabitant not neutralized)" % (t, c, COHAB_OBS_S) for t, c in sorted(cohab_counts.items()) if c != 0]
    return once, cohab


def independent_f9_fire(ws, key, bm, n, target, cohabs) -> tuple:
    """REQ-534b·533c + REQ-542a 독립 관측: 하드코딩 대상(원래 주기 > W_R)을 batch-map agent 설정(*_fire, period_ms 없음, 동거 *_suppress)으로
    테스트 밖에서 직접 띄운다. 첫 대상 효과 뒤 EXACT_ONCE_S 동안 추가 0(총 1), 기동부터 COHAB_OBS_S 동안 동거 효과 테이블 0.
    → (exact-once errs, cohabitant errs)."""
    sites = dig(bm, "agent", "sites") or []
    fire = [s for s in sites if s.get("role") == "target" and str(s.get("action", "")).endswith("_fire")]
    if len(fire) != 1 or "period_ms" in fire[0]:
        return ["batch-map agent target *_fire sites=%s (want exactly 1, no period_ms)" % fire], ["no independent run"]
    st = f9_obs_state(key, n)
    try:
        errs = f9_obs_start(ws, key, bm, st)
        if errs:
            return errs, ["no independent run"]
        schema = st["schema"]
        t0 = time.time()
        first = f9_wait_count(ws, key, schema, target, 1, f9_window(bm) + 60)
        if first < 1:
            return ["%s=%s within %ss of start (agent fire not effective)" % (target, first, f9_window(bm) + 60)], ["no target effect"]
        t_first = time.time()
        time.sleep(max(0.0, t_first + EXACT_ONCE_S - time.time(), t0 + COHAB_OBS_S - time.time()))
        return f9_once_cohab_verdict(target, count(ws, key, schema, target), {t: count(ws, key, schema, t) for t in cohabs})
    finally:
        f9_stop(ws, key, st)


def f9_tail(ws, key):
    """앱 케이스 끝 공통: REQ-535a 소스 무수정, REQ-595a 누수(RUN_ID 컨테이너·프로브 라벨·agent cfg·overlay·테스트 스키마). compose 프로젝트는 teardown 검사."""
    unchanged, leaks = tail_errs(ws)
    leaks += ["probe:%s" % x for x in probe_leaks([RUN_ID])]
    left = mysql(ws, key, "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE LOWER(SCHEMA_NAME) LIKE LOWER('%%\\_t%s%%') "
                          "OR SCHEMA_NAME LIKE 'bbtg\\_e2e\\_f9obs%%\\_%s'" % (RUN_ID, RUN_ID))
    leaks += ["schema:%s" % s for s in left.stdout.split()] + ([] if left.returncode == 0 else ["schema query rc=%s %s" % (left.returncode, left.stderr[-200:])])
    log(["REQ-535a"], f9_case(key), "SUT sources unchanged", verdict(unchanged))
    log(["REQ-595a"], f9_case(key), "no RUN_ID container, probe label, compose project, agent cfg, overlay or test schema left", verdict(leaks))


def f9_resident_head(ws, key) -> tuple:
    """상주형 앱 공통 앞부분 → (maps, classes)."""
    case = f9_case(key)
    log(["REQ-526a", "REQ-520a"], case, "prepare-test-env --resolve-classpath (runtime=plain)", verdict(nonboot_prepare(ws)))
    log(["REQ-552b", "REQ-534b"], case, "infra up + run-scheduled-job --build-agent", verdict(infra_and_agent(ws, key)))
    errs, maps, classes = f9_analyze(ws, key)
    log(["REQ-516a", "REQ-505a", "REQ-534a"], case, "%s entry points analyzed with --fire-lead %d; test classes from batch-map pascal_name" % (f9_app(key), F9_FIRE_LEAD_S),
        verdict(errs))
    return maps, classes


def case_f9_cu(ws):
    key, case = "f9-cu", "E2E-F9-CU"
    maps, classes = f9_resident_head(ws, key)
    run = [n for n in (CU_REPORT, CU_SETTLE) if n in classes]
    clear_reports(ws)
    r = f9_run_sched(ws, key, ",".join(classes[n] for n in run))
    res, c = surefire(ws), classes.get
    log(["REQ-534a", "REQ-534b"], case, "cron-utils externalized/hardcoded tests green (ReportMainReportScheduledBlackBoxTest, ReportMainSettleScheduledBlackBoxTest)",
        verdict(class_green(res, c(CU_REPORT, "?"), "cronProperty_") + class_green(res, c(CU_SETTLE, "?"), "cronAgent_")
                + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1000:])])))
    log(["REQ-536d"], case, "failure/control scenarios green (cron-utils propagates: failureStops_settle stops + exit≠0, failureControl_settle)",
        verdict(class_green(res, c(CU_SETTLE, "?"), need=(re.compile(r"^failureStops_settle$"), re.compile(r"^failureControl_settle$")))))
    log(["REQ-536d"], case, "externalized report@0 (caught, fires once) → no failure case, plan notes '%s' (R-6)" % CU_EXTERNALIZED_NOTE,
        verdict(f9_no_failure_plan(ws, maps.get(CU_REPORT), CU_EXTERNALIZED_NOTE, res, c(CU_REPORT, "?"))))
    if CU_SETTLE in maps:
        once, cohab = independent_f9_fire(ws, key, maps[CU_SETTLE], 1, "settle_result", ("audit_log",))
    else:
        once, cohab = ["no settle batch-map"], ["no settle batch-map"]
    log(["REQ-534b", "REQ-533c"], case, "hardcoded job with original period > W_R fires exactly once in window (independent: settle_result = 1)", verdict(once))
    log(["REQ-542a"], case, "cohabitant effects 0 (every-minute audit_log stays 0 for %ss — cronutils_suppress; report@0 0 4 * * * cannot come due in the window, not judged)"
        % COHAB_OBS_S, verdict(cohab))
    f9_tail(ws, key)


def case_f9_c4j(ws):
    key, case = "f9-c4j", "E2E-F9-C4J"
    maps, classes = f9_resident_head(ws, key)
    names = [n for n in (C4J_ARCHIVE, C4J_PURGE, C4J_AUDIT) if n in classes]
    clear_reports(ws)
    r = f9_run_sched(ws, key, ",".join(classes[n] for n in names))
    res, c = surefire(ws), classes.get
    green = [n for n in (C4J_ARCHIVE, C4J_PURGE, C4J_AUDIT) if n in classes and not class_green(res, classes[n])]
    errs = [] if len(green) >= 2 and C4J_PURGE in green and (C4J_ARCHIVE in green or C4J_AUDIT in green) else \
        ["green classes=%s (want ≥ 2 incl. externalized run@1 + a hardcoded one)" % green] + sum((class_green(res, c(n, "?")) for n in names), [])
    errs += class_green(res, c(C4J_PURGE, "?"), "cronProperty_") + class_green(res, c(C4J_ARCHIVE, "?"), "cronAgent_")
    log(["REQ-534a", "REQ-534b"], case, "cron4j externalized/hardcoded tests green (≥ 2 of the 3 supported entries)",
        verdict(errs + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1000:])])))
    log(["REQ-536d"], case, "failure/control scenarios green (cron4j continues: failureContinues_execute, failureControl_execute)",
        verdict(class_green(res, c(C4J_ARCHIVE, "?"), need=(re.compile(r"^failureContinues_execute$"), re.compile(r"^failureControl_execute$")))))
    if C4J_ARCHIVE in maps:
        once, cohab = independent_f9_fire(ws, key, maps[C4J_ARCHIVE], 1, "archive_log", ("c4j_audit_log",))
    else:
        once, cohab = ["no archive batch-map"], ["no archive batch-map"]
    log(["REQ-534b", "REQ-533c"], case, "hardcoded job with original period > W_R fires exactly once in window (independent: archive_log = 1)", verdict(once))
    log(["REQ-542a"], case, "cohabitant effects 0 (every-minute c4j_audit_log stays 0 for %ss — cron4j_suppress; purge default 0 4 * * * cannot come due, not judged)"
        % COHAB_OBS_S, verdict(cohab))
    f9_tail(ws, key)


def independent_f9_clock_restored(ws, key, bm) -> list:
    """REQ-537b: 시계 이동 테스트 직후 같은 이미지로 HrMain 을 agent 없이 띄워 hr_heartbeat.started_at(앱 시계)이 호스트 UTC ±5분 안인가."""
    st = f9_obs_state(key, 2)
    try:
        errs = f9_obs_start(ws, key, bm, st, agent=False)
        if errs:
            return errs
        schema = st["schema"]
        if f9_wait_count(ws, key, schema, "hr_heartbeat", 1, 60) < 1:
            return ["hr_heartbeat empty after 60s (SUT did not start)"]
        out = mysql(ws, key, "SELECT DATE_FORMAT(started_at, '%Y-%m-%dT%H:%i:%s') FROM hr_heartbeat ORDER BY id DESC LIMIT 1", schema).stdout.split()
        host = time.time()
        try:
            app = calendar.timegm(time.strptime(out[-1], "%Y-%m-%dT%H:%M:%S"))      # started_at 은 UTC(컨테이너 TZ=UTC, connectionTimeZone=UTC)
        except (IndexError, ValueError):
            return ["started_at unreadable: %s" % out]
        return [] if abs(app - host) <= CLOCK_RESTORE_TOLERANCE_S else \
            ["started_at=%s is %.0fs from host UTC (want ≤ %ss — clock not restored)" % (out[-1], app - host, CLOCK_RESTORE_TOLERANCE_S)]
    finally:
        f9_stop(ws, key, st)


def f9_clock_diag(ws, key, bm) -> list:
    """REQ-537c: hr batch-map 사본(file_stem hr-main-close-diag, agent.clock.scope 범위 밖)을 batch-map 디렉터리에 쓰고 진단 태그로 실행."""
    path = ws / ".bbtg" / "artifacts" / "batch-map" / (F9_DIAG_STEM + ".json")
    diag = json.loads(json.dumps(bm))
    diag["file_stem"] = F9_DIAG_STEM
    if not isinstance(diag.get("agent"), dict) or not isinstance(diag["agent"].get("clock"), dict):
        return ["hr batch-map has no agent.clock (%s)" % diag.get("agent")]
    diag["agent"]["clock"]["scope"] = list(F9_DIAG_SCOPE)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(diag, ensure_ascii=False, indent=2), encoding="utf-8")
        return run_diag(ws, key, "ClockNotEffectiveDiagnosticTest", CLOCK_NOT_EFFECTIVE_RX)
    finally:
        if path.exists():
            path.unlink()


def case_f9_hr(ws):
    key, case = "f9-hr", "E2E-F9-HR"
    maps, classes = f9_resident_head(ws, key)
    clear_reports(ws)
    r = f9_run_sched(ws, key, classes.get(HR_CLOSE, ""))
    res, cls = surefire(ws), classes.get(HR_CLOSE, "?")
    log(["REQ-534c", "REQ-537a"], case, "hand_rolled literal green (HrMainCloseScheduledBlackBoxTest clockShift_close)",
        verdict(class_green(res, cls, "clockShift_") + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1000:])])))
    log(["REQ-536d"], case, "failure/control scenarios green (hand_rolled propagates: failureStops_close exit≠0, failureControl_close)",
        verdict(class_green(res, cls, need=(re.compile(r"^failureStops_close$"), re.compile(r"^failureControl_close$")))))
    log(["REQ-537b"], case, "clock restored — heartbeat started_at within ±5min of real time (no agent)",
        verdict(independent_f9_clock_restored(ws, key, maps[HR_CLOSE]) if HR_CLOSE in maps else ["no hr batch-map"]))
    log(["REQ-537c"], case, "ClockNotEffectiveDiagnosticTest → 'clock shift not effective: no app-scope time read (scope=com.example.nothing)'",
        verdict(f9_clock_diag(ws, key, maps[HR_CLOSE]) if HR_CLOSE in maps else ["no hr batch-map"]))
    f9_tail(ws, key)


def f9_no_failure_plan(ws, bm, note, res, cls) -> list:
    """실패 케이스를 만들지 않는 엔트리(R-6 externalized, §9 hand_rolled caught): plan 에 실패 케이스 없음 + notes 에 사유 문구 + 테스트 클래스에 실패 메서드 없음."""
    if not bm:
        return ["no batch-map"]
    bm_path = ws / ".bbtg" / "artifacts" / "batch-map" / (bm.get("file_stem", "?") + ".json")
    plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "scheduled", "--batch-map", bm_path, "--output", mk_tmp()],
                           REPO, timeout=300).stdout)
    ids = [tc.get("id") for tc in plan.get("test_cases", [])]
    notes = plan.get("notes")
    notes_text = " ".join(notes) if isinstance(notes, list) else str(notes or "")
    errs = [] if ids else ["empty plan %s" % plan]
    errs += ["failure case planned: %s" % i for i in ids if F9_FAIL_METHOD_RX.search(i or "")]
    errs += [] if note in notes_text else ["plan notes lack %r: %r" % (note, notes)]
    errs += ["test has failure method %s" % m for (cl, m) in res if cl == cls and F9_FAIL_METHOD_RX.search(m)]
    return errs


def case_f9_hrc(ws):
    key, case = "f9-hrc", "E2E-F9-HRC"
    maps, classes = f9_resident_head(ws, key)
    clear_reports(ws)
    r = f9_run_sched(ws, key, classes.get(HRC_CLOSE, ""))
    res, cls = surefire(ws), classes.get(HRC_CLOSE, "?")
    log(["REQ-534c", "REQ-537a"], case, "hand_rolled config green (HrcMainCloseScheduledBlackBoxTest clockProperty_close)",
        verdict(class_green(res, cls, "clockProperty_") + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1000:])])))
    log(["REQ-536d"], case, "hand_rolled caught → no failure case, plan notes '%s'" % HRC_CAUGHT_NOTE,
        verdict(f9_no_failure_plan(ws, maps.get(HRC_CLOSE), HRC_CAUGHT_NOTE, res, cls)))
    f9_tail(ws, key)


def f9_os_record_errs(recs) -> list:
    """REQ-534d·540a (fix round 1 #1·#4): one-shot run record — Task 12 BatchLauncher.launchPlainMain 계약.
    각 record: `exit_code`(4a 형식), `schema`(테스트 스키마 이름), `schema_tables`(스키마 DROP 직전 information_schema 의 테이블 목록 —
    목록이 있고 export_result 를 담으면 조회 시점에 스키마가 존재했다). 기대: 종료 코드 정렬 == [0, 2](oneShot·oneShotFailure), BATCH_* 테이블 0."""
    errs = [] if recs else ["no run records"]
    codes = sorted(x.get("exit_code") for x in recs if isinstance(x.get("exit_code"), int))
    errs += [] if codes == [0, 2] else ["run record exit codes %s (want [0, 2] — oneShot_export 0, oneShotFailure_export 2)" % [x.get("exit_code") for x in recs]]
    for x in recs:
        tabs = x.get("schema_tables")
        if not x.get("schema") or not isinstance(tabs, list) or "export_result" not in [str(s).lower() for s in tabs]:
            errs.append("%s: schema=%r schema_tables=%r (want live test schema table list incl. export_result)" % (x.get("tid"), x.get("schema"), tabs))
            continue
        errs += ["%s: BATCH_ table %s in %s" % (x.get("tid"), s, x.get("schema")) for s in tabs if str(s).upper().startswith("BATCH_")]
    return errs


def case_f9_os(ws):
    key, case = "f9-os", "E2E-F9-OS"
    log(["REQ-526a", "REQ-520a"], case, "prepare-test-env --resolve-classpath (runtime=plain, batch service)", verdict(nonboot_prepare(ws)))
    up = compose(ws, key, "up", "-d", "--wait", "db", "wiremock")
    if up.returncode != 0:
        raise RuntimeError("infra up: %s" % up.stderr[-800:])
    ib(ws, SELECTOR_FLAG["cron_main"], OS_EXPORT, *f9_fire_lead(OS_EXPORT))   # 프로브 대상 batch-map 먼저 (E2E-F2·SKILL 4c 사전 단계 2 → 3 순서, Task 17)
    pr = run_batch_job(ws, "", ["--probe-forms", "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS], kind=key)
    pf = ws / ".bbtg/artifacts/test-env/forms-probe.json"
    probe = json.loads(pf.read_text(encoding="utf-8")) if pf.exists() else {}
    log(["REQ-534d", "REQ-525a"], case, "run-batch-job --probe-forms: one_shot overrides verified (probe schema write or WireMock /t/<probe-tid>/ request)",
        verdict([] if pr.returncode == 0 and dig(probe, "entries", OS_EXPORT, "verified") is True else
                ["rc=%s entries=%s %s" % (pr.returncode, (probe.get("entries") or {}), (pr.stdout + pr.stderr)[-600:])]))
    errs, maps, classes = f9_analyze(ws, key)
    bm = maps.get(OS_EXPORT) or {}
    errs += [] if dig(bm, "isolation", "mode") == "db_per_test" else ["isolation.mode=%s (want db_per_test)" % dig(bm, "isolation", "mode")]
    log(["REQ-534d", "REQ-540a"], case, "one-shot analyzed after probe (lifecycle terminating, isolation db_per_test)", verdict(errs))
    base_db = compose_db(ws)[3]
    base_before = mysql(ws, key, "SELECT COUNT(*) FROM export_result", base_db).stdout.strip()
    clear_reports(ws)
    r = run_batch_job(ws, classes.get(OS_EXPORT, ""), ["--batch-parallelism", "1"], kind=key)
    res, cls = surefire(ws), classes.get(OS_EXPORT, "?")
    base_after = mysql(ws, key, "SELECT COUNT(*) FROM export_result", base_db).stdout.strip()
    recs = run_records(ws)
    base_tables = mysql(ws, key, "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_NAME LIKE 'BATCH\\_%%' AND TABLE_SCHEMA = '%s'" % base_db)
    one = class_green(res, cls, "oneShot_") + ([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-1000:])])
    one += f9_os_record_errs(recs)
    one += [] if base_tables.returncode == 0 and base_tables.stdout.split()[-1:] == ["0"] else \
        ["base schema BATCH_ tables: %s %s" % (base_tables.stdout.strip(), base_tables.stderr[-200:])]
    one += [] if base_before == base_after and base_before != "" else ["base export_result before=%s after=%s" % (base_before, base_after)]
    log(["REQ-534d", "REQ-540a"], case, "one_shot green + exit code (run records 0/2); no BATCH_ tables in the live test schema (run record schema_tables); base schema unchanged",
        verdict(one))
    log(["REQ-536d"], case, "failure/control scenarios green (one_shot exit 2 + rollback: oneShotFailure_export)",
        verdict(class_green(res, cls, need=(re.compile(r"^oneShotFailure_export$"),))))
    f9_tail(ws, key)


def case_f9_static(_ws=None):
    """cron-expression·cron-unsupported — --list 만 (작업공간·Docker 없음, --no-save 라 fixture 에 쓰지 않는다)."""
    log(["REQ-502c"], "E2E-F9-STATIC", "cron-expression → runtime spring, form unknown", verdict(check_4c_static("cron-expression")))
    log(["REQ-534e"], "E2E-F9-STATIC", "cron-unsupported → 2 trigger_unavailable rows", verdict(check_4c_static("cron-unsupported")))


# fix round 1 #3: spec §12.2 E2E-F9 단언 → 앱 케이스(+ 공통 헬퍼)의 log() REQ 태그 하한. self-check 가 소스에서 대조한다.
F9_REQUIRED = {
    "f9-cu": {"REQ-526a", "REQ-552b", "REQ-516a", "REQ-534a", "REQ-534b", "REQ-533c", "REQ-536d", "REQ-542a", "REQ-535a", "REQ-595a"},
    "f9-c4j": {"REQ-526a", "REQ-552b", "REQ-516a", "REQ-534a", "REQ-534b", "REQ-533c", "REQ-536d", "REQ-542a", "REQ-535a", "REQ-595a"},
    "f9-hr": {"REQ-526a", "REQ-552b", "REQ-534c", "REQ-537a", "REQ-536d", "REQ-537b", "REQ-537c", "REQ-535a", "REQ-595a"},
    "f9-hrc": {"REQ-526a", "REQ-552b", "REQ-534c", "REQ-537a", "REQ-536d", "REQ-535a", "REQ-595a"},
    "f9-os": {"REQ-526a", "REQ-525a", "REQ-534d", "REQ-540a", "REQ-536d", "REQ-535a", "REQ-595a"},
    "f9-static": {"REQ-502c", "REQ-534e"},
}
F9_CASE_HELPERS = {"f9-cu": ("f9_resident_head", "f9_tail"), "f9-c4j": ("f9_resident_head", "f9_tail"), "f9-hr": ("f9_resident_head", "f9_tail"),
                   "f9-hrc": ("f9_resident_head", "f9_tail"), "f9-os": ("f9_tail",), "f9-static": ()}


def log_tags(src: str) -> set:
    """소스의 log([...]) 호출 REQ 태그 (주석 줄 제외)."""
    code = "\n".join(ln for ln in src.splitlines() if not ln.lstrip().startswith("#"))
    return {tok for grp in re.findall(r"\blog\(\[([^\]]*)\]", code) for tok in re.findall(r'"(REQ-[^"]+)"', grp)}


F9_OBS_FUNCS = ("case_f9_cu", "case_f9_c4j", "case_f9_hr", "case_f9_hrc", "case_f9_os", "case_f9_static", "independent_f9_fire",
                "independent_f9_clock_restored", "f9_obs_start", "f9_docker_run", "f9_clock_diag", "f9_stop", "f9_tail")


def _bracket_end(src: str, i: int) -> int:
    """src[i] 가 여는 괄호일 때 짝이 맞는 닫는 괄호 다음 위치 (문자열 리터럴 안의 괄호는 무시)."""
    depth, quote = 0, None
    while i < len(src):
        ch = src[i]
        if quote:
            if ch == "\\":
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "([":
            depth += 1
        elif ch in ")]":
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return len(src)


def docker_run_label_errs(src: str) -> list:
    """S-I7 정적 검사 (fix round 1 #10): `"docker"` 다음 토큰이 `"run"`(같은 목록 `"docker", "run"` 또는 연결 `["docker"] + ["run", …]`)인
    목록 식 전체 — 여는 `[` 부터 `+ [...]`·`+ list(...)` 연결 끝까지 — 와 compose(…, "run", …) 호출 전체에 `"--label", "bbtg.run=` 이 없으면 위반."""
    errs = []
    for m in re.finditer(r'"docker"\s*(?:,|\]\s*\+\s*\[)\s*"run"', src):
        start = src.rfind("[", 0, m.start())
        end = _bracket_end(src, start) if start >= 0 else m.end()
        while True:                                          # 연결된 목록 조각까지
            nxt = re.match(r"\s*\+\s*(\[|list\()", src[end:])
            if not nxt:
                break
            end = _bracket_end(src, end + nxt.end() - 1)
        errs += [] if re.search(r'"--label",\s*"bbtg\.run="', src[start:end]) else [src[max(start, 0):end][:120]]
    for m in re.finditer(r'compose\(', src):
        end = _bracket_end(src, m.end() - 1)
        call = src[m.start():end]
        if re.match(r'compose\([^,()]*,[^,()]*,\s*"run"', call) and not re.search(r'"--label",\s*"bbtg\.run="', call):
            errs.append(call[:120])
    return errs


def _fresh_maps(src: Path, flag: str, names) -> Path:
    tmp = Path(mk_tmp("bbtg-e2e-f11-")) / src.name
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for n in names:
        ib(tmp, flag, n)
    return tmp / ".bbtg" / "artifacts" / "batch-map"


def _test_methods(java: Path) -> set:
    text = java.read_text(encoding="utf-8")
    arg = r'\((?:[^()"]|"(?:[^"\\]|\\.)*")*\)'                # 괄호 인자 — 문자열 리터럴 안의 ')' 허용
    return set(re.findall(r"@Test\b(?:\s*" + arg + r")?\s*(?:@\w+(?:" + arg + r")?\s*)*(?:(?:public|protected|private)\s+)?void\s+(\w+)\s*\(", text))


def case_f11(_ws=None):
    ctc = SKILLS / "check-test-code" / "cli.py"
    bm2 = _fresh_maps(PLAIN, "--job", F2_EXPECT)
    errs, classes = [], sorted(p.stem for p in (EX_F2 / "src/test/java").rglob("*BatchBlackBoxTest.java"))
    if classes != sorted(F2_CLASSES):
        errs.append("f2 classes=%s" % classes)
    for java in sorted((EX_F2 / "src/test/java").rglob("*BatchBlackBoxTest.java")):
        stem = F2_STEMS.get(java.stem)
        if stem is None:
            errs.append("unexpected %s" % java.name)
            continue
        c = sh([sys.executable, ctc, "--profile", "batch", "--batch-map", bm2 / (stem + ".json"), "--java-file", java,
                "--wiremock-dir", EX_F2 / "src/test/resources/wiremock", "--internal-package", "com.example.plain"], REPO)
        if c.returncode != 0:
            errs.append("%s: %s" % (java.name, c.stdout[-400:]))
        plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "batch", "--batch-map", bm2 / (stem + ".json"),
                                "--output", mk_tmp()], REPO, timeout=300).stdout)
        prefixes = {tc.get("prefix") for tc in plan.get("test_cases", [])}
        if not _test_methods(java):
            errs.append("%s: no @Test methods parsed" % java.stem)
        errs += ["%s#%s prefix not in plan %s" % (java.stem, m, sorted(prefixes)) for m in _test_methods(java) if m.split("_")[0] not in prefixes]
    bm6 = _fresh_maps(RESIDENT, "--resident", F6A_EXPECT)
    for java in sorted((EX_F6A / "src/test/java").rglob("*ScheduledBlackBoxTest.java")):
        stem = {"HeartbeatRunnerRunScheduledBlackBoxTest": "heartbeat-runner-run", "OutboxPollerStartScheduledBlackBoxTest": "outbox-poller-start",
                "MetricsReporterOnReadyScheduledBlackBoxTest": "metrics-reporter-on-ready"}.get(java.stem)
        if stem is None:
            errs.append("unexpected %s" % java.name)
            continue
        c = sh([sys.executable, ctc, "--profile", "scheduled", "--batch-map", bm6 / (stem + ".json"), "--java-file", java,
                "--internal-package", "com.example.resident"], REPO)
        if c.returncode != 0:
            errs.append("%s: %s" % (java.name, c.stdout[-400:]))
        plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "scheduled", "--batch-map", bm6 / (stem + ".json"),
                                "--output", mk_tmp()], REPO, timeout=300).stdout)
        ids = {tc["id"] for tc in plan.get("test_cases", [])}
        if _test_methods(java) != ids or ids != F6A_METHODS[java.stem]:
            errs.append("%s methods=%s plan=%s" % (java.stem, sorted(_test_methods(java)), sorted(ids)))
    log(["REQ-571a", "REQ-552a", "REQ-552b", "REQ-550b"], "E2E-F11", "frozen examples pass check-test-code + match plan", verdict(errs))
    for key, example in (("f2", EX_F2), ("f6a", EX_F6A)):           # 4a 예제도 현재 템플릿 사본이어야 한다 (Task 19: 4b 런처 변경 뒤 재복사)
        log(["REQ-571a"], "E2E-F11", LABEL_F11_DRIFT % ("examples/forms/" + key), verdict(support_drift(example)))
    neg = []
    for profile, bm, java, tag in (("scheduled", bm6 / "heartbeat-runner-run.json", REPO / "tests/validate-fixtures/resident-invalid/BadResidentScheduledBlackBoxTest.java", "[R-F1]"),
                                   ("batch", REPO / "tests/validate-fixtures/forms-batch-invalid/batch-map.json", REPO / "tests/validate-fixtures/forms-batch-invalid/BadOverlayBatchBlackBoxTest.java", "[R-F2]")):
        c = sh([sys.executable, ctc, "--profile", profile, "--batch-map", bm, "--java-file", java, "--internal-package", "com.example"], REPO)
        if c.returncode == 0 or tag not in c.stdout:
            neg.append("%s rc=%s" % (tag, c.returncode))
    log(["REQ-552a", "REQ-552b"], "E2E-F11", "R-F1/R-F2 negative copies report violations", verdict(neg))
    case_f11_4b()
    case_f11_4c()


F11_4B = {   # 고정 예제 → (fixture, 기대 표 키) — 4b spec §14.3 E2E-F11 확장 (f10 은 plan Task 19)
    "f3": (EX_F3, SQP, "spring-quartz-plain"), "f5": (EX_F5, JQ, "java-quartz"), "f7": (EX_F7, SBX, "springboot-executor"),
    "f8": (EX_F8, JX, "java-executor"), "f10": (EX_F10, MIX, "forms-mixed"),
}


# 고정 예제 계획 대조용 기동 프로브 결과 (run-scheduled-job --probe-startup 성공 기록의 형식). forms-mixed CleanupJob#purge(F6c 하드코딩 cron)는
# 프로브 전에는 injection.supported = "unknown" 이라 plan-tests 가 케이스 0건을 낸다(2차 규칙 그대로) — Task 19 실측: 프로브 뒤 injection_ok=true,
# PropertiesLauncher, loader_path 아래 값. 고정 예제 메서드(happyPath_purge_invoke·noTarget_purge)는 프로브 뒤 계획과 대조한다.
F11_STARTUP_PROBE = {"f10": {"injection_ok": True, "startup_seconds": 1.0, "recommended_allowance_seconds": 10,
                             "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib",
                             "launcher_class": "org.springframework.boot.loader.launch.PropertiesLauncher", "grant_ok": True, "shedlock_lock_held_ok": None}}


SUPPORT_TEMPLATE_DIRS = (SKILLS / "generate-batch-tests" / "templates", SKILLS / "generate-scheduled-tests" / "templates",
                         SKILLS / "common_lib" / "java_templates")    # 4c: TestSchema·SchemaDb 공통 위치(spec §8.1, Task 12 가 옮김)
# 4c E2E-F11 (R-11: spec 은 cron-utils·one-shot 둘을 요구 — E2E-F9 실행에 다섯 앱 고정 예제가 모두 필요하므로 다섯 모두 검사)
F11_4C = {F9_KEY[a]: (EX_F9 / a, JCM / a, a) for a in F9_APPS}         # 키 → (고정 예제, fixture, F4C_EXPECT 키)


def support_drift(example: Path, template_dirs=SUPPORT_TEMPLATE_DIRS) -> list:
    """고정 예제의 지원 클래스(템플릿과 같은 파일 이름)가 첫 줄(package)만 빼고 템플릿과 같은가 — 다르면 '<파일>: …' 목록.
    템플릿이 바뀐 뒤 예제 사본을 다시 복사하지 않으면 E2E 가 낡은 런처로 돈다 (Task 17 후속: 4e3ee97 env 키 거부가 사본에 빠졌던 일)."""
    tpl = {p.name: p for d in template_dirs for p in sorted(Path(d).glob("*.java"))}
    errs = []
    for java in sorted((example / "src" / "test" / "java").rglob("*.java")):
        t = tpl.get(java.name)
        if t is None:
            continue
        got, want = java.read_text(encoding="utf-8").split("\n", 1), t.read_text(encoding="utf-8").split("\n", 1)
        if not (got[0].startswith("package ") and got[0].endswith(";") and want[0] == "package ${PACKAGE};"):
            errs.append("%s: first line %r (template %r)" % (java.name, got[0], want[0]))
        elif got[1:] != want[1:]:
            errs.append("%s: differs from %s beyond the package line" % (java.name, t.relative_to(REPO) if REPO in t.parents else t))
    return errs


def case_f11_4b():
    """examples/forms/{f3,f5,f7,f8,f10} 존재 + check-test-code 통과 + plan-tests 일치, R-F3·R-F4 음성 사본 위반 (REQ-552·571)."""
    ctc = SKILLS / "check-test-code" / "cli.py"
    for key, (example, fixture, fx) in F11_4B.items():
        errs = []
        if not example.is_dir() or not fixture.is_dir():
            log(["REQ-571a"], "E2E-F11", "examples/forms/%s exists" % key, "FAIL missing %s" % ([str(x.relative_to(REPO)) for x in (example, fixture) if not x.is_dir()]))
            continue
        log(["REQ-571a"], "E2E-F11", LABEL_F11_DRIFT % ("examples/forms/" + key), verdict(support_drift(example)))
        tmp = Path(mk_tmp("bbtg-e2e-f11-")) / fixture.name
        shutil.copytree(fixture, tmp, ignore=shutil.ignore_patterns("target", ".bbtg"))
        if key in F11_STARTUP_PROBE:                        # Boot 주입 경로(F6c) 계획은 기동 프로브 결과가 있어야 나온다 — E2E-F10 이 실제 프로브로 같은 값을 얻는다
            env_dir = tmp / ".bbtg" / "artifacts" / "test-env"
            env_dir.mkdir(parents=True, exist_ok=True)
            (env_dir / "scheduled-startup.json").write_text(json.dumps(F11_STARTUP_PROBE[key]), encoding="utf-8")
        _rc, d, _o = ib(tmp, "--list", "--no-save")
        rows = {e["name"]: e for e in d.get("entry_points", [])}
        by_class = {}                                       # 테스트 클래스 → batch-map 경로 (pascal_name 그대로, 재조합 금지)
        for want_name, name in resolve_names(rows, F4B_EXPECT[fx]).items():
            want = F4B_EXPECT[fx][want_name]
            if name is None or want.get("generation") == "unsupported":
                continue
            _brc, bm, _bo = ib(tmp, SELECTOR_FLAG[want["kind"]], name)
            if bm.get("pascal_name") and bm.get("file_stem"):
                by_class[bm["pascal_name"] + "ScheduledBlackBoxTest"] = tmp / ".bbtg" / "artifacts" / "batch-map" / (bm["file_stem"] + ".json")
        javas = sorted((example / "src/test/java").rglob("*ScheduledBlackBoxTest.java"))
        if not javas:
            errs.append("no *ScheduledBlackBoxTest.java")
        wm_dir = example / "src/test/resources/wiremock"
        for java in javas:
            bm_path = by_class.get(java.stem)
            if bm_path is None:
                errs.append("%s: no batch-map with pascal_name %s" % (java.name, java.stem[:-len("ScheduledBlackBoxTest")]))
                continue
            c = sh([sys.executable, ctc, "--profile", "scheduled", "--batch-map", bm_path, "--java-file", java,
                    *(["--wiremock-dir", wm_dir] if wm_dir.is_dir() else []), "--internal-package", BASE_PKG[key]], REPO)
            if c.returncode != 0:
                errs.append("%s: %s" % (java.name, c.stdout[-400:]))
            plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "scheduled", "--batch-map", bm_path,
                                    "--output", mk_tmp()], REPO, timeout=300).stdout)
            ids = {tc.get("id") for tc in plan.get("test_cases", [])}
            if not ids or _test_methods(java) != ids:
                errs.append("%s methods=%s plan=%s" % (java.stem, sorted(_test_methods(java)), sorted(x for x in ids if x)))
        log(["REQ-571a", "REQ-552a", "REQ-552b", "REQ-550b"], "E2E-F11", "examples/forms/%s pass check-test-code + match plan" % key, verdict(errs))
    neg = neg_copy("rf3-invalid", "[R-F3]") + neg_copy("rf4-invalid", "[R-F4]")
    log(["REQ-552a", "REQ-552b", "REQ-541b"], "E2E-F11", "R-F3/R-F4 negative copies report violations", verdict(neg))


def case_f11_4c():
    """examples/forms/f9/<app> (Task 17) — check-test-code 통과 + plan-tests 일치 + 지원 클래스 = 현재 템플릿 (REQ-552b·571a).
    batch-map 은 fixture 사본을 E2E-F9 와 같은 --fire-lead <selector>=10 으로 새로 분석한다. 상주형은 scheduled, 1회 실행형은 batch 프로파일·모드."""
    ctc = SKILLS / "check-test-code" / "cli.py"
    for key, (example, fixture, app) in F11_4C.items():
        rel = "examples/forms/f9/%s" % app
        if not example.is_dir() or not fixture.is_dir():
            log(["REQ-571a"], "E2E-F11", "%s exists" % rel, "FAIL missing %s" % ([str(x.relative_to(REPO)) for x in (example, fixture) if not x.is_dir()]))
            continue
        log(["REQ-571a"], "E2E-F11", LABEL_F11_DRIFT % rel, verdict(support_drift(example)))
        tmp = Path(mk_tmp("bbtg-e2e-f11-")) / fixture.name
        shutil.copytree(fixture, tmp, ignore=shutil.ignore_patterns("target", ".bbtg"))
        errs, maps = check_4c_app(tmp, F4C_EXPECT[app], save=True, fire_lead=True)
        by_class = {}                                       # 테스트 클래스 → (batch-map 경로, 1회 실행형?) — pascal_name 그대로
        for bm in maps.values():
            if bm.get("pascal_name") and bm.get("file_stem"):
                term = bm.get("lifecycle") == "terminating"
                by_class[bm["pascal_name"] + F9_CLASS_SUFFIX["terminating" if term else "resident"]] = \
                    (tmp / ".bbtg" / "artifacts" / "batch-map" / (bm["file_stem"] + ".json"), term)
        javas = sorted(p for p in (example / "src/test/java").rglob("*BlackBoxTest.java"))
        if not javas:
            errs.append("no *BlackBoxTest.java")
        wm_dir = example / "src/test/resources/wiremock"
        for java in javas:
            hit = by_class.get(java.stem)
            if hit is None:
                errs.append("%s: no batch-map with pascal_name for this class (have %s)" % (java.name, sorted(by_class)))
                continue
            bm_path, term = hit
            c = sh([sys.executable, ctc, "--profile", "batch" if term else "scheduled", "--batch-map", bm_path, "--java-file", java,
                    *(["--wiremock-dir", wm_dir] if wm_dir.is_dir() else []), "--internal-package", BASE_PKG[key]], REPO)
            if c.returncode != 0:
                errs.append("%s: %s" % (java.name, c.stdout[-400:]))
            plan = extract_json(sh([sys.executable, SKILLS / "plan-tests" / "cli.py", "--entry-kind", "batch" if term else "scheduled", "--batch-map", bm_path,
                                    "--output", mk_tmp()], REPO, timeout=300).stdout)
            ids = {tc.get("id") for tc in plan.get("test_cases", [])}
            if not ids or _test_methods(java) != ids:
                errs.append("%s methods=%s plan=%s" % (java.stem, sorted(_test_methods(java)), sorted(x for x in ids if x)))
        log(["REQ-571a", "REQ-552a", "REQ-552b", "REQ-550b"], "E2E-F11", "%s pass check-test-code + match plan" % rel, verdict(errs))


def _table_rows(text: str, first_cell: str) -> dict:
    """README 표에서 첫 셀이 F코드인 행 → {F코드: [셀…]}."""
    rows = {}
    for line in text.splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) >= 5 and re.fullmatch(r"F\d[a-c]?", cells[0]) and first_cell in text:
            rows[cells[0]] = cells
    return rows


FIXTURE_HEADINGS = {"ko": "### Fixture 프로젝트", "en": "### Fixture projects"}


def _fixture_table(text: str, heading: str) -> set:
    """README 의 heading 바로 아래 첫 표 → 첫 칸 집합(머리행·구분행 제외). 칸은 백틱을 지우고 괄호 앞 이름만 본다 —
    spec §3.4 "java-cron-main 한 행 + 하위 앱 괄호 나열"(예: `java-cron-main` (cron-utils, …) → java-cron-main). heading 이 없으면 빈 집합."""
    lines = text.splitlines()
    try:
        i = next(k for k, ln in enumerate(lines) if ln.strip() == heading)
    except StopIteration:
        return set()
    cells, started = [], False
    for ln in lines[i + 1:]:
        s = ln.strip()
        if s.startswith("|"):
            started = True
            cells.append(s.strip("|").split("|")[0].replace("`", "").split("(")[0].strip())
        elif started or s.startswith("#"):
            break
    return {c for c in cells[1:] if c and not re.fullmatch(r":?-{3,}:?", c)}


def load_run_tests_fixtures() -> list:
    """tests/run_tests.py FIXTURES 키 (모듈 import — main 은 __main__ 가드)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("e2e_run_tests", REPO / "tests" / "run_tests.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return list(mod.FIXTURES)


def fixture_table_errs(ko: str, en: str, fixture_keys=None, excludes=None) -> list:
    """spec §3.4: README fixture 표 행 − README_FIXTURE_EXCLUDES == run_tests FIXTURES 키 − FIXTURE_KEY_EXCLUDES (KO·EN 각각)."""
    if excludes is None:
        excludes = expected_excludes()
        if excludes is None:
            return ["tests/expected_counts.py lacks README_FIXTURE_EXCLUDES/FIXTURE_KEY_EXCLUDES"]
    readme_ex, key_ex = excludes
    keys = set(load_run_tests_fixtures() if fixture_keys is None else fixture_keys) - set(key_ex)
    errs = []
    for lab, text in (("ko", ko), ("en", en)):
        rows = _fixture_table(text, FIXTURE_HEADINGS[lab]) - set(readme_ex)
        if rows != keys:
            errs.append("%s README-only=%s FIXTURES-only=%s" % (lab, sorted(rows - keys), sorted(keys - rows)))
    return errs


def expected_excludes():
    path = REPO / "tests" / "expected_counts.py"
    if not path.exists():
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("e2e_expected_counts_ex", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    a, b = getattr(mod, "README_FIXTURE_EXCLUDES", None), getattr(mod, "FIXTURE_KEY_EXCLUDES", None)
    return None if a is None or b is None else (tuple(a), tuple(b))


def case_f12(_ws=None):
    read = lambda rel: (REPO / rel).read_text(encoding="utf-8") if (REPO / rel).exists() else ""
    ko, en, ci = read("README.md"), read("README.en.md"), read(".github/workflows/ci.yml")
    plugin = json.loads(read(".claude-plugin/plugin.json") or "{}")
    kr, er = _table_rows(ko, "지원 배치 형태"), _table_rows(en, "Supported batch forms")
    cell_errs = [] if sorted(kr) == ["F1", "F2", "F3", "F4", "F5", "F6a", "F6b", "F6c", "F7", "F8", "F9"] and sorted(kr) == sorted(er) else ["codes ko=%s en=%s" % (sorted(kr), sorted(er))]
    for code in kr:
        k, e = kr[code], er.get(code, [])
        if len(e) != len(k) or (k[2], k[4], k[5]) != (e[2], e[4], e[5]):        # runtime·격리 모드·상태 셀
            cell_errs.append("%s ko=%s en=%s" % (code, k, e))
    log(["REQ-570a"], "E2E-F12", "README KO/EN supported-forms table cells match", verdict(cell_errs))
    def _status(rows, code):                          # 상태 셀(6번째) — "미지원"/"Unsupported" 가 통과하지 않게 접두로 본다
        cells = rows.get(code) or []
        return cells[5] if len(cells) > 5 else ""
    status = ["%s %s status=%r" % (lab, code, _status(rows, code)) for lab, rows, word in (("ko", kr, "supported"), ("en", er, "supported"))
              for code in ("F3", "F5", "F7", "F8", "F9") if not _status(rows, code).startswith(word)]
    log(["REQ-570a"], "E2E-F12", "README KO/EN rows F3/F5/F7/F8/F9 = supported", verdict(status))
    nums = []
    counts = expected_counts()
    counts_missing = counts is None
    if counts is None:
        nums.append("tests/expected_counts.py missing (HARNESS_CASES, SELFTEST_SUITES, PLUGIN_VERSION, SKILLS — Task 21)")
        counts = {"HARNESS_CASES": None, "SELFTEST_SUITES": None, "PLUGIN_VERSION": None, "SKILLS": None}
    ver = counts["PLUGIN_VERSION"]                    # 수치·버전은 expected_counts 값과만 대조한다 (리터럴 없음 — 다음 bump 에서 이 파일을 고치지 않는다)
    if not counts_missing and not (isinstance(ver, str) and re.fullmatch(r"\d+\.\d+\.\d+", ver)):
        nums.append("expected_counts.PLUGIN_VERSION=%r (want x.y.z)" % (ver,))
    nums += [] if counts_missing or plugin.get("version") == ver else ["plugin version=%s (want expected_counts.PLUGIN_VERSION=%s)" % (plugin.get("version"), ver)]
    hc, ss_, sk = counts["HARNESS_CASES"], counts["SELFTEST_SUITES"], counts["SKILLS"]
    bad = [k for k, v in (("HARNESS_CASES", hc), ("SELFTEST_SUITES", ss_), ("SKILLS", sk)) if not isinstance(v, int)]
    if bad and not counts_missing:
        nums.append("expected_counts non-int %s" % bad)
    if not bad and isinstance(ver, str):
        nums += ["%s missing %r" % (lab, s) for lab, txt, ss in (("README.md", ko, [ver, "%d케이스" % hc, "%d스위트" % ss_, "스킬 %d개" % sk]),
                                                                ("README.en.md", en, [ver, "%d cases" % hc, "%d suites" % ss_, "%d skills" % sk]),
                                                                ("ci.yml", ci, ["%d케이스" % hc, "%d스위트" % ss_])) for s in ss if s not in txt]
    for e2e in ("batch", "scheduled", "listener", "dbjob"):
        t = read("tests/e2e/%s/run_e2e.py" % e2e)
        nums += ["%s E2E still expects %s" % (e2e, old) for old in ('"1.5.0"', '"1.6.0"', '"1.7.0"', "70/70", "70케이스", "90/90", "90케이스",
                                                                    "134/134", "134케이스") if old in t]
    log(["REQ-570b"], "E2E-F12", LABEL_F12_COUNTS, verdict(nums))
    log(["REQ-570b"], "E2E-F12", LABEL_F12_FIXTURES, verdict(fixture_table_errs(ko, en)))
    guide = read("docs/batch-forms.md")
    need = ["형태 레지스트리", "런타임 어댑터", "탐지기", "컨테이너화", "생성 패턴", "실행기", "fixture", "E2E", "python3 tests/run_tests.py",
            "python3 tests/run_selftests.py --skill common_lib", "python3 tests/e2e/forms/run_e2e.py --all"]
    log(["REQ-580a"], "E2E-F12", "docs/batch-forms.md steps + commands", verdict([n for n in need if n not in guide]))
    lint = sh([sys.executable, "-c", "import sys; sys.path.insert(0, 'skills'); from common_lib.runtime_adapters import lint; "
               "print(lint.missing_targets('.')); print(lint.scan_runtime('.')); print(lint.scan_forms('.'))"], REPO)
    log(["REQ-580b", "REQ-581a"], "E2E-F12", "runtime/forms lint 0 hits + no missing targets",
        verdict([] if lint.returncode == 0 and lint.stdout.split("\n")[:3] == ["[]", "[]", "[]"] else [lint.stdout + lint.stderr]))
    create, run = read("commands/create.md"), read("commands/run.md")
    route = [n for n in ("resident_loop", "F2", "F6a", "runtime", "--probe-forms", "배치 → 스케줄 → 리스너 → db_job") if n not in create]
    route += [n for n in ("F2는 `*BatchBlackBoxTest`", "F6a는 `*ScheduledBlackBoxTest`", "*BatchBlackBoxTest", "*ScheduledBlackBoxTest") if n not in run]
    log(["REQ-550a", "REQ-551a"], "E2E-F12", "routing tables carry form/runtime", verdict(route))


def expected_counts():
    """tests/expected_counts.py (Task 21 이 만든다 — 다섯 E2E 의 수치 단일 출처). 없으면 None."""
    path = REPO / "tests" / "expected_counts.py"
    if not path.exists():
        return None
    import importlib.util
    spec = importlib.util.spec_from_file_location("e2e_expected_counts", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return {k: getattr(mod, k, None) for k in ("HARNESS_CASES", "SELFTEST_SUITES", "PLUGIN_VERSION", "SKILLS")}


def case_f13():
    DOCKER_USED["on"] = True                                  # 자식 E2E 의 RUN_ID 누수 검사를 켠다 (#4)
    p1 = sh([sys.executable, REPO / "tests" / "run_tests.py"], REPO, timeout=1800)
    counts = expected_counts() or {}
    hc, ss_ = counts.get("HARNESS_CASES"), counts.get("SELFTEST_SUITES")
    miss = [] if isinstance(hc, int) and isinstance(ss_, int) else ["tests/expected_counts.py missing or non-int HARNESS_CASES/SELFTEST_SUITES (Task 21): %s" % counts]
    want1 = "%d/%d" % (hc, hc) if isinstance(hc, int) else None
    log(["REQ-594a"], "E2E-F13", LABEL_F13_RUN_TESTS % want1,
        verdict(miss + ([] if p1.returncode == 0 and want1 and want1 in p1.stdout else [p1.stdout[-600:]])))
    p2 = sh([sys.executable, REPO / "tests" / "run_selftests.py"], REPO, timeout=3600, env=java_env())
    want2 = "%d/%d" % (ss_, ss_) if isinstance(ss_, int) else None
    log(["REQ-581b"], "E2E-F13", "run_selftests %s (tests/expected_counts.py)" % want2,
        verdict(miss + ([] if p2.returncode == 0 and want2 and want2 in p2.stdout else [p2.stdout[-600:]])))
    p3 = sh([sys.executable, "-m", "compileall", "-q", "skills", "tests"], REPO)
    log(["REQ-590a"], "E2E-F13", "compileall", verdict([] if p3.returncode == 0 else [(p3.stdout + p3.stderr)[-400:]]))
    for name, req in (("listener", "REQ-592a"), ("scheduled", "REQ-591a"), ("batch", "REQ-590a"), ("dbjob", "REQ-593a")):
        rid = uuid.uuid4().hex[:6]
        SESSION_RUN_IDS.add(rid)
        r = subprocess.run([sys.executable, str(REPO / "tests/e2e" / name / "run_e2e.py"), "--case", "docs_check"], cwd=str(REPO),
                           capture_output=True, text=True, timeout=1200, env={**os.environ, "BBTG_E2E_RUN_ID": rid})
        log([req], "E2E-F13", "%s docs_check (quick subset)" % name, verdict([] if r.returncode == 0 else ["rc=%s %s" % (r.returncode, r.stdout[-600:])]))


def self_check_4c_verdicts():
    """fix round 1 #3: §12.2 REQ 태그 하한(F9_REQUIRED) + 기대 판정 함수 음성 표본 (fake ib — Docker·탐지기 불필요)."""
    import inspect as _inspect
    req_errs = []
    for key, need in F9_REQUIRED.items():
        src = _inspect.getsource(STEPS[key]) + "".join(_inspect.getsource(globals()[h]) for h in F9_CASE_HELPERS[key])
        miss = sorted(need - log_tags(src))
        req_errs += ["%s lacks %s" % (key, miss)] if miss else []
    fake_src = 'def c(ws):\n    log(["REQ-534a"], c, "x", verdict([]))\n    # log(["REQ-542a"], c, "y", verdict([]))\n    _ = ["REQ-537b"]\n'
    req_errs += [] if log_tags(fake_src) == {"REQ-534a"} else ["log_tags reads comments/non-log lists: %s" % log_tags(fake_src)]
    req_errs += [] if set(F9_REQUIRED) == set(F9_STEPS) else ["F9_REQUIRED keys"]
    log(["SELF"], "SELF", "F9_REQUIRED: every §12.2 REQ has a log() line in its case_f9_* (+ helpers); commented-out / non-log tags do not count", verdict(req_errs))

    def bm_of(name, want):
        d = {"name": name, "generation": "supported", "generation_reasons": [], "file_stem": want["file_stem"]}
        for k, v in want.items():
            if v is None:
                continue
            cur, parts = d, k.split(".")
            for part in parts[:-1]:
                cur = cur.setdefault(part, {})
            cur[parts[-1]] = sorted(v)[0] if isinstance(v, set) else v
        return d

    def fake_for(app, mutate=None):
        def fake(path, *args):
            rows = [{"name": n, **{k: w[k] for k in ("runtime", "form", "kind", "scheduler", "lifecycle")}} for n, w in F4C_EXPECT[app].items()]
            if "--list" in args:
                return 0, {"entry_points": rows}, ""
            name = args[args.index("--cron-main") + 1]
            bm = bm_of(name, F4C_EXPECT[app][name])
            if mutate:
                mutate(name, bm)
            return 0, bm, ""
        return fake

    def static_fake(rows):
        return lambda path, *args: (0, {"entry_points": rows}, "")

    real_ib = globals()["ib"]
    out = {}
    try:
        globals()["ib"] = fake_for("cron-utils")
        out["app_ok"] = check_4c_app(Path("x"), F4C_EXPECT["cron-utils"])[0]
        globals()["ib"] = fake_for("cron-utils", lambda n, bm: bm.__setitem__("readiness", {"kind": "agent_marker"}) if n == CU_REPORT else None)
        out["app_bad_field"] = check_4c_app(Path("x"), F4C_EXPECT["cron-utils"])[0]
        globals()["ib"] = fake_for("cron-utils", lambda n, bm: bm.__setitem__("file_stem", "same"))
        out["app_bad_stem"] = check_4c_app(Path("x"), F4C_EXPECT["cron-utils"])[0]
        globals()["ib"] = fake_for("hand-rolled")
        out["app_set_ok"] = check_4c_app(Path("x"), F4C_EXPECT["hand-rolled"])[0]
        ce_ok = [{"name": "com.example.ce.CeMain#purge@0", "runtime": "spring", "form": "unknown", "generation": "unsupported",
                  "generation_reasons": ["form_unknown: spring CronExpression self-scheduling loop"]}]
        globals()["ib"] = static_fake(ce_ok)
        out["static_ok"] = check_4c_static("cron-expression")
        globals()["ib"] = static_fake([{**ce_ok[0], "generation_reasons": ["form_unknown: other"]}])
        out["static_bad_reason"] = check_4c_static("cron-expression")
        cx = [{"name": CX_FILE + "main@0", "runtime": "plain", "generation": "unsupported", "generation_reasons": ["trigger_unavailable: cron4j scheduleFile"]},
              {"name": CX_VENDOR + "close@0", "runtime": "plain", "generation": "unsupported",
               "generation_reasons": ["trigger_unavailable: clock read outside app scope (com.vendor.timeutil.WallClock)"]}]
        globals()["ib"] = static_fake(cx)
        out["cx_ok"] = check_4c_static("cron-unsupported")
        globals()["ib"] = static_fake([cx[0], {**cx[1], "generation": "supported", "generation_reasons": []}])
        out["cx_bad"] = check_4c_static("cron-unsupported")
    finally:
        globals()["ib"] = real_ib
    ok = (out["app_ok"] == [] and len(out["app_bad_field"]) >= 1 and len(out["app_bad_stem"]) >= 1 and out["app_set_ok"] == []
          and out["static_ok"] == [] and len(out["static_bad_reason"]) >= 1 and out["cx_ok"] == [] and len(out["cx_bad"]) >= 1)
    log(["SELF"], "SELF", "check_4c_app/check_4c_static (fake ib): matching rows pass; wrong readiness, shared file_stem, wrong/missing reason fail (M1a·M1c)",
        verdict([] if ok else [out]))
    v = (f9_once_cohab_verdict("t", 1, {"a": 0}), f9_once_cohab_verdict("t", 2, {"a": 0}), f9_once_cohab_verdict("t", -1, {"a": 0}),
         f9_once_cohab_verdict("t", 1, {"a": 1}), f9_once_cohab_verdict("t", 1, {"a": -1}))
    log(["SELF"], "SELF", "f9_once_cohab_verdict: total 1 + cohabitants 0 pass; total 2 / -1, cohabitant 1 / -1 fail (M1d·M4)",
        verdict([] if v[0] == ([], []) and v[1][0] and v[2][0] and v[3][1] and v[4][1] and not v[3][0] else [v]))
    good = [{"tid": "T1", "exit_code": 0, "schema": "app_t1", "schema_tables": ["export_input", "export_result", "export_marker"]},
            {"tid": "T2", "exit_code": 2, "schema": "app_t2", "schema_tables": ["EXPORT_RESULT"]}]
    rec = (f9_os_record_errs(good), f9_os_record_errs([good[0], {**good[1], "exit_code": 0}]),
           f9_os_record_errs([good[0], {**good[1], "schema_tables": ["export_result", "BATCH_JOB_INSTANCE"]}]),
           f9_os_record_errs([good[0], {**good[1], "schema_tables": None}]), f9_os_record_errs([]))
    log(["SELF"], "SELF", "f9_os_record_errs: exit codes [0, 2] + live schema_tables without BATCH_ pass; wrong code, BATCH_ table, missing table list, no records fail (#1·#4)",
        verdict([] if rec[0] == [] and all(rec[1:]) else [rec]))


def self_check_4c():
    """4c 정적 검사 (Docker 불필요): F4C 기대 표, 독립 관측 docker run 라벨(S-I7), README fixture 표 파서, field_errors set 값, 예산 키."""
    import inspect as _inspect
    errs = []
    if set(F4C_EXPECT) != set(F9_APPS) or set(F4C_REASONS) != set(F9_STATIC_APPS) or set(F4C_ROWS) != set(F9_STATIC_APPS):
        errs.append("F4C apps %s / reasons %s" % (sorted(F4C_EXPECT), sorted(F4C_REASONS)))
    for app, table in F4C_EXPECT.items():
        stems = [w.get("file_stem") for w in table.values()]
        errs += ["%s duplicate file_stem" % app] if len(stems) != len(set(stems)) else []
        for name, want in table.items():
            errs += ["%s %s keys %s" % (app, name, sorted(set(want) ^ set(F4C_FIELDS)))] if set(want) != set(F4C_FIELDS) else []
            if not CRON_SELECTOR_RE.match(name) or want.get("kind") != "cron_main" or want.get("form") != "F9" or want.get("runtime") != "plain":
                errs.append("%s %s name/kind/form/runtime" % (app, name))
            if want.get("lifecycle") not in F9_CLASS_SUFFIX:
                errs.append("%s %s lifecycle %s" % (app, name, want.get("lifecycle")))
            if want.get("readiness.kind") == "agent_marker" and not str(want.get("trigger.kind", "")).endswith(".hardcoded"):
                errs.append("%s %s agent_marker only for *_fire targets (hardcoded)" % (app, name))
            if want.get("scheduler") == "hand_rolled" and want.get("readiness.kind") == "agent_marker":
                errs.append("%s %s clock-only agent is not a readiness signal" % (app, name))
    errs += [] if [n.rsplit("@", 1)[1] for n in F4C_EXPECT["cron-utils"]] == ["0", "1", "2"] and CU_SETTLE.endswith("#settle@2") else ["PF-1 cron-utils names"]
    errs += [] if all(t == "*" or t.endswith("#") for rs in F4C_REASONS.values() for t, _p in rs) else ["F4C_REASONS targets"]
    log(["SELF"], "SELF", "F4C_EXPECT/F4C_REASONS table keys, names <FQN>#<method>@<k> (PF-1 report@0/audit@1/settle@2), distinct file_stem per app", verdict(errs))
    fe = (field_errors({"readiness": {"kind": "db_write"}}, {"readiness.kind": {"db_write", "log_literal"}}),
          field_errors({"readiness": {"kind": "agent_marker"}}, {"readiness.kind": {"db_write", "log_literal"}}),
          field_errors({}, {"readiness.kind": None}), field_errors({"readiness": {"kind": "x"}}, {"readiness.kind": None}))
    log(["SELF"], "SELF", "field_errors: set value = one of; None = absent",
        verdict([] if fe[0] == [] and len(fe[1]) == 1 and fe[2] == [] and len(fe[3]) == 1 else [fe]))
    src_errs = []
    for fn in F9_OBS_FUNCS + ("case_f2",):
        obj = globals().get(fn)
        if obj is None:
            src_errs.append("%s missing" % fn)
            continue
        src_errs += ["%s: %s" % (fn, e) for e in docker_run_label_errs(_inspect.getsource(obj))]
    negs = ['    cmd = ["docker", "run", "-d", "--name", n, img]\n',
            '    compose(ws, k, "run", "-d",\n            "scheduled", timeout=300)\n',
            '    cmd = ["docker"] + ["run", "-d", "--name", n] + [img]\n',                                       # M2c 연결 형태
            '    cmd = ["docker", "run", "-d",\n           "--name", n] + list(extra)\n',
            '    ok = ["docker", "run", "--label", "bbtg.run=" + RUN_ID, img]\n    bad = ["docker", "run", img]\n']   # 다른 라벨 있는 호출이 남아도 잡는다
    poss = ['    cmd = ["docker", "run", "-d", "--label", "bbtg.run=" + RUN_ID, img]\n',
            '    compose(ws, k, "run", "-d",\n            "--label", "bbtg.run=" + RUN_ID, "scheduled")\n',
            '    cmd = ["docker", "run", "-d",\n           "--label", "bbtg.run=" + RUN_ID, "--name", n, img]\n',      # M2b 둘째 줄 라벨 — 오탐 없음
            '    cmd = ["docker"] + ["run", "-d"] + ["--label", "bbtg.run=" + RUN_ID, img]\n']
    neg = [len(docker_run_label_errs(s)) for s in negs]
    pos = [docker_run_label_errs(s) for s in poss]
    src_errs += [] if neg == [1, 1, 1, 1, 1] and pos == [[], [], [], []] else ["label checker self-test neg=%s pos=%s" % (neg, pos)]
    src_errs += [] if any(re.search(r'"docker",\s*"run"', _inspect.getsource(globals()[fn])) for fn in F9_OBS_FUNCS if fn in globals()) else ["no docker run found in F9 helpers"]
    log(["SELF"], "SELF", "S-I7: every docker run / compose run built in case_f9_* and helpers carries --label bbtg.run= (checker catches a missing label)", verdict(src_errs))
    readme = ("## x\n### Fixture 프로젝트\n\n| Fixture | 프레임워크 | ORM | 빌드 |\n|---------|---|---|---|\n| springboot-batch | a | b | c |\n"
              "| `java-cron-main` (cron-utils, …) | d | e | f |\n| validate-fixtures | — | — | — |\n\n### 다음\n| skill | y |\n|---|---|\n| inspect-stack | z |\n")
    readme_en = readme.replace("### Fixture 프로젝트", "### Fixture projects")
    parsed = _fixture_table(readme, FIXTURE_HEADINGS["ko"])
    ok_tab = fixture_table_errs(readme, readme_en, ["springboot-batch", "golden", "java-cron-main"], (("inspect-stack", "validate-fixtures"), ("golden",)))
    bad_tab = fixture_table_errs(readme, readme_en, ["springboot-batch", "golden", "java-cron-main", "forms-static"], (("inspect-stack", "validate-fixtures"), ("golden",)))
    log(["SELF"], "SELF", "README fixture table parser (first cells under heading only, backticks/parenthesized sub-apps stripped) + KO/EN vs FIXTURES − excludes",
        verdict([] if parsed == {"springboot-batch", "java-cron-main", "validate-fixtures"} and ok_tab == [] and len(bad_tab) == 2
                else [parsed, ok_tab, bad_tab]))
    ex = expected_excludes()
    log(["SELF"], "SELF", "tests/expected_counts.py README_FIXTURE_EXCLUDES = (inspect-stack, validate-fixtures), FIXTURE_KEY_EXCLUDES = (golden,)",
        verdict([] if ex == (("inspect-stack", "validate-fixtures"), ("golden",)) else [ex]))
    bud = [k for k in F9_STEPS if not isinstance(CASE_BUDGET.get(k), int)]
    log(["SELF"], "SELF", "CASE_BUDGET has a per-app f9-* key (PF-5)", verdict(bud))
    lab = [] if all(F9_FAIL_METHOD_RX.search(m) for m in ("failureStops_settle", "failureContinues_execute", "oneShotFailure_export")) and \
        not any(F9_FAIL_METHOD_RX.search(m) for m in ("failureControl_settle", "clockShift_close", "oneShot_export")) else ["F9_FAIL_METHOD_RX"]
    lab += [] if FAIL_METHOD_RX.pattern == r"^(failureStops|timerSiblingStopsOnFailure|jobFailure)_" and not FAIL_METHOD_RX.search("failureContinues_x") \
        and not FAIL_METHOD_RX.search("oneShotFailure_x") else ["4b FAIL_METHOD_RX widened: %s" % FAIL_METHOD_RX.pattern]
    log(["SELF"], "SELF", "F9_FAIL_METHOD_RX: failureStops/failureContinues/oneShotFailure match, control/happy do not; 4b FAIL_METHOD_RX unchanged", verdict(lab))
    self_check_4c_verdicts()
    ov = Path(mk_tmp())
    (ov / "src" / "main" / "resources").mkdir(parents=True)
    (ov / "src" / "main" / "resources" / "app.properties").write_text("db.url=jdbc:mysql://localhost:3306/app\nreport.cron=0 4 * * *\n", encoding="utf-8")
    od = f9_overlay(ov, "T%sobs9" % RUN_ID, {"app.properties": {"db.url": "jdbc:mysql://db:3306/s", "db.user": "u"}})
    got = (od / "app.properties").read_text(encoding="utf-8") if od else ""
    log(["SELF"], "SELF", "f9_overlay: classpath file copy with overridden keys replaced/appended, other keys kept; overlay_residue sees it",
        verdict([] if got == "db.url=jdbc:mysql://db:3306/s\nreport.cron=0 4 * * *\ndb.user=u\n" and overlay_residue(ov) == ["T%sobs9" % RUN_ID] else [got]))
    pr, files, envs, perr = f9_obs_overrides(ov, {"overrides": [{"key": "db.url", "role": "db_url", "via": "overlay_file", "source": {"file": "app.properties"}},
                                                                {"key": "db.user", "role": "db_user", "via": "jvm_sysprop"},
                                                                {"key": "PARTNER", "role": "base_url", "via": "env"},
                                                                {"key": "x", "role": "schedule", "via": "cli_arg"}]}, "sch", ("", "u", "p", "d"), "Tt1")
    log(["SELF"], "SELF", "f9_obs_overrides: overlay_file/jvm_sysprop/env channels by role, non-DB roles ignored",
        verdict([] if pr == ["-Ddb.user=u"] and files == {"app.properties": {"db.url": "jdbc:mysql://db:3306/sch?connectionTimeZone=UTC"}}
                and envs == {"PARTNER": "http://wiremock:8080/t/Tt1"} and perr == [] else [pr, files, envs, perr]))


def self_check():
    """Docker 없이 도는 순수 함수 검사."""
    sample = ('<testsuite><testcase classname="a.b.X" name="ok"/><testcase classname="a.b.X" name="bad">'
              '<failure message="resident effect not observed within 20s (allowance 12s): observed=0"/></testcase></testsuite>')
    d = Path(mk_tmp()) / "target" / "surefire-reports"
    d.mkdir(parents=True)
    (d / "TEST-a.b.X.xml").write_text(sample, encoding="utf-8")
    res = surefire(d.parent.parent)
    log(["SELF"], "SELF", "surefire parser", verdict([] if res.get(("X", "ok"), ("",))[0] == "pass" and NOT_OBSERVED_RX.search(res[("X", "bad")][1]) else [res]))
    log(["SELF"], "SELF", "STATIC_EXPECT covers 10 apps", verdict([] if len(STATIC_EXPECT) == 10 else [len(STATIC_EXPECT)]))
    kind_errs = []
    for name in EXISTING:                              # S-I2: 기대표가 실제 --list 의 kind 를 모두 덮는가 (Docker 불필요)
        rc, d, _o = ib(REPO / "tests" / name, "--list", "--no-save")
        extra = sorted({e["kind"] for e in d.get("entry_points", [])} - set(EXISTING_FORMS[name]))
        extra += ["missing:" + k for k in sorted(EXISTING_REQUIRED_KINDS[name] - {e["kind"] for e in d.get("entry_points", [])})]
        if rc != 0 or extra:
            kind_errs.append("%s rc=%s kinds not in EXISTING_FORMS: %s" % (name, rc, extra))
    log(["SELF"], "SELF", "EXISTING_FORMS covers every kind of the 4 existing fixtures (real --list)", verdict(kind_errs))
    table = "## 지원 배치 형태\n| 형태 | 내용 | runtime | 트리거 | 격리 | 상태 | 한계 |\n|---|---|---|---|---|---|---|\n| F2 | x | spring | y | 공유 DB + tid | 지원(4a) | z |\n"
    log(["SELF"], "SELF", "README table parser", verdict([] if _table_rows(table, "지원 배치 형태") == {"F2": ["F2", "x", "spring", "y", "공유 DB + tid", "지원(4a)", "z"]} else ["parser"]))
    rblob = "x\nnote: SUT ready (readiness=log_literal, entry=settle-job) after 812ms — c\n"
    rneg = [readiness_used(rblob, "settle-job", "log_literal"), readiness_used(rblob, "archive-job", "log_literal"),
            readiness_used(rblob, "settle-job", "db_write"), readiness_used(rblob, "settle", "log_literal"), readiness_used(rblob, None, "log_literal")]
    log(["SELF"], "SELF", "readiness_used: same entry+kind passes; other entry, other kind, entry prefix, missing stem fail (task-17 #4)",
        verdict([] if rneg[0] == [] and all(rneg[1:]) else [rneg]))
    pm_res = {("D", "executorProperty_tick"): ("pass", ""), ("D", "periodShrink_tick"): ("fail", "override not effective: only 1 of 2 effects within 30s (allowance 10s)"),
              ("E", "executorProperty_tick"): ("fail", "override not effective: 기본 스키마 행 수 변화"), ("E", "periodShrink_tick"): ("fail", "resident effect not observed within 30s")}
    pm = {"executorProperty_tick": ("pass", None), "periodShrink_tick": ("fail", PERIOD_NOT_EFFECTIVE_RX)}
    log(["SELF"], "SELF", "per_method_errs: pass+launcher message ok; other method's 'override not effective' does not satisfy periodShrink (task-18 #2)",
        verdict([] if per_method_errs(pm_res, "D", pm) == [] and len(per_method_errs(pm_res, "E", pm)) == 2 else [per_method_errs(pm_res, "D", pm), per_method_errs(pm_res, "E", pm)]))
    log(["SELF"], "SELF", "EXITED_RX", verdict([] if EXITED_RX.search("x SUT exited before effect (exit 137) y") and not EXITED_RX.search("SUT exited before effect") else ["rx"]))
    java = Path(mk_tmp()) / "T.java"
    java.write_text('class T {\n @Test void a_one() {}\n @Test public void b_two() {}\n'
                    ' @Test @DisplayName("x (y) z") void c_three() {}\n @Test\n @DisplayName("p)q") public void d_four() {}\n void notTest() {}\n}\n', encoding="utf-8")
    got = _test_methods(java)
    log(["SELF"], "SELF", "_test_methods: plain, public, DisplayName with ')'", verdict([] if got == {"a_one", "b_two", "c_three", "d_four"} else [sorted(got)]))
    tdir, exd = Path(mk_tmp()), Path(mk_tmp())
    (tdir / "Same.java").write_text("package ${PACKAGE};\nclass Same { int a = 1; }\n", encoding="utf-8")
    (tdir / "Drift.java").write_text("package ${PACKAGE};\nclass Drift { int a = 1; }\n", encoding="utf-8")
    jd = exd / "src" / "test" / "java" / "x" / "blackbox"
    jd.mkdir(parents=True)
    (jd / "Same.java").write_text("package x.blackbox;\nclass Same { int a = 1; }\n", encoding="utf-8")
    (jd / "Drift.java").write_text("package x.blackbox;\nclass Drift { int a = 2; }\n", encoding="utf-8")
    (jd / "OwnTest.java").write_text("package x.blackbox;\nclass OwnTest {}\n", encoding="utf-8")
    drift = support_drift(exd, (tdir,))
    log(["SELF"], "SELF", "support_drift: package-only difference passes, body drift detected, non-template classes ignored",
        verdict([] if len(drift) == 1 and drift[0].startswith("Drift.java:") else [drift]))
    ws = Path(mk_tmp())
    for n in ("T%sA" % RUN_ID, "PROBE-x-1", "Tother", "keep"):
        (ws / "docker" / "bbtg-overlay" / n).mkdir(parents=True)
    (ws / "docker" / "bbtg-overlay" / ("T%sFILE" % RUN_ID)).write_text("", encoding="utf-8")
    log(["SELF"], "SELF", "overlay_residue filter (dirs T<RUN_ID>*/PROBE-* only)", verdict([] if overlay_residue(ws) == sorted(["T%sA" % RUN_ID, "PROBE-x-1"]) else [overlay_residue(ws)]))
    real_run, calls = subprocess.run, []
    FAKE = {"rc": 0, "out": "a\nb\n"}

    class _P:
        def __init__(self, rc, out):
            self.returncode, self.stdout, self.stderr = rc, out, ""

    def fake(cmd, **kw):
        calls.append((list(cmd), kw))
        return _P(FAKE["rc"], FAKE["out"])

    subprocess.run = fake
    try:
        ids = leaked_containers("zz")
        filt = "label=bbtg.run=zz" in calls[-1][0]
        FAKE["rc"] = 1
        try:
            leaked_containers("zz")
            raised = False
        except RuntimeError:
            raised = True
        FAKE["rc"], FAKE["out"] = 0, "c1 bbtg_probe_zz_abc123 zz\nc2 bbtg_probe_other_def456 other\nc3 bbtg_probe_zz_0a0a0a \n"
        probes = probe_leaks(["zz"])
        probe_filt = "label=bbtg.probe" in calls[-1][0]
        FAKE["rc"], FAKE["out"] = 1, ""
        try:
            probe_leaks(["zz"])
            probe_raised = False
        except RuntimeError:
            probe_raised = True
        saved_start = RUN_START["t"]
        CURRENT["case"] = "f12"
        RUN_START["t"] = time.time()                       # 남은 전체 예산 ≈ BUDGET — 케이스 상한(f12)에 잘리면 안 된다
        sh(["x"], ".", timeout=1000)
        not_case_capped = calls[-1][1]["timeout"]
        RUN_START["t"] = time.time() - (BUDGET - 100)      # 남은 전체 예산 ≈ 100초 → 그 값으로 잘린다
        sh(["x"], ".", timeout=1000)
        remaining_capped = calls[-1][1]["timeout"]
        RUN_START["t"] = time.time() - (BUDGET + 500)      # 예산 소진 → 하한 SH_MIN_TIMEOUT
        sh(["x"], ".", timeout=1000)
        floor_capped = calls[-1][1]["timeout"]
        down(Path("."), "f2")                              # finally 정리는 예산과 무관한 고정 시한
        down_timeout = calls[-1][1]["timeout"]
        CURRENT["case"] = "f13"
        sh(["x"], ".", timeout=1000)
        uncapped = calls[-1][1]["timeout"]
    finally:
        subprocess.run = real_run
        CURRENT["case"] = None
        RUN_START["t"] = saved_start
    log(["SELF"], "SELF", "leaked_containers filter + docker failure raises", verdict([] if ids == ["a", "b"] and filt and raised else [ids, filt, raised]))
    log(["SELF"], "SELF", "probe_leaks: label=bbtg.probe, own RUN_ID/schema prefix only, docker failure raises",
        verdict([] if probes == ["c1", "c3"] and probe_filt and probe_raised else [probes, probe_filt, probe_raised]))
    budget_ok = (not_case_capped > CASE_BUDGET["f12"] and not_case_capped == 1000 and 95 <= remaining_capped <= 100
                 and floor_capped == SH_MIN_TIMEOUT and down_timeout == DOWN_TIMEOUT and uncapped == 1000)
    log(["SELF"], "SELF", "sh(): not cut at case cap (f12=%s); cut at remaining total budget (BUDGET %ss, floor %ss); down() fixed %ss; f13 untouched"
        % (CASE_BUDGET["f12"], BUDGET, SH_MIN_TIMEOUT, DOWN_TIMEOUT),
        verdict([] if budget_ok else [not_case_capped, remaining_capped, floor_capped, down_timeout, uncapped]))
    cons = [] if all(s in STEPS for v in CASE_IDS.values() for s in v) and set(ORDER) <= set(STEPS) and set(NEEDS_WS) <= set(STEPS) else ["CASE_IDS/ORDER/NEEDS_WS vs STEPS"]
    cons += [] if set(NEEDS_WS) == set(ALL_WS) == set(PROJECT) and set(ALL_WS) <= set(BASE_PKG) else ["NEEDS_WS/ALL_WS/PROJECT/BASE_PKG keys"]
    cons += [] if set(EXTRA_WORKSPACES) == set(F9_STEPS) - {"f9-static"} and "f9-static" not in NEEDS_WS and not set(EXTRA_WORKSPACES) & set(KIND_SRC) \
        else ["EXTRA_WORKSPACES must be the F9 app steps (f9-static has no workspace, no overlap with KIND_SRC)"]
    cons += [] if CASE_IDS.get("E2E-F9") == F9_STEPS and all(CASE_IDS.get("E2E-" + s.upper()) == [s] for s in F9_STEPS) else ["CASE_IDS E2E-F9 / per-app ids"]
    cons += [] if ORDER == ["f1", "f2", "f3", "f5", "f6", "f7", "f8", "f9-cu", "f9-c4j", "f9-hr", "f9-hrc", "f9-os", "f9-static", "f10", "f11", "f12"] else ["ORDER %s" % ORDER]
    cons += [] if all(EXTRA_WORKSPACES[F9_KEY[a]] == (JCM / a, EX_F9 / a) for a in F9_APPS) and \
        [BASE_PKG[F9_KEY[a]] for a in F9_APPS] == ["com.example.cu", "com.example.c4j", "com.example.hr", "com.example.hrc", "com.example.os"] else ["F9 workspace/package table"]
    cons += [] if all(PROJECT[k] == "bbtg-e2e-%s-%s" % (k, RUN_ID) for k in PROJECT) else ["PROJECT naming"]
    cons += [] if all(("E2E-" + k.upper()) in CASE_IDS for k in ("f3", "f5", "f7", "f8", "f10")) else ["CASE_IDS lacks 4b cases"]
    cons += [] if set(F6A_METHODS) == set(F6A_CLASSES) else ["F6A_METHODS keys != F6A_CLASSES"]
    cons += [] if set(CASE_BUDGET) == set(ORDER) else ["CASE_BUDGET keys != ORDER"]
    apps = {"runtime-conflict", "remote-config", "overlap-loops", "runner-inline", "postconstruct-inline", "ready-ready-unordered",
            "job-operator", "hardcoded-jdbc", "fs-config", "read-only-loop"}
    cons += [] if set(STATIC_EXPECT) == apps else ["STATIC_EXPECT keys %s" % sorted(set(STATIC_EXPECT) ^ apps)]
    log(["SELF"], "SELF", "table consistency (CASE_IDS/STEPS/ORDER, F6A_METHODS, CASE_BUDGET, STATIC_EXPECT app names)", verdict(cons))
    exp_errs = []
    for fx, table in F4B_EXPECT.items():
        if fx not in F4B_FIXTURES:
            exp_errs.append("%s not in F4B_FIXTURES" % fx)
        stems = [w["file_stem"] for w in table.values() if "file_stem" in w]
        exp_errs += ["%s duplicate file_stem" % fx] if len(stems) != len(set(stems)) else []
        for name, want in table.items():
            exp_errs += ["%s %s unknown key %s" % (fx, name, k) for k in want if k not in F4B_FIELDS]
            exp_errs += ["%s %s missing %s" % (fx, name, k) for k in ("runtime", "form", "kind") if k not in want]
            if want.get("kind") not in SELECTOR_FLAG:
                exp_errs.append("%s %s kind %s has no selector flag" % (fx, name, want.get("kind")))
            if ("quartz.sched_name" in want) != (want.get("kind") == "quartz_job"):
                exp_errs.append("%s %s quartz.sched_name only for quartz_job" % (fx, name))
            if want.get("generation") != "unsupported" and want.get("runtime") in ("spring", "plain") and "readiness.kind" not in want:
                exp_errs.append("%s %s non-Boot supported entry lacks readiness.kind" % (fx, name))
            if want.get("runtime") == "boot" and "readiness.kind" in want:
                exp_errs.append("%s %s Boot entry must not expect readiness.kind" % (fx, name))
            if want.get("kind") == "quartz_job" and not re.fullmatch(r"[A-Za-z0-9_]+/[A-Za-z0-9_]+\.[A-Za-z0-9_]+", name):
                exp_errs.append("%s quartz name format <SCHED>/<group>.<name>" % name)
            if want.get("kind") == "executor_task" and not (name.endswith("#") or re.fullmatch(r"[\w.$]+#\w+@\d+", name)):
                exp_errs.append("%s executor name format <FQN>#<method>@<k>" % name)
    exp_errs += [] if len(F4B_EXPECT["java-executor"]) == 8 and len(F4B_EXPECT["spring-quartz-plain"]) == 5 else ["entry counts (java-executor 8, spring-quartz-plain 5)"]
    exp_errs += [] if all(F4B_EXPECT["spring-quartz-plain"][n]["injection.mode"] == "agent" for n in F4B_EXPECT["spring-quartz-plain"]) else ["sqp injection.mode != agent"]
    exp_errs += [] if set(STATIC_EXPECT_4B) | set(STATIC_FIELDS_4B) == {
        "quartz-clustered", "quartz-ambiguous", "quartz-dynamic-name", "quartz-prefix", "quartz-default-file", "quartz-local-override",
        "executor-no-signal", "executor-https-hardcoded", "executor-spring-runtime", "executor-lambda-register", "executor-no-debug"} else ["forms-static 4b app set"]
    log(["SELF"], "SELF", "F4B_EXPECT table keys/formats (sched_name only Quartz, readiness only non-Boot, distinct file_stem) + forms-static 4b 11 apps", verdict(exp_errs))
    label_errs = []
    src_text = Path(__file__).read_text(encoding="utf-8")
    for grp in re.findall(r"\blog\(\[([^\]]*)\]", src_text):
        for tok in re.findall(r'"([^"]*)"', grp):
            if not LABEL_REQ_RX.match(tok):
                label_errs.append(tok)
    log(["SELF"], "SELF", "every log() label REQ-ID matches REQ-\\d{3}[a-z]?\\d? (or SELF/?)", verdict(sorted(set(label_errs))))
    compose_txt = '    environment: { MYSQL_ROOT_PASSWORD: root_pass, MYSQL_DATABASE: "sqdb", MYSQL_USER: "sq_user", MYSQL_PASSWORD: "app_pass" }\n'
    cws = Path(mk_tmp())
    (cws / "docker").mkdir()
    (cws / COMPOSE_FILE).write_text(compose_txt, encoding="utf-8")
    log(["SELF"], "SELF", "compose_db parser (db/user/password from frozen compose)",
        verdict([] if compose_db(cws) == ("jdbc:mysql://localhost:13307/sqdb?connectionTimeZone=UTC", "sq_user", "app_pass", "sqdb") else [compose_db(cws)]))
    res = {("K", "quartzNudge_a"): ("pass", ""), ("K", "jobFailure_b"): ("pass", ""), ("K", "controlGroup_c"): ("fail", "x")}
    cg = (class_green(res, "K", "quartzNudge_", need=(FAIL_METHOD_RX,)), class_green(res, "Z"), class_green({("K", "a"): ("pass", "")}, "K", "quartzAgent_"),
          class_green({("K", "failureStops_a"): ("pass", ""), ("K", "b_control"): ("pass", "")}, "K", need=(CONTROL_METHOD_RX, FAIL_METHOD_RX)),
          class_green({("K", "executorAgent_runFailTask"): ("pass", ""), ("K", "failureControl_runFailTask"): ("pass", "")}, "K", need=(CONTROL_METHOD_RX, FAIL_METHOD_RX)))
    log(["SELF"], "SELF", "class_green: non-pass method, missing class, missing prefix, need regexes",
        verdict([] if cg[0] == ["K#controlGroup_c=fail"] and cg[1] == ["Z: no test results"] and len(cg[2]) == 1 and cg[3] == [] and len(cg[4]) == 1 else [cg]))
    rn = resolve_names({"com.example.mix.StatsPoller#start@1": {}, "com.example.mix.LedgerLoop#init": {}, "a.B#x@1": {}, "a.B#y@1": {}},
                       ["com.example.mix.StatsPoller#", "com.example.mix.LedgerLoop#init", "a.B#", "missing#"])
    log(["SELF"], "SELF", "resolve_names: class-prefix match exactly one row, exact names, ambiguous/missing → None",
        verdict([] if rn == {"com.example.mix.StatsPoller#": "com.example.mix.StatsPoller#start@1", "com.example.mix.LedgerLoop#init": "com.example.mix.LedgerLoop#init",
                             "a.B#": None, "missing#": None} else [rn]))
    fe = field_errors({"trigger": {"kind": "quartz.jdbc"}, "generation": "unsupported", "generation_reasons": ["coexisting_conflict: x"],
                       "cohabitants_uncontrolled": ["b", "a"], "overrides": [{"via": "overlay_file", "via_reason": "local_override"}]},
                      {"trigger.kind": "quartz.jdbc", "reason": "coexisting_conflict:", "cohabitants_uncontrolled": ["a", "b"],
                       "overrides.via_reason": ("overlay_file", "local_override"), "injection.mode": "agent"})
    log(["SELF"], "SELF", "field_errors: dotted path, reason prefix, sorted cohabitants, via_reason pair; missing field reported",
        verdict([] if len(fe) == 1 and fe[0].startswith("injection.mode=None") else [fe]))
    ee = (entry_errors({"generation": "unsupported", "generation_reasons": ["trigger_unavailable: x"], "form": "F3"}, {"form": "F3"}),
          entry_errors({"generation": "supported", "generation_reasons": ["warning: y"], "form": "F3"}, {"form": "F3"}),
          entry_errors({"generation": "supported", "generation_reasons": [], "form": "F3"}, {"form": "F3"}),
          entry_errors({"generation": "unsupported", "generation_reasons": ["coexisting_conflict: z"]}, {"generation": "unsupported", "reason": "coexisting_conflict:"}),
          entry_errors({"generation": "unsupported", "generation_reasons": [], "form": "F3"}, {"form": "F3"}))   # 사유 없는 unsupported 도 기본값으로 잡힌다
    log(["SELF"], "SELF", "entry_errors: default generation=supported; supported must have no reasons; explicit unsupported passes",
        verdict([] if any(e.startswith("generation=") for e in ee[0]) and len(ee[1]) == 1 and ee[2] == [] and ee[3] == []
                and ee[4] == ["generation='unsupported' (want 'supported')"] else [ee]))
    good = ('assertEquals(0, schema.db().count("SELECT COUNT(*) FROM purge_log"), "purgeJob 무력화");\n'
            'assertTrue(seen - sut.baseline() >= 1, "stats 증가분");\n')
    bad_src = 'assertTrue(seen >= 1, "stats");\n'
    sh_ = (source_has({"A": good}, "A", COHAB_ZERO_RX, "c"), source_has({"A": good}, "A", DELTA_RX, "d"),
           source_has({"A": bad_src}, "A", COHAB_ZERO_RX, "c"), source_has({"A": bad_src}, "A", DELTA_RX, "d"), source_has({}, "A", DELTA_RX, "d"))
    log(["SELF"], "SELF", "COHAB_ZERO_RX/DELTA_RX pattern contract: 4a-style assertions match, plain green-only source does not",
        verdict([] if sh_[0] == [] and sh_[1] == [] and all(len(x) == 1 for x in sh_[2:]) else [sh_]))
    audit_ok = 'assertEquals(0, s.db().count("SELECT COUNT(*) FROM mix_audit"), "com.example.mix.AuditPoller#start@1 무력화");\n'
    audit_bad = ['assertEquals(0, s.db().count("SELECT COUNT(*) FROM mix_stats"), "com.example.mix.StatsPoller#start@1 무력화");\n',
                 'assertTrue(s.db().count("SELECT COUNT(*) FROM mix_audit") >= 0, "com.example.mix.AuditPoller#start@1 무력화");\n']
    log(["SELF"], "SELF", "AUDIT_ZERO_RX: mix_audit == 0 with the AuditPoller 무력화 message matches; other table / non-zero form does not (fix wave B)",
        verdict([] if AUDIT_ZERO_RX.search(audit_ok) and not any(AUDIT_ZERO_RX.search(b) for b in audit_bad) else ["AUDIT_ZERO_RX"]))
    aws = Path(mk_tmp())
    (aws / "docker" / "bbtg-agent-cfg").mkdir(parents=True)
    for n in ("T%sA.properties" % RUN_ID, "Tother.properties", "keep.properties"):
        (aws / "docker" / "bbtg-agent-cfg" / n).write_text("", encoding="utf-8")
    log(["SELF"], "SELF", "agent_cfg_residue filter (T<RUN_ID>* only)", verdict([] if agent_cfg_residue(aws) == ["T%sA.properties" % RUN_ID] else [agent_cfg_residue(aws)]))
    self_check_4c()
    self_check_fixture_map()
    cleanup_tmp()
    n_ok = sum(r["status"].startswith("PASS") for r in RESULTS)
    print("self-check: %d/%d passed" % (n_ok, len(RESULTS)), flush=True)
    return 1 if any(not r["status"].startswith("PASS") for r in RESULTS) else 0


def self_check_fixture_map():
    """4d --fixture-map (R-16): 매핑을 적용해도 작업공간·케이스 키 집합이 그대로이고 값만 바뀐다; 플래그 없는 기본값 = 지금 상수; _build_argv 네 빌드."""
    errs = []
    defaults = {"f2": ("spring6", PLAIN), "f3": ("spring6", SQP), "f8": ("plain_java17", JX)}
    for k, (adapter, fixture) in defaults.items():
        if EXPECT_RT[k] != {"runtime_image": "eclipse-temurin:17-jre", "adapter": adapter, "java_release": 17, "build": "maven", "lib_dir": "target/bbtg-lib"}:
            errs.append("default EXPECT_RT[%s]=%s" % (k, EXPECT_RT[k]))
        if KIND_SRC[k][0] != fixture or TEST_CLASSES[k] != "target/test-classes":
            errs.append("default KIND_SRC/TEST_CLASSES[%s]" % k)
    errs += [] if F2_DB["f2"] is PLAIN_DB and not VARIANT and "BBTG_BUILD_JAVA_HOME" not in java_env() else ["default F2_DB/VARIANT/java_env"]
    errs += [] if _build_argv(None) == ["mvn", "-q", "-B", "-DskipTests", "package"] else ["_build_argv(None)=%s" % _build_argv(None)]
    mk = lambda build, runtime="spring": VP.Variant(name="x", dir=REPO, build=build, runtime=runtime)
    gws = Path(mk_tmp())
    (gws / "gradlew").write_text("", encoding="utf-8")
    argvs = {"maven": _build_argv(mk("maven")), "gradle": _build_argv(mk("gradle")), "gradle-boot": _build_argv(mk("gradle", "boot")),
             "gradle-wrapper": _build_argv(mk("gradle"), gws), "ant": _build_argv(mk("ant", "plain")), "eclipse": _build_argv(mk("eclipse"))}
    want = {"maven": ["mvn", "-q", "-B", "-DskipTests", "package"], "gradle": ["gradle", "-q", "jar"], "gradle-boot": ["gradle", "-q", "bootJar"],
            "gradle-wrapper": ["./gradlew", "-q", "jar"], "ant": None, "eclipse": None}
    errs += ["_build_argv[%s]=%s (want %s)" % (k, argvs[k], want[k]) for k in want if argvs[k] != want[k]]
    mapping = parse_fixture_map("F2=tests/variants/spring5-batch-plain,F3=tests/variants/spring5-quartz-plain,F8=tests/variants/gradle-java-executor")
    tb = fixture_map_tables(mapping)
    errs += [] if set(tb["ALL_WS"]) == set(ALL_WS) == set(PROJECT) == set(NEEDS_WS) and set(tb["KIND_SRC"]) == set(KIND_SRC) and set(tb["BASE_PKG"]) == set(BASE_PKG) \
        else ["key sets changed by --fixture-map"]
    errs += [] if ORDER == ["f1", "f2", "f3", "f5", "f6", "f7", "f8", "f9-cu", "f9-c4j", "f9-hr", "f9-hrc", "f9-os", "f9-static", "f10", "f11", "f12"] \
        and sorted(CASE_IDS) == sorted(set(CASE_IDS)) and set(STEPS) >= set(ORDER) else ["ORDER/CASE_IDS"]
    vdir = REPO / "tests" / "variants"
    got = {"f2.fixture": tb["KIND_SRC"]["f2"][0], "f2.frozen": tb["ALL_WS"]["f2"][1], "f2.adapter": tb["EXPECT_RT"]["f2"]["adapter"],
           "f3.java": tb["EXPECT_RT"]["f3"]["java_release"], "f8.image": tb["EXPECT_RT"]["f8"]["runtime_image"], "f8.lib": tb["EXPECT_RT"]["f8"]["lib_dir"],
           "f8.test_classes": tb["TEST_CLASSES"]["f8"], "f8.pkg": tb["BASE_PKG"]["f8"], "f6": tb["ALL_WS"]["f6"], "variants": sorted(tb["VARIANT"])}
    exp = {"f2.fixture": vdir / "spring5-batch-plain", "f2.frozen": REPO / "examples" / "variants" / "spring5-batch-plain", "f2.adapter": "spring5",
           "f3.java": 11, "f8.image": "eclipse-temurin:21-jre", "f8.lib": "build/bbtg-lib", "f8.test_classes": "build/classes/java/test",
           "f8.pkg": "com.example.jx", "f6": ALL_WS["f6"], "variants": ["f2", "f3", "f8"]}
    errs += ["%s=%s (want %s)" % (k, got[k], exp[k]) for k in exp if got[k] != exp[k]]
    errs += [] if KIND_SRC["f2"][0] == PLAIN and not VARIANT else ["fixture_map_tables mutated module tables"]
    bad = []
    for text in ("F6=tests/variants/multimodule", "F2", "F9=x", "F2="):
        try:
            parse_fixture_map(text)
            bad.append(text)
        except ValueError:
            pass
    errs += ["parse_fixture_map accepted %s" % bad] if bad else []
    log(["SELF"], "SELF", "--fixture-map: defaults = current constants, keys unchanged (ALL_WS/PROJECT/NEEDS_WS/ORDER/CASE_IDS), values from variant.json, "
        "only F2/F3/F8 keys, _build_argv maven/gradle/bootJar/wrapper/ant/eclipse", verdict(errs))


STEPS = {"f1": case_f1, "f2": case_f2, "f3": case_f3, "f5": case_f5, "f6": case_f6, "f7": case_f7, "f8": case_f8, "f10": case_f10,
         "f11": case_f11, "f12": case_f12, "f13": case_f13,
         "f9-cu": case_f9_cu, "f9-c4j": case_f9_c4j, "f9-hr": case_f9_hr, "f9-hrc": case_f9_hrc, "f9-os": case_f9_os, "f9-static": case_f9_static}
F9_STEPS = ["f9-cu", "f9-c4j", "f9-hr", "f9-hrc", "f9-os", "f9-static"]
ORDER = ["f1", "f2", "f3", "f5", "f6", "f7", "f8"] + F9_STEPS + ["f10", "f11", "f12"]
CASE_IDS = {"E2E-F1": ["f1"], "E2E-F2": ["f2"], "E2E-F3": ["f3"], "E2E-F5": ["f5"], "E2E-F6": ["f6"], "E2E-F7": ["f7"], "E2E-F8": ["f8"],
            "E2E-F9": list(F9_STEPS), **{"E2E-" + s.upper(): [s] for s in F9_STEPS},          # E2E-F9(전체) + 앱별 E2E-F9-CU … (부분 실행)
            "E2E-F10": ["f10"], "E2E-F11": ["f11"], "E2E-F12": ["f12"], "docs_check": ["f12"], "E2E-F13": ["f13"]}
NEEDS_WS = {k: k for k in list(KIND_SRC) + list(EXTRA_WORKSPACES)}   # 작업공간(fixture + 고정 예제)이 필요한 케이스 — f9-static 은 작업공간 없음(제외)
ALL_CASES = ["E2E-" + s.upper() for s in ORDER]               # --all (REQ-596a 예산 대상)


def teardown_all(workspaces: dict, keep: bool):
    CURRENT["case"] = None                                    # 마지막 케이스의 시한 상한이 정리를 자르지 않게 한다 (#3)
    problems = []
    for kind, ws in workspaces.items():
        problems += ["overlay[%s]=%s" % (kind, x) for x in overlay_residue(ws)]
        problems += ["agent-cfg[%s]=%s" % (kind, x) for x in agent_cfg_residue(ws)]
        problems += ["probe-registry[%s]=%s" % (kind, p.name) for p in sorted((ws / ".bbtg/artifacts/test-env/probe-resources").glob("*.json"))]   # (#11)
        try:
            down(ws, kind)
        except Exception as exc:  # noqa: BLE001
            problems.append("down[%s] failed: %s" % (kind, exc))
        if not keep:
            shutil.rmtree(ws, ignore_errors=True)
    cleanup_tmp()
    if DOCKER_USED["on"]:
        try:
            for rid in sorted(SESSION_RUN_IDS):
                left = leaked_containers(rid)
                if left:
                    problems.append("containers[%s]=%s" % (rid, left))
                    subprocess.run(["docker", "rm", "-f"] + left, capture_output=True)
            probe_left = probe_leaks(sorted(SESSION_RUN_IDS))
            if probe_left:
                problems.append("probe-containers(label bbtg.probe)=%s" % probe_left)
                subprocess.run(["docker", "rm", "-f"] + probe_left, capture_output=True)
            problems += ["project=%s" % p for p in project_leaks()]
        except Exception as exc:  # noqa: BLE001
            problems.append("leak check could not run: %s" % exc)
    log(["REQ-595a"], "teardown", "leak check (RUN_ID %s / projects %s): containers(bbtg.run + bbtg.probe)·projects·overlay·agent cfg·probe registry 0" % (sorted(SESSION_RUN_IDS), sorted(SESSION_PROJECTS)),
        verdict(problems))


def main():
    signal.signal(signal.SIGTERM, lambda s, f: sys.exit(143))
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--regression", action="store_true")
    ap.add_argument("--keep", action="store_true")
    ap.add_argument("--self-check", action="store_true")
    ap.add_argument("--fixture-map", default=None, help="4d: F2=<variant dir>,F3=<dir>,F8=<dir> — f2·f3·f8 작업공간 값만 덮는다 (spec §12.4)")
    a = ap.parse_args()
    if a.self_check:
        sys.exit(self_check())
    if a.fixture_map:
        try:
            apply_fixture_map(parse_fixture_map(a.fixture_map))
        except ValueError as exc:
            ap.error(str(exc))
    ids = list(a.case) + (ALL_CASES if a.all else []) + (["E2E-F13"] if a.regression else [])
    if not ids:
        ap.error("--all, --regression, --case, --self-check 중 하나가 필요합니다")
    unknown = [c for c in ids if c not in CASE_IDS]
    if unknown:
        print("알 수 없는 케이스: %s" % unknown, file=sys.stderr)
        sys.exit(2)
    steps = sorted({s for c in ids for s in CASE_IDS[c]}, key=lambda s: ORDER.index(s) if s in ORDER else 99)
    start, workspaces = time.time(), {}
    RUN_START["t"] = start
    try:
        for s in steps:
            t0 = time.time()
            CURRENT["case"] = s
            try:
                if s in NEEDS_WS:
                    fixture, example = ALL_WS[s]
                    if s in EXTRA_WORKSPACES:                     # 4c: 앱마다 고정 예제 존재를 기록 (없으면 그 앱 케이스 red — Task 17)
                        log(["REQ-571a"], "E2E-" + s.upper(), "examples/forms/f9/%s present" % f9_app(s),
                            verdict([str(x.relative_to(REPO)) for x in (fixture, example) if not x.exists()]))
                    if not fixture.is_dir() or not example.exists():
                        log(["REQ-571a"], "E2E-" + s.upper(), "fixture/frozen examples present (%s, %s)" % (fixture.relative_to(REPO), example.relative_to(REPO)),
                            "FAIL missing %s" % [str(x.relative_to(REPO)) for x in (fixture, example) if not x.exists()])
                        continue
                    workspaces[s] = prepare_workspace(s)
                    try:
                        STEPS[s](workspaces[s])
                    finally:
                        down(workspaces[s], s)                    # 다음 케이스가 같은 호스트 포트를 쓴다
                elif s == "f12" and VARIANT:                       # R-15: docs 는 기준 실행이 검증한다
                    log(["REQ-570a"], "E2E-F12", "docs checks", "SKIP (docs checked by baseline run)")
                else:
                    STEPS[s]()
            except Exception as exc:  # noqa: BLE001
                log(["?"], "E2E-" + s.upper(), "exception", "FAIL %s" % exc)
            CASE_TIMES[s] = time.time() - t0
            log(["REQ-596a"], "E2E-" + s.upper(), "elapsed %.0fs (budget %ss)" % (CASE_TIMES[s], CASE_BUDGET.get(s, "-")), "INFO")
    finally:
        teardown_all(workspaces, a.keep)
        if a.all:
            total = time.time() - start
            log(["REQ-596a"], "E2E-ALL", "total %.0fs (limit %ds): %s" % (total, BUDGET, ", ".join("%s %.0f" % (k, v) for k, v in CASE_TIMES.items())),
                "PASS" if total <= BUDGET else "FAIL")
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("forms-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    sys.exit(1 if any(not RED.ok_status(r["status"]) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
