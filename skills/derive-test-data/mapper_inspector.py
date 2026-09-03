#!/usr/bin/env python3
"""
mapper_inspector.py
MyBatis Mapper XML 파일을 파싱하여 테이블/컬럼 매핑 정보를 추출하고
셋업/티어다운 SQL 템플릿을 생성합니다.

사용법:
    python3 mapper_inspector.py <mapper.xml> [--format json|sql|markdown]
    python3 mapper_inspector.py <directory> --scan

출력:
    - 테이블/컬럼 매핑 정보 (resultMap 기반)
    - FK 관계 (association/collection + JOIN 분석)
    - INSERT 순서 (위상 정렬)
    - 셋업/티어다운 SQL 템플릿
"""
from __future__ import annotations


import re
import sys
import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Set, Tuple
from pathlib import Path

# 같은 디렉토리의 entity_inspector 모듈에서 공통 구조 임포트
from entity_inspector import (
    EntityInfo, ColumnMapping, RelationMapping,
    camel_to_snake, infer_db_type, topological_sort,
    generate_setup_sql, generate_teardown_sql,
    output_json, output_markdown,
)
from ddl_parser import (
    load_ddl_files, discover_ddl_paths, find_project_root, apply_ddl_overlay,
)


@dataclass
class MyBatisStatement:
    """MyBatis SQL 구문 정보"""
    id: str
    type: str  # SELECT, INSERT, UPDATE, DELETE
    tables: List[str] = field(default_factory=list)
    columns: List[str] = field(default_factory=list)
    conditions: List[str] = field(default_factory=list)
    parameters: List[str] = field(default_factory=list)
    dynamic_branches: List[Dict] = field(default_factory=list)
    raw_sql: str = ""
    # 컬럼명 → 그 컬럼에 붙었던 한정자(별칭/테이블명, 소문자) 집합.
    # 한정자 없이 등장한 적이 있으면 ""도 포함된다. (별칭 오귀속 방지용, A1)
    column_owners: Dict[str, set] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# SQL 파싱 유틸리티
# ---------------------------------------------------------------------------

def _normalize_sql(sql: str) -> str:
    """SQL 문자열 정규화: 줄바꿈/탭 → 공백, 다중 공백 → 단일 공백"""
    sql = re.sub(r'[\n\r\t]+', ' ', sql)
    sql = re.sub(r'\s+', ' ', sql)
    return sql.strip()


def _extract_tables_from_sql(sql: str) -> List[str]:
    """SQL에서 테이블명 추출 (FROM, JOIN, INTO, UPDATE)"""
    sql_norm = _normalize_sql(sql).upper()
    tables = set()

    # FROM table / FROM table alias
    for m in re.finditer(r'\bFROM\s+([A-Z_][A-Z0-9_]*)', sql_norm):
        tables.add(m.group(1).lower())

    # JOIN table
    for m in re.finditer(r'\bJOIN\s+([A-Z_][A-Z0-9_]*)', sql_norm):
        tables.add(m.group(1).lower())

    # INSERT INTO table
    for m in re.finditer(r'\bINTO\s+([A-Z_][A-Z0-9_]*)', sql_norm):
        tables.add(m.group(1).lower())

    # UPDATE table (단, ON DUPLICATE KEY UPDATE 제외)
    for m in re.finditer(r'\bUPDATE\s+([A-Z_][A-Z0-9_]*)', sql_norm):
        # ON DUPLICATE KEY UPDATE 뒤의 컬럼은 테이블이 아님
        prefix = sql_norm[:m.start()]
        if re.search(r'\bON\s+DUPLICATE\s+KEY\s*$', prefix):
            continue
        tables.add(m.group(1).lower())

    # DELETE FROM table
    for m in re.finditer(r'\bDELETE\s+FROM\s+([A-Z_][A-Z0-9_]*)', sql_norm):
        tables.add(m.group(1).lower())

    # pseudo-table 및 SQL 키워드 필터링
    _PSEUDO_TABLES = {'dual', 'sysdate', 'sysdummy1', 'information_schema'}
    _SQL_KEYWORDS = {
        'select', 'where', 'set', 'values', 'order', 'group', 'having',
        'limit', 'offset', 'union', 'exists', 'not', 'null', 'case',
        'when', 'then', 'else', 'end', 'and', 'or', 'in', 'between',
        'like', 'is', 'as', 'on', 'inner', 'outer', 'left', 'right',
        'cross', 'natural', 'using', 'distinct', 'all', 'any', 'some',
    }
    tables -= _PSEUDO_TABLES
    tables -= _SQL_KEYWORDS

    return sorted(tables)


# 별칭 위치에 올 수 없는 SQL 키워드 (FROM/JOIN 뒤 테이블명 다음 토큰 필터)
_NOT_ALIAS_KEYWORDS = {
    'WHERE', 'ON', 'SET', 'VALUES', 'LEFT', 'RIGHT', 'INNER', 'OUTER',
    'CROSS', 'NATURAL', 'FULL', 'JOIN', 'GROUP', 'ORDER', 'HAVING',
    'LIMIT', 'OFFSET', 'UNION', 'USING', 'FOR', 'WITH', 'FETCH',
    'AND', 'OR', 'AS', 'STRAIGHT_JOIN',
}


def _extract_table_aliases(sql: str) -> Dict[str, str]:
    """FROM/JOIN 절에서 별칭 → 테이블 매핑을 추출 (소문자).

    예: 'FROM API_CREDENTIAL A LEFT JOIN PARTNER P' → {'a': 'api_credential',
    'p': 'partner', 'api_credential': 'api_credential', 'partner': 'partner'}
    테이블명 자신도 한정자로 쓸 수 있으므로 항상 포함한다.
    """
    sql_norm = _normalize_sql(sql).upper()
    alias_map: Dict[str, str] = {}
    for m in re.finditer(
            r'\b(?:FROM|JOIN)\s+([A-Z_][A-Z0-9_]*)(?:\s+AS)?\s+([A-Z_][A-Z0-9_]*)',
            sql_norm):
        table = m.group(1).lower()
        alias = m.group(2)
        if alias in _NOT_ALIAS_KEYWORDS:
            continue
        alias_map[alias.lower()] = table
    for tbl in _extract_tables_from_sql(sql):
        alias_map.setdefault(tbl, tbl)
    return alias_map


