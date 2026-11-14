#!/usr/bin/env python3
"""Spring 설정 파일 정적 해석 (spec §4.1 설정 해석, REQ-204).

우선순위: `--prop k=v` > `application-<p>.{yml,yaml,properties}`(뒤에 준 프로필 우선) > `application.*` > 플레이스홀더 기본값.
같은 파일 안에서 키가 다시 나오면 뒤의 값이 이긴다(Spring 과 같음). prepare-test-env 의 `setdefault` 기반 yml 로더는
앞의 값을 남기므로 재사용하지 않는다.

한계: 환경 변수·Config Server·암호화 값·`spring.profiles.active`/`include` 자동 활성화는 해석하지 않는다(spec §11).
"""
from __future__ import annotations

import re
from pathlib import Path

_SPEL_WRAP = re.compile(r"^#\{\s*'(.*)'\s*\}$", re.S)
_MAX_DEPTH = 8


# ─── yml 평탄화 ─────────────────────────────────────────────────────────────────

def _strip_comment(line: str) -> str:
    """따옴표 밖의 `#`(앞이 공백이거나 줄 시작) 이후를 지운다."""
    quote = None
    for k, ch in enumerate(line):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (k == 0 or line[k - 1].isspace()):
            return line[:k].rstrip()
    return line.rstrip()


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _split_inline(text: str) -> list:
    parts, depth, quote, start = [], 0, None, 0
    for k, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append(text[start:k])
            start = k + 1
    if text[start:].strip():
        parts.append(text[start:])
    return [p.strip() for p in parts]


def _put(out: dict, key: str, value: str):
    """스칼라 또는 인라인 `{a: b}` / `[a, b]` 를 평탄 키로 넣는다."""
    value = value.strip()
    if value.startswith("{") and value.endswith("}"):
        for part in _split_inline(value[1:-1]):
            k, _sep, v = part.partition(":")
            if k.strip():
                _put(out, "%s.%s" % (key, _unquote(k)), v)
        return
    if value.startswith("[") and value.endswith("]"):
        for i, part in enumerate(_split_inline(value[1:-1])):
            _put(out, "%s[%d]" % (key, i), part)
        return
    out[key] = _unquote(value)


def parse_yaml(text: str) -> list:
    """yml 텍스트 → 문서별 평탄 사전 목록 (`---` 구분). 블록 스칼라(`|`/`>`)는 줄을 이어 붙인다."""
    docs, cur = [], {}
    stack = []                       # [(indent, key_path)]
    list_idx = {}                    # key_path → 다음 인덱스
    block = None                     # (key, indent, lines, fold)
    for raw in text.splitlines():
        if block is not None:
            if raw.strip() == "" or (len(raw) - len(raw.lstrip())) > block[1]:
                block[2].append(raw.strip())
                continue
            cur[block[0]] = (" " if block[3] else "\n").join(x for x in block[2]).strip()
            block = None
        stripped = raw.strip()
        if stripped in ("---", "..."):
            docs.append(cur)
            cur, stack, list_idx = {}, [], {}
            continue
        line = _strip_comment(raw)
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        body = line.strip()
        is_item = body.startswith("- ") or body == "-"
        # 리스트 항목은 부모 키와 같은 들여쓰기(`l:\n- p`)도 허용한다 — 같은 깊이의 직전 항목만 닫는다
        while stack and (stack[-1][0] > indent or (stack[-1][0] == indent and (not is_item or stack[-1][1].endswith("]")))):
            stack.pop()
        parent = stack[-1][1] if stack else ""
        if is_item:
            idx = list_idx.get(parent, 0)
            list_idx[parent] = idx + 1
            item_key = "%s[%d]" % (parent, idx)
            item = body[1:].strip()
            m = re.match(r"^([^\s:\"'][^:]*?|\"[^\"]+\"|'[^']+'):(?:\s+(.*))?$", item)
            if m and not item.startswith(("{", "[")):
                # `- name: x` → item_key.name, 같은 항목의 다음 키는 들여쓰기 indent+2 로 이어진다
                stack.append((indent, item_key))
                sub_key, sub_val = _unquote(m.group(1)), (m.group(2) or "").strip()
                if sub_val:
                    _put(cur, "%s.%s" % (item_key, sub_key), sub_val)
                else:
                    stack.append((indent + 1, "%s.%s" % (item_key, sub_key)))
            elif item:
                _put(cur, item_key, item)
            continue
        m = re.match(r"^([^\s:\"'][^:]*?|\"[^\"]+\"|'[^']+'):(?:\s+(.*))?$", body)
        if not m:
            continue
        key = _unquote(m.group(1))
        value = (m.group(2) or "").strip()
        path = "%s.%s" % (parent, key) if parent else key
        if value in ("|", ">", "|-", ">-", "|+", ">+"):
            block = (path, indent, [], value.startswith(">"))
        elif value == "":
            stack.append((indent, path))
        else:
            _put(cur, path, value)
    if block is not None:
        cur[block[0]] = (" " if block[3] else "\n").join(block[2]).strip()
    docs.append(cur)
    return [d for d in docs if d]


