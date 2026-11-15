#!/usr/bin/env python3
"""run-listener-tests 셀프테스트 (가짜 docker·가짜 테스트·로컬 management 스텁 — 실제 컨테이너를 띄우지 않는다).

batch-map 은 픽스처 tests/springboot-listener 에 inspect-batch --listener 를 실행해 만든 실물을 쓴다.
JDK 17·픽스처 jar 가 필요한 케이스(REQ-234 실컴파일)는 없으면 SKIP 으로 표시한다(실패 아님).
"""
from __future__ import annotations
import copy, importlib.util, json, os, shlex, shutil, signal, socket, subprocess, sys, tempfile, threading, time, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

_SKILL = Path(__file__).resolve().parent
_REPO = _SKILL.parent.parent
sys.path.insert(0, str(_SKILL.parent))
sys.path.insert(0, str(_REPO / "skills" / "run-scheduled-job" / "selftest_support" / "FakeJar"))
_results, _skips = [], []
def check(name, actual, expected): _results.append((name, actual == expected, actual, expected))
def skip(name, reason): _skips.append((name, reason))
_spec = importlib.util.spec_from_file_location("rlt_cli", _SKILL / "cli.py"); rlt = importlib.util.module_from_spec(_spec); sys.modules["rlt_cli"] = rlt
_spec.loader.exec_module(rlt)
from common_lib import run_resources  # noqa: E402
import fake_jar  # noqa: E402

SUPPORT = _SKILL / "selftest_support"
FIXTURE = _REPO / "tests" / "springboot-listener"
DB_URL = "jdbc:mysql://localhost:13307/orderdb?connectionTimeZone=UTC"
LOADER = "org.springframework.boot.loader.launch.PropertiesLauncher"
ORDER_T, INV_T, STATS_T = "OrderEventListenerOnOrderCreatedListenerBlackBoxTest", "InventoryListenerOnStockListenerBlackBoxTest", "StatsListenerOnPageViewListenerBlackBoxTest"
_TMP = Path(tempfile.mkdtemp(prefix="rlt-selftest-"))


def _find_jdk_tool(name):
    jh = os.environ.get("JAVA_HOME", "")
    if jh and (Path(jh) / "bin" / name).exists():
        return str(Path(jh) / "bin" / name)
    return shutil.which(name)


JAVAC, JAVAP = _find_jdk_tool("javac"), _find_jdk_tool("javap")
_JDK17 = bool(JAVAC and JAVAP) and run_resources.javac_major(JAVAC) >= 17

# ---------------------------------------------------------------- 가짜 docker (PATH 앞에 둔다 — 실제 docker 호출 금지)
_BIN = _TMP / "bin"; _BIN.mkdir()
(_BIN / "docker").write_text("#!/bin/sh\nexec %s %s \"$@\"\n" % (shlex.quote(sys.executable), shlex.quote(str(SUPPORT / "fake_docker.py"))), encoding="utf-8")
(_BIN / "docker").chmod(0o755)
if not os.access(_BIN / "docker", os.X_OK):
    print("❌ 가짜 docker 실행 권한 없음 — 실제 docker 호출을 막기 위해 중단"); sys.exit(1)


# ---------------------------------------------------------------- 포트: Kafka·AMQP 리슨 소켓, management HTTP 스텁, 닫힌 포트
def _listen():
    """리슨 소켓 + accept 즉시 close 스레드 (accept 큐가 차서 접속 확인이 거짓 실패하지 않게)."""
    s = socket.socket(); s.bind(("127.0.0.1", 0)); s.listen(64)

    def _loop():
        while True:
            try:
                c, _ = s.accept()
                c.close()
            except OSError:
                return
    threading.Thread(target=_loop, daemon=True).start()
    return s, s.getsockname()[1]


_KSOCK, KPORT = _listen()
_K2SOCK, K2PORT = _listen()
_ASOCK, APORT = _listen()
_c = socket.socket(); _c.bind(("127.0.0.1", 0)); CLOSED = _c.getsockname()[1]; _c.close()
STUB = _TMP / "mgmt.json"


def _stub(queues=None, overview=True):
    STUB.write_text(json.dumps({"overview": overview, "queues": queues if queues is not None else [{"name": "stock.q", "vhost": "/", "consumers": 1}]}),
                    encoding="utf-8")


class _Mgmt(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        data = json.loads(STUB.read_text(encoding="utf-8"))
        path = self.path.split("?")[0]
        body, code = None, 200
        if path == "/api/overview":
            body, code = ({}, 200) if data.get("overview") else ({"error": "down"}, 503)
        elif path == "/api/queues":
            body = data["queues"]
        elif path.startswith("/api/queues/"):
            from urllib.parse import unquote
            _, _, _, vhost, name = path.split("/", 4)
            hit = [q for q in data["queues"] if q["name"] == unquote(name) and q.get("vhost", "/") == unquote(vhost)]
            body, code = (hit[0], 200) if hit else ({"error": "not_found"}, 404)
        else:
            body, code = {"error": "?"}, 404
        raw = json.dumps(body).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(raw))); self.end_headers()
        self.wfile.write(raw)


_stub()
_HTTP = ThreadingHTTPServer(("127.0.0.1", 0), _Mgmt)
MPORT = _HTTP.server_address[1]
threading.Thread(target=_HTTP.serve_forever, daemon=True).start()

# ---------------------------------------------------------------- 실물 batch-map (픽스처 → inspect-batch --listener)
def _inspect(target):
    p = subprocess.run([sys.executable, str(_REPO / "skills/inspect-batch/cli.py"), "--path", str(FIXTURE), "--listener", target, "--no-save"],
                       capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        print("❌ inspect-batch 실패 (%s): %s" % (target, p.stderr[-500:])); sys.exit(1)
    return json.loads(p.stdout)


ORDER = _inspect("com.example.order.listener.OrderEventListener#onOrderCreated")
INV = _inspect("com.example.order.listener.InventoryListener#onStock")
STATS = _inspect("com.example.order.listener.StatsListener#onPageView")
check("전제: 픽스처 batch-map 격리 모드 (Order 공유 kafka, Inventory 공유 rabbit, Stats 폴백)",
      [(m["broker"], m["isolation"]["mode"], m["isolation"]["run_schema"]) for m in (ORDER, INV, STATS)],
      [("kafka", "shared_correlated", True), ("rabbitmq", "shared_correlated", True), ("kafka", "isolated_instance", True)])


def _services(kport=None, isolated=True, listener=True, kafka=True, rabbit=True, db="mysql"):
    url = "jdbc:mysql://db:3306/orderdb?connectionTimeZone=UTC" if db == "mysql" else "jdbc:postgresql://db:5432/orderdb"
    env = {"TZ": "UTC", "JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}", "SPRING_DATASOURCE_URL": url,
           "SPRING_DATASOURCE_USERNAME": "order_user", "SPRING_DATASOURCE_PASSWORD": "order_pass"}
    s = {"db": {"image": "mysql:8.0", "environment": {"MYSQL_ROOT_PASSWORD": "root_pass"}} if db == "mysql" else
         {"image": "postgres:16", "environment": {"POSTGRES_PASSWORD": "pg_pass"}},
         "wiremock": {"image": "wiremock/wiremock:3.5.4"}}
    if kafka:
        s["kafka"] = {"image": "apache/kafka:3.8.0", "ports": [{"mode": "ingress", "target": 19092, "published": str(kport or KPORT), "protocol": "tcp"}]}
    if rabbit:
        s["rabbitmq"] = {"image": "rabbitmq:3.13-management", "ports": [{"target": 5672, "published": str(APORT)}, {"target": 15672, "published": str(MPORT)}]}
    if listener:
        s["listener"] = {"profiles": ["listener"], "environment": env, "entrypoint": ["java", "-jar", "/app/app.jar"]}
    if isolated:
        s["listener-isolated"] = {"profiles": ["listener"], "environment": env,
                                  "volumes": [{"type": "bind", "source": "./bbtg-override", "target": "/bbtg"}],
                                  "entrypoint": ["java", "-cp", "/app/app.jar", "-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib", LOADER]}
    return s


STARTUP = {"injection_ok": True, "isolation_ok": True, "shared_ready_seconds": 20.1, "isolated_ready_seconds": 9.0, "grant_ok": True,
           "recommended_allowance_seconds": 27, "launcher_class": LOADER}


def _proj(maps=(ORDER, INV, STATS), services=None, override=True, startup=True, jar="boot"):
    d = Path(tempfile.mkdtemp(prefix="rlt-proj-", dir=_TMP)).resolve()
    (d / "docker" / "init-db").mkdir(parents=True)
    (d / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (d / "docker" / "init-db" / "00-init-schema.sql").write_text("CREATE TABLE ORDER_LEDGER (order_id VARCHAR(40));\n", encoding="utf-8")
    bm = d / ".bbtg" / "artifacts" / "batch-map"; bm.mkdir(parents=True)
    for m in maps:
        (bm / (m["file_stem"] + ".json")).write_text(json.dumps(m), encoding="utf-8")
    (bm / "settle-daily.json").write_text(json.dumps({"kind": "scheduled_method", "name": "x.Y#z"}), encoding="utf-8")   # 다른 kind 는 무시
    if override:
        (d / "docker" / "bbtg-override").mkdir()
        (d / "docker" / "bbtg-override" / "override.jar").write_bytes(b"PK")
    if startup:
        (d / ".bbtg/artifacts/test-env").mkdir(parents=True)
        (d / ".bbtg/artifacts/test-env/listener-startup.json").write_text(json.dumps(STARTUP), encoding="utf-8")
    if jar == "boot":
        fake_jar.boot_jar(d / "target" / "app.jar")
    elif jar == "shaded":
        fake_jar.shaded_jar(d / "target" / "app.jar")
    (d / "pom.xml").write_text("<project><properties><java.version>17</java.version></properties></project>\n", encoding="utf-8")
    (d / "compose.json").write_text(json.dumps({"name": "p", "services": services if services is not None else _services()}), encoding="utf-8")
    return d


_FAKE_KEYS = ("FAKE_SCENARIO", "FAKE_MYSQL_ROWS", "FAKE_MYSQL_EXIT", "FAKE_MYSQL_ERR", "FAKE_DOCKER_PS", "FAKE_TESTS_MODE", "FAKE_COMPOSE_RUNNING",
              "FAKE_INSPECT", "FAKE_INSPECT_AFTER", "FAKE_TOPICS", "FAKE_GROUPS", "FAKE_EXISTING_TOPICS", "FAKE_GROUP_TOPICS", "FAKE_ISO_LOGS",
              "FAKE_MEMBERS", "FAKE_MEMBERS_AFTER_ISO", "FAKE_RABBITMQCTL_QUEUES", "FAKE_TESTS_ARGV", "FAKE_ISO_INSPECT",
              "FAKE_RABBITMQCTL_QUEUES_AFTER_ISO")


def _env(proj, **extra):
    env = dict(os.environ, PATH=str(_BIN) + os.pathsep + os.environ["PATH"], FAKE_COMPOSE_JSON=str(proj / "compose.json"),
               FAKE_DOCKER_LOG=str(proj / "docker.log"), FAKE_STATE_DIR=str(proj),
               FAKE_GROUP_TOPICS=json.dumps({"order-svc": ["orders"], "stats-svc": ["page-views"]}))
    for k in _FAKE_KEYS:
        if k != "FAKE_GROUP_TOPICS":
            env.pop(k, None)
    env.update({k: str(v) for k, v in extra.items()})
    return env


TEST_CMD = "%s %s" % (shlex.quote(sys.executable), shlex.quote(str(SUPPORT / "fake_tests.py")))


def _args(classes=ORDER_T, run_id="R1", kafka=None):
    return ["--project-name", "p", "--run-id", run_id, "--db-url", DB_URL, "--db-admin-user", "root", "--db-admin-password", "hunter2",
            "--no-coverage", "--skip-package", "--test-classes", classes, "--test-cmd", TEST_CMD,
            "--kafka-bootstrap", kafka or ("localhost:%d" % KPORT), "--rabbit-url", "amqp://guest:guest@localhost:%d" % APORT,
            "--rabbit-mgmt-url", "http://127.0.0.1:%d" % MPORT, "--ready-poll-seconds", "0.05"]


_SEEN_RC = set()


def _cli(proj, args, timeout=110, **extra):
    r = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(proj), "--docker-compose", "docker/docker-compose.yml"] + list(args),
                       capture_output=True, text=True, env=_env(proj, **extra), timeout=timeout)
    _SEEN_RC.add(r.returncode)
    return r


