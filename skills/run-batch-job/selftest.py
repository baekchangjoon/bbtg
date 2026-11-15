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
COMMON_TEMPLATES = _SKILL.parent / "common_lib" / "java_templates"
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
# D3b (Task 18 회귀 게이트 E2E-B10 간헐 누수 재현): 그룹 리더(mvn 역할)는 SIGTERM 에 바로 끝나지만 같은 그룹의 자식(surefire fork 역할)은
# 종료 훅 동안 살아 있으며 새 컨테이너를 만들 수 있다. 정리는 그룹 전체가 사라진 뒤에 leak_check 해야 한다.
_d3b = Path(tempfile.mkdtemp())
_child_py = ("import signal, sys, time, pathlib\n"
             "d = pathlib.Path(sys.argv[1])\n"
             "def h(n, f):\n"
             "    time.sleep(1.5); (d / 'late-create').write_text('x'); sys.exit(0)\n"
             "signal.signal(signal.SIGTERM, h)\n"
             "(d / 'ready').write_text('x')\n"
             "time.sleep(30)\n")
(_d3b / "child.py").write_text(_child_py, encoding="utf-8")
_sp2 = subprocess.Popen(["bash", "-c", '"$1" "$2" "$3" & wait', "_", sys.executable, str(_d3b / "child.py"), str(_d3b)], start_new_session=True)
for _ in range(100):
    if (_d3b / "ready").exists():
        break
    time.sleep(0.1)
_cl2 = rbj.install_signal_cleanup("R4b", docker_cmd=(_fake,))
rbj._ACTIVE["proc"] = _sp2
open(os.environ["FAKE_DOCKER_LOG"], "w").close()
try:
    _cl2(signal.SIGTERM, None)
except SystemExit:
    pass
rbj._ACTIVE["proc"] = None
try:
    os.killpg(_sp2.pid, 0)
    _group_alive = True
except ProcessLookupError:
    _group_alive = False
except PermissionError:
    _group_alive = True
_late = (_d3b / "late-create").exists()
_dlog = Path(os.environ["FAKE_DOCKER_LOG"])
_ordered = _late and "label=bbtg.run=R4b" in _dlog.read_text() and (_d3b / "late-create").stat().st_mtime <= _dlog.stat().st_mtime
if _group_alive:
    try:
        os.killpg(_sp2.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
check("REQ-045: D3b 시그널 정리 — 리더가 먼저 끝나도 그룹 전체 종료를 기다린 뒤 leak_check (자식의 종료 중 생성분까지)",
      (_group_alive, _late, _ordered), (False, True, True))
signal.signal(signal.SIGINT, signal.default_int_handler)
signal.signal(signal.SIGTERM, signal.SIG_DFL)
# D3c (Task 18 E2E-B10 간헐 실패의 docker events 실측): compose `run --rm` 이 같은 컨테이너를 지우는 중이면 `docker rm -f` 는
# "removal already in progress" 로 실패하고 컨테이너는 잠시 ps -a 에 남는다. rm 이 실패하면 라벨 범위 ps 가 빌 때까지(유계) 기다린다.
_d3c = Path(tempfile.mkdtemp())
(_d3c / "docker").write_text("#!/bin/sh\necho \"$@\" >> \"$D3C_LOG\"\n"
                             "case \"$1\" in\n"
                             "  ps) n=$(grep -c '^ps' \"$D3C_LOG\"); [ \"$n\" -le \"${D3C_PS_LEFT:-0}\" ] && printf 'c1\\n'; exit 0;;\n"
                             "  rm) exit 1;;\nesac\nexit 0\n", encoding="utf-8")
(_d3c / "docker").chmod(0o755)
os.environ["D3C_LOG"] = str(_d3c / "log")
os.environ["D3C_PS_LEFT"] = "3"                    # ps 1~3번째 호출까지 c1 이 남아 있다 (제거 진행 중)
_t0 = time.time()
_ids = rbj.leak_check("R4c", docker_cmd=(str(_d3c / "docker"),))
_calls = (_d3c / "log").read_text().splitlines()
check("REQ-045: D3c rm -f 실패(제거 진행 중) → 라벨 범위 ps 가 빌 때까지 기다린 뒤 반환",
      (_ids, sum(1 for c in _calls if c.startswith("ps")) >= 4, time.time() - _t0 < 10), (["c1"], True, True))
(_d3c / "log").write_text("")
os.environ["D3C_PS_LEFT"] = "1000"                 # 끝내 사라지지 않음 → 유계 시간 뒤 반환
_t0 = time.time()
_ids = rbj.leak_check("R4c", docker_cmd=(str(_d3c / "docker"),), settle_timeout=1)
check("REQ-045: D3c 끝내 남는 컨테이너 → settle_timeout 안에서 반환 (무한 대기 없음)", (_ids, time.time() - _t0 < 5), (["c1"], True))
del os.environ["D3C_LOG"], os.environ["D3C_PS_LEFT"]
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

# ─── 4d Task 8: 지원 클래스 Java 8 — javac --release 8 (REQ-601a), J8·J8Http 동작 JDK 17·8 (REQ-601b) ───
import struct as _struct
from common_lib import java_level as _jl
_J8_DEFAULT_HOME = (Path(__import__("os").environ.get("BBTG_JVM_DIR") or (Path.home() / "Library/Java/JavaVirtualMachines"))) / "corretto-1.8.0_382/Contents/Home"   # 계획 Global Constraints J8 (temurin-8 은 x86_64)
_JDK8_HOME = os.environ.get("BBTG_JDK8_HOME") or (str(_J8_DEFAULT_HOME) if (_J8_DEFAULT_HOME / "bin" / "java").exists() else "")
_J8_PKG = "bbtg.selftest"
_J8_FAMILY = ((TEMPLATES, ("BatchLauncher", "BatchMeta", "Db")), (COMMON_TEMPLATES, ("TestSchema", "SchemaDb", "J8", "J8Http")))
_J8_CP = [p for p in (Path.home() / ".m2/repository/org/junit/jupiter/junit-jupiter-api/5.10.2/junit-jupiter-api-5.10.2.jar",
                      Path.home() / ".m2/repository/com/mysql/mysql-connector-j/8.3.0/mysql-connector-j-8.3.0.jar") if p.exists()]


def _class_majors(root):
    out = {}
    for f in sorted(Path(root).rglob("*.class")):
        with open(f, "rb") as fh:
            out[f.relative_to(root).as_posix()] = _struct.unpack(">I", fh.read(8)[4:])[0]
    return out


def _j8_javac(files, dest, cp=()):
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [JAVAC, "--release", "8", "-encoding", "UTF-8"] + _jl.javac_common_flags(_javac_major(JAVAC), 8) \
        + (["-cp", os.pathsep.join(str(p) for p in cp)] if cp else []) + ["-d", str(dest)] + [str(f) for f in files]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=300)


if _JAVA_SKIP_REASON:
    skip("REQ-601a/601b (javac --release 8, J8Probe)", _JAVA_SKIP_REASON)
else:
    _j8src = Path(tempfile.mkdtemp(prefix="rbj-j8-src-"))
    _j8files = []
    for _d, _names in _J8_FAMILY:
        for _n in _names:
            _f = _j8src / (_n + ".java")
            _t = (_d / (_n + ".java")).read_text(encoding="utf-8") if (_d / (_n + ".java")).exists() else "/* missing template %s */\n" % _n
            _f.write_text(_t.replace("${PACKAGE}", _J8_PKG), encoding="utf-8")
            _j8files.append(_f)
    _j8cls = Path(tempfile.mkdtemp(prefix="rbj-j8-cls-"))
    _j8c = _j8_javac(_j8files, _j8cls, _J8_CP)
    _j8maj = _class_majors(_j8cls)
    check("REQ-601a: javac --release 8 compiles common java_templates + batch templates + J8/J8Http (0 errors)",
          (_j8c.returncode, [l for l in (_j8c.stderr or "").splitlines() if ": error:" in l][:20],
           sorted({k.split("$")[0].split("/")[-1].replace(".class", "") for k in _j8maj}), sorted(set(_j8maj.values()))),
          (0, [], sorted(n for _, ns in _J8_FAMILY for n in ns), [52]))
    # J8Probe — 같은 바이트코드(--release 8)를 JDK 17 java 와 BBTG_JDK8_HOME/bin/java 로
    _j8pc = _j8_javac([_j8src / "J8.java", _j8src / "J8Http.java", SUPPORT / "J8Probe.java"], _j8cls / "probe")
    _J8_EXPECTED = [
        "listOf(1,2)=[1, 2]", "listOf(1,2).add=UnsupportedOperationException", "listOf(null)=NullPointerException", "listOf().size=0",
        'mapOf(a,1,b,2)="{a=1, b=2}"', "mapOf.put=UnsupportedOperationException", "mapOf(odd)=IllegalArgumentException",
        "mapOf(dup)=IllegalArgumentException", "mapOf(nullValue)=NullPointerException",
        "setOf(x).contains=true", "setOf(dup)=IllegalArgumentException", "setOf.add=UnsupportedOperationException",
        'isBlank("")=true', 'isBlank(" \\t")=true', 'isBlank(" a ")=false', "isBlank(\\u2003)=true", "isBlank(null)=NullPointerException",
        'strip(" a ")="a"', 'strip(\\u2003a\\u2003)="a"', 'strip(\\u00a0a)="\\u00a0a"', 'stripLeading("  a ")="a "', 'stripTrailing("  a ")="  a"',
        'strip("   ")=""', 'repeat("ab",3)="ababab"', 'repeat("ab",0)=""', 'repeat("x",-1)=IllegalArgumentException',
        'lines("a\\nb\\r\\nc")=[a, b, c]', 'lines("a\\n\\nb\\n")="[a, , b]"', 'lines("a\\rb\\r")=[a, b]', 'lines("")=[]',
        'readString(utf8)="h\\u00e9llo\\u000a\\ud83d\\ude00"', "readString(malformed)=MalformedInputException",
        'writeString+read="[120, -61, -87, 10]"', "writeString(loneSurrogate)=UnmappableCharacterException",
        'readAllBytes(3)="[1, 2, 3]"', "readAllBytes(100000).length=100000", 'transferTo(5)="5:hello"',
        "copyOf([a,b])=[a, b]", "copyOf.add=UnsupportedOperationException", "copyOf(null elem)=NullPointerException", "listOf.equals(ArrayList)=true",
    ]
    _J8_HTTP_EXPECTED = [
        'GET utf8="200 h\\u00e9llo \\ud55c"', 'GET latin="200 caf\\u00e9"', 'GET nocharset="200 {"k":"\\u00e9"}"',
        'POST echo="201 POST|application/json|null|{"v":"\\u00e9"}"', 'DELETE echo="201 DELETE|null|null|"',
        'SEND PUT echo="201 PUT|text/plain|x1|b\\u00e9"', 
        "SEND GET+body=IllegalArgumentException", "SEND DELETE+body=IllegalArgumentException", "SEND PATCH=IllegalArgumentException",
        'GET redirect="302 moved location=[/utf8]"',
        'GET fail="500 boom \\u00e9"', 'GET missing="404 "', 'headers ci="[text/plain; charset=UTF-8],[text/plain; charset=UTF-8],nullKey=false"',
        "headers immutable=UnsupportedOperationException", "GET slow timeout=SocketTimeoutException", "timeout within 2500ms=true",
    ]

    def _probe(java, mode):
        if _j8pc.returncode != 0:
            return ["<compile failed> " + (_j8pc.stderr or "")[-400:]]
        r = subprocess.run([java, "-cp", str(_j8cls / "probe"), "bbtg.selftest.J8Probe", mode], capture_output=True, text=True, timeout=120)
        return r.stdout.splitlines() + ([] if r.returncode == 0 else ["<exit %d> %s" % (r.returncode, r.stderr[-400:])])

    _b17, _bref, _h17 = _probe(JAVA, "behavior"), _probe(JAVA, "behavior-ref"), _probe(JAVA, "http")
    _j8java = str(Path(_JDK8_HOME) / "bin" / "java") if _JDK8_HOME else ""
    _j8ok = bool(_j8java) and subprocess.run([_j8java, "-version"], capture_output=True, text=True).returncode == 0
    if not _j8ok:
        skip("REQ-601b (JDK 8 run)", "SKIP: BBTG_JDK8_HOME — JDK 8 java 없음/실행 불가 (%s)" % (_JDK8_HOME or "unset"))
        _b8, _h8 = _b17, _h17
    else:
        _b8, _h8 = _probe(_j8java, "behavior"), _probe(_j8java, "http")
    check("REQ-601b: J8Probe behavior on JDK 17 and JDK 8",
          (_b17 == _J8_EXPECTED, _bref == _J8_EXPECTED, _b8 == _b17, [l for l in _b17 if l not in _J8_EXPECTED], [l for l in _bref if l not in _J8_EXPECTED],
           [l for l in _b8 if l not in _J8_EXPECTED]),
          (True, True, True, [], [], []))
    check("REQ-601b: J8Http GET/POST/DELETE against local HttpServer — status, body (UTF-8 and ISO-8859-1 charset), timeout → SocketTimeoutException, "
          "302 not followed (status 302), 500 body from error stream",
          (_h17 == _J8_HTTP_EXPECTED, _h8 == _h17, [l for l in _h17 if l not in _J8_HTTP_EXPECTED], [l for l in _h8 if l not in _J8_HTTP_EXPECTED]),
          (True, True, [], []))
    check("REQ-601b: J8Http.send refuses GET/DELETE with a body and PATCH (IllegalArgumentException) on JDK 17 and JDK 8",
          ([l for l in _h17 if l.startswith("SEND ") and "+body" in l or l.startswith("SEND PATCH")],
           [l for l in _h8 if l.startswith("SEND ") and "+body" in l or l.startswith("SEND PATCH")]),
          (["SEND GET+body=IllegalArgumentException", "SEND DELETE+body=IllegalArgumentException", "SEND PATCH=IllegalArgumentException"],) * 2)
    if _j8ok:
        print("  J8Probe JDK 8 (%s): behavior %d lines, http %d lines" % (_JDK8_HOME, len(_b8), len(_h8)))

if _JAVA_SKIP_REASON:
    skip("REQ-052/028/026/046/047/039", _JAVA_SKIP_REASON)
