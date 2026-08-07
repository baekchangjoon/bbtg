#!/usr/bin/env python3
"""
Extract DB Fixtures Skill

Extracts database test fixture requirements from Java entities, JPA repositories,
and MyBatis mappers to generate test data for integration tests.

Supports: MySQL, PostgreSQL, Oracle, Altibase
ORMs: JPA, MyBatis
"""
from __future__ import annotations


import argparse
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

# Add lib to path
sys.path.append(str(Path(__file__).resolve().parent.parent.parent))

from common_lib.source_parser import JavaParser, JavaClass, JavaMethod


# ─────────────────────────────────────────────
# Database-Specific Type Mappings
# ─────────────────────────────────────────────

DB_TYPE_MAP = {
    "mysql": {
        "String": "VARCHAR",
        "Long": "BIGINT",
        "long": "BIGINT",
        "Integer": "INT",
        "int": "INT",
        "Short": "SMALLINT",
        "short": "SMALLINT",
        "Double": "DOUBLE",
        "double": "DOUBLE",
        "Float": "FLOAT",
        "float": "FLOAT",
        "Boolean": "TINYINT(1)",
        "boolean": "TINYINT(1)",
        "BigDecimal": "DECIMAL",
        "LocalDateTime": "DATETIME",
        "LocalDate": "DATE",
        "LocalTime": "TIME",
        "Instant": "TIMESTAMP",
        "Date": "DATETIME",
        "byte[]": "BLOB",
        "Byte[]": "BLOB",
    },
    "postgresql": {
        "String": "VARCHAR",
        "Long": "BIGINT",
        "long": "BIGINT",
        "Integer": "INTEGER",
        "int": "INTEGER",
        "Short": "SMALLINT",
        "short": "SMALLINT",
        "Double": "DOUBLE PRECISION",
        "double": "DOUBLE PRECISION",
        "Float": "REAL",
        "float": "REAL",
        "Boolean": "BOOLEAN",
        "boolean": "BOOLEAN",
        "BigDecimal": "NUMERIC",
        "LocalDateTime": "TIMESTAMP",
        "LocalDate": "DATE",
        "LocalTime": "TIME",
        "Instant": "TIMESTAMP WITH TIME ZONE",
        "Date": "TIMESTAMP",
        "byte[]": "BYTEA",
        "Byte[]": "BYTEA",
    },
    "oracle": {
        "String": "VARCHAR2",
        "Long": "NUMBER(19)",
        "long": "NUMBER(19)",
        "Integer": "NUMBER(10)",
        "int": "NUMBER(10)",
        "Short": "NUMBER(5)",
        "short": "NUMBER(5)",
        "Double": "NUMBER",
        "double": "NUMBER",
        "Float": "NUMBER",
        "float": "NUMBER",
        "Boolean": "NUMBER(1)",
        "boolean": "NUMBER(1)",
        "BigDecimal": "NUMBER",
        "LocalDateTime": "TIMESTAMP",
        "LocalDate": "DATE",
        "LocalTime": "TIMESTAMP",
        "Instant": "TIMESTAMP WITH TIME ZONE",
        "Date": "DATE",
        "byte[]": "BLOB",
        "Byte[]": "BLOB",
    },
    "altibase": {
        "String": "VARCHAR",
        "Long": "BIGINT",
        "long": "BIGINT",
        "Integer": "INTEGER",
        "int": "INTEGER",
        "Short": "SMALLINT",
        "short": "SMALLINT",
        "Double": "DOUBLE",
        "double": "DOUBLE",
        "Float": "FLOAT",
        "float": "FLOAT",
        "Boolean": "SMALLINT",
        "boolean": "SMALLINT",
        "BigDecimal": "NUMERIC",
        "LocalDateTime": "DATE",
        "LocalDate": "DATE",
        "LocalTime": "DATE",
        "Instant": "DATE",
        "Date": "DATE",
        "byte[]": "BLOB",
        "Byte[]": "BLOB",
    },
}

