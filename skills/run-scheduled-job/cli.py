#!/usr/bin/env python3
"""run-scheduled-job — 스케줄(@Scheduled/Quartz) 블랙박스 테스트 실행기 (spec §4.2, §2.3).

pre-step 2종과 테스트 실행 루프를 맡는다.
  --build-override  템플릿 오버라이드 소스 4종을 SUT fat jar 의 BOOT-INF/lib·classes 로 컴파일 → docker/bbtg-override/override.jar
  --build-agent     4b: bbtg Java agent(즉시 실행·동거 무력화) 빌드 → <compose dir>/bbtg-agent/ (agent_build.py, exit 3 = ByteBuddy 없음·javac<17·컴파일 실패)
  --probe-startup   common_lib.startup_probe 를 호출·확장(레지스트리·bbtg.run 라벨·④ ShedLock·redact) → scheduled-startup.json
  (기본)            precheck → 인프라 기동 → 스키마 권한 precheck → 패키징·이미지 빌드 → JUnit(테스트별 DB 스키마)
                    → exec 머지·리포트 → 누수 검사(컨테이너 + 이 run 의 스키마, exit 4 — 삭제하지 않음; 4b agent 설정·overlay·leak 기록)
  pre-step 순서: agent → override → probe. override·probe 는 Boot 전용 — 비 Boot 앱이면 건너뛰고 안내(exit 0).
  비 Boot 상주형(4b F3·F5·F8): nonboot_precheck(spec §10)가 scheduled-inject·override.jar·scheduled-startup.json 요구를 대신한다.
  중단(SIGINT/SIGTERM/타임아웃) 경로: 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 잔존 스키마만 DROP → exit ≠ 0.
1차 run-batch-job 과 공유하는 함수는 common_lib.coverage_tools, 3a run-listener-tests 와 공유하는 run 자원 함수는
common_lib.run_resources 에 있다 (복제 금지).
"""
from __future__ import annotations
import argparse, json, os, re, secrets, shutil, signal, subprocess, sys, zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version, jacoco_precheck,
    compose_cmd, compose_dir, build_sys_props, build_test_command, parse_test_counts, generate_report, print_summary, redact_sys_props,
    redact_text, precheck_compose,
    EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK,
    normalize_project_name, valid_run_id, parallelism_props, tag_props, package_command, prepare_run_dir, run_exec_files,
    tail_lines, run_test_process, build_batch_sys_props, leak_check, install_signal_cleanup, write_run_record, summarize_runs,
    merge_exec, run_step)
from common_lib.build_meta import detect_gradle_java_version  # noqa: E402
from common_lib import startup_probe  # noqa: E402
from common_lib.startup_probe import (  # noqa: E402,F401 — 계약 함수 재노출 (단일 정의는 startup_probe)
    recommended_allowance, manifest_is_boot_loader, find_app_jar, append_registry, ProbeError, LOADER_PATH)
from common_lib.run_resources import (  # noqa: E402,F401 — 3a Task 9 에서 옮긴 정의를 같은 이름으로 재노출 (2차 selftest 가 cli.<name> 으로 참조)
    schema_prefix, show_databases_sql, filter_run_schemas, read_registry, mysql_command, leaked_schemas,
    drop_registered_schemas, schema_precheck, build_override, detect_java_release, find_javac, merge_run_exec,
    javac_major, OverrideBuildError, OVERRIDE_SOURCES, OVERRIDE_TEMPLATES, MIN_TOOL_JAVAC, MIN_TARGET_RELEASE, _SCHEMA_NAME_RX, _CONNECT_ERR_RX, _mysql,
    filter_run_names, rabbitmqctl, db_admin_sys_props, schema_sys_props, ENV_DB_ADMIN_PASSWORD, secret_env, stale_support_classes)
from common_lib import build_cli, config_sources, executor_build, forms, shared_sut  # noqa: E402
from common_lib.coverage_tools import secret_literals, register_secrets, jar_content_digest  # noqa: E402
from common_lib.runtime_adapters.base import RUNTIME_JSON  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import agent_build  # noqa: E402 — 4b bbtg agent 빌드 (spec §4.5)


