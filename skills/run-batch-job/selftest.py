#!/usr/bin/env python3
"""run-batch-job 셀프테스트. JDK/JaCoCo/H2 가 없는 케이스는 SKIP 으로 표시한다 (실패 아님)."""
from __future__ import annotations
import importlib.util, json, os, shutil, signal, subprocess, sys, tempfile, time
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
# REQ-030/H4: compose 사전 검사 — `docker compose config --no-interpolate --format json` 모델 기반 (가짜 docker 가 JSON 을 돌려준다)
_fake = str(SUPPORT / "FakeDocker.sh")
_d = Path(tempfile.mkdtemp())


def _cfg(batch_svc):
    f = _d / ("cfg-%d.json" % len(list(_d.glob("cfg-*.json"))))
    f.write_text(json.dumps({"name": "p", "services": {"db": {"image": "mysql"}, **({"batch": batch_svc} if batch_svc is not None else {})}}), encoding="utf-8")
    os.environ["FAKE_COMPOSE_JSON"] = str(f)
    return rbj.precheck_compose(_d / "c.yml", docker_cmd=(_fake,))


check("REQ-030: H4 map env + profiles [batch] 통과", _cfg({"image": "x", "profiles": ["batch"], "environment": {"JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}"}}), [])
check("REQ-030: H4 list env(- JAVA_TOOL_OPTIONS=${…}) 통과", _cfg({"image": "x", "profiles": ["batch"], "environment": ["FOO=1", "JAVA_TOOL_OPTIONS=${JAVA_TOOL_OPTIONS:-}"]}), [])
_bad = _cfg({"image": "x", "environment": {"JAVA_TOOL_OPTIONS": "-javaagent:/x.jar"}})
check("REQ-030: 고정 JAVA_TOOL_OPTIONS + profiles 누락 → 2건", (len(_bad), any("profiles" in b for b in _bad), any("JAVA_TOOL_OPTIONS" in b for b in _bad)), (2, True, True))
check("REQ-030: H4 하드코딩 JAVA_TOOL_OPTIONS(list) 거부", any("JAVA_TOOL_OPTIONS" in b for b in _cfg({"image": "x", "profiles": ["batch"], "environment": ["JAVA_TOOL_OPTIONS=-javaagent:/x.jar"]})), True)
check("REQ-030: H4 batch 서비스 없음", any("batch 서비스가 없습니다" in b for b in _cfg(None)), True)
os.environ["FAKE_COMPOSE_JSON"] = str(_d / "missing.json")
check("REQ-030: H4 compose config 실패 → 사유", any("docker compose config 실패" in b for b in rbj.precheck_compose(_d / "c.yml", docker_cmd=(_fake,))), True)
check("REQ-030: H4 docker 미가용 → 명확한 메시지", any("Docker 와 compose v2 가 필요" in b for b in rbj.precheck_compose(_d / "c.yml", docker_cmd=(str(_d / "no-such-docker"),))), True)
# 실제 docker compose 가 있으면 리뷰에서 거짓 거부됐던 YAML 변형 4종을 실제 config 로 확인한다
_VARIANTS = {
    "flow+quoted": 'services:\n  db:\n    image: mysql\n  batch:\n    image: x\n    profiles: ["batch"]\n    environment:\n      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n',
    "block list + list env": 'services:\n  batch:\n    image: x\n    profiles:\n      - batch\n    environment:\n      - JAVA_TOOL_OPTIONS=${JAVA_TOOL_OPTIONS:-}\n',
    "4-space indent": 'services:\n    batch:\n        image: x\n        profiles: [batch]\n        environment:\n            JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n',
    "hardcoded": 'services:\n  batch:\n    image: x\n    profiles: [batch]\n    environment:\n      JAVA_TOOL_OPTIONS: -javaagent:/x.jar\n',
}
_has_compose = shutil.which("docker") and subprocess.run(["docker", "compose", "version"], capture_output=True).returncode == 0
if not _has_compose:
    skip("REQ-030: H4 실제 compose YAML 변형", "docker compose 없음")
else:
    _res = {}
    for _k, _v in _VARIANTS.items():
        _f = _d / ("%s.yml" % _k.replace(" ", "_").replace("+", "_"))
        _f.write_text(_v, encoding="utf-8")
        _res[_k] = rbj.precheck_compose(_f)
    check("REQ-030: H4 실제 compose — flow·block·4칸 들여쓰기·list env 통과, 하드코딩 거부",
          {k: (v == []) for k, v in _res.items()}, {"flow+quoted": True, "block list + list env": True, "4-space indent": True, "hardcoded": False})
