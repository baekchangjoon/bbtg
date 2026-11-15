# -*- coding: utf-8 -*-
"""Maven·Gradle 모듈과 소스 루트의 정적 해석 (4d spec §5.1~§5.3, §6.1).

빌드 도구를 실행하지 않고 pom.xml·settings.gradle·build.gradle 을 읽어 모듈 목록과 모듈별 소스 루트·출력 디렉터리·
Java 수준을 돌려준다. 정적으로 확정할 수 없으면 `LayoutError("build_unsupported: …")` 로 막는다(fail closed).
다른 common_lib 모듈을 import 하지 않는다(build_adapters 가 이 모듈을 import 한다).
"""
from __future__ import annotations

import posixpath
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from common_lib import java_level

MAVEN_DEFAULTS = dict(source_roots=("src/main/java",), resource_roots=("src/main/resources",),
                      test_source_root="src/test/java", test_resource_root="src/test/resources",
                      output_dir="target/classes")
GRADLE_DEFAULTS = dict(MAVEN_DEFAULTS, output_dir="build/classes/java/main")
BBTG_TEST_ROOT = "bbtg-test/java"            # Ant·Eclipse (§5.4)
BBTG_TEST_RESOURCES = "bbtg-test/resources"

PACKAGINGS = ("jar", "war", "pom", "unknown")
NO_BUILD_FILE = "build_unsupported: no build file"
POM_UNREADABLE = "build_unsupported: maven pom unreadable: %s"   # build_adapters.reasons.MAVEN_POM_UNREADABLE 와 같은 문구     # build_adapters.reasons.NO_BUILD_FILE 와 같은 문구 (이 모듈은 common_lib 을 import 하지 않는다)
MAVEN_PROFILE_DEPTH = 4


class LayoutError(ValueError):
    """메시지는 `build_unsupported: …` 전문."""


@dataclass(frozen=True)
class Module:
    path: str
    name: str
    source_roots: tuple
    resource_roots: tuple
    test_source_root: str
    test_resource_root: str
    output_dir: str
    java_release: Optional[int]
    packaging: str          # "jar"|"war"|"pom"|"unknown"

    def root(self, project_root: Path) -> Path:
        return Path(project_root) if self.path in (".", "") else Path(project_root) / self.path

    def to_json(self) -> dict:
        return {"path": self.path, "name": self.name, "source_roots": list(self.source_roots),
                "resource_roots": list(self.resource_roots), "test_source_root": self.test_source_root,
                "test_resource_root": self.test_resource_root, "output_dir": self.output_dir,
                "java_release": self.java_release, "packaging": self.packaging}


@dataclass(frozen=True)
class Layout:
    build: str
    root: Path
    modules: tuple
    warnings: tuple

    def module(self, path: str) -> Module:
        for found in self.modules:
            if found.path == path:
                return found
        raise KeyError(path)

    def targets(self) -> tuple:
        return tuple(found for found in self.modules if found.packaging != "pom")


# ───────────────────────── 공통 헬퍼 ─────────────────────────

def _norm_rel(text: str) -> str:
    """모듈 루트 기준 상대 경로 정규화 (`./a//b/` → `a/b`)."""
    cleaned = text.strip().replace("\\", "/")
    normal = posixpath.normpath(cleaned) if cleaned else "."
    return normal


def _defaults_for(build: str) -> dict:
    if build == "gradle":
        return dict(GRADLE_DEFAULTS)
    if build == "maven":
        return dict(MAVEN_DEFAULTS)
    return dict(source_roots=("src",), resource_roots=(), test_source_root=BBTG_TEST_ROOT,
                test_resource_root=BBTG_TEST_RESOURCES, output_dir="bin")


def single_module(build: str, root: Path, name: str, **fields) -> Layout:
    """모듈 "." 하나짜리 Layout (Ant·Eclipse 어댑터가 쓴다). 지정하지 않은 필드는 빌드별 기본값."""
    values = _defaults_for(build)
    values.update({key: value for key, value in fields.items() if key in values or key in ("java_release", "packaging")})
    for key in ("source_roots", "resource_roots"):
        values[key] = tuple(values[key])
    module = Module(path=".", name=name, java_release=values.pop("java_release", None),
                    packaging=values.pop("packaging", "jar"), **values)
    return Layout(build=build, root=Path(root), modules=(module,), warnings=())


