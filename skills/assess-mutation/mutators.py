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

import hashlib
import math
import re
from dataclasses import dataclass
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
    "REMOVE_CALL_ASSIGN": 10, # 대입문 RHS 호출 제거 (repository.save(x) 부수효과 삭제)
    "RETURN_TRUE": 9,         # JWT validateToken() -> return true (인증 우회)
    "SWITCH_COLLAPSE": 9,     # 재고 이행모드 switch 전체 삭제
    "REMOVE_ANNOTATION": 9,   # @Transactional / @Valid / @PreAuthorize 제거
    "CONDITION_FALSE": 8,     # 유효성 검증 가드 무력화
    "NEGATE_CONDITIONAL": 7,  # 비교 연산자 반전
    "REMOVE_SWITCH_CASE": 7,  # case 본문 제거
    "BOUNDARY": 7,            # 경계 이동 (< ↔ <=) — off-by-one
    "RETURN_FALSE": 6,        # 인가 always-deny
    "SWAP_ARGS": 6,           # 인접 인자 스왑
    "SWAP_STATEMENTS": 6,     # 인접 문장 순서 교환 (dual-write 순서) — 옵트인
    "LITERAL": 5,             # 리터럴/상수 변조
    "RETURN_NULL": 4,         # 응답 본문 미검증
    "MATH": 3,                # 금액/수량 계산 미검증
}

ALL_OPERATORS = tuple(OPERATOR_WEIGHTS.keys())

# 기본 표본에서 제외하고 --operators 로 명시할 때만 쓰는 연산자.
#
# 근거(A5 설계 판단): 인접 문장 순서 교환은 두 문장이 서로 독립이면 관측 가능한
# 차이가 없는 **등가 뮤턴트**가 되기 쉽다. 등가 뮤턴트는 반드시 SURVIVED 로 남아
# "테스터가 고칠 수 없는 FAIL"을 만든다. 그래서 dual-write(예: DB 저장 → 이벤트
# 발행) 순서를 의도적으로 감사할 때만 --operators SWAP_STATEMENTS 로 켠다.
OPT_IN_OPERATORS = ("SWAP_STATEMENTS",)

DEFAULT_OPERATORS = tuple(o for o in ALL_OPERATORS if o not in OPT_IN_OPERATORS)

# 이 가중치 이상이면 "최고 위험" — 표본에서 우대하고, 생존 시 게이트를 FAIL시킨다.
HIGH_RISK_WEIGHT = 9

# 이보다 분모가 작으면 게이트 신호로 쓰지 않는다 (UNDETERMINED).
MIN_DENOMINATOR = 3

# 정규식 폴백에서 생성 가능한 연산자 (AST 없이 안전하게 다룰 수 있는 것만).
# BOUNDARY 를 넣지 않는 이유: 폴백은 제네릭 타입의 `<`/`>` 를 비교 연산자와
# 구분하지 못한다. NEGATE_CONDITIONAL 이 이미 그 노이즈를 안고 있으므로 같은
# 종류의 후보를 두 배로 늘리지 않는다.
FALLBACK_OPERATORS = ("REMOVE_CALL", "RETURN_TRUE", "RETURN_FALSE",
                      "NEGATE_CONDITIONAL", "REMOVE_ANNOTATION")

# ── A8: "이 뮤턴트를 죽이려면 어떤 종류의 단언이 필요한가" 로 연산자를 분류한다.
#
# 표본을 가중치만으로 뽑으면 후보가 압도적으로 많은 한 연산자(실측: RETURN_NULL
# 60%)가 표본을 독점한다. RETURN_NULL 은 "상태코드 한 줄"만 단언해도 죽는
# 저변별력 뮤턴트라, 그 표본으로 얻은 100% 는 "부수효과·계약을 단언한다"는 증거가
# 전혀 되지 못한다. 그래서 샘플링은 연산자가 아니라 **필요한 단언의 종류**를
# 단위로 균등 배분한다.
OPERATOR_ASSERTION_CLASS = {
    "REMOVE_CALL": "side_effect",
    "REMOVE_CALL_ASSIGN": "side_effect",
    "SWAP_STATEMENTS": "side_effect",
    "RETURN_TRUE": "status",
    "RETURN_FALSE": "status",
    "CONDITION_FALSE": "status",
    "NEGATE_CONDITIONAL": "status",
    "BOUNDARY": "status",
    "REMOVE_ANNOTATION": "contract",
    "SWITCH_COLLAPSE": "body",
    "REMOVE_SWITCH_CASE": "body",
    "RETURN_NULL": "body",
    "LITERAL": "body",
    "MATH": "body",
    "SWAP_ARGS": "body",
}

