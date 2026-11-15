#!/usr/bin/env python3
"""troubleshoot-failures 단위 셀프테스트 (외부 의존 없음).

실행: python3 skills/troubleshoot-failures/selftest.py

검증 범위:
  - 로그 정규식 규칙 테이블의 무결성(카테고리 중복 없음, SKILL.md 와 개수 일치)
  - SEQUENCE_LAZY_INIT_RACE: 시퀀스 행 lazy 생성 경쟁 로그를 일반 DUPLICATE_KEY 보다 먼저 보고
  - PARALLEL_NOT_ENABLED: @Execution(CONCURRENT) 소스 + junit-platform.properties 부재/미활성 탐지
  - CLI 종단 실행: --java-file 만으로 properties 위치를 유추해 진단에 포함
"""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("tf_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["tf_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


tf = _load()
_results = []


def check(name, actual, expected):
    ok = actual == expected
    _results.append((name, ok, actual, expected))
    return ok


def _categories(diags):
    return [d["category"] for d in diags]


# ---------------------------------------------------------------------------
# 규칙 테이블 무결성
# ---------------------------------------------------------------------------
_cats = [r["category"] for r in tf.DIAGNOSTIC_RULES]
check("규칙 테이블: 카테고리 중복 없음", len(_cats), len(set(_cats)))
# SKILL.md 표의 카테고리 행(| CATEGORY | ... |)을 파싱해 코드와 대조 — 문서/코드 드리프트 차단
_skill_md = (_SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
_doc_cats = set(re.findall(r"^\| *([A-Z][A-Z0-9_]+) *\|", _skill_md, re.MULTILINE))
check("SKILL.md 표 카테고리 == 코드 카테고리(정규식 규칙 + PARALLEL_NOT_ENABLED)",
      _doc_cats, set(_cats) | {"PARALLEL_NOT_ENABLED"})
check("SKILL.md 가 선언한 개수(32개) 와 일치", "32개" in _skill_md and len(_doc_cats) == 32, True)   # 4d Task 21: +BUILD_FAILED·TOOL_JDK_TOO_OLD·BOOT_LOADER_MISMATCH
check("규칙 테이블: SEQUENCE_LAZY_INIT_RACE 포함", "SEQUENCE_LAZY_INIT_RACE" in _cats, True)
check("규칙 테이블: SEQUENCE 규칙이 DUPLICATE_KEY 보다 앞",
      _cats.index("SEQUENCE_LAZY_INIT_RACE") < _cats.index("DUPLICATE_KEY"), True)

# ---------------------------------------------------------------------------
# SEQUENCE_LAZY_INIT_RACE
# ---------------------------------------------------------------------------
seq_log = """
<<< ERROR!
org.springframework.dao.DuplicateKeyException:
### Error updating database.  Cause: java.sql.SQLIntegrityConstraintViolationException:
Duplicate entry 'SEQ_ORDER_NO' for key 'TB_SEQUENCES.PRIMARY'
### The error may involve com.example.mapper.SequenceMapper.insertSequence
"""
d = tf.diagnose_by_rules(seq_log)
check("SEQ: 시퀀스 테이블 PRIMARY 중복 → SEQUENCE_LAZY_INIT_RACE 매칭",
      "SEQUENCE_LAZY_INIT_RACE" in _categories(d), True)
check("SEQ: 첫 번째 진단이 SEQUENCE_LAZY_INIT_RACE (DUPLICATE_KEY 보다 우선)",
      _categories(d)[0], "SEQUENCE_LAZY_INIT_RACE")
check("SEQ: 힌트에 init-db 사전 시드 안내 포함",
      "init-db" in d[0]["hint"], True)

fn_log = "Caused by: java.sql.SQLException: FUN_NEXT_SEQ_VAL: deadlock found when trying to get lock"
check("SEQ: FUN_NEXT_SEQ_VAL 스토어드 함수명만으로도 매칭",
      "SEQUENCE_LAZY_INIT_RACE" in _categories(tf.diagnose_by_rules(fn_log)), True)

for _msg in ("Duplicate entry 'ORDER_NO' for key 'SEQ_MASTER.PRIMARY'",
             "Duplicate entry 'ORDER_NO' for key 'TB_SEQ.PRIMARY'",
             "Duplicate entry 'SEQ_ORDER_NO' for key 'PRIMARY'"):
    check(f"SEQ: 축약/비수식 키 형태도 매칭 — {_msg[-28:]}",
          "SEQUENCE_LAZY_INIT_RACE" in _categories(tf.diagnose_by_rules(_msg)), True)

plain_dup = "Duplicate entry 'TEST_ORD001' for key 'TB_ORDER.PRIMARY'"
d2 = tf.diagnose_by_rules(plain_dup)
check("SEQ: 일반 PK 중복은 SEQUENCE 로 오탐하지 않음",
      "SEQUENCE_LAZY_INIT_RACE" in _categories(d2), False)
check("SEQ: 일반 PK 중복은 DUPLICATE_KEY 로 유지", "DUPLICATE_KEY" in _categories(d2), True)

# ---------------------------------------------------------------------------
# PARALLEL_NOT_ENABLED (소스 구성 검사)
# ---------------------------------------------------------------------------
concurrent_src = """
import org.junit.jupiter.api.parallel.Execution;
import org.junit.jupiter.api.parallel.ExecutionMode;

@Execution(ExecutionMode.CONCURRENT)
class OrderCreatePostBlackBoxTest {}
"""
concurrent_src_static_import = """
import static org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT;
@Execution(CONCURRENT)
class T {}
"""
plain_src = "class T { @Test void a() {} }"


def _parallel(java_src, props_content, props_exists=True):
    """임시 프로젝트 레이아웃(src/test/java, src/test/resources)을 만들고 진단 결과를 반환."""
    with tempfile.TemporaryDirectory() as d:
        java = Path(d, "src", "test", "java", "com", "example", "T.java")
        java.parent.mkdir(parents=True)
        java.write_text(java_src, encoding="utf-8")
        res_dir = Path(d, "src", "test", "resources")
        res_dir.mkdir(parents=True)
        if props_exists:
            (res_dir / "junit-platform.properties").write_text(props_content, encoding="utf-8")
        return tf.diagnose_parallel_config(java_src, str(java))


check("PAR: @Execution(ExecutionMode.CONCURRENT) + properties 부재 → 진단",
      _categories(_parallel(concurrent_src, "", props_exists=False)), ["PARALLEL_NOT_ENABLED"])
check("PAR: static import 형태 @Execution(CONCURRENT) 도 인식",
      _categories(_parallel(concurrent_src_static_import, "", props_exists=False)),
      ["PARALLEL_NOT_ENABLED"])
check("PAR: properties 에 parallel.enabled=true → 진단 없음",
      _parallel(concurrent_src, "junit.jupiter.execution.parallel.enabled=true\n"), [])
check("PAR: 값 TRUE(대문자) 도 활성으로 인식 (Boolean.parseBoolean)",
      _parallel(concurrent_src, "junit.jupiter.execution.parallel.enabled=TRUE\n"), [])
check("PAR: 주석 속 @Execution(CONCURRENT) 는 무시",
      _parallel("// @Execution(CONCURRENT)\n/* @Execution(ExecutionMode.CONCURRENT) */\nclass T {}", "", props_exists=False), [])
check("PAR: value= 명시형과 FQN 형태도 인식",
      [_categories(_parallel("@Execution(value = ExecutionMode.CONCURRENT) class T {}", "", props_exists=False)),
       _categories(_parallel("@org.junit.jupiter.api.parallel.Execution(org.junit.jupiter.api.parallel.ExecutionMode.CONCURRENT) class T {}", "", props_exists=False))],
      [["PARALLEL_NOT_ENABLED"], ["PARALLEL_NOT_ENABLED"]])
check("PAR: 루트 직하 프로젝트 경로도 절대경로 유지",
      tf.locate_junit_properties("/src/test/java/T.java").startswith("/"), True)
check("PAR: properties 있으나 parallel.enabled=false → 진단",
      _categories(_parallel(concurrent_src, "junit.jupiter.execution.parallel.enabled = false\n")),
      ["PARALLEL_NOT_ENABLED"])
check("PAR: properties 에 키 자체가 없음 → 진단",
      _categories(_parallel(concurrent_src, "junit.jupiter.testinstance.lifecycle.default=per_class\n")),
      ["PARALLEL_NOT_ENABLED"])
check("PAR: 주석 처리된 enabled=true 는 활성으로 보지 않음",
      _categories(_parallel(concurrent_src, "# junit.jupiter.execution.parallel.enabled=true\n")),
      ["PARALLEL_NOT_ENABLED"])
check("PAR: @Execution 없는 소스는 진단 없음",
      _parallel(plain_src, "", props_exists=False), [])
check("PAR: 소스 없이(빈 문자열) 호출 시 진단 없음",
      tf.diagnose_parallel_config("", None), [])
check("PAR: 힌트에 properties 경로와 활성 키 포함",
      all(s in _parallel(concurrent_src, "", props_exists=False)[0]["hint"]
          for s in ("junit-platform.properties", "parallel.enabled=true")), True)

# ---------------------------------------------------------------------------
# CLI 종단: --java-file 만으로 properties 를 유추해 진단에 포함
# ---------------------------------------------------------------------------
with tempfile.TemporaryDirectory() as d:
    java = Path(d, "src", "test", "java", "com", "example", "T.java")
    java.parent.mkdir(parents=True)
    java.write_text(concurrent_src, encoding="utf-8")
    log = Path(d, "mvn.log")
    log.write_text("[ERROR] Tests run: 3, Failures: 1, Errors: 0\n<<< FAILURE!\n"
                   "Duplicate entry 'SEQ_ORDER_NO' for key 'TB_SEQUENCES.PRIMARY'\n"
                   "[INFO] BUILD FAILURE\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(_SKILL_DIR / "cli.py"), "--maven-log", str(log), "--java-file", str(java)],
        cwd=d, capture_output=True, text=True,
    )
    try:
        out = json.loads(proc.stdout)
        cats = _categories(out.get("diagnostics", []))
    except Exception:  # noqa: BLE001
        out, cats = {"_stdout": proc.stdout, "_stderr": proc.stderr}, []
    check("CLI: 종료 코드 3 (진단 완료, 수정 필요 — SKILL.md Exit Code 계약)", proc.returncode, 3)
    check("CLI: SEQUENCE_LAZY_INIT_RACE 와 PARALLEL_NOT_ENABLED 모두 포함",
          {"SEQUENCE_LAZY_INIT_RACE", "PARALLEL_NOT_ENABLED"} <= set(cats), True)
    check("CLI: 재시도 프롬프트에 PARALLEL_NOT_ENABLED 힌트 반영",
          "PARALLEL_NOT_ENABLED" in out.get("re_prompt", ""), True)
    check("CLI: 에러 해시 파일을 cwd 의 .bbtg/artifacts 에 기록",
          Path(d, ".bbtg", "artifacts", ".last_error_hash").exists(), True)


# CLI 종단: 테스트가 통과(SUCCESS)해도 병렬 미활성이면 진단 + exit 3
with tempfile.TemporaryDirectory() as d:
    java = Path(d, "src", "test", "java", "com", "example", "T.java")
    java.parent.mkdir(parents=True)
    java.write_text(concurrent_src, encoding="utf-8")
    log = Path(d, "mvn.log")
    log.write_text("[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0\n[INFO] BUILD SUCCESS\n", encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(_SKILL_DIR / "cli.py"), "--maven-log", str(log), "--java-file", str(java)],
        cwd=d, capture_output=True, text=True,
    )
    try:
        out = json.loads(proc.stdout)
    except Exception:  # noqa: BLE001
        out = {"_stdout": proc.stdout, "_stderr": proc.stderr}
    check("CLI/SUCCESS: 테스트 통과 + 병렬 미활성 → status SUCCESS 유지, PARALLEL_NOT_ENABLED 진단, exit 3",
          (out.get("status"), _categories(out.get("diagnostics", [])), proc.returncode),
          ("SUCCESS", ["PARALLEL_NOT_ENABLED"], 3))
    plain = Path(d, "src", "test", "java", "com", "example", "P.java")
    plain.write_text(plain_src, encoding="utf-8")
    proc2 = subprocess.run(
        [sys.executable, str(_SKILL_DIR / "cli.py"), "--maven-log", str(log), "--java-file", str(plain)],
        cwd=d, capture_output=True, text=True,
    )
    check("CLI/SUCCESS: 결함 없는 통과는 종전대로 exit 0", proc2.returncode, 0)

# ─── 4a 형태별 실패 분류 (REQ-553a) ───
_cases553 = [
    ("java.lang.AssertionError: resident effect not observed within 60s (allowance 12s): observed=0", "RESIDENT_EFFECT_NOT_OBSERVED", "시한 초과"),
    ("java.lang.AssertionError: SUT exited before effect (exit 1): Caused by: java.sql.SQLException", "SUT_EXITED_BEFORE_EFFECT", "환경"),
    ("AssertionError: 메타 미기록 — DB override may not be effective (see forms-probe.json)", "OVERRIDE_NOT_EFFECTIVE", "환경"),
    ("AssertionError: override not effective: base schema heartbeat 3 -> 4", "OVERRIDE_NOT_EFFECTIVE", "환경"),
]
for _txt, _cat, _bucket in _cases553:
    _m = tf.diagnose_by_rules(_txt)
    check("REQ-553a: %s → %s" % (_cat, _bucket), [(x["category"], x.get("bucket")) for x in _m][:1], [(_cat, _bucket)])
check("REQ-553a: 기존 규칙 결과에는 bucket 키를 붙이지 않는다", "bucket" in (tf.diagnose_by_rules("Connection refused")[0]), False)

# ─── 4a Fix round 1 ───
_m = tf.diagnose_by_rules("org.springframework.batch.core.launch.NoSuchJobException: No job configuration with the name [x] was registered")
check("REQ-553a: 미등록 Job → F2_LAUNCH_ENVIRONMENT/환경", [(x["category"], x.get("bucket")) for x in _m][:1], [("F2_LAUNCH_ENVIRONMENT", "환경")])
check("REQ-553a: F2_LAUNCH_ENVIRONMENT 힌트는 exit 1 또는 2 를 말한다", "exit 1 또는 2" in _m[0]["hint"], True)
check("REQ-553a: SKILL.md 의 F2_LAUNCH_ENVIRONMENT 행도 exit 1 또는 2", "exit 1 또는 2" in _skill_md, True)
_dg = tf.diagnose_by_rules("AssertionError: SUT exited before effect (exit 1)")
_rp = tf.build_re_prompt("TEST_FAILED", "x", "", _dg)
check("REQ-553a: re_prompt 에 [CATEGORY] (bucket) 이 출력된다", "[SUT_EXITED_BEFORE_EFFECT] (환경)" in _rp, True)
_rp2 = tf.build_re_prompt("TEST_FAILED", "x", "", tf.diagnose_by_rules("Connection refused"))
check("REQ-553a: bucket 없는 기존 규칙의 re_prompt 헤더는 그대로", "[DB_CONNECTION]\n" in _rp2 and "[DB_CONNECTION] (" not in _rp2, True)
check("REQ-553a: diagnostic_buckets 가 category→bucket 으로 만들어진다", tf.diagnostic_buckets(_dg), {"SUT_EXITED_BEFORE_EFFECT": "환경"})
check("REQ-553a: bucket 이 없으면 diagnostic_buckets 는 빈 dict", tf.diagnostic_buckets(tf.diagnose_by_rules("Connection refused")), {})

# ─── 4b 실패 분류 (REQ-553a) ───
_cases4b = [
    ("AssertionError: SUT startup failed (exit 1): Error: Could not find main class", "SUT_STARTUP_FAILED", "환경"),
    ("AssertionError: SUT readiness timeout after 60s\n\"main\" #1 prio=5", "SUT_READINESS_TIMEOUT", "시한 초과"),
    ("AssertionError: SUT ready too close to fire time (2s < 5s)", "SUT_READY_TOO_CLOSE", "환경"),
    ("AssertionError: agent target not registered within 30s: com.example.Main#main", "AGENT_TARGET_NOT_REGISTERED", "환경"),
    ("AssertionError: quartz nudge updated 0 rows (expected 1)", "QUARTZ_NUDGE_UPDATED", "환경"),
    ("AssertionError: override not effective: first effect at 12s, expected after fire", "OVERRIDE_NOT_EFFECTIVE", "환경"),
    ("java.lang.AssertionError: override not effective: only 1 of 2 effects within 30s (allowance 10s) — period override not applied? (--tick.period.ms=7500)",
     "OVERRIDE_NOT_EFFECTIVE", "환경"),                                     # fix wave A: 런처 awaitEffect 소유 메시지 (주기 재정의 + 일부 효과)
    ("BBTG_AGENT error=cannot read config docker/x", "BBTG_AGENT_ERROR", "환경"),
    ("java.lang.AssertionError: agent neutralization failed: BBTG_AGENT quartz sched=qa action=pause keys=g.j result=error:NoSuchMethodException",
     "BBTG_AGENT_ERROR", "환경"),                                     # final review #1: 런처 소유 문구 (quartz result=error: 줄도 같은 범주)
    ("AssertionError: SUT exited before effect (exit 1)", "SUT_EXITED_BEFORE_EFFECT", "환경"),
]
for _txt, _cat, _bucket in _cases4b:
    _m = tf.diagnose_by_rules(_txt)
    check("REQ-553a: 4b %s → %s" % (_cat, _bucket), [(x["category"], x.get("bucket")) for x in _m][:1], [(_cat, _bucket)])
_cds = "Java HotSpot: Sharing is only supported for boot loader classes because bootstrap classpath has been appended"
check("REQ-553a: CDS sharing warning ignored", tf.diagnose_by_rules(_cds), [])
check("REQ-553a: CDS 줄은 무시하되 같은 로그의 다른 문구는 분류", [x["category"] for x in tf.diagnose_by_rules(_cds + "\nBBTG_AGENT error=x")], ["BBTG_AGENT_ERROR"])
check("REQ-553a: 4b diagnostic_buckets 에 agent·readiness·nudge 범주",
      tf.diagnostic_buckets(tf.diagnose_by_rules("BBTG_AGENT error=x\nSUT readiness timeout after 9s\nquartz nudge updated 0 rows")),
      {"BBTG_AGENT_ERROR": "환경", "SUT_READINESS_TIMEOUT": "시한 초과", "QUARTZ_NUDGE_UPDATED": "환경"})
check("REQ-553a: SKILL.md 에 4b 범주 6개", all(c in _skill_md for c in ("SUT_STARTUP_FAILED", "SUT_READINESS_TIMEOUT", "SUT_READY_TOO_CLOSE", "AGENT_TARGET_NOT_REGISTERED", "QUARTZ_NUDGE_UPDATED", "BBTG_AGENT_ERROR")), True)


# ─── 4c 실패 분류 (REQ-553a, REQ-537c) ───
_cases4c = [
    ("java.lang.AssertionError: clock shift not effective: no app-scope time read (scope=com.example.nothing)", "CLOCK_SHIFT_NOT_EFFECTIVE", "환경"),
    ("java.lang.AssertionError: clock shift not effective: agent shift signal missing", "CLOCK_SHIFT_NOT_EFFECTIVE", "환경"),
    ("java.lang.AssertionError: clock shift fired outside window (fireAt=2026-10-24T02:00:00Z, observed=2026-10-24T02:07:31Z)", "CLOCK_SHIFT_OUTSIDE_WINDOW", "시한 초과"),
    ("AssertionError: override_unverified: one_shot overrides did not take effect", "OVERRIDE_NOT_EFFECTIVE", "환경"),
    ("AssertionError: agent neutralization failed: BBTG_AGENT cron4j site=x result=error:NoSuchMethodException", "BBTG_AGENT_ERROR", "환경"),
    ("java.lang.AssertionError: agent suppress not applied: com.example.Hr#loop@1a2b3c4d", "BBTG_AGENT_ERROR", "환경"),
    ("IllegalStateException: mixed fire placeholder units (minute and second) in one entry", "MIXED_FIRE_PLACEHOLDER_UNITS", "환경"),
]
for _txt, _cat, _bucket in _cases4c:
    _m = tf.diagnose_by_rules(_txt)
    check("REQ-553a: classification of each 4c message %s → %s" % (_txt[-40:], _cat), [(x["category"], x.get("bucket")) for x in _m][:1], [(_cat, _bucket)])
check("REQ-537c: clock shift not effective bucket = 환경",
      tf.diagnostic_buckets(tf.diagnose_by_rules("clock shift not effective: no app-scope time read (scope=x)")), {"CLOCK_SHIFT_NOT_EFFECTIVE": "환경"})
_dc = tf.diagnose_by_rules("clock shift not effective: no app-scope time read (scope=x)")[0]["hint"]
check("REQ-537c: CLOCK_SHIFT_NOT_EFFECTIVE 힌트는 clock.scope·clock read outside app scope·리플렉션/MethodHandle 를 말한다",
      all(k in _dc for k in ("clock.scope", "clock read outside app scope", "MethodHandle")), True)
_dw = tf.diagnose_by_rules("clock shift fired outside window (fireAt=a, observed=b)")[0]["hint"]
check("REQ-553a: CLOCK_SHIFT_OUTSIDE_WINDOW 힌트는 폴링 간격·--fire-lead 를 말한다", all(k in _dw for k in ("폴링 간격", "--fire-lead")), True)
check("REQ-553a: SKILL.md 에 4c 범주 3개", all(c in _skill_md for c in ("CLOCK_SHIFT_NOT_EFFECTIVE", "CLOCK_SHIFT_OUTSIDE_WINDOW", "MIXED_FIRE_PLACEHOLDER_UNITS")), True)
check("REQ-553a: 4c 새 규칙은 기존 문구 분류를 가로채지 않는다 (green before and after)",
      [x["category"] for x in tf.diagnose_by_rules("AssertionError: override not effective: first effect at 12s")][:1], ["OVERRIDE_NOT_EFFECTIVE"])



# ─── 4d 빌드 실패 분류 (REQ-553, spec §8.2·§15) ───
_cases4d = [
    ("❌ build_failed: test compile failed:\nAlphaBlackBoxTest.java:3: error: illegal start of expression", "BUILD_FAILED", "환경"),
    ("❌ build_failed: ant artifact missing: build/demo.jar", "BUILD_FAILED", "환경"),
    ("❌ build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)", "TOOL_JDK_TOO_OLD", "환경"),
    ("❌ build_unsupported: tool JDK javac not found (use --tool-java-home)", "TOOL_JDK_TOO_OLD", "환경"),
    ("Error: Could not find or load main class org.springframework.boot.loader.launch.JarLauncher", "BOOT_LOADER_MISMATCH", "환경"),
]
_got4d = [[(x["category"], x.get("bucket")) for x in tf.diagnose_by_rules(_t)][:1] for _t, _c, _b in _cases4d]
_boot_hint = tf.diagnose_by_rules("Could not find or load main class org.springframework.boot.loader.JarLauncher")
_bf_hint = (tf.diagnose_by_rules("build_failed: test compile failed:") or [{"hint": ""}])[0]["hint"]
check("REQ-553: build_failed: → BUILD_FAILED; tool JDK → TOOL_JDK_TOO_OLD; Boot loader not found → BOOT_LOADER_MISMATCH hint mentions --boot-major 2",
      (_got4d, [x["category"] for x in _boot_hint][:1], "--boot-major 2" in (_boot_hint[0]["hint"] if _boot_hint else ""),
       all(k in _bf_hint for k in ("--tool-java-home", "--java-release", "40")),
       all(c in _skill_md for c in ("BUILD_FAILED", "TOOL_JDK_TOO_OLD", "BOOT_LOADER_MISMATCH"))),
      ([[(_c, _b)] for _t, _c, _b in _cases4d], ["BOOT_LOADER_MISMATCH"], True, True, True))
check("REQ-553: 4d 새 규칙은 기존 문구 분류를 가로채지 않는다 (green before and after)",
      [x["category"] for x in tf.diagnose_by_rules("Connection refused 9090 wiremock")][:1],
      [x["category"] for x in tf.diagnose_by_rules("Connection refused 9090 wiremock") if x["category"] not in ("BUILD_FAILED", "TOOL_JDK_TOO_OLD", "BOOT_LOADER_MISMATCH")][:1])

# ─── 4d Task 22: --layout (REQ-589c) — 합성 runtime.json·합성 소스 (공통 정의 common_lib/selftest_parts/layout_tools.py) ───
sys.path.insert(0, str(_SKILL_DIR.parent))
from common_lib.selftest_parts import layout_tools as _lt  # noqa: E402
_lt.run_troubleshoot_failures(check, _SKILL_DIR)


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\ntroubleshoot-failures selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