# Sample value generation by Java type
SAMPLE_VALUES = {
    "String": "'testValue'",
    "Long": "1",
    "long": "1",
    "Integer": "1",
    "int": "1",
    "Short": "1",
    "short": "1",
    "Double": "1.0",
    "double": "1.0",
    "Float": "1.0",
    "float": "1.0",
    "Boolean": "true",
    "boolean": "true",
    "BigDecimal": "100.00",
    "LocalDateTime": "'2025-01-01 00:00:00'",
    "LocalDate": "'2025-01-01'",
    "LocalTime": "'00:00:00'",
    "Instant": "'2025-01-01 00:00:00'",
    "Date": "'2025-01-01 00:00:00'",
}

# ID generation strategy → SQL constraint
ID_STRATEGY_MAP = {
    "IDENTITY": "AUTO_INCREMENT",  # MySQL
    "SEQUENCE": "SEQUENCE",
    "AUTO": "AUTO_INCREMENT",
    "TABLE": "AUTO_INCREMENT",
}

ID_STRATEGY_MAP_PG = {
    "IDENTITY": "GENERATED ALWAYS AS IDENTITY",
    "SEQUENCE": "SEQUENCE",
    "AUTO": "SERIAL",
}

ID_STRATEGY_MAP_ORACLE = {
    "IDENTITY": "GENERATED ALWAYS AS IDENTITY",
    "SEQUENCE": "SEQUENCE",
    "AUTO": "SEQUENCE",
}


# ─────────────────────────────────────────────
# Entity Analyzer (JPA)
# ─────────────────────────────────────────────