ASSERTION_CLASS_LABELS = {
    "side_effect": "DB 부수효과·외부 호출·이벤트 발행 단언",
    "status": "상태코드/분기 단언",
    "body": "응답 본문 필드·계산값 단언",
    "contract": "계약·보안 어노테이션(트랜잭션/검증/인가) 단언",
}


def assertion_class(operator: str) -> str:
    return OPERATOR_ASSERTION_CLASS.get(operator, "body")


# ── REMOVE_ANNOTATION 대상 화이트리스트 (단순명 → 가중치)
#
# 화이트리스트로 제한하는 이유: @Override/@FunctionalInterface 처럼 제거해도
# 행위가 같은(=등가) 어노테이션이나, 제거하면 컴파일이 깨지는 어노테이션을
# 후보로 만들면 표본만 낭비된다. 여기 있는 것은 전부 "제거되면 관측 가능한
# 행위(트랜잭션 경계·검증·인가·캐시)가 사라지는" 것들이다.
BEHAVIORAL_ANNOTATIONS = {
    # 트랜잭션 경계 — 제거 시 dual-write 롤백이 사라진다 (community 실측 생존 사례)
    "Transactional": 9,
    "Modifying": 8,
    # 인가 — 제거 시 인증 우회 (petclinic 실측 생존 사례와 같은 계열)
    "PreAuthorize": 9,
    "PostAuthorize": 9,
    "Secured": 9,
    "RolesAllowed": 9,
    "DenyAll": 9,
    # Bean Validation — 제거 시 invalidInput 경로가 통째로 사라진다
    "Valid": 8,
    "Validated": 8,
    "NotNull": 8,
    "NotBlank": 8,
    "NotEmpty": 8,
    "Size": 8,
    "Min": 8,
    "Max": 8,
    "Positive": 8,
    "PositiveOrZero": 8,
    "Negative": 8,
    "NegativeOrZero": 8,
    "Email": 8,
    "Pattern": 8,
    "Past": 8,
    "Future": 8,
    "Digits": 8,
    "AssertTrue": 8,
    "AssertFalse": 8,
    # 그 외 행위 어노테이션
    "Cacheable": 7,
    "CachePut": 7,
    "CacheEvict": 7,
    "Async": 7,
    "Retryable": 7,
    "Scheduled": 7,
}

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
    "REMOVE_CALL_ASSIGN": "대입문 오른쪽 호출이 사라지고 인자가 그대로 통과해도 검출되지 않는다. "
                          "이 호출의 영속화/변환 결과(DB 행, 생성된 ID, 응답 필드)를 단언하라.",
    "REMOVE_ANNOTATION": "이 어노테이션이 없어져도 통과한다. 트랜잭션 롤백·Bean Validation 400·"
                         "인가 403 처럼 어노테이션이 만드는 행위를 직접 단언하는 테스트를 추가하라.",
    "SWAP_STATEMENTS": "인접한 두 문장의 실행 순서를 바꿔도 통과한다. 순서가 관측 가능하다면 "
                       "(dual-write, 이벤트 발행 시점) 그 순서를 단언하고, 관측 불가하면 "
                       "--exclude 로 등가 뮤턴트임을 기록하라.",
    "LITERAL": "리터럴 값을 바꿔도 통과한다. 그 값이 흘러가는 응답 필드·상태코드·저장 값을 단언하라.",
    "SWAP_ARGS": "인자 순서를 바꿔도 통과한다. 각 인자가 어디로 흘러가는지(응답 필드, 저장 컬럼)를 "
                 "서로 구분되는 값으로 단언하라.",
    "BOUNDARY": "경계를 한 칸 옮겨도 통과한다. 경계 동치(<= 의 == 지점) 입력을 쓰는 테스트를 추가하라.",
}