def _extract_column_qualifiers(sql: str) -> Dict[str, set]:
    """WHERE/ON/SET 절 컬럼의 한정자(별칭.컬럼)를 수집.

    Returns: {컬럼명(소문자): {한정자(소문자) 또는 ""(비한정)}}
    _extract_columns_from_sql과 같은 패턴을 보되 한정자를 보존한다 —
    한정자가 붙은 컬럼을 다른 테이블에 귀속시키는 환각을 막는 근거가 된다 (A1).
    """
    sql_norm = _normalize_sql(sql)
    owners: Dict[str, set] = {}

    def _add(col: str, qualifier: str):
        owners.setdefault(col, set()).add(qualifier)

    for m in re.finditer(r'(?:WHERE|AND|OR|ON)\s+(?:(\w+)\.)?(\w+)\s*[=<>!]',
                         sql_norm, re.IGNORECASE):
        _add(m.group(2).lower(), (m.group(1) or "").lower())

    # 비교식 우변의 한정 컬럼 참조 (예: ON A.CP_ID = P.CP_ID 의 P.CP_ID) —
    # 조인 키가 양쪽 테이블 모두에 귀속되도록 우변 한정자도 수집한다.
    for m in re.finditer(r'[=<>!]=?\s*(\w+)\.(\w+)\b', sql_norm):
        _add(m.group(2).lower(), m.group(1).lower())

    for m in re.finditer(r'\bSET\s+(.+?)(?:\bWHERE\b|$)', sql_norm, re.IGNORECASE):
        for col_m in re.finditer(r'(?:(\w+)\.)?(\w+)\s*=', m.group(1)):
            _add(col_m.group(2).lower(), (col_m.group(1) or "").lower())

    return owners


def _extract_columns_from_sql(sql: str) -> List[str]:
    """SQL WHERE/ON/INSERT/SET 절에서 컬럼명 추출"""
    sql_norm = _normalize_sql(sql)
    columns = set()

    _SQL_NOISE = {
        'null', 'not', 'in', 'like', 'between', 'is', 'and', 'or',
        'case', 'when', 'then', 'else', 'end', 'now', 'count', 'sum',
        'avg', 'max', 'min', 'ifnull', 'coalesce', 'concat', 'trim',
        'upper', 'lower', 'substr', 'substring', 'replace', 'length',
        'date_format', 'str_to_date', 'decode_oracle', 'exists',
    }

    # WHERE col = ? / AND col = #{param}
    for m in re.finditer(r'(?:WHERE|AND|OR|ON)\s+(?:\w+\.)?(\w+)\s*[=<>!]', sql_norm, re.IGNORECASE):
        col = m.group(1).lower()
        if col not in _SQL_NOISE:
            columns.add(col)

    # INSERT INTO table (col1, col2, ...)
    for m in re.finditer(r'\bINTO\s+\w+\s*\(([^)]+)\)', sql_norm, re.IGNORECASE):
        for col in m.group(1).split(','):
            col = col.strip().lower()
            if col and col not in _SQL_NOISE:
                columns.add(col)

    # SET col = ? (UPDATE)
    for m in re.finditer(r'\bSET\s+(.+?)(?:\bWHERE\b|$)', sql_norm, re.IGNORECASE):
        set_clause = m.group(1)
        for col_m in re.finditer(r'(\w+)\s*=', set_clause):
            col = col_m.group(1).lower()
            if col not in _SQL_NOISE:
                columns.add(col)

    return sorted(columns)


def _extract_join_fk_relations(sql: str) -> List[Tuple[str, str, str, str]]:
    """SQL JOIN ON 절에서 FK 관계 추출.
    Returns: [(left_table, left_col, right_table, right_col), ...]
    """
    sql_norm = _normalize_sql(sql)
    relations = []

    # JOIN table2 ON table1.col1 = table2.col2
    pattern = r'JOIN\s+(\w+)\s+\w*\s*ON\s+(\w+)\.(\w+)\s*=\s*(\w+)\.(\w+)'
    for m in re.finditer(pattern, sql_norm, re.IGNORECASE):
        join_table = m.group(1).lower()
        left_tbl = m.group(2).lower()
        left_col = m.group(3).lower()
        right_tbl = m.group(4).lower()
        right_col = m.group(5).lower()
        relations.append((left_tbl, left_col, right_tbl, right_col))

    return relations


def _extract_parameters_from_sql(sql: str) -> List[str]:
    """SQL에서 MyBatis 파라미터 추출 (#{param}, ${param})"""
    params = set()
    for m in re.finditer(r'[#$]\{(\w+(?:\.\w+)?)\}', sql):
        params.add(m.group(1))
    return sorted(params)


# ---------------------------------------------------------------------------
# 컬럼명 패턴 기반 타입 추론
# ---------------------------------------------------------------------------

# PK 후보 컬럼명 접미사 패턴
_PK_SUFFIXES = ('_seq',)
_PK_EXACT = {'id', 'seq'}
# _no, _id 접미사는 WHERE 조건에서 확인될 때만 PK 후보 (약한 후보)
_PK_WEAK_SUFFIXES = ('_no', '_id')

def _is_pk_candidate(col_name: str) -> bool:
    """컬럼명이 강한 PK 후보인지 판단 (확실한 패턴만)"""
    col = col_name.lower()
    if col in _PK_EXACT:
        return True
    for suffix in _PK_SUFFIXES:
        if col.endswith(suffix):
            return True
    return False


