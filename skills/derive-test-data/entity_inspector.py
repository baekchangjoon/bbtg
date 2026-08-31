#!/usr/bin/env python3
"""
entity_inspector.py
JPA Entity 파일을 파싱하여 테이블/컬럼 매핑 정보를 추출하고
셋업/티어다운 SQL 템플릿을 생성합니다.

사용법:
    python3 entity_inspector.py <entity_file.java> [--format json|sql|markdown]
    python3 entity_inspector.py <directory> --scan  # 디렉토리 내 모든 Entity 스캔

출력:
    - 테이블/컬럼 매핑 정보
    - FK 관계
    - INSERT 순서 (위상 정렬)
    - 셋업/티어다운 SQL 템플릿
"""

import re
import sys
import json
import os
from dataclasses import dataclass, field
from typing import List, Optional, Dict, Set, Tuple
from collections import defaultdict
from pathlib import Path

# Add common_lib to path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))
from common_lib.source_parser import JavaParser


@dataclass
class ColumnMapping:
    java_field: str
    java_type: str
    db_column: str
    db_type: str = ""
    is_pk: bool = False
    is_nullable: bool = True
    is_unique: bool = False
    length: int = 255
    is_generated: bool = False
    generation_strategy: str = ""
    enumerated: str = ""  # STRING or ORDINAL
    converter: str = ""
    formula: str = ""
    default_value: str = ""
    is_version: bool = False
    is_audit: str = ""  # CreatedDate, LastModifiedDate, CreatedBy, LastModifiedBy
    # 타입/PK 정보의 근거: "ddl"(실제 DDL에서 확인) | "inferred"(추정) | ""(JPA 경로 기본)
    type_source: str = ""


@dataclass
class RelationMapping:
    relation_type: str  # ManyToOne, OneToMany, OneToOne, ManyToMany
    target_entity: str
    mapped_by: str = ""
    join_column: str = ""
    join_table: str = ""
    cascade: List[str] = field(default_factory=list)
    fetch_type: str = "EAGER"
    orphan_removal: bool = False
    inverse_join_column: str = ""


@dataclass
class EntityInfo:
    class_name: str
    table_name: str
    file_path: str
    columns: List[ColumnMapping] = field(default_factory=list)
    relations: List[RelationMapping] = field(default_factory=list)
    where_clause: str = ""
    sql_delete: str = ""
    inheritance_strategy: str = ""
    discriminator_column: str = ""
    discriminator_value: str = ""
    is_embedded: bool = False
    superclass: str = ""


def camel_to_snake(name: str) -> str:
    """CamelCase를 snake_case로 변환"""
    s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
    return re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower()


def _get_ann_attr(parsed_anns: list, ann_name: str, attr_name: str, default: str = "") -> str:
    """parsed_annotations 리스트에서 특정 어노테이션의 속성값 추출"""
    for pa in parsed_anns:
        if pa["annotation"] == ann_name:
            return pa["attributes"].get(attr_name, default)
    return default


def _has_ann(parsed_anns: list, ann_name: str) -> bool:
    """parsed_annotations 리스트에서 특정 어노테이션 존재 여부 확인"""
    return any(pa["annotation"] == ann_name for pa in parsed_anns)


def _get_ann_attrs(parsed_anns: list, ann_name: str) -> dict:
    """parsed_annotations 리스트에서 특정 어노테이션의 전체 속성 dict 반환"""
    for pa in parsed_anns:
        if pa["annotation"] == ann_name:
            return pa["attributes"]
    return {}


