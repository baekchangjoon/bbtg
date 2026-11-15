# -*- coding: utf-8 -*-
"""Eclipse(.classpath) 정적 해석·컴파일 (4d spec §4.4·§4.6·§6.1 Eclipse 행, Task 20).

- `parse(root)`: `.classpath`(항목 순서 보존) + `.project`(이름) + `.settings/org.eclipse.jdt.core.prefs`.
- `resolve(model, root, opts)`: spec §4.4 표 11행 — 첫 미해석 항목에서 BuildUnsupported(닫힌 문구, reasons.py).
- `encoding(...)`/`encoding_of_file(...)`/`source_encodings(...)`: `.settings/org.eclipse.core.resources.prefs` — 가장 구체적인 키 우선
  `encoding//<file>` → 중간 폴더 → `encoding/<src path>` → `encoding/<project>` → UTF-8 (P-20 수정 Ruling — spec §4.4 3단계의 확장, Task 24 역전파).
- `compile(...)`: 도구 JDK javac → `<module>/.bbtg/build/classes` (IDE `output`(bin/)에는 쓰지 않는다). `-encoding` 은
  toolchain.javac_argv 의 encoding 인자로 정확히 한 번(P-18). 파일 단위 인코딩이 다른 소스는 그 인코딩으로 따로 컴파일한다(-cp 에 출력 포함).
- `copy_resources(...)`: 소스 루트의 비 Java 파일(including/excluding 적용)을 출력으로 복사.

SUT 무수정(REQ-535): `.classpath`·`.project`·`.settings/**`·`lib/**`·`bin/` 은 읽기만 한다. 쓰기는 `<root>/.bbtg/**` 뿐이다.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from common_lib import java_level
from common_lib.build_adapters import reasons
from common_lib.build_adapters.base import BuildFailed, BuildUnsupported

CLASSPATH_FILE = ".classpath"
PROJECT_FILE = ".project"
JDT_PREFS = ".settings/org.eclipse.jdt.core.prefs"
RESOURCES_PREFS = ".settings/org.eclipse.core.resources.prefs"
DEFAULT_ENCODING = "UTF-8"

JRE_CONTAINER = "org.eclipse.jdt.launching.JRE_CONTAINER"
USER_LIBRARY = "org.eclipse.jdt.USER_LIBRARY/"
JUNIT_CONTAINER = "org.eclipse.jdt.junit.JUNIT_CONTAINER"

PROJECTS_OUT = ".bbtg/build/projects"          # --eclipse-workspace 참조 프로젝트의 출력 (<root>/.bbtg/build/projects/<Name>/classes)
SOURCES_LIST = ".bbtg/build/sources-%d.txt"    # javac @argfile (그룹마다)
TAIL_LINES = 40

_ENTITY_DECL_B = re.compile(rb"<\x00?!\x00?E\x00?N\x00?T\x00?I\x00?T\x00?Y", re.I)   # UTF-16 선언 파일의 NUL 끼운 꼴도
_PREF_KEY = "org.eclipse.jdt.core.compiler."


class EclipseModelError(Exception):
    """`.classpath`·`.project` 를 읽을 수 없다 (어댑터가 build_unsupported: eclipse classpath unreadable 로 바꾼다)."""


@dataclass
class CpEntry:
    kind: str
    path: str
    output: Optional[str]
    including: tuple
    excluding: tuple
    test: bool
    attributes: dict
    exported: bool = False


@dataclass
class EclipseModel:
    project_name: str
    entries: tuple
    default_output: Optional[str]
    jre_container: Optional[str]
    prefs: dict


@dataclass
class Resolved:
    source_roots: tuple          # 프로젝트 루트 기준 상대 (posix)
    filters: dict                # src path → (including, excluding)
    classpath: tuple             # Path, 선언 순서 보존 (참조 프로젝트 출력 디렉터리 포함)
    java_release: Optional[int]
    reasons: tuple               # 판정에 영향을 주지 않는 기록(무시한 항목 등)
    projects: tuple = field(default=())   # ((name, other_root: Path, Resolved, out_dir: Path), …) — 먼저 컴파일할 참조 프로젝트


# ───────────────────────── 읽기 ─────────────────────────

def _read_xml(path: Path):
    """바이트로 읽어 DOCTYPE 의 <!ENTITY 선언을 파싱 전에 거부하고(billion-laughs — expat 2.2.8 은 확장 한도가 없다, Task 19 와 같은 규칙),
    바이트를 그대로 파서에 넘긴다(XML 선언의 encoding 을 존중 — fix round 1)."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise EclipseModelError("%s: %s" % (path.name, exc))
    if _ENTITY_DECL_B.search(data):
        raise EclipseModelError("%s: <!ENTITY declarations are not accepted" % path.name)
    try:
        return ET.fromstring(data)
    except (ET.ParseError, LookupError, ValueError) as exc:     # LookupError: 알 수 없는 선언 encoding
        raise EclipseModelError("%s: %s" % (path.name, exc))


