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
check(r"R11 미해석 \${} version → artifact_file 없음(None)",
      d.detect_artifact_file(), None)
_r11_project = d.analyze()["project"]
check("R11 미해석 version이어도 final_name 등 기존 필드 유지",
      (_r11_project.get("final_name"), _r11_project.get("artifact_dir")),
      ("order-api", "target"))

# REQ-009: schema_init 계산 (prepare-test-env 가 단일 소유)
check("REQ-009: 미설정 + mysql → embedded/provision", pte.compute_schema_init(None, "mysql"),
      {"configured": None, "effective": "embedded", "db_type": "mysql", "provision_required": True, "schema_resource": "schema-mysql.sql"})
check("REQ-009: always → provision 불필요", pte.compute_schema_init("always", "mysql")["provision_required"], False)
check("REQ-009: never → provision", pte.compute_schema_init("never", "postgresql")["provision_required"], True)
check("REQ-009: embedded 명시 + mariadb", pte.compute_schema_init("embedded", "mariadb"),
      {"configured": "embedded", "effective": "embedded", "db_type": "mariadb", "provision_required": True, "schema_resource": "schema-mariadb.sql"})
check("REQ-009: postgresql 리소스·이미지·격리수준", (pte.DB_MATRIX["postgresql"]["schema"], pte.DB_MATRIX["postgresql"]["image"], pte.DB_MATRIX["postgresql"]["isolation"]),
      ("schema-postgresql.sql", "postgres:16", None))
check("REQ-009: mariadb 이미지·격리수준", (pte.DB_MATRIX["mariadb"]["image"], pte.DB_MATRIX["mariadb"]["isolation"]), ("mariadb:11", "READ_COMMITTED"))
check("REQ-009: h2 비지원", pte.compute_schema_init(None, "h2"),
      {"configured": None, "effective": "embedded", "db_type": "h2", "provision_required": None, "schema_resource": None})
_ONB = "spring.batch.jdbc.initialize-schema"
_OLD = "spring.batch.initialize-schema"
check("REQ-586c: compute_schema_init reads spring.batch.initialize-schema when boot_major == 2 and jdbc key absent",
      (pte.compute_schema_init({_OLD: "never"}, "mysql", boot_major=2)["effective"], pte.compute_schema_init({_OLD: "never"}, "mysql", boot_major=3)["effective"],
       pte.compute_schema_init({_ONB: "always", _OLD: "never"}, "mysql", boot_major=2)["effective"], pte.compute_schema_init("always", "mysql", boot_major=2)["effective"],
       pte.compute_schema_init(None, "mysql")["effective"]),
      ("never", "embedded", "always", "always", "embedded"))
check("REQ-586c: Boot 2 legacy key — configured keeps the raw value", pte.compute_schema_init({_OLD: "never"}, "postgresql", boot_major=2)["configured"], "never")
check("REQ-009: oracle 비지원", pte.compute_schema_init("always", "oracle")["schema_resource"], None)

_B5 = ["org/springframework/batch/core/schema-mysql.sql", "org/springframework/batch/core/schema-mariadb.sql", "org/springframework/batch/core/schema-postgresql.sql"]
_B4 = ["org/springframework/batch/core/schema-mysql.sql", "org/springframework/batch/core/schema-postgresql.sql"]
_w4, _w5, _wm = [], [], []
check('REQ-603a: schema_resource_for("mariadb", batch4 jar entries) == "schema-mysql.sql" + warning; batch5 entries → schema-mariadb.sql; mysql unchanged',
      (pte.schema_resource_for("mariadb", _B4, _w4), _w4, pte.schema_resource_for("mariadb", _B5, _w5), _w5, pte.schema_resource_for("mysql", _B4, _wm), pte.schema_resource_for("mysql", _B5), _wm),
      ("schema-mysql.sql", ["schema_resource_fallback: schema-mariadb.sql → schema-mysql.sql (Batch 4.3)"], "schema-mariadb.sql", [], "schema-mysql.sql", "schema-mysql.sql", []))
_wc = []
check("REQ-603a: compute_schema_init with batch4 jar entries picks schema-mysql.sql for mariadb; without jar entries keeps the matrix name (green before and after)",
      (pte.compute_schema_init(None, "mariadb", 2, _B4, _wc)["schema_resource"], _wc, pte.compute_schema_init(None, "mariadb")["schema_resource"]),
      ("schema-mysql.sql", ["schema_resource_fallback: schema-mariadb.sql → schema-mysql.sql (Batch 4.3)"], "schema-mariadb.sql"))

def _mariadb_batch(parent_xml, extra_deps=""):
    root = Path(tempfile.mkdtemp())
    (root / "pom.xml").write_text("<project>%s<artifactId>m</artifactId><dependencies><dependency><artifactId>spring-batch-core</artifactId></dependency>"
                                  "<dependency><artifactId>mariadb-java-client</artifactId></dependency>%s</dependencies></project>" % (parent_xml, extra_deps), encoding="utf-8")
    (root / "src/main/resources").mkdir(parents=True)
    (root / "src/main/resources/application.yml").write_text("spring:\n  datasource:\n    url: jdbc:mariadb://localhost:3306/d\n", encoding="utf-8")
    (root / "src/main/java/a").mkdir(parents=True)
    (root / "src/main/java/a/R.java").write_text("package a; public class R implements org.springframework.boot.CommandLineRunner { public void run(String... a) {} }", encoding="utf-8")
    return pte.TestEnvDetector(root).analyze()["batch"]
_FB = "schema_resource_fallback: schema-mariadb.sql → schema-mysql.sql (Batch 4.3)"
_bb2 = _mariadb_batch("<parent><artifactId>spring-boot-starter-parent</artifactId><version>2.7.18</version></parent>")
_bb3 = _mariadb_batch("<parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent>")
_bs5 = _mariadb_batch("", "<dependency><artifactId>spring-context</artifactId><version>5.3.39</version></dependency>")
_bs6 = _mariadb_batch("", "<dependency><artifactId>spring-context</artifactId><version>6.1.6</version></dependency>")
_bex4 = _mariadb_batch("<parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent>").get("schema_init", {}).get("schema_resource")
check("REQ-603a: Boot 2 + mariadb with no jar evidence → schema-mysql.sql + schema_resource_fallback warning",
      (_bb2["schema_init"]["schema_resource"], _FB in _bb2["warnings"]), ("schema-mysql.sql", True))
check("REQ-603a: Boot 3 + mariadb → schema-mariadb.sql, no fallback warning",
      (_bb3["schema_init"]["schema_resource"], _FB in _bb3["warnings"]), ("schema-mariadb.sql", False))
check("REQ-603a: Spring 5 non-Boot + mariadb without explicit batch version → schema-mysql.sql + warning",
      (_bs5["schema_init"]["schema_resource"], _FB in _bs5["warnings"]), ("schema-mysql.sql", True))
check("REQ-603a: Spring 6 non-Boot + mariadb → schema-mariadb.sql",
      (_bs6["schema_init"]["schema_resource"], _FB in _bs6["warnings"]), ("schema-mariadb.sql", False))
check("REQ-603a: batch_major_of — explicit batch version beats Boot; Boot 2 → 4; Boot 3 → 5; Spring 5 → 4; no evidence → None",
      (pte.batch_major_of("<artifactId>spring-batch-core</artifactId><version>4.3.10</version>", 3, None), pte.batch_major_of("", 2, None),
       pte.batch_major_of("", 3, None), pte.batch_major_of("", None, 5), pte.batch_major_of("", None, 6), pte.batch_major_of("", None, None),
       pte.batch_major_of("spring-batch-core:5.1.1", 2, None)),
      (4, 4, 5, 4, 5, None, 5))
check("REQ-603a: mysql + Boot 2 unchanged (green before and after)", (_mariadb_batch.__name__, pte.compute_schema_init(None, "mysql", 2)["schema_resource"]), ("_mariadb_batch", "schema-mysql.sql"))

# REQ-017: batch 섹션 — 임시 프로젝트
_bp = Path(tempfile.mkdtemp())
(_bp / "pom.xml").write_text("<project><artifactId>x</artifactId><dependencies><dependency><artifactId>spring-boot-starter-batch</artifactId></dependency>"
                             "<dependency><artifactId>mysql-connector-j</artifactId></dependency></dependencies></project>", encoding="utf-8")
(_bp / "src/main/resources").mkdir(parents=True)
(_bp / "src/main/resources/application.yml").write_text("spring:\n  datasource:\n    url: jdbc:mysql://localhost:3306/d\n", encoding="utf-8")
(_bp / "src/main/java/a").mkdir(parents=True)
(_bp / "src/main/java/a/R.java").write_text("package a; public class R implements org.springframework.boot.CommandLineRunner { public void run(String... a) {} }", encoding="utf-8")
_b = pte.TestEnvDetector(_bp).analyze()["batch"]
check("REQ-017: present/supported/compose", (_b["present"], _b["supported"], _b["compose_service"], _b["compose_image"]), (True, True, "batch", "mysql:8"))
check("REQ-017: entry_points 에 Runner", [(e["kind"], e["name"]) for e in _b["entry_points"]], [("runner", "R")])
check("REQ-017: 산출물 키", {"output_volume", "jacoco_output_pattern", "isolation_level_for_create", "schema_init"} <= set(_b), True)
_np = Path(tempfile.mkdtemp())
(_np / "pom.xml").write_text("<project><artifactId>y</artifactId></project>", encoding="utf-8")
check("REQ-017: 배치 없음 → present false", pte.TestEnvDetector(_np).analyze()["batch"], {"present": False})
_hp = Path(tempfile.mkdtemp())
(_hp / "pom.xml").write_text("<project><artifactId>z</artifactId><dependencies><dependency><artifactId>spring-boot-starter-batch</artifactId></dependency><dependency><artifactId>h2</artifactId></dependency></dependencies></project>", encoding="utf-8")
_hb = pte.TestEnvDetector(_hp).analyze()["batch"]
check("REQ-017: h2 → supported false + 경고", (_hb["supported"], any("비지원" in w for w in _hb["warnings"])), (False, True))

# ─── 2차: 스케줄/Quartz/ShedLock (REQ-107, 117, 119, 135, 145) ───
FIXTURE_SCHED = Path(__file__).resolve().parents[2] / "tests" / "springboot-scheduled"
check("REQ-107a: flyway → app_migration", pte.compute_ddl_strategy({"flyway-core": True}, {}), "app_migration")
check("REQ-107a: liquibase → app_migration", pte.compute_ddl_strategy({"liquibase-core": True}, {}), "app_migration")
check("REQ-107a: sql.init always → app_migration", pte.compute_ddl_strategy({}, {"spring.sql.init.mode": "always"}), "app_migration")
check("REQ-107d: quartz initialize-schema always 만 → files (업무 스키마 전략과 무관)", pte.compute_ddl_strategy({}, {"spring.quartz.jdbc.initialize-schema": "always"}), "files")
check("REQ-107a: 없음 → files", pte.compute_ddl_strategy({}, {}), "files")
check("REQ-107b: DataSourceInitializer 빈 → None(판정 불가)", pte.compute_ddl_strategy({}, {}, custom_init=True), None)
check("REQ-119a: Boot 3.2.5", pte.scheduled_launcher_class("3.2.5"), "org.springframework.boot.loader.launch.PropertiesLauncher")
check("REQ-119a: Boot 3.1.12", pte.scheduled_launcher_class("3.1.12"), "org.springframework.boot.loader.PropertiesLauncher")
rc = pte.render_compose_scheduled(db_type="mysql", launcher_class="org.springframework.boot.loader.launch.PropertiesLauncher", db_name="settledb", db_user="settle_user", db_password="settle_pass")
check("REQ-119b: scheduled-inject entrypoint", '-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib' in rc and 'org.springframework.boot.loader.launch.PropertiesLauncher' in rc, True)
check("REQ-119b: /bbtg 볼륨·profiles", './bbtg-override:/bbtg:ro' in rc and rc.count('profiles: [scheduled]') == 2, True)
check("REQ-119b: restart no", rc.count('restart: "no"') == 2, True)
check("REQ-135a: db default-time-zone", '--default-time-zone=+00:00' in rc, True)
check("REQ-135b: TZ UTC 두 서비스", rc.count('TZ: UTC') == 2, True)
check("REQ-135a: connectionTimeZone=UTC", rc.count('connectionTimeZone=UTC') == 2, True)
ddl = pte.shedlock_ddl("mysql")
check("REQ-135c: shedlock 공식 DDL", all(x in ddl for x in ("lock_until TIMESTAMP(3)", "locked_at TIMESTAMP(3)", "locked_by VARCHAR(255)", "name VARCHAR(64)", "PRIMARY KEY")), True)
check("REQ-145d: postgresql → unsupported", pte.db_per_test_support("postgresql", components_primary=True), (False, "postgresql db_per_test 미지원 — lock 모드"))
check("REQ-145d: separate datasource → unsupported", pte.db_per_test_support("mysql", components_primary=False)[0], False)
check("REQ-106a 보조: mysql primary → supported", pte.db_per_test_support("mysql", components_primary=True), (True, None))
env = pte.TestEnvDetector(FIXTURE_SCHED).analyze()
check("REQ-145a: scheduling", (env["scheduling"]["enabled"], env["scheduling"]["entry_points"] >= 4), (True, True))
check("REQ-145a: quartz", (env["quartz"]["job_store_type"], env["quartz"]["table_prefix"], env["quartz"]["clustered"], env["quartz"]["datasource"]), ("jdbc", "QRTZ_", False, "primary"))
check("REQ-145a: shedlock", (env["shedlock"]["present"], env["shedlock"]["provider"], env["shedlock"]["using_db_time"], env["shedlock"]["datasource"]), (True, "JdbcTemplateLockProvider", False, "primary"))
check("REQ-145a: isolation", (env["isolation"]["db_per_test"]["supported"], env["isolation"]["db_per_test"]["ddl_strategy"]), (True, "files"))
check("REQ-145a: create_sql", env["isolation"]["db_per_test"]["create_sql"], "CREATE DATABASE `{name}`")
check("REQ-145a: datasources[] 단일 DataSource", env["datasources"], [])
check("REQ-145a: launcher_class", env["scheduled"]["launcher_class"], "org.springframework.boot.loader.launch.PropertiesLauncher")
check("REQ-145b: compose 서비스 2종", ("scheduled" in env["docker_compose"]["services"], "scheduled-inject" in env["docker_compose"]["services"]), (True, True))
check("REQ-145b: recipes.compose_scheduled", "scheduled-inject:" in env["recipes"]["compose_scheduled"], True)
check("REQ-145c: ddl_files(files 전략)", env["isolation"]["db_per_test"]["ddl_files"][-2:], ["docker/init-db/02-shedlock.sql", "docker/init-db/03-quartz-mysql.sql"])
# 최종 리뷰 #5·#7: 스케줄 프로젝트의 ddl_files — Quartz initialize-schema=always 는 03-quartz 만 빼고, Spring Batch 메타 스키마는 provisioning 필요 시 포함
_SCHED_POM = ("<project><artifactId>s</artifactId><parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent><dependencies>"
              "<dependency><artifactId>mysql-connector-j</artifactId></dependency><dependency><artifactId>spring-boot-starter-quartz</artifactId></dependency>%s"
              "</dependencies></project>")
_SCHED_SRC = ("package a; import org.springframework.scheduling.annotation.*; import org.springframework.stereotype.Component;\n"
              "@EnableScheduling @Component public class S { %s @Scheduled(cron = \"${a.cron}\") public void t() { %s } }")
def _sched_env(props, batch=False):
    root = Path(tempfile.mkdtemp())
    (root / "pom.xml").write_text(_SCHED_POM % ("<dependency><artifactId>spring-boot-starter-batch</artifactId></dependency>" if batch else ""), encoding="utf-8")
    (root / "src/main/resources").mkdir(parents=True)
    (root / "src/main/resources/application.properties").write_text("spring.datasource.url=jdbc:mysql://localhost:3306/appdb\nspring.quartz.job-store-type=jdbc\n" + props, encoding="utf-8")
    (root / "src/main/java/a").mkdir(parents=True)
    (root / "src/main/java/a/S.java").write_text(_SCHED_SRC % (("org.springframework.batch.core.launch.JobLauncher launcher; org.springframework.batch.core.Job job;", "launcher.run(job, null);") if batch else ("", "")), encoding="utf-8")
    return pte.TestEnvDetector(root).analyze()
_qa = _sched_env("spring.quartz.jdbc.initialize-schema=always\n")["isolation"]["db_per_test"]
check("REQ-107d: Quartz initialize-schema=always → files + 업무 DDL 00 유지, 03-quartz 만 제외",
      (_qa["ddl_strategy"], "docker/init-db/00-init-schema.sql" in _qa["ddl_files"], any("03-quartz" in f for f in _qa["ddl_files"])), ("files", True, False))
_qn = _sched_env("")["isolation"]["db_per_test"]
check("REQ-107d: Quartz initialize-schema 미설정 → 00 + 03-quartz", (_qn["ddl_files"][0], any("03-quartz" in f for f in _qn["ddl_files"])), ("docker/init-db/00-init-schema.sql", True))
_be = _sched_env("", batch=True)
check("REQ-145e: @Scheduled → JobLauncher + 배치 메타 provisioning 필요 → ddl_files 에 01-spring-batch-schema.sql (00 다음) + 경고",
      (_be["isolation"]["db_per_test"]["ddl_files"][:2], any("01-spring-batch-schema.sql" in w for w in _be["scheduled"]["warnings"])),
      (["docker/init-db/00-init-schema.sql", "docker/init-db/01-spring-batch-schema.sql"], True))
