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
_A2 = ["test.db.admin.url", "test.db.admin.user", "test.db.admin.password", "test.scheduled.service", "test.scheduled.inject-service", "test.scheduled.launcher-class",
       "test.scheduled.startup-allowance", "test.scheduled.max-await-seconds", "test.scheduled.batch-map-dir", "test.scheduled.quartz-on-classpath", "test.schema.base",
       "test.schema.ddl", "test.schema.ddl-strategy", "test.schema.registry", "test.schema.container-url", "test.schema.dialect", "test.schema.grant"]
check("REQ-147f: 부록 A.2 sys prop 전부", [k for k in _A2 if not any(p.startswith("-D%s=" % k) for p in _props)], [])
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

# ---------------------------------------------------------------- REQ-147f --dry-run
_p = _proj()
_r = _cli(_p, TEST_ARGS + ["--dry-run", "--extra-sys-prop", "test.scheduled.coexisting-crons=x#y=0 0 3 * * *"])
_missing = [k for k in _A2 + ["test.db.url", "test.run.id", "test.batch.launch-argv", "test.batch.run-dir", "test.scheduled.coexisting-crons"] if "-D%s=" % k not in _r.stdout]
check("REQ-147f: --dry-run 출력에 sys props 전부", (_r.returncode, _missing), (0, []))
check("REQ-147f: --dry-run 비밀값 마스킹 (admin·app 비밀번호)", ("hunter2" in _r.stdout, "settle_pass" in _r.stdout, "-Dtest.db.admin.password=***" in _r.stdout), (False, False, True))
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
_ll = _log(_p).splitlines()
_first_ps = next((i for i, l in enumerate(_ll) if "ps -aq --filter label=bbtg.run=R1" in l), -1)
_first_drop = next((i for i, l in enumerate(_ll) if "DROP DATABASE IF EXISTS" in l), -1)
check("REQ-133a: 순서 = 컨테이너 정리(라벨 ps) → 레지스트리 DROP", 0 <= _first_ps < _first_drop, True)
_p = _proj()
_r = _cli(_p, TEST_ARGS + ["--test-timeout", "3"], FAKE_TESTS_MODE="hang", FAKE_TESTS_MARKER=str(_p / "m"))
check("REQ-133: 테스트 타임아웃 → exit 1 + 레지스트리 잔존 DROP", (_r.returncode, len([l for l in _log(_p).splitlines() if "DROP DATABASE IF EXISTS" in l])), (1, 2))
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
          FAKE_STATE_DIR=_p, FAKE_MYSQL_ROWS_RESET="2026-10-18 00:00:05.000\t2026-10-18 00:00:05.000\n")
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
    _tpl = {"SchemaDb.java": _REPO / "skills/generate-scheduled-tests/templates/SchemaDb.java",
            "TestSchema.java": _REPO / "skills/generate-scheduled-tests/templates/TestSchema.java"}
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
check("REQ-522b: run-scheduled-job 의 정리 호출 5곳이 graceful=True", (Path(__file__).resolve().parent / "cli.py").read_text(encoding="utf-8").count("graceful=True"), 5)

ok = sum(1 for r in _results if r[1]); total = len(_results)
for name, passed, actual, expected in _results:
    if not passed: print("  ❌ %s\n     actual:   %r\n     expected: %r" % (name, actual, expected))
for name, reason in _skips: print("  ⏭  SKIP %s — %s" % (name, reason))
print("run-scheduled-job selftest: %d/%d passed, %d skipped" % (ok, total, len(_skips)))
sys.exit(0 if ok == total else 1)
