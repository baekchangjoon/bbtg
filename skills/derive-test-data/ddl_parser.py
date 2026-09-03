#!/usr/bin/env python3
"""ddl_parser: CREATE TABLE DDL을 파싱해 컬럼 타입/PK 정보를 추출한다.

MyBatis 경로는 resultMap/SQL 텍스트만으로 컬럼 타입을 "추정"하는데, 프로젝트에
실제 DDL(.sql)이 있으면 추정 대신 DDL을 신뢰해야 한다 (예: `ORDER_ID`를
`VARCHAR(50)`으로 추정했지만 실제 DDL은 `bigint AUTO_INCREMENT PRIMARY KEY`).

- `parse_ddl(text)` / `load_ddl_files(paths)`: CREATE TABLE → 테이블/컬럼 dict
- `discover_ddl_paths(project_root)`: 표준 위치(.bbtg/references/, db/,
  docker/init-db/)에서 *.sql 자동 탐색 (prepare-test-env의 ddl_files 위치와 동일)
- `apply_ddl_overlay(entities, ddl_tables)`: 추정된 컬럼에 DDL 값을 덮어쓰고
  각 컬럼에 `type_source`("ddl" | "inferred")를 표시

표준 라이브러리만 사용하며 Python 3.9 호환이다.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Dict, List, Optional

# DB 타입 → Java 타입 매핑 (mapper_inspector._infer_java_type_from_jdbc와 일관)
_JAVA_TYPE_MAP = {
    'BIGINT': 'Long', 'INT': 'Integer', 'INTEGER': 'Integer', 'MEDIUMINT': 'Integer',
    'SMALLINT': 'Short', 'TINYINT': 'Integer',
    'VARCHAR': 'String', 'CHAR': 'String', 'NVARCHAR': 'String', 'NCHAR': 'String',
    'TEXT': 'String', 'TINYTEXT': 'String', 'MEDIUMTEXT': 'String',
    'LONGTEXT': 'String', 'CLOB': 'String', 'ENUM': 'String', 'JSON': 'String',
    'DECIMAL': 'BigDecimal', 'NUMERIC': 'BigDecimal', 'NUMBER': 'BigDecimal',
    'DOUBLE': 'Double', 'FLOAT': 'Float', 'REAL': 'Float',
    'DATETIME': 'LocalDateTime', 'TIMESTAMP': 'LocalDateTime',
    'DATE': 'LocalDate', 'TIME': 'LocalTime', 'YEAR': 'Integer',
    'BOOLEAN': 'Boolean', 'BOOL': 'Boolean', 'BIT': 'Boolean',
    'BLOB': 'byte[]', 'TINYBLOB': 'byte[]', 'MEDIUMBLOB': 'byte[]',
    'LONGBLOB': 'byte[]', 'BINARY': 'byte[]', 'VARBINARY': 'byte[]',
    'BIGSERIAL': 'Long', 'SERIAL': 'Integer',
    'UUID': 'UUID',
}

# 표시 폭(display width)이 의미 없는 정수 타입 — bigint(20) → BIGINT 로 정규화
_DROP_WIDTH_TYPES = {'BIGINT', 'INT', 'INTEGER', 'MEDIUMINT', 'SMALLINT', 'YEAR'}

# 인덱스/제약 등 컬럼 정의가 아닌 테이블 항목 — 키워드 뒤에 공백/백틱/따옴표/
# 괄호를 요구하는 워드 경계 매칭. 후행 경계 없는 startswith 매칭은 INDEX_NO,
# CHECK_YN, CONSTRAINT_CD 같은 컬럼을 인덱스/제약으로 오인해 소실시켰다.
_NON_COLUMN_RE = re.compile(
    r'^(?:PRIMARY\s+KEY|FOREIGN\s+KEY|UNIQUE(?:\s+(?:KEY|INDEX))?'
    r'|KEY|INDEX|CONSTRAINT|CHECK|FULLTEXT|SPATIAL)[\s(`"\[]'
)


def _normalize_db_type(base: str, args: Optional[str]) -> str:
    """DDL 타입을 산출물 표기로 정규화: bigint(20)→BIGINT, varchar(12)→VARCHAR(12)."""
    base = base.upper()
    if base == 'INTEGER':
        base = 'INT'
    args = (args or '').replace(' ', '')
    if not args or base in _DROP_WIDTH_TYPES:
        return base
    if base == 'TINYINT' and args != '1':
        return base
    return f"{base}({args})"


def _java_type_for(base: str, args: Optional[str]) -> str:
    base = base.upper()
    if base == 'TINYINT' and (args or '').strip() == '1':
        return 'Boolean'
    return _JAVA_TYPE_MAP.get(base, 'String')


def _strip_sql_comments(text: str) -> str:
    text = re.sub(r'/\*.*?\*/', ' ', text, flags=re.DOTALL)
    text = re.sub(r'--[^\n]*', ' ', text)
    text = re.sub(r'(?m)^\s*#[^\n]*$', ' ', text)
    return text


def _extract_balanced(text: str, open_idx: int) -> str:
    """text[open_idx]가 '(' 일 때, 대응하는 ')'까지의 내부 문자열을 반환."""
    depth = 0
    in_quote = None
    for i in range(open_idx, len(text)):
        ch = text[i]
        if in_quote:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ("'", '"', '`'):
            in_quote = ch
        elif ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0:
                return text[open_idx + 1:i]
    return text[open_idx + 1:]


def _split_top_level(body: str) -> List[str]:
    """괄호 깊이/따옴표를 고려해 최상위 콤마로 분리."""
    parts = []
    depth = 0
    in_quote = None
    current = []
    for ch in body:
        if in_quote:
            current.append(ch)
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ("'", '"', '`'):
            in_quote = ch
            current.append(ch)
        elif ch == '(':
            depth += 1
            current.append(ch)
        elif ch == ')':
            depth -= 1
            current.append(ch)
        elif ch == ',' and depth == 0:
            parts.append(''.join(current))
            current = []
        else:
            current.append(ch)
    if current:
        parts.append(''.join(current))
    return [p.strip() for p in parts if p.strip()]


_COLUMN_DEF_RE = re.compile(
    r'^[`"\[]?(\w+)[`"\]]?\s+([A-Za-z]\w*)\s*(?:\(([^)]*)\))?(.*)$',
    re.DOTALL,
)


def parse_ddl(text: str) -> Dict[str, dict]:
    """DDL 텍스트에서 CREATE TABLE 정의를 파싱한다.

    Returns:
        {
          "orders": {                       # 테이블명 (lower)
            "name": "ORDERS",               # 원문 표기
            "pk": ["order_id"],             # PK 컬럼 (lower)
            "columns": {
              "order_id": {
                "db_column": "ORDER_ID", "db_type": "BIGINT",
                "java_type": "Long", "is_pk": True, "is_nullable": False,
                "is_generated": True, "is_unique": False,
                "length": 0, "default": "",
              }, ...
            }
          }, ...
        }
    """
    text = _strip_sql_comments(text)
    tables: Dict[str, dict] = {}

    for m in re.finditer(
        r'CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?[`"\[]?(\w+)[`"\]]?\s*\(',
        text, re.IGNORECASE,
    ):
        table_name = m.group(1)
        body = _extract_balanced(text, m.end() - 1)
        columns: Dict[str, dict] = {}
        pk_cols: List[str] = []
        unique_single_cols: List[str] = []

        for part in _split_top_level(body):
            part_upper = part.upper()

            if part_upper.startswith('PRIMARY KEY'):
                inner = re.search(r'\(([^)]*)\)', part)
                if inner:
                    for col in inner.group(1).split(','):
                        pk_cols.append(col.strip().strip('`"[]').lower())
                continue

            if _NON_COLUMN_RE.match(part_upper):
                # 단일 컬럼 UNIQUE KEY만 is_unique 힌트로 활용
                if part_upper.startswith(('UNIQUE KEY', 'UNIQUE INDEX', 'UNIQUE(', 'UNIQUE ')):
                    inner = re.search(r'\(([^)]*)\)\s*$', part)
                    if inner and ',' not in inner.group(1):
                        unique_single_cols.append(
                            inner.group(1).strip().strip('`"[]').lower())
                continue

            cm = _COLUMN_DEF_RE.match(part)
            if not cm:
                continue
            col_name, base_type, type_args, rest = cm.groups()
            rest_upper = (rest or '').upper()

            default_m = re.search(r"DEFAULT\s+('(?:[^']*)'|\S+)", rest or '', re.IGNORECASE)
            length = 0
            if base_type.upper() in ('VARCHAR', 'CHAR', 'NVARCHAR', 'NCHAR') \
                    and type_args and type_args.strip().isdigit():
                length = int(type_args.strip())

            info = {
                'db_column': col_name,
                'db_type': _normalize_db_type(base_type, type_args),
                'java_type': _java_type_for(base_type, type_args),
                'is_pk': 'PRIMARY KEY' in rest_upper,
                'is_nullable': 'NOT NULL' not in rest_upper,
                'is_generated': ('AUTO_INCREMENT' in rest_upper
                                 or 'GENERATED ALWAYS AS IDENTITY' in rest_upper
                                 or base_type.upper() in ('SERIAL', 'BIGSERIAL')),
                'is_unique': bool(re.search(r'\bUNIQUE\b', rest_upper)),
                'length': length,
                'default': default_m.group(1).strip("'") if default_m else '',
            }
            columns[col_name.lower()] = info

        for col in pk_cols:
            if col in columns:
                columns[col]['is_pk'] = True
        # PK 컬럼은 정의 방식(인라인 PRIMARY KEY / 테이블 레벨)과 무관하게
        # NOT NULL — 인라인 PK가 is_nullable=True로 남던 문제 보정
        for info in columns.values():
            if info['is_pk']:
                info['is_nullable'] = False
        for col in unique_single_cols:
            if col in columns:
                columns[col]['is_unique'] = True
        pk_final = [c for c, info in columns.items() if info['is_pk']]

        entry = tables.setdefault(table_name.lower(),
                                  {'name': table_name, 'pk': [], 'columns': {}})
        entry['columns'].update(columns)
        entry['pk'] = sorted(set(entry['pk']) | set(pk_final))

    return tables


def load_ddl_files(paths: List[str]) -> Dict[str, dict]:
    """여러 DDL 파일을 파싱해 하나의 테이블 dict로 병합한다."""
    merged: Dict[str, dict] = {}
    for path in paths or []:
        try:
            text = Path(path).read_text(encoding='utf-8', errors='ignore')
        except OSError as e:
            print(f"[ddl-parser] WARN: DDL 읽기 실패: {path}: {e}", file=sys.stderr)
            continue
        for tbl, entry in parse_ddl(text).items():
            if tbl in merged:
                merged[tbl]['columns'].update(entry['columns'])
                merged[tbl]['pk'] = sorted(set(merged[tbl]['pk']) | set(entry['pk']))
            else:
                merged[tbl] = entry
    return merged


# prepare-test-env의 database.ddl_files 탐지 위치와 동일하게 유지한다
_DDL_STANDARD_LOCATIONS = ('.bbtg/references', 'db', 'docker/init-db')


def discover_ddl_paths(project_root: str) -> List[str]:
    """프로젝트 표준 위치에서 DDL(*.sql) 파일을 자동 탐색한다."""
    paths: List[str] = []
    root = Path(project_root)
    for loc in _DDL_STANDARD_LOCATIONS:
        d = root / loc
        if d.is_dir():
            paths.extend(str(f) for f in sorted(d.glob('*.sql')))
    return paths


_PROJECT_ROOT_MARKERS = ('pom.xml', 'build.gradle', 'build.gradle.kts',
                         'settings.gradle', '.bbtg')


def find_project_root(start: str) -> Optional[str]:
    """파일/디렉토리에서 상위로 올라가며 프로젝트 루트를 찾는다."""
    p = Path(start).resolve()
    if p.is_file():
        p = p.parent
    for candidate in [p] + list(p.parents):
        if any((candidate / marker).exists() for marker in _PROJECT_ROOT_MARKERS):
            return str(candidate)
    return None


def apply_ddl_overlay(entities, ddl_tables: Dict[str, dict]) -> List[str]:
    """추정된 엔티티 컬럼에 DDL 정보를 덮어쓴다.

    - DDL에서 확인된 컬럼: 타입/PK/nullable/generated를 DDL 값으로 교체하고
      `type_source = "ddl"`
    - DDL에 없거나 DDL 자체가 없는 컬럼: 추정값 유지 + `type_source = "inferred"`

    entities는 `table_name`/`columns` 속성을 가진 객체 리스트
    (entity_inspector.EntityInfo 호환). 반환값은 DDL과 매칭된 테이블명 리스트.
    """
    matched: List[str] = []
    for entity in entities:
        table_key = (getattr(entity, 'table_name', '') or '').lower()
        ddl_entry = (ddl_tables or {}).get(table_key)
        for col in getattr(entity, 'columns', []):
            info = None
            if ddl_entry:
                info = ddl_entry['columns'].get((col.db_column or '').lower())
            if info:
                col.db_type = info['db_type']
                col.java_type = info['java_type']
                col.is_pk = info['is_pk']
                col.is_nullable = info['is_nullable']
                col.is_generated = info['is_generated']
                if info['is_generated']:
                    col.generation_strategy = 'IDENTITY'
                if info.get('is_unique'):
                    col.is_unique = True
                if info.get('length'):
                    col.length = info['length']
                if info.get('default') and hasattr(col, 'default_value'):
                    col.default_value = info['default']
                col.type_source = 'ddl'
            elif not getattr(col, 'type_source', ''):
                col.type_source = 'inferred'
        if ddl_entry:
            matched.append(table_key)
    return matched