_ba = _sched_env("spring.batch.jdbc.initialize-schema=always\n", batch=True)["isolation"]["db_per_test"]["ddl_files"]
check("REQ-145e: spring.batch.jdbc.initialize-schema=always → 01-spring-batch-schema.sql 미포함", any("spring-batch" in f for f in _ba), False)
check("REQ-145: 1차 호환 — 스케줄 없으면 새 키 없음", {"scheduling", "quartz", "shedlock", "isolation", "scheduled", "recipes"} & set(pte.TestEnvDetector(_bp).analyze()), set())
_pg = Path(tempfile.mkdtemp())
(_pg / "pom.xml").write_text("<project><artifactId>pg</artifactId><dependencies><dependency><artifactId>postgresql</artifactId></dependency></dependencies></project>", encoding="utf-8")
(_pg / "src/main/java/a").mkdir(parents=True)
(_pg / "src/main/java/a/S.java").write_text("package a; @EnableScheduling public class S { @Scheduled(fixedDelay = 1000) public void t() {} }", encoding="utf-8")
_pgenv = pte.TestEnvDetector(_pg).analyze()
check("REQ-145d: postgresql 프로젝트 → supported false + reason", (_pgenv["isolation"]["db_per_test"]["supported"], "postgresql" in (_pgenv["isolation"]["db_per_test"]["reason"] or "")), (False, True))
with tempfile.TemporaryDirectory() as _dd:
    _wr = pte.write_sched_ddl(env, FIXTURE_SCHED, Path(_dd))
    check("REQ-145c: 02-shedlock.sql 생성", (Path(_dd) / "02-shedlock.sql").read_text(encoding="utf-8"), pte.shedlock_ddl("mysql"))
    _qf = Path(_dd) / "03-quartz-mysql.sql"
    check("REQ-145c: 추출한 quartz DDL 에 # 줄 주석 없음", (not _qf.exists()) or not any(l.lstrip().startswith("#") for l in _qf.read_text(encoding="utf-8").splitlines()), True)
    check("REQ-145c: quartz DDL 추출 또는 경고", (Path(_dd) / "03-quartz-mysql.sql").exists() and "QRTZ_JOB_DETAILS" in (Path(_dd) / "03-quartz-mysql.sql").read_text(encoding="utf-8") or any("quartz" in w for w in _wr["warnings"]), True)
check("REQ-145c: # 줄 주석 제거(아포스트로피가 JDBC 분할기를 깨지 않게), 문장·-- 주석 보존",
      pte.strip_hash_comments("# you'll need\n  # I didn't\nDROP TABLE IF EXISTS A; -- keep\nCREATE TABLE B (X INT);\n"),
      "DROP TABLE IF EXISTS A; -- keep\nCREATE TABLE B (X INT);\n")
check("REQ-145c: quartz 후보는 quartz-jobs 제외", [p.name for p in pte.quartz_jar_candidates("2.3.2")], [n for n in ["quartz-2.3.2.jar"] if (Path.home() / ".m2/repository/org/quartz-scheduler/quartz/2.3.2" / n).exists()])


# 컴포즈 YAML 안전 인용 (비밀번호 특수문자)
_evil = 'p$HOME, evil: 1 }"x 😀'
_rc_evil = pte.render_compose_scheduled("mysql", "org.springframework.boot.loader.launch.PropertiesLauncher", "settledb", "u:s,er", _evil)
check("compose: 특수문자 비밀번호는 JSON 인용 + $$", pte._yaml_str(_evil) in _rc_evil and "$$HOME" in _rc_evil and "p$HOME" not in _rc_evil, True)
check("compose: 비밀번호 인용 위치 3곳(db·scheduled·inject env + healthcheck)", _rc_evil.count(pte._yaml_str(_evil)) >= 3, True)
_plain = rc.replace('"', "")
check("compose: 기본값은 인용만 다름", all(x in _plain for x in ("MYSQL_USER: settle_user", "MYSQL_PASSWORD: settle_pass", "SPRING_DATASOURCE_URL: jdbc:mysql://db:3306/settledb?connectionTimeZone=UTC", "-usettle_user", "-psettle_pass")), True)
import shutil as _sh
import subprocess as _spr
import json as _js
if _sh.which("docker"):
    with tempfile.TemporaryDirectory() as _cd:
        (Path(_cd) / "c.yml").write_text(_rc_evil, encoding="utf-8")
        _cfg = _spr.run(["docker", "compose", "-f", str(Path(_cd) / "c.yml"), "config", "--no-interpolate", "--format", "json"], capture_output=True, text=True)
        _pw = (_js.loads(_cfg.stdout)["services"]["scheduled"]["environment"]["SPRING_DATASOURCE_PASSWORD"] if _cfg.returncode == 0 else _cfg.stderr[-200:])
        check("compose: docker compose config 파싱 + 값 보존", _pw, _evil.replace("$", "$$"))
check("Quartz 버전: pom 명시", pte.resolve_quartz_version("<dependency><artifactId>quartz</artifactId><version>2.3.1</version></dependency>"), "2.3.1")
check("Quartz 버전: pom 프로퍼티", pte.resolve_quartz_version("<properties><q.v>2.4.0</q.v></properties><artifactId>quartz</artifactId><version>${q.v}</version>"), "2.4.0")
check("Quartz 버전: <quartz.version> 프로퍼티 오버라이드가 우선", pte.resolve_quartz_version("<properties><quartz.version>2.3.0</quartz.version></properties><artifactId>quartz</artifactId><version>2.3.1</version>", "3.2.5"), "2.3.0")
check("Quartz 버전: gradle.properties", pte.resolve_quartz_version("quartzVersion=2.3.2\n"), "2.3.2")
check("compose: 이모지 원문 유지", "😀" in _rc_evil and "\\ud83d" not in _rc_evil, True)
_ctl = "a\x7fb\u2028c"
check("compose: 제어 문자는 \\uXXXX 이스케이프", (pte._yaml_str(_ctl), "\x7f" in pte._yaml_str(_ctl)), ('"a\\u007fb\\u2028c"', False))
if _sh.which("docker"):
    with tempfile.TemporaryDirectory() as _cd2:
        (Path(_cd2) / "c.yml").write_text(pte.render_compose_scheduled("mysql", "L", "settledb", "u", _ctl), encoding="utf-8")
        _cfg2 = _spr.run(["docker", "compose", "-f", str(Path(_cd2) / "c.yml"), "config", "--no-interpolate", "--format", "json"], capture_output=True, text=True)
        check("compose: 제어 문자 값 docker 파싱 후 원문 복원", _js.loads(_cfg2.stdout)["services"]["scheduled"]["environment"]["SPRING_DATASOURCE_PASSWORD"] if _cfg2.returncode == 0 else _cfg2.stderr[-200:], _ctl)
check("Quartz 버전: 주석 처리된 quartz.version 은 무시", pte.resolve_quartz_version("<!-- <quartz.version>1.0.0</quartz.version> --><properties><quartz.version>2.3.0</quartz.version></properties>"), "2.3.0")
check("Quartz 버전: 주석 속 의존성 무시", pte.resolve_quartz_version("<!-- <artifactId>quartz</artifactId><version>9.9.9</version> -->", "0.0.0"), None)
check("Quartz 버전: gradle", pte.resolve_quartz_version("implementation 'org.quartz-scheduler:quartz:2.3.2'"), "2.3.2")
check("Quartz 버전: 미해석 → None", pte.resolve_quartz_version("<artifactId>spring-boot-starter-quartz</artifactId>", "0.0.0"), None)
_bm = Path.home() / ".m2/repository/org/springframework/boot/spring-boot-dependencies/3.2.5/spring-boot-dependencies-3.2.5.pom"
if _bm.is_file():
    check("Quartz 버전: Boot 3.2.5 관리값", pte.resolve_quartz_version("", "3.2.5"), "2.3.2")

# ---- Task 5: 브로커 compose 블록 · 리스너 서비스 · 스케줄 서비스 브로커 env (REQ-217, REQ-218) ----
_L_POM = ("<project><artifactId>l</artifactId><parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent><dependencies>"
          "<dependency><artifactId>mysql-connector-j</artifactId></dependency>%s</dependencies></project>")
_L_KAFKA_DEP = "<dependency><artifactId>spring-kafka</artifactId></dependency>"
_L_RABBIT_DEP = "<dependency><artifactId>spring-boot-starter-amqp</artifactId></dependency>"
_L_SRC_KAFKA = "package a; import org.springframework.kafka.annotation.KafkaListener; public class K { @KafkaListener(topics = \"t\") public void on(String m) {} }"
_L_SRC_RABBIT = "package a; import org.springframework.amqp.rabbit.annotation.RabbitListener; public class R { @RabbitListener(queues = \"q\") public void on(String m) {} }"
_L_SRC_SCHED = "package a; @EnableScheduling public class S { @Scheduled(fixedDelay = 1000) public void t() {} }"
def _l_project(deps, props, sources, **kw):
    root = Path(tempfile.mkdtemp())
    (root / "pom.xml").write_text(_L_POM % deps, encoding="utf-8")
    (root / "src/main/resources").mkdir(parents=True)
    (root / "src/main/resources/application.properties").write_text("spring.datasource.url=jdbc:mysql://localhost:3306/appdb\n" + props, encoding="utf-8")
    (root / "src/main/java/a").mkdir(parents=True)
    for name, text in sources.items():
        (root / "src/main/java/a" / name).write_text(text, encoding="utf-8")
    return pte.TestEnvDetector(root, **kw).analyze()
def _l_svc(env, name):
    return env["compose_recipe"]["services"].get(name, "")
_lk = _l_project(_L_KAFKA_DEP, "spring.kafka.bootstrap-servers=localhost:19092\n", {"K.java": _L_SRC_KAFKA})
check("REQ-217a: Kafka만 → kafka 서비스(KRaft·INTERNAL/EXTERNAL·rebalance 0·healthcheck), rabbitmq 없음",
      (all(x in _l_svc(_lk, "kafka") for x in ("image: apache/kafka:3.8.0", "KAFKA_PROCESS_ROLES: broker,controller", "INTERNAL://kafka:9092,EXTERNAL://localhost:19092",
                                               "KAFKA_GROUP_INITIAL_REBALANCE_DELAY_MS: 0", "healthcheck:", "/opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list")),
       "rabbitmq" in _lk["compose_recipe"]["services"]), (True, False))
check("REQ-217a: kafka 블록은 2칸 들여쓴 서비스 키로 시작", _l_svc(_lk, "kafka").startswith("  kafka:\n"), True)
_lr = _l_project(_L_RABBIT_DEP, "spring.rabbitmq.host=localhost\n", {"R.java": _L_SRC_RABBIT})
check("REQ-217b: Rabbit만 → rabbitmq:3.13-management, stats interval 500, 포트 5673·15673, kafka 없음",
      (all(x in _l_svc(_lr, "rabbitmq") for x in ("image: rabbitmq:3.13-management", "collect_statistics_interval 500", '"5673:5672"', '"15673:15672"', "rabbitmq-diagnostics")),
       "kafka" in _lr["compose_recipe"]["services"]), (True, False))
_lb = _l_project(_L_KAFKA_DEP + _L_RABBIT_DEP, "spring.kafka.bootstrap-servers=localhost:19092\nspring.rabbitmq.host=localhost\n",
                 {"K.java": _L_SRC_KAFKA, "R.java": _L_SRC_RABBIT, "S.java": _L_SRC_SCHED},
                 kafka_host_port=29092, rabbit_host_port=25673, rabbit_mgmt_host_port=35673)
check("REQ-217c: 포트 치환(Kafka EXTERNAL·ports, Rabbit 두 포트)",
      (all(x in _l_svc(_lb, "kafka") for x in ("EXTERNAL://:29092", "EXTERNAL://localhost:29092", '["29092:29092"]')),
       all(x in _l_svc(_lb, "rabbitmq") for x in ('"25673:5672"', '"35673:15672"')), "19092" in _l_svc(_lb, "kafka")), (True, True, False))
check("REQ-217c: 기본 포트 19092/5673/15673", (pte.DEFAULT_KAFKA_HOST_PORT, pte.DEFAULT_RABBIT_HOST_PORT, pte.DEFAULT_RABBIT_MGMT_HOST_PORT), (19092, 5673, 15673))
check("REQ-218: listener 섹션(present·brokers·launcher_class)",
      (_lb["listener"]["present"], _lb["listener"]["brokers"], _lb["listener"]["launcher_class"]),
      (True, ["kafka", "rabbitmq"], "org.springframework.boot.loader.launch.PropertiesLauncher"))
_ll = _l_svc(_lb, "listener")
check("REQ-218a: listener = 원래 entrypoint·profiles [listener]·브로커 depends_on·브로커 env·TZ·jacoco",
      all(x in _ll for x in ("profiles: [listener]", 'entrypoint: ["java", "-jar", "/app/app.jar"]', "kafka: { condition: service_healthy }", "rabbitmq: { condition: service_healthy }",
                             "SPRING_KAFKA_BOOTSTRAP_SERVERS: \"kafka:9092\"", "SPRING_RABBITMQ_HOST: \"rabbitmq\"", 'SPRING_RABBITMQ_PORT: "5672"', "TZ: UTC",
                             "SPRING_DATASOURCE_URL:", "JAVA_TOOL_OPTIONS:", "./jacoco-agent:/jacoco")) and "bbtg-override" not in _ll, True)
_li = _l_svc(_lb, "listener-isolated")
check("REQ-218b: listener-isolated = PropertiesLauncher entrypoint + ./bbtg-override:/bbtg:ro + profiles [listener]",
      all(x in _li for x in ("profiles: [listener]", "./bbtg-override:/bbtg:ro", "-Dloader.path=" + pte.LOADER_PATH, "org.springframework.boot.loader.launch.PropertiesLauncher", "SPRING_KAFKA_BOOTSTRAP_SERVERS")), True)
check("REQ-218c: 스케줄 레시피(브로커 탐지) → scheduled·scheduled-inject 둘 다 브로커 env + depends_on",
      (lambda r: all(r.count(x) >= 2 for x in ("SPRING_KAFKA_BOOTSTRAP_SERVERS", "SPRING_RABBITMQ_HOST", "kafka: { condition: service_healthy }")))(_lb["recipes"]["compose_scheduled"]), True)
_ls = _l_project("", "", {"S.java": _L_SRC_SCHED})
check("REQ-218c: 브로커 없음 → 스케줄 레시피에 브로커 env·depends_on 없음, listener·compose_recipe 키 없음",
      (any(x in _ls["recipes"]["compose_scheduled"] for x in ("KAFKA", "RABBIT", "kafka")), "listener" in _ls, "compose_recipe" in _ls), (False, False, False))
check("REQ-218c: 브로커 없는 스케줄 레시피는 기존 렌더와 동일",
      _ls["recipes"]["compose_scheduled"], pte.render_compose_scheduled("mysql", "org.springframework.boot.loader.launch.PropertiesLauncher", "appdb", "app_user", "app_pass"))
_la = _l_project(_L_RABBIT_DEP, "spring.rabbitmq.addresses=h1:5672,h2:5672\n", {"R.java": _L_SRC_RABBIT})
_lad = _l_svc(_la, "listener")
check("REQ-218d: spring.rabbitmq.addresses → SPRING_RABBITMQ_ADDRESSES(HOST/PORT 미사용)",
      ("SPRING_RABBITMQ_ADDRESSES: \"rabbitmq:5672\"" in _lad, "SPRING_RABBITMQ_HOST" in _lad, _la["brokers"][0]["app_config_keys"]), (True, False, ["spring.rabbitmq.addresses"]))
_lsplit = _l_project(_L_KAFKA_DEP, "spring.kafka.consumer.bootstrap-servers=a:9092\nspring.kafka.producer.bootstrap-servers=a:9092\n", {"K.java": _L_SRC_KAFKA})
_lsd = _l_svc(_lsplit, "listener")
check("REQ-218d: Kafka consumer/producer 분리 키 → app_config_keys 모두 + 환경변수로 모두 덮음(기존 app_config_key 유지)",
      (_lsplit["brokers"][0]["app_config_keys"], _lsplit["brokers"][0]["app_config_key"],
       all(x in _lsd for x in ("SPRING_KAFKA_BOOTSTRAP_SERVERS:", "SPRING_KAFKA_CONSUMER_BOOTSTRAP_SERVERS:", "SPRING_KAFKA_PRODUCER_BOOTSTRAP_SERVERS:"))),
      (["spring.kafka.producer.bootstrap-servers", "spring.kafka.consumer.bootstrap-servers"], "spring.kafka.producer.bootstrap-servers", True))
_lnl = _l_project(_L_KAFKA_DEP, "spring.kafka.bootstrap-servers=localhost:19092\n", {"S.java": _L_SRC_SCHED})
check("REQ-218: 리스너 어노테이션 없음 → listener.present false, listener 서비스 없음, kafka 블록은 유지",
      (_lnl["listener"]["present"], "listener" in _lnl["compose_recipe"]["services"], "kafka" in _lnl["compose_recipe"]["services"]), (False, False, True))