def _log(proj):
    p = proj / "docker.log"
    return p.read_text(encoding="utf-8").splitlines() if p.exists() else []


def _idx(lines, needle, start=0):
    return next((i for i, l in enumerate(lines) if i >= start and needle in l), -1)


def _reg(proj, name, run="R1"):
    return (proj / ".bbtg/artifacts/batch-runs" / run / name)


# ================================================================ 순수 함수
# REQ-232a: 파서·판정 5건 (미할당, latest + '-', latest + 숫자, earliest + '-', group 없음)
_H = "GROUP           TOPIC           PARTITION  CURRENT-OFFSET  LOG-END-OFFSET  LAG             CONSUMER-ID     HOST            CLIENT-ID\n"
_S = "\nGROUP                     COORDINATOR (ID)          ASSIGNMENT-STRATEGY  STATE           #MEMBERS\norder-svc                 localhost:9092 (1)        range                %s          1\n"
def _desc(rows, state="Stable"):
    return _H + "".join("order-svc       %s          %s          %s               0               -               %s               -               -\n" % r for r in rows) + _S % state
_unassigned = run_resources.parse_group_describe(_desc([("orders", "0", "-", "-")], state="Empty"))
_dash = run_resources.parse_group_describe(_desc([("orders", "0", "-", "consumer-1"), ("orders", "1", "7", "consumer-1")]))
_nums = run_resources.parse_group_describe(_desc([("orders", "0", "3", "consumer-1"), ("orders", "1", "7", "consumer-1")]))
_missing = run_resources.parse_group_describe("Error: Consumer group 'order-svc' does not exist.\n")
check("REQ-232a: parse — '-' 는 None, 숫자는 int, state·members", (_dash["state"], _dash["members"], [(r["partition"], r["current"], r["consumer"]) for r in _dash["partitions"]]),
      ("Stable", 1, [(0, None, "consumer-1"), (1, 7, "consumer-1")]))
check("REQ-232a: 판정 5건 — 미할당 / latest+'-' / latest+숫자 / earliest+'-' / group 없음",
      [run_resources.group_ready(_unassigned, ["orders"], "latest")[0], run_resources.group_ready(_dash, ["orders"], "latest")[0],
       run_resources.group_ready(_nums, ["orders"], "latest")[0], run_resources.group_ready(_dash, ["orders"], "earliest")[0],
       run_resources.group_ready(_missing, ["orders"], "latest")[0]], [False, False, True, True, False])
check("REQ-232a·M2: auto_offset_reset unknown 은 latest 로 본다 (커밋 오프셋 필요), earliest 만 할당으로 충분",
      [run_resources.group_ready(_dash, ["orders"], "unknown")[0], run_resources.group_ready(_nums, ["orders"], "unknown")[0],
       run_resources.group_ready(_dash, ["orders"], None)[0], run_resources.group_ready(_dash, ["orders"], "earliest")[0]], [False, True, False, True])
check("REQ-232a: 사유 문구 (미준비 원인 노출)", [run_resources.group_ready(x, ["orders"], "latest")[1] for x in (_unassigned, _dash, _missing)],
      ["state=Empty", "orders 커밋 오프셋 없음(latest) 파티션 0", "group 없음"])
check("REQ-232a: PartitionCount 대조 — 2 중 1 만 할당이면 미준비", run_resources.group_ready(run_resources.parse_group_describe(_desc([("orders", "0", "3", "c")])), ["orders"], "latest", {"orders": 2})[0], False)
_multi = run_resources.parse_group_describe(_desc([("orders", "0", "3", "c"), ("orders-v2", "0", "-", "-")]))
check("REQ-232e: 다중 토픽 — extra_topics 의 파티션 미할당이면 미준비, 할당되면 준비",
      (run_resources.group_ready(_multi, ["orders", "orders-v2"], "earliest")[0], run_resources.group_ready(_multi, ["orders"], "earliest")[0],
       run_resources.group_ready(run_resources.parse_group_describe(_desc([("orders", "0", "3", "c"), ("orders-v2", "0", "1", "c")])), ["orders", "orders-v2"], "latest")[0]),
      (False, True, True))
_m2 = copy.deepcopy(ORDER); _m2["destination"]["extra_topics"] = ["orders-v2"]
check("REQ-232e: 게이트 대상 토픽 = destination.name + extra_topics", rlt.Gate(["docker"], ".", "c", [_m2], None, 1).groups, {"order-svc": {"topics": ["orders", "orders-v2"], "reset": "latest"}})
# 게이트 조회 병렬화 (Task 11 실측: group 6개 × describe 2회를 직렬로 docker exec 하면 한 바퀴 ~20초 → shared_ready_seconds 30초대)
def _gate_parallel_case():
    groups = ["g%d" % i for i in range(6)]
    maps = [{"broker": "kafka", "group": {"id": g, "auto_offset_reset": "earliest"}, "destination": {"name": "t" + g}} for g in groups]
    calls, orig = [], rlt._run

    def fake_run(cmd, cwd=None, timeout=300, input_text=None):
        time.sleep(0.3)
        calls.append(cmd)
        g = cmd[cmd.index("--group") + 1] if "--group" in cmd else None
        if "--state" in cmd:
            out = "GROUP COORDINATOR (ID) ASSIGNMENT-STRATEGY STATE #MEMBERS\n%s kafka:9092 (1) range Stable 1\n" % g
        elif g:
            out = "GROUP TOPIC PARTITION CURRENT-OFFSET LOG-END-OFFSET LAG CONSUMER-ID HOST CLIENT-ID\n%s t%s 0 - 0 - c1 /h c\n" % (g, g)
        else:
            out = "Topic: x PartitionCount: 1\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")
    rlt._run = fake_run
    try:
        gate = rlt.Gate(["docker"], ".", "c", maps, None, 1)
        gate.partition_counts = {"t" + g: 1 for g in groups}
        t0 = time.time()
        pend = gate.pending()
        return pend, time.time() - t0, len(calls)
    finally:
        rlt._run = orig


def _gate_deadline_case(poll_delay, timeout, ready=True):
    """Task 18 fix round 2 재현: 조회 한 바퀴가 시한보다 오래 걸린 뒤 '준비'를 보고하는 가짜 _run.
    → (반환값 또는 ('ProbeError', 메시지), 소요 초, 각 _run 호출에 넘긴 timeout 목록)."""
    maps = [{"broker": "kafka", "group": {"id": "order-svc", "auto_offset_reset": "earliest"}, "destination": {"name": "orders"}}]
    seen, orig = [], (rlt._run, rlt.container_state, rlt.logs_tail)

    def fake_run(cmd, cwd=None, timeout=300, input_text=None):
        seen.append(timeout)
        time.sleep(min(poll_delay, timeout))
        if poll_delay > timeout:
            raise subprocess.TimeoutExpired(cmd, timeout)
        if "--state" in cmd:
            out = "GROUP COORDINATOR (ID) ASSIGNMENT-STRATEGY STATE #MEMBERS\norder-svc kafka:9092 (1) range %s 1\n" % ("Stable" if ready else "Empty")
        else:
            out = "GROUP TOPIC PARTITION CURRENT-OFFSET LOG-END-OFFSET LAG CONSUMER-ID HOST CLIENT-ID\norder-svc orders 0 - 0 - c1 /h c\n"
        return subprocess.CompletedProcess(cmd, 0, out, "")
    rlt._run, rlt.container_state, rlt.logs_tail = fake_run, (lambda name: ("running", "0", "false")), (lambda name, n=0: "")
    try:
        gate = rlt.Gate(["docker"], ".", "c", maps, None, 0.1)
        gate.partition_counts = {"orders": 1}
        t0 = time.time()
        try:
            res = gate.wait(timeout)
        except rlt.ProbeError as exc:
            res = ("ProbeError", str(exc))
        return res, time.time() - t0, seen
    finally:
        rlt._run, rlt.container_state, rlt.logs_tail = orig