class EntityAnalyzer:
    """Analyzes JPA Entity classes to extract table schema information."""

    def __init__(self, parser: JavaParser, db_type: str = "mysql"):
        self.parser = parser
        self.db_type = db_type
        self.type_map = DB_TYPE_MAP.get(db_type, DB_TYPE_MAP["mysql"])

    def analyze(self, entity_file: Path) -> Optional[dict]:
        """Parse a JPA entity file and extract table schema."""
        jc = self.parser.parse_file(entity_file)
        if not jc:
            return None

        # Check if this is actually an @Entity class
        is_entity = any("@Entity" in ann for ann in jc.annotations)
        if not is_entity:
            return None

        table_name = self._extract_table_name(jc)
        columns = self._extract_columns(jc)
        relationships = self._extract_relationships(jc)

        return {
            "table_name": table_name,
            "entity_class": jc.name,
            "source_file": str(entity_file),
            "columns": columns,
            "relationships": relationships,
        }

    def _extract_table_name(self, jc: JavaClass) -> str:
        """Extract table name from @Table annotation or derive from class name."""
        for ann in jc.annotations:
            if "@Table" in ann:
                parsed = JavaParser.parse_annotation_attributes(ann)
                name = parsed["attributes"].get("name", "")
                if name:
                    return name
        # Default: lowercase class name + 's'
        return jc.name.lower() + "s"

    def _extract_columns(self, jc: JavaClass) -> list[dict]:
        """Extract column definitions from entity fields."""
        columns = []
        for field_info in jc.fields_with_annotations:
            f_name = field_info["name"]
            f_type = field_info["type"]
            anns = field_info["annotations"]

            # Skip relationship fields (List<>, Set<>, other Entity types)
            if self._is_relationship_field(f_type, anns):
                continue

            col = self._build_column(f_name, f_type, anns)
            if col:
                columns.append(col)
        return columns

    def _is_relationship_field(self, field_type: str, annotations: list[str]) -> bool:
        """Check if a field is a relationship (OneToMany, ManyToOne, etc.)."""
        rel_annotations = ["@OneToMany", "@ManyToMany", "@OneToOne"]
        for ann in annotations:
            if any(ra in ann for ra in rel_annotations):
                return True
        # List<X>, Set<X> are likely collection relationships
        if field_type.startswith("List<") or field_type.startswith("Set<"):
            return True
        return False

    def _build_column(self, field_name: str, field_type: str, annotations: list[str]) -> dict:
        """Build a column definition from field info + annotations."""
        # Column name
        col_name = self._to_snake_case(field_name)
        for ann in annotations:
            if "@Column" in ann or "@JoinColumn" in ann:
                parsed = JavaParser.parse_annotation_attributes(ann)
                name_val = parsed["attributes"].get("name", "")
                if name_val:
                    col_name = name_val

        # DB type
        db_type = self._resolve_db_type(field_type, annotations)

        # Constraints
        constraints = self._extract_constraints(annotations, field_type)

        # Sample value
        sample = self._generate_sample_value(field_name, field_type, annotations)

        return {
            "name": col_name,
            "type": db_type,
            "java_type": field_type,
            "constraints": constraints,
            "sample_value": sample,
        }

    def _resolve_db_type(self, java_type: str, annotations: list[str]) -> str:
        """Map Java type to DB column type."""
        base_type = self.type_map.get(java_type, "VARCHAR(255)")

        # Check @Column for length/precision
        for ann in annotations:
            if "@Column" in ann:
                parsed = JavaParser.parse_annotation_attributes(ann)
                attrs = parsed["attributes"]
                length_val = attrs.get("length", "")
                precision_val = attrs.get("precision", "")
                scale_val = attrs.get("scale", "")

                if base_type in ("VARCHAR", "VARCHAR2") and length_val:
                    base_type = f"{base_type}({length_val})"
                elif precision_val and scale_val:
                    if self.db_type == "oracle":
                        base_type = f"NUMBER({precision_val},{scale_val})"
                    else:
                        base_type = f"DECIMAL({precision_val},{scale_val})"
                elif precision_val:
                    if self.db_type == "oracle":
                        base_type = f"NUMBER({precision_val})"
                    else:
                        base_type = f"DECIMAL({precision_val})"

            # @Size(max=N) for VARCHAR
            if "@Size" in ann:
                parsed = JavaParser.parse_annotation_attributes(ann)
                max_val = parsed["attributes"].get("max", "")
                if max_val and base_type in ("VARCHAR", "VARCHAR2"):
                    base_type = f"{base_type}({max_val})"

        # Default VARCHAR without length
        if base_type in ("VARCHAR", "VARCHAR2"):
            base_type = f"{base_type}(255)"

        return base_type

    def _extract_constraints(self, annotations: list[str], field_type: str) -> list[str]:
        """Extract column constraints from annotations."""
        constraints = []

        for ann in annotations:
            parsed = JavaParser.parse_annotation_attributes(ann)
            ann_name = parsed["annotation"]
            attrs = parsed["attributes"]

            if ann_name == "Id":
                constraints.append("PRIMARY KEY")
            if ann_name == "GeneratedValue":
                strategy = attrs.get("strategy", "AUTO").replace("GenerationType.", "")
                if self.db_type == "mysql":
                    constraints.append(ID_STRATEGY_MAP.get(strategy, "AUTO_INCREMENT"))
                elif self.db_type == "postgresql":
                    pg_val = ID_STRATEGY_MAP_PG.get(strategy, "SERIAL")
                    constraints.append(pg_val)
                elif self.db_type == "oracle":
                    ora_val = ID_STRATEGY_MAP_ORACLE.get(strategy, "SEQUENCE")
                    constraints.append(ora_val)
                else:
                    constraints.append(ID_STRATEGY_MAP.get(strategy, "AUTO_INCREMENT"))

            if ann_name == "Column":
                if attrs.get("nullable", "").replace(" ", "") == "false":
                    constraints.append("NOT NULL")
                if attrs.get("unique", "").replace(" ", "") == "true":
                    constraints.append("UNIQUE")

            if ann_name in ("NotNull", "NotEmpty", "NotBlank"):
                if "NOT NULL" not in constraints:
                    constraints.append("NOT NULL")

            if ann_name == "JoinColumn":
                constraints.append("FOREIGN KEY")
                if attrs.get("nullable", "").replace(" ", "") == "false":
                    if "NOT NULL" not in constraints:
                        constraints.append("NOT NULL")

        return constraints

    def _generate_sample_value(self, field_name: str, field_type: str, annotations: list[str]) -> str:
        """Generate a contextual sample value."""
        # Skip auto-generated IDs
        has_id = any("@Id" in a for a in annotations)
        has_gen = any("@GeneratedValue" in a for a in annotations)
        if has_id and has_gen:
            return "AUTO"

        # Context-aware values
        name_lower = field_name.lower()
        if "email" in name_lower:
            return "'test@example.com'"
        if "phone" in name_lower:
            return "'010-1234-5678'"
        if "name" in name_lower or "username" in name_lower:
            return "'testUser'"
        if "status" in name_lower:
            return "'ACTIVE'"
        if "age" in name_lower:
            return "25"
        if "price" in name_lower or "amount" in name_lower or "total" in name_lower:
            return "10000.00"
        if "quantity" in name_lower or "count" in name_lower:
            return "1"
        if "number" in name_lower or "no" == name_lower:
            return "'ORD-20250101-001'"

        return SAMPLE_VALUES.get(field_type, "'testValue'")

    def _to_snake_case(self, name: str) -> str:
        """Convert camelCase to snake_case."""
        s1 = re.sub('(.)([A-Z][a-z]+)', r'\1_\2', name)
        return re.sub('([a-z0-9])([A-Z])', r'\1_\2', s1).lower()

    def _extract_relationships(self, jc: JavaClass) -> list[dict]:
        """Extract relationship mappings."""
        rels = []
        for field_info in jc.fields_with_annotations:
            anns = field_info["annotations"]
            parsed_anns = field_info.get("parsed_annotations", [])
            f_name = field_info["name"]
            f_type = field_info["type"]

            for pa in parsed_anns:
                rel_type = None
                ann_name = pa["annotation"]
                if ann_name == "OneToMany":
                    rel_type = "OneToMany"
                elif ann_name == "ManyToOne":
                    rel_type = "ManyToOne"
                elif ann_name == "OneToOne":
                    rel_type = "OneToOne"
                elif ann_name == "ManyToMany":
                    rel_type = "ManyToMany"

                if rel_type:
                    # Extract target entity from generic type
                    target = re.sub(r'<.*>', '', f_type)  # Strip generics for base type
                    generic_match = re.search(r'<(\w+)>', f_type)
                    if generic_match:
                        target = generic_match.group(1)

                    rel = {"type": rel_type, "target_entity": target, "field": f_name}

                    # Extract mappedBy from parsed attributes
                    mapped_by = pa["attributes"].get("mappedBy", "")
                    if mapped_by:
                        rel["mapped_by"] = mapped_by

                    # Extract JoinColumn from other annotations
                    for pa2 in parsed_anns:
                        if pa2["annotation"] == "JoinColumn":
                            jc_name = pa2["attributes"].get("name", "")
                            if jc_name:
                                rel["join_column"] = jc_name

                    rels.append(rel)
                    break  # one relationship per field

        return rels


