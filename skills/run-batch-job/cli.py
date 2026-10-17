#!/usr/bin/env python3
"""run-batch-job — 배치 블랙박스 테스트 실행기 (spec §4.2).

인프라 기동(batch 프로파일 제외) → batch 이미지 빌드 → JUnit 실행(테스트가 BatchLauncher 로 배치를 N회 실행)
→ 실행별 exec 머지 → 리포트 → 누수 검사. coverage_tools 의 함수를 재사용한다 (복제 금지).
"""
from __future__ import annotations
import argparse, atexit, json, os, re, secrets, shutil, signal, subprocess, sys, time
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    detect_build_system, load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version,
    compose_cmd, compose_dir, build_sys_props, build_test_command, parse_test_counts, generate_report, print_summary, redact_sys_props,
    redact_text)

EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK = 0, 1, 3, 4
LAUNCH_TAIL_LINES = 200                       # spec §4.2: 실행 기록 stdout_tail 은 200줄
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


def package_command(build: str) -> list:
    """compose build 전에 Dockerfile 이 COPY 할 실행 가능 jar 를 만드는 명령 (Maven: repackage 포함, Gradle: bootJar)."""
    if build == "gradle":
        return ["./gradlew", "-q", "bootJar"]
    return ["mvn", "-q", "-DskipTests", "package"]


