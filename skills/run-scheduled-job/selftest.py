#!/usr/bin/env python3
"""run-scheduled-job 셀프테스트 (가짜 docker·가짜 DB). JDK 17·픽스처 jar 가 필요한 케이스는 없으면 SKIP 으로 표시한다(실패 아님)."""
from __future__ import annotations
import importlib.util, json, os, shlex, shutil, signal, subprocess, sys, tempfile, time, zipfile
from pathlib import Path
_SKILL = Path(__file__).resolve().parent
_REPO = _SKILL.parent.parent
sys.path.insert(0, str(_SKILL.parent))
sys.path.insert(0, str(_SKILL / "selftest_support" / "FakeJar"))
_results, _skips = [], []
def check(name, actual, expected): _results.append((name, actual == expected, actual, expected))
def skip(name, reason): _skips.append((name, reason))
spec = importlib.util.spec_from_file_location("rsj_cli", _SKILL / "cli.py"); rsj = importlib.util.module_from_spec(spec); sys.modules["rsj_cli"] = rsj; spec.loader.exec_module(rsj)
import fake_jar  # noqa: E402

SUPPORT = _SKILL / "selftest_support"
FAKE = str(SUPPORT / "FakeDocker.sh")
FAKE_TESTS = SUPPORT / "fake_tests.py"
FIXTURE_JAR = sorted((_REPO / "tests" / "springboot-scheduled" / "target").glob("settle-scheduled-*.jar"))
DB_URL = "jdbc:mysql://localhost:13307/settledb?connectionTimeZone=UTC"
LOADER = "org.springframework.boot.loader.launch.PropertiesLauncher"


def _find_jdk_tool(name):
    jh = os.environ.get("JAVA_HOME", "")
    if jh and (Path(jh) / "bin" / name).exists():
        return str(Path(jh) / "bin" / name)
    return shutil.which(name)


JAVAC, JAVA, JAVAP = _find_jdk_tool("javac"), _find_jdk_tool("java"), _find_jdk_tool("javap")
_JDK17 = bool(JAVAC and JAVA and JAVAP) and rsj.javac_major(JAVAC) >= 17
if not os.access(FAKE, os.X_OK):                     # 실행 권한이 없으면 PATH 탐색이 건너뛰어 실제 docker 가 불린다 — 절대 허용하지 않는다
    os.chmod(FAKE, 0o755)
if not os.access(FAKE, os.X_OK):
    print("❌ %s 에 실행 권한을 줄 수 없습니다 — 실제 docker 호출을 막기 위해 중단" % FAKE)
    sys.exit(1)
_BIN = Path(tempfile.mkdtemp(prefix="rsj-bin-"))
_fakejavac = Path(tempfile.mkdtemp()) / "javac"
_fakejavac.write_text("#!/bin/sh\necho 'javac 11.0.21' >&2\nexit 0\n", encoding="utf-8"); _fakejavac.chmod(0o755)
_fakejavac17 = _fakejavac.parent / "javac17"
_fakejavac17.write_text("#!/bin/sh\necho 'javac 17.0.9' >&2\nexit 0\n", encoding="utf-8"); _fakejavac17.chmod(0o755)
(_BIN / "docker").symlink_to(FAKE)


def _services(inject_volume=True, inject_tz="UTC"):
    env = {"TZ": "UTC", "JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}", "SPRING_DATASOURCE_URL": "jdbc:mysql://db:3306/settledb?connectionTimeZone=UTC",
           "SPRING_DATASOURCE_USERNAME": "settle_user", "SPRING_DATASOURCE_PASSWORD": "settle_pass"}
    inj_env = dict(env, TZ=inject_tz)
    vols = [{"type": "bind", "source": "./jacoco-agent", "target": "/jacoco"}] + ([{"type": "bind", "source": "./bbtg-override", "target": "/bbtg"}] if inject_volume else [])
    return {"db": {"image": "mysql:8.0", "environment": {"MYSQL_ROOT_PASSWORD": "root_pass"}},
            "scheduled": {"profiles": ["scheduled"], "environment": env, "entrypoint": ["java", "-jar", "/app/app.jar"]},
            "scheduled-inject": {"profiles": ["scheduled"], "environment": inj_env, "volumes": vols,
                                 "entrypoint": ["java", "-cp", "/app/app.jar", "-Dloader.path=/bbtg,BOOT-INF/classes,BOOT-INF/lib", LOADER]}}


def _proj(services=None, override=True, startup=True, jar="boot", shedlock=True):
    d = Path(tempfile.mkdtemp(prefix="rsj-proj-")).resolve()       # 실행기는 --project-dir 을 resolve 한다 (macOS /var → /private/var)
    (d / "docker" / "init-db").mkdir(parents=True)
    (d / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
    (d / "docker" / "init-db" / "00-init-schema.sql").write_text("CREATE TABLE t (id INT);\n", encoding="utf-8")
    if shedlock:
        (d / "docker" / "init-db" / "02-shedlock.sql").write_text("CREATE TABLE shedlock (name VARCHAR(64) PRIMARY KEY);\n", encoding="utf-8")
    if override:
        (d / "docker" / "bbtg-override").mkdir()
        (d / "docker" / "bbtg-override" / "override.jar").write_bytes(b"PK")
    if startup:
        (d / ".bbtg/artifacts/test-env").mkdir(parents=True)
        (d / ".bbtg/artifacts/test-env/scheduled-startup.json").write_text(json.dumps(
            {"injection_ok": True, "startup_seconds": 4.2, "recommended_allowance_seconds": 13, "loader_path": "/bbtg,BOOT-INF/classes,BOOT-INF/lib",
             "launcher_class": LOADER, "grant_ok": True, "shedlock_lock_held_ok": True}), encoding="utf-8")
    if jar == "boot":
        fake_jar.boot_jar(d / "target" / "app.jar")
    elif jar == "shaded":
        fake_jar.shaded_jar(d / "target" / "app.jar")
    (d / "pom.xml").write_text("<project><properties><java.version>17</java.version></properties></project>\n", encoding="utf-8")
    cfg = d / "compose.json"
    cfg.write_text(json.dumps({"name": "p", "services": services if services is not None else _services()}), encoding="utf-8")
    return d


def _env(proj, **extra):
    log = proj / "docker.log"
    env = dict(os.environ, PATH=str(_BIN) + os.pathsep + os.environ["PATH"], FAKE_COMPOSE_JSON=str(proj / "compose.json"), FAKE_DOCKER_LOG=str(log))
    for k in ("FAKE_INVOKE_LINE", "FAKE_MYSQL_ROWS", "FAKE_MYSQL_EXIT", "FAKE_MYSQL_ERR", "FAKE_RUN_EXIT", "FAKE_RUN_LINES", "FAKE_DOCKER_PS", "FAKE_TESTS_MODE"):
        env.pop(k, None)
    env.update({k: str(v) for k, v in extra.items()})
    return env


def _cli(proj, args, timeout=120, **extra):
    return subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(proj), "--docker-compose", "docker/docker-compose.yml"] + list(args),
                          capture_output=True, text=True, env=_env(proj, **extra), timeout=timeout)


def _log(proj):
    p = proj / "docker.log"
    return p.read_text(encoding="utf-8") if p.exists() else ""


TEST_ARGS = ["--project-name", "p", "--run-id", "R1", "--db-url", DB_URL, "--db-user", "settle_user", "--db-password", "settle_pass",
             "--db-admin-user", "root", "--db-admin-password", "hunter2", "--no-coverage", "--skip-package",
             "--test-classes", "SettleDailyScheduledBlackBoxTest", "--test-cmd", "%s %s" % (shlex.quote(sys.executable), shlex.quote(str(FAKE_TESTS)))]

# ---------------------------------------------------------------- REQ-117 allowance 산식 (startup_probe 단일 정의)
check("REQ-117a: 4.2s·병렬4 → 17", rsj.recommended_allowance(4.2, 4), 17)
check("REQ-117b: 2.0s·병렬1 → 10(최소)", rsj.recommended_allowance(2.0, 1), 10)
check("REQ-117c: 40s·병렬4 → 120(최대)", rsj.recommended_allowance(40, 4), 120)
check("REQ-117: --batch-parallelism 미지정 → 병렬도 2 (4.2s → 13)", (rsj.allowance_parallelism(None), rsj.recommended_allowance(4.2, rsj.allowance_parallelism(None))), (2, 13))

# ---------------------------------------------------------------- REQ-128 MANIFEST 인정 범위
_jd = Path(tempfile.mkdtemp(prefix="rsj-jar-"))
check("REQ-128a: shaded Main-Class → 불인정", rsj.manifest_is_boot_loader(fake_jar.shaded_jar(_jd / "shaded.jar"))[0], False)
_mains = ["org.springframework.boot.loader.launch.%s" % m for m in ("JarLauncher", "PropertiesLauncher", "WarLauncher")] + \
         ["org.springframework.boot.loader.%s" % m for m in ("JarLauncher", "PropertiesLauncher", "WarLauncher")]
check("REQ-128b: 신·구 Jar/Properties/WarLauncher + Start-Class + BOOT-INF → 인정 6/6",
      [rsj.manifest_is_boot_loader(fake_jar.boot_jar(_jd / ("b%d.jar" % i), m))[0] for i, m in enumerate(_mains)], [True] * 6)
check("REQ-128b: Boot 로더인데 BOOT-INF 레이아웃 없음 → 불인정", rsj.manifest_is_boot_loader(fake_jar.layoutless_jar(_jd / "nolayout.jar"))[0], False)
check("REQ-128: BOOT_LAUNCHERS 신·구 3종씩", sorted(rsj.BOOT_LAUNCHERS) == sorted(_mains), True)

# ---------------------------------------------------------------- 순수 함수: 스키마 이름·레지스트리·sys props
check("REQ-132: run 범위 스키마 접두사 (base 40자 절단)", (rsj.schema_prefix("settledb", "R1"), len(rsj.schema_prefix("x" * 50, "R1"))), ("settledb_TR1", 40 + 2 + 2))
check("REQ-132: SHOW DATABASES LIKE 이스케이프", rsj.show_databases_sql("settle_db", "R1"), "SHOW DATABASES LIKE 'settle\\_db\\_TR1%'")
check("REQ-132b: 이 run 의 tid 형식만 (다른 run·접두 충돌·프로브 제외)",
      rsj.filter_run_schemas(["settledb_TR1AB120001", "settledb_TR12AB120001", "settledb_TR9AB120001", "settledb_probe", "settledb_TR1ab120001", "other_TR1AB120001"], "settledb", "R1"),
      ["settledb_TR1AB120001"])
_rf = Path(tempfile.mkdtemp()) / "schemas.txt"
_rf.write_text("+a_T1\n+b_T2\n-a_T1\n+c_T3\n\n+torn", encoding="utf-8")
check("REQ-131c: read_registry +/- 상쇄 (빈 줄·끝 개행 없음 허용)", rsj.read_registry(_rf), {"b_T2", "c_T3", "torn"})
check("REQ-131c: 레지스트리 파일 없음 → 빈 집합", rsj.read_registry(_rf.parent / "none.txt"), set())
_props = rsj.build_scheduled_sys_props(db_url=DB_URL, db_admin_user="root", db_admin_password="pw", launcher_class=LOADER, startup_allowance=13,
                                       max_await_seconds=600, batch_map_dir="/p/.bbtg/artifacts/batch-map", quartz_on_classpath=True, schema_base="settledb",
                                       ddl_files=["/p/docker/init-db/00-init-schema.sql", "/p/docker/init-db/02-shedlock.sql"], ddl_strategy="files",
                                       registry="/p/.bbtg/artifacts/batch-runs/R1/schemas.txt", container_url="jdbc:mysql://db:3306/settledb?connectionTimeZone=UTC",
                                       dialect="mysql", extra_sys_props=["test.scheduled.coexisting-crons=a#b=0 0 3 * * *"])
_A2 = ["test.db.admin.url", "test.db.admin.user", "test.scheduled.service", "test.scheduled.inject-service", "test.scheduled.launcher-class",
       "test.scheduled.startup-allowance", "test.scheduled.max-await-seconds", "test.scheduled.batch-map-dir", "test.scheduled.quartz-on-classpath", "test.schema.base",
       "test.schema.ddl", "test.schema.ddl-strategy", "test.schema.registry", "test.schema.container-url", "test.schema.dialect", "test.schema.grant"]
check("REQ-147f: 부록 A.2 sys prop 전부", [k for k in _A2 if not any(p.startswith("-D%s=" % k) for p in _props)], [])
# 4c Task 12: test.schema.*·test.db.admin.* 를 run_resources 공통 함수로 추출 — 순서·값은 그대로이고, 관리자 비밀번호 -D 만 의도적으로 뺐다
# (Ruling T12-c: 비밀은 argv 에 싣지 않는다 — env BBTG_DB_ADMIN_PASSWORD 로만, TestSchema 가 env 폴백으로 읽는다)
check("REQ-540a: schema_sys_props extraction keeps scheduled sys props (order·values), admin password -D removed (T12-c)",
      rsj.build_scheduled_sys_props(db_url="jdbc:mysql://localhost:13306/settledb", db_admin_user="root", db_admin_password="pw", launcher_class="L",
                                    startup_allowance=13, max_await_seconds=600, batch_map_dir="/p/bm", quartz_on_classpath=False, schema_base="settledb",
                                    ddl_files=["/p/a.sql", "/p/b.sql"], ddl_strategy=None, registry="/p/r/schemas.txt",
                                    container_url="jdbc:mysql://db:3306/settledb", dialect="mariadb", extra_sys_props=["k=v", "-Dz=1"]),
      ["-Dtest.db.admin.url=jdbc:mysql://localhost:13306/settledb", "-Dtest.db.admin.user=root",
       "-Dtest.scheduled.service=scheduled", "-Dtest.scheduled.inject-service=scheduled-inject", "-Dtest.scheduled.launcher-class=L",
       "-Dtest.scheduled.startup-allowance=13", "-Dtest.scheduled.max-await-seconds=600", "-Dtest.scheduled.batch-map-dir=/p/bm",
       "-Dtest.scheduled.quartz-on-classpath=false", "-Dtest.schema.base=settledb", "-Dtest.schema.ddl=/p/a.sql,/p/b.sql",
       "-Dtest.schema.ddl-strategy=files", "-Dtest.schema.registry=/p/r/schemas.txt", "-Dtest.schema.container-url=jdbc:mysql://db:3306/settledb",
       "-Dtest.schema.dialect=mariadb", "-Dtest.schema.grant=true", "-Dk=v", "-Dz=1"])
check("REQ-147f: 값 — 서비스·allowance·ddl 쉼표·grant·extra",
      [p for p in _props if p.split("=", 1)[0] in ("-Dtest.scheduled.service", "-Dtest.scheduled.inject-service", "-Dtest.scheduled.startup-allowance",
                                                   "-Dtest.schema.ddl", "-Dtest.schema.grant", "-Dtest.scheduled.coexisting-crons")],
      ["-Dtest.scheduled.service=scheduled", "-Dtest.scheduled.inject-service=scheduled-inject", "-Dtest.scheduled.startup-allowance=13",
       "-Dtest.schema.ddl=/p/docker/init-db/00-init-schema.sql,/p/docker/init-db/02-shedlock.sql", "-Dtest.schema.grant=true",
       "-Dtest.scheduled.coexisting-crons=a#b=0 0 3 * * *"])
check("REQ-147: 주입 precheck 대상 클래스 판정", [rsj.needs_inject_precheck(x) for x in ("AScheduledBlackBoxTest#m", "BQuartzBlackBoxTest", "TimeoutDiagnosticTest", "")],
      [True, True, False, True])
check("REQ-147: --extra-sys-prop 형식 검증", (rsj.extra_props(["a.b=1", "c=x=y"]), rsj.extra_props(["bad"])), (["-Da.b=1", "-Dc=x=y"], None))

# ---------------------------------------------------------------- REQ-147a --help
_h = subprocess.run([sys.executable, str(_SKILL / "cli.py"), "--help"], capture_output=True, text=True)
_FLAGS = ["--project-dir", "--docker-compose", "--project-name", "--test-classes", "--test-task", "--test-cmd", "--base-package", "--db-url", "--db-user",
          "--db-password", "--wiremock-url", "--batch-parallelism", "--run-id", "--no-coverage", "--include-tags", "--launch", "--server-dir", "--test-timeout",
          "--skip-package", "--db-admin-user", "--db-admin-password", "--build-override", "--probe-startup", "--probe-shedlock-target", "--max-await-seconds",
          "--extra-sys-prop", "--dry-run"]
check("REQ-147a: --help 에 상속·추가 인자 전부", (_h.returncode, [f for f in _FLAGS if f not in _h.stdout]), (0, []))

# ---------------------------------------------------------------- REQ-147b·c precheck → exit 3
_p = _proj(services=_services(inject_volume=False))
_r = _cli(_p, TEST_ARGS)
check("REQ-147b: scheduled-inject /bbtg 볼륨 누락 → exit 3 + 항목", (_r.returncode, "/bbtg" in _r.stdout and "scheduled-inject" in _r.stdout), (3, True))
_p = _proj(services=_services(inject_tz="Asia/Seoul"))
_r = _cli(_p, TEST_ARGS)
check("REQ-147b: TZ != UTC → exit 3", (_r.returncode, "TZ" in _r.stdout), (3, True))
_p = _proj(override=False)
_r = _cli(_p, TEST_ARGS)
check("REQ-147c: override.jar 없음 → exit 3 + --build-override", (_r.returncode, "--build-override" in _r.stdout), (3, True))
_p = _proj(startup=False)
_r = _cli(_p, TEST_ARGS)
check("REQ-147c: scheduled-startup.json 없음 → exit 3 + --probe-startup", (_r.returncode, "--probe-startup" in _r.stdout), (3, True))
# 최종 리뷰 #4: 비-Boot(shaded) jar 의 프로퍼티 경로 전용 흐름 — injection_ok=false 면 주입 precheck·override.jar 를 요구하지 않는다
def _no_inject(p):
    sj = p / ".bbtg/artifacts/test-env/scheduled-startup.json"
    data = json.loads(sj.read_text(encoding="utf-8"))
    data.update(injection_ok=False, error="Main-Class 가 Boot 로더가 아님: com.example.Main")
    sj.write_text(json.dumps(data), encoding="utf-8")
    return p
_svc_flat = _services(inject_volume=False)
_svc_flat["scheduled-inject"]["entrypoint"] = ["java", "-jar", "/app/app.jar"]
_p = _no_inject(_proj(services=_svc_flat, override=False, jar="shaded"))
_r = _cli(_p, TEST_ARGS + ["--dry-run"])
check("REQ-147c: injection_ok=false → scheduled-inject precheck·override.jar 생략 → 진행 (exit 0)", (_r.returncode, "override.jar" in _r.stdout), (0, False))
_p = _proj(services=_svc_flat, override=False, jar="shaded")
_r = _cli(_p, TEST_ARGS + ["--dry-run"])
check("REQ-147c: injection_ok=true 면 기존대로 주입 precheck·override.jar 요구 (exit 3)", _r.returncode, 3)
# 최종 리뷰 #8: db_per_test 에서 --db-user 미지정 → compose scheduled 의 SPRING_DATASOURCE_USERNAME, 그래도 없으면 exit 3
_NO_USER = [a for i, a in enumerate(TEST_ARGS) if a != "--db-user" and (i == 0 or TEST_ARGS[i - 1] != "--db-user")]
_p = _proj()
_r = _cli(_p, _NO_USER + ["--dry-run"])
check("REQ-147g: --db-user 미지정 → compose SPRING_DATASOURCE_USERNAME(settle_user) 기본값", (_r.returncode, "-Dtest.db.user=settle_user" in _r.stdout), (0, True))
_svc_nouser = _services()
for _sv in ("scheduled", "scheduled-inject"):
    _svc_nouser[_sv]["environment"].pop("SPRING_DATASOURCE_USERNAME")
_p = _proj(services=_svc_nouser)
_r = _cli(_p, _NO_USER + ["--dry-run"])
check("REQ-147g: --db-user 도 compose 사용자도 없음 → exit 3 + --db-user 안내", (_r.returncode, "--db-user" in _r.stdout), (3, True))
_r = _cli(_p, TEST_ARGS[:2] + ["--run-id", "bad-id"] + TEST_ARGS[4:])
check("REQ-147: --run-id 형식 위반 → exit 3", _r.returncode, 3)

# ---------------------------------------------------------------- 4c T12-d: env 비밀 폴백이 없는 옛 TestSchema 사본 → exit 3
_p = _proj()
(_p / "src/test/java/p").mkdir(parents=True, exist_ok=True)
(_p / "src/test/java/p/TestSchema.java").write_text('class TestSchema { String a = System.getProperty("test.db.admin.password"); }', encoding="utf-8")
_r = _cli(_p, TEST_ARGS + ["--dry-run"])
check("REQ-523a(T12-d): 옛 TestSchema(BBTG_DB_ADMIN_PASSWORD 폴백 없음) → exit 3 + 'predates 4c env-only secrets' 안내",
      (_r.returncode, "TestSchema.java predates 4c env-only secrets — regenerate tests or re-copy support classes" in _r.stdout), (3, True))

