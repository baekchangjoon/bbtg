# -*- coding: utf-8 -*-
"""4d variants fixture 프로필(`tests/variants/<name>/variant.json`, Ruling R-5)의 공용 로더·스크래치 조립기.

variants E2E 하네스(`tests/e2e/variants/run_e2e.py`), batch·scheduled 하네스의 `--fixture`, forms 하네스의 `--fixture-map`,
`tests/run_tests.py` 의 `variants/<name>` 케이스가 같은 규칙을 쓰도록 한 곳에 둔다. 제품 코드(skills/)는 이 모듈을 import 하지 않는다.

- `load_variant(dir)`: variant.json → `Variant`. 최상위 키는 R-5 키 집합의 부분집합이어야 한다(P-16). multimodule 계열의
  최상위 `runtime`·`adapter` 는 null 일 수 있다(모듈별 값은 `expect.module_runtimes`·`expect.module_adapters`).
- `materialize(variant, dest, frozen=True)`: base 복사 → drop 삭제 → fixture 파일 덮기 → (frozen) 고정 산출물 덮기(R-4).
  원본 fixture 는 읽기만 한다(REQ-535).
- `fill_lib(ws, variant)`: `lib.txt`(g:a:v) → 스크래치 `ws/lib/<artifactId>-<version>.jar`. `~/.m2` 에 있으면 그 파일을 복사하고,
  없으면 `mvn -q dependency:copy` 로 받는다(하네스 전용 — 제품 코드의 빌드 lint 대상 밖).
- `jdk_env(variant)`: `jdk.build`·`jdk.tool` → `BBTG_BUILD_JAVA_HOME`·`BBTG_TOOL_JAVA_HOME`·`JAVA_HOME`·`PATH`. javac 없는 홈은 내보내지 않는다
  (경고 후 호스트 JAVA_HOME — 정적 케이스·CI). Docker E2E 하네스는 `strict=True` 로 대신 실패한다.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

TESTS = Path(__file__).resolve().parent
REPO = TESTS.parent
VARIANTS = TESTS / "variants"

# R-5 스키마 최상위 키 (Task 1 정의). variant.json 의 최상위 키는 이 집합의 부분집합이어야 한다 (P-16).
R5_KEYS = frozenset({"name", "base", "drop", "build", "java_release", "runtime_image", "runtime", "adapter", "forms", "base_package",
                     "test_source_root", "frozen", "lib", "jdk", "docker_images", "expect"})
BUILDS = ("maven", "gradle", "ant", "eclipse")

# 호스트 JDK 표 (Global Constraints, 2026-11-14 실측 — J8 은 corretto, temurin-8 은 x86_64 라 쓰지 않는다). 환경변수로 덮을 수 있다.
# 기본값 루트는 `BBTG_JVM_DIR`(없으면 ~/Library/Java/JavaVirtualMachines). 이 루트가 없는 호스트(ubuntu CI 등)에서는
# `jdk_env`·`java_env_for` 가 javac 없는 홈을 내보내지 않고 호스트 JAVA_HOME/PATH 로 떨어진다 (final-fix C-1).
JVM_DIR = Path(os.environ.get("BBTG_JVM_DIR") or (Path.home() / "Library" / "Java" / "JavaVirtualMachines"))
JDK_HOMES = {
    "J8": os.environ.get("BBTG_JDK8_HOME") or str(JVM_DIR / "corretto-1.8.0_382" / "Contents" / "Home"),
    "J11": os.environ.get("BBTG_JDK11_HOME") or str(JVM_DIR / "corretto-11.0.20" / "Contents" / "Home"),
    "J17": os.environ.get("BBTG_E2E_JAVA_HOME") or str(JVM_DIR / "corretto-17.0.18" / "Contents" / "Home"),
    "J21": os.environ.get("BBTG_JDK21_HOME") or str(JVM_DIR / "jdk-21.0.11+10" / "Contents" / "Home"),
}
_WARNED = set()
COPY_IGNORE = shutil.ignore_patterns("target", "build", ".bbtg", "bin", ".gradle", "variant.json")   # base 가 다른 variant 일 때 그 variant.json 은 가져오지 않는다


@dataclass
class Variant:
    """variant.json 한 개. 경로 필드는 저장소 루트 기준 절대 경로다."""
    name: str
    dir: Path
    base: Optional[Path] = None
    drop: list = field(default_factory=list)
    build: str = "maven"
    java_release: Optional[int] = 17
    runtime_image: Optional[str] = "eclipse-temurin:17-jre"
    runtime: Optional[str] = None
    adapter: Optional[str] = None
    forms: list = field(default_factory=list)
    base_package: str = ""
    test_source_root: str = "src/test/java"
    frozen: Optional[Path] = None
    lib: Optional[str] = None
    jdk_build: str = "J17"
    jdk_tool: str = "J17"
    docker_images: list = field(default_factory=list)
    expect: dict = field(default_factory=dict)
    raw_keys: frozenset = frozenset()


def load_variant(path) -> Variant:
    """`tests/variants/<name>`(디렉터리) 또는 그 안의 variant.json → Variant. 스키마 위반은 ValueError."""
    p = Path(path)
    if not p.is_absolute():
        p = (REPO / p).resolve()
    vdir = p.parent if p.name == "variant.json" else p
    data = json.loads((vdir / "variant.json").read_text(encoding="utf-8"))
    extra = set(data) - R5_KEYS
    if extra:
        raise ValueError("%s: variant.json top-level keys outside R-5: %s" % (vdir.name, sorted(extra)))
    if data.get("build") not in BUILDS:
        raise ValueError("%s: build=%r (want one of %s)" % (vdir.name, data.get("build"), BUILDS))
    jdk = data.get("jdk") or {}
    return Variant(
        name=data.get("name") or vdir.name, dir=vdir,
        base=(REPO / data["base"]) if data.get("base") else None,
        drop=list(data.get("drop") or []), build=data["build"],
        java_release=data.get("java_release"), runtime_image=data.get("runtime_image"),
        runtime=data.get("runtime"), adapter=data.get("adapter"),                 # multimodule: null 허용 (모듈별 값은 expect)
        forms=list(data.get("forms") or []), base_package=data.get("base_package") or "",
        test_source_root=data.get("test_source_root") or "src/test/java",
        frozen=(REPO / data["frozen"]) if data.get("frozen") else None, lib=data.get("lib"),
        jdk_build=jdk.get("build") or "J17", jdk_tool=jdk.get("tool") or "J17",
        docker_images=list(data.get("docker_images") or []), expect=dict(data.get("expect") or {}),
        raw_keys=frozenset(data))


def all_variants() -> list:
    return [load_variant(d) for d in sorted(VARIANTS.iterdir()) if (d / "variant.json").is_file()]


def materialize(variant: Variant, dest: Path, frozen: bool = True) -> Path:
    """스크래치 `dest` 에 variant 를 조립한다: base 복사 → drop 삭제 → fixture 덮기 → (frozen) 고정 산출물 덮기.
    `dest` 가 있으면 지우고 새로 만든다. 원본은 읽기만 한다."""
    dest = Path(dest)
    if dest.exists():
        shutil.rmtree(dest)
    if variant.base is not None:
        if not variant.base.is_dir():
            raise RuntimeError("variant %s: base %s missing" % (variant.name, variant.base))
        shutil.copytree(variant.base, dest, ignore=COPY_IGNORE)
        for rel in variant.drop:
            f = dest / rel
            if f.is_dir():
                shutil.rmtree(f)
            elif f.exists():
                f.unlink()
    else:
        dest.mkdir(parents=True)
    shutil.copytree(variant.dir, dest, ignore=shutil.ignore_patterns("target", "build", ".bbtg", "bin", ".gradle", "variant.json"),
                    dirs_exist_ok=True)
    if frozen and variant.frozen is not None and variant.frozen.is_dir():
        shutil.copytree(variant.frozen, dest, dirs_exist_ok=True)
    return dest


def lib_coordinates(variant: Variant) -> list:
    if not variant.lib:
        return []
    lines = (variant.dir / variant.lib).read_text(encoding="utf-8").splitlines()
    return [ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith("#")]


def m2_path(coord: str) -> Path:
    g, a, v = coord.split(":")[:3]
    return Path.home() / ".m2" / "repository" / g.replace(".", "/") / a / v / ("%s-%s.jar" % (a, v))


def fill_lib(ws: Path, variant: Variant, env: Optional[dict] = None) -> list:
    """`lib.txt` 의 좌표를 `ws/lib/<a>-<v>.jar` 로 채운다(순서 = lib.txt 순서). 반환 = jar 경로 목록. 실패는 RuntimeError."""
    coords = lib_coordinates(variant)
    if not coords:
        return []
    lib = Path(ws) / "lib"
    lib.mkdir(parents=True, exist_ok=True)
    out = []
    for c in coords:
        g, a, v = c.split(":")[:3]
        target = lib / ("%s-%s.jar" % (a, v))
        src = m2_path(c)
        if not src.is_file():
            p = subprocess.run(["mvn", "-q", "dependency:copy", "-Dartifact=%s" % c, "-DoutputDirectory=%s" % lib],
                               capture_output=True, text=True, timeout=600, env={**os.environ, **(env or {})})
            if p.returncode != 0 or not target.is_file():
                raise RuntimeError("fill_lib %s: mvn dependency:copy rc=%s %s" % (c, p.returncode, (p.stdout + p.stderr)[-400:]))
        else:
            shutil.copy2(src, target)
        out.append(target)
    return out


def jdk_home(key: str) -> str:
    if key not in JDK_HOMES:
        raise ValueError("unknown JDK key %r (want %s)" % (key, sorted(JDK_HOMES)))
    return JDK_HOMES[key]


def jdk_usable(key: str) -> bool:
    """JDK_HOMES[key] 에 bin/javac 가 있는가."""
    return (Path(jdk_home(key)) / "bin" / "javac").exists()


def _warn_missing(key: str, role: str, strict: bool = False) -> None:
    if strict:
        raise RuntimeError("%s JDK %s home %s has no bin/javac (set BBTG_JDK8_HOME/BBTG_JDK11_HOME/BBTG_E2E_JAVA_HOME/BBTG_JDK21_HOME "
                           "or BBTG_JVM_DIR)" % (role, key, jdk_home(key)))
    if key not in _WARNED:
        _WARNED.add(key)
        import sys
        print("WARN variant_profile: %s JDK %s home %s has no bin/javac — not exported, falling back to host JAVA_HOME/PATH (%s)"
              % (role, key, jdk_home(key), "BBTG_JDK8_HOME/BBTG_JDK11_HOME/BBTG_E2E_JAVA_HOME/BBTG_JDK21_HOME or BBTG_JVM_DIR"),
              file=sys.stderr)


def jdk_env(variant: Variant, base: Optional[dict] = None, strict: bool = False) -> dict:
    """빌드 JDK(`jdk.build`) → JAVA_HOME·PATH·BBTG_BUILD_JAVA_HOME, 도구 JDK(`jdk.tool`) → BBTG_TOOL_JAVA_HOME (spec §6.4).
    javac 없는 홈(이 호스트에 그 JDK 가 없음)은 내보내지 않는다 — 호출자는 호스트 JAVA_HOME/PATH 를 쓴다 (경고 1줄, C-1).
    strict=True(Docker E2E 하네스)면 대신 RuntimeError — 특정 JDK 가 필요한 E2E 가 호스트 JDK 로 조용히 통과하지 않게 한다."""
    out = {}
    if jdk_usable(variant.jdk_build):
        b = jdk_home(variant.jdk_build)
        out.update({"JAVA_HOME": b, "PATH": b + "/bin:" + (base or os.environ).get("PATH", ""), "BBTG_BUILD_JAVA_HOME": b})
    else:
        _warn_missing(variant.jdk_build, "build", strict)
    if jdk_usable(variant.jdk_tool):
        out["BBTG_TOOL_JAVA_HOME"] = jdk_home(variant.jdk_tool)
    else:
        _warn_missing(variant.jdk_tool, "tool", strict)
    return out


def java_env_for(key: Optional[str], base: Optional[dict] = None, strict: bool = False) -> dict:
    """J8·J11·J17·J21 → {JAVA_HOME, PATH}. key None 또는 javac 없는 홈 → {} (호출자 기본값, 후자는 경고 1줄)."""
    if not key:
        return {}
    if not jdk_usable(key):
        _warn_missing(key, "java", strict)
        return {}
    h = jdk_home(key)
    return {"JAVA_HOME": h, "PATH": h + "/bin:" + (base or os.environ).get("PATH", "")}
