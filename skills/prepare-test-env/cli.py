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


class TestEnvDetector:
    def __init__(self, project_root: Path):
        self.root = project_root
        self.build_system = "unknown"
        self.build_content = ""
        self.pom_content = ""  # root pom only (no parent)
        self.variables = {}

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
            for pat in [r"<java\.version>\s*([^<]+)", r"<maven\.compiler\.target>\s*([^<]+)"]:
                m = re.search(pat, self.build_content)
                if m:
                    return self._resolve(m.group(1).strip())
        elif self.build_system == "gradle":
            m = re.search(r"sourceCompatibility\s*=\s*['\"]?([^'\"\s]+)", self.build_content)
            if m:
                return m.group(1)
        return "unknown"

    def detect_packaging(self) -> str:
        if self.build_system == "maven":
            m = re.search(r"<packaging>\s*(war|jar)\s*</packaging>", self.build_content)
            if m:
                return m.group(1)
            # No packaging tag = jar by default
            return "jar"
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
        # 2. Spring Boot
        fw = self.detect_framework()["core"]
        if fw == "spring-boot":
            if self.build_system == "maven":
                result["start_cmd"] = "./mvnw spring-boot:run"
            else:
                result["start_cmd"] = "./gradlew bootRun"
            result["type"] = "spring-boot"
            return result
        # 3. WAR without script
        if self.detect_packaging() == "war":
            result["type"] = "war"
        return result

    def detect_context_path(self) -> str:
        """Context path 탐지."""
        # From properties
        for pf in self.root.rglob("application*.*"):
            if pf.suffix in [".yml", ".yaml", ".properties"]:
                if any(x in str(pf) for x in ["target", "build", ".git"]):
                    continue
                content = self._read_safe(pf)
                m = re.search(r"server\.servlet\.context-path\s*[:=]\s*(\S+)", content)
                if m:
                    return m.group(1).strip()
        # WAR: finalName = context path
        if self.detect_packaging() == "war":
            fn = self.detect_final_name()
            if fn:
                return f"/{fn}"
        return None

    def detect_database(self) -> dict:
        """DB 종류, 접속 정보, DDL 위치 탐지."""
        result = {"type": None, "url": None, "username": None, "password": None, "ddl_files": []}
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

    def analyze(self) -> dict:
        self.load()
        name = self.detect_project_name()
        ctx = self.detect_context_path()
        server = self.detect_server()
        port = "8080"
        server["url"] = f"http://localhost:{port}{ctx or ''}"
        db = self.detect_database()

        # Base package from source tree
        base_package = self._detect_base_package()

        return {
            "project": {
                "name": name,
                "build_system": self.build_system,
                "java_version": self.detect_java_version(),
                "packaging": self.detect_packaging(),
                "final_name": self.detect_final_name(),
            },
            "framework": self.detect_framework(),
            "server": server,
            "context_path": ctx,
            "database": db,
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
                "services": ["app", db["type"] or "mariadb", "wiremock"],
                "note": "모든 서비스를 docker-compose로 관리. app은 Dockerfile로 빌드한다. app 서비스에는 OTEL Java Agent(-javaagent) + OTEL_* env를 포함하고, coverage override(docker-compose.coverage.yml)에서는 OTEL + JaCoCo 이중 agent를 주입한다."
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
