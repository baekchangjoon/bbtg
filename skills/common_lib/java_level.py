# -*- coding: utf-8 -*-
"""Java 수준 해석·정규화 (4d spec §6, REQ-600a·b). 표준 라이브러리만 쓴다(common_lib 다른 모듈 import 금지 — 순환 방지).

  · parse_release: 빌드 파일 표기("1.8", "JavaSE-17", "VERSION_1_8" …) → 정수 release
  · lts / runtime_image: 지원 LTS(8·11·17·21)로 올림, 런타임 이미지 이름
  · level_reason / resolve_release: 판정 사유(java_level_unknown:/java_level_unsupported:)와 사용자 플래그 우선순위
  · javac_common_flags: bbtg 가 내는 모든 javac 호출의 공통 플래그 (정의는 여기 하나)
  · FORBIDDEN_BY_RELEASE / scan_forbidden: 대상 release 보다 높은 문법·API 토큰 표 (spec §10.3 + §8.1 보강, REQ-601a·c)
"""
from __future__ import annotations

import re
from typing import Optional

LTS = (8, 11, 17, 21)
MIN_TARGET_RELEASE = 8
MAX_TARGET_RELEASE = 21
MIN_TOOL_JAVAC = 17

_PREFIX_RX = re.compile(r"^(?:JavaVersion\.)?VERSION_|^(?:JavaSE|J2SE)-", re.I)
_LEGACY_RX = re.compile(r"1[._](\d+)(?:[._]\d+)*(?:-[A-Za-z0-9]+)?")
_MODERN_RX = re.compile(r"(\d+)(?:[._]\d+)*(?:-[A-Za-z0-9]+)?")


class JavaLevelError(ValueError):
    """메시지 = java_level_unknown: <module> | java_level_unsupported: <n> (<module>) (lts() 는 모듈 없이 `java_level_unsupported: <n>`)."""


def parse_release(text) -> Optional[int]:
    """"1.8"→8, "8"→8, "JavaSE-1.8"→8, "J2SE-1.5"→5, "VERSION_1_8"→8, "21-ea"→21. 해석 불가면 None."""
    if text is None or isinstance(text, bool):
        return None
    cleaned = str(text).strip().strip("'\"").strip()
    if not cleaned:
        return None
    cleaned = _PREFIX_RX.sub("", cleaned, count=1)
    match = _LEGACY_RX.fullmatch(cleaned)
    if match:
        return int(match.group(1))
    match = _MODERN_RX.fullmatch(cleaned)
    return int(match.group(1)) if match else None


def lts(n: int) -> int:
    """LTS 중 n 이상 최솟값. n < 8 또는 n > 21 이면 JavaLevelError(java_level_unsupported)."""
    if n < MIN_TARGET_RELEASE or n > MAX_TARGET_RELEASE:
        raise JavaLevelError("java_level_unsupported: %d" % n)
    return next(level for level in LTS if level >= n)


def runtime_image(n: int) -> str:
    return "eclipse-temurin:%d-jre" % lts(n)


def level_reason(n: Optional[int], module_path: str) -> Optional[str]:
    if n is None:
        return "java_level_unknown: %s" % module_path
    if n < MIN_TARGET_RELEASE or n > MAX_TARGET_RELEASE:
        return "java_level_unsupported: %d (%s)" % (n, module_path)
    return None


def resolve_release(detected: Optional[int], user_flag: Optional[int]) -> tuple:
    """(release, source) — 사용자 플래그가 있으면 우선(`user_flag`), 없으면 빌드 파일 값(`build`), 둘 다 없으면 (None, None)."""
    if user_flag is not None:
        return user_flag, "user_flag"
    if detected is not None:
        return detected, "build"
    return None, None


def javac_common_flags(tool_major: int, release: int) -> list:
    """도구 javac ≥ 21 이면 `-proc:full`, release < 11 이면 `-Xlint:-options` (순서 그대로)."""
    flags = []
    if tool_major >= 21:
        flags.append("-proc:full")
    if release < 11:
        flags.append("-Xlint:-options")
    return flags


