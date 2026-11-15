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
import re
import sys
import time
import zipfile
from pathlib import Path

# common_lib 공용 헬퍼 (skills/ 를 import path에 추가)
sys.path.append(str(Path(__file__).resolve().parent.parent))
from common_lib.build_meta import (
    detect_gradle_java_version as _detect_gradle_java_version,
    detect_maven_project_version as _detect_maven_project_version,
    detect_gradle_project_version as _detect_gradle_project_version,
)
from common_lib import agent_plan, config_sources, forms, quartz_props  # noqa: E402
from common_lib.runtime_adapters import registry as runtime_registry  # noqa: E402
from common_lib.runtime_adapters import versions as _versions  # noqa: E402
from common_lib.runtime_adapters.base import RUNTIME_JSON, ClasspathError, build_text, scan_project  # noqa: E402
from common_lib.coverage_tools import jar_content_digest  # noqa: E402
from common_lib.startup_probe import find_app_jar  # noqa: E402
from common_lib import build_cli, java_level as _java_level, source_layout as _sl, toolchain as _toolchain  # noqa: E402
from common_lib.build_adapters import registry as build_registry  # noqa: E402
from common_lib.build_adapters.base import BuildFailed, BuildOptions, BuildUnsupported, module_prefix  # noqa: E402
import importlib.util as _ilu  # noqa: E402
_rp_spec = _ilu.spec_from_file_location("pte_render_plain", Path(__file__).resolve().parent / "render_plain.py")
render_plain = _ilu.module_from_spec(_rp_spec)
_rp_spec.loader.exec_module(render_plain)


# 4d (R-18): prepare-test-env 출력에 더하는 키의 정본 — tests/forms_golden.py 가 이 두 튜플을 import 해 허용 목록으로 쓴다(그 밖의 변화는 실패).
RUNTIME_FIELDS_4D = ("build_evidence", "modules", "module", "java_release", "java_release_source", "runtime_image", "app_artifact")
PROJECT_FIELDS_4D = ("java_release", "runtime_image")


class ModuleSelectionError(Exception):
    """--module 판정 실패(R-11) — 실행 오류. main 이 `ERROR: <msg>` + exit 2 로 낸다."""


def candidate_modules(layout) -> list:
    """R-11: 배치 진입점 후보 모듈 — 소스 루트에 main 이 있거나 F2 XML Job 이 있는 모듈(집계 pom 모듈 제외, 선언 순서)."""
    tags = "|".join(re.escape(t) for t in forms.signal("F2", "xml_job_tags"))
    xml_job = re.compile(r"<(?:%s)(?![\w:-])[^>]*\bid\s*=" % tags)
    out = []
    for module in layout.targets():
        project = scan_project(layout.root, layout, module)
        if project.mains or any(xml_job.search(text) for text in project.xml.values()):
            out.append(module.path)
    return out


def compose_entrypoint_for(runtime_adapter, cp, section: dict, build_cp=None) -> list:
    """P-10: 빌드 어댑터 classpath 에 순서 보존 항목(Ant·Eclipse entries)이 있으면 render_plain.render_entrypoint 의 명시 -cp,
    없으면 런타임 어댑터의 compose_entrypoint(cp) (Maven·Gradle — 바이트 불변)."""
    entries = tuple(getattr(build_cp, "entries", ()) or ())
    if entries:
        return render_plain.render_entrypoint(section, entries)
    return runtime_adapter.compose_entrypoint(cp)


def container_url(url: str) -> str:
    """원래 JDBC URL 의 host:port 를 compose db 서비스로 바꾼다 (DB 이름·쿼리는 유지)."""
    m = re.match(r"(jdbc:(\w+)://)[^/]+(/.*)$", url or "")
    if not m:
        return url or ""
    return "%s%s%s" % (m.group(1), "db:5432" if m.group(2) == "postgresql" else "db:3306", m.group(3))


_PLACEHOLDER = r"\$\{[^}/]+\}"                     # ${db.host} · ${db.host:localhost} — container_url 이 host:port 통째로 바꾼다
_STANDARD_JDBC = re.compile(r"jdbc:\w+://(?:[A-Za-z0-9._-]+|%s)(?::(?:\d+|%s))?/" % (_PLACEHOLDER, _PLACEHOLDER))
DEFAULT_DB_USER, DEFAULT_DB_PASSWORD = "app_user", "app_pass"     # compose 머리·runtime.json container_db 가 같은 기본값을 쓴다 (4a 후속 8)


def is_standard_jdbc_url(url: str) -> bool:
    """`jdbc:<db>://host[:port]/` 꼴인가 (4a 후속 7). host·port 자리의 `${…}` placeholder 하나는 허용한다(container_url 이 바꾼다).
    다중 호스트·하위 프로토콜(loadbalance·replication)·IPv6·DB 이름 없음은 아니다 —
    container_url 이 host:port 를 compose db 로 바꿀 수 없어 원래 DB 로 나갈 수 있다."""
    return bool(_STANDARD_JDBC.match(url or ""))


def _redact_jdbc(url: str) -> str:
    """사유 문구용 — 쿼리(password=…)와 userinfo 를 뺀다."""
    return re.sub(r"//[^/@]*@", "//***@", (url or "").split("?")[0].split(";")[0])


DB_MATRIX = {
    "mysql": {"image": "mysql:8", "schema": "schema-mysql.sql", "isolation": "READ_COMMITTED"},
    "mariadb": {"image": "mariadb:11", "schema": "schema-mariadb.sql", "isolation": "READ_COMMITTED"},
    "postgresql": {"image": "postgres:16", "schema": "schema-postgresql.sql", "isolation": None},
}


SCHEMA_INIT_KEY = "spring.batch.jdbc.initialize-schema"          # Boot 3 (spring.batch.initialize-schema 의 후속)
SCHEMA_INIT_KEY_BOOT2 = "spring.batch.initialize-schema"         # Boot 2 (R-F11)


BATCH_SCHEMA_PREFIX = "org/springframework/batch/core/"


def schema_resource_for(db_type, jar_entries, warnings=None) -> str:
    """DB_MATRIX 의 메타 스키마 리소스 이름. spring-batch-core jar 안(org/springframework/batch/core/<name>)에 없고 db_type 이 mariadb 이면
    Batch 4.3 처럼 schema-mariadb.sql 이 없는 jar 이므로 schema-mysql.sql 로 대체하고 경고를 warnings 에 더한다(spec §7.3)."""
    name = DB_MATRIX[db_type]["schema"]
    if db_type == "mariadb" and (BATCH_SCHEMA_PREFIX + name) not in set(jar_entries or ()):
        fallback = DB_MATRIX["mysql"]["schema"]
        if warnings is not None:
            warnings.append("schema_resource_fallback: %s → %s (Batch 4.3)" % (name, fallback))
        return fallback
    return name


def batch_major_of(build_content: str, boot_major=None, spring_major=None):
    """Spring Batch 메이저를 버전 증거로만 정한다(머신의 ~/.m2 내용에 의존하지 않는다 — 출력이 머신마다 달라지면 안 된다).
    우선순위: 빌드 파일의 명시 spring-batch-core 버전 → Boot 메이저(2 → 4, ≥3 → 5) → 비 Boot Spring 메이저(5 → 4, ≥6 → 5). 증거가 없으면 None."""
    m = (re.search(r"spring-batch-core</artifactId>\s*<version>\s*(\d+)", build_content or "")
         or re.search(r"spring-batch-core:(\d+)", build_content or ""))
    if m:
        return int(m.group(1))
    if boot_major is not None:
        return 4 if boot_major <= 2 else 5
    if spring_major is not None:
        return 4 if spring_major <= 5 else 5
    return None


def compute_schema_init(configured, db_type, boot_major=None, jar_entries=None, warnings=None, batch_major=None) -> dict:
    """spring.batch.jdbc.initialize-schema 와 DB 종류로 메타 스키마 provisioning 필요 여부를 계산한다 (spec §4.7 표).

    configured 는 값(문자열·None) 또는 {키: 값} 매핑이다. 매핑이고 jdbc 키가 없으며 boot_major == 2 이면 Boot 2 키
    `spring.batch.initialize-schema` 를 읽는다(REQ-586c)."""
    if isinstance(configured, dict):
        configured = configured.get(SCHEMA_INIT_KEY) or (configured.get(SCHEMA_INIT_KEY_BOOT2) if boot_major == 2 else None)
    effective = configured or "embedded"          # Boot 기본값
    entry = DB_MATRIX.get(db_type or "")
    if batch_major is not None and batch_major <= 4 and jar_entries is None:
        jar_entries = [BATCH_SCHEMA_PREFIX + DB_MATRIX[k]["schema"] for k in ("mysql", "postgresql")]      # Batch 4.x jar 는 schema-mariadb.sql 이 없다
    if entry is None:
        return {"configured": configured, "effective": effective, "db_type": db_type,
                "provision_required": None, "schema_resource": None}
    return {"configured": configured, "effective": effective, "db_type": db_type,
            "provision_required": effective != "always",
            "schema_resource": entry["schema"] if jar_entries is None else schema_resource_for(db_type, jar_entries, warnings)}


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


def compute_ddl_strategy(deps: dict, props: dict, custom_init: bool = False):
    """앱이 스스로 **업무** 스키마를 초기화하면(Flyway·Liquibase·spring.sql.init.mode=always) app_migration(테스트는 인프라 DDL —
    shedlock/QRTZ/Spring Batch 메타 — 만), 아니면 files.

    spring.quartz.jdbc.initialize-schema=always 는 QRTZ_* 만 만들므로 업무 스키마 전략과 무관하다 — ddl_files 에서 03-quartz-*.sql 만 뺀다.
    커스텀 초기화 코드(DataSourceInitializer)만 있고 마이그레이션 도구가 없으면 None(판정 불가).
    """
    migration_tool = bool(deps.get("flyway-core") or deps.get("liquibase-core"))
    if custom_init and not migration_tool:
        return None
    if migration_tool:
        return "app_migration"
    if (props.get("spring.sql.init.mode") or "").lower() == "always":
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


def _yaml_str(value) -> str:
    """YAML 안전한 큰따옴표 스칼라. compose 보간을 막으려고 `$` 를 `$$` 로 이스케이프한다."""
    text = json.dumps(str(value), ensure_ascii=False).replace("$", "$$")
    # YAML 큰따옴표 스칼라가 원문으로 담지 못하는 제어/줄바꿈류 코드포인트는 \uXXXX 로 이스케이프한다
    return re.sub("[\x7f-\x9f\u2028\u2029\ufeff]", lambda m: "\\u%04x" % ord(m.group()), text)


DEFAULT_KAFKA_HOST_PORT = 19092
DEFAULT_RABBIT_HOST_PORT = 5673
DEFAULT_RABBIT_MGMT_HOST_PORT = 15673


def _spring_env_name(config_key: str) -> str:
    """spring.kafka.consumer.bootstrap-servers -> SPRING_KAFKA_CONSUMER_BOOTSTRAP_SERVERS"""
    return re.sub(r"[.\-]", "_", config_key).upper()


def render_kafka_block(host_port=DEFAULT_KAFKA_HOST_PORT, publish_ports=True) -> str:
    """spec §4.5 kafka 서비스 블록 (KRaft 단일 노드)."""
    ports = '    ports: ["%d:%d"]\n' % (host_port, host_port) if publish_ports else ""
    return (
        "  kafka:\n    image: apache/kafka:3.8.0\n    environment:\n"
        "      KAFKA_NODE_ID: 1\n"
        "      KAFKA_PROCESS_ROLES: broker,controller\n"
        "      KAFKA_LISTENERS: INTERNAL://:9092,EXTERNAL://:%d,CONTROLLER://:9093\n"
        "      KAFKA_ADVERTISED_LISTENERS: INTERNAL://kafka:9092,EXTERNAL://localhost:%d\n"
        "      KAFKA_LISTENER_SECURITY_PROTOCOL_MAP: INTERNAL:PLAINTEXT,EXTERNAL:PLAINTEXT,CONTROLLER:PLAINTEXT\n"
        "      KAFKA_INTER_BROKER_LISTENER_NAME: INTERNAL\n"
        "      KAFKA_CONTROLLER_LISTENER_NAMES: CONTROLLER\n"
        "      KAFKA_CONTROLLER_QUORUM_VOTERS: 1@kafka:9093\n"
        "      KAFKA_OFFSETS_TOPIC_REPLICATION_FACTOR: 1\n"
        "      KAFKA_TRANSACTION_STATE_LOG_REPLICATION_FACTOR: 1\n"
        "      KAFKA_TRANSACTION_STATE_LOG_MIN_ISR: 1\n"
        "      KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS: 0\n"
        "      KAFKA_AUTO_CREATE_TOPICS_ENABLE: \"true\"\n%s"
        "    healthcheck: { test: [\"CMD-SHELL\", \"/opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list\"], interval: 5s, retries: 24 }\n"
        % (host_port, host_port, ports))