_NEGATE_MAP = {
    "==": "!=",
    "!=": "==",
    "<": ">=",
    ">=": "<",
    ">": "<=",
    "<=": ">",
}

# 경계 이동: 부등호의 "같음 포함 여부"만 바꾼다. NEGATE_CONDITIONAL(완전 반전)과
# 달리 off-by-one 만 만들어내므로, 경계 동치 픽스처가 없으면 그대로 생존한다.
_BOUNDARY_MAP = {
    "<": "<=",
    "<=": "<",
    ">": ">=",
    ">=": ">",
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

# REMOVE_CALL_ASSIGN 에서 인자 통과(pass-through)가 타입 오류를 확실히 내는 선언 타입.
# 여기 해당하면 후보를 만들지 않아 INVALID 뮤턴트 양산을 막는다.
_PASSTHROUGH_UNSAFE_TYPES = frozenset(_PRIMITIVE_TYPES | {
    "String", "Integer", "Long", "Double", "Float", "Short", "Byte", "Character", "Boolean",
})

# LITERAL 에서 건드리지 않는 호출 (로그/출력 메시지는 대부분 등가 뮤턴트가 된다)
_LOGGING_CALL_NAMES = frozenset({
    "info", "debug", "warn", "error", "trace", "log",
    "println", "print", "printf", "format", "append",
})

# 참조형 인자만 스왑한다 — 리터럴/식 스왑은 타입 오류(INVALID)가 되기 쉽다.
_SWAPPABLE_ARG_TYPES = frozenset({"identifier", "field_access", "string_literal"})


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

    @property
    def fingerprint(self) -> str:
        """샘플링·ID 재부여와 무관하게 뮤턴트 하나를 식별하는 안정 키.

        plan 의 ID(M01, M02…)는 표본 크기가 달라지면 다른 뮤턴트에 다시 붙는다.
        실측 사고: plan 의 M02 가 result 에서 M01 로 보고되어 누락 5건의 흔적이
        지워졌다. fingerprint 는 (연산자, 바이트범위, 치환문자열)에서만 나오므로
        plan 과 result 를 서로 대조할 수 있다.
        """
        key = "{}|{}|{}|{}".format(
            self.operator, self.start_byte, self.end_byte, self.replacement)
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

    @property
    def assertion_class(self) -> str:
        return assertion_class(self.operator)

    def to_dict(self) -> Dict:
        return {
            "id": self.id,
            "fingerprint": self.fingerprint,
            "operator": self.operator,
            "assertion_class": self.assertion_class,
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
            enclosing: Tuple[str, str], start_byte=None, end_byte=None,
            weight=None):
        if operator not in operators:
            return
        sb = node.start_byte if start_byte is None else start_byte
        eb = node.end_byte if end_byte is None else end_byte
        original = source[sb:eb].decode("utf-8", errors="replace")
        # 원문과 치환문이 같으면 no-op 뮤턴트다. 반드시 SURVIVED 로 남아
        # 스코어만 깎으므로 후보로 만들지 않는다 (예: `default: break;` 의 case 본문 제거).
        if original == replacement:
            return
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
            original=original,
            replacement=replacement,
            description=description,
            weight=OPERATOR_WEIGHTS[operator] if weight is None else weight,
        ))

    # ── REMOVE_ANNOTATION: 선언부(어노테이션·파라미터)는 body 바깥이라 별도 순회가 필요하다
    _add_annotation_mutants(source, root, scopes, method_name, methods, add)

    for scope_node, _scope_name, _scope_type in scopes:
        body = scope_node.child_by_field_name("body")
        if body is None:
            continue

        # ── SWAP_STATEMENTS: 블록 단위로 인접 문장 쌍을 본다
        for blk in _walk(body):
            if blk.type == "block":
                _add_statement_swaps(source, blk, methods, add)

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

            # ── REMOVE_CALL_ASSIGN: 대입문 오른쪽 호출을 인자로 치환해 부수효과만 없앤다
            #    `Owner saved = ownerRepository.save(owner);` → `Owner saved = owner;`
            #    REMOVE_CALL 은 반환값을 쓰지 않는 호출문만 다루므로 이 형태를 놓친다.
            elif node.type == "local_variable_declaration":
                type_node = node.child_by_field_name("type")
                type_text = _text(source, type_node) if type_node else ""
                if _base_type_name(type_text) not in _PASSTHROUGH_UNSAFE_TYPES:
                    for decl in node.children:
                        if decl.type != "variable_declarator":
                            continue
                        value = decl.child_by_field_name("value")
                        arg = _passthrough_argument(source, value)
                        if arg is None:
                            continue
                        add(value, "REMOVE_CALL_ASSIGN", arg,
                            "대입문 RHS 호출 제거: {} -> {}".format(
                                _short(_text(source, value), 50), _short(arg, 20)),
                            enclosing)

            elif node.type == "assignment_expression":
                value = node.child_by_field_name("right")
                arg = _passthrough_argument(source, value)
                if arg is not None:
                    add(value, "REMOVE_CALL_ASSIGN", arg,
                        "대입문 RHS 호출 제거: {} -> {}".format(
                            _short(_text(source, value), 50), _short(arg, 20)),
                        enclosing)

            # ── SWAP_ARGS: 같은 종류의 인접 인자 두 개를 맞바꾼다
            elif node.type == "method_invocation":
                pair = _swappable_arg_pair(source, node)
                if pair is not None:
                    a0, a1 = pair
                    sep = source[a0.end_byte:a1.start_byte].decode("utf-8", errors="replace")
                    add(a0, "SWAP_ARGS",
                        _text(source, a1) + sep + _text(source, a0),
                        "인자 스왑: {}({}, {} …) 의 앞 두 인자".format(
                            _invocation_name(source, node),
                            _short(_text(source, a0), 20), _short(_text(source, a1), 20)),
                        enclosing, start_byte=a0.start_byte, end_byte=a1.end_byte)

            # ── LITERAL: 리터럴/상수 변조
            elif node.type == "decimal_integer_literal":
                shifted = _shift_int_literal(_text(source, node))
                if shifted is not None:
                    add(node, "LITERAL", shifted,
                        "정수 리터럴 변조: {} -> {}".format(_text(source, node), shifted),
                        enclosing)

            elif node.type == "string_literal":
                if not _is_logging_argument(node):
                    text = _text(source, node)
                    replacement = '"bbtg-mutated"' if text in ('""', '" "') else '""'
                    add(node, "LITERAL", replacement,
                        "문자열 리터럴 변조: {} -> {}".format(_short(text, 30), replacement),
                        enclosing)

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
                    if op in _BOUNDARY_MAP:
                        add(op_node, "BOUNDARY", _BOUNDARY_MAP[op],
                            "경계 이동: {} -> {} (off-by-one)".format(op, _BOUNDARY_MAP[op]),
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
# 신규 연산자 헬퍼 (A5)
# ─────────────────────────────────────────────

def _base_type_name(type_text: str) -> str:
    """`List<Owner>` → `List`, `com.x.Owner` → `Owner`, `int[]` → `int`."""
    t = type_text.split("<")[0].split("[")[0].strip()
    return t.rsplit(".", 1)[-1]


def _named_arguments(node):
    """method_invocation 의 인자 노드 목록 (구분자 제외)."""
    args = node.child_by_field_name("arguments")
    if args is None:
        return []
    return [c for c in args.children if c.is_named]


def _invocation_name(source: bytes, node) -> str:
    name_node = node.child_by_field_name("name")
    return _text(source, name_node) if name_node else "?"


def _passthrough_argument(source: bytes, value) -> Optional[str]:
    """대입문 RHS 호출을 "인자 그대로 통과"로 바꿀 수 있으면 그 인자 텍스트를 반환.

    `repo.save(owner)` → `owner` 처럼 **호출의 부수효과만 지우고 타입은 유지**하는
    치환이다. 타입 정보가 없으므로 아래 조건에서만 만든다:
      - RHS 전체가 하나의 method_invocation
      - 인자가 정확히 1개이며 단순 참조(identifier / field_access / this)
    조건을 좁혀도 타입이 안 맞는 경우가 남을 수 있는데, 그때는 컴파일 실패로
    INVALID 가 되고 사유와 함께 산출물에 남는다(분모에서 제외).
    """
    if value is None or value.type != "method_invocation":
        return None
    args = _named_arguments(value)
    if len(args) != 1:
        return None
    if args[0].type not in ("identifier", "field_access", "this"):
        return None
    return _text(source, args[0])


def _swappable_arg_pair(source: bytes, node):
    """맞바꿀 수 있는 인접 인자 두 개 (없으면 None).

    같은 노드 종류일 때만 스왑한다 — `respond(ex, 200, "…")` 처럼 종류가 다른
    인자를 바꾸면 거의 항상 컴파일이 깨져 표본만 낭비한다.
    """
    args = _named_arguments(node)
    if len(args) < 2:
        return None
    a0, a1 = args[0], args[1]
    if a0.type != a1.type or a0.type not in _SWAPPABLE_ARG_TYPES:
        return None
    if _text(source, a0) == _text(source, a1):
        return None
    return a0, a1


def _shift_int_literal(text: str) -> Optional[str]:
    """정수 리터럴을 한 칸 옮긴다 (0 → 1, n → n+1). 16진수·구분자 포함은 건너뛴다."""
    raw = text.strip()
    suffix = ""
    if raw and raw[-1] in "lL":
        suffix = raw[-1]
        raw = raw[:-1]
    if not raw.isdigit():
        return None
    if len(raw) > 1 and raw.startswith("0"):
        return None  # 8진수 리터럴
    try:
        value = int(raw)
    except ValueError:
        return None
    return "{}{}".format(value + 1, suffix)


def _is_logging_argument(node) -> bool:
    """로그·출력 호출의 인자인 문자열인가 (등가 뮤턴트가 되기 쉬워 제외)."""
    parent = node.parent
    if parent is None or parent.type != "argument_list":
        return False
    call = parent.parent
    if call is None or call.type != "method_invocation":
        return False
    name_node = call.child_by_field_name("name")
    if name_node is None:
        return False
    name = name_node.text.decode("utf-8", errors="replace") if name_node.text else ""
    return name in _LOGGING_CALL_NAMES


def _annotation_simple_name(source: bytes, node) -> str:
    name_node = node.child_by_field_name("name")
    if name_node is None:
        return ""
    return _text(source, name_node).strip().rsplit(".", 1)[-1]


def _add_annotation_mutants(source: bytes, root, scopes, method_name, methods, add):
    """행위 어노테이션 제거 후보를 만든다.

    메서드를 지정하면 그 **선언부**(어노테이션 + 시그니처 + 파라미터)만 본다.
    지정하지 않으면 파일 전체(클래스·필드·메서드)를 본다.
    """
    if method_name:
        regions = []
        for scope_node, _n, _t in scopes:
            body = scope_node.child_by_field_name("body")
            end = body.start_byte if body is not None else scope_node.end_byte
            regions.append((scope_node.start_byte, end))
    else:
        regions = [(root.start_byte, root.end_byte)]

    for node in _walk(root):
        if node.type not in ("marker_annotation", "annotation"):
            continue
        if not any(lo <= node.start_byte and node.end_byte <= hi for lo, hi in regions):
            continue
        simple = _annotation_simple_name(source, node)
        weight = BEHAVIORAL_ANNOTATIONS.get(simple)
        if weight is None:
            continue
        enclosing = _enclosing_method(methods, node)
        add(node, "REMOVE_ANNOTATION", "",
            "어노테이션 제거: @{}".format(simple), enclosing, weight=weight)


def _add_statement_swaps(source: bytes, block, methods, add):
    """블록 안의 인접한 호출문 두 개를 맞바꾼다 (dual-write 순서 검증).

    두 문장 모두 `expression_statement`(호출문)일 때만 만든다. 선언문이 끼면
    변수 선언과 사용 순서가 뒤집혀 컴파일이 깨진다.
    """
    stmts = [c for c in block.children if c.is_named and c.type != "comment"]
    for i in range(len(stmts) - 1):
        a, b = stmts[i], stmts[i + 1]
        if a.type != "expression_statement" or b.type != "expression_statement":
            continue
        if not _is_call_statement(a) or not _is_call_statement(b):
            continue
        sep = source[a.end_byte:b.start_byte].decode("utf-8", errors="replace")
        enclosing = _enclosing_method(methods, a)
        add(a, "SWAP_STATEMENTS",
            _text(source, b) + sep + _text(source, a),
            "인접 문장 순서 교환: {} ↔ {}".format(
                _short(_text(source, a), 30), _short(_text(source, b), 30)),
            enclosing, start_byte=a.start_byte, end_byte=b.end_byte)


def _is_call_statement(stmt) -> bool:
    named = [c for c in stmt.children if c.is_named]
    return len(named) == 1 and named[0].type == "method_invocation"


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
# 줄 전체가 어노테이션인 경우만 매칭한다 (파라미터 인라인 어노테이션은 폴백 대상 아님)
_RE_ANNOTATION_LINE = re.compile(
    r"^[ \t]*(@([A-Za-z_$][\w$.]*)[ \t]*(?:\([^\n]*\))?)[ \t]*$", re.MULTILINE)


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

    def add(operator, start, end, replacement, description, weight=None):
        if operator not in operators:
            return
        if text[start:end] == replacement:
            return
        line, col = line_col(start)
        mutants.append(Mutant(
            operator=operator, file=file_path, method=method_name or "",
            line=line, column=col,
            start_byte=len(text[:start].encode("utf-8")),
            end_byte=len(text[:end].encode("utf-8")),
            original=text[start:end], replacement=replacement,
            description=description,
            weight=OPERATOR_WEIGHTS[operator] if weight is None else weight,
        ))

    # ── REMOVE_ANNOTATION: 대상 메서드 선언 바로 앞의 어노테이션 줄
    for m in _RE_ANNOTATION_LINE.finditer(text):
        if method_name:
            # 선언부와 붙어 있어야 한다 (사이에 ; { } 가 없으면 같은 선언의 일부)
            if m.end() > lo:
                continue
            between = text[m.end():lo]
            if any(ch in between for ch in ";{}"):
                continue
        simple = m.group(2).rsplit(".", 1)[-1]
        weight = BEHAVIORAL_ANNOTATIONS.get(simple)
        if weight is None:
            continue
        add("REMOVE_ANNOTATION", m.start(1), m.end(1), "",
            "어노테이션 제거: @{}".format(simple), weight=weight)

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
                     operators: Optional[Tuple[str, ...]] = None
                     ) -> Tuple[List[Mutant], str, Dict]:
    """뮤턴트 후보 전체를 생성한다.

    Returns:
        (mutants, engine, operator_coverage)
        engine 은 "tree-sitter" 또는 "regex-fallback".
        operator_coverage 는 **시도한 모든 연산자**에 대해 후보 수와, 0건이면 사유를
        담는다(A6). 후보를 못 만든 연산자를 침묵하면 "100%" 가 "검출력 검증됨"으로
        오독된다.
    """
    source = path.read_bytes()
    requested = tuple(operators) if operators else DEFAULT_OPERATORS

    if TREE_SITTER_AVAILABLE:
        engine = "tree-sitter"
        usable = requested
        mutants = _gen_ast(source, str(path), method_name, usable)
    else:
        engine = "regex-fallback"
        usable = tuple(o for o in requested if o in FALLBACK_OPERATORS)
        mutants = _gen_regex(source, str(path), method_name, usable)

    counts: Dict[str, int] = {}
    for m in mutants:
        counts[m.operator] = counts.get(m.operator, 0) + 1

    coverage: Dict[str, Dict] = {}
    for op in requested:
        n = counts.get(op, 0)
        if n:
            reason = ""
        elif op not in usable:
            reason = "정규식 폴백에서는 생성 불가 — tree_sitter_java 설치 필요"
        else:
            reason = "대상 범위에서 적용 가능한 구문을 찾지 못함"
        coverage[op] = {
            "candidates": n,
            "assertion_class": assertion_class(op),
            "weight": OPERATOR_WEIGHTS[op],
            "reason": reason,
        }
    for op in ALL_OPERATORS:
        if op not in coverage:
            coverage[op] = {
                "candidates": 0,
                "assertion_class": assertion_class(op),
                "weight": OPERATOR_WEIGHTS[op],
                "reason": ("옵트인 연산자 — --operators 로 명시해야 사용"
                           if op in OPT_IN_OPERATORS else "--operators 로 제외됨"),
            }
    return mutants, engine, coverage