def parse_properties(text: str) -> dict:
    out = {}
    pending = ""
    for raw in text.splitlines():
        line = pending + raw.strip()
        pending = ""
        if line.endswith("\\"):
            pending = line[:-1]
            continue
        if not line or line.startswith(("#", "!")):
            continue
        m = re.match(r"^((?:\\.|[^=:\s])+)\s*[=:\s]\s*(.*)$", line)
        if m:
            out[m.group(1).replace("\\", "")] = m.group(2).strip()
        else:
            out[line] = ""
    return out


def _doc_profile(doc: dict):
    return doc.get("spring.config.activate.on-profile") or doc.get("spring.profiles")


def _load_file(path: Path) -> list:
    """파일 → [(profile|None, dict)] — yml 다중 문서의 on-profile 문서는 해당 프로필 계층으로 간다."""
    text = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix == ".properties":
        return [(None, parse_properties(text))]
    return [(_doc_profile(d), d) for d in parse_yaml(text)]


def placeholders(text: str) -> list:
    """최상위 `${key:default}` 목록 [(시작, 끝, key, default|None)] — 중첩 `${a:${b:c}}` 는 깊이를 세어 자른다.

    key/default 는 최상위 `:` 에서 나눈다(중첩 플레이스홀더 안의 `:` 는 무시). 닫히지 않은 `${` 는 무시한다."""
    out, i, n = [], 0, len(text)
    while i < n:
        begin = text.find("${", i)
        if begin < 0:
            break
        depth, k, colon = 1, begin + 2, None
        while k < n and depth:
            if text.startswith("${", k):
                depth += 1
                k += 2
                continue
            if text[k] == "}":
                depth -= 1
                if depth == 0:
                    break
            elif text[k] == ":" and depth == 1 and colon is None:
                colon = k
            k += 1
        if depth:
            break
        inner_end = k
        if colon is None:
            key, default = text[begin + 2:inner_end], None
        else:
            key, default = text[begin + 2:colon], text[colon + 1:inner_end]
        out.append((begin, inner_end + 1, key.strip(), default))
        i = inner_end + 1
    return out


def _dedupe(items: list) -> list:
    return list(dict.fromkeys(items))


# ─── 해석기 ────────────────────────────────────────────────────────────────────

