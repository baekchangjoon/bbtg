#!/usr/bin/env python3
"""bbtg Java agent 빌드 (spec §4.5) — `run-scheduled-job --build-agent` 가 부른다.

소스 `agent/src/`(Java 8 문법·API)를 JDK 17+ javac 의 `--release 8` 로 boot → main → impl 순서로 따로 컴파일하고, Python zipfile 로 jar 3개를
만든다(4d spec §8.1 — agent 는 SUT JVM 에 붙으므로 Java 8 SUT 에서도 적재돼야 한다; class major 52). javac 공통 플래그는
`java_level.javac_common_flags(tool_major, 8)`을 거친다(R-F3·R-F13).
출력 `<out_dir>/{bbtg-agent.jar, bbtg-agent-boot.jar, bbtg-agent-impl.jar, lib/byte-buddy-<v>.jar, build.json}`.
- 교체: 출력 디렉터리는 그대로 두고 각 파일을 같은 디렉터리의 임시 파일로 쓴 뒤 파일 단위 os.replace. build.json 을 마지막에 바꾼다
  (다이제스트가 맞으면 나머지 파일이 완성됐다는 표시).
- 동시성: `<out_dir>/.build.lock` 에 fcntl.flock(배타)을 잡고 빌드하며, 잠금을 얻은 뒤 다이제스트를 다시 확인한다.
- 다이제스트: agent 소스 + ByteBuddy jar 내용 + 빌드 형식(sha256). 같으면 다시 빌드하지 않는다(built=False).
"""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.run_resources import find_javac, javac_major  # noqa: E402,F401 — find_javac 는 cli 가 재노출해 쓴다
from common_lib.java_level import javac_common_flags  # noqa: E402

AGENT_BYTE_BUDDY = "1.14.19"
AGENT_SRC = Path(__file__).resolve().parent / "agent" / "src"
MIN_JAVAC = 17                                # 도구 javac 하한(빌드 도구 JDK) — 산출 바이트코드 수준은 AGENT_RELEASE
AGENT_RELEASE = 8                             # 4d: agent 바이트코드 수준(--release 8, class major 52)
BUILD_FORMAT = "bbtg-agent-build/2"           # jar 레이아웃·매니페스트·컴파일 수준을 바꾸면 올린다(다이제스트에 들어간다; /2 = --release 8)
BB_JAR_NAME = "byte-buddy-%s.jar" % AGENT_BYTE_BUDDY
OUTPUT_FILES = ("bbtg-agent.jar", "bbtg-agent-boot.jar", "bbtg-agent-impl.jar", "lib/" + BB_JAR_NAME, "build.json")
_ZIP_TIME = (1980, 1, 1, 0, 0, 0)             # 결정적 jar (같은 입력 → 같은 바이트)


class AgentBuildError(Exception):
    """ByteBuddy jar 없음·javac 17 미만·컴파일 실패 — CLI 는 exit 3."""


def _m2_byte_buddy(m2: Path) -> Path:
    return m2 / "repository" / "net" / "bytebuddy" / "byte-buddy" / AGENT_BYTE_BUDDY / BB_JAR_NAME