if _sh.which("docker"):
    with tempfile.TemporaryDirectory() as _cd3:
        (Path(_cd3) / "c.yml").write_text(_lb["recipes"]["compose_listener"], encoding="utf-8")
        _cfg3 = _spr.run(["docker", "compose", "-f", str(Path(_cd3) / "c.yml"), "--profile", "listener", "config", "--no-interpolate", "--format", "json"], capture_output=True, text=True)
        _svcs = sorted(_js.loads(_cfg3.stdout)["services"]) if _cfg3.returncode == 0 else _cfg3.stderr[-300:]
        check("REQ-217/218: compose_listener 레시피 docker compose config 파싱", _svcs, ["db", "kafka", "listener", "listener-isolated", "rabbitmq", "wiremock"])

_lpg = _l_project(_L_KAFKA_DEP, "spring.kafka.bootstrap-servers=localhost:19092\n", {"K.java": _L_SRC_KAFKA})
_lpg_root = Path(tempfile.mkdtemp())
(_lpg_root / "pom.xml").write_text(_L_POM.replace("mysql-connector-j", "postgresql") % _L_KAFKA_DEP, encoding="utf-8")
(_lpg_root / "src/main/resources").mkdir(parents=True)
(_lpg_root / "src/main/resources/application.properties").write_text("spring.datasource.url=jdbc:postgresql://localhost:5432/appdb\nspring.kafka.bootstrap-servers=localhost:19092\n", encoding="utf-8")
(_lpg_root / "src/main/java/a").mkdir(parents=True)
(_lpg_root / "src/main/java/a/K.java").write_text(_L_SRC_KAFKA, encoding="utf-8")
_lpge = pte.TestEnvDetector(_lpg_root).analyze()
check("REQ-218a / REQ-274: PostgreSQL → listener 있음(postgresql URL), listener-isolated 없음, 경고 있음",
      ("jdbc:postgresql://db:5432/appdb" in _l_svc(_lpge, "listener"), "listener-isolated" in _lpge["compose_recipe"]["services"],
       "PostgreSQL — isolated_instance 미지원(listener-isolated 생략)" in _lpge["listener"].get("warnings", []),
       "listener-isolated" in _lpge["recipes"]["compose_listener"], "postgres:16" in _lpge["recipes"]["compose_listener"],
       '"./init-db:/docker-entrypoint-initdb.d:ro"' in _lpge["recipes"]["compose_listener"]),
      (True, False, True, False, True, True))
if _sh.which("docker"):
    with tempfile.TemporaryDirectory() as _cd4:
        (Path(_cd4) / "c.yml").write_text(_lpge["recipes"]["compose_listener"], encoding="utf-8")
        _cfg4 = _spr.run(["docker", "compose", "-f", str(Path(_cd4) / "c.yml"), "--profile", "listener", "config", "--no-interpolate", "--format", "json"], capture_output=True, text=True)
        check("REQ-274: PostgreSQL compose_listener docker 파싱", sorted(_js.loads(_cfg4.stdout)["services"]) if _cfg4.returncode == 0 else _cfg4.stderr[-300:], ["db", "kafka", "listener", "wiremock"])
        _vols = [v.get("target") for v in _js.loads(_cfg4.stdout)["services"]["db"].get("volumes", [])] if _cfg4.returncode == 0 else []
        check("REQ-274: PostgreSQL db 에 init-db bind 마운트", _vols, ["/docker-entrypoint-initdb.d"])

# ---- Task 12: dbjob 섹션 · compose 서비스 2개 · db-scheduler DDL · PostgreSQL URL (REQ-327, 328, 403d) ----
import json as _djs
import re as _dre
import shutil as _dsh
import subprocess as _dspr
_D_REPO = Path(__file__).resolve().parents[2]
_D_FIX = _D_REPO / "tests" / "springboot-dbjob"
_D_IGNORE = _dsh.ignore_patterns("target", ".bbtg", "build", ".git", "node_modules")
sys.path.insert(0, str(_D_REPO / "skills"))
from common_lib.dbjob_adapters import registry as _dreg  # noqa: E402


def _d_copy(src, name=None):
    dst = Path(tempfile.mkdtemp()) / (name or Path(src).name)
    _dsh.copytree(str(src), str(dst), ignore=_D_IGNORE)
    return dst


# REQ-403d: 골든 — 변경 전 1·2·3a fixture 산출물(analysis_meta 제외)과 같다. 입력은 커밋된 fixture 소스뿐(C16).
_golden = _djs.loads((_SKILL_DIR / "selftest_support" / "golden_compose.json").read_text(encoding="utf-8"))
for _gname, _gexp in sorted(_golden.items()):
    _groot = _d_copy(_D_REPO / "tests" / _gname)
    _gres = _djs.loads(_djs.dumps(pte.TestEnvDetector(_groot).analyze(), ensure_ascii=False).replace(_djs.dumps(str(_groot))[1:-1], "<ROOT>"))
    _gres.pop("analysis_meta", None)
    for _k4d in pte.PROJECT_FIELDS_4D:          # 4d R-18 허용 추가(project.java_release·runtime_image) — 나머지는 골든과 같아야 한다
        _gres.get("project", {}).pop(_k4d, None)
    check("REQ-403d: %s 산출물이 골든과 같다(recipes·서비스 블록 포함)" % _gname,
          _djs.dumps(_gres, sort_keys=True, ensure_ascii=False), _djs.dumps(_gexp, sort_keys=True, ensure_ascii=False))
    check("REQ-403d: %s 에 dbjob 키 없음" % _gname, "dbjob" in _gres, False)

_denv = pte.TestEnvDetector(_d_copy(_D_FIX)).analyze()
_dsec = _denv.get("dbjob") or {}
_dyaml = _denv.get("recipes", {}).get("compose_dbjob", "")
_dsvc = _denv.get("compose_recipe", {}).get("services", {})
check("REQ-327c: dbjob.present · libs[] · ddl · datasource_separate · compose_services · launcher_class",
      (_dsec.get("present"), sorted(x["lib"] for x in _dsec.get("libs", [])), sorted(x["adapter"] for x in _dsec.get("libs", [])),
       _dsec.get("ddl", {}).get("strategy"), _dsec.get("datasource_separate"), _dsec.get("compose_services"),
       _dsec.get("launcher_class")),
      (True, ["dbscheduler", "jobrunr"], ["dbscheduler_v16", "jobrunr_v9"], "files", False, ["dbjob", "dbjob-isolated"],
       "org.springframework.boot.loader.launch.PropertiesLauncher"))
check("REQ-327c: libs[].version 은 빌드 파일 값", {x["lib"]: x["version"] for x in _dsec.get("libs", [])}, {"jobrunr": "9.0.1", "dbscheduler": "16.12.0"})
_dshared, _diso = _dsvc.get("dbjob", ""), _dsvc.get("dbjob-isolated", "")
check("REQ-327a: dbjob — profiles·entrypoint·TZ·jacoco 볼륨, isolated 전용 항목 없음",
      ("profiles: [dbjob]" in _dshared, 'entrypoint: ["java", "-jar", "/app/app.jar"]' in _dshared, "TZ: UTC" in _dshared,
       '"./jacoco-agent:/jacoco"' in _dshared and '"./jacoco-output:/jacoco-output"' in _dshared,
       "bbtg-override" in _dshared, "PropertiesLauncher" in _dshared, "jdbc:mysql://db:3306/dbjobdb?connectionTimeZone=UTC" in _dshared),
      (True, True, True, True, False, False, True))
check("REQ-327a: dbjob-isolated — /bbtg 오버라이드 ro·PropertiesLauncher·restart no·profiles",
      ("./bbtg-override:/bbtg:ro" in _diso, "PropertiesLauncher" in _diso, '-Dloader.path=' in _diso, 'restart: "no"' in _diso,
       "profiles: [dbjob]" in _diso, '"-jar", "/app/app.jar"' in _diso),
      (True, True, True, True, True, False))
check("REQ-327a: compose_dbjob 레시피 — db·wiremock·dbjob·dbjob-isolated 순서, 서비스 키가 줄 머리에 있다",
      [_dm.group(1) for _dm in _dre.finditer(r"(?m)^  ([\w-]+):", _dyaml)], ["db", "wiremock", "dbjob", "dbjob-isolated"])
check("REQ-327a: docker_compose.services 에 dbjob 서비스 포함", [s for s in _denv["docker_compose"]["services"] if s.startswith("dbjob")], ["dbjob", "dbjob-isolated"])

_PG_POM = ("<project><artifactId>pgj</artifactId><parent><artifactId>spring-boot-starter-parent</artifactId><version>3.2.5</version></parent><dependencies>"
           "<dependency><artifactId>postgresql</artifactId></dependency>"
           "<dependency><groupId>com.github.kagkarlsson</groupId><artifactId>db-scheduler-spring-boot-starter</artifactId><version>16.12.0</version></dependency>"
           "</dependencies></project>")
_PG_URL = "spring.datasource.url=jdbc:postgresql://localhost:5432/appdb\n"
_MY_POM = _PG_POM.replace("<artifactId>postgresql</artifactId>", "<artifactId>mysql-connector-j</artifactId>")
_MY_URL = "spring.datasource.url=jdbc:mysql://localhost:3306/appdb\n"


def _d_project(pom, props="", sources=None, extra=None):
    root = Path(tempfile.mkdtemp())
    (root / "pom.xml").write_text(pom, encoding="utf-8")
    (root / "src/main/resources").mkdir(parents=True)
    (root / "src/main/resources/application.properties").write_text(props, encoding="utf-8")
    (root / "src/main/java/a").mkdir(parents=True)
    for fname, text in (sources or {"T.java": "package a; import com.github.kagkarlsson.scheduler.task.helper.Tasks; public class T {}"}).items():
        (root / "src/main/java/a" / fname).write_text(text, encoding="utf-8")
    for rel, text in (extra or {}).items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    return root


_dpg = pte.TestEnvDetector(_d_project(_PG_POM, _PG_URL + "spring.datasource.username=u\nspring.datasource.password=p\n")).analyze()
_dpgy = _dpg.get("recipes", {}).get("compose_dbjob", "")
check("REQ-327b: PostgreSQL — dbjob-isolated 생략 · 경고 · URL ?options=-c%20TimeZone=UTC",
      ("dbjob-isolated" in _dpg["compose_recipe"]["services"], "dbjob-isolated" in _dpgy, _dpg["dbjob"]["compose_services"],
       any("isolated" in w for w in _dpg["dbjob"].get("warnings", [])),
       "jdbc:postgresql://db:5432/appdb?options=-c%20TimeZone=UTC" in _dpg["compose_recipe"]["services"]["dbjob"],
       "postgres:16" in _dpgy),
      (False, False, ["dbjob"], True, True, True))
check("REQ-327b: PostgreSQL DDL 은 postgresql 렌더 결과", (_dpg["dbjob"]["ddl"]["strategy"], _dpg["dbjob"]["ddl"]["file"]),
      ("files", "docker/init-db/04-dbscheduler-postgresql.sql"))
_dpgd = Path(tempfile.mkdtemp())
_dpg_root = _d_project(_PG_POM, _PG_URL)
_dpgenv = pte.TestEnvDetector(_dpg_root).analyze()
_dpgw = pte.write_dbjob_ddl(_dpgenv, _dpg_root, _dpgd)
check("REQ-327b: PostgreSQL --write-ddl → 04-dbscheduler-postgresql.sql (create table scheduled_tasks)",
      (sorted(p.name for p in _dpgd.iterdir()), "create table scheduled_tasks" in (_dpgd / "04-dbscheduler-postgresql.sql").read_text(encoding="utf-8")),
      (["04-dbscheduler-postgresql.sql"], True))

# REQ-328a: fixture + --write-ddl → 04-dbscheduler-mysql.sql 가 어댑터 ddl().rendered 와 같다 (CLI 전체 경로)
_dfx = _d_copy(_D_FIX)
_dout = Path(tempfile.mkdtemp()) / "init-db"
_dproc = _dspr.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--path", str(_dfx), "--write-ddl", str(_dout)], capture_output=True, text=True)
_dexp = _dreg.by_id("dbscheduler_v16")().ddl("mysql", None, [])["rendered"]
check("REQ-328a: --write-ddl → 04-dbscheduler-mysql.sql == 어댑터 ddl().rendered (CLI 종료 0)",
      (_dproc.returncode, (_dout / "04-dbscheduler-mysql.sql").read_text(encoding="utf-8") if (_dout / "04-dbscheduler-mysql.sql").exists() else None), (0, _dexp))
check("REQ-328c: JobRunr 용 DDL 파일은 쓰지 않는다 — 04-dbscheduler-mysql.sql 만", sorted(p.name for p in _dout.iterdir()) if _dout.exists() else None, ["04-dbscheduler-mysql.sql"])
check("REQ-328a: 렌더 결과에 자리표시자 {tasks} 가 남지 않고 실제 이름", ("{tasks}" in _dexp, "scheduled_tasks" in _dexp), (False, True))
_dmarenv = pte.TestEnvDetector(_d_project(_PG_POM.replace("<artifactId>postgresql</artifactId>", "<artifactId>mariadb-java-client</artifactId>"),
                                          "spring.datasource.url=jdbc:mariadb://localhost:3306/appdb\n")).analyze()
check("REQ-328a: MariaDB → 04-dbscheduler-mariadb.sql 파일명", _dmarenv["dbjob"]["ddl"]["file"], "docker/init-db/04-dbscheduler-mariadb.sql")
check("REQ-327a: MariaDB URL 은 timezone=UTC", "jdbc:mariadb://db:3306/appdb?timezone=UTC" in _dmarenv["compose_recipe"]["services"]["dbjob"], True)

# REQ-328b: 앱 마이그레이션이 테이블을 만들면 app_migration, 파일을 쓰지 않는다
_dmig_cases = {
    "Flyway SQL": {"src/main/resources/db/migration/V1__init.sql": "CREATE TABLE IF NOT EXISTS `scheduled_tasks` (task_name varchar(100));"},
    "Liquibase XML": {"src/main/resources/db/changelog/db.changelog-master.xml": '<databaseChangeLog><changeSet id="1" author="a"><createTable tableName="scheduled_tasks"><column name="x" type="int"/></createTable></changeSet></databaseChangeLog>'},
    "Liquibase YAML": {"src/main/resources/db/changelog/db.changelog-master.yaml": "databaseChangeLog:\n  - changeSet:\n      id: 1\n      author: a\n      changes:\n        - createTable:\n            tableName: scheduled_tasks\n            columns: []\n"},
}
for _dlabel, _dextra in _dmig_cases.items():
    _dr = _d_project(_PG_POM, _PG_URL, extra=_dextra)
    _de = pte.TestEnvDetector(_dr).analyze()
    _dd2 = Path(tempfile.mkdtemp())
    _dw = pte.write_dbjob_ddl(_de, _dr, _dd2)
    check("REQ-328b: %s 가 scheduled_tasks 를 만들면 app_migration · 파일 없음" % _dlabel,
          (_de["dbjob"]["ddl"]["strategy"], _de["dbjob"]["ddl"]["file"], list(_dd2.iterdir()), _dw["written"]), ("app_migration", None, [], []))
check("REQ-328b: 무관한 마이그레이션이면 files 유지",
      pte.TestEnvDetector(_d_project(_PG_POM, _PG_URL, extra={"src/main/resources/db/migration/V1__init.sql": "CREATE TABLE orders (id int);"})).analyze()["dbjob"]["ddl"]["strategy"], "files")
_dmig_prefix = _d_project(_PG_POM, _PG_URL + "db-scheduler.table-name=my_tasks\n",
                          extra={"src/main/resources/db/migration/V1__init.sql": "CREATE TABLE scheduled_tasks (id int);"})
check("REQ-328b: 마이그레이션 테이블 비교는 meta 의 실제 이름(db-scheduler.table-name)으로 한다",
      pte.TestEnvDetector(_dmig_prefix).analyze()["dbjob"]["ddl"]["strategy"], "files")
_dren = Path(tempfile.mkdtemp())
_dpfx_root = _d_project(_PG_POM, _PG_URL + "db-scheduler.table-name=my_tasks\n")
pte.write_dbjob_ddl(pte.TestEnvDetector(_dpfx_root).analyze(), _dpfx_root, _dren)
check("REQ-328a: 렌더 결과는 실제 테이블 이름 사용", "create table my_tasks" in (_dren / "04-dbscheduler-postgresql.sql").read_text(encoding="utf-8"), True)

# REQ-328d: isolation.db_per_test.ddl_files 에 업무 DDL 과 04-dbscheduler-<db>.sql
_ddp = _denv.get("isolation", {}).get("db_per_test", {})
check("REQ-328d: ddl_files = 업무 DDL + 04-dbscheduler-mysql.sql, ddl_strategy files",
      (_ddp.get("ddl_files"), _ddp.get("ddl_strategy"), _ddp.get("supported")),
      (["docker/init-db/00-init-schema.sql", "docker/init-db/04-dbscheduler-mysql.sql"], "files", True))
_FLY_POM = _PG_POM.replace("</dependencies>", "<dependency><artifactId>flyway-core</artifactId></dependency></dependencies>")
_dappm = pte.TestEnvDetector(_d_project(_FLY_POM, _PG_URL, extra={"src/main/resources/db/migration/V1__init.sql": "CREATE TABLE x (id int);"})).analyze()
check("REQ-328d: 업무가 app_migration 이어도 04-… 는 ddl_files 에 포함(인프라 DDL)",
      _dappm["isolation"]["db_per_test"]["ddl_files"], ["docker/init-db/04-dbscheduler-postgresql.sql"])