def _is_pk_weak_candidate(col_name: str) -> bool:
    """컬럼명이 약한 PK 후보인지 판단 (_no, _id — WHERE 조건과 함께 사용 시)"""
    col = col_name.lower()
    for suffix in _PK_WEAK_SUFFIXES:
        if col.endswith(suffix):
            return True
    return False


def _infer_type_from_column_name(col_name: str) -> Tuple[str, str]:
    """컬럼명 패턴에서 Java 타입과 DB 타입을 추론.
    Returns: (java_type, db_type) — 추론 불가 시 ('', '')
    """
    col = col_name.lower()

    # 날짜/시간 패턴
    if col.endswith('_date') or col.endswith('_dt') or col in ('reg_date', 'mod_date', 'ins_date', 'upd_date'):
        return ('String', 'DATETIME')
    if col.endswith('_time') or col.endswith('_tm'):
        return ('String', 'DATETIME')

    # Y/N 플래그
    if col.endswith('_yn') or col.endswith('_flag'):
        return ('String', 'CHAR(1)')

    # 금액/수량
    if col.endswith('_amt') or col.endswith('_amount') or col.endswith('_price'):
        return ('BigDecimal', 'DECIMAL(19,2)')
    if col.endswith('_cnt') or col.endswith('_count') or col.endswith('_qty'):
        return ('Integer', 'INT')
    if col.endswith('_rate') or col.endswith('_ratio'):
        return ('BigDecimal', 'DECIMAL(10,4)')

    # 시퀀스/번호 (PK 후보)
    if col.endswith('_seq'):
        return ('Long', 'BIGINT')
    if col.endswith('_no') or col.endswith('_id'):
        return ('String', 'VARCHAR(50)')

    # 코드/타입/상태 (짧은 문자열)
    if col.endswith('_code') or col.endswith('_type') or col.endswith('_kub') or col == 'status':
        return ('String', 'VARCHAR(20)')
    if col.endswith('_name'):
        return ('String', 'VARCHAR(100)')
    if col.endswith('_msg') or col.endswith('_desc') or col.endswith('_note'):
        return ('String', 'VARCHAR(500)')
    if col.endswith('_path') or col.endswith('_url'):
        return ('String', 'VARCHAR(500)')

    return ('', '')


def _infer_type_from_sql_context(col_name: str, raw_sql: str) -> Tuple[str, str]:
    """SQL 함수 컨텍스트에서 컬럼 타입 추론.
    Returns: (java_type, db_type) — 추론 불가 시 ('', '')
    """
    sql_upper = raw_sql.upper()
    col_upper = col_name.upper()

    # DATE_FORMAT(col, ...) → 날짜 컬럼
    if re.search(rf'DATE_FORMAT\s*\(\s*\w*\.?{re.escape(col_upper)}', sql_upper):
        return ('String', 'DATETIME')
    # STR_TO_DATE(#{col}, ...) → 날짜 파라미터
    if re.search(rf'STR_TO_DATE\s*\(\s*#\{{\s*{re.escape(col_name.lower())}', raw_sql, re.IGNORECASE):
        return ('String', 'DATETIME')

    # SUM(col), COUNT(col), AVG(col) → 숫자
    if re.search(rf'(?:SUM|AVG)\s*\(\s*\w*\.?{re.escape(col_upper)}\s*\)', sql_upper):
        return ('BigDecimal', 'DECIMAL(19,2)')
    if re.search(rf'COUNT\s*\(\s*\w*\.?{re.escape(col_upper)}\s*\)', sql_upper):
        return ('Integer', 'INT')

    # IFNULL(col, 0) / COALESCE(col, 0) → 숫자
    if re.search(rf'(?:IFNULL|COALESCE)\s*\(\s*\w*\.?{re.escape(col_upper)}\s*,\s*\d', sql_upper):
        return ('Integer', 'INT')

    return ('', '')


def _extract_select_aliases(sql: str) -> List[Tuple[str, str, str]]:
    """SELECT 절에서 'expr AS alias' 패턴을 추출.
    Returns: [(qualifier, db_column, alias), ...] — qualifier는 'A.COL AS x'의
    'a'(소문자), 한정자가 없으면 "". 별칭 컬럼을 자기 별칭의 테이블에만
    귀속시키기 위한 근거다 (A1).
    """
    sql_norm = _normalize_sql(sql)
    # SELECT ... FROM 사이의 컬럼 목록 추출
    m = re.match(r'SELECT\s+(.*?)\s+FROM\s+', sql_norm, re.IGNORECASE | re.DOTALL)
    if not m:
        return []

    select_clause = m.group(1)
    aliases = []

    # 괄호 깊이를 추적하면서 콤마로 분리
    parts = _split_select_columns(select_clause)

    for part in parts:
        part = part.strip()
        if not part or part == '*':
            continue
        # ... AS ALIAS 패턴
        alias_match = re.search(r'\bAS\s+(\w+)\s*$', part, re.IGNORECASE)
        if alias_match:
            alias = alias_match.group(1)
            expr = part[:alias_match.start()].strip()
            # 함수 호출이나 CASE 표현식은 스킵 (순수 컬럼 참조만)
            if '(' in expr or expr.upper().startswith('CASE'):
                continue
            # expr에서 원본 컬럼명 추출 (TABLE.COL 또는 COL)
            col_match = re.match(r'^(?:(\w+)\.)?(\w+)$', expr.strip())
            if not col_match:
                continue
            qualifier = (col_match.group(1) or "").lower()
            db_col = col_match.group(2).lower()
            aliases.append((qualifier, db_col, alias))

    return aliases


def _split_select_columns(select_clause: str) -> List[str]:
    """SELECT 절을 괄호 깊이를 고려하여 콤마로 분리"""
    parts = []
    depth = 0
    current = []
    for ch in select_clause:
        if ch == '(':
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
    return parts