# ─────────────────────────────────────────────
# MyBatis Mapper Analyzer
# ─────────────────────────────────────────────

class MyBatisAnalyzer:
    """Analyzes MyBatis XML mapper files to extract queries and required test data."""

    def analyze(self, mapper_file: Path) -> Optional[dict]:
        """Parse a MyBatis XML mapper and extract query information."""
        try:
            tree = ET.parse(mapper_file)
            root = tree.getroot()
        except ET.ParseError as e:
            return {"error": f"Failed to parse XML: {e}"}

        namespace = root.attrib.get("namespace", "")

        result_maps = self._extract_result_maps(root)
        queries = self._extract_queries(root)
        sql_fragments = self._extract_sql_fragments(root)

        # Infer table names from queries
        tables = set()
        for q in queries:
            tables.update(self._extract_table_names_from_sql(q.get("sql_body", "")))

        return {
            "source_file": str(mapper_file),
            "namespace": namespace,
            "result_maps": result_maps,
            "queries": queries,
            "sql_fragments": sql_fragments,
            "referenced_tables": sorted(tables),
        }

    def _extract_result_maps(self, root) -> list[dict]:
        """Extract <resultMap> definitions."""
        maps = []
        for rm in root.findall("resultMap"):
            rm_info = {
                "id": rm.attrib.get("id", ""),
                "type": rm.attrib.get("type", ""),
                "columns": [],
            }
            # <id> and <result> elements
            for elem in rm:
                if elem.tag in ("id", "result"):
                    col_info = {
                        "column": elem.attrib.get("column", ""),
                        "property": elem.attrib.get("property", ""),
                        "jdbc_type": elem.attrib.get("jdbcType", ""),
                        "is_id": elem.tag == "id",
                    }
                    rm_info["columns"].append(col_info)
            maps.append(rm_info)
        return maps

    def _extract_queries(self, root) -> list[dict]:
        """Extract all query statements (select, insert, update, delete)."""
        queries = []
        for tag in ("select", "insert", "update", "delete"):
            for elem in root.findall(tag):
                sql_body = self._get_full_text(elem)
                params = self._extract_params(sql_body)
                q_info = {
                    "id": elem.attrib.get("id", ""),
                    "type": tag.upper(),
                    "parameter_type": elem.attrib.get("parameterType", ""),
                    "result_map": elem.attrib.get("resultMap", ""),
                    "result_type": elem.attrib.get("resultType", ""),
                    "sql_body": sql_body.strip(),
                    "required_params": params,
                }
                # INSERT-specific: useGeneratedKeys
                if tag == "insert":
                    q_info["use_generated_keys"] = elem.attrib.get("useGeneratedKeys", "false")
                    q_info["key_property"] = elem.attrib.get("keyProperty", "")

                queries.append(q_info)
        return queries

    def _extract_sql_fragments(self, root) -> list[dict]:
        """Extract <sql> fragment definitions."""
        fragments = []
        for sql in root.findall("sql"):
            fragments.append({
                "id": sql.attrib.get("id", ""),
                "content": self._get_full_text(sql).strip(),
            })
        return fragments

    def _get_full_text(self, elem) -> str:
        """Get full text content of an element including nested elements."""
        parts = []
        if elem.text:
            parts.append(elem.text)
        for child in elem:
            # Dynamic SQL tags (<if>, <where>, <foreach>, etc.)
            if child.tag in ("if", "when", "otherwise"):
                test_attr = child.attrib.get("test", "")
                parts.append(f"/* {child.tag}: {test_attr} */ ")
                if child.text:
                    parts.append(child.text)
            elif child.tag == "include":
                refid = child.attrib.get("refid", "")
                parts.append(f"/* include: {refid} */")
            elif child.tag in ("where", "set", "trim"):
                parts.append(self._get_full_text(child))
            else:
                if child.text:
                    parts.append(child.text)
            if child.tail:
                parts.append(child.tail)
        return " ".join(parts)

    def _extract_params(self, sql_body: str) -> list[str]:
        """Extract #{param} and ${param} from SQL."""
        params = re.findall(r'[#$]\{(\w+)\}', sql_body)
        return sorted(set(params))

    def _extract_table_names_from_sql(self, sql: str) -> list[str]:
        """Heuristic: extract table names from SQL statements."""
        tables = []
        # FROM table_name / JOIN table_name
        patterns = [
            r'\bFROM\s+(\w+)',
            r'\bJOIN\s+(\w+)',
            r'\bINTO\s+(\w+)',
            r'\bUPDATE\s+(\w+)',
            r'\bDELETE\s+FROM\s+(\w+)',
        ]
        for pat in patterns:
            matches = re.findall(pat, sql, re.IGNORECASE)
            tables.extend(matches)
        return [t for t in tables if t.lower() not in ("set", "values", "where", "select")]


