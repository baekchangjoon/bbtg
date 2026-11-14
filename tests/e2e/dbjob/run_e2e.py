#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""DB 저장 잡(JobRunr/db-scheduler) 블랙박스 지원 E2E 수용 테스트 (요구사항명세 §E2E 색인, spec §10.3 E2E-D1~D17).

Docker + JDK17 + Maven 이 있는 로컬에서 실행한다. 이 스크립트가 compose 인프라(db wiremock)를 직접 올리고
모든 종료 경로에서 `down -v --remove-orphans` 로 내린다. 실행기(run-dbjob-tests)는 인프라를 소유하지 않으므로
항상 --keep-infra 로 호출한다.
각 단언은 `REQ-ID: 케이스 설명 ... PASS|FAIL` 형식으로 출력한다 (REQ-ID 는 하위 기준 단위, 예: REQ-369a).
외부 루프 테스트이므로 구현 전에는 FAIL(red)이 정상이다 — 단언을 약화하지 않는다.

모드:  --all (D1~D16)  /  --regression (D17)  /  --case <id> (반복)  /  --self-check (REQ-396, Docker 불필요)
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Collection

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
import expected_counts as COUNTS  # noqa: E402  — 수치 단일 출처 (4b Task 21)
import expected_red as RED  # noqa: E402  — 기대 red 매니페스트 (4d R-19)
LABEL_D17_RUN_TESTS = "run_tests " + COUNTS.HARNESS_RATIO
# 4d R-19: 이 하네스가 남기는 라벨 중 tests/expected_red.py 가 키로 쓸 수 있는 것 (렌더된 "<case>: <msg>" 그대로 — variants --self-check 가 정확히 대조)
RED_LABELS = {"E2E-D17: " + LABEL_D17_RUN_TESTS}
SKILLS = REPO / "skills"
FIXTURE = REPO / "tests" / "springboot-dbjob"
STATIC_FIXTURE = REPO / "tests" / "validate-fixtures" / "dbjob-static"
VALID_FIXTURE = REPO / "tests" / "validate-fixtures" / "dbjob-valid"
EXAMPLES = REPO / "examples" / "dbjob"
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
COMPOSE_PROJECT = "bbtg-e2e-d-" + RUN_ID
COMPOSE_FILE = "docker/docker-compose.yml"
DB_URL = "jdbc:mysql://localhost:13307/dbjobdb?connectionTimeZone=UTC"
DB_BASE = "dbjobdb"
ADMIN_USER, ADMIN_PASS = "root", "root_pass"
APP_USER, APP_PASS = "dbjob_user", "dbjob_pass"
WIREMOCK = "http://localhost:9091"
BASE_PACKAGE = "com.example.dbjob"
READY_GATE_MSG = "준비 게이트 시한 초과"                    # run-dbjob-tests 가 --ready-timeout 초과 시 출력할 정본 문구 (REQ-347)
GUARD_MSG = "동거 하드코딩 스케줄"                           # 런타임 가드 AssertionError 문구 (REQ-337a, D9②)
BB = "src/test/java/com/example/dbjob/blackbox/"
INFRA_SERVICES = ["db", "wiremock"]
JAVA_HOME_CANDIDATE = "/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home"
BUDGET = 1500                                              # --all(D1~D16) 상한(초) — REQ-386a
REVISION_CAP = 2400                                        # 첫 측정 뒤 1회만 올릴 수 있는 상한 — REQ-386b / 시각 회피 지평
W = 640                                                    # 시각 회피 대기 한도(초)
CASE_BUDGET = {"d1": 40, "d2a": 90, "d2b": 200, "d3": 220, "d4": 160, "d5": 140, "d6": 120, "d7": 110, "d8": 110,
               "d9a": 20, "d9b": 30, "d10": 80, "d11": 10, "d12": 50, "d13": 50, "d14": 30, "d16": 10}   # spec §10.3 (D9 50 = ①+②)
RESULTS = []
SESSION_RUN_IDS = {RUN_ID}                                 # 이 세션이 쓴 RUN_ID 집합 (누수 점검 범위, REQ-385)
SESSION_PROJECTS = set()                                   # 이 세션이 만든 compose 프로젝트 (접두 일치로 프로브 하위 프로젝트도 본다)
CASE_TIMES = {}
EXEC_BY_CASE = {}
TEST_TALLY = {}                                            # 클래스 → [(메서드, 결과)] (D2b 합계 판정)
INFRA = {"up": False}
DOCKER_USED = {"on": False}

# (lib, 진입점 이름, 커버리지 대상 클래스) — generation == "supported" 8개. jobrunr:heartbeat 는 target_reexec 로 제외 (#7)
ENTRIES = (
    ("jobrunr", "settle-daily", "SettlementJobs,SettlementService"),
    ("jobrunr", "weekly-report", "ReportJobs,ReportService,PartnerClient"),
    ("jobrunr", "chain-kickoff", "ChainJobs,ChainService"),
    ("dbscheduler", "purge-expired", "PurgeTaskConfig"),
    ("dbscheduler", "partner-sync", "PartnerSyncTaskConfig,PartnerClient"),
    ("dbscheduler", "notify-user", "NotifyTaskConfig,NotifyService"),
    ("dbscheduler", "send-mail", "SendMailTaskConfig,MailService"),
    ("dbscheduler", "rebuild-cache", "RebuildCacheTaskConfig"),
)
HEARTBEAT = ("jobrunr", "heartbeat")
SUFFIX = "DbJobBlackBoxTest"


def pascal(text):
    return "".join(p.capitalize() for p in text.split("-"))


def stem(lib, name):
    return "%s-%s" % (lib, name)


def test_class(lib, name):
    return pascal(lib) + pascal(name) + SUFFIX


SETTLE, WEEKLY, CHAIN, PURGE, PSYNC, NOTIFY, MAIL, REBUILD = [test_class(l, n) for l, n, _ in ENTRIES]
# REQ-377c: 같은 D8 에서 도는 isolated rebuild-cache 집계 테스트는 별도 클래스 + 메서드 aggregate_rebuildCache 로 못박는다
# (batch-map 은 진입점당 isolation 이 하나라 serialized 판정 클래스와 isolated 판정 클래스가 따로 실행돼야 한다)
REBUILD_ISOLATED = "DbschedulerRebuildCacheIsolated" + SUFFIX
REBUILD_ISOLATED_TEST = "aggregate_rebuildCache"
# REQ-375b: send-mail 의 json 프로필 판정(shared_correlated INSERT) 테스트는 별도 클래스 — 기본 판정은 주입 경로(MAIL)다.
# D1 은 이 클래스를 `--spring-profile json` 판정으로 검사하고, D6 은 이 클래스의 json 계획 케이스가 실제로 돌아 green 이어야 통과한다
MAIL_JSON = "DbschedulerSendMailJson" + SUFFIX
MAIL_JSON_TESTS = ("success_dbschedulerSendMail", "externalDependencyError_dbschedulerSendMail_partner",
                   "dataVariant_dbschedulerSendMail_nullField", "dataVariant_dbschedulerSendMail_maxLength")
JSON_PROFILE_SUFFIX = "Json"
SUPPORT_CLASSES = ("DbJobEnv", "DbJobAdapter", "JobRunr9Adapter", "DbScheduler16Adapter", "JavaSerial", "BatchLauncher", "Db",
                   "SchemaDb", "TestSchema", "MiniJson", "WireMockStubs", "CronEval", "InvokeLauncher",
                   "J8", "J8Http")                    # 4d Task 10: Java 8 지원 클래스가 J8·J8Http 헬퍼를 쓴다 (E2E-D1 컴파일 목록)
DIAGNOSTICS = ("HeartbeatFirstRunDiagnosticTest", "GuardDiagnosticTest", "LeakSchemaDiagnosticTest", "SigintMarkerDiagnosticTest")
RUNNER_MISSING = "skills/run-dbjob-tests/cli.py 없음 (실행기는 이후 task 에서 구현 — red 가 정상)"


def log(req_ids, case, msg, status):
    status = RED.xfail_status("%s: %s" % (case, msg), status)       # 4d R-19: tests/expected_red.py 라벨 → XFAIL / unexpected pass
    line = "%s: %s %s ... %s" % (",".join(req_ids), case, msg, status)
    print(line, flush=True)
    RESULTS.append({"reqs": req_ids, "case": case, "msg": msg, "status": status})


def sh(cmd, cwd, timeout=1800, env=None, check=False, input_text=None):
    p = subprocess.run([str(c) for c in cmd], cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                       env={**os.environ, **(env or {})}, input=input_text)
    if check and p.returncode != 0:
        raise RuntimeError("cmd failed rc=%s: %s\n%s" % (p.returncode, " ".join(map(str, cmd)), p.stdout[-2000:] + p.stderr[-2000:]))
    return p


def java_env():
    """Java 단계는 JDK 17+ 가 필요하다. BBTG_E2E_JAVA_HOME > 이 머신의 corretto-17 > 현재 환경."""
    home = os.environ.get("BBTG_E2E_JAVA_HOME") or (JAVA_HOME_CANDIDATE if Path(JAVA_HOME_CANDIDATE).exists() else "")
    if not home:
        return {}
    return {"JAVA_HOME": home, "PATH": home + "/bin:" + os.environ.get("PATH", "")}


def prepare_workspace() -> Path:
    """fixture + 고정 산출물을 스크래치 git 저장소로 복사한다 (clean 트리)."""
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-d-" + RUN_ID)
    if ws.exists():
        shutil.rmtree(ws)
    shutil.copytree(FIXTURE, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for sub in ("docker", "src/test", ".bbtg"):
        src = EXAMPLES / sub
        if src.exists():
            shutil.copytree(src, ws / sub, dirs_exist_ok=True)
    if (EXAMPLES / "pom.xml").exists():
        shutil.copy2(EXAMPLES / "pom.xml", ws / "pom.xml")
    # 실행마다 다시 쓰이는 산출물은 추적하지 않는다 (1~3a E2E 와 같은 이유)
    (ws / ".gitignore").write_text("target/\ndocker/jacoco-*\ndocker/batch-output/\n"
                                   ".bbtg/artifacts/batch-runs/\n.bbtg/artifacts/coverage/\n.bbtg/artifacts/mutation/\n.bbtg/artifacts/e2e/\n"
                                   ".bbtg/artifacts/test-env/\n.bbtg/artifacts/batch-map-guard/\n.e2e-*.log\n", encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    sh(g + ["init", "-q"], ws, check=True)
    sh(g + ["add", "-A"], ws, check=True)
    sh(g + ["commit", "-q", "-m", "fixture + frozen artifacts"], ws, check=True)
    # SUT jar 는 소스가 바뀌지 않는 한 같으므로 1회만 만든다 (러너는 --skip-package)
    sh(["mvn", "-q", "-B", "-DskipTests", "package"], ws, timeout=1200, env=java_env(), check=True)
    return ws


def compose(ws, *args, timeout=600):
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT] + list(args), ws, timeout=timeout)


def infra_up(ws):
    if INFRA["up"]:
        return
    DOCKER_USED["on"] = True
    SESSION_PROJECTS.add(COMPOSE_PROJECT)
    p = compose(ws, "up", "-d", "--wait", *INFRA_SERVICES, timeout=900)
    if p.returncode != 0:
        raise RuntimeError("infra up 실패 rc=%s: %s" % (p.returncode, (p.stderr or p.stdout)[-1500:]))
    INFRA["up"] = True


def infra_down(ws):
    r = sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"], ws, timeout=300)
    INFRA["up"] = False
    return r


def runner_cmd(ws, classes, extra=()):
    cmd = [sys.executable, str(SKILLS / "run-dbjob-tests" / "cli.py"),
           "--project-dir", ".", "--docker-compose", COMPOSE_FILE, "--project-name", COMPOSE_PROJECT,
           "--base-package", BASE_PACKAGE, "--db-url", DB_URL, "--db-user", APP_USER, "--db-password", APP_PASS,
           "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--wiremock-url", WIREMOCK,
           "--run-id", RUN_ID, "--keep-infra", "--skip-package", "--server-dir", str(ws / "target" / "server")]
    if classes:
        cmd += ["--test-classes", classes]
    return cmd + list(extra)


def run_dbjob_tests(ws, classes, extra=(), timeout=1800):
    """run-dbjob-tests 호출. D3~D8 이 같은 --server-dir 을 공유해 D2b 가 머지 결과로 판정한다."""
    cli = SKILLS / "run-dbjob-tests" / "cli.py"
    if not cli.exists():                                  # 실행기 미구현 — 명확한 메시지로 red
        return subprocess.CompletedProcess([str(cli)], 127, stdout="", stderr=RUNNER_MISSING)
    DOCKER_USED["on"] = True
    return sh(runner_cmd(ws, classes, extra), ws, timeout=timeout, env=java_env())