# 조회가 이미 시작된 뒤 시한을 넘기면, 그 조회가 '준비'를 보고해도 시한 초과다 (E2E-L19 --ready-timeout 1 간헐 rc=0)
_dr, _dt, _ds = _gate_deadline_case(1.5, 1)
check("REQ-232c: 시한(1s)보다 오래 걸린 조회가 준비를 보고해도 시한 초과 → ProbeError '%s' + 미준비 group order-svc" % rlt.READY_GATE_MSG,
      (isinstance(_dr, tuple) and _dr[0] == "ProbeError", rlt.READY_GATE_MSG in str(_dr), "order-svc" in str(_dr)), (True, True, True))
check("REQ-232c: 조회마다 timeout 을 남은 시간으로 제한 (≤ 시한, 고정 120초 아님) + 시한 근처에서 반환",
      (bool(_ds) and max(_ds) <= 1, _dt < 3), (True, True))
_dr, _dt, _ds = _gate_deadline_case(0.4, 1)              # 조회 0.4초 + 시한 1초 → 그 조회가 시한 안에 끝나면 이전과 같이 성공
check("REQ-232a: 시한 안에서 확인된 준비는 이전과 같이 성공(소요 초 반환)", (isinstance(_dr, float), _dt < 1), (True, True))
# Task 18 리뷰 minor 3: Rabbit consumers 조회도 남은 시간으로 제한 — 호출자가 timeout 을 받으면 넘기고, 못 받으면 기존처럼 부른다
_rq_maps = [{"broker": "rabbitmq", "destination": {"name": "orders.q", "vhost": "/"}}]
_rq_seen = []
_rq_gate = rlt.Gate(["docker"], ".", "c", _rq_maps, lambda vhost, q, timeout=None: _rq_seen.append(timeout) or 1, 1)
_rq_pend = _rq_gate.pending(3.5) if _rq_gate.queues else ["no queue parsed"]
_rq_legacy = rlt.Gate(["docker"], ".", "c", _rq_maps, lambda vhost, q: 0, 1)
check("REQ-232c: Gate.pending 은 rabbit_consumers 에 남은 시간 timeout 을 넘긴다 (지원하는 호출자만) — 받지 않는 호출자는 그대로",
      (_rq_pend, _rq_seen, _rq_legacy.pending(2.0) if _rq_legacy.queues else None), ([], [3.5], ["queue orders.q (consumers=0)"]))
check("REQ-232c: Mgmt.consumers·ctl_consumers 호출자는 timeout 키워드를 받는다",
      ("timeout" in __import__("inspect").signature(rlt.Mgmt.consumers).parameters, "timeout" in __import__("inspect").signature(rlt.ctl_consumers(["docker"])).parameters),
      (True, True))
_dr, _dt, _ds = _gate_deadline_case(0.1, 1, ready=False)
check("REQ-232c: 끝내 미준비 → 시한 초과 ProbeError (기존 경로 유지)", (isinstance(_dr, tuple), rlt.READY_GATE_MSG in str(_dr), "state=Empty" in str(_dr), _dt < 2.5), (True, True, True, True))


_gp, _gt, _gn = _gate_parallel_case()
check("REQ-232a(성능): 게이트 group describe 12회를 병렬 조회 — 결과 동일(전부 준비)·한 바퀴 < 직렬 합의 절반", (_gp, _gn, _gt < 0.3 * 12 / 2), ([], 12, True))
check("REQ-236b·237a: filter_run_names — .T<run>·bbtg-probe-T<run> 만 (다른 runId·접두 충돌·공유 이름 제외)",
      run_resources.filter_run_names(["page-views.TR1AB120001", "page-views.TR1AB120001.DLT", "stats-svc-retry-0.TR1AB120001", "stats-svc-dlt.TR1AB120001",
                                      "bbtg-probe-TR1AB120001-3", "page-views.TR12AB120001", "bbtg-probe-TR12AB120001-1", "orders", "order-svc", "x.TR1AB12000"], "R1"),
      ["bbtg-probe-TR1AB120001-3", "page-views.TR1AB120001", "page-views.TR1AB120001.DLT", "stats-svc-dlt.TR1AB120001", "stats-svc-retry-0.TR1AB120001"])
_rf = _TMP / "resources.txt"
_rf.write_text("+kafka-topic:a.TR1AB120001\n+kafka-group:g.TR1AB120001\n-kafka-topic:a.TR1AB120001\n+rabbit-queue:q.TR1AB120001\n+junk\n+kafka-topic:\n", encoding="utf-8")
check("REQ-237a: read_resources +/- 상쇄 + 종류 접두사 없는 줄 무시", run_resources.read_resources(_rf), {"kafka-group:g.TR1AB120001", "rabbit-queue:q.TR1AB120001"})
check("REQ-237a: broker_cleanup_commands — /opt/kafka/bin 절대경로 + localhost:9092, rabbitmqctl delete_queue, 비정상 이름 제외",
      run_resources.broker_cleanup_commands({"kafka-group:g.TR1AB120001", "rabbit-queue:q.TR1AB120001", "kafka-topic:t.TR1AB120001", "kafka-topic:bad;rm"}, "p"),
      [["docker", "compose", "-p", "p", "exec", "-T", "kafka", "/opt/kafka/bin/kafka-topics.sh", "--bootstrap-server", "localhost:9092", "--delete", "--topic", "t.TR1AB120001"],
       ["docker", "compose", "-p", "p", "exec", "-T", "kafka", "/opt/kafka/bin/kafka-consumer-groups.sh", "--bootstrap-server", "localhost:9092", "--delete", "--group", "g.TR1AB120001"],
       ["docker", "compose", "-p", "p", "exec", "-T", "rabbitmq", "rabbitmqctl", "delete_queue", "q.TR1AB120001"]])
_sa, _sw = rlt.shared_sut_args([ORDER, INV, STATS], ["--app.extra=1", "app.outbox.cron=0 0 1 * * *"])
check("REQ-231d: 공유 인자 = 무력화 + shared_overrides 합집합(중복 제거, 폴백 맵 제외) + --prop(같은 키 대체·경고)",
      (_sa, len(_sw)), (["--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false", "--app.outbox.cron=0 0 1 * * *", "--app.extra=1"], 1))
check("REQ-235d: allowance = clamp(ceil(isolated × 2 × (1 + 병렬도/4)), 10, 120)",
      [rlt.probe_allowance(6.0, 2), rlt.probe_allowance(2.0, 1), rlt.probe_allowance(40, 4), rlt.probe_allowance(4.2, 4)], [18, 10, 120, 17])
check("REQ-230: 테스트 클래스 → batch-map (Copy 변형 포함, 미대응 클래스면 전체)",
      ([m["name"].split("#")[1] for m in rlt.select_maps([ORDER, INV, STATS], INV_T + "Copy2," + ORDER_T)[0]],
       rlt.select_maps([ORDER, INV, STATS], "LeakTopicDiagnosticTest")[1], len(rlt.select_maps([ORDER, INV, STATS], "")[0])),
      (["onStock", "onOrderCreated"], ["LeakTopicDiagnosticTest"], 3))

# REQ-238a: 2차 이름 재노출(같은 객체)·import 경로 유지
_rsj_spec = importlib.util.spec_from_file_location("rsj_cli_from_rlt", _REPO / "skills/run-scheduled-job/cli.py")
_rsj = importlib.util.module_from_spec(_rsj_spec); _rsj_spec.loader.exec_module(_rsj)
_NAMES = ["schema_prefix", "show_databases_sql", "filter_run_schemas", "read_registry", "mysql_command", "leaked_schemas", "drop_registered_schemas",
          "schema_precheck", "build_override", "detect_java_release", "find_javac", "merge_run_exec"]
check("REQ-238a: run-scheduled-job cli.<name> 이 common_lib.run_resources 정의를 그대로 재노출 (12종)",
      [n for n in _NAMES if getattr(_rsj, n, None) is not getattr(run_resources, n)], [])
check("REQ-238a: _interrupt_once 는 실행기별로 둔다 (공용 모듈에 없음)", (hasattr(_rsj, "_interrupt_once"), hasattr(run_resources, "_interrupt_once")), (True, False))

# ================================================================ REQ-230a --help
_h = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--help"], capture_output=True, text=True)
_FLAGS = ["--project-dir", "--docker-compose", "--project-name", "--test-classes", "--test-task", "--test-cmd", "--base-package", "--db-url", "--db-user",
          "--db-password", "--wiremock-url", "--batch-parallelism", "--run-id", "--no-coverage", "--include-tags", "--server-dir", "--test-timeout",
          "--skip-package", "--db-admin-user", "--db-admin-password", "--build-override", "--probe-startup", "--extra-sys-prop", "--dry-run",
          "--kafka-bootstrap", "--rabbit-url", "--rabbit-mgmt-url", "--ready-timeout", "--no-shared", "--allow-external-broker",
          "--precreate-topics", "--no-precreate-topics", "--prop", "--keep-infra"]