def _detect_statement_type(tag_name: str) -> str:
    """XML 태그명에서 SQL 구문 타입 결정"""
    tag_map = {
        'select': 'SELECT',
        'insert': 'INSERT',
        'update': 'UPDATE',
        'delete': 'DELETE',
    }
    return tag_map.get(tag_name.lower(), 'UNKNOWN')


# ---------------------------------------------------------------------------
# XML 파싱: 동적 SQL 텍스트 수집
# ---------------------------------------------------------------------------

def _collect_sql_text(element: ET.Element) -> str:
    """XML 요소에서 모든 SQL 텍스트를 재귀적으로 수집 (동적 SQL 태그 포함)"""
    parts = []
    if element.text:
        parts.append(element.text)
    for child in element:
        # 동적 SQL 태그 내부의 텍스트도 수집
        parts.append(_collect_sql_text(child))
        if child.tail:
            parts.append(child.tail)
    return ' '.join(parts)


def _collect_dynamic_branches(element: ET.Element) -> List[Dict]:
    """동적 SQL 태그에서 분기 조건 수집"""
    branches = []
    for child in element:
        tag = child.tag.lower() if child.tag else ''
        if tag == 'if':
            test_expr = child.attrib.get('test', '')
            sql_fragment = _collect_sql_text(child)
            branches.append({
                'type': 'if',
                'condition': test_expr,
                'sql': _normalize_sql(sql_fragment),
            })
        elif tag == 'choose':
            for when in child:
                when_tag = when.tag.lower() if when.tag else ''
                if when_tag == 'when':
                    branches.append({
                        'type': 'when',
                        'condition': when.attrib.get('test', ''),
                        'sql': _normalize_sql(_collect_sql_text(when)),
                    })
                elif when_tag == 'otherwise':
                    branches.append({
                        'type': 'otherwise',
                        'condition': 'default',
                        'sql': _normalize_sql(_collect_sql_text(when)),
                    })
        elif tag == 'foreach':
            branches.append({
                'type': 'foreach',
                'collection': child.attrib.get('collection', ''),
                'item': child.attrib.get('item', ''),
                'sql': _normalize_sql(_collect_sql_text(child)),
            })
        elif tag in ('where', 'set', 'trim'):
            branches.extend(_collect_dynamic_branches(child))
    return branches


# ---------------------------------------------------------------------------
# resultMap 파싱 → ColumnMapping / RelationMapping
# ---------------------------------------------------------------------------

def _parse_result_map(rm_element: ET.Element) -> Tuple[List[ColumnMapping], List[RelationMapping]]:
    """<resultMap> 요소에서 컬럼 매핑과 연관관계 추출"""
    columns = []
    relations = []

    for child in rm_element:
        tag = child.tag.lower() if child.tag else ''

        if tag == 'id':
            col = _parse_result_column(child, is_pk=True)
            if col:
                columns.append(col)

        elif tag == 'result':
            col = _parse_result_column(child, is_pk=False)
            if col:
                columns.append(col)

        elif tag == 'association':
            rel = _parse_association(child)
            if rel:
                relations.append(rel)

        elif tag == 'collection':
            rel = _parse_collection(child)
            if rel:
                relations.append(rel)

    return columns, relations


def _parse_result_column(element: ET.Element, is_pk: bool) -> Optional[ColumnMapping]:
    """<id> 또는 <result> 요소에서 ColumnMapping 생성"""
    db_column = element.attrib.get('column', '')
    java_field = element.attrib.get('property', '')
    java_type = element.attrib.get('javaType', '')
    jdbc_type = element.attrib.get('jdbcType', '')
    type_handler = element.attrib.get('typeHandler', '')

    if not db_column:
        return None

    if not java_field:
        java_field = db_column

    # javaType에서 간단한 타입명 추출
    if java_type:
        java_type = java_type.rsplit('.', 1)[-1]  # java.lang.String → String
    else:
        java_type = _infer_java_type_from_jdbc(jdbc_type)

    col = ColumnMapping(
        java_field=java_field,
        java_type=java_type,
        db_column=db_column,
        db_type=jdbc_type if jdbc_type else infer_db_type(java_type),
        is_pk=is_pk,
        is_nullable=not is_pk,
    )

    if type_handler:
        col.converter = type_handler.rsplit('.', 1)[-1]

    return col


def _infer_java_type_from_jdbc(jdbc_type: str) -> str:
    """JDBC 타입에서 Java 타입 추론"""
    jdbc_map = {
        'BIGINT': 'Long', 'INTEGER': 'Integer', 'INT': 'Integer',
        'SMALLINT': 'Short', 'TINYINT': 'Integer',
        'VARCHAR': 'String', 'CHAR': 'String', 'NVARCHAR': 'String',
        'CLOB': 'String', 'LONGVARCHAR': 'String', 'TEXT': 'String',
        'DECIMAL': 'BigDecimal', 'NUMERIC': 'BigDecimal',
        'DOUBLE': 'Double', 'FLOAT': 'Float', 'REAL': 'Float',
        'BOOLEAN': 'Boolean', 'BIT': 'Boolean',
        'DATE': 'LocalDate', 'TIME': 'LocalTime',
        'TIMESTAMP': 'LocalDateTime', 'DATETIME': 'LocalDateTime',
        'BLOB': 'byte[]', 'BINARY': 'byte[]', 'VARBINARY': 'byte[]',
    }
    return jdbc_map.get(jdbc_type.upper(), 'String') if jdbc_type else 'String'


def _parse_association(element: ET.Element) -> Optional[RelationMapping]:
    """<association> 요소에서 ManyToOne/OneToOne 관계 추출"""
    java_type = element.attrib.get('javaType', '')
    column = element.attrib.get('column', '')
    prop = element.attrib.get('property', '')

    if not java_type and not prop:
        return None

    target = java_type.rsplit('.', 1)[-1] if java_type else prop

    return RelationMapping(
        relation_type='FK',  # MyBatis association → FK 관계
        target_entity=target,
        join_column=column,
        fetch_type='EAGER' if element.attrib.get('fetchType', '') != 'lazy' else 'LAZY',
    )