def read_prefs(path: Path) -> dict:
    """Java properties 의 단순 부분집합 (key=value, `#`·`!` 주석, `\\:`·`\\=`·`\\\\` 이스케이프). 없으면 {}."""
    try:
        lines = path.read_text(encoding="latin-1").splitlines()
    except OSError:
        return {}
    out = {}
    for raw in lines:
        line = raw.strip()
        if not line or line[0] in "#!":
            continue
        match = re.match(r"((?:\\.|[^=:\\])*)\s*[=:]\s*(.*)$", line)
        if not match:
            continue
        key = re.sub(r"\\(.)", r"\1", match.group(1).strip())
        value = re.sub(r"\\(.)", r"\1", match.group(2).strip())
        out[key] = value
    return out


def _patterns(value: Optional[str]) -> tuple:
    return tuple(p for p in (value or "").split("|") if p)


def parse(root: Path) -> EclipseModel:
    root = Path(root)
    cp_el = _read_xml(root / CLASSPATH_FILE)
    entries, default_output, jre = [], None, None
    for el in cp_el.iter("classpathentry"):
        attrs = {a.get("name"): a.get("value") for a in el.iter("attribute") if a.get("name")}
        entry = CpEntry(kind=(el.get("kind") or "").strip(), path=(el.get("path") or "").strip(), output=el.get("output"),
                        including=_patterns(el.get("including")), excluding=_patterns(el.get("excluding")),
                        test=str(attrs.get("test", "")).lower() == "true", attributes=attrs,
                        exported=str(el.get("exported", "")).lower() == "true")
        if entry.kind == "output" and default_output is None:
            default_output = entry.path
        if entry.kind == "con" and entry.path.startswith(JRE_CONTAINER) and jre is None:
            jre = entry.path
        entries.append(entry)
    name = ""
    if (root / PROJECT_FILE).is_file():
        proj = _read_xml(root / PROJECT_FILE)
        name_el = proj.find("name")
        name = (name_el.text or "").strip() if name_el is not None else ""
    return EclipseModel(project_name=name or root.resolve().name, entries=tuple(entries), default_output=default_output,
                        jre_container=jre, prefs=read_prefs(root / JDT_PREFS))


# ───────────────────────── Java 수준 (§6.1) ─────────────────────────

def java_release(model: EclipseModel) -> Optional[int]:
    """`compiler.release=enabled` 일 때 compliance → codegen.targetPlatform → compiler.source → JRE_CONTAINER 의 JavaSE-X / J2SE-1.X.
    범위 검사는 호출자(java_level.level_reason)가 한다 — J2SE-1.5 는 5 를 돌려주고 java_level_unsupported 가 된다."""
    prefs = model.prefs or {}
    chain = []
    if prefs.get(_PREF_KEY + "release") == "enabled":
        chain.append(prefs.get(_PREF_KEY + "compliance"))
    chain += [prefs.get(_PREF_KEY + "codegen.targetPlatform"), prefs.get(_PREF_KEY + "source")]
    for value in chain:
        release = java_level.parse_release(value)
        if release is not None:
            return release
    if model.jre_container:
        last = model.jre_container.rstrip("/").rsplit("/", 1)[-1]
        if re.match(r"(?:JavaSE|J2SE)-", last):
            return java_level.parse_release(last)
    return None


# ───────────────────────── 해석 (§4.4 표) ─────────────────────────

def _project_ref(path: str) -> str:
    return "/" + path.lstrip("/").split("/", 1)[0]


