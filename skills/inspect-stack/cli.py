from __future__ import annotations

import argparse
import json
import logging
import re
import sys
import time
from pathlib import Path

logging.basicConfig(level=logging.ERROR, format='%(message)s')
logger = logging.getLogger("inspect-stack")


def _detect_gradle_java_version(build_content: str) -> str:
    """Gradle 빌드 스크립트에서 Java 버전을 탐지한다 (Groovy DSL + Kotlin DSL).

    S6: `sourceCompatibility`만 보던 탓에 toolchain 선언
    (`java { toolchain { languageVersion = JavaLanguageVersion.of(23) } }`)이 unknown이었다.
    탐지 순서는 toolchain > release > sourceCompatibility/targetCompatibility.
    """
    if not build_content:
        return "unknown"

    patterns = [
        r"JavaLanguageVersion\.of\s*\(\s*['\"]?(\d+)['\"]?\s*\)",
        r"jvmToolchain\s*\(\s*['\"]?(\d+)['\"]?\s*\)",
        r"release\s*(?:\.set\s*\(|=)\s*['\"]?(\d+)['\"]?",
        r"(?:source|target)Compatibility\s*=\s*JavaVersion\.VERSION_(\d+(?:_\d+)?)",
        r"(?:source|target)Compatibility\s*=\s*['\"]?([0-9.]+)['\"]?",
        r"JavaVersion\.toVersion\s*\(\s*['\"]?([0-9.]+)['\"]?\s*\)",
    ]
    for pat in patterns:
        m = re.search(pat, build_content)
        if m:
            return m.group(1).replace("_", ".")
    return "unknown"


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

# ── 호환성 매트릭스 (from girihan, testcontainers 제외) ──────
COMPAT_MATRIX = {
    "17+": {
        "junit": "5.10.2",
        "rest_assured": "5.4.0",
        "wiremock": {
            "group": "org.wiremock",
            "artifact": "wiremock-standalone",
            "version": "3.5.4",
        },
        "logback": "1.2.13",
        "surefire": "3.2.5",
    },
    "11": {
        "junit": "5.10.2",
        "rest_assured": "5.4.0",
        "wiremock": {
            "group": "com.github.tomakehurst",
            "artifact": "wiremock-jre8-standalone",
            "version": "2.35.2",
        },
        "logback": "1.2.13",
        "surefire": "3.2.5",
    },
}

# ── DB 드라이버 기본값 (from girihan) ────────────────────────
DB_DRIVER_DEFAULTS = {
    "mysql": {
        "group": "com.mysql",
        "artifact": "mysql-connector-j",
        "version": "8.3.0",
        "driver_class": "com.mysql.cj.jdbc.Driver",
    },
    "mariadb": {
        "group": "org.mariadb.jdbc",
        "artifact": "mariadb-java-client",
        "version": "3.3.3",
        "driver_class": "org.mariadb.jdbc.Driver",
    },
    "postgresql": {
        "group": "org.postgresql",
        "artifact": "postgresql",
        "version": "42.7.3",
        "driver_class": "org.postgresql.Driver",
    },
    "oracle": {
        "group": "com.oracle.database.jdbc",
        "artifact": "ojdbc11",
        "version": "23.3.0.23.09",
        "driver_class": "oracle.jdbc.OracleDriver",
    },
    "h2": {
        "group": "com.h2database",
        "artifact": "h2",
        "version": "2.2.224",
        "driver_class": "org.h2.Driver",
    },
}