# ---------------------------------------------------------------- REQ-147f --dry-run
_p = _proj()
_r = _cli(_p, TEST_ARGS + ["--dry-run", "--extra-sys-prop", "test.scheduled.coexisting-crons=x#y=0 0 3 * * *"])
_missing = [k for k in _A2 + ["test.db.url", "test.run.id", "test.batch.launch-argv", "test.batch.run-dir", "test.scheduled.coexisting-crons"] if "-D%s=" % k not in _r.stdout]
check("REQ-147f: --dry-run 출력에 sys props 전부", (_r.returncode, _missing), (0, []))
check("REQ-147f: --dry-run 비밀값 마스킹 (admin·app 비밀번호) — 관리자 비밀번호 -D 는 argv 에 없다 (T12-c)",
      ("hunter2" in _r.stdout, "settle_pass" in _r.stdout, "-Dtest.db.admin.password" in _r.stdout), (False, False, False))
check("REQ-147f: --dry-run 은 docker 를 기동하지 않음 (config 외 호출 0)", [l for l in _log(_p).splitlines() if " config " not in " %s " % l], [])
check("REQ-147f: ddl 은 prepare-test-env 없으면 init-db/*.sql 절대경로", "-Dtest.schema.ddl=%s,%s" % (_p / "docker/init-db/00-init-schema.sql", _p / "docker/init-db/02-shedlock.sql") in _r.stdout, True)
(_p / ".bbtg/artifacts/test-env/settle.json").write_text(json.dumps({"isolation": {"db_per_test": {"supported": True, "ddl_strategy": "app_migration",
    "ddl_files": ["docker/init-db/02-shedlock.sql"]}}, "quartz": {"present": False}, "scheduled": {"launcher_class": "x.Launcher"}}), encoding="utf-8")
_r = _cli(_p, TEST_ARGS + ["--dry-run", "--batch-parallelism", "4"])
check("REQ-147f: prepare-test-env 값 반영 (ddl·전략·quartz·launcher, allowance 병렬4 → 17)",
      all(s in _r.stdout for s in ("-Dtest.schema.ddl=%s" % (_p / "docker/init-db/02-shedlock.sql"), "-Dtest.schema.ddl-strategy=app_migration",
                                   "-Dtest.scheduled.quartz-on-classpath=false", "-Dtest.scheduled.launcher-class=x.Launcher", "-Dtest.scheduled.startup-allowance=17")), True)

# ---------------------------------------------------------------- REQ-134b 권한 precheck
_p = _proj()
_r = _cli(_p, TEST_ARGS, FAKE_MYSQL_EXIT=1, FAKE_MYSQL_ERR="ERROR 1044 (42000): Access denied for user 'root'@'%' to database 'bbtg_precheck_R1'")
check("REQ-134b: CREATE 권한 없음 → exit 3 + --isolation lock 안내", (_r.returncode, "--isolation lock" in _r.stdout), (3, True))
check("REQ-147d: 권한 precheck 는 bbtg_precheck_<run> CREATE→DROP", "CREATE DATABASE bbtg_precheck_R1; DROP DATABASE bbtg_precheck_R1" in _log(_p), True)
check("REQ-523a(T12-c): 스키마 precheck mysql — 관리자 비밀번호(hunter2)는 docker argv 에 없고 -e MYSQL_PWD 이름만",
      ("hunter2" in _log(_p), all("-e MYSQL_PWD db mysql -uroot" in l for l in _log(_p).splitlines() if "bbtg_precheck_R1" in l)), (False, True))
open(_p / "docker.log", "w").close()
_r = _cli(_p, TEST_ARGS + ["--isolation", "lock"], FAKE_MYSQL_EXIT=1, FAKE_MYSQL_ERR="ERROR 1044 (42000): Access denied")
check("REQ-134b: --isolation lock 이면 권한 precheck·스키마 질의 생략 → 테스트 green", (_r.returncode, "bbtg_precheck" in _log(_p), "SHOW DATABASES" in _log(_p)), (0, False, False))

# Fix round 1 (리뷰 Important 1): db-per-test 기준값을 못 읽으면 lock 으로 조용히 내리지 않고 exit 3
_NO_URL = [a for i, a in enumerate(TEST_ARGS) if a != "--db-url" and (i == 0 or TEST_ARGS[i - 1] != "--db-url")]
_svc = _services(); _svc["scheduled"]["environment"]["SPRING_DATASOURCE_URL"] = "${DB_URL}"
_p = _proj(services=_svc)
_r = _cli(_p, _NO_URL, FAKE_TESTS_MODE="pass")
check("REQ-147: --db-url 없음 + compose URL 보간식 → exit 3 + --db-url 안내 (lock 으로 내리지 않음)",
      (_r.returncode, "--db-url" in _r.stdout, "isolation=lock" in _r.stdout), (3, True, False))
_p = _proj()
_r = _cli(_p, [a if a != DB_URL else "jdbc:postgresql://localhost:5432/settledb" for a in TEST_ARGS], FAKE_TESTS_MODE="pass")
check("REQ-147: PostgreSQL URL + prepare-test-env 판정 없음 → exit 3 (db_per_test 미지원 안내)", (_r.returncode, "--isolation lock" in _r.stdout), (3, True))
_p = _proj()
(_p / ".bbtg/artifacts/test-env/settle.json").write_text(json.dumps({"isolation": {"db_per_test": {"supported": False,
    "reason": "postgresql db_per_test 미지원 — lock 모드"}}}), encoding="utf-8")
_r = _cli(_p, [a if a != DB_URL else "jdbc:postgresql://localhost:5432/settledb" for a in TEST_ARGS], FAKE_TESTS_MODE="pass")
check("REQ-134: prepare-test-env supported=false → lock + 사유 출력, 스키마 질의 없음",
      (_r.returncode, "lock" in _r.stdout and "postgresql db_per_test 미지원" in _r.stdout, "bbtg_precheck" in _log(_p)), (0, True, False))

# ---------------------------------------------------------------- REQ-147e 0건 / 정상
_p = _proj()
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="zero")
check("REQ-147e: 테스트 0건 → exit 1 + 실행 건수 0", (_r.returncode, "실행 건수 0" in _r.stdout), (1, True))
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="pass")
check("REQ-147: 정상 경로 exit 0 + 누수 0 보고", (_r.returncode, "누수 0" in _r.stdout), (0, True))
check("REQ-147: compose up --wait + scheduled·scheduled-inject 이미지 빌드", ("up -d --wait" in _log(_p), "build scheduled scheduled-inject" in _log(_p)), (True, True))
_regtxt = (_p / ".bbtg/artifacts/batch-runs/R1/schemas.txt").read_text(encoding="utf-8").split()
check("REQ-133: 권한 precheck 스키마도 레지스트리에 +/- 기록 (중단 경로 DROP 대상)", ("+bbtg_precheck_R1" in _regtxt, "-bbtg_precheck_R1" in _regtxt), (True, True))

# ---------------------------------------------------------------- REQ-132b run 범위 스키마 누수 (exit 4, 삭제하지 않음)
_p = _proj()
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="pass", FAKE_MYSQL_ROWS="settledb_TR9AB120001\nsettledb_TR12AB120001\n")
check("REQ-132b: 다른 run-id 스키마만 → exit 0", _r.returncode, 0)
open(_p / "docker.log", "w").close()
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="pass", FAKE_MYSQL_ROWS="settledb_TR1AB120001\nsettledb_TR9AB120001\n")
check("REQ-132b: 자기 run-id 스키마 → exit 4 + 목록, DROP 안 함",
      (_r.returncode, "settledb_TR1AB120001" in _r.stdout, "settledb_TR9AB120001" in _r.stdout, "DROP DATABASE IF EXISTS" in _log(_p)), (4, True, False, False))
check("REQ-132a: SHOW DATABASES 는 이 run 접두사만 질의", "SHOW DATABASES LIKE 'settledb\\_TR1%'" in _log(_p), True)
open(_p / "docker.log", "w").close()
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="leak")
check("REQ-132a: 레지스트리 잔존(+ 만) → exit 4 + 목록, DROP 안 함", (_r.returncode, "settledb_TR1AAAA0001" in _r.stdout, "DROP DATABASE IF EXISTS" in _log(_p)), (4, True, False))
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="pass", FAKE_DOCKER_PS="cid1\n")
check("REQ-132c: 컨테이너 잔존 → exit 4 (라벨 범위 정리)", (_r.returncode, "rm -f cid1" in _log(_p)), (4, True))

# ---------------------------------------------------------------- REQ-133 SIGINT / 타임아웃 → 레지스트리 잔존만 DROP
_p = _proj()
_marker = _p / "hang.marker"
_proc = subprocess.Popen([sys.executable, str(_SKILL / "cli.py"), "--project-dir", str(_p), "--docker-compose", "docker/docker-compose.yml"] + TEST_ARGS,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_env(_p, FAKE_TESTS_MODE="hang", FAKE_TESTS_MARKER=str(_marker)))
for _ in range(300):
    if _marker.exists() or _proc.poll() is not None:
        break
    time.sleep(0.1)
time.sleep(0.3)
_proc.send_signal(signal.SIGINT)
try:
    _o, _e = _proc.communicate(timeout=60)
except subprocess.TimeoutExpired:
    _proc.kill(); _o, _e = _proc.communicate()
_drops = [l for l in _log(_p).splitlines() if "DROP DATABASE IF EXISTS" in l]
_reg = _p / ".bbtg/artifacts/batch-runs/R1/schemas.txt"
check("REQ-133a: SIGINT → exit≠0 + 레지스트리 잔존 2건 DROP IF EXISTS + 컨테이너 정리 호출",
      (_proc.returncode != 0, len(_drops), any("label=bbtg.run=R1" in l for l in _log(_p).splitlines())), (True, 2, True))
check("REQ-133b: 예약만 된 이름도 DROP IF EXISTS 로 오류 없이 처리 → 레지스트리 잔존 ∅", rsj.read_registry(_reg), set())
check("REQ-595a: SIGINT 경로 — 이 run 의 agent 설정·overlay 를 지운다 (리뷰 F2)",
      ((_p / "docker/bbtg-agent-cfg/TR1AAAA0001.properties").exists(), (_p / "docker/bbtg-overlay/TR1AAAA0001").exists(),
       (_p / "docker/bbtg-agent-cfg").is_dir()), (False, False, True))
_ll = _log(_p).splitlines()
_first_ps = next((i for i, l in enumerate(_ll) if "ps -aq --filter label=bbtg.run=R1" in l), -1)
_first_drop = next((i for i, l in enumerate(_ll) if "DROP DATABASE IF EXISTS" in l), -1)
check("REQ-133a: 순서 = 컨테이너 정리(라벨 ps) → 레지스트리 DROP", 0 <= _first_ps < _first_drop, True)
_p = _proj()
_r = _cli(_p, TEST_ARGS + ["--test-timeout", "3"], FAKE_TESTS_MODE="hang", FAKE_TESTS_MARKER=str(_p / "m"))
check("REQ-133: 테스트 타임아웃 → exit 1 + 레지스트리 잔존 DROP", (_r.returncode, len([l for l in _log(_p).splitlines() if "DROP DATABASE IF EXISTS" in l])), (1, 2))
check("REQ-595a: 타임아웃 경로 — 이 run 의 agent 설정·overlay 를 지운다 (리뷰 F2)",
      ((_p / "docker/bbtg-agent-cfg/TR1AAAA0001.properties").exists(), (_p / "docker/bbtg-overlay/TR1AAAA0001").exists(),
       (_p / "docker/bbtg-agent-cfg").is_dir()), (False, False, True))
_bad = Path(tempfile.mkdtemp()) / "schemas.txt"
_bad.write_text("+ok_T1\n+bad`; DROP DATABASE x; --\n", encoding="utf-8")
_d = rsj.drop_registered_schemas([FAKE, "compose", "exec", "-T", "db", "mysql"], _bad, Path("."))
check("REQ-133: 레지스트리의 비정상 이름은 DROP 하지 않음", (_d["dropped"], len(_d["rejected"])), (["ok_T1"], 1))

# Fix round 1 (Minor 3·4·5): 머지 실패·javac 실행 불가·두 번째 시그널
import glob as _glob  # noqa: E402
_before = set(_glob.glob(os.path.join(tempfile.gettempdir(), "bbtg-prev-*")))
_mdir = Path(tempfile.mkdtemp()); (_mdir / "batch-TR1AB120001.exec").write_bytes(b"x"); (_mdir / "server-coverage.exec").write_bytes(b"y")
_mres = rsj.merge_run_exec([_mdir / "batch-TR1AB120001.exec"], _mdir / "server-coverage.exec", Path("/nonexistent/jacococli.jar"), include_previous=True)
check("REQ-147: exec 머지 실패 → (False, 사유) + bbtg-prev-* 임시 디렉터리 제거",
      (_mres[0], bool(_mres[1]), set(_glob.glob(os.path.join(tempfile.gettempdir(), "bbtg-prev-*"))) - _before), (False, True, set()))
try:
    rsj.build_override(_proj(), "maven", 17, javac="/nonexistent/javac")
    _bo = "no error"
except rsj.OverrideBuildError as _exc:
    _bo = "OverrideBuildError" if "javac" in str(_exc) else str(_exc)
check("REQ-118d: javac 실행 불가(OSError) → OverrideBuildError(exit 3 경로)", _bo, "OverrideBuildError")
_bz = _proj(jar=None); (_bz / "target").mkdir(); (_bz / "target" / "app.jar").write_bytes(b"not a zip")
_r = _cli(_bz, ["--build-override"] + (["--javac", JAVAC] if _JDK17 else ["--javac", str(_fakejavac17)]))
check("REQ-118d: 깨진 jar → exit 3 + 메시지", (_r.returncode, "jar" in _r.stdout), (3, True))
_prev_int, _prev_term = signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)
try:
    rsj._interrupt_once(signal.SIGTERM, None)
    _io = "no raise"
except KeyboardInterrupt:
    _io = (signal.getsignal(signal.SIGINT) == signal.SIG_IGN, signal.getsignal(signal.SIGTERM) == signal.SIG_IGN)
signal.signal(signal.SIGINT, _prev_int); signal.signal(signal.SIGTERM, _prev_term)
check("REQ-133: 프로브 시그널 → KeyboardInterrupt(teardown) + 두 번째 시그널 무시", _io, (True, True))

# ---------------------------------------------------------------- REQ-149 --launch
_p = _proj()
_r = _cli(_p, ["--project-name", "p", "--run-id", "R7", "--launch", "--", "--bbtg.invoke.target=a.B#m"], FAKE_RUN_EXIT=2, FAKE_RUN_LINES=250)
_ld = _p / ".bbtg/artifacts/batch-runs/R7"
_lrec = json.loads((_ld / "launch.json").read_text(encoding="utf-8")) if (_ld / "launch.json").exists() else {}
check("REQ-149: --launch exit 2 전파 + launch.json 1건", (_r.returncode, sorted(p.name for p in _ld.glob("*.json")) if _ld.exists() else []), (2, ["launch.json"]))
check("REQ-149: stdout_tail ≤ 200줄 + 마스킹", (len(_lrec.get("stdout_tail", "").splitlines()) <= 200, "hunter2" in _lrec.get("stdout_tail", "x hunter2"), "hunter2" in _r.stdout), (True, False, False))
check("REQ-149: 서비스 scheduled-inject + 라벨", any(" run --rm --name bbtg-R7-launch --label bbtg.run=R7 scheduled-inject --bbtg.invoke.target=a.B#m" in l for l in _log(_p).splitlines()), True)

# ---------------------------------------------------------------- REQ-126 --probe-startup (가짜 docker)
_rows = "2026-10-18 00:00:00.000\t2026-10-18 00:10:00.000\n"
_p = _proj()
_r = _cli(_p, ["--run-id", "P1", "--probe-startup", "--probe-shedlock-target", "com.example.S#settleDaily"], FAKE_MYSQL_ROWS=_rows,
          FAKE_STATE_DIR=_p, FAKE_MYSQL_ROWS_RESET="2026-10-18 00:00:05.000\t2026-10-18 00:00:05.000\n", FAKE_DOCKER_ENV_LOG=_p / "denv.log")
_pf = _p / ".bbtg/artifacts/test-env/scheduled-startup.json"
_pj = json.loads(_pf.read_text(encoding="utf-8")) if _pf.exists() else {}
_FIELDS = ["injection_ok", "startup_seconds", "recommended_allowance_seconds", "loader_path", "launcher_class", "grant_ok", "shedlock_lock_held_ok"]
check("REQ-126e: 결과 파일 7필드", (_r.returncode, [k for k in _FIELDS if k not in _pj]), (0, []))
check("REQ-126a·b·c: injection_ok·startup 4.2·권장 13(병렬 기본 2)·grant_ok·launcher",
      [_pj.get(k) for k in ("injection_ok", "startup_seconds", "recommended_allowance_seconds", "grant_ok", "launcher_class")], [True, 4.2, 13, True, LOADER])
check("REQ-126d: ShedLock 선점 → locked_at 불변 → true", _pj.get("shedlock_lock_held_ok"), True)
_pl = _log(_p)
check("REQ-126a: ① inject target=none exit=true + 라벨 bbtg.run=P1",
      ("--label bbtg.run=P1 scheduled-inject --spring.main.sources=io.bbtg.override.BbtgOverrideConfig --bbtg.invoke.exit=true --bbtg.invoke.target=none" in _pl), True)
check("REQ-126d: ④ 대상 호출 + 선점 행 INSERT", ("--bbtg.invoke.target=com.example.S#settleDaily" in _pl, "REPLACE INTO shedlock" in _pl and "'settleDaily'" in _pl), (True, True))
_plmy = [l for l in _pl.splitlines() if " exec " in " %s " % l and " mysql " in " %s " % l]
check("REQ-523a(T12-c): 기동 프로브 mysql — root·앱 비밀번호(root_pass·settle_pass)는 docker argv 에 없고 -e MYSQL_PWD 이름만",
      (bool(_plmy), "root_pass" in _pl, "settle_pass" in _pl, all("-e MYSQL_PWD db mysql" in l for l in _plmy)), (True, False, False, True))
_denv = set((_p / "denv.log").read_text(encoding="utf-8").splitlines()) if (_p / "denv.log").exists() else set()
check("REQ-523a(T12-c): 기동 프로브 mysql 비밀번호는 subprocess env MYSQL_PWD 로 도착 (root·앱 grant 확인 둘 다)",
      sorted(_denv), ["MYSQL_PWD=root_pass", "MYSQL_PWD=settle_pass"])
_p = _proj()
_r = _cli(_p, ["--run-id", "P1", "--probe-startup", "--probe-shedlock-target", "com.example.S#settleDaily=wrongLock"], FAKE_MYSQL_ROWS=_rows,
          FAKE_STATE_DIR=_p, FAKE_MYSQL_ROWS_RESET="2000-01-01 00:00:00.000\t2026-10-18 00:00:05.000\n")
_pj = json.loads((_p / ".bbtg/artifacts/test-env/scheduled-startup.json").read_text(encoding="utf-8"))
check("REQ-126d: 대조(락 만료 후 locked_at 미갱신) → false + 락 이름 불일치 안내 (공허한 true 방지)",
      (_r.returncode, _pj.get("shedlock_lock_held_ok"), "wrongLock" in (_pj.get("shedlock_detail") or "")), (0, False, True))
check("REQ-126b: 프로브 스키마 레지스트리 +/- 상쇄 → 잔존 ∅", ((_p / ".bbtg/artifacts/batch-runs/P1/schemas.txt").read_text(encoding="utf-8").split() if (_p / ".bbtg/artifacts/batch-runs/P1/schemas.txt").exists() else [],
                                                   ), (["+settledb_probe", "-settledb_probe"],))
check("REQ-117: 프로브 출력에 권장 allowance", "권장 allowance 13초" in _r.stdout, True)
_p = _proj(shedlock=False)
_r = _cli(_p, ["--run-id", "P2", "--probe-startup", "--batch-parallelism", "4"])
_pj = json.loads((_p / ".bbtg/artifacts/test-env/scheduled-startup.json").read_text(encoding="utf-8"))
check("REQ-126d: ShedLock 없음 → null, 병렬4 → 17", (_r.returncode, _pj.get("shedlock_lock_held_ok"), _pj.get("recommended_allowance_seconds")), (0, None, 17))
_p = _proj()
_r = _cli(_p, ["--run-id", "P3", "--probe-startup"], FAKE_INVOKE_LINE="", FAKE_RUN_LINES=3)
_pj = json.loads((_p / ".bbtg/artifacts/test-env/scheduled-startup.json").read_text(encoding="utf-8"))
check("REQ-126f: BBTG_INVOKE 미출력 → injection_ok false + error + exit 3", (_r.returncode, _pj.get("injection_ok"), _pj.get("error")), (3, False, "BBTG_INVOKE 미출력"))
check("REQ-126f: 실패 기록·출력 비밀 마스킹 + 프로브 스키마 정리", ("hunter2" in json.dumps(_pj), "hunter2" in _r.stdout + _r.stderr,
      rsj.read_registry(_p / ".bbtg/artifacts/batch-runs/P3/schemas.txt")), (False, False, set()))