# ─────────────────────────────────────────────
# Repository Analyzer (JPA)
# ─────────────────────────────────────────────

class RepositoryAnalyzer:
    """Analyzes JPA Repository interfaces to extract query methods."""

    def __init__(self, parser: JavaParser):
        self.parser = parser

    def analyze(self, repo_file: Path) -> Optional[dict]:
        """Parse a JPA Repository file."""
        jc = self.parser.parse_file(repo_file)
        if not jc:
            return None

        # Check if it's a repository
        is_repo = jc.is_interface and any(
            "Repository" in imp or "Mapper" in imp
            for imp in jc.implements + [jc.extends or ""]
        )

        if not is_repo:
            # Also check annotations
            is_repo = any("@Repository" in ann or "@Mapper" in ann for ann in jc.annotations)

        entity_type = self._extract_entity_type(jc)
        query_methods = self._extract_query_methods(jc)

        return {
            "source_file": str(repo_file),
            "repository_class": jc.name,
            "entity_type": entity_type,
            "is_interface": jc.is_interface,
            "query_methods": query_methods,
        }

    def _extract_entity_type(self, jc: JavaClass) -> str:
        """Extract entity type from JpaRepository<EntityType, IdType>."""
        extends = jc.extends or ""
        generic_match = re.search(r'<(\w+)', extends)
        if generic_match:
            return generic_match.group(1)

        # Check implements
        for impl in jc.implements:
            generic_match = re.search(r'<(\w+)', impl)
            if generic_match:
                return generic_match.group(1)

        # Fallback: search source code for extends SomeRepository<Entity, Id>
        if jc.source_code:
            src_match = re.search(
                r'extends\s+\w+(?:Repository|Mapper)\s*<\s*(\w+)',
                jc.source_code
            )
            if src_match:
                return src_match.group(1)

        return ""

    def _extract_query_methods(self, jc: JavaClass) -> list[dict]:
        """Extract query methods from repository."""
        methods = []
        for m in jc.methods:
            method_info = {
                "name": m.name,
                "return_type": m.return_type,
                "parameters": [
                    {"name": p["name"], "type": p["type"]}
                    for p in m.parameters_with_annotations
                ],
            }

            # Check for @Query annotation
            for ann in m.annotations:
                if "@Query" in ann:
                    query_match = re.search(r'value\s*=\s*"([^"]+)"', ann)
                    if not query_match:
                        query_match = re.search(r'"([^"]+)"', ann)
                    if query_match:
                        method_info["query"] = query_match.group(1)
                    if "nativeQuery" in ann:
                        method_info["native_query"] = True

            # Infer required data from Spring Data method name
            if m.name.startswith("find") or m.name.startswith("get"):
                method_info["inferred_fields"] = self._parse_finder_method(m.name)
            elif m.name.startswith("exists"):
                method_info["inferred_fields"] = self._parse_finder_method(m.name.replace("existsBy", "findBy"))
            elif m.name.startswith("count"):
                method_info["inferred_fields"] = self._parse_finder_method(m.name.replace("countBy", "findBy"))

            methods.append(method_info)
        return methods

    def _parse_finder_method(self, method_name: str) -> list[str]:
        """Parse Spring Data finder method name to infer required fields.
        e.g., findByUsernameAndStatus -> ['username', 'status']
        """
        # Remove prefix
        name = method_name
        for prefix in ("findBy", "getBy", "readBy", "queryBy", "searchBy",
                        "findAllBy", "existsBy", "countBy"):
            if name.startswith(prefix):
                name = name[len(prefix):]
                break

        if not name:
            return []

        # Split by And/Or/Between/etc
        # Convert camelCase to field names
        parts = re.split(r'(?:And|Or)', name)
        fields = []
        for part in parts:
            # Remove comparison keywords
            for kw in ("Between", "LessThan", "GreaterThan", "Like",
                        "NotNull", "IsNull", "In", "NotIn",
                        "OrderBy", "Asc", "Desc", "Not",
                        "Before", "After", "StartingWith", "EndingWith",
                        "Containing", "True", "False"):
                part = part.replace(kw, "")
            if part:
                # camelCase first char lowercase
                field = part[0].lower() + part[1:] if part else ""
                if field:
                    fields.append(field)
        return fields