# REQ-029/045: 누수 게이트 (가짜 docker)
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
_KO_COMPOSE = "/tmp/배치 테스트/docker-compose.yml"
_ko_props = rbj.build_batch_sys_props(run_id="R1", compose_file=_KO_COMPOSE, project_name="p", jacoco_opts="", no_coverage=True)
_ko_argv = [p for p in _ko_props if p.startswith("-Dtest.batch.launch-argv=")][0].split("=", 1)[1]
check("REQ-052: C5 비ASCII compose 경로를 \\u 이스케이프 없이 그대로 전달", (_KO_COMPOSE in _ko_argv, "\\u" in _ko_argv, json.loads(_ko_argv)[3]), (True, False, _KO_COMPOSE))
# D2: invocation 시작 시 batch-runs/<run_id>/ 비움 (--launch 는 비우지 않음)
_rd2 = Path(tempfile.mkdtemp()) / "R2"
_rd2.mkdir()
(_rd2 / "old.json").write_text("{}", encoding="utf-8")
rbj.prepare_run_dir(_rd2, launch_mode=True)
check("REQ-031: D2 --launch 모드는 기존 기록 보존", (_rd2 / "old.json").exists(), True)
rbj.prepare_run_dir(_rd2, launch_mode=False)
check("REQ-031: D2 커버리지 모드는 run_dir 비움", (_rd2.exists(), list(_rd2.iterdir())), (True, []))
# H6: exec 삭제·머지는 이 run-id 의 batch-T<runId><nonce4><seq4>.exec 만
_od = Path(tempfile.mkdtemp())
for _n in ("batch-TR1AB120001.exec", "batch-TR1ZZ990002.exec", "batch-TR12AB120001.exec", "batch-TX9AB120001.exec", "batch-.exec", "server.exec"):
    (_od / _n).write_bytes(b"x")
check("REQ-026: H6 run-id 범위 exec 선택", [p.name for p in rbj.run_exec_files(_od, "R1")], ["batch-TR1AB120001.exec", "batch-TR1ZZ990002.exec"])
# H7/D5: 실행 기록 stdout_tail·args 비밀 마스킹
_rd3 = Path(tempfile.mkdtemp())
rbj.write_run_record(_rd3, "T1", ["--spring.datasource.password=-Dx", "-Dtest.db.password=pw", "partnerId=P1"], 0, "2026-10-17T00:00:00Z", "2026-10-17T00:00:01Z",
                     "url=jdbc:mysql://h/d?user=a&password=hunter2 -Dtest.db.password=pw", 0, "c")
_rec3 = json.loads((_rd3 / "T1.json").read_text(encoding="utf-8"))
check("REQ-031: H7 기록 stdout_tail 마스킹", ("hunter2" in _rec3["stdout_tail"], "password=***" in _rec3["stdout_tail"]), (False, True))
check("REQ-031: H7 기록 args 의 -D 비밀값 마스킹", _rec3["args"][1:], ["-Dtest.db.password=***", "partnerId=P1"])
check("REQ-051: D4 tail_lines 200줄", rbj.tail_lines("\n".join("l%d" % i for i in range(250)), 200).splitlines()[0], "l50")
# D3: 테스트 프로세스는 새 프로세스 그룹 — 타임아웃이면 손자 프로세스까지 그룹 kill → leak_check → timed_out
_pidf = Path(tempfile.mkdtemp()) / "child.pid"
os.environ["FAKE_DOCKER_LOG"] = str(Path(tempfile.mkdtemp()) / "d3-docker.log")
os.environ["FAKE_DOCKER_PS"] = ""
_t0 = time.time()
_rc, _o, _e, _to, _lk = rbj.run_test_process(["bash", "-c", "sleep 30 & echo $! > %s; wait" % _pidf], Path("."), 1, "R3", docker_cmd=(_fake,))
_child = int(_pidf.read_text().strip()) if _pidf.exists() else -1
time.sleep(0.3)
try:
    os.kill(_child, 0)
    _child_alive = True
except (ProcessLookupError, ValueError):
    _child_alive = False
except PermissionError:
    _child_alive = True
check("REQ-045: D3 타임아웃 → timed_out + 그룹 kill(손자 sleep 종료)", (_to, _child_alive, time.time() - _t0 < 20), (True, False, True))
check("REQ-045: D3 타임아웃 후 leak_check(라벨 범위) 호출", "ps -aq --filter label=bbtg.run=R3" in Path(os.environ["FAKE_DOCKER_LOG"]).read_text(), True)
# C10: 그룹 밖(새 세션) 손자가 파이프를 쥐어도 타임아웃 경로의 출력 회수가 유계 시간 안에 끝난다
_opf = Path(tempfile.mkdtemp()) / "orphan.pid"
_orphan_py = ("import subprocess, sys, time; p = subprocess.Popen(['sleep', '60'], start_new_session=True); "
              "open(sys.argv[1], 'w').write(str(p.pid)); print('started', flush=True); time.sleep(60)")