def infer_db_type(java_type: str, length: int = 255) -> str:
    """Java 타입에서 DB 타입 추정"""
    type_map = {
        'Long': 'BIGINT', 'long': 'BIGINT',
        'Integer': 'INT', 'int': 'INT',
        'Short': 'SMALLINT', 'short': 'SMALLINT',
        'String': f'VARCHAR({length})',
        'Boolean': 'TINYINT(1)', 'boolean': 'TINYINT(1)',
        'BigDecimal': 'DECIMAL(19,2)',
        'Double': 'DOUBLE', 'double': 'DOUBLE',
        'Float': 'FLOAT', 'float': 'FLOAT',
        'LocalDateTime': 'DATETIME',
        'LocalDate': 'DATE',
        'LocalTime': 'TIME',
        'Instant': 'TIMESTAMP',
        'ZonedDateTime': 'TIMESTAMP',
        'Date': 'DATETIME',
        'byte[]': 'BLOB',
        'UUID': 'VARCHAR(36)',
        'Byte[]': 'BLOB',
    }
    return type_map.get(java_type, 'VARCHAR(255)')


def get_test_value(java_type: str, col_name: str, is_pk: bool = False,
                   enumerated: str = "", length: int = 255,
                   db_type: str = "") -> str:
    """테스트 데이터 기본값 생성"""
    if is_pk and java_type in ('Long', 'long', 'Integer', 'int'):
        return '9900000001'

    # db_type 기반 보정 (MyBatis에서 java_type이 String이지만 db_type이 날짜/숫자인 경우)
    if db_type:
        db_upper = db_type.upper()
        if db_upper in ('DATETIME', 'TIMESTAMP'):
            return "'2099-01-01 00:00:00'"
        if db_upper == 'DATE':
            return "'2099-01-01'"
        if db_upper == 'TIME':
            return "'00:00:00'"
        if db_upper.startswith('DECIMAL') or db_upper == 'NUMERIC':
            return '99999.99'
        if db_upper in ('INT', 'INTEGER', 'BIGINT', 'SMALLINT', 'TINYINT'):
            if is_pk:
                return '9900000001'
            return '99001'
        if db_upper == 'CHAR(1)':
            return "'Y'"

    value_map = {
        'Long': '9900000001', 'long': '9900000001',
        'Integer': '99001', 'int': '99001',
        'Short': '990', 'short': '990',
        'String': f"'TEST_{col_name.upper()}'",
        'Boolean': '1', 'boolean': '1',
        'BigDecimal': '99999.99',
        'Double': '99999.99', 'double': '99999.99',
        'Float': '999.99', 'float': '999.99',
        'LocalDateTime': "'2099-01-01 00:00:00'",
        'LocalDate': "'2099-01-01'",
        'LocalTime': "'00:00:00'",
        'Instant': "'2099-01-01 00:00:00'",
        'ZonedDateTime': "'2099-01-01 00:00:00'",
        'Date': "'2099-01-01 00:00:00'",
        'UUID': "'TEST00000-0000-0000-0000-000000000001'",
    }

    val = value_map.get(java_type, 'NULL')

    # String 타입이면 길이 제한 적용
    if java_type == 'String' and length < 50:
        truncated = f'TEST_{col_name.upper()}'[:length]
        val = f"'{truncated}'"

    return val


