#!/usr/bin/env python3
"""SQL/MyBatis/JPQL 테이블·컬럼 해석 유틸리티 — dependency-map 에서 동작 변경 없이 이동 (REQ-038)."""
from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from common_lib.source_parser import JavaParser


@dataclass
class TableInfo:
    name: str
    columns: list[str] = field(default_factory=list)
    operation: str = "SELECT"  # SELECT, INSERT, UPDATE, DELETE
    used_by: str = ""


@dataclass
class MapperSqlInfo:
    mapper_id: str
    sql_type: str  # select, insert, update, delete
    tables: list[TableInfo] = field(default_factory=list)
    raw_sql: str = ""


_LEGACY_MARKERS = ("build" + ".xml", "." + "classpath")      # Ant·Eclipse 프로젝트 표식 (4d M-I6)


def find_src_root(file_path: Path) -> Path:
    """Auto-detect source root: `src/main/java` 조상 → `src/java` 조상 → 형제에 Ant·Eclipse 표식이 있는 `src` 조상 → 파일의 디렉터리."""
    for parent in file_path.parents:
        if parent.name == "java" and parent.parent.name == "main":
            return parent
    for parent in file_path.parents:
        if parent.name == "java" and parent.parent.name == "src":
            return parent
    for parent in file_path.parents:
        if parent.name == "src" and any((parent.parent / m).exists() for m in _LEGACY_MARKERS):
            return parent
    return file_path.parent


def find_mapper_root(src_root: Path) -> Path:
    """Auto-detect MyBatis mapper XML root — 후보 중 존재하는 첫 디렉터리(기존 두 후보가 먼저, 4d M-I6).
    아무것도 없으면 지금처럼 `src_root.parent/resources`."""
    base = src_root.parent
    for cand in (base / "resources" / "mapper", base / "resources", base / "res" / "mapper", base / "res",
                 src_root / "mapper", base / "conf", src_root):
        if cand.is_dir():
            return cand
    return base / "resources"


def fqn_to_file(fqn: str, src_root: Path) -> Path | None:
    if not fqn:
        return None
    rel = fqn.replace(".", "/") + ".java"
    p = src_root / rel
    return p if p.exists() else None


def _detect_query_type(query: str) -> str:
    """Detect SQL/JPQL query type."""
    q = query.strip().upper()
    if q.startswith("SELECT") or q.startswith("FROM"):
        return "SELECT"
    elif q.startswith("INSERT"):
        return "INSERT"
    elif q.startswith("UPDATE"):
        return "UPDATE"
    elif q.startswith("DELETE"):
        return "DELETE"
    return "SELECT"


def _extract_tables_from_jpql(jpql: str, src_root: Path, parser: JavaParser) -> list[TableInfo]:
    """Extract table info from JPQL by resolving entity names to @Table annotations."""
    tables = []
    # JPQL uses entity class names: FROM User u, JOIN u.orders o
    entity_pattern = re.compile(r'\bFROM\s+(\w+)', re.IGNORECASE)
    for m in entity_pattern.finditer(jpql):
        entity_name = m.group(1)
        table_name = _resolve_entity_table_name(entity_name, src_root, parser)
        if table_name:
            tables.append(TableInfo(name=table_name, operation=_detect_query_type(jpql)))

    # JOIN entity references
    join_pattern = re.compile(r'\bJOIN\s+(?:\w+\.)?(\w+)', re.IGNORECASE)
    seen = {t.name for t in tables}
    for m in join_pattern.finditer(jpql):
        entity_name = m.group(1)
        # Skip if it looks like a field path (lowercase first letter)
        if entity_name[0].islower():
            continue
        table_name = _resolve_entity_table_name(entity_name, src_root, parser)
        if table_name and table_name not in seen:
            seen.add(table_name)
            tables.append(TableInfo(name=table_name, operation=_detect_query_type(jpql)))

    return tables


def _resolve_entity_table_name(entity_name: str, src_root: Path, parser: JavaParser) -> str | None:
    """Resolve JPA entity class name to actual DB table name via @Table annotation."""
    # Search for entity class file
    for java_file in src_root.rglob(f"{entity_name}.java"):
        try:
            content = java_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            print("WARN: %s 읽기 실패 — 건너뜀 (%s)" % (java_file, exc), file=sys.stderr)
            continue

        # Check if it's an @Entity class
        if "@Entity" not in content:
            continue

        # Extract @Table(name = "...")
        table_match = re.search(r'@Table\s*\(\s*(?:name\s*=\s*)?["\'](\w+)["\']', content)
        if table_match:
            return table_match.group(1).upper()

        # No @Table → default to entity class name (uppercase)
        return entity_name.upper()

    return entity_name.upper()  # Fallback: use entity name as table name