def _parse_collection(element: ET.Element) -> Optional[RelationMapping]:
    """<collection> 요소에서 OneToMany 관계 추출"""
    of_type = element.attrib.get('ofType', '')
    column = element.attrib.get('column', '')
    prop = element.attrib.get('property', '')

    if not of_type and not prop:
        return None

    target = of_type.rsplit('.', 1)[-1] if of_type else prop

    return RelationMapping(
        relation_type='OneToMany',
        target_entity=target,
        mapped_by=prop,
        join_column=column,
        fetch_type='EAGER' if element.attrib.get('fetchType', '') != 'lazy' else 'LAZY',
    )


# ---------------------------------------------------------------------------
# 메인 파싱 함수
# ---------------------------------------------------------------------------

def parse_mybatis_mapper_xml(filepath: str) -> List[EntityInfo]:
    """MyBatis Mapper XML 파일을 파싱하여 EntityInfo 리스트 반환.

    하나의 XML에 여러 테이블이 관련될 수 있으므로 List[EntityInfo]를 반환합니다.
    """
    tree = ET.parse(filepath)
    root = tree.getroot()

    namespace = root.attrib.get('namespace', '')
    mapper_name = namespace.rsplit('.', 1)[-1] if namespace else Path(filepath).stem

    # 1. <sql> 조각 수집 (include 해결용)
    sql_fragments: Dict[str, str] = {}
    for sql_elem in root.findall('sql'):
        frag_id = sql_elem.attrib.get('id', '')
        if frag_id:
            sql_fragments[frag_id] = _collect_sql_text(sql_elem)

    # 2. resultMap 파싱
    result_maps: Dict[str, Tuple[str, List[ColumnMapping], List[RelationMapping]]] = {}
    for rm in root.findall('resultMap'):
        rm_id = rm.attrib.get('id', '')
        rm_type = rm.attrib.get('type', '')
        cols, rels = _parse_result_map(rm)
        result_maps[rm_id] = (rm_type, cols, rels)

    # 3. SQL 구문 파싱
    statements: List[MyBatisStatement] = []
    for tag_name in ('select', 'insert', 'update', 'delete'):
        for elem in root.findall(tag_name):
            stmt = _parse_statement(elem, tag_name, sql_fragments)
            statements.append(stmt)

    # 4. 테이블별 EntityInfo 구성
    table_entities: Dict[str, EntityInfo] = {}

    # resultType에서 VO 클래스명 수집 (테이블 → 클래스명 매핑)
    _PRIMITIVE_TYPES = {
        'int', 'integer', 'long', 'short', 'byte', 'float', 'double',
        'boolean', 'string', 'date', 'map', 'hashmap', 'list', 'arraylist',
        'object', 'void', 'bigdecimal', 'biginteger',
    }
    _table_class_hints: Dict[str, str] = {}
    for tag_name_hint in ('select', 'insert', 'update', 'delete'):
        for elem in root.findall(tag_name_hint):
            rt = elem.attrib.get('resultType', '')
            if rt:
                class_simple = rt.rsplit('.', 1)[-1]
                # primitive/기본 타입은 클래스명 힌트에서 제외
                if class_simple.lower() in _PRIMITIVE_TYPES:
                    continue
                sql_text = _normalize_sql(_collect_sql_text(elem))
                tbls = _extract_tables_from_sql(sql_text)
                if tbls:
                    _table_class_hints[tbls[0]] = class_simple

    # 4a. resultMap 기반 EntityInfo 생성
    for rm_id, (rm_type, cols, rels) in result_maps.items():
        # resultMap에서 테이블명 추론: 관련 SELECT 문의 FROM 절에서 가져옴
        table_name = _find_table_for_result_map(rm_id, statements, root)
        if not table_name and cols:
            # fallback: resultMap에 연결된 SELECT가 없으면 스킵
            # (실제 테이블명을 알 수 없으므로 잘못된 엔티티 생성 방지)
            continue

        if table_name and table_name not in table_entities:
            type_simple = rm_type.rsplit('.', 1)[-1] if rm_type else mapper_name
            table_entities[table_name] = EntityInfo(
                class_name=type_simple,
                table_name=table_name,
                file_path=filepath,
                columns=list(cols),
                relations=list(rels),
            )
        elif table_name and table_name in table_entities:
            # 기존 엔티티에 컬럼/관계 병합
            existing = table_entities[table_name]
            _merge_columns(existing, cols)
            _merge_relations(existing, rels)

    # 4b. SQL 구문에서 추가 테이블 발견
    for stmt in statements:
        stmt_alias_map = _extract_table_aliases(stmt.raw_sql)
        for tbl in stmt.tables:
            if tbl not in table_entities:
                # resultType 힌트에서 클래스명 가져오기, 없으면 snake_to_camel
                class_name = _table_class_hints.get(tbl, _snake_to_camel(tbl))
                table_entities[tbl] = EntityInfo(
                    class_name=class_name,
                    table_name=tbl,
                    file_path=filepath,
                )
            # SQL에서 추출한 컬럼 정보 보강 — 별칭 붙은 컬럼은 자기 테이블에만 (A1)
            _enrich_columns_from_sql(table_entities[tbl], stmt, stmt_alias_map)

    # 4b-2. 미매칭 resultMap 컬럼을 SQL 기반 엔티티에 병합
    for rm_id, (rm_type, cols, rels) in result_maps.items():
        if not cols:
            continue
        # resultMap을 사용하는 SELECT에서 메인 테이블 찾기
        matched_table = _find_table_for_result_map(rm_id, statements, root)
        if matched_table and matched_table in table_entities:
            _merge_columns(table_entities[matched_table], cols)
            _merge_relations(table_entities[matched_table], rels)

    # 4c. JOIN 기반 FK 관계 추론
    for stmt in statements:
        fk_rels = _extract_join_fk_relations(stmt.raw_sql)
        for left_tbl, left_col, right_tbl, right_col in fk_rels:
            # _id, _seq, _no, _code 접미사가 있는 쪽이 FK를 가진 쪽
            if _is_fk_column(left_col) and left_tbl in table_entities:
                _add_fk_relation(table_entities, left_tbl, left_col, right_tbl)
            elif _is_fk_column(right_col) and right_tbl in table_entities:
                _add_fk_relation(table_entities, right_tbl, right_col, left_tbl)
            elif left_tbl in table_entities:
                # 접미사 없어도 JOIN 조건이면 FK 후보
                _add_fk_relation(table_entities, left_tbl, left_col, right_tbl)

    # 4d. SELECT AS alias 기반 컬럼 매핑 (resultType 프로젝트 지원)
    for stmt in statements:
        if stmt.type != 'SELECT':
            continue
        aliases = _extract_select_aliases(stmt.raw_sql)
        select_alias_map = _extract_table_aliases(stmt.raw_sql)
        for qualifier, db_col, alias in aliases:
            # 한정자(A.COL AS x)가 있으면 그 별칭의 테이블에만 귀속한다 (A1).
            # 한정자가 없거나 해석 불가하면 기존 동작(첫 번째 테이블) 유지.
            resolved_tbl = select_alias_map.get(qualifier) if qualifier else None
            if resolved_tbl and resolved_tbl in table_entities:
                candidate_tables = [resolved_tbl]
            else:
                candidate_tables = stmt.tables
            # alias가 camelCase면 Java 필드명으로 사용
            # 해당 테이블에 컬럼 추가
            for tbl in candidate_tables:
                if tbl in table_entities:
                    entity = table_entities[tbl]
                    existing_cols = {c.db_column for c in entity.columns}
                    if db_col not in existing_cols:
                        java_type, db_type = _infer_type_from_column_name(db_col)
                        ctx_java, ctx_db = _infer_type_from_sql_context(db_col, stmt.raw_sql)
                        if ctx_java:
                            java_type, db_type = ctx_java, ctx_db
                        if not java_type:
                            java_type = 'String'
                        if not db_type:
                            db_type = 'VARCHAR(255)'
                        entity.columns.append(ColumnMapping(
                            java_field=alias if alias[0].islower() else _snake_to_camel_field(db_col),
                            java_type=java_type,
                            db_column=db_col,
                            db_type=db_type,
                            is_pk=_is_pk_candidate(db_col),
                            is_nullable=not _is_pk_candidate(db_col),
                        ))
                    break  # 첫 번째 테이블(메인 테이블)에만 추가

    # 4e. WHERE 조건 기반 PK 보강 (SELECT/UPDATE/DELETE의 WHERE pk = #{param})
    for stmt in statements:
        if stmt.type not in ('SELECT', 'UPDATE', 'DELETE'):
            continue
        where_pks = _extract_where_pk_candidates(stmt.raw_sql)
        for tbl_name, entity in table_entities.items():
            for col in entity.columns:
                if col.db_column in where_pks and not col.is_pk:
                    # WHERE 조건에서 사용 + PK 후보 패턴 → PK 승격
                    if _is_pk_candidate(col.db_column) or _is_pk_weak_candidate(col.db_column):
                        col.is_pk = True
                        col.is_nullable = False

    return list(table_entities.values())