def parse_entity_file(filepath: str) -> EntityInfo:
    """Java Entity 파일을 파싱 (JavaParser AST 기반)"""
    parser = JavaParser()
    jc = parser.parse_file(Path(filepath))

    class_name = jc.name or os.path.basename(filepath).replace('.java', '')
    superclass = jc.extends or ""

    # 클래스 레벨 어노테이션에서 테이블명 추출
    class_parsed_anns = [JavaParser.parse_annotation_attributes(a) for a in jc.annotations]
    table_name = _get_ann_attr(class_parsed_anns, 'Table', 'name')
    if not table_name:
        table_name = camel_to_snake(class_name) + 's'

    entity = EntityInfo(
        class_name=class_name,
        table_name=table_name,
        file_path=filepath,
        superclass=superclass
    )

    # @Where
    where_clause = _get_ann_attr(class_parsed_anns, 'Where', 'clause')
    if where_clause:
        entity.where_clause = where_clause

    # @SQLDelete
    sql_delete = _get_ann_attr(class_parsed_anns, 'SQLDelete', 'sql')
    if sql_delete:
        entity.sql_delete = sql_delete

    # @Inheritance
    inheritance_strategy = _get_ann_attr(class_parsed_anns, 'Inheritance', 'strategy')
    if inheritance_strategy:
        entity.inheritance_strategy = inheritance_strategy.replace('InheritanceType.', '')

    # @DiscriminatorColumn
    disc_col = _get_ann_attr(class_parsed_anns, 'DiscriminatorColumn', 'name')
    if disc_col:
        entity.discriminator_column = disc_col

    # @DiscriminatorValue
    disc_val = _get_ann_attr(class_parsed_anns, 'DiscriminatorValue', 'value')
    if disc_val:
        entity.discriminator_value = disc_val

    # @Embeddable
    if _has_ann(class_parsed_anns, 'Embeddable'):
        entity.is_embedded = True

    # 필드 파싱 (AST 기반)
    for field_info in jc.fields_with_annotations:
        f_name = field_info["name"]
        f_type_raw = field_info["type"]
        annotations_raw = field_info["annotations"]
        parsed_anns = field_info["parsed_annotations"]

        # 제네릭 타입 처리
        f_type = re.sub(r'<.*>', '', f_type_raw)

        # 컬렉션 타입이면 연관관계 필드일 가능성
        is_collection = f_type in ('List', 'Set', 'Collection', 'Map')

        # 어노테이션 분석
        is_id = _has_ann(parsed_anns, 'Id')
        is_version = _has_ann(parsed_anns, 'Version')

        # 연관관계 체크
        relation_type = None
        for rt in ['ManyToOne', 'OneToMany', 'OneToOne', 'ManyToMany']:
            if _has_ann(parsed_anns, rt):
                relation_type = rt
                break

        if relation_type:
            # 연관관계 파싱
            rel = RelationMapping(
                relation_type=relation_type,
                target_entity=f_type
            )

            # 파라미터 추출 (AST 기반)
            rel_attrs = _get_ann_attrs(parsed_anns, relation_type)
            rel.mapped_by = rel_attrs.get('mappedBy', '')
            fetch = rel_attrs.get('fetch', 'FetchType.EAGER')
            rel.fetch_type = fetch.replace('FetchType.', '')
            if 'orphanRemoval' in rel_attrs:
                rel.orphan_removal = rel_attrs['orphanRemoval'] == 'true'

            # Cascade
            cascade_val = rel_attrs.get('cascade', '')
            if cascade_val:
                # {CascadeType.PERSIST, CascadeType.MERGE} 또는 CascadeType.ALL
                cascade_cleaned = cascade_val.strip('{}')
                rel.cascade = [c.strip().replace('CascadeType.', '')
                               for c in cascade_cleaned.split(',') if c.strip()]

            # @JoinColumn
            if _has_ann(parsed_anns, 'JoinColumn'):
                rel.join_column = _get_ann_attr(parsed_anns, 'JoinColumn', 'name')
            if _has_ann(parsed_anns, 'JoinTable'):
                rel.join_table = _get_ann_attr(parsed_anns, 'JoinTable', 'name')

            # target_entity가 컬렉션이면 제네릭에서 추출
            if is_collection:
                import re as _re
                generic_match = _re.search(r'<(\w+)>', f_type_raw)
                if generic_match:
                    rel.target_entity = generic_match.group(1)

            entity.relations.append(rel)
        else:
            # 일반 컬럼 파싱
            col = ColumnMapping(
                java_field=f_name,
                java_type=f_type,
                db_column=camel_to_snake(f_name),
                is_pk=is_id,
                is_version=is_version
            )

            # @Column
            if _has_ann(parsed_anns, 'Column'):
                col_attrs = _get_ann_attrs(parsed_anns, 'Column')
                col_name_val = col_attrs.get('name', '')
                if col_name_val:
                    col.db_column = col_name_val
                if 'nullable' in col_attrs:
                    col.is_nullable = col_attrs['nullable'] != 'false'
                if 'unique' in col_attrs:
                    col.is_unique = col_attrs['unique'] == 'true'
                if 'length' in col_attrs:
                    try:
                        col.length = int(col_attrs['length'])
                    except ValueError:
                        pass

            # @GeneratedValue
            if _has_ann(parsed_anns, 'GeneratedValue'):
                col.is_generated = True
                gen_attrs = _get_ann_attrs(parsed_anns, 'GeneratedValue')
                col.generation_strategy = gen_attrs.get('strategy', 'AUTO').replace('GenerationType.', '')

            # @Enumerated
            if _has_ann(parsed_anns, 'Enumerated'):
                enum_attrs = _get_ann_attrs(parsed_anns, 'Enumerated')
                enum_val = enum_attrs.get('value', '')
                if 'STRING' in enum_val or 'STRING' in str(annotations_raw):
                    col.enumerated = 'STRING'
                else:
                    col.enumerated = 'ORDINAL'

            # @Convert
            if _has_ann(parsed_anns, 'Convert'):
                convert_attrs = _get_ann_attrs(parsed_anns, 'Convert')
                col.converter = convert_attrs.get('converter', 'custom')

            # @Formula
            if _has_ann(parsed_anns, 'Formula'):
                formula_attrs = _get_ann_attrs(parsed_anns, 'Formula')
                col.formula = formula_attrs.get('value', '')

            # Audit
            if _has_ann(parsed_anns, 'CreatedDate'):
                col.is_audit = 'CreatedDate'
            elif _has_ann(parsed_anns, 'LastModifiedDate'):
                col.is_audit = 'LastModifiedDate'
            elif _has_ann(parsed_anns, 'CreatedBy'):
                col.is_audit = 'CreatedBy'
            elif _has_ann(parsed_anns, 'LastModifiedBy'):
                col.is_audit = 'LastModifiedBy'

            # DB 타입 추정
            col.db_type = infer_db_type(f_type, col.length)

            entity.columns.append(col)

    return entity