check("REQ-230a: --help 에 2차 공통 인자 + 3a 추가 인자 전부", (_h.returncode, [f for f in _FLAGS if f not in _h.stdout]), (0, []))

# ================================================================ 정상 경로: 순서·sys props·소유권 (REQ-230c, 231a, 233e)
_p = _proj()
_argv = _p / "argv.json"
_r = _cli(_p, _args(), FAKE_TESTS_ARGV=_argv, FAKE_TESTS_ENV=_p / "tenv.json")
_l = _log(_p)
check("REQ-231a: 정상 경로 exit 0 + 누수 0", (_r.returncode, "누수 0" in _r.stdout), (0, True))
_targv12 = json.loads(_argv.read_text(encoding="utf-8")) if _argv.exists() else ["<no argv>"]
_tenv12 = json.loads((_p / "tenv.json").read_text(encoding="utf-8")) if (_p / "tenv.json").exists() else {}
check("REQ-523a(T12-c·e): 테스트 JVM argv 에 관리자·앱 DB 비밀번호 없음(-Dtest.db.admin.password·-Dtest.db.password 없음), env 로만 전달",
      ([a for a in _targv12 if "hunter2" in a or "order_pass" in a or a.startswith(("-Dtest.db.admin.password", "-Dtest.db.password"))],
       _tenv12.get("BBTG_DB_ADMIN_PASSWORD"), _tenv12.get("BBTG_DB_PASSWORD")), ([], "hunter2", "order_pass"))
_order = [_idx(_l, "CREATE DATABASE `orderdb_TR1shr`"), _idx(_l, "run -d --name bbtg-R1-listener --label bbtg.run=R1"),
          _idx(_l, "kafka-consumer-groups.sh --bootstrap-server localhost:9092 --describe --group order-svc"), _idx(_l, "TESTS-START"),
          _idx(_l, "stop -t 10 bbtg-R1-listener"), _idx(_l, "rm -f bbtg-R1-listener"),
          _idx(_l, "DROP DATABASE IF EXISTS `orderdb_TR1shr`", max(_idx(_l, "TESTS-START"), 0))]       # 생성 문(DROP IF EXISTS; CREATE) 뒤의 정리 DROP
_first_gate = _idx(_l, "--describe --group order-svc", _order[1])
check("REQ-231a: 순서 run 스키마 CREATE → compose run -d(라벨) → 준비 게이트 → 테스트 → stop -t 10 → rm → 스키마 DROP",
      (all(i >= 0 for i in _order), _order[0] < _order[1] < _first_gate < _order[3] < _order[4] < _order[5] < _order[6]), (True, True))
_run_line = _l[_order[1]] if _order[1] >= 0 else ""
check("REQ-231a·d: 공유 SUT 인자 — run 스키마 container URL + 무력화 + --app.outbox.cron=- (1회)",
      ("listener --spring.datasource.url=jdbc:mysql://db:3306/orderdb_TR1shr?connectionTimeZone=UTC --spring.batch.job.enabled=false "
       "--spring.quartz.auto-startup=false --app.outbox.cron=-" in _run_line, _run_line.count("--app.outbox.cron=-")), (True, 1))
check("REQ-231a: 스키마 레지스트리 +/- (run 스키마·권한 precheck)", _reg(_p, "schemas.txt").read_text(encoding="utf-8").split(),
      ["+bbtg_precheck_R1", "-bbtg_precheck_R1", "+orderdb_TR1shr", "-orderdb_TR1shr"])
_av = json.loads(_argv.read_text(encoding="utf-8")) if _argv.exists() else []
_KEYS = ["test.listener.batch-map-dir", "test.listener.shared.db-url", "test.listener.shared.container", "test.kafka.bootstrap", "test.broker.url",
         "test.rabbit.mgmt-url", "test.rabbit.stats-interval-ms", "test.schema.base", "test.schema.ddl", "test.schema.ddl-strategy", "test.schema.registry",
         "test.schema.container-url", "test.schema.dialect", "test.listener.resources", "test.listener.startup-allowance", "test.db.admin.url",
         "test.scheduled.launcher-class", "test.run.id", "test.batch.launch-argv"]
check("REQ-230c: 테스트 JVM sys prop 전부 (부록 A.2)", [k for k in _KEYS if not any(x.startswith("-D%s=" % k) for x in _av)], [])
_pv = {x.split("=", 1)[0][2:]: x.split("=", 1)[1] for x in _av if x.startswith("-D") and "=" in x}
check("REQ-230c: 값 — 공유 DB URL(호스트 기준 run 스키마)·컨테이너명·브로커·resources·allowance",
      [_pv.get(k) for k in ("test.listener.shared.db-url", "test.listener.shared.container", "test.kafka.bootstrap", "test.rabbit.stats-interval-ms",
                            "test.listener.resources", "test.listener.startup-allowance")],
      ["jdbc:mysql://localhost:13307/orderdb_TR1shr?connectionTimeZone=UTC", "bbtg-R1-listener", "localhost:%d" % KPORT, "500",
       str(_reg(_p, "resources.txt")), "27"])
check("REQ-230c·I1a: run 스키마가 있으면 test.db.url(1차 Db) = shared.db-url(run 스키마), admin URL 은 base",
      (_pv.get("test.db.url"), _pv.get("test.db.url") == _pv.get("test.listener.shared.db-url"), _pv.get("test.db.admin.url")),
      ("jdbc:mysql://localhost:13307/orderdb_TR1shr?connectionTimeZone=UTC", True, DB_URL))
_ctl = json.loads(_pv.get("test.rabbit.ctl-argv") or "[]")
_launch = json.loads(_pv.get("test.batch.launch-argv") or "[]")
check("REQ-223a0: Rabbit 장벽 실시간 큐 상태 — test.rabbit.ctl-argv = compose 기본 명령 + exec -T rabbitmq rabbitmqctl (management 통계는 5초 표본)",
      (_ctl[-4:], len(_launch) > 6 and _ctl[:6] == _launch[:6] and "-p" in _ctl), (["exec", "-T", "rabbitmq", "rabbitmqctl"], True))
_pub = {5672: 5673, 15672: 15673}
check("REQ-223a0: rabbitmqctl 실시간 소스는 --rabbit-url 이 compose rabbitmq(localhost·게시 AMQP 포트)일 때만",
      [rlt.rabbit_ctl_applicable(u, pub)[0] for u, pub in (("amqp://guest:guest@localhost:5673", _pub), ("amqp://g:g@127.0.0.1:5673/vh", _pub),
                                                          ("amqp://guest:guest@localhost:5672", _pub), ("amqp://guest:guest@rabbit.other:5673", _pub),
                                                          ("amqp://guest:guest@localhost:5673", None), ("amqp://guest:guest@localhost:5673", {15672: 15673}))],
      [True, True, False, False, False, False])
check("REQ-223e: 미사용 사유 문구 (포트 불일치)", "게시 포트(5673)" in rlt.rabbit_ctl_applicable("amqp://guest:guest@localhost:5672", _pub)[1], True)
_svc_other = _services()
_svc_other["rabbitmq"]["ports"] = [{"target": 5672, "published": "59999"}, {"target": 15672, "published": str(MPORT)}]
_po = _proj(services=_svc_other)
_argv_o = _po / "argv.json"
_ro = _cli(_po, _args(classes=INV_T), FAKE_TESTS_ARGV=_argv_o)
_avo = json.loads(_argv_o.read_text(encoding="utf-8")) if _argv_o.exists() else []
check("REQ-223e: --rabbit-url 이 compose rabbitmq 가 아니면 ctl-argv 생략 + 경고 (management 경로) — 실행은 계속",
      (_ro.returncode, any(x.startswith("-Dtest.rabbit.ctl-argv=") for x in _avo), "실시간 소스(rabbitmqctl) 미사용" in _ro.stdout), (0, False, True))
check("REQ-233e: 사전 생성 — 절대경로 kafka-topics.sh --create --if-not-exists (입력·DLT)",
      [t for t in ("orders", "orders.DLT", "page-views", "page-views.DLT")
       if not any("exec -T kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --create --if-not-exists --topic %s --partitions 1" % t in l for l in _l)], [])
check("소유권: 기반 서비스가 안 떠 있으면 실행기가 up 하고 종료 시 그 서비스만 rm -s -f -v",
      (any("up -d --wait db wiremock kafka rabbitmq" in l for l in _l), any(l.endswith("rm -s -f -v db wiremock kafka rabbitmq") for l in _l)), (True, True))
check("소유권: 누수 검사(SHOW DATABASES)가 기반 서비스 정리보다 먼저", 0 <= _idx(_l, "SHOW DATABASES") < _idx(_l, "rm -s -f -v"), True)
check("REQ-230c: 출력 비밀 마스킹 (admin 비밀번호)", "hunter2" in _r.stdout + _r.stderr, False)

_p = _proj()
_r = _cli(_p, _args() + ["--keep-infra"], FAKE_EXISTING_TOPICS="orders.DLT,page-views,page-views.DLT")
_l = _log(_p)
_res = _reg(_p, "resources.txt").read_text(encoding="utf-8").split() if _reg(_p, "resources.txt").exists() else []
check("REQ-233e: Created 토픽만 레지스트리 +, 이미 있던 토픽은 기록·삭제 안 함, 종료 시 Created 토픽 삭제 + '-'",
      (_r.returncode, _res, any("--delete --topic orders" in l and "orders.DLT" not in l for l in _l), any("--delete --topic orders.DLT" in l for l in _l)),
      (0, ["+kafka-topic:orders", "-kafka-topic:orders"], True, False))