else:
    _cls = Path(tempfile.mkdtemp())
    for t in ("BatchLauncher.java", "BatchMeta.java"):
        (_cls / t).write_text((TEMPLATES / t).read_text(encoding="utf-8").replace("package ${PACKAGE};", ""), encoding="utf-8")
    for t in ("TestSchema.java", "SchemaDb.java", "J8.java", "J8Http.java"):   # 4c: launchPlainMain 이 TestSchema 를 받는다; 4d: J8·J8Http (common_lib/java_templates)
        (_cls / t).write_text((COMMON_TEMPLATES / t).read_text(encoding="utf-8").replace("package ${PACKAGE};", ""), encoding="utf-8") if (COMMON_TEMPLATES / t).exists() else None
    # 4d Task 8 (REQ-601b): 기존 Java 블록 전체를 --release 8 로 컴파일한 템플릿으로 돌린다 (green before and after — 4c 까지는 기본 release)
    r = _j8_javac([_cls / t for t in ("BatchLauncher.java", "BatchMeta.java", "TestSchema.java", "SchemaDb.java", "J8.java", "J8Http.java")], _cls)
    check("REQ-052: 템플릿 컴파일", r.returncode, 0)
    if r.returncode != 0:
        print("  ❌ 템플릿 컴파일 실패 — 이후 Java 케이스를 중단합니다\n%s" % r.stderr[-3000:])
        for _name, _passed, _actual, _expected in _results:
            if not _passed: print("  ❌ %s\n     actual:   %r\n     expected: %r" % (_name, _actual, _expected))
        sys.exit(1)
    _legacy_java_start = len(_results)
    argv = json.dumps(["docker", "compose", "-f", "/tmp/my dir/docker-compose.yml", "-p", "p1", "run", "--rm"])
    r = subprocess.run([JAVA, "-Dtest.run.id=R1", "-Dtest.batch.launch-argv=" + argv, "-Dtest.batch.jacoco-opts=-javaagent:/j.jar=destfile=/o/batch-${TID}.exec",
                        "-cp", str(_cls), "BatchLauncher", "--dry-run", "T9", "--spring.batch.job.name=j", "k=v"], capture_output=True, text=True)
    toks = r.stdout.split("\n")
    check("REQ-052: 공백 포함 compose 경로 보존", "/tmp/my dir/docker-compose.yml" in toks, True)
    check("REQ-052: --name/--label/-e 가 run 뒤", toks.index("--name") > toks.index("run") and toks[toks.index("--name") + 1] == "bbtg-R1-T9" and "bbtg.run=R1" in toks and toks[toks.index("-e") + 1] == "JAVA_TOOL_OPTIONS" and "ENV JAVA_TOOL_OPTIONS=-javaagent:/j.jar=destfile=/o/batch-T9.exec" in toks, True)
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
    # Task 18: F2 동시 launch 의 JobRepository 생성 직렬화(메타 생성 게이트) — MySQL SERIALIZABLE createJobInstance 가
    # 빈 BATCH_JOB_INSTANCE 의 supremum gap lock 에서 교착해 한쪽 컨테이너가 메타 없이 exit 1 로 끝났다(E2E-F2 간헐 실패 재현).
    subprocess.run([JAVAC, "-cp", str(_cls), "-d", str(_cls), str(SUPPORT / "MetaGateProbe.java")], check=True)

    def _gate_run(gate, mode="meta", extra=(), props_extra=(), raw=False):
        d = Path(tempfile.mkdtemp())
        argv = json.dumps([sys.executable, str(SUPPORT / "meta_gate_app.py"), str(d), mode])
        props = ["-Dtest.run.id=RG", "-Dtest.batch.launch-argv=" + argv, "-Dtest.batch.run-dir=" + str(d / "runs"), "-Dtest.batch.docker-bin=" + _fake]
        props += ([] if gate is None else ["-Dtest.batch.meta-gate=" + gate]) + list(props_extra)
        r = subprocess.run([JAVA] + props + ["-cp", str(_cls), "MetaGateProbe", str(d)] + list(extra), capture_output=True, text=True, timeout=120)
        evs = [l.split() for l in (d / "events.log").read_text().splitlines()] if (d / "events.log").exists() else []
        start = {t: float(x) for k, t, x in evs if k == "S"}
        release = {}
        for k, t, x in evs:
            if k in ("M", "E") and t not in release:
                release[t] = float(x)
        order = sorted(start, key=start.get)
        end = {t: float(x) for k, t, x in evs if k == "E"}
        overlaps = sum(1 for a, b in zip(order, order[1:]) if start[b] < release.get(a, 0.0))
        bodies = sum(1 for a, b in zip(order, order[1:]) if start[b] < end.get(a, 0.0))      # 다음 시작이 앞 실행의 끝보다 이르다 = Job 본문 병렬 유지
        exits = (r.stdout.strip().split("EXITS=")[-1] if "EXITS=" in r.stdout else r.stdout + r.stderr)
        if raw:
            return r, start
        return overlaps, exits, len(start), bodies

    _on = _gate_run("on")
    check("REQ-530a(T18): 메타 게이트 on — 동시 F2 launch 3개의 시작이 앞 실행의 메타 기록 뒤로 직렬화된다(겹침 0, 모두 exit 0)",
          _on[:3], (0, "0,0,0", 3))
    check("REQ-530a(T18): 메타 게이트는 메타가 보이면 바로 놓는다 — Job 본문은 병렬 그대로(다음 시작이 앞 실행 끝보다 이르다)",
          _on[3] >= 1, True)
    _off = _gate_run("off")
    check("REQ-530a(T18): 메타 게이트 off — 같은 가짜 앱이 겹쳐 시작한다(위 단언이 공허하지 않음, green before and after)",
          (_off[0] >= 1, _off[1], _off[2]), (True, "0,0,0", 3))
    check("REQ-530a(T18): 메타 없이 끝난 실행(validator 거부 등)은 종료 시 게이트를 놓는다 — 교착 없이 모두 exit 1",
          _gate_run("on", "nometa")[:3], (0, "1,1,1", 3))
    _fp = _gate_run("on", extra=("fail-probe",))
    check("REQ-530a(T18): 메타 조회 오류 → 게이트를 바로 놓는다(fail open — 시작이 겹친다, 결과 그대로)", (_fp[0] >= 1, _fp[1], _fp[2]), (True, "0,0,0", 3))
    _fpw = _gate_run("on", extra=("fail-probe",), raw=True)[0]
    check("REQ-530a(final #2): 메타 조회 오류 → JVM 당 WARN 1줄 '[bbtg] batch meta gate disabled: <reason>' (launch 3번이어도 1줄)",
          [l.startswith("[bbtg] batch meta gate disabled: ") and "probe down" in l for l in _fpw.stderr.splitlines() if "meta gate disabled" in l], [True])
    _fms = _gate_run(None, props_extra=("-Dtest.batch.forms=required", "-Dtest.batch.jvm-props={}"))
    _fnone = _gate_run(None)
    check("REQ-530a(T18 #4): 게이트 기본값 — test.batch.forms=required 면 직렬화(겹침 0), 표식이 없으면(F1 Boot·HTTP 경로) 겹친다",
          ((_fms[0], _fms[1]), (_fnone[0] >= 1, _fnone[1])), ((0, "0,0,0"), (True, "0,0,0")))
    _mr = _gate_run("on", extra=("missing",), raw=True)[0]
    _mo = _mr.stdout.strip().split("MISSING=")[-1]
    check("REQ-530a(T18 #1): 실행 파일이 없어 시작에 실패한 launch 는 게이트를 놓는다 — 다른 스레드의 다음 launch 가 막히지 않는다",
          (_mo.split(";SECOND=")[0].startswith("IOException:"), _mo.split(";SECOND=")[-1]), (True, "exit:0"))
    _hr, _hs = _gate_run("on", "hangfirst", extra=("hangfirst",), raw=True)
    _ho = _hr.stdout.strip().split("GATE_TIMEOUT=")[-1]
    _gap = (_hs.get("TG1", 0) - _hs.get("TG0", 0)) if "TG0" in _hs and "TG1" in _hs else -1
    check("REQ-530a(T18 #1): 메타를 쓰지 않는 실행의 시한(< 60초)이 지나면 게이트를 놓는다 — 다음 launch 는 그 시한 뒤 바로 시작",
          (_ho.split(";SECOND=")[0].startswith("AssertionError:batch timeout"), _ho.split(";SECOND=")[-1], 1.5 <= _gap <= 6.0),
          (True, "exit:0", True))
    _br = _gate_run("on", "hangfirst", extra=("bounded",), raw=True)[0]
    _bo = _br.stdout.strip().split("BOUNDED=")[-1]
    check("REQ-530a(T18 #2): 게이트 대기는 launch 시한으로 묶인다 — 시한 안에 못 잡으면 분명한 문구로 실패",
          (_bo.startswith("AssertionError:batch meta gate wait timed out after PT1S"), "TG1" in _bo or "tid" in _bo), (True, True))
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
    check("REQ-523a·b: -D 는 JaCoCo 뒤 JAVA_TOOL_OPTIONS 로 병합, & ? 포함 URL 통과 (Review Focus 1)", next((x for x in _t if x.startswith("ENV JAVA_TOOL_OPTIONS=")), ""),
          "ENV JAVA_TOOL_OPTIONS=-javaagent:/j.jar=destfile=/o/batch-T9.exec -Dbatch.db.url=jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC&useSSL=false"
          " -Dbatch.db.password=*** -Dpartner.base-url=http://wiremock:8080/t/T9")   # F5: dry-run 출력은 마스킹
    _after = _t[_t.index("batch") + 1:] if "batch" in _t else []
    check("REQ-523a: 앱 인자 첫 항목 = main FQN, -D 는 앱 인자에 없다", (_after, any(x.startswith("-D") for x in _after)),
          (["com.example.plain.SettleMain", "settle", "bbtg.tid=T9"], False))
    check("REQ-526c: jvm-props 없을 때 JAVA_TOOL_OPTIONS 값 불변", next((x for x in _dry({"test.batch.jacoco-opts": "-javaagent:/j.jar"}, "T9", "x") if x.startswith("ENV JAVA_TOOL_OPTIONS=")), ""),
          "ENV JAVA_TOOL_OPTIONS=-javaagent:/j.jar")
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
    _lrec = json.loads((_lruns / "T8.leak").read_text(encoding="utf-8")) if (_lruns / "T8.leak").exists() else {}
    # 4b Task 13(4a 후속 15): 실행 기록이 없는 tid 의 leak 은 <tid>.leak 표식 — <tid>.json(실행 기록, runs 집계 대상)을 만들지 않는다
    check("REQ-524a: overlay 삭제 실패 → false + leak 표식(<tid>.leak, leak:true), 실행 기록 없음 (Review Focus 3)",
          ("REMOVED=false" in _rm8.stdout, _lrec.get("leak"), (_lruns / "T8.json").exists(), rbj.record_leaks(_lruns)), (True, True, False, ["T8"]))
    shutil.rmtree(_ov, ignore_errors=True)
    # ─── 4a fix round 1: 엄격 JSON·비밀 값/키·forced·루트 유지 (#3, #7, #8) ───
    check("REQ-523a(#8): 값이 문자열이 아닌 jvm-props → 거부 (-Da=b 로 오파싱 금지)", "JSON" in (_dry({"test.batch.jvm-props": '{"a":1,"b":2}'}, "T9", "x") or ["ERR:"])[-1], True)
    check("REQ-523a(#8): JSON 객체가 아닌 jvm-props → 거부 (빈 맵으로 통과 금지)", "JSON" in (_dry({"test.batch.jvm-props": "not json"}, "T9", "x") or ["ERR:"])[-1], True)
    check("REQ-523a(#8): 구분자 오류 jvm-props → 거부", "JSON" in (_dry({"test.batch.jvm-props": '{"a" "b"}'}, "T9", "x") or ["ERR:"])[-1], True)
    check("REQ-523a(#8): 빈 객체는 허용", [x for x in _dry({"test.batch.jvm-props": "{}", "test.batch.jacoco-opts": "-javaagent:/j.jar"}, "T9", "x") if x.startswith("ENV JAVA_TOOL_OPTIONS=")], ["ENV JAVA_TOOL_OPTIONS=-javaagent:/j.jar"])
    for _k in ("db.pass", "datasource.pwd", "db.credential"):
        _e = _dry({"test.batch.jvm-props": json.dumps({_k: "bad value9"}), "test.batch.secret-keys": json.dumps([_k])}, "T9", "x")
        check("REQ-523a(#3): 비밀 키 목록의 %s 값은 거부 메시지에 없다" % _k, (_e[-1].startswith("ERR:"), "bad value9" in " ".join(_e), _k + "=***" in _e[-1]), (True, False, True))
    _e2 = _dry({"test.batch.jvm-props": json.dumps({"datasource.pwd": "bad value9"})}, "T9", "x")
    check("REQ-523a(#3): 키 패턴(pwd)만으로도 거부 메시지에서 가린다", "bad value9" in " ".join(_e2), False)
    # ─── 최종 수정 F5: 비밀이 든 값은 env 로만 — BatchLauncher 는 -D 가 없으면 env(BBTG_BATCH_*)를 읽고, docker argv 에는 -e JAVA_TOOL_OPTIONS(이름만) ───
    def _dry_env(env: dict, props: dict, tid: str, *app_args):
        argv = [JAVA, "-Dfile.encoding=UTF-8", "-Dsun.stdout.encoding=UTF-8"] + ["-D%s=%s" % kv for kv in props.items()] + ["-cp", str(_cls), "BatchLauncher", "--dry-run", tid] + list(app_args)
        r = subprocess.run(argv, capture_output=True, text=True, timeout=60, env=dict(os.environ, **env))
        return [t for t in r.stdout.split("\n") if t], r
    _fenv5 = {"BBTG_BATCH_JVM_PROPS": json.dumps({"batch.db.password": "p@ss%1", "batch.db.url": "jdbc:mysql://db:3306/plaindb", "db.pass": "rolepw9"}),
              "BBTG_BATCH_SECRET_VALUES": json.dumps(["p@ss%1", "rolepw9"])}
    _t5, _r5 = _dry_env(_fenv5, {"test.run.id": "R1", "test.batch.secret-keys": json.dumps(["db.pass"])}, "T9", "com.example.plain.SettleMain", "settle")
    _argv5 = _t5[_t5.index("docker"):] if "docker" in _t5 else _t5
    check("REQ-523a(F5): dry-run — argv 는 -e JAVA_TOOL_OPTIONS(이름만), 값은 ENV 줄(마스킹), 비밀 리터럴은 출력 어디에도 없다",
          ("-e" in _argv5 and _argv5[_argv5.index("-e") + 1] == "JAVA_TOOL_OPTIONS", any("-D" in x for x in _argv5),
           next((x for x in _t5 if x.startswith("ENV JAVA_TOOL_OPTIONS=")), ""), "p@ss%1" in _r5.stdout + _r5.stderr, "rolepw9" in _r5.stdout + _r5.stderr),
          (True, False, "ENV JAVA_TOOL_OPTIONS=-Dbatch.db.password=*** -Dbatch.db.url=jdbc:mysql://db:3306/plaindb -Ddb.pass=***", False, False))
    _lr5 = Path(tempfile.mkdtemp())
    subprocess.run([JAVA, "-Dtest.batch.launch-argv=" + json.dumps(["sh", "-c", "echo JTO=[$JAVA_TOOL_OPTIONS]", "x"]), "-Dtest.batch.run-dir=" + str(_lr5),
                    "-cp", str(_cls), "BatchLauncher", "--launch", "T13", "60"], capture_output=True, text=True, timeout=60,
                   env=dict(os.environ, BBTG_BATCH_JVM_PROPS=json.dumps({"a.b": "c-${TID}"})))
    _lrec5 = json.loads((_lr5 / "T13.json").read_text(encoding="utf-8")) if (_lr5 / "T13.json").exists() else {}
    check("REQ-523a(F5): launch 는 JAVA_TOOL_OPTIONS 값을 자식 프로세스 env 로 넘긴다 (${TID} 치환)", "JTO=[-Da.b=c-T13]" in _lrec5.get("stdout_tail", ""), True)
    _ov5 = Path(tempfile.mkdtemp())
    _w5 = subprocess.run([JAVA, "-Dtest.batch.overlay-dir=" + str(_ov5), "-cp", str(_cls), "BatchLauncher", "--overlay", "T14", "a.properties"], capture_output=True, text=True, timeout=60,
                         env=dict(os.environ, BBTG_BATCH_OVERLAY_FILES=json.dumps({"a.properties": "k=${TID}\n"})))
    check("REQ-524a(F5): overlay-files 내용도 env(BBTG_BATCH_OVERLAY_FILES)에서 읽는다", (_w5.returncode, (_ov5 / "T14/a.properties").read_text(encoding="utf-8") if (_ov5 / "T14/a.properties").exists() else None),
          (0, "k=T14\n"))
    shutil.rmtree(_ov5, ignore_errors=True)
    # 재리뷰 N2: 표식(-Dtest.batch.forms=required)이 있는데 테스트 JVM 이 BBTG_BATCH_* env 를 상속하지 못하면 조용히 {} 로 돌지 않는다
    _clean = {k: v for k, v in os.environ.items() if not k.startswith("BBTG_BATCH_")}

    def _jn2(props, env, *args):
        return subprocess.run([JAVA] + ["-D%s=%s" % kv for kv in props.items()] + ["-cp", str(_cls), "BatchLauncher"] + list(args),
                              capture_output=True, text=True, timeout=60, env=dict(_clean, **env))
    _n2a = _jn2({"test.run.id": "R1", "test.batch.forms": "required"}, {}, "--dry-run", "T9", "x")
    check("REQ-523a(N2): 표식 + BBTG_BATCH_JVM_PROPS 없음 → IllegalStateException(원인: env 미상속, surefire excludedEnvironmentVariables / --test-cmd 안내)",
          (_n2a.returncode != 0, "IllegalStateException" in _n2a.stderr, "BBTG_BATCH_JVM_PROPS" in _n2a.stderr, "excludedEnvironmentVariables" in _n2a.stderr and "--test-cmd" in _n2a.stderr),
          (True, True, True, True))
    _n2b = _jn2({"test.run.id": "R1", "test.batch.forms": "required"}, {"BBTG_BATCH_JVM_PROPS": json.dumps({"a.b": "c"})}, "--dry-run", "T9", "x")
    check("REQ-523a(N2): 표식 + env 있음 → 정상 조립", (_n2b.returncode, "ENV JAVA_TOOL_OPTIONS=-Da.b=c" in _n2b.stdout), (0, True))
    _n2c = _jn2({"test.run.id": "R1"}, {}, "--dry-run", "T9", "x")
    check("REQ-526c(N2): 표식 없음(Boot) + env 없음 → 기존처럼 jvm-props {} 로 정상", _n2c.returncode, 0)
    _ov6 = Path(tempfile.mkdtemp())
    _n2d = _jn2({"test.batch.forms": "required", "test.batch.overlay-dir": str(_ov6)}, {"BBTG_BATCH_JVM_PROPS": "{}"}, "--overlay", "T15", "a.properties")
    check("REQ-524a(N2): 표식 + overlay 쓰기인데 BBTG_BATCH_OVERLAY_FILES 없음 → IllegalStateException(env 미상속 안내)",
          (_n2d.returncode != 0, "IllegalStateException" in _n2d.stderr, "BBTG_BATCH_OVERLAY_FILES" in _n2d.stderr), (True, True, True))
    shutil.rmtree(_ov6, ignore_errors=True)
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
    # ─── 4c Task 12: BatchLauncher.launchPlainMain (1회 실행형 F9, spec §8.1, R-5·R-10) — 가짜 docker ───
    _osd = Path(tempfile.mkdtemp(prefix="rbj-os-"))
    for _sub in ("bm", "src/main/resources", "ov", "runs"):
        (_osd / _sub).mkdir(parents=True)
    (_osd / "src/main/resources/app.properties").write_text(
        "# app\ndb.url=jdbc:mysql://localhost:3306/app\ndb.user=app\ndb.password=app\npartner.base-url=http://partner.example:8080\n", encoding="utf-8")
    (_osd / "runtime.json").write_text(json.dumps({"runtime": "plain", "container_db": {"url": "jdbc:mysql://db:3306/app", "user": "app", "password": "apppw99"}}),
                                       encoding="utf-8")
    _ov_src = lambda k, r: {"key": k, "source": {"kind": "classpath_file", "file": "app.properties"}, "via": "overlay_file", "role": r}
    _os_entry = {"kind": "cron_main", "name": "com.example.os.ExportMain#export@0", "file_stem": "export-main-export", "scheduler": "one_shot",
                 "lifecycle": "terminating", "runtime": "plain", "launch": {"runtime_main": {"main": "com.example.os.ExportMain", "style": "plain", "args_format": ""}},
                 "overrides": [_ov_src("db.url", "db_url"), _ov_src("db.user", "db_user"), _ov_src("db.password", "db_password"),
                               _ov_src("partner.base-url", "base_url")],
                 "effects": {"tables": [{"name": "export_input", "access": "read"}, {"name": "export_result", "access": "insert"}], "url_properties": ["partner.base-url"]},
                 "external_isolation": {"mode": "url_prefix"}}
    _ping_entry = {"kind": "cron_main", "name": "com.example.ping.PingMain#ping@0", "file_stem": "ping-main-ping", "scheduler": "one_shot", "lifecycle": "terminating",
                   "runtime": "plain", "launch": {"runtime_main": {"main": "com.example.ping.PingMain", "style": "plain", "args_format": ""}},
                   "overrides": [{"key": "partner.base-url", "source": {"kind": "sysprop"}, "via": "jvm_sysprop", "role": "base_url"},
                                 {"key": "PARTNER_MODE", "source": {"kind": "sysenv"}, "via": "env", "role": "mode"},
                                 {"key": "PATH", "source": {"kind": "sysenv"}, "via": "env", "role": "mode"}],
                   "effects": {"tables": [], "url_properties": ["partner.base-url"]}, "external_isolation": {"mode": "url_prefix"}}
    (_osd / "bm/export-main-export.json").write_text(json.dumps(_os_entry), encoding="utf-8")
    (_osd / "bm/ping-main-ping.json").write_text(json.dumps(_ping_entry), encoding="utf-8")
    _osp = {"test.run.id": "R1", "test.batch.batch-map-dir": str(_osd / "bm"), "test.batch.runtime-json": str(_osd / "runtime.json"),
            "test.batch.project-dir": str(_osd), "test.batch.overlay-dir": str(_osd / "ov"), "test.batch.run-dir": str(_osd / "runs"),
            "test.batch.docker-bin": _fake}

    def _osj(args, props=None, timeout=60):
        return subprocess.run([JAVA, "-Dfile.encoding=UTF-8", "-Dsun.stdout.encoding=UTF-8", "-Dsun.stderr.encoding=UTF-8"]
                              + ["-D%s=%s" % kv for kv in dict(_osp, **(props or {})).items()] + ["-cp", str(_cls), "BatchLauncher"] + list(args),
                              capture_output=True, text=True, timeout=timeout)
    _SURL = "jdbc:mysql://db:3306/app_T9?connectionTimeZone=UTC"
    _pd = _osj(["--plain-dry-run", "T9", "export-main-export", _SURL]).stdout.split("\n")
    _bi = _pd.index("batch") if "batch" in _pd else -1
    check("REQ-534d: launchPlainMain argv — batch service, main FQN, schema JDBC URL role, /t/<tid> base url, overlay mount",
          (_pd[_bi + 1:_bi + 2], _pd[_pd.index("--name") + 1] if "--name" in _pd else None, "bbtg.run=R1" in _pd, "%s/T9:/bbtg-overlay:ro" % (_osd / "ov") in _pd,
           "OVERLAY app.properties db.url=" + _SURL in _pd, "OVERLAY app.properties partner.base-url=http://wiremock:8080/t/T9" in _pd,
           "OVERLAY app.properties db.user=app" in _pd, any("apppw99" in x for x in _pd), any("bbtg.tid" in x for x in _pd)),
          (["com.example.os.ExportMain"], "bbtg-R1-T9", True, True, True, True, True, False, False))
    _pp2 = _osj(["--plain-dry-run", "T9", "ping-main-ping", "-", "PARTNER_MODE=fast"]).stdout.split("\n")
    check("REQ-534d: launchPlainMain via jvm_sysprop → JAVA_TOOL_OPTIONS, env → -e <name> (value in child env), HTTP-only entry needs no schema",
          ("ENV JAVA_TOOL_OPTIONS=-Dpartner.base-url=http://wiremock:8080/t/T9" in _pp2, "ENV PARTNER_MODE=fast" in _pp2,
           _pp2[_pp2.index("PARTNER_MODE") - 1] == "-e" if "PARTNER_MODE" in _pp2 else False, any(x.startswith("-v") for x in _pp2), _pp2[-2:]),
          (True, True, True, False, ["com.example.ping.PingMain", ""]))
    _pe = _osj(["--plain-dry-run", "T9", "ping-main-ping", "-", "PATH=/evil"])
    check("REQ-534d: launchPlainMain env override key on the host deny list → IllegalArgumentException",
          (_pe.returncode != 0, "IllegalArgumentException" in _pe.stderr and "env override key not allowed: PATH" in _pe.stderr), (True, True))
    _pu = _osj(["--plain-dry-run", "T9", "export-main-export", _SURL, "nope.key=1"])
    _pdb = _osj(["--plain-dry-run", "T9", "export-main-export", _SURL, "db.url=jdbc:mysql://elsewhere/x"])
    check("REQ-534d: unknown/DB override key → IllegalArgumentException",
          ("IllegalArgumentException: unknown override key nope.key" in _pu.stderr, "IllegalArgumentException" in _pdb.stderr and "DB 키 db.url" in _pdb.stderr),
          (True, True))
    _pn = _osj(["--plain-dry-run", "T9", "export-main-export", "-"])
    check("REQ-534d: schema null with DB effects → IllegalStateException",
          (_pn.returncode != 0, "IllegalStateException" in _pn.stderr and "has DB effects but schema is null" in _pn.stderr), (True, True))
    _nodb = dict(_os_entry, file_stem="nodb-main-x", overrides=[_ov_src("partner.base-url", "base_url")])
    (_osd / "bm/nodb-main-x.json").write_text(json.dumps(_nodb), encoding="utf-8")
    os.environ["FAKE_DOCKER_LOG"] = str(_osd / "docker-nodb.log")
    _pnd = _osj(["--plain-dry-run", "T9", "nodb-main-x", _SURL])
    _pndl = _osj(["--plain-launch", "T9", "nodb-main-x", "60"])
    check("REQ-534d: DB effects but no db_url override in batch-map → IllegalStateException, no docker call",
          ("IllegalStateException" in _pnd.stderr and "no db_url override" in _pnd.stderr, "IllegalStateException" in _pndl.stderr,
           (_osd / "docker-nodb.log").exists()), (True, True, False))
    os.environ["FAKE_DOCKER_LOG"] = str(_osd / "docker-to.log")
    _pt = [_osj(["--plain-launch", "T7", "ping-main-ping", s]) for s in ("601", "0")]
    check("REQ-534d: launchPlainMain timeout > 10min → IllegalArgumentException",
          ([("IllegalArgumentException" in x.stderr and "<= 10 minutes" in x.stderr) for x in _pt], (_osd / "docker-to.log").exists(),
           sorted(p.name for p in (_osd / "runs").iterdir())), ([True, True], False, []))
    _slow_os = {"test.batch.launch-argv": slow_argv}
    os.environ["FAKE_DOCKER_LOG"] = str(_osd / "docker.log")
    _ptl = _osj(["--plain-launch", "T8", "ping-main-ping", "1"], _slow_os)
    _trec = json.loads((_osd / "runs/T8.json").read_text(encoding="utf-8")) if (_osd / "runs/T8.json").exists() else {}
    check("REQ-534d: launchPlainMain timeout → destroy + docker rm + run record TIMEOUT forced",
          ("one-shot timeout after PT1S" in _ptl.stderr, "rm -f bbtg-R1-T8" in ((_osd / "docker.log").read_text() if (_osd / "docker.log").exists() else ""),
           (_trec.get("state"), _trec.get("exit_code"), _trec.get("forced"), _trec.get("leak"), _trec.get("args"))),
          (True, True, ("TIMEOUT", -1, True, False, ["com.example.ping.PingMain"])))
    _t0 = time.time()
    _pts = _osj(["--plain-launch", "T5", "ping-main-ping", "1"], dict(_slow_os, **{"bbtg.selftest.tables-sleep-ms": "60000"}), timeout=90)
    _srec5 = json.loads((_osd / "runs/T5.json").read_text(encoding="utf-8")) if (_osd / "runs/T5.json").exists() else {}
    check("REQ-534d: timeout path bounds schema_tables capture (≤10s) → schema_tables null, timeout reported promptly",
          ("one-shot timeout" in _pts.stderr, time.time() - _t0 < 30, (_srec5.get("state"), _srec5.get("schema"), _srec5.get("schema_tables", "absent"))),
          (True, True, ("TIMEOUT", "S_T5", None)))
    os.environ["FAKE_DOCKER_RM_EXIT"] = "1"
    _ptk = _osj(["--plain-launch", "T6", "ping-main-ping", "1"], _slow_os)
    os.environ.pop("FAKE_DOCKER_RM_EXIT")
    _krec = json.loads((_osd / "runs/T6.json").read_text(encoding="utf-8")) if (_osd / "runs/T6.json").exists() else {}
    check("REQ-595a: launchPlainMain leak path calls markLeak",
          ("rm failed" in _ptk.stderr, (_krec.get("state"), _krec.get("forced"), _krec.get("leak")), rbj.record_leaks(_osd / "runs")),
          (True, ("TIMEOUT", True, True), ["T6"]))
    # ─── 4d Task 15: writePlainOverlay 원본 루트 — -Dbbtg.resource.roots (J8.resourceRoots, P-12) ───
    (_osd / "batch-app/src/res").mkdir(parents=True, exist_ok=True)
    (_osd / "batch-app/src/res/batch.properties").write_text("# b\npartner.base-url=http://partner.example:8080\n", encoding="utf-8")
    _rr_ov = lambda f: [{"key": "partner.base-url", "source": {"kind": "classpath_file", "file": f}, "via": "overlay_file", "role": "base_url"}]
    (_osd / "bm/ovroot-main-x.json").write_text(json.dumps(dict(_ping_entry, file_stem="ovroot-main-x", overrides=_rr_ov("batch.properties"))), encoding="utf-8")
    (_osd / "bm/ovdef-main-x.json").write_text(json.dumps(dict(_ping_entry, file_stem="ovdef-main-x", overrides=_rr_ov("app.properties"))), encoding="utf-8")
    _rr_ok = _osj(["--plain-launch", "T21", "ovroot-main-x", "1"], dict(_slow_os, **{"bbtg.resource.roots": os.pathsep.join(["x/res", "batch-app/src/res"])}))
    _rr_unset = _osj(["--plain-launch", "T22", "ovroot-main-x", "1"], _slow_os)
    _rr_wrong = _osj(["--plain-launch", "T23", "ovroot-main-x", "1"], dict(_slow_os, **{"bbtg.resource.roots": "x/res"}))
    check("REQ-589c: BatchLauncher.writePlainOverlay finds the original via -Dbbtg.resource.roots=batch-app/src/res, falls back to src/main/resources when unset",
          ("override_unverified" in _rr_ok.stderr, "one-shot timeout" in _rr_ok.stderr,
           "override_unverified: original batch.properties not found under src/main/resources (cannot build a full overlay)" in _rr_unset.stderr,
           "override_unverified: original batch.properties not found under x/res (cannot build a full overlay)" in _rr_wrong.stderr),
          (False, True, True, True))
    _rr_def = _osj(["--plain-launch", "T24", "ovdef-main-x", "1"], _slow_os)
    check("REQ-589c: BatchLauncher.writePlainOverlay without bbtg.resource.roots reads src/main/resources (green before and after)",
          ("override_unverified" in _rr_def.stderr, "one-shot timeout" in _rr_def.stderr), (False, True))
    _jb = subprocess.run([JAVA, '-Dtest.batch.jvm-props={"BBTG.Agent.Test.fail-cron":"1"}', "-cp", str(_cls), "BatchLauncher", "--dry-run", "T9"],
                         capture_output=True, text=True, timeout=60)
    _jok = subprocess.run([JAVA, '-Dtest.batch.jvm-props={"bbtg.agent.period":"1"}', "-cp", str(_cls), "BatchLauncher", "--dry-run", "T9"],
                          capture_output=True, text=True, timeout=60)
    check("REQ-534b(T9-c): BatchLauncher.jvmPropsOf rejects bbtg.agent.test. -D keys (case-insensitive); other bbtg.agent. keys pass",
          ("IllegalArgumentException" in _jb.stderr and "agent test switch prefix" in _jb.stderr, _jok.returncode,
           "ENV JAVA_TOOL_OPTIONS=-Dbbtg.agent.period=1" in _jok.stdout.split("\n")), (True, 0, True))
    import re
    from common_lib import config_sources as _cs
    _bl_src = (TEMPLATES / "BatchLauncher.java").read_text(encoding="utf-8")
    _bjp = re.search(r"ENV_KEY_DENY_PREFIXES\s*=\s*\{([^}]*)\}", _bl_src)
    _bjn = re.search(r"ENV_KEY_DENY_NAMES\s*=\s*(?:java\.util\.Set\.of|J8\.setOf)\(([^)]*)\)", _bl_src)   # 4d: Java 8 변환 뒤 J8.setOf
    check("REQ-534d: BatchLauncher ENV_KEY_DENY_* and AGENT_TEST_PREFIX == Python config_sources",
          (re.findall(r'"([^"]+)"', _bjp.group(1)) if _bjp else None, sorted(re.findall(r'"([^"]+)"', _bjn.group(1))) if _bjn else None,
           re.findall(r'AGENT_TEST_PREFIX = "([^"]+)"', _bl_src)),
          (list(_cs.ENV_KEY_DENY_PREFIXES), sorted(_cs.ENV_KEY_DENY_NAMES), [_cs.AGENT_TEST_PROP_PREFIX]))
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
        # 4d Task 7: 메타 스키마 방언 런타임 판정 (BATCH5 / BATCH4 / 인식 불가)
        subprocess.run([JAVAC, "-cp", "%s:%s" % (_cls, h2), "-d", str(_cls), str(SUPPORT / "DialectProbe.java")], check=True)
        _dp = subprocess.run([JAVA, "-cp", "%s:%s" % (_cls, h2), "DialectProbe"], capture_output=True, text=True, timeout=120)
        _dpl = {l.split(":", 1)[0]: l.split(":", 1)[1] for l in _dp.stdout.splitlines() if ":" in l}
        check("REQ-603a: BatchMeta.dialect — PARAMETER_NAME → BATCH5, KEY_NAME → BATCH4, neither → AssertionError \"batch meta schema unrecognized\"",
              (_dpl.get("D5"), _dpl.get("D4"), (_dpl.get("DN") or "").startswith("ERR:batch meta schema unrecognized: ")), ("BATCH5", "BATCH4", True))
        check("REQ-603a: BATCH4 query uses KEY_NAME/STRING_VAL and finds the tid row",
              (_dpl.get("Q4"), _dpl.get("L4"), _dpl.get("LR4")), ("OK", "true", "true/false"))
        # 4c Task 12: launchPlainMain + 실제 TestSchema(H2) — run record schema·schema_tables(DROP 전), exit 2, overlay 내용 parity·삭제, 관리자 비밀번호 env 폴백
        subprocess.run([JAVAC, "-cp", str(_cls), "-d", str(_cls), str(SUPPORT / "OneShotProbe.java"), str(SUPPORT / "ExitMain.java")], check=True)
        # 4c T12-c·e (재리뷰 1 #1): 비밀번호 있는 H2 를 먼저 만든 뒤 env 만으로 접속 — env 없으면 인증 실패 (TestSchema·Db·BatchMeta 폴백)
        (_cls / "Db.java").write_text((TEMPLATES / "Db.java").read_text(encoding="utf-8").replace("package ${PACKAGE};", ""), encoding="utf-8")
        subprocess.run([JAVAC, "-cp", str(_cls), "-d", str(_cls), str(_cls / "Db.java"), str(SUPPORT / "SecretEnvProbe.java")], check=True)
        _sep_env = {k: v for k, v in os.environ.items() if k not in ("BBTG_DB_ADMIN_PASSWORD", "BBTG_DB_PASSWORD")}
        _sep_ok = subprocess.run([JAVA, "-cp", "%s:%s" % (_cls, h2), "SecretEnvProbe"], capture_output=True, text=True, timeout=120,
                                 env=dict(_sep_env, BBTG_DB_ADMIN_PASSWORD="pw9Xsecret", BBTG_DB_PASSWORD="pw9Xsecret")).stdout.split()
        _sep_no = subprocess.run([JAVA, "-cp", "%s:%s" % (_cls, h2), "SecretEnvProbe", "nodb"], capture_output=True, text=True, timeout=120,
                                 env=_sep_env).stdout.split()
        check("REQ-523a(T12-c·e): TestSchema.adminConnection·Db.connect·BatchMeta.connect — env 비밀번호만으로 접속, env 없으면 인증 실패",
              ([x for x in _sep_ok if "=" in x], [x for x in _sep_no if "=" in x]), (["ADMIN=OK", "DB=OK", "META=OK"], ["ADMIN=FAIL", "META=FAIL"]))
        (_osd / "ddl.sql").write_text("CREATE TABLE export_result (id INT);\nCREATE TABLE export_input (id INT);\n", encoding="utf-8")
        _otid = "TR1AAAA0042"
        _oexit = json.dumps([JAVA, "-Dexit=2", "-Dov=%s" % (_osd / "ov" / _otid / "app.properties"), "-cp", str(_cls), "ExitMain"])
        _oprops = dict(_osp, **{"test.batch.launch-argv": _oexit, "test.schema.dialect": "h2", "test.schema.grant": "false", "test.schema.base": "app",
                                "test.db.admin.url": "jdbc:h2:mem:rbjos;DB_CLOSE_DELAY=-1", "test.db.admin.user": "sa",
                                "test.schema.container-url": "jdbc:h2:mem:cont", "test.schema.ddl": str(_osd / "ddl.sql")})
        _orun = subprocess.run([JAVA, "-Dfile.encoding=UTF-8"] + ["-D%s=%s" % kv for kv in _oprops.items()] + ["-cp", "%s:%s" % (_cls, h2), "OneShotProbe",
                                _otid, "export-main-export", "60"], capture_output=True, text=True, timeout=120,
                               env=dict(os.environ, BBTG_DB_ADMIN_PASSWORD="adminpw9"))
        _orec = json.loads((_osd / "runs" / (_otid + ".json")).read_text(encoding="utf-8")) if (_osd / "runs" / (_otid + ".json")).exists() else {}
        check("REQ-534d: run record EXITED with exit code 2",
              ("EXIT=2" in _orun.stdout, {k: _orec.get(k) for k in ("state", "exit_code", "forced", "leak", "args", "schema", "schema_tables")}),
              (True, {"state": "EXITED", "exit_code": 2, "forced": False, "leak": False, "args": ["com.example.os.ExportMain"], "schema": "app_" + _otid,
                      "schema_tables": ["EXPORT_INPUT", "EXPORT_RESULT"]}))
        _ocu = next((l.split("=", 1)[1] for l in _orun.stdout.splitlines() if l.startswith("CONTAINER_URL=")), "")
        _oout = _orun.stdout.split("STDOUT_BEGIN\n", 1)[-1].split("STDOUT_END", 1)[0]
        _want_ov = _cs.overlay_content((_osd / "src/main/resources/app.properties").read_text(encoding="utf-8"),
                                       {"db.url": _ocu, "db.user": "app", "db.password": "apppw99", "partner.base-url": "http://wiremock:8080/t/" + _otid})
        check("REQ-534d: launchPlainMain overlay = config_sources.overlay_content (schema container URL, container_db user/password, /t/<tid>) and removed after the run",
              (_ocu, "OVERLAY_EXISTS=true" in _oout, _want_ov.rstrip("\n") in _oout, (_osd / "ov" / _otid).exists()),
              ("jdbc:h2:mem:cont;SCHEMA=app_" + _otid, True, True, False))

    check("REQ-601b: existing BatchLauncher/BatchMeta Java checks still pass",
          (sorted({v for k, v in _class_majors(_cls).items() if k.split("$")[0].replace(".class", "") in ("BatchLauncher", "BatchMeta", "TestSchema", "SchemaDb", "J8", "J8Http")}), [x[0] for x in _results[_legacy_java_start:] if not x[1]]), ([52], []))

