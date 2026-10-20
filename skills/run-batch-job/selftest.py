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
    check("REQ-031: BatchLauncher 실행 기록 JSON 키", set(_rec), {"tid", "args", "exit_code", "started_at", "ended_at", "stdout_tail", "exec_bytes", "container", "state", "forced", "leak"})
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
    def _dry(props: dict, tid: str, *app_args) -> list:
        """BatchLauncher --dry-run 을 -D 프로퍼티와 함께 실행 → 토큰 목록 (stderr 가 있으면 끝에 'ERR:<첫 줄>')."""
        argv = [JAVA, "-Dfile.encoding=UTF-8", "-Dsun.stdout.encoding=UTF-8", "-Dsun.stderr.encoding=UTF-8"] + ["-D%s=%s" % (k, v) for k, v in props.items()] + ["-cp", str(_cls), "BatchLauncher", "--dry-run", tid] + list(app_args)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        toks = [t for t in r.stdout.split("\n") if t]
        return toks + (["ERR:" + r.stderr.strip().splitlines()[0]] if r.returncode != 0 and r.stderr.strip() else [])

    # ─── 4a: JAVA_TOOL_OPTIONS 병합·허용 문자·overlay·leak (REQ-523, 524a) ───
    _props = {"test.run.id": "R1", "test.batch.jacoco-opts": "-javaagent:/j.jar=destfile=/o/batch-${TID}.exec",
              "test.batch.jvm-props": json.dumps({"batch.db.url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC&useSSL=false",
                                                  "batch.db.password": "p@ss%1", "partner.base-url": "http://wiremock:8080/t/${TID}"})}
    _t = _dry(_props, "T9", "com.example.plain.SettleMain", "settle", "bbtg.tid=T9")
    check("REQ-523a·b: -D 는 JaCoCo 뒤 JAVA_TOOL_OPTIONS 로 병합, & ? 포함 URL 통과 (Review Focus 1)", next((x for x in _t if x.startswith("JAVA_TOOL_OPTIONS=")), ""),
          "JAVA_TOOL_OPTIONS=-javaagent:/j.jar=destfile=/o/batch-T9.exec -Dbatch.db.url=jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC&useSSL=false"
          " -Dbatch.db.password=p@ss%1 -Dpartner.base-url=http://wiremock:8080/t/T9")
    _after = _t[_t.index("batch") + 1:] if "batch" in _t else []
    check("REQ-523a: 앱 인자 첫 항목 = main FQN, -D 는 앱 인자에 없다", (_after, any(x.startswith("-D") for x in _after)),
          (["com.example.plain.SettleMain", "settle", "bbtg.tid=T9"], False))
    check("REQ-526c: jvm-props 없을 때 기존 출력 불변", next((x for x in _dry({"test.batch.jacoco-opts": "-javaagent:/j.jar"}, "T9", "x") if x.startswith("JAVA_TOOL_OPTIONS=")), ""),
          "JAVA_TOOL_OPTIONS=-javaagent:/j.jar")
    _bad = _dry({"test.batch.jvm-props": json.dumps({"batch.db.password": "has space"})}, "T9", "x")
    check("REQ-523a: 공백 값 → IllegalArgumentException, 메시지에 비밀 값 없음 (Review Focus 1)",
          (bool(_bad) and _bad[-1].startswith("ERR:") and "허용 문자 밖" in _bad[-1], "has space" in " ".join(_bad)), (True, False))
    check("REQ-523a: 키 허용 문자 밖 → 거부", "키 허용 문자 밖" in (_dry({"test.batch.jvm-props": json.dumps({"bad key": "v"})}, "T9", "x") or ["ERR:"])[-1], True)
    _ov = Path(tempfile.mkdtemp())
    _ovp = {"test.batch.overlay-dir": str(_ov), "test.batch.overlay-files": json.dumps({"legacy-db.properties": "legacy.db.url=jdbc:mysql://db:3306/plaindb\nlegacy.db.base=http://wiremock:8080/t/${TID}\n"})}

    def _jrun(props, *args, run_dir=None):
        extra = ["-Dtest.batch.run-dir=" + str(run_dir)] if run_dir else []
        return subprocess.run([JAVA] + ["-D%s=%s" % kv for kv in props.items()] + extra + ["-cp", str(_cls), "BatchLauncher"] + list(args),
                              capture_output=True, text=True, timeout=60)

    _w = _jrun(_ovp, "--overlay", "T7", "legacy-db.properties")
    _ovf = _ov / "T7" / "legacy-db.properties"
    check("REQ-524a: overlay 파일을 <overlay-dir>/<tid>/ 에 ${TID} 치환해 쓴다", (_w.returncode, _ovf.read_text(encoding="utf-8") if _ovf.exists() else None),
          (0, "legacy.db.url=jdbc:mysql://db:3306/plaindb\nlegacy.db.base=http://wiremock:8080/t/T7\n"))
    _t7 = _dry(_ovp, "T7", "com.example.plain.LegacyMain")
    check("REQ-524a: overlay 디렉터리가 있으면 batch 앞에 -v <abs>:/bbtg-overlay:ro", _t7[_t7.index("batch") - 2:_t7.index("batch")] if "batch" in _t7 else _t7,
          ["-v", "%s:/bbtg-overlay:ro" % (_ov / "T7")])
    _rm = _jrun(_ovp, "--remove-overlay", "T7")
    check("REQ-524a: removeOverlay 성공 → 디렉터리 없음", ("REMOVED=true" in _rm.stdout, (_ov / "T7").exists()), (True, False))
    _lruns = Path(tempfile.mkdtemp())
    _jrun(_ovp, "--overlay", "T8", "legacy-db.properties")
    os.chmod(_ov / "T8", 0o555)
    try:
        _rm8 = _jrun(_ovp, "--remove-overlay", "T8", run_dir=_lruns)
    finally:
        os.chmod(_ov / "T8", 0o755)
    _lrec = json.loads((_lruns / "T8.json").read_text(encoding="utf-8")) if (_lruns / "T8.json").exists() else {}
    check("REQ-524a: overlay 삭제 실패 → false + run record leak:true (Review Focus 3)", ("REMOVED=false" in _rm8.stdout, _lrec.get("leak"), _lrec.get("state")), (True, True, "LEAK"))
    shutil.rmtree(_ov, ignore_errors=True)
    # ─── 4a fix round 1: 엄격 JSON·비밀 값/키·forced·루트 유지 (#3, #7, #8) ───
    check("REQ-523a(#8): 값이 문자열이 아닌 jvm-props → 거부 (-Da=b 로 오파싱 금지)", "JSON" in (_dry({"test.batch.jvm-props": '{"a":1,"b":2}'}, "T9", "x") or ["ERR:"])[-1], True)
    check("REQ-523a(#8): JSON 객체가 아닌 jvm-props → 거부 (빈 맵으로 통과 금지)", "JSON" in (_dry({"test.batch.jvm-props": "not json"}, "T9", "x") or ["ERR:"])[-1], True)
    check("REQ-523a(#8): 구분자 오류 jvm-props → 거부", "JSON" in (_dry({"test.batch.jvm-props": '{"a" "b"}'}, "T9", "x") or ["ERR:"])[-1], True)
    check("REQ-523a(#8): 빈 객체는 허용", [x for x in _dry({"test.batch.jvm-props": "{}", "test.batch.jacoco-opts": "-javaagent:/j.jar"}, "T9", "x") if x.startswith("JAVA_TOOL_OPTIONS=")], ["JAVA_TOOL_OPTIONS=-javaagent:/j.jar"])
    for _k in ("db.pass", "datasource.pwd", "db.credential"):
        _e = _dry({"test.batch.jvm-props": json.dumps({_k: "bad value9"}), "test.batch.secret-keys": json.dumps([_k])}, "T9", "x")
        check("REQ-523a(#3): 비밀 키 목록의 %s 값은 거부 메시지에 없다" % _k, (_e[-1].startswith("ERR:"), "bad value9" in " ".join(_e), _k + "=***" in _e[-1]), (True, False, True))
    _e2 = _dry({"test.batch.jvm-props": json.dumps({"datasource.pwd": "bad value9"})}, "T9", "x")
    check("REQ-523a(#3): 키 패턴(pwd)만으로도 거부 메시지에서 가린다", "bad value9" in " ".join(_e2), False)
    _sec_runs = Path(tempfile.mkdtemp())
    subprocess.run([JAVA, "-Dtest.batch.launch-argv=" + json.dumps([JAVA, "-cp", str(_cls), "SecretMain"]), "-Dtest.batch.run-dir=" + str(_sec_runs),
                    '-Dtest.batch.secret-values=["plainpw9"]', "-cp", str(_cls), "BatchLauncher", "--launch", "T6", "60", "--db.pass=plainpw9"], capture_output=True, text=True, timeout=60)
    _sec_rec = json.loads((_sec_runs / "T6.json").read_text(encoding="utf-8")) if (_sec_runs / "T6.json").exists() else {}
    check("REQ-523a(#3): container_db.password 리터럴은 키 이름과 무관하게 run record args 에서 가린다", _sec_rec.get("args"), ["--db.pass=***"])
    _fr = Path(tempfile.mkdtemp())
    subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + slow_argv, "-Dtest.batch.docker-bin=" + _fake, "-Dtest.batch.run-dir=" + str(_fr),
                    "-cp", str(_cls), "BatchLauncher", "--launch", "T11", "1"], capture_output=True, text=True, timeout=60)
    _frec = json.loads((_fr / "T11.json").read_text(encoding="utf-8")) if (_fr / "T11.json").exists() else {}
    check("REQ-524a(#7): 타임아웃 기록은 forced:true, leak:false", (_frec.get("state"), _frec.get("forced"), _frec.get("leak")), ("TIMEOUT", True, False))
    _ok_rec = json.loads((_runs / "T1.json").read_text(encoding="utf-8")) if (_runs / "T1.json").exists() else {}
    check("REQ-524a(#7): 정상 종료 기록은 forced:false, leak:false", (_ok_rec.get("forced"), _ok_rec.get("leak")), (False, False))
    _ov2 = Path(tempfile.mkdtemp())
    _ovp2 = {"test.batch.overlay-dir": str(_ov2), "test.batch.overlay-files": json.dumps({"a.properties": "k=v\n"})}
    subprocess.run([JAVA] + ["-D%s=%s" % kv for kv in _ovp2.items()] + ["-cp", str(_cls), "BatchLauncher", "--overlay", "T12", "a.properties"], capture_output=True, text=True, timeout=60)
    subprocess.run([JAVA] + ["-D%s=%s" % kv for kv in _ovp2.items()] + ["-cp", str(_cls), "BatchLauncher", "--remove-overlay", "T12"], capture_output=True, text=True, timeout=60)
    check("REQ-524a(#7): removeOverlay 는 tid 디렉터리만 지우고 루트 bbtg-overlay 는 남긴다", (_ov2.is_dir(), (_ov2 / "T12").exists()), (True, False))
    shutil.rmtree(_ov2, ignore_errors=True)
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

