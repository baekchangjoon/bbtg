#!/usr/bin/env python3
"""실행기 공용 run 자원 함수 (run-scheduled-job · run-listener-tests 공유, 3a spec §4.2).

run-scheduled-job/cli.py 에서 옮겨 왔다(REQ-238a) — 2차 selftest 가 `cli.<name>` 으로 참조하므로 run-scheduled-job 은 같은 이름으로 재노출한다.
  · 오버라이드 jar 빌드: find_javac, javac_major, detect_java_release, build_override (OverrideBuildError)
  · 테스트 스키마 sys props: db_admin_sys_props, schema_sys_props (4c — run-batch-job 1회 실행형도 쓴다)
  · 스키마 레지스트리·누수·정리: schema_prefix, show_databases_sql, filter_run_schemas, read_registry, mysql_command,
    leaked_schemas, drop_registered_schemas, schema_precheck
  · exec 머지: merge_run_exec
`_interrupt_once` 와 시그널 처리는 실행기별 전역 상태를 쓰므로 여기 두지 않는다.
"""
from __future__ import annotations
import os, re, shutil, subprocess, tempfile, time, zipfile
from pathlib import Path
from .coverage_tools import package_command, redact_text, merge_exec
from .build_meta import detect_gradle_java_version
from . import java_level
from .startup_probe import manifest_is_boot_loader, find_app_jar, append_registry
from .secret_argv import SecretArgv, run_env, with_args  # noqa: F401 — 재노출 (Ruling T12-a)

OVERRIDE_SOURCES = ("BbtgOverrideConfig.java", "NoopTaskScheduler.java", "InvokeRunner.java", "QuartzTriggerRunner.java")
OVERRIDE_TEMPLATES = Path(__file__).resolve().parent.parent / "generate-scheduled-tests" / "templates" / "override" / "io" / "bbtg" / "override"
MIN_TOOL_JAVAC = java_level.MIN_TOOL_JAVAC                # 도구(javac) 하한 17 — bbtg 가 쓰는 JDK (4d 에서 대상 release 하한과 분리)
MIN_TARGET_RELEASE = java_level.MIN_TARGET_RELEASE        # SUT 대상 Java 하한 8 (Boot 2·Spring 5 지원)
MIN_RELEASE = MIN_TOOL_JAVAC                              # 호환 별칭 — 새 코드 사용 금지 (MIN_TOOL_JAVAC / MIN_TARGET_RELEASE 를 쓴다)
_SCHEMA_NAME_RX = re.compile(r"^[A-Za-z0-9_$]+$")
_CONNECT_ERR_RX = re.compile(r"ERROR 200[23]|Can't connect|Lost connection|is not running|No such service|service \"?db\"? is not running", re.I)

# ---------------------------------------------------------------- --build-override (REQ-118)

class OverrideBuildError(Exception):
    """오버라이드 jar 빌드 전제 미충족·컴파일 실패 (exit 3)."""


def find_javac(explicit: str = "") -> str:
    if explicit:
        return explicit
    jh = os.environ.get("JAVA_HOME", "")
    if jh and (Path(jh) / "bin" / "javac").exists():
        return str(Path(jh) / "bin" / "javac")
    return shutil.which("javac") or ""


