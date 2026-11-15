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
import argparse, base64, inspect, json, os, re, secrets, shutil, signal, socket, subprocess, sys, tempfile, time, urllib.error, urllib.parse, urllib.request, uuid, zipfile
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from typing import NoReturn
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import build_cli, executor_build  # noqa: E402
from common_lib.coverage_tools import (  # noqa: E402
    load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version, jacoco_precheck,
    compose_cmd, compose_dir, build_sys_props, build_test_command, parse_test_counts, generate_report, print_summary, redact_sys_props,
    redact_text, precheck_compose, EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK,
    normalize_project_name, valid_run_id, parallelism_props, tag_props, package_command, prepare_run_dir, run_exec_files,
    tail_lines, build_batch_sys_props, leak_check, run_step, kill_process_group, drain_after_kill)
from common_lib.runtime_adapters import versions  # noqa: E402
from common_lib.runtime_adapters.base import build_text  # noqa: E402
from common_lib.startup_probe import recommended_allowance, manifest_is_boot_loader, find_app_jar, append_registry, ProbeError  # noqa: E402
from common_lib.run_resources import (  # noqa: E402
    schema_prefix, show_databases_sql, filter_run_schemas, read_registry, mysql_command, drop_registered_schemas, schema_precheck,
    build_override, detect_java_release, find_javac, javac_major, merge_run_exec, OverrideBuildError, MIN_TOOL_JAVAC, MIN_TARGET_RELEASE, _SCHEMA_NAME_RX, _mysql,
    stale_support_classes, read_resources, filter_run_names, broker_cleanup_plan, parse_group_describe, group_ready, lagging_partitions, kafka_cli, rabbitmqctl)
from common_lib.shared_sut import (  # noqa: E402  — 3a selftest 가 rlt.<이름> 으로 접근하는 지점 유지 (3b spec §6.10)
    EXIT_INTERRUPTED, LOG_TAIL, READY_GATE_MSG, DIAG_PREFIX, option_key, merge_sut_args, rewrite_db, parse_db_url, compose_config,
    service_env, literal, published_ports, host_port, port_open, load_json_artifact, SharedState, container_state, logs_tail,
    diagnostic_lines, run_tests_interruptible, report_shared_exit, stop_shared, schema_sys_props, ddl_files_for, admin_env,
    up_base_services, create_run_schema, start_shared, merge_coverage, leak_scan_base, run_entry)
from common_lib.shared_sut import teardown as _shared_teardown  # noqa: E402
from common_lib.shared_sut import fail as _fail, run_cmd as _run, step as _step, interrupt_once as _interrupt_once  # noqa: E402,F401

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


def shared_sut_args(maps: list, props) -> tuple:
    """공유 SUT 인자 = 무력화 인자 + 공유 모드 batch-map shared_overrides[] 합집합 + --prop (REQ-231d). 규칙은 shared_sut.merge_sut_args.
    Returns: (args, warnings)"""
    return merge_sut_args(DISABLE_ARGS, shared_maps_of(maps), props)


UNVERIFIED_BOOT2 = "unverified_runtime: boot2 (listener pipeline verified on Boot 3 only)"


def runtime_warnings(project_dir: Path, boot_major=None) -> list:
    """Boot 메이저 2 이면 경고(막지 않음, REQ-586c). 리스너 파이프라인은 Boot 3 에서만 검증됐다. 메이저를 정할 수 없으면 경고 없음(Boot 3 가정)."""
    major = versions.boot_major(build_text(Path(project_dir)), None, boot_major)[0]
    return [UNVERIFIED_BOOT2] if major == 2 else []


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


def load_startup(project_dir: Path):
    return load_json_artifact(project_dir, STARTUP_JSON)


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

    def consumers(self, vhost: str, queue: str, timeout: float = 5.0):
        try:
            data = self.get("/api/queues/%s/%s" % (urllib.parse.quote(vhost, safe=""), urllib.parse.quote(queue, safe="")), timeout=min(5.0, timeout))
        except (urllib.error.URLError, OSError, ValueError):
            return None
        return data.get("consumers") if isinstance(data, dict) else None

    def queue_names(self) -> list:
        data = self.get("/api/queues")
        return [q.get("name", "") for q in data or [] if isinstance(q, dict)]