def _lib_path(entry_path: str, root: Path, opts) -> Path:
    """lib 항목 경로 → 실제 Path. 상대 = 프로젝트 기준, `/` 시작 = 워크스페이스 경로 또는 절대 경로 (Task 20 판정 1)."""
    ws = getattr(opts, "eclipse_workspace", None) if opts is not None else None
    if not entry_path.startswith("/"):
        candidate = root / entry_path
        if not candidate.exists():
            raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_LIB_MISSING, entry_path))
        return candidate
    if ws:
        in_ws = Path(ws) / entry_path.lstrip("/")
        if in_ws.exists():
            return in_ws
    absolute = Path(entry_path)
    if absolute.exists():
        return absolute
    first = _project_ref(entry_path)
    if not ws and not Path(first).exists():               # 첫 경로 조각이 파일 시스템에 없다 = 워크스페이스 프로젝트 참조
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_PROJECT_REFERENCE, first))
    raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_LIB_MISSING, entry_path))


def _var_path(entry_path: str, opts) -> Path:
    name, _, rest = entry_path.partition("/")
    mapping = dict(getattr(opts, "eclipse_vars", None) or {}) if opts is not None else {}
    if name not in mapping:
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_CLASSPATH_VARIABLE, name))
    resolved = Path(mapping[name]) / rest if rest else Path(mapping[name])
    if not resolved.exists():
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_LIB_MISSING, str(resolved)))
    return resolved


def _user_library(name: str, opts) -> list:
    mapping = dict(getattr(opts, "eclipse_userlibs", None) or {}) if opts is not None else {}
    if name not in mapping:
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_USER_LIBRARY, name))
    directory = Path(mapping[name])
    if not directory.is_dir():
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_LIB_MISSING, str(directory)))
    return sorted(p for p in directory.glob("*.jar") if p.is_file())


def resolve(model: EclipseModel, root: Path, opts, _stack: tuple = ()) -> Resolved:
    """spec §4.4 표. classpath 는 선언 순서(같은 경로는 ordered_lib 가 첫 번째만 남긴다). 참조 프로젝트(`src` `/Other`)는
    `--eclipse-workspace` 아래를 같은 규칙으로 해석해 `projects` 에 두고(먼저 컴파일), 그 출력 디렉터리와 exported 항목을 classpath 에 넣는다."""
    root = Path(root)
    sources, filters, classpath, notes, projects = [], {}, [], [], []
    for entry in model.entries:
        kind, path = entry.kind, entry.path
        if kind == "src":
            if path.startswith("/"):
                classpath += _project(path, root, opts, projects, _stack + (str(root.resolve()),))
                continue
            if entry.test:
                notes.append("test source excluded: %s" % path)
                continue
            rel = path.strip("/") or "."
            sources.append(rel)
            filters[rel] = (entry.including, entry.excluding)
        elif kind == "lib":
            if entry.test:
                notes.append("test-only lib excluded: %s" % path)
                continue
            classpath.append(_lib_path(path, root, opts))
        elif kind == "var":
            classpath.append(_var_path(path, opts))
        elif kind == "con":
            if path.startswith(JRE_CONTAINER):
                continue                                           # Java 수준 증거만 (§6.1)
            if path.startswith(JUNIT_CONTAINER):
                notes.append("junit container ignored: %s" % path)
                continue
            if path.startswith(USER_LIBRARY):
                classpath += _user_library(path[len(USER_LIBRARY):], opts)
                continue
            raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_CONTAINER, path))
        elif kind == "output":
            continue                                               # 기본 출력 — bbtg 는 쓰지 않는다 (.bbtg/build/classes 에 컴파일)
        else:
            notes.append("unknown classpathentry kind ignored: %s" % kind)
    return Resolved(tuple(sources), filters, tuple(classpath), java_release(model), tuple(notes), tuple(projects))


def _project(path: str, root: Path, opts, projects: list, stack: tuple) -> list:
    """`src` `/Other` — --eclipse-workspace 가 없으면 사유. 있으면 <ws>/Other 를 해석해 projects 에 더하고 classpath 항목을 돌려준다."""
    ref = _project_ref(path)
    ws = getattr(opts, "eclipse_workspace", None) if opts is not None else None
    if not ws:
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_PROJECT_REFERENCE, ref))
    other_root = Path(ws) / ref.lstrip("/")
    if not (other_root / CLASSPATH_FILE).is_file() or str(other_root.resolve()) in stack:
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_PROJECT_REFERENCE, ref))
    try:
        other_model = parse(other_root)
    except EclipseModelError:
        raise BuildUnsupported(reasons.reason(reasons.ECLIPSE_PROJECT_REFERENCE, ref))
    other = resolve(other_model, other_root, opts, stack)
    out_dir = Path(root) / PROJECTS_OUT / ref.lstrip("/") / "classes"
    projects.extend(other.projects)
    projects.append((ref.lstrip("/"), other_root, other, out_dir))
    return [out_dir] + _exported(other_model, other_root, opts)


