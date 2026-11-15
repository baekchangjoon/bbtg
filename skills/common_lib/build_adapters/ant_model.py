# -*- coding: utf-8 -*-
"""Ant build.xml 정적 해석 (4d spec §4.2, Task 19). Ant 를 실행하지 않는다.

- 입력: build 파일 + 정적 경로 `<import file>`·`<include file>`(깊이 `max_import_depth` 까지), `<property file|name value|location|environment>`.
- 속성 값은 쓰일 때 늦게(lazy) 펼친다 — Ant(정의 시점 확장)보다 더 많이 풀릴 수 있다(앞 정의가 뒤 속성을 참조하는 경우).
- 속성: Ant 불변 규칙 — 먼저 정의된 값이 이긴다. `cli_props`(--ant-property)가 최우선. 대상 안의 `<property>` 는 최상위 정의 뒤
  (낮은 우선순위)로 더한다 — 흔한 `init` 대상 관례(정적 근사, Task 19 판정). `${env.X}` 는 해석하지 않는다(unresolved).
- 대상 선택·산출물·classpath·리소스 루트·Java 수준은 spec §4.2 표 그대로. 경로 값은 모두 basedir 기준으로 풀린 절대 경로 문자열이다.
- 판정 불가는 `BuildUnsupported(build_unsupported: …)`(닫힌 목록 — reasons). 이 모듈은 runtime_adapters 를 import 하지 않는다(P-6).
"""
from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from common_lib import java_level
from common_lib.build_adapters import reasons
from common_lib.build_adapters.base import BuildUnsupported

TEST_ONLY_JAR_PREFIXES = ("junit", "hamcrest", "mockito")       # spec §4.2: 실행 classpath 에서 빼는 테스트 전용 jar (닫힌 집합)
_TEST_DIR_PARTS = ("test", "tests")
_REF = re.compile(r"\$\{([^}]*)\}")
_PATH_SPLIT = re.compile(r"[,;:]")
_EXPAND_DEPTH = 10


@dataclass
class Target:
    name: str
    depends: tuple
    tasks: tuple                                     # ((tag, attrs), …) 선언 순서 — 직계 자식 작업
    elements: tuple = field(default=(), repr=False, compare=False)   # tasks 와 같은 순서의 ET.Element (javac·copy 중첩 해석용)


@dataclass
class JavacTask:
    srcdirs: tuple                                   # 절대 경로 문자열 (속성 해석 후)
    destdir: str
    classpath_refs: tuple                            # classpathref 속성·중첩 <classpath refid> 의 path id
    classpath_inline: tuple                          # classpath 속성 문자열·중첩 <classpath> 요소
    release: Optional[str]
    target: Optional[str]
    source: Optional[str]
    items: tuple = field(default=(), repr=False, compare=False)       # (("pathstr", s) | ("ref", id) | ("el", Element)) 선언 순서
    owner: str = ""
    debug: Optional[str] = None                      # <javac debug> (기본 off — 줄 번호 없음; agent 사이트 매칭에 필요, 4d Task 23)
    debuglevel: Optional[str] = None                 # <javac debuglevel> ("lines,vars,source" 부분집합 — 없으면 -g 전체)
    compiler_args: tuple = ()                        # 중첩 <compilerarg value|line> 토큰 (선언 순서)


@dataclass
class AntModel:
    build_file: Path
    project_name: str
    default_target: Optional[str]
    targets: dict
    properties: dict
    unresolved: tuple
    paths: dict
    imports: tuple
    basedir: Path = Path(".")


class AntModelError(ValueError):
    """build 파일을 읽을 수 없다 (XML 오류·파일 없음) — 어댑터가 닫힌 문구로 바꾼다."""


# ───────────────────────── 파싱 ─────────────────────────

def _strip_ns(element):
    for node in element.iter():
        if isinstance(node.tag, str) and node.tag.startswith("{"):
            node.tag = node.tag.split("}", 1)[1]
    return element