def render_rabbit_block(host_port=DEFAULT_RABBIT_HOST_PORT, mgmt_host_port=DEFAULT_RABBIT_MGMT_HOST_PORT, publish_ports=True) -> str:
    """spec §4.5 rabbitmq 서비스 블록 (통계 수집 주기 500ms)."""
    ports = '    ports: ["%d:5672", "%d:15672"]\n' % (host_port, mgmt_host_port) if publish_ports else ""
    return (
        "  rabbitmq:\n    image: rabbitmq:3.13-management\n    environment:\n"
        "      RABBITMQ_SERVER_ADDITIONAL_ERL_ARGS: \"-rabbit collect_statistics_interval 500\"\n%s"
        "    healthcheck: { test: [\"CMD\", \"rabbitmq-diagnostics\", \"-q\", \"ping\"], interval: 5s, retries: 24 }\n" % ports)


def _broker_env_lines(broker) -> str:
    """앱 컨테이너용 브로커 접속 env. broker = {"kafka": [config_keys]|None, "rabbitmq": [config_keys]|None}."""
    if not broker:
        return ""
    lines = []
    kafka_keys = broker.get("kafka")
    if kafka_keys is not None:
        names = ["SPRING_KAFKA_BOOTSTRAP_SERVERS"]
        for key in kafka_keys:                      # consumer/producer 로 나뉜 키도 모두 덮는다
            name = _spring_env_name(key)
            if name not in names:
                names.append(name)
        lines += ["      %s: %s\n" % (name, _yaml_str("kafka:9092")) for name in names]
    rabbit_keys = broker.get("rabbitmq")
    if rabbit_keys is not None:
        if "spring.rabbitmq.addresses" in rabbit_keys:
            lines.append("      SPRING_RABBITMQ_ADDRESSES: %s\n" % _yaml_str("rabbitmq:5672"))
        else:
            lines.append("      SPRING_RABBITMQ_HOST: %s\n      SPRING_RABBITMQ_PORT: %s\n" % (_yaml_str("rabbitmq"), _yaml_str("5672")))
    return "".join(lines)


def _depends_on(broker) -> str:
    items = ["db: { condition: service_healthy }"]
    if broker and broker.get("kafka") is not None:
        items.append("kafka: { condition: service_healthy }")
    if broker and broker.get("rabbitmq") is not None:
        items.append("rabbitmq: { condition: service_healthy }")
    return "{ " + ", ".join(items) + " }"


def render_broker_blocks(broker, host_ports=None, publish_ports=True) -> str:
    host_ports = host_ports or {}
    text = ""
    if broker and broker.get("kafka") is not None:
        text += render_kafka_block(host_ports.get("kafka", DEFAULT_KAFKA_HOST_PORT), publish_ports)
    if broker and broker.get("rabbitmq") is not None:
        text += render_rabbit_block(host_ports.get("rabbit", DEFAULT_RABBIT_HOST_PORT),
                                    host_ports.get("rabbit_mgmt", DEFAULT_RABBIT_MGMT_HOST_PORT), publish_ports)
    return text


def _app_env(db_type, db_name, db_user, db_password) -> str:
    if db_type == "postgresql":
        url = "jdbc:postgresql://db:5432/%s" % db_name
    else:
        url = "jdbc:%s://db:3306/%s?%s" % (db_type, db_name, "timezone=UTC" if db_type == "mariadb" else "connectionTimeZone=UTC")
    return ("      TZ: UTC\n      SPRING_DATASOURCE_URL: %s\n      SPRING_DATASOURCE_USERNAME: %s\n"
            "      SPRING_DATASOURCE_PASSWORD: %s\n"
            % (_yaml_str(url), _yaml_str(db_user), _yaml_str(db_password)))


def render_listener_blocks(db_type, launcher_class, db_name, db_user, db_password, broker) -> dict:
    """spec §4.5: listener(원 entrypoint) + listener-isolated(PropertiesLauncher). 이름 -> YAML 블록."""
    env = _app_env(db_type, db_name, db_user, db_password) + _broker_env_lines(broker) + "      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n"
    head = ("    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [listener]\n    restart: \"no\"\n"
            "    depends_on: %s\n    environment:\n%s" % (_depends_on(broker), env))
    blocks = {
        "listener": ("  listener:\n" + head + "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\"]\n"
                     "    entrypoint: [\"java\", \"-jar\", \"/app/app.jar\"]\n"),
        "listener-isolated": ("  listener-isolated:\n" + head +
                              "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\", \"./bbtg-override:/bbtg:ro\"]\n"
                              "    entrypoint: [\"java\", \"-cp\", \"/app/app.jar\", \"-Dloader.path=%s\", \"%s\"]\n" % (LOADER_PATH, launcher_class)),
    }
    if db_type not in ("mysql", "mariadb"):      # isolated_instance(테스트별 스키마)는 MySQL/MariaDB 만 지원
        del blocks["listener-isolated"]
    return blocks


def render_compose_scheduled(db_type, launcher_class, db_name, db_user, db_password, publish_ports=True,
                             broker=None, host_ports=None) -> str:
    """spec §4.5: db + wiremock + scheduled(원 entrypoint) + scheduled-inject(PropertiesLauncher) compose 레시피.

    publish_ports=False 는 --probe-startup 이 호스트 포트(13307/9091)와 충돌하지 않도록 쓴다.
    broker 가 주어지면(브로커 탐지) 두 서비스에 브로커 env·depends_on 을 붙이고 브로커 서비스 블록도 함께 낸다.
    """
    image = DB_MATRIX.get(db_type, DB_MATRIX["mysql"])["image"]
    if db_type == "mariadb":                       # MariaDB 11: healthcheck.sh, collation 이름·TZ 파라미터가 다르다
        db_cmd = '["--character-set-server=utf8mb4", "--collation-server=utf8mb4_unicode_ci", "--max-connections=300", "--default-time-zone=+00:00"]'
        health = '{ test: ["CMD", "healthcheck.sh", "--connect", "--innodb_initialized"], interval: 3s, timeout: 3s, retries: 60 }'
        tz_param = "timezone=UTC"
    else:
        db_cmd = '["--character-set-server=utf8mb4", "--collation-server=utf8mb4_0900_ai_ci", "--max-connections=300", "--default-time-zone=+00:00"]'
        health = ('{ test: ["CMD", "mysqladmin", "ping", "-h", "127.0.0.1", %s, %s], interval: 3s, timeout: 3s, retries: 60 }'
                  % (_yaml_str("-u" + str(db_user)), _yaml_str("-p" + str(db_password))))
        tz_param = "connectionTimeZone=UTC"
    env = ("      TZ: UTC\n      SPRING_DATASOURCE_URL: %s\n      SPRING_DATASOURCE_USERNAME: %s\n"
           "      SPRING_DATASOURCE_PASSWORD: %s\n      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n"
           % (_yaml_str("jdbc:%s://db:3306/%s?%s" % (db_type, db_name, tz_param)), _yaml_str(db_user), _yaml_str(db_password)))
    if broker:   # env 의 JAVA_TOOL_OPTIONS 앞에 끼워 넣어 순서를 유지한다
        env = env.replace("      JAVA_TOOL_OPTIONS:", _broker_env_lines(broker) + "      JAVA_TOOL_OPTIONS:", 1)
    depends = _depends_on(broker) if broker else "{ db: { condition: service_healthy } }"
    db_ports = '    ports: ["13307:3306"]\n' if publish_ports else ""
    wm_ports = '    ports: ["9091:8080"]\n' if publish_ports else ""
    return (
        "services:\n  db:\n    image: %s\n    command: %s\n"
        "    environment: { MYSQL_ROOT_PASSWORD: root_pass, MYSQL_DATABASE: %s, MYSQL_USER: %s, MYSQL_PASSWORD: %s }\n%s"
        "    volumes: [\"./init-db:/docker-entrypoint-initdb.d:ro\"]\n"
        "    healthcheck: %s\n"
        "  wiremock:\n    image: wiremock/wiremock:3.5.4\n%s"
        "  scheduled:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [scheduled]\n    restart: \"no\"\n"
        "    depends_on: %s\n    environment:\n%s"
        "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\"]\n"
        "    entrypoint: [\"java\", \"-jar\", \"/app/app.jar\"]\n"
        "  scheduled-inject:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [scheduled]\n    restart: \"no\"\n"
        "    depends_on: %s\n    environment:\n%s"
        "    volumes: [\"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\", \"./bbtg-override:/bbtg:ro\"]\n"
        "    entrypoint: [\"java\", \"-cp\", \"/app/app.jar\", \"-Dloader.path=%s\", \"%s\"]\n%s"
        % (image, db_cmd, _yaml_str(db_name), _yaml_str(db_user), _yaml_str(db_password), db_ports, health, wm_ports,
           depends, env, depends, env, LOADER_PATH, launcher_class, render_broker_blocks(broker, host_ports, publish_ports)))


def _compose_head(db_type, launcher_class, db_name, db_user, db_password, publish_ports=True) -> str:
    """`services:` + db + wiremock 머리. PostgreSQL 은 별도 블록, MySQL/MariaDB 는 2차 레시피의 머리를 재사용한다."""
    if db_type == "postgresql":
        head = ("services:\n  db:\n    image: %s\n    environment: { POSTGRES_DB: %s, POSTGRES_USER: %s, POSTGRES_PASSWORD: %s }\n%s"
                "    volumes: [\"./init-db:/docker-entrypoint-initdb.d:ro\"]\n"
                "    healthcheck: { test: [\"CMD-SHELL\", %s], interval: 3s, timeout: 3s, retries: 60 }\n"
                "  wiremock:\n    image: wiremock/wiremock:3.5.4\n%s"
                % (DB_MATRIX["postgresql"]["image"], _yaml_str(db_name), _yaml_str(db_user), _yaml_str(db_password),
                   '    ports: ["15432:5432"]\n' if publish_ports else "",
                   _yaml_str("pg_isready -U " + str(db_user) + " -d " + str(db_name)),
                   '    ports: ["9091:8080"]\n' if publish_ports else ""))
    else:
        base = render_compose_scheduled(db_type, launcher_class, db_name, db_user, db_password, publish_ports)
        head = base[:base.index("  scheduled:\n")]            # services: + db + wiremock
    return head


def render_compose_listener(db_type, launcher_class, db_name, db_user, db_password, broker, host_ports=None, publish_ports=True) -> str:
    """spec §4.5: db + wiremock + 브로커 + listener + listener-isolated 전체 compose 레시피."""
    head = _compose_head(db_type, launcher_class, db_name, db_user, db_password, publish_ports)
    blocks = render_listener_blocks(db_type, launcher_class, db_name, db_user, db_password, broker)
    return head + render_broker_blocks(broker, host_ports, publish_ports) + blocks["listener"] + blocks.get("listener-isolated", "")


def _dbjob_url(db_type, db_name) -> str:
    """spec §6.7·§3.2: PostgreSQL 은 `options=-c%20TimeZone=UTC`(세션 TZ), MariaDB 는 timezone=UTC, MySQL 은 connectionTimeZone=UTC."""
    if db_type == "postgresql":
        return "jdbc:postgresql://db:5432/%s?options=-c%%20TimeZone=UTC" % db_name
    return "jdbc:%s://db:3306/%s?%s" % (db_type, db_name, "timezone=UTC" if db_type == "mariadb" else "connectionTimeZone=UTC")