def ctl_consumers(base: list):
    """rabbitmqctl 로 큐 consumers 를 읽는 함수 (호스트 포트가 없는 프로브 프로젝트용)."""
    def _get(vhost, queue, timeout: float = 60):
        p = subprocess.run(rabbitmqctl(base, "-q", "list_queues", "-p", vhost, "--no-table-headers", "name", "consumers"),
                           capture_output=True, text=True, timeout=min(60, timeout))
        for line in (p.stdout or "").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0] == queue and parts[-1].isdigit():
                return int(parts[-1])
        return None
    return _get


# ---------------------------------------------------------------- 실행 상태·출력

class State(SharedState):
    def __init__(self):
        super().__init__()
        self.precreated, self.mgmt, self.shared_maps = [], None, []   # 이번 run 이 Created 한 토픽, management API, 공유 모드 batch-map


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

    def describe(self, group: str, timeout: float = 120) -> dict:
        """파티션 표 + --state 를 동시에 조회한다 (docker exec 마다 Kafka CLI JVM 기동 1~3초). timeout 초과면 TimeoutExpired."""
        with ThreadPoolExecutor(max_workers=2) as ex:
            fd = ex.submit(_run, kafka_cli(self.base, "kafka-consumer-groups.sh", "--describe", "--group", group), self.cwd, timeout)
            fs = ex.submit(_run, kafka_cli(self.base, "kafka-consumer-groups.sh", "--describe", "--group", group, "--state"), self.cwd, timeout)
            d, s = fd.result(), fs.result()
        return parse_group_describe("%s\n%s\n\n%s\n%s" % (d.stdout, d.stderr, s.stdout, s.stderr))

    def _counts(self, topics, timeout: float = 120):
        for t in topics:
            if t in self.partition_counts:
                continue
            p = _run(kafka_cli(self.base, "kafka-topics.sh", "--describe", "--topic", t), self.cwd, timeout=timeout)
            m = re.search(r"PartitionCount:\s*(\d+)", p.stdout or "")
            if m:
                self.partition_counts[t] = int(m.group(1))
        return self.partition_counts

    def targets(self) -> list:
        return ["group %s" % g for g in self.groups] + ["queue %s" % q for (_v, q) in self.queues]

    def pending(self, timeout: float = 120) -> list:
        """group 별 describe 를 병렬로 돌린다 (직렬이면 group 6개 × 2회 × 1~3초 = 한 바퀴 ~20초). 판정·순서는 직렬과 같다.
        timeout: 이 바퀴의 각 조회 시한(초, 기본 120) — wait() 가 남은 시간으로 제한한다. 조회 시한 초과는 TimeoutExpired 로 올린다."""
        out = []
        groups = list(self.groups.items())
        for _g, info in groups:
            self._counts(info["topics"], timeout)                         # 파티션 수는 한 번만 (캐시)
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(groups)))) as ex:
            described = list(ex.map(lambda gi: self.describe(gi[0], timeout), groups))
        for (g, info), parsed in zip(groups, described):
            ok, why = group_ready(parsed, info["topics"], info["reset"], self._counts(info["topics"], timeout))
            if not ok:
                out.append("group %s (%s)" % (g, why))
        for (vhost, q) in self.queues:
            n = self._consumers(vhost, q, timeout)
            if n is None or n < 1:
                out.append("queue %s (consumers=%s)" % (q, n))
        return out

    def _consumers(self, vhost: str, queue: str, timeout: float):
        """rabbit_consumers 가 timeout 키워드를 받으면 이 바퀴의 남은 시간을 넘긴다 (Task 18 리뷰 minor 3) — 받지 않는 호출자는 기존처럼."""
        try:
            params = inspect.signature(self.rabbit_consumers).parameters
        except (TypeError, ValueError):
            params = {}
        if "timeout" in params or any(x.kind == inspect.Parameter.VAR_KEYWORD for x in params.values()):
            return self.rabbit_consumers(vhost, queue, timeout=timeout)
        return self.rabbit_consumers(vhost, queue)

    def wait(self, timeout: float) -> float:
        """준비까지 걸린 초. 컨테이너 exited → 즉시 ProbeError(exit 3, REQ-232f), 시한 초과 → ProbeError(REQ-232c)."""
        t0 = time.time()
        deadline = t0 + timeout
        while True:
            status, code, oom = container_state(self.container)
            if status in ("exited", "dead"):
                raise ProbeError("공유 SUT 컨테이너 %s 가 준비 전에 종료됨: exit=%s OOMKilled=%s — 준비 게이트를 기다리지 않고 중단\n%s"
                                 % (self.container, code, oom, logs_tail(self.container)))
            try:
                pend = self.pending(max(1.0, min(120.0, deadline - time.time())))   # 조회 시한도 남은 시간으로 (최소 1초, 최대 기존 120초)
            except subprocess.TimeoutExpired:
                if time.time() <= deadline:       # 시한 안의 조회 시한 초과는 기존처럼 호출자에게 (REQ-230b·D100)
                    raise
                pend = ["%s (조회가 시한을 넘김)" % x for x in self.targets()]
            now = time.time()
            if now > deadline:                    # 시한을 넘긴 뒤 얻은 '준비'는 시한 초과다 (Task 18 fix round 2, E2E-L19 간헐 rc=0)
                pend = pend or ["%s (시한 안에 확인 안 됨)" % x for x in self.targets()]
                raise ProbeError("%s (%ds): 미준비 %s\n%s" % (READY_GATE_MSG, int(timeout), ", ".join(pend), logs_tail(self.container)))
            if not pend:
                return now - t0
            time.sleep(max(0.0, min(self.interval, deadline - now)))