_ENTITY_DECL = re.compile(r"<!ENTITY", re.I)
# Ant 기본 제외 (DirectoryScanner.getDefaultExcludes 중 빌드 산출물과 무관한 VCS·편집기 흔적) — fileset defaultexcludes="no" 면 끈다
DEFAULT_EXCLUDES = ("**/.DS_Store", "**/._*", "**/*~", "**/#*#", "**/.#*", "**/%*%", "**/CVS/**", "**/.svn/**", "**/.git/**",
                    "**/.hg/**", "**/.bzr/**")


def _read_xml(path: Path):
    """DOCTYPE 의 <!ENTITY 선언은 파싱 전에 거부한다(billion-laughs — expat 2.2.8 은 확장 한도가 없다) → AntModelError."""
    try:
        text = path.read_bytes().decode("utf-8", errors="replace")
    except OSError as exc:
        raise AntModelError(str(path)) from exc
    if _ENTITY_DECL.search(text):
        raise AntModelError(str(path))
    try:
        return _strip_ns(ET.fromstring(path.read_bytes()))
    except (ET.ParseError, OSError) as exc:
        raise AntModelError(str(path)) from exc


def read_properties_file(path: Path) -> list:
    """Java .properties → [(key, raw value)] 선언 순서 (주석 #·!, 줄 이음 `\\`, 구분자 = : 공백)."""
    try:
        text = path.read_text(encoding="latin-1")
    except OSError:
        return []
    out, buf = [], ""
    for raw in text.splitlines():
        line = raw.lstrip() if not buf else raw.strip()
        if not buf and (not line or line.startswith(("#", "!"))):
            continue
        if line.endswith("\\") and not line.endswith("\\\\"):
            buf += line[:-1]
            continue
        line, buf = buf + line, ""
        match = re.match(r"((?:\\.|[^=:\s])+)\s*[=:\s]\s*(.*)$", line)
        if match:
            out.append((match.group(1).replace("\\", ""), match.group(2).rstrip()))
        elif line.strip():
            out.append((line.strip(), ""))
    return out


class _Ctx:
    def __init__(self, cli_props: dict, max_depth: int):
        self.props = {}
        self.later = []                     # 대상 안 <property> (최상위 뒤에 setdefault)
        self.targets = {}
        self.paths = {}
        self.imports = []
        self.max_depth = max_depth
        for key, value in (cli_props or {}).items():
            self.props[str(key)] = str(value)

    def define(self, key: str, value: str):
        self.props.setdefault(key, value)


def _abs(base: Path, text: str) -> str:
    candidate = Path(text)
    return os.path.normpath(str(candidate if candidate.is_absolute() else base / candidate))


def _expand_raw(props: dict, text: str, seen=()) -> tuple:
    """(expanded, unresolved) — `$$` → `$`, 재귀 깊이 제한. env.* 는 항상 unresolved."""
    unresolved = []

    def repl(match):
        name = match.group(1)
        if name.startswith("env.") or name not in props or name in seen or len(seen) >= _EXPAND_DEPTH:
            unresolved.append(name)
            return match.group(0)
        value, inner = _expand_raw(props, props[name], seen + (name,))
        unresolved.extend(inner)
        return value
    placeholder = "\x00"
    expanded = _REF.sub(repl, (text or "").replace("$$", placeholder)).replace(placeholder, "$")
    return expanded, tuple(dict.fromkeys(unresolved))


def _property(ctx: _Ctx, el, base: Path, later: bool):
    attrs = el.attrib
    if later and "name" in attrs:
        ctx.later.append(el)
        return
    if "name" in attrs:
        if "value" in attrs:
            ctx.define(attrs["name"], attrs["value"])
        elif "location" in attrs:
            loc, _ = _expand_raw(ctx.props, attrs["location"])
            ctx.define(attrs["name"], _abs(base, loc))
    elif "file" in attrs:
        name, missing = _expand_raw(ctx.props, attrs["file"])
        if not missing:
            for key, value in read_properties_file(Path(_abs(base, name))):
                ctx.define(key, value)
    # environment="env" → ${env.X} 는 항상 unresolved (값을 읽지 않는다 — 결정성)