_t0 = time.time()
_rc10 = rbj.run_test_process([sys.executable, "-c", _orphan_py, str(_opf)], Path("."), 2, "R3", docker_cmd=(_fake,), drain_timeout=1)
_el10 = time.time() - _t0
if _opf.exists():
    try:
        os.kill(int(_opf.read_text().strip()), signal.SIGKILL)
    except (ProcessLookupError, ValueError):
        pass
check("REQ-045: C10 파이프를 쥔 그룹 밖 자식이 있어도 타임아웃 회수가 유계(<15s) + timed_out + 경고",
      (_rc10[3], _el10 < 15, "출력 회수 중단" in _rc10[2]), (True, True, True))
_ok = rbj.run_test_process(["bash", "-c", "echo hi; exit 3"], Path("."), 10, "R3", docker_cmd=(_fake,))
check("REQ-025: D3 정상 종료 exit code·stdout 전달", (_ok[0], _ok[1].strip(), _ok[3]), (3, "hi", False))
_cl = rbj.install_signal_cleanup("R4", docker_cmd=(_fake,))
_sp = subprocess.Popen(["sleep", "30"], start_new_session=True)
rbj._ACTIVE["proc"] = _sp
open(os.environ["FAKE_DOCKER_LOG"], "w").close()
try:
    _cl(signal.SIGTERM, None)
    _exit = None
except SystemExit as _se:
    _exit = _se.code
rbj._ACTIVE["proc"] = None
check("REQ-045: D3 시그널 → 프로세스 그룹 kill 후 leak_check, exit 128+n",
      (_sp.poll() is not None, "label=bbtg.run=R4" in Path(os.environ["FAKE_DOCKER_LOG"]).read_text(), _exit), (True, True, 128 + int(signal.SIGTERM)))
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
# D4: --launch 모드 (PATH 앞의 가짜 docker) — exit code 전파, launch.json 1건, stdout_tail 200줄·마스킹
_bin = Path(tempfile.mkdtemp())
(_bin / "docker").symlink_to(_fake)
_proj = Path(tempfile.mkdtemp())
(_proj / "docker").mkdir()
(_proj / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
_cfgf = _proj / "cfg.json"
_cfgf.write_text(json.dumps({"services": {"batch": {"profiles": ["batch"], "environment": {"JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}"}}}}), encoding="utf-8")
_env = dict(os.environ, PATH=str(_bin) + os.pathsep + os.environ["PATH"], FAKE_COMPOSE_JSON=str(_cfgf), FAKE_RUN_LINES="250", FAKE_RUN_EXIT="3")
_lp = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(_proj), "--docker-compose", "docker/docker-compose.yml",
                      "--run-id", "R7", "--launch", "--", "--spring.batch.job.name=j"], capture_output=True, text=True, env=_env, timeout=60)