def precheck_compose(compose_path: Path, docker_cmd=("docker",)) -> list:
    """`docker compose -f <file> config --no-interpolate --format json` 결과로 batch 서비스를 검사한다 (spec §4.2 동작 1).

    정규식이 아니라 compose 가 정규화한 모델을 보므로 들여쓰기·flow/block 리스트·map/list 형 environment 와 무관하다.
    --no-interpolate 로 `${JAVA_TOOL_OPTIONS:-}` 치환식을 원문 그대로 받는다.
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
    svc = (cfg.get("services") or {}).get("batch")
    if svc is None:
        return ["compose 에 batch 서비스가 없습니다: %s" % compose_path]
    errs = []
    if "batch" not in (svc.get("profiles") or []):
        errs.append("batch 서비스에 profiles: [batch] 가 없습니다 — up 시 기동되어 버립니다")
    env = svc.get("environment") or {}
    if isinstance(env, list):
        env = dict(e.split("=", 1) if "=" in e else (e, None) for e in env)
    jt = env.get("JAVA_TOOL_OPTIONS")
    if not (isinstance(jt, str) and jt.strip().startswith("${JAVA_TOOL_OPTIONS")):
        errs.append("batch 서비스 JAVA_TOOL_OPTIONS 는 ${JAVA_TOOL_OPTIONS:-} 치환이어야 합니다 (BatchLauncher 가 -e 로 주입)")
    return errs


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


def run_test_process(cmd: list, cwd: Path, timeout: int, run_id: str, docker_cmd=("docker",), drain_timeout: int = DRAIN_TIMEOUT):
    """테스트 프로세스를 새 세션(프로세스 그룹)으로 실행한다. 타임아웃이면 그룹 kill → 유계 출력 회수 → 누수 정리 후 timed_out=True.
    Returns: (returncode, stdout, stderr, timed_out, leaked)"""
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    _ACTIVE["proc"] = proc
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err, False, []
    except subprocess.TimeoutExpired:
        kill_process_group(proc)
        out, err = drain_after_kill(proc, drain_timeout)
        return proc.returncode, out, err, True, leak_check(run_id, docker_cmd)
    finally:
        _ACTIVE["proc"] = None


def build_batch_sys_props(run_id, compose_file, project_name, jacoco_opts, no_coverage) -> list:
    argv = ["docker", "compose", "-f", compose_file, "-p", project_name, "run", "--rm"]
    return ["-Dtest.run.id=%s" % run_id, "-Dtest.batch.launcher=docker",
            "-Dtest.batch.launch-argv=%s" % json.dumps(argv, ensure_ascii=False),   # 비ASCII 경로를 그대로 (BatchLauncher 는 \uXXXX 도 해석)
            "-Dtest.batch.jacoco-opts=%s" % ("" if no_coverage else jacoco_opts)]


def leak_check(run_id: str, docker_cmd=("docker",)) -> list:
    ps = subprocess.run(list(docker_cmd) + ["ps", "-aq", "--filter", "label=bbtg.run=%s" % run_id], capture_output=True, text=True)
    ids = ps.stdout.split()
    if ids:
        subprocess.run(list(docker_cmd) + ["rm", "-f"] + ids, capture_output=True)
    return ids


def install_signal_cleanup(run_id: str, docker_cmd=("docker",)):
    def _cleanup(signum=None, frame=None):
        kill_process_group(_ACTIVE["proc"])          # 먼저 테스트 프로세스 그룹을 죽여 새 컨테이너가 더 생기지 않게 한 뒤
        leaked = leak_check(run_id, docker_cmd)       # 라벨 범위로 남은 컨테이너를 정리한다
        if signum is not None:
            print("\n⚠️  시그널 %s — bbtg.run=%s 컨테이너 %d개 정리 후 종료" % (signum, run_id, len(leaked)), file=sys.stderr)
            sys.exit(128 + int(signum))
        return leaked
    signal.signal(signal.SIGINT, _cleanup)
    signal.signal(signal.SIGTERM, _cleanup)
    atexit.register(lambda: leak_check(run_id, docker_cmd))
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


def main():
    ap = argparse.ArgumentParser(description="배치 블랙박스 테스트 실행 + 커버리지")
    ap.add_argument("--project-dir", required=True); ap.add_argument("--docker-compose", required=True); ap.add_argument("--project-name", default="")
    ap.add_argument("--test-classes", default=""); ap.add_argument("--test-task", default=""); ap.add_argument("--test-cmd", default="")
    ap.add_argument("--base-package", default=""); ap.add_argument("--db-url", default=""); ap.add_argument("--db-user", default=""); ap.add_argument("--db-password", default="")
    ap.add_argument("--wiremock-url", default=""); ap.add_argument("--batch-parallelism", type=int, default=None); ap.add_argument("--run-id", default="")
    ap.add_argument("--no-coverage", action="store_true"); ap.add_argument("--include-tags", default="")
    ap.add_argument("--launch", action="store_true", help="배치 1회 실행: --launch -- <args>"); ap.add_argument("--server-dir", default=""); ap.add_argument("--test-timeout", type=int, default=1800)
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 mvn package/gradle bootJar 를 생략 (jar 가 이미 최신일 때)")
    ap.add_argument("launch_args", nargs="*")
    a = ap.parse_args()
    project_dir = Path(a.project_dir).resolve()
    if a.run_id and not valid_run_id(a.run_id):
        print("❌ --run-id 는 영숫자 1~10자여야 합니다 (받은 값: %r). tid = T<runId><nonce 4><seq 4> 이고 생성 테스트가 "
              "'P'+tid 를 업무 키(예: PARTNER_ID varchar(20))로 쓰므로 runId 가 10자를 넘으면 키 길이를 초과합니다" % a.run_id)
        sys.exit(EXIT_PRECHECK)
    run_id = a.run_id or secrets.token_hex(3)
    project_name = normalize_project_name(a.project_name or ("bbtg-" + project_dir.name))
    compose_path = project_dir / a.docker_compose
    errs = precheck_compose(compose_path)                  # docker compose config 기반 (docker 미가용도 EXIT_PRECHECK)
    if errs:
        for e in errs: print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    install_signal_cleanup(run_id)
    cdir = compose_dir(a.docker_compose, project_dir)
    base = compose_cmd(a.docker_compose, project_name)
    run_dir = prepare_run_dir(project_dir / ".bbtg/artifacts/batch-runs" / run_id, a.launch)
    if a.launch:
        cmd = base + ["run", "--rm", "--name", "bbtg-%s-launch" % run_id, "--label", "bbtg.run=" + run_id, "batch"] + a.launch_args
        t0 = datetime.now(timezone.utc).isoformat()
        rc, out, err, timed_out, _leaked = run_test_process(cmd, project_dir, a.test_timeout, run_id)
        tail = tail_lines(out, LAUNCH_TAIL_LINES)
        write_run_record(run_dir, "launch", a.launch_args, -1 if timed_out else rc, t0, datetime.now(timezone.utc).isoformat(), tail, 0, "bbtg-%s-launch" % run_id)
        print(redact_text(tail))
        if err.strip():
            print(redact_text(tail_lines(err, 40)), file=sys.stderr)
        if timed_out:
            print("❌ 배치 실행 타임아웃 (%ds) — 프로세스 그룹 종료·컨테이너 정리 후 실패" % a.test_timeout)
            sys.exit(EXIT_TESTS)
        sys.exit(rc)
    build = detect_build_system(project_dir)
    server_dir = project_dir / (a.server_dir or ("build/server" if build == "gradle" else "target/server")); server_dir.mkdir(parents=True, exist_ok=True)
    jacoco_opts = ""
    if not a.no_coverage:
        ver = find_jacoco_common_version(); agent = find_jacoco_jar("org.jacoco.agent", ver); cli = find_jacoco_jar("org.jacoco.cli", ver)
        if not (agent and cli):
            print("❌ JaCoCo agent/cli JAR 을 찾을 수 없습니다 (server-coverage 와 동일한 안내 참조)"); sys.exit(EXIT_PRECHECK)
        agent_dir = cdir / "jacoco-agent"; agent_dir.mkdir(exist_ok=True)
        if not (agent_dir / "jacocoagent.jar").exists():
            import shutil; shutil.copy2(agent, agent_dir / "jacocoagent.jar")
        out_dir = cdir / "jacoco-output"; out_dir.mkdir(exist_ok=True)
        for old in run_exec_files(out_dir, run_id): old.unlink()          # 이 run-id 의 잔재만 (다른 실행의 exec 는 건드리지 않는다)
        jacoco_opts = "-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec,append=false,includes=%s.*" % a.base_package
    # 비용이 큰 단계(compose up/package/build) 전에 검증 — Gradle --include-tags 거부, 테스트 선택 오류는 여기서 fail-fast
    scan = load_test_assets_scan(project_dir)
    invocation = resolve_test_invocation(project_dir, a.test_classes, scan, test_task=a.test_task, test_cmd=a.test_cmd)
    if invocation["errors"]:
        for e in invocation["errors"]:
            print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    props = build_sys_props("", a.db_url, a.db_user, a.db_password, a.wiremock_url, {}) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, a.docker_compose, project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % (project_dir / ".bbtg/artifacts/batch-runs" / run_id), "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + tag_props(a.include_tags, build)
    run_step(base + ["up", "-d"], project_dir, "인프라 기동(compose up)")                         # 인프라 (profiles 밖의 batch 는 뜨지 않음)
    if not a.skip_package:                                                                       # Dockerfile 이 COPY 할 jar 를 먼저 만든다 (E2E 스크래치에는 target/ 이 없다)
        pk = package_command(build)
        print("  패키징: %s" % " ".join(pk))
        run_step(pk, project_dir, "패키징", env={**os.environ, "MAVEN_OPTS": os.environ.get("MAVEN_OPTS", "")})
    run_step(base + ["build", "batch"], project_dir, "batch 이미지 빌드")
    cmd = build_test_command(project_dir, invocation, a.test_classes, props)
    print("  테스트 실행: %s" % " ".join(redact_sys_props(cmd)))
    rc, out, err, timed_out, leaked_on_timeout = run_test_process(cmd, project_dir, a.test_timeout, run_id)
    print(redact_text(out[-6000:])); print(redact_text(err[-2000:]), file=sys.stderr)
    if timed_out:
        print("❌ 테스트 타임아웃 (%ds) — 프로세스 그룹 종료, bbtg.run=%s 컨테이너 %d개 정리" % (a.test_timeout, run_id, len(leaked_on_timeout)))
        sys.exit(EXIT_TESTS)
    ran, failures, errors, skipped = parse_test_counts(out + err, project_dir, invocation)   # 4-튜플 (coverage_tools 계약)
    summary = summarize_runs(run_dir) if any(run_dir.glob("*.json")) else {"runs": 0}
    print("  배치 실행 %d회, summary=%s" % (summary.get("runs", 0), json.dumps(summary)))
    exit_code = EXIT_OK
    if ran is None:
        print("❌ 테스트 결과를 파싱할 수 없습니다 (surefire 요약/Gradle XML 없음) — 실행 로그를 확인하세요"); exit_code = EXIT_TESTS
    elif ran == 0:
        print("❌ 실행 건수 0 — 공허한 green 방지: 테스트가 선택되지 않았습니다 (클래스명/태스크 확인)"); exit_code = EXIT_TESTS
    elif rc != 0 or failures + errors:
        print("❌ 테스트 실패 (failures=%d errors=%d / %d)" % (failures, errors, ran)); exit_code = EXIT_TESTS
    if not a.no_coverage and exit_code == EXIT_OK:
        merged = merge_exec(run_exec_files(cdir / "jacoco-output", run_id), server_dir / "server-coverage.exec", cli)
        if merged == 0:
            print("❌ 배치 미실행 — 머지할 exec 가 없습니다 (테스트가 BatchLauncher 를 거치지 않았거나 JAVA_TOOL_OPTIONS 주입 실패)"); exit_code = EXIT_TESTS
        else:
            summary_cov = generate_report(project_dir, server_dir, cli, a.base_package)
            if summary_cov:
                print_summary(summary_cov, a.base_package)
            else:
                print("❌ 커버리지 리포트 생성 실패 (classes 디렉터리 없음 또는 jacoco report 오류) — 커버리지 게이트를 통과로 보지 않습니다"); exit_code = EXIT_TESTS
    leaked = leak_check(run_id)
    if leaked:
        print("❌ 누수 검출: bbtg.run=%s 컨테이너 %d개 잔존 → 정리함. 테스트의 타임아웃/정리 경로를 확인하세요" % (run_id, len(leaked)))
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
    else:
        print("  ✅ 누수 0 (label=bbtg.run=%s)" % run_id)
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