def _collect_paths(ctx: _Ctx, root_el):
    for el in root_el.iter("path"):
        pid = el.attrib.get("id")
        if pid and pid not in ctx.paths:
            ctx.paths[pid] = el


def _load(ctx: _Ctx, build_file: Path, base: Path, depth: int, own_targets: dict):
    root_el = _read_xml(build_file)
    for el in list(root_el):
        if not isinstance(el.tag, str):
            continue
        if el.tag == "property":
            _property(ctx, el, base, later=False)
        elif el.tag in ("import", "include") and "file" in el.attrib:
            name, missing = _expand_raw(ctx.props, el.attrib["file"])
            child = Path(_abs(build_file.parent, name))
            if missing or depth + 1 > ctx.max_depth or not child.is_file():
                continue
            ctx.imports.append(child)
            sub_targets = {}
            _load(ctx, child, base, depth + 1, sub_targets)
            for tname, target in sub_targets.items():
                own_targets.setdefault(tname, target)          # 가져오는 파일의 같은 이름 대상이 이긴다
    for el in list(root_el):
        if isinstance(el.tag, str) and el.tag == "target" and el.attrib.get("name"):
            name = el.attrib["name"]
            children = [c for c in list(el) if isinstance(c.tag, str)]
            for c in el.iter("property"):
                _property(ctx, c, base, later=True)
            depends = tuple(d.strip() for d in el.attrib.get("depends", "").split(",") if d.strip())
            own_targets[name] = Target(name, depends, tuple((c.tag, dict(c.attrib)) for c in children), tuple(children))
    _collect_paths(ctx, root_el)


def parse(build_file: Path, cli_props: dict, max_import_depth: int = 3) -> AntModel:
    build_file = Path(build_file).resolve()
    if not build_file.is_file():
        raise AntModelError(str(build_file))
    root_el = _read_xml(build_file)
    ctx = _Ctx(cli_props, max_import_depth)
    basedir_attr = root_el.attrib.get("basedir") or "."
    base = Path(_abs(build_file.parent, ctx.props.get("basedir", basedir_attr)))
    ctx.define("basedir", str(base))
    ctx.define("ant.file", str(build_file))
    name = root_el.attrib.get("name") or ""
    if name:
        ctx.define("ant.project.name", name)
    targets = {}
    _load(ctx, build_file, base, 0, targets)
    for el in ctx.later:                                   # 대상 안 <property> — 최상위 정의 뒤 (불변 규칙)
        _property(ctx, el, base, later=False)
    unresolved = []
    for value in ctx.props.values():
        unresolved.extend(_expand_raw(ctx.props, value)[1])
    return AntModel(build_file=build_file, project_name=name, default_target=root_el.attrib.get("default") or None, targets=targets,
                    properties=dict(ctx.props), unresolved=tuple(dict.fromkeys(unresolved)), paths=dict(ctx.paths),
                    imports=tuple(ctx.imports), basedir=base)


def expand(model: AntModel, text: str) -> tuple:
    return _expand_raw(model.properties, text)


def _expand_strict(model: AntModel, text: str) -> str:
    value, missing = expand(model, text)
    if missing:
        raise BuildUnsupported(reasons.reason(reasons.ANT_PROPERTY_UNRESOLVED, missing[0]))
    return value


def _path_attr(model: AntModel, text: str) -> str:
    return _abs(model.basedir, _expand_strict(model, text))


# ───────────────────────── 대상 ─────────────────────────

def closure(model: AntModel, target: str) -> list:
    """depends 폐포 — Ant 순서(depends 먼저, 깊이 우선, 중복 제거). 없는 대상 이름은 건너뛴다."""
    out = []

    def visit(name, stack):
        if name in out or name in stack or name not in model.targets:
            return
        for dep in model.targets[name].depends:
            visit(dep, stack + (name,))
        out.append(name)
    visit(target, ())
    return out


