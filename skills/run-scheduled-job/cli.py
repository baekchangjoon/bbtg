#!/usr/bin/env python3
"""run-scheduled-job — 스케줄(@Scheduled/Quartz) 블랙박스 테스트 실행기 (spec §4.2, §2.3).

pre-step 2종과 테스트 실행 루프를 맡는다.
  --build-override  템플릿 오버라이드 소스 4종을 SUT fat jar 의 BOOT-INF/lib·classes 로 컴파일 → docker/bbtg-override/override.jar
  --probe-startup   common_lib.startup_probe 를 호출·확장(레지스트리·bbtg.run 라벨·④ ShedLock·redact) → scheduled-startup.json
  (기본)            precheck → 인프라 기동 → 스키마 권한 precheck → 패키징·이미지 빌드 → JUnit(테스트별 DB 스키마)
                    → exec 머지·리포트 → 누수 검사(컨테이너 + 이 run 의 스키마, exit 4 — 삭제하지 않음)
  중단(SIGINT/SIGTERM/타임아웃) 경로: 프로세스 그룹 kill → 컨테이너 정리 → 레지스트리 잔존 스키마만 DROP → exit ≠ 0.
1차 run-batch-job 과 공유하는 함수는 common_lib.coverage_tools 에 있다 (복제 금지).
"""
from __future__ import annotations
import argparse, json, os, re, secrets, shutil, signal, subprocess, sys, tempfile, time, zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import NoReturn
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    detect_build_system, load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version,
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

LAUNCH_TAIL_LINES = 200
BOOT_LAUNCHERS = ("org.springframework.boot.loader.launch.JarLauncher", "org.springframework.boot.loader.launch.PropertiesLauncher",
                  "org.springframework.boot.loader.launch.WarLauncher", "org.springframework.boot.loader.JarLauncher",
                  "org.springframework.boot.loader.PropertiesLauncher", "org.springframework.boot.loader.WarLauncher")
OVERRIDE_SOURCES = ("BbtgOverrideConfig.java", "NoopTaskScheduler.java", "InvokeRunner.java", "QuartzTriggerRunner.java")
OVERRIDE_TEMPLATES = Path(__file__).resolve().parent.parent / "generate-scheduled-tests" / "templates" / "override" / "io" / "bbtg" / "override"
STARTUP_JSON = ".bbtg/artifacts/test-env/scheduled-startup.json"
RUNS_DIR = ".bbtg/artifacts/batch-runs"
MIN_RELEASE = 17                                  # Spring Framework 6 / Boot 3 전제 (부록 A.1 지원 범위)
_SCHEMA_NAME_RX = re.compile(r"^[A-Za-z0-9_$]+$")
_CONNECT_ERR_RX = re.compile(r"ERROR 200[23]|Can't connect|Lost connection|is not running|No such service|service \"?db\"? is not running", re.I)


# ---------------------------------------------------------------- allowance (산식 단일 정의는 startup_probe.recommended_allowance)

def allowance_parallelism(n) -> int:
    """--batch-parallelism 미지정이면 2 (spec §4.2 기본, parallelism_props 와 같은 기본값)."""
    return n or 2


# ---------------------------------------------------------------- --build-override (REQ-118)

class OverrideBuildError(Exception):
    """오버라이드 jar 빌드 전제 미충족·컴파일 실패 (exit 3)."""


def find_javac(explicit: str = "") -> str:
    if explicit:
        return explicit
    jh = os.environ.get("JAVA_HOME", "")
    if jh and (Path(jh) / "bin" / "javac").exists():
        return str(Path(jh) / "bin" / "javac")
    return shutil.which("javac") or ""