def _filter_pool(mutants: List[Mutant], exclude: Optional[List[str]]) -> List[Mutant]:
    exclude = exclude or []
    excl_ops = {e for e in exclude if e in OPERATOR_WEIGHTS}
    excl_loc = set()
    for e in exclude:
        if ":" in e:
            op, _, ln = e.partition(":")
            if ln.isdigit():
                excl_loc.add((op, int(ln)))
    return [m for m in mutants
            if m.operator not in excl_ops and (m.operator, m.line) not in excl_loc]


def select_mutants(mutants: List[Mutant], max_count: int,
                   exclude: Optional[List[str]] = None) -> List[Mutant]:
    """단언 종류(assertion class) 균등 배분 + 연산자별 상한으로 결정론적 샘플링.

    설계 근거(A8). 이전 알고리즘은 가중치 순 라운드로빈이라, 후보가 압도적으로
    많은 한 연산자가 표본을 독점했다(실측: 10건 중 6건이 RETURN_NULL). 그 표본의
    "100%" 는 상태코드 한 줄만 단언해도 나오는 값이라 게이트 신호로서 무의미하다.

    규칙:
      1. 후보를 **단언 종류**(side_effect / status / body / contract)로 묶는다.
      2. 각 종류에 `max_count // 종류수` 슬롯을 배정하고, 나머지는 종류 최대
         가중치가 높은 쪽부터 하나씩 더 준다.
      3. 종류 안에서는 "지금까지 가장 적게 뽑힌 연산자" 우선(동률이면 가중치 높은
         쪽)으로 하나씩 뽑는다.
      4. 연산자별 상한 = `max(2, ceil(max_count / 후보가 있는 연산자 수) + 1)`.
         연산자가 적으면 상한이 자동으로 느슨해져 표본이 마르지 않고, 많으면
         조여져 한 연산자의 독점을 막는다.
      5. 슬롯이 남으면 종류 배정을 무시하고 같은 규칙으로 채운다.
      6. 그래도 분모 최소치(3)에 못 미치면 그때만 상한을 푼다.
    """
    pool = _filter_pool(mutants, exclude)

    buckets: Dict[str, List[Mutant]] = {}
    for m in sorted(pool, key=lambda x: (-x.weight, x.line, x.start_byte)):
        buckets.setdefault(m.operator, []).append(m)
    if not buckets or max_count <= 0:
        return []

    per_op_cap = max(2, math.ceil(max_count / len(buckets)) + 1)
    taken: Dict[str, int] = {op: 0 for op in buckets}

    classes: Dict[str, List[str]] = {}
    for op in buckets:
        classes.setdefault(assertion_class(op), []).append(op)
    class_order = sorted(
        classes.keys(),
        key=lambda c: (-max(OPERATOR_WEIGHTS[o] for o in classes[c]), c))

    base, rem = divmod(max_count, len(class_order))
    quota = {c: base + (1 if i < rem else 0) for i, c in enumerate(class_order)}
    class_taken = {c: 0 for c in class_order}
    selected: List[Mutant] = []

    def next_op(cls: str, cap: int) -> Optional[str]:
        cands = [op for op in classes[cls] if buckets[op] and taken[op] < cap]
        if not cands:
            return None
        return min(cands, key=lambda op: (taken[op], -OPERATOR_WEIGHTS[op], op))

    def sweep(cap: int, respect_quota: bool) -> None:
        while len(selected) < max_count:
            progressed = False
            for cls in class_order:
                if len(selected) >= max_count:
                    break
                if respect_quota and class_taken[cls] >= quota[cls]:
                    continue
                op = next_op(cls, cap)
                if op is None:
                    continue
                selected.append(buckets[op].pop(0))
                taken[op] += 1
                class_taken[cls] += 1
                progressed = True
            if not progressed:
                return

    sweep(per_op_cap, respect_quota=True)
    sweep(per_op_cap, respect_quota=False)
    if len(selected) < MIN_DENOMINATOR:
        # 표본이 판정 불가(UNDETERMINED)로 퇴화하는 것보다는 편향을 감수한다.
        sweep(max_count, respect_quota=False)

    selected.sort(key=lambda x: (-x.weight, x.line, x.start_byte))
    for i, m in enumerate(selected, start=1):
        m.id = "M{:02d}".format(i)
    return selected


