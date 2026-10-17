#!/usr/bin/env python3
"""
prepare-test-env: 프로젝트를 독립 분석하여 테스트 실행 환경 구성에 필요한 정보를 JSON 산출물로 생성한다.

역할:
  - 프로젝트 빌드 시스템, 패키징 방식, Java 버전 탐지
  - DB 종류/접속 정보 탐지
  - 서버 기동 방식 탐지 (Spring Boot / WAR+Tomcat / custom script)
  - WireMock 포트 탐지
  - Context path 탐지
  - DDL 파일 위치 탐지

산출물: .bbtg/artifacts/test-env/{project-name}.json
  → LLM이 이 산출물을 읽고 Dockerfile, docker-compose.yml을 프로젝트에 맞게 생성

사용법:
  python3 skills/prepare-test-env/cli.py --path .
"""
from __future__ import annotations


import argparse
import json
import math
import re
import shutil
import subprocess
import sys
import time
import uuid
import zipfile
from pathlib import Path

# common_lib 공용 헬퍼 (skills/ 를 import path에 추가)
sys.path.append(str(Path(__file__).resolve().parent.parent))
from common_lib.build_meta import (
    detect_gradle_java_version as _detect_gradle_java_version,
    detect_maven_project_version as _detect_maven_project_version,
    detect_gradle_project_version as _detect_gradle_project_version,
)


DB_MATRIX = {
    "mysql": {"image": "mysql:8", "schema": "schema-mysql.sql", "isolation": "READ_COMMITTED"},
    "mariadb": {"image": "mariadb:11", "schema": "schema-mariadb.sql", "isolation": "READ_COMMITTED"},
    "postgresql": {"image": "postgres:16", "schema": "schema-postgresql.sql", "isolation": None},
}


def compute_schema_init(configured, db_type) -> dict:
    """spring.batch.jdbc.initialize-schema 와 DB 종류로 메타 스키마 provisioning 필요 여부를 계산한다 (spec §4.7 표)."""
    effective = configured or "embedded"          # Boot 기본값
    entry = DB_MATRIX.get(db_type or "")
    if entry is None:
        return {"configured": configured, "effective": effective, "db_type": db_type,
                "provision_required": None, "schema_resource": None}
    return {"configured": configured, "effective": effective, "db_type": db_type,
            "provision_required": effective != "always", "schema_resource": entry["schema"]}


def _parse_flat_properties(text: str) -> dict:
    """application.properties → flat key-value dict."""
    flat = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "!")):
            continue
        m = re.match(r"([^=:\s]+)\s*[=:]\s*(.*)$", line)
        if m:
            flat.setdefault(m.group(1).strip(), m.group(2).strip())
    return flat


def _parse_nested_yaml(text: str) -> dict:
    """들여쓰기 기반 단순 YAML 파서 (표준 라이브러리만 사용).

    중첩된 스칼라 항목을 'server.servlet.context-path' 형태의 flat key로 변환한다.
    리스트/멀티라인 등 복잡한 YAML 구문은 무시한다 (탐지 목적으로 충분).
    """
    flat = {}
    stack = []  # (indent, key)
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped == "---":
            stack = []
            continue
        if not stripped or stripped.startswith("#") or stripped.startswith("- "):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        if stripped.endswith(":") and ": " not in stripped:
            key, value = stripped[:-1].strip(), ""
        else:
            idx = stripped.find(": ")
            if idx == -1:
                continue
            key, value = stripped[:idx].strip(), stripped[idx + 2:].strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        else:
            value = re.sub(r"\s+#.*$", "", value).strip()
        while stack and stack[-1][0] >= indent:
            stack.pop()
        full_key = ".".join([k for _, k in stack] + [key])
        if value:
            flat.setdefault(full_key, value)
        else:
            stack.append((indent, key))
    return flat


def _parse_spring_config_file(path: Path) -> dict:
    """application.yml/.yaml/.properties 파일을 flat key-value dict로 파싱."""
    try:
        text = path.read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return {}
    if path.suffix == ".properties":
        return _parse_flat_properties(text)
    return _parse_nested_yaml(text)

# ─────────────────────────────────────────────
# 2차: 스케줄(@Scheduled/Quartz/ShedLock) 환경 — 순수 함수 (REQ-107, 117, 119, 135, 145)
# ─────────────────────────────────────────────

LOADER_PATH = "/bbtg,BOOT-INF/classes,BOOT-INF/lib"
BOOT_LOADER_MAINS = ("JarLauncher", "PropertiesLauncher", "WarLauncher")


def compute_ddl_strategy(deps: dict, props: dict, custom_init: bool = False):
    """앱이 스스로 스키마를 초기화하면 app_migration(테스트는 shedlock/QRTZ DDL 만), 아니면 files.

    커스텀 초기화 코드(DataSourceInitializer)만 있고 마이그레이션 도구가 없으면 None(판정 불가).
    """
    migration_tool = bool(deps.get("flyway-core") or deps.get("liquibase-core"))
    if custom_init and not migration_tool:
        return None
    if migration_tool:
        return "app_migration"
    if (props.get("spring.sql.init.mode") or "").lower() == "always" \
            or (props.get("spring.quartz.jdbc.initialize-schema") or "").lower() == "always":
        return "app_migration"
    return "files"


def scheduled_launcher_class(boot_version: str) -> str:
    """Boot 3.2 부터 로더 패키지가 org.springframework.boot.loader.launch 로 이동했다."""
    try:
        major, minor = (int(x) for x in boot_version.split(".")[:2])
    except (ValueError, AttributeError):
        major, minor = 3, 2
    if (major, minor) >= (3, 2):
        return "org.springframework.boot.loader.launch.PropertiesLauncher"
    return "org.springframework.boot.loader.PropertiesLauncher"


def db_per_test_support(db_type: str, components_primary: bool):
    """테스트별 DB 스키마 격리 지원 여부 → (supported, reason)."""
    if db_type not in ("mysql", "mariadb"):
        return False, "%s db_per_test 미지원 — lock 모드" % (db_type or "unknown")
    if not components_primary:
        return False, "Quartz/ShedLock/업무 코드 중 별도 DataSource 사용 — 스키마 URL 오버라이드가 미치지 않음"
    return True, None


SHEDLOCK_DDL = {
    "mysql": ("CREATE TABLE IF NOT EXISTS shedlock(name VARCHAR(64) NOT NULL, lock_until TIMESTAMP(3) NOT NULL, "
              "locked_at TIMESTAMP(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3), locked_by VARCHAR(255) NOT NULL, "
              "PRIMARY KEY (name));\n"),
}
SHEDLOCK_DDL["mariadb"] = SHEDLOCK_DDL["mysql"]


def shedlock_ddl(db_type: str) -> str:
    return SHEDLOCK_DDL.get(db_type, SHEDLOCK_DDL["mysql"])


