#!/usr/bin/env python3
"""run-batch-job 셀프테스트. JDK/JaCoCo/H2 가 없는 케이스는 SKIP 으로 표시한다 (실패 아님)."""
from __future__ import annotations
import importlib.util, json, os, shutil, subprocess, sys, tempfile, time
from pathlib import Path
_SKILL = Path(__file__).resolve().parent
sys.path.insert(0, str(_SKILL.parent))
_results, _skips = [], []
def check(name, actual, expected): _results.append((name, actual == expected, actual, expected))
def skip(name, reason): _skips.append((name, reason))
spec = importlib.util.spec_from_file_location("rbj_cli", _SKILL / "cli.py"); rbj = importlib.util.module_from_spec(spec); sys.modules["rbj_cli"] = rbj; spec.loader.exec_module(rbj)
from common_lib.coverage_tools import find_jacoco_jar, find_jacoco_common_version  # noqa: E402

def _find_jdk_tool(name):
    jh = os.environ.get("JAVA_HOME", "")
    if jh and (Path(jh) / "bin" / name).exists():
        return str(Path(jh) / "bin" / name)
    return shutil.which(name)


def _javac_major(javac):
    try:
        out = subprocess.run([javac, "-version"], capture_output=True, text=True).stdout.strip() or ""
        out = out or subprocess.run([javac, "-version"], capture_output=True, text=True).stderr.strip()
        ver = out.split()[-1]
        return int(ver.split(".")[1]) if ver.startswith("1.") else int(ver.split(".")[0])
    except Exception:
        return 0


JAVAC, JAVA = _find_jdk_tool("javac"), _find_jdk_tool("java")
_JAVA_SKIP_REASON = ""
if not (JAVAC and JAVA):
    _JAVA_SKIP_REASON = "JDK 없음"
elif _javac_major(JAVAC) < 17:
    _JAVA_SKIP_REASON = "javac %d < 17 (템플릿은 record/Files.writeString 사용; JAVA_HOME 을 JDK 17+ 로 지정)" % _javac_major(JAVAC)
TEMPLATES = _SKILL.parent / "generate-batch-tests" / "templates"
SUPPORT = _SKILL / "selftest_support"

# REQ-025: compose 프로젝트명 정규화
check("REQ-025: compose 프로젝트명 정규화", rbj.normalize_project_name("My Project.X"), "my-project-x")
# REQ-025: run-id 형식 검증 (tid = T<runId><nonce4><seq4>, PARTNER_ID 등 varchar(20) 예산)
check("REQ-025: run-id 형식 검증", [rbj.valid_run_id(x) for x in ("ab12f0", "A1B2C3D4E5", "A1B2C3D4E5F", "ab-12", "", "a_b")], [True, True, False, False, False, False])
# REQ-027: 병렬도 → JUnit 설정 파라미터
check("REQ-027: 병렬도 4", rbj.parallelism_props(4), ["-Djunit.jupiter.execution.parallel.config.fixed.parallelism=4"])
check("REQ-027: 기본 2", rbj.parallelism_props(None), ["-Djunit.jupiter.execution.parallel.config.fixed.parallelism=2"])
# REQ-025: 진단 태그 기본 제외 / 패키징 명령
check("REQ-025: 기본 excludedGroups=diagnostic", rbj.tag_props(""), ["-DexcludedGroups=diagnostic"])
check("REQ-025: --include-tags → groups", rbj.tag_props("diagnostic"), ["-Dgroups=diagnostic"])
check("REQ-025: maven 패키징 명령", rbj.package_command("maven"), ["mvn", "-q", "-DskipTests", "package"])
check("REQ-025: gradle 패키징 명령", rbj.package_command("gradle"), ["./gradlew", "-q", "bootJar"])
# REQ-025: 비밀번호 마스킹 (출력용 사본만; 원본 불변)
_cmd = ["mvn", "test", "-Dtest.db.password=s3cr3t", "-Dtest.db.user=app"]
check("REQ-025: 비밀번호 마스킹", (" ".join(rbj.redact_sys_props(_cmd)), _cmd[2]), ("mvn test -Dtest.db.password=*** -Dtest.db.user=app", "-Dtest.db.password=s3cr3t"))
# REQ-030: compose 사전 검사
_d = Path(tempfile.mkdtemp())
(_d / "ok.yml").write_text("services:\n  batch:\n    image: x\n    profiles: [batch]\n    environment:\n      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n", encoding="utf-8")
(_d / "bad.yml").write_text("services:\n  batch:\n    image: x\n    environment:\n      JAVA_TOOL_OPTIONS: -javaagent:/x.jar\n", encoding="utf-8")
check("REQ-030: 정상 compose", rbj.precheck_compose(_d / "ok.yml"), [])
_bad = rbj.precheck_compose(_d / "bad.yml")
check("REQ-030: 고정 JAVA_TOOL_OPTIONS + profiles 누락 → 2건", (len(_bad), any("profiles" in b for b in _bad), any("JAVA_TOOL_OPTIONS" in b for b in _bad)), (2, True, True))
# REQ-029/045: 누수 게이트 (가짜 docker)
_fake = str(SUPPORT / "FakeDocker.sh")
os.environ["FAKE_DOCKER_LOG"] = str(Path(tempfile.mkdtemp()) / "leak-docker.log")
os.environ["FAKE_DOCKER_PS"] = "abc123\n"
check("REQ-029: 잔존 1건 → 정리 호출 + 목록", rbj.leak_check("R1", docker_cmd=(_fake,)), ["abc123"])
check("REQ-029: 정리 명령이 라벨 스코프로 호출됨", "rm -f abc123" in Path(os.environ["FAKE_DOCKER_LOG"]).read_text() if os.environ.get("FAKE_DOCKER_LOG") else True, True)
os.environ["FAKE_DOCKER_PS"] = ""
check("REQ-029: 잔존 0", rbj.leak_check("R1", docker_cmd=(_fake,)), [])
check("REQ-045: 시그널 핸들러 설치 시 정리 함수 등록", callable(rbj.install_signal_cleanup("R1", docker_cmd=(_fake,))), True)
# REQ-031: summary 집계 (구간 샘플)
_rd = Path(tempfile.mkdtemp())
for i, (s, e) in enumerate([(0, 10), (2, 8), (3, 12), (20, 25)]):
    rbj.write_run_record(_rd, "T%d" % i, ["--spring.batch.job.name=j"], 0, "2026-10-17T00:00:%02dZ" % s, "2026-10-17T00:00:%02dZ" % e, "", 10, "c")