def sampling_report(candidates: List[Mutant], selected: List[Mutant],
                    max_count: int, exclude: Optional[List[str]] = None) -> Dict:
    """표본이 무엇을 대표하는지 산출물에 남기기 위한 요약 (A6/A8)."""
    pool = _filter_pool(candidates, exclude)
    by_class: Dict[str, Dict] = {}
    for cls in sorted(set(list(ASSERTION_CLASS_LABELS.keys()))):
        cand = [m for m in pool if m.assertion_class == cls]
        sel = [m for m in selected if m.assertion_class == cls]
        if not cand and not sel:
            continue
        by_class[cls] = {
            "label": ASSERTION_CLASS_LABELS[cls],
            "candidates": len(cand),
            "selected": len(sel),
            "share_pct": round(len(sel) / len(selected) * 100, 1) if selected else 0.0,
        }
    by_op: Dict[str, Dict] = {}
    for m in pool:
        by_op.setdefault(m.operator, {"candidates": 0, "selected": 0})["candidates"] += 1
    for m in selected:
        by_op.setdefault(m.operator, {"candidates": 0, "selected": 0})["selected"] += 1
    top_share = max((v["selected"] for v in by_op.values()), default=0)
    return {
        "max_mutants": max_count,
        "pool_after_exclude": len(pool),
        "selected": len(selected),
        "shortfall": max(0, min(max_count, len(pool)) - len(selected)),
        "per_operator_cap": max(2, math.ceil(max_count / len(by_op)) + 1) if by_op else 0,
        "max_single_operator_share_pct": (
            round(top_share / len(selected) * 100, 1) if selected else 0.0),
        "by_assertion_class": by_class,
        "by_operator": by_op,
        "unsampled_operators": sorted(
            op for op, v in by_op.items() if v["candidates"] and not v["selected"]),
    }


def apply_mutant(source: bytes, mutant: Mutant) -> bytes:
    """원본 바이트에 뮤턴트를 적용한 새 바이트를 반환한다(원본 불변)."""
    return (source[:mutant.start_byte]
            + mutant.replacement.encode("utf-8")
            + source[mutant.end_byte:])


def survival_hint(operator: str) -> str:
    return SURVIVAL_HINTS.get(operator, "이 뮤턴트를 죽이는 단언을 추가하라.")