# ─── 4a forms_precheck (G-I1·G-I2·S-I5) — Java 불필요(모듈 수준, #12). 가짜 docker 의 FAKE_COMPOSE_JSON 으로 compose 모델을 준다 ───
import hashlib as _hl
_fp = Path(tempfile.mkdtemp())
for _sub in (".bbtg/artifacts/test-env", ".bbtg/artifacts/batch-map", "target"):
    (_fp / _sub).mkdir(parents=True)
(_fp / "target/app.jar").write_bytes(b"jar-v1")
_rtp, _fpp, _smp = _fp / ".bbtg/artifacts/test-env/runtime.json", _fp / ".bbtg/artifacts/test-env/forms-probe.json", _fp / ".bbtg/artifacts/batch-map/settle.json"
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "mysql"}), encoding="utf-8")
_fpp.write_text(json.dumps({"jar_sha256": _hl.sha256(b"jar-v1").hexdigest(), "resources": {}, "entries": {}}), encoding="utf-8")
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": True}}), encoding="utf-8")
(_fp / ".bbtg/artifacts/batch-map/fixed.json").write_text(json.dumps({"kind": "batch_job", "name": "fixedMain", "runtime": "spring", "generation": "unsupported",
                                                                   "probe": {"required": True, "verified": None}}), encoding="utf-8")
_YML = ('services:\n  db:\n    networks: [default, bbtg-sandbox]\n    image: mysql:8\n  wiremock:\n    networks: [default, bbtg-sandbox]\n'
        '    image: wiremock/wiremock:3.5.4\n  batch:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [batch]\n'
        '    networks: [bbtg-sandbox]\n    entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]\n'
        'networks:\n  bbtg-sandbox: { internal: true }\n')       # render_plain.render_compose 의 출력 모양
(_fp / "c.yml").write_text(_YML, encoding="utf-8")
_cfgf = Path(tempfile.mkdtemp()) / "cfg.json"
_SAND = {"services": {"batch": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}}

def _pre(cfg=_SAND, build="maven"):
    _cfgf.write_text(json.dumps(cfg), encoding="utf-8")
    os.environ["FAKE_COMPOSE_JSON"] = str(_cfgf)
    try:
        return rbj.forms_precheck(_fp, _fp / "c.yml", build, docker_cmd=(_fake,))
    finally:
        os.environ.pop("FAKE_COMPOSE_JSON", None)

check("REQ-526d: 비 Boot 사전 검사 통과 — verified·jar 해시 일치·batch 는 internal 샌드박스만 (미지원 batch-map 은 제외)", _pre(), [])
os.environ["FAKE_DOCKER_LOG"] = str(Path(tempfile.mkdtemp()) / "profile.log")
_pre()
check("REQ-526d: compose 모델은 --profile batch 로 읽는다 (batch 는 profiles: [batch])",
      "--profile batch" in Path(os.environ["FAKE_DOCKER_LOG"]).read_text(encoding="utf-8"), True)