check("REQ-328d: 이미 마이그레이션이 만들면 04-… 제외",
      pte.TestEnvDetector(_d_project(_FLY_POM, _PG_URL, extra={"src/main/resources/db/migration/V1__init.sql": "CREATE TABLE scheduled_tasks (id int);"})).analyze()["isolation"]["db_per_test"]["ddl_files"], [])

# datasource_separate → 격리 불가
_dsep = pte.TestEnvDetector(_d_project(
    _MY_POM.replace("com.github.kagkarlsson", "org.jobrunr").replace("db-scheduler-spring-boot-starter", "jobrunr-spring-boot-3-starter").replace("16.12.0", "9.0.1"),
    _MY_URL + "jobrunr.database.datasource=jobDs\n",
    sources={"T.java": "package a; import org.jobrunr.jobs.annotations.Recurring; public class T {}"})).analyze()
check("REQ-327c: jobrunr.database.datasource 지정 → datasource_separate true · db_per_test 미지원",
      (_dsep["dbjob"]["datasource_separate"], _dsep["isolation"]["db_per_test"]["supported"]), (True, False))
_dsep2 = pte.TestEnvDetector(_d_project(
    _MY_POM, _MY_URL,
    sources={"T.java": "package a; import com.github.kagkarlsson.scheduler.boot.config.DbSchedulerCustomizer; public class T implements DbSchedulerCustomizer { public java.util.Optional<javax.sql.DataSource> dataSource() { return null; } }"})).analyze()
check("REQ-327c: DbSchedulerCustomizer.dataSource() 재정의 → datasource_separate true", _dsep2["dbjob"]["datasource_separate"], True)

# 신호 없는 프로젝트 · 라이브러리 하나만 있는 프로젝트
_dnone = pte.TestEnvDetector(_d_project(_PG_POM.replace("db-scheduler-spring-boot-starter", "spring-boot-starter-web"), "", sources={"T.java": "package a; public class T {}"})).analyze()
check("REQ-403d: dbjob 신호 없으면 dbjob 키와 compose_dbjob 레시피 없음", ("dbjob" in _dnone, "compose_dbjob" in _dnone.get("recipes", {}), "isolation" in _dnone), (False, False, False))
_djr_root = _d_project(
    _PG_POM.replace("com.github.kagkarlsson", "org.jobrunr").replace("db-scheduler-spring-boot-starter", "jobrunr-spring-boot-3-starter").replace("16.12.0", "9.0.1"),
    _PG_URL, sources={"T.java": "package a; public class T {}"})
_djr = pte.TestEnvDetector(_djr_root).analyze()
_djrd = Path(tempfile.mkdtemp())
_djrw = pte.write_dbjob_ddl(_djr, _djr_root, _djrd)
check("REQ-328c: JobRunr 만 → ddl.strategy library_auto · 파일 없음 · ddl_files 에 04 없음",
      (_djr["dbjob"]["ddl"]["strategy"], _djr["dbjob"]["ddl"]["file"], _djrw["written"], list(_djrd.iterdir()),
       any("04-" in f for f in _djr["isolation"]["db_per_test"]["ddl_files"])), ("library_auto", None, [], [], False))
# 스케줄과 공존 시 기존 isolation 에 04 만 덧붙인다
_dco = pte.TestEnvDetector(_d_project(
    _MY_POM, _MY_URL,
    sources={"T.java": "package a; import com.github.kagkarlsson.scheduler.task.helper.Tasks; @EnableScheduling public class T { @Scheduled(fixedDelay = 1000) public void t() {} }"})).analyze()
check("REQ-328d: 2차 스케줄과 공존 — ddl_files 에 업무 DDL·04 한 번씩, scheduled 서비스도 유지",
      (_dco["isolation"]["db_per_test"]["ddl_files"], "scheduled" in _dco, sorted(_dco["recipes"])),
      (["docker/init-db/00-init-schema.sql", "docker/init-db/04-dbscheduler-mysql.sql"], True, ["compose_dbjob", "compose_scheduled"]))
_dweird = pte.TestEnvDetector(_d_project(_PG_POM.replace("<artifactId>postgresql</artifactId>", "<artifactId>ojdbc8</artifactId>"),
                                         "spring.datasource.url=jdbc:oracle:thin:@//h:1521/x\n")).analyze()
check("REQ-327b: 미지원 DB(oracle) — compose 레시피 없음 + 경고",
      ("compose_dbjob" in _dweird.get("recipes", {}), any("MySQL" in w for w in _dweird["dbjob"].get("warnings", []))), (False, True))
_dq = pte.render_dbjob_blocks("mysql", "L", "d", "u", "p$x")["dbjob"]
check("REQ-327a: render_dbjob_blocks — 특수문자 비밀번호 JSON 인용 + $$", (pte._yaml_str("p$x") in _dq, "p$x" in _dq), (True, False))


if _sh.which("docker"):
    for _dlbl, _dyml, _dexpect in (("MySQL", _dyaml, ["db", "dbjob", "dbjob-isolated", "wiremock"]), ("PostgreSQL", _dpgy, ["db", "dbjob", "wiremock"])):
        with tempfile.TemporaryDirectory() as _dcd:
            (Path(_dcd) / "c.yml").write_text(_dyml, encoding="utf-8")
            _dcfg = _spr.run(["docker", "compose", "-f", str(Path(_dcd) / "c.yml"), "--profile", "dbjob", "config", "--no-interpolate", "--format", "json"], capture_output=True, text=True)
            check("REQ-327: %s compose_dbjob docker 파싱 · 서비스 집합" % _dlbl, sorted(_js.loads(_dcfg.stdout)["services"]) if _dcfg.returncode == 0 else _dcfg.stderr[-300:], _dexpect)
    check("REQ-327b: PostgreSQL URL 이 docker 파싱 후에도 %20 원문 유지",
          _js.loads(_spr.run(["docker", "compose", "-f", "/dev/stdin", "--profile", "dbjob", "config", "--no-interpolate", "--format", "json"], input=_dpgy, capture_output=True, text=True).stdout)
          ["services"]["dbjob"]["environment"]["SPRING_DATASOURCE_URL"], "jdbc:postgresql://db:5432/appdb?options=-c%20TimeZone=UTC")

# ---- Task 12 fix round 1: 사용자 지정 마이그레이션 위치(I1) · unknown DDL 격리 불가(I2) · 어댑터 없는 탐지(M2) ----
_MIG_SQL = "CREATE TABLE scheduled_tasks (id int);"
_dcus = pte.TestEnvDetector(_d_project(_FLY_POM, _PG_URL + "spring.flyway.locations=classpath:db/custom\n",
                                       extra={"src/main/resources/db/custom/V1__t.sql": _MIG_SQL})).analyze()["dbjob"]
check("I1: spring.flyway.locations 사용자 위치를 읽어 app_migration, 경고 없음", (_dcus["ddl"]["strategy"], [w for w in _dcus.get("warnings", []) if "중복" in w or "읽지" in w]), ("app_migration", []))
_dfs = _d_project(_FLY_POM, _PG_URL + "spring.flyway.locations=filesystem:sql/mig\n", extra={"sql/mig/V1__t.sql": _MIG_SQL})
check("I1: filesystem: 위치(프로젝트 안)도 읽는다", pte.TestEnvDetector(_dfs).analyze()["dbjob"]["ddl"]["strategy"], "app_migration")
_dlq = pte.TestEnvDetector(_d_project(
    _PG_POM.replace("</dependencies>", "<dependency><artifactId>liquibase-core</artifactId></dependency></dependencies>"),
    _PG_URL + "spring.liquibase.change-log=classpath:cfg/master.yaml\n",
    extra={"src/main/resources/cfg/master.yaml": "databaseChangeLog:\n  - changeSet:\n      id: 1\n      changes:\n        - createTable:\n            tableName: scheduled_tasks\n"})).analyze()["dbjob"]
check("I1: spring.liquibase.change-log 사용자 위치를 읽는다", _dlq["ddl"]["strategy"], "app_migration")
_dbad = pte.TestEnvDetector(_d_project(_FLY_POM, _PG_URL + "spring.flyway.locations=classpath:db/nope\n")).analyze()["dbjob"]
check("I1: 읽을 수 없는 위치 -> files 유지 + 중복 가능 경고",
      (_dbad["ddl"]["strategy"], any("읽지 못함" in w for w in _dbad["warnings"]), any("중복될 수 있음" in w for w in _dbad["warnings"])), ("files", True, True))
_dout2 = pte.TestEnvDetector(_d_project(_FLY_POM, _PG_URL + "spring.flyway.locations=../outside\n")).analyze()["dbjob"]
check("I1: 프로젝트 밖 위치는 읽지 않고 경고", any("읽지 못함" in w for w in _dout2["warnings"]), True)
_djm = pte.TestEnvDetector(_d_project(_FLY_POM, _PG_URL, sources={
    "T.java": "package a; import com.github.kagkarlsson.scheduler.task.helper.Tasks; public class T {}",
    "V2__J.java": "package a; public class V2__J extends org.flywaydb.core.api.migration.BaseJavaMigration {}"})).analyze()["dbjob"]
check("I1: Java 기반 Flyway 마이그레이션 -> 경고", any("Java 기반" in w for w in _djm["warnings"]) and any("중복될 수 있음" in w for w in _djm["warnings"]), True)
check("I1: Flyway/Liquibase 없는 프로젝트는 중복 경고 없음",
      any("중복" in w for w in pte.TestEnvDetector(_d_project(_PG_POM, _PG_URL)).analyze()["dbjob"].get("warnings", [])), False)

_dunk = pte.TestEnvDetector(_d_project(_PG_POM, _PG_URL + "db-scheduler.table-name=bad name;\n")).analyze()
_dq2 = _dunk["isolation"]["db_per_test"]
check("I2: ddl.per_lib unknown -> db_per_test supported false + reason (새 섹션)",
      (_dunk["dbjob"]["ddl"]["per_lib"]["dbscheduler"], _dq2["supported"], "DDL 렌더 불가" in (_dq2["reason"] or "")), ("unknown", False, True))
_dunk2 = pte.TestEnvDetector(_d_project(_MY_POM, _MY_URL + "db-scheduler.table-name=bad name;\n", sources={
    "T.java": "package a; import com.github.kagkarlsson.scheduler.task.helper.Tasks; @EnableScheduling public class T { @Scheduled(fixedDelay = 1000) public void t() {} }"})).analyze()
check("I2: 2차 스케줄과 공존 시에도 supported false + reason (병합 분기)",
      (_dunk2["isolation"]["db_per_test"]["supported"], "DDL 렌더 불가" in (_dunk2["isolation"]["db_per_test"]["reason"] or "")), (False, True))

_orig_select = _dreg.select
_dreg.select = lambda lib, version, boot_major, forced_id=None, startup=None: {"adapter": None, "generation_reasons": ["unsupported_version: %s 등록 어댑터 없음" % lib], "warnings": [], "confirmed": False}
try:
    _dm2 = pte.TestEnvDetector(_d_project(_PG_POM, _PG_URL)).analyze()
finally:
    _dreg.select = _orig_select
check("M2: 어댑터 선택 실패여도 dbjob 섹션(present true, libs [], 경고) + 격리 불가",
      (_dm2["dbjob"]["present"], _dm2["dbjob"]["libs"], any("unsupported_version" in w for w in _dm2["dbjob"]["warnings"]),
       _dm2["dbjob"]["compose_services"], _dm2["isolation"]["db_per_test"]["supported"]), (True, [], True, [], False))

# 최종 리뷰 T12: 이 selftest 소스 자체가 잘못된 이스케이프(SyntaxWarning) 없이 컴파일된다
import warnings as _warn  # noqa: E402
with _warn.catch_warnings():
    _warn.simplefilter("error")
    try:
        compile(Path(__file__).read_text(encoding="utf-8"), str(__file__), "exec"); _clean_compile = True
    except SyntaxError:
        _clean_compile = False
check("T12: selftest 소스에 잘못된 이스케이프 없음 (경고=오류로 컴파일)", _clean_compile, True)