_p = _proj(jar="shaded")
_r = _cli(_p, ["--run-id", "P4", "--probe-startup"])
_pj = json.loads((_p / ".bbtg/artifacts/test-env/scheduled-startup.json").read_text(encoding="utf-8"))
check("REQ-126g: 비-Boot MANIFEST → injection_ok false + exit 0", (_r.returncode, _pj.get("injection_ok"), "Boot" in (_pj.get("error") or "")), (0, False, True))
_pl = _log(_p)
check("REQ-126g: 비-Boot 도 ② 원래 entrypoint 기동 시간 측정 → startup_seconds·권장 allowance 기록",
      (_pj.get("startup_seconds"), _pj.get("recommended_allowance_seconds"), _pj.get("grant_ok")), (4.2, 13, True))
check("REQ-126g: 비-Boot 는 scheduled-inject 를 빌드·실행하지 않음 (② scheduled 만)",
      ("scheduled-inject" in _pl, "run -d --name bbtg-P4-probe2 --label bbtg.run=P4 scheduled " in _pl, "build scheduled" in _pl), (False, True, True))
_p = _proj(jar="shaded", override=False)
_r = _cli(_p, ["--run-id", "P4b", "--probe-startup"])
_pj = json.loads((_p / ".bbtg/artifacts/test-env/scheduled-startup.json").read_text(encoding="utf-8")) if (_p / ".bbtg/artifacts/test-env/scheduled-startup.json").exists() else {}
check("REQ-126g: 비-Boot 는 override.jar 없이도 프로브 성공 (프로퍼티 경로 전용)", (_r.returncode, _pj.get("injection_ok"), _pj.get("startup_seconds")), (0, False, 4.2))
_p = _proj(override=False)
_r = _cli(_p, ["--run-id", "P5", "--probe-startup"])
check("REQ-126: override.jar 없음 → exit 3 + --build-override", (_r.returncode, "--build-override" in _r.stdout), (3, True))
_p = _proj(jar=None)
_r = _cli(_p, ["--run-id", "P6", "--probe-startup"])
check("REQ-126: jar 없음 → exit 3 + 패키징 안내", (_r.returncode, "jar" in _r.stdout), (3, True))

# ---------------------------------------------------------------- REQ-118 --build-override
_fakejavac = Path(tempfile.mkdtemp()) / "javac"
_p = _proj()
_r = _cli(_p, ["--build-override", "--javac", str(_fakejavac)])
check("REQ-118d: 호스트 JDK < 17 → exit 3 + 원인", (_r.returncode, "17" in _r.stdout and "JDK" in _r.stdout), (3, True))
_p = _proj(jar=None)
_r = _cli(_p, ["--build-override"] + (["--javac", JAVAC] if JAVAC else []))
check("REQ-118d: jar 없음 → exit 3 + 원인", (_r.returncode, "jar" in _r.stdout), (3, True))
check("REQ-118: 릴리스 탐지 (maven java.version / 기본 17)",
      (rsj.detect_java_release(_p, "maven"), rsj.detect_java_release(Path(tempfile.mkdtemp()), "maven")), (17, 17))
if not _JDK17:
    skip("REQ-118a..c", "JDK 17+ javac/javap 없음 (JAVA_HOME 을 JDK 17+ 로 지정)")
elif not FIXTURE_JAR:
    skip("REQ-118a..c", "픽스처 jar 없음 — mvn -q -f tests/springboot-scheduled/pom.xml -DskipTests package")
else:
    _p = _proj(jar=None)
    (_p / "target").mkdir(exist_ok=True)
    shutil.copy2(FIXTURE_JAR[-1], _p / "target" / FIXTURE_JAR[-1].name)
    _r = _cli(_p, ["--build-override", "--javac", JAVAC], timeout=300)
    _oj = _p / "docker" / "bbtg-override" / "override.jar"
    _names = set(zipfile.ZipFile(_oj).namelist()) if _r.returncode == 0 and _oj.exists() else set()
    check("REQ-118a: override.jar 에 4 클래스", (_r.returncode, sorted(n for n in _names if n.count("/") == 3 and "$" not in n)),
          (0, ["io/bbtg/override/BbtgOverrideConfig.class", "io/bbtg/override/InvokeRunner.class", "io/bbtg/override/NoopTaskScheduler.class",
               "io/bbtg/override/QuartzTriggerRunner.class"]))
    check("REQ-118a: 소스 4종 docker/bbtg-override/src 복사", sorted(p.name for p in (_p / "docker/bbtg-override/src/io/bbtg/override").glob("*.java")),
          ["BbtgOverrideConfig.java", "InvokeRunner.java", "NoopTaskScheduler.java", "QuartzTriggerRunner.java"])
    _jp = subprocess.run([JAVAP, "-v", "-cp", str(_oj), "io.bbtg.override.BbtgOverrideConfig"], capture_output=True, text=True) if _names else None
    check("REQ-118b: javap major version 61 (--release 17)", "major version: 61" in (_jp.stdout if _jp else ""), True)
    _q = _proj(jar=None)
    fake_jar.without_quartz(FIXTURE_JAR[-1], _q / "target" / "app.jar")
    (_q / "docker/bbtg-override/src/io/bbtg/override").mkdir(parents=True)
    (_q / "docker/bbtg-override/src/io/bbtg/override/QuartzTriggerRunner.java").write_text("stale", encoding="utf-8")
    _r = _cli(_q, ["--build-override", "--javac", JAVAC], timeout=300)
    _qn = set(zipfile.ZipFile(_q / "docker/bbtg-override/override.jar").namelist()) if _r.returncode == 0 else {"?"}
    check("REQ-118c: Quartz 없는 jar → 빌드 성공 + QuartzTriggerRunner.class 없음 + 묵은 소스 제거",
          (_r.returncode, any("QuartzTriggerRunner" in n for n in _qn), "io/bbtg/override/BbtgOverrideConfig.class" in _qn,
           (_q / "docker/bbtg-override/src/io/bbtg/override/QuartzTriggerRunner.java").exists()), (0, False, True, False))

# ---------------------------------------------------------------- 3a REQ-253a·c: 브로커 sys prop·리스너 자동 기동 차단·프로브 큐 누수, REQ-238a 이동
from common_lib import run_resources as _rr  # noqa: E402
_MOVED = ["schema_prefix", "show_databases_sql", "filter_run_schemas", "read_registry", "mysql_command", "leaked_schemas", "drop_registered_schemas",
          "schema_precheck", "build_override", "detect_java_release", "find_javac", "merge_run_exec"]
check("REQ-238a: 옮긴 12종을 cli.<name> 으로 재노출 (common_lib.run_resources 와 같은 객체)", [n for n in _MOVED if getattr(rsj, n, None) is not getattr(_rr, n)], [])
def _broker_services():
    s = _services()
    s["kafka"] = {"image": "apache/kafka:3.8.0", "ports": [{"target": 19092, "published": "19092"}]}
    s["rabbitmq"] = {"image": "rabbitmq:3.13-management", "ports": [{"target": 5672, "published": "5673"}, {"target": 15672, "published": "15673"}]}
    return s
_XARGS = "-Dtest.scheduled.extra-args=--spring.kafka.listener.auto-startup=false,--spring.rabbitmq.listener.simple.auto-startup=false," \
         "--spring.rabbitmq.listener.direct.auto-startup=false"
_p = _proj(services=_broker_services())
_r = _cli(_p, TEST_ARGS + ["--dry-run"])
check("REQ-253a: compose 에 브로커 → test.kafka.bootstrap·test.broker.url·test.rabbit.mgmt-url (compose 호스트 포트 기준)",
      (_r.returncode, "-Dtest.kafka.bootstrap=localhost:19092" in _r.stdout, "-Dtest.broker.url=amqp://guest:***@localhost:5673" in _r.stdout,
       "-Dtest.rabbit.mgmt-url=http://localhost:15673" in _r.stdout), (0, True, True, True))
check("REQ-253c: 브로커 → test.scheduled.extra-args 로 리스너 자동 기동 차단 3종 전달", _XARGS in _r.stdout, True)
_p = _proj()
_r = _cli(_p, TEST_ARGS + ["--dry-run"])
check("REQ-253a·c: 브로커 없는 compose 는 브로커 sys prop·extra-args 없음 (2차 동작 불변)",
      [k for k in ("test.kafka.bootstrap", "test.broker.url", "test.rabbit.mgmt-url", "test.scheduled.extra-args") if "-D%s=" % k in _r.stdout], [])
_p = _proj(services=_broker_services())
_r = _cli(_p, TEST_ARGS + ["--dry-run", "--extra-sys-prop", "test.kafka.bootstrap=host.docker.internal:29092"])
check("REQ-253a: --extra-sys-prop 로 준 브로커 키는 사용자 값 1개만", [l.strip() for l in _r.stdout.splitlines() if l.strip().startswith("-Dtest.kafka.bootstrap=")],
      ["-Dtest.kafka.bootstrap=host.docker.internal:29092"])
_p = _proj(services=_broker_services())
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="pass", FAKE_MYSQL_ROWS="bbtg-probe-TR1AB120001-1\nbbtg-probe-TR12AB120001-1\n")
check("REQ-253a: 누수 검사에 bbtg-probe-T<runId> 큐 포함 → exit 4 + 이름 (다른 run 제외, 삭제 안 함)",
      (_r.returncode, "bbtg-probe-TR1AB120001-1" in _r.stdout, "bbtg-probe-TR12AB120001-1" in _r.stdout, "delete_queue" in _log(_p),
       "rabbitmqctl -q list_queues" in _log(_p)), (4, True, False, False, True))
_p = _proj(services=_broker_services())
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="pass")
check("REQ-253a: 프로브 큐 없음 → exit 0 + 누수 0", (_r.returncode, "누수 0" in _r.stdout), (0, True))

# ---------------------------------------------------------------- REQ-131c Java 가 쓴 레지스트리 → Python 리더 (상호 계약)
if not _JDK17:
    skip("REQ-131c (Java 상호 계약)", "JDK 17+ 없음")
else:
    _cls = Path(tempfile.mkdtemp(prefix="rsj-reg-"))
    _tpl = {"SchemaDb.java": _REPO / "skills/common_lib/java_templates/SchemaDb.java",
            "TestSchema.java": _REPO / "skills/common_lib/java_templates/TestSchema.java"}
    for _n, _src in _tpl.items():
        (_cls / _n).write_text(_src.read_text(encoding="utf-8").replace("package ${PACKAGE};", ""), encoding="utf-8")
    shutil.copy2(SUPPORT / "RegistryWriter.java", _cls / "RegistryWriter.java")
    _c = subprocess.run([JAVAC, "-d", str(_cls)] + [str(_cls / n) for n in list(_tpl) + ["RegistryWriter.java"]], capture_output=True, text=True)
    _reg = _cls / "schemas.txt"
    _w = subprocess.run([JAVA, "-Dtest.schema.registry=%s" % _reg, "-cp", str(_cls), "RegistryWriter", "+settledb_TR1AB120001", "+settledb_TR1AB120002",
                         "-settledb_TR1AB120001", "+settledb_TR1AB120003"], capture_output=True, text=True) if _c.returncode == 0 else None
    rsj.append_registry(_reg, "-settledb_TR1AB120003")            # 실행기(중단 경로 DROP)가 이어 쓰는 '-' 줄
    check("REQ-131c: Java TestSchema.registry 파일 → read_registry 잔존 집합",
          (_c.returncode, _w.returncode if _w else -1, rsj.read_registry(_reg)), (0, 0, {"settledb_TR1AB120002"}))

# ─── 4a: 상주형(F6a)만 고르면 주입 precheck 생략 (REQ-532a) ───
_bmd = Path(tempfile.mkdtemp())
(_bmd / "heartbeat-runner-run.json").write_text(json.dumps({"kind": "resident_loop", "pascal_name": "HeartbeatRunnerRun", "trigger": {"service": "scheduled"}}), encoding="utf-8")
(_bmd / "inj-loop-run.json").write_text(json.dumps({"kind": "resident_loop", "pascal_name": "InjLoopRun", "trigger": {"service": "scheduled-inject"}}), encoding="utf-8")
(_bmd / "settle-scheduler-settle-daily.json").write_text(json.dumps({"kind": "scheduled_method", "pascal_name": "SettleSchedulerSettleDaily"}), encoding="utf-8")
check("REQ-532a: resident_only — 상주형만 true, 섞이거나 비었거나 주입 기동이면 false",
      [rsj.resident_only(c, _bmd) for c in ("HeartbeatRunnerRunScheduledBlackBoxTest", "HeartbeatRunnerRunScheduledBlackBoxTest,SettleSchedulerSettleDailyScheduledBlackBoxTest",
                                            "", "InjLoopRunScheduledBlackBoxTest")], [True, False, False, False])

# ─── 4a: 상주 SUT 정리 경로 — 라벨 범위 stop -t 10 → rm -f (REQ-522b, S-I6) ───
from common_lib.coverage_tools import leak_check as _lc  # noqa: E402
os.environ["FAKE_DOCKER_LOG"] = str(Path(tempfile.mkdtemp()) / "graceful.log")
os.environ["FAKE_DOCKER_PS"] = "c1\nc2\n"
_left = _lc("R6", docker_cmd=(FAKE,), graceful=True)
check("REQ-522b: 시그널·시한 초과 정리 — 라벨 범위 stop -t 10 뒤 rm -f", (_left, Path(os.environ["FAKE_DOCKER_LOG"]).read_text().splitlines()),
      (["c1", "c2"], ["ps -aq --filter label=bbtg.run=R6", "stop -t 10 c1 c2", "rm -f c1 c2"]))
os.environ["FAKE_DOCKER_PS"] = ""
check("REQ-522b: run-scheduled-job 의 정리 호출 6곳이 graceful=True (4d Task 21 fix round 1: call 단계 시한 초과 정리 executor_build.run_test 포함)", (Path(__file__).resolve().parent / "cli.py").read_text(encoding="utf-8").count("graceful=True"), 6)

# ─── 4b Task 13: 비 Boot 상주형 실행 — 사전 검사·조건부 빌드·sys props·누수 (REQ-520a, 524b, 526a, 526d, 503a, 552b, 595a) ───
_NB_YML = ('services:\n  db:\n    image: mysql:8.0\n    networks: [default, bbtg-sandbox]\n  wiremock:\n    image: wiremock/wiremock:3.5.4\n'
           '    networks: [default, bbtg-sandbox]\n  scheduled:\n    build: { context: .., dockerfile: docker/Dockerfile }\n    profiles: [scheduled]\n'
           '    restart: "no"\n    environment:\n      TZ: UTC\n      JAVA_TOOL_OPTIONS: ${JAVA_TOOL_OPTIONS:-}\n'
           '    volumes: ["./jacoco-agent:/jacoco", "./jacoco-output:/jacoco-output"]\n    networks: [bbtg-sandbox]\n'
           '    entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]\nnetworks:\n  bbtg-sandbox: { internal: true }\n')   # render_plain 모양
_NB_CLASS = "ReportSchedulerReportsDailyScheduledBlackBoxTest"
_NB_OVERRIDES = [{"key": "app.db.url", "via": "jvm_sysprop", "role": "db_url", "source": {"kind": "property_source"}},
                 {"key": "app.db.password", "via": "jvm_sysprop", "role": "db_password", "source": {"kind": "property_source"}},
                 {"key": "job.cron", "via": "overlay_file", "role": "schedule", "source": {"kind": "classpath_file", "file": "job.properties"}}]


def _nb_services(nets=("bbtg-sandbox",), internal=True):
    return {"services": {"db": {"image": "mysql:8.0", "environment": {"MYSQL_ROOT_PASSWORD": "root_pass"}, "networks": {"default": None, "bbtg-sandbox": None}},
                         "wiremock": {"image": "wiremock/wiremock:3.5.4", "networks": {"default": None, "bbtg-sandbox": None}},
                         "scheduled": {"profiles": ["scheduled"], "environment": {"TZ": "UTC", "JAVA_TOOL_OPTIONS": "${JAVA_TOOL_OPTIONS:-}"},
                                       "networks": {n: None for n in nets}, "entrypoint": ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]}},
            "networks": {"bbtg-sandbox": {"internal": internal}}, "name": "p"}


def _nb_proj(model=None, yml=_NB_YML, maps=None, password="app_pass_secret", runtime_patch=None, digest=True):
    """비 Boot(spring) 상주형 앱 — scheduled-startup.json·override.jar 없음 (REQ-520a)."""
    d = Path(tempfile.mkdtemp(prefix="rsj-nb-")).resolve()
    (d / "docker").mkdir()
    (d / "docker" / "docker-compose.yml").write_text(yml, encoding="utf-8")
    (d / ".bbtg/artifacts/test-env").mkdir(parents=True)
    (d / ".bbtg/artifacts/batch-map").mkdir(parents=True)
    (d / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps({
        "runtime": "spring", "adapter": "spring", "build": "maven", "db_type": "mysql", "strategy": "runnable_jar", "jar": "target/app.jar",
        "container_db": {"url": "jdbc:mysql://db:3306/settledb?connectionTimeZone=UTC", "user": "app_user", "password": password},
        "services": ["scheduled"], "wiremock_aliases": []}), encoding="utf-8")
    fake_jar.shaded_jar(d / "target" / "app.jar")
    _rt = json.loads((d / ".bbtg/artifacts/test-env/runtime.json").read_text(encoding="utf-8"))
    if digest:                                                     # prepare-test-env save_runtime 이 기록하는 jar 내용 다이제스트
        _rt["jar_digest"] = rsj.jar_content_digest(d / "target" / "app.jar")
    _rt.update(runtime_patch or {})
    (d / ".bbtg/artifacts/test-env/runtime.json").write_text(json.dumps(_rt), encoding="utf-8")
    for i, m in enumerate(maps if maps is not None else [{}]):
        base = {"kind": "quartz_job", "runtime": "spring", "name": "reportScheduler/reports.daily", "pascal_name": "ReportSchedulerReportsDaily",
                "overrides": _NB_OVERRIDES, "readiness": {"kind": "log_literal", "value": "scheduler started", "timeout_s": 120, "fire_lead_s": 30},
                "injection": {"mode": "none"}}
        base.update(m)
        (d / (".bbtg/artifacts/batch-map/m%d.json" % i)).write_text(json.dumps(base), encoding="utf-8")
    (d / "pom.xml").write_text("<project><properties><java.version>17</java.version></properties></project>\n", encoding="utf-8")
    (d / "compose.json").write_text(json.dumps(model if model is not None else _nb_services()), encoding="utf-8")
    return d


NB_ARGS = ["--project-name", "p", "--run-id", "R1", "--db-url", DB_URL, "--db-admin-user", "root", "--db-admin-password", "hunter2",
           "--no-coverage", "--skip-package", "--test-classes", _NB_CLASS, "--test-cmd", "%s %s" % (shlex.quote(sys.executable), shlex.quote(str(FAKE_TESTS)))]

check("REQ-526d: sandbox_yaml_errors(service=scheduled) catches non-sandbox network",
      (rsj.rbj.sandbox_yaml_errors(_NB_YML, service="scheduled"),
       [e.split(":")[0] for e in rsj.rbj.sandbox_yaml_errors(_NB_YML.replace("    networks: [bbtg-sandbox]\n", "    networks: [default, bbtg-sandbox]\n"), service="scheduled")]),
      ([], ["compose YAML"]))
check("REQ-526d: sandbox_yaml_errors(service=batch) unchanged — scheduled 만 있는 YAML 에서 batch 블록 없음", rsj.rbj.sandbox_yaml_errors(_NB_YML),
      ["compose YAML: batch 서비스 블록이 없습니다"])
_p = _nb_proj()
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-520a: non-Boot run does not require scheduled-startup.json/override.jar", (_r.returncode, "--probe-startup" in _r.stdout, "--build-override" in _r.stdout),
      (0, False, False))
_dp = {l.strip().split("=", 1)[0]: l.strip().split("=", 1)[1] for l in _r.stdout.splitlines() if l.strip().startswith("-Dtest.") and "=" in l}
check("REQ-524b: non-Boot sys props — agent/agent-cfg/overlay dir, runtime-json, project-dir, forms marker, app user from runtime.json",
      [_dp.get("-D" + k) for k in ("test.scheduled.agent-dir", "test.scheduled.agent-cfg-dir", "test.scheduled.overlay-dir", "test.scheduled.runtime-json",
                                   "test.scheduled.project-dir", "test.scheduled.forms", "test.db.user")],
      [str(_p / "docker" / "bbtg-agent"), str(_p / "docker" / "bbtg-agent-cfg"), str(_p / "docker" / "bbtg-overlay"),
       str(_p / ".bbtg/artifacts/test-env/runtime.json"), str(_p), "required", "app_user"])
