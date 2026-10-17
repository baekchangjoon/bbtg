#!/usr/bin/env python3
"""스케줄 SUT 기동 프로브 (spec §2.3, REQ-117·126).

`run-scheduled-job --probe-startup` 이 호출하는 공용 모듈이다. 이미 생성된 compose 파일(`scheduled`,
`scheduled-inject`, `db` 서비스)로 다음을 실측한다.

  ① 빈 `/bbtg` 로 `scheduled-inject` 가 기동(`Started … in N seconds`)하는가 — loader.path/PropertiesLauncher 구성 실증
  ② 원래 entrypoint(`scheduled`)의 기동 시간과 `docker stop` 정상 종료
  ③ 앱 사용자가 새 스키마에 접속 가능한가(GRANT)
  ④ ShedLock lock-held 실측은 override.jar 와 락 이름이 필요하므로 여기서는 항상 null (run-scheduled-job 단계에서 채운다)

만든 컨테이너·네트워크·볼륨·이미지는 고유 project 이름으로 표식하고 `finally` 에서 제거한다.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

LOADER_PATH = "/bbtg,BOOT-INF/classes,BOOT-INF/lib"
BOOT_LOADER_MAINS = ("JarLauncher", "PropertiesLauncher", "WarLauncher")
_STARTED_RX = re.compile(r"Started \S+ in ([0-9.]+) seconds")


class ProbeError(Exception):
    """프로브 전제 미충족 또는 실측 실패 (호출자는 exit 3 으로 처리)."""


def recommended_allowance(startup_seconds: float, parallelism: int = 1) -> int:
    """REQ-117: ceil(startup × 2 × (1 + 병렬도/4)) 를 [10, 120] 으로 자른다."""
    raw = math.ceil(round(float(startup_seconds) * 2 * (1 + parallelism / 4.0), 6))
    return max(10, min(120, raw))


def parse_started_seconds(log_text: str):
    """Spring Boot 'Started App in N seconds' 로그에서 기동 시간(초)을 읽는다. 없으면 None."""
    m = _STARTED_RX.search(log_text or "")
    return float(m.group(1)) if m else None


def manifest_is_boot_loader(jar_path) -> tuple:
    """jar 가 Boot 로더 레이아웃인지 MANIFEST 로 판정 → (ok, 사유). 신·구 로더 패키지를 모두 인정한다."""
    try:
        with zipfile.ZipFile(jar_path) as zf:
            names = zf.namelist()
            manifest = zf.read("META-INF/MANIFEST.MF").decode("utf-8", "replace") if "META-INF/MANIFEST.MF" in names else ""
    except (OSError, zipfile.BadZipFile) as exc:
        return False, "jar 를 읽을 수 없음: %s" % exc
    main = re.search(r"^Main-Class:\s*(\S+)", manifest, re.M)
    if not main or main.group(1).split(".")[-1] not in BOOT_LOADER_MAINS or "org.springframework.boot.loader" not in main.group(1):
        return False, "Main-Class 가 Boot 로더가 아님: %s" % (main.group(1) if main else "없음")
    if not re.search(r"^Start-Class:\s*\S+", manifest, re.M):
        return False, "Start-Class 없음"
    if not any(n.startswith("BOOT-INF/classes/") for n in names) or not any(n.startswith("BOOT-INF/lib/") for n in names):
        return False, "BOOT-INF/classes·lib 없음"
    return True, "ok"


def find_app_jar(project_root):
    """target/ 또는 build/libs/ 의 실행 가능 jar(.original·-plain 제외)를 찾는다. 없으면 None."""
    for sub in ("target", "build/libs"):
        jars = sorted(j for j in (Path(project_root) / sub).glob("*.jar")
                      if not j.name.endswith(("-plain.jar", "-sources.jar", "-javadoc.jar")))
        if jars:
            return jars[-1]
    return None


def _run(cmd, input_text=None, timeout=300):
    return subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout)


def probe_startup(project_root, compose_file, parallelism: int = 1, inject_service: str = "scheduled-inject",
                  timeout: int = 180, docker_cmd: str = "docker", service: str = "scheduled",
                  output_path=None) -> dict:
    """compose 파일로 ①②③ 을 실측해 7필드 dict 를 돌려준다 (output_path 가 있으면 JSON 으로도 쓴다).

    반환: injection_ok, startup_seconds, recommended_allowance_seconds, loader_path, launcher_class, grant_ok,
    shedlock_lock_held_ok(항상 None). 비-Boot jar 레이아웃이면 injection_ok=False + error 를 담아 정상 반환(exit 0 규칙),
    Boot 레이아웃인데 기동 실패·전제 미충족이면 ProbeError(호출자 exit 3) — 기동 실패 시에는 output_path 에 error 도 기록한다.
    compose 의 db 서비스는 MySQL/MariaDB 이고 `<compose 디렉터리>/init-db/*.sql` 이 스키마 DDL 이라고 가정한다.
    호스트 포트 충돌을 피하려고 override 파일로 db·wiremock 의 ports 를 비운다.
    """
    project_root, compose_file = Path(project_root), Path(compose_file)
    result = {"injection_ok": False, "startup_seconds": None, "recommended_allowance_seconds": None,
              "loader_path": LOADER_PATH, "launcher_class": None, "grant_ok": False, "shedlock_lock_held_ok": None}

    def _write(extra=None):
        data = dict(result)
        data.update(extra or {})
        if output_path:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            Path(output_path).write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
        return data

    jar = find_app_jar(project_root)
    if jar is None:
        raise ProbeError("빌드 산출물 jar 없음(target/ 또는 build/libs/) — 먼저 패키징하세요(예: mvn -q -DskipTests package)")
    boot_ok, why = manifest_is_boot_loader(jar)
    if not boot_ok:
        return _write({"error": why})

    compose_dir = compose_file.parent
    compose_project = "bbtgprobe%s" % uuid.uuid4().hex[:8]
    override_dir = Path(tempfile.mkdtemp(prefix="bbtg-probe-"))
    override = override_dir / "ports-off.yml"
    override.write_text("services:\n  db:\n    ports: !reset []\n  wiremock:\n    ports: !reset []\n", encoding="utf-8")
    base_cmd = [docker_cmd, "compose", "-f", str(compose_file), "-f", str(override), "--project-directory", str(compose_dir),
                "-p", compose_project, "--profile", "scheduled"]
    names = ["%s-inject" % compose_project, "%s-main" % compose_project]

    def compose(*args, input_text=None, timeout_s=300):
        return _run(base_cmd + list(args), input_text=input_text, timeout=timeout_s)

    def wait_started(name):
        deadline, last = time.time() + timeout, ""
        while time.time() < deadline:
            logs = _run([docker_cmd, "logs", name], timeout=30)
            last = logs.stdout + logs.stderr
            seconds = parse_started_seconds(last)
            if seconds is not None:
                return seconds, last
            state = _run([docker_cmd, "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name], timeout=30).stdout.split()
            if state and state[0] == "exited":
                return (0.0 if state[1] == "0" else None), last
            time.sleep(1)
        return None, last

    extra, failure = None, None
    try:
        cfg = compose("config", "--format", "json")
        if cfg.returncode != 0:
            # override 의 `ports: !reset []` 는 docker compose >= 2.24 가 필요하다 — 버전 문제면 stderr 에 드러난다
            raise ProbeError("compose config 실패(docker compose >= 2.24 필요): %s" % cfg.stderr[-300:])
        services = json.loads(cfg.stdout).get("services", {})
        for needed in ("db", service, inject_service):
            if needed not in services:
                raise ProbeError("compose 에 서비스 %s 없음" % needed)
        env = services[service].get("environment") or {}
        url_m = re.match(r"jdbc:(\w+)://[^/]+/(\w+)", env.get("SPRING_DATASOURCE_URL", ""))
        if not url_m:
            raise ProbeError("%s 서비스에 SPRING_DATASOURCE_URL 없음" % service)
        db_type, db_name = url_m.group(1), url_m.group(2)
        user, password = env.get("SPRING_DATASOURCE_USERNAME", ""), env.get("SPRING_DATASOURCE_PASSWORD", "")
        if not re.fullmatch(r"[\w.@-]+", user):
            raise ValueError("DB 사용자명에 허용되지 않는 문자가 있음(허용: 영숫자 _ . @ -): %r" % user)
        root_pw = (services["db"].get("environment") or {}).get("MYSQL_ROOT_PASSWORD", "root_pass")
        probe_db = "%s_probe" % db_name
        tz_param = "timezone=UTC" if db_type == "mariadb" else "connectionTimeZone=UTC"
        app_args = ["--spring.datasource.url=jdbc:%s://db:3306/%s?%s" % (db_type, probe_db, tz_param),
                    "--spring.quartz.auto-startup=false", "--spring.batch.job.enabled=false"]
        mysql_root = ["exec", "-T", "db", "mysql", "-uroot", "-p" + root_pw]

        built = compose("build", service, inject_service, timeout_s=900)
        if built.returncode != 0:
            raise ProbeError("이미지 빌드 실패: %s" % built.stderr[-400:])
        up = compose("up", "-d", "--wait", "--wait-timeout", "180", "db")
        if up.returncode != 0:
            raise ProbeError("db 기동 실패: %s" % up.stderr[-400:])
        sql = "CREATE DATABASE IF NOT EXISTS `%s`; GRANT ALL ON `%s`.* TO '%s'@'%%';" % (probe_db, probe_db, user)
        if compose(*mysql_root, "-e", sql).returncode != 0:
            raise ProbeError("프로브 스키마 생성/GRANT 실패")
        for sql_file in sorted((compose_dir / "init-db").glob("*.sql")):
            applied = compose(*mysql_root, probe_db, input_text=sql_file.read_text(encoding="utf-8"))
            if applied.returncode != 0:
                raise ProbeError("DDL 적용 실패(%s): %s" % (sql_file.name, applied.stderr[-300:]))

        # ③ GRANT 유효성
        result["grant_ok"] = compose("exec", "-T", "db", "mysql", "-u" + user, "-p" + password, probe_db, "-e", "SELECT 1").returncode == 0

        # ① 빈 /bbtg 로 scheduled-inject 기동
        entrypoint = services[inject_service].get("entrypoint") or []
        result["launcher_class"] = entrypoint[-1] if entrypoint else None
        compose("run", "-d", "--name", names[0], inject_service, *app_args)
        seconds, log_tail = wait_started(names[0])
        result["injection_ok"] = seconds is not None
        _run([docker_cmd, "stop", "-t", "10", names[0]], timeout=60)
        if not result["injection_ok"]:
            msg = "%s 기동 실패(loader.path/PropertiesLauncher 구성 확인): %s" % (inject_service, log_tail[-300:])
            _write({"error": msg})
            raise ProbeError(msg)

        # ② 원래 entrypoint 기동 시간과 정상 종료
        compose("run", "-d", "--name", names[1], service, *app_args)
        seconds, log_tail = wait_started(names[1])
        if seconds is None:
            msg = "%s 기동 시간 측정 실패: %s" % (service, log_tail[-300:])
            _write({"error": msg})
            raise ProbeError(msg)
        result["startup_seconds"] = seconds
        result["recommended_allowance_seconds"] = recommended_allowance(seconds, parallelism)
        stopped = _run([docker_cmd, "stop", "-t", "10", names[1]], timeout=60)
        still = _run([docker_cmd, "inspect", "-f", "{{.State.Running}}", names[1]], timeout=30).stdout.strip()
        extra = {"warning": "docker stop 10초 내 정상 종료 확인 실패"} if (stopped.returncode != 0 or still == "true") else None
    except BaseException as exc:                     # 정리 후 결과를 기록하고 다시 던진다
        failure = exc
    finally:
        try:
            for name in names:
                _run([docker_cmd, "rm", "-f", name], timeout=60)
            compose("down", "-v", "--remove-orphans", "--rmi", "local", timeout_s=300)
        except OSError as exc:                       # docker 바이너리 없음 등 — 원래 예외를 가리지 않는다
            result["teardown_error"] = "정리 실패(%s) — project %s 를 수동 확인하세요" % (exc, compose_project)
        for leftover in override_dir.glob("*"):
            leftover.unlink()
        override_dir.rmdir()
    if failure is not None:
        _write({"error": result.get("error") or str(failure)})
        raise failure
    return _write(extra)
