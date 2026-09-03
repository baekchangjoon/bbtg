"""Java source file parsing using tree-sitter."""
from __future__ import annotations


import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

try:
    import tree_sitter_java as tsjava
    from tree_sitter import Language, Parser
    TREE_SITTER_AVAILABLE = True
except ImportError:
    TREE_SITTER_AVAILABLE = False

from .log_util import debug, warning

# Safe static call prefixes (standard libraries, common utilities)
SAFE_STATIC_PREFIXES = (
    'java.', 'javax.', 'org.slf4j.', 'org.apache.commons.',
    'com.google.common.', 'org.springframework.',
)

# java.lang.* classes (auto-imported)
JAVA_LANG_CLASSES = frozenset({
    'String', 'Integer', 'Long', 'Double', 'Float', 'Boolean', 'Byte', 'Short', 'Character',
    'Object', 'Class', 'System', 'Math', 'Enum', 'Exception', 'RuntimeException',
    'Throwable', 'StringBuilder', 'StringBuffer', 'Thread', 'Runnable',
})


@dataclass
class JavaMethod:
    """Represents a Java method."""
    name: str
    return_type: str
    parameters: list[str]
    modifiers: list[str]
    is_public: bool
    start_line: int
    end_line: int
    body: str = ""  # Method body source code
    annotations: list[str] = field(default_factory=list)  # Method-level annotations with parameters
    parameters_with_annotations: list[dict] = field(default_factory=list)  # [{'name': 'id', 'type': 'String', 'annotations': []}]


@dataclass
class JavaClass:
    """Represents a Java class."""
    name: str
    package: str
    path: Path
    imports: list[str] = field(default_factory=list)
    methods: list[JavaMethod] = field(default_factory=list)
    constructors: list[str] = field(default_factory=list)  # ["ClassName(String a, int b)", ...]
    is_interface: bool = False
    is_abstract: bool = False
    is_enum: bool = False
    extends: Optional[str] = None
    implements: list[str] = field(default_factory=list)
    source_code: str = ""
    # Spring annotation support
    spring_type: str = "NONE"  # SERVICE, COMPONENT, REPOSITORY, CONTROLLER, NONE
    autowired_fields: list[tuple[str, str]] = field(default_factory=list)  # [(field_name, type_name), ...]
    fields: list[tuple[str, str]] = field(default_factory=list)  # ALL fields [(field_name, type_name), ...]
    annotations: list[str] = field(default_factory=list)  # Class-level annotations with parameters
    fields_with_annotations: list[dict] = field(default_factory=list)  # [{'name': 'id', 'type': 'String', 'annotations': []}]

    def get_accessors(self) -> list[str]:
        """Get getter/setter method signatures."""
        accessors = []
        for m in self.methods:
            if m.is_public and (m.name.startswith('get') or m.name.startswith('set') or m.name.startswith('is')):
                params = ', '.join(m.parameters)
                accessors.append(f"{m.return_type} {m.name}({params})")
        return accessors


