"""런타임 어댑터 계약과 런타임 중립 헬퍼 (spec §4.1·§7.1).

런타임별 사실(기동 근거, 패키징 명령, classpath 전략, 엔트리포인트, 설정 주입 수단)은 이 패키지의 어댑터 클래스에만 둔다.
판정기·실행기는 계약 메서드만 부른다(REQ-581). Python 3.9 호환.
"""
from __future__ import annotations

import abc
import hashlib
import json
import os
import re
import shutil
import subprocess
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from common_lib.dbjob_adapters.base import mask_java


@dataclass(frozen=True)
class Evidence:
    score: int
    reasons: tuple


@dataclass(frozen=True)
class MainInfo:
    main: str
    style: str               # spring_application | annotation_context | xml_context | command_line_job_runner | plain
    args_format: str
    job_arg: Optional[str] = None
    xml: Optional[str] = None

    def to_json(self) -> dict:
        out = {"main": self.main, "style": self.style, "args_format": self.args_format}
        if self.job_arg is not None:
            out["job_arg"] = self.job_arg
        if self.xml is not None:
            out["xml"] = self.xml
        return out


class AmbiguousMain(Exception):
    """한 Job 을 실행하는 main 이 둘 이상 — 그 진입점만 runtime_unknown: (spec §4.2)."""

    def __init__(self, candidates):
        self.candidates = sorted(candidates)
        super().__init__("main 후보 %d개: %s" % (len(self.candidates), ", ".join(self.candidates)))


class ClasspathError(Exception):
    """비 Boot 런타임 의존 복사(빌드 어댑터의 복사 단계) 실패 — prepare-test-env 는 exit 2 + 출력 마지막 30줄 (spec §11)."""


@dataclass
class Classpath:
    strategy: str            # boot_fat_jar | runnable_jar | copy_dependencies
    jar: Optional[str]
    lib_dir: Optional[str]
    runtime_path: str
    checks: dict = field(default_factory=dict)

    def to_json(self) -> dict:
        return {"strategy": self.strategy, "jar": self.jar, "lib_dir": self.lib_dir, "runtime_path": self.runtime_path, "checks": dict(self.checks)}


@dataclass
class JavaMain:
    fqn: str
    path: Path
    body: str


@dataclass
class Project:
    root: Path
    build_text: str
    classes: dict = field(default_factory=dict)   # FQN -> 주석을 지운 소스(문자열은 유지)
    files: dict = field(default_factory=dict)     # FQN -> 파일 Path
    xml: dict = field(default_factory=dict)       # classpath 상대 경로 -> 주석을 지운 XML
    mains: list = field(default_factory=list)     # [JavaMain]
    dependencies: dict = field(default_factory=dict)   # artifactId -> version (빌드 어댑터 dependencies(), §6.2a) — 버전 불명이면 ""
    jar_names: tuple = ()                              # Ant·Eclipse classpath jar 파일 이름 (spring_major 증거)
    boot_major_flag: Optional[int] = None              # 사용자 --boot-major (versions.boot_major 의 user_flag)
    source_roots: tuple = ()                           # 절대 경로 (4d §5.6) — scan_project 가 채운다. 비면 src/main/java
    resource_roots: tuple = ()                         # 절대 경로 — 비면 src/main/resources
    module_root: Optional[Path] = None                 # 모듈 루트(빌드 파일 위치) — 레이아웃 없이 스캔하면 root

    def source_dirs(self) -> tuple:
        """스캔한 소스 루트(절대). 직접 만든 Project(루트 미지정)는 지금의 src/main/java."""
        return tuple(self.source_roots) or (Path(self.root) / "src" / "main" / "java",)

    def resource_dirs(self) -> tuple:
        """스캔한 리소스 루트(절대). 루트 미지정이면 지금의 src/main/resources."""
        return tuple(self.resource_roots) or (Path(self.root) / "src" / "main" / "resources",)

    def resource_path(self, rel: str) -> Path:
        """classpath 상대 경로 → 처음으로 그 파일이 있는 리소스 루트의 경로(없으면 첫 루트 기준)."""
        return ResourceRoots(self.resource_dirs()) / rel

    def resolve(self, simple: str, context_fqn: str) -> Optional[str]:
        """단순명(또는 FQN) → 이 프로젝트의 FQN (context 파일 import → 같은 패키지 순). 없으면 None."""
        if simple in self.classes:
            return simple
        text = self.classes.get(context_fqn, "")
        imp = re.search(r"^\s*import\s+([\w.]+\.%s)\s*;" % re.escape(simple), text, re.M)
        if imp and imp.group(1) in self.classes:
            return imp.group(1)
        pkg = context_fqn.rsplit(".", 1)[0] if "." in context_fqn else ""
        cand = ("%s.%s" % (pkg, simple)) if pkg else simple
        return cand if cand in self.classes else None