(_fp / "c.yml").write_text(_YML.replace("    networks: [bbtg-sandbox]\n", "    networks: [default, bbtg-sandbox]\n"), encoding="utf-8")
check("REQ-526d: YAML 원문 검사 — batch 가 default 에도 붙으면 거부 (모델이 통과해도)", [e.split(":")[0] for e in _pre()], ["compose YAML"])
(_fp / "c.yml").write_text(_YML.replace("  bbtg-sandbox: { internal: true }\n", "  bbtg-sandbox: {}\n"), encoding="utf-8")
check("REQ-526d: YAML 원문 검사 — internal 없으면 거부", [e.split(":")[0] for e in _pre()], ["compose YAML"])
(_fp / "c.yml").write_text(_YML, encoding="utf-8")
check("REQ-526d: batch 가 default 네트워크에도 붙거나 샌드박스가 internal 이 아니면 거부 (S-I5)",
      (len(_pre({"services": {"batch": {"networks": {"default": None, "bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}})),
       len(_pre({"services": {"batch": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {}}}))), (1, 1))
check("REQ-503a: Gradle 빌드 → build_unsupported: (G-I1)", [e.split(":")[0] for e in _pre(build="gradle")], ["build_unsupported"])
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "postgresql"}), encoding="utf-8")
check("REQ-503a: 방언 밖 → dialect_unsupported: (G-I2)", [e.split(":")[0] for e in _pre()], ["dialect_unsupported"])
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "mysql"}), encoding="utf-8")
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": None}}), encoding="utf-8")
check("REQ-525d: probe.verified != true 인 F2 batch-map → 실행 거부 (S-I5)", any("probe.verified != true" in e for e in _pre()), True)
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": True}}), encoding="utf-8")
(_fp / "target/app.jar").write_bytes(b"jar-v2")
check("REQ-525d: 프로브 뒤 jar 재빌드(sha256 불일치) → 실행 거부 (S-I5)", any("sha256 불일치" in e for e in _pre()), True)
check("REQ-526c: Boot 프로젝트(runtime.json·비 Boot batch-map 없음) → 검사 없음", rbj.forms_precheck(Path(tempfile.mkdtemp()), Path("c.yml"), "gradle"), [])

# ─── 4a: run-batch-job forms sys props·누수 (REQ-521a, 523, 524a, 595a) ───
_fp = Path(tempfile.mkdtemp())
for _rel in (".bbtg/artifacts/test-env", ".bbtg/artifacts/batch-map", "src/main/resources"):
    (_fp / _rel).mkdir(parents=True)