# ---------------------------------------------------------------- --build-override (REQ-234)

def _build_ctx(a, project_dir: Path):
    """pre-step 용 빌드 컨텍스트 (4d §10.1 — 도구 JDK 검사는 pre-step 의 javac 검사가 맡는다). 사유면 EXIT_PRECHECK."""
    try:
        return executor_build.resolve(project_dir, build_cli.build_options(a), packaging_planned=False, check_tool=False)
    except executor_build.BuildPrecheck as exc:
        _fail(str(exc))


def run_build_override(a, project_dir: Path) -> None:
    ctx = _build_ctx(a, project_dir)
    build = ctx.build
    if ctx.find_jar() is None:
        _fail("빌드 산출물 jar 없음(%s) — 먼저 패키징하세요: %s" % (ctx.artifact_hint(), ctx.package_text()))
    javac = find_javac(a.javac)
    major = javac_major(javac) if javac else 0
    if major < MIN_TOOL_JAVAC:
        _fail("호스트 JDK %d+ 의 javac 가 필요합니다 (현재 %s) — JAVA_HOME 을 JDK 17+ 로 지정하거나 --javac 로 경로를 주세요"
              % (MIN_TOOL_JAVAC, ("javac %d" % major) if major else "javac 없음"))
    release = a.java_release or detect_java_release(project_dir, build)
    if release < MIN_TARGET_RELEASE:
        _fail("SUT 대상 Java %d < %d — 지원 범위 밖" % (release, MIN_TARGET_RELEASE))
    if release > major:
        _fail("--release %d 이 호스트 javac %d 보다 높습니다 — 더 새 JDK 를 지정하세요" % (release, major))
    try:
        out = build_override(project_dir, build, release, javac, extra_sources=LISTENER_OVERRIDE_SOURCES, tool_major=major, module=ctx.module,
                             artifact_dir=ctx.artifact_dir(), artifact_hint=ctx.artifact_hint(), package_hint=ctx.package_text())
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
    bctx = _build_ctx(a, project_dir)
    jar = bctx.find_jar()
    if jar is None:
        _fail("빌드 산출물 jar 없음(%s) — 먼저 패키징하세요 (%s)" % (bctx.artifact_hint(), bctx.package_text()))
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
        mysql_root = mysql_command(base, "root", root_pw, db_type)              # 비밀번호는 MYSQL_PWD env 로만 (Ruling T12-c)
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
            result["grant_ok"] = _run(mysql_command(base, user, password, db_type) + [probe_db, "-e", "SELECT 1"], cdir).returncode == 0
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
        iso_deadline = t0 + a.probe_timeout
        while time.time() < iso_deadline:
            try:
                logs = _run(["docker", "logs", names["iso"]], timeout=max(1.0, min(60.0, iso_deadline - time.time())))
            except subprocess.TimeoutExpired:
                continue
            m = _READY_RX.search((logs.stdout or "") + (logs.stderr or ""))
            if m and time.time() <= iso_deadline:      # 시한을 넘긴 뒤 읽은 준비 마커는 시한 초과 (게이트와 같은 규칙)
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
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 패키징 단계(빌드 어댑터)를 생략")
    ap.add_argument("--db-admin-user", default="root", help="스키마 CREATE/DROP 용 admin 사용자 (기본 root)")
    ap.add_argument("--db-admin-password", default="", help="admin 비밀번호 (기본: compose db 의 MYSQL_ROOT_PASSWORD)")
    ap.add_argument("--build-override", action="store_true", help="pre-step: 2차 오버라이드 + ListenerIsolationConfig → docker/bbtg-override/override.jar")
    ap.add_argument("--javac", default="")                              # --java-release 는 build_cli 공통 인자 (--build-override 의 javac --release)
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
    build_cli.add_build_args(ap)                                       # 4d §10.1 공통 인자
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
    errs += invocation["errors"] + stale_support_classes(project_dir, executor_build.module_test_root(project_dir, build_cli.build_options(a)))   # 4c T12-d (4d: 모듈 테스트 루트 — final-fix I-5)
    if errs:
        for e in dict.fromkeys(errs):
            print("❌ %s" % redact_text(e))
        sys.exit(EXIT_PRECHECK)

    # ---- 명령·sys prop 조립 ----
    admin_password = a.db_admin_password or literal(service_env(cfg, "db").get("MYSQL_ROOT_PASSWORD"))
    st.mysql_cmd = mysql_command(base, a.db_admin_user, admin_password, dialect if mysqlish else "mysql")
    try:                                                                # 4d §10.1: classify → layout → module → 도구 JDK (사유면 EXIT_PRECHECK)
        ctx = executor_build.resolve(project_dir, build_cli.build_options(a), None, run_id, packaging_planned=not a.skip_package)
        if not a.no_coverage and jacoco_precheck(ctx.java_release):
            raise executor_build.BuildPrecheck(jacoco_precheck(ctx.java_release))     # R-14 (사유가 아닌 안내 문구)
        if not a.skip_package:
            ctx.package_step()
    except executor_build.BuildPrecheck as exc:
        _fail(str(exc))
    for w in ctx.warnings:
        print("⚠️  %s" % w)
    build = ctx.build
    server_dir = ctx.server_dir(a.server_dir)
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
    swarn = list(runtime_warnings(project_dir)) + list(swarn)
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
    props = build_sys_props("", test_db_url, db_user, db_password, a.wiremock_url, {}, password_env=True) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, a.docker_compose, project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % run_dir_path, "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + listener_sys_props(project_dir / a.batch_map_dir, shared_host_url, shared_name if needs_shared else "", st.resources, allowance,
                             a.kafka_bootstrap, a.rabbit_url, a.rabbit_mgmt_url, a.rabbit_stats_interval_ms) \
        + schema_sys_props(a.db_url, a.db_admin_user, admin_password, schema_base or "", ddl_files, ddl_strategy, st.registry,
                           container_base_url, dialect if mysqlish else "mysql", launcher_class) \
        + (["-Dtest.rabbit.ctl-argv=%s" % json.dumps(["docker", "compose", "-f", a.docker_compose, "-p", project_name, "exec", "-T", "rabbitmq",
                                                     "rabbitmqctl"], ensure_ascii=False)] if use_ctl else []) \
        + extras + tag_props(a.include_tags, build) + ctx.resource_props()   # 4d Task 15: -Dbbtg.resource.roots
    try:
        # final-fix m-3: Ant·Eclipse call 단계(junit_runner)는 생성 시 env 를 쓴다 — 관리자·앱 DB 비밀번호를 그때 합친다 (env 로만, T12-c)
        step = ctx.test_step(a.test_classes, invocation, props, admin_env(admin_password, db_password) if ctx.build in executor_build.TOOL_JDK_BUILDS else {})
    except executor_build.BuildPrecheck as exc:
        _fail(str(exc))
    cmd = step.argv
    if a.dry_run:
        print("  [dry-run] 대상 batch-map %d개 (공유 %d, 폴백 %d), run 스키마=%s" % (len(selected), len(shared), len(isolated), shr_schema or "없음"))
        if needs_shared:
            print("  공유 SUT: %s" % " ".join(redact_sys_props(shared_cmd)))
        print("  테스트 실행: %s" % (" ".join(redact_sys_props(cmd)) if cmd is not None else step.label))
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
    up_base_services(st, [s for s in BASE_SERVICES if s in services], "기반 서비스")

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
        executor_build.package_or_exit(ctx)                              # adapter.package(runtime 패키징 의도), 실패 exit 2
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
            create_run_schema(st, shr_schema, db_user, ddl_files)
        start_shared(st, shared_cmd)
        rabbit_get = st.mgmt.consumers if st.mgmt else ctl_consumers(base)
        try:
            secs = Gate(base, project_dir, shared_name, shared, rabbit_get, a.ready_poll_seconds).wait(a.ready_timeout)
        except ProbeError as exc:
            _fail(str(exc))
        print("  ✅ 공유 SUT 준비 (shared_ready_seconds=%.1f)" % secs)
        (run_dir / "shared.json").write_text(json.dumps({"container": shared_name, "schema": shr_schema, "shared_ready_seconds": round(secs, 1)}),
                                             encoding="utf-8")

    # ---- 테스트 ----
    print("  테스트 실행: %s" % (" ".join(redact_sys_props(cmd)) if cmd is not None else step.label))
    rc, out, err, timed_out = (executor_build.run_test(step, None, timeout=a.test_timeout, run_id=run_id)[:4] if cmd is None else run_tests_interruptible(cmd, project_dir, a.test_timeout, st, env={**(step.env or {}), **admin_env(admin_password, db_password)}))   # 관리자 비밀번호는 env 로만 (T12-c)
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
    ran, failures, errors, _skipped = ctx.test_counts(out + err, invocation)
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
        exit_code = merge_coverage(st, out_dir, server_dir, cli_jar, a.base_package, include_previous=bool(a.server_dir),
                                   module=ctx.module, adapter=ctx.adapter)
    return exit_code