# ───────────────────────── 금지 토큰 표 (spec §10.3 + §8.1) ─────────────────────────
# 마스킹된(주석·문자열 내용 제거) 코드에 적용한다. regex 가 None 인 행은 scan_forbidden 의 특수 분기가 처리한다.
# 수신자 제외(P-2): 점 호출 행(`_dot_call` 이 만든 regex — `(?#dot)` 표지)은 점 바로 앞 토큰이 지원 헬퍼 `J8`·`J8Http` 이면(사이 공백 허용)
# 건너뛴다(`J8.repeat(` 는 정적 헬퍼 호출). 접두 붙은 `xJ8.` 는 헬퍼가 아니므로 `\b` 로 구분해 그대로 잡는다.
# commons-lang `StringUtils.repeat`·Guava `Strings.repeat` 도 같은 정적 호출이라 제외한다.
_HELPER_RECEIVER_RX = re.compile(r"\b(?:J8(?:Http)?|StringUtils|Strings)\s*$")
# 행별 추가 제외: 점 앞 토큰이 이것이면 그 행이 가리키는 JDK 메서드가 아니다(Collectors.toList() 는 Stream.toList() 가 아님).
_NOT_AFTER = {".toList()": re.compile(r"\bCollectors\s*$")}
# 수신자 타입 판정(같은 파일의 선언 이름 스캔 — 근사): .transferTo( 는 MultipartFile·Path·File 류 수신자를 제외하고(InputStream·미상은 유지),
# .lines() 는 String/CharSequence 로 확인된 수신자만 잡는다(BufferedReader.lines() 는 Java 8 API — 미상이면 잡지 않는다).
_NOT_RECEIVER_TYPES = {".transferTo(": ("MultipartFile", "Path", "File", "Part", "Resource")}
_ONLY_RECEIVER_TYPES = {".lines()": ("String", "CharSequence")}
_NOT_HELPER = ""
_CHARSET_LAST_ARG_RX = re.compile(r"^\s*(?:StandardCharsets\s*\.\s*\w+|Charset\s*\.\s*(?:forName|defaultCharset)\s*\([^()]*\))\s*$")


_DOT_MARK = "(?#dot)"


def _dot_call(name: str, empty_args: bool = False) -> "re.Pattern":
    """`.name(` 점 호출 regex (수신자 판정은 scan_forbidden 의 사후 필터)."""
    return re.compile(_DOT_MARK + r"\.\s*" + name + (r"\s*\(\s*\)" if empty_args else r"\s*\("))


_SPECIAL_OPTIONAL = "Optional.isEmpty"
_SPECIAL_DIAMOND = "anonymous class diamond"
_SPECIAL_APPENDER = "Matcher.appendReplacement/appendTail(StringBuilder)"

FORBIDDEN_BY_RELEASE = (   # (min_release, label, compiled regex | None)
    (9, "List.of(", re.compile(r"\bList\s*\.\s*of\s*\(")),
    (9, "Set.of(", re.compile(r"\bSet\s*\.\s*of\s*\(")),
    (9, "Map.of(", re.compile(r"\bMap\s*\.\s*of\s*\(")),
    (9, "Map.entry(", re.compile(r"\bMap\s*\.\s*entry\s*\(")),
    (9, ".readAllBytes()", _dot_call("readAllBytes", True)),
    (9, ".transferTo(", _dot_call("transferTo")),
    # §8.1 보강(Task 0 ledger)
    (9, "Duration.toSeconds()", _dot_call("toSeconds", True)),          # TimeUnit.toSeconds(long) 은 인자가 있어 제외된다
    (9, _SPECIAL_APPENDER, None),                                       # 인자가 StringBuilder 일 때만(특수 분기)
    (9, "Class.getPackageName()", _dot_call("getPackageName", True)),
    (9, "try-with-resources on existing variable",
     re.compile(r"\btry\s*\(\s*[A-Za-z_][\w.]*\s*[);]")),
    (9, _SPECIAL_DIAMOND, None),                                        # `new X<>(…) {` — 인자 괄호 균형이 필요해 특수 분기
    (10, "var", re.compile(r"(?:^[ \t]*|[;{}(]\s*|\bfor\s*\(\s*|\btry\s*\(\s*)(?:final\s+)?var\s+[A-Za-z_]\w*\s*[=:]", re.M)),
    (10, "orElseThrow()", _dot_call("orElseThrow", True)),
    (10, "List.copyOf(", re.compile(r"\bList\s*\.\s*copyOf\s*\(")),
    (10, "Set.copyOf(", re.compile(r"\bSet\s*\.\s*copyOf\s*\(")),
    (10, "Map.copyOf(", re.compile(r"\bMap\s*\.\s*copyOf\s*\(")),
    # 10 보강: Charset 을 받는 오버로드(문자열 이름 오버로드는 Java 8 에도 있다). 인자가 변수면 타입을 알 수 없어 잡지 못한다(근사).
    (10, "PrintStream(…, Charset)", None),                              # 특수 분기 — 한 호출의 인자 목록 안에서만 판정
    (10, "URLDecoder.decode(…, Charset)", None),
    (10, "URLEncoder.encode(…, Charset)", None),
    (11, "java.net.http.", re.compile(r"\bjava\.net\.http\.")),
    (11, ".isBlank()", _dot_call("isBlank", True)),
    (11, ".strip()", _dot_call("strip", True)),
    (11, ".stripLeading()", _dot_call("stripLeading", True)),
    (11, ".stripTrailing()", _dot_call("stripTrailing", True)),
    (11, ".repeat(", _dot_call("repeat")),
    (11, ".lines()", _dot_call("lines", True)),
    (11, "Files.readString", re.compile(r"\bFiles\s*\.\s*readString\b")),
    (11, "Files.writeString", re.compile(r"\bFiles\s*\.\s*writeString\b")),
    (11, "Path.of(", re.compile(r"\bPath\s*\.\s*of\s*\(")),
    (11, _SPECIAL_OPTIONAL, None),                                      # 특수 분기 — 컬렉션 list.isEmpty() 오탐 금지
    (14, "switch arrow", re.compile(r"\bcase\b[^:;{]*->")),
    (15, "text block", re.compile(r'"""')),
    (16, "record", re.compile(r"\brecord\s+[A-Z]\w*\s*[<(]")),
    (16, "instanceof pattern", re.compile(r"\binstanceof\s+[A-Z][\w.<>]*\s+[a-z]\w*\b")),
    (16, ".toList()", _dot_call("toList", True)),
)