(_fp / "src/main/resources/legacy-db.properties").write_text("# legacy\nlegacy.db.url=jdbc:mysql://localhost:3306/plaindb\nlegacy.db.user=plain_user\n", encoding="utf-8")
(_fp / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({"runtime": "spring", "container_db": {
    "url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "user": "plain_user", "password": "plain_pass"}}), encoding="utf-8")
(_fp / ".bbtg/artifacts/batch-map/settle.json").write_text(json.dumps({"kind": "batch_job", "runtime": "spring", "overrides": [
    {"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}},
    {"key": "batch.db.password", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}},
    {"key": "partner.base-url", "via": "jvm_sysprop", "role": "base_url", "source": {"kind": "property_source"}}]}), encoding="utf-8")
(_fp / ".bbtg/artifacts/batch-map/legacyExport.json").write_text(json.dumps({"kind": "batch_job", "runtime": "spring", "overrides": [
    {"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}},
    {"key": "legacy.db.password", "via": "overlay_file", "role": "db_password", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}}]}), encoding="utf-8")
_fprops, _ferrs = rbj.forms_sys_props(_fp, _fp / "docker", "R1", [])
_fd = {p.split("=", 1)[0]: p.split("=", 1)[1] for p in _fprops}
check("REQ-521a: jvm_sysprop overrides → test.batch.jvm-props", (json.loads(_fd.get("-Dtest.batch.jvm-props", "{}")), _ferrs),
      ({"batch.db.password": "plain_pass", "batch.db.url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "partner.base-url": "http://wiremock:8080/t/${TID}"}, []))
check("REQ-524a: overlay_file overrides → 원본의 해당 키만 바꾼 내용", json.loads(_fd.get("-Dtest.batch.overlay-files", "{}")),
      {"legacy-db.properties": "# legacy\nlegacy.db.url=jdbc\\:mysql\\://db\\:3306/plaindb?connectionTimeZone\\=UTC\nlegacy.db.user=plain_user\nlegacy.db.password=plain_pass\n"})   # Properties.store 이스케이프(\: \=) — overlay_content 규칙(fix#10), load 결과는 동일
check("REQ-524a: overlay-dir = <compose dir>/bbtg-overlay", _fd.get("-Dtest.batch.overlay-dir"), str(_fp / "docker" / "bbtg-overlay"))
check("REQ-523a: --jvm-prop 허용 문자 밖 → 사전 검사 오류", rbj.forms_sys_props(_fp, _fp / "docker", "R1", ["x.y=has space"])[1], ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: x.y=has space"])
check("REQ-523a: 비밀 키 값은 오류 메시지에서 가린다", rbj.validate_jvm_props({"db.password": "a b"}, "T"), ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: db.password=***"])
check("REQ-526c: Boot 프로젝트(runtime.json·비 Boot batch-map 없음) → 추가 sys prop 없음", rbj.forms_sys_props(Path(tempfile.mkdtemp()), Path("/x"), "R1", []), ([], []))
_cmd2 = ["mvn", "test", '-Dtest.batch.jvm-props={"batch.db.password":"p@ss%1","batch.db.url":"jdbc:mysql://db:3306/x"}',
         '-Dtest.batch.overlay-files={"legacy-db.properties":"legacy.db.password=s3cr3t\\n"}']
_red = " ".join(rbj.redact_sys_props(_cmd2))
check("REQ-523a: jvm-props JSON 비밀 키 값 마스킹, overlay-files 는 불투명 (Review Focus 2)",
      ("p@ss%1" in _red, "s3cr3t" in _red, '"batch.db.password":"***"' in _red, "-Dtest.batch.overlay-files=***" in _red, "jdbc:mysql://db:3306/x" in _red), (False, False, True, True, True))
check("REQ-523a: bash -c 원문 안의 overlay-files 도 불투명", "s3cr3t" in rbj.redact_text("bash -c 'mvn test' '-Dtest.batch.overlay-files={\"a\":\"legacy.db.password=s3cr3t\"}'"), False)
check("REQ-523a: 'Picked up JAVA_TOOL_OPTIONS' 줄 마스킹 (Review Focus 2)",
      rbj.redact_text("Picked up JAVA_TOOL_OPTIONS: -javaagent:/j.jar -Dbatch.db.password=p@ss%1 -Dx=1"), "Picked up JAVA_TOOL_OPTIONS: -javaagent:/j.jar -Dbatch.db.password=*** -Dx=1")
_cd = Path(tempfile.mkdtemp())
(_cd / "bbtg-overlay" / "TR1AAAA0001").mkdir(parents=True)
(_cd / "bbtg-overlay" / "TR2AAAA0001").mkdir(parents=True)
check("REQ-595a: overlay_leaks 는 이 RUN_ID 의 디렉터리만", [Path(x).name for x in rbj.overlay_leaks(_cd, "R1")], ["TR1AAAA0001"])
_rd2 = Path(tempfile.mkdtemp())
(_rd2 / "T1.json").write_text(json.dumps({"tid": "T1", "leak": True}), encoding="utf-8")
(_rd2 / "T2.json").write_text(json.dumps({"tid": "T2", "leak": False}), encoding="utf-8")
check("REQ-595a: record_leaks 는 leak:true 기록만", rbj.record_leaks(_rd2), ["T1"])

# 4a: 원본 리소스가 없으면 override_unverified → 사전 검사 오류(exit 3 경로), 공백 든 overlay-files 도 build_test_command 의 shlex 인용 형태에서 불투명
(_fp / "src/main/resources/legacy-db.properties").unlink()
check("REQ-524a: 원본 리소스 없음 → override_unverified 사전 검사 오류 (부분 overlay 로 원본을 가리지 않음)",
      [e.split(":")[0] for e in rbj.forms_sys_props(_fp, _fp / "docker", "R1", [])[1]], ["override_unverified"])
_q = rbj.build_test_command(Path("."), {"mode": "raw", "raw_cmd": "mvn test"}, "", ['-Dtest.batch.overlay-files={"a":"x.password=s3 cr3t it\'s"}', "-Dk=v"])
check("REQ-523a: shlex 인용된 overlay-files(공백·작은따옴표 포함) 도 redact_text 에서 전체 불투명", ("s3 cr3t" in rbj.redact_text(_q[-1]), "cr3t" in rbj.redact_text(_q[-1]), "-Dk=v" in rbj.redact_text(_q[-1])), (False, False, True))


# ─── 4a fix round 1 (리뷰 #1~#9) ───
import zipfile as _zf
from common_lib.coverage_tools import jar_content_digest as _jcd, validate_jvm_props as _vjp, redact_text as _rt, redact_sys_props as _rsp


def _mkzip(path, entries, date=(2024, 1, 1, 0, 0, 0)):
    with _zf.ZipFile(path, "w") as z:
        for n, b in entries.items():
            z.writestr(_zf.ZipInfo(n, date_time=date), b)
    return path


_zd = Path(tempfile.mkdtemp())
_A = {"a/Main.class": b"\xca\xfe v1", "META-INF/MANIFEST.MF": b"Manifest-Version: 1.0\n", "META-INF/maven/g/a/pom.properties": b"#Mon Jan 01 00:00:00 UTC 2024\nversion=1\n"}
_za = _mkzip(_zd / "a.jar", _A)
_zb = _mkzip(_zd / "b.jar", {**_A, "META-INF/maven/g/a/pom.properties": b"#Tue Feb 02 00:00:00 UTC 2030\nversion=1\n"}, (2031, 5, 5, 5, 5, 4))
_zc = _mkzip(_zd / "c.jar", {**_A, "a/Main.class": b"\xca\xfe v2"})
check("REQ-525d(#2): 같은 내용·다른 타임스탬프 jar → 같은 내용 다이제스트", _jcd(_za) == _jcd(_zb) and len(_jcd(_za)) == 64, True)
check("REQ-525d(#2): 클래스가 바뀐 jar → 다른 다이제스트", _jcd(_za) != _jcd(_zc), True)
_zn = _mkzip(_zd / "n.jar", {**_A, "a/Extra.class": b"x"})
check("REQ-525d(#2): 엔트리가 늘면 다른 다이제스트", _jcd(_za) != _jcd(_zn), True)
(_zd / "raw.jar").write_bytes(b"not a zip")
check("REQ-525d(#2): zip 이 아니면 원본 바이트 sha256 으로 대체", _jcd(_zd / "raw.jar"), __import__("hashlib").sha256(b"not a zip").hexdigest())
check("REQ-525d(#2): 없는 파일 → None", _jcd(_zd / "none.jar"), None)

_YML2 = _YML
_SAND2 = _SAND


def _mk_proj(jar_entries=None, verified=True, overrides=None, container_db=True, probe_file=True, extra_map=None):
    p = Path(tempfile.mkdtemp())
    for sub in (".bbtg/artifacts/test-env", ".bbtg/artifacts/batch-map", "docker", "target", "src/main/resources"):
        (p / sub).mkdir(parents=True)
    (p / "pom.xml").write_text("<project></project>", encoding="utf-8")
    _mkzip(p / "target/app.jar", jar_entries or _A)
    rt = {"runtime": "spring", "jar": "target/app.jar", "db_type": "mysql"}
    if container_db:
        rt["container_db"] = {"url": "jdbc:mysql://db:3306/plaindb", "user": "plain_user", "password": "plain_pass"}
    (p / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(rt), encoding="utf-8")
    if probe_file:
        (p / ".bbtg/artifacts/test-env/forms-probe.json").write_text(json.dumps({"jar_sha256": _jcd(p / "target/app.jar"), "resources": {}, "entries": {}}), encoding="utf-8")
    (p / ".bbtg/artifacts/batch-map/settle.json").write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "overrides": overrides or [],
                                                                          "probe": {"required": True, "verified": verified}}), encoding="utf-8")
    if extra_map is not None:
        (p / ".bbtg/artifacts/batch-map/broken.json").write_text(extra_map, encoding="utf-8")
    (p / "docker/docker-compose.yml").write_text(_YML2, encoding="utf-8")
    return p


_sandf = Path(tempfile.mkdtemp()) / "sand.json"
_sandf.write_text(json.dumps({"services": {"batch": {"profiles": ["batch"], "environment": {"JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}"}, "networks": {"bbtg-sandbox": None}}},
                              "networks": {"bbtg-sandbox": {"internal": True}}}), encoding="utf-8")


def _pre2(proj, build="maven"):
    os.environ["FAKE_COMPOSE_JSON"] = str(_sandf)
    try:
        return rbj.forms_precheck(proj, proj / "docker/docker-compose.yml", build, docker_cmd=(_fake,))
    finally:
        os.environ.pop("FAKE_COMPOSE_JSON", None)


check("REQ-525d(#2): 같은 내용으로 재패키징된 jar(타임스탬프만 다름) 는 사전 검사를 통과", _pre2(_mk_proj()), [])
_pj = _mk_proj()
_mkzip(_pj / "target/app.jar", _A, (2035, 1, 1, 1, 1, 2))
check("REQ-525d(#2): 재패키징(타임스탬프만 변경) 후에도 probe_stale 은 빈 문자열", rbj.probe_stale(_pj), "")
_mkzip(_pj / "target/app.jar", {**_A, "a/Main.class": b"changed"})
check("REQ-525d(#2): 클래스가 바뀌면 probe_stale 사유", "sha256 불일치" in rbj.probe_stale(_pj), True)
# #9 — 프로브 결과·batch-map 이 없거나 깨지면 fail closed
check("REQ-525d(#9): probe.required 인 map 이 있는데 forms-probe.json 이 없으면 오류", any("forms-probe.json" in e for e in _pre2(_mk_proj(probe_file=False))), True)
_pc = _mk_proj()
(_pc / ".bbtg/artifacts/test-env/forms-probe.json").write_text("{not json", encoding="utf-8")
check("REQ-525d(#9): forms-probe.json 이 깨졌으면 오류", any("forms-probe.json" in e for e in _pre2(_pc)), True)
check("REQ-525d(#9): 깨진 batch-map 파일이 있으면 오류", any("broken.json" in e for e in _pre2(_mk_proj(extra_map="{oops"))), True)

# #4 — 값이 비었거나 알 수 없는 role 은 fail closed
_ovr = [{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}}]
_pnc = _mk_proj(overrides=_ovr, container_db=False)
check("REQ-521a(#4): container_db 없음 → override_unverified: (조용히 버리지 않는다)", [e.split(":")[0] for e in rbj.forms_sys_props(_pnc, _pnc / "docker", "R1", [])[1]], ["override_unverified"])
_pe = _mk_proj(overrides=_ovr)
(_pe / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({"runtime": "spring", "container_db": {"url": "", "user": "u", "password": ""}}), encoding="utf-8")
check("REQ-521a(#4): 빈 문자열 url → override_unverified:", [e.split(":")[0] for e in rbj.forms_sys_props(_pe, _pe / "docker", "R1", [])[1]], ["override_unverified"])
_pw = _mk_proj(overrides=[{"key": "x.y", "via": "jvm_sysprop", "role": "weird", "source": {}}])
check("REQ-521a(#4): 알 수 없는 role → override_unverified:", [e.split(":")[0] for e in rbj.forms_sys_props(_pw, _pw / "docker", "R1", [])[1]], ["override_unverified"])
_po = _mk_proj(overrides=[{"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "l.properties"}}], container_db=False)
(_po / "src/main/resources/l.properties").write_text("legacy.db.url=x\n", encoding="utf-8")
check("REQ-524a(#4): overlay_file 의 빈 role 값도 override_unverified:", [e.split(":")[0] for e in rbj.forms_sys_props(_po, _po / "docker", "R1", [])[1]], ["override_unverified"])
check("REQ-521a(#4): 이상 없으면 오류 없음", rbj.forms_sys_props(_mk_proj(overrides=_ovr), Path("/x"), "R1", [])[1], [])

# #3 — 마스킹은 role + 값 + 키 패턴
_sk = [{"key": "db.pass", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}},
       {"key": "datasource.pwd", "via": "jvm_sysprop", "role": "other_secret", "source": {"kind": "property_source"}},
       {"key": "db.credential", "via": "jvm_sysprop", "role": "db_user", "source": {"kind": "property_source"}}]
_ps = _mk_proj(overrides=_sk)
_pp, _pe3 = rbj.forms_sys_props(_ps, _ps / "docker", "R1", [])
_ppd = {p.split("=", 1)[0]: p.split("=", 1)[1] for p in _pp}
check("REQ-523a(#3): secret-keys 에 role=db_password 키와 키 패턴 키가 든다", sorted(json.loads(_ppd.get("-Dtest.batch.secret-keys", "[]"))), ["datasource.pwd", "db.credential", "db.pass"])
check("REQ-523a(#3): role=db_password 키(db.pass) 가 secret-keys 에 있다", "db.pass" in json.loads(_ppd.get("-Dtest.batch.secret-keys", "[]")), True)
check("REQ-523a(#3): container_db.password 리터럴이 secret-values 에 있다", json.loads(_ppd.get("-Dtest.batch.secret-values", "[]")), ["plain_pass"])
_line = "-Ddb.pass=plain_pass -Ddatasource.pwd=abc12 -Ddb.credential=xyz78 -Dother=plain_pass-suffix"
check("REQ-523a(#3): db.pass(role)·datasource.pwd·db.credential(키 패턴) 값 마스킹", _rt("Picked up JAVA_TOOL_OPTIONS: " + _line),
      "Picked up JAVA_TOOL_OPTIONS: -Ddb.pass=*** -Ddatasource.pwd=*** -Ddb.credential=*** -Dother=***-suffix")
check("REQ-523a(#3): argv 토큰의 비밀 리터럴도 어디서든 가린다", _rsp(["mvn", "-Dfoo=plain_pass", "-Dtest.batch.secret-values=[\"plain_pass\"]"]), ["mvn", "-Dfoo=***", "-Dtest.batch.secret-values=***"])
check("REQ-523a(#3): 거부 메시지도 secret_keys 인 키 값은 가린다", _vjp({"db.pass": "a b"}, "T", ["db.pass"]), ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: db.pass=***"])
check("REQ-523a(#3): 키 패턴 pwd/credential 도 거부 메시지에서 가린다", _vjp({"x.pwd": "a b", "x.credential": "c d"}, "T"), ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: x.pwd=***", "JAVA_TOOL_OPTIONS 값 허용 문자 밖: x.credential=***"])
rbj.forms_sys_props(Path(tempfile.mkdtemp()), Path("/x"), "R1", [])         # Boot 프로젝트 호출은 등록을 비운다
check("REQ-523a(#3): Boot 프로젝트 호출이 이전 등록 리터럴을 지운다", _rt("v=plain_pass"), "v=plain_pass")

# #5 — 인용 없이 박힌 overlay-files 도 공백 뒤까지 전체를 가린다
_oj = json.dumps({"legacy-db.properties": "# c\nlegacy.db.password=plain_pass2\n"})
check("REQ-523a(#5): 따옴표 없는 overlay-files (공백 포함 JSON) 전체 불투명 + 뒤의 -D 는 유지",
      _rt("x -Dtest.batch.overlay-files=" + _oj.replace(":", ": ") + " -Dk=v"), "x -Dtest.batch.overlay-files=*** -Dk=v")
_pk = _mk_proj(overrides=_ovr)
_pk2 = rbj.forms_sys_props(_pk, _pk / "docker", "R1", [])[0]
check("REQ-523a(#5): jvm-props JSON 은 공백 없는 구분자", [x for x in _pk2 if x.startswith("-Dtest.batch.jvm-props=")][0].count(", ") + [x for x in _pk2 if x.startswith("-Dtest.batch.jvm-props=")][0].count('": '), 0)

# #6 — overlay_leaks 는 RUN_ID 를 정확히 고정, PROBE-* 포함 (#7)
_cd2 = Path(tempfile.mkdtemp())
for _n in ("TR1AAAA0001", "TR12AAAA0001", "TR1AAAA0001x", "PROBE-abc-1"):
    (_cd2 / "bbtg-overlay" / _n).mkdir(parents=True)
check("REQ-595a(#6): overlay_leaks 는 RUN_ID R1 의 정확한 tid 디렉터리와 PROBE-* 만 (R12·접미사 제외)",
      sorted(Path(x).name for x in rbj.overlay_leaks(_cd2, "R1")), ["PROBE-abc-1", "TR1AAAA0001"])

# #1 — 정리: 이 RUN_ID 의 tid 디렉터리만 지우고 루트·PROBE-*·다른 RUN_ID 는 둔다
_found, _failed = rbj.sweep_overlays(_cd2, "R1")
check("REQ-595a(#1): sweep_overlays 는 지우기 전 발견 목록을 돌려주고 tid 디렉터리만 지운다",
      (sorted(Path(x).name for x in _found), _failed, sorted(p.name for p in (_cd2 / "bbtg-overlay").iterdir())), (["PROBE-abc-1", "TR1AAAA0001"], [], ["PROBE-abc-1", "TR12AAAA0001", "TR1AAAA0001x"]))
check("REQ-595a(#1): 루트 bbtg-overlay 는 유지", (_cd2 / "bbtg-overlay").is_dir(), True)

# main() 연결 — 가짜 docker/mvn 으로 run-batch-job 전체 경로 (#1, #2, #7)
_mbin = Path(tempfile.mkdtemp())
(_mbin / "docker").symlink_to(_fake)
(_mbin / "mvn").write_text("#!/bin/sh\nprintf 'repackaged' > target/app.jar\n", encoding="utf-8")
(_mbin / "mvn").chmod(0o755)
_OKCMD = "echo 'Tests run: 1, Failures: 0, Errors: 0, Skipped: 0'"


def _main(proj, *extra, timeout=90):
    log = Path(tempfile.mkdtemp()) / "docker.log"
    env = dict(os.environ, PATH=str(_mbin) + os.pathsep + os.environ["PATH"], FAKE_COMPOSE_JSON=str(_sandf), FAKE_DOCKER_LOG=str(log))
    r = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(proj), "--docker-compose", "docker/docker-compose.yml", "--run-id", "R9",
                        "--no-coverage", "--base-package", "x"] + list(extra), capture_output=True, text=True, env=env, timeout=timeout)
    return r, (log.read_text(encoding="utf-8") if log.exists() else "")


_mp = _mk_proj(verified=None)
_r, _l = _main(_mp, "--test-cmd", _OKCMD, "--skip-package")
check("REQ-525d(#7): main() 이 forms_precheck 를 부른다 — verified 아님 → exit 3, 인프라 기동 전", (_r.returncode, "probe.verified != true" in _r.stdout, " up " in _l), (3, True, False))
_mp = _mk_proj()
_ovd = _mp / "docker/bbtg-overlay"
(_ovd / "TR9AAAA0001").mkdir(parents=True)
(_ovd / "TR9AAAA0001/legacy-db.properties").write_text("secret\n", encoding="utf-8")
(_ovd / "TR99AAAA0001").mkdir()
_r, _l = _main(_mp, "--test-cmd", _OKCMD, "--skip-package")
check("REQ-595a(#7): main() 정상 경로 — 남은 overlay 는 누수로 보고(exit 4)한 뒤 정리, 다른 RUN_ID 와 루트는 유지",
      (_r.returncode, "누수 검출" in _r.stdout and "TR9AAAA0001" in _r.stdout, (_ovd / "TR9AAAA0001").exists(), (_ovd / "TR99AAAA0001").exists(), _ovd.is_dir()), (4, True, False, True, True))
_mp = _mk_proj()
_ovd = _mp / "docker/bbtg-overlay"
(_ovd / "TR9AAAA0002").mkdir(parents=True)
_r, _l = _main(_mp, "--test-cmd", "sleep 30 #", "--skip-package", "--test-timeout", "2")
check("REQ-595a(#1): main() 타임아웃 경로에서도 overlay 정리·보고 (exit 1 유지)", (_r.returncode, "테스트 타임아웃" in _r.stdout, (_ovd / "TR9AAAA0002").exists(), "TR9AAAA0002" in _r.stdout, _ovd.is_dir()), (1, True, False, True, True))
_mp = _mk_proj()
_r, _l = _main(_mp, "--test-cmd", _OKCMD)
check("REQ-525d(#2): 패키징이 jar 내용을 바꾸면 compose build 전에 거부 (exit 3)", (_r.returncode, "sha256 불일치" in _r.stdout, " build " in _l), (3, True, False))

# ─── 4a: --probe-forms (REQ-525, 526d, 540d, 595a) ───
_pf_spec = importlib.util.spec_from_file_location("rbj_probe_forms", _SKILL / "probe_forms.py")
pf = importlib.util.module_from_spec(_pf_spec)
sys.modules["rbj_probe_forms"] = pf
_pf_spec.loader.exec_module(pf)


class _FakeOps:
    def __init__(self, params=1, tid_requests=0, log="", class_error_first=False, admin_ok=True, interrupt_on_run=False, run_exit=0, drop_fail=False):
        self.calls, self.params, self.tid_requests, self.log = [], params, tid_requests, log
        self.cef, self.admin_ok, self.interrupt, self.runs = class_error_first, admin_ok, interrupt_on_run, 0
        self.run_exit, self.drop_fail = run_exit, drop_fail

    def compose(self, *args, input_text=None, timeout=900):
        self.calls.append(("compose",) + tuple(args))
        if args and args[0] == "run":
            self.runs += 1
            if self.interrupt:
                raise KeyboardInterrupt()
            if self.cef and self.runs == 1:
                return 1, "Exception in thread main java.lang.NoClassDefFoundError: org/x/Y"
            return self.run_exit, self.log
        return 0, ""

    def mysql(self, sql, db="", input_text=None):
        self.calls.append(("mysql", sql, db, bool(input_text)))
        if sql == "SELECT 1" and not self.admin_ok:
            return 1, "ERROR 1045 (28000): Access denied"
        if self.drop_fail and sql.startswith("DROP DATABASE"):
            return 1, "ERROR 2013: Lost connection"
        if "BATCH_JOB_EXECUTION_PARAMS" in sql:
            return 0, "mysql: [Warning] Using a password\n%d\n" % self.params
        return 0, ""

    def wiremock_count(self, path_prefix):
        self.calls.append(("wm-count", path_prefix))
        return self.tid_requests

    def rm_label(self, selector):
        self.calls.append(("rm-label", selector))


check("REQ-525a: judge — 상관 행 1건·exit 0·클래스 오류 없음 → verified", pf.judge(1, 0, 0, "", True),
      {"verified": True, "external_checked": False, "class_error": False, "tid_requests": 0})
check("REQ-525a: judge — 상관 행 0건 → 실패", pf.judge(0, 0, 0, "", False)["verified"], False)
check("REQ-525c: judge — base URL 이 있고 /t/<tid>/ 요청 0건에 exit≠0 → 실패(샌드박스가 원래 주소를 막아 주입 실패가 연결 오류로 드러남)",
      (pf.judge(1, 1, 0, "", True)["verified"], pf.judge(1, 1, 2, "", True)["verified"], pf.judge(1, 1, 2, "", True)["external_checked"]), (False, True, True))
check("REQ-526a: judge — NoClassDefFoundError → 실패 + class_error", pf.judge(1, 0, 0, "java.lang.NoClassDefFoundError: a/B", False)["class_error"], True)
check("REQ-525a: 프로브 URL·이름(nonce, 32자 이하)", (pf.container_url("jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "bbtg_probe_r1_n1"),
      pf.probe_names("R1", "n1"), len(pf.probe_names("A" * 40, "abc123")[0]) <= 32, pf.probe_tid("n1", 2)),
      ("jdbc:mysql://db:3306/bbtg_probe_r1_n1?connectionTimeZone=UTC", ("bbtg_probe_r1_n1", "bbtg_probe_r1_n1"), True, "PROBE-n1-2"))
check("REQ-526d: 프로브 계정은 프로브 스키마에만 권한", pf.setup_sql("bbtg_probe_r1_n1", "bbtg_probe_r1_n1", "pw")[2],
      "GRANT ALL ON `bbtg_probe_r1_n1`.* TO 'bbtg_probe_r1_n1'@'%'")
_pp = Path(tempfile.mkdtemp())
(_pp / "docker/init-db").mkdir(parents=True)
(_pp / "docker/init-db/00-a.sql").write_text("CREATE TABLE a (x INT);\n", encoding="utf-8")
(_pp / "src/main/resources").mkdir(parents=True)
(_pp / "src/main/resources/legacy-db.properties").write_text("legacy.db.url=jdbc:mysql://localhost:3306/plaindb\n", encoding="utf-8")
_settle_map = {"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": None},
               "launch": {"runtime_main": {"main": "com.example.plain.SettleMain", "style": "annotation_context", "args_format": "<jobName> k=v...", "job_arg": "settle"}},
               "overrides": [{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}},
                             {"key": "partner.base-url", "via": "jvm_sysprop", "role": "base_url", "source": {"kind": "property_source"}}]}
_legacy_map = {"kind": "batch_job", "name": "legacyExport", "runtime": "spring", "probe": {"required": True, "verified": None},
               "launch": {"runtime_main": {"main": "com.example.plain.LegacyMain", "style": "annotation_context", "args_format": "k=v...", "job_arg": "legacyExport"}},
               "overrides": [{"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}}]}
_fixed_map = dict(_settle_map, name="fixedMain", generation="unsupported", generation_reasons=["trigger_unavailable: x"])
_strict_map = dict(_settle_map, name="strictExport", generation="unsupported", generation_reasons=["override_unverified: x"])
check("REQ-525d: 프로브 대상 = 필요 + (사유 없음 | override_unverified 만)", [m["name"] for m in pf.eligible([_settle_map, _fixed_map, _strict_map])], ["settle", "strictExport"])
_RT = {"runtime": "spring", "strategy": "copy_dependencies", "db_type": "mysql", "container_db": {"url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC"}}
_ops = _FakeOps()
_out = pf.run_probe(_ops, _pp, [_settle_map, _legacy_map], dict(_RT), "R1", rebuild=lambda: dict(_RT), nonce="n1")
check("REQ-525a: 두 진입점 verified, 자원 이름 기록", ({k: v["verified"] for k, v in _out["entries"].items()}, _out["resources"]),
      ({"settle": True, "legacyExport": True}, {"schema": "bbtg_probe_r1_n1", "user": "bbtg_probe_r1_n1", "nonce": "n1"}))
_runs = [c for c in _ops.calls if c[0] == "compose" and c[1] == "run"]
check("REQ-525a: 프로브 실행 — -D 는 프로브 스키마·계정, 앱 인자 = main + job + bbtg.tid=PROBE-<nonce>-<n>, 자원 라벨",
      (any(x.startswith("JAVA_TOOL_OPTIONS=") and "-Dbatch.db.url=jdbc:mysql://db:3306/bbtg_probe_r1_n1?connectionTimeZone=UTC" in x
           and "-Dpartner.base-url=http://wiremock:8080/t/PROBE-n1-1" in x for x in _runs[0]), list(_runs[0][-3:]), "bbtg.probe=bbtg_probe_r1_n1" in _runs[0]),
      (True, ["com.example.plain.SettleMain", "settle", "bbtg.tid=PROBE-n1-1"], True))
check("REQ-525c: WireMock 은 /t/PROBE-<nonce>-<n>/ 요청 수만 조회 — 요청 기록 초기화 없음 (S-I15)",
      ([c[1] for c in _ops.calls if c[0] == "wm-count"], any(c[0] == "wm-reset" for c in _ops.calls)), (["/t/PROBE-n1-1/"], False))   # legacy 는 base_url 없음 → 조회 안 함 (#6)
check("REQ-524a: overlay 진입점은 -v <dir>:/bbtg-overlay:ro + 끝나면 디렉터리 삭제", (any(str(x).endswith(":/bbtg-overlay:ro") for x in _runs[1]),
      (_pp / "docker/bbtg-overlay/PROBE-n1-2").exists()), (True, False))
_sqls = [c[1] for c in _ops.calls if c[0] == "mysql"]
check("REQ-595a: 정리 — 프로브 스키마·계정 DROP + 자원 라벨 컨테이너 정리 + 레지스트리 비움", ("DROP DATABASE IF EXISTS `bbtg_probe_r1_n1`" in _sqls,
      "DROP USER IF EXISTS 'bbtg_probe_r1_n1'@'%'" in _sqls, ("rm-label", "bbtg.probe=bbtg_probe_r1_n1") in _ops.calls,
      sorted(p.name for p in (_pp / pf.REGISTRY_DIR).glob("*.json")), _out["leaks"]), (True, True, True, [], []))
check("REQ-525a: init DDL 을 프로브 스키마에 적용", any(c[0] == "mysql" and c[2] == "bbtg_probe_r1_n1" and c[3] for c in _ops.calls), True)
_o2a, _o2b = _FakeOps(), _FakeOps()
_r2a = pf.run_probe(_o2a, _pp, [_settle_map], dict(_RT), "R9", rebuild=lambda: dict(_RT), nonce="aa1")
_r2b = pf.run_probe(_o2b, _pp, [_settle_map], dict(_RT), "R9", rebuild=lambda: dict(_RT), nonce="bb2")
check("REQ-595a: 같은 RUN_ID 프로브 2회 → 서로 다른 자원, 각자 자기 것만 정리 (Review Focus 6)",
      (_r2a["resources"]["schema"] != _r2b["resources"]["schema"], any("bbtg_probe_r9_bb2" in str(c) for c in _o2a.calls),
       any("bbtg_probe_r9_aa1" in str(c) for c in _o2b.calls)), (True, False, False))
_df = _FakeOps(drop_fail=True)
_rdf = pf.run_probe(_df, _pp, [_settle_map], dict(_RT), "R7", rebuild=lambda: dict(_RT), nonce="cc3")
check("REQ-595a: DROP 실패 → 레지스트리 항목 유지 + leaks 보고 + exit 4",
      ((_pp / pf.REGISTRY_DIR / "bbtg_probe_r7_cc3.json").exists(), bool(_rdf["leaks"]), pf.exit_code_for(_rdf["entries"], _rdf["leaks"])), (True, True, 4))
(_pp / pf.REGISTRY_DIR / "bbtg_probe_r7_cc3.json").unlink()
check("REQ-525d: 종료 코드 — 전부 verified 0, 미검증 있으면 1 (S-I9)",
      (pf.exit_code_for({"a": {"verified": True}}, []), pf.exit_code_for({"a": {"verified": True}, "b": {"verified": False}}, [])), (0, 1))
check("REQ-525a: 상관 행 0건 → verified false",
      pf.run_probe(_FakeOps(params=0), _pp, [_settle_map], dict(_RT), "R2", rebuild=lambda: dict(_RT), nonce="n2")["entries"]["settle"]["verified"], False)


def _abort(ops, runtime, nonce):
    try:
        pf.run_probe(ops, _pp, [_settle_map], runtime, "R3", rebuild=lambda: dict(_RT), nonce=nonce)
        return None
    except pf.ProbeAbort as exc:
        return str(exc)


_ad = _FakeOps(admin_ok=False)
_m = _abort(_ad, dict(_RT), "n3")
check("REQ-526d: 관리자 접속 없음 → ProbeAbort(fail closed), 계정 생성 시도 없음", (bool(_m) and "관리자" in _m,
      any("CREATE" in (c[1] or "") for c in _ad.calls if c[0] == "mysql")), (True, False))
_pg = _FakeOps()
_m = _abort(_pg, dict(_RT, db_type="postgresql"), "n4")
check("REQ-503a: 방언 밖(postgresql) → dialect_unsupported: ProbeAbort, 인프라·계정 호출 0 (G-I2)",
      ((_m or "").startswith("dialect_unsupported:"), len(_pg.calls)), (True, 0))
_sp = _FakeOps()
_m = _abort(_sp, dict(_RT, container_db={"url": "jdbc:mysql://db:3306/plaindb?a=b c"}), "n5")
check("REQ-523a: 허용 문자 밖 -D 값 → ProbeAbort + 정리, 메시지에 비밀번호 없음 (S-I15)",
      ("허용 문자 밖" in (_m or ""), "DROP DATABASE IF EXISTS `bbtg_probe_r3_n5`" in [c[1] for c in _sp.calls if c[0] == "mysql"],
       any(c[1] == "run" for c in _sp.calls if c[0] == "compose")), (True, True, False))
_rb_calls = []
_cf = _FakeOps(class_error_first=True)
_rres = pf.run_probe(_cf, _pp, [_settle_map], dict(_RT, strategy="runnable_jar"), "R4", rebuild=lambda: (_rb_calls.append(1), dict(_RT))[1], nonce="n6")
check("REQ-526a: runnable_jar 에서 NoClassDefFoundError → 폴백 1회 후 재시도",
      (len(_rb_calls), _rres["entries"]["settle"]["verified"], _rres["entries"]["settle"].get("runtime_fallback")), (1, True, True))
_ki = _FakeOps(interrupt_on_run=True)
try:
    pf.run_probe(_ki, _pp, [_settle_map], dict(_RT), "R5", rebuild=lambda: dict(_RT), nonce="n7")
    _int = False
except KeyboardInterrupt:
    _int = True
check("REQ-595a: 중단(Ctrl-C) 경로에서도 스키마·계정 DROP", (_int, "DROP DATABASE IF EXISTS `bbtg_probe_r5_n7`" in [c[1] for c in _ki.calls if c[0] == "mysql"]), (True, True))


class _PfArgs:          # 이름 _A 는 위의 jar 엔트리 dict(_mk_proj 기본값)와 겹친다
    docker_compose, db_admin_user, db_admin_password, wiremock_url = "docker/docker-compose.yml", "root", "x", None


_np = Path(tempfile.mkdtemp())
check("REQ-525d: runtime.json 없음 → exit 3 (S-I9)", pf.main_from_cli(_PfArgs(), _np, ["docker"], _np / "docker", "R8"), 3)
(_np / ".bbtg/artifacts/test-env").mkdir(parents=True)
(_np / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({"runtime": "spring", "unsupported": ["build_unsupported: gradle build"]}), encoding="utf-8")
check("REQ-503a: runtime.unsupported(Gradle) → exit 3, 사유 출력 (G-I1)", pf.main_from_cli(_PfArgs(), _np, ["docker"], _np / "docker", "R8"), 3)
_cli_src = (_SKILL / "cli.py").read_text(encoding="utf-8")
check("REQ-595a: --probe-forms 는 RUN_ID 전체 라벨 정리 앞에서 분기하고 leak_check 를 쓰지 않는다 (#7)",
      (_cli_src.index("if a.probe_forms:") < _cli_src.index("install_signal_cleanup(run_id"), "leak_check" in (_SKILL / "probe_forms.py").read_text(encoding="utf-8")),
      (True, False))


# ─── 4a: --probe-forms 보강 (구현 중 드러난 경로 — 비밀 마스킹·WireMock 조회 실패·샌드박스·폴백 엔트리포인트) ───
class _EchoOps(_FakeOps):
    """JVM 처럼 'Picked up JAVA_TOOL_OPTIONS: …' 를 로그에 찍는다 — 프로브 계정 비밀번호가 log_tail 로 새는지 본다."""

    def compose(self, *args, input_text=None, timeout=900):
        if args and args[0] == "run":
            self.calls.append(("compose",) + tuple(args))
            jto = next((x for x in args if str(x).startswith("JAVA_TOOL_OPTIONS=")), "")
            return 0, "Picked up %s\n" % jto.replace("=", ": ", 1)
        return super().compose(*args, input_text=input_text, timeout=timeout)


_pw_map = dict(_settle_map, name="pwJob", overrides=_settle_map["overrides"] + [{"key": "batch.db.pass", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}}])
_eo = _EchoOps()
_ro = pf.run_probe(_eo, _pp, [_pw_map], dict(_RT), "R10", rebuild=lambda: dict(_RT), nonce="dd4")
_jto = next(x for c in _eo.calls if c[0] == "compose" and c[1] == "run" for x in c if str(x).startswith("JAVA_TOOL_OPTIONS="))
_pw = _jto.split("-Dbatch.db.pass=", 1)[1].split()[0]
check("REQ-523a: 프로브 계정 비밀번호(role=db_password, 키 이름 패턴 밖)는 log_tail 에 평문으로 남지 않는다 (spec E-16)",
      (len(_pw) >= 16, _pw in _ro["entries"]["pwJob"]["log_tail"], "batch.db.pass" in _ro["entries"]["pwJob"]["log_tail"]), (True, False, True))


class _WmDownOps(_FakeOps):
    def wiremock_count(self, path_prefix):
        raise OSError("connection refused")


_wd = _WmDownOps()
_m = _abort(_wd, dict(_RT), "ee5")
check("REQ-525c: WireMock 요청 수 조회 실패 → ProbeAbort(판정 불가, exit 3) + 스키마·계정 DROP",
      ("WireMock" in (_m or ""), "DROP DATABASE IF EXISTS `bbtg_probe_r3_ee5`" in [c[1] for c in _wd.calls if c[0] == "mysql"]), (True, True))
_o_un = _FakeOps()
_m = _abort(_o_un, dict(_RT, container_db={}), "ff6")
check("REQ-523a: container_db.url 이 없어 db_url override 값이 비면 ProbeAbort(override_unverified:) — 실행하지 않는다 (fail closed)",
      ((_m or "").startswith("override_unverified:"), any(c[1] == "run" for c in _o_un.calls if c[0] == "compose")), (True, False))
_good_cfg = {"services": {"batch": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}}
check("REQ-526d: 프로브 샌드박스 검사 — batch 가 internal bbtg-sandbox 에만 붙어야 통과",
      (pf.sandbox_errors(_good_cfg), bool(pf.sandbox_errors({"services": {"batch": {"networks": {"default": None, "bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}})),
       bool(pf.sandbox_errors({"services": {"batch": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {}}})), bool(pf.sandbox_errors({}))),
      ([], True, True, True))
_cy = ("services:\n  db:\n    image: mysql\n    entrypoint: [\"keep\"]\n  batch:\n    build: { context: .., dockerfile: docker/Dockerfile }\n"
       "    entrypoint: [\"java\", \"-cp\", \"/bbtg-overlay:/app/app.jar\"]\nnetworks:\n  bbtg-sandbox: { internal: true }\n")
_cy2 = pf.set_batch_entrypoint(_cy, ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"])
check("REQ-526a: 폴백 뒤 compose batch 엔트리포인트를 copy_dependencies classpath 로 바꾼다 (다른 서비스는 그대로)",
      ("    entrypoint: [\"java\", \"-cp\", \"/bbtg-overlay:/app/app.jar:/app/lib/*\"]\n" in _cy2, "    entrypoint: [\"keep\"]\n" in _cy2, _cy2.count("entrypoint:")),
      (True, True, 2))
check("REQ-526a: compose batch 엔트리포인트 줄이 없으면 None (폴백을 조용히 반쯤 하지 않는다)", pf.set_batch_entrypoint("services:\n  db:\n    image: x\n", ["java"]), None)
_mp = _mk_proj(verified=None)
_r, _l = _main(_mp, "--probe-forms")
check("REQ-526d: --probe-forms CLI — 관리자 비밀번호를 알 수 없으면 exit 3, 인프라·계정 호출 없음 (fake docker)", (_r.returncode, "fail closed" in _r.stdout, " up " in _l, "exec" in _l), (3, True, False, False))
_mp = _mk_proj(verified=None)
_r, _l = _main(_mp, "--probe-forms", "--db-admin-password", "adm1n")
_fpj = json.loads((_mp / ".bbtg/artifacts/test-env/forms-probe.json").read_text(encoding="utf-8")) if (_mp / ".bbtg/artifacts/test-env/forms-probe.json").exists() else {}
check("REQ-525d: --probe-forms CLI 끝까지(fake docker) — 상관 행 0 → exit 1, forms-probe.json(jar 내용 다이제스트·자원 이름·entries) 기록, 레지스트리 비움",
      (_r.returncode, _fpj.get("jar_sha256") == _jcd(_mp / "target/app.jar"), (_fpj.get("resources") or {}).get("schema", "").startswith("bbtg_probe_r9_"),
       (_fpj.get("entries") or {}).get("settle", {}).get("verified"), sorted(p.name for p in (_mp / pf.REGISTRY_DIR).glob("*.json"))),
      (1, True, True, False, []))
check("REQ-595a(#7): --probe-forms CLI 는 bbtg.run=<RUN_ID> 전체 정리를 하지 않고 bbtg.probe=<schema> 라벨만 정리한다",
      ("label=bbtg.run=R9" in _l, "label=bbtg.probe=bbtg_probe_r9_" in _l, "bbtg.tid=PROBE-" in _l, "adm1n" in _r.stdout + _r.stderr), (False, True, True, False))

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed: print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
for name, reason in _skips: print("  ⏭  SKIP %s — %s" % (name, reason))
print("run-batch-job selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
sys.exit(0 if ok == total else 1)