# ---------------------------------------------------------------- 종료 경로 (모든 exit 0/1/3/4/130 에서 같은 순서)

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


def cleanup_registered_brokers(st: State) -> None:
    """REQ-237a 중단 경로(브로커 부분): resources.txt 잔존 + `.T<runId>`·`bbtg-probe-T<runId>` 이름 필터(@RetryableTopic 파생 group·토픽 포함)
    → 브로커 자원 삭제. 다른 run 의 자원은 건드리지 않는다. 레지스트리 스키마 DROP 은 이 뒤에 shared_sut.teardown 이 한다."""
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


def broker_leaks(st: State) -> list:
    """누수 검사의 브로커 부분: 레지스트리 잔존 ∪ 이름 필터. 목록 조회 실패는 check-error 항목 ('누수 0' 으로 오인 금지)."""
    out = []
    broker = set(read_resources(st.resources)) if st.resources is not None else set()
    try:
        broker |= set(list_broker_names(st))
    except RuntimeError as exc:
        out.append("check-error:%s" % exc)
    return out + sorted(broker)


def leak_scan(st: State) -> list:
    """REQ-236: 컨테이너(라벨 증거) + 스키마(레지스트리 ∪ SHOW DATABASES 이 run 범위, 공유 스키마 `…shr`) + 브로커 자원. 삭제하지 않는다."""
    return leak_scan_base(st, ("shr",)) + broker_leaks(st)