def find_mybatis_sql(mapper_fqn: str, method_id: str, mapper_root: Path) -> MapperSqlInfo | None:
    """Find SQL statement in MyBatis XML mapper files."""
    if not mapper_root.exists():
        return None

    for xml_file in mapper_root.rglob("*.xml"):
        try:
            content = xml_file.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            print("WARN: %s 읽기 실패 — 건너뜀 (%s)" % (xml_file, exc), file=sys.stderr)
            continue

        # Check namespace matches
        ns_match = re.search(r'namespace\s*=\s*["\']([^"\']+)["\']', content)
        if not ns_match:
            continue

        if mapper_fqn and ns_match.group(1) != mapper_fqn:
            continue

        # Find the SQL statement by id
        pattern = rf'<(select|insert|update|delete)\s+[^>]*id\s*=\s*["\']({re.escape(method_id)})["\'][^>]*>(.*?)</\1>'
        sql_match = re.search(pattern, content, re.DOTALL)
        if not sql_match:
            continue

        sql_type = sql_match.group(1)
        raw_sql = sql_match.group(3).strip()

        # Extract tables
        tables = extract_tables_from_sql(raw_sql, sql_type)

        return MapperSqlInfo(
            mapper_id=method_id,
            sql_type=sql_type.upper(),
            tables=tables,
            raw_sql=raw_sql,
        )

    return None