def _closure_tasks(model: AntModel, target: str) -> list:
    """[(target name, tag, attrs, element)] 폐포 순서."""
    out = []
    for name in closure(model, target):
        t = model.targets[name]
        elements = t.elements or tuple(None for _ in t.tasks)
        for (tag, attrs), el in zip(t.tasks, elements):
            out.append((name, tag, attrs, el))
    return out


def _reaches(model: AntModel, target: str, tag: str) -> bool:
    return any(t == tag for _n, t, _a, _e in _closure_tasks(model, target))


def _ambiguous(candidates) -> BuildUnsupported:
    names = sorted(candidates)
    return BuildUnsupported(reasons.reason(reasons.ANT_TARGET_AMBIGUOUS, ", ".join(names) if names else "none"))


def select_target(model: AntModel, explicit: Optional[str]) -> str:
    """spec §4.2 5분기: ① --ant-target ② <jar> 에 닿는 대상이 하나 ③ 없으면 <javac> 에 닿는 대상이 하나 ④ 여럿이면 default 가 그중 하나
    ⑤ 그 밖 → ant target ambiguous (candidates: 정렬; 후보가 없으면 none). 없는 --ant-target 이름도 ⑤(후보 = 정렬한 전체 대상)."""
    if explicit:
        if explicit in model.targets:
            return explicit
        raise _ambiguous(model.targets)
    for tag in ("jar", "javac"):
        cands = [name for name in model.targets if _reaches(model, name, tag)]
        if len(cands) == 1:
            return cands[0]
        if cands:
            if model.default_target in cands:
                return model.default_target
            raise _ambiguous(cands)
    raise _ambiguous(())


def _is_test_src(srcdirs, basedir: Path) -> bool:
    for src in srcdirs:
        try:
            rel = Path(src).resolve().relative_to(basedir.resolve()).as_posix()
        except ValueError:
            rel = Path(src).as_posix()
        parts = rel.split("/")
        if any(p in _TEST_DIR_PARTS for p in parts) or "src/test" in rel:
            return True
    return False


def _javac_from(model: AntModel, owner: str, attrs: dict, el) -> JavacTask:
    srcdirs = []
    if attrs.get("srcdir"):
        srcdirs += [_path_attr(model, s) for s in _PATH_SPLIT.split(_expand_strict(model, attrs["srcdir"])) if s.strip()]
    items, refs, inline, cargs = [], [], [], []
    if attrs.get("classpath"):
        items.append(("pathstr", attrs["classpath"]))
        inline.append(attrs["classpath"])
    if attrs.get("classpathref"):
        items.append(("ref", attrs["classpathref"]))
        refs.append(attrs["classpathref"])
    if el is not None:
        for child in list(el):
            if not isinstance(child.tag, str):
                continue
            if child.tag == "src":
                if child.attrib.get("path"):
                    srcdirs += [_path_attr(model, s) for s in _PATH_SPLIT.split(_expand_strict(model, child.attrib["path"])) if s.strip()]
                if child.attrib.get("location"):
                    srcdirs.append(_path_attr(model, child.attrib["location"]))
                for pe in child.iter("pathelement"):
                    if pe.attrib.get("location"):
                        srcdirs.append(_path_attr(model, pe.attrib["location"]))
            elif child.tag == "compilerarg":
                if child.attrib.get("value"):
                    cargs.append(_expand_strict(model, child.attrib["value"]))
                elif child.attrib.get("line"):
                    cargs += _expand_strict(model, child.attrib["line"]).split()
            elif child.tag == "classpath":
                if child.attrib.get("refid"):
                    items.append(("ref", child.attrib["refid"]))
                    refs.append(child.attrib["refid"])
                else:
                    items.append(("el", child))
                    inline.append(child)
    destdir = _path_attr(model, attrs["destdir"]) if attrs.get("destdir") else ""

    def opt(key):
        return _expand_strict(model, attrs[key]) if attrs.get(key) else None
    return JavacTask(tuple(dict.fromkeys(srcdirs)), destdir, tuple(refs), tuple(inline), opt("release"), opt("target"), opt("source"),
                     tuple(items), owner, opt("debug"), opt("debuglevel"), tuple(cargs))