_OPTIONAL_DECL_RX = (re.compile(r"\bOptional\s*<[^;=(){}]*>\s+(\w+)\s*[=;]"),
                     re.compile(r"\bOptional\s*<[^;=(){}]*>\s+(\w+)\s*[,)]"))
_OPTIONAL_CHAIN_RX = re.compile(r"\bOptional\s*\.\s*\w+\s*\([^;]*\)\s*\.\s*isEmpty\s*\(\s*\)")
_STRINGBUILDER_DECL_RX = re.compile(r"\bStringBuilder\s+(\w+)\s*[=;,)]")
_APPENDER_CALL_RX = re.compile(_NOT_HELPER + r"\.\s*(?:appendReplacement|appendTail)\s*\(\s*(new\s+StringBuilder\b|\w+)")


_DIAMOND_NEW_RX = re.compile(r"\bnew\s+[A-Za-z_][\w.]*\s*<\s*>\s*\(")


def _anonymous_diamonds(masked_code: str) -> list:
    """`new X<>(…)` 다음에 곧바로 `{` 가 오는(익명 클래스 본문) 위치. 인자 괄호는 균형을 맞춰 건너뛴다."""
    hits = []
    for m in _DIAMOND_NEW_RX.finditer(masked_code):
        depth, index = 0, m.end() - 1
        while index < len(masked_code):
            char = masked_code[index]
            if char == "(":
                depth += 1
            elif char == ")":
                depth -= 1
                if depth == 0:
                    break
            index += 1
        if index < len(masked_code) and re.compile(r"\s*\{").match(masked_code, index + 1):
            hits.append(m.start())
    return hits


_CHARSET_CALLS = {"PrintStream(…, Charset)": re.compile(r"\bnew\s+PrintStream\s*\("),
                  "URLDecoder.decode(…, Charset)": re.compile(r"\bURLDecoder\s*\.\s*decode\s*\("),
                  "URLEncoder.encode(…, Charset)": re.compile(r"\bURLEncoder\s*\.\s*encode\s*\(")}


def _call_arguments(masked_code: str, open_index: int):
    """open_index 의 `(` 와 짝인 `)` 까지의 최상위 쉼표 인자 목록(마스킹 텍스트). 못 닫으면 None."""
    depth, start, args = 0, open_index + 1, []
    for index in range(open_index, len(masked_code)):
        char = masked_code[index]
        if char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth == 0:
                args.append(masked_code[start:index])
                return args
        elif char == "," and depth == 1:
            args.append(masked_code[start:index])
            start = index + 1
    return None


