#!/usr/bin/env python3
"""스케줄 SUT 기동 프로브 (spec §2.3, REQ-117·126).

`run-scheduled-job --probe-startup` 이 호출하는 공용 모듈이다. 이미 생성된 compose 파일(`scheduled`,
`scheduled-inject`, `db` 서비스)로 다음을 실측한다.

  ① `scheduled-inject` 가 override.jar 로 기동해 `--bbtg.invoke.target=none --bbtg.invoke.exit=true` 를 exit 0 으로 끝내는가
  ② 원래 entrypoint(`scheduled`)의 기동 시간과 `docker stop` 정상 종료
  ③ 앱 사용자가 새 스키마에 접속 가능한가(GRANT)
  ④ ShedLock 이 있고 대상(FQN#method)이 주어지면 선점 행 → 주입 호출 → locked_at 불변 (없으면 null)

만든 컨테이너·네트워크·볼륨·이미지는 고유 project 이름(+ run_id 가 있으면 `bbtg.run` 라벨)으로 표식하고 `finally` 에서 제거한다.
run-scheduled-job `--probe-startup` 이 이 함수를 호출·확장(레지스트리·라벨·④·redact)한다 — 실행기 안에 프로브를 다시 구현하지 않는다.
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

from .secret_argv import SecretArgv, run_env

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


def find_app_jar(project_root, module=None, artifact_dir=None):
    """실행 가능 jar 중 가장 최근에 수정된 1개(-plain·-sources·-javadoc·original-*(shade 원본) 제외). 없으면 None.

    module·artifact_dir 둘 다 None 이면 `target/`(Maven) → `build/libs/`(Gradle) (4c 와 바이트 불변).
    artifact_dir(프로젝트 루트 기준 상대 또는 절대 — 빌드 어댑터의 산출물 디렉터리)이 있으면 그 디렉터리만,
    아니면 module(source_layout.Module)의 `<module root>/target`·`<module root>/build/libs` 만 본다(루트 target/ 은 보지 않는다 — 4d R-F5)."""
    root = Path(project_root)
    if artifact_dir is not None:
        dirs = [Path(artifact_dir) if Path(artifact_dir).is_absolute() else root / artifact_dir]
    else:
        base = module.root(root) if module is not None else root
        dirs = [base / "target", base / "build" / "libs"]
    for directory in dirs:
        jars = [j for j in directory.glob("*.jar")
                if not j.name.endswith(("-plain.jar", "-sources.jar", "-javadoc.jar")) and not j.name.startswith("original-")]
        if jars:
            return max(jars, key=lambda j: (j.stat().st_mtime, j.name))
    return None


def _run(cmd, input_text=None, timeout=300, env=None):
    """env: 이 실행에만 더할 비밀 env(MYSQL_PWD) — 비밀번호는 argv 에 싣지 않는다 (4c Ruling T12-c). cmd 가 SecretArgv 이면 그 env 도 쓴다."""
    import os
    return subprocess.run(cmd, input=input_text, capture_output=True, text=True, timeout=timeout,
                          env={**os.environ, **env} if env else run_env(cmd))


def append_registry(registry_path, line: str) -> None:
    """스키마 레지스트리(append-only, `+name`/`-name`)에 한 줄을 쓴다. Java `TestSchema.registry` 와 같은 POSIX 레코드 락
    (`FileChannel.lock` ↔ `fcntl.lockf`)으로 직렬화해 포크된 JVM 과 동시에 써도 줄이 찢어지지 않는다 (REQ-131)."""
    if not registry_path:
        return
    import fcntl
    path = Path(registry_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fcntl.lockf(fh, fcntl.LOCK_EX)
        try:
            fh.write(line + "\n")
            fh.flush()
        finally:
            fcntl.lockf(fh, fcntl.LOCK_UN)


INFRA_DDL_MARKERS = ("shedlock", "quartz", "spring-batch", "dbscheduler")


def is_infra_ddl(file_name: str) -> bool:
    """앱 마이그레이션이 만들지 않는 인프라 DDL(ShedLock·QRTZ_*·Spring Batch 메타)인가 — **파일 이름만** 본다(상위 디렉터리 이름 무관).
    Java TestSchema.isInfraDdl 과 같은 규칙."""
    return any(marker in file_name for marker in INFRA_DDL_MARKERS)


def _ddl_files(project_root: Path, compose_dir: Path, ddl_files, ddl_strategy: str) -> list:
    """프로브 스키마에 적용할 DDL 파일. ddl_files(prepare-test-env isolation.db_per_test.ddl_files, 프로젝트 기준 경로)가 있으면
    그 순서대로(app_migration 전략이면 인프라 shedlock·quartz·spring-batch 파일만), 없으면 `<compose 디렉터리>/init-db/*.sql` 전부."""
    if ddl_files:
        files = [Path(f) if Path(f).is_absolute() else project_root / f for f in ddl_files]
        if ddl_strategy == "app_migration":
            files = [f for f in files if is_infra_ddl(f.name)]
        return files
    return sorted((compose_dir / "init-db").glob("*.sql"))


def probe_startup(project_root, compose_file, parallelism: int = 1, inject_service: str = "scheduled-inject",
                  timeout: int = 180, docker_cmd: str = "docker", service: str = "scheduled",
                  output_path=None, run_id=None, registry_path=None, shedlock_target=None, shedlock_lock_name=None,
                  ddl_files=None, ddl_strategy: str = "files", module=None, artifact_dir=None,
                  package_hint=None) -> dict:
    """compose 파일로 ①②③④ 를 실측해 7필드 dict 를 돌려준다 (output_path 가 있으면 JSON 으로도 쓴다).

    반환: injection_ok, startup_seconds, recommended_allowance_seconds, loader_path, launcher_class, grant_ok,
    shedlock_lock_held_ok. 비-Boot jar 레이아웃(shaded 등)이면 ①④ 와 override.jar·scheduled-inject 요구를 건너뛰고 ②③ 만 실측해
    injection_ok=False + error(비-Boot 사유) + startup_seconds·recommended_allowance_seconds 를 담아 정상 반환한다(exit 0 규칙 — 프로퍼티 경로
    전용 흐름에도 allowance 근거가 필요). 기동 실패·전제 미충족이면 ProbeError(호출자 exit 3) — 실패 시에도 output_path 에 error 를 기록한다.
      ① `scheduled-inject` 를 `--bbtg.invoke.target=none --bbtg.invoke.exit=true` 로 실행 → exit 0 + `BBTG_INVOKE target=none result=OK`
         (= loader.path·spring.main.sources·System.exit 경로 정상; `<compose 디렉터리>/bbtg-override/override.jar` 필요)
      ② 원래 entrypoint(`scheduled`) 기동 시간(`Started … in N seconds`)과 `docker stop -t 10` 정상 종료
      ③ 앱 사용자가 프로브 스키마에 접속 가능(GRANT)
      ④ shedlock_target(FQN#method) 이 주어지고 init-db/02-shedlock.sql 이 있으면 선점 행 → 주입 호출 → locked_at 불변,
         대조로 락 만료 → 같은 호출 → locked_at 갱신까지 확인 (락 이름·ShedLock 활성 실증; 조건 미충족이면 None)
    compose 의 db 서비스는 MySQL/MariaDB 라고 가정한다. 호스트 포트 충돌을 피하려고 override 파일로 db·wiremock 의 ports 를 비운다.
    run_id 가 있으면 컨테이너를 `bbtg-<run>-probe*` 이름과 `--label bbtg.run=<run>` 으로 띄우고, registry_path 가 있으면
    프로브 스키마를 CREATE 전에 `+<base>_probe`, DROP 후 `-<base>_probe` 로 기록한다. 기록하는 오류 문자열은 redact_text 를 거친다.
    """
    from .coverage_tools import redact_text
    project_root, compose_file = Path(project_root), Path(compose_file)
    result = {"injection_ok": False, "startup_seconds": None, "recommended_allowance_seconds": None,
              "loader_path": LOADER_PATH, "launcher_class": None, "grant_ok": False, "shedlock_lock_held_ok": None}

    def _write(extra=None):
        data = dict(result)
        data.update(extra or {})
        for key in ("error", "warning", "teardown_error", "log_tail", "shedlock_detail"):
            if isinstance(data.get(key), str):
                data[key] = redact_text(data[key])
        if output_path:
            Path(output_path).parent.mkdir(parents=True, exist_ok=True)
            Path(output_path).write_text(json.dumps(data, ensure_ascii=False) + "\n", encoding="utf-8")
        return data

    jar = find_app_jar(project_root, module=module, artifact_dir=artifact_dir)     # 4d: 둘 다 None 이면 4c 와 같다 (R-F5)
    if jar is None:
        raise ProbeError("빌드 산출물 jar 없음(%s) — 먼저 패키징하세요%s" % (artifact_dir or "target/ 또는 build/libs/",
                                                                     "(%s)" % package_hint if package_hint else ""))   # 4d: 명령은 빌드 어댑터 argv (R-F5)
    inject, not_boot_reason = manifest_is_boot_loader(jar)          # 비-Boot 면 주입 불가 — ②③ 만 실측한다

    compose_dir = compose_file.parent
    compose_project = "bbtgprobe%s" % uuid.uuid4().hex[:8]
    override_dir = Path(tempfile.mkdtemp(prefix="bbtg-probe-"))
    override = override_dir / "ports-off.yml"
    override.write_text("services:\n  db:\n    ports: !reset []\n  wiremock:\n    ports: !reset []\n", encoding="utf-8")
    base_cmd = [docker_cmd, "compose", "-f", str(compose_file), "-f", str(override), "--project-directory", str(compose_dir),
                "-p", compose_project, "--profile", "scheduled"]
    prefix = ("bbtg-%s-" % run_id) if run_id else ("%s-" % compose_project)
    names = [prefix + "probe", prefix + "probe2", prefix + "probe4", prefix + "probe4c"]
    label = ["--label", "bbtg.run=%s" % run_id] if run_id else []

    def compose(*args, input_text=None, timeout_s=300, env=None):
        if env is None:                                  # selftest 가 _run 을 (cmd, input_text, timeout) 가짜로 바꾼다 — 비밀 env 가 없으면 그 서명 그대로
            return _run(base_cmd + list(args), input_text=input_text, timeout=timeout_s)
        return _run(base_cmd + list(args), input_text=input_text, timeout=timeout_s, env=env)

    def root_sql(*args, input_text=None, timeout_s=300):
        """관리자(root) mysql — 비밀번호는 `-e MYSQL_PWD` 이름만 argv, 값은 env."""
        root = state["mysql_root"]
        return compose(*root, *args, input_text=input_text, timeout_s=timeout_s, env=root.env)

    def wait_started(name):
        deadline, last = time.time() + timeout, ""
        while time.time() < deadline:
            logs = _run([docker_cmd, "logs", name], timeout=30)
            last = logs.stdout + logs.stderr
            seconds = parse_started_seconds(last)
            if seconds is not None:
                return seconds, last
            st = _run([docker_cmd, "inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", name], timeout=30).stdout.split()
            if st and st[0] == "exited":
                return (0.0 if st[1] == "0" else None), last
            time.sleep(1)
        return None, last

    extra, failure = None, None
    state = {"reserved": False, "mysql_root": None, "probe_db": None, "error_extra": None}
    try:
        cfg = compose("config", "--format", "json")
        if cfg.returncode != 0:
            # override 의 `ports: !reset []` 는 docker compose >= 2.24 가 필요하다 — 버전 문제면 stderr 에 드러난다
            raise ProbeError("compose config 실패(docker compose >= 2.24 필요): %s" % cfg.stderr[-300:])
        services = json.loads(cfg.stdout).get("services", {})
        for needed in ("db", service) + ((inject_service,) if inject else ()):
            if needed not in services:
                raise ProbeError("compose 에 서비스 %s 없음" % needed)
        override_jar = compose_dir / "bbtg-override" / "override.jar"
        if inject and not override_jar.is_file():
            raise ProbeError("%s 없음 — 먼저 run-scheduled-job --build-override 로 오버라이드 jar 를 만드세요" % override_jar)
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
        client = "mariadb" if db_type == "mariadb" else "mysql"          # MariaDB 11 이미지는 mariadb 클라이언트
        mysql_root = SecretArgv(["exec", "-T", "-e", "MYSQL_PWD", "db", client, "-uroot"], {"MYSQL_PWD": root_pw})   # 비밀번호는 env 로만 (T12-c)
        inject_args = ["--spring.main.sources=io.bbtg.override.BbtgOverrideConfig", "--bbtg.invoke.exit=true"]

        built = compose("build", service, *([inject_service] if inject else []), timeout_s=900)
        if built.returncode != 0:
            raise ProbeError("이미지 빌드 실패: %s" % built.stderr[-400:])
        up = compose("up", "-d", "--wait", "--wait-timeout", "180", "db")
        if up.returncode != 0:
            raise ProbeError("db 기동 실패: %s" % up.stderr[-400:])
        state.update(mysql_root=mysql_root, probe_db=probe_db)
        append_registry(registry_path, "+" + probe_db)              # CREATE 보다 먼저 — 중단 창 없음 (REQ-130a 와 같은 규칙)
        state["reserved"] = True
        sql = "CREATE DATABASE IF NOT EXISTS `%s`; GRANT ALL ON `%s`.* TO '%s'@'%%';" % (probe_db, probe_db, user)
        if root_sql("-e", sql).returncode != 0:
            raise ProbeError("프로브 스키마 생성/GRANT 실패")
        for sql_file in _ddl_files(project_root, compose_dir, ddl_files, ddl_strategy):
            if not sql_file.is_file():
                raise ProbeError("DDL 파일 없음: %s" % sql_file)
            applied = root_sql(probe_db, input_text=sql_file.read_text(encoding="utf-8"))
            if applied.returncode != 0:
                raise ProbeError("DDL 적용 실패(%s): %s" % (sql_file.name, applied.stderr[-300:]))

        # ③ GRANT 유효성
        result["grant_ok"] = compose("exec", "-T", "-e", "MYSQL_PWD", "db", client, "-u" + user, probe_db, "-e", "SELECT 1",
                                     env={"MYSQL_PWD": password}).returncode == 0

        # ① scheduled-inject 가 override 로 기동 → target=none 호출 → System.exit(0) (비-Boot 는 생략)
        if inject:
            entrypoint = services[inject_service].get("entrypoint") or []
            result["launcher_class"] = entrypoint[-1] if entrypoint else None
            first = compose("run", "--rm", "--name", names[0], *label, inject_service, *inject_args, "--bbtg.invoke.target=none", *app_args,
                            timeout_s=timeout + 60)
            out1 = (first.stdout or "") + (first.stderr or "")
            if not re.search(r"BBTG_INVOKE target=none result=OK", out1):
                state["error_extra"] = {"error": "BBTG_INVOKE 미출력", "log_tail": out1[-800:]}
                raise ProbeError("BBTG_INVOKE 미출력 — %s 가 override 로 기동·호출하지 못함(loader.path/PropertiesLauncher/override.jar 확인): %s"
                                 % (inject_service, out1[-300:]))
            if first.returncode != 0:
                state["error_extra"] = {"error": "%s exit %d (BBTG_INVOKE 는 출력됨 — System.exit 경로 확인)" % (inject_service, first.returncode),
                                        "log_tail": out1[-800:]}
                raise ProbeError(state["error_extra"]["error"])
            result["injection_ok"] = True

        # ② 원래 entrypoint 기동 시간과 정상 종료
        compose("run", "-d", "--name", names[1], *label, service, *app_args)
        seconds, log_tail = wait_started(names[1])
        if seconds is None:
            raise ProbeError("%s 기동 시간 측정 실패: %s" % (service, log_tail[-300:]))
        result["startup_seconds"] = seconds
        result["recommended_allowance_seconds"] = recommended_allowance(seconds, parallelism)
        stopped = _run([docker_cmd, "stop", "-t", "10", names[1]], timeout=60)
        still = _run([docker_cmd, "inspect", "-f", "{{.State.Running}}", names[1]], timeout=30).stdout.strip()
        extra = {"warning": "docker stop 10초 내 정상 종료 확인 실패"} if (stopped.returncode != 0 or still == "true") else None
        if not inject:
            extra = dict(extra or {}, error=not_boot_reason)          # 주입 불가 사유 (프로퍼티 경로 전용)

        # ④ ShedLock lockHeld 실측 (선점 행 → 주입 호출 → locked_at 불변)
        if inject and shedlock_target and (compose_dir / "init-db" / "02-shedlock.sql").is_file():
            lock = shedlock_lock_name or shedlock_target.split("#")[-1]
            if not re.fullmatch(r"[\w.:\-]+", lock):
                raise ValueError("ShedLock 락 이름에 허용되지 않는 문자가 있음: %r" % lock)
            select = "SELECT locked_at, lock_until FROM shedlock WHERE name = '%s'" % lock
            seeded = root_sql("-N", "-B", probe_db, "-e",
                             "REPLACE INTO shedlock(name, lock_until, locked_at, locked_by) VALUES ('%s', UTC_TIMESTAMP(3) + INTERVAL 10 MINUTE, "
                             "UTC_TIMESTAMP(3), 'bbtg-probe')" % lock)
            before = root_sql("-N", "-B", probe_db, "-e", select)
            invoked = compose("run", "--rm", "--name", names[2], *label, inject_service, *inject_args,
                              "--bbtg.invoke.target=" + shedlock_target, *app_args, timeout_s=timeout + 60)
            after = root_sql("-N", "-B", probe_db, "-e", select)
            invoke_ok = re.search(r"BBTG_INVOKE target=\S+ result=OK", (invoked.stdout or "") + (invoked.stderr or "")) is not None
            held = (seeded.returncode == 0 and before.returncode == 0 and after.returncode == 0
                    and before.stdout.strip() != "" and before.stdout == after.stdout and invoke_ok)
            # 대조: 락을 만료시킨 뒤 같은 호출 → locked_at 이 바뀌어야 한다. 바뀌지 않으면 락 이름 불일치·ShedLock 비활성이라
            # 위의 '불변' 은 공허하다 (호출이 예외로 끝나도 ShedLock 은 획득 시 locked_at 을 갱신한다).
            reset = root_sql("-N", "-B", probe_db, "-e",
                            "UPDATE shedlock SET locked_at = '2000-01-01 00:00:00.000', lock_until = UTC_TIMESTAMP(3) - INTERVAL 1 MINUTE "
                            "WHERE name = '%s'" % lock)
            compose("run", "--rm", "--name", names[3], *label, inject_service, *inject_args,
                    "--bbtg.invoke.target=" + shedlock_target, *app_args, timeout_s=timeout + 60)
            control = root_sql("-N", "-B", probe_db, "-e", select)
            control_ok = reset.returncode == 0 and control.returncode == 0 and control.stdout.strip() != "" \
                and not control.stdout.strip().startswith("2000-01-01")
            result["shedlock_lock_held_ok"] = held and control_ok
            if not result["shedlock_lock_held_ok"]:
                extra = dict(extra or {}, shedlock_detail="seed rc=%s invoke_ok=%s before=%r after=%r control(만료 후 갱신)=%r — %s"
                             % (seeded.returncode, invoke_ok, before.stdout.strip(), after.stdout.strip(), control.stdout.strip(),
                                "락 이름(%s) 불일치 또는 ShedLock 비활성" % lock if held and not control_ok else "선점 중 locked_at 변경 또는 호출 실패"))
    except BaseException as exc:                     # 정리 후 결과를 기록하고 다시 던진다
        failure = exc
    finally:
        try:
            for name in names:
                _run([docker_cmd, "rm", "-f", name], timeout=60)
            dropped = False
            if state["reserved"]:
                dropped = root_sql("-e", "DROP DATABASE IF EXISTS `%s`" % state["probe_db"]).returncode == 0
            down = compose("down", "-v", "--remove-orphans", "--rmi", "local", timeout_s=300)
            if state["reserved"] and (dropped or down.returncode == 0):   # 볼륨째 내려갔으면 스키마도 사라졌다
                append_registry(registry_path, "-" + state["probe_db"])
        except Exception as exc:                     # docker 없음·정리 타임아웃 등 — 원래 예외를 가리지 않는다
            result["teardown_error"] = "정리 실패(%s) — project %s 를 수동 확인하세요" % (exc, compose_project)
        for leftover in override_dir.glob("*"):
            leftover.unlink()
        override_dir.rmdir()
    if failure is not None:
        _write(state["error_extra"] or {"error": str(failure)})
        raise failure
    return _write(extra)
