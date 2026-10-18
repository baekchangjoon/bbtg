#!/usr/bin/env python3
"""실행기 공용 run 자원 함수 (run-scheduled-job · run-listener-tests 공유, 3a spec §4.2).

run-scheduled-job/cli.py 에서 옮겨 왔다(REQ-238a) — 2차 selftest 가 `cli.<name>` 으로 참조하므로 run-scheduled-job 은 같은 이름으로 재노출한다.
  · 오버라이드 jar 빌드: find_javac, javac_major, detect_java_release, build_override (OverrideBuildError)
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
from .startup_probe import manifest_is_boot_loader, find_app_jar, append_registry

OVERRIDE_SOURCES = ("BbtgOverrideConfig.java", "NoopTaskScheduler.java", "InvokeRunner.java", "QuartzTriggerRunner.java")
OVERRIDE_TEMPLATES = Path(__file__).resolve().parent.parent / "generate-scheduled-tests" / "templates" / "override" / "io" / "bbtg" / "override"
MIN_RELEASE = 17                                  # Spring Framework 6 / Boot 3 전제 (부록 A.1 지원 범위)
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
    """SUT 대상 Java 버전(pom `java.version`/`maven.compiler.release|target`, Gradle toolchain/release/sourceCompatibility). 못 찾으면 17."""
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


def build_override(project_dir: Path, build: str, release: int, javac: str = "javac") -> Path:
    """템플릿 override 소스 → docker/bbtg-override/override.jar (REQ-118). jar 를 풀어 BOOT-INF/lib/*.jar + BOOT-INF/classes 를 classpath 로 쓴다.
    Quartz(`quartz-<버전>.jar`)가 BOOT-INF/lib 에 없으면 QuartzTriggerRunner 는 소스 복사·컴파일에서 뺀다."""
    project_dir = Path(project_dir)
    jar = find_app_jar(project_dir)
    if jar is None:
        raise OverrideBuildError("빌드 산출물 jar 없음(target/*.jar 또는 build/libs/*.jar) — 먼저 패키징하세요 (%s)" % " ".join(package_command(build)))
    ok, why = manifest_is_boot_loader(jar)
    if not ok:
        raise OverrideBuildError("%s 는 Boot 로더 레이아웃이 아님(%s) — 주입 경로 불가, 프로퍼티 경로만 생성하세요" % (jar.name, why))
    work = Path(tempfile.mkdtemp(prefix="bbtg-override-"))
    try:
        return _build_override_in(project_dir, jar, work, release, javac)
    except zipfile.BadZipFile as exc:
        raise OverrideBuildError("%s 를 jar(zip)로 읽을 수 없습니다 (%s) — 다시 패키징하세요" % (jar.name, exc))
    except subprocess.TimeoutExpired:
        raise OverrideBuildError("javac 가 600초 안에 끝나지 않았습니다 (%s)" % javac)
    except OSError as exc:
        raise OverrideBuildError("javac 실행 또는 파일 처리 실패 (%s): %s" % (javac, exc))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _build_override_in(project_dir: Path, jar: Path, work: Path, release: int, javac: str) -> Path:
    """build_override 본체 — 예외 변환·임시 디렉터리 정리는 호출자가 맡는다."""
    with zipfile.ZipFile(jar) as z:
        members = [n for n in z.namelist() if n.startswith("BOOT-INF/")]
        z.extractall(work / "app", members)
    libs = sorted((work / "app" / "BOOT-INF" / "lib").glob("*.jar"))
    cp = [str(p) for p in libs] + [str(work / "app" / "BOOT-INF" / "classes")]
    has_quartz = any(re.fullmatch(r"quartz-\d[\w.\-]*\.jar", p.name) for p in libs)   # quartz-<버전>.jar 만 (starter·quartz-jobs 제외)
    src_dir = project_dir / "docker" / "bbtg-override" / "src" / "io" / "bbtg" / "override"
    src_dir.mkdir(parents=True, exist_ok=True)
    wanted = [n for n in OVERRIDE_SOURCES if has_quartz or n != "QuartzTriggerRunner.java"]
    for stale in src_dir.glob("*.java"):                                       # 이전 빌드의 묵은 소스(예: Quartz 제거 후 QuartzTriggerRunner)
        if stale.name not in wanted:
            stale.unlink()
    sources = []
    for name in wanted:
        shutil.copy2(OVERRIDE_TEMPLATES / name, src_dir / name)
        sources.append(str(src_dir / name))
    classes = work / "classes"
    classes.mkdir()
    argfile = work / "javac.args"                                              # classpath 가 길어 @argfile 로 넘긴다
    argfile.write_text("\n".join(['"%s"' % a.replace("\\", "\\\\") for a in ["-cp", os.pathsep.join(cp)]]) + "\n", encoding="utf-8")
    cmd = [javac, "--release", str(release), "-encoding", "UTF-8", "@" + str(argfile), "-d", str(classes)] + sources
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
    """`docker compose … exec -T db mysql -u… -p…` (호스트 mysql 클라이언트 의존 0; MariaDB 11 은 `mariadb` 클라이언트)."""
    client = "mariadb" if dialect == "mariadb" else "mysql"
    return list(base_cmd) + ["exec", "-T", "db", client, "-u" + user] + (["-p" + password] if password else [])


def _mysql(mysql_cmd: list, sql: str, cwd: Path, timeout: int = 120):
    return subprocess.run(list(mysql_cmd) + ["-N", "-B", "-e", sql], cwd=str(cwd), capture_output=True, text=True, timeout=timeout)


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
            cleaned = subprocess.run(list(mysql_cmd) + ["-e", "DROP DATABASE IF EXISTS %s" % name], cwd=str(cwd), capture_output=True,
                                     text=True, timeout=120).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            cleaned = False
        if cleaned:
            append_registry(registry, "-" + name)
    return ok, msg


def _schema_precheck_loop(mysql_cmd: list, name: str, cwd: Path, wait_seconds: int):
    deadline = time.time() + wait_seconds
    while True:
        p = subprocess.run(list(mysql_cmd) + ["-e", "CREATE DATABASE %s; DROP DATABASE %s" % (name, name)], cwd=str(cwd), capture_output=True, text=True, timeout=120)
        err = (p.stderr or p.stdout or "").strip()
        if p.returncode == 0:
            return True, ""
        if _CONNECT_ERR_RX.search(err) and time.time() < deadline:
            time.sleep(2)
            continue
        if "database exists" in err.lower():                          # 이전 중단이 남긴 precheck 스키마 — 지우고 다시 시도
            subprocess.run(list(mysql_cmd) + ["-e", "DROP DATABASE IF EXISTS %s" % name], cwd=str(cwd), capture_output=True, text=True, timeout=120)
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
