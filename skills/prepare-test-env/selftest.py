#!/usr/bin/env python3
"""prepare-test-env 단위 셀프테스트 (S1: 빌드 산출물 파일명 계산).

`final_name`은 Maven `<finalName>` 미지정 시 artifactId만 보고하지만, 실제 빌드
산출물은 `${artifactId}-${version}.jar`다 (Maven 기본 finalName 규칙). Gradle도
`{name}-{version}.jar`가 기본이다. 산출물 JSON의 `project.artifact_file`이 실제
파일명과 일치하는지 고정한다.

실행: python3 skills/prepare-test-env/selftest.py
"""
from __future__ import annotations

import importlib.util
import sys
import tempfile
from pathlib import Path

_SKILL_DIR = Path(__file__).resolve().parent


def _load():
    spec = importlib.util.spec_from_file_location("pte_cli", _SKILL_DIR / "cli.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["pte_cli"] = mod
    spec.loader.exec_module(mod)
    return mod


pte = _load()
_results = []


def check(name, actual, expected):
    _results.append((name, actual == expected, actual, expected))


def _detector(files: dict):
    """임시 프로젝트 디렉토리에 files({상대경로: 내용})를 쓰고 Detector 생성+load."""
    root = Path(tempfile.mkdtemp())
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    d = pte.TestEnvDetector(root)
    d.load()
    return d


_MAVEN_POM = """<project>
    <parent>
        <groupId>org.springframework.boot</groupId>
        <artifactId>spring-boot-starter-parent</artifactId>
        <version>3.2.5</version>
    </parent>
    <artifactId>order-api</artifactId>
    <version>1.0.0-SNAPSHOT</version>
    <packaging>jar</packaging>
    <dependencies>
        <dependency>
            <groupId>org.springframework.boot</groupId>
            <artifactId>spring-boot-starter-web</artifactId>
            <version>9.9.9</version>
        </dependency>
    </dependencies>
</project>
"""

# S1-a: Maven, finalName 미지정 → artifact_file = artifactId-version.jar
d = _detector({"pom.xml": _MAVEN_POM})
check("Maven: 프로젝트 version 탐지 (dependency version에 오염되지 않음)",
      d.detect_version(), "1.0.0-SNAPSHOT")
check("Maven: finalName 미지정 → ${artifactId}-${version}.jar",
      d.detect_artifact_file(), "order-api-1.0.0-SNAPSHOT.jar")
check("Maven: final_name(기존 필드)은 호환 유지", d.detect_final_name(), "order-api")

# S1-b: Maven, finalName 명시 → 그 이름 그대로
d = _detector({"pom.xml": _MAVEN_POM.replace(
    "<packaging>jar</packaging>",
    "<packaging>jar</packaging>\n    <build><finalName>my-app</finalName></build>")})
check("Maven: finalName 명시 → {finalName}.jar",
      d.detect_artifact_file(), "my-app.jar")

# S1-c: Maven WAR → 확장자 .war
d = _detector({"pom.xml": _MAVEN_POM.replace(
    "<packaging>jar</packaging>", "<packaging>war</packaging>")})
check("Maven: WAR 패키징 → .war 확장자",
      d.detect_artifact_file(), "order-api-1.0.0-SNAPSHOT.war")

# S1-d: Maven, 자체 version 없음 → 부모 version 상속 (Maven 상속 규칙)
_pom_no_ver = _MAVEN_POM.replace("    <version>1.0.0-SNAPSHOT</version>\n", "", 1)
d = _detector({"pom.xml": _pom_no_ver})
check("Maven: 자체 version 없으면 부모 version 상속",
      d.detect_version(), "3.2.5")

# S1-e: Maven, ${...} 프로퍼티 version 해석
_pom_prop_ver = _MAVEN_POM.replace(
    "<version>1.0.0-SNAPSHOT</version>",
    "<version>${revision}</version>").replace(
    "<packaging>jar</packaging>",
    "<packaging>jar</packaging>\n    <properties><revision>2.3.4</revision></properties>")
d = _detector({"pom.xml": _pom_prop_ver})
check("Maven: <version>${revision}</version> 프로퍼티 해석",
      d.detect_version(), "2.3.4")

_GRADLE_BUILD = """plugins {
    id 'java'
    id 'org.springframework.boot' version '3.2.5'
}
group = 'com.example'
version = '1.0.0-SNAPSHOT'
java {
    sourceCompatibility = '17'
}
"""

# S1-f: Gradle → rootProject.name(또는 디렉토리명)-version.jar
d = _detector({
    "build.gradle": _GRADLE_BUILD,
    "settings.gradle": "rootProject.name = 'order-api'\n",
})
check("Gradle: version 탐지 (플러그인 version '3.2.5'에 오염되지 않음)",
      d.detect_version(), "1.0.0-SNAPSHOT")
check("Gradle: {name}-{version}.jar",
      d.detect_artifact_file(), "order-api-1.0.0-SNAPSHOT.jar")

# S1-g: Gradle, version 미지정 → {name}.jar
d = _detector({
    "build.gradle": _GRADLE_BUILD.replace("version = '1.0.0-SNAPSHOT'\n", ""),
    "settings.gradle": "rootProject.name = 'order-api'\n",
})
check("Gradle: version 미지정 → {name}.jar",
      d.detect_artifact_file(), "order-api.jar")

# S1-h: analyze() 산출물에 version/artifact_file/artifact_dir 포함 + 기존 필드 유지
d = _detector({"pom.xml": _MAVEN_POM})
project = d.analyze()["project"]
check("analyze(): project.artifact_file 필드",
      project.get("artifact_file"), "order-api-1.0.0-SNAPSHOT.jar")
check("analyze(): project.version 필드", project.get("version"), "1.0.0-SNAPSHOT")
check("analyze(): project.artifact_dir 필드 (Maven → target)",
      project.get("artifact_dir"), "target")
check("analyze(): 기존 final_name 필드 호환 유지",
      project.get("final_name"), "order-api")

# S1-i: Gradle artifact_dir
d = _detector({
    "build.gradle": _GRADLE_BUILD,
    "settings.gradle": "rootProject.name = 'order-api'\n",
})
check("analyze(): artifact_dir (Gradle → build/libs)",
      d.analyze()["project"].get("artifact_dir"), "build/libs")


# ---------------------------------------------------------------------------
# R10: Gradle war 플러그인 감지 → packaging=war
# ---------------------------------------------------------------------------
d = _detector({
    "build.gradle": _GRADLE_BUILD.replace("id 'java'", "id 'java'\n    id 'war'"),
    "settings.gradle": "rootProject.name = 'order-api'\n",
})
check("R10 Gradle: id 'war' → packaging=war", d.detect_packaging(), "war")
check("R10 Gradle: war → artifact_file .war",
      d.detect_artifact_file(), "order-api-1.0.0-SNAPSHOT.war")
d = _detector({
    "build.gradle": "apply plugin: 'war'\nversion = '2.0'\n",
    "settings.gradle": "rootProject.name = 'legacy-app'\n",
})
check("R10 Gradle: apply plugin 'war' → packaging=war", d.detect_packaging(), "war")
d = _detector({
    "build.gradle": _GRADLE_BUILD,
    "settings.gradle": "rootProject.name = 'order-api'\n",
})
check("R10 Gradle: war 플러그인 없으면 jar 유지", d.detect_packaging(), "jar")

# ---------------------------------------------------------------------------
# R11: version에 미해석 ${...}가 남으면 artifact_file을 조립하지 않는다(None)
# ---------------------------------------------------------------------------
d = _detector({"pom.xml": _MAVEN_POM.replace(
    "<version>1.0.0-SNAPSHOT</version>", "<version>${revision}</version>")})
check("R11 미해석 \${} version → artifact_file 없음(None)",
      d.detect_artifact_file(), None)
_r11_project = d.analyze()["project"]
check("R11 미해석 version이어도 final_name 등 기존 필드 유지",
      (_r11_project.get("final_name"), _r11_project.get("artifact_dir")),
      ("order-api", "target"))


def main():
    failed = [r for r in _results if not r[1]]
    for name, ok, actual, expected in _results:
        print(f"  {'PASS' if ok else 'FAIL'}  {name}")
        if not ok:
            print(f"        actual={actual!r}\n        expected={expected!r}")
    print(f"\nprepare-test-env selftest: {len(_results) - len(failed)}/{len(_results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