def default_layout(root: Path, build: str = "maven") -> Layout:
    """HTTP 호환 폴백 — 파일을 읽지 않고 빌드별 기본값의 단일 모듈 Layout."""
    return single_module(build, root, Path(root).resolve().name)


def from_runtime_json(data: dict, root: Path) -> Optional[Layout]:
    """runtime.json 의 `modules` 를 Layout 으로 복원한다(R-12). 없거나 형식이 맞지 않으면 None."""
    rows = data.get("modules") if isinstance(data, dict) else None
    if not isinstance(rows, list) or not rows:
        return None
    try:
        modules = tuple(Module(path=row["path"], name=row["name"], source_roots=tuple(row["source_roots"]),
                               resource_roots=tuple(row["resource_roots"]), test_source_root=row["test_source_root"],
                               test_resource_root=row["test_resource_root"], output_dir=row["output_dir"],
                               java_release=row.get("java_release"), packaging=row.get("packaging", "unknown"))
                        for row in rows)
    except (KeyError, TypeError, AttributeError):
        return None
    return Layout(build=str(data.get("build") or "maven"), root=Path(root), modules=modules, warnings=())


def runtime_resource_roots(data: dict, root: Path) -> Optional[tuple]:
    """runtime.json → overlay 원본을 찾을 리소스 루트(프로젝트 루트 기준 상대, 모듈 접두 포함 — 모듈 "." 이면 접두 없음) (4d M-I3).
    `modules` 가 없거나 `module` 이 그 안에 없으면 None(호출자 기본값 src/main/resources). runtime.json 에 새 키를 더하지 않는다(R-18)."""
    layout = from_runtime_json(data, root)
    if layout is None:
        return None
    try:
        module = layout.module(_norm_rel(str((data or {}).get("module") or ".")))
    except KeyError:
        return None
    prefix = "" if module.path in (".", "") else module.path.rstrip("/") + "/"
    return tuple(prefix + r for r in module.resource_roots)


def gradle_task_path(module: Module, task: str) -> str:
    """R-21: 루트 → `task`, 그 밖 → `<name>:<task>` (name 은 선행 콜론 포함)."""
    return task if module.path in (".", "") else module.name + ":" + task


def _dedupe(items) -> tuple:
    seen = []
    for item in items:
        if item not in seen:
            seen.append(item)
    return tuple(seen)


# ───────────────────────── Maven ─────────────────────────

_NS_PREFIX = re.compile(r"^\{[^}]*\}")
_PROP_REF = re.compile(r"\$\{([^}]+)\}")


class _Pom:
    def __init__(self, directory: Path, element):
        self.dir = directory
        self.el = element


def _text(element, path: str) -> Optional[str]:
    found = element.find(path)
    if found is None or found.text is None:
        return None
    value = found.text.strip()
    return value or None


def _read_pom(pom_file: Path, root: Path):
    try:
        element = ET.parse(str(pom_file)).getroot()
    except (ET.ParseError, OSError) as exc:
        raise LayoutError(POM_UNREADABLE % _rel_to(pom_file, root)) from exc      # 닫힌 목록 문구 그대로 (원인은 __cause__)
    for node in element.iter():
        if isinstance(node.tag, str):
            node.tag = _NS_PREFIX.sub("", node.tag)
    return element