# ─── 4a 비 Boot 컨테이너화 (REQ-526) ───
import importlib.util as _ilu  # noqa: E402
_rp_spec = _ilu.spec_from_file_location("pte_render_plain", Path(__file__).resolve().parent / "render_plain.py")
render_plain = _ilu.module_from_spec(_rp_spec)
_rp_spec.loader.exec_module(render_plain)
_REPO = Path(__file__).resolve().parents[2]
_head = pte._compose_head("mysql", "", "plaindb", "plain_user", "plain_pass")
_cmp = render_plain.render_compose(_head, ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"])
check("REQ-526d: db·wiremock 은 default + bbtg-sandbox, batch 는 bbtg-sandbox 만, 네트워크는 internal",
      (_cmp.count("    networks: [default, bbtg-sandbox]\n"), "    networks: [bbtg-sandbox]\n" in _cmp, _cmp.endswith("networks:\n  bbtg-sandbox: { internal: true }\n")), (2, True, True))
check("REQ-526a: 엔트리포인트·JaCoCo 볼륨·JAVA_TOOL_OPTIONS 치환", ('entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]' in _cmp,
      '"./jacoco-agent:/jacoco"' in _cmp, "JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}" in _cmp, "profiles: [batch]" in _cmp), (True, True, True, True))
check("REQ-526a: E-2 기본 overlay 볼륨 없음", "bbtg-overlay:/bbtg-overlay" in _cmp, False)
try:
    render_plain.attach_sandbox("services:\n  other:\n    image: x\n")
    _sb_err = False
except ValueError:
    _sb_err = True
check("REQ-526d: db·wiremock 없는 머리 → ValueError", _sb_err, True)
check("REQ-526a: Dockerfile — copy_dependencies 는 lib 복사, runnable_jar 는 jar 만",
      (render_plain.render_dockerfile({"strategy": "copy_dependencies"}, "plain-batch-1.0.0-SNAPSHOT.jar"), render_plain.render_dockerfile({"strategy": "runnable_jar"}, "p.jar")),
      ("FROM eclipse-temurin:17-jre\nCOPY target/plain-batch-1.0.0-SNAPSHOT.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n", "FROM eclipse-temurin:17-jre\nCOPY target/p.jar /app/app.jar\n"))
_pdet = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain")
_pout = _pdet.analyze()
check("REQ-526a: spring-batch-plain → runtime 섹션(정적 예측)", ((_pout.get("runtime") or {}).get("runtime"), (_pout.get("runtime") or {}).get("strategy"),
      ((_pout.get("runtime") or {}).get("checks") or {}).get("resolved"), (_pout.get("runtime") or {}).get("container_db")),
      ("spring", "copy_dependencies", False, {"url": "jdbc:mysql://db:3306/plaindb?connectionTimeZone=UTC", "user": "plain_user", "password": "plain_pass"}))
check("REQ-526a: recipes.compose_batch_plain·dockerfile_batch_plain", ("bbtg-sandbox" in ((_pout.get("recipes") or {}).get("compose_batch_plain") or ""),
      (_pout.get("recipes") or {}).get("dockerfile_batch_plain")), (True, "FROM eclipse-temurin:17-jre\nCOPY target/plain-batch-1.0.0-SNAPSHOT.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n"))
check("REQ-526c: Boot fixture 출력에 runtime 키 없음", "runtime" in pte.TestEnvDetector(_REPO / "tests" / "springboot-batch").analyze(), False)
_gdet = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain")
_gdet.build_system = "gradle"
_gsec = _gdet.detect_runtime({"type": "mysql"})
# 4d: build_system 을 바깥에서 gradle 로 바꾼 사본은 load()(레이아웃)를 거치지 않아 Java 수준을 판정할 수 없다 → java_level_unknown: 도 붙는다(fail closed, §6.1)
# 4d Task 15: Gradle 은 지원 집합(forms.SUPPORTED_BUILDS) — build_unsupported: 는 더 붙지 않고 java_level_unknown: 만 막는다
check("REQ-526a: Gradle 비 Boot (레이아웃 없는 사본) → java_level_unknown: 만, classpath 판정 없음 (G-I1 갱신)",
      ([u.split(":")[0] for u in _gsec.get("unsupported", [])], "strategy" in _gsec), (["java_level_unknown"], False))
# ─── 4d Task 15 fix round 1: Gradle 비 Boot --resolve-classpath·Ant/Eclipse 임시 사유 (Task 17·19·20 전 fail closed) ───
import shutil as _sh15f
from common_lib.build_adapters.base import BuildOptions  # noqa: E402
_g15 = Path(tempfile.mkdtemp(prefix="pte-t15f-")) / "gapp"
_sh15f.copytree(_REPO / "tests" / "spring-batch-plain", _g15, ignore=_sh15f.ignore_patterns("target", ".bbtg", "pom.xml"))
for _n in ("build.gradle", "settings.gradle"):
    _sh15f.copy(_REPO / "tests/variants/gradle-batch-plain" / _n, _g15 / _n)
_calls15 = []


def _fake15(cmd, cwd, timeout=900):
    _calls15.append([str(c) for c in cmd])
    _jar15 = Path(cwd) / "build" / "libs" / "gapp-1.0.jar"
    _jar15.parent.mkdir(parents=True, exist_ok=True)
    _jar15.write_bytes(b"PK")
    return 0, ""


_gd15 = pte.TestEnvDetector(_g15, resolve_classpath=True)
_gd15.cp_runner = _fake15
_gr15 = _gd15.analyze().get("runtime") or {}
_gs15 = pte.TestEnvDetector(_g15).analyze().get("runtime") or {}
_init15 = str((_REPO / "skills/common_lib/build_adapters/gradle/bbtg-init.gradle").resolve())
check("REQ-587a: gradle non-Boot --resolve-classpath → runs bbtgCopyRuntimeLibs through the runner (no interim reason, no mvn); static prediction unaffected",
      (_gr15.get("unsupported"), [c[1:] for c in _calls15], _gr15.get("lib_dir"), _gr15.get("jar"), _gs15.get("unsupported"), _gs15.get("lib_dir")),
      (None, [["-q", "--init-script", _init15, "bbtgCopyRuntimeLibs"]], "build/bbtg-lib", "build/libs/gapp-1.0.jar", None, "build/bbtg-lib"))
_la15 = Path(tempfile.mkdtemp(prefix="pte-t15a-")) / "legacy-ant"
_sh15f.copytree(_REPO / "tests" / "variants" / "legacy-ant", _la15)
_lr15 = pte.TestEnvDetector(_la15, build_opts=BuildOptions(java_release=8)).analyze().get("runtime") or {}
_lr19 = pte.TestEnvDetector(_la15).analyze().get("runtime") or {}
check("REQ-597a: legacy-ant (Task 19 Ant adapter) → static copy_dependencies, lib .bbtg/build/lib, app build/legacy-ant.jar, explicit -cp entrypoint, java 8 (layout / --java-release 8 user_flag), no unsupported",
      (_lr15.get("unsupported"), _lr15.get("strategy"), _lr15.get("lib_dir"), _lr15.get("app_artifact"), _lr15.get("entrypoint"),
       _lr15.get("java_release"), _lr15.get("java_release_source"), _lr19.get("unsupported"), _lr19.get("java_release"), _lr19.get("java_release_source"),
       _lr19.get("runtime_image"), [m.get("source_roots") for m in _lr19.get("modules") or []],
       [w for w in (_lr19.get("build_evidence") or {}).get("warnings") or [] if w.startswith("layout_fallback:")]),
      (None, "copy_dependencies", ".bbtg/build/lib", "build/legacy-ant.jar", ["java", "-cp", "/bbtg-overlay:/app/app.jar"],
       8, "user_flag", None, 8, _lr19.get("java_release_source"), "eclipse-temurin:8-jre", [["src"]], []))
_psec = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain").detect_runtime({"type": "postgresql"})
check("REQ-526a: PostgreSQL 비 Boot → unsupported dialect_unsupported: (G-I2)",
      ([u.split(":")[0] for u in _psec.get("unsupported", [])], _psec.get("db_type")), (["dialect_unsupported"], "postgresql"))
_calls = []


def _fake_cp_runner(cmd, cwd, timeout=900):
    _calls.append(cmd)
    return 0, ""


_pres = pte.TestEnvDetector(_REPO / "tests" / "spring-batch-plain", resolve_classpath=True)
_pres.cp_runner = _fake_cp_runner
_rsec = _pres.detect_runtime({"type": "mysql"})
check("REQ-526a: --resolve-classpath — jar 없음 → copy-dependencies 실행, resolved=true", (_rsec["strategy"], _rsec["checks"]["resolved"], _calls[-1][:2]),
      ("copy_dependencies", True, ["mvn", "-q"]))


# ─── Task 10 fix round 1 ───
try:
    render_plain.attach_sandbox("services:\n  other:\n    image: x\n")
    _se_cls = None
except Exception as _e:  # noqa: BLE001
    _se_cls = (type(_e).__name__, isinstance(_e, ValueError))
check("REQ-526d: 샌드박스 렌더링 실패는 전용 SandboxError(ValueError)", _se_cls, ("SandboxError", True))
_stale_root = Path(tempfile.mkdtemp())
_stale_path = _stale_root / ".bbtg" / "artifacts" / "test-env" / "runtime.json"
_stale_path.parent.mkdir(parents=True)
_stale_path.write_text("{}", encoding="utf-8")
pte.save_runtime({"project": {"name": "x"}}, _stale_root)
check("REQ-526b: runtime 섹션이 없는 분석은 이전 runtime.json 을 지운다", _stale_path.exists(), False)
pte.save_runtime({"runtime": {"runtime": "spring"}}, _stale_root)
check("REQ-526b: runtime 섹션이 있으면 runtime.json 을 쓴다", _stale_path.is_file(), True)
# 4b Task 13 fix(Ruling Minor 5): runtime.json 에 jar 내용 다이제스트 — run-scheduled-job 이 stale jar 를 거부한다. jar 가 없으면 키 없음, 분석 결과(골든 대상)는 불변
import zipfile as _zf13  # noqa: E402
(_stale_root / "target").mkdir()
with _zf13.ZipFile(_stale_root / "target" / "app.jar", "w") as _z13:
    _z13.writestr("a/A.class", b"v1")
_rt13 = {"runtime": {"runtime": "spring", "jar": "target/app.jar"}}
pte.save_runtime(_rt13, _stale_root)
_saved13 = _js.loads(_stale_path.read_text(encoding="utf-8"))
from common_lib.coverage_tools import jar_content_digest as _jcd13  # noqa: E402
check("REQ-526b: runtime.json jar_digest = jar_content_digest(jar), 분석 결과 dict 는 바뀌지 않음",
      (_saved13.get("jar_digest"), _jcd13(_stale_root / "target" / "app.jar") is not None, "jar_digest" in _rt13["runtime"]),
      (_jcd13(_stale_root / "target" / "app.jar"), True, False))
pte.save_runtime({"runtime": {"runtime": "spring", "jar": "target/missing.jar"}}, _stale_root)
check("REQ-526b: jar 가 없으면 runtime.json 에 jar_digest 를 쓰지 않는다", "jar_digest" in _js.loads(_stale_path.read_text(encoding="utf-8")), False)
check("REQ-526a: __main__ 은 SandboxError·ClasspathError(·4d BuildFailed·ModuleSelectionError) 만 잡는다 (소스 확인)",
      ("except (ClasspathError, BuildFailed, render_plain.SandboxError, ModuleSelectionError)" in (_SKILL_DIR / "cli.py").read_text(encoding="utf-8"), "except (ClasspathError, ValueError)" in (_SKILL_DIR / "cli.py").read_text(encoding="utf-8")), (True, False))


# ─── 4b Task 11: 비 Boot scheduled 서비스·Quartz DDL·WireMock 별칭·게이트 일반화 (spec §6.2·§6.3·§13 후속 7·8) ───
import json as _json4b  # noqa: E402
import re as _re4b  # noqa: E402
import shutil as _sh4b  # noqa: E402

_EP = ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]


def _svc_block(compose, name):
    m = _re4b.search(r"^  %s:\n((?:    .*\n|\n)*)" % _re4b.escape(name), compose, _re4b.M)
    return m.group(1) if m else None


def _copy_fixture(name):
    dst = Path(tempfile.mkdtemp()) / name
    _sh4b.copytree(_REPO / "tests" / name, dst, ignore=_sh4b.ignore_patterns("target", ".bbtg", "docker"))
    return dst


_ss = render_plain.render_scheduled_service(_EP)
check("REQ-526a: non-Boot scheduled service renders java -cp entry and sandbox only",
      (_ss.startswith("  scheduled:\n"), "    profiles: [scheduled]\n" in _ss, "    restart: \"no\"\n" in _ss,
       "    networks: [bbtg-sandbox]\n" in _ss, 'entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]' in _ss,
       "JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}" in _ss, '"./jacoco-agent:/jacoco", "./jacoco-output:/jacoco-output"' in _ss,
       "bbtg-overlay:/bbtg-overlay" in _ss, "-jar" in _ss),
      (True, True, True, True, True, True, True, False, False))
_both = render_plain.render_compose(_head, _EP, services=("batch", "scheduled"))
check("REQ-526a: render_compose(batch, scheduled) — 두 서비스 모두 bbtg-sandbox 만, 네트워크 internal 한 번",
      ((_svc_block(_both, "batch") or "").count("    networks: [bbtg-sandbox]\n"), (_svc_block(_both, "scheduled") or "").count("    networks: [bbtg-sandbox]\n"),
       _both.count("networks:\n  bbtg-sandbox: { internal: true }\n"), _both.endswith("networks:\n  bbtg-sandbox: { internal: true }\n")),
      (1, 1, 1, True))
check("REQ-526a: render_compose 기본(batch 만) 은 4a 출력과 같다", render_plain.render_compose(_head, _EP), _cmp)
_err_svc = None
try:
    render_plain.render_compose(_head, _EP, services=("scheduled-inject",))
except ValueError as _e:
    _err_svc = type(_e).__name__
check("REQ-526a: render_compose 는 batch·scheduled 밖의 서비스 이름을 거부", _err_svc, "ValueError")

# REQ-541b: WireMock 샌드박스 별칭
_al = render_plain.attach_wiremock_aliases(render_plain.attach_sandbox(_head), ["legacy-partner", "billing.internal"])
_wm = _svc_block(_al, "wiremock") or ""
check("REQ-541b: wiremock alias on sandbox network",
      ('      bbtg-sandbox: { aliases: ["legacy-partner", "billing.internal"] }\n' in _wm, "      default: {}\n" in _wm,
       "    networks: [default, bbtg-sandbox]\n" in _wm, (_svc_block(_al, "db") or "").count("    networks: [default, bbtg-sandbox]\n")),
      (True, True, False, 1))
check("REQ-541b: 별칭이 없으면 머리를 바꾸지 않는다", render_plain.attach_wiremock_aliases(render_plain.attach_sandbox(_head), []), render_plain.attach_sandbox(_head))
_al_err = []
for _bad_head, _bad_hosts in ((_head, ["legacy-partner"]), (render_plain.attach_sandbox(_head), ["bad host"]),
                              (render_plain.attach_sandbox(_head), ["db"])):
    try:
        render_plain.attach_wiremock_aliases(_bad_head, _bad_hosts)
        _al_err.append(None)
    except render_plain.SandboxError:
        _al_err.append("SandboxError")
check("REQ-541b: 샌드박스 없는 머리·YAML 에 못 넣는 이름·compose 서비스 이름과 겹치는 별칭 → SandboxError",
      _al_err, ["SandboxError", "SandboxError", "SandboxError"])

# 게이트 일반화 + 실행기 전용 plain 앱 (java-executor)
_jx_out = pte.TestEnvDetector(_REPO / "tests" / "java-executor").analyze()
_jx_rt = _jx_out.get("runtime") or {}
check("REQ-526a: gate uses nonboot_signals_present (executor-only plain app gets runtime section)",
      (_jx_rt.get("runtime"), (_jx_out.get("batch") or {}).get("present"), _jx_rt.get("services")), ("plain", False, ["scheduled"]))
_jx_cmp = (_jx_out.get("recipes") or {}).get("compose_scheduled_plain") or ""
check("REQ-541b: java-executor — 하드코딩 http://legacy-partner:8080 → runtime.wiremock_aliases·compose 별칭",
      (_jx_rt.get("wiremock_aliases"), 'bbtg-sandbox: { aliases: ["legacy-partner"] }' in (_svc_block(_jx_cmp, "wiremock") or "")),
      (["legacy-partner"], True))
check("REQ-526a: no scheduled-inject for non-Boot",
      ((_jx_out.get("scheduled") or {}).get("compose_services"), (_jx_out.get("scheduled") or {}).get("inject_service"),
       "scheduled-inject" in _jx_out["docker_compose"]["services"], "scheduled-inject" in _jx_cmp,
       "compose_scheduled" in (_jx_out.get("recipes") or {}), "compose_batch_plain" in (_jx_out.get("recipes") or {})),
      (["scheduled"], None, False, False, False, False))
check("REQ-526a: java-executor scheduled 서비스는 java -cp 엔트리·샌드박스만, Boot 로더 리터럴 없음",
      ("    networks: [bbtg-sandbox]\n" in (_svc_block(_jx_cmp, "scheduled") or ""), 'entrypoint: ["java", "-cp", "/bbtg-overlay:' in _jx_cmp,
       any(t in _jx_cmp for t in ("BOOT-INF", "PropertiesLauncher", "-jar"))), (True, True, False))
check("REQ-526a: 상주형 비 Boot 는 db_per_test 격리", ((_jx_out.get("isolation") or {}).get("db_per_test") or {}).get("supported"), True)

# REQ-540a: 비 Boot JDBC Quartz → 03-quartz DDL
for _qfx, _qrt in (("java-quartz", "plain"), ("spring-quartz-plain", "spring")):
    _qout = pte.TestEnvDetector(_REPO / "tests" / _qfx).analyze()
    check("REQ-540a: non-Boot JDBC quartz → 03-quartz ddl registered (%s)" % _qfx,
          ((_qout.get("runtime") or {}).get("runtime"), (_qout.get("quartz") or {}).get("job_store_type"),
           "docker/init-db/03-quartz-mysql.sql" in ((_qout.get("isolation") or {}).get("db_per_test") or {}).get("ddl_files", []),
           (_qout.get("runtime") or {}).get("services"), "scheduled-inject" in _qout["docker_compose"]["services"]),
          (_qrt, "jdbc", True, ["scheduled"], False))
_jq_out = pte.TestEnvDetector(_REPO / "tests" / "java-quartz").analyze()
check("REQ-540a: java-quartz container_db 는 Quartz 데이터소스(org.quartz.dataSource.main.*)에서",
      (_jq_out.get("runtime") or {}).get("container_db"),
      {"url": "jdbc:mysql://db:3306/jqdb?connectionTimeZone=UTC", "user": "jq_user", "password": "jq_pass"})
def _sq_quartz(root):
    det = pte.TestEnvDetector(root)
    det.load()
    return det.detect_quartz({}).get("job_store_type")


_sq_root = _copy_fixture("spring-quartz-plain")
_sq_xml = _sq_root / "src/main/resources/quartz-archive.xml"
_sq_xml.write_text(_sq_xml.read_text(encoding="utf-8").replace('<property name="dataSource" ref="dataSource"/>', ""), encoding="utf-8")
_sq_js = [_sq_quartz(_sq_root)]
_sq_cfg = _sq_root / "src/main/java/com/example/sq/ReportQuartzConfig.java"
_sq_cfg.write_text(_sq_cfg.read_text(encoding="utf-8").replace("scheduler.setDataSource(dataSource);", "// scheduler.setDataSource(dataSource);"), encoding="utf-8")
_sq_js.append(_sq_quartz(_sq_root))
check("REQ-540a: Spring 스케줄러 팩토리 빈 — Java .setDataSource( 만으로 jdbc, 주석 처리하면 memory",
      _sq_js, ["jdbc", "memory"])
# 순서를 바꾼 경우: Java 는 주석 처리, XML dataSource property 만 → jdbc (fix #5)
_sqx_root = _copy_fixture("spring-quartz-plain")
_sqx_cfg = _sqx_root / "src/main/java/com/example/sq/ReportQuartzConfig.java"
_sqx_cfg.write_text(_sqx_cfg.read_text(encoding="utf-8").replace("scheduler.setDataSource(dataSource);", "// scheduler.setDataSource(dataSource);"), encoding="utf-8")
_sqx_js = [_sq_quartz(_sqx_root)]
# 팩토리 빈이 아닌 수신자(JdbcTemplate)의 setDataSource 는 jdbc 근거가 아니다
_sqx_xml = _sqx_root / "src/main/resources/quartz-archive.xml"
_sqx_xml.write_text(_sqx_xml.read_text(encoding="utf-8").replace('<property name="dataSource" ref="dataSource"/>', ""), encoding="utf-8")
(_sqx_root / "src/main/java/com/example/sq/TemplateConfig.java").write_text(
    "package com.example.sq;\n\nimport org.springframework.jdbc.core.JdbcTemplate;\nimport org.springframework.scheduling.quartz.SchedulerFactoryBean;\n\n"
    "public class TemplateConfig {\n    SchedulerFactoryBean plain() { return new SchedulerFactoryBean(); }\n"
    "    JdbcTemplate t(javax.sql.DataSource ds) { JdbcTemplate tpl = new JdbcTemplate(); tpl.setDataSource(ds); return tpl; }\n}\n", encoding="utf-8")
_sqx_js.append(_sq_quartz(_sqx_root))
check("REQ-540a: Spring XML dataSource property 만으로 jdbc · 팩토리 빈 아닌 수신자의 setDataSource 는 무시",
      _sqx_js, ["jdbc", "memory"])
_ram_root = _copy_fixture("java-quartz")
(_ram_root / "src/main/resources/quartz-jdbc.properties").unlink()
_ram_out = pte.TestEnvDetector(_ram_root).analyze()
check("REQ-540a: RAM 전용 비 Boot Quartz → 03-quartz 없음",
      ((_ram_out.get("quartz") or {}).get("job_store_type"),
       any("03-quartz" in f for f in ((_ram_out.get("isolation") or {}).get("db_per_test") or {}).get("ddl_files", []))), ("memory", False))