# ─────────────────────────────────────────────
# Dependency Tracer
# ─────────────────────────────────────────────

class DependencyTracer:
    """Traces dependencies from Service -> Repository -> Entity."""

    def __init__(self, parser: JavaParser, src_root: Path):
        self.parser = parser
        self.src_root = src_root

    def trace_from_service(self, service_file: Path) -> dict:
        """Find repositories and entities used by this service."""
        jc = self.parser.parse_file(service_file)
        if not jc:
            return {"repositories": [], "entities": []}

        repos = []
        entities = []

        for field_name, field_type in jc.autowired_fields:
            # Resolve field type to a file
            resolved = self._resolve_file(field_type, jc)
            if resolved and resolved.exists():
                if "Repository" in field_type or "Mapper" in field_type:
                    repos.append({
                        "field_name": field_name,
                        "type": field_type,
                        "file": str(resolved),
                    })
                elif "Service" not in field_type:
                    entities.append({
                        "field_name": field_name,
                        "type": field_type,
                        "file": str(resolved),
                    })

        # Also check all fields (not just @Autowired) 
        for field_name, field_type in jc.fields:
            if (field_name, field_type) in jc.autowired_fields:
                continue  # already processed
            resolved = self._resolve_file(field_type, jc)
            if resolved and resolved.exists():
                if "Repository" in field_type or "Mapper" in field_type:
                    repos.append({
                        "field_name": field_name,
                        "type": field_type,
                        "file": str(resolved),
                    })

        return {"repositories": repos, "entities": entities}

    def _resolve_file(self, type_name: str, context_class: JavaClass) -> Optional[Path]:
        """Resolve a type name to a file path."""
        # Check imports
        for imp in context_class.imports:
            if imp.endswith(f".{type_name}"):
                fqn = imp
                path = self.src_root / (fqn.replace(".", "/") + ".java")
                if path.exists():
                    return path

        # Try same package
        if context_class.package:
            fqn = f"{context_class.package}.{type_name}"
            path = self.src_root / (fqn.replace(".", "/") + ".java")
            if path.exists():
                return path

        return None