def render_dbjob_blocks(db_type, launcher_class, db_name, db_user, db_password) -> dict:
    """spec §6.7: dbjob(공유 SUT, 원 entrypoint) + dbjob-isolated(PropertiesLauncher, /bbtg 오버라이드). 이름 -> YAML 블록.

    PostgreSQL 은 테스트별 스키마 격리가 없으므로 dbjob-isolated 를 만들지 않는다."""
    head = ("    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [dbjob]\n"
            "    depends_on: { db: { condition: service_healthy } }\n")
    env = ("    environment: { TZ: UTC, SPRING_DATASOURCE_URL: %s, SPRING_DATASOURCE_USERNAME: %s, SPRING_DATASOURCE_PASSWORD: %s, "
           "JAVA_TOOL_OPTIONS: \"${JAVA_TOOL_OPTIONS:-}\" }\n"
           % (_yaml_str(_dbjob_url(db_type, db_name)), _yaml_str(db_user), _yaml_str(db_password)))
    blocks = {
        "dbjob": ("  dbjob:                 # 공유 SUT + 테스트별 DB 경로 인스턴스 - 원래 entrypoint (참 블랙박스)\n" + head + env +
                  "    volumes: [ \"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\" ]\n"
                  "    entrypoint: [\"java\", \"-jar\", \"/app/app.jar\"]\n"),
        "dbjob-isolated": ("  dbjob-isolated:        # 주입 대상 전용 - PropertiesLauncher + /bbtg 오버라이드 (그레이박스)\n" + head + "    restart: \"no\"\n" + env +
                           "    volumes: [ \"./jacoco-agent:/jacoco\", \"./jacoco-output:/jacoco-output\", \"./bbtg-override:/bbtg:ro\" ]\n"
                           "    entrypoint: [\"java\", \"-cp\", \"/app/app.jar\", \"-Dloader.path=%s\", \"%s\"]\n" % (LOADER_PATH, launcher_class)),
    }
    if db_type not in ("mysql", "mariadb"):
        del blocks["dbjob-isolated"]
    return blocks


def render_compose_dbjob(db_type, launcher_class, db_name, db_user, db_password, publish_ports=True) -> str:
    """spec §6.7: db + wiremock + dbjob (+ dbjob-isolated) 전체 compose 레시피."""
    head = _compose_head(db_type, launcher_class, db_name, db_user, db_password, publish_ports)
    blocks = render_dbjob_blocks(db_type, launcher_class, db_name, db_user, db_password)
    return head + blocks["dbjob"] + blocks.get("dbjob-isolated", "")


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


def resolve_quartz_version(build_content: str, boot_version=None):
    """빌드 파일의 quartz 버전 → 없으면 Boot 관리 버전(로컬 ~/.m2 의 spring-boot-dependencies pom). 못 찾으면 None."""
    build_content = re.sub(r"<!--.*?-->", "", build_content or "", flags=re.S)
    # Boot 프로퍼티 오버라이드(<quartz.version>) 가 의존성 선언·Boot 관리값보다 우선한다 (Gradle 은 gradle.properties 포함)
    override = re.search(r"<quartz\.version>\s*([^<\s$]+)\s*</quartz\.version>", build_content) \
        or re.search(r"^\s*(?:ext\.)?(?:quartz\.version|quartzVersion)\s*=\s*['\"]?([\w.\-]+)", build_content, re.M)
    if override:
        return override.group(1)
    m = (re.search(r"<artifactId>\s*quartz\s*</artifactId>\s*<version>\s*([^<\s]+)", build_content)
         or re.search(r"org\.quartz-scheduler:quartz:([\w.\-$]+)", build_content))
    if m:
        value = m.group(1)
        prop = re.fullmatch(r"\$\{([^}]+)\}", value)
        if prop:
            name = re.escape(prop.group(1))
            pm = re.search(r"<%s>\s*([^<\s]+)\s*</%s>" % (name, name), build_content)
            value = pm.group(1) if pm else None
        if value and "$" not in value:
            return value
    if boot_version and boot_version != "unknown":
        pom = (Path.home() / ".m2/repository/org/springframework/boot/spring-boot-dependencies" / boot_version
               / ("spring-boot-dependencies-%s.pom" % boot_version))
        if pom.is_file():
            bm = re.search(r"<quartz\.version>\s*([^<\s]+)\s*</quartz\.version>", pom.read_text(encoding="utf-8", errors="replace"))
            return bm.group(1) if bm else None
    return None


def strip_hash_comments(sql: str) -> str:
    """MySQL `#` 줄 주석을 지운다. Quartz tables_mysql_innodb.sql 머리 주석의 아포스트로피("you'll", "didn't")를
    JDBC 쪽 따옴표 인지 분할기(TestSchema → Db.splitSqlStatements, `--` 만 주석으로 안다)가 문자열 시작으로 읽어
    이후 문장 전체를 한 문장으로 붙이는 것을 막는다 (mysql CLI 는 `#` 를 주석으로 처리하므로 동작은 같다)."""
    return "".join(line for line in sql.splitlines(keepends=True) if not line.lstrip().startswith("#"))


QUARTZ_DDL_MARKER = "-- bbtg:generated quartz-ddl v1"          # 비 Boot 자동 생성 파일의 첫 줄 — 이 표식이 있는 파일만 재생성·분석 제외


def is_bbtg_generated(path: Path) -> bool:
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.readline().startswith(QUARTZ_DDL_MARKER)
    except OSError:
        return False


def write_sched_ddl(env: dict, root: Path, out_dir: Path, quartz_version=None, marker: bool = False) -> dict:
    """02-shedlock.sql 과 (jdbc job store) 03-quartz-<db>.sql 을 out_dir 에 쓴다. quartz jar 가 없으면 경고 + 추출 명령.
    marker=True(비 Boot)면 Quartz 파일 첫 줄에 QUARTZ_DDL_MARKER(prefix·quartz 버전)를 넣는다."""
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
        resolved = quartz_version is not None
        if not resolved:
            build_text = "".join((root / n).read_text(encoding="utf-8", errors="replace")
                                 for n in ("pom.xml", "build.gradle", "build.gradle.kts", "gradle.properties") if (root / n).is_file())
            quartz_version = resolve_quartz_version(build_text, (env.get("scheduled") or {}).get("boot_version"))
            resolved = quartz_version is not None
        jars = quartz_jar_candidates(quartz_version)
        if not resolved and jars:
            warnings.append("빌드 파일에서 Quartz 버전을 해석하지 못해 로컬 캐시의 최신 jar(%s)를 사용 — `--quartz-version`으로 고정 권장" % jars[-1].name)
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
                    sql = strip_hash_comments(zf.read(resource).decode("utf-8", "replace"))
                    prefix = quartz.get("table_prefix") or "QRTZ_"
                    if prefix != "QRTZ_":
                        sql = sql.replace("QRTZ_", prefix)
                    target = out_dir / ("03-quartz-%s.sql" % db_type)
                    if marker:
                        ver = re.sub(r"^quartz-|\.jar$", "", jars[-1].name)
                        sql = "%s (prefix %s, quartz %s)\n%s" % (QUARTZ_DDL_MARKER, prefix, ver, sql)
                    target.write_text(sql, encoding="utf-8")
                    written.append(str(target))
    return {"written": written, "warnings": warnings}


def write_nonboot_ddl(result: dict, root: Path, force: bool = False) -> dict:
    """비 Boot 상주형 + JDBC Quartz 이면 docker/init-db/03-quartz-<db>.sql 을 쓴다 (spec §6.2 — ddl_files 에 등록한 파일을 실제로 만든다).
    파일이 없거나 bbtg 표식(QUARTZ_DDL_MARKER)으로 시작하면 (재)생성한다. 표식 없는 기존 파일은 사용자 파일로 보고 유지 + 경고(force=--write-ddl 이면 덮어쓴다).
    Boot 는 지금처럼 --write-ddl 로만 쓴다(REQ-526c)."""
    rt = result.get("runtime") or {}
    quartz = result.get("quartz") or {}
    if (not rt or rt.get("unsupported") or "scheduled" not in (rt.get("services") or [])
            or not (quartz.get("present") and quartz.get("job_store_type") == "jdbc")):
        return {"written": [], "warnings": []}
    env = {"database": result.get("database") or {}, "quartz": quartz, "scheduled": result.get("scheduled") or {}}
    out_dir = Path(root) / "docker" / "init-db"
    target = out_dir / ("03-quartz-%s.sql" % ((env["database"].get("type")) or "mysql"))
    if target.is_file() and not force and not is_bbtg_generated(target):
        return {"written": [], "kept": [str(target)],
                "warnings": ["%s 이 이미 있고 bbtg 생성 표식이 없음 — 사용자 파일로 보고 유지한다(덮어쓰려면 --write-ddl docker/init-db)" % target]}
    return write_sched_ddl(env, Path(root), out_dir, marker=True)


def db_per_test_section(supported, reason, ddl_strategy, ddl_files) -> dict:
    return {"supported": supported, "reason": reason,
            "create_sql": "CREATE DATABASE `{name}`",
            "grant_sql": "GRANT ALL ON `{name}`.* TO '{user}'@'%'",
            "ddl_strategy": ddl_strategy, "ddl_files": ddl_files}


_MIGRATION_DIRS = (("db/migration", (".sql",)), ("db/changelog", (".sql", ".xml", ".yaml", ".yml", ".json")))
_LIQUIBASE_TABLES = (re.compile(r"<createTable\b[^>]*?\btableName\s*=\s*[\"']([^\"']+)[\"']"),
                     re.compile(r"createTable\s*:\s*(?:\n|\r\n)(?:[^\n]*\n)*?\s*tableName\s*:\s*['\"]?([\w$.]+)"),
                     re.compile(r"[\"']createTable[\"']\s*:\s*\{[^{}]*?[\"']tableName[\"']\s*:\s*[\"']([^\"']+)[\"']"))


def _prop_value(props, key):
    """PropSource 에서 키 값(플레이스홀더 해석). (값|None, 미해석 여부)."""
    if props is None or not props.has(key):
        return None, False
    value, _src, missing = props.expand("${%s}" % key)
    return (None, True) if value is None or missing else (str(value).strip(), False)


def _build_text(root: Path) -> str:
    return "".join((Path(root) / n).read_text(encoding="utf-8", errors="replace")
                   for n in ("pom.xml", "build.gradle", "build.gradle.kts") if (Path(root) / n).is_file())


def _default_roots(root: Path, roots, default: str) -> list:
    """모듈 레이아웃의 루트(절대 또는 root 기준 상대). None 이면 지금의 `src/main/<default>` 하나 (바이트 불변)."""
    return [Path(root) / r for r in roots] if roots is not None else [Path(root) / "src" / "main" / default]


def _configured_paths(root: Path, raw: str, warnings: list, label: str, resource_roots=None) -> list:
    """`classpath:`·`filesystem:`·접두 없음(classpath) 위치 목록 -> 프로젝트 안의 존재하는 경로. 못 읽으면 경고.
    classpath 위치는 리소스 루트들(기본 src/main/resources)에서 처음 존재하는 것."""
    root = Path(root).resolve()
    res_roots = [r.resolve() for r in _default_roots(root, resource_roots, "resources")] or [root / "src" / "main" / "resources"]
    out = []
    for loc in [x.strip() for x in raw.split(",") if x.strip()]:
        if "${" in loc or "*" in loc:
            warnings.append("%s 위치 %r 를 해석하지 못함(플레이스홀더/와일드카드)" % (label, loc))
            continue
        kind, _sep, rest = loc.partition(":") if loc.split(":")[0] in ("classpath", "filesystem") else ("classpath", "", loc)
        rest = rest.lstrip("/") if kind == "classpath" else rest
        if kind == "classpath":
            path = next((r / rest for r in res_roots if (r / rest).exists()), res_roots[0] / rest)
        else:
            path = root / rest
        path = path.resolve()
        if root not in path.parents and path != root or not path.exists():
            warnings.append("%s 위치 %r 를 프로젝트 안에서 읽지 못함" % (label, loc))
            continue
        out.append(path)
    return out