_qw_root = _copy_fixture("java-quartz")
_qw_out = pte.TestEnvDetector(_qw_root).analyze()
_qw = pte.write_nonboot_ddl(_qw_out, _qw_root)
_qw_file = _qw_root / "docker/init-db/03-quartz-mysql.sql"
if pte.quartz_jar_candidates("2.3.2"):
    check("REQ-540a: write_nonboot_ddl 이 docker/init-db/03-quartz-mysql.sql 을 쓴다",
          (_qw_file.is_file() and "QRTZ_TRIGGERS" in _qw_file.read_text(encoding="utf-8"), [str(Path(p).relative_to(_qw_root)) for p in _qw["written"]],
           _qw_file.read_text(encoding="utf-8").splitlines()[0]),
          (True, ["docker/init-db/03-quartz-mysql.sql"], "-- bbtg:generated quartz-ddl v1 (prefix QRTZ_, quartz 2.3.2)"))
    # 재실행 멱등 (fix #2): 생성 파일이 있어도 analyze 출력이 같다
    _qw_again = pte.TestEnvDetector(_qw_root).analyze()
    _qw_out.pop("analysis_meta", None)
    _qw_again.pop("analysis_meta", None)
    check("REQ-540a: 생성 03-quartz 가 있어도 analyze 재실행 출력이 같다(ddl_files·existing_infra 불변)",
          (_qw_again == _qw_out, _qw_again["database"]["ddl_files"], _qw_again["existing_infra"]["init_db_dir"]), (True, [], None))
    # 표식 파일은 재생성, 표식 없는 사용자 파일은 유지 + 경고, force 는 덮어쓴다
    _qw_file.write_text(_qw_file.read_text(encoding="utf-8") + "-- stale\n", encoding="utf-8")
    _regen = pte.write_nonboot_ddl(_qw_out, _qw_root)
    _regen_ok = "-- stale" not in _qw_file.read_text(encoding="utf-8")
    _qw_file.write_text("-- user edited\nCREATE TABLE MY_QRTZ (id INT);\n", encoding="utf-8")
    _kept = pte.write_nonboot_ddl(_qw_out, _qw_root)
    _kept_text = _qw_file.read_text(encoding="utf-8")
    _forced = pte.write_nonboot_ddl(_qw_out, _qw_root, force=True)
    check("REQ-540a: 표식 파일 재생성 · user-edited file preserved(경고) · force 덮어쓰기",
          (_regen_ok, _kept["written"], _kept_text.startswith("-- user edited"), any("유지" in w for w in _kept["warnings"]),
           len(_forced["written"]), pte.is_bbtg_generated(_qw_file)),
          (True, [], True, True, 1, True))
    _qw_file.write_text("-- user edited\n", encoding="utf-8")
    _user_out = pte.TestEnvDetector(_qw_root).analyze()
    check("REQ-540a: 표식 없는 사용자 파일은 기존처럼 database.ddl_files·existing_infra 에 보인다",
          (_user_out["database"]["ddl_files"], _user_out["existing_infra"]["init_db_dir"]), (["docker/init-db/03-quartz-mysql.sql"], "docker/init-db"))
else:
    check("REQ-540a: write_nonboot_ddl — quartz jar 없음 → 경고 + 추출 명령", (_qw["written"], any("unzip -p" in w for w in _qw["warnings"])), ([], True))
check("REQ-540a: write_nonboot_ddl — Boot 산출(runtime 없음)은 아무것도 쓰지 않는다",
      pte.write_nonboot_ddl({"quartz": {"present": True, "job_store_type": "jdbc"}, "scheduled": {}}, Path(tempfile.mkdtemp())), {"written": [], "warnings": []})

# REQ-540c: 비표준 JDBC URL
_ns_sec = pte.TestEnvDetector(_REPO / "tests" / "java-executor").detect_runtime(
    {"type": "mysql", "url": "jdbc:mysql:loadbalance://h1:3306,h2:3306/app?password=secret"})
check("REQ-540c: non-standard JDBC URL → runtime.unsupported dialect_unsupported:",
      ([u.split(":")[0] for u in _ns_sec.get("unsupported", [])], "secret" in _json4b.dumps(_ns_sec), "strategy" in _ns_sec, "container_db" in _ns_sec),
      (["dialect_unsupported"], False, False, False))
_us_root = Path(tempfile.mkdtemp())
check("REQ-540a: runtime.unsupported + JDBC Quartz → write_nonboot_ddl 은 아무것도 쓰지 않는다 (fix #4)",
      pte.write_nonboot_ddl({"runtime": {"unsupported": ["dialect_unsupported: non-standard JDBC URL x"], "services": ["scheduled"]},
                             "quartz": {"present": True, "job_store_type": "jdbc"}, "database": {"type": "mysql"}, "scheduled": {}}, _us_root),
      {"written": [], "warnings": []})
check("REQ-540c: placeholder host·port 는 표준으로 보고 container_url 이 바꾼다 (fix #8)",
      ([pte.is_standard_jdbc_url(u) for u in ("jdbc:mysql://${db.host}:3306/app", "jdbc:mysql://${db.host:localhost}:${db.port}/app", "jdbc:mysql://${a},${b}/app")],
       pte.container_url("jdbc:mysql://${db.host:localhost}:${db.port}/app?x=1")),
      ([True, True, False], "jdbc:mysql://db:3306/app?x=1"))
check("REQ-540c: is_standard_jdbc_url",
      [pte.is_standard_jdbc_url(u) for u in ("jdbc:mysql://localhost:3306/app", "jdbc:mariadb://db/app?x=1", "jdbc:mysql:replication://a,b/app",
                                              "jdbc:mysql://h1,h2/app", "jdbc:mysql://localhost:3306", "jdbc:mysql://[::1]:3306/app", "")],
      [True, True, False, False, False, False, False])

# REQ-523a: compose 기본 비밀번호 == runtime.json container_db.password
_np_root = Path(tempfile.mkdtemp()) / "nopass"
(_np_root / "src/main/java/com/example/np").mkdir(parents=True)
(_np_root / "pom.xml").write_text(
    "<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>np</artifactId><version>1.0.0</version>"
    "<packaging>jar</packaging><properties><java.version>17</java.version></properties></project>\n", encoding="utf-8")
(_np_root / "src/main/java/com/example/np/Main.java").write_text(
    "package com.example.np;\n\nimport java.util.concurrent.Executors;\nimport java.util.concurrent.TimeUnit;\n\npublic class Main {\n"
    "    public static void main(String[] args) {\n"
    "        Executors.newSingleThreadScheduledExecutor().scheduleAtFixedRate(() -> {}, 0, 1, TimeUnit.SECONDS);\n    }\n}\n", encoding="utf-8")
_np_out = pte.TestEnvDetector(_np_root).analyze()
_np_db = (_np_out.get("runtime") or {}).get("container_db") or {}
_np_cmp = (_np_out.get("recipes") or {}).get("compose_scheduled_plain") or ""
check("REQ-523a: compose default password equals runtime.json container_db.password",
      (_np_db.get("password"), _np_db.get("user"), "MYSQL_PASSWORD: \"app_pass\"" in _np_cmp, "MYSQL_USER: \"app_user\"" in _np_cmp),
      ("app_pass", "app_user", True, True))
pte.save_runtime(_np_out, _np_root)
check("REQ-523a: runtime.json 파일의 container_db.password 도 같은 값",
      _json4b.loads((_np_root / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))["container_db"]["password"], "app_pass")

# REQ-526c: Boot 출력 불변 (golden 하네스가 전체를 비교한다 — 여기서는 2차 레시피의 scheduled-inject 유지만)
_sb_out = pte.TestEnvDetector(_REPO / "tests" / "springboot-scheduled").analyze()
check("REQ-526c: Boot outputs unchanged (springboot-scheduled: runtime 없음, scheduled-inject 유지, 비 Boot 레시피 없음)",
      ("runtime" in _sb_out, (_sb_out.get("scheduled") or {}).get("compose_services"), "compose_scheduled_plain" in (_sb_out.get("recipes") or {})),
      (False, ["scheduled", "scheduled-inject"], False))
check("REQ-526a: spring-batch-plain(F2 만) 은 services·wiremock_aliases 키를 새로 만들지 않는다(4a 골든)",
      ("services" in (_pout.get("runtime") or {}), "wiremock_aliases" in (_pout.get("runtime") or {}), "compose_scheduled_plain" in (_pout.get("recipes") or {})),
      (False, False, False))

# F2(종료형) + 상주형(F3) 이 한 비 Boot 앱에 같이 있으면 batch·scheduled 둘 다
_mix_root = _copy_fixture("spring-batch-plain")
(_mix_root / "src/main/java/com/example/plain/config/TickQuartzConfig.java").write_text(
    "package com.example.plain.config;\n\nimport org.springframework.context.annotation.Bean;\nimport org.springframework.context.annotation.Configuration;\n"
    "import org.springframework.scheduling.quartz.SchedulerFactoryBean;\n\n@Configuration\npublic class TickQuartzConfig {\n"
    "    @Bean\n    public SchedulerFactoryBean tickScheduler() {\n        return new SchedulerFactoryBean();\n    }\n}\n", encoding="utf-8")
_mix_out = pte.TestEnvDetector(_mix_root).analyze()
_mix_rec = _mix_out.get("recipes") or {}
check("REQ-526a: F2+F8 app renders batch and scheduled (F2+F3 — 한 앱의 runtime 은 하나라 F2(spring)+F8(plain) 은 공존 불가)",
      ((_mix_out.get("runtime") or {}).get("services"), _svc_block(_mix_rec.get("compose_batch_plain") or "", "batch") is not None,
       _svc_block(_mix_rec.get("compose_scheduled_plain") or "", "scheduled") is not None,
       _mix_rec.get("compose_batch_plain") == _mix_rec.get("compose_scheduled_plain"),
       [s for s in _mix_out["docker_compose"]["services"] if s in ("batch", "scheduled", "scheduled-inject")]),
      (["batch", "scheduled"], True, True, True, ["batch", "scheduled"]))

# fix #3: 형태 신호 없는 비 Boot plain 앱(주석·식별자에만 scheduler) → runtime 섹션·runtime.json 없음
_neg_root = Path(tempfile.mkdtemp()) / "neg"
(_neg_root / "src/main/java/com/example/neg").mkdir(parents=True)
(_neg_root / "pom.xml").write_text(
    "<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>neg</artifactId><version>1.0.0</version>"
    "<packaging>jar</packaging><properties><java.version>17</java.version></properties></project>\n", encoding="utf-8")
(_neg_root / "src/main/java/com/example/neg/Main.java").write_text(
    "package com.example.neg;\n\n// the scheduler runs outside; we schedule nothing here\npublic class Main {\n    String schedulerName = \"x\";\n"
    "    public static void main(String[] args) {\n        System.out.println(\"hi\");\n    }\n}\n", encoding="utf-8")
_neg_det = pte.TestEnvDetector(_neg_root)
_neg_out = _neg_det.analyze()
pte.save_runtime(_neg_out, _neg_root)
check("REQ-526a: gate negative — plain app without form signals → no runtime section, no runtime.json",
      (_neg_det.nonboot()[1]["runtime"], _neg_det.nonboot()[2], "runtime" in _neg_out, (_neg_root / ".bbtg/artifacts/test-env/runtime.json").exists(),
       "scheduled" in _neg_out),
      ("plain", None, False, False, False))


# ─── Task 8: runtime.json cron_libs (4c spec §5.4, F-I7 — 게이트는 classpath 의 cron jar 존재) ───
import shutil as _sh8  # noqa: E402
import zipfile as _zf8  # noqa: E402


def _cron_fx8(jars):
    dst = Path(tempfile.mkdtemp(prefix="pte-cron-")) / "spring-batch-plain"
    _sh8.copytree(_REPO / "tests" / "spring-batch-plain", dst, ignore=_sh8.ignore_patterns("target", ".bbtg", "docker"))
    lib = dst / "target" / "bbtg-lib"
    lib.mkdir(parents=True)
    for name, entries in jars.items():
        with _zf8.ZipFile(lib / name, "w") as z:
            for entry, body in entries.items():
                z.writestr(entry, body)
    det = pte.TestEnvDetector(dst, resolve_classpath=True)
    det.cp_runner = lambda cmd, cwd, timeout=900: (0, "")
    return det.detect_runtime({"type": "mysql"})


_sec8 = _cron_fx8({"cron-utils-9.2.1.jar": {"com/cronutils/Foo.class": b"x"}, "cron4j-2.2.5.jar": {"it/sauronsoftware/cron4j/S.class": b"x"}, "guava-31.jar": {"a/B.class": b"x"}})
check("REQ-516f: runtime.json cron_libs only when cron jars are on the classpath (file-name resolution, both libraries)", _sec8.get("cron_libs"), {"cron4j": "2.2.5", "cron-utils": "9.2.1"})
_sec8b = _cron_fx8({"cron-utils-shaded.jar": {"META-INF/maven/com.cronutils/cron-utils/pom.properties": "version=9.2.0\n"}})
check("REQ-516f: cron_libs resolves pom.properties inside a jar whose name has no version", _sec8b.get("cron_libs"), {"cron-utils": "9.2.0"})
check("REQ-516f: no cron jar on the classpath → no cron_libs key", "cron_libs" in _cron_fx8({"guava-31.jar": {"a/B.class": b"x"}}), False)
check("REQ-526c: spring-batch-plain/java-executor runtime.json unchanged (no cron_libs key without cron jars)",
      ["cron_libs" in (pte.TestEnvDetector(_REPO / "tests" / name).detect_runtime({"type": "mysql"}) or {}) for name in ("spring-batch-plain", "java-executor")], [False, False])


# ─── Task 13: 서비스 게이트를 F9 탐지 행으로 (4c spec §3.1·§8.1) ───
import json as _j13  # noqa: E402


def _env13(fixture_dir, disable_rows=False):
    det = pte.TestEnvDetector(fixture_dir)
    if disable_rows:
        det._load_cron_main = lambda: None            # 탐지 행 게이트가 없던 시절(신호 판정만)의 산출과 비교하기 위해
    return det.analyze()


def _svc13(out):
    rt = out.get("runtime") or {}
    recipes = out.get("recipes") or {}
    return (rt.get("services"), sorted(k for k in recipes if k.startswith("compose_") and k.endswith("_plain")))


_JCM13 = _REPO / "tests" / "java-cron-main"
check("REQ-526a: signal-less hand-rolled app → scheduled service",
      _svc13(_env13(_JCM13 / "hand-rolled")), (["scheduled"], ["compose_scheduled_plain"]))
check("REQ-526a: signal-less hand-rolled-config app → scheduled service",
      _svc13(_env13(_JCM13 / "hand-rolled-config")), (["scheduled"], ["compose_scheduled_plain"]))
check("REQ-534d: signal-less one-shot app → batch service only, runtime.services=[batch]",
      _svc13(_env13(_JCM13 / "one-shot")), (["batch"], ["compose_batch_plain"]))
check("REQ-534d: one-shot app → batch.schema_init.provision_required not set (F2 only)",
      bool(((_env13(_JCM13 / "one-shot").get("batch") or {}).get("schema_init") or {}).get("provision_required")), False)
check("REQ-526a: cron-utils app (signal present) → scheduled",
      _svc13(_env13(_JCM13 / "cron-utils"))[0], ["scheduled"])
_gate13 = pte.TestEnvDetector(_JCM13 / "hand-rolled")
check("REQ-526a: gate rows — resident F9 row only for hand-rolled, terminating only for one-shot",
      ({r["lifecycle"] for r in _gate13.cron_main_rows()}, {r["lifecycle"] for r in pte.TestEnvDetector(_JCM13 / "one-shot").cron_main_rows()}),
      ({"resident"}, {"terminating"}))
_pj13 = _REPO / "tests" / "forms-static" / "plain-java"
check("REQ-526c: tests/forms-static/plain-java prepare-test-env output unchanged",
      _j13.dumps(_env13(_pj13), sort_keys=True, default=str) == _j13.dumps(_env13(_pj13, disable_rows=True), sort_keys=True, default=str), True)
check("REQ-526c: Boot fixture still has no runtime key and no cron rows",
      ("runtime" in pte.TestEnvDetector(_REPO / "tests" / "springboot-batch").analyze(), pte.TestEnvDetector(_REPO / "tests" / "springboot-batch").cron_main_rows()),
      (False, []))


# ─── Task 13 fix round 1: 탐지기 실패 폴백·모듈 로드 실패·혼합 앱 ───
import contextlib as _cl13  # noqa: E402
import io as _io13  # noqa: E402


def _boom13():
    raise RuntimeError("boom")


def _env13_fail(fixture_dir):
    det = pte.TestEnvDetector(fixture_dir)
    det._load_cron_main = _boom13
    err = _io13.StringIO()
    with _cl13.redirect_stderr(err):
        out = det.analyze()
    return out, err.getvalue()


_cu_out13, _cu_err13 = _env13_fail(_JCM13 / "cron-utils")
_hr_out13, _hr_err13 = _env13_fail(_JCM13 / "hand-rolled")
check("REQ-526a: detector failure → signal-bearing cron-utils app still gets scheduled service",
      _svc13(_cu_out13), (["scheduled"], ["compose_scheduled_plain"]))
check("REQ-526a: detector failure → signal-less hand-rolled app gets no runtime/service (fail closed)",
      ("runtime" in _hr_out13, _svc13(_hr_out13)[1]), (False, []))
check("REQ-526a: detector failure → stderr warning 'cron-main detection failed'",
      ("cron-main detection failed" in _cu_err13, "cron-main detection failed" in _hr_err13), (True, True))