# ─────────────────────────────────────────────
# Fixture Generator
# ─────────────────────────────────────────────

class FixtureGenerator:
    """Generates test fixture output in various formats."""

    def __init__(self, db_type: str = "mysql"):
        self.db_type = db_type

    def generate_sql(self, table_info: dict) -> str:
        """Generate SQL INSERT statement from table info."""
        table_name = table_info["table_name"]
        columns = table_info.get("columns", [])

        insert_cols = []
        insert_vals = []
        for col in columns:
            # Skip auto-generated columns
            if col.get("sample_value") == "AUTO":
                continue
            insert_cols.append(col["name"])
            insert_vals.append(str(col.get("sample_value", "''")))

        if not insert_cols:
            return f"-- No insertable columns found for {table_name}"

        return (
            f"INSERT INTO {table_name} ({', '.join(insert_cols)})\n"
            f"VALUES ({', '.join(insert_vals)});"
        )

    def generate_spock_where(self, table_info: dict) -> str:
        """Generate Spock where: block format."""
        columns = table_info.get("columns", [])

        # Filter out auto-generated columns
        data_cols = [c for c in columns if c.get("sample_value") != "AUTO"]
        if not data_cols:
            return "// No data columns found"

        header = " | ".join(c["name"] for c in data_cols)
        values = " | ".join(str(c.get("sample_value", "''")) for c in data_cols)

        return f"{header}\n{values}"

    def generate_json_data(self, table_info: dict) -> dict:
        """Generate JSON sample data."""
        result = {}
        for col in table_info.get("columns", []):
            if col.get("sample_value") == "AUTO":
                continue
            val = col.get("sample_value", "")
            # Strip quotes from string values
            if isinstance(val, str) and val.startswith("'") and val.endswith("'"):
                val = val[1:-1]
            result[col["name"]] = val
        return result


# ─────────────────────────────────────────────
# Main Orchestrator
# ─────────────────────────────────────────────

