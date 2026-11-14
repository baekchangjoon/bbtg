"""Mock type analysis for universal dependency detection.

Implements ASTER-style mock detection by analyzing:
1. Constructor parameters (primary injection mechanism)
2. Field types (both @Autowired and non-annotated)
3. Method call targets (external service calls)

Supports both Spring and non-Spring projects.
"""
from __future__ import annotations


import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

try:
    import tree_sitter_java as tsjava
    from tree_sitter import Language, Parser
    TREE_SITTER_AVAILABLE = True
except ImportError:
    TREE_SITTER_AVAILABLE = False

from .source_parser import JavaClass
from .log_util import debug, warning

# TYPE_CHECKING imports to avoid circular dependencies
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from .entity_graph import ERGraph


_SOURCE_INDEX_CACHE: dict = {}
_SOURCE_INDEX_LOCK = threading.Lock()


def _source_index(src_root: Path) -> dict:
    """소스 트리를 1회만 훑어 {단순클래스명: [FQN, ...]} 인덱스를 만든다 (D9).

    타입마다 rglob을 돌리면 큰 저장소에서 O(타입 수 × 파일 수)가 된다.
    """
    key = str(src_root)
    with _SOURCE_INDEX_LOCK:
        cached = _SOURCE_INDEX_CACHE.get(key)
    if cached is not None:
        return cached

    index: dict = {}
    if src_root.exists():
        for f in src_root.rglob("*.java"):
            try:
                rel = f.relative_to(src_root).with_suffix("")
            except ValueError:
                continue
            index.setdefault(f.stem, []).append(
                str(rel).replace("/", ".").replace("\\", "."))
    with _SOURCE_INDEX_LOCK:
        _SOURCE_INDEX_CACHE[key] = index
    return index


def resolve_same_package_fqn(simple_name: str, package: str,
                             src_root: Optional[Path]) -> Optional[str]:
    """import 문이 없는 타입의 FQN을 **소스 디렉토리 기준**으로 해석한다 (D9).

    Java에서 import 없이 쓰는 타입은 (java.lang을 빼면) 같은 패키지의 타입이다.
    컨트롤러와 서비스가 한 패키지에 있으면 import가 없으므로, import만 보는 해석기는
    FQN을 못 만들고 의존성 트리가 통째로 비어 버린다.

    해석 순서:
      1. `{package}/{Name}.java`가 실제로 있으면 `{package}.{Name}`
      2. 같은 패키지에 `{Name}Impl.java`가 있으면 `{package}.{Name}`  (인터페이스+구현 분리)
      3. 소스 트리 전역에서 `{Name}.java`를 1건만 찾으면 그 경로의 FQN
      4. 그래도 못 찾으면 None (JDK 타입·모호한 이름에 가짜 FQN을 붙이지 않는다)

    Args:
        simple_name: 단순 타입명 (제네릭/배열 제거된 상태여야 한다)
        package: 이 타입을 참조하는 클래스의 패키지
        src_root: 소스 루트 (예: src/main/java)
    """
    if not simple_name or "." in simple_name:
        return simple_name or None

    package = (package or "").strip()
    if src_root is None:
        return None
    src_root = Path(src_root)

    if package:
        pkg_dir = src_root / package.replace(".", "/")
        if (pkg_dir / f"{simple_name}.java").exists() \
                or (pkg_dir / f"{simple_name}Impl.java").exists():
            return f"{package}.{simple_name}"

    matches = _source_index(src_root).get(simple_name, [])
    if len(matches) == 1:
        return matches[0]

    return None


@dataclass
class MockableType:
    """Represents a type that should be mocked in tests."""
    name: str                       # e.g., "UserRepository"
    source: str                     # "constructor" | "field" | "parameter" | "call_target"
    field_name: Optional[str]       # Field name if field-based
    is_interface: bool              # True if interface (prefer mocking)
    fqn: Optional[str]              # Fully qualified name if resolvable


@dataclass
class StaticCallSite:
    """Static method call that needs mockStatic()."""
    class_name: str          # e.g., "StringUtil"
    method_name: str         # e.g., "calculatePartitionId"
    fqn: Optional[str]       # Fully qualified name from imports
    source_method: str       # Which focal method contains this call


@dataclass
class ConstructorCallSite:
    """Constructor call that may need mockConstruction()."""
    class_name: str          # e.g., "ExternalService"
    is_mockable: bool        # True if not a VO/DTO/primitive wrapper
    fqn: Optional[str]       # Fully qualified name
    source_method: str       # Which focal method contains this call