check("REQ-524b: --dry-run 은 runtime.json container_db 비밀번호를 출력하지 않는다", "app_pass_secret" in _r.stdout + _r.stderr, False)
_p = _nb_proj(model=_nb_services(nets=("default", "bbtg-sandbox")))
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-526d: non-Boot scheduled not only on sandbox → exit 3", (_r.returncode, "scheduled 서비스가 internal bbtg-sandbox" in _r.stdout), (3, True))
_p = _nb_proj(yml=_NB_YML.replace("  bbtg-sandbox: { internal: true }\n", "  bbtg-sandbox: {}\n"))
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-526d: non-Boot compose YAML 원문 — internal 없으면 exit 3 (모델이 통과해도)", (_r.returncode, "compose YAML" in _r.stdout), (3, True))
_p = _nb_proj(maps=[{"injection": {"mode": "agent"}, "agent": {"sites": [], "quartz": [{"sched": "reportScheduler", "fire": ["reports.daily"], "pause": []}]}}])
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-552b: agent map without build → exit 3 (run --build-agent)", (_r.returncode, "--build-agent" in _r.stdout), (3, True))
_p = _nb_proj(maps=[{"overrides": _NB_OVERRIDES + [{"key": "x.y", "via": "env", "role": "mystery", "source": {"kind": "sysenv"}}]}])
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-524b: unknown-role override → exit 3", (_r.returncode, "override_unverified:" in _r.stdout and "x.y" in _r.stdout), (3, True))
_p = _nb_proj(password="")
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-524b: empty override value (container_db.password 없음) → exit 3", (_r.returncode, "override_unverified:" in _r.stdout and "app.db.password" in _r.stdout), (3, True))
_p = _nb_proj(maps=[{}, {"name": "reportScheduler/reports.broken", "pascal_name": "ReportSchedulerReportsBroken", "generation": "unsupported",
                         "generation_reasons": ["trigger_unavailable: hardcoded"]}])
_r = _cli(_p, [a if a != _NB_CLASS else "com.x.ReportSchedulerReportsBrokenScheduledBlackBoxTest" for a in NB_ARGS] + ["--dry-run"])
_r2 = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-503a: selected class of unsupported batch-map (pascal_name match) → exit 3; 다른 클래스는 통과",
      (_r.returncode, "ReportSchedulerReportsBrokenScheduledBlackBoxTest" in _r.stdout and "trigger_unavailable:" in _r.stdout, _r2.returncode), (3, True, 0))
_p = _nb_proj()
_argvf, _envf = _p / "argv.json", _p / "env.json"
_r = _cli(_p, NB_ARGS, FAKE_TESTS_MODE="pass", FAKE_TESTS_ARGV=_argvf, FAKE_TESTS_ENV=_envf)
_builds = [l for l in _log(_p).splitlines() if " build " in " %s " % l]
check("REQ-526a: compose build lists only existing services", (_r.returncode, [l.split(" build ", 1)[1] for l in _builds]), (0, ["scheduled"]))
_seen_argv = json.loads(_argvf.read_text(encoding="utf-8")) if _argvf.exists() else []
_seen_env = json.loads(_envf.read_text(encoding="utf-8")) if _envf.exists() else {}
check("REQ-524b: forms marker and secret env passed (secret not in argv)",
      ("-Dtest.scheduled.forms=required" in _seen_argv, any("app_pass_secret" in a for a in _seen_argv),
       json.loads(_seen_env.get("BBTG_SCHED_SECRET_VALUES", "null") or "null"), "app_pass_secret" in _r.stdout + _r.stderr),
      (True, False, ["app_pass_secret", "hunter2"], False))          # admin 비밀번호도 리터럴 마스킹 대상 (리뷰 F6)
check("REQ-524b: 비 Boot 앱 비밀번호는 runtime.json container_db.password 폴백 — env BBTG_SCHED_DB_PASSWORD 로만, -Dtest.db.password 없음",
      (_seen_env.get("BBTG_SCHED_DB_PASSWORD"), any(a.startswith("-Dtest.db.password=") for a in _seen_argv)), ("app_pass_secret", False))
_p = _nb_proj(password="pw")
_r = _cli(_p, [a if a != "hunter2" else "rt" for a in NB_ARGS], FAKE_TESTS_MODE="pass", FAKE_TESTS_ENV=_p / "env.json")
_seen_env = json.loads((_p / "env.json").read_text(encoding="utf-8")) if (_p / "env.json").exists() else {}
check("REQ-524b: 비밀 리터럴이 없어도(4자 미만) 표식이 있으면 BBTG_SCHED_SECRET_VALUES 는 항상 전달 ([])", (_r.returncode, _seen_env.get("BBTG_SCHED_SECRET_VALUES")), (0, "[]"))
_p = _nb_proj()
_r = _cli(_p, NB_ARGS + ["--db-password", "given_pw_1"], FAKE_TESTS_MODE="pass", FAKE_TESTS_ARGV=_p / "argv.json", FAKE_TESTS_ENV=_p / "env.json")
_seen_argv = json.loads((_p / "argv.json").read_text(encoding="utf-8")) if (_p / "argv.json").exists() else []
_seen_env = json.loads((_p / "env.json").read_text(encoding="utf-8")) if (_p / "env.json").exists() else {}
check("REQ-524b·523a(T12-c·e): --db-password·관리자 비밀번호는 테스트 JVM argv 에 없고 env(BBTG_DB_PASSWORD·BBTG_DB_ADMIN_PASSWORD)로만, 4b 폴백 env 없음",
      (_r.returncode, [a for a in _seen_argv if "given_pw_1" in a or "hunter2" in a or a.startswith(("-Dtest.db.password", "-Dtest.db.admin.password"))],
       _seen_env.get("BBTG_DB_PASSWORD"), _seen_env.get("BBTG_DB_ADMIN_PASSWORD"), "BBTG_SCHED_DB_PASSWORD" in _seen_env), (0, [], "given_pw_1", "hunter2", False))
_p = _nb_proj(maps=[{"overrides": [o for o in _NB_OVERRIDES if o["role"] != "db_password"]}], password="")
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-524b: 비 Boot db_per_test 인데 앱 DB 비밀번호 없음(--db-password·container_db.password 둘 다) → exit 3",
      (_r.returncode, "--db-password" in _r.stdout), (3, True))
_r = _cli(_p, NB_ARGS + ["--dry-run", "--isolation", "lock"])
check("REQ-524b: lock 모드면 앱 DB 비밀번호 없이도 진행", _r.returncode, 0)
# 리뷰 F1: scheduled 경로의 runtime.json 규칙 (spec §10 첫 항목·jar 다이제스트·services)
_p = _nb_proj()
(_p / ".bbtg/artifacts/test-env/runtime.json").unlink()
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-520a: non-Boot runtime.json missing → exit 3", (_r.returncode, "runtime.json 없음" in _r.stdout), (3, True))
_p = _nb_proj(runtime_patch={"unsupported": ["build_unsupported: gradle build (4a F2 supports Maven only)"]})
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-520a: non-Boot runtime.unsupported → exit 3 (사유 전파)", (_r.returncode, "build_unsupported:" in _r.stdout), (3, True))
_p = _nb_proj(runtime_patch={"services": ["batch"]})
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-526d: non-Boot runtime.json services 에 scheduled 없음 → exit 3", (_r.returncode, "services=['batch']" in _r.stdout), (3, True))
_p = _nb_proj(runtime_patch={"jar_digest": "0" * 64})
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-526d: non-Boot jar digest mismatch (runtime.json jar_digest) → exit 3 stale jar", (_r.returncode, "stale jar" in _r.stdout), (3, True))
_p = _nb_proj(digest=False)
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-526d: non-Boot runtime.json 에 jar_digest 없음 → exit 3 (fail closed)", (_r.returncode, "jar_digest" in _r.stdout), (3, True))
_p = _nb_proj()
(_p / "target" / "app.jar").unlink()
_r = _cli(_p, NB_ARGS + ["--dry-run"])
check("REQ-526d: 패키징 전(jar 없음)이면 사전 검사는 jar 다이제스트를 미룬다", _r.returncode, 0)
_r = _cli(_p, NB_ARGS, FAKE_TESTS_MODE="pass")
check("REQ-526d: 패키징 뒤에도 jar 가 다르면(없으면) compose build 전에 exit 3",
      (_r.returncode, "stale jar" in _r.stdout, any(" build " in " %s " % l for l in _log(_p).splitlines())), (3, True, False))
check("REQ-503a: _test_class_name 폴백은 EntryPoint.pascal_name() 규칙 (pascal_name 없는 batch-map)",
      (rsj.rbj._test_class_name({"name": "legacy-export"}), rsj.rbj._test_class_name({"name": "a.b/c", "pascal_name": "X"}, "ScheduledBlackBoxTest")),
      ("LegacyExportBatchBlackBoxTest", "XScheduledBlackBoxTest"))
_p = _nb_proj()
_r = _cli(_p, NB_ARGS, FAKE_TESTS_MODE="cfgleak")
check("REQ-595a: leftover agent cfg / overlay for this RUN_ID → exit 4 (보고 + 이 run 것만 정리)",
      (_r.returncode, "TR1AAAA0001.properties" in _r.stdout, "bbtg-overlay/TR1AAAA0001" in _r.stdout,
       (_p / "docker/bbtg-agent-cfg/TR1AAAA0001.properties").exists(), (_p / "docker/bbtg-overlay/TR1AAAA0001").exists()), (4, True, True, False, False))
_p = _nb_proj()
(_p / "docker/bbtg-agent-cfg").mkdir(parents=True)
(_p / "docker/bbtg-agent-cfg/TR9AAAA0001.properties").write_text("version=1\n", encoding="utf-8")
(_p / "docker/bbtg-overlay/TR9AAAA0001").mkdir(parents=True)
_r = _cli(_p, NB_ARGS, FAKE_TESTS_MODE="pass")
check("REQ-595a: 다른 RUN_ID 의 agent cfg·overlay 는 누수로 보지 않고 지우지 않는다",
      (_r.returncode, (_p / "docker/bbtg-agent-cfg/TR9AAAA0001.properties").exists(), (_p / "docker/bbtg-overlay/TR9AAAA0001").exists()), (0, True, True))
_p = _nb_proj()
_r = _cli(_p, NB_ARGS, FAKE_TESTS_MODE="recleak")
check("REQ-595a: run record leak:true(<tid>.leak) → exit 4", (_r.returncode, "TR1AAAA0001" in _r.stdout), (4, True))
_p = _nb_proj()
_r = _cli(_p, ["--build-override", "--probe-startup", "--run-id", "R2"])
check("REQ-520a: --build-override·--probe-startup 은 비 Boot 에서 건너뛰고 안내 (exit 0, docker 호출 없음)",
      (_r.returncode, _r.stdout.count("Boot 앱 전용"), (_p / "docker/bbtg-override/override.jar").exists(),
       (_p / ".bbtg/artifacts/test-env/scheduled-startup.json").exists(), [l for l in _log(_p).splitlines() if " config " not in " %s " % l]),
      (0, 2, False, False, []))
# Boot 앱: F7 agent 진입점만 agent 빌드 검사가 더해지고, 나머지(빌드 목록·표식 없음)는 2차 그대로
_p = _proj()
(_p / ".bbtg/artifacts/batch-map").mkdir(parents=True, exist_ok=True)
(_p / ".bbtg/artifacts/batch-map/poll.json").write_text(json.dumps({"kind": "executor_task", "runtime": "boot", "name": "com.x.Poll#start@1",
                                                                    "pascal_name": "PollStart", "injection": {"mode": "agent"}, "agent": {"sites": []}}), encoding="utf-8")
_r = _cli(_p, TEST_ARGS + ["--dry-run"])
check("REQ-552b: Boot F7 agent map without agent build → exit 3", (_r.returncode, "--build-agent" in _r.stdout), (3, True))
_p = _proj()
_r = _cli(_p, TEST_ARGS, FAKE_TESTS_MODE="pass", FAKE_TESTS_ARGV=_p / "argv.json")
_seen_argv = json.loads((_p / "argv.json").read_text(encoding="utf-8")) if (_p / "argv.json").exists() else []
check("REQ-526c: Boot 실행은 forms 표식 없음 + agent dir sys prop 전달 + scheduled·scheduled-inject 빌드",
      (_r.returncode, "-Dtest.scheduled.forms=required" in _seen_argv, "-Dtest.scheduled.agent-dir=%s" % (_p / "docker" / "bbtg-agent") in _seen_argv,
       [l.split(" build ", 1)[1] for l in _log(_p).splitlines() if " build " in " %s " % l]), (0, False, True, ["scheduled scheduled-inject"]))

# ─── 4b: bbtg Java agent — 실제 JVM 시나리오 (REQ-531d·533b·533c·542a·523b) ───
_AGENT_TMP = Path(tempfile.mkdtemp(prefix="rsj-agent-root-"))     # 이 블록의 임시 파일은 모두 여기 — 끝에서 지운다(BBTG_KEEP_TMP=1 이면 남김)


def _atmp(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix, dir=str(_AGENT_TMP)))