class StackDetector:
    def __init__(self, project_root: Path):
        self.project_root = project_root
        self.scanned_files_count = 0
        self.build_system = "unknown"
        self.build_content = ""
        self.props_content = ""
        self.props_flat = {}  # application.yml/.properties → flat keys (중첩 YAML 지원)
        self.variables = {}

    def _remove_comments(self, text: str, is_xml: bool) -> str:
        if is_xml:
            return re.sub(r'<!--.*?-->', '', text, flags=re.DOTALL)
        else:
            text = re.sub(r'//.*', '', text)
            return re.sub(r'/\*.*?\*/', '', text, flags=re.DOTALL)

    def load_build_files(self):
        if (self.project_root / "build.gradle").exists() or (self.project_root / "build.gradle.kts").exists():
            self.build_system = "gradle"
        elif (self.project_root / "pom.xml").exists():
            self.build_system = "maven"

        build_patterns = ["build.gradle", "build.gradle.kts"] if self.build_system == "gradle" else ["pom.xml"]
        for pattern in build_patterns:
            # 루트 빌드 파일 직접 읽기
            root_build = self.project_root / pattern
            if root_build.exists():
                try:
                    content = root_build.read_text(encoding='utf-8', errors='ignore')
                    content = self._remove_comments(content, is_xml=(self.build_system == "maven"))
                    self.build_content += content + "\n"
                    self.scanned_files_count += 1
                except Exception:
                    pass

            # 서브모듈 빌드 파일 탐색 (루트 제외)
            for build_file in self.project_root.rglob(pattern):
                if build_file == root_build:
                    continue
                if any(x in str(build_file) for x in ['.gradle', 'build', 'target', 'node_modules', '.git']):
                    continue
                try:
                    content = build_file.read_text(encoding='utf-8', errors='ignore')
                    content = self._remove_comments(content, is_xml=(self.build_system == "maven"))
                    self.build_content += content + "\n"
                    self.scanned_files_count += 1
                except Exception:
                    pass

        app_files = []
        for prop_file in self.project_root.rglob("application*.*"):
            if prop_file.suffix in ['.yml', '.yaml', '.properties']:
                rel = str(prop_file.relative_to(self.project_root))
                if any(x in rel for x in ['.gradle', 'build', 'target', 'node_modules', '.git']):
                    continue
                app_files.append(prop_file)
        # 기본 프로파일(application.yml 등)을 프로파일별 파일보다 우선 병합
        app_files.sort(key=lambda p: (0 if p.stem == "application" else 1, str(p)))
        for prop_file in app_files:
            try:
                self.props_content += prop_file.read_text(encoding='utf-8', errors='ignore') + "\n"
                self.scanned_files_count += 1
            except Exception:
                continue
            for k, v in _parse_spring_config_file(prop_file).items():
                self.props_flat.setdefault(k, v)

        self._extract_variables()
        self.project_name = self._detect_project_name()

    def _detect_project_name(self) -> str:
        name = None
        if self.build_system == "maven":
            # Read root pom.xml directly to avoid matching parent's artifactId
            pom_path = self.project_root / "pom.xml"
            if pom_path.exists():
                try:
                    pom_text = pom_path.read_text(encoding='utf-8', errors='ignore')
                    pom_text = self._remove_comments(pom_text, is_xml=True)
                    # Remove <parent>...</parent> block first
                    pom_no_parent = re.sub(r'<parent>.*?</parent>', '', pom_text, flags=re.DOTALL)
                    match = re.search(r"<artifactId>\s*([^<]+?)\s*</artifactId>", pom_no_parent)
                    if match:
                        name = match.group(1)
                except Exception:
                    pass
            if not name:
                match = re.search(r"<name>([^<]+)</name>", self.build_content)
                if match:
                    name = match.group(1)
        elif self.build_system == "gradle":
            settings_file = self.project_root / "settings.gradle"
            if not settings_file.exists():
                settings_file = self.project_root / "settings.gradle.kts"
            if settings_file.exists():
                try:
                    settings_content = settings_file.read_text(encoding='utf-8', errors='ignore')
                    settings_content = self._remove_comments(settings_content, is_xml=False)
                    match = re.search(r"rootProject\.name\s*=\s*['\"]([^'\"]+)['\"]", settings_content)
                    if match:
                        name = match.group(1)
                except Exception:
                    pass
            if not name:
                match = re.search(r"name\s*=\s*['\"]([^'\"]+)['\"]", self.build_content)
                if match:
                    name = match.group(1)
        return name if name else self.project_root.name

    def _extract_variables(self):
        if self.build_system == "gradle":
            matches = re.finditer(
                r"(?:ext\.)?([a-zA-Z0-9_]+Version|[a-zA-Z0-9_]+_version|[a-zA-Z0-9_]+)\s*=\s*['\"]([^'\"]+)['\"]",
                self.build_content)
            for m in matches:
                self.variables[m.group(1)] = m.group(2)
        elif self.build_system == "maven":
            props_block = re.search(r"<properties>(.*?)</properties>", self.build_content, re.DOTALL)
            if props_block:
                matches = re.finditer(r"<([^>]+)>([^<]+)</\1>", props_block.group(1))
                for m in matches:
                    self.variables[m.group(1)] = m.group(2)

    def _resolve_version(self, value: str) -> str:
        if not value:
            return "unknown"
        maven_match = re.search(r"\$\{([^}]+)\}", value)
        if maven_match and maven_match.group(1) in self.variables:
            return self.variables[maven_match.group(1)]
        if value in self.variables:
            return self.variables[value]
        if value.startswith("$"):
            var_name = value[1:]
            if var_name in self.variables:
                return self.variables[var_name]
        return value

    def detect_java_version(self) -> str:
        version = "unknown"
        if self.build_system == "gradle":
            # S6: toolchain(JavaLanguageVersion.of(N)) / Kotlin DSL도 인식해야 한다.
            version = _detect_gradle_java_version(self.build_content)
        elif self.build_system == "maven":
            match = re.search(r"<java[.\-]version>\s*([^<]+)\s*</java[.\-]version>", self.build_content)
            if match:
                version = match.group(1)
            else:
                match = re.search(r"<maven\.compiler\.(?:target|release)>\s*([^<]+)\s*</maven\.compiler\.(?:target|release)>", self.build_content)
                if match:
                    version = match.group(1)
                else:
                    match = re.search(r"<release>\s*\$\{java[.\-]version\}\s*</release>", self.build_content)
                    if match:
                        ver_match = re.search(r"<java[.\-]version>\s*([^<]+)\s*</java[.\-]version>", self.build_content)
                        if ver_match:
                            version = ver_match.group(1)
        return self._resolve_version(version)

    def detect_boot_version(self) -> str:
        version = "unknown"
        if self.build_system == "gradle":
            match = re.search(
                r"id\s*['\"]org\.springframework\.boot['\"]\s*version\s*['\"]([^'\"]+)['\"]", self.build_content)
            if match:
                version = match.group(1)
            else:
                match = re.search(
                    r"['\"]org\.springframework\.boot:spring-boot-gradle-plugin:([^'\"]+)['\"]", self.build_content)
                if match:
                    version = match.group(1)
        elif self.build_system == "maven":
            match = re.search(
                r"<artifactId>spring-boot-starter-parent</artifactId>\s*<version>([^<]+)</version>", self.build_content)
            if match:
                version = match.group(1)
            else:
                match = re.search(
                    r"<artifactId>spring-boot-dependencies</artifactId>\s*<version>([^<]+)</version>", self.build_content)
                if match:
                    version = match.group(1)
                else:
                    match = re.search(
                        r"<artifactId>spring-boot</artifactId>\s*<version>([^<]+)</version>", self.build_content)
                    if match:
                        version = match.group(1)
        return self._resolve_version(version)

    def detect_cloud_version(self) -> str:
        version = "unknown"
        if self.build_system == "gradle":
            match = re.search(
                r"['\"]org\.springframework\.cloud:spring-cloud-dependencies:([^'\"]+)['\"]", self.build_content)
            if match:
                version = match.group(1)
        elif self.build_system == "maven":
            match = re.search(
                r"<artifactId>spring-cloud-dependencies</artifactId>\s*<version>([^<]+)</version>", self.build_content)
            if match:
                version = match.group(1)
        return self._resolve_version(version)

    def detect_spring_core(self) -> str:
        """Improved legacy detection: spring-boot vs spring-framework.
        Also detects custom boot starters (e.g. wafful-boot-starter-web)."""
        boot_starter_pattern = r'boot-starter(?!.*configuration-processor)'
        if re.search(boot_starter_pattern, self.build_content):
            return "spring-boot"
        if "springframework" in self.build_content or "spring-webmvc" in self.build_content or "spring-context" in self.build_content:
            return "spring-framework"
        return "unknown"

    def has_dependency(self, keyword: str) -> bool:
        return keyword in self.build_content

    def _extract_db_driver_version(self, db_name: str) -> dict:
        """Extract exact DB driver version from pom.xml/build.gradle (from girihan).
        Falls back to DB_DRIVER_DEFAULTS if extraction fails."""
        default = DB_DRIVER_DEFAULTS.get(db_name)
        if not default:
            return None
        result = dict(default)
        result["source"] = "default"

        if self.build_system == "maven":
            artifact = default["artifact"]
            pattern = (
                r'<artifactId>\s*' + re.escape(artifact) + r'\s*</artifactId>'
                r'\s*<version>\s*([^<]+?)\s*</version>'
            )
            m = re.search(pattern, self.build_content, re.IGNORECASE)
            if m:
                resolved = self._resolve_version(m.group(1).strip())
                if resolved != "unknown":
                    result["version"] = resolved
                    result["source"] = "pom.xml"
        elif self.build_system == "gradle":
            artifact = default["artifact"]
            pattern = rf"['\"].*{re.escape(artifact)}:([^'\"]+)['\"]"
            m = re.search(pattern, self.build_content)
            if m:
                result["version"] = m.group(1).strip()
                result["source"] = "build.gradle"
        return result

    def _resolve_test_env_compat(self, java_version: str) -> dict:
        """Resolve test environment compatibility matrix based on Java version (from girihan)."""
        try:
            v = int(java_version)
        except (ValueError, TypeError):
            v = 17
        matrix = COMPAT_MATRIX["17+"] if v >= 17 else COMPAT_MATRIX["11"]
        return {
            "junit": matrix["junit"],
            "rest_assured": matrix["rest_assured"],
            "wiremock": dict(matrix["wiremock"]),
            "logback": matrix["logback"],
            "surefire": matrix["surefire"],
        }

    def detect_test_env(self) -> dict:
        """Detect test execution environment: server start command, infra, DB credentials, WireMock ports, context path."""
        test_env = {
            "server": {"start_cmd": None, "type": None, "url": None},
            "infrastructure": {"docker_compose": None, "services": []},
            "database": {"url": None, "username": None, "password": None, "driver_class_name": None},
            "wiremock_ports": [],
            "context_path": None,
        }

        # ── 1. Server start command (priority order) ──
        # 1-1. Custom scripts in scripts/ or project root
        script_patterns = ["start*.sh", "*tomcat*.sh", "*server*.sh", "*embedded*.sh"]
        script_dirs = [self.project_root / "scripts", self.project_root]
        found_script = None
        for d in script_dirs:
            if not d.is_dir():
                continue
            for pat in script_patterns:
                for f in d.glob(pat):
                    if f.is_file():
                        found_script = f
                        break
                if found_script:
                    break
            if found_script:
                break

        if found_script:
            rel = found_script.relative_to(self.project_root)
            test_env["server"]["start_cmd"] = f"bash {rel}"
            test_env["server"]["type"] = "custom-script"
        elif self.build_system == "maven" and (
                self.has_dependency("spring-boot-maven-plugin") or re.search(r'boot-starter', self.build_content)):
            # mvnw 래퍼가 있으면 래퍼, 없으면 mvn
            mvn_cmd = "./mvnw" if (self.project_root / "mvnw").is_file() else "mvn"
            test_env["server"]["start_cmd"] = f"{mvn_cmd} spring-boot:run"
            test_env["server"]["type"] = "spring-boot"
        elif self.build_system == "gradle" and (
                self.has_dependency("org.springframework.boot") or self.has_dependency("spring-boot-gradle-plugin")):
            # gradlew 래퍼가 있으면 래퍼, 없으면 gradle
            gradle_cmd = "./gradlew" if (self.project_root / "gradlew").is_file() else "gradle"
            test_env["server"]["start_cmd"] = f"{gradle_cmd} bootRun"
            test_env["server"]["type"] = "spring-boot"
        else:
            # WAR packaging without script
            packaging_match = re.search(r"<packaging>\s*(war|jar)\s*</packaging>", self.build_content)
            if packaging_match and packaging_match.group(1) == "war":
                test_env["server"]["type"] = "war"
                test_env["server"]["start_cmd"] = None  # needs manual setup
            else:
                test_env["server"]["type"] = "unknown"

        # ── 2. Context path ──
        # 2-1. From application.yml(중첩 YAML)/.properties (flat 형식 모두 지원)
        ctx_val = self.props_flat.get("server.servlet.context-path") or self.props_flat.get("server.context-path")
        if ctx_val:
            test_env["context_path"] = ctx_val.strip()
        else:
            # 2-2. WAR project: finalName becomes context path on Tomcat
            packaging_match = re.search(r"<packaging>\s*war\s*</packaging>", self.build_content)
            if packaging_match:
                fn_match = re.search(r"<finalName>\s*([^<]+?)\s*</finalName>", self.build_content)
                if fn_match:
                    final_name = fn_match.group(1).strip()
                    # Resolve Maven variables like ${project.artifactId}
                    resolved = self._resolve_version(final_name)
                    if resolved.startswith("${"):
                        # Try common Maven implicit variables
                        if "project.artifactId" in resolved:
                            resolved = self.project_name
                    test_env["context_path"] = f"/{resolved}"
                else:
                    # finalName이 없으면 프로젝트명(artifactId)이 WAR 이름 = context path
                    test_env["context_path"] = f"/{self.project_name}"

        # ── 3. Server URL ──
        port = "8080"
        port_val = (self.props_flat.get("server.port") or "").strip()
        if re.fullmatch(r"\d+", port_val):
            port = port_val
        ctx = test_env["context_path"] or ""
        test_env["server"]["url"] = f"http://localhost:{port}{ctx}"

        # ── 4. Infrastructure (Docker Compose) ──
        compose_candidates = [
            self.project_root / "docker-compose.yml",
            self.project_root / "docker-compose.yaml",
            self.project_root / "docker" / "docker-compose.yml",
            self.project_root / "docker" / "docker-compose.yaml",
        ]
        for cp in compose_candidates:
            if cp.is_file():
                test_env["infrastructure"]["docker_compose"] = str(cp.relative_to(self.project_root))
                try:
                    compose_content = cp.read_text(encoding="utf-8", errors="ignore")
                    # Extract service names (lines matching "  servicename:" under services:)
                    in_services = False
                    for line in compose_content.splitlines():
                        stripped = line.strip()
                        if stripped == "services:":
                            in_services = True
                            continue
                        if in_services:
                            if line and not line[0].isspace():
                                break  # exited services block
                            svc_match = re.match(r"^  (\w[\w-]*):", line)
                            if svc_match:
                                test_env["infrastructure"]["services"].append(svc_match.group(1))
                except Exception:
                    pass
                break

        # ── 5. DB credentials ──
        # 5-1. From pom.xml <properties>
        for key, field in [("db.url", "url"), ("db.username", "username"), ("db.password", "password")]:
            if key in self.variables:
                test_env["database"][field] = self.variables[key]

        # 5-2. From test profile properties (resources-test/)
        if not test_env["database"]["url"]:
            test_props_dirs = [
                self.project_root / "src" / "main" / "resources-test",
                self.project_root / "src" / "test" / "resources",
            ]
            for tpd in test_props_dirs:
                if not tpd.is_dir():
                    continue
                for pf in tpd.rglob("*.properties"):
                    try:
                        content = pf.read_text(encoding="utf-8", errors="ignore")
                        jdbc_match = re.search(r"(?:url|jdbc[._-]url)\s*[:=]\s*(jdbc:\S+)", content)
                        if jdbc_match and not test_env["database"]["url"]:
                            test_env["database"]["url"] = jdbc_match.group(1).strip()
                        user_match = re.search(r"(?:username|user)\s*[:=]\s*(\S+)", content)
                        if user_match and not test_env["database"]["username"]:
                            test_env["database"]["username"] = user_match.group(1).strip()
                        pwd_match = re.search(r"(?:password|passwd)\s*[:=]\s*(\S+)", content)
                        if pwd_match and not test_env["database"]["password"]:
                            test_env["database"]["password"] = pwd_match.group(1).strip()
                    except Exception:
                        pass

        # 5-3. From application-test.yml / application-test.properties
        if not test_env["database"]["url"]:
            for suffix in ["test.yml", "test.yaml", "test.properties"]:
                for af in self.project_root.rglob(f"application-{suffix}"):
                    if any(x in str(af) for x in ["target", "build", ".git"]):
                        continue
                    try:
                        content = af.read_text(encoding="utf-8", errors="ignore")
                        jdbc_match = re.search(r"url\s*[:=]\s*(jdbc:\S+)", content)
                        if jdbc_match:
                            test_env["database"]["url"] = jdbc_match.group(1).strip()
                        user_match = re.search(r"username\s*[:=]\s*(\S+)", content)
                        if user_match:
                            test_env["database"]["username"] = user_match.group(1).strip()
                        pwd_match = re.search(r"password\s*[:=]\s*(\S+)", content)
                        if pwd_match:
                            test_env["database"]["password"] = pwd_match.group(1).strip()
                    except Exception:
                        pass

        # 5-4. From application.yml(중첩 YAML)/.properties — spring.datasource.*
        for keys, field in [
            (("spring.datasource.url", "spring.datasource.jdbc-url", "db.url"), "url"),
            (("spring.datasource.username", "db.username"), "username"),
            (("spring.datasource.password", "db.password"), "password"),
            (("spring.datasource.driver-class-name", "db.driver"), "driver_class_name"),
        ]:
            if not test_env["database"].get(field):
                for k in keys:
                    val = (self.props_flat.get(k) or "").strip()
                    if val:
                        test_env["database"][field] = val
                        break

        # ── 6. WireMock ports ──
        # 6-1. From pom.xml property
        wm_url = self.variables.get("wiremock.url", "")
        if wm_url:
            wm_port_match = re.search(r":(\d{4,5})", wm_url)
            if wm_port_match:
                test_env["wiremock_ports"].append(int(wm_port_match.group(1)))

        # 6-2. From test properties: http://localhost:PORT patterns (excluding known server/db ports)
        known_ports = {int(port), 3306, 5432, 1521, 6379, 27017, 8443}
        test_props_dirs = [
            self.project_root / "src" / "main" / "resources-test",
            self.project_root / "src" / "test" / "resources",
        ]
        for tpd in test_props_dirs:
            if not tpd.is_dir():
                continue
            for pf in tpd.rglob("*.properties"):
                try:
                    content = pf.read_text(encoding="utf-8", errors="ignore")
                    for m in re.finditer(r"http://localhost:(\d{4,5})", content):
                        p = int(m.group(1))
                        if p not in known_ports and p not in test_env["wiremock_ports"]:
                            test_env["wiremock_ports"].append(p)
                except Exception:
                    pass

        test_env["wiremock_ports"] = sorted(set(test_env["wiremock_ports"]))
        return test_env

    def analyze(self) -> dict:
        self.load_build_files()
        java_version = self.detect_java_version()

        result = {
            "project_info": {
                "name": self.project_name,
                "build_system": self.build_system,
                "language": {"name": "java", "version": java_version}
            },
            "framework": {
                "core": self.detect_spring_core(),
                "version": self.detect_boot_version(),
                "cloud_version": self.detect_cloud_version(),
                "is_webflux": self.has_dependency("spring-boot-starter-webflux")
            },
            "database": {"orm": [], "rdbms": [], "nosql": [], "migration_tool": None},
            "api_layer": {"style": "rest", "documentation": None, "validation": None, "serialization": []},
            "communication": {"sync": [], "async": []},
            "security": {"framework": None, "auth_type": "unknown", "libraries": []},
            "testing": {
                "framework": "junit-jupiter",
                "mocking": "mockito",
                "bdd_tools": None,
                "api_testing": [],
            },
            "observability": {
                "actuator": self.has_dependency("spring-boot-starter-actuator"),
                "metrics": None,
                "tracing": None
            },
            "productivity": {"tools": []},
            "test_env_compat": self._resolve_test_env_compat(java_version),
            "test_env": self.detect_test_env(),
            "analysis_meta": {
                "scanned_files": self.scanned_files_count,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            }
        }

        # --- DB Analysis (with exact driver version from girihan) ---
        db_checks = [
            ("mariadb-java-client", "mariadb"), ("mariadb", "mariadb"),
            ("mysql", "mysql"), ("postgresql", "postgresql"),
            ("h2", "h2"),
        ]
        seen_db = set()
        for keyword, db_name in db_checks:
            if db_name not in seen_db and self.has_dependency(keyword):
                driver_info = self._extract_db_driver_version(db_name)
                result["database"]["rdbms"].append(driver_info if driver_info else {"name": db_name})
                seen_db.add(db_name)

        if self.has_dependency("spring-boot-starter-data-jpa"):
            result["database"]["orm"].append({"name": "spring-data-jpa", "provider": "hibernate"})
        if self.has_dependency("mybatis"):
            result["database"]["orm"].append({"name": "mybatis"})
        if self.has_dependency("spring-boot-starter-data-redis"):
            result["database"]["nosql"].append({"name": "redis", "driver": "spring-data-redis"})
        if self.has_dependency("spring-boot-starter-data-mongodb"):
            result["database"]["nosql"].append({"name": "mongodb", "driver": "spring-data-mongodb"})
        if self.has_dependency("flyway"):
            result["database"]["migration_tool"] = "flyway"
        if self.has_dependency("liquibase"):
            result["database"]["migration_tool"] = "liquibase"

        # --- API Layer ---
        if self.has_dependency("springdoc-openapi"):
            result["api_layer"]["documentation"] = {"tool": "springdoc-openapi"}
        elif self.has_dependency("springfox"):
            result["api_layer"]["documentation"] = {"tool": "springfox-swagger2"}
        if self.has_dependency("spring-boot-starter-validation"):
            result["api_layer"]["validation"] = "spring-boot-starter-validation"
        if self.has_dependency("jackson"):
            result["api_layer"]["serialization"].append("jackson")
            if self.has_dependency("jackson-datatype-jsr310"):
                result["api_layer"]["serialization"].append("jackson-datatype-jsr310")
        if self.has_dependency("gson"):
            result["api_layer"]["serialization"].append("gson")

        # --- Communication ---
        if self.has_dependency("spring-cloud-starter-openfeign"):
            result["communication"]["sync"].append({"tool": "openfeign", "usage_detected": True})
        if self.has_dependency("spring-boot-starter-webflux") or self.has_dependency("spring-webflux"):
            result["communication"]["sync"].append({"tool": "webclient"})
        if self.has_dependency("spring-web") and not self.has_dependency("spring-webflux"):
            result["communication"]["sync"].append({"tool": "resttemplate"})
        if self.has_dependency("httpclient") or self.has_dependency("httpclient5") or self.has_dependency("commons-httpclient"):
            result["communication"]["sync"].append({"tool": "apache-httpclient"})
        if self.has_dependency("spring-kafka"):
            topics = re.findall(r'topic\s*[:=]\s*["\']([^"\']+)["\']', self.props_content)
            result["communication"]["async"].append({"tool": "spring-kafka", "topics_detected": list(set(topics))})
        if self.has_dependency("spring-boot-starter-amqp"):
            result["communication"]["async"].append({"tool": "rabbitmq"})

        # --- Security ---
        if self.has_dependency("spring-boot-starter-security"):
            result["security"]["framework"] = "spring-security"
        if self.has_dependency("jjwt") or self.has_dependency("java-jwt"):
            result["security"]["auth_type"] = "jwt"
            result["security"]["libraries"].append("jwt-library")
        elif "oauth2" in self.build_content:
            result["security"]["auth_type"] = "oauth2"

        # --- Testing ---
        if self.has_dependency("spring-boot-starter-test") or self.has_dependency("spring-test"):
            result["testing"]["api_testing"].append("spring-test")
            result["testing"]["api_testing"].append("mockmvc" if not result["framework"]["is_webflux"] else "webtestclient")
        if self.has_dependency("rest-assured"):
            result["testing"]["api_testing"].append("rest-assured")
        if self.has_dependency("spock"):
            result["testing"]["bdd_tools"] = "spock"
            result["testing"]["framework"] = "spock"

        # --- Observability ---
        if self.has_dependency("micrometer-registry-prometheus"):
            result["observability"]["metrics"] = "micrometer-registry-prometheus"
        if self.has_dependency("micrometer-tracing"):
            result["observability"]["tracing"] = "micrometer-tracing"
        elif self.has_dependency("spring-cloud-starter-sleuth"):
            result["observability"]["tracing"] = "spring-cloud-sleuth"

        # --- Productivity ---
        if self.has_dependency("lombok"):
            result["productivity"]["tools"].append("lombok")
        if self.has_dependency("mapstruct"):
            result["productivity"]["tools"].append("mapstruct")

        return result


