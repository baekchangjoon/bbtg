"""비 Boot 설정 출처 해석 (spec §6.4) — Boot application.* 는 spring_props.py 가 맡고, 이 모듈은 다음 6종만 본다:
@PropertySource(classpath:) · XML <context:property-placeholder> · System.getProperty · classpath Properties.load(getResourceAsStream)
· 파일 시스템 Properties.load(→ config_source_dynamic:) · 원격 설정(→ config_source_dynamic:).
origin = 그 출처를 선언한 Java 파일 경로 문자열 또는 "xml:<classpath 상대 경로>" — 진입점은 자기 폐포의 origin 만 본다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

_PROP_SOURCE = re.compile(r'@PropertySource\s*\(([^)]*)\)')                       # 속성 본문 전체에서 문자열을 모두 본다 (배열·name= 순서 무관)
_STRING = re.compile(r'"([^"]*)"')
_PLACEHOLDER_XML = re.compile(r'<context:property-placeholder\s+[^>]*\blocation\s*=\s*"([^"]*)"')   # 쉼표 목록
_SYSPROP = re.compile(r'System\s*\.\s*getProperty\s*\(\s*"([^"]+)"\s*(?:,([^)]*))?\)')
_GETPROP = re.compile(r'\.\s*getProperty\s*\(\s*"([^"]+)"')                       # Properties.getProperty("k") 와 System.getProperty("k")
_LITERAL = re.compile(r'\s*"([^"]*)"\s*')
_RES_STREAM = re.compile(r'getResourceAsStream\s*\(\s*"/?([^"]+\.properties)"\s*\)')
_FS_ANY = re.compile(r'new\s+(?:[\w.]+\.)?(?:FileInputStream|FileReader)\s*\(|(?:[\w.]+\.)?Files\s*\.\s*new(?:InputStream|BufferedReader)\s*\(')
_FS_STREAM = re.compile(r'new\s+(?:[\w.]+\.)?(?:FileInputStream|FileReader)\s*\(\s*"([^"]+)"|(?:[\w.]+\.)?Files\s*\.\s*new(?:InputStream|BufferedReader)\s*\(\s*(?:[\w.]+\.)?(?:Path\s*\.\s*of|Paths\s*\.\s*get)\s*\(\s*"([^"]+)"')   # 패키지 한정 이름 허용 (#2)
_LOAD = re.compile(r'\.\s*load\s*\(')
_DYNAMIC = re.compile(r'\b(ConfigServicePropertySourceLocator|ConfigClientProperties)\b|\.\s*load\s*\(\s*new\s+URL\s*\(')
_VALUE_KEY = re.compile(r'\$\{\s*([^}:\s]+)\s*(?::([^}]*))?\}')
_JDBC_JAVA = re.compile(r'"(jdbc:[a-z0-9]+:[^"]+)"')
_JDBC_XML = re.compile(r'value\s*=\s*"(jdbc:[a-z0-9]+:[^"$]+)"')
_HTTP_JAVA = re.compile(r'"(https?://[^"\s]+)"')                      # ${…:http…} 기본값은 "${ 로 시작하므로 걸리지 않는다
_HTTP_XML = re.compile(r'<property\s+[^>]*\bvalue\s*=\s*"(https?://[^"$]+)"')   # xmlns·schemaLocation 은 property 값이 아니다
_SCHEMA_URL = re.compile(r'^https?://(?:(?:www\.)?w3\.org/|(?:www\.)?springframework\.org/schema|java\.sun\.com/|xmlns\.jcp\.org/|maven\.apache\.org/)')   # 네임스페이스·스키마 URL 은 외부 호출이 아니다
_PRIORITY = {"classpath_file": 0, "property_source": 1, "placeholder": 2, "sysprop": 3}


def _read_properties(path: Path) -> dict:
    out = {}
    try:
        lines = path.read_text(encoding="iso-8859-1").splitlines()
    except OSError:
        return out
    for line in lines:
        s = line.strip()
        if not s or s.startswith(("#", "!")):
            continue
        m = re.match(r"([^=:\s]+)\s*[=:]\s*(.*)$", s)
        if m:
            out[m.group(1)] = m.group(2).strip()
    return out


def _location(item: str, kind: str, origin: str, file_source, dynamic: list) -> None:
    """리소스 위치 하나: classpath: → 파일 출처(선행 / 제거), file: → config_source_dynamic:, 그 밖(name= 등)은 무시."""
    if item.startswith("classpath:"):
        file_source(item[len("classpath:"):].lstrip("/"), kind, origin)
    elif item.startswith("file:"):
        dynamic.append({"origin": origin, "reason": "config_source_dynamic: file system config %s" % item[len("file:"):]})


def scan(project) -> dict:
    res = Path(project.root) / "src" / "main" / "resources"
    sources, dynamic, hardcoded, http = [], [], [], []

    def file_source(rel, kind, origin):
        sources.append({"kind": kind, "file": rel, "origin": origin, "values": _read_properties(res / rel)})

    for fqn, text in sorted(project.classes.items()):
        origin = str(project.files[fqn])
        for body in _PROP_SOURCE.findall(text):
            for item in _STRING.findall(body):
                _location(item, "property_source", origin, file_source, dynamic)
        for key, default in _SYSPROP.findall(text):
            lit = _LITERAL.fullmatch(default or "")
            sources.append({"kind": "sysprop", "origin": origin, "values": {key: lit.group(1) if lit else None}})
        if _LOAD.search(text):
            for rel in _RES_STREAM.findall(text):
                file_source(rel, "classpath_file", origin)
            literals = [a or b for a, b in _FS_STREAM.findall(text)]
            for path in literals:
                dynamic.append({"origin": origin, "reason": "config_source_dynamic: file system config %s" % path})
            for _i in range(len(_FS_ANY.findall(text)) - len(literals)):      # File 인자·계산된 경로
                dynamic.append({"origin": origin, "reason": "config_source_dynamic: file system config (computed path)"})
        m = _DYNAMIC.search(text)
        if m:
            dynamic.append({"origin": origin, "reason": "config_source_dynamic: remote config (%s)" % (m.group(1) or "URL")})
        for lit in _JDBC_JAVA.findall(_SYSPROP.sub("", text)):          # System.getProperty 의 기본값은 하드코딩으로 보지 않는다
            hardcoded.append({"origin": origin, "url": lit})
        for lit in _HTTP_JAVA.findall(_SYSPROP.sub("", text)):
            if not _SCHEMA_URL.match(lit):
                http.append({"origin": origin, "url": lit})
    for rel, text in sorted(project.xml.items()):
        for loc in _PLACEHOLDER_XML.findall(text):
            for item in loc.split(","):
                _location(item.strip(), "placeholder", "xml:" + rel, file_source, dynamic)
        for lit in _JDBC_XML.findall(text):
            hardcoded.append({"origin": "xml:" + rel, "url": lit})
        for lit in _HTTP_XML.findall(text):
            if not _SCHEMA_URL.match(lit):
                http.append({"origin": "xml:" + rel, "url": lit})
    sources.sort(key=lambda s: _PRIORITY.get(s["kind"], 9))
    return {"sources": sources, "dynamic": dynamic, "hardcoded_jdbc": hardcoded, "hardcoded_http": http}


def all_origins(index: dict) -> set:
    return ({s["origin"] for s in index["sources"]} | {d["origin"] for d in index["dynamic"]} | {h["origin"] for h in index["hardcoded_jdbc"]}
            | {h["origin"] for h in index.get("hardcoded_http", [])})


def resolve(index: dict, key: str, origins) -> Optional[dict]:
    for s in index["sources"]:
        if s["origin"] in origins and key in s["values"]:
            src = {"kind": s["kind"]}
            if "file" in s:
                src["file"] = s["file"]
            if s["kind"] == "sysprop":
                src["default"] = s["values"][key]
            return {"key": key, "value": s["values"][key], "source": src}
    return None


def _placeholder_keys(text: str, keys: list) -> None:
    for k, default in _VALUE_KEY.findall(text or ""):
        if k not in keys:
            keys.append(k)
        if default and "${" in default:
            _placeholder_keys(default + "}", keys)                     # ${a:${b}} 중첩 기본값


def keys_used(texts) -> list:
    keys = []
    for t in texts:
        _placeholder_keys(t, keys)
        for k in _GETPROP.findall(t or ""):
            if k not in keys:
                keys.append(k)
    return keys


_DB_TOKENS = ("db", "datasource", "jdbc", "database")


def role_of(key: str):
    tokens = [x for x in re.split(r"[.\-_]", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "-", key).lower()) if x]
    if not tokens:
        return None
    last = tokens[-1]
    if last == "name" and len(tokens) > 1 and tokens[-2] == "user":
        last = "username"
    head = tokens[:-1]
    dbish = any(x in _DB_TOKENS for x in head) or last.startswith(("db", "jdbc"))
    if dbish and last in ("url", "dburl", "jdbcurl"):
        return "db_url"
    if dbish and last in ("user", "username", "dbuser", "dbusername"):
        return "db_user"
    if dbish and last in ("password", "passwd", "pass", "pwd", "dbpassword"):
        return "db_password"
    if last in ("url", "baseurl", "endpoint"):
        return "base_url"
    return None


def overrides(index: dict, keys, adapter, origins) -> list:
    """역할이 있는 키마다 {key, source, via, role} — via 는 런타임 어댑터가 정한다(요구사항 REQ-521 표)."""
    out = []
    for key in sorted(keys):
        role = role_of(key)
        info = resolve(index, key, origins) if role else None
        if info is None:
            continue
        out.append({"key": key, "source": info["source"], "via": adapter.override_via(info["source"]), "role": role})
    return out


def entry_reasons(index: dict, origins, ovs: list) -> list:
    out = [d["reason"] for d in index["dynamic"] if d["origin"] in origins]
    if not any(o.get("role") == "db_url" for o in ovs):
        lits = sorted({Path(h["origin"]).name for h in index["hardcoded_jdbc"] if h["origin"] in origins})
        if lits:
            out.append("jdbc_url_hardcoded: JDBC URL literal in %s" % ", ".join(lits))
        elif not out and ovs is not None and origins:
            out.append("config_source_dynamic: DB URL source not resolved statically")
    if not any(o.get("role") == "base_url" for o in ovs):          # S-I10: 재정의할 base URL 프로퍼티 없이 코드에 박힌 외부 URL → 격리 불가
        https = sorted({Path(h["origin"]).name for h in index.get("hardcoded_http", []) if h["origin"] in origins})
        if https:
            out.append("external_url_hardcoded: HTTP URL literal in %s (no overridable base URL property)" % ", ".join(https))
    out += ["config_source_dynamic: no override path for %s (source %s)" % (o["key"], (o.get("source") or {}).get("kind")) for o in ovs if o.get("via") is None]
    return out


def _uescape(ch: str) -> str:
    """한 문자를 \\uXXXX 로 — BMP 밖은 UTF-16 서로게이트 쌍 두 개(Properties.load 가 읽는 형태)."""
    cp = ord(ch)
    if cp > 0xFFFF:
        cp -= 0x10000
        return "\\u%04x\\u%04x" % (0xD800 + (cp >> 10), 0xDC00 + (cp & 0x3FF))
    return "\\u%04x" % cp


def _escape(text: str, key: bool = False) -> str:
    r"""Properties.store 규칙: \ 와 제어 문자, # ! = : 를 이스케이프하고 비 ASCII 는 \uXXXX. 선두 공백(키는 모든 공백)은 \ 로 이스케이프."""
    out = []
    for i, ch in enumerate(text):
        if ch == "\\":
            out.append("\\\\")
        elif ch in "\n\r\t\f":
            out.append({"\n": "\\n", "\r": "\\r", "\t": "\\t", "\f": "\\f"}[ch])
        elif ch in "#!=:":
            out.append("\\" + ch)
        elif ch == " " and (key or i == 0):
            out.append("\\ ")
        elif ord(ch) > 126 or ord(ch) < 32:
            out.append(_uescape(ch))
        else:
            out.append(ch)
    return "".join(out)