class ResourceRoots:
    """여러 리소스 루트를 한 디렉터리처럼 쓴다 — `roots / rel` 은 rel 이 처음 있는 루트의 경로(없으면 첫 루트 기준) (4d §5.6).
    루트가 하나(src/main/resources)면 지금의 `res / rel` 과 같다."""

    def __init__(self, roots):
        self.roots = tuple(Path(r) for r in roots)

    def __truediv__(self, rel):
        for root in self.roots:
            if (root / rel).exists():
                return root / rel
        return self.roots[0] / rel

    def is_dir(self) -> bool:
        return any(root.is_dir() for root in self.roots)

    def __str__(self) -> str:
        return ", ".join(str(r) for r in self.roots)


def match_brace(text: str, open_idx: int) -> int:
    """text[open_idx] 의 `{` 또는 `(` 에 맞는 닫는 위치. 문자열·문자 리터럴 안은 건너뛴다. 없으면 len(text)."""
    opening = text[open_idx]
    closing = {"{": "}", "(": ")"}[opening]
    depth, i, n = 0, open_idx, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"'":
            j = i + 1
            while j < n and text[j] != ch:
                j += 2 if text[j] == "\\" else 1
            i = j + 1
            continue
        if ch == opening:
            depth += 1
        elif ch == closing:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


_PKG = re.compile(r"^\s*package\s+([\w.]+)\s*;", re.M)
_TYPE = re.compile(r"\b(?:class|interface|enum|record)\s+([A-Z]\w*)")
_MAIN = re.compile(r"\bpublic\s+static\s+void\s+main\s*\(\s*(?:final\s+)?String\s*(?:\[\s*\]\s*\w+|\.\.\.\s*\w+|\w+\s*\[\s*\])\s*\)[^{;]*\{")


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def build_text(root: Path, build: Optional[str] = None) -> str:
    """pom·gradle 텍스트(주석 제거) 연결. Ant·Eclipse 는 빌드 정의 파일(build_adapters.base.ANT_ECLIPSE_TEXT_FILES) 텍스트도 이어 붙인다(§6.2a)."""
    names = ["pom.xml", "build.gradle", "build.gradle.kts"]
    if build in ("ant", "eclipse"):
        from common_lib.build_adapters.base import ANT_ECLIPSE_TEXT_FILES      # 지연 import — build_adapters 는 module top 에서 이 모듈을 import 하지 않는다(P-6)
        names += list(ANT_ECLIPSE_TEXT_FILES)
    return "".join(re.sub(r"<!--.*?-->", "", _read(root / n), flags=re.S) for n in names if (root / n).exists())


