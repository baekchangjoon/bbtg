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

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
import urllib.request
import urllib.error
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    DEFAULT_SCAN_PATH,
    detect_build_system, available_build_systems, load_test_assets_scan, parse_task_id,
    _class_simple_name, check_task_selects_classes, resolve_test_invocation, _jar_suffix,
    _find_jar_in_maven, _find_jar_in_gradle, find_jacoco_jar, _has_jar_maven, _has_jar_gradle,
    find_jacoco_common_version, _strip_jacoco_agent,
    merge_java_tool_options, _gradle_version, gradle_rerun_flag, check_compose_java_tool_options,
    _compose_cmd, _compose_dir, build_sys_props, build_test_command, gradle_test_results_dir,
    run_tests, parse_test_counts, _parse_gradle_test_results, generate_report,
    parse_coverage_report, print_summary,
)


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
    # --- D4: 테스트 태스크 지정 ---
    parser.add_argument("--test-task", default="",
                        help="테스트를 실행할 빌드 태스크. 'blackboxTest', 'gradle:blackboxTest', "
                             "'maven:test@blackbox'(프로파일) 형식. 미지정 시 scan-test-assets의 "
                             "conventions.blackbox를 사용하고, 그것도 없으면 기본 test 태스크(경고).")
    parser.add_argument("--test-cmd", default="",
                        help="테스트 실행 커맨드를 통째로 지정 (예: './gradlew blackboxTest'). "
                             "'{tests}' 자리표시자에 --test-classes가 치환된다. 시스템 프로퍼티는 자동 추가.")
    parser.add_argument("--test-assets-scan", default="",
                        help="scan-test-assets 산출물 경로 (기본: .bbtg/artifacts/test-assets/scan.json)")
    parser.add_argument("--allow-empty-test-selection", action="store_true",
                        help="선택된 테스트가 0건이어도 실패로 보지 않음 (기본: 실패 — '공허한 green' 방지)")
    # --- D7: 브로커(Kafka/MQ) 접속 정보 전달 ---
    parser.add_argument("--broker-url", default="",
                        help="메시지 브로커 bootstrap/접속 주소. -Dtest.broker.url 로 테스트에 전달")
    parser.add_argument("--kafka-bootstrap", default="",
                        help="Kafka bootstrap servers. -Dtest.kafka.bootstrap 으로 테스트에 전달")
    parser.add_argument("--broker-prop", action="append", default=[], metavar="KEY=VALUE",
                        help="테스트에 넘길 추가 시스템 프로퍼티 (반복 지정 가능). 예: "
                             "--broker-prop test.kafka.topic=diary.created")
    parser.add_argument("--test-timeout", type=int, default=300, help="테스트 실행 타임아웃(초)")
    parser.add_argument("--start-only", action="store_true", help="서버 기동만")
    parser.add_argument("--report-only", action="store_true", help="리포트만 생성")
    parser.add_argument("--stop-and-report", action="store_true", help="서버 종료 + 리포트")
    parser.add_argument("--max-wait", type=int, default=60, help="서버 기동 대기 시간(초)")

    args = parser.parse_args()

    broker_props = {}
    if args.broker_url:
        broker_props["test.broker.url"] = args.broker_url
    if args.kafka_bootstrap:
        broker_props["test.kafka.bootstrap"] = args.kafka_bootstrap
    for kv in args.broker_prop:
        if "=" not in kv:
            print(f"❌ --broker-prop 형식은 KEY=VALUE 입니다: {kv}")
            sys.exit(1)
        key, value = kv.split("=", 1)
        broker_props[key.strip()] = value.strip()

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
    # D5: --docker-compose를 지원한다. compose로 띄운 앱은 컨테이너를 stop 해야
    #     JaCoCo shutdown hook이 exec 파일을 쓴다 — 호스트 프로세스 SIGTERM은 소용이 없다.
    if args.stop_and_report:
        print("\n[1/2] 서버 종료")
        if args.docker_compose:
            docker_compose_stop_app(args.docker_compose, project_dir, server_dir,
                                    args.app_service, project_name=args.project_name)
        else:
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
    # D5: --docker-compose로도 "기동만" 할 수 있어야 한다. 그래야 테스트는 올바른
    #     블랙박스 태스크로 직접 돌리고 커버리지 수집만 이 스킬에 맡길 수 있다.
    if args.start_only:
        print("\n[서버 기동]")
        stop_hint = "--stop-and-report"
        if args.docker_compose:
            if check_server(health_url):
                print("  ⚠️  서버가 이미 실행 중입니다. app 서비스를 재시작합니다.")
                docker_compose_stop_app(args.docker_compose, project_dir, server_dir,
                                        args.app_service, project_name=args.project_name)
                time.sleep(3)
            docker_compose_start(args.docker_compose, project_dir, server_dir,
                                 jacoco_agent, includes_pattern, args.app_service,
                                 project_name=args.project_name)
            if not wait_for_server(health_url, args.max_wait):
                docker_compose_stop_app(args.docker_compose, project_dir, server_dir,
                                        args.app_service, project_name=args.project_name)
                sys.exit(1)
            stop_hint = (f"--stop-and-report --docker-compose {args.docker_compose} "
                         f"--app-service {args.app_service}")
            if args.project_name:
                stop_hint += f" --project-name {args.project_name}"
        else:
            proc = start_server(args.start_cmd, server_dir, jacoco_agent, includes_pattern)
            if not wait_for_server(health_url, args.max_wait):
                proc.terminate()
                sys.exit(1)
            print(f"\n  서버 PID: {proc.pid}")
        print(f"  테스트 실행 후 다음 명령으로 리포트 생성:")
        print(f"    python3 {__file__} --project-dir {project_dir} "
              f"--base-package {base_package} {stop_hint}")
        return

    # === 전체 워크플로우 ===
    if not args.test_classes:
        print("❌ --test-classes 인자가 필요합니다.")
        sys.exit(1)

    # D4: 서버를 띄우기 **전에** 테스트 태스크를 확정하고 검증한다.
    #     0건 선택이 확정된 조합이면 기동 비용을 쓰기 전에 멈춘다.
    scan = load_test_assets_scan(project_dir, args.test_assets_scan)
    invocation = resolve_test_invocation(project_dir, args.test_classes, scan,
                                         args.test_task, args.test_cmd)
    print(f"\n  테스트 태스크: {invocation.get('task_id') or invocation.get('raw_cmd')} "
          f"(출처: {invocation.get('source')})")
    for w in invocation["warnings"]:
        print(f"  ⚠️  {w}")
    if invocation["errors"] and not args.allow_empty_test_selection:
        print("\n❌ 선택된 테스트가 0건이 될 태스크입니다 — 실행을 중단합니다 (공허한 green 방지).")
        for e in invocation["errors"]:
            print(f"   - {e}")
        print("   --test-task 로 블랙박스 태스크를 지정하거나 --test-cmd 로 커맨드를 직접 지정하세요.")
        print("   (의도한 것이라면 --allow-empty-test-selection)")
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
            args.wiremock_url, invocation=invocation,
            broker_props=broker_props, timeout=args.test_timeout,
            allow_empty=args.allow_empty_test_selection,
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