def find_byte_buddy(m2: Path = Path.home() / ".m2", download_dir: Optional[Path] = None) -> Path:
    """~/.m2 의 ByteBuddy jar. 없으면 `mvn -q dependency:copy` 로 받는다. 둘 다 실패하면 AgentBuildError."""
    jar = _m2_byte_buddy(m2)
    if jar.is_file():
        return jar
    mvn = shutil.which("mvn")
    if not mvn:
        raise AgentBuildError("ByteBuddy %s jar 없음(%s) — mvn 도 없어 받을 수 없습니다" % (AGENT_BYTE_BUDDY, jar))
    out = Path(download_dir or tempfile.mkdtemp(prefix="bbtg-bb-"))
    try:
        p = subprocess.run([mvn, "-q", "dependency:copy", "-Dartifact=net.bytebuddy:byte-buddy:%s" % AGENT_BYTE_BUDDY,
                            "-DoutputDirectory=%s" % out], capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AgentBuildError("ByteBuddy %s 다운로드 실패: %s" % (AGENT_BYTE_BUDDY, exc))
    got = out / BB_JAR_NAME
    if p.returncode != 0 or not got.is_file():
        tail = "\n".join(((p.stdout or "") + (p.stderr or "")).strip().splitlines()[-5:])
        raise AgentBuildError("ByteBuddy %s jar 없음 — mvn dependency:copy 실패 (네트워크 필요): %s" % (AGENT_BYTE_BUDDY, tail))
    return got


def _source_files() -> list:
    return sorted(p for p in AGENT_SRC.rglob("*.java") if p.is_file())


def _digest(bb_jar: Path) -> str:
    h = hashlib.sha256()
    h.update(BUILD_FORMAT.encode() + b"\0" + AGENT_BYTE_BUDDY.encode() + b"\0")
    for src in _source_files():
        h.update(src.relative_to(AGENT_SRC).as_posix().encode() + b"\0")
        h.update(src.read_bytes() + b"\0")
    h.update(Path(bb_jar).read_bytes())
    return h.hexdigest()


def source_digest(m2: Path = Path.home() / ".m2", bb_jar: Optional[Path] = None) -> str:
    """agent 소스 + ByteBuddy jar 내용 sha256. bb_jar 를 안 주면 ~/.m2 에서 찾고, 없으면 AgentBuildError."""
    if bb_jar is None:
        bb_jar = _m2_byte_buddy(m2)
        if not bb_jar.is_file():
            raise AgentBuildError("ByteBuddy %s jar 없음(%s)" % (AGENT_BYTE_BUDDY, bb_jar))
    return _digest(Path(bb_jar))


def _read_build_json(out_dir: Path) -> dict:
    try:
        data = json.loads((out_dir / "build.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def check_built(out_dir: Path) -> Optional[str]:
    """빌드 산출물이 현재 소스와 맞는지. 문제 문구(→ "run --build-agent") 또는 None (Task 13 사전 검사가 쓴다)."""
    out_dir = Path(out_dir)
    data = _read_build_json(out_dir)
    if not data.get("digest"):
        return "%s 없음 — 먼저 run-scheduled-job --build-agent 를 실행하세요" % (out_dir / "build.json")
    missing = [f for f in OUTPUT_FILES if not (out_dir / f).is_file()]
    if missing:
        return "%s 에 %s 없음 — run-scheduled-job --build-agent 로 다시 빌드하세요" % (out_dir, ", ".join(missing))
    try:
        current = _digest(out_dir / "lib" / BB_JAR_NAME)
    except OSError as exc:
        return "agent 다이제스트 계산 실패(%s) — run-scheduled-job --build-agent 로 다시 빌드하세요" % exc
    if data.get("digest") != current:
        return "bbtg-agent 가 현재 agent 소스와 다릅니다(다이제스트 불일치) — run-scheduled-job --build-agent 를 다시 실행하세요"
    return None


def _javac(javac: str, out: Path, sources: list, classpath: str = "", tool_major: Optional[int] = None) -> None:
    """`[javac, --release 8, -encoding UTF-8] + javac_common_flags(major, 8) + [-implicit:none, -sourcepath <빈 디렉터리>, -cp …, -d out]`.
    tool_major 를 안 주면 `javac -version` 으로 잰다(build_agent 는 이미 잰 값을 넘긴다)."""
    empty = out.parent / "empty-sourcepath"
    empty.mkdir(exist_ok=True)
    major = javac_major(javac) if tool_major is None else tool_major
    cmd = [javac, "--release", str(AGENT_RELEASE), "-encoding", "UTF-8"] + javac_common_flags(major, AGENT_RELEASE) \
        + ["-implicit:none", "-sourcepath", str(empty), "-cp", classpath or str(empty), "-d", str(out)] + [str(s) for s in sources]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AgentBuildError("javac 실행 실패: %s" % exc)
    if p.returncode != 0:
        tail = "\n".join(((p.stdout or "") + (p.stderr or "")).strip().splitlines()[-20:])
        raise AgentBuildError("agent 컴파일 실패:\n%s" % tail)


def _write_jar(target: Path, classes_dir: Path, manifest: str) -> None:
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
        info = zipfile.ZipInfo("META-INF/MANIFEST.MF", _ZIP_TIME)
        info.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(info, manifest)
        for f in sorted(p for p in classes_dir.rglob("*") if p.is_file()):
            info = zipfile.ZipInfo(f.relative_to(classes_dir).as_posix(), _ZIP_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, f.read_bytes())


def _replace_into(out_dir: Path, rel: str, producer) -> None:
    """같은 디렉터리의 임시 파일에 쓴 뒤 파일 단위 os.replace (디렉터리 os.replace 는 비어 있지 않은 대상에서 실패한다)."""
    final = out_dir / rel
    final.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="." + final.name + ".", suffix=".tmp", dir=str(final.parent))
    os.close(fd)
    try:
        producer(Path(tmp))
        os.replace(tmp, final)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _manifest(attrs: dict) -> str:
    return "".join("%s: %s\r\n" % kv for kv in [("Manifest-Version", "1.0")] + list(attrs.items())) + "\r\n"


def build_agent(out_dir: Path, javac: str, m2: Path = Path.home() / ".m2") -> dict:
    """agent jar 빌드. 반환 {built, digest, files}. 다이제스트가 같으면 built=False. 실패는 AgentBuildError."""
    out_dir = Path(out_dir)
    major = javac_major(javac) if javac else 0
    if major < MIN_JAVAC:
        raise AgentBuildError("javac %d+ 필요 (현재 %s) — JAVA_HOME 을 JDK 17+ 로 지정하거나 --javac 로 경로를 주세요"
                              % (MIN_JAVAC, ("javac %d" % major) if major else "javac 없음"))
    out_dir.mkdir(parents=True, exist_ok=True)
    with open(out_dir / ".build.lock", "a+") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return _build_locked(out_dir, javac, m2, major)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _build_locked(out_dir: Path, javac: str, m2: Path, major: int) -> dict:
    work = Path(tempfile.mkdtemp(prefix="bbtg-agent-build-"))
    try:
        bb_jar = find_byte_buddy(m2, download_dir=work / "m2")
        digest = _digest(bb_jar)
        files = list(OUTPUT_FILES)
        if _read_build_json(out_dir).get("digest") == digest and all((out_dir / f).is_file() for f in OUTPUT_FILES):
            return {"built": False, "digest": digest, "files": files}
        boot, main, impl = work / "boot", work / "main", work / "impl"
        for d in (boot, main, impl):
            d.mkdir()
        pkg = AGENT_SRC / "io" / "bbtg" / "agent"
        _javac(javac, boot, sorted((pkg / "boot").glob("*.java")), tool_major=major)
        _javac(javac, main, sorted(pkg.glob("*.java")), tool_major=major)
        _javac(javac, impl, sorted((pkg / "impl").glob("*.java")), classpath=os.pathsep.join([str(boot), str(bb_jar)]), tool_major=major)
        _replace_into(out_dir, "lib/" + BB_JAR_NAME, lambda t: shutil.copyfile(bb_jar, t))
        _replace_into(out_dir, "bbtg-agent-boot.jar", lambda t: _write_jar(t, boot, _manifest({})))
        _replace_into(out_dir, "bbtg-agent-impl.jar", lambda t: _write_jar(t, impl, _manifest({})))
        _replace_into(out_dir, "bbtg-agent.jar", lambda t: _write_jar(t, main, _manifest({
            "Premain-Class": "io.bbtg.agent.Premain",
            "Can-Retransform-Classes": "true",
            "Can-Redefine-Classes": "true",
            "Bbtg-Impl-Class-Path": "bbtg-agent-impl.jar lib/%s" % BB_JAR_NAME})))
        payload = json.dumps({"digest": digest, "byte_buddy": AGENT_BYTE_BUDDY}, indent=2) + "\n"
        _replace_into(out_dir, "build.json", lambda t: t.write_text(payload, encoding="utf-8"))   # 마지막
        return {"built": True, "digest": digest, "files": files}
    finally:
        shutil.rmtree(work, ignore_errors=True)