def _javacs(model: AntModel, target: str) -> list:
    return [(n, a, e) for n, t, a, e in _closure_tasks(model, target) if t == "javac"]


def javac_of(model: AntModel, target: str) -> JavacTask:
    """선택한 대상 폐포의 <javac>. 여러 개면 srcdir 가 테스트 경로(test·tests·src/test)인 것을 빼고 하나가 남아야 한다.
    폐포에 없으면 전체 대상의 비테스트 <javac> 가 하나일 때 그것(Task 19 판정). 그 밖은 ant target ambiguous(후보 = javac 를 가진 대상)."""
    found = [_javac_from(model, n, a, e) for n, a, e in _javacs(model, target)]
    if len(found) > 1:
        found = [j for j in found if not _is_test_src(j.srcdirs, model.basedir)]
    if not found:
        every = [_javac_from(model, n, a, e) for name in model.targets for n, a, e in _javacs(model, name) if n == name]
        every = [j for j in every if not _is_test_src(j.srcdirs, model.basedir)]
        if len({(j.owner, j.destdir) for j in every}) == 1:
            return every[0]
        raise _ambiguous({j.owner for j in every})
    if len(found) > 1:
        raise _ambiguous({j.owner for j in found})
    return found[0]


_NOT_APP_JAR = re.compile(r"(?:^|[-_.])(?:tests?|sources|javadoc)(?:[-_.]|$)", re.I)   # 이름 토큰 단위 (latest-app·attestation 은 앱 jar)


def artifact(model: AntModel, target: str) -> tuple:
    """("jar", destfile) | ("classes", destdir). <jar> 가 여럿이면 이름 토큰 test(s)·sources·javadoc 을 빼고 폐포의 마지막 것(Task 19 판정)."""
    jars = [a for _n, t, a, _e in _closure_tasks(model, target) if t == "jar" and (a.get("destfile") or a.get("jarfile"))]
    if jars:
        paths = [_path_attr(model, a.get("destfile") or a.get("jarfile")) for a in jars]
        main = [p for p in paths if not _NOT_APP_JAR.search(Path(p).stem)] or paths
        return "jar", main[-1]
    javac = javac_of(model, target)
    if not javac.destdir:
        raise _ambiguous(())
    return "classes", javac.destdir


# ───────────────────────── classpath ─────────────────────────

def _pattern_regex(pattern: str):
    pattern = pattern.strip().replace("\\", "/")
    if pattern.endswith("/"):
        pattern += "**"
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out += "(?:.*/)?"
            i += 3
        elif pattern.startswith("**", i):
            out += ".*"
            i += 2
        elif pattern[i] == "*":
            out += "[^/]*"
            i += 1
        elif pattern[i] == "?":
            out += "[^/]"
            i += 1
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile("^" + out + "$")


def _patterns(model: AntModel, el, attr: str, child: str) -> list:
    pats = []
    if el.attrib.get(attr):
        pats += [p for p in re.split(r"[,\s]+", _expand_strict(model, el.attrib[attr])) if p]
    for c in el.iter(child):
        if c.attrib.get("name"):
            pats.append(_expand_strict(model, c.attrib["name"]))
    return pats


def _fileset(model: AntModel, el) -> list:
    if not el.attrib.get("dir"):
        return []
    base = Path(_path_attr(model, el.attrib["dir"]))
    includes = [_pattern_regex(p) for p in _patterns(model, el, "includes", "include")] or [_pattern_regex("**")]
    excludes = [_pattern_regex(p) for p in _patterns(model, el, "excludes", "exclude")]
    if el.attrib.get("defaultexcludes", "yes").strip().lower() not in ("no", "false", "off"):
        excludes += [_pattern_regex(p) for p in DEFAULT_EXCLUDES]
    if not base.is_dir():
        return []
    out = []
    for f in sorted(base.rglob("*")):
        if not f.is_file():
            continue
        rel = f.relative_to(base).as_posix()
        if any(r.match(rel) for r in includes) and not any(r.match(rel) for r in excludes):
            out.append(Path(os.path.normpath(str(f))))
    return out