check("소유권: --keep-infra 면 실행기가 띄운 기반 서비스도 남긴다", (any(" up -d --wait " in " %s " % l for l in _l), any("rm -s -f -v" in l for l in _l)), (True, False))
_p = _proj()
_r = _cli(_p, _args() + ["--no-precreate-topics"], FAKE_COMPOSE_RUNNING="db,wiremock,kafka,rabbitmq")
_l = _log(_p)
check("REQ-233e: --no-precreate-topics 면 --create 호출 없음", (_r.returncode, any("--create" in l for l in _l)), (0, False))
check("소유권: 기반 서비스가 이미 떠 있으면(E2E 하네스·사용자) up·rm 모두 안 함", (any(" up " in " %s " % l for l in _l), any("rm -s -f -v" in l for l in _l)), (False, False))

# ================================================================ REQ-232 준비 게이트
_p = _proj()
_r = _cli(_p, _args(), FAKE_SCENARIO="progress")
_n = sum(1 for l in _log(_p) if "--describe --group order-svc" in l and "--state" not in l)
check("REQ-232a: 미할당 → '-' → 숫자 진행 후 준비 → green", (_r.returncode, _n >= 3, "shared_ready_seconds" in _r.stdout), (0, True, True))
_p = _proj()
_r = _cli(_p, _args() + ["--ready-timeout", "1"], FAKE_SCENARIO="never")
_l = _log(_p)
check("REQ-232c: 시한 초과 → exit 3 + '준비 게이트 시한 초과' + 미준비 group + 로그 tail",
      (_r.returncode, "준비 게이트 시한 초과" in _r.stdout, "order-svc" in _r.stdout, "app log" in _r.stdout), (3, True, True, True))
check("REQ-232c: 시한 초과에도 컨테이너 stop/rm + run 스키마 DROP + 레지스트리 잔존 ∅ + 테스트 미실행",
      (_idx(_l, "stop -t 10 bbtg-R1-listener") >= 0, _idx(_l, "DROP DATABASE IF EXISTS `orderdb_TR1shr`") >= 0,
       run_resources.read_registry(_reg(_p, "schemas.txt")), _idx(_l, "TESTS-START")), (True, True, set(), -1))
check("REQ-232c: 시한 초과 출력 비밀 마스킹", "hunter2" in _r.stdout, False)
_p = _proj()
_t0 = time.time()
_r = _cli(_p, _args() + ["--ready-timeout", "60"], FAKE_SCENARIO="never", FAKE_INSPECT="exited 1 false")
check("REQ-232f: 게이트 중 공유 SUT exited → 시한을 기다리지 않고 exit 3 + exit code + 로그 tail",
      (_r.returncode, time.time() - _t0 < 30, "exit=1" in _r.stdout, "app log" in _r.stdout), (3, True, True, True))
_p = _proj()
_stub([{"name": "stock.q", "vhost": "/", "consumers": 0}])
_r = _cli(_p, _args(INV_T) + ["--ready-timeout", "1"])
check("REQ-232b: Rabbit consumers 0 → 미준비(시한 초과 exit 3, 큐 이름)", (_r.returncode, "queue stock.q" in _r.stdout), (3, True))
_stub()
_p = _proj()
_r = _cli(_p, _args(INV_T))
check("REQ-232b: Rabbit consumers ≥ 1 → 준비 → green", _r.returncode, 0)

# ================================================================ REQ-231b·c
_p = _proj()
_r = _cli(_p, _args() + ["--no-shared"])
check("REQ-231b: --no-shared + 공유 모드 테스트 → exit 3 (docker 기동 없음)", (_r.returncode, "--no-shared" in _r.stdout, any(" run " in " %s " % l for l in _log(_p))), (3, True, False))
_p = _proj()
_r = _cli(_p, _args(STATS_T) + ["--no-shared"])
check("REQ-231b: --no-shared + 폴백 전용 → 공유 SUT 없이 진행 (exit 0, run -d 없음, shared.db-url 비움)",
      (_r.returncode, any("run -d" in l for l in _log(_p))), (0, False))
_p = _proj()
_r = _cli(_p, _args(), FAKE_INSPECT_AFTER="exited 137 true")
check("REQ-231c: 공유 SUT 가 테스트 중 종료 → 종료 시 exit code·OOMKilled 보고", ("exit=137" in _r.stdout, "OOMKilled=true" in _r.stdout), (True, True))
check("REQ-231c·M1: 공유 SUT 가 테스트 중 종료되면 테스트가 green 이어도 exit 1 (정리는 수행)",
      (_r.returncode, _idx(_log(_p), "rm -f bbtg-R1-listener") >= 0), (1, True))


# ================================================================ REQ-233 precheck
_p = _proj(services=_services(listener=False))
_r = _cli(_p, _args())
check("REQ-233a: listener 서비스 없음 → exit 3", (_r.returncode, "listener 서비스가 없습니다" in _r.stdout), (3, True))
_p = _proj(services=_services(isolated=False))
_r = _cli(_p, _args(STATS_T))
check("REQ-233a: 폴백 테스트 + listener-isolated 없음 → exit 3", (_r.returncode, "listener-isolated" in _r.stdout), (3, True))
_p = _proj(services=_services(isolated=False))
_r = _cli(_p, _args(ORDER_T))
check("REQ-233a: 폴백 테스트가 없으면 listener-isolated 불요 → exit 0", _r.returncode, 0)
_p = _proj(services=_services(kafka=False))
_r = _cli(_p, _args(ORDER_T))
check("REQ-233a: 브로커(kafka) 서비스 없음 → exit 3", (_r.returncode, "kafka 서비스가 없습니다" in _r.stdout), (3, True))
_p = _proj(services=_services(kport=CLOSED))
_r = _cli(_p, _args(ORDER_T, kafka="localhost:%d" % CLOSED))
check("REQ-233b: 브로커 호스트 포트 불통 → exit 3 (공유 SUT 미기동)", (_r.returncode, "접속 불가" in _r.stdout, any("run -d" in l for l in _log(_p))), (3, True, False))
_p = _proj()
_stub(overview=False)
_r = _cli(_p, _args(INV_T))
_stub()
check("REQ-233b: management API 무응답 → exit 3", (_r.returncode, "management API" in _r.stdout), (3, True))
_p = _proj()
_r = _cli(_p, _args(), FAKE_MYSQL_EXIT=1, FAKE_MYSQL_ERR="ERROR 1044 (42000): Access denied for user 'root'@'%' to database 'bbtg_precheck_R1'")
check("REQ-233b: 스키마 생성 권한 없음 → exit 3", (_r.returncode, "권한 precheck 실패" in _r.stdout), (3, True))
_p = _proj()
_r = _cli(_p, _args(kafka="localhost:%d" % K2PORT))
check("REQ-233c: --kafka-bootstrap 이 compose kafka 포트가 아님 → 경고 + exit 3", (_r.returncode, "compose kafka 서비스의 호스트 포트" in _r.stdout, "--allow-external-broker" in _r.stdout), (3, True, True))
_p = _proj()
_r = _cli(_p, _args(kafka="localhost:%d" % K2PORT) + ["--allow-external-broker"])
check("REQ-233c: --allow-external-broker 면 경고만 하고 진행 (exit 0)", (_r.returncode, "compose kafka 서비스의 호스트 포트" in _r.stdout), (0, True))
_p = _proj()
_r = _cli(_p, _args(), FAKE_SCENARIO="lag")
check("REQ-233d: 공유 group LAG > 0 커밋 오프셋 → exit 3 '이전 메시지 잔존' (공유 SUT 미기동)",
      (_r.returncode, "이전 메시지 잔존" in _r.stdout, any("run -d" in l for l in _log(_p))), (3, True, False))
_p = _proj()
_r = _cli(_p, _args(STATS_T))
check("REQ-233a: 폴백 전용 실행 → listener·listener-isolated 이미지 빌드, 공유 SUT 미기동 (exit 0)",
      (_r.returncode, any(l.endswith("build listener listener-isolated") for l in _log(_p)), any("run -d" in l for l in _log(_p))), (0, True, False))
_p2 = _proj(override=False)
_r2 = _cli(_p2, _args(STATS_T))
check("REQ-233a: 폴백 테스트인데 override.jar 없음 → exit 3 + --build-override", (_r2.returncode, "--build-override" in _r2.stdout), (3, True))

# ================================================================ REQ-236 누수 / REQ-239 LAG / REQ-266d / REQ-274b
_p = _proj()
_stub([{"name": "stock.q", "vhost": "/", "consumers": 1}, {"name": "bbtg-probe-TR1AB120001-1", "vhost": "/", "consumers": 0},
       {"name": "bbtg-probe-TR12AB120001-1", "vhost": "/", "consumers": 0}])
_r = _cli(_p, _args(), FAKE_TOPICS="page-views.TR1AB120001\npage-views.TR12AB120001\norders\n", FAKE_GROUPS="order-svc\ng.TR9AB120001\n",
          FAKE_TESTS_MODE="leakreg", FAKE_RABBITMQCTL_QUEUES="stock.q\nbbtg-probe-TR1AB120001-1\nbbtg-probe-TR12AB120001-1\n")
_stub()
_l = _log(_p)
check("REQ-236a: 정상 종료 후 이 run 의 토픽·group(레지스트리)·프로브 큐 잔존 → exit 4 + 목록",
      (_r.returncode, "page-views.TR1AB120001" in _r.stdout, "kafka-group:stats-svc.TR1AAAA0001" in _r.stdout, "bbtg-probe-TR1AB120001-1" in _r.stdout), (4, True, True, True))