def _m2_jar(group, artifact, version, classifier=""):
    """~/.m2 의 jar. 없으면 mvn dependency:copy 로 임시 디렉터리에 받는다(네트워크). 둘 다 실패하면 None."""
    name = "%s-%s%s.jar" % (artifact, version, ("-" + classifier) if classifier else "")
    jar = Path.home() / ".m2" / "repository" / group.replace(".", "/") / artifact / version / name
    if jar.is_file():
        return jar
    mvn = shutil.which("mvn")
    if not mvn:
        return None
    tmp = _atmp("rsj-m2-")
    coords = "%s:%s:%s:jar%s" % (group, artifact, version, (":" + classifier) if classifier else "")
    try:
        subprocess.run([mvn, "-q", "dependency:copy", "-Dartifact=" + coords, "-DoutputDirectory=" + str(tmp)],
                       capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return (tmp / name) if (tmp / name).is_file() else None


_SCENARIO_SRC = SUPPORT / "AgentScenario.java"
_SITE_TOKEN = __import__("re").compile(r"\.(scheduleAtFixedRate|scheduleWithFixedDelay|schedule)\(")


def _scenario_sites():
    """`// SITE:<x>` 표식 줄 → {x: line}. 표식 줄에 등록 메서드명 토큰이 없으면 그 사이트는 빠진다(정적 정의 위반)."""
    sites = {}
    for no, text in enumerate(_SCENARIO_SRC.read_text(encoding="utf-8").splitlines(), 1):
        if "// SITE:" in text and _SITE_TOKEN.search(text.split("//", 1)[0]):
            sites[text.rsplit("// SITE:", 1)[1].strip()] = no
    return sites


def _agent_cfg(path, sites):
    plan = [("a", "mainSites", "fire", ""), ("c", "mainSites", "fire", "500"), ("d", "mainSites", "fire", "500"),
            ("e", "mainSites", "fire", "500"), ("f", "mainSites", "suppress", ""), ("g", "helperSchedule", "fire", "")]
    lines = ["version=1"]
    for n, (key, method, action, period) in enumerate(plan, 1):
        line = sites.get(key, 0)
        lines += ["site.%d.id=site-%s:AgentScenario#%s:%d" % (n, key, method, line), "site.%d.class=AgentScenario" % n,
                  "site.%d.method=%s" % (n, method), "site.%d.line=%d" % (n, line), "site.%d.action=%s" % (n, action),
                  "site.%d.period_ms=%s" % (n, period)]
    lines += ["quartz.1.sched=qa", "quartz.1.fire=g.fireMe,g.fireEarly", "quartz.1.pause=g.pauseMe"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _run_scenario(agent_dir, cp_jars, jacoco_jar, scenario="main-sites", cfg_text=None, jvm_args=()):
    """시나리오 컴파일·실행. 반환 {rc, elapsed, results, stderr, exec_size, compile_err}."""
    work = _atmp("rsj-agent-run-")
    classes = work / "classes"
    classes.mkdir()
    cp = os.pathsep.join(str(j) for j in cp_jars)
    c = subprocess.run([JAVAC, "-encoding", "UTF-8", "-cp", cp, "-d", str(classes), str(_SCENARIO_SRC)], capture_output=True, text=True)
    out = {"rc": None, "elapsed": None, "results": {}, "stderr": "", "exec_size": 0, "compile_err": c.stderr if c.returncode else ""}
    if c.returncode:
        return out
    cfg = work / "agent.properties"
    if cfg_text is None:
        _agent_cfg(cfg, _scenario_sites())
    else:
        cfg.write_text(cfg_text, encoding="utf-8")
    exec_file = work / "jacoco.exec"
    jto = "-javaagent:%s=destfile=%s,includes=AgentScenario* -javaagent:%s=%s" % (jacoco_jar, exec_file, Path(agent_dir) / "bbtg-agent.jar", cfg)
    env = dict(os.environ, JAVA_TOOL_OPTIONS=jto)
    t0 = time.time()
    try:
        p = subprocess.run([JAVA] + list(jvm_args) + ["-cp", str(classes) + os.pathsep + cp, "AgentScenario", scenario], capture_output=True, text=True, env=env, timeout=30)
        out["rc"], out["stderr"] = p.returncode, p.stderr
        for ln in p.stdout.splitlines():
            if ln.startswith("RESULT ") and "=" in ln:
                k, v = ln[len("RESULT "):].split("=", 1)
                out["results"][k] = int(v) if v.lstrip("-").isdigit() else v
    except subprocess.TimeoutExpired as exc:
        out["rc"], out["stderr"] = "timeout", (exc.stderr or b"").decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    out["elapsed"] = time.time() - t0
    out["exec_size"] = exec_file.stat().st_size if exec_file.is_file() else 0
    return out


try:
    _abspec = importlib.util.spec_from_file_location("rsj_agent_build", _SKILL / "agent_build.py")
    agent_build = importlib.util.module_from_spec(_abspec); _abspec.loader.exec_module(agent_build)
except Exception as _exc:                     # red 단계: 모듈 없음 → 아래 검사가 전부 FAIL 로 남는다
    agent_build = None
    print("  (agent_build 로드 실패: %s)" % _exc)


def _build(out_dir):
    try:
        return agent_build.build_agent(out_dir, JAVAC)
    except Exception as exc:                  # noqa: BLE001 — 검사 값으로 남긴다
        return {"error": str(exc)}


_AGENT_FILES = ["bbtg-agent-boot.jar", "bbtg-agent-impl.jar", "bbtg-agent.jar", "build.json", "lib/byte-buddy-1.14.19.jar"]


def _agent_files(d):
    return sorted(f for f in _AGENT_FILES if (Path(d) / f).is_file())


check("REQ-533b: JDK 17 available for agent selftest", _JDK17, True)
if _JDK17:
    _aout = _atmp("rsj-agent-") / "bbtg-agent"
    _b1 = _build(_aout) if agent_build else {"error": "no agent_build"}
    _b2 = _build(_aout) if agent_build else {"error": "no agent_build"}
    check("REQ-533b: build_agent idempotent (second call built=False)",
          (_b1.get("built"), _b2.get("built"), bool(_b1.get("digest")) and _b1.get("digest") == _b2.get("digest"), _agent_files(_aout),
           sorted(_b1.get("files") or [])),
          (True, False, True, sorted(_AGENT_FILES), sorted(_AGENT_FILES)))
    _q232 = _m2_jar("org.quartz-scheduler", "quartz", "2.3.2")
    _slf17 = _m2_jar("org.slf4j", "slf4j-api", "1.7.36")
    _jac = _m2_jar("org.jacoco", "org.jacoco.agent", "0.8.15", "runtime")
    check("REQ-531d: quartz 2.3.2 + slf4j-api 1.7.36 + jacoco agent available (~/.m2 or mvn)", (bool(_q232), bool(_slf17), bool(_jac)), (True, True, True))
    _sites = _scenario_sites()
    check("REQ-533b: scenario static site lines computed (a,c,d,e,f,g; chained call on .scheduleWithFixedDelay( line)",
          sorted(_sites), ["a", "c", "d", "e", "f", "g"])
    _ok_build = "built" in _b1
    _s = _run_scenario(_aout, [_q232, _slf17], _jac) if (_ok_build and _q232 and _slf17 and _jac) else {"rc": None, "results": {}, "stderr": "", "exec_size": 0, "elapsed": None}
    _res = _s["results"]
    if _s.get("compile_err"):
        print("  (AgentScenario 컴파일 실패)\n" + _s["compile_err"][-2000:])
    if _s["rc"] not in (0, None):
        print("  (시나리오 stderr tail)\n" + "\n".join(_s["stderr"].splitlines()[-30:]))
    check("REQ-533b: scenario JVM exits within 30s", (_s["rc"], _s["elapsed"] is not None and _s["elapsed"] < 30), (0, True))
    check("REQ-533b: STPE fire site runs immediately (r1>=1)", _res.get("r1", 0) >= 1, True)
    check("REQ-533b: unmatched registration unchanged (r2==0)", _res.get("r2"), 0)
    check("REQ-533b: chained-call site line matches (r3>=2 with period_ms)", _res.get("r3", 0) >= 2, True)
    check("REQ-533b: MINUTES-unit period_ms honored", (3 <= _res.get("r3", 0) <= 20, _res.get("r3")), (True, _res.get("r3")))
    _t1p, _t2p = _res.get("t1_period_ms", -1), _res.get("t2_period_ms", -1)
    # 첫 실행이 900ms 걸린다: 2→3번째 간격이 fixed-rate(+) ≈ 100ms(따라잡기), fixed-delay(−) ≈ 500ms — 두 범위는 겹치지 않는다
    check("REQ-533b: Timer fixed-rate fire + period sign kept", (_res.get("t1", 0) >= 3, isinstance(_t1p, int) and 0 <= _t1p <= 300, _t1p), (True, True, _t1p))
    check("REQ-533b: Timer fixed-delay fire + period sign kept", (_res.get("t2", 0) >= 3, isinstance(_t2p, int) and 350 <= _t2p <= 800, _t2p), (True, True, _t2p))
    check("REQ-542a: suppress site never runs (r4==0)", (_res.get("r4"), "BBTG_AGENT applied site=site-f:AgentScenario#mainSites:%d action=suppress" % _sites.get("f", 0) in _s["stderr"]), (0, True))
    _g_id = "site-g:AgentScenario#helperSchedule:%d" % _sites.get("g", 0)
    _g_lines = [l for l in _s["stderr"].splitlines() if l.startswith("BBTG_AGENT applied site=%s " % _g_id)]
    check("REQ-533c: concurrent registrations all fired (helper==16), applied once + count lines",
          (_res.get("helper"), [l for l in _g_lines if " count=" not in l],
           sorted(int(l.rsplit("count=", 1)[1]) for l in _g_lines if " count=" in l)),
          (16, ["BBTG_AGENT applied site=%s action=fire" % _g_id], list(range(2, 17))))
    check("REQ-531d: quartz fire works when start precedes scheduleJob (qa.fireMe==1)",
          (_res.get("qa.fireMe"), _res.get("qa.fireMe.trigger"), "BBTG_AGENT quartz sched=qa action=fire keys=g.fireMe result=ok" in _s["stderr"]),
          (1, "PAUSED", True))
    check("REQ-531d: quartz fire works when scheduleJob precedes start — original trigger paused at start-enter (qa.fireEarly==1)",
          (_res.get("qa.fireEarly"), _res.get("qa.fireEarly.trigger"), "BBTG_AGENT quartz sched=qa action=fire keys=g.fireEarly result=ok" in _s["stderr"]),
          (1, "PAUSED", True))
    check("REQ-531d: exactly once per (sched, JobKey) despite later added events",
          (_res.get("qa.fireMe"), _res.get("qa.fireEarly"), len([l for l in _s["stderr"].splitlines() if l.startswith("BBTG_AGENT quartz sched=qa action=fire ")])),
          (1, 1, 2))
    # qb 는 qa 보다 먼저 시작된다 — 이름 검사가 없으면 qb 의 start-exit 에서 g.fireMe 가 발화된다
    check("REQ-531d: other scheduler with same JobKey untouched (qb.fireMe==0)", (_res.get("qb.fireMe"), _res.get("qa.fireMe")), (0, 1))
    check("REQ-542a: quartz pause (qa.pauseMe==0)",
          (_res.get("qa.pauseMe"), "BBTG_AGENT quartz sched=qa action=pause keys=g.pauseMe result=ok" in _s["stderr"]), (0, True))
    check("REQ-523b: JaCoCo exec written alongside bbtg agent",
          (_s["exec_size"] > 0, "BBTG_AGENT ready version=1 sites=6 clock=no" in _s["stderr"]), (True, True))
    _bad = _run_scenario(_aout, [_q232, _slf17], _jac, scenario="bad-config",
                         cfg_text="version=1\nsite.1.id=x\nsite.1.class=a b\nsite.1.method=m\nsite.1.line=1\nsite.1.action=fire\n") \
        if (_ok_build and _q232 and _slf17 and _jac) else {"rc": None, "results": {}, "stderr": ""}
    check("REQ-533b: bad agent config fails JVM startup + BBTG_AGENT error=",
          (_bad["rc"] not in (0, None, "timeout"), "BBTG_AGENT error=" in _bad["stderr"], "started" in _bad["results"]), (True, True, False))
    # final review #6: 같은 (class, method, line) 사이트 둘 — 뒤 것을 조용히 버리지 않고 premain 에서 fail closed
    _dup_site = "site.%d.id=%s\nsite.%d.class=AgentScenario\nsite.%d.method=mainSites\nsite.%d.line=40\nsite.%d.action=%s\n"
    _dup = _run_scenario(_aout, [_q232, _slf17], _jac, scenario="bad-config",
                         cfg_text="version=1\n" + _dup_site % (1, "executor:AgentScenario#mainSites:40", 1, 1, 1, 1, "fire")
                         + _dup_site % (2, "timer:AgentScenario#mainSites:40", 2, 2, 2, 2, "suppress")) \
        if (_ok_build and _q232 and _slf17 and _jac) else {"rc": None, "results": {}, "stderr": ""}
    check("REQ-533b(final #6): duplicate (class, method, line) agent sites → JVM startup fails + BBTG_AGENT error= duplicate site",
          (_dup["rc"] not in (0, None, "timeout"),
           any(l.startswith("BBTG_AGENT error=") and "duplicate site AgentScenario#mainSites:40" in l for l in _dup["stderr"].splitlines()),
           "started" in _dup["results"]), (True, True, False))
    # STPE 는 premain 시점에 아직 로드되지 않는다 — 강제 로드·재변환 경로여야 변환 실패가 JVM 기동 실패로 드러난다
    _inj = _run_scenario(_aout, [_q232, _slf17], _jac, scenario="bad-config",
                         jvm_args=["-Dbbtg.agent.test.fail-transform=java.util.concurrent.ScheduledThreadPoolExecutor"]) \
        if (_ok_build and _q232 and _slf17 and _jac) else {"rc": None, "results": {}, "stderr": ""}
    check("REQ-533b: STPE transform failure fails JVM startup + BBTG_AGENT error= (STPE retransformed at premain)",
          (_inj["rc"] not in (0, None, "timeout"),
           any(l.startswith("BBTG_AGENT error=") and "ScheduledThreadPoolExecutor" in l for l in _inj["stderr"].splitlines()),
           "started" in _inj["results"]), (True, True, False))
    # Quartz 2.5.x — ~/.m2 에 있을 때만 같은 시나리오를 한 번 더 (없으면 검사 자체를 만들지 않는다)
    _q25 = sorted((Path.home() / ".m2/repository/org/quartz-scheduler/quartz").glob("2.5.*/quartz-2.5.*.jar"))
    _slf2 = sorted((Path.home() / ".m2/repository/org/slf4j/slf4j-api").glob("2.0.*/slf4j-api-2.0.*.jar"))
    if _q25 and _ok_build and _jac:
        _s25 = _run_scenario(_aout, [_q25[-1], (_slf2[-1] if _slf2 else _slf17)], _jac)
        _r25 = _s25["results"]
        check("REQ-531d: quartz 2.5.x scenario (%s)" % _q25[-1].name,
              (_s25["rc"], _r25.get("qa.fireMe"), _r25.get("qa.fireEarly"), _r25.get("qa.fireMe.trigger"), _r25.get("qa.fireEarly.trigger"),
               _r25.get("qb.fireMe"), _r25.get("qa.pauseMe"), _r25.get("r4"), _r25.get("helper")), (0, 1, 1, "PAUSED", "PAUSED", 0, 0, 0, 16))
    # 소스가 바뀌면 비어 있지 않은 출력 디렉터리 안 파일을 교체한다
    if agent_build is not None:
        _orig_src = agent_build.AGENT_SRC
        _src2 = _atmp("rsj-agent-src-") / "src"
        shutil.copytree(_orig_src, _src2)
        _hook = next(_src2.rglob("Hook.java"))
        _hook.write_text(_hook.read_text(encoding="utf-8") + "\n// selftest digest change\n", encoding="utf-8")
        (_aout / "stray.txt").write_text("keep", encoding="utf-8")
        _old_ino = (_aout / "bbtg-agent-boot.jar").stat().st_ino if (_aout / "bbtg-agent-boot.jar").is_file() else None   # 주석만 바뀌면 class 바이트는 같다 → inode 로 교체 확인
        agent_build.AGENT_SRC = _src2
        try:
            _b3 = _build(_aout)
            _new_digest = agent_build.source_digest() if "built" in _b3 else None
        finally:
            agent_build.AGENT_SRC = _orig_src
        _bj = json.loads((_aout / "build.json").read_text(encoding="utf-8")) if (_aout / "build.json").is_file() else {}
        check("REQ-533b: rebuild replaces non-empty output dir (changed digest)",
              (_b3.get("built"), _b3.get("digest") != _b1.get("digest"), _bj.get("digest") == _new_digest, _bj.get("byte_buddy"),
               (_aout / "stray.txt").is_file(), _agent_files(_aout), (_aout / "bbtg-agent-boot.jar").stat().st_ino != _old_ino if _old_ino else False),
              (True, True, True, "1.14.19", True, sorted(_AGENT_FILES), True))
        check("REQ-533b: check_built — stale digest → message, missing build.json → message",
              (agent_build.check_built(_aout) is not None, agent_build.check_built(_atmp("rsj-empty-")) is not None), (True, True))
        _cdir = _atmp("rsj-agent-cc-") / "bbtg-agent"
        _code = ("import sys, json; sys.path.insert(0, %r); import agent_build; from pathlib import Path; "
                 "print(json.dumps(agent_build.build_agent(Path(%r), %r)))" % (str(_SKILL), str(_cdir), JAVAC))
        _procs = [subprocess.Popen([sys.executable, "-c", _code], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for _ in range(2)]
        _outs = [p.communicate(timeout=180) for p in _procs]
        try:
            _cres = [json.loads(o[0].strip().splitlines()[-1]) for o in _outs]
        except (ValueError, IndexError):
            _cres = [{"stderr": o[1][-500:]} for o in _outs]
        _cbj = json.loads((_cdir / "build.json").read_text(encoding="utf-8")) if (_cdir / "build.json").is_file() else {}
        _jars_ok = all(zipfile.is_zipfile(_cdir / f) for f in _AGENT_FILES if f.endswith(".jar") and (_cdir / f).is_file())
        check("REQ-533b: two concurrent build_agent calls → one consistent output",
              ([p.returncode for p in _procs], sorted(bool(r.get("built")) for r in _cres), len({r.get("digest") for r in _cres}),
               _cbj.get("digest") == _cres[0].get("digest"), agent_build.check_built(_cdir), _agent_files(_cdir), _jars_ok),
              ([0, 0], [False, True], 1, True, None, sorted(_AGENT_FILES), True))
    # CLI: --build-agent → <compose dir>/bbtg-agent/ (exit 0), javac 17 미만 → exit 3
    _p = _proj()
    _r = _cli(_p, ["--build-agent", "--javac", JAVAC], timeout=300)
    _r11 = _cli(_proj(), ["--build-agent", "--javac", str(_fakejavac)])
    check("REQ-533b: --build-agent → <compose dir>/bbtg-agent/ exit 0; javac<17 → exit 3",
          (_r.returncode, (_p / "docker" / "bbtg-agent" / "build.json").is_file(), _r11.returncode), (0, True, 3))
    shutil.rmtree(_p, ignore_errors=True)
# ─── 4c Task 9: cron 액션 4종·동시성·설정 v2 파싱·ready 줄 (REQ-534b·542a·552b·516f, spec §5.1·§5.3·§5.5) ───
import ast as _ast  # noqa: E402
import re as _re  # noqa: E402
from common_lib import agent_plan as _ap  # noqa: E402

_CRON_SRC = SUPPORT / "CronScenario.java"
_CRON_TOKEN = _re.compile(r"\.(schedule|timeToNextExecution|nextExecution)\(")
_CRON_METHODS = {"c4j": "c4jRegister", "cu": "cuWait", "culog": "cuLogNext", "cunext": "cuNext"}
_DAY_MS = 86_400_000
_SUPPRESS_MS = 36500 * _DAY_MS


def _cron_sites():
    """CronScenario.java 의 `// SITE:<x>` 표식 줄 → {x: line} (표식 줄에 라이브러리 호출 토큰이 있어야 한다)."""
    sites = {}
    for no, text in enumerate(_CRON_SRC.read_text(encoding="utf-8").splitlines(), 1):
        if "// SITE:" in text and _CRON_TOKEN.search(text.split("//", 1)[0]):
            sites[text.rsplit("// SITE:", 1)[1].strip()] = no
    return sites


def _st_literals(names):
    """common_lib/selftest.py 의 모듈 수준 문자열 리터럴(Task 5 v2 골든·4b v1 골든)을 실행하지 않고 원문 그대로 읽는다."""
    tree = _ast.parse((_REPO / "skills/common_lib/selftest.py").read_text(encoding="utf-8"))
    out = {}
    for node in tree.body:
        if isinstance(node, _ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], _ast.Name) and node.targets[0].id in names:
            out[node.targets[0].id] = _ast.literal_eval(node.value)
    return out


_CSITES = _cron_sites()


def _csite(key, action, expr):
    site = {"class": "CronScenario", "method": _CRON_METHODS[key], "line": _CSITES.get(key, 0)}
    sid = _ap.cronutils_site_id(site, expr) if action.startswith("cronutils_") else _ap.site_id("cron4j", site)
    return dict(site, id=sid, action=action, role="target", expr=expr)


def _ccfg(sites, period_ms=None):
    """Task 5 serialize 로 만든 v2 설정 텍스트."""
    return _ap.serialize({"sites": sites, "quartz": [], "clock": None}, period_ms=period_ms)


def _compile_cron(cp_jars):
    classes = _atmp("rsj-cron-classes-")
    c = subprocess.run([JAVAC, "-encoding", "UTF-8", "-g", "-cp", os.pathsep.join(str(j) for j in cp_jars), "-d", str(classes), str(_CRON_SRC)],
                       capture_output=True, text=True)
    return classes, (c.stderr if c.returncode else "")


def _run_cron(classes, cp_jars, scenario, cfg_text, jvm_args=()):
    """CronScenario 를 bbtg agent 와 함께 실행(직렬). 반환 {rc, elapsed, results, stderr}."""
    work = _atmp("rsj-cron-run-")
    cfg = work / "agent.properties"
    cfg.write_text(cfg_text, encoding="utf-8")
    cp = os.pathsep.join([str(classes)] + [str(j) for j in cp_jars])
    out = {"rc": None, "elapsed": None, "results": {}, "stderr": ""}
    env = {k: v for k, v in os.environ.items() if k != "JAVA_TOOL_OPTIONS"}
    t0 = time.time()
    try:
        p = subprocess.run([JAVA] + list(jvm_args) + ["-javaagent:%s=%s" % (_aout / "bbtg-agent.jar", cfg), "-cp", cp, "CronScenario", scenario],
                           capture_output=True, text=True, env=env, timeout=30)
        out["rc"], out["stderr"] = p.returncode, p.stderr
        for ln in p.stdout.splitlines():
            if ln.startswith("RESULT ") and "=" in ln:
                k, v = ln[len("RESULT "):].split("=", 1)
                out["results"][k] = int(v) if v.lstrip("-").isdigit() else v
    except subprocess.TimeoutExpired as exc:
        out["rc"], out["stderr"] = "timeout", (exc.stderr or b"").decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    out["elapsed"] = time.time() - t0
    if out["rc"] != 0 and not str(scenario).startswith("noop"):
        print("  (CronScenario %s rc=%s stderr tail)\n%s" % (scenario, out["rc"], "\n".join(out["stderr"].splitlines()[-15:])))
    return out


def _applied(run, sid=None):
    return [l for l in run["stderr"].splitlines() if l.startswith("BBTG_AGENT applied site=") and (sid is None or l.startswith("BBTG_AGENT applied site=%s " % sid))]


def _java_patterns(rel):
    src = (_SKILL / rel).read_text(encoding="utf-8")
    return {m.group(1): m.group(2).replace("\\\\", "\\") for m in _re.finditer(r'Pattern (\w+) = Pattern\.compile\("((?:[^"\\]|\\.)*)"\)', src)}


def _java_string_list(rel, name):
    # 4d Task 11: agent 소스는 Java 8 — `Collections.unmodifiableList(Arrays.asList(...))` (옛 `List.of(...)` 도 읽는다)
    m = _re.search(r"List<String> %s = (?:List\.of|Collections\.unmodifiableList\(Arrays\.asList)\(([^)]*)\)" % name,
                   (_SKILL / rel).read_text(encoding="utf-8"))
    return tuple(_re.findall(r'"([^"]*)"', m.group(1))) if m else None


_AC = "agent/src/io/bbtg/agent/impl/AgentConfig.java"
_CC = "agent/src/io/bbtg/agent/impl/CronControl.java"
_jpat = _java_patterns(_AC)
check("REQ-552b: Java KEY/VALUE/EXPR/clock regexes equal Python agent_plan constants",
      ({n: _jpat.get(n) for n in ("KEY", "VALUE", "ID", "EXPR", "CLOCK_TARGET", "CLOCK_ZONE", "SITE_KEY", "QUARTZ_KEY", "CLOCK_KEY")},
       _java_string_list(_AC, "ACTIONS"), _java_string_list(_AC, "CRON_ACTIONS"), _java_string_list(_AC, "SCOPE_FORBIDDEN")),
      ({"KEY": _ap.KEY_RE.pattern, "VALUE": _ap.VALUE_RE.pattern, "ID": _ap.ID_RE.pattern, "EXPR": _ap.EXPR_RE.pattern,
        "CLOCK_TARGET": _ap.CLOCK_TARGET_RE.pattern, "CLOCK_ZONE": _ap.CLOCK_ZONE_RE.pattern, "SITE_KEY": _ap.SITE_KEY_RE.pattern,
        "QUARTZ_KEY": _ap.QUARTZ_KEY_RE.pattern, "CLOCK_KEY": _ap.CLOCK_KEY_RE.pattern},
       _ap.ACTIONS, _ap.CRON_ACTIONS, _ap.SCOPE_FORBIDDEN))
_lead_m = _re.search(r"static final long CRONUTILS_FIRE_LEAD_MS = (\d+)L;", (_SKILL / _CC).read_text(encoding="utf-8")) if (_SKILL / _CC).is_file() else None
check("REQ-534b: CRONUTILS_FIRE_LEAD_MS Java == Python", (int(_lead_m.group(1)) if _lead_m else None, _ap.CRONUTILS_FIRE_LEAD_MS), (2000, 2000))
check("REQ-534b: CronScenario static site lines computed (c4j, cu, culog, cunext)", sorted(_CSITES), ["c4j", "cu", "culog", "cunext"])

if _JDK17:
    _c4j_jars = {v: _m2_jar("it.sauronsoftware.cron4j", "cron4j", v) for v in _ap.CRON_LIB_VERSIONS["cron4j"]}
    _cu_jars = {v: _m2_jar("com.cronutils", "cron-utils", v) for v in _ap.CRON_LIB_VERSIONS["cron-utils"]}
    _c4j_main, _cu_main = _ap.CRON_LIB_VERSIONS["cron4j"][-1], "9.2.1"
    check("REQ-516f: cron4j %s + cron-utils %s + slf4j-api 1.7.36 jars available (~/.m2 or mvn) — required, no SKIP"
          % ("/".join(_c4j_jars), "/".join(_cu_jars)),
          (sorted(v for v, j in _c4j_jars.items() if j), sorted(v for v, j in _cu_jars.items() if j), bool(_slf17)),
          (sorted(_c4j_jars), sorted(_cu_jars), True))
    _cron_ready = _ok_build and _slf17 and _c4j_jars.get(_c4j_main) and _cu_jars.get(_cu_main)
    _NORUN = {"rc": None, "results": {}, "stderr": "", "elapsed": None}
    _cjars = [_c4j_jars.get(_c4j_main), _cu_jars.get(_cu_main), _slf17]
    _ccls, _cerr = _compile_cron(_cjars) if _cron_ready else (None, "not compiled (jars/agent missing)")
    check("REQ-534b: CronScenario compiles against cron4j %s + cron-utils %s" % (_c4j_main, _cu_main), _cerr, "")
    _cok = _cron_ready and not _cerr

    def _cr(scenario, cfg_text, classes=None, jars=None, jvm_args=()):
        return _run_cron(classes or _ccls, jars or _cjars, scenario, cfg_text, jvm_args) if _cok else dict(_NORUN)

    # cron4j
    _c4j_fire = _csite("c4j", "cron4j_fire", "0 0 1 1 *")
    _r = _cr("c4j-fire-after-start", _ccfg([_c4j_fire]))
    _r2 = _cr("c4j-fire-before-start", _ccfg([_c4j_fire]))
    check("REQ-534b: cron4j_fire launches task once after start (and when registered after start)",
          (_r["rc"], _r["results"].get("fired"), _r["results"].get("other"), _r["results"].get("pattern"), _applied(_r),
           _r2["rc"], _r2["results"].get("before_start"), _r2["results"].get("fired"), _r2["results"].get("pattern"), len(_applied(_r2))),
          (0, 1, 0, "0 0 1 1 *", ["BBTG_AGENT applied site=%s action=cron4j_fire" % _c4j_fire["id"]], 0, 0, 1, "0 0 1 1 *", 1))
    check("REQ-534b: ready line 'BBTG_AGENT ready version=2 sites=<n> clock=no'",
          [l for l in _r["stderr"].splitlines() if l.startswith("BBTG_AGENT ready ")], ["BBTG_AGENT ready version=2 sites=1 clock=no"])
    _c4j_sup = _csite("c4j", "cron4j_suppress", "* * * * *")
    _r = _cr("c4j-suppress", _ccfg([_c4j_sup]))
    check("REQ-542a: cron4j_suppress replaces task with no-op, pattern/id kept, deschedule not called",
          (_r["rc"], _r["results"].get("id"), _r["results"].get("pattern"), _r["results"].get("original"), _r["results"].get("task_replaced"),
           _r["results"].get("deschedule"), _applied(_r)),
          (0, "true", "* * * * *", 0, "true", 0, ["BBTG_AGENT applied site=%s action=cron4j_suppress" % _c4j_sup["id"]]))
    _r = _cr("c4j-period", _ccfg([_c4j_fire], period_ms=500))
    check("REQ-534b: cron4j period_ms repeats", (_r["rc"], _r["results"].get("fired", 0) >= 3, "site.1.period_ms=500" in _ccfg([_c4j_fire], period_ms=500)),
          (0, True, True))
    _r = _cr("c4j-period-stop", _ccfg([_c4j_fire], period_ms=300))
    check("REQ-534b: cron4j period relaunch after app stop() ends silently (no BBTG_AGENT error=)",
          (_r["rc"], _r["results"].get("fired", 0) >= 2, _r["results"].get("after_stop") == _r["results"].get("fired"),
           [l for l in _r["stderr"].splitlines() if l.startswith("BBTG_AGENT error=")]), (0, True, True, []))
    # 결정적 교차(fix #1): agent 없이 CronControl 에 이벤트를 순서대로 주입 — start 의 drain 직후 끼어든 schedule 도 정확히 1회
    _probe_src = SUPPORT / "cronprobe"
    _probe_line = next((no for no, t in enumerate((_probe_src / "bbtgprobe/ProbeSite.java").read_text(encoding="utf-8").splitlines(), 1)
                        if "// SITE:probe" in t), 0)
    _probe_cp = [_aout / "bbtg-agent-impl.jar", _aout / "bbtg-agent-boot.jar", _c4j_jars.get(_c4j_main)]
    _probe = {}
    if _cok:
        _pcls = _atmp("rsj-cronprobe-")
        _pc = subprocess.run([JAVAC, "-encoding", "UTF-8", "-cp", os.pathsep.join(map(str, _probe_cp)), "-d", str(_pcls)]
                             + [str(f) for f in sorted(_probe_src.rglob("*.java"))], capture_output=True, text=True)
        if _pc.returncode:
            _probe = {"compile": _pc.stderr[-500:]}
        else:
            _pr = subprocess.run([JAVA, "-cp", os.pathsep.join([str(_pcls)] + [str(j) for j in _probe_cp]), "io.bbtg.agent.impl.CronControlProbe",
                                  str(_probe_line)], capture_output=True, text=True, timeout=60)
            _probe = {ln[7:].split("=", 1)[0]: ln.split("=", 1)[1] for ln in _pr.stdout.splitlines() if ln.startswith("RESULT ")}
            _probe["rc"] = _pr.returncode
    check("REQ-534b: cron4j schedule/start deterministic interleavings (schedule→start, start→schedule, schedule after start's empty drain) — exactly once",
          _probe, {"schedule_then_start": "1", "start_then_schedule": "1", "schedule_inside_start": "1", "rc": 0})
    # 보조: 실제 두 스레드 무작위 경합 100회
    _r = _cr("c4j-race", _ccfg([_c4j_fire]))
    _race_applied = _applied(_r, _c4j_fire["id"])
    check("REQ-534b: cron4j schedule/start race 100x — lost 0, duplicate 0",
          (_r["rc"], _r["results"].get("lost"), _r["results"].get("duplicate"), len(_race_applied),
           _race_applied[-1].endswith(" count=100") if _race_applied else False),
          (0, 0, 0, 100, True))
    # cron-utils
    _cu_fire = _csite("cu", "cronutils_fire", "0 0 1 1 *")
    _cun_fire = _csite("cunext", "cronutils_fire", "0 0 1 1 *")
    _r = _cr("cu-fire", _ccfg([_cu_fire, _cun_fire]))
    _rs = _r["results"]
    check("REQ-534b: cronutils_fire first ttn = 2000ms then original",
          (_r["rc"], _rs.get("first"), _rs.get("second", 0) > _DAY_MS, _rs.get("third", 0) > _DAY_MS, _rs.get("next_first"),
           _rs.get("next_second", 0) > _DAY_MS, sorted(_applied(_r))),
          (0, 2000, True, True, 2000, True,
           sorted("BBTG_AGENT applied site=%s action=cronutils_fire" % s["id"] for s in (_cu_fire, _cun_fire))))
    _r = _cr("cu-period", _ccfg([_cu_fire], period_ms=500))
    check("REQ-534b: cronutils period_ms each call", (_r["rc"], _r["results"].get("first"), _r["results"].get("second"), _r["results"].get("third")),
          (0, 2000, 500, 500))
    _r = _cr("cu-suppress", _ccfg([_csite("cu", "cronutils_suppress", "*/5 * * * *"), _csite("cunext", "cronutils_suppress", "*/5 * * * *")]))
    check("REQ-542a: cronutils_suppress 36500 days",
          (_r["rc"], _r["results"].get("first"), _r["results"].get("second"), _r["results"].get("next"), len(_applied(_r))),
          (0, _SUPPRESS_MS, _SUPPRESS_MS, _SUPPRESS_MS, 2))
    _r = _cr("cu-ttn-8threads", _ccfg([_cu_fire]))
    check("REQ-534b: cronutils 8-thread first call — exactly one lead",
          (_r["rc"], _r["results"].get("calls"), _r["results"].get("lead"), _r["results"].get("original"), len(_applied(_r))), (0, 8, 1, 7, 1))
    _r = _cr("cu-asstring-differs", _ccfg([_csite("cu", "cronutils_fire", e) for e in ("*/5 * * * *", "0 0 2 ? * *", "0 0 2 * * MON-FRI")]))
    _rs = _r["results"]
    check("REQ-534b: cronutils site matched by parse-equivalence when asString differs (unix */5, quartz ?, spring ranges)",
          (_r["rc"], _rs.get("unix.first"), _rs.get("quartz.first"), _rs.get("spring.first"), _rs.get("spring.asString"), len(_applied(_r))),
          (0, 2000, 2000, 2000, "0_0_2_*_*_1-5", 3))
    _h_fire, _h_sup = _csite("cu", "cronutils_fire", "0 0 1 1 *"), _csite("cu", "cronutils_suppress", "0 0 2 1 *")
    _r = _cr("cu-helper-two-exprs", _ccfg([_h_fire, _h_sup]))
    _rs = _r["results"]
    check("REQ-516f: helper with two exprs on one line → each matched",
          (_r["rc"], _rs.get("fire_first"), _rs.get("suppress_first"), _rs.get("fire_second", 0) > _DAY_MS, _rs.get("suppress_second")),
          (0, 2000, _SUPPRESS_MS, True, _SUPPRESS_MS))
    check("REQ-516f: two exprs on one helper line → Java parse keeps both ids, distinct 'applied site=…@<hex>' lines",
          (sorted(_applied(_r)), _h_fire["id"] != _h_sup["id"], [l for l in _r["stderr"].splitlines() if l.startswith("BBTG_AGENT ready ")]),
          (sorted(["BBTG_AGENT applied site=%s action=cronutils_fire" % _h_fire["id"], "BBTG_AGENT applied site=%s action=cronutils_suppress" % _h_sup["id"]]),
           True, ["BBTG_AGENT ready version=2 sites=2 clock=no"]))
    _r = _cr("cu-logging-call-first", _ccfg([_cu_fire]))
    check("REQ-534b: earlier logging ttn call not overridden", (_r["rc"], _r["results"].get("log", 0) > _DAY_MS, _r["results"].get("wait")), (0, True, 2000))
    # 계약 시험 — CRON_LIB_VERSIONS 의 각 버전으로 c4j-fire-after-start·cu-fire 재실행 (spec §5.4)
    _contract = {}
    for _lib, _jars in (("cron4j", _c4j_jars), ("cron-utils", _cu_jars)):
        for _v, _jar in _jars.items():
            _vj = [_jar, _cu_jars.get(_cu_main), _slf17] if _lib == "cron4j" else [_c4j_jars.get(_c4j_main), _jar, _slf17]
            _vcls, _verr = _compile_cron(_vj) if (_cok and _jar) else (None, "no jar")
            if _verr:
                _contract["%s %s" % (_lib, _v)] = "compile: " + _verr[-300:]
                continue
            if _lib == "cron4j":
                _vr = _run_cron(_vcls, _vj, "c4j-fire-after-start", _ccfg([_c4j_fire]))
                _contract["%s %s" % (_lib, _v)] = (_vr["rc"], _vr["results"].get("fired"), _vr["results"].get("other"))
            else:
                _vr = _run_cron(_vcls, _vj, "cu-fire", _ccfg([_cu_fire, _cun_fire]))
                _contract["%s %s" % (_lib, _v)] = (_vr["rc"], _vr["results"].get("first"), _vr["results"].get("second", 0) > _DAY_MS)
    check("REQ-516f: contract test per CRON_LIB_VERSIONS entry (%s)" % ", ".join("%s %s" % (l, "/".join(v)) for l, v in _ap.CRON_LIB_VERSIONS.items()),
          _contract,
          dict([("cron4j %s" % v, (0, 1, 0)) for v in _c4j_jars] + [("cron-utils %s" % v, (0, 2000, True)) for v in _cu_jars]))
    # 설정 v2 파싱 — Task 5 Python 골든(①②③)·4b v1 골든을 원문 그대로 읽어 premain 이 받아들이는지
    _gold = _st_literals({"_T5_V2_GOLDEN_1", "_T5_V2_GOLDEN_2", "_T5_V2_GOLDEN_3", "_T7_GOLDEN_1", "_T7_GOLDEN_2"})
    _gold_ready = {}
    for _gn in sorted(_gold):
        _gr = _cr("noop", _gold[_gn])
        _gold_ready[_gn] = (_gr["rc"], [l for l in _gr["stderr"].splitlines() if l.startswith("BBTG_AGENT ready ") or l.startswith("BBTG_AGENT error=")])
    check("REQ-552b: AgentConfig parses Python v2 goldens (Task 5 literals) and v1 4b goldens",
          _gold_ready,
          {"_T5_V2_GOLDEN_1": (0, ["BBTG_AGENT ready version=2 sites=3 clock=no"]), "_T5_V2_GOLDEN_2": (0, ["BBTG_AGENT ready version=2 sites=0 clock=yes"]),
           "_T5_V2_GOLDEN_3": (0, ["BBTG_AGENT ready version=2 sites=2 clock=no"]), "_T7_GOLDEN_1": (0, ["BBTG_AGENT ready version=1 sites=1 clock=no"]),
           "_T7_GOLDEN_2": (0, ["BBTG_AGENT ready version=1 sites=3 clock=no"])})
    _base = "".join(l + "\n" for l in _ccfg([_cu_fire]).splitlines() if not l.startswith("site.1.expr="))
    _clock_ok = "clock.scope=com.example.hr\nclock.target=02:00\nclock.zone=UTC\nclock.lead_ms=30000\n"
    _bad_cfgs = [
        ("expr missing", _base, "site.1.expr is required"),
        ("partial clock.*", "version=2\nclock.scope=com.example.hr\nclock.target=02:00\n", "clock block needs all of"),
        ("scope java.time", "version=2\n" + _clock_ok.replace("com.example.hr", "java.time"), "forbidden prefix"),
        ("scope wide prefix com", "version=2\n" + _clock_ok.replace("com.example.hr", "com"), "forbidden prefix"),
        ("expr charset", _ccfg([_cu_fire]).replace("site.1.expr=0 0 1 1 *", "site.1.expr=0 0 1 1 * $x"), "site.1.expr"),
        ("expr trailing whitespace", _ccfg([_cu_fire]).replace("site.1.expr=0 0 1 1 *", "site.1.expr=0 0 1 1 * "), "site.1.expr"),
        ("cronutils duplicate expr", _ccfg([_cu_fire, dict(_cu_fire, id=_cu_fire["id"] + "x", expr="0  0 1 1 *")]), "cron-utils site ambiguous"),
        ("duplicate site id", _ccfg([_cu_fire, dict(_cun_fire, id=_cu_fire["id"])]), "duplicate site id"),
        ("v2 key in version=1", _ccfg([_c4j_fire]).replace("version=2", "version=1"), "version=1"),
        ("unknown action", _ccfg([_c4j_fire]).replace("site.1.action=cron4j_fire", "site.1.action=cron4j_bogus"), "action must be"),
        ("clock.zone Not/AZone", "version=2\n" + _clock_ok.replace("clock.zone=UTC", "clock.zone=Not/AZone"), "clock.zone not a valid ZoneId"),
        ("clock.lead_ms 0", "version=2\n" + _clock_ok.replace("clock.lead_ms=30000", "clock.lead_ms=0"), "clock.lead_ms must be a positive integer"),
    ]
    _bad_res = {}
    for _bl, _bt, _bneedle in _bad_cfgs:
        _br = _cr("noop", _bt)
        _bad_res[_bl] = (_br["rc"] not in (0, None, "timeout"),
                         any(l.startswith("BBTG_AGENT error=") and _bneedle in l for l in _br["stderr"].splitlines()), "started" in _br["results"])
    check("REQ-552b: v2 parse failures → JVM start fails with BBTG_AGENT error= (expr missing, partial clock.*, scope java.time, expr charset, cronutils duplicate expr)",
          _bad_res, {_bl: (True, True, False) for _bl, _bt, _bn in _bad_cfgs})
    check("REQ-552b: AgentConfig rejects duplicate site ids", _bad_res.get("duplicate site id"), (True, True, False))
    # 실패 주입(fix #3): advice 처리 중 예외 → BBTG_AGENT error=cron …(launcher fail-closed 근거), 로드 시 변환 실패 → error=transform
    _inj_sup = _cr("c4j-suppress", _ccfg([_c4j_sup]), jvm_args=["-Dbbtg.agent.test.fail-cron=c4j-pre"])
    _inj_cu = _cr("cu-fire", _ccfg([_cu_fire, _cun_fire]), jvm_args=["-Dbbtg.agent.test.fail-cron=cu-timeToNextExecution"])
    _inj_tf = _cr("c4j-fire-after-start", _ccfg([_c4j_fire]), jvm_args=["-Dbbtg.agent.test.fail-transform=it.sauronsoftware.cron4j.Scheduler"])
    check("REQ-534b: exception inside cron advice → 'BBTG_AGENT error=cron …' (suppress not applied / ttn not overridden); cron transform failure → 'BBTG_AGENT error=transform'",
          ([l.startswith("BBTG_AGENT error=cron lib c4j-pre IllegalStateException") for l in _inj_sup["stderr"].splitlines() if l.startswith("BBTG_AGENT error=")],
           _inj_sup["results"].get("task_replaced"),
           [l.startswith("BBTG_AGENT error=cron lib cu-timeToNextExecution IllegalStateException") for l in _inj_cu["stderr"].splitlines() if l.startswith("BBTG_AGENT error=")],
           _inj_cu["results"].get("first") != 2000,
           any(l.startswith("BBTG_AGENT error=transform it.sauronsoftware.cron4j.Scheduler") for l in _inj_tf["stderr"].splitlines()),
           _inj_tf["results"].get("fired")),
          ([True], "false", [True], True, True, 0))

    # ─── 4c Task 10: 시계 이동 — MemberSubstitution + ASM·사전 필터·OFFSET·신호 (REQ-537a·537b·537c·552b, spec §5.5·§7.1·§7.3) ───
    import datetime as _dt  # noqa: E402
    from concurrent.futures import ThreadPoolExecutor as _TPE  # noqa: E402

    _CLOCK_SRC = SUPPORT / "ClockScenario.java"
    _CLOCK_IN = ("lt", "ltz", "ldt", "instant", "zdt", "millis", "calendar", "date", "clock-stored", "methodref", "dateref", "inner", "nested")
    _CLOCK_LEAD = 2000
    _CLOCK_PAR = 4                                   # F-I2: 변형 병렬 최대 4 고정 (스위트 시한 SUITE_TIMEOUTS 안)
    _SHIFT_RE = _re.compile(r"BBTG_AGENT clock action=shift offset_ms=(-?\d+) target=(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ) fire_real_ms=(\d+)")
    _CTRACE = "-Dbbtg.agent.test.clock-trace=true"

    def _clock_target():
        """실제 시각 + 2분(UTC, HH:mm:ss) — 발화는 shift 이후에만 가능하다."""
        return (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(minutes=2)).strftime("%H:%M:%S")

    def _clock_cfg(target, scope="ClockScenario", sites=()):
        return _ap.serialize({"sites": list(sites), "quartz": [],
                              "clock": {"scope": [scope], "target": target, "zone": "UTC", "lead_ms": _CLOCK_LEAD}})

    def _run_clock(classes, main, args, cfg_text=None, cp_jars=(), jvm_args=()):
        """main 을 (cfg_text 가 있으면) bbtg agent 와 함께 실행. 반환 {rc, results, stderr, t_before_ms, cfg}."""
        cmd = [JAVA, "-Duser.timezone=UTC"] + list(jvm_args)
        cfg_path = None
        if cfg_text is not None:
            cfg_path = _atmp("rsj-clock-run-") / "agent.properties"
            cfg_path.write_text(cfg_text, encoding="utf-8")
            cmd.append("-javaagent:%s=%s" % (_aout / "bbtg-agent.jar", cfg_path))
        cmd += ["-cp", os.pathsep.join([str(classes)] + [str(j) for j in cp_jars]), main] + list(args)
        env = {k: v for k, v in os.environ.items() if k != "JAVA_TOOL_OPTIONS"}
        out = {"rc": None, "results": {}, "stderr": "", "t_before_ms": int(time.time() * 1000), "cfg": cfg_text}
        try:
            p = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=25)
            out["rc"], out["stderr"] = p.returncode, p.stderr
            for ln in p.stdout.splitlines():
                if ln.startswith("RESULT ") and "=" in ln:
                    k, v = ln[len("RESULT "):].split("=", 1)
                    out["results"][k] = int(v) if v.lstrip("-").isdigit() else v
        except subprocess.TimeoutExpired:
            out["rc"] = "timeout"
        if out["rc"] != 0:
            print("  (ClockScenario %s %s rc=%s stderr tail)\n%s" % (main, " ".join(args), out["rc"], "\n".join(out["stderr"].splitlines()[-15:])))
        return out

    def _lines(run, prefix):
        return [l for l in run["stderr"].splitlines() if l.startswith(prefix)]

    def _shift(run):
        """(offset_ms, target_iso, fire_real_ms) — shift 줄이 정확히 하나일 때만."""
        found = [_SHIFT_RE.fullmatch(l) for l in _lines(run, "BBTG_AGENT clock action=")]
        return (int(found[0].group(1)), found[0].group(2), int(found[0].group(3))) if len(found) == 1 and found[0] else None

    def _near(value, want, tol=1000):
        return isinstance(value, int) and want is not None and abs(value - want) <= tol

    _clk_cls = _atmp("rsj-clock-classes-")
    _clk_c = subprocess.run([JAVAC, "-encoding", "UTF-8", "-g", "-d", str(_clk_cls), str(_CLOCK_SRC)], capture_output=True, text=True) \
        if _ok_build else None
    _clk_ok = bool(_clk_c) and _clk_c.returncode == 0
    check("REQ-537a: ClockScenario compiles", (_clk_c.stderr if _clk_c and _clk_c.returncode else "") if _ok_build else "agent not built", "")
    _NOCLK = {"rc": None, "results": {}, "stderr": "", "t_before_ms": 0, "cfg": None}

    def _clock_variant(v):
        if not _clk_ok:
            return v, dict(_NOCLK)
        target = _clock_target()
        return v, dict(_run_clock(_clk_cls, "ClockScenario", [v, target], _clock_cfg(target)), target=target)

    with _TPE(max_workers=_CLOCK_PAR) as _pool:
        _cv = dict(_pool.map(_clock_variant, _CLOCK_IN + ("realhelper",)))

    def _fire_row(run):
        rs = run["results"]
        return (run["rc"], rs.get("fired"), isinstance(rs.get("fire_after_ms"), int) and rs["fire_after_ms"] <= _CLOCK_LEAD + 2000)

    check("REQ-537a: 13 in-scope clock variants fire within lead+2s (%s)" % " ".join(_CLOCK_IN),
          {v: _fire_row(_cv[v]) for v in _CLOCK_IN}, {v: (0, 1, True) for v in _CLOCK_IN})
    _rh = _cv["realhelper"]
    check("REQ-537a: out-of-scope helper not shifted (realhelper TIMEOUT)",
          (_rh["rc"], _rh["results"].get("timeout"), _rh["results"].get("fired"), _shift(_rh) is not None), (0, 1, None, True))

    def _unchanged_row(run):
        rs, sh = run["results"], _shift(run)
        nano, real = rs.get("sleep_nano_ms"), rs.get("sleep_real_ms")
        sleep_ok = isinstance(nano, int) and isinstance(real, int) and 290 <= nano <= 1500 and abs(nano - real) <= 50
        nano_ok = isinstance(rs.get("nano_skew_ms"), int) and rs["nano_skew_ms"] <= 50      # 범위 안 nanoTime == 범위 밖 nanoTime(절대값)
        shifted = "fired" not in rs or (sh is not None and _near(rs.get("app_ms", 0) - rs.get("real_ms", 0), sh[0]))
        return (sleep_ok and nano_ok, sh is not None and sh[0] > 60_000, shifted)

    check("REQ-537a: nanoTime/sleep unchanged under shift (sleep 300ms by nanoTime == real millis; in-scope nanoTime == out-of-scope nanoTime; app millis − real == offset)",
          {v: _unchanged_row(_cv[v]) for v in _CLOCK_IN + ("realhelper",)}, {v: (True, True, True) for v in _CLOCK_IN + ("realhelper",)})

    # now(ZoneId)·Clock.system(zone) — 인자 존 유지 + 같은 OFFSET. target = 실제 시각 − 60s → T 는 다음 날(offset ≈ 24h − 62s)이라
    # 이동된 날짜가 실제 날짜와 달라 LocalDate.now() 치환이 관측된다(UTC 00:00~00:02 에는 같은 날이 되므로 그 구간을 지나 기다린다).
    while _dt.datetime.now(_dt.timezone.utc).time() < _dt.time(0, 2, 30):
        time.sleep(5)
    _nt = (_dt.datetime.now(_dt.timezone.utc) - _dt.timedelta(seconds=60)).strftime("%H:%M:%S")
    _now = _run_clock(_clk_cls, "ClockScenario", ["now"], _clock_cfg(_nt)) if _clk_ok else dict(_NOCLK)
    _nsh = _shift(_now)
    _nrs = _now["results"]
    _noff = _nsh[0] if _nsh else None
    check("REQ-537a: now(ZoneId) keeps zone, adds same offset (ZonedDateTime/OffsetDateTime/LocalDateTime.now(zone), Clock.system(zone), Clock.systemUTC)",
          (_now["rc"], _nrs.get("zdt_zone_zone"), _nrs.get("odt_zone_offset"), _nrs.get("clock_zone_zone"), _nrs.get("clock_utc_zone"),
           {k: _near(_nrs.get(k), _noff) for k in ("app_minus_real_ms", "zdt_minus_real_ms", "zdt_zone_minus_real_ms", "odt_zone_minus_real_ms",
                                                    "odt_minus_real_ms", "clock_zone_minus_real_ms", "clock_utc_minus_real_ms", "ldt_zone_minus_real_ms")}),
          (0, "Asia/Kolkata", "+05:30", "Asia/Kolkata", "Z",
           {k: True for k in ("app_minus_real_ms", "zdt_minus_real_ms", "zdt_zone_minus_real_ms", "odt_zone_minus_real_ms",
                              "odt_minus_real_ms", "clock_zone_minus_real_ms", "clock_utc_minus_real_ms", "ldt_zone_minus_real_ms")}))
    check("REQ-537a: Calendar.getInstance(TimeZone|Locale|TimeZone,Locale) keep zone/locale, add same offset",
          (_nrs.get("cal_tz_id"), _nrs.get("cal_locale_fdow"), _nrs.get("cal_both_id"), _nrs.get("cal_both_fdow"),
           {k: _near(_nrs.get(k), _noff) for k in ("cal_tz_minus_real_ms", "cal_locale_minus_real_ms", "cal_both_minus_real_ms")}),
          ("Asia/Kolkata", 2, "Asia/Kolkata", 2, {k: True for k in ("cal_tz_minus_real_ms", "cal_locale_minus_real_ms", "cal_both_minus_real_ms")}))

    def _shifted_local(real_ms, zone):
        if not isinstance(real_ms, int) or _noff is None:
            return None
        return _dt.datetime.fromtimestamp((real_ms + _noff) / 1000.0, tz=_dt.timezone.utc).astimezone(_ap.resolve_zone(zone))

    _ld_utc = _shifted_local(_nrs.get("ld_real_ms"), "UTC")
    _ld_kol = _shifted_local(_nrs.get("ld_real_ms"), "Asia/Kolkata")
    _lt_kol = _shifted_local(_nrs.get("lt_zone_real_ms"), "Asia/Kolkata")
    _lt_sod = (_lt_kol.hour * 3600 + _lt_kol.minute * 60 + _lt_kol.second) if _lt_kol else None
    _real_utc_day = _dt.datetime.fromtimestamp(_nrs["ld_real_ms"] / 1000.0, tz=_dt.timezone.utc).date().isoformat() \
        if isinstance(_nrs.get("ld_real_ms"), int) else None
    check("REQ-537a: LocalDate.now()/now(zone) and LocalTime.now(non-default zone) shifted (shifted UTC date ≠ real date)",
          (_nrs.get("ld_default"), _nrs.get("ld_zone"), _ld_utc is not None and _nrs.get("ld_default") != _real_utc_day,
           isinstance(_nrs.get("lt_zone_sod"), int) and _lt_sod is not None and min((_nrs["lt_zone_sod"] - _lt_sod) % 86400, (_lt_sod - _nrs["lt_zone_sod"]) % 86400) <= 2),
          (_ld_utc.date().isoformat() if _ld_utc else "?", _ld_kol.date().isoformat() if _ld_kol else "?", True, True))
    check("REQ-537a: ZoneId-overload method reference (Function<ZoneId,ZonedDateTime> ZonedDateTime::now) keeps zone, adds offset",
          (_nrs.get("zref_zone"), _near(_nrs.get("zref_minus_real_ms"), _noff)), ("Asia/Kolkata", True))
    # REQ-537b: 같은 프로그램을 agent 없이 두 번째 JVM 으로 — 실제 시각
    _real = _run_clock(_clk_cls, "ClockScenario", ["now"]) if _clk_ok else dict(_NOCLK)
    check("REQ-537b: shift lives only in the process — second JVM without agent sees real time",
          (_noff is not None and _noff > 60_000, _near(_nrs.get("app_minus_real_ms"), _noff), _real["rc"],
           _near(_real["results"].get("app_minus_real_ms"), 0), _near(_real["results"].get("zdt_zone_minus_real_ms"), 0),
           _lines(_real, "BBTG_AGENT")),
          (True, True, 0, True, True, []))

    # Java OFFSET parity — Task 5 표(common_lib/clock_parity_cases.txt)를 ClockInstaller.shift 로 계산
    _par_rows = [l.split("|") for l in (_REPO / "skills/common_lib/clock_parity_cases.txt").read_text(encoding="utf-8").splitlines()
                 if l.strip() and not l.startswith("#")]
    _par_src = SUPPORT / "clockprobe"
    _par_cp = [_aout / "bbtg-agent-impl.jar", _aout / "bbtg-agent-boot.jar", _aout / next(f for f in _AGENT_FILES if f.startswith("lib/"))]
    _par_out = {}
    if _ok_build:
        _pcls2 = _atmp("rsj-clockprobe-")
        _pc2 = subprocess.run([JAVAC, "-encoding", "UTF-8", "-cp", os.pathsep.join(map(str, _par_cp)), "-d", str(_pcls2)]
                              + [str(f) for f in sorted(_par_src.rglob("*.java"))], capture_output=True, text=True)
        if _pc2.returncode:
            _par_out = {"compile": _pc2.stderr[-500:]}
        else:
            _pr2 = subprocess.run([JAVA, "-cp", os.pathsep.join([str(_pcls2)] + [str(j) for j in _par_cp]), "io.bbtg.agent.impl.ClockParityProbe",
                                   str(_REPO / "skills/common_lib/clock_parity_cases.txt")], capture_output=True, text=True, timeout=60)
            _par_out = {int(ln.split()[1]): ln.split(" ", 2)[2] for ln in _pr2.stdout.splitlines() if ln.startswith("ROW ")}
            if _pr2.returncode:
                _par_out["rc"] = _pr2.returncode
    check("REQ-537a: OFFSET/fire_real_ms equal clock_parity_cases.txt rows (Java)",
          (len(_par_rows) >= 12, _par_out), (True, {i: "|".join(r[4:7]) for i, r in enumerate(_par_rows)}))

    # 신호 형식 + fire_real_ms = premain + lead (±200ms), 살아 있는 줄의 Python parity
    _lt = _cv["lt"]
    _lsh = _shift(_lt)
    _lstart = _lt["results"].get("main_start_real_ms")
    _premain = (_lsh[2] - _CLOCK_LEAD) if _lsh else None
    check("REQ-537a: clock shift signal line format + fire_real_ms = premain + lead_ms (±200ms)",
          (len(_lines(_lt, "BBTG_AGENT clock action=")), _lsh is not None,
           _premain is not None and isinstance(_lstart, int) and _lt["t_before_ms"] - 200 <= _premain <= _lstart + 200,
           (_lsh[0], _lsh[2], _lsh[1]) == _ap.clock_offset_ms(_lt.get("target", "00:00"), "UTC", _CLOCK_LEAD, _premain) if _lsh else None,
           _lines(_lt, "BBTG_AGENT ready ")),
          (1, True, True, True, ["BBTG_AGENT ready version=2 sites=0 clock=yes"]))
    check("REQ-537c: first_read line once with caller class (lt → ClockScenario, nested → ClockScenario$Nested, inner → ClockScenario$1)",
          {v: _lines(_cv[v], "BBTG_AGENT clock first_read") for v in ("lt", "nested", "inner")},
          {"lt": ["BBTG_AGENT clock first_read class=ClockScenario"], "nested": ["BBTG_AGENT clock first_read class=ClockScenario$Nested"],
           "inner": ["BBTG_AGENT clock first_read class=ClockScenario$1"]})

    # 범위 안 시각 읽기 없음 + 사전 필터(시험 전용 추적 -D)
    _qt = _clock_target()
    _quiet = _run_clock(_clk_cls, "ClockScenario", ["quiet"], _clock_cfg(_qt), jvm_args=[_CTRACE]) if _clk_ok else dict(_NOCLK)
    check("REQ-537c: no in-scope time read → no first_read line",
          (_quiet["rc"], _quiet["results"].get("notime"), _shift(_quiet) is not None, _lines(_quiet, "BBTG_AGENT clock first_read")),
          (0, 42, True, []))
    _tr = {l.rsplit("class=", 1)[1] for l in _lines(_quiet, "BBTG_AGENT clock test transformed class=")}
    _pf = {l.rsplit("class=", 1)[1] for l in _lines(_quiet, "BBTG_AGENT clock test prefiltered class=")}
    check("REQ-537a: constant-pool prefilter skips classes without time constants (transformed set excludes them)",
          ("ClockScenario" in _tr, "ClockScenario$NoTime" in _tr, "ClockScenario$NoTime" in _pf, "ClockScenario" in _pf, "RealHelper" in (_tr | _pf)),
          (True, False, True, False, False))
    check("REQ-537a(final #1): scope 경계 — 이름만 접두가 같은 형제 클래스(ClockScenarioSibling)는 변환·사전 필터 대상이 아니고 실제 시각을 본다",
          ("ClockScenarioSibling" in (_tr | _pf), isinstance(_quiet["results"].get("sibling_minus_real_ms"), int) and abs(_quiet["results"]["sibling_minus_real_ms"]) < 5000),
          (False, True))
    # final #1: 패키지 형제 — scope=com.acme.job 은 com.acme.job.*(중첩 포함)만, com.acme.jobs2.* 는 그대로
    _scope_cls = _atmp("rsj-clockscope-")
    _scope_c = subprocess.run([JAVAC, "-encoding", "UTF-8", "-g", "-d", str(_scope_cls)] + [str(x) for x in sorted((SUPPORT / "clockscope").rglob("*.java"))],
                              capture_output=True, text=True) if _ok_build else None
    _far = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=2)).strftime("%H:%M:%S")
    _scope_run = _run_clock(_scope_cls, "com.acme.job.JobMain", [], _clock_cfg(_far, scope="com.acme.job")) \
        if _scope_c is not None and _scope_c.returncode == 0 else dict(_NOCLK)
    _sr = _scope_run["results"]
    check("REQ-537a(final #1): scope=com.acme.job → com.acme.job.JobMain·JobMain$Inner 이동, 형제 패키지 com.acme.jobs2.Sibling 은 실제 시각",
          (_scope_run["rc"], _sr.get("job_minus_real_ms", 0) > 3_600_000, _sr.get("inner_minus_real_ms", 0) > 3_600_000,
           isinstance(_sr.get("sibling_minus_real_ms"), int) and abs(_sr["sibling_minus_real_ms"]) < 5000),
          (0, True, True, True))

    # first_read 호출자 — JDK 프레임 건너뜀(fix #5), 8스레드 동시 첫 읽기 1회(fix #6)
    _opt = _run_clock(_clk_cls, "ClockScenario", ["optref"], _clock_cfg(_clock_target())) if _clk_ok else dict(_NOCLK)
    check("REQ-537c: first_read caller skips JDK frames (Optional.orElseGet(LocalTime::now) → ClockScenario)",
          (_opt["rc"], _opt["results"].get("optref"), _lines(_opt, "BBTG_AGENT clock first_read")),
          (0, "true", ["BBTG_AGENT clock first_read class=ClockScenario"]))
    _t8 = _run_clock(_clk_cls, "ClockScenario", ["threads8"], _clock_cfg(_clock_target())) if _clk_ok else dict(_NOCLK)
    check("REQ-537c: 8 threads concurrent first in-scope read → exactly one first_read line",
          (_t8["rc"], _t8["results"].get("threads"), "thread_error" in _t8["results"], _lines(_t8, "BBTG_AGENT clock first_read")),
          (0, 8, False, ["BBTG_AGENT clock first_read class=ClockScenario"]))

    # 이미 적재된 범위 안 클래스(선행 agent 가 premain 전에 적재) — 재변환 성공 / 설치 중 변환 실패 → fail closed, 설치 뒤 실패 → error=transform (fix #3)
    _pre_jar = None
    if _clk_ok:
        _pre_cls = _atmp("rsj-clockpre-")
        _pre_c = subprocess.run([JAVAC, "-encoding", "UTF-8", "-d", str(_pre_cls), str(SUPPORT / "clockpreload" / "ClockPreload.java")],
                                capture_output=True, text=True)
        if _pre_c.returncode == 0:
            _pre_jar = _pre_cls / "clock-preload.jar"
            with zipfile.ZipFile(_pre_jar, "w") as _z:
                _z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\r\nPremain-Class: ClockPreload\r\n\r\n")
                _z.write(_pre_cls / "ClockPreload.class", "ClockPreload.class")
    _pre_arg = "-javaagent:%s=ClockScenario$Refs" % _pre_jar
    _rt_t = _clock_target()
    _rt = _run_clock(_clk_cls, "ClockScenario", ["methodref", _rt_t], _clock_cfg(_rt_t), jvm_args=[_pre_arg]) if _pre_jar else dict(_NOCLK)
    check("REQ-537a: in-scope class loaded before premain is retransformed at install (methodref fires)",
          (_rt["rc"], _rt["results"].get("fired"), _lines(_rt, "BBTG_AGENT error=")), (0, 1, []))
    _fail_in = _run_clock(_clk_cls, "ClockScenario", ["methodref", _rt_t], _clock_cfg(_rt_t),
                          jvm_args=[_pre_arg, "-Dbbtg.agent.test.clock-fail=ClockScenario$Refs"]) if _pre_jar else dict(_NOCLK)
    _fail_after = _run_clock(_clk_cls, "ClockScenario", ["optref"], _clock_cfg(_clock_target()),
                             jvm_args=["-Dbbtg.agent.test.clock-fail=ClockScenario"]) if _clk_ok else dict(_NOCLK)
    check("REQ-537a: clock transform failure — during install → JVM start fails with BBTG_AGENT error=; after install → 'BBTG_AGENT error=transform <class>'",
          (_fail_in["rc"] not in (0, None, "timeout"),
           any(l.startswith("BBTG_AGENT error=") and "clock transform failed: ClockScenario$Refs" in l for l in _fail_in["stderr"].splitlines()),
           "main_start_real_ms" in _fail_in["results"],
           [l.startswith("BBTG_AGENT error=transform ClockScenario IllegalStateException") for l in _lines(_fail_after, "BBTG_AGENT error=")],
           _fail_after["rc"], _lines(_fail_after, "BBTG_AGENT clock first_read")),
          (True, True, False, [True], 0, []))

    # clock + cron 사이트 한 설정(v2) — 둘 다 적용, ready clock=yes
    _mt = _clock_target()
    _mix_cfg = _clock_cfg(_mt, scope="CronScenario", sites=[_cu_fire, _cun_fire])
    _mix = _cr("cu-fire", _mix_cfg)
    check("REQ-552b: clock + cron sites in one cfg (v2) both applied; ready clock=yes",
          (_mix["rc"], _mix["results"].get("first"), _mix["results"].get("next_first"), len(_applied(_mix)), _shift(_mix) is not None,
           _lines(_mix, "BBTG_AGENT ready "), _lines(_mix, "BBTG_AGENT clock first_read"),
           _mix_cfg.startswith("version=2\n"), "clock.scope=CronScenario\n" in _mix_cfg),
          (0, 2000, 2000, 2, True, ["BBTG_AGENT ready version=2 sites=2 clock=yes"], ["BBTG_AGENT clock first_read class=CronScenario"], True, True))