_sum = rbj.summarize_runs(_rd)
check("REQ-031: runs/max_concurrency", (_sum["runs"], _sum["max_concurrency"]), (4, 3))
check("REQ-031: summary 키", {"runs", "total_seconds", "avg_seconds", "max_concurrency"} <= set(_sum), True)
# REQ-051: --no-coverage 커맨드 조립
_props = rbj.build_batch_sys_props(run_id="R1", compose_file="docker/docker-compose.yml", project_name="p", jacoco_opts="", no_coverage=True)
check("REQ-051: no-coverage 시 jacoco-opts 빈 문자열", any(p == "-Dtest.batch.jacoco-opts=" for p in _props), True)
check("REQ-051: launch-argv JSON", any(p.startswith("-Dtest.batch.launch-argv=[") for p in _props), True)
# REQ-025: exec 0개 → 실패 반환
check("REQ-025: exec 0개", rbj.merge_exec([], _rd / "out.exec", Path("/nonexistent.jar")), 0)

if _JAVA_SKIP_REASON:
    skip("REQ-052/028/026/046/047/039", _JAVA_SKIP_REASON)
else:
    _cls = Path(tempfile.mkdtemp())
    for t in ("BatchLauncher.java", "BatchMeta.java"):
        (_cls / t).write_text((TEMPLATES / t).read_text(encoding="utf-8").replace("package ${PACKAGE};", ""), encoding="utf-8")
    r = subprocess.run([JAVAC, "-d", str(_cls), str(_cls / "BatchLauncher.java"), str(_cls / "BatchMeta.java")], capture_output=True, text=True)
    check("REQ-052: 템플릿 컴파일", r.returncode, 0)
    if r.returncode != 0:
        print("  ❌ 템플릿 컴파일 실패 — 이후 Java 케이스를 중단합니다\n%s" % r.stderr)
        sys.exit(1)
    argv = json.dumps(["docker", "compose", "-f", "/tmp/my dir/docker-compose.yml", "-p", "p1", "run", "--rm"])
    r = subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + argv, "-Dtest.batch.jacoco-opts=-javaagent:/j.jar=destfile=/o/batch-${TID}.exec",
                        "-cp", str(_cls), "BatchLauncher", "--dry-run", "T9", "--spring.batch.job.name=j", "k=v"], capture_output=True, text=True)
    toks = r.stdout.split("\n")
    check("REQ-052: 공백 포함 compose 경로 보존", "/tmp/my dir/docker-compose.yml" in toks, True)
    check("REQ-052: --name/--label/-e 가 run 뒤", toks.index("--name") > toks.index("run") and toks[toks.index("--name") + 1] == "bbtg-R1-T9" and "bbtg.run=R1" in toks and "JAVA_TOOL_OPTIONS=-javaagent:/j.jar=destfile=/o/batch-T9.exec" in toks, True)
    check("REQ-052: 앱 인자가 batch 뒤", toks[toks.index("batch") + 1:toks.index("batch") + 3], ["--spring.batch.job.name=j", "k=v"])
    # REQ-052: 대용량 stdout 드레인 (NoisyMain 이 64KB×50 출력)
    subprocess.run([JAVAC, "-d", str(_cls), str(SUPPORT / "NoisyMain.java")], check=True)
    noisy_argv = json.dumps([JAVA, "-cp", str(_cls), "NoisyMain"])          # 가짜 "docker" — 토큰 뒤에 붙는 --name… 은 NoisyMain 이 무시
    _runs = Path(tempfile.mkdtemp())
    r = subprocess.run([JAVA, "-Dtest.batch.launch-argv=" + noisy_argv, "-Dtest.batch.run-dir=" + str(_runs), "-cp", str(_cls), "BatchLauncher", "--launch", "T1", "60"], capture_output=True, text=True, timeout=120)
    check("REQ-052: 대용량 stdout 드레인 — 교착 없이 종료", "EXIT=0" in r.stdout, True)
    _rec = json.loads((_runs / "T1.json").read_text(encoding="utf-8")) if (_runs / "T1.json").exists() else {}
    check("REQ-031: BatchLauncher 실행 기록 JSON 키", set(_rec), {"tid", "args", "exit_code", "started_at", "ended_at", "stdout_tail", "exec_bytes", "container", "state"})
    check("REQ-031: Java 기록을 summarize_runs 가 집계", rbj.summarize_runs(_runs)["runs"] if _rec else -1, 1)
    # REQ-028: 타임아웃 → 가짜 docker 로 rm -f 호출 검증
    subprocess.run([JAVAC, "-d", str(_cls), str(SUPPORT / "SlowMain.java")], check=True)
    slow_argv = json.dumps([JAVA, "-cp", str(_cls), "SlowMain"])
    os.environ["FAKE_DOCKER_LOG"] = str(_cls / "docker.log")
    r = subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + slow_argv, "-Dtest.batch.docker-bin=" + _fake, "-cp", str(_cls), "BatchLauncher", "--launch", "T2", "1"], capture_output=True, text=True, timeout=60)
    check("REQ-028: 타임아웃 AssertionError", "batch timeout" in r.stderr, True)
    check("REQ-028: docker rm -f <name> 호출", "rm -f bbtg-R1-T2" in (_cls / "docker.log").read_text(), True)
    # REQ-026: exec 머지 (JaCoCo agent/cli 가 로컬 캐시에 있을 때만)
    ver = find_jacoco_common_version(); agent = find_jacoco_jar("org.jacoco.agent", ver); cli = find_jacoco_jar("org.jacoco.cli", ver)
    if not (agent and cli):
        skip("REQ-026", "JaCoCo agent/cli jar 없음 (~/.m2 / ~/.gradle)")
    else:
        execs = []
        for i in range(3):
            dest = _cls / ("batch-T%d.exec" % i)
            subprocess.run([JAVA, "-javaagent:%s=destfile=%s,append=false" % (agent, dest), "-cp", str(_cls), "SlowMain", "0"], capture_output=True, timeout=60)
            execs.append(dest)
        check("REQ-026: 실행별 exec 3개", all(p.exists() and p.stat().st_size > 0 for p in execs), True)
        check("REQ-026: 머지 1개", rbj.merge_exec(execs, _cls / "merged.exec", cli), 3)
        check("REQ-026: 머지 파일 존재", (_cls / "merged.exec").exists(), True)
    # REQ-046/047: BatchMeta — H2 jar 가 있을 때만
    def _vkey(p):
        return [int(x) if x.isdigit() else 0 for x in p.parent.name.replace("-", ".").split(".")]
    _h2s = sorted(Path.home().glob(".m2/repository/com/h2database/h2/*/h2-*.jar"), key=_vkey)
    h2 = next((j for j in reversed(_h2s) if "sources" not in j.name), None)
    if not h2:
        skip("REQ-046/047", "H2 jar 없음 (~/.m2)")
    else:
        subprocess.run([JAVAC, "-cp", "%s:%s" % (_cls, h2), "-d", str(_cls), str(SUPPORT / "MetaProbe.java")], check=True)
        r = subprocess.run([JAVA, "-cp", "%s:%s" % (_cls, h2), "MetaProbe"], capture_output=True, text=True, timeout=60)
        check("REQ-046: 식별 중복 즉시 실패", "DUP:식별 중복" in r.stdout and "DUP_MS<1000" in r.stdout, True)
        check("REQ-047: 5.x 스키마 1건 식별", "V5:OK" in r.stdout, True)
        check("REQ-047: 6.x 합성 스키마 1건 식별", "V6:OK" in r.stdout, True)
        check("REQ-039: 0건 → 메타 미기록 (polling 후)", "NONE:메타 미기록" in r.stdout, True)
        check("REQ-047: 메타 스키마 부재 → 메타 미기록", "EMPTY:메타 미기록" in r.stdout, True)

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed: print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
for name, reason in _skips: print("  ⏭  SKIP %s — %s" % (name, reason))
print("run-batch-job selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
sys.exit(0 if ok == total else 1)