def _charset_overload_hits(masked_code: str, label: str) -> list:
    hits = []
    for m in _CHARSET_CALLS[label].finditer(masked_code):
        args = _call_arguments(masked_code, m.end() - 1)
        if args is not None and len(args) >= 2 and _CHARSET_LAST_ARG_RX.match(args[-1]):
            hits.append(m.start())
    return hits


def _declared_names(masked_code: str, types) -> set:
    rx = re.compile(r"\b(?:" + "|".join(types) + r")(?:\s*<[^;=(){}]*>)?\s+(\w+)\s*[=;,):]")
    return {m.group(1) for m in rx.finditer(masked_code)}


def _receiver(masked_code: str, dot_pos: int):
    """점 바로 앞 수신자: ("literal", None) | ("name", 식별자) | ("unknown", None)."""
    before = masked_code[max(0, dot_pos - 80):dot_pos].rstrip()
    if before.endswith('"'):
        return "literal", None
    m = re.search(r"([A-Za-z_]\w*)$", before)
    return ("name", m.group(1)) if m else ("unknown", None)


def _receiver_allows(masked_code: str, pos: int, label: str, cache: dict) -> bool:
    """점 호출 후보를 보고해도 되는가 — 헬퍼·Collectors·타입이 다른 수신자는 제외."""
    before = masked_code[max(0, pos - 60):pos]
    if _HELPER_RECEIVER_RX.search(before):
        return False
    extra = _NOT_AFTER.get(label)
    if extra is not None and extra.search(before):
        return False
    kind, name = _receiver(masked_code, pos)
    if label in _NOT_RECEIVER_TYPES and kind == "name":
        names = cache.setdefault(("not", label), _declared_names(masked_code, _NOT_RECEIVER_TYPES[label]))
        if name in names:
            return False
    if label in _ONLY_RECEIVER_TYPES:
        if kind == "literal":
            return True
        if kind != "name":
            return False
        names = cache.setdefault(("only", label), _declared_names(masked_code, _ONLY_RECEIVER_TYPES[label]))
        return name in names
    return True


def _line_of(masked_code: str, position: int) -> int:
    return masked_code.count("\n", 0, position) + 1


def _special_hits(masked_code: str, label: str) -> list:
    """(위치) 목록 — regex 한 줄로 못 잡는 행."""
    hits = []
    if label == _SPECIAL_OPTIONAL:
        names = set()
        for rx in _OPTIONAL_DECL_RX:
            names.update(m.group(1) for m in rx.finditer(masked_code))
        if names:
            alternation = "|".join(sorted(re.escape(name) for name in names))
            call = re.compile(r"(?<![\w.])(?:" + alternation + r")\s*\.\s*isEmpty\s*\(\s*\)")
            hits.extend(m.start() for m in call.finditer(masked_code))
        hits.extend(m.start() for m in _OPTIONAL_CHAIN_RX.finditer(masked_code))
    elif label in _CHARSET_CALLS:
        hits = _charset_overload_hits(masked_code, label)
    elif label == _SPECIAL_DIAMOND:
        hits = _anonymous_diamonds(masked_code)
    elif label == _SPECIAL_APPENDER:
        builders = {m.group(1) for m in _STRINGBUILDER_DECL_RX.finditer(masked_code)}
        for m in _APPENDER_CALL_RX.finditer(masked_code):
            arg = m.group(1)
            if (arg.startswith("new") or arg in builders) and not _HELPER_RECEIVER_RX.search(masked_code[max(0, m.start() - 60):m.start()]):
                hits.append(m.start())
    return hits


def scan_forbidden(masked_code: str, java_release: int) -> list:
    """[(line_no, label, min_release)] — min_release > java_release 인 행만, (행, 표 순서) 정렬. 입력은 마스킹된 코드."""
    found = []
    cache: dict = {}
    for min_release, label, regex in FORBIDDEN_BY_RELEASE:
        if min_release <= java_release:
            continue
        if regex is None:
            positions = _special_hits(masked_code, label)
        elif label == "var":
            positions = [m.start() + m.group(0).index("var") for m in regex.finditer(masked_code)]
        else:
            positions = [m.start() for m in regex.finditer(masked_code)]
            if regex.pattern.startswith(_DOT_MARK):
                positions = [pos for pos in positions if _receiver_allows(masked_code, pos, label, cache)]
        found.extend((_line_of(masked_code, pos), label, min_release) for pos in positions)
    order = {label: index for index, (_, label, _) in enumerate(FORBIDDEN_BY_RELEASE)}
    return sorted(set(found), key=lambda row: (row[0], order[row[1]]))