def _parse_statement(
    elem: ET.Element,
    tag_name: str,
    sql_fragments: Dict[str, str],
) -> MyBatisStatement:
    """단일 SQL 구문 요소 파싱"""
    stmt_id = elem.attrib.get('id', '')

    # <include refid="xxx"/> 해결
    _resolve_includes(elem, sql_fragments)

    raw_sql = _collect_sql_text(elem)
    sql_norm = _normalize_sql(raw_sql)

    return MyBatisStatement(
        id=stmt_id,
        type=_detect_statement_type(tag_name),
        tables=_extract_tables_from_sql(sql_norm),
        columns=_extract_columns_from_sql(sql_norm),
        conditions=[],
        parameters=_extract_parameters_from_sql(sql_norm),
        dynamic_branches=_collect_dynamic_branches(elem),
        raw_sql=sql_norm,
        column_owners=_extract_column_qualifiers(sql_norm),
    )


def _resolve_includes(elem: ET.Element, sql_fragments: Dict[str, str]):
    """<include refid="xxx"/> 를 실제 SQL 조각으로 치환"""
    for include in list(elem.iter('include')):
        ref_id = include.attrib.get('refid', '')
        if ref_id in sql_fragments:
            # include 태그의 tail 보존
            tail = include.tail or ''
            parent = _find_parent(elem, include)
            if parent is not None:
                idx = list(parent).index(include)
                parent.remove(include)
                # 텍스트로 삽입
                if idx == 0:
                    parent.text = (parent.text or '') + ' ' + sql_fragments[ref_id] + ' ' + tail
                else:
                    prev = list(parent)[idx - 1]
                    prev.tail = (prev.tail or '') + ' ' + sql_fragments[ref_id] + ' ' + tail


def _find_parent(root: ET.Element, target: ET.Element) -> Optional[ET.Element]:
    """XML 트리에서 부모 요소 찾기"""
    for parent in root.iter():
        for child in parent:
            if child is target:
                return parent
    return None


