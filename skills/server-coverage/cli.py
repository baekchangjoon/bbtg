#!/usr/bin/env python3
"""
JaCoCo Server-Side Coverage Skill

Java 서버에 JaCoCo agent를 붙여 기동하고, 테스트 실행 후
서버를 종료하여 커버리지 리포트를 생성합니다.

리포트는 컴파일된 원본 클래스만 사용합니다.
(CGLIB 프록시 클래스는 classfiles에 포함하지 않으므로 리포트에 나타나지 않음)

범용 Java 서버(Spring Boot, Tomcat, Jetty 등)를 지원합니다.
빌드 시스템(Maven/Gradle)을 자동 감지하여 테스트 실행, 리포트 경로, JaCoCo JAR 탐색을 처리합니다.
서버 기동 커맨드는 --start-cmd 또는 --docker-compose로 지정하며, 종료는 프로세스 SIGTERM으로 수행합니다.
"""

import argparse
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path


def detect_build_system(project_dir: Path) -> str:
    """프로젝트 빌드 시스템 감지. 'gradle' | 'maven' 반환.

    감지 우선순위: wrapper 스크립트 > 빌드 파일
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


def check_server(url: str, timeout: int = 5) -> bool:
    """서버 health check"""
    try:
        req = urllib.request.Request(url, method="GET")
        urllib.request.urlopen(req, timeout=timeout)
        return True
    except urllib.error.HTTPError:
        return True  # 404 등도 서버가 살아있는 것
    except Exception:
        return False


def wait_for_server(url: str, max_wait: int = 60) -> bool:
    """서버 기동 대기"""
    print(f"  서버 준비 대기 중... ({url})")
    for i in range(max_wait // 3):
        if check_server(url):
            print(f"  ✅ 서버 준비 완료 ({(i+1)*3}초)")
            return True
        time.sleep(3)
    print(f"  ❌ 서버 기동 타임아웃 ({max_wait}초)")
    return False


def start_server(start_cmd: str, server_dir: Path, jacoco_agent: Path,
                 includes: str = "*") -> subprocess.Popen:
    """JaCoCo agent를 붙여 Java 서버 기동

    start_cmd에 지정된 커맨드를 실행합니다.
    JAVA_OPTS 환경변수에 JaCoCo agent를 설정하여 전달합니다.
    """
    exec_file = server_dir / "server-coverage.exec"

    # 이전 exec 파일 정리
    if exec_file.exists():
        exec_file.unlink()

    # JaCoCo agent JVM 옵션 구성
    jacoco_jvm_arg = (
        f"-javaagent:{jacoco_agent}"
        f"=destfile={exec_file}"
        f",append=false"
        f",includes={includes}"
    )

    # 환경변수로 JaCoCo agent 전달
    # JAVA_TOOL_OPTIONS는 JVM이 직접 읽는 표준 환경변수로, 모든 Java 서버에서 동작합니다.
    # JAVA_OPTS는 사용하지 않습니다 (Tomcat catalina.sh 등에서 JAVA_OPTS를 별도로 처리하면
    # agent가 중복 로드되어 "duplicate class definition" 에러가 발생할 수 있음).
    env = os.environ.copy()

    # 기존 환경변수에서 jacoco agent 옵션만 제거 (중복 방지) — 나머지 옵션은 보존
    for var in ("JAVA_OPTS", "CATALINA_OPTS"):
        val = env.get(var, "")
        if "javaagent" in val.lower() and "jacoco" in val.lower():
            env[var] = _strip_jacoco_agent(val)

    # JAVA_TOOL_OPTIONS에만 JaCoCo agent 설정 (기존 값 보존 + append)
    env["JAVA_TOOL_OPTIONS"] = merge_java_tool_options(env, jacoco_jvm_arg)

    print(f"  서버 기동: {start_cmd}")
    print(f"  JaCoCo agent: {jacoco_jvm_arg}")

    log_file = server_dir / "server.out"
    log_fd = open(log_file, "w")
    proc = subprocess.Popen(
        ["bash", "-c", start_cmd],
        stdout=log_fd,
        stderr=subprocess.STDOUT,
        preexec_fn=os.setsid,
        env=env,
    )
    return proc


def stop_server(server_dir: Path, proc: subprocess.Popen = None, max_wait: int = 15):
    """Java 서버 종료 (SIGTERM → exec 파일 생성 대기)

    JaCoCo agent는 JVM shutdown hook으로 exec 파일을 생성하므로,
    SIGTERM으로 graceful shutdown을 유도합니다.
    """
    exec_file = server_dir / "server-coverage.exec"

    if proc and proc.poll() is None:
        print(f"  서버 종료 (PID: {proc.pid}, SIGTERM)")
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    else:
        # 프로세스 핸들이 없으면 java 프로세스를 찾아서 종료
        print("  서버 종료 (java 프로세스 탐색)")
        # server-coverage.exec를 destfile로 가진 java 프로세스 찾기
        result = subprocess.run(
            ["pgrep", "-f", "server-coverage.exec"],
            capture_output=True, text=True,
        )
        pids = result.stdout.strip().split("\n") if result.stdout.strip() else []
        if pids:
            for pid in pids:
                print(f"  SIGTERM → PID {pid}")
                try:
                    os.kill(int(pid), signal.SIGTERM)
                except (ProcessLookupError, ValueError):
                    pass
        else:
            # fallback: catalina 또는 java 서버 프로세스
            print("  ⚠️  jacoco 프로세스를 찾지 못함, java/catalina 프로세스 탐색")
            subprocess.run(["pkill", "-TERM", "-f", "catalina"], capture_output=True)
            subprocess.run(["pkill", "-TERM", "-f", "spring-boot"], capture_output=True)

    # exec 파일 생성 대기
    print(f"  exec 파일 생성 대기...")
    for i in range(max_wait):
        if exec_file.exists() and exec_file.stat().st_size > 0:
            size_kb = exec_file.stat().st_size / 1024
            print(f"  ✅ exec 파일 생성 완료: {size_kb:.0f}KB ({i+1}초)")
            return True
        time.sleep(1)
    print(f"  ❌ exec 파일 생성 타임아웃")
    return False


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


def docker_compose_start(compose_file: str, project_dir: Path, server_dir: Path,
                         jacoco_agent: Path, includes: str, app_service: str = "app",
                         project_name: str = ""):
    """Docker Compose로 전체 환경 기동 (JaCoCo agent 포함)."""
    exec_file = server_dir / "server-coverage.exec"
    if exec_file.exists():
        exec_file.unlink()

    # JaCoCo agent를 app 서비스에 주입하기 위한 환경변수
    jacoco_jvm_arg = (
        f"-javaagent:/jacoco/jacocoagent.jar"
        f"=destfile=/jacoco-output/server-coverage.exec"
        f",append=false"
        f",includes={includes}"
    )

    env = os.environ.copy()
    # S2: compose가 심어둔 기존 JAVA_TOOL_OPTIONS(예: OTEL javaagent)를 보존한 채 append
    env["JAVA_TOOL_OPTIONS"] = merge_java_tool_options(env, jacoco_jvm_arg)

    # volume 경로는 compose 파일 위치 기준 (docker/jacoco-output, docker/jacoco-agent)
    compose_dir = _compose_dir(compose_file, project_dir)
    jacoco_output_dir = compose_dir / "jacoco-output"
    jacoco_output_dir.mkdir(parents=True, exist_ok=True)

    # jacoco-agent 디렉토리에 agent JAR 복사
    jacoco_agent_dir = compose_dir / "jacoco-agent"
    jacoco_agent_dir.mkdir(parents=True, exist_ok=True)
    agent_dst = jacoco_agent_dir / "jacocoagent.jar"
    if not agent_dst.exists():
        import shutil
        shutil.copy2(str(jacoco_agent), str(agent_dst))

    print(f"  Docker Compose: {compose_file}")
    print(f"  JaCoCo agent: {jacoco_jvm_arg}")
    for w in check_compose_java_tool_options(
            compose_file if Path(compose_file).is_absolute() else project_dir / compose_file):
        print(f"  ⚠️  {w}")

    base = _compose_cmd(compose_file, project_name)
    # docker compose up (rebuild app)
    subprocess.run(
        base + ["up", "-d", "--build", app_service],
        cwd=str(project_dir), env=env, check=True,
    )
    # DB/WireMock도 기동 (이미 떠있으면 무시)
    subprocess.run(
        base + ["up", "-d"],
        cwd=str(project_dir), env=env, check=True,
    )


def docker_compose_stop_app(compose_file: str, project_dir: Path, server_dir: Path,
                            app_service: str = "app", max_wait: int = 15,
                            project_name: str = ""):
    """Docker Compose에서 app 서비스만 종료 (SIGTERM → exec 파일 생성)."""
    # docker-compose.yml의 위치 기준으로 volume 경로 결정
    compose_dir = _compose_dir(compose_file, project_dir)
    exec_file = compose_dir / "jacoco-output" / "server-coverage.exec"

    print(f"  app 서비스 종료: docker compose stop {app_service}")
    subprocess.run(
        _compose_cmd(compose_file, project_name) + ["stop", "-t", "10", app_service],
        cwd=str(project_dir), check=True,
    )

    # exec 파일을 server_dir로 복사
    print(f"  exec 파일 대기...")
    for i in range(max_wait):
        if exec_file.exists() and exec_file.stat().st_size > 0:
            # server_dir로 복사 (리포트 생성에서 참조)
            import shutil
            dst = server_dir / "server-coverage.exec"
            shutil.copy2(str(exec_file), str(dst))
            size_kb = dst.stat().st_size / 1024
            print(f"  ✅ exec 파일 생성 완료: {size_kb:.0f}KB ({i+1}초)")
            return True
        time.sleep(1)
    print(f"  ❌ exec 파일 생성 타임아웃")
    return False


def docker_compose_restart_app(compose_file: str, project_dir: Path, server_dir: Path,
                               jacoco_agent: Path, includes: str, app_service: str = "app",
                               project_name: str = ""):
    """app 서비스만 재시작 (DB/WireMock 유지)."""
    # 먼저 종료
    docker_compose_stop_app(compose_file, project_dir, server_dir, app_service,
                            project_name=project_name)
    # 재빌드 + 기동
    jacoco_jvm_arg = (
        f"-javaagent:/jacoco/jacocoagent.jar"
        f"=destfile=/jacoco-output/server-coverage.exec"
        f",append=false"
        f",includes={includes}"
    )
    env = os.environ.copy()
    # S2: compose가 심어둔 기존 JAVA_TOOL_OPTIONS(예: OTEL javaagent)를 보존한 채 append
    env["JAVA_TOOL_OPTIONS"] = merge_java_tool_options(env, jacoco_jvm_arg)
    subprocess.run(
        _compose_cmd(compose_file, project_name) + ["up", "-d", "--build", app_service],
        cwd=str(project_dir), env=env, check=True,
    )


def run_tests(project_dir: Path, test_classes: str, server_url: str,
              db_url: str, db_user: str, db_password: str,
              wiremock_url: str = "") -> bool:
    """빌드 시스템을 자동 감지하여 테스트 실행 (Gradle/Maven)"""
    build = detect_build_system(project_dir)

    # 시스템 프로퍼티 (공통)
    sys_props = [f"-Dtest.server.url={server_url}"]
    if db_url:
        sys_props.append(f"-Dtest.db.url={db_url}")
    if db_user:
        sys_props.append(f"-Dtest.db.user={db_user}")
    if db_password:
        sys_props.append(f"-Dtest.db.password={db_password}")
    if wiremock_url:
        sys_props.append(f"-Dtest.wiremock.url={wiremock_url}")

    if build == "gradle":
        wrapper = "./gradlew" if (project_dir / "gradlew").exists() else "gradle"
        # S3: --rerun은 Gradle 7.6~8.x 전용. 9.x/7.5 이하에서는 --rerun-tasks를 쓴다.
        rerun_flag = gradle_rerun_flag(project_dir)
        cmd = [wrapper, "test", rerun_flag]
        for cls in test_classes.split(","):
            cmd.extend(["--tests", cls.strip()])
        cmd.extend(sys_props)
    else:
        wrapper = "./mvnw" if (project_dir / "mvnw").exists() else "mvn"
        cmd = [wrapper, "test", "-pl", ".", f"-Dtest={test_classes}"]
        cmd.extend(sys_props)

    print(f"  빌드 시스템: {build}")
    print(f"  테스트 실행: {test_classes}")
    result = subprocess.run(cmd, cwd=str(project_dir), capture_output=True, text=True, timeout=300)

    # 결과 파싱
    output = result.stdout + result.stderr

    # Maven 형식: "Tests run: N, Failures: N, Errors: N, Skipped: N"
    test_match = re.search(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+), Skipped: (\d+)", output)
    if test_match:
        total, fail, err, skip = test_match.groups()
        status = "✅ GREEN" if int(fail) == 0 and int(err) == 0 else "❌ RED"
        print(f"  {status} — Tests: {total}, Failures: {fail}, Errors: {err}, Skipped: {skip}")
    else:
        # Gradle: test-results XML에서 파싱 시도
        test_results_dir = project_dir / "build" / "test-results" / "test"
        if build == "gradle" and test_results_dir.exists():
            _parse_gradle_test_results(test_results_dir, result.returncode)
        else:
            print(f"  ⚠️  테스트 결과 파싱 실패")
            if result.returncode != 0:
                lines = output.strip().split("\n")
                for line in lines[-30:]:
                    print(f"    {line}")

    return result.returncode == 0


def _parse_gradle_test_results(test_results_dir: Path, returncode: int):
    """Gradle test-results XML에서 테스트 결과 파싱"""
    import xml.etree.ElementTree as ET

    total = failures = errors = skipped = 0
    for xml_file in test_results_dir.glob("TEST-*.xml"):
        try:
            tree = ET.parse(str(xml_file))
            root = tree.getroot()
            total += int(root.get("tests", 0))
            failures += int(root.get("failures", 0))
            errors += int(root.get("errors", 0))
            skipped += int(root.get("skipped", 0))
        except Exception:
            continue

    if total > 0:
        status = "✅ GREEN" if failures == 0 and errors == 0 else "❌ RED"
        print(f"  {status} — Tests: {total}, Failures: {failures}, Errors: {errors}, Skipped: {skipped}")
    else:
        status = "✅ GREEN" if returncode == 0 else "❌ RED"
        print(f"  {status} (exit code: {returncode})")


def generate_report(project_dir: Path, server_dir: Path,
                    jacoco_cli: Path, base_package: str) -> dict:
    """JaCoCo HTML/XML 리포트 생성 (원본 클래스만 사용, CGLIB 프록시 제외)"""
    exec_file = server_dir / "server-coverage.exec"
    source_dir = project_dir / "src" / "main" / "java"

    build = detect_build_system(project_dir)

    # 빌드 시스템별 경로
    if build == "gradle":
        classes_dir = project_dir / "build" / "classes" / "java" / "main"
        report_dir = project_dir / "build" / "reports" / "server-coverage"
    else:
        classes_dir = project_dir / "target" / "classes"
        report_dir = project_dir / "target" / "site" / "server-coverage"

    if not exec_file.exists():
        print(f"  ❌ exec 파일 없음: {exec_file}")
        return None

    # classfiles: 원본 클래스만 사용
    # CGLIB 프록시는 classes_dir에 없으므로 자연스럽게 제외됨
    pkg_path = base_package.replace(".", "/")
    classes_pkg = classes_dir / pkg_path

    if classes_pkg.exists():
        classfiles_arg = str(classes_pkg)
    elif classes_dir.exists():
        print(f"  ⚠️  패키지 디렉토리 없음, {classes_dir.name} 전체 사용")
        classfiles_arg = str(classes_dir)
    else:
        print(f"  ❌ 클래스 디렉토리 없음: {classes_dir}")
        return None

    report_dir.mkdir(parents=True, exist_ok=True)

    cmd = [
        "java", "-jar", str(jacoco_cli),
        "report", str(exec_file),
        "--classfiles", classfiles_arg,
        "--sourcefiles", str(source_dir),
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


def main():
    parser = argparse.ArgumentParser(description="JaCoCo 서버 사이드 커버리지 측정")
    parser.add_argument("--project-dir", required=True, help="프로젝트 루트 디렉토리")
    parser.add_argument("--test-classes", help="테스트 클래스 (쉼표 구분)")
    parser.add_argument("--server-url", default="http://localhost:8080", help="서버 base URL (테스트에 전달됨)")
    parser.add_argument("--health-url", default="", help="서버 health check URL (미지정 시 --server-url 사용)")
    parser.add_argument("--db-url", default="", help="DB JDBC URL")
    parser.add_argument("--db-user", default="", help="DB 사용자")
    parser.add_argument("--db-password", default="", help="DB 비밀번호")
    parser.add_argument("--server-dir", default="", help="서버 작업 디렉토리 (exec 파일, 로그 저장). 미지정 시 빌드 시스템에 따라 자동 결정")
    parser.add_argument("--base-package", default="", help="커버리지 대상 패키지 (점 구분, 예: com.example.app)")
    parser.add_argument("--start-cmd", default="", help="서버 기동 커맨드 (예: './mvnw spring-boot:run', './gradlew bootRun')")
    parser.add_argument("--docker-compose", default="", help="Docker Compose 파일 경로 (예: 'docker/docker-compose.yml'). 지정 시 docker compose로 서버 제어")
    parser.add_argument("--app-service", default="app", help="Docker Compose에서 앱 서비스 이름 (기본: app)")
    parser.add_argument("--project-name", default="", help="docker compose 프로젝트 이름 (-p). 병렬 실행/스코프 격리용")
    parser.add_argument("--includes", default="", help="JaCoCo includes 패턴 (미지정 시 base-package 기반 자동 생성)")
    parser.add_argument("--wiremock-url", default="", help="WireMock URL (테스트 시스템 프로퍼티로 전달)")
    parser.add_argument("--start-only", action="store_true", help="서버 기동만")
    parser.add_argument("--report-only", action="store_true", help="리포트만 생성")
    parser.add_argument("--stop-and-report", action="store_true", help="서버 종료 + 리포트")
    parser.add_argument("--max-wait", type=int, default=60, help="서버 기동 대기 시간(초)")

    args = parser.parse_args()

    project_dir = Path(args.project_dir).resolve()

    # 빌드 시스템 감지
    build = detect_build_system(project_dir)

    # server-dir: 미지정 시 빌드 시스템에 따라 자동 결정
    if args.server_dir:
        server_dir = project_dir / args.server_dir
    elif build == "gradle":
        server_dir = project_dir / "build" / "server"
    else:
        server_dir = project_dir / "target" / "server"
    server_dir.mkdir(parents=True, exist_ok=True)

    # base-package 검증
    base_package = args.base_package.replace("/", ".")
    if not base_package:
        print("❌ --base-package 인자가 필요합니다.")
        print("   예: --base-package com.example.app")
        sys.exit(1)

    # JaCoCo JAR 찾기 — Maven/Gradle 캐시 모두 탐색, 공통 버전 사용 (버전 불일치 방지)
    common_ver = find_jacoco_common_version()
    if common_ver:
        print(f"  JaCoCo 공통 버전: {common_ver}")

    jacoco_agent = find_jacoco_jar("org.jacoco.agent", common_ver)
    jacoco_cli = find_jacoco_jar("org.jacoco.cli", common_ver)

    if not jacoco_agent:
        print("❌ JaCoCo agent JAR을 찾을 수 없습니다.")
        print("   Maven: mvn dependency:resolve 를 실행하거나 pom.xml에 jacoco-maven-plugin을 추가하세요.")
        print("   Gradle: build.gradle에 id 'jacoco' 플러그인을 추가하고 ./gradlew test 를 한 번 실행하세요.")
        sys.exit(1)
    if not jacoco_cli:
        print("❌ JaCoCo CLI JAR을 찾을 수 없습니다.")
        if common_ver:
            print(f"   공통 버전 {common_ver}의 CLI가 없습니다. 다음 명령으로 설치하세요:")
            print(f"   mvn dependency:get -Dartifact=org.jacoco:org.jacoco.cli:{common_ver}:jar:nodeps")
        else:
            print("   mvn dependency:get -Dartifact=org.jacoco:org.jacoco.cli:0.8.12:jar:nodeps")
        sys.exit(1)

    includes_pattern = args.includes if args.includes else base_package + ".*"

    # health check URL: 별도 지정 시 사용, 미지정 시 server_url 사용
    health_url = args.health_url if args.health_url else args.server_url

    print("=" * 60)
    print("  JaCoCo Server-Side Coverage")
    print("=" * 60)
    print(f"  Project:      {project_dir}")
    print(f"  Build System: {build}")
    print(f"  Server Dir:   {server_dir}")
    print(f"  JaCoCo Agent: {jacoco_agent}")
    print(f"  JaCoCo CLI:   {jacoco_cli}")
    print(f"  Package:      {base_package}")
    print(f"  Includes:     {includes_pattern}")
    if args.start_cmd:
        print(f"  Start Cmd:    {args.start_cmd}")
    print("=" * 60)

    # === report-only 모드 ===
    if args.report_only:
        print("\n[리포트 생성]")
        summary = generate_report(project_dir, server_dir, jacoco_cli, base_package)
        if summary:
            print_summary(summary, base_package)
        return

    # === stop-and-report 모드 ===
    if args.stop_and_report:
        print("\n[1/2] 서버 종료")
        stop_server(server_dir)
        print("\n[2/2] 리포트 생성")
        summary = generate_report(project_dir, server_dir, jacoco_cli, base_package)
        if summary:
            print_summary(summary, base_package)
        return

    # 서버 기동 커맨드 확인
    if not args.start_cmd and not args.docker_compose:
        print("❌ --start-cmd 또는 --docker-compose 인자가 필요합니다.")
        print("   예: --start-cmd './mvnw spring-boot:run'")
        print("   예: --docker-compose docker/docker-compose.yml")
        sys.exit(1)

    # === start-only 모드 ===
    if args.start_only:
        print("\n[서버 기동]")
        proc = start_server(args.start_cmd, server_dir, jacoco_agent, includes_pattern)
        if not wait_for_server(health_url, args.max_wait):
            proc.terminate()
            sys.exit(1)
        print(f"\n  서버 PID: {proc.pid}")
        print(f"  테스트 실행 후 다음 명령으로 리포트 생성:")
        print(f"    python3 {__file__} --project-dir {project_dir} --base-package {base_package} --stop-and-report")
        return

    # === 전체 워크플로우 ===
    if not args.test_classes:
        print("❌ --test-classes 인자가 필요합니다.")
        sys.exit(1)

    server_proc = None
    try:
        # Step 1: 서버 기동
        print("\n[1/4] 서버 기동 (JaCoCo agent 포함)")

        if args.docker_compose:
            # Docker Compose 모드
            compose_file = args.docker_compose
            if check_server(health_url):
                print("  ⚠️  서버가 이미 실행 중입니다. app 서비스를 재시작합니다.")
                docker_compose_stop_app(compose_file, project_dir, server_dir, args.app_service, project_name=args.project_name)
                time.sleep(3)
            docker_compose_start(compose_file, project_dir, server_dir, jacoco_agent, includes_pattern, args.app_service, project_name=args.project_name)
        else:
            # 기존 프로세스 모드
            if check_server(health_url):
                print("  ⚠️  서버가 이미 실행 중입니다. 종료 후 재기동합니다.")
                stop_server(server_dir)
                time.sleep(3)
            server_proc = start_server(args.start_cmd, server_dir, jacoco_agent, includes_pattern)

        if not wait_for_server(health_url, args.max_wait):
            print("  ❌ 서버 기동 실패")
            if server_proc:
                server_proc.terminate()
            sys.exit(1)

        # Step 2: 테스트 실행
        print("\n[2/4] 테스트 실행")
        test_ok = run_tests(
            project_dir, args.test_classes, args.server_url,
            args.db_url, args.db_user, args.db_password,
            args.wiremock_url,
        )

        # Step 3: 서버 종료
        print("\n[3/4] 서버 종료 (exec 파일 생성)")
        if args.docker_compose:
            docker_compose_stop_app(args.docker_compose, project_dir, server_dir, args.app_service, project_name=args.project_name)
        else:
            stop_server(server_dir, server_proc)
            server_proc = None

        # Step 4: 리포트 생성
        print("\n[4/4] 커버리지 리포트 생성")
        summary = generate_report(project_dir, server_dir, jacoco_cli, base_package)
        if summary:
            print_summary(summary, base_package)

        if not test_ok:
            print("\n⚠️  일부 테스트가 실패했습니다. 커버리지 리포트는 생성되었습니다.")
            sys.exit(1)

    except KeyboardInterrupt:
        print("\n\n중단됨. 서버를 종료합니다...")
        if server_proc:
            stop_server(server_dir, server_proc)
    except Exception as e:
        print(f"\n❌ 오류: {e}")
        if server_proc:
            stop_server(server_dir, server_proc)
        sys.exit(1)


if __name__ == "__main__":
    main()
