#!/usr/bin/env python3
"""server-coverage 와 run-batch-job 이 공유하는 JaCoCo·테스트 실행 유틸리티.

server-coverage/cli.py 에서 동작 변경 없이 이동했다 (REQ-038). 스킬 디렉터리는
하이픈 이름이라 import 할 수 없으므로 공용 코드는 여기에 둔다.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
from datetime import datetime
import urllib.error
import urllib.request
from pathlib import Path


def detect_build_system(project_dir: Path) -> str:
    """프로젝트 빌드 시스템 감지. 'gradle' | 'maven' 반환.

    감지 우선순위: wrapper 스크립트 > 빌드 파일

    NOTE: 이 함수는 **리포트 경로/클래스 디렉토리 결정용**이다. 어떤 태스크로 테스트를
    돌릴지는 `resolve_test_invocation()`이 정한다 (D4) — 빌드 시스템만 보고
    `gradle test`를 고르면 `excludeTags 'blackbox'`인 프로젝트에서 0건 선택 후 green이 된다.
    """
    if (project_dir / "gradlew").exists():
        return "gradle"
    if (project_dir / "build.gradle").exists() or (project_dir / "build.gradle.kts").exists():
        return "gradle"
    if (project_dir / "mvnw").exists():
        return "maven"
    if (project_dir / "pom.xml").exists():
        return "maven"
    return "maven"  # fallback


def available_build_systems(project_dir: Path) -> list:
    """이 프로젝트에서 실행 가능한 빌드 시스템 목록 (gradle/maven 양쪽 다 있을 수 있다)."""
    systems = []
    if (project_dir / "gradlew").exists() or (project_dir / "build.gradle").exists() \
            or (project_dir / "build.gradle.kts").exists():
        systems.append("gradle")
    if (project_dir / "mvnw").exists() or (project_dir / "pom.xml").exists():
        systems.append("maven")
    return systems


# ---------------------------------------------------------------------------
# D4: 테스트 태스크 결정 — "공허한 green" 방지
#
# scan-test-assets는 어느 태스크가 블랙박스 태스크인지(`conventions.blackbox`)와
# 각 테스트 클래스를 어떤 태스크가 선택/제외하는지(`selected_by`/`not_selected_by`)를
# 이미 추론해 둔다. 그 산출물을 신뢰하고, 없으면 사용자가 --test-task/--test-cmd로
# 지정할 수 있게 한다. 어느 쪽도 없으면 기본 태스크를 쓰되 반드시 경고한다.
# ---------------------------------------------------------------------------


DEFAULT_SCAN_PATH = ".bbtg/artifacts/test-assets/scan.json"


def load_test_assets_scan(project_dir: Path, scan_path: str = "") -> dict:
    """scan-test-assets 산출물(scan.json)을 읽는다. 없으면 {}."""
    p = Path(scan_path) if scan_path else project_dir / DEFAULT_SCAN_PATH
    if not p.is_absolute():
        p = project_dir / p
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def parse_task_id(task_id: str) -> tuple:
    """'gradle:blackboxTest' / 'maven:test@blackbox' / 'blackboxTest' → (system, name, profile)."""
    system = ""
    rest = (task_id or "").strip()
    if ":" in rest:
        system, rest = rest.split(":", 1)
        system = system.strip().lower()
    profile = ""
    if "@" in rest:
        rest, profile = rest.split("@", 1)
    return system, rest.strip(), profile.strip()


def _class_simple_name(name: str) -> str:
    return (name or "").strip().split(".")[-1].replace("*", "")


def check_task_selects_classes(scan: dict, task_id: str, test_classes: str) -> list:
    """scan.json의 selected_by/not_selected_by로 '이 태스크가 대상 테스트를 실제로 고르는지' 검증.

    Returns: 문제 문자열 목록 (빈 목록 = 문제 없음 / 판단 불가)
    """
    problems = []
    if not scan or not task_id or not test_classes:
        return problems
    by_name = {}
    for tc in scan.get("test_classes", []) or []:
        by_name[tc.get("name", "")] = tc
        by_name[tc.get("fqn", "")] = tc

    for raw in test_classes.split(","):
        simple = _class_simple_name(raw)
        tc = by_name.get(simple) or by_name.get(raw.strip())
        if not tc:
            continue
        if task_id in (tc.get("not_selected_by") or []):
            reason = (tc.get("selection_reasons") or {}).get(task_id, "제외됨")
            problems.append(
                f"{simple}: 태스크 '{task_id}'가 이 클래스를 선택하지 않습니다 ({reason}). "
                f"이대로 실행하면 0건 선택 후 green이 됩니다")
    return problems


def resolve_test_invocation(project_dir: Path, test_classes: str, scan: dict = None,
                            test_task: str = "", test_cmd: str = "") -> dict:
    """어떤 커맨드로 테스트를 돌릴지 결정한다 (D4).

    우선순위:
      1. --test-cmd (사용자가 통째로 지정)
      2. --test-task (사용자가 태스크/프로파일 지정, 'gradle:blackboxTest' 형식 지원)
      3. scan-test-assets의 conventions.blackbox.task_id (+ equivalent_tasks)
      4. 폴백: 빌드 시스템 기본 태스크 (경고 동반)

    Returns: {"mode","system","task","profile","task_id","source","warnings","errors"}
    """
    scan = scan or {}
    systems = available_build_systems(project_dir) or [detect_build_system(project_dir)]
    result = {
        "mode": "task", "system": "", "task": "", "profile": "",
        "task_id": "", "source": "", "raw_cmd": "",
        "warnings": [], "errors": [],
    }

    # 1. --test-cmd
    if test_cmd:
        result.update(mode="raw", raw_cmd=test_cmd, source="--test-cmd")
        return result

    # 2. --test-task
    if test_task:
        system, name, profile = parse_task_id(test_task)
        if not system:
            system = "gradle" if "gradle" in systems else systems[0]
        result.update(system=system, task=name, profile=profile,
                      task_id=f"{system}:{name}" + (f"@{profile}" if profile else ""),
                      source="--test-task")
        result["errors"].extend(
            check_task_selects_classes(scan, result["task_id"], test_classes))
        return result

    # 3. scan-test-assets의 blackbox 규약
    bb = (scan.get("conventions", {}) or {}).get("blackbox") or {}
    candidates = []
    if bb.get("task_id"):
        candidates.append(bb["task_id"])
    candidates.extend(bb.get("equivalent_tasks") or [])
    for cand in candidates:
        system, name, profile = parse_task_id(cand)
        if system and system not in systems:
            continue
        problems = check_task_selects_classes(scan, cand, test_classes)
        if problems:
            result["warnings"].extend(problems)
            continue
        result.update(system=system or systems[0], task=name, profile=profile,
                      task_id=cand, source="scan-test-assets (conventions.blackbox)")
        return result

    # 4. 폴백 — 기본 태스크. 다만 그 태스크가 대상을 제외한다면 하드 에러다.
    system = detect_build_system(project_dir)
    name = "test"
    task_id = f"{system}:test"
    result.update(system=system, task=name, profile="", task_id=task_id,
                  source="fallback (빌드 시스템 기본 태스크)")
    problems = check_task_selects_classes(scan, task_id, test_classes)
    result["errors"].extend(problems)
    if not scan:
        result["warnings"].append(
            "scan-test-assets 산출물(.bbtg/artifacts/test-assets/scan.json)이 없어 기본 "
            "'test' 태스크를 사용합니다. 프로젝트가 블랙박스 테스트를 별도 태스크/프로파일로 "
            "분리했다면(예: excludeTags 'blackbox') 0건 선택 후 green이 됩니다 — "
            "--test-task 또는 --test-cmd로 지정하세요.")
    elif not bb:
        result["warnings"].append(
            "scan.json에 blackbox 규약(conventions.blackbox)이 없어 기본 'test' 태스크를 "
            "사용합니다. 필요하면 --test-task로 지정하세요.")
    return result


def _jar_suffix(artifact: str) -> str:
    """아티팩트별 JAR 파일 접미사 반환"""
    return "-runtime.jar" if artifact == "org.jacoco.agent" else "-nodeps.jar"


def _find_jar_in_maven(m2_repo: Path, artifact: str, version: str = None) -> Path:
    """Maven 로컬 저장소(~/.m2/repository)에서 JaCoCo JAR 찾기"""
    jacoco_dir = m2_repo / "org" / "jacoco" / artifact
    if not jacoco_dir.exists():
        return None
    if version:
        versions = [jacoco_dir / version]
    else:
        versions = sorted(jacoco_dir.iterdir(), reverse=True)
    suffix = _jar_suffix(artifact)
    for v in versions:
        if not v.is_dir():
            continue
        jar = v / f"{artifact}-{v.name}{suffix}"
        if jar.exists():
            return jar
    return None


def _find_jar_in_gradle(gradle_cache: Path, artifact: str, version: str = None) -> Path:
    """Gradle 캐시(~/.gradle/caches/modules-2/files-2.1)에서 JaCoCo JAR 찾기

    Gradle 캐시 구조: modules-2/files-2.1/org.jacoco/{artifact}/{version}/{hash}/{jar}
    """
    jacoco_dir = gradle_cache / "org.jacoco" / artifact
    if not jacoco_dir.exists():
        return None
    suffix = _jar_suffix(artifact)
    if version:
        versions = [jacoco_dir / version]
    else:
        versions = sorted(jacoco_dir.iterdir(), reverse=True)
    for v in versions:
        if not v.is_dir():
            continue
        # Gradle은 hash 디렉토리 하위에 JAR을 저장
        for hash_dir in v.iterdir():
            if not hash_dir.is_dir():
                continue
            jar = hash_dir / f"{artifact}-{v.name}{suffix}"
            if jar.exists():
                return jar
    return None


def find_jacoco_jar(artifact: str, version: str = None) -> Path:
    """Maven/Gradle 캐시에서 JaCoCo JAR 찾기 (빌드 시스템 무관)

    탐색 순서: Maven 로컬 저장소 → Gradle 캐시
    version이 지정되면 해당 버전만 탐색합니다.
    """
    # 1) Maven 로컬 저장소
    m2_repo = Path.home() / ".m2" / "repository"
    jar = _find_jar_in_maven(m2_repo, artifact, version)
    if jar:
        return jar

    # 2) Gradle 캐시
    gradle_cache = Path.home() / ".gradle" / "caches" / "modules-2" / "files-2.1"
    jar = _find_jar_in_gradle(gradle_cache, artifact, version)
    if jar:
        return jar

    return None


def _has_jar_maven(m2_repo: Path, artifact: str, version: str) -> bool:
    """Maven 저장소에 해당 버전의 JAR이 존재하는지 확인"""
    v_dir = m2_repo / "org" / "jacoco" / artifact / version
    suffix = _jar_suffix(artifact)
    return (v_dir / f"{artifact}-{version}{suffix}").exists()


def _has_jar_gradle(gradle_cache: Path, artifact: str, version: str) -> bool:
    """Gradle 캐시에 해당 버전의 JAR이 존재하는지 확인"""
    v_dir = gradle_cache / "org.jacoco" / artifact / version
    if not v_dir.exists():
        return False
    suffix = _jar_suffix(artifact)
    for hash_dir in v_dir.iterdir():
        if hash_dir.is_dir() and (hash_dir / f"{artifact}-{version}{suffix}").exists():
            return True
    return False


def find_jacoco_common_version() -> str:
    """agent와 cli JAR이 모두 실제 존재하는 가장 높은 공통 버전을 찾습니다.

    Maven 로컬 저장소와 Gradle 캐시를 모두 탐색합니다.
    """
    agent_versions = set()
    cli_versions = set()

    # Maven 로컬 저장소
    m2_repo = Path.home() / ".m2" / "repository"
    m2_agent_dir = m2_repo / "org" / "jacoco" / "org.jacoco.agent"
    m2_cli_dir = m2_repo / "org" / "jacoco" / "org.jacoco.cli"
    if m2_agent_dir.exists():
        agent_versions |= {
            v.name for v in m2_agent_dir.iterdir()
            if v.is_dir() and _has_jar_maven(m2_repo, "org.jacoco.agent", v.name)
        }
    if m2_cli_dir.exists():
        cli_versions |= {
            v.name for v in m2_cli_dir.iterdir()
            if v.is_dir() and _has_jar_maven(m2_repo, "org.jacoco.cli", v.name)
        }

    # Gradle 캐시
    gradle_cache = Path.home() / ".gradle" / "caches" / "modules-2" / "files-2.1"
    gradle_agent_dir = gradle_cache / "org.jacoco" / "org.jacoco.agent"
    gradle_cli_dir = gradle_cache / "org.jacoco" / "org.jacoco.cli"
    if gradle_agent_dir.exists():
        agent_versions |= {
            v.name for v in gradle_agent_dir.iterdir()
            if v.is_dir() and _has_jar_gradle(gradle_cache, "org.jacoco.agent", v.name)
        }
    if gradle_cli_dir.exists():
        cli_versions |= {
            v.name for v in gradle_cli_dir.iterdir()
            if v.is_dir() and _has_jar_gradle(gradle_cache, "org.jacoco.cli", v.name)
        }

    common = agent_versions & cli_versions
    if not common:
        return None

    def version_key(v):
        try:
            return tuple(int(x) for x in v.split("."))
        except ValueError:
            return (0,)

    return max(common, key=version_key)



JACOCO_JAVA21_MIN = "0.8.11"      # JaCoCo 가 Java 21 class 파일(major 65)을 계측하는 첫 버전 (4d R-14, REQ-600a)


def _version_tuple(text) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(text or ""))[:3])


def jacoco_precheck(java_release) -> "str | None":
    """JaCoCo(agent·cli 공통 최고 버전) < 0.8.11 이고 대상 java_release ≥ 21 이면 안내 문구(실행기가 ❌ + EXIT_PRECHECK), 아니면 None.
    build_unsupported: 사유가 아니다 — 판정을 막지 않고 실행만 막는다. 버전을 모르면 None(JAR 부재는 기존 find_jacoco_jar 검사가 잡는다)."""
    if not java_release or int(java_release) < 21:
        return None
    version = find_jacoco_common_version()
    if not version or not _version_tuple(version):
        return None
    if _version_tuple(version) < _version_tuple(JACOCO_JAVA21_MIN):
        return ("JaCoCo %s 는 Java %d class 파일을 계측하지 못합니다 — %s 이상의 org.jacoco.agent·org.jacoco.cli 를 ~/.m2 에 받으세요"
                " (예: mvn dependency:get -Dartifact=org.jacoco:org.jacoco.cli:0.8.12:jar:nodeps) 또는 --no-coverage" % (version, int(java_release), JACOCO_JAVA21_MIN))
    return None

def _strip_jacoco_agent(opts: str) -> str:
    """기존 JVM 옵션 문자열에서 jacoco -javaagent 항목만 제거 (중복 로드 방지).

    경로 케이싱이 제각각일 수 있으므로(JaCoCo/JACOCO/jacoco) 대소문자를 무시한다 —
    가드는 lower()로 판단하는데 제거만 대소문자를 구분하면 중복 -javaagent가 남는다.
    """
    if not opts:
        return ""
    cleaned = re.sub(r'-javaagent:\S*jacoco\S*', '', opts, flags=re.IGNORECASE)
    return re.sub(r'\s+', ' ', cleaned).strip()


def merge_java_tool_options(env: dict, jacoco_jvm_arg: str) -> str:
    """호스트/compose의 기존 JAVA_TOOL_OPTIONS를 **보존한 채** JaCoCo agent를 덧붙인다.

    S2: 이 값을 통째로 덮어쓰면 compose가 심어둔 OTEL javaagent 등이 소실되어
    baggage 전파가 끊기고(→ WireMock 404) 원인 파악이 어려운 실패가 난다.
    기존 jacoco agent 지정이 이미 있으면 그것만 제거해 중복 -javaagent를 막는다.
    """
    existing = _strip_jacoco_agent(env.get("JAVA_TOOL_OPTIONS", ""))
    if not jacoco_jvm_arg:
        return existing
    if existing:
        return f"{existing} {jacoco_jvm_arg}"
    return jacoco_jvm_arg


def _gradle_version(project_dir: Path) -> str:
    """gradle-wrapper.properties에서 Gradle 버전을 읽는다 (없으면 "")."""
    props = project_dir / "gradle" / "wrapper" / "gradle-wrapper.properties"
    if props.exists():
        try:
            m = re.search(r'gradle-([0-9]+(?:\.[0-9]+)*)-(?:bin|all)\.zip',
                          props.read_text(encoding="utf-8", errors="ignore"))
            if m:
                return m.group(1)
        except OSError:
            pass
    wrapper = "./gradlew" if (project_dir / "gradlew").exists() else "gradle"
    try:
        result = subprocess.run([wrapper, "--version"], cwd=str(project_dir),
                                capture_output=True, text=True, timeout=120)
        m = re.search(r'Gradle\s+([0-9]+(?:\.[0-9]+)*)', result.stdout)
        if m:
            return m.group(1)
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def gradle_rerun_flag(project_dir: Path) -> str:
    """Gradle 버전에 맞는 '테스트 강제 재실행' 플래그를 반환.

    S3: `--rerun`은 Gradle 7.6~8.x의 태스크 옵션이다. Gradle 9.x에서는 제거되어
    `Unknown command-line option '--rerun'`으로 실패하고, 7.6 미만에도 없다.
    두 경우 모두 태스크 전체를 다시 돌리는 `--rerun-tasks`로 대체한다.
    """
    version = _gradle_version(project_dir)
    if not version:
        # 버전을 알 수 없으면 모든 버전에서 유효한 --rerun-tasks 사용 (보수적 선택)
        return "--rerun-tasks"
    try:
        parts = [int(x) for x in version.split(".")[:2]]
    except ValueError:
        return "--rerun-tasks"
    major = parts[0]
    minor = parts[1] if len(parts) > 1 else 0
    if major == 7 and minor >= 6:
        return "--rerun"
    if major == 8:
        return "--rerun"
    return "--rerun-tasks"


def check_compose_java_tool_options(compose_path: Path) -> list:
    """compose 파일이 JAVA_TOOL_OPTIONS를 직접 선언했는지 점검한다 (C9).

    docker compose에서 서비스의 `environment:`에 **값까지 적힌** 항목은 호스트 프로세스 환경보다
    우선한다. 즉 이 스킬이 주입하는 JAVA_TOOL_OPTIONS(=JaCoCo agent append 결과)는 무시된다.
    반대로 `JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}` 형태로 보간하면 주입값이 반영된다.

    Returns: 경고 문자열 목록 (빈 목록 = 문제 없음)
    """
    warnings = []
    try:
        text = Path(compose_path).read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return warnings

    for m in re.finditer(r'^\s*(?:-\s*)?JAVA_TOOL_OPTIONS\s*[:=](.*)$', text, re.MULTILINE):
        value = m.group(1).strip()
        if "${JAVA_TOOL_OPTIONS" in value:
            continue  # 호스트 값을 보간하므로 append 계약이 유지된다
        if not value or value in (">-", "|", ">", "|-"):
            # 블록 스칼라 — 다음 줄들이 실제 값
            value = "(block scalar)"
        warnings.append(
            "compose 파일이 JAVA_TOOL_OPTIONS를 직접 선언하고 있습니다 "
            f"({value[:60]}). compose의 environment 값이 이 스킬이 주입하는 값보다 우선하므로, "
            "호스트의 기존 JAVA_TOOL_OPTIONS 보존/JaCoCo append가 적용되지 않습니다. "
            "compose 값을 'JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}' 형태로 바꾸거나, "
            "compose 안에서 JaCoCo agent와 기존 agent를 모두 명시하세요.")
    return warnings


def _compose_env(svc: dict) -> dict:
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict(e.split("=", 1) if "=" in e else (e, None) for e in env)
    return env


def _volume_targets(svc: dict) -> list:
    """compose 정규화 모델의 volumes 대상 경로 목록 (long 문법 dict 와 short 문법 `src:dst[:mode]` 모두)."""
    out = []
    for v in svc.get("volumes") or []:
        if isinstance(v, dict):
            out.append(v.get("target"))
        elif isinstance(v, str):
            parts = v.split(":")
            out.append(parts[1] if len(parts) >= 2 else parts[0])
    return out


def precheck_compose(compose_path: Path, docker_cmd=("docker",), service="batch", require_profiles=("batch",),
                     require_bbtg_volume=False, require_tz=False, launcher_classes=()) -> list:
    """`docker compose -f <file> config --no-interpolate --format json` 결과로 서비스를 검사한다 (spec §4.2 동작 1, 2차 §4.5).

    정규식이 아니라 compose 가 정규화한 모델을 보므로 들여쓰기·flow/block 리스트·map/list 형 environment 와 무관하다.
    --no-interpolate 로 `${JAVA_TOOL_OPTIONS:-}` 치환식을 원문 그대로 받는다. 기본값은 1차(run-batch-job) 동작과 동일하다.
    2차(run-scheduled-job): service="scheduled"/"scheduled-inject", require_tz(TZ == UTC),
    require_bbtg_volume(/bbtg 대상 볼륨), launcher_classes(entrypoint 에 Boot 로더 클래스 + loader.path 3경로).
    """
    cmd = list(docker_cmd) + ["compose", "-f", str(compose_path), "config", "--no-interpolate", "--format", "json"]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return ["docker compose config 를 실행할 수 없습니다 (%s) — Docker 와 compose v2 가 필요합니다" % exc]
    if p.returncode != 0:
        return ["docker compose config 실패 (rc=%d): %s" % (p.returncode, (p.stderr or p.stdout).strip()[-800:])]
    try:
        cfg = json.loads(p.stdout)
    except ValueError:
        return ["docker compose config 출력을 JSON 으로 읽을 수 없습니다 (compose v2 의 --format json 필요)"]
    svc = (cfg.get("services") or {}).get(service)
    if svc is None:
        return ["compose 에 %s 서비스가 없습니다: %s" % (service, compose_path)]
    errs = []
    profiles = svc.get("profiles") or []
    missing = [pr for pr in require_profiles if pr not in profiles]
    if missing:
        errs.append("%s 서비스에 profiles: [%s] 가 없습니다 — up 시 기동되어 버립니다" % (service, ", ".join(missing)))
    env = _compose_env(svc)
    jt = env.get("JAVA_TOOL_OPTIONS")
    if not (isinstance(jt, str) and jt.strip().startswith("${JAVA_TOOL_OPTIONS")):
        launcher = "BatchLauncher" if service == "batch" else "ScheduledLauncher/InvokeLauncher"
        errs.append("%s 서비스 JAVA_TOOL_OPTIONS 는 ${JAVA_TOOL_OPTIONS:-} 치환이어야 합니다 (%s 가 -e 로 주입)" % (service, launcher))
    if require_tz and env.get("TZ") != "UTC":
        errs.append("%s 서비스 environment TZ 는 UTC 여야 합니다 (현재 %r) — 시계 기준 단일화 (spec §2.3)" % (service, env.get("TZ")))
    if require_bbtg_volume and "/bbtg" not in _volume_targets(svc):
        errs.append("%s 서비스에 /bbtg 대상 볼륨(./bbtg-override:/bbtg:ro)이 없습니다 — override.jar 를 읽을 수 없습니다" % service)
    if launcher_classes:
        ep = svc.get("entrypoint") or []
        ep_text = " ".join(ep) if isinstance(ep, list) else str(ep)
        if not any(lc in ep_text for lc in launcher_classes) or "loader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib" not in ep_text:
            errs.append("%s 서비스 entrypoint 에 Boot 로더 클래스(PropertiesLauncher 등)와 -Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib 가 필요합니다 (현재 %r)"
                        % (service, ep_text))
    return errs


def _compose_cmd(compose_file: str, project_name: str = "") -> list:
    """docker compose 기본 커맨드 구성 (-p 프로젝트 이름 지원)."""
    cmd = ["docker", "compose"]
    if project_name:
        cmd += ["-p", project_name]
    cmd += ["-f", compose_file]
    return cmd


def _compose_dir(compose_file: str, project_dir: Path) -> Path:
    """docker-compose.yml 위치 기준 디렉토리 (volume 경로 기준)."""
    compose_dir = Path(compose_file).parent
    if not compose_dir.is_absolute():
        compose_dir = project_dir / compose_dir
    return compose_dir


ENV_APP_DB_PASSWORD = "BBTG_DB_PASSWORD"   # 앱(테스트 DB) 비밀번호 — 배치 계열 실행기는 -Dtest.db.password 대신 이 env 로만 (4c Ruling T12-e)


def build_sys_props(server_url: str, db_url: str, db_user: str, db_password: str,
                    wiremock_url: str = "", broker_props: dict = None, password_env: bool = False) -> list:
    """테스트 JVM에 넘길 -D 시스템 프로퍼티 목록.

    D7: 브로커(Kafka/RabbitMQ 등) 접속 정보도 여기서 전달한다. 이벤트 발행 검증 규칙은
    "실제 브로커 + 컨슈머로 페이로드 단언"을 요구하는데, 지금까지 app/DB/WireMock만
    넘겨서 테스트가 브로커 주소를 알 방법이 없었다.
    """
    props = [f"-Dtest.server.url={server_url}"]
    if db_url:
        props.append(f"-Dtest.db.url={db_url}")
    if db_user:
        props.append(f"-Dtest.db.user={db_user}")
    if db_password and not password_env:          # password_env: 호출자가 env ENV_APP_DB_PASSWORD 로 넘긴다(T12-e). HTTP 파이프라인(run_tests)은 -D 그대로
        props.append(f"-Dtest.db.password={db_password}")
    if wiremock_url:
        props.append(f"-Dtest.wiremock.url={wiremock_url}")
    for key, value in (broker_props or {}).items():
        if value:
            props.append(f"-D{key}={value}")
    return props


_SECRET_WORDS = r"password|passwd|pwd|secret|token|credential"                    # 키 이름 패턴 — role/값 마스킹(register_secrets)과 합쳐 쓴다 (spec §18 정오표: role + 값 + 키 패턴)
_SECRET_QUERY = re.compile(r"((?:[?&;]|(?<![\w.\-]))(?:%s)=)[^&;\s'\"]*" % _SECRET_WORDS, re.I)   # URL 쿼리 password=/pwd=/credential=, 로그의 맨 password=/token= (키 집합은 _SECRET_WORDS 하나)
_SECRET_AUTHORITY = re.compile(r"(://[^/\s:@'\"]+:)[^@\s/'\"]+@")              # scheme://user:pass@host
_OPAQUE_PROPS = ("-Dtest.batch.overlay-files=", "-Dtest.batch.secret-values=")   # overlay 파일 내용·비밀 리터럴 목록은 로그에 남기지 않는다
_OPAQUE_QUOTED = re.compile(r"'(-Dtest\.batch\.(?:overlay-files|secret-values)=)(?:[^']|'\"'\"')*'")      # shlex.quote 된 형태 — 값 안의 공백·작은따옴표까지 전체
_OPAQUE_EMBEDDED = re.compile(r"(-Dtest\.batch\.(?:overlay-files|secret-values)=)(?:\*\*\*|'[^']*'|.*?(?=\s'?-D|$))", re.M)   # 따옴표 없이 박힌 JSON — 공백이 있어도 다음 -D 나 줄 끝까지

_EXTRA = {"keys": (), "values": ()}
_RX: dict = {}


def _rebuild_secret_regexes() -> None:
    alt = "|".join(re.escape(k) for k in sorted(_EXTRA["keys"], key=len, reverse=True))
    key_src = r"[^=\s]*(?:%s)[^=\s]*" % _SECRET_WORDS + (r"|%s" % alt if alt else "")
    json_src = r'[^"\\]*(?:%s)[^"\\]*' % _SECRET_WORDS + (r"|%s" % alt if alt else "")
    prefix = r"-D(?:%s)=" % key_src
    _RX["token"] = re.compile(r"^(" + prefix + r").*$", re.I | re.S)             # argv 토큰 자체가 -D 프로퍼티: 값 전체(공백 포함)
    _RX["embedded"] = re.compile(r"(" + prefix + r")[^\s'\"]*", re.I)          # 문자열 내부(bash -c 등): 다음 공백/따옴표 전까지
    _RX["quoted"] = re.compile(r"'(" + prefix + r")[^']*'", re.I)               # shlex.quote 된 '-Dk=v w' — 따옴표 안 값 전체(공백 포함)
    _RX["json"] = re.compile(r'("(?:' + json_src + r')"\s*:\s*")((?:[^"\\]|\\.)*)(")', re.I)   # jvm-props JSON 의 비밀 키 값


MIN_SECRET_LITERAL = 4                                                          # 이보다 짧은 비밀 리터럴은 값 마스킹하지 않는다 (spec §18 E-20)


def secret_literals(values) -> list:
    """값 마스킹에 쓸 비밀 리터럴 — 규칙의 정본(한 곳). 4자 미만은 뺀다: 1~3자 값을 출력 전체에서 치환하면 로그가 훼손된다
    (짧은 값은 키 패턴·role 마스킹으로만 가려진다). Python register_secrets 와 Java BatchLauncher 의 secret-values 가 모두 이 목록을 쓴다."""
    return sorted({str(v) for v in values if v and len(str(v)) >= MIN_SECRET_LITERAL}, key=lambda v: (-len(v), v))


def register_secrets(keys=(), values=()) -> None:
    """이 프로세스의 출력 마스킹에 (1) role=db_password 등 키 이름 패턴 밖의 비밀 키, (2) container_db.password 같은 비밀 리터럴(secret_literals 규칙)을 더한다. 호출마다 교체(누적 아님)."""
    _EXTRA["keys"] = tuple(sorted({k for k in keys if k}))
    _EXTRA["values"] = tuple(secret_literals(values))
    _rebuild_secret_regexes()


def _mask_literals(text: str) -> str:
    for v in _EXTRA["values"]:
        text = text.replace(v, "***")
    return text


_rebuild_secret_regexes()


def redact_text(text: str) -> str:
    """문자열 안의 비밀값을 ***로 가린다: 등록된 비밀 리터럴(어디서든), 비밀번호/토큰류·등록된 비밀 키의 -D 프로퍼티 값(따옴표로 감싼 값은 전체, 아니면 공백/따옴표 전까지),
    jvm-props JSON 의 비밀 키 값, overlay-files 내용(전체), URL 쿼리 `password=`/`pwd=` 값, `user:pass@` authority 의 비밀번호."""
    text = _mask_literals(text)
    text = _OPAQUE_QUOTED.sub(r"'\1***'", text)
    text = _OPAQUE_EMBEDDED.sub(r"\1***", text)
    text = _RX["json"].sub(r"\1***\3", text)
    text = _RX["quoted"].sub(r"'\1***'", text)
    text = _RX["embedded"].sub(r"\1***", text)
    text = _SECRET_QUERY.sub(r"\1***", text)
    return _SECRET_AUTHORITY.sub(r"\1***@", text)


def redact_sys_props(cmd: list) -> list:
    """로그 출력용 사본: 비밀번호/토큰류 -D 값, jvm-props JSON 의 비밀 키 값, 등록된 비밀 리터럴, overlay 파일 내용(전체)을 *** 로 가린다. 실제 argv 는 바꾸지 않는다."""
    out = []
    for tok in cmd:
        if tok.startswith(_OPAQUE_PROPS):
            out.append(tok.split("=", 1)[0] + "=***")
        elif _RX["token"].match(tok):
            out.append(_mask_literals(_RX["token"].sub(r"\1***", tok)))
        else:
            out.append(redact_text(tok))
    return out


def build_test_command(project_dir: Path, invocation: dict, test_classes: str,
                       sys_props: list) -> list:
    """resolve_test_invocation 결과 + 대상 클래스 → 실행 커맨드(argv)."""
    if invocation.get("mode") == "raw":
        raw = invocation["raw_cmd"]
        if "{tests}" in raw:
            raw = raw.replace("{tests}", test_classes)
        # 각 -D 프로퍼티를 shlex.quote — JSON 따옴표(launch-argv)·${TID}·글롭·공백 포함 비밀번호가 bash 에서 깨지지 않는다
        return ["bash", "-c", " ".join([raw] + [shlex.quote(prop) for prop in sys_props])]

    system = invocation.get("system") or detect_build_system(project_dir)
    task = invocation.get("task") or "test"
    profile = invocation.get("profile") or ""

    if system == "gradle":
        wrapper = "./gradlew" if (project_dir / "gradlew").exists() else "gradle"
        # S3: --rerun은 Gradle 7.6~8.x 전용. 9.x/7.5 이하에서는 --rerun-tasks를 쓴다.
        cmd = [wrapper, task, gradle_rerun_flag(project_dir)]
        for cls in test_classes.split(","):
            cls = cls.strip()
            if cls:
                cmd.extend(["--tests", cls])
        return cmd + sys_props

    wrapper = "./mvnw" if (project_dir / "mvnw").exists() else "mvn"
    cmd = [wrapper, task if task and task != "test" else "test", "-pl", "."]
    if profile:
        cmd.append(f"-P{profile}")
    cmd.append(f"-Dtest={test_classes}")
    return cmd + sys_props


def gradle_test_results_dir(project_dir: Path, task: str) -> Path:
    """Gradle test-results 디렉토리는 **태스크 이름**을 따른다 (blackboxTest → .../blackboxTest)."""
    return project_dir / "build" / "test-results" / (task or "test")


def run_tests(project_dir: Path, test_classes: str, server_url: str,
              db_url: str, db_user: str, db_password: str,
              wiremock_url: str = "", invocation: dict = None,
              broker_props: dict = None, timeout: int = 300,
              allow_empty: bool = False) -> bool:
    """결정된 테스트 태스크로 테스트를 실행한다 (Gradle/Maven/사용자 지정 커맨드).

    D4: 실행 후 **선택된 테스트가 0건이면 green으로 보지 않는다**.
    """
    if invocation is None:
        invocation = resolve_test_invocation(project_dir, test_classes)

    sys_props = build_sys_props(server_url, db_url, db_user, db_password,
                                wiremock_url, broker_props)
    cmd = build_test_command(project_dir, invocation, test_classes, sys_props)

    print(f"  빌드 시스템: {invocation.get('system') or detect_build_system(project_dir)}")
    print(f"  테스트 태스크: {invocation.get('task_id') or redact_text(str(invocation.get('raw_cmd') or ''))} "
          f"(출처: {invocation.get('source')})")
    print(f"  테스트 실행: {test_classes}")
    print(f"  커맨드: {' '.join(redact_sys_props(cmd))}")
    result = subprocess.run(cmd, cwd=str(project_dir), capture_output=True, text=True,
                            timeout=timeout)

    output = result.stdout + result.stderr
    total, failures, errors, skipped = parse_test_counts(
        output, project_dir, invocation)

    if total is None:
        print("  ⚠️  테스트 결과 파싱 실패 — 실행 건수를 확인할 수 없습니다")
        if result.returncode != 0:
            for line in output.strip().split("\n")[-30:]:
                print(f"    {line}")
        return result.returncode == 0

    if total == 0:
        print("  ❌ 선택된 테스트 0건 — '공허한 green'입니다.")
        print(f"     태스크 '{invocation.get('task_id')}'가 대상 클래스를 하나도 고르지 "
              f"않았습니다(태그 필터/include 패턴 확인). "
              f"--test-task 또는 --test-cmd로 블랙박스 태스크를 지정하세요.")
        return bool(allow_empty)

    status = "✅ GREEN" if failures == 0 and errors == 0 else "❌ RED"
    print(f"  {status} — Tests: {total}, Failures: {failures}, "
          f"Errors: {errors}, Skipped: {skipped}")
    return result.returncode == 0 and failures == 0 and errors == 0


def parse_test_counts(output: str, project_dir: Path, invocation: dict, module=None, adapter=None) -> tuple:
    """실행 로그 + 리포트 XML에서 (total, failures, errors, skipped) 파싱.

    파싱 자체가 불가능하면 (None, 0, 0, 0)을 돌려준다 — 0건과 '알 수 없음'은 다르다.
    4d (spec §3.1, Task 16): module·adapter 가 둘 다 None 이면 지금 동작 그대로. 어댑터가 ant·eclipse 면 adapter.test_reports_dir 의
    정규화 TEST-*.xml 만 본다(형식이 Gradle XML 과 같다). Gradle 이거나 모듈이 "." 이 아니면 `<module>/target/surefire-reports`·
    `<module>/build/test-results/<task>` 도 본다. run_id 는 invocation["run_id"].
    """
    inv = invocation or {}
    task = inv.get("task") or "test"
    adapter_id = getattr(adapter, "id", None)
    if adapter is not None and adapter_id in ("ant", "eclipse"):
        reports = Path(adapter.test_reports_dir(project_dir, module, inv.get("run_id"), task))
        return _parse_gradle_test_results(reports) if reports.exists() else (None, 0, 0, 0)

    # Maven surefire 요약: "Tests run: N, Failures: N, Errors: N, Skipped: N"
    matches = list(re.finditer(
        r"Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)", output))
    if matches:
        total, fail, err, skip = (int(x) for x in matches[-1].groups())
        return total, fail, err, skip

    # Maven: 선택된 테스트가 없으면 surefire가 아예 요약을 찍지 않는다
    # (-Dtest=<패턴> 이 아무것도 고르지 못하면 surefire 는 "No tests matching pattern … were executed!" 로 빌드를 실패시킨다)
    if re.search(r"No tests to run|Tests are skipped|No tests were executed|No tests matching pattern", output):
        return 0, 0, 0, 0

    module_dirs = []
    if adapter is not None and module is not None and (adapter_id == "gradle" or module.path not in (".", "")):
        module_dirs = [Path(adapter.test_reports_dir(project_dir, module, inv.get("run_id"), task))]
        if adapter_id == "gradle" and task != "test":
            module_dirs.append(Path(adapter.test_reports_dir(project_dir, module, inv.get("run_id"), "test")))

    # Gradle: test-results XML (디렉토리는 태스크 이름을 따른다)
    if inv.get("system") == "gradle" or inv.get("mode") == "raw":
        candidates = list(dict.fromkeys(module_dirs + [gradle_test_results_dir(project_dir, task), gradle_test_results_dir(project_dir, "test")]))
        for candidate in candidates:
            if candidate.exists():
                counts = _parse_gradle_test_results(candidate)
                if counts[0] is not None:
                    return counts
        # 태스크는 돌았지만 결과 디렉토리가 없다 = 선택된 테스트 0건
        if re.search(r"NO-SOURCE|no tests found|No tests found for given includes", output,
                     re.IGNORECASE):
            return 0, 0, 0, 0
    elif module_dirs:                                   # Maven 멀티 모듈: <module>/target/surefire-reports
        for candidate in module_dirs:
            if candidate.exists():
                counts = _parse_gradle_test_results(candidate)
                if counts[0] is not None:
                    return counts

    return None, 0, 0, 0


def _parse_gradle_test_results(test_results_dir: Path, returncode: int = 0) -> tuple:
    """Gradle test-results XML 집계 → (total, failures, errors, skipped).

    XML이 하나도 없으면 (None, 0, 0, 0) — 판단 불가.
    """
    import xml.etree.ElementTree as ET

    total = failures = errors = skipped = 0
    found = False
    for xml_file in test_results_dir.glob("TEST-*.xml"):
        try:
            root = ET.parse(str(xml_file)).getroot()
        except Exception:
            continue
        found = True
        total += int(root.get("tests", 0))
        failures += int(root.get("failures", 0))
        errors += int(root.get("errors", 0))
        skipped += int(root.get("skipped", 0))

    if not found:
        return None, 0, 0, 0
    return total, failures, errors, skipped


def generate_report(project_dir: Path, server_dir: Path,
                    jacoco_cli: Path, base_package: str, module=None, adapter=None) -> dict:
    """JaCoCo HTML/XML 리포트 생성 (원본 클래스만 사용, CGLIB 프록시 제외)

    4d (Task 16): module·adapter 가 None 이면 지금 경로. 있으면 adapter.class_output_dirs·coverage_report_dir·module.source_roots
    (모듈 "." Maven·Gradle 은 지금과 같은 경로 — R-1)."""
    exec_file = server_dir / "server-coverage.exec"
    if module is not None and adapter is not None:
        classes_dirs = [Path(d) for d in adapter.class_output_dirs(project_dir, module)]
        report_dir = Path(adapter.coverage_report_dir(project_dir, module))
        source_dirs = [module.root(project_dir) / r for r in module.source_roots]
    else:
        build = detect_build_system(project_dir)
        # 빌드 시스템별 경로
        if build == "gradle":
            classes_dirs = [project_dir / "build" / "classes" / "java" / "main"]
            report_dir = project_dir / "build" / "reports" / "server-coverage"
        else:
            classes_dirs = [project_dir / "target" / "classes"]
            report_dir = project_dir / "target" / "site" / "server-coverage"
        source_dirs = [project_dir / "src" / "main" / "java"]

    if not exec_file.exists():
        print(f"  ❌ exec 파일 없음: {exec_file}")
        return None

    # classfiles: 원본 클래스만 사용
    # CGLIB 프록시는 classes_dir에 없으므로 자연스럽게 제외됨
    pkg_path = base_package.replace(".", "/")
    classfiles = []
    for classes_dir in classes_dirs:
        classes_pkg = classes_dir / pkg_path
        if classes_pkg.exists():
            classfiles.append(str(classes_pkg))
        elif classes_dir.exists():
            print(f"  ⚠️  패키지 디렉토리 없음, {classes_dir.name} 전체 사용")
            classfiles.append(str(classes_dir))
    if not classfiles:
        print(f"  ❌ 클래스 디렉토리 없음: {', '.join(str(d) for d in classes_dirs)}")
        return None

    report_dir.mkdir(parents=True, exist_ok=True)

    cmd = ["java", "-jar", str(jacoco_cli), "report", str(exec_file)]
    for classfiles_arg in classfiles:
        cmd += ["--classfiles", classfiles_arg]
    for source_dir in source_dirs:
        cmd += ["--sourcefiles", str(source_dir)]
    cmd += [
        "--html", str(report_dir),
        "--xml", str(report_dir / "server-coverage.xml"),
        "--name", "Server Coverage",
    ]

    print(f"  리포트 생성 중...")
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        print(f"  ❌ 리포트 생성 실패: {result.stderr}")
        return None

    # 클래스 수 파싱
    class_match = re.search(r"Analyzing (\d+) classes", result.stderr + result.stdout)
    class_count = int(class_match.group(1)) if class_match else 0

    print(f"  ✅ 리포트 생성 완료 ({class_count} classes)")
    print(f"  HTML: {report_dir / 'index.html'}")
    print(f"  XML:  {report_dir / 'server-coverage.xml'}")

    # 커버리지 요약 파싱
    summary = parse_coverage_report(report_dir)
    return summary


def parse_coverage_report(report_dir: Path) -> dict:
    """XML 리포트에서 패키지별 커버리지 파싱"""
    xml_path = report_dir / "server-coverage.xml"
    if not xml_path.exists():
        return {}

    import xml.etree.ElementTree as ET
    from collections import defaultdict

    tree = ET.parse(str(xml_path))
    root = tree.getroot()

    pkg_data = defaultdict(lambda: {"missed": 0, "covered": 0})
    for pkg in root.findall(".//package"):
        pkg_name = pkg.get("name").replace("/", ".")
        for counter in pkg.findall("counter"):
            if counter.get("type") == "INSTRUCTION":
                pkg_data[pkg_name]["missed"] += int(counter.get("missed", 0))
                pkg_data[pkg_name]["covered"] += int(counter.get("covered", 0))

    packages = {}
    for pkg, data in pkg_data.items():
        total = data["missed"] + data["covered"]
        if total > 0:
            pct = data["covered"] / total * 100
            packages[pkg] = f"{pct:.1f}%"

    return packages


def print_summary(packages: dict, base_package: str):
    """커버리지 요약 출력"""
    if not packages:
        return

    print("\n" + "=" * 70)
    print("  패키지별 커버리지 요약")
    print("=" * 70)

    key_patterns = ["controller", "service", "mapper", "adapter", "vo"]
    key_pkgs = {}
    other_pkgs = {}

    for pkg, cov in sorted(packages.items()):
        if any(p in pkg for p in key_patterns):
            key_pkgs[pkg] = cov
        else:
            other_pkgs[pkg] = cov

    if key_pkgs:
        print("\n  [핵심 패키지]")
        for pkg, cov in sorted(key_pkgs.items()):
            print(f"    {pkg:<58} {cov:>6}")

    if other_pkgs:
        print("\n  [기타 패키지]")
        for pkg, cov in sorted(other_pkgs.items()):
            print(f"    {pkg:<58} {cov:>6}")

    print("=" * 70)


# ---------------------------------------------------------------------------
# 배치·스케줄 실행기 공용 함수 (run-batch-job → 이동, run-scheduled-job 공유; 1차 동작 불변)
# ---------------------------------------------------------------------------
EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK = 0, 1, 3, 4


JVM_KEY_RX = re.compile(r"[A-Za-z0-9._-]+\Z")
JVM_VALUE_RX = re.compile(r"[A-Za-z0-9._:/?&=%@+,-]+\Z")
SECRET_KEY_RX = re.compile(r"(?i)" + _SECRET_WORDS)


def validate_jvm_props(props: dict, sample_tid: str, secret_keys=()) -> list:
    """JAVA_TOOL_OPTIONS -D 키·값 허용 문자 검사 (spec §9.2) — 공백 등은 JVM 이 옵션을 쪼갠다. 비밀 키(이름 패턴 또는 secret_keys)의 값은 메시지에 넣지 않는다."""
    errs = []
    for k, v in props.items():
        value = str(v).replace("${TID}", sample_tid)
        if not JVM_KEY_RX.match(k):
            errs.append("JAVA_TOOL_OPTIONS 키 허용 문자 밖: %r" % k)
        elif k.lower().startswith("bbtg.agent.test."):                 # agent selftest 전용 스위치 — 재정의로 켜지 못한다 (config_sources.AGENT_TEST_PROP_PREFIX)
            errs.append("JAVA_TOOL_OPTIONS 키 금지(agent 시험 스위치): %r" % k)
        elif not JVM_VALUE_RX.match(value):
            errs.append("JAVA_TOOL_OPTIONS 값 허용 문자 밖: %s=%s" % (k, "***" if (SECRET_KEY_RX.search(k) or k in secret_keys) else value))
    return errs


def jar_content_digest(path):
    """jar 의 내용 다이제스트 — zip 중앙 디렉터리의 (엔트리 이름, CRC32, 비압축 크기) 정렬 목록의 sha256. 엔트리 타임스탬프는 보지 않는다(Maven jar 는 바이트 재현이 안 된다).
    META-INF/maven/**/pom.properties 는 빌드 시각 주석이 들어갈 수 있어 뺀다. 디렉터리 엔트리도 뺀다. zip 이 아니면 파일 바이트의 sha256, 디렉터리면 그 아래 파일들의 같은 행 목록(4d), 없으면 None.
    forms-probe.json 의 `jar_sha256` 필드(이름은 유지)에 이 값을 기록하고, run-batch-job·inspect-batch 가 같은 함수로 비교한다(S-I5)."""
    import hashlib
    import zipfile
    import zlib
    p = Path(path)
    if p.is_dir():                             # 4d Task 23: Eclipse classes_dir 산출물(.bbtg/build/classes) — jar 와 같은 행 형식 (상대 경로, CRC32, 크기)
        rows = []
        for f in sorted(x for x in p.rglob("*") if x.is_file()):
            try:
                data = f.read_bytes()
            except OSError:
                return None
            rows.append((f.relative_to(p).as_posix(), zlib.crc32(data) & 0xFFFFFFFF, len(data)))
        return hashlib.sha256("".join("%s\t%d\t%d\n" % r for r in rows).encode("utf-8")).hexdigest()
    if not p.is_file():
        return None
    try:
        with zipfile.ZipFile(p) as z:
            rows = sorted((i.filename, i.CRC, i.file_size) for i in z.infolist()
                          if not i.filename.endswith("/") and not re.match(r"META-INF/maven/.+/pom\.properties\Z", i.filename))
    except (zipfile.BadZipFile, OSError):
        try:
            return hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            return None
    return hashlib.sha256("".join("%s\t%d\t%d\n" % r for r in rows).encode("utf-8")).hexdigest()


_ACTIVE = {"proc": None}                      # 실행 중인 테스트 프로세스 (시그널 시 프로세스 그룹째 종료)


def normalize_project_name(name: str) -> str:
    out = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-")
    return out or "bbtg"


RUN_ID_RE = re.compile(r"^[A-Za-z0-9]{1,10}$")


def valid_run_id(run_id: str) -> bool:
    """tid = "T" + runId + JVM nonce(4) + seq(4) 이고 생성 테스트는 "P" + tid 를 파티션 키(예: PARTNER_ID varchar(20))로 쓴다
    → runId 는 영숫자 10자 이하여야 컨테이너 이름·exec 파일명·업무 키 길이 예산 안에 든다."""
    return bool(RUN_ID_RE.match(run_id or ""))


def parallelism_props(n) -> list:
    return ["-Djunit.jupiter.execution.parallel.config.fixed.parallelism=%d" % (n or 2)]


def tag_props(include_tags: str, build: str = "maven") -> list:
    """진단 전용 테스트(@Tag("diagnostic"))는 기본 제외하고, --include-tags 가 주어지면 그 태그만 선택한다.

    Maven surefire 의 groups/excludedGroups 시스템 프로퍼티만 지원한다. Gradle 은 build.gradle 의
    useJUnitPlatform { includeTags/excludeTags } 가 필요하므로 --include-tags 를 거부하고 안내한다.
    """
    if build == "gradle":
        if include_tags:
            print("❌ " + "--include-tags 는 Maven 전용입니다. Gradle 은 build.gradle 의 useJUnitPlatform { includeTags '%s' } 태스크를 만들고 --test-task 로 지정하세요" % include_tags)
            raise SystemExit(EXIT_PRECHECK)
        return []
    if include_tags:
        return ["-Dgroups=%s" % include_tags]
    return ["-DexcludedGroups=diagnostic"]


def package_command(build: str, runtime: str = "boot") -> list:
    """compose build 전에 Dockerfile 이 COPY 할 jar 를 만드는 명령 — 호환 함수 (4d R-20).

    런타임 어댑터의 패키징 의도(packaging()) → 빌드 어댑터의 고정 argv(legacy_argv). 파일 시스템을 보지 않으므로 래퍼 유무와 무관하게
    4c 와 바이트 동일하다. 실행기는 Task 16 부터 adapter.package(root, module, packaging, opts) 를 쓴다."""
    from common_lib.runtime_adapters import registry          # 지연 import: coverage_tools 는 여러 실행기가 먼저 불러온다
    from common_lib.build_adapters import registry as build_registry
    cls = registry.by_runtime(runtime) or registry.by_runtime("boot")
    build_cls = build_registry.by_id(build) or build_registry.by_id("maven")    # 4c: gradle 이 아니면 maven
    return build_cls().legacy_argv(cls().packaging())


def prepare_run_dir(run_dir: Path, launch_mode: bool) -> Path:
    """invocation 시작 시 실행 기록 디렉터리를 비운다 — 같은 --run-id 재사용 시 이전 기록이 summary 를 부풀리지 않게.
    --launch 모드는 launch.json 만 갱신하므로 비우지 않는다."""
    if not launch_mode and run_dir.exists():
        shutil.rmtree(run_dir)
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


def run_exec_files(out_dir: Path, run_id: str) -> list:
    """이 run-id 의 실행별 exec 만 (`batch-T<runId><nonce 4><seq 4>.exec`) — 다른 run-id 의 잔재는 지우지도 머지하지도 않는다."""
    rx = re.compile(r"^batch-T%s[0-9A-Z]{4}\d{4}\.exec$" % re.escape(run_id))
    return sorted(p for p in out_dir.glob("batch-T%s*.exec" % run_id) if rx.match(p.name))


def tail_lines(text: str, n: int) -> str:
    return "\n".join((text or "").splitlines()[-n:])


def kill_process_group(proc) -> None:
    """start_new_session=True 로 띄운 테스트 프로세스와 그 자식(mvn → surefire fork → docker compose run …)을 그룹째 종료."""
    if proc is None or proc.poll() is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=10)
    except ProcessLookupError:
        pass
    # 리더(mvn)가 먼저 끝나도 같은 그룹의 자식(surefire fork 의 종료 훅 동안 실행 중인 테스트 스레드)이 새 docker compose run 을
    # 띄울 수 있다 — 그룹 전체가 사라질 때까지 기다리고, 남으면 SIGKILL 한다. 그래야 뒤이은 leak_check 가 그 컨테이너까지 본다 (Task 18 E2E-B10).
    if not _wait_group_gone(proc.pid, 10):
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        _wait_group_gone(proc.pid, 10)


def _wait_group_gone(pgid: int, timeout: float) -> bool:
    deadline = time.time() + timeout
    while True:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:                       # 그룹 id 가 다른 사용자 프로세스로 재사용됨 — 우리 그룹은 이미 없다
            return True
        if time.time() >= deadline:
            return False
        time.sleep(0.1)


DRAIN_TIMEOUT = 10


def drain_after_kill(proc, timeout: int = DRAIN_TIMEOUT):
    """그룹 kill 뒤 남은 출력을 유계 시간 안에 회수한다. 그룹 밖 프로세스(setsid 한 손자 등)가 파이프를 쥐고 있으면
    communicate() 가 무한정 막히므로: timeout 초과 → SIGKILL 재시도 → 다시 timeout 초과면 파이프를 닫고 포기한다.
    Returns: (stdout, stderr)"""
    try:
        return proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        proc.kill()
    except ProcessLookupError:
        pass
    try:
        return proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        for pipe in (proc.stdout, proc.stderr):
            try:
                if pipe:
                    pipe.close()
            except OSError:
                pass
        note = "\n⚠️  출력 회수 중단 — 종료 후 %ds×2 동안 파이프가 닫히지 않음 (프로세스 그룹 밖 자식이 파이프를 쥐고 있음)" % timeout
        return "", note


def run_test_process(cmd: list, cwd: Path, timeout: int, run_id: str, docker_cmd=("docker",), drain_timeout: int = DRAIN_TIMEOUT, graceful: bool = False,
                     env: dict = None):
    """테스트 프로세스를 새 세션(프로세스 그룹)으로 실행한다. 타임아웃이면 그룹 kill → 유계 출력 회수 → 누수 정리 후 timed_out=True.
    graceful: 누수 정리를 leak_check(graceful) 로 — 상주 SUT 에 종료 유예를 준다 (S-I6).
    env: 현재 환경에 더할 변수(비밀이 든 값은 argv 대신 여기로 — spec §18 E-20). None 이면 현재 환경 그대로.
    Returns: (returncode, stdout, stderr, timed_out, leaked)"""
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True,
                            env={**os.environ, **env} if env else None)
    _ACTIVE["proc"] = proc
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err, False, []
    except subprocess.TimeoutExpired:
        kill_process_group(proc)
        out, err = drain_after_kill(proc, drain_timeout)
        return proc.returncode, out, err, True, leak_check(run_id, docker_cmd, graceful)
    finally:
        _ACTIVE["proc"] = None


def build_batch_sys_props(run_id, compose_file, project_name, jacoco_opts, no_coverage) -> list:
    argv = ["docker", "compose", "-f", compose_file, "-p", project_name, "run", "--rm"]
    return ["-Dtest.run.id=%s" % run_id, "-Dtest.batch.launcher=docker",
            "-Dtest.batch.launch-argv=%s" % json.dumps(argv, ensure_ascii=False),   # 비ASCII 경로를 그대로 (BatchLauncher 는 \uXXXX 도 해석)
            "-Dtest.batch.jacoco-opts=%s" % ("" if no_coverage else jacoco_opts)]


LEAK_SETTLE_TIMEOUT = 15


def leak_check(run_id: str, docker_cmd=("docker",), graceful: bool = False, settle_timeout: float = LEAK_SETTLE_TIMEOUT) -> list:
    """라벨 범위 컨테이너를 지우고 지운 id 를 반환한다.
    rm -f 가 실패하면(compose `run --rm` 이 같은 컨테이너를 지우는 중이면 "removal already in progress") 라벨 범위 ps 가 빌 때까지
    settle_timeout 안에서 다시 확인·재시도한다 — 반환 직후 누수 점검이 '제거 진행 중' 컨테이너를 잔존으로 보지 않게 (Task 18 E2E-B10)."""
    ps_cmd = list(docker_cmd) + ["ps", "-aq", "--filter", "label=bbtg.run=%s" % run_id]
    ids = subprocess.run(ps_cmd, capture_output=True, text=True).stdout.split()
    if ids:
        if graceful:                   # 상주 SUT(2차·F6a): 종료 훅이 돌 시간을 준 뒤 지운다 — 라벨 범위만 (S-I6)
            try:
                subprocess.run(list(docker_cmd) + ["stop", "-t", "10"] + ids, capture_output=True, timeout=120)
            except subprocess.TimeoutExpired:   # stop 이 멈춰도 아래 rm -f 로 반드시 지운다
                pass
        rm = subprocess.run(list(docker_cmd) + ["rm", "-f"] + ids, capture_output=True)
        deadline = time.time() + settle_timeout
        while rm.returncode != 0 and time.time() < deadline:
            time.sleep(0.5)
            left = subprocess.run(ps_cmd, capture_output=True, text=True).stdout.split()
            if not left:
                break
            rm = subprocess.run(list(docker_cmd) + ["rm", "-f"] + left, capture_output=True)
    return ids


def install_signal_cleanup(run_id: str, docker_cmd=("docker",), extra_cleanup=None, graceful: bool = False):
    """SIGINT/SIGTERM → 테스트 프로세스 그룹 kill → 라벨 범위 컨테이너 정리 → extra_cleanup()(예: 2차 레지스트리 스키마 DROP) → exit 128+n.
    extra_cleanup 은 시그널 경로에서만 부른다 (정상 종료 경로의 atexit 는 컨테이너만 정리 — 스키마 누수는 보고 대상이지 삭제 대상이 아니다)."""
    def _cleanup(signum=None, frame=None):
        if signum is not None:                        # 정리 중 두 번째 Ctrl-C 가 정리를 중단시키지 않게
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
        kill_process_group(_ACTIVE["proc"])          # 먼저 테스트 프로세스 그룹을 죽여 새 컨테이너가 더 생기지 않게 한 뒤
        leaked = leak_check(run_id, docker_cmd, graceful)   # 라벨 범위로 남은 컨테이너를 정리한다 (graceful: stop -t 10 → rm -f)
        if signum is not None and extra_cleanup is not None:
            try:
                extra_cleanup()
            except Exception as exc:                  # noqa: BLE001 — 정리 실패가 종료 코드를 가리지 않게
                print("⚠️  추가 정리 실패: %s" % redact_text(str(exc)), file=sys.stderr)
        if signum is not None:
            print("\n⚠️  시그널 %s — bbtg.run=%s 컨테이너 %d개 정리 후 종료" % (signum, run_id, len(leaked)), file=sys.stderr)
            sys.exit(128 + int(signum))
        return leaked
    signal.signal(signal.SIGINT, _cleanup)
    signal.signal(signal.SIGTERM, _cleanup)
    atexit.register(lambda: leak_check(run_id, docker_cmd, graceful))
    return _cleanup


def write_run_record(run_dir: Path, tid, args, exit_code, started_at, ended_at, stdout_tail, exec_bytes, container):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / ("%s.json" % tid)).write_text(json.dumps({"tid": tid, "args": [redact_text(x) for x in args], "exit_code": exit_code, "started_at": started_at,
        "ended_at": ended_at, "stdout_tail": redact_text(stdout_tail), "exec_bytes": exec_bytes, "container": container}, ensure_ascii=False, indent=2), encoding="utf-8")


def summarize_runs(run_dir: Path) -> dict:
    runs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(run_dir.glob("*.json")) if p.name != "summary.json"]
    def ts(s): return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    events = sorted([(ts(r["started_at"]), 1) for r in runs] + [(ts(r["ended_at"]), -1) for r in runs], key=lambda e: (e[0], e[1]))
    cur = peak = 0
    for _, d in events:
        cur += d; peak = max(peak, cur)
    total = sum(ts(r["ended_at"]) - ts(r["started_at"]) for r in runs)
    summary = {"runs": len(runs), "total_seconds": round(total, 1), "avg_seconds": round(total / len(runs), 1) if runs else 0.0, "max_concurrency": peak}
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return summary


def merge_exec(exec_files: list, dest: Path, jacoco_cli: Path) -> int:
    files = [p for p in exec_files if p.exists() and p.stat().st_size > 0]
    if not files:
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["java", "-jar", str(jacoco_cli), "merge"] + [str(p) for p in files] + ["--destfile", str(dest)], check=True, capture_output=True)
    return len(files)


def run_step(cmd: list, cwd: Path, label: str, env=None) -> None:
    """준비 단계(compose up/패키징/이미지 빌드) 실행. 출력 꼬리는 redact_text 를 거쳐 보여 주고, 실패하면 traceback 대신 EXIT_TESTS."""
    p = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, env=env)
    tail = tail_lines((p.stdout or "") + (p.stderr or ""), 40)
    if p.returncode != 0:
        print(redact_text(tail))
        print("❌ %s 실패 (rc=%d): %s" % (label, p.returncode, " ".join(redact_sys_props(cmd))))
        sys.exit(EXIT_TESTS)
    if tail.strip():
        print(redact_text(tail_lines(tail, 10)))


# 공개 별칭 — 하이픈 스킬에서 밑줄 함수를 쓰던 호출을 유지하면서 새 코드는 공개 이름을 쓴다
compose_cmd = _compose_cmd
compose_dir = _compose_dir