def ib_dbjob(ws, name, extra=(), save=True, path="."):
    """inspect-batch --dbjob <lib:name>: (rc, 출력 JSON 또는 {}, 전체 출력)."""
    cmd = [sys.executable, str(SKILLS / "inspect-batch" / "cli.py"), "--path", str(path), "--dbjob", name] + list(extra)
    if not save:
        cmd.append("--no-save")
    p = sh(cmd, ws, timeout=300)
    return p.returncode, extract_json(p.stdout) or {}, p.stdout + p.stderr


def ib_list(ws, path):
    p = sh([sys.executable, str(SKILLS / "inspect-batch" / "cli.py"), "--path", str(path), "--list", "--no-save"], ws, timeout=300)
    return p.returncode, extract_json(p.stdout) or {}, p.stdout + p.stderr


def extract_json(text):
    """출력 속 첫 JSON 객체 (앞뒤 안내문 허용)."""
    dec = json.JSONDecoder()
    for m in re.finditer(r"\{", text or ""):
        try:
            obj, _ = dec.raw_decode(text[m.start():])
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def dig(d, *keys):
    for k in keys:
        d = d.get(k) if isinstance(d, dict) else None
    return d


# ---------------------------------------------------------------- 시각 회피 (REQ-396)

FIXTURE_FIRES = [("purge-expired", "DAILY", (4, 0)), ("weekly-report", "MON", (3, 0))]   # UTC


def next_fire(kind, hm, now):
    h, m = hm
    cand = now.replace(hour=h, minute=m, second=0, microsecond=0)
    if kind == "DAILY":
        return cand if cand > now else cand + timedelta(days=1)
    days = (0 - now.weekday()) % 7                      # MON = 0
    cand = cand + timedelta(days=days)
    return cand if cand > now else cand + timedelta(days=7)


def time_avoidance(now, horizon=REVISION_CAP, w=W):
    """Returns ("start", 0) | ("wait", seconds) | ("abort", "HH:MM")."""
    hits = sorted(t for _, k, hm in FIXTURE_FIRES for t in [next_fire(k, hm, now)] if t <= now + timedelta(seconds=horizon))
    if not hits:
        return "start", 0
    gap = (hits[0] - now).total_seconds()
    if gap <= w:
        return "wait", int(gap) + 60
    return "abort", hits[0].strftime("%H:%M")       # W < gap ≤ horizon


def now_utc():
    """BBTG_NOW(ISO-8601, 테스트 주입용)가 있으면 그것, 없으면 현재 UTC."""
    raw = os.environ.get("BBTG_NOW")
    if raw:
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).astimezone(timezone.utc)
    return datetime.now(timezone.utc)


def apply_time_avoidance(now=None, sleep=time.sleep):
    """--all/--regression 시작 시 호출. abort 면 exit 3. 판단과 대기 시간을 로그에 남긴다 (REQ-396a). 대기한 초를 돌려준다."""
    now = now or now_utc()
    verdict, val = time_avoidance(now)
    nexts = ", ".join("%s %s" % (n, next_fire(k, hm, now).strftime("%a %H:%M")) for n, k, hm in FIXTURE_FIRES)
    print("시각 회피: now=%s UTC 다음 발화 [%s] → %s %s" % (now.strftime("%a %H:%M:%S"), nexts, verdict, val), flush=True)
    if verdict == "abort":
        print("fixture 하드코딩 발화 시각 %s 과 겹침 — 이후 재실행" % val, file=sys.stderr)
        sys.exit(3)
    if verdict == "wait":
        print("시각 회피: %d초 대기 후 시작" % val, flush=True)
        sleep(val)
        log(["REQ-396b"], "E2E-ALL", "시각 회피 대기 %d초 (REQ-386 소요 시간에서 제외)" % val, "INFO")
        return val
    return 0


# ---------------------------------------------------------------- 검증 대상 선택자 (G3)

def blackbox_tests(root):
    """E2E-D1·DB1~DB7 검증 대상: blackbox/*DbJobBlackBoxTest.java, 하위 diagnostic/ 제외 (G3)."""
    root = Path(root)
    return sorted(p for p in (root / "src/test/java").rglob("*" + SUFFIX + ".java") if "diagnostic" not in p.relative_to(root).parts)


# ---------------------------------------------------------------- 관측 헬퍼

def leaked_containers(run_id=None):
    p = sh(["docker", "ps", "-aq", "--filter", "label=bbtg.run=" + (run_id or RUN_ID)], REPO)
    if p.returncode != 0:                                # docker 오류를 "누수 0" 으로 오인하지 않는다
        raise RuntimeError("docker ps 실패 rc=%s: %s" % (p.returncode, p.stderr.strip()[-500:]))
    return p.stdout.split()


def docker_available():
    try:
        return subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=60).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def mysql(ws, sql, user=ADMIN_USER, password=ADMIN_PASS, db=""):
    p = compose(ws, "exec", "-T", "db", "mysql", "-u" + user, "-p" + password, "-N", "-e", sql, *([db] if db else []), timeout=120)
    if p.returncode != 0:                                # mysql 실행 실패를 "누수 0" 으로 오인하지 않는다
        raise RuntimeError("mysql exec 실패 rc=%s: %s" % (p.returncode, (p.stderr or p.stdout).strip()[-500:]))
    return p


def leaked_schemas(ws, run_id=None):
    """`<base>_T<RUN>…` — `<base>_T<RUN>dbj`(run 스키마)와 `shr` 접미 포함."""
    return mysql(ws, "SHOW DATABASES LIKE '%s\\_T%s%%'" % (DB_BASE, run_id or RUN_ID)).stdout.split()


def registry_residual(ws):
    f = ws / ".bbtg/artifacts/batch-runs" / RUN_ID / "schemas.txt"
    live = set()
    for line in (f.read_text().splitlines() if f.exists() else []):
        (live.add if line.startswith("+") else live.discard)(line[1:])
    return live


RUN_META = frozenset({"summary.json", "shared.json"})


def record_names(ws):
    d = ws / ".bbtg" / "artifacts" / "batch-runs" / RUN_ID
    return {f.name for f in d.glob("*.json") if f.name not in RUN_META}


def run_records(ws, exclude: Collection[str] = frozenset()):
    """run record 목록. exclude(호출 전 스냅샷)에 있던 파일은 제외해 이 호출이 만든 기록만 본다.
    필드(1차 BatchLauncher.writeRunRecord): tid, args, exit_code, started_at, ended_at, stdout_tail, exec_bytes, container, state."""
    d = ws / ".bbtg" / "artifacts" / "batch-runs" / RUN_ID
    return [json.loads(f.read_text()) for f in sorted(d.glob("*.json")) if f.name not in RUN_META and f.name not in exclude]


def records_with(records, needle):
    """args 문자열에 needle(대상 stem/task 이름)이 들어간 기록만 (#8: 테스트 클래스 필드는 없다)."""
    def args_text(r):
        a = r.get("args")
        return " ".join(map(str, a)) if isinstance(a, (list, tuple)) else str(a)
    return [r for r in records if needle in args_text(r)]


def _ts(s):
    """ISO-8601 → datetime (Instant.toString() 은 밀리초가 0 이면 .000 을 생략하므로 문자열 비교는 틀린다)."""
    s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s.replace("Z", "+00:00"))     # Python 3.9 은 소수부 3/6자리만 받는다 (나노초 절삭)
    return datetime.fromisoformat(s)


def max_concurrency(records):
    """기록의 [started_at, ended_at] 구간에서 동시 실행 최대값."""
    ev = []
    for r in records:
        ev += [(_ts(r["started_at"]).timestamp(), 1), (_ts(r["ended_at"]).timestamp(), -1)]
    cur = peak = 0
    for _, d in sorted(ev, key=lambda e: (e[0], e[1])):
        cur += d
        peak = max(peak, cur)
    return peak


def overlapping_pairs(records):
    """[started_at, ended_at] 구간이 겹치는 기록 쌍의 수 (맞닿기만 한 쌍은 겹침이 아니다)."""
    iv = [(_ts(r["started_at"]).timestamp(), _ts(r["ended_at"]).timestamp()) for r in records]
    return sum(1 for i in range(len(iv)) for j in range(i + 1, len(iv)) if iv[i][0] < iv[j][1] and iv[j][0] < iv[i][1])


def exec_snapshot_dirs(jacoco_dir, server_dir, run_id):
    """실행기(run-dbjob-tests)의 실제 exec 배치 (Task 14 리뷰 I3 — 순수 함수, --self-check 대상) → {경로 키: (mtime_ns, size)}.
      · `<jacoco_dir>/batch-T<run_id>….exec` — 실행별 exec(공유 SUT `…DBJS0000`·인스턴스 tid). 실행기는 run 시작 때 같은 run-id 의 이전 파일을 지운다
      · `<server_dir>/server-coverage.exec` — 머지 결과(--server-dir 공유, 케이스마다 갱신)
    케이스 기여 = 실행 전후 스냅샷에서 새로 생기거나 바뀐 키 수."""
    out = {}
    jd, sd = Path(jacoco_dir), Path(server_dir)
    if jd.is_dir():
        for f in jd.glob("batch-T%s*.exec" % run_id):
            out["jacoco-output/" + f.name] = (f.stat().st_mtime_ns, f.stat().st_size)
    merged = sd / "server-coverage.exec"
    if merged.is_file():
        out["server/server-coverage.exec"] = (merged.stat().st_mtime_ns, merged.stat().st_size)
    return out


def exec_changes(before, after):
    """스냅샷 차이: 새로 생기거나 (mtime, size) 가 바뀐 키 목록 (순수 함수)."""
    return sorted(k for k, v in after.items() if before.get(k) != v)


def exec_snapshot(ws):
    """D2b 사전 조건 판정용 — `<ws>/docker/jacoco-output` 의 이 세션 RUN_ID exec + `<ws>/target/server/server-coverage.exec`."""
    return exec_snapshot_dirs(ws / "docker" / "jacoco-output", ws / "target" / "server", RUN_ID)