def _pathstr(model: AntModel, text: str) -> list:
    out = []
    for part in _PATH_SPLIT.split(_expand_strict(model, text)):
        if part.strip():
            path = Path(_abs(model.basedir, part.strip()))
            if path.exists():
                out.append(path)
    return out


def _path_items(model: AntModel, el, seen: tuple) -> list:
    out = []
    if el.attrib.get("refid"):
        return _ref(model, el.attrib["refid"], seen)
    if el.attrib.get("path"):
        out += _pathstr(model, el.attrib["path"])
    if el.attrib.get("location"):
        out += _pathstr(model, el.attrib["location"])
    for child in list(el):
        if not isinstance(child.tag, str):
            continue
        if child.tag == "fileset":
            out += _fileset(model, child)
        elif child.tag == "pathelement":
            if child.attrib.get("location"):
                out += _pathstr(model, child.attrib["location"])
            if child.attrib.get("path"):
                out += _pathstr(model, child.attrib["path"])
        elif child.tag == "path":
            out += _path_items(model, child, seen)
    return out


def _ref(model: AntModel, pid: str, seen: tuple) -> list:
    if pid in seen or pid not in model.paths:
        return []
    return _path_items(model, model.paths[pid], seen + (pid,))


def classpath_entries(model: AntModel, javac: JavacTask, root: Path) -> list:
    """빌드 뒤 디스크 glob 으로 푼 컴파일 classpath (선언 순서, 같은 경로는 첫 번째만). 존재하는 파일·디렉터리만 담는다.
    해석하지 못한 `${…}` 가 남으면 BuildUnsupported(ant property unresolved). root 는 호출자 계약용(경로는 basedir 기준)."""
    items = javac.items or tuple([("pathstr", s) for s in javac.classpath_inline if isinstance(s, str)]
                                 + [("ref", r) for r in javac.classpath_refs]
                                 + [("el", e) for e in javac.classpath_inline if not isinstance(e, str)])
    out = []
    for kind, value in items:
        if kind == "pathstr":
            out += _pathstr(model, value)
        elif kind == "ref":
            out += _ref(model, value, ())
        else:
            out += _path_items(model, value, ())
    seen, uniq = set(), []
    for path in out:
        key = os.path.normpath(str(path))
        if key not in seen:
            seen.add(key)
            uniq.append(Path(key))
    return uniq


def resource_roots(model: AntModel, target: str, classes_dir) -> tuple:
    """같은 대상 폐포의 `<copy todir=<classes destdir>>` 안 `<fileset dir>` (절대 경로 문자열). 없으면 ()."""
    want = os.path.normpath(str(classes_dir))
    out = []
    for _n, tag, attrs, el in _closure_tasks(model, target):
        if tag != "copy" or not attrs.get("todir") or el is None:
            continue
        if _path_attr(model, attrs["todir"]) != want:
            continue
        for fs in el.iter("fileset"):
            if fs.attrib.get("dir"):
                out.append(_path_attr(model, fs.attrib["dir"]))
    return tuple(dict.fromkeys(out))


def java_release(javac: JavacTask, props: dict) -> Optional[int]:
    """release → target → source → ant.build.javac.target → ant.build.javac.source (java_level.parse_release, "1.8"→8)."""
    for value in (javac.release, javac.target, javac.source, (props or {}).get("ant.build.javac.target"),
                  (props or {}).get("ant.build.javac.source")):
        if value:
            parsed = java_level.parse_release(value)
            if parsed is not None:
                return parsed
    return None