def migration_scan(root: Path, props=None, resource_roots=None, source_roots=None):
    """앱 마이그레이션 파일 **내용 문자열** 목록(preflight #25) + 경고.

    기본 위치 Flyway `db/migration/**/*.sql`, Liquibase `db/changelog/**` 에 더해 `spring.flyway.locations`·`spring.liquibase.change-log`
    (spring_props 해석)가 가리키는 프로젝트 내 위치를 읽는다. resource_roots·source_roots 는 모듈 레이아웃 루트(None 이면 src/main/*). 위치를 못 읽거나 Java 기반 Flyway 마이그레이션이 있으면
    04-db-scheduler DDL 이 앱이 만든 테이블과 중복될 수 있다는 경고를 낸다(자동 override 플래그는 없다 — SKILL.md 참조).
    Liquibase xml/yaml/json 의 createTable 은 어댑터가 읽는 `CREATE TABLE <이름>` 줄로 덧붙인다."""
    root = Path(root)
    build = _build_text(root)
    flyway, liquibase = "flyway-core" in build, "liquibase-core" in build
    warnings, files, seen = [], [], set()

    def add(path: Path, suffixes):
        if path.is_dir():
            for f in sorted(path.rglob("*")):
                if f.is_file() and f.suffix.lower() in suffixes and f.resolve() not in seen:
                    seen.add(f.resolve())
                    files.append(f)
        elif path.is_file() and path.resolve() not in seen:
            seen.add(path.resolve())
            files.append(path)

    for rel, suffixes in _MIGRATION_DIRS:
        for res in _default_roots(root, resource_roots, "resources"):
            base = res / rel
            if base.is_dir():
                add(base, suffixes)
    custom = ((flyway, "spring.flyway.locations", "Flyway", (".sql",)),
              (liquibase, "spring.liquibase.change-log", "Liquibase", _MIGRATION_DIRS[1][1]))
    for present, key, label, suffixes in custom:
        if not present:
            continue
        raw, unresolved = _prop_value(props, key)
        if unresolved:
            warnings.append("%s 설정 %s 를 해석하지 못함" % (label, key))
        if not raw:
            continue
        paths = _configured_paths(root, raw, warnings, label, resource_roots)
        for path in paths:
            add(path.parent if path.is_file() and label == "Liquibase" else path, suffixes)
            if path.is_file():
                add(path, suffixes)
    if flyway:
        java_roots = [d for d in _default_roots(root, source_roots, "java") if d.is_dir()]
        if any(re.search(r"\b(?:BaseJavaMigration|JavaMigration)\b", f.read_text(encoding="utf-8", errors="replace"))
               for java in java_roots for f in java.rglob("*.java")):
            warnings.append("Java 기반 Flyway 마이그레이션이 있음 - 코드가 만드는 테이블은 읽지 못한다")
    if warnings:
        warnings.append("04-dbscheduler DDL 이 앱이 만든 테이블과 중복될 수 있음 - 앱이 테이블을 만들면 init-db 에서 04-*.sql 을 제거하세요(자동 override 플래그 없음)")
    texts = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix.lower() != ".sql":
            text += "".join("\nCREATE TABLE %s (\n" % name for rx in _LIQUIBASE_TABLES for name in rx.findall(text))
        texts.append(text)
    return texts, warnings


def migration_texts(root: Path) -> list:
    return migration_scan(root)[0]


def _dbjob_ddl_results(root: Path, db_type: str, adapter_ids: list, resource_roots=None, source_roots=None) -> list:
    """[(adapter_cls, lib, ddl 결과)] — 어댑터 ddl(dialect, props, migrations)을 실제 프로젝트 설정으로 평가한다."""
    from common_lib import spring_props
    from common_lib.dbjob_adapters import registry
    props = spring_props.resolve(root)
    migrations, scan_warnings = migration_scan(root, props, resource_roots, source_roots)
    out = []
    for adapter_id in adapter_ids:
        cls = registry.by_id(adapter_id)
        if cls is not None:
            out.append((cls, cls.lib, cls().ddl(db_type or "", props, migrations)))
    return out, scan_warnings


def dbjob_ddl_file_name(lib: str, db_type: str) -> str:
    return "04-%s-%s.sql" % (lib, db_type)