def scan_project(root, layout=None, module=None, dependencies=None, jar_names=(), boot_major=None) -> Project:
    """프로젝트 소스 스캔. layout 이 None 이면 `src/main/java`·`src/main/resources`(기존 동작, 바이트 불변),
    있으면 `module.source_roots`·`resource_roots`(모듈 루트 기준)를 훑는다. boot_major 는 사용자 --boot-major."""
    root = Path(root)
    build = getattr(layout, "build", None)
    base = module.root(root) if module is not None else root
    proj = Project(root=root, build_text=build_text(base, build), dependencies=dict(dependencies or {}), jar_names=tuple(jar_names or ()),
                   boot_major_flag=boot_major)
    if module is None:
        src_roots, res_roots = [root / "src" / "main" / "java"], [root / "src" / "main" / "resources"]
    else:
        src_roots, res_roots = [base / r for r in module.source_roots], [base / r for r in module.resource_roots]
    proj.source_roots, proj.resource_roots, proj.module_root = tuple(src_roots), tuple(res_roots), base
    for src in src_roots:
        for f in (sorted(src.rglob("*.java")) if src.is_dir() else []):
            text = mask_java(_read(f), strings=False)
            pkg, typ = _PKG.search(text), _TYPE.search(text)
            if not typ:
                continue
            fqn = ("%s.%s" % (pkg.group(1), typ.group(1))) if pkg else typ.group(1)
            proj.classes[fqn], proj.files[fqn] = text, f
            m = _MAIN.search(text)
            if m:
                proj.mains.append(JavaMain(fqn, f, text[m.end():match_brace(text, m.end() - 1)]))
    for res in res_roots:
        for f in (sorted(res.rglob("*.xml")) if res.is_dir() else []):
            proj.xml[f.relative_to(res).as_posix()] = re.sub(r"<!--.*?-->", "", _read(f), flags=re.S)
    return proj


def base_package(project: Project) -> str:
    """프로젝트 전체 클래스(main 만이 아니라 Job·Step 등 포함)의 공통 패키지 — jdeps -include 범위."""
    pkgs = [f.rsplit(".", 1)[0].split(".") for f in project.classes if "." in f]
    if not pkgs:
        return ""
    common = pkgs[0]
    for p in pkgs[1:]:
        n = 0
        while n < min(len(common), len(p)) and common[n] == p[n]:
            n += 1
        common = common[:n]
    return ".".join(common)


def default_runner(cmd: list, cwd: Path, timeout: int = 900, env: Optional[dict] = None) -> tuple:
    """env 가 있으면 os.environ 위에 덮는다 (빌드 JDK — final-fix I-2). 없으면 상속 그대로."""
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, **env} if env else None)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def call_runner(runner, cmd: list, cwd: Path, timeout: int = 900, env: Optional[dict] = None) -> tuple:
    """runner(cmd, cwd, timeout[, env=]) — env 를 받는 runner(default_runner·selftest CLASSPATH_RUNNER 훅)에만 env 를 넘긴다.
    3인자 runner(기존 주입 훅)는 그대로 부른다."""
    if env:
        import inspect
        try:
            params = inspect.signature(runner).parameters
            accepts = "env" in params or any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
        except (TypeError, ValueError):
            accepts = False
        if accepts:
            return runner(cmd, cwd, timeout, env=env)
    return runner(cmd, cwd, timeout)


def find_jdeps() -> Optional[str]:
    home = os.environ.get("JAVA_HOME", "")
    cand = Path(home) / "bin" / "jdeps" if home else None
    return str(cand) if cand is not None and cand.exists() else shutil.which("jdeps")


_PROFILE = re.compile(r"<profile>(.*?)</profile>", re.S)


def _packager_profile(build: str, plugin: str) -> Optional[str]:
    """패키저 플러그인이 <profile> 안에만 있으면 그 프로파일 id ("" = id 없음). 기본 빌드에도 있으면 None.
    판정에는 쓰지 않는다 — 기본 package_command 는 프로파일을 켜지 않으므로 근거 기록용이다."""
    if plugin in _PROFILE.sub("", build):
        return None
    for body in _PROFILE.findall(build):
        if plugin in body:
            pid = re.search(r"<id>\s*([^<]*?)\s*</id>", body)
            return pid.group(1) if pid else ""
    return None


_XML_JOB_ANY = re.compile(r"<(?:batch:)?job\s+[^>]*\bid\s*=\s*\"[^\"]+\"")