def _exported(model: EclipseModel, root: Path, opts) -> list:
    """참조 프로젝트의 exported="true" lib·var 항목 (Eclipse 런타임 classpath 규칙)."""
    out = []
    for entry in model.entries:
        if not entry.exported or entry.test:
            continue
        if entry.kind == "lib":
            out.append(_lib_path(entry.path, root, opts))
        elif entry.kind == "var":
            out.append(_var_path(entry.path, opts))
    return out


# ───────────────────────── 인코딩 ─────────────────────────

def _src_keys(src: str) -> tuple:
    return ("encoding//%s" % src, "encoding/%s" % src)


def encoding(root: Path, project_name: str, src_path: str) -> str:
    """소스 루트 수준 인코딩 — `encoding//<src>`·`encoding/<src>` → `encoding/<project>` → UTF-8 (파일·하위 폴더 키는 encoding_of_file)."""
    prefs = read_prefs(Path(root) / RESOURCES_PREFS)
    for key in _src_keys(src_path.strip("/")) + ("encoding/%s" % project_name,):
        if prefs.get(key):
            return prefs[key]
    return DEFAULT_ENCODING


def encoding_of_file(root: Path, project_name: str, src_path: str, file_rel: str) -> str:
    """P-20(수정, Ruling): 가장 구체적인 키 우선 — `encoding//<file>` → 가장 깊은 중간 폴더 키(`encoding//src/a/b`, `encoding//src/a`)
    → `encoding//<src>`·`encoding/<src>` → `encoding/<project>` → UTF-8. Eclipse 의 리소스 인코딩 상속과 같다."""
    prefs = read_prefs(Path(root) / RESOURCES_PREFS)
    src = src_path.strip("/")
    parts = file_rel.strip("/").split("/")
    keys = ["encoding//%s" % "/".join(parts)]
    for depth in range(len(parts) - 1, 0, -1):                 # 파일 바로 위 폴더부터 위로 (소스 루트 자신은 아래 단계)
        folder = "/".join(parts[:depth])
        if folder == src:
            break
        keys.append("encoding//%s" % folder)
    keys += list(_src_keys(src)) + ["encoding/%s" % project_name]
    for key in keys:
        if prefs.get(key):
            return prefs[key]
    return DEFAULT_ENCODING


# ───────────────────────── 소스·리소스 열거 ─────────────────────────

def _glob_rx(pattern: str):
    """Eclipse including/excluding 패턴(Ant 꼴, 소스 루트 기준) → 정규식. 끝이 `/` 이면 `/**`."""
    if pattern.endswith("/"):
        pattern += "**"
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile(out + r"\Z")


def _selected(rel: str, including: tuple, excluding: tuple) -> bool:
    if including and not any(_glob_rx(p).match(rel) for p in including):
        return False
    return not any(_glob_rx(p).match(rel) for p in excluding)


def _walk(root: Path, resolved: Resolved, java: bool) -> list:
    """[(src_rel, file_rel_to_src, Path)] — java=True 면 *.java, False 면 그 밖의 파일. 소스 루트 순서, 그 안은 정렬."""
    out = []
    for src in resolved.source_roots:
        base = root / src
        if not base.is_dir():
            continue
        including, excluding = resolved.filters.get(src, ((), ()))
        for path in sorted(p for p in base.rglob("*") if p.is_file()):
            rel = path.relative_to(base).as_posix()
            if (path.suffix == ".java") != java or not _selected(rel, including, excluding):
                continue
            out.append((src, rel, path))
    return out


def source_encodings(root: Path, project_name: str, resolved: Resolved) -> tuple:
    """(기본 인코딩, {프로젝트 기준 상대 파일: 인코딩}) — 기본 = 첫 소스 루트의 인코딩, 맵에는 기본과 다른 파일만."""
    root = Path(root)
    primary = encoding(root, project_name, resolved.source_roots[0]) if resolved.source_roots else DEFAULT_ENCODING
    per_file = {}
    for src, rel, _path in _walk(root, resolved, java=True):
        file_rel = "%s/%s" % (src, rel) if src != "." else rel
        enc = encoding_of_file(root, project_name, src, file_rel)
        if enc != primary:
            per_file[file_rel] = enc
    return primary, per_file