# ─── 4a forms_precheck (G-I1·G-I2·S-I5) — Java 불필요(모듈 수준, #12). 가짜 docker 의 FAKE_COMPOSE_JSON 으로 compose 모델을 준다 ───
import hashlib as _hl
_fp = Path(tempfile.mkdtemp())
for _sub in (".bbtg/artifacts/test-env", ".bbtg/artifacts/batch-map", "target"):
    (_fp / _sub).mkdir(parents=True)
(_fp / "target/app.jar").write_bytes(b"jar-v1")
_rtp, _fpp, _smp = _fp / ".bbtg/artifacts/test-env/runtime.json", _fp / ".bbtg/artifacts/test-env/forms-probe.json", _fp / ".bbtg/artifacts/batch-map/settle.json"
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "mysql"}), encoding="utf-8")
_fpp.write_text(json.dumps({"jar_sha256": _hl.sha256(b"jar-v1").hexdigest(), "resources": {}, "entries": {"settle": {"verified": True}}}), encoding="utf-8")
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
check("REQ-503a: Gradle 빌드 → build_unsupported 없음 (4d Task 15: 지원 집합 Maven·Gradle·Ant·Eclipse — G-I1 갱신)", [e.split(":")[0] for e in _pre(build="gradle")], [])
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "postgresql"}), encoding="utf-8")
check("REQ-503a: 방언 밖 → dialect_unsupported: (G-I2)", [e.split(":")[0] for e in _pre()], ["dialect_unsupported"])
_rtp.write_text(json.dumps({"runtime": "spring", "jar": "target/app.jar", "db_type": "mysql"}), encoding="utf-8")
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": None}}), encoding="utf-8")
check("REQ-525d: probe.verified != true 인 F2 batch-map → 실행 거부 (S-I5)", any("probe.verified != true" in e for e in _pre()), True)
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": True}}), encoding="utf-8")
(_fp / "target/app.jar").write_bytes(b"jar-v2")
check("REQ-525d: 프로브 뒤 jar 재빌드(sha256 불일치) → 실행 거부 (S-I5)", any("sha256 불일치" in e for e in _pre()), True)
check("REQ-526c: Boot 프로젝트(runtime.json·비 Boot batch-map 없음) → 검사 없음", rbj.forms_precheck(Path(tempfile.mkdtemp()), Path("c.yml"), "gradle"), [])

# Task 18(T17 구현자 우려 2): cron_main(F9 1회 실행형) batch-map 의 재실행 안내는 inspect-batch --cron-main <선택자>
(_fp / "target/app.jar").write_bytes(b"jar-v1")
_cmp = _fp / ".bbtg/artifacts/batch-map/export-main-export.json"
_cmp.write_text(json.dumps({"kind": "cron_main", "name": "com.example.os.ExportMain#export@0", "runtime": "plain", "lifecycle": "terminating",
                            "probe": {"required": True, "verified": None}}), encoding="utf-8")
_cme = [e for e in _pre() if "ExportMain#export@0" in e]
check("REQ-534d: cron_main batch-map 미검증 → 재실행 안내가 inspect-batch --cron-main <선택자> (--job 아님)",
      (len(_cme) >= 1, all("inspect-batch --cron-main com.example.os.ExportMain#export@0" in e for e in _cme), any("inspect-batch --job" in e for e in _cme)),
      (True, True, False))
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": None}}), encoding="utf-8")
check("REQ-534d: F2 batch-map 미검증 안내는 inspect-batch --job <이름> 그대로 (green before and after)",
      any("inspect-batch --job settle" in e for e in _pre()), True)
_cmp.unlink()
_bl_src = (_SKILL.parent / "generate-batch-tests/templates/BatchLauncher.java").read_text(encoding="utf-8")
_pp = _bl_src[_bl_src.index("static PlainPlan plainPlan("):]
_pp = _pp[:_pp.index("\n    }\n")]
check("REQ-534d: BatchLauncher.plainPlan(F9 1회 실행형 전용) 오류 안내는 inspect-batch --cron-main (--job 아님)",
      ("inspect-batch --cron-main" in _pp, "inspect-batch --job" in _pp), (True, False))
