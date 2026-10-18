#!/usr/bin/env python3
"""run-listener-tests — 메시지 리스너(@KafkaListener/@RabbitListener) 블랙박스 테스트 실행기 (3a spec §3.2, §4.2, §4.5, §8).

  --build-override  2차 오버라이드 소스 + ListenerIsolationConfig → docker/bbtg-override/override.jar (REQ-234)
  --probe-startup   별도 compose 프로젝트에서 공유 SUT 준비·폴백 기동·격리 실측 → listener-startup.json (REQ-235)
  (기본)            정적 precheck → 기반 서비스 기동(이미 떠 있으면 손대지 않음) → 런타임 precheck(포트·management·스키마 권한·LAG)
                    → 패키징·이미지 빌드 → 토픽 사전 생성 → 공유 SUT(run 스키마 + `listener`) + 준비 게이트 → JUnit
                    → (finally) 공유 SUT 종료 보고·LAG 경고·정지 → 라벨 컨테이너 정리 → [중단이면 브로커 자원·스키마 정리]
                    → 누수 검사(컨테이너·스키마·브로커 자원, exit 4 — 삭제하지 않음) → 실행기가 띄운 기반 서비스만 내림
  종료 코드: 0 green, 1 테스트 실패(타임아웃·0건·공유 SUT 테스트 중 종료 포함), 3 precheck·준비 실패·예기치 않은 예외, 4 누수,
  130 중단(SIGINT/SIGTERM).

정리 소유권: 실행기는 자기가 띄운 것(공유 SUT, 라벨 컨테이너, run 스키마, 레지스트리 브로커 자원, 직접 `up` 한 기반 서비스)만 내린다.
기반 서비스가 이미 떠 있었다면(E2E 하네스·사용자) 내리지 않는다. `--keep-infra` 는 실행기가 띄운 기반 서비스도 남긴다.
공용 함수는 common_lib.coverage_tools(1차)·common_lib.run_resources(2차·3a)에 있다 (복제 금지).
"""
from __future__ import annotations
import argparse, base64, json, os, re, secrets, shutil, signal, socket, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request, uuid, zipfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from typing import NoReturn
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    detect_build_system, load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version,
    compose_cmd, compose_dir, build_sys_props, build_test_command, parse_test_counts, generate_report, print_summary, redact_sys_props,
    redact_text, precheck_compose, EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK,
    normalize_project_name, valid_run_id, parallelism_props, tag_props, package_command, prepare_run_dir, run_exec_files,
    tail_lines, build_batch_sys_props, leak_check, run_step, kill_process_group, drain_after_kill)
from common_lib.startup_probe import recommended_allowance, manifest_is_boot_loader, find_app_jar, append_registry, ProbeError  # noqa: E402
from common_lib.run_resources import (  # noqa: E402
    schema_prefix, show_databases_sql, filter_run_schemas, read_registry, mysql_command, drop_registered_schemas, schema_precheck,
    build_override, detect_java_release, find_javac, javac_major, merge_run_exec, OverrideBuildError, MIN_RELEASE, _SCHEMA_NAME_RX, _mysql,
    read_resources, filter_run_names, broker_cleanup_plan, parse_group_describe, group_ready, lagging_partitions, kafka_cli, rabbitmqctl)

BOOT_LAUNCHERS = ("org.springframework.boot.loader.launch.JarLauncher", "org.springframework.boot.loader.launch.PropertiesLauncher",
                  "org.springframework.boot.loader.launch.WarLauncher", "org.springframework.boot.loader.JarLauncher",
                  "org.springframework.boot.loader.PropertiesLauncher", "org.springframework.boot.loader.WarLauncher")
LISTENER_OVERRIDE = Path(__file__).resolve().parent.parent / "generate-listener-tests" / "templates" / "override" / "io" / "bbtg" / "override"
LISTENER_OVERRIDE_SOURCES = (LISTENER_OVERRIDE / "ListenerIsolationConfig.java",)
STARTUP_JSON = ".bbtg/artifacts/test-env/listener-startup.json"
RUNS_DIR = ".bbtg/artifacts/batch-runs"
BATCH_MAP_DIR = ".bbtg/artifacts/batch-map"
TEST_SUFFIX = "ListenerBlackBoxTest"
SHARED_MODES = ("shared_correlated", "serialized")
BASE_SERVICES = ("db", "wiremock", "kafka", "rabbitmq")
READY_GATE_MSG = "준비 게이트 시한 초과"          # E2E-L19 가 찾는 정본 문구 (REQ-232c)
LOG_TAIL = 80
EXIT_INTERRUPTED = 130
SHARED_EXEC_TID = "SHRD0000"                     # 공유 SUT exec 이름 batch-T<runId>SHRD0000.exec — run_exec_files 의 tid 형식과 맞춘다
DISABLE_ARGS = ["--spring.batch.job.enabled=false", "--spring.quartz.auto-startup=false"]   # 동거 작업 무력화 (2차 §2.2)


# ---------------------------------------------------------------- 입력 해석