def write_dbjob_ddl(env: dict, root: Path, out_dir: Path, resource_roots=None, source_roots=None) -> dict:
    """어댑터 ddl().strategy == files 인 라이브러리의 렌더 결과를 `04-<lib>-<db>.sql` 로 쓴다(app_migration·library_auto 는 쓰지 않는다)."""
    written, warnings = [], []
    dbjob = env.get("dbjob") or {}
    db_type = (env.get("database") or {}).get("type") or "mysql"
    results, scan_warnings = _dbjob_ddl_results(Path(root), db_type, [x["adapter"] for x in dbjob.get("libs", [])], resource_roots, source_roots)
    warnings.extend(scan_warnings)
    for _cls, lib, result in results:
        if result["strategy"] == "files" and result["rendered"]:
            out_dir = Path(out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            target = out_dir / dbjob_ddl_file_name(lib, db_type)
            target.write_text(result["rendered"], encoding="utf-8")
            written.append(str(target))
        elif result["strategy"] == "unknown":
            warnings.append("%s DDL 을 렌더하지 못함(방언 %s 미지원 또는 잘못된 테이블 이름) — 사용자가 직접 마련" % (lib, db_type))
    return {"written": written, "warnings": warnings}


class TestEnvDetector:
    def __init__(self, project_root: Path, kafka_host_port: int = DEFAULT_KAFKA_HOST_PORT,
                 rabbit_host_port: int = DEFAULT_RABBIT_HOST_PORT, rabbit_mgmt_host_port: int = DEFAULT_RABBIT_MGMT_HOST_PORT,
                 resolve_classpath: bool = False, build_opts: BuildOptions = None, layout=None):
        self.root = project_root
        self.resolve_classpath = resolve_classpath
        self.opts = build_opts if build_opts is not None else BuildOptions()
        self._explicit_layout = layout          # --layout (build_cli.layout_from_args) — 없으면 빌드 어댑터의 정적 레이아웃
        self.build_info = None                  # build_adapters.registry.classify 결과
        self.layout = None
        self.module = None                      # 이번 실행 대상 Module (R-11) — None 이면 지금의 src/main/* (레이아웃 판정 불가)
        self.layout_error = None                # build_unsupported: … (레이아웃·빌드 판정 실패)
        self.module_warnings = []
        self._bcp_cache = None
        self.cp_runner = None
        self.host_ports = {"kafka": kafka_host_port, "rabbit": rabbit_host_port, "rabbit_mgmt": rabbit_mgmt_host_port}
        self.build_system = "unknown"
        self.build_content = ""
        self.pom_content = ""  # root pom only (no parent)
        self.variables = {}
        self.props_flat = {}  # application.yml/.properties → flat keys
        self._nonboot_cache = None
        self._cron_rows = []
        self._cron_warnings = []

    def _read_safe(self, path: Path) -> str:
        try:
            return path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            return ""

    def load(self):
        """Load build files and properties. 빌드 판정은 build_adapters.registry.classify(4d §3.1 — Maven·Gradle 은 같은 값), 이어서
        레이아웃·대상 모듈(R-11). 후보 모듈이 둘 이상이고 --module 이 없으면 ModuleSelectionError."""
        self.build_info = build_registry.classify(self.root, self.opts.build, self.opts)
        self.build_system = self.build_info["build"] or "unknown"
        self.build_content, self.pom_content, self.variables = "", "", {}
        pom = self.root / "pom.xml"
        if self.build_system == "maven":
            raw = self._read_safe(pom)
            self.build_content = re.sub(r"<!--.*?-->", "", raw, flags=re.DOTALL)
            # pom without parent block (for project-level detection)
            self.pom_content = re.sub(r"<parent>.*?</parent>", "", self.build_content, flags=re.DOTALL)
        elif self.build_system == "gradle":
            for name in ["build.gradle", "build.gradle.kts"]:
                f = self.root / name
                if f.exists():
                    self.build_content += self._read_safe(f) + "\n"
        elif self.build_system in ("ant", "eclipse"):
            self.build_content = build_text(self.root, self.build_system)      # 빌드 정의 + classpath jar 이름 (§6.2a)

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
        self.props_flat = {}
        for pf in app_files:
            for k, v in _parse_spring_config_file(pf).items():
                self.props_flat.setdefault(k, v)
        self._resolve_layout()

    # ── 4d: 레이아웃·대상 모듈·Java 수준 (spec §5·§6.1·§9.1, R-11) ──
    def _resolve_layout(self):
        self.layout, self.module, self.layout_error, self._bcp_cache = None, None, None, None
        self.module_warnings = []
        layout = self._explicit_layout
        cls = (self.build_info or {}).get("adapter")
        if layout is None and cls is not None:
            try:
                layout = cls().layout(self.root, self.opts)
            except BuildUnsupported as exc:                  # fail closed: runtime.unsupported 에 사유 (레시피 없음)
                self.layout_error = str(exc)
                if cls.id in ("ant", "eclipse"):             # Task 20 판정 6: 기본 소스 루트 src 로 탐지만 해서 사유를 runtime 섹션에 싣는다 (inspect-batch 와 같다)
                    base = _sl.default_layout(self.root, cls.id)
                    layout = _sl.single_module(cls.id, self.root, base.modules[0].name, resource_roots=base.modules[0].source_roots)
        self.layout = layout
        if layout is not None:
            self.module = self._select_module(layout)

    def _select_module(self, layout):
        """R-11: --module 이 있으면 그 모듈(후보 밖이면 경고 후 진행), 없으면 대상 모듈이 하나면 그것, 후보가 하나면 그것, 둘 이상이면 오류."""
        targets = layout.targets()
        wanted = self.opts.module
        if wanted:
            path = _sl._norm_rel(str(wanted))
            try:
                module = layout.module(path)
            except KeyError:
                raise ModuleSelectionError("--module %s is not a module of this %s build (modules: %s)"
                                           % (wanted, layout.build, ", ".join(m.path for m in layout.modules)))
            if len(targets) > 1:
                cands = candidate_modules(layout)
                if module.path not in cands:
                    msg = "--module %s is not a batch entry-point module (candidates: %s)" % (module.path, ", ".join(cands) or "none")
                    print("WARNING: %s" % msg, file=sys.stderr)
                    self.module_warnings.append(msg)
            return module
        if len(targets) <= 1:
            return targets[0] if targets else None
        cands = candidate_modules(layout)
        if len(cands) > 1:
            raise ModuleSelectionError("multiple modules contain batch entry points: %s — use --module <path>" % ", ".join(cands))
        if cands:
            return layout.module(cands[0])
        self.module_warnings.append('layout_fallback: no module contains batch entry points (modules: %s) — using root "." with src/main'
                                    % ", ".join(m.path for m in targets))
        return None

    def _submodule(self) -> bool:
        return self.module is not None and self.module.path not in (".", "")

    def source_dirs(self) -> list:
        """대상 모듈의 소스 루트(절대). 모듈 판정이 없으면 지금의 src/main/java."""
        if self.module is None:
            return [self.root / "src" / "main" / "java"]
        base = self.module.root(self.root)
        return [base / r for r in self.module.source_roots]

    def resource_dirs(self) -> list:
        if self.module is None:
            return [self.root / "src" / "main" / "resources"]
        base = self.module.root(self.root)
        return [base / r for r in self.module.resource_roots]

    def migration_roots(self) -> tuple:
        """(resource_roots, source_roots) for migration_scan — 모듈 판정이 없으면 (None, None) = 지금의 src/main/*."""
        return (None, None) if self.module is None else (self.resource_dirs(), self.source_dirs())

    def _module_dependencies(self) -> dict:
        cls = (self.build_info or {}).get("adapter")
        if cls is None or self.module is None:
            return {}
        try:
            return cls().dependencies(self.root, self.module)
        except (BuildUnsupported, NotImplementedError):
            return {}

    def _module_jar_names(self) -> tuple:
        """Ant(·Eclipse) 정적 classpath 의 jar 파일 이름 (spec §6.2 spring_major 증거) — 어댑터에 jar_names 가 없으면 ()."""
        cls = (self.build_info or {}).get("adapter")
        names = getattr(cls, "jar_names", None) if cls is not None else None
        if names is None or self.module is None:
            return ()
        try:
            return tuple(cls().jar_names(self.root, self.module))
        except (BuildUnsupported, NotImplementedError):
            return ()

    def build_classpath(self):
        """빌드 어댑터의 정적 classpath 예측(runtime_classpath(resolve=False)) — 앱 산출물·lib 경로(프로젝트 루트 기준, 모듈 접두 포함, R-22)."""
        if self._bcp_cache is None:
            result = False
            cls = (self.build_info or {}).get("adapter")
            if cls is not None and self.module is not None:
                try:
                    result = cls().runtime_classpath(self.root, self.module, self.opts, False)
                except (BuildUnsupported, NotImplementedError):
                    result = False
            self._bcp_cache = result
        return self._bcp_cache or None

    def java_level(self) -> dict:
        """§6.1: {"java_release", "java_release_source", "runtime_image", "reason"} — 사용자 --java-release 우선, 모듈 선언값, 판정 불가면
        reason = java_level_unknown: <module> (레시피 없음). 레이아웃이 없으면 project.java_version 문자열을 정규화한다."""
        module = self.module
        if module is None and self.layout is not None:
            module = next((m for m in self.layout.modules if m.path in (".", "")), None)
        detected = module.java_release if module is not None else _java_level.parse_release(self.detect_java_version())
        release, source = _java_level.resolve_release(detected, self.opts.java_release)
        reason = _java_level.level_reason(release, module.path if module is not None else ".")
        return {"java_release": release, "java_release_source": source,
                "runtime_image": _java_level.runtime_image(release) if reason is None else None, "reason": reason}

    def build_evidence(self) -> dict:
        info = self.build_info or {}
        adapter = info.get("build")
        warnings = list(info.get("warnings") or []) + list(getattr(self.layout, "warnings", ()) or ()) + list(self.module_warnings)
        return {"adapter": adapter, "reasons": list((info.get("evidence") or {}).get(adapter, [])) if adapter else [], "warnings": warnings}

    def predicted_app_artifact(self):
        """앱 산출물 경로(프로젝트 루트 기준, 모듈 접두 포함 — R-22). Maven·Gradle 은 `<artifact_dir>/<artifact_file>`(모듈 "." 이면
        지금의 `target/<artifact_file>` 와 같다), classes_dir(Eclipse)·Ant 는 빌드 어댑터 예측값."""
        bcp = self.build_classpath()
        if (bcp is not None and bcp.strategy == "classes_dir") or self.build_system not in ("maven", "gradle"):
            return bcp.app_artifact if bcp is not None else None
        artifact_file = self.detect_artifact_file()
        if not artifact_file:
            return bcp.app_artifact if bcp is not None else None
        return "%s/%s" % (self.detect_artifact_dir(), artifact_file)

    def _config_get(self, *keys) -> str:
        for k in keys:
            if k in self.props_flat and self.props_flat[k]:
                return self.props_flat[k].strip()
        return None

    def _maven_cmd(self) -> str:
        from common_lib.build_adapters import maven as _maven_adapter      # 4d 빌드 lint: 명령 이름의 정본은 빌드 어댑터
        return _maven_adapter.wrapper_or_cli(self.root)

    def _gradle_cmd(self) -> str:
        from common_lib.build_adapters import gradle as _gradle_adapter
        return _gradle_adapter.wrapper_or_cli(self.root)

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
        - 4d 하위 모듈(--module): Maven 은 빌드 어댑터 예측(finalName | artifactId-version, 부모 버전 상속), Gradle 은 R-21 `<name 끝>.jar`
        """
        if self._submodule():
            if self.build_system == "gradle":
                return self.module.name.rsplit(":", 1)[-1] + ".jar"
            bcp = self.build_classpath()
            return Path(bcp.app_artifact).name if bcp is not None and bcp.app_artifact else None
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
        """빌드 산출물이 생성되는 디렉토리 (Maven: target/, Gradle: build/libs/) — 하위 모듈이면 모듈 접두 포함(프로젝트 루트 기준, R-22)."""
        base = "build/libs" if self.build_system == "gradle" else "target"
        return (module_prefix(self.module) + base) if self._submodule() else base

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
                    if not is_bbtg_generated(f):          # bbtg 가 쓴 03-quartz(표식)는 업무 DDL 이 아니다 — 재실행 출력이 같게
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
                "app_config_keys": [k for k in spec["config_keys"] if self._config_get(k)] or [spec["config_keys"][0]],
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
            entries = list(dd.iterdir()) if dd.is_dir() else []
            if entries and all(e.is_file() and is_bbtg_generated(e) for e in entries):
                continue                                   # bbtg 가 만든 파일만 있으면 사용자 기존 인프라가 아니다
            if dd.is_dir():
                result["init_db_dir"] = str(dd.relative_to(self.root))
                break
        return result

    def detect_batch(self, db: dict) -> dict:
        has_dep = (self._has("spring-boot-starter-batch") or self._has("spring-batch-core")
                   or self._has("spring-cloud-starter-task"))
        src_roots = [d for d in self.source_dirs() if d.is_dir()]
        entry_points, warnings = [], []
        detect_path = Path(__file__).resolve().parent.parent / "inspect-batch" / "detect.py"
        if src_roots and detect_path.exists():
            import importlib.util
            from common_lib.source_parser import JavaParser
            spec = importlib.util.spec_from_file_location("ib_detect", detect_path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules.setdefault("ib_detect", mod)
            spec.loader.exec_module(mod)
            for src_root in src_roots:
                entry_points += mod.scan_entry_points(src_root, JavaParser())
                warnings.extend(mod.LAST_WARNINGS)
        if not has_dep and not entry_points:
            return {"present": False}
        db_type = db.get("type")
        boot_major = self.opts.boot_major or _versions.boot_major(self.build_content)[0]
        batch_major = batch_major_of(self.build_content, boot_major, _versions.spring_major(self.build_content) if boot_major is None else None)
        schema_init = compute_schema_init({k: self._config_get(k) for k in (SCHEMA_INIT_KEY, SCHEMA_INIT_KEY_BOOT2)}, db_type,
                                          boot_major, None, warnings, batch_major)
        matrix = DB_MATRIX.get(db_type or "")
        if matrix is None:
            warnings.append("배치 메타 스키마 자동 처리 비지원 DB: %s — docker/init-db 와 compose 는 사용자가 채운다" % db_type)
        return {"present": True, "supported": matrix is not None, "entry_points": entry_points,
                "schema_init": schema_init, "compose_service": "batch",
                "compose_image": matrix["image"] if matrix else None,
                "output_volume": "./batch-output:/batch-output", "jacoco_output_pattern": "batch-*.exec",
                "isolation_level_for_create": matrix["isolation"] if matrix else None, "warnings": warnings}

    def _load_cron_main(self):
        """inspect-batch 의 detect_cron_main 을 경로로 로드한다 (없으면 None) — 4c: 서비스 게이트를 F9 탐지 행으로 정한다."""
        path = Path(__file__).resolve().parent.parent / "inspect-batch" / "detect_cron_main.py"
        if not path.exists():
            return None
        if "ib_detect_cron_main" not in sys.modules:
            import importlib.util
            spec = importlib.util.spec_from_file_location("ib_detect_cron_main", path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["ib_detect_cron_main"] = mod
            try:
                spec.loader.exec_module(mod)
            except BaseException:
                sys.modules.pop("ib_detect_cron_main", None)          # 부분 초기화된 모듈이 남아 이후 호출이 AttributeError 로 오인되지 않게
                raise
        return sys.modules["ib_detect_cron_main"]

    def cron_main_rows(self) -> list:
        """게이트를 통과한 비 Boot 앱의 F9 탐지 행 [{name, scheduler, lifecycle, main}] (spec §3.1). 신호 없는 손수 짠 앱·1회 실행형도 잡는다.
        batch-map 은 읽지 않는다(prepare → analyze 순서 유지). 탐지기 결함은 경고만 남기고 행 없음으로 본다 — 기존 신호 판정은 그대로."""
        self.nonboot()
        return list(self._cron_rows)

    def nonboot(self):
        """(project, classify 결과, 게이트 통과 runtime|None). 게이트(spec §3.1): runtime ∈ {spring, plain} 이고
        그 런타임 형태의 신호가 소스에 있음(forms.nonboot_signals_present) 또는 detect_cron_main.rows(project)가 비어 있지 않음.
        Boot·미정이면 None — Boot 산출은 바뀌지 않는다(REQ-526c)."""
        if self._nonboot_cache is None:
            if self.build_system == "unknown":            # __init__ 기본값 — load() 전에 직접 불려도 실제 빌드 판정을 쓴다. 바깥에서 정한 값은 유지
                self.load()
            if self.module is None:
                project = scan_project(self.root, boot_major=self.opts.boot_major)
            else:
                project = scan_project(self.root, self.layout, self.module, dependencies=self._module_dependencies(), jar_names=self._module_jar_names(),
                                       boot_major=self.opts.boot_major)
            rt = runtime_registry.classify(project)
            ok = False
            self._cron_rows = []
            if rt["runtime"] in forms.NONBOOT_RUNTIMES:
                ok = forms.nonboot_signals_present(self.root, rt["runtime"], source_roots=self.source_dirs(), resource_roots=self.resource_dirs())
                ok = ok or bool(self._build_reason())    # Task 20 (D10, E2E-V7): 빌드 파일이 없으면 신호와 무관하게 runtime.unsupported 로 사유를 낸다
                try:
                    mod = self._load_cron_main()
                    self._cron_rows = mod.rows(project) if mod is not None else []
                except Exception as exc:                  # noqa: BLE001 — 탐지기 결함은 경고로 드러내고 신호 판정만 쓴다
                    msg = "cron-main detection failed: %s: %s — gate uses source signals only" % (type(exc).__name__, exc)
                    print("WARNING: %s" % msg, file=sys.stderr)
                    self._cron_warnings.append(msg)
                    self._cron_rows = []
                ok = ok or bool(self._cron_rows)
            self._nonboot_cache = (project, rt, rt["runtime"] if ok else None)
        return self._nonboot_cache

    def _build_reason(self):
        """build_registry.classify 사유 (빌드 파일 없음 — `build_unsupported: no build file`) 또는 None."""
        return (self.build_info or {}).get("reason")

    def nonboot_resident(self) -> bool:
        """게이트를 통과한 비 Boot 앱에 상주형 형태(F3·F5·F8 신호 또는 F9 상주형 탐지 행)가 있는가 → scheduled 서비스.
        per_entry form(F9 cron-utils·cron4j 토큰)도 lifecycle 필터를 통과한다(spec §3.1)."""
        runtime = self.nonboot()[2]                  # 먼저 불러 _cron_rows 를 채운다(멱등)
        if runtime is None:
            return False
        return (forms.nonboot_signals_present(self.root, runtime, lifecycle="resident", source_roots=self.source_dirs(), resource_roots=self.resource_dirs())
                or any(r["lifecycle"] == "resident" for r in self._cron_rows))

    def nonboot_one_shot(self) -> bool:
        """게이트를 통과한 비 Boot 앱에 1회 실행형 F9 행(lifecycle terminating)이 있는가 → batch 서비스 (spec §3.1·REQ-534d)."""
        return self.nonboot()[2] is not None and any(r["lifecycle"] == "terminating" for r in self._cron_rows)

    def nonboot_quartz(self, runtime: str) -> dict:
        """비 Boot Quartz 설정의 job store 판정 (spec §6.2 Quartz DDL, §5.1·§5.2). 정적 근사:
        - src/main/resources 의 org.quartz.* 키를 가진 .properties 마다 quartz_props.read (job store 클래스·tablePrefix·dataSource).
        - spring: 스케줄러 팩토리 빈(F3 factory_beans[0])에 dataSource 를 넘기면(Java `.setDataSource(`·XML dataSource property) jdbc
          (Spring putIfAbsent — 원장 판정 2026-10-22). 그 경우 configLocation 꼴 파일의 명시 tablePrefix 를 쓴다.
        코드에서 Properties 를 직접 만드는 설정은 보지 않는다(inspect-batch 탐지기가 진입점별로 판정한다)."""
        res_dirs = [d for d in self.resource_dirs() if d.is_dir()]
        cfgs = []
        for path in sorted({p for res in res_dirs for p in res.rglob("*.properties")}):
            props = config_sources.read_properties(path)
            if not any(k.startswith("org.quartz.") for k in props):
                continue
            cfg = quartz_props.read(path)
            cfg["explicit_prefix"] = quartz_props.TABLE_PREFIX in props
            cfgs.append(cfg)
        jdbc = [c for c in cfgs if c["job_store"] == "jdbc"]
        spring_ds = False
        if runtime == "spring":
            factory_name = forms.signal("F3", "factory_beans")[0]
            factory = re.compile(forms.token_regex(factory_name))
            typed = re.compile(r"%s\s+(\w+)\s*[=;,)]" % forms.token_regex(factory_name))
            from common_lib.dbjob_adapters.base import mask_java
            for text in self._java_sources().values():
                body = mask_java(text, strings=False)
                # 팩토리 빈 타입으로 선언된 변수·인자의 setDataSource 만 본다(JdbcTemplate·TransactionManager 의 것은 아니다)
                for var in set(typed.findall(body)):
                    if re.search(r"(?<![\w.])%s\s*\.\s*setDataSource\s*\(" % re.escape(var), body):
                        spring_ds = True
            for path in sorted({p for res in res_dirs for p in res.rglob("*.xml")}):
                text = re.sub(r"<!--.*?-->", " ", self._read_safe(path), flags=re.S)
                if factory.search(text) and re.search(r"<property\s+name\s*=\s*\"dataSource\"", text):
                    spring_ds = True
        prefixes = {c["table_prefix"] for c in jdbc}
        if spring_ds:
            prefixes |= {c["table_prefix"] for c in cfgs if c["explicit_prefix"]}
        return {"job_store": "jdbc" if (jdbc or spring_ds) else "memory",
                "table_prefixes": sorted(prefixes) or [quartz_props.DEFAULT_TABLE_PREFIX],
                "clustered": any(c["clustered"] for c in jdbc),
                "datasource": next((c["datasource"] for c in jdbc if c["datasource"]), None)}

    def _classpath_jars(self, jar, lib_dir) -> list:
        """해석한 classpath 의 jar 파일들 — runnable/shaded 의 `jar` 와 copy_dependencies 의 `lib_dir/*.jar` (없으면 빈 목록)."""
        jars = []
        if jar:
            jars.append(self.root / jar)
        if lib_dir:
            lib = self.root / lib_dir
            if lib.is_dir():
                jars += sorted(lib.glob("*.jar"))
        return [j for j in jars if j.is_file()]

    def detect_runtime(self, db: dict):
        """비 Boot 앱의 runtime 섹션 (spec §7.1·§7.3, 4b §6.2). 게이트 밖(Boot·미정·형태 신호 없음)이면 None (REQ-526c).
        resolve_classpath=False 는 빌드 전 정적 예측, True 는 실제 jar 판정 + 빌드 어댑터의 런타임 의존 복사 (실패 시 ClasspathError)."""
        project, rt, runtime = self.nonboot()
        if runtime is None:
            return None
        adapter = runtime_registry.by_id(rt["adapter"])()
        roles = {}
        for source in config_sources.scan(project)["sources"]:
            for key, value in source["values"].items():
                role = config_sources.role_of(key)
                if role in ("db_url", "db_user", "db_password") and role not in roles and value:
                    roles[role] = value
        qds = (self.nonboot_quartz(runtime).get("datasource") or {}) if self._has("org.quartz-scheduler") else {}
        url = db.get("url") or roles.get("db_url") or qds.get("url") or ""
        m = re.match(r"jdbc:(\w+):", url)
        dialect = db.get("type") or (m.group(1) if m else "mysql")
        section = {"runtime": rt["runtime"], "adapter": rt["adapter"], "build": self.build_system, "db_type": dialect}
        level = self.java_level()
        section.update({"build_evidence": self.build_evidence(), "modules": [m.to_json() for m in (self.layout.modules if self.layout else ())],
                        "module": self.module.path if self.module is not None else ".", "java_release": level["java_release"],
                        "java_release_source": level["java_release_source"], "runtime_image": level["runtime_image"]})
        build_reason = self._build_reason()
        unsupported = forms.scope_reasons(None if build_reason else self.build_system, dialect)   # G-I1·G-I2 — 범위·문구 정본은 forms
        if build_reason:
            unsupported.insert(0, forms.check_reason(build_reason))     # no build file (D10) — "unknown build" 문구 대신
        if url and not is_standard_jdbc_url(url):
            unsupported.append(forms.check_reason("dialect_unsupported: non-standard JDBC URL %s (supported form: jdbc:<db>://host[:port]/<db>)"
                                                  % _redact_jdbc(url)))
        if self.layout_error:
            unsupported.append(forms.check_reason(self.layout_error))
        if level["reason"]:
            unsupported.append(forms.check_reason(level["reason"]))      # java_level_unknown:/java_level_unsupported: (§6.1, fail closed)
        tool_reason = _toolchain.build_tool_reason(self.build_system, level["java_release"], self.opts.tool_java_home)
        if tool_reason:
            unsupported.append(forms.check_reason(tool_reason))          # Ant·Eclipse 도구 JDK < max(17, release) (§6.4, Task 20 — 실행기와 같은 사유)
        if unsupported:
            section["unsupported"] = unsupported           # 레시피·classpath 판정(mvn 실행)을 하지 않는다
            return section
        kw = {"resolve": self.resolve_classpath}
        if self.cp_runner is not None:
            kw["runner"] = self.cp_runner
        bcp = self.build_classpath()
        if self.module is None:
            jar = find_app_jar(self.root)
        else:
            hint = Path(bcp.app_artifact).parent.as_posix() if bcp is not None and bcp.app_artifact and bcp.strategy != "classes_dir" else None
            jar = find_app_jar(self.root, module=self.module, artifact_dir=hint)
        bcls = (self.build_info or {}).get("adapter")
        if bcls is not None and bcls.id in ("gradle", "ant", "eclipse") and self.resolve_classpath and self.module is not None:
            kw.update(build_adapter=bcls(), build_module=self.module, build_opts=self.opts)    # Task 17: Gradle bbtgCopyRuntimeLibs / Task 19·20: Ant·Eclipse 순서 보존 lib 복사(Eclipse 는 클래스 없으면 컴파일)
        try:
            cp = adapter.classpath_strategy(project, jar, **kw)
        except BuildUnsupported as exc:                      # gradle jar ambiguous / gradle not found — 레시피 없이 사유만
            section["unsupported"] = [forms.check_reason(str(exc))]
            return section
        section.update(cp.to_json())
        if bcp is not None and bcp.strategy == "classes_dir":
            section["strategy"] = "classes_dir"              # Ant <jar> 없는 대상(클래스 디렉터리 산출물) — 빌드 어댑터 예측이 정본
        if section.get("strategy") in ("copy_dependencies", "classes_dir") and bcp is not None and bcp.lib_dir:
            section["lib_dir"] = bcp.lib_dir                 # R-22: 모듈 접두 포함(모듈 "." Maven 은 target/bbtg-lib 그대로)
        section["app_artifact"] = self.predicted_app_artifact()
        if self.resolve_classpath and self.build_system == "gradle" and self._submodule() and bcls is not None:
            try:                                             # 4d Task 23: 빌드가 만든 실제 jar(루트 subprojects{} version 반영) — R-21 정적 예측 `<name>.jar` 는 버전을 모른다
                section["app_artifact"] = bcls()._select_jar(self.root, self.module)
            except (BuildUnsupported, BuildFailed) as exc:   # jar 없음/모호 — 정적 예측을 두고 경고 (레시피 COPY 가 실패하면 빌드 단계가 드러낸다)
                self.module_warnings.append("app_artifact_unresolved: %s" % exc)
        if (self.resolve_classpath and self._submodule() and not section.get("jar") and section.get("strategy") == "copy_dependencies" and section.get("app_artifact")
                and (self.root / section["app_artifact"]).is_file()):
            section["jar"] = section["app_artifact"]         # 4d Task 23: 하위 모듈 — 이 실행이 패키징한 jar(프로브 artifact_sha256·jar_digest 의 기준, 이전에는 None 이라 프로브가 막혔다)
        cron_libs = agent_plan.cron_lib_versions(self._classpath_jars(section.get("jar"), section.get("lib_dir")))   # 4c spec §5.4 — 게이트는 탐지 결과가 아니라 jar 존재 (F-I7)
        if cron_libs:
            section["cron_libs"] = cron_libs
        section.update({"container_db": {"url": container_url(url),
                                         "user": db.get("username") or roles.get("db_user") or qds.get("user") or DEFAULT_DB_USER,
                                         "password": db.get("password") or roles.get("db_password") or qds.get("password") or DEFAULT_DB_PASSWORD},
                        "wiremock_url": "http://wiremock:8080", "entrypoint": compose_entrypoint_for(adapter, cp, section, bcp)})
        return section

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
        out = {}
        for src_root in self.source_dirs():
            if not src_root.is_dir():
                continue
            for p in sorted(src_root.rglob("*.java")):
                try:
                    key = str(p.relative_to(self.root))
                except ValueError:
                    key = str(p)
                out.setdefault(key, self._read_safe(p))
        return out

    def detect_quartz(self, sources: dict) -> dict:
        present = self._has("spring-boot-starter-quartz") or self._has("org.quartz-scheduler")
        if not present:
            return {"present": False}
        all_src = "\n".join(sources.values())
        separate = "@QuartzDataSource" in all_src or any(
            "SchedulerFactoryBeanCustomizer" in s and "setDataSource" in s for s in sources.values())
        db_type = (self.detect_database().get("type") or "mysql")
        runtime = self.nonboot()[2]
        if runtime is not None:                       # 비 Boot: spring.quartz.* 는 없다 — quartz.properties·스케줄러 팩토리 빈 설정을 본다 (spec §6.2)
            nb = self.nonboot_quartz(runtime)
            return {"present": True, "job_store_type": nb["job_store"], "table_prefix": nb["table_prefixes"][0],
                    "clustered": nb["clustered"], "datasource": "primary", "ddl_resource": _quartz_ddl_resource(db_type),
                    **({"table_prefixes": nb["table_prefixes"]} if len(nb["table_prefixes"]) > 1 else {})}
        prefix = "spring.quartz.properties.org.quartz.jobStore."
        job_store = (self._config_get("spring.quartz.job-store-type") or "memory").lower()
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

    _LISTENER_RE = re.compile(r"@(?:KafkaListener|RabbitListener)\b")

    def detect_listener(self, brokers: list, db: dict, sources: dict, launcher_class: str):
        """Kafka/RabbitMQ 브로커 compose 블록과 listener 서비스 레시피. 지원 브로커가 없으면 (None, None)."""
        broker = {}
        for b in brokers:
            if b["type"] in ("kafka", "rabbitmq"):
                broker[b["type"]] = list(b["app_config_keys"])
        if not broker:
            return None, None
        present = any(self._LISTENER_RE.search(text) for text in sources.values())
        services = {}
        blocks = render_broker_blocks(broker, self.host_ports)
        for name in ("kafka", "rabbitmq"):
            if name in broker:
                start = blocks.index("  %s:\n" % name)
                nxt = [blocks.index("  %s:\n" % other) for other in ("kafka", "rabbitmq") if other != name and other in broker and blocks.index("  %s:\n" % other) > start]
                services[name] = blocks[start:(min(nxt) if nxt else len(blocks))]
        warnings = []
        recipes = {}
        db_type = db.get("type")
        if present and db_type in ("mysql", "mariadb", "postgresql"):
            url = db.get("url") or ""
            name = re.search(r"jdbc:\w+://[^/]+/(\w+)", url)
            args = (db_type, launcher_class, name.group(1) if name else "appdb", db.get("username") or "app_user", db.get("password") or "app_pass")
            services.update(render_listener_blocks(*args, broker))
            recipes["compose_listener"] = render_compose_listener(*args, broker, self.host_ports)
            if db_type == "postgresql":
                warnings.append("PostgreSQL — isolated_instance 미지원(listener-isolated 생략)")
        elif present:
            warnings.append("listener 서비스 레시피는 MySQL/MariaDB/PostgreSQL 만 생성 — %s 는 사용자가 채운다" % (db_type or "unknown"))
        listener = {"present": present, "brokers": [t for t in ("kafka", "rabbitmq") if t in broker],
                    "launcher_class": launcher_class, "compose_services": [n for n in ("listener", "listener-isolated") if n in services]}
        if warnings:
            listener["warnings"] = warnings
        return listener, {"services": services, "recipes": recipes, "broker": broker}

    def _load_dbjob_detect(self):
        """inspect-batch/detect_dbjob.py (build_version·boot_major) 를 경로로 로드한다 — 재구현 금지. 없으면 None."""
        path = Path(__file__).resolve().parent.parent / "inspect-batch" / "detect_dbjob.py"
        if not path.exists():
            return None
        import importlib.util
        if "ib_detect_dbjob" not in sys.modules:
            spec = importlib.util.spec_from_file_location("ib_detect_dbjob", path)
            mod = importlib.util.module_from_spec(spec)
            sys.modules["ib_detect_dbjob"] = mod
            spec.loader.exec_module(mod)
        return sys.modules["ib_detect_dbjob"]

    @staticmethod
    def _datasource_separate(adapter_cls, props, sources: dict) -> bool:
        """어댑터 신호(prop_keys.datasource 지정, 커스터마이저의 DataSource 재정의)로 별도 DataSource 사용 여부."""
        key = (adapter_cls.prop_keys or {}).get("datasource")
        if key and props.has(key):
            return True
        signals = adapter_cls.signals or {}
        customizer, method = signals.get("customizer"), signals.get("customizer_datasource")
        if customizer and method:
            rx = re.compile(r"\b%s\s*\(" % re.escape(method))
            return any(customizer in text and rx.search(text) for text in sources.values())
        return False

    def detect_dbjob(self, db: dict):
        """DB 저장 잡 라이브러리(어댑터 registry signals) 탐지 → (dbjob 섹션, compose 조각). 신호가 없으면 (None, None).

        compose = {"services": {이름: YAML}, "recipes": {...}, "extra_ddl_files": [...]}. 버전별 사실은 어댑터에만 있다."""
        from common_lib import spring_props
        from common_lib.dbjob_adapters import registry
        sources = self._java_sources()
        detect_mod = self._load_dbjob_detect()
        major = detect_mod.boot_major(self.build_content) if detect_mod else None
        props = spring_props.resolve(self.root)
        by_lib = {}
        for cls in registry.ADAPTERS:
            by_lib.setdefault(cls.lib, []).append(cls)
        libs, warnings, chosen, detected = [], [], [], False
        for lib, classes in by_lib.items():
            artifacts = [a for cls in classes for a in cls.artifacts]
            prefixes = [p for cls in classes for p in (cls.signals or {}).get("imports", [])]
            in_build = any(re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(a.partition(":")[2]), self.build_content) for a in artifacts)
            in_source = any(re.search(r"(?m)^\s*import\s+(?:static\s+)?%s" % re.escape(p), text) for p in prefixes for text in sources.values())
            if not (in_build or in_source):
                continue
            version = detect_mod.build_version(self.build_content, self.root, artifacts) if detect_mod else None
            detected = True
            sel = registry.select(lib, version, major)
            warnings.extend(sel["generation_reasons"] + sel["warnings"])
            adapter = registry.by_id(sel["adapter"]) if sel["adapter"] else None
            if adapter is None:
                warnings.append("unsupported_version: %s 등록 어댑터 없음 (버전 %s)" % (lib, version or "미확인"))
                continue
            libs.append({"lib": lib, "version": version, "adapter": adapter.id})
            chosen.append(adapter)
        if not detected:
            return None, None
        db_type = db.get("type")
        if not libs:
            return ({"present": True, "libs": [], "ddl": {"strategy": "unknown", "file": None, "files": [], "per_lib": {}},
                     "datasource_separate": False, "compose_services": [], "launcher_class": None, "warnings": warnings},
                    {"services": {}, "recipes": {}, "extra_ddl_files": []})
        results, scan_warnings = _dbjob_ddl_results(self.root, db_type, [c.id for c in chosen], *self.migration_roots())
        warnings.extend(scan_warnings)
        per_lib = {lib: res["strategy"] for _c, lib, res in results}
        files = [dbjob_ddl_file_name(lib, db_type or "mysql") for _c, lib, res in results if res["strategy"] == "files" and res["rendered"]]
        for strategy in ("files", "unknown", "app_migration", "library_auto"):
            if strategy in per_lib.values():
                overall = strategy
                break
        else:
            overall = "unknown"
        if "unknown" in per_lib.values():
            warnings.append("DDL 렌더 불가(%s) — 방언 %s 미지원 또는 잘못된 테이블 이름" % (
                ", ".join(l for l, st in per_lib.items() if st == "unknown"), db_type or "unknown"))
        separate = any(self._datasource_separate(c, props, sources) for c in chosen)
        if separate:
            warnings.append("별도 DataSource 사용 — 테스트별 스키마 격리(isolated_instance) 불가, 공유 SUT 만")
        _, ds_mod = self._load_inspect_modules()
        boot_version = ds_mod._boot_version(self.build_content) if ds_mod is not None else "unknown"
        launcher_class = scheduled_launcher_class(boot_version)
        services, recipes = {}, {}
        if db_type in ("mysql", "mariadb", "postgresql"):
            name = re.search(r"jdbc:\w+://[^/]+/(\w+)", db.get("url") or "")
            args = (db_type, launcher_class, name.group(1) if name else "appdb", db.get("username") or "app_user", db.get("password") or "app_pass")
            services.update(render_dbjob_blocks(*args))
            recipes["compose_dbjob"] = render_compose_dbjob(*args)
            if db_type == "postgresql":
                warnings.append("PostgreSQL — isolated_instance 미지원(dbjob-isolated 생략)")
        else:
            warnings.append("dbjob 서비스 레시피는 MySQL/MariaDB/PostgreSQL 만 생성 — %s 는 사용자가 채운다" % (db_type or "unknown"))
        section = {"present": True, "libs": libs,
                   "ddl": {"strategy": overall, "file": ("docker/init-db/" + files[0]) if files else None,
                           "files": ["docker/init-db/" + f for f in files], "per_lib": per_lib},
                   "datasource_separate": separate, "compose_services": [n for n in ("dbjob", "dbjob-isolated") if n in services],
                   "launcher_class": launcher_class}
        if warnings:
            section["warnings"] = warnings
        return section, {"services": services, "recipes": recipes, "extra_ddl_files": section["ddl"]["files"]}

    def detect_scheduling(self, db: dict, batch=None, broker=None):
        """스케줄 관련 섹션 묶음. 스케줄 신호가 전혀 없으면 None (1차 산출물을 바꾸지 않는다)."""
        sources = self._java_sources()
        classes, rows, warnings = [], [], []
        _detect_mod, ds_mod = self._load_inspect_modules()
        for src_root in (d for d in self.source_dirs() if d.is_dir()):
            if ds_mod is None:
                break
            from common_lib.source_parser import JavaParser
            rows += ds_mod.scan_scheduled(src_root, JavaParser(), root=self.root)
            classes += ds_mod._index(src_root, JavaParser())
        enabled = any("@EnableScheduling" in s for s in sources.values())
        quartz = self.detect_quartz(sources)
        shedlock = self.detect_shedlock(ds_mod, classes)
        resident = self.nonboot_resident()
        if not (enabled or rows or quartz["present"] or shedlock["present"] or resident):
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
        # @Scheduled 가 JobLauncher 로 Spring Batch Job 을 돌리면 테스트 스키마에도 BATCH_* 메타 테이블이 필요하다 (1차 batch.schema_init 신호 재사용)
        if (batch or {}).get("present") and ((batch.get("schema_init") or {}).get("provision_required")):
            ddl_files.append("docker/init-db/01-spring-batch-schema.sql")
            warnings.append("Spring Batch 메타 스키마 provisioning 필요 — docker/init-db/01-spring-batch-schema.sql 을 Pre-Step 에서 추출해 두세요 "
                            "(테스트 스키마마다 적용; @Scheduled 가 JobLauncher 로 Job 을 실행하면 BATCH_* 테이블이 없을 때 실패)")
        if shedlock["present"]:
            ddl_files.append("docker/init-db/02-shedlock.sql")
        if jdbc_quartz and not quartz_app_created:
            ddl_files.append("docker/init-db/03-quartz-%s.sql" % (db_type or "mysql"))
        if len(quartz.get("table_prefixes") or []) > 1:
            warnings.append("비 Boot Quartz tablePrefix 가 여럿(%s) — 03-quartz DDL 은 %s 로만 만든다. 나머지는 사용자가 추가하세요"
                            % (", ".join(quartz["table_prefixes"]), quartz["table_prefix"]))
        boot_version = ds_mod._boot_version(self.build_content) if ds_mod is not None else "unknown"
        if self.nonboot()[2] is not None:
            # 비 Boot(spec §6.2): scheduled 서비스는 analyze 가 runtime 섹션과 함께 recipes.compose_scheduled_plain 으로 렌더링한다.
            # scheduled-inject(PropertiesLauncher)·Boot 레시피는 만들지 않는다 — 상주형이 없으면 scheduled 서비스도 없다.
            scheduled = {"service": "scheduled" if resident else None, "inject_service": None, "launcher_class": None,
                         "boot_version": boot_version, "loader_path": None,
                         "compose_services": ["scheduled"] if resident else [], "warnings": list(warnings)}
            return {
                "scheduling": {"enabled": enabled, "entry_points": len(rows)},
                "quartz": quartz, "shedlock": shedlock, "datasources": datasources,
                "isolation": {"db_per_test": db_per_test_section(supported, reason, ddl_strategy, ddl_files)},
                "scheduled": scheduled, "recipes": {},
            }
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
                db.get("username") or "app_user", db.get("password") or "app_pass",
                broker=broker, host_ports=self.host_ports)
        else:
            scheduled["warnings"].append("compose 레시피는 MySQL/MariaDB 만 생성 — %s 는 사용자가 채운다(lock 모드)" % (db_type or "unknown"))
        return {
            "scheduling": {"enabled": enabled, "entry_points": len(rows)},
            "quartz": quartz, "shedlock": shedlock, "datasources": datasources,
            "isolation": {"db_per_test": db_per_test_section(supported, reason, ddl_strategy, ddl_files)},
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
        broker = {b["type"]: list(b["app_config_keys"]) for b in brokers if b["type"] in ("kafka", "rabbitmq")} or None
        sched = self.detect_scheduling(db, batch, broker)
        _, ds_mod = self._load_inspect_modules()
        boot_version = ds_mod._boot_version(self.build_content) if ds_mod is not None else "unknown"
        listener, listener_recipe = self.detect_listener(brokers, db, self._java_sources(), scheduled_launcher_class(boot_version))
        dbjob, dbjob_recipe = self.detect_dbjob(db)
        dbjob_isolation = self._merge_dbjob_isolation(db, sched, dbjob, dbjob_recipe)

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
                # 4d (R-18·R-F10): java_version 문자열은 HTTP 소비자 호환으로 두고 정수 정규화·런타임 이미지를 더한다
                **{k: v for k, v in self.java_level().items() if k in PROJECT_FIELDS_4D},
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
        if listener is not None:
            # 지원 브로커(Kafka/RabbitMQ)가 있을 때만 새 키를 넣는다 — 브로커 없는 프로젝트의 산출물은 불변
            result["listener"] = listener
            result["compose_recipe"] = {"services": listener_recipe["services"]}
            result["docker_compose"]["services"].extend(listener["compose_services"])
        if sched is not None:
            # 스케줄 신호가 있을 때만 새 키를 넣는다 — 1차(배치) 산출물은 바이트 단위로 불변
            recipes = sched.pop("recipes")
            keys = list(result)
            cut = keys.index("wiremock_ports")
            result = {**{k: result[k] for k in keys[:cut]}, **sched, **{k: result[k] for k in keys[cut:]}}
            services = result["docker_compose"]["services"]
            services.extend(sched["scheduled"]["compose_services"])
            if sched["scheduled"]["inject_service"]:
                result["docker_compose"]["note"] += (
                    " 스케줄 진입점이 있으므로 recipes.compose_scheduled 의 scheduled/scheduled-inject 서비스"
                    "(profiles: [scheduled], 장기 실행·restart no)와 db --default-time-zone=+00:00 을 반영한다.")
            elif sched["scheduled"]["compose_services"]:
                result["docker_compose"]["note"] += (
                    " 비 Boot 상주형 진입점이 있으므로 recipes.compose_scheduled_plain 의 scheduled 서비스"
                    "(profiles: [scheduled], bbtg-sandbox 만, restart no)를 반영한다. scheduled-inject 는 없다.")
            if recipes:
                result["recipes"] = recipes
        if listener is not None and listener_recipe["recipes"]:
            result.setdefault("recipes", {}).update(listener_recipe["recipes"])
        if dbjob is not None:
            # DB 저장 잡 라이브러리 신호가 있을 때만 새 키를 넣는다 — 1·2·3a 산출물은 바이트 단위로 불변
            result["dbjob"] = dbjob
            result.setdefault("compose_recipe", {"services": {}})["services"].update(dbjob_recipe["services"])
            result["docker_compose"]["services"].extend(dbjob["compose_services"])
            if dbjob_recipe["recipes"]:
                result.setdefault("recipes", {}).update(dbjob_recipe["recipes"])
            if dbjob_isolation is not None:
                result["isolation"] = dbjob_isolation
        runtime = self.detect_runtime(db)          # 게이트: forms.nonboot_signals_present (spec §6.2) — Boot 는 None
        if self._cron_warnings:                # 탐지기 실패 흔적 — 없으면 키를 만들지 않는다(골든 불변)
            result["analysis_meta"]["warnings"] = list(self._cron_warnings)
        batch_present = bool((result.get("batch") or {}).get("present"))
        if runtime is not None:          # 비 Boot 앱에만 새 키 — Boot 산출물은 바이트 단위로 불변 (REQ-526c)
            result["runtime"] = runtime
            if batch_present:
                result["batch"].setdefault("schema_init", {})["provision_required"] = True   # 비 Boot 는 메타 스키마 자동 초기화가 없다 (spec §6.2)
        resident = runtime is not None and self.nonboot_resident()
        one_shot = runtime is not None and self.nonboot_one_shot()
        services = (["batch"] if runtime is not None and (batch_present or one_shot) else []) + (["scheduled"] if resident else [])
        aliases = []
        if resident:
            # 4b 상주형만 새 키 — F2 만 있는 4a 앱의 runtime 은 바꾸지 않는다(4a 골든). 없으면 소비자는 ["batch"] 로 본다.
            hosts = config_sources.external_hosts(config_sources.scan(self.nonboot()[0]))
            aliases = config_sources.wiremock_aliases(hosts)
            runtime["services"] = services
            runtime["wiremock_aliases"] = aliases
        elif one_shot and not batch_present:
            runtime["services"] = services           # 1회 실행형만 있는 앱 — F2 전용 4a 앱의 runtime 은 바꾸지 않는다
        if runtime is not None and not runtime.get("unsupported") and services:     # 범위 밖이면 비 Boot 레시피를 만들지 않는다 (G-I1·G-I2·후속 7)
            name = re.search(r"jdbc:\w+://[^/]+/(\w+)", runtime["container_db"]["url"] or "")
            head = _compose_head(db.get("type") or "mysql", "", name.group(1) if name else "appdb",
                                 runtime["container_db"]["user"], runtime["container_db"]["password"])
            compose = render_plain.render_compose(head, runtime["entrypoint"], services=tuple(services), aliases=aliases)
            dockerfile = render_plain.render_dockerfile(runtime, result["project"]["artifact_file"])
            recipes = result.setdefault("recipes", {})
            for svc in services:
                recipes["compose_%s_plain" % svc] = compose
                recipes["dockerfile_%s_plain" % svc] = dockerfile
        return result

    def _merge_dbjob_isolation(self, db, sched, dbjob, dbjob_recipe):
        """spec §6.7: isolation.db_per_test.ddl_files 에 업무 DDL 과 04-<lib>-<db>.sql 을 넣는다.
        2차 스케줄 섹션이 있으면 그 db_per_test 에 덧붙이고(None 반환), 없으면 새 isolation 섹션을 돌려준다."""
        if dbjob is None:
            return None
        extra = dbjob_recipe["extra_ddl_files"]
        separate = dbjob["datasource_separate"]
        reasons = []
        if separate:
            reasons.append("DbScheduler/JobRunr 가 별도 DataSource 사용 — 스키마 URL 오버라이드가 미치지 않음")
        unknown = [lib for lib, st in dbjob["ddl"]["per_lib"].items() if st == "unknown"]
        if unknown or not dbjob["libs"]:
            reasons.append("DDL 렌더 불가(%s) — 테스트 스키마에 인프라 테이블을 만들 수 없음" % (", ".join(unknown) or "어댑터 없음"))
        reason = "; ".join(reasons)
        ddl_reason = "; ".join(r for r in reasons if r.startswith("DDL"))
        if sched is not None:
            section = sched["isolation"]["db_per_test"]
            section["ddl_files"] += [f for f in extra if f not in section["ddl_files"]]
            if reasons and section["supported"]:
                section["supported"], section["reason"] = False, reason
            elif reasons:
                section["reason"] = "; ".join(x for x in (section["reason"], reason) if x)
            return None
        deps = {"flyway-core": self._has("flyway-core"), "liquibase-core": self._has("liquibase-core")}
        custom_init = any("DataSourceInitializer" in s for s in self._java_sources().values())
        ddl_strategy = compute_ddl_strategy(deps, self.props_flat, custom_init=custom_init)
        supported, why = db_per_test_support(db.get("type"), not separate)
        if ddl_reason:
            supported, why = False, "; ".join(x for x in (why, ddl_reason) if x)
        if ddl_strategy is None:
            supported = False
            why = "; ".join(x for x in (why, "초기화 전략 판정 불가 — DataSourceInitializer 커스텀 초기화 코드") if x)
        ddl_files = (["docker/init-db/00-init-schema.sql"] if ddl_strategy == "files" else []) + list(extra)
        return {"db_per_test": db_per_test_section(supported, why, ddl_strategy, ddl_files)}

    def _detect_base_package(self) -> str:
        """src/main/java 하위의 최상위 패키지 경로 탐지."""
        java_roots = [d for d in self.source_dirs() if d.is_dir()]
        if not java_roots:
            return None
        # Find first .java file and extract package
        for jf in (f for java_root in java_roots for f in java_root.rglob("*.java")):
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


def save_runtime(result: dict, project_root: Path):
    """비 Boot 앱이면 runtime.json (run-batch-job·inspect-batch 가 읽는다). 경로 상수 정본은 runtime_adapters.base."""
    path = project_root / RUNTIME_JSON
    if "runtime" not in result:
        path.unlink(missing_ok=True)       # 앱이 Boot 로 바뀌었거나 배치가 없어졌으면 이전 비 Boot runtime.json 이 이후 실행을 이끌지 않게 한다
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    data = dict(result["runtime"])                   # 분석 결과(골든 비교 대상)는 바꾸지 않고 파일에만 더한다
    jar = data.get("jar")
    digest = jar_content_digest(project_root / jar) if jar else None
    if digest:                                       # 4b: run-scheduled-job 비 Boot 사전 검사가 지금 jar 와 비교한다(stale jar 거부, spec §10)
        data["jar_digest"] = digest
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    print("[Runtime saved] %s" % path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Detect test environment requirements")
    parser.add_argument("--path", required=True, help="Project root path")
    parser.add_argument("--write-ddl", metavar="DIR", help="02-shedlock.sql 과 (jdbc job store) 03-quartz-<db>.sql, (db-scheduler) 04-dbscheduler-<db>.sql 을 DIR 에 쓴다")
    parser.add_argument("--quartz-version", help="quartz jar 버전 고정(미지정 시 빌드 파일에서 해석, 실패하면 최신 jar)")
    parser.add_argument("--kafka-host-port", type=int, default=DEFAULT_KAFKA_HOST_PORT, help="Kafka EXTERNAL 호스트 포트 (기본 19092)")
    parser.add_argument("--rabbit-host-port", type=int, default=DEFAULT_RABBIT_HOST_PORT, help="RabbitMQ AMQP 호스트 포트 (기본 5673)")
    parser.add_argument("--rabbit-mgmt-host-port", type=int, default=DEFAULT_RABBIT_MGMT_HOST_PORT, help="RabbitMQ management 호스트 포트 (기본 15673)")
    parser.add_argument("--resolve-classpath", action="store_true", help="비 Boot 앱: 빌드된 jar 로 실행 jar 판정 + 런타임 의존 복사 폴백 (먼저 빌드 도구로 패키징)")
    build_cli.add_build_args(parser)                 # 4d §10.1 공통 인자 (--build·--module·--java-release·--boot-major … ·--layout)
    args = parser.parse_args()

    root = Path(args.path).resolve()
    if not root.is_dir():
        print(json.dumps({"error": f"Invalid path: {args.path}"}))
        sys.exit(1)

    try:
        _layout = build_cli.layout_from_args(root, args) if args.layout else None     # prepare-test-env 는 자기 산출 runtime.json 을 자동으로 읽지 않는다
    except ValueError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(2)
    detector = TestEnvDetector(root, args.kafka_host_port, args.rabbit_host_port, args.rabbit_mgmt_host_port, resolve_classpath=args.resolve_classpath,
                               build_opts=build_cli.build_options(args), layout=_layout)
    try:
        result = detector.analyze()
    except (ClasspathError, BuildFailed, render_plain.SandboxError, ModuleSelectionError) as exc:          # copy-dependencies 실패·샌드박스 렌더링 불가 → 비 Boot 서비스를 만들지 않는다 (spec §7.3·§11)
        print("ERROR: %s" % exc, file=sys.stderr)
        sys.exit(2)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    save_artifact(result, root)
    save_runtime(result, root)
    _nb_ddl = write_nonboot_ddl(result, root, force=bool(args.write_ddl))
    for _p in _nb_ddl["written"]:
        print("[ddl written] %s" % _p)
    for _p in _nb_ddl.get("kept", []):
        print("[ddl kept] %s" % _p)
    for _w in _nb_ddl["warnings"]:
        print("[ddl warning] %s" % _w, file=sys.stderr)
    if args.resolve_classpath and (result.get("runtime") or {}).get("unsupported"):
        print("ERROR: %s" % "; ".join(result["runtime"]["unsupported"]), file=sys.stderr)
        sys.exit(2)
    if args.write_ddl:
        if "scheduled" not in result and "dbjob" not in result:
            print("[write-ddl] 스케줄/ShedLock/Quartz/DB 저장 잡 없음 — 쓸 DDL 없음", file=sys.stderr)
        if "scheduled" in result:
            ddl = write_sched_ddl(result, root, Path(args.write_ddl), args.quartz_version, marker="runtime" in result)
            for path in ddl["written"]:
                print("[ddl written] %s" % path)
            for warning in ddl["warnings"]:
                print("[ddl warning] %s" % warning, file=sys.stderr)
        if "dbjob" in result:
            ddl = write_dbjob_ddl(result, root, Path(args.write_ddl), *detector.migration_roots())
            for path in ddl["written"]:
                print("[ddl written] %s" % path)
            for warning in ddl["warnings"]:
                print("[ddl warning] %s" % warning, file=sys.stderr)