def topological_sort(entities: List[EntityInfo]) -> List[EntityInfo]:
    """FK 관계 기반 위상 정렬 (부모 먼저)"""
    # 의존성 그래프 구성
    name_map = {e.class_name: e for e in entities}
    in_degree = defaultdict(int)
    graph = defaultdict(list)

    for entity in entities:
        for rel in entity.relations:
            if rel.relation_type in ('ManyToOne', 'FK') and rel.target_entity in name_map:
                # entity depends on rel.target_entity
                graph[rel.target_entity].append(entity.class_name)
                in_degree[entity.class_name] += 1

    # BFS 위상 정렬
    queue = [e.class_name for e in entities if in_degree[e.class_name] == 0]
    sorted_names = []

    while queue:
        node = queue.pop(0)
        sorted_names.append(node)
        for neighbor in graph[node]:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    # 순환 참조가 있는 경우 남은 것 추가
    remaining = [e.class_name for e in entities if e.class_name not in sorted_names]
    sorted_names.extend(remaining)

    return [name_map[n] for n in sorted_names if n in name_map]


def generate_setup_sql(entity: EntityInfo) -> str:
    """Entity에 대한 셋업 SQL 생성"""
    insertable_cols = [c for c in entity.columns
                       if not c.formula and not (c.is_generated and c.generation_strategy == 'IDENTITY')]

    if not insertable_cols:
        return f"-- {entity.table_name}: 삽입 가능한 컬럼 없음\n"

    col_names = ', '.join(c.db_column for c in insertable_cols)
    values = ', '.join(get_test_value(c.java_type, c.db_column, c.is_pk, c.enumerated, c.length, c.db_type)
                       for c in insertable_cols)

    # ON DUPLICATE KEY UPDATE (PK 제외)
    update_cols = [c for c in insertable_cols if not c.is_pk and not c.is_version]
    update_clause = ', '.join(f'{c.db_column} = VALUES({c.db_column})' for c in update_cols)

    sql = f"""-- ============================================
-- [{entity.table_name}] 셋업
-- Entity: {entity.class_name}
-- 소스: {entity.file_path}
"""
    if entity.where_clause:
        sql += f"-- ⚠️ @Where 조건: {entity.where_clause}\n"
    if entity.sql_delete:
        sql += f"-- ⚠️ Soft Delete: {entity.sql_delete}\n"

    sql += f"""-- ============================================

-- 백업
CREATE TEMPORARY TABLE IF NOT EXISTS _backup_{entity.table_name}_{{{{timestamp}}}} AS
SELECT * FROM {entity.table_name} WHERE {{{{pk_condition}}}};

-- 삽입
INSERT INTO {entity.table_name} ({col_names})
VALUES ({values})"""

    if update_clause:
        sql += f"\nON DUPLICATE KEY UPDATE\n    {update_clause};"
    else:
        sql += ";"

    sql += f"""

-- 검증
SELECT COUNT(*) AS cnt FROM {entity.table_name} WHERE {{{{pk_condition}}}};
"""
    return sql