check("REQ-236a: 누수는 삭제하지 않음 (--delete 는 사전 생성 토픽만)", [l for l in _l if "--delete" in l and ".T" in l], [])
check("REQ-236b: 다른 run-id 자원은 보지 않음", ("TR12AB120001" in _r.stdout, "TR9AB120001" in _r.stdout), (False, False))
_p = _proj()
_r = _cli(_p, _args(), FAKE_TOPICS="page-views.TR12AB120001\n", FAKE_GROUPS="g.TR9AB120001\n", FAKE_MYSQL_ROWS="orderdb_TR12AB120001\n")
check("REQ-236b: 다른 run-id 이름만 섞인 목록 → exit 0 + 누수 0", (_r.returncode, "누수 0" in _r.stdout), (0, True))
_p = _proj()
_r = _cli(_p, _args(), FAKE_MYSQL_ROWS="orderdb_TR1AB120001\n")
check("REQ-236a: 이 run 의 스키마 잔존 → exit 4, DROP 안 함", (_r.returncode, "schema:orderdb_TR1AB120001" in _r.stdout,
      any("DROP DATABASE IF EXISTS `orderdb_TR1AB120001`" in l for l in _log(_p))), (4, True, False))
_p = _proj()
_r = _cli(_p, _args(), FAKE_DOCKER_PS="cid1\n")
check("REQ-236a: 라벨 컨테이너 잔존 → exit 4 (컨테이너는 라벨 범위로 정리)", (_r.returncode, "container:cid1" in _r.stdout, any("rm -f cid1" in l for l in _log(_p))), (4, True, True))
_p = _proj()
_r = _cli(_p, _args(), FAKE_SCENARIO="lag_end")
check("REQ-239a: 종료 시 공유 group LAG > 0 → 경고(독성 메시지 루프 가능성), exit 영향 없음", (_r.returncode, "독성 메시지 루프 가능성" in _r.stdout), (0, True))
_p = _proj()
_r = _cli(_p, _args(), FAKE_TESTS_MODE="zero")
check("REQ-266d: 실행 건수 0 → exit 1 + '실행 건수 0'", (_r.returncode, "실행 건수 0" in _r.stdout), (1, True))
_pn = _proj()
_rn = _cli(_pn, _args(), FAKE_TESTS_MODE="noisy")
check("REQ-229b·223a: 지원 클래스 진단 줄('bbtg ' 시작)은 로그 tail 밖으로 밀려도 실행기 출력에 따로 남는다",
      (_rn.returncode, "BBTG_LISTENER_READY target=com.example.order.listener.StatsListener#onPageView" in _rn.stdout, "장벽 대기 0.8초" in _rn.stdout),
      (0, True, True))
_p = _proj()
_r = _cli(_p, _args(), FAKE_TESTS_MODE="fail")
check("REQ-230b: 테스트 실패 → exit 1 (정리는 수행)", (_r.returncode, _idx(_log(_p), "stop -t 10 bbtg-R1-listener") >= 0), (1, True))
_pg = copy.deepcopy(ORDER); _pg["isolation"].update(run_schema=False, db="postgresql")
_p = _proj(maps=(_pg,), services=_services(db="postgresql"))
_argv = _p / "argv.json"
_r = _cli(_p, [a if a != DB_URL else "jdbc:postgresql://localhost:5432/orderdb" for a in _args()], FAKE_TESTS_ARGV=_argv)
_l = _log(_p)
_av = json.loads(_argv.read_text(encoding="utf-8")) if _argv.exists() else []
check("REQ-274b: run_schema=false → run 스키마 미생성, 공유 SUT 는 compose 기본 DB, shared.db-url = 기본 DB, 스키마 질의 없음",
      (_r.returncode, any("CREATE DATABASE" in l for l in _l), any("run -d" in l and "--spring.datasource.url" in l for l in _l),
       "-Dtest.listener.shared.db-url=jdbc:postgresql://localhost:5432/orderdb" in _av, any("SHOW DATABASES" in l for l in _l)),
      (0, False, False, True, False))
check("REQ-230c·I1a: run 스키마 없음(PostgreSQL) → test.db.url = 기본 DB (공유 SUT 와 같은 DB)", "-Dtest.db.url=jdbc:postgresql://localhost:5432/orderdb" in _av, True)

# Fix round 1 (#2): 공유 모드인데 --db-url 없음 → 정적 precheck exit 3 (docker 는 config 외 호출 0)
_p = _proj()
_noargs = _args()
_i = _noargs.index("--db-url"); del _noargs[_i:_i + 2]
_r = _cli(_p, _noargs)
check("Fix2: 공유 전용 실행 + --db-url 없음 → exit 3 + --db-url 안내, config 외 docker 호출 없음",
      (_r.returncode, "--db-url 이 필요합니다" in _r.stdout, "DB 종류" in _r.stdout, [l for l in _log(_p) if " config " not in " %s " % l]), (3, True, False, []))
_p = _proj()
_r = _cli(_p, [a if a != DB_URL else "orderdb" for a in _args()])
check("Fix2: --db-url 형식 불명 → exit 3 (PostgreSQL 폴백으로 오인하지 않음)", (_r.returncode, "JDBC URL" in _r.stdout, "DB 종류" in _r.stdout), (3, True, False))

# ================================================================ REQ-237a SIGINT / 타임아웃
_p = _proj()
_marker = _p / "hang.marker"
_proc = subprocess.Popen([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(_p), "--docker-compose", "docker/docker-compose.yml"] + _args(),
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                         env=_env(_p, FAKE_TESTS_MODE="hang", FAKE_TESTS_MARKER=str(_marker), FAKE_TOPICS="x.TR1AB120001-retry-0\nx.TR12AB120001\norders\n",
                                  FAKE_GROUPS="g-retry-0.TR1AB120001\ng-dlt.TR1AB120001\norder-svc\n"))
for _ in range(400):
    if _marker.exists() or _proc.poll() is not None:
        break
    time.sleep(0.05)
time.sleep(0.2)
_proc.send_signal(signal.SIGINT)
try:
    _o, _e = _proc.communicate(timeout=60)
except subprocess.TimeoutExpired:
    _proc.kill(); _o, _e = _proc.communicate()
_l = _log(_p)
_ts = _idx(_l, "TESTS-START")
_i = [_idx(_l, "stop -t 10 bbtg-R1-listener", _ts), _idx(_l, "ps -aq --filter label=bbtg.run=R1", _ts), _idx(_l, "--delete --topic page-views.TR1AAAA0001", _ts),
      _idx(_l, "--delete --group g-retry-0.TR1AB120001", _ts), _idx(_l, "DROP DATABASE IF EXISTS `orderdb_TR1AAAA0001`", _ts)]
check("REQ-237a: SIGINT → exit≠0(130)", _proc.returncode, 130)
check("REQ-237a: 순서 = 컨테이너 정리(공유 SUT stop·라벨 ps) → resources.txt 브로커 자원 삭제 → 레지스트리 스키마 DROP",
      (all(i >= 0 for i in _i), _i[0] < _i[1] < _i[2] < _i[4], _i[1] < _i[3] < _i[4]), (True, True, True))
check("REQ-237a: .T<runId> 이름 필터 스윕 — @RetryableTopic 파생 group·토픽 삭제, 다른 run·공유 자원은 안 건드림",
      ([n for n in ("--delete --topic x.TR1AB120001-retry-0", "--delete --group g-dlt.TR1AB120001", "--delete --topic orders") if any(n in l for l in _l)],
       any("TR12AB120001" in l and "--delete" in l for l in _l), any("--delete --group order-svc" in l for l in _l)),
      (["--delete --topic x.TR1AB120001-retry-0", "--delete --group g-dlt.TR1AB120001", "--delete --topic orders"], False, False))
check("REQ-237a: 레지스트리 잔존 ∅ (스키마·브로커 자원)", (run_resources.read_registry(_reg(_p, "schemas.txt")), run_resources.read_resources(_reg(_p, "resources.txt"))), (set(), set()))
check("REQ-237a: 중단 경로는 누수 검사(SHOW DATABASES)를 하지 않는다", any("SHOW DATABASES" in l for l in _l[_ts:]), False)
_p = _proj()
_r = _cli(_p, _args() + ["--test-timeout", "2"], FAKE_TESTS_MODE="hang", FAKE_TESTS_MARKER=str(_p / "m"))
check("REQ-237a: 테스트 타임아웃 → exit 1 + 중단 경로 정리(브로커 자원 삭제·스키마 DROP)",
      (_r.returncode, any("--delete --topic page-views.TR1AAAA0001" in l for l in _log(_p)), any("DROP DATABASE IF EXISTS `orderdb_TR1AAAA0001`" in l for l in _log(_p))),
      (1, True, True))

# ================================================================ REQ-230b dry-run·exit code 모음
_p = _proj()
_r = _cli(_p, _args() + ["--dry-run", "--prop=--app.extra=1"])
check("REQ-231d: --dry-run 공유 SUT 명령에 --app.outbox.cron=- 와 --prop 값", (_r.returncode, "--app.outbox.cron=-" in _r.stdout, "--app.extra=1" in _r.stdout), (0, True, True))
check("REQ-230: --dry-run 은 docker 를 기동하지 않음 (config 외 호출 0)", [l for l in _log(_p) if " config " not in " %s " % l], [])

# ================================================================ REQ-235 --probe-startup (가짜 docker)
_ISO_OK = "BBTG_LISTENER_READY target=com.example.order.listener.StatsListener#onPageView group=stats-svc.TP1PRB00001 assigned=1"
def _probe(p, run="P1", **env):
    r = _cli(p, ["--run-id", run, "--probe-startup", "--probe-timeout", "3", "--ready-poll-seconds", "0.05"],
             FAKE_RABBITMQCTL_QUEUES="stock.q\t1\n", **env)
    f = p / ".bbtg/artifacts/test-env/listener-startup.json"
    return r, (json.loads(f.read_text(encoding="utf-8")) if f.exists() else {})
_p = _proj(startup=False)
_r, _pj = _probe(_p, FAKE_ISO_LOGS=_ISO_OK)
check("REQ-235a: listener-startup.json 6 필드", (_r.returncode, [k for k in rlt.PROBE_FIELDS if k not in _pj]), (0, []))
check("REQ-235b: 공유 group 멤버 수 전후 동일 + 대상 group = <원래>.<프로브 tid> → isolation_ok true",
      (_pj.get("injection_ok"), _pj.get("isolation_ok"), _pj.get("grant_ok"), isinstance(_pj.get("recommended_allowance_seconds"), int)), (True, True, True, True))