def _load_rbj():
    """4a run-batch-job 의 비 Boot 사전 검사 헬퍼(sandbox_yaml_errors·forms_precheck·unsupported_test_errors·record_leaks 등)를 같은 정의로 쓴다 (복제 금지, 4b §10)."""
    import importlib.util
    if "rbj_cli" not in sys.modules:
        spec = importlib.util.spec_from_file_location("rbj_cli", Path(__file__).resolve().parent.parent / "run-batch-job" / "cli.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules["rbj_cli"] = mod
        spec.loader.exec_module(mod)
    return sys.modules["rbj_cli"]


rbj = _load_rbj()

DEFAULT_COMPOSE = "docker/docker-compose.yml"
# 4b (spec §4.3·§6.2·§10): agent jar·테스트별 agent 설정·테스트별 overlay — compose 디렉터리 아래, launcher 가 run -v 로 붙인다
AGENT_DIR, AGENT_CFG_DIR, OVERLAY_DIR = "bbtg-agent", "bbtg-agent-cfg", "bbtg-overlay"
BUILD_SERVICES = ("scheduled", "scheduled-inject")       # compose build 후보 — compose 모델에 있는 것만 (비 Boot 는 scheduled-inject 없음, spec §6.2)
NONBOOT_VIAS = ("jvm_sysprop", "env", "overlay_file")     # ScheduledLauncher(비 Boot)가 적용하는 수단 (spec §8.1)
TEST_FILLED_ROLES = ("schedule", "cohabitant_schedule")  # 값은 생성 테스트가 extraArgs 로 준다 — 실행기가 채우는 role 이 아니다 (spec §8.1)
ENV_SECRET_VALUES = "BBTG_SCHED_SECRET_VALUES"           # 비밀 리터럴은 argv 가 아니라 env 로만 (spec §8.1, 4a E-20)
ENV_DB_PASSWORD = "BBTG_SCHED_DB_PASSWORD"               # 비 Boot 앱 사용자 비밀번호 폴백(runtime.json container_db.password) — env 로만, TestSchema 가 읽는다

LAUNCH_TAIL_LINES = 200
BOOT_LAUNCHERS = ("org.springframework.boot.loader.launch.JarLauncher", "org.springframework.boot.loader.launch.PropertiesLauncher",
                  "org.springframework.boot.loader.launch.WarLauncher", "org.springframework.boot.loader.JarLauncher",
                  "org.springframework.boot.loader.PropertiesLauncher", "org.springframework.boot.loader.WarLauncher")
STARTUP_JSON = ".bbtg/artifacts/test-env/scheduled-startup.json"
RUNS_DIR = ".bbtg/artifacts/batch-runs"
# 3a REQ-253c: 브로커가 compose 에 있으면 스케줄 테스트 SUT 의 리스너 컨테이너가 기동하지 않게 한다 (공유 SUT 의 경쟁 소비자 방지)
LISTENER_AUTOSTART_OFF = ("--spring.kafka.listener.auto-startup=false", "--spring.rabbitmq.listener.simple.auto-startup=false",
                          "--spring.rabbitmq.listener.direct.auto-startup=false")


# ---------------------------------------------------------------- allowance (산식 단일 정의는 startup_probe.recommended_allowance)

def allowance_parallelism(n) -> int:
    """--batch-parallelism 미지정이면 2 (spec §4.2 기본, parallelism_props 와 같은 기본값)."""
    return n or 2


# ---------------------------------------------------------------- 입력 해석 (prepare-test-env·compose·DB URL)

def needs_inject_precheck(test_classes: str) -> bool:
    """주입 경로를 쓸 수 있는 생성 클래스(*ScheduledBlackBoxTest·*QuartzBlackBoxTest)가 있거나 전체 실행이면 scheduled-inject 도 검사한다."""
    names = [c.strip().split("#")[0].split(".")[-1] for c in (test_classes or "").split(",") if c.strip()]
    return not names or any(n.endswith(("ScheduledBlackBoxTest", "QuartzBlackBoxTest")) for n in names)


def resident_only(test_classes: str, batch_map_dir: Path) -> bool:
    """선택한 클래스가 모두 상주형(F6a resident_loop, 원래 진입점 기동) 테스트면 True — scheduled-inject·override.jar 를 요구하지 않는다."""
    names = [c.strip().split("#")[0].split(".")[-1] for c in (test_classes or "").split(",") if c.strip()]
    if not names:
        return False
    resident = set()
    for f in (batch_map_dir.glob("*.json") if batch_map_dir.is_dir() else []):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("kind") == "resident_loop" and d.get("pascal_name") and (d.get("trigger") or {}).get("service") != "scheduled-inject":
            resident.add(d["pascal_name"] + "ScheduledBlackBoxTest")
    return all(n in resident for n in names)


def extra_props(items) -> list:
    """--extra-sys-prop KEY=VALUE → -DKEY=VALUE. 형식이 틀리면 None."""
    out = []
    for item in items or []:
        key, sep, value = item.partition("=")
        if not sep or not re.fullmatch(r"[\w.\-]+", key):
            return None
        out.append("-D%s=%s" % (key, value))
    return out


def parse_db_url(url: str):
    """jdbc:<type>://host[:port]/<db>[?…] → (dialect, base). 없으면 (None, None)."""
    m = re.match(r"jdbc:(\w+)://[^/]+/([^?;/]+)", url or "")
    if not m:
        return None, None
    return ("mariadb" if m.group(1) == "mariadb" else m.group(1)), m.group(2)


def load_test_env(project_dir: Path, path: str = "") -> dict:
    """prepare-test-env 산출물(.bbtg/artifacts/test-env/<project>.json) — scheduled/isolation 섹션이 있는 첫 파일. 없으면 {}."""
    files = [Path(path) if Path(path).is_absolute() else project_dir / path] if path else \
        sorted(f for f in (project_dir / ".bbtg/artifacts/test-env").glob("*.json") if f.name != Path(STARTUP_JSON).name)
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and ("isolation" in data or "scheduled" in data):
            return data
    return {}


def compose_config(compose_path: Path, docker_cmd=("docker",)) -> dict:
    try:
        p = subprocess.run(list(docker_cmd) + ["compose", "-f", str(compose_path), "config", "--no-interpolate", "--format", "json"],
                           capture_output=True, text=True, timeout=120)
        return json.loads(p.stdout) if p.returncode == 0 else {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def _service_env(cfg: dict, service: str) -> dict:
    env = ((cfg.get("services") or {}).get(service) or {}).get("environment") or {}
    if isinstance(env, list):
        env = dict(e.split("=", 1) if "=" in e else (e, "") for e in env)
    return env


def _literal(value) -> str:
    return value if isinstance(value, str) and "${" not in value else ""


def quartz_on_classpath(test_env: dict, project_dir: Path, ctx=None) -> bool:
    if "quartz" in test_env and isinstance(test_env["quartz"], dict):
        return bool(test_env["quartz"].get("present"))
    jar = ctx.find_jar() if ctx is not None else find_app_jar(project_dir)      # 4d: 어댑터 산출물 디렉터리·모듈 (ctx 없으면 4c 와 같다)
    if jar is not None:
        try:
            with zipfile.ZipFile(jar) as z:
                return any(re.fullmatch(r"BOOT-INF/lib/quartz-\d[\w.\-]*\.jar", n) for n in z.namelist())
        except (OSError, zipfile.BadZipFile):
            pass
    return True                                         # 판단 불가 → InvokeLauncher 기본값과 같게 auto-startup=false 부착


def resolve_lock_name(project_dir: Path, target: str):
    """--probe-shedlock-target `FQN#method[=lockName]` → (target, lock). 락 이름이 없으면 batch-map 의 shedlock.name, 그래도 없으면 None(메서드명)."""
    target, _, lock = (target or "").partition("=")
    if lock:
        return target, lock
    for f in sorted((project_dir / ".bbtg/artifacts/batch-map").glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict) and data.get("name") == target and isinstance(data.get("shedlock"), dict):
            return target, data["shedlock"].get("name")
    return target, None


# ---------------------------------------------------------------- 4b 비 Boot 상주형 (spec §10)

def batch_maps(project_dir: Path) -> list:
    """읽을 수 있는 batch-map 전부 (index.json·깨진 파일 제외 — 깨진 파일은 forms_precheck 의 corrupt_maps 가 드러낸다)."""
    out = []
    d = project_dir / ".bbtg/artifacts/batch-map"
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        if f.name == "index.json":
            continue
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict):
            out.append(m)
    return out


def resident_nonboot_maps(project_dir: Path) -> list:
    """상주형 비 Boot(F3·F5·F8·F9 상주형) batch-map — generation: unsupported 포함 (선택 거부 검사가 쓴다). 엔트리 술어 rbj.resident_nonboot."""
    return [m for m in batch_maps(project_dir) if rbj.resident_nonboot(m)]


def is_nonboot_app(project_dir: Path) -> bool:
    """비 Boot 실행 경로를 탈지 — runtime.json runtime ∈ {spring, plain} 이거나 상주형 비 Boot batch-map 이 있다 (Boot 앱엔 runtime.json 이 없다)."""
    return forms.is_nonboot(rbj.load_runtime(project_dir)) or bool(resident_nonboot_maps(project_dir))


def agent_precheck(project_dir: Path, cdir: Path) -> list:
    """injection.mode == "agent" 인 (미지원 아닌) batch-map 이 있으면 <compose dir>/bbtg-agent 빌드가 현재 소스와 맞아야 한다 (spec §4.5, Boot F7 포함)."""
    if not any((m.get("injection") or {}).get("mode") == "agent" and m.get("generation") != "unsupported" for m in batch_maps(project_dir)):
        return []
    msg = agent_build.check_built(cdir / AGENT_DIR)
    return [msg] if msg else []


def stale_jar_error(project: Path, runtime: dict, require_jar: bool = True) -> str:
    """runtime.json jar_digest(prepare-test-env 가 기록한 jar 내용 다이제스트)와 지금 jar 의 다이제스트가 다르면 사유, 같으면 ''.
    require_jar=False 면 jar 가 아직 없을 때(패키징 전) 통과시킨다. jar_digest 가 없으면 항상 사유(fail closed)."""
    want = runtime.get("jar_digest")
    if not want:
        return "runtime.json 에 jar_digest 가 없습니다 — 패키징 뒤 prepare-test-env --resolve-classpath 를 다시 실행하세요"
    jar = project / runtime["jar"] if runtime.get("jar") else None
    current = jar_content_digest(jar) if jar is not None else None
    if current is None and not require_jar:
        return ""
    if current != want:
        return "stale jar: %s 의 내용이 runtime.json jar_digest 와 다릅니다 — re-run prepare-test-env (--resolve-classpath)" % (runtime.get("jar") or "jar")
    return ""


def module_test_root(project: Path, opts=None):
    """대상 모듈의 테스트 소스 루트(절대 경로) — Maven·Gradle `src/test/java`, Ant·Eclipse `bbtg-test/java`, 멀티 모듈은 `<module>/…`.
    빌드 판정 사유가 있으면 None(그 사유는 뒤의 executor_build.resolve 가 EXIT_PRECHECK 로 낸다) — 이때 기존 기본값(src/test/java)을 쓴다."""
    try:
        ctx = executor_build.resolve(project, opts, rbj.load_runtime(project), None, check_tool=False)
    except executor_build.BuildPrecheck:
        return None
    return ctx.module.root(project) / ctx.module.test_source_root


def nonboot_precheck(project: Path, compose: Path, maps: list, classes: str, build: str = None, docker_cmd=("docker",), test_root=None) -> list:
    """비 Boot 상주형 실행 사전 검사 (spec §10) → 오류 목록(비면 통과, 하나라도 있으면 exit 3).
    runtime.json(unsupported 없음·services 에 scheduled), forms-probe 의 jar 다이제스트, scheduled 가 internal bbtg-sandbox 에만(모델 + YAML 원문),
    agent 빌드, 값이 비었거나 모르는 role 의 override, 선택한 테스트 클래스의 unsupported batch-map(pascal_name 대조). scheduled-startup.json·override.jar 는 요구하지 않는다."""
    runtime = rbj.load_runtime(project)
    errs = []
    if not runtime:
        errs.append("%s 없음 — 먼저 prepare-test-env --path . --resolve-classpath 를 실행하세요" % RUNTIME_JSON)
    elif "scheduled" not in (runtime.get("services") or ["batch"]):
        errs.append("runtime.json services=%s 에 scheduled 가 없습니다 — 상주형 진입점이 있는 앱이면 prepare-test-env 를 다시 실행하세요"
                    % (runtime.get("services") or ["batch"]))
    if runtime and not runtime.get("unsupported"):
        stale = stale_jar_error(project, runtime, require_jar=False)       # 패키징 전이면 jar 가 아직 없을 수 있다 — 패키징 뒤 다시 본다
        if stale:
            errs.append(stale)
    errs += rbj.forms_precheck(project, compose, build or executor_build.build_id(project), docker_cmd=docker_cmd,
                               service="scheduled", profile="scheduled", map_filter=rbj.resident_nonboot)
    errs += agent_precheck(project, compose.parent)
    values = dict(rbj.role_values(runtime), **{r: "<test extraArgs>" for r in TEST_FILLED_ROLES})
    for m in maps:
        if m.get("generation") != "unsupported":
            errs += config_sources.unresolved_overrides(m.get("overrides"), values, m.get("name") or "", appliable=NONBOOT_VIAS)
    errs += rbj.unsupported_test_errors(project, classes, suffix="ScheduledBlackBoxTest", test_root=test_root,   # 4d: 모듈 test_source_root (Ant/Eclipse bbtg-test/java)
                                        pred=lambda m: forms.is_resident(m) and forms.is_nonboot(m))      # 엔트리 술어 — F9 상주형 포함 (spec §3.1)
    return list(dict.fromkeys(errs))


def build_services(compose_path: Path, docker_cmd=("docker",)) -> list:
    """compose build 대상 = compose 모델(--profile scheduled) 서비스 ∩ {scheduled, scheduled-inject} (spec §10)."""
    services = shared_sut.compose_config(compose_path, docker_cmd=docker_cmd, profiles=("scheduled",)).get("services") or {}
    return [s for s in BUILD_SERVICES if s in services]


def forms_run_config(project_dir: Path, cdir: Path, nonboot: bool, db_password: str = "", env_db_password: str = "", admin_password: str = "") -> tuple:
    """테스트 JVM 의 4b sys props 와 env → (props, env). agent·설정·overlay 디렉터리와 runtime.json·프로젝트 경로는 항상(Boot F7 도 agent 를 쓴다),
    비 Boot 이면 표식 -Dtest.scheduled.forms=required 와 env BBTG_SCHED_SECRET_VALUES(비밀 리터럴이 없어도 "[]" — 표식이 있으면 env 가 반드시 있어야 한다).
    env_db_password(runtime.json container_db.password 폴백)는 argv 가 아니라 env BBTG_SCHED_DB_PASSWORD 로만 — TestSchema 가 test.db.password 가 없을 때 읽는다.
    마스킹 리터럴에는 container_db·앱·admin 비밀번호를 모두 넣는다."""
    props = ["-Dtest.scheduled.agent-dir=%s" % (cdir / AGENT_DIR), "-Dtest.scheduled.agent-cfg-dir=%s" % (cdir / AGENT_CFG_DIR),
             "-Dtest.scheduled.overlay-dir=%s" % (cdir / OVERLAY_DIR), "-Dtest.scheduled.runtime-json=%s" % (project_dir / RUNTIME_JSON),
             "-Dtest.scheduled.project-dir=%s" % project_dir]
    if not nonboot:
        return props, {}
    cdb = rbj.load_runtime(project_dir).get("container_db") or {}
    secrets_ = secret_literals([cdb.get("password"), db_password, env_db_password, admin_password])
    register_secrets((), secrets_)                       # 이 프로세스의 출력 마스킹에도 (값 리터럴, 4자 이상)
    env = {ENV_SECRET_VALUES: json.dumps(secrets_, ensure_ascii=False, separators=(",", ":"))}
    if env_db_password:
        env[ENV_DB_PASSWORD] = env_db_password
    return props + ["-Dtest.scheduled.forms=required"], env


def forms_leftovers(cdir: Path, run_id: str) -> list:
    """이 RUN_ID 의 agent 설정(<cdir>/bbtg-agent-cfg/T<run>….properties)과 overlay 디렉터리(<cdir>/bbtg-overlay/T<run>…/) 잔존 — 다른 run·PROBE-* 는 제외."""
    rx = rbj._tid_rx(run_id)
    cfg_dir = cdir / AGENT_CFG_DIR
    cfgs = [p for p in (sorted(cfg_dir.iterdir()) if cfg_dir.is_dir() else []) if p.is_file() and p.suffix == ".properties" and rx.match(p.stem)]
    ovs = [Path(p) for p in rbj.overlay_leaks(cdir, run_id) if rx.match(Path(p).name)]
    return [str(p) for p in cfgs + ovs]


def sweep_forms_leftovers(cdir: Path, run_id: str) -> tuple:
    """forms_leftovers 를 지운다(overlay 에는 테스트 DB 비밀번호가 있다 — 모든 종료 경로). (found, failed). 멱등."""
    found, failed = forms_leftovers(cdir, run_id), []
    for s in found:
        p = Path(s)
        try:
            if p.is_dir():
                if not rbj._force_rmtree(p):
                    failed.append(s)
            else:
                p.unlink()
        except OSError:
            failed.append(s)
    return found, failed


def build_scheduled_sys_props(db_url, db_admin_user, db_admin_password, launcher_class, startup_allowance, max_await_seconds, batch_map_dir,
                              quartz_on_classpath, schema_base, ddl_files, ddl_strategy, registry, container_url, dialect, extra_sys_props=()) -> list:
    """부록 A.2 의 2차 sys prop 전부 (1차 test.db.*/test.batch.* 는 build_sys_props·build_batch_sys_props 가 만든다)."""
    props = db_admin_sys_props(db_url, db_admin_user) + [     # 관리자 비밀번호는 argv 가 아니라 env BBTG_DB_ADMIN_PASSWORD 로만 (4c Ruling T12-c, forms_run_config)
             "-Dtest.scheduled.service=scheduled", "-Dtest.scheduled.inject-service=scheduled-inject",
             "-Dtest.scheduled.launcher-class=%s" % (launcher_class or ""), "-Dtest.scheduled.startup-allowance=%d" % int(startup_allowance),
             "-Dtest.scheduled.max-await-seconds=%d" % int(max_await_seconds), "-Dtest.scheduled.batch-map-dir=%s" % batch_map_dir,
             "-Dtest.scheduled.quartz-on-classpath=%s" % ("true" if quartz_on_classpath else "false")] \
        + schema_sys_props(schema_base, ddl_files, ddl_strategy, registry, container_url, dialect)   # 4c: run-batch-job 1회 실행형과 공용 (Task 12)
    return props + [p if p.startswith("-D") else "-D" + p for p in (extra_sys_props or ())]



def _interrupt_once(signum, frame):
    """프로브 중 SIGINT/SIGTERM → 이후 시그널을 무시하고 KeyboardInterrupt 로 finally teardown 을 거치게 한다 (두 번째 Ctrl-C 가 정리를 끊지 않게)."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt()


# ---------------------------------------------------------------- 3a 브로커 연동 (REQ-253a·c)

def _published(cfg: dict, service: str, target: int, default: int) -> int:
    for p in ((cfg.get("services") or {}).get(service) or {}).get("ports") or []:
        if isinstance(p, dict) and str(p.get("target")) == str(target) and p.get("published"):
            try:
                return int(str(p["published"]).split("-")[0])
            except ValueError:
                break
    return default


def broker_sys_props(cfg: dict, extras) -> list:
    """compose 에 kafka/rabbitmq 가 있으면 test.kafka.bootstrap·test.broker.url·test.rabbit.mgmt-url(호스트 포트 기준)과
    test.scheduled.extra-args(리스너 자동 기동 차단 3종)를 만든다. --extra-sys-prop 로 이미 준 키는 건너뛴다. 브로커가 없으면 []."""
    services = cfg.get("services") or {}
    out = []
    if "kafka" in services:
        out.append("-Dtest.kafka.bootstrap=localhost:%d" % _published(cfg, "kafka", 19092, 19092))
    if "rabbitmq" in services:
        out.append("-Dtest.broker.url=amqp://guest:guest@localhost:%d" % _published(cfg, "rabbitmq", 5672, 5673))
        out.append("-Dtest.rabbit.mgmt-url=http://localhost:%d" % _published(cfg, "rabbitmq", 15672, 15673))
    if out:
        out.append("-Dtest.scheduled.extra-args=%s" % ",".join(LISTENER_AUTOSTART_OFF))
    given = {e.split("=", 1)[0] for e in extras or ()}
    return [p for p in out if p.split("=", 1)[0] not in given]


def leaked_probe_queues(base_cmd: list, run_id: str, cwd: Path) -> list:
    """이 run 의 RabbitProbe 임시 큐(`bbtg-probe-T<runId>…`) 잔존 (REQ-253a). 삭제하지 않는다. 조회 실패는 RuntimeError."""
    p = subprocess.run(rabbitmqctl(base_cmd, "-q", "list_queues", "--no-table-headers", "name"), cwd=str(cwd), capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise RuntimeError("rabbitmqctl list_queues 실패 rc=%d: %s" % (p.returncode, redact_text((p.stderr or p.stdout).strip()[-300:])))
    return [n for n in filter_run_names(p.stdout.splitlines(), run_id) if n.startswith("bbtg-probe-")]


# ---------------------------------------------------------------- 모드별 실행

def _fail(msg: str, code: int = EXIT_PRECHECK) -> NoReturn:
    print("❌ %s" % redact_text(msg))
    sys.exit(code)


def _build_ctx(a, project_dir: Path, check_tool: bool = False):
    """pre-step 용 빌드 컨텍스트 (4d §10.1 — 도구 JDK 검사는 각 pre-step 의 javac 검사가 맡는다). 사유면 EXIT_PRECHECK."""
    try:
        return executor_build.resolve(project_dir, build_cli.build_options(a), rbj.load_runtime(project_dir), packaging_planned=False, check_tool=check_tool)
    except executor_build.BuildPrecheck as exc:
        _fail(str(exc))


def tool_javac(a) -> str:
    """bbtg 자신이 부르는 javac (override·agent 빌드) — --javac > 도구 JDK(--tool-java-home·BBTG_TOOL_JAVA_HOME) > JAVA_HOME·PATH (spec §6.4).
    4d Task 23: Ant/Eclipse 실행은 JAVA_HOME 이 빌드 JDK 8 이라 이전에는 --build-agent 가 'javac 17+ 필요' 로 막혔다(E2E-V5)."""
    if getattr(a, "javac", ""):
        return a.javac
    home = getattr(a, "tool_java_home", None) or os.environ.get("BBTG_TOOL_JAVA_HOME") or ""
    if home and (Path(home) / "bin" / "javac").exists():
        return str(Path(home) / "bin" / "javac")
    return find_javac("")


def run_build_override(a, project_dir: Path) -> None:
    ctx = _build_ctx(a, project_dir)
    build = ctx.build
    if ctx.find_jar() is None:
        _fail("빌드 산출물 jar 없음(%s) — 먼저 패키징하세요: %s" % (ctx.artifact_hint(), ctx.package_text()))
    javac = tool_javac(a)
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
        out = build_override(project_dir, build, release, javac, tool_major=major, module=ctx.module, artifact_dir=ctx.artifact_dir(),
                             artifact_hint=ctx.artifact_hint(), package_hint=ctx.package_text())
    except OverrideBuildError as exc:
        _fail(str(exc))
    with zipfile.ZipFile(out) as z:
        classes = sorted(n for n in z.namelist() if n.endswith(".class") and "$" not in n)
    print("  ✅ override.jar (javac --release %d): %s" % (release, out))
    for n in classes:
        print("     %s" % n)


def run_build_agent(a, project_dir: Path) -> None:
    """--build-agent: <compose dir>/bbtg-agent/ 에 agent jar 빌드(다이제스트가 같으면 건너뜀). 실패는 exit 3."""
    out_dir = compose_dir(a.docker_compose, project_dir) / "bbtg-agent"
    try:
        res = agent_build.build_agent(out_dir, tool_javac(a))
    except agent_build.AgentBuildError as exc:
        _fail(str(exc))
    print("  ✅ bbtg-agent %s (ByteBuddy %s, digest %s): %s" % ("빌드" if res["built"] else "최신 — 다시 빌드하지 않음",
                                                              agent_build.AGENT_BYTE_BUDDY, res["digest"][:12], out_dir))


def run_probe(a, project_dir: Path, run_id: str) -> None:
    compose_path = project_dir / a.docker_compose
    test_env = load_test_env(project_dir, a.test_env)
    iso = ((test_env.get("isolation") or {}).get("db_per_test") or {})
    run_dir = prepare_run_dir(project_dir / RUNS_DIR / run_id, launch_mode=True)   # 프로브는 기존 실행 기록을 지우지 않는다
    target, lock = resolve_lock_name(project_dir, a.probe_shedlock_target) if a.probe_shedlock_target else (None, None)
    parallelism = allowance_parallelism(a.batch_parallelism)
    out = project_dir / STARTUP_JSON
    pctx = _build_ctx(a, project_dir)

    signal.signal(signal.SIGINT, _interrupt_once)       # SIGINT·SIGTERM 모두 finally teardown 을 거치고, 정리 중 두 번째 시그널은 무시
    signal.signal(signal.SIGTERM, _interrupt_once)
    print("  기동 프로브: run-id=%s, 병렬도 %d, ShedLock 대상=%s" % (run_id, parallelism, target or "-"))
    try:
        result = startup_probe.probe_startup(project_dir, compose_path, parallelism=parallelism, timeout=a.probe_timeout, output_path=out,
                                             run_id=run_id, registry_path=run_dir / "schemas.txt", shedlock_target=target,
                                             shedlock_lock_name=lock, ddl_files=[str(f) for f in iso.get("ddl_files") or []] or None,
                                             ddl_strategy=iso.get("ddl_strategy") or "files", module=pctx.module, artifact_dir=pctx.artifact_dir(),
                                             package_hint=pctx.package_text())
    except KeyboardInterrupt:
        print("⚠️  프로브 중단 — 컨테이너·프로브 스키마 정리 후 종료", file=sys.stderr)
        sys.exit(130)
    except (ProbeError, OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        _report_probe_teardown(out)
        _fail("기동 프로브 실패: %s (기록: %s)" % (exc, out))
    _report_probe_teardown(out)
    residual = read_registry(run_dir / "schemas.txt")
    if residual:
        print("⚠️  프로브 스키마 정리 미확인(레지스트리 잔존): %s" % ", ".join(sorted(residual)))
    if not result.get("injection_ok"):
        print("  ⚠️  주입 경로 불가 (injection_ok=false): %s — 프로퍼티 경로만 생성됩니다 (기록: %s)" % (redact_text(str(result.get("error"))), out))
        return
    print("  ✅ injection_ok=true, 기동 %.1f초, grant_ok=%s, shedlock_lock_held_ok=%s → 권장 allowance %d초 (기록: %s)"
          % (result["startup_seconds"], result["grant_ok"], result["shedlock_lock_held_ok"], result["recommended_allowance_seconds"], out))
    if result.get("warning"):
        print("  ⚠️  %s" % redact_text(result["warning"]))


def _boot_only(flag: str) -> None:
    """override.jar·기동 프로브는 Boot 전용 — 비 Boot 는 준비 신호(readiness)·overlay 로 돈다 (spec §10: 건너뛰고 안내, exit 0)."""
    print("  ℹ️  %s 은 Boot 앱 전용입니다 — 비 Boot 앱(runtime.json runtime ∈ spring/plain 또는 상주형 비 Boot batch-map)이라 건너뜁니다" % flag)


def _report_probe_teardown(out: Path) -> None:
    try:
        data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    except (OSError, ValueError):
        data = {}
    if data.get("teardown_error"):
        print("⚠️  프로브 정리 경고: %s" % redact_text(data["teardown_error"]), file=sys.stderr)


def _schema_cleanup(mysql_cmd, registry, cwd):
    def _do():
        res = drop_registered_schemas(mysql_cmd, registry, cwd)
        print("⚠️  레지스트리 잔존 스키마 DROP %d건%s%s" % (len(res["dropped"]), (" (실패: %s)" % ", ".join(res["failed"])) if res["failed"] else "",
                                                     (" (거부: %s)" % ", ".join(res["rejected"])) if res["rejected"] else ""), file=sys.stderr)
        return res
    return _do


def main():
    ap = argparse.ArgumentParser(description="스케줄(@Scheduled/Quartz) 블랙박스 테스트 실행 + 커버리지 (테스트별 DB 스키마)")
    # 1차 run-batch-job 상속
    ap.add_argument("--project-dir", required=True); ap.add_argument("--docker-compose", default="", help="compose 파일 (--build-agent 만 생략 가능: 기본 %s)" % DEFAULT_COMPOSE); ap.add_argument("--project-name", default="")
    ap.add_argument("--test-classes", default=""); ap.add_argument("--test-task", default=""); ap.add_argument("--test-cmd", default="")
    ap.add_argument("--base-package", default=""); ap.add_argument("--db-url", default=""); ap.add_argument("--db-user", default=""); ap.add_argument("--db-password", default="")
    ap.add_argument("--wiremock-url", default=""); ap.add_argument("--batch-parallelism", type=int, default=None); ap.add_argument("--run-id", default="")
    ap.add_argument("--no-coverage", action="store_true"); ap.add_argument("--include-tags", default="")
    ap.add_argument("--launch", action="store_true", help="scheduled-inject 1회 실행: --launch -- <args>"); ap.add_argument("--server-dir", default="")
    ap.add_argument("--test-timeout", type=int, default=1800)
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 패키징 단계(빌드 어댑터)를 생략 (jar 가 이미 최신일 때)")
    # 2차 추가
    ap.add_argument("--db-admin-user", default="root", help="스키마 CREATE/DROP 용 admin 사용자 (기본 root)")
    ap.add_argument("--db-admin-password", default="", help="admin 비밀번호 (기본: compose db 의 MYSQL_ROOT_PASSWORD)")
    ap.add_argument("--build-override", action="store_true", help="pre-step: docker/bbtg-override/override.jar 빌드")
    ap.add_argument("--build-agent", action="store_true", help="pre-step(4b): <compose dir>/bbtg-agent/ 에 bbtg Java agent 빌드")
    ap.add_argument("--javac", default="", help="--build-override·--build-agent 용 javac 경로 (기본 $JAVA_HOME/bin/javac → PATH)")
    ap.add_argument("--probe-startup", action="store_true", help="pre-step: 기동 프로브 → .bbtg/artifacts/test-env/scheduled-startup.json")
    ap.add_argument("--probe-shedlock-target", default="", help="프로브 ④ ShedLock lockHeld 실측 대상 FQN#method[=락이름]")
    ap.add_argument("--probe-timeout", type=int, default=180, help="프로브 기동 대기 상한(초)")
    ap.add_argument("--max-await-seconds", type=int, default=600, help="-Dtest.scheduled.max-await-seconds (런타임 가드 관측 창)")
    ap.add_argument("--extra-sys-prop", action="append", default=[], metavar="KEY=VALUE", help="테스트 JVM 에 -DKEY=VALUE 추가 (반복 가능)")
    ap.add_argument("--isolation", choices=["db-per-test", "lock"], default="", help="격리 모드 (기본: prepare-test-env 판정값). lock 이면 스키마 precheck·질의 생략")
    ap.add_argument("--test-env", default="", help="prepare-test-env 산출물 경로 (기본 .bbtg/artifacts/test-env/*.json 자동)")
    ap.add_argument("--dry-run", action="store_true", help="precheck 후 테스트 명령과 sys props 를 (비밀값 마스킹해) 출력하고 종료")
    build_cli.add_build_args(ap)                                       # 4d §10.1 공통 인자 (--java-release 는 --build-override 의 javac --release 로도 쓴다)
    ap.add_argument("launch_args", nargs="*")
    a = ap.parse_args()
    opts = build_cli.build_options(a)
    if not a.docker_compose:
        if not a.build_agent:
            ap.error("the following arguments are required: --docker-compose")
        a.docker_compose = DEFAULT_COMPOSE
    project_dir = Path(a.project_dir).resolve()
    if a.run_id and not valid_run_id(a.run_id):
        _fail("--run-id 는 영숫자 1~10자여야 합니다 (받은 값: %r) — tid = T<runId><nonce 4><seq 4>, 스키마 <base>_<tid> ≤ 60자" % a.run_id)
    run_id = a.run_id or secrets.token_hex(3)

    nonboot = is_nonboot_app(project_dir)
    if a.build_override or a.build_agent or a.probe_startup:      # pre-step 모드 (여럿이면 agent → 오버라이드 → 프로브, spec §10)
        if a.build_agent:
            run_build_agent(a, project_dir)
        if a.build_override:
            _boot_only("--build-override") if nonboot else run_build_override(a, project_dir)
        if a.probe_startup:
            _boot_only("--probe-startup") if nonboot else run_probe(a, project_dir, run_id)
        sys.exit(EXIT_OK)

    project_name = normalize_project_name(a.project_name or ("bbtg-" + project_dir.name))
    compose_path = project_dir / a.docker_compose
    cdir = compose_dir(a.docker_compose, project_dir)
    base = compose_cmd(a.docker_compose, project_name)
    override_jar = cdir / "bbtg-override" / "override.jar"

    if a.launch:
        errs = precheck_compose(compose_path, service="scheduled-inject", require_profiles=("scheduled",), require_bbtg_volume=True,
                                require_tz=True, launcher_classes=BOOT_LAUNCHERS)
        if errs:
            for e in errs: print("❌ %s" % e)
            sys.exit(EXIT_PRECHECK)
        if not override_jar.is_file():
            _fail("%s 없음 — 먼저 run-scheduled-job --build-override 를 실행하세요" % override_jar)
        install_signal_cleanup(run_id, graceful=True)
        run_dir = prepare_run_dir(project_dir / RUNS_DIR / run_id, True)
        name = "bbtg-%s-launch" % run_id
        cmd = base + ["run", "--rm", "--name", name, "--label", "bbtg.run=" + run_id, "scheduled-inject"] + a.launch_args
        t0 = datetime.now(timezone.utc).isoformat()
        rc, out, err, timed_out, _leaked = run_test_process(cmd, project_dir, a.test_timeout, run_id, graceful=True)
        tail = tail_lines(out, LAUNCH_TAIL_LINES)
        write_run_record(run_dir, "launch", a.launch_args, -1 if timed_out else rc, t0, datetime.now(timezone.utc).isoformat(), tail, 0, name)
        print(redact_text(tail))
        if err.strip():
            print(redact_text(tail_lines(err, 40)), file=sys.stderr)
        if timed_out:
            _fail("scheduled-inject 실행 타임아웃 (%ds) — 프로세스 그룹 종료·컨테이너 정리 후 실패" % a.test_timeout, EXIT_TESTS)
        sys.exit(rc)

    # ---- precheck (비용 큰 단계 전에 전부) ----
    startup_path = project_dir / STARTUP_JSON
    startup = None
    if startup_path.is_file() and not nonboot:                    # 주입 precheck 요구 여부의 근거라 먼저 읽는다 (비 Boot 는 쓰지 않는다 — spec §10)
        try:
            startup = json.loads(startup_path.read_text(encoding="utf-8"))
        except ValueError:
            _fail("%s 를 JSON 으로 읽을 수 없습니다 — --probe-startup 을 다시 실행하세요" % STARTUP_JSON)
    errs = precheck_compose(compose_path, service="scheduled", require_profiles=("scheduled",), require_tz=True)
    test_root = module_test_root(project_dir, opts)               # 4d Task 23: 테스트 클래스 탐색 루트 = 모듈 test_source_root (None → src/test/java)
    need_inject = False
    if nonboot:                                                   # 비 Boot 상주형: scheduled-inject·override.jar·scheduled-startup.json 을 요구하지 않는다 (REQ-520a)
        errs += nonboot_precheck(project_dir, compose_path, resident_nonboot_maps(project_dir), a.test_classes, executor_build.build_id(project_dir, opts), test_root=test_root)
    else:
        # 주입 precheck·override.jar 는 프로브가 주입 가능(injection_ok=true)이라 판정했거나 아직 판정 전(파일 없음)일 때만 요구한다 —
        # 비-Boot(shaded) jar 의 프로퍼티 경로 전용 흐름은 scheduled-inject·override.jar 없이 실행된다
        # 상주형(F6a)만 고른 실행은 원래 진입점(scheduled)만 띄우므로 주입 precheck 를 요구하지 않는다 (REQ-532a)
        need_inject = needs_inject_precheck(a.test_classes) and not resident_only(a.test_classes, project_dir / ".bbtg/artifacts/batch-map")
        if need_inject and (startup is None or startup.get("injection_ok") is True):
            errs += precheck_compose(compose_path, service="scheduled-inject", require_profiles=("scheduled",), require_bbtg_volume=True,
                                     require_tz=True, launcher_classes=BOOT_LAUNCHERS)
            if not errs and not override_jar.is_file():
                errs.append("%s 없음 — 먼저 run-scheduled-job --build-override 로 오버라이드 jar 를 만드세요" % override_jar)
        errs += agent_precheck(project_dir, cdir)                 # Boot F7: injection.mode == "agent" 면 agent 빌드 검사만 더한다 (REQ-552b)
    services_to_build = build_services(compose_path)
    if "scheduled" not in services_to_build:
        errs.append("compose 모델(--profile scheduled)에서 scheduled 서비스를 찾지 못해 빌드 대상을 정할 수 없습니다: %s" % compose_path)
    if errs:
        for e in dict.fromkeys(errs): print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    if startup is None and not nonboot:
        _fail("%s 없음 — 먼저 run-scheduled-job --probe-startup 으로 기동 프로브를 실행하세요 (allowance·injection 판정 근거)" % STARTUP_JSON)
    startup = startup or {}
    extras = extra_props(a.extra_sys_prop)
    if extras is None:
        _fail("--extra-sys-prop 는 KEY=VALUE 형식이어야 합니다: %r" % a.extra_sys_prop)
    cfg = compose_config(compose_path)
    test_env = load_test_env(project_dir, a.test_env)
    iso = ((test_env.get("isolation") or {}).get("db_per_test") or {})
    dialect, schema_base = parse_db_url(a.db_url)
    # lock 으로 내리는 것은 명시(--isolation lock) 또는 prepare-test-env 판정(supported == false)뿐이다 — 기준값을 못 읽었다고 조용히 내리지 않는다
    if a.isolation == "lock":
        isolation = "lock"
        print("  isolation=lock (--isolation lock) — 스키마 권한 확인·스키마 질의 생략")
    elif not a.isolation and iso.get("supported") is False:
        isolation = "lock"
        print("  isolation=lock (prepare-test-env isolation.db_per_test.supported=false: %s) — 스키마 권한 확인·스키마 질의 생략" % (iso.get("reason") or "사유 없음"))
    else:
        isolation = "db-per-test"
        if not a.db_url:
            _fail("db_per_test 실행에 --db-url 이 필요합니다 — 호스트에서 접속하는 JDBC URL(예: --db-url jdbc:mysql://localhost:13307/settledb). "
                  "admin 접속(test.db.admin.url)과 스키마 이름 기준(test.schema.base)이 이 값에서 나옵니다 (compose 의 SPRING_DATASOURCE_URL 은 컨테이너 기준이라 쓰지 않음)")
        if dialect not in ("mysql", "mariadb"):
            _fail("--db-url 의 DB 종류(%s)는 db_per_test 를 지원하지 않습니다 (MySQL/MariaDB 만) — inspect-batch --isolation lock 으로 lock 모드 테스트를 생성하고 "
                  "run-scheduled-job --isolation lock 으로 실행하세요" % (dialect or "알 수 없음: %s" % a.db_url))
        if not schema_base or not _SCHEMA_NAME_RX.match(schema_base):
            _fail("--db-url 에서 DB 이름을 읽을 수 없습니다 (jdbc:mysql://host:port/<db>, 받은 값 %s) — db_per_test 스키마 이름의 기준입니다" % a.db_url)
    # 앱 사용자(-Dtest.db.user): TestSchema 가 스키마별 GRANT 대상으로 쓴다 — 미지정이면 compose scheduled 의 SPRING_DATASOURCE_USERNAME/PASSWORD
    sched_env = _service_env(cfg, "scheduled")
    # 비 Boot compose 에는 SPRING_DATASOURCE_* 가 없다 — 사용자·URL·비밀번호는 runtime.json container_db. 비밀번호 폴백은 argv(-Dtest.db.password)가
    # 아니라 env BBTG_SCHED_DB_PASSWORD 로만 넘긴다 (spec §8.1: 비밀은 env 로만). --db-password 를 명시해도 argv 가 아니라 env BBTG_DB_PASSWORD 로만 간다(T12-e)
    nb_db = (rbj.load_runtime(project_dir).get("container_db") or {}) if nonboot else {}
    db_user = a.db_user or _literal(sched_env.get("SPRING_DATASOURCE_USERNAME")) or _literal(nb_db.get("user"))
    db_password = a.db_password or _literal(sched_env.get("SPRING_DATASOURCE_PASSWORD"))
    env_db_password = _literal(nb_db.get("password")) if nonboot and not db_password else ""
    if isolation == "db-per-test" and not db_user:
        _fail("db_per_test 실행에 앱 DB 사용자가 필요합니다 — --db-user 를 주거나 compose scheduled 서비스에 SPRING_DATASOURCE_USERNAME(리터럴)을 두세요 "
              "(스키마별 GRANT 대상)")
    if nonboot and isolation == "db-per-test" and not (db_password or env_db_password):
        _fail("비 Boot db_per_test 실행에 앱 DB 비밀번호가 필요합니다 — --db-password 를 주거나 prepare-test-env 로 runtime.json container_db.password 를 채우세요 "
              "(비 Boot compose 에는 SPRING_DATASOURCE_PASSWORD 가 없습니다. TestSchema 가 앱 사용자로 테스트 스키마에 접속합니다)")
    if not nonboot and not startup.get("injection_ok") and need_inject:
        print("⚠️  scheduled-startup.json injection_ok=false — 주입 경로 테스트는 실패합니다 (%s)" % redact_text(str(startup.get("error"))))
    admin_password = a.db_admin_password or _literal(_service_env(cfg, "db").get("MYSQL_ROOT_PASSWORD"))
    mysql_cmd = mysql_command(base, a.db_admin_user, admin_password, dialect or "mysql")
    try:                                                                # 4d §10.1: classify → layout → module → 도구 JDK (사유면 EXIT_PRECHECK)
        ctx = executor_build.resolve(project_dir, opts, rbj.load_runtime(project_dir), run_id, packaging_planned=not a.skip_package)
        if not a.no_coverage and jacoco_precheck(ctx.java_release):
            raise executor_build.BuildPrecheck(jacoco_precheck(ctx.java_release))     # R-14 (사유가 아닌 안내 문구)
        if not a.skip_package:
            ctx.package_step()                                          # M-I5: 런타임 어댑터 packaging() — 비 Boot Gradle 은 bootJar 가 아니다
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
    scan = load_test_assets_scan(project_dir)
    invocation = resolve_test_invocation(project_dir, a.test_classes, scan, test_task=a.test_task, test_cmd=a.test_cmd)
    invocation["errors"] = list(invocation["errors"]) + stale_support_classes(project_dir, test_root)   # 4c T12-d: env 비밀 폴백 없는 옛 지원 클래스 (4d: 모듈 테스트 루트)
    if invocation["errors"]:
        for e in invocation["errors"]: print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)

    run_dir_path = project_dir / RUNS_DIR / run_id
    registry = run_dir_path / "schemas.txt"
    ddl_files = [Path(f) if Path(f).is_absolute() else project_dir / f for f in (iso.get("ddl_files") or [])] or sorted((cdir / "init-db").glob("*.sql"))
    container_url = _literal(_service_env(cfg, "scheduled").get("SPRING_DATASOURCE_URL")) or _literal(nb_db.get("url")) or \
        ("jdbc:%s://db:3306/%s?%s" % (dialect, schema_base, "timezone=UTC" if dialect == "mariadb" else "connectionTimeZone=UTC") if schema_base else "")
    allowance = recommended_allowance(float(startup.get("startup_seconds") or 0), allowance_parallelism(a.batch_parallelism))
    launcher_class = ((test_env.get("scheduled") or {}).get("launcher_class")) or startup.get("launcher_class") or ""
    props = build_sys_props("", a.db_url, db_user, db_password, a.wiremock_url, {}, password_env=True) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, executor_build.compose_for_tests(ctx, a.docker_compose), project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % run_dir_path, "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + build_scheduled_sys_props(a.db_url, a.db_admin_user, admin_password, launcher_class, allowance, a.max_await_seconds,
                                    project_dir / ".bbtg/artifacts/batch-map", quartz_on_classpath(test_env, project_dir, ctx), schema_base or "",
                                    ddl_files, iso.get("ddl_strategy") or "files", registry, container_url, dialect or "mysql", extras) \
        + broker_sys_props(cfg, extras) + tag_props(a.include_tags, build)
    fprops, fenv = forms_run_config(project_dir, cdir, nonboot, db_password, env_db_password, admin_password)   # 4b: agent·overlay 디렉터리, 비 Boot 표식 + 비밀은 env 로만 (spec §10)
    props += fprops + ctx.resource_props()                              # 4d Task 15: -Dbbtg.resource.roots
    fenv = {**fenv, **secret_env(db_password, admin_password)}   # 관리자(T12-c)·앱 DB(T12-e) 비밀번호는 env 로만 — test_step 전에 합친다(Ant/Eclipse call 단계는 생성 시 env 를 쓴다, 4d Task 23)
    try:
        step = ctx.test_step(a.test_classes, invocation, props, fenv)
    except executor_build.BuildPrecheck as exc:
        _fail(str(exc))
    cmd = step.argv
    if a.dry_run:
        print("  [dry-run] isolation=%s, allowance=%d초 (startup %.1f초 × 병렬도 %d)" % (isolation, allowance, float(startup.get("startup_seconds") or 0),
                                                                                    allowance_parallelism(a.batch_parallelism)))
        print("  테스트 실행: %s" % (" ".join(redact_sys_props(cmd)) if cmd is not None else step.label))
        for p in redact_sys_props(props):
            print("    %s" % p)
        sys.exit(EXIT_OK)

    # ---- 실행 ----
    db_per_test = isolation == "db-per-test"
    schema_cleanup = _schema_cleanup(mysql_cmd, registry, project_dir) if db_per_test else None

    def _signal_cleanup():                                        # 시그널 경로: 컨테이너 정리 뒤 이 run 의 agent 설정·overlay(테스트 DB 비밀번호) → 레지스트리 스키마
        sweep_forms_leftovers(cdir, run_id)
        return schema_cleanup() if schema_cleanup else None
    install_signal_cleanup(run_id, extra_cleanup=_signal_cleanup, graceful=True)
    server_dir.mkdir(parents=True, exist_ok=True)
    out_dir = cdir / "jacoco-output"
    if not a.no_coverage:
        out_dir.mkdir(exist_ok=True)
        for old in run_exec_files(out_dir, run_id): old.unlink()
    run_dir = prepare_run_dir(run_dir_path, False)
    run_step(base + ["up", "-d", "--wait"], project_dir, "인프라 기동(compose up --wait)")
    if db_per_test:
        ok, why = schema_precheck(mysql_cmd, run_id, project_dir, registry=registry)
        if not ok:
            _fail("스키마 생성 권한 precheck 실패 (admin=%s: CREATE DATABASE bbtg_precheck_%s): %s\n"
                  "   → 권한을 줄 수 없으면 inspect-batch --isolation lock 으로 lock 모드 테스트를 생성하고 run-scheduled-job --isolation lock 으로 실행하세요"
                  % (a.db_admin_user, run_id, why))
    if not a.skip_package:
        executor_build.package_or_exit(ctx)                              # adapter.package(runtime 패키징 의도) + 비 Boot runtime.json jar_digest 갱신 (M-I5)
    if nonboot:                                                   # 실제로 이미지에 들어갈 jar(패키징 뒤)가 prepare-test-env 가 본 jar 인지 compose build 전에 다시 확인
        stale = stale_jar_error(project_dir, rbj.load_runtime(project_dir))
        if stale:
            _fail(stale)
    run_step(base + ["build"] + services_to_build, project_dir, "%s 이미지 빌드" % "/".join(services_to_build))   # compose 모델에 있는 서비스만 (spec §10)
    print("  테스트 실행: %s" % (" ".join(redact_sys_props(cmd)) if cmd is not None else step.label))
    rc, out, err, timed_out, leaked_on_timeout = executor_build.run_test(                                   # 비밀은 env 로 (E-20)
        step, lambda argv: run_test_process(argv, project_dir, a.test_timeout, run_id, graceful=True, env={**(step.env or {}), **fenv} or None),
        timeout=a.test_timeout, run_id=run_id, graceful=True)          # call 단계(Ant·Eclipse junit_runner)도 --test-timeout
    print(redact_text(out[-6000:])); print(redact_text(err[-2000:]), file=sys.stderr)
    if timed_out:
        sweep_forms_leftovers(cdir, run_id)
        dropped = _schema_cleanup(mysql_cmd, registry, project_dir)() if db_per_test else {"dropped": []}
        _fail("테스트 타임아웃 (%ds) — 프로세스 그룹 종료, bbtg.run=%s 컨테이너 %d개 정리, 레지스트리 스키마 %d개 DROP"
              % (a.test_timeout, run_id, len(leaked_on_timeout), len(dropped["dropped"])), EXIT_TESTS)
    ran, failures, errors, skipped = ctx.test_counts(out + err, invocation)
    summary = summarize_runs(run_dir) if any(p.name != "summary.json" for p in run_dir.glob("*.json")) else {"runs": 0}
    print("  컨테이너 실행 %d회, summary=%s" % (summary.get("runs", 0), json.dumps(summary)))
    exit_code = EXIT_OK
    if ran is None:
        print("❌ 테스트 결과를 파싱할 수 없습니다 (surefire 요약/Gradle XML 없음) — 실행 로그를 확인하세요"); exit_code = EXIT_TESTS
    elif ran == 0:
        print("❌ 실행 건수 0 — 공허한 green 방지: 테스트가 선택되지 않았습니다 (클래스명/태스크 확인)"); exit_code = EXIT_TESTS
    elif rc != 0 or failures + errors:
        print("❌ 테스트 실패 (failures=%d errors=%d / %d)" % (failures, errors, ran)); exit_code = EXIT_TESTS
    if not a.no_coverage and exit_code == EXIT_OK:
        dest = server_dir / "server-coverage.exec"
        inputs = run_exec_files(out_dir, run_id)
        merged_ok, merge_msg = merge_run_exec(inputs, dest, cli_jar, include_previous=bool(a.server_dir)) if inputs else (False, "")
        if not inputs:
            print("❌ 컨테이너 미실행 — 머지할 exec 가 없습니다 (테스트가 ScheduledLauncher/InvokeLauncher 를 거치지 않았거나 JAVA_TOOL_OPTIONS 주입 실패)"); exit_code = EXIT_TESTS
        elif not merged_ok:
            print("❌ %s — 커버리지 게이트를 통과로 보지 않습니다" % merge_msg); exit_code = EXIT_TESTS
        else:
            print("  %s" % merge_msg)
            summary_cov = ctx.report(server_dir, cli_jar, a.base_package)
            if summary_cov:
                print_summary(summary_cov, a.base_package)
            else:
                print("❌ 커버리지 리포트 생성 실패 (classes 디렉터리 없음 또는 jacoco report 오류) — 커버리지 게이트를 통과로 보지 않습니다"); exit_code = EXIT_TESTS
    # ---- 누수 검사: 컨테이너(1차) + 이 run 의 스키마 (정상 경로는 보고만, 삭제하지 않음) ----
    leaked = leak_check(run_id, graceful=True)
    try:
        schemas = leaked_schemas(mysql_cmd, schema_base or "", run_id, registry, project_dir, query_db=db_per_test)
        schema_err = None
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        schemas, schema_err = [], str(exc)
    if leaked:
        print("❌ 누수 검출: bbtg.run=%s 컨테이너 %d개 잔존 → 정리함. 테스트의 타임아웃/정리 경로를 확인하세요" % (run_id, len(leaked)))
    if schemas:
        print("❌ 스키마 누수 검출 (이 run 의 잔존 스키마 %d개 — 삭제하지 않음, TestSchema.close()/drop() 경로를 확인하세요):" % len(schemas))
        for s in schemas:
            print("     %s" % s)
    if schema_err:
        print("❌ 스키마 누수 검사 실패 — 누수 0 으로 보지 않습니다: %s" % schema_err)
    probe_queues, probe_err = [], None
    if "rabbitmq" in (cfg.get("services") or {}):                # 3a REQ-253a: RabbitProbe 를 쓰는 테스트의 임시 큐
        try:
            probe_queues = leaked_probe_queues(base, run_id, project_dir)
        except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
            probe_err = str(exc)
    if probe_queues:
        print("❌ 프로브 큐 누수 검출 (bbtg-probe-T%s* %d개 — 삭제하지 않음, RabbitProbe.close() 경로를 확인하세요):" % (run_id, len(probe_queues)))
        for q in probe_queues:
            print("     %s" % q)
    if probe_err:
        print("❌ 프로브 큐 누수 검사 실패 — 누수 0 으로 보지 않습니다: %s" % probe_err)
    # 4b (spec §10·§12): 이 run 의 agent 설정·overlay 잔존(정리 먼저 — overlay 에는 테스트 DB 비밀번호가 있다, 그다음 보고) + leak:true 실행 기록
    forms_left, forms_failed = sweep_forms_leftovers(cdir, run_id)
    rec_left = rbj.record_leaks(run_dir)
    if forms_left:
        print("❌ agent 설정·overlay 누수 검출 (이 run 의 잔존 %d개 → 정리함%s) — ScheduledLauncher.close() 경로를 확인하세요:"
              % (len(forms_left), (", 지우지 못한 것: %s" % ", ".join(forms_failed)) if forms_failed else ""))
        for s in forms_left:
            print("     %s" % s)
    if rec_left:
        print("❌ 실행 기록 leak:true (agent 설정·overlay 삭제 실패): %s — %s 를 확인하세요" % (", ".join(rec_left), run_dir))
    if leaked or schemas or schema_err or probe_queues or probe_err or forms_left or rec_left:
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
    else:
        print("  ✅ 누수 0 (label=bbtg.run=%s, 스키마 %s*)" % (run_id, schema_prefix(schema_base or "", run_id)))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
