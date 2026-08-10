#!/usr/bin/env python3
"""
assess-mutation: 소스 수준 뮤테이션 엔진

Java 소스에서 "고위험 결함"에 해당하는 뮤턴트 후보를 생성한다.
tree-sitter가 있으면 AST 기반으로 정확한 바이트 범위를 얻고,
없으면 축소된 연산자 집합만 정규식으로 생성한다(폴백).

주입은 라인 단위가 아니라 **바이트 범위 치환**으로 수행한다.
한 줄에 여러 뮤턴트 지점이 있어도 서로 어긋나지 않는다.

설계 근거: docs/design/mutation-score-gate.md 4절
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    import tree_sitter_java as tsjava
    from tree_sitter import Language, Parser
    TREE_SITTER_AVAILABLE = True
except ImportError:  # pragma: no cover - 환경 의존
    TREE_SITTER_AVAILABLE = False


# ─────────────────────────────────────────────
# 연산자 정의
# ─────────────────────────────────────────────

# 가중치가 클수록 "실제 사고로 이어지는 결함"에 가깝다.
# 근거: 4개 프로젝트 독립 감사에서 실제로 검출되지 않았던 결함 유형
OPERATOR_WEIGHTS = {
    "REMOVE_CALL": 10,        # Kafka 이벤트 발행 제거 / SMS 발송 제거
    "RETURN_TRUE": 9,         # JWT validateToken() -> return true (인증 우회)
    "SWITCH_COLLAPSE": 9,     # 재고 이행모드 switch 전체 삭제
    "CONDITION_FALSE": 8,     # 유효성 검증 가드 무력화
    "NEGATE_CONDITIONAL": 7,  # 비교 연산자 반전
    "REMOVE_SWITCH_CASE": 7,  # case 본문 제거
    "RETURN_FALSE": 6,        # 인가 always-deny
    "RETURN_NULL": 4,         # 응답 본문 미검증
    "MATH": 3,                # 금액/수량 계산 미검증
}

ALL_OPERATORS = tuple(OPERATOR_WEIGHTS.keys())

# 이 가중치 이상이면 "최고 위험" — 표본에서 우대하고, 생존 시 게이트를 FAIL시킨다.
HIGH_RISK_WEIGHT = 9

# 정규식 폴백에서 생성 가능한 연산자 (AST 없이 안전하게 다룰 수 있는 것만)
FALLBACK_OPERATORS = ("REMOVE_CALL", "RETURN_TRUE", "RETURN_FALSE", "NEGATE_CONDITIONAL")

# SURVIVED 시 사용자에게 주는 보강 힌트
SURVIVAL_HINTS = {
    "REMOVE_CALL": "이 호출의 부수효과(DB 행 변화, 외부 요청, 이벤트 발행)를 단언하는 테스트가 없다. "
                   "WireMock verify() 또는 DB 조회 단언을 추가하라.",
    "RETURN_TRUE": "이 메서드가 항상 true를 반환해도 아무 테스트가 실패하지 않는다. "
                   "false를 반환해야 하는 입력(잘못된 토큰/권한 없음)에 대한 errorPath_ 테스트를 추가하라.",
    "RETURN_FALSE": "항상 false를 반환해도 통과한다. 성공 경로를 단언하는 happyPath_ 테스트를 확인하라.",
    "SWITCH_COLLAPSE": "switch 전체가 사라져도 통과한다. 각 분기별 결과를 구분해서 단언하는 테스트를 추가하라.",
    "REMOVE_SWITCH_CASE": "이 case의 동작이 사라져도 통과한다. 해당 분기를 타는 입력과 그 결과를 단언하라.",
    "CONDITION_FALSE": "이 가드가 없어져도 통과한다. 가드에 걸려야 하는 입력에 대한 invalidInput_ 테스트를 추가하라.",
    "NEGATE_CONDITIONAL": "조건을 반전해도 통과한다. 조건의 양쪽(참/거짓)을 모두 태우는 테스트가 필요하다.",
    "RETURN_NULL": "반환값이 null이 되어도 통과한다. 응답 본문 필드를 단언하라.",
    "MATH": "계산식을 바꿔도 통과한다. 계산 결과값을 단언하라.",
}

_NEGATE_MAP = {
    "==": "!=",
    "!=": "==",
    "<": ">=",
    ">=": "<",
    ">": "<=",
    "<=": ">",
}

_MATH_MAP = {
    "+": "-",
    "-": "+",
    "*": "/",
    "/": "*",
    "%": "*",
}

_PRIMITIVE_TYPES = frozenset({
    "void", "boolean", "byte", "short", "int", "long", "char", "float", "double",
})


# ─────────────────────────────────────────────
# 데이터 모델
# ─────────────────────────────────────────────

class MutationTargetNotFound(Exception):
    """지정한 메서드를 소스에서 찾지 못했다. 조용히 파일 전체를 대상으로 삼지 않는다."""


@dataclass
class Mutant:
    """단일 뮤턴트. 바이트 범위 [start_byte, end_byte)를 replacement로 치환한다."""
    operator: str
    file: str
    line: int          # 1-based
    column: int        # 1-based
    start_byte: int
    end_byte: int
    original: str
    replacement: str
    description: str
    weight: int
    method: str = ""
    id: str = ""

    def to_dict(self) -> Dict:
        return {
            "id": self.id,
            "operator": self.operator,
            "file": self.file,
            "method": self.method,
            "line": self.line,
            "column": self.column,
            "start_byte": self.start_byte,
            "end_byte": self.end_byte,
            "original": self.original,
            "replacement": self.replacement,
            "description": self.description,
            "weight": self.weight,
        }

    @staticmethod
    def from_dict(d: Dict) -> "Mutant":
        return Mutant(
            id=d.get("id", ""),
            operator=d["operator"],
            file=d["file"],
            method=d.get("method", ""),
            line=d["line"],
            column=d.get("column", 1),
            start_byte=d["start_byte"],
            end_byte=d["end_byte"],
            original=d.get("original", ""),
            replacement=d["replacement"],
            description=d.get("description", ""),
            weight=d.get("weight", 0),
        )


# ─────────────────────────────────────────────
# tree-sitter 유틸
# ─────────────────────────────────────────────

def _make_parser():
    if not TREE_SITTER_AVAILABLE:
        return None
    return Parser(Language(tsjava.language()))


def _text(source: bytes, node) -> str:
    return source[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _walk(node):
    """노드 서브트리 전위 순회."""
    yield node
    for child in node.children:
        for n in _walk(child):
            yield n


def _find_methods(root, source: bytes):
    """(method_node, method_name, return_type) 목록."""
    out = []
    for node in _walk(root):
        if node.type not in ("method_declaration", "constructor_declaration"):
            continue
        name_node = node.child_by_field_name("name")
        type_node = node.child_by_field_name("type")
        name = _text(source, name_node) if name_node else ""
        rtype = _text(source, type_node) if type_node else "void"
        out.append((node, name, rtype))
    return out


def _enclosing_method(methods, node) -> Tuple[str, str]:
    """노드를 감싸는 가장 안쪽 메서드의 (이름, 반환타입)."""
    best = ("", "void")
    best_span = None
    for m_node, name, rtype in methods:
        if m_node.start_byte <= node.start_byte and node.end_byte <= m_node.end_byte:
            span = m_node.end_byte - m_node.start_byte
            if best_span is None or span < best_span:
                best_span = span
                best = (name, rtype)
    return best


def _has_descendant_type(node, type_name: str) -> bool:
    for n in _walk(node):
        if n.type == type_name:
            return True
    return False


def _short(s: str, limit: int = 80) -> str:
    s = " ".join(s.split())
    return s if len(s) <= limit else s[:limit - 3] + "..."


# ─────────────────────────────────────────────
# 뮤턴트 생성 (AST)
# ─────────────────────────────────────────────

def _gen_ast(source: bytes, file_path: str, method_name: Optional[str],
             operators: Tuple[str, ...]) -> List[Mutant]:
    parser = _make_parser()
    tree = parser.parse(source)
    root = tree.root_node
    methods = _find_methods(root, source)

    if method_name:
        scopes = [m for m in methods if m[1] == method_name]
        if not scopes:
            available = sorted({m[1] for m in methods if m[1]})
            raise MutationTargetNotFound(
                "메서드를 찾지 못했습니다: {} (파일: {})\n"
                "   이 파일의 메서드: {}".format(
                    method_name, file_path, ", ".join(available) or "(없음)"))
    else:
        scopes = methods

    mutants: List[Mutant] = []
    seen = set()

    def add(node, operator: str, replacement: str, description: str,
            enclosing: Tuple[str, str], start_byte=None, end_byte=None):
        if operator not in operators:
            return
        sb = node.start_byte if start_byte is None else start_byte
        eb = node.end_byte if end_byte is None else end_byte
        key = (operator, sb, eb)
        if key in seen:
            return
        seen.add(key)
        mutants.append(Mutant(
            operator=operator,
            file=file_path,
            method=enclosing[0],
            line=node.start_point[0] + 1,
            column=node.start_point[1] + 1,
            start_byte=sb,
            end_byte=eb,
            original=source[sb:eb].decode("utf-8", errors="replace"),
            replacement=replacement,
            description=description,
            weight=OPERATOR_WEIGHTS[operator],
        ))

    for scope_node, _scope_name, _scope_type in scopes:
        body = scope_node.child_by_field_name("body")
        if body is None:
            continue

        for node in _walk(body):
            enclosing = _enclosing_method(methods, node)

            # ── REMOVE_CALL: 반환값을 쓰지 않는 호출문 삭제
            if node.type == "expression_statement":
                named = [c for c in node.children if c.is_named]
                if len(named) == 1 and named[0].type == "method_invocation":
                    call = named[0]
                    call_name_node = call.child_by_field_name("name")
                    call_name = _text(source, call_name_node) if call_name_node else "?"
                    add(node, "REMOVE_CALL", ";",
                        "호출문 삭제: {}".format(_short(_text(source, call))),
                        enclosing)
                    del call_name  # 설명에는 전체 호출식을 쓴다

            # ── if 가드 무력화 / 조건 반전
            elif node.type == "if_statement":
                cond = node.child_by_field_name("condition")
                if cond is not None:
                    inner = [c for c in cond.children if c.is_named]
                    inner_text = _text(source, inner[0]) if inner else ""
                    if inner_text.strip() not in ("true", "false"):
                        add(cond, "CONDITION_FALSE", "(false)",
                            "if 가드 무력화: if ({}) -> if (false)".format(_short(inner_text, 60)),
                            enclosing)

            # ── return 치환
            elif node.type == "return_statement":
                rtype = enclosing[1]
                expr = [c for c in node.children if c.is_named]
                expr_text = _text(source, expr[0]).strip() if expr else ""
                if not expr_text:
                    pass  # return; (void)
                elif rtype in ("boolean", "Boolean"):
                    if expr_text != "true":
                        add(node, "RETURN_TRUE", "return true;",
                            "boolean 반환 강제: return {} -> return true".format(_short(expr_text, 50)),
                            enclosing)
                    if expr_text != "false":
                        add(node, "RETURN_FALSE", "return false;",
                            "boolean 반환 강제: return {} -> return false".format(_short(expr_text, 50)),
                            enclosing)
                elif rtype not in _PRIMITIVE_TYPES and expr_text != "null":
                    add(node, "RETURN_NULL", "return null;",
                        "참조형 반환 무력화: return {} -> return null".format(_short(expr_text, 50)),
                        enclosing)

            # ── 비교/산술 연산자 치환
            elif node.type == "binary_expression":
                op_node = node.child_by_field_name("operator")
                if op_node is None:
                    continue
                op = _text(source, op_node)
                if op in _NEGATE_MAP:
                    add(op_node, "NEGATE_CONDITIONAL", _NEGATE_MAP[op],
                        "비교 연산자 반전: {} -> {} (line {})".format(op, _NEGATE_MAP[op],
                                                                node.start_point[0] + 1),
                        enclosing)
                elif op in _MATH_MAP:
                    # 문자열 연결(+)은 타입 오류를 유발하므로 제외
                    if op == "+" and _has_descendant_type(node, "string_literal"):
                        continue
                    add(op_node, "MATH", _MATH_MAP[op],
                        "산술 연산자 치환: {} -> {}".format(op, _MATH_MAP[op]),
                        enclosing)

            # ── switch 전체 삭제 / case 본문 제거
            elif node.type in ("switch_expression", "switch_statement"):
                if _is_statement_position(node):
                    add(node, "SWITCH_COLLAPSE", ";",
                        "switch 전체 삭제: switch ({})".format(
                            _short(_switch_selector(source, node), 40)),
                        enclosing)

            elif node.type == "switch_block_statement_group":
                stmts = [c for c in node.children if c.is_named and c.type != "switch_label"]
                if stmts:
                    sb = stmts[0].start_byte
                    eb = stmts[-1].end_byte
                    label = _first_label(source, node)
                    add(node, "REMOVE_SWITCH_CASE", "break;",
                        "case 본문 제거: {}".format(_short(label, 40)),
                        enclosing, start_byte=sb, end_byte=eb)

            elif node.type == "switch_rule":
                rule_body = None
                for c in node.children:
                    if c.is_named and c.type != "switch_label":
                        rule_body = c
                if rule_body is not None and rule_body.type in ("block", "expression_statement"):
                    label = _first_label(source, node)
                    add(rule_body, "REMOVE_SWITCH_CASE", "{}",
                        "case 본문 제거: {}".format(_short(label, 40)),
                        enclosing)

    return mutants


def _is_statement_position(node) -> bool:
    """switch 노드가 (값이 아니라) 문장 위치에 있는지."""
    parent = node.parent
    if parent is None:
        return False
    return parent.type in ("block", "constructor_body", "program", "switch_block_statement_group")


def _switch_selector(source: bytes, node) -> str:
    cond = node.child_by_field_name("condition")
    return _text(source, cond) if cond is not None else "?"


def _first_label(source: bytes, node) -> str:
    for c in node.children:
        if c.type == "switch_label":
            return _text(source, c)
    return "case"


# ─────────────────────────────────────────────
# 뮤턴트 생성 (정규식 폴백)
# ─────────────────────────────────────────────

# 점(.)을 0개 이상 허용한다 — `writeAudit(phone, x);` 같은 지역 메서드 직접 호출도
# REMOVE_CALL 대상이다. (`+` 를 쓰면 수신자가 있는 호출만 잡혀 적용 범위가 좁아진다)
_RE_CALL_STMT = re.compile(
    r"^[ \t]*(?!return\b|throw\b|new\b|if\b|for\b|while\b|switch\b|catch\b|do\b|else\b"
    r"|assert\b|synchronized\b|case\b|default\b)"
    r"([A-Za-z_$][\w$]*(?:\s*\.\s*[A-Za-z_$][\w$]*)*\s*\([^;{}]*\))\s*;",
    re.MULTILINE,
)
_RE_RETURN = re.compile(r"^[ \t]*return\s+([^;]+);", re.MULTILINE)
_RE_CMP = re.compile(r"(==|!=|<=|>=|<|>)")


def _gen_regex(source: bytes, file_path: str, method_name: Optional[str],
               operators: Tuple[str, ...]) -> List[Mutant]:
    """tree-sitter 미설치 환경용 축소 폴백. 메서드 범위는 중괄호 균형으로 근사한다."""
    text = source.decode("utf-8", errors="replace")
    span = _approx_method_range(text, method_name)
    if span is None:
        # 파일 전체로 폴백하면 무관한 메서드가 변형되고 그 결과가 대상 메서드의
        # 점수로 보고된다. 조용한 오답보다 명시적 실패가 낫다.
        raise MutationTargetNotFound(
            "메서드를 찾지 못했습니다: {} (파일: {})\n"
            "   정규식 폴백은 일부 선언 형식(제네릭·애노테이션 다중 라인 등)을 인식하지 못합니다.\n"
            "   tree-sitter-java 를 설치하면 정확한 AST 분석을 사용합니다.".format(
                method_name, file_path))
    lo, hi = span
    mutants: List[Mutant] = []

    def line_col(pos: int) -> Tuple[int, int]:
        head = text[:pos]
        line = head.count("\n") + 1
        col = pos - (head.rfind("\n") + 1) + 1
        return line, col

    def add(operator, start, end, replacement, description):
        if operator not in operators:
            return
        line, col = line_col(start)
        mutants.append(Mutant(
            operator=operator, file=file_path, method=method_name or "",
            line=line, column=col,
            start_byte=len(text[:start].encode("utf-8")),
            end_byte=len(text[:end].encode("utf-8")),
            original=text[start:end], replacement=replacement,
            description=description, weight=OPERATOR_WEIGHTS[operator],
        ))

    for m in _RE_CALL_STMT.finditer(text):
        if not (lo <= m.start() < hi):
            continue
        add("REMOVE_CALL", m.start(1), m.end(0), ";",
            "호출문 삭제: {}".format(_short(m.group(1))))

    # RETURN_TRUE 는 boolean 반환 메서드에만 유효하다. AST가 없으면 반환 타입을
    # 신뢰성 있게 알 수 없으므로, 선언부에서 boolean을 확인할 수 있을 때만 생성한다.
    # (확인 없이 만들면 컴파일 불가 뮤턴트만 양산한다)
    if method_name and _regex_returns_boolean(text, method_name):
        for m in _RE_RETURN.finditer(text):
            if not (lo <= m.start() < hi):
                continue
            expr = m.group(1).strip()
            if expr in ("true", "false", "null"):
                continue
            add("RETURN_TRUE", m.start(0) + len(m.group(0)) - len(m.group(0).lstrip()), m.end(0),
                "return true;", "boolean 반환 강제: return {} -> return true".format(_short(expr, 50)))

    for m in _RE_CMP.finditer(text):
        if not (lo <= m.start() < hi):
            continue
        op = m.group(1)
        if op not in _NEGATE_MAP:
            continue
        add("NEGATE_CONDITIONAL", m.start(1), m.end(1), _NEGATE_MAP[op],
            "비교 연산자 반전: {} -> {}".format(op, _NEGATE_MAP[op]))

    return mutants


def _regex_returns_boolean(text: str, method_name: str) -> bool:
    """정규식 폴백용: 메서드 선언부에 boolean 반환 타입이 있는지."""
    m = re.search(
        r"\b(?:boolean|Boolean)\s+" + re.escape(method_name) + r"\s*\(", text)
    return m is not None


def _approx_method_range(text: str, method_name: Optional[str]):
    """메서드 본문의 (시작, 끝) 오프셋. 찾지 못하면 None (파일 전체로 폴백하지 않는다)."""
    if not method_name:
        return 0, len(text)
    m = re.search(r"\b" + re.escape(method_name) + r"\s*\([^)]*\)\s*(?:throws[^{]*)?\{", text)
    if not m:
        return None
    start = m.end() - 1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return start, i + 1
    return start, len(text)


# ─────────────────────────────────────────────
# 공개 API
# ─────────────────────────────────────────────

def generate_mutants(path: Path, method_name: Optional[str] = None,
                     operators: Optional[Tuple[str, ...]] = None) -> Tuple[List[Mutant], str]:
    """뮤턴트 후보 전체를 생성한다.

    Returns:
        (mutants, engine)  engine은 "tree-sitter" 또는 "regex-fallback"
    """
    source = path.read_bytes()
    ops = tuple(operators) if operators else ALL_OPERATORS

    if TREE_SITTER_AVAILABLE:
        return _gen_ast(source, str(path), method_name, ops), "tree-sitter"

    fallback_ops = tuple(o for o in ops if o in FALLBACK_OPERATORS)
    return _gen_regex(source, str(path), method_name, fallback_ops), "regex-fallback"


def select_mutants(mutants: List[Mutant], max_count: int,
                   exclude: Optional[List[str]] = None) -> List[Mutant]:
    """가중치 내림차순 + 연산자 라운드로빈으로 결정론적 샘플링.

    라운드로빈을 쓰는 이유: 가중치만으로 자르면 REMOVE_CALL 하나가 표본을
    독점해 다른 실패 유형을 전혀 보지 못한다.
    """
    exclude = exclude or []
    excl_ops = {e for e in exclude if e in OPERATOR_WEIGHTS}
    excl_loc = set()
    for e in exclude:
        if ":" in e:
            op, _, ln = e.partition(":")
            if ln.isdigit():
                excl_loc.add((op, int(ln)))

    pool = [m for m in mutants
            if m.operator not in excl_ops and (m.operator, m.line) not in excl_loc]

    buckets: Dict[str, List[Mutant]] = {}
    for m in sorted(pool, key=lambda x: (-x.weight, x.line, x.start_byte)):
        buckets.setdefault(m.operator, []).append(m)

    order = sorted(buckets.keys(), key=lambda op: (-OPERATOR_WEIGHTS[op], op))
    selected: List[Mutant] = []
    while len(selected) < max_count:
        progressed = False
        for op in order:
            # 최고 위험 연산자는 라운드당 2개씩 뽑는다. 1개씩만 뽑으면
            # 표본이 과도하게 분산되어 정작 중요한 유형을 1건씩만 보게 된다.
            quota = 2 if OPERATOR_WEIGHTS[op] >= HIGH_RISK_WEIGHT else 1
            for _ in range(quota):
                if not buckets[op]:
                    break
                selected.append(buckets[op].pop(0))
                progressed = True
                if len(selected) >= max_count:
                    break
            if len(selected) >= max_count:
                break
        if not progressed:
            break

    selected.sort(key=lambda x: (-x.weight, x.line, x.start_byte))
    for i, m in enumerate(selected, start=1):
        m.id = "M{:02d}".format(i)
    return selected


def apply_mutant(source: bytes, mutant: Mutant) -> bytes:
    """원본 바이트에 뮤턴트를 적용한 새 바이트를 반환한다(원본 불변)."""
    return (source[:mutant.start_byte]
            + mutant.replacement.encode("utf-8")
            + source[mutant.end_byte:])


def survival_hint(operator: str) -> str:
    return SURVIVAL_HINTS.get(operator, "이 뮤턴트를 죽이는 단언을 추가하라.")
