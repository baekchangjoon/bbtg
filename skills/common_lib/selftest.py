#!/usr/bin/env python3
"""common_lib 단위 셀프테스트 (S6/C11: Gradle Java 버전 탐지 공용화).

실행: python3 skills/common_lib/selftest.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import tempfile  # noqa: E402

from common_lib.build_meta import detect_gradle_java_version  # noqa: E402
from common_lib.coverage_tools import redact_sys_props, redact_text  # noqa: E402
from common_lib.inspector import resolve_same_package_fqn  # noqa: E402
from common_lib import startup_probe as _probe_mod  # noqa: E402

_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


import json, re  # noqa: E402  — 평문 json·re (헬퍼·이후 snippet 이 쓴다)
import json as _json, os as _os, shutil as _shutil, subprocess, tempfile as _tf  # noqa: E402
_HERE = Path(__file__).resolve().parent
_REPO = _HERE.parent.parent
_skips = []


def skip(name, reason):
    _skips.append((name, reason))


def _find_jdk_tool(name):
    jh = _os.environ.get("JAVA_HOME", "")
    return str(Path(jh) / "bin" / name) if jh and (Path(jh) / "bin" / name).exists() else _shutil.which(name)


JAVAC, JAVA = _find_jdk_tool("javac"), _find_jdk_tool("java")


def _javac_major(javac):
    try:
        p = subprocess.run([javac, "-version"], capture_output=True, text=True)      # 1회만 실행
        return int(re.search(r"(\d+)", p.stdout + p.stderr).group(1))
    except (OSError, ValueError, AttributeError):                                   # NameError 등은 삼키지 않는다(조용한 SKIP 금지)
        return 0


_JDK17 = bool(JAVAC and JAVA) and _javac_major(JAVAC) >= 17


def _tmp_registry(lines):
    d = Path(_tf.mkdtemp(prefix="cl-reg-")); f = d / "schemas.txt"
    f.write_text("".join(l + "\n" for l in lines), encoding="utf-8")
    return f


# REQ-038: 비밀번호/토큰류 -D 값 마스킹 (원본 불변)
_orig = ["mvn", "-Dtest.db.password=s3cr3t", "-Dtest.db.user=app", "-DAPI_TOKEN=abc", "-Dmy.Secret.key=z", "bash -c x -Dtest.db.passwd=q y"]
_red = redact_sys_props(_orig)
check("REQ-038: redact_sys_props", _red,
      ["mvn", "-Dtest.db.password=***", "-Dtest.db.user=app", "-DAPI_TOKEN=***", "-Dmy.Secret.key=***", "bash -c x -Dtest.db.passwd=*** y"])
check("REQ-038: 공백 포함 값 전체 마스킹", redact_sys_props(["-Dtest.db.password=my pass word", "-Dx=1"]), ["-Dtest.db.password=***", "-Dx=1"])
check("REQ-038: redact_text", redact_text("run.sh -Dtest.db.password=pw -Dk=v"), "run.sh -Dtest.db.password=*** -Dk=v")
check("REQ-038: 원본 argv 불변", _orig[1], "-Dtest.db.password=s3cr3t")

# D1: raw --test-cmd 모드는 각 -D 프로퍼티를 shlex.quote 해 bash 에서 따옴표·${TID}·글롭·공백이 보존된다
import subprocess as _sp  # noqa: E402
from common_lib.coverage_tools import build_test_command as _btc  # noqa: E402
_props = ['-Dtest.batch.launch-argv=["docker","compose","-f","my dir/c.yml","run","--rm"]',
          "-Dtest.batch.jacoco-opts=-javaagent:/j.jar=destfile=/o/batch-${TID}.exec,includes=com.ex.*",
          "-Dtest.db.password=a b'c", "-Dtest.server.url=u"]
_cmd = _btc(Path("."), {"mode": "raw", "raw_cmd": 'printf "%s\\n"'}, "X", _props)
_out = _sp.run(_cmd, capture_output=True, text=True).stdout.splitlines()
check("REQ-051: D1 raw 모드 prop 보존 (JSON 따옴표·${TID}·글롭·공백·작은따옴표)", _out, _props)
check("REQ-051: D1 안전 문자만 있는 prop 은 따옴표 없음 (server-coverage 호환)", _cmd[2].endswith(" -Dtest.server.url=u"), True)
from common_lib.coverage_tools import parse_test_counts as _ptc  # noqa: E402
check("REQ-025: F1 surefire 'No tests matching pattern' → 0건(파싱 불가 아님)",
      _ptc('[ERROR] ... No tests matching pattern "NoSuchBatchTest" were executed! (Set -Dsurefire.failIfNoSpecifiedTests=false', Path("."), {"system": "maven"}),
      (0, 0, 0, 0))
# D5: URL 쿼리 password=/pwd=, user:pass@ authority, shlex 로 감싼 -D 값 전체
check("REQ-025: D5 JDBC 쿼리 password=/pwd=", redact_text("jdbc:mysql://h/d?user=app&password=s3cr3t&ssl=true;pwd=x"),
      "jdbc:mysql://h/d?user=app&password=***&ssl=true;pwd=***")
check("REQ-025: D5 user:pass@ authority", redact_text("connect postgres://app:p4ss@db:5432/x ok"), "connect postgres://app:***@db:5432/x ok")
check("REQ-025: D5 shlex 로 감싼 -D 비밀값 전체", redact_text("bash -c 'mvn test' '-Dtest.db.password=a b' -Dk=v"),
      "bash -c 'mvn test' '-Dtest.db.password=***' -Dk=v")
check("REQ-025: D5 로그의 맨 password=/TOKEN= 값", redact_text("db password=hunter2 user=app\nTOKEN=abc ok"), "db password=*** user=app\nTOKEN=*** ok")
check("REQ-025: D5 비밀 아닌 URL 은 불변", redact_text("http://wiremock:8080/t/T1 user=app"), "http://wiremock:8080/t/T1 user=app")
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


# ---------------------------------------------------------------------------
# D9: import 문이 없는 타입(= 같은 패키지)의 FQN을 소스 디렉토리 기준으로 해석한다.
#     예전 구현은 `src_root/{Name}.java`(디폴트 패키지 경로)만 확인해서 항상 실패했고,
#     컨트롤러와 서비스가 한 패키지인 프로젝트에서 의존성 트리가 통째로 비었다.
# ---------------------------------------------------------------------------
_d9_root = Path(tempfile.mkdtemp()) / "src" / "main" / "java"
(_d9_root / "com" / "example" / "app").mkdir(parents=True)
(_d9_root / "com" / "example" / "app" / "OrderService.java").write_text(
    "package com.example.app;\npublic class OrderService {}\n", encoding="utf-8")
(_d9_root / "com" / "example" / "app" / "PaymentGatewayImpl.java").write_text(
    "package com.example.app;\npublic class PaymentGatewayImpl {}\n", encoding="utf-8")
(_d9_root / "com" / "example" / "other").mkdir(parents=True)
(_d9_root / "com" / "example" / "other" / "AuditLogger.java").write_text(
    "package com.example.other;\npublic class AuditLogger {}\n", encoding="utf-8")

check("D9 같은 패키지 클래스 해석",
      resolve_same_package_fqn("OrderService", "com.example.app", _d9_root),
      "com.example.app.OrderService")
check("D9 인터페이스는 같은 패키지의 *Impl로 해석",
      resolve_same_package_fqn("PaymentGateway", "com.example.app", _d9_root),
      "com.example.app.PaymentGateway")
check("D9 다른 패키지라도 소스 트리에 유일하면 해석",
      resolve_same_package_fqn("AuditLogger", "com.example.app", _d9_root),
      "com.example.other.AuditLogger")
check("D9 소스에 없는 타입(JDK 등)은 None — 가짜 FQN을 만들지 않는다",
      resolve_same_package_fqn("String", "com.example.app", _d9_root), None)
check("D9 이미 FQN이면 그대로",
      resolve_same_package_fqn("com.example.app.OrderService", "com.example.app", _d9_root),
      "com.example.app.OrderService")
check("D9 src_root 없으면 None",
      resolve_same_package_fqn("OrderService", "com.example.app", None), None)
check("D9 빈 이름 방어", resolve_same_package_fqn("", "com.example.app", _d9_root), None)



# ---------------------------------------------------------------------------
# source_parser 정규식 폴백: 중첩 제네릭 반환 타입·괄호 든 파라미터 어노테이션·body 추출
# (CI compat-py39 에서 plan-tests depth=2 가 폴백에서 죽던 근본 원인 — 메서드 0개 추출)
# ---------------------------------------------------------------------------
import importlib
import common_lib.source_parser as _sp_mod

def _fallback_parser():
    """tree-sitter 가 설치돼 있어도 정규식 폴백 경로를 강제한다."""
    saved = _sp_mod.TREE_SITTER_AVAILABLE
    _sp_mod.TREE_SITTER_AVAILABLE = False
    try:
        return _sp_mod.JavaParser()
    finally:
        _sp_mod.TREE_SITTER_AVAILABLE = saved

_FB_SRC = """package com.example.controller;
@RequestMapping("/order")
public class OrderController {
    private final OrderService orderService;
    @GetMapping("/detail")
    public ResponseEntity<Map<String, Object>> getOrderDetail(HttpServletRequest request) {
        String orderId = request.getParameter("order_id");
        var order = orderService.getOrderDetail(orderId);
        if (order == null) { return ResponseEntity.notFound().build(); }
        return ResponseEntity.ok(order);
    }
    @PostMapping("/search")
    public String search(@RequestParam("q_text") String query, @RequestParam(value = "pg", required = false) String page) {
        return searchService.search(query, page);
    }
}
"""
import tempfile as _tf
with _tf.TemporaryDirectory() as _d:
    _f = Path(_d) / "OrderController.java"
    _f.write_text(_FB_SRC, encoding="utf-8")
    _jc = _fallback_parser().parse_file(_f)
_names = sorted(m.name for m in _jc.methods)
check("폴백: 중첩 제네릭 반환 타입 메서드 추출", "getOrderDetail" in _names, True)
check("폴백: 괄호 든 @RequestParam 파라미터 메서드 추출", "search" in _names, True)
_gd = next((m for m in _jc.methods if m.name == "getOrderDetail"), None)
check("폴백: 메서드 body 추출(서비스 호출 포함)",
      _gd is not None and "orderService.getOrderDetail" in (_gd.body or ""), True)
check("폴백: body 가 다음 메서드를 침범하지 않음",
      _gd is not None and "searchService" not in (_gd.body or ""), True)
check("폴백: 반환 타입 원문 보존", _gd.return_type if _gd else None, "ResponseEntity<Map<String, Object>>")
_sr = next((m for m in _jc.methods if m.name == "search"), None)
check("폴백: 파라미터명 추출 (taint 시드 — CI compat 에서 E1~E3 붕괴 원인)",
      [prm["name"] for prm in (_sr.parameters_with_annotations if _sr else [])], ["query", "page"])
check("폴백: 파라미터 타입 추출",
      [prm["type"] for prm in (_sr.parameters_with_annotations if _sr else [])], ["String", "String"])
check("폴백: raw parameters 도 채움", len(_sr.parameters) if _sr else 0, 2)

# REQ-038: 공용 함수 이동 — common_lib에서 import 가능해야 한다
try:
    from common_lib import coverage_tools as _ct  # noqa: E402
    from common_lib import sql_tables as _st  # noqa: E402
    check("REQ-038: coverage_tools.generate_report import", callable(getattr(_ct, "generate_report", None)), True)
    check("REQ-038: coverage_tools.build_test_command import", callable(getattr(_ct, "build_test_command", None)), True)
    check("REQ-038: coverage_tools.compose_cmd import", callable(getattr(_ct, "compose_cmd", None)), True)
    check("REQ-038: sql_tables.extract_tables_from_sql import", callable(getattr(_st, "extract_tables_from_sql", None)), True)
    check("REQ-038: sql_tables.find_mybatis_sql import", callable(getattr(_st, "find_mybatis_sql", None)), True)
    check("REQ-038: sql_tables.TableInfo dataclass", hasattr(_st, "TableInfo"), True)
    check("REQ-038: extract_tables_from_sql 동작",
          [t.name for t in _st.extract_tables_from_sql("SELECT * FROM ORDERS O WHERE O.STATUS='PAID'", "select")],
          ["ORDERS"])
    # A4: canonical 테이블 키 — 스키마 접두사·인용 식별자 정규화, 서브셀렉트 FROM 은 테이블로 세지 않음
    _names = lambda q: [t.name for t in _st.extract_tables_from_sql(q, q.split()[0])]  # noqa: E731
    check("REQ-005: schema.table → TABLE", _names("SELECT * FROM demo.ORDERS WHERE PARTNER_ID = ?"), ["ORDERS"])
    check("REQ-005: 백틱 식별자", _names("SELECT * FROM `ORDERS` o WHERE o.PARTNER_ID = ?"), ["ORDERS"])
    check("REQ-005: 큰따옴표 식별자 UPDATE", _names('UPDATE "orders" SET STATUS = 1'), ["ORDERS"])
    check("REQ-005: 인용+스키마 INSERT", _names('INSERT INTO "demo"."SETTLEMENT" (A) VALUES (:a)'), ["SETTLEMENT"])
    check("REQ-005: 콤마 조인 schema.table", _names("SELECT a.X FROM s.T1 a, s.T2 b WHERE a.ID = b.ID"), ["T1", "T2"])
    check("REQ-005: 서브셀렉트 FROM 은 테이블 아님", _names("SELECT * FROM (SELECT * FROM ORDERS) t WHERE t.X = ?"), [])
    # C6: UPDATE 대상 — 별칭·JOIN 이 끼어도 대상 테이블 포함, 해석 불가면 0개(unknown)
    check("REQ-005: C6 UPDATE t alias SET → 대상 포함", _names("UPDATE ORDERS o SET o.STATUS = 'X' WHERE o.ID = ?"), ["ORDERS"])
    check("REQ-005: C6 UPDATE t AS x SET → 대상 포함", _names("UPDATE ORDERS AS o SET o.STATUS = 'X'"), ["ORDERS"])
    check("REQ-005: C6 UPDATE a JOIN b … SET → 대상 a 포함",
          sorted(_names("UPDATE ORDERS o JOIN PARTNER p ON p.ID = o.PARTNER_ID SET o.STATUS = 'X' WHERE p.REGION = ?")), ["ORDERS", "PARTNER"])
    check("REQ-005: C6 UPDATE a INNER JOIN b … SET → 대상 a 포함",
          "ORDERS" in _names("UPDATE ORDERS INNER JOIN PARTNER ON PARTNER.ID = ORDERS.PARTNER_ID SET ORDERS.STATUS = 'X'"), True)
    check("REQ-005: C6 UPDATE a LEFT JOIN b … SET → 대상 a 포함",
          "ORDERS" in _names("UPDATE ORDERS AS o LEFT JOIN PARTNER p ON p.ID = o.PARTNER_ID SET o.STATUS = 'X'"), True)
    check("REQ-005: C6 UPDATE a, b SET (해석 불가) → 0개",
          _names("UPDATE ORDERS o, PARTNER p SET o.STATUS = 'X' WHERE o.ID IN (SELECT ID FROM ARCHIVE)"), [])
except ImportError as exc:  # noqa: BLE001
    check("REQ-038: common_lib 모듈 import", str(exc), "ok")

from common_lib.entry_point import EntryPoint, InputAxis, StartMethod, load_batch_map  # noqa: E402
import json as _json  # noqa: E402

_ep = EntryPoint(kind="batch_job", name="daily-settlement.v2", source_file="X.java",
                 start_methods=[StartMethod("com.ex.P", "process", "processor")],
                 inputs=[InputAxis("job_parameter", "partnerId", "String", "X.java:1")], extra={})
check("REQ-001: file_stem 비식별자 치환", _ep.file_stem(), "daily-settlement.v2")
check("REQ-001: pascal_name", _ep.pascal_name(), "DailySettlementV2")
check("REQ-001: pascal_name 단순명", EntryPoint("runner", "PurgeRunner", "", [], [], {}).pascal_name(), "PurgeRunner")

_tmp = Path(tempfile.mkdtemp()) / "settlementJob.json"
_tmp.write_text(_json.dumps({
    "kind": "batch_job", "name": "settlementJob", "source_file": "src/main/java/A.java",
    "steps": [{"name": "s", "type": "chunk",
               "reader": {"class": "org.springframework.batch.item.database.JdbcCursorItemReader", "start_method": None, "bean_method": "orderReader"},
               "processor": {"class": "com.ex.SettlementProcessor", "start_method": "process"},
               "writer": {"class": "org.springframework.batch.item.database.JdbcBatchItemWriter", "start_method": None, "bean_method": "settlementWriter"}}],
    "input_axes": [{"axis": "job_parameter", "name": "partnerId", "java_type": "String", "evidence": "A.java:5"}],
    "launch": {}, "parallel_safety": {"verdict": "partitioned"}}), encoding="utf-8")
_loaded = load_batch_map(_tmp)
check("REQ-001: load_batch_map kind", _loaded.kind, "batch_job")
check("REQ-001: load_batch_map 시작 메서드 — 프레임워크 Reader/Writer 는 제외, Processor 만",
      [(s.class_fqn, s.method_name, s.role) for s in _loaded.start_methods],
      [("com.ex.SettlementProcessor", "process", "processor")])
check("REQ-001: load_batch_map inputs", [(i.axis, i.name) for i in _loaded.inputs], [("job_parameter", "partnerId")])

# REQ-144a/b: scheduled_method / quartz_job batch-map → StartMethod 1개, 저장된 file_stem/pascal_name 우선
import tempfile as _tf
from common_lib.entry_point import load_batch_map as _lbm
_d = Path(_tf.mkdtemp())
(_d / "s.json").write_text(_json.dumps({
    "kind": "scheduled_method", "name": "com.example.settle.schedule.SettleScheduler#settleDaily",
    "source_file": "src/main/java/com/example/settle/schedule/SettleScheduler.java",
    "file_stem": "settle-scheduler-settle-daily", "pascal_name": "SettleSchedulerSettleDaily",
    "start_method": {"class": "com.example.settle.schedule.SettleScheduler", "method": "settleDaily", "signature": "void settleDaily()"},
    "input_axes": []}), encoding="utf-8")
(_d / "q.json").write_text(_json.dumps({
    "kind": "quartz_job", "name": "settle.nightly", "source_file": "src/main/java/com/example/settle/quartz/NightlyReportJob.java",
    "file_stem": "settle-nightly", "pascal_name": "SettleNightly",
    "quartz": {"job_key": "settle.nightly", "job_class": "com.example.settle.quartz.NightlyReportJob", "job_class_kind": "QuartzJobBean"},
    "start_method": {"class": "com.example.settle.quartz.NightlyReportJob", "method": "executeInternal"},
    "input_axes": []}), encoding="utf-8")
_s, _q = _lbm(_d / "s.json"), _lbm(_d / "q.json")
check("REQ-144a: scheduled_method → StartMethod 1개 role=scheduled",
      [(m.class_fqn, m.method_name, m.role) for m in _s.start_methods],
      [("com.example.settle.schedule.SettleScheduler", "settleDaily", "scheduled")])
check("REQ-144a: quartz_job → StartMethod 1개 role=quartz executeInternal",
      [(m.class_fqn, m.method_name, m.role) for m in _q.start_methods],
      [("com.example.settle.quartz.NightlyReportJob", "executeInternal", "quartz")])
check("REQ-144b: 저장된 file_stem/pascal_name 우선", (_s.file_stem(), _s.pascal_name(), _q.file_stem(), _q.pascal_name()),
      ("settle-scheduler-settle-daily", "SettleSchedulerSettleDaily", "settle-nightly", "SettleNightly"))
# 1차 Job/Runner 는 저장값이 없으면 기존 파생 규칙 유지
(_d / "r.json").write_text(_json.dumps({"kind": "runner", "name": "PurgeRunner", "source_file": "x.java", "runner": {"class": "com.example.PurgeRunner", "start_method": "run"}}), encoding="utf-8")
check("REQ-144b: 저장값 없으면 기존 파생", (_lbm(_d / "r.json").file_stem(), _lbm(_d / "r.json").pascal_name()), ("PurgeRunner", "PurgeRunner"))

# REQ-144d: 스케줄 진입점 file_stem 공용 규칙 (inspect-batch 저장값 ↔ derive-test-data 유도값)
from common_lib import entry_point as _ep  # noqa: E402
check("REQ-144d: scheduled_file_stem / quartz_file_stem",
      (_ep.scheduled_file_stem("com.example.HTTPPoller", "run"), _ep.scheduled_file_stem("SettleScheduler", "settleDaily"),
       _ep.quartz_file_stem("my_group", "job"), _ep.quartz_file_stem("settle", "nightly")),
      ("http-poller-run", "settle-scheduler-settle-daily", "my-group-job", "settle-nightly"))
# REQ-215c: message_listener 진입점
with tempfile.TemporaryDirectory() as _ld:
    _lp = Path(_ld) / "l.json"
    _lp.write_text(_json.dumps({"kind": "message_listener", "name": "com.x.OrderEventListener#onOrderCreated",
                                "source_file": "src/main/java/com/x/OrderEventListener.java",
                                "file_stem": "order-event-listener-on-order-created", "pascal_name": "OrderEventListenerOnOrderCreated",
                                "start_method": {"class": "com.x.OrderEventListener", "method": "onOrderCreated"}}), encoding="utf-8")
    _lep = _lbm(_lp)
    check("REQ-215c: message_listener -> StartMethod(role=listener) 1개",
          [(s.class_fqn, s.method_name, s.role) for s in _lep.start_methods],
          [("com.x.OrderEventListener", "onOrderCreated", "listener")])
    check("REQ-215c: 저장된 file_stem/pascal_name 사용",
          (_lep.file_stem(), _lep.pascal_name()), ("order-event-listener-on-order-created", "OrderEventListenerOnOrderCreated"))
check("REQ-215c: listener_file_stem kebab", _ep.listener_file_stem("com.x.HTTPOrderListener", "onOrder"), "http-order-listener-on-order")

with tempfile.TemporaryDirectory() as _d:
    _p = Path(_d) / "r.json"
    _p.write_text(_json.dumps({"kind": "resident_loop", "name": "a.HeartbeatRunner#run", "source_file": "x", "file_stem": "heartbeat-runner-run",
                               "pascal_name": "HeartbeatRunnerRun", "start_method": {"class": "a.HeartbeatRunner", "method": "run", "loop_method": "beat"}}), encoding="utf-8")
    _rep = _lbm(_p)
    check("REQ-505b: resident_loop → StartMethod(role=resident) 훅 + 루프 메서드",
          [(s.class_fqn, s.method_name, s.role) for s in _rep.start_methods], [("a.HeartbeatRunner", "run", "resident"), ("a.HeartbeatRunner", "beat", "resident")])
# 4b REQ-505b: executor_task(F7·F8) 와 비 Boot quartz_job(F3·F5) — 저장된 file_stem·pascal_name 우선 (spec §5.4)
with tempfile.TemporaryDirectory() as _d:
    _xp = Path(_d) / "x.json"
    _xmap = {"kind": "executor_task", "name": "com.example.jx.Main#main@3", "source_file": "x", "file_stem": "main-main-3", "pascal_name": "MainMain3",
             "start_method": {"class": "com.example.jx.Other", "method": "ignored"},
             "task": {"site": {"class": "com.example.jx.Main", "method": "main", "line": 38, "ordinal": 3},
                      "runnable": {"class": "com.example.jx.Main", "method": "export"}}}
    _xp.write_text(_json.dumps(_xmap), encoding="utf-8")
    _xep = _lbm(_xp)
    check("REQ-505b: executor_task → StartMethod(task.runnable, role=resident) + 저장 file_stem·pascal_name",
          ([(s.class_fqn, s.method_name, s.role) for s in _xep.start_methods], _xep.file_stem(), _xep.pascal_name()),
          ([("com.example.jx.Main", "export", "resident")], "main-main-3", "MainMain3"))
    _xmap["task"]["runnable"] = None
    _xp.write_text(_json.dumps(_xmap), encoding="utf-8")
    check("REQ-505b: executor_task runnable 없음 → 사이트 메서드",
          [(s.class_fqn, s.method_name, s.role) for s in _lbm(_xp).start_methods], [("com.example.jx.Main", "main", "resident")])
    _qp = Path(_d) / "q.json"
    _qp.write_text(_json.dumps({"kind": "quartz_job", "name": "schedA/report.dailyReport", "source_file": "x", "runtime": "spring", "form": "F3",
                                "file_stem": "report-daily-report-sched-a", "pascal_name": "ReportDailyReportSchedA",
                                "quartz": {"sched_name": "schedA", "job_key": "report.dailyReport", "job_class": "com.example.sq.ReportAJob", "job_class_kind": "Job"}}),
                   encoding="utf-8")
    _qep = _lbm(_qp)
    check("REQ-505b: non-Boot quartz_job → StartMethod(job_class#execute, role=quartz) + 저장 file_stem·pascal_name (SCHED_NAME 포함)",
          ([(s.class_fqn, s.method_name, s.role) for s in _qep.start_methods], _qep.file_stem(), _qep.pascal_name()),
          ([("com.example.sq.ReportAJob", "execute", "quartz")], "report-daily-report-sched-a", "ReportDailyReportSchedA"))
    # 선택자 → batch-map: index.json 의 file_stem 우선, 없으면 *.json 의 name 대조. 파일 이름을 다시 만들지 않는다
    _bmd = Path(_d) / "bm"
    _bmd.mkdir()
    (_bmd / "custom-stem.json").write_text(_json.dumps(dict(_xmap, file_stem="custom-stem")), encoding="utf-8")
    (_bmd / "index.json").write_text(_json.dumps({"entry_points": [{"name": "com.example.jx.Main#main@3", "file_stem": "custom-stem"}]}), encoding="utf-8")
    (_bmd / "q-stored.json").write_text(_qp.read_text(encoding="utf-8"), encoding="utf-8")
    _fx = _ep.find_batch_map(_bmd, "com.example.jx.Main#main@3")
    _fq = _ep.find_batch_map(_bmd, "schedA/report.dailyReport")
    check("REQ-505b: find_batch_map — index file_stem 경로 / name 대조 폴백 / 없음 → None",
          (_fx[0].name if _fx else None, (_fx[1] or {}).get("pascal_name") if _fx else None, _fq[0].name if _fq else None,
           _ep.find_batch_map(_bmd, "com.example.jx.Main#main@9"), _ep.find_batch_map(Path(_d) / "nope", "x")),
          ("custom-stem.json", "MainMain3", "q-stored.json", None, None))
    # 같은 name 의 낡은 batch-map(정렬상 앞)이 있어도 index.json 이 가리키는 파일을 쓴다 — 이름 대조 폴백은 index 에 없을 때만
    (_bmd / "a-stale.json").write_text(_json.dumps(dict(_xmap, file_stem="a-stale", pascal_name="StaleName")), encoding="utf-8")
    _fs = _ep.find_batch_map(_bmd, "com.example.jx.Main#main@3")
    (_bmd / "index.json").unlink()
    _fs2 = _ep.find_batch_map(_bmd, "com.example.jx.Main#main@3")
    check("REQ-505b: find_batch_map — index.json 이 같은 name 의 낡은 파일보다 우선 (index 없으면 이름 대조 폴백)",
          (_fs[0].name, _fs[1].get("pascal_name"), _fs2[0].name), ("custom-stem.json", "MainMain3", "a-stale.json"))
check("REQ-505b: 선택자 정규식 executor <FQN>#<method>@<k> / quartz <SCHED>/<group>.<name>",
      ([bool(_ep.EXECUTOR_SELECTOR_RE.match(s)) for s in ("com.example.jx.Main#main@3", "a.B$C#run@12", "com.example.jx.Main#main", "Main#main@x", "#m@1")],
       [bool(_ep.QUARTZ_SCHED_SELECTOR_RE.match(s)) for s in ("schedA/report.dailyReport", "QuartzScheduler/ram.heartbeatJob", "report.dailyReport", "a/b", "/g.n")]),
      ([True, True, False, False, False], [True, True, False, False, False]))
# 4c REQ-505b: cron_main(F9) — 상주형 role=resident, 1회 실행형 role=runner, 저장 file_stem·pascal_name 우선 (spec §3.3)
with tempfile.TemporaryDirectory() as _d:
    _cmp = Path(_d) / "c.json"
    _cmr = {"kind": "cron_main", "name": "com.example.cu.ReportMain#settle@2", "source_file": "x", "lifecycle": "resident",
            "file_stem": "report-main-settle", "pascal_name": "ReportMainSettle",
            "start_method": {"class": "com.example.cu.ReportMain", "method": "settle"},
            "job": {"class": "com.example.cu.Other", "method": "ignored", "site": {"class": "com.example.cu.ReportMain", "method": "settleLoop"}}}
    _cmp.write_text(_json.dumps(_cmr), encoding="utf-8")
    _cres = _lbm(_cmp)
    _cmp.write_text(_json.dumps(dict(_cmr, name="com.example.os.ExportMain#export@0", lifecycle="terminating", file_stem="stored-export",
                                     pascal_name="StoredExport", start_method={"class": "com.example.os.ExportMain", "method": "main"})), encoding="utf-8")
    _cone = _lbm(_cmp)
    check("REQ-505b: cron_main resident → StartMethod(role=resident); one_shot → role=runner; stored file_stem/pascal_name",
          ([(s.class_fqn, s.method_name, s.role) for s in _cres.start_methods], _cres.file_stem(), _cres.pascal_name(),
           [(s.class_fqn, s.method_name, s.role) for s in _cone.start_methods], _cone.file_stem(), _cone.pascal_name()),
          ([("com.example.cu.ReportMain", "settle", "resident")], "report-main-settle", "ReportMainSettle",
           [("com.example.os.ExportMain", "main", "runner")], "stored-export", "StoredExport"))
check("REQ-505b: CRON_SELECTOR_RE accepts 'a.B#m@0', rejects 'a.B#m'",
      [bool(_ep.CRON_SELECTOR_RE.match(s)) for s in ("a.B#m@0", "com.example.cu.ReportMain#settle@2", "a.B$C#run@12", "a.B#m", "a.B#m@x", "#m@1")],
      [True, True, True, False, False, False])
# REQ-162: cron_eval — 런타임 가드와 inspect-batch 정적 판정이 공유하는 cron 평가기
from common_lib import cron_eval as _ce  # noqa: E402
from datetime import datetime as _dt, timezone as _tz  # noqa: E402

_now = _dt(2026, 10, 17, 9, 0, 0, tzinfo=_tz.utc)
check("REQ-162: cron next_fire 일 1회", _ce.next_fire("0 0 3 * * *", _now, "UTC").isoformat(), "2026-10-18T03:00:00+00:00")
check("REQ-162: cron next_fire 초 단위 */5", _ce.next_fire("*/5 * * * * *", _now, "UTC").isoformat(), "2026-10-17T09:00:05+00:00")
check("REQ-162: cron zone", _ce.next_fire("0 0 18 * * *", _now, "Asia/Seoul").isoformat(), "2026-10-18T09:00:00+00:00")   # KST 18:00 == UTC 09:00 == now → strictly after → 다음 날
check("REQ-162: 요일 이름에 L/W 포함(WED) 허용", _ce.next_fire("0 0 3 * * WED", _now, "UTC").isoformat(), "2026-10-21T03:00:00+00:00")
check("REQ-162: 월 이름 JUL 허용", _ce.next_fire("0 0 3 1 JUL *", _now, "UTC").isoformat(), "2027-07-01T03:00:00+00:00")
check("REQ-162: step 0 → CronUnsupported", _ce.fires_within("*/0 * * * * *", _now, 60, "UTC"), True)
check("REQ-162: quartz 7필드 연도", _ce.next_fire("0 0 4 * * ? *", _now, "UTC", dialect="quartz").isoformat(), "2026-10-18T04:00:00+00:00")
check("REQ-162: quartz 숫자 요일 2=MON", _ce.next_fire("0 0 4 ? * 2", _now, "UTC", dialect="quartz").isoformat(), "2026-10-19T04:00:00+00:00")
check("REQ-162: cron 요일 이름", _ce.next_fire("0 30 1 * * MON-FRI", _dt(2026, 10, 17, 9, 0, tzinfo=_tz.utc), "UTC").isoformat(), "2026-10-19T01:30:00+00:00")   # 10/17 토 → 월
check("REQ-162: fires_within 창 밖", _ce.fires_within("0 0 3 * * *", _now, 640, "UTC"), False)
check("REQ-162: fires_within 창 안", _ce.fires_within("0 0 3 * * *", _dt(2026, 10, 17, 2, 59, 30, tzinfo=_tz.utc), 100, "UTC"), True)
check("REQ-162: 미지원 문법 → 보수(True)", _ce.fires_within("0 0 3 L * ?", _now, 60, "UTC"), True)
check("REQ-162: MON-SUN 범위(SUN 은 범위 끝에서 7)", [_ce.next_fire("0 0 3 * * MON-SUN", _dt(2026, 10, 17 + d, 9, 0, tzinfo=_tz.utc), "UTC").isoformat() for d in range(3)],
      ["2026-10-18T03:00:00+00:00", "2026-10-19T03:00:00+00:00", "2026-10-20T03:00:00+00:00"])
check("REQ-162: quartz 숫자+이름 혼합 요일 2,SAT (2=MON)", sorted(_ce.parse("0 0 4 ? * 2,SAT", "quartz")[0][5]), [1, 6])
_raised0 = False
try:
    _ce.parse("0 0 4 ? * 0", "quartz")
except _ce.CronUnsupported:
    _raised0 = True
check("REQ-162: quartz 요일 0 은 CronUnsupported", _raised0, True)
_raised = False
try:
    _ce.next_fire("0 0 3 ? * 1#2", _now, "UTC")
except _ce.CronUnsupported:
    _raised = True
check("REQ-162: CronUnsupported", _raised, True)
# REQ-162f: 교차 검증 표 — Java CronEval(generate-scheduled-tests JVM selftest)도 같은 파일을 읽는다
_parity = _ce.parity_cases()
check("REQ-162f: cron 교차 표 전 행이 cron_eval 과 일치", [(c, d, n, z, e, _ce.evaluate_case(c, d, n, z)) for c, d, n, z, e in _parity if _ce.evaluate_case(c, d, n, z) != e], [])
check("REQ-162f: 교차 표 범위(spring·quartz 각 ≥ 15행, MON-SUN·0-7·*/n·Quartz step/이름 혼합·L/W/# 포함)",
      (sum(1 for r in _parity if r[1] == "spring") >= 15, sum(1 for r in _parity if r[1] == "quartz") >= 15,
       {"0 0 3 * * MON-SUN", "0 0 3 * * 0-7", "0 0 3 * * */2", "0 0 3 ? * MON,7", "0 0 3 ? * */2", "0 0 3 ? * 2/2"} <= {r[0] for r in _parity},
       all(any(ch in r[0].split()[3] + r[0].split()[5] for r in _parity if r[4] == "UNSUPPORTED" and r[1] in ("spring", "quartz")) for ch in "LW#")),
      (True, True, True, True))
check("REQ-162f: spring 요일 */2 = MON,WED,FRI,SUN (Spring CronExpression 과 같은 시작값 1)", sorted(_ce.parse("0 0 3 * * */2")[0][5]), [0, 1, 3, 5])

# REQ-534a: unix·cron4j 방언 + 분 경계 1회 발화값 (4c Task 4)
check("REQ-534a: unix/cron4j next_fire parity rows", [(c, d, n, z, e, _ce.evaluate_case(c, d, n, z)) for c, d, n, z, e in _parity if d in ("unix", "cron4j") and _ce.evaluate_case(c, d, n, z) != e], [])
check("REQ-534a: parity 표에 unix·cron4j 행 (요일 0/7·*/15·범위·| UNSUPPORTED·비 UTC·DOM+DOW OR 각 방언)",
      (sum(1 for r in _parity if r[1] == "unix") >= 8, sum(1 for r in _parity if r[1] == "cron4j") >= 6,
       any("|" in r[0] and r[1] == "cron4j" and r[4] == "UNSUPPORTED" for r in _parity),
       [r[1] for r in _parity if r[0] == "0 3 13 * 5" and r[2] == "2026-10-17T10:00:00Z"]),
      (True, True, True, ["unix", "cron4j"]))
check("REQ-534a: parity_cases 는 FIRE 행을 건너뛴다", (any(r[0] == "FIRE" for r in _parity), len(_ce.fire_cases()) >= 12), (False, True))
_d12, _d14 = _dt(2026, 10, 12, 10, 0, tzinfo=_tz.utc), _dt(2026, 10, 14, 10, 0, tzinfo=_tz.utc)
check("REQ-534a: unix DOM+DOW both restricted → OR semantics (vixie, cron-utils UNIX)",
      [_ce.next_fire("0 3 13 * 5", _d12, "UTC", "unix").isoformat(),      # 13일(화)이 먼저
       _ce.next_fire("0 3 13 * 5", _d14, "UTC", "unix").isoformat(),      # 금요일(10/16)이 먼저
       _ce.next_fire("0 3 * * 5", _d14, "UTC", "unix").isoformat(),       # DOM `*` → 요일만
       _ce.next_fire("0 3 13 * *", _d14, "UTC", "unix").isoformat()],     # DOW `*` → 일만
      ["2026-10-13T03:00:00+00:00", "2026-10-16T03:00:00+00:00", "2026-10-16T03:00:00+00:00", "2026-11-13T03:00:00+00:00"])
check("REQ-534a: cron4j DOM+DOW both restricted → AND (SchedulingPattern.match); one side * → that side only",
      [_ce.next_fire("0 3 13 * 5", _d12, "UTC", "cron4j").isoformat(),    # 13일이면서 금요일 = 2026-11-13
       _ce.next_fire("0 3 * * 5", _d14, "UTC", "cron4j").isoformat(),
       _ce.next_fire("0 3 13 * *", _d14, "UTC", "cron4j").isoformat()],
      ["2026-11-13T03:00:00+00:00", "2026-10-16T03:00:00+00:00", "2026-11-13T03:00:00+00:00"])
check("REQ-534a: unix/cron4j 요일 */n 은 0(SUN)부터 (*/2 = SUN,TUE,THU,SAT)",
      [sorted(_ce.parse("0 9 * * */2", _dia)[0][5]) for _dia in ("unix", "cron4j")] + [sorted(_ce.parse("0 0 9 * * */2", "spring")[0][5])],
      [[0, 2, 4, 6], [0, 2, 4, 6], [0, 1, 3, 5]])
_q = []
for _dia in ("unix", "cron4j"):
    try:
        _ce.parse("0 3 ? * *", _dia)
        _q.append(False)
    except _ce.CronUnsupported:
        _q.append(True)
check("REQ-534a: unix/cron4j `?` → CronUnsupported", _q, [True, True])
check("REQ-534a: spring·quartz DOM+DOW 는 AND 유지 (S-I12)",
      [_ce.next_fire("0 0 3 13 * 5", _dt(2026, 10, 12, 10, 0, tzinfo=_tz.utc), "UTC").isoformat(),               # 13일이면서 금요일 = 2026-11-13
       _ce.next_fire("0 0 3 13 * 6", _dt(2026, 10, 12, 10, 0, tzinfo=_tz.utc), "UTC", "quartz").isoformat()],   # quartz 6 = FRI
      ["2026-11-13T03:00:00+00:00", "2026-11-13T03:00:00+00:00"])
_multi = False
try:
    _ce.parse("0 3 * * *|0 4 * * *", "cron4j")
except _ce.CronUnsupported:
    _multi = True
check("REQ-534a: cron4j multi-pattern '|' → CronUnsupported", (_multi, _ce.fires_within("0 3 * * *|0 4 * * *", _now, 60, "UTC", "cron4j")), (True, True))
check("REQ-534a: unix 6필드·cron4j 4필드 → CronUnsupported", [_ce.evaluate_case(c, d, "2026-10-17T10:00:00Z", "UTC") for c, d in (("0 0 3 * * *", "unix"), ("0 3 * *", "cron4j"))], ["UNSUPPORTED", "UNSUPPORTED"])
_m0, _m1 = _dt(2026, 10, 17, 10, 0, 0, tzinfo=_tz.utc), _dt(2026, 10, 17, 10, 0, 59, 999000, tzinfo=_tz.utc)
check("REQ-534a: ceil_to_minute(:00.000) unchanged; (:59.999) → next minute",
      (_ce.ceil_to_minute(_m0), _ce.ceil_to_minute(_m1), _ce.ceil_to_minute(_m0.replace(microsecond=1))),
      (_m0, _dt(2026, 10, 17, 10, 1, 0, tzinfo=_tz.utc), _dt(2026, 10, 17, 10, 1, 0, tzinfo=_tz.utc)))
_fires = _ce.fire_cases()
_fire_bad = []
for _row in _fires:
    _now_i, _lead, _unit, _zone, _exp_at, _exp_cron, _exp_time = _row
    _fa = _ce.fire_at(_dt.fromisoformat(_now_i.replace("Z", "+00:00")), int(_lead), _unit)
    _got = (_fa.astimezone(_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), _ce.one_shot_unix_cron(_fa, _zone), _ce.fire_time(_fa, _zone, _unit))
    if _got != (_exp_at, _exp_cron, _exp_time):
        _fire_bad.append((_row, _got))
check("REQ-534a: FIRE rows (fire_at/one_shot_unix_cron/fire_time) all match", _fire_bad, [])
check("REQ-534a: FIRE 표 범위 (lead 5·60·61·300, 분 경계, 시·일·연 넘김, Asia/Seoul, second)",
      ({int(r[1]) for r in _fires} >= {5, 60, 61, 300}, any(r[0].endswith(":59.999Z") for r in _fires), any(r[0].endswith(":00.000Z") for r in _fires), any(r[0].endswith(":00.001Z") and r[1] == "0" for r in _fires),
       any(r[0].startswith("2026-12-31") for r in _fires), any(r[3] == "Asia/Seoul" for r in _fires), any(r[2] == "second" for r in _fires)),
      (True, True, True, True, True, True, True))
check("REQ-534a: unix FIRE cron 이 unix 평가기로 fireAt 에 발화 (minute 행)",
      [r for r in _fires if r[2] == "minute" and _ce.evaluate_case(r[5], "unix", _ce.fire_at(_dt.fromisoformat(r[0].replace("Z", "+00:00")), 0, "second").strftime("%Y-%m-%dT%H:%M:%SZ"), r[3]) != r[4]],
      [])
check("REQ-534a: minute_window_s(5)=95, (300)=390", (_ce.minute_window_s(5), _ce.minute_window_s(300), _ce.minute_window_s(30)), (95, 390, 120))
check("REQ-162f: quartz 요일 MON,7 → MON,SAT / */2 → SUN,TUE,THU,SAT / 2/2 → MON,WED,FRI",
      [sorted(_ce.parse("0 0 3 ? * " + f, "quartz")[0][5]) for f in ("MON,7", "*/2", "2/2")], [[1, 6], [0, 2, 4, 6], [1, 3, 5]])


# REQ-117 / REQ-126: 기동 프로브의 순수 함수 (Docker 경로는 E2E 에서 검증)
check("REQ-403b: Python INFRA_DDL_MARKERS", _probe_mod.INFRA_DDL_MARKERS, ("shedlock", "quartz", "spring-batch", "dbscheduler"))
check("REQ-117a: 4.2s·병렬4 → 17", _probe_mod.recommended_allowance(4.2, 4), 17)
check("REQ-117b: 2.0s·병렬1 → 10(최소)", _probe_mod.recommended_allowance(2.0, 1), 10)
check("REQ-117c: 40s·병렬4 → 120(최대)", _probe_mod.recommended_allowance(40, 4), 120)
check("REQ-117: 4.0s·병렬1 → 10", _probe_mod.recommended_allowance(4.0, 1), 10)
check("REQ-126: Started 로그 파싱", _probe_mod.parse_started_seconds("... Started App in 23.4 seconds (process running for 24.1)"), 23.4)
check("REQ-126: Started 없음 → None", _probe_mod.parse_started_seconds("no"), None)
with tempfile.TemporaryDirectory() as _jd:
    import zipfile as _zf
    _boot, _flat, _legacy = Path(_jd) / "boot.jar", Path(_jd) / "flat.jar", Path(_jd) / "legacy.jar"
    for _jar, _main in ((_boot, "org.springframework.boot.loader.launch.JarLauncher"), (_legacy, "org.springframework.boot.loader.JarLauncher")):
        with _zf.ZipFile(_jar, "w") as z:
            z.writestr("META-INF/MANIFEST.MF", "Main-Class: %s\nStart-Class: a.App\n" % _main)
            z.writestr("BOOT-INF/classes/a/App.class", b"x")
            z.writestr("BOOT-INF/lib/x.jar", b"x")
    with _zf.ZipFile(_flat, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Main-Class: a.App\n")
    check("REQ-126: Boot 3.2+ 로더 jar", _probe_mod.manifest_is_boot_loader(_boot)[0], True)
    _ddl_in = ["docker/init-db/00-init-schema.sql", "docker/init-db/01-spring-batch-schema.sql", "docker/init-db/02-shedlock.sql", "docker/init-db/03-quartz-mysql.sql"]
    check("REQ-130d: 프로브 app_migration → 인프라 DDL(Spring Batch 메타·shedlock·quartz)만, 파일명 기준",
          [f.name for f in _probe_mod._ddl_files(Path("/p/quartz-settle"), Path("/p/quartz-settle/docker"), _ddl_in, "app_migration")],
          ["01-spring-batch-schema.sql", "02-shedlock.sql", "03-quartz-mysql.sql"])
    check("REQ-126: Boot 구 로더 jar", _probe_mod.manifest_is_boot_loader(_legacy)[0], True)
    check("REQ-126: 비-Boot jar", _probe_mod.manifest_is_boot_loader(_flat)[0], False)
    check("REQ-126: find_app_jar 없음", _probe_mod.find_app_jar(Path(_jd)), None)
    import os as _fos, time as _ftime
    (Path(_jd) / "target").mkdir()
    for _jn, _age in (("z-old.jar", 300), ("a-new.jar", 10), ("a-new-sources.jar", 0), ("b-plain.jar", 0)):
        (Path(_jd) / "target" / _jn).write_bytes(b"x")
        _fos.utime(Path(_jd) / "target" / _jn, (_ftime.time() - _age, _ftime.time() - _age))
    check("REQ-126: find_app_jar 는 가장 최근 수정 jar (-sources/-plain 제외)", _probe_mod.find_app_jar(Path(_jd)).name, "a-new.jar")
    # 4d Task 14 (REQ-589c): find_app_jar(project_root, module=None, artifact_dir=None) — 기본 분기는 위 REQ-126 과 같다 (green before and after)
    from common_lib.source_layout import Module as _M14
    _bm14 = _M14(path="batch-app", name="batch-app", source_roots=("src/main/java",), resource_roots=("src/main/resources",),
                 test_source_root="src/test/java", test_resource_root="src/test/resources", output_dir="target/classes",
                 java_release=11, packaging="jar")
    _mod_jar14 = Path(_jd) / "batch-app" / "target" / "batch-app-1.0.jar"
    _mod_jar14.parent.mkdir(parents=True)
    _mod_jar14.write_bytes(b"x")
    _fos.utime(_mod_jar14, (_ftime.time() - 1000, _ftime.time() - 1000))     # 루트 target/a-new.jar 보다 오래됐어도 모듈 것만 본다
    (Path(_jd) / "x" / "build" / "libs").mkdir(parents=True)
    (Path(_jd) / "x" / "build" / "libs" / "x.jar").write_bytes(b"x")
    try:
        _fj14 = (_probe_mod.find_app_jar(Path(_jd), module=_bm14), _probe_mod.find_app_jar(Path(_jd), artifact_dir="x/build/libs"),
                 _probe_mod.find_app_jar(Path(_jd)))
        _fj14 = tuple(p.relative_to(Path(_jd)).as_posix() if p is not None else None for p in _fj14)
    except TypeError as _exc14:
        _fj14 = "EXC %s" % _exc14
    check("REQ-589c: find_app_jar(root, module=batch-app) ignores root/target; find_app_jar(root, artifact_dir=\"x/build/libs\") searches only there; find_app_jar(root) unchanged",
          _fj14, ("batch-app/target/batch-app-1.0.jar", "x/build/libs/x.jar", "target/a-new.jar"))


with tempfile.TemporaryDirectory() as _pd:
    _proj = Path(_pd) / "proj"
    (_proj / "target").mkdir(parents=True)
    with _zf.ZipFile(_proj / "target" / "app.jar", "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Main-Class: org.springframework.boot.loader.launch.JarLauncher\nStart-Class: a.App\n")
        z.writestr("BOOT-INF/classes/a/App.class", b"x")
        z.writestr("BOOT-INF/lib/x.jar", b"x")
    (_proj / "docker").mkdir()
    (_proj / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    _out = Path(_pd) / "out.json"
    _raised = None
    try:
        _probe_mod.probe_startup(_proj, _proj / "docker" / "docker-compose.yml", docker_cmd="/nonexistent/docker", output_path=_out)
    except Exception as _exc:
        _raised = type(_exc)
    import json as _js
    _data = _js.loads(_out.read_text(encoding="utf-8")) if _out.exists() else {}
    check("REQ-126: docker 없음 → 원래 예외(FileNotFoundError) 유지", _raised, FileNotFoundError)
    check("REQ-126: 실패 결과에 error·teardown_error 기록", ("error" in _data, "teardown_error" in _data, _data.get("injection_ok")), (True, True, False))

with tempfile.TemporaryDirectory() as _pd2:
    _proj2 = Path(_pd2) / "proj"
    (_proj2 / "target").mkdir(parents=True)
    with _zf.ZipFile(_proj2 / "target" / "app.jar", "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Main-Class: org.springframework.boot.loader.launch.JarLauncher\nStart-Class: a.App\n")
        z.writestr("BOOT-INF/classes/a/App.class", b"x")
        z.writestr("BOOT-INF/lib/x.jar", b"x")
    (_proj2 / "docker").mkdir()
    (_proj2 / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    _out2 = Path(_pd2) / "out.json"
    _calls = []

    def _fake_run(cmd, input_text=None, timeout=300):
        _calls.append(cmd)
        if len(_calls) == 1:
            raise FileNotFoundError("fake docker")
        raise _sp.TimeoutExpired(cmd, timeout)

    import subprocess as _sp
    _orig_run, _probe_mod._run = _probe_mod._run, _fake_run
    _raised2 = None
    try:
        _probe_mod.probe_startup(_proj2, _proj2 / "docker" / "docker-compose.yml", output_path=_out2)
    except Exception as _exc2:
        _raised2 = type(_exc2)
    finally:
        _probe_mod._run = _orig_run
    _data2 = _js.loads(_out2.read_text(encoding="utf-8")) if _out2.exists() else {}
    check("REQ-126: 정리 중 TimeoutExpired 가 원래 예외를 가리지 않음", _raised2, FileNotFoundError)
    check("REQ-126: 정리 타임아웃이 teardown_error 로 기록", ("teardown_error" in _data2, "error" in _data2), (True, True))

# REQ-148a: precheck_compose 공용화 — service 매개변수로 scheduled / scheduled-inject 서비스를 검사한다
import json as _pj  # noqa: E402
import os as _pos  # noqa: E402
import stat as _pst  # noqa: E402
_pc_dir = Path(tempfile.mkdtemp(prefix="bbtg-precheck-"))
_pc_fake = _pc_dir / "fake-docker.sh"
_pc_fake.write_text('#!/bin/sh\ncat "$FAKE_COMPOSE_JSON"\n', encoding="utf-8")       # compose config --format json 흉내
_pc_fake.chmod(_pc_fake.stat().st_mode | _pst.S_IXUSR)
_PC_LOADER = "org.springframework.boot.loader.launch.PropertiesLauncher"
_pc_services = {
    "db": {"image": "mysql"},
    "scheduled": {"profiles": ["scheduled"], "environment": {"TZ": "UTC", "JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}"},
                  "entrypoint": ["java", "-jar", "/app/app.jar"]},
    "scheduled-inject": {"profiles": ["scheduled"], "environment": {"TZ": "UTC", "JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}"},
                         "volumes": [{"type": "bind", "source": "./jacoco-agent", "target": "/jacoco"}],          # /bbtg 볼륨 누락
                         "entrypoint": ["java", "-cp", "/app/app.jar", "-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib", _PC_LOADER]},
}
(_pc_dir / "cfg.json").write_text(_pj.dumps({"services": _pc_services}), encoding="utf-8")
_pos.environ["FAKE_COMPOSE_JSON"] = str(_pc_dir / "cfg.json")
try:
    from common_lib.coverage_tools import precheck_compose as _precheck  # noqa: E402
except ImportError:
    _precheck = None
if _precheck is None:
    check("REQ-148a: precheck_compose 가 coverage_tools 에 있음", False, True)
else:
    check("REQ-148a: precheck_compose(service=\"scheduled\") 통과", _precheck(_pc_dir / "c.yml", docker_cmd=(str(_pc_fake),), service="scheduled",
                                                                       require_profiles=("scheduled",), require_tz=True), [])
    _pc_errs = _precheck(_pc_dir / "c.yml", docker_cmd=(str(_pc_fake),), service="scheduled-inject", require_profiles=("scheduled",),
                         require_bbtg_volume=True, require_tz=True, launcher_classes=(_PC_LOADER,))
    check("REQ-148a: scheduled-inject /bbtg 볼륨 누락 → 1건", (len(_pc_errs), any("/bbtg 대상 볼륨" in e for e in _pc_errs)), (1, True))
    _pc_services["scheduled-inject"]["volumes"].append("./bbtg-override:/bbtg:ro")                                           # 단축 문법 볼륨
    _pc_services["scheduled-inject"]["environment"]["TZ"] = "Asia/Seoul"
    _pc_services["scheduled-inject"]["entrypoint"] = ["java", "-jar", "/app/app.jar"]
    (_pc_dir / "cfg.json").write_text(_pj.dumps({"services": _pc_services}), encoding="utf-8")
    _pc_errs2 = _precheck(_pc_dir / "c.yml", docker_cmd=(str(_pc_fake),), service="scheduled-inject", require_profiles=("scheduled",),
                          require_bbtg_volume=True, require_tz=True, launcher_classes=(_PC_LOADER,))
    check("REQ-148a: TZ≠UTC·런처/loader.path 누락 → 2건 (단축 볼륨은 인정)",
          (len(_pc_errs2), any("TZ" in e for e in _pc_errs2), any("loader.path" in e for e in _pc_errs2), any("볼륨" in e for e in _pc_errs2)),
          (2, True, True, False))
    check("REQ-148a: 없는 서비스 → 서비스명 포함 메시지", any("scheduled-x 서비스가 없습니다" in e for e in _precheck(
        _pc_dir / "c.yml", docker_cmd=(str(_pc_fake),), service="scheduled-x")), True)
_pos.environ.pop("FAKE_COMPOSE_JSON", None)


# REQ-204: 설정 해석 우선순위 (--prop > application-<p> > application > 플레이스홀더 기본값)
try:
    from common_lib import spring_props as _sprops  # noqa: E402
except ImportError:
    _sprops = None
_sp_root = Path(tempfile.mkdtemp())
(_sp_root / "src/main/resources").mkdir(parents=True)
(_sp_root / "src/main/resources/application.yml").write_text(
    "a:\n  t: base   # 주석\n  dup: first\n  dup: second\n  m: {x: 1, y: \"two\"}\n  l:\n    - p\n    - q\nb.c: \"#q\"\n---\nspring:\n  config:\n    activate:\n      on-profile: qa\na:\n  t: qa-doc\n",
    encoding="utf-8")
(_sp_root / "src/main/resources/application-dev.yml").write_text("a:\n  t: dev\n", encoding="utf-8")
(_sp_root / "src/main/resources/application-ops.properties").write_text("a.t=ops\n", encoding="utf-8")
if _sprops is None:
    check("REQ-204a: common_lib.spring_props 모듈 존재", False, True)
else:
    _ps_dev = _sprops.resolve(_sp_root, ["dev"], {})
    check("REQ-204a: --spring-profile dev → name dev, source profile:dev", _ps_dev.expand("${a.t}")[:2], ("dev", "profile:dev"))
    check("REQ-204a: 프로필 없음 → application", _sprops.resolve(_sp_root, [], {}).get("a.t"), ("base", "application"))
    check("REQ-204a: 뒤에 준 프로필 우선 (dev, ops → ops)", _sprops.resolve(_sp_root, ["dev", "ops"], {}).get("a.t"), ("ops", "profile:ops"))
    check("REQ-204a: yml on-profile 문서는 그 프로필 계층", _sprops.resolve(_sp_root, ["qa"], {}).get("a.t"), ("qa-doc", "profile:qa"))
    check("REQ-204b: --prop 최우선 (dev + a.t=cli → cli, prop)", _sprops.resolve(_sp_root, ["dev"], {"a.t": "cli"}).expand("${a.t}")[:2], ("cli", "prop"))
    _ps_base = _sprops.resolve(_sp_root, [], {})
    check("REQ-204c: ${a.none:fallback} → fallback, default", _ps_base.expand("${a.none:fallback}"), ("fallback", "default", []))
    check("REQ-204c: 미해석 키 목록", _ps_base.expand("${missing.group}"), (None, None, ["missing.group"]))
    check("REQ-204c: #{'${a.t}'} SpEL 감싸기 해석", _ps_base.expand("#{'${a.t}'}")[:2], ("base", "application"))
    check("REQ-204c: 리터럴은 그대로 (출처 None)", _ps_base.expand("orders"), ("orders", None, []))
    check("REQ-204c: 같은 파일 중복 키는 뒤의 값 (setdefault 아님)", _ps_base.get("a.dup")[0], "second")
    check("REQ-204c: 인라인 맵·따옴표·리스트·따옴표 안 #", (_ps_base.get("a.m.x")[0], _ps_base.get("a.m.y")[0], _ps_base.get("a.l[1]")[0], _ps_base.get("b.c")[0]),
          ("1", "two", "q", "#q"))
    check("REQ-204c: 부모와 같은 들여쓰기 리스트 + 맵 항목", _sprops.parse_yaml("a:\n  l:\n  - p\n  - name: n1\n    v: 2\n  k: z\n"),
          [{"a.l[0]": "p", "a.l[1].name": "n1", "a.l[1].v": "2", "a.k": "z"}])
    _ps_nest = _sprops.PropSource([("application", {"app.t": "real", "b": "inner"})])
    check("REQ-204c: 중첩 기본값 — 키가 있으면 키 값 (${app.t:${b}})", _ps_nest.expand("${app.t:${b}}"), ("real", "application", []))
    check("REQ-204c: 중첩 기본값 해석 (${a:${b}} → inner)", _ps_nest.expand("${a:${b}}"), ("inner", "application", []))
    check("REQ-204c: 중첩 기본값의 기본값 (${a:${c:lit}} → lit/default)", _ps_nest.expand("${a:${c:lit}}"), ("lit", "default", []))
    check("REQ-204c: 중첩 기본값 미해석 → 안쪽 키 보고 (${a:${c}})", _ps_nest.expand("${a:${c}}"), (None, None, ["c"]))
    check("REQ-204c: 문자열 안 여러 플레이스홀더", _ps_nest.expand("x-${app.t}-${b}"), ("x-real-inner", "application", []))
    check("REQ-204b: parse_cli_props", _sprops.parse_cli_props(["k=v=w", "x="]), {"k": "v=w", "x": ""})


# 3a REQ-236·237·238a: run_resources (run-scheduled-job 에서 옮긴 함수 + 브로커 자원 레지스트리·이름 필터·준비 판정)
from common_lib import run_resources as _rr  # noqa: E402
check("REQ-238a: run_resources 에 2차 함수 12종", [n for n in ("schema_prefix", "show_databases_sql", "filter_run_schemas", "read_registry", "mysql_command",
      "leaked_schemas", "drop_registered_schemas", "schema_precheck", "build_override", "detect_java_release", "find_javac", "merge_run_exec")
      if not callable(getattr(_rr, n, None))], [])
check("REQ-238a: 2차 규칙 그대로 — 스키마 접두사·tid 형식 필터", (_rr.schema_prefix("orderdb", "R1"),
      _rr.filter_run_schemas(["orderdb_TR1AB120001", "orderdb_TR12AB120001", "orderdb_TR1shr"], "orderdb", "R1")), ("orderdb_TR1", ["orderdb_TR1AB120001"]))
_rtmp = Path(tempfile.mkdtemp()) / "resources.txt"
_rtmp.write_text("+kafka-topic:t.TR1AB120001\n+rabbit-queue:bbtg-probe-TR1AB120001-1\n-kafka-topic:t.TR1AB120001\n+other:x\n", encoding="utf-8")
check("REQ-237a: read_resources — +/- 상쇄 + 종류 접두사 3종만", _rr.read_resources(_rtmp), {"rabbit-queue:bbtg-probe-TR1AB120001-1"})
check("REQ-236b: filter_run_names — tid 길이 고정으로 R1/R12 접두 충돌 배제",
      _rr.filter_run_names(["a.TR1AB120001", "a.TR12AB120001", "bbtg-probe-TR1AB120001-2", "a.TR1AB120001-retry-0", "a"], "R1"),
      ["a.TR1AB120001", "a.TR1AB120001-retry-0", "bbtg-probe-TR1AB120001-2"])
check("REQ-237a: broker_cleanup_commands — compose 기본 명령 그대로 사용 가능",
      _rr.broker_cleanup_commands(["kafka-group:g.TR1AB120001"], ["docker", "compose", "-p", "p", "-f", "c.yml"]),
      [["docker", "compose", "-p", "p", "-f", "c.yml", "exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh", "--bootstrap-server",
        "localhost:9092", "--delete", "--group", "g.TR1AB120001"]])
_gd = _rr.parse_group_describe("GROUP TOPIC PARTITION CURRENT-OFFSET LOG-END-OFFSET LAG CONSUMER-ID HOST CLIENT-ID\n"
                               "g t 0 4 9 5 c1 /h cl\n\nGROUP COORDINATOR (ID) ASSIGNMENT-STRATEGY STATE #MEMBERS\ng localhost:9092 (1) range Stable 1\n")
check("REQ-232a·233d: parse_group_describe + group_ready + lagging_partitions",
      (_gd["state"], _gd["members"], _rr.group_ready(_gd, ["t"], "latest"), _rr.lagging_partitions(_gd)), ("Stable", 1, (True, ""), [("t", 0, 5)]))
import inspect as _inspect  # noqa: E402
check("REQ-234a: build_override(extra_sources=()) — 2차 호출 시그니처 호환", list(_inspect.signature(_rr.build_override).parameters),
      ["project_dir", "build", "release", "javac", "extra_sources", "tool_major", "module", "artifact_dir", "artifact_hint", "package_hint"])   # 4d Task 16: artifact_hint·package_hint(어댑터 경로·argv 안내) 끝에 추가. 앞 5개는 기존 호출 호환, tool_major·module·artifact_dir(Task 15) 는 끝에 추가

# REQ-314c·403a: db_job 진입점 + 기존 kind 골든 불변
from common_lib.entry_point import load_batch_map, dbjob_file_stem  # noqa: E402
with _tf.TemporaryDirectory() as _d:
    _p = Path(_d) / "d.json"
    _p.write_text(_json.dumps({"kind": "db_job", "name": "dbscheduler:notify-user",
                               "source_file": "src/main/java/com/example/dbjob/tasks/NotifyTaskConfig.java",
                               "file_stem": "dbscheduler-notify-user", "pascal_name": "DbschedulerNotifyUser",
                               "start_method": {"class": "com.example.dbjob.service.NotifyService", "method": "notify"}}), encoding="utf-8")
    _ep = load_batch_map(_p)
    check("REQ-314c: db_job → StartMethod(role=dbjob) 1개",
          [(s.class_fqn, s.method_name, s.role) for s in _ep.start_methods], [("com.example.dbjob.service.NotifyService", "notify", "dbjob")])
    check("REQ-314c: 저장된 file_stem 사용", _ep.file_stem(), "dbscheduler-notify-user")
check("REQ-314c: dbjob_file_stem kebab", dbjob_file_stem("jobrunr", "Settle.Daily:v2"), "jobrunr-settle-daily-v2")
from common_lib.entry_point import dbjob_pascal_name  # noqa: E402
check("#4: dbjob_pascal_name — 원본 id 를 비영숫자로 나눠 첫 글자만 대문자 (SEND_MAIL·camel·kebab)",
      [dbjob_pascal_name("dbscheduler", "SEND_MAIL"), dbjob_pascal_name("jobrunr", "settle-daily"), dbjob_pascal_name("dbscheduler", "sendMail")],
      ["DbschedulerSENDMAIL", "JobrunrSettleDaily", "DbschedulerSendMail"])
_golden = _json.loads((_HERE / "selftest_support" / "entry_point_golden.json").read_text(encoding="utf-8"))
for _name, _want in sorted(_golden.items()):
    _got = [[s.class_fqn, s.method_name, s.role] for s in load_batch_map(_HERE / "selftest_support" / "entry_point_inputs" / _name).start_methods]
    check("REQ-403a: 기존 kind 불변 %s" % _name, _got, _want)
check("REQ-403a: 골든 입력 5종", sorted(_golden), ["batch_job.json", "message_listener.json", "quartz_job.json", "runner.json", "scheduled_method.json"])


# REQ-352·353·354d·344d: shared_sut (3a 공유 SUT 수명주기 추출)
from common_lib import shared_sut as _ss  # noqa: E402
import contextlib, io  # noqa: E402
def _leak(names, registry_lines, suffixes):
    st = _ss.SharedState(); st.run_id = "ab12"; st.schema_base = "orderdb"; st.dialect = "mysql"; st.label_leaks = []
    st.registry = _tmp_registry(registry_lines)
    return _ss.leak_scan_base(st, suffixes, show_databases=lambda: names)
check("REQ-353a: dbj 발견", "schema:orderdb_Tab12dbj" in _leak(["orderdb_Tab12dbj"], [], ("dbj",)), True)
check("REQ-353b: shr 발견(3a 불변)", "schema:orderdb_Tab12shr" in _leak(["orderdb_Tab12shr"], [], ("shr",)), True)
check("REQ-353c: 다른 run-id·접두 겹침 무시",
      _leak(["orderdb_Tzz99dbj", "orderdb_Tab12dbjx", "orderdb_Tzz99shr"], [], ("dbj", "shr")), [])
check("REQ-353d: 레지스트리 잔존 DROP 대상", _ss.registered_schemas(_tmp_registry(["+orderdb_Tab12dbj"])), {"orderdb_Tab12dbj"})


def _run_schema_case(db_user):
    """create_run_schema 를 가짜 mysql(인자·stdin 을 로그에 남기고 exit 0)로 부른다 → (SystemExit 코드|None, 레지스트리, mysql 로그)."""
    d = Path(_tf.mkdtemp(prefix="cl-rs-")); log = d / "mysql.log"
    st = _ss.SharedState(); st.cwd = d; st.registry = _tmp_registry([])
    st.mysql_cmd = [sys.executable, "-c", "import sys; open(%r, 'a').write(repr(sys.argv[1:]) + sys.stdin.read() + '\\n')" % str(log)]
    code = None
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            _ss.create_run_schema(st, "orderdb_Tab12dbj", db_user, [])
    except SystemExit as exc:
        code = exc.code
    return code, st.registry.read_text(encoding="utf-8"), (log.read_text(encoding="utf-8") if log.exists() else "")


_rs_ok = _run_schema_case("app_user")
check("shared_sut: 정상 db_user 는 기존 동작 그대로 (레지스트리 + → GRANT 'app_user'@'%')",
      (_rs_ok[0], _rs_ok[1], "GRANT ALL ON `orderdb_Tab12dbj`.* TO 'app_user'@'%'" in _rs_ok[2]), (None, "+orderdb_Tab12dbj\n", True))
for _bad_user in ("app'@'%'; DROP DATABASE x; --", "", "a b"):
    _rs_bad = _run_schema_case(_bad_user)
    check("shared_sut: GRANT 전 db_user 검증 [\\w.@-]+ — 위반 %r 은 exit 3, SQL·레지스트리 기록 없음" % _bad_user, _rs_bad, (3, "", ""))


def _live_echo_case():
    """REQ-351c(E2E-D12 전제): echo 를 주면 테스트 프로세스 stdout 줄이 끝나기 전에 흘러나온다.
    자식은 READY 를 찍고 go 파일이 생길 때까지(최대 15초) 기다린다 — echo 콜백이 READY 를 보고 go 파일을 만들어야만 exit 0."""
    d = Path(_tf.mkdtemp(prefix="bbtg-echo-"))
    go = d / "go"
    child = ("import os, sys, time\nprint('READY', flush=True)\nend = time.time() + 15\n"
             "while time.time() < end and not os.path.exists(%r):\n    time.sleep(0.1)\n"
             "print('DONE' if os.path.exists(%r) else 'NOGO', flush=True)\nsys.exit(0 if os.path.exists(%r) else 3)\n") % (str(go), str(go), str(go))
    seen = []

    def echo(line):
        seen.append(line)
        if line.strip() == "READY":
            go.write_text("x")
    try:
        rc, out, err, timed_out = _ss.run_tests_interruptible([sys.executable, "-c", child], d, 30, _ss.SharedState(), echo=echo)
        return rc, timed_out, [s.strip() for s in seen], out.split()
    finally:
        _shutil.rmtree(d, ignore_errors=True)


check("REQ-351c: run_tests_interruptible(echo=…) 는 테스트 stdout 을 실시간으로 흘리고 전체 출력도 돌려준다(E2E-D12 마커 관측)",
      _live_echo_case(), (0, False, ["READY", "DONE"], ["READY", "DONE"]))
def _live_echo_timeout_case():
    """시한 초과 경로: 프로세스 그룹 kill → (rc ≠ 0, timed_out=True), 그때까지의 출력은 보존."""
    d = Path(_tf.mkdtemp(prefix="bbtg-echo-to-"))
    seen = []
    try:
        rc, out, err, timed_out = _ss.run_tests_interruptible(
            [sys.executable, "-c", "import time\nprint('START', flush=True)\ntime.sleep(60)\n"], d, 2, _ss.SharedState(), echo=seen.append)
        return rc != 0, timed_out, out.split(), [s.strip() for s in seen]
    finally:
        _shutil.rmtree(d, ignore_errors=True)


check("REQ-351c: run_tests_interruptible(echo=…) 시한 초과 → 그룹 kill, timed_out=True, 그때까지 출력 보존",
      _live_echo_timeout_case(), (True, True, ["START"], ["START"]))
check("REQ-351c: echo 기본값 없음 — 3a 호출(run-listener-tests)은 그대로 communicate",
      _inspect.signature(_ss.run_tests_interruptible).parameters["echo"].default, None)
check("REQ-354d: db_exec_command postgresql 정본(C6)", _ss.db_exec_command(["docker", "compose", "-p", "p"], "postgresql", "postgres", "x", "dbjobdb"),
      ["docker", "compose", "-p", "p", "exec", "-T", "db", "psql", "-U", "postgres", "-d", "dbjobdb", "-tA", "-c"])
check("REQ-354d: db_exec_command mysql", _ss.db_exec_command(["docker", "compose", "-p", "p"], "mysql", "root", "pw", "dbjobdb")[-4:],
      ["dbjobdb", "-N", "-B", "-e"])
# ─── 4c Ruling T12-a·T12-c: mysql 비밀번호는 argv 에 싣지 않는다 — `-e MYSQL_PWD` 이름만, 값은 subprocess env ───
from common_lib import run_resources as _rr12  # noqa: E402
_mc12 = _rr12.mysql_command(["docker", "compose", "-p", "p"], "root", "s3cretPW9", "mariadb")
check("REQ-523a(T12-a): mysql_command — argv 에 비밀번호 없음(-e MYSQL_PWD), env 에만; 인자를 덧붙여도(+, db_exec_command) env 유지; 비밀번호 없으면 -e 없음",
      (list(_mc12), _mc12.env, (_mc12 + ["x"]).env, (["y"] + _mc12).env, _ss.db_exec_command(["d"], "mysql", "root", "pw", "db").env,
       list(_rr12.mysql_command(["d"], "root", "", "mysql")), _rr12.mysql_command(["d"], "root", "", "mysql").env),
      (["docker", "compose", "-p", "p", "exec", "-T", "-e", "MYSQL_PWD", "db", "mariadb", "-uroot"], {"MYSQL_PWD": "s3cretPW9"}, {"MYSQL_PWD": "s3cretPW9"},
       {"MYSQL_PWD": "s3cretPW9"}, {"MYSQL_PWD": "pw"}, ["d", "exec", "-T", "db", "mysql", "-uroot"], {}))
_fd12 = Path(_tf.mkdtemp(prefix="cl-t12-"))
(_fd12 / "docker").write_text('#!/bin/sh\necho "ARGV $*" >> "%s/log"\necho "ENV MYSQL_PWD=$MYSQL_PWD" >> "%s/log"\nexit 0\n' % (_fd12, _fd12), encoding="utf-8")
(_fd12 / "docker").chmod(0o755)
_mc12b = _rr12.mysql_command([str(_fd12 / "docker"), "compose"], "root", "s3cretPW9")
(_fd12 / "reg.txt").write_text("+app_TR1AAAA0001\n", encoding="utf-8")
_rr12.leaked_schemas(_mc12b, "app", "R1", _fd12 / "reg.txt", _fd12)
_rr12.drop_registered_schemas(_mc12b, _fd12 / "reg.txt", _fd12)
_rr12.schema_precheck(_mc12b, "R1", _fd12, wait_seconds=1)
_ss.run_cmd(_mc12b + ["db1", "-e", "SELECT 1"], _fd12)
_log12 = (_fd12 / "log").read_text(encoding="utf-8").splitlines()
check("REQ-523a(T12-a): leaked_schemas·drop_registered_schemas·schema_precheck·run_cmd — 가짜 docker argv 로그에 비밀번호 없음, env 로 MYSQL_PWD 전달",
      (len([l for l in _log12 if l.startswith("ARGV")]), [l for l in _log12 if l.startswith("ARGV") and "s3cretPW9" in l],
       sorted({l for l in _log12 if l.startswith("ENV")})), (4, [], ["ENV MYSQL_PWD=s3cretPW9"]))
for args, want in [((0, False, False, False), 0), ((0, True, False, True), 130), ((1, False, False, True), 1), ((0, False, True, False), 1),
                   ((3, False, True, False), 3), ((0, False, False, True), 4), ((3, False, False, True), 3), ((1, True, True, True), 130)]:
    check("REQ-344d: exit_code%r" % (args,), _ss.exit_code(*args), want)


# ─── Task 4: dbjob 버전 어댑터 계약·레지스트리·정규 덤프·격리 lint (REQ-301·302f·303·305a0·309·310·334a·b) ───
import hashlib as _hashlib  # noqa: E402
from types import SimpleNamespace as _NS  # noqa: E402
from common_lib.dbjob_adapters import registry, dump, lint, jobrunr_v9, dbscheduler_v16  # noqa: E402
from common_lib.dbjob_adapters import base as _dbase_sc  # noqa: E402
sys.path.insert(0, str(_HERE / "selftest_support" / "fake_dbjob"))
import fake_v1, fake_v2, fake_v3  # noqa: E402
_REQUIRED = ["id", "lib", "java_class", "artifacts", "jar_pattern", "supported", "verified", "runtime_boot_majors", "trigger_kinds",
             "signals", "prop_keys", "detect", "parse_schedule", "overrides", "disable_server_args", "disable_schedule_value",
             "target_schedule_override", "meta", "required_tables", "ddl", "encoding", "sql_templates", "capabilities",
             "startup_fires_immediately", "trigger_steps"]
for _A in list(registry.ADAPTERS) + [fake_v1.FakeV1, fake_v2.FakeV2]:          # ADAPTERS 원소는 클래스(C4)
    _a = _A()
    check("REQ-301a: %s 계약 멤버" % _a.id, [n for n in _REQUIRED if getattr(_a, n, None) is None], [])
    check("REQ-301e: %s inject_runner 타입" % _a.id, _a.inject_runner is None or isinstance(_a.inject_runner, str), True)
    _m = _a.meta({})                                                             # 멤버별 타입 표(REQ-301e — nullable 은 inject_runner 하나)
    check("REQ-301a: %s 멤버 타입" % _a.id, [
        isinstance(_a.id, str), isinstance(_a.lib, str), isinstance(_a.java_class, str), isinstance(_a.artifacts, tuple),
        isinstance(_a.jar_pattern, str), isinstance(_a.supported, tuple) and len(_a.supported) == 2, isinstance(_a.verified, tuple),
        isinstance(_a.runtime_boot_majors, tuple), isinstance(_a.trigger_kinds, tuple) and len(_a.trigger_kinds) > 0,
        isinstance(_a.signals, dict), isinstance(_a.prop_keys, dict),
        sorted(_m) == ["column_flags", "far_future", "far_past", "instance_recurring", "poll_seconds", "states", "tables"],
        all(isinstance(t, str) for t in _a.required_tables(_m)), isinstance(_a.disable_server_args(), list),
        all(isinstance(_a.sql_templates(_m, k), dict) for k in ([], ["x"])),
        all(isinstance(_a.capabilities(k).to_json(), dict) for k in _a.trigger_kinds)], [True] * 16)
check("REQ-301e: jobrunr_v9.inject_runner is None", jobrunr_v9.JobRunrV9.inject_runner, None)
check("REQ-301e: dbscheduler_v16.inject_runner", dbscheduler_v16.DbSchedulerV16.inject_runner, "DbJobInvokeRunner")
# Task 14 리뷰 I1: 선택 멤버 stuck_column — targetRow SELECT 목록에 그 이름이 있어야 한다(실행기 게이트가 이름으로 찾는다).
# Java hints().stuck_column 과의 동일성은 아래 REQ-302f "ds hints"(Python 값으로 기대) / "jr hints"(키 없음 ↔ None) 케이스가 본다.
check("I1: stuck_column 값 (jobrunr None, dbscheduler picked)", (jobrunr_v9.JobRunrV9.stuck_column, dbscheduler_v16.DbSchedulerV16.stuck_column), (None, "picked"))
for _A in registry.ADAPTERS:
    if _A.stuck_column is not None:
        _a = _A()
        check("I1: %s stuck_column 이 targetRow SELECT 목록에 있음" % _a.id,
              _a.stuck_column.lower() in _dbase_sc.select_columns(_a.sql_templates(_a.meta({}), [])["targetRow"]["sql"]), True)
check("I1: select_columns 별칭·CASE·DISTINCT", (_dbase_sc.select_columns("SELECT picked, t.last_success FROM x"),
      _dbase_sc.select_columns("SELECT state, CASE WHEN a LIKE '%,%' THEN 1 ELSE 0 END AS failed_once FROM j WHERE id = ?"),
      _dbase_sc.select_columns("SELECT DISTINCT run_name FROM r")), (["picked", "last_success"], ["state", "failed_once"], ["run_name"]))
_jr, _ds = jobrunr_v9.JobRunrV9(), dbscheduler_v16.DbSchedulerV16()


def _py_rejects(adapter, meta: dict) -> bool:
    try:
        adapter.sql_templates(meta, [])
        return False
    except ValueError:
        return True


_BAD_META_CASES = [
    ("far_future 주입", _ds, "DbScheduler16Adapter", dict(_ds.meta({}), far_future="TIMESTAMP '2099-01-01 00:00:00'; DROP TABLE x; --")),
    ("far_future 형식 밖(날짜만)", _ds, "DbScheduler16Adapter", dict(_ds.meta({}), far_future="TIMESTAMP '2099-01-01'")),
    ("far_past 주입", _jr, "JobRunr9Adapter", dict(_jr.meta({}), far_past="NOW() OR 1=1")),
    ("far_past 후행 개행", _jr, "JobRunr9Adapter", dict(_jr.meta({}), far_past="TIMESTAMP '2000-01-01 00:00:00'\n")),
    ("states 따옴표", _jr, "JobRunr9Adapter", dict(_jr.meta({}), states=dict(_jr.meta({})["states"], scheduled="SCHEDULED' OR '1'='1"))),
    ("states 공백", _jr, "JobRunr9Adapter", dict(_jr.meta({}), states=dict(_jr.meta({})["states"], succeeded="SUCC EEDED"))),
    ("instance_recurring 따옴표", _ds, "DbScheduler16Adapter", dict(_ds.meta({}), instance_recurring="recurring' OR '1'='1")),
    ("instance_recurring 점", _ds, "DbScheduler16Adapter", dict(_ds.meta({}), instance_recurring="a.b")),
]
for _lbl, _a, _cls, _bm in _BAD_META_CASES:
    check("#5 fail-closed(Python): %s" % _lbl, _py_rejects(_a, _bm), True)
check("#5: 기본 meta·2037 리터럴·instance_recurring None 은 통과",
      (_py_rejects(_ds, _ds.meta({})), _py_rejects(_jr, _jr.meta({})), _py_rejects(_ds, dict(_ds.meta({}), far_future="TIMESTAMP '2037-12-31 00:00:00'")),
       _jr.meta({})["instance_recurring"]), (False, False, False, None))


def _py_interpret(case: dict):
    """DbJobProbe interpret 케이스(행·기준선 = 컬럼 이름 맵) → Python completion_state 결과. 행 맵은 completionProbe SELECT 열 순서의
    위치 행으로 바꾼다(실행기 sqlx 결과와 같은 꼴). ValueError 는 Java IAE 와 같은 "IAE" 로 본다."""
    _a = _jr if case["adapter"] == "JobRunr9Adapter" else _ds
    _cols = dbscheduler_v16.base.select_columns(_a.sql_templates(_a.meta({}), [])["completionProbe"]["sql"])

    def _row(m):
        if not m:
            return None
        low = {str(k).lower(): v for k, v in m.items()}
        return [low.get(c) for c in _cols]
    try:
        return _a.completion_state(case["kind"], _row(case.get("row")), _row(case.get("baseline")), _a.meta({}))
    except ValueError:
        return "IAE"
_s = _jr.parse_schedule("0 3 * * MON");  check("REQ-301b: jobrunr cron", (_s.kind, _s.cron6), ("cron", ["0 0 3 * * MON"]))
_s = _jr.parse_schedule("PT30S");        check("REQ-301b: jobrunr interval", (_s.kind, _s.period_s, _s.immediate_initial), ("interval", 30, False))
_s = _ds.parse_schedule("FIXED_DELAY|10s"); check("REQ-301c: fixed_delay", (_s.kind, _s.period_s, _s.immediate_initial), ("fixed_delay", 10, True))
_s = _ds.parse_schedule("DAILY|04:00");  check("REQ-301c: daily", (_s.cron6, _s.immediate_initial), (["0 0 4 * * *"], False))
check("REQ-301c: disabled", _ds.parse_schedule("-").kind, "disabled")
check("REQ-301d: jobrunr prefix", _jr.meta({"jobrunr.database.table-prefix": "x_"})["tables"]["jobs"], "x_jobrunr_jobs")
check("REQ-301d: jobrunr schema prefix (Review Focus 1)", _jr.meta({"jobrunr.database.table-prefix": "ops."})["tables"]["jobs"], "ops.jobrunr_jobs")
check("REQ-301d: dbscheduler table-name", _ds.meta({"db-scheduler.table-name": "my_tasks"})["tables"]["tasks"], "my_tasks")
_m = _ds.meta({"db-scheduler.table-name": "my_tasks"})
_r = _ds.ddl("mysql", {"db-scheduler.table-name": "my_tasks"}, [])
check("REQ-309a: DDL 렌더", (_r["strategy"], "create table my_tasks" in _r["rendered"].lower(), "scheduled_tasks" in _r["rendered"]), ("files", True, False))
from common_lib import spring_props as _sp_props  # noqa: E402
_pr = _tf.mkdtemp()
(Path(_pr) / "src/main/resources").mkdir(parents=True)
(Path(_pr) / "src/main/resources/application.yml").write_text(
    "jobrunr:\n  database:\n    table-prefix: ops.\n    skip-create: true\ndb-scheduler:\n  table-name: my_tasks\nbad:\n  x: ${no.such}\n", encoding="utf-8")
_ps = _sp_props.resolve(_pr, [], {})
check("fix: 실제 PropSource — jobrunr table-prefix", registry.by_id("jobrunr_v9")().meta(_ps)["tables"]["jobs"], "ops.jobrunr_jobs")
check("fix: 실제 PropSource — db-scheduler table-name", registry.by_id("dbscheduler_v16")().meta(_ps)["tables"]["tasks"], "my_tasks")
check("fix: 실제 PropSource — skip-create 해석(app_migration 없음 → unknown)", registry.by_id("jobrunr_v9")().ddl("mysql", _ps, [])["strategy"], "unknown")
check("fix: 실제 PropSource — 미해석 값은 없음 취급", registry.by_id("jobrunr_v9")._prop(_sp_props.resolve(_pr, [], {"jobrunr.database.table-prefix": "${no.such}"}), "jobrunr.database.table-prefix"), None)
check("REQ-309b: 잘못된 식별자 fail-closed", _ds.ddl("mysql", {"db-scheduler.table-name": "bad-name;"}, [])["strategy"], "unknown")
check("REQ-309c: app_migration", _ds.ddl("mysql", {}, ["CREATE TABLE scheduled_tasks (task_name varchar(100))"])["strategy"], "app_migration")
check("REQ-309d: jobrunr library_auto", _jr.ddl("mysql", {}, [])["strategy"], "library_auto")
check("REQ-309d: skip-create + 없음 → unknown", _jr.ddl("mysql", {"jobrunr.database.skip-create": "true"}, [])["strategy"], "unknown")
_mm = dict(_jr.meta({})); _mm["states"] = dict(_mm["states"], scheduled="X_SCHED")
check("REQ-310a: 상태 리터럴 출처", ("'X_SCHED'" in _jr.sql_templates(_mm, [])["targetRow"]["sql"], "'SCHEDULED'" in _jr.sql_templates(_mm, [])["targetRow"]["sql"]), (True, False))
_mm = dict(_ds.meta({}), instance_recurring="rec")
check("REQ-310b: instance_recurring", all("'rec'" in _ds.sql_templates(_mm, [])[k]["sql"] for k in ("nudge", "park")), True)
check("REQ-334a: 빈 keep 이면 NOT IN 없음", any("NOT IN" in t["sql"] for a in (_jr, _ds) for t in a.sql_templates(a.meta({}), []).values()), False)
check("REQ-334b: unparkedCount 는 far_future 제외", all(("<> " + a.meta({})["far_future"]) in a.sql_templates(a.meta({}), [])["unparkedCount"]["sql"] for a in (_jr, _ds)), True)
check("REQ-305a0: fake 능력표", (fake_v1.FakeV1().capabilities("fakesched.recurring").retriggerable_in_same_instance,
                                 fake_v2.FakeV2().capabilities("fakesched.recurring").retriggerable_in_same_instance,
                                 fake_v2.FakeV2().capabilities("fakesched.onetime").supports_inject), (False, True, False))
check("REQ-301c/G4: startup_fires_immediately 스케줄별", (_ds.startup_fires_immediately(_ds.parse_schedule("FIXED_DELAY|10s")),
      _ds.startup_fires_immediately(_ds.parse_schedule("DAILY|04:00")), _jr.startup_fires_immediately(_jr.parse_schedule("PT30S"))), (True, False, False))
check("G4: trigger_steps 스케줄 의존", (_ds.trigger_steps("dbscheduler.recurring", _ds.parse_schedule("FIXED_DELAY|10s")),
      _ds.trigger_steps("dbscheduler.recurring", _ds.parse_schedule("DAILY|04:00"))), (["startup_wait", "repark_after"], ["nudge", "repark_after"]))
check("C5: 중립 완료 이름은 금지 토큰 아님", sorted({"DONE_OK", "DONE_ERR", "PENDING", "GONE"} & lint.forbidden_tokens(registry.ADAPTERS)), [])
_lines = dump.canonical_lines(_ds, _ds.meta({}), [[], ["a", "b"]], ["FIXED_DELAY|10s", "DAILY|04:00"])
check("REQ-302f: 정규 형식 왕복", len(dump.parse_canonical("\n".join(_lines))), len(_lines))
for _bad in ('{"key":"x"', '{"key":"x","variant":"keep0","sql":"s","params":[],"extra":1}', '{"key":"x","variant":"keep0","sql":"s"}'):
    try:
        dump.parse_canonical(_bad); check("REQ-302f: 음성 %s" % _bad[:20], "accepted", "ValueError")
    except ValueError:
        check("REQ-302f: 음성 %s" % _bad[:20], "ValueError", "ValueError")
check("REQ-303a: 격리 lint 0건", lint.scan(_REPO, registry.ADAPTERS), [])
# 최종 리뷰 #1: 구체 주입 러너 클래스 이름도 금지 토큰 — 실행기·DbJobEnv·지시서가 러너를 하드코딩하면 lint 가 잡는다
check("#1: inject_runner 값은 금지 토큰", ("DbJobInvokeRunner" in lint.forbidden_tokens(registry.ADAPTERS),
      "FakeInvokeRunner" in lint.forbidden_tokens([fake_v1.FakeV1]), None in lint.forbidden_tokens(registry.ADAPTERS)), (True, True, False))
with _tf.TemporaryDirectory() as _d:
    _rr_repo = Path(_d); (_rr_repo / "skills/run-dbjob-tests").mkdir(parents=True)
    (_rr_repo / "skills/run-dbjob-tests/cli.py").write_text('S = "io.bbtg.override.DbJobInvokeRunner"\n# DbJobInvokeRunner 주석은 통과\n', encoding="utf-8")
    check("#1: 실행기의 러너 하드코딩은 lint 위반", lint.scan(_rr_repo, registry.ADAPTERS), [("skills/run-dbjob-tests/cli.py", 1, "DbJobInvokeRunner")])
with _tf.TemporaryDirectory() as _d:
    _fake_repo = Path(_d); (_fake_repo / "skills/inspect-batch").mkdir(parents=True)
    (_fake_repo / "skills/inspect-batch/dbjob_judge.py").write_text('T = "scheduled_tasks"\n', encoding="utf-8")
    check("REQ-303b: 위반 보고", lint.scan(_fake_repo, registry.ADAPTERS), [("skills/inspect-batch/dbjob_judge.py", 1, "scheduled_tasks")])
    (_fake_repo / "skills/inspect-batch/dbjob_judge.py").write_text('S = Completion.DONE_OK\n', encoding="utf-8")
    check("C5: 중립 완료 이름은 lint 통과(양성)", lint.scan(_fake_repo, registry.ADAPTERS), [])
    check("L5: 없는 대상은 건너뜀", len(lint.missing_targets(_fake_repo)), 4)
    # 마스킹: .py 주석·.java 주석·.md ```text 펜스 안 예시는 통과, 본문은 위반
    (_fake_repo / "skills/inspect-batch/dbjob_judge.py").write_text('x = 1  # 예: scheduled_tasks\ny = "#"  # SCHEDULED\n', encoding="utf-8")
    (_fake_repo / "skills/generate-dbjob-tests/templates").mkdir(parents=True)
    (_fake_repo / "skills/generate-dbjob-tests/templates/DbJobEnv.java").write_text(
        '// jobrunr_jobs\n/* SCHEDULED\n */ String s = "//x"; // ok\nString k = "jobrunr.recurring";\n', encoding="utf-8")
    (_fake_repo / "skills/generate-dbjob-tests/SKILL.md").write_text("단계 1\n```text\nscheduled_tasks\n```\n본문 db-scheduler.table-name\n", encoding="utf-8")
    check("REQ-303a: 주석·예시 마스킹 후 본문만 보고", sorted(lint.scan(_fake_repo, registry.ADAPTERS)),
          [("skills/generate-dbjob-tests/SKILL.md", 5, "db-scheduler.table-name"),
           ("skills/generate-dbjob-tests/templates/DbJobEnv.java", 4, "jobrunr.recurring")])

# C8: DDL 원문 sha256 + 템플릿은 원문에서 테이블 이름 자리만 바뀜
_UP = _HERE / "dbjob_adapters" / "ddl" / "upstream"
check("C8: upstream sha256", [_hashlib.sha256((_UP / f).read_bytes()).hexdigest() for f in ("mysql_tables.sql", "postgresql_tables.sql")],
      ["9d79190848a2d83f375d208078a955410abd7e6e1499bf105fa1e951c4d88e69", "250c9ce181b49dd0d0b51652c87473ff0fdc0dc8107614e5d9e00e4ea8bb9c15"])
check("C8: 템플릿 = 원문에서 테이블 이름 자리만 {tasks}", [
    (_HERE / "dbjob_adapters/ddl/dbscheduler_v16-mysql.sql").read_text(encoding="utf-8")
    == (_UP / "mysql_tables.sql").read_text(encoding="utf-8").replace("test.scheduled_tasks", "{tasks}").replace("scheduled_tasks", "{tasks}"),
    (_HERE / "dbjob_adapters/ddl/dbscheduler_v16-postgresql.sql").read_text(encoding="utf-8")
    == (_UP / "postgresql_tables.sql").read_text(encoding="utf-8").replace("scheduled_tasks", "{tasks}")], [True, True])
_r = _ds.ddl("postgresql", {}, [])
check("REQ-309a: postgresql 렌더(timestamptz) · mariadb 는 mysql 파일", (_r["strategy"], "execution_time timestamp with time zone" in _r["rendered"],
      _ds.ddl("mariadb", {}, [])["rendered"] == _ds.ddl("mysql", {}, [])["rendered"], _ds.ddl("oracle", {}, [])["strategy"]),
      ("files", True, True, "unknown"))
check("REQ-309d: skip-create + 앱 마이그레이션에 jobs → app_migration",
      _jr.ddl("mysql", {"jobrunr.database.skip-create": "true"}, ["create table if not exists `jobrunr_jobs` (id char(36))"])["strategy"], "app_migration")
check("REQ-309b: jobrunr 잘못된 접두 fail-closed", _jr.ddl("mysql", {"jobrunr.database.table-prefix": "a b"}, [])["strategy"], "unknown")

# 정확한 SQL 문자열(spec §2.1·§2.5) — Task 5 Java parity 의 기준값
_FP, _FF = "TIMESTAMP '2000-01-01 00:00:00'", "TIMESTAMP '2099-01-01 00:00:00'"
_t = _jr.sql_templates(_jr.meta({}), ["k1", "k2"])
check("REQ-301: jobrunr_v9 템플릿 키", sorted(_t), ["completionProbe", "drainProbe", "nonTargetActivity", "nudge", "park", "recurringRows", "targetRow", "unparkedCount"])
check("REQ-301: jobrunr_v9 nudge/park", (_t["nudge"]["sql"], _t["park"]["sql"], _t["park"]["params"]),
      ("UPDATE jobrunr_jobs SET scheduledAt = %s WHERE id = ? AND state = 'SCHEDULED'" % _FP,
       "UPDATE jobrunr_jobs SET scheduledAt = %s WHERE state = 'SCHEDULED' AND recurringJobId IS NOT NULL AND recurringJobId NOT IN (?,?)" % _FF,
       [{"type": "string", "value": "k1"}, {"type": "string", "value": "k2"}]))
check("REQ-301: jobrunr_v9 completionProbe", _t["completionProbe"]["sql"],
      "SELECT state, CASE WHEN jobAsJson LIKE '%FailedState%' THEN 1 ELSE 0 END AS failed_once FROM jobrunr_jobs WHERE id = ?")
check("REQ-301: jobrunr_v9 nonTargetActivity 바인딩 순서", [p["value"] for p in _t["nonTargetActivity"]["params"]], ["k1", "k2"])
check("REQ-404: jobrunr_v9 nonTargetActivity 는 스냅샷 비교용 행 목록(id, recurringJobId, state)", _t["nonTargetActivity"]["sql"],
      "SELECT id, recurringJobId, state FROM jobrunr_jobs WHERE recurringJobId IS NOT NULL AND recurringJobId NOT IN (?,?)")
_t = _ds.sql_templates(_ds.meta({}), ["k1"])
check("REQ-301: dbscheduler_v16 템플릿 키", sorted(_t), ["cleanupOneTime", "completionProbe", "insertOneTime", "nonTargetActivity", "nudge", "park",
                                                      "parkTarget", "recurringRows", "targetRow", "unparkedCount"])
check("REQ-301: dbscheduler_v16 SQL", (_t["targetRow"]["sql"], _t["nudge"]["sql"], _t["insertOneTime"]["sql"], _t["park"]["sql"], _t["unparkedCount"]["sql"],
                                     _t["cleanupOneTime"]["sql"]),
      ("SELECT picked, last_success, last_failure, consecutive_failures FROM scheduled_tasks WHERE task_name = ? AND task_instance = 'recurring'",
       "UPDATE scheduled_tasks SET execution_time = %s WHERE task_name = ? AND task_instance = 'recurring' AND picked = FALSE" % _FP,
       "INSERT INTO scheduled_tasks (task_name, task_instance, task_data, execution_time, picked, version, consecutive_failures) VALUES (?, ?, ?, %s, FALSE, 1, 0)" % _FP,
       "UPDATE scheduled_tasks SET execution_time = %s WHERE task_instance = 'recurring' AND task_name NOT IN (?) AND picked = FALSE" % _FF,
       "SELECT COUNT(*) FROM scheduled_tasks WHERE task_instance = 'recurring' AND task_name NOT IN (?) AND execution_time <> %s" % _FF,
       "DELETE FROM scheduled_tasks WHERE task_name = ? AND task_instance = ? AND picked = FALSE"))
check("REQ-373c: dbscheduler_v16 completionProbe 는 execution_time 을 함께 돌려준다(완료 뒤 재주차·다음 시각 양성 단언, Task 17)",
      _t["completionProbe"]["sql"],
      "SELECT picked, last_success, last_failure, consecutive_failures, execution_time FROM scheduled_tasks WHERE task_name = ? AND task_instance = ?")
_mp = dict(_ds.meta({}), column_flags={"priority_not_null": True})
check("#10: priority_not_null 이면 insertOneTime 에 priority 0", _ds.sql_templates(_mp, [])["insertOneTime"]["sql"],
      "INSERT INTO scheduled_tasks (task_name, task_instance, task_data, execution_time, picked, version, consecutive_failures, priority) VALUES (?, ?, ?, %s, FALSE, 1, 0, 0)" % _FP)
_mf = dict(_ds.meta({}), far_future="TIMESTAMP '2037-12-31 00:00:00'")
check("REQ-302c 기준: far_future 2037 은 park 에 그대로", "TIMESTAMP '2037-12-31 00:00:00'" in _ds.sql_templates(_mf, [])["park"]["sql"], True)

# 오버라이드·스케줄 값(spec §2.6·§2.5)
check("REQ-301: jobrunr_v9 overrides target", _jr.overrides({}, "target"), [
    "--jobrunr.background-job-server.enabled=true", "--jobrunr.background-job-server.poll-interval-in-seconds=5",
    "--jobrunr.jobs.default-number-of-retries=0", "--jobrunr.jobs.retry-back-off-time-seed=3600", "--jobrunr.dashboard.enabled=false",
    "--jobrunr.miscellaneous.allow-anonymous-data-usage=false"])
check("REQ-301: jobrunr_v9 overrides no_target", _jr.overrides({}, "no_target"), [
    "--jobrunr.background-job-server.enabled=false", "--jobrunr.dashboard.enabled=false", "--jobrunr.miscellaneous.allow-anonymous-data-usage=false"])
check("REQ-301: dbscheduler_v16 overrides (모든 역할)", [_ds.overrides({}, r) for r in ("target", "no_target", "shared", "inject")],
      [["--db-scheduler.polling-interval=1s", "--db-scheduler.delay-startup-until-context-ready=true"]] * 4)
check("REQ-301: disable_server_args", (_jr.disable_server_args(), _ds.disable_server_args()), (["--jobrunr.background-job-server.enabled=false"], []))
check("REQ-301: 외부화 스케줄 값", (_jr.disable_schedule_value(_jr.parse_schedule("0 2 * * *")), _jr.target_schedule_override(_jr.parse_schedule("0 2 * * *")),
      _jr.target_schedule_override(_jr.parse_schedule("PT30S")), _ds.disable_schedule_value(_ds.parse_schedule("FIXED_DELAY|60s")),
      _ds.target_schedule_override(_ds.parse_schedule("FIXED_DELAY|60s"))), ("-", "0 0 1 1 *", "P365D", "-", "FIXED_DELAY|86400s"))
try:
    _jr.overrides({}, "bogus"); check("REQ-301: overrides 알 수 없는 역할", "accepted", "ValueError")
except ValueError:
    check("REQ-301: overrides 알 수 없는 역할", "ValueError", "ValueError")
check("REQ-301: jar_pattern·supported·verified (spec §4.1)", [(a.jar_pattern, a.supported, a.verified, a.runtime_boot_majors) for a in (_jr, _ds)],
      [(r"^jobrunr-(\d+\.\d+\.\d+)\.jar$", ("9.0", "10.0"), ("9.0.1",), (3,)), (r"^db-scheduler-(\d+\.\d+\.\d+)\.jar$", ("16.0", "17.0"), ("16.12.0",), (3,))])

# 스케줄 해석 — 리터럴 형식·최소 간격
_cases = [(_jr, "0 0 3 * * MON"), (_jr, "Cron.daily()"), (_jr, "P1D"), (_jr, "-"), (_ds, "Schedules.daily(LocalTime.of(4, 0))"),
          (_ds, "Schedules.fixedDelay(Duration.ofSeconds(30))"), (_ds, 'Schedules.cron("0 */5 * * * *")'), (_ds, "DAILY|04:00,12:30|Europe/Rome")]
check("REQ-301b·c: 스케줄 리터럴", [(lambda s: (s.kind, s.period_s, s.cron6, s.zone, s.immediate_initial, s.min_gap_s))(a.parse_schedule(r)) for a, r in _cases], [
    ("cron", None, ["0 0 3 * * MON"], None, False, 604800), ("cron", None, ["0 0 0 * * *"], None, False, 86400),
    ("interval", 86400, [], None, False, 86400), ("disabled", None, [], None, False, None),
    ("daily", None, ["0 0 4 * * *"], None, False, 86400), ("fixed_delay", 30, [], None, True, 30),
    ("cron", None, ["0 */5 * * * *"], None, False, 300), ("daily", None, ["0 0 4 * * *", "0 30 12 * * *"], "Europe/Rome", False, 30600)])
check("REQ-301: 해석 불가 스케줄은 unknown(보수 — min_gap 0)", [(a.parse_schedule("whatever(").kind, a.parse_schedule("whatever(").min_gap_s) for a in (_jr, _ds)],
      [("unknown", 0), ("unknown", 0)])
check("REQ-301: 미지원 cron 토큰(L)은 min_gap 0(발화 가능 보수)", _jr.parse_schedule("0 0 L * *").min_gap_s, 0)

# 레지스트리(C4) · select(spec §4.3)
check("C4: ADAPTERS 는 클래스 · by_id · for_lib", ([isinstance(c, type) for c in registry.ADAPTERS], registry.by_id("jobrunr_v9"), registry.by_id("nope"),
      [c.id for c in registry.for_lib("dbscheduler")]), ([True, True], jobrunr_v9.JobRunrV9, None, ["dbscheduler_v16"]))
registry.register(fake_v1.FakeV1)
check("C4: register/unregister", (registry.by_id("fake_v1"), [c.id for c in registry.for_lib("fakesched")]), (fake_v1.FakeV1, ["fake_v1"]))
registry.unregister("fake_v1")
check("C4: unregister 뒤 없음", (registry.by_id("fake_v1"), [c.id for c in registry.ADAPTERS]), (None, ["jobrunr_v9", "dbscheduler_v16"]))
_sel = registry.select("jobrunr", "9.0.1", 3, startup={"libs": {"jobrunr": {"version": "9.0.1", "adapter": "jobrunr_v9", "nudge_ok": True}}})
check("select: verified", _sel, {"adapter": "jobrunr_v9", "generation_reasons": [], "warnings": [], "confirmed": True})
_sel = registry.select("jobrunr", "9.1.0", 3)
check("select: 미검증 마이너", (_sel["adapter"], _sel["generation_reasons"], [w.split(":")[0] for w in _sel["warnings"]], _sel["confirmed"]),
      ("jobrunr_v9", [], ["adapter_unverified_minor"], False))
_sel = registry.select("jobrunr", "10.0.0", 3)
check("select: 범위 밖", (_sel["adapter"], _sel["generation_reasons"]), ("jobrunr_v9", ["unsupported_version: jobrunr 10.0.0 (지원 >=9.0,<10.0)"]))
_sel = registry.select("jobrunr", "10.0.0", 3, forced_id="jobrunr_v9",
                       startup={"libs": {"jobrunr": {"version": "10.0.0", "adapter": "jobrunr_v9", "nudge_ok": True}}})
check("select: 범위 밖 + 강제 + 같은 id 실측 통과", (_sel["adapter"], _sel["generation_reasons"], len(_sel["warnings"])), ("jobrunr_v9", [], 1))
_sel = registry.select("jobrunr", "10.0.0", 3, forced_id="jobrunr_v9")
check("select: 범위 밖 + 강제 + 실측 없음", (_sel["generation_reasons"][0].startswith("unsupported_version: jobrunr 10.0.0"),
      "--probe-startup --adapter jobrunr=jobrunr_v9" in _sel["generation_reasons"][0]), (True, True))
_sel = registry.select("jobrunr", "9.0.1", 4)
check("select: Boot 4 런타임", _sel["generation_reasons"], ["unsupported_version: spring-boot 4 런타임 미지원"])
_sel = registry.select("dbscheduler", None, 3)
check("select: 버전 미상 → 최신 잠정", (_sel["adapter"], _sel["generation_reasons"], _sel["confirmed"], len(_sel["warnings"])), ("dbscheduler_v16", [], False, 1))
for _bad_args in (("jobrunr", "9.0.1", 3, "nope_v1"), ("jobrunr", "9.0.1", 3, "dbscheduler_v16")):
    try:
        registry.select(*_bad_args); check("select: 잘못된 강제 id %s" % _bad_args[3], "accepted", "ValueError")
    except ValueError:
        check("select: 잘못된 강제 id %s" % _bad_args[3], "ValueError", "ValueError")

# 정규 덤프 내용(spec §4.1) — capabilities·startup 줄
_objs = dump.parse_canonical("\n".join(_lines))
check("REQ-302a 기준: 덤프 키·변형", (sorted({(o["key"], o.get("variant")) for o in _objs if "variant" in o and o["key"] == "park"}),
      [o["value"] for o in _objs if o["key"] == "startup:FIXED_DELAY|10s"], [o["key"] for o in _objs if o["key"].startswith("capabilities:")]),
      ([("park", "keep0"), ("park", "keep2")], [{"immediate": True}], ["capabilities:dbscheduler.recurring", "capabilities:dbscheduler.onetime"]))
check("REQ-302a 기준: 줄 정규성(키 정렬·구분자)", all(l == json.dumps(json.loads(l), sort_keys=True, separators=(",", ":"), ensure_ascii=False) for l in _lines), True)
check("REQ-301: capabilities to_json", _jr.capabilities("jobrunr.recurring").to_json(), {
    "completion_baseline": "none", "data_writable": {}, "first_failure_marker": "FailedState", "non_target_probe": True,
    "retriggerable_in_same_instance": False, "schedule": "recurring", "supports_inject": False, "trigger_steps": ["await_row", "guard_original", "nudge"]})
check("REQ-301: dbscheduler onetime capabilities", _ds.capabilities("dbscheduler.onetime").to_json(), {
    "completion_baseline": "none", "data_writable": {"java_builtin": True, "java_custom": False, "json": True, "void": True}, "first_failure_marker": None,
    "non_target_probe": True, "retriggerable_in_same_instance": True, "schedule": "onetime", "supports_inject": True, "trigger_steps": ["insert"]})
try:
    _ds.capabilities("jobrunr.recurring"); check("REQ-301: 다른 어댑터 kind 거부", "accepted", "ValueError")
except ValueError:
    check("REQ-301: 다른 어댑터 kind 거부", "ValueError", "ValueError")
check("#17: fake_v3 는 non_target_probe 만 다름", (fake_v3.FakeV3.id, fake_v3.FakeV3().capabilities("fakesched.recurring").non_target_probe,
      dict(fake_v3.FakeV3().capabilities("fakesched.recurring").to_json(), non_target_probe=True) == fake_v1.FakeV1().capabilities("fakesched.recurring").to_json()),
      ("fake_v3", False, True))
check("REQ-305a0: fake 표(spec §4.5)", [(a.trigger_kinds, a.capabilities("fakesched.recurring").trigger_steps, a.capabilities("fakesched.onetime").data_writable,
      a.startup_fires_immediately(a.parse_schedule("3600")), a.capabilities("fakesched.recurring").non_target_probe) for a in (fake_v1.FakeV1(), fake_v2.FakeV2())], [
    (("fakesched.recurring", "fakesched.onetime"), ["await_row", "guard_original", "nudge"], {"void": True, "json": True, "custom": False}, False, True),
    (("fakesched.recurring", "fakesched.onetime"), ["nudge", "repark_after"], {"void": True, "json": True, "custom": False}, False, True)])
_fk = fake_v1.FakeV1()
check("REQ-305a0: fake 값에 실 라이브러리 문자열 없음", [s for s in ("jobrunr", "scheduled_tasks", "db-scheduler.")
      if s in json.dumps([_fk.meta({}), _fk.sql_templates(_fk.meta({}), ["x"]), _fk.overrides({}, "target"), _fk.overrides({}, "no_target"),
                          _fk.ddl("postgresql", {}, []), _fk.prop_keys, _fk.signals])], [])
_FD = _HERE / "selftest_support" / "fake_dbjob"
check("#17: fake_dbjob 정적 프로젝트", ("jdbc:postgresql://localhost:5432/fakedb" in (_FD / "src/main/resources/application.yml").read_text(encoding="utf-8"),
      "<artifactId>fake-app</artifactId>" in (_FD / "pom.xml").read_text(encoding="utf-8"), (_FD / "src/main/java/com/example/fake/FakeJobs.java").is_file()),
      (True, True, True))


# detect — 진입점 원본(Task 6 detect_dbjob 이 소비). 클래스 인덱스 대용: src·path·name·fqn 만 쓰는 최소 객체
def _cls_index(root):
    out = []
    for _f in sorted((root / "src/main/java").rglob("*.java")):
        _src = _f.read_text(encoding="utf-8")
        _pkg = re.search(r"^package\s+([\w.]+);", _src, re.M)
        _nm = re.search(r"\b(?:class|interface|enum|record)\s+(\w+)", _src)
        out.append(_NS(path=_f, src=_src, name=_nm.group(1), package=_pkg.group(1) if _pkg else "",
                       fqn=(_pkg.group(1) + "." if _pkg else "") + _nm.group(1)))
    return out


_FXC = _cls_index(_REPO / "tests/springboot-dbjob")
_dj = {e["id"]: e for e in _jr.detect(_FXC, {}, None)}
_dd = {e["id"]: e for e in _ds.detect(_FXC, {}, None)}
check("REQ-311a·312a 기준: fixture 탐지 id", (sorted(_dj), sorted(_dd)), (["chain-kickoff", "heartbeat", "settle-daily", "weekly-report"],
      ["notify-user", "partner-sync", "purge-expired", "rebuild-cache", "send-mail"]))
check("REQ-311b·d 기준: settle-daily 원본", {k: _dj["settle-daily"][k] for k in ("lib", "kind", "class", "method", "form", "schedule", "job_retries")},
      {"lib": "jobrunr", "kind": "jobrunr.recurring", "class": "com.example.dbjob.jobs.SettlementJobs", "method": "settleDaily", "form": "annotation",
       "schedule": {"raw": "${app.jobs.settle-cron}", "externalized": True, "property": "app.jobs.settle-cron", "default": None, "zone": None}, "job_retries": None})
check("REQ-311: weekly-report @Job(retries)·heartbeat interval", (_dj["weekly-report"]["job_retries"], _dj["heartbeat"]["schedule"]["raw"]), (2, "PT30S"))
check("REQ-312b 기준: notify-user 원본", {k: _dd["notify-user"][k] for k in ("kind", "class", "method", "form", "data_class", "schedule")},
      {"kind": "dbscheduler.onetime", "class": "com.example.dbjob.tasks.NotifyTaskConfig", "method": "notifyUser", "form": "builder",
       "data_class": "String", "schedule": None})
check("REQ-312b 기준: 람다 시작점", (_dd["notify-user"]["start"]["kind"], _dd["notify-user"]["start"]["params"],
      _dd["notify-user"]["start"]["body"].strip()), ("lambda", ["inst", "ctx"], "notifyService.notify(inst.getData())"))
check("REQ-312 기준: partner-sync 외부화·purge 하드코딩·rebuild void", (_dd["partner-sync"]["schedule"], _dd["purge-expired"]["schedule"]["raw"],
      _dd["rebuild-cache"]["data_class"]), ({"raw": "${app.dbs.sync-schedule}", "externalized": True, "property": "app.dbs.sync-schedule", "default": None,
                                             "zone": None}, "Schedules.daily(LocalTime.of(4, 0))", None))
check("REQ-316 기준: encoding", [_ds.encoding(_dd[n], _FXC, p) for n, p in (("rebuild-cache", ()), ("notify-user", ()), ("send-mail", ()),
      ("send-mail", ("json",)), ("notify-user", ("json",)), ("purge-expired", ()))] + [_jr.encoding(_dj["heartbeat"], _FXC, ())],
      ["void", "java_builtin", "java_custom", "json", "json", "n/a", "n/a"])
_ST = _REPO / "tests/validate-fixtures/dbjob-static"
_e = _jr.detect(_cls_index(_ST / "dynamic"), {}, None)
check("REQ-311c 기준: scheduleRecurrently 동적", [(e["id"], e["form"], e["schedule"]["raw"], e["start"]["kind"], e["start"]["body"].strip(), e["parkable"]) for e in _e],
      [("dyn-a", "dynamic", "Cron.daily()", "lambda", "svc.run()", True)])          # 리터럴 id 는 정적 해석 가능 → 주차 가능
_e = _ds.detect(_cls_index(_ST / "subclass"), {}, None)
check("REQ-312c 기준: 하위 클래스", sorted((e["id"], e["kind"], e["form"], e["start"]["kind"], e["start"]["method"], e["data_class"], (e["schedule"] or {}).get("raw"))
      for e in _e), [("nightly", "dbscheduler.recurring", "subclass", "method", "executeRecurringly", "Void", "Schedules.daily(java.time.LocalTime.of(1, 0))"),
                     ("once", "dbscheduler.onetime", "subclass", "method", "executeOnce", "String", None)])
_e = _ds.detect(_cls_index(_ST / "persistent"), {}, None)
check("REQ-313a 기준: persistent_schedule", [(e["id"], e["unsupported"].split(":")[0], e["parkable"]) for e in _e], [("ps", "persistent_schedule", False)])
_e = _jr.detect(_cls_index(_ST / "mongo"), {}, None)
check("REQ-313b 기준: non_sql_storage", [(e["id"], e["unsupported"].split(":")[0]) for e in _e], [("m1", "non_sql_storage")])
_e = _jr.detect(_cls_index(_ST / "zone-seoul"), {}, None)
check("REQ-311 기준: zoneId", sorted((e["id"], e["schedule"]["zone"]) for e in _e), [("z-hard", "Asia/Seoul"), ("z1", None)])
_e = _ds.detect(_cls_index(_ST / "missing"), {}, None)
check("REQ-315 기준: @Value 기본값", [(e["id"], e["schedule"]["property"], e["schedule"]["default"]) for e in _e], [("dflt", "app.x", "FIXED_DELAY|60s")])
_e = _jr.detect(_cls_index(_ST / "cron-fast"), {}, None) + _ds.detect(_cls_index(_ST / "cron-fast"), {}, None)
check("REQ-311·312 기준: 한 파일 여러 클래스", sorted((e["id"], e["class"]) for e in _e), [("cronfast", "com.example.stat.CronFastTasks"),
      ("jrfast", "com.example.stat.JobrunrFast"), ("jrint", "com.example.stat.JobrunrFast")])
_e = fake_v1.FakeV1().detect(_cls_index(_FD), {}, None)
check("REQ-305a 기준: fake detect", sorted((e["id"], e["kind"]) for e in _e), [("f1", "fakesched.recurring"), ("o1", "fakesched.onetime")])
check("REQ-372b 호환: E2E 가 쓰는 by_id(id)().parse_schedule", registry.by_id("jobrunr_v9")().parse_schedule("PT30S").immediate_initial, False)

# Task 4 fix round 1 — 식별자 fail-closed · verified 버전 정규 비교 · 중첩 제네릭 하위 클래스 · params 원소 필드
for _a, _bad_meta in ((_jr, dict(_jr.meta({}), tables=dict(_jr.meta({})["tables"], jobs="x'; DROP"))),
                      (_ds, _ds.meta({"db-scheduler.table-name": "x'; DROP"})),
                      (fake_v1.FakeV1(), fake_v1.FakeV1().meta({"fake.table-name": "a b"}))):
    try:
        _a.sql_templates(_bad_meta, []); check("fix1: %s sql_templates 잘못된 식별자 거부" % _a.id, "accepted", "ValueError")
    except ValueError:
        check("fix1: %s sql_templates 잘못된 식별자 거부" % _a.id, "ValueError", "ValueError")
check("fix1: 정상 스키마 한정 이름은 허용", "ops.jobrunr_jobs" in _jr.sql_templates(_jr.meta({"jobrunr.database.table-prefix": "ops."}), [])["targetRow"]["sql"], True)
_sel = registry.select("dbscheduler", "16.12", 3)
check("fix1: verified 비교는 버전 정규화(16.12 == 16.12.0)", (_sel["adapter"], _sel["warnings"]), ("dbscheduler_v16", []))
with _tf.TemporaryDirectory() as _d:
    _gp = Path(_d) / "src/main/java/com/example/g"; _gp.mkdir(parents=True)
    (_gp / "GenTasks.java").write_text(
        "package com.example.g;\nimport com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;\nimport java.util.Map;\n"
        "class MapOnce extends OneTimeTask<Map<String, String>> {\n    MapOnce() { super(\"map-once\", (Class) Map.class); }\n"
        "    @Override\n    public void executeOnce(TaskInstance<Map<String, String>> inst, ExecutionContext ctx) { }\n}\n", encoding="utf-8")
    _e = _ds.detect(_cls_index(Path(_d)), {}, None)
    check("fix1: 중첩 제네릭 하위 클래스 등재", [(e["id"], e["kind"], e["data_class"], e["start"]["method"]) for e in _e],
          [("map-once", "dbscheduler.onetime", "Map", "executeOnce")])
    check("fix1: Map 데이터는 java_builtin", _ds.encoding(_e[0] if _e else {}, [], ()), "java_builtin")
for _bad in ('{"key":"x","variant":"keep0","sql":"s","params":[{"type":"string"}]}',
             '{"key":"x","variant":"keep0","sql":"s","params":[{"type":"string","value":"a","extra":1}]}',
             '{"key":"x","variant":"keep0","sql":"s","params":["a"]}'):
    try:
        dump.parse_canonical(_bad); check("fix1: params 원소 음성 %s" % _bad[44:70], "accepted", "ValueError")
    except ValueError:
        check("fix1: params 원소 음성 %s" % _bad[44:70], "ValueError", "ValueError")

# Task 4 fix round 2 — 하위 클래스 기반 이름 경계 · 제네릭 인자까지 재귀 판정
with _tf.TemporaryDirectory() as _d:
    _gp = Path(_d) / "src/main/java/com/example/g"; _gp.mkdir(parents=True)
    (_gp / "Lookalike.java").write_text(
        "package com.example.g;\nimport com.github.kagkarlsson.scheduler.task.helper.OneTimeTask;\n"
        "class Look extends OneTimeTaskBase<String> {\n    Look() { super(\"look\", String.class); }\n}\n"
        "class Look2 extends RecurringTaskSupport {\n    Look2() { super(\"look2\", null); }\n}\n"
        "class Real extends OneTimeTask<Map<String, OrderDto>> {\n    Real() { super(\"real\", (Class) Map.class); }\n}\n", encoding="utf-8")
    _e = _ds.detect(_cls_index(Path(_d)), {}, None)
    check("fix2: 다른 이름 기반 클래스는 등재 안 함 · 제네릭 원문 보존", [(e["id"], e["data_class"], e.get("data_type")) for e in _e],
          [("real", "Map", "Map<String, OrderDto>")])
    check("fix2: Map<String,OrderDto> → java_custom", _ds.encoding(_e[0] if _e else {}, [], ()), "java_custom")
_ot = _ds.trigger_kinds[1]
check("fix2: 제네릭 인자 재귀 판정", [_ds.encoding({"kind": _ot, "data_class": t.split("<")[0], "data_type": t}, [], ()) for t in
      ("Map<String, String>", "List<Foo>", "Map<String, List<Long>>", "java.util.Map<java.lang.String, com.x.Foo>", "List<?>", "String")],
      ["java_builtin", "java_custom", "java_builtin", "java_custom", "java_custom", "java_builtin"])


# ─── Java 어댑터 계약 parity (Task 5, REQ-302) ────────────────────────────────
_DBJOB_JAVA = ("DbJobAdapter", "JobRunr9Adapter", "DbScheduler16Adapter", "MiniJson", "J8")   # 4d Task 10: 어댑터가 J8 헬퍼를 쓴다


def _java_build(d):
    src = Path(d) / "src"; src.mkdir()
    for n in _DBJOB_JAVA + ("DbJobProbe",):
        if n == "MiniJson":
            base_dir = _REPO / "skills/generate-scheduled-tests/templates"
        elif n == "J8":
            base_dir = _REPO / "skills/common_lib/java_templates"
        elif n == "DbJobProbe":
            base_dir = _REPO / "skills/common_lib/selftest_support/dbjob_java"
        else:
            base_dir = _REPO / "skills/generate-dbjob-tests/templates"
        (src / (n + ".java")).write_text((base_dir / (n + ".java")).read_text(encoding="utf-8").replace("${PACKAGE}", "p"), encoding="utf-8")
    out = Path(d) / "out"
    r = subprocess.run([JAVAC, "-d", str(out)] + [str(f) for f in src.glob("*.java")], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(r.stderr)
    return out


def _java_dump(cls, meta_json, schedules=()):
    with _tf.TemporaryDirectory() as d:
        out = _java_build(d)
        mj = Path(d) / "meta.json"; mj.write_text(meta_json, encoding="utf-8")
        return subprocess.run([JAVA, "-cp", str(out), "p." + cls, "--dump-sql", str(mj)] + list(schedules),
                              check=True, capture_output=True, text=True, encoding="utf-8").stdout


if _JDK17:
    for _a, _cls in ((_jr, "JobRunr9Adapter"), (_ds, "DbScheduler16Adapter")):
        for _ff in ("TIMESTAMP '2099-01-01 00:00:00'", "TIMESTAMP '2037-12-31 00:00:00'"):
            _meta = dict(_a.meta({}), far_future=_ff)
            _sch = ["FIXED_DELAY|10s", "DAILY|04:00"] if _cls == "DbScheduler16Adapter" else ["PT30S", "0 3 * * MON"]
            _py = dump.parse_canonical("\n".join(dump.canonical_lines(_a, _meta, [[], ["keep-a", "keep-b"]], _sch)))
            try:
                _jv = dump.parse_canonical(_java_dump(_cls, json.dumps(_meta), _sch))
            except Exception as _e:                      # 컴파일·실행 실패도 FAIL 로 기록(조용한 통과 금지)
                _jv = ["JAVA ERROR: %s" % str(_e)[:300]]
            check("REQ-302a: %s parity (%s)" % (_cls, _ff[11:15]), _jv, _py)
            # 주의: 이 루프가 끝난 뒤의 _jv·_py 는 마지막(2037) 변형이다.
            check("REQ-302a2: %s 키 집합" % _cls, sorted({o["key"] for o in _jv if isinstance(o, dict)}), sorted({o["key"] for o in _py}))
        check("REQ-302b: %s keep0·keep2 변형" % _cls, sorted({o.get("variant") for o in _py if "variant" in o}), ["keep0", "keep2"])
        try:
            _j37 = dump.parse_canonical(_java_dump(_cls, json.dumps(dict(_a.meta({}), far_future="TIMESTAMP '2037-12-31 00:00:00'"))))
        except Exception as _e:
            _j37 = [{"key": "JAVA ERROR", "sql": str(_e)[:300]}]
        check("REQ-302c: %s far_future 2037 사용%s" % (_cls, (" — " + _j37[0]["sql"]) if _j37 and _j37[0].get("key") == "JAVA ERROR" else ""),
              any("2037-12-31" in o.get("sql", "") for o in _j37 if o.get("key") == "park"), True)
        # 주의: _jv·_py 는 위 루프의 마지막(2037) 변형이다 — capabilities 는 far_future 와 무관해 변형 간 차이가 없다.
        check("REQ-302d: %s capabilities parity" % _cls, [o for o in _jv if isinstance(o, dict) and o["key"].startswith("capabilities:")],
              [o for o in _py if o["key"].startswith("capabilities:")])
    _meta_p = dict(_ds.meta({}), column_flags={"priority_not_null": True})
    try:
        _jp = dump.parse_canonical(_java_dump("DbScheduler16Adapter", json.dumps(_meta_p)))
    except Exception as _e:
        _jp = ["JAVA ERROR: %s" % str(_e)[:300]]
    check("REQ-302a: priority 변형 parity", _jp, dump.parse_canonical("\n".join(dump.canonical_lines(_ds, _meta_p, [[], ["keep-a", "keep-b"]], []))))
    for _a, _cls in ((_jr, "JobRunr9Adapter"), (_ds, "DbScheduler16Adapter")):             # 바이트 단위 동일(정규 덤프 원문)
        _sch = ["FIXED_DELAY|10s", "DAILY|04:00"] if _cls == "DbScheduler16Adapter" else ["PT30S", "0 3 * * MON"]
        try:
            _raw_java = _java_dump(_cls, json.dumps(_a.meta({})), _sch)
        except Exception as _e:
            _raw_java = "JAVA ERROR: %s" % str(_e)[:300]
        check("REQ-302a: %s 덤프 원문 바이트 동일" % _cls, _raw_java.encode("utf-8"),
              ("\n".join(dump.canonical_lines(_a, _a.meta({}), [[], ["keep-a", "keep-b"]], _sch)) + "\n").encode("utf-8"))
    # 비ASCII 테이블 식별자는 거부, 스키마 한정 이름·키 값 이스케이프는 parity
    _meta_q = dict(_jr.meta({}), tables=dict(_jr.meta({})["tables"], jobs="ops.jobrunr_jobs"))
    try:
        _jq = dump.parse_canonical(_java_dump("JobRunr9Adapter", json.dumps(_meta_q)))
    except Exception as _e:
        _jq = ["JAVA ERROR: %s" % str(_e)[:300]]
    check("REQ-302a: 스키마 한정 테이블 parity", _jq, dump.parse_canonical("\n".join(dump.canonical_lines(_jr, _meta_q, [[], ["keep-a", "keep-b"]], []))))
    _bad = dict(_jr.meta({}), tables=dict(_jr.meta({})["tables"], jobs="x'; DROP TABLE y"))
    try:
        _java_dump("JobRunr9Adapter", json.dumps(_bad)); _rej = False
    except subprocess.CalledProcessError as _e:
        _rej = "IllegalArgumentException" in (_e.stderr or "")
    check("REQ-302e: 잘못된 식별자는 IllegalArgumentException", _rej, True)
    _nl = dict(_jr.meta({}), tables=dict(_jr.meta({})["tables"], jobs="jobrunr_jobs\n"))
    try:
        _java_dump("JobRunr9Adapter", json.dumps(_nl)); _rej_nl = False
    except subprocess.CalledProcessError as _e:
        _rej_nl = "IllegalArgumentException" in (_e.stderr or "")
    try:
        _jr.sql_templates(_nl, []); _py_nl = False
    except ValueError:
        _py_nl = True
    check("REQ-302e: 후행 개행 식별자 — Java·Python 모두 거부", (_rej_nl, _py_nl), (True, True))
    # 최종 리뷰 #5: 테이블 밖 meta 리터럴(far_*·states·instance_recurring)도 SQL 에 들어가기 전에 양쪽이 같은 규칙으로 거부
    for _lbl, _a, _cls, _bm in _BAD_META_CASES:
        try:
            _java_dump(_cls, json.dumps(_bm)); _jrej = False
        except subprocess.CalledProcessError as _e:
            _jrej = "IllegalArgumentException" in (_e.stderr or "")
        check("parity(#5): %s — Java·Python 모두 거부" % _lbl, (_jrej, _py_rejects(_a, _bm)), (True, True))
    _ok_meta = dict(_ds.meta({}), far_future="TIMESTAMP '2037-12-31 00:00:00'")
    try:
        _jok = dump.parse_canonical(_java_dump("DbScheduler16Adapter", json.dumps(_ok_meta)))
    except Exception as _e:
        _jok = ["JAVA ERROR: %s" % str(_e)[:300]]
    check("parity(#5): 정상 리터럴(2037)은 양쪽 통과·같은 덤프", _jok, dump.parse_canonical("\n".join(dump.canonical_lines(_ds, _ok_meta, [[], ["keep-a", "keep-b"]], []))))
    # 행위(interpret·originalScheduledAt·startup·triggerSteps·hints·requiredTables) — DbJobProbe 가 케이스를 평가
    _JR, _DS = "JobRunr9Adapter", "DbScheduler16Adapter"
    _base = {"last_success": None, "last_failure": None, "picked": False, "consecutive_failures": 0}
    _cases = [
        ("jr SUCCEEDED", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "SUCCEEDED", "failed_once": 0}}, "DONE_OK"),
        ("jr FAILED", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "FAILED", "failed_once": 1}}, "DONE_ERR"),
        ("jr SCHEDULED+failed_once=1", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "SCHEDULED", "failed_once": 1}}, "DONE_ERR"),
        ("jr SCHEDULED+failed_once='1'(문자열)", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "SCHEDULED", "failed_once": "1"}}, "DONE_ERR"),
        ("jr SCHEDULED+failed_once=0", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "SCHEDULED", "failed_once": 0}}, "PENDING"),
        ("jr ENQUEUED", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "ENQUEUED", "failed_once": 0}}, "PENDING"),
        ("jr PROCESSING", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "PROCESSING", "failed_once": 0}}, "PENDING"),
        ("jr DELETED", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"state": "DELETED", "failed_once": 0}}, "GONE"),
        ("jr 행 없음", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": None}, "GONE"),
        ("jr 대문자 컬럼명", {"adapter": _JR, "op": "interpret", "kind": "jobrunr.recurring", "row": {"STATE": "SUCCEEDED"}}, "DONE_OK"),
        ("jr originalScheduledAt 문자열(UTC)", {"adapter": _JR, "op": "originalScheduledAt", "row": {"scheduledAt": "2026-01-02 03:04:05"}}, "2026-01-02T03:04:05Z"),
        ("jr originalScheduledAt 소문자 컬럼·Timestamp", {"adapter": _JR, "op": "originalScheduledAt", "row": {"scheduledat": {"$ts": 0}}}, "1970-01-01T00:00:00Z"),
        ("jr originalScheduledAt 없음", {"adapter": _JR, "op": "originalScheduledAt", "row": {"id": "x"}}, None),
        ("ds originalScheduledAt 항상 empty", {"adapter": _DS, "op": "originalScheduledAt", "row": {"scheduledAt": "2026-01-02 03:04:05"}}, None),
        ("ds onetime 행 없음 = DONE_OK", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.onetime", "row": None, "baseline": None}, "DONE_OK"),
        ("ds onetime 미선점 실패 0 = PENDING", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.onetime", "row": {"picked": "f", "consecutive_failures": 0}}, "PENDING"),
        ("ds onetime 실패>0 = DONE_ERR", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.onetime", "row": {"picked": "f", "consecutive_failures": 1}}, "DONE_ERR"),
        ("ds onetime 실행 중(t) = PENDING", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.onetime", "row": {"picked": "t", "consecutive_failures": 1}}, "PENDING"),
        ("ds picked 해석 불가 값", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.onetime", "row": {"picked": "maybe", "consecutive_failures": 0}}, "IAE"),
        ("ds recurring 행 없음 = GONE", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": None, "baseline": _base}, "GONE"),
        ("ds recurring 실행 중 = PENDING", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked=True, last_success="x"), "baseline": _base}, "PENDING"),
        ("ds recurring last_success 변화 = DONE_OK", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked=0, last_success="2026-01-01 00:00:00"), "baseline": _base}, "DONE_OK"),
        ("ds recurring last_failure 변화 = DONE_ERR", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked="false", last_failure="2026-01-01 00:00:00"), "baseline": _base}, "DONE_ERR"),
        ("ds recurring 변화 없음 = PENDING", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked=0), "baseline": _base}, "PENDING"),
        ("ds recurring 동일 값 = PENDING", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked="f", last_success="S"), "baseline": dict(_base, last_success="S")}, "PENDING"),
        ("ds recurring Boolean/숫자 picked", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked=False, last_success="S"), "baseline": _base}, "DONE_OK"),
        ("ds recurring NULL 기준선 + last_success 설정 = DONE_OK", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked=False, last_success="S"), "baseline": None}, "DONE_OK"),
        ("ds recurring NULL 기준선 + last_failure 설정 = DONE_ERR", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked=False, last_failure="F"), "baseline": None}, "DONE_ERR"),
        ("ds recurring NULL 기준선 + 변화 없음 = PENDING", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": dict(_base, picked=False), "baseline": None}, "PENDING"),
        ("ds recurring 행 삭제(NULL 기준선) = GONE", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.recurring", "row": None, "baseline": None}, "GONE"),
        ("ds onetime 행 없음(baseline 이 있어도) = DONE_OK", {"adapter": _DS, "op": "interpret", "kind": "dbscheduler.onetime", "row": None, "baseline": _base}, "DONE_OK"),
        ("ds interpret 미지원 kind", {"adapter": _DS, "op": "interpret", "kind": "jobrunr.recurring", "row": None}, "IAE"),
        ("jr interpret 미지원 kind", {"adapter": _JR, "op": "interpret", "kind": "dbscheduler.onetime", "row": {"state": "SUCCEEDED"}}, "IAE"),
        ("jr hints", {"adapter": _JR, "op": "hints"}, {"lib_label": "JobRunr", "row_state": "SCHEDULED", "server_flag": "jobrunr.background-job-server.enabled",
                                                     "activity_name_column": "recurringJobId"}),
        ("ds hints", {"adapter": _DS, "op": "hints"}, {"lib_label": "db-scheduler", "row_state": "picked=0", "server_flag": "db-scheduler.enabled",
                                                     "stuck_column": dbscheduler_v16.DbSchedulerV16.stuck_column, "stuck_state": "picked=1", "inject_runner": dbscheduler_v16.DbSchedulerV16.inject_runner}),   # Task 9: REQ-402·I-2
        ("jr requiredTables", {"adapter": _JR, "op": "requiredTables", "meta": _jr.meta({})}, _jr.required_tables(_jr.meta({}))),
        ("ds requiredTables", {"adapter": _DS, "op": "requiredTables", "meta": _ds.meta({})}, _ds.required_tables(_ds.meta({}))),
        ("jr 미지원 kind", {"adapter": _JR, "op": "capabilities", "kind": "dbscheduler.recurring"}, "IAE"),
        ("ds 미지원 kind", {"adapter": _DS, "op": "capabilities", "kind": "jobrunr.recurring"}, "IAE"),
    ]
    for _raw in ("FIXED_DELAY|10s", "DAILY|04:00", "-", "Schedules.fixedDelay(Duration.ofSeconds(30))", "Schedules.fixedDelay(Duration.ofMillis(1))",
                 'Schedules.parseSchedule("FIXED_DELAY|5s")', "  FIXED_DELAY|10s ", "garbage"):
        _cases.append(("ds startup " + _raw, {"adapter": _DS, "op": "startup", "schedule": _raw}, _ds.startup_fires_immediately(_ds.parse_schedule(_raw))))
        for _k in _ds.trigger_kinds:
            _cases.append(("ds triggerSteps %s %s" % (_k, _raw), {"adapter": _DS, "op": "triggerSteps", "kind": _k, "schedule": _raw},
                           _ds.trigger_steps(_k, _ds.parse_schedule(_raw))))
    for _raw in ("PT30S", "0 3 * * MON"):
        _cases.append(("jr startup " + _raw, {"adapter": _JR, "op": "startup", "schedule": _raw}, _jr.startup_fires_immediately(_jr.parse_schedule(_raw))))
        _cases.append(("jr triggerSteps " + _raw, {"adapter": _JR, "op": "triggerSteps", "kind": "jobrunr.recurring", "schedule": _raw},
                       _jr.trigger_steps("jobrunr.recurring", _jr.parse_schedule(_raw))))
    with _tf.TemporaryDirectory() as _d:
        try:
            _out = _java_build(_d)
            _cj = Path(_d) / "cases.json"; _cj.write_text(json.dumps({"cases": [c[1] for c in _cases]}), encoding="utf-8")
            _r = subprocess.run([JAVA, "-cp", str(_out), "p.DbJobProbe", str(_cj)], capture_output=True, text=True, encoding="utf-8")
            _got = [json.loads(l) for l in _r.stdout.splitlines()] if _r.returncode == 0 else ["PROBE ERROR: " + _r.stderr[:300]]
        except Exception as _e:
            _got = ["PROBE BUILD ERROR: " + str(_e)[:300]]
    check("REQ-302f: 프로브 케이스 수", len(_got), len(_cases))
    for _c, _g in zip(_cases, _got):
        check("REQ-302f: " + _c[0], _g, _c[2])
    # 같은 interpret 표를 Python completion_state 에도 돌린다(최종 리뷰 #2 — Java·spec 과 같은 완료 계약)
    for _c in _cases:
        if _c[1]["op"] == "interpret":
            check("REQ-302f(Python): " + _c[0], _py_interpret(_c[1]), _c[2])
else:
    skip("REQ-302a~d", "JDK 17 없음 — 완료 판정 실행에서는 SKIP 금지(REQ-395)")

# 최종 리뷰 #2: Python completion_state 는 spec §2.1·Java interpret 와 같다 (JDK 없이도 도는 핵심 3건)
check("parity: ds onetime 행 없음 = DONE_OK", _py_interpret({"adapter": "DbScheduler16Adapter", "kind": "dbscheduler.onetime", "row": None}), "DONE_OK")
check("parity: ds recurring success·failure 둘 다 변화 → 성공 먼저",
      _py_interpret({"adapter": "DbScheduler16Adapter", "kind": "dbscheduler.recurring", "row": {"picked": "0", "last_success": "S", "last_failure": "F"},
                     "baseline": {"picked": "0", "last_success": None, "last_failure": None}}), "DONE_OK")
check("parity: ds picked 해석 불가 → fail-closed(ValueError)",
      _py_interpret({"adapter": "DbScheduler16Adapter", "kind": "dbscheduler.recurring", "row": {"picked": "maybe"}, "baseline": None}), "IAE")
check("parity: ds consecutive_failures 해석 불가 → fail-closed(ValueError)",
      _py_interpret({"adapter": "DbScheduler16Adapter", "kind": "dbscheduler.onetime", "row": {"picked": "0", "consecutive_failures": "x"}}), "IAE")
check("parity: ds 미지원 kind 는 행 없음보다 먼저 거부", _py_interpret({"adapter": "DbScheduler16Adapter", "kind": "jobrunr.recurring", "row": None}), "IAE")
check("parity: ds NULL 셀(MySQL 'NULL')은 null 로 본다", _ds.completion_state("dbscheduler.recurring", ["0", "NULL", "NULL", "0"], None), "PENDING")

# Task 7 재현: 람다 화살표 `->` 의 '>' 는 괄호 닫힘이 아니다 — 람다 본문 안 호출의 쉼표에서 인자를 자르면 안 된다
from common_lib.dbjob_adapters import base as _dbase  # noqa: E402
_la = '(inst, ctx) -> jdbc.update("INSERT INTO T (a) VALUES (?)", inst.getData())'
check("split_args: 람다 인자 하나(-> 뒤 쉼표 무시)", _dbase.split_args(_la, _dbase.mask_java(_la)), [_la])
check("split_args: 제네릭 쉼표는 그대로 무시", _dbase.split_args("Map<String, Integer> m, x", _dbase.mask_java("Map<String, Integer> m, x")),
      ["Map<String, Integer> m", "x"])
check("lambda_start: 본문 전체", _dbase.lambda_start(_la)["body"], 'jdbc.update("INSERT INTO T (a) VALUES (?)", inst.getData())')



_FX_PLAIN = _REPO / "tests" / "spring-batch-plain"
_FX_RES = _REPO / "tests" / "springboot-resident"
_FX_STATIC = _REPO / "tests" / "forms-static"


def _tmp_app(files: dict) -> Path:
    """{상대경로: 내용} → 임시 프로젝트 루트. pom.xml 이 없으면 빈 pom 을 둔다."""
    root = Path(_tf.mkdtemp(prefix="cl-forms-"))
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(body, encoding="utf-8")
    if not (root / "pom.xml").exists():
        (root / "pom.xml").write_text("<project></project>", encoding="utf-8")
    return root


# ─── 4a 런타임 어댑터 (REQ-501, REQ-526, REQ-581) ───
import time as _time  # noqa: E402
import zipfile as _zip  # noqa: E402
from common_lib.runtime_adapters import registry as _rreg, lint as _rlint  # noqa: E402
from common_lib.runtime_adapters.base import (scan_project as _scan, resolve_nonboot_classpath as _resolve_cp, AmbiguousMain as _Amb,  # noqa: E402
                                               ClasspathError as _CpErr, RuntimeAdapter as _RA, Evidence as _Ev, Classpath as _Cp)
from common_lib.startup_probe import find_app_jar as _find_jar  # noqa: E402
from common_lib.coverage_tools import package_command as _pkg_cmd  # noqa: E402


def _rt(path):
    return _rreg.classify(_scan(path))


check("REQ-501a: springboot-batch → boot (boot3)", (_rt(_REPO / "tests/springboot-batch")["runtime"], _rt(_REPO / "tests/springboot-batch")["adapter"]), ("boot", "boot3"))
check("REQ-501a: springboot-resident → boot", _rt(_FX_RES)["runtime"], "boot")
check("REQ-501b: spring-batch-plain → spring (spring6)", (_rt(_FX_PLAIN)["runtime"], _rt(_FX_PLAIN)["adapter"]), ("spring", "spring6"))
check("REQ-501c: plain-java → plain", _rt(_FX_STATIC / "plain-java")["runtime"], "plain")
_conf = _rt(_FX_STATIC / "runtime-conflict")
check("REQ-501d: 서로 다른 런타임의 main 동점 → runtime_unknown:", (_conf["runtime"], (_conf["reason"] or "").startswith("runtime_unknown:"),
      sorted(c["adapter"] for c in _conf["candidates"])), (None, True, ["boot3", "spring6"]))
# F9 판정(정오표 E-19): Boot 기동 main 이 하나라도 있으면 boot — 보조 비 Boot main 은 runtime_evidence.reasons 의 경고로만 남긴다
_BOOT_POM = ("<project><parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent>"
             "<build><plugins><plugin><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>")
_BOOT_MAIN = ("package a;\nimport org.springframework.boot.SpringApplication;\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
              "@SpringBootApplication\npublic class App { public static void main(String[] args) { SpringApplication.run(App.class, args); } }\n")
_bootaux = _tmp_app({"pom.xml": _BOOT_POM, "src/main/java/a/App.java": _BOOT_MAIN,
                     "src/main/java/a/Tool.java": "package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
                                                  "public class Tool { public static void main(String[] args) { new AnnotationConfigApplicationContext(App.class).close(); } }\n"})
_ba = _rt(_bootaux)
check("REQ-501d(F9): Boot main + 보조 비 Boot main → boot(boot3), 보조 main 은 경고 근거로 기록 (동점 runtime_unknown 아님)",
      (_ba["runtime"], _ba["adapter"], _ba["reason"], any(r.startswith("warning:") and "a.Tool" in r for r in _ba["reasons"])), ("boot", "boot3", None, True))
_branch = _tmp_app({"pom.xml": _BOOT_POM, "src/main/java/a/App.java":
                    "package a;\nimport org.springframework.boot.SpringApplication;\nimport org.springframework.context.support.ClassPathXmlApplicationContext;\n"
                    "public class App { public static void main(String[] args) { if (args.length > 0) { new ClassPathXmlApplicationContext(\"ctx.xml\"); } "
                    "else { SpringApplication.run(App.class, args); } } }\n"})
check("REQ-501d(F9): 한 main 이 Boot 와 비 Boot 컨텍스트로 분기 → 여전히 runtime_unknown: (진짜 충돌)",
      (_rt(_branch)["runtime"], (_rt(_branch)["reason"] or "").startswith("runtime_unknown:")), (None, True))
_bootdep = _tmp_app({
    "pom.xml": "<project><parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent>"
               "<build><plugins><plugin><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build></project>",
    "src/main/java/a/M.java": "package a;\nimport org.springframework.context.support.ClassPathXmlApplicationContext;\n"
                              "public class M { public static void main(String[] args) { new ClassPathXmlApplicationContext(\"x.xml\"); } }\n"})
check("REQ-501d: Boot 의존성이 있어도 main 이 ClassPathXmlApplicationContext → spring + 근거 기록",
      (_rt(_bootdep)["runtime"], any("ClassPathXmlApplicationContext" in r for r in _rt(_bootdep)["reasons"])), ("spring", True))
_bootnew = _tmp_app({
    "pom.xml": "<project><parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent>"
               "<dependencies><dependency><groupId>org.springframework.batch</groupId><artifactId>spring-batch-core</artifactId></dependency></dependencies></project>",
    "src/main/java/a/App.java": "package a;\nimport org.springframework.boot.SpringApplication;\nimport org.springframework.boot.autoconfigure.SpringBootApplication;\n"
                                "import org.springframework.context.annotation.ImportResource;\n@SpringBootApplication\n@ImportResource(\"classpath:jobs/j.xml\")\n"
                                "public class App { public static void main(String[] args) { SpringApplication app = new SpringApplication(App.class); "
                                "app.setBannerMode(Banner.Mode.OFF); app.run(args); } }\n",
    "src/main/resources/jobs/j.xml": "<beans><batch:job id=\"j\"><batch:step id=\"s\"/></batch:job></beans>\n"})
check("REQ-501a: new SpringApplication(..).run(args) 관용구 + @ImportResource XML Job + spring-batch-core → boot3 (리뷰 #2)",
      (lambda r: (r["runtime"], r["adapter"], r["score"]))(_rt(_bootnew)), ("boot", "boot3", 10))
_m_src = ("package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
          "public class %s { public static void main(String[] args) { AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext(Cfg.class); "
          "ctx.getBean(args[0], Job.class); } }\n")
_amb = _tmp_app({"src/main/java/a/Cfg.java": "package a;\n@Configuration\npublic class Cfg { @Bean(name = \"j\") public Job j(JobRepository r) { return new JobBuilder(\"j\", r).build(); } }\n",
                 "src/main/java/a/M1.java": _m_src % "M1", "src/main/java/a/M2.java": _m_src % "M2"})
_sp6 = _rreg.by_id("spring6")()
try:
    _sp6.entry_main(_scan(_amb), {"name": "j", "job_arg": "j", "config_class": "a.Cfg"})
    _amb_r = None
except _Amb as _exc:
    _amb_r = _exc.candidates
check("REQ-501d: 한 Job 을 실행하는 main 2개 → AmbiguousMain(후보)", _amb_r, ["a.M1", "a.M2"])
check("REQ-510a: entry_main — JavaConfig getBean(args[0])", _sp6.entry_main(_scan(_FX_PLAIN), {"name": "settle", "job_arg": "settle", "config_class": "com.example.plain.config.SettleJobConfig"}).to_json(),
      {"main": "com.example.plain.SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"})
check("REQ-510a: entry_main — 리터럴 getBean", _sp6.entry_main(_scan(_FX_PLAIN), {"name": "legacyExport", "job_arg": "legacyExport", "config_class": "com.example.plain.config.LegacyJobConfig"}).to_json(),
      {"main": "com.example.plain.LegacyMain", "style": "annotation_context", "args_format": "k=v...", "job_arg": "legacyExport"})
check("REQ-510b: entry_main — XML → CommandLineJobRunner", _sp6.entry_main(_scan(_FX_PLAIN), {"name": "archiveJob", "job_arg": "archiveJob", "xml": "jobs/archive-job.xml"}).to_json(),
      {"main": "org.springframework.batch.core.launch.support.CommandLineJobRunner", "style": "command_line_job_runner", "args_format": "<xml> <jobId> k=v...",
       "job_arg": "archiveJob", "xml": "jobs/archive-job.xml"})
check("REQ-510b: job_launch_args(XML)", _sp6.job_launch_args({"launch": {"runtime_main": {"main": "C", "style": "command_line_job_runner", "args_format": "<xml> <jobId> k=v...", "job_arg": "archiveJob", "xml": "jobs/a.xml"}}}),
      ["C", "jobs/a.xml", "archiveJob"])
check("REQ-510a: job_launch_args(args[0]·리터럴)", ([_sp6.job_launch_args({"launch": {"runtime_main": {"main": "S", "style": "annotation_context", "args_format": f, "job_arg": "settle"}}})
                                                 for f in ("<jobName> k=v...", "k=v...")]), [["S", "settle"], ["S"]])


class _FakeRt(_RA):
    id, runtime = "fake_rt", "fake"

    def matches(self, project):
        return _Ev(99, ("marker",)) if (project.root / "FAKE_RUNTIME").exists() else None

    def package_command(self, build):
        return ["true"]

    def classpath_strategy(self, project, jar, **kw):
        return _Cp("fake", None, None, "/x", {})

    def compose_entrypoint(self, cp):
        return ["fake"]

    def override_via(self, source):
        return "fake_via"

    def readiness_kinds(self):
        return ("log_marker",)


_fk = _tmp_app({"FAKE_RUNTIME": "", "src/main/java/a/M.java": "package a;\npublic class M { public static void main(String[] a) {} }\n"})
_rreg.register(_FakeRt)
try:
    _fk_r = _rt(_fk)
finally:
    _rreg.unregister("fake_rt")
check("REQ-581b: 가짜 런타임 어댑터 등록만으로 선택 (판정 코드 수정 없음)", (_fk_r["runtime"], _fk_r["adapter"], _rreg.by_id("fake_rt")), ("fake", "fake_rt", None))
for _cls in _rreg.ADAPTERS:
    _a = _cls()
    check("REQ-581b: 계약 %s" % _a.id, (bool(_a.id), _a.runtime in ("boot", "spring", "plain"), isinstance(_a.package_command("maven"), list),
                                     isinstance(_a.readiness_kinds(), tuple) and len(_a.readiness_kinds()) > 0), (True, True, True, True))
check("REQ-526a: 비 Boot 엔트리포인트 = java -cp /bbtg-overlay:<classpath> (main 없음)",
      _sp6.compose_entrypoint(_Cp("copy_dependencies", None, "target/bbtg-lib", "/app/app.jar:/app/lib/*")), ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"])
check("REQ-526c: Boot 엔트리포인트 불변", _rreg.by_id("boot3")().compose_entrypoint(None), ["java", "-jar", "/app/app.jar"])
check("REQ-521b: Boot via = cli_arg, 비 Boot via 표", (_rreg.by_id("boot3")().override_via({"kind": "boot_property"}),
      [_sp6.override_via({"kind": k}) for k in ("property_source", "placeholder", "sysprop", "classpath_file", "fs_file")]),
      ("cli_arg", ["jvm_sysprop", "jvm_sysprop", "jvm_sysprop", "overlay_file", None]))


def _jar(path, main=None, handlers=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with _zip.ZipFile(path, "w") as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\n" + ("Main-Class: %s\n" % main if main else ""))
        if handlers:
            z.writestr("META-INF/spring.handlers", handlers)
            z.writestr("META-INF/spring.schemas", handlers.replace("=", "/spring-batch.xsd="))
    return path


_cp_calls = []


def _cp_runner(rc_jdeps=0, out_jdeps="", rc_mvn=0):
    def run(cmd, cwd, timeout=900):
        _cp_calls.append(list(cmd))
        if str(cmd[0]).endswith("jdeps"):
            return rc_jdeps, out_jdeps
        return rc_mvn, ("[ERROR] BUILD FAILURE\n" if rc_mvn else "")
    return run


_plainp = _scan(_FX_PLAIN)
_HANDLERS = "http\\://www.springframework.org/schema/batch=org.example.Handler\n"
_j1 = _jar(Path(_tf.mkdtemp()) / "target" / "plain-batch-1.0.0-SNAPSHOT.jar", None, _HANDLERS)
_c1 = _resolve_cp(_plainp, _j1, runner=_cp_runner(), jdeps="jdeps")
check("REQ-526a: Main-Class 없는 일반 jar → copy_dependencies + mvn dependency:copy-dependencies",
      (_c1.strategy, _c1.runtime_path, _c1.lib_dir, _cp_calls[-1]),
      ("copy_dependencies", "/app/app.jar:/app/lib/*", "target/bbtg-lib", ["mvn", "-q", "dependency:copy-dependencies", "-DincludeScope=runtime", "-DoutputDirectory=target/bbtg-lib"]))
check("REQ-526a: Main-Class 결여만으로 폴백(나머지 세 조건은 충족 — 리뷰 #1)",
      (_c1.checks["packager"], _c1.checks["main_class"], _c1.checks["xml_namespaces"], _c1.checks["jdeps"]), ("shade", None, True, "ok"))
_nopk = _tmp_app({"src/main/java/a/M.java": "package a;\npublic class M { public static void main(String[] a) {} }\n"})
_nopk_c = _resolve_cp(_scan(_nopk), _jar(_nopk / "target" / "x-1.0.jar", "a.M", _HANDLERS), runner=_cp_runner(), jdeps="jdeps")
check("REQ-526a: shade·assembly 없는 빌드 → Main-Class·jdeps ok 여도 copy_dependencies (리뷰 #1)",
      (_nopk_c.strategy, _nopk_c.checks["packager"], _nopk_c.checks["main_class"], _nopk_c.checks["jdeps"]), ("copy_dependencies", None, "a.M", "ok"))
_j2 = _jar(Path(_tf.mkdtemp()) / "target" / "plain-batch-1.0.0-SNAPSHOT.jar", "com.example.plain.SettleMain", _HANDLERS)
_c2 = _resolve_cp(_plainp, _j2, runner=_cp_runner(), jdeps="jdeps")
check("REQ-526a: shade + Main-Class + batch 네임스페이스 + jdeps ok → runnable_jar", (_c2.strategy, _c2.runtime_path, _c2.checks["jdeps"]), ("runnable_jar", "/app/app.jar", "ok"))
check("REQ-526a: jdeps 는 앱 패키지만 검사(-include) — Spring 선택 의존성의 not found 를 피한다",
      next(c for c in _cp_calls if c[0] == "jdeps")[:6], ["jdeps", "--multi-release", "17", "-summary", "-include", "com\\.example\\.plain\\..*"])
_j3 = _jar(Path(_tf.mkdtemp()) / "target" / "plain-batch-1.0.0-SNAPSHOT.jar", "com.example.plain.SettleMain", "http\\://www.springframework.org/schema/context=x\n")
check("REQ-526a: XML Job 이 있는데 jar 에 batch 네임스페이스 없음 → 폴백", (lambda c: (c.strategy, c.checks["xml_namespaces"]))(_resolve_cp(_plainp, _j3, runner=_cp_runner(), jdeps="jdeps")),
      ("copy_dependencies", False))
check("REQ-526a: jdeps 출력에 not found → 폴백", _resolve_cp(_plainp, _j2, runner=_cp_runner(out_jdeps="plain.jar -> not found"), jdeps="jdeps").strategy, "copy_dependencies")
check("REQ-526a: jdeps 없음(JRE) → 폴백", _resolve_cp(_plainp, _j2, runner=_cp_runner(), jdeps=None).checks["jdeps"], "unavailable")
_j4 = _jar(Path(_tf.mkdtemp()) / "target" / "original-plain-batch-1.0.0-SNAPSHOT.jar", "com.example.plain.SettleMain", _HANDLERS)
check("REQ-526a: original-*.jar 는 실행 jar 가 아니다", _resolve_cp(_plainp, _j4, runner=_cp_runner(), jdeps="jdeps").strategy, "copy_dependencies")
try:
    _resolve_cp(_plainp, _j1, runner=_cp_runner(rc_mvn=1), jdeps="jdeps")
    _cp_err = None
except _CpErr as _exc:
    _cp_err = str(_exc)
check("REQ-526a: copy-dependencies 실패 → ClasspathError(출력 꼬리)", _cp_err, "[ERROR] BUILD FAILURE")
check("REQ-526a: 프로브 폴백 강제 → runtime_fallback", _resolve_cp(_plainp, _j2, runner=_cp_runner(), jdeps="jdeps", force="copy_dependencies").checks.get("runtime_fallback"), True)
_st = _resolve_cp(_plainp, None, resolve=False)
check("REQ-526a: 빌드 전 정적 예측 = copy_dependencies, resolved=false", (_st.strategy, _st.checks["resolved"], _st.checks["packager"]), ("copy_dependencies", False, "shade"))
check("REQ-526a: shade 가 <profiles> 안에만 있으면 packager_profile 기록 (리뷰 #3)", _st.checks.get("packager_profile"), "shaded")
_shd = _tmp_app({"pom.xml": "<project><build><plugins><plugin><artifactId>maven-shade-plugin</artifactId></plugin></plugins></build>"
                            "<profiles><profile><id>other</id></profile></profiles></project>",
                 "src/main/java/a/M.java": "package a;\npublic class M { public static void main(String[] a) {} }\n"})
_shd_c = _resolve_cp(_scan(_shd), _jar(_shd / "target" / "x-1.0.jar", "a.M"), runner=_cp_runner(), jdeps="jdeps")
check("REQ-526a: 기본 빌드의 shade → packager_profile 없음, runnable_jar 판정 불변 (리뷰 #3)",
      (_shd_c.strategy, _shd_c.checks["packager"], "packager_profile" in _shd_c.checks), ("runnable_jar", "shade", False))
_asm = _tmp_app({"pom.xml": "<project><profiles><profile><id>fat</id><build><plugins><plugin><artifactId>maven-assembly-plugin</artifactId>"
                            "<configuration><descriptorRefs><descriptorRef>jar-with-dependencies</descriptorRef></descriptorRefs></configuration>"
                            "</plugin></plugins></build></profile></profiles></project>"})
check("REQ-526a: assembly 가 프로파일 안 → packager=assembly, packager_profile=fat (리뷰 #3)",
      (lambda c: (c["packager"], c.get("packager_profile")))(_resolve_cp(_scan(_asm), None, resolve=False).checks), ("assembly", "fat"))


def _raising_runner(exc):
    def run(cmd, cwd, timeout=900):
        _cp_calls.append(list(cmd))
        if str(cmd[0]).endswith("jdeps"):
            raise exc
        return 0, ""
    return run


check("REQ-526a: jdeps TimeoutExpired/OSError → jdeps=error + 폴백 (리뷰 #4)",
      [(lambda c: (c.strategy, c.checks["jdeps"]))(_resolve_cp(_plainp, _j2, runner=_raising_runner(e), jdeps="jdeps"))
       for e in (subprocess.TimeoutExpired(["jdeps"], 300), OSError("broken jdeps"))],
      [("copy_dependencies", "error"), ("copy_dependencies", "error")])
_bp = _tmp_app({"src/main/java/com/x/app/Main.java": "package com.x.app;\npublic class Main { public static void main(String[] a) {} }\n",
                "src/main/java/com/x/batch/SettleJob.java": "package com.x.batch;\npublic class SettleJob {}\n"})
del _cp_calls[:]
_resolve_cp(_scan(_bp), _jar(_bp / "target" / "x-1.0.jar", "com.x.app.Main"), runner=_cp_runner(), jdeps="jdeps")
check("REQ-526a: jdeps -include 는 main 이 아니라 전체 클래스의 공통 패키지 (리뷰 #5)",
      next(c for c in _cp_calls if c[0] == "jdeps")[4:6], ["-include", "com\\.x\\..*"])
_aj = Path(_tf.mkdtemp())
_jar(_aj / "target" / "x-1.0.jar")
_time.sleep(0.05)
_jar(_aj / "target" / "original-x-1.0.jar")
check("REQ-526a: find_app_jar 는 더 최근이어도 original-*.jar 를 고르지 않는다", _find_jar(_aj).name, "x-1.0.jar")
check("REQ-526c: package_command 기본(boot) 불변", (_pkg_cmd("maven"), _pkg_cmd("gradle")), (["mvn", "-q", "-DskipTests", "package"], ["./gradlew", "-q", "bootJar"]))
check("REQ-526a: package_command(runtime=spring) = 어댑터 명령", (_pkg_cmd("maven", "spring"), _pkg_cmd("gradle", "spring")), (["mvn", "-q", "-DskipTests", "package"], ["./gradlew", "-q", "jar"]))
_lr = Path(_tf.mkdtemp())
(_lr / "skills/common_lib").mkdir(parents=True)
(_lr / "skills/common_lib/forms.py").write_text("X = 'BOOT-INF/classes'\n# BOOT-INF in comment\nimport jakarta.x\n", encoding="utf-8")
(_lr / "skills/generate-batch-tests").mkdir(parents=True)
(_lr / "skills/generate-batch-tests/SKILL.md").write_text("BOOT-INF outside\n<!-- forms:begin -->\nuse PropertiesLauncher\n```text\nBOOT-INF example\n```\n<!-- forms:end -->\n", encoding="utf-8")
check("REQ-581a: 런타임 lint — 코드의 Boot 리터럴·jakarta. 접두 검출, 주석·표식 밖·text 펜스는 무시",
      sorted((h[0].rsplit("/", 1)[-1], h[1], h[2]) for h in _rlint.scan_runtime(_lr)),
      [("SKILL.md", 3, "PropertiesLauncher"), ("forms.py", 1, "BOOT-INF"), ("forms.py", 3, "jakarta.")])
check("REQ-581a: missing_targets — 없는 대상과 표식 없는 SKILL.md 를 보고", ("skills/inspect-batch/detect_plain_batch.py" in _rlint.missing_targets(_lr),
      "skills/generate-scheduled-tests/SKILL.md" in _rlint.missing_targets(_lr), "skills/generate-batch-tests/SKILL.md" in _rlint.missing_targets(_lr)), (True, True, False))


# ─── 4a 형태 레지스트리·설정 출처 (REQ-502~504, 521, 540c, 580b) ───
from common_lib import forms as _forms, config_sources as _cfg  # noqa: E402

check("REQ-503b: 4차 사유 접두 닫힌 집합", _forms.REASON_PREFIXES_FORMS,
      ("runtime_unknown:", "form_unknown:", "config_source_dynamic:", "override_unverified:", "trigger_unavailable:", "jdbc_url_hardcoded:",
       "quartz_sched_ambiguous:", "readiness_unknown:", "build_unsupported:", "dialect_unsupported:", "external_url_hardcoded:",
       "java_level_unknown:", "java_level_unsupported:"))
check("REQ-503: forms.REASON_PREFIXES_FORMS contains java_level_unknown:/java_level_unsupported: and no overlap with dbjob prefixes",
      ({"java_level_unknown:", "java_level_unsupported:"} <= set(_forms.REASON_PREFIXES_FORMS), set(_forms.REASON_PREFIXES_FORMS) & set(_forms.dbjob_prefixes())), (True, set()))
check("REQ-503b: 4차 집합과 3b 집합은 서로소, coexisting_conflict: 는 3b 것",
      (set(_forms.REASON_PREFIXES_FORMS) & set(_forms.dbjob_prefixes()), "coexisting_conflict:" in _forms.dbjob_prefixes()), (set(), True))


def _raises(fn, *a):
    try:
        fn(*a)
        return False
    except ValueError:
        return True


check("REQ-503b: 표에 없는 접두 → ValueError, 표에 있으면 통과", (_raises(_forms.check_reason, "made_up: x"), _raises(_forms.check_reason, "trigger_unavailable: x"),
      _raises(_forms.check_reason, "coexisting_conflict: x")), (True, False, False))
_e = {"kind": "batch_job"}
_forms.add_reason(_e, "form_unknown: x")
_forms.add_reason(_e, "form_unknown: x")
check("REQ-503a: add_reason → generation unsupported, 중복 없음", (_e["generation"], _e["generation_reasons"]), ("unsupported", ["form_unknown: x"]))
check("REQ-503a: 범위 사유 문구 정본 — Maven·MySQL/MariaDB 밖만 (#15)",
      (_forms.scope_reasons("maven", "mysql"), [r.split(":")[0] for r in _forms.scope_reasons("sbt", "postgresql")], _forms.SUPPORTED_DIALECTS),   # 4d Task 15: gradle 은 지원 집합 — 가짜 id
      ([], ["build_unsupported", "dialect_unsupported"], ("mysql", "mariadb")))
_BOOT = {"runtime": "boot", "adapter": "boot3", "score": 10, "reasons": ["r"], "reason": None}
_SPR = dict(_BOOT, runtime="spring", adapter="spring6")
_cases = [({"kind": "batch_job"}, _BOOT, ("F1", "terminating")), ({"kind": "runner"}, _BOOT, ("F1r", "terminating")),
          ({"kind": "batch_job"}, _SPR, ("F2", "terminating")), ({"kind": "quartz_job"}, _BOOT, ("F4", "resident")),
          ({"kind": "resident_loop"}, _BOOT, ("F6a", "resident")),
          ({"kind": "scheduled_method", "trigger_kind": "scheduled.externalized"}, _BOOT, ("F6b", "resident")),
          ({"kind": "scheduled_method", "trigger": {"kind": "scheduled.hardcoded"}}, _BOOT, ("F6c", "resident")),
          ({"kind": "message_listener"}, _BOOT, ("ext", "resident")), ({"kind": "db_job"}, _BOOT, ("ext", "resident"))]
check("REQ-502a·REQ-513b: form/lifecycle 매핑 9종", [(lambda d: (d["form"], d["lifecycle"]))(_forms.annotate(dict(e), rt)) for e, rt, _w in _cases],
      [w for _e2, _r2, w in _cases])
_ps = _forms.annotate({"kind": "scheduled_method", "trigger_kind": "scheduled.externalized"}, dict(_BOOT, runtime="plain", adapter="plain_java17"))
check("REQ-502c: 지원 목록 밖(plain 런타임의 @Scheduled) → unknown + form_unknown:", (_ps["form"], _ps["generation_reasons"][0].startswith("form_unknown:")), ("unknown", True))
_unk = _forms.annotate({"kind": "batch_job"}, {"runtime": None, "adapter": None, "score": 10, "reasons": [], "reason": "runtime_unknown: tie between boot3, spring6"})
check("REQ-501d: runtime 미정 → runtime=unknown + runtime_unknown: 만 (form_unknown 중복 없음)", (_unk["runtime"], _unk["form"], _unk["generation_reasons"]),
      ("unknown", "unknown", ["runtime_unknown: tie between boot3, spring6"]))
_ok = _forms.annotate({"kind": "batch_job", "name": "x"}, _BOOT)
check("REQ-594a: 지원 진입점에 generation·family 키를 붙이지 않는다", sorted(k for k in _ok if k not in ("kind", "name")), ["form", "lifecycle", "runtime", "runtime_evidence"])
check("REQ-580b: 레지스트리 12형태(4c F9 포함) + 신호 정본", (sorted(_forms.FORMS), _forms.signal("F2", "launcher_main"), _forms.signal("F6a", "ready_event")),
      (["F1", "F1r", "F2", "F3", "F4", "F5", "F6a", "F6b", "F6c", "F7", "F8", "F9"], "org.springframework.batch.core.launch.support.CommandLineJobRunner", "ApplicationReadyEvent"))
_fr = Path(_tf.mkdtemp())
(_fr / "skills/run-batch-job").mkdir(parents=True)
(_fr / "skills/run-batch-job/cli.py").write_text("X = 'CommandLineJobRunner'\nY = 'ok'  # ApplicationReadyEvent in comment\n", encoding="utf-8")
check("REQ-580b: 형태 lint — 실행기의 형태 리터럴 검출, 주석은 무시", [(h[1], h[2]) for h in _rlint.scan_forms(_fr)], [(1, "CommandLineJobRunner")])
check("REQ-581a·REQ-580b: 실제 저장소 — lint 대상 누락 없음, 런타임·형태 리터럴 0건",
      (_rlint.missing_targets(_REPO), _rlint.scan_runtime(_REPO), _rlint.scan_forms(_REPO)), ([], [], []))
# ─── 4d Task 6: 런타임 어댑터 버전 관문 (REQ-586a·c·d, REQ-581b, REQ-594a) ───
from common_lib.runtime_adapters import versions as _ver  # noqa: E402
from common_lib.runtime_adapters.base import Project as _Project  # noqa: E402
from common_lib import source_layout as _sl6  # noqa: E402
from common_lib.startup_probe import manifest_is_boot_loader as _is_boot_loader  # noqa: E402

# Step 1(구현 전) 캡처 — .superpowers/sdd/2026-11-14-batch-forms-4d/capture-classify.py: fixture -> (runtime, adapter, reason)
_CLASSIFY_BEFORE = {
    'forms-mixed': ('boot', 'boot3', None),
    'forms-static/executor-https-hardcoded': ('plain', 'plain_java17', None),
    'forms-static/executor-lambda-register': ('plain', 'plain_java17', None),
    'forms-static/executor-no-debug': ('plain', 'plain_java17', None),
    'forms-static/executor-no-signal': ('plain', 'plain_java17', None),
    'forms-static/executor-spring-runtime': ('spring', 'spring6', None),
    'forms-static/fs-config': ('spring', 'spring6', None),
    'forms-static/hardcoded-jdbc': ('spring', 'spring6', None),
    'forms-static/job-operator': ('spring', 'spring6', None),
    'forms-static/overlap-loops': ('boot', 'boot3', None),
    'forms-static/plain-java': ('plain', 'plain_java17', None),
    'forms-static/postconstruct-inline': ('boot', 'boot3', None),
    'forms-static/quartz-ambiguous': ('spring', 'spring6', None),
    'forms-static/quartz-clustered': ('spring', 'spring6', None),
    'forms-static/quartz-default-file': ('plain', 'plain_java17', None),
    'forms-static/quartz-dynamic-name': ('spring', 'spring6', None),
    'forms-static/quartz-local-override': ('spring', 'spring6', None),
    'forms-static/quartz-prefix': ('spring', 'spring6', None),
    'forms-static/read-only-loop': ('boot', 'boot3', None),
    'forms-static/ready-ready-unordered': ('boot', 'boot3', None),
    'forms-static/remote-config': ('spring', 'spring6', None),
    'forms-static/runner-inline': ('boot', 'boot3', None),
    'forms-static/runtime-conflict': (None, None, 'runtime_unknown: tie between boot3, spring6'),
    'java-cron-main/cron-expression': ('spring', 'spring6', None),
    'java-cron-main/cron-unsupported': ('plain', 'plain_java17', None),
    'java-cron-main/cron-utils': ('plain', 'plain_java17', None),
    'java-cron-main/cron4j': ('plain', 'plain_java17', None),
    'java-cron-main/hand-rolled': ('plain', 'plain_java17', None),
    'java-cron-main/hand-rolled-config': ('plain', 'plain_java17', None),
    'java-cron-main/one-shot': ('plain', 'plain_java17', None),
    'java-executor': ('plain', 'plain_java17', None),
    'java-quartz': ('plain', 'plain_java17', None),
    'spring-batch-plain': ('spring', 'spring6', None),
    'spring-quartz-plain': ('spring', 'spring6', None),
    'springboot-batch': ('boot', 'boot3', None),
    'springboot-dbjob': ('boot', 'boot3', None),
    'springboot-executor': ('boot', 'boot3', None),
    'springboot-listener': ('boot', 'boot3', None),
    'springboot-resident': ('boot', 'boot3', None),
    'springboot-scheduled': ('boot', 'boot3', None),
}


def _pom6(parent=None, props="", deps="", boot_plugin=True):
    par = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>%s</parent>"
           % (("<version>%s</version>" % parent) if parent else "")) if parent is not None else ""
    plug = "<build><plugins><plugin><artifactId>spring-boot-maven-plugin</artifactId></plugin></plugins></build>" if boot_plugin and parent is not None else ""
    return "<project>%s<properties>%s</properties><dependencies>%s</dependencies>%s</project>" % (par, props, deps, plug)


_BOOT_APP6 = {"src/main/java/a/App.java": _BOOT_MAIN}
_CTX_MAIN6 = {"src/main/java/a/Main.java": "package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
              "public class Main { public static void main(String[] args) { new AnnotationConfigApplicationContext(Main.class).close(); } }\n"}
_b2 = _rt(_tmp_app(dict(_BOOT_APP6, **{"pom.xml": _pom6("2.7.18")})))
_b3 = _rt(_tmp_app(dict(_BOOT_APP6, **{"pom.xml": _pom6("3.2.5")})))
_bu = _rt(_tmp_app(dict(_BOOT_APP6, **{"pom.xml": _pom6("")})))
check("REQ-586d: boot gate — Boot 2.7.18 parent pom → boot2 only (no tie); Boot 3.2.5 → boot3; Boot parent without version → boot3 + warning boot_version_unknown",
      ((_b2["runtime"], _b2["adapter"], _b2["reason"], [c["adapter"] for c in _b2["candidates"]]),
       (_b3["runtime"], _b3["adapter"], [c["adapter"] for c in _b3["candidates"]]),
       (_bu["adapter"], any("boot_version_unknown" in r for r in _bu["reasons"]))),
      (("boot", "boot2", None, ["boot2"]), ("boot", "boot3", ["boot3"]), ("boot3", True)))
_s5 = _rt(_tmp_app(dict(_CTX_MAIN6, **{"pom.xml": _pom6(props="<spring.version>5.3.39</spring.version>", deps="<dependency><artifactId>spring-context</artifactId></dependency>")})))
_s6 = _rt(_tmp_app(dict(_CTX_MAIN6, **{"pom.xml": _pom6(props="<spring.version>6.1.14</spring.version>", deps="<dependency><artifactId>spring-context</artifactId></dependency>")})))
_sx = _rt(_tmp_app(dict(_CTX_MAIN6, **{"pom.xml": _pom6(deps="<dependency><artifactId>spring-context</artifactId></dependency>")})))
check("REQ-586d: spring gate — spring.version 5.3.39 → spring5; 6.1.14 → spring6; context main without version evidence → runtime None + reason \"runtime_unknown: spring version\"",
      ((_s5["runtime"], _s5["adapter"], [c["adapter"] for c in _s5["candidates"]]), (_s6["runtime"], _s6["adapter"], [c["adapter"] for c in _s6["candidates"]]),
       (_sx["runtime"], _sx["adapter"], _sx["reason"])),
      (("spring", "spring5", ["spring5"]), ("spring", "spring6", ["spring6"]), (None, None, "runtime_unknown: spring version")))
_fl_root = _tmp_app(dict(_BOOT_APP6, **{"pom.xml": _pom6("3.2.5")}))
_fl = _rreg.classify(_scan(_fl_root, boot_major=2))
check("REQ-586d: --boot-major 2 (boot_major_flag) overrides evidence → boot2, source user_flag",
      (_fl["adapter"], _ver.boot_major(_pom6("3.2.5"), None, 2), _ver.boot_major(_pom6("3.2.5")), _ver.boot_major("", {"spring-boot-starter-parent": "2.7.18"})),
      ("boot2", (2, "user_flag"), (3, "parent"), (2, "dependencies")))
check("REQ-586d: boot_major sources — parent / bom / gradle_plugin / none",
      (_ver.boot_major("<dependencyManagement><dependency><artifactId>spring-boot-dependencies</artifactId><version>2.7.18</version></dependency></dependencyManagement>"),
       _ver.boot_major("plugins { id 'org.springframework.boot' version '3.2.5' }"), _ver.boot_major("<project/>"), _ver.BOOT_VERSION_UNKNOWN),
      ((2, "bom"), (3, "gradle_plugin"), (None, None), "boot_version_unknown"))
check("REQ-586d: spring_major — dependency / property / bom / jar name / unknown",
      (_ver.spring_major("", {"spring-context": "5.3.39"}), _ver.spring_major("<spring.version>6.1.14</spring.version>"),
       _ver.spring_major("<artifactId>spring-framework-bom</artifactId><version>5.3.39</version>"),
       _ver.spring_major("", None, ("spring-context-5.3.39.jar", "x.jar")), _ver.spring_major("spring-context"), _ver.SPRING_VERSION_REASON),
      (5, 6, 5, 5, None, "runtime_unknown: spring version"))
_b2a, _b3a = _rreg.by_id("boot2")(), _rreg.by_id("boot3")()
check("REQ-586a: Boot2Adapter.job_launch_args == [\"--spring.batch.job.names=settleJob\"]; Boot3 unchanged [\"--spring.batch.job.name=settleJob\"]",
      (_b2a.job_launch_args({"name": "settleJob"}), _b3a.job_launch_args({"name": "settleJob"})),
      (["--spring.batch.job.names=settleJob"], ["--spring.batch.job.name=settleJob"]))


def _loader_jar(main_class):
    path = Path(_tf.mkdtemp()) / "app.jar"
    with _zip.ZipFile(path, "w") as zf:
        zf.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nMain-Class: %s\nStart-Class: a.App\n" % main_class)
        zf.writestr("BOOT-INF/classes/a/App.class", b"")
        zf.writestr("BOOT-INF/lib/x.jar", b"")
    return path


check("REQ-586a: manifest_is_boot_loader accepts Boot 2 loader FQN org.springframework.boot.loader.JarLauncher",
      [_is_boot_loader(_loader_jar(m))[0] for m in ("org.springframework.boot.loader.JarLauncher", "org.springframework.boot.loader.JarLauncher",
                                                    "org.springframework.boot.loader.launch.JarLauncher", "org.springframework.boot.loader.PropertiesLauncher",
                                                    "com.example.Main")],
      [True, True, True, True, False])
check("REQ-581b: fake runtime adapter contract still passes with Boot2/Spring5 present",
      (_rreg.by_id("boot2") is not None, _rreg.by_id("spring5") is not None, _fk_r["adapter"], [c.id for c in _rreg.ADAPTERS][:5]),
      (True, True, "fake_rt", ["boot3", "boot2", "spring6", "spring5", "plain_java17"]))
_bp = _rt(_tmp_app({"pom.xml": _pom6("2.7.18"), "src/main/java/a/App.java": _BOOT_MAIN,
                    "src/main/java/a/Tool.java": "package a;\nimport org.springframework.context.annotation.AnnotationConfigApplicationContext;\n"
                                                 "public class Tool { public static void main(String[] args) { new AnnotationConfigApplicationContext(App.class).close(); } }\n"}))
check("REQ-586d: _boot_priority works when the boot candidate is boot2",
      (_bp["adapter"], _bp["reason"], any("warning: auxiliary non-Boot main a.Tool ignored" in r for r in _bp["reasons"])), ("boot2", None, True))
_cb_now = {}
for _k in _CLASSIFY_BEFORE:
    _r = _rt(_REPO / "tests" / _k)
    _cb_now[_k] = (_r["runtime"], _r["adapter"], _r["reason"])
check("REQ-594a: existing fixtures classify unchanged (green before and after)", _cb_now, _CLASSIFY_BEFORE)
_lay_root = _tmp_app({"src/java/A.java": "package p;\npublic class A { public static void main(String[] a) {} }\n",
                      "src/main/java/p/B.java": "package p;\npublic class B {}\n"})
_lay = _sl6.single_module("ant", _lay_root, "x", source_roots=("src/java",))
_p_lay, _p_def, _p_flag = _scan(_lay_root, _lay, _lay.modules[0]), _scan(_lay_root), _scan(_lay_root, boot_major=2)
check("REQ-586d: scan_project(layout) reads module source roots; scan_project(root) unchanged; scan_project(root, boot_major=2).boot_major_flag == 2",
      (sorted(_p_lay.classes), sorted(_p_def.classes), _p_flag.boot_major_flag, _p_def.boot_major_flag, _p_def.dependencies, _p_def.jar_names),
      (["p.A"], ["p.B"], 2, None, {}, ()))
_dep_xml = {"job.xml": '<batch:job id="j"></batch:job>'}
_dp_a = _Project(root=_REPO, build_text="", xml=_dep_xml, dependencies={"spring-context": "6.1.14", "spring-batch-core": "5.1.1"})
_dp_b = _Project(root=_REPO, build_text="", xml=_dep_xml, dependencies={"spring-context": "6.1.14"})
_dp_ev = _rreg.by_id("spring6")().matches(_dp_a)
check("REQ-586a: Project.dependencies feeds F2 XML rule (spring-batch-core in dependencies, not in build_text)",
      (_dp_ev.score if _dp_ev else None, any(r.startswith("XML Job + spring-batch-core") for r in (_dp_ev.reasons if _dp_ev else ())),
       any(r.startswith("XML Job") for r in _rreg.by_id("spring6")().matches(_dp_b).reasons)),
      (8, True, False))

_cfg_app = _tmp_app({
    "src/main/resources/a.properties": "a.db.url=jdbc:mysql://localhost:3306/x\na.db.user=u\na.db.password=p\npartner.base-url=https://p\n",
    "src/main/resources/b.properties": "b.db.url=jdbc:mysql://localhost:3306/y\n",
    "src/main/resources/c.properties": "c.db.url=jdbc:mysql://localhost:3306/z\n",
    "src/main/resources/ctx.xml": '<beans><context:property-placeholder location="classpath:b.properties"/><bean><property name="url" value="${b.db.url}"/></bean></beans>',
    "src/main/java/a/A.java": 'package a;\n@PropertySource("classpath:a.properties")\npublic class A { @Value("${a.db.url}") String u; }\n',
    "src/main/java/a/S.java": 'package a;\npublic class S { String u = System.getProperty("s.db.url", "jdbc:mysql://localhost/s"); }\n',
    "src/main/java/a/C.java": 'package a;\npublic class C { void m() throws Exception { java.util.Properties p = new java.util.Properties(); '
                              'p.load(C.class.getClassLoader().getResourceAsStream("c.properties")); } }\n',
    "src/main/java/a/F.java": 'package a;\npublic class F { void m() throws Exception { new java.util.Properties().load(new java.io.FileInputStream("/etc/f.properties")); } }\n',
    "src/main/java/a/R.java": 'package a;\npublic class R { org.springframework.cloud.config.client.ConfigServicePropertySourceLocator l; }\n',
    "src/main/java/a/H.java": 'package a;\npublic class H { String u = "jdbc:mysql://prod:3306/app"; }\n',
    "src/main/java/a/U.java": 'package a;\npublic class U { String u = "https://partner.example.com/api"; String d = System.getProperty("u.base-url", "http://default"); }\n'})
_idx = _cfg.scan(_scan(_cfg_app))
_all = _cfg.all_origins(_idx)
_src = lambda k: (_cfg.resolve(_idx, k, _all) or {}).get("source")  # noqa: E731
check("REQ-504a: @PropertySource 파일 키", _src("a.db.url"), {"kind": "property_source", "file": "a.properties"})
check("REQ-504b: XML property-placeholder 파일 키", _src("b.db.url"), {"kind": "placeholder", "file": "b.properties"})
check("REQ-504d1: classpath getResourceAsStream + load → classpath_file", _src("c.db.url"), {"kind": "classpath_file", "file": "c.properties"})
check("REQ-504e1: System.getProperty 키·기본값", (_src("s.db.url"), (_cfg.resolve(_idx, "s.db.url", _all) or {}).get("value")),
      ({"kind": "sysprop", "default": "jdbc:mysql://localhost/s"}, "jdbc:mysql://localhost/s"))
check("REQ-504c: 파일 시스템 경로·원격 설정 → config_source_dynamic: 2건", sorted(d["reason"].split(":")[0] for d in _idx["dynamic"]),
      ["config_source_dynamic", "config_source_dynamic"])
check("REQ-540c: JDBC URL 리터럴 탐지 (System.getProperty 기본값은 제외)", [h["url"] for h in _idx["hardcoded_jdbc"]], ["jdbc:mysql://prod:3306/app"])
check("REQ-521a: role_of", [_cfg.role_of(k) for k in ("batch.db.url", "batch.db.user", "batch.db.password", "partner.base-url", "app.cleanup.cron", "spring.datasource.url")],
      ["db_url", "db_user", "db_password", "base_url", None, "db_url"])
check("REQ-521a: via 표 (spring 어댑터)", [o["via"] for o in _cfg.overrides(_idx, ["a.db.url", "b.db.url", "c.db.url", "s.db.url"], _sp6, _all)],
      ["jvm_sysprop", "jvm_sysprop", "overlay_file", "jvm_sysprop"])
check("REQ-504c: entry_reasons — 진입점 범위(origin)의 동적 출처만", [r.split(":")[0] for r in _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/F.java")}, [])],
      ["config_source_dynamic"])
check("REQ-540c: db_url 재정의 없음 + 범위 안 리터럴 → jdbc_url_hardcoded:", _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/H.java")}, [])[0].split(":")[0],
      "jdbc_url_hardcoded")
check("REQ-503a: HTTP URL 리터럴 탐지 (System.getProperty 기본값은 제외)", [h["url"] for h in _idx["hardcoded_http"]], ["https://partner.example.com/api"])
check("REQ-503a: base_url 재정의 없음 + 범위 안 HTTP 리터럴 → external_url_hardcoded:",
      [r.split(":")[0] for r in _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/U.java")}, [{"key": "u.db.url", "role": "db_url", "via": "jvm_sysprop"}])],
      ["external_url_hardcoded"])
check("REQ-541a: base_url 재정의가 있으면 HTTP 리터럴은 사유가 아니다",
      _cfg.entry_reasons(_idx, {str(_cfg_app / "src/main/java/a/U.java")}, [{"key": "u.db.url", "role": "db_url", "via": "jvm_sysprop"},
                                                                       {"key": "u.base-url", "role": "base_url", "via": "jvm_sysprop"}]), [])
check("REQ-504c: 재정의 수단 없는 출처(via None) → config_source_dynamic:",
      _cfg.entry_reasons(_idx, set(), [{"key": "k.db.url", "source": {"kind": "fs_file"}, "via": None, "role": "db_url"}]),
      ["config_source_dynamic: no override path for k.db.url (source fs_file)"])
check("REQ-524a: overlay 내용 — 주석 줄 보존, 키 값 교체, 없는 키는 끝에 추가 (#9)",
      _cfg.overlay_content("# a.db.url=old\na.db.url=old\nx=1\n", {"a.db.url": "new", "a.db.user": "u"}), "# a.db.url=old\na.db.url=new\nx=1\na.db.user=u\n")
check("REQ-524a: overlay_files — overlay_file 만, 진입점 하나", sorted(_cfg.overlay_files([{"key": "c.db.url", "via": "overlay_file", "role": "db_url", "source": {"file": "c.properties"}},
      {"key": "a.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"file": "a.properties"}}], {"db_url": "jdbc:mysql://db:3306/x"}, _cfg_app)), ["c.properties"])

check("REQ-503b: annotate 의 runtime 사유도 check_reason 을 거친다 — 집합 밖이면 ValueError",
      _raises(_forms.annotate, {"kind": "batch_job"}, {"runtime": None, "adapter": None, "score": 0, "reasons": [], "reason": "made_up: x"}), True)


# ─── Task 6 fix round 1: 리뷰 #1~#11 ───
_fx = _tmp_app({
    "src/main/resources/a.properties": "a.db.url=jdbc:mysql://localhost:3306/x\n",
    "src/main/resources/p1.properties": "multi.one=1\n",
    "src/main/resources/p2.properties": "multi.two=2\n",
    "src/main/resources/p3.properties": "named.key=3\n",
    "src/main/resources/p4.properties": "slash.key=4\n",
    "src/main/resources/x1.properties": "x.one=1\n",
    "src/main/resources/x2.properties": "x.two=2\n",
    "src/main/resources/both.properties": "both.key=file\n",
    "src/main/resources/ctx.xml": '<beans xmlns="http://www.springframework.org/schema/beans" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
                                  '<context:property-placeholder location="classpath:/x1.properties, classpath:x2.properties, file:/etc/x3.properties"/>'
                                  '<bean><property name="url" value="jdbc:mysql://xml-host:3306/z"/><property name="ep" value="https://xml.partner.example.com/api"/></bean></beans>',
    "src/main/java/f/M.java": 'package f;\n@PropertySource({"classpath:p1.properties", "classpath:p2.properties"})\n'
                              'public class M { @Value("${multi.one}") String o; }\n',
    "src/main/java/f/N.java": 'package f;\n@PropertySource(name = "n", value = "classpath:p3.properties")\npublic class N { }\n',
    "src/main/java/f/S.java": 'package f;\n@PropertySource("classpath:/p4.properties")\npublic class S { }\n',
    "src/main/java/f/FP.java": 'package f;\n@PropertySource("file:/etc/y.properties")\npublic class FP { }\n',
    "src/main/java/f/G.java": 'package f;\npublic class G { void m() throws Exception { java.util.Properties p = new java.util.Properties(); '
                              'p.load(G.class.getClassLoader().getResourceAsStream("a.properties")); String u = p.getProperty("a.db.url"); } }\n',
    "src/main/java/f/D.java": 'package f;\npublic class D { static final String DEF = "x"; String v = System.getProperty("d.key", DEF); '
                              'String w = System.getProperty("d.cat", "a" + "b"); String z = System.getProperty("d.lit", "lit"); }\n',
    "src/main/java/f/FS.java": 'package f;\npublic class FS { void m() throws Exception { new java.util.Properties().load(new java.io.FileInputStream(new java.io.File("/etc/g.properties"))); '
                               'new java.util.Properties().load(new java.io.FileInputStream(System.getProperty("cfg.path"))); } }\n',
    "src/main/java/f/NS.java": 'package f;\npublic class NS { String a = "http://www.springframework.org/schema/beans"; String b = "http://www.w3.org/2001/XMLSchema"; '
                               'String c = "http://java.sun.com/xml/ns/javaee"; String d = "http://maven.apache.org/POM/4.0.0"; String e = "http://xmlns.jcp.org/xml/ns/javaee"; }\n',
    "src/main/java/f/Clean.java": 'package f;\npublic class Clean { int x = 1; }\n',
    "src/main/java/f/Both.java": 'package f;\n@PropertySource("classpath:both.properties")\npublic class Both { String v = System.getProperty("both.key", "sysdefault"); }\n'})
_fidx = _cfg.scan(_scan(_fx))
_fall = _cfg.all_origins(_fidx)
_fsrc = lambda k: (_cfg.resolve(_fidx, k, _fall) or {}).get("source")  # noqa: E731
_fjava = lambda n: str(_fx / "src/main/java/f" / n)  # noqa: E731
_fdyn = lambda suffix: sorted(d["reason"] for d in _fidx["dynamic"] if d["origin"].endswith(suffix))  # noqa: E731


def _safe(fn, *a):
    try:
        return fn(*a)
    except Exception as exc:  # noqa: BLE001 — 실패를 값으로 돌려 단언이 보고하게 한다
        return "%s: %s" % (type(exc).__name__, exc)


def _raise_msg(fn, *a):
    try:
        fn(*a)
        return None
    except ValueError as exc:
        return str(exc)


check("REQ-504a(fix#1): getProperty(\"k\")·System.getProperty·${} 키 모두 발견", sorted(_cfg.keys_used(['p.getProperty("a.db.url"); System.getProperty("s.k", "d"); @Value("${v.k:def}")'])),
      ["a.db.url", "s.k", "v.k"])
check("REQ-504d1(fix#1): classpath_file 은 getProperty 키로 해석된다", [_cfg.resolve(_fidx, k, _fall)["value"] for k in _cfg.keys_used([_scan(_fx).classes["f.G"]]) if _cfg.resolve(_fidx, k, _fall)],
      ["jdbc:mysql://localhost:3306/x"])
check("REQ-504a(fix#2): @PropertySource 배열의 모든 classpath 항목", (_fsrc("multi.one"), _fsrc("multi.two")),
      ({"kind": "property_source", "file": "p1.properties"}, {"kind": "property_source", "file": "p2.properties"}))
check("REQ-504a(fix#2): name= 이 앞서도 value 의 classpath 를 찾는다", _fsrc("named.key"), {"kind": "property_source", "file": "p3.properties"})
check("REQ-504a(fix#2): classpath:/ 선행 슬래시 제거", _fsrc("slash.key"), {"kind": "property_source", "file": "p4.properties"})
check("REQ-504b(fix#2): XML location 의 쉼표 목록·선행 슬래시", (_fsrc("x.one"), _fsrc("x.two")),
      ({"kind": "placeholder", "file": "x1.properties"}, {"kind": "placeholder", "file": "x2.properties"}))
check("REQ-504c(fix#2): file: 접두(@PropertySource) → config_source_dynamic:", [r.split(":")[0] for r in _fdyn("FP.java")], ["config_source_dynamic"])
check("REQ-504c(fix#2): file: 접두(XML location) → config_source_dynamic:", [(d["origin"], d["reason"].split(":")[0]) for d in _fidx["dynamic"] if d["origin"] == "xml:ctx.xml"],
      [("xml:ctx.xml", "config_source_dynamic")])
check("REQ-503a(fix#3): 스키마·네임스페이스 호스트 리터럴은 외부 URL 이 아니다 (Java)", [h["url"] for h in _fidx["hardcoded_http"] if h["origin"].endswith("NS.java")], [])
check("REQ-503a(fix#3): XML 의 실제 외부 URL 만 탐지 (xmlns 제외)", [h["url"] for h in _fidx["hardcoded_http"] if h["origin"] == "xml:ctx.xml"], ["https://xml.partner.example.com/api"])
check("REQ-503a(fix#3): 스키마 리터럴만 있는 진입점은 external_url_hardcoded: 사유가 없다",
      _cfg.entry_reasons(_fidx, {_fjava("NS.java")}, [{"key": "k.db.url", "role": "db_url", "via": "jvm_sysprop"}]), [])
check("REQ-540c(fix#11): XML property value 의 JDBC URL 하드코딩 탐지", [h["url"] for h in _fidx["hardcoded_jdbc"] if h["origin"] == "xml:ctx.xml"], ["jdbc:mysql://xml-host:3306/z"])
check("REQ-521a(fix#5): role_of 토큰 경계·camelCase·passwd·user-name",
      [_cfg.role_of(k) for k in ("feedback.url", "app.dbUrl", "my.dbuser", "db.passwd", "x.db.user-name", "app.jdbcUrl", "mydb.url")],
      ["base_url", "db_url", "db_user", "db_password", "db_user", "db_url", "base_url"])
check("REQ-504e1(fix#6): 상수·연결 기본값에서도 키를 찾고 리터럴일 때만 default",
      (sorted(_cfg.keys_used([_scan(_fx).classes["f.D"]])), _fsrc("d.key"), _fsrc("d.cat"), _fsrc("d.lit")),
      (["d.cat", "d.key", "d.lit"], {"kind": "sysprop", "default": None}, {"kind": "sysprop", "default": None}, {"kind": "sysprop", "default": "lit"}))
check("REQ-504a(fix#7): ${a:${b}} 중첩 기본값의 키와 ${ a.b } 공백 키", sorted(_cfg.keys_used(['"${a.k:${b.k}}" "${ c.k }"'])), ["a.k", "b.k", "c.k"])
check("REQ-504c(fix#8): FileInputStream(new File(..))·계산된 경로도 dynamic", len(_fdyn("FS.java")), 2)
check("REQ-504a(fix#11): resolve 는 origin 범위 밖 출처를 보지 않는다",
      (_cfg.resolve(_fidx, "multi.one", {_fjava("Clean.java")}), (_cfg.resolve(_fidx, "multi.one", {_fjava("M.java")}) or {}).get("value")), (None, "1"))
check("REQ-504a(fix#11): 우선순위 — property_source 가 sysprop 기본값보다 앞선다", _fsrc("both.key"), {"kind": "property_source", "file": "both.properties"})
check("REQ-504c(fix#11): 해석 안 되고 하드코딩도 없는 범위 → DB URL source not resolved statically",
      _cfg.entry_reasons(_fidx, {_fjava("Clean.java")}, []), ["config_source_dynamic: DB URL source not resolved statically"])
_ext = _forms.annotate({"kind": "message_listener"}, {"runtime": None, "adapter": None, "score": 0, "reasons": [], "reason": "runtime_unknown: none"})
check("REQ-594(fix#4): ext 진입점은 runtime 미정이어도 generation·generation_reasons 를 만들지 않는다",
      (_ext["form"], "generation" in _ext, "generation_reasons" in _ext), ("ext", False, False))
check("REQ-502c(fix#9): trigger 없음·알 수 없는 trigger 의 scheduled_method → unknown + form_unknown:",
      [(lambda a: (a["form"], (a.get("generation_reasons") or ["none"])[0].split(":")[0]))(_forms.annotate(dict(e), _BOOT))
       for e in ({"kind": "scheduled_method"}, {"kind": "scheduled_method", "trigger_kind": "quartz.ram"})], [("unknown", "form_unknown")] * 2)
check("REQ-524a(fix#10): overlay_content — 값 이스케이프(\\ # = : 개행)와 비 ASCII 는 \\uXXXX",
      _cfg.overlay_content("k=old\n", {"k": "a\\b #c=d:e\nf", "n": "é"}), "k=a\\\\b \\#c\\=d\\:e\\nf\nn=\\u00e9\n")
check("REQ-524a(N1): 비 BMP 문자는 UTF-16 서로게이트 쌍 \\ud83d\\ude00 로 쓴다",
      _cfg.overlay_content("k=old\n", {"k": "\U0001F600"}), "k=\\ud83d\\ude00\n")
check("REQ-524a(fix#10): overlay_content — 선두 공백 이스케이프, 원본 연속 줄 제거, ':' 구분자 키 교체",
      _cfg.overlay_content("k : old \\\n  more\nz=1\n", {"k": " v"}), "k=\\ v\nz=1\n")
_ov = _tmp_app({"src/main/resources/keep.txt": ""})
(_ov / "src/main/resources/lat.properties").write_bytes(b"keep=caf\xe9\ndb.url=old\n")
check("REQ-524a(fix#10): overlay_files — Latin-1 원본의 전 키 보존, 대상 키만 교체",
      _safe(_cfg.overlay_files, [{"key": "db.url", "via": "overlay_file", "role": "db_url", "source": {"file": "lat.properties"}}], {"db_url": "jdbc:mysql://h/x"}, _ov),
      {"lat.properties": "keep=caf\\u00e9\ndb.url=jdbc\\:mysql\\://h/x\n"})
check("REQ-524a(fix#10): 원본이 없으면 override_unverified: 로 거부",
      (_raise_msg(_cfg.overlay_files, [{"key": "k", "via": "overlay_file", "role": "db_url", "source": {"file": "nope.properties"}}], {"db_url": "v"}, _ov) or "")[:20], "override_unverified:")


# ─── 4a Task 13 리뷰 #6: leak_check(graceful) — stop 이 시한 초과여도 rm -f 는 반드시 (S-I6) ───
import common_lib.coverage_tools as _ct13  # noqa: E402
_calls13 = []
_orig_run13 = _ct13.subprocess.run


def _fake_run13(cmd, *args, **kwargs):
    _calls13.append(list(cmd)[1:])
    if list(cmd)[1:2] == ["ps"]:
        return _ct13.subprocess.CompletedProcess(cmd, 0, "c1\nc2\n", "")
    if list(cmd)[1:2] == ["stop"]:
        raise _ct13.subprocess.TimeoutExpired(cmd, kwargs.get("timeout"))
    return _ct13.subprocess.CompletedProcess(cmd, 0, "", "")


_ct13.subprocess.run = _fake_run13
try:
    _left13 = _ct13.leak_check("R9", docker_cmd=("dk",), graceful=True)
finally:
    _ct13.subprocess.run = _orig_run13
check("REQ-522b: leak_check(graceful) — stop 시한 초과(TimeoutExpired)여도 rm -f 실행",
      (_left13, _calls13), (["c1", "c2"], [["ps", "-aq", "--filter", "label=bbtg.run=R9"], ["stop", "-t", "10", "c1", "c2"], ["rm", "-f", "c1", "c2"]]))


# ─── 4b Task 0: 레지스트리 유도 (REQ-580b) ───
from common_lib import forms as _f4b
check("REQ-580b: RESIDENT_KINDS derived from FORMS lifecycle", _f4b.RESIDENT_KINDS, ("executor_task", "quartz_job", "resident_loop", "scheduled_method"))
check("REQ-580b: kinds_of(scheduled)", _f4b.kinds_of("scheduled"), ("cron_main", "executor_task", "quartz_job", "resident_loop", "scheduled_method"))
check("REQ-580b: kinds_of(batch)", _f4b.kinds_of("batch"), ("batch_job", "runner"))
check("REQ-580b: is_nonboot", [_f4b.is_nonboot({"runtime": r}) for r in ("boot", "spring", "plain", None)], [False, True, True, False])
check("REQ-580b: TERMINATING_NONBOOT_KINDS", _f4b.TERMINATING_NONBOOT_KINDS, ("batch_job",))
check("REQ-580b: nonboot_signals_present(spring-batch-plain, spring)", _f4b.nonboot_signals_present(_FX_PLAIN, "spring"), True)
check("REQ-580b: nonboot_signals_present(springboot-resident, spring)", _f4b.nonboot_signals_present(_FX_RES, "spring"), False)
# 4d Task 14 (REQ-589c): 소스·리소스 루트 인자 — 기본 인자는 위와 같다 (green before and after)
with tempfile.TemporaryDirectory() as _sig14d:
    _sig14 = Path(_sig14d)
    (_sig14 / "src" / "res").mkdir(parents=True)
    (_sig14 / "src" / "java").mkdir(parents=True)
    (_sig14 / "src" / "res" / "jobs.xml").write_text('<beans xmlns:batch="http://www.springframework.org/schema/batch"><batch:job id="j"/></beans>\n',
                                                     encoding="utf-8")
    try:
        _sig14r = (_f4b.nonboot_signals_present(_sig14, "spring", source_roots=("src/java",), resource_roots=("src/res",)),
                   _f4b.nonboot_signals_present(_sig14, "spring"),
                   _f4b.nonboot_signals_present(_FX_PLAIN, "spring", source_roots=("src/main/java",), resource_roots=("src/main/resources",)))
    except TypeError as _exc14:
        _sig14r = "EXC %s" % _exc14
check("REQ-589c: nonboot_signals_present(root, \"spring\", source_roots=(\"src/java\",), resource_roots=(\"src/res\",)) finds XML job under src/res; default args unchanged on tests/spring-batch-plain",
      _sig14r, (True, False, True))
from common_lib.runtime_adapters import lint as _lint4b
check("REQ-580b: lint FORMS_TARGETS covers troubleshoot/plan-tests/prepare-test-env cli",
      all(t in _lint4b.FORMS_TARGETS for t in ("skills/troubleshoot-failures/cli.py", "skills/plan-tests/cli.py", "skills/prepare-test-env/cli.py")), True)
check("REQ-580b: LIST_BASE_KINDS", _f4b.LIST_BASE_KINDS, ("batch_job", "runner", "scheduled_method", "quartz_job"))
# 골든 하네스: 허용 표에 없는 diff 는 실패한다 (REQ-594)
import importlib.util as _ilu4b
_gs = _ilu4b.spec_from_file_location("forms_golden_4b", str(_REPO / "tests" / "forms_golden.py"))
_golden = _ilu4b.module_from_spec(_gs)
_gs.loader.exec_module(_golden)
check("REQ-594: ALLOWED_4B_DIFFS = spring-batch-plain strictExport anchored paths only (Task 14, spec §8.3·§15)", _golden.ALLOWED_4B_DIFFS,
      {("spring-batch-plain", "strictExport"): ["entries.--job strictExport.overrides[*].via", "entries.--job strictExport.probe.verified",
                                                "list.entry_points[3].overrides[*].via", "list.entry_points[3].probe.verified"]})
check("REQ-594: strictExport allowance — via·probe.verified dropped; generation·other entry·other list row·other field kept",
      _golden.unexpected("spring-batch-plain", ["$.entries.--job strictExport.overrides[2].via: 'jvm_sysprop' -> 'overlay_file'",
                                                "$.list.entry_points[3].probe.verified: None -> True",
                                                "$.entries.--job strictExport.generation: 'supported' -> 'unsupported'",
                                                "$.entries.--job settle.probe.verified: None -> True",
                                                "$.list.entry_points[2].overrides[0].via: 'a' -> 'b'",
                                                "$.entries.--job strictExport.overrides[0].role: 'a' -> 'b'"]),
      ["$.entries.--job strictExport.generation: 'supported' -> 'unsupported'", "$.entries.--job settle.probe.verified: None -> True",
       "$.list.entry_points[2].overrides[0].via: 'a' -> 'b'", "$.entries.--job strictExport.overrides[0].role: 'a' -> 'b'"])
_gin = json.loads((_golden.GOLDEN / "spring-batch-plain" / _golden.PROBE_INPUT).read_text(encoding="utf-8"))
_gfx = json.loads((_REPO / "tests/spring-batch-plain/.bbtg-fixture/forms-probe.json").read_text(encoding="utf-8"))
check("REQ-594: golden probe input = fixture forms-probe strictExport entry only (no drift)",
      (sorted(_gin["entries"]), _gin["entries"].get("strictExport") == _gfx["entries"].get("strictExport"), _gin.get("jar_sha256")), (["strictExport"], True, None))
_golden.ALLOWED_4B_DIFFS.clear()
check("REQ-594: unexpected diff is reported", _golden.unexpected("spring-batch-plain", ["$.entries.x.overrides[0].via: 'a' -> 'b'"]), ["$.entries.x.overrides[0].via: 'a' -> 'b'"])
_golden.ALLOWED_4B_DIFFS[("spring-batch-plain", "strictExport")] = ["entries.x.overrides[*].via"]
check("REQ-594: allowed diff is dropped, others kept",
      _golden.unexpected("spring-batch-plain", ["$.entries.x.overrides[0].via: 'a' -> 'b'", "$.entries.x.generation: 'a' -> 'b'"]), ["$.entries.x.generation: 'a' -> 'b'"])
check("REQ-594: allowance is per fixture", _golden.unexpected("springboot-resident", ["$.entries.x.overrides[0].via: 'a' -> 'b'"]), ["$.entries.x.overrides[0].via: 'a' -> 'b'"])
check("REQ-594: allowance is anchored (suffix of a nested path does not match)",
      _golden.unexpected("spring-batch-plain", ["$.entries.y.entries.x.overrides[0].via: 'a' -> 'b'", "$.entries.x.overrides[0].via.z: 'a' -> 'b'"]),
      ["$.entries.y.entries.x.overrides[0].via: 'a' -> 'b'", "$.entries.x.overrides[0].via.z: 'a' -> 'b'"])
_golden.ALLOWED_4B_DIFFS.clear()                                 # 아래 strip/compare 단언은 허용 표 없이 본다 (Task 0 그대로)
_ent = {"isolation": {"mode": "x", "components": {"primary": "a", "scheduler": "s", "business": "b"}}, "injection": {"mode": "m", "k": 1}}
_st = _golden.strip_entry(_ent, "springboot-scheduled")
check("REQ-594: strip drops only new components sub-keys", _st["isolation"], {"mode": "x", "components": {"primary": "a"}})
check("REQ-594: strip drops injection.mode only", _st["injection"], {"k": 1})
_ent2 = {"isolation": {"mode": "x", "components": {"primary": "CHANGED", "scheduler": "s", "business": "b"}}, "injection": {"mode": "m", "k": 1}}
check("REQ-594: change to existing components.primary is not masked",
      _golden.strip_entry(_ent, "springboot-scheduled") != _golden.strip_entry(_ent2, "springboot-scheduled"), True)
check("REQ-594: existing components.primary change fails the comparison",
      len(_golden.unexpected("spring-batch-plain", _golden.diff(_golden.strip_entry(_ent, "spring-batch-plain"), _golden.strip_entry(_ent2, "spring-batch-plain"), limit=10 ** 6))), 1)


# ─── 4b Task 6: F3·F5·F7·F8 레지스트리, quartz_props, config_sources 확장, readiness_kinds·resident_main ───
try:
    from common_lib import quartz_props as _qp  # noqa: E402
except ImportError:            # red 단계: 모듈이 아직 없으면 각 단언이 실패로 보고한다
    _qp = None
_F3_EXPECT = {"factory_beans": ("SchedulerFactoryBean", "JobDetailFactoryBean", "CronTriggerFactoryBean", "SimpleTriggerFactoryBean"),
              "quartz_pkg": "org.springframework.scheduling.quartz"}
_F5_EXPECT = {"factory": "StdSchedulerFactory", "builders": ("JobBuilder", "TriggerBuilder", "CronScheduleBuilder", "SimpleScheduleBuilder")}
_EXEC_EXPECT = {"executors": ("newScheduledThreadPool", "newSingleThreadScheduledExecutor"),
                "stpe_types": ("ScheduledExecutorService", "ScheduledThreadPoolExecutor"),
                "stpe_methods": ("schedule", "scheduleAtFixedRate", "scheduleWithFixedDelay"), "timer_type": "Timer",
                "timer_methods": ("schedule", "scheduleAtFixedRate"), "task_scheduler_types": ("TaskScheduler", "ThreadPoolTaskScheduler"),
                "configurer": "SchedulingConfigurer", "registrar_methods": ("addCronTask", "addFixedRateTask", "addFixedDelayTask", "addTriggerTask")}
check("REQ-505a: F3/F5/F7/F8 registered (kind, runtime)",
      _safe(lambda: [(c, _f4b.FORMS[c].kind, _f4b.FORMS[c].runtimes) for c in ("F3", "F5", "F7", "F8")]),
      [("F3", "quartz_job", ("spring",)), ("F5", "quartz_job", ("plain",)), ("F7", "executor_task", ("boot",)), ("F8", "executor_task", ("plain",))])
check("REQ-505a: F3/F5/F7/F8 lifecycle·family resident/scheduled",
      _safe(lambda: sorted({(_f4b.FORMS[c].lifecycle, _f4b.FORMS[c].family) for c in ("F3", "F5", "F7", "F8")})), [("resident", "scheduled")])
check("REQ-505a: F3/F5/F7/F8 signals verbatim",
      _safe(lambda: [_f4b.FORMS[c].signals for c in ("F3", "F5", "F7", "F8")]), [_F3_EXPECT, _F5_EXPECT, _EXEC_EXPECT, _EXEC_EXPECT])
check("REQ-505a: form_of executor_task spring → unknown", _f4b.form_of({"kind": "executor_task"}, "spring"), "unknown")
check("REQ-505a: form_of (kind, runtime) → F3·F4·F5·F7·F8",
      [_f4b.form_of({"kind": k}, r) for k, r in (("quartz_job", "spring"), ("quartz_job", "boot"), ("quartz_job", "plain"),
                                                 ("executor_task", "boot"), ("executor_task", "plain"))], ["F3", "F4", "F5", "F7", "F8"])
_ex_ann = _safe(lambda: (lambda d: (d["form"], d["lifecycle"], d.get("generation_reasons", [""])[0].split(":")[0]))(
    _f4b.annotate({"kind": "executor_task"}, dict(_BOOT, runtime="spring", adapter="spring6"))))
check("REQ-505a: annotate executor_task spring → form_unknown: (resident)", _ex_ann, ("unknown", "resident", "form_unknown"))

# quartz_props.read (REQ-504d2·511c·512b)
_qpa = _tmp_app({
    "src/main/resources/q-min.properties": "org.quartz.threadPool.threadCount = 2\n",
    "src/main/resources/q-jdbc.properties": "org.quartz.scheduler.instanceName = ledgerSched\n"
                                            "org.quartz.jobStore.class = org.quartz.impl.jdbcjobstore.JobStoreTX\n"
                                            "org.quartz.jobStore.driverDelegateClass = org.quartz.impl.jdbcjobstore.StdJDBCDelegate\n"
                                            "org.quartz.jobStore.dataSource = ledgerDS\n"
                                            "org.quartz.dataSource.ledgerDS.driver = com.mysql.cj.jdbc.Driver\n"
                                            "org.quartz.dataSource.ledgerDS.URL = jdbc:mysql://localhost:3306/ledger\n"
                                            "org.quartz.dataSource.ledgerDS.user = led\n"
                                            "org.quartz.dataSource.ledgerDS.password = secret\n",
    "src/main/resources/q-prefix.properties": "org.quartz.scheduler.instanceName: pfx\norg.quartz.jobStore.class=org.quartz.impl.jdbcjobstore.JobStoreCMT\n"
                                              "org.quartz.jobStore.tablePrefix=T_QRTZ_\norg.quartz.jobStore.isClustered = TRUE\n",
    "src/main/resources/q-ram.properties": "org.quartz.scheduler.instanceName=ramSched\norg.quartz.jobStore.class=org.quartz.simpl.RAMJobStore\n"})
_qres = _qpa / "src/main/resources"
_qsel = lambda r: (r["job_store"], r["sched_name"], r["sched_name_source"]) if isinstance(r, dict) else r  # noqa: E731
check("REQ-512b: quartz_props bundled default", _safe(lambda: _qsel(_qp.read(None))), ("ram", "DefaultQuartzScheduler", "bundled_default"))
check("REQ-512b: quartz_props bundled default — prefix·clustered·datasource",
      _safe(lambda: (lambda r: (r["table_prefix"], r["clustered"], r["datasource"]))(_qp.read(None))), ("QRTZ_", False, None))
check("REQ-512b: quartz_props key missing → QuartzScheduler", _safe(lambda: _qsel(_qp.read(_qres / "q-min.properties"))), ("ram", "QuartzScheduler", "default_key"))
check("REQ-512b: quartz_props RAMJobStore + instanceName → ram/file", _safe(lambda: _qsel(_qp.read(_qres / "q-ram.properties"))), ("ram", "ramSched", "file"))
check("REQ-512b: JobStoreTX → jdbc + datasource keys",
      _safe(lambda: (lambda r: (_qsel(r), r["datasource"]))(_qp.read(_qres / "q-jdbc.properties"))),
      (("jdbc", "ledgerSched", "file"),
       {"name": "ledgerDS", "url_key": "org.quartz.dataSource.ledgerDS.URL", "user_key": "org.quartz.dataSource.ledgerDS.user",
        "password_key": "org.quartz.dataSource.ledgerDS.password", "url": "jdbc:mysql://localhost:3306/ledger", "user": "led", "password": "secret"}))
check("REQ-511c: tablePrefix recorded",
      _safe(lambda: [_qp.read(_qres / n)["table_prefix"] for n in ("q-prefix.properties", "q-jdbc.properties")]), ["T_QRTZ_", "QRTZ_"])
check("REQ-511c: clustered flag",
      _safe(lambda: [_qp.read(_qres / n)["clustered"] for n in ("q-prefix.properties", "q-jdbc.properties")]), [True, False])
check("REQ-511c: JobStoreCMT → jdbc (':' 구분자)", _safe(lambda: _qsel(_qp.read(_qres / "q-prefix.properties"))), ("jdbc", "pfx", "file"))

# quartz_props.merge_spring (REQ-511c·d)
_INST = "org.quartz.scheduler.instanceName"
_JSC = "org.quartz.jobStore.class"
_mname = lambda r: (r["sched_name"], r["sched_name_source"]) if isinstance(r, dict) else r  # noqa: E731
check("REQ-511d: merge_spring order (schedulerName > instanceName > bean name)",
      _safe(lambda: [_mname(_qp.merge_spring(None, {_INST: "inst"}, False, "named", "beanA")),
                     _mname(_qp.merge_spring(None, {_INST: "inst"}, False, None, "beanA")),
                     _mname(_qp.merge_spring(None, {}, False, None, "beanA"))]),
      [("named", "scheduler_name"), ("inst", "file"), ("beanA", "bean_name")])
check("REQ-511d: merge_spring quartzProperties > configLocation",
      _safe(lambda: _qp.merge_spring({_INST: "fromFile", "org.quartz.jobStore.tablePrefix": "A_"}, {_INST: "fromProps"}, False, None, "b")["sched_name"]
            + "|" + _qp.merge_spring({_INST: "fromFile", "org.quartz.jobStore.tablePrefix": "A_"}, {_INST: "fromProps"}, False, None, "b")["table_prefix"]),
      "fromProps|A_")
check("REQ-511c: merge_spring dataSource → jdbc even without jobStore.class",
      _safe(lambda: [_qp.merge_spring(None, {}, True, None, "b")["job_store"], _qp.merge_spring(None, {}, False, None, "b")["job_store"]]), ["jdbc", "ram"])
check("REQ-511c: configLocation JobStoreTX → jdbc",
      _safe(lambda: _qp.merge_spring({_JSC: "org.quartz.impl.jdbcjobstore.JobStoreTX"}, {}, False, None, "b")["job_store"]), "jdbc")
check("REQ-511c: merge_spring ruling — explicit store class wins over putIfAbsent, dataSource still reports jdbc",
      _safe(lambda: [_qp.merge_spring({_JSC: "org.quartz.impl.jdbcjobstore.JobStoreTX"}, {_JSC: "org.quartz.simpl.RAMJobStore"}, False, None, "b")["job_store"],
                     _qp.merge_spring(None, {_JSC: "org.quartz.simpl.RAMJobStore"}, True, None, "b")["job_store"],
                     _qp.merge_spring(None, {_JSC: "org.quartz.impl.jdbcjobstore.JobStoreTX"}, True, None, "b")["job_store"],
                     _qp.merge_spring(None, {}, True, None, "b")["datasource"]]), ["ram", "jdbc", "jdbc", None])
check("REQ-511c: merge_spring clustered from quartzProperties",
      _safe(lambda: _qp.merge_spring(None, {"org.quartz.jobStore.isClustered": "true"}, True, None, "b")["clustered"]), True)

# System.getenv 출처 (REQ-504e2) · override roles (REQ-521)
_env_app = _tmp_app({
    "src/main/java/e/E.java": 'package e;\nimport java.util.Optional;\npublic class E {\n'
                              '  String u = Optional.ofNullable(System.getenv("LEDGER_DB_URL")).orElse("jdbc:mysql://localhost:3306/l");\n'
                              '  String b = System.getenv("PARTNER_BASE_URL");\n'
                              '  String w = System.getenv("LEDGER_DB_USER") != null ? System.getenv("LEDGER_DB_USER") : "led";\n'
                              '  String c = System.getProperty("ledger.cron", "0 0 4 * * ?");\n}\n'})
_eidx = _safe(lambda: _cfg.scan(_scan(_env_app)))
_eall = _safe(lambda: _cfg.all_origins(_eidx))
_esrc = lambda k: _safe(lambda: (_cfg.resolve(_eidx, k, _eall) or {}).get("source"))  # noqa: E731
check("REQ-504e2: System.getenv source → via env",
      (_esrc("LEDGER_DB_URL"), _esrc("PARTNER_BASE_URL"), _esrc("LEDGER_DB_USER"),
       _safe(lambda: [(o["key"], o["via"], o["role"]) for o in _cfg.overrides(_eidx, ["LEDGER_DB_URL", "PARTNER_BASE_URL", "LEDGER_DB_USER"],
                                                                               _rreg.by_id("plain_java17")(), _eall)])),
      ({"kind": "sysenv", "default": "jdbc:mysql://localhost:3306/l"}, {"kind": "sysenv", "default": None}, {"kind": "sysenv", "default": "led"},
       [("LEDGER_DB_URL", "env", "db_url"), ("LEDGER_DB_USER", "env", "db_user"), ("PARTNER_BASE_URL", "env", "base_url")]))
check("REQ-504e2: sysenv via env on spring·boot adapters",
      [_safe(lambda a=a: _rreg.by_id(a)().override_via({"kind": "sysenv", "default": None})) for a in ("spring6", "boot3")], ["env", "env"])
check("REQ-504e2: getenv default literal is not a hardcoded JDBC URL; keys_used sees getenv keys",
      (_safe(lambda: _eidx["hardcoded_jdbc"]), _safe(lambda: sorted(_cfg.keys_used([_scan(_env_app).classes["e.E"]])))),
      ([], ["LEDGER_DB_URL", "LEDGER_DB_USER", "PARTNER_BASE_URL", "ledger.cron"]))
check("REQ-504d2: role_of — Quartz-managed DataSource keys are DB roles, not base_url",
      [_cfg.role_of(k) for k in ("org.quartz.dataSource.main.URL", "org.quartz.dataSource.qds.user", "org.quartz.dataSource.my-ds.password",
                                          "org.quartz.dataSource.main.maxConnections", "partner.base-url", "db.url")],
      ["db_url", "db_user", "db_password", None, "base_url", "db_url"])
check("REQ-521: overrides roles — schedule·cohabitant_schedule, explicit role wins, default unchanged",
      _safe(lambda: [(o["key"], o["role"], o["via"]) for o in _cfg.overrides(_eidx, ["ledger.cron", "LEDGER_DB_URL", "PARTNER_BASE_URL"], _sp6, _eall,
                                                                              {"ledger.cron": "schedule", "PARTNER_BASE_URL": "cohabitant_schedule"})]
            + [(o["key"], o["role"]) for o in _cfg.overrides(_eidx, ["ledger.cron"], _sp6, _eall)]),
      [("LEDGER_DB_URL", "db_url", "env"), ("PARTNER_BASE_URL", "cohabitant_schedule", "env"), ("ledger.cron", "schedule", "jvm_sysprop")])

# SEC: env override 키 금지 목록 (호스트 docker CLI 환경 하이재킹 방지) — Python 단일 소스 + Java 상수 동일성
_deny_app = _tmp_app({"src/main/java/d/D.java": 'package d;\npublic class D {\n  String h = System.getenv("DOCKER_HOST");\n  String p = System.getenv("SYNC_PERIOD_MS");\n'
                                                '  String q = System.getenv("PATH");\n}\n'})
_didx = _safe(lambda: _cfg.scan(_scan(_deny_app)))
_dall = _safe(lambda: _cfg.all_origins(_didx))
_dov = _safe(lambda: _cfg.overrides(_didx, ["DOCKER_HOST", "SYNC_PERIOD_MS", "PATH"], _rreg.by_id("plain_java17")(), _dall,
                                    {"DOCKER_HOST": "schedule", "SYNC_PERIOD_MS": "schedule", "PATH": "schedule"}))
check("SEC: denylisted env keys resolve to via None (SYNC_PERIOD_MS keeps env)", _safe(lambda: [(o["key"], o["via"]) for o in _dov]),
      [("DOCKER_HOST", None), ("PATH", None), ("SYNC_PERIOD_MS", "env")])
check("SEC: denylisted env override -> config_source_dynamic: entry reason (no new prefix)",
      _safe(lambda: [r.split(":")[0] for r in _cfg.entry_reasons(_didx, _dall, _dov) if "DOCKER_HOST" in r or "PATH" in r]), ["config_source_dynamic"] * 2)
check("SEC: is_env_key_allowed",
      [_cfg.is_env_key_allowed(k) for k in ("DOCKER_HOST", "COMPOSE_FILE", "LD_PRELOAD", "DYLD_X", "BUILDKIT_X", "PYTHONPATH", "NODE_OPTIONS", "JAVA_HOME",
                                            "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "BBTG_X", "PATH", "HOME", "TZ", "CLASSPATH", "IFS",
                                            "SYNC_PERIOD_MS", "APP_MODE", "DB_PASSWORD", "PATHX")],
      [False] * 16 + [True] * 4)
# fix wave F (sec-envdeny F2·F4·F5): 프록시·TLS·Go·XDG·SSH·kube·git·대체 런타임 키, 문자 집합 [A-Z_][A-Z0-9_]*, 대소문자 무시 비교.
# PYTHON*·JAVA_*·GO* 같은 넓은 접두는 정당한 앱 키(PYTHONISTA_MODE·JAVA_APP_PROFILE·GOOD_KEY)도 막는다 — fail closed(문서화된 trade-off)
check("SEC (fix wave F2): proxy/TLS/Go/XDG/SSH/kube/git/container keys denied",
      [_cfg.is_env_key_allowed(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "GODEBUG", "GOFLAGS",
                                            "GOMAXPROCS", "XDG_CONFIG_HOME", "XDG_RUNTIME_DIR", "SSH_AUTH_SOCK", "KUBECONFIG", "GIT_DIR", "GIT_SSH_COMMAND",
                                            "CONTAINER_HOST", "CONTAINERS_CONF", "DOCKER_CONFIG")],
      [False] * 18)
check("SEC (fix wave F4): charset [A-Z_][A-Z0-9_]* enforced (lowercase/mixed/digit-first/empty/dash denied), case-insensitive deny",
      [_cfg.is_env_key_allowed(k) for k in ("http_proxy", "Https_Proxy", "app_mode", "1ABC", "", "A-B", "DOCKER HOST", "SYNC_PERIOD_MS", "_X")],
      [False] * 7 + [True, True])
check("SEC (fix wave F5): broad prefixes fail closed on legitimate-looking app keys (documented)",
      [_cfg.is_env_key_allowed(k) for k in ("PYTHONISTA_MODE", "JAVA_APP_PROFILE", "GOOD_KEY")], [False, False, False])
# Task 21 pre-step (fix-wave Minor #3): glibc 튜너블·malloc 디버그 env 도 호스트 docker CLI 에 넘기지 않는다
check("SEC (Task 21 Minor #3): GLIBC_TUNABLES and MALLOC_* denied (case-insensitive), MALLOCX_ / APP_MALLOC_X allowed",
      [_cfg.is_env_key_allowed(k) for k in ("GLIBC_TUNABLES", "MALLOC_CHECK_", "MALLOC_ARENA_MAX", "malloc_perturb_", "MALLOCX_MODE", "APP_MALLOC_X")],
      [False, False, False, False, True, True])
# final review #5: 리졸버(RES_OPTIONS·LOCALDOMAIN·HOSTALIASES)·자격 도우미(AWS_*·GOOGLE_*·AZURE_*)·스크립트 도우미(PERL5OPT·RUBYOPT)·ZDOTDIR
check("SEC (final #5): resolver / credential-helper / script-helper / zsh env keys denied (case-insensitive); RESULT_X·AWSX allowed",
      [_cfg.is_env_key_allowed(k) for k in ("RES_OPTIONS", "LOCALDOMAIN", "HOSTALIASES", "AWS_ACCESS_KEY_ID", "AWS_PROFILE", "GOOGLE_APPLICATION_CREDENTIALS",
                                            "AZURE_CLIENT_SECRET", "PERL5OPT", "RUBYOPT", "ZDOTDIR", "aws_region", "RESULT_X", "AWSX")],
      [False] * 11 + [True, True])
check("SEC (fix wave F1): checked_via — env via of a denied key → None, allowed key keeps env, non-env via untouched",
      _safe(lambda: [_cfg.checked_via(_rreg.by_id("plain_java17")(), s, k) for s, k in
                     (({"kind": "sysenv"}, "DOCKER_HOST"), ({"kind": "sysenv"}, "SYNC_PERIOD_MS"), ({"kind": "sysenv"}, "http_proxy"),
                      ({"kind": "sysprop"}, "DOCKER_HOST"))]),
      [None, "env", None, "jvm_sysprop"])
from common_lib.coverage_tools import validate_jvm_props as _t9_vjp  # noqa: E402
check("SEC (4c Task 9): agent test switches (bbtg.agent.test.*) cannot be set by a -D override — checked_via → None, validate_jvm_props rejects",
      (_safe(lambda: [_cfg.checked_via(_rreg.by_id("plain_java17")(), s, k) for s, k in
                      (({"kind": "sysprop"}, "bbtg.agent.test.fail-cron"), ({"kind": "property_source"}, "BBTG.Agent.Test.fail-transform"),
                       ({"kind": "sysprop"}, "bbtg.agent.tester"))]),
       len(_t9_vjp({"bbtg.agent.test.fail-cron": "c4j-pre"}, "T1")), len(_t9_vjp({"export.cron": "x"}, "T1"))),
      ([None, None, "jvm_sysprop"], 1, 0))
_ov_src = {p.name: p.read_text(encoding="utf-8") for p in sorted((_REPO / "skills").rglob("*.py")) if p.name != "selftest.py"}
check("SEC (fix wave F1): adapter.override_via is called only from config_sources.checked_via (single denylist entry point)",
      sorted("%s:%d" % (n, t.count(".override_via(")) for n, t in _ov_src.items() if ".override_via(" in t), ["config_sources.py:1"])
_sl_src = (_REPO / "skills/generate-scheduled-tests/templates/ScheduledLauncher.java").read_text(encoding="utf-8")
_jp = re.search(r"ENV_KEY_DENY_PREFIXES\s*=\s*\{([^}]*)\}", _sl_src)
_jn = re.search(r"ENV_KEY_DENY_NAMES\s*=\s*(?:java\.util\.Set\.of|J8\.setOf)\(([^)]*)\)", _sl_src)   # 4d: J8.setOf (Java 8)
check("SEC parity: Java ENV_KEY_DENY_* == Python config_sources",
      (re.findall(r'"([^"]+)"', _jp.group(1)) if _jp else None, sorted(re.findall(r'"([^"]+)"', _jn.group(1))) if _jn else None),
      (list(_cfg.ENV_KEY_DENY_PREFIXES), sorted(_cfg.ENV_KEY_DENY_NAMES)))

check("REQ-524b: unresolved_overrides fails closed on a via the batch runner cannot apply (env)",
      [r.split(":")[0] for r in _cfg.unresolved_overrides([{"key": "LEDGER_DB_URL", "role": "db_url", "via": "env"},
                                                          {"key": "a.db.url", "role": "db_url", "via": "jvm_sysprop"}], {"db_url": "jdbc:x"}, "j")],
      ["override_unverified"])
check("REQ-524b: F2 scan without sysenv — getenv keys unused, getenv default literal stays hardcoded",
      _safe(lambda: ([s["kind"] for s in _cfg.scan(_scan(_env_app), sysenv=False)["sources"]],
                     [h["url"] for h in _cfg.scan(_scan(_env_app), sysenv=False)["hardcoded_jdbc"]],
                     _cfg.keys_used([_scan(_env_app).classes["e.E"]], sysenv=False))),
      (["sysprop"], ["jdbc:mysql://localhost:3306/l"], ["ledger.cron"]))
# trace_java_expr (REQ-514d·515b)
_TR_CLASS = ('public class T {\n  @Value("${f.delay:3000}") long fieldDelay;\n  @Autowired Environment env;\n'
             '  private final Properties props = new Properties();\n'
             '  void init() throws Exception { try (InputStream in = T.class.getClassLoader().getResourceAsStream("timing.properties")) { props.load(in); } }\n'
             '  long computeDelay() { return 1; }\n')
_TR_METHOD = ('  void start() {\n'
              '    long a = Long.getLong("a.delay", 5000L);\n'
              '    int b = Integer.getInteger("b.period", 60);\n'
              '    String c = System.getProperty("c.delay", "1500");\n'
              '    String d = Optional.ofNullable(System.getenv("D_DELAY")).orElse("2500");\n'
              '    String e = props.getProperty("e.period", "7000");\n'
              '    long f = Long.parseLong(System.getProperty("f.period", "9000"));\n'
              '    Duration g = Duration.ofMillis(Long.getLong("g.delay", 4000L));\n'
              '    long h = Long.parseLong(env.getProperty("h.delay", "800"));\n'
              '    long x = computeDelay();\n    long y = a;\n  }\n')
_TR_FULL = _TR_CLASS + _TR_METHOD + "}\n"
_tr = lambda e: _safe(lambda: _cfg.trace_java_expr(_TR_METHOD, _TR_FULL, e))  # noqa: E731
_trs = lambda k, key, d: {"kind": "source", "source": {"kind": k}, "key": key, "default": d, "format": "ms"}  # noqa: E731
check("REQ-515b: trace Long.getLong / Integer.getInteger / System.getProperty / getenv+orElse / props.getProperty / parseLong wrapper / Duration.ofMillis",
      [_tr(v) for v in ("a", "b", "c", "d", "e", "f", "g")],
      [_trs("sysprop", "a.delay", 5000), _trs("sysprop", "b.period", 60), _trs("sysprop", "c.delay", 1500), _trs("sysenv", "D_DELAY", 2500),
       {"kind": "source", "source": {"kind": "classpath_file", "file": "timing.properties"}, "key": "e.period", "default": 7000, "format": "ms"},
       _trs("sysprop", "f.period", 9000), _trs("sysprop", "g.delay", 4000)])
check("REQ-514d: trace @Value field / Environment.getProperty → boot_property, literal → ms",
      [_tr("fieldDelay"), _tr("h"), _tr("5_000L"), _tr("Duration.ofMillis(250)"), _tr('Long.getLong("inline.k")')],
      [_trs("boot_property", "f.delay", 3000), _trs("boot_property", "h.delay", 800), {"kind": "literal", "ms": 5000, "format": "ms"}, {"kind": "literal", "ms": 250, "format": "ms"},
       _trs("sysprop", "inline.k", None)])
check("REQ-515b: Duration.parse unwrap records format iso_duration, others ms",
      [(_tr(v) or {}).get("format") for v in ('Duration.parse(System.getProperty("p.k", "PT5S"))', "c", "a", "5_000L")],
      ["iso_duration", "ms", "ms", "ms"])
check("REQ-515b: Duration.parse ISO default → ms value", (_tr('Duration.parse(System.getProperty("p.k", "PT5S"))') or {}).get("default"), 5000)
_TR_OTHER = ('public class T2 {\n  void other() { long z = Long.getLong("wrong.k", 1L); }\n  long zf = 7L;\n'
             '  void start() { ses.schedule(r, z, MS); ses.schedule(r, zf, MS); ses.schedule(r, this.tf, MS); }\n'
             '  void init() { this.tf = Long.getLong("tf.k", 9L); }\n}\n')
_TR_M2 = "  void start() { ses.schedule(r, z, MS); ses.schedule(r, zf, MS); ses.schedule(r, this.tf, MS); }\n"
check("REQ-515b: class-scope assignment = field declarations only (other methods' locals ignored)",
      [_safe(lambda v=v: _cfg.trace_java_expr(_TR_M2, _TR_OTHER, v)) for v in ("z", "zf", "this.tf")],
      [None, {"kind": "literal", "ms": 7, "format": "ms"},
       {"kind": "source", "source": {"kind": "sysprop"}, "key": "tf.k", "default": 9, "format": "ms"}])
check("REQ-515b: trace unknown expression → None",
      [_tr(v) for v in ("x", "computeDelay()", "a + b", "missingVar", "y")], [None, None, None, None, None])

# local override (REQ-521)
_lo_app = _tmp_app({
    "src/main/java/l/Strict.java": 'package l;\n@Configuration\npublic class Strict {\n  @Bean public static PropertySourcesPlaceholderConfigurer p() {\n'
                                   '    PropertySourcesPlaceholderConfigurer c = new PropertySourcesPlaceholderConfigurer();\n'
                                   '    c.setLocation(new ClassPathResource("strict.properties"));\n    c.setLocalOverride(true);\n    return c; } }\n',
    "src/main/java/l/Loose.java": 'package l;\n@Configuration\npublic class Loose {\n  @Bean public static PropertySourcesPlaceholderConfigurer p() {\n'
                                  '    PropertySourcesPlaceholderConfigurer c = new PropertySourcesPlaceholderConfigurer();\n'
                                  '    c.setLocations(new ClassPathResource("loose.properties"));\n    c.setLocalOverride(false);\n    return c; } }\n',
    "src/main/resources/ctx-lo.xml": '<beans><context:property-placeholder location="classpath:x.properties, classpath:/y.properties" local-override="true"/></beans>\n',
    "src/main/resources/ctx-plain.xml": '<beans><context:property-placeholder location="classpath:z.properties"/></beans>\n'})
check("REQ-521: local_override detected (JavaConfig setLocalOverride(true), XML local-override=\"true\")",
      _safe(lambda: _cfg.local_override(_scan(_lo_app))), ["strict.properties", "x.properties", "y.properties"])
check("REQ-521: local_override — 4a fixture strictExport", _safe(lambda: _cfg.local_override(_scan(_FX_PLAIN))), ["strict.properties"])

# readiness_kinds (REQ-520b)
_NB_READY = ("log_marker", "agent_marker", "listen_port", "db_write", "log_literal")
check("REQ-520b: readiness_kinds boot/spring/plain",
      [_safe(lambda a=a: _rreg.by_id(a)().readiness_kinds()) for a in ("boot3", "spring6", "plain_java17")], [("started_log",), _NB_READY, _NB_READY])
check("REQ-520b: startup_signal removed from the adapter contract", [hasattr(c, "startup_signal") for c in _rreg.ADAPTERS], [False] * len(_rreg.ADAPTERS))


# resident_main (REQ-520a)
def _rm(adapter_id, root, entry):
    try:
        r = _rreg.by_id(adapter_id)().resident_main(_scan(root), entry)
        return r.to_json() if r is not None else None
    except _Amb as exc:
        return ("AmbiguousMain", exc.candidates)
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, exc)


_SFB_CFG = ('package s;\n@Configuration\npublic class SchedCfg { @Bean public SchedulerFactoryBean sched() { return new SchedulerFactoryBean(); } }\n')
_sp_files = {
    "src/main/java/s/SchedCfg.java": _SFB_CFG,
    "src/main/java/s/RootCfg.java": 'package s;\n@Configuration\n@Import({SchedCfg.class})\npublic class RootCfg { }\n',
    "src/main/java/s/OtherCfg.java": 'package s;\n@Configuration\npublic class OtherCfg { }\n',
    "src/main/java/s/AppMain.java": 'package s;\npublic class AppMain { public static void main(String[] args) throws Exception {\n'
                                    '  new AnnotationConfigApplicationContext(RootCfg.class); Thread.currentThread().join(); } }\n',
    "src/main/java/s/OtherMain.java": 'package s;\npublic class OtherMain { public static void main(String[] args) { new AnnotationConfigApplicationContext(OtherCfg.class); } }\n',
    "src/main/java/s/RunnerMain.java": 'package s;\nimport org.springframework.batch.core.launch.support.CommandLineJobRunner;\n'
                                       'public class RunnerMain { public static void main(String[] args) throws Exception {\n'
                                       '  new AnnotationConfigApplicationContext(SchedCfg.class); CommandLineJobRunner.main(args); } }\n',
    "src/main/java/s/XmlMain.java": 'package s;\npublic class XmlMain { public static void main(String[] args) { new ClassPathXmlApplicationContext("root.xml"); } }\n',
    "src/main/resources/root.xml": '<beans><import resource="classpath:sched/quartz.xml"/></beans>\n',
    "src/main/resources/sched/quartz.xml": '<beans><bean id="xs" class="org.springframework.scheduling.quartz.SchedulerFactoryBean"/></beans>\n'}
_sp_app = _tmp_app(_sp_files)
check("REQ-520a: resident_main spring picks context main containing SchedulerFactoryBean config; excludes CommandLineJobRunner",
      [_rm("spring6", _sp_app, {"config_class": "s.SchedCfg"}), _rm("spring6", _sp_app, {"xml": "sched/quartz.xml"})],
      [{"main": "s.AppMain", "style": "annotation_context", "args_format": ""}, {"main": "s.XmlMain", "style": "xml_context", "args_format": ""}])
check("REQ-520a: resident_main spring — fixture spring-quartz-plain (@Import·@ImportResource)",
      [_rm("spring6", _REPO / "tests/spring-quartz-plain", {"config_class": "com.example.sq.SettleQuartzConfig"}),
       _rm("spring6", _REPO / "tests/spring-quartz-plain", {"xml": "quartz-archive.xml"})],
      [{"main": "com.example.sq.QuartzApp", "style": "annotation_context", "args_format": ""}] * 2)
_pl_files = {
    "src/main/java/p/PMain.java": 'package p;\npublic class PMain { public static void main(String[] args) {\n'
                                  '  ScheduledExecutorService ses = Executors.newScheduledThreadPool(1);\n  ses.schedule(() -> {}, 5, TimeUnit.SECONDS); } }\n',
    "src/main/java/p/Sched.java": 'package p;\npublic class Sched { void start() { new Timer().schedule(new T(), 1000L); } }\n',
    "src/main/java/p/Boot.java": 'package p;\npublic class Boot { public static void main(String[] args) { new Sched().start(); } }\n',
    "src/main/java/p/Idle.java": 'package p;\npublic class Idle { public static void main(String[] args) { System.out.println("idle"); } }\n'}
_pl_app = _tmp_app(_pl_files)
check("REQ-520a: resident_main plain picks main calling registration (1 level)",
      [_rm("plain_java17", _pl_app, {"task": {"site": {"class": "p.PMain", "method": "main"}}}),
       _rm("plain_java17", _pl_app, {"site": {"class": "p.Sched", "method": "start"}}),
       _rm("plain_java17", _REPO / "tests/java-quartz", {"quartz": {"site": {"class": "com.example.jq.QuartzMain", "method": "main"}}})],
      [{"main": "p.PMain", "style": "plain", "args_format": ""}, {"main": "p.Boot", "style": "plain", "args_format": ""},
       {"main": "com.example.jq.QuartzMain", "style": "plain", "args_format": ""}])
_sp_two = _tmp_app(dict(_sp_files, **{"src/main/java/s/AppMain2.java": 'package s;\npublic class AppMain2 { public static void main(String[] args) {\n'
                                                                      '  new AnnotationConfigApplicationContext(SchedCfg.class); } }\n'}))
_pl_two = _tmp_app(dict(_pl_files, **{"src/main/java/p/Boot2.java": 'package p;\npublic class Boot2 { public static void main(String[] args) { Sched s = new Sched(); s.start(); } }\n'}))
check("REQ-520a: resident_main two candidates → raises AmbiguousMain",
      [_rm("spring6", _sp_two, {"config_class": "s.SchedCfg"}), _rm("plain_java17", _pl_two, {"site": {"class": "p.Sched", "method": "start"}})],
      [("AmbiguousMain", ["s.AppMain", "s.AppMain2"]), ("AmbiguousMain", ["p.Boot", "p.Boot2"])])
check("REQ-520a: resident_main no candidate → None",
      [_rm("spring6", _sp_app, {"config_class": "s.Nope"}), _rm("spring6", _sp_app, {"xml": "nope.xml"}),
       _rm("plain_java17", _pl_app, {"site": {"class": "p.Sched", "method": "stop"}}), _rm("boot3", _sp_app, {"config_class": "s.SchedCfg"})],
      [None, None, None, None])
from common_lib.runtime_adapters import lint as _lint6  # noqa: E402
check("REQ-580b: lint targets include quartz_props.py (runtime·forms)",
      ("skills/common_lib/quartz_props.py" in _lint6.RUNTIME_TARGETS, "skills/common_lib/quartz_props.py" in _lint6.FORMS_TARGETS), (True, True))
check("REQ-580b: forms lint tokens — lowercase single word (schedule) excluded, API names kept",
      [t in _lint6.forms_tokens() for t in ("schedule", "scheduleAtFixedRate", "SchedulerFactoryBean", "org.springframework.scheduling.quartz")],
      [False, True, True, True])



# ─── 4b Task 7: readiness 선택·설정 파일 + agent 계획·직렬화 (spec §4.3·§4.4·§7.1·§9.1) ───
from common_lib import readiness as _rd  # noqa: E402
from common_lib import agent_plan as _ap  # noqa: E402
from common_lib import forms as _forms7  # noqa: E402

_T7_SEL = "com.example.exec.PollService#start@1"
_T7_SITE = {"class": "com.example.exec.PollService", "method": "start", "line": 42, "ordinal": 1}
_T7_EXEC = {"kind": "executor_task", "name": _T7_SEL, "trigger": {"kind": "executor.hardcoded"}, "task": {"site": dict(_T7_SITE)}}
_T7_FIRE_AGENT = _ap.plan(_T7_EXEC, [])
check("REQ-533b: plan hardcoded executor → agent fire site",
      _T7_FIRE_AGENT,
      {"sites": [{"id": "executor:PollService#start:42", "class": "com.example.exec.PollService", "method": "start", "line": 42,
                  "action": "fire", "role": "target"}], "quartz": []})
_T7_QRAM = {"kind": "quartz_job", "name": "purgeScheduler/purge.purgeJob", "trigger": {"kind": "quartz.ram"},
            "quartz": {"sched_name": "purgeScheduler", "job_key": "purge.purgeJob", "cron": "0 0 3 * * ?", "cron_property": None}, "overrides": []}
check("REQ-531d: plan hardcoded RAM quartz → quartz fire with sched (JDBC·config cron·schedule override → None)",
      [_ap.plan(_T7_QRAM, []),
       _ap.plan(dict(_T7_QRAM, trigger={"kind": "quartz.jdbc"}), []),
       _ap.plan(dict(_T7_QRAM, quartz=dict(_T7_QRAM["quartz"], cron_property="purge.cron")), []),
       _ap.plan(dict(_T7_QRAM, overrides=[{"key": "purge.delay", "role": "schedule"}]), []),
       _ap.plan(dict(_T7_QRAM, quartz=dict(_T7_QRAM["quartz"], job_key={"group": "purge", "name": "purgeJob"})), [])],
      [{"sites": [], "quartz": [{"sched": "purgeScheduler", "fire": ["purge.purgeJob"], "pause": []}]}, None, None, None,
       {"sites": [], "quartz": [{"sched": "purgeScheduler", "fire": ["purge.purgeJob"], "pause": []}]}])
_T7_EXT = dict(_T7_EXEC, trigger={"kind": "executor.externalized"})
_T7_COHAB = [
    {"name": "com.example.exec.ZetaTimer#init@1", "via": "agent", "trigger_kind": "timer.hardcoded",
     "site": {"class": "com.example.exec.ZetaTimer", "method": "init", "line": 12}},
    {"name": "com.example.exec.AuditTimer#init@2", "via": "agent", "trigger_kind": "timer.hardcoded",
     "site": {"class": "com.example.exec.AuditTimer", "method": "init", "line": 31}},
    {"name": "com.example.exec.AuditTimer#init@1", "via": "agent", "trigger_kind": "timer.hardcoded",
     "site": {"class": "com.example.exec.AuditTimer", "method": "init", "line": 30}},
    {"name": "com.example.exec.Cfg#tick", "via": "override", "site": {"class": "com.example.exec.Cfg", "method": "tick", "line": 9}},
    {"name": "com.example.exec.Loop#run", "via": "none"},
    {"name": "reportScheduler/reports.cleanup", "via": "agent", "quartz": {"sched_name": "reportScheduler", "job_key": "reports.cleanup"}},
    {"name": "otherSched/o.audit", "via": "agent", "quartz": {"sched_name": "otherSched", "job_key": "o.audit"}},
    {"name": "reportScheduler/reports.audit", "via": "agent", "quartz": {"sched_name": "reportScheduler", "job_key": "reports.audit"}},
]
_t7_mix = _ap.plan(_T7_EXT, _T7_COHAB)
check("REQ-542a: plan externalized target + agent-only cohabitant → agent with suppress (sites sorted, per-scheduler pause list)",
      _t7_mix,
      {"sites": [{"id": "timer:AuditTimer#init:30", "class": "com.example.exec.AuditTimer", "method": "init", "line": 30, "action": "suppress",
                  "role": "cohabitant", "of": "com.example.exec.AuditTimer#init@1"},
                 {"id": "timer:AuditTimer#init:31", "class": "com.example.exec.AuditTimer", "method": "init", "line": 31, "action": "suppress",
                  "role": "cohabitant", "of": "com.example.exec.AuditTimer#init@2"},
                 {"id": "timer:ZetaTimer#init:12", "class": "com.example.exec.ZetaTimer", "method": "init", "line": 12, "action": "suppress",
                  "role": "cohabitant", "of": "com.example.exec.ZetaTimer#init@1"}],
       "quartz": [{"sched": "reportScheduler", "fire": [], "pause": ["reports.cleanup", "reports.audit"]},
                  {"sched": "otherSched", "fire": [], "pause": ["o.audit"]}]})
check("REQ-542a: plan externalized target + override-only cohabitants → None",
      [_ap.plan(_T7_EXT, [c for c in _T7_COHAB if c["via"] != "agent"]), _ap.plan(_T7_EXT, [])], [None, None])
try:
    _ap.plan(_T7_EXT, [{"name": "x", "via": "agent"}])
    _t7_bad = "no error"
except ValueError:
    _t7_bad = "ValueError"
check("REQ-542a: cohabitant via agent without site/quartz → ValueError (fail closed)", _t7_bad, "ValueError")

_T7_GOLDEN_1 = (
    "version=1\n"
    "site.1.id=executor:PollService#start:42\n"
    "site.1.class=com.example.exec.PollService\n"
    "site.1.method=start\n"
    "site.1.line=42\n"
    "site.1.action=fire\n"
    "site.1.period_ms=\n"
    "quartz.1.sched=reportScheduler\n"
    "quartz.1.fire=reports.dailyReport\n"
    "quartz.1.pause=reports.cleanup,reports.audit\n")
_T7_AGENT_2 = {
    "sites": [{"id": "timer:AuditTimer#init:30", "class": "com.example.exec.AuditTimer", "method": "init", "line": 30, "action": "fire", "role": "target"},
              {"id": "timer:AuditTimer#init:31", "class": "com.example.exec.AuditTimer", "method": "init", "line": 31, "action": "suppress",
               "role": "cohabitant", "of": "com.example.exec.AuditTimer#init@2"},
              {"id": "executor:Other$Inner#go:7", "class": "com.example.exec.Other$Inner", "method": "go", "line": 7, "action": "suppress",
               "role": "cohabitant", "of": "com.example.exec.Other$Inner#go@1"}],
    "quartz": [{"sched": "alphaSched", "fire": ["a.aJob"], "pause": []},
               {"sched": "betaSched", "fire": [], "pause": ["b.bJob", "b.cJob"]}]}
_T7_GOLDEN_2 = (
    "version=1\n"
    "site.1.id=timer:AuditTimer#init:30\n"
    "site.1.class=com.example.exec.AuditTimer\n"
    "site.1.method=init\n"
    "site.1.line=30\n"
    "site.1.action=fire\n"
    "site.1.period_ms=2000\n"
    "site.2.id=timer:AuditTimer#init:31\n"
    "site.2.class=com.example.exec.AuditTimer\n"
    "site.2.method=init\n"
    "site.2.line=31\n"
    "site.2.action=fire\n"
    "site.2.period_ms=2000\n"
    "site.3.id=executor:Other$Inner#go:7\n"
    "site.3.class=com.example.exec.Other$Inner\n"
    "site.3.method=go\n"
    "site.3.line=7\n"
    "site.3.action=suppress\n"
    "site.3.period_ms=\n"
    "quartz.1.sched=alphaSched\n"
    "quartz.1.fire=a.aJob\n"
    "quartz.1.pause=\n"
    "quartz.2.sched=betaSched\n"
    "quartz.2.fire=\n"
    "quartz.2.pause=b.bJob,b.cJob\n")
_T7_AGENT_1 = {"sites": _T7_FIRE_AGENT["sites"],
               "quartz": [{"sched": "reportScheduler", "fire": ["reports.dailyReport"], "pause": ["reports.cleanup", "reports.audit"]}]}
check("REQ-552b: serialize byte-exact golden",
      [_ap.serialize(_T7_AGENT_1), _ap.serialize(_T7_AGENT_2, period_ms=2000, fire_sites=("timer:AuditTimer#init:31",))],
      [_T7_GOLDEN_1, _T7_GOLDEN_2])


def _t7_java_patterns() -> dict:
    """AgentConfig.java 의 Pattern.compile 문자열 (Java 문자열 이스케이프 \\\\ → \\)."""
    src = (_REPO / "skills/run-scheduled-job/agent/src/io/bbtg/agent/impl/AgentConfig.java").read_text(encoding="utf-8")
    return {m.group(1): m.group(2).replace("\\\\", "\\") for m in re.finditer(r'Pattern (\w+) = Pattern\.compile\("((?:[^"\\]|\\.)*)"\)', src)}


def _t7_java_like_parse(text: str):
    """AgentConfig.parse 의 키·값 규칙을 Python 으로 재현 — 골든이 Java 파서를 통과하는지(키 분류·필수 값·JobKey 형식)."""
    sites, quartz, version = {}, {}, None
    for line in text.splitlines():
        key, _sep, value = line.partition("=")
        assert _ap.KEY_RE.fullmatch(key) and _ap.VALUE_RE.fullmatch(value), line
        sm, qm = _ap.SITE_KEY_RE.fullmatch(key), _ap.QUARTZ_KEY_RE.fullmatch(key)
        if key == "version":
            version = value
        elif sm:
            sites.setdefault(int(sm.group(1)), {})[sm.group(2)] = value
        elif qm:
            quartz.setdefault(int(qm.group(1)), {})[qm.group(2)] = value
        else:
            raise AssertionError("unknown key " + key)
    assert version == "1"
    for f in sites.values():
        assert all(f.get(k) for k in ("id", "class", "method", "line", "action")) and int(f["line"]) > 0 and f["action"] in ("fire", "suppress")
        assert f.get("period_ms", "") == "" or int(f["period_ms"]) > 0
    for f in quartz.values():
        assert f.get("sched")
        for k in ("fire", "pause"):
            for jk in filter(None, f.get(k, "").split(",")):
                assert 0 < jk.find(".") < len(jk) - 1, jk
    return len(sites), len(quartz)


_t7_jp = _t7_java_patterns()
# 4c Task 9: Java AgentConfig 가 v2(expr·clock.*·키별 문자 집합)를 읽는다 — v2 필드 집합 그대로, ID·EXPR·CLOCK_* 까지 대조한다(Ruling T5-a).
check("REQ-552b: serializer regexes equal AgentConfig.java (KEY, VALUE, ID, EXPR, CLOCK_TARGET, CLOCK_ZONE, SITE_KEY, QUARTZ_KEY, CLOCK_KEY)",
      [_t7_jp.get(n) for n in ("KEY", "VALUE", "ID", "EXPR", "CLOCK_TARGET", "CLOCK_ZONE", "SITE_KEY", "QUARTZ_KEY", "CLOCK_KEY")],
      [_ap.KEY_RE.pattern, _ap.VALUE_RE.pattern, _ap.ID_RE.pattern, _ap.EXPR_RE.pattern, _ap.CLOCK_TARGET_RE.pattern, _ap.CLOCK_ZONE_RE.pattern,
       _ap.SITE_KEY_RE.pattern, _ap.QUARTZ_KEY_RE.pattern, _ap.CLOCK_KEY_RE.pattern])
_t9_cc = (_REPO / "skills/run-scheduled-job/agent/src/io/bbtg/agent/impl/CronControl.java")
_t9_lead = re.search(r"static final long CRONUTILS_FIRE_LEAD_MS = (\d+)L;", _t9_cc.read_text(encoding="utf-8")) if _t9_cc.is_file() else None
check("REQ-534b: CRONUTILS_FIRE_LEAD_MS equals Java CronControl constant (R-3)",
      (int(_t9_lead.group(1)) if _t9_lead else None), _ap.CRONUTILS_FIRE_LEAD_MS)
check("REQ-552b: golden strings pass AgentConfig parse rules", [_t7_java_like_parse(_T7_GOLDEN_1), _t7_java_like_parse(_T7_GOLDEN_2)], [(1, 1), (3, 2)])


def _t7_raises(fn):
    try:
        fn()
        return "no error"
    except ValueError as exc:
        return type(exc).__name__


check("REQ-552b: serialize rejects charset (space JobKey/id, bad JobKey, unknown fire_site, bad period/line/action)",
      [_t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [{"sched": "s", "fire": ["grp.my job"], "pause": []}]})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T7_FIRE_AGENT["sites"][0], id="executor:Poll Service#start:42")], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [{"sched": "s", "fire": ["nodot"], "pause": []}]})),
       _t7_raises(lambda: _ap.serialize(_T7_FIRE_AGENT, fire_sites=("nope",))),
       _t7_raises(lambda: _ap.serialize(_T7_FIRE_AGENT, period_ms=0)),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T7_FIRE_AGENT["sites"][0], line="42")], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T7_FIRE_AGENT["sites"][0], action="pause")], "quartz": []}))],
      ["ValueError"] * 7)

# readiness ─ 우선순위 ①~⑤ (하나씩 지우며)
_t7_proj = _tmp_app({})
_rd.update(_t7_proj, _T7_SEL, marker="poller ready marker")
_T7_ENTRY = dict(_T7_EXEC, agent=_T7_FIRE_AGENT)
_T7_FACTS = {"agent": True, "listen_port": 8085, "quartz_jdbc": {"sched": "s1", "group": "g", "name": "t", "prefix": "QRTZ_"},
             "log_literal": "scheduler started for poll {}"}
_t7_kinds = []
_t7_kinds.append(_rd.select(_T7_ENTRY, _t7_proj, _T7_FACTS))
_t7_noset = _tmp_app({})
_t7_kinds.append(_rd.select(_T7_ENTRY, _t7_noset, _T7_FACTS))
_t7_kinds.append(_rd.select(_T7_ENTRY, _t7_noset, dict(_T7_FACTS, agent=False)))
_t7_kinds.append(_rd.select(_T7_ENTRY, _t7_noset, dict(_T7_FACTS, agent=False, listen_port=None)))
_t7_kinds.append(_rd.select(_T7_ENTRY, _t7_noset, dict(_T7_FACTS, agent=False, listen_port=None, quartz_jdbc=None)))
check("REQ-520b: select priority marker>agent>port>db_write>log_literal",
      [(r or {}).get("kind") for r in _t7_kinds], ["log_marker", "agent_marker", "listen_port", "db_write", "log_literal"])
check("REQ-520b: select values/sources/defaults (literal cut at placeholder)",
      [((r or {}).get("value"), (r or {}).get("source"), (r or {}).get("timeout_s"), (r or {}).get("fire_lead_s")) for r in _t7_kinds],
      [("poller ready marker", ".bbtg/forms-readiness.json", 120, 30),
       ("BBTG_AGENT applied site=executor:PollService#start:42 action=fire", "agent", 120, 30),
       (8085, "main", 120, 30),
       ({"sched": "s1", "group": "g", "name": "t", "prefix": "QRTZ_"}, "quartz_jdbc", 120, 30),
       ("scheduler started for poll ", "main", 120, 30)])
check("REQ-520c: no signal → None (also literal shorter than 8 chars before placeholder)",
      [_rd.select(_T7_ENTRY, _t7_noset, {"agent": False, "listen_port": None, "quartz_jdbc": None, "log_literal": None}),
       _rd.select(_T7_ENTRY, _t7_noset, {"agent": False, "log_literal": "tick %d done"}),
       _rd.select(_T7_ENTRY, _t7_noset, {})],
      [None, None, None])
_rd.update(_t7_proj, _T7_SEL, timeout_s=300, fire_lead_s=45)
check("REQ-520b: update merges fields; timeout/fire_lead flow into select; other selector untouched",
      (_rd.load(_t7_proj)["entries"][_T7_SEL], {k: v for k, v in _rd.select(_T7_ENTRY, _t7_proj, _T7_FACTS).items() if k != "value"},
       _rd.select(dict(_T7_ENTRY, name="other"), _t7_proj, _T7_FACTS)["kind"]),
      ({"marker": "poller ready marker", "timeout_s": 300, "fire_lead_s": 45},
       {"kind": "log_marker", "source": ".bbtg/forms-readiness.json", "timeout_s": 300, "fire_lead_s": 45}, "agent_marker"))
_T7_QJ = dict(_T7_QRAM, quartz=dict(_T7_QRAM["quartz"], cron_property="purge.cron"),
              cohabitants=[{"name": "purgeScheduler/purge.other", "via": "agent", "quartz": {"sched_name": "purgeScheduler", "job_key": "purge.other"}}])
_T7_QJ["agent"] = _ap.plan(_T7_QJ, _T7_QJ["cohabitants"])
check("REQ-520b: agent pause-only target → readiness not agent_marker",
      (_T7_QJ["agent"], _ap.fires_target(_T7_QJ["agent"]),
       _rd.select(_T7_QJ, _t7_noset, {"agent": _ap.fires_target(_T7_QJ["agent"]), "log_literal": "quartz app context started"})["kind"],
       _ap.fires_target(_T7_FIRE_AGENT), _ap.fires_target(_ap.plan(_T7_QRAM, [])), _ap.fires_target(None)),
      ({"sites": [], "quartz": [{"sched": "purgeScheduler", "fire": [], "pause": ["purge.other"]}]}, False, "log_literal", True, True, False))
check("REQ-531d: agent_marker value for quartz fire = quartz signal line",
      _rd.select(dict(_T7_QRAM, agent=_ap.plan(_T7_QRAM, [])), _t7_noset, {"agent": True})["value"],
      "BBTG_AGENT quartz sched=purgeScheduler action=fire keys=purge.purgeJob result=ok")


def _t7_cfg_error(body) -> str:
    proj = _tmp_app({})
    (proj / ".bbtg").mkdir(parents=True, exist_ok=True)
    (proj / ".bbtg" / "forms-readiness.json").write_text(body if isinstance(body, str) else json.dumps(body), encoding="utf-8")
    try:
        _rd.load(proj)
        return "loaded"
    except _rd.ReadinessConfigError:
        return "ReadinessConfigError"


check("REQ-520b: corrupt readiness file → ReadinessConfigError (bad JSON, unknown keys, bad version, non-object)",
      [_t7_cfg_error("{not json"), _t7_cfg_error({"version": 1, "entries": {}, "extra": 1}),
       _t7_cfg_error({"version": 1, "entries": {"a": {"marker": "x", "colour": "red"}}}), _t7_cfg_error({"version": 2, "entries": {}}),
       _t7_cfg_error({"version": 1, "entries": []}), _t7_cfg_error({"version": 1, "entries": {"a": {"marker": ""}}}), _t7_cfg_error([]),
       _t7_cfg_error({"version": 1, "entries": {"a": {"marker": "ok marker", "timeout_s": None, "fire_lead_s": None}}})],
      ["ReadinessConfigError"] * 7 + ["loaded"])
check("REQ-520b: out-of-range timeout → ReadinessConfigError (file and update)",
      [_t7_cfg_error({"version": 1, "entries": {"a": {"timeout_s": 9}}}), _t7_cfg_error({"version": 1, "entries": {"a": {"timeout_s": 601}}}),
       _t7_cfg_error({"version": 1, "entries": {"a": {"timeout_s": True}}}), _t7_cfg_error({"version": 1, "entries": {"a": {"fire_lead_s": 4}}}),
       _t7_cfg_error({"version": 1, "entries": {"a": {"fire_lead_s": 301}}}), _t7_cfg_error({"version": 1, "entries": {"a": {"timeout_s": 10, "fire_lead_s": 300}}})],
      ["ReadinessConfigError"] * 5 + ["loaded"])
_t7_before = (_t7_proj / ".bbtg" / "forms-readiness.json").read_text(encoding="utf-8")
try:
    _rd.update(_t7_proj, _T7_SEL, timeout_s=700)
    _t7_r = "no error"
except _rd.ReadinessConfigError:
    _t7_r = "ReadinessConfigError"
check("REQ-520b: update out-of-range → ReadinessConfigError, file unchanged",
      (_t7_r, (_t7_proj / ".bbtg" / "forms-readiness.json").read_text(encoding="utf-8") == _t7_before), ("ReadinessConfigError", True))


def _t7_inject(attr_owner, attr, replacement):
    saved = getattr(attr_owner, attr)
    setattr(attr_owner, attr, replacement)
    try:
        _rd.update(_t7_proj, _T7_SEL, marker="changed marker")
        outcome = "no error"
    except RuntimeError:
        outcome = "RuntimeError"
    finally:
        setattr(attr_owner, attr, saved)
    files = sorted(p.name for p in (_t7_proj / ".bbtg").iterdir())
    return outcome, (_t7_proj / ".bbtg" / "forms-readiness.json").read_text(encoding="utf-8") == _t7_before, files


def _t7_boom(*_a, **_k):
    raise RuntimeError("injected")


_t7_replaced = []
_t7_real_replace = _rd.os.replace


def _t7_spy_replace(src, dst):
    _t7_replaced.append((Path(src).parent == Path(dst).parent, Path(dst).name))
    return _t7_real_replace(src, dst)


_t7_inj = [_t7_inject(_rd.os, "replace", _t7_boom), _t7_inject(_rd, "_dump", _t7_boom)]
_t7_inject(_rd.os, "replace", _t7_spy_replace)
check("REQ-520b: update is atomic (os.replace target, no partial file)",
      (_t7_inj, _t7_replaced, _rd.load(_t7_proj)["entries"][_T7_SEL]["marker"]),
      ([("RuntimeError", True, ["forms-readiness.json"]), ("RuntimeError", True, ["forms-readiness.json"])],
       [(True, "forms-readiness.json")], "changed marker"))

# agent_plan.reasons ─ -g:none / lambda / charset
_t7_gnone = _tmp_app({"pom.xml": "<project><build><plugins><plugin><artifactId>maven-compiler-plugin</artifactId><configuration>"
                                  "<compilerArgs><arg>-g:none</arg></compilerArgs></configuration></plugin></plugins></build></project>"})
_t7_dbg = _tmp_app({"pom.xml": "<project><configuration><debug>false</debug></configuration></project>"})
_t7_plain = _tmp_app({})
_t7_lambda = dict(_T7_EXEC, task={"site": dict(_T7_SITE, in_lambda=True)})
_t7_charset = dict(_T7_QRAM, quartz=dict(_T7_QRAM["quartz"], job_key="purge.purge job"))
_t7_reasons = [_ap.reasons(_T7_EXEC, _t7_gnone), _ap.reasons(_T7_EXEC, _t7_dbg), _ap.reasons(_t7_lambda, _t7_plain),
               _ap.reasons(_t7_charset, _t7_plain), _ap.reasons(_T7_EXEC, _t7_plain), _ap.reasons(_T7_QRAM, _t7_gnone),
               _ap.reasons(_T7_EXT, _t7_gnone)]
check("REQ-533b: reasons for -g:none / lambda / charset",
      [[r.split(":", 1)[0] + (" lines" if "line numbers" in r else " lambda" if "lambda" in r else " charset" if "charset" in r else "") for r in rs]
       for rs in _t7_reasons],
      [["trigger_unavailable lines"], ["trigger_unavailable lines"], ["trigger_unavailable lambda"], ["trigger_unavailable charset"], [], [], []])
check("REQ-533b: reasons are in the closed prefix set and name the offending value",
      (all(_forms7.check_reason(r) for rs in _t7_reasons for r in rs), "'purge.purge job'" in _t7_reasons[3][0],
       "com.example.exec.PollService#start:42" in _t7_reasons[2][0]),
      (True, True, True))
# fix wave G (task-7 minor): '.' 없는 JobKey·',' 포함 키는 serialize 가 ValueError — reasons 가 먼저 trigger_unavailable: 로 막아야 한다
_t7_badkeys = [dict(_T7_QRAM, quartz=dict(_T7_QRAM["quartz"], job_key=k)) for k in ("purgeJob", ".purge", "purge.", "pu,rge.x")]
check("fix wave G: JobKey not group.name → trigger_unavailable: (agent config job key), named in the reason",
      [[(r.split(":", 1)[0], "job key" in r, repr(k) in r) for r in _ap.reasons(e, _t7_plain)] for e, k in zip(_t7_badkeys, ("purgeJob", ".purge", "purge.", "pu,rge.x"))],
      [[("trigger_unavailable", True, True)]] * 4)
# final review #6: 같은 (class, method, line) 사이트 둘(예: 한 줄의 executor + timer 등록)은 AgentConfig.parse 가 거부한다 — 정적으로 먼저 막는다
_t7_dup_cohab = [{"name": "com.example.exec.PollService#start@2", "via": "agent", "trigger_kind": "timer.hardcoded", "site": dict(_T7_SITE, ordinal=2)},
                 {"name": "com.example.exec.Other#run@1", "via": "agent", "trigger_kind": "executor.hardcoded",
                  "site": {"class": "com.example.exec.Other", "method": "run", "line": 42, "ordinal": 1}}]
_t7_dup = dict(_T7_EXEC, cohabitants=_t7_dup_cohab)
check("REQ-533b(final #6): agent sites sharing (class, method, line) → trigger_unavailable: duplicate agent site, named; distinct frames unaffected",
      ([r for r in _ap.reasons(_t7_dup, _t7_plain) if "duplicate" in r], _ap.reasons(dict(_T7_EXEC, cohabitants=_t7_dup_cohab[1:]), _t7_plain)),
      (["trigger_unavailable: agent config duplicate site — the agent identifies sites by (class, method, line): com.example.exec.PollService#start:42"], []))


def _t7_serialize_ok(entry):
    try:
        agent = entry.get("agent") or _ap.plan(entry, entry.get("cohabitants") or [])
        if agent:
            _ap.serialize(agent)
        return "ok"
    except ValueError as e:
        return "ValueError: %s" % e


check("fix wave G: every entry with no agent reasons serializes without ValueError (bad job keys are caught by reasons first)",
      [(not _ap.reasons(e, _t7_plain)) <= (_t7_serialize_ok(e) == "ok") for e in [_T7_EXEC, _T7_QRAM, _T7_EXT] + _t7_badkeys]
      + [_t7_serialize_ok(e).startswith("ValueError") for e in _t7_badkeys[:1]], [True] * 8)
check("REQ-520b: readiness kinds order = adapter NONBOOT_READINESS_KINDS; lint targets include readiness.py/agent_plan.py",
      (_rd.NONBOOT_READINESS_KINDS, all(p in _lint6.RUNTIME_TARGETS and p in _lint6.FORMS_TARGETS
                                         for p in ("skills/common_lib/readiness.py", "skills/common_lib/agent_plan.py"))),
      (("log_marker", "agent_marker", "listen_port", "db_write", "log_literal"), True))


# ─── 4c Task 5: cron_main agent 계획·v2 직렬화·키별 문자 집합·lead_eff·OFFSET (spec §5.2~§5.4·§7.3) ───
check("REQ-534b: agent_plan constants (actions, charsets, forbidden scope prefixes, cron lib versions, cron-utils lead)",
      (_ap.ACTIONS, _ap.FIRE_ACTIONS, _ap.CRON_ACTIONS, _ap.EXPR_RE.pattern, _ap.ID_RE.pattern, _ap.CLOCK_TARGET_RE.pattern,
       _ap.CLOCK_ZONE_RE.pattern, _ap.CLOCK_KEY_RE.pattern, _ap.SITE_KEY_RE.pattern, _ap.SCOPE_FORBIDDEN, _ap.CRON_LIB_VERSIONS,
       _ap.CRONUTILS_FIRE_LEAD_MS, _ap.CLOCK_BASE_LEAD_MS == _rd.DEFAULT_FIRE_LEAD_S * 1000),
      (("fire", "suppress", "cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress"), ("fire", "cron4j_fire", "cronutils_fire"),
       ("cron4j_fire", "cron4j_suppress", "cronutils_fire", "cronutils_suppress"), r"[0-9A-Za-z*/,?#\- ]{1,120}", r"[A-Za-z0-9._$#:,@-]{1,200}",
       r"([01][0-9]|2[0-3]):[0-5][0-9](:[0-5][0-9])?", r"[A-Za-z0-9_+\-]+(/[A-Za-z0-9_+\-]+)*", r"clock\.(scope|target|zone|lead_ms)",
       r"site\.([1-9][0-9]{0,5})\.(id|class|method|line|action|expr|period_ms)",
       ("java.", "javax.", "jdk.", "sun.", "io.bbtg.", "com.cronutils.", "it.sauronsoftware."),
       {"cron4j": ("2.2.5",), "cron-utils": ("9.2.0", "9.2.1")}, 2000, True))

_T5_CU_CLS = "com.example.cu.ReportMain"
_T5_CU = {"kind": "cron_main", "form": "F9", "runtime": "plain", "lifecycle": "resident", "name": "com.example.cu.ReportMain#settle@2",
          "scheduler": "cron-utils", "cron": {"dialect": "unix", "expr": "0 2 * * *", "zone": "UTC", "source": {"kind": "literal"}},
          "job": {"class": _T5_CU_CLS, "method": "settle", "site": {"class": _T5_CU_CLS, "method": "settleLoop", "line": 31},
                  "exception_handling": "caught"},
          "trigger": {"kind": "cronutils.hardcoded", "overrides": []}}
_T5_CU_COHAB = [
    {"name": "com.example.cu.ReportMain#report@0", "via": "agent", "scheduler": "cron-utils", "expr": "*/5 * * * *",
     "site": {"class": _T5_CU_CLS, "method": "reportLoop", "line": 22}},
    {"name": "com.example.cu.ReportMain#audit@1", "via": "agent", "scheduler": "cron-utils", "cron": {"expr": "0 3 * * *"},
     "site": {"class": _T5_CU_CLS, "method": "auditLoop", "line": 40}},
    {"name": "com.example.cu.Loop#tick", "via": "none"},
]
_T5_CU_SITE_TARGET = {"id": "cronutils:ReportMain#settleLoop:31@4e0d0d57", "class": _T5_CU_CLS, "method": "settleLoop", "line": 31,
                      "action": "cronutils_fire", "role": "target", "expr": "0 2 * * *"}
_T5_CU_AGENT = _ap.plan(_T5_CU, _T5_CU_COHAB)
check("REQ-534b: plan cronutils hardcoded target → cronutils_fire site with expr; cohabitant → cronutils_suppress",
      _T5_CU_AGENT,
      {"sites": [{"id": "cronutils:ReportMain#reportLoop:22@dd41b12a", "class": _T5_CU_CLS, "method": "reportLoop", "line": 22,
                  "action": "cronutils_suppress", "role": "cohabitant", "of": "com.example.cu.ReportMain#report@0", "expr": "*/5 * * * *"},
                 _T5_CU_SITE_TARGET,
                 {"id": "cronutils:ReportMain#auditLoop:40@e98da815", "class": _T5_CU_CLS, "method": "auditLoop", "line": 40,
                  "action": "cronutils_suppress", "role": "cohabitant", "of": "com.example.cu.ReportMain#audit@1", "expr": "0 3 * * *"}],
       "quartz": [], "clock": None})
check("REQ-516f: cronutils site id = cronutils:<Simple>#<method>:<line>@<sha1(whitespace-normalized expr)[:8]>",
      [_ap.cronutils_site_id(_T5_CU["job"]["site"], e) for e in ("0 2 * * *", "  0   2 * *\t* ", "0 3 * * *")],
      ["cronutils:ReportMain#settleLoop:31@4e0d0d57", "cronutils:ReportMain#settleLoop:31@4e0d0d57", "cronutils:ReportMain#settleLoop:31@e98da815"])

_T5_C4J_CLS = "com.example.c4j.CronMain"
_T5_C4J = {"kind": "cron_main", "form": "F9", "runtime": "plain", "lifecycle": "resident", "name": "com.example.c4j.CronMain#execute@0",
           "scheduler": "cron4j", "cron": {"dialect": "cron4j", "expr": "0 2 * * *", "zone": "UTC", "source": {"kind": "literal"}},
           "job": {"class": "com.example.c4j.ExportTask", "method": "execute", "site": {"class": _T5_C4J_CLS, "method": "main", "line": 18},
                   "exception_handling": "caught"},
           "trigger": {"kind": "cron4j.hardcoded", "overrides": []}}
_T5_C4J_COHAB = [{"name": "com.example.c4j.CronMain#run@1", "via": "agent", "scheduler": "cron4j", "expr": "*/10 * * * *",
                  "site": {"class": _T5_C4J_CLS, "method": "main", "line": 19}}]
_T5_C4J_SUPPRESS = {"id": "cron4j:CronMain#main:19", "class": _T5_C4J_CLS, "method": "main", "line": 19, "action": "cron4j_suppress",
                    "role": "cohabitant", "of": "com.example.c4j.CronMain#run@1", "expr": "*/10 * * * *"}
_T5_C4J_AGENT = _ap.plan(_T5_C4J, _T5_C4J_COHAB)
_T5_C4J_EXT = dict(_T5_C4J, trigger={"kind": "cron4j.externalized", "overrides": [{"key": "export.cron", "via": "overlay_file"}]})
check("REQ-534b: plan cron4j hardcoded target → cron4j_fire; externalized target + cron4j cohabitant → only suppress (injection agent)",
      [_T5_C4J_AGENT, _ap.plan(_T5_C4J_EXT, _T5_C4J_COHAB), _ap.plan(_T5_C4J_EXT, []),
       _ap.fires_target(_ap.plan(_T5_C4J_EXT, _T5_C4J_COHAB))],
      [{"sites": [{"id": "cron4j:CronMain#main:18", "class": _T5_C4J_CLS, "method": "main", "line": 18, "action": "cron4j_fire",
                   "role": "target", "expr": "0 2 * * *"}, _T5_C4J_SUPPRESS], "quartz": [], "clock": None},
       {"sites": [_T5_C4J_SUPPRESS], "quartz": [], "clock": None}, None, False])

_T5_HR = {"kind": "cron_main", "form": "F9", "runtime": "plain", "lifecycle": "resident", "name": "com.example.hr.HrMain#main@0",
          "scheduler": "hand_rolled",
          "clock": {"target": "02:00", "granularity": "minute", "compare": "equals", "zone": "UTC", "scope": ["com.example.hr"],
                    "loop_sleep_ms": 1000, "source": {"kind": "literal"}},
          "job": {"class": "com.example.hr.HrMain", "method": "settle", "site": {"class": "com.example.hr.HrMain", "method": "main", "line": 15},
                  "exception_handling": "caught"},
          "trigger": {"kind": "clock.hardcoded", "overrides": []}}
_T5_HR_AGENT = _ap.plan(_T5_HR, [])
check("REQ-537a: plan clock.hardcoded → clock block, sites empty, fires_target False",
      (_T5_HR_AGENT, _ap.fires_target(_T5_HR_AGENT), _rd.agent_signal(_T5_HR_AGENT),
       _ap.plan(dict(_T5_HR, readiness={"fire_lead_s": 45}), [])["clock"]["lead_ms"],
       _ap.plan(dict(_T5_HR, clock=dict(_T5_HR["clock"], loop_sleep_ms=50000)), [])["clock"]["lead_ms"]),
      ({"sites": [], "quartz": [], "clock": {"scope": ["com.example.hr"], "target": "02:00", "zone": "UTC", "lead_ms": 30000}},
       False, None, 45000, 51000))
check("REQ-534b: cron_main with nothing to drive or neutralize → None (externalized cron-utils, clock.externalized, oneshot)",
      [_ap.plan(dict(_T5_CU, trigger={"kind": "cronutils.externalized"}), []),
       _ap.plan(dict(_T5_HR, trigger={"kind": "clock.externalized"}), [_T5_CU_COHAB[2]]),
       _ap.plan({"kind": "cron_main", "lifecycle": "terminating", "scheduler": "one_shot", "trigger": {"kind": "oneshot"}}, [])],
      [None, None, None])
_t5_bad = []
for _t5_e, _t5_c in ((dict(_T5_CU, cron={"dialect": "unix"}), []), (dict(_T5_C4J, job={"class": "x.Y", "method": "m"}), []),
                     (_T5_C4J_EXT, [dict(_T5_C4J_COHAB[0], expr=None)])):
    try:
        _ap.plan(_t5_e, _t5_c)
        _t5_bad.append("no error")
    except ValueError:
        _t5_bad.append("ValueError")
check("REQ-534b: hardcoded cron target without expr/site, cron cohabitant without expr → ValueError (fail closed)", _t5_bad, ["ValueError"] * 3)

check("REQ-534b: fires_target/agent_signal for cron4j_fire and cronutils_fire target sites",
      (_ap.fires_target(_T5_CU_AGENT), _ap.fires_target(_T5_C4J_AGENT), _rd.agent_signal(_T5_CU_AGENT), _rd.agent_signal(_T5_C4J_AGENT),
       _ap.fires_target({"sites": [dict(_T5_CU_SITE_TARGET, action="cronutils_suppress")], "quartz": [], "clock": None}),
       _rd.agent_signal({"sites": [dict(_T5_CU_SITE_TARGET, role="cohabitant")], "quartz": []}),
       _rd.agent_signal(_T7_FIRE_AGENT)),
      (True, True, "BBTG_AGENT applied site=cronutils:ReportMain#settleLoop:31@4e0d0d57 action=cronutils_fire",
       "BBTG_AGENT applied site=cron4j:CronMain#main:18 action=cron4j_fire", False, None,
       "BBTG_AGENT applied site=executor:PollService#start:42 action=fire"))
_t5_noset = _tmp_app({})
check("REQ-534b: readiness select → agent_marker with the cron action signal",
      _rd.select(dict(_T5_CU, agent=_T5_CU_AGENT), _t5_noset, {"agent": _ap.fires_target(_T5_CU_AGENT)}),
      {"kind": "agent_marker", "value": "BBTG_AGENT applied site=cronutils:ReportMain#settleLoop:31@4e0d0d57 action=cronutils_fire",
       "source": "agent", "timeout_s": 120, "fire_lead_s": 30})

check("REQ-552b: serialize v1 unchanged for 4b plans (byte-exact 4b goldens)",
      ([_ap.serialize(_T7_AGENT_1), _ap.serialize(_T7_AGENT_2, period_ms=2000, fire_sites=("timer:AuditTimer#init:31",)),
        _ap.serialize(dict(_T7_AGENT_1, clock=None))], "clock" in _T7_FIRE_AGENT, "clock" in _t7_mix),
      ([_T7_GOLDEN_1, _T7_GOLDEN_2, _T7_GOLDEN_1], False, False))

# v2 골든 ①②③ — Task 9(AgentConfig.parse)·Task 11(serializeAgent)이 이 리터럴을 그대로 재사용한다(3중 parity)
_T5_V2_GOLDEN_1 = (
    "version=2\n"
    "site.1.id=cronutils:ReportMain#reportLoop:22@dd41b12a\n"
    "site.1.class=com.example.cu.ReportMain\n"
    "site.1.method=reportLoop\n"
    "site.1.line=22\n"
    "site.1.action=cronutils_suppress\n"
    "site.1.expr=*/5 * * * *\n"
    "site.1.period_ms=\n"
    "site.2.id=cronutils:ReportMain#settleLoop:31@4e0d0d57\n"
    "site.2.class=com.example.cu.ReportMain\n"
    "site.2.method=settleLoop\n"
    "site.2.line=31\n"
    "site.2.action=cronutils_fire\n"
    "site.2.expr=0 2 * * *\n"
    "site.2.period_ms=2000\n"
    "site.3.id=cronutils:ReportMain#auditLoop:40@e98da815\n"
    "site.3.class=com.example.cu.ReportMain\n"
    "site.3.method=auditLoop\n"
    "site.3.line=40\n"
    "site.3.action=cronutils_suppress\n"
    "site.3.expr=0 3 * * *\n"
    "site.3.period_ms=\n")
_T5_V2_GOLDEN_2 = (
    "version=2\n"
    "clock.scope=com.example.hr\n"
    "clock.target=02:00\n"
    "clock.zone=UTC\n"
    "clock.lead_ms=30000\n")
_T5_V2_GOLDEN_3 = (
    "version=2\n"
    "site.1.id=cron4j:CronMain#main:18\n"
    "site.1.class=com.example.c4j.CronMain\n"
    "site.1.method=main\n"
    "site.1.line=18\n"
    "site.1.action=cron4j_fire\n"
    "site.1.expr=0 2 * * *\n"
    "site.1.period_ms=\n"
    "site.2.id=cron4j:CronMain#main:19\n"
    "site.2.class=com.example.c4j.CronMain\n"
    "site.2.method=main\n"
    "site.2.line=19\n"
    "site.2.action=cron4j_fire\n"
    "site.2.expr=*/10 * * * *\n"
    "site.2.period_ms=\n")
check("REQ-552b: serialize v2 byte-exact golden",
      [_ap.serialize(_T5_CU_AGENT, period_ms=2000), _ap.serialize(_T5_HR_AGENT),
       _ap.serialize(_T5_C4J_AGENT, fire_sites=("cron4j:CronMain#main:19",))],
      [_T5_V2_GOLDEN_1, _T5_V2_GOLDEN_2, _T5_V2_GOLDEN_3])
_t5_mixed = _ap.serialize({"sites": [dict(_T7_FIRE_AGENT["sites"][0], action="suppress")],
                           "quartz": [{"sched": "s", "fire": [], "pause": ["g.j"]}],
                           "clock": {"scope": ["com.example.hr", "com.example.util"], "target": "02:00:30", "zone": "Asia/Seoul", "lead_ms": 6000}})
check("REQ-552b: v2 key order version → site → quartz → clock (scope comma list); 4b suppress site has no expr line",
      _t5_mixed,
      "version=2\nsite.1.id=executor:PollService#start:42\nsite.1.class=com.example.exec.PollService\nsite.1.method=start\nsite.1.line=42\n"
      "site.1.action=suppress\nsite.1.period_ms=\nquartz.1.sched=s\nquartz.1.fire=\nquartz.1.pause=g.j\n"
      "clock.scope=com.example.hr,com.example.util\nclock.target=02:00:30\nclock.zone=Asia/Seoul\nclock.lead_ms=6000\n")

_T5_CLOCK = {"scope": ["com.example.hr"], "target": "02:00", "zone": "UTC", "lead_ms": 30000}
check("REQ-552b: per-key charset — expr with spaces ok, clock.target 24:00 rejected, zone 'UTC+9' ok, scope java.time rejected",
      [_t7_raises(lambda: _ap.serialize({"sites": [_T5_CU_SITE_TARGET], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, target="24:00")})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, zone="UTC+9")})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, scope=["java.time"])})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, scope=["com.example.hr", "it.sauronsoftware.cron4j"])})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, zone="UTC 9")})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, expr="0 2 * * * $x")], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, expr="1" * 121)], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, id="cronutils:Report Main#settleLoop:31@4e0d0d57")], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, id="c" * 201)], "quartz": []}))],
      ["no error", "ValueError", "no error", "ValueError", "ValueError", "ValueError", "ValueError", "ValueError", "ValueError", "ValueError"])
_t5_no_expr = {k: v for k, v in _T5_CU_SITE_TARGET.items() if k != "expr"}
check("REQ-552b: v2 structure — cron action needs expr, 4b action rejects expr, partial clock / bad lead_ms / empty scope rejected",
      [_t7_raises(lambda: _ap.serialize({"sites": [_t5_no_expr], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T7_FIRE_AGENT["sites"][0], expr="0 2 * * *")], "quartz": []})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": {k: v for k, v in _T5_CLOCK.items() if k != "zone"}})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, lead_ms=0)})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, lead_ms=None)})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, scope=[])})),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, scope=["a,b"])})),
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, action="cronutils_pause")], "quartz": []}))],
      ["ValueError"] * 8)
check("REQ-552b: fire_sites maps suppress → fire per library; period_ms only on fire actions after the mapping",
      [l for l in _ap.serialize(_T5_CU_AGENT, period_ms=2000, fire_sites=("cronutils:ReportMain#auditLoop:40@e98da815",)).splitlines()
       if l.startswith("site.3.") and (".action=" in l or ".period_ms=" in l)]
      + [l for l in _ap.serialize({"sites": [dict(_T7_FIRE_AGENT["sites"][0], action="suppress")], "quartz": []}, period_ms=5,
                                  fire_sites=("executor:PollService#start:42",)).splitlines() if ".action=" in l],
      ["site.3.action=cronutils_fire", "site.3.period_ms=2000", "site.1.action=fire"])


def _t5_reasons(entry, cohabitants=None, agent=None):
    e = dict(entry, cohabitants=cohabitants if cohabitants is not None else entry.get("cohabitants", []))
    if agent is not None:
        e["agent"] = agent
    return _ap.reasons(e, _t7_plain)


_t5_zone_reasons = [_t5_reasons(dict(_T5_HR, clock=dict(_T5_HR["clock"], zone=z))) for z in ("UTC+9", "Asia/Seoul", "UTC 9", "Mars/Olympus")]
_t5_charset_reasons = [_t5_reasons(dict(_T5_HR, clock=dict(_T5_HR["clock"], target="24:00"))),
                       _t5_reasons(dict(_T5_HR, clock=dict(_T5_HR["clock"], scope=["java.time"]))),
                       _t5_reasons(dict(_T5_CU, cron=dict(_T5_CU["cron"], expr="0 2 * * * $x")))]
check("REQ-552b: reasons per-key charset — zone not representable, target/scope/expr charset (closed prefix set)",
      (_t5_zone_reasons[:2], _t5_zone_reasons[2:], [[r.split(" — ")[0] for r in rs] for rs in _t5_charset_reasons],
       "'0 2 * * * $x'" in _t5_charset_reasons[2][0], "'java.time'" in _t5_charset_reasons[1][0], "'24:00'" in _t5_charset_reasons[0][0],
       all(_forms7.check_reason(r) for rs in _t5_zone_reasons + _t5_charset_reasons for r in rs)),
      ([[], []], [["trigger_unavailable: clock zone UTC 9 not representable"], ["trigger_unavailable: clock zone Mars/Olympus not representable"]],
       [["trigger_unavailable: agent config charset"]] * 3, True, True, True, True))
check("REQ-552b: supported cron_main plans have no reasons and serialize (reasons gate serialize)",
      [(_t5_reasons(e, c), _t7_raises(lambda e=e, c=c: _ap.serialize(_ap.plan(e, c), period_ms=2000)))
       for e, c in ((_T5_CU, _T5_CU_COHAB), (_T5_C4J, _T5_C4J_COHAB), (_T5_HR, []), (dict(_T5_HR, clock=dict(_T5_HR["clock"], zone="UTC+9")), []))],
      [([], "no error")] * 4)

_T5_SHARED = {"class": "com.example.cu.Shared", "method": "waitFor", "line": 12}
_T5_CU_HELPER = dict(_T5_CU, job=dict(_T5_CU["job"], site=dict(_T5_SHARED)))
_t5_helper_cohab = [{"name": "com.example.cu.ReportMain#audit@1", "via": "agent", "scheduler": "cron-utils", "expr": "0 3 * * *", "site": dict(_T5_SHARED)}]
_t5_helper_same = [dict(_t5_helper_cohab[0], expr="0  2 * * *")]
_t5_helper_agent = _ap.plan(_T5_CU_HELPER, _t5_helper_cohab)
check("REQ-516f: cronutils same (class,method,line) different expr allowed; same expr → cron-utils site ambiguous",
      (_t5_reasons(_T5_CU_HELPER, _t5_helper_cohab), _t5_reasons(_T5_CU_HELPER, _t5_helper_same)),
      ([], ["trigger_unavailable: cron-utils site ambiguous (0 2 * * * @ com.example.cu.Shared#waitFor:12)"]))
check("REQ-516f: two exprs on one helper line → distinct ids (@<8-hex>) survive plan() and serialize()",
      ([s["id"] for s in _t5_helper_agent["sites"]],
       [l for l in _ap.serialize(_t5_helper_agent).splitlines() if ".id=" in l or ".expr=" in l]),
      (["cronutils:Shared#waitFor:12@4e0d0d57", "cronutils:Shared#waitFor:12@e98da815"],
       ["site.1.id=cronutils:Shared#waitFor:12@4e0d0d57", "site.1.expr=0 2 * * *",
        "site.2.id=cronutils:Shared#waitFor:12@e98da815", "site.2.expr=0 3 * * *"]))
_T5_REG = {"class": "com.example.c4j.Reg", "method": "add", "line": 9}
_t5_c4j_helper = dict(_T5_C4J, job=dict(_T5_C4J["job"], site=dict(_T5_REG)))
check("REQ-516f: cron4j same (class,method,line) → duplicate site",
      (_t5_reasons(_t5_c4j_helper, [dict(_T5_C4J_COHAB[0], site=dict(_T5_REG))]),
       _t5_reasons(_t5_c4j_helper, [dict(_T5_C4J_COHAB[0], site=dict(_T5_REG, line=10))])),
      (["trigger_unavailable: agent config duplicate site — the agent identifies sites by (class, method, line): com.example.c4j.Reg#add:9"], []))
check("REQ-516f: lambda target site (job.site.in_lambda) → trigger_unavailable lambda; -g:none applies to cron sites, not clock-only",
      ([r.split(":", 1)[0] + (" lambda" if "lambda" in r else "") for r in
        _t5_reasons(dict(_T5_CU, job=dict(_T5_CU["job"], site=dict(_T5_CU["job"]["site"], in_lambda=True))), [])],
       len(_ap.reasons(dict(_T5_CU, cohabitants=[]), _t7_gnone)), _ap.reasons(dict(_T5_HR, cohabitants=[]), _t7_gnone)),
      (["trigger_unavailable lambda"], 1, []))

# Task 5 fix round 1 — v2 키를 통한 설정 주입(\n·=)·scope 형식·expr 공백·넓은 scope 접두·키별 분기·zone 기본값·cronutils id
_T5_INJ_EXPRS = ("0 2 * * *\nclock.scope=java.", "a=b")
_T5_INJ_ZONES = ("UTC\nx=1", "UTC=9")
_T5_INJ_ID = "cronutils:ReportMain#settleLoop:31@4e0d0d57\nsite.9.id=x"
check("REQ-552b: serialize rejects cfg injection through v2 keys (expr/zone with \\n or =, id with \\n)",
      [_t7_raises(lambda e=e: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, expr=e)], "quartz": []})) for e in _T5_INJ_EXPRS]
      + [_t7_raises(lambda z=z: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, zone=z)})) for z in _T5_INJ_ZONES]
      + [_t7_raises(lambda: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, id=_T5_INJ_ID)], "quartz": []}))],
      ["ValueError"] * 5)
check("REQ-552b: reasons flag cfg injection through v2 keys (expr/zone with \\n or =, id with \\n)",
      [[r.split(" — ")[0] for r in _t5_reasons(dict(_T5_CU, cron=dict(_T5_CU["cron"], expr=e)))] for e in _T5_INJ_EXPRS]
      + [_t5_reasons(dict(_T5_HR, clock=dict(_T5_HR["clock"], zone=z))) for z in _T5_INJ_ZONES]
      + [[r.split(" — ")[0] for r in _t5_reasons(dict(_T5_C4J, agent={"sites": [dict(_T5_C4J_SUPPRESS, id="cron4j:CronMain#main:19\nx=1")],
                                                                        "quartz": [], "clock": None}))]],
      [["trigger_unavailable: agent config charset"]] * 2
      + [["trigger_unavailable: clock zone %s not representable" % z] for z in _T5_INJ_ZONES]
      + [["trigger_unavailable: agent config charset"]])
_t5_str_scope = dict(_T5_HR, clock=dict(_T5_HR["clock"], scope="com.ex"))
check("REQ-552b: non-list clock.scope is not split — reasons flag it, serialize rejects (fail closed)",
      (_ap.plan(_t5_str_scope, [])["clock"]["scope"], [r.split(" — ")[0] for r in _t5_reasons(_t5_str_scope)],
       (_t5_reasons(_t5_str_scope) or [""])[0].endswith(": 'com.ex'"), _t7_raises(lambda: _ap.serialize(_ap.plan(_t5_str_scope, [])))),
      ("com.ex", ["trigger_unavailable: agent config charset"], True, "ValueError"))
_T5_WS_EXPRS = ("   ", " 0 2 * * *", "0 2 * * * ")
check("REQ-552b: expr with leading/trailing whitespace or whitespace only → serialize ValueError and reasons charset (Ruling fix #3)",
      ([_t7_raises(lambda e=e: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, expr=e)], "quartz": []})) for e in _T5_WS_EXPRS],
       [[r.split(" — ")[0] for r in _t5_reasons(dict(_T5_C4J, agent={"sites": [dict(_T5_C4J_SUPPRESS, expr=e)], "quartz": [], "clock": None}))]
        for e in _T5_WS_EXPRS],
       [r.split(" — ")[0] for r in _t5_reasons(dict(_T5_CU, cron=dict(_T5_CU["cron"], expr=" 0 2 * * *")))],
       _t7_raises(lambda: _ap.serialize({"sites": [dict(_T5_CU_SITE_TARGET, expr="0  2 * * *")], "quartz": []}))),
      (["ValueError"] * 3, [["trigger_unavailable: agent config charset"]] * 3, ["trigger_unavailable: agent config charset"], "no error"))
_T5_WIDE_SCOPES = ("com", "com.", "it", "java", "j", "io", "sun")
check("REQ-552b: clock.scope prefix covering a forbidden prefix (com, it, java, …) → rejected; com.example ok (Ruling fix #4)",
      ([_t7_raises(lambda s=s: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, scope=[s])})) for s in _T5_WIDE_SCOPES],
       [len(_t5_reasons(dict(_T5_HR, clock=dict(_T5_HR["clock"], scope=[s])))) for s in _T5_WIDE_SCOPES],
       _t5_reasons(dict(_T5_HR, clock=dict(_T5_HR["clock"], scope=["com.example", "io.acme"]))),
       _t7_raises(lambda: _ap.serialize({"sites": [], "quartz": [], "clock": dict(_T5_CLOCK, scope=["com.example", "io.acme"])}))),
      (["ValueError"] * 7, [1] * 7, [], "no error"))
_T5_VR = "trigger_unavailable: agent config charset — value outside [A-Za-z0-9._$#:,-]: "
check("REQ-552b: reasons per-key branch — '@' allowed only in site id (sched/class/method with '@' → VALUE_RE charset)",
      [_t5_reasons(dict(_T5_C4J, agent={"sites": [], "quartz": [{"sched": "s@x", "fire": [], "pause": ["g.j"]}], "clock": None})),
       _t5_reasons(dict(_T5_C4J, agent={"sites": [dict(_T5_C4J_SUPPRESS, **{"class": "com.A@b"})], "quartz": [], "clock": None})),
       _t5_reasons(dict(_T5_C4J, agent={"sites": [dict(_T5_C4J_SUPPRESS, method="m@x")], "quartz": [], "clock": None})),
       _t5_reasons(dict(_T5_C4J, agent={"sites": [dict(_T5_C4J_SUPPRESS, id="cron4j:CronMain#main:19@ab")], "quartz": [], "clock": None}))],
      [[_T5_VR + "'s@x'"], [_T5_VR + "'com.A@b'"], [_T5_VR + "'m@x'"], []])
_t5_nozone = dict(_T5_HR, clock={k: v for k, v in _T5_HR["clock"].items() if k != "zone"})
check("REQ-537a: absent clock zone → UTC (container TZ, Ruling fix #6) — no 'None' reason, serialize clock.zone=UTC",
      (_ap.plan(_t5_nozone, [])["clock"]["zone"], _t5_reasons(_t5_nozone), "clock.zone=UTC\n" in _ap.serialize(_ap.plan(_t5_nozone, []))),
      ("UTC", [], True))
_t5_cu_given = dict(_T5_CU, job=dict(_T5_CU["job"], site=dict(_T5_CU["job"]["site"], id="cronutils:ReportMain#settleLoop:31")))
check("REQ-516f: cronutils ids are always built with the expr discriminator (detector-provided id/site_id ignored, fix #7)",
      [s["id"] for s in _ap.plan(_t5_cu_given, [dict(_T5_CU_COHAB[0], site_id="custom")])["sites"]],
      ["cronutils:ReportMain#reportLoop:22@dd41b12a", "cronutils:ReportMain#settleLoop:31@4e0d0d57"])

_T5_MIDNIGHT = "trigger_unavailable: clock target too close to midnight for poll interval"
check("REQ-537a: clock_lead_ms max/min rules incl. too close to midnight",
      [_ap.clock_lead_ms(30000, 1000, "02:00", "equals"), _ap.clock_lead_ms(3000, 5000, "02:00", "equals"),
       _ap.clock_lead_ms(30000, 1000, "00:00:01", "after"), _ap.clock_lead_ms(30000, 1000, "00:00:20", "window"),
       _ap.clock_lead_ms(30000, 1000, "00:00:03", "after"), _ap.clock_lead_ms(30000, 1000, "00:00:01", "equals"),
       _ap.clock_lead_ms(30000, 1000, "02:00", "after")],
      [(30000, None), (6000, None), (None, _T5_MIDNIGHT), (19000, None), (None, _T5_MIDNIGHT), (30000, None), (30000, None)])
check("REQ-537a(final #6): 자정 보정으로 줄어든 lead_eff 가 READY_MARGIN 하한(5000 + 2000ms)보다 작으면 같은 자정 사유로 미리 미지원 — --fire-lead 로 못 고치는 'ready too close' 방지",
      [_ap.clock_lead_ms(30000, 1000, "00:00:07", "after"), _ap.clock_lead_ms(30000, 1000, "00:00:08", "window"), _ap.clock_lead_ms(3000, 1000, "02:00", "after")],
      [(None, _T5_MIDNIGHT), (7000, None), (3000, None)])
_sl_src = (_REPO / "skills/generate-scheduled-tests/templates/ScheduledLauncher.java").read_text(encoding="utf-8")
check("REQ-537a(final #6): agent_plan.READY_MARGIN_MS == ScheduledLauncher.READY_MARGIN_S × 1000",
      ("static final long READY_MARGIN_S = %d;" % (_ap.READY_MARGIN_MS // 1000)) in _sl_src, True)
_t5_mid = dict(_T5_HR, clock=dict(_T5_HR["clock"], target="00:00:01", compare="after"))
check("REQ-537a: plan records lead_eff; too close to midnight → lead_ms None + trigger_unavailable reason",
      (_ap.plan(_t5_mid, [])["clock"]["lead_ms"], _t5_reasons(_t5_mid)),
      (None, [_T5_MIDNIGHT]))


def _t5_clock_rows():
    rows = []
    for line in (_HERE / "clock_parity_cases.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            rows.append(line.split("|"))
    return rows


def _t5_iso_ms(text):
    import datetime as _dt
    return int(round(_dt.datetime.strptime(text, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=_dt.timezone.utc).timestamp() * 1000))


_t5_rows = _t5_clock_rows()
check("REQ-537a: clock_offset_ms parity table rows",
      [(r[:4], _ap.clock_offset_ms(r[0], r[1], int(r[2]), _t5_iso_ms(r[3]))) for r in _t5_rows
       if _ap.clock_offset_ms(r[0], r[1], int(r[2]), _t5_iso_ms(r[3])) != (int(r[4]), int(r[5]), r[6])],
      [])
check("REQ-537a: clock parity table coverage (≥12 rows, 7 columns, HH:mm:ss, Asia/Seoul, UTC+9, next day, offset 0, year rollover)",
      (len(_t5_rows) >= 12, {len(r) for r in _t5_rows}, any(r[0].count(":") == 2 for r in _t5_rows), {"Asia/Seoul", "UTC+9", "UTC"} <= {r[1] for r in _t5_rows},
       any(r[6][:10] != r[3][:10] for r in _t5_rows), any(r[4] == "0" for r in _t5_rows), any(r[6][:4] != r[3][:4] for r in _t5_rows)),
      (True, {7}, True, True, True, True, True))


# ─── 4b Task 11: 비 Boot 게이트 식별자 경계 매칭 + 외부 호스트 헬퍼 (spec §6.2·§6.3) ───
def _sig_project(files: dict) -> Path:
    root = Path(tempfile.mkdtemp()) / "sig"
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


_sig_comment = _sig_project({"src/main/java/a/Main.java":
                             "package a;\n// the scheduler runs nightly; we schedule cleanups via cron outside the app\n"
                             "/* Executors.newScheduledThreadPool(1) was removed */\n"
                             "public class Main { String schedulerName = \"x\"; void reschedule() {} public static void main(String[] a) {} }\n"})
check("REQ-526a: plain app with only 'scheduler'/'schedule' words (comment·identifier) does NOT trigger the gate",
      (_f4b.nonboot_signals_present(_sig_comment, "plain"), _f4b.nonboot_signals_present(_sig_comment, "spring")), (False, False))
_sig_call = _sig_project({"src/main/java/a/Main.java":
                          "package a;\npublic class Main { public static void main(String[] a) { new java.util.Timer().schedule (task, 10L); } }\n"})
check("REQ-526a: `.schedule (` 메서드 호출은 plain 신호", _f4b.nonboot_signals_present(_sig_call, "plain"), True)
check("REQ-526a: java-executor·java-quartz trigger the plain gate; springboot fixtures 는 spring 신호 없음",
      (_f4b.nonboot_signals_present(_REPO / "tests" / "java-executor", "plain"), _f4b.nonboot_signals_present(_REPO / "tests" / "java-quartz", "plain"),
       _f4b.nonboot_signals_present(_REPO / "tests" / "spring-quartz-plain", "spring"), _f4b.nonboot_signals_present(_FX_RES, "spring")),
      (True, True, True, False))
check("REQ-526a: lifecycle 필터 — spring-batch-plain 은 종료형 신호만, spring-quartz-plain 은 상주형 신호",
      (_f4b.nonboot_signals_present(_FX_PLAIN, "spring", lifecycle="terminating"), _f4b.nonboot_signals_present(_FX_PLAIN, "spring", lifecycle="resident"),
       _f4b.nonboot_signals_present(_REPO / "tests" / "spring-quartz-plain", "spring", lifecycle="resident")),
      (True, False, True))
check("REQ-526a: 신호 패턴 — 메서드 키는 `.name(` 호출, 그 밖은 식별자 경계(lint 와 같은 token_regex)",
      (bool(_f4b.signal_patterns("plain")), any(p.search("x.scheduleAtFixedRate(") for p in _f4b.signal_patterns("plain")),
       any(p.search("Timer t;") for p in _f4b.signal_patterns("plain")), any(p.search("Timers t;") for p in _f4b.signal_patterns("plain")),
       any(p.search("scheduler") for p in _f4b.signal_patterns("plain")),
       bool(re.search(_f4b.token_regex("StdSchedulerFactory"), "new StdSchedulerFactory(")), bool(re.search(_f4b.token_regex("StdSchedulerFactory"), "MyStdSchedulerFactory"))),
      (True, True, True, False, False, True, False))
from common_lib import config_sources as _cs11  # noqa: E402
check("REQ-541b: external_hosts — scheme://host:port, 기본 포트 채움, 정렬·중복 제거",
      _cs11.external_hosts({"hardcoded_http": [{"origin": "a", "url": "http://legacy-partner:8080/cleanup"}, {"origin": "b", "url": "https://pay.example.com/x"},
                                               {"origin": "c", "url": "http://legacy-partner:8080/other"}, {"origin": "d", "url": "http://plain.example.com/p"}]}),
      ["http://legacy-partner:8080", "http://plain.example.com:80", "https://pay.example.com:443"])
check("REQ-541b: wiremock_aliases — http 이고 포트가 WireMock 포트(8080)인 이름만, localhost·IP·compose 서비스 이름 제외",
      _cs11.wiremock_aliases(["http://legacy-partner:8080", "https://secure:8080", "http://other:9090", "http://localhost:8080",
                              "http://10.0.0.5:8080", "http://db:8080", "http://wiremock:8080", "http://Billing.Internal:8080", "http://legacy-partner:8080"]),
      ["billing.internal", "legacy-partner"])
check("REQ-541b: external_hosts(java-executor) — 하드코딩 리터럴만",
      _cs11.external_hosts(_cs11.scan(__import__("common_lib.runtime_adapters.base", fromlist=["scan_project"]).scan_project(_REPO / "tests" / "java-executor"))),
      ["http://legacy-partner:8080"])

# ─── 4b Task 9 fix: trace_java_expr — 접근 제한자 붙은 @Value 필드, 3인자 Environment.getProperty(k, T.class, d) ───
_TR9_CLASS = ('public class P {\n  @Value("${p.initial-ms:600000}")\n  private long initialMs;\n'
              '  @Value("${p.period-s:30}") protected static final Long periodS;\n  private final Environment env;\n'
              '  String label = "private long initialMs";\n}\n')
_TR9_M = '  void start() { ses.schedule(r, initialMs, MS); }\n'
check("REQ-514d: trace @Value field with access modifiers (private / protected static final) → boot_property",
      [_safe(lambda v=v: _cfg.trace_java_expr(_TR9_M, _TR9_CLASS, v)) for v in ("initialMs", "periodS")],
      [_trs("boot_property", "p.initial-ms", 600000), _trs("boot_property", "p.period-s", 30)])
check("REQ-514d: trace 3-arg Environment.getProperty(k, Long.class, d) → boot_property with default",
      [_safe(lambda v=v: _cfg.trace_java_expr(_TR9_M, _TR9_CLASS, v)) for v in
       ('env.getProperty("m.rate-ms", Long.class, 600000L)', 'Duration.ofMillis(env.getProperty("m.rate-ms", java.lang.Long.class, 5L))',
        'env.getProperty("m.rate-ms", Long.class)')],
      [_trs("boot_property", "m.rate-ms", 600000), _trs("boot_property", "m.rate-ms", 5), _trs("boot_property", "m.rate-ms", None)])


# ─── 4c Task 3: F9 레지스트리·per_entry·엔트리 술어·동점 패턴 단일화 (REQ-505a·580b·503, spec §3.1·§3.5) ───
from common_lib import forms as _f4c
_F9 = _f4c.FORMS.get("F9")
check("REQ-505a: F9 registered Form(cron_main, per_entry, scheduled, (plain, spring)) — 4d Task 20 fix 1: spring 비 Boot 는 one_shot 만 (spec §12.1)",
      (_F9.kind, _F9.lifecycle, _F9.family, _F9.runtimes) if _F9 else None, ("cron_main", "per_entry", "scheduled", ("plain", "spring")))
check("REQ-598a: form_of cron_main — spring one_shot → F9; spring_cron_expression row stays unknown (4c REQ-502c); plain unchanged; boot unknown",
      [_f4c.form_of({"kind": "cron_main", "scheduler": "one_shot"}, "spring"),
       _f4c.form_of({"kind": "cron_main", "scheduler": "spring_cron_expression"}, "spring"),
       _f4c.form_of({"kind": "cron_main", "scheduler": "cron4j"}, "plain"),
       _f4c.form_of({"kind": "cron_main", "scheduler": "one_shot"}, "boot")],
      ["F9", "unknown", "F9", "unknown"])
check("REQ-505a: F9 signals = library tokens only; F9_UNKNOWN_TOKENS separate",
      (getattr(_f4c, "_F9_SIGNALS", None), getattr(_f4c, "F9_UNKNOWN_TOKENS", None), getattr(_f4c, "PER_ENTRY", None)),
      ({"cronutils_execution_time": "com.cronutils.model.time.ExecutionTime", "cron4j_scheduler": "it.sauronsoftware.cron4j.Scheduler"},
       {"spring_cron_expression": "org.springframework.scheduling.support.CronExpression"}, "per_entry"))
_isr4c = getattr(_f4c, "is_resident", lambda e: None)              # 구현 전 red 가 크래시가 아닌 FAIL 로 보이게
_istn4c = getattr(_f4c, "is_terminating_nonboot", lambda e: None)
_PLAIN_RT = {"runtime": "plain", "adapter": "plain17", "score": 10, "reasons": ["r"], "reason": None}


def _ann4c(entry):
    return _f4c.annotate(dict(entry), _PLAIN_RT)


check("REQ-505a: annotate per_entry keeps entry lifecycle",
      [(_e.get("form"), _e.get("lifecycle"), _e.get("generation"), _e.get("generation_reasons"))
       for _e in (_ann4c({"kind": "cron_main", "lifecycle": "resident"}), _ann4c({"kind": "cron_main", "lifecycle": "terminating"}))],
      [("F9", "resident", None, None), ("F9", "terminating", None, None)])
check("REQ-505a: annotate per_entry without lifecycle → form_unknown: cron_main entry without lifecycle",
      [(_e.get("lifecycle"), _e.get("generation"), _e.get("generation_reasons"))
       for _e in (_ann4c({"kind": "cron_main"}), _ann4c({"kind": "cron_main", "lifecycle": "per_entry"}))],
      [("unknown", "unsupported", ["form_unknown: cron_main entry without lifecycle"])] * 2)
_F9_TOKS = [_f4c.token_regex(t) for t in ("com.cronutils.model.time.ExecutionTime", "it.sauronsoftware.cron4j.Scheduler")]
check("REQ-505a: signal_patterns(plain, resident) and (plain, terminating) both include F9 tokens",
      [all(t in [p.pattern for p in _f4c.signal_patterns("plain", lc)] for t in _F9_TOKS) for lc in ("resident", "terminating", None)]
      + [any(t in [p.pattern for p in _f4c.signal_patterns(rt)] for t in _F9_TOKS) for rt in ("spring", "boot")],
      [True, True, True, False, False])


def _old_judge(entry):
    return (entry.get("kind") in _f4c.RESIDENT_KINDS, entry.get("kind") in _f4c.TERMINATING_NONBOOT_KINDS and _f4c.is_nonboot(entry))


_pairs4c = []
for _code, _form in _f4c.FORMS.items():
    if _form.lifecycle == "per_entry":
        continue
    for _rt in _form.runtimes:
        _e = {"kind": _form.kind}
        if _form.kind == "scheduled_method":
            _e["trigger_kind"] = {"F6b": "scheduled.externalized", "F6c": "scheduled.hardcoded"}[_code]
        _e = _f4c.annotate(_e, {"runtime": _rt, "adapter": _rt, "score": 10, "reasons": [], "reason": None})
        _pairs4c.append((_code, _rt, (_isr4c(_e), _istn4c(_e)) == _old_judge(_e)))
check("REQ-580b: is_resident/is_terminating_nonboot equal old kind-constant judgments for every existing form × runtime",
      [p for p in _pairs4c if not p[2]], [])
check("REQ-580b: predicates on form-unknown and ext entries equal old kind-constant judgments",
      [((_isr4c(_e), _istn4c(_e)) == _old_judge(_e))
       for _e in (_f4c.annotate({"kind": "resident_loop"}, _PLAIN_RT), _f4c.annotate({"kind": "batch_job"}, _PLAIN_RT),
                  _f4c.annotate({"kind": "message_listener"}, dict(_PLAIN_RT, runtime="spring")),
                  _f4c.annotate({"kind": "db_job"}, dict(_PLAIN_RT, runtime="plain")), _f4c.annotate({"kind": "runner"}, _PLAIN_RT),
                  _f4c.annotate({"kind": "scheduled_method"}, dict(_PLAIN_RT, runtime="spring")))],
      [True] * 6)
check("REQ-580b: is_resident/is_terminating_nonboot fall back to registry lifecycle when entry has no lifecycle (pre-annotate rows)",
      [(_isr4c(_e), _istn4c(_e)) for _e in
       ({"kind": "resident_loop"}, {"kind": "quartz_job"}, {"kind": "cron_main"}, {"kind": "batch_job", "runtime": "spring"},
        {"kind": "batch_job"}, {"kind": "message_listener"}, {"kind": "runner", "runtime": "plain"})],
      [(True, False), (True, False), (False, False), (False, True), (False, False), (False, False), (False, False)])
_ce_pre = {"kind": "cron_main", "lifecycle": "resident", "generation": "unsupported", "generation_reasons": ["form_unknown: spring CronExpression self-scheduling loop"]}
_ce_ann = _f4c.annotate(dict(_ce_pre), dict(_PLAIN_RT, runtime="spring", adapter="spring6"))
_ce_gen = _f4c.annotate({"kind": "cron_main", "lifecycle": "resident"}, dict(_PLAIN_RT, runtime="spring", adapter="spring6"))
check("REQ-502c: annotate keeps a detector's form_unknown reason (no duplicate generic reason); without one it adds the generic reason",
      (_ce_ann["form"], _ce_ann["lifecycle"], _ce_ann["generation_reasons"], _ce_gen["generation_reasons"]),
      ("unknown", "resident", ["form_unknown: spring CronExpression self-scheduling loop"], ["form_unknown: kind cron_main is not supported on runtime spring"]))
check("REQ-580b: cron_main predicates follow per-entry lifecycle",
      [(_isr4c(_e), _istn4c(_e)) for _e in
       ({"kind": "cron_main", "runtime": "plain", "lifecycle": "resident"}, {"kind": "cron_main", "runtime": "plain", "lifecycle": "terminating"},
        {"kind": "cron_main", "runtime": "boot", "lifecycle": "terminating"}, {"kind": "cron_main", "runtime": "plain", "lifecycle": "unknown"})],
      [(True, False), (False, True), (False, False), (False, False)])
check("REQ-580b: ALL_KINDS includes cron_main; RESIDENT_KINDS/TERMINATING_NONBOOT_KINDS unchanged",
      ("cron_main" in _f4c.ALL_KINDS, _f4c.RESIDENT_KINDS, _f4c.TERMINATING_NONBOOT_KINDS),
      (True, ("executor_task", "quartz_job", "resident_loop", "scheduled_method"), ("batch_job",)))
from common_lib.runtime_adapters import boot as _rb4c, registry as _rr4c, spring as _rs4c  # noqa: E402
try:
    from common_lib.runtime_adapters import patterns as _rp4c  # noqa: E402
except ImportError:
    _rp4c = None
check("REQ-580b: BOOT_RUN/NONBOOT_CTX_NEW single objects shared by boot/spring/registry",
      (_rp4c is not None and _rb4c._RUN is _rp4c.BOOT_RUN, _rp4c is not None and _rs4c._CTX_NEW is _rp4c.NONBOOT_CTX_NEW,
       _rp4c is not None and _rr4c._NONBOOT_CTX is _rp4c.NONBOOT_CTX_NEW, _rp4c is not None and _rr4c._BOOT_RUN is _rp4c.BOOT_RUN),
      (True, True, True, True))
def _group1_4c(rx, text):
    """패턴이 맞지 않으면 None — 스위트가 크래시하지 않고 FAIL 로 보이게 (py3.9, walrus 없음)."""
    found = rx.search(text) if rx is not None else None
    return found.group(1) if found else None


check("REQ-580b: NONBOOT_CTX_NEW pattern text and group(1) (GenericApplicationContext included)",
      (_rp4c.NONBOOT_CTX_NEW.pattern if _rp4c else None,
       _group1_4c(_rp4c.NONBOOT_CTX_NEW if _rp4c else None, "x = new GenericApplicationContext();")),
      (r"\bnew\s+(AnnotationConfigApplicationContext|ClassPathXmlApplicationContext|GenericXmlApplicationContext|GenericApplicationContext)\s*\(",
       "GenericApplicationContext"))
_gac_app = _tmp_app({"src/main/java/s/SchedCfg.java": _SFB_CFG,
                     "src/main/java/s/GenMain.java": 'package s;\npublic class GenMain { public static void main(String[] args) throws Exception {\n'
                                                     '  GenericApplicationContext ctx = new GenericApplicationContext();\n'
                                                     '  new AnnotatedBeanDefinitionReader(ctx).register(SchedCfg.class); ctx.refresh(); Thread.currentThread().join(); } }\n'})
check("REQ-580b: resident_main — GenericApplicationContext main → style annotation_context (spec §3.5)",
      _rm("spring6", _gac_app, {"config_class": "s.SchedCfg"}), {"main": "s.GenMain", "style": "annotation_context", "args_format": ""})
check("REQ-503: scope_reasons default F2 text unchanged",   # 4d Task 15: gradle 은 지원 집합 — 문구 분기는 미지원 id(가짜 sbt)로만 난다
      _f4c.scope_reasons("sbt", "postgresql"),
      ["build_unsupported: sbt build (4a F2 supports Maven only)", "dialect_unsupported: postgresql (4a F2 probe supports MySQL/MariaDB only)"])


def _scope_f9():
    try:
        return _f4c.scope_reasons("sbt", "postgresql", form="F9")
    except TypeError as exc:
        return repr(exc)


check("REQ-503: scope_reasons form=F9 text", _scope_f9(),
      ["build_unsupported: sbt build (F9 supports Maven only)", "dialect_unsupported: postgresql (F9 supports MySQL/MariaDB only)"])
from common_lib.runtime_adapters import lint as _lint4c  # noqa: E402
check("REQ-580b: lint targets include runtime_adapters/patterns.py",
      ("skills/common_lib/runtime_adapters/patterns.py" in _lint4c.RUNTIME_TARGETS, "skills/common_lib/runtime_adapters/patterns.py" in _lint4c.FORMS_TARGETS),
      (True, True))


# ─── Task 8: 크론 라이브러리 버전 판정 (4c spec §5.4, REQ-516f) ───
import zipfile as _zf8  # noqa: E402
from common_lib import agent_plan as _ap8  # noqa: E402

_d8 = Path(tempfile.mkdtemp(prefix="cronlib-"))


def _zip8(name, entries):
    path = _d8 / name
    with _zf8.ZipFile(path, "w") as z:
        for entry, body in entries.items():
            z.writestr(entry, body)
    return path


_shaded8 = _zip8("app-all.jar", {"com/app/Main.class": b"x", "META-INF/maven/com.cronutils/cron-utils/pom.properties": "#c\nversion=9.2.0\ngroupId=com.cronutils\n",
                                 "com/cronutils/model/Cron.class": b"x"})
_named8 = _zip8("cron4j-2.2.5.jar", {"it/sauronsoftware/cron4j/Scheduler.class": b"x"})
_bare8 = _zip8("shadow.jar", {"com/cronutils/model/Cron.class": b"x"})
_other8 = _zip8("guava-31.jar", {"com/google/Foo.class": b"x"})
check("REQ-516f: cron_lib_versions from pom.properties inside shaded jar", _ap8.cron_lib_versions([_shaded8, _other8]), {"cron-utils": "9.2.0"})
check("REQ-516f: cron_lib_versions from jar file name", _ap8.cron_lib_versions([_named8, _other8]), {"cron4j": "2.2.5"})
check("REQ-516f: cron_lib_versions unknown when the library is present without a readable version", _ap8.cron_lib_versions([_bare8]), {"cron-utils": "unknown"})
check("REQ-516f: cron_lib_versions has no key for libraries the app does not use", _ap8.cron_lib_versions([_other8]), {})
_both8 = _zip8("cron-utils-9.2.1.jar", {"META-INF/maven/com.cronutils/cron-utils/pom.properties": "version=9.2.2\n"})
check("REQ-516f: cron_lib_versions pom.properties wins over the file name", _ap8.cron_lib_versions([_both8]), {"cron-utils": "9.2.2"})
check("REQ-516f: cron_lib_versions both libraries and a corrupt jar tolerated",
      _ap8.cron_lib_versions([_named8, _shaded8, _d8 / "missing.jar"]), {"cron4j": "2.2.5", "cron-utils": "9.2.0"})
_pom8 = ("<project><properties><cu.ver>9.2.1</cu.ver><nested>${cu.ver}</nested></properties><dependencies>"
         "<dependency><groupId>com.cronutils</groupId><artifactId>cron-utils</artifactId><version>${cu.ver}</version></dependency>"
         "<dependency><groupId>it.sauronsoftware.cron4j</groupId><artifactId>cron4j</artifactId><version>2.2.5</version></dependency>"
         "<dependency><groupId>x</groupId><artifactId>cron-utils</artifactId><version>0.0.1</version></dependency></dependencies></project>")
check("REQ-516f: declared_cron_lib_versions resolves ${prop} and literal versions", _ap8.declared_cron_lib_versions(_pom8), {"cron-utils": "9.2.1", "cron4j": "2.2.5"})
check("REQ-516f: declared_cron_lib_versions unresolvable ${prop} or missing version → unknown",
      _ap8.declared_cron_lib_versions("<dependency><groupId>com.cronutils</groupId><artifactId>cron-utils</artifactId><version>${nope}</version></dependency>"
                                      "<dependency><groupId>it.sauronsoftware.cron4j</groupId><artifactId>cron4j</artifactId></dependency>"),
      {"cron-utils": "unknown", "cron4j": "unknown"})
check("REQ-516f: declared_cron_lib_versions ignores commented-out dependencies and no declaration → {}",
      (_ap8.declared_cron_lib_versions("<!-- <dependency><groupId>com.cronutils</groupId><artifactId>cron-utils</artifactId><version>9.2.1</version></dependency> -->"),
       _ap8.declared_cron_lib_versions("")), ({}, {}))
_snap8 = _zip8("cron4j-2.2.5-SNAPSHOT.jar", {"it/sauronsoftware/cron4j/Scheduler.class": b"x"})
_src8 = _zip8("cron-utils-9.2.1-sources.jar", {"com/cronutils/Foo.java": b"x"})
check("REQ-516f: SNAPSHOT / classifier file names keep the full suffix (out of the supported list, fail-closed)",
      (_ap8.cron_lib_versions([_snap8]), _ap8.cron_lib_versions([_src8])), ({"cron4j": "2.2.5-SNAPSHOT"}, {"cron-utils": "9.2.1-sources"}))
(_d8 / "a").mkdir()
(_d8 / "b").mkdir()
_v8a = _zip8("a/cron-utils-9.1.0.jar", {"com/cronutils/A.class": b"x"})
_v8b = _zip8("b/cron-utils-9.2.1.jar", {"com/cronutils/A.class": b"x"})
check("REQ-516f: conflicting versions of one library on the classpath → unknown (fail-closed)", _ap8.cron_lib_versions([_v8a, _v8b]), {"cron-utils": "unknown"})
check("REQ-516f: the same version in two jars stays that version", _ap8.cron_lib_versions([_v8b, _named8, _v8b]), {"cron-utils": "9.2.1", "cron4j": "2.2.5"})
import struct as _st8  # noqa: E402
(_d8 / "c").mkdir()
_enc8 = _zip8("c/cron-utils-9.2.1.jar", {"META-INF/maven/com.cronutils/cron-utils/pom.properties": "version=9.2.0\n"})
_raw8 = bytearray(_enc8.read_bytes())
_hdr8 = _raw8.find(b"PK\x03\x04")
_raw8[_hdr8 + 8:_hdr8 + 10] = _st8.pack("<H", 99)      # 지원 안 하는 압축 방식 → NotImplementedError (중앙 디렉터리 쪽도 같이)
_cd8 = _raw8.find(b"PK\x01\x02")
_raw8[_cd8 + 10:_cd8 + 12] = _st8.pack("<H", 99)
_enc8.write_bytes(bytes(_raw8))
try:
    _corrupt8 = _ap8.cron_lib_versions([_enc8])
except Exception as _exc8:  # noqa: BLE001
    _corrupt8 = type(_exc8).__name__
check("REQ-516f: corrupt / unsupported-compression jar does not crash; file-name fallback applies", _corrupt8, {"cron-utils": "9.2.1"})
check("REQ-516f: CRON_LIB_COORDS keys equal CRON_LIB_VERSIONS keys", sorted(_ap8.CRON_LIB_COORDS), sorted(_ap8.CRON_LIB_VERSIONS))



# 4d Task 10 (M-1 완성): stale 표식 면제 규칙 통일 — SUPPORT_CLASS_NAMES 전부에 대해, 표식 줄 밖에 "bbtg" 문구가 없는 사본은 프로젝트 고유 클래스(stale 아님),
# "bbtg" 문구가 있는데 앞 5행에 표식이 없는 사본은 stale. 전제: 현재 템플릿(26 + J8·J8Http, override 포함)은 모두 표식 줄 밖에 "bbtg" 문구가 있다.
from common_lib import run_resources as _rr10  # noqa: E402
_T10_TEMPLATES = sorted(p10 for p10 in (_REPO / "skills").glob("*/templates/**/*.java")) + sorted((_REPO / "skills/common_lib/java_templates").glob("*.java"))
_T10_TEMPLATES = [p10 for p10 in _T10_TEMPLATES if "selftest" not in p10.parts]


def _t10_wo_marker(text):
    return "\n".join(l for l in text.split("\n") if l.strip() != _rr10.SUPPORT_VERSION_LINE)


check("REQ-601b: every support template (26 + J8/J8Http, all families incl. override) names \"bbtg\" outside the marker line, and the set equals SUPPORT_CLASS_NAMES",
      (sorted(p10.name for p10 in _T10_TEMPLATES if "bbtg" not in _t10_wo_marker(p10.read_text(encoding="utf-8")).lower()),
       sorted(p10.name for p10 in _T10_TEMPLATES) == sorted(_rr10.SUPPORT_CLASS_NAMES)),
      ([], True))
_t10 = Path(_tf.mkdtemp(prefix="bbtg-cl-stale10-"))
try:
    for _sub10 in ("own", "old", "cur/com/x", "cur/io/bbtg/override"):
        (_t10 / "src/test/java" / _sub10).mkdir(parents=True)
    # (1) 프로젝트 고유 CronEval·MiniJson (bbtg 문구 없음) → stale 아님 (Db·WireMockStubs 와 같은 규칙)
    (_t10 / "src/test/java/own/CronEval.java").write_text("package own;\n/** 프로젝트가 직접 쓴 cron 평가기 */\nclass CronEval {}\n", encoding="utf-8")
    (_t10 / "src/test/java/own/MiniJson.java").write_text("package own;\nclass MiniJson { static Object parse(String s) { return s; } }\n", encoding="utf-8")
    # (2) 옛 bbtg 사본(현재 템플릿에서 표식만 지움) → stale
    _old10 = {"MiniJson.java": _REPO / "skills/generate-scheduled-tests/templates/MiniJson.java",
              "DbJobAdapter.java": _REPO / "skills/generate-dbjob-tests/templates/DbJobAdapter.java",
              "KafkaProbe.java": _REPO / "skills/generate-listener-tests/templates/KafkaProbe.java"}
    for _n10, _p10 in _old10.items():
        (_t10 / "src/test/java/old" / _n10).write_text(_t10_wo_marker(_p10.read_text(encoding="utf-8")).replace("package ${PACKAGE};", "package old;", 1), encoding="utf-8")
    # (3) 현재 템플릿 사본 (1행만 치환) → stale 아님
    for _p10 in _T10_TEMPLATES:
        _txt10 = _p10.read_text(encoding="utf-8")
        _dir10 = "cur/io/bbtg/override" if _txt10.startswith("package io.bbtg.override;") else "cur/com/x"
        (_t10 / "src/test/java" / _dir10 / _p10.name).write_text(_txt10.replace("package ${PACKAGE};", "package com.x;", 1), encoding="utf-8")
    _st10 = _rr10.stale_support_classes(_t10)
    check("REQ-601b: uniform stale rule — project-own CronEval/MiniJson without \"bbtg\" pass, old bbtg copies without marker (MiniJson/DbJobAdapter/KafkaProbe) are stale, current templates pass",
          _st10, [_rr10.STALE_SUPPORT_VERSION_MSG % (n10, "src/test/java/old/" + n10) for n10 in sorted(_old10)])
finally:
    _shutil.rmtree(_t10, ignore_errors=True)


# 4d Task 10 fix 1: 4c(83d12c4, plugin 1.8.0) 템플릿 사본 — "bbtg" 문구가 없던 6종의 앞 12행 발췌(작성 시점 git show 로 고정). 일반 이름(MiniJson·CronEval)은
# 옛 템플릿 지문으로, bbtg 전용 이름(QuartzMeta·DbJobAdapter·DbScheduler16Adapter·JobRunr9Adapter)은 이름만으로 stale 이어야 한다.
_T10F_4C_HEADS = {
    'QuartzMeta.java': "package ${PACKAGE};\n\nimport java.sql.SQLException;\nimport java.time.Duration;\nimport java.time.Instant;\nimport java.util.List;\n\n/** Quartz JDBC JobStore 관측·트리거 조정 (spec §2.4). 단언 근거는 업무 DB — FIRED_TRIGGERS 는 보조. */\nfinal class QuartzMeta {\n    private QuartzMeta() {}\n\n    static String[] key(String triggerKey) { int d = triggerKey.indexOf('.'); return new String[]{triggerKey.substring(0, d), triggerKey.substring(d + 1)}; }\n",
    'MiniJson.java': 'package ${PACKAGE};\n\nimport java.util.*;\n\n/** 의존성 없는 최소 JSON 파서 — 객체/배열/문자열/숫자/불리언/null. batch-map 읽기 전용. */\nfinal class MiniJson {\n    private final String s; private int i;\n    private MiniJson(String s) { this.s = s; }\n    static Map<String, Object> parse(String json) { MiniJson p = new MiniJson(json); Object v = p.value(); if (!(v instanceof Map)) throw new IllegalArgumentException("JSON 객체가 아님"); return map(v); }\n    @SuppressWarnings("unchecked") static Map<String, Object> map(Object o) { return o instanceof Map ? (Map<String, Object>) o : Collections.emptyMap(); }\n    @SuppressWarnings("unchecked") static List<Object> list(Object o) { return o instanceof List ? (List<Object>) o : Collections.emptyList(); }\n    static String str(Object o) { return o == null ? null : String.valueOf(o); }\n',
    'CronEval.java': 'package ${PACKAGE};\n\nimport java.time.*;\nimport java.util.*;\n\n/** Spring 6필드(초 분 시 일 월 요일) / Quartz 6~7필드(마지막 연도 선택, 요일 1=SUN) / unix·cron4j 5필드(분 시 일 월 요일, 초 0 접두) cron 의 다음 발화 시각. 미지원 문법(L W # 등) → Unsupported.\n *  unix·cron4j: 요일 0·7 = SUN(별표·별표 step 은 0 부터), `?`·cron4j `|` 다중 패턴 미지원. 일·요일이 둘 다 제한(`*` 로 시작하지 않음)이면 unix 는 vixie cron 의미론(OR, cron-utils UNIX 와 같음),\n *  cron4j(SchedulingPattern.match)·spring·quartz 는 AND.\n *  Python common_lib/cron_eval.py 와 같은 알고리즘 — 두 구현은 skills/common_lib/cron_parity_cases.txt 표로 교차 검증된다. */\nfinal class CronEval {\n    static final class Unsupported extends IllegalArgumentException { Unsupported(String m) { super(m); } }\n    private static final Map<String, Integer> DOW = Map.of("SUN", 0, "MON", 1, "TUE", 2, "WED", 3, "THU", 4, "FRI", 5, "SAT", 6);\n',
    'DbJobAdapter.java': 'package ${PACKAGE};\n\nimport java.time.Instant;\nimport java.util.*;\nimport java.util.regex.Pattern;\n\n/**\n * DB 잡 라이브러리 버전 어댑터 계약(Java 쪽). 버전·라이브러리 고유 사실(테이블·상태 값·SQL·프로퍼티 키)은\n * 구현체(어댑터)에만 두고, 호출자(DbJobEnv 등)는 이 계약만 쓴다. Python 어댑터와 {@link #canonicalLines} 로 parity 를 검사한다.\n */\ninterface DbJobAdapter {\n    record Meta(Map<String, String> tables, Map<String, String> states, String instanceRecurring,\n',
    'DbScheduler16Adapter.java': 'package ${PACKAGE};\n\nimport java.time.Instant;\nimport java.util.*;\nimport java.util.regex.Matcher;\nimport java.util.regex.Pattern;\n\n/** db-scheduler 16.x 어댑터(Python dbscheduler_v16 와 SQL·능력 parity). 테이블·SQL·스케줄 문법은 여기에만 둔다. */\npublic final class DbScheduler16Adapter implements DbJobAdapter {\n    private static final String RECURRING = "dbscheduler.recurring";\n    private static final String ONETIME = "dbscheduler.onetime";\n    private static final Pattern FIXED = Pattern.compile("^FIXED_DELAY\\\\|(\\\\d+)s$");\n',
    'JobRunr9Adapter.java': 'package ${PACKAGE};\n\nimport java.sql.Timestamp;\nimport java.time.Instant;\nimport java.time.LocalDateTime;\nimport java.time.ZoneOffset;\nimport java.util.*;\n\n/** JobRunr 9.x 어댑터(Python jobrunr_v9 와 SQL·능력 parity). 테이블·상태 값·SQL 은 여기에만 둔다. */\npublic final class JobRunr9Adapter implements DbJobAdapter {\n    private static final String KIND = "jobrunr.recurring";\n    private static final String FIRST_FAILURE_MARKER = "FailedState";\n',
}
_t10f = Path(_tf.mkdtemp(prefix="bbtg-cl-stale10f-"))
try:
    (_t10f / "src/test/java/old4c").mkdir(parents=True)
    (_t10f / "src/test/java/own").mkdir(parents=True)
    for _n10f, _h10f in _T10F_4C_HEADS.items():
        (_t10f / "src/test/java/old4c" / _n10f).write_text(_h10f.replace("package ${PACKAGE};", "package old4c;", 1), encoding="utf-8")
    for _n10f in ("CronEval.java", "MiniJson.java", "JavaSerial.java", "SchemaDb.java"):   # 프로젝트 고유 일반 이름 — 검사 안 함
        (_t10f / "src/test/java/own" / _n10f).write_text("package own;\nclass %s { /* 프로젝트 고유 */ }\n" % _n10f[:-5], encoding="utf-8")
    (_t10f / "src/test/java/own/QuartzMeta.java").write_text("package own;\nclass QuartzMeta {}\n", encoding="utf-8")   # bbtg 전용 이름 — 내용 무관 stale
    check("REQ-601b: 4c (83d12c4) copies of QuartzMeta/MiniJson/CronEval/DbJobAdapter/DbScheduler16Adapter/JobRunr9Adapter (no \"bbtg\" text) are stale; "
          "project-own generic names (CronEval/MiniJson/JavaSerial/SchemaDb) pass; bbtg-specific name QuartzMeta is stale regardless of content",
          sorted(x.split(" (")[1].split(":")[0] for x in _rr10.stale_support_classes(_t10f)),
          sorted(["src/test/java/old4c/" + n for n in _T10F_4C_HEADS] + ["src/test/java/own/QuartzMeta.java"]))
    check("REQ-601b: GENERIC_SUPPORT_NAMES = Db/WireMockStubs/MiniJson/CronEval/TestSchema/SchemaDb/JavaSerial (⊆ SUPPORT_CLASS_NAMES)",
          (sorted(getattr(_rr10, "GENERIC_SUPPORT_NAMES", ())), set(getattr(_rr10, "GENERIC_SUPPORT_NAMES", ())) <= set(_rr10.SUPPORT_CLASS_NAMES)),
          (sorted(["Db.java", "WireMockStubs.java", "MiniJson.java", "CronEval.java", "TestSchema.java", "SchemaDb.java", "JavaSerial.java"]), True))
finally:
    _shutil.rmtree(_t10f, ignore_errors=True)


# 4d Task 3: source_layout (Module/Layout, Maven·Gradle 정적 해석)
from common_lib.selftest_parts import source_layout as _sp_layout  # noqa: E402
_sp_layout.run(check, _skips, (JAVAC, JAVA))

# 4d Task 4: build_adapters (계약·레지스트리 D10·Maven/Gradle 어댑터·닫힌 사유 목록)
from common_lib.selftest_parts import build_adapters as _sp_build  # noqa: E402
_sp_build.run(check, _skips, (JAVAC, JAVA))

# 4d Task 5: java_level / toolchain (Java 수준·LTS 이미지·빌드/도구 JDK 분리)
from common_lib.selftest_parts import java_level as _sp_level  # noqa: E402
_sp_level.run(check, _skips, (JAVAC, JAVA))

# 4d Task 13: test_compat / db_drivers (테스트 의존 버전 단일 출처)
from common_lib.selftest_parts import test_compat as _sp_compat  # noqa: E402
_sp_compat.run(check, _skips, (JAVAC, JAVA))

# 4d Task 15: 레이아웃 소비자 (config_sources·spring_props·inspector·sql_tables·run_resources·forms §4.5)
from common_lib.selftest_parts import layout_consumers as _sp_consumers  # noqa: E402
_sp_consumers.run(check, _skips, (JAVAC, JAVA))


# 4d Task 16: 실행기 빌드 어댑터 이행 (빌드 lint·모듈 인지 결과 파싱/커버리지·JaCoCo 사전 검사·carry T4/T5/T14·P-8)
from common_lib.selftest_parts import build_wiring as _sp_wiring  # noqa: E402
_sp_wiring.run(check, _skips, (JAVAC, JAVA))

# 4d Task 21: junit_runner (테스트 의존 캐시·javac --release N·Console Launcher·리포트 정규화·종료 코드)
from common_lib.selftest_parts import junit_runner as _sp_junit  # noqa: E402
_sp_junit.run(check, _skips, (JAVAC, JAVA))

# 4d 최종 리뷰 수정 (final-fix I-1·I-2·I-3·m-1·m-3)
from common_lib.selftest_parts import final_fixes as _sp_final  # noqa: E402
_sp_final.run(check, _skips, (JAVAC, JAVA))

def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    for name, reason in _skips:
        print(f"  SKIP  {name}: {reason}")
    print(f"\ncommon_lib selftest: {len(_results) - len(failed)}/{len(_results)} passed, {len(_skips)} skipped")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