class MockTypeAnalyzer:
    """
    Analyzes Java classes to identify all types requiring mocking.

    Thread-safe with caching for parallel CUT processing.
    Follows DependencySignatureResolver pattern from dependency.py:273-305.
    """

    # Non-mockable types (primitives, common Java types, collections)
    NON_MOCKABLE_PATTERNS = {
        r'^(byte|short|int|long|float|double|boolean|char)$',
        r'^(Byte|Short|Integer|Long|Float|Double|Boolean|Character)$',
        r'^String$',
        r'^(List|Set|Map|Collection|ArrayList|HashSet|HashMap)$',
        r'^(Optional|Stream)$',
        r'^void$',
        r'^Object$',
    }

    def __init__(self, src_root: Path, layout=None):
        """
        Initialize analyzer.

        Args:
            src_root: Root directory for source code lookup
            layout: source_layout.Layout (4d §5.6) — src_root 가 None 일 때만 첫 대상 모듈의 첫 소스 루트를 쓴다. None 이면 지금 동작.
        """
        if src_root is None and layout is not None and layout.targets():
            module = layout.targets()[0]
            src_root = module.root(layout.root) / module.source_roots[0] if module.source_roots else None
        self.src_root = src_root
        self._cache: dict[str, list[MockableType]] = {}
        self._kind_cache: dict[str, Optional[str]] = {}
        self._lock = threading.Lock()

        if TREE_SITTER_AVAILABLE:
            java_language = Language(tsjava.language())
            self._parser = Parser(java_language)
        else:
            self._parser = None
            warning("tree-sitter-java not available, using regex fallback")

    def _get_node_text(self, node, source: str) -> str:
        """Get text content of a tree-sitter node using byte offsets.

        Tree-sitter returns byte offsets, so we must encode the source
        to bytes before slicing, then decode back to str.  Using
        source[start_byte:end_byte] (character indexing) breaks when
        the file contains multi-byte characters such as Korean.
        """
        source_bytes = source.encode('utf-8')
        return source_bytes[node.start_byte:node.end_byte].decode('utf-8')

    def analyze(
        self,
        java_class: JavaClass,
        entity_graph: Optional['ERGraph'] = None
    ) -> list[MockableType]:
        """
        Analyze a Java class to find all mockable types.

        HYBRID APPROACH:
        1. ALWAYS extract class-level mockables (constructor, fields, call targets)
        2. OPTIONALLY enrich with ERGraph insights (focal method context)

        The hybrid approach recognizes that:
        - Class-level analysis captures constructor/field dependencies (OwnerRepository, VetRepository)
        - ERGraph captures method body entities (Owner, Vets, Visit)
        - These are COMPLEMENTARY, not overlapping

        Args:
            java_class: Parsed Java class
            entity_graph: Optional ER graph for focal method context enrichment

        Returns:
            List of MockableType instances (deduplicated by type name)
        """
        cache_key = f"{java_class.package}.{java_class.name}"

        with self._lock:
            if cache_key in self._cache:
                debug(f"MockTypeAnalyzer cache hit for {cache_key}")
                return self._cache[cache_key]

        debug(f"Analyzing mockable types for {cache_key} (hybrid={'with ERGraph' if entity_graph else 'class-level only'})")

        mockables = []

        # STEP 1: Class-level analysis (ALWAYS runs)
        # 1a. Extract constructor parameters
        constructor_params = self._extract_constructor_params(java_class)
        for param_type, param_name in constructor_params:
            if self._is_mockable(param_type, java_class):
                mockables.append(MockableType(
                    name=self._clean_type_name(param_type),
                    source="constructor",
                    field_name=param_name,
                    is_interface=self._is_interface_type(param_type, java_class),
                    fqn=self._resolve_fqn(param_type, java_class)
                ))

        # 1b. Extract field types (including @Autowired)
        field_types = self._extract_field_types(java_class)
        for field_name, field_type in field_types:
            if self._is_mockable(field_type, java_class):
                mockables.append(MockableType(
                    name=self._clean_type_name(field_type),
                    source="field",
                    field_name=field_name,
                    is_interface=self._is_interface_type(field_type, java_class),
                    fqn=self._resolve_fqn(field_type, java_class)
                ))

        # 1c. Extract method call targets
        call_targets = self._extract_call_targets(java_class)
        for field_name, field_type in call_targets:
            if self._is_mockable(field_type, java_class):
                mockables.append(MockableType(
                    name=self._clean_type_name(field_type),
                    source="call_target",
                    field_name=field_name,
                    is_interface=self._is_interface_type(field_type, java_class),
                    fqn=self._resolve_fqn(field_type, java_class)
                ))

        # STEP 2: ERGraph enrichment (OPTIONAL)
        if entity_graph:
            focal_mockables = self._extract_focal_context_from_entity_graph(
                entity_graph, java_class, mockables
            )
            mockables = self._merge_mockables(mockables, focal_mockables)

        # Deduplicate by (name, field_name) tuple
        seen = set()
        unique_mockables = []
        for m in mockables:
            key = (m.name, m.field_name)
            if key not in seen:
                seen.add(key)
                unique_mockables.append(m)

        with self._lock:
            self._cache[cache_key] = unique_mockables

        debug(f"Found {len(unique_mockables)} mockable types in {cache_key}")
        return unique_mockables

    def _extract_constructor_params(self, java_class: JavaClass) -> list[tuple[str, str]]:
        """
        Extract constructor parameters using tree-sitter or regex fallback.

        Returns:
            List of (param_type, param_name) tuples
        """
        if self._parser and TREE_SITTER_AVAILABLE:
            return self._extract_constructor_params_ts(java_class)
        else:
            return self._extract_constructor_params_regex(java_class)

    def _extract_constructor_params_ts(self, java_class: JavaClass) -> list[tuple[str, str]]:
        """Extract constructor parameters using tree-sitter."""
        tree = self._parser.parse(bytes(java_class.source_code, "utf8"))
        root = tree.root_node

        params = []

        # Find constructor_declaration nodes
        def visit(node):
            if node.type == "constructor_declaration":
                # Verify constructor name matches class name
                for child in node.children:
                    if child.type == "identifier":
                        ctor_name = self._get_node_text(child, java_class.source_code)
                        if ctor_name == java_class.name:
                            # Extract formal_parameters
                            for sibling in node.children:
                                if sibling.type == "formal_parameters":
                                    params.extend(self._extract_formal_params(sibling, java_class.source_code))
                            break

            for child in node.children:
                visit(child)

        visit(root)
        return params

    def _extract_formal_params(self, formal_params_node, source: str) -> list[tuple[str, str]]:
        """Extract parameter types and names from formal_parameters node."""
        params = []

        for child in formal_params_node.children:
            if child.type == "formal_parameter":
                param_type = None
                param_name = None

                for param_child in child.children:
                    if param_child.type in ("type_identifier", "generic_type", "integral_type", "boolean_type"):
                        param_type = self._get_node_text(param_child, source)
                    elif param_child.type == "identifier":
                        param_name = self._get_node_text(param_child, source)

                if param_type and param_name:
                    params.append((param_type, param_name))

        return params

    def _extract_constructor_params_regex(self, java_class: JavaClass) -> list[tuple[str, str]]:
        """Extract constructor parameters using regex fallback."""
        source = java_class.source_code

        # Pattern: public ClassName(Type param1, Type param2)
        # Supports generics: public ClassName(List<String> items, Map<K,V> map)
        pattern = re.compile(
            rf"(?:public|private|protected)?\s+"
            rf"{re.escape(java_class.name)}\s*\("
            r"([^)]*)"  # Constructor parameters
            r"\)",
            re.MULTILINE | re.DOTALL
        )

        params = []
        for match in pattern.finditer(source):
            param_str = match.group(1).strip()
            if param_str:
                # Split by comma, handle generics
                param_parts = self._split_parameters(param_str)
                for part in param_parts:
                    # Extract "Type name" pattern
                    type_name_match = re.match(r"^\s*([\w<>,\s]+?)\s+(\w+)\s*$", part)
                    if type_name_match:
                        param_type = type_name_match.group(1).strip()
                        param_name = type_name_match.group(2).strip()
                        params.append((param_type, param_name))

        return params

    def _split_parameters(self, param_str: str) -> list[str]:
        """Split parameter string by commas, respecting generic brackets."""
        parts = []
        current = []
        bracket_depth = 0

        for char in param_str:
            if char == '<':
                bracket_depth += 1
                current.append(char)
            elif char == '>':
                bracket_depth -= 1
                current.append(char)
            elif char == ',' and bracket_depth == 0:
                parts.append(''.join(current))
                current = []
            else:
                current.append(char)

        if current:
            parts.append(''.join(current))

        return [p.strip() for p in parts if p.strip()]

    def _extract_field_types(self, java_class: JavaClass) -> list[tuple[str, str]]:
        """
        Extract all field types (including @Autowired fields from JavaClass).

        Returns:
            List of (field_name, field_type) tuples
        """
        fields = []

        # Add @Autowired fields from JavaClass
        for field_name, field_type in java_class.autowired_fields:
            fields.append((field_name, field_type))

        # Extract additional non-autowired fields using tree-sitter or regex
        if self._parser and TREE_SITTER_AVAILABLE:
            additional_fields = self._extract_fields_ts(java_class)
        else:
            additional_fields = self._extract_fields_regex(java_class)

        # Merge, avoiding duplicates
        existing_names = {name for name, _ in fields}
        for field_name, field_type in additional_fields:
            if field_name not in existing_names:
                fields.append((field_name, field_type))

        return fields

    def _extract_fields_ts(self, java_class: JavaClass) -> list[tuple[str, str]]:
        """Extract non-autowired, non-static-final fields using tree-sitter."""
        tree = self._parser.parse(bytes(java_class.source_code, "utf8"))
        root = tree.root_node

        fields = []

        def visit(node):
            if node.type == "field_declaration":
                field_type = None
                field_name = None
                has_static = False
                has_final = False

                for child in node.children:
                    if child.type == "modifiers":
                        mod_text = self._get_node_text(child, java_class.source_code)
                        has_static = "static" in mod_text
                        has_final = "final" in mod_text
                    elif child.type in ("type_identifier", "generic_type"):
                        field_type = self._get_node_text(child, java_class.source_code)
                    elif child.type == "variable_declarator":
                        for vc in child.children:
                            if vc.type == "identifier":
                                field_name = self._get_node_text(vc, java_class.source_code)

                # Skip static final fields — @InjectMocks cannot inject into them
                if has_static and has_final:
                    pass
                elif field_type and field_name:
                    fields.append((field_name, field_type))

            for child in node.children:
                visit(child)

        visit(root)
        return fields

    def _extract_fields_regex(self, java_class: JavaClass) -> list[tuple[str, str]]:
        """Extract non-autowired, non-static-final fields using regex."""
        source = java_class.source_code

        # Pattern: private/protected/public [static] [final] Type fieldName;
        pattern = re.compile(
            r"(?:private|protected|public)\s+"
            r"((?:static\s+)?(?:final\s+)?)"  # capture modifiers
            r"([\w<>,\s]+?)\s+"  # Type (including generics)
            r"(\w+)\s*(?:=|;)",
            re.MULTILINE
        )

        fields = []
        for match in pattern.finditer(source):
            modifiers = match.group(1).strip()
            field_type = match.group(2).strip().replace("\n", "").replace("  ", " ")
            field_name = match.group(3).strip()
            # Skip static final fields — @InjectMocks cannot inject into them
            if "static" in modifiers and "final" in modifiers:
                continue
            fields.append((field_name, field_type))

        return fields

    def _extract_call_targets(self, java_class: JavaClass) -> list[tuple[str, str]]:
        """
        Detect method call targets (fields that have methods called on them).

        Returns:
            List of (field_name, field_type) tuples for fields with method calls
        """
        # First get all known fields
        all_fields = dict(self._extract_field_types(java_class))

        if self._parser and TREE_SITTER_AVAILABLE:
            called_fields = self._extract_call_targets_ts(java_class, set(all_fields.keys()))
        else:
            called_fields = self._extract_call_targets_regex(java_class, set(all_fields.keys()))

        # Return (field_name, field_type) for called fields
        result = []
        for field_name in called_fields:
            if field_name in all_fields:
                result.append((field_name, all_fields[field_name]))

        return result

    def _extract_call_targets_ts(self, java_class: JavaClass, known_fields: set[str]) -> set[str]:
        """Extract method call targets using tree-sitter."""
        tree = self._parser.parse(bytes(java_class.source_code, "utf8"))
        root = tree.root_node

        call_targets = set()

        def visit(node):
            if node.type == "method_invocation":
                # Check object/receiver
                for child in node.children:
                    if child.type == "identifier":
                        receiver = self._get_node_text(child, java_class.source_code)
                        if receiver in known_fields:
                            call_targets.add(receiver)
                    elif child.type == "field_access":
                        # Handle this.field.method() or field.method()
                        for fc in child.children:
                            if fc.type == "identifier":
                                receiver = self._get_node_text(fc, java_class.source_code)
                                if receiver in known_fields:
                                    call_targets.add(receiver)

            for child in node.children:
                visit(child)

        visit(root)
        return call_targets

    def _extract_call_targets_regex(self, java_class: JavaClass, known_fields: set[str]) -> set[str]:
        """Extract method call targets using regex."""
        source = java_class.source_code

        call_targets = set()

        # Pattern: field.method() or this.field.method()
        for field_name in known_fields:
            pattern = rf"\b{re.escape(field_name)}\s*\.\s*\w+\s*\("
            if re.search(pattern, source):
                call_targets.add(field_name)

        return call_targets

    def _is_mockable(self, type_name: str, java_class: JavaClass = None) -> bool:
        """Check if a type should be mocked (not primitive/String/collection/enum)."""
        clean_name = self._clean_type_name(type_name)

        for pattern in self.NON_MOCKABLE_PATTERNS:
            if re.match(pattern, clean_name):
                return False

        # Check if it's an enum (can't be mocked)
        if java_class and self._is_enum_type(clean_name, java_class):
            return False

        return True

    def is_abstract_or_interface(self, type_name: str, java_class: JavaClass) -> bool:
        """Check if a type is abstract class or interface (cannot be instantiated)."""
        fqn = self._resolve_fqn(type_name, java_class)
        if not fqn:
            return False
        
        rel_path = fqn.replace('.', '/') + '.java'
        source_file = self.src_root / rel_path
        
        if source_file.exists():
            try:
                content = source_file.read_text()
                if re.search(rf'\babstract\s+class\s+{type_name}\b', content):
                    debug(f"Detected abstract class: {type_name}")
                    return True
                if re.search(rf'\binterface\s+{type_name}\b', content):
                    debug(f"Detected interface: {type_name}")
                    return True
            except Exception:
                pass
        
        return False

    def _is_enum_type(self, type_name: str, java_class: JavaClass) -> bool:
        """Check if a type is an enum by looking at its source file."""
        # Try to find the source file
        fqn = self._resolve_fqn(type_name, java_class)
        if not fqn:
            return False
        
        # Convert FQN to path
        rel_path = fqn.replace('.', '/') + '.java'
        source_file = self.src_root / rel_path
        
        if source_file.exists():
            try:
                content = source_file.read_text()
                # Check for enum declaration
                if re.search(rf'\benum\s+{type_name}\b', content):
                    debug(f"Detected enum type: {type_name}")
                    return True
            except Exception:
                pass
        
        return False

    def get_enum_values(self, type_name: str, java_class: JavaClass) -> list[str]:
        """Get enum values for a type if it's an enum."""
        fqn = self._resolve_fqn(type_name, java_class)
        if not fqn:
            return []
        
        rel_path = fqn.replace('.', '/') + '.java'
        source_file = self.src_root / rel_path
        
        if source_file.exists():
            try:
                content = source_file.read_text()
                # Match enum values: enum Name { VALUE1, VALUE2, VALUE3; or VALUE1("x"), VALUE2("y")
                match = re.search(rf'\benum\s+{type_name}\s*\{{([^}}]+)', content)
                if match:
                    body = match.group(1)
                    # Extract enum constants (before any semicolon or method)
                    # Split by semicolon first to get just the constants part
                    constants_part = body.split(';')[0]
                    # Match identifiers at start of each constant
                    values = re.findall(r'\b([A-Z][A-Z0-9_]*)\b(?:\s*\(|,|$)', constants_part)
                    return values
            except Exception:
                pass
        return []

    def _clean_type_name(self, type_name: str) -> str:
        """
        Clean type name by removing generics and whitespace.

        Examples:
            "List<String>" -> "List"
            "Map<K, V>" -> "Map"
            "UserRepository" -> "UserRepository"
        """
        # Remove generics
        clean = re.sub(r'<.*>', '', type_name)
        # Remove whitespace
        clean = clean.strip()
        return clean

    def _infer_return_type(self, source: str, field_name: str, method_name: str) -> str:
        """Infer return type from variable assignment context."""
        # Pattern 1: Type varName = field.method(
        pattern = rf'(\w+(?:<[^>]+>)?)\s+\w+\s*=\s*{re.escape(field_name)}\.{re.escape(method_name)}\s*\('
        match = re.search(pattern, source)
        if match:
            declared_type = match.group(1)
            # Filter out Java keywords that aren't types
            java_keywords = {
                'new', 'return', 'if', 'else', 'for', 'while', 'try', 'catch',
                'throw', 'switch', 'case', 'final', 'static', 'void',
                'public', 'private', 'protected',
            }
            if declared_type.lower() not in java_keywords:
                return declared_type
        # Pattern 2: if (field.method( -> boolean
        if_pattern = rf'if\s*\(\s*!?\s*{re.escape(field_name)}\.{re.escape(method_name)}\s*\('
        if re.search(if_pattern, source):
            return "boolean"
        # Pattern 3: return field.method( -> check enclosing method return type
        return_pattern = rf'return\s+{re.escape(field_name)}\.{re.escape(method_name)}\s*\('
        if re.search(return_pattern, source):
            return "Object"  # Could be refined by checking enclosing method
        # Pattern 4: field.method( as standalone statement -> void
        void_pattern = rf'^\s+{re.escape(field_name)}\.{re.escape(method_name)}\s*\([^;]*\);\s*$'
        if re.search(void_pattern, source, re.MULTILINE):
            return "void"
        return "Object"  # fallback

    def _infer_param_types(self, source: str, field_name: str, method_name: str) -> list[str]:
        """Infer parameter types from call argument context."""
        pattern = rf'{re.escape(field_name)}\.{re.escape(method_name)}\s*\(([^)]*)\)'
        match = re.search(pattern, source)
        if not match or not match.group(1).strip():
            return []

        args_str = match.group(1).strip()
        # Handle nested method calls by splitting at top-level commas only
        args = []
        depth = 0
        current = ""
        for ch in args_str:
            if ch in '(<':
                depth += 1
            elif ch in ')>':
                depth -= 1
            elif ch == ',' and depth == 0:
                args.append(current.strip())
                current = ""
                continue
            current += ch
        if current.strip():
            args.append(current.strip())

        types = []
        for arg in args:
            arg = arg.strip()
            if not arg:
                continue
            # String literal
            if arg.startswith('"') or arg.startswith("'"):
                types.append("String")
            # null
            elif arg == "null":
                types.append("Object")
            # boolean literal
            elif arg in ("true", "false"):
                types.append("boolean")
            # numeric with L suffix
            elif re.match(r'^-?\d+[lL]$', arg):
                types.append("long")
            # numeric with f/d suffix
            elif re.match(r'^-?[\d.]+[fF]$', arg):
                types.append("float")
            elif re.match(r'^-?[\d.]+[dD]$', arg):
                types.append("double")
            # plain integer
            elif re.match(r'^-?\d+$', arg):
                types.append("int")
            # Enum reference: ClassName.VALUE
            elif re.match(r'^[A-Z]\w+\.\w+$', arg):
                types.append(arg.split('.')[0])
            # Variable - look up declaration
            elif re.match(r'^[a-z]\w*$', arg):
                var_pattern = rf'(\w+(?:<[^>]+>)?)\s+{re.escape(arg)}\s*[=;,)]'
                var_match = re.search(var_pattern, source)
                if var_match:
                    types.append(var_match.group(1))
                else:
                    types.append("Object")
            # Method call: something.method() - try to infer
            elif '.' in arg and '(' in arg:
                types.append("Object")
            else:
                types.append("Object")

        return types

    def extract_interface_methods_from_usage(
        self,
        type_name: str,
        java_class: JavaClass,
        field_name: Optional[str] = None
    ) -> list[str]:
        """
        Extract interface method signatures by analyzing usage patterns.

        When we can't find the interface source file, we can still infer
        methods from how the field is used in the class under test.

        Uses enhanced type inference to determine return types from assignment
        context and parameter types from call arguments.

        Args:
            type_name: Interface type name (e.g., "RefundDAO")
            java_class: Class containing the field
            field_name: Optional field name to search for

        Returns:
            List of inferred method signatures
            (e.g., ["TransactionInfo getTransactionInfo(String)"])
        """
        if not java_class or not hasattr(java_class, 'source_code'):
            return []

        source = java_class.source_code
        if not source:
            return []

        # Find field name for this type if not provided
        if not field_name:
            # Look for field declaration: private TypeName fieldName;
            field_pattern = rf'(?:private|protected|public)?\s*{re.escape(type_name)}(?:<[^>]*>)?\s+(\w+)\s*[;=]'
            field_match = re.search(field_pattern, source)
            if field_match:
                field_name = field_match.group(1)
            else:
                # Fallback: check JavaClass fields and autowired_fields
                if hasattr(java_class, 'fields'):
                    for f_name, f_type in java_class.fields:
                        if self._clean_type_name(f_type) == type_name:
                            field_name = f_name
                            break
                if not field_name and hasattr(java_class, 'autowired_fields'):
                    for f_name, f_type in java_class.autowired_fields:
                        if self._clean_type_name(f_type) == type_name:
                            field_name = f_name
                            break

        if not field_name:
            return []

        methods = []
        seen = set()

        # Find all method calls: field.method(args)
        call_pattern = rf'\b{re.escape(field_name)}\.([a-z][a-zA-Z0-9]*)\s*\('
        for match in re.finditer(call_pattern, source):
            method_name = match.group(1)
            if method_name in seen:
                continue
            seen.add(method_name)

            # Infer return type from usage context
            return_type = self._infer_return_type(source, field_name, method_name)
            # Infer parameter types from call arguments
            param_types = self._infer_param_types(source, field_name, method_name)

            if param_types:
                params_str = ", ".join(param_types)
                sig = f"{return_type} {method_name}({params_str})"
            else:
                sig = f"{return_type} {method_name}()"
            methods.append(sig)

        if methods:
            debug(f"Inferred {len(methods)} methods for {type_name} from usage: {methods}")

        return methods

    def _is_interface_type(self, type_name: str, java_class: JavaClass) -> bool:
        """
        Check if a type is an interface.

        Ground truth first: resolve the type to its source file under src_root and
        read the actual declaration (class/interface/enum/record). The old
        name-suffix heuristic reversed real projects (a `*Service` CLASS was
        reported as interface, a `*Mapper` INTERFACE as class), so the heuristic
        is now only a fallback for types whose source cannot be found (JDK,
        external libraries).
        """
        clean_name = self._clean_type_name(type_name)

        declared_kind = self._declared_type_kind(clean_name, java_class)
        if declared_kind is not None:
            return declared_kind == "interface"

        # Fallback heuristic (source not found — e.g. library types)
        interface_patterns = [
            r'.*able$',      # Runnable, Serializable
            r'.*Repository$',  # Spring Data repositories
            r'.*DAO$',         # Data Access Objects
        ]

        for pattern in interface_patterns:
            if re.match(pattern, clean_name):
                return True

        return False

    def _declared_type_kind(self, clean_name: str, java_class: JavaClass) -> Optional[str]:
        """Resolve a type to its source file and return its declared kind.

        Returns "class" | "interface" | "enum" | "record" | "annotation",
        or None when the declaration cannot be located (source not in src_root).
        """
        fqn = self._resolve_fqn(clean_name, java_class)
        cache_key = fqn or clean_name

        with self._lock:
            if cache_key in self._kind_cache:
                return self._kind_cache[cache_key]

        kind: Optional[str] = None
        src_root = Path(self.src_root) if self.src_root else None
        candidate = None
        if src_root and src_root.is_dir():
            if fqn:
                direct = src_root / (fqn.replace(".", "/") + ".java")
                if direct.exists():
                    candidate = direct
            if candidate is None:
                candidate = next(iter(src_root.rglob(f"{clean_name}.java")), None)

        if candidate is not None:
            try:
                source = candidate.read_text(encoding="utf-8", errors="replace")
            except OSError:
                source = ""
            decl = re.search(
                rf'(?<!@)\b(class|interface|enum|record)\s+{re.escape(clean_name)}\b',
                source,
            )
            if decl:
                kind = decl.group(1)
            elif re.search(rf'@interface\s+{re.escape(clean_name)}\b', source):
                kind = "annotation"

        with self._lock:
            self._kind_cache[cache_key] = kind
        return kind

    def _resolve_fqn(self, type_name: str, java_class: JavaClass) -> Optional[str]:
        """
        Resolve fully qualified name for a type using import statements.

        Args:
            type_name: Simple or generic type name
            java_class: Class containing imports

        Returns:
            FQN if resolvable, None otherwise
        """
        clean_name = self._clean_type_name(type_name)

        # Check if already fully qualified
        if '.' in clean_name:
            return clean_name

        # Check imports for matching type
        for import_stmt in java_class.imports:
            if import_stmt.endswith(f".{clean_name}"):
                return import_stmt

        # D9: import 문이 없으면 **같은 패키지**다 (Java 언어 규칙). 이전 구현은
        # `src_root/{ClassName}.java`(=디폴트 패키지 경로)만 확인해서, 컨트롤러와 서비스가
        # 한 패키지에 있는 프로젝트에서 FQN 해석이 항상 실패하고 의존성 트리가 비었다.
        # 실제 패키지 디렉토리를 기준으로 찾고, 그래도 없으면 소스 트리를 탐색한다.
        return resolve_same_package_fqn(clean_name, java_class.package, self.src_root)

    def _extract_focal_context_from_entity_graph(
        self,
        entity_graph: 'ERGraph',
        java_class: JavaClass,
        existing_mockables: list[MockableType]
    ) -> list[MockableType]:
        """
        Extract focal method context from ER graph.

        This enriches class-level analysis with focal method insights:
        - Identifies which types are used in the focal method body
        - Adds relationship context (calls, creates, uses)
        - Infers field_name from class-level analysis

        Strategy (FIX #2 - field_name inference):
        - Build a lookup from existing mockables: type_name -> field_name
        - For each ERGraph edge, if target is mockable, create enriched MockableType
        - Use existing field_name if available, else None
        - Source annotation includes relationship type (e.g., "focal_calls")

        Args:
            entity_graph: ER graph for focal method
            java_class: Class being analyzed
            existing_mockables: Mockables from class-level analysis

        Returns:
            List of focal mockables (may overlap with existing)
        """
        focal_mockables = []

        # Build field_name lookup from existing mockables
        type_to_field = {m.name: m.field_name for m in existing_mockables if m.field_name}

        for edge in entity_graph.edges:
            if edge.relation in ["calls", "creates", "uses"]:
                node = entity_graph.nodes.get(edge.target)
                if node and node.resolved and self._is_mockable(node.name, java_class):
                    # Infer field_name from class-level analysis (FIX #2)
                    field_name = type_to_field.get(node.name)

                    focal_mockables.append(MockableType(
                        name=node.name,
                        source=f"focal_{edge.relation}",  # Enriched source
                        field_name=field_name,  # FIX #2: Inferred from class context
                        is_interface=self._is_interface_type(node.name, java_class),  # FIX #3
                        fqn=node.fqn
                    ))

        return focal_mockables

    def _merge_mockables(
        self,
        class_mockables: list[MockableType],
        focal_mockables: list[MockableType]
    ) -> list[MockableType]:
        """
        Merge class-level and focal-level mockables without duplication.

        Strategy:
        - Class-level mockables are PRIMARY (always preserved)
        - Focal-level mockables ADD context via source annotation
        - If a type appears in both, prefer class-level source
        - If a type only appears in focal (edge case), include it

        This ensures:
        - No mockables lost from class-level analysis
        - Focal context added where available
        - No duplicate entries for same type

        Args:
            class_mockables: Mockables from class-level analysis
            focal_mockables: Mockables from ERGraph focal method

        Returns:
            Merged list (class-level + unique focal types)
        """
        merged = list(class_mockables)  # Start with class-level (PRIMARY)
        class_names = {m.name for m in class_mockables}

        for focal in focal_mockables:
            if focal.name not in class_names:
                # New type found only in focal method (edge case)
                # This can happen if ERGraph detects a type not in constructor/fields
                merged.append(focal)

        return merged

    def extract_static_calls(self, java_class: JavaClass, focal_method_name: str) -> list[StaticCallSite]:
        """Extract static method calls from a focal method that need mockStatic().

        Detects ClassName.methodName() patterns and filters out:
        - JDK standard library calls (java.*, javax.*, etc.)
        - Logger/LoggerFactory calls
        - Enum access patterns (ALL_CAPS class names)
        - Known safe static prefixes (org.slf4j, org.apache.commons, etc.)

        Also detects static calls inside private helper methods called by the focal method
        (one level of depth).

        Args:
            java_class: The Java class containing the focal method
            focal_method_name: Name of the focal method to analyze

        Returns:
            List of StaticCallSite objects for calls that need mockStatic()
        """
        # Find the focal method
        method = None
        for m in java_class.methods:
            if m.name == focal_method_name:
                method = m
                break

        if not method or not method.body:
            return []

        # Import safe prefixes and JDK classes from source_parser
        from .source_parser import SAFE_STATIC_PREFIXES, JAVA_LANG_CLASSES

        # Regex to capture ClassName.methodName(
        pattern = r'\b([A-Z][a-zA-Z0-9]*)\.([a-z][a-zA-Z0-9]*)\s*\('

        # Additional skip list
        SKIP_CLASSES = frozenset({
            'Logger', 'LoggerFactory', 'Log',
            'Collections', 'Arrays', 'Objects', 'Math', 'System',
            'Optional', 'Stream', 'Collectors',
        })

        # Builder/factory method names to skip
        SKIP_METHODS = frozenset({
            'builder', 'of', 'from', 'valueOf', 'newBuilder', 'create', 'getInstance',
        })

        seen = set()
        result = []

        # Helper function to extract and filter static calls from a method body
        def extract_from_body(body: str, source_method: str) -> list[StaticCallSite]:
            matches = re.findall(pattern, body)
            local_result = []

            for class_name, method_name in matches:
                # Skip ALL_CAPS (enum constants)
                if class_name.isupper() or '_' in class_name:
                    continue

                # Skip known safe classes
                if class_name in JAVA_LANG_CLASSES or class_name in SKIP_CLASSES:
                    continue

                # Skip builder/factory methods
                if method_name in SKIP_METHODS:
                    continue

                # Resolve FQN
                fqn = self._resolve_fqn(class_name, java_class)

                # Skip if FQN starts with safe prefixes
                if fqn and fqn.startswith(SAFE_STATIC_PREFIXES):
                    continue

                # Deduplicate by (class_name, method_name)
                key = (class_name, method_name)
                if key in seen:
                    continue
                seen.add(key)

                local_result.append(StaticCallSite(
                    class_name=class_name,
                    method_name=method_name,
                    fqn=fqn,
                    source_method=source_method,
                ))

            return local_result

        # STEP 1: Extract static calls from focal method body
        result.extend(extract_from_body(method.body, focal_method_name))

        # STEP 2: Find private helper methods called by focal method
        # Pattern to match private method calls: methodName(
        private_call_pattern = r'\b([a-z][a-zA-Z0-9]*)\s*\('
        private_calls = re.findall(private_call_pattern, method.body)

        # Build a map of private methods for quick lookup
        private_methods = {}
        for m in java_class.methods:
            if not m.is_public and m.body:
                private_methods[m.name] = m

        # STEP 3: Extract static calls from called private methods
        for private_method_name in private_calls:
            if private_method_name in private_methods:
                private_method = private_methods[private_method_name]
                transitive_calls = extract_from_body(
                    private_method.body,
                    f"{focal_method_name} -> {private_method_name}"
                )
                if transitive_calls:
                    debug(f"Transitive static calls from {private_method_name}(): found {len(transitive_calls)} calls")
                    result.extend(transitive_calls)

        return result

    def extract_constructor_calls(self, java_class: JavaClass, focal_method_name: str) -> list[ConstructorCallSite]:
        """Extract constructor calls from a focal method that may need mockConstruction().

        Detects `new ClassName(...)` patterns and filters out:
        - VO/DTO types (names ending in VO, Vo, DTO, Dto, Request, Response)
        - Builder/Exception types
        - JDK standard types (ArrayList, HashMap, etc.)
        - Logging-related types

        Args:
            java_class: The Java class containing the focal method
            focal_method_name: Name of the focal method to analyze

        Returns:
            List of ConstructorCallSite objects
        """
        # Find the focal method
        method = None
        for m in java_class.methods:
            if m.name == focal_method_name:
                method = m
                break

        if not method or not method.body:
            return []

        # Regex to capture new ClassName(
        pattern = r'\bnew\s+([A-Z][a-zA-Z0-9]*)\s*\('
        matches = re.findall(pattern, method.body)

        # VO/DTO suffixes to skip (not worth mocking)
        SKIP_SUFFIXES = frozenset({
            'VO', 'Vo', 'DTO', 'Dto', 'Request', 'Response',
            'Builder', 'Exception', 'Error', 'Event', 'Message',
            'Config', 'Properties', 'Settings', 'Param', 'Params',
        })

        # JDK types to skip
        JDK_TYPES = frozenset({
            'ArrayList', 'LinkedList', 'HashMap', 'HashSet', 'TreeMap', 'TreeSet',
            'LinkedHashMap', 'LinkedHashSet', 'ConcurrentHashMap', 'CopyOnWriteArrayList',
            'StringBuilder', 'StringBuffer', 'StringJoiner',
            'Date', 'SimpleDateFormat', 'Calendar', 'GregorianCalendar',
            'BigDecimal', 'BigInteger',
            'Thread', 'Timer', 'TimerTask',
            'File', 'Path', 'URL', 'URI',
            'Object', 'String',
            'AtomicInteger', 'AtomicLong', 'AtomicBoolean', 'AtomicReference',
            'CountDownLatch', 'Semaphore', 'ReentrantLock',
        })

        # Log-related types
        LOG_TYPES = frozenset({
            'LogVo', 'LogVO', 'LogDto', 'LogDTO', 'LogEvent',
        })

        seen = set()
        result = []

        for class_name in matches:
            if class_name in seen:
                continue
            seen.add(class_name)

            # Check if should skip
            is_mockable = True

            # Skip VO/DTO suffixes
            for suffix in SKIP_SUFFIXES:
                if class_name.endswith(suffix):
                    is_mockable = False
                    break

            # Skip JDK types
            if class_name in JDK_TYPES:
                is_mockable = False

            # Skip log types
            if class_name in LOG_TYPES:
                is_mockable = False

            # Skip ALL_CAPS (likely constants)
            if class_name.isupper():
                is_mockable = False

            # Resolve FQN
            fqn = self._resolve_fqn(class_name, java_class)

            # Skip if FQN starts with java.* or standard library
            if fqn and fqn.startswith(('java.', 'javax.', 'org.slf4j.')):
                is_mockable = False

            result.append(ConstructorCallSite(
                class_name=class_name,
                is_mockable=is_mockable,
                fqn=fqn,
                source_method=focal_method_name,
            ))

        # Only return mockable ones
        return [r for r in result if r.is_mockable]