class PropSource:
    """계층별 프로퍼티. `layers` 는 높은 우선순위부터 [(source, dict)]."""

    def __init__(self, layers: list):
        self.layers = layers

    def get(self, key: str):
        """(값|None, 출처). 값 안의 플레이스홀더도 펼친다(못 펼치면 원문 그대로)."""
        for source, data in self.layers:
            if key in data:
                value = data[key]
                expanded, _src, missing = self._expand(value, 1)
                return (expanded if not missing else value), source
        return None, None

    def has(self, key: str) -> bool:
        return any(key in data for _s, data in self.layers)

    def keys(self) -> set:
        out = set()
        for _s, data in self.layers:
            out.update(data)
        return out

    def expand(self, text):
        """`${a:b}` / `#{'${a}'}` 를 펼친다 → (값|None, 출처, 미해석 키 목록).

        출처는 첫 플레이스홀더의 출처(`prop|profile:<p>|application|default`), 플레이스홀더가 없으면 None 이다.
        `#{…}` 가 `'${…}'` 감싸기가 아닌 SpEL 이면 그 식 전체를 미해석 키로 돌려준다."""
        return self._expand(text, 0)

    def _expand(self, text, depth):
        if text is None:
            return None, None, []
        text = str(text)
        spel = _SPEL_WRAP.match(text.strip())
        if spel:
            text = spel.group(1)
        elif "#{" in text:
            return None, None, [text.strip()]
        if depth > _MAX_DEPTH:
            return None, None, [text]
        first_source = [None]
        missing = []
        out, pos = [], 0
        for begin, finish, key, default in placeholders(text):
            out.append(text[pos:begin])
            pos = finish
            original = text[begin:finish]
            value, source = None, None
            for layer, data in self.layers:
                if key in data:
                    value, _s, sub_missing = self._expand(data[key], depth + 1)
                    if sub_missing:
                        missing.extend(sub_missing)
                        value = None
                    source = layer
                    break
            else:
                if default is not None:
                    value, sub_source, sub_missing = self._expand(default, depth + 1)
                    if sub_missing:
                        missing.extend(sub_missing)
                        value = None
                    source = sub_source or "default"     # 기본값이 다시 플레이스홀더면 그 해석 출처
                else:
                    missing.append(key)
            if value is None:
                out.append(original)
                continue
            if first_source[0] is None:
                first_source[0] = source
            out.append(value)
        out.append(text[pos:])
        if missing:
            return None, first_source[0], _dedupe(missing)
        return "".join(out), first_source[0], []


def _res_dir(root, resource_roots) -> Path:
    """설정 파일을 읽을 리소스 루트 — resource_roots(프로젝트 루트 기준 상대 또는 절대) 중 application.* 가 처음 있는 것(없으면 첫 루트).
    None 이면 src/main/resources (지금 동작)."""
    base = Path(root)
    if not resource_roots:
        return base / "src" / "main" / "resources"
    dirs = [base / r for r in resource_roots]
    for d in dirs:
        if any((d / n).exists() for n in ("application.yaml", "application.yml", "application.properties")):
            return d
    return dirs[0]


def resolve(root, profiles=None, cli_props=None, resource_roots=None) -> PropSource:
    """프로젝트 루트의 src/main/resources 설정 → PropSource. resource_roots 가 있으면 그 루트들(4d §5.6)."""
    res = _res_dir(root, resource_roots)
    profiles = list(profiles or [])
    base: dict = {}
    by_profile = {p: {} for p in profiles}
    for name in ("application.yaml", "application.yml", "application.properties"):    # 같은 위치에서는 properties 가 yml 을 이긴다(Boot)
        path = res / name
        if not path.exists():
            continue
        for prof, data in _load_file(path):
            if prof is None:
                base.update(data)
            else:
                for p in [x.strip() for x in str(prof).split(",")]:
                    if p in by_profile:
                        by_profile[p].update(data)
    for p in profiles:
        for name in ("application-%s.yaml" % p, "application-%s.yml" % p, "application-%s.properties" % p):
            path = res / name
            if path.exists():
                for _prof, data in _load_file(path):
                    by_profile[p].update(data)
    layers = [("prop", dict(cli_props or {}))]
    for p in reversed(profiles):                       # 뒤에 준 프로필 우선
        layers.append(("profile:%s" % p, by_profile[p]))
    layers.append(("application", base))
    return PropSource(layers)


def parse_cli_props(items) -> dict:
    """`--prop k=v` 목록 → 사전 (`=` 없는 항목은 ValueError)."""
    out = {}
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise ValueError("--prop 은 key=value 형식이어야 함: %r" % item)
        out[key.strip()] = value
    return out
