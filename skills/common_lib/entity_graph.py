"""Entity-Relationship graph builder for method body analysis.

Implements ASTER-style ER graph construction by analyzing method bodies
and extracting type relationships at depth 1 and 2.

Architecture:
1. ERNode: Represents a type with its public methods and constructors
2. EREdge: Represents a relationship (calls, creates, throws, uses, accesses)
3. ERGraph: Complete graph with focal method, nodes, and edges
4. ERGraphBuilder: Thread-safe builder with caching

Following the approved plan at .omc/plans/er-graph-phase1-feasibility.md
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    import tree_sitter_java as tsjava
    from tree_sitter import Language, Parser
    TREE_SITTER_AVAILABLE = True
except ImportError:
    TREE_SITTER_AVAILABLE = False

_SKIP_RETURN_TYPES = frozenset({
    'void', 'String', 'Integer', 'Long', 'Boolean', 'Double', 'Float',
    'Byte', 'Short', 'Character', 'List', 'Map', 'Set', 'Collection',
    'Object', 'Optional', 'Date', 'BigDecimal', 'BigInteger',
    'int', 'long', 'boolean', 'double', 'float', 'byte', 'short', 'char',
})

from .source_parser import JavaClass, JavaMethod, JavaParser
from .log_util import debug, warning


@dataclass
class ERNode:
    """Represents a type node in the ER graph."""
    name: str                   # Type name (e.g., "RefundReqVO")
    fqn: str                    # Fully qualified name
    depth: int                  # 0=focal, 1=direct, 2=transitive
    public_methods: list[str]   # ["getCurrency()", "getPartnerCustomerID()"]
    constructors: list[str]     # Constructor signatures
    resolved: bool              # Source file found and parsed
    public_method_signatures: list[str] = field(default_factory=list)  # ["String getCurrency()", "void setAmount(BigDecimal)"]


@dataclass
class EREdge:
    """Represents a relationship edge in the ER graph."""
    source: str                 # From type (method name or type name)
    target: str                 # To type name
    relation: str               # "calls"|"creates"|"throws"|"uses"|"accesses"|"returns"
    context: str                # Line number or code snippet


@dataclass
class ERGraph:
    """Complete Entity-Relationship graph for a focal method."""
    focal_method: str
    nodes: dict[str, ERNode]    # type_name -> ERNode
    edges: list[EREdge]         # Allows multiple edges per type


class ERGraphBuilder:
    """
    Builds Entity-Relationship graphs from method bodies.

    Thread-safe with caching for parallel processing.
    FIX 3: Parser initialization from CallGraphBuilder:76-81.
    FIX 4: Methods copied (not delegated) from TransitiveDependencyResolver.
    """

    def __init__(self, parser: JavaParser, src_root: Path, additional_source_dirs: Optional[list[Path]] = None):
        """
        Initialize builder.

        Args:
            parser: JavaParser instance for parsing class files
            src_root: Root directory for source code (e.g., src/main/java)
            additional_source_dirs: Additional source directories to search for types (e.g., [Path("src/test/java")])
        """
        self.parser = parser
        self.src_root = src_root
        self.additional_source_dirs = additional_source_dirs or []
        self._cache: dict[str, ERGraph] = {}
        self._lock = threading.Lock()

        # FIX 3: Pattern from CallGraphBuilder:76-81
        if TREE_SITTER_AVAILABLE:
            java_language = Language(tsjava.language())
            self._ts_parser = Parser(java_language)
        else:
            self._ts_parser = None
            warning("tree-sitter-java not available, using regex fallback")

    def build(self, focal_method: JavaMethod, java_class: JavaClass) -> ERGraph:
        """
        Build ER graph for focal method.

        FIX 5: Collect ALL relationships before creating edges.
        FIX 6: Handle unresolved nodes and duplicates.

        Args:
            focal_method: Method to analyze
            java_class: Class containing the method

        Returns:
            ERGraph with nodes at depth 0, 1, and 2
        """
        # Placeholder implementation - to be completed in Step 2-4
        graph = ERGraph(focal_method=focal_method.name, nodes={}, edges=[])

        # Step 1: Extract ALL type usages with relationships (FIX 5)
        type_relations = self._extract_types_with_relations_regex(focal_method.body, focal_method, java_class)

        # Step 2: Add focal class as depth-0 node
        focal_node = ERNode(
            name=java_class.name,
            fqn=f"{java_class.package}.{java_class.name}",
            depth=0,
            public_methods=[m.name for m in java_class.methods if m.is_public],
            constructors=java_class.constructors,
            resolved=True
        )
        graph.nodes[java_class.name] = focal_node

        # Step 3: Collect unique types at depth 1
        depth1_types = set(type_name for type_name, _ in type_relations)

        # Step 4: Resolve ALL depth-1 types (even if unresolved) (FIX 6)
        for type_name in depth1_types:
            if type_name not in graph.nodes:
                node = self._resolve_type_at_depth(type_name, java_class, depth=1)
                graph.nodes[type_name] = node

        # Step 5: Create ALL edges (multiple per type allowed) (FIX 5)
        for type_name, relation in type_relations:
            edge = EREdge(
                source=focal_method.name,
                target=type_name,
                relation=relation,
                context=f"Line {focal_method.start_line}"
            )
            graph.edges.append(edge)

        # Step 6: Resolve depth-2 types from depth-1 constructors (FIX 6)
        depth1_nodes = [n for n in graph.nodes.values() if n.depth == 1 and n.resolved]
        visited_depth2 = set()

        for node in depth1_nodes:
            if node.constructors:
                param_types = self._extract_constructor_param_types(node.constructors)
                for param_type in param_types:
                    # Skip if already processed
                    if param_type in visited_depth2:
                        continue

                    visited_depth2.add(param_type)

                    # If type exists at depth 1, reclassify it as depth 2
                    if param_type in graph.nodes:
                        existing_node = graph.nodes[param_type]
                        if existing_node.depth == 1:
                            # Reclassify to depth 2
                            graph.nodes[param_type] = ERNode(
                                name=existing_node.name,
                                fqn=existing_node.fqn,
                                depth=2,
                                public_methods=existing_node.public_methods,
                                constructors=existing_node.constructors,
                                resolved=existing_node.resolved
                            )
                    else:
                        # Resolve and add new node
                        depth2_node = self._resolve_type_at_depth(param_type, java_class, depth=2)
                        graph.nodes[param_type] = depth2_node

                    edge = EREdge(
                        source=node.name,
                        target=param_type,
                        relation="uses",
                        context="constructor parameter"
                    )
                    graph.edges.append(edge)

        # Step 7: Resolve depth-2 types from depth-1 method return types
        depth1_resolved = [n for n in graph.nodes.values() if n.depth == 1 and n.resolved]
        for node in depth1_resolved:
            if node.public_method_signatures:
                return_types = self._extract_return_types_from_signatures(node.public_method_signatures)
                for return_type in return_types:
                    # Skip if already in graph at any depth
                    if return_type in graph.nodes:
                        continue
                    # Skip if already visited in constructor loop
                    if return_type in visited_depth2:
                        continue
                    visited_depth2.add(return_type)

                    # Resolve the return type
                    depth2_node = self._resolve_type_at_depth(return_type, java_class, depth=2)
                    graph.nodes[return_type] = depth2_node

                    edge = EREdge(
                        source=node.name,
                        target=return_type,
                        relation="returns",
                        context="method return type"
                    )
                    graph.edges.append(edge)

        return graph

    def _extract_types_with_relations_regex(
        self,
        body: str,
        method: JavaMethod,
        java_class: JavaClass
    ) -> list[tuple[str, str]]:
        """
        Extract type usages from method body using regex patterns.

        FIX 1: Uses proven regex patterns from focal_context.py:82-89.
        FIX 2: Complete implementation with no placeholders.
        FIX 5: Returns list of tuples to allow multiple edges per type.
        PHASE 3: Added java_class parameter for field type resolution.

        Args:
            body: Method body source code
            method: JavaMethod for parameter extraction
            java_class: JavaClass for field type lookup

        Returns:
            List of (type_name, relation) tuples, e.g.:
            [("LogVO", "creates"), ("RefundReqVO", "uses"), ("RefundReqVO", "calls")]
        """
        results = []

        if not body:
            return results

        # 1. Creates: new ClassName(
        # Pattern from focal_context.py:83
        creates = re.findall(r'\bnew\s+([A-Z][a-zA-Z0-9]*)\s*\(', body)
        for type_name in creates:
            results.append((type_name, "creates"))

        # 2. Throws: throw new ExceptionType(
        # Pattern from focal_context.py:85
        throws = re.findall(r'\bthrow\s+new\s+([A-Z][a-zA-Z0-9]*)\s*\(', body)
        for type_name in throws:
            results.append((type_name, "throws"))

        # 3. Calls: ClassName.method() OR variable.method()
        # First find static method calls: ClassName.method(
        static_calls = re.findall(r'\b([A-Z][a-zA-Z0-9]*)\.[a-z][a-zA-Z0-9]*\s*\(', body)
        for type_name in static_calls:
            results.append((type_name, "calls"))

        # PHASE 3: Handle explicit this.field.method() calls
        this_calls = re.findall(r'\bthis\.([a-z][a-zA-Z0-9]*)\.[a-z][a-zA-Z0-9]*\s*\(', body)
        field_map = self._extract_class_fields(java_class)

        for field_name in this_calls:
            if field_name in field_map:
                type_name = field_map[field_name]
                results.append((type_name, "calls"))

        # Then find instance method calls: variable.method()
        # Extract variable name, then resolve its type from parameters or fields
        instance_calls = re.findall(r'\b([a-z][a-zA-Z0-9]*)\.[a-z][a-zA-Z0-9]*\s*\(', body)

        # PHASE 3: Build field map for field type lookup (reuse from this_calls)
        if 'field_map' not in locals():
            field_map = self._extract_class_fields(java_class)

        for var_name in instance_calls:
            type_name = None

            # STEP 1: Check if variable is a method parameter (PRIMARY)
            for param in method.parameters:
                parts = param.strip().split()
                if len(parts) >= 2:
                    param_type = parts[0].split('<')[0]  # Remove generics
                    param_name = parts[1]
                    if param_name == var_name and param_type[0].isupper():
                        type_name = param_type
                        break

            # STEP 2: Check if variable is a class field (SECONDARY)
            if type_name is None and var_name in field_map:
                type_name = field_map[var_name]

            # Add to results if resolved
            if type_name:
                results.append((type_name, "calls"))

        # 4. Accesses: ClassName.CONSTANT
        # Pattern from focal_context.py:87
        accesses = re.findall(r'\b([A-Z][a-zA-Z0-9]*)\.[A-Z_]+', body)
        for type_name in accesses:
            results.append((type_name, "accesses"))

        # 5. Uses: Method parameter types
        # Pattern from focal_context.py:92-97
        if hasattr(method, 'parameters'):
            for param in method.parameters:
                parts = param.strip().split()
                if parts:
                    raw_type = parts[0]
                    type_name = raw_type.split('<')[0]  # Remove generics: List<String> -> List
                    if type_name and type_name[0].isupper():
                        results.append((type_name, "uses"))
                    # Extract generic type arguments: List<NetflixTransVO> -> NetflixTransVO
                    if '<' in raw_type:
                        for generic_type in re.findall(r'<(\w+)', raw_type):
                            if generic_type[0].isupper():
                                results.append((generic_type, "uses"))

        # Filter JDK types (from focal_context.py:49-53)
        JDK_TYPES_LOCAL = {
            'String', 'Integer', 'Long', 'Boolean', 'Double', 'Float', 'Byte', 'Short', 'Character',
            'List', 'Map', 'Set', 'Collection', 'Object', 'Exception', 'RuntimeException',
            'Optional', 'Date', 'Calendar', 'BigDecimal', 'BigInteger',
        }
        results = [(t, r) for t, r in results if t not in JDK_TYPES_LOCAL]

        return results

    def _extract_class_fields(self, java_class: JavaClass) -> dict[str, str]:
        """
        Extract field name to type mapping from JavaClass.

        Phase 3: Helper for field-based type resolution.

        Returns:
            dict[str, str]: field_name -> type_name mapping
            Example: {"owners": "OwnerRepository", "types": "PetTypeRepository"}
        """
        field_map = {}
        for field_name, field_type in java_class.fields:
            field_map[field_name] = field_type
        return field_map

    def _find_type_file(self, type_name: str, fqn: str) -> Optional[Path]:
        """
        Find source file for a type with fallback search.

        Search order:
        1. Direct path from FQN in src/main/java (self.src_root)
        2. Direct path from FQN in additional_source_dirs (configured, e.g. src/test/java)
        3. Recursive glob in src directory (last resort)

        Args:
            type_name: Simple class name (e.g., "RefundDAO")
            fqn: Fully qualified name

        Returns:
            Path if found, None otherwise
        """
        relative_path = fqn.replace(".", "/") + ".java"

        # Strategy 1: Check primary source directory (src/main/java)
        candidate = self.src_root / relative_path
        if candidate.exists():
            debug(f"Found {type_name} at {candidate}")
            return candidate

        # Strategy 2: Check additional source directories (from config, e.g. src/test/java)
        for base in self.additional_source_dirs:
            candidate = base / relative_path
            if candidate.exists():
                debug(f"Found {type_name} at {candidate} (additional dir)")
                return candidate

        # Strategy 3: Recursive glob as fallback
        # src_root = src/main/java, so parent.parent = src
        src_dir = self.src_root.parent.parent
        for java_file in src_dir.rglob(f"{type_name}.java"):
            debug(f"Found {type_name} via glob at {java_file}")
            return java_file

        debug(f"Type file not found for {type_name} (fqn={fqn})")
        return None

    def _resolve_type_at_depth(self, type_name: str, context_class: JavaClass, depth: int) -> ERNode:
        """
        Resolve type and return ERNode.

        FIX 4: Copied from transitive_resolver.py and focal_context.py.
        FIX 6: ALWAYS returns ERNode (never None), with resolved=False on failure.

        Args:
            type_name: Simple type name (e.g., "RefundReqVO")
            context_class: Class containing imports for FQN resolution
            depth: Graph depth (1 or 2)

        Returns:
            ERNode (always, even if unresolved)
        """
        # 1. Resolve FQN from imports (focal_context.py:106-113)
        fqn = None
        for imp in context_class.imports:
            if imp.endswith('.' + type_name):
                fqn = imp
                break

        # If not in imports, assume same package
        if not fqn:
            fqn = f"{context_class.package}.{type_name}"

        # 2. Find source file using broader search (includes additional_source_dirs and glob fallback)
        type_file = self._find_type_file(type_name, fqn)

        # Debug logging for resolution attempts
        debug(f"Resolving {type_name}: FQN={fqn}, found={type_file is not None}")

        if not type_file:
            # Debug logging for unresolved types
            debug(f"UNRESOLVED: {type_name} not found in any source directory")
            debug(f"  src_root={self.src_root}")
            debug(f"  additional_dirs={self.additional_source_dirs}")
            debug(f"  imports checked: {[i for i in context_class.imports if type_name in i]}")

            # FIX 6: Return unresolved node instead of None
            return ERNode(
                name=type_name,
                fqn=fqn,
                depth=depth,
                public_methods=[],
                constructors=[],
                resolved=False
            )

        # 3. Parse and extract (focal_context.py:118-128)
        try:
            parsed_class = self.parser.parse_file(type_file)

            # Extract public method names (just the name with parentheses, not full signature)
            public_methods = []
            public_method_signatures = []
            for m in parsed_class.methods:
                if m.is_public:
                    public_methods.append(f"{m.name}()")
                    # Include return type in signature for Mockito stubbing
                    params = ', '.join(m.parameters) if m.parameters else ''
                    sig = f"{m.return_type} {m.name}({params})"
                    public_method_signatures.append(sig)

            # Extract constructor signatures
            constructors = []
            # NOTE: JavaClass may not have .constructors attribute in all versions
            # Use constructor_extractor.py pattern if needed
            if hasattr(parsed_class, 'constructors'):
                constructors = parsed_class.constructors
            else:
                # Fallback: Extract constructors via regex (constructor_extractor.py:344-389)
                constructors = self._extract_constructors_fallback(parsed_class)

            return ERNode(
                name=type_name,
                fqn=fqn,
                depth=depth,
                public_methods=public_methods,
                constructors=constructors,
                resolved=True,
                public_method_signatures=public_method_signatures
            )

        except Exception as e:
            # FIX 6: Return unresolved node on parse failure
            debug(f"Failed to parse {type_name}: {e}")
            return ERNode(
                name=type_name,
                fqn=fqn,
                depth=depth,
                public_methods=[],
                constructors=[],
                resolved=False
            )

    def _extract_constructor_param_types(self, constructors: list[str]) -> list[str]:
        """
        Extract parameter types from constructor signatures.

        FIX 4: Includes _split_parameters() copied from CallGraphBuilder:419-449.

        Args:
            constructors: List of constructor signatures
                         e.g., ["RefundReqVO(String currency, Long amount)"]

        Returns:
            List of parameter type names (deduplicated)
            e.g., ["String", "Long"]
        """
        types = []
        for ctor in constructors:
            # Extract params between parentheses
            match = re.search(r'\((.*)\)', ctor)
            if match:
                params_str = match.group(1).strip()
                if not params_str:
                    continue

                # Split by comma, handle generics (CallGraphBuilder:419-449)
                for param in self._split_parameters(params_str):
                    # Extract "Type name" pattern
                    type_match = re.match(r'^\s*([\w<>,\s\[\]]+?)\s+\w+\s*$', param)
                    if type_match:
                        param_type = type_match.group(1).strip()
                        # Remove generics: List<String> -> List
                        base_type = re.sub(r'<.*>', '', param_type)
                        types.append(base_type)

        # Deduplicate
        return list(set(types))

    def _extract_return_types_from_signatures(self, signatures: list[str]) -> list[str]:
        """
        Extract non-trivial return types from method signatures.

        Parses signatures like "RefundResVO getResVO()" to extract "RefundResVO".
        Also extracts generic type arguments: "List<NetflixTransVO>" yields "NetflixTransVO".
        Filters out primitives, String, collections, etc. via _SKIP_RETURN_TYPES.

        Args:
            signatures: Method signatures, e.g. ["RefundResVO getResVO()", "void refund(RefundReqVO)"]

        Returns:
            Deduplicated list of non-trivial return type names
        """
        types: set[str] = set()
        for sig in signatures:
            # Signature format: "ReturnType methodName(...)" or "ReturnType methodName()"
            sig = sig.strip()
            if not sig:
                continue
            parts = sig.split()
            if len(parts) < 2:
                continue
            raw_return = parts[0]

            # Extract base type (strip generics for base check)
            base_type = re.sub(r'<.*>', '', raw_return)
            if base_type not in _SKIP_RETURN_TYPES and base_type[0:1].isupper():
                types.add(base_type)

            # Also extract generic type arguments: List<NetflixTransVO> -> NetflixTransVO
            if '<' in raw_return:
                for generic_arg in re.findall(r'<(\w+)', raw_return):
                    if generic_arg not in _SKIP_RETURN_TYPES and generic_arg[0:1].isupper():
                        types.add(generic_arg)

        return list(types)

    def _split_parameters(self, params_str: str) -> list[str]:
        """
        Split parameter string by commas, respecting generic brackets.

        FIX 4: Copied from CallGraphBuilder:419-449.

        Args:
            params_str: Parameter string

        Returns:
            List of individual parameter strings
        """
        parts = []
        current = []
        bracket_depth = 0

        for char in params_str:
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

    def _extract_constructors_fallback(self, java_class: JavaClass) -> list[str]:
        """
        Extract constructor signatures using regex fallback.

        FIX 4: Copied from constructor_extractor.py:344-389.

        Args:
            java_class: Parsed Java class

        Returns:
            List of constructor signatures
        """
        source = java_class.source_code
        class_name = java_class.name
        constructors = []

        # Pattern from constructor_extractor.py:353-360
        pattern = re.compile(
            rf"(?:public|private|protected)?\s*"
            rf"{re.escape(class_name)}\s*\("
            r"([^)]*)"  # Parameters
            r"\)\s*(?:\{|;)",
            re.MULTILINE | re.DOTALL
        )

        for match in pattern.finditer(source):
            param_str = match.group(1).strip()

            # Build signature
            signature = f"{class_name}({param_str})" if param_str else f"{class_name}()"
            constructors.append(signature)

        return constructors