def javac_major(javac: str) -> int:
    """`javac -version` → 주 버전 (1.8 → 8). 실행 불가면 0."""
    try:
        p = subprocess.run([javac, "-version"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return 0
    m = re.search(r"javac\s+(\d+)(?:\.(\d+))?", (p.stdout or "") + (p.stderr or ""))
    if not m:
        return 0
    major = int(m.group(1))
    return int(m.group(2) or 0) if major == 1 else major


def _version_number(text: str):
    m = re.match(r"\s*(?:1\.)?(\d+)", text or "")
    return int(m.group(1)) if m else None


def detect_java_release(project_dir: Path, build: str) -> int:
    """SUT 대상 Java 버전(pom `java.version`/`maven.compiler.release|target`, Gradle toolchain/release/sourceCompatibility). 못 찾으면 17.
    시그니처는 HTTP 파이프라인 호환을 위해 유지한다 — 배치 파이프라인은 source_layout 값을 쓴다."""
    if build == "gradle":
        for name in ("build.gradle", "build.gradle.kts"):
            f = project_dir / name
            if f.is_file():
                v = _version_number(detect_gradle_java_version(f.read_text(encoding="utf-8", errors="replace")))
                if v:
                    return v
        return MIN_RELEASE
    pom = project_dir / "pom.xml"
    text = re.sub(r"<!--.*?-->", "", pom.read_text(encoding="utf-8", errors="replace"), flags=re.S) if pom.is_file() else ""
    for rx in (r"<maven\.compiler\.release>\s*([^<\s]+)", r"<java[.\-]version>\s*([^<\s]+)", r"<maven\.compiler\.target>\s*([^<\s]+)", r"<release>\s*(\d[^<\s]*)"):
        m = re.search(rx, text)
        if m and _version_number(m.group(1)):
            return _version_number(m.group(1))
    return MIN_RELEASE


def build_override(project_dir: Path, build: str, release: int, javac: str = "javac", extra_sources=(), tool_major=None, module=None, artifact_dir=None,
                   artifact_hint=None, package_hint=None) -> Path:
    """템플릿 override 소스 → docker/bbtg-override/override.jar (REQ-118). jar 를 풀어 BOOT-INF/lib/*.jar + BOOT-INF/classes 를 classpath 로 쓴다.
    Quartz(`quartz-<버전>.jar`)가 BOOT-INF/lib 에 없으면 QuartzTriggerRunner 는 소스 복사·컴파일에서 뺀다.
    extra_sources: 같은 패키지(io.bbtg.override)에 함께 넣을 추가 소스 경로(3a run-listener-tests 의 ListenerIsolationConfig.java)."""
    project_dir = Path(project_dir)
    jar = find_app_jar(project_dir, module=module, artifact_dir=artifact_dir)     # 4d: 둘 다 None 이면 4c 와 같다 (R-F5)
    if jar is None:
        raise OverrideBuildError("빌드 산출물 jar 없음(%s) — 먼저 패키징하세요 (%s)" % (artifact_hint or "target/*.jar 또는 build/libs/*.jar",
                                                                              package_hint or " ".join(package_command(build))))   # 4d: 실행기는 어댑터 경로·argv 를 넘긴다
    ok, why = manifest_is_boot_loader(jar)
    if not ok:
        raise OverrideBuildError("%s 는 Boot 로더 레이아웃이 아님(%s) — 주입 경로 불가, 프로퍼티 경로만 생성하세요" % (jar.name, why))
    work = Path(tempfile.mkdtemp(prefix="bbtg-override-"))
    try:
        return _build_override_in(project_dir, jar, work, release, javac, [Path(s) for s in extra_sources], tool_major)
    except zipfile.BadZipFile as exc:
        raise OverrideBuildError("%s 를 jar(zip)로 읽을 수 없습니다 (%s) — 다시 패키징하세요" % (jar.name, exc))
    except subprocess.TimeoutExpired:
        raise OverrideBuildError("javac 가 600초 안에 끝나지 않았습니다 (%s)" % javac)
    except OSError as exc:
        raise OverrideBuildError("javac 실행 또는 파일 처리 실패 (%s): %s" % (javac, exc))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _build_override_in(project_dir: Path, jar: Path, work: Path, release: int, javac: str, extra_sources=(), tool_major=None) -> Path:
    """build_override 본체 — 예외 변환·임시 디렉터리 정리는 호출자가 맡는다."""
    with zipfile.ZipFile(jar) as z:
        members = [n for n in z.namelist() if n.startswith("BOOT-INF/")]
        z.extractall(work / "app", members)
    libs = sorted((work / "app" / "BOOT-INF" / "lib").glob("*.jar"))
    cp = [str(p) for p in libs] + [str(work / "app" / "BOOT-INF" / "classes")]
    has_quartz = any(re.fullmatch(r"quartz-\d[\w.\-]*\.jar", p.name) for p in libs)   # quartz-<버전>.jar 만 (starter·quartz-jobs 제외)
    src_dir = project_dir / "docker" / "bbtg-override" / "src" / "io" / "bbtg" / "override"
    src_dir.mkdir(parents=True, exist_ok=True)
    origin = {n: OVERRIDE_TEMPLATES / n for n in OVERRIDE_SOURCES if has_quartz or n != "QuartzTriggerRunner.java"}
    origin.update({Path(s).name: Path(s) for s in extra_sources})
    wanted = list(origin)
    for stale in src_dir.glob("*.java"):                                       # 이전 빌드의 묵은 소스(예: Quartz 제거 후 QuartzTriggerRunner)
        if stale.name not in wanted:
            stale.unlink()
    sources = []
    for name in wanted:
        shutil.copy2(origin[name], src_dir / name)
        sources.append(str(src_dir / name))
    classes = work / "classes"
    classes.mkdir()
    argfile = work / "javac.args"                                              # classpath 가 길어 @argfile 로 넘긴다
    argfile.write_text("\n".join(['"%s"' % a.replace("\\", "\\\\") for a in ["-cp", os.pathsep.join(cp)]]) + "\n", encoding="utf-8")
    if tool_major is None:
        tool_major = javac_major(javac)
    cmd = [javac, "--release", str(release), "-encoding", "UTF-8"] + java_level.javac_common_flags(tool_major, release) \
        + ["@" + str(argfile), "-d", str(classes)] + sources
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if p.returncode != 0:
        raise OverrideBuildError("override 컴파일 실패 (javac --release %d):\n%s" % (release, (p.stderr or p.stdout)[-2000:]))
    out = project_dir / "docker" / "bbtg-override" / "override.jar"
    tmp = out.with_name("override.jar.tmp")
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("META-INF/MANIFEST.MF", "Manifest-Version: 1.0\nCreated-By: bbtg run-scheduled-job --build-override\n")
        for f in sorted(classes.rglob("*.class")):
            z.write(f, f.relative_to(classes).as_posix())
    os.replace(tmp, out)
    return out

# ---------------------------------------------------------------- 테스트 스키마 sys props (TestSchema, 4c Task 12 추출)

ENV_DB_ADMIN_PASSWORD = "BBTG_DB_ADMIN_PASSWORD"   # TestSchema.adminConnection 폴백 — -Dtest.db.admin.password 가 없을 때 env 로만 받는다 (4c run-batch-job)


# 4c Ruling T12-d: 실행기가 비밀번호를 -D 대신 env 로만 넘기므로, env 폴백이 없는 옛 지원 클래스 사본은 접속에 실패한다 — 사전 검사로 막는다.
# 파일 이름 → (그 파일이 읽는 프로퍼티, 있어야 할 env 폴백 이름). 파일이 프로퍼티를 읽는데 폴백 이름이 없으면 낡은 사본이다.
SUPPORT_SECRET_FALLBACKS = {
    "TestSchema.java": (("test.db.admin.password", "BBTG_DB_ADMIN_PASSWORD"), ("test.db.password", "BBTG_DB_PASSWORD")),
    "Db.java": (("test.db.password", "BBTG_DB_PASSWORD"),),
    "BatchMeta.java": (("test.db.password", "BBTG_DB_PASSWORD"),),
    "ListenerEnv.java": (("test.db.password", "BBTG_DB_PASSWORD"),),
    "DbJobEnv.java": (("test.db.password", "BBTG_DB_PASSWORD"),),
}
STALE_SUPPORT_MSG = "%s predates 4c env-only secrets — regenerate tests or re-copy support classes (%s: no %s)"


# 4d Ruling R-7: 지원 클래스 템플릿(26개 + J8·J8Http)은 1행 package 선언 그대로, 2행에 버전 표식을 둔다 — 표식이 없는 사본은 4d Java 8 변환 이전 것이다.
SUPPORT_VERSION = "4d"
SUPPORT_VERSION_LINE = "// bbtg-support-version: %s" % SUPPORT_VERSION
SUPPORT_MARKER_SCAN_LINES = 5                      # 앞 5행 안에서 찾는다 (generate-* SKILL.md 의 "첫 줄만 치환" 뒤에도 2행에 남는다)
SUPPORT_CLASS_NAMES = (
    # generate-batch-tests/templates
    "BatchLauncher.java", "BatchMeta.java", "Db.java",
    # common_lib/java_templates
    "TestSchema.java", "SchemaDb.java",
    # generate-scheduled-tests/templates (+ override io.bbtg.override)
    "ScheduledLauncher.java", "InvokeLauncher.java", "QuartzMeta.java", "MiniJson.java", "CronEval.java", "WireMockStubs.java",
    "BbtgOverrideConfig.java", "NoopTaskScheduler.java", "InvokeRunner.java", "QuartzTriggerRunner.java",
    # generate-listener-tests/templates (+ override)
    "ListenerLauncher.java", "ListenerEnv.java", "KafkaProbe.java", "RabbitProbe.java", "ListenerIsolationConfig.java",
    # generate-dbjob-tests/templates (+ override)
    "DbJobAdapter.java", "DbJobEnv.java", "DbScheduler16Adapter.java", "JavaSerial.java", "JobRunr9Adapter.java", "DbJobInvokeRunner.java",
    # 4d 공용 헬퍼
    "J8.java", "J8Http.java",
)
# 4d Task 10 fix 1: 프로젝트가 같은 이름으로 직접 쓸 법한 일반 이름(generate-batch-tests B0.5 가 재사용하는 고유 Db·WireMockStubs 등)만 내용으로 가른다 —
# 표식 줄을 뺀 본문에 "bbtg" 문구(대소문자 무시)가 있거나 옛 bbtg 템플릿 지문이 있으면 bbtg 사본(표식 필요), 둘 다 없으면 프로젝트 고유 클래스(검사 안 함).
# 그 밖의 SUPPORT_CLASS_NAMES(BatchLauncher·QuartzMeta·DbJobAdapter·J8·override 등)는 bbtg 전용 이름이라 내용과 무관하게 항상 표식을 요구한다
# (4c 이하 QuartzMeta·DbJobAdapter·JobRunr9Adapter·DbScheduler16Adapter 사본에는 "bbtg" 문구가 없었다).
GENERIC_SUPPORT_NAMES = ("Db.java", "WireMockStubs.java", "MiniJson.java", "CronEval.java", "TestSchema.java", "SchemaDb.java", "JavaSerial.java")
# 옛 템플릿 중 "bbtg" 문구가 없던 버전의 지문 — git log --all 로 모든 역사적 버전에 있음을 확인했다(MiniJson eb43a04, CronEval eb43a04·0748960·cd984cb·1c06349).
# Db·WireMockStubs·TestSchema·SchemaDb·JavaSerial 은 모든 역사적 버전에 "bbtg" 문구가 있어 지문이 필요 없다.
OLD_BBTG_FINGERPRINTS = {
    "MiniJson.java": ("의존성 없는 최소 JSON 파서",),
    "CronEval.java": ("static final class Unsupported extends IllegalArgumentException",),
}
STALE_SUPPORT_VERSION_MSG = "%s predates 4d Java 8 support classes — regenerate tests or re-copy support classes (%s: no bbtg-support-version: 4d)"


def _has_support_marker(text: str) -> bool:
    return any(line.strip() == SUPPORT_VERSION_LINE for line in text.splitlines()[:SUPPORT_MARKER_SCAN_LINES])


def _is_bbtg_copy(name: str, text: str) -> bool:
    """bbtg 가 복사한 지원 클래스 사본인가. 일반 이름(GENERIC_SUPPORT_NAMES)은 표식 줄 밖 "bbtg" 문구 또는 옛 템플릿 지문이 있을 때만, 그 밖 이름은 항상."""
    if name not in GENERIC_SUPPORT_NAMES:
        return True
    body = "\n".join(line for line in text.splitlines() if line.strip() != SUPPORT_VERSION_LINE)
    return "bbtg" in body.lower() or any(fp in body for fp in OLD_BBTG_FINGERPRINTS.get(name, ()))


def stale_support_classes(project_dir, test_root=None) -> list:
    """<test_root>(None 이면 src/test/java) 아래 지원 클래스 사본의 사전 검사 오류 문구 목록 (비면 통과).
    (1) env 비밀 폴백이 없는 사본 (4c Ruling T12-d), (2) SUPPORT_CLASS_NAMES 사본의 앞 5행에 SUPPORT_VERSION_LINE 이 없음 (4d Ruling R-7·P-15)."""
    root = Path(project_dir) / (test_root if test_root is not None else "src/test/java")
    out = []
    for f in (sorted(root.rglob("*.java")) if root.is_dir() else []):
        rules = SUPPORT_SECRET_FALLBACKS.get(f.name)
        versioned = f.name in SUPPORT_CLASS_NAMES
        if not rules and not versioned:
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel = f.relative_to(Path(project_dir))
        missing = [env for prop, env in (rules or ()) if prop in text and 'getenv("%s")' % env not in text]   # 주석이 아니라 실제 getenv 호출이 있어야 한다
        if missing:
            out.append(STALE_SUPPORT_MSG % (f.name, rel, ", ".join(missing)))
        if versioned and not _has_support_marker(text) and _is_bbtg_copy(f.name, text):
            out.append(STALE_SUPPORT_VERSION_MSG % (f.name, rel))
    return out


def secret_env(db_password="", admin_password="") -> dict:
    """테스트 JVM env 로만 넘기는 비밀 (4c Ruling T12-c·T12-e): 앱 DB 비밀번호 → BBTG_DB_PASSWORD(Db·BatchMeta·SchemaDb 계열 폴백),
    관리자 비밀번호 → BBTG_DB_ADMIN_PASSWORD(TestSchema.adminConnection 폴백). 빈 값은 넣지 않는다."""
    from .coverage_tools import ENV_APP_DB_PASSWORD
    out = {}
    if db_password:
        out[ENV_APP_DB_PASSWORD] = db_password
    if admin_password:
        out[ENV_DB_ADMIN_PASSWORD] = admin_password
    return out


def db_admin_sys_props(db_url, admin_user, admin_password=None) -> list:
    """TestSchema 관리자 접속 -Dtest.db.admin.*. admin_password 가 None 이면 비밀번호 -D 를 빼고 호출자가 env ENV_DB_ADMIN_PASSWORD 로 넘긴다."""
    props = ["-Dtest.db.admin.url=%s" % db_url, "-Dtest.db.admin.user=%s" % admin_user]
    return props + ([] if admin_password is None else ["-Dtest.db.admin.password=%s" % admin_password])


def schema_sys_props(schema_base, ddl_files, ddl_strategy, registry, container_url, dialect) -> list:
    """TestSchema 의 -Dtest.schema.* (이름 기준·DDL·레지스트리·컨테이너 URL·dialect·GRANT) — run-scheduled-job·run-batch-job(1회 실행형 F9) 공용."""
    return ["-Dtest.schema.base=%s" % schema_base, "-Dtest.schema.ddl=%s" % ",".join(str(f) for f in ddl_files),
            "-Dtest.schema.ddl-strategy=%s" % (ddl_strategy or "files"), "-Dtest.schema.registry=%s" % registry,
            "-Dtest.schema.container-url=%s" % container_url, "-Dtest.schema.dialect=%s" % dialect, "-Dtest.schema.grant=true"]


# ---------------------------------------------------------------- 스키마 레지스트리·누수·정리 (REQ-131~133)

def schema_prefix(base: str, run_id: str) -> str:
    """이 run 의 스키마 이름 접두사 = TestSchema.schemaName(base, "T"+runId) — base 는 40자로 자른다."""
    return base[:40] + "_T" + run_id


def show_databases_sql(base: str, run_id: str) -> str:
    like = schema_prefix(base, run_id).replace("\\", "\\\\").replace("_", "\\_").replace("%", "\\%")
    return "SHOW DATABASES LIKE '%s%%'" % like


def filter_run_schemas(names, base: str, run_id: str) -> list:
    """SHOW DATABASES 결과 중 이 run 의 tid 형식(`<prefix><nonce 4: 0-9A-Z><seq 4: 숫자>`)만 — 다른 run-id·접두 충돌(R1 vs R12)을 배제한다."""
    rx = re.compile(r"^%s[0-9A-Z]{4}\d{4}$" % re.escape(schema_prefix(base, run_id)))
    return sorted({n.strip() for n in names if rx.match(n.strip())})


def read_registry(path) -> set:
    """append-only 레지스트리(`+name`/`-name`)를 상쇄한 잔존 집합 (Java TestSchema.residual 과 같은 규칙, REQ-131c)."""
    live = {}
    p = Path(path)
    if not p.exists():
        return set()
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith("+") and len(line) > 1:
            live[line[1:]] = True
        elif line.startswith("-"):
            live.pop(line[1:], None)
    return set(live)


def mysql_command(base_cmd: list, user: str, password: str, dialect: str = "mysql") -> list:
    """`docker compose … exec -T -e MYSQL_PWD db mysql -u…` — 비밀번호는 argv 가 아니라 MYSQL_PWD env 로만(값은 SecretArgv.env → run_env).
    (호스트 mysql 클라이언트 의존 0; MariaDB 11 은 `mariadb` 클라이언트도 MYSQL_PWD 를 읽는다.)"""
    client = "mariadb" if dialect == "mariadb" else "mysql"
    pw = ["-e", "MYSQL_PWD"] if password else []
    return SecretArgv(list(base_cmd) + ["exec", "-T"] + pw + ["db", client, "-u" + user], {"MYSQL_PWD": password} if password else None)


def _mysql(mysql_cmd: list, sql: str, cwd: Path, timeout: int = 120):
    return subprocess.run(with_args(mysql_cmd, ["-N", "-B", "-e", sql]), cwd=str(cwd), capture_output=True, text=True, timeout=timeout, env=run_env(mysql_cmd))


def leaked_schemas(mysql_cmd: list, base: str, run_id: str, registry_path, cwd: Path, query_db: bool = True) -> list:
    """정상 종료 후 이 run 의 잔존 스키마 = 레지스트리 잔존 ∪ SHOW DATABASES LIKE '<base>\\_T<runId>%'(tid 형식만). 삭제하지 않는다 (REQ-132).
    DB 질의가 실패하면 RuntimeError — '누수 0' 으로 오인하지 않는다."""
    found = set(read_registry(registry_path))
    if query_db:
        p = _mysql(mysql_cmd, show_databases_sql(base, run_id), cwd)
        if p.returncode != 0:
            raise RuntimeError("SHOW DATABASES 실패 rc=%d: %s" % (p.returncode, redact_text((p.stderr or p.stdout).strip()[-400:])))
        found |= set(filter_run_schemas(p.stdout.splitlines(), base, run_id))
    return sorted(found)


def drop_registered_schemas(mysql_cmd: list, registry_path, cwd: Path) -> dict:
    """중단 경로: 레지스트리 잔존 이름만 `DROP DATABASE IF EXISTS`(예약만 된 이름도 오류 없음) → 성공하면 `-name` 을 이어 쓴다 (REQ-133).
    이름이 식별자 규칙을 벗어나면 SQL 에 넣지 않고 rejected 로 돌려준다."""
    out = {"dropped": [], "failed": [], "rejected": []}
    for name in sorted(read_registry(registry_path)):
        if not _SCHEMA_NAME_RX.match(name):
            out["rejected"].append(name)
            continue
        try:
            p = _mysql(mysql_cmd, "DROP DATABASE IF EXISTS `%s`" % name, cwd)
        except (OSError, subprocess.TimeoutExpired) as exc:
            out["failed"].append("%s (%s)" % (name, exc))
            continue
        if p.returncode == 0:
            append_registry(registry_path, "-" + name)
            out["dropped"].append(name)
        else:
            out["failed"].append("%s (%s)" % (name, redact_text((p.stderr or "").strip()[-200:])))
    return out


def schema_precheck(mysql_cmd: list, run_id: str, cwd: Path, wait_seconds: int = 90, registry=None):
    """admin 자격으로 `CREATE DATABASE bbtg_precheck_<run>; DROP …` (REQ-134b). DB 기동 중(접속 불가)이면 재시도, 권한 오류는 즉시 실패.
    registry 가 있으면 CREATE 전 `+bbtg_precheck_<run>`, DROP 확인 후 `-` 를 기록한다 — 그 사이 중단되면 시그널 경로가 DROP 한다.
    Returns: (ok, 메시지)"""
    name = "bbtg_precheck_%s" % run_id
    append_registry(registry, "+" + name)
    ok, msg = _schema_precheck_loop(mysql_cmd, name, cwd, wait_seconds)
    if ok:
        append_registry(registry, "-" + name)
    else:                                                          # 실패 경로: 혹시 만들어졌으면 지우고, 지워졌음이 확인되면 '-'
        try:
            cleaned = subprocess.run(with_args(mysql_cmd, ["-e", "DROP DATABASE IF EXISTS %s" % name]), cwd=str(cwd), capture_output=True,
                                     text=True, timeout=120, env=run_env(mysql_cmd)).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            cleaned = False
        if cleaned:
            append_registry(registry, "-" + name)
    return ok, msg


def _schema_precheck_loop(mysql_cmd: list, name: str, cwd: Path, wait_seconds: int):
    deadline = time.time() + wait_seconds
    while True:
        p = subprocess.run(with_args(mysql_cmd, ["-e", "CREATE DATABASE %s; DROP DATABASE %s" % (name, name)]), cwd=str(cwd), capture_output=True, text=True,
                           timeout=120, env=run_env(mysql_cmd))
        err = (p.stderr or p.stdout or "").strip()
        if p.returncode == 0:
            return True, ""
        if _CONNECT_ERR_RX.search(err) and time.time() < deadline:
            time.sleep(2)
            continue
        if "database exists" in err.lower():                          # 이전 중단이 남긴 precheck 스키마 — 지우고 다시 시도
            subprocess.run(with_args(mysql_cmd, ["-e", "DROP DATABASE IF EXISTS %s" % name]), cwd=str(cwd), capture_output=True, text=True, timeout=120,
                           env=run_env(mysql_cmd))
            if time.time() < deadline:
                continue
        return False, redact_text(err[-400:])

# ---------------------------------------------------------------- exec 머지

def merge_run_exec(inputs: list, dest: Path, cli_jar, include_previous: bool):
    """이 run 의 exec(+ include_previous 이면 기존 dest)를 dest 로 머지. 실패해도 예외를 던지지 않고 (False, 사유) — 임시 디렉터리는 항상 지운다.
    Returns: (ok, 메시지)"""
    prev_dir = None
    try:
        sources = list(inputs)
        if include_previous and dest.exists() and dest.stat().st_size > 0 and inputs:   # --server-dir 공유: 1차 실행기 결과와 함께 머지
            prev_dir = Path(tempfile.mkdtemp(prefix="bbtg-prev-"))
            shutil.copy2(dest, prev_dir / "previous.exec")
            sources.append(prev_dir / "previous.exec")
        merge_exec(sources, dest, cli_jar)
        return True, "exec %d개 머지%s → %s" % (len(inputs), " (+ 기존 server-coverage.exec)" if prev_dir else "", dest)
    except (subprocess.CalledProcessError, OSError) as exc:
        detail = getattr(exc, "stderr", None)
        detail = detail.decode("utf-8", "replace") if isinstance(detail, bytes) else (detail or "")
        return False, "exec 머지 실패 (%s) %s" % (exc, redact_text(detail.strip()[-400:]))
    finally:
        if prev_dir is not None:
            shutil.rmtree(prev_dir, ignore_errors=True)


# ---------------------------------------------------------------- 브로커 자원 레지스트리·이름 필터·정리 (3a REQ-236·237, spec §4.2)

KAFKA_BIN = "/opt/kafka/bin"                     # apache/kafka 이미지는 PATH 에 없다 — 절대경로 + 컨테이너 내부 리스너
KAFKA_INTERNAL_BOOTSTRAP = "localhost:9092"
RESOURCE_KINDS = ("kafka-topic", "kafka-group", "rabbit-queue")
_STATES = ("Stable", "Empty", "PreparingRebalance", "CompletingRebalance", "Dead", "Assigning", "Reconciling", "Unknown")


def read_resources(path) -> set:
    """브로커 자원 레지스트리 `resources.txt`(`+kafka-topic:<n>`/`-…`, Java ListenerLauncher.registry 와 같은 규칙)의 잔존 집합.
    원소는 `"kafka-topic:<n>"|"kafka-group:<n>"|"rabbit-queue:<n>"` — 종류 접두사가 없는 줄은 버린다."""
    return {r for r in read_registry(path) if r.split(":", 1)[0] in RESOURCE_KINDS and len(r.split(":", 1)) == 2 and r.split(":", 1)[1]}


def run_name_rx(run_id: str):
    """이 run 이 만든 브로커 자원 이름: `.T<runId><nonce 4><seq 4>`(폴백 목적지·group·파생 토픽) 또는 `bbtg-probe-T<runId>…`(프로브 큐).
    tid 길이가 고정이라 `T<runId>` 뒤 8자를 강제하면 접두 충돌(R1 vs R12)이 생기지 않는다 (REQ-236b)."""
    return re.compile(r"(?:\.|bbtg-probe-)T%s[0-9A-Z]{4}\d{4}(?![0-9A-Za-z])" % re.escape(run_id))


def filter_run_names(names, run_id: str) -> list:
    """목록 중 이 run 의 자원 이름만 (정렬·중복 제거). 다른 run-id·공유 자원(`orders`, `order-svc`)은 버린다."""
    rx = run_name_rx(run_id)
    return sorted({n.strip() for n in names if n and n.strip() and rx.search(n.strip())})


def kafka_cli(compose_base: list, tool: str, *args) -> list:
    """`docker compose … exec -T kafka /opt/kafka/bin/<tool> --bootstrap-server localhost:9092 …`."""
    return list(compose_base) + ["exec", "-T", "kafka", "%s/%s" % (KAFKA_BIN, tool), "--bootstrap-server", KAFKA_INTERNAL_BOOTSTRAP] + list(args)


def rabbitmqctl(compose_base: list, *args) -> list:
    return list(compose_base) + ["exec", "-T", "rabbitmq", "rabbitmqctl"] + list(args)


def _compose_base(project, docker_cmd, compose_file=None) -> list:
    if isinstance(project, (list, tuple)):                       # 이미 조립된 compose 기본 명령
        return list(project)
    base = [docker_cmd] if isinstance(docker_cmd, str) else list(docker_cmd)
    return base + ["compose", "-p", project] + (["-f", str(compose_file)] if compose_file else [])


def broker_cleanup_plan(resources, project, docker_cmd=("docker",), compose_file=None) -> list:
    """[(자원, 삭제 명령)] — 토픽 → group → 큐 순(정렬). 이름이 안전 문자 규칙을 벗어나면 명령을 만들지 않는다."""
    base = _compose_base(project, docker_cmd, compose_file)
    order = {k: i for i, k in enumerate(RESOURCE_KINDS)}
    plan = []
    for res in sorted(set(resources), key=lambda r: (order.get(r.split(":", 1)[0], 9), r)):
        kind, _, name = res.partition(":")
        if not re.fullmatch(r"[\w.\-]+", name or ""):
            continue
        if kind == "kafka-topic":
            plan.append((res, kafka_cli(base, "kafka-topics.sh", "--delete", "--topic", name)))
        elif kind == "kafka-group":
            plan.append((res, kafka_cli(base, "kafka-consumer-groups.sh", "--delete", "--group", name)))
        elif kind == "rabbit-queue":
            plan.append((res, rabbitmqctl(base, "delete_queue", name)))
    return plan


def broker_cleanup_commands(resources, project, docker_cmd=("docker",), compose_file=None) -> list:
    """중단 경로의 브로커 자원 삭제 명령 목록 (spec §4.2 SIGINT/SIGTERM/타임아웃). project 는 compose 프로젝트 이름 또는 조립된 compose 기본 명령."""
    return [cmd for _, cmd in broker_cleanup_plan(resources, project, docker_cmd, compose_file)]


def _dash(v):
    return None if v in (None, "", "-") else v


def parse_group_describe(text: str) -> dict:
    """`kafka-consumer-groups.sh --describe --group g` (+ `--state`) 출력 → {"group","state","members","exists","partitions": [
    {"topic","partition","current","lag","consumer"}]}. `-` 는 None, 숫자는 int. 헤더(GROUP …) 기준으로 표를 읽는다."""
    out = {"group": None, "state": None, "members": None, "exists": True, "partitions": []}
    if re.search(r"does not exist", text or ""):
        out["exists"] = False
    mode = None
    for line in (text or "").splitlines():
        toks = line.split()
        if not toks:
            mode = None
            continue
        if toks[0] == "GROUP":
            mode = "partitions" if "TOPIC" in toks else ("state" if "STATE" in toks else None)
            continue
        if mode == "partitions" and len(toks) >= 6:
            def num(v):
                v = _dash(v)
                return int(v) if v is not None and re.fullmatch(r"-?\d+", v) else None
            out["group"] = out["group"] or toks[0]
            out["partitions"].append({"topic": toks[1], "partition": num(toks[2]), "current": num(toks[3]), "lag": num(toks[5]),
                                      "consumer": _dash(toks[6]) if len(toks) > 6 else None})
        elif mode == "state":
            out["group"] = out["group"] or toks[0]
            st = next((t for t in toks if t in _STATES), None)
            out["state"] = st or out["state"]
            if re.fullmatch(r"\d+", toks[-1]):
                out["members"] = int(toks[-1])
    if not (text or "").strip():
        out["exists"] = False
    return out


def group_ready(parsed: dict, topics, auto_offset_reset, partition_counts=None):
    """공유 SUT 준비 게이트의 Kafka 판정 (REQ-232a·e). Stable + 구독 토픽(destination.name + extra_topics) 모든 파티션이 멤버에게 할당,
    auto_offset_reset 이 "latest"·"unknown"·없음이면 모든 파티션 CURRENT-OFFSET 존재(spring-kafka LATEST_ONLY_NO_TX 가 할당 시 위치를 커밋).
    "unknown"(정적 분석으로 못 정함)은 보수적으로 latest 로 본다 — earliest 로 보면 할당만으로 준비 판정해 첫 메시지를 잃을 수 있다.
    partition_counts({topic: n})가 있으면 파티션 수까지 대조한다. Returns: (ready, 미준비 사유)."""
    if not parsed or parsed.get("exists") is False:
        return False, "group 없음"
    if parsed.get("state") != "Stable":
        return False, "state=%s" % (parsed.get("state") or "?")
    rows = parsed.get("partitions") or []
    for topic in [t for t in topics if t]:
        mine = [r for r in rows if r.get("topic") == topic]
        if not mine:
            return False, "%s 파티션 할당 없음" % topic
        want = (partition_counts or {}).get(topic)
        if want and len({r.get("partition") for r in mine}) < want:
            return False, "%s 파티션 %d/%d 할당" % (topic, len({r.get("partition") for r in mine}), want)
        unassigned = [r for r in mine if not r.get("consumer")]
        if unassigned:
            return False, "%s 미할당 파티션 %s" % (topic, ",".join(str(r.get("partition")) for r in unassigned))
        if (auto_offset_reset or "latest") in ("latest", "unknown"):
            uncommitted = [r for r in mine if r.get("current") is None]
            if uncommitted:
                return False, "%s 커밋 오프셋 없음(latest) 파티션 %s" % (topic, ",".join(str(r.get("partition")) for r in uncommitted))
    return True, ""


def lagging_partitions(parsed: dict) -> list:
    """LAG > 0 인 (topic, partition, lag) 목록 (precheck 이전 메시지 잔존 REQ-233d, 종료 시 경고 REQ-239a)."""
    return [(r["topic"], r["partition"], r["lag"]) for r in (parsed or {}).get("partitions") or [] if isinstance(r.get("lag"), int) and r["lag"] > 0]