check("REQ-526a: detector failure → warning recorded in result analysis_meta.warnings",
      (any(w.startswith("cron-main detection failed: RuntimeError: boom") for w in _hr_out13["analysis_meta"].get("warnings", [])),
       "warnings" in _env13(_JCM13 / "hand-rolled")["analysis_meta"]), (True, False))

# 모듈 로드(exec) 실패 → sys.modules 에 부분 초기화 모듈이 남지 않는다
_bad13 = Path(tempfile.mkdtemp()) / "skills" / "prepare-test-env"
(_bad13.parent / "inspect-batch").mkdir(parents=True)
_bad13.mkdir(parents=True)
(_bad13.parent / "inspect-batch" / "detect_cron_main.py").write_text("raise ImportError('broken')\n", encoding="utf-8")
_orig_file13 = pte.__file__
_saved13 = sys.modules.pop("ib_detect_cron_main", None)
try:
    pte.__file__ = str(_bad13 / "cli.py")
    try:
        pte.TestEnvDetector(_JCM13 / "one-shot")._load_cron_main()
        _raised13 = False
    except ImportError:
        _raised13 = True
    _left13 = "ib_detect_cron_main" in sys.modules
finally:
    pte.__file__ = _orig_file13
    if _saved13 is not None:
        sys.modules["ib_detect_cron_main"] = _saved13
check("REQ-526a: failed detect_cron_main load leaves no half-initialised module in sys.modules", (_raised13, _left13), (True, False))

# 접근자는 nonboot() 를 먼저 부르지 않아도 동작(암묵적 순서 의존 없음)
check("REQ-526a: nonboot_resident/nonboot_one_shot work on a fresh detector (no prior nonboot())",
      (pte.TestEnvDetector(_JCM13 / "hand-rolled").nonboot_resident(), pte.TestEnvDetector(_JCM13 / "one-shot").nonboot_one_shot(),
       pte.TestEnvDetector(_JCM13 / "one-shot").nonboot_resident(), pte.TestEnvDetector(_JCM13 / "hand-rolled").nonboot_one_shot()),
      (True, True, False, False))

# 혼합: 상주형(cron4j 신호 + hand_rolled) + 1회 실행형 동거 앱 → batch + scheduled
_mix13 = Path(tempfile.mkdtemp()) / "mix"
_mix_pkg13 = _mix13 / "src/main/java/com/example/mix"
_mix_pkg13.mkdir(parents=True)
_mix13.joinpath("pom.xml").write_text(
    "<project><modelVersion>4.0.0</modelVersion><groupId>com.example</groupId><artifactId>mix</artifactId><version>1.0.0</version>"
    "<packaging>jar</packaging><properties><java.version>17</java.version></properties></project>\n", encoding="utf-8")
_src13 = _JCM13
_hr_java13 = sorted((_src13 / "hand-rolled/src/main/java").rglob("*.java"))
_os_java13 = sorted((_src13 / "one-shot/src/main/java").rglob("*.java"))
import shutil as _sh13  # noqa: E402
for _f13 in _hr_java13 + _os_java13:
    _rel13 = _f13.relative_to(_src13 / ("hand-rolled" if _f13 in _hr_java13 else "one-shot"))
    _dst13 = _mix13 / _rel13
    _dst13.parent.mkdir(parents=True, exist_ok=True)
    _sh13.copy(_f13, _dst13)
for _res13 in ("hand-rolled", "one-shot"):
    _rd13 = _src13 / _res13 / "src/main/resources"
    if _rd13.is_dir():
        _sh13.copytree(_rd13, _mix13 / "src/main/resources", dirs_exist_ok=True)
_mix_out13 = _env13(_mix13)
check("REQ-534d: combined resident hand-rolled + one-shot app → services [batch, scheduled], both recipes",
      _svc13(_mix_out13), (["batch", "scheduled"], ["compose_batch_plain", "compose_scheduled_plain"]))


# ─── 4d Task 14: runtime.json 4d 필드·--module·render_plain 이미지/접두/명시 -cp (REQ-600a·b, 604a·b, 602a, 599a, 589c, 526) ───
import json as _json14  # noqa: E402
import re as _re14  # noqa: E402
import shutil as _shutil14  # noqa: E402
import subprocess as _sp14  # noqa: E402
_REPO14 = _SKILL_DIR.parent.parent
_TESTS14 = _REPO14 / "tests"
sys.path.insert(0, str(_SKILL_DIR.parent))
from common_lib.build_adapters.base import BuildOptions as _BO14, ClasspathResult as _CPR14  # noqa: E402


def _copy14(src, name=None):
    d = Path(tempfile.mkdtemp(prefix="pte14-")) / (name or Path(src).name)
    _shutil14.copytree(src, d, ignore=_shutil14.ignore_patterns("target", ".bbtg", "build"))
    return d


def _guard14(fn):
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001 — red 단계에서도 개별 실패로 보인다
        return "EXC %s: %s" % (type(exc).__name__, exc)


def _analyze14(root, **kw):
    return pte.TestEnvDetector(root, **kw).analyze()


_sbp14 = _copy14(_TESTS14 / "spring-batch-plain")
_sbp_out14 = _guard14(lambda: _analyze14(_sbp14))


def _rt_fields14(out):
    rt = out.get("runtime") or {}
    return (rt.get("java_release"), rt.get("java_release_source"), rt.get("runtime_image"), [m.get("path") for m in rt.get("modules") or []],
            rt.get("module"), (rt.get("build_evidence") or {}).get("adapter"), rt.get("build"))


check("REQ-600a: runtime section has java_release/runtime_image/modules/module/build_evidence for spring-batch-plain copy (17, eclipse-temurin:17-jre, [{path:\".\"}], \".\")",
      _guard14(lambda: _rt_fields14(_sbp_out14)), (17, "build", "eclipse-temurin:17-jre", ["."], ".", "maven", "maven"))
check("REQ-600a: --java-release 11 overrides the build value (java_release_source user_flag, eclipse-temurin:11-jre)",
      _guard14(lambda: _rt_fields14(_analyze14(_copy14(_TESTS14 / "spring-batch-plain"), build_opts=_BO14(java_release=11)))[:3]),
      (11, "user_flag", "eclipse-temurin:11-jre"))
check("REQ-600a: runtime.app_artifact == target/<artifact_file> for module \".\"; jar key semantics unchanged (None before build)",
      _guard14(lambda: ((_sbp_out14["runtime"]).get("app_artifact"), _sbp_out14["runtime"].get("jar"), _sbp_out14["runtime"].get("lib_dir"))),
      ("target/plain-batch-1.0.0-SNAPSHOT.jar", None, "target/bbtg-lib"))
check("REQ-600a: RUNTIME_FIELDS_4D / PROJECT_FIELDS_4D canonical constants (R-18)",
      (getattr(pte, "RUNTIME_FIELDS_4D", None), getattr(pte, "PROJECT_FIELDS_4D", None)),
      (("build_evidence", "modules", "module", "java_release", "java_release_source", "runtime_image", "app_artifact"), ("java_release", "runtime_image")))


def _proj14(name):
    out = _analyze14(_copy14(_TESTS14 / name))
    return (out["project"].get("java_release"), out["project"].get("runtime_image"), out["project"].get("java_version"), "runtime" in out)


check("REQ-600a: project.java_release 17 for springboot-batch copy; spring-mybatis 11 (java_version string kept, no runtime section)",
      _guard14(lambda: (_proj14("springboot-batch"), _proj14("spring-mybatis"))),
      ((17, "eclipse-temurin:17-jre", "17", False), (11, "eclipse-temurin:11-jre", "11", False)))

# REQ-526 (green before and after): 모듈 "." 의 렌더 Dockerfile 은 고정 산출물과 바이트 동일
check("REQ-526: render_dockerfile for module \".\" byte-equal to frozen examples/forms/f2/docker/Dockerfile",
      _guard14(lambda: _sbp_out14["recipes"]["dockerfile_batch_plain"]), (_REPO14 / "examples/forms/f2/docker/Dockerfile").read_text(encoding="utf-8"))

# REQ-604a·b: 합성 멀티 모듈 — batch-app(spring-batch-plain 사본) + cron-app(one-shot 사본) + common(main 없음), 집계 루트
_mm14 = Path(tempfile.mkdtemp(prefix="pte14-mm-")) / "mm"
_mm14.mkdir()
(_mm14 / "pom.xml").write_text(
    '<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>g</groupId>'
    '<artifactId>mm</artifactId><version>1.0</version><packaging>pom</packaging>'
    '<modules><module>common</module><module>batch-app</module><module>cron-app</module></modules></project>\n', encoding="utf-8")
_shutil14.copytree(_TESTS14 / "spring-batch-plain", _mm14 / "batch-app", ignore=_shutil14.ignore_patterns("target", ".bbtg"))
_shutil14.copytree(_TESTS14 / "java-cron-main" / "one-shot", _mm14 / "cron-app", ignore=_shutil14.ignore_patterns("target", ".bbtg"))
for _m14, _aid14 in (("batch-app", "plain-batch"), ("cron-app", "cronmain-one-shot")):
    _pom14 = _mm14 / _m14 / "pom.xml"
    _pom14.write_text(_pom14.read_text(encoding="utf-8").replace("<artifactId>%s</artifactId>" % _aid14, "<artifactId>%s</artifactId>" % _m14, 1)
                      .replace("<version>1.0.0-SNAPSHOT</version>", "<version>1.0</version>", 1), encoding="utf-8")
(_mm14 / "common" / "src/main/java/g").mkdir(parents=True)
(_mm14 / "common" / "pom.xml").write_text(
    '<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>g</groupId>'
    '<artifactId>common</artifactId><version>1.0</version><properties><java.version>17</java.version></properties></project>\n', encoding="utf-8")
(_mm14 / "common" / "src/main/java/g/Money.java").write_text("package g;\npublic class Money { }\n", encoding="utf-8")


def _candidates14():
    from common_lib.build_adapters import registry
    layout = registry.by_id("maven")().layout(_mm14, _BO14())
    return pte.candidate_modules(layout)


check("REQ-604a: candidate_modules on synthetic multimodule → [\"batch-app\",\"cron-app\"] (common·aggregate excluded)",
      _guard14(_candidates14), ["batch-app", "cron-app"])


def _cli14(root, *extra):
    proc = _sp14.run([sys.executable, str(_SKILL_DIR / "cli.py"), "--path", str(root)] + list(extra), capture_output=True, text=True, timeout=300)
    return proc


def _no_module14():
    proc = _cli14(_mm14)
    return (proc.returncode, "ERROR: multiple modules contain batch entry points: batch-app, cron-app — use --module <path>" in proc.stderr)


check("REQ-604a: no --module → exit 2 message lists them", _guard14(_no_module14), (2, True))


def _with_module14():
    proc = _cli14(_mm14, "--module", "batch-app")
    data = _json14.JSONDecoder().raw_decode(proc.stdout.lstrip())[0]
    rt = data["runtime"]
    dockerfile = data["recipes"]["dockerfile_batch_plain"]
    compose = data["recipes"]["compose_batch_plain"]
    copy = [ln for ln in dockerfile.splitlines() if ln.endswith("/app/app.jar")]
    return (proc.returncode, rt.get("module"), rt.get("app_artifact"), copy, dockerfile.count("batch-app/batch-app/"),
            "build: { context: .., dockerfile: docker/Dockerfile }" in compose, rt.get("lib_dir"), data["project"].get("artifact_dir"),
            [m["path"] for m in rt.get("modules") or []])


check("REQ-604b: --module batch-app → runtime.module == \"batch-app\", runtime.app_artifact == \"batch-app/target/batch-app-1.0.jar\", "
      "Dockerfile line == \"COPY batch-app/target/batch-app-1.0.jar /app/app.jar\" (exactly one \"batch-app/\" prefix), context/dockerfile lines unchanged",
      _guard14(_with_module14),
      (0, "batch-app", "batch-app/target/batch-app-1.0.jar", ["COPY batch-app/target/batch-app-1.0.jar /app/app.jar"], 0, True,
       "batch-app/target/bbtg-lib", "batch-app/target", [".", "common", "batch-app", "cron-app"]))


def _outside14():
    proc = _cli14(_mm14, "--module", "common")
    return (proc.returncode, "WARNING: --module common is not a batch entry-point module (candidates: batch-app, cron-app)" in proc.stderr)


check("REQ-604a: --module outside the candidates → warning, proceeds (user choice wins)", _guard14(_outside14), (0, True))

# REQ-604b: render_dockerfile 의 COPY 원본은 runtime.json 값 그대로 (R-22) — 합성 runtime dict 3종
_rd14 = pte.render_plain.render_dockerfile
check("REQ-604b: render_dockerfile exact COPY sources — maven module \".\", gradle batch-app, eclipse classes_dir",
      _guard14(lambda: [
          _rd14({"strategy": "copy_dependencies", "app_artifact": "target/app.jar", "lib_dir": "target/bbtg-lib", "runtime_image": "eclipse-temurin:17-jre"}, "app.jar"),
          _rd14({"strategy": "copy_dependencies", "app_artifact": "batch-app/build/libs/batch-app.jar", "lib_dir": "batch-app/build/bbtg-lib",
                 "runtime_image": "eclipse-temurin:11-jre"}, "batch-app.jar"),
          _rd14({"strategy": "classes_dir", "app_artifact": ".bbtg/build/classes", "lib_dir": ".bbtg/build/lib", "runtime_image": "eclipse-temurin:8-jre"}, None)]),
      ["FROM eclipse-temurin:17-jre\nCOPY target/app.jar /app/app.jar\nCOPY target/bbtg-lib /app/lib\n",
       "FROM eclipse-temurin:11-jre\nCOPY batch-app/build/libs/batch-app.jar /app/app.jar\nCOPY batch-app/build/bbtg-lib /app/lib\n",
       "FROM eclipse-temurin:8-jre\nCOPY .bbtg/build/classes/ /app/classes/\nCOPY .bbtg/build/lib /app/lib\n"])
check("REQ-526: render_dockerfile without runtime_image/app_artifact keeps the 4a lines (eclipse-temurin:17-jre, target/<artifact>)",
      _guard14(lambda: _rd14({"strategy": "runnable_jar", "lib_dir": None}, "a-1.jar")), "FROM eclipse-temurin:17-jre\nCOPY target/a-1.jar /app/app.jar\n")

# REQ-604b: Gradle projectDir 재지정 모듈의 앱 산출물 예측 (R-21 이름 + 모듈 접두)
_gr14 = Path(tempfile.mkdtemp(prefix="pte14-gr-")) / "gr"
(_gr14 / "custom/dir").mkdir(parents=True)
(_gr14 / "settings.gradle").write_text("rootProject.name = 'gr'\ninclude ':x'\nproject(':x').projectDir = file('custom/dir')\n", encoding="utf-8")
(_gr14 / "build.gradle").write_text("plugins { id 'java' }\n", encoding="utf-8")
(_gr14 / "custom/dir/build.gradle").write_text("plugins { id 'java' }\njava { sourceCompatibility = JavaVersion.VERSION_11 }\n", encoding="utf-8")


def _gradle_redirect14():
    d = pte.TestEnvDetector(_gr14, build_opts=_BO14(module="custom/dir"))
    d.load()
    return (d.module.path, d.predicted_app_artifact(), d.detect_artifact_dir())


check("REQ-604b: gradle projectDir-redirected module → app_artifact \"custom/dir/build/libs/x.jar\"",
      _guard14(_gradle_redirect14), ("custom/dir", "custom/dir/build/libs/x.jar", "custom/dir/build/libs"))

# REQ-589c: Eclipse 꼴(src/jobs.xml, src/main 없음) — 하드코딩 src/main 을 쓰지 않고 레이아웃 루트로 판정
# Task 20: 의존 증거는 실제 EclipseAdapter.dependencies(.classpath jar 이름) — Task 14 의 대역 주입을 걷어냈다. resolve 가 lib jar 존재를
# 요구하므로 사본에 빈 jar 를 lib.txt 목록대로 둔다(하네스는 lib.txt 로 실제 jar 를 채운다).
_ECL_JARS14 = ["spring-context-5.3.39.jar", "spring-beans-5.3.39.jar", "spring-core-5.3.39.jar", "spring-jdbc-5.3.39.jar", "spring-tx-5.3.39.jar",
               "spring-aop-5.3.39.jar", "spring-expression-5.3.39.jar", "spring-batch-core-4.3.10.jar", "spring-batch-infrastructure-4.3.10.jar",
               "spring-retry-1.3.4.jar", "mysql-connector-j-8.0.33.jar", "slf4j-api-1.7.36.jar", "slf4j-simple-1.7.36.jar", "commons-logging-1.2.jar",
               "micrometer-core-1.9.17.jar", "jackson-databind-2.11.4.jar", "jackson-core-2.11.4.jar", "jackson-annotations-2.11.4.jar", "javax.batch-api-1.0.jar", "HdrHistogram-2.1.12.jar", "LatencyUtils-2.0.3.jar"]   # 4d Task 23: Batch 4.3 런타임 클로저 (fixture lib.txt)


def _ecl_copy14():
    d = _copy14(_TESTS14 / "variants" / "legacy-eclipse")
    (d / "lib").mkdir(exist_ok=True)
    for name in _ECL_JARS14:
        (d / "lib" / name).write_bytes(b"")
    return d


_ecl14 = _ecl_copy14()


