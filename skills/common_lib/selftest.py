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
       all(any(ch in r[0].split()[3] + r[0].split()[5] for r in _parity if r[4] == "UNSUPPORTED") for ch in "LW#")),
      (True, True, True, True))
check("REQ-162f: spring 요일 */2 = MON,WED,FRI,SUN (Spring CronExpression 과 같은 시작값 1)", sorted(_ce.parse("0 0 3 * * */2")[0][5]), [0, 1, 3, 5])
check("REQ-162f: quartz 요일 MON,7 → MON,SAT / */2 → SUN,TUE,THU,SAT / 2/2 → MON,WED,FRI",
      [sorted(_ce.parse("0 0 3 ? * " + f, "quartz")[0][5]) for f in ("MON,7", "*/2", "2/2")], [[1, 6], [0, 2, 4, 6], [1, 3, 5]])


# REQ-117 / REQ-126: 기동 프로브의 순수 함수 (Docker 경로는 E2E 에서 검증)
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
      ["project_dir", "build", "release", "javac", "extra_sources"])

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
_golden = _json.loads((_HERE / "selftest_support" / "entry_point_golden.json").read_text(encoding="utf-8"))
for _name, _want in sorted(_golden.items()):
    _got = [[s.class_fqn, s.method_name, s.role] for s in load_batch_map(_HERE / "selftest_support" / "entry_point_inputs" / _name).start_methods]
    check("REQ-403a: 기존 kind 불변 %s" % _name, _got, _want)
check("REQ-403a: 골든 입력 5종", sorted(_golden), ["batch_job.json", "message_listener.json", "quartz_job.json", "runner.json", "scheduled_method.json"])


# REQ-352·353·354d·344d: shared_sut (3a 공유 SUT 수명주기 추출)
from common_lib import shared_sut as _ss  # noqa: E402
def _leak(names, registry_lines, suffixes):
    st = _ss.SharedState(); st.run_id = "ab12"; st.schema_base = "orderdb"; st.dialect = "mysql"; st.label_leaks = []
    st.registry = _tmp_registry(registry_lines)
    return _ss.leak_scan_base(st, suffixes, show_databases=lambda: names)
check("REQ-353a: dbj 발견", "schema:orderdb_Tab12dbj" in _leak(["orderdb_Tab12dbj"], [], ("dbj",)), True)
check("REQ-353b: shr 발견(3a 불변)", "schema:orderdb_Tab12shr" in _leak(["orderdb_Tab12shr"], [], ("shr",)), True)
check("REQ-353c: 다른 run-id·접두 겹침 무시",
      _leak(["orderdb_Tzz99dbj", "orderdb_Tab12dbjx", "orderdb_Tzz99shr"], [], ("dbj", "shr")), [])
check("REQ-353d: 레지스트리 잔존 DROP 대상", _ss.registered_schemas(_tmp_registry(["+orderdb_Tab12dbj"])), {"orderdb_Tab12dbj"})
check("REQ-354d: db_exec_command postgresql 정본(C6)", _ss.db_exec_command(["docker", "compose", "-p", "p"], "postgresql", "postgres", "x", "dbjobdb"),
      ["docker", "compose", "-p", "p", "exec", "-T", "db", "psql", "-U", "postgres", "-d", "dbjobdb", "-tA", "-c"])
check("REQ-354d: db_exec_command mysql", _ss.db_exec_command(["docker", "compose", "-p", "p"], "mysql", "root", "pw", "dbjobdb")[-4:],
      ["dbjobdb", "-N", "-B", "-e"])
for args, want in [((0, False, False, False), 0), ((0, True, False, True), 130), ((1, False, False, True), 1), ((0, False, True, False), 1),
                   ((3, False, True, False), 3), ((0, False, False, True), 4), ((3, False, False, True), 3), ((1, True, True, True), 130)]:
    check("REQ-344d: exit_code%r" % (args,), _ss.exit_code(*args), want)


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
