#!/usr/bin/env python3
"""run-batch-job --probe-forms (spec §9.3 + 구현 단계 정오표) — 비 Boot(F2) 진입점마다 설정 주입이 실제로 먹는지 프로브 전용 스키마·계정으로 확인한다.

1) 프로브 스키마·계정 bbtg_probe_<run12>_<nonce> — 이름을 정리 레지스트리에 먼저 기록한 뒤 생성 + init DDL
2) 진입점마다 샌드박스 batch 서비스로 1회 실행(-D 는 프로브 스키마·계정, 외부 base URL 은 /t/PROBE-<nonce>-<n>; 값은 run-batch-job 과 같은 허용 문자 검사)
3) BATCH_JOB_EXECUTION_PARAMS 의 bbtg.tid 식별 파라미터 · 종료 코드 · 클래스 로딩 오류 · WireMock /t/<tid>/ 요청 수로 판정 (요청 기록은 지우지 않는다)
   미검증이고 jvm_sysprop override 의 출처가 classpath 파일(property_source·placeholder)이면 같은 파일 overlay 로 한 번 더 프로브한다
   (4b spec §8.3 — local override 앱). 검증되면 entries[<이름>] = {verified: true, via: "overlay_file", via_fallback_from: "jvm_sysprop", …}.
0) 시작 시 정리 레지스트리(probe-resources/*.json)의 남은 자원을 보고한다 — 같은 RUN_ID 잔존은 정리, 다른 RUN_ID 는 경고 + 정리 명령 안내(지우지 않음, exit 영향 없음, 4b §13 후속 3).
4) 모든 경로(성공·실패·Ctrl-C)에서 자기 스키마·계정·overlay·컨테이너만 정리하고, 정리가 끝난 자원만 레지스트리에서 지운다.
결과: .bbtg/artifacts/test-env/forms-probe.json = {"jar_sha256", "resources", "entries"}. 종료 코드: 0 / 1 미검증 / 3 사전 조건 / 4 정리 누수 / 130 중단.
이 모듈은 런타임 lint 대상이다(Boot 로더·패키징 리터럴 금지) — 런타임별 사실은 어댑터에서 얻는다.
"""
from __future__ import annotations

import fcntl
import importlib.util
import json
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import config_sources, forms, source_layout  # noqa: E402
from common_lib.coverage_tools import (  # noqa: E402
    EXIT_LEAK, EXIT_OK, EXIT_PRECHECK, EXIT_TESTS, SECRET_KEY_RX, redact_text, register_secrets, validate_jvm_props)
from common_lib.build_adapters import registry as registry_build  # noqa: E402
from common_lib.build_adapters.base import BuildUnsupported  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import PROBE_JSON, RUNTIME_JSON, ClasspathError, artifact_sha256, scan_project  # noqa: E402  — 경로 상수 정본 (#15)

REGISTRY_DIR = ".bbtg/artifacts/test-env/probe-resources"
CLASS_ERR = re.compile(r"NoClassDefFoundError|ClassNotFoundException")
EXIT_INTERRUPTED = 130
LOG_TAIL = 40
SANDBOX = "bbtg-sandbox"


ONE_SHOT_UNVERIFIED = "override_unverified: one_shot overrides did not take effect"   # spec §8.4 문구 정본
ONE_SHOT_VIAS = ("jvm_sysprop", "env", "overlay_file")       # 1회 실행형은 env override 도 적용한다 (BatchLauncher.launchPlainMain 과 같은 수단)
TABLE_NAME_RX = re.compile(r"[A-Za-z0-9_$]{1,64}\Z")          # batch-map effects 테이블 이름을 SQL 에 싣기 전 검사
PROBE_NAME_RX = re.compile(r"bbtg_probe_[a-z0-9]{0,12}_[a-z0-9]{1,16}\Z")   # probe_names 모양 — 레지스트리 값을 SQL·라벨에 싣기 전 검사
NONCE_RX = re.compile(r"[0-9a-f]{6}\Z")                       # secrets.token_hex(3) — 4a E-6 nonce 6 hex


class ProbeAbort(Exception):
    """사전 조건 미충족 — exit 3(EXIT_PRECHECK), F2 생성 불가."""


def probe_names(run_id: str, nonce: str) -> tuple:
    """같은 RUN_ID 로 겹친 프로브가 서로의 자원을 지우지 않게 nonce 를 붙인다 (G-I4). MySQL 계정 이름 32자 이하."""
    name = "bbtg_probe_%s_%s" % (re.sub(r"[^a-z0-9]", "", run_id.lower())[:12], nonce)
    return name, name


def probe_tid(nonce: str, n: int) -> str:
    return "PROBE-%s-%d" % (nonce, n)


def setup_sql(schema: str, user: str, password: str) -> list:
    return ["CREATE DATABASE `%s`" % schema, "CREATE USER '%s'@'%%' IDENTIFIED BY '%s'" % (user, password),
            "GRANT ALL ON `%s`.* TO '%s'@'%%'" % (schema, user)]


def teardown_sql(schema: str, user: str) -> list:
    return ["DROP DATABASE IF EXISTS `%s`" % schema, "DROP USER IF EXISTS '%s'@'%%'" % user]


class ProbeError(ProbeAbort):
    """프로브 판정 입력(메타 스키마 등)을 해석하지 못함 — ProbeAbort 의 하위 형이라 기존 처리(exit 3)를 그대로 탄다."""


def dialect_sql(schema: str) -> str:
    """프로브 스키마의 BATCH_JOB_EXECUTION_PARAMS 컬럼 목록 (MySQL 은 테이블 이름 대소문자가 환경마다 달라 UPPER 로 맞춘다)."""
    return ("SELECT COLUMN_NAME FROM information_schema.COLUMNS WHERE TABLE_SCHEMA = '%s' AND UPPER(TABLE_NAME) = 'BATCH_JOB_EXECUTION_PARAMS'" % schema)


