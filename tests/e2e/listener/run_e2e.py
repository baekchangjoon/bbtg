#!/usr/bin/env python3
"""리스너(Kafka/RabbitMQ) 블랙박스 지원 E2E 수용 테스트 (요구사항명세 §E2E 색인, spec §9.3 E2E-L1~L19).

Docker + JDK17 + Maven 이 있는 로컬에서 실행한다. 이 스크립트가 compose 인프라(db wiremock kafka rabbitmq)를
직접 올리고 모든 종료 경로에서 `down -v --remove-orphans` 로 내린다. 실행기(run-listener-tests)는 인프라를
소유하지 않으므로 항상 --keep-infra 로 호출한다.
각 단언은 `REQ-ID: 케이스 설명 ... PASS|FAIL` 형식으로 출력한다 (REQ-ID 는 하위 기준 단위, 예: REQ-219b).
외부 루프 테스트이므로 구현 전에는 FAIL(red)이 정상이다 — 단언을 약화하지 않는다.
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
import threading
import time
import uuid
import xml.etree.ElementTree
from datetime import datetime
from typing import Collection
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO / "tests"))
import expected_counts as COUNTS  # noqa: E402  — 수치 단일 출처 (4b Task 21)
import expected_red as RED  # noqa: E402  — 기대 red 매니페스트 (4d R-19)
LABEL_L16_RUN_TESTS = "run_tests " + COUNTS.HARNESS_RATIO
# 4d R-19: 이 하네스가 남기는 라벨 중 tests/expected_red.py 가 키로 쓸 수 있는 것 (렌더된 "<case>: <msg>" 그대로 — variants --self-check 가 정확히 대조)
RED_LABELS = {"E2E-L16: " + LABEL_L16_RUN_TESTS}
SKILLS = REPO / "skills"
FIXTURE = REPO / "tests" / "springboot-listener"
STATIC_FIXTURE = REPO / "tests" / "validate-fixtures" / "listener-static"
EXAMPLES = REPO / "examples" / "listener"
RUN_ID = os.environ.get("BBTG_E2E_RUN_ID") or uuid.uuid4().hex[:6]
COMPOSE_PROJECT = "bbtg-e2e-l-" + RUN_ID
COMPOSE_FILE = "docker/docker-compose.yml"
DB_URL = "jdbc:mysql://localhost:13307/orderdb?connectionTimeZone=UTC"
ADMIN_USER, ADMIN_PASS = "root", "root_pass"
KAFKA = "localhost:19092"
RABBIT = "amqp://guest:guest@localhost:5673"
RABBIT_MGMT = "http://localhost:15673"
WIREMOCK = "http://localhost:9091"
BASE_PACKAGE = "com.example.order"
READY_GATE_MSG = "준비 게이트 시한 초과"                    # run-listener-tests 가 --ready-timeout 초과 시 출력할 정본 문구 (REQ-232c)
BB = "src/test/java/com/example/order/blackbox/"
INFRA_SERVICES = ["db", "wiremock", "kafka", "rabbitmq"]
JAVA_HOME_CANDIDATE = "/Users/changjoonbaek/Library/Java/JavaVirtualMachines/corretto-17.0.18/Contents/Home"
RESULTS = []

# (batch-map stem, 테스트 클래스 접두(Pascal), 커버리지 대상 클래스)
LISTENERS = (
    ("order-event-listener-on-order-created", "OrderEventListenerOnOrderCreated", "OrderEventListener"),
    ("payment-listener-on-payment", "PaymentListenerOnPayment", "PaymentListener,PartnerClient"),
    ("inventory-listener-on-stock", "InventoryListenerOnStock", "InventoryListener"),
    ("stats-listener-on-page-view", "StatsListenerOnPageView", "StatsListener"),
    ("tally-listener-on-tally", "TallyListenerOnTally", "TallyListener"),
    ("audit-listener-on-audit", "AuditListenerOnAudit", "AuditListener"),
    ("coupon-listener-on-coupon", "CouponListenerOnCoupon", "CouponListener"),
)
SUFFIX = "ListenerBlackBoxTest"
ORDER, PAYMENT, INVENTORY, STATS, TALLY, AUDIT, COUPON = [p + SUFFIX for _, p, _ in LISTENERS]
OUTBOX_SCHEDULED = "OutboxPublisherPublishScheduledBlackBoxTest"
SUPPORT_CLASSES = ("ListenerEnv", "KafkaProbe", "RabbitProbe", "ListenerLauncher", "BatchLauncher", "Db", "SchemaDb",
                   "TestSchema", "MiniJson", "WireMockStubs")
DIAGNOSTICS = ("SlowListenerBarrierDiagnosticTest", "SlowRabbitBarrierDiagnosticTest", "LeakTopicDiagnosticTest",
               "UnroutableDiagnosticTest", "KafkaMissDiagnosticTest")
RABBIT_PARALLEL = [INVENTORY] + [INVENTORY + "Copy%d" % i for i in (1, 2, 3)]


TOTAL_LIMIT = 2700                                       # REQ-268(a) 총 소요 상한 (2026-10-21 개정 2400 → 2700, 3a 요구사항명세 변경 이력)
TIMES = {}                                                # 진단용 단계별 소요(초) — 판정에 쓰지 않는다


def timing(label, seconds):
    """진단 전용 INFO 줄. RESULTS 에 넣지 않으므로 종료 코드·판정에 영향이 없다."""
    TIMES[label] = TIMES.get(label, 0.0) + seconds
    print("[TIMING] %s elapsed %.0fs" % (label, seconds), flush=True)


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
    ws = Path(tempfile.gettempdir()) / ("bbtg-e2e-l-" + RUN_ID)
    if ws.exists():
        shutil.rmtree(ws)
    shutil.copytree(FIXTURE, ws, ignore=shutil.ignore_patterns("target", ".bbtg"))
    for sub in ("docker", "src/test", ".bbtg"):
        src = EXAMPLES / sub
        if src.exists():
            shutil.copytree(src, ws / sub, dirs_exist_ok=True)
    if (EXAMPLES / "pom.xml").exists():
        shutil.copy2(EXAMPLES / "pom.xml", ws / "pom.xml")
    # 실행마다 다시 쓰이는 산출물은 추적하지 않는다 (2차 E2E 와 같은 이유)
    (ws / ".gitignore").write_text("target/\ndocker/jacoco-*\ndocker/batch-output/\n"
                                   ".bbtg/artifacts/batch-runs/\n.bbtg/artifacts/coverage/\n.bbtg/artifacts/mutation/\n.bbtg/artifacts/e2e/\n"
                                   ".bbtg/artifacts/test-env/\n.e2e-*.log\n",
                                   encoding="utf-8")
    g = ["git", "-c", "user.email=e2e@bbtg", "-c", "user.name=bbtg-e2e"]
    sh(g + ["init", "-q"], ws, check=True)
    sh(g + ["add", "-A"], ws, check=True)
    sh(g + ["commit", "-q", "-m", "fixture + frozen artifacts"], ws, check=True)
    # SUT jar 는 소스가 바뀌지 않는 한 같으므로 1회만 만든다 (러너는 --skip-package; 뮤테이션은 --build-cmd 로 다시 패키징)
    sh(["mvn", "-q", "-B", "-DskipTests", "package"], ws, timeout=1200, env=java_env(), check=True)
    return ws


def compose(ws, *args, timeout=600):
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT] + list(args), ws, timeout=timeout)


def infra_up(ws):
    p = compose(ws, "up", "-d", "--wait", *INFRA_SERVICES, timeout=900)
    if p.returncode != 0:
        raise RuntimeError("infra up 실패 rc=%s: %s" % (p.returncode, (p.stderr or p.stdout)[-1500:]))


def infra_down(ws):
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"], ws, timeout=300)


def runner_cmd(ws, classes, extra=(), runner="run-listener-tests"):
    return [sys.executable, str(SKILLS / runner / "cli.py"),
            "--project-dir", ".", "--docker-compose", COMPOSE_FILE, "--project-name", COMPOSE_PROJECT,
            "--test-classes", classes, "--base-package", BASE_PACKAGE,
            "--db-url", DB_URL, "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS,
            "--kafka-bootstrap", KAFKA, "--rabbit-url", RABBIT, "--rabbit-mgmt-url", RABBIT_MGMT, "--wiremock-url", WIREMOCK,
            "--run-id", RUN_ID, "--keep-infra", "--skip-package"] + list(extra)    # 패키징은 prepare_workspace 가 1회 (소요 시간 REQ-268) — 이미지는 매번 빌드


def run_listener_tests(ws, classes, extra=(), timeout=3600):
    return sh(runner_cmd(ws, classes, extra), ws, timeout=timeout, env=java_env())


def run_scheduled_job(ws, classes, extra=()):
    cmd = [sys.executable, str(SKILLS / "run-scheduled-job" / "cli.py"),
           "--project-dir", ".", "--docker-compose", COMPOSE_FILE, "--project-name", COMPOSE_PROJECT,
           "--test-classes", classes, "--base-package", BASE_PACKAGE, "--db-url", DB_URL,
           "--db-user", "order_user", "--db-password", "order_pass",
           "--db-admin-user", ADMIN_USER, "--db-admin-password", ADMIN_PASS, "--wiremock-url", WIREMOCK, "--run-id", RUN_ID,
           "--extra-sys-prop", "test.kafka.bootstrap=" + KAFKA, "--extra-sys-prop", "test.broker.url=" + RABBIT,
           "--extra-sys-prop", "test.rabbit.mgmt-url=" + RABBIT_MGMT] + list(extra)
    return sh(cmd, ws, timeout=3600, env=java_env())


# ---------------------------------------------------------------- 관측 헬퍼

def leaked_containers():
    p = sh(["docker", "ps", "-aq", "--filter", "label=bbtg.run=" + RUN_ID], REPO)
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


def leaked_schemas(ws):
    return mysql(ws, "SHOW DATABASES LIKE 'orderdb\\_T%s%%'" % RUN_ID).stdout.split()


def registry_residual(ws):
    f = ws / ".bbtg/artifacts/batch-runs" / RUN_ID / "schemas.txt"
    live = set()
    for line in (f.read_text().splitlines() if f.exists() else []):
        (live.add if line.startswith("+") else live.discard)(line[1:])
    return live


def kafka_exec(ws, tool, args, input_text=None, timeout=180):
    return sh(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT, "exec", "-T", "kafka",
               "/opt/kafka/bin/" + tool, "--bootstrap-server", "localhost:9092"] + list(args), ws, timeout=timeout, input_text=input_text)


def kafka_topics(ws):
    p = kafka_exec(ws, "kafka-topics.sh", ["--list"])
    if p.returncode != 0:
        raise RuntimeError("kafka-topics --list 실패: %s" % (p.stderr or p.stdout)[-500:])
    return p.stdout.split()


def kafka_groups(ws):
    p = kafka_exec(ws, "kafka-consumer-groups.sh", ["--list"])
    if p.returncode != 0:
        raise RuntimeError("kafka-consumer-groups --list 실패: %s" % (p.stderr or p.stdout)[-500:])
    return p.stdout.split()


def kafka_group_members(ws, group):
    """`--describe --group g --members` 의 데이터 행 수 (헤더·빈 줄·안내문 제외)."""
    p = kafka_exec(ws, "kafka-consumer-groups.sh", ["--describe", "--group", group, "--members"])
    if p.returncode != 0 and "does not exist" not in (p.stdout + p.stderr):     # group 부재(기동 전/종료 후)만 0 으로 본다
        raise RuntimeError("kafka-consumer-groups --describe 실패 rc=%s: %s" % (p.returncode, (p.stderr or p.stdout)[-500:]))
    rows = [ln.split() for ln in p.stdout.splitlines() if ln.strip()]
    return len([r for r in rows if r[0] == group])


def rabbit_queues():
    p = subprocess.run(["curl", "-su", "guest:guest", RABBIT_MGMT + "/api/queues"], capture_output=True, text=True, timeout=60)
    if p.returncode != 0:
        raise RuntimeError("rabbit management 조회 실패 rc=%s" % p.returncode)
    return json.loads(p.stdout or "[]")


def broker_leaks(ws):
    """이 run 의 `.T<runId>` 토픽·group·큐, `bbtg-probe-T<runId>` 큐."""
    mark = ".T" + RUN_ID
    leaks = ["topic:" + t for t in kafka_topics(ws) if mark in t]
    leaks += ["group:" + g for g in kafka_groups(ws) if mark in g]
    leaks += ["queue:" + q["name"] for q in rabbit_queues() if mark in q["name"] or ("bbtg-probe-T" + RUN_ID) in q["name"]]
    return leaks


# run 디렉터리의 run record 가 아닌 메타 파일 — summary.json(집계), shared.json(run-listener-tests 공유 SUT 메타: 컨테이너·스키마·shared_ready_seconds)
RUN_META = frozenset({"summary.json", "shared.json"})


def record_names(ws):
    d = ws / ".bbtg" / "artifacts" / "batch-runs" / RUN_ID
    return {f.name for f in d.glob("*.json") if f.name not in RUN_META}


def run_records(ws, exclude: Collection[str] = frozenset()):
    """run record 목록. exclude(호출 전 스냅샷)에 있던 파일은 제외해 이 호출이 만든 기록만 본다."""
    d = ws / ".bbtg" / "artifacts" / "batch-runs" / RUN_ID
    return [json.loads(f.read_text()) for f in sorted(d.glob("*.json")) if f.name not in RUN_META and f.name not in exclude]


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


INFRA = {"up": False}                                    # 이 스크립트의 compose 인프라 상태 (L16 이 포트 확보를 위해 내릴 수 있다)


def shared_sut_running():
    p = sh(["docker", "ps", "-q", "--filter", "label=bbtg.run=" + RUN_ID, "--filter", "name=^bbtg-%s-listener$" % RUN_ID, "--filter", "status=running"], REPO)
    if p.returncode != 0:
        raise RuntimeError("docker ps 실패 rc=%s" % p.returncode)
    return bool(p.stdout.split())


def run_summary(ws):
    f = ws / ".bbtg" / "artifacts" / "batch-runs" / RUN_ID / "summary.json"
    return json.loads(f.read_text()) if f.exists() else {}


def _ts(s):
    """ISO-8601 → datetime (Instant.toString() 은 밀리초가 0 이면 .000 을 생략하므로 문자열 비교는 틀린다)."""
    s = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], s.replace("Z", "+00:00"))     # Python 3.9 은 소수부 3/6자리만 받는다 (나노초 절삭)
    return datetime.fromisoformat(s)


def surefire_counts(out):
    # 마지막 매치 = surefire "Results:" 집계 줄 (병렬 실행 시 클래스별 줄은 순서·건수가 섞여 첫 매치는 집계가 아니다)
    ms = re.findall(r"Tests run: (\d+), Failures: (\d+), Errors: (\d+)", out)
    return (int(ms[-1][0]), int(ms[-1][1]) + int(ms[-1][2])) if ms else (0, -1)


def surefire_skipped(out):
    ms = re.findall(r"Skipped: (\d+)", out)
    return int(ms[-1]) if ms else -1


_RANK = {"pass": 0, "skipped": 1, "error": 2, "fail": 3}         # 같은 이름이 여러 번 보이면 가장 나쁜 결과 (fail > error > skipped > pass)


def select_results(report_dir, cls, since=None):
    """surefire XML 들에서 클래스 하나의 [(메서드명, pass|skipped|error|fail)] (순수 함수, --self-check 대상).
    - 병렬(클래스 동시) 실행에서는 surefire 가 다른 클래스의 testcase 를 엉뚱한 TEST-<클래스>.xml 에 섞어 쓰므로
      파일 이름이 아니라 testcase 의 classname 으로 고른다.
    - since(epoch 초)가 있으면 그 시각 이후 수정된 파일만 읽는다 (이전 호출이 남긴 리포트 배제).
    - 같은 메서드명이 여러 번 나오면 가장 나쁜 결과로 합친다."""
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
    """실행기 호출 직전에 surefire 리포트를 지운다 — 이전 케이스(L2 등)의 같은 클래스 리포트로 판정하지 않도록."""
    shutil.rmtree(ws / "target" / "surefire-reports", ignore_errors=True)
    return time.time() - 1                                           # mtime 해상도 여유


SHARED_BUNDLE = (ORDER, PAYMENT, INVENTORY, COUPON)
BUNDLE_MIN_TESTS = {ORDER: 5, PAYMENT: 5, INVENTORY: 3, COUPON: 3}  # 고정 산출물 실측 케이스 수
_BUNDLE = {}
ALL_MODE = {"on": False}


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


def class_view(ws, cls):
    """(그 클래스 결과가 전부 pass 이고 1건 이상, 결과 목록, 출력). 단독 케이스는 그 클래스만 실행한다.
    --all(또는 --bundle) 이면 L3·L4·L5·L17 의 공유 모드 4클래스를 실행기 1회로 함께 돌리고 클래스별 surefire 결과로 판정한다 (REQ-268).
    두 경로 모두 호출 직전에 리포트를 지우고 호출 시각 이후 파일만 읽는다."""
    if ALL_MODE["on"] and cls in SHARED_BUNDLE:
        if not _BUNDLE:
            since = clear_reports(ws)
            p = run_listener_tests(ws, ",".join(SHARED_BUNDLE), ["--no-coverage"])
            out = p.stdout + p.stderr
            results = {c: class_results(ws, c, since) for c in SHARED_BUNDLE}
            _BUNDLE.update(out=out, rc=p.returncode, results=results, problems=bundle_problems(p.returncode, out, results, BUNDLE_MIN_TESTS))
        res, out = _BUNDLE["results"][cls], _BUNDLE["out"]
        if _BUNDLE["problems"]:                                          # 묶음 결과를 신뢰할 수 없으면 모든 클래스 FAIL
            return False, res, "bundle problems=%s\n%s" % (_BUNDLE["problems"], out)
    else:
        since = clear_reports(ws)
        p = run_listener_tests(ws, cls, ["--no-coverage"])
        res, out = class_results(ws, cls, since), p.stdout + p.stderr
        if p.returncode != 0:                                            # 단독 실행은 그 클래스뿐 — rc != 0 이면 green 이 아니다
            return False, res, out
    return bool(res) and all(x == "pass" for _, x in res), res, out


def self_check():
    """--self-check: select_results·bundle_problems 순수 함수 단위 검사 (Docker 불필요). 실패 시 exit 1."""
    import tempfile as _tf
    d = Path(_tf.mkdtemp(prefix="bbtg-e2e-l-selfcheck-"))
    pkg = "com.example.order.blackbox."
    try:
        def tc(cls, name, kind=None):
            inner = {"fail": "<failure message='x'/>", "error": "<error message='y'/>", "skipped": "<skipped/>"}.get(kind, "")
            return "<testcase name='%s' classname='%s%s'>%s</testcase>" % (name, pkg, cls, inner)
        # 병렬 섞임: A 의 리포트 파일에 B 의 testcase, 같은 이름 중복(pass·fail)
        (d / ("TEST-%sA.xml" % pkg)).write_text("<testsuite>%s%s%s</testsuite>" % (tc("A", "m1"), tc("B", "n1", "fail"), tc("A", "m2", "skipped")))
        (d / ("TEST-%sB.xml" % pkg)).write_text("<testsuite>%s%s%s</testsuite>" % (tc("B", "n1"), tc("A", "m1", "error"), tc("B", "n2")))
        old = d / ("TEST-%sC.xml" % pkg)
        old.write_text("<testsuite>%s</testsuite>" % tc("C", "k1"))
        import os as _os
        _os.utime(old, (time.time() - 3600, time.time() - 3600))
        checks = [
            ("classname 기준 선택 + worst merge (A)", select_results(d, "A"), [("m1", "error"), ("m2", "skipped")]),
            ("classname 기준 선택 + worst merge (B)", select_results(d, "B"), [("n1", "fail"), ("n2", "pass")]),
            ("since 이전 파일 배제", select_results(d, "C", since=time.time() - 60), []),
            ("since 없으면 포함", select_results(d, "C"), [("k1", "pass")]),
        ]
        ok_res = {"A": [("m1", "pass")], "B": [("n1", "pass"), ("n2", "pass")]}
        mins = {"A": 1, "B": 2}
        agg0 = "[INFO] Tests run: 3, Failures: 0, Errors: 0, Skipped: 0\n"
        agg1 = "[ERROR] Tests run: 3, Failures: 1, Errors: 0, Skipped: 0\n"
        checks += [
            ("rc 0 일관 → 문제 없음", bundle_problems(0, agg0, ok_res, mins), []),
            ("rc 1 + 실패가 XML 과 집계에 같은 수 → 문제 없음", bundle_problems(1, agg1, {"A": [("m1", "fail")], "B": ok_res["B"]}, mins), []),
            ("rc 1 + 클래스 미실행(테스트 수 부족) → 문제", bool(bundle_problems(1, agg1, {"A": [("m1", "fail")], "B": []}, mins)), True),
            ("rc 1 + XML 은 전부 pass(낡은 리포트) → 집계 불일치 문제", bool(bundle_problems(1, agg1, ok_res, mins)), True),
            ("rc 1 + 집계 줄 없음(컴파일 실패) → 문제", bool(bundle_problems(1, "BUILD FAILURE", ok_res, mins)), True),
            ("rc 4(누수) → 문제", bool(bundle_problems(4, agg0, ok_res, mins)), True),
        ]
        import importlib.util as _iu
        sched_cmd, batch_cmd = nested_commands()
        checks += [
            ("L16 하위 scheduled 명령에 --skip-unit", "--skip-unit" in sched_cmd, True),
            ("L16 하위 batch 명령에 --skip-unit", "--skip-unit" in batch_cmd, True),
            ("L16 하위 scheduled 케이스 S1·S11·S12 유지", [sched_cmd[i + 1] for i, x in enumerate(sched_cmd) if x == "--case"], ["E2E-S1", "E2E-S11", "E2E-S12"]),
            ("L16 하위 batch 케이스 B8·docs_check 유지", [batch_cmd[i + 1] for i, x in enumerate(batch_cmd) if x == "--case"], ["E2E-B8", "docs_check"]),
        ]
        for label, rel in (("batch", "tests/e2e/batch/run_e2e.py"), ("scheduled", "tests/e2e/scheduled/run_e2e.py")):
            spec = _iu.spec_from_file_location("nested_" + label, str(REPO / rel))
            mod = _iu.module_from_spec(spec)
            spec.loader.exec_module(mod)
            skip_flat = " ".join(" ".join(c) for c in mod.regression_commands(True))
            checks += [
                ("%s --skip-unit: run_tests·run_selftests 미호출" % label, "run_tests.py" in skip_flat or "run_selftests.py" in skip_flat, False),
                ("%s --skip-unit: compileall 유지" % label, "compileall" in skip_flat, True),
                ("%s 기본: 단위 회귀 포함" % label, len(mod.regression_commands(False)), 3),
            ]
        bad = [(n, a, e) for n, a, e in checks if a != e]
        for n, a, e in checks:
            print("self-check: %s ... %s" % (n, "PASS" if a == e else "FAIL actual=%r expected=%r" % (a, e)))
        print("self-check: %d/%d passed" % (len(checks) - len(bad), len(checks)))
        return 0 if not bad else 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def view_prefixes(res, prefixes):
    ok, bad = [], []
    for pre in prefixes:
        r = [x for n, x in res if n.startswith(pre)]
        (ok if r and all(x == "pass" for x in r) else bad).append(pre)
    return ok, bad


def kebab(pascal):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", pascal).lower()


def _read(rel):
    p = REPO / rel
    return p.read_text(encoding="utf-8") if p.exists() else ""


class Sampler(threading.Thread):
    """1초 간격으로 fn() 표본을 뜬다. 표본 실패는 None 으로 기록한다."""

    def __init__(self, fn, running_fn=None):
        super().__init__(daemon=True)
        self.fn, self.running_fn, self.samples, self._stop_evt = fn, running_fn, [], threading.Event()

    def run(self):
        while not self._stop_evt.is_set():
            try:
                if self.running_fn:                                           # 한 틱에 멤버 수 + 컨테이너 상태를 연속 호출하고 시각 하나로 기록
                    ts = time.time()
                    self.samples.append((self.fn(), self.running_fn(), ts))
                else:
                    self.samples.append(self.fn())
            except Exception:  # noqa: BLE001
                self.samples.append(None)                                     # 표본 실패 = None (판정에서 FAIL)
            self._stop_evt.wait(1.0)

    def finish(self):
        self._stop_evt.set()
        self.join(timeout=30)
        return self.samples


# ---------------------------------------------------------------- cases

def case_l1(ws):   # REQ-256
    expected = [BB + c + ".java" for c in [ORDER, PAYMENT, INVENTORY, STATS, TALLY, AUDIT, COUPON, OUTBOX_SCHEDULED]
                + list(SUPPORT_CLASSES) + list(DIAGNOSTICS) + [INVENTORY + "Copy%d" % i for i in (1, 2, 3)]]
    expected += [COMPOSE_FILE, "docker/bbtg-override/override.jar", ".bbtg/artifacts/test-env/listener-startup.json"]
    expected += [".bbtg/artifacts/batch-map/%s.json" % stem for stem, _, _ in LISTENERS]
    missing = [e for e in expected if not (ws / e).exists()]
    if missing:
        return log(["REQ-256a"], "E2E-L1", "frozen artifacts present", "FAIL missing=%s" % missing)
    absolute = sh(["grep", "-rln", "/Users/", str(ws / "src/test"), str(ws / "docker"), str(ws / ".bbtg")], ws).stdout.strip()
    log(["REQ-256a"], "E2E-L1", "frozen artifacts present; no absolute paths", "PASS" if not absolute else "FAIL abs=%s" % absolute)
    bad = []
    for stem, pascal, _ in LISTENERS:
        p = sh([sys.executable, str(SKILLS / "check-test-code/cli.py"), "--profile", "listener",
                "--batch-map", str(ws / ".bbtg/artifacts/batch-map" / (stem + ".json")),
                "--java-file", str(ws / (BB + pascal + SUFFIX + ".java")), "--wiremock-dir", str(ws / "src/test/resources/wiremock"),
                "--sql-dir", str(ws / "src/test/resources/sql"), "--internal-package", BASE_PACKAGE], ws)
        if p.returncode != 0:
            bad.append("%s rc=%s\n%s" % (pascal, p.returncode, p.stdout[-800:]))
    log(["REQ-256b"], "E2E-L1", "check-test-code --profile listener exit 0 for %d classes" % len(LISTENERS), "PASS" if not bad else "FAIL\n" + "\n".join(bad))
    c = sh(["mvn", "-q", "-B", "test-compile"], ws, timeout=1200, env=java_env())
    log(["REQ-256c"], "E2E-L1", "support classes compile on fixture classpath", "PASS" if c.returncode == 0 else "FAIL\n" + (c.stdout + c.stderr)[-1500:])


def mutation_verdict(ws):
    """assess-mutation run (OrderEventListener.onOrderCreated) — 구조화된 verdict 필드를 파싱한다 (1차 E2E-B6 와 같은 호출 형태)."""
    test_cmd = " ".join(shlex.quote(c) for c in runner_cmd(ws, ORDER, ["--no-coverage"]))
    p = sh([sys.executable, str(SKILLS / "assess-mutation" / "cli.py"), "run",
            "--file", "src/main/java/com/example/order/listener/OrderEventListener.java", "--method", "onOrderCreated", "--max-mutants", "8",
            # 등가 뮤턴트 제외: @Transactional(L19) 제거는 관측 불가 — 쓰기는 upsert 1문장이고 그 뒤에 예외가 없어 롤백할 것이 없다
            # (KafkaTransactionManager 도 없음). assess-mutation 의 --exclude 는 등가 뮤턴트 제외용이다 (Task 11 실측: 유일한 생존 최고위험 뮤턴트)
            "--exclude", "REMOVE_ANNOTATION:19",
            "--build-cmd", "mvn -q -DskipTests package",
            "--restart-cmd", "docker compose -f %s -p %s build listener listener-isolated" % (COMPOSE_FILE, COMPOSE_PROJECT),
            "--test-cmd", test_cmd, "--work-dir", "."], ws, timeout=3600, env=java_env())
    out = p.stdout + p.stderr
    verdict = re.search(r"verdict[\"']?\s*[:=]\s*[\"']?(PASS|FAIL|UNDETERMINED)", out)
    executed = re.search(r"mutants_executed[\"']?\s*[:=]\s*(\d+)", out)
    clean = sh(["git", "status", "--porcelain", "--", "src/main"], ws).stdout.strip() == ""        # 소스 복원만 본다 (재생성 산출물은 무시)
    return p, out, (verdict.group(1) if verdict else None), (int(executed.group(1)) if executed else 0), clean


def case_l2(ws):   # REQ-231, 235e, 266a~c
    # pre-step: 신선한 기동 프로브 — 고정 산출물의 기존 값을 재사용하지 않는다
    startup_f = ws / ".bbtg/artifacts/test-env/listener-startup.json"
    startup_f.unlink(missing_ok=True)
    pre = run_listener_tests(ws, ORDER, ["--build-override", "--probe-startup"])
    startup = {}
    if startup_f.exists():
        try:
            startup = json.loads(startup_f.read_text())
        except ValueError:
            startup = {}
    keys = ("injection_ok", "isolation_ok", "shared_ready_seconds", "isolated_ready_seconds", "grant_ok", "recommended_allowance_seconds")
    log(["REQ-235e"], "E2E-L2", "fresh --probe-startup: listener-startup.json 6 fields, isolation_ok true",
        "PASS" if pre.returncode == 0 and all(k in startup for k in keys) and startup.get("isolation_ok") is True
        else "FAIL rc=%s startup=%s\n%s" % (pre.returncode, startup, (pre.stdout + pre.stderr)[-1200:]))
    classes = ",".join(c for c in (p + SUFFIX for _, p, _ in LISTENERS))
    p = run_listener_tests(ws, classes)
    out = p.stdout + p.stderr
    n, bad = surefire_counts(out)
    log(["REQ-266a", "REQ-231"], "E2E-L2", "all non-diagnostic listeners green, tests>=20", "PASS" if p.returncode == 0 and bad == 0 and n >= 20 else "FAIL rc=%s run=%s bad=%s\n%s" % (p.returncode, n, bad, out[-2500:]))
    bad_cov = []
    for stem, _, targets in LISTENERS:
        q = sh([sys.executable, str(SKILLS / "assess-coverage/cli.py"), "--classes", targets,
                "--dependency-map", ".bbtg/artifacts/dependency-map/%s.md" % stem], ws)
        if not (q.returncode == 0 and re.search(r"Overall: (\d+)/\1 PASS, 0/\1 FAIL", q.stdout)):
            bad_cov.append("%s rc=%s\n%s" % (stem, q.returncode, q.stdout[-600:]))
    log(["REQ-266b"], "E2E-L2", "assess-coverage >=70%% PASS (%d entries)" % len(LISTENERS), "PASS" if not bad_cov else "FAIL\n" + "\n".join(bad_cov))
    mp, mout, verdict, executed, clean = mutation_verdict(ws)
    log(["REQ-266c"], "E2E-L2", "assess-mutation OrderEventListener.onOrderCreated verdict=%s mutants_executed=%d source restored=%s" % (verdict, executed, clean),
        "PASS" if verdict == "PASS" and executed > 0 and clean else "FAIL rc=%s\n%s" % (mp.returncode, mout[-1500:]))


def case_l3(ws):   # REQ-219b, 221d, 258
    green, res, out = class_view(ws, ORDER)
    ok, bad = view_prefixes(res, ["happyPath", "invalidPayload", "poisonMessage", "duplicateDelivery"])
    log(["REQ-258"], "E2E-L3", "happy/invalid->DLT/poison->DLT/duplicate green", "PASS" if green and not bad else "FAIL bad=%s res=%s\n%s" % (bad, res, out[-1500:]))
    log(["REQ-219b"], "E2E-L3", "send returns Sent{topic,partition,offset} (happyPath green)", "PASS" if "happyPath" in ok else "FAIL")
    log(["REQ-221d"], "E2E-L3", "DLT recordsWithTid receives tid-header record (invalidPayload green)", "PASS" if "invalidPayload" in ok else "FAIL")


def case_l4(ws):   # REQ-221b, 259
    green, res, out = class_view(ws, PAYMENT)
    ok, bad = view_prefixes(res, ["retryThenDlt", "retryRecovers", "reply"])
    log(["REQ-259"], "E2E-L4", "retryThenDlt(requests=3)/retryRecovers(requests=2)/reply green", "PASS" if green and not bad else "FAIL bad=%s res=%s\n%s" % (bad, res, out[-1500:]))
    log(["REQ-221b"], "E2E-L4", "subscribe creates missing reply topic from offset 0 (reply green)", "PASS" if "reply" in ok else "FAIL")


def case_l5(ws):   # REQ-224a, 224c, 260
    green, res, out = class_view(ws, INVENTORY)
    ok, bad = view_prefixes(res, ["happyPath", "invalidPayload"])
    log(["REQ-260"], "E2E-L5", "rabbit exchange+routing key publish happy / invalid->DLQ green", "PASS" if green and not bad else "FAIL bad=%s res=%s\n%s" % (bad, res, out[-1500:]))
    log(["REQ-224a"], "E2E-L5", "temporary bound queue receives output (happyPath green)", "PASS" if "happyPath" in ok else "FAIL")
    log(["REQ-224c"], "E2E-L5", "DLQ route subscribe receives tid header (invalidPayload green)", "PASS" if "invalidPayload" in ok else "FAIL")


def judge_member_samples(samples, windows):
    """공유 SUT 수명(실행기 호출)마다 준비 구간 = 첫 표본 == 1 ~ 마지막 표본 == 1.
    구간 안은 전부 정확히 1, 구간 밖(호출 사이·기동/종료 중)은 0 만, 어디서도 2 이상 금지, 호출마다 1 표본 이상, None 표본 = 실패."""
    problems = []
    if any(smp is None for smp in samples):
        problems.append("failed samples=%d" % sum(smp is None for smp in samples))
    good = [smp for smp in samples if smp is not None]
    if any(m >= 2 for m, _, _ in good):
        problems.append("members>=2 observed")
    for i, (t0, t1) in enumerate(windows):
        inv = [(m, t) for m, _, t in good if t0 <= t <= t1]
        ones = [t for m, t in inv if m == 1]
        if not ones:
            problems.append("invocation %d: no sample == 1" % (i + 1))
            continue
        lo, hi = min(ones), max(ones)
        if any(m != 1 for m, t in inv if lo <= t <= hi):
            problems.append("invocation %d: non-1 sample inside ready window" % (i + 1))
        if any(m != 0 for m, t in inv if t < lo or t > hi):
            problems.append("invocation %d: non-0 sample outside ready window" % (i + 1))
    covered = [smp for smp in good if not any(t0 <= smp[2] <= t1 for t0, t1 in windows)]
    if any(m != 0 for m, _, _ in covered):
        problems.append("non-0 sample between invocations")
    return problems


def case_l6(ws):   # REQ-226, 227c, 228d, 229b, 261
    sampler = Sampler(lambda: kafka_group_members(ws, "stats-svc"), shared_sut_running)
    sampler.start()
    outs, rcs, windows = [], [], []
    try:
        for i in range(3):
            t0 = time.time()
            # 공유 모드 클래스(ORDER)를 함께 넣어야 이 호출에 공유 SUT(stats-svc 멤버 1)가 뜬다 — 폴백 전용 호출은 공유 SUT 를 띄우지 않는다(spec §3.2)
            p = run_listener_tests(ws, STATS + "," + ORDER, ["--no-coverage", "--batch-parallelism", "4"])
            windows.append((t0, time.time()))
            rcs.append(p.returncode)
            outs.append(p.stdout + p.stderr)
    finally:
        samples = sampler.finish()
    log(["REQ-261a"], "E2E-L6", "3 repeats at parallelism 4 green (aggregate exact)", "PASS" if rcs == [0, 0, 0] else "FAIL rcs=%s\n%s" % (rcs, "".join(o[-1200:] for o, r in zip(outs, rcs) if r != 0)))
    problems = judge_member_samples(samples, windows)
    log(["REQ-228d", "REQ-261c"], "E2E-L6", "stats-svc members == baseline 1 for every sample inside each shared-SUT ready window (samples=%d)" % len(samples),
        "PASS" if not problems else "FAIL %s samples=%s" % (problems, [None if x is None else (x[0], x[1]) for x in samples]))
    log(["REQ-229b"], "E2E-L6", "BBTG_LISTENER_READY emitted by fallback instance", "PASS" if all("BBTG_LISTENER_READY" in o for o in outs) else "FAIL")
    leaks = broker_leaks(ws)
    log(["REQ-227c", "REQ-261b"], "E2E-L6", "no .T%s topics/groups left" % RUN_ID, "PASS" if not leaks else "FAIL %s" % leaks)
    log(["REQ-226"], "E2E-L6", "fallback created and reserved resources (runs green, no leaks)", "PASS" if rcs == [0, 0, 0] and not leaks else "FAIL")


def case_l7(ws):   # REQ-226, 227c, 229b, 262
    p = run_listener_tests(ws, TALLY, ["--no-coverage"])
    out = p.stdout + p.stderr
    log(["REQ-262"], "E2E-L7", "rabbit isolated_instance (TallyListener) green", "PASS" if p.returncode == 0 else "FAIL rc=%s\n%s" % (p.returncode, out[-1500:]))
    log(["REQ-229b"], "E2E-L7", "BBTG_LISTENER_READY emitted (active consumer >= 1)", "PASS" if "BBTG_LISTENER_READY" in out else "FAIL")
    leaks = broker_leaks(ws)
    log(["REQ-226", "REQ-227c"], "E2E-L7", "no .T%s queues left" % RUN_ID, "PASS" if not leaks else "FAIL %s" % leaks)


def case_l8(ws):   # REQ-263
    before = record_names(ws)                              # 이 호출이 만든 run record 만 본다
    p = run_listener_tests(ws, AUDIT, ["--no-coverage", "--batch-parallelism", "4"])
    log(["REQ-263b"], "E2E-L8", "serialized differential assertions green", "PASS" if p.returncode == 0 else "FAIL rc=%s\n%s" % (p.returncode, (p.stdout + p.stderr)[-1500:]))
    spans = sorted((_ts(r["started_at"]), _ts(r["ended_at"])) for r in run_records(ws, before) if r.get("started_at") and r.get("ended_at"))
    overlap = [(a, b) for a, b in zip(spans, spans[1:]) if b[0] < a[1]]
    log(["REQ-263a"], "E2E-L8", "AuditListener run record intervals do not overlap (n=%d)" % len(spans), "PASS" if len(spans) >= 4 and not overlap else "FAIL spans=%d overlap=%s" % (len(spans), overlap))


def case_l9(ws):   # REQ-232d, 264a, 264b
    classes = ",".join([ORDER, PAYMENT, COUPON])
    maxc, ready, failures = 0, [], []
    for i in range(5):
        before = record_names(ws)
        p = run_listener_tests(ws, classes, ["--no-coverage", "--batch-parallelism", "4"])
        out = p.stdout + p.stderr
        if p.returncode != 0:
            failures.append("repeat %d rc=%s\n%s" % (i + 1, p.returncode, out[-1200:]))
            continue
        maxc = max(maxc, max_concurrency(run_records(ws, before)))          # 이 반복의 기록만으로 계산 (summary.json 은 run 전체 누적)
        ready += re.findall(r"shared_ready_seconds[\"=: ]+([0-9.]+)", out) or ([str(run_summary(ws)["shared_ready_seconds"])] if "shared_ready_seconds" in run_summary(ws) else [])
    log(["REQ-264a"], "E2E-L9", "5 repeats at parallelism 4 green, max_concurrency=%d" % maxc, "PASS" if not failures and maxc >= 3 else "FAIL %s" % failures)
    log(["REQ-232d"], "E2E-L9", "no lost first message across repeats; shared_ready_seconds=%s" % ready, "PASS" if not failures and ready else "FAIL failures=%s ready=%s" % (failures, ready))
    rfail, waits = [], []
    for i in range(3):
        p = run_listener_tests(ws, ",".join(RABBIT_PARALLEL), ["--no-coverage", "--batch-parallelism", "4", "--include-tags", "parallel-rabbit"])
        out = p.stdout + p.stderr
        waits += [float(x) for x in re.findall(r"장벽 대기[^0-9\n]*([0-9.]+)", out)]
        if p.returncode != 0 or "처리 미완료" in out:
            rfail.append("repeat %d rc=%s barrier_timeout=%s\n%s" % (i + 1, p.returncode, "처리 미완료" in out, out[-1200:]))
    log(["REQ-264b"], "E2E-L9", "rabbit shared path 4 classes x 3 repeats green, barrier timeouts 0, max barrier wait=%s" % (max(waits) if waits else "n/a"), "PASS" if not rfail else "FAIL %s" % rfail)


STOCK_Q_BODY = json.dumps({"durable": True, "auto_delete": False,
                           "arguments": {"x-dead-letter-exchange": "inventory.dlx", "x-dead-letter-routing-key": "stock.dead"}})


def case_l10(ws):   # REQ-253b, 253c
    # 공유 리스너 SUT 가 없으므로 stock.q 를 fixture 바인딩과 같은 인자로 멱등 선언한다 (인자가 다르면 PRECONDITION_FAILED)
    d = subprocess.run(["curl", "-su", "guest:guest", "-o", "/dev/null", "-w", "%{http_code}", "-X", "PUT", "-H", "content-type: application/json",
                        "-d", STOCK_Q_BODY, RABBIT_MGMT + "/api/queues/%2F/stock.q"], capture_output=True, text=True, timeout=60)
    if d.stdout.strip() not in ("201", "204"):
        return log(["REQ-253c"], "E2E-L10", "declare stock.q via management API", "FAIL http=%s %s" % (d.stdout, d.stderr[-300:]))

    def stock_consumers():
        for q in rabbit_queues():
            if q["name"] == "stock.q":
                return q.get("consumers", 0)
        raise RuntimeError("stock.q 없음")                  # 큐 부재 = 표본 실패

    cons = Sampler(stock_consumers)
    cons.start()
    try:
        p = run_scheduled_job(ws, OUTBOX_SCHEDULED, ["--no-coverage"])
    finally:
        samples = cons.finish()
    log(["REQ-253b"], "E2E-L10", "OutboxPublisher injection + KafkaProbe.awaitRecord green", "PASS" if p.returncode == 0 else "FAIL rc=%s\n%s" % (p.returncode, (p.stdout + p.stderr)[-1500:]))
    log(["REQ-253c"], "E2E-L10", "stock.q exists and max(consumers) == 0 during scheduled run (samples=%d)" % len(samples),
        "PASS" if samples and all(smp is not None for smp in samples) and max(samples) == 0 else "FAIL samples=%s" % samples)


def case_l11(ws):   # REQ-220c, 223c
    for cls, req in (("SlowListenerBarrierDiagnosticTest", "REQ-220c"), ("SlowRabbitBarrierDiagnosticTest", "REQ-223c")):
        # 소스 전제: awaitProcessed 앞에 즉시 조회 0건 단언이 있어야 한다 ("장벽 없이는 0건" 선확인)
        src_f = ws / (BB + cls + ".java")
        src = src_f.read_text(encoding="utf-8") if src_f.exists() else ""
        idx = src.find("awaitProcessed")
        pre_ok = idx > 0 and re.search(r"assertEquals\(\s*0\s*,[^;]*count\(", src[:idx], re.S) is not None
        log([req], "E2E-L11", "%s source: zero-count assertion before awaitProcessed" % cls, "PASS" if pre_ok else "FAIL idx=%s" % idx)
        # 10회 = @RepeatedTest(10) 을 한 실행기 호출에서 순차 실행 (반복마다 새 tid + 장벽 전 0건 확인; 첫 반복은 갓 뜬 공유 SUT 위의 cold run)
        body = src[src.find("class "):]
        seq_ok = ("@RepeatedTest(10)" in src and ("ExecutionMode.SAME_THREAD" in src or "ResourceAccessMode.READ_WRITE" in src)
                  and "BatchLauncher.nextTid()" in body)
        log([req], "E2E-L11", "%s source: @RepeatedTest(10), sequential (SAME_THREAD/READ_WRITE), fresh tid per repetition" % cls,
            "PASS" if seq_ok else "FAIL")
        p = run_listener_tests(ws, cls, ["--no-coverage", "--include-tags", "diagnostic"])
        out = p.stdout + p.stderr
        n, bad = surefire_counts(out)
        ok = p.returncode == 0 and n == 10 and bad == 0 and surefire_skipped(out) == 0
        log([req], "E2E-L11", "%s barrier misjudgement 0 (1 invocation: tests=%d failures+errors=%d skipped=%d, expect 10/0/0)"
            % (cls, n, bad, surefire_skipped(out)), "PASS" if ok else "FAIL rc=%s\n%s" % (p.returncode, out[-1500:]))


def case_l12(ws):   # REQ-237b
    cmd = runner_cmd(ws, STATS + "," + ORDER, ["--no-coverage"])
    logf = ws / ".e2e-l12.log"                            # PIPE 는 Maven 출력이 가득 차면 자식을 막는다 — 파일로 받는다
    with open(logf, "w") as fh:
        proc = subprocess.Popen(cmd, cwd=str(ws), stdout=fh, stderr=subprocess.STDOUT, text=True, env={**os.environ, **java_env()})
        try:
            seen = False
            for _ in range(360):
                if leaked_containers():
                    seen = True
                    break
                if proc.poll() is not None:
                    break
                time.sleep(0.5)
            if not seen:
                return log(["REQ-237b"], "E2E-L12", "shared SUT container observed before SIGINT", "FAIL (none observed, rc=%s)\n%s" % (proc.poll(), logf.read_text(errors="replace")[-1500:]))
            time.sleep(5)                                 # 폴백 자원이 생길 시간
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=300)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        finally:
            if proc.poll() is None:                       # 예외 시에도 Maven/JVM 고아를 남기지 않는다
                proc.kill()
                proc.wait()
    cont, schemas, resid, brokers = leaked_containers(), leaked_schemas(ws), registry_residual(ws), broker_leaks(ws)
    log(["REQ-237b"], "E2E-L12", "SIGINT -> containers/schemas/topics/groups/queues 0, exit != 0",
        "PASS" if proc.returncode != 0 and not cont and not schemas and not resid and not brokers
        else "FAIL rc=%s containers=%s schemas=%s residual=%s broker=%s\n%s" % (proc.returncode, cont, schemas, sorted(resid), brokers, logf.read_text(errors="replace")[-1500:]))


def case_l13(ws):   # REQ-236c
    p = run_listener_tests(ws, "LeakTopicDiagnosticTest", ["--no-coverage", "--include-tags", "diagnostic"])
    out = p.stdout + p.stderr
    mark = ".T" + RUN_ID
    leaked = [t for t in kafka_topics(ws) if mark in t]
    try:
        log(["REQ-236c"], "E2E-L13", "close() bypass -> exit 4, topic name printed, topic not deleted",
            "PASS" if p.returncode == 4 and leaked and all(t in out for t in leaked) else "FAIL rc=%s leaked=%s\n%s" % (p.returncode, leaked, out[-1500:]))
    finally:
        for t in leaked:                                  # 스크립트가 직접 정리한다 (실행기는 삭제하지 않는다)
            kafka_exec(ws, "kafka-topics.sh", ["--delete", "--topic", t])
        for g in [g for g in kafka_groups(ws) if mark in g]:
            kafka_exec(ws, "kafka-consumer-groups.sh", ["--delete", "--group", g])


def case_l14(ws):   # REQ-202d, 203d, 209b, 209c, 211, 213, 214
    ins = [sys.executable, str(SKILLS / "inspect-batch/cli.py")]
    p = sh(ins + ["--path", str(STATIC_FIXTURE), "--list", "--no-save"], REPO)
    out = p.stdout

    def row(cls):
        return next((ln for ln in out.splitlines() if cls in ln), "")

    expect = [  # (REQ, 클래스, 행에 있어야 하는 토큰들)
        ("REQ-213a", "JmsLegacyListener", ["jms", "false", "unsupported"]),
        ("REQ-213a", "SqsListenerX", ["sqs", "false", "unsupported"]),
        ("REQ-214a", "StreamsConfig", ["unsupported"]),
        ("REQ-214a", "BatchListener", ["unsupported"]),
        ("REQ-214a", "PatternListener", ["unsupported"]),
        ("REQ-214b", "StreamFn", ["unsupported"]),
        ("REQ-214b", "ReactorRx", ["unsupported"]),
        ("REQ-209c", "AsyncListener", ["poll_only"]),
        ("REQ-209c", "AutoCommitListener", ["poll_only"]),
        ("REQ-209c", "AsyncAckListener", ["poll_only"]),
        ("REQ-209c", "RabbitAsyncAck", ["poll_only"]),
        ("REQ-203d", "MissingGroupListener", ["unsupported"]),
        ("REQ-211c", "CompetingA", ["unsupported"]),
        ("REQ-211c", "CompetingB", ["unsupported"]),
        ("REQ-211c", "RabbitCompetingA", ["unsupported"]),
        ("REQ-211c", "RabbitCompetingB", ["unsupported"]),
    ]
    by_req = {}
    for req, cls, tokens in expect:
        r = row(cls)
        by_req.setdefault(req, []).append((cls, bool(r) and all(t in r for t in tokens), r))
    for req, items in sorted(by_req.items()):
        bad = [c for c, ok, _ in items if not ok]
        log([req], "E2E-L14", "static --list verdicts: %s" % ",".join(c for c, _, _ in items), "PASS" if p.returncode == 0 and not bad else "FAIL rc=%s bad=%s" % (p.returncode, bad))
    log(["REQ-203d"], "E2E-L14", "unresolved group reason names missing.group", "PASS" if "missing.group" in out else "FAIL")
    log(["REQ-211a", "REQ-211b"], "E2E-L14", "competing peers reason recorded ('경쟁 소비자')", "PASS" if "경쟁 소비자" in out else "FAIL")
    log(["REQ-202d"], "E2E-L14", "default-exchange reply (DefaultExchangeReply) marked unsupported", "PASS" if "unsupported" in row("DefaultExchangeReply") or "기본 exchange" in out else "FAIL row=%r" % row("DefaultExchangeReply"))
    # 실행 fixture: Coupon terminal_topic (REQ-209b) — 단일 진입점 상세는 --listener
    q = sh(ins + ["--path", str(FIXTURE), "--listener", "com.example.order.listener.CouponListener#onCoupon", "--no-save"], REPO)
    log(["REQ-209b"], "E2E-L14", "CouponListener completion terminal_topic, dlt coupons-dlt", "PASS" if q.returncode == 0 and "terminal_topic" in q.stdout and "coupons-dlt" in q.stdout else "FAIL rc=%s\n%s" % (q.returncode, (q.stdout + q.stderr)[-800:]))


def _docs(case):
    ko, en = _read("README.md"), _read("README.en.md")
    try:
        plugin = json.loads(_read(".claude-plugin/plugin.json"))
    except ValueError:
        plugin = {}
    ci = _read(".github/workflows/ci.yml")

    def verdict(errs):
        return "PASS" if not errs else "FAIL %s" % errs

    def missing(text, needs, label):
        miss = [n for n in needs if n not in text] if text else ["%s 없음" % label]
        return ["%s missing=%s" % (label, miss)] if miss else []

    skill = _read("skills/generate-listener-tests/SKILL.md")
    create, run = _read("commands/create.md"), _read("commands/run.md")
    common = ["generate-listener-tests", "run-listener-tests", "tests/springboot-listener", "examples/listener/",
              "shared_correlated", "isolated_instance", "serialized", "ListenerIsolationConfig",
              "apache/kafka:3.8.0", "rabbitmq:3.13-management", "19092", "5673", "15673"]
    sub = [("REQ-254a", missing(skill, ["## L%d" % i for i in range(7)] + ["shared_correlated", "isolated_instance", "serialized", "SUT DTO 를 import 하지 않는다",
                                                                       "부정 단언 앞에는 awaitProcessed", "kafka-clients", "amqp-client", "<scope>test</scope>"], "generate-listener-tests/SKILL.md")),
           ("REQ-254b", missing(skill, ["런타임 미검증 — 이번 릴리스는 생성하지 않음"], "generate-listener-tests/SKILL.md")),
           ("REQ-254c", missing(skill, ["빌드 파일을 자동으로 수정하지 않는다"], "generate-listener-tests/SKILL.md")),
           ("REQ-255a", missing(create, ["message_listener", "generate-listener-tests", "배치 → 스케줄 → 리스너"], "commands/create.md")),
           ("REQ-255b", missing(run, ["*ListenerBlackBoxTest", "run-listener-tests"], "commands/run.md")),
           ("REQ-257a", missing(ko, common, "README.md") + missing(en, common, "README.en.md")),
           ("REQ-257b", ([] if plugin.get("version") == COUNTS.PLUGIN_VERSION else ["version=%s" % plugin.get("version")])
            + ([] if {"kafka", "rabbitmq", "listener"} <= set(plugin.get("keywords", [])) else ["keywords"])),
           ("REQ-257c", ["ci.yml " + n for n in (COUNTS.CI_HARNESS, COUNTS.CI_SUITES) if n not in ci]),
           ("REQ-257d", [] if (REPO / "tests/e2e/listener/README.md").exists() else ["tests/e2e/listener/README.md 없음"])]
    for req, errs in sub:
        log([req], case, "%s docs criterion" % req, verdict(errs))


def case_l15(ws):
    _docs("E2E-L15")


def case_docs(ws):
    _docs("docs_check")


def _non_docker_checks():
    """REQ-267 비-Docker 회귀 (Docker·포트를 쓰지 않는다 — run-listener-tests selftest 는 가짜 docker 를 PATH 앞에 둔다)."""
    p1 = sh([sys.executable, str(REPO / "tests" / "run_tests.py")], REPO, timeout=1800)
    p2 = sh([sys.executable, str(REPO / "tests" / "run_selftests.py")], REPO, timeout=3600, env=java_env())
    p3 = sh([sys.executable, "-m", "compileall", "-q", "skills", "tests"], REPO)
    return p1, p2, p3


class _Background:
    """L16 의 비-Docker 검사를 run 시작 때 띄워 두고 L16 에서 결과만 판정한다 (REQ-268 소요 시간). 판정 기준은 그대로다."""

    def __init__(self):
        self.thread, self.value, self.error = None, None, None

    def start(self):
        def body():
            t0 = time.time()
            try:
                self.value = _non_docker_checks()
            except Exception as exc:  # noqa: BLE001
                self.error = exc
            finally:
                timing("non-docker background (run_tests·run_selftests·compileall)", time.time() - t0)
        self.thread = threading.Thread(target=body, daemon=True)
        self.thread.start()

    def result(self):
        if self.thread is None:
            self.start()
        self.thread.join()
        if self.error is not None:
            raise self.error
        return self.value


NON_DOCKER = _Background()


def nested_commands():
    """L16 이 부르는 하위 E2E 명령 (순수 함수, --self-check 대상). 단위 회귀는 L16 자신이 1회 판정하므로 --skip-unit 을 건다."""
    sched = [sys.executable, str(REPO / "tests/e2e/scheduled/run_e2e.py"), "--case", "E2E-S1", "--case", "E2E-S11", "--case", "E2E-S12", "--skip-unit"]
    batch = [sys.executable, str(REPO / "tests/e2e/batch/run_e2e.py"), "--case", "E2E-B8", "--case", "docs_check", "--skip-unit"]
    return sched, batch


def case_l16(ws):   # REQ-238b, 257e, 267
    if ws is not None and INFRA["up"]:                    # 하위 E2E 가 같은 호스트 포트(13307·9091)를 쓰므로 내 인프라를 먼저 내린다
        infra_down(ws)
        INFRA["up"] = False
    env = {k: v for k, v in os.environ.items() if k != "BBTG_E2E_RUN_ID"}      # 하위 E2E 는 자기 RUN_ID 를 쓴다 (내 컨테이너를 건드리지 않도록)
    t0 = time.time()
    sched_cmd, batch_cmd = nested_commands()
    sched = subprocess.run(sched_cmd,
                           cwd=str(REPO), capture_output=True, text=True, timeout=3600, env=env)
    timing("E2E-L16 sub: scheduled S1/S11/S12", time.time() - t0)
    t0 = time.time()
    batch = subprocess.run(batch_cmd,
                           cwd=str(REPO), capture_output=True, text=True, timeout=3600, env=env)
    timing("E2E-L16 sub: batch B8/docs_check", time.time() - t0)
    log(["REQ-238b", "REQ-257e"], "E2E-L16", "scheduled E2E S1/S11/S12 regression", "PASS" if sched.returncode == 0 else "FAIL rc=%s\n%s" % (sched.returncode, sched.stdout[-1500:]))
    log(["REQ-257e"], "E2E-L16", "batch E2E B8/docs_check with %s/%d/%d expectations" % (COUNTS.PLUGIN_VERSION, COUNTS.HARNESS_CASES, COUNTS.SELFTEST_SUITES), "PASS" if batch.returncode == 0 else "FAIL rc=%s\n%s" % (batch.returncode, batch.stdout[-1500:]))
    t0 = time.time()
    p1, p2, p3 = NON_DOCKER.result()                      # --all 시작 때 백그라운드로 돌린 비-Docker 회귀 (단독 실행이면 여기서 시작)
    timing("E2E-L16 sub: wait for non-docker background", time.time() - t0)
    log(["REQ-267a"], "E2E-L16", LABEL_L16_RUN_TESTS,
        "PASS" if p1.returncode == 0 and COUNTS.HARNESS_RATIO in p1.stdout else "FAIL\n" + p1.stdout[-600:])
    log(["REQ-267b"], "E2E-L16", "run_selftests " + COUNTS.SELFTEST_RATIO,
        "PASS" if p2.returncode == 0 and COUNTS.SELFTEST_RATIO in p2.stdout else "FAIL\n" + p2.stdout[-600:])
    log(["REQ-267c"], "E2E-L16", "compileall", "PASS" if p3.returncode == 0 else "FAIL\n" + (p3.stdout + p3.stderr)[-600:])


def case_l17(ws):   # REQ-265
    green, res, out = class_view(ws, COUPON)
    log(["REQ-265a", "REQ-265b"], "E2E-L17", "terminal_topic: success DB+1, expired -> coupons-dlt tid record then DB unchanged (tests=%d)" % len(res),
        "PASS" if green and len(res) >= 2 else "FAIL res=%s\n%s" % (res, out[-1500:]))


def case_l18(ws):   # REQ-221c, 222b
    p = run_listener_tests(ws, "UnroutableDiagnosticTest", ["--no-coverage", "--include-tags", "diagnostic"])
    out = p.stdout + p.stderr
    log(["REQ-222b"], "E2E-L18", "unroutable publish -> AssertionError('unroutable…') before barrier/DB assertions", "PASS" if p.returncode == 0 and "unroutable" in out else "FAIL rc=%s\n%s" % (p.returncode, out[-1200:]))
    q = run_listener_tests(ws, "KafkaMissDiagnosticTest", ["--no-coverage", "--include-tags", "diagnostic"])
    out = q.stdout + q.stderr
    log(["REQ-221c"], "E2E-L18", "awaitRecord miss -> AssertionError('메시지 미수신…') after 2s", "PASS" if q.returncode == 0 and "메시지 미수신" in out else "FAIL rc=%s\n%s" % (q.returncode, out[-1200:]))


def case_l19(ws):   # REQ-232c, 233d
    p = run_listener_tests(ws, ORDER, ["--no-coverage", "--ready-timeout", "1"])
    out = p.stdout + p.stderr
    cont, schemas, resid, brokers = leaked_containers(), leaked_schemas(ws), registry_residual(ws), broker_leaks(ws)
    log(["REQ-232c"], "E2E-L19", "--ready-timeout 1 -> exit 3 + '%s' + unready group order-svc, containers/schemas/registry/broker residue 0" % READY_GATE_MSG,
        "PASS" if p.returncode == 3 and READY_GATE_MSG in out and "order-svc" in out and not cont and not schemas and not resid and not brokers
        else "FAIL rc=%s gate_msg=%s containers=%s schemas=%s residual=%s broker=%s\n%s" % (p.returncode, READY_GATE_MSG in out, cont, schemas, sorted(resid), brokers, out[-1200:]))
    try:
        kafka_exec(ws, "kafka-topics.sh", ["--create", "--if-not-exists", "--topic", "orders", "--partitions", "1", "--replication-factor", "1"])
        kafka_exec(ws, "kafka-console-producer.sh", ["--topic", "orders"], input_text="bbtg-e2e-residual\n")
        kafka_exec(ws, "kafka-console-consumer.sh", ["--topic", "orders", "--group", "order-svc", "--from-beginning", "--max-messages", "1", "--timeout-ms", "20000"])
        kafka_exec(ws, "kafka-consumer-groups.sh", ["--group", "order-svc", "--topic", "orders", "--reset-offsets", "--to-earliest", "--execute"])
        q = run_listener_tests(ws, ORDER, ["--no-coverage"])
        out = q.stdout + q.stderr
        log(["REQ-233d"], "E2E-L19", "group order-svc with LAG>0 -> precheck exit 3 '이전 메시지 잔존'", "PASS" if q.returncode == 3 and "이전 메시지 잔존" in out else "FAIL rc=%s\n%s" % (q.returncode, out[-1200:]))
    finally:                                              # 다른 케이스에 잔존 메시지가 번지지 않게 정리한다
        kafka_exec(ws, "kafka-consumer-groups.sh", ["--delete", "--group", "order-svc"])
        kafka_exec(ws, "kafka-topics.sh", ["--delete", "--topic", "orders"])


CASES = {"E2E-L1": case_l1, "E2E-L2": case_l2, "E2E-L3": case_l3, "E2E-L4": case_l4, "E2E-L5": case_l5, "E2E-L6": case_l6,
         "E2E-L7": case_l7, "E2E-L8": case_l8, "E2E-L9": case_l9, "E2E-L10": case_l10, "E2E-L11": case_l11, "E2E-L12": case_l12,
         "E2E-L13": case_l13, "E2E-L14": case_l14, "E2E-L15": case_l15, "E2E-L16": case_l16, "E2E-L17": case_l17,
         "E2E-L18": case_l18, "E2E-L19": case_l19, "docs_check": case_docs}
NO_WORKSPACE = {"E2E-L14", "E2E-L15", "E2E-L16", "docs_check"}
# 실행 순서: spec 권장 순서(정적 → 기본 경로 → 장벽 → 격리 → 병렬 → 진단 → 정리 → 전체 green/커버리지)와 별개로 --all 은 번호 순
START = time.time()


def teardown(ws, keep):
    """모든 종료 경로: 누수 점검 → 정리 → compose down -v --remove-orphans."""
    try:
        leaked = leaked_containers()
        if leaked:
            subprocess.run(["docker", "rm", "-f"] + leaked, capture_output=True)
            log(["REQ-236"], "teardown", "leaked containers removed", "FAIL %d leaked" % len(leaked))
    except (RuntimeError, OSError) as exc:
        log(["REQ-236"], "teardown", "container leak check", "FAIL %s" % exc)
    if not INFRA["up"]:
        subprocess.run(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"], cwd=str(ws), capture_output=True)
        if not keep:
            shutil.rmtree(ws, ignore_errors=True)
        return
    try:
        schemas = leaked_schemas(ws)
        for s in schemas:
            mysql(ws, "DROP DATABASE IF EXISTS `%s`" % s)
        if schemas:
            log(["REQ-236"], "teardown", "leaked schemas dropped", "FAIL %s" % schemas)
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        log(["REQ-236"], "teardown", "schema leak check", "FAIL %s" % exc)
    try:
        leaks = broker_leaks(ws)
        if leaks:
            log(["REQ-236"], "teardown", "leaked broker resources (removed with infra)", "FAIL %s" % leaks)
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError) as exc:
        log(["REQ-236"], "teardown", "broker leak check", "FAIL %s" % exc)
    subprocess.run(["docker", "compose", "-f", COMPOSE_FILE, "-p", COMPOSE_PROJECT, "down", "-v", "--remove-orphans"],
                   cwd=str(ws), capture_output=True)
    if not keep:
        shutil.rmtree(ws, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--case", action="append", default=[])
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--keep", action="store_true", help="스크래치 저장소 보존")
    ap.add_argument("--bundle", action="store_true", help="L3·L4·L5·L17 을 --all 처럼 실행기 1회 묶음으로 판정 (--all 은 자동)")
    ap.add_argument("--self-check", action="store_true", help="리포트 선택·묶음 판정 순수 함수 단위 검사만 실행 (Docker 불필요)")
    a = ap.parse_args()
    cases = list(CASES) if a.all or not a.case else a.case
    if a.self_check:
        sys.exit(self_check())
    ALL_MODE["on"] = bool(a.all or a.bundle)
    unknown = [c for c in cases if c not in CASES]
    if unknown:
        print("알 수 없는 케이스: %s" % unknown, file=sys.stderr)
        sys.exit(2)
    need_ws = [c for c in cases if c not in NO_WORKSPACE]
    if need_ws and EXAMPLES.exists() and not docker_available():
        print("❌ Docker 를 사용할 수 없습니다 (docker info 실패) — Docker 가 필요한 케이스를 실행할 수 없습니다: %s" % need_ws, file=sys.stderr)
        sys.exit(2)
    if "E2E-L16" in cases:                                 # L16 은 인프라를 내리므로 항상 마지막에 실행한다
        cases = [c for c in cases if c != "E2E-L16"] + ["E2E-L16"]
        NON_DOCKER.start()                                 # run_tests·run_selftests·compileall 은 Docker 케이스와 겹쳐 돌린다
    ws = None
    try:
        if need_ws:
            if not EXAMPLES.exists():
                for c in need_ws:
                    log(["REQ-256"], c, "frozen artifacts examples/listener/ missing", "FAIL")
                cases = [c for c in cases if c in NO_WORKSPACE]
            else:
                ws = prepare_workspace()
                print("workspace:", ws, "RUN_ID:", RUN_ID, flush=True)
                if any(c != "E2E-L1" for c in need_ws):
                    try:
                        t0 = time.time()
                        infra_up(ws)
                        INFRA["up"] = True
                        timing("infra up", time.time() - t0)
                    except RuntimeError as exc:
                        for c in need_ws:
                            if c != "E2E-L1":
                                log(["REQ-231"], c, "compose infra up", "FAIL %s" % exc)
                        cases = [c for c in cases if c in NO_WORKSPACE or c == "E2E-L1"]
        for c in cases:
            t0 = time.time()
            try:
                CASES[c](ws)
            except Exception as exc:  # noqa: BLE001
                log(["?"], c, "exception", "FAIL %s" % exc)
            finally:
                timing(c, time.time() - t0)
    finally:
        if ws is not None:                                   # docker 케이스를 실제로 돌렸을 때만 docker 를 부른다
            t0 = time.time()
            teardown(ws, a.keep)
            timing("teardown", time.time() - t0)
        elapsed = time.time() - START
        print("[TIMING] summary (total %.0fs): %s" % (elapsed, ", ".join("%s %.0f" % (k, v) for k, v in TIMES.items())), flush=True)
        if a.all:
            log(["REQ-268"], "E2E-ALL", "total elapsed %.0fs (limit %ds)" % (elapsed, TOTAL_LIMIT), "PASS" if elapsed <= TOTAL_LIMIT else "FAIL")
        out = REPO / ".bbtg" / "artifacts" / "e2e"
        out.mkdir(parents=True, exist_ok=True)
        (out / ("listener-%s.json" % time.strftime("%Y%m%d-%H%M%S"))).write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))
    sys.exit(1 if any(not RED.ok_status(r["status"]) for r in RESULTS) else 0)


if __name__ == "__main__":
    main()