def jar_checks(project: Project, jar, runner=default_runner, jdeps="auto") -> dict:
    """실행 jar 판정 근거 (spec §7.1): 패키저, Main-Class, XML 네임스페이스 항목, jdeps 폐포."""
    jar = Path(jar) if jar else None
    checks = {"packager": None, "jar": jar.name if jar else None, "main_class": None, "xml_namespaces": None, "jdeps": None}
    b = project.build_text
    if "maven-shade-plugin" in b:
        checks["packager"] = "shade"
    elif "maven-assembly-plugin" in b and "jar-with-dependencies" in b:
        checks["packager"] = "assembly"
    if checks["packager"]:
        prof = _packager_profile(b, "maven-%s-plugin" % checks["packager"])
        if prof is not None:
            checks["packager_profile"] = prof
    if jar is None or not jar.is_file():
        return checks
    try:
        with zipfile.ZipFile(jar) as zf:
            names = set(zf.namelist())

            def read(n):
                return zf.read(n).decode("utf-8", "replace") if n in names else ""
            manifest, handlers, schemas = read("META-INF/MANIFEST.MF"), read("META-INF/spring.handlers"), read("META-INF/spring.schemas")
    except (OSError, zipfile.BadZipFile) as exc:
        checks["error"] = str(exc)
        return checks
    mc = re.search(r"^Main-Class:\s*(\S+)", manifest, re.M)
    checks["main_class"] = mc.group(1) if mc else None
    if any(_XML_JOB_ANY.search(t) for t in project.xml.values()):
        flat = lambda s: s.replace("\\", "")  # noqa: E731
        checks["xml_namespaces"] = ("www.springframework.org/schema/batch=" in flat(handlers)
                                    and "www.springframework.org/schema/batch/" in flat(schemas))
    tool = find_jdeps() if jdeps == "auto" else jdeps
    if not tool:
        checks["jdeps"] = "unavailable"
    else:
        pkg = base_package(project)
        cmd = [tool, "--multi-release", "17", "-summary"] + (["-include", re.escape(pkg) + r"\..*"] if pkg else []) + [str(jar)]
        try:
            rc, out = runner(cmd, project.root, 300)
        except (subprocess.TimeoutExpired, OSError) as exc:   # 시한 초과·깨진 jdeps → 판정 불가, 폴백
            checks["jdeps"] = "error"
            checks["jdeps_error"] = "%s: %s" % (type(exc).__name__, exc)
            return checks
        checks["jdeps"] = "ok" if rc == 0 and "not found" not in out else "not_found"
    return checks


def runnable(checks: dict) -> bool:
    return bool(checks.get("packager") and checks.get("jar") and not str(checks["jar"]).startswith("original-")
                and checks.get("main_class") and checks.get("xml_namespaces") in (None, True) and checks.get("jdeps") == "ok")


def _maven_module(project: Project):
    """resolve_nonboot_classpath 의 빌드 모듈 — project.module_root(4d scan_project) 가 루트와 다르면 그 상대 경로, 아니면 루트 모듈 "."."""
    from common_lib.source_layout import Module
    path = "."
    mroot = getattr(project, "module_root", None)
    if mroot is not None:
        try:
            path = Path(mroot).resolve().relative_to(Path(project.root).resolve()).as_posix() or "."
        except ValueError:
            path = "."
    return Module(path, Path(mroot or project.root).name, ("src/main/java",), ("src/main/resources",), "src/test/java", "src/test/resources",
                  "target/classes", None, "jar")