def _eclipse14():
    out = _analyze14(_ecl14)
    rt = out.get("runtime") or {}
    return (rt.get("build"), rt.get("runtime"), rt.get("adapter"), rt.get("module"), out["framework"]["core"] != "spring-boot", rt.get("unsupported"),
            rt.get("strategy"), rt.get("app_artifact"), rt.get("lib_dir"), rt.get("java_release"), rt.get("runtime_image"),
            (rt.get("entrypoint") or [None, None, ""])[2].split(":")[:4])


check("REQ-589c: prepare-test-env on legacy-eclipse-shaped tree (src/jobs.xml, no src/main) detects runtime spring (not Boot)",
      _guard14(_eclipse14), ("eclipse", "spring", "spring5", ".", True, None, "classes_dir", ".bbtg/build/classes", ".bbtg/build/lib", 8,
                             "eclipse-temurin:8-jre", ["/bbtg-overlay", "/app/classes", "/app/lib/000-spring-context-5.3.39.jar", "/app/lib/001-spring-beans-5.3.39.jar"]))

# REQ-602a: Ant·Eclipse 명시 -cp (§4.6), Maven·Gradle 은 기존 compose_entrypoint 와 같다
check("REQ-602a: render_entrypoint ant entries explicit -cp order; maven/gradle == /bbtg-overlay:/app/app.jar:/app/lib/*",
      _guard14(lambda: (pte.render_plain.render_entrypoint({"build": "ant", "strategy": "copy_dependencies"}, ("app.jar", "lib/000-a.jar", "lib/001-a.jar")),
                        pte.render_plain.render_entrypoint({"build": "maven", "strategy": "copy_dependencies", "runtime_path": "/app/app.jar:/app/lib/*"}),
                        pte.render_plain.render_entrypoint({"build": "gradle", "strategy": "copy_dependencies"}))),
      (["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/000-a.jar:/app/lib/001-a.jar"],
       ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"], ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]))


def _compose_ep14():
    from common_lib.runtime_adapters import registry as rreg
    from common_lib.runtime_adapters.base import Classpath
    adapter = rreg.by_id("spring5")()
    rcp = Classpath("copy_dependencies", None, "target/bbtg-lib", "/app/app.jar:/app/lib/*", {})
    ecl = _CPR14("classes_dir", ".bbtg/build/classes", ".bbtg/build/lib", ("classes", "lib/000-spring-context-5.3.39.jar", "lib/001-x.jar"))
    mvn = _CPR14("copy_dependencies", "target/a.jar", "target/bbtg-lib", ())
    section = {"build": "eclipse", "strategy": "classes_dir"}
    return (pte.compose_entrypoint_for(adapter, rcp, section, ecl), pte.compose_entrypoint_for(adapter, rcp, {"build": "maven"}, mvn),
            pte.compose_entrypoint_for(adapter, rcp, {"build": "maven"}, None) == adapter.compose_entrypoint(rcp))


check("REQ-602a: compose entrypoint for eclipse runtime == [\"java\",\"-cp\",\"/bbtg-overlay:/app/classes:/app/lib/000-…\"]; maven unchanged (compose_entrypoint)",
      _guard14(_compose_ep14),
      (["java", "-cp", "/bbtg-overlay:/app/classes:/app/lib/000-spring-context-5.3.39.jar:/app/lib/001-x.jar"],
       ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"], True))

# REQ-600b: Java 수준을 판정할 수 없으면 java_level_unknown: <module> + 레시피 없음 (fail closed)
_nolevel14 = _copy14(_TESTS14 / "spring-batch-plain")
_np14 = _nolevel14 / "pom.xml"
_np14.write_text(_re14.sub(r"\s*<(java\.version|maven\.compiler\.release)>[^<]*</\1>", "", _np14.read_text(encoding="utf-8")), encoding="utf-8")


def _nolevel_out14():
    out = _analyze14(_nolevel14)
    rt = out["runtime"]
    return ("java_level_unknown: ." in (rt.get("unsupported") or []), rt.get("java_release"), rt.get("runtime_image"),
            sorted(k for k in (out.get("recipes") or {}) if k.endswith("_plain")))


check("REQ-600b: unsupported java level → runtime.unsupported contains java_level_unknown: . and no recipe",
      _guard14(_nolevel_out14), (True, None, None, []))

# REQ-599a: --build 사용자 지정 우선 (classify override)
check("REQ-599a: --build ant on a pom project → build ant (user_flag)",
      _guard14(lambda: (lambda rt: (rt.get("build"), (rt.get("build_evidence") or {}).get("adapter"), ((rt.get("build_evidence") or {}).get("reasons") or [None])[0]))(
          _analyze14(_copy14(_TESTS14 / "spring-batch-plain"), build_opts=_BO14(build="ant"))["runtime"])),
      ("ant", "ant", "user_flag"))


# ─── 4d Task 14 fix round 1 → Task 20: Eclipse 임시 "src" 폴백 제거 — EclipseAdapter.layout (layout_fallback 경고 없음) ───
def _fallback_ecl14():
    d = pte.TestEnvDetector(_ecl_copy14())
    d.load()
    return ([w for w in d.build_evidence()["warnings"] if w.startswith("layout_fallback:")], d.layout_error,
            d.module.source_roots if d.module is not None else None, d.module.output_dir if d.module is not None else None)


check("REQ-598a: eclipse layout from EclipseAdapter.layout (src, output .bbtg/build/classes) — no layout_fallback: warning (Task 20 removed the interim src fallback)",
      _guard14(_fallback_ecl14), ([], None, ("src",), ".bbtg/build/classes"))
_nc14 = Path(tempfile.mkdtemp(prefix="pte14-nc-")) / "nc"
for _m14 in ("a", "b"):
    (_nc14 / _m14 / "src/main/java/g").mkdir(parents=True)
    (_nc14 / _m14 / "pom.xml").write_text(
        '<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>g</groupId>'
        '<artifactId>%s</artifactId><version>1</version><properties><java.version>17</java.version></properties></project>\n' % _m14, encoding="utf-8")
    (_nc14 / _m14 / "src/main/java/g" / ("C%s.java" % _m14)).write_text("package g;\npublic class C%s { }\n" % _m14, encoding="utf-8")
(_nc14 / "pom.xml").write_text(
    '<?xml version="1.0"?><project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion><groupId>g</groupId>'
    '<artifactId>nc</artifactId><version>1</version><packaging>pom</packaging><modules><module>a</module><module>b</module></modules></project>\n',
    encoding="utf-8")


def _fallback_nc14():
    d = pte.TestEnvDetector(_nc14)
    d.load()
    return (d.module, [w for w in d.build_evidence()["warnings"] if w.startswith("layout_fallback:")])


check("REQ-604a: maven multimodule with no batch candidates → root src/main (module \".\") + layout_fallback: warning",
      _guard14(_fallback_nc14),
      (None, ['layout_fallback: no module contains batch entry points (modules: a, b) — using root "." with src/main']))
check("REQ-589c: single-module maven layout has no layout_fallback: warning",
      _guard14(lambda: [w for w in (lambda d: (d.load(), d.build_evidence())[1])(pte.TestEnvDetector(_copy14(_TESTS14 / "spring-batch-plain")))["warnings"]
                        if w.startswith("layout_fallback:")]), [])


# ── Task 18: 실제 multimodule·multimodule-gradle 사본 — --module 경로·루트 고정 docker/ (§9.2) + Carry T14 (_gradle_packaging) ──
from common_lib.selftest_parts import mm_fixture as _mmf18  # noqa: E402


def _pte18(root, *extra):
    proc = _cli14(root, *extra)
    data = None
    if proc.returncode == 0:
        data = _json14.JSONDecoder().raw_decode(proc.stdout.lstrip())[0]
    return proc, data


def _recipe18(data, kind):
    recipes = data["recipes"]
    key = next((k for k in recipes if k.startswith(kind)), None)
    return recipes.get(key) if key else None


def _cron18():
    root = _mmf18.materialize(Path(tempfile.mkdtemp(prefix="pte18-mm-")) / "mm")
    proc, data = _pte18(root, "--module", "cron-app")
    proc_b, data_b = _pte18(root, "--module", "batch-app")
    rt = data["runtime"]
    dockerfile = _recipe18(data, "dockerfile_")
    compose, compose_b = _recipe18(data, "compose_"), _recipe18(data_b, "compose_")
    return (proc.returncode, rt.get("module"), [ln for ln in dockerfile.splitlines() if ln.startswith("COPY ")],
            [ln.strip() for ln in compose.splitlines() if "context:" in ln], [ln.strip() for ln in compose_b.splitlines() if "context:" in ln],
            "cron-app/docker" in compose or "cron-app/docker" in dockerfile, rt.get("jar"), (root / "cron-app" / "docker").exists())


check("REQ-604b: prepare-test-env --module cron-app on multimodule copy → module cron-app, Dockerfile COPY cron-app/target/…, compose unchanged",
      _guard14(_cron18),
      (0, "cron-app", ["COPY cron-app/target/cron-app-1.0.0-SNAPSHOT.jar /app/app.jar", "COPY cron-app/target/bbtg-lib /app/lib"],
       ["build: { context: .., dockerfile: docker/Dockerfile }"], ["build: { context: .., dockerfile: docker/Dockerfile }"], False, None, False))


def _mmg_no_module18():
    root = _mmf18.materialize(Path(tempfile.mkdtemp(prefix="pte18-mmg-")) / "mmg", gradle=True)
    proc = _cli14(root)
    return (proc.returncode, "ERROR: multiple modules contain batch entry points: batch-app, cron-app — use --module <path>" in proc.stderr)


check("Carry T14: multimodule-gradle copy, no --module → exit 2 listing batch-app and cron-app (batch-app not dropped as pom)",
      _guard14(_mmg_no_module18), (2, True))


def _mmg_batch18():
    root = _mmf18.materialize(Path(tempfile.mkdtemp(prefix="pte18-mmg-")) / "mmg", gradle=True)
    proc, data = _pte18(root, "--module", "batch-app")
    rt = data["runtime"]
    copies = [ln for ln in _recipe18(data, "dockerfile_").splitlines() if ln.startswith("COPY ")]
    return (proc.returncode, rt.get("module"), rt.get("build"), [c.rsplit(" ", 1)[0].startswith("COPY batch-app/build/libs/") for c in copies[:1]],
            copies[1:], rt.get("lib_dir"), "not a batch entry-point module" in proc.stderr, rt.get("unsupported"))


check("Carry T14: multimodule-gradle copy --module batch-app → module batch-app, Dockerfile COPY batch-app/build/libs/…, lib batch-app/build/bbtg-lib, no outside-candidates warning",
      _guard14(_mmg_batch18),
      (0, "batch-app", "gradle", [True], ["COPY batch-app/build/bbtg-lib /app/lib"], "batch-app/build/bbtg-lib", False, None))



# ─── 4d Task 23 (E2E-V4 재현): Gradle 하위 모듈 --resolve-classpath → app_artifact·Dockerfile COPY 는 빌드가 만든 실제 jar
# (R-21 정적 예측 `<name>.jar` 는 루트 subprojects{} 의 version 을 모른다 — multimodule-gradle 은 batch-app-1.0.0-SNAPSHOT.jar)
def _mmg_resolved23():
    root = _mmf18.materialize(Path(tempfile.mkdtemp(prefix="pte23-mmg-")) / "mmg", gradle=True)

    def runner(cmd, cwd, timeout=900):
        jar = Path(cwd) / "batch-app" / "build" / "libs" / "batch-app-1.0.0-SNAPSHOT.jar"
        jar.parent.mkdir(parents=True, exist_ok=True)
        jar.write_bytes(b"PK")
        return 0, ""
    det = pte.TestEnvDetector(root, resolve_classpath=True, build_opts=BuildOptions(module="batch-app"))
    det.cp_runner = runner
    out = det.analyze()
    rt = out.get("runtime") or {}
    static = (pte.TestEnvDetector(root, build_opts=BuildOptions(module="batch-app")).analyze().get("runtime") or {}).get("app_artifact")
    copies = [ln for ln in ((out.get("recipes") or {}).get("dockerfile_batch_plain") or "").splitlines() if ln.startswith("COPY ")]
    return rt.get("unsupported"), rt.get("app_artifact"), copies[:1], static, rt.get("jar")


check("REQ-589b: multimodule-gradle --module batch-app --resolve-classpath → app_artifact + Dockerfile COPY = the built jar batch-app/build/libs/batch-app-1.0.0-SNAPSHOT.jar (static prediction unchanged); runtime jar = that jar (probe/jar_digest)",
      _guard14(_mmg_resolved23),
      (None, "batch-app/build/libs/batch-app-1.0.0-SNAPSHOT.jar", ["COPY batch-app/build/libs/batch-app-1.0.0-SNAPSHOT.jar /app/app.jar"], "batch-app/build/libs/batch-app.jar",
       "batch-app/build/libs/batch-app-1.0.0-SNAPSHOT.jar"))


def _mm_resolved_jar23():
    """Maven 하위 모듈: --resolve-classpath 가 패키징한 뒤 runtime.json jar(probe_forms.artifact_sha256·jar_digest 의 기준)가 None 이면 프로브가 'jar(None) 없음' 으로 막힌다."""
    root = _mmf18.materialize(Path(tempfile.mkdtemp(prefix="pte23-mm-")) / "mm")

    def runner(cmd, cwd, timeout=900):
        jar = Path(cwd) / "batch-app" / "target" / "batch-app-1.0.0-SNAPSHOT.jar"
        jar.parent.mkdir(parents=True, exist_ok=True)
        if not jar.exists():
            import zipfile as _zf23
            with _zf23.ZipFile(jar, "w") as z:
                z.writestr("a/A.class", b"x")
        (Path(cwd) / "batch-app" / "target" / "bbtg-lib").mkdir(parents=True, exist_ok=True)
        return 0, ""
    det = pte.TestEnvDetector(root, resolve_classpath=True, build_opts=BuildOptions(module="batch-app"))
    det.cp_runner = runner
    out = det.analyze()
    pte.save_runtime(out, root)
    saved = _json4b.loads((root / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    return (out.get("runtime") or {}).get("jar"), bool(saved.get("jar_digest"))


check("REQ-604b: multimodule --module batch-app --resolve-classpath (after packaging) → runtime jar batch-app/target/batch-app-1.0.0-SNAPSHOT.jar + jar_digest recorded",
      _guard14(_mm_resolved_jar23), ("batch-app/target/batch-app-1.0.0-SNAPSHOT.jar", True))

# ─── 4d Task 20: E2E-V7 음성 판정 — no build file · ant 레이아웃 사유의 fail closed 탐지 · 도구 JDK 사유 (REQ-599a·597c·600b) ───
def _nobuild20():
    d = Path(tempfile.mkdtemp(prefix="pte20-nb-")) / "app"
    (d / "src/main/java").mkdir(parents=True)
    (d / "src/main/java/A.java").write_text("public class A { public static void main(String[] a) { } }\n", encoding="utf-8")
    out = _analyze14(d)
    unsupported = (out.get("runtime") or {}).get("unsupported") or []
    return unsupported[:1], [r for r in unsupported if "unknown build" in r], "recipes" in out and bool((out.get("recipes") or {}).get("dockerfile_app"))


check("REQ-599a: no build file + plain main → runtime.unsupported starts with build_unsupported: no build file (not the 'unknown build' text), no recipe (E2E-V7)",
      _guard14(_nobuild20), (["build_unsupported: no build file"], [], False))


def _ambiguous20():
    d = _copy14(_TESTS14 / "variants" / "legacy-ant")
    bx = d / "build.xml"
    bx.write_text(bx.read_text(encoding="utf-8").replace(' default="jar"', "").replace(
        "</project>", '    <target name="jar2" depends="compile">\n        <jar destfile="${build.dir}/legacy-ant-2.jar" basedir="${build.dir}/classes"/>\n    </target>\n</project>'),
        encoding="utf-8")
    rt = _analyze14(d).get("runtime") or {}
    return rt.get("build"), (rt.get("unsupported") or [None])[0], rt.get("entrypoint")


check("REQ-597c: ant target ambiguous → runtime section still produced from the Ant default source root, unsupported starts with the layout reason (E2E-V7)",
      _guard14(_ambiguous20), ("ant", "build_unsupported: ant target ambiguous (candidates: jar, jar2; use --ant-target)", None))
_J11_20 = Path(__import__("os").environ.get("BBTG_JDK11_HOME") or ((Path(__import__("os").environ.get("BBTG_JVM_DIR") or (Path.home() / "Library/Java/JavaVirtualMachines"))) / "corretto-11.0.20/Contents/Home"))
if (_J11_20 / "bin" / "javac").exists():
    def _tool11_20():
        rt = _analyze14(_copy14(_TESTS14 / "variants" / "legacy-ant"), build_opts=_BO14(tool_java_home=str(_J11_20))).get("runtime") or {}
        mrt = _analyze14(_copy14(_TESTS14 / "spring-batch-plain"), build_opts=_BO14(tool_java_home=str(_J11_20))).get("runtime") or {}
        return rt.get("unsupported"), mrt.get("unsupported")

    check("REQ-600b: legacy-ant with tool JDK 11 → runtime.unsupported == [build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)]; maven unaffected (E2E-V7)",
          _guard14(_tool11_20), (["build_unsupported: tool JDK 11 < required 17 (use --tool-java-home)"], None))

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