def render_compose_scheduled(db_type, launcher_class, db_name, db_user, db_password, publish_ports=True) -> str:
    """spec §4.5: db + wiremock + scheduled(원 entrypoint) + scheduled-inject(PropertiesLauncher) compose 레시피.

    publish_ports=False 는 --probe-startup 이 호스트 포트(13307/9091)와 충돌하지 않도록 쓴다.
    """
    image = DB_MATRIX.get(db_type, DB_MATRIX["mysql"])["image"]
    if db_type == "mariadb":                       # MariaDB 11: healthcheck.sh, collation 이름·TZ 파라미터가 다르다
        db_cmd = '["--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci", "--max-connections=300", "--default-time-zone=+00:00"]'
        health = '{ test: ["CMD", "healthcheck.sh", "--connect", "--innodb_initialized"], interval: 3s, timeout: 3s, retries: 60 }'
        tz_param = "timezone=UTC"
    else:
        db_cmd = '["--character-set-server=utf8mb4", "--collation-server=utf8mb4_0900_ai_ci", "--max-connections=300", "--default-time-zone=+00:00"]'
        health = ('{ test: ["CMD", "mysqladmin", "ping", "-h", "127.0.0.1", "-u%s", "-p%s"], interval: 3s, timeout: 3s, retries: 60 }'
                  % (db_user, db_password))
        tz_param = "connectionTimeZone=UTC"
    env = ("      TZ: UTC\n      SPRING_DATASOURCE_URL: jdbc:%s://db:3306/%s?%s\n      SPRING_DATASOURCE_USERNAME: %s\n"
           "      SPRING_DATASOURCE_PASSWORD: %s\n      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n"
           % (db_type, db_name, tz_param, db_user, db_password))
    db_ports = '    ports: ["13307:3306"]\n' if publish_ports else ""
    wm_ports = '    ports: ["9091:8080"]\n' if publish_ports else ""
    return (
        "services:\n  db:\n    image: %s\n    command: %s\n"
        "    environment: { MYSQL_ROOT_PASSWORD: root_pass, MYSQL_DATABASE: %s, MYSQL_USER: %s, MYSQL_PASSWORD: %s }\n%s"
        "    volumes: [\"./init-db:/docker-entrypoint-initdb.d:ro\"]\n"
        "    healthcheck: %s\n"
        "  wiremock:\n    image: wiremock/wiremock:3.5.4\n%s"
        "  scheduled:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [scheduled]\n    restart: \"no\"\n"
        "    depends_on: { db: { condition: service_healthy } }\n    environment:\n%s"
        "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\"]\n"
        "    entrypoint: [\"java\", \"-jar\", \"/app/app.jar\"]\n"
        "  scheduled-inject:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [scheduled]\n    restart: \"no\"\n"
        "    depends_on: { db: { condition: service_healthy } }\n    environment:\n%s"
        "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\", \"./bbtg-override:/bbtg:ro\"]\n"
        "    entrypoint: [\"java\", \"-cp\", \"/app/app.jar\", \"-Dloader.path=%s\", \"%s\"]\n"
        % (image, db_cmd, db_name, db_user, db_password, db_ports, health, wm_ports, env, env, LOADER_PATH, launcher_class))


def recommended_allowance(startup_seconds: float, parallelism: int = 1) -> int:
    """REQ-117: ceil(startup × 2 × (1 + 병렬도/4)) 를 [10, 120] 으로 자른다."""
    raw = math.ceil(round(float(startup_seconds) * 2 * (1 + parallelism / 4.0), 6))
    return max(10, min(120, raw))


_STARTED_RX = re.compile(r"Started \S+ in ([0-9.]+) seconds")


def parse_started_seconds(log_text: str):
    """Spring Boot 'Started App in N seconds' 로그에서 기동 시간(초)을 읽는다. 없으면 None."""
    m = _STARTED_RX.search(log_text or "")
    return float(m.group(1)) if m else None


def manifest_is_boot_loader(jar_path: Path):
    """jar 가 Boot 로더 레이아웃인지 MANIFEST 로 판정 → (ok, 사유)."""
    try:
        with zipfile.ZipFile(jar_path) as zf:
            names = zf.namelist()
            manifest = zf.read("META-INF/MANIFEST.MF").decode("utf-8", "replace") if "META-INF/MANIFEST.MF" in names else ""
    except (OSError, zipfile.BadZipFile) as exc:
        return False, "jar 를 읽을 수 없음: %s" % exc
    main = re.search(r"^Main-Class:\s*(\S+)", manifest, re.M)
    if not main or main.group(1).split(".")[-1] not in BOOT_LOADER_MAINS or "org.springframework.boot.loader" not in main.group(1):
        return False, "Main-Class 가 Boot 로더가 아님: %s" % (main.group(1) if main else "없음")
    if not re.search(r"^Start-Class:\s*\S+", manifest, re.M):
        return False, "Start-Class 없음"
    if not any(n.startswith("BOOT-INF/classes/") for n in names) or not any(n.startswith("BOOT-INF/lib/") for n in names):
        return False, "BOOT-INF/classes·lib 없음"
    return True, "ok"