def javac_major(javac: str) -> int:
    """`javac -version` → 주 버전 (1.8 → 8). 실행 불가면 0."""
    try:
        p = subprocess.run([javac, "-version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    m = re.search(r"javac\s+(\d+)(?:\.(\d+))?", (p.stdout or "") + (p.stderr or ""))
    if not m:
        return 0
    major = int(m.group(1))
    return int(m.group(2) or 0) if major == 1 else major


def _version_number(text: str):
    m = re.match(r"\s*(?:1\.)?(\d+)", text or "")
    return int(m.group(1)) if m else None


def detect_java_release(project_dir: Path, build: str) -> int:
    """SUT 대상 Java 버전(pom `java.version`/`maven.compiler.release|target`, Gradle toolchain/release/sourceCompatibility). 못 찾으면 17."""
    if build == "gradle":
        for name in ("build.gradle", "build.gradle.kts"):
            f = project_dir / name
            if f.is_file():
                v = _version_number(detect_gradle_java_version(f.read_text(encoding="utf-8", errors="replace")))
                if v:
                    return v
        return MIN_RELEASE
    pom = project_dir / "pom.xml"
    text = re.sub(r"<!--.*?-->", "", pom.read_text(encoding="utf-8", errors="replace"), flags=re.S) if pom.is_file() else ""
    for rx in (r"<maven\.compiler\.release>\s*([^<\s]+)", r"<java[.\-]version>\s*([^<\s]+)", r"<maven\.compiler\.target>\s*([^<\s]+)", r"<release>\s*(\d[^<\s]*)"):
        m = re.search(rx, text)
        if m and _version_number(m.group(1)):
            return _version_number(m.group(1))
    return MIN_RELEASE


def build_override(project_dir: Path, build: str, release: int, javac: str = "javac") -> Path:
    """템플릿 override 소스 → docker/bbtg-override/override.jar (REQ-118). jar 를 풀어 BOOT-INF/lib/*.jar + BOOT-INF/classes 를 classpath 로 쓴다.
    Quartz(`quartz-<버전>.jar`)가 BOOT-INF/lib 에 없으면 QuartzTriggerRunner 는 소스 복사·컴파일에서 뺀다."""
    project_dir = Path(project_dir)
    jar = find_app_jar(project_dir)
    if jar is None:
        raise OverrideBuildError("빌드 산출물 jar 없음(target/*.jar 또는 build/libs/*.jar) — 먼저 패키징하세요 (%s)" % " ".join(package_command(build)))
    ok, why = manifest_is_boot_loader(jar)
    if not ok:
        raise OverrideBuildError("%s 는 Boot 로더 레이아웃이 아님(%s) — 주입 경로 불가, 프로퍼티 경로만 생성하세요" % (jar.name, why))
    work = Path(tempfile.mkdtemp(prefix="bbtg-override-"))
    try:
        return _build_override_in(project_dir, jar, work, release, javac)
    except zipfile.BadZipFile as exc:
        raise OverrideBuildError("%s 를 jar(zip)로 읽을 수 없습니다 (%s) — 다시 패키징하세요" % (jar.name, exc))
    except subprocess.TimeoutExpired:
        raise OverrideBuildError("javac 가 600초 안에 끝나지 않았습니다 (%s)" % javac)
    except OSError as exc:
        raise OverrideBuildError("javac 실행 또는 파일 처리 실패 (%s): %s" % (javac, exc))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _build_override_in(project_dir: Path, jar: Path, work: Path, release: int, javac: str) -> Path:
    """build_override 본체 — 예외 변환·임시 디렉터리 정리는 호출자가 맡는다."""
    with zipfile.ZipFile(jar) as z:
        members = [n for n in z.namelist() if n.startswith("BOOT-INF/")]
        z.extractall(work / "app", members)
    libs = sorted((work / "app" / "BOOT-INF" / "lib").glob("*.jar"))
    cp = [str(p) for p in libs] + [str(work / "app" / "BOOT-INF" / "classes")]
    has_quartz = any(re.fullmatch(r"quartz-\d[\w.\-]*\.jar", p.name) for p in libs)   # quartz-<버전>.jar 만 (starter·quartz-jobs 제외)
    src_dir = project_dir / "docker" / "bbtg-override" / "src" / "io" / "bbtg" / "override"
    src_dir.mkdir(parents=True, exist_ok=True)
    wanted = [n for n in OVERRIDE_SOURCES if has_quartz or n != "QuartzTriggerRunner.java"]
    for stale in src_dir.glob("*.java"):                                       # 이전 빌드의 묵은 소스(예: Quartz 제거 후 QuartzTriggerRunner)
        if stale.name not in wanted:
            stale.unlink()
    sources = []
    for name in wanted:
        shutil.copy2(OVERRIDE_TEMPLATES / name, src_dir / name)
        sources.append(str(src_dir / name))
    classes = work / "classes"
    classes.mkdir()
    argfile = work / "javac.args"                                              # classpath 가 길어 @argfile 로 넘긴다
    argfile.write_text("\n".join(['"%s"' % a.replace("\\", "\\\\") for a in ["-cp", os.pathsep.join(cp)]]) + "\n", encoding="utf-8")
    cmd = [javac, "--release", str(release), "-encoding", "UTF-8", "@" + str(argfile), "-d", str(classes)] + sources
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        raise OverrideBuildError("override 컴파일 실패 (javac --release %d):\n%s" % (release, (p.stderr or p.stdout)[-2000:]))
    out = project_dir / "docker" / "bbtg-override" / "override.jar"
    tmp = out.with_name("override.jar.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nCreated-By: bbtg run-scheduled-job --build-override\n")
        for f in sorted(classes.rglob("*.class")):
            z.write(f, f.relative_to(classes).as_posix())
    os.replace(tmp, out)
    return out


# ---------------------------------------------------------------- 스키마 레지스트리·누수·정리 (REQ-131~133)

def schema_prefix(base: str, run_id: str) -> str:
    """이 run 의 스키마 이름 접두사 = TestSchema.schemaName(base, "T"+runId) — base 는 40자로 자른다."""
    return base[:40] + "_T" + run_id


def show_databases_sql(base: str, run_id: str) -> str:
    like = schema_prefix(base, run_id).replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%")
    return "SHOW DATABASES LIKE '%s%%'" % like


def filter_run_schemas(names, base: str, run_id: str) -> list:
    """SHOW DATABASES 결과 중 이 run 의 tid 형식(`<prefix><nonce 4: 0-9A-Z><seq 4: 숫자>`)만 — 다른 run-id·접두 충돌(R1 vs R12)을 배제한다."""
    rx = re.compile(r"^%s[0-9A-Z]{4}\d{4}$" % re.escape(schema_prefix(base, run_id)))
    return sorted({n.strip() for n in names if rx.match(n.strip())})


def read_registry(path) -> set:
    """append-only 레지스트리(`+name`/`-name`)를 상쇄한 잔존 집합 (Java TestSchema.residual 과 같은 규칙, REQ-131c)."""
    live = {}
    p = Path(path)
    if not p.exists():
        return set()
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("+") and len(line) > 1:
            live[line[1:]] = True
        elif line.startswith("-"):
            live.pop(line[1:], None)
    return set(live)


def mysql_command(base_cmd: list, user: str, password: str, dialect: str = "mysql") -> list:
    """`docker compose … exec -T db mysql -u… -p…` (호스트 mysql 클라이언트 의존 0; MariaDB 11 은 `mariadb` 클라이언트)."""
    client = "mariadb" if dialect == "mariadb" else "mysql"
    return list(base_cmd) + ["exec", "-T", "db", client, "-u" + user] + (["-p" + password] if password else [])


def _mysql(mysql_cmd: list, sql: str, cwd: Path, timeout: int = 120):
    return subprocess.run(list(mysql_cmd) + ["-N", "-B", "-e", sql], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)


def leaked_schemas(mysql_cmd: list, base: str, run_id: str, registry_path, cwd: Path, query_db: bool = True) -> list:
    """정상 종료 후 이 run 의 잔존 스키마 = 레지스트리 잔존 ∪ SHOW DATABASES LIKE '<base>\\_T<runId>%'(tid 형식만). 삭제하지 않는다 (REQ-132).
    DB 질의가 실패하면 RuntimeError — '누수 0' 으로 오인하지 않는다."""
    found = set(read_registry(registry_path))
    if query_db:
        p = _mysql(mysql_cmd, show_databases_sql(base, run_id), cwd)
        if p.returncode != 0:
            raise RuntimeError("SHOW DATABASES 실패 rc=%d: %s" % (p.returncode, redact_text((p.stderr or p.stdout).strip()[-400:])))
        found |= set(filter_run_schemas(p.stdout.splitlines(), base, run_id))
    return sorted(found)


def drop_registered_schemas(mysql_cmd: list, registry_path, cwd: Path) -> dict:
    """중단 경로: 레지스트리 잔존 이름만 `DROP DATABASE IF EXISTS`(예약만 된 이름도 오류 없음) → 성공하면 `-name` 을 이어 쓴다 (REQ-133).
    이름이 식별자 규칙을 벗어나면 SQL 에 넣지 않고 rejected 로 돌려준다."""
    out = {"dropped": [], "failed": [], "rejected": []}
    for name in sorted(read_registry(registry_path)):
        if not _SCHEMA_NAME_RX.match(name):
            out["rejected"].append(name)
            continue
        try:
            p = _mysql(mysql_cmd, "DROP DATABASE IF EXISTS `%s`" % name, cwd)
        except (OSError, subprocess.TimeoutExpired) as exc:
            out["failed"].append("%s (%s)" % (name, exc))
            continue
        if p.returncode == 0:
            append_registry(registry_path, "-" + name)
            out["dropped"].append(name)
        else:
            out["failed"].append("%s (%s)" % (name, redact_text((p.stderr or "").strip()[-200:])))
    return out


def schema_precheck(mysql_cmd: list, run_id: str, cwd: Path, wait_seconds: int = 90, registry=None):
    """admin 자격으로 `CREATE DATABASE bbtg_precheck_<run>; DROP …` (REQ-134b). DB 기동 중(접속 불가)이면 재시도, 권한 오류는 즉시 실패.
    registry 가 있으면 CREATE 전 `+bbtg_precheck_<run>`, DROP 확인 후 `-` 를 기록한다 — 그 사이 중단되면 시그널 경로가 DROP 한다.
    Returns: (ok, 메시지)"""
    name = "bbtg_precheck_%s" % run_id
    append_registry(registry, "+" + name)
    ok, msg = _schema_precheck_loop(mysql_cmd, name, cwd, wait_seconds)
    if ok:
        append_registry(registry, "-" + name)
    else:                                                          # 실패 경로: 혹시 만들어졌으면 지우고, 지워졌음이 확인되면 '-'
        try:
            cleaned = subprocess.run(list(mysql_cmd) + ["-e", "DROP DATABASE IF EXISTS %s" % name], cwd=str(cwd), capture_output=True,
                                     text=True, timeout=120).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            cleaned = False
        if cleaned:
            append_registry(registry, "-" + name)
    return ok, msg


def _schema_precheck_loop(mysql_cmd: list, name: str, cwd: Path, wait_seconds: int):
    deadline = time.time() + wait_seconds
    while True:
        p = subprocess.run(list(mysql_cmd) + ["-e", "CREATE DATABASE %s; DROP DATABASE %s" % (name, name)], cwd=str(cwd), capture_output=True, text=True, timeout=120)
        err = (p.stderr or p.stdout or "").strip()
        if p.returncode == 0:
            return True, ""
        if _CONNECT_ERR_RX.search(err) and time.time() < deadline:
            time.sleep(2)
            continue
        if "database exists" in err.lower():                          # 이전 중단이 남긴 precheck 스키마 — 지우고 다시 시도
            subprocess.run(list(mysql_cmd) + ["-e", "DROP DATABASE IF EXISTS %s" % name], cwd=str(cwd), capture_output=True, text=True, timeout=120)
            if time.time() < deadline:
                continue
        return False, redact_text(err[-400:])


# ---------------------------------------------------------------- 입력 해석 (prepare-test-env·compose·DB URL)

def needs_inject_precheck(test_classes: str) -> bool:
    """주입 경로를 쓸 수 있는 생성 클래스(*ScheduledBlackBoxTest·*QuartzBlackBoxTest)가 있거나 전체 실행이면 scheduled-inject 도 검사한다."""
    names = [c.strip().split("#")[0].split(".")[-1] for c in (test_classes or "").split(",") if c.strip()]
    return not names or any(n.endswith(("ScheduledBlackBoxTest", "QuartzBlackBoxTest")) for n in names)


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


def quartz_on_classpath(test_env: dict, project_dir: Path) -> bool:
    if "quartz" in test_env and isinstance(test_env["quartz"], dict):
        return bool(test_env["quartz"].get("present"))
    jar = find_app_jar(project_dir)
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


def build_scheduled_sys_props(db_url, db_admin_user, db_admin_password, launcher_class, startup_allowance, max_await_seconds, batch_map_dir,
                              quartz_on_classpath, schema_base, ddl_files, ddl_strategy, registry, container_url, dialect, extra_sys_props=()) -> list:
    """부록 A.2 의 2차 sys prop 전부 (1차 test.db.*/test.batch.* 는 build_sys_props·build_batch_sys_props 가 만든다)."""
    props = ["-Dtest.db.admin.url=%s" % db_url, "-Dtest.db.admin.user=%s" % db_admin_user, "-Dtest.db.admin.password=%s" % db_admin_password,
             "-Dtest.scheduled.service=scheduled", "-Dtest.scheduled.inject-service=scheduled-inject",
             "-Dtest.scheduled.launcher-class=%s" % (launcher_class or ""), "-Dtest.scheduled.startup-allowance=%d" % int(startup_allowance),
             "-Dtest.scheduled.max-await-seconds=%d" % int(max_await_seconds), "-Dtest.scheduled.batch-map-dir=%s" % batch_map_dir,
             "-Dtest.scheduled.quartz-on-classpath=%s" % ("true" if quartz_on_classpath else "false"),
             "-Dtest.schema.base=%s" % schema_base, "-Dtest.schema.ddl=%s" % ",".join(str(f) for f in ddl_files),
             "-Dtest.schema.ddl-strategy=%s" % (ddl_strategy or "files"), "-Dtest.schema.registry=%s" % registry,
             "-Dtest.schema.container-url=%s" % container_url, "-Dtest.schema.dialect=%s" % dialect, "-Dtest.schema.grant=true"]
    return props + [p if p.startswith("-D") else "-D" + p for p in (extra_sys_props or ())]


def merge_run_exec(inputs: list, dest: Path, cli_jar, include_previous: bool):
    """이 run 의 exec(+ include_previous 이면 기존 dest)를 dest 로 머지. 실패해도 예외를 던지지 않고 (False, 사유) — 임시 디렉터리는 항상 지운다.
    Returns: (ok, 메시지)"""
    prev_dir = None
    try:
        sources = list(inputs)
        if include_previous and dest.exists() and dest.stat().st_size > 0 and inputs:   # --server-dir 공유: 1차 실행기 결과와 함께 머지
            prev_dir = Path(tempfile.mkdtemp(prefix="bbtg-prev-"))
            shutil.copy2(dest, prev_dir / "previous.exec")
            sources.append(prev_dir / "previous.exec")
        merge_exec(sources, dest, cli_jar)
        return True, "exec %d개 머지%s → %s" % (len(inputs), " (+ 기존 server-coverage.exec)" if prev_dir else "", dest)
    except (subprocess.CalledProcessError, OSError) as exc:
        detail = getattr(exc, "stderr", None)
        detail = detail.decode("utf-8", "replace") if isinstance(detail, bytes) else (detail or "")
        return False, "exec 머지 실패 (%s) %s" % (exc, redact_text(detail.strip()[-400:]))
    finally:
        if prev_dir is not None:
            shutil.rmtree(prev_dir, ignore_errors=True)


def _interrupt_once(signum, frame):
    """프로브 중 SIGINT/SIGTERM → 이후 시그널을 무시하고 KeyboardInterrupt 로 finally teardown 을 거치게 한다 (두 번째 Ctrl-C 가 정리를 끊지 않게)."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt()


# ---------------------------------------------------------------- 모드별 실행

def _fail(msg: str, code: int = EXIT_PRECHECK) -> NoReturn:
    print("❌ %s" % redact_text(msg))
    sys.exit(code)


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
        _fail("SUT 대상 Java %d < %d — 오버라이드 소스는 Spring Framework 6/Boot 3(JDK 17+) 전제입니다 (주입 경로 불가)" % (release, MIN_RELEASE))
    if release > major:
        _fail("--release %d 이 호스트 javac %d 보다 높습니다 — 더 새 JDK 를 지정하세요" % (release, major))
    try:
        out = build_override(project_dir, build, release, javac)
    except OverrideBuildError as exc:
        _fail(str(exc))
    with zipfile.ZipFile(out) as z:
        classes = sorted(n for n in z.namelist() if n.endswith(".class") and "$" not in n)
    print("  ✅ override.jar (javac --release %d): %s" % (release, out))
    for n in classes:
        print("     %s" % n)


def run_probe(a, project_dir: Path, run_id: str) -> None:
    compose_path = project_dir / a.docker_compose
    test_env = load_test_env(project_dir, a.test_env)
    iso = ((test_env.get("isolation") or {}).get("db_per_test") or {})
    run_dir = prepare_run_dir(project_dir / RUNS_DIR / run_id, launch_mode=True)   # 프로브는 기존 실행 기록을 지우지 않는다
    target, lock = resolve_lock_name(project_dir, a.probe_shedlock_target) if a.probe_shedlock_target else (None, None)
    parallelism = allowance_parallelism(a.batch_parallelism)
    out = project_dir / STARTUP_JSON

    signal.signal(signal.SIGINT, _interrupt_once)       # SIGINT·SIGTERM 모두 finally teardown 을 거치고, 정리 중 두 번째 시그널은 무시
    signal.signal(signal.SIGTERM, _interrupt_once)
    print("  기동 프로브: run-id=%s, 병렬도 %d, ShedLock 대상=%s" % (run_id, parallelism, target or "-"))
    try:
        result = startup_probe.probe_startup(project_dir, compose_path, parallelism=parallelism, timeout=a.probe_timeout, output_path=out,
                                             run_id=run_id, registry_path=run_dir / "schemas.txt", shedlock_target=target,
                                             shedlock_lock_name=lock, ddl_files=[str(f) for f in iso.get("ddl_files") or []] or None,
                                             ddl_strategy=iso.get("ddl_strategy") or "files")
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
    ap.add_argument("--project-dir", required=True); ap.add_argument("--docker-compose", required=True); ap.add_argument("--project-name", default="")
    ap.add_argument("--test-classes", default=""); ap.add_argument("--test-task", default=""); ap.add_argument("--test-cmd", default="")
    ap.add_argument("--base-package", default=""); ap.add_argument("--db-url", default=""); ap.add_argument("--db-user", default=""); ap.add_argument("--db-password", default="")
    ap.add_argument("--wiremock-url", default=""); ap.add_argument("--batch-parallelism", type=int, default=None); ap.add_argument("--run-id", default="")
    ap.add_argument("--no-coverage", action="store_true"); ap.add_argument("--include-tags", default="")
    ap.add_argument("--launch", action="store_true", help="scheduled-inject 1회 실행: --launch -- <args>"); ap.add_argument("--server-dir", default="")
    ap.add_argument("--test-timeout", type=int, default=1800)
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 mvn package/gradle bootJar 를 생략 (jar 가 이미 최신일 때)")
    # 2차 추가
    ap.add_argument("--db-admin-user", default="root", help="스키마 CREATE/DROP 용 admin 사용자 (기본 root)")
    ap.add_argument("--db-admin-password", default="", help="admin 비밀번호 (기본: compose db 의 MYSQL_ROOT_PASSWORD)")
    ap.add_argument("--build-override", action="store_true", help="pre-step: docker/bbtg-override/override.jar 빌드")
    ap.add_argument("--javac", default="", help="--build-override 용 javac 경로 (기본 $JAVA_HOME/bin/javac → PATH)")
    ap.add_argument("--java-release", type=int, default=None, help="--build-override 의 javac --release (기본: pom/gradle 의 Java 대상 버전, 없으면 17)")
    ap.add_argument("--probe-startup", action="store_true", help="pre-step: 기동 프로브 → .bbtg/artifacts/test-env/scheduled-startup.json")
    ap.add_argument("--probe-shedlock-target", default="", help="프로브 ④ ShedLock lockHeld 실측 대상 FQN#method[=락이름]")
    ap.add_argument("--probe-timeout", type=int, default=180, help="프로브 기동 대기 상한(초)")
    ap.add_argument("--max-await-seconds", type=int, default=600, help="-Dtest.scheduled.max-await-seconds (런타임 가드 관측 창)")
    ap.add_argument("--extra-sys-prop", action="append", default=[], metavar="KEY=VALUE", help="테스트 JVM 에 -DKEY=VALUE 추가 (반복 가능)")
    ap.add_argument("--isolation", choices=["db-per-test", "lock"], default="", help="격리 모드 (기본: prepare-test-env 판정값). lock 이면 스키마 precheck·질의 생략")
    ap.add_argument("--test-env", default="", help="prepare-test-env 산출물 경로 (기본 .bbtg/artifacts/test-env/*.json 자동)")
    ap.add_argument("--dry-run", action="store_true", help="precheck 후 테스트 명령과 sys props 를 (비밀값 마스킹해) 출력하고 종료")
    ap.add_argument("launch_args", nargs="*")
    a = ap.parse_args()
    project_dir = Path(a.project_dir).resolve()
    if a.run_id and not valid_run_id(a.run_id):
        _fail("--run-id 는 영숫자 1~10자여야 합니다 (받은 값: %r) — tid = T<runId><nonce 4><seq 4>, 스키마 <base>_<tid> ≤ 60자" % a.run_id)
    run_id = a.run_id or secrets.token_hex(3)

    if a.build_override or a.probe_startup:                       # pre-step 모드 (둘 다면 빌드 → 프로브)
        if a.build_override:
            run_build_override(a, project_dir)
        if a.probe_startup:
            run_probe(a, project_dir, run_id)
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
        install_signal_cleanup(run_id)
        run_dir = prepare_run_dir(project_dir / RUNS_DIR / run_id, True)
        name = "bbtg-%s-launch" % run_id
        cmd = base + ["run", "--rm", "--name", name, "--label", "bbtg.run=" + run_id, "scheduled-inject"] + a.launch_args
        t0 = datetime.now(timezone.utc).isoformat()
        rc, out, err, timed_out, _leaked = run_test_process(cmd, project_dir, a.test_timeout, run_id)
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
    if startup_path.is_file():                                    # 주입 precheck 요구 여부의 근거라 먼저 읽는다
        try:
            startup = json.loads(startup_path.read_text(encoding="utf-8"))
        except ValueError:
            _fail("%s 를 JSON 으로 읽을 수 없습니다 — --probe-startup 을 다시 실행하세요" % STARTUP_JSON)
    errs = precheck_compose(compose_path, service="scheduled", require_profiles=("scheduled",), require_tz=True)
    # 주입 precheck·override.jar 는 프로브가 주입 가능(injection_ok=true)이라 판정했거나 아직 판정 전(파일 없음)일 때만 요구한다 —
    # 비-Boot(shaded) jar 의 프로퍼티 경로 전용 흐름은 scheduled-inject·override.jar 없이 실행된다
    if needs_inject_precheck(a.test_classes) and (startup is None or startup.get("injection_ok") is True):
        errs += precheck_compose(compose_path, service="scheduled-inject", require_profiles=("scheduled",), require_bbtg_volume=True,
                                 require_tz=True, launcher_classes=BOOT_LAUNCHERS)
        if not errs and not override_jar.is_file():
            errs.append("%s 없음 — 먼저 run-scheduled-job --build-override 로 오버라이드 jar 를 만드세요" % override_jar)
    if errs:
        for e in dict.fromkeys(errs): print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    if startup is None:
        _fail("%s 없음 — 먼저 run-scheduled-job --probe-startup 으로 기동 프로브를 실행하세요 (allowance·injection 판정 근거)" % STARTUP_JSON)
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
    db_user = a.db_user or _literal(sched_env.get("SPRING_DATASOURCE_USERNAME"))
    db_password = a.db_password or _literal(sched_env.get("SPRING_DATASOURCE_PASSWORD"))
    if isolation == "db-per-test" and not db_user:
        _fail("db_per_test 실행에 앱 DB 사용자가 필요합니다 — --db-user 를 주거나 compose scheduled 서비스에 SPRING_DATASOURCE_USERNAME(리터럴)을 두세요 "
              "(스키마별 GRANT 대상)")
    if not startup.get("injection_ok") and needs_inject_precheck(a.test_classes):
        print("⚠️  scheduled-startup.json injection_ok=false — 주입 경로 테스트는 실패합니다 (%s)" % redact_text(str(startup.get("error"))))
    admin_password = a.db_admin_password or _literal(_service_env(cfg, "db").get("MYSQL_ROOT_PASSWORD"))
    mysql_cmd = mysql_command(base, a.db_admin_user, admin_password, dialect or "mysql")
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
    scan = load_test_assets_scan(project_dir)
    invocation = resolve_test_invocation(project_dir, a.test_classes, scan, test_task=a.test_task, test_cmd=a.test_cmd)
    if invocation["errors"]:
        for e in invocation["errors"]: print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)

    run_dir_path = project_dir / RUNS_DIR / run_id
    registry = run_dir_path / "schemas.txt"
    ddl_files = [Path(f) if Path(f).is_absolute() else project_dir / f for f in (iso.get("ddl_files") or [])] or sorted((cdir / "init-db").glob("*.sql"))
    container_url = _literal(_service_env(cfg, "scheduled").get("SPRING_DATASOURCE_URL")) or \
        ("jdbc:%s://db:3306/%s?%s" % (dialect, schema_base, "timezone=UTC" if dialect == "mariadb" else "connectionTimeZone=UTC") if schema_base else "")
    allowance = recommended_allowance(float(startup.get("startup_seconds") or 0), allowance_parallelism(a.batch_parallelism))
    launcher_class = ((test_env.get("scheduled") or {}).get("launcher_class")) or startup.get("launcher_class") or ""
    props = build_sys_props("", a.db_url, db_user, db_password, a.wiremock_url, {}) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, a.docker_compose, project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % run_dir_path, "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + build_scheduled_sys_props(a.db_url, a.db_admin_user, admin_password, launcher_class, allowance, a.max_await_seconds,
                                    project_dir / ".bbtg/artifacts/batch-map", quartz_on_classpath(test_env, project_dir), schema_base or "",
                                    ddl_files, iso.get("ddl_strategy") or "files", registry, container_url, dialect or "mysql", extras) \
        + tag_props(a.include_tags, build)
    cmd = build_test_command(project_dir, invocation, a.test_classes, props)
    if a.dry_run:
        print("  [dry-run] isolation=%s, allowance=%d초 (startup %.1f초 × 병렬도 %d)" % (isolation, allowance, float(startup.get("startup_seconds") or 0),
                                                                                    allowance_parallelism(a.batch_parallelism)))
        print("  테스트 실행: %s" % " ".join(redact_sys_props(cmd)))
        for p in redact_sys_props(props):
            print("    %s" % p)
        sys.exit(EXIT_OK)

    # ---- 실행 ----
    db_per_test = isolation == "db-per-test"
    install_signal_cleanup(run_id, extra_cleanup=_schema_cleanup(mysql_cmd, registry, project_dir) if db_per_test else None)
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
        pk = package_command(build)
        print("  패키징: %s" % " ".join(pk))
        run_step(pk, project_dir, "패키징", env={**os.environ, "MAVEN_OPTS": os.environ.get("MAVEN_OPTS", "")})
    run_step(base + ["build", "scheduled", "scheduled-inject"], project_dir, "scheduled/scheduled-inject 이미지 빌드")
    print("  테스트 실행: %s" % " ".join(redact_sys_props(cmd)))
    rc, out, err, timed_out, leaked_on_timeout = run_test_process(cmd, project_dir, a.test_timeout, run_id)
    print(redact_text(out[-6000:])); print(redact_text(err[-2000:]), file=sys.stderr)
    if timed_out:
        dropped = _schema_cleanup(mysql_cmd, registry, project_dir)() if db_per_test else {"dropped": []}
        _fail("테스트 타임아웃 (%ds) — 프로세스 그룹 종료, bbtg.run=%s 컨테이너 %d개 정리, 레지스트리 스키마 %d개 DROP"
              % (a.test_timeout, run_id, len(leaked_on_timeout), len(dropped["dropped"])), EXIT_TESTS)
    ran, failures, errors, skipped = parse_test_counts(out + err, project_dir, invocation)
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
            summary_cov = generate_report(project_dir, server_dir, cli_jar, a.base_package)
            if summary_cov:
                print_summary(summary_cov, a.base_package)
            else:
                print("❌ 커버리지 리포트 생성 실패 (classes 디렉터리 없음 또는 jacoco report 오류) — 커버리지 게이트를 통과로 보지 않습니다"); exit_code = EXIT_TESTS
    # ---- 누수 검사: 컨테이너(1차) + 이 run 의 스키마 (정상 경로는 보고만, 삭제하지 않음) ----
    leaked = leak_check(run_id)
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
    if leaked or schemas or schema_err:
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
    else:
        print("  ✅ 누수 0 (label=bbtg.run=%s, 스키마 %s*)" % (run_id, schema_prefix(schema_base or "", run_id)))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
