"""비 Boot 설정 출처 해석 (spec §6.4) — Boot application.* 는 spring_props.py 가 맡고, 이 모듈은 다음 7종만 본다:
@PropertySource(classpath:) · XML <context:property-placeholder> · System.getProperty · System.getenv(4b, kind sysenv → via env)
· classpath Properties.load(getResourceAsStream) · 파일 시스템 Properties.load(→ config_source_dynamic:) · 원격 설정(→ config_source_dynamic:).
4b 는 local override 탐지(local_override)와 Java 타이밍 인자의 대입식 역추적(trace_java_expr, 4b spec §5.3)을 더한다.
origin = 그 출처를 선언한 Java 파일 경로 문자열 또는 "xml:<classpath 상대 경로>" — 진입점은 자기 폐포의 origin 만 본다.
"""
from __future__ import annotations

import ipaddress
import os
import re
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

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
_GETENV = re.compile(r'System\s*\.\s*getenv\s*\(\s*"([^"]+)"\s*\)')
_GETENV_OPT = re.compile(r'Optional\s*\.\s*ofNullable\s*\(\s*System\s*\.\s*getenv\s*\(\s*"([^"]+)"\s*\)\s*\)\s*\.\s*orElse\s*\(\s*"([^"]*)"\s*\)')
_GETENV_TERN = re.compile(r'System\s*\.\s*getenv\s*\(\s*"([^"]+)"\s*\)\s*!=\s*null\s*\?\s*System\s*\.\s*getenv\s*\(\s*"\1"\s*\)\s*:\s*"([^"]*)"')
_GETENV_MAP = re.compile(r'System\s*\.\s*getenv\s*\(\s*\)\s*\.\s*getOrDefault\s*\(\s*"([^"]+)"\s*,\s*"([^"]*)"\s*\)')
_PRIORITY = {"classpath_file": 0, "property_source": 1, "placeholder": 2, "sysprop": 3, "sysenv": 4}


def _getenv_defaults(text: str) -> dict:
    """System.getenv 키 → 기본값(Optional.ofNullable(..).orElse·삼항·getenv().getOrDefault 의 문자열 리터럴, 없으면 None)."""
    out = {}
    for rx in (_GETENV_OPT, _GETENV_TERN, _GETENV_MAP):
        for key, default in rx.findall(text):
            out.setdefault(key, default)
    for key in _GETENV.findall(text):
        out.setdefault(key, None)
    return out


def _strip_defaults(text: str, sysenv: bool = True) -> str:
    """System.getProperty(·sysenv 를 출처로 볼 때 getenv) 의 기본값 리터럴은 하드코딩 URL 로 보지 않는다."""
    for rx in ((_SYSPROP, _GETENV_OPT, _GETENV_TERN, _GETENV_MAP) if sysenv else (_SYSPROP,)):
        text = rx.sub("", text)
    return text


def read_properties(path: Path) -> dict:
    """classpath properties 파일 → {키: 값} (ISO-8859-1, 주석·빈 줄 무시). quartz_props 도 쓴다."""
    return _read_properties(path)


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


def _resource_roots(project, resource_roots) -> tuple:
    """scan 의 리소스 루트(절대): 인자(프로젝트 루트 기준 상대 또는 절대) → Project.resource_dirs() → src/main/resources (4d §5.6)."""
    root = Path(project.root)
    if resource_roots is not None:
        return tuple(root / r for r in resource_roots)
    dirs = getattr(project, "resource_dirs", None)
    return tuple(dirs()) if callable(dirs) else (root / "src" / "main" / "resources",)


def _first_existing(roots, rel: str) -> Path:
    for base in roots:
        if (base / rel).is_file():
            return base / rel
    return roots[0] / rel


