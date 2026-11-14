"""Spring Boot 3·2 런타임 — 현행 bbtg 실행 경로(java -jar, --key=value, Started 로그)를 계약으로 옮긴 것.

버전은 관문이다(4d §6.2·D6): `versions.boot_major` 가 정한 메이저가 어댑터 것이 아니면 `matches` 는 None 이다."""
from __future__ import annotations

import re
from typing import Optional

from common_lib.runtime_adapters import versions
from common_lib.runtime_adapters.base import Classpath, Evidence, RuntimeAdapter
from common_lib.runtime_adapters.patterns import BOOT_RUN as _RUN      # Boot 기동 패턴 정본 (spec §3.5)


class Boot3Adapter(RuntimeAdapter):
    id = "boot3"
    runtime = "boot"

    def _major(self, project) -> tuple:
        return versions.boot_major(project.build_text, project.dependencies, project.boot_major_flag)

    def _collect(self, project, label: str) -> Optional[Evidence]:
        """Boot 3·2 공통 증거 수집(기동 main·@SpringBootApplication·Boot 플러그인·부모/BOM). 관문은 호출자가 먼저 건다."""
        reasons, score = [], 0
        for m in project.mains:
            if _RUN.search(m.body):
                reasons.append("main %s → SpringApplication.run" % m.fqn)
                score = max(score, 10)
        if any("@SpringBootApplication" in t for t in project.classes.values()):
            reasons.append("@SpringBootApplication")
            score = max(score, 5)
        if "spring-boot-maven-plugin" in project.build_text or "spring-boot-maven-plugin" in project.dependencies:
            reasons.append("spring-boot-maven-plugin")
            score = max(score, 2)
        parent = project.dependencies.get("spring-boot-starter-parent", "") or project.dependencies.get("spring-boot-dependencies", "")
        if (re.search(r"spring-boot-(?:starter-parent|dependencies)</artifactId>\s*<version>%s\." % label, project.build_text)
                or parent.startswith(label + ".")):
            reasons.append("Boot %s.x parent/BOM" % label)
            score = max(score, 1)
        return Evidence(score, tuple(reasons)) if score else None

    def matches(self, project):
        major, source = self._major(project)
        if major == 2:
            return None
        ev = self._collect(project, "3")
        if ev is None:
            return None
        reasons = list(ev.reasons)
        if source == "user_flag":
            reasons.append("Boot major %d (user_flag)" % major)
        elif major is None:
            reasons.append("warning: %s (assuming Boot 3)" % versions.BOOT_VERSION_UNKNOWN)
        return Evidence(ev.score, tuple(reasons))

    def package_command(self, build):
        return ["./gradlew", "-q", "bootJar"] if build == "gradle" else ["mvn", "-q", "-DskipTests", "package"]

    def packaging(self):
        return "boot_fat_jar"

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


class Boot2Adapter(Boot3Adapter):
    """Spring Boot 2 — Boot 3 와 같은 증거를 모으되 메이저 2(관문)일 때만 선택된다. 실행 인자만 다르다."""
    id = "boot2"
    runtime = "boot"

    def matches(self, project):
        major, source = self._major(project)
        if major != 2:
            return None
        ev = self._collect(project, "2")
        if ev is None:
            return None
        return Evidence(ev.score, ev.reasons + (("Boot major 2 (user_flag)",) if source == "user_flag" else ()))

    def job_launch_args(self, entry):
        return ["--spring.batch.job.names=%s" % entry["name"]]