def meta_dialect(column_names) -> str:
    """컬럼 이름(대소문자 무관)으로 Spring Batch 메타 방언을 정한다: PARAMETER_NAME → batch5, KEY_NAME → batch4, 둘 다 없으면 ProbeError."""
    cols = {str(c).strip().upper() for c in column_names}
    if "PARAMETER_NAME" in cols:
        return "batch5"
    if "KEY_NAME" in cols:
        return "batch4"
    raise ProbeError("batch meta schema unrecognized: %s" % sorted(cols))


def probe_meta_dialect(ops, schema: str) -> str:
    """프로브 스키마에서 방언을 조회한다. 컬럼이 하나도 없으면(메타 테이블 부재) batch5 로 두어 상관 조회가 실패 → 미검증으로 이어진다(기존 동작)."""
    rc, out = ops.mysql(dialect_sql(schema))
    if rc != 0:
        raise ProbeAbort("메타 스키마 방언 조회 실패: %s" % redact_text((out or "")[-300:]))
    cols = [l.strip() for l in (out or "").splitlines() if l.strip() and not l.startswith("mysql:") and l.strip().upper() != "COLUMN_NAME"]
    return meta_dialect(cols) if cols else "batch5"


def params_sql(schema: str, tid: str, dialect: str = "batch5") -> str:
    if dialect == "batch4":
        return ("SELECT COUNT(*) FROM `%s`.BATCH_JOB_EXECUTION_PARAMS WHERE KEY_NAME = 'bbtg.tid' AND STRING_VAL = '%s' "
                "AND IDENTIFYING = 'Y'" % (schema, tid))
    return ("SELECT COUNT(*) FROM `%s`.BATCH_JOB_EXECUTION_PARAMS WHERE PARAMETER_NAME = 'bbtg.tid' AND PARAMETER_VALUE = '%s' "
            "AND IDENTIFYING = 'Y'" % (schema, tid))


def container_url(url: str, schema: str) -> str:
    return re.sub(r"(jdbc:\w+://[^/]+/)[^?]*", lambda m: m.group(1) + schema, url or "", count=1)


def judge(params_count: int, exit_code: int, tid_requests: int, log_text: str, has_base_url: bool) -> dict:
    """상관 행 1건 + 클래스 로딩 오류 없음 + (base URL 이 있으면) /t/<tid>/ 요청이 왔거나 exit 0.
    샌드박스가 원래 외부 주소를 막으므로, base URL 주입이 실패한 호출은 연결 오류 → 비0 exit 로 드러난다(정오표 E-6)."""
    class_error = bool(CLASS_ERR.search(log_text or ""))
    external_ok = (not has_base_url) or tid_requests > 0 or exit_code == 0
    return {"verified": params_count == 1 and not class_error and external_ok, "external_checked": bool(has_base_url and tid_requests > 0),
            "class_error": class_error, "tid_requests": tid_requests}


def is_one_shot(entry: dict) -> bool:
    """4c 1회 실행형 F9 — bbtg.tid 를 받을 채널이 없으므로 스키마 쓰기·WireMock 요청으로 판정한다 (spec §8.4)."""
    return entry.get("kind") == "cron_main" and forms.is_terminating_nonboot(entry)


def write_tables(entry: dict) -> list:
    """effects.tables 중 쓰기(access != read) 테이블 이름. SQL 식별자 모양이 아니면 ProbeAbort (fail closed)."""
    out = []
    for t in (entry.get("effects") or {}).get("tables") or []:
        name, access = str((t or {}).get("name") or ""), str((t or {}).get("access") or "")
        if access == "read":
            continue
        if not TABLE_NAME_RX.match(name):
            raise ProbeAbort("batch-map %s effects 테이블 이름이 식별자 모양이 아닙니다: %r" % (entry.get("name"), name[:80]))
        out.append(name)
    return out


def writes_sql(schema: str, tables: list) -> str:
    """프로브 스키마의 쓰기 테이블 행 수 합 (한 줄 숫자)."""
    return "SELECT " + " + ".join("(SELECT COUNT(*) FROM `%s`.`%s`)" % (schema, t) for t in tables)


def judge_one_shot(writes: int, has_writes: bool, tid_requests: int, has_base_url: bool, log_text: str) -> dict:
    """1회 실행형 판정(spec §8.4): (쓰기 effects 가 있으면) 프로브 스키마 쓰기 ≥ 1 또는 (base URL 이 있으면) /t/<tid>/ 요청 ≥ 1 — effects 종류에 맞는 쪽만 본다.
    클래스 로딩 오류면 False. 미검증이면 reason = ONE_SHOT_UNVERIFIED."""
    class_error = bool(CLASS_ERR.search(log_text or ""))
    seen = ([writes >= 1] if has_writes else []) + ([tid_requests >= 1] if has_base_url else [])
    res = {"verified": (not class_error) and any(seen), "external_checked": bool(has_base_url and tid_requests > 0), "class_error": class_error,
           "tid_requests": tid_requests, "writes": writes}
    if not res["verified"]:
        res["reason"] = ONE_SHOT_UNVERIFIED
    return res


def eligible(maps: list) -> list:
    return [m for m in maps if (m.get("probe") or {}).get("required")
            and all(str(r).startswith("override_unverified:") for r in m.get("generation_reasons") or [])]


def exit_code_for(entries: dict, leaks: list) -> int:
    if leaks:
        return EXIT_LEAK
    return EXIT_OK if entries and all(v.get("verified") for v in entries.values()) else EXIT_TESTS


def sandbox_errors(cfg: dict, service: str = "batch") -> list:
    """compose 모델(`--profile <service> config`)에서 service(기본 batch)가 internal bbtg-sandbox 에만 붙어 있는지 (G-I2) — 아니면 주입이 실패한 프로브가 원래 DB·외부에 닿는다."""
    nets = ((cfg.get("services") or {}).get(service) or {}).get("networks") or {}
    names = sorted(nets) if isinstance(nets, (dict, list)) else []
    if names != [SANDBOX] or ((cfg.get("networks") or {}).get(SANDBOX) or {}).get("internal") is not True:
        return ["%s 서비스가 internal %s 네트워크에만 붙어 있지 않습니다(networks=%s) — prepare-test-env 레시피를 그대로 쓰세요" % (service, SANDBOX, names)]
    return []


