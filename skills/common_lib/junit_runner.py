# -*- coding: utf-8 -*-
"""Ant·Eclipse 테스트 실행기 (4d spec §8.2, REQ-602a·b·c, Task 21).

  1. 테스트 의존: test_compat 좌표 → 캐시 `<cache>/<sha256(좌표)>/`(fcntl.flock 키 잠금, 임시 디렉터리 → os.replace, manifest 마지막).
     획득 함수(copier)는 호출자(Ant·Eclipse 어댑터)가 주입한다 — 이 파일에는 빌드 도구 이름·명령이 없다(빌드 lint scan_build 대상, R-29).
  2. 테스트 컴파일: 도구 JDK javac --release N (toolchain.javac_argv — -encoding 한 번, P-18) → <module>/.bbtg/build/test-classes, 테스트 리소스 복사.
  3. 실행: JUnit Platform Console Standalone, 시스템 프로퍼티는 Maven 경로와 같은 값(build_sys_props), 비밀값은 env 로만(REQ-599d).
  4. 결과: Console 레거시 XML(TEST-junit-jupiter.xml) → 클래스별 TEST-<FQN>.xml 을 <module>/target/surefire-reports 에(R-10).
  5. 종료 코드: 0 = 모두 통과, 1 = 테스트 실패 또는 실행 0건, 2 = build_failed:/build_unsupported:(메시지 출력).
Python 3.9 호환.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

from common_lib import test_compat
from common_lib.build_adapters import reasons
from common_lib.build_adapters.base import BuildFailed, BuildUnsupported

TEST_LIB_CACHE = Path.home() / ".cache" / "bbtg" / "test-lib"
MANIFEST = "manifest.json"                     # {"coordinates": [...], "files": {name: sha256}} — 마지막에 쓴다(완료 표식)
TEST_CLASSES_DIR = ".bbtg/build/test-classes"
SUREFIRE_DIR = "target/surefire-reports"       # R-10: 기존 surefire 파서·forms E2E·troubleshoot-failures 가 읽는 위치
CONSOLE_PREFIX = "junit-platform-console-standalone-"
JUPITER_REPORT = "TEST-junit-jupiter.xml"
DEFAULT_INCLUDES = ("Test*", "*Test", "*Tests", "*TestCase")   # 선택이 비었을 때 — surefire 기본 includes 와 같은 단순 이름 패턴
OUTPUT_TAIL = 60
STALE_TMP_SECONDS = 3600                       # 잠금 아래 지우는 죽은 다운로드 임시 디렉터리(.tmp-*)의 나이
TRACE: Optional[list] = None                   # selftest 훅: list 면 ("javac"|"console", argv, env) 기록


class TestTimeout(Exception):
    """Console 실행이 시간 제한을 넘었다 — 프로세스 그룹은 이미 종료됐다. output = 회수한 출력."""

    def __init__(self, output: str = "", timeout=None):
        super().__init__("test timeout (%ss)" % timeout)
        self.output = output or ""
        self.timeout = timeout


def _trace(kind, argv, env=None):
    if TRACE is not None:
        TRACE.append((kind, list(argv), dict(env or {})))


def coordinates(java_release: int, dialect: str = "mysql") -> list:
    """테스트 의존 좌표 — 정본은 test_compat.test_lib_coordinates (rest-assured 없음, R-27)."""
    return test_compat.test_lib_coordinates(java_release, dialect)


# ───────────────────────── 1. 테스트 의존 캐시 ─────────────────────────
def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(str(path), "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _valid(target: Path, coords: list) -> bool:
    """manifest 가 있고 좌표가 같고 기록된 파일이 모두 있고 sha256 이 맞으면 True."""
    manifest = target / MANIFEST
    if not manifest.is_file():
        return False
    try:
        data = json.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict):                            # 손상된 manifest(목록·숫자 등) = 미완성 캐시
        return False
    files = data.get("files")
    if data.get("coordinates") != sorted(coords) or not isinstance(files, dict) or not files:
        return False
    for name, sha in files.items():
        path = target / name
        if not path.is_file() or _sha256(path) != sha:
            return False
    return True


def _unavailable() -> BuildUnsupported:
    return BuildUnsupported(reasons.reason(reasons.TEST_LIBS_UNAVAILABLE))


def _sweep_stale_tmp(cache: Path) -> None:
    """잠금 아래: STALE_TMP_SECONDS 보다 오래된 .tmp-* (죽은 프로세스의 다운로드 잔재)를 지운다. 최근 것은 다른 키의 진행 중 다운로드일 수 있어 둔다."""
    limit = time.time() - STALE_TMP_SECONDS
    for path in cache.glob(".tmp-*"):
        try:
            if path.is_dir() and path.stat().st_mtime < limit:
                shutil.rmtree(str(path), ignore_errors=True)
        except OSError:
            continue


def ensure_test_lib(java_release: int, dialect: str, explicit_dir=None, copier=None, cache=TEST_LIB_CACHE) -> Path:
    """테스트 의존 jar 디렉터리. explicit_dir(--test-lib-dir)이 있으면 그대로(jar ≥ 1 아니면 사유), copier 가 없으면 사유.
    캐시 키 = test_compat.coordinates_key(coords). 유효한 캐시는 재사용, 아니면 키 잠금 아래 다시 확인 → 임시 디렉터리에 받기 →
    파일 sha256 기록 → os.replace 로 공개 → manifest 를 마지막에 쓴다(manifest 가 없으면 미완성으로 본다)."""
    if explicit_dir:
        path = Path(explicit_dir)
        if not path.is_dir() or not any(path.glob("*.jar")):
            raise _unavailable()
        return path
    if copier is None:
        raise _unavailable()
    import fcntl
    coords = coordinates(java_release, dialect)
    cache = Path(cache)
    key = test_compat.coordinates_key(coords)
    target = cache / key
    if _valid(target, coords):
        return target
    try:
        cache.mkdir(parents=True, exist_ok=True)
        lock = open(str(cache / (key + ".lock")), "a+")
    except OSError as exc:                                    # 캐시를 만들 수 없다(권한·파일 충돌) — --test-lib-dir 로 우회
        raise _unavailable() from exc
    with lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            if _valid(target, coords):                        # 다른 프로세스가 잠금을 쥔 동안 받아 두었다
                return target
            _sweep_stale_tmp(cache)
            try:
                tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=str(cache)))
            except OSError as exc:
                raise _unavailable() from exc
            try:
                copier(list(coords), tmp)
                files = {p.name: _sha256(p) for p in sorted(tmp.glob("*.jar"))}
                if not files:
                    raise BuildFailed("build_failed: test libraries download produced no jars (%s)" % tmp)
                if target.exists():                           # 손상·미완성 캐시
                    shutil.rmtree(str(target))
                os.replace(str(tmp), str(target))
            finally:
                if tmp.exists():
                    shutil.rmtree(str(tmp), ignore_errors=True)
            partial = target / (MANIFEST + ".part")
            partial.write_text(json.dumps({"coordinates": sorted(coords), "files": files}, indent=2), encoding="utf-8")
            os.replace(str(partial), str(target / MANIFEST))
            return target
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


# ───────────────────────── 2. 테스트 컴파일 ─────────────────────────
def classpaths(test_libs: list, app, lib_entries: list, test_classes_dir) -> tuple:
    """(컴파일, 실행) classpath 문자열 목록 — 컴파일 [test-lib…, app, runtime lib…], 실행 [test-classes, test-lib…, app, runtime lib…]."""
    head = [str(p) for p in test_libs] + ([str(app)] if app else []) + [str(p) for p in lib_entries]
    return head, [str(test_classes_dir)] + head


def _tail(text: str, n: int) -> str:
    return "\n".join((text or "").splitlines()[-n:])


def _java_sources(test_root: Path) -> list:
    return sorted(p for p in Path(test_root).rglob("*.java") if p.is_file()) if Path(test_root).is_dir() else []


def _argfile_line(path: Path) -> str:
    return '"%s"' % str(path).replace("\\", "\\\\").replace('"', '\\"')


def compile_tests(module_root: Path, test_root: Path, out_dir: Path, classpath: list, release: int, tool, resources_root=None) -> None:
    """도구 JDK javac --release N 으로 test_root/**/*.java → out_dir. 테스트 리소스(resources_root, 기본 bbtg-test/resources)를 out_dir 로 복사.
    실패 → BuildFailed("build_failed: test compile failed:\\n" + 출력 꼬리 40줄)."""
    from common_lib.toolchain import javac_argv
    module_root, out_dir = Path(module_root), Path(out_dir)
    sources = _java_sources(test_root)
    if not sources:
        raise BuildFailed("build_failed: test compile failed:\nno test sources under %s" % test_root)
    if out_dir.exists():
        shutil.rmtree(str(out_dir))                            # 지난 실행의 클래스가 선택에 섞이지 않게
    out_dir.mkdir(parents=True)
    argfile = out_dir.parent / "tests.txt"
    argfile.write_text("".join(_argfile_line(p) + "\n" for p in sources), encoding="utf-8")
    argv = javac_argv(tool, int(release), ["-d", str(out_dir), "-cp", os.pathsep.join(str(c) for c in classpath), "@" + str(argfile)])
    _trace("javac", argv)
    proc = subprocess.run(argv, cwd=str(module_root), capture_output=True, text=True)
    if proc.returncode != 0:
        raise BuildFailed("build_failed: test compile failed:\n" + _tail((proc.stdout or "") + (proc.stderr or ""), 40))
    resources = Path(resources_root) if resources_root else module_root / "bbtg-test" / "resources"
    if resources.is_dir():
        for src in resources.rglob("*"):
            if src.is_file():
                dest = out_dir / src.relative_to(resources)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(src), str(dest))


# ───────────────────────── 3. 실행 ─────────────────────────
def console_argv(console_jar: Path, tool, class_path: list, select_classes: list, reports_dir: Path, sys_props: list,
                 include_tags=None, exclude_tags=("diagnostic",)) -> list:
    """Console Launcher argv. `FQN#method` 선택은 --select-method 로 바꾼다(Maven -Dtest=Class#method 와 같은 뜻)."""
    from common_lib.toolchain import java
    argv = [java(tool)] + list(sys_props) + ["-jar", str(console_jar), "execute", "--class-path", os.pathsep.join(str(c) for c in class_path)]
    for selected in select_classes:
        argv += ["--select-method", selected] if "#" in selected else ["--select-class", selected]
    argv += ["--reports-dir", str(reports_dir), "--details=tree", "--disable-banner"]
    for tag in include_tags or ():
        argv += ["--include-tag", tag]
    for tag in exclude_tags or ():
        argv += ["--exclude-tag", tag]
    return argv


def split_tag_props(sys_props: list) -> tuple:
    """실행기의 surefire 태그 프로퍼티(coverage_tools.tag_props: -Dgroups= | -DexcludedGroups=)를 Console 태그 옵션으로 바꾼다.
    반환 = (남은 프로퍼티, include_tags | None, exclude_tags). 둘 다 없으면 기본 exclude ("diagnostic",)."""
    rest, include, exclude = [], None, None
    for prop in sys_props:
        if prop.startswith("-Dgroups="):
            include = [t.strip() for t in prop.split("=", 1)[1].split(",") if t.strip()]
        elif prop.startswith("-DexcludedGroups="):
            exclude = tuple(t.strip() for t in prop.split("=", 1)[1].split(",") if t.strip())
        else:
            rest.append(prop)
    if exclude is None:
        exclude = () if include else ("diagnostic",)
    return rest, include, exclude


def discover_classes(test_root: Path) -> list:
    """test_root 아래 .java 파일 → FQN (디렉터리 = 패키지)."""
    out = []
    for path in _java_sources(test_root):
        rel = path.relative_to(test_root).with_suffix("")
        out.append(".".join(rel.parts))
    return out


def select_classes(test_classes: str, available: list) -> list:
    """--test-classes(쉼표, 단순 이름·FQN·glob 패턴·#method) → 선택 목록(발견 순서). 비면 DEFAULT_INCLUDES 와 맞는 클래스."""
    selectors = [s.strip() for s in (test_classes or "").split(",") if s.strip()]
    if not selectors:
        return [fqn for fqn in available if any(fnmatch.fnmatchcase(fqn.rsplit(".", 1)[-1], pat) for pat in DEFAULT_INCLUDES)]
    out = []
    for selector in selectors:
        cls, _, method = selector.partition("#")
        cls = cls[:-5] if cls.endswith(".java") else cls
        for fqn in available:
            name = fqn if "." in cls else fqn.rsplit(".", 1)[-1]
            if fnmatch.fnmatchcase(name, cls):
                chosen = fqn + "#" + method if method else fqn
                if chosen not in out:
                    out.append(chosen)
    return out


def _run_console(argv: list, cwd: Path, env: dict, timeout=None) -> tuple:
    """Console 프로세스 실행 (새 세션 — 실행기 시그널 정리가 프로세스 그룹째 죽일 수 있게 coverage_tools._ACTIVE 에 등록).
    timeout(초) 초과 → 프로세스 그룹 kill + 유계 출력 회수 뒤 TestTimeout(출력) (run_test_process 와 같은 순서)."""
    from common_lib import coverage_tools
    proc = subprocess.Popen(argv, cwd=str(cwd), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            start_new_session=True)
    coverage_tools._ACTIVE["proc"] = proc
    try:
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            coverage_tools.kill_process_group(proc)
            out, err = coverage_tools.drain_after_kill(proc)
            raise TestTimeout((out or "") + (err or ""), timeout)
    finally:
        coverage_tools._ACTIVE["proc"] = None
    return proc.returncode, out or ""


# ───────────────────────── 4. 리포트 정규화 ─────────────────────────
def _parse_xml(path: Path):
    """DOCTYPE·ENTITY 가 든 XML 은 읽지 않는다(Console 리포트에는 없다 — billion-laughs 방지). 잘린·깨진 리포트 → BuildFailed."""
    try:
        data = Path(path).read_bytes()
        if b"<!DOCTYPE" in data or b"<!ENTITY" in data:
            raise ValueError("DOCTYPE in report")
        return ET.fromstring(data)
    except (OSError, ValueError, ET.ParseError) as exc:      # ParseError 는 SyntaxError 하위
        raise BuildFailed("build_failed: test report unreadable: %s (%s)" % (path, exc)) from exc


def normalize_reports(reports_dir: Path, surefire_dir: Path) -> list:
    """TEST-junit-jupiter.xml → 클래스별 TEST-<FQN>.xml (testsuite tests/failures/errors/skipped 재계산, testcase classname 유지).
    surefire_dir 의 이전 TEST-*.xml 은 지운다(이번 실행 결과만 남긴다). 반환 = 쓴 파일 목록(클래스 이름 순)."""
    surefire_dir = Path(surefire_dir)
    surefire_dir.mkdir(parents=True, exist_ok=True)
    for old in surefire_dir.glob("TEST-*.xml"):
        old.unlink()
    source = Path(reports_dir) / JUPITER_REPORT
    if not source.is_file():
        return []
    root = _parse_xml(source)
    groups: dict = {}
    for case in root.findall("testcase"):
        groups.setdefault(case.get("classname") or "unknown", []).append(case)
    written = []
    for fqn in sorted(groups):
        cases = groups[fqn]
        suite = ET.Element("testsuite", {
            "name": fqn,
            "tests": str(len(cases)),
            "failures": str(sum(1 for c in cases if c.find("failure") is not None)),
            "errors": str(sum(1 for c in cases if c.find("error") is not None)),
            "skipped": str(sum(1 for c in cases if c.find("skipped") is not None)),
            "time": "%.3f" % sum(float(c.get("time") or 0) for c in cases),
        })
        for case in cases:
            suite.append(case)
        path = surefire_dir / ("TEST-%s.xml" % fqn)
        ET.ElementTree(suite).write(str(path), encoding="UTF-8", xml_declaration=True)
        written.append(path)
    return written


def _counts(reports_dir: Path) -> tuple:
    """(tests, failures, errors, skipped) — 원본 Jupiter 리포트 기준 (없으면 None 첫 값)."""
    source = Path(reports_dir) / JUPITER_REPORT
    if not source.is_file():
        return None, 0, 0, 0
    root = _parse_xml(source)
    return tuple(int(root.get(k) or 0) for k in ("tests", "failures", "errors", "skipped"))


# ───────────────────────── 5. 진입점 ─────────────────────────
def _lib_entries(root: Path, cp) -> tuple:
    """ClasspathResult → (앱 산출물 경로 | None, runtime lib 경로 목록). entries[0] 은 앱 머리("app.jar"|"classes")."""
    app = root / cp.app_artifact if cp.app_artifact else None
    lib_base = root / cp.lib_dir if cp.lib_dir else None
    libs = []
    for name in tuple(cp.entries or ())[1:]:
        if lib_base is not None:
            libs.append(lib_base / str(name).split("/", 1)[-1])
    return app, libs


def _app_classpath(root: Path, module, adapter, opts) -> tuple:
    """정적 예측(resolve=False)으로 경로를 얻고, 디스크에 없으면 resolve=True 로 한 번 확정한다(--skip-package 등)."""
    cp = adapter.runtime_classpath(root, module, opts, False)
    app, libs = _lib_entries(root, cp)
    if (app is not None and not app.exists()) or any(not p.exists() for p in libs):
        cp = adapter.runtime_classpath(root, module, opts, True)
        app, libs = _lib_entries(root, cp)
    return app, libs


def _summary(counts: tuple) -> str:
    total, failures, errors, skipped = counts
    return "Tests run: %d, Failures: %d, Errors: %d, Skipped: %d" % (total or 0, failures, errors, skipped)


def _resolve_dir(root: Path, value) -> Optional[Path]:
    if not value:
        return None
    path = Path(value)
    return path if path.is_absolute() else root / path


def run(root: Path, module, adapter, test_classes: str, invocation: dict, sys_props: list, env: dict, opts, java_release: int,
        copier=None, timeout=None) -> int:
    """Ant·Eclipse test_step 의 call 본문. 0 = 통과, 1 = 테스트 실패·실행 0건, 2 = build_failed:/build_unsupported:.
    timeout(초, 실행기 --test-timeout) 초과 → TestTimeout 이 그대로 올라간다(executor_build.run_test 가 timed_out 으로 바꾼다)."""
    from common_lib.coverage_tools import redact_text
    root = Path(root)
    try:
        return _run(root, module, adapter, test_classes, sys_props, env, opts, java_release, copier, timeout)
    except (BuildFailed, BuildUnsupported) as exc:
        print("❌ %s" % redact_text(str(exc)))
        return 2


def _run(root, module, adapter, test_classes, sys_props, env, opts, java_release, copier, timeout=None) -> int:
    from common_lib.coverage_tools import redact_text
    from common_lib.java_level import level_reason
    from common_lib.toolchain import tool_jdk, tool_jdk_reason
    release = java_release or getattr(opts, "java_release", None)
    if release is None:
        raise BuildUnsupported(level_reason(None, getattr(module, "path", ".")))
    release = int(release)
    tool = tool_jdk(getattr(opts, "tool_java_home", None))
    reason = tool_jdk_reason(tool, release)
    if reason:
        raise BuildUnsupported(reason)
    lib_dir = ensure_test_lib(release, getattr(opts, "dialect", None) or "mysql", _resolve_dir(root, getattr(opts, "test_lib_dir", None)),
                              copier=copier)
    test_libs = sorted(lib_dir.glob("*.jar"))
    console = next((p for p in test_libs if p.name.startswith(CONSOLE_PREFIX)), None)
    if console is None:
        raise _unavailable()

    module_root = module.root(root)
    test_root = module_root / module.test_source_root
    available = discover_classes(test_root)
    selected = select_classes(test_classes, available)
    if not selected:
        print("❌ 선택된 테스트 클래스가 없습니다 (--test-classes %r, 테스트 루트 %s)" % (test_classes or "", test_root))
        print(_summary((0, 0, 0, 0)))
        return 1

    app, libs = _app_classpath(root, module, adapter, opts)
    out_dir = module_root / TEST_CLASSES_DIR
    compile_cp, run_cp = classpaths([p for p in test_libs if p != console], app, libs, out_dir)
    compile_tests(module_root, test_root, out_dir, [str(console)] + compile_cp, release, tool,
                  resources_root=module_root / module.test_resource_root)

    reports_dir = Path(adapter.test_reports_dir(root, module, getattr(opts, "run_id", None)))
    if reports_dir.exists():
        shutil.rmtree(str(reports_dir))
    reports_dir.mkdir(parents=True)
    props, include, exclude = split_tag_props(list(sys_props or []))
    argv = console_argv(console, tool, run_cp, selected, reports_dir, props, include_tags=include, exclude_tags=exclude)
    run_env = {**os.environ, **(env or {})}                    # 비밀값(BBTG_DB_PASSWORD 등)은 env 로만 — argv 에 없다
    _trace("console", argv, run_env)
    rc, output = _run_console(argv, module_root, run_env, timeout=timeout)
    print(redact_text(_tail(output, OUTPUT_TAIL)))
    normalize_reports(reports_dir, module_root / SUREFIRE_DIR)
    counts = _counts(reports_dir)
    print(_summary(counts))
    total, failures, errors, _skipped = counts
    if not total:
        print("❌ 실행 건수 0 — 공허한 green 방지 (Console Launcher rc=%d)" % rc)
        return 1
    if failures or errors or rc != 0:
        return 1
    return 0
