"""Spring Boot 3 런타임 — 현행 bbtg 실행 경로(java -jar, --key=value, Started 로그)를 계약으로 옮긴 것."""
from __future__ import annotations

import re

from common_lib.runtime_adapters.base import Classpath, Evidence, RuntimeAdapter

# SpringApplication.run(..) / new SpringApplicationBuilder(..) / new SpringApplication(..) (뒤에 app.run(args) — spec §18 E-13)
_RUN = re.compile(r"\bSpringApplication\s*\.\s*run\s*\(|\bnew\s+SpringApplicationBuilder\s*\(|\bnew\s+SpringApplication\s*\(")


class Boot3Adapter(RuntimeAdapter):
    id = "boot3"
    runtime = "boot"

    def matches(self, project):
        reasons, score = [], 0
        for m in project.mains:
            if _RUN.search(m.body):
                reasons.append("main %s → SpringApplication.run" % m.fqn)
                score = max(score, 10)
        if any("@SpringBootApplication" in t for t in project.classes.values()):
            reasons.append("@SpringBootApplication")
            score = max(score, 5)
        if "spring-boot-maven-plugin" in project.build_text:
            reasons.append("spring-boot-maven-plugin")
            score = max(score, 2)
        if re.search(r"spring-boot-(?:starter-parent|dependencies)</artifactId>\s*<version>3\.", project.build_text):
            reasons.append("Boot 3.x parent/BOM")
            score = max(score, 1)
        return Evidence(score, tuple(reasons)) if score else None

    def package_command(self, build):
        return ["./gradlew", "-q", "bootJar"] if build == "gradle" else ["mvn", "-q", "-DskipTests", "package"]

    def classpath_strategy(self, project, jar, **kw):
        return Classpath("boot_fat_jar", str(jar) if jar else None, None, "/app/app.jar", {})

    def compose_entrypoint(self, cp):
        return ["java", "-jar", "/app/app.jar"]

    def override_via(self, source):
        return "env" if (source or {}).get("kind") == "sysenv" else "cli_arg"      # System.getenv 는 인자로 못 바꾼다 (spec §5.3)

    def job_launch_args(self, entry):
        return ["--spring.batch.job.name=%s" % entry["name"]]

    def readiness_kinds(self):
        return ("started_log",)