def generate_teardown_sql(entity: EntityInfo) -> str:
    """Entity에 대한 티어다운 SQL 생성"""
    sql = f"""-- ============================================
-- [{entity.table_name}] 복원
-- Entity: {entity.class_name}
-- ============================================

-- 테스트 데이터 삭제
DELETE FROM {entity.table_name} WHERE {{{{test_data_condition}}}};

-- 원본 복원
INSERT INTO {entity.table_name}
SELECT * FROM _backup_{entity.table_name}_{{{{timestamp}}}}
ON DUPLICATE KEY UPDATE
"""
    insertable_cols = [c for c in entity.columns if not c.formula]
    updates = [f'    {c.db_column} = VALUES({c.db_column})' for c in insertable_cols]
    sql += ',\n'.join(updates) + ';\n'

    sql += f"""
-- 백업 정리
DROP TEMPORARY TABLE IF EXISTS _backup_{entity.table_name}_{{{{timestamp}}}};
"""
    return sql


def _column_to_dict(c: ColumnMapping) -> dict:
    """ColumnMapping → JSON dict. type_source는 설정된 경우에만 포함한다
    (MyBatis 경로 전용 — JPA 경로의 기존 출력 스키마는 그대로 유지)."""
    d = {
        'java_field': c.java_field,
        'java_type': c.java_type,
        'db_column': c.db_column,
        'db_type': c.db_type,
        'is_pk': c.is_pk,
        'is_nullable': c.is_nullable,
        'is_unique': c.is_unique,
        'is_generated': c.is_generated,
        'enumerated': c.enumerated,
        'formula': c.formula,
    }
    if c.type_source:
        d['type_source'] = c.type_source
    return d


def output_json(entities: List[EntityInfo]) -> str:
    """JSON 형식 출력"""
    result = []
    for entity in entities:
        e_dict = {
            'class_name': entity.class_name,
            'table_name': entity.table_name,
            'file_path': entity.file_path,
            'where_clause': entity.where_clause,
            'sql_delete': entity.sql_delete,
            'columns': [_column_to_dict(c) for c in entity.columns],
            'relations': [
                {
                    'type': r.relation_type,
                    'target': r.target_entity,
                    'join_column': r.join_column,
                    'mapped_by': r.mapped_by,
                    'cascade': r.cascade,
                    'orphan_removal': r.orphan_removal,
                }
                for r in entity.relations
            ]
        }
        result.append(e_dict)
    return json.dumps(result, indent=2, ensure_ascii=False)