_pl = _log(_p)
check("REQ-235: 별도 compose 프로젝트(bbtgprobe*) + 폴백 인자(group-suffix·목적지 <원래>.<tid>·earliest) + 라벨 + down -v",
      (all("-p bbtgprobe" in l for l in _pl if l.startswith("compose") and " config " not in " %s " % l),
       any("listener-isolated" in l and "--bbtg.listener.group-suffix=.TP1PRB00001" in l and "--app.kafka.pageview-topic=page-views.TP1PRB00001" in l
           and "--spring.kafka.consumer.auto-offset-reset=earliest" in l and "--label bbtg.run=P1" in l for l in _pl),
       any("down -v --remove-orphans" in l for l in _pl)), (True, True, True))
_plmy = [l for l in _pl if " exec " in " %s " % l and (" mysql " in " %s " % l or " mariadb " in " %s " % l)]
check("REQ-523a(T12-c): 기동 프로브 mysql 호출 — -p<비밀번호> argv 없음, -e MYSQL_PWD 이름만",
      (bool(_plmy), [l for l in _plmy if __import__("re").search(r"(mysql|mariadb) -u\S+ -p", l)], all("-e MYSQL_PWD db" in l for l in _plmy)), (True, [], True))
check("REQ-235: 프로브 스키마 레지스트리 +/- 상쇄", run_resources.read_registry(_reg(_p, "schemas.txt", "P1")), set())
_p = _proj(startup=False)
_r, _pj = _probe(_p, FAKE_ISO_LOGS=_ISO_OK, FAKE_MEMBERS_AFTER_ISO="2")
check("REQ-235b: 비대상 컨테이너가 공유 group 에 참여(멤버 1→2) → isolation_ok false (exit 0)", (_r.returncode, _pj.get("injection_ok"), _pj.get("isolation_ok")), (0, True, False))
_p = _proj(startup=False)
_r, _pj = _probe(_p, FAKE_ISO_LOGS=_ISO_OK.replace("stats-svc.TP1PRB00001", "stats-svc"))
check("REQ-235b: 대상 group 이 <원래>.<tid> 가 아님 → isolation_ok false", _pj.get("isolation_ok"), False)
_p = _proj(startup=False, jar="shaded")
_r, _pj = _probe(_p, FAKE_ISO_LOGS=_ISO_OK)
check("REQ-235c: 비-Boot jar → injection_ok=false, isolation_ok=false, exit 0 (폴백 미기동)",
      (_r.returncode, _pj.get("injection_ok"), _pj.get("isolation_ok"), any("listener-isolated" in l and " run " in " %s " % l for l in _log(_p))), (0, False, False, False))
_p = _proj(startup=False)
_r, _pj = _probe(_p, FAKE_ISO_LOGS="starting...", FAKE_ISO_INSPECT="exited 1 false")
check("REQ-235c: Boot 인데 폴백 기동 실패 → exit 3 + error 기록 + 정리(down -v)", (_r.returncode, bool(_pj.get("error")), _pj.get("injection_ok"),
      any("down -v --remove-orphans" in l for l in _log(_p))), (3, True, False, True))
_p = _proj(startup=False, override=False)
_r, _pj = _probe(_p)
check("REQ-235: Boot + override.jar 없음 → exit 3 + --build-override", (_r.returncode, "--build-override" in _r.stdout), (3, True))

# 최종 리뷰 I2: Rabbit 전용 프로젝트도 격리 증거가 있어야 isolation_ok true (빈 증거 = false, 공허한 true 금지)
_RISO = copy.deepcopy(INV)
_RISO.update(name="com.example.order.listener.RestockListener#onRestock", file_stem="restock-listener-on-restock", pascal_name="RestockListenerOnRestock")
_RISO["destination"].update(name="restock.q", property="app.rabbit.restock-queue")
_RISO["rabbit"]["routes"]["input"]["queue"] = "restock.q"
_RISO["isolation"]["mode"] = "isolated_instance"
_R_ISO_LOGS = "BBTG_LISTENER_READY target=com.example.order.listener.RestockListener#onRestock group=- assigned=1"
_RQ_BEFORE = "stock.q\t1\nrestock.q\t1\n"
def _rprobe(after, maps=(INV, _RISO), before=_RQ_BEFORE):
    p = _proj(maps=maps, startup=False)
    r = _cli(p, ["--run-id", "P1", "--probe-startup", "--probe-timeout", "3", "--ready-poll-seconds", "0.05"],
             FAKE_RABBITMQCTL_QUEUES=before, FAKE_RABBITMQCTL_QUEUES_AFTER_ISO=after, FAKE_ISO_LOGS=_R_ISO_LOGS)
    f = p / ".bbtg/artifacts/test-env/listener-startup.json"
    return r, (json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}), _log(p)
_r, _pj, _pl = _rprobe("stock.q\t1\nrestock.q\t1\nrestock.q.TP1PRB00001\t1\n")
check("REQ-235b·I2: Rabbit 전용 — 공유 큐 consumers 불변 + 대상 <큐>.<tid> consumers ≥ 1 + 원래 큐 불증가 → isolation_ok true",
      (_r.returncode, _pj.get("injection_ok"), _pj.get("isolation_ok"), _pj.get("probe_queue"),
       any("listener-isolated" in l and "--app.rabbit.restock-queue=restock.q.TP1PRB00001" in l for l in _pl)), (0, True, True, "restock.q.TP1PRB00001", True))
_r, _pj, _pl = _rprobe("stock.q\t2\nrestock.q\t1\nrestock.q.TP1PRB00001\t1\n")
check("REQ-235b·I2: Rabbit 전용 — 비대상 컨테이너가 공유 큐 소비(stock.q 1→2) → isolation_ok false (exit 0)", (_r.returncode, _pj.get("isolation_ok")), (0, False))
_r, _pj, _pl = _rprobe("stock.q\t1\nrestock.q\t2\n")
check("REQ-235b·I2: Rabbit 전용 — 대상이 원래 큐를 소비(<큐>.<tid> 없음, restock.q 1→2) → isolation_ok false", (_r.returncode, _pj.get("isolation_ok")), (0, False))
_r, _pj, _pl = _rprobe("stock.q\t1\nrestock.q\t1\nrestock.q.TP1PRB00001\t0\n")
check("REQ-235b·I2: Rabbit 전용 — <큐>.<tid> consumers 0 → isolation_ok false", _pj.get("isolation_ok"), False)
_r, _pj, _pl = _rprobe("restock.q\t1\nrestock.q.TP1PRB00001\t1\n", maps=(_RISO,), before="restock.q\t1\n")
check("REQ-235b·I2: 공유 group·큐 증거가 하나도 없으면 isolation_ok false (공허한 true 금지)", (_r.returncode, _pj.get("isolation_ok")), (0, False))
_p = _proj(maps=(STATS,), startup=False)
_r, _pj = _probe(_p, FAKE_ISO_LOGS=_ISO_OK)
check("REQ-235b·I2: Kafka 폴백 전용(공유 group 없음) → isolation_ok false", (_r.returncode, _pj.get("injection_ok"), _pj.get("isolation_ok")), (0, True, False))

# 최종 리뷰 D100: 예기치 않은 예외(게이트 호출 TimeoutExpired)도 정리 후 exit 3 (traceback exit 1 아님)
_DRIVER = _TMP / "d100_driver.py"
_DRIVER.write_text("""import importlib.util, subprocess, sys
spec = importlib.util.spec_from_file_location("rlt_cli_d100", %r)
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
orig, seen = m._run, {"shared": False}
def fake(cmd, cwd=None, timeout=300, input_text=None):
    if "run" in cmd and "-d" in cmd:
        seen["shared"] = True
    if seen["shared"] and "/opt/kafka/bin/kafka-consumer-groups.sh" in cmd and "--describe" in cmd:
        raise subprocess.TimeoutExpired(cmd, timeout)
    return orig(cmd, cwd, timeout, input_text)
m._run = fake
import common_lib.shared_sut as ss                 # 공유 SUT 기동(start_shared)은 shared_sut.run_cmd 를 거친다 (3b §6.10 추출)
ss.run_cmd = fake
m.main(sys.argv[1:])
""" % str(_SKILL / "cli.py"), encoding="utf-8")
_p = _proj()
_r = subprocess.run([sys.executable, str(_DRIVER), "--project-dir", str(_p), "--docker-compose", "docker/docker-compose.yml"] + _args(),
                    capture_output=True, text=True, env=_env(_p), timeout=110)
_l = _log(_p)
check("REQ-230b·D100: 게이트 중 TimeoutExpired → exit 3 + 오류 출력 + traceback 없음",
      (_r.returncode, "TimeoutExpired" in _r.stdout, "Traceback" in _r.stderr), (3, True, False))
check("REQ-230b·D100: 예외 경로도 정리 — 공유 SUT stop/rm → 라벨 정리 → 레지스트리 스키마 DROP, 잔존 ∅",
      (_idx(_l, "stop -t 10 bbtg-R1-listener") >= 0, _idx(_l, "ps -aq --filter label=bbtg.run=R1") > _idx(_l, "stop -t 10 bbtg-R1-listener"),
       any("DROP DATABASE IF EXISTS `orderdb_TR1shr`" in l and "CREATE" not in l for l in _l), run_resources.read_registry(_reg(_p, "schemas.txt")),
       _idx(_l, "TESTS-START")), (True, True, True, set(), -1))