def _find_table_for_result_map(rm_id: str, statements: List[MyBatisStatement], root: ET.Element = None) -> str:
    """resultMap을 사용하는 SELECT 문에서 테이블명 추출"""
    # resultMap 속성이 rm_id인 SELECT 문 찾기
    if root is not None:
        for elem in root.findall('select'):
            if elem.attrib.get('resultMap', '') == rm_id:
                sql_text = _normalize_sql(_collect_sql_text(elem))
                tables = _extract_tables_from_sql(sql_text)
                if tables:
                    return tables[0]
    # fallback: 첫 번째 SELECT의 첫 번째 테이블
    for stmt in statements:
        if stmt.type == 'SELECT' and stmt.tables:
            return stmt.tables[0]
    return ''


# ---------------------------------------------------------------------------
# 보조 함수
# ---------------------------------------------------------------------------

def _snake_to_camel(name: str) -> str:
    """snake_case를 CamelCase로 변환"""
    parts = name.split('_')
    return ''.join(p.capitalize() for p in parts if p)


def _merge_columns(entity: EntityInfo, new_cols: List[ColumnMapping]):
    """기존 EntityInfo에 새 컬럼 병합 (중복 제거)"""
    existing = {c.db_column for c in entity.columns}
    for col in new_cols:
        if col.db_column not in existing:
            entity.columns.append(col)
            existing.add(col.db_column)


def _merge_relations(entity: EntityInfo, new_rels: List[RelationMapping]):
    """기존 EntityInfo에 새 관계 병합 (중복 제거)"""
    existing = {(r.relation_type, r.target_entity, r.join_column) for r in entity.relations}
    for rel in new_rels:
        key = (rel.relation_type, rel.target_entity, rel.join_column)
        if key not in existing:
            entity.relations.append(rel)
            existing.add(key)


def _column_belongs_to_table(col_name: str, table_name: str,
                             column_owners: Dict[str, set],
                             alias_map: Dict[str, str]) -> bool:
    """한정자(별칭) 정보로 컬럼이 이 테이블에 귀속되는지 판정 (A1).

    - 한정자 없이 등장한 적이 있거나 한정자 정보가 없으면 → 귀속 (기존 동작 유지)
    - 모든 등장이 한정자 붙음 + 해석된 테이블에 이 테이블이 없으면 → 미귀속
    - 한정자가 alias_map으로 해석되지 않으면 → 보수적으로 귀속
    """
    owners = (column_owners or {}).get(col_name)
    if not owners:
        return True
    if "" in owners:
        return True
    resolved = {alias_map.get(q) for q in owners if q in alias_map}
    unresolved = any(q not in alias_map for q in owners)
    if unresolved or not resolved:
        return True
    return table_name in resolved


def _enrich_columns_from_sql(entity: EntityInfo, stmt: MyBatisStatement,
                             alias_map: Dict[str, str] = None):
    """SQL 구문에서 추출한 컬럼 정보로 EntityInfo 보강 (타입 추론 + PK 감지).

    alias_map이 주어지면 별칭이 붙은 컬럼(A.ACCESS_KEY)은 그 별칭의 테이블에만
    귀속시킨다 — 조인 쿼리에서 다른 테이블의 컬럼이 이 엔티티로 새는 환각 방지 (A1).
    """
    existing = {c.db_column for c in entity.columns}
    for col_name in stmt.columns:
        if alias_map is not None and not _column_belongs_to_table(
                col_name, entity.table_name, stmt.column_owners, alias_map):
            continue
        if col_name not in existing:
            # 1. 컬럼명 패턴 기반 타입 추론
            java_type, db_type = _infer_type_from_column_name(col_name)
            # 2. SQL 함수 컨텍스트 기반 타입 추론 (패턴 추론보다 우선)
            ctx_java, ctx_db = _infer_type_from_sql_context(col_name, stmt.raw_sql)
            if ctx_java:
                java_type, db_type = ctx_java, ctx_db
            # 3. 기본값 fallback
            if not java_type:
                java_type = 'String'
            if not db_type:
                db_type = 'VARCHAR(255)'

            is_pk = _is_pk_candidate(col_name)

            entity.columns.append(ColumnMapping(
                java_field=_snake_to_camel_field(col_name),
                java_type=java_type,
                db_column=col_name,
                db_type=db_type,
                is_pk=is_pk,
                is_nullable=not is_pk,
            ))
            existing.add(col_name)
        else:
            # 기존 컬럼의 타입이 VARCHAR(255) 기본값이면 업그레이드 시도
            for col in entity.columns:
                if col.db_column == col_name and col.db_type == 'VARCHAR(255)':
                    java_type, db_type = _infer_type_from_column_name(col_name)
                    ctx_java, ctx_db = _infer_type_from_sql_context(col_name, stmt.raw_sql)
                    if ctx_java:
                        java_type, db_type = ctx_java, ctx_db
                    if db_type and db_type != 'VARCHAR(255)':
                        col.java_type = java_type
                        col.db_type = db_type
                    # 강한 PK 후보만 자동 업그레이드
                    if not col.is_pk and _is_pk_candidate(col_name):
                        col.is_pk = True
                        col.is_nullable = False
                    break


def _snake_to_camel_field(name: str) -> str:
    """snake_case를 camelCase 필드명으로 변환"""
    parts = name.split('_')
    if not parts:
        return name
    return parts[0] + ''.join(p.capitalize() for p in parts[1:])


def _add_fk_relation(
    table_entities: Dict[str, EntityInfo],
    fk_table: str,
    fk_column: str,
    ref_table: str,
):
    """FK 관계 추가"""
    if fk_table not in table_entities:
        return

    entity = table_entities[fk_table]
    # 이미 동일한 FK 관계가 있는지 확인
    for rel in entity.relations:
        if rel.join_column == fk_column and rel.target_entity == _snake_to_camel(ref_table):
            return

    entity.relations.append(RelationMapping(
        relation_type='FK',
        target_entity=_snake_to_camel(ref_table),
        join_column=fk_column,
    ))


def _is_fk_column(col_name: str) -> bool:
    """컬럼명이 FK 후보인지 판단 (_id, _seq, _no, _code 접미사)"""
    col = col_name.lower()
    return col.endswith(('_id', '_seq', '_no', '_code'))