def extract_tables_from_sql(sql: str, sql_type: str) -> list[TableInfo]:
    """Extract table names and columns from SQL.

    `schema.table` 은 `TABLE` 로, 백틱/큰따옴표/대괄호 인용은 벗겨서 canonical 이름을 돌려준다.
    서브셀렉트 `FROM (SELECT …) t` 는 테이블로 세지 않는다 (호출자가 0개를 판정 불가로 다룬다).
    """
    # Clean MyBatis dynamic SQL tags
    clean = re.sub(r'<[^>]+>', ' ', sql)
    clean = re.sub(r'#\{[^}]+\}', '?', clean)
    clean = re.sub(r'\$\{[^}]+\}', '?', clean)
    clean = re.sub(r'\s+', ' ', clean).strip()
    # 인용 식별자·스키마 접두사 정규화: `demo`.`ORDERS` / "orders" / demo.ORDERS → ORDERS (컬럼 alias.col 은 유지)
    clean = re.sub(r'[`"\[](\w+)[`"\]]', r'\1', clean)
    clean = re.sub(r'\b(FROM|JOIN|INTO|UPDATE)\s+(?:\w+\s*\.\s*)+(\w+)', r'\1 \2', clean, flags=re.IGNORECASE)

    tables = []
    seen = set()

    op = sql_type.upper()

    # FROM / JOIN patterns — match table names
    # Handle comma-separated tables: FROM TABLE_A a, TABLE_B b, TABLE_C c
    # NOTE: terminators need word boundaries — otherwise a table named ORDERS
    # matches the ORDER terminator and the whole FROM clause is lost.
    from_match = re.search(
        r'\bFROM\s+(.*?)(?=\bWHERE\b|\bORDER\s+BY\b|\bGROUP\s+BY\b|\bHAVING\b|\bLIMIT\b|$)',
        clean, re.IGNORECASE | re.DOTALL)
    if from_match:
        from_clause = from_match.group(1)
        # Split by JOIN keywords first, then by commas
        parts = re.split(r'\b(?:INNER|LEFT|RIGHT|CROSS|OUTER)?\s*JOIN\b', from_clause, flags=re.IGNORECASE)
        for part in parts:
            # Split by commas for old-style joins
            for segment in part.split(","):
                segment = segment.strip()
                # Extract first word (table name)
                tm = re.match(r'(?:\w+\s*\.\s*)*(\w+)', segment)   # 콤마 조인의 schema.table 도 마지막 세그먼트
                if tm:
                    tname = tm.group(1).upper()
                    if tname in ("SELECT", "WHERE", "AND", "OR", "ON", "AS", "SET",
                                  "INTO", "VALUES", "UPDATE", "DELETE", "INSERT",
                                  "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "DUAL"):
                        continue
                    if tname not in seen:
                        seen.add(tname)
                        cols = extract_columns_for_table(clean, tname)
                        tables.append(TableInfo(name=tname, columns=cols, operation=op))

    # Also catch explicit JOIN ... ON patterns not in FROM clause
    for m in re.finditer(r'\bJOIN\s+(\w+)', clean, re.IGNORECASE):
        tname = m.group(1).upper()
        if tname in ("SELECT", "WHERE", "AND", "OR", "ON", "AS", "SET",
                      "INTO", "VALUES", "UPDATE", "DELETE", "INSERT",
                      "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "DUAL"):
            continue
        if tname not in seen:
            seen.add(tname)
            cols = extract_columns_for_table(clean, tname)
            tables.append(TableInfo(name=tname, columns=cols, operation=op))

    # INSERT INTO pattern
    for m in re.finditer(r'INSERT\s+(?:IGNORE\s+)?INTO\s+(\w+)', clean, re.IGNORECASE):
        tname = m.group(1).upper()
        if tname not in seen:
            seen.add(tname)
            cols = extract_insert_columns(clean, tname)
            tables.append(TableInfo(name=tname, columns=cols, operation="INSERT"))

    # UPDATE pattern — `UPDATE t [AS x] SET` 와 `UPDATE t [AS x] [INNER|LEFT [OUTER]] JOIN u … SET` 의 대상 t
    update_targets = re.findall(
        r'\bUPDATE\s+(\w+)(?:\s+(?:AS\s+)?\w+)?\s+(?:SET\b|(?:(?:INNER|LEFT(?:\s+OUTER)?)\s+)?JOIN\b)', clean, re.IGNORECASE)
    if re.match(r'UPDATE\b', clean, re.IGNORECASE) and not update_targets:
        return []          # UPDATE 문인데 대상을 해석하지 못함(`UPDATE a, b SET` 등) → 0개로 돌려 호출자가 unknown 처리
    for target in update_targets:
        tname = target.upper()
        if tname not in seen:
            seen.add(tname)
            cols = extract_update_columns(clean)
            tables.append(TableInfo(name=tname, columns=cols, operation="UPDATE"))

    return tables


_NON_ALIAS_KEYWORDS = {
    "WHERE", "ORDER", "GROUP", "HAVING", "LIMIT", "ON", "SET",
    "LEFT", "RIGHT", "INNER", "OUTER", "CROSS", "JOIN",
    "AND", "OR", "AS", "VALUES", "UNION", "SELECT",
    "IN", "NOT", "IS", "NULL", "BY",
}


def extract_columns_for_table(sql: str, table_name: str) -> list[str]:
    """Extract column names referenced for a specific table."""
    cols = set()
    # Alias detection: SOME_TABLE alias or SOME_TABLE AS alias
    alias = ""
    alias_match = re.search(
        rf'{re.escape(table_name)}\s+(?:AS\s+)?(\w+)',
        sql, re.IGNORECASE
    )
    if alias_match and alias_match.group(1).upper() not in _NON_ALIAS_KEYWORDS:
        alias = alias_match.group(1)

    # Find columns with alias prefix
    if alias:
        for m in re.finditer(rf'{re.escape(alias)}\.(\w+)', sql):
            cols.add(m.group(1).upper())

    # Find columns in SELECT list (without alias)
    select_match = re.search(r'SELECT\s+(.*?)\s+FROM', sql, re.IGNORECASE | re.DOTALL)
    if select_match and not cols:
        select_part = select_match.group(1)
        for m in re.finditer(r'(\w+)\s+(?:AS\s+)?(\w+)', select_part):
            cols.add(m.group(1).upper())

    return sorted(cols)


def extract_insert_columns(sql: str, table_name: str) -> list[str]:
    """Extract column names from INSERT statement."""
    m = re.search(
        rf'INSERT\s+(?:IGNORE\s+)?INTO\s+{re.escape(table_name)}\s*\(([^)]+)\)',
        sql, re.IGNORECASE
    )
    if m:
        return [c.strip().upper() for c in m.group(1).split(",") if c.strip()]
    return []


def extract_update_columns(sql: str) -> list[str]:
    """Extract column names from UPDATE SET clause."""
    cols = set()
    set_match = re.search(r'SET\s+(.*?)(?:WHERE|$)', sql, re.IGNORECASE | re.DOTALL)
    if set_match:
        for m in re.finditer(r'(\w+)\s*=', set_match.group(1)):
            cols.add(m.group(1).upper())
    return sorted(cols)


detect_query_type = _detect_query_type
extract_tables_from_jpql = _extract_tables_from_jpql
resolve_entity_table_name = _resolve_entity_table_name
