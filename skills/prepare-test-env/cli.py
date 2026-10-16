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

        # Base package from source tree
        base_package = self._detect_base_package()

        return {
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
    args = parser.parse_args()

    root = Path(args.path).resolve()
    if not root.is_dir():
        print(json.dumps({"error": f"Invalid path: {args.path}"}))
        sys.exit(1)

    detector = TestEnvDetector(root)
    result = detector.analyze()
    print(json.dumps(result, indent=2, ensure_ascii=False))
    save_artifact(result, root)