def scan(project, sysenv: bool = True, resource_roots=None) -> dict:
    """sysenv=False: System.getenv 를 출처로 보지 않는다(4a 판정 그대로). F2 처럼 실행기가 env 주입을 하지 않는 소비자가 쓴다 —
    출처로 보면 getenv 의 DB URL·base URL 이 재정의 가능으로 보여 조용히 버려진다(fail-open).
    resource_roots: classpath 파일 출처를 찾을 리소스 루트(None 이면 project 의 루트 — 레이아웃 없이 만든 Project 는 src/main/resources).
    `source.file` 은 루트 상대 경로 그대로다."""
    roots = _resource_roots(project, resource_roots)
    sources, dynamic, hardcoded, http = [], [], [], []

    def file_source(rel, kind, origin):
        sources.append({"kind": kind, "file": rel, "origin": origin, "values": _read_properties(_first_existing(roots, rel))})

    for fqn, text in sorted(project.classes.items()):
        origin = str(project.files[fqn])
        for body in _PROP_SOURCE.findall(text):
            for item in _STRING.findall(body):
                _location(item, "property_source", origin, file_source, dynamic)
        for key, default in _SYSPROP.findall(text):
            lit = _LITERAL.fullmatch(default or "")
            sources.append({"kind": "sysprop", "origin": origin, "values": {key: lit.group(1) if lit else None}})
        for key, default in (sorted(_getenv_defaults(text).items()) if sysenv else []):
            sources.append({"kind": "sysenv", "origin": origin, "values": {key: default}})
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
        for lit in _JDBC_JAVA.findall(_strip_defaults(text, sysenv)):          # System.getProperty·getenv 의 기본값은 하드코딩으로 보지 않는다
            hardcoded.append({"origin": origin, "url": lit})
        for lit in _HTTP_JAVA.findall(_strip_defaults(text, sysenv)):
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