class JavaParser:
    """Parses Java source files using tree-sitter."""

    def __init__(self):
        if TREE_SITTER_AVAILABLE:
            java_language = Language(tsjava.language())
            self._parser = Parser(java_language)
        else:
            self._parser = None
            warning("tree-sitter-java not available, using regex fallback")

    def parse_file(self, path: Path) -> JavaClass:
        """
        Parse a Java source file.

        Args:
            path: Path to Java file

        Returns:
            JavaClass with extracted information
        """
        source = path.read_text(encoding="utf-8", errors="replace")

        if self._parser and TREE_SITTER_AVAILABLE:
            return self._parse_with_tree_sitter(path, source)
        else:
            return self._parse_with_regex(path, source)

    def parse_string(self, source: str) -> JavaClass:
        """
        Parse Java source code from a string (for testing).

        Args:
            source: Java source code

        Returns:
            JavaClass with extracted information
        """
        dummy_path = Path("Test.java")
        if self._parser and TREE_SITTER_AVAILABLE:
            return self._parse_with_tree_sitter(dummy_path, source)
        else:
            return self._parse_with_regex(dummy_path, source)

    def _parse_with_tree_sitter(self, path: Path, source: str) -> JavaClass:
        """Parse using tree-sitter for accurate AST analysis."""
        tree = self._parser.parse(bytes(source, "utf8"))
        root = tree.root_node

        # Extract package
        package = ""
        for node in root.children:
            if node.type == "package_declaration":
                package = self._get_node_text(node, source).replace("package ", "").replace(";", "").strip()
                break

        # Extract imports
        imports = []
        for node in root.children:
            if node.type == "import_declaration":
                imports.append(self._get_node_text(node, source).replace("import ", "").replace(";", "").strip())

        # Find class/interface declaration
        class_info = self._find_class_declaration(root, source)

        return JavaClass(
            name=class_info["name"],
            package=package,
            path=path,
            imports=imports,
            methods=class_info["methods"],
            is_interface=class_info["is_interface"],
            is_abstract=class_info["is_abstract"],
            is_enum=class_info["is_enum"],
            extends=class_info["extends"],
            implements=class_info["implements"],
            source_code=source,
            constructors=class_info["constructors"],
            # Spring annotation support
            spring_type=class_info["spring_type"],
            autowired_fields=class_info["autowired_fields"],
            fields=class_info["fields"],
            annotations=class_info["annotations"],
            fields_with_annotations=class_info["fields_with_annotations"],
        )

    def _find_class_declaration(self, root, source: str) -> dict:
        """Find and extract class declaration info."""
        result = {
            "name": "",
            "methods": [],
            "constructors": [],
            "is_interface": False,
            "is_abstract": False,
            "is_enum": False,
            "extends": None,
            "implements": [],
            # Spring annotation support
            "annotations": [],
            "spring_type": "NONE",
            "autowired_fields": [],
            "fields": [],
            "fields_with_annotations": [],
        }

        for node in root.children:
            if node.type in ("class_declaration", "interface_declaration", "enum_declaration"):
                result["is_interface"] = node.type == "interface_declaration"
                result["is_enum"] = node.type == "enum_declaration"

                # Get modifiers and annotations
                for child in node.children:
                    if child.type == "modifiers":
                        modifiers_text = self._get_node_text(child, source)
                        result["is_abstract"] = "abstract" in modifiers_text
                        # Extract class-level annotations
                        result["annotations"] = self._extract_class_annotations(child, source)
                        result["spring_type"] = self._classify_spring_type(result["annotations"])

                    elif child.type == "identifier":
                        result["name"] = self._get_node_text(child, source)

                    elif child.type == "superclass":
                        for sc in child.children:
                            if sc.type == "type_identifier":
                                result["extends"] = self._get_node_text(sc, source)

                    elif child.type == "super_interfaces":
                        for si in child.children:
                            if si.type == "type_list":
                                for t in si.children:
                                    if t.type == "type_identifier":
                                        result["implements"].append(self._get_node_text(t, source))

                    elif child.type in ("class_body", "interface_body"):
                        result["methods"] = self._extract_methods(child, source)
                        if child.type == "class_body":
                            result["fields"] = self._extract_all_fields(child, source)
                            result["constructors"] = self._extract_constructors(child, source, result["name"])
                            # [NEW] Extract fields with full annotations
                            result["fields_with_annotations"] = self._extract_fields_with_annotations(child, source)

                break

        return result

    def _extract_class_annotations(self, modifiers_node, source: str) -> list[str]:
        """Extract class-level annotations (e.g., @Service, @RequestMapping("/api"))."""
        annotations = []
        for child in modifiers_node.children:
            if child.type in ("marker_annotation", "annotation"):
                annotation_text = self._get_node_text(child, source)
                # Keep full annotation text including parameters
                # e.g., @RequestMapping("/api/v1")
                # Remove leading @ for consistency with existing logic if needed,
                # but for API extraction we want the full string usually.
                # Existing logic expects stripped name for spring_type classification.
                # We will keep the stripped name logic for classification but store full text.
                annotations.append(annotation_text.strip())
        return annotations

    def _classify_spring_type(self, annotations: list[str]) -> str:
        """Classify Spring bean type based on annotations."""
        # Normalize: strip @ and parameters for checking
        normalized = set()
        for a in annotations:
            # @Service("name") -> Service
            clean = a.lstrip("@").split("(")[0].strip().lower()
            normalized.add(clean)

        if "service" in normalized:
            return "SERVICE"
        elif "component" in normalized:
            return "COMPONENT"
        elif "repository" in normalized:
            return "REPOSITORY"
        elif "mapper" in normalized:
            return "MAPPER"
        elif "controller" in normalized or "restcontroller" in normalized:
            return "CONTROLLER"
        return "NONE"

    def _extract_autowired_fields(self, class_body, source: str) -> list[tuple[str, str]]:
        """Extract @Autowired fields with support for generic types."""
        fields = []
        for node in class_body.children:
            if node.type == "field_declaration":
                has_autowired = False
                field_type = ""
                field_name = ""
                for child in node.children:
                    if child.type == "modifiers":
                        # Check for @Autowired in field modifiers
                        for mod_child in child.children:
                            if mod_child.type in ("marker_annotation", "annotation"):
                                ann_text = self._get_node_text(mod_child, source)
                                if "Autowired" in ann_text:
                                    has_autowired = True
                                    break
                    elif child.type == "type_identifier":
                        field_type = self._get_node_text(child, source)
                    elif child.type == "generic_type":
                        # Support List<String>, Map<K,V>, etc.
                        field_type = self._get_node_text(child, source)
                    elif child.type == "variable_declarator":
                        for vc in child.children:
                            if vc.type == "identifier":
                                field_name = self._get_node_text(vc, source)
                if has_autowired and field_type and field_name:
                    fields.append((field_name, field_type))
        return fields

    def _extract_all_fields(self, class_body, source: str) -> list[tuple[str, str]]:
        """Extract all field declarations (not just @Autowired)."""
        fields = []
        for node in class_body.children:
            if node.type == "field_declaration":
                field_type = ""
                field_name = ""
                for child in node.children:
                    if child.type in ("type_identifier", "generic_type"):
                        field_type = self._get_node_text(child, source)
                        field_type = field_type.split('<')[0]  # Strip generics
                    elif child.type == "variable_declarator":
                        for vc in child.children:
                            if vc.type == "identifier":
                                field_name = self._get_node_text(vc, source)
                if field_type and field_name and field_type[0].isupper():
                    fields.append((field_name, field_type))
        return fields

    def _extract_fields_with_annotations(self, class_body, source: str) -> list[dict]:
        """Extract fields with detailed annotations (e.g. @Size, @NotNull)."""
        fields = []
        
        for node in class_body.children:
            if node.type == "field_declaration":
                field_type = ""
                field_name = ""
                annotations = []
                
                # parser children
                for child in node.children:
                    if child.type == "modifiers":
                        for mod_child in child.children:
                            if mod_child.type in ("marker_annotation", "annotation"):
                                annotations.append(self._get_node_text(mod_child, source))
                                
                    elif child.type in ("type_identifier", "generic_type",
                                        "integral_type", "floating_point_type",
                                        "boolean_type", "array_type", "void_type"):
                         field_type = self._get_node_text(child, source)
                         
                    elif child.type == "variable_declarator":
                        for vc in child.children:
                            if vc.type == "identifier":
                                field_name = self._get_node_text(vc, source)
                
                if field_name and field_type:
                    parsed_anns = []
                    for ann_text in annotations:
                        parsed = JavaParser.parse_annotation_attributes(ann_text)
                        parsed_anns.append(parsed)
                    fields.append({
                        "name": field_name,
                        "type": field_type,
                        "annotations": annotations,
                        "parsed_annotations": parsed_anns
                    })
        return fields

    def _extract_methods(self, class_body, source: str) -> list[JavaMethod]:
        """Extract method declarations from class body."""
        methods = []

        for node in class_body.children:
            if node.type == "method_declaration":
                method = self._parse_method(node, source)
                if method:
                    methods.append(method)

        return methods

    def _extract_constructors(self, class_body, source: str, class_name: str) -> list[str]:
        """Extract constructor signatures from class body."""
        constructors = []
        for node in class_body.children:
            if node.type == "constructor_declaration":
                sig = self._get_node_text(node, source)
                # Extract just signature (before {)
                sig_line = sig.split('{')[0].strip()
                if sig_line:
                    constructors.append(sig_line)
        return constructors

    def _parse_method(self, node, source: str) -> Optional[JavaMethod]:
        """Parse a method declaration node."""
        name = ""
        return_type = "void"
        parameters = []
        parameters_detailed = []
        modifiers = []
        annotations = []
        is_public = False
        body = ""
        start_line = node.start_point[0] + 1
        end_line = node.end_point[0] + 1

        for child in node.children:
            if child.type == "modifiers":
                mod_text = self._get_node_text(child, source)
                modifiers = mod_text.split()
                is_public = "public" in modifiers
                # Extract method-level annotations
                for mod_child in child.children:
                    if mod_child.type in ("marker_annotation", "annotation"):
                        annotations.append(self._get_node_text(mod_child, source).strip())

            elif child.type in ("type_identifier", "void_type", "integral_type", "boolean_type", "generic_type"):
                return_type = self._get_node_text(child, source)

            elif child.type == "identifier":
                name = self._get_node_text(child, source)

            elif child.type == "formal_parameters":
                for param in child.children:
                    if param.type == "formal_parameter":
                        parameters.append(self._get_node_text(param, source))
                        # [NEW] Detailed parameter extraction
                        param_type = ""
                        param_name = ""
                        param_anns = []
                        for pc in param.children:
                             if pc.type == "modifiers":
                                 for mc in pc.children:
                                     if mc.type in ("marker_annotation", "annotation"):
                                         param_anns.append(self._get_node_text(mc, source))
                             elif pc.type in ("type_identifier", "generic_type",
                                                "integral_type", "floating_point_type",
                                                "boolean_type", "array_type"):
                                 param_type = self._get_node_text(pc, source)
                             elif pc.type == "identifier":
                                 param_name = self._get_node_text(pc, source)
                        
                        parameters_detailed.append({
                            "name": param_name,
                            "type": param_type,
                            "annotations": param_anns
                        })


            elif child.type == "block":
                body = self._get_node_text(child, source)

        if name:
            return JavaMethod(
                name=name,
                return_type=return_type,
                parameters=parameters,
                modifiers=modifiers,
                is_public=is_public,
                start_line=start_line,
                end_line=end_line,
                body=body,
                annotations=annotations,
                parameters_with_annotations=parameters_detailed,
            )
        return None

    @staticmethod
    def parse_annotation_attributes(annotation_text: str) -> dict:
        """
        Parse annotation attributes from annotation text string.

        Examples:
            '@Column(name = "user_id", nullable = false, length = 50)'
            → {"annotation": "Column", "attributes": {"name": "user_id", "nullable": "false", "length": "50"}}

            '@Size(min = 1, max = 100)'
            → {"annotation": "Size", "attributes": {"min": "1", "max": "100"}}

            '@NotNull' → {"annotation": "NotNull", "attributes": {}}
            '@GetMapping("/users")' → {"annotation": "GetMapping", "attributes": {"value": "/users"}}
        """
        text = annotation_text.strip()
        if text.startswith('@'):
            text = text[1:]

        # Split annotation name from params
        paren_idx = text.find('(')
        if paren_idx == -1:
            return {"annotation": text.strip(), "attributes": {}}

        ann_name = text[:paren_idx].strip()
        params_str = text[paren_idx + 1:].rstrip(')')

        if not params_str.strip():
            return {"annotation": ann_name, "attributes": {}}

        attributes = {}

        # Single value shorthand: @GetMapping("/users")
        stripped = params_str.strip()
        if '=' not in stripped:
            # Remove quotes if present
            val = stripped.strip('"').strip("'")
            return {"annotation": ann_name, "attributes": {"value": val}}

        # Parse key=value pairs, respecting nested braces/parens/quotes
        depth = 0
        in_string = False
        string_char = None
        current_token = []
        tokens = []

        for ch in params_str:
            if in_string:
                current_token.append(ch)
                if ch == string_char:
                    in_string = False
                continue
            if ch in ('"', "'"):
                in_string = True
                string_char = ch
                current_token.append(ch)
            elif ch in ('(', '{', '<'):
                depth += 1
                current_token.append(ch)
            elif ch in (')', '}', '>'):
                depth -= 1
                current_token.append(ch)
            elif ch == ',' and depth == 0:
                tokens.append(''.join(current_token).strip())
                current_token = []
            else:
                current_token.append(ch)

        if current_token:
            tokens.append(''.join(current_token).strip())

        for token in tokens:
            eq_idx = token.find('=')
            if eq_idx != -1:
                key = token[:eq_idx].strip()
                val = token[eq_idx + 1:].strip().strip('"').strip("'")
                attributes[key] = val

        return {"annotation": ann_name, "attributes": attributes}

    # ─── Statement-Level AST Traversal ─────────────────────────────
    # Infrastructure for analyzing method bodies at the AST level,
    # replacing regex-based throw/catch/if/call pattern detection.

    def _collect_nodes(self, node, node_type: str) -> list:
        """Recursively collect all descendant nodes of a given type."""
        result = []
        if node.type == node_type:
            result.append(node)
        for child in node.children:
            result.extend(self._collect_nodes(child, node_type))
        return result

    def _resolve_expression_text(self, node, source: str) -> str:
        """Resolve a complex expression node to a readable string.
        
        Handles method_invocation chains, field_access, identifiers, and literals.
        """
        t = node.type
        text = self._get_node_text(node, source)

        if t == "method_invocation":
            # object.method(args) or method(args)
            parts = []
            method_name = ""
            args = []
            for c in node.children:
                if c.type == "identifier":
                    if not method_name:
                        parts.append(self._get_node_text(c, source))
                    else:
                        # After dot, this is the method name
                        pass
                elif c.type == "method_invocation":
                    parts.append(self._resolve_expression_text(c, source))
                elif c.type == "argument_list":
                    for arg in c.children:
                        if arg.type not in ("(", ")", ","):
                            args.append(self._resolve_expression_text(arg, source))
            return text  # Return raw text for complex chains

        if t == "field_access":
            obj_id = ""
            field_id = ""
            for c in node.children:
                if c.type == "identifier":
                    if not obj_id:
                        obj_id = self._get_node_text(c, source)
                    else:
                        field_id = self._get_node_text(c, source)
            return f"{obj_id}.{field_id}" if field_id else obj_id

        return text

    def parse_method_body(self, body_source: str):
        """Parse a method body string into a tree-sitter tree.
        
        Wraps the body in a class+method so tree-sitter can parse it.
        Returns (tree, wrapped_source) tuple.
        """
        wrapped = f"class _Wrapper {{ void _m() {body_source} }}"
        tree = self._parser.parse(bytes(wrapped, 'utf-8'))
        return tree, wrapped


    # ------------------------------------------------------------------
    # 정규식 폴백 (tree-sitter 미설치): body 수준 추출기
    # tree-sitter 버전과 동일한 dict 계약을 유지하되 근사 추출한다 —
    # 문자열/주석 속 괄호·중괄호는 세지 않는 단순 짝맞춤이다.
    # ------------------------------------------------------------------
    @staticmethod
    def _match_paren(text, open_idx, open_ch="(", close_ch=")"):
        """open_idx 의 여는 괄호에 대응하는 내부 텍스트와 닫는 위치를 반환."""
        depth = 0
        for i in range(open_idx, len(text)):
            ch = text[i]
            if ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return text[open_idx + 1:i], i
        return text[open_idx + 1:], len(text)

    @classmethod
    def _fallback_block_after(cls, text, pos):
        """pos 이후의 실행 블록({...} 또는 단문 ;까지)을 반환."""
        i = pos
        while i < len(text) and text[i].isspace():
            i += 1
        if i < len(text) and text[i] == "{":
            return cls._match_paren(text, i, "{", "}")[0]
        end = text.find(";", i)
        return text[i:end + 1] if end != -1 else text[i:]

    @staticmethod
    def _fallback_throw_infos(block_text):
        infos = []
        for m in re.finditer(r"throw\s+new\s+([\w.]+)\s*\(((?:[^()]|\([^()]*\))*)\)", block_text):
            args_raw = m.group(2).strip()
            arguments = [a.strip() for a in re.split(r",(?![^()]*\))", args_raw) if a.strip()] if args_raw else []
            const = ""
            for a in arguments:
                cm = re.match(r"^[A-Z][\w]*\.([A-Z][A-Z0-9_]*)$", a)
                if cm:
                    const = a
                    break
            infos.append({
                "exception_type": m.group(1).split(".")[-1],
                "arguments": arguments,
                "error_constant": const,
            })
        return infos

    def _regex_method_invocations(self, body_source):
        results = []
        for m in re.finditer(r"\b([A-Za-z_$][\w$]*)\s*\.\s*([a-z_$][\w$]*)\s*\(", body_source or ""):
            inner, end = self._match_paren(body_source, m.end() - 1)
            results.append({
                "object": m.group(1),
                "method": m.group(2),
                "args": [a.strip() for a in re.split(r",(?![^()]*\))", inner) if a.strip()],
                "full_text": body_source[m.start():end + 1],
            })
        return results

    def _regex_if_conditions(self, body_source):
        results = []
        src = body_source or ""
        for m in re.finditer(r"\bif\s*\(", src):
            cond_text, close = self._match_paren(src, m.end() - 1)
            consequence = self._fallback_block_after(src, close + 1)
            throws = self._fallback_throw_infos(consequence)
            results.append({
                "condition_text": cond_text.strip(),
                "condition_type": "other",
                "method_calls": [c["full_text"] for c in self._regex_method_invocations(cond_text)],
                "comparisons": re.findall(r"[\w.\"'()\s]+(?:==|!=|>=|<=|>|<)[\w.\"'()\s]+", cond_text),
                "consequence_text": consequence,
                "has_throw": bool(throws),
                "throw_info": throws[0] if throws else None,
            })
        return results

    def _regex_catch_clauses(self, body_source):
        results = []
        src = body_source or ""
        for m in re.finditer(r"\bcatch\s*\(\s*([\w.$|\s]+?)\s+(\w+)\s*\)", src):
            i = src.find("{", m.end())
            body = self._match_paren(src, i, "{", "}")[0] if i != -1 else ""
            results.append({
                "exception_type": m.group(1).split("|")[0].strip().split(".")[-1],
                "variable_name": m.group(2),
                "body_text": body,
                "assignments": [],
                "throw_statements": self._fallback_throw_infos(body),
                "field_accesses": [],
            })
        return results

    def extract_if_conditions(self, body_source: str) -> list[dict]:
        """Extract structured info from if-statements in a method body.
        
        Returns list of dicts with:
            - condition_text: full condition text
            - condition_type: 'method_call', 'comparison', 'negation', 'other'
            - method_calls: list of {object, method, args} for method invocations in condition
            - comparisons: list of {left, operator, right} for binary expressions
            - consequence_text: code block text after if
            - has_throw: whether the block contains a throw statement
            - throw_info: dict from extract_throw_statements if present
        """
        if self._parser is None:
            return self._regex_if_conditions(body_source)
        tree, wrapped = self.parse_method_body(body_source)
        source_bytes = wrapped.encode('utf-8')
        
        if_nodes = self._collect_nodes(tree.root_node, "if_statement")
        results = []
        
        for if_node in if_nodes:
            info = {
                "condition_text": "",
                "condition_type": "other",
                "method_calls": [],
                "comparisons": [],
                "consequence_text": "",
                "has_throw": False,
                "throw_info": None,
            }
            
            in_else = False
            for child in if_node.children:
                if child.type == "parenthesized_expression":
                    # Get the inner expression (skip parens)
                    inner = None
                    for pc in child.children:
                        if pc.type not in ("(", ")"):
                            inner = pc

                    if inner:
                        info["condition_text"] = self._get_node_text(inner, wrapped)

                        # Classify condition
                        if inner.type == "method_invocation":
                            info["condition_type"] = "method_call"
                            self._extract_method_call_info(inner, wrapped, info["method_calls"])
                        elif inner.type == "binary_expression":
                            info["condition_type"] = "comparison"
                            self._extract_comparison_info(inner, wrapped, info["comparisons"], info["method_calls"])
                        elif inner.type == "unary_expression":
                            info["condition_type"] = "negation"
                            # Look inside negation
                            for uc in inner.children:
                                if uc.type == "method_invocation":
                                    self._extract_method_call_info(uc, wrapped, info["method_calls"])

                elif child.type == "else":
                    in_else = True

                elif child.type == "block":
                    block_text = self._get_node_text(child, wrapped)
                    if in_else:
                        info["else_text"] = block_text
                    else:
                        info["consequence_text"] = block_text
                    # Check for throw in this block
                    throws = self._collect_nodes(child, "throw_statement")
                    if throws:
                        info["has_throw"] = True
                        throw_node = throws[0]
                        info["throw_info"] = self._parse_throw_node(throw_node, wrapped)
            
            results.append(info)
        
        return results

    def _extract_method_call_info(self, node, source: str, result_list: list):
        """Extract method invocation details from a node."""
        parts = []
        method_name = ""
        args = []
        
        for c in node.children:
            if c.type == "identifier":
                parts.append(self._get_node_text(c, source))
            elif c.type == "method_invocation":
                # Chained call: request.getPhone().length()
                self._extract_method_call_info(c, source, result_list)
                parts.append(self._get_node_text(c, source))
            elif c.type == "argument_list":
                for arg in c.children:
                    if arg.type not in ("(", ")", ","):
                        args.append(self._get_node_text(arg, source))
            elif c.type == ".":
                pass
        
        if len(parts) >= 2:
            # object.method
            result_list.append({
                "object": parts[0],
                "method": parts[1],
                "args": args,
                "full_text": self._get_node_text(node, source),
            })
        elif len(parts) == 1:
            result_list.append({
                "object": "",
                "method": parts[0],
                "args": args,
                "full_text": self._get_node_text(node, source),
            })

    def _extract_comparison_info(self, node, source: str, 
                                  comparisons: list, method_calls: list):
        """Extract binary comparison details."""
        left = None
        operator = ""
        right = None
        
        for c in node.children:
            if c.type in (">", "<", ">=", "<=", "==", "!="):
                operator = self._get_node_text(c, source)
            elif left is None:
                left = c
            else:
                right = c
        
        if left and right and operator:
            comparisons.append({
                "left": self._get_node_text(left, source),
                "operator": operator,
                "right": self._get_node_text(right, source),
            })
        
        # Also extract method calls within comparisons
        for sub in [left, right]:
            if sub and sub.type == "method_invocation":
                self._extract_method_call_info(sub, source, method_calls)

    def extract_throw_statements(self, body_source: str) -> list[dict]:
        """Extract all throw statements from a method body.
        
        Returns list of dicts with:
            - exception_type: e.g. 'BusinessException', 'ApiException'  
            - arguments: list of argument texts
            - error_constant: extracted ErrorCode.CONSTANT if present
            - error_class: the error enum class name (e.g. 'ErrorCode')
            - full_text: raw throw statement text
        """
        tree, wrapped = self.parse_method_body(body_source)
        throw_nodes = self._collect_nodes(tree.root_node, "throw_statement")
        
        results = []
        for tn in throw_nodes:
            results.append(self._parse_throw_node(tn, wrapped))
        return results

    def _parse_throw_node(self, throw_node, source: str) -> dict:
        """Parse a single throw_statement node."""
        info = {
            "exception_type": "",
            "arguments": [],
            "error_constant": "",
            "error_class": "",
            "full_text": self._get_node_text(throw_node, source),
        }
        
        for child in throw_node.children:
            if child.type == "object_creation_expression":
                for oc in child.children:
                    if oc.type == "type_identifier":
                        info["exception_type"] = self._get_node_text(oc, source)
                    elif oc.type == "argument_list":
                        for arg in oc.children:
                            if arg.type not in ("(", ")", ","):
                                arg_text = self._get_node_text(arg, source)
                                info["arguments"].append(arg_text)
                                
                                # Check for ErrorCode.CONSTANT pattern
                                if arg.type == "field_access":
                                    obj_id = ""
                                    field_id = ""
                                    for fa_child in arg.children:
                                        if fa_child.type == "identifier":
                                            if not obj_id:
                                                obj_id = self._get_node_text(fa_child, source)
                                            else:
                                                field_id = self._get_node_text(fa_child, source)
                                    if obj_id and field_id:
                                        info["error_class"] = obj_id
                                        info["error_constant"] = field_id
        return info

    def extract_catch_clauses(self, body_source: str) -> list[dict]:
        """Extract catch clause info from a method body.
        
        Returns list of dicts with:
            - exception_type: caught exception type
            - variable_name: catch variable name
            - body_text: catch block body
            - assignments: list of {target, value} for assignment expressions
            - throw_statements: list from _parse_throw_node
            - field_accesses: list of {object, field} for ErrorCode.X patterns
        """
        if self._parser is None:
            return self._regex_catch_clauses(body_source)
        tree, wrapped = self.parse_method_body(body_source)
        catch_nodes = self._collect_nodes(tree.root_node, "catch_clause")
        
        results = []
        for cn in catch_nodes:
            info = {
                "exception_type": "",
                "variable_name": "",
                "body_text": "",
                "assignments": [],
                "throw_statements": [],
                "field_accesses": [],
            }
            
            for child in cn.children:
                if child.type == "catch_formal_parameter":
                    for pc in child.children:
                        if pc.type == "catch_type":
                            info["exception_type"] = self._get_node_text(pc, source=wrapped)
                        elif pc.type == "identifier":
                            info["variable_name"] = self._get_node_text(pc, source=wrapped)
                
                elif child.type == "block":
                    info["body_text"] = self._get_node_text(child, source=wrapped)
                    
                    # Extract assignments
                    for stmt in self._collect_nodes(child, "assignment_expression"):
                        target = ""
                        value = ""
                        for ac in stmt.children:
                            if ac.type == "identifier" and not target:
                                target = self._get_node_text(ac, source=wrapped)
                            elif ac.type == "=" :
                                pass
                            elif target:
                                value = self._get_node_text(ac, source=wrapped)
                        if target:
                            info["assignments"].append({"target": target, "value": value})
                    
                    # Extract throw statements
                    for tn in self._collect_nodes(child, "throw_statement"):
                        info["throw_statements"].append(self._parse_throw_node(tn, wrapped))
                    
                    # Extract field_access (ErrorCode.CONSTANT patterns)
                    for fa in self._collect_nodes(child, "field_access"):
                        obj_id = ""
                        field_id = ""
                        for fc in fa.children:
                            if fc.type == "identifier":
                                if not obj_id:
                                    obj_id = self._get_node_text(fc, source=wrapped)
                                else:
                                    field_id = self._get_node_text(fc, source=wrapped)
                        if obj_id and field_id:
                            info["field_accesses"].append({"object": obj_id, "field": field_id})
            
            results.append(info)
        
        return results

    def extract_method_invocations(self, body_source: str) -> list[dict]:
        """Extract all method invocations from a method body.
        
        Returns list of dicts with:
            - object: the receiver object (empty for unqualified calls)
            - method: the method name
            - args: list of argument texts
            - full_text: raw invocation text
        """
        if self._parser is None:
            return self._regex_method_invocations(body_source)
        tree, wrapped = self.parse_method_body(body_source)
        call_nodes = self._collect_nodes(tree.root_node, "method_invocation")
        
        results = []
        seen = set()  # Avoid duplicates from nested chains
        
        for cn in call_nodes:
            call_info = {"object": "", "method": "", "args": [], "full_text": ""}
            parts = []
            
            for c in cn.children:
                if c.type == "identifier":
                    parts.append(self._get_node_text(c, source=wrapped))
                elif c.type == "method_invocation":
                    # For chained calls, use the full text of the inner call as the object
                    parts.append(self._get_node_text(c, source=wrapped))
                elif c.type == "argument_list":
                    for arg in c.children:
                        if arg.type not in ("(", ")", ","):
                            call_info["args"].append(self._get_node_text(arg, source=wrapped))
            
            if len(parts) >= 2:
                call_info["object"] = parts[0]
                call_info["method"] = parts[1]
            elif len(parts) == 1:
                call_info["method"] = parts[0]
            
            call_info["full_text"] = self._get_node_text(cn, source=wrapped)
            
            # Deduplicate
            key = call_info["full_text"]
            if key not in seen:
                seen.add(key)
                results.append(call_info)
        
        return results

    def _get_node_text(self, node, source: str) -> str:
        """Get text content of a tree-sitter node."""
        # Tree-sitter uses byte offsets, so we need to work with bytes for multi-byte chars
        source_bytes = source.encode('utf-8')
        return source_bytes[node.start_byte:node.end_byte].decode('utf-8')

    def _parse_with_regex(self, path: Path, source: str) -> JavaClass:
        """Fallback regex-based parsing."""
        # Extract package
        package_match = re.search(r"package\s+([\w.]+)\s*;", source)
        package = package_match.group(1) if package_match else ""

        # Extract imports
        imports = re.findall(r"import\s+([\w.*]+)\s*;", source)

        # Extract class name and type
        class_match = re.search(
            r"(?:public\s+)?(?:abstract\s+)?(class|interface|enum)\s+(\w+)",
            source
        )
        class_name = class_match.group(2) if class_match else path.stem
        is_interface = bool(class_match and class_match.group(1) == "interface")
        is_enum = bool(class_match and class_match.group(1) == "enum")
        is_abstract = "abstract class" in source

        # Extract extends/implements
        extends_match = re.search(r"extends\s+(\w+)", source)
        extends = extends_match.group(1) if extends_match else None

        implements_match = re.search(r"implements\s+([\w,\s]+?)(?:\s*\{|$)", source)
        implements = []
        if implements_match:
            implements = [i.strip() for i in implements_match.group(1).split(",")]

        # Extract annotations (basic regex, fragile for multiline/nested parens)
        # Attempt to capture @Annotation(params)
        annotation_pattern = re.compile(r"(@\w+(?:\([^)]*\))?)")
        annotations = annotation_pattern.findall(source)
        # Filter annotations that look like they belong to class (before class def)
        # This is hard with regex on full source, so simplistic approach:
        # Just grab standard Spring ones for classification
        spring_annotations = []
        for ann in annotations:
             if any(x in ann for x in ("Service", "Component", "Repository", "Controller", "RestController")):
                 spring_annotations.append(ann)

        # Classify Spring type
        spring_type = self._classify_spring_type(spring_annotations)

        # Extract all private/protected/public fields (not just @Autowired)
        field_pattern = re.compile(
            r"(?:private|protected|public)\s+"
            r"(?:static\s+)?(?:final\s+)?"
            r"([\w<>,\s]+?)\s+"  # Type (including generics)
            r"(\w+)\s*(?:=|;)",   # Field name
            re.MULTILINE
        )
        fields = []
        for m in field_pattern.finditer(source):
            field_type = m.group(1).strip().split('<')[0]  # Remove generics
            field_name = m.group(2).strip()
            if field_type[0].isupper():  # Only classes, not primitives
                fields.append((field_name, field_type))

        # Extract @Autowired fields (supports generic types and multiline)
        autowired_pattern = re.compile(
            r"@Autowired\s+"
            r"(?:private|protected|public)?\s*"
            r"([\w<>,\s]+?)\s+"  # Type (including generics)
            r"(\w+)\s*;",
            re.MULTILINE | re.DOTALL
        )
        autowired_fields = []
        for m in autowired_pattern.finditer(source):
            field_type = m.group(1).strip().replace("\n", "").replace("  ", " ")
            field_name = m.group(2).strip()
            autowired_fields.append((field_name, field_type))

        # Extract public methods (simplified)
        methods = []
        # Modified pattern to try and capture annotations before method
        # Very limited regex support for method annotations compared to tree-sitter.
        # 반환 타입은 1단계 중첩 제네릭(ResponseEntity<Map<String, Object>>)과 배열을,
        # 파라미터 목록은 괄호 든 어노테이션(@RequestParam("q_text"))을 허용해야 한다 —
        # 이전 정규식은 둘 다에서 매치가 통째로 실패해 메서드 0개가 됐다.
        method_pattern = re.compile(
            r"((?:@\w+(?:\((?:[^()]|\([^()]*\))*\))?\s*)*)"  # Annotations group 1 (1-level nested parens)
            r"public\s+(?:static\s+)?(?:final\s+)?(?:synchronized\s+)?"
            r"([\w.]+(?:<(?:[^<>]|<[^<>]*>)*>)?(?:\[\])?)\s+"  # Return type (1-level nested generics)
            r"(\w+)\s*"
            r"\(((?:[^()]|\([^()]*\))*)\)",                    # Params group 4 (1-level nested parens)
            re.MULTILINE
        )

        def _brace_block_after(pos):
            """시그니처 끝(pos)부터 메서드 body 를 중괄호 짝맞춤으로 추출한다.

            throws 절은 건너뛰고, '{' 이전에 ';' 가 나오면(인터페이스/abstract) body 없음.
            문자열/주석 속 중괄호는 세지 않는 단순 매칭 — 폴백 수준에서 허용하는 근사치다.
            """
            i = pos
            while i < len(source) and source[i] not in "{;":
                i += 1
            if i >= len(source) or source[i] == ";":
                return "", pos
            depth = 0
            start = i
            while i < len(source):
                ch = source[i]
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        return source[start + 1:i], i
                i += 1
            return source[start + 1:], len(source)

        def _split_params(params_text):
            """최상위 콤마로 파라미터를 나눈다 (제네릭 <A, B>·어노테이션 괄호 속 콤마 보호)."""
            parts, depth, cur = [], 0, []
            for ch in params_text:
                if ch in "<(":
                    depth += 1
                elif ch in ">)":
                    depth -= 1
                if ch == "," and depth == 0:
                    parts.append("".join(cur).strip())
                    cur = []
                else:
                    cur.append(ch)
            tail = "".join(cur).strip()
            if tail:
                parts.append(tail)
            return [prt for prt in parts if prt]

        for match in method_pattern.finditer(source):
            ann_str = match.group(1)
            method_anns = [a.strip() for a in re.findall(r"@\w+(?:\((?:[^()]|\([^()]*\))*\))?", ann_str)]
            body, body_end = _brace_block_after(match.end())
            raw_params = _split_params(match.group(4))
            params_with_ann = []
            for raw in raw_params:
                no_ann = re.sub(r"@\w+(?:\((?:[^()]|\([^()]*\))*\))?\s*", "", raw).strip()
                tokens = no_ann.replace("...", " ").split()
                if len(tokens) >= 2:
                    params_with_ann.append({
                        "name": tokens[-1],
                        "type": " ".join(t for t in tokens[:-1] if t != "final"),
                        "annotations": re.findall(r"@\w+(?:\((?:[^()]|\([^()]*\))*\))?", raw),
                    })

            methods.append(JavaMethod(
                name=match.group(3),
                return_type=match.group(2),
                parameters=raw_params,
                modifiers=["public"],
                is_public=True,
                start_line=source[:match.start()].count("\n") + 1,
                end_line=source[:body_end].count("\n") + 1,
                body=body,
                annotations=method_anns,
                parameters_with_annotations=params_with_ann
            ))

        return JavaClass(
            name=class_name,
            package=package,
            path=path,
            imports=imports,
            methods=methods,
            is_interface=is_interface,
            is_abstract=is_abstract,
            is_enum=is_enum,
            extends=extends,
            implements=implements,
            source_code=source,
            # Spring annotation support
            spring_type=spring_type,
            autowired_fields=autowired_fields,
            fields=fields,
            annotations=spring_annotations,
        )

    def get_superclass_imports(self, java_class: JavaClass, src_root: Path) -> list[str]:
        """
        Get imports from superclass hierarchy (ASTER paper approach).
        
        Args:
            java_class: The class to get superclass imports for
            src_root: Root directory for source files
            
        Returns:
            List of imports from all superclasses
        """
        all_imports = []
        visited = set()
        
        def collect_imports(cls: JavaClass):
            if not cls.extends or cls.extends in visited:
                return
            visited.add(cls.extends)
            
            # Find parent class file
            parent_fqn = None
            for imp in cls.imports:
                if imp.endswith(f".{cls.extends}"):
                    parent_fqn = imp
                    break
            
            # If not in imports, assume same package
            if not parent_fqn:
                parent_fqn = f"{cls.package}.{cls.extends}" if cls.package else cls.extends
            
            # Convert to path and parse
            parent_path = src_root / (parent_fqn.replace('.', '/') + '.java')
            if parent_path.exists():
                try:
                    parent_class = self.parse_file(parent_path)
                    all_imports.extend(parent_class.imports)
                    # Recurse for parent's parent
                    collect_imports(parent_class)
                except Exception:
                    pass
        
        collect_imports(java_class)
        return list(set(all_imports))

    def get_superclass_source(self, java_class: JavaClass, src_root: Path) -> Optional[str]:
        """Get source code of immediate superclass."""
        if not java_class.extends:
            return None
        
        # Find parent class file
        parent_fqn = None
        for imp in java_class.imports:
            if imp.endswith(f".{java_class.extends}"):
                parent_fqn = imp
                break
        
        if not parent_fqn:
            parent_fqn = f"{java_class.package}.{java_class.extends}" if java_class.package else java_class.extends
        
        parent_path = src_root / (parent_fqn.replace('.', '/') + '.java')
        if parent_path.exists():
            return parent_path.read_text()
        return None

    def find_public_entry_point(self, java_class: JavaClass, focal_method: str, src_root: Path) -> Optional[str]:
        """Find public method in superclass that calls the focal method (template method pattern)."""
        if not java_class.extends:
            return None
        
        superclass_src = self.get_superclass_source(java_class, src_root)
        if not superclass_src:
            return None
        
        # Parse superclass
        parent_fqn = None
        for imp in java_class.imports:
            if imp.endswith(f".{java_class.extends}"):
                parent_fqn = imp
                break
        if not parent_fqn:
            parent_fqn = f"{java_class.package}.{java_class.extends}" if java_class.package else java_class.extends
        
        parent_path = src_root / (parent_fqn.replace('.', '/') + '.java')
        if not parent_path.exists():
            return None
        
        parent_class = self.parse_file(parent_path)
        lines = superclass_src.split('\n')
        
        for method in parent_class.methods:
            if method.is_public and method.name != focal_method:
                # Check if this method calls the focal method
                method_lines = lines[method.start_line-1:method.end_line]
                method_body = '\n'.join(method_lines)
                if f"{focal_method}(" in method_body:
                    params = ', '.join(method.parameters)
                    return f"{method.return_type} {method.name}({params})"
        return None

    def get_inherited_concrete_methods(
        self, java_class: JavaClass, src_root: Path
    ) -> list[JavaMethod]:
        """
        ASTER Section III: Include inherited method implementations
        from abstract superclass in testing scope.

        Returns concrete (non-abstract) public methods from the abstract
        superclass that should be tested through the concrete child class.

        Only processes abstract superclasses. If the parent is concrete,
        returns empty list (concrete parents' methods are their own responsibility).

        Args:
            java_class: The concrete child class
            src_root: Source root for resolving parent class file

        Returns:
            List of JavaMethod for concrete inherited methods
        """
        if not java_class.extends:
            return []

        # Get parent source
        parent_source = self.get_superclass_source(java_class, src_root)
        if not parent_source:
            return []

        # Resolve parent class file path
        parent_fqn = None
        for imp in java_class.imports:
            if imp.endswith(f".{java_class.extends}"):
                parent_fqn = imp
                break
        if not parent_fqn:
            parent_fqn = f"{java_class.package}.{java_class.extends}" if java_class.package else java_class.extends

        parent_path = src_root / (parent_fqn.replace('.', '/') + '.java')
        if not parent_path.exists():
            return []

        # Parse parent class
        parent_class = self.parse_file(parent_path)

        # Only proceed for abstract parents
        if not parent_class.is_abstract:
            return []

        # Collect overridden method names from child
        overridden_names = {m.name for m in java_class.methods}

        inherited = []
        for method in parent_class.methods:
            # Skip non-public methods
            if not method.is_public:
                continue
            # Skip constructors
            if method.name == parent_class.name:
                continue
            # Skip abstract methods (no body to test)
            if 'abstract' in method.modifiers:
                continue
            # Skip if method has no body (interface-like)
            if not method.body or not method.body.strip():
                continue
            # Skip simple getters/setters
            if method.name.startswith("get") or method.name.startswith("set"):
                if method.body and len(method.body.strip().split('\n')) <= 2:
                    continue
            # Skip if overridden in child (child version takes precedence)
            if method.name in overridden_names:
                continue

            inherited.append(method)
            debug(f"Found inherited concrete method: {parent_class.name}.{method.name}() -> testable in {java_class.name}")

        return inherited


def has_risky_static_call(method: JavaMethod, java_class: JavaClass) -> tuple[bool, list[str]]:
    """Check if method body contains risky (non-standard) static method calls.
    
    Returns:
        (has_risky, risky_classes): Tuple of bool and list of risky class names with FQCNs
    """
    if not method.body:
        return False, []
    
    # Extract static calls: ClassName.methodName(
    pattern = r'\b([A-Z][a-zA-Z0-9]*)\.[a-z][a-zA-Z0-9]*\s*\('
    matches = set(re.findall(pattern, method.body))
    # Filter enum constants (ALL_CAPS)
    static_calls = [m for m in matches if not m.isupper() and '_' not in m]
    
    risky = []
    for class_name in static_calls:
        # Resolve to FQCN
        fqcn = None
        for imp in java_class.imports:
            if imp.endswith('.' + class_name):
                fqcn = imp
                break
        if not fqcn:
            if class_name in JAVA_LANG_CLASSES:
                fqcn = f'java.lang.{class_name}'
            else:
                fqcn = f'{java_class.package}.{class_name}'
        
        if not fqcn.startswith(SAFE_STATIC_PREFIXES):
            risky.append(f"{class_name} ({fqcn})")
    
    return len(risky) > 0, risky