def output_markdown(entities: List[EntityInfo]) -> str:
    """Markdown 형식 출력"""
    md = "# Entity → DB 매핑 분석 결과\n\n"

    for entity in entities:
        md += f"## {entity.class_name} → `{entity.table_name}`\n\n"
        md += f"- 파일: `{entity.file_path}`\n"
        if entity.where_clause:
            md += f"- ⚠️ @Where: `{entity.where_clause}`\n"
        if entity.sql_delete:
            md += f"- ⚠️ Soft Delete: `{entity.sql_delete}`\n"
        md += "\n"

        # 컬럼 테이블
        md += "| Java 필드 | DB 컬럼 | 타입 | PK | Nullable | 특이사항 |\n"
        md += "|-----------|---------|------|:--:|:--------:|----------|\n"
        for col in entity.columns:
            notes = []
            if col.is_generated:
                notes.append(f"Generated({col.generation_strategy})")
            if col.enumerated:
                notes.append(f"Enum({col.enumerated})")
            if col.formula:
                notes.append("Formula(가상)")
            if col.is_version:
                notes.append("@Version")
            if col.is_audit:
                notes.append(f"Audit({col.is_audit})")
            if col.converter:
                notes.append("Converter")
            if col.type_source:
                notes.append(f"type_source:{col.type_source}")

            md += f"| {col.java_field} | {col.db_column} | {col.db_type} "
            md += f"| {'✓' if col.is_pk else ''} "
            md += f"| {'✓' if col.is_nullable else '✗'} "
            md += f"| {', '.join(notes)} |\n"

        md += "\n"

        # 연관관계
        if entity.relations:
            md += "### 연관관계\n\n"
            for rel in entity.relations:
                md += f"- **{rel.relation_type}** → `{rel.target_entity}`"
                if rel.join_column:
                    md += f" (FK: `{rel.join_column}`)"
                if rel.mapped_by:
                    md += f" (mappedBy: `{rel.mapped_by}`)"
                if rel.cascade:
                    md += f" [cascade: {', '.join(rel.cascade)}]"
                if rel.orphan_removal:
                    md += " [orphanRemoval]"
                md += "\n"
            md += "\n"

    return md


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    target = sys.argv[1]
    output_format = 'markdown'
    scan_mode = False

    for arg in sys.argv[2:]:
        if arg == '--scan':
            scan_mode = True
        elif arg in ('json', 'sql', 'markdown'):
            output_format = arg
        elif arg.startswith('--format'):
            output_format = arg.split('=')[1] if '=' in arg else sys.argv[sys.argv.index(arg) + 1]

    entities = []

    if scan_mode or os.path.isdir(target):
        # 디렉토리 스캔
        for root, dirs, files in os.walk(target):
            for fname in files:
                if fname.endswith('.java'):
                    fpath = os.path.join(root, fname)
                    with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                    if '@Entity' in content or '@Table' in content:
                        try:
                            entity = parse_entity_file(fpath)
                            entities.append(entity)
                        except Exception as e:
                            print(f"⚠️ 파싱 실패: {fpath}: {e}", file=sys.stderr)
                elif fname.endswith('.xml'):
                    fpath = os.path.join(root, fname)
                    with open(fpath, 'r', encoding='utf-8', errors='ignore') as f:
                        content = f.read()
                    if '<mapper' in content:
                        try:
                            from mapper_inspector import parse_mybatis_mapper_xml
                            mybatis_entities = parse_mybatis_mapper_xml(fpath)
                            entities.extend(mybatis_entities)
                        except ImportError:
                            print(f"⚠️ MyBatis 파서 미설치: {fpath}", file=sys.stderr)
                        except Exception as e:
                            print(f"⚠️ MyBatis 파싱 실패: {fpath}: {e}", file=sys.stderr)
    else:
        # 단일 파일
        entities.append(parse_entity_file(target))

    # 위상 정렬
    entities = topological_sort(entities)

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
                deps = [r.target_entity for r in e.relations if r.relation_type == 'ManyToOne']
                dep_str = f" (depends on: {', '.join(deps)})" if deps else ""
                print(f"{i}. `{e.table_name}` ({e.class_name}){dep_str}")

            print("\n## DELETE 순서 (역순)")
            print("\n자식 테이블부터 부모 테이블 순서:\n")
            for i, e in enumerate(reversed(entities), 1):
                print(f"{i}. `{e.table_name}` ({e.class_name})")


if __name__ == '__main__':
    main()