# ─── 4d Task 11: agent --release 8 (REQ-600c) · JDK 8 JVM premain (REQ-588b) ───
# 기존 AgentScenario·CronScenario·ClockScenario 검사(위)는 그대로 둔다 — agent 소스 Java 8 변환 전후 모두 green (green before and after)
import struct as _struct11  # noqa: E402
import datetime as _dt11  # noqa: E402
_J8_DEFAULT_HOME11 = (Path(__import__("os").environ.get("BBTG_JVM_DIR") or (Path.home() / "Library/Java/JavaVirtualMachines"))) / "corretto-1.8.0_382/Contents/Home"   # 계획 Global Constraints J8
_JDK8_HOME11 = os.environ.get("BBTG_JDK8_HOME") or (str(_J8_DEFAULT_HOME11) if (_J8_DEFAULT_HOME11 / "bin" / "java").exists() else "")
_AGENT_JARS11 = ("bbtg-agent.jar", "bbtg-agent-boot.jar", "bbtg-agent-impl.jar")


def _jar_majors11(jar):
    """jar 안 모든 .class 의 {entry: major} (zip 순회)."""
    majors = {}
    with zipfile.ZipFile(jar) as z:
        for name in z.namelist():
            if name.endswith(".class"):
                head = z.read(name)[:8]
                majors[name] = _struct11.unpack(">H", head[6:8])[0] if head[:4] == b"\xca\xfe\xba\xbe" else -1
    return majors


