#!/usr/bin/env python3
"""run-batch-job — 배치 블랙박스 테스트 실행기 (spec §4.2).

인프라 기동(batch 프로파일 제외) → batch 이미지 빌드 → JUnit 실행(테스트가 BatchLauncher 로 배치를 N회 실행)
→ 실행별 exec 머지 → 리포트 → 누수 검사. coverage_tools 의 함수를 재사용한다 (복제 금지).
"""
from __future__ import annotations
import argparse, json, os, secrets, shutil, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    detect_build_system, load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version,
    compose_cmd, compose_dir, build_sys_props, build_test_command, parse_test_counts, generate_report, print_summary, redact_sys_props,
    redact_text, precheck_compose,
    EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK, _ACTIVE, DRAIN_TIMEOUT, RUN_ID_RE,
    normalize_project_name, valid_run_id, parallelism_props, tag_props, package_command, prepare_run_dir, run_exec_files,
    tail_lines, kill_process_group, drain_after_kill, run_test_process, build_batch_sys_props, leak_check,
    install_signal_cleanup, write_run_record, summarize_runs, merge_exec, run_step)

LAUNCH_TAIL_LINES = 200                       # spec §4.2: 실행 기록 stdout_tail 은 200줄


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
            shutil.copy2(agent, agent_dir / "jacocoagent.jar")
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