_ldir = _proj / ".bbtg/artifacts/batch-runs/R7"
_lrec = json.loads((_ldir / "launch.json").read_text(encoding="utf-8")) if (_ldir / "launch.json").exists() else {}
check("REQ-051: D4 --launch exit code 전파 + launch.json 1건", (_lp.returncode, sorted(p.name for p in _ldir.glob("*.json")) if _ldir.exists() else []), (3, ["launch.json"]))
check("REQ-051: D4 --launch stdout_tail 200줄", (len(_lrec.get("stdout_tail", "").splitlines()), _lrec.get("stdout_tail", "").splitlines()[:1]), (200, ["line 51 password=***"]))
check("REQ-051: H7 --launch 출력 마스킹", ("hunter2" in _lp.stdout, "password=***" in _lp.stdout), (False, True))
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
    # C5: 비ASCII compose 경로 — run-batch-job 이 조립한 그대로(UTF-8) 와 \uXXXX 이스케이프 형식 모두 --dry-run 왕복 보존
    _utf8 = ["-Dsun.stdout.encoding=UTF-8", "-Dfile.encoding=UTF-8"]
    for _label, _argv_json in (("UTF-8 그대로", _ko_argv), ("\\uXXXX 이스케이프", json.dumps(json.loads(_ko_argv)))):
        r = subprocess.run([JAVA] + _utf8 + ["-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + _argv_json, "-cp", str(_cls), "BatchLauncher", "--dry-run", "T9", "x=1"],
                           capture_output=True, timeout=60)
        check("REQ-052: C5 비ASCII compose 경로 --dry-run 왕복 (%s)" % _label, _KO_COMPOSE in r.stdout.decode("utf-8", "replace").split("\n"), True)
    check("REQ-052: C5 parseJsonArray 제어 이스케이프(\\t) 해석", "a\tb" in subprocess.run(
        [JAVA, "-Dtest.batch.launch-argv=" + json.dumps(["a\tb"]), "-cp", str(_cls), "BatchLauncher", "--dry-run", "T9"], capture_output=True, text=True).stdout.split("\n"), True)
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
    _timeout_stderr = r.stderr
    check("REQ-028: 타임아웃 AssertionError", "batch timeout" in r.stderr, True)
    check("REQ-028: docker rm -f <name> 호출", "rm -f bbtg-R1-T2" in (_cls / "docker.log").read_text(), True)
    # C1: JVM_NONCE 는 JVM 마다 난수 — 같은 run-id 로 띄운 두 JVM 의 첫 tid 가 다르다 (길이 고정)
    _tids = [subprocess.run([JAVA, "-Dtest.run.id=R1", "-cp", str(_cls), "BatchLauncher", "--next-tid"], capture_output=True, text=True).stdout.strip() for _ in range(2)]
    check("REQ-046: C1 두 JVM 의 첫 tid 가 다름 + 길이 1+runId+4+4", (_tids[0] != _tids[1], [len(t) for t in _tids], all(t.startswith("TR1") and t.endswith("0001") for t in _tids)),
          (True, [11, 11], True))
    # H5: rm 실패 시 "(container … rm failed)" + suppressed
    os.environ["FAKE_DOCKER_RM_EXIT"] = "1"
    r = subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + slow_argv, "-Dtest.batch.docker-bin=" + _fake, "-cp", str(_cls), "BatchLauncher", "--launch", "T4", "1"], capture_output=True, text=True, timeout=60)
    os.environ.pop("FAKE_DOCKER_RM_EXIT")
    check("REQ-028: H5 rm 실패 → 'rm failed' 메시지 + Suppressed", ("container bbtg-R1-T4 rm failed" in r.stderr, "Suppressed" in r.stderr and "exit 1" in r.stderr), (True, True))
    check("REQ-028: H5 rm 성공 → 'removed' 메시지", "container bbtg-R1-T2 removed" in _timeout_stderr, True)
    # C2: launch 대기 중 인터럽트 → finally 에서 destroyForcibly + docker rm -f
    subprocess.run([JAVAC, "-cp", str(_cls), "-d", str(_cls), str(SUPPORT / "InterruptProbe.java")], check=True)
    os.environ["FAKE_DOCKER_LOG"] = str(_cls / "docker-int.log")
    r = subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + slow_argv, "-Dtest.batch.docker-bin=" + _fake, "-cp", str(_cls), "InterruptProbe"], capture_output=True, text=True, timeout=60)
    check("REQ-028: C2 인터럽트 경로에서도 rm -f + InterruptedException 전파",
          ("rm -f bbtg-R1-T3" in (_cls / "docker-int.log").read_text() if (_cls / "docker-int.log").exists() else False, "ALIVE=false" in r.stdout, "THROWN=InterruptedException" in r.stdout),
          (True, True, True))
    # H7: Java 실행 기록 stdout_tail·args 비밀 마스킹
    subprocess.run([JAVAC, "-d", str(_cls), str(SUPPORT / "SecretMain.java")], check=True)
    _sruns = Path(tempfile.mkdtemp())
    r = subprocess.run([JAVA, "-Dtest.batch.launch-argv=" + json.dumps([JAVA, "-cp", str(_cls), "SecretMain"]), "-Dtest.batch.run-dir=" + str(_sruns),
                        "-cp", str(_cls), "BatchLauncher", "--launch", "T5", "60", "--db.password=pw1"], capture_output=True, text=True, timeout=60)
    _srec = json.loads((_sruns / "T5.json").read_text(encoding="utf-8")) if (_sruns / "T5.json").exists() else {}
    check("REQ-031: H7 Java 기록 stdout_tail 마스킹", ("hunter2" in _srec.get("stdout_tail", "x hunter2"), "password=***" in _srec.get("stdout_tail", ""), "TOKEN=***" in _srec.get("stdout_tail", "")), (False, True, True))
    check("REQ-031: H7 Java 기록 args 마스킹", _srec.get("args"), ["--db.password=***"])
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