# ───────────────────────── 컴파일·리소스 복사 ─────────────────────────

def _argfile_line(path: Path) -> str:
    return '"%s"' % str(path).replace("\\", "\\\\").replace('"', '\\"')


def _javac(argv: list, env: dict) -> tuple:
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=900)
    except (OSError, subprocess.SubprocessError) as exc:
        return 1, "%s: %s" % (type(exc).__name__, exc)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _tail(text: str) -> str:
    return "\n".join(text.rstrip().splitlines()[-TAIL_LINES:])


def compile(resolved: Resolved, root: Path, out_dir: Path, tool, release: int, enc: str, per_file_enc: dict,   # noqa: A001 — 브리프 인터페이스 이름
            work_root: Optional[Path] = None) -> None:
    """도구 JDK javac 로 out_dir 에 컴파일한다(out_dir 는 비우고 다시 만든다 — `.bbtg/**`). work_root = @argfile 을 둘 프로젝트
    (기본 root — 참조 프로젝트를 컴파일할 때는 호출한 프로젝트를 넘겨 다른 프로젝트 디렉터리에 쓰지 않는다).
    그룹 = 인코딩별 소스 목록. 기본 인코딩(enc) 그룹과 파일 단위 인코딩 그룹을 따로 돌리고 -cp 에 out_dir 을 넣는다.
    순서: 파일 단위 인코딩 그룹 먼저(상수·메시지 같은 말단 클래스가 흔하다), 실패하면 기본 그룹 먼저로 한 번 더 (Task 20 판정 3).
    실패 → BuildFailed("build_failed: eclipse compile failed:\\n" + javac 출력 마지막 40줄)."""
    from common_lib.toolchain import javac_argv, jdk_env              # 지연 import (toolchain → run_resources)
    root, out_dir = Path(root), Path(out_dir)
    groups = {}
    for src, rel, path in _walk(root, resolved, java=True):
        file_rel = "%s/%s" % (src, rel) if src != "." else rel
        groups.setdefault((per_file_enc or {}).get(file_rel, enc), []).append(path)
    if not groups:
        raise BuildFailed("build_failed: eclipse compile failed:\nno .java sources under %s" % ", ".join(resolved.source_roots or ("(none)",)))
    others = [e for e in groups if e != enc]
    orders = [others + ([enc] if enc in groups else [])]
    if others and enc in groups:
        orders.append([enc] + others)
    env = jdk_env(tool)
    failure = ""
    for order in orders:
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        failure = ""
        for index, group_enc in enumerate(order):
            listing = Path(work_root or root) / (SOURCES_LIST % index)
            listing.parent.mkdir(parents=True, exist_ok=True)
            listing.write_text("".join(_argfile_line(p) + "\n" for p in groups[group_enc]), encoding="utf-8")
            cp = os.pathsep.join([str(out_dir)] + [str(p) for p in resolved.classpath])
            argv = javac_argv(tool, release, ["-d", str(out_dir), "-cp", cp, "@" + str(listing)], encoding=group_enc)
            rc, output = _javac(argv, env)
            if rc != 0:
                failure = output or "javac rc=%d" % rc
                break
        if not failure:
            return
    raise BuildFailed("build_failed: eclipse compile failed:\n" + _tail(failure))


def copy_resources(resolved: Resolved, root: Path, out_dir: Path) -> int:
    """소스 루트의 비 .java 파일(including/excluding 적용)을 out_dir 의 같은 상대 경로로 복사한다. 복사한 개수."""
    root, out_dir = Path(root), Path(out_dir)
    count = 0
    for _src, rel, path in _walk(root, resolved, java=False):
        target = out_dir / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        count += 1
    return count


def build_into(resolved: Resolved, root: Path, out_dir: Path, tool, release: int, project_name: str) -> int:
    """참조 프로젝트(projects) 먼저, 그다음 이 프로젝트: compile + copy_resources. 반환 = 이 프로젝트의 리소스 복사 개수."""
    for name, other_root, other, other_out in resolved.projects:
        other_enc, other_files = source_encodings(other_root, name, other)
        compile(other, other_root, other_out, tool, release, other_enc, other_files, work_root=root)
        copy_resources(other, other_root, other_out)
    enc, per_file = source_encodings(root, project_name, resolved)
    compile(resolved, root, out_dir, tool, release, enc, per_file)
    return copy_resources(resolved, root, out_dir)