def save_artifact(result: dict, project_root: Path):
    """Save analysis result as markdown artifact to .bbtg/artifacts/dev-stack/"""
    artifact_dir = project_root / ".bbtg/artifacts" / "dev-stack"
    artifact_dir.mkdir(parents=True, exist_ok=True)

    name = result["project_info"]["name"]
    artifact_path = artifact_dir / f"{name}.md"

    lines = []
    lines.append(f"# Dev Stack: {name}")
    lines.append(f"> Generated: {result['analysis_meta']['timestamp']}")
    lines.append("")

    # Project Info
    pi = result["project_info"]
    lines.append("## Project Info")
    lines.append(f"- Build System: {pi['build_system']}")
    lines.append(f"- Java Version: {pi['language']['version']}")
    lines.append("")

    # Framework
    fw = result["framework"]
    lines.append("## Framework")
    lines.append(f"- Core: {fw['core']}")
    lines.append(f"- Boot Version: {fw['version']}")
    lines.append(f"- Cloud Version: {fw['cloud_version']}")
    lines.append(f"- WebFlux: {fw['is_webflux']}")
    lines.append("")

    # Database
    db = result["database"]
    lines.append("## Database")
    lines.append(f"- ORM: {json.dumps(db['orm'], ensure_ascii=False)}")
    for rdb in db["rdbms"]:
        src = rdb.get("source", "")
        lines.append(f"- RDBMS: {rdb.get('artifact', rdb.get('name', 'unknown'))} "
                      f"v{rdb.get('version', '?')} (driver: {rdb.get('driver_class', '?')}, source: {src})")
    if db["nosql"]:
        lines.append(f"- NoSQL: {json.dumps(db['nosql'], ensure_ascii=False)}")
    if db["migration_tool"]:
        lines.append(f"- Migration: {db['migration_tool']}")
    lines.append("")

    # Communication
    comm = result["communication"]
    lines.append("## Communication")
    lines.append(f"- Sync: {json.dumps(comm['sync'], ensure_ascii=False)}")
    lines.append(f"- Async: {json.dumps(comm['async'], ensure_ascii=False)}")
    lines.append("")

    # Security
    sec = result["security"]
    lines.append("## Security")
    lines.append(f"- Framework: {sec['framework']}")
    lines.append(f"- Auth Type: {sec['auth_type']}")
    lines.append("")

    # Test Env Compat
    tec = result["test_env_compat"]
    lines.append("## Test Environment Compatibility")
    wm = tec["wiremock"]
    lines.append(f"- JUnit: {tec['junit']}")
    lines.append(f"- RestAssured: {tec['rest_assured']}")
    lines.append(f"- WireMock: {wm['artifact']} {wm['version']}")
    lines.append(f"- Surefire: {tec['surefire']}")
    lines.append("")

    # Test Environment
    if "test_env" in result:
        te = result["test_env"]
        lines.append("## Test Environment")
        srv = te["server"]
        lines.append(f"- Server Type: {srv['type']}")
        lines.append(f"- Start Command: {srv['start_cmd'] or 'N/A (manual setup required)'}")
        lines.append(f"- Server URL: {srv['url']}")
        lines.append(f"- Context Path: {te['context_path'] or 'N/A'}")
        infra = te["infrastructure"]
        if infra["docker_compose"]:
            lines.append(f"- Docker Compose: {infra['docker_compose']}")
            lines.append(f"- Docker Services: {', '.join(infra['services']) if infra['services'] else 'N/A'}")
        else:
            lines.append("- Docker Compose: N/A")
        db = te["database"]
        lines.append(f"- DB URL: {db['url'] or 'N/A'}")
        lines.append(f"- DB Username: {db['username'] or 'N/A'}")
        lines.append(f"- DB Password: {db['password'] or 'N/A'}")
        lines.append(f"- DB Driver Class: {db.get('driver_class_name') or 'N/A'}")
        lines.append(f"- WireMock Ports: {te['wiremock_ports'] if te['wiremock_ports'] else 'N/A'}")
        lines.append("")

    artifact_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n[Artifact saved] {artifact_path}")