def _fake_javac11(major):
    """`-version` 이면 `javac <major>.0.1`, 아니면 argv 를 한 줄에 하나씩 기록하는 가짜 javac."""
    d = _atmp("rsj-fakejavac11-")
    rec = d / "argv.txt"
    script = d / "javac"
    script.write_text("#!/bin/sh\nif [ \"$1\" = \"-version\" ]; then echo 'javac %d.0.1' >&2; exit 0; fi\n"
                      "for a in \"$@\"; do printf '%%s\\n' \"$a\" >> '%s'; done\nexit 0\n" % (major, rec), encoding="utf-8")
    script.chmod(0o755)
    return str(script), rec


if agent_build is not None:
    _argv11 = {}
    for _m11 in (17, 21):
        _fj11, _rec11 = _fake_javac11(_m11)
        _out11 = _atmp("rsj-javac11-out-") / "classes"
        _out11.mkdir()
        try:
            agent_build._javac(_fj11, _out11, [Path("/src/A.java")], classpath="CP")
            _argv11[_m11] = _rec11.read_text(encoding="utf-8").splitlines() if _rec11.is_file() else []
        except Exception as _exc11:            # noqa: BLE001 — 검사 값으로 남긴다
            _argv11[_m11] = ["<error> %s" % _exc11]
        _empty11 = str(_out11.parent / "empty-sourcepath")
        _argv11[_m11] = (_argv11[_m11], ["--release", "8", "-encoding", "UTF-8"]
                         + (["-proc:full"] if _m11 >= 21 else []) + ["-Xlint:-options", "-implicit:none", "-sourcepath", _empty11,
                                                                        "-cp", "CP", "-d", str(_out11), "/src/A.java"])
    check("REQ-600c: agent_build javac argv has --release 8 and common flags",
          ({m: a for m, (a, _) in _argv11.items()}, agent_build.BUILD_FORMAT, agent_build.MIN_JAVAC),
          ({m: e for m, (_, e) in _argv11.items()}, "bbtg-agent-build/2", 17))

