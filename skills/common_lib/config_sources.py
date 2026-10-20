"""비 Boot 설정 출처 해석 (spec §6.4) — Boot application.* 는 spring_props.py 가 맡고, 이 모듈은 다음 6종만 본다:
@PropertySource(classpath:) · XML <context:property-placeholder> · System.getProperty · classpath Properties.load(getResourceAsStream)
· 파일 시스템 Properties.load(→ config_source_dynamic:) · 원격 설정(→ config_source_dynamic:).
origin = 그 출처를 선언한 Java 파일 경로 문자열 또는 "xml:<classpath 상대 경로>" — 진입점은 자기 폐포의 origin 만 본다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

_PROP_SOURCE = re.compile(r'@PropertySource\s*\(\s*(?:value\s*=\s*)?\{?\s*"classpath:([^"]+)"')
_PLACEHOLDER_XML = re.compile(r'<context:property-placeholder\s+[^>]*\blocation\s*=\s*"classpath:([^"]+)"')
_SYSPROP = re.compile(r'System\s*\.\s*getProperty\s*\(\s*"([^"]+)"\s*(?:,\s*"([^"]*)")?\s*\)')
_RES_STREAM = re.compile(r'getResourceAsStream\s*\(\s*"/?([^"]+\.properties)"\s*\)')
_FS_STREAM = re.compile(r'new\s+(?:[\w.]+\.)?(?:FileInputStream|FileReader)\s*\(\s*"([^"]+)"|(?:[\w.]+\.)?Files\s*\.\s*new(?:InputStream|BufferedReader)\s*\(\s*(?:[\w.]+\.)?(?:Path\s*\.\s*of|Paths\s*\.\s*get)\s*\(\s*"([^"]+)"')   # 패키지 한정 이름 허용 (#2)
_LOAD = re.compile(r'\.\s*load\s*\(')
_DYNAMIC = re.compile(r'\b(ConfigServicePropertySourceLocator|ConfigClientProperties)\b|\.\s*load\s*\(\s*new\s+URL\s*\(')
_VALUE_KEY = re.compile(r'\$\{([^}:]+)(?::([^}]*))?\}')
_JDBC_JAVA = re.compile(r'"(jdbc:[a-z0-9]+:[^"]+)"')
_JDBC_XML = re.compile(r'value\s*=\s*"(jdbc:[a-z0-9]+:[^"$]+)"')
_HTTP_JAVA = re.compile(r'"(https?://[^"\s]+)"')                      # ${…:http…} 기본값은 "${ 로 시작하므로 걸리지 않는다
_HTTP_XML = re.compile(r'<property\s+[^>]*\bvalue\s*=\s*"(https?://[^"$]+)"')   # xmlns·schemaLocation 은 property 값이 아니다
_PRIORITY = {"classpath_file": 0, "property_source": 1, "placeholder": 2, "sysprop": 3}


def _read_properties(path: Path) -> dict:
    out = {}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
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


def scan(project) -> dict:
    res = Path(project.root) / "src" / "main" / "resources"
    sources, dynamic, hardcoded, http = [], [], [], []

    def file_source(rel, kind, origin):
        sources.append({"kind": kind, "file": rel, "origin": origin, "values": _read_properties(res / rel)})

    for fqn, text in sorted(project.classes.items()):
        origin = str(project.files[fqn])
        for rel in _PROP_SOURCE.findall(text):
            file_source(rel, "property_source", origin)
        for key, default in _SYSPROP.findall(text):
            sources.append({"kind": "sysprop", "origin": origin, "values": {key: default or None}})
        if _LOAD.search(text):
            for rel in _RES_STREAM.findall(text):
                file_source(rel, "classpath_file", origin)
            for a, b in _FS_STREAM.findall(text):
                dynamic.append({"origin": origin, "reason": "config_source_dynamic: file system config %s" % (a or b)})
        m = _DYNAMIC.search(text)
        if m:
            dynamic.append({"origin": origin, "reason": "config_source_dynamic: remote config (%s)" % (m.group(1) or "URL")})
        for lit in _JDBC_JAVA.findall(_SYSPROP.sub("", text)):          # System.getProperty 의 기본값은 하드코딩으로 보지 않는다
            hardcoded.append({"origin": origin, "url": lit})
        for lit in _HTTP_JAVA.findall(_SYSPROP.sub("", text)):
            http.append({"origin": origin, "url": lit})
    for rel, text in sorted(project.xml.items()):
        for f in _PLACEHOLDER_XML.findall(text):
            file_source(f, "placeholder", "xml:" + rel)
        for lit in _JDBC_XML.findall(text):
            hardcoded.append({"origin": "xml:" + rel, "url": lit})
        for lit in _HTTP_XML.findall(text):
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


def keys_used(texts) -> list:
    keys = []
    for t in texts:
        for k, _d in _VALUE_KEY.findall(t or ""):
            if k not in keys:
                keys.append(k)
        for k, _d in _SYSPROP.findall(t or ""):
            if k not in keys:
                keys.append(k)
    return keys


def role_of(key: str):
    k = key.lower()
    dbish = any(t in k for t in ("db", "datasource", "jdbc"))
    if dbish and re.search(r"(?:^|[.\-_])(?:jdbc-?)?url$", k):
        return "db_url"
    if dbish and re.search(r"(?:^|[.\-_])(?:user|username)$", k):
        return "db_user"
    if dbish and re.search(r"(?:^|[.\-_])(?:password|pass|pwd)$", k):
        return "db_password"
    if re.search(r"(?:base-?url|baseurl|endpoint|[.\-]url)$", k):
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

def overlay_content(src_text: str, kv: dict) -> str:
    """overlay 파일 내용 (spec §9.2) — 원본 줄을 보존하고 kv 키 줄만 값 교체(주석 줄은 그대로), 원본에 없는 키는 끝에 덧붙인다."""
    out, seen = [], set()
    for line in (src_text or "").splitlines():
        key = line.split("=", 1)[0].strip()
        if key in kv and not line.lstrip().startswith(("#", "!")):
            out.append("%s=%s" % (key, kv[key]))
            seen.add(key)
        else:
            out.append(line)
    out += ["%s=%s" % (k, v) for k, v in kv.items() if k not in seen]
    return "\n".join(out) + "\n"


def overlay_files(overrides, values: dict, project_dir) -> dict:
    """진입점 하나의 overlay_file overrides → {classpath 파일: 내용}. run-batch-job 실행기와 --probe-forms 가 함께 쓰는 규칙의 정본 (사전 점검 #9)."""
    by_file = {}
    for o in overrides or []:
        rel = (o.get("source") or {}).get("file")
        if o.get("via") == "overlay_file" and rel and values.get(o.get("role")):
            by_file.setdefault(rel, {})[o["key"]] = values[o["role"]]
    files = {}
    for rel, kv in by_file.items():
        src = Path(project_dir) / "src/main/resources" / rel
        files[rel] = overlay_content(src.read_text(encoding="utf-8") if src.is_file() else "", kv)
    return files