def generate_test_infra(result: dict, project_root: Path):
    """Generate docker-compose.yml and start-server.sh based on test_env detection."""
    te = result.get("test_env", {})
    db_info = te.get("database", {})
    infra = te.get("infrastructure", {})
    wm_ports = te.get("wiremock_ports", [])
    project_name = result["project_info"]["name"]
    build_system = result["project_info"]["build_system"]
    framework_core = result["framework"]["core"]
    # mvnw/gradlew 래퍼가 있으면 래퍼, 없으면 mvn/gradle
    mvn_cmd = "./mvnw" if (project_root / "mvnw").is_file() else "mvn"
    gradle_cmd = "./gradlew" if (project_root / "gradlew").is_file() else "gradle"

    generated = []

    # ── 1. docker-compose.yml ──
    compose_path = project_root / "docker" / "docker-compose.yml"
    if compose_path.exists():
        print(f"  [SKIP] {compose_path.relative_to(project_root)} (already exists)")
    else:
        jdbc_url = db_info.get("url", "") or ""
        db_type, db_port, db_image = "mariadb", "3306", "mariadb:10.11"
        if "mysql" in jdbc_url and "mariadb" not in jdbc_url:
            db_type, db_port, db_image = "mysql", "3306", "mysql:8.0"
        elif "postgresql" in jdbc_url:
            db_type, db_port, db_image = "postgresql", "5432", "postgres:16"
        elif "oracle" in jdbc_url:
            db_type, db_port, db_image = "oracle", "1521", "gvenzl/oracle-xe:21-slim"

        db_name_match = re.search(r"/([a-zA-Z0-9_]+?)(?:\?|$)", jdbc_url)
        db_name = db_name_match.group(1) if db_name_match else "testdb"
        db_user = db_info.get("username", "test_user") or "test_user"
        db_password = db_info.get("password", "test_pass") or "test_pass"
        wm_host_port = wm_ports[0] if wm_ports else 8089

        lines_c = ["version: '3.8'", "", "services:"]
        if db_type in ("mariadb", "mysql"):
            env_prefix = "MARIADB" if db_type == "mariadb" else "MYSQL"
            lines_c += [
                f"  {db_type}:", f"    image: {db_image}",
                f"    container_name: {project_name.lower()}-{db_type}",
                f"    ports:", f'      - "{db_port}:{db_port}"',
                f"    environment:",
                f"      {env_prefix}_ROOT_PASSWORD: rootpass",
                f"      {env_prefix}_DATABASE: {db_name}",
                f"      {env_prefix}_USER: {db_user}",
                f"      {env_prefix}_PASSWORD: {db_password}",
                f"    volumes:", f"      - ./init-db:/docker-entrypoint-initdb.d",
                f"    command: >",
                f"      --character-set-server=utf8mb4",
                f"      --collation-server=utf8mb4_general_ci",
            ]
        elif db_type == "postgresql":
            lines_c += [
                f"  postgresql:", f"    image: {db_image}",
                f"    container_name: {project_name.lower()}-postgresql",
                f"    ports:", f'      - "{db_port}:{db_port}"',
                f"    environment:",
                f"      POSTGRES_DB: {db_name}",
                f"      POSTGRES_USER: {db_user}",
                f"      POSTGRES_PASSWORD: {db_password}",
                f"    volumes:", f"      - ./init-db:/docker-entrypoint-initdb.d",
            ]
        lines_c += [
            "", "  wiremock:", "    image: wiremock/wiremock:3.3.1",
            f"    container_name: {project_name.lower()}-wiremock",
            "    ports:", f'      - "{wm_host_port}:8080"',
            "    command: --verbose", "",
        ]
        compose_path.parent.mkdir(parents=True, exist_ok=True)
        compose_path.write_text("\n".join(lines_c), encoding="utf-8")
        generated.append(str(compose_path.relative_to(project_root)))
        print(f"  [CREATED] {compose_path.relative_to(project_root)}")

    # ── 2. init-db directory ──
    init_db_dir = project_root / "docker" / "init-db"
    if not init_db_dir.exists():
        init_db_dir.mkdir(parents=True, exist_ok=True)
        ddl_src = project_root / ".bbtg/references" / "schema.sql"
        if ddl_src.exists():
            ddl_dst = init_db_dir / "00-init-schema.sql"
            ddl_dst.write_text(ddl_src.read_text(encoding="utf-8", errors="ignore"), encoding="utf-8")
            generated.append(str(ddl_dst.relative_to(project_root)))
            print(f"  [CREATED] {ddl_dst.relative_to(project_root)} (copied from .bbtg/references/schema.sql)")
        else:
            print(f"  [CREATED] {init_db_dir.relative_to(project_root)}/ (empty — add DDL files here)")

    # ── 3. start-server.sh ──
    script_dir = project_root / "scripts"
    existing_scripts = []
    for pat in ["start*.sh", "*tomcat*.sh", "*server*.sh", "*embedded*.sh"]:
        for d in [script_dir, project_root]:
            if d.is_dir():
                existing_scripts.extend(d.glob(pat))

    if existing_scripts:
        print(f"  [SKIP] start script (already exists: {existing_scripts[0].relative_to(project_root)})")
    else:
        packaging_match = re.search(r"<packaging>\s*(war|jar)\s*</packaging>", result.get("_build_content", ""))
        packaging = "war" if (packaging_match and packaging_match.group(1) == "war") else "jar"

        sl = ["#!/bin/bash", f"# Auto-generated server start script for {project_name}",
              "# Generated by inspect-stack --generate-test-infra", "", "set -e", "",
              'PORT=${1:-8080}', 'PROFILE=${2:-test}',
              'PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"', ""]

        if framework_core == "spring-boot":
            if build_system == "maven":
                sl += ['echo "=== Starting Spring Boot (Maven) ==="', 'cd "$PROJECT_DIR"',
                       f'exec {mvn_cmd} spring-boot:run -Dspring-boot.run.profiles="$PROFILE" -Dserver.port="$PORT"']
            else:
                sl += ['echo "=== Starting Spring Boot (Gradle) ==="', 'cd "$PROJECT_DIR"',
                       f'exec {gradle_cmd} bootRun --args="--spring.profiles.active=$PROFILE --server.port=$PORT"']
        elif packaging == "war":
            sl += [
                'TOMCAT_VERSION="10.1.19"', 'TOMCAT_DIR="$PROJECT_DIR/target/tomcat-local"',
                'TOMCAT_ARCHIVE="apache-tomcat-${TOMCAT_VERSION}.tar.gz"',
                'TOMCAT_URL="https://archive.apache.org/dist/tomcat/tomcat-10/v${TOMCAT_VERSION}/bin/${TOMCAT_ARCHIVE}"',
                f'CONTEXT_NAME="{project_name}"', "",
                'echo "=== Embedded Tomcat Launcher ==="', 'echo "  Port: $PORT, Profile: $PROFILE"', "",
                "# Build WAR", 'cd "$PROJECT_DIR"',
                f'{mvn_cmd} package -P"$PROFILE" -DskipTests -q' if build_system == "maven" else f'{gradle_cmd} war -P"$PROFILE" -x test -q',
                "", "# Download Tomcat if needed", 'if [ ! -d "$TOMCAT_DIR/bin" ]; then',
                '    mkdir -p "$TOMCAT_DIR"',
                '    curl -sL "$TOMCAT_URL" -o "$TOMCAT_DIR/$TOMCAT_ARCHIVE"',
                '    tar xzf "$TOMCAT_DIR/$TOMCAT_ARCHIVE" -C "$TOMCAT_DIR" --strip-components=1',
                '    rm -f "$TOMCAT_DIR/$TOMCAT_ARCHIVE"', '    chmod +x "$TOMCAT_DIR/bin/"*.sh', "fi", "",
                "# Configure and deploy",
                'sed -i.bak "s/port=\\"8080\\"/port=\\"$PORT\\"/" "$TOMCAT_DIR/conf/server.xml"',
                'sed -i.bak "s/port=\\"8005\\"/port=\\"8006\\"/" "$TOMCAT_DIR/conf/server.xml"',
                'rm -f "$TOMCAT_DIR/conf/server.xml.bak"', 'rm -rf "$TOMCAT_DIR/webapps/"*',
                f'cp "$PROJECT_DIR/target/{project_name}.war" "$TOMCAT_DIR/webapps/$CONTEXT_NAME.war"', "",
                "# Start Tomcat (foreground for JaCoCo)",
                'export CATALINA_HOME="$TOMCAT_DIR"', 'export CATALINA_BASE="$TOMCAT_DIR"',
                'exec "$TOMCAT_DIR/bin/catalina.sh" run',
            ]
        else:
            sl += ['echo "=== Starting JAR ==="', 'cd "$PROJECT_DIR"']
            if build_system == "maven":
                sl += [f'{mvn_cmd} package -DskipTests -q',
                       f'exec java -jar "target/{project_name}.jar" --server.port="$PORT" --spring.profiles.active="$PROFILE"']
            else:
                sl += [f'{gradle_cmd} build -x test -q',
                       f'exec java -jar "build/libs/{project_name}.jar" --server.port="$PORT" --spring.profiles.active="$PROFILE"']

        script_path = script_dir / "start-server.sh"
        script_dir.mkdir(parents=True, exist_ok=True)
        script_path.write_text("\n".join(sl), encoding="utf-8")
        script_path.chmod(0o755)
        generated.append(str(script_path.relative_to(project_root)))
        print(f"  [CREATED] {script_path.relative_to(project_root)}")

    return generated


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Detect Spring Boot/Framework tech stack (merged v2)")
    parser.add_argument("--path", required=True, help="Path to project root")
    parser.add_argument("--save-artifact", action="store_true",
                        help="(기본 동작) Save result as markdown to .bbtg/artifacts/dev-stack/ "
                             "(하위 호환용 플래그 — 지정하지 않아도 저장됨)")
    parser.add_argument("--no-save-artifact", action="store_true",
                        help="산출물 파일 저장을 생략하고 stdout JSON만 출력")
    parser.add_argument("--generate-test-infra", action="store_true",
                        help="Generate docker-compose.yml and start-server.sh if not present")
    args = parser.parse_args()

    project_path = Path(args.path)
    if not project_path.exists() or not project_path.is_dir():
        print(json.dumps({"error": f"Invalid path: {args.path}"}))
        sys.exit(1)

    start_time = time.time()
    detector = StackDetector(project_path)
    result = detector.analyze()
    result["analysis_meta"]["scan_duration_ms"] = int((time.time() - start_time) * 1000)

    print(json.dumps(result, indent=2))

    # 기본 저장 (README의 .bbtg/artifacts/dev-stack/{ProjectName}.md 구조와 일치)
    if not args.no_save_artifact:
        save_artifact(result, project_path)

    if args.generate_test_infra:
        result["_build_content"] = detector.build_content
        print("\n=== Generating Test Infrastructure ===")
        generated = generate_test_infra(result, project_path)
        if generated:
            print(f"\n  Generated {len(generated)} file(s)")
        else:
            print("\n  All files already exist, nothing generated")
