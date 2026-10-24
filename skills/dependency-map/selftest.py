#!/usr/bin/env python3
"""dependency-map 단위 셀프테스트 (S1: DAO 라벨 계약).

실행: python3 skills/dependency-map/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent
sys.path.append(str(_SKILL_DIR.parent))


def _load():
    spec = importlib.util.spec_from_file_location("dm_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dm_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


dm = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


# S1: DAO가 컨트롤러/서비스에 직접 주입되면 [DI]가 아니라 DAO 라벨로 표기해야
# derive-test-data가 같은 계약으로 파싱할 수 있다.
check("Repository 접미사 → Repository", dm._di_call_label("OwnerRepository"), "Repository")
check("Mapper 접미사 → Mapper", dm._di_call_label("OrderMapper"), "Mapper")
check("Dao 접미사 → Dao", dm._di_call_label("UserDao"), "Dao")
check("DAO 접미사 → Dao", dm._di_call_label("UserDAO"), "Dao")
check("Service는 DI 유지", dm._di_call_label("OrderService"), "DI")
check("빈 문자열은 DI", dm._di_call_label(""), "DI")
check("None도 DI", dm._di_call_label(None), "DI")


# ---------------------------------------------------------------------------
# D9: import 문이 없는 같은 패키지 의존성도 FQN이 해석돼야 한다.
#     import만 보던 기존 구현은 컨트롤러·서비스가 한 패키지면 FQN을 못 만들어
#     Service/Mapper/SQL/테이블 트리가 통째로 비었다.
# ---------------------------------------------------------------------------
class _FakeClass:
    def __init__(self, package, imports):
        self.package = package
        self.imports = list(imports)


_d9_root = Path(tempfile.mkdtemp()) / "src" / "main" / "java"
(_d9_root / "com" / "example" / "app").mkdir(parents=True)
for _n in ("OrderService", "OrderMapper"):
    (_d9_root / "com" / "example" / "app" / f"{_n}.java").write_text(
        f"package com.example.app;\npublic class {_n} {{}}\n", encoding="utf-8")

same_pkg = _FakeClass("com.example.app", [])          # import 문이 하나도 없다
check("D9 import 없는 같은 패키지 Service 해석",
      dm.resolve_type_fqn("OrderService", same_pkg, _d9_root),
      "com.example.app.OrderService")
check("D9 import 없는 같은 패키지 Mapper 해석",
      dm.resolve_type_fqn("OrderMapper", same_pkg, _d9_root),
      "com.example.app.OrderMapper")

imported = _FakeClass("com.example.web", ["com.example.svc.OrderService"])
check("D9 import가 있으면 import를 우선",
      dm.resolve_type_fqn("OrderService", imported, _d9_root),
      "com.example.svc.OrderService")
check("D9 제네릭/배열 표기 정규화",
      dm.resolve_type_fqn("List<OrderService>", same_pkg, _d9_root), "")
check("D9 해석 불가 타입은 빈 문자열 (기존 계약 유지)",
      dm.resolve_type_fqn("UnknownType", same_pkg, _d9_root), "")
check("D9 빈 타입명 방어", dm.resolve_type_fqn("", same_pkg, _d9_root), "")


# ---------------------------------------------------------------------------
# S2: [Static] 오분류 — 소문자 시작 수신자(지역변수/파라미터)의 인스턴스 호출이
#     식별자 내부의 대문자 부분 문자열 매칭 때문에 [Static]으로 기록되면 안 된다.
#     (예: orderRequest.getPartnerId() → "[Static] Request.getPartnerId" 오분류)
#     수신자가 독립된 대문자 시작 식별자(클래스명)일 때만 static 후보다.
#     extract_static_calls는 파서(tree-sitter/regex)와 무관하게 method.body 문자열을
#     처리하므로 이 케이스들이 두 파서 경로를 모두 커버한다.
# ---------------------------------------------------------------------------
def _static_keys(body):
    method = dm.JavaMethod(
        name="m", return_type="void", parameters=[], modifiers=[],
        is_public=True, start_line=1, end_line=1, body=body)
    java_class = dm.JavaClass(
        name="C", package="com.example", path=Path("C.java"))
    return sorted(f"{c.class_name}.{c.method_name}"
                  for c in dm.extract_static_calls(method, java_class))


check("S2 지역변수 수신자(orderRequest)는 [Static] 아님",
      _static_keys("var p = orderRequest.getPartnerId();"), [])
check("S2 지역변수 수신자(payResult)는 [Static] 아님",
      _static_keys('if (!"SUCCESS".equals(payResult.getStatus())) {}'), [])
check("S2 DI 필드 수신자(paymentClient)는 [Static] 아님",
      _static_keys("var r = paymentClient.requestPayment(id, amt);"), [])
check("S2 new 인스턴스 지역변수(smsAdapter)는 [Static] 아님",
      _static_keys("smsAdapter.sendOrderConfirmation(phone, id);"), [])
check("S2 진짜 static 유틸 호출은 유지",
      _static_keys('String rate = CacheUtil.get("exchange_rate");'),
      ["CacheUtil.get"])
check("S2 static 팩토리 호출도 유지",
      _static_keys("return OrderModel.fromRow(created);"),
      ["OrderModel.fromRow"])
check("S2 인스턴스 호출과 static 호출 혼재 시 static만",
      _static_keys("var a = orderRequest.getPhone();\n"
                   'String b = CacheUtil.get("k");\n'),
      ["CacheUtil.get"])
check("S2 프레임워크 팩토리(ResponseEntity.ok)는 제외",
      _static_keys("return ResponseEntity.ok(result);"), [])

# ---------------------------------------------------------------------------
# R9: `.` 뒤의 ALL_CAPS 수신자(enum 상수 체인)는 static 호출이 아니다.
#     절충 규칙: 매치 직전 문자가 '.'이고 수신자가 ALL_CAPS면 제외, 그 외 유지.
# ---------------------------------------------------------------------------
check("R9 enum 상수 체인(OrderStatus.CANCELLED.equals)은 [Static] 아님",
      _static_keys("if (OrderStatus.CANCELLED.equals(status)) {}"), [])
check("R9 선행 '.' 없는 ALL_CAPS 수신자(UUID.randomUUID)는 유지",
      _static_keys("String id = UUID.randomUUID().toString();"),
      ["UUID.randomUUID"])
check("R9 FQN 끝 CamelCase 수신자(StringUtil.trim)는 유지",
      _static_keys("String t = com.example.util.StringUtil.trim(s);"),
      ["StringUtil.trim"])


# ---------------------------------------------------------------------------
# N1: 비-DI 인스턴스 생성 호출(new X().m(), X v = new X(); v.m())이 의존성
#     트리에서 통째로 빠졌다 (독푸딩 실측: OrderController 42행
#     `new AES256Api().decrypt(...)` 누락 — CacheUtil.get 만 산출).
#     기존 [Static] 수집과 별도로 [New] 분류로 수집해야 한다.
# ---------------------------------------------------------------------------
def _new_keys(body):
    method = dm.JavaMethod(
        name="m", return_type="void", parameters=[], modifiers=[],
        is_public=True, start_line=1, end_line=1, body=body)
    java_class = dm.JavaClass(
        name="C", package="com.example", path=Path("C.java"))
    return sorted(f"{c.class_name}.{c.method_name}"
                  for c in dm.extract_new_instance_calls(method, java_class))


check("N1 체인 호출 new AES256Api().decrypt 수집",
      _new_keys('String d = new AES256Api().decrypt(phone, encKey);'),
      ["AES256Api.decrypt"])
check("N1 변수 대입형 new SmsAdapter(); var.send 수집",
      _new_keys("SmsAdapter smsAdapter = new SmsAdapter();\n"
                "smsAdapter.sendOrderConfirmation(phone, id);"),
      ["SmsAdapter.sendOrderConfirmation"])
check("N1 JDK 컬렉션 생성은 제외",
      _new_keys('Map<String, Object> r = new HashMap<>();\nr.put("k", v);'), [])
check("N1 ObjectMapper 등 스킵 타입 체인 호출 제외",
      _new_keys("var v = new ObjectMapper().readValue(s, Map.class);"), [])
check("N1 호출 없는 단순 생성(new Foo())은 메서드 호출이 없으면 제외",
      _new_keys("Foo f = new Foo();"), [])
check("N1 다이아몬드 제네릭 체인 호출 new ApiClient<>().call 수집 (Gemini 실측)",
      _new_keys('String r = new ApiClient<>().call(reqBody);'),
      ["ApiClient.call"])
check("N1 명시 제네릭 변수 대입형 new ApiClient<String>(); var.send 수집",
      _new_keys("ApiClient<String> apiClient = new ApiClient<String>();\n"
                "apiClient.send(payload);"),
      ["ApiClient.send"])
check("N1 제네릭 JDK 컬렉션(new ArrayList<>())은 여전히 제외",
      _new_keys('List<String> xs = new ArrayList<>();\nxs.add("a");'), [])

# 픽스처 실측: springboot-mybatis OrderController.createOrder 에서 [New] 수집
_n1_fixture = (_SKILL_DIR.parent.parent / "tests" / "springboot-mybatis" / "src"
               / "main" / "java" / "com" / "example" / "order" / "controller"
               / "OrderController.java")
_n1_parser = dm.JavaParser()
_n1_class = _n1_parser.parse_file(_n1_fixture)
_n1_method = next(m for m in _n1_class.methods if m.name == "createOrder")
_n1_keys = sorted(f"{c.class_name}.{c.method_name}"
                  for c in dm.extract_new_instance_calls(_n1_method, _n1_class))
check("N1 픽스처 실측: AES256Api.decrypt + SmsAdapter.sendOrderConfirmation",
      _n1_keys, ["AES256Api.decrypt", "SmsAdapter.sendOrderConfirmation"])

# REQ-011: 배치 진입 어댑터 — start_methods 로 서비스 트리를 구성하고 reader/writer 테이블을 병합한다
import json as _json, tempfile as _tf  # noqa: E402
_root = Path(_tf.mkdtemp()) / "src" / "main" / "java"
(_root / "a").mkdir(parents=True)
(_root / "a" / "Proc.java").write_text('''package a;
public class Proc implements org.springframework.batch.item.ItemProcessor<Order, Order> {
  private final RateClient rateClient; private final PartnerMapper partnerMapper;
  public Proc(RateClient r, PartnerMapper m) { rateClient = r; partnerMapper = m; }
  public Order process(Order item) { rateClient.getRate("USD"); partnerMapper.findFeeRate(item.getPartnerId()); return item; } }''', encoding="utf-8")
(_root / "a" / "RateClient.java").write_text("package a; @org.springframework.stereotype.Component public class RateClient { public java.math.BigDecimal getRate(String c) { return null; } }", encoding="utf-8")
(_root / "a" / "PartnerMapper.java").write_text("package a; @org.apache.ibatis.annotations.Mapper public interface PartnerMapper { java.math.BigDecimal findFeeRate(String p); }", encoding="utf-8")
(_root / "a" / "Order.java").write_text("package a; public class Order { public String getPartnerId() { return null; } }", encoding="utf-8")
(_root.parent / "resources" / "mapper").mkdir(parents=True)
(_root.parent / "resources" / "mapper" / "PartnerMapper.xml").write_text('<mapper namespace="a.PartnerMapper"><select id="findFeeRate">SELECT FEE_RATE FROM PARTNER WHERE PARTNER_ID = #{p}</select></mapper>', encoding="utf-8")
_bm = Path(_tf.mkdtemp()) / "settlementJob.json"
_bm.write_text(_json.dumps({"kind": "batch_job", "name": "settlementJob", "file_stem": "settlementJob", "source_file": "x",
    "steps": [{"name": "s", "type": "chunk", "reader": {"class": "org.springframework.batch.item.database.JdbcCursorItemReader", "start_method": None, "input_tables": [{"name": "ORDERS", "where_columns": ["PARTNER_ID", "STATUS"]}]},
               "processor": {"class": "a.Proc", "start_method": "process"},
               "writer": {"class": "org.springframework.batch.item.database.JdbcBatchItemWriter", "start_method": None, "output_tables": ["SETTLEMENT"], "write_mode": "insert"}}],
    "input_axes": [], "launch": {}, "parallel_safety": {}}), encoding="utf-8")
from common_lib.entry_point import load_batch_map  # noqa: E402
_eps, _tables = dm.build_batch_endpoints(load_batch_map(_bm), _root, dm.find_mapper_root(_root), dm.JavaParser(), "mybatis")
check("REQ-011: 시작 메서드 1개 → EndpointInfo 1개", [(e.http_method, e.path, e.handler_method) for e in _eps], [("BATCH", "settlementJob", "process")])
_md = dm.generate_markdown("settlementJob", "a", "a.Proc", _eps, {"applies": False, "note": "배치 진입점 — 인터셉터 없음"}, _tables, entry_kind="batch", batch_map=_json.loads(_bm.read_text()))
check("REQ-011: [DI] RateClient.getRate", "[DI] RateClient.getRate" in _md, True)
check("REQ-011: [Mapper] PartnerMapper.findFeeRate", "[Mapper] PartnerMapper.findFeeRate" in _md, True)
check("REQ-011: 테이블 요약에 ORDERS/SETTLEMENT/PARTNER", all(t in _md for t in ("ORDERS", "SETTLEMENT", "PARTNER")), True)
_tree = _md.split("## 의존성 트리", 1)[1].split("## DB 테이블", 1)[0]
check("REQ-011: 의존성 트리 섹션에 reader/writer [Table] 라인 (derive-test-data 파서 계약)", "[Table] ORDERS" in _tree and "[Table] SETTLEMENT" in _tree, True)
check("REQ-011: 인터셉터 섹션 없음", "인터셉터/필터 DB 의존성" in _md, False)


# 2차 REQ-144c: --entry-kind scheduled — settleDaily 루트 + [Table] ORDERS/SETTLEMENT (1차 Runner 경로와 동일 렌더)
import subprocess as _sp  # noqa: E402
_FIX_S = _SKILL_DIR.parent.parent / "tests" / "springboot-scheduled"
_s_out = Path(_tf.mkdtemp())
_ib = _sp.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--scheduled",
               "com.example.settle.schedule.SettleScheduler#settleDaily", "--path", str(_FIX_S), "--out", str(_s_out / "bm")],
              capture_output=True, text=True)
_s_maps = sorted((_s_out / "bm").rglob("*.json"))
check("REQ-144c: inspect-batch 가 scheduled batch-map 생성", (_ib.returncode, len(_s_maps) >= 1), (0, True))
_dmr = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(_s_maps[0]),
                "--src-root", str(_FIX_S / "src/main/java"), "--output", str(_s_out / "dm")], capture_output=True, text=True) if _s_maps else None
_dm_files = sorted((_s_out / "dm").glob("*.md"))
_dm_text = _dm_files[0].read_text(encoding="utf-8") if _dm_files else ""
check("REQ-144c: scheduled rc 0 + 산출 .md", (_dmr.returncode if _dmr else None, len(_dm_files)), (0, 1))
check("REQ-144c: 루트 SettleScheduler.settleDaily", "SettleScheduler.settleDaily" in _dm_text, True)
check("REQ-144c: [Table] ORDERS / SETTLEMENT", "[Table] ORDERS" in _dm_text and "[Table] SETTLEMENT" in _dm_text, True)
check("REQ-144c: 루트 라벨 [Scheduled]", "[Scheduled]" in _dm_text, True)
_ibq = _sp.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--quartz", "settle.nightly",
                "--path", str(_FIX_S), "--output", str(_s_out / "bmq")], capture_output=True, text=True)
_q_maps = sorted((_s_out / "bmq").rglob("*.json"))
_dmq = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(_q_maps[0]),
                "--src-root", str(_FIX_S / "src/main/java"), "--output", str(_s_out / "dmq")], capture_output=True, text=True) if _q_maps else None
_dmq_files = sorted((_s_out / "dmq").glob("*.md"))
_dmq_text = _dmq_files[0].read_text(encoding="utf-8") if _dmq_files else ""
check("REQ-144c: quartz rc 0 + 산출 .md", (_ibq.returncode, _dmq.returncode if _dmq else None, len(_dmq_files)), (0, 0, 1))
check("REQ-144c: 루트 라벨 [Quartz] (≠ [Scheduled])", ("[Quartz]" in _dmq_text, "[Scheduled]" in _dmq_text), (True, False))

# 3a차 REQ-250a: --entry-kind listener — 시작 메서드 1개에서 OrderLedgerMapper.upsert 까지 (Runner 경로 재사용)
_FIX_L = _SKILL_DIR.parent.parent / "tests" / "springboot-listener"
_l_out = Path(_tf.mkdtemp())
_ibl = _sp.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--path", str(_FIX_L), "--listener",
                "com.example.order.listener.OrderEventListener#onOrderCreated", "--output", str(_l_out / "bm")], capture_output=True, text=True)
_l_maps = sorted((_l_out / "bm").rglob("order-event-listener-on-order-created.json"))
check("REQ-250a: inspect-batch 가 listener batch-map 생성", (_ibl.returncode, len(_l_maps)), (0, 1))
_dml = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "listener", "--batch-map", str(_l_maps[0]),
                "--src-root", str(_FIX_L / "src/main/java"), "--output", str(_l_out / "dm")], capture_output=True, text=True) if _l_maps else None
_dml_files = sorted((_l_out / "dm").glob("*.md"))
_dml_text = _dml_files[0].read_text(encoding="utf-8") if _dml_files else ""
check("REQ-250a: listener rc 0 + 산출 .md (file_stem 단일 정의)", (_dml.returncode if _dml else None, [f.name for f in _dml_files]), (0, ["order-event-listener-on-order-created.md"]))
check("REQ-250a: 루트 OrderEventListener.onOrderCreated → OrderLedgerMapper.upsert → [Table] ORDER_LEDGER",
      ("OrderEventListener.onOrderCreated" in _dml_text, "OrderLedgerMapper.upsert" in _dml_text, "[Table] ORDER_LEDGER" in _dml_text), (True, True, True))
check("REQ-250a: 루트 라벨 [Listener] (≠ [Scheduled])", ("[Listener]" in _dml_text, "[Scheduled]" in _dml_text), (True, False))


# 3b차 REQ-365a: --entry-kind dbjob — notify-user 시작 메서드(NotifyService#notify)에서 NotificationMapper 까지
# 입력은 plan-tests 가 커밋한 batch-map 사본(gitignore 산출물 비의존, C16)
_FIX_D = _SKILL_DIR.parent.parent / "tests" / "springboot-dbjob"
_BM_D = _SKILL_DIR.parent / "plan-tests" / "selftest_support" / "dbjob" / "dbscheduler-notify-user.json"
_d_out = Path(_tf.mkdtemp())
_dmd = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "dbjob", "--batch-map", str(_BM_D),
                "--src-root", str(_FIX_D / "src/main/java"), "--output", str(_d_out / "dm")], capture_output=True, text=True)
_dmd_files = sorted((_d_out / "dm").glob("*.md"))
_dmd_text = _dmd_files[0].read_text(encoding="utf-8") if _dmd_files else ""
check("REQ-365a: dbjob rc 0 + 산출 .md (file_stem 단일 정의)", (_dmd.returncode, [f.name for f in _dmd_files]), (0, ["dbscheduler-notify-user.md"]))
check("REQ-365a: NotifyService.notify → NotificationMapper 도달", ("NotifyService.notify" in _dmd_text, "NotificationMapper" in _dmd_text), (True, True))
check("REQ-365a: 루트 라벨 [DbJob] (≠ [Listener]/[Scheduled])", ("[DbJob]" in _dmd_text, "[Listener]" in _dmd_text, "[Scheduled]" in _dmd_text), (True, False, False))


# 4a REQ-505b: --entry-kind scheduled 가 resident_loop batch-map 을 [Resident] 로 렌더
_FIX_R = _SKILL_DIR.parent.parent / "tests" / "springboot-resident"
_r_out = Path(_tf.mkdtemp())
_ibr = _sp.run([sys.executable, str(_SKILL_DIR.parent / "inspect-batch" / "cli.py"), "--resident", "com.example.resident.loop.HeartbeatRunner#run",
                "--path", str(_FIX_R), "--output", str(_r_out / "bm")], capture_output=True, text=True)
_r_maps = sorted((_r_out / "bm").glob("*.json"))
_dmr2 = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(_r_maps[0]),
                 "--src-root", str(_FIX_R / "src/main/java"), "--output", str(_r_out / "dm")], capture_output=True, text=True) if _r_maps else None
_r_text = "".join(f.read_text(encoding="utf-8") for f in sorted((_r_out / "dm").glob("*.md")))
check("REQ-505b: resident 루트 라벨·테이블 노드", (_ibr.returncode, _dmr2.returncode if _dmr2 else None, "[Resident] 시작 시 루프" in _r_text, "[Table] HEARTBEAT" in _r_text),
      (0, 0, True, True))



# 4b REQ-505b: executor_task(F8)·비 Boot quartz_job(F3) — 저장된 file_stem 으로 산출, 시작 메서드는 Runnable·Job 클래스, 루트 라벨 [Executor]/[Quartz]
# 입력 batch-map 은 여기서 만든다(tree-sitter 없는 compat-py39 에서도 inspect-batch 비의존)
import json as _json  # noqa: E402
_x_root = Path(_tf.mkdtemp())
(_x_root / "src/main/java/com/example/jx").mkdir(parents=True)
(_x_root / "src/main/java/com/example/jx/Main.java").write_text(
    "package com.example.jx;\npublic class Main {\n    public static void main(String[] a) { }\n    static void export() { }\n}\n", encoding="utf-8")
(_x_root / "src/main/java/com/example/jx/ReportAJob.java").write_text(
    "package com.example.jx;\npublic class ReportAJob implements org.quartz.Job {\n    public void execute(org.quartz.JobExecutionContext c) { }\n}\n", encoding="utf-8")
_x_bm = {"kind": "executor_task", "name": "com.example.jx.Main#main@3", "file_stem": "stored-exec-stem", "pascal_name": "MainMain3",
         "source_file": str(_x_root / "src/main/java/com/example/jx/Main.java"),
         "task": {"api": "executor", "site": {"class": "com.example.jx.Main", "method": "main", "line": 3, "ordinal": 3},
                  "runnable": {"class": "com.example.jx.Main", "method": "export"}},
         "parallel_safety": {"tables": [{"name": "EXPORT_LOG", "access": "insert"}]}}
_q_bm = {"kind": "quartz_job", "name": "schedA/report.dailyReport", "file_stem": "report-daily-report-sched-a", "pascal_name": "ReportDailyReportSchedA",
         "runtime": "spring", "form": "F3", "source_file": str(_x_root / "src/main/java/com/example/jx/ReportAJob.java"),
         "quartz": {"sched_name": "schedA", "job_key": "report.dailyReport", "job_class": "com.example.jx.ReportAJob", "job_class_kind": "Job"},
         "parallel_safety": {"tables": [{"name": "REPORT_A", "access": "insert"}]}}
for _tag, _bm, _stem, _label, _start, _table in (("executor_task", _x_bm, "stored-exec-stem", "[Executor]", "com.example.jx.Main", "[Table] EXPORT_LOG"),
                                                 ("non-Boot quartz_job", _q_bm, "report-daily-report-sched-a", "[Quartz]", "com.example.jx.ReportAJob",
                                                  "[Table] REPORT_A")):
    (_x_root / ("%s.json" % _stem)).write_text(_json.dumps(_bm), encoding="utf-8")
    _dmx = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", "scheduled", "--batch-map", str(_x_root / ("%s.json" % _stem)),
                    "--src-root", str(_x_root / "src/main/java"), "--output", str(_x_root / ("dm-" + _stem))], capture_output=True, text=True)
    _x_files = sorted((_x_root / ("dm-" + _stem)).glob("*.md"))
    _x_text = _x_files[0].read_text(encoding="utf-8") if _x_files else ""
    check("REQ-505b: %s → 저장 file_stem 산출물·루트 라벨 %s·시작 클래스·테이블 노드" % (_tag, _label),
          (_dmx.returncode, [f.name for f in _x_files], _label in _x_text, "시작 클래스: `%s`" % _start in _x_text, _table in _x_text, "[Scheduled]" in _x_text),
          (0, [_stem + ".md"], True, True, True, False))

# 4c REQ-505b: cron_main(F9) — 1회 실행형은 batch 모드, 상주형은 scheduled 모드. 직접 JDBC 라 호출 트리에 안 잡히는 테이블을
# batch-map parallel_safety 로 보강하고 루트 라벨 [CronMain] (저장 file_stem 산출물)
(_x_root / "src/main/java/com/example/os").mkdir(parents=True)
(_x_root / "src/main/java/com/example/os/ExportMain.java").write_text(
    "package com.example.os;\npublic class ExportMain {\n    public static void main(String[] a) { }\n}\n", encoding="utf-8")
_cm_bm = {"kind": "cron_main", "name": "com.example.os.ExportMain#export@0", "file_stem": "export-main-export", "pascal_name": "ExportMainExport",
          "lifecycle": "terminating", "scheduler": "one_shot", "source_file": str(_x_root / "src/main/java/com/example/os/ExportMain.java"),
          "start_method": {"class": "com.example.os.ExportMain", "method": "main"},
          "parallel_safety": {"tables": [{"name": "EXPORT_INPUT", "access": "read"}, {"name": "EXPORT_RESULT", "access": "insert"}]}}
_cm_res = []
for _mode, _lc in (("batch", "terminating"), ("scheduled", "resident")):
    (_x_root / ("cm-%s.json" % _mode)).write_text(_json.dumps(dict(_cm_bm, lifecycle=_lc)), encoding="utf-8")
    _dmc = _sp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry-kind", _mode, "--batch-map", str(_x_root / ("cm-%s.json" % _mode)),
                    "--src-root", str(_x_root / "src/main/java"), "--output", str(_x_root / ("dm-cm-" + _mode))], capture_output=True, text=True)
    _cm_files = sorted((_x_root / ("dm-cm-" + _mode)).glob("*.md"))
    _cm_text = _cm_files[0].read_text(encoding="utf-8") if _cm_files else ""
    _cm_res.append((_dmc.returncode, [f.name for f in _cm_files], "[CronMain]" in _cm_text, "[Table] EXPORT_INPUT" in _cm_text,
                    "[Table] EXPORT_RESULT" in _cm_text, "[Scheduled]" in _cm_text))
check("REQ-505b: cron_main (batch one_shot · scheduled resident) → 저장 file_stem 산출물·루트 라벨 [CronMain]·batch-map 테이블 노드",
      _cm_res, [(0, ["export-main-export.md"], True, True, True, False)] * 2)


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\ndependency-map selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