def resolve_nonboot_classpath(project: Project, jar, resolve=True, force=None, runner=default_runner, jdeps="auto",
                              build_adapter=None, build_module=None, build_opts=None) -> Classpath:
    """비 Boot classpath 전략 (spec §7.1, 4d §3.2 R-F5). resolve=False 는 빌드 전 정적 예측(copy_dependencies, resolved=false).
    force="copy_dependencies" 는 프로브가 NoClassDefFoundError 를 본 뒤의 폴백(runtime_fallback=true).
    jar_checks·runnable 판정·force 폴백은 여기 남고, 복사 단계·lib_dir 은 빌드 어댑터(MavenAdapter.copy_runtime_libs / runtime_classpath)에 위임한다.
    어댑터의 BuildFailed 는 이 함수의 계약대로 ClasspathError(출력 꼬리)로 바꾼다.
    build_adapter 가 Maven 이 아니면(Gradle Task 17·Ant Task 19) resolve·force 모두 그 어댑터의 runtime_classpath(resolve=True)에 위임한다
    (jar 판정 jdeps 최적화 없이 copy_dependencies; BuildUnsupported 는 호출자가 사유로 받는다)."""
    from common_lib.build_adapters.base import BuildFailed, BuildOptions          # 지연 import (P-6)
    if resolve and build_adapter is not None and getattr(build_adapter, "id", "maven") != "maven":
        try:
            bcp = build_adapter.runtime_classpath(Path(project.root), build_module or _maven_module(project), build_opts or BuildOptions(), True, runner)
        except BuildFailed as exc:
            text = str(exc)
            raise ClasspathError(text.split("\n", 1)[1] if text.startswith("build_failed:") and "\n" in text else text)
        checks = {"resolved": True}
        if force is not None:
            checks.update({"forced": force, "runtime_fallback": True})
        strategy = bcp.strategy if bcp.strategy in ("copy_dependencies", "classes_dir") else "copy_dependencies"   # Ant 클래스 디렉터리 산출물 (Task 19)
        return Classpath(strategy, bcp.app_artifact, bcp.lib_dir, "/app/app.jar:/app/lib/*", checks)
    from common_lib.build_adapters.maven import MavenAdapter
    adapter, module = MavenAdapter(), _maven_module(project)
    root = Path(project.root)
    jar = Path(jar) if jar else None
    rel = None
    if jar is not None:
        try:
            rel = jar.resolve().relative_to(project.root.resolve()).as_posix()
        except ValueError:
            rel = str(jar)
    if not resolve:
        try:
            lib_static = adapter.runtime_classpath(root, module, BuildOptions(), False).lib_dir
        except Exception:                                                    # noqa: BLE001 — 깨진 pom 은 정적 예측을 막지 않는다(경로 규칙은 같다)
            from common_lib.build_adapters.base import module_prefix
            from common_lib.build_adapters.maven import LIB_DIR
            lib_static = module_prefix(module) + LIB_DIR
        checks = jar_checks(project, None)
        checks.update({"resolved": False, "jar": jar.name if jar else None})
        return Classpath("copy_dependencies", rel, lib_static, "/app/app.jar:/app/lib/*", checks)
    checks = jar_checks(project, jar, runner, jdeps) if force is None else {"forced": force}
    checks["resolved"] = True
    if force is None and runnable(checks):
        return Classpath("runnable_jar", rel, None, "/app/app.jar", checks)
    try:
        lib_dir = adapter.copy_runtime_libs(root, module, BuildOptions(), runner)
    except BuildFailed as exc:
        text = str(exc)
        raise ClasspathError(text.split("\n", 1)[1] if text.startswith("build_failed:") and "\n" in text else text)
    if force is not None:
        checks["runtime_fallback"] = True
    return Classpath("copy_dependencies", rel, lib_dir, "/app/app.jar:/app/lib/*", checks)


class RuntimeAdapter(abc.ABC):
    """런타임 어댑터 계약 (spec §4.1). 판정기·실행기는 이 메서드만 부른다."""
    id = ""
    runtime = ""

    @abc.abstractmethod
    def matches(self, project: Project) -> Optional[Evidence]:
        """앱이 이 런타임이라는 근거. 점수는 근거 가중치의 최댓값."""

    def entry_main(self, project: Project, entry: dict) -> Optional[MainInfo]:
        return None

    @abc.abstractmethod
    def package_command(self, build: str) -> list:
        """compose build 전 실행 jar 를 만드는 명령 — HTTP 파이프라인·기존 오류 문구 호환용 (4d §3.2). 새 코드는 packaging() + 빌드 어댑터."""

    def packaging(self) -> str:
        """패키징 의도 (4d §3.2): "boot_fat_jar" | "plain_jar". 명령은 빌드 어댑터가 만든다."""
        return "boot_fat_jar" if self.runtime == "boot" else "plain_jar"

    @abc.abstractmethod
    def classpath_strategy(self, project: Project, jar, **kw) -> Classpath:
        """§7.1 classpath 전략."""

    @abc.abstractmethod
    def compose_entrypoint(self, cp) -> list:
        """compose 서비스 entrypoint — main 을 넣지 않는다(실행기가 앱 인자 맨 앞에 둔다)."""

    @abc.abstractmethod
    def override_via(self, source: dict) -> Optional[str]:
        """설정 출처 → 주입 수단 (요구사항 REQ-521 표). None = 재정의 수단 없음."""

    def job_launch_args(self, entry: dict) -> list:
        return []

    def resident_main(self, project: Project, entry: dict) -> Optional[MainInfo]:
        """비 Boot 상주 진입점을 띄우는 main (spec §5.5). 후보가 둘 이상이면 AmbiguousMain 을 raise, 없으면 None.
        Boot 는 SpringApplication main 이 이미 정해져 있으므로 None."""
        return None

    @abc.abstractmethod
    def readiness_kinds(self) -> tuple:
        """이 런타임에서 쓸 수 있는 준비 신호 kind — 우선순위 순 (spec §6.1·§7.1)."""


