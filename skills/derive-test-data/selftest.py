#!/usr/bin/env python3
"""derive-test-data 단위 셀프테스트 (S1: dependency-map 산출물 파싱 계약, S2: DDL 타입 오버레이).

실행: python3 skills/derive-test-data/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("dtd_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dtd_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


dtd = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def _parse(md: str) -> dict:
    d = Path(tempfile.mkdtemp())
    f = d / "X.md"
    f.write_text(md, encoding="utf-8")
    return dtd._parse_dependency_tree(str(f))


HEADER = "# X\n\n## 의존성 트리\n\n### create (POST /x)\n\n```\ncreate\n"

# S1-a: 현재 계약 — DAO 라벨
info = _parse(HEADER + "├── [Repository] OwnerRepository.findByLastName\n```\n")
check("[Repository] 라벨 인식",
      [(r["class"], r["method"]) for r in info["repositories"]],
      [("OwnerRepository", "findByLastName")])

# S1-b: 구버전 산출물 호환 — DAO가 [DI]로 찍힌 경우도 인식해야 exit 1이 나지 않는다
info = _parse(HEADER + "├── [DI] OwnerRepository.findByLastName\n```\n")
check("[DI] + Repository 접미사 인식",
      [(r["class"], r["method"]) for r in info["repositories"]],
      [("OwnerRepository", "findByLastName")])

info = _parse(HEADER + "├── [Call] OrderMapper.insertOrder\n```\n")
check("[Call] + Mapper 접미사 인식",
      [(m["class"], m["method"]) for m in info["mappers"]],
      [("OrderMapper", "insertOrder")])

# 일반 서비스는 DAO로 오인하지 않는다
info = _parse(HEADER + "├── [DI] OrderService.createOrder\n```\n")
check("[DI] 서비스는 DAO 아님",
      (info["mappers"], info["repositories"]), ([], []))

# 라벨 오분류 보정: [Mapper] 라벨인데 클래스명이 Repository면 repositories로 이동
info = _parse(HEADER + "├── [Mapper] OwnerRepository.save\n```\n")
check("라벨 오분류 보정 (Mapper 라벨 + Repository 이름)",
      ([m["class"] for m in info["mappers"]], [r["class"] for r in info["repositories"]]),
      ([], ["OwnerRepository"]))

# 인터셉터 섹션과 의존성 트리 섹션을 구분해서 수집한다
md = ("# X\n\n## 인터셉터/필터 DB 의존성\n\n```\n"
      "[Interceptor] → AuthService.validateApiKey\n"
      "  └── [Repository] AuthRepository.findByApiKey\n```\n\n"
      + HEADER + "├── [Repository] OwnerRepository.save\n```\n")
info = _parse(md)
check("인터셉터 DAO는 별도 수집",
      [r["class"] for r in info["interceptor_repositories"]], ["AuthRepository"])
check("트리 DAO는 repositories에",
      [r["class"] for r in info["repositories"]], ["OwnerRepository"])

# 테이블 추출
info = _parse(HEADER + "├── [Repository] R.f\n│   └── [Table] ORDERS (ID, NAME)\n```\n")
check("[Table] 추출", info["tables"], ["ORDERS"])


# ---------------------------------------------------------------------------
# S2: DDL 기반 컬럼 타입/PK 확정 (MyBatis 경로) — DDL이 있으면 추정 대신 DDL을 쓴다
# ---------------------------------------------------------------------------

def _load_ddl_parser():
    spec = importlib.util.spec_from_file_location("dtd_ddl", _SKILL_DIR / "ddl_parser.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["dtd_ddl"] = mod
    spec.loader.exec_module(mod)
    return mod


ddlp = _load_ddl_parser()

_DDL = """
CREATE TABLE `ORDERS` (
  `ORDER_ID` bigint(20) NOT NULL AUTO_INCREMENT COMMENT '주문 ID',
  `PHONE` varchar(12) NOT NULL COMMENT '휴대폰 번호',
  `GIFT_NO` varchar(20) DEFAULT NULL COMMENT '쿠폰 번호',
  `AMOUNT` int(11) NOT NULL DEFAULT 0 COMMENT '금액',
  `STATUS` varchar(10) NOT NULL DEFAULT 'PENDING' COMMENT '상태',
  PRIMARY KEY (`ORDER_ID`),
  KEY `IDX_ORDERS_GIFT_NO` (`GIFT_NO`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='주문';
"""

ddl_tables = ddlp.parse_ddl(_DDL)
_orders = ddl_tables.get("orders", {}).get("columns", {})
check("DDL: ORDER_ID → BIGINT/Long/PK/AUTO_INCREMENT",
      (_orders.get("order_id", {}).get("db_type"),
       _orders.get("order_id", {}).get("java_type"),
       _orders.get("order_id", {}).get("is_pk"),
       _orders.get("order_id", {}).get("is_generated")),
      ("BIGINT", "Long", True, True))
check("DDL: AMOUNT → INT, PK 아님, NOT NULL",
      (_orders.get("amount", {}).get("db_type"),
       _orders.get("amount", {}).get("is_pk"),
       _orders.get("amount", {}).get("is_nullable")),
      ("INT", False, False))
check("DDL: GIFT_NO → VARCHAR(20), PK 아님, nullable",
      (_orders.get("gift_no", {}).get("db_type"),
       _orders.get("gift_no", {}).get("is_pk"),
       _orders.get("gift_no", {}).get("is_nullable")),
      ("VARCHAR(20)", False, True))
check("DDL: PHONE → VARCHAR(12), length 12",
      (_orders.get("phone", {}).get("db_type"),
       _orders.get("phone", {}).get("length")),
      ("VARCHAR(12)", 12))


class _Col:
    """entity_inspector.ColumnMapping과 동일 속성의 경량 스텁 (tree-sitter 의존 회피)"""
    def __init__(self, db_column, db_type, java_type="String", is_pk=False):
        self.db_column = db_column
        self.db_type = db_type
        self.java_type = java_type
        self.is_pk = is_pk
        self.is_nullable = not is_pk
        self.is_generated = False
        self.generation_strategy = ""
        self.length = 255
        self.type_source = ""


class _Entity:
    def __init__(self, table_name, columns):
        self.table_name = table_name
        self.columns = columns


# 추정 결과(결함 재현): order_id VARCHAR(50) pk, gift_no pk, amount VARCHAR(255)
_ent = _Entity("orders", [
    _Col("order_id", "VARCHAR(50)", "String", is_pk=True),
    _Col("gift_no", "VARCHAR(50)", "String", is_pk=True),
    _Col("amount", "VARCHAR(255)", "String"),
    _Col("custom_col", "VARCHAR(255)", "String"),
])
ddlp.apply_ddl_overlay([_ent], ddl_tables)
_by = {c.db_column: c for c in _ent.columns}
check("overlay: order_id 타입/PK를 DDL로 교정 + type_source=ddl",
      (_by["order_id"].db_type, _by["order_id"].java_type, _by["order_id"].is_pk,
       _by["order_id"].is_generated, _by["order_id"].type_source),
      ("BIGINT", "Long", True, True, "ddl"))
check("overlay: gift_no PK 강등 (DDL에 PK 아님)",
      (_by["gift_no"].is_pk, _by["gift_no"].type_source), (False, "ddl"))
check("overlay: amount → INT/Integer",
      (_by["amount"].db_type, _by["amount"].java_type), ("INT", "Integer"))
check("overlay: DDL에 없는 컬럼은 추정 유지 + type_source=inferred",
      (_by["custom_col"].db_type, _by["custom_col"].type_source),
      ("VARCHAR(255)", "inferred"))

# DDL이 아예 없으면 전부 inferred로 표시
_ent2 = _Entity("orders", [_Col("order_id", "VARCHAR(50)", "String", is_pk=True)])
ddlp.apply_ddl_overlay([_ent2], {})
check("overlay: DDL 부재 시 type_source=inferred + 추정값 유지",
      (_ent2.columns[0].db_type, _ent2.columns[0].type_source),
      ("VARCHAR(50)", "inferred"))

# DDL 파일 자동 발견: .bbtg/references/*.sql, db/*.sql, docker/init-db/*.sql
_tmp = Path(tempfile.mkdtemp())
(_tmp / "db").mkdir()
(_tmp / "db" / "schema.sql").write_text(_DDL, encoding="utf-8")
check("discover_ddl_paths: db/*.sql 발견",
      [Path(x).name for x in ddlp.discover_ddl_paths(str(_tmp))], ["schema.sql"])


# ---------------------------------------------------------------------------
# R3/R4: 워드 경계 없는 프리픽스 매칭으로 INDEX_NO/CHECK_YN/CONSTRAINT_CD 컬럼이
#     소실되고, 인라인 PRIMARY KEY 컬럼이 is_nullable=True로 남는 문제
# ---------------------------------------------------------------------------
_DDL_R3 = """
CREATE TABLE T2 (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  INDEX_NO bigint(20) NOT NULL,
  CHECK_YN varchar(1) DEFAULT 'N',
  CONSTRAINT_CD varchar(10) NOT NULL,
  KEY idx_t2 (INDEX_NO)
);
"""
_t2 = ddlp.parse_ddl(_DDL_R3).get("t2", {}).get("columns", {})
check("R3 INDEX_NO 컬럼 소실되지 않음", _t2.get("index_no", {}).get("db_type"), "BIGINT")
check("R3 CHECK_YN 컬럼 파싱", _t2.get("check_yn", {}).get("db_type"), "VARCHAR(1)")
check("R3 CONSTRAINT_CD 컬럼 파싱",
      _t2.get("constraint_cd", {}).get("db_type"), "VARCHAR(10)")
check("R3 KEY 인덱스 정의는 여전히 컬럼 아님", "idx_t2" in _t2, False)
check("R4 인라인 PRIMARY KEY → is_pk + NOT NULL + generated",
      (_t2.get("id", {}).get("is_pk"), _t2.get("id", {}).get("is_nullable"),
       _t2.get("id", {}).get("is_generated")), (True, False, True))

# ---------------------------------------------------------------------------
# R12: mapper_inspector 수동 인자 루프 — --format/--ddl-path가 마지막 인자면
#     IndexError로 죽던 문제 (경계 방어)
# ---------------------------------------------------------------------------
import os
import subprocess
_mi = _SKILL_DIR / "mapper_inspector.py"
_mi_xml = _tmp / "sample_mapper.xml"
_mi_xml.write_text('<mapper namespace="X">\n<select id="s">SELECT A FROM T1</select>\n</mapper>\n',
                   encoding="utf-8")
_mi_env = dict(os.environ, PYTHONPATH=str(_SKILL_DIR.parent))
for _flag in ("--format", "--ddl-path"):
    _proc = subprocess.run([sys.executable, str(_mi), str(_mi_xml), _flag],
                           capture_output=True, text=True, env=_mi_env)
    check(f"R12 {_flag} 값 누락 시 IndexError 없음",
          "IndexError" in (_proc.stderr or ""), False)
    check(f"R12 {_flag} 값 누락에도 임포트/기본 동작 정상 (traceback 없음)",
          "Traceback" in (_proc.stderr or ""), False)


# ---------------------------------------------------------------------------
# A1: SQL 별칭 컬럼의 엔티티 오귀속(환각) — 2개 별칭 조인 쿼리에서 별칭 A
#     (API_CREDENTIAL)의 WHERE/SELECT 컬럼(ACCESS_KEY 등)이 PARTNER 엔티티에도
#     귀속되어, DDL에 없는 access_key VARCHAR(255) 류가 type_source:inferred로
#     생성됐다 (Claude 독푸딩 실측). 한정자(별칭)가 붙은 컬럼은 그 별칭의
#     테이블에만 귀속돼야 한다.
# ---------------------------------------------------------------------------
import json as _json

_a1_dir = Path(tempfile.mkdtemp())
_a1_xml = _a1_dir / "AuthMapper.xml"
_a1_xml.write_text('''<?xml version="1.0" encoding="UTF-8"?>
<mapper namespace="com.example.AuthMapper">

    <select id="getApiAuth" resultType="map">
        SELECT A.API_ID, A.ACCESS_KEY, A.SERVICE_ID,
               P.PARTNER_SEQ, P.PARTNER_NAME, P.STATUS
        FROM API_CREDENTIAL A
             LEFT JOIN PARTNER P ON A.CP_ID = P.CP_ID
        WHERE A.API_ID = #{apiId}
          AND A.ACCESS_KEY = #{accessKey}
          AND A.SERVICE_ID = #{serviceId}
    </select>

    <select id="getPartnerSummary" resultType="map">
        SELECT A.KEY_TYPE AS credType, P.PARTNER_NAME AS partnerName
        FROM API_CREDENTIAL A
             LEFT JOIN PARTNER P ON A.CP_ID = P.CP_ID
        WHERE P.STATUS = #{status}
    </select>

</mapper>
''', encoding="utf-8")

_a1_proc = subprocess.run(
    [sys.executable, str(_mi), str(_a1_xml), "--format", "json"],
    capture_output=True, text=True, env=_mi_env)
try:
    _a1_entities = _json.loads(_a1_proc.stdout)
except _json.JSONDecodeError:
    _a1_entities = []
_a1_cols = {}
for _ent3 in (_a1_entities if isinstance(_a1_entities, list) else []):
    if isinstance(_ent3, dict) and "table_name" in _ent3:
        _a1_cols[_ent3["table_name"]] = {c.get("db_column") for c in _ent3.get("columns", [])}

_a1_partner = _a1_cols.get("partner", set())
_a1_cred = _a1_cols.get("api_credential", set())

check("A1 별칭 A(WHERE) 컬럼이 PARTNER에 오귀속되지 않음",
      sorted(_a1_partner & {"access_key", "api_id", "service_id"}), [])
check("A1 별칭 A(WHERE) 컬럼은 API_CREDENTIAL에 귀속",
      sorted(_a1_cred & {"access_key", "api_id", "service_id"}),
      ["access_key", "api_id", "service_id"])
check("A1 별칭 P의 WHERE 컬럼(STATUS)은 PARTNER에 귀속", "status" in _a1_partner, True)
check("A1 별칭 P의 WHERE 컬럼(STATUS)이 API_CREDENTIAL에 오귀속되지 않음",
      "status" in _a1_cred, False)
check("A1 ON 절 조인 키는 양쪽 모두 귀속 (A.CP_ID = P.CP_ID)",
      ("cp_id" in _a1_cred, "cp_id" in _a1_partner), (True, True))
check("A1 SELECT AS 별칭 컬럼도 자기 별칭 테이블로 (P.PARTNER_NAME AS partnerName)",
      ("partner_name" in _a1_partner, "partner_name" in _a1_cred), (True, False))
check("A1 SELECT AS 별칭 컬럼 A.KEY_TYPE은 API_CREDENTIAL에만",
      ("key_type" in _a1_cred, "key_type" in _a1_partner), (True, False))

# REQ-014: DDL 전용 테이블 보강 -- load_ddl_files 실제 구조
_ddl_dir = Path(tempfile.mkdtemp())
(_ddl_dir / "init-schema.sql").write_text(
    "CREATE TABLE ORDERS (order_id VARCHAR(32) PRIMARY KEY, amount DECIMAL(15,2) NOT NULL);\n",
    encoding="utf-8")
_ent = dtd.ddl_only_table_entries(["ORDERS", "PARTNER", "MISSING"], {"PARTNER"}, [str(_ddl_dir / "init-schema.sql")])
check("REQ-014 DDL 전용 보강: PARTNER(커버됨)/MISSING(DDL 없음) 제외, ORDERS만",
      [e["table_name"] for e in _ent], ["ORDERS"])
_c0 = _ent[0]["columns"][0] if _ent else {}
check("REQ-014 DDL 전용 보강 첫 컬럼 db_column", _c0.get("db_column"), "ORDER_ID")
check("REQ-014 DDL 전용 보강 is_pk", _c0.get("is_pk"), True)
check("REQ-014 DDL 전용 보강 type_source", _c0.get("type_source"), "ddl")
check("REQ-014 DDL 전용 보강 db_type 정규화", _c0.get("db_type"), "VARCHAR(32)")


# 2차 REQ-146: --entry "scheduled …" / "quartz …" 파서 + dependency-map 산출물 해석
check("REQ-146 scheduled 파싱", dtd.parse_entry_arg("scheduled com.example.settle.schedule.SettleScheduler#settleDaily"),
      ("scheduled", "com.example.settle.schedule.SettleScheduler#settleDaily"))
check("REQ-146 quartz 파싱", dtd.parse_entry_arg("quartz settle.nightly"), ("quartz", "settle.nightly"))
check("REQ-146 stem: scheduled", dtd.entry_artifact_stem(*dtd.parse_entry_arg("scheduled com.example.settle.schedule.SettleScheduler#settleDaily")),
      "settle-scheduler-settle-daily")
check("REQ-146 stem: quartz", dtd.entry_artifact_stem(*dtd.parse_entry_arg("quartz settle.nightly")), "settle-nightly")
check("REQ-144d: stem 은 inspect-batch 와 같은 공용 규칙 (HTTPPoller#run → http-poller-run, my_group.job → my-group-job)",
      (dtd.entry_artifact_stem(*dtd.parse_entry_arg("scheduled com.example.HTTPPoller#run")), dtd.entry_artifact_stem(*dtd.parse_entry_arg("quartz my_group.job"))),
      ("http-poller-run", "my-group-job"))
_ent_root = Path(tempfile.mkdtemp())
(_ent_root / ".bbtg/artifacts/dependency-map").mkdir(parents=True)
(_ent_root / ".bbtg/artifacts/dependency-map/settle-scheduler-settle-daily.md").write_text("# x\n", encoding="utf-8")
check("REQ-146 --entry 로 산출물 경로 해석",
      Path(dtd.resolve_entry_artifact("scheduled com.example.settle.schedule.SettleScheduler#settleDaily", str(_ent_root))).name,
      "settle-scheduler-settle-daily.md")
_bad = []
for _arg in ("scheduled com.example.X", "quartz nodot", "foo bar", "scheduled"):
    try:
        dtd.parse_entry_arg(_arg)
        _bad.append(_arg)
    except ValueError:
        pass
check("REQ-146 잘못된 --entry 형식은 ValueError", _bad, [])

# REQ-146c: --entry "scheduled …#settleDaily" + 실제 dependency-map 산출물(고정 예제 복사본) → ORDERS·SETTLEMENT 데이터 제안
import shutil
_c_ex = _SKILL_DIR.parent.parent / "examples" / "scheduled"
_c_root = Path(tempfile.mkdtemp())
(_c_root / ".bbtg" / "references").mkdir(parents=True)
shutil.copy(_c_ex / ".bbtg" / "artifacts" / "dependency-map" / "settle-scheduler-settle-daily.md", _c_root / "dm.md")
shutil.copy(_c_ex / ".bbtg" / "references" / "init-schema.sql", _c_root / ".bbtg" / "references" / "init-schema.sql")
_c_proc = subprocess.run(
    [sys.executable, str(_SKILL_DIR / "cli.py"), "--entry", "scheduled com.example.settle.schedule.SettleScheduler#settleDaily",
     "--dependency-map", str(_c_root / "dm.md"), "--project-root", str(_c_root), "--format", "json"],
    capture_output=True, text=True, env=_mi_env)
try:
    _c_out = _json.loads(_c_proc.stdout[_c_proc.stdout.index("{"):])
except (ValueError, _json.JSONDecodeError):
    _c_out = {}
check("REQ-146c: derive-test-data --entry scheduled → exit 0, tables_involved ⊇ ORDERS·SETTLEMENT",
      (_c_proc.returncode, {"ORDERS", "SETTLEMENT"} <= set(_c_out.get("tables_involved", []))), (0, True))
_c_cols = {m.get("table_name"): {c.get("db_column") for c in m.get("columns", [])} for m in _c_out.get("mapper_analyses", [])}
check("REQ-146c: 데이터 제안(mapper_analyses)이 ORDERS·SETTLEMENT 컬럼을 DDL 기준으로 포함",
      (bool(_c_cols.get("ORDERS")), bool(_c_cols.get("SETTLEMENT"))), (True, True))

# 3a차 REQ-251a/b: --entry "listener FQN#method" — 파서·file_stem 단일 정의·${TID} 상관 값 규칙
_LST = "listener com.example.order.listener.OrderEventListener#onOrderCreated"
check("REQ-251a: listener 파싱", dtd.parse_entry_arg(_LST), ("listener", "com.example.order.listener.OrderEventListener#onOrderCreated"))
check("REQ-251a: stem 은 common_lib.listener_file_stem 과 같다", dtd.entry_artifact_stem(*dtd.parse_entry_arg(_LST)), "order-event-listener-on-order-created")
_bad_l = []
for _arg in ("listener com.example.X", "listener"):
    try:
        dtd.parse_entry_arg(_arg)
        _bad_l.append(_arg)
    except ValueError:
        pass
check("REQ-251a: listener 잘못된 형식은 ValueError", _bad_l, [])
_l_root = Path(tempfile.mkdtemp())
_l_fix = _SKILL_DIR.parent.parent / "tests" / "springboot-listener"
(_l_root / ".bbtg" / "artifacts" / "dependency-map").mkdir(parents=True)
(_l_root / ".bbtg" / "artifacts" / "batch-map").mkdir(parents=True)
(_l_root / ".bbtg" / "artifacts" / "dependency-map" / "order-event-listener-on-order-created.md").write_text("# x\n", encoding="utf-8")
check("REQ-251a: --entry listener 로 산출물 경로 해석", Path(dtd.resolve_entry_artifact(_LST, str(_l_root))).name, "order-event-listener-on-order-created.md")
shutil.copy(_l_fix / ".bbtg/artifacts/batch-map/order-event-listener-on-order-created.json", _l_root / ".bbtg/artifacts/batch-map/")
_g = dtd.listener_correlation_guidance(_LST, str(_l_root))
check("REQ-251b: payload_field → 값 규칙 \"${TID}-1\" (orderId)", (_g.get("field"), _g.get("example"), _g.get("numeric")), ("orderId", "${TID}-1", False))
_nroot = Path(tempfile.mkdtemp())
(_nroot / ".bbtg/artifacts/batch-map").mkdir(parents=True)
_nbm = _json.loads((_l_fix / ".bbtg/artifacts/batch-map/order-event-listener-on-order-created.json").read_text(encoding="utf-8"))
_nbm["correlation"]["numeric_fields"] = ["orderId"]
(_nroot / ".bbtg/artifacts/batch-map/order-event-listener-on-order-created.json").write_text(_json.dumps(_nbm), encoding="utf-8")
_gn = dtd.listener_correlation_guidance(_LST, str(_nroot))
check("REQ-251b: 숫자 상관 필드 → ListenerEnv.numericId(tid, n) 지시", (_gn.get("numeric"), "ListenerEnv.numericId(tid, n)" in (_gn.get("instruction") or "")), (True, True))
_l_proc = subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry", _LST, "--project-root", str(_l_root), "--format", "json"],
                         capture_output=True, text=True, env=_mi_env)
try:
    _l_res = _json.loads(_l_proc.stdout[_l_proc.stdout.index("{"):])
except (ValueError, _json.JSONDecodeError):
    _l_res = {}
check("REQ-251b: CLI 출력 listener_correlation.example == ${TID}-1", (_l_proc.returncode, (_l_res.get("listener_correlation") or {}).get("example")), (0, "${TID}-1"))



# 3b차 REQ-366a/b + C18: --entry "dbjob <lib>:<id>" — 파서·file_stem 단일 정의·${TID} 상관 값 규칙
_DBJ = "dbjob jobrunr:settle-daily"
check("C18: derive dbjob 양성", dtd.parse_entry_arg(_DBJ), ("dbjob", "jobrunr:settle-daily"))
check("C18: derive dbjob stem", dtd.entry_artifact_stem("dbjob", "jobrunr:settle-daily"), "jobrunr-settle-daily")
check("REQ-366a: dbscheduler:notify-user stem 은 batch-map file_stem 과 같다", dtd.entry_artifact_stem("dbjob", "dbscheduler:notify-user"), "dbscheduler-notify-user")
for _bad in ("dbjob settle-daily", "dbjob Jobrunr:x y", "dbjob :x", "dbjob Jobrunr:x"):
    try:
        dtd.parse_entry_arg(_bad)
        check("C18: derive 음성 %s" % _bad, "accepted", "ValueError")
    except ValueError:
        check("C18: derive 음성 %s" % _bad, "ValueError", "ValueError")
_DBJ_BMS = _SKILL_DIR.parent / "plan-tests" / "selftest_support" / "dbjob"
_dj_root = Path(tempfile.mkdtemp())
(_dj_root / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_dj_root / ".bbtg/artifacts/dependency-map").mkdir(parents=True)
shutil.copy(_DBJ_BMS / "dbscheduler-notify-user.json", _dj_root / ".bbtg/artifacts/batch-map/")
(_dj_root / ".bbtg/artifacts/dependency-map/dbscheduler-notify-user.md").write_text("# x\n", encoding="utf-8")
check("REQ-366a: --entry dbjob 로 산출물 경로 해석", Path(dtd.resolve_entry_artifact("dbjob dbscheduler:notify-user", str(_dj_root))).name, "dbscheduler-notify-user.md")
_gd = dtd.listener_correlation_guidance("dbjob dbscheduler:notify-user", str(_dj_root))
check("REQ-366b: payload_field($data) → \"${TID}-1\"", (_gd.get("mode"), _gd.get("field"), _gd.get("example"), _gd.get("numeric")), ("payload_field", "$data", "${TID}-1", False))
_bm_inst = _json.loads((_DBJ_BMS / "dbscheduler-notify-user.json").read_text(encoding="utf-8"))
_bm_inst["correlation"] = {"mode": "instance_id", "field": "$instance", "column": {"table": "NOTIFICATION", "name": "user_id"}, "candidates": ["$instance"], "numeric_fields": []}
(_dj_root / ".bbtg/artifacts/batch-map/dbscheduler-notify-user.json").write_text(_json.dumps(_bm_inst), encoding="utf-8")
_gi = dtd.listener_correlation_guidance("dbjob dbscheduler:notify-user", str(_dj_root))
check("REQ-366b: instance_id 상관 → 인스턴스 이름 <tid>-<n>", (_gi.get("mode"), _gi.get("example"), "<tid>-<n>" in (_gi.get("instruction") or "")), ("instance_id", "${TID}-1", True))
_dj_proc = subprocess.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry", "dbjob dbscheduler:notify-user", "--project-root", str(_dj_root), "--format", "json"],
                          capture_output=True, text=True, env=_mi_env)
try:
    _dj_res = _json.loads(_dj_proc.stdout[_dj_proc.stdout.index("{"):])
except (ValueError, _json.JSONDecodeError):
    _dj_res = {}
check("REQ-366b: CLI 출력 dbjob_correlation.mode == instance_id", (_dj_proc.returncode, (_dj_res.get("dbjob_correlation") or {}).get("mode")), (0, "instance_id"))



import json  # noqa: E402
check("REQ-505b: resident 파싱·stem", (dtd.parse_entry_arg("resident com.example.resident.loop.HeartbeatRunner#run"),
      dtd.entry_artifact_stem("resident", "com.example.resident.loop.HeartbeatRunner#run")),
      (("resident", "com.example.resident.loop.HeartbeatRunner#run"), "heartbeat-runner-run"))
_rgd = Path(tempfile.mkdtemp())
(_rgd / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_rgd / ".bbtg/artifacts/batch-map/heartbeat-runner-run.json").write_text(json.dumps({"kind": "resident_loop", "observe": {
    "target": {"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}}}), encoding="utf-8")
_rg = dtd.resident_observe_guidance("resident com.example.resident.loop.HeartbeatRunner#run", str(_rgd))
(_rgd / ".bbtg/artifacts/batch-map/heartbeat-runner-run.json").write_text(json.dumps({"kind": "resident_loop", "observe": {
    "target": {"kind": "db_write", "table": "outbox", "access": "insert+update", "predicate": None}}}), encoding="utf-8")
_rg2 = dtd.resident_observe_guidance("resident com.example.resident.loop.HeartbeatRunner#run", str(_rgd))
check("REQ-505b: 결합 access(insert+update)·predicate 없음 → 'None' 미출력, update 규칙",
      ("None" in _rg2["rule"], "갱신" in _rg2["rule"]), (False, True))
(_rgd / ".bbtg/artifacts/batch-map/heartbeat-runner-run.json").write_text(json.dumps({"kind": "resident_loop", "observe": {
    "target": {"kind": "db_write", "table": "outbox", "access": "update", "predicate": "status = 'SENT'"}}}), encoding="utf-8")
check("REQ-505b: resident 관측 대상 테이블에 기준 데이터 규칙", (_rg["target"]["table"], "status = 'SENT'" in _rg["rule"]), ("outbox", True))

# 4b REQ-505b: executor <FQN>#<method>@<k> · quartz <SCHED>/<group>.<name> — 파일 이름은 batch-map 저장 file_stem 을 그대로 (재조합 금지)
check("REQ-505b: selector with @k parsed (executor) / SCHED 접두 quartz / Boot quartz 유지",
      (dtd.parse_entry_arg("executor com.example.jx.Main#main@3"), dtd.parse_entry_arg("quartz schedA/report.dailyReport"),
       dtd.parse_entry_arg("quartz settle.nightly")),
      (("executor", "com.example.jx.Main#main@3"), ("quartz", "schedA/report.dailyReport"), ("quartz", "settle.nightly")))
_bad = []
for _b in ("executor com.example.jx.Main#main", "executor Main#main@x", "quartz schedA/", "quartz /g.n"):
    try:
        dtd.parse_entry_arg(_b)
    except ValueError:
        _bad.append(_b)
check("REQ-505b: @k 없는 executor·불완전 SCHED quartz 선택자 → ValueError", len(_bad), 4)
_xgd = Path(tempfile.mkdtemp())
(_xgd / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_xgd / ".bbtg/artifacts/dependency-map").mkdir(parents=True)
(_xgd / ".bbtg/artifacts/batch-map/index.json").write_text(json.dumps({"entry_points": [
    {"kind": "executor_task", "name": "com.example.jx.Main#main@3", "file_stem": "stored-main-3"}]}), encoding="utf-8")
(_xgd / ".bbtg/artifacts/batch-map/stored-main-3.json").write_text(json.dumps({"kind": "executor_task", "name": "com.example.jx.Main#main@3",
    "file_stem": "stored-main-3", "observe": {"target": {"kind": "db_write", "table": "export_log", "access": "insert", "predicate": None}}}), encoding="utf-8")
(_xgd / ".bbtg/artifacts/batch-map/report-daily-report-sched-a.json").write_text(json.dumps({"kind": "quartz_job", "name": "schedA/report.dailyReport",
    "file_stem": "report-daily-report-sched-a", "runtime": "spring",
    "observe": {"target": {"kind": "db_write", "table": "report_a", "access": "insert", "predicate": None}}}), encoding="utf-8")
for _s in ("stored-main-3", "report-daily-report-sched-a"):
    (_xgd / (".bbtg/artifacts/dependency-map/%s.md" % _s)).write_text("# x\n", encoding="utf-8")
_xg = dtd.resident_observe_guidance("executor com.example.jx.Main#main@3", str(_xgd))
check("REQ-505b: executor_task → 저장 file_stem 의 dependency-map·batch-map, 관측 대상 기준 데이터 규칙",
      (Path(dtd.resolve_entry_artifact("executor com.example.jx.Main#main@3", str(_xgd))).name, Path(_xg["batch_map"]).name, _xg["target"].get("table"),
       "INSERT" in _xg["rule"]),
      ("stored-main-3.md", "stored-main-3.json", "export_log", True))
_qg = dtd.resident_observe_guidance("quartz schedA/report.dailyReport", str(_xgd))
check("REQ-505b: non-Boot quartz_job → 저장 file_stem(SCHED 포함)·관측 대상",
      (Path(dtd.resolve_entry_artifact("quartz schedA/report.dailyReport", str(_xgd))).name, _qg["target"].get("table")),
      ("report-daily-report-sched-a.md", "report_a"))
try:
    dtd.resolve_entry_artifact("executor com.example.jx.Main#main@9", str(_xgd))
    _miss = ""
except ValueError as _e:
    _miss = str(_e)
check("REQ-505b: batch-map 없는 executor 선택자 → inspect-batch 안내 ValueError", ("inspect-batch" in _miss, "--executor" in _miss), (True, True))
import subprocess as _xsp  # noqa: E402
_xcli = _xsp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry", "executor com.example.jx.Main#main@3", "--project-root", str(_xgd), "--format", "json"],
                 capture_output=True, text=True)
check("REQ-505b: CLI --entry executor … → resident_observe(export_log) 출력 (exit 0)",
      (_xcli.returncode, '"resident_observe"' in _xcli.stdout, "export_log" in _xcli.stdout), (0, True, True))

# 4c REQ-505b: cron <main FQN>#<method>@<k> — 저장 file_stem, dependency-map 이 없으면 batch-map parallel_safety 테이블로 대신한다
_cbad = []
for _b in ("cron com.example.cu.ReportMain#settle", "cron ReportMain#settle@x"):
    try:
        dtd.parse_entry_arg(_b)
    except ValueError as _e:
        _cbad.append(str(_e))
check("REQ-505b: cron selector with @k parsed (bad form → exact message)",
      (dtd.parse_entry_arg("cron com.example.cu.ReportMain#settle@2"), _cbad),
      (("cron", "com.example.cu.ReportMain#settle@2"),
       ['--entry 형식: "cron <main FQN>#<method>@<k>" (예: cron com.example.cu.ReportMain#settle@1)'] * 2))
_cgd = Path(tempfile.mkdtemp())
(_cgd / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_cgd / ".bbtg/artifacts/batch-map/report-main-settle.json").write_text(json.dumps({
    "kind": "cron_main", "name": "com.example.cu.ReportMain#settle@2", "file_stem": "report-main-settle", "lifecycle": "resident",
    "observe": {"target": {"kind": "db_write", "table": "settle_attempt", "access": "insert", "predicate": None}},
    "parallel_safety": {"tables": [{"name": "SETTLE_ATTEMPT", "access": "insert"}, {"name": "SETTLE_MARKER", "access": "read"}]},
    "cohabitants": [{"name": "com.example.cu.ReportMain#audit@1", "effects": {"tables": [{"name": "audit_log", "access": "insert"}]}}]}), encoding="utf-8")
_cg = dtd.resident_observe_guidance("cron com.example.cu.ReportMain#settle@2", str(_cgd))
try:
    dtd.resolve_entry_artifact("cron com.example.cu.ReportMain#settle@9", str(_cgd))
    _cmiss = ""
except ValueError as _e:
    _cmiss = str(_e)
check("REQ-505b: cron_main → 저장 file_stem batch-map·관측 대상 규칙, batch-map 없으면 inspect-batch --cron-main 안내",
      (dtd.entry_stem("cron", "com.example.cu.ReportMain#settle@2", str(_cgd)), Path(_cg["batch_map"]).name, _cg["target"].get("table"),
       "--cron-main" in _cmiss),
      ("report-main-settle", "report-main-settle.json", "settle_attempt", True))
_ccli = _xsp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry", "cron com.example.cu.ReportMain#settle@2", "--project-root", str(_cgd), "--format", "json"],
                 capture_output=True, text=True)
try:
    _cout = json.loads(_ccli.stdout)
except ValueError:
    _cout = {}
check("REQ-505b: cron_main without dependency-map → batch-map tables only (CLI json, exit 0, cohabitant tables excluded)",
      (_ccli.returncode, _cout.get("tables_involved"), (_cout.get("resident_observe") or {}).get("target", {}).get("table"),
       "AUDIT_LOG" in _ccli.stdout.upper(), bool(_cout.get("dependency_map_fallback"))),
      (0, ["SETTLE_ATTEMPT", "SETTLE_MARKER"], "settle_attempt", False, True))
# Task 14 fix round 1: 폴백은 cron 선택자만 — executor 는 dependency-map 이 없으면 그대로 오류
_xnd = Path(tempfile.mkdtemp())
(_xnd / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_xnd / ".bbtg/artifacts/batch-map/stored-main-3.json").write_text(json.dumps({"kind": "executor_task", "name": "com.example.jx.Main#main@3",
    "file_stem": "stored-main-3", "parallel_safety": {"tables": [{"name": "EXPORT_LOG", "access": "insert"}]}}), encoding="utf-8")
_xnc = _xsp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry", "executor com.example.jx.Main#main@3", "--project-root", str(_xnd), "--format", "json"],
                capture_output=True, text=True)
check("REQ-505b: executor selector + stored batch-map + no dependency-map → error, no batch-map fallback",
      (_xnc.returncode != 0, "dependency-map" in _xnc.stderr, "dependency_map_fallback" in _xnc.stdout, "[CronMain]" in _xnc.stdout + _xnc.stderr),
      (True, True, False, False))
(_cgd / ".bbtg/artifacts/batch-map/empty-main-run.json").write_text(json.dumps({
    "kind": "cron_main", "name": "com.example.cu.EmptyMain#run@0", "file_stem": "empty-main-run", "lifecycle": "resident",
    "parallel_safety": {"tables": []}}), encoding="utf-8")
_cen = _xsp.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--entry", "cron com.example.cu.EmptyMain#run@0", "--project-root", str(_cgd), "--format", "json"],
                capture_output=True, text=True)
check("REQ-505b: cron fallback with 0 tables → error with inspect-batch/dependency-map guidance",
      (_cen.returncode != 0, "dependency-map" in _cen.stderr and "inspect-batch" in _cen.stderr, "dependency_map_fallback" in _cen.stdout),
      (True, True, False))

# ─── 4d Task 22: --layout (REQ-589c) — 합성 runtime.json·합성 소스 (공통 정의 common_lib/selftest_parts/layout_tools.py) ───
sys.path.insert(0, str(_SKILL_DIR.parent))
from common_lib.selftest_parts import layout_tools as _lt  # noqa: E402
_lt.run_derive_test_data(check, _SKILL_DIR)


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nderive-test-data selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