_LINE_KEY = re.compile(r"\s*([^\s=:#!][^\s=:]*)")


def _continues(line: str) -> bool:
    return (len(line) - len(line.rstrip("\\"))) % 2 == 1


def overlay_content(src_text: str, kv: dict) -> str:
    """overlay 파일 내용 (spec §9.2) — 원본 줄을 모두 보존하고 kv 키의 논리 줄(연속 줄 포함)만 값 교체한다(주석 줄은 그대로).
    원본에 없는 키는 끝에 덧붙인다. 값은 Properties.store 규칙으로 이스케이프하고 출력은 ASCII 만 쓴다(비 ASCII 원문도 \\uXXXX)."""
    lines = (src_text or "").splitlines()
    out, seen, i = [], set(), 0
    while i < len(lines):
        line = lines[i]
        m = None if line.lstrip().startswith(("#", "!")) else _LINE_KEY.match(line)
        replaced = m is not None and m.group(1) in kv
        if replaced:
            out.append("%s=%s" % (_escape(m.group(1), True), _escape(kv[m.group(1)])))
            seen.add(m.group(1))
        else:
            out.append(line)
        while _continues(line) and i + 1 < len(lines):
            i += 1
            line = lines[i]
            if not replaced:
                out.append(line)
        i += 1
    out += ["%s=%s" % (_escape(k, True), _escape(v)) for k, v in kv.items() if k not in seen]
    return re.sub(r"[^\x00-\x7e]", lambda c: _uescape(c.group(0)), "\n".join(out) + "\n")