# Fix round 1 (#1): 프로브 정리 중 SIGINT → 정리(down -v)·JSON 기록이 끊기지 않는다 (라벨 없는 프로브 프로젝트 누수 방지)
_p = _proj(startup=False)
_r, _pj = _probe(_p, FAKE_ISO_LOGS=_ISO_OK, FAKE_SIGNAL_ON="rm -f bbtg-P1-probe-shared")
_pl = _log(_p)
_sig = _idx(_pl, "rm -f bbtg-P1-probe-shared")
check("Fix1: 프로브 teardown 중 SIGINT → 이후 정리 계속 (down -v --remove-orphans --rmi local + listener-startup.json 기록)",
      (_sig >= 0, _idx(_pl, "down -v --remove-orphans --rmi local", max(_sig, 0)) > _sig, sorted(k for k in rlt.PROBE_FIELDS if k in _pj) == sorted(rlt.PROBE_FIELDS)),
      (True, True, True))

# ================================================================ REQ-234 --build-override
_p = _proj(jar=None)
_r = _cli(_p, ["--build-override"] + (["--javac", JAVAC] if JAVAC else []))
check("REQ-234: jar 없음 → exit 3", (_r.returncode, "jar" in _r.stdout), (3, True))
_FIX_JAR = sorted((FIXTURE / "target").glob("order-listener-*.jar"))
_FIX_JAR = [j for j in _FIX_JAR if not j.name.endswith((".original", "-plain.jar"))]
if not _JDK17:
    skip("REQ-234a·b", "JDK 17+ javac/javap 없음 (JAVA_HOME 을 JDK 17+ 로 지정)")
elif not _FIX_JAR:
    skip("REQ-234a·b", "픽스처 jar 없음 — mvn -q -f tests/springboot-listener/pom.xml -DskipTests package")
else:
    _p = _proj(jar=None)
    (_p / "target").mkdir(exist_ok=True)
    _BROKER_LIBS = ("BOOT-INF/lib/spring-kafka-", "BOOT-INF/lib/kafka-clients-", "BOOT-INF/lib/spring-rabbit-", "BOOT-INF/lib/spring-amqp-",
                    "BOOT-INF/lib/amqp-client-")
    with zipfile.ZipFile(_FIX_JAR[-1]) as _zin, zipfile.ZipFile(_p / "target" / "app.jar", "w") as _zout:
        _dropped = 0
        for _info in _zin.infolist():
            if _info.filename.startswith(_BROKER_LIBS):
                _dropped += 1
                continue
            _zout.writestr(_info, _zin.read(_info.filename))
    _r = _cli(_p, ["--build-override", "--javac", JAVAC], timeout=110)
    _oj = _p / "docker" / "bbtg-override" / "override.jar"
    _names = set(zipfile.ZipFile(_oj).namelist()) if _r.returncode == 0 and _oj.exists() and _oj.stat().st_size > 10 else set()
    check("REQ-234a: override.jar = 2차 오버라이드 + ListenerIsolationConfig",
          (_r.returncode, sorted(n for n in _names if n.count("/") == 3 and "$" not in n and n.endswith(".class"))),
          (0, ["io/bbtg/override/BbtgOverrideConfig.class", "io/bbtg/override/InvokeRunner.class", "io/bbtg/override/ListenerIsolationConfig.class",
               "io/bbtg/override/NoopTaskScheduler.class"]))
    check("REQ-234a: 소스 docker/bbtg-override/src 복사 (ListenerIsolationConfig 포함)",
          sorted(p.name for p in (_p / "docker/bbtg-override/src/io/bbtg/override").glob("*.java")),
          ["BbtgOverrideConfig.java", "InvokeRunner.java", "ListenerIsolationConfig.java", "NoopTaskScheduler.java"])
    check("REQ-234b: Kafka·Rabbit jar 를 뺀 classpath 에서도 컴파일 (제거한 lib %d개)" % _dropped, (_dropped > 0, "io/bbtg/override/ListenerIsolationConfig.class" in _names), (True, True))
    _jp = subprocess.run([JAVAP, "-v", "-cp", str(_oj), "io.bbtg.override.ListenerIsolationConfig"], capture_output=True, text=True) if _names else None
    check("REQ-234a: javap major version 61 (--release 17)", "major version: 61" in (_jp.stdout if _jp else ""), True)

check("REQ-230b: 관측된 종료 코드 집합 ⊇ {0,1,3,4}", {0, 1, 3, 4} <= _SEEN_RC, True)

# ---------------------------------------------------------------- REQ-352a: shared_sut 추출 동일성 (3a 불변)
from common_lib import shared_sut as _ss  # noqa: E402
_MOVED = ["option_key", "rewrite_db", "parse_db_url", "compose_config", "service_env", "literal", "published_ports",
          "host_port", "port_open", "container_state", "logs_tail", "diagnostic_lines", "run_tests_interruptible",
          "report_shared_exit", "stop_shared", "schema_sys_props", "ddl_files_for"]
for _n in _MOVED:
    check("REQ-352a: rlt.%s is shared_sut.%s" % (_n, _n), getattr(rlt, _n) is getattr(_ss, _n), True)
for _alias, _n in (("_fail", "fail"), ("_run", "run_cmd"), ("_step", "step"), ("_interrupt_once", "interrupt_once")):
    check("REQ-352a: rlt.%s is shared_sut.%s" % (_alias, _n), getattr(rlt, _alias) is getattr(_ss, _n), True)
check("REQ-352a: State ⊂ SharedState", issubclass(rlt.State, _ss.SharedState), True)

# ---------------------------------------------------------------- 정리
_HTTP.shutdown()
for _s in (_KSOCK, _K2SOCK, _ASOCK):
    _s.close()
shutil.rmtree(_TMP, ignore_errors=True)

# ---------------------------------------------------------------- REQ-600b: --build-override 사전 검사 분리 (4d Task 5)
def _bo_precheck_5(module, fail_name, javac_major_value, release):
    """run_build_override 를 가짜 build_override 로 실행 → (build_override 도달 여부, 출력). javac·jar 탐지는 monkeypatch."""
    import contextlib as _cl, io as _io, types as _ty
    reached = []

    class _Reached(Exception):
        pass

    def _fake_build(*args, **kwargs):
        reached.append((args, kwargs))
        raise _Reached()

    names = ("find_javac", "javac_major", "_build_ctx", "build_override")   # 4d Task 16: 빌드 판정·jar 탐색은 executor_build 컨텍스트(_build_ctx)
    saved = {name: getattr(module, name) for name in names}
    module.find_javac = lambda explicit="": "/fake/javac"
    module.javac_major = lambda javac: javac_major_value
    module._build_ctx = lambda *a, **k: _ty.SimpleNamespace(build="maven", module=None, find_jar=lambda: Path("app.jar"), artifact_dir=lambda: None,
                                                           artifact_hint=lambda: "target/app.jar", package_text=lambda: "mvn -q -DskipTests package")
    module.build_override = _fake_build
    out = _io.StringIO()
    try:
        with _cl.redirect_stdout(out):
            module.run_build_override(_ty.SimpleNamespace(javac="", java_release=release), Path(tempfile.mkdtemp()))
    except (_Reached, SystemExit):
        pass
    finally:
        for name, value in saved.items():
            setattr(module, name, value)
    return bool(reached), out.getvalue(), (reached[0][1].get("tool_major") if reached else None)


_bo_ok5 = _bo_precheck_5(rlt, "_fail", 17, 8)
_bo_old5 = _bo_precheck_5(rlt, "_fail", 11, 17)
_bo_r7 = _bo_precheck_5(rlt, "_fail", 17, 7)
check("REQ-600b: --build-override precheck accepts release 8 with javac 17 (reaches build_override), rejects javac 11, rejects release 7",
      (_bo_ok5[0], _bo_ok5[2], _bo_old5[0], "17" in _bo_old5[1] and "javac 11" in _bo_old5[1], _bo_r7[0], "SUT 대상 Java 7 < 8" in _bo_r7[1]),
      (True, 17, False, True, False, True))
check("REQ-600b: rlt MIN_TOOL_JAVAC/MIN_TARGET_RELEASE split (17 / 8)", (rlt.MIN_TOOL_JAVAC, rlt.MIN_TARGET_RELEASE), (17, 8))

def _boot_app6(version):
    root = Path(tempfile.mkdtemp(prefix="rlt-boot-"))
    parent = ("<parent><groupId>org.springframework.boot</groupId><artifactId>spring-boot-starter-parent</artifactId>%s</parent>" % (("<version>%s</version>" % version) if version else ""))
    (root / "pom.xml").write_text("<project>%s</project>" % parent, encoding="utf-8")
    return root


_UNV = "unverified_runtime: boot2 (listener pipeline verified on Boot 3 only)"
check("REQ-586c: boot2 → warnings contains unverified_runtime: boot2 (listener pipeline verified on Boot 3 only), not blocked",
      (rlt.runtime_warnings(_boot_app6("2.7.18")), rlt.runtime_warnings(_boot_app6("3.2.5")), rlt.runtime_warnings(_boot_app6(None)), rlt.runtime_warnings(Path(tempfile.mkdtemp()))),
      ([_UNV], [], [], []))

# 4d Task 16: 실행기 빌드 어댑터 이행 (REQ-599a·c·d, 604b, 589c, 600a — 공통 정의 common_lib/selftest_parts/executors.py)
from common_lib.selftest_parts import executors as _sp_exec  # noqa: E402
try:
    _sp_exec.run(check, _skips, "run-listener-tests")
    _sp_exec.run_final_fixes(check, "run-listener-tests")   # 4d 최종 리뷰 수정 (final-fix I-4·I-5)
except Exception:  # noqa: BLE001 — 미구현·회귀를 실패 한 줄로 남긴다 (traceback 꼬리)
    import traceback as _tb16
    check("Task 16 executor selftest part runs without exception (run-listener-tests)", _tb16.format_exc()[-1200:], None)

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed:
        print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
for name, reason in _skips:
    print("  ⏭  SKIP %s — %s" % (name, reason))
print("run-listener-tests selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
sys.exit(0 if ok == total else 1)