def _rel_to(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return str(path)


def _inside(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
        return True
    except ValueError:
        return False


def _pom_chain(root: Path, pom_dir: Path, warnings: list) -> list:
    """자식 → 저장소 안 부모 순서의 pom 목록. 부모는 `<parent><relativePath>`(기본 ../pom.xml)가 저장소 안일 때만 따른다."""
    chain = []
    seen = set()
    current = pom_dir
    while True:
        pom_file = current / "pom.xml"
        key = str(pom_file.resolve())
        if key in seen or not pom_file.is_file():
            break
        seen.add(key)
        element = _read_pom(pom_file, root)
        chain.append(_Pom(current, element))
        parent = element.find("parent")
        if parent is None:
            break
        relative = parent.find("relativePath")
        if relative is None:
            relative_text, explicit = "../pom.xml", False
        else:
            relative_text, explicit = (relative.text or "").strip(), True
        if not relative_text:                       # <relativePath/> — 저장소 밖 repo 에서 찾는다
            break
        target = (current / relative_text)
        target_file = target / "pom.xml" if target.is_dir() else target
        if not _inside(target_file, root):
            if (explicit or target_file.is_file()) and warnings is not None:
                warnings.append("maven_parent_outside_repo: " + relative_text)
            break
        current = target_file.parent
    return chain


def _properties(chain: list) -> dict:
    props = {}
    for pom in reversed(chain):
        node = pom.el.find("properties")
        if node is None:
            continue
        for child in node:
            if isinstance(child.tag, str) and child.text is not None:
                props[child.tag] = child.text.strip()
    build_dir = None
    for pom in chain:
        build_dir = _text(pom.el, "build/directory")
        if build_dir:
            break
    props.setdefault("project.build.directory", build_dir or "target")
    props["project.basedir"] = "."
    props["basedir"] = "."
    return props


def _resolve(text: str, props: dict, depth: int = 0) -> str:
    def replace(match):
        name = match.group(1)
        if name not in props or depth > 10:
            raise LayoutError("build_unsupported: maven property unresolved: " + name)
        return _resolve(props[name], props, depth + 1)
    return _PROP_REF.sub(replace, text)


def _resolve_dir(text: str, props: dict, module_dir: Path) -> str:
    resolved = _resolve(text, props).strip()
    if resolved.startswith("/"):
        try:
            return Path(resolved).resolve().relative_to(module_dir.resolve()).as_posix() or "."
        except ValueError:
            return resolved
    return _norm_rel(resolved)


def _first_text(chain: list, path: str) -> Optional[str]:
    for pom in chain:
        value = _text(pom.el, path)
        if value:
            return value
    return None


def _first_dirs(chain: list, section: str, item: str) -> Optional[list]:
    """`<build><resources><resource><directory>` 처럼 체인에서 처음 선언한 섹션의 디렉터리 목록."""
    for pom in chain:
        if pom.el.find("build/" + section) is not None:
            return [d.text.strip() for d in pom.el.findall("build/%s/%s/directory" % (section, item)) if d.text and d.text.strip()]
    return None


def _helper_values(chain: list, goal: str, item_path: str) -> list:
    values = []
    for pom in chain:
        for plugin in pom.el.findall("build/plugins/plugin"):
            if _text(plugin, "artifactId") != "build-helper-maven-plugin":
                continue
            for execution in plugin.findall("executions/execution"):
                goals = [g.text.strip() for g in execution.findall("goals/goal") if g.text]
                if goal not in goals:
                    continue
                config = execution.find("configuration")
                if config is None:
                    continue
                values.extend(n.text.strip() for n in config.findall(item_path) if n.text and n.text.strip())
    return values


def _maven_module(root: Path, path: str, warnings: list) -> Module:
    module_dir = root if path == "." else root / path
    chain = _pom_chain(root, module_dir, warnings)
    if not chain:
        if path != "." and warnings is not None:
            warnings.append("maven_module_missing: " + path)        # 원인(어느 모듈인지)을 경고로 남긴다
        raise LayoutError(NO_BUILD_FILE)
    props = _properties(chain)
    own = chain[0].el

    def one(text, default):
        return _resolve_dir(text, props, module_dir) if text else default

    source_main = one(_first_text(chain, "build/sourceDirectory"), MAVEN_DEFAULTS["source_roots"][0])
    added = [_resolve_dir(d, props, module_dir) for d in _helper_values(chain, "add-source", "sources/source")]
    res_dirs = _first_dirs(chain, "resources", "resource")
    resource_roots = [_resolve_dir(d, props, module_dir) for d in res_dirs] if res_dirs is not None else list(MAVEN_DEFAULTS["resource_roots"])
    resource_roots += [_resolve_dir(d, props, module_dir) for d in _helper_values(chain, "add-resource", "resources/resource/directory")]
    test_res = _first_dirs(chain, "testResources", "testResource")
    test_resource_root = _resolve_dir(test_res[0], props, module_dir) if test_res else MAVEN_DEFAULTS["test_resource_root"]
    packaging_text = (_text(own, "packaging") or "jar").lower()
    packaging = packaging_text if packaging_text in ("jar", "war", "pom") else "unknown"
    name = _text(own, "artifactId") or (module_dir.resolve().name)
    return Module(path=path, name=name, source_roots=_dedupe([source_main] + added), resource_roots=_dedupe(resource_roots),
                  test_source_root=one(_first_text(chain, "build/testSourceDirectory"), MAVEN_DEFAULTS["test_source_root"]),
                  test_resource_root=test_resource_root, output_dir=MAVEN_DEFAULTS["output_dir"],
                  java_release=_maven_release(chain, props), packaging=packaging)


def _maven_release(chain: list, props: dict) -> Optional[int]:
    """§6.1: maven.compiler.release → compiler-plugin <release> → java.version → maven.compiler.target → maven.compiler.source."""
    def prop(key):
        return props.get(key)

    candidates = [prop("maven.compiler.release")]
    plugin_release = None
    for pom in chain:
        for section in ("build/plugins/plugin", "build/pluginManagement/plugins/plugin"):
            for plugin in pom.el.findall(section):
                if _text(plugin, "artifactId") == "maven-compiler-plugin":
                    plugin_release = plugin_release or _text(plugin, "configuration/release")
    candidates += [plugin_release, prop("java.version"), prop("maven.compiler.target"), prop("maven.compiler.source")]
    for raw in candidates:
        if not raw:
            continue
        try:
            value = java_level.parse_release(_resolve(raw, props))
        except LayoutError:
            continue
        if value is not None:
            return value
    return None


def maven_layout(root: Path, profiles=(), max_depth: int = 4) -> Layout:
    root = Path(root)
    if not (root / "pom.xml").is_file():
        raise LayoutError(NO_BUILD_FILE)
    warnings = []
    modules = []
    visited = set()

    def visit(path: str, depth: int):
        module_dir = root if path == "." else root / path
        key = str(module_dir.resolve())
        if key in visited:
            return
        visited.add(key)
        module = _maven_module(root, path, warnings)
        modules.append(module)
        element = _read_pom(module_dir / "pom.xml", root)
        names = [m.text.strip() for m in element.findall("modules/module") if m.text and m.text.strip()]
        for profile in element.findall("profiles/profile"):
            if _text(profile, "id") in profiles:
                names += [m.text.strip() for m in profile.findall("modules/module") if m.text and m.text.strip()]
        for name in names:
            child = _norm_rel(posixpath.join("" if path == "." else path, name))
            if child == ".." or child.startswith("../") or child.startswith("/"):
                warnings.append("maven_module_outside_repo: " + name)
                continue
            if depth + 1 > max_depth:
                warnings.append("maven_modules_depth_exceeded: " + child)
                continue
            if not (root / child / "pom.xml").is_file():
                warnings.append("maven_module_missing: " + child)
                continue
            visit(child, depth + 1)

    visit(".", 0)
    return Layout(build="maven", root=root, modules=tuple(modules), warnings=_dedupe(warnings))


# ───────────────────────── Gradle ─────────────────────────

def _strip_comments(text: str) -> str:
    out = []
    i, size, quote = 0, len(text), None
    while i < size:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < size:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "'\"":
            quote = ch
            out.append(ch)
        elif text.startswith("//", i):
            while i < size and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = size if end < 0 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _match_close(text: str, open_index: int) -> int:
    """text[open_index] 의 여는 괄호에 대응하는 닫는 괄호 인덱스 (없으면 -1). 문자열 안 괄호는 무시한다."""
    pairs = {"{": "}", "(": ")", "[": "]"}
    stack, quote, i = [], None, open_index
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch in pairs:
            stack.append(pairs[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
            if not stack:
                return i
        i += 1
    return -1


def _blocks(text: str, name: str) -> list:
    """`name { … }` 블록의 안쪽 텍스트 목록."""
    found = []
    for match in re.finditer(r"(?<![\w.$])" + re.escape(name) + r"\s*\{", text):
        open_index = match.end() - 1
        close = _match_close(text, open_index)
        if close > 0:
            found.append(text[open_index + 1:close])
    return found


def _remove_blocks(text: str, name: str) -> str:
    result = text
    while True:
        match = re.search(r"(?<![\w.$])" + re.escape(name) + r"\s*\{", result)
        if not match:
            return result
        close = _match_close(result, match.end() - 1)
        if close < 0:
            return result[:match.start()]
        result = result[:match.start()] + result[close + 1:]


_LITERAL = re.compile(r"""^\s*(?:'([^'$\\]*)'|"([^"$\\]*)")\s*$""")
_FILE_LITERAL = re.compile(r"""^\s*file\(\s*(?:'([^'$\\]*)'|"([^"$\\]*)")\s*\)\s*$""")


def _split_top(text: str) -> list:
    parts, depth, quote, current = [], 0, None, []
    for ch in text:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in "'\"":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        elif ch == "," and depth == 0:
            parts.append("".join(current))
            current = []
            continue
        current.append(ch)
    tail = "".join(current)
    if tail.strip():
        parts.append(tail)
    return parts


def _literals(arg_text: str, allow_wrappers: bool = True) -> Optional[list]:
    """인용 문자열 리터럴 목록 — 변수·계산식·보간(`$`)이 하나라도 있으면 None."""
    text = arg_text.strip().rstrip(";").strip()
    if allow_wrappers:
        wrapper = re.fullmatch(r"(?:listOf|arrayOf|setOf|arrayListOf|mutableListOf)?\s*[\(\[](.*)[\)\]]", text, re.S)
        if wrapper and not _LITERAL.match(text):
            text = wrapper.group(1).strip()
    if not text:
        return []
    values = []
    for part in _split_top(text):
        match = _LITERAL.match(part) or _FILE_LITERAL.match(part)
        if not match:
            return None
        values.append(match.group(1) if match.group(1) is not None else match.group(2))
    return values


def _call_args(text: str, index: int) -> str:
    """이름 직후(index)부터 인자 텍스트를 읽는다. `(…)`·`= […]`·`= expr`·명령형(`'a', 'b'`) 모두."""
    size = len(text)
    i = index
    while i < size and text[i] in " \t":
        i += 1
    if i < size and text[i] == "=":
        i += 1
        while i < size and text[i] in " \t":
            i += 1
    if i < size and text[i] in "([":
        close = _match_close(text, i)
        if close > 0:
            return text[i + 1:close] if text[i] == "(" else text[i:close + 1]
    end = i
    while True:
        newline = text.find("\n", end)
        newline = size if newline < 0 else newline
        segment = text[i:newline]
        if segment.rstrip().endswith(",") and newline < size:
            end = newline + 1
            continue
        return text[i:newline]


def _statements(text: str, prefix_regex: str):
    """srcDirs/srcDir/setSrcDirs 문장들 → [(kind, literals_or_None)] (kind: replace|add)."""
    found = []
    for match in re.finditer(prefix_regex + r"(srcDirs|srcDir|setSrcDirs)\b", text):
        name = match.group(1)
        found.append(("add" if name == "srcDir" else "replace", _literals(_call_args(text, match.end()))))
    return found


_UNRECOGNIZED_SOURCESETS = re.compile(
    r"""sourceSets\s*\[|sourceSets\s*\.\s*(?:named|getByName|findByName|maybeCreate|getAt|all|configureEach|matching|whenObjectAdded)\b"""
    r"""|sourceSets\s*\.\s*(?:main|test)\s*[{(]|sourceSets\s*\.\s*(?:main|test)\s*\.\s*(?:java|resources)\s*[{(]"""
    r"""|\b(?:getByName|named|findByName|maybeCreate|getAt)\s*\(\s*['"](?:main|test)['"]\s*\)"""
    r"""|\bwith\s*\(\s*sourceSets""")


def _source_dirs(text: str, which: str, kind: str, default: tuple) -> tuple:
    """sourceSets 선언을 반영한 (which=main|test, kind=java|resources) 디렉터리 튜플.

    `text` 는 모듈 자신의 build 파일 텍스트이며, 루트의 `allprojects{}`(루트 모듈 포함)·`subprojects{}`(하위 모듈만) 블록이
    앞에 붙어 있을 수 있다(`_gradle_module`). 리터럴 파서가 읽지 못하는 main/test 접근 형태(`sourceSets["main"]`,
    `named("main")`, `getByName`, `sourceSets.main {}` 등)는 기본값으로 조용히 넘기지 않고 fail closed 한다(§5.3).
    """
    if _UNRECOGNIZED_SOURCESETS.search(text):
        raise LayoutError("build_unsupported: gradle sourceSets dynamic")
    statements = []
    for set_block in _blocks(text, "sourceSets"):
        for body in _blocks(set_block, which):
            kind_text = "\n".join(_blocks(body, kind))
            statements += _statements(kind_text, r"(?<![\w.])")
            statements += _statements(_remove_blocks(body, kind), r"(?<![\w.])" + kind + r"\.")
        statements += _statements(set_block, r"(?<![\w.])" + which + r"\." + kind + r"\.")
    statements += _statements(text, r"(?<![\w.])sourceSets\." + which + r"\." + kind + r"\.")
    result = list(default)
    for action, values in statements:
        if values is None:
            raise LayoutError("build_unsupported: gradle sourceSets dynamic")
        values = [_norm_rel(value) for value in values]
        if action == "replace":
            result = values
        else:
            result += values
    return _dedupe(result)


_DYNAMIC_SETTINGS = re.compile(r"\bfor\s*\(|\bwhile\s*\(|\.(?:each|eachWithIndex|forEach|eachDir|eachFile|collect)\b|\b(?:listOf|arrayOf|mutableListOf|setOf)\s*\(")


@dataclass
class _Settings:
    name: Optional[str]
    includes: list
    dirs: dict
    dynamic: bool


def _read_text(path: Path) -> str:
    try:
        return _strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return ""


def _gradle_file(directory: Path, base: str) -> Optional[Path]:
    for suffix in ("", ".kts"):
        candidate = directory / (base + ".gradle" + suffix)
        if candidate.is_file():
            return candidate
    return None


def _parse_settings(root: Path) -> _Settings:
    settings_file = _gradle_file(root, "settings")
    if settings_file is None:
        return _Settings(None, [], {}, False)
    text = _read_text(settings_file)
    name_match = re.search(r"rootProject\.name\s*=\s*['\"]([^'\"$]+)['\"]", text)
    dynamic = bool(_DYNAMIC_SETTINGS.search(text))
    includes = []
    for match in re.finditer(r"(?<![\w.$])include(?!\w)\s*(\()?", text):
        if match.group(1):
            close = _match_close(text, match.end() - 1)
            args = text[match.end():close] if close > 0 else ""
        else:
            args = _call_args(text, match.end())
        values = _literals(args, allow_wrappers=False)
        if values is None:
            dynamic = True
        else:
            includes += values
    dirs = {}
    for match in re.finditer(r"project\(\s*['\"]([^'\"]+)['\"]\s*\)\s*\.projectDir\s*=\s*([^\n;]+)", text):
        value = match.group(2).strip()
        literal = re.fullmatch(r"""(?:new\s+)?(?:File\(\s*(?:rootDir|settingsDir|rootProject\.projectDir)\s*,\s*|file\(\s*)(?:'([^'$\\]*)'|"([^"$\\]*)")\s*\)""", value)
        if literal:
            dirs[match.group(1)] = literal.group(1) if literal.group(1) is not None else literal.group(2)
        else:
            dynamic = True
    return _Settings(name_match.group(1) if name_match else None, includes, dirs, dynamic)


def _gradle_project_name(text: str) -> str:
    return ":" + text.strip(":")


_SKIP_DIRS = {"build", "buildSrc", "node_modules", "target", "bin", "out", "gradle"}


def _discover_gradle_dirs(root: Path) -> list:
    found = []
    for first in sorted(p for p in root.iterdir() if p.is_dir()):
        if first.name.startswith(".") or first.name in _SKIP_DIRS:
            continue
        if _gradle_file(first, "build"):
            found.append(first.name)
        for second in sorted(p for p in first.iterdir() if p.is_dir()):
            if second.name.startswith(".") or second.name in _SKIP_DIRS:
                continue
            if _gradle_file(second, "build"):
                found.append(first.name + "/" + second.name)
    return found


_PLUGIN = re.compile(r"""['"`](java|java-library|application|war|org\.springframework\.boot|org\.jetbrains\.kotlin\.jvm)['"`]|kotlin\(\s*["']jvm["']\s*\)""")


def _own_gradle_text(root: Path, module_dir: Path, is_root: bool) -> str:
    build_file = _gradle_file(module_dir, "build")
    text = _read_text(build_file) if build_file else ""
    return _remove_blocks(text, "subprojects") if is_root else text


def _plugins_in(text: str) -> set:
    return set(match.group(1) for match in _PLUGIN.finditer(text) if match.group(1))     # kotlin("jvm") 형태는 지금처럼 세지 않는다


def _gradle_packaging(text_no_projects: str, module_dir: Path, shared_text: str = "") -> str:
    """모듈 패키징: 자기 빌드 파일의 플러그인 → 루트 `allprojects{}`(·하위 모듈은 `subprojects{}`)가 적용한 플러그인 → 자기 리터럴
    `sourceSets { main { java { srcDir(s) … } } }` → `src/main/java` 존재 순으로 Java 모듈(jar)을 판정하고, 아무것도 없으면 집계(pom).
    (Carry T14 → Task 18: 루트 블록으로만 java 를 적용하고 비표준 소스 루트를 쓰는 모듈 — multimodule-gradle batch-app — 을 pom 으로 빼지 않는다.)"""
    plugins = _plugins_in(text_no_projects) or _plugins_in(shared_text)
    if "war" in plugins:
        return "war"
    if plugins or (module_dir / "src" / "main" / "java").is_dir():
        return "jar"
    try:
        own_sources = _source_dirs(text_no_projects, "main", "java", ())
    except LayoutError:
        own_sources = ()
    return "jar" if own_sources else "pom"


_REL_VALUE = r"""(?:JavaVersion\.VERSION_(\d+(?:_\d+)*)|JavaVersion\.toVersion\(\s*['"]?([\d.]+)['"]?\s*\)|['"]([\d.]+)['"]|(\d+(?:\.\d+)?))"""


def _gradle_release_in(text: str) -> Optional[int]:
    """§6.1: toolchain → options.release → targetCompatibility → sourceCompatibility."""
    patterns = [
        r"languageVersion(?:\s*=\s*|\.set\(\s*)JavaLanguageVersion\.of\(\s*(\d+)\s*\)",
        r"options\.release(?:\s*=\s*|\.set\(\s*)(\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text)
        if match:
            return int(match.group(1))
    for key in ("targetCompatibility", "sourceCompatibility"):
        for match in re.finditer(r"(?<![\w.])" + key + r"\s*(?:=|\.set\()?\s*" + _REL_VALUE, text):
            raw = next((g for g in match.groups() if g), None)
            if match.group(1):
                raw = "VERSION_" + match.group(1)
            value = java_level.parse_release(raw)
            if value is not None:
                return value
    return None


def _gradle_release(root: Path, module_dir: Path, is_root: bool) -> Optional[int]:
    own = _gradle_release_in(_own_gradle_text(root, module_dir, is_root))
    if own is not None:
        return own
    root_file = _gradle_file(root, "build")
    root_text = _read_text(root_file) if root_file else ""
    shared = []
    for block in ("allprojects", "subprojects"):
        if is_root and block == "subprojects":
            continue
        shared += _blocks(root_text, block)
    for text in shared:
        found = _gradle_release_in(text)
        if found is not None:
            return found
    return None


def _gradle_module(root: Path, path: str, name: str) -> Module:
    module_dir = root if path == "." else root / path
    is_root = path == "."
    own_text = _own_gradle_text(root, module_dir, is_root)
    plain = _remove_blocks(_remove_blocks(own_text, "allprojects"), "subprojects")
    text = own_text
    root_file = _gradle_file(root, "build")
    root_text = _read_text(root_file) if root_file else ""
    shared = _blocks(root_text, "allprojects") + ([] if is_root else _blocks(root_text, "subprojects"))
    if not is_root:                     # 루트의 allprojects{}·subprojects{} 의 sourceSets 를 하위 모듈이 상속(자체 선언이 뒤에 와서 덮는다)
        text = "\n".join(shared + [own_text])
    defaults = GRADLE_DEFAULTS
    source_roots = _source_dirs(text, "main", "java", defaults["source_roots"])
    resource_roots = _source_dirs(text, "main", "resources", defaults["resource_roots"])
    test_sources = _source_dirs(text, "test", "java", (defaults["test_source_root"],))
    test_resources = _source_dirs(text, "test", "resources", (defaults["test_resource_root"],))
    return Module(path=path, name=name, source_roots=source_roots, resource_roots=resource_roots,
                  test_source_root=test_sources[0] if test_sources else defaults["test_source_root"],
                  test_resource_root=test_resources[0] if test_resources else defaults["test_resource_root"],
                  output_dir=defaults["output_dir"], java_release=_gradle_release(root, module_dir, is_root),
                  packaging=_gradle_packaging(plain, module_dir, "\n".join(shared)))


def gradle_layout(root: Path) -> Layout:
    root = Path(root)
    if _gradle_file(root, "settings") is None and _gradle_file(root, "build") is None:
        raise LayoutError(NO_BUILD_FILE)
    settings = _parse_settings(root)
    warnings = []
    root_name = settings.name or root.resolve().name
    entries = [(".", root_name)]
    seen = {"."}

    def add(path: str, name: str):
        if path in seen:
            return
        normal = _norm_rel(path)
        if normal == ".." or normal.startswith("../") or normal.startswith("/"):
            warnings.append("gradle_module_outside_repo: " + path)
            return
        seen.add(normal)
        entries.append((normal, name))

    for include in settings.includes:
        project = _gradle_project_name(include)
        directory = settings.dirs.get(include) or settings.dirs.get(project) or project.strip(":").replace(":", "/")
        add(directory, project)
    if settings.dynamic:
        warnings.append("gradle_settings_dynamic")
        for directory in _discover_gradle_dirs(root):
            add(directory, ":" + directory.replace("/", ":"))
    modules = tuple(_gradle_module(root, path, name) for path, name in entries)
    return Layout(build="gradle", root=root, modules=modules, warnings=_dedupe(warnings))


# ───────────────────────── Java 수준 (§6.1) ─────────────────────────

def java_release_of(root: Path, module: Module, build: str) -> Optional[int]:
    """Maven·Gradle 모듈의 선언된 Java 수준 (없으면 None). Ant·Eclipse 는 모델이 Module.java_release 에 넣는다."""
    root = Path(root)
    module_dir = module.root(root)
    if build == "maven":
        chain = _pom_chain(root, module_dir, None)
        return _maven_release(chain, _properties(chain)) if chain else None
    if build == "gradle":
        return _gradle_release(root, module_dir, module.path in (".", ""))
    return module.java_release


# ───────────────────────── 공개 별칭 (build_adapters 가 쓰는 파서 헬퍼) ─────────────────────────
pom_chain = _pom_chain
pom_properties = _properties
resolve_property = _resolve
xml_text = _text
gradle_file = _gradle_file
read_text = _read_text
strip_comments = _strip_comments