def unresolved_overrides(overrides, values: dict, name: str = "") -> list:
    """jvm_sysprop·overlay_file override 인데 role 값이 비어 있거나 알 수 없는 것 → override_unverified: 사유 목록 (fail closed — 조용히 버리면 batch 가 앱 원래 설정으로 돈다).
    run-batch-job 사전 검사와 --probe-forms 가 함께 쓴다."""
    return ["override_unverified: %s%s has no value for role %r (runtime.json container_db / wiremock base URL) — re-run prepare-test-env"
            % ((name + " ") if name else "", o.get("key"), o.get("role"))
            for o in overrides or [] if o.get("via") in ("jvm_sysprop", "overlay_file") and not values.get(o.get("role"))]


def overlay_files(overrides, values: dict, project_dir) -> dict:
    """진입점 하나의 overlay_file overrides → {classpath 파일: 내용}. run-batch-job 실행기와 --probe-forms 가 함께 쓰는 규칙의 정본 (사전 점검 #9).
    원본(classpath 리소스)이 없으면 일부 키만 든 overlay 가 원본을 가리게 되므로 override_unverified: 로 거부한다. 원본은 ISO-8859-1 로 읽는다."""
    by_file = {}
    for o in overrides or []:
        rel = (o.get("source") or {}).get("file")
        if o.get("via") == "overlay_file" and rel and values.get(o.get("role")):
            by_file.setdefault(rel, {})[o["key"]] = values[o["role"]]
    files = {}
    for rel, kv in by_file.items():
        src = Path(project_dir) / "src/main/resources" / rel
        if not src.is_file():
            raise ValueError("override_unverified: original %s not found under src/main/resources (cannot build a full overlay)" % rel)
        files[rel] = overlay_content(src.read_bytes().decode("iso-8859-1"), kv)
    return files