class DBFixtureExtractor:
    """Main orchestrator combining all analyzers."""

    def __init__(self, db_type: str = "mysql", output_format: str = "json"):
        self.parser = JavaParser()
        self.entity_analyzer = EntityAnalyzer(self.parser, db_type)
        self.mybatis_analyzer = MyBatisAnalyzer()
        self.repo_analyzer = RepositoryAnalyzer(self.parser)
        self.fixture_gen = FixtureGenerator(db_type)
        self.db_type = db_type
        self.output_format = output_format

    def extract_from_entity(self, entity_file: Path) -> dict:
        """Extract fixture info from a JPA entity file."""
        table = self.entity_analyzer.analyze(entity_file)
        if not table:
            return {"error": f"Not a JPA entity: {entity_file}"}

        result = {"tables": [table]}
        result["sample_data"] = self._generate_samples(table)
        return result

    def extract_from_mapper(self, mapper_file: Path) -> dict:
        """Extract fixture info from a MyBatis XML mapper."""
        mapper_info = self.mybatis_analyzer.analyze(mapper_file)
        if not mapper_info:
            return {"error": f"Failed to parse mapper: {mapper_file}"}

        # Build queries_requiring_data from INSERT/SELECT queries
        queries_data = []
        for q in mapper_info.get("queries", []):
            if q.get("required_params"):
                queries_data.append({
                    "source": str(mapper_file.name),
                    "id": q["id"],
                    "type": q["type"],
                    "required_params": q["required_params"],
                })

        result = {
            "mapper": mapper_info,
            "queries_requiring_data": queries_data,
        }

        # Generate sample INSERT from resultMap columns
        if mapper_info.get("result_maps"):
            rm = mapper_info["result_maps"][0]
            pseudo_table = {
                "table_name": mapper_info["referenced_tables"][0] if mapper_info["referenced_tables"] else "unknown",
                "columns": [
                    {
                        "name": col["column"],
                        "type": col.get("jdbc_type", "VARCHAR"),
                        "sample_value": "'testValue'" if not col.get("is_id") else "AUTO",
                    }
                    for col in rm["columns"]
                ],
            }
            result["sample_data"] = self._generate_samples(pseudo_table)

        return result

    def extract_from_service(self, service_file: Path, method_name: str) -> dict:
        """Trace from service to find required DB fixtures."""
        # Determine src_root
        src_root = self._find_src_root(service_file)
        tracer = DependencyTracer(self.parser, src_root)
        deps = tracer.trace_from_service(service_file)

        result = {
            "service": str(service_file),
            "method": method_name,
            "tables": [],
            "repositories": [],
            "queries_requiring_data": [],
            "sample_data": {},
        }

        # Analyze repositories
        for repo_info in deps["repositories"]:
            repo_path = Path(repo_info["file"])
            repo_analysis = self.repo_analyzer.analyze(repo_path)
            if repo_analysis:
                result["repositories"].append(repo_analysis)

                # Try resolving the entity from repository
                entity_type = repo_analysis.get("entity_type", "")
                if entity_type:
                    entity_file = self._find_entity_file(entity_type, service_file, src_root)
                    if entity_file:
                        table = self.entity_analyzer.analyze(entity_file)
                        if table:
                            result["tables"].append(table)
                            result["sample_data"][table["table_name"]] = self._generate_samples(table)

        return result

    def _generate_samples(self, table: dict) -> dict:
        """Generate sample data in requested format."""
        samples = {}
        if self.output_format in ("json", "all"):
            samples["json"] = self.fixture_gen.generate_json_data(table)
        if self.output_format in ("sql", "all", "json"):
            samples["sql"] = self.fixture_gen.generate_sql(table)
        if self.output_format in ("spock", "all", "json"):
            samples["spock_where"] = self.fixture_gen.generate_spock_where(table)
        return samples

    def _find_src_root(self, file_path: Path) -> Path:
        """Detect src/main/java root."""
        for parent in file_path.parents:
            if parent.name == "java" and parent.parent.name == "main":
                return parent
        return file_path.parent

    def _find_entity_file(self, entity_type: str, context_file: Path, src_root: Path) -> Optional[Path]:
        """Find entity file by type name."""
        # Parse context to get imports
        ctx = self.parser.parse_file(context_file)
        if not ctx:
            return None

        # Check repo interface imports for entity
        for repo_info in [r for r in [self.repo_analyzer.analyze(context_file)] if r]:
            pass

        # Search for entity file in src_root
        for f in src_root.rglob(f"{entity_type}.java"):
            return f

        return None


# ─────────────────────────────────────────────
# CLI Entry Point
# ─────────────────────────────────────────────

if __name__ == "__main__":
    p = argparse.ArgumentParser(
        description="Extract database test fixture information from Java entities, "
                    "JPA repositories, and MyBatis mappers."
    )
    g = p.add_mutually_exclusive_group(required=True)
    g.add_argument("--entity", help="Path to JPA Entity Java file")
    g.add_argument("--mapper", help="Path to MyBatis Mapper XML file")
    g.add_argument("--file", help="Path to Service/Controller (auto traces deps)")

    p.add_argument("--method", help="Method name (required with --file)")
    p.add_argument("--format", default="json",
                   choices=["json", "sql", "spock"],
                   help="Output format (default: json)")
    p.add_argument("--db", default="mysql",
                   choices=["mysql", "postgresql", "oracle", "altibase"],
                   help="Target database (default: mysql)")

    args = p.parse_args()

    extractor = DBFixtureExtractor(db_type=args.db, output_format=args.format)

    if args.entity:
        result = extractor.extract_from_entity(Path(args.entity))
    elif args.mapper:
        result = extractor.extract_from_mapper(Path(args.mapper))
    elif args.file:
        if not args.method:
            p.error("--method is required when using --file")
        result = extractor.extract_from_service(Path(args.file), args.method)
    else:
        p.error("One of --entity, --mapper, or --file is required")

    print(json.dumps(result, indent=2, ensure_ascii=False))