HOOKS = {
    "before_stop": lag_warnings,
    "interrupt_cleanup": cleanup_registered_brokers,
    "normal_cleanup": delete_precreated,
    "extra_leaks": broker_leaks,
    "shared_suffixes": ("shr",),
    "leak_notice": "❌ 누수 검출 (이 run 의 잔존 자원 %d개 — 컨테이너는 정리했고 스키마·브로커 자원은 삭제하지 않음):",
    "ok_message": lambda st: "  ✅ 누수 0 (label=bbtg.run=%s, 스키마 %s*, 브로커 자원 .T%s·bbtg-probe-T%s)"
                             % (st.run_id, schema_prefix(st.schema_base, st.run_id), st.run_id, st.run_id),
    "interrupt_notice": "⚠️  중단 — 프로세스 그룹 kill → 컨테이너 정리 → 브로커 자원 삭제 → 레지스트리 스키마 DROP",
    "abort_notice": "❌ 예기치 않은 오류로 중단 (%s): %s — 중단 경로 정리(컨테이너·브로커 자원·레지스트리 스키마) 후 exit 3",
}


def teardown(st: State) -> None:
    """종료 경로 (모든 exit 0/1/3/4/130 에서 같은 순서) — shared_sut.teardown + 3a 훅(LAG 경고·브로커 자원·사전 생성 토픽)."""
    _shared_teardown(st, HOOKS)


def main(argv=None):
    a = parse_args(argv)
    project_dir = Path(a.project_dir).resolve()
    if a.run_id and not valid_run_id(a.run_id):
        _fail("--run-id 는 영숫자 1~10자여야 합니다 (받은 값: %r)" % a.run_id)
    run_id = a.run_id or secrets.token_hex(3)

    def run_main_dispatch(st: State) -> int:
        if a.build_override or a.probe_startup:
            if a.build_override:
                run_build_override(a, project_dir)
            if a.probe_startup:
                run_probe(a, project_dir, run_id)
            return EXIT_OK
        return run_main(a, project_dir, run_id, st)

    run_entry(run_main_dispatch, State(), HOOKS)


if __name__ == "__main__":
    main()