def set_batch_entrypoint(text: str, entrypoint: list):
    """compose YAML 원문의 batch 서비스 `entrypoint:` 한 줄을 바꾼다(레시피 형식 render_plain 전제). 그 줄이 없으면 None."""
    m = re.search(r"(?m)^  batch:\n((?:    .*\n|[ \t]*\n)*)", text or "")
    if not m:
        return None
    block, n = re.subn(r"(?m)^    entrypoint:.*$", lambda _m: "    entrypoint: " + _render_plain()._yaml_list(entrypoint), m.group(1), count=1)
    if n != 1:
        return None
    return text[:m.start(1)] + block + text[m.end(1):]


def _runtime(project_dir: Path) -> dict:
    try:
        data = json.loads((Path(project_dir) / RUNTIME_JSON).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _resource_roots(project_dir: Path):
    """overlay 원본 리소스 루트 — runtime.json modules[*].resource_roots(모듈 접두, 4d M-I3·R-18). modules 가 없으면 None(src/main/resources)."""
    return source_layout.runtime_resource_roots(_runtime(project_dir), Path(project_dir))


def _overlay_files(entry: dict, values: dict, project_dir: Path) -> dict:
    """진입점 하나 — 규칙은 config_sources.overlay_files (run-batch-job 과 공용, #9). 원본 없음은 사전 조건 실패."""
    try:
        return config_sources.overlay_files(entry.get("overrides"), values, project_dir, _resource_roots(project_dir))
    except ValueError as exc:
        raise ProbeAbort(str(exc))


class Ops:
    """docker compose·DB 클라이언트(db 컨테이너 안)·WireMock 관리 API 호출 — selftest 는 같은 메서드를 가진 가짜로 바꾼다.
    비밀번호는 argv 에 싣지 않는다(ruling #10): DB 비밀번호는 `exec -e MYSQL_PWD`(이름만)로 넘기고 값은 subprocess env 로, SQL 은 stdin 으로 보낸다."""

    def __init__(self, base: list, cwd: Path, admin_user: str, admin_password: str, wiremock_url: str, db_type: str = "mysql"):
        self.base, self.cwd = list(base), cwd
        self.admin_user, self.admin_password, self.wiremock_url = admin_user, admin_password, wiremock_url.rstrip("/")
        self.client = "mariadb" if db_type == "mariadb" else "mysql"     # mariadb:11 이미지에는 mysql 실행 파일이 없다 (run-listener-tests 와 같은 규칙)

    def compose(self, *args, input_text=None, timeout=900, env=None):
        try:
            p = subprocess.run(self.base + [str(a) for a in args], cwd=str(self.cwd), capture_output=True, text=True, timeout=timeout, input=input_text,
                               env={**os.environ, **env} if env else None)
        except subprocess.TimeoutExpired as exc:                   # 시한 초과 = 실패한 실행(124) — 남은 컨테이너는 라벨 정리가 지운다
            out = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            return 124, out + "\n(timeout %ds)" % timeout
        return p.returncode, (p.stdout or "") + (p.stderr or "")

    def mysql(self, sql, db="", input_text=None, user=None, password=None):
        """user·password 를 주면 그 계정으로(프로브 계정), 아니면 관리자로. SQL(또는 input_text 스크립트)은 stdin 으로 보낸다."""
        cmd = ["exec", "-T", "-e", "MYSQL_PWD", "db", self.client, "-u" + (user or self.admin_user), "-N", "-B"] + ([db] if db else [])
        return self.compose(*cmd, input_text=sql if sql else (input_text or ""), timeout=300,
                            env={"MYSQL_PWD": password if password is not None else self.admin_password})

    def wiremock_count(self, path_prefix):
        """이 프로브 tid 접두의 요청 수만 센다 — 요청 기록 전체를 읽거나 지우지 않는다(다른 실행의 기록 보존, S-I15)."""
        body = json.dumps({"urlPathPattern": re.escape(path_prefix) + ".*"}).encode("utf-8")
        req = urllib.request.Request(self.wiremock_url + "/__admin/requests/count", data=body, method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return int(json.loads(r.read().decode("utf-8") or "{}").get("count", 0))

    def _docker(self, args):
        try:
            p = subprocess.run(["docker"] + list(args), capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return 1, str(exc)
        return p.returncode, p.stdout or ""

    def rm_label(self, selector):
        """라벨 범위 컨테이너를 지우고 같은 라벨을 다시 조회해 남은 id 를 돌려준다(빈 목록 = 정리 확인). 재조회가 실패하면 확인 불가로 남은 것으로 본다."""
        query = ["ps", "-aq", "--filter", "label=%s" % selector]
        _rc, out = self._docker(query)
        ids = out.split() if _rc == 0 else []
        if ids:
            self._docker(["rm", "-f"] + ids)
        rc, out = self._docker(query)
        return out.split() if rc == 0 else ["<docker ps 실패: %s>" % out.strip()[:120]]


def _last_int(out: str) -> int:
    return next((int(l.strip()) for l in reversed((out or "").splitlines()) if l.strip().isdigit()), 0)


def _secret_keys(entry: dict) -> set:
    """role=db_password(또는 role·키 이름이 비밀 패턴)인 override 키 — 키 이름과 무관하게 비밀 (spec E-16)."""
    return {o["key"] for o in entry.get("overrides") or []
            if o.get("key") and (o.get("role") == "db_password" or SECRET_KEY_RX.search(str(o.get("role") or "")) or SECRET_KEY_RX.search(o["key"]))}


def _cleanup_hint(schema: str, user: str, reg: Path, cdir: Path, nonce: str) -> str:
    return ("docker rm -f $(docker ps -aq --filter label=bbtg.probe=%s); mysql> DROP DATABASE IF EXISTS `%s`; DROP USER IF EXISTS '%s'@'%%'; "
            "rm -rf %s/bbtg-overlay/PROBE-%s-*; rm %s" % (schema, schema, user, cdir, nonce, reg))


def _try_lock(path: Path):
    """레지스트리 entry 를 열어 flock(LOCK_EX|LOCK_NB) — 얻으면 fd, 다른 프로브가 쥐고 있으면 None(살아 있음). 열기 실패는 OSError."""
    fd = os.open(str(path), os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def stale_registry(ops, project_dir: Path, cdir: Path, run_id: str) -> dict:
    """정리 레지스트리에 남은 자원(앞선 프로브가 죽어 정리하지 못한 것)을 보고한다 (4b §13 후속 3, Ruling 2026-10-23·4a E-6).
    살아 있는 프로브는 자기 entry 에 flock 을 쥐고 있으므로, LOCK_NB 가 실패한 entry 는 live 로 보고 건드리지도 잔존으로 보고하지도 않는다.
    락을 얻은 entry 만 잔존이다: 같은 RUN_ID → 정리(컨테이너 → 스키마·계정 → PROBE-<nonce>-* overlay, 끝나면 락을 쥔 채 레지스트리 삭제),
    다른 RUN_ID·읽을 수 없는 파일·프로브 이름이 아닌 값·nonce 불일치 → 지우지 않고 경고 + 정리 명령 안내(exit 영향 없음).
    돌려주는 값: {"cleaned": [schema], "reported": [{file, schema, run_id, reason}], "live": [schema 또는 파일 이름], "leaks": [정리 실패]}."""
    out = {"cleaned": [], "reported": [], "live": [], "leaks": []}
    d = project_dir / REGISTRY_DIR
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        try:
            fd = _try_lock(f)
        except OSError as exc:
            out["reported"].append({"file": f.name, "schema": None, "run_id": None, "reason": "열 수 없음: %s" % exc})
            print("⚠️  프로브 정리 레지스트리 %s 를 열 수 없습니다(%s) — 지우지 않습니다" % (f, exc))
            continue
        if fd is None:                                                # 다른 프로브가 지금 쓰는 중 — 자원을 건드리지 않는다 (E-6)
            out["live"].append(f.stem)
            continue
        try:
            _stale_one(ops, f, cdir, run_id, out)
        finally:
            os.close(fd)                                              # 락 해제 (같은 RUN_ID 정리 성공이면 이미 unlink 됨)
    return out


def _stale_one(ops, f: Path, cdir: Path, run_id: str, out: dict) -> None:
    err = ""
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        data, err = None, str(exc)
    ok = isinstance(data, dict)
    schema, user = (str(data.get("schema") or ""), str(data.get("user") or "")) if ok else ("", "")
    suffix = schema.rsplit("_", 1)[-1]
    nonce = str(data.get("nonce") or suffix) if ok else ""
    if not ok or not PROBE_NAME_RX.match(schema) or not PROBE_NAME_RX.match(user) or len(schema) > 32 or not NONCE_RX.match(nonce) or nonce != suffix:
        reason = (("읽을 수 없음: %s" % (err or "JSON 객체가 아님")) if not ok else
                  "프로브 이름·nonce 모양이 아님(schema=%r user=%r nonce=%r)" % (schema[:40], user[:40], nonce[:20]))
        out["reported"].append({"file": f.name, "schema": schema or None, "run_id": data.get("run_id") if ok else None, "reason": reason})
        print("⚠️  프로브 정리 레지스트리 %s — %s. 지우지 않습니다: 내용을 확인하고 남은 자원·파일을 직접 정리하세요" % (f, reason))
        return
    owner = str(data.get("run_id") or "")
    if owner != run_id:
        out["reported"].append({"file": f.name, "schema": schema, "run_id": owner or None, "reason": "other run"})
        print("⚠️  다른 실행(RUN_ID=%s)의 프로브 자원이 남아 있습니다: %s (레지스트리 %s) — 지우지 않습니다(exit 영향 없음). "
              "그 실행이 끝났는지 확인한 뒤 정리하세요: %s" % (owner or "?", schema, f, _cleanup_hint(schema, user, f, cdir, nonce)))
        return
    try:                                                              # 컨테이너 먼저 — 살아 있는 배치가 메타데이터 락을 잡으면 DROP 이 멈춘다 (#2)
        left = ops.rm_label("bbtg.probe=" + schema) or []
    except Exception as exc:                                          # noqa: BLE001 — 정리 하나가 실패해도 나머지를 이어 간다
        left = ["<rm_label 실패: %s>" % exc]
    clean = not left
    for sql in teardown_sql(schema, user):
        try:
            rc, _t = ops.mysql(sql)
        except Exception:                                             # noqa: BLE001
            rc = 1
        clean = clean and rc == 0
    for ov in (sorted((cdir / "bbtg-overlay").glob("PROBE-%s-*" % nonce)) if (cdir / "bbtg-overlay").is_dir() else []):
        shutil.rmtree(ov, ignore_errors=True)
        clean = clean and not ov.exists()
    if clean:
        f.unlink()
        out["cleaned"].append(schema)
        print("  같은 RUN_ID(%s)의 남은 프로브 자원 %s 를 정리했습니다 (레지스트리 %s)" % (run_id, schema, f.name))
    else:
        out["leaks"].append("%s (stale registry %s)" % (schema, f))
        print("⚠️  같은 RUN_ID(%s)의 남은 프로브 자원 %s 정리 실패 — 레지스트리 %s 를 남긴다: %s"
              % (run_id, schema, f, _cleanup_hint(schema, user, f, cdir, nonce)), file=sys.stderr)


def _fallback_files_present(overrides, project_dir: Path) -> bool:
    """overlay 폴백의 원본 파일이 모두 리소스 루트(runtime.json modules, 없으면 src/main/resources)에 있는가 — 없으면 일부 키만 든 overlay 가 원본을 가리므로 폴백하지 않는다."""
    files = {(o.get("source") or {}).get("file") for o in overrides or [] if o.get("via") == "overlay_file" and (o.get("source") or {}).get("file")}
    roots = _resource_roots(project_dir) or config_sources.DEFAULT_RESOURCE_ROOTS
    try:                                                              # 밖을 가리키는 출처(`classpath:../…`)는 폴백하지 않는다 (경로 이탈)
        return all(any(config_sources.contained_path(project_dir / base, rel).is_file() for base in roots) for rel in files)
    except ValueError:
        return False


def _probe_one(ops, project_dir: Path, entry: dict, values: dict, tid: str, run_id: str, schema: str, overlays: list, cdir: Path) -> dict:
    one_shot = is_one_shot(entry)
    unresolved = config_sources.unresolved_overrides(entry.get("overrides"), values, entry.get("name") or "",
                                                     **({"appliable": ONE_SHOT_VIAS} if one_shot else {}))
    if unresolved:                                                     # 값이 빈 override 를 조용히 버리면 batch 가 앱 원래 설정으로 돈다 (fail closed)
        raise ProbeAbort("; ".join(unresolved))
    props = {o["key"]: values[o["role"]] for o in entry.get("overrides") or [] if o.get("via") == "jvm_sysprop" and values.get(o.get("role"))}
    errs = validate_jvm_props(props, tid, _secret_keys(entry))         # run-batch-job 과 같은 허용 문자 검사 — 공백 등은 JVM 이 옵션을 쪼갠다
    if errs:
        raise ProbeAbort("; ".join(errs))
    # 라벨: bbtg.probe=<schema>(정리 범위) + bbtg.probe.run=<RUN_ID>(기록용). bbtg.run 은 붙이지 않는다 — 같은 RUN_ID 실행의 leak 정리가 프로브를 지우지 않게 (#9)
    cmd = ["run", "--rm", "--name", "bbtg-%s-probe-%s" % (run_id, tid.lower()), "--label", "bbtg.probe=" + schema, "--label", "bbtg.probe.run=" + run_id,
           "-e", "JAVA_TOOL_OPTIONS"]                                  # 값은 env 로만 (비밀번호가 argv 에 실리지 않게, ruling #10)
    env_vals = {}
    for o in (entry.get("overrides") or []) if one_shot else []:      # 1회 실행형 env override — 이름만 argv, 값은 env (launchPlainMain 과 같음)
        if o.get("via") == "env" and values.get(o.get("role")):
            if not config_sources.is_env_key_allowed(o.get("key")):
                raise ProbeAbort("override_unverified: env override key not allowed: %s" % o.get("key"))
            env_vals[o["key"]] = values[o["role"]]
            cmd += ["-e", o["key"]]
    files = _overlay_files(entry, values, project_dir)
    if files:
        d = cdir / "bbtg-overlay" / tid                               # run-batch-job overlay_leaks(cdir, …)와 같은 기준 (#14)
        overlays.append(d)
        try:
            config_sources.write_overlay(d, files)                    # 밖을 가리키는 경로는 아무것도 쓰기 전에 거부 (run-batch-job write_launch_overlay 와 공용)
        except ValueError as exc:
            raise ProbeAbort("override_unverified: %s" % exc)
        cmd += ["-v", "%s:/bbtg-overlay:ro" % d.resolve()]
    adapter = (registry.by_runtime(entry.get("runtime") or "spring") or registry.by_runtime("spring"))()
    tables = write_tables(entry) if one_shot else []
    app_args = adapter.job_launch_args(entry) + ([] if one_shot else ["bbtg.tid=%s" % tid])   # 1회 실행형은 tid 인자 채널이 없다 (spec §8.4)
    rc, out = ops.compose(*(cmd + ["batch"] + app_args), timeout=600,
                          env={"JAVA_TOOL_OPTIONS": " ".join("-D%s=%s" % kv for kv in sorted(props.items())), **env_vals})
    if rc == 124:                                                      # 클라이언트만 죽고 컨테이너는 돈다 — 다음 진입점·DROP 전에 바로 지운다 (#2)
        ops.rm_label("bbtg.probe=" + schema)
    if one_shot:                                                       # 1회 실행형: 프로브 스키마 쓰기 행 수 (쓰기 effects 가 없으면 조회하지 않는다)
        q_rc, q_out = ops.mysql(writes_sql(schema, tables)) if tables else (0, "0")
    else:
        q_rc, q_out = ops.mysql(params_sql(schema, tid, probe_meta_dialect(ops, schema)))
    has_base = any(o.get("role") == "base_url" for o in entry.get("overrides") or [])
    try:
        tid_requests = ops.wiremock_count("/t/%s/" % tid) if has_base else 0
    except (OSError, ValueError) as exc:                              # 조회 실패를 0건으로 보면 판정이 조용히 바뀐다 — 판정 불가(exit 3)
        raise ProbeAbort("WireMock 요청 수 조회 실패(--wiremock-url 확인): %s" % exc)
    if one_shot:
        if q_rc != 0 and tables:                                      # 쓰기 행 수 조회 실패를 0건으로 보지 않는다 — 판정 불가(exit 3)
            raise ProbeAbort("프로브 스키마 쓰기 행 수 조회 실패: %s" % redact_text((q_out or "")[-300:]))
        res = judge_one_shot(_last_int(q_out), bool(tables), tid_requests, has_base, out)
    else:
        res = judge(_last_int(q_out) if q_rc == 0 else 0, rc, tid_requests, out, has_base)
    res.update({"exit_code": rc, "log_tail": redact_text("\n".join((out or "").splitlines()[-LOG_TAIL:]))})
    return res


def run_probe(ops, project_dir: Path, maps: list, runtime: dict, run_id: str, rebuild, nonce=None, cdir=None) -> dict:
    """정리 순서(#2): 프로브 라벨 컨테이너 → 스키마·계정 DROP → overlay. 무엇이든 남으면 leaks 에 넣고 레지스트리를 유지한다.
    예외(ProbeAbort·KeyboardInterrupt)로 끝나도 정리 결과는 예외의 probe_leaks 속성으로 전달된다(#5)."""
    nonce = nonce or secrets.token_hex(3)
    cdir = Path(cdir) if cdir else project_dir / "docker"            # compose 파일 디렉터리 (#14)
    schema, user = probe_names(run_id, nonce)
    reg = project_dir / REGISTRY_DIR / (schema + ".json")
    password = secrets.token_hex(12)
    register_secrets(set().union(*[_secret_keys(m) for m in maps]) if maps else (),
                     {password, getattr(ops, "admin_password", "") or ""})   # 프로브 계정·관리자 비밀번호는 출력 어디에서도 가린다 (E-16)
    out = {"resources": {"schema": schema, "user": user, "nonce": nonce}, "entries": {}, "leaks": [], "stale_registry": {"cleaned": [], "reported": []}}
    created, overlays, reg_fd = False, [], None
    try:
        scope = forms.scope_reasons(None, runtime.get("db_type") or "mysql")   # 문구 정본은 forms (#15)
        if scope:
            raise ProbeAbort(scope[0])
        rc, text = ops.compose("up", "-d", "--wait", "db", "wiremock")
        if rc != 0:
            raise ProbeAbort("인프라 기동 실패: %s" % text[-400:])
        rc, text = ops.mysql("SELECT 1")
        if rc != 0:
            raise ProbeAbort("프로브 관리자 접속 실패(--db-admin-user/--db-admin-password) — 프로브를 실행하지 않는다: %s" % text[-300:])
        stale = stale_registry(ops, project_dir, cdir, run_id)       # 자기 레지스트리를 쓰기 전에 — 앞선 실행이 남긴 것만 본다
        out["stale_registry"] = {"cleaned": stale["cleaned"], "reported": stale["reported"], "live": stale["live"]}
        out["leaks"] += stale["leaks"]
        try:                                                          # 생성 전에 이름을 기록 — 중간에 죽어도 무엇을 지울지 남는다
            reg.parent.mkdir(parents=True, exist_ok=True)
            reg_fd = os.open(str(reg), os.O_CREAT | os.O_RDWR, 0o600)  # 살아 있는 동안 flock — 겹친 프로브가 이 entry 를 잔존으로 보지 않는다 (E-6)
            fcntl.flock(reg_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            os.ftruncate(reg_fd, 0)
            os.write(reg_fd, json.dumps({"schema": schema, "user": user, "run_id": run_id, "nonce": nonce,
                                         "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}).encode("utf-8"))
        except OSError as exc:
            if reg_fd is not None:                                    # 자원은 아직 없다 — 반쯤 쓴 자기 entry 만 지운다
                try:
                    reg.unlink()
                except OSError:
                    pass
            raise ProbeAbort("정리 레지스트리 기록 실패(%s): %s — 자원을 만들지 않는다" % (reg, exc))
        created = True                                                # DROP … IF EXISTS 는 부분 생성에도 안전하다
        for sql in setup_sql(schema, user, password):
            rc, text = ops.mysql(sql)
            if rc != 0:
                raise ProbeAbort("프로브 스키마·계정 생성 실패: %s" % text[-300:])
        for ddl in sorted((cdir / "init-db").glob("*.sql")):         # 프로브 계정으로 적용 — 스크립트가 다른 스키마를 건드리면 권한 오류로 멈춘다 (#6)
            rc, text = ops.mysql("", db=schema, input_text=ddl.read_text(encoding="utf-8"), user=user, password=password)
            if rc != 0:
                raise ProbeAbort("init DDL %s 적용 실패: %s" % (ddl.name, text[-300:]))
        rc, text = ops.compose("build", "batch")
        if rc != 0:
            raise ProbeAbort("batch 이미지 빌드 실패: %s" % text[-400:])
        values = {"db_url": container_url((runtime.get("container_db") or {}).get("url") or "", schema), "db_user": user, "db_password": password}
        state = {"runtime": runtime, "seq": 0, "fallback": False}

        def probe(entry: dict) -> dict:
            state["seq"] += 1                                         # 실행마다 새 tid — 같은 식별 파라미터로 다시 실행하면 상관 행이 2건이 된다
            tid = probe_tid(nonce, state["seq"])
            values["base_url"] = "http://wiremock:8080/t/%s" % tid
            res = _probe_one(ops, project_dir, entry, values, tid, run_id, schema, overlays, cdir)
            res["classpath_strategy"] = state["runtime"].get("strategy")
            res["via"] = config_sources.probe_via(entry.get("overrides"))
            return res

        def attempt(entry: dict) -> dict:
            """프로브 1회 + (미검증·클래스 오류 없음·classpath 파일 출처의 jvm_sysprop 이 있으면) 같은 파일 overlay 로 1회 더 (4b spec §8.3)."""
            res = probe(entry)
            if res["verified"] or res["class_error"]:
                return res
            fb = config_sources.overlay_fallback(entry.get("overrides"))
            if fb is None or not _fallback_files_present(fb, project_dir):
                return res                                            # 출처가 시스템 프로퍼티뿐 → override_unverified: 유지
            again = probe(dict(entry, overrides=fb))
            if again["verified"]:
                again["via_fallback_from"] = "jvm_sysprop"
                return again
            res["fallback"] = {"via": "overlay_file", "verified": False, "exit_code": again["exit_code"], "class_error": again["class_error"],
                               "tid_requests": again["tid_requests"], "log_tail": again["log_tail"]}
            res["class_error"] = res["class_error"] or again["class_error"]   # runnable_jar → copy-dependencies 재시도 조건 (spec §7.1-3)
            return res

        by_name = {m["name"]: m for m in maps}
        for entry in maps:
            res = attempt(entry)
            if res["class_error"] and state["runtime"].get("strategy") == "runnable_jar" and not state["fallback"]:
                state["fallback"] = True                              # spec §7.1-3: 실행 jar 판정이 틀렸다 → copy-dependencies 로 바꾸고 1회만 재시도
                state["runtime"] = rebuild()
                res = attempt(entry)
                res["runtime_fallback"] = True
                for name, prev in list(out["entries"].items()):       # 앞서 verified 였던 진입점도 바뀐 classpath 로 다시 확인한다 (#7)
                    if prev.get("verified"):
                        again = attempt(by_name[name])
                        again["runtime_fallback"] = True
                        out["entries"][name] = again
            out["entries"][entry["name"]] = res
        return out
    finally:
        clean = True
        if created:
            try:                                                      # 컨테이너 먼저 — 살아 있는 배치가 메타데이터 락을 잡으면 DROP 이 멈춘다 (#2)
                left = ops.rm_label("bbtg.probe=" + schema) or []
            except Exception as exc:                                  # noqa: BLE001 — 정리 하나가 실패해도 나머지 정리를 이어 간다
                left = ["<rm_label 실패: %s>" % exc]
            if left:
                clean = False
                out["leaks"] += ["container %s (label bbtg.probe=%s)" % (i, schema) for i in left]
            for sql in teardown_sql(schema, user):
                try:
                    rc, _t = ops.mysql(sql)
                except Exception:                                     # noqa: BLE001
                    rc = 1
                clean = clean and rc == 0
        for d in overlays:
            shutil.rmtree(d, ignore_errors=True)
            if d.exists():
                clean = False
                out["leaks"].append(str(d))
        if created and clean:
            reg.unlink()                                              # 락을 쥔 채로 지운다 — 그 사이 다른 프로브가 잔존으로 잡지 않게
        elif created:
            out["leaks"].append("%s (registry %s)" % (schema, reg))
            print("⚠️  프로브 자원 정리 실패: %s — 레지스트리 %s 를 남긴다" % (schema, reg), file=sys.stderr)
        if reg_fd is not None:
            os.close(reg_fd)                                          # 락 해제 — 정리 실패로 남은 entry 는 이제 잔존(다음 같은 RUN_ID 프로브가 정리)
        exc_now = sys.exc_info()[1]
        if exc_now is not None:                                       # 중단·사전 조건 경로에서도 누수 결과를 호출자에게 넘긴다 (#5)
            exc_now.probe_leaks = list(out["leaks"])


def _render_plain():
    path = Path(__file__).resolve().parent.parent / "prepare-test-env" / "render_plain.py"
    spec = importlib.util.spec_from_file_location("pte_render_plain", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _rbj_cli():
    """run-batch-job cli 모듈(sandbox_yaml_errors 정본) — cli 가 이 모듈을 늦게 불러오므로 여기서는 경로로 불러온다(순환 import 없음)."""
    mod = sys.modules.get("rbj_cli")
    if mod is not None and hasattr(mod, "sandbox_yaml_errors"):
        return mod
    path = Path(__file__).resolve().parent / "cli.py"
    spec = importlib.util.spec_from_file_location("rbj_cli_for_probe", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _replace_all(writes: list) -> None:
    """[(경로, 내용)] 을 모두 임시 파일에 쓴 뒤에만 os.replace 한다 — 쓰기 실패 시 기존 파일은 하나도 바뀌지 않는다 (#8)."""
    tmps = []
    try:
        for path, text in writes:
            tmp = path.with_name(path.name + ".bbtg-tmp")
            tmps.append(tmp)
            tmp.write_text(text, encoding="utf-8")
        for (path, _text), tmp in zip(writes, tmps):
            os.replace(tmp, path)
    except OSError as exc:
        for tmp in tmps:
            try:
                tmp.unlink()
            except OSError:
                pass
        raise ProbeAbort("런타임 의존 복사(copy_dependencies) 폴백 파일 쓰기 실패: %s" % exc)


def _default_rebuild(project_dir: Path, ops, artifact_file: str, cdir: Path, compose_path: Path):
    """runnable_jar 판정이 틀렸을 때(클래스 로딩 오류) copy_dependencies 전략으로 바꾼다: runtime.json · Dockerfile · compose batch 엔트리포인트를 함께 갱신하고 이미지를 다시 빌드한다.
    엔트리포인트를 그대로 두면 /app/lib 가 classpath 에 없어 재시도와 이후 테스트 실행이 같은 오류로 끝난다."""
    def rebuild() -> dict:
        rt = json.loads((project_dir / RUNTIME_JSON).read_text(encoding="utf-8"))
        layout = source_layout.from_runtime_json(rt, project_dir)          # 4d: runtime.json modules → 대상 모듈 스캔 (없으면 src/main/*)
        try:
            module = layout.module(source_layout._norm_rel(str(rt.get("module") or "."))) if layout is not None else None
        except KeyError:
            module = None
        project = scan_project(project_dir, layout, module) if module is not None else scan_project(project_dir)
        cls = registry.by_id(rt.get("adapter")) or registry.by_runtime(rt.get("runtime") or "spring")
        adapter = cls()
        extra = {}
        bcls = registry_build.by_id(rt.get("build")) if rt.get("build") else None
        if bcls is not None and bcls.id != "maven" and module is not None:
            extra = {"build_adapter": bcls(), "build_module": module}      # Task 17: Maven 이 아닌 빌드(Gradle)의 폴백은 빌드 어댑터의 복사 단계
        try:
            cp = adapter.classpath_strategy(project, project_dir / (rt.get("jar") or rt.get("app_artifact") or ("target/" + artifact_file)), force="copy_dependencies", **extra)
        except (ClasspathError, BuildUnsupported) as exc:
            raise ProbeAbort("런타임 의존 복사(copy_dependencies) 폴백 실패:\n%s" % exc)
        rt.update(cp.to_json())
        rt["entrypoint"] = adapter.compose_entrypoint(cp)
        compose_text = set_batch_entrypoint(compose_path.read_text(encoding="utf-8") if compose_path.is_file() else "", rt["entrypoint"])
        if compose_text is None:
            raise ProbeAbort("compose 파일 %s 에서 batch 서비스 entrypoint 줄을 찾지 못해 copy_dependencies 폴백을 적용할 수 없습니다" % compose_path)
        _replace_all([(project_dir / RUNTIME_JSON, json.dumps(rt, indent=2, ensure_ascii=False)),
                      (cdir / "Dockerfile", _render_plain().render_dockerfile(rt, Path(rt.get("jar") or artifact_file).name)),
                      (compose_path, compose_text)])
        rc, text = ops.compose("build", "batch")
        if rc != 0:
            raise ProbeAbort("폴백 batch 이미지 빌드 실패: %s" % text[-400:])
        return rt
    return rebuild


def install_signal_handlers() -> None:
    """자체 SIGINT·SIGTERM 핸들러 — RUN_ID 전체 라벨 정리(install_signal_cleanup)를 쓰지 않는다 (#7). 첫 시그널은 KeyboardInterrupt 로
    run_probe 의 finally 정리를 타고, 그 뒤 시그널은 무시해 정리가 끊기지 않게 한다."""
    def _interrupt(signum, frame):
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        raise KeyboardInterrupt()

    signal.signal(signal.SIGINT, _interrupt)
    signal.signal(signal.SIGTERM, _interrupt)


def probe_targets(project_dir: Path) -> list:
    """프로브 후보 batch-map — 종료형 비 Boot 진입점(엔트리 술어, spec §3.1: F2·F9 1회 실행형). 읽을 수 없는 파일은 건너뛴다(파일 이름순)."""
    maps = []
    d = project_dir / ".bbtg/artifacts/batch-map"
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and forms.is_terminating_nonboot(m):
            maps.append(m)
    return maps


def main_from_cli(a, project_dir: Path, base: list, cdir: Path, run_id: str, ops_factory=None) -> int:
    from common_lib import shared_sut
    runtime_path = project_dir / RUNTIME_JSON
    if not runtime_path.is_file():
        print("❌ %s 없음 — 먼저 prepare-test-env --path . --resolve-classpath 를 실행하세요" % RUNTIME_JSON)
        return EXIT_PRECHECK
    try:
        runtime = json.loads(runtime_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("❌ %s 를 읽을 수 없습니다: %s — prepare-test-env --resolve-classpath 를 다시 실행하세요" % (RUNTIME_JSON, exc))
        return EXIT_PRECHECK
    if runtime.get("unsupported"):
        for r in runtime["unsupported"]:
            print("❌ %s" % r)
        return EXIT_PRECHECK
    targets = eligible(probe_targets(project_dir))
    if not targets:
        print("❌ 프로브할 비 Boot 진입점이 없습니다 — inspect-batch --job <name>(F9 1회 실행형은 --cron-main <선택자>) 으로 batch-map 을 먼저 만드세요")
        return EXIT_PRECHECK
    jar_digest = artifact_sha256(project_dir)                 # 프로브하는 jar 의 내용 다이제스트(coverage_tools.jar_content_digest, E-15) — 이미지 빌드 전에 고정
    if not jar_digest:
        print("❌ runtime.json 의 jar(%s)가 없습니다 — 패키징 뒤 다시 실행하세요" % runtime.get("jar"))
        return EXIT_PRECHECK
    compose_path = project_dir / a.docker_compose
    cfg = shared_sut.compose_config(compose_path, profiles=("batch",))
    serrs = sandbox_errors(cfg) if cfg else ["docker compose --profile batch config 실패: %s" % compose_path]
    try:                                                      # 렌더된 YAML 원문 검사 — 실행 경로 forms_precheck 와 같은 두 번째 확인 (4b §13 후속 4)
        serrs += _rbj_cli().sandbox_yaml_errors(compose_path.read_text(encoding="utf-8"), "batch")
    except OSError as exc:
        serrs.append("compose 파일을 읽을 수 없습니다: %s (%s)" % (compose_path, exc))
    if serrs:
        for e in serrs:
            print("❌ %s" % e)
        return EXIT_PRECHECK
    admin_password = a.db_admin_password or shared_sut.literal(shared_sut.service_env(cfg, "db").get("MYSQL_ROOT_PASSWORD"))
    if not admin_password:
        print("❌ 프로브 관리자 비밀번호를 알 수 없습니다(--db-admin-password 또는 compose db MYSQL_ROOT_PASSWORD) — fail closed")
        return EXIT_PRECHECK
    install_signal_handlers()
    ops = (ops_factory or Ops)(base, project_dir, a.db_admin_user, admin_password, a.wiremock_url or "http://localhost:9091",
                               db_type=runtime.get("db_type") or "mysql")
    try:
        res = run_probe(ops, project_dir, targets, runtime, run_id, _default_rebuild(project_dir, ops, Path(runtime.get("jar") or "").name, cdir, compose_path), cdir=cdir)
    except ProbeAbort as exc:
        print("❌ %s" % redact_text(str(exc)))
        leaks = getattr(exc, "probe_leaks", [])
        if leaks:
            print("❌ 프로브 자원 정리 누수: %s" % leaks)
            return EXIT_LEAK
        return EXIT_PRECHECK
    except KeyboardInterrupt as exc:
        leaks = getattr(exc, "probe_leaks", [])
        if leaks:
            print("❌ 프로브 중단 — 정리 실패(남은 자원·레지스트리): %s" % leaks)
            return EXIT_LEAK
        print("⚠️  프로브 중단 — 스키마·계정·컨테이너 정리 완료")
        return EXIT_INTERRUPTED
    out = project_dir / PROBE_JSON
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"jar_sha256": jar_digest, "resources": res["resources"], "entries": res["entries"]},
                              indent=2, ensure_ascii=False), encoding="utf-8")
    for name, r in res["entries"].items():
        print("  %s %s (exit %s, external_checked=%s, /t/<tid>/ requests=%s%s)%s" % ("✅" if r["verified"] else "❌", name, r["exit_code"],
                                                                                  r["external_checked"], r["tid_requests"],
                                                                                  (", schema writes=%s" % r["writes"]) if "writes" in r else "",
                                                                                  (" — %s" % r["reason"]) if r.get("reason") else ""))
    print("  결과: %s — inspect-batch --job <이름>(F9 1회 실행형은 --cron-main <선택자>) 을 다시 실행하면 verified=false 진입점이 override_unverified: 로 바뀐다" % out)
    if res["leaks"]:
        print("❌ 프로브 자원 정리 누수: %s" % res["leaks"])
    return exit_code_for(res["entries"], res["leaks"])