_VIA_NONBOOT = {"property_source": "jvm_sysprop", "placeholder": "jvm_sysprop", "sysprop": "jvm_sysprop", "classpath_file": "overlay_file",
                "sysenv": "env"}
NONBOOT_READINESS_KINDS = ("log_marker", "agent_marker", "listen_port", "db_write", "log_literal")   # spec §7.1 ①~⑤


class NonBootAdapter(RuntimeAdapter):
    """spring·plain 공통: `java -cp /bbtg-overlay:<classpath>` 엔트리포인트, -D·overlay 주입, §7.1 classpath 전략."""

    def package_command(self, build):
        from common_lib.build_adapters import registry as build_registry          # 지연 import (P-6) — 명령 리터럴의 정본은 빌드 어댑터 (R-20)
        return (build_registry.by_id(build) or build_registry.by_id("maven"))().legacy_argv("plain_jar")

    def packaging(self):
        return "plain_jar"

    def classpath_strategy(self, project, jar, **kw):
        return resolve_nonboot_classpath(project, jar, **kw)

    def compose_entrypoint(self, cp):
        return ["java", "-cp", "/bbtg-overlay:" + cp.runtime_path]

    def override_via(self, source):
        return _VIA_NONBOOT.get((source or {}).get("kind"))

    def job_launch_args(self, entry):
        rm = ((entry.get("launch") or {}).get("runtime_main")) or {}
        if not rm.get("main"):
            return []
        if rm.get("style") == "command_line_job_runner":
            return [rm["main"], rm.get("xml") or "", rm.get("job_arg") or entry.get("name", "")]
        if str(rm.get("args_format", "")).startswith("<jobName>"):
            return [rm["main"], rm.get("job_arg") or entry.get("name", "")]
        return [rm["main"]]

    def readiness_kinds(self):
        return NONBOOT_READINESS_KINDS


RUNTIME_JSON = ".bbtg/artifacts/test-env/runtime.json"      # 경로 상수 정본 — inspect-batch·run-batch-job·--probe-forms 가 import 한다 (#15)
PROBE_JSON = ".bbtg/artifacts/test-env/forms-probe.json"


def artifact_sha256(root):
    """runtime.json 의 jar 내용 다이제스트(coverage_tools.jar_content_digest) — runtime.json·jar 가 없으면 None. forms-probe 결과가 지금 jar 에 대한 것인지 가른다(S-I5)."""
    p = Path(root) / RUNTIME_JSON
    try:
        jar = json.loads(p.read_text(encoding="utf-8")).get("jar") if p.is_file() else None
    except (OSError, ValueError):
        return None
    f = Path(root) / jar if jar else None
    if f is None:
        return None
    from common_lib.coverage_tools import jar_content_digest      # 지연 import — 비교 함수의 정본은 하나 (타임스탬프를 무시하는 내용 다이제스트)
    return jar_content_digest(f)


# 4d §3.2: COPY_DEPS 정본은 build_adapters.maven — 재노출만 (파일 끝 import: build_adapters 는 module top 에서 이 모듈을 import 하지 않는다, P-6)
from common_lib.build_adapters.maven import COPY_DEPS  # noqa: E402,F401