if _JDK17 and agent_build is not None and "built" in _b1:
    _maj11 = {}
    for _jn11 in _AGENT_JARS11:
        _jp11 = _aout / _jn11
        _maj11[_jn11] = sorted(set(_jar_majors11(_jp11).values())) if _jp11.is_file() else ["missing"]
    check("REQ-600c: agent jars — every .class major version == 52", _maj11, {j: [52] for j in _AGENT_JARS11})

    # JDK 8 premain: STPE fire 사이트(스택 프레임 일치) + 시계 치환(first_read 호출자) — 같은 바이트코드를 JDK 17 java 로도 돌린다
    _p11src = SUPPORT / "AgentJ8Probe.java"
    _p11cls = _atmp("rsj-j8probe-") / "classes"
    _p11cls.mkdir()
    _p11c = subprocess.run([JAVAC, "--release", "8", "-Xlint:-options", "-encoding", "UTF-8", "-g", "-d", str(_p11cls), str(_p11src)],
                           capture_output=True, text=True)
    _p11line = next((n for n, t in enumerate(_p11src.read_text(encoding="utf-8").splitlines(), 1) if "// SITE:fire" in t and ".schedule(" in t.split("//", 1)[0]), 0)
    _p11site = {"class": "AgentJ8Probe", "method": "main", "line": _p11line}
    _p11cfg_path = _atmp("rsj-j8probe-cfg-") / "agent.properties"
    _p11target = (_dt11.datetime.now(_dt11.timezone.utc) + _dt11.timedelta(minutes=2)).strftime("%H:%M:%S")
    _p11cfg_path.write_text(_ap.serialize({"sites": [dict(_p11site, id=_ap.site_id("executor", _p11site), action="fire")], "quartz": [],
                                           "clock": {"scope": ["AgentJ8Probe"], "target": _p11target, "zone": "UTC", "lead_ms": 2000}}),
                            encoding="utf-8")

    def _j8probe(java, jvm_args=(), extra_cp=()):
        if _p11c.returncode != 0:
            return {"rc": "compile", "stderr": _p11c.stderr[-600:], "results": {}}
        env = {k: v for k, v in os.environ.items() if k != "JAVA_TOOL_OPTIONS"}
        try:
            p = subprocess.run([java, "-Duser.timezone=UTC"] + list(jvm_args) + ["-javaagent:%s=%s" % (_aout / "bbtg-agent.jar", _p11cfg_path),
                                "-cp", os.pathsep.join([str(_p11cls)] + [str(x) for x in extra_cp]), "AgentJ8Probe"],
                               capture_output=True, text=True, env=env, timeout=60)
        except subprocess.TimeoutExpired:
            return {"rc": "timeout", "stderr": "", "results": {}}
        res = {}
        for ln in p.stdout.splitlines():
            if ln.startswith("RESULT ") and "=" in ln:
                k, v = ln[len("RESULT "):].split("=", 1)
                res[k] = v
        if p.returncode != 0:
            print("  (AgentJ8Probe %s rc=%s stderr tail)\n%s" % (java, p.returncode, "\n".join(p.stderr.splitlines()[-15:])))
        return {"rc": p.returncode, "stderr": p.stderr, "results": res}

    def _j8view(run):
        lines = run["stderr"].splitlines()
        return (run["rc"], run["results"].get("fired"),
                [l for l in lines if l.startswith("BBTG_AGENT ready ")],
                [l for l in lines if l.startswith("BBTG_AGENT applied ")],
                [l for l in lines if l.startswith("BBTG_AGENT clock first_read")],
                len([l for l in lines if l.startswith("BBTG_AGENT clock action=shift ")]),
                [l for l in lines if l.startswith("BBTG_AGENT error=")])

    _p11expect = (0, "true", ["BBTG_AGENT ready version=2 sites=1 clock=yes"],
                  ["BBTG_AGENT applied site=%s action=fire" % _ap.site_id("executor", _p11site)],
                  ["BBTG_AGENT clock first_read class=AgentJ8Probe"], 1, [])
    _r17j = _j8probe(JAVA)
    check("REQ-588b: agent probe (--release 8 bytecode) on tool JDK (JAVA_HOME, 17+) JVM — ready, STPE fire site, clock first_read (green before and after)",
          (_j8view(_r17j), _r17j["results"].get("java")), (_p11expect, str(rsj.javac_major(JAVAC))))
    _j8java11 = str(Path(_JDK8_HOME11) / "bin" / "java") if _JDK8_HOME11 else ""
    _j8ok11 = bool(_j8java11) and Path(_j8java11).exists() and \
        subprocess.run([_j8java11, "-version"], capture_output=True, text=True).returncode == 0
    if not _j8ok11:
        skip("REQ-588b: agent premain loads on JDK 8 JVM", "SKIP: BBTG_JDK8_HOME — JDK 8 java 없음/실행 불가 (%s)" % (_JDK8_HOME11 or "unset"))
    else:
        _r8j = _j8probe(_j8java11)
        check("REQ-588b: agent premain loads on JDK 8 JVM", (_j8view(_r8j), _r8j["results"].get("java")), (_p11expect, "1.8"))
        # fix round 1: -Djava.system.class.loader=<사용자 로더> 면 getSystemClassLoader().getParent() 는 AppClassLoader 다.
        # 앱 classpath 에 가짜 net.bytebuddy.ByteBuddy 를 두고, 격리 로더가 그것을 보지 않음(확장 로더 부모)을 단언한다.
        _sl11 = _atmp("rsj-j8sysloader-") / "classes"
        _sl11.mkdir()
        _sl11src = SUPPORT / "j8loader"
        _sl11c = subprocess.run([JAVAC, "--release", "8", "-Xlint:-options", "-encoding", "UTF-8", "-d", str(_sl11),
                                 str(_sl11src / "J8SysLoader.java"), str(_sl11src / "net" / "bytebuddy" / "ByteBuddy.java")],
                                capture_output=True, text=True)
        _r8s = _j8probe(_j8java11, jvm_args=["-Djava.system.class.loader=J8SysLoader"], extra_cp=[_sl11]) \
            if _sl11c.returncode == 0 else {"rc": "compile", "stderr": _sl11c.stderr[-600:], "results": {}}
        check("REQ-588b(fix #1): JDK 8 + custom java.system.class.loader — agent loads, isolated loader does not see app classpath (no shadow ByteBuddy)",
              (_j8view(_r8s), [l for l in _r8s["stderr"].splitlines() if l.startswith("BBTG_SHADOW")]), (_p11expect, []))

if not os.environ.get("BBTG_KEEP_TMP"):
    shutil.rmtree(_AGENT_TMP, ignore_errors=True)

# ─── 4c Task 3: resident_nonboot_maps 는 엔트리 술어 — cron_main 상주형 포함, 1회 실행형 제외 (REQ-534a, spec §3.1) ───
_p4c = Path(tempfile.mkdtemp(prefix="rsj-4c-"))
(_p4c / ".bbtg/artifacts/batch-map").mkdir(parents=True)
for _n4c, _lc4c in (("r", "resident"), ("t", "terminating")):
    (_p4c / ".bbtg/artifacts/batch-map" / ("%s.json" % _n4c)).write_text(json.dumps({"kind": "cron_main", "name": "com.example.M#%s@0" % _n4c, "runtime": "plain",
                                                                                   "form": "F9", "lifecycle": _lc4c, "pascal_name": "M" + _n4c.upper(),
                                                                                   "generation": "unsupported", "generation_reasons": ["trigger_unavailable: x"]}), encoding="utf-8")
check("REQ-534a: resident_nonboot_maps includes cron_main lifecycle=resident",
      sorted(m["name"] for m in rsj.resident_nonboot_maps(_p4c)), ["com.example.M#r@0"])
# 제품 호출부(nonboot_precheck → unsupported_test_errors(pred=…))를 그대로 지난다 — 옛 kinds=RESIDENT_KINDS 로 되돌리면 MR 이 빠져 FAIL
# (maps 가 모두 unsupported 라 forms_precheck 는 docker 를 부르지 않고, runtime.json 없음 사유만 앞에 붙는다)
_np4c = rsj.nonboot_precheck(_p4c, _p4c / "docker" / "docker-compose.yml", [], "MRScheduledBlackBoxTest,MTScheduledBlackBoxTest", build="maven", docker_cmd=("false",))
check("REQ-534a: nonboot_precheck unsupported-test check uses resident predicate (cron_main resident only)",
      sorted(e.split(":")[0] for e in _np4c if e.split(":")[0].endswith("ScheduledBlackBoxTest")), ["MRScheduledBlackBoxTest"])
shutil.rmtree(_p4c, ignore_errors=True)


# ---------------------------------------------------------------- REQ-600b: --build-override 사전 검사 분리 (4d Task 5)
def _bo_precheck_5(module, fail_name, javac_major_value, release):
    """run_build_override 를 가짜 build_override 로 실행 → (build_override 도달 여부, 출력). javac·jar 탐지는 monkeypatch."""
    import contextlib as _cl, io as _io, types as _ty
    reached = []

    class _Reached(Exception):
        pass

    def _fake_build(*args, **kwargs):
        reached.append((args, kwargs))
        raise _Reached()

    names = ("find_javac", "javac_major", "_build_ctx", "build_override")   # 4d Task 16: 빌드 판정·jar 탐색은 executor_build 컨텍스트(_build_ctx)
    saved = {name: getattr(module, name) for name in names}
    module.find_javac = lambda explicit="": "/fake/javac"
    module.javac_major = lambda javac: javac_major_value
    module._build_ctx = lambda *a, **k: _ty.SimpleNamespace(build="maven", module=None, find_jar=lambda: Path("app.jar"), artifact_dir=lambda: None,
                                                           artifact_hint=lambda: "target/app.jar", package_text=lambda: "mvn -q -DskipTests package")
    module.build_override = _fake_build
    out = _io.StringIO()
    try:
        with _cl.redirect_stdout(out):
            module.run_build_override(_ty.SimpleNamespace(javac="", java_release=release), Path(tempfile.mkdtemp()))
    except (_Reached, SystemExit):
        pass
    finally:
        for name, value in saved.items():
            setattr(module, name, value)
    return bool(reached), out.getvalue(), (reached[0][1].get("tool_major") if reached else None)


_bo_ok5 = _bo_precheck_5(rsj, "_fail", 17, 8)
_bo_old5 = _bo_precheck_5(rsj, "_fail", 11, 17)
_bo_r7 = _bo_precheck_5(rsj, "_fail", 17, 7)
check("REQ-600b: --build-override precheck accepts release 8 with javac 17 (reaches build_override), rejects javac 11, rejects release 7",
      (_bo_ok5[0], _bo_ok5[2], _bo_old5[0], "17" in _bo_old5[1] and "javac 11" in _bo_old5[1], _bo_r7[0], "SUT 대상 Java 7 < 8" in _bo_r7[1]),
      (True, 17, False, True, False, True))
check("REQ-600b: rsj MIN_TOOL_JAVAC/MIN_TARGET_RELEASE split (17 / 8)", (rsj.MIN_TOOL_JAVAC, rsj.MIN_TARGET_RELEASE), (17, 8))

# 4d Task 18: --module 은 산출물 탐색 범위만 바꾼다 — compose·Dockerfile·override·agent 는 프로젝트 루트 docker/ (spec §9.2, REQ-604b)
_T18 = ("REQ-604b: --module batch-app on multimodule copy → --build-override reads batch-app/target jar (root target ignored), "
        "override.jar and bbtg-agent under project-root docker/ (no batch-app/docker)")
from common_lib.selftest_parts import mm_fixture as _mmf18  # noqa: E402
_m18 = _mmf18.materialize(Path(tempfile.mkdtemp(prefix="rsj18-")).resolve() / "mm")
(_m18 / "docker").mkdir()
(_m18 / "docker" / "docker-compose.yml").write_text("services: {}\n", encoding="utf-8")
(_m18 / "compose.json").write_text(json.dumps({"name": "p", "services": _services()}), encoding="utf-8")
fake_jar.boot_jar(_m18 / "batch-app" / "target" / "batch-app-1.0.0-SNAPSHOT.jar")
(_m18 / "target").mkdir()
(_m18 / "target" / "zzz-root-9.jar").write_bytes(b"not a zip")                 # 루트 target 을 보면 "jar(zip)로 읽을 수 없습니다" 로 실패한다
os.utime(str(_m18 / "target" / "zzz-root-9.jar"), (4102444800, 4102444800))
_r18 = _cli(_m18, ["--build-override", "--module", "batch-app", "--javac", str(_fakejavac17)])   # 가짜 javac 17(exit 0) — 클래스 없는 override.jar
_a18 = _cli(_m18, ["--build-agent", "--module", "batch-app", "--javac", JAVAC], timeout=300) if _JDK17 else None   # agent 는 실제 javac 17+ (REQ-533b 와 같은 조건)
check(_T18, (_r18.returncode, (_m18 / "docker/bbtg-override/override.jar").is_file(), (_m18 / "docker/bbtg-override/src/io/bbtg/override").is_dir(),
             _a18.returncode if _a18 else None, (_m18 / "docker/bbtg-agent/build.json").is_file() if _a18 else None,
             (_m18 / "batch-app" / "docker").exists(), "zzz-root-9" in _r18.stdout + _r18.stderr, (_r18.stdout + _r18.stderr)[-400:] if _r18.returncode else ""),
      (0, True, True, 0 if _JDK17 else None, True if _JDK17 else None, False, False, ""))
shutil.rmtree(_m18.parent, ignore_errors=True)

# 4d Task 16: 실행기 빌드 어댑터 이행 (REQ-599a·c·d, 604b, 589c, 600a — 공통 정의 common_lib/selftest_parts/executors.py)
from common_lib.selftest_parts import executors as _sp_exec  # noqa: E402
try:
    _sp_exec.run(check, _skips, "run-scheduled-job")
    _sp_exec.run_repackage_digest(check, "run-scheduled-job", rsj.stale_jar_error)
    _sp_exec.run_repackage_renamed(check, "run-scheduled-job", rsj.stale_jar_error)
    _sp_exec.run_scheduled_plain_gradle(check)
except Exception:  # noqa: BLE001 — 미구현·회귀를 실패 한 줄로 남긴다 (traceback 꼬리)
    import traceback as _tb16
    check("Task 16 executor selftest part runs without exception (run-scheduled-job)", _tb16.format_exc()[-1200:], None)

# ─── 4d Task 23 (Task 22 리뷰 Important): 비 Boot 사전 검사가 모듈 test_source_root 를 본다 — Ant/Eclipse 는 bbtg-test/java ───
from common_lib.build_adapters.base import BuildOptions as _BO23  # noqa: E402
_p23 = Path(tempfile.mkdtemp(prefix="rsj-t23-")) / "legacy-ant"
shutil.copytree(_REPO / "tests" / "variants" / "legacy-ant", _p23, ignore=shutil.ignore_patterns("variant.json"))
(_p23 / ".bbtg/artifacts/batch-map").mkdir(parents=True)
(_p23 / ".bbtg/artifacts/batch-map/r.json").write_text(json.dumps({"kind": "cron_main", "name": "com.example.legacy.CronMain#r@0", "runtime": "plain",
    "form": "F9", "lifecycle": "resident", "pascal_name": "MR", "generation": "unsupported", "generation_reasons": ["trigger_unavailable: x"]}), encoding="utf-8")
(_p23 / "bbtg-test/java/com/example/legacy/blackbox").mkdir(parents=True)
(_p23 / "bbtg-test/java/com/example/legacy/blackbox/MRScheduledBlackBoxTest.java").write_text("class MRScheduledBlackBoxTest {}\n", encoding="utf-8")
_tr23 = rsj.module_test_root(_p23, _BO23())
_np23 = lambda **kw: sorted(e.split(":")[0] for e in rsj.nonboot_precheck(_p23, _p23 / "docker" / "docker-compose.yml", [], "", build="ant", docker_cmd=("false",), **kw)
                             if e.split(":")[0].endswith("ScheduledBlackBoxTest"))
check("REQ-597a: run-scheduled-job module_test_root(legacy-ant) = <root>/bbtg-test/java; nonboot_precheck(test_root=…) sees bbtg-test/java tests (without it: missed)",
      (_tr23 == _p23 / "bbtg-test" / "java", _np23(test_root=_tr23), _np23()), (True, ["MRScheduledBlackBoxTest"], []))
_src23 = (_SKILL / "cli.py").read_text(encoding="utf-8")
check("REQ-597a: run-scheduled-job main passes the module test root to nonboot_precheck and stale_support_classes",
      ("a.test_classes, executor_build.build_id(project_dir, opts), test_root=test_root)" in _src23, "stale_support_classes(project_dir, test_root)" in _src23), (True, True))
shutil.rmtree(_p23.parent, ignore_errors=True)

# ─── 4d Task 23 (E2E-V5 재현): --build-agent·--build-override 의 javac 는 도구 JDK(--tool-java-home·BBTG_TOOL_JAVA_HOME) — 빌드 JDK 8(JAVA_HOME)이 아니다 (spec §6.4) ───
import types as _ty23b  # noqa: E402
_saved23b = {k: os.environ.get(k) for k in ("BBTG_TOOL_JAVA_HOME", "JAVA_HOME")}
_tj23 = Path(tempfile.mkdtemp(prefix="rsj-t23-tool-"))
(_tj23 / "bin").mkdir()
(_tj23 / "bin" / "javac").write_text("#!/bin/sh\n", encoding="utf-8")
try:
    os.environ["BBTG_TOOL_JAVA_HOME"] = str(_tj23)
    os.environ["JAVA_HOME"] = "/nonexistent-build-jdk8"
    _got23b = (rsj.tool_javac(_ty23b.SimpleNamespace(javac="", tool_java_home=None)), rsj.tool_javac(_ty23b.SimpleNamespace(javac="/x/javac", tool_java_home=None)),
               rsj.tool_javac(_ty23b.SimpleNamespace(javac="", tool_java_home=str(_tj23))))
finally:
    for _k, _v in _saved23b.items():
        if _v is None:
            os.environ.pop(_k, None)
        else:
            os.environ[_k] = _v
    shutil.rmtree(_tj23, ignore_errors=True)
_src23b = (_SKILL / "cli.py").read_text(encoding="utf-8")
check("REQ-600b: run-scheduled-job tool_javac = --javac > --tool-java-home/BBTG_TOOL_JAVA_HOME javac > JAVA_HOME/PATH; --build-agent and --build-override use it",
      (_got23b, "agent_build.build_agent(out_dir, tool_javac(a))" in _src23b, "javac = tool_javac(a)" in _src23b),
      ((str(_tj23 / "bin" / "javac"), "/x/javac", str(_tj23 / "bin" / "javac")), True, True))

# 4d Task 23 (E2E-V5 재현): Ant/Eclipse 테스트 단계(junit_runner call)는 test_step 을 만들 때의 env 를 쓴다 — 비밀 env(BBTG_DB_PASSWORD·BBTG_DB_ADMIN_PASSWORD)를
# test_step 이전에 합쳐야 한다(이전에는 실행 직전에만 합쳐 argv 단계에만 갔고, Ant 테스트의 Db 는 'using password: NO' 로 실패했다)
_m23c = _src23b.split("def main(", 1)[-1]
_i_secret, _i_step = _m23c.find("**secret_env(db_password, admin_password)}"), _m23c.find("step = ctx.test_step(a.test_classes, invocation, props, fenv)")
check("REQ-599d: run-scheduled-job merges secret_env into the test env before ctx.test_step (call steps capture env at creation)",
      (_i_secret >= 0, _i_step >= 0, 0 <= _i_secret < _i_step), (True, True, True))

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed: print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
for name, reason in _skips: print("  ⏭  SKIP %s — %s" % (name, reason))
print("run-scheduled-job selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
sys.exit(0 if ok == total else 1)