WIREMOCK_PORT = 8080                                   # compose wiremock 컨테이너 포트 (spec §6.3 — 별칭은 이 포트의 http 만)
_HOST_NAME = re.compile(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*")
NOT_ALIASABLE = ("localhost", "db", "wiremock", "batch", "scheduled", "scheduled-inject")   # 자기 자신·compose 서비스 이름과 겹치면 안 된다 — 별칭 거부 목록의 정본(render_plain 도 이것을 쓴다)


def alias_ok(name: str) -> bool:
    """WireMock 샌드박스 별칭으로 쓸 수 있는 이름인가 — 소문자 DNS 이름 꼴, IP 리터럴 아님, 거부 목록 밖."""
    if not isinstance(name, str) or name in NOT_ALIASABLE or not _HOST_NAME.fullmatch(name):
        return False
    try:
        ipaddress.ip_address(name)
        return False
    except ValueError:
        return True


def _split_url(url: str):
    """(scheme, host, port) — 기본 포트를 채운다. 해석 못 하면 None."""
    try:
        u = urlsplit(url)
        port = u.port
    except ValueError:
        return None
    scheme = (u.scheme or "").lower()
    if scheme not in ("http", "https") or not u.hostname:
        return None
    return scheme, u.hostname, port or (443 if scheme == "https" else 80)


def external_hosts(index: dict, origins=None) -> list:
    """하드코딩 http(s) 리터럴(scan 의 hardcoded_http)의 `scheme://host:port` 목록(정렬·중복 제거, spec §6.3).
    origins 가 주어지면 그 출처의 리터럴만 본다(진입점 폐포). inspect-batch 탐지기의 external_hosts 와 prepare-test-env 의 별칭이 같은 헬퍼를 쓴다."""
    out = set()
    for h in index.get("hardcoded_http", []):
        if origins is not None and h.get("origin") not in origins:
            continue
        parts = _split_url(h.get("url") or "")
        if parts:
            out.add("%s://%s:%d" % parts)
    return sorted(out)


def wiremock_aliases(hosts, port: int = WIREMOCK_PORT) -> list:
    """external_hosts 중 WireMock 샌드박스 별칭으로 돌릴 수 있는 호스트 이름 — http 이고 포트가 WireMock 포트와 같은 것만.
    https·다른 포트는 external_url_hardcoded: 대상이다(호출자가 판정). localhost·IP 리터럴·compose 서비스 이름·DNS 이름 꼴이 아닌 것은 뺀다."""
    out = set()
    for h in hosts or []:
        parts = _split_url(h)
        if not parts or parts[0] != "http" or parts[2] != port:
            continue
        if alias_ok(parts[1]):
            out.add(parts[1])
    return sorted(out)


def all_origins(index: dict) -> set:
    return ({s["origin"] for s in index["sources"]} | {d["origin"] for d in index["dynamic"]} | {h["origin"] for h in index["hardcoded_jdbc"]}
            | {h["origin"] for h in index.get("hardcoded_http", [])})


def resolve(index: dict, key: str, origins) -> Optional[dict]:
    for s in index["sources"]:
        if s["origin"] in origins and key in s["values"]:
            src = {"kind": s["kind"]}
            if "file" in s:
                src["file"] = s["file"]
            if s["kind"] in ("sysprop", "sysenv"):
                src["default"] = s["values"][key]
            return {"key": key, "value": s["values"][key], "source": src}
    return None


def _placeholder_keys(text: str, keys: list) -> None:
    for k, default in _VALUE_KEY.findall(text or ""):
        if k not in keys:
            keys.append(k)
        if default and "${" in default:
            _placeholder_keys(default + "}", keys)                     # ${a:${b}} 중첩 기본값


def keys_used(texts, sysenv: bool = True) -> list:
    keys = []
    for t in texts:
        _placeholder_keys(t, keys)
        for k in _GETPROP.findall(t or "") + (sorted(_getenv_defaults(t or "")) if sysenv else []):
            if k not in keys:
                keys.append(k)
    return keys


_DB_TOKENS = ("db", "datasource", "jdbc", "database")


_QUARTZ_DS_KEY = re.compile(r"org\.quartz\.dataSource\.[\w-]+\.(URL|user|password)")
_QUARTZ_DS_ROLE = {"URL": "db_url", "user": "db_user", "password": "db_password"}


def role_of(key: str):
    q = _QUARTZ_DS_KEY.fullmatch(key or "")                    # Quartz 관리 DataSource 키(4b F3·F5) — camelCase dataSource 가 토큰 규칙에서 DB 로 안 잡힌다
    if q:
        return _QUARTZ_DS_ROLE[q.group(1)]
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


# env override 키 금지 목록 — 호스트 docker CLI 환경 오염(DOCKER_HOST·PATH·LD_*·프록시·TLS 신뢰 등) 방지. ScheduledLauncher.java 의
# ENV_KEY_DENY_* 와 동일(selftest 가 대조). 비교는 대소문자 무시(key.upper()), 문자 집합 [A-Z_][A-Z0-9_]* 밖은 거부.
# 넓은 접두(PYTHON·JAVA_·GO·GIT_·XDG_ 등)는 PYTHONISTA_MODE·JAVA_APP_PROFILE·GOOD_KEY 같은 정당한 앱 키도 막는다 — fail closed 를 택한 trade-off.
# 막힌 키는 via None → config_source_dynamic: 으로 드러나며, 필요하면 사용자가 앱 키 이름을 바꾸거나 수동으로 승격한다.
ENV_KEY_DENY_PREFIXES = ("DOCKER_", "COMPOSE_", "LD_", "DYLD_", "BUILDKIT_", "PYTHON", "NODE_", "JAVA_", "JDK_", "_JAVA_", "BBTG_",
                         "GO", "XDG_", "GIT_", "SSH_", "CONTAINERS_", "MALLOC_", "AWS_", "GOOGLE_", "AZURE_", "RES_")
ENV_KEY_DENY_NAMES = frozenset({"PATH", "HOME", "USER", "SHELL", "TMPDIR", "BASH_ENV", "ENV", "IFS", "PS4", "PROMPT_COMMAND",
                                "NODE_OPTIONS", "JAVA_TOOL_OPTIONS", "JDK_JAVA_OPTIONS", "_JAVA_OPTIONS", "CLASSPATH", "TZ",
                                "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY", "SSL_CERT_FILE", "SSL_CERT_DIR", "KUBECONFIG",
                                "SSH_AUTH_SOCK", "CONTAINER_HOST", "DOCKER_CONFIG", "GLIBC_TUNABLES",
                                "LOCALDOMAIN", "HOSTALIASES", "PERL5OPT", "RUBYOPT", "ZDOTDIR"})
_ENV_KEY_CHARSET = re.compile(r"[A-Z_][A-Z0-9_]*")


def is_env_key_allowed(key: str) -> bool:
    """env 로 넘겨도 되는 키인가 — 문자 집합(Java ENV_KEY 와 같음) + 금지 이름·접두(대소문자 무시)."""
    if not isinstance(key, str) or not _ENV_KEY_CHARSET.fullmatch(key):
        return False
    up = key.upper()
    return up not in ENV_KEY_DENY_NAMES and not up.startswith(ENV_KEY_DENY_PREFIXES)


# agent selftest 전용 스위치 접두(bbtg.agent.test.fail-transform·fail-cron) — 앱 설정 키가 -D 재정의로 이 스위치를 켜지 못하게 한다(4c Task 9).
AGENT_TEST_PROP_PREFIX = "bbtg.agent.test."


def is_jvm_prop_key_allowed(key: str) -> bool:
    """JAVA_TOOL_OPTIONS -D 로 넘겨도 되는 키인가 — agent 시험 스위치 접두(대소문자 무시)는 거부."""
    return isinstance(key, str) and not key.lower().startswith(AGENT_TEST_PROP_PREFIX)


def checked_via(adapter, source: dict, key: str):
    """adapter.override_via 의 유일한 호출 지점 — via=env 이면서 금지 키, via=jvm_sysprop 이면서 agent 시험 스위치 키면 None
    (재정의 수단 없음 → config_source_dynamic:, fail closed). 탐지기(detect_executor·detect_quartz_plain)도 반드시 이 함수를 거친다
    (selftest 가 호출 지점 수를 고정)."""
    via = adapter.override_via(source)
    if via == "env" and not is_env_key_allowed(key):
        return None
    if via == "jvm_sysprop" and not is_jvm_prop_key_allowed(key):
        return None
    return via


def overrides(index: dict, keys, adapter, origins, roles=None) -> list:
    """역할이 있는 키마다 {key, source, via, role} — via 는 런타임 어댑터가 정한다(요구사항 REQ-521 표).
    roles: {키: 역할} — 탐지기가 아는 역할(schedule·cohabitant_schedule 등, 4b spec §8.1)을 이름 규칙(role_of)보다 먼저 쓴다."""
    out = []
    for key in sorted(keys):
        role = (roles or {}).get(key) or role_of(key)
        info = resolve(index, key, origins) if role else None
        if info is None:
            continue
        via = checked_via(adapter, info["source"], key)  # 금지 키 env 는 None → config_source_dynamic: (fail closed)
        out.append({"key": key, "source": info["source"], "via": via, "role": role})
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


BATCH_APPLIABLE_VIAS = ("jvm_sysprop", "overlay_file")     # run-batch-job·--probe-forms 가 실제로 주입하는 수단 (env 는 없음)


def unresolved_overrides(overrides, values: dict, name: str = "", appliable=BATCH_APPLIABLE_VIAS) -> list:
    """적용할 override 인데 role 값이 비어 있거나 알 수 없는 것, 또는 소비자가 적용할 수 없는 via(예: F2 실행기의 env)인 것
    → override_unverified: 사유 목록 (fail closed — 조용히 버리면 batch 가 앱 원래 설정으로 돈다).
    via None(재정의 수단 없음)은 판정 단계의 config_source_dynamic: 사유가 이미 막는다. run-batch-job 사전 검사와 --probe-forms 가 함께 쓴다."""
    who = (name + " ") if name else ""
    out = []
    for o in overrides or []:
        via = o.get("via")
        if via is None:
            continue
        if via not in appliable:
            out.append("override_unverified: %s%s via %s is not supported by this runner (supported: %s)"
                       % (who, o.get("key"), via, ", ".join(appliable)))
        elif not values.get(o.get("role")):
            out.append("override_unverified: %s%s has no value for role %r (runtime.json container_db / wiremock base URL) — re-run prepare-test-env"
                       % (who, o.get("key"), o.get("role")))
    return out


def contained_path(base, rel: str) -> Path:
    """base 안의 상대 경로 rel → 해석된 절대 경로. 절대 경로·`..` 조각·(심볼릭 링크 포함) 해석 결과가 base 밖이면 ValueError.
    overlay 원본 읽기(src/main/resources)와 overlay 쓰기(bbtg-overlay/<tid>)가 함께 쓴다 — 경로는 SUT 소스·batch-map 에서 온다."""
    rel = str(rel or "")
    parts = rel.replace("\\", "/").split("/")
    if not rel or rel.startswith(("/", "\\")) or os.path.isabs(rel) or re.match(r"[A-Za-z]:", rel) or ".." in parts:
        raise ValueError("path %r must be relative without '..'" % rel)
    root = Path(base).resolve()
    target = (root / rel).resolve()
    if root not in target.parents:
        raise ValueError("path %r resolves outside %s" % (rel, root))
    return target


def write_overlay(d, files: dict, transform=None) -> Path:
    """{상대 경로: 내용} 을 overlay 디렉터리 d 아래에만 쓴다(밖이면 ValueError — 아무것도 쓰기 전에 전부 검사). 해석된 d 를 돌려준다.
    run-batch-job write_launch_overlay 와 --probe-forms 가 함께 쓴다 (BatchLauncher.writeOverlay 와 같은 규칙)."""
    root = Path(d).resolve()
    targets = []
    for rel, content in files.items():
        try:
            targets.append((contained_path(root, rel), content))
        except ValueError as exc:
            raise ValueError("overlay 경로가 디렉터리 밖: %s (%s)" % (rel, exc))
    for target, content in targets:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(transform(str(content)) if transform else str(content), encoding="utf-8")
    return root


DEFAULT_RESOURCE_ROOTS = ("src/main/resources",)


def overlay_files(overrides, values: dict, project_dir, resource_roots=None) -> dict:
    """진입점 하나의 overlay_file overrides → {classpath 파일: 내용}. run-batch-job 실행기와 --probe-forms 가 함께 쓰는 규칙의 정본 (사전 점검 #9).
    원본(classpath 리소스)이 없으면 일부 키만 든 overlay 가 원본을 가리게 되므로 override_unverified: 로 거부한다. 원본은 ISO-8859-1 로 읽는다.
    resource_roots: 원본을 차례로 찾을 리소스 루트(프로젝트 루트 기준 상대, 4d M-I3) — None 이면 src/main/resources(문구 바이트 불변)."""
    by_file = {}
    for o in overrides or []:
        rel = (o.get("source") or {}).get("file")
        if o.get("via") == "overlay_file" and rel and values.get(o.get("role")):
            by_file.setdefault(rel, {})[o["key"]] = values[o["role"]]
    roots = tuple(resource_roots) if resource_roots else DEFAULT_RESOURCE_ROOTS
    label = ", ".join(roots)
    files = {}
    for rel, kv in by_file.items():
        src = None
        for base in roots:
            try:
                cand = contained_path(Path(project_dir) / base, rel)
            except ValueError as exc:
                raise ValueError("override_unverified: overlay source %s is outside %s (%s)" % (rel, base, exc))
            if cand.is_file():
                src = cand
                break
        if src is None:
            raise ValueError("override_unverified: original %s not found under %s (cannot build a full overlay)" % (rel, label))
        files[rel] = overlay_content(src.read_bytes().decode("iso-8859-1"), kv)
    return files


# ─── 4b: 프로브 jvm_sysprop → overlay_file 폴백 (spec §8.3, REQ-521) ───
FILE_SOURCE_KINDS = ("property_source", "placeholder", "classpath_file")   # classpath 파일 출처 — overlay 로 덮을 수 있다
FALLBACK_SOURCE_KINDS = ("property_source", "placeholder")                 # -D 가 무시될 수 있는(local override) 파일 출처 — 폴백 대상


def overlay_fallback(overrides):
    """jvm_sysprop 이고 출처가 classpath 파일(property_source·placeholder, file 있음)인 override 를 overlay_file 로 바꾼 사본.
    바꿀 것이 없으면 None — 출처가 시스템 프로퍼티뿐이면 폴백하지 않는다. --probe-forms(재프로브)와 inspect-batch(소비)가 같은 규칙을 쓴다."""
    out, changed = [], False
    for o in overrides or []:
        src = o.get("source") or {}
        if o.get("via") == "jvm_sysprop" and src.get("kind") in FALLBACK_SOURCE_KINDS and src.get("file"):
            out.append(dict(o, via="overlay_file"))
            changed = True
        else:
            out.append(dict(o))
    return out if changed else None


def probe_via(overrides):
    """forms-probe.json entries[<이름>].via — classpath 파일 출처 override 에 적용한 via(없으면 전체 override 의 via). 둘 이상이면 "mixed", 없으면 None."""
    vias = {o.get("via") for o in overrides or [] if o.get("via") and (o.get("source") or {}).get("kind") in FILE_SOURCE_KINDS}
    vias = vias or {o.get("via") for o in overrides or [] if o.get("via")}
    return vias.pop() if len(vias) == 1 else ("mixed" if vias else None)



# ─── 4b: local override (spec §8.3) ───
_LOCAL_OVR_JAVA = re.compile(r'\.\s*setLocalOverride\s*\(\s*true\s*\)')
_SET_LOCATIONS = re.compile(r'\.\s*setLocations?\s*\(')
_CPR = re.compile(r'new\s+(?:[\w.]+\.)?ClassPathResource\s*\(\s*"([^"]+)"')
_PLACEHOLDER_TAG = re.compile(r'<context:property-placeholder\b[^>]*>')
_ATTR_LOCAL_OVR = re.compile(r'\blocal-override\s*=\s*"true"')
_ATTR_LOCATION = re.compile(r'\blocation\s*=\s*"([^"]*)"')


def _close_paren(text: str, open_idx: int) -> int:
    """text[open_idx] == '(' 에 맞는 ')' 위치 (문자열·문자 리터럴은 건너뛴다). 없으면 len(text)."""
    depth, i, n = 0, open_idx, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            j = i + 1
            while j < n and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def _cp_rel(loc: str) -> Optional[str]:
    loc = loc.strip()
    if loc.startswith("file:"):
        return None
    if loc.startswith("classpath:"):
        loc = loc[len("classpath:"):]
    return loc.lstrip("/") or None


def local_override(project) -> list:
    """local override 가 켜진 placeholder 의 classpath 파일 목록 (spec §8.3) — JavaConfig PropertySourcesPlaceholderConfigurer
    setLocalOverride(true) 와 같은 클래스의 setLocation(s)(new ClassPathResource("…")), XML <context:property-placeholder local-override="true">.
    이 파일의 키는 -D 재정의가 지므로 처음부터 overlay_file 로 기록한다(via_reason: local_override)."""
    out = set()
    for _fqn, text in sorted(project.classes.items()):
        if not _LOCAL_OVR_JAVA.search(text):
            continue
        for m in _SET_LOCATIONS.finditer(text):
            args = text[m.end():_close_paren(text, m.end() - 1)]
            for loc in _CPR.findall(args) + [s for s in _STRING.findall(args) if s.startswith("classpath:")]:
                if _cp_rel(loc):
                    out.add(_cp_rel(loc))
    for _rel, text in sorted(project.xml.items()):
        for tag in _PLACEHOLDER_TAG.findall(text):
            loc = _ATTR_LOCATION.search(tag)
            if _ATTR_LOCAL_OVR.search(tag) and loc:
                out |= {r for r in (_cp_rel(x) for x in loc.group(1).split(",")) if r}
    return sorted(out)


# ─── 4b: Java 타이밍 인자 역추적 (spec §5.3, REQ-514d·515b) ───
_NUM_LIT = re.compile(r"(\d[\d_]*)[lL]?")
_STR_ONLY = re.compile(r'"([^"]*)"')
_IDENT = re.compile(r"[A-Za-z_]\w*")
_CAST = re.compile(r"\(\s*(?:long|int|Long|Integer)\s*\)\s*(.+)", re.S)
_ISO_DUR = re.compile(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", re.I)
_VALUE_DECL = (r'@Value\s*\(\s*"\$\{\s*([^}:\s]+)\s*(?::([^}]*))?\}"\s*\)\s*(?:(?:private|protected|public|static|final|volatile|transient)\s+)*'
               r'[\w<>\[\].]+\s+%s\b')
_UNWRAP = {("Long", "parseLong"), ("Long", "valueOf"), ("Integer", "parseInt"), ("Integer", "valueOf"), ("Duration", "parse"), ("Duration", "ofMillis")}
_SYSPROP_CALLS = {("System", "getProperty"), ("Long", "getLong"), ("Integer", "getInteger")}
_TAIL_UNWRAP = ("toMillis", "longValue", "intValue")
_TYPE_LIT = re.compile(r"[\w.]+\s*\.\s*class")                 # Environment.getProperty 의 대상 타입 인자


def _split_top(text: str, sep: str) -> list:
    """최상위(괄호·문자열 밖)의 sep 문자로 나눈다."""
    parts, depth, cur, i, n = [], 0, [], 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            j = i + 1
            while j < n and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            cur.append(text[i:j + 1])
            i = j + 1
            continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == sep and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    parts.append("".join(cur))
    return parts


def _iso_ms(s: str):
    m = _ISO_DUR.fullmatch(s.strip())
    if not m or not any(m.groups()):
        return None
    h, mi, sec = int(m.group(1) or 0), int(m.group(2) or 0), float(m.group(3) or 0)
    return int(((h * 60 + mi) * 60 + sec) * 1000)


def _norm_default(v):
    if isinstance(v, str):
        if re.fullmatch(r"\s*\d[\d_]*\s*", v):
            return int(v.replace("_", ""))
        iso = _iso_ms(v)
        return iso if iso is not None else v
    return v


def _literal(arg: str):
    """(ok, 값) — 문자열 리터럴 내용 또는 정수 리터럴. 리터럴이 아니면 (False, None)."""
    a = arg.strip()
    m = _STR_ONLY.fullmatch(a)
    if m:
        return True, m.group(1)
    m = _NUM_LIT.fullmatch(a)
    if m:
        return True, int(m.group(1).replace("_", ""))
    return False, None


def _source(kind: str, key_arg: str, default_arg, extra=None) -> Optional[dict]:
    ok, key = _literal(key_arg)
    if not ok or not isinstance(key, str):
        return None
    default = None
    if default_arg is not None:
        _ok, default = _literal(default_arg)
    src = {"kind": kind}
    src.update(extra or {})
    return {"kind": "source", "source": src, "key": key, "default": _norm_default(default)}


def _any_assignment(name: str, text: str) -> Optional[str]:
    """text 안의 첫 NAME = <식>; (this.NAME = 포함) 우변(최상위 ; 까지)."""
    m = re.search(r"(?<![\w.=!<>])(?:this\s*\.\s*)?%s\s*=(?!=)" % re.escape(name), text or "")
    return _split_top(text[m.end():], ";")[0] if m else None


def _brace_depth(text: str, idx: int) -> int:
    depth, i = 0, 0
    while i < idx:
        ch = text[i]
        if ch in "\"'":
            j = i + 1
            while j < idx and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        depth += 1 if ch == "{" else -1 if ch == "}" else 0
        i += 1
    return depth


def _assignment(name: str, texts) -> Optional[str]:
    """NAME 의 대입식 우변 — 메서드 본문은 모든 대입, 클래스 범위는 필드 선언(클래스 본문 깊이의 `<type> NAME =`)과
    `this.NAME =` 만 본다(다른 메서드의 같은 이름 지역 변수를 따라가지 않는다)."""
    method_text, class_text = (tuple(texts) + ("", ""))[:2]
    rhs = _any_assignment(name, method_text)
    if rhs is not None:
        return rhs
    text = class_text or ""
    for m in re.finditer(r"[\w>\]]\s+%s\s*=(?!=)" % re.escape(name), text):
        if _brace_depth(text, m.start()) == 1:
            return _split_top(text[m.end():], ";")[0]
    m = re.search(r"\bthis\s*\.\s*%s\s*=(?!=)" % re.escape(name), text)
    return _split_top(text[m.end():], ";")[0] if m else None


def _props_file(name: str, texts) -> Optional[str]:
    """Properties 변수 NAME 이 classpath 파일에서 load 되면 그 파일 (load(getResourceAsStream(..)) 또는 load(<스트림 변수>))."""
    rx = re.compile(r"\b%s\s*\.\s*load\s*\(" % re.escape(name))
    for text in texts:
        for m in rx.finditer(text):
            args = text[m.end():_close_paren(text, m.end() - 1)]
            hit = _RES_STREAM.search(args)
            if not hit and _IDENT.fullmatch(args.strip()):
                hit = _RES_STREAM.search(_any_assignment(args.strip(), text) or "")       # 스트림 변수는 load 와 같은 본문의 지역 변수
            if hit:
                return hit.group(1)
    return None


def _call_parts(expr: str):
    """a.b(x).c(y) → [(name, args|None)]. 호출 체인 모양이 아니면 None."""
    out = []
    for part in _split_top(expr, "."):
        m = re.fullmatch(r"\s*(\w+)\s*(?:\((.*)\))?\s*", part, re.S)
        if not m:
            return None
        out.append((m.group(1), m.group(2)))
    while len(out) > 2 and out[0][0] == "java" and out[0][1] is None and out[1][1] is None:      # java.lang.System … 한정 이름
        out = out[2:]
    return out


def _trace(expr: str, method_text: str, class_text: str, hops: int, state: dict) -> Optional[dict]:
    e = (expr or "").strip()
    if e.startswith("this.") and _IDENT.fullmatch(e[5:].strip()):
        e = e[5:].strip()
    while e.startswith("(") and _close_paren(e, 0) == len(e) - 1:
        e = e[1:-1].strip()
    cast = _CAST.fullmatch(e)
    if cast:
        e = cast.group(1).strip()
    if not e:
        return None
    ok, lit = _literal(e)
    if ok:
        if isinstance(lit, int):
            return {"kind": "literal", "ms": lit}
        v = _norm_default(lit)
        return {"kind": "literal", "ms": v} if isinstance(v, int) else {"kind": "literal", "value": lit}
    tern = _split_top(e, "?")
    if len(tern) == 2:
        branches = _split_top(tern[1], ":")
        if len(branches) != 2:
            return None
        a, b = (_trace(x, method_text, class_text, hops, state) for x in branches)
        src, other = (a, branches[1]) if a and a["kind"] == "source" else (b, branches[0])
        if not src or src["kind"] != "source":
            return None
        okd, d = _literal(other)
        return dict(src, default=_norm_default(d)) if okd and src["default"] is None else src
    texts = (method_text or "", class_text or "")
    if _IDENT.fullmatch(e):
        if hops <= 0:
            return None
        for text in texts:
            v = re.search(_VALUE_DECL % re.escape(e), text)
            if v:
                return {"kind": "source", "source": {"kind": "boot_property"}, "key": v.group(1), "default": _norm_default(v.group(2))}
        rhs = _assignment(e, texts)
        return _trace(rhs, method_text, class_text, hops - 1, state) if rhs is not None else None
    parts = _call_parts(e)
    if not parts:
        return None
    names = tuple(n for n, _a in parts)
    if len(parts) > 1 and names[-1] in _TAIL_UNWRAP and (parts[-1][1] or "").strip() == "":
        return _trace(".".join(_split_top(e, ".")[:-1]), method_text, class_text, hops, state)
    args = [_split_top(a, ",") if a is not None and a.strip() else [] for _n, a in parts]
    if len(parts) == 2 and names in _UNWRAP and len(args[1]) == 1:
        if names == ("Duration", "parse"):
            state["format"] = "iso_duration"          # 재정의 값도 ISO-8601(PT…) 문자열이어야 한다
        return _trace(args[1][0], method_text, class_text, hops, state)
    if len(parts) == 2 and names in _SYSPROP_CALLS and len(args[1]) in (1, 2):
        return _source("sysprop", args[1][0], args[1][1] if len(args[1]) == 2 else None)
    if names == ("System", "getenv") and len(args[1]) == 1:
        return _source("sysenv", args[1][0], None)
    if names == ("System", "getenv", "getOrDefault") and not args[1] and len(args[2]) == 2:
        return _source("sysenv", args[2][0], args[2][1])
    if names == ("Optional", "ofNullable", "orElse") and len(args[1]) == 1 and len(args[2]) == 1:
        inner = _trace(args[1][0], method_text, class_text, hops, state)
        if not inner or inner["kind"] != "source":
            return None
        okd, d = _literal(args[2][0])
        return dict(inner, default=_norm_default(d)) if okd else inner
    if (len(parts) == 2 and names[1] == "getProperty" and parts[0][1] is None and len(args[1]) == 3 and names[0] != "System"
            and _TYPE_LIT.fullmatch(args[1][1].strip())):
        args[1] = [args[1][0], args[1][2]]                       # getProperty(k, T.class, d) → (k, d)
    elif (len(parts) == 2 and names[1] == "getProperty" and parts[0][1] is None and len(args[1]) == 2 and names[0] != "System"
            and _TYPE_LIT.fullmatch(args[1][1].strip())):
        args[1] = [args[1][0]]                                   # getProperty(k, T.class) → (k)
    if len(parts) == 2 and names[1] == "getProperty" and parts[0][1] is None and len(args[1]) in (1, 2) and names[0] != "System":
        default_arg = args[1][1] if len(args[1]) == 2 else None
        holder = names[0]
        if any(re.search(r"\bEnvironment\s+%s\b" % re.escape(holder), t) for t in texts):
            return _source("boot_property", args[1][0], default_arg)
        rel = _props_file(holder, texts)
        return _source("classpath_file", args[1][0], default_arg, {"file": rel}) if rel else None
    return None


def trace_java_expr(method_text: str, class_text: str, expr: str) -> Optional[dict]:
    """등록 호출의 타이밍 인자 식 → {"kind": "literal", "ms": n}(숫자가 아닌 문자열 리터럴이면 "value") 또는
    {"kind": "source", "source": {...}, "key": k, "default": d} 또는 None(정적이지 않음 → 호출자가 trigger_unavailable:).
    인식: @Value("${k:def}") 필드·파라미터, Environment.getProperty → boot_property(F7 cli_arg); System.getProperty·Long.getLong·
    Integer.getInteger → sysprop; System.getenv(+Optional.orElse·삼항·getOrDefault) → sysenv; classpath 에서 load 된 Properties 의
    getProperty → classpath_file. Long.parseLong·Integer.parseInt·valueOf·Duration.parse·Duration.ofMillis·.toMillis() 감싸기는 벗긴다.
    지역 변수·필드는 같은 메서드·클래스의 대입식을 1단계만 따라간다. "ms" 는 TimeUnit 환산 전 수치다(단위 환산은 호출자).
    결과의 "format": Duration.parse 를 벗겼으면 "iso_duration"(재정의 값을 ISO-8601 문자열로 넣어야 함), 그 밖은 "ms"(숫자).
    숫자가 아닌 문자열 리터럴(크론 등)에는 format 을 붙이지 않는다."""
    state = {}
    out = _trace(expr, method_text, class_text, 1, state)
    if out is None or (out["kind"] == "literal" and "ms" not in out):
        return out
    return dict(out, format=state.get("format", "ms"))