def quartz_jar_candidates(version=None) -> list:
    """~/.m2 와 Gradle 캐시에서 quartz jar 를 찾는다. version 이 주어지면 quartz-<version>.jar 만(quartz-jobs 등 제외)."""
    home = Path.home()
    found = list((home / ".m2/repository/org/quartz-scheduler/quartz").glob("*/quartz-*.jar"))
    gradle_root = home / ".gradle/caches"
    if gradle_root.is_dir():
        found += list(gradle_root.glob("**/quartz-*.jar"))
    pattern = re.compile(r"^quartz-(\d[\w.\-]*?)\.jar$")
    out = []
    for jar in found:
        m = pattern.match(jar.name)
        if not m or m.group(1).endswith(("sources", "javadoc")):
            continue
        if version and m.group(1) != version:
            continue
        out.append(jar)
    def _key(p):
        return [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", pattern.match(p.name).group(1))]
    return sorted(set(out), key=_key)


def _quartz_ddl_resource(db_type: str) -> str:
    return "org/quartz/impl/jdbcjobstore/tables_%s.sql" % ("mysql_innodb" if db_type == "mysql" else db_type)


def write_sched_ddl(env: dict, root: Path, out_dir: Path, quartz_version=None) -> dict:
    """02-shedlock.sql 과 (jdbc job store) 03-quartz-<db>.sql 을 out_dir 에 쓴다. quartz jar 가 없으면 경고 + 추출 명령."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    db_type = (env.get("database") or {}).get("type") or "mysql"
    written, warnings = [], []
    if (env.get("shedlock") or {}).get("present"):
        target = out_dir / "02-shedlock.sql"
        target.write_text(shedlock_ddl(db_type), encoding="utf-8")
        written.append(str(target))
    quartz = env.get("quartz") or {}
    if quartz.get("present") and quartz.get("job_store_type") == "jdbc":
        resource = _quartz_ddl_resource(db_type)
        jars = quartz_jar_candidates(quartz_version)
        if quartz_version is None and jars:
            warnings.append("quartz 버전을 빌드 파일에서 해석하지 못해 가장 최신 jar(%s)를 사용 — 다르면 --quartz-version 으로 지정" % jars[-1].name)
        if not jars:
            warnings.append("quartz jar 를 ~/.m2·Gradle 캐시에서 찾지 못함 — 빌드 후 직접 추출: "
                            "unzip -p <quartz-*.jar> %s > %s" % (resource, out_dir / ("03-quartz-%s.sql" % db_type)))
        else:
            with zipfile.ZipFile(jars[-1]) as zf:
                names = zf.namelist()
                if resource not in names and db_type == "mariadb":
                    resource = _quartz_ddl_resource("mysql")
                if resource not in names:
                    warnings.append("quartz jar(%s)에 %s 없음 — 수동 추출 필요" % (jars[-1].name, resource))
                else:
                    sql = zf.read(resource).decode("utf-8", "replace")
                    prefix = quartz.get("table_prefix") or "QRTZ_"
                    if prefix != "QRTZ_":
                        sql = sql.replace("QRTZ_", prefix)
                    target = out_dir / ("03-quartz-%s.sql" % db_type)
                    target.write_text(sql, encoding="utf-8")
                    written.append(str(target))
    return {"written": written, "warnings": warnings}


# ─────────────────────────────────────────────
# --probe-startup: 실제 jar 로 compose 를 1회 기동해 주입 구성·기동 시간·GRANT 를 실측한다
# ─────────────────────────────────────────────

class ProbeError(Exception):
    """프로브 전제 미충족 또는 실측 실패 (exit 3)."""


def _run(cmd, input_text=None, timeout=300):
    return subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout)


def probe_startup(root: Path, env: dict, out_path: Path, parallelism: int = 1, docker_cmd: str = "docker",
                  poll_timeout: int = 180) -> dict:
    """spec §2.3 ①②③ 실측 (④ ShedLock lock-held 는 override.jar 가 필요해 run-scheduled-job 단계로 남긴다 → null).

    생성하는 모든 컨테이너·네트워크·볼륨·이미지는 고유 project 이름으로 표식하고 finally 에서
    `down -v --remove-orphans --rmi local` 로 제거한다. 이 프로브가 만들지 않은 리소스는 건드리지 않는다.
    """
    project = env["project"]
    jar = root / project["artifact_dir"] / (project["artifact_file"] or "")
    if not project["artifact_file"] or not jar.is_file():
        raise ProbeError("빌드 산출물 jar 없음: %s — 먼저 패키징하세요(예: mvn -q -DskipTests package)" % jar)
    launcher = env["scheduled"]["launcher_class"]
    result = {"injection_ok": False, "startup_seconds": None, "recommended_allowance_seconds": None,
              "loader_path": LOADER_PATH, "launcher_class": launcher, "grant_ok": False, "shedlock_lock_held_ok": None}
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    def _write(extra=None):
        data = dict(result)
        data.update(extra or {})
        out_path.write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
        return data

    boot_ok, why = manifest_is_boot_loader(jar)
    if not boot_ok:                                # 비-Boot 레이아웃: 정상 판정(injection_ok=false), exit 0
        return _write({"error": why})

    db = env["database"]
    db_type = db["type"]
    user, password = db.get("username") or "app_user", db.get("password") or "app_pass"
    name_m = re.search(r"jdbc:\w+://[^/]+/(\w+)", db.get("url") or "")
    db_name = name_m.group(1) if name_m else "appdb"
    probe_db = "%s_probe" % db_name
    tz_param = "timezone=UTC" if db_type == "mariadb" else "connectionTimeZone=UTC"
    probe_url = "jdbc:%s://db:3306/%s?%s" % (db_type, probe_db, tz_param)
    java = re.match(r"\d+", str(project.get("java_version") or ""))
    java = java.group(0) if java else "17"

    run_id = uuid.uuid4().hex[:8]
    compose_project = "bbtgprobe%s" % run_id
    work = out_path.parent / (".probe-work-%s" % run_id)
    names = ["%s-inject" % compose_project, "%s-main" % compose_project]
    compose_file = work / "docker" / "docker-compose.yml"
    base_cmd = [docker_cmd, "compose", "-f", str(compose_file), "-p", compose_project, "--profile", "scheduled"]
    mysql_root = ["exec", "-T", "db", "mysql", "-uroot", "-proot_pass"]
    app_args = ["--spring.datasource.url=" + probe_url, "--spring.quartz.auto-startup=false", "--spring.batch.job.enabled=false"]

    def compose(*args, input_text=None, timeout=300):
        return _run(base_cmd + list(args), input_text=input_text, timeout=timeout)

    def wait_started(name):
        deadline = time.time() + poll_timeout
        last = ""
        while time.time() < deadline:
            logs = _run([docker_cmd, "logs", name], timeout=30)
            last = logs.stdout + logs.stderr
            seconds = parse_started_seconds(last)
            if seconds is not None:
                return seconds, last
            state = _run([docker_cmd, "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name], timeout=30).stdout.split()
            if state and state[0] == "exited":
                return (0.0 if state[1] == "0" else None), last
            time.sleep(1)
        return None, last

    try:
        for sub in ("docker/init-db", "docker/bbtg-override", "docker/jacoco-agent", "docker/jacoco-output"):
            (work / sub).mkdir(parents=True, exist_ok=True)
        shutil.copy(jar, work / "app.jar")
        (work / "docker" / "Dockerfile").write_text("FROM eclipse-temurin:%s-jre\nCOPY app.jar /app/app.jar\n" % java, encoding="utf-8")
        compose_file.write_text(render_compose_scheduled(db_type, launcher, db_name, user, password, publish_ports=False), encoding="utf-8")
        init_dir = work / "docker" / "init-db"
        ddl_plan = env["isolation"]["db_per_test"]["ddl_files"]
        if (env["isolation"]["db_per_test"]["ddl_strategy"] == "files"):
            project_ddl = (db.get("ddl_files") or [None])[0]
            if project_ddl:
                shutil.copy(root / project_ddl, init_dir / "00-init-schema.sql")
        written = write_sched_ddl(env, root, init_dir)
        sql_files = sorted(init_dir.glob("*.sql"))
        if len(sql_files) < len([f for f in ddl_plan if f.endswith(".sql")]):
            result_warn = "일부 DDL 이 준비되지 않음: %s" % (written["warnings"] or "project ddl 없음")
        else:
            result_warn = None

        built = compose("build", "scheduled", "scheduled-inject", timeout=900)
        if built.returncode != 0:
            raise ProbeError("이미지 빌드 실패: %s" % built.stderr[-400:])
        up = compose("up", "-d", "--wait", "--wait-timeout", "180", "db", timeout=300)
        if up.returncode != 0:
            raise ProbeError("db 기동 실패: %s" % up.stderr[-400:])
        sql = "CREATE DATABASE IF NOT EXISTS `%s`; GRANT ALL ON `%s`.* TO '%s'@'%%';" % (probe_db, probe_db, user)
        if compose(*mysql_root, "-e", sql).returncode != 0:
            raise ProbeError("프로브 스키마 생성/GRANT 실패")
        for sql_file in sql_files:
            applied = compose(*mysql_root, probe_db, input_text=sql_file.read_text(encoding="utf-8"))
            if applied.returncode != 0:
                raise ProbeError("DDL 적용 실패(%s): %s" % (sql_file.name, applied.stderr[-300:]))

        # ③ GRANT 유효성
        result["grant_ok"] = compose(*mysql_root[:4], "-u" + user, "-p" + password, probe_db, "-e", "SELECT 1").returncode == 0

        # ① 빈 /bbtg 로 scheduled-inject 기동 (loader.path·PropertiesLauncher 구성 실증)
        compose("run", "-d", "--name", names[0], "scheduled-inject", *app_args)
        seconds, log_tail = wait_started(names[0])
        result["injection_ok"] = seconds is not None
        _run([docker_cmd, "stop", "-t", "10", names[0]], timeout=60)
        if not result["injection_ok"]:
            _write({"error": "scheduled-inject 가 기동하지 못함(loader.path/PropertiesLauncher 구성 확인): %s" % log_tail[-300:]})
            raise ProbeError("scheduled-inject 기동 실패(exit 3): %s" % log_tail[-300:])

        # ② 원래 entrypoint 기동 시간과 정상 종료
        compose("run", "-d", "--name", names[1], "scheduled", *app_args)
        seconds, log_tail = wait_started(names[1])
        if seconds is None:
            _write({"error": "scheduled 기동 시간 측정 실패: %s" % log_tail[-300:]})
            raise ProbeError("scheduled 기동 실패(exit 3): %s" % log_tail[-300:])
        result["startup_seconds"] = seconds
        result["recommended_allowance_seconds"] = recommended_allowance(seconds, parallelism)
        stopped = _run([docker_cmd, "stop", "-t", "10", names[1]], timeout=60)
        still = _run([docker_cmd, "inspect", "-f", "{{.State.Running}}", names[1]], timeout=30).stdout.strip()
        extra = {}
        if stopped.returncode != 0 or still == "true":
            extra["warning"] = "docker stop 10초 내 정상 종료 확인 실패"
        elif result_warn:
            extra["warning"] = result_warn
        return _write(extra)
    finally:
        for name in names:
            _run([docker_cmd, "rm", "-f", name], timeout=60)
        if compose_file.exists():
            compose("down", "-v", "--remove-orphans", "--rmi", "local", timeout=300)
        shutil.rmtree(work, ignore_errors=True)


class TestEnvDetector:
    def __init__(self, project_root: Path):
        self.root = project_root
        self.build_system = "unknown"
        self.build_content = ""
        self.pom_content = ""  # root pom only (no parent)
        self.variables = {}
        self.props_flat = {}  # application.yml/.properties → flat keys

    def _read_safe(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return ""

    def load(self):
        """Load build files and properties."""
        pom = self.root / "pom.xml"
        if pom.exists():
            self.build_system = "maven"
            raw = self._read_safe(pom)
            self.build_content = re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)
            # pom without parent block (for project-level detection)
            self.pom_content = re.sub(r"<parent>.*?</parent>", "", self.build_content, flags=re.DOTALL)
        elif (self.root / "build.gradle").exists() or (self.root / "build.gradle.kts").exists():
            self.build_system = "gradle"
            for name in ["build.gradle", "build.gradle.kts"]:
                f = self.root / name
                if f.exists():
                    self.build_content += self._read_safe(f) + "\n"

        # Extract Maven properties
        if self.build_system == "maven":
            props_block = re.search(r"<properties>(.*?)</properties>", self.build_content, re.DOTALL)
            if props_block:
                for m in re.finditer(r"<([^>]+)>([^<]+)</\1>", props_block.group(1)):
                    self.variables[m.group(1)] = m.group(2)

        # Load application.yml/.properties into flat key-value dict (중첩 YAML 지원)
        app_files = []
        for pf in self.root.rglob("application*.*"):
            if pf.suffix not in (".yml", ".yaml", ".properties"):
                continue
            rel = str(pf.relative_to(self.root))
            if any(x in rel for x in ["target", "build", ".git", "node_modules"]):
                continue
            app_files.append(pf)
        # 기본 프로파일(application.yml 등)을 프로파일별 파일보다 우선 병합
        app_files.sort(key=lambda p: (0 if p.stem == "application" else 1, str(p)))
        for pf in app_files:
            for k, v in _parse_spring_config_file(pf).items():
                self.props_flat.setdefault(k, v)

    def _config_get(self, *keys) -> str:
        for k in keys:
            if k in self.props_flat and self.props_flat[k]:
                return self.props_flat[k].strip()
        return None

    def _maven_cmd(self) -> str:
        return "./mvnw" if (self.root / "mvnw").is_file() else "mvn"

    def _gradle_cmd(self) -> str:
        return "./gradlew" if (self.root / "gradlew").is_file() else "gradle"

    def _resolve(self, val: str) -> str:
        if not val:
            return "unknown"
        m = re.search(r"\$\{([^}]+)}", val)
        if m and m.group(1) in self.variables:
            return self.variables[m.group(1)]
        return val

    def _has(self, keyword: str) -> bool:
        return keyword in self.build_content

    def detect_project_name(self) -> str:
        if self.build_system == "maven":
            m = re.search(r"<artifactId>\s*([^<]+?)\s*</artifactId>", self.pom_content)
            if m:
                val = m.group(1).strip()
                if val.startswith("${"):
                    if "project.artifactId" in val:
                        return self.root.name
                    return self._resolve(val)
                return val
        elif self.build_system == "gradle":
            sf = self.root / "settings.gradle"
            if not sf.exists():
                sf = self.root / "settings.gradle.kts"
            if sf.exists():
                content = self._read_safe(sf)
                m = re.search(r"rootProject\.name\s*=\s*['\"]([^'\"]+)['\"]", content)
                if m:
                    return m.group(1)
        return self.root.name

    def detect_java_version(self) -> str:
        if self.build_system == "maven":
            for pat in [r"<java\.version>\s*([^<]+)", r"<maven\.compiler\.target>\s*([^<]+)",
                        r"<maven\.compiler\.release>\s*([^<]+)"]:
                m = re.search(pat, self.build_content)
                if m:
                    return self._resolve(m.group(1).strip())
        elif self.build_system == "gradle":
            return _detect_gradle_java_version(self.build_content)
        return "unknown"

    def detect_packaging(self) -> str:
        if self.build_system == "maven":
            m = re.search(r"<packaging>\s*(war|jar)\s*</packaging>", self.build_content)
            if m:
                return m.group(1)
            # No packaging tag = jar by default
            return "jar"
        if self.build_system == "gradle":
            # war 플러그인: id 'war' / id("war") / apply plugin: 'war'
            if re.search(r'''id\s*\(?\s*['"]war['"]|apply\s+plugin\s*:\s*['"]war['"]''',
                         self.build_content):
                return "war"
        return "jar"

    def detect_final_name(self) -> str:
        if self.build_system == "maven":
            m = re.search(r"<finalName>\s*([^<]+?)\s*</finalName>", self.build_content)
            if m:
                resolved = self._resolve(m.group(1).strip())
                if "${project.artifactId}" in resolved:
                    return self.detect_project_name()
                return resolved
        return self.detect_project_name()

    def detect_version(self) -> str:
        """프로젝트 버전 탐지 (Maven: 자체 <version> → 부모 상속, Gradle: version = '...')."""
        if self.build_system == "maven":
            version = _detect_maven_project_version(self.build_content)
        elif self.build_system == "gradle":
            version = _detect_gradle_project_version(self.build_content)
        else:
            version = ""
        if version:
            resolved = self._resolve(version.strip())
            if resolved != "unknown" and not resolved.startswith("${"):
                return resolved
            return version.strip()
        return ""

    def detect_artifact_file(self) -> str | None:
        """실제 빌드 산출물 파일명 계산. version 미해석(${...} 잔존) 시 None.

        - Maven: <finalName> 명시 → {finalName}.{packaging},
          미지정 → Maven 기본 규칙 ${artifactId}-${version}.{packaging}
        - Gradle: {rootProject.name|디렉토리명}-{version}.jar (version 미지정 시 {name}.jar)
        """
        packaging = self.detect_packaging()
        version = self.detect_version()
        if version and "${" in version:
            # 미해석 ${...} 프로퍼티가 남은 version으로 파일명을 조립하면
            # 존재하지 않는 경로가 된다 — artifact_file은 확정 불가(None)
            return None
        if self.build_system == "maven":
            m = re.search(r"<finalName>\s*([^<]+?)\s*</finalName>", self.build_content)
            if m:
                return f"{self.detect_final_name()}.{packaging}"
            base = self.detect_project_name()
            if version:
                return f"{base}-{version}.{packaging}"
            return f"{base}.{packaging}"
        base = self.detect_project_name()
        if version:
            return f"{base}-{version}.{packaging}"
        return f"{base}.{packaging}"

    def detect_artifact_dir(self) -> str:
        """빌드 산출물이 생성되는 디렉토리 (Maven: target/, Gradle: build/libs/)."""
        return "build/libs" if self.build_system == "gradle" else "target"

    def detect_framework(self) -> dict:
        core = "unknown"
        if re.search(r"boot-starter(?!.*configuration-processor)", self.build_content):
            core = "spring-boot"
        elif any(k in self.build_content for k in ["springframework", "spring-webmvc", "spring-context"]):
            core = "spring-framework"
        return {"core": core}

    def detect_server(self) -> dict:
        """서버 기동 방식 탐지."""
        result = {"start_cmd": None, "type": None}
        # 1. Custom scripts
        for d in [self.root / "scripts", self.root]:
            if not d.is_dir():
                continue
            for pat in ["start*.sh", "*tomcat*.sh", "*server*.sh", "*embedded*.sh"]:
                for f in d.glob(pat):
                    if f.is_file():
                        result["start_cmd"] = f"bash {f.relative_to(self.root)}"
                        result["type"] = "custom-script"
                        return result
        # 2. Spring Boot (mvnw/gradlew 래퍼가 있으면 래퍼, 없으면 mvn/gradle)
        fw = self.detect_framework()["core"]
        if fw == "spring-boot":
            if self.build_system == "maven":
                result["start_cmd"] = f"{self._maven_cmd()} spring-boot:run"
            else:
                result["start_cmd"] = f"{self._gradle_cmd()} bootRun"
            result["type"] = "spring-boot"
            return result
        # 3. WAR without script
        if self.detect_packaging() == "war":
            result["type"] = "war"
        return result

    def detect_context_path(self) -> str:
        """Context path 탐지 (application.yml 중첩 YAML / .properties flat 형식 모두 지원)."""
        ctx = self._config_get("server.servlet.context-path", "server.context-path")
        if ctx:
            return ctx
        # WAR: finalName = context path
        if self.detect_packaging() == "war":
            fn = self.detect_final_name()
            if fn:
                return f"/{fn}"
        return None

    def detect_database(self) -> dict:
        """DB 종류, 접속 정보, DDL 위치 탐지."""
        result = {"type": None, "url": None, "username": None, "password": None,
                  "driver_class_name": None, "ddl_files": []}
        # DB type from dependencies
        for kw, db in [("mariadb", "mariadb"), ("mysql", "mysql"), ("postgresql", "postgresql"), ("oracle", "oracle"), ("h2", "h2")]:
            if self._has(kw):
                result["type"] = db
                break
        # Credentials from pom.xml properties
        for key, field in [("db.url", "url"), ("db.username", "username"), ("db.password", "password")]:
            if key in self.variables:
                result[field] = self.variables[key]
        # Credentials from test properties
        if not result["url"]:
            for tpd in [self.root / "src/main/resources-test", self.root / "src/test/resources"]:
                if not tpd.is_dir():
                    continue
                for pf in tpd.rglob("*.properties"):
                    content = self._read_safe(pf)
                    if not result["url"]:
                        m = re.search(r"(?:url|jdbc[._-]url)\s*[:=]\s*(jdbc:\S+)", content)
                        if m:
                            result["url"] = m.group(1).strip()
                    if not result["username"]:
                        m = re.search(r"(?:username|user)\s*[:=]\s*(\S+)", content)
                        if m:
                            result["username"] = m.group(1).strip()
                    if not result["password"]:
                        m = re.search(r"(?:password|passwd)\s*[:=]\s*(\S+)", content)
                        if m:
                            result["password"] = m.group(1).strip()
        # Credentials from application.yml/.properties (spring.datasource.*, 중첩 YAML 지원)
        for keys, field in [
            (("spring.datasource.url", "spring.datasource.jdbc-url", "db.url"), "url"),
            (("spring.datasource.username", "db.username"), "username"),
            (("spring.datasource.password", "db.password"), "password"),
            (("spring.datasource.driver-class-name", "db.driver"), "driver_class_name"),
        ]:
            if not result[field]:
                val = self._config_get(*keys)
                if val:
                    result[field] = val
        # DB type fallback: JDBC URL에서 추론
        if not result["type"] and result["url"]:
            m = re.match(r"jdbc:(\w+):", result["url"])
            if m and m.group(1).lower() in ("mariadb", "mysql", "postgresql", "oracle", "h2"):
                result["type"] = m.group(1).lower()
        # DDL files
        for loc in [self.root / ".bbtg/references", self.root / "docker/init-db", self.root / "db"]:
            if loc.is_dir():
                for f in sorted(loc.glob("*.sql")):
                    result["ddl_files"].append(str(f.relative_to(self.root)))
        return result

    def detect_wiremock_ports(self) -> list:
        """WireMock 포트 탐지."""
        ports = set()
        wm_url = self.variables.get("wiremock.url", "")
        if wm_url:
            m = re.search(r":(\d{4,5})", wm_url)
            if m:
                ports.add(int(m.group(1)))
        # From test properties
        server_port = 8080
        known = {server_port, 3306, 5432, 1521, 6379, 27017, 8443}
        for tpd in [self.root / "src/main/resources-test", self.root / "src/test/resources"]:
            if not tpd.is_dir():
                continue
            for pf in tpd.rglob("*.properties"):
                for m in re.finditer(r"http://localhost:(\d{4,5})", self._read_safe(pf)):
                    p = int(m.group(1))
                    if p not in known:
                        ports.add(p)
        return sorted(ports)

    # -----------------------------------------------------------------------
    # D7: 메시지 브로커(Kafka/RabbitMQ/ActiveMQ/SQS) 탐지
    #
    # generate-tests 규칙 (8)은 "실제 브로커 + 컨슈머로 페이로드 단언"을 요구하는데,
    # Pre-Step 체크리스트와 이 산출물이 app/DB/WireMock만 다뤄서 브로커 compose 서비스도,
    # 테스트로 넘길 접속 정보도 없었다. 프로젝트가 브로커를 쓰면 여기서 명시한다.
    # -----------------------------------------------------------------------
    _BROKER_SPECS = [
        {
            "type": "kafka",
            "build_markers": ("spring-kafka", "kafka-clients", "org.apache.kafka"),
            "config_keys": ("spring.kafka.bootstrap-servers",
                            "spring.kafka.producer.bootstrap-servers",
                            "spring.kafka.consumer.bootstrap-servers"),
            "compose_service": "kafka",
            "default_port": 9092,
            "test_property": "test.kafka.bootstrap",
            "server_coverage_flag": "--kafka-bootstrap",
        },
        {
            "type": "rabbitmq",
            "build_markers": ("spring-boot-starter-amqp", "spring-rabbit", "amqp-client"),
            "config_keys": ("spring.rabbitmq.host", "spring.rabbitmq.addresses"),
            "compose_service": "rabbitmq",
            "default_port": 5672,
            "test_property": "test.broker.url",
            "server_coverage_flag": "--broker-url",
        },
        {
            "type": "activemq",
            "build_markers": ("spring-boot-starter-activemq", "activemq-client",
                              "spring-boot-starter-artemis"),
            "config_keys": ("spring.activemq.broker-url", "spring.artemis.broker-url"),
            "compose_service": "activemq",
            "default_port": 61616,
            "test_property": "test.broker.url",
            "server_coverage_flag": "--broker-url",
        },
        {
            "type": "sqs",
            "build_markers": ("spring-cloud-aws-messaging", "amazon-sqs", "sqs"),
            "config_keys": ("cloud.aws.sqs.endpoint", "spring.cloud.aws.sqs.endpoint"),
            "compose_service": "localstack",
            "default_port": 4566,
            "test_property": "test.broker.url",
            "server_coverage_flag": "--broker-url",
        },
    ]

    def detect_brokers(self) -> list:
        """메시지 브로커 의존성과 접속 설정을 탐지한다 (D7)."""
        brokers = []
        for spec in self._BROKER_SPECS:
            in_build = any(self._has(m) for m in spec["build_markers"])
            configured = self._config_get(*spec["config_keys"])
            if not in_build and not configured:
                continue
            brokers.append({
                "type": spec["type"],
                "detected_by": "build" if in_build else "config",
                "app_config_key": next((k for k in spec["config_keys"]
                                        if self._config_get(k)), spec["config_keys"][0]),
                "app_config_value": configured,
                "compose_service": spec["compose_service"],
                "default_port": spec["default_port"],
                "app_bootstrap": f"{spec['compose_service']}:{spec['default_port']}",
                "host_bootstrap": f"localhost:{spec['default_port']}",
                "test_property": spec["test_property"],
                "server_coverage_flag":
                    f"{spec['server_coverage_flag']} localhost:{spec['default_port']}",
                "note": (
                    "이벤트 발행은 API의 관측 가능한 부수효과다. docker-compose에 "
                    f"'{spec['compose_service']}' 서비스를 추가하고, 앱에는 "
                    f"'{spec['compose_service']}:{spec['default_port']}'를, 테스트에는 "
                    f"'-D{spec['test_property']}=localhost:{spec['default_port']}'를 "
                    "전달하라(server-coverage cli가 이 시스템 프로퍼티를 넘긴다). "
                    "재실행 시 이전 실행이 남긴 메시지를 집지 않도록 컨슈머는 실행마다 "
                    "고유한 group.id를 쓰고 구독 직후 seekToEnd()로 오프셋을 끝으로 옮긴다."),
            })
        return brokers

    def detect_existing_infra(self) -> dict:
        """기존 Docker/인프라 파일 탐지."""
        result = {"docker_compose": None, "dockerfile": None, "init_db_dir": None}
        for cp in [self.root / "docker/docker-compose.yml", self.root / "docker/docker-compose.yaml",
                    self.root / "docker-compose.yml", self.root / "docker-compose.yaml"]:
            if cp.is_file():
                result["docker_compose"] = str(cp.relative_to(self.root))
                break
        for dp in [self.root / "docker/Dockerfile", self.root / "Dockerfile"]:
            if dp.is_file():
                result["dockerfile"] = str(dp.relative_to(self.root))
                break
        for dd in [self.root / "docker/init-db", self.root / "db"]:
            if dd.is_dir():
                result["init_db_dir"] = str(dd.relative_to(self.root))
                break
        return result

    def detect_batch(self, db: dict) -> dict:
        has_dep = (self._has("spring-boot-starter-batch") or self._has("spring-batch-core")
                   or self._has("spring-cloud-starter-task"))
        src_root = self.root / "src" / "main" / "java"
        entry_points, warnings = [], []
        detect_path = Path(__file__).resolve().parent.parent / "inspect-batch" / "detect.py"
        if src_root.is_dir() and detect_path.exists():
            import importlib.util
            from common_lib.source_parser import JavaParser
            spec = importlib.util.spec_from_file_location("ib_detect", detect_path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules.setdefault("ib_detect", mod)
            spec.loader.exec_module(mod)
            entry_points = mod.scan_entry_points(src_root, JavaParser())
            warnings.extend(mod.LAST_WARNINGS)
        if not has_dep and not entry_points:
            return {"present": False}
        db_type = db.get("type")
        schema_init = compute_schema_init(self._config_get("spring.batch.jdbc.initialize-schema"), db_type)
        matrix = DB_MATRIX.get(db_type or "")
        if matrix is None:
            warnings.append("배치 메타 스키마 자동 처리 비지원 DB: %s — docker/init-db 와 compose 는 사용자가 채운다" % db_type)
        return {"present": True, "supported": matrix is not None, "entry_points": entry_points,
                "schema_init": schema_init, "compose_service": "batch",
                "compose_image": matrix["image"] if matrix else None,
                "output_volume": "./batch-output:/batch-output", "jacoco_output_pattern": "batch-*.exec",
                "isolation_level_for_create": matrix["isolation"] if matrix else None, "warnings": warnings}

    # -----------------------------------------------------------------------
    # 2차: 스케줄(@Scheduled / Quartz / ShedLock) 탐지 (REQ-107, 119, 145)
    #
    # 진입점·LockProvider 탐지는 inspect-batch/detect_sched.py 를 재사용한다(재구현 금지).
    # -----------------------------------------------------------------------
    def _load_inspect_modules(self):
        """inspect-batch 의 detect / detect_sched 를 경로로 로드한다 (없으면 (None, None))."""
        base = Path(__file__).resolve().parent.parent / "inspect-batch"
        if not (base / "detect.py").exists() or not (base / "detect_sched.py").exists():
            return None, None
        import importlib.util
        mods = []
        for modname, fname in (("ib_detect", "detect.py"), ("ib_detect_sched", "detect_sched.py")):
            if modname not in sys.modules:
                spec = importlib.util.spec_from_file_location(modname, base / fname)
                mod = importlib.util.module_from_spec(spec)
                sys.modules[modname] = mod
                spec.loader.exec_module(mod)
            mods.append(sys.modules[modname])
        return mods[0], mods[1]

    def _java_sources(self) -> dict:
        src_root = self.root / "src" / "main" / "java"
        if not src_root.is_dir():
            return {}
        return {str(p.relative_to(self.root)): self._read_safe(p) for p in sorted(src_root.rglob("*.java"))}

    def detect_quartz(self, sources: dict) -> dict:
        present = self._has("spring-boot-starter-quartz") or self._has("org.quartz-scheduler")
        if not present:
            return {"present": False}
        all_src = "\n".join(sources.values())
        separate = "@QuartzDataSource" in all_src or any(
            "SchedulerFactoryBeanCustomizer" in s and "setDataSource" in s for s in sources.values())
        prefix = "spring.quartz.properties.org.quartz.jobStore."
        job_store = (self._config_get("spring.quartz.job-store-type") or "memory").lower()
        db_type = (self.detect_database().get("type") or "mysql")
        return {"present": True, "job_store_type": job_store,
                "table_prefix": self._config_get(prefix + "tablePrefix") or "QRTZ_",
                "clustered": (self._config_get(prefix + "isClustered") or "false").lower() == "true",
                "datasource": "separate" if separate else "primary",
                "ddl_resource": _quartz_ddl_resource(db_type)}

    def detect_shedlock(self, ds_mod, classes) -> dict:
        if not self._has("shedlock-spring"):
            return {"present": False}
        provider = ds_mod._lock_provider(classes) if ds_mod is not None else \
            {"provider": None, "using_db_time": False, "datasource": "primary"}
        return {"present": True, **provider}

    def detect_datasources(self, sources: dict) -> list:
        """`@Bean ... DataSource` 팩토리 메서드 목록 (다중 DataSource 판단용)."""
        found = []
        rx = re.compile(r"((?:@\w+(?:\([^)]*\))?\s*)*)(?:public\s+|protected\s+|private\s+)?(?:\w+\.)*DataSource\s+(\w+)\s*\(")
        for src in sources.values():
            for m in rx.finditer(src):
                if "@Bean" not in m.group(1):
                    continue
                q = re.search(r'@Qualifier\s*\(\s*"([^"]+)"', m.group(1))
                found.append({"bean": m.group(2), "qualifier": q.group(1) if q else None})
        return found

    def detect_scheduling(self, db: dict):
        """스케줄 관련 섹션 묶음. 스케줄 신호가 전혀 없으면 None (1차 산출물을 바꾸지 않는다)."""
        sources = self._java_sources()
        classes, rows, warnings = [], [], []
        src_root = self.root / "src" / "main" / "java"
        _detect_mod, ds_mod = self._load_inspect_modules()
        if ds_mod is not None and src_root.is_dir():
            from common_lib.source_parser import JavaParser
            rows = ds_mod.scan_scheduled(src_root, JavaParser(), root=self.root)
            classes = ds_mod._index(src_root, JavaParser())
        enabled = any("@EnableScheduling" in s for s in sources.values())
        quartz = self.detect_quartz(sources)
        shedlock = self.detect_shedlock(ds_mod, classes)
        if not (enabled or rows or quartz["present"] or shedlock["present"]):
            return None
        datasources = self.detect_datasources(sources)
        db_type = db.get("type")
        deps = {"flyway-core": self._has("flyway-core"), "liquibase-core": self._has("liquibase-core")}
        custom_init = any("DataSourceInitializer" in s for s in sources.values())
        ddl_strategy = compute_ddl_strategy(deps, self.props_flat, custom_init=custom_init)
        primary = quartz.get("datasource") != "separate" and shedlock.get("datasource") != "separate"
        supported, reason = db_per_test_support(db_type, primary)
        if ddl_strategy is None:
            supported = False
            reason = "; ".join(x for x in (reason, "초기화 전략 판정 불가 — DataSourceInitializer 커스텀 초기화 코드") if x)
        jdbc_quartz = quartz.get("present") and quartz.get("job_store_type") == "jdbc"
        quartz_app_created = (self._config_get("spring.quartz.jdbc.initialize-schema") or "").lower() == "always"
        ddl_files = []
        if ddl_strategy == "files":
            ddl_files.append("docker/init-db/00-init-schema.sql")
        if shedlock["present"]:
            ddl_files.append("docker/init-db/02-shedlock.sql")
        if jdbc_quartz and not quartz_app_created:
            ddl_files.append("docker/init-db/03-quartz-%s.sql" % (db_type or "mysql"))
        boot_version = ds_mod._boot_version(self.build_content) if ds_mod is not None else "unknown"
        scheduled = {"service": "scheduled", "inject_service": "scheduled-inject",
                     "launcher_class": scheduled_launcher_class(boot_version), "boot_version": boot_version,
                     "loader_path": LOADER_PATH, "compose_services": ["scheduled", "scheduled-inject"],
                     "warnings": list(warnings)}
        recipes = {}
        if db_type in ("mysql", "mariadb"):
            url = db.get("url") or ""
            name = re.search(r"jdbc:\w+://[^/]+/(\w+)", url)
            recipes["compose_scheduled"] = render_compose_scheduled(
                db_type, scheduled["launcher_class"], name.group(1) if name else "appdb",
                db.get("username") or "app_user", db.get("password") or "app_pass")
        else:
            scheduled["warnings"].append("compose 레시피는 MySQL/MariaDB 만 생성 — %s 는 사용자가 채운다(lock 모드)" % (db_type or "unknown"))
        return {
            "scheduling": {"enabled": enabled, "entry_points": len(rows)},
            "quartz": quartz, "shedlock": shedlock, "datasources": datasources,
            "isolation": {"db_per_test": {
                "supported": supported, "reason": reason,
                "create_sql": "CREATE DATABASE `{name}`",
                "grant_sql": "GRANT ALL ON `{name}`.* TO '{user}'@'%'",
                "ddl_strategy": ddl_strategy, "ddl_files": ddl_files}},
            "scheduled": scheduled, "recipes": recipes,
        }

    def analyze(self) -> dict:
        self.load()
        name = self.detect_project_name()
        ctx = self.detect_context_path()
        server = self.detect_server()
        port = self._config_get("server.port") or "8080"
        if not re.fullmatch(r"\d+", port):
            port = "8080"
        server["port"] = int(port)
        server["url"] = f"http://localhost:{port}{ctx or ''}"
        db = self.detect_database()
        brokers = self.detect_brokers()
        batch = self.detect_batch(db)
        sched = self.detect_scheduling(db)

        # Base package from source tree
        base_package = self._detect_base_package()

        result = {
            "project": {
                "name": name,
                "build_system": self.build_system,
                "java_version": self.detect_java_version(),
                "packaging": self.detect_packaging(),
                "final_name": self.detect_final_name(),
                # 실제 빌드 산출물: Maven 기본 finalName은 ${artifactId}-${version}이므로
                # final_name(호환 유지)과 달리 version을 포함한 실제 파일명을 제공한다
                "version": self.detect_version() or "unknown",
                "artifact_file": self.detect_artifact_file(),
                "artifact_dir": self.detect_artifact_dir(),
            },
            "framework": self.detect_framework(),
            "server": server,
            "context_path": ctx,
            "database": db,
            "brokers": brokers,
            "batch": batch,
            "wiremock_ports": self.detect_wiremock_ports(),
            "existing_infra": self.detect_existing_infra(),
            "jacoco": {
                "base_package": base_package,
                "includes": f"{base_package}.*" if base_package else None,
                "exec_path": "jacoco-output/jacoco.exec",
                "agent_mount": "/jacoco/jacocoagent.jar",
                "output_mount": "/jacoco-output",
                "env_var": "JAVA_TOOL_OPTIONS",
                "note": "docker-compose에서 app 서비스에 JAVA_TOOL_OPTIONS로 agent 주입, volume으로 exec 파일 추출"
            },
            "otel": {
                "purpose": "병렬 테스트 시 WireMock stub을 W3C baggage(tid)로 격리하기 위한 OTEL Java Agent",
                "agent_version": "2.12.0",
                "agent_source": "https://github.com/open-telemetry/opentelemetry-java-instrumentation/releases/download/v2.12.0/opentelemetry-javaagent.jar",
                "agent_target_path": "target/otel-agent/opentelemetry-javaagent.jar",
                "container_path": "/app/opentelemetry-javaagent.jar",
                "javaagent_option": "-javaagent:/app/opentelemetry-javaagent.jar",
                "env": {
                    "OTEL_TRACES_EXPORTER": "none",
                    "OTEL_METRICS_EXPORTER": "none",
                    "OTEL_LOGS_EXPORTER": "none",
                    "OTEL_PROPAGATORS": "tracecontext,baggage",
                },
                "note": "Dockerfile에서 COPY로 이미지에 포함하고, docker-compose app 서비스 JAVA_TOOL_OPTIONS에 -javaagent로 주입한다. exporter는 none(테스트 전용), baggage propagator로 tid를 외부 연동 호출에 전파한다(generate-tests.md Step 3-C 참조)."
            },
            "docker_compose": {
                "files_to_generate": [
                    "docker/Dockerfile",
                    "docker/docker-compose.yml",
                    "docker/docker-compose.coverage.yml",
                    "docker/init-db/"
                ],
                "services": (["app", db["type"] or "mariadb", "wiremock"]
                             + [b["compose_service"] for b in brokers]
                             + (["batch"] if batch["present"] else [])),
                "note": "모든 서비스를 docker-compose로 관리. app은 Dockerfile로 빌드한다. app 서비스에는 OTEL Java Agent(-javaagent) + OTEL_* env를 포함하고, coverage override(docker-compose.coverage.yml)에서는 OTEL + JaCoCo 이중 agent를 주입한다."
                        + (" 메시지 브로커가 탐지되었으므로 brokers[] 항목의 compose_service를 "
                           "함께 기동하고, 접속 정보를 앱(컨테이너명:포트)과 테스트"
                           "(localhost:포트, -D 시스템 프로퍼티) 양쪽에 전달한다."
                           if brokers else "")
                        + (" batch 서비스는 profiles: [batch] 로 두어 up 에서 기동하지 않는다."
                           if batch["present"] else "")
            },
            "analysis_meta": {
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
        }
        if sched is not None:
            # 스케줄 신호가 있을 때만 새 키를 넣는다 — 1차(배치) 산출물은 바이트 단위로 불변
            recipes = sched.pop("recipes")
            keys = list(result)
            cut = keys.index("wiremock_ports")
            result = {**{k: result[k] for k in keys[:cut]}, **sched, **{k: result[k] for k in keys[cut:]}}
            services = result["docker_compose"]["services"]
            services.extend(sched["scheduled"]["compose_services"])
            result["docker_compose"]["note"] += (
                " 스케줄 진입점이 있으므로 recipes.compose_scheduled 의 scheduled/scheduled-inject 서비스"
                "(profiles: [scheduled], 장기 실행·restart no)와 db --default-time-zone=+00:00 을 반영한다.")
            if recipes:
                result["recipes"] = recipes
        return result

    def _detect_base_package(self) -> str:
        """src/main/java 하위의 최상위 패키지 경로 탐지."""
        java_root = self.root / "src" / "main" / "java"
        if not java_root.is_dir():
            return None
        # Find first .java file and extract package
        for jf in java_root.rglob("*.java"):
            content = self._read_safe(jf)
            m = re.search(r"^package\s+([\w.]+);", content, re.MULTILINE)
            if m:
                parts = m.group(1).split(".")
                # Return top 3~4 segments as base package
                if len(parts) >= 3:
                    return ".".join(parts[:min(4, len(parts))])
                return m.group(1)
        return None


def save_artifact(result: dict, project_root: Path):
    artifact_dir = project_root / ".bbtg/artifacts" / "test-env"
    artifact_dir.mkdir(parents=True, exist_ok=True)
    name = result["project"]["name"]
    path = artifact_dir / f"{name}.json"
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n[Artifact saved] {path}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Detect test environment requirements")
    parser.add_argument("--path", required=True, help="Project root path")
    parser.add_argument("--write-ddl", metavar="DIR", help="02-shedlock.sql 과 (jdbc job store) 03-quartz-<db>.sql 을 DIR 에 쓴다")
    parser.add_argument("--quartz-version", help="quartz jar 버전 고정(미지정 시 빌드 파일에서 해석, 실패하면 최신 jar)")
    parser.add_argument("--probe-startup", action="store_true", help="Docker 로 scheduled/scheduled-inject 를 1회 기동해 실측")
    parser.add_argument("--probe-output", help="--probe-startup 결과 JSON 경로 (기본 .bbtg/artifacts/test-env/scheduled-startup.json)")
    parser.add_argument("--batch-parallelism", type=int, default=1, help="allowance 산식의 병렬도 (기본 1)")
    args = parser.parse_args()

    root = Path(args.path).resolve()
    if not root.is_dir():
        print(json.dumps({"error": f"Invalid path: {args.path}"}))
        sys.exit(1)

    detector = TestEnvDetector(root)
    result = detector.analyze()
    if args.probe_startup:
        if "scheduled" not in result:
            print(json.dumps({"error": "스케줄 진입점/Quartz/ShedLock 을 찾지 못함 — --probe-startup 대상 아님"}))
            sys.exit(3)
        out = Path(args.probe_output) if args.probe_output else root / ".bbtg/artifacts/test-env/scheduled-startup.json"
        try:
            print(json.dumps(probe_startup(root, result, out, parallelism=args.batch_parallelism), ensure_ascii=False))
        except ProbeError as exc:
            print(json.dumps({"error": str(exc)}, ensure_ascii=False))
            sys.exit(3)
        sys.exit(0)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    save_artifact(result, root)
    if args.write_ddl:
        if "scheduled" not in result:
            print("[write-ddl] 스케줄/ShedLock/Quartz 없음 — 쓸 DDL 없음", file=sys.stderr)
        else:
            ddl = write_sched_ddl(result, root, Path(args.write_ddl), args.quartz_version)
            for path in ddl["written"]:
                print("[ddl written] %s" % path)
            for warning in ddl["warnings"]:
                print("[ddl warning] %s" % warning, file=sys.stderr)