def load_listener_maps(batch_map_dir: Path) -> list:
    """batch-map 디렉터리의 kind == message_listener 만 (파일명 순). 각 dict 에 `_stem` 을 붙인다."""
    out = []
    for f in sorted(Path(batch_map_dir).glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("kind") == "message_listener":
            data["_stem"] = f.stem
            out.append(data)
    return out


def _class_names(test_classes: str) -> list:
    return [c.strip().split("#")[0].split(".")[-1] for c in (test_classes or "").split(",") if c.strip()]


def select_maps(maps: list, test_classes: str):
    """테스트 클래스 → 대상 batch-map. 클래스명은 `<pascal_name>ListenerBlackBoxTest`(접미 변형 `…Copy1` 포함).
    지정이 없거나 batch-map 에 대응하지 않는 클래스(진단 테스트 등)가 있으면 지원 batch-map 전체를 대상으로 본다(보수적).
    Returns: (selected, unmatched_class_names)"""
    supported = [m for m in maps if m.get("generation") != "unsupported"]
    names = _class_names(test_classes)
    if not names:
        return supported, []
    picked, unmatched = [], []
    for n in names:
        hits = [m for m in supported if m.get("pascal_name") and n.startswith(m["pascal_name"] + TEST_SUFFIX)]
        if not hits:
            unmatched.append(n)
        for m in hits:
            if m not in picked:
                picked.append(m)
    return (supported if unmatched else picked), unmatched


def mode_of(m: dict) -> str:
    return (m.get("isolation") or {}).get("mode") or "serialized"


def shared_maps_of(maps: list) -> list:
    return [m for m in maps if mode_of(m) in SHARED_MODES]


def isolated_maps_of(maps: list) -> list:
    return [m for m in maps if mode_of(m) == "isolated_instance"]


def kafka_group(m: dict):
    return (m.get("group") or {}).get("id") if m.get("broker") == "kafka" else None


def kafka_topics_of(m: dict) -> list:
    """구독 토픽 = destination.name + extra_topics (REQ-232e)."""
    dest = m.get("destination") or {}
    return [t for t in [dest.get("name")] + list(dest.get("extra_topics") or []) if t]


def rabbit_queue_of(m: dict):
    """(vhost, 큐) — rabbit.routes.input.queue, 없으면 destination.name."""
    route = (((m.get("rabbit") or {}).get("routes") or {}).get("input") or {})
    return route.get("vhost") or "/", route.get("queue") or (m.get("destination") or {}).get("name")


def precreate_topic_names(maps: list) -> list:
    """입력·DLT·회신 토픽 (REQ-233e). 공유 SUT 는 모든 리스너를 띄우므로 로드된 Kafka batch-map 전체가 대상이다."""
    names = []
    for m in maps:
        if m.get("broker") != "kafka":
            continue
        names += kafka_topics_of(m)
        dlt = ((m.get("error_handling") or {}).get("dlt") or {}).get("topic")
        reply = (m.get("reply") or {}).get("destination")
        names += [t for t in (dlt, reply) if t]
    return [t for t in dict.fromkeys(names) if re.fullmatch(r"[\w.\-]+", t)]


def option_key(arg: str):
    eq = arg.find("=") if arg else -1
    return arg[:eq + 1] if arg and arg.startswith("--") and eq > 2 else None


def shared_sut_args(maps: list, props) -> tuple:
    """공유 SUT 인자 = 무력화 인자 + 공유 모드 batch-map shared_overrides[] 합집합 + --prop (REQ-231d).
    같은 키·같은 값은 1개만, 다른 값이면 먼저 나온 값을 쓰고 경고. --prop 은 같은 키를 대체한다(경고). Returns: (args, warnings)"""
    out, warns, by_key = [], [], {}

    def add(arg, origin, replace=False):
        key = option_key(arg)
        if key is None:
            if arg not in out:
                out.append(arg)
            return
        if key in by_key:
            prev = out[by_key[key]]
            if prev == arg:
                return
            if not replace:
                warns.append("공유 SUT 인자 충돌 %s: %s 유지, %s(%s) 무시" % (key, prev, arg, origin))
                return
            warns.append("공유 SUT 인자 %s 를 --prop 값으로 대체: %s → %s" % (key, prev, arg))
            out[by_key[key]] = arg
            return
        by_key[key] = len(out)
        out.append(arg)

    for arg in DISABLE_ARGS:
        add(arg, "기본")
    for m in shared_maps_of(maps):
        for arg in m.get("shared_overrides") or []:
            add(str(arg), m.get("_stem") or m.get("name"))
    for p in props or []:
        add(p if p.startswith("--") else "--" + p, "--prop", replace=True)
    return out, warns


def rewrite_db(url: str, name: str) -> str:
    """JDBC URL 의 DB 명을 바꾸고 세션 TZ 를 UTC 로 고정 (Java TestSchema.rewriteDb 와 같은 규칙)."""
    new = re.sub(r"(jdbc:(?:mysql|mariadb)://[^/]+/)[^?]+", lambda mo: mo.group(1) + name, url or "", count=1)
    if "connectionTimeZone=" not in new and "timezone=" not in new:
        new += ("&" if "?" in new else "?") + "connectionTimeZone=UTC"
    return new


def parse_db_url(url: str):
    m = re.match(r"jdbc:(\w+)://[^/]+/([^?;/]+)", url or "")
    return (None, None) if not m else (("mariadb" if m.group(1) == "mariadb" else m.group(1)), m.group(2))


def compose_config(compose_path: Path, docker_cmd=("docker",), extra_files=()) -> dict:
    files = []
    for f in [compose_path] + list(extra_files):
        files += ["-f", str(f)]
    try:
        p = subprocess.run(list(docker_cmd) + ["compose"] + files + ["config", "--no-interpolate", "--format", "json"],
                           capture_output=True, text=True, timeout=120)
        return json.loads(p.stdout) if p.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def service_env(cfg: dict, service: str) -> dict:
    env = ((cfg.get("services") or {}).get(service) or {}).get("environment") or {}
    if isinstance(env, list):
        env = dict(e.split("=", 1) if "=" in e else (e, "") for e in env)
    return env


def literal(value) -> str:
    return value if isinstance(value, str) and "${" not in value else ""


def published_ports(cfg: dict, service: str) -> dict:
    """{컨테이너 포트: 호스트 포트} (compose 정규화 모델의 long 문법)."""
    out = {}
    for p in ((cfg.get("services") or {}).get(service) or {}).get("ports") or []:
        if isinstance(p, dict) and p.get("published"):
            try:
                out[int(p.get("target"))] = int(str(p["published"]).split("-")[0])
            except (TypeError, ValueError):
                continue
    return out


def host_port(addr: str, default_port: int):
    addr = (addr or "").strip()
    if "://" in addr:
        u = urllib.parse.urlsplit(addr)
        return u.hostname or "localhost", u.port or default_port
    host, _, port = addr.rpartition(":")
    return (host or "localhost"), int(port) if port.isdigit() else default_port


def rabbit_ctl_applicable(rabbit_url: str, published):
    """Rabbit 장벽의 실시간 소스(compose rabbitmq 의 rabbitmqctl)를 써도 되는가 — --rabbit-url 이 바로 그 브로커일 때만.
    published: compose rabbitmq 의 {컨테이너 포트: 호스트 포트} (서비스 없으면 None). Returns: (bool, 사유).
    다른 브로커로 발행하면서 compose 브로커의 같은 이름 큐(0/0)를 읽으면 처리 전인데 완료로 판정한다."""
    if published is None:
        return False, "compose 에 rabbitmq 서비스 없음"
    host, port = host_port(rabbit_url, 5672)
    amqp = published.get(5672)
    if host not in ("localhost", "127.0.0.1"):
        return False, "--rabbit-url 호스트 %s 가 compose rabbitmq(localhost) 가 아님" % host
    if amqp is None or port != amqp:
        return False, "--rabbit-url 포트 %s 가 compose rabbitmq AMQP 게시 포트(%s)와 다름" % (port, amqp if amqp is not None else "없음")
    return True, ""


def port_open(host: str, port: int, timeout: float = 3.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def load_startup(project_dir: Path):
    f = project_dir / STARTUP_JSON
    if not f.is_file():
        return None
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        return {"_invalid": True}


# ---------------------------------------------------------------- RabbitMQ management

class Mgmt:
    """management HTTP API (기본 자격은 --rabbit-url 의 user:pass, 없으면 guest:guest)."""

    def __init__(self, mgmt_url: str, rabbit_url: str):
        self.base = (mgmt_url or "").rstrip("/")
        u = urllib.parse.urlsplit(rabbit_url or "")
        user, pw = urllib.parse.unquote(u.username or "guest"), urllib.parse.unquote(u.password or "guest")
        self.auth = "Basic " + base64.b64encode(("%s:%s" % (user, pw)).encode()).decode()

    def get(self, path: str, timeout: float = 5.0):
        req = urllib.request.Request(self.base + path, headers={"Authorization": self.auth})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "null")

    def consumers(self, vhost: str, queue: str):
        try:
            data = self.get("/api/queues/%s/%s" % (urllib.parse.quote(vhost, safe=""), urllib.parse.quote(queue, safe="")))
        except (urllib.error.URLError, OSError, ValueError):
            return None
        return data.get("consumers") if isinstance(data, dict) else None

    def queue_names(self) -> list:
        data = self.get("/api/queues")
        return [q.get("name", "") for q in data or [] if isinstance(q, dict)]


def ctl_consumers(base: list):
    """rabbitmqctl 로 큐 consumers 를 읽는 함수 (호스트 포트가 없는 프로브 프로젝트용)."""
    def _get(vhost, queue):
        p = subprocess.run(rabbitmqctl(base, "-q", "list_queues", "-p", vhost, "--no-table-headers", "name", "consumers"),
                           capture_output=True, text=True, timeout=60)
        for line in (p.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == queue and parts[-1].isdigit():
                return int(parts[-1])
        return None
    return _get


# ---------------------------------------------------------------- 실행 상태·출력

class State:
    def __init__(self):
        self.base = None                # compose 기본 명령
        self.cwd = None
        self.run_id = ""
        self.registry = None            # schemas.txt
        self.resources = None           # resources.txt
        self.mysql_cmd = None
        self.dialect = None
        self.schema_base = ""
        self.services = set()
        self.owned = []                 # 실행기가 up 한 기반 서비스
        self.keep_infra = False
        self.shared = None              # {"name", "schema", "stopped", "dropped"}
        self.shared_maps = []
        self.precreated = []            # 이번 run 이 Created 한 토픽
        self.infra_ready = False        # 런타임 precheck 통과 → 누수 검사 대상
        self.interrupted = False
        self.timed_out = False
        self.aborted = False            # 예기치 않은 예외 → 중단 경로 정리 (D100)
        self.label_leaks = []
        self.leaks = []
        self.mgmt = None
        self.active = False             # 기반 서비스 단계 진입 — 이후 종료 경로는 컨테이너 정리·누수 검사를 거친다


def _fail(msg: str, code: int = EXIT_PRECHECK) -> NoReturn:
    print("❌ %s" % redact_text(msg))
    sys.exit(code)


def _interrupt_once(signum, frame):
    """SIGINT/SIGTERM → 이후 시그널을 무시하고 KeyboardInterrupt 로 finally teardown 을 거치게 한다 (2차 run-scheduled-job 과 같은 패턴)."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt()


def _run(cmd, cwd=None, timeout=300, input_text=None):
    return subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout, input=input_text)


def container_state(name: str):
    """(status, exit_code, oom_killed) — inspect 실패면 (None, None, None)."""
    try:
        p = _run(["docker", "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}} {{.State.OOMKilled}}", name], timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None, None, None
    parts = (p.stdout or "").split()
    if p.returncode != 0 or len(parts) < 3:
        return None, None, None
    return parts[0], parts[1], parts[2]


def logs_tail(name: str, n: int = LOG_TAIL) -> str:
    try:
        p = _run(["docker", "logs", "--tail", str(n), name], timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return redact_text(tail_lines((p.stdout or "") + (p.stderr or ""), n))


# ---------------------------------------------------------------- 준비 게이트 (REQ-232)

class Gate:
    """공유 SUT 준비 게이트. kafka: group describe(+state) → group_ready, rabbit: consumers ≥ 1, 매 루프 컨테이너 상태."""

    def __init__(self, base: list, cwd, container: str, maps: list, rabbit_consumers, interval: float):
        self.base, self.cwd, self.container, self.interval = base, cwd, container, interval
        self.rabbit_consumers = rabbit_consumers
        self.groups = {}
        self.queues = {}
        for m in maps:
            g = kafka_group(m)
            if g:
                self.groups.setdefault(g, {"topics": [], "reset": (m.get("group") or {}).get("auto_offset_reset") or "latest"})
                for t in kafka_topics_of(m):
                    if t not in self.groups[g]["topics"]:
                        self.groups[g]["topics"].append(t)
            elif m.get("broker") == "rabbitmq":
                vhost, q = rabbit_queue_of(m)
                if q:
                    self.queues[(vhost, q)] = True
        self.partition_counts = {}

    def describe(self, group: str) -> dict:
        """파티션 표 + --state 를 동시에 조회한다 (docker exec 마다 Kafka CLI JVM 기동 1~3초)."""
        with ThreadPoolExecutor(max_workers=2) as ex:
            fd = ex.submit(_run, kafka_cli(self.base, "kafka-consumer-groups.sh", "--describe", "--group", group), self.cwd, 120)
            fs = ex.submit(_run, kafka_cli(self.base, "kafka-consumer-groups.sh", "--describe", "--group", group, "--state"), self.cwd, 120)
            d, s = fd.result(), fs.result()
        return parse_group_describe("%s\n%s\n\n%s\n%s" % (d.stdout, d.stderr, s.stdout, s.stderr))

    def _counts(self, topics):
        for t in topics:
            if t in self.partition_counts:
                continue
            p = _run(kafka_cli(self.base, "kafka-topics.sh", "--describe", "--topic", t), self.cwd, timeout=120)
            m = re.search(r"PartitionCount:\s*(\d+)", p.stdout or "")
            if m:
                self.partition_counts[t] = int(m.group(1))
        return self.partition_counts

    def pending(self) -> list:
        """group 별 describe 를 병렬로 돌린다 (직렬이면 group 6개 × 2회 × 1~3초 = 한 바퀴 ~20초). 판정·순서는 직렬과 같다."""
        out = []
        groups = list(self.groups.items())
        for _g, info in groups:
            self._counts(info["topics"])                                  # 파티션 수는 한 번만 (캐시)
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(groups)))) as ex:
            described = list(ex.map(lambda gi: self.describe(gi[0]), groups))
        for (g, info), parsed in zip(groups, described):
            ok, why = group_ready(parsed, info["topics"], info["reset"], self._counts(info["topics"]))
            if not ok:
                out.append("group %s (%s)" % (g, why))
        for (vhost, q) in self.queues:
            n = self.rabbit_consumers(vhost, q)
            if n is None or n < 1:
                out.append("queue %s (consumers=%s)" % (q, n))
        return out

    def wait(self, timeout: float) -> float:
        """준비까지 걸린 초. 컨테이너 exited → 즉시 ProbeError(exit 3, REQ-232f), 시한 초과 → ProbeError(REQ-232c)."""
        t0 = time.time()
        deadline = t0 + timeout
        while True:
            status, code, oom = container_state(self.container)
            if status in ("exited", "dead"):
                raise ProbeError("공유 SUT 컨테이너 %s 가 준비 전에 종료됨: exit=%s OOMKilled=%s — 준비 게이트를 기다리지 않고 중단\n%s"
                                 % (self.container, code, oom, logs_tail(self.container)))
            pend = self.pending()
            if not pend:
                return time.time() - t0
            if time.time() >= deadline:
                raise ProbeError("%s (%ds): 미준비 %s\n%s" % (READY_GATE_MSG, int(timeout), ", ".join(pend), logs_tail(self.container)))
            time.sleep(self.interval)


# ---------------------------------------------------------------- --build-override (REQ-234)

def run_build_override(a, project_dir: Path) -> None:
    build = detect_build_system(project_dir)
    if find_app_jar(project_dir) is None:
        _fail("빌드 산출물 jar 없음(target/*.jar 또는 build/libs/*.jar) — 먼저 패키징하세요: %s" % " ".join(package_command(build)))
    javac = find_javac(a.javac)
    major = javac_major(javac) if javac else 0
    if major < MIN_RELEASE:
        _fail("호스트 JDK %d+ 의 javac 가 필요합니다 (현재 %s) — JAVA_HOME 을 JDK 17+ 로 지정하거나 --javac 로 경로를 주세요"
              % (MIN_RELEASE, ("javac %d" % major) if major else "javac 없음"))
    release = a.java_release or detect_java_release(project_dir, build)
    if release < MIN_RELEASE:
        _fail("SUT 대상 Java %d < %d — 오버라이드 소스는 Spring Framework 6/Boot 3(JDK 17+) 전제입니다" % (release, MIN_RELEASE))
    if release > major:
        _fail("--release %d 이 호스트 javac %d 보다 높습니다 — 더 새 JDK 를 지정하세요" % (release, major))
    try:
        out = build_override(project_dir, build, release, javac, extra_sources=LISTENER_OVERRIDE_SOURCES)
    except OverrideBuildError as exc:
        _fail(str(exc))
    with zipfile.ZipFile(out) as z:
        classes = sorted(n for n in z.namelist() if n.endswith(".class") and "$" not in n)
    print("  ✅ override.jar (javac --release %d, 2차 오버라이드 + ListenerIsolationConfig): %s" % (release, out))
    for n in classes:
        print("     %s" % n)


# ---------------------------------------------------------------- --probe-startup (REQ-235)

PROBE_FIELDS = ("injection_ok", "isolation_ok", "shared_ready_seconds", "isolated_ready_seconds", "grant_ok", "recommended_allowance_seconds")
_READY_RX = re.compile(r"BBTG_LISTENER_READY\s+(.*)")


def probe_allowance(isolated_ready_seconds: float, parallelism: int) -> int:
    """REQ-235d: clamp(ceil(isolated_ready_seconds × 2 × (1 + 병렬도/4)), 10, 120) — 산식 단일 정의는 startup_probe.recommended_allowance."""
    return recommended_allowance(isolated_ready_seconds, parallelism)


def probe_target(maps: list):
    """폴백 실측 대상 1개: isolated_instance Kafka → isolated_instance → Kafka → 첫 batch-map."""
    for pred in (lambda m: mode_of(m) == "isolated_instance" and m.get("broker") == "kafka", lambda m: mode_of(m) == "isolated_instance",
                 lambda m: m.get("broker") == "kafka", lambda m: True):
        for m in maps:
            if pred(m):
                return m
    return None


def _ready_fields(line: str) -> dict:
    return dict(kv.split("=", 1) for kv in line.split() if "=" in kv)


def run_probe(a, project_dir: Path, run_id: str) -> int:
    cdir = compose_dir(a.docker_compose, project_dir)
    compose_path = project_dir / a.docker_compose
    out_path = project_dir / STARTUP_JSON
    maps = load_listener_maps(project_dir / a.batch_map_dir)
    if not maps:
        _fail("batch-map(kind=message_listener) 없음: %s — 먼저 inspect-batch --listener 를 실행하세요" % (project_dir / a.batch_map_dir))
    jar = find_app_jar(project_dir)
    if jar is None:
        _fail("빌드 산출물 jar 없음(target/*.jar 또는 build/libs/*.jar) — 먼저 패키징하세요 (%s)" % " ".join(package_command(detect_build_system(project_dir))))
    boot, not_boot = manifest_is_boot_loader(jar)
    if boot and not (cdir / "bbtg-override" / "override.jar").is_file():
        _fail("%s 없음 — 먼저 run-listener-tests --build-override 를 실행하세요" % (cdir / "bbtg-override" / "override.jar"))
    parallelism = a.batch_parallelism or 2
    run_dir = prepare_run_dir(project_dir / RUNS_DIR / run_id, launch_mode=True)
    registry = run_dir / "schemas.txt"
    result = {k: None for k in PROBE_FIELDS}
    result.update(injection_ok=False, isolation_ok=False, grant_ok=False)
    extra = {}
    project = "bbtgprobe%s" % uuid.uuid4().hex[:8]
    tmp = Path(tempfile.mkdtemp(prefix="bbtg-lprobe-"))
    names = {"shared": "bbtg-%s-probe-shared" % run_id, "iso": "bbtg-%s-probe-iso" % run_id}
    label = ["--label", "bbtg.run=%s" % run_id]
    state = {"reserved": False, "mysql_root": None, "probe_db": None, "base": None}
    failure = None
    print("  리스너 기동 프로브: run-id=%s, compose 프로젝트 %s, 병렬도 %d" % (run_id, project, parallelism))
    try:
        cfg0 = compose_config(compose_path)
        services = (cfg0.get("services") or {})
        off = [s for s in BASE_SERVICES if s in services]
        override = tmp / "ports-off.yml"
        override.write_text("services:\n" + "".join("  %s:\n    ports: !reset []\n" % s for s in off), encoding="utf-8")
        base = ["docker", "compose", "-f", str(compose_path), "-f", str(override), "--project-directory", str(cdir), "-p", project,
                "--profile", "listener"]
        state["base"] = base
        need = ["db", "listener"] + (["listener-isolated"] if boot else []) + sorted({"kafka" if m.get("broker") == "kafka" else "rabbitmq" for m in maps})
        missing = [s for s in need if s not in services]
        if missing:
            raise ProbeError("compose 에 서비스 %s 없음" % ", ".join(missing))
        env = service_env(cfg0, "listener")
        url_m = re.match(r"jdbc:(\w+)://[^/]+/(\w+)", literal(env.get("SPRING_DATASOURCE_URL")))
        if not url_m:
            raise ProbeError("listener 서비스에 SPRING_DATASOURCE_URL(리터럴) 없음")
        db_type, db_name = url_m.group(1), url_m.group(2)
        user, password = literal(env.get("SPRING_DATASOURCE_USERNAME")), literal(env.get("SPRING_DATASOURCE_PASSWORD"))
        if not re.fullmatch(r"[\w.@-]+", user or ""):
            raise ProbeError("DB 사용자명이 없거나 허용되지 않는 문자가 있음: %r" % user)
        root_pw = literal(service_env(cfg0, "db").get("MYSQL_ROOT_PASSWORD")) or a.db_admin_password or "root_pass"
        built = _run(base + ["build", "listener"] + (["listener-isolated"] if boot else []), cdir, timeout=900)
        if built.returncode != 0:
            raise ProbeError("이미지 빌드 실패: %s" % (built.stderr or built.stdout)[-400:])
        up = _run(base + ["up", "-d", "--wait"] + off, cdir, timeout=600)
        if up.returncode != 0:
            raise ProbeError("기반 서비스 기동 실패: %s" % (up.stderr or up.stdout)[-400:])
        client = "mariadb" if db_type == "mariadb" else "mysql"
        mysql_root = base + ["exec", "-T", "db", client, "-uroot", "-p" + root_pw]
        probe_db = "%s_probe" % db_name
        state.update(mysql_root=mysql_root, probe_db=probe_db)
        url = "jdbc:%s://db:3306/%s?%s" % (db_type, db_name, "timezone=UTC" if db_type == "mariadb" else "connectionTimeZone=UTC")
        if db_type in ("mysql", "mariadb"):
            append_registry(registry, "+" + probe_db)
            state["reserved"] = True
            if _run(mysql_root + ["-e", "DROP DATABASE IF EXISTS `%s`; CREATE DATABASE `%s`; GRANT ALL ON `%s`.* TO '%s'@'%%';"
                                  % (probe_db, probe_db, probe_db, user)], cdir).returncode != 0:
                raise ProbeError("프로브 스키마 생성/GRANT 실패")
            for f in ddl_files_for(maps, project_dir, cdir):
                if _run(mysql_root + [probe_db], cdir, input_text=f.read_text(encoding="utf-8")).returncode != 0:
                    raise ProbeError("DDL 적용 실패: %s" % f.name)
            result["grant_ok"] = _run(base + ["exec", "-T", "db", client, "-u" + user, "-p" + password, probe_db, "-e", "SELECT 1"], cdir).returncode == 0
            url = rewrite_db(url, probe_db)
        else:
            result["grant_ok"] = None
        for t in precreate_topic_names(maps):
            _run(kafka_cli(base, "kafka-topics.sh", "--create", "--if-not-exists", "--topic", t, "--partitions", "1", "--replication-factor", "1"), cdir)
        # ① 공유 SUT 준비 게이트까지
        sargs, _w = shared_sut_args(maps, a.prop)
        r1 = _run(base + ["run", "-d", "--name", names["shared"]] + label + ["listener", "--spring.datasource.url=" + url] + sargs, cdir)
        if r1.returncode != 0:
            raise ProbeError("공유 SUT 기동 실패: %s" % (r1.stderr or r1.stdout)[-300:])
        rabbit_get = ctl_consumers(base)
        gate = Gate(base, cdir, names["shared"], shared_maps_of(maps), rabbit_get, a.ready_poll_seconds)
        result["shared_ready_seconds"] = round(gate.wait(a.probe_timeout), 1)
        if not boot:
            extra["error"] = not_boot
            print("  ⚠️  비-Boot jar (%s) — injection_ok=false, isolation_ok=false (isolated_instance 불가 → serialized)" % not_boot)
            return 0
        # ② 폴백 인스턴스 1개 → BBTG_LISTENER_READY
        target = probe_target(maps)
        tid = "T%sPRB00001" % run_id
        orig_group = kafka_group(target)
        before = {g: gate.describe(g).get("members") for g in gate.groups}
        # Rabbit 증거 (I2): 공유 큐 consumers + 대상의 원래 큐 consumers (폴백이 원래 큐를 소비하면 늘어난다)
        t_vhost, t_queue = rabbit_queue_of(target) if target.get("broker") == "rabbitmq" else ("/", None)
        qkeys = list(gate.queues) + ([(t_vhost, t_queue)] if t_queue and (t_vhost, t_queue) not in gate.queues else [])
        before_q = {k: rabbit_get(*k) for k in qkeys}
        iso_args = ["--spring.main.sources=io.bbtg.override.BbtgOverrideConfig,io.bbtg.override.ListenerIsolationConfig",
                    "--bbtg.invoke.target=none", "--bbtg.invoke.exit=false", "--bbtg.listener.target=%s" % target["name"],
                    "--bbtg.listener.group-suffix=.%s" % tid, "--spring.datasource.url=" + url, "--spring.kafka.consumer.auto-offset-reset=earliest"]
        dest = target.get("destination") or {}
        if dest.get("externalized") and dest.get("property") and dest.get("name"):
            iso_args.append("--%s=%s.%s" % (dest["property"], dest["name"], tid))
            if target.get("broker") == "kafka":
                _run(kafka_cli(base, "kafka-topics.sh", "--create", "--if-not-exists", "--topic", "%s.%s" % (dest["name"], tid),
                               "--partitions", "1", "--replication-factor", "1"), cdir)
        iso_args += sargs
        extra.update(target=target["name"], probe_tid=tid)
        t0 = time.time()
        r2 = _run(base + ["run", "-d", "--name", names["iso"]] + label + ["listener-isolated"] + iso_args, cdir)
        if r2.returncode != 0:
            raise ProbeError("폴백 인스턴스(listener-isolated) 기동 실패: %s" % (r2.stderr or r2.stdout)[-300:])
        ready = None
        while time.time() - t0 < a.probe_timeout:
            logs = _run(["docker", "logs", names["iso"]], timeout=60)
            m = _READY_RX.search((logs.stdout or "") + (logs.stderr or ""))
            if m:
                ready = _ready_fields(m.group(1))
                break
            status, code, _oom = container_state(names["iso"])
            if status in ("exited", "dead"):
                raise ProbeError("폴백 인스턴스가 BBTG_LISTENER_READY 전에 종료됨 (exit=%s)\n%s" % (code, logs_tail(names["iso"])))
            time.sleep(a.ready_poll_seconds)
        if ready is None:
            raise ProbeError("폴백 인스턴스 BBTG_LISTENER_READY 미출력 (%ds)\n%s" % (a.probe_timeout, logs_tail(names["iso"])))
        if ready.get("result") == "ERROR":
            raise ProbeError("폴백 대상 미매칭: %s" % " ".join("%s=%s" % kv for kv in ready.items()))
        result["isolated_ready_seconds"] = round(time.time() - t0, 1)
        result["injection_ok"] = True
        # ④ 비대상 컨테이너가 공유 group·큐에 참여하지 않았는가 — 공유 group 멤버 수·공유 큐 consumers 전후 비교.
        #    비교할 공유 group·큐가 하나도 없으면 증거가 없으므로 false (공허한 true 금지, I2)
        after = {g: gate.describe(g).get("members") for g in gate.groups}
        after_q = {k: rabbit_get(*k) for k in qkeys}
        kafka_same = all(before[g] is not None and before[g] == after[g] for g in gate.groups)
        rabbit_same = all(before_q[k] is not None and before_q[k] == after_q[k] for k in gate.queues)
        ok4 = bool(gate.groups or gate.queues) and kafka_same and rabbit_same
        # ⑤ 대상이 정식 표기 <원래>.<tid> 로 소비하는가 — Kafka: group <원래>.<tid> 멤버 ≥ 1,
        #    Rabbit: 큐 <원래>.<tid> consumers ≥ 1 이고 원래 큐 consumers 가 늘지 않음
        iso_queue = None
        if orig_group:
            want = "%s.%s" % (orig_group, tid)
            desc = gate.describe(want)
            ok5 = ready.get("group") == want and desc.get("exists") is not False and (desc.get("members") or 0) >= 1
            extra["probe_group"] = ready.get("group")
        elif t_queue:
            iso_queue = "%s.%s" % (t_queue, tid)
            n_iso = rabbit_get(t_vhost, iso_queue)
            ob, oa = before_q.get((t_vhost, t_queue)), after_q.get((t_vhost, t_queue))
            ok5 = (n_iso or 0) >= 1 and ob is not None and oa is not None and oa <= ob
            extra["probe_queue"] = iso_queue
            extra["probe_queue_consumers"] = n_iso
        else:
            ok5 = False                                            # 대상 목적지 증거 없음
        result["isolation_ok"] = bool(ok4 and ok5)
        extra["isolation_detail"] = "shared_members before=%s after=%s, queue_consumers before=%s after=%s, group=%s%s" % (
            before, after, {"%s%s" % (v if v != "/" else "", q): n for (v, q), n in before_q.items()},
            {"%s%s" % (v if v != "/" else "", q): n for (v, q), n in after_q.items()}, ready.get("group"),
            (", iso_queue=%s" % iso_queue) if iso_queue else "")
        result["recommended_allowance_seconds"] = probe_allowance(result["isolated_ready_seconds"], parallelism)
    except (ProbeError, OSError, ValueError, subprocess.SubprocessError) as exc:
        failure = exc
    except KeyboardInterrupt as exc:
        failure = exc
    finally:
        # 정리 중 SIGINT/SIGTERM 이 down -v·JSON 기록을 끊지 않게 한다 — 프로브 프로젝트 컨테이너는 bbtg.run 라벨 정리 대상이 아니다
        prev_int, prev_term = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        teardown_err = None
        try:
            for n in names.values():
                _run(["docker", "rm", "-f", n], timeout=60)
            dropped = False
            if state["reserved"]:
                dropped = _run(state["mysql_root"] + ["-e", "DROP DATABASE IF EXISTS `%s`" % state["probe_db"]], cdir).returncode == 0
            down = _run(state["base"] + ["down", "-v", "--remove-orphans", "--rmi", "local"], cdir, timeout=300) if state["base"] else None
            if state["reserved"] and (dropped or (down is not None and down.returncode == 0)):
                append_registry(registry, "-" + state["probe_db"])
        except (OSError, subprocess.SubprocessError) as exc:
            teardown_err = "정리 실패(%s) — project %s 를 수동 확인하세요" % (exc, project)
        shutil.rmtree(tmp, ignore_errors=True)
        data = dict(result)
        data.update(extra)
        if failure is not None and not isinstance(failure, KeyboardInterrupt):
            data["error"] = redact_text(str(failure))[-1500:]
        if teardown_err:
            data["teardown_error"] = teardown_err
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        signal.signal(signal.SIGINT, prev_int)
        signal.signal(signal.SIGTERM, prev_term)
    if isinstance(failure, KeyboardInterrupt):
        raise failure
    if failure is not None:
        _fail("기동 프로브 실패: %s (기록: %s)" % (failure, out_path))
    print("  ✅ injection_ok=%s isolation_ok=%s, 공유 준비 %.1f초, 폴백 준비 %.1f초 → 권장 allowance %d초 (기록: %s)"
          % (result["injection_ok"], result["isolation_ok"], result["shared_ready_seconds"], result["isolated_ready_seconds"],
             result["recommended_allowance_seconds"], out_path))
    if not result["isolation_ok"]:
        print("  ⚠️  isolation_ok=false (%s) — isolated_instance 진입점은 serialized 로 내려갑니다" % extra.get("isolation_detail"))
    return 0


def ddl_files_for(maps: list, project_dir: Path, cdir: Path) -> list:
    """run 스키마 DDL: batch-map isolation.ddl(프로젝트 기준), 없으면 init-db/*.sql. app_migration 이면 인프라 DDL 만."""
    iso = next(((m.get("isolation") or {}) for m in maps if (m.get("isolation") or {}).get("ddl")), {})
    files = [Path(f) if Path(f).is_absolute() else project_dir / f for f in iso.get("ddl") or []] or sorted((cdir / "init-db").glob("*.sql"))
    if iso.get("ddl_strategy") == "app_migration":
        from common_lib.startup_probe import is_infra_ddl
        files = [f for f in files if is_infra_ddl(f.name)]
    return files


# ---------------------------------------------------------------- 기본 모드

def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="메시지 리스너(Kafka/RabbitMQ) 블랙박스 테스트 실행 + 커버리지 (공유 SUT·준비 게이트·브로커 자원 누수 검사)")
    # 2차 run-scheduled-job 공통 인자
    ap.add_argument("--project-dir", required=True); ap.add_argument("--docker-compose", required=True); ap.add_argument("--project-name", default="")
    ap.add_argument("--test-classes", default=""); ap.add_argument("--test-task", default=""); ap.add_argument("--test-cmd", default="")
    ap.add_argument("--base-package", default=""); ap.add_argument("--db-url", default=""); ap.add_argument("--db-user", default=""); ap.add_argument("--db-password", default="")
    ap.add_argument("--wiremock-url", default=""); ap.add_argument("--batch-parallelism", type=int, default=None); ap.add_argument("--run-id", default="")
    ap.add_argument("--no-coverage", action="store_true"); ap.add_argument("--include-tags", default=""); ap.add_argument("--server-dir", default="")
    ap.add_argument("--test-timeout", type=int, default=1800)
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 mvn package/gradle bootJar 를 생략")
    ap.add_argument("--db-admin-user", default="root", help="스키마 CREATE/DROP 용 admin 사용자 (기본 root)")
    ap.add_argument("--db-admin-password", default="", help="admin 비밀번호 (기본: compose db 의 MYSQL_ROOT_PASSWORD)")
    ap.add_argument("--build-override", action="store_true", help="pre-step: 2차 오버라이드 + ListenerIsolationConfig → docker/bbtg-override/override.jar")
    ap.add_argument("--javac", default=""); ap.add_argument("--java-release", type=int, default=None)
    ap.add_argument("--probe-startup", action="store_true", help="pre-step: 별도 compose 프로젝트 실측 → .bbtg/artifacts/test-env/listener-startup.json")
    ap.add_argument("--probe-timeout", type=int, default=180, help="프로브 준비 대기 상한(초)")
    ap.add_argument("--extra-sys-prop", action="append", default=[], metavar="KEY=VALUE", help="테스트 JVM 에 -DKEY=VALUE 추가 (반복 가능)")
    ap.add_argument("--test-env", default="", help="(호환용) prepare-test-env 산출물 경로")
    ap.add_argument("--dry-run", action="store_true", help="precheck 후 공유 SUT 명령·테스트 명령·sys props 를 (비밀값 마스킹해) 출력하고 종료")
    # 3a 추가
    ap.add_argument("--kafka-bootstrap", default="localhost:19092", help="호스트 기준 Kafka bootstrap (기본 localhost:19092)")
    ap.add_argument("--rabbit-url", default="amqp://guest:guest@localhost:5673", help="호스트 기준 AMQP URL (기본 amqp://guest:guest@localhost:5673)")
    ap.add_argument("--rabbit-mgmt-url", default="http://localhost:15673", help="RabbitMQ management API (기본 http://localhost:15673)")
    ap.add_argument("--rabbit-stats-interval-ms", type=int, default=500, help="-Dtest.rabbit.stats-interval-ms (compose collect_statistics_interval 과 같게)")
    ap.add_argument("--ready-timeout", type=int, default=120, help="공유 SUT 준비 게이트 시한(초, 기본 120)")
    ap.add_argument("--ready-poll-seconds", type=float, default=2.0, help="준비 게이트 조회 간격(초, 기본 2)")
    ap.add_argument("--no-shared", action="store_true", help="공유 SUT 를 띄우지 않음 (공유 모드 테스트 클래스가 있으면 exit 3)")
    ap.add_argument("--allow-external-broker", action="store_true", help="--kafka-bootstrap 이 compose kafka 포트가 아니어도 진행")
    ap.add_argument("--precreate-topics", dest="precreate_topics", action="store_true", default=True,
                    help="입력·DLT·회신 토픽을 --if-not-exists 로 멱등 생성 (기본 on, 새로 만든 토픽만 종료 시 삭제)")
    ap.add_argument("--no-precreate-topics", dest="precreate_topics", action="store_false")
    ap.add_argument("--prop", action="append", default=[], metavar="KEY=VALUE", help="공유 SUT 기동 인자 추가 (반복 가능, 예: --prop app.x=1 또는 --prop=--app.x=1)")
    ap.add_argument("--keep-infra", action="store_true", help="실행기가 띄운 기반 서비스(db·wiremock·kafka·rabbitmq)도 종료 시 남긴다")
    ap.add_argument("--batch-map-dir", default=BATCH_MAP_DIR, help="batch-map 디렉터리 (기본 .bbtg/artifacts/batch-map)")
    return ap.parse_args(argv)


def extra_props(items):
    out = []
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[\w.\-]+", key):
            return None
        out.append("-D%s=%s" % (key, value))
    return out


def listener_sys_props(batch_map_dir, shared_db_url, shared_container, resources, startup_allowance, kafka_bootstrap, broker_url, mgmt_url,
                       stats_interval_ms) -> list:
    """부록 A.2 3a sys prop (REQ-230c)."""
    return ["-Dtest.listener.batch-map-dir=%s" % batch_map_dir, "-Dtest.listener.shared.db-url=%s" % (shared_db_url or ""),
            "-Dtest.listener.shared.container=%s" % (shared_container or ""), "-Dtest.listener.resources=%s" % resources,
            "-Dtest.listener.startup-allowance=%d" % int(startup_allowance or 0), "-Dtest.kafka.bootstrap=%s" % kafka_bootstrap,
            "-Dtest.broker.url=%s" % broker_url, "-Dtest.rabbit.mgmt-url=%s" % mgmt_url, "-Dtest.rabbit.stats-interval-ms=%d" % int(stats_interval_ms)]


def schema_sys_props(db_url, admin_user, admin_password, schema_base, ddl_files, ddl_strategy, registry, container_url, dialect, launcher_class) -> list:
    """2차 부록 A.2 의 test.schema.*·test.db.admin.*·test.scheduled.launcher-class (TestSchema·ListenerLauncher 가 쓴다)."""
    return ["-Dtest.db.admin.url=%s" % db_url, "-Dtest.db.admin.user=%s" % admin_user, "-Dtest.db.admin.password=%s" % admin_password,
            "-Dtest.schema.base=%s" % schema_base, "-Dtest.schema.ddl=%s" % ",".join(str(f) for f in ddl_files),
            "-Dtest.schema.ddl-strategy=%s" % (ddl_strategy or "files"), "-Dtest.schema.registry=%s" % registry,
            "-Dtest.schema.container-url=%s" % container_url, "-Dtest.schema.dialect=%s" % (dialect or "mysql"), "-Dtest.schema.grant=true",
            "-Dtest.scheduled.launcher-class=%s" % (launcher_class or "")]


DIAG_PREFIX = "bbtg "                             # 지원 클래스(ListenerLauncher·RabbitProbe 등)의 진단 출력 접두어


def diagnostic_lines(text: str, limit: int = 200) -> list:
    """테스트 출력에서 지원 클래스 진단 줄('bbtg ' 시작)만 (최대 limit 줄, 마지막 것 우선)."""
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.startswith(DIAG_PREFIX)]
    return lines[-limit:]


def run_tests_interruptible(cmd, cwd: Path, timeout: int, st: State):
    """테스트 프로세스를 새 세션으로 실행. 타임아웃·중단이면 프로세스 그룹을 먼저 죽인다 (REQ-237a 첫 단계).
    Returns: (rc, out, err, timed_out). KeyboardInterrupt 는 그룹 kill 뒤 다시 던진다."""
    proc = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
        return proc.returncode, out, err, False
    except subprocess.TimeoutExpired:
        kill_process_group(proc)
        out, err = drain_after_kill(proc)
        return proc.returncode, out, err, True
    except KeyboardInterrupt:
        kill_process_group(proc)
        drain_after_kill(proc, 5)
        raise


def run_main(a, project_dir: Path, run_id: str, st: State) -> int:
    project_name = normalize_project_name(a.project_name or ("bbtg-" + project_dir.name))
    compose_path = project_dir / a.docker_compose
    cdir = compose_dir(a.docker_compose, project_dir)
    base = compose_cmd(a.docker_compose, project_name)
    st.base, st.cwd, st.run_id, st.keep_infra = base, project_dir, run_id, a.keep_infra

    # ---- 정적 precheck (비용 큰 단계 전에 전부, REQ-233a·c, REQ-231b) ----
    maps = load_listener_maps(project_dir / a.batch_map_dir)
    if not maps:
        _fail("batch-map(kind=message_listener) 없음: %s — 먼저 inspect-batch --listener <FQN#method> 를 실행하세요" % (project_dir / a.batch_map_dir))
    selected, unmatched = select_maps(maps, a.test_classes)
    if unmatched:
        print("  ℹ️  batch-map 에 대응하지 않는 테스트 클래스 %s — 리스너 batch-map 전체를 대상으로 준비합니다" % ", ".join(unmatched))
    shared = shared_maps_of(selected)
    isolated = isolated_maps_of(selected)
    needs_shared = bool(shared)
    cfg = compose_config(compose_path)
    services = set((cfg.get("services") or {}).keys())
    st.services = services
    errs = precheck_compose(compose_path, service="listener", require_profiles=("listener",))
    if isolated:
        errs += precheck_compose(compose_path, service="listener-isolated", require_profiles=("listener",), require_bbtg_volume=True,
                                 launcher_classes=BOOT_LAUNCHERS)
        if not (cdir / "bbtg-override" / "override.jar").is_file():
            errs.append("%s 없음 — 폴백(isolated_instance) 테스트가 있으므로 먼저 run-listener-tests --build-override 를 실행하세요"
                        % (cdir / "bbtg-override" / "override.jar"))
    brokers = sorted({m.get("broker") for m in selected if m.get("broker") in ("kafka", "rabbitmq")})
    for b in brokers:
        if b not in services:
            errs.append("compose 에 %s 서비스가 없습니다 — prepare-test-env 로 브로커 블록을 추가하세요 (%s)" % (b, compose_path))
    if a.no_shared and needs_shared:
        errs.append("--no-shared 인데 공유 모드(shared_correlated/serialized) 테스트가 있습니다: %s"
                    % ", ".join(m.get("pascal_name", "?") + TEST_SUFFIX for m in shared))
    if "kafka" in brokers and "kafka" in services:
        published = set(published_ports(cfg, "kafka").values())
        bad = [x for x in a.kafka_bootstrap.split(",") if x.strip() and not (host_port(x, 9092)[0] in ("localhost", "127.0.0.1") and host_port(x, 9092)[1] in published)]
        if bad:
            print("⚠️  --kafka-bootstrap %s 이 compose kafka 서비스의 호스트 포트(%s)가 아닙니다 — 이전 실행·다른 환경의 오프셋·잔여 메시지가 run 스키마로 재생될 수 있습니다"
                  % (a.kafka_bootstrap, ",".join(str(p) for p in sorted(published)) or "없음"))
            if not a.allow_external_broker:
                errs.append("외부 브로커 사용은 --allow-external-broker 가 필요합니다 (브로커는 run 전용이어야 함, spec §4.5)")
    startup = load_startup(project_dir)
    if startup and startup.get("_invalid"):
        errs.append("%s 를 JSON 으로 읽을 수 없습니다 — --probe-startup 을 다시 실행하세요" % STARTUP_JSON)
    if isolated and startup is None:
        errs.append("%s 없음 — 폴백 테스트의 allowance·isolation_ok 근거입니다. 먼저 run-listener-tests --probe-startup 을 실행하세요" % STARTUP_JSON)
    dialect, schema_base = parse_db_url(a.db_url)
    st.dialect, st.schema_base = dialect, schema_base or ""
    mysqlish = dialect in ("mysql", "mariadb")
    run_schema = needs_shared and all((m.get("isolation") or {}).get("run_schema", True) is not False for m in shared)
    if (needs_shared or isolated) and not a.db_url:
        errs.append("--db-url 이 필요합니다 — 호스트에서 접속하는 JDBC URL(예: jdbc:mysql://localhost:13307/orderdb). "
                    "run 스키마·test.listener.shared.db-url·test.db.url 의 기준입니다")
        run_schema = False
    elif (needs_shared or isolated) and dialect is None:
        errs.append("--db-url 을 JDBC URL 로 읽을 수 없습니다 (jdbc:<db>://host:port/<db>, 받은 값 %s)" % a.db_url)
        run_schema = False
    elif run_schema and not mysqlish:                    # 실제로 읽은 DB 종류가 MySQL/MariaDB 가 아닐 때만 (예: PostgreSQL)
        print("⚠️  --db-url 의 DB 종류(%s)는 run 스키마를 지원하지 않습니다 — compose 기본 DB 로 공유 SUT 를 띄웁니다 (spec §3.1 DB 매트릭스)" % dialect)
        run_schema = False
    if isolated and dialect is not None and not mysqlish:
        errs.append("폴백(isolated_instance) 테스트는 MySQL/MariaDB 에서만 실행됩니다 (현재 %s)" % (dialect or a.db_url))
    if (run_schema or isolated) and schema_base and not _SCHEMA_NAME_RX.match(schema_base):
        errs.append("--db-url 의 DB 이름이 스키마 이름 규칙을 벗어납니다: %s" % schema_base)
    lenv = service_env(cfg, "listener")
    db_user = a.db_user or literal(lenv.get("SPRING_DATASOURCE_USERNAME"))
    db_password = a.db_password or literal(lenv.get("SPRING_DATASOURCE_PASSWORD"))
    if (run_schema or isolated) and not db_user:
        errs.append("앱 DB 사용자가 필요합니다 — --db-user 를 주거나 compose listener 서비스에 SPRING_DATASOURCE_USERNAME(리터럴)을 두세요 (스키마 GRANT 대상)")
    extras = extra_props(a.extra_sys_prop)
    if extras is None:
        errs.append("--extra-sys-prop 는 KEY=VALUE 형식이어야 합니다: %r" % a.extra_sys_prop)
    scan = load_test_assets_scan(project_dir)
    invocation = resolve_test_invocation(project_dir, a.test_classes, scan, test_task=a.test_task, test_cmd=a.test_cmd)
    errs += invocation["errors"]
    if errs:
        for e in dict.fromkeys(errs):
            print("❌ %s" % redact_text(e))
        sys.exit(EXIT_PRECHECK)

    # ---- 명령·sys prop 조립 ----
    admin_password = a.db_admin_password or literal(service_env(cfg, "db").get("MYSQL_ROOT_PASSWORD"))
    st.mysql_cmd = mysql_command(base, a.db_admin_user, admin_password, dialect if mysqlish else "mysql")
    build = detect_build_system(project_dir)
    server_dir = project_dir / (a.server_dir or ("build/server" if build == "gradle" else "target/server"))
    jacoco_opts, cli_jar = "", None
    if not a.no_coverage:
        ver = find_jacoco_common_version(); agent = find_jacoco_jar("org.jacoco.agent", ver); cli_jar = find_jacoco_jar("org.jacoco.cli", ver)
        if not (agent and cli_jar):
            _fail("JaCoCo agent/cli JAR 을 찾을 수 없습니다 (server-coverage 와 동일한 안내 참조)")
        if not a.dry_run:
            agent_dir = cdir / "jacoco-agent"; agent_dir.mkdir(exist_ok=True)
            if not (agent_dir / "jacocoagent.jar").exists():
                shutil.copy2(agent, agent_dir / "jacocoagent.jar")
        jacoco_opts = "-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec,append=false,includes=%s.*" % a.base_package
    run_dir_path = project_dir / RUNS_DIR / run_id
    st.registry, st.resources = run_dir_path / "schemas.txt", run_dir_path / "resources.txt"
    shared_name = "bbtg-%s-listener" % run_id
    shr_schema = schema_prefix(schema_base or "", run_id) + "shr" if run_schema else None
    container_base_url = literal(lenv.get("SPRING_DATASOURCE_URL")) or \
        ("jdbc:%s://db:3306/%s?%s" % (dialect, schema_base, "timezone=UTC" if dialect == "mariadb" else "connectionTimeZone=UTC") if schema_base else "")
    shared_container_url = rewrite_db(container_base_url, shr_schema) if shr_schema else ""
    shared_host_url = (rewrite_db(a.db_url, shr_schema) if shr_schema else a.db_url) if needs_shared else ""
    sargs, swarn = shared_sut_args(maps, a.prop)
    for w in swarn:
        print("⚠️  %s" % w)
    shared_args = (["--spring.datasource.url=" + shared_container_url] if shr_schema else []) + sargs
    shared_jacoco = "" if a.no_coverage else jacoco_opts.replace("${TID}", "T%s%s" % (run_id, SHARED_EXEC_TID))
    shared_cmd = base + ["run", "-d", "--name", shared_name, "--label", "bbtg.run=" + run_id, "-e", "JAVA_TOOL_OPTIONS=" + shared_jacoco, "listener"] + shared_args
    ddl_files = ddl_files_for(selected, project_dir, cdir)
    ddl_strategy = next(((m.get("isolation") or {}).get("ddl_strategy") for m in selected if (m.get("isolation") or {}).get("ddl_strategy")), "files")
    allowance = int((startup or {}).get("recommended_allowance_seconds") or 0)
    launcher_class = (startup or {}).get("launcher_class") or ""
    use_ctl, ctl_why = rabbit_ctl_applicable(a.rabbit_url, published_ports(cfg, "rabbitmq") if "rabbitmq" in services else None)
    if "rabbitmq" in brokers and not use_ctl:
        print("⚠️  Rabbit 완료 장벽 실시간 소스(rabbitmqctl) 미사용: %s — management 통계 경로(수 초 지연)로 판정합니다" % ctl_why)
    # 1차 Db(test.db.url)도 공유 SUT 가 쓰는 스키마를 보게 한다: run 스키마가 있으면 그 호스트 URL, 없으면(PostgreSQL 등) 기본 DB (I1)
    test_db_url = rewrite_db(a.db_url, shr_schema) if shr_schema else a.db_url
    props = build_sys_props("", test_db_url, db_user, db_password, a.wiremock_url, {}) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, a.docker_compose, project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % run_dir_path, "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + listener_sys_props(project_dir / a.batch_map_dir, shared_host_url, shared_name if needs_shared else "", st.resources, allowance,
                             a.kafka_bootstrap, a.rabbit_url, a.rabbit_mgmt_url, a.rabbit_stats_interval_ms) \
        + schema_sys_props(a.db_url, a.db_admin_user, admin_password, schema_base or "", ddl_files, ddl_strategy, st.registry,
                           container_base_url, dialect if mysqlish else "mysql", launcher_class) \
        + (["-Dtest.rabbit.ctl-argv=%s" % json.dumps(["docker", "compose", "-f", a.docker_compose, "-p", project_name, "exec", "-T", "rabbitmq",
                                                     "rabbitmqctl"], ensure_ascii=False)] if use_ctl else []) \
        + extras + tag_props(a.include_tags, build)
    cmd = build_test_command(project_dir, invocation, a.test_classes, props)
    if a.dry_run:
        print("  [dry-run] 대상 batch-map %d개 (공유 %d, 폴백 %d), run 스키마=%s" % (len(selected), len(shared), len(isolated), shr_schema or "없음"))
        if needs_shared:
            print("  공유 SUT: %s" % " ".join(redact_sys_props(shared_cmd)))
        print("  테스트 실행: %s" % " ".join(redact_sys_props(cmd)))
        for p in redact_sys_props(props):
            print("    %s" % p)
        return EXIT_OK

    # ---- 기반 서비스 (이미 떠 있으면 손대지 않음) ----
    st.active = True
    run_dir = prepare_run_dir(run_dir_path, False)
    out_dir = cdir / "jacoco-output"
    if not a.no_coverage:
        out_dir.mkdir(exist_ok=True)
        for old in run_exec_files(out_dir, run_id):
            old.unlink()
    present = [s for s in BASE_SERVICES if s in services]
    ps = _run(base + ["ps", "--services", "--status", "running"], project_dir, timeout=120)
    running = set((ps.stdout or "").split()) if ps.returncode == 0 else set()
    to_start = [s for s in present if s not in running]
    if to_start:
        st.owned = list(to_start)                                     # up 이 중간에 실패해도 정리 대상
        run_step(base + ["up", "-d", "--wait"] + to_start, project_dir, "기반 서비스 기동(compose up --wait %s)" % " ".join(to_start))
    else:
        print("  기반 서비스 %s 이미 기동 중 — 실행기가 내리지 않습니다" % ", ".join(present))

    # ---- 런타임 precheck (REQ-233b·d) ----
    errs = []
    if "kafka" in brokers:
        for x in a.kafka_bootstrap.split(","):
            h, p = host_port(x, 9092)
            if x.strip() and not port_open(h, p):
                errs.append("Kafka %s:%d 접속 불가 — compose kafka 서비스와 호스트 포트(19092)를 확인하세요" % (h, p))
    if "rabbitmq" in brokers:
        h, p = host_port(a.rabbit_url, 5672)
        if not port_open(h, p):
            errs.append("RabbitMQ %s:%d 접속 불가 — compose rabbitmq 서비스와 호스트 포트(5673)를 확인하세요" % (h, p))
        st.mgmt = Mgmt(a.rabbit_mgmt_url, a.rabbit_url)
        try:
            st.mgmt.get("/api/overview")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            errs.append("RabbitMQ management API %s 무응답 (%s) — rabbitmq:3.13-management 이미지와 포트 15673 을 확인하세요" % (a.rabbit_mgmt_url, exc))
    if errs:
        for e in errs:
            print("❌ %s" % redact_text(e))
        sys.exit(EXIT_PRECHECK)
    if mysqlish and (run_schema or isolated):
        ok, why = schema_precheck(st.mysql_cmd, run_id, project_dir, registry=st.registry)
        if not ok:
            _fail("스키마 생성 권한 precheck 실패 (admin=%s: CREATE DATABASE bbtg_precheck_%s): %s" % (a.db_admin_user, run_id, why))
    st.infra_ready = True
    shared_groups = list(dict.fromkeys(g for g in (kafka_group(m) for m in shared) if g))
    for g in shared_groups:
        d = _run(kafka_cli(base, "kafka-consumer-groups.sh", "--describe", "--group", g), project_dir, timeout=120)
        lag = lagging_partitions(parse_group_describe((d.stdout or "") + "\n" + (d.stderr or "")))
        if lag:
            _fail("이전 메시지 잔존 — 공유 group %s 에 LAG > 0 커밋 오프셋 %s. 브로커 볼륨을 비우거나 `docker compose down -v` 후 다시 실행하세요"
                  % (g, ", ".join("%s-%s lag=%s" % x for x in lag)))

    # ---- 패키징·이미지 빌드 ----
    if not a.skip_package:
        pk = package_command(build)
        print("  패키징: %s" % " ".join(pk))
        run_step(pk, project_dir, "패키징", env={**os.environ, "MAVEN_OPTS": os.environ.get("MAVEN_OPTS", "")})
    run_step(base + ["build", "listener"] + (["listener-isolated"] if isolated else []), project_dir, "listener 이미지 빌드")

    # ---- 토픽 사전 생성 (REQ-233e) ----
    if a.precreate_topics and "kafka" in services and any(m.get("broker") == "kafka" for m in maps):
        for t in precreate_topic_names(maps):
            p = _run(kafka_cli(base, "kafka-topics.sh", "--create", "--if-not-exists", "--topic", t, "--partitions", "1", "--replication-factor", "1"),
                     project_dir, timeout=120)
            if p.returncode != 0:
                _fail("토픽 사전 생성 실패 %s: %s" % (t, (p.stderr or p.stdout).strip()[-300:]))
            if re.search(r"Created topic", p.stdout or ""):
                append_registry(st.resources, "+kafka-topic:" + t)
                st.precreated.append(t)
        if st.precreated:
            print("  토픽 사전 생성: %s (종료 시 삭제)" % ", ".join(st.precreated))

    # ---- 공유 SUT + 준비 게이트 (REQ-231·232) ----
    if needs_shared:
        st.shared_maps = shared
        st.shared = {"name": shared_name, "schema": shr_schema, "stopped": False, "dropped": not shr_schema}
        if shr_schema:
            append_registry(st.registry, "+" + shr_schema)                 # CREATE 보다 먼저 (REQ-130a 와 같은 규칙)
            p = _mysql(st.mysql_cmd, "DROP DATABASE IF EXISTS `%s`; CREATE DATABASE `%s`; GRANT ALL ON `%s`.* TO '%s'@'%%'"
                       % (shr_schema, shr_schema, shr_schema, db_user), project_dir)
            if p.returncode != 0:
                _fail("run 스키마 %s 생성 실패: %s" % (shr_schema, (p.stderr or "").strip()[-300:]))
            for f in ddl_files:
                if not f.is_file():
                    _fail("DDL 파일 없음: %s" % f)
                q = subprocess.run(list(st.mysql_cmd) + [shr_schema], cwd=str(project_dir), capture_output=True, text=True, timeout=300,
                                   input=f.read_text(encoding="utf-8"))
                if q.returncode != 0:
                    _fail("run 스키마 DDL 적용 실패(%s): %s" % (f.name, (q.stderr or "").strip()[-300:]))
        print("  공유 SUT: %s" % " ".join(redact_sys_props(shared_cmd)))
        r = _run(shared_cmd, project_dir, timeout=600)
        if r.returncode != 0:
            _fail("공유 SUT 기동 실패 (rc=%d): %s" % (r.returncode, (r.stderr or r.stdout).strip()[-400:]))
        rabbit_get = st.mgmt.consumers if st.mgmt else ctl_consumers(base)
        try:
            secs = Gate(base, project_dir, shared_name, shared, rabbit_get, a.ready_poll_seconds).wait(a.ready_timeout)
        except ProbeError as exc:
            _fail(str(exc))
        print("  ✅ 공유 SUT 준비 (shared_ready_seconds=%.1f)" % secs)
        (run_dir / "shared.json").write_text(json.dumps({"container": shared_name, "schema": shr_schema, "shared_ready_seconds": round(secs, 1)}),
                                             encoding="utf-8")

    # ---- 테스트 ----
    print("  테스트 실행: %s" % " ".join(redact_sys_props(cmd)))
    rc, out, err, timed_out = run_tests_interruptible(cmd, project_dir, a.test_timeout, st)
    print(redact_text(out[-6000:])); print(redact_text(err[-2000:]), file=sys.stderr)
    diag = diagnostic_lines(out[:-6000] if len(out) > 6000 else "")
    if diag:                                                         # tail 밖으로 밀린 지원 클래스 진단 줄 (kafka-clients 설정 덤프 등에 묻힌다)
        print("  지원 클래스 진단 출력 %d줄 (로그 tail 밖):" % len(diag))
        for line in diag:
            print("    %s" % redact_text(line))
    if timed_out:
        st.timed_out = True
        print("❌ 테스트 타임아웃 (%ds) — 프로세스 그룹 종료, 중단 경로 정리(컨테이너·브로커 자원·레지스트리 스키마)" % a.test_timeout)
        return EXIT_TESTS
    ran, failures, errors, _skipped = parse_test_counts(out + err, project_dir, invocation)
    exit_code = EXIT_OK
    if ran is None:
        print("❌ 테스트 결과를 파싱할 수 없습니다 (surefire 요약/Gradle XML 없음) — 실행 로그를 확인하세요"); exit_code = EXIT_TESTS
    elif ran == 0:
        print("❌ 실행 건수 0 — 공허한 green 방지: 테스트가 선택되지 않았습니다 (클래스명/태스크/태그 확인)"); exit_code = EXIT_TESTS
    elif rc != 0 or failures + errors:
        print("❌ 테스트 실패 (failures=%d errors=%d / %d)" % (failures, errors, ran)); exit_code = EXIT_TESTS
    if not a.no_coverage and exit_code == EXIT_OK:
        report_shared_exit(st)
        lag_warnings(st)
        stop_shared(st, drop_schema=True)                                # dumponexit → exec 를 머지하려면 먼저 내린다
        dest = server_dir / "server-coverage.exec"
        server_dir.mkdir(parents=True, exist_ok=True)
        inputs = run_exec_files(out_dir, run_id)
        merged_ok, merge_msg = merge_run_exec(inputs, dest, cli_jar, include_previous=bool(a.server_dir)) if inputs else (False, "")
        if not inputs:
            print("❌ 머지할 exec 가 없습니다 (공유 SUT·폴백 인스턴스에 JAVA_TOOL_OPTIONS 주입 실패)"); exit_code = EXIT_TESTS
        elif not merged_ok:
            print("❌ %s — 커버리지 게이트를 통과로 보지 않습니다" % merge_msg); exit_code = EXIT_TESTS
        else:
            print("  %s" % merge_msg)
            summary_cov = generate_report(project_dir, server_dir, cli_jar, a.base_package)
            if summary_cov:
                print_summary(summary_cov, a.base_package)
            else:
                print("❌ 커버리지 리포트 생성 실패 — 커버리지 게이트를 통과로 보지 않습니다"); exit_code = EXIT_TESTS
    return exit_code


# ---------------------------------------------------------------- 종료 경로 (모든 exit 0/1/3/4/130 에서 같은 순서)

def _step(label, fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except Exception as exc:                          # noqa: BLE001 — 앞 단계 실패가 뒤 단계를 막지 않게
        print("⚠️  정리 단계 실패(%s): %s" % (label, redact_text(str(exc))), file=sys.stderr)
        return None


def report_shared_exit(st: State) -> None:
    """REQ-231c: 공유 SUT 가 테스트 중 종료됐으면 exit code·OOMKilled 를 보고 (컨테이너 제거 전)."""
    if not st.shared or st.shared.get("stopped") or st.shared.get("reported"):
        return
    st.shared["reported"] = True
    status, code, oom = container_state(st.shared["name"])
    if status and status != "running":
        st.shared["died"] = True                       # M1: 테스트가 green 이어도 실패로 본다 (main 이 exit 1 로 올린다)
        print("❌ 공유 SUT 컨테이너 %s 가 테스트 중 종료됨: status=%s exit=%s OOMKilled=%s\n%s"
              % (st.shared["name"], status, code, oom, logs_tail(st.shared["name"])))


def lag_warnings(st: State) -> None:
    """REQ-239a: 종료 시 공유 group LAG > 0 → 경고(독성 메시지 루프 가능성). exit code 에 영향 없음."""
    if not st.shared or st.shared.get("stopped") or st.shared.get("lag_checked"):
        return
    st.shared["lag_checked"] = True
    for g in dict.fromkeys(x for x in (kafka_group(m) for m in st.shared_maps) if x):
        d = _run(kafka_cli(st.base, "kafka-consumer-groups.sh", "--describe", "--group", g), st.cwd, timeout=120)
        lag = lagging_partitions(parse_group_describe((d.stdout or "") + "\n" + (d.stderr or "")))
        if lag:
            print("⚠️  공유 group %s 종료 시 LAG > 0 (%s) — 독성 메시지 루프 가능성(ErrorHandlingDeserializer·DLT 설정 확인)"
                  % (g, ", ".join("%s-%s lag=%s" % x for x in lag)))


def stop_shared(st: State, drop_schema: bool) -> None:
    """docker stop -t 10 → docker rm → (drop_schema 이면) run 스키마 DROP + 레지스트리 '-'. 중단 경로는 스키마를 레지스트리 DROP 단계에 맡긴다."""
    if not st.shared:
        return
    name = st.shared["name"]
    if not st.shared.get("stopped"):
        _run(["docker", "stop", "-t", "10", name], timeout=120)
        _run(["docker", "rm", "-f", name], timeout=120)
        st.shared["stopped"] = True
    if drop_schema and not st.shared.get("dropped") and st.shared.get("schema"):
        p = _mysql(st.mysql_cmd, "DROP DATABASE IF EXISTS `%s`" % st.shared["schema"], st.cwd)
        if p.returncode == 0:
            append_registry(st.registry, "-" + st.shared["schema"])
            st.shared["dropped"] = True
        else:
            print("⚠️  run 스키마 %s DROP 실패: %s" % (st.shared["schema"], redact_text((p.stderr or "").strip()[-200:])), file=sys.stderr)


def delete_precreated(st: State) -> None:
    """이번 run 이 Created 한 토픽만 삭제 + 레지스트리 '-' (REQ-233e). 이미 있던 토픽은 건드리지 않는다."""
    for res, cmd in broker_cleanup_plan(["kafka-topic:" + t for t in st.precreated], st.base):
        if _run(cmd, st.cwd, timeout=120).returncode == 0:
            append_registry(st.resources, "-" + res)
    st.precreated = []


def list_broker_names(st: State) -> list:
    """이 run 범위로 거를 브로커 자원 이름 목록 ["kafka-topic:…", …]. 조회 실패는 RuntimeError ('누수 0' 으로 오인 금지)."""
    found = []
    if "kafka" in st.services:
        for tool, kind in (("kafka-topics.sh", "kafka-topic"), ("kafka-consumer-groups.sh", "kafka-group")):
            p = _run(kafka_cli(st.base, tool, "--list"), st.cwd, timeout=120)
            if p.returncode != 0:
                raise RuntimeError("%s --list 실패 rc=%d: %s" % (tool, p.returncode, (p.stderr or p.stdout).strip()[-300:]))
            found += ["%s:%s" % (kind, n) for n in filter_run_names(p.stdout.splitlines(), st.run_id)]
    if "rabbitmq" in st.services:
        if st.mgmt is not None:
            try:
                names = st.mgmt.queue_names()
            except (urllib.error.URLError, OSError, ValueError) as exc:
                raise RuntimeError("RabbitMQ 큐 목록 조회 실패: %s" % exc)
        else:
            p = _run(rabbitmqctl(st.base, "-q", "list_queues", "--no-table-headers", "name"), st.cwd, timeout=120)
            if p.returncode != 0:
                raise RuntimeError("rabbitmqctl list_queues 실패 rc=%d" % p.returncode)
            names = [ln.strip() for ln in p.stdout.splitlines() if ln.strip() and ln.strip() != "name"]
        found += ["rabbit-queue:%s" % n for n in filter_run_names(names, st.run_id)]
    return found


def cleanup_registered(st: State) -> None:
    """REQ-237a 중단 경로: resources.txt 잔존 + `.T<runId>`·`bbtg-probe-T<runId>` 이름 필터(@RetryableTopic 파생 group·토픽 포함)
    → 브로커 자원 삭제 → 레지스트리 스키마 DROP. 다른 run 의 자원은 건드리지 않는다."""
    targets = set(read_resources(st.resources)) if st.resources else set()
    try:
        targets |= set(list_broker_names(st))
    except RuntimeError as exc:
        print("⚠️  브로커 자원 목록 조회 실패 — 레지스트리 잔존만 정리: %s" % redact_text(str(exc)), file=sys.stderr)
    deleted, failed = [], []
    for res, cmd in broker_cleanup_plan(targets, st.base):
        p = _run(cmd, st.cwd, timeout=120)
        if p.returncode == 0:
            append_registry(st.resources, "-" + res)
            deleted.append(res)
        else:
            failed.append(res)
    print("⚠️  중단 경로 브로커 자원 삭제 %d건%s" % (len(deleted), (" (실패: %s)" % ", ".join(failed)) if failed else ""), file=sys.stderr)
    if st.mysql_cmd is not None and st.registry is not None and st.dialect in ("mysql", "mariadb"):
        res = drop_registered_schemas(st.mysql_cmd, st.registry, st.cwd)
        print("⚠️  레지스트리 잔존 스키마 DROP %d건%s" % (len(res["dropped"]), (" (실패: %s)" % ", ".join(res["failed"])) if res["failed"] else ""),
              file=sys.stderr)


def leak_scan(st: State) -> list:
    """REQ-236: 컨테이너(라벨 증거) + 스키마(레지스트리 ∪ SHOW DATABASES 이 run 범위) + 브로커 자원(레지스트리 ∪ 이름 필터). 삭제하지 않는다."""
    leaks = ["container:%s" % c for c in st.label_leaks]
    if st.registry is not None:
        schemas = set(read_registry(st.registry))
        if st.dialect in ("mysql", "mariadb"):
            p = _mysql(st.mysql_cmd, show_databases_sql(st.schema_base, st.run_id), st.cwd)
            if p.returncode != 0:
                leaks.append("check-error:SHOW DATABASES 실패 rc=%d %s" % (p.returncode, redact_text((p.stderr or "").strip()[-200:])))
            else:
                rows = [r.strip() for r in p.stdout.splitlines()]
                schemas |= set(filter_run_schemas(rows, st.schema_base, st.run_id))
                schemas |= {r for r in rows if r == schema_prefix(st.schema_base, st.run_id) + "shr"}
        leaks += ["schema:%s" % s for s in sorted(schemas)]
    broker = set(read_resources(st.resources)) if st.resources is not None else set()
    try:
        broker |= set(list_broker_names(st))
    except RuntimeError as exc:
        leaks.append("check-error:%s" % exc)
    leaks += sorted(broker)
    return leaks


def teardown(st: State) -> None:
    signal.signal(signal.SIGINT, signal.SIG_IGN)       # 정리 중 시그널이 정리를 끊지 않게
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if st.base is None or not st.active:
        return
    interrupted = st.interrupted or st.timed_out or st.aborted
    if st.shared:
        _step("공유 SUT 종료 보고", report_shared_exit, st)
        if not interrupted:
            _step("LAG 경고", lag_warnings, st)
        _step("공유 SUT 정지", stop_shared, st, not interrupted)
    st.label_leaks = _step("라벨 컨테이너 정리", leak_check, st.run_id) or []
    if interrupted and st.label_leaks:
        print("⚠️  bbtg.run=%s 컨테이너 %d개 정리 (중단 경로)" % (st.run_id, len(st.label_leaks)), file=sys.stderr)
    if interrupted:
        _step("중단 경로 브로커 자원·스키마 정리", cleanup_registered, st)
        st.label_leaks = []
    else:
        _step("사전 생성 토픽 삭제", delete_precreated, st)
        if st.infra_ready:
            st.leaks = _step("누수 검사", leak_scan, st) or []
            if st.leaks:
                print("❌ 누수 검출 (이 run 의 잔존 자원 %d개 — 컨테이너는 정리했고 스키마·브로커 자원은 삭제하지 않음):" % len(st.leaks))
                for x in st.leaks:
                    print("     %s" % x)
            else:
                print("  ✅ 누수 0 (label=bbtg.run=%s, 스키마 %s*, 브로커 자원 .T%s·bbtg-probe-T%s)"
                      % (st.run_id, schema_prefix(st.schema_base, st.run_id), st.run_id, st.run_id))
    if st.owned and not st.keep_infra:
        _step("기반 서비스 정리", _run, st.base + ["rm", "-s", "-f", "-v"] + st.owned, st.cwd, 300)
        print("  실행기가 띄운 기반 서비스 정리: %s" % ", ".join(st.owned))


def main(argv=None):
    a = parse_args(argv)
    project_dir = Path(a.project_dir).resolve()
    if a.run_id and not valid_run_id(a.run_id):
        _fail("--run-id 는 영숫자 1~10자여야 합니다 (받은 값: %r)" % a.run_id)
    run_id = a.run_id or secrets.token_hex(3)
    signal.signal(signal.SIGINT, _interrupt_once)
    signal.signal(signal.SIGTERM, _interrupt_once)
    st = State()
    rc = EXIT_OK
    try:
        if a.build_override or a.probe_startup:
            if a.build_override:
                run_build_override(a, project_dir)
            if a.probe_startup:
                run_probe(a, project_dir, run_id)
        else:
            rc = run_main(a, project_dir, run_id, st)
    except KeyboardInterrupt:
        st.interrupted = True
        print("\n⚠️  중단 — 프로세스 그룹 kill → 컨테이너 정리 → 브로커 자원 삭제 → 레지스트리 스키마 DROP", file=sys.stderr)
    except SystemExit as exc:
        rc = exc.code if isinstance(exc.code, int) else (EXIT_OK if exc.code is None else EXIT_TESTS)
    except Exception as exc:                             # noqa: BLE001 — D100: 예기치 않은 예외(예: 게이트 호출 TimeoutExpired)도 정리 후 exit 3
        st.aborted = True
        rc = EXIT_PRECHECK
        print("❌ 예기치 않은 오류로 중단 (%s): %s — 중단 경로 정리(컨테이너·브로커 자원·레지스트리 스키마) 후 exit 3"
              % (type(exc).__name__, redact_text(str(exc))[-1500:]))
    finally:
        teardown(st)
    if st.interrupted:
        sys.exit(EXIT_INTERRUPTED)
    if st.shared and st.shared.get("died") and rc == EXIT_OK:
        print("❌ 공유 SUT 가 테스트 중 종료됐습니다 — 테스트 결과와 무관하게 실패(exit 1)로 봅니다")
        rc = EXIT_TESTS
    if st.leaks and rc == EXIT_OK:
        sys.exit(EXIT_LEAK)
    sys.exit(rc)


if __name__ == "__main__":
    main()
