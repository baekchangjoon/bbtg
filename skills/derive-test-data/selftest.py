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