_smp.write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": True}}), encoding="utf-8")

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
_fprops, _fenv, _ferrs = rbj.forms_sys_props(_fp, _fp / "docker", "R1", [])
_fd = {p.split("=", 1)[0]: p.split("=", 1)[1] for p in _fprops}
check("REQ-521a: jvm_sysprop overrides → env BBTG_BATCH_JVM_PROPS (F5: 호스트 argv 밖)", (json.loads(_fenv.get("BBTG_BATCH_JVM_PROPS", "{}")), _ferrs),
      ({"batch.db.password": "plain_pass", "batch.db.url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "partner.base-url": "http://wiremock:8080/t/${TID}"}, []))
check("REQ-524a: overlay_file overrides → 원본의 해당 키만 바꾼 내용 (env BBTG_BATCH_OVERLAY_FILES)", json.loads(_fenv.get("BBTG_BATCH_OVERLAY_FILES", "{}")),
      {"legacy-db.properties": "# legacy\nlegacy.db.url=jdbc\\:mysql\\://db\\:3306/plaindb?connectionTimeZone\\=UTC\nlegacy.db.user=plain_user\nlegacy.db.password=plain_pass\n"})   # Properties.store 이스케이프(\: \=) — overlay_content 규칙(fix#10), load 결과는 동일
check("REQ-524a: overlay-dir = <compose dir>/bbtg-overlay", _fd.get("-Dtest.batch.overlay-dir"), str(_fp / "docker" / "bbtg-overlay"))
check("REQ-523a: --jvm-prop 허용 문자 밖 → 사전 검사 오류", rbj.forms_sys_props(_fp, _fp / "docker", "R1", ["x.y=has space"])[2], ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: x.y=has space"])
check("REQ-523a: 비밀 키 값은 오류 메시지에서 가린다", rbj.validate_jvm_props({"db.password": "a b"}, "T"), ["JAVA_TOOL_OPTIONS 값 허용 문자 밖: db.password=***"])
check("REQ-526c: Boot 프로젝트(runtime.json·비 Boot batch-map 없음) → 추가 sys prop 없음", rbj.forms_sys_props(Path(tempfile.mkdtemp()), Path("/x"), "R1", []), ([], {}, []))
check("REQ-523a(N2): 비 Boot 이면 argv 에 비밀 아닌 표식 -Dtest.batch.forms=required (env 상속 확인용)", "-Dtest.batch.forms=required" in _fprops, True)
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
      [e.split(":")[0] for e in rbj.forms_sys_props(_fp, _fp / "docker", "R1", [])[2]], ["override_unverified"])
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
        (p / ".bbtg/artifacts/test-env/forms-probe.json").write_text(json.dumps({"jar_sha256": _jcd(p / "target/app.jar"), "resources": {}, "entries": {"settle": {"verified": True}}}), encoding="utf-8")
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
check("REQ-521a(#4): container_db 없음 → override_unverified: (조용히 버리지 않는다)", [e.split(":")[0] for e in rbj.forms_sys_props(_pnc, _pnc / "docker", "R1", [])[2]], ["override_unverified"])
_pe = _mk_proj(overrides=_ovr)
(_pe / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({"runtime": "spring", "container_db": {"url": "", "user": "u", "password": ""}}), encoding="utf-8")
check("REQ-521a(#4): 빈 문자열 url → override_unverified:", [e.split(":")[0] for e in rbj.forms_sys_props(_pe, _pe / "docker", "R1", [])[2]], ["override_unverified"])
_pw = _mk_proj(overrides=[{"key": "x.y", "via": "jvm_sysprop", "role": "weird", "source": {}}])
check("REQ-521a(#4): 알 수 없는 role → override_unverified:", [e.split(":")[0] for e in rbj.forms_sys_props(_pw, _pw / "docker", "R1", [])[2]], ["override_unverified"])
_po = _mk_proj(overrides=[{"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "l.properties"}}], container_db=False)
(_po / "src/main/resources/l.properties").write_text("legacy.db.url=x\n", encoding="utf-8")
check("REQ-524a(#4): overlay_file 의 빈 role 값도 override_unverified:", [e.split(":")[0] for e in rbj.forms_sys_props(_po, _po / "docker", "R1", [])[2]], ["override_unverified"])
check("REQ-521a(#4): 이상 없으면 오류 없음", rbj.forms_sys_props(_mk_proj(overrides=_ovr), Path("/x"), "R1", [])[2], [])

# #3 — 마스킹은 role + 값 + 키 패턴
_sk = [{"key": "db.pass", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}},
       {"key": "datasource.pwd", "via": "jvm_sysprop", "role": "other_secret", "source": {"kind": "property_source"}},
       {"key": "db.credential", "via": "jvm_sysprop", "role": "db_user", "source": {"kind": "property_source"}}]
_ps = _mk_proj(overrides=_sk)
_pp, _penv, _pe3 = rbj.forms_sys_props(_ps, _ps / "docker", "R1", [])
_ppd = {p.split("=", 1)[0]: p.split("=", 1)[1] for p in _pp}
check("REQ-523a(#3): secret-keys 에 role=db_password 키와 키 패턴 키가 든다", sorted(json.loads(_ppd.get("-Dtest.batch.secret-keys", "[]"))), ["datasource.pwd", "db.credential", "db.pass"])
check("REQ-523a(#3): role=db_password 키(db.pass) 가 secret-keys 에 있다", "db.pass" in json.loads(_ppd.get("-Dtest.batch.secret-keys", "[]")), True)
check("REQ-523a(#3): container_db.password 리터럴이 secret-values(env BBTG_BATCH_SECRET_VALUES) 에 있다", json.loads(_penv.get("BBTG_BATCH_SECRET_VALUES", "[]")), ["plain_pass"])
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
_pk2 = rbj.forms_sys_props(_pk, _pk / "docker", "R1", [])[1].get("BBTG_BATCH_JVM_PROPS", ", ")
check("REQ-523a(#5): jvm-props JSON 은 공백 없는 구분자", _pk2.count(", ") + _pk2.count('": '), 0)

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
    """class_error_runs = 클래스 로딩 오류를 낼 run 순번 집합(또는 "all"), run_rcs = run 순번 → 종료 코드, rm_left = 정리 뒤에도 남는 컨테이너 id,
    reg_dir = 첫 CREATE DATABASE 시점에 레지스트리 파일이 있는지 기록할 디렉터리. envs = compose 호출마다 (첫 인자, env)."""

    def __init__(self, params=1, tid_requests=0, log="", class_error_first=False, admin_ok=True, interrupt_on_run=False, run_exit=0, drop_fail=False,
                 class_error_runs=None, run_rcs=None, rm_left=(), reg_dir=None):
        self.calls, self.params, self.tid_requests, self.log = [], params, tid_requests, log
        self.cef, self.admin_ok, self.interrupt, self.runs = class_error_first, admin_ok, interrupt_on_run, 0
        self.run_exit, self.drop_fail = run_exit, drop_fail
        self.cer = class_error_runs if class_error_runs is not None else ({1} if class_error_first else set())
        self.run_rcs, self.rm_left, self.reg_dir, self.envs, self.reg_seen = dict(run_rcs or {}), list(rm_left), reg_dir, [], []

    def compose(self, *args, input_text=None, timeout=900, env=None):
        self.calls.append(("compose",) + tuple(args))
        self.envs.append((args[0] if args else "", dict(env or {})))
        if args and args[0] == "run":
            self.runs += 1
            if self.interrupt:
                raise KeyboardInterrupt()
            if self.cer == "all" or self.runs in self.cer:
                return 1, "Exception in thread main java.lang.NoClassDefFoundError: org/x/Y"
            return self.run_rcs.get(self.runs, self.run_exit), self.log
        return 0, ""

    def mysql(self, sql, db="", input_text=None, user=None, password=None):
        self.calls.append(("mysql", sql, db, bool(input_text), user))
        if sql.startswith("CREATE DATABASE") and self.reg_dir is not None:
            self.reg_seen.append((Path(self.reg_dir) / (sql.split("`")[1] + ".json")).exists())
        if sql == "SELECT 1" and not self.admin_ok:
            return 1, "ERROR 1045 (28000): Access denied"
        if self.drop_fail and sql.startswith("DROP DATABASE"):
            return 1, "ERROR 2013: Lost connection"
        if sql.startswith("SELECT COLUMN_NAME FROM information_schema.COLUMNS"):
            return 0, "mysql: [Warning] Using a password\nCOLUMN_NAME\nJOB_EXECUTION_ID\nPARAMETER_NAME\nPARAMETER_VALUE\n"
        if "BATCH_JOB_EXECUTION_PARAMS" in sql:
            return 0, "mysql: [Warning] Using a password\n%d\n" % self.params
        return 0, ""

    def wiremock_count(self, path_prefix):
        self.calls.append(("wm-count", path_prefix))
        return self.tid_requests

    def rm_label(self, selector):
        self.calls.append(("rm-label", selector))
        return list(self.rm_left)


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
_run_envs = [e for k, e in _ops.envs if k == "run"]
check("REQ-525a: 프로브 실행 — -D 는 프로브 스키마·계정(JAVA_TOOL_OPTIONS 는 이름만 argv, 값은 env — ruling #10), 앱 인자 = main + job + bbtg.tid=PROBE-<nonce>-<n>, 자원 라벨",
      ("-Dbatch.db.url=jdbc:mysql://db:3306/bbtg_probe_r1_n1?connectionTimeZone=UTC" in _run_envs[0].get("JAVA_TOOL_OPTIONS", "")
       and "-Dpartner.base-url=http://wiremock:8080/t/PROBE-n1-1" in _run_envs[0].get("JAVA_TOOL_OPTIONS", ""),
       "JAVA_TOOL_OPTIONS" in _runs[0], any(str(x).startswith("JAVA_TOOL_OPTIONS=") for x in _runs[0]),
       list(_runs[0][-3:]), "bbtg.probe=bbtg_probe_r1_n1" in _runs[0], "bbtg.probe.run=R1" in _runs[0], any(str(x).startswith("bbtg.run=") for x in _runs[0])),
      (True, True, False, ["com.example.plain.SettleMain", "settle", "bbtg.tid=PROBE-n1-1"], True, True, False))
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

    def compose(self, *args, input_text=None, timeout=900, env=None):
        if args and args[0] == "run":
            self.calls.append(("compose",) + tuple(args))
            self.envs.append(("run", dict(env or {})))
            return 0, "Picked up JAVA_TOOL_OPTIONS: %s\n" % (env or {}).get("JAVA_TOOL_OPTIONS", "")
        return super().compose(*args, input_text=input_text, timeout=timeout, env=env)


_pw_map = dict(_settle_map, name="pwJob", overrides=_settle_map["overrides"] + [{"key": "batch.db.pass", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}}])
_eo = _EchoOps()
_ro = pf.run_probe(_eo, _pp, [_pw_map], dict(_RT), "R10", rebuild=lambda: dict(_RT), nonce="dd4")
_jto = next((e.get("JAVA_TOOL_OPTIONS", "") for k, e in _eo.envs if k == "run"), "")
_pw = (_jto.split("-Dbatch.db.pass=", 1)[1].split() or [""])[0] if "-Dbatch.db.pass=" in _jto else ""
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


# ─── 4a: --probe-forms 리뷰 1라운드 (task-12-review #1~#10) ───
import signal as _signal_mod  # noqa: E402
from common_lib import shared_sut as _shared_sut  # noqa: E402


class _RecOps(pf.Ops):
    """실제 Ops 의 argv·env·stdin 조립만 본다 — docker 는 부르지 않는다."""

    def __init__(self, *a, ps_outputs=None, **kw):
        super().__init__(*a, **kw)
        self.rec, self.ps_outputs = [], list(ps_outputs or [])

    def compose(self, *args, input_text=None, timeout=900, env=None):
        self.rec.append((list(args), dict(env or {}), input_text))
        return 0, "1\n"

    def _docker(self, args):
        self.rec.append((["docker"] + list(args), {}, None))
        return 0, (self.ps_outputs.pop(0) if args and args[0] == "ps" and self.ps_outputs else "")


_rmy = _RecOps(["docker", "compose"], _pp, "root", "adm1nPW", "http://localhost:9091")
_rmy.mysql("SELECT 1")
_rma = _RecOps(["docker", "compose"], _pp, "root", "adm1nPW", "http://localhost:9091", db_type="mariadb")
_rma.mysql("SELECT 1")
check("REQ-503a(#1): DB 클라이언트는 db_type 으로 고른다 — mysql → mysql, mariadb → mariadb (run-listener-tests 와 같은 규칙)",
      (_rmy.rec[0][0][:5], _rma.rec[0][0][:5]), (["exec", "-T", "-e", "MYSQL_PWD", "db"], ["exec", "-T", "-e", "MYSQL_PWD", "db"]))
check("REQ-503a(#1): mariadb 클라이언트 실행 파일", (_rmy.rec[0][0][5], _rma.rec[0][0][5]), ("mysql", "mariadb"))
_rmy.mysql("CREATE USER 'u'@'%' IDENTIFIED BY 'probePW9'", db="", user="u", password="probePW9")
_rmy.mysql("", db="s", input_text="CREATE TABLE a (x INT);", user="u", password="probePW9")
check("REQ-523a(#10): 비밀번호는 argv 에 없다 — MYSQL_PWD 는 이름만 argv(-e MYSQL_PWD), 값은 subprocess env, SQL 은 stdin",
      (any("adm1nPW" in x or "probePW9" in x for args, _e, _i in _rmy.rec for x in args), [e.get("MYSQL_PWD") for _a, e, _i in _rmy.rec],
       [i for _a, _e, i in _rmy.rec], "-uu" in _rmy.rec[1][0], "s" in _rmy.rec[2][0]),
      (False, ["adm1nPW", "probePW9", "probePW9"], ["SELECT 1", "CREATE USER 'u'@'%' IDENTIFIED BY 'probePW9'", "CREATE TABLE a (x INT);"], True, True))
_rps = _RecOps(["docker", "compose"], _pp, "root", "x", "http://w", ps_outputs=["id1\nid2\n", "id2\n"])
_left = _rps.rm_label("bbtg.probe=s1")
check("REQ-595a(#3): rm_label 은 rm -f 뒤 같은 라벨을 다시 조회해 남은 id 를 돌려준다",
      (_left, [a for a, _e, _i in _rps.rec]),
      (["id2"], [["docker", "ps", "-aq", "--filter", "label=bbtg.probe=s1"], ["docker", "rm", "-f", "id1", "id2"], ["docker", "ps", "-aq", "--filter", "label=bbtg.probe=s1"]]))

check("REQ-603a: probe meta_dialect 3-way on fake mysql output; dialect_sql uses UPPER(TABLE_NAME)",
      (pf.meta_dialect(["JOB_EXECUTION_ID", "PARAMETER_NAME", "PARAMETER_VALUE"]), pf.meta_dialect("job_execution_id\nkey_name\nstring_val\n".split()),
       pf.meta_dialect(["COLUMN_NAME", "KEY_NAME"]), "UPPER(TABLE_NAME) = 'BATCH_JOB_EXECUTION_PARAMS'" in pf.dialect_sql("s1") and "TABLE_SCHEMA = 's1'" in pf.dialect_sql("s1")),
      ("batch5", "batch4", "batch4", True))
try:
    pf.meta_dialect(["COLUMN_NAME", "FOO"])
    _md_err = None
except pf.ProbeError as _e:
    _md_err = str(_e)
check("REQ-603a: probe meta_dialect — neither column → ProbeError 'batch meta schema unrecognized'", (_md_err or "").startswith("batch meta schema unrecognized: "), True)
check("REQ-603a: params_sql batch4 text",
      (pf.params_sql("s", "PROBE-x-1", "batch4"), pf.params_sql("s", "PROBE-x-1", "batch5") == pf.params_sql("s", "PROBE-x-1")),
      ("SELECT COUNT(*) FROM `s`.BATCH_JOB_EXECUTION_PARAMS WHERE KEY_NAME = 'bbtg.tid' AND STRING_VAL = 'PROBE-x-1' AND IDENTIFYING = 'Y'", True))
check("REQ-525a(#4a): 상관 조회 SQL — bbtg.tid 이름·tid 값·IDENTIFYING='Y' 를 모두 조건으로 건다",
      all(s in pf.params_sql("s", "PROBE-x-1") for s in ("PARAMETER_NAME = 'bbtg.tid'", "PARAMETER_VALUE = 'PROBE-x-1'", "IDENTIFYING = 'Y'")), True)
_rgo = _FakeOps(reg_dir=_pp / pf.REGISTRY_DIR)
pf.run_probe(_rgo, _pp, [_settle_map], dict(_RT), "R11", rebuild=lambda: dict(_RT), nonce="a11")
check("REQ-595a(#4b): 정리 레지스트리는 첫 CREATE DATABASE 전에 이미 기록돼 있다", _rgo.reg_seen, [True])
_rb1 = []
_ce1 = pf.run_probe(_FakeOps(class_error_runs="all"), _pp, [_settle_map], dict(_RT, strategy="runnable_jar"), "R12",   # 최악: 재빌드 뒤에도 runnable_jar 로 보이는 경우
                    rebuild=lambda: (_rb1.append(1), dict(_RT, strategy="runnable_jar"))[1], nonce="a12")
_rb2 = []
_ce2 = pf.run_probe(_FakeOps(class_error_runs="all"), _pp, [_settle_map, _legacy_map], dict(_RT, strategy="runnable_jar"), "R13",
                    rebuild=lambda: (_rb2.append(1), dict(_RT, strategy="runnable_jar"))[1], nonce="a13")
check("REQ-526a(#4c): 폴백 재빌드는 정확히 1회 — 재시도에서도 클래스 오류면 미검증, 두 진입점 모두 오류여도 1회",
      (len(_rb1), _ce1["entries"]["settle"]["verified"], len(_rb2), [v["verified"] for v in _ce2["entries"].values()]), (1, False, 1, [False, False]))

_ord = _FakeOps()
pf.run_probe(_ord, _pp, [_settle_map], dict(_RT), "R14", rebuild=lambda: dict(_RT), nonce="a14")
_names = [c[0] if c[0] != "mysql" else c[1].split(" ")[0] + " " + c[1].split(" ")[1] for c in _ord.calls if c[0] == "rm-label" or (c[0] == "mysql" and c[1].startswith("DROP"))]
check("REQ-595a(#2): 정리 순서 — 프로브 라벨 컨테이너 제거가 DROP 보다 먼저", _names, ["rm-label", "DROP DATABASE", "DROP USER"])
_to = _FakeOps(run_rcs={1: 124})
pf.run_probe(_to, _pp, [_settle_map, _legacy_map], dict(_RT), "R15", rebuild=lambda: dict(_RT), nonce="a15")
_seq = [("run" if c[0] == "compose" and c[1] == "run" else c[0]) for c in _to.calls if (c[0] == "compose" and c[1] == "run") or c[0] == "rm-label"]
check("REQ-595a(#2): compose run 시한 초과(rc 124) → 다음 진입점 전에 즉시 프로브 라벨 정리", _seq[:3], ["run", "rm-label", "run"])
_lo = _FakeOps(rm_left=["deadbeef01"])
_lr = pf.run_probe(_lo, _pp, [_settle_map], dict(_RT), "R16", rebuild=lambda: dict(_RT), nonce="a16")
check("REQ-595a(#3): 정리 뒤에도 프로브 라벨 컨테이너가 남으면 leaks + 레지스트리 유지 + exit 4",
      (any("deadbeef01" in x for x in _lr["leaks"]), (_pp / pf.REGISTRY_DIR / "bbtg_probe_r16_a16.json").exists(), pf.exit_code_for(_lr["entries"], _lr["leaks"])), (True, True, 4))
(_pp / pf.REGISTRY_DIR / "bbtg_probe_r16_a16.json").unlink(missing_ok=True)
_dd = _FakeOps()
pf.run_probe(_dd, _pp, [_settle_map], dict(_RT), "R17", rebuild=lambda: dict(_RT), nonce="a17")
check("REQ-526d(#6): init DDL 은 관리자가 아니라 프로브 계정으로 적용한다(권한상 프로브 스키마 밖은 실패)",
      [c[4] for c in _dd.calls if c[0] == "mysql" and c[3]], ["bbtg_probe_r17_a17"])
_rp = _FakeOps(class_error_runs={2})
_rpr = pf.run_probe(_rp, _pp, [_settle_map, _legacy_map], dict(_RT, strategy="runnable_jar"), "R18",
                    rebuild=lambda: dict(_RT, strategy="copy_dependencies"), nonce="a18")
_rtids = [c[-1] for c in _rp.calls if c[0] == "compose" and c[1] == "run"]
check("REQ-526a(#7): 폴백 뒤 앞서 verified 였던 진입점을 새 classpath 로 다시 프로브 — 실행마다 새 tid, 최종 기록은 copy_dependencies",
      (len(_rtids), len(set(_rtids)), {k: (v["verified"], v["classpath_strategy"], v.get("runtime_fallback")) for k, v in _rpr["entries"].items()}),
      (4, 4, {"settle": (True, "copy_dependencies", True), "legacyExport": (True, "copy_dependencies", True)}))


class _NBA:                       # 가짜 adapter — copy-dependencies 폴백 결과를 고정한다
    id, runtime = "spring6", "spring"

    def classpath_strategy(self, project, jar, **kw):
        from common_lib.runtime_adapters.base import Classpath
        return Classpath("copy_dependencies", "target/app.jar", "target/bbtg-lib", "/app/app.jar:/app/lib/*", {"forced": kw.get("force"), "runtime_fallback": True})

    def compose_entrypoint(self, cp):
        return ["java", "-cp", "/bbtg-overlay:" + cp.runtime_path]


def _rebuild_proj():
    p = Path(tempfile.mkdtemp())
    (p / ".bbtg/artifacts/test-env").mkdir(parents=True)
    (p / "docker").mkdir()
    (p / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({"runtime": "spring", "adapter": "spring6", "strategy": "runnable_jar", "jar": "target/app.jar",
                                                                         "entrypoint": ["java", "-cp", "/bbtg-overlay:/app/app.jar"]}), encoding="utf-8")
    (p / "docker/Dockerfile").write_text("FROM eclipse-temurin:17-jre\nCOPY target/app.jar /app/app.jar\n", encoding="utf-8")
    (p / "docker/docker-compose.yml").write_text(_cy, encoding="utf-8")
    return p


_orig_by_id = pf.registry.by_id
pf.registry.by_id = lambda _id: _NBA
try:
    _rbp = _rebuild_proj()
    _rbo = _FakeOps()
    _rbrt = pf._default_rebuild(_rbp, _rbo, "app.jar", _rbp / "docker", _rbp / "docker/docker-compose.yml")()
    _rbj = json.loads((_rbp / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    check("REQ-526a(#4f): 폴백 재빌드가 runtime.json · Dockerfile · compose entrypoint 를 함께 갱신하고 batch 이미지를 다시 빌드한다",
          (_rbj["strategy"], _rbj["entrypoint"], "COPY target/bbtg-lib /app/lib" in (_rbp / "docker/Dockerfile").read_text(encoding="utf-8"),
           "/bbtg-overlay:/app/app.jar:/app/lib/*" in (_rbp / "docker/docker-compose.yml").read_text(encoding="utf-8"), ("compose", "build", "batch") in _rbo.calls,
           _rbrt["strategy"], sorted(x.name for x in (_rbp / "docker").iterdir())),
          ("copy_dependencies", ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"], True, True, True, "copy_dependencies", ["Dockerfile", "docker-compose.yml"]))
    _rbp2 = _rebuild_proj()
    _rt_before = (_rbp2 / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8")
    try:
        pf._default_rebuild(_rbp2, _FakeOps(), "app.jar", _rbp2 / "no-such-dir", _rbp2 / "docker/docker-compose.yml")()
        _m8 = None
    except pf.ProbeAbort as exc:
        _m8 = str(exc)
    check("REQ-526a(#8): 폴백 파일 쓰기 OSError → ProbeAbort, 이미 있던 파일은 하나도 바뀌지 않는다(임시 파일 + os.replace)",
          (bool(_m8), (_rbp2 / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8") == _rt_before,
           "/app/lib" in (_rbp2 / "docker/docker-compose.yml").read_text(encoding="utf-8"),
           sorted(x.name for x in (_rbp2 / ".bbtg/artifacts/test-env").iterdir())), (True, True, False, ["runtime.json"]))
finally:
    pf.registry.by_id = _orig_by_id

_saved_sig = (_signal_mod.getsignal(_signal_mod.SIGINT), _signal_mod.getsignal(_signal_mod.SIGTERM))
try:
    pf.install_signal_handlers()
    try:
        _signal_mod.getsignal(_signal_mod.SIGINT)(_signal_mod.SIGINT, None)
        _kb = False
    except KeyboardInterrupt:
        _kb = True
    check("REQ-595a(#4e): 첫 시그널 → KeyboardInterrupt, 이후 SIGINT·SIGTERM 은 무시(정리 중 두 번째 Ctrl-C 가 finally 를 끊지 않게)",
          (_kb, _signal_mod.getsignal(_signal_mod.SIGINT) is _signal_mod.SIG_IGN, _signal_mod.getsignal(_signal_mod.SIGTERM) is _signal_mod.SIG_IGN), (True, True, True))
finally:
    _signal_mod.signal(_signal_mod.SIGINT, _saved_sig[0])
    _signal_mod.signal(_signal_mod.SIGTERM, _saved_sig[1])


class _PfArgs2:
    docker_compose, db_admin_user, db_admin_password, wiremock_url = "docker/docker-compose.yml", "root", "adm1n", None


def _cli_direct(proj, ops):
    """main_from_cli 를 프로세스 안에서 — compose_config·Ops 를 바꿔 끼우고 docker 호출을 센다. 시그널 핸들러는 원래대로 되돌린다."""
    seen = {"cfg": 0, "ops": []}
    orig_cfg = _shared_sut.compose_config
    saved = (_signal_mod.getsignal(_signal_mod.SIGINT), _signal_mod.getsignal(_signal_mod.SIGTERM))

    def _cfg(*a, **k):
        seen["cfg"] += 1
        return {"services": {"batch": {"networks": {"bbtg-sandbox": None}}, "db": {"environment": {}}}, "networks": {"bbtg-sandbox": {"internal": True}}}

    def _factory(*a, **k):
        seen["ops"].append(k)
        return ops
    _shared_sut.compose_config = _cfg
    try:
        import io as _io, contextlib as _cl
        buf = _io.StringIO()
        with _cl.redirect_stdout(buf), _cl.redirect_stderr(_io.StringIO()):
            rc = pf.main_from_cli(_PfArgs2(), proj, ["docker", "compose"], proj / "docker", "R19", ops_factory=_factory)
        return rc, buf.getvalue(), seen
    finally:
        _shared_sut.compose_config = orig_cfg
        _signal_mod.signal(_signal_mod.SIGINT, saved[0])
        _signal_mod.signal(_signal_mod.SIGTERM, saved[1])


_nj = _mk_proj(verified=None)
(_nj / "target/app.jar").unlink()
_njo = _FakeOps()
_rc, _out, _seen = _cli_direct(_nj, _njo)
check("REQ-525d(#4d): runtime.json 의 jar 가 없으면 exit 3, compose config·Ops 호출 0", (_rc, _seen["cfg"], len(_seen["ops"]), len(_njo.calls)), (3, 0, 0, 0))
_mj = _mk_proj(verified=None)
_rtj = json.loads((_mj / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
(_mj / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(dict(_rtj, db_type="mariadb")), encoding="utf-8")
_rc, _out, _seen = _cli_direct(_mj, _FakeOps())
check("REQ-503a(#1): main_from_cli 는 runtime.json db_type 으로 Ops 를 만든다(mariadb)", [k.get("db_type") for k in _seen["ops"]], ["mariadb"])
_rc, _out, _seen = _cli_direct(_mk_proj(verified=None), _FakeOps(interrupt_on_run=True, drop_fail=True))
check("REQ-595a(#5): 중단 경로에서 정리가 실패하면 exit 4 + '정리 완료'라고 말하지 않는다", (_rc, "정리 완료" in _out, "bbtg_probe_r19_" in _out), (4, False, True))
_rc, _out, _seen = _cli_direct(_mk_proj(verified=None), _FakeOps(interrupt_on_run=True))
check("REQ-595a(#5): 중단 경로에서 정리가 끝났으면 exit 130 + 정리 완료", (_rc, "정리 완료" in _out), (130, True))
_rc, _out, _seen = _cli_direct(_mk_proj(verified=None), _FakeOps(drop_fail=True))
check("REQ-595a(#5): 정상 경로 + DROP 실패 → exit 4", _rc, 4)
_pa = _mk_proj(verified=None, container_db=False, overrides=[{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}}])
_rc, _out, _seen = _cli_direct(_pa, _FakeOps(drop_fail=True))
check("REQ-595a(#5): 사전 조건 실패(ProbeAbort) 경로에서도 정리 누수가 있으면 exit 4", (_rc, "override_unverified" in _out or "프로브" in _out), (4, True))

# ruling #10 — CLI 끝까지(fake docker): 관리자·프로브 비밀번호가 기록된 어떤 argv 에도 없다
_sec_proj = _mk_proj(verified=None, overrides=[{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}},
                                               {"key": "batch.db.pass", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}}])
(_sec_proj / "docker/init-db").mkdir()
(_sec_proj / "docker/init-db/00-meta.sql").write_text("CREATE TABLE BATCH_JOB_INSTANCE (x INT);\n", encoding="utf-8")   # init DDL 은 프로브 계정(MYSQL_PWD=<프로브 비밀번호>)으로 적용된다
_sec_dir = Path(tempfile.mkdtemp())
_sec_env = dict(os.environ, PATH=str(_mbin) + os.pathsep + os.environ["PATH"], FAKE_COMPOSE_JSON=str(_sandf), FAKE_DOCKER_LOG=str(_sec_dir / "argv.log"),
                FAKE_DOCKER_ENV_LOG=str(_sec_dir / "env.log"), FAKE_DOCKER_STDIN_LOG=str(_sec_dir / "stdin.log"))
_sr = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(_sec_proj), "--docker-compose", "docker/docker-compose.yml", "--run-id", "R9",
                      "--probe-forms", "--db-admin-password", "adm1nSecret"], capture_output=True, text=True, env=_sec_env, timeout=120)
_argv_log = (_sec_dir / "argv.log").read_text(encoding="utf-8") if (_sec_dir / "argv.log").exists() else ""
_env_log = (_sec_dir / "env.log").read_text(encoding="utf-8") if (_sec_dir / "env.log").exists() else ""
_stdin_log = (_sec_dir / "stdin.log").read_text(encoding="utf-8") if (_sec_dir / "stdin.log").exists() else ""
import re as _re  # noqa: E402
_ppw = (_re.search(r"IDENTIFIED BY '(\w+)'", _stdin_log) or [None, None])[1]
check("REQ-523a(#10): --probe-forms CLI(fake docker) — 관리자·프로브 비밀번호가 docker argv 어디에도 없고, env(MYSQL_PWD·JAVA_TOOL_OPTIONS)로만 전달된다",
      (_sr.returncode, bool(_ppw), "adm1nSecret" in _argv_log, bool(_ppw) and _ppw in _argv_log, "MYSQL_PWD=adm1nSecret" in _env_log,
       bool(_ppw) and ("MYSQL_PWD=%s" % _ppw) in _env_log, bool(_ppw) and ("-Dbatch.db.pass=%s" % _ppw) in _env_log, "adm1nSecret" in _sr.stdout + _sr.stderr),
      (1, True, False, False, True, True, True, False))

# 지속성 — 폴백(copy_dependencies)으로 verified 된 결과를, 뒤에 runnable_jar 로 재판정된 runtime.json 과 함께 쓰지 않는다 (리뷰 §B ii)
_sp = _mk_proj()
_spj = json.loads((_sp / ".bbtg/artifacts/test-env/forms-probe.json").read_text(encoding="utf-8"))
_rts = json.loads((_sp / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
(_sp / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(dict(_rts, strategy="runnable_jar")), encoding="utf-8")
(_sp / ".bbtg/artifacts/test-env/forms-probe.json").write_text(json.dumps(dict(_spj, entries={"settle": {"verified": True, "classpath_strategy": "copy_dependencies"}})), encoding="utf-8")
_st1 = rbj.probe_stale(_sp)
(_sp / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(dict(_rts, strategy="copy_dependencies")), encoding="utf-8")
check("REQ-525d: run-batch-job — forms-probe 의 classpath_strategy 가 runtime.json strategy 와 다르면 stale, 같으면 아님",
      ("classpath" in _st1, rbj.probe_stale(_sp)), (True, ""))

# ─── 최종 수정 웨이브 (final-review F-1·F-2, 후속 F2·F5·F6·F15) ───
_ovr_full = [{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}},
             {"key": "batch.db.password", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}},
             {"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "l.properties"}}]


def _full_proj(**kw):
    p = _mk_proj(overrides=_ovr_full, **kw)
    (p / "src/main/resources/l.properties").write_text("legacy.db.url=x\n", encoding="utf-8")
    return p


def _main_env(proj, *extra, timeout=90):
    """_main 과 같고, 가짜 docker 가 받은 env(JAVA_TOOL_OPTIONS)도 돌려준다 → (r, argv 로그, env 로그)."""
    d = Path(tempfile.mkdtemp())
    env = dict(os.environ, PATH=str(_mbin) + os.pathsep + os.environ["PATH"], FAKE_COMPOSE_JSON=str(_sandf), FAKE_DOCKER_LOG=str(d / "argv.log"),
               FAKE_DOCKER_ENV_LOG=str(d / "env.log"))
    r = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(proj), "--docker-compose", "docker/docker-compose.yml", "--run-id", "R9",
                        "--no-coverage", "--base-package", "x"] + list(extra), capture_output=True, text=True, env=env, timeout=timeout)
    rd = lambda f: (d / f).read_text(encoding="utf-8") if (d / f).exists() else ""
    return r, rd("argv.log"), rd("env.log")


# F-1: --launch 도 비 Boot 사전 검사를 거친다 (실패 → exit 3, docker run 없음)
_lp = _full_proj(verified=None)
_r, _l, _e = _main_env(_lp, "--launch", "--", "com.example.plain.SettleMain", "settle")
check("REQ-526d(F-1): 비 Boot --launch — 사전 검사 실패(verified 아님) → exit 3, batch 실행 없음", (_r.returncode, "probe.verified != true" in _r.stdout, " run " in _l), (3, True, False))
_lp = _full_proj()
_r, _l, _e = _main_env(_lp, "--launch", "--", "com.example.plain.SettleMain", "settle")
_ltid = "TR9LNCH0001"
check("REQ-523a·524a(F-1): 비 Boot --launch 통과 — -e JAVA_TOOL_OPTIONS(이름만) + env 로 -D, overlay -v 마운트, 비밀번호는 argv 에 없음, 끝나면 overlay 정리",
      (_r.returncode, " -e JAVA_TOOL_OPTIONS " in _l, "-Dbatch.db.url=jdbc:mysql://db:3306/plaindb" in _e and "-Dbatch.db.password=plain_pass" in _e,
       "%s:/bbtg-overlay:ro" % (_lp / "docker/bbtg-overlay" / _ltid).resolve() in _l, "plain_pass" in _l, (_lp / "docker/bbtg-overlay" / _ltid).exists(),
       next((x.split(" batch ", 1)[-1].split() for x in reversed(_l.splitlines()) if " run " in x and " batch " in x), None), "plain_pass" in _r.stdout + _r.stderr),
      (0, True, True, True, False, False, ["com.example.plain.SettleMain", "settle"], False))
_bp = Path(tempfile.mkdtemp())
(_bp / "docker").mkdir()
(_bp / "docker/docker-compose.yml").write_text(_YML2, encoding="utf-8")
_r, _l, _e = _main_env(_bp, "--launch", "--", "--spring.batch.job.name=j")
check("REQ-526c(F-1): Boot 프로젝트 --launch 는 그대로 (사전 검사·env 주입 없음)", (_r.returncode, " -e JAVA_TOOL_OPTIONS" in _l, _e), (0, False, ""))

# F-2: forms-probe.json 의 entries[name].verified 도 요구한다
_vp = _mk_proj()
_vpj = json.loads((_vp / ".bbtg/artifacts/test-env/forms-probe.json").read_text(encoding="utf-8"))
(_vp / ".bbtg/artifacts/test-env/forms-probe.json").write_text(json.dumps(dict(_vpj, entries={"settle": {"verified": False, "exit_code": 1}})), encoding="utf-8")
check("REQ-525d(F-2): batch-map verified 여도 forms-probe entries[settle].verified=false → 거부", [e for e in _pre2(_vp) if "entries[settle]" in e] != [], True)
(_vp / ".bbtg/artifacts/test-env/forms-probe.json").write_text(json.dumps(dict(_vpj, entries={})), encoding="utf-8")
check("REQ-525d(F-2): forms-probe entries 에 진입점이 없으면 거부", [e for e in _pre2(_vp) if "entries[settle]" in e] != [], True)
check("REQ-525d(F-2): entries[settle].verified=true 면 통과", _pre2(_mk_proj()), [])

# F2: generation: unsupported batch-map 의 테스트 클래스는 실행 거부 (exit 3)
_up = _mk_proj()
(_up / ".bbtg/artifacts/batch-map/fixed.json").write_text(json.dumps({"kind": "batch_job", "name": "fixedMain", "runtime": "spring", "generation": "unsupported",
                                                                     "generation_reasons": ["form_unknown: main not resolvable"]}), encoding="utf-8")
_ute = getattr(rbj, "unsupported_test_errors", lambda *a: None)
check("REQ-503a(F2): 선택한 클래스가 unsupported batch-map 의 테스트 → 오류(사유 포함), 다른 클래스는 통과, 패턴 선택도 잡는다",
      ([("FixedMainBatchBlackBoxTest" in e and "form_unknown:" in e) for e in (_ute(_up, "com.x.FixedMainBatchBlackBoxTest") or [])],
       _ute(_up, "SettleBatchBlackBoxTest"), len(_ute(_up, "*BatchBlackBoxTest") or [])), ([True], [], 1))
(_up / "src/test/java/x").mkdir(parents=True)
(_up / "src/test/java/x/FixedMainBatchBlackBoxTest.java").write_text("class FixedMainBatchBlackBoxTest {}\n", encoding="utf-8")
check("REQ-503a(F2): 클래스 미지정이면 소스에 있는 unsupported 테스트 파일을 거부", len(_ute(_up, "") or []), 1)
_r, _l = _main(_up, "--test-classes", "FixedMainBatchBlackBoxTest", "--test-cmd", _OKCMD, "--skip-package")
check("REQ-503a(F2): main() — unsupported 테스트 클래스 → exit 3, 인프라 기동 전", (_r.returncode, "generation: unsupported" in _r.stdout, " up " in _l), (3, True, False))

# F5: 테스트 실행 경로 — 테스트 DB 비밀번호가 호스트 argv(테스트 명령)에 없고 env 로만 간다
_lg = Path(tempfile.mkdtemp())
(_lg / "log.py").write_text("import json, os, sys\nopen(%r, 'w').write(json.dumps({'argv': sys.argv, 'env': {k: v for k, v in os.environ.items() if k.startswith('BBTG_')}}))\n"
                            "print('Tests run: 1, Failures: 0, Errors: 0, Skipped: 0')\n" % str(_lg / "seen.json"), encoding="utf-8")
_fpj = _full_proj()
_r, _l, _e = _main_env(_fpj, "--test-cmd", "%s %s" % (sys.executable, _lg / "log.py"), "--skip-package")
_seen = json.loads((_lg / "seen.json").read_text(encoding="utf-8")) if (_lg / "seen.json").exists() else {"argv": [], "env": {}}
check("REQ-523a(F5): 테스트 명령 argv 에 테스트 DB 비밀번호·jvm-props·overlay-files·secret-values 없음, env 로 전달",
      (_r.returncode, any("plain_pass" in a for a in _seen["argv"]) or "-Dtest.batch.forms=required" not in _seen["argv"],
       any(a.startswith(("-Dtest.batch.jvm-props=", "-Dtest.batch.overlay-files=", "-Dtest.batch.secret-values=")) for a in _seen["argv"]),
       "plain_pass" in _seen["env"].get("BBTG_BATCH_JVM_PROPS", ""), "plain_pass" in _seen["env"].get("BBTG_BATCH_SECRET_VALUES", ""),
       "legacy.db.url" in _seen["env"].get("BBTG_BATCH_OVERLAY_FILES", ""), "plain_pass" in _r.stdout + _r.stderr),
      (0, False, False, True, True, True, False))

# F6: _SECRET_QUERY 에 credential, 짧은 비밀 리터럴(< 4자)은 값 마스킹에서 제외 (출력 훼손 방지)
check("REQ-523a(F6): URL 쿼리·로그의 credential= 값도 가린다", _rt("jdbc:x://h/db?credential=abc123&u=1 credential=zz9"), "jdbc:x://h/db?credential=***&u=1 credential=***")
rbj.register_secrets((), ("ab", "abcd"))
check("REQ-523a(F6): 4자 미만 비밀 리터럴은 값 마스킹하지 않는다 (출력 전체 훼손 방지), 4자 이상은 가린다", _rt("ab tab abcd"), "ab tab ***")
check("REQ-523a(F6): 최소 길이 규칙은 coverage_tools 한 곳 (secret_literals)", getattr(rbj, "secret_literals", lambda v: None)(["ab", "abcd", ""]), ["abcd"])
rbj.register_secrets((), ())

# F15: PROBE-* overlay 잔존은 보고만 하고 지우지 않는다 — 문구도 그렇게
_pr = _mk_proj()
(_pr / "docker/bbtg-overlay/PROBE-zz-1").mkdir(parents=True)
_r, _l = _main(_pr, "--test-cmd", _OKCMD, "--skip-package")
import re as _re15  # noqa: E402
check("REQ-595a(F15): PROBE-* 잔존 → exit 4, 프로브 overlay(보고만 함) 목록에만 있고 정리한 overlay 목록에는 없음, 디렉터리 유지 (재리뷰 N1)",
      (_r.returncode, bool(_re15.search(r"프로브 overlay \[[^\]]*PROBE-zz-1", _r.stdout)), bool(_re15.search(r"overlay 디렉터리 \[[^\]]*PROBE-zz-1", _r.stdout)),
       (_pr / "docker/bbtg-overlay/PROBE-zz-1").is_dir()),
      (4, True, False, True))

# ─── 4b Task 13: 헬퍼 일반화(service/profile/map_filter, 기본값 = 4a 동작)·pascal_name 대조·markLeak (REQ-526d, 503a, 595a) ───
check("REQ-526d: sandbox_yaml_errors(service=batch) unchanged",
      (rbj.sandbox_yaml_errors(_YML), rbj.sandbox_yaml_errors(_YML, service="batch"),
       rbj.sandbox_yaml_errors(_YML.replace("    networks: [bbtg-sandbox]\n", "    networks: [default, bbtg-sandbox]\n")),
       rbj.sandbox_yaml_errors(_YML.replace("  bbtg-sandbox: { internal: true }\n", "  bbtg-sandbox: {}\n"))),
      ([], [], ["compose YAML: batch networks=default, bbtg-sandbox (bbtg-sandbox 하나여야 함)"],
       ["compose YAML: 최상위 networks 에 bbtg-sandbox: { internal: true } 가 없습니다"]))
_SYML = _YML.replace("  batch:\n", "  scheduled:\n").replace("profiles: [batch]", "profiles: [scheduled]")
check("REQ-526d: sandbox_yaml_errors(service=scheduled) catches non-sandbox network",
      (rbj.sandbox_yaml_errors(_SYML, service="scheduled"),
       rbj.sandbox_yaml_errors(_SYML.replace("    networks: [bbtg-sandbox]\n", "    networks: [default, bbtg-sandbox]\n"), service="scheduled"),
       rbj.sandbox_yaml_errors(_SYML, service="batch")),
      ([], ["compose YAML: scheduled networks=default, bbtg-sandbox (bbtg-sandbox 하나여야 함)"], ["compose YAML: batch 서비스 블록이 없습니다"]))
check("REQ-526d: probe sandbox_errors(service=scheduled) — 모델 검사도 서비스 인자",
      (pf.sandbox_errors({"services": {"scheduled": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}}, service="scheduled"),
       bool(pf.sandbox_errors({"services": {"scheduled": {"networks": {"default": None, "bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}}, service="scheduled")),
       bool(pf.sandbox_errors({"services": {"scheduled": {"networks": {"bbtg-sandbox": None}}}, "networks": {"bbtg-sandbox": {"internal": True}}}))),
      ([], True, True))
_pn = Path(tempfile.mkdtemp())
(_pn / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_pn / ".bbtg/artifacts/batch-map/a.json").write_text(json.dumps({"kind": "batch_job", "name": "legacy-export", "pascal_name": "LegacyExport", "runtime": "spring",
                                                                 "generation": "unsupported", "generation_reasons": ["form_unknown: x"]}), encoding="utf-8")
(_pn / ".bbtg/artifacts/batch-map/b.json").write_text(json.dumps({"kind": "quartz_job", "name": "s/g.n", "pascal_name": "SGN", "runtime": "spring",
                                                                 "generation": "unsupported", "generation_reasons": ["trigger_unavailable: x"]}), encoding="utf-8")
check("REQ-503a: unsupported_test_errors 는 pascal_name 으로 클래스명을 대조 (N3) — 기본 kinds=batch_job·접미 Batch",
      ([e.split(":")[0] for e in rbj.unsupported_test_errors(_pn, "LegacyExportBatchBlackBoxTest")], rbj.unsupported_test_errors(_pn, "SGNScheduledBlackBoxTest")),
      (["LegacyExportBatchBlackBoxTest"], []))
check("REQ-503a: unsupported_test_errors(kinds=상주형, suffix=Scheduled) — 상주형 batch-map 의 <pascal_name>ScheduledBlackBoxTest",
      [e.split(":")[0] for e in rbj.unsupported_test_errors(_pn, "SGNScheduledBlackBoxTest,LegacyExportBatchBlackBoxTest",
                                                            kinds=rbj.forms.RESIDENT_KINDS, suffix="ScheduledBlackBoxTest")], ["SGNScheduledBlackBoxTest"])
# ↑ 기존 kinds= 호출의 하위 호환 검사 — RESIDENT_KINDS 값은 불변(spec §3.1)이라 kind 만으로 충분하다. 술어 경로는 아래 pred= 검사
# 4c Task 3: 엔트리 술어 라우팅 — cron_main 은 엔트리 lifecycle 로 종료형/상주형이 갈린다 (REQ-534d, spec §3.1)
_CM_T = {"kind": "cron_main", "runtime": "plain", "form": "F9", "lifecycle": "terminating"}
check("REQ-534d: terminating_nonboot accepts cron_main lifecycle=terminating plain; rejects resident",
      (rbj.terminating_nonboot(_CM_T), rbj.terminating_nonboot(dict(_CM_T, lifecycle="resident")), rbj.resident_nonboot(dict(_CM_T, lifecycle="resident")),
       rbj.resident_nonboot(_CM_T), rbj.terminating_nonboot(dict(_CM_T, runtime="boot"))),
      (True, False, True, False, False))
(_pn / ".bbtg/artifacts/batch-map/c.json").write_text(json.dumps(dict(_CM_T, name="com.example.os.ExportMain#run@0", pascal_name="ExportMainRun",
                                                                      generation="unsupported", generation_reasons=["trigger_unavailable: x"])), encoding="utf-8")


def _ute_pred(**kw):
    try:
        return [e.split(":")[0] for e in rbj.unsupported_test_errors(_pn, "ExportMainRunBatchBlackBoxTest,LegacyExportBatchBlackBoxTest,SGNScheduledBlackBoxTest", **kw)]
    except TypeError as exc:
        return repr(exc)


_pt4c = Path(tempfile.mkdtemp(prefix="pf-4c-"))
(_pt4c / ".bbtg/artifacts/batch-map").mkdir(parents=True)
for _fn4c, _m4c in (("a.json", dict(_CM_T, name="com.example.os.ExportMain#run@0")), ("b.json", dict(_CM_T, name="com.example.cu.ReportMain#report@0", lifecycle="resident")),
                    ("c.json", {"kind": "batch_job", "name": "legacy", "runtime": "spring"}), ("d.json", {"kind": "quartz_job", "name": "q", "runtime": "spring"}),
                    ("e.json", {"kind": "batch_job", "name": "bootjob", "runtime": "boot"})):
    (_pt4c / ".bbtg/artifacts/batch-map" / _fn4c).write_text(json.dumps(_m4c), encoding="utf-8")
(_pt4c / ".bbtg/artifacts/batch-map/z.json").write_text("{broken", encoding="utf-8")
check("REQ-534d: probe_forms.probe_targets collects terminating non-Boot maps incl. cron_main lifecycle=terminating",
      [m["name"] for m in pf.probe_targets(_pt4c)] if hasattr(pf, "probe_targets") else "no probe_targets", ["com.example.os.ExportMain#run@0", "legacy"])
shutil.rmtree(_pt4c, ignore_errors=True)
check("REQ-534d: unsupported_test_errors(pred=...) matches BatchBlackBoxTest of unsupported one-shot map",
      (_ute_pred(pred=rbj.terminating_nonboot), _ute_pred()), (["LegacyExportBatchBlackBoxTest", "ExportMainRunBatchBlackBoxTest"], ["LegacyExportBatchBlackBoxTest"]))   # batch-map 파일 이름순(a·c)
if _JAVA_SKIP_REASON:
    skip("REQ-595a: markLeak", _JAVA_SKIP_REASON)
else:
    subprocess.run([JAVAC, "-cp", str(_cls), "-d", str(_cls), str(SUPPORT / "LeakProbe.java")], check=True)
    _lr1 = Path(tempfile.mkdtemp())
    subprocess.run([JAVA, "-Dtest.batch.run-dir=" + str(_lr1), "-cp", str(_cls), "LeakProbe", "unknown", "TR1AAAA0009"], capture_output=True, text=True, timeout=60)
    check("REQ-595a: markLeak on unknown tid does not increase runs",
          (rbj.summarize_runs(_lr1)["runs"], rbj.record_leaks(_lr1)), (0, ["TR1AAAA0009"]))
    _lr2 = Path(tempfile.mkdtemp())
    subprocess.run([JAVA, "-Dtest.batch.run-dir=" + str(_lr2), "-cp", str(_cls), "LeakProbe", "known", "TR1AAAA0008"], capture_output=True, text=True, timeout=60)
    _lrec2 = json.loads((_lr2 / "TR1AAAA0008.json").read_text(encoding="utf-8")) if (_lr2 / "TR1AAAA0008.json").exists() else {}
    check("REQ-595a: markLeak on a recorded tid keeps one run and sets leak:true",
          (rbj.summarize_runs(_lr2)["runs"], rbj.record_leaks(_lr2), _lrec2.get("state"), _lrec2.get("leak")), (1, ["TR1AAAA0008"], "EXITED", True))

# ─── 4b Task 14: --probe-forms jvm_sysprop → overlay_file 폴백·정리 레지스트리 보고·YAML 원문 검사, N3, rmtree (REQ-521, 525d, 526d, 595a, 503a) ───


class _OverlayOnlyOps(_FakeOps):
    """local override 앱 흉내 — -D 는 무시되고(상관 행 0) overlay(-v …:/bbtg-overlay:ro)로 돈 실행만 상관 행 1. 실행 시점의 overlay 내용을 기록한다."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.last_overlay, self.overlay_texts = False, []

    def compose(self, *args, input_text=None, timeout=900, env=None):
        if args and args[0] == "run":
            vols = [str(x) for x in args if str(x).endswith(":/bbtg-overlay:ro")]
            self.last_overlay = bool(vols)
            for v in vols:
                d = Path(v[:-len(":/bbtg-overlay:ro")])
                self.overlay_texts += [p.read_text(encoding="utf-8") for p in sorted(d.rglob("*.properties"))]
        return super().compose(*args, input_text=input_text, timeout=timeout, env=env)

    def mysql(self, sql, db="", input_text=None, user=None, password=None):
        if "BATCH_JOB_EXECUTION_PARAMS" in sql and not sql.startswith("SELECT COLUMN_NAME FROM information_schema"):
            self.calls.append(("mysql", sql, db, bool(input_text), user))
            return 0, "%d\n" % (1 if self.last_overlay else 0)
        return super().mysql(sql, db=db, input_text=input_text, user=user, password=password)


(_pp / "src/main/resources/strict.properties").write_text("strict.db.url=jdbc:mysql://localhost:3306/plaindb\nstrict.db.user=plain_user\n", encoding="utf-8")
_strict_fb = {"kind": "batch_job", "name": "strictExport", "runtime": "spring", "probe": {"required": True, "verified": None},
              "launch": {"runtime_main": {"main": "com.example.plain.StrictMain", "style": "annotation_context", "args_format": "k=v...", "job_arg": "strictExport"}},
              "overrides": [{"key": "strict.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source", "file": "strict.properties"}},
                            {"key": "strict.db.user", "via": "jvm_sysprop", "role": "db_user", "source": {"kind": "property_source", "file": "strict.properties"}}]}
_fbo = _OverlayOnlyOps()
_fbr = pf.run_probe(_fbo, _pp, [_strict_fb], dict(_RT), "R20", rebuild=lambda: dict(_RT), nonce="f20")
_fbe = _fbr["entries"].get("strictExport") or {}
_fb_runs = [c for c in _fbo.calls if c[0] == "compose" and c[1] == "run"]
_fb_envs = [e for k, e in _fbo.envs if k == "run"]
check("REQ-521: jvm_sysprop unverified + classpath file source → overlay retry → via_fallback_from recorded",
      ((_fbe.get("verified"), _fbe.get("via"), _fbe.get("via_fallback_from")), len(_fb_runs),
       [any(str(x).endswith(":/bbtg-overlay:ro") for x in r) for r in _fb_runs],
       "-Dstrict.db.url=" in _fb_envs[0].get("JAVA_TOOL_OPTIONS", ""), "-Dstrict.db.url=" in (_fb_envs[1:] or [{}])[0].get("JAVA_TOOL_OPTIONS", ""),
       [r[-1] for r in _fb_runs], any("strict.db.url=jdbc\\:mysql\\://db\\:3306/bbtg_probe_r20_f20" in t and "strict.db.user=bbtg_probe_r20_f20" in t
                                      for t in _fbo.overlay_texts),
       (_pp / "docker/bbtg-overlay/PROBE-f20-2").exists(), _fbr["leaks"]),
      ((True, "overlay_file", "jvm_sysprop"), 2, [False, True], True, False, ["bbtg.tid=PROBE-f20-1", "bbtg.tid=PROBE-f20-2"], True, False, []))
_fbn = pf.run_probe(_OverlayOnlyOps(), _pp, [_settle_map], dict(_RT), "R20", rebuild=lambda: dict(_RT), nonce="f21")   # settle: 출처에 file 없음 → 폴백 대상 아님
_fb_sp = dict(_strict_fb, name="sysOnly", overrides=[{"key": "strict.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "sysprop"}}])
_fbso = _OverlayOnlyOps()
_fbs = pf.run_probe(_fbso, _pp, [_fb_sp], dict(_RT), "R20", rebuild=lambda: dict(_RT), nonce="f22")
_fbse = _fbs["entries"].get("sysOnly") or {}
check("REQ-521: sysprop-only source → no fallback",
      ((_fbse.get("verified"), _fbse.get("via"), "via_fallback_from" in _fbse), len([c for c in _fbso.calls if c[0] == "compose" and c[1] == "run"]),
       pf.exit_code_for(_fbs["entries"], _fbs["leaks"]), ((_fbn["entries"].get("settle") or {}).get("verified"), "via_fallback_from" in (_fbn["entries"].get("settle") or {}))),
      ((False, "jvm_sysprop", False), 1, 1, (False, False)))
check("REQ-521: 폴백도 미검증이면 원래 via 결과 + fallback 시도 기록 (verified 로 바꾸지 않는다)",
      (lambda r: ((r.get("verified"), r.get("via"), "via_fallback_from" in r, (r.get("fallback") or {}).get("via"), (r.get("fallback") or {}).get("verified"))))(
          pf.run_probe(_FakeOps(params=0), _pp, [_strict_fb], dict(_RT), "R20", rebuild=lambda: dict(_RT), nonce="f23")["entries"]["strictExport"]),
      (False, "jvm_sysprop", False, "overlay_file", False))
check("REQ-521: 네이티브 via 기록 — settle=jvm_sysprop, legacyExport=overlay_file (폴백 없음)",
      {k: (v.get("via"), "via_fallback_from" in v) for k, v in pf.run_probe(_FakeOps(), _pp, [_settle_map, _legacy_map], dict(_RT), "R20",
                                                                           rebuild=lambda: dict(_RT), nonce="f24")["entries"].items()},
      {"settle": ("jvm_sysprop", False), "legacyExport": ("overlay_file", False)})

# 정리 레지스트리 보고 (4b §13 후속 3)
import contextlib as _cl14, io as _io14
_srp = Path(tempfile.mkdtemp())
(_srp / "docker/init-db").mkdir(parents=True)
(_srp / pf.REGISTRY_DIR).mkdir(parents=True)
(_srp / pf.REGISTRY_DIR / "bbtg_probe_other_abc123.json").write_text(json.dumps({"schema": "bbtg_probe_other_abc123", "user": "bbtg_probe_other_abc123",
                                                                                  "run_id": "OTHER"}), encoding="utf-8")
(_srp / "docker/bbtg-overlay/PROBE-abc123-1").mkdir(parents=True)
_sro = _FakeOps()
_srbuf = _io14.StringIO()
with _cl14.redirect_stdout(_srbuf), _cl14.redirect_stderr(_srbuf):
    _srr = pf.run_probe(_sro, _srp, [_settle_map], dict(_RT), "R30", rebuild=lambda: dict(_RT), nonce="e30")
_sr_sql = [c[1] for c in _sro.calls if c[0] == "mysql"]
check("REQ-595a: stale probe registry from other RUN_ID → reported, not deleted, exit unaffected",
      ((_srp / pf.REGISTRY_DIR / "bbtg_probe_other_abc123.json").exists(), (_srp / "docker/bbtg-overlay/PROBE-abc123-1").is_dir(),
       any("bbtg_probe_other_abc123" in s for s in _sr_sql), ("rm-label", "bbtg.probe=bbtg_probe_other_abc123") in _sro.calls,
       [x.get("schema") for x in (_srr.get("stale_registry") or {}).get("reported", [])],
       "OTHER" in _srbuf.getvalue() and "DROP DATABASE IF EXISTS `bbtg_probe_other_abc123`" in _srbuf.getvalue()
       and "label=bbtg.probe=bbtg_probe_other_abc123" in _srbuf.getvalue(),
       _srr["leaks"], pf.exit_code_for(_srr["entries"], _srr["leaks"])),
      (True, True, False, False, ["bbtg_probe_other_abc123"], True, [], 0))
(_srp / pf.REGISTRY_DIR / "bbtg_probe_r31_0dd111.json").write_text(json.dumps({"schema": "bbtg_probe_r31_0dd111", "user": "bbtg_probe_r31_0dd111",
                                                                                "run_id": "R31"}), encoding="utf-8")
(_srp / "docker/bbtg-overlay/PROBE-0dd111-3").mkdir(parents=True)
_sso = _FakeOps()
with _cl14.redirect_stdout(_io14.StringIO()), _cl14.redirect_stderr(_io14.StringIO()):
    _ssr = pf.run_probe(_sso, _srp, [_settle_map], dict(_RT), "R31", rebuild=lambda: dict(_RT), nonce="e31")
_ss_sql = [c[1] for c in _sso.calls if c[0] == "mysql"]
_ss_create = next((i for i, c in enumerate(_sso.calls) if c[0] == "mysql" and str(c[1]).startswith("CREATE DATABASE")), -1)
_ss_drop = next((i for i, c in enumerate(_sso.calls) if c[0] == "mysql" and c[1] == "DROP DATABASE IF EXISTS `bbtg_probe_r31_0dd111`"), 99)
check("REQ-595a: stale registry of same RUN_ID → cleaned",
      ((_srp / pf.REGISTRY_DIR / "bbtg_probe_r31_0dd111.json").exists(), (_srp / "docker/bbtg-overlay/PROBE-0dd111-3").exists(),
       "DROP DATABASE IF EXISTS `bbtg_probe_r31_0dd111`" in _ss_sql, "DROP USER IF EXISTS 'bbtg_probe_r31_0dd111'@'%'" in _ss_sql,
       ("rm-label", "bbtg.probe=bbtg_probe_r31_0dd111") in _sso.calls, _ss_drop < _ss_create,
       (_ssr.get("stale_registry") or {}).get("cleaned"), (_srp / pf.REGISTRY_DIR / "bbtg_probe_other_abc123.json").exists(), _ssr["leaks"]),
      (False, False, True, True, True, True, ["bbtg_probe_r31_0dd111"], True, []))
(_srp / pf.REGISTRY_DIR / "bbtg_probe_r32_bad222.json").write_text(json.dumps({"schema": "bbtg_probe_r32_bad222", "user": "bbtg_probe_r32_bad222",
                                                                                "run_id": "R32"}), encoding="utf-8")
with _cl14.redirect_stdout(_io14.StringIO()), _cl14.redirect_stderr(_io14.StringIO()):
    _sfr = pf.run_probe(_FakeOps(drop_fail=True), _srp, [_settle_map], dict(_RT), "R32", rebuild=lambda: dict(_RT), nonce="e32")
check("REQ-595a: 같은 RUN_ID 잔존 정리가 실패하면 레지스트리를 남기고 누수로 보고 (exit 4)",
      ((_srp / pf.REGISTRY_DIR / "bbtg_probe_r32_bad222.json").exists(), any("bbtg_probe_r32_bad222" in x for x in _sfr["leaks"]),
       pf.exit_code_for(_sfr["entries"], _sfr["leaks"])), (True, True, 4))
for _f14 in (_srp / pf.REGISTRY_DIR).glob("bbtg_probe_r32_*.json"):
    _f14.unlink()
(_srp / pf.REGISTRY_DIR / "bbtg_probe_x_y.json").write_text("{not json", encoding="utf-8")
(_srp / pf.REGISTRY_DIR / "evil.json").write_text(json.dumps({"schema": "x`; DROP DATABASE prod; --", "user": "u", "run_id": "R33"}), encoding="utf-8")
_sbo = _FakeOps()
with _cl14.redirect_stdout(_io14.StringIO()), _cl14.redirect_stderr(_io14.StringIO()):
    _sbr = pf.run_probe(_sbo, _srp, [_settle_map], dict(_RT), "R33", rebuild=lambda: dict(_RT), nonce="e33")
check("REQ-595a: 깨진 레지스트리·프로브 이름이 아닌 schema 는 보고만 (SQL 에 싣지 않음, 파일 유지, exit 영향 없음)",
      ((_srp / pf.REGISTRY_DIR / "bbtg_probe_x_y.json").exists(), (_srp / pf.REGISTRY_DIR / "evil.json").exists(),
       any("prod" in str(c[1]) for c in _sbo.calls if c[0] == "mysql"), sorted(x.get("file") for x in (_sbr.get("stale_registry") or {}).get("reported", [])
                                                                          if x.get("file") in ("bbtg_probe_x_y.json", "evil.json")),
       pf.exit_code_for(_sbr["entries"], _sbr["leaks"])),
      (True, True, False, ["bbtg_probe_x_y.json", "evil.json"], 0))

# --probe-forms 도 YAML 원문 검사 (4b §13 후속 4)
_yp = _mk_proj(verified=None)
(_yp / "docker/docker-compose.yml").write_text(_YML2.replace("    networks: [bbtg-sandbox]\n", "    networks: [default, bbtg-sandbox]\n", 1)
                                               if "    networks: [bbtg-sandbox]\n" in _YML2 else "broken", encoding="utf-8")
_yo = _FakeOps()
_rc, _yout, _yseen = _cli_direct(_yp, _yo)
check("REQ-526d: --probe-forms rejects YAML text with batch on non-sandbox network",
      (_rc, "compose YAML: batch networks=default, bbtg-sandbox" in _yout, len(_yseen["ops"]), len(_yo.calls)), (3, True, 0, 0))
_rc, _yout2, _yseen2 = _cli_direct(_mk_proj(verified=None), _FakeOps())
check("REQ-526d: --probe-forms YAML 원문이 레시피 그대로면 통과 (대조군)", (_rc, "compose YAML" in _yout2, len(_yseen2["ops"])), (0, False, 1))

# N3: 비식별자 job id 의 테스트 클래스명은 batch-map pascal_name
_pn3 = Path(tempfile.mkdtemp())
(_pn3 / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_pn3 / "src/test/java/com/x").mkdir(parents=True)
(_pn3 / "src/test/java/com/x/SettleDailyJobBatchBlackBoxTest.java").write_text("class X {}", encoding="utf-8")
(_pn3 / ".bbtg/artifacts/batch-map/settle-daily.json").write_text(json.dumps({"kind": "batch_job", "name": "settle.daily-job", "pascal_name": "SettleDailyJob",
                                                                              "runtime": "spring", "generation": "unsupported",
                                                                              "generation_reasons": ["override_unverified: x"]}), encoding="utf-8")
check("REQ-503a: unsupported_test_errors matches <pascal_name>BatchBlackBoxTest for non-identifier job ids",
      ([e.split(":")[0] for e in rbj.unsupported_test_errors(_pn3, "com.x.SettleDailyJobBatchBlackBoxTest#happyPath")],
       [e.split(":")[0] for e in rbj.unsupported_test_errors(_pn3, "")],
       rbj.unsupported_test_errors(_pn3, "Settle.daily-jobBatchBlackBoxTest"), [e.split(":")[0] for e in rbj.unsupported_test_errors(_pn3, "*BatchBlackBoxTest")]),
      (["SettleDailyJobBatchBlackBoxTest"], ["SettleDailyJobBatchBlackBoxTest"], [], ["SettleDailyJobBatchBlackBoxTest"]))

# ─── Task 14 fix round 1 ───
# F1 (Ruling 2026-10-23, 4a E-6): 살아 있는 프로브는 자기 레지스트리 entry 에 flock — 락이 잡힌 entry 는 같은 RUN_ID 라도 정리하지 않는다
_lkp = Path(tempfile.mkdtemp())
(_lkp / "docker/init-db").mkdir(parents=True)
(_lkp / pf.REGISTRY_DIR).mkdir(parents=True)
_lk_reg = _lkp / pf.REGISTRY_DIR / "bbtg_probe_r40_aaa111.json"
_lk_reg.write_text(json.dumps({"schema": "bbtg_probe_r40_aaa111", "user": "bbtg_probe_r40_aaa111", "run_id": "R40", "nonce": "aaa111"}), encoding="utf-8")
(_lkp / "docker/bbtg-overlay/PROBE-aaa111-1").mkdir(parents=True)
_lk_holder = subprocess.Popen([sys.executable, "-c", "import fcntl,os,sys,time\nfd=os.open(sys.argv[1],os.O_RDWR)\nfcntl.flock(fd,fcntl.LOCK_EX)\n"
                               "print('locked',flush=True)\ntime.sleep(120)", str(_lk_reg)], stdout=subprocess.PIPE, text=True)
try:
    _lk_ready = _lk_holder.stdout.readline().strip()
    _lko = _FakeOps()
    with _cl14.redirect_stdout(_io14.StringIO()), _cl14.redirect_stderr(_io14.StringIO()):
        _lkr = pf.run_probe(_lko, _lkp, [_settle_map], dict(_RT), "R40", rebuild=lambda: dict(_RT), nonce="e40")
    check("REQ-595a: live probe registry (flock held by another process, same RUN_ID) → not cleaned, not reported as leftover",
          (_lk_ready, _lk_reg.exists(), (_lkp / "docker/bbtg-overlay/PROBE-aaa111-1").is_dir(),
           any("bbtg_probe_r40_aaa111" in str(c[1]) for c in _lko.calls if c[0] in ("mysql", "rm-label")),
           (_lkr.get("stale_registry") or {}).get("cleaned"), [x.get("schema") for x in (_lkr.get("stale_registry") or {}).get("reported", [])],
           (_lkr.get("stale_registry") or {}).get("live"), _lkr["leaks"]),
          ("locked", True, True, False, [], [], ["bbtg_probe_r40_aaa111"], []))
finally:
    _lk_holder.kill()
    _lk_holder.wait()
_lko2 = _FakeOps()
with _cl14.redirect_stdout(_io14.StringIO()), _cl14.redirect_stderr(_io14.StringIO()):
    _lkr2 = pf.run_probe(_lko2, _lkp, [_settle_map], dict(_RT), "R40", rebuild=lambda: dict(_RT), nonce="e41")
check("REQ-595a: same-RUN_ID leftover whose lock is free (holder gone) → cleaned",
      (_lk_reg.exists(), (_lkp / "docker/bbtg-overlay/PROBE-aaa111-1").exists(), "DROP DATABASE IF EXISTS `bbtg_probe_r40_aaa111`" in [c[1] for c in _lko2.calls if c[0] == "mysql"],
       (_lkr2.get("stale_registry") or {}).get("cleaned")), (False, False, True, ["bbtg_probe_r40_aaa111"]))
import fcntl as _fcntl14


class _RegLockOps(_FakeOps):
    """프로브가 도는 동안(첫 run 시점) 자기 레지스트리 entry 에 락이 잡혀 있는지 다른 fd 로 확인한다."""

    def __init__(self, reg, **kw):
        super().__init__(**kw)
        self.reg, self.locked_during_run = reg, None

    def compose(self, *args, input_text=None, timeout=900, env=None):
        if args and args[0] == "run" and self.locked_during_run is None:
            fd = os.open(str(self.reg), os.O_RDWR)
            try:
                _fcntl14.flock(fd, _fcntl14.LOCK_EX | _fcntl14.LOCK_NB)
                self.locked_during_run = False
                _fcntl14.flock(fd, _fcntl14.LOCK_UN)
            except BlockingIOError:
                self.locked_during_run = True
            finally:
                os.close(fd)
        return super().compose(*args, input_text=input_text, timeout=timeout, env=env)


_rlo = _RegLockOps(_lkp / pf.REGISTRY_DIR / "bbtg_probe_r41_e42.json")
with _cl14.redirect_stdout(_io14.StringIO()), _cl14.redirect_stderr(_io14.StringIO()):
    pf.run_probe(_rlo, _lkp, [_settle_map], dict(_RT), "R41", rebuild=lambda: dict(_RT), nonce="e42")
check("REQ-595a: a running probe holds flock on its own registry entry (released + unlinked after cleanup)",
      (_rlo.locked_during_run, (_lkp / pf.REGISTRY_DIR / "bbtg_probe_r41_e42.json").exists()), (True, False))
# F3: 레지스트리 nonce 는 schema 끝 조각과 같은 6자리 hex 여야 한다 — 아니면 보고만
(_lkp / pf.REGISTRY_DIR / "bbtg_probe_r42_aaa111.json").write_text(json.dumps({"schema": "bbtg_probe_r42_aaa111", "user": "bbtg_probe_r42_aaa111",
                                                                                "run_id": "R42", "nonce": "bbb222"}), encoding="utf-8")
(_lkp / pf.REGISTRY_DIR / "bbtg_probe_r42_zz.json").write_text(json.dumps({"schema": "bbtg_probe_r42_zz", "user": "bbtg_probe_r42_zz", "run_id": "R42"}),
                                                                 encoding="utf-8")
(_lkp / "docker/bbtg-overlay/PROBE-bbb222-1").mkdir(parents=True)
_nmo = _FakeOps()
with _cl14.redirect_stdout(_io14.StringIO()), _cl14.redirect_stderr(_io14.StringIO()):
    _nmr = pf.run_probe(_nmo, _lkp, [_settle_map], dict(_RT), "R42", rebuild=lambda: dict(_RT), nonce="e43")
check("REQ-595a: registry nonce ≠ schema suffix or not 6-hex → report only (no overlay/SQL touched)",
      ((_lkp / "docker/bbtg-overlay/PROBE-bbb222-1").is_dir(), (_lkp / pf.REGISTRY_DIR / "bbtg_probe_r42_aaa111.json").exists(),
       (_lkp / pf.REGISTRY_DIR / "bbtg_probe_r42_zz.json").exists(),
       any(("aaa111" in str(c[1]) or "_zz" in str(c[1])) for c in _nmo.calls if c[0] in ("mysql", "rm-label")),
       sorted(x.get("file") for x in (_nmr.get("stale_registry") or {}).get("reported", []))),
      (True, True, True, False, ["bbtg_probe_r42_aaa111.json", "bbtg_probe_r42_zz.json"]))

# F2: overlay 경로 이탈 (`classpath:../../../x.properties`) — 밖을 읽지도 쓰지도 않는다
_tvb = Path(tempfile.mkdtemp())
_tvp = _tvb / "a/b/proj"
(_tvp / "docker/init-db").mkdir(parents=True)
(_tvp / "src/main/resources").mkdir(parents=True)
(_tvp / "x.properties").write_text("strict.db.url=ORIGINAL\nstrict.db.user=ORIGINAL\n", encoding="utf-8")   # res/../../../x.properties = proj/x.properties
_tv_src = {"kind": "property_source", "file": "../../../x.properties"}
_tv_map = dict(_strict_fb, overrides=[{"key": "strict.db.url", "via": "jvm_sysprop", "role": "db_url", "source": dict(_tv_src)},
                                      {"key": "strict.db.user", "via": "jvm_sysprop", "role": "db_user", "source": dict(_tv_src)}])
_tvo = _OverlayOnlyOps()
_tvr = pf.run_probe(_tvo, _tvp, [_tv_map], dict(_RT), "R43", rebuild=lambda: dict(_RT), nonce="e44")
_tve = _tvr["entries"].get("strictExport") or {}
check("REQ-521: fallback with source classpath:../../../x.properties → no overlay retry, file outside untouched",
      ((_tve.get("verified"), "via_fallback_from" in _tve), len([c for c in _tvo.calls if c[0] == "compose" and c[1] == "run"]),
       (_tvp / "x.properties").read_text(encoding="utf-8")), ((False, False), 1, "strict.db.url=ORIGINAL\nstrict.db.user=ORIGINAL\n"))
_tv_ov = dict(_tv_map, overrides=[dict(o, via="overlay_file") for o in _tv_map["overrides"]])
try:
    pf.run_probe(_FakeOps(), _tvp, [_tv_ov], dict(_RT), "R43", rebuild=lambda: dict(_RT), nonce="e45")
    _tv_abort = "no abort"
except pf.ProbeAbort as exc:
    _tv_abort = str(exc)
check("REQ-521: overlay_file override with ../ source → ProbeAbort override_unverified:, outside file untouched",
      (_tv_abort.startswith("override_unverified:") and "outside" in _tv_abort, (_tvp / "x.properties").read_text(encoding="utf-8")),
      (True, "strict.db.url=ORIGINAL\nstrict.db.user=ORIGINAL\n"))
_tv_err = []
for _bad in ("../../../x.properties", "/etc/passwd", "a/../../x.properties"):
    try:
        rbj.config_sources.overlay_files([{"key": "k", "via": "overlay_file", "role": "db_url", "source": {"kind": "property_source", "file": _bad}}],
                                         {"db_url": "v"}, _tvp)
        _tv_err.append("accepted")
    except ValueError as exc:
        _tv_err.append(str(exc).split(":")[0])
check("REQ-521: overlay_files rejects absolute / .. sources (override_unverified:)", _tv_err, ["override_unverified"] * 3)
_tv_w = []
for _bad in ("../x.properties", "/tmp/x.properties", "sub/../../x.properties"):
    try:
        rbj.write_launch_overlay(_tvp / "docker", "T1LNCH0001", {_bad: "k=v"})
        _tv_w.append("written")
    except ValueError:
        _tv_w.append("rejected")
check("REQ-521: write_launch_overlay (shared helper) rejects paths outside the overlay dir",
      (_tv_w, (_tvp / "docker/x.properties").exists(), (_tvp / "docker/bbtg-overlay/x.properties").exists()), (["rejected"] * 3, False, False))
check("REQ-521: write_launch_overlay keeps nested in-dir paths + ${TID}",
      (rbj.write_launch_overlay(_tvp / "docker", "T1LNCH0002", {"conf/a.properties": "t=${TID}"}) / "conf/a.properties").read_text(encoding="utf-8"),
      "t=T1LNCH0002")
# F4: 폴백 kind 필터 — property_source·placeholder 만 (classpath_file·sysenv 는 file 이 있어도 아님)
check("REQ-521: overlay_fallback only for property_source/placeholder sources",
      [rbj.config_sources.overlay_fallback([{"key": "k", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": kd, "file": "a.properties"}}]) is not None
       for kd in ("property_source", "placeholder", "classpath_file", "sysenv", "sysprop")],
      [True, True, False, False, False])
# F5: overlay 재실행의 class_error 도 runnable_jar → copy-dependencies 재시도를 일으킨다
_cfo = _OverlayOnlyOps(class_error_runs={2})
_cf_rb = []
_cfr = pf.run_probe(_cfo, _pp, [_strict_fb], dict(_RT, strategy="runnable_jar"), "R44", rebuild=lambda: (_cf_rb.append(1), dict(_RT))[1], nonce="e46")
_cfe = _cfr["entries"].get("strictExport") or {}
check("REQ-526a: class_error on the overlay re-run → copy-dependencies rebuild + retry (fallback verified)",
      (len(_cf_rb), _cfe.get("verified"), _cfe.get("via_fallback_from"), _cfe.get("runtime_fallback")), (1, True, "jvm_sysprop", True))

# rmtree onerror(3.12 에서 deprecated) → onexc 분기 (4b §13)
_h14 = lambda f, p, e: None
check("REQ-595a: rmtree uses onexc on 3.12+",
      (sorted(rbj._rmtree_kwargs(_h14, (3, 12))), sorted(rbj._rmtree_kwargs(_h14, (3, 13, 1))), sorted(rbj._rmtree_kwargs(_h14, (3, 11))),
       sorted(rbj._rmtree_kwargs(_h14, (3, 9))), sorted(rbj._rmtree_kwargs(_h14))[0] == ("onexc" if sys.version_info >= (3, 12) else "onerror")),
      (["onexc"], ["onexc"], ["onerror"], ["onerror"], True))
_ro14 = Path(tempfile.mkdtemp()) / "T1"
(_ro14 / "sub").mkdir(parents=True)
(_ro14 / "sub/f.txt").write_text("x", encoding="utf-8")
os.chmod(_ro14 / "sub", 0o500)
import warnings as _w14
with _w14.catch_warnings(record=True) as _wl14:
    _w14.simplefilter("always")
    _rm14 = rbj._force_rmtree(_ro14)
check("REQ-595a: _force_rmtree 는 읽기 전용 하위 디렉터리도 지우고 DeprecationWarning 을 내지 않는다",
      (_rm14, _ro14.exists(), [str(w.message) for w in _wl14 if issubclass(w.category, DeprecationWarning)]), (True, False, []))

# ─── 4c Task 12: 1회 실행형 F9 — run-batch-job 스키마 sys props·레지스트리·누수, F2 주입 분리, unsupported 차단, --probe-forms (spec §8) ───
_OS_OVR = [{"key": k, "source": {"kind": "classpath_file", "file": "app.properties"}, "via": "overlay_file", "role": r}
           for k, r in (("db.url", "db_url"), ("db.user", "db_user"), ("db.password", "db_password"), ("partner.base-url", "base_url"))]
_OS_MAP = {"kind": "cron_main", "name": "com.example.os.ExportMain#export@0", "file_stem": "export-main-export", "pascal_name": "ExportMainExport",
           "scheduler": "one_shot", "lifecycle": "terminating", "runtime": "plain", "form": "F9", "generation": "supported", "generation_reasons": [],
           "launch": {"runtime_main": {"main": "com.example.os.ExportMain", "style": "plain", "args_format": ""}}, "overrides": _OS_OVR,
           "effects": {"tables": [{"name": "export_input", "access": "read"}, {"name": "export_result", "access": "insert"}], "url_properties": ["partner.base-url"]},
           "external_isolation": {"mode": "url_prefix"}, "isolation": {"mode": "db_per_test"}, "probe": {"required": True, "verified": True}}


def _mk_os_proj(f2=False, os_map=True, extra_os=None):
    """1회 실행형(+선택: F2) 프로젝트 — runtime plain, app.properties 원본, init-db DDL, sandbox compose, forms-probe verified."""
    p = _mk_proj(probe_file=False)
    rt = json.loads((p / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    rt.update({"runtime": "plain", "container_db": {"url": "jdbc:mysql://db:3306/app", "user": "app", "password": "apppw99"}})
    (p / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(rt), encoding="utf-8")
    (p / "src/main/resources/app.properties").write_text("db.url=jdbc:mysql://localhost:3306/app\ndb.user=app\ndb.password=app\npartner.base-url=http://x\n",
                                                          encoding="utf-8")
    (p / "src/main/resources/legacy-db.properties").write_text("legacy.db.url=x\n", encoding="utf-8")
    (p / "docker/init-db").mkdir(parents=True)
    (p / "docker/init-db/00-init.sql").write_text("CREATE TABLE export_result (id INT);\n", encoding="utf-8")
    bm = p / ".bbtg/artifacts/batch-map"
    if not f2:
        (bm / "settle.json").unlink()
    else:
        (bm / "settle.json").write_text(json.dumps({"kind": "batch_job", "name": "settle", "runtime": "spring", "probe": {"required": True, "verified": True},
                                                    "overrides": [{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url"},
                                                                  {"key": "legacy.db.url", "via": "overlay_file", "role": "db_url",
                                                                   "source": {"kind": "classpath_file", "file": "legacy-db.properties"}}]}), encoding="utf-8")
    entries = {"settle": {"verified": True}} if f2 else {}
    for m in ([_OS_MAP] if os_map else []) + list(extra_os or []):
        (bm / (m["file_stem"] + ".json")).write_text(json.dumps(m), encoding="utf-8")
        entries[m["name"]] = {"verified": True}
    (p / ".bbtg/artifacts/test-env/forms-probe.json").write_text(json.dumps({"jar_sha256": _jcd(p / "target/app.jar"), "resources": {}, "entries": entries}),
                                                                 encoding="utf-8")
    return p


_HOST_DB = "jdbc:mysql://localhost:13307/app?connectionTimeZone=UTC"
_op = _mk_os_proj()
_oc = rbj.oneshot_config(_op, _op / "docker", "R5", _HOST_DB, "app", "app_pw", "root", "rootpw7")
_reg = _op / ".bbtg/artifacts/batch-runs/R5/schemas.txt"
check("REQ-540a: one_shot map → test.schema.* sys props + registry; F2-only project unchanged argv",
      (_oc["errors"], [x for x in _oc["props"] if x.startswith(("-Dtest.schema.", "-Dtest.db.admin.", "-Dtest.batch."))], _oc["env"], _oc["schema"]),
      ([], ["-Dtest.batch.batch-map-dir=%s" % (_op / ".bbtg/artifacts/batch-map"), "-Dtest.batch.runtime-json=%s" % (_op / ".bbtg/artifacts/test-env/runtime.json"),
            "-Dtest.batch.project-dir=%s" % _op, "-Dtest.batch.overlay-dir=%s" % (_op / "docker/bbtg-overlay"),
            "-Dtest.db.admin.url=%s" % _HOST_DB, "-Dtest.db.admin.user=root", "-Dtest.schema.base=app", "-Dtest.schema.ddl=%s" % (_op / "docker/init-db/00-init.sql"),
            "-Dtest.schema.ddl-strategy=files", "-Dtest.schema.registry=%s" % _reg, "-Dtest.schema.container-url=jdbc:mysql://db:3306/app",
            "-Dtest.schema.dialect=mysql", "-Dtest.schema.grant=true"],
       {"BBTG_DB_ADMIN_PASSWORD": "rootpw7"}, {"base": "app", "dialect": "mysql", "registry": _reg}))
# F2 전용 프로젝트: 1회 실행형 설정은 비고, forms_config 는 HEAD(4a/4b) 출력과 같다 (green before and after — 골든은 Task 12 직전 코드로 찍음)
_f2p = _mk_proj(overrides=[{"key": "batch.db.url", "via": "jvm_sysprop", "role": "db_url"}, {"key": "batch.db.password", "via": "jvm_sysprop", "role": "db_password"},
                           {"key": "partner.base-url", "via": "jvm_sysprop", "role": "base_url"},
                           {"key": "legacy.db.url", "via": "overlay_file", "role": "db_url", "source": {"kind": "classpath_file", "file": "legacy-db.properties"}}])
(_f2p / "src/main/resources/legacy-db.properties").write_text("legacy.db.url=x\n", encoding="utf-8")
_F2_GOLDEN = {"env": {"BBTG_BATCH_JVM_PROPS": "{\"batch.db.password\":\"plain_pass\",\"batch.db.url\":\"jdbc:mysql://db:3306/plaindb\",\"partner.base-url\":\"http://wiremock:8080/t/${TID}\",\"x.y\":\"1\"}",
                      "BBTG_BATCH_OVERLAY_FILES": "{\"legacy-db.properties\":\"legacy.db.url=jdbc\\\\:mysql\\\\://db\\\\:3306/plaindb\\n\"}",
                      "BBTG_BATCH_SECRET_VALUES": "[\"plain_pass\"]"},
              "errors": [], "files": {"legacy-db.properties": "legacy.db.url=jdbc\\:mysql\\://db\\:3306/plaindb\n"},
              "jvm": {"batch.db.password": "plain_pass", "batch.db.url": "jdbc:mysql://db:3306/plaindb", "partner.base-url": "http://wiremock:8080/t/${TID}", "x.y": "1"},
              "props": ["-Dtest.batch.forms=required", "-Dtest.batch.secret-keys=[\"batch.db.password\"]", "-Dtest.batch.overlay-dir=/cdir/bbtg-overlay"]}
check("REQ-540a: F2-only project — oneshot_config empty, forms_config byte-identical to 4b (green before and after)",
      (rbj.oneshot_config(_f2p, _f2p / "docker", "R5", _HOST_DB, "", "", "root", "x"), rbj.forms_config(_f2p, Path("/cdir"), "R1", ["x.y=1"])),
      ({"props": [], "env": {}, "errors": [], "schema": None}, _F2_GOLDEN))
_mx = _mk_os_proj(f2=True)
_mxc = rbj.forms_config(_mx, _mx / "docker", "R5", [])
check("REQ-534d: one-shot maps are not fed into the F2 runner (jvm-props·overlay-files from F2 maps only; one-shot errors use launchPlainMain vias)",
      (sorted(_mxc["jvm"]), sorted(_mxc["files"]), _mxc["errors"]), (["batch.db.url"], ["legacy-db.properties"], []))
_oe = rbj.oneshot_config(_op, _op / "docker", "R5", "", "app", "", "root", "")
check("REQ-540a: one-shot with DB effects — missing --db-url / admin password → fail closed (precheck errors, no schema props)",
      (len(_oe["errors"]), any("--db-url" in e for e in _oe["errors"]), any("관리자 비밀번호" in e for e in _oe["errors"]), _oe["schema"]), (2, True, True, None))
_hp = _mk_os_proj(os_map=False, extra_os=[dict(_OS_MAP, name="com.example.ping.PingMain#ping@0", file_stem="ping-main-ping",
                                               effects={"tables": [], "url_properties": ["partner.base-url"]}, overrides=[_OS_OVR[3]])])
_hc = rbj.oneshot_config(_hp, _hp / "docker", "R5", "", "", "", "root", "")
check("REQ-534d: HTTP-only one-shot → batch-map/runtime/overlay props only, no test schema",
      (_hc["errors"], [x.split("=", 1)[0] for x in _hc["props"]], _hc["schema"]),
      ([], ["-Dtest.batch.batch-map-dir", "-Dtest.batch.runtime-json", "-Dtest.batch.project-dir", "-Dtest.batch.overlay-dir"], None))
_uo = _mk_os_proj(os_map=False, extra_os=[dict(_OS_MAP, generation="unsupported", generation_reasons=["jdbc_url_hardcoded: x"])])
(_uo / "src/test/java/p").mkdir(parents=True)
(_uo / "src/test/java/p/ExportMainExportBatchBlackBoxTest.java").write_text("class X {}", encoding="utf-8")
_uerr = rbj.unsupported_test_errors(_uo, "", pred=lambda m: m.get("kind") == "batch_job" or rbj.one_shot(m))
check("REQ-534d: unsupported one-shot F9 test (<pascal>BatchBlackBoxTest) is blocked by run-batch-job",
      (len(_uerr), "ExportMainExportBatchBlackBoxTest" in (_uerr or [""])[0]), (1, True))
_r, _l = _main(_uo, "--test-cmd", _OKCMD, "--skip-package", "--db-url", _HOST_DB, "--db-admin-password", "rootpw7")
check("REQ-534d: main() blocks the unsupported one-shot test before infra (exit 3)", (_r.returncode, "generation: unsupported" in _r.stdout, " up " in _l), (3, True, False))
# 누수: 테스트 명령이 레지스트리에 '+스키마' 만 남기면 exit 4, '+'/'-' 짝이면 0 (가짜 docker 의 SHOW DATABASES 는 빈 결과)
_lp = _mk_os_proj()
_lreg = _lp / ".bbtg/artifacts/batch-runs/R9/schemas.txt"
_leak_cmd = "printf '+app_TR9AAAA0001\\n' >> %s; %s #" % (_lreg, _OKCMD)
_ok_cmd = "printf '+app_TR9AAAA0001\\n-app_TR9AAAA0001\\n' >> %s; %s #" % (_lreg, _OKCMD)
_r, _l = _main(_lp, "--test-cmd", _leak_cmd, "--skip-package", "--db-url", _HOST_DB, "--db-admin-password", "rootpw7")
check("REQ-595a: leaked test schema after run → exit 4",
      (_r.returncode, "스키마 누수 검출" in _r.stdout and "app_TR9AAAA0001" in _r.stdout, "SHOW DATABASES LIKE 'app\\_TR9%'" in _l, "✅ 누수 0" in _r.stdout),
      (4, True, True, False))
_envlog = Path(tempfile.mkdtemp()) / "env.log"
os.environ["FAKE_DOCKER_ENV_LOG"] = str(_envlog)
_r, _l = _main(_lp, "--test-cmd", _ok_cmd, "--skip-package", "--db-url", _HOST_DB, "--db-admin-password", "rootpw7")
os.environ.pop("FAKE_DOCKER_ENV_LOG")
check("REQ-595a: test schema dropped by the test → no schema leak (exit 0), schema props passed",
      (_r.returncode, "스키마 누수" in _r.stdout, "-Dtest.schema.registry=" in _r.stdout), (0, False, True))
_show = [l for l in _l.splitlines() if "SHOW DATABASES" in l]
check("REQ-523a(T12-a): schema leak query — admin password never on any docker argv (fake-docker argv log); MYSQL_PWD only via subprocess env",
      ("rootpw7" in _l, "rootpw7" in _r.stdout + _r.stderr, [("-e MYSQL_PWD db mysql -uroot" in l) for l in _show],
       "MYSQL_PWD=rootpw7" in (_envlog.read_text(encoding="utf-8") if _envlog.exists() else "")),
      (False, False, [True], True))
# T12 #3(a): 타임아웃 경로 — 레지스트리 스키마 DROP 호출 + '-name' 기록 (M8)
_tp = _mk_os_proj()
_treg = _tp / ".bbtg/artifacts/batch-runs/R9/schemas.txt"
_r, _l = _main(_tp, "--test-cmd", "printf '+app_TR9AAAA0002\\n' >> %s; sleep 30 #" % _treg, "--skip-package", "--test-timeout", "2",
               "--db-url", _HOST_DB, "--db-admin-password", "rootpw7")
check("REQ-595a: test timeout → registry test schemas DROPped (DROP DATABASE IF EXISTS + '-name' in registry), exit 1, no password on argv",
      (_r.returncode, "DROP DATABASE IF EXISTS `app_TR9AAAA0002`" in _l, "-app_TR9AAAA0002" in (_treg.read_text(encoding="utf-8") if _treg.exists() else ""),
       "rootpw7" in _l), (1, True, True, False))
# T12 #3(b): SHOW DATABASES 실패 → '누수 0' 이라고 말하지 않고 exit 4 (M11)
os.environ["FAKE_EXEC_EXIT"] = "1"
_r, _l = _main(_lp, "--test-cmd", _ok_cmd, "--skip-package", "--db-url", _HOST_DB, "--db-admin-password", "rootpw7")
os.environ.pop("FAKE_EXEC_EXIT")
check("REQ-595a: schema leak query fails (SHOW DATABASES rc≠0) → exit 4, '누수 검사 실패', never '누수 0'",
      (_r.returncode, "스키마 누수 검사 실패" in _r.stdout, "✅ 누수 0" in _r.stdout), (4, True, False))
# T12 #5: 1회 실행형 map 이 있으면 --launch 는 거부 (원래 설정으로 뜨지 않게)
_r, _l = _main(_mk_os_proj(), "--launch", "--", "com.example.os.ExportMain")
check("REQ-534d: --launch with one-shot maps → exit 3 refusal, no docker run",
      (_r.returncode, "--launch 로 실행하지 않습니다" in _r.stdout, " run " in _l), (3, True, False))

# --probe-forms: 1회 실행형은 bbtg.tid 없이 [main] 으로 1회, 쓰기 행 수 또는 /t/<tid>/ 요청으로 판정 (spec §8.4)


class _OsOps(_FakeOps):
    """1회 실행형 프로브용 — 프로브 스키마 쓰기 행 수(writes) 를 돌려준다."""

    def __init__(self, writes=0, **kw):
        super().__init__(**kw)
        self.writes = writes

    def mysql(self, sql, db="", input_text=None, user=None, password=None):
        if sql.startswith("SELECT (SELECT COUNT(*) FROM"):
            self.calls.append(("mysql", sql, db, bool(input_text), user))
            return 0, "%d\n" % self.writes
        return super().mysql(sql, db, input_text, user, password)


_opp = Path(tempfile.mkdtemp())
(_opp / "docker/init-db").mkdir(parents=True)
(_opp / "src/main/resources").mkdir(parents=True)
(_opp / "src/main/resources/app.properties").write_text("db.url=jdbc:mysql://localhost:3306/app\n", encoding="utf-8")
_ORT = {"runtime": "plain", "strategy": "copy_dependencies", "db_type": "mysql", "container_db": {"url": "jdbc:mysql://db:3306/app"}}
_oo = _OsOps(writes=1, params=0, tid_requests=0, run_exit=3)
_ores = pf.run_probe(_oo, _opp, [_OS_MAP], dict(_ORT), "R1", rebuild=lambda: dict(_ORT), nonce="f01")
_oruns = [c for c in _oo.calls if c[0] == "compose" and c[1] == "run"]
_oent = _ores["entries"].get(_OS_MAP["name"]) or {}
check("REQ-534d: probe one_shot without bbtg.tid arg; verified by schema writes",
      (list(_oruns[0][-2:]) if _oruns else None, any("bbtg.tid" in str(x) for x in (_oruns[0] if _oruns else ())),
       [c[1] for c in _oo.calls if c[0] == "mysql" and "COUNT(*)" in c[1]], any("BATCH_JOB_EXECUTION_PARAMS" in str(c) for c in _oo.calls),
       (_oent.get("verified"), _oent.get("writes"), _oent.get("reason"))),
      (["batch", "com.example.os.ExportMain"], False, ["SELECT (SELECT COUNT(*) FROM `bbtg_probe_r1_f01`.`export_result`)"], False, (True, 1, None)))
_oo2 = _OsOps(writes=0, tid_requests=2, run_exit=3)
_ores2 = pf.run_probe(_oo2, _opp, [_OS_MAP], dict(_ORT), "R1", rebuild=lambda: dict(_ORT), nonce="f02")
_oent2 = _ores2["entries"].get(_OS_MAP["name"]) or {}
_http_map = dict(_OS_MAP, effects={"tables": [{"name": "export_input", "access": "read"}], "url_properties": ["partner.base-url"]})
_oo3 = _OsOps(writes=0, tid_requests=1)
_oent3 = pf.run_probe(_oo3, _opp, [_http_map], dict(_ORT), "R1", rebuild=lambda: dict(_ORT), nonce="f03")["entries"].get(_OS_MAP["name"]) or {}
check("REQ-534d: probe one_shot HTTP-only verified by /t/<tid>/ requests",
      ((_oent2.get("verified"), _oent2.get("external_checked"), _oent2.get("tid_requests")),
       (_oent3.get("verified"), any("COUNT(*)" in str(c) for c in _oo3.calls if c[0] == "mysql"), [c[1] for c in _oo3.calls if c[0] == "wm-count"])),
      ((True, True, 2), (True, False, ["/t/PROBE-f03-1/"])))
_oo4 = _OsOps(writes=0, tid_requests=0, run_exit=1)
_ores4 = pf.run_probe(_oo4, _opp, [_OS_MAP], dict(_ORT), "R1", rebuild=lambda: dict(_ORT), nonce="f04")
_oent4 = _ores4["entries"].get(_OS_MAP["name"]) or {}
check("REQ-534d: probe 0 writes and 0 requests → override_unverified: one_shot overrides did not take effect",
      (_oent4.get("verified"), _oent4.get("reason"), pf.exit_code_for(_ores4["entries"], _ores4["leaks"])),
      (False, "override_unverified: one_shot overrides did not take effect", 1))
check("REQ-534d: probe one_shot judge — class loading error → not verified even with writes/requests; no write effects and no base URL → not verified",
      (pf.judge_one_shot(3, True, 2, True, "java.lang.NoClassDefFoundError: a/B")["verified"], pf.judge_one_shot(0, False, 0, False, "")["verified"]), (False, False))
_bad_tab = dict(_OS_MAP, effects={"tables": [{"name": "x`; DROP DATABASE y; --", "access": "insert"}]})
try:
    pf.run_probe(_OsOps(writes=1), _opp, [_bad_tab], dict(_ORT), "R1", rebuild=lambda: dict(_ORT), nonce="f05")
    _bt = "no abort"
except pf.ProbeAbort as _exc:
    _bt = "abort" if "식별자" in str(_exc) else str(_exc)
check("REQ-534d: probe one_shot rejects non-identifier effects table names before SQL (ProbeAbort)", _bt, "abort")

# ─── 4c T12-d·T12-e (재리뷰 1): 옛 지원 클래스 사전 검사 + 앱 DB 비밀번호 env 전달 ───
import shlex as _shlex
from common_lib import run_resources as _rr
_OLD_TS = (COMMON_TEMPLATES / "TestSchema.java").read_text(encoding="utf-8").replace('System.getenv("BBTG_DB_ADMIN_PASSWORD")', "null") \
    .replace('System.getenv("BBTG_DB_PASSWORD")', "null")
_sp12 = Path(tempfile.mkdtemp())
(_sp12 / "src/test/java/p").mkdir(parents=True)
(_sp12 / "src/test/java/p/TestSchema.java").write_text(_OLD_TS, encoding="utf-8")
(_sp12 / "src/test/java/p/Db.java").write_text('class Db { String p = System.getProperty("test.db.password"); }', encoding="utf-8")
(_sp12 / "src/test/java/p/BatchMeta.java").write_text((TEMPLATES / "BatchMeta.java").read_text(encoding="utf-8"), encoding="utf-8")
(_sp12 / "src/test/java/q").mkdir(parents=True)
(_sp12 / "src/test/java/q/Db.java").write_text("class Db { /* 프로젝트 고유 — DB 프로퍼티를 읽지 않음 */ }", encoding="utf-8")
_st12 = _rr.stale_support_classes(_sp12)
check("REQ-523a(T12-d): stale_support_classes — env 폴백 없는 TestSchema·Db 사본만 (현재 템플릿·프로퍼티를 읽지 않는 고유 클래스는 통과)",
      ([x.split(" (")[0] for x in _st12], [x.split(": no ")[-1].rstrip(")") for x in _st12]),
      (["Db.java predates 4c env-only secrets — regenerate tests or re-copy support classes",
        "TestSchema.java predates 4c env-only secrets — regenerate tests or re-copy support classes"], ["BBTG_DB_PASSWORD", "BBTG_DB_ADMIN_PASSWORD, BBTG_DB_PASSWORD"]))
# ─── 4d Task 8 (R-7): 지원 클래스 버전 표식 "// bbtg-support-version: 4d" (2행) — 표식 없는 사본은 stale ───
_SV_LINE = "// bbtg-support-version: 4d"
_sv = Path(tempfile.mkdtemp())
for _sub in ("p", "q", "r"):
    (_sv / "src/test/java" / _sub).mkdir(parents=True)
for _d, _n in ((COMMON_TEMPLATES, "TestSchema"), (TEMPLATES, "Db"), (TEMPLATES, "BatchMeta"), (COMMON_TEMPLATES, "J8")):   # 4c 형식 사본(표식만 없음)
    _src = (_d / (_n + ".java")).read_text(encoding="utf-8") if (_d / (_n + ".java")).exists() else "package ${PACKAGE};\n/** bbtg J8 (4c 이전에는 없음) */ final class J8 {}\n"
    _txt = "\n".join(l for l in _src.split("\n") if l.strip() != _SV_LINE).replace("package ${PACKAGE};", "package p;", 1)
    (_sv / "src/test/java/p" / (_n + ".java")).write_text(_txt, encoding="utf-8")
for _d, _n in ((TEMPLATES, "BatchLauncher"), (COMMON_TEMPLATES, "SchemaDb"), (COMMON_TEMPLATES, "J8Http"), (COMMON_TEMPLATES, "TestSchema")):   # 현재 템플릿 사본
    if (_d / (_n + ".java")).exists():
        (_sv / "src/test/java/q" / (_n + ".java")).write_text((_d / (_n + ".java")).read_text(encoding="utf-8").replace("package ${PACKAGE};", "package q;", 1), encoding="utf-8")
(_sv / "src/test/java/r/Db.java").write_text("package r;\nclass Db { /* 프로젝트 고유 Db (B0.5 재사용) — 표식 없음 */ }\n", encoding="utf-8")
_stv = _rr.stale_support_classes(_sv)
_V4D = "%s predates 4d Java 8 support classes — regenerate tests or re-copy support classes (%s: no bbtg-support-version: 4d)"
check("REQ-601b: stale_support_classes flags copies without \"bbtg-support-version: 4d\" (TestSchema/Db/BatchMeta/J8) and passes current templates",
      (_stv, getattr(_rr, "SUPPORT_VERSION", None), getattr(_rr, "SUPPORT_VERSION_LINE", None), getattr(_rr, "SUPPORT_MARKER_SCAN_LINES", None),
       len(getattr(_rr, "SUPPORT_CLASS_NAMES", ()))),
      ([_V4D % (n, "src/test/java/p/%s" % n) for n in ("BatchMeta.java", "Db.java", "J8.java", "TestSchema.java")], "4d", _SV_LINE, 5, 28))
# SKILL.md "첫 줄 package ${PACKAGE}; 만 치환" 절차 흉내 — 치환 뒤에도 2행 표식이 남아 stale 이 아니다 (R-7)
_cs4 = Path(tempfile.mkdtemp())
(_cs4 / "src/test/java/com/x").mkdir(parents=True)
_line2 = {}
for _d, _n in [(TEMPLATES, n) for n in ("BatchLauncher", "BatchMeta", "Db")] + [(COMMON_TEMPLATES, n) for n in ("TestSchema", "SchemaDb", "J8", "J8Http")]:
    _ls = (_d / (_n + ".java")).read_text(encoding="utf-8").split("\n") if (_d / (_n + ".java")).exists() else ["", ""]
    _ls[0] = "package com.x;" if _ls[0] == "package ${PACKAGE};" else _ls[0] + " <line 1 is not package ${PACKAGE};>"
    (_cs4 / "src/test/java/com/x" / (_n + ".java")).write_text("\n".join(_ls), encoding="utf-8")
    _line2[_n] = _ls[1] if _ls[0] == "package com.x;" else "<line 1 not substituted>"
check("REQ-601b: copy-and-substitute keeps marker — batch family: replace line 1 \"package ${PACKAGE};\" → \"package com.x;\" for every template of this family "
      "+ J8/J8Http, then line 2 == SUPPORT_VERSION_LINE and stale_support_classes(copy_dir) == []",
      (sorted(n for n, l in _line2.items() if l != getattr(_rr, "SUPPORT_VERSION_LINE", _SV_LINE)), _rr.stale_support_classes(_cs4)), ([], []))
_sp13 = _mk_proj()
(_sp13 / "src/test/java/p").mkdir(parents=True)
(_sp13 / "src/test/java/p/TestSchema.java").write_text(_OLD_TS, encoding="utf-8")
_r, _l = _main(_sp13, "--test-cmd", _OKCMD, "--skip-package")
check("REQ-523a(T12-d): main() — 옛 TestSchema 사본이 있으면 인프라 기동 전 exit 3 + 재생성 안내",
      (_r.returncode, "TestSchema.java predates 4c env-only secrets — regenerate tests or re-copy support classes" in _r.stdout, " up " in _l), (3, True, False))
_ap = _mk_proj()
_ajson = _ap / "seen.json"
_acmd = "%s -c %s" % (_shlex.quote(sys.executable), _shlex.quote(
    "import json,os,sys; json.dump({'argv': sys.argv[1:], 'pw': os.environ.get('BBTG_DB_PASSWORD')}, open(%r, 'w')); "
    "print('Tests run: 1, Failures: 0, Errors: 0, Skipped: 0')" % str(_ajson)))
_r, _l = _main(_ap, "--test-cmd", _acmd, "--skip-package", "--db-url", "jdbc:mysql://localhost:13307/plaindb", "--db-user", "plain_user",
               "--db-password", "appPW77x")
_aseen = json.loads(_ajson.read_text(encoding="utf-8")) if _ajson.exists() else {"argv": ["<not run>"], "pw": None}
check("REQ-523a(T12-e): 앱 DB 비밀번호(--db-password)는 테스트 JVM argv(-Dtest.db.password)에 없고 env BBTG_DB_PASSWORD 로만",
      ([a for a in _aseen["argv"] if "appPW77x" in a or a.startswith("-Dtest.db.password")], _aseen["pw"], "-Dtest.db.user=plain_user" in _aseen["argv"]),
      ([], "appPW77x", True))

# ─── 4d Task 15: overlay 리소스 루트 — runtime.json modules[*].resource_roots (REQ-589c, M-I3·R-18) ───
from common_lib import source_layout as _sl15  # noqa: E402
_p15 = Path(tempfile.mkdtemp(prefix="rbj-t15-"))
(_p15 / "batch-app/src/res").mkdir(parents=True)
(_p15 / "batch-app/src/res/batch.properties").write_text("# b\nbatch.db.url=jdbc:mysql://localhost/x\nkeep=1\n", encoding="utf-8")
_m15 = _sl15.single_module("maven", _p15, "batch-app").modules[0]
_rt15 = {"runtime": "spring", "module": "batch-app", "modules": [_sl15.single_module("maven", _p15, "root").modules[0].to_json(),
                                                                 dict(_m15.to_json(), path="batch-app", source_roots=["src/java"], resource_roots=["src/res"])]}
_ov15 = [{"key": "batch.db.url", "source": {"kind": "property_source", "file": "batch.properties"}, "via": "overlay_file", "role": "db_url"}]
_vals15 = {"db_url": "jdbc:mysql://db:3306/t_T1"}


def _e15(call):
    try:
        return call()
    except Exception as exc:  # noqa: BLE001
        return "%s: %s" % (type(exc).__name__, str(exc)[:160])


_roots15 = _e15(lambda: _sl15.runtime_resource_roots(_rt15, _p15))
_before15 = (_e15(lambda: rbj.overlay_files_for([{"overrides": _ov15}], _vals15, _p15)), _e15(lambda: pf._overlay_files({"overrides": _ov15}, _vals15, _p15)),
             _e15(lambda: pf._fallback_files_present(_ov15, _p15)))
(_p15 / ".bbtg/artifacts/test-env").mkdir(parents=True)
(_p15 / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(_rt15), encoding="utf-8")
_want15 = {"batch.properties": "# b\nbatch.db.url=jdbc\\:mysql\\://db\\:3306/t_T1\nkeep=1\n"}   # overlay_content 는 값의 ':' 를 이스케이프한다
check("REQ-589c: overlay_files_for / probe _overlay_files / _fallback_files_present use resource roots from runtime.json modules (src/res) and default to src/main/resources without them",
      (_roots15, _e15(lambda: rbj.overlay_files_for([{"overrides": _ov15}], _vals15, _p15, resource_roots=_roots15)),
       _e15(lambda: pf._overlay_files({"overrides": _ov15}, _vals15, _p15)), _e15(lambda: pf._fallback_files_present(_ov15, _p15)),
       _before15[0].startswith("ValueError: override_unverified: original batch.properties not found under src/main/resources") if isinstance(_before15[0], str) else _before15[0],
       _before15[2]),
      (("batch-app/src/res",), _want15, _want15, True, True, False))
_d15 = Path(tempfile.mkdtemp(prefix="rbj-t15d-"))
(_d15 / "src/main/resources").mkdir(parents=True)
(_d15 / "src/main/resources/batch.properties").write_text("# b\nbatch.db.url=jdbc:mysql://localhost/x\nkeep=1\n", encoding="utf-8")
check("REQ-589c: overlay_files_for / probe _overlay_files / _fallback_files_present default to src/main/resources without runtime.json modules (green before and after)",
      (rbj.overlay_files_for([{"overrides": _ov15}], _vals15, _d15), pf._overlay_files({"overrides": _ov15}, _vals15, _d15), pf._fallback_files_present(_ov15, _d15)),
      (_want15, _want15, True))


# 4d Task 16 carry (Task 14): copy-dependencies 폴백 재빌드의 Dockerfile COPY 원본 — runtime.json app_artifact 가 artifact_file(실제 jar 이름)보다 우선한다.
# 분류자 jar(x-1.0-all.jar = shade 산출물, x-1.0.jar = 원본) 에서 폴백(copy_dependencies)은 원본 jar + lib 이 맞다(shade jar + lib 은 클래스 중복) —
# render_dockerfile 의 R-22 단일 규칙(app_artifact 우선)을 그대로 쓴다. main_from_cli 는 artifact_file 로 jar 의 파일 이름만 넘긴다(target/target/… 방지).
class _NBA16(_NBA):
    def classpath_strategy(self, project, jar, **kw):
        from common_lib.runtime_adapters.base import Classpath
        rel = "target/" + Path(jar).name
        return Classpath("copy_dependencies", rel, "target/bbtg-lib", "/app/app.jar:/app/lib/*", {"forced": kw.get("force"), "runtime_fallback": True})


_orig_by_id16 = pf.registry.by_id
pf.registry.by_id = lambda _id: _NBA16
try:
    _rb16 = _rebuild_proj()
    _rt16 = json.loads((_rb16 / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    _rt16.update({"jar": "target/x-1.0-all.jar", "app_artifact": "target/x-1.0.jar"})
    (_rb16 / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(_rt16), encoding="utf-8")
    pf._default_rebuild(_rb16, _FakeOps(), "x-1.0-all.jar", _rb16 / "docker", _rb16 / "docker/docker-compose.yml")()
    _rb16b = _rebuild_proj()
    _rt16b = json.loads((_rb16b / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    _rt16b.pop("jar")
    (_rb16b / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(_rt16b), encoding="utf-8")
    pf._default_rebuild(_rb16b, _FakeOps(), "x.jar", _rb16b / "docker", _rb16b / "docker/docker-compose.yml")()
    _pf_src16 = (_SKILL / "probe_forms.py").read_text(encoding="utf-8")
    check("Carry T14: probe_forms copy-dependencies rebuild — app_artifact wins over the classifier jar name (x-1.0-all.jar); artifact_file is a bare jar name",
          ((_rb16 / "docker/Dockerfile").read_text(encoding="utf-8"), (_rb16b / "docker/Dockerfile").read_text(encoding="utf-8").splitlines()[1],
           "_default_rebuild(project_dir, ops, Path(runtime.get(\"jar\") or \"\").name" in _pf_src16),
          ("FROM eclipse-temurin:17-jre\nCOPY target/x-1.0.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n", "COPY target/x.jar /app/app.jar", True))
finally:
    pf.registry.by_id = _orig_by_id16

# 4d Task 18: 멀티 모듈 — nonboot_maps 는 runtime.json module 의 엔트리만, probe_stale 은 모듈 jar(runtime.json jar, 모듈 접두) 기준 (REQ-604b)
_mm18 = Path(tempfile.mkdtemp(prefix="rbj18-")).resolve()
(_mm18 / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_mm18 / ".bbtg/artifacts/test-env").mkdir(parents=True)
for _n18, _mod18 in (("settleJob", "batch-app"), ("otherJob", "other-app"), ("legacyJob", None)):
    _m18 = {"kind": "batch_job", "name": _n18, "form": "F2", "runtime": "spring", "generation": "supported"}
    if _mod18:
        _m18["module"] = _mod18
    (_mm18 / ".bbtg/artifacts/batch-map" / (_n18 + ".json")).write_text(json.dumps(_m18), encoding="utf-8")
_rtj18 = _mm18 / ".bbtg/artifacts/test-env/runtime.json"


def _names18():
    return sorted(m["name"] for m in rbj.nonboot_maps(_mm18, lambda m: True))


_rtj18.write_text(json.dumps({"runtime": "spring", "module": "batch-app"}), encoding="utf-8")
_scoped18 = _names18()
_rtj18.write_text(json.dumps({"runtime": "spring", "module": "."}), encoding="utf-8")
_dot18 = _names18()
_rtj18.write_text(json.dumps({"runtime": "spring"}), encoding="utf-8")
_none18 = _names18()
check("REQ-604b: nonboot_maps keeps only entries of runtime.json module (maps without module kept; no runtime module → no filter)",
      (_scoped18, _dot18, _none18), (["legacyJob", "settleJob"], ["legacyJob"], ["legacyJob", "otherJob", "settleJob"]))
(_mm18 / "batch-app/target").mkdir(parents=True)
(_mm18 / "target").mkdir()
for _jp18, _body18 in (("batch-app/target/batch-app-1.0.jar", "A"), ("target/batch-app-1.0.jar", "ROOT")):
    with _zf.ZipFile(_mm18 / _jp18, "w") as _z18:
        _z18.writestr("x.txt", _body18)
_rtj18.write_text(json.dumps({"runtime": "spring", "module": "batch-app", "jar": "batch-app/target/batch-app-1.0.jar", "strategy": "copy_dependencies"}),
                  encoding="utf-8")
(_mm18 / rbj.PROBE_JSON).write_text(json.dumps({"jar_sha256": _jcd(_mm18 / "batch-app/target/batch-app-1.0.jar"), "entries": {}}), encoding="utf-8")
_fresh18 = rbj.probe_stale(_mm18)
with _zf.ZipFile(_mm18 / "batch-app/target/batch-app-1.0.jar", "w") as _z18:
    _z18.writestr("x.txt", "A2")
_stale18 = rbj.probe_stale(_mm18)
check("REQ-604b: probe_stale digests the module jar (runtime.json jar batch-app/target/…, root target ignored) — fresh '' then stale after rebuild",
      (_fresh18, "sha256" in _stale18, rbj.artifact_sha256(_mm18) == _jcd(_mm18 / "batch-app/target/batch-app-1.0.jar")), ("", True, True))
# 4d Task 23 (E2E-V4 재현): forms-probe.json 은 프로젝트에 하나 — batch-app 을 프로브한 뒤 --module cron-app 으로 바꾸면 그 해시는 cron-app jar 와 다르다.
# 프로브 결과를 요구하는 batch-map(probe.required)이 이 실행 범위에 없으면 프로브 해시를 보지 않는다(cron-app F9 상주형은 프로브 대상이 아니다)
(_mm18 / ".bbtg/artifacts/batch-map" / "settleJob.json").write_text(json.dumps({"kind": "batch_job", "name": "settleJob", "form": "F2", "runtime": "spring",
    "generation": "supported", "module": "batch-app", "probe": {"required": True, "verified": True}}), encoding="utf-8")
(_mm18 / ".bbtg/artifacts/batch-map" / "cronA.json").write_text(json.dumps({"kind": "cron_main", "name": "c.M#execute@0", "form": "F9", "runtime": "plain",
    "lifecycle": "resident", "generation": "supported", "module": "cron-app"}), encoding="utf-8")
(_mm18 / "cron-app/target").mkdir(parents=True)
with _zf.ZipFile(_mm18 / "cron-app/target/cron-app-1.0.jar", "w") as _z23:
    _z23.writestr("y.txt", "C")
_rtj18.write_text(json.dumps({"runtime": "plain", "module": "cron-app", "jar": "cron-app/target/cron-app-1.0.jar", "strategy": "copy_dependencies"}), encoding="utf-8")
_pc23 = rbj.forms_precheck(_mm18, _mm18 / "docker/docker-compose.yml", "maven", docker_cmd=("false",), service="scheduled", profile="scheduled",
                           map_filter=lambda m: m.get("lifecycle") == "resident")
_rtj18.write_text(json.dumps({"runtime": "spring", "module": "batch-app", "jar": "batch-app/target/batch-app-1.0.jar", "strategy": "copy_dependencies"}), encoding="utf-8")
_pb23 = rbj.forms_precheck(_mm18, _mm18 / "docker/docker-compose.yml", "maven", docker_cmd=("false",))
check("REQ-604b: forms_precheck checks forms-probe.json staleness only when a probe.required map is in scope (cron-app after batch-app probe → no sha256 error; batch-app with rebuilt jar → still refused)",
      (any("sha256" in e for e in _pc23), any("sha256" in e for e in _pb23)), (False, True))
shutil.rmtree(_mm18, ignore_errors=True)

# 4d Task 16: 실행기 빌드 어댑터 이행 (REQ-599a·c·d, 604b, 589c, 600a — 공통 정의 common_lib/selftest_parts/executors.py)
from common_lib.selftest_parts import executors as _sp_exec  # noqa: E402
try:
    _sp_exec.run(check, _skips, "run-batch-job")
    _sp_exec.run_repackage_digest(check, "run-batch-job")
    _sp_exec.run_repackage_renamed(check, "run-batch-job")
    _sp_exec.run_final_fixes(check, "run-batch-job")   # 4d 최종 리뷰 수정 (final-fix I-4·I-5)
except Exception:  # noqa: BLE001 — 미구현·회귀를 실패 한 줄로 남긴다 (traceback 꼬리)
    import traceback as _tb16
    check("Task 16 executor selftest part runs without exception (run-batch-job)", _tb16.format_exc()[-1200:], None)

# 4d Task 22: 테스트 탐색 --layout (REQ-589c) — 공통 정의 common_lib/selftest_parts/layout_tools.py
from common_lib.selftest_parts import layout_tools as _lt22  # noqa: E402
try:
    _lt22.run_run_batch_job(check, rbj)
except Exception:  # noqa: BLE001
    import traceback as _tb22
    check("Task 22 layout selftest part runs without exception (run-batch-job)", _tb22.format_exc()[-1200:], None)

# 4d Task 23: 지원 클래스 stale 검사도 모듈 test_source_root 를 본다 (Ant/Eclipse bbtg-test/java, 멀티 모듈 <module>/src/test/java)
_src23 = (_SKILL / "cli.py").read_text(encoding="utf-8")
check("REQ-598a: run-batch-job stale_support_classes gets the module test root (bbtg-test/java for Eclipse/Ant)",
      "stale_support_classes(project_dir, ctx.module.root(project_dir) / ctx.module.test_source_root)" in _src23, True)

# 4d Task 23 (E2E-V4 재현): 하위 모듈 테스트 JVM 의 작업 디렉터리는 모듈(mvn -pl M·gradle :M:test) — launch-argv 의 compose 경로가 상대면
# BatchLauncher/ScheduledLauncher 의 `docker compose -f docker/docker-compose.yml` 이 <module>/docker 를 찾아 즉시 실패(exit 1, 0.1초)했다
from common_lib import executor_build as _eb23  # noqa: E402
import types as _ty23  # noqa: E402
_ctx23 = lambda path: _ty23.SimpleNamespace(root=Path("/p/root"), module=_ty23.SimpleNamespace(path=path))
check("REQ-604b: compose path for test launch-argv — module \".\" keeps the given relative path (4c byte-equal), submodule → absolute <root>/<compose>",
      (_eb23.compose_for_tests(_ctx23("."), "docker/docker-compose.yml"), _eb23.compose_for_tests(_ctx23("batch-app"), "docker/docker-compose.yml"),
       _eb23.compose_for_tests(_ctx23("batch-app"), "/abs/c.yml")),
      ("docker/docker-compose.yml", "/p/root/docker/docker-compose.yml", "/abs/c.yml"))
_srcs23 = [(_SKILL / "cli.py").read_text(encoding="utf-8"), (_SKILL.parent / "run-scheduled-job" / "cli.py").read_text(encoding="utf-8")]
check("REQ-604b: run-batch-job and run-scheduled-job pass compose_for_tests(ctx, a.docker_compose) to build_batch_sys_props",
      ["build_batch_sys_props(run_id, executor_build.compose_for_tests(ctx, a.docker_compose)," in s for s in _srcs23], [True, True])

# 4d Task 23 (E2E-V6 재현): Eclipse classes_dir — runtime.json jar 가 디렉터리(.bbtg/build/classes)라 프로브 다이제스트가 None 이었고
# --probe-forms 가 'jar(.bbtg/build/classes) 없음' 으로 막혔다. 디렉터리는 (상대 경로, CRC32, 크기) 정렬 목록의 sha256 (jar 와 같은 행 형식)
from common_lib.coverage_tools import jar_content_digest as _jcd23  # noqa: E402
_cd23 = Path(tempfile.mkdtemp(prefix="rbj23-cls-")) / "classes"
(_cd23 / "a").mkdir(parents=True)
(_cd23 / "a" / "A.class").write_bytes(b"A1")
(_cd23 / "jobs.xml").write_text("<x/>", encoding="utf-8")
_d1 = _jcd23(_cd23)
os.utime(_cd23 / "a" / "A.class", (1, 1))
_d2 = _jcd23(_cd23)
(_cd23 / "a" / "A.class").write_bytes(b"A2")
_d3 = _jcd23(_cd23)
_rt23 = _cd23.parent / ".bbtg/artifacts/test-env"
_rt23.mkdir(parents=True)
(_rt23 / "runtime.json").write_text(json.dumps({"runtime": "spring", "jar": "classes", "strategy": "classes_dir"}), encoding="utf-8")
check("REQ-598a: jar_content_digest(directory) — content digest (timestamps ignored, changes on class change); artifact_sha256 works for classes_dir runtime.json",
      (bool(_d1) and len(_d1) == 64, _d1 == _d2, _d1 != _d3, rbj.artifact_sha256(_cd23.parent) == _d3), (True, True, True, True))
shutil.rmtree(_cd23.parent, ignore_errors=True)

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed: print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
for name, reason in _skips: print("  ⏭  SKIP %s — %s" % (name, reason))
print("run-batch-job selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
sys.exit(0 if ok == total else 1)