def surefire_counts(out):
    ms = re.findall(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", out)
    return (int(ms[-1][0]), int(ms[-1][1]) + int(ms[-1][2])) if ms else (0, -1)


_RANK = {"pass": 0, "skipped": 1, "error": 2, "fail": 3}         # 같은 이름이 여러 번 보이면 가장 나쁜 결과 (fail > error > skipped > pass)


def select_results(report_dir, cls, since=None):
    """surefire XML 들에서 클래스 하나의 [(메서드명, pass|skipped|error|fail)] (순수 함수, --self-check 대상).
    병렬(클래스 동시) 실행에서는 surefire 가 다른 클래스의 testcase 를 엉뚱한 TEST-<클래스>.xml 에 섞어 쓰므로
    파일 이름이 아니라 testcase 의 classname 으로 고른다. since(epoch 초)가 있으면 그 시각 이후 수정된 파일만 읽는다."""
    merged, order = {}, []
    for f in sorted(Path(report_dir).glob("TEST-*.xml")):
        if since is not None and f.stat().st_mtime < since:
            continue
        for tc in xml.etree.ElementTree.parse(f).getroot().iter("testcase"):
            if tc.get("classname", "").rsplit(".", 1)[-1] != cls:
                continue
            name = tc.get("name", "").split("(")[0]
            st = ("fail" if tc.find("failure") is not None else "error" if tc.find("error") is not None
                  else "skipped" if tc.find("skipped") is not None else "pass")
            if name not in merged:
                order.append(name)
                merged[name] = st
            elif _RANK[st] > _RANK[merged[name]]:
                merged[name] = st
    return [(n, merged[n]) for n in order]


def class_results(ws, cls, since=None):
    return select_results(ws / "target/surefire-reports", cls, since)


def clear_reports(ws):
    """실행기 호출 직전에 surefire 리포트를 지운다 — 이전 케이스의 같은 클래스 리포트로 판정하지 않도록."""
    shutil.rmtree(ws / "target" / "surefire-reports", ignore_errors=True)
    return time.time() - 1                                           # mtime 해상도 여유


def bundle_problems(rc, out, results, min_tests):
    """묶음 실행 결과의 일관성 (순수 함수, --self-check 대상). 문제 목록 (비면 신뢰 가능).
    rc 0/1 만 허용, 클래스마다 기대 테스트 수 이상, rc==1 이면 XML 의 fail+error 합 == 실행기 출력의 failures+errors 집계, rc==0 이면 둘 다 0."""
    probs = []
    if rc not in (0, 1):
        probs.append("runner rc=%s (precheck/누수/중단)" % rc)
    for cls, want in min_tests.items():
        got = len(results.get(cls) or [])
        if got < want:
            probs.append("%s tests=%d < %d (실행되지 않은 클래스)" % (cls, got, want))
    xml_bad = sum(1 for cls in min_tests for _, st in (results.get(cls) or []) if st in ("fail", "error"))
    _n, agg_bad = surefire_counts(out)
    if agg_bad < 0:
        probs.append("surefire 집계 줄 없음")
    elif xml_bad != agg_bad:
        probs.append("XML fail+error=%d != 실행기 집계 failures+errors=%d" % (xml_bad, agg_bad))
    elif rc == 1 and agg_bad == 0:
        probs.append("rc=1 인데 테스트 실패 0 (컴파일 실패·타임아웃·0건)")
    return probs


def parallel_enabled(properties_text):
    """junit-platform.properties 텍스트에서 junit.jupiter.execution.parallel.enabled 가 true 인가 (G1, 순수 함수)."""
    for line in (properties_text or "").splitlines():
        s = line.strip()
        if s and not s.startswith("#") and "=" in s:
            k, v = s.split("=", 1)
            if k.strip() == "junit.jupiter.execution.parallel.enabled":
                return v.strip().lower() == "true"
    return False


def run_group(ws, case, classes, min_tests, extra=(), timeout=1800):
    """클래스 묶음을 실행기 1회로 돌리고 클래스별 surefire 결과·새 run record·새 exec 를 모은다. 판정: (ok, ctx)."""
    since = clear_reports(ws)
    rec_before, exec_before = record_names(ws), exec_snapshot(ws)
    p = run_dbjob_tests(ws, ",".join(classes), extra, timeout=timeout)
    out = p.stdout + p.stderr
    results = {c: class_results(ws, c, since) for c in classes}
    for c, r in results.items():
        TEST_TALLY[c] = r
    exec_after = exec_snapshot(ws)
    EXEC_BY_CASE[case] = EXEC_BY_CASE.get(case, 0) + len(exec_changes(exec_before, exec_after))
    problems = bundle_problems(p.returncode, out, results, min_tests)
    all_pass = all(results[c] and all(st == "pass" for _, st in results[c]) for c in classes)
    try:
        records = run_records(ws, exclude=rec_before)
    except (OSError, ValueError):
        records = []
    return (not problems and all_pass), {"rc": p.returncode, "out": out, "results": results, "problems": problems,
                                         "records": records, "rec_before": rec_before}


def tail(ctx, n=1500):
    return "rc=%s problems=%s results=%s\n%s" % (ctx["rc"], ctx["problems"], ctx["results"], ctx["out"][-n:])


def has_tests(results, cls, names):
    got = {n for n, st in results.get(cls, []) if st == "pass"}
    return [n for n in names if n not in got]


def _read(rel):
    p = REPO / rel
    return p.read_text(encoding="utf-8") if p.exists() else ""


def kebab(pascal_text):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", pascal_text).lower()


# ---------------------------------------------------------------- self-check

def self_check():
    """--self-check: 시각 회피(REQ-396)·검증 대상 선택자(G3) 등 순수 함수 단위 검사 (Docker 불필요). 실패 시 exit 1."""
    fails = []

    def chk(reqs, name, actual, expected):
        ok = actual == expected
        log(reqs, "SELF", "%s%s" % (name, "" if ok else " actual=%r expected=%r" % (actual, expected)), "PASS" if ok else "FAIL")
        if not ok:
            fails.append(name)

    def at(iso):
        return datetime.fromisoformat(iso).replace(tzinfo=timezone.utc)

    # REQ-396: BBTG_NOW 주입으로 now_utc()→time_avoidance 경로 전체를 본다
    saved = os.environ.get("BBTG_NOW")
    try:
        os.environ["BBTG_NOW"] = "2026-10-21T12:00:00Z"        # 수요일
        chk(["REQ-396a"], "수요일 12:00 UTC → start (지평 2400초 안에 발화 없음)", time_avoidance(now_utc()), ("start", 0))
        os.environ["BBTG_NOW"] = "2026-10-25T03:55:00Z"        # 일요일 — 04:00 까지 300초 ≤ W
        chk(["REQ-396b"], "일요일 03:55 UTC → wait 360 (300초 + 60)", time_avoidance(now_utc()), ("wait", 360))
        os.environ["BBTG_NOW"] = "2026-10-25T03:30:00Z"        # 일요일 — 04:00 까지 1800초: W 640 < 1800 ≤ 2400
        chk(["REQ-396c"], "일요일 03:30 UTC → abort 04:00", time_avoidance(now_utc()), ("abort", "04:00"))
    finally:
        if saved is None:
            os.environ.pop("BBTG_NOW", None)
        else:
            os.environ["BBTG_NOW"] = saved
    chk(["REQ-396"], "월요일 02:55 UTC → wait 360 (weekly-report 월 03:00 은 300초 뒤: 일요일 03:55 와 같은 경계)",
        time_avoidance(at("2026-10-26T02:55:00")), ("wait", 360))
    chk(["REQ-396"], "월요일 03:00:00 정각은 다음 주로 넘어간다 (cand > now)", next_fire("MON", (3, 0), at("2026-10-26T03:00:00")).isoformat(),
        "2026-11-02T03:00:00+00:00")
    r = subprocess.run([sys.executable, str(Path(__file__).resolve()), "--all"], capture_output=True, text=True, timeout=60,
                       env={**os.environ, "BBTG_NOW": "2026-10-25T03:30:00Z"})
    chk(["REQ-396c"], "--all 시작 시 abort -> exit 3 + 안내문 (Docker 호출 전 종료)",
        (r.returncode, "fixture 하드코딩 발화 시각 04:00 과 겹침 — 이후 재실행" in r.stderr), (3, True))

    # G3: diagnostic/ 아래 파일은 검증 대상이 아니다. 루트 경로 자체의 'diagnostic' 은 영향 없음
    base = Path(tempfile.mkdtemp(prefix="bbtg-e2e-d-selfcheck-"))
    try:
        root = base / "diagnostic-parent" / "proj"
        bb = root / "src/test/java/com/x/blackbox"
        for rel in ("AaaDbJobBlackBoxTest.java", "ZzzDbJobBlackBoxTest.java", "DbJobEnv.java", "OtherScheduledBlackBoxTest.java",
                    "diagnostic/BadDbJobBlackBoxTest.java", "diagnostic/GuardDiagnosticTest.java"):
            (bb / rel).parent.mkdir(parents=True, exist_ok=True)
            (bb / rel).write_text("// stub\n")
        names = [p.name for p in blackbox_tests(root)]
        chk(["G3"], "blackbox_tests 는 *DbJobBlackBoxTest 만, diagnostic/ 제외 (루트 경로의 diagnostic 은 무관)",
            names, ["AaaDbJobBlackBoxTest.java", "ZzzDbJobBlackBoxTest.java"])
        chk(["G3"], "diagnostic/ 아래 파일이 선택되지 않는다", any("diagnostic" in p.relative_to(root).parts for p in blackbox_tests(root)), False)

        # 리포트 선택·묶음 판정 (3a 와 같은 순수 함수)
        pkg = "com.example.dbjob.blackbox."

        def tc(cls, name, kind=None):
            inner = {"fail": "<failure message='x'/>", "error": "<error message='y'/>", "skipped": "<skipped/>"}.get(kind, "")
            return "<testcase name='%s' classname='%s%s'>%s</testcase>" % (name, pkg, cls, inner)
        rep = base / "reports"
        rep.mkdir()
        (rep / ("TEST-%sA.xml" % pkg)).write_text("<testsuite>%s%s%s</testsuite>" % (tc("A", "m1"), tc("B", "n1", "fail"), tc("A", "m2", "skipped")))
        (rep / ("TEST-%sB.xml" % pkg)).write_text("<testsuite>%s%s%s</testsuite>" % (tc("B", "n1"), tc("A", "m1", "error"), tc("B", "n2")))
        chk(["SELF"], "classname 기준 선택 + worst merge (A)", select_results(rep, "A"), [("m1", "error"), ("m2", "skipped")])
        chk(["SELF"], "classname 기준 선택 + worst merge (B)", select_results(rep, "B"), [("n1", "fail"), ("n2", "pass")])
        ok_res = {"A": [("m1", "pass")], "B": [("n1", "pass"), ("n2", "pass")]}
        mins = {"A": 1, "B": 2}
        agg0 = "[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0\n"
        agg1 = "[ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0\n"
        chk(["SELF"], "rc 0 일관 → 문제 없음", bundle_problems(0, agg0, ok_res, mins), [])
        chk(["SELF"], "rc 4(누수) → 문제", bool(bundle_problems(4, agg0, ok_res, mins)), True)
        chk(["SELF"], "rc 1 + 집계 줄 없음(컴파일 실패) → 문제", bool(bundle_problems(1, "BUILD FAILURE", ok_res, mins)), True)
        chk(["SELF"], "rc 1 + XML 은 전부 pass(낡은 리포트) → 집계 불일치 문제", bool(bundle_problems(1, agg1, ok_res, mins)), True)

        # run record 구간 판정 (D5 겹침 ≥ 1, D8 비중첩)
        def rec(a, b, args="notify-user"):
            return {"args": [args], "started_at": a, "ended_at": b}
        chk(["SELF"], "겹치는 쌍 1 (밀리초 0 생략 표기 포함)", overlapping_pairs([rec("2026-10-19T10:00:00Z", "2026-10-19T10:00:05.250Z"),
                                                                     rec("2026-10-19T10:00:04.9Z", "2026-10-19T10:00:09Z")]), 1)
        chk(["SELF"], "맞닿기만 한 구간은 겹침 0", overlapping_pairs([rec("2026-10-19T10:00:00Z", "2026-10-19T10:00:05Z"),
                                                            rec("2026-10-19T10:00:05Z", "2026-10-19T10:00:09Z")]), 0)
        chk(["SELF"], "args 에 stem 이 든 기록만 선택", len(records_with([rec("2026-10-19T10:00:00Z", "2026-10-19T10:00:01Z", "rebuild-cache"),
                                                                    rec("2026-10-19T10:00:00Z", "2026-10-19T10:00:01Z", "notify-user")], "rebuild-cache")), 1)
        chk(["SELF"], "max_concurrency 2", max_concurrency([rec("2026-10-19T10:00:00Z", "2026-10-19T10:00:05Z"), rec("2026-10-19T10:00:01Z", "2026-10-19T10:00:02Z")]), 2)

        # G1: 병렬 설정 사전 단언
        good = "junit.jupiter.execution.parallel.enabled=true\njunit.jupiter.execution.parallel.mode.default=concurrent\n"
        chk(["G1"], "parallel.enabled=true 인식", parallel_enabled(good), True)
        chk(["G1"], "parallel.enabled=false / 주석 / 부재는 미설정", [parallel_enabled("junit.jupiter.execution.parallel.enabled=false\n"),
                                                          parallel_enabled("# junit.jupiter.execution.parallel.enabled=true\n"), parallel_enabled("")], [False, False, False])
        chk(["SELF"], "extract_json 은 앞뒤 안내문을 건너뛴다", extract_json('안내 {"a": {"b": 1}} 끝'), {"a": {"b": 1}})
    finally:
        shutil.rmtree(base, ignore_errors=True)
    # 1: 시각 회피 대기는 주입한 sleep 으로 확인 (실제로 자지 않는다) — 대기한 초를 돌려주고 로그에 남긴다
    slept = []
    waited = apply_time_avoidance(at("2026-10-25T03:55:00"), sleep=slept.append)
    chk(["REQ-396b"], "apply_time_avoidance: 일요일 03:55 -> 360초 대기를 반환·sleep 호출", (waited, slept), (360, [360]))
    slept2 = []
    chk(["REQ-396a"], "apply_time_avoidance: 수요일 12:00 -> 대기 0, sleep 미호출", (apply_time_avoidance(at("2026-10-21T12:00:00"), sleep=slept2.append), slept2), (0, []))
    # 2: 가드 batch-map 사본의 cron6 는 리스트
    gd = {"coexisting": [{"id": "weekly-report", "cron6": ["0 0 3 * * MON"]}, {"id": "heartbeat", "cron6": []}]}
    chk(["REQ-337f"], "patch_guard_batch_map: weekly-report 항목만 cron6 를 [cron6] 리스트로 교체",
        (patch_guard_batch_map(gd), gd["coexisting"][0]["cron6"], gd["coexisting"][1]["cron6"], len(GUARD_CRON6.split()) == 6), (1, [GUARD_CRON6], [], True))
    # 3: block-only 실효 판정
    chk(["REQ-376c"], "forbidden_invoke_lines: target=none 줄 검출 / 부재",
        (len(forbidden_invoke_lines(["a\nBBTG_INVOKE target=none x\n"])), forbidden_invoke_lines(["BBTG_INVOKE target=notify-user\n"])), (1, []))
    # 6: 부록 C 기준선 비교
    ok_out = "".join("  ok %-24s %d/%d passed\n" % (n, b, b) for n, b in SELFTEST_BASELINE.items())
    chk(["REQ-381e"], "parse_selftest_counts + baseline_problems: 기준선 이상·실패 0 -> 문제 없음", baseline_problems(parse_selftest_counts(ok_out)), [])
    low = ok_out.replace("%-24s %d/%d passed" % ("inspect-batch", 378, 378), "%-24s %d/%d passed" % ("inspect-batch", 377, 377))
    fail = ok_out.replace("%-24s %d/%d passed" % ("plan-tests", 163, 163), "%-24s %d/%d passed" % ("plan-tests", 160, 163))
    chk(["REQ-381e"], "기준선 미달·실패·스위트 누락 검출", (baseline_problems(parse_selftest_counts(low)), baseline_problems(parse_selftest_counts(fail)),
        baseline_problems({})[:1]), (["inspect-batch: 377 < 기준선 378"], ["plan-tests: 160 < 기준선 163", "plan-tests: 실패 3"], ["assess-coverage: 출력에 없음"]))
    chk(["REQ-395b"], "skip_problems: '0 skipped' 는 통과, N>0·SKIP 줄·⏭ 는 검출",
        (skip_problems("  ✅ common_lib  381/381 passed, 0 skipped\n"), skip_problems("  ✅ common_lib  380/380 passed, 1 skipped\n"),
         len(skip_problems("  SKIP  REQ-302a~d: JDK 17 없음\n")), len(skip_problems("⏭ x\n"))), ([], ["1 skipped"], 1, 1))
    # 7: SIGTERM 핸들러
    prev = signal.getsignal(signal.SIGTERM)
    try:
        install_signal_handlers()
        installed = signal.getsignal(signal.SIGTERM) is _on_sigterm
        try:
            _on_sigterm(signal.SIGTERM, None)
            code = None
        except SystemExit as e:
            code = e.code
        chk(["REQ-385"], "SIGTERM 핸들러 설치 + 호출 시 SystemExit(143) (finally/teardown 경유)", (installed, code), (True, 143))
    finally:
        signal.signal(signal.SIGTERM, prev)
    # 9: D2b 사전 조건 — 실행기 exec 배치(Task 14 리뷰 I3): jacoco-output 의 batch-T<run>…exec + server-coverage.exec 변화로 케이스 기여를 센다
    with tempfile.TemporaryDirectory() as td:
        jd, sd = Path(td) / "docker" / "jacoco-output", Path(td) / "target" / "server"
        jd.mkdir(parents=True); sd.mkdir(parents=True)
        (jd / "batch-TzzOTHER0001.exec").write_bytes(b"o")                  # 다른 run-id 는 세지 않는다
        s0 = exec_snapshot_dirs(jd, sd, "e2e1")
        (jd / "batch-Te2e1DBJS0000.exec").write_bytes(b"shared")
        (sd / "server-coverage.exec").write_bytes(b"merged")
        s1 = exec_snapshot_dirs(jd, sd, "e2e1")
        (sd / "server-coverage.exec").write_bytes(b"merged-more")
        s2 = exec_snapshot_dirs(jd, sd, "e2e1")
        chk(["REQ-380"], "exec_snapshot_dirs/exec_changes: 공유 SUT exec + 머지 exec 생성 = 2, 머지만 갱신 = 1, 변화 없음 = 0, 다른 run-id 무시",
            (s0, exec_changes(s0, s1), exec_changes(s1, s2), exec_changes(s2, s2)),
            ({}, ["jacoco-output/batch-Te2e1DBJS0000.exec", "server/server-coverage.exec"], ["server/server-coverage.exec"], []))
    # 8: isolated 집계 보조 클래스는 본 진입점 stem 과 짝지어진다
    chk(["REQ-377c"], "stem_of_class_file: ...RebuildCacheIsolated -> dbscheduler-rebuild-cache",
        (stem_of_class_file(REBUILD_ISOLATED + ".java"), stem_of_class_file(REBUILD + ".java")), ("dbscheduler-rebuild-cache", "dbscheduler-rebuild-cache"))
    chk(["REQ-375b"], "stem_of_class_file: ...SendMailJson -> dbscheduler-send-mail", stem_of_class_file(MAIL_JSON + ".java"), "dbscheduler-send-mail")
    print("self-check: %d 실패" % len(fails) if fails else "self-check: 전부 통과", flush=True)
    return 1 if fails else 0


# ---------------------------------------------------------------- cases

def stem_of_class_file(name):
    """테스트 파일명 → batch-map stem. `...IsolatedDbJobBlackBoxTest`(REQ-377c 보조 클래스)와 `...JsonDbJobBlackBoxTest`(REQ-375b json 프로필
    판정 클래스)는 본 진입점의 stem 을 쓴다 (순수 함수)."""
    base = name[:-len(SUFFIX + ".java")]
    for extra in ("Isolated", JSON_PROFILE_SUFFIX):
        if base.endswith(extra):
            base = base[:-len(extra)]
    return kebab(base)


def case_d1(ws):   # REQ-369a~d  (C13)
    frozen = ws / ".bbtg/artifacts/batch-map"
    supported = []
    for lib, name, _ in ENTRIES:
        f = frozen / (stem(lib, name) + ".json")
        d = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        if d.get("generation") == "supported":
            supported.append((lib, name))
    hb_file = frozen / (stem(*HEARTBEAT) + ".json")
    hb = json.loads(hb_file.read_text(encoding="utf-8")) if hb_file.exists() else {}
    hb_reasons = hb.get("generation_reasons") or [""]
    log(["REQ-369a", "REQ-322"], "E2E-D1", "heartbeat batch-map generation=unsupported, generation_reasons[0] starts with 'target_reexec:'",
        "PASS" if hb.get("generation") == "unsupported" and str(hb_reasons[0]).startswith("target_reexec:") else "FAIL generation=%s reasons=%s" % (hb.get("generation"), hb_reasons))
    expected_stems = [stem(l, n) for l, n, _ in ENTRIES]
    missing = []
    for lib, name in supported:
        s, cls = stem(lib, name), test_class(lib, name)
        for rel in (BB + cls + ".java", "src/test/resources/sql/%s-setup.sql" % s, "src/test/resources/sql/%s-teardown.sql" % s):
            if not (ws / rel).exists():
                missing.append(rel)
    missing += [BB + c + ".java" for c in SUPPORT_CLASSES if not (ws / BB / (c + ".java")).exists()]
    missing += [e for e in (COMPOSE_FILE, "docker/bbtg-override/override.jar", ".bbtg/artifacts/test-env/dbjob-startup.json") if not (ws / e).exists()]
    if len(supported) != 8 or sorted(stem(*e) for e in supported) != sorted(expected_stems):
        missing.append("batch-map generation==supported 8개 아님: %s" % [stem(*e) for e in supported])
    absolute = sh(["grep", "-rlE", r"/Users/|C:\\\\", str(EXAMPLES)], REPO).stdout.strip() if EXAMPLES.exists() else ""
    log(["REQ-369a"], "E2E-D1", "frozen artifacts present for %d supported entries; no absolute paths" % len(supported),
        "PASS" if not missing and not absolute else "FAIL missing=%s abs=%s" % (missing, absolute))
    bad = []
    selected = blackbox_tests(ws)
    json_maps = Path(tempfile.mkdtemp(prefix="bbtg-e2e-d1-json-"))
    for tfile in selected:
        s = stem_of_class_file(tfile.name)
        bm = frozen / (s + ".json")
        if tfile.name[:-len(SUFFIX + ".java")].endswith(JSON_PROFILE_SUFFIX):       # json 프로필 판정 클래스는 그 판정으로 검사한다(저장하지 않음)
            _rc, jd, _out = ib_dbjob(ws, s.replace("-", ":", 1), ["--spring-profile", "json"], save=False)
            bm = json_maps / (s + ".json")
            bm.write_text(json.dumps(jd, ensure_ascii=False), encoding="utf-8")
        p = sh([sys.executable, str(SKILLS / "check-test-code/cli.py"), "--profile", "dbjob", "--batch-map", str(bm),
                "--java-file", str(tfile), "--internal-package", BASE_PACKAGE], ws)
        if p.returncode != 0:
            bad.append("%s rc=%s\n%s" % (tfile.name, p.returncode, (p.stdout + p.stderr)[-800:]))
    shutil.rmtree(json_maps, ignore_errors=True)
    log(["REQ-369b"], "E2E-D1", "check-test-code --profile dbjob exit 0 for %d classes (diagnostic/ 제외)" % len(selected),
        "PASS" if selected and not bad else "FAIL selected=%d\n%s" % (len(selected), "\n".join(bad)))
    tmp = Path(tempfile.mkdtemp(prefix="bbtg-e2e-d1-"))
    try:
        cpf = tmp / "cp.txt"
        c = sh(["mvn", "-q", "-B", "dependency:build-classpath", "-Dmdep.outputFile=" + str(cpf), "-Dmdep.includeScope=test"], ws, timeout=900, env=java_env())
        if c.returncode != 0 or not cpf.exists():
            log(["REQ-369c"], "E2E-D1", "fixture classpath", "FAIL\n" + (c.stdout + c.stderr)[-1000:])
            log(["REQ-369d"], "E2E-D1", "dbjob-valid compile", "FAIL (classpath 없음)")
            return
        cp = cpf.read_text().strip()
        support = [ws / BB / (n + ".java") for n in SUPPORT_CLASSES]
        out1 = tmp / "c1"
        out1.mkdir()
        j1 = sh(["javac", "--release", "17", "-proc:none", "-d", str(out1), "-cp", cp] + [str(f) for f in support + selected], ws, timeout=600, env=java_env())
        log(["REQ-369c"], "E2E-D1", "support classes (adapters 2종 포함) + selected tests compile on fixture classpath",
            "PASS" if j1.returncode == 0 and not [f for f in support if not f.exists()] else "FAIL rc=%s missing=%s\n%s" % (
                j1.returncode, [f.name for f in support if not f.exists()], (j1.stdout + j1.stderr)[-1500:]))
        valid = sorted(VALID_FIXTURE.glob("*" + SUFFIX + ".java"))
        out2 = tmp / "c2"
        out2.mkdir()
        j2 = sh(["javac", "--release", "17", "-proc:none", "-d", str(out2), "-cp", cp] + [str(f) for f in support + valid], ws, timeout=600, env=java_env())
        bad2 = []
        for vf in valid:
            q = sh([sys.executable, str(SKILLS / "check-test-code/cli.py"), "--profile", "dbjob",
                    "--batch-map", str(frozen / (kebab(vf.name[:-len(SUFFIX + ".java")]) + ".json")),
                    "--java-file", str(vf), "--internal-package", BASE_PACKAGE], ws)
            if q.returncode != 0:
                bad2.append("%s rc=%s" % (vf.name, q.returncode))
        log(["REQ-369d"], "E2E-D1", "dbjob-valid %d files compile + check-test-code exit 0" % len(valid),
            "PASS" if len(valid) == 3 and j2.returncode == 0 and not bad2 else "FAIL n=%d javac=%s checks=%s\n%s" % (len(valid), j2.returncode, bad2, (j2.stdout + j2.stderr)[-1200:]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def case_d2a(ws):   # REQ-341g, 348g
    f = ws / ".bbtg/artifacts/test-env/dbjob-startup.json"
    f.unlink(missing_ok=True)                              # 고정 산출물의 기존 값을 재사용하지 않는다 (신선한 실측)
    p = run_dbjob_tests(ws, "", ["--probe-startup"])
    startup = {}
    if f.exists():
        try:
            startup = json.loads(f.read_text())
        except ValueError:
            startup = {}
    ok = (p.returncode == 0 and dig(startup, "libs", "jobrunr", "version") == "9.0.1" and dig(startup, "libs", "dbscheduler", "version") == "16.12.0"
          and dig(startup, "libs", "jobrunr", "nudge_ok") is True and dig(startup, "libs", "dbscheduler", "nudge_ok") is True
          and startup.get("injection_ok") is True and startup.get("injection_json_ok") is True)
    log(["REQ-341g", "REQ-348g"], "E2E-D2a", "fresh --probe-startup: jobrunr 9.0.1 / dbscheduler 16.12.0, nudge_ok x2, injection_ok, injection_json_ok",
        "PASS" if ok else "FAIL rc=%s startup=%s\n%s" % (p.returncode, startup, (p.stdout + p.stderr)[-1200:]))


def assess_coverage_all(ws):
    bad = []
    for lib, name, targets in ENTRIES:
        q = sh([sys.executable, str(SKILLS / "assess-coverage/cli.py"), "--classes", targets,
                "--dependency-map", ".bbtg/artifacts/dependency-map/%s.md" % stem(lib, name)], ws)
        if not (q.returncode == 0 and re.search(r"Overall: (\d+)/\1 PASS, 0/\1 FAIL", q.stdout)):
            bad.append("%s rc=%s\n%s" % (stem(lib, name), q.returncode, q.stdout[-500:]))
    return bad


def case_d2b(ws):   # REQ-380 (C14)
    missing = [c for c in ("E2E-D3", "E2E-D4", "E2E-D5", "E2E-D6", "E2E-D7", "E2E-D8") if EXEC_BY_CASE.get(c, 0) < 1]
    if missing:
        log(["REQ-380"], "E2E-D2b", "머지 exec 사전 조건", "FAIL 선행 케이스(D3~D8) 미실행 또는 exec 없음: %s" % missing)
        return
    total = sum(len(v) for c, v in TEST_TALLY.items() if v and not c.endswith("DiagnosticTest"))
    bad_tests = [(c, [n for n, st in v if st != "pass"]) for c, v in TEST_TALLY.items() if any(st != "pass" for _, st in v)]
    log(["REQ-380"], "E2E-D2b", "D3~D8 머지 exec 기준 비-diagnostic 테스트 합계 %d >= 20, 전부 green" % total, "PASS" if total >= 20 and not bad_tests else "FAIL total=%d bad=%s" % (total, bad_tests))
    bad_cov = assess_coverage_all(ws)
    log(["REQ-380"], "E2E-D2b", "assess-coverage >= 70%% PASS (%d entries)" % len(ENTRIES), "PASS" if not bad_cov else "FAIL\n" + "\n".join(bad_cov))
    test_cmd = " ".join(shlex.quote(c) for c in runner_cmd(ws, SETTLE + "," + NOTIFY, ["--no-coverage"]))
    m = sh([sys.executable, str(SKILLS / "assess-mutation" / "cli.py"), "run",
            "--file", "src/main/java/com/example/dbjob/service/NotifyService.java", "--method", "notify", "--max-mutants", "8",
            "--build-cmd", "mvn -q -DskipTests package",
            "--restart-cmd", "docker compose -f %s -p %s build dbjob dbjob-isolated" % (COMPOSE_FILE, COMPOSE_PROJECT),
            "--test-cmd", test_cmd, "--work-dir", "."], ws, timeout=3600, env=java_env())
    out = m.stdout + m.stderr
    mdir = ws / ".bbtg/artifacts/mutation"
    mrecs = sorted(f.name for f in mdir.rglob("*") if f.is_file()) if mdir.exists() else []
    log(["REQ-380c"], "E2E-D2b", "assess-mutation 기록이 mutation/ 에 존재 (판정은 정보용): %s" % mrecs[:3], "PASS" if mrecs else "FAIL 기록 없음 rc=%s\n%s" % (m.returncode, out[-600:]))
    verdict = re.search(r"verdict[\"']?\s*[:=]\s*[\"']?(PASS|FAIL|UNDETERMINED)", out)
    log(["REQ-380"], "E2E-D2b", "assess-mutation(notify-user 핸들러) 판정 기록 — 정보용, 게이트 아님 (F-I14): verdict=%s rc=%s" % (verdict.group(1) if verdict else None, m.returncode), "INFO")


def heartbeat_probe(ws):
    """HeartbeatFirstRunDiagnosticTest: (returncode, original_scheduled_at, started_at, 출력). 줄 형식은 C17 명세."""
    p = run_dbjob_tests(ws, "HeartbeatFirstRunDiagnosticTest", ["--no-coverage", "--include-tags", "diagnostic"])
    out = p.stdout + p.stderr
    m = re.search(r"BBTG_E2E_HEARTBEAT original_scheduled_at=(\S+) started_at=(\S+)", out)
    return p.returncode, (m.group(1) if m else None), (m.group(2) if m else None), out


def adapter_immediate_initial(adapter_id="jobrunr_v9", raw="PT30S"):
    """Python 레지스트리 어댑터의 parse_schedule(raw).immediate_initial (REQ-372b). 조회 실패는 None."""
    code = ("import sys, json; sys.path.insert(0, 'skills'); from common_lib.dbjob_adapters import registry; "
            "a = registry.by_id(%r)(); r = a.parse_schedule(%r); "
            "print(json.dumps(r.get('immediate_initial') if isinstance(r, dict) else getattr(r, 'immediate_initial')))" % (adapter_id, raw))
    p = sh([sys.executable, "-c", code], REPO)
    try:
        return json.loads(p.stdout.strip().splitlines()[-1]) if p.returncode == 0 and p.stdout.strip() else None
    except ValueError:
        return None


def case_d3(ws):   # REQ-330d, 331f, 336d, 371, 372, 404e (+ D15 REQ-343c)
    mins = {SETTLE: 2, WEEKLY: 3, CHAIN: 1}
    ok, ctx = run_group(ws, "E2E-D3", [SETTLE, WEEKLY, CHAIN], mins)
    r = ctx["results"]
    miss_s = has_tests(r, SETTLE, ["success_jobrunrSettleDaily", "noTarget_jobrunrSettleDaily"])
    log(["REQ-371", "REQ-330d", "REQ-336d", "REQ-404e"], "E2E-D3", "settle-daily success + noTarget green (HEARTBEAT/CHAIN_LOG 0행, nonTargetActivity 0 은 테스트 안에서 단언)",
        "PASS" if ok and not miss_s else "FAIL missing=%s\n%s" % (miss_s, tail(ctx)))
    miss_w = has_tests(r, WEEKLY, ["success_jobrunrWeeklyReport", "noTarget_jobrunrWeeklyReport", "externalDependencyError_jobrunrWeeklyReport_partner"])
    log(["REQ-331f", "REQ-371"], "E2E-D3", "weekly-report success·noTarget + 첫 실패 관측(@Job retries=2: SCHEDULED + FailedState — externalDependencyError 테스트가 state=SCHEDULED 단언) green",
        "PASS" if ok and not miss_w else "FAIL missing=%s\n%s" % (miss_w, tail(ctx)))
    miss_c = has_tests(r, CHAIN, ["success_jobrunrChainKickoff"])
    log(["REQ-343c"], "E2E-D15", "chain-kickoff: awaitJobsDone(follow) SUCCEEDED 후 CHAIN_LOG 2행 green (D3 와 묶음 실행)",
        "PASS" if ok and not miss_c else "FAIL missing=%s\n%s" % (miss_c, tail(ctx)))
    short = [(x.get("tid"), (_ts(x["ended_at"]) - _ts(x["started_at"])).total_seconds()) for x in records_with(ctx["records"], "settle-daily")
             if (_ts(x["ended_at"]) - _ts(x["started_at"])).total_seconds() < 30]
    seen = records_with(ctx["records"], "settle-daily")
    log(["REQ-372"], "E2E-D3", "HEARTBEAT 0행 판정 창: settle-daily 인스턴스 기동~종료 >= 30초 (heartbeat 간격 이상)",
        "PASS" if seen and not short else "FAIL 관측 창 부족 records=%d short=%s" % (len(seen), short))
    rc, original, started, hout = heartbeat_probe(ws)
    lead = (_ts(original) - _ts(started)).total_seconds() if original and started else None
    log(["REQ-372b"], "E2E-D3", "heartbeat 원래 scheduledAt >= 컨테이너 기동 + 20초 (lead=%s)" % lead,
        "PASS" if rc == 0 and lead is not None and lead >= 20 else "FAIL rc=%s original=%s started=%s\n%s" % (rc, original, started, hout[-1200:]))
    imm = adapter_immediate_initial()
    measured_deferred = lead is not None and lead >= 20
    log(["REQ-372b"], "E2E-D3", "실측(첫 실행 지연=%s)과 어댑터 parse_schedule('PT30S').immediate_initial=%s 일치 (immediate_initial=False 여야 한다)" % (measured_deferred, imm),
        "PASS" if imm is False and measured_deferred else "FAIL immediate_initial=%s measured_deferred=%s" % (imm, measured_deferred))


def case_d4(ws):   # REQ-332, 336d, 337d, 373, 404e
    ok, ctx = run_group(ws, "E2E-D4", [PURGE, PSYNC], {PURGE: 2, PSYNC: 3})
    r = ctx["results"]
    miss_p = has_tests(r, PURGE, ["success_dbschedulerPurgeExpired", "noTarget_dbschedulerPurgeExpired"])
    log(["REQ-332", "REQ-373", "REQ-337d"], "E2E-D4", "purge-expired(nudge) success + noTarget green; execution_time == far_future 양성 + 3 x 3초 관찰은 테스트 안에서 단언",
        "PASS" if ok and not miss_p else "FAIL missing=%s\n%s" % (miss_p, tail(ctx)))
    miss_s = has_tests(r, PSYNC, ["success_dbschedulerPartnerSync", "noTarget_dbschedulerPartnerSync", "externalDependencyError_dbschedulerPartnerSync_partner"])
    log(["REQ-332", "REQ-373", "REQ-404e"], "E2E-D4", "partner-sync(startup) success·noTarget + failure(externalDependencyError_partner, 파트너 5xx) green; execution_time >= 완료 시각 + 86400초 양성 단언",
        "PASS" if ok and not miss_s else "FAIL missing=%s\n%s" % (miss_s, tail(ctx)))


def case_d5(ws):   # REQ-333e, 346, 374
    props = ws / "src/test/resources/junit-platform.properties"
    if not parallel_enabled(props.read_text(encoding="utf-8") if props.exists() else ""):
        log(["REQ-374"], "E2E-D5", "JUnit 병렬 사전 단언 (G1)", "FAIL 병렬 미설정 (junit.jupiter.execution.parallel.enabled != true) — 중첩 판정 생략")
        return
    for rep in (1, 2, 3):
        ok, ctx = run_group(ws, "E2E-D5", [NOTIFY], {NOTIFY: 4})
        miss = has_tests(ctx["results"], NOTIFY, ["success_dbschedulerNotifyUser", "failure_dbschedulerNotifyUser", "dataVariant_dbschedulerNotifyUser_empty", "dataVariant_dbschedulerNotifyUser_maxLength"])
        pairs = overlapping_pairs(records_with(ctx["records"], "notify-user"))
        log(["REQ-333e", "REQ-346", "REQ-374"], "E2E-D5", "rep %d/3: notify-user success/failure/dataVariant green (failure 의 consecutive_failures=1, teardown 뒤 행 0, 교차 오염 0 은 테스트 안에서 단언)" % rep,
            "PASS" if ok and not miss else "FAIL missing=%s\n%s" % (miss, tail(ctx)))
        log(["REQ-374b"], "E2E-D5", "rep %d/3: run record [started_at, ended_at] 겹치는 쌍 %d >= 1" % (rep, pairs), "PASS" if pairs >= 1 else "FAIL pairs=%d" % pairs)


def case_d6(ws):   # REQ-316d, 375
    try:
        enc = {}
        for name in ("dbscheduler:send-mail", "dbscheduler:notify-user"):
            rc, d, out = ib_dbjob(ws, name, ["--spring-profile", "json"])
            enc[name] = (rc, dig(d, "data", "encoding"), dig(d, "isolation", "mode"))
        want = {"dbscheduler:send-mail": (0, "json", "shared_correlated"), "dbscheduler:notify-user": (0, "json", "shared_correlated")}
        log(["REQ-316d"], "E2E-D6", "inspect-batch --spring-profile json: send-mail/notify-user encoding=json, shared_correlated",
            "PASS" if enc == want else "FAIL actual=%s" % enc)
        ok, ctx = run_group(ws, "E2E-D6", [MAIL, MAIL_JSON, NOTIFY], {MAIL: 1, MAIL_JSON: len(MAIL_JSON_TESTS), NOTIFY: 4},
                            ["--prop", "spring.profiles.active=json"])
        log(["REQ-375"], "E2E-D6", "--prop spring.profiles.active=json 실행 green (send-mail 주입·json, notify-user)", "PASS" if ok else "FAIL\n" + tail(ctx))
        miss_j = has_tests(ctx["results"], MAIL_JSON, list(MAIL_JSON_TESTS))
        miss_n = has_tests(ctx["results"], NOTIFY, ["success_dbschedulerNotifyUser", "failure_dbschedulerNotifyUser"])
        log(["REQ-375b"], "E2E-D6", "send-mail json 경로(%s: shared_correlated INSERT, json 데이터) + notify-user json 데이터 테스트가 실제로 돌아 green" % MAIL_JSON,
            "PASS" if ok and not miss_j and not miss_n else "FAIL missing=%s\n%s" % (miss_j + miss_n, tail(ctx)))
    finally:                                                # 이후 케이스를 위해 기본 프로필 판정으로 되돌린다
        for name in ("dbscheduler:send-mail", "dbscheduler:notify-user"):
            ib_dbjob(ws, name)


def forbidden_invoke_lines(texts):
    """REQ-376c: 텍스트들에서 `BBTG_INVOKE target=none` 줄을 모은다 (block-only 실효면 없어야 한다, 순수 함수)."""
    return [ln for t in texts for ln in t.splitlines() if "BBTG_INVOKE target=none" in ln]


def surefire_texts(ws):
    d = ws / "target" / "surefire-reports"
    return [f.read_text(errors="replace") for f in sorted(d.glob("*")) if f.is_file() and f.suffix in (".txt", ".xml")] if d.exists() else []


def case_d7(ws):   # REQ-341d, 341f, 349, 376
    b = run_dbjob_tests(ws, "", ["--build-override"])
    jar = ws / "docker/bbtg-override/override.jar"
    log(["REQ-349"], "E2E-D7", "--build-override: override.jar 생성", "PASS" if b.returncode == 0 and jar.exists() else "FAIL rc=%s\n%s" % (b.returncode, (b.stdout + b.stderr)[-1200:]))
    ok, ctx = run_group(ws, "E2E-D7", [MAIL], {MAIL: 4})
    miss = has_tests(ctx["results"], MAIL, ["injectSuccess_dbschedulerSendMail", "injectFailure_dbschedulerSendMail"])
    log(["REQ-341d", "REQ-341f", "REQ-376"], "E2E-D7", "주입 폴백: injectSuccess(MAIL_LOG SENT) + injectFailure(WireMock 5xx -> TaskFailed, exit 1) green, EXPIRING_ITEM 불변은 테스트 안에서 단언",
        "PASS" if ok and not miss else "FAIL missing=%s\n%s" % (miss, tail(ctx)))
    bad = forbidden_invoke_lines([ctx["out"]] + surefire_texts(ws))
    log(["REQ-376c"], "E2E-D7", "실행기 출력·surefire stdout 에 'BBTG_INVOKE target=none' 줄 없음 (block-only 실효)", "PASS" if not bad else "FAIL %s" % bad[:3])


def case_d8(ws):   # REQ-319e, 377
    try:
        rc, d, out = ib_dbjob(ws, "dbscheduler:rebuild-cache", ["--dbjob-isolation", "serialized"])
        log(["REQ-319e"], "E2E-D8", "inspect-batch --dbjob-isolation serialized -> isolation.mode=serialized", "PASS" if rc == 0 and dig(d, "isolation", "mode") == "serialized" else "FAIL rc=%s mode=%s\n%s" % (rc, dig(d, "isolation", "mode"), out[-600:]))
        ok, ctx = run_group(ws, "E2E-D8", [REBUILD], {REBUILD: 4})
        recs = records_with(ctx["records"], "rebuild-cache")
        pairs = overlapping_pairs(recs) if len(recs) >= 4 else -1
        log(["REQ-377b"], "E2E-D8", "serialized rebuild-cache 4개 테스트 green (차분 단언)", "PASS" if ok else "FAIL\n" + tail(ctx))
        log(["REQ-377a"], "E2E-D8", "run record %d개(>= 4) [started_at, ended_at] 비중첩 (WRITE 락; isolated 집계 테스트의 tid 는 별도 호출이라 포함되지 않는다)" % len(recs),
            "PASS" if len(recs) >= 4 and pairs == 0 else "FAIL records=%d overlapping_pairs=%d" % (len(recs), pairs))
    finally:
        ib_dbjob(ws, "dbscheduler:rebuild-cache")                       # 기본(isolated) 판정으로 되돌린 뒤 isolated 집계 테스트를 돌린다
    ok2, ctx2 = run_group(ws, "E2E-D8", [REBUILD_ISOLATED], {REBUILD_ISOLATED: 1})
    miss2 = has_tests(ctx2["results"], REBUILD_ISOLATED, [REBUILD_ISOLATED_TEST])
    log(["REQ-377c"], "E2E-D8", "isolated rebuild-cache %s.%s (집계값 정확 일치) green" % (REBUILD_ISOLATED, REBUILD_ISOLATED_TEST),
        "PASS" if ok2 and not miss2 else "FAIL missing=%s\n%s" % (miss2, tail(ctx2)))


def case_d9a(ws):   # REQ-313, 321, 322 (정적, Docker 불필요)
    rc, d, out = ib_dbjob(REPO, "jobrunr:settle-daily", path=FIXTURE, save=False)
    hb = [c for c in (d.get("coexisting") or []) if "heartbeat" in json.dumps(c)]
    log(["REQ-321"], "E2E-D9", "① fixture settle-daily: 대상 generation=supported, heartbeat 동거 window_risk=true 경고",
        "PASS" if rc == 0 and d.get("generation") == "supported" and hb and any(c.get("window_risk") is True for c in hb) else "FAIL rc=%s generation=%s coexisting=%s\n%s" % (rc, d.get("generation"), hb, out[-600:]))
    rc, d, out = ib_dbjob(REPO, "jobrunr:heartbeat", path=FIXTURE, save=False)
    reasons = d.get("generation_reasons") or [""]
    log(["REQ-322", "REQ-313"], "E2E-D9", "① heartbeat(하드코딩 PT30S, 대상 재실행) -> unsupported, target_reexec:",
        "PASS" if d.get("generation") == "unsupported" and str(reasons[0]).startswith("target_reexec:") else "FAIL generation=%s reasons=%s" % (d.get("generation"), reasons))
    for sub, want in (("conflict", "coexisting_conflict:"), ("fixed-target", "target_reexec:")):
        rc, lst, lout = ib_list(REPO, STATIC_FIXTURE / sub)
        names = [e.get("name") for e in lst.get("entry_points", []) if e.get("kind") == "db_job"]
        target = [n for n in names if n and n.endswith(("notify2", "fast"))]
        verdicts = []
        for n in target:
            _, dd, _ = ib_dbjob(REPO, n, path=STATIC_FIXTURE / sub, save=False)
            verdicts.append((n, dd.get("generation"), str((dd.get("generation_reasons") or [""])[0])))
        log(["REQ-313", "REQ-321" if sub == "conflict" else "REQ-322"], "E2E-D9", "① 정적 소스 %s: 등재 %s -> unsupported, %s" % (sub, names, want),
            "PASS" if verdicts and all(g == "unsupported" and r.startswith(want) for _, g, r in verdicts) else "FAIL listed=%s verdicts=%s" % (names, verdicts))


GUARD_CRON6 = "*/10 * * * * *"       # 10초마다 발화 — 기동~주차 구간(allowance + 2 x poll + 10초 >= 16초) 안에 항상 다음 발화가 든다


def patch_guard_batch_map(d, cron6=GUARD_CRON6):
    """batch-map dict 의 coexisting[] 중 weekly-report 항목의 cron6 를 리스트 [cron6] 로 바꾼다 (spec §6.1: cron6 는 리스트). 바꾼 항목 수."""
    hit = 0
    for c in d.get("coexisting") or []:
        if "weekly-report" in json.dumps(c):
            c["cron6"] = [cron6]
            hit += 1
    return hit


def case_d9b(ws):   # REQ-337f
    src = ws / ".bbtg/artifacts/batch-map"
    guard = ws / ".bbtg/artifacts/batch-map-guard"
    shutil.rmtree(guard, ignore_errors=True)
    shutil.copytree(src, guard)
    f = guard / "jobrunr-settle-daily.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    # 지금+20초 고정 시각은 mvn·실행기 기동(수십 초)이 지난 뒤라 가드 창을 놓친다 — 창 안에 항상 발화가 드는 10초 주기로 바꾼다
    cron6 = GUARD_CRON6
    hit = patch_guard_batch_map(d, cron6)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    if not hit:
        return log(["REQ-337f"], "E2E-D9", "② batch-map 사본에 weekly-report 동거 항목 없음", "FAIL coexisting=%s" % d.get("coexisting"))
    rec_before = record_names(ws)
    p = run_dbjob_tests(ws, "GuardDiagnosticTest", ["--no-coverage", "--include-tags", "diagnostic", "--extra-sys-prop", "test.dbjob.batch-map-dir=" + str(guard)])
    out = p.stdout + p.stderr
    started = sh(["docker", "ps", "-aq", "--filter", "label=bbtg.run=" + RUN_ID, "--filter", "name=^bbtg-%s-T" % RUN_ID], REPO).stdout.split()
    started_recs = [r for r in run_records(ws, exclude=rec_before) if r.get("container")]
    log(["REQ-337f"], "E2E-D9", "② 사본 cron6=[%s] -> '%s' AssertionError, 테스트별 인스턴스 컨테이너 미기동" % (cron6, GUARD_MSG),
        "PASS" if p.returncode == 0 and GUARD_MSG in out and "BBTG_E2E_GUARD" in out and not started and not started_recs
        else "FAIL rc=%s msg=%s containers=%s records=%s\n%s" % (p.returncode, GUARD_MSG in out, started, len(started_recs), out[-1200:]))


def case_d10(ws):   # REQ-326a, 348d, 378
    f = ws / ".bbtg/artifacts/test-env/dbjob-startup.json"
    backup = f.read_text(encoding="utf-8") if f.exists() else None
    try:
        f.unlink(missing_ok=True)
        p = run_dbjob_tests(ws, "", ["--probe-startup", "--prop", "jobrunr.background-job-server.enabled=false"])
        startup = {}
        if f.exists():
            try:
                startup = json.loads(f.read_text())
            except ValueError:
                startup = {}
        log(["REQ-348d", "REQ-378"], "E2E-D10", "서버 비활성 프로브 -> exit 3 + libs.jobrunr.nudge_ok=false",
            "PASS" if p.returncode == 3 and dig(startup, "libs", "jobrunr", "nudge_ok") is False else "FAIL rc=%s nudge_ok=%s\n%s" % (p.returncode, dig(startup, "libs", "jobrunr", "nudge_ok"), (p.stdout + p.stderr)[-1200:]))
        rc, d, out = ib_dbjob(ws, "jobrunr:settle-daily", save=False)
        reasons = d.get("generation_reasons") or [""]
        log(["REQ-326a", "REQ-378"], "E2E-D10", "inspect-batch settle-daily 재판정 -> unsupported, generation_reasons 에 nudge_failed",
            "PASS" if d.get("generation") == "unsupported" and any(str(r).startswith("nudge_failed:") for r in reasons) else "FAIL generation=%s reasons=%s" % (d.get("generation"), reasons))
    finally:                                                # 이후 케이스를 위해 정상 실측 값을 복원한다
        if backup is not None:
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(backup, encoding="utf-8")


def case_d11(ws):   # REQ-306d, 307 (정적)
    tmp = Path(tempfile.mkdtemp(prefix="bbtg-e2e-d11-"))
    try:
        def project(sub, startup=False):
            dst = Path(tempfile.mkdtemp(prefix=sub + "-", dir=str(tmp))) / "proj"          # 같은 소스를 여러 번 쓸 수 있도록 호출마다 새 사본
            shutil.copytree(STATIC_FIXTURE / sub, dst)
            if startup:
                (dst / ".bbtg/artifacts/test-env").mkdir(parents=True, exist_ok=True)
                shutil.copy(FIXTURE / ".bbtg-fixture" / "dbjob-startup.json", dst / ".bbtg/artifacts/test-env/dbjob-startup.json")
            return dst

        def judge(dst, extra=()):
            rc, lst, lout = ib_list(REPO, dst)
            names = [e.get("name") for e in lst.get("entry_points", []) if e.get("kind") == "db_job"]
            if not names:
                return rc, {}, names, lout
            rc2, d, out = ib_dbjob(REPO, names[0], extra, save=False, path=dst)
            return rc2, d, names, out + lout

        rc, d, names, out = judge(project("jr91"))
        warn = json.dumps(d.get("warnings") or []) + out
        log(["REQ-306d", "REQ-307"], "E2E-D11", "JobRunr 9.1.0 -> 경고 + supported", "PASS" if rc == 0 and d.get("generation") == "supported" and "9.1" in warn else "FAIL rc=%s generation=%s names=%s\n%s" % (rc, d.get("generation"), names, out[-600:]))
        rc, d, names, out = judge(project("jr10"))
        reasons = d.get("generation_reasons") or [""]
        log(["REQ-306d", "REQ-307"], "E2E-D11", "JobRunr 10.0.0 -> unsupported_version", "PASS" if d.get("generation") == "unsupported" and str(reasons[0]).startswith("unsupported_version:") else "FAIL generation=%s reasons=%s" % (d.get("generation"), reasons))
        rc, d, names, out = judge(project("jr10"), ["--adapter", "jobrunr=jobrunr_v9"])
        log(["REQ-307"], "E2E-D11", "--adapter jobrunr=jobrunr_v9 강제 + 실측 없음 -> unsupported 유지", "PASS" if d.get("generation") == "unsupported" else "FAIL generation=%s\n%s" % (d.get("generation"), out[-600:]))
        rc, d, names, out = judge(project("boot4"))
        log(["REQ-307"], "E2E-D11", "Boot 4 starter -> 정적 등재(%s) + 런타임 unsupported" % names, "PASS" if names and d.get("generation") == "unsupported" else "FAIL names=%s generation=%s" % (names, d.get("generation")))
        rc, d, names, out = judge(project("jr900", startup=True))
        log(["REQ-306d"], "E2E-D11", "빌드 9.0.0 vs 프로브 9.0.1 -> 실측 우선 경고, version.value=9.0.1",
            "PASS" if dig(d, "version", "value") == "9.0.1" and "실측 우선" in (json.dumps(d.get("warnings") or [], ensure_ascii=False) + out) else "FAIL version=%s\n%s" % (d.get("version"), out[-600:]))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _Marker:
    """Popen 출력을 파일로 받으며 특정 줄이 보이길 기다린다 (PIPE 는 출력이 가득 차면 자식을 막는다)."""

    def __init__(self, cmd, cwd, logf):
        self.logf = logf
        self.fh = open(logf, "w")
        self.proc = subprocess.Popen([str(c) for c in cmd], cwd=str(cwd), stdout=self.fh, stderr=subprocess.STDOUT, text=True,
                                     env={**os.environ, **java_env()})

    def wait_for(self, needle, timeout):
        end = time.time() + timeout
        while time.time() < end:
            if needle in self.logf.read_text(errors="replace"):
                return True
            if self.proc.poll() is not None:
                return needle in self.logf.read_text(errors="replace")
            time.sleep(0.5)
        return False

    def close(self):
        if self.proc.poll() is None:                       # 예외 시에도 Maven/JVM 고아를 남기지 않는다
            self.proc.kill()
            self.proc.wait()
        self.fh.close()


def case_d12(ws):   # REQ-351c
    cli = SKILLS / "run-dbjob-tests" / "cli.py"
    if not cli.exists():
        return log(["REQ-351c"], "E2E-D12", "SIGINT 정리", "FAIL " + RUNNER_MISSING)
    DOCKER_USED["on"] = True
    logf = ws / ".e2e-d12.log"
    m = _Marker(runner_cmd(ws, "SigintMarkerDiagnosticTest", ["--no-coverage", "--include-tags", "sigint-diagnostic"]), ws, logf)
    try:
        seen = m.wait_for("BBTG_E2E_MARK ready", 600)
        if not seen:
            return log(["REQ-351c"], "E2E-D12", "BBTG_E2E_MARK ready 관측 후 SIGINT", "FAIL 마커 미관측 rc=%s\n%s" % (m.proc.poll(), logf.read_text(errors="replace")[-1500:]))
        m.proc.send_signal(signal.SIGINT)
        try:
            m.proc.wait(timeout=300)
        except subprocess.TimeoutExpired:
            m.proc.kill()
            m.proc.wait()
    finally:
        m.close()
    cont, schemas, resid = leaked_containers(), leaked_schemas(ws), registry_residual(ws)
    log(["REQ-351c"], "E2E-D12", "SIGINT -> exit 130, 공유 SUT·인스턴스 컨테이너·스키마(dbj 포함) 잔존 0",
        "PASS" if m.proc.returncode == 130 and not cont and not schemas and not resid
        else "FAIL rc=%s containers=%s schemas=%s residual=%s\n%s" % (m.proc.returncode, cont, schemas, sorted(resid), logf.read_text(errors="replace")[-1500:]))


def case_d13(ws):   # REQ-350c
    p = run_dbjob_tests(ws, "LeakSchemaDiagnosticTest", ["--no-coverage", "--include-tags", "diagnostic"])
    out = p.stdout + p.stderr
    leaked = []
    try:
        leaked = [s for s in leaked_schemas(ws) if s.startswith("%s_T%s" % (DB_BASE, RUN_ID))]
        log(["REQ-350c"], "E2E-D13", "close() 우회 -> exit 4, 스키마 이름 출력, 미삭제",
            "PASS" if p.returncode == 4 and leaked and all(s in out for s in leaked) else "FAIL rc=%s leaked=%s\n%s" % (p.returncode, leaked, out[-1500:]))
    finally:
        for s in leaked:                                    # 스크립트가 직접 정리한다 (실행기는 삭제하지 않는다)
            mysql(ws, "DROP DATABASE IF EXISTS `%s`" % s)


def case_d14(ws):   # REQ-347d
    p = run_dbjob_tests(ws, NOTIFY, ["--no-coverage", "--ready-timeout", "1"])
    out = p.stdout + p.stderr
    cont, schemas, resid = leaked_containers(), leaked_schemas(ws), registry_residual(ws)
    log(["REQ-347d"], "E2E-D14", "--ready-timeout 1 -> exit 3 + '%s' + 미준비 항목, 컨테이너·run 스키마 잔존 0" % READY_GATE_MSG,
        "PASS" if p.returncode == 3 and READY_GATE_MSG in out and not cont and not schemas and not resid
        else "FAIL rc=%s gate_msg=%s containers=%s schemas=%s residual=%s\n%s" % (p.returncode, READY_GATE_MSG in out, cont, schemas, sorted(resid), out[-1200:]))


def case_d16(ws):   # REQ-308, 343d, 367, 368, 370a~d, 370f
    ko, en = _read("README.md"), _read("README.en.md")
    try:
        plugin = json.loads(_read(".claude-plugin/plugin.json"))
    except ValueError:
        plugin = {}
    ci = _read(".github/workflows/ci.yml")
    skill, guide = _read("skills/generate-dbjob-tests/SKILL.md"), _read("docs/dbjob-adapters.md")
    gen_tests, create, run = _read("skills/generate-tests/SKILL.md"), _read("commands/create.md"), _read("commands/run.md")

    def missing(text, needs, label):
        miss = [n for n in needs if n not in text] if text else ["%s 없음" % label]
        return ["%s missing=%s" % (label, miss)] if miss else []

    scope = ["어댑터 파일만", "계약 확장"]
    common = ["generate-dbjob-tests", "run-dbjob-tests", "tests/springboot-dbjob", "examples/dbjob/", "jobrunr_v9", "dbscheduler_v16", "serialized", "isolated_instance", "shared_correlated"]
    sub = [("REQ-308", missing(skill, ["어댑터 추가 가이드"] + scope, "generate-dbjob-tests/SKILL.md") + missing(guide, ["어댑터 추가 가이드"] + scope, "docs/dbjob-adapters.md")),
           ("REQ-343d", missing(gen_tests, ["awaitJobsDone"], "generate-tests/SKILL.md")),
           ("REQ-367", missing(skill, ["Pre-Step", "D0", "D6", "adapter_java_class", "pending_choice", "serialized", "unsupported"], "generate-dbjob-tests/SKILL.md")),
           ("REQ-368", missing(create, ["db_job", "generate-dbjob-tests", "배치 → 스케줄 → 리스너 → db_job"], "commands/create.md")
            + missing(run, ["*DbJobBlackBoxTest", "run-dbjob-tests", "dbjob `--build-override`를 마지막에"], "commands/run.md")),
           ("REQ-370a", missing(ko, common + ["bbtg 빈 4개"], "README.md") + missing(en, common, "README.en.md")
            + ([] if re.search(r"(?i)(4|four) bbtg beans", en) else ["README.en.md 그레이박스 문단('4 bbtg beans')"])),
           ("REQ-370b", ([] if plugin.get("version") == COUNTS.PLUGIN_VERSION else ["version=%s" % plugin.get("version")])
            + ([] if {"jobrunr", "db-scheduler"} <= set(plugin.get("keywords", [])) else ["keywords"])),
           ("REQ-370c", ["ci.yml " + n for n in (COUNTS.CI_HARNESS, COUNTS.CI_SUITES) if n not in ci]),
           ("REQ-370d", [] if (REPO / "tests/e2e/dbjob/README.md").exists() else ["tests/e2e/dbjob/README.md 없음"]),
           ("REQ-370f", missing(ko, ["스킬 %d개(오케스트레이션 6, 분석·실행·운영 20, 부하 테스트 3)" % COUNTS.SKILLS], "README.md")
            + missing(en, ["%d skills (6 orchestration, 20 analysis/execution/operations, 3 load testing)" % COUNTS.SKILLS], "README.en.md"))]
    for req, errs in sub:
        log([req], "E2E-D16", "%s docs criterion" % req, "PASS" if not errs else "FAIL %s" % errs)


# ---------------------------------------------------------------- D17 (--regression)

def check_extract_first():
    """REQ-352e: skills/common_lib/shared_sut.py 를 처음 추가한 커밋이 skills/run-dbjob-tests/cli.py 를 처음 추가한 커밋의 조상인가.
    (shared_sut, cli) 어느 쪽이든 아직 추가 전이면 (False, 사유)."""
    def first_add(path):
        p = sh(["git", "log", "--diff-filter=A", "--format=%H", "--reverse", "--", path], REPO)
        lines = p.stdout.split() if p.returncode == 0 else []
        return lines[0] if lines else None
    shared, cli = first_add("skills/common_lib/shared_sut.py"), first_add("skills/run-dbjob-tests/cli.py")
    if shared is None:
        return False, "shared_sut.py 추가 커밋 없음"
    if cli is None:
        return False, "run-dbjob-tests/cli.py 추가 커밋 없음 (실행기 미커밋 — 순서 판정 불가)"
    anc = sh(["git", "merge-base", "--is-ancestor", shared, cli], REPO)
    return anc.returncode == 0, "shared_sut=%s cli=%s" % (shared[:8], cli[:8])


SELFTEST_BASELINE = {"assess-coverage": 55, "check-test-code": 203, "common_lib": 137, "dependency-map": 50, "derive-test-data": 55,
                     "find-external-calls": 37, "generate-listener-tests": 108, "generate-scheduled-tests": 131, "inspect-batch": 378,
                     "mutate-red-params": 54, "plan-tests": 163, "prepare-test-env": 107, "run-batch-job": 67, "run-listener-tests": 102,
                     "run-scheduled-job": 87, "server-coverage": 38, "troubleshoot-failures": 33}      # 부록 C (3a HEAD 9401c69 실측)


def parse_selftest_counts(text):
    """run_selftests 출력 → {스위트: (통과, 전체)} (순수 함수). 요약 줄 형식 `✅ name  N/M passed[, K skipped]`."""
    out = {}
    for m in re.finditer(r"^\s*\S+\s+([A-Za-z0-9_\-]+)\s+(\d+)/(\d+) passed", text, re.M):
        out[m.group(1)] = (int(m.group(2)), int(m.group(3)))
    return out


def skip_problems(text):
    """REQ-395b: selftest 출력에서 SKIP 흔적 목록 (순수 함수). 요약의 `N skipped`(N > 0), `SKIP` 로 시작하는 줄, `⏭` 를 잡는다.
    요약 줄의 `0 skipped` 는 SKIP 이 없다는 뜻이므로 문제로 세지 않는다."""
    probs = ["%s skipped" % n for n in re.findall(r"(\d+) skipped", text or "") if int(n) > 0]
    probs += [ln.strip()[:120] for ln in (text or "").splitlines() if re.match(r"(?i)^\s*(SKIP\b|⏭)", ln)]
    return probs


def baseline_problems(counts, baseline=SELFTEST_BASELINE):
    """부록 C 기준선 대비 문제 목록 (순수 함수): 스위트 누락, 통과 수 < 기준선, 실패(통과 != 전체)."""
    probs = []
    for name, base in baseline.items():
        if name not in counts:
            probs.append("%s: 출력에 없음" % name)
            continue
        passed, total = counts[name]
        if passed < base:
            probs.append("%s: %d < 기준선 %d" % (name, passed, base))
        if passed != total:
            probs.append("%s: 실패 %d" % (name, total - passed))
    return probs


def _d17_steps():
    """D17 단계 목록: (REQ-ID, 설명, 실행 함수 -> (통과, 상세), JDK17 필요 여부). 독립 단계는 모두 실행한다 (fail-fast 없음).
    진짜 선행 실패(JDK != 17)일 때만 JDK 가 필요한 단계를 건너뛴다."""
    steps = []
    cache = {}

    def step(reqs, desc, needs_jdk=False):
        def deco(fn):
            steps.append((reqs, desc, fn, needs_jdk))
            return fn
        return deco

    @step(["REQ-395a"], "java -version 17.x")
    def _java():
        jv = sh(["java", "-version"], REPO, env=java_env())
        text = (jv.stderr or jv.stdout).strip()
        first = text.splitlines()[0] if text else ""
        print("java -version: %s" % first, flush=True)
        cache["jdk17"] = bool(re.search(r'version "17\.', first))
        return cache["jdk17"], first

    @step(["REQ-381a"], LABEL_D17_RUN_TESTS)
    def _run_tests():
        p = sh([sys.executable, str(REPO / "tests" / "run_tests.py")], REPO, timeout=1800)
        return p.returncode == 0 and COUNTS.HARNESS_RATIO in p.stdout, p.stdout[-600:]

    @step(["REQ-381b"], "run_selftests " + COUNTS.SELFTEST_RATIO, needs_jdk=True)
    def _selftests():
        p = sh([sys.executable, str(REPO / "tests" / "run_selftests.py")], REPO, timeout=3600, env=java_env())
        cache["selftest_out"] = p.stdout
        return p.returncode == 0 and COUNTS.SELFTEST_RATIO in p.stdout, p.stdout[-600:]

    @step(["REQ-381e"], "스위트별 check 수 >= 부록 C 기준선, 실패 0")
    def _baseline():
        if "selftest_out" not in cache:
            return False, "run_selftests 출력 없음 (선행 단계 미실행)"
        probs = baseline_problems(parse_selftest_counts(cache["selftest_out"]))
        return not probs, "; ".join(probs)

    @step(["REQ-395b"], "common_lib·generate-dbjob-tests·run-dbjob-tests 스위트 통과 + SKIP 0 (SKIP 은 green 이 아니다)", needs_jdk=True)
    def _skip_zero():
        bad = []
        for suite in ("common_lib", "generate-dbjob-tests", "run-dbjob-tests"):
            q = sh([sys.executable, str(REPO / "tests" / "run_selftests.py"), "--skill", suite], REPO, timeout=1200, env=java_env())
            skips = skip_problems(q.stdout)
            if q.returncode != 0 or "1/1" not in q.stdout or skips:
                bad.append("%s rc=%s skips=%s\n%s" % (suite, q.returncode, skips, q.stdout[-400:]))
        return not bad, "\n".join(bad)

    @step(["REQ-381c"], "tree-sitter 없는 venv " + COUNTS.SELFTEST_RATIO, needs_jdk=True)
    def _venv():
        venv = Path(tempfile.mkdtemp(prefix="bbtg-e2e-d17-venv-"))
        try:
            v = sh([sys.executable, "-m", "venv", str(venv / "v")], REPO, timeout=300)
            py = venv / "v" / "bin" / "python"
            if v.returncode != 0 or not py.exists():
                return False, "venv 생성 실패: %s" % (v.stderr or v.stdout)[-300:]
            q = sh([str(py), str(REPO / "tests" / "run_selftests.py")], REPO, timeout=3600, env=java_env())
            return q.returncode == 0 and COUNTS.SELFTEST_RATIO in q.stdout, q.stdout[-600:]
        finally:
            shutil.rmtree(venv, ignore_errors=True)

    @step(["REQ-381d"], "compileall -q skills tests")
    def _compile():
        p = sh([sys.executable, "-m", "compileall", "-q", "skills", "tests"], REPO)
        return p.returncode == 0, (p.stdout + p.stderr)[-600:]

    @step(["REQ-303"], "lint.missing_targets(REPO) == [] (L5)")
    def _lint():
        p = sh([sys.executable, "-c", "import sys; sys.path.insert(0, 'skills'); from pathlib import Path; "
                "from common_lib.dbjob_adapters import lint; m = lint.missing_targets(Path('.')); print(m); sys.exit(0 if m == [] else 1)"], REPO)
        return p.returncode == 0, (p.stdout + p.stderr)[-400:]

    @step(["REQ-352e"], "shared_sut.py 추출 커밋이 run-dbjob-tests/cli.py 보다 먼저")
    def _extract_first():
        return check_extract_first()

    for name, args, reqs, prefix in (("listener", ["--case", "E2E-L1", "--case", "E2E-L3", "--case", "E2E-L12", "--case", "E2E-L13", "--case", "E2E-L19"], ["REQ-352d"], "bbtg-e2e-l-"),
                                     ("scheduled", ["--case", "E2E-S1", "--case", "E2E-S11", "--case", "E2E-S12"], ["REQ-339a"], "bbtg-e2e-s-"),
                                     ("batch", ["--case", "E2E-B8", "--case", "docs_check"], ["REQ-370e"], "bbtg-e2e-")):
        def run_sub(name=name, args=args, prefix=prefix):
            rid = uuid.uuid4().hex[:6]                                   # 하위 E2E 마다 명시적 RUN_ID — 세션 집합에 넣어 REQ-385 누수 점검 범위에 포함한다
            SESSION_RUN_IDS.add(rid)
            SESSION_PROJECTS.add(prefix + rid)
            DOCKER_USED["on"] = True
            env = {**os.environ, "BBTG_E2E_RUN_ID": rid}
            r = subprocess.run([sys.executable, str(REPO / "tests/e2e" / name / "run_e2e.py")] + args, cwd=str(REPO), capture_output=True, text=True, timeout=3600, env=env)
            return r.returncode == 0, "rc=%s run_id=%s\n%s" % (r.returncode, rid, r.stdout[-1500:])
        steps.append((reqs, "%s E2E %s" % (name, " ".join(a for a in args if a != "--case")), run_sub, True))
    return steps, cache


def case_d17():   # REQ-339a, 352c·d·e, 370e, 381, 395
    steps, cache = _d17_steps()
    for reqs, desc, fn, needs_jdk in steps:
        if needs_jdk and cache.get("jdk17") is False:                   # 진짜 선행 실패(JDK != 17)만 건너뛴다
            log(reqs, "E2E-D17", desc, "FAIL 선행 조건 실패(JDK 17 아님)로 미실행")
            continue
        try:
            ok, detail = fn()
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, "exception %s" % exc
        log(reqs, "E2E-D17", desc, "PASS" if ok else "FAIL " + str(detail))


STEPS = {"d1": case_d1, "d2a": case_d2a, "d2b": case_d2b, "d3": case_d3, "d4": case_d4, "d5": case_d5, "d6": case_d6, "d7": case_d7, "d8": case_d8,
         "d9a": case_d9a, "d9b": case_d9b, "d10": case_d10, "d11": case_d11, "d12": case_d12, "d13": case_d13, "d14": case_d14, "d16": case_d16,
         "d17": case_d17}
# 실행 순서(spec §10.3): D2a → D1 → D11 → D9① → D3(+D15) → D4 → D5 → D6 → D7 → D8 → D9② → D10 → D14 → D12 → D13 → D16 → D2b
ORDER = ["d2a", "d1", "d11", "d9a", "d3", "d4", "d5", "d6", "d7", "d8", "d9b", "d10", "d14", "d12", "d13", "d16", "d2b"]
CASE_IDS = {"E2E-D1": ["d1"], "E2E-D2": ["d2a", "d2b"], "E2E-D2a": ["d2a"], "E2E-D2b": ["d2b"], "E2E-D3": ["d3"], "E2E-D4": ["d4"], "E2E-D5": ["d5"],
            "E2E-D6": ["d6"], "E2E-D7": ["d7"], "E2E-D8": ["d8"], "E2E-D9": ["d9a", "d9b"], "E2E-D10": ["d10"], "E2E-D11": ["d11"], "E2E-D12": ["d12"],
            "E2E-D13": ["d13"], "E2E-D14": ["d14"], "E2E-D15": ["d3"], "E2E-D16": ["d16"], "docs_check": ["d16"], "E2E-D17": ["d17"]}
NO_WORKSPACE = {"d9a", "d11", "d16", "d17"}                 # 워크스페이스를 만들지 않는 단계
NEEDS_INFRA = {"d3", "d4", "d5", "d6", "d7", "d8", "d9b", "d12", "d13", "d14"}
NEEDS_DOCKER = NEEDS_INFRA | {"d2a", "d2b", "d10"}
NO_ROOT_RUN = {"d17"}
START = time.time()


def resolve_steps(case_ids):
    steps = []
    for c in case_ids:
        steps += CASE_IDS[c]
    uniq = sorted(set(steps), key=lambda s: (ORDER.index(s) if s in ORDER else 99, s))
    return uniq


def _on_sigterm(signum, frame):
    sys.exit(143)                                            # SystemExit 가 finally(teardown)를 거쳐 전파된다


def install_signal_handlers():
    """SIGTERM 으로 죽어도 finally/teardown 이 돌도록 한다 (SIGINT 는 KeyboardInterrupt 로 이미 그렇다)."""
    signal.signal(signal.SIGTERM, _on_sigterm)


def final_leak_check(ws, infra_alive):
    """REQ-385: 세션 RUN_ID 집합·기록한 compose 프로젝트만 본다. 세션 전 자원은 보지 않는다."""
    problems = []
    for rid in sorted(SESSION_RUN_IDS):
        try:
            left = leaked_containers(rid)
            if left:
                problems.append("containers[%s]=%s" % (rid, left))
                subprocess.run(["docker", "rm", "-f"] + left, capture_output=True)
        except (RuntimeError, OSError) as exc:
            problems.append("container check[%s] %s" % (rid, exc))
        if infra_alive and ws is not None:
            try:
                schemas = leaked_schemas(ws, rid)
                if schemas:
                    problems.append("schemas[%s]=%s" % (rid, schemas))
                    for s in schemas:
                        mysql(ws, "DROP DATABASE IF EXISTS `%s`" % s)
            except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
                problems.append("schema check[%s] %s" % (rid, exc))
    return problems


def project_leaks():
    """docker compose ls -a 에 남은 세션 프로젝트 (접두 일치 — 프로브 하위 프로젝트 포함)."""
    p = subprocess.run(["docker", "compose", "ls", "-a", "--format", "json"], capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError("docker compose ls 실패 rc=%s: %s" % (p.returncode, p.stderr.strip()[-300:]))
    names = [x.get("Name", "") for x in json.loads(p.stdout or "[]")]
    return [n for n in names if any(n.startswith(pr) for pr in SESSION_PROJECTS)]


def teardown(ws, keep):
    """모든 종료 경로: 스키마·컨테이너 누수 점검 → compose down -v --remove-orphans → 프로젝트 잔존 점검."""
    problems = []
    try:
        problems += final_leak_check(ws, INFRA["up"])
    except Exception as exc:  # noqa: BLE001
        problems.append("leak check %s" % exc)
    if ws is not None:
        subprocess.run(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"], cwd=str(ws), capture_output=True)
        INFRA["up"] = False
    try:                                                           # --regression(워크스페이스 없음)도 하위 E2E 의 세션 RUN_ID·프로젝트를 점검한다
        left = final_leak_check(ws, False)                         # down 이후 컨테이너 재확인
        problems += [x for x in left if x not in problems]
        plist = project_leaks() if SESSION_PROJECTS else []
        if plist:
            problems.append("compose projects=%s" % plist)
    except Exception as exc:  # noqa: BLE001
        problems.append("project check %s" % exc)
    if ws is not None and not keep:
        shutil.rmtree(ws, ignore_errors=True)
    log(["REQ-385"], "teardown", "누수 점검 (RUN_ID %s / compose %s): 컨테이너·프로젝트·스키마 0" % (sorted(SESSION_RUN_IDS), sorted(SESSION_PROJECTS)),
        "PASS" if not problems else "FAIL %s" % problems)


def main():
    global START
    install_signal_handlers()
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true", help="E2E-D1~D16 (D17 제외)")
    ap.add_argument("--regression", action="store_true", help="E2E-D17 빠른 회귀")
    ap.add_argument("--keep", action="store_true", help="스크래치 저장소 보존")
    ap.add_argument("--self-check", action="store_true", help="시각 회피(REQ-396)·선택자(G3) 등 순수 함수 단위 검사만 실행 (Docker 불필요)")
    a = ap.parse_args()
    if a.self_check:
        sys.exit(self_check())
    ids = list(a.case)
    if a.all:
        ids += ["E2E-D%d" % n for n in range(1, 17) if n != 15]          # D1~D16 (D15 는 D3 묶음 실행)
    if a.regression:
        ids.append("E2E-D17")
    if not ids:
        ap.error("--all, --regression, --case, --self-check 중 하나가 필요합니다")
    unknown = [c for c in ids if c not in CASE_IDS]
    if unknown:
        print("알 수 없는 케이스: %s" % unknown, file=sys.stderr)
        sys.exit(2)
    steps = resolve_steps(ids)
    if a.all or a.regression:
        apply_time_avoidance()
        START = time.time()                                  # 대기 시간은 REQ-386a 1500초 예산에 넣지 않는다
    need_docker = [s for s in steps if s in NEEDS_DOCKER]
    if need_docker and EXAMPLES.exists() and not docker_available():
        print("Docker 를 사용할 수 없습니다 (docker info 실패) — Docker 가 필요한 케이스를 실행할 수 없습니다: %s" % need_docker, file=sys.stderr)
        sys.exit(2)
    need_ws = [s for s in steps if s not in NO_WORKSPACE]
    ws = None
    try:
        if need_ws:
            if not EXAMPLES.exists():
                for s in need_ws:
                    log(["REQ-369a"], "E2E-" + s.upper(), "frozen artifacts examples/dbjob/ missing", "FAIL")
                steps = [s for s in steps if s in NO_WORKSPACE]
            else:
                ws = prepare_workspace()
                print("workspace:", ws, "RUN_ID:", RUN_ID, flush=True)
        for s in steps:
            t0 = time.time()
            label = "E2E-D" + s[1:]
            try:
                if s in NEEDS_INFRA:
                    infra_up(ws)
                STEPS[s]() if s in NO_ROOT_RUN else STEPS[s](ws)
            except Exception as exc:  # noqa: BLE001
                log(["?"], label, "exception", "FAIL %s" % exc)
            CASE_TIMES[s] = time.time() - t0
            budget = CASE_BUDGET.get(s)
            log(["REQ-386"], label, "elapsed %.0fs%s" % (CASE_TIMES[s], " (budget %ds)" % budget if budget else ""), "INFO")
    finally:
        if ws is not None or DOCKER_USED["on"]:
            teardown(ws, a.keep)
        elapsed = time.time() - START
        if a.all:
            table = ", ".join("%s %.0f/%s" % (k.upper(), CASE_TIMES[k], CASE_BUDGET.get(k, "-")) for k in ORDER if k in CASE_TIMES)
            log(["REQ-386"], "E2E-ALL", "total elapsed %.0fs (limit %ds, 개정 상한 %ds); 케이스별 실측/예산: %s" % (elapsed, BUDGET, REVISION_CAP, table),
                "PASS" if elapsed <= BUDGET else "FAIL")
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("dbjob-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    sys.exit(1 if any(not RED.ok_status(r["status"]) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