def _extract_where_pk_candidates(sql: str) -> Set[str]:
    """WHERE 절에서 PK 후보 컬럼 추출.
    WHERE col = #{param} 패턴에서 PK 후보 접미사 컬럼을 반환.
    """
    candidates = set()
    sql_norm = _normalize_sql(sql)
    # WHERE table.col = #{param} 또는 WHERE col = #{param}
    for m in re.finditer(
        r'\bWHERE\s+(?:\w+\.)?(\w+)\s*=\s*[#$]\{',
        sql_norm, re.IGNORECASE
    ):
        col = m.group(1).lower()
        if _is_pk_candidate(col) or _is_pk_weak_candidate(col):
            candidates.add(col)
    # AND table.col = #{param} (WHERE 절 내 추가 조건)
    for m in re.finditer(
        r'\bAND\s+(?:\w+\.)?(\w+)\s*=\s*[#$]\{',
        sql_norm, re.IGNORECASE
    ):
        col = m.group(1).lower()
        if _is_pk_candidate(col) or _is_pk_weak_candidate(col):
            candidates.add(col)
    return candidates


# ---------------------------------------------------------------------------
# CLI 엔트리포인트
# ---------------------------------------------------------------------------

def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    target = sys.argv[1]
    output_format = 'markdown'
    scan_mode = False
    ddl_paths: List[str] = []

    rest = sys.argv[2:]
    i = 0
    while i < len(rest):
        arg = rest[i]
        if arg == '--scan':
            scan_mode = True
        elif arg in ('json', 'sql', 'markdown'):
            output_format = arg
        elif arg.startswith('--format'):
            if '=' in arg:
                output_format = arg.split('=', 1)[1]
            elif i + 1 < len(rest):
                i += 1
                output_format = rest[i]
            else:
                print("[mapper-inspector] WARN: --format 값 누락 — 기본값 사용",
                      file=sys.stderr)
        elif arg.startswith('--ddl-path'):
            if '=' in arg:
                ddl_paths.append(arg.split('=', 1)[1])
            elif i + 1 < len(rest):
                i += 1
                ddl_paths.append(rest[i])
            else:
                print("[mapper-inspector] WARN: --ddl-path 값 누락 — 무시",
                      file=sys.stderr)
        i += 1

    entities = []

    if scan_mode or os.path.isdir(target):
        for root_dir, dirs, files in os.walk(target):
            for fname in files:
                if fname.endswith('.xml'):
                    fpath = os.path.join(root_dir, fname)
                    with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                    if '<mapper' in content:
                        try:
                            parsed = parse_mybatis_mapper_xml(fpath)
                            entities.extend(parsed)
                        except Exception as e:
                            print(f"⚠️ 파싱 실패: {fpath}: {e}", file=sys.stderr)
    else:
        entities.extend(parse_mybatis_mapper_xml(target))

    # 크로스 파일 테이블 중복 병합
    merged: Dict[str, EntityInfo] = {}
    for entity in entities:
        key = entity.table_name
        if key in merged:
            existing = merged[key]
            _merge_columns(existing, entity.columns)
            _merge_relations(existing, entity.relations)
        else:
            merged[key] = entity
    entities = list(merged.values())

    # 위상 정렬
    entities = topological_sort(entities)

    # DDL 오버레이: DDL이 있으면 추정 타입/PK를 실제 DDL 기준으로 교정하고,
    # 각 컬럼에 type_source("ddl" | "inferred")를 표시한다.
    if not ddl_paths:
        project_root = find_project_root(target)
        if project_root:
            ddl_paths = discover_ddl_paths(project_root)
    ddl_tables = load_ddl_files(ddl_paths) if ddl_paths else {}
    matched_tables = apply_ddl_overlay(entities, ddl_tables)
    if ddl_tables:
        print(f"[mapper-inspector] DDL 참조: {ddl_paths} "
              f"(교정된 테이블: {matched_tables or '없음'})", file=sys.stderr)
    else:
        print("[mapper-inspector] DDL 미발견 — 컬럼 타입/PK는 추정값입니다 "
              "(type_source: inferred). --ddl-path로 DDL을 지정할 수 있습니다.",
              file=sys.stderr)

    if output_format == 'json':
        print(output_json(entities))
    elif output_format == 'sql':
        print("-- ================================================================")
        print("-- 셋업 SQL (FK 순서: 부모 → 자식)")
        print("-- ================================================================\n")
        print("START TRANSACTION;\n")
        for entity in entities:
            print(generate_setup_sql(entity))
        print("COMMIT;\n")

        print("-- ================================================================")
        print("-- 티어다운 SQL (FK 역순: 자식 → 부모)")
        print("-- ================================================================\n")
        print("START TRANSACTION;\nSET FOREIGN_KEY_CHECKS = 0;\n")
        for entity in reversed(entities):
            print(generate_teardown_sql(entity))
        print("SET FOREIGN_KEY_CHECKS = 1;\nCOMMIT;")
    else:
        print(output_markdown(entities))

        if len(entities) > 1:
            print("\n## INSERT 순서 (위상 정렬)")
            print("\n부모 테이블부터 자식 테이블 순서:\n")
            for i, e in enumerate(entities, 1):
                deps = [r.target_entity for r in e.relations if r.relation_type in ('ManyToOne', 'FK')]
                dep_str = f" (depends on: {', '.join(deps)})" if deps else ""
                print(f"{i}. `{e.table_name}` ({e.class_name}){dep_str}")

            print("\n## DELETE 순서 (역순)")
            print("\n자식 테이블부터 부모 테이블 순서:\n")
            for i, e in enumerate(reversed(entities), 1):
                print(f"{i}. `{e.table_name}` ({e.class_name})")


if __name__ == '__main__':
    main()
