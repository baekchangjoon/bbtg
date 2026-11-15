#!/usr/bin/env python3
"""run-batch-job — 배치 블랙박스 테스트 실행기 (spec §4.2).

인프라 기동(batch 프로파일 제외) → batch 이미지 빌드 → JUnit 실행(테스트가 BatchLauncher 로 배치를 N회 실행)
→ 실행별 exec 머지 → 리포트 → 누수 검사. coverage_tools 의 함수를 재사용한다 (복제 금지).
"""
from __future__ import annotations
import argparse, atexit, fnmatch, json, os, re, secrets, shutil, stat, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib.coverage_tools import (  # noqa: E402
    load_test_assets_scan, resolve_test_invocation, find_jacoco_jar, find_jacoco_common_version, jacoco_precheck,
    compose_cmd, compose_dir, build_sys_props, build_test_command, parse_test_counts, generate_report, print_summary, redact_sys_props,
    redact_text, precheck_compose,
    EXIT_OK, EXIT_TESTS, EXIT_PRECHECK, EXIT_LEAK, _ACTIVE, DRAIN_TIMEOUT, RUN_ID_RE,
    normalize_project_name, valid_run_id, parallelism_props, tag_props, package_command, prepare_run_dir, run_exec_files,  # package_command·build_test_command: 호환 재노출 (실행은 빌드 어댑터)
    tail_lines, kill_process_group, drain_after_kill, run_test_process, build_batch_sys_props, leak_check,
    install_signal_cleanup, write_run_record, summarize_runs, merge_exec, run_step, validate_jvm_props, register_secrets, secret_literals, SECRET_KEY_RX)
from common_lib import build_cli, config_sources, executor_build, forms, source_layout  # noqa: E402
from common_lib.entry_point import EntryPoint  # noqa: E402
from common_lib.runtime_adapters.base import PROBE_JSON, RUNTIME_JSON, artifact_sha256  # noqa: E402
from common_lib.shared_sut import compose_config, literal, parse_db_url, service_env  # noqa: E402
from common_lib.run_resources import (  # noqa: E402 — 4c 1회 실행형 테스트 스키마 (run-scheduled-job 과 같은 함수)
    ENV_DB_ADMIN_PASSWORD, secret_env, stale_support_classes, db_admin_sys_props, drop_registered_schemas, leaked_schemas, mysql_command, schema_prefix, schema_sys_props, _SCHEMA_NAME_RX)

LAUNCH_TAIL_LINES = 200                       # spec §4.2: 실행 기록 stdout_tail 은 200줄

WIREMOCK_TID = "http://wiremock:8080/t/${TID}"

# 비밀이 든 값은 호스트 argv 대신 테스트 프로세스 env 로 (spec §18 E-20) — BatchLauncher 는 같은 이름의 -Dtest.batch.* 가 없으면 이 env 를 읽는다
ENV_JVM_PROPS, ENV_OVERLAY_FILES, ENV_SECRET_VALUES = "BBTG_BATCH_JVM_PROPS", "BBTG_BATCH_OVERLAY_FILES", "BBTG_BATCH_SECRET_VALUES"
ENV_DB_PASSWORD = "BBTG_SCHED_DB_PASSWORD"            # TestSchema.db() 앱 비밀번호 폴백(runtime.json container_db.password) — env 로만 (4b 규칙, 이름은 TestSchema 정본)
ONE_SHOT_VIAS = ("jvm_sysprop", "env", "overlay_file")  # BatchLauncher.launchPlainMain 이 적용하는 수단 (4c spec §8.1, 4b 표와 같음)


def load_runtime(project_dir: Path) -> dict:
    p = project_dir / RUNTIME_JSON
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        return {}


def terminating_nonboot(m: dict) -> bool:
    """종료형 비 Boot 진입점 — 4a F2·4c F9 1회 실행형 (nonboot_maps·forms_precheck 의 기본 map_filter). 엔트리 술어 (spec §3.1)."""
    return forms.is_terminating_nonboot(m)


def one_shot(m: dict) -> bool:
    """4c 1회 실행형 F9(cron_main + terminating) — 테스트별 스키마·BatchLauncher.launchPlainMain 경로. F2 실행기 주입(jvm-props·overlay-files) 대상이 아니다."""
    return m.get("kind") == "cron_main" and terminating_nonboot(m)


def resident_nonboot(m: dict) -> bool:
    """run-scheduled-job 의 비 Boot 대상 — 상주형 비 Boot 진입점(F3·F5·F8·F9 상주형). 엔트리 술어 (spec §3.1)."""
    return forms.is_resident(m) and forms.is_nonboot(m)


def nonboot_maps(project_dir: Path, map_filter=None) -> list:
    """generation 이 unsupported 가 아닌 batch-map 중 map_filter(기본 terminating_nonboot)를 통과하는 것.
    4d 멀티 모듈(Task 18): runtime.json 에 `module` 이 있으면 그 모듈의 엔트리만 — 이미지가 그 모듈 jar 로 만들어졌다(spec §9.1).
    `module` 키가 없는 batch-map(4c 산출물)과 `module` 이 없는 runtime.json 은 거르지 않는다."""
    keep = map_filter or terminating_nonboot
    target = load_runtime(project_dir).get("module")
    target = source_layout._norm_rel(str(target)) if target else None
    out = []
    d = project_dir / ".bbtg/artifacts/batch-map"
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        if f.name == "index.json":
            continue
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(m, dict) and keep(m) and m.get("generation") != "unsupported":
            if target is not None and m.get("module") is not None and source_layout._norm_rel(str(m["module"])) != target:
                continue
            out.append(m)
    return out


def is_nonboot(project_dir: Path) -> bool:
    """비 Boot(F2) 실행 경로를 탈지 — runtime.json runtime ∈ {spring, plain} 이거나 비 Boot batch-map 이 있다."""
    return forms.is_nonboot(load_runtime(project_dir)) or bool(nonboot_maps(project_dir))


def _test_class_name(m: dict, suffix: str = "BatchBlackBoxTest") -> str:
    """batch-map 의 생성 테스트 클래스 이름 — pascal_name 기반(4b §13 N3). 없으면 생성기 EntryPoint.pascal_name() 과 같은 파생
    (영숫자 아닌 문자로 나눈 조각마다 첫 글자 대문자) — 규칙의 정본은 common_lib.entry_point."""
    stem = EntryPoint(kind=m.get("kind") or "", name=m["name"], source_file="", extra={"pascal_name": m.get("pascal_name")}).pascal_name()
    return stem + suffix


def unsupported_test_errors(project_dir: Path, test_classes: str, kinds=None, suffix: str = "BatchBlackBoxTest", map_filter=None, pred=None, test_root=None) -> list:
    """선택한 테스트 클래스가 generation: unsupported 인 batch-map(대상 판정 통과, map_filter 통과)의 테스트(<pascal_name><suffix>)이면 오류
    (최종 리뷰 후속 2, spec §18 E-21, 4b §13 N3). 선택은 --test-classes(쉼표, FQN·패턴·#메서드 허용), 비면 src/test/java 아래 파일 이름(4d: test_root 로 모듈의 test_source_root 를 준다).
    대상 판정: pred 가 있으면 pred(m)(엔트리 술어, spec §3.1), 없으면 kind ∈ kinds(기본 ("batch_job",) — 기존 kinds= 호출 그대로).
    기본값(batch_job·BatchBlackBoxTest) = run-batch-job, run-scheduled-job 은 상주형 술어(pred=)·ScheduledBlackBoxTest 로 부른다."""
    if pred is None:
        wanted = ("batch_job",) if kinds is None else kinds
        pred = lambda m: m.get("kind") in wanted
    d = project_dir / ".bbtg/artifacts/batch-map"
    bad = []
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        if f.name == "index.json":
            continue
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if (isinstance(m, dict) and pred(m) and m.get("generation") == "unsupported" and m.get("name")
                and (map_filter is None or map_filter(m))):
            bad.append(m)
    if not bad:
        return []
    sels = [x.strip().split("#", 1)[0] for x in (test_classes or "").split(",") if x.strip()]
    if sels:
        chosen = lambda cls: any(fnmatch.fnmatchcase(cls, sel.rsplit(".", 1)[-1]) or fnmatch.fnmatchcase(cls, sel) for sel in sels)
    else:
        search_root = Path(test_root) if test_root is not None else project_dir / "src/test/java"
        present = {q.stem for q in search_root.rglob("*%s.java" % suffix)} if search_root.is_dir() else set()
        chosen = lambda cls: cls in present
    return ["%s: batch-map %s 이 generation: unsupported 입니다(%s) — 이 테스트는 실행하지 않습니다(override 없이 원래 설정으로 돈다)"
            % (_test_class_name(m, suffix), m["name"], "; ".join(m.get("generation_reasons") or []) or "사유 없음")
            for m in bad if chosen(_test_class_name(m, suffix))]


def corrupt_maps(project_dir: Path) -> list:
    """읽을 수 없거나 JSON 이 깨진 batch-map 파일 이름 (#9) — nonboot_maps 가 조용히 건너뛰는 파일을 사전 검사가 드러낸다."""
    out = []
    d = project_dir / ".bbtg/artifacts/batch-map"
    for f in (sorted(d.glob("*.json")) if d.is_dir() else []):
        if f.name == "index.json":
            continue
        try:
            if not isinstance(json.loads(f.read_text(encoding="utf-8")), dict):
                out.append(f.name)
        except (OSError, ValueError):
            out.append(f.name)
    return out


def role_values(runtime: dict) -> dict:
    db = runtime.get("container_db") or {}
    return {"db_url": db.get("url"), "db_user": db.get("user"), "db_password": db.get("password"), "base_url": WIREMOCK_TID}


def jvm_props_for(maps: list, values: dict, extra: dict) -> dict:
    props = {}
    for m in maps:
        for o in m.get("overrides") or []:
            if o.get("via") == "jvm_sysprop" and values.get(o.get("role")):
                props.setdefault(o["key"], values[o["role"]])
    props.update(extra)
    return props


def overlay_files_for(maps: list, values: dict, project_dir: Path, resource_roots=None) -> dict:
    """overlay_file overrides → {classpath 파일: 내용} (spec §9.2) — 규칙은 config_sources.overlay_files 하나(프로브와 공용, #9). 먼저 나온 진입점이 이긴다.
    resource_roots: 원본을 찾을 리소스 루트(프로젝트 루트 기준, 4d M-I3 — runtime.json modules 에서) — None 이면 src/main/resources."""
    files = {}
    for m in maps:
        for rel, content in config_sources.overlay_files(m.get("overrides"), values, project_dir, resource_roots).items():
            files.setdefault(rel, content)
    return files


def probe_stale(project_dir: Path) -> str:
    """forms-probe.json 의 jar 해시가 지금 jar 와 다르면 사유 (S-I5) — 프로브 결과가 없으면 ''."""
    p = project_dir / PROBE_JSON
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else None
    except (OSError, ValueError):
        data = None
    if isinstance(data, dict) and data.get("jar_sha256") != artifact_sha256(project_dir):
        return "forms-probe.json 이 지금 jar 와 다른 빌드의 결과입니다(sha256 불일치) — run-batch-job --probe-forms 와 inspect-batch --job(F9 cron_main 은 --cron-main) 을 다시 실행하세요"
    strategy = load_runtime(project_dir).get("strategy")       # 폴백(copy_dependencies)으로 verified 된 결과를 뒤에 재판정된 runnable_jar 와 섞지 않는다 (Task 12 리뷰 §B)
    entries = data.get("entries") if isinstance(data, dict) else None
    bad = sorted(n for n, e in (entries.items() if isinstance(entries, dict) else []) if isinstance(e, dict) and strategy
                 and e.get("classpath_strategy") and e["classpath_strategy"] != strategy)
    if bad:
        return ("forms-probe.json 의 classpath 전략이 지금 runtime.json strategy=%s 와 다릅니다(%s) — run-batch-job --probe-forms 와 inspect-batch --job(F9 cron_main 은 --cron-main) 을 다시 실행하세요"
                % (strategy, ", ".join(bad)))
    return ""


def sandbox_yaml_errors(text: str, service: str = "batch") -> list:
    """렌더된 compose YAML 원문 검사 — compose 모델 검사와 별개의 두 번째 확인. 레시피 형식(render_plain)을 그대로 쓴다는 전제:
    service 블록(기본 batch, run-scheduled-job 은 scheduled)의 `networks: [bbtg-sandbox]` 한 항목, 최상위 `networks:` 아래 `bbtg-sandbox: { internal: true }`."""
    m = re.search(r"(?m)^  %s:\n((?:    .*\n|[ \t]*\n)*)" % re.escape(service), text)
    if not m:
        return ["compose YAML: %s 서비스 블록이 없습니다" % service]
    nets = re.findall(r"(?m)^    networks:\s*\[([^\]]*)\]", m.group(1))
    errs = []
    if [n.strip() for n in (nets[0].split(",") if nets else [])] != ["bbtg-sandbox"]:
        errs.append("compose YAML: %s networks=%s (bbtg-sandbox 하나여야 함)" % (service, nets[0] if nets else None))
    top = re.search(r"(?m)^networks:\n((?:  .*\n?)*)", text)
    if not top or not re.search(r"(?m)^  bbtg-sandbox:\s*\{\s*internal:\s*true\s*\}", top.group(1)):
        errs.append("compose YAML: 최상위 networks 에 bbtg-sandbox: { internal: true } 가 없습니다")
    return errs


def inspect_rerun_hint(m: dict) -> str:
    """batch-map 재생성 명령 안내 — cron_main(F9) 엔트리는 `--cron-main <main FQN>#<method>@<k>` 선택자로 만든다(Task 18)."""
    if m.get("kind") == "cron_main":
        return "inspect-batch --cron-main %s" % m.get("name")
    return "inspect-batch --job %s" % m.get("name")


def probe_required(maps) -> bool:
    """이 실행 범위의 batch-map 중 probe.required 가 있는가 — forms-probe.json(프로젝트에 하나) 낡음 검사의 범위 조건 (E-21, final-fix I-4)."""
    return any((m.get("probe") or {}).get("required") for m in maps)


def forms_precheck(project_dir: Path, compose_path: Path, build: str, docker_cmd=("docker",), service: str = "batch", profile: str = "batch",
                   map_filter=None) -> list:
    """비 Boot 실행 사전 검사 (G-I1·G-I2·S-I5) → 오류 목록(비면 통과). Boot 프로젝트면 [] (docker 호출 없음).
    기본값(service·profile batch, map_filter 종료형 비 Boot) = 4a run-batch-job. run-scheduled-job 은 scheduled·scheduled·resident_nonboot 로 부른다(4b §10)."""
    runtime, maps = load_runtime(project_dir), nonboot_maps(project_dir, map_filter)
    if not forms.is_nonboot(runtime) and not maps:
        return []
    errs = list(runtime.get("unsupported") or [])
    have = {e.split(":")[0] for e in errs}
    errs += [r for r in forms.scope_reasons(build, runtime.get("db_type") or "mysql") if r.split(":")[0] not in have]   # 문구 정본은 forms (#15)
    errs += ["%s: probe.verified != true — run-batch-job --probe-forms 뒤 %s 를 다시 실행하세요" % (m.get("name"), inspect_rerun_hint(m))
             for m in maps if (m.get("probe") or {}).get("required") and (m.get("probe") or {}).get("verified") is not True]
    errs += ["batch-map 파일을 읽을 수 없습니다: %s — inspect-batch --job(F9 cron_main 은 --cron-main) 을 다시 실행하세요" % n for n in corrupt_maps(project_dir)]
    if any((m.get("probe") or {}).get("required") for m in maps):
        pf = project_dir / PROBE_JSON
        try:
            pdata = json.loads(pf.read_text(encoding="utf-8")) if pf.is_file() else None
        except (OSError, ValueError):
            pdata = None
        if not isinstance(pdata, dict):
            errs.append("forms-probe.json 이 없거나 깨졌습니다(probe.required 인 batch-map 이 있음) — run-batch-job --probe-forms 를 먼저 실행하세요")
        else:                                                 # batch-map 의 verified 만 믿지 않는다 — 프로브가 뒤에 미검증으로 바꿨을 수 있다 (F-2)
            entries = pdata.get("entries") if isinstance(pdata.get("entries"), dict) else {}
            errs += ["%s: forms-probe.json entries[%s].verified != true — run-batch-job --probe-forms 결과를 확인하고 %s 를 다시 실행하세요"
                     % (m.get("name"), m.get("name"), inspect_rerun_hint(m))
                     for m in maps if (m.get("probe") or {}).get("required") and (entries.get(m.get("name")) or {}).get("verified") is not True]
    # 프로브 결과(forms-probe.json, 프로젝트에 하나)는 그것을 요구하는 batch-map 이 이 실행 범위에 있을 때만 본다 — 멀티 모듈에서 batch-app 을 프로브한 뒤
    # --module cron-app 으로 바꾸면 해시가 다른 모듈 jar 와 달라 무관한 실행이 막혔다(4d Task 23, E2E-V4). 단일 모듈 F2 실행(probe.required)은 그대로 검사한다.
    stale = probe_stale(project_dir) if probe_required(maps) else ""
    if stale:
        errs.append(stale)
    cfg = compose_config(compose_path, docker_cmd=docker_cmd, profiles=(profile,))   # compose `config` 는 버전에 따라 프로필 서비스를 빼기도 하므로 명시한다(v5.6.0 은 포함 — 실측, #16)
    errs += sandbox_yaml_errors(compose_path.read_text(encoding="utf-8"), service) if compose_path.is_file() else ["compose 파일 없음: %s" % compose_path]
    nets = ((cfg.get("services") or {}).get(service) or {}).get("networks") or {}
    names = sorted(nets) if isinstance(nets, (dict, list)) else []
    if names != ["bbtg-sandbox"] or ((cfg.get("networks") or {}).get("bbtg-sandbox") or {}).get("internal") is not True:
        errs.append("%s 서비스가 internal bbtg-sandbox 네트워크에만 붙어 있지 않습니다(networks=%s) — prepare-test-env 레시피를 그대로 쓰세요" % (service, names))
    return errs


def forms_config(project_dir: Path, cdir: Path, run_id: str, jvm_prop_args: list, extra_secret_values=()) -> dict:
    """비 Boot(F2) 실행 설정 → {"props": argv 용 -D(비밀 없음), "env": 테스트 프로세스 env(비밀이 든 JSON), "jvm": {키: 값(${TID} 그대로)},
    "files": {overlay 파일: 내용}, "errors": [...]}. Boot 프로젝트면 모두 비어 있다. 비밀 마스킹 등록(role + 값 + 키 패턴, spec §18)도 여기서 한다.
    extra_secret_values: 함께 가릴 비밀 리터럴(4c 1회 실행형의 스키마 관리자 비밀번호) — 없으면 4a 출력 그대로."""
    register_secrets((), ())                                  # 이전 호출의 등록을 비운다
    out = {"props": [], "env": {}, "jvm": {}, "files": {}, "errors": []}
    runtime, maps = load_runtime(project_dir), nonboot_maps(project_dir)
    if not forms.is_nonboot(runtime) and not maps:
        return out
    f2 = [m for m in maps if not one_shot(m)]                 # 1회 실행형(4c)은 launchPlainMain 이 테스트마다 값을 넣는다 — F2 전역 주입에 섞지 않는다 (Task 3 이월)
    extra, errs = {}, []
    for item in jvm_prop_args or []:
        k, sep, v = item.partition("=")
        if not sep:
            errs.append("--jvm-prop 는 KEY=VALUE 형식: %r" % item)
            continue
        extra[k] = v
    values = role_values(runtime)
    for m in maps:                                            # 값이 비었거나 모르는 role → fail closed (#4)
        errs += config_sources.unresolved_overrides(m.get("overrides"), values, m.get("name") or "", **({"appliable": ONE_SHOT_VIAS} if one_shot(m) else {}))
    secret_keys = {o["key"] for m in maps for o in m.get("overrides") or []
                   if o.get("key") and (o.get("role") == "db_password" or SECRET_KEY_RX.search(str(o.get("role") or "")) or SECRET_KEY_RX.search(o["key"]))}
    secret_keys |= {k for k in extra if SECRET_KEY_RX.search(k)}
    secret_values = secret_literals(([values["db_password"]] if values.get("db_password") else []) + [v for k, v in extra.items() if k in secret_keys and v]
                                    + [v for v in extra_secret_values if v])
    register_secrets(secret_keys, secret_values)
    props = jvm_props_for(f2, values, extra)
    errs += validate_jvm_props(props, "T%sAAAA0001" % run_id, secret_keys)
    out["jvm"] = props
    out["props"].append("-Dtest.batch.forms=required")         # 비밀 아닌 표식 — BatchLauncher 가 env 미상속을 조용히 넘기지 않게 (재리뷰 N2, E-20)
    out["env"][ENV_JVM_PROPS] = json.dumps(props, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if secret_keys:                                           # 키 이름만 — argv 에 남아도 된다
        out["props"].append("-Dtest.batch.secret-keys=%s" % json.dumps(sorted(secret_keys), ensure_ascii=False, separators=(",", ":")))
    if secret_values:
        out["env"][ENV_SECRET_VALUES] = json.dumps(sorted(secret_values), ensure_ascii=False, separators=(",", ":"))
    try:
        files = overlay_files_for(f2, values, project_dir, source_layout.runtime_resource_roots(runtime, project_dir)) if not errs else {}
    except ValueError as exc:                                 # override_unverified: 원본 리소스 없음 → 사전 검사 실패(exit 3) — 일부 키만 든 overlay 로 원본을 가리지 않는다
        errs.append(str(exc))
        files = {}
    if files:
        out["files"] = files
        out["props"].append("-Dtest.batch.overlay-dir=%s" % (cdir / "bbtg-overlay"))
        out["env"][ENV_OVERLAY_FILES] = json.dumps(files, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    out["errors"] = errs
    return out


def forms_sys_props(project_dir: Path, cdir: Path, run_id: str, jvm_prop_args: list, extra_secret_values=()) -> tuple:
    """비 Boot(F2) 테스트 실행용 → (argv sys props, env, errors). Boot 프로젝트면 ([], {}, []). 테스트 DB 비밀번호는 env 에만 있다 (spec §18 E-20)."""
    c = forms_config(project_dir, cdir, run_id, jvm_prop_args, extra_secret_values)
    return c["props"], c["env"], c["errors"]


def oneshot_config(project_dir: Path, cdir: Path, run_id: str, db_url: str = "", db_user: str = "", db_password: str = "",
                   admin_user: str = "root", admin_password: str = "") -> dict:
    """4c 1회 실행형 F9 실행 설정 (spec §8.1·§8.2) → {"props": argv -D(비밀 없음), "env": 테스트 JVM env(비밀), "errors": [...], "schema": None 또는
    {"base", "dialect", "registry"}}. 1회 실행형 batch-map 이 없으면 모두 비어 있다(F2 전용 프로젝트의 argv 불변).
    BatchLauncher.launchPlainMain 이 batch-map·runtime.json·원본 리소스를 읽는 경로와 overlay 디렉터리를 넘기고, DB effects 가 있으면
    TestSchema 용 test.schema.*·test.db.admin.*(관리자 비밀번호는 env BBTG_DB_ADMIN_PASSWORD 로만)과 스키마 레지스트리 <run dir>/schemas.txt 를 넘긴다."""
    out = {"props": [], "env": {}, "errors": [], "schema": None}
    maps = [m for m in nonboot_maps(project_dir) if one_shot(m)]
    if not maps:
        return out
    out["props"] = ["-Dtest.batch.batch-map-dir=%s" % (project_dir / ".bbtg/artifacts/batch-map"), "-Dtest.batch.runtime-json=%s" % (project_dir / RUNTIME_JSON),
                    "-Dtest.batch.project-dir=%s" % project_dir, "-Dtest.batch.overlay-dir=%s" % (cdir / "bbtg-overlay")]
    if not any((m.get("effects") or {}).get("tables") for m in maps):
        return out                                            # HTTP 전용 1회 실행형 — 테스트 스키마 없음 (spec §8.2)
    dialect, base = parse_db_url(db_url)
    errs = out["errors"]
    if not db_url:
        errs.append("1회 실행형 F9 의 테스트별 스키마에 --db-url 이 필요합니다 — 호스트에서 접속하는 JDBC URL(예: --db-url jdbc:mysql://localhost:13307/app). "
                    "관리자 접속(test.db.admin.url)과 스키마 이름 기준(test.schema.base)이 이 값에서 나옵니다")
    elif dialect not in ("mysql", "mariadb"):
        errs.append("--db-url 의 DB 종류(%s)는 1회 실행형 db_per_test 를 지원하지 않습니다 (MySQL/MariaDB 만)" % (dialect or "알 수 없음: %s" % db_url))
    elif not base or not _SCHEMA_NAME_RX.match(base):
        errs.append("--db-url 에서 DB 이름을 읽을 수 없습니다 (jdbc:mysql://host:port/<db>, 받은 값 %s) — 테스트 스키마 이름의 기준입니다" % db_url)
    if not admin_password:
        errs.append("테스트 스키마 관리자 비밀번호를 알 수 없습니다(--db-admin-password 또는 compose db MYSQL_ROOT_PASSWORD) — fail closed")
    cdb = load_runtime(project_dir).get("container_db") or {}
    if not cdb.get("url"):
        errs.append("runtime.json container_db.url 없음 — prepare-test-env --resolve-classpath 를 다시 실행하세요 (테스트 스키마 컨테이너 URL 의 기준)")
    if not (db_user or cdb.get("user")):
        errs.append("테스트 스키마 GRANT 대상 앱 사용자를 알 수 없습니다 — --db-user 를 주거나 runtime.json container_db.user 를 채우세요")
    if errs:
        return out
    registry = project_dir / ".bbtg/artifacts/batch-runs" / run_id / "schemas.txt"
    out["props"] += db_admin_sys_props(db_url, admin_user) + schema_sys_props(base, sorted((cdir / "init-db").glob("*.sql")), "files", registry, cdb["url"], dialect)
    if not db_user:
        out["props"].append("-Dtest.db.user=%s" % cdb["user"])
    out["env"][ENV_DB_ADMIN_PASSWORD] = admin_password
    if not db_password and cdb.get("password"):
        out["env"][ENV_DB_PASSWORD] = cdb["password"]
    out["schema"] = {"base": base, "dialect": dialect, "registry": registry}
    return out


def schema_leaks(base_cmd: list, project_dir: Path, run_id: str, schema: dict, admin_user: str, admin_password: str) -> tuple:
    """종료 뒤 이 run 의 잔존 테스트 스키마(레지스트리 잔존 ∪ SHOW DATABASES <base>_T<runId>…) → (목록, 오류 문자열 또는 None). 삭제하지 않는다 (REQ-132)."""
    try:
        cmd = mysql_command(base_cmd, admin_user, admin_password, schema["dialect"])
        return leaked_schemas(cmd, schema["base"], run_id, schema["registry"], project_dir, query_db=True), None
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return [], str(exc)


LAUNCH_TID_SEQ = "LNCH0001"                                   # --launch 의 tid = T<run><LNCH0001> — _tid_rx 모양이라 sweep_overlays 가 지운다


def launch_tool_options(jvm: dict, tid: str) -> str:
    """BatchLauncher.jvmProps 와 같은 JAVA_TOOL_OPTIONS 값 (키 정렬, ${TID} 치환) — --launch 는 JaCoCo 를 붙이지 않는다."""
    return " ".join("-D%s=%s" % (k, str(v).replace("${TID}", tid)) for k, v in sorted(jvm.items()))


def write_launch_overlay(cdir: Path, tid: str, files: dict):
    """BatchLauncher.writeOverlay 와 같은 규칙으로 <compose dir>/bbtg-overlay/<tid>/ 에 쓴다 (${TID} 치환, 디렉터리 밖 경로 거부). 파일이 없으면 None."""
    if not files:
        return None
    return config_sources.write_overlay(cdir / "bbtg-overlay" / tid, files, transform=lambda s: s.replace("${TID}", tid))   # 경로 검사 정본 (--probe-forms 와 공용)


def _tid_rx(run_id: str):
    return re.compile(r"^T%s[0-9A-Z]{4}\d{4}\Z" % re.escape(run_id))        # run_exec_files 와 같은 모양 — R1 이 R12 의 tid 를 자기 것으로 잡지 않는다


def overlay_leaks(cdir: Path, run_id: str) -> list:
    d = cdir / "bbtg-overlay"
    rx = _tid_rx(run_id)
    found = [p for p in (sorted(d.iterdir()) if d.is_dir() else []) if rx.match(p.name) or p.name.startswith("PROBE-")]   # S-I15: 프로브 overlay 잔존도 누수
    return sorted(str(p) for p in found if p.is_dir())


def _rmtree_kwargs(handler, version=None) -> dict:
    """shutil.rmtree 오류 처리기 인자 — 3.12+ 는 onexc(onerror 는 deprecated), 3.9~3.11 은 onerror (4b §13). 처리기는 세 번째 인자를 쓰지 않는다."""
    return {"onexc": handler} if tuple(version or sys.version_info)[:2] >= (3, 12) else {"onerror": handler}


def _force_rmtree(path: Path) -> bool:
    def _writable(func, p, _exc):
        try:
            os.chmod(os.path.dirname(p), stat.S_IRWXU)
            os.chmod(p, stat.S_IRWXU)
            func(p)
        except OSError:
            pass
    shutil.rmtree(path, **_rmtree_kwargs(_writable))
    return not path.exists()


def sweep_overlays(cdir: Path, run_id: str) -> tuple:
    """이 RUN_ID 의 per-tid overlay 디렉터리를 지운다 (모든 종료 경로 — 정상·타임아웃·시그널). 루트 bbtg-overlay/ 와 PROBE-*(프로브 소유)는 두고,
    지우기 전에 본 잔존(누수 보고용)과 지우지 못한 것을 (found, failed) 로 돌려준다. 멱등."""
    found = overlay_leaks(cdir, run_id)
    rx = _tid_rx(run_id)
    failed = []
    for p in found:
        if rx.match(Path(p).name) and not _force_rmtree(Path(p)):
            failed.append(p)
    return found, failed


def record_leaks(run_dir: Path) -> list:
    """leak:true 인 실행 기록(<tid>.json)과 기록 없는 tid 의 누수 표식(<tid>.leak — BatchLauncher.markLeak, 4a 후속 15)의 tid."""
    out = []
    files = sorted(list(run_dir.glob("*.json")) + list(run_dir.glob("*.leak"))) if run_dir.is_dir() else []
    for f in files:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and d.get("leak") is True:
            out.append(d.get("tid") or f.stem)
    return out


def main():
    ap = argparse.ArgumentParser(description="배치 블랙박스 테스트 실행 + 커버리지")
    ap.add_argument("--project-dir", required=True); ap.add_argument("--docker-compose", required=True); ap.add_argument("--project-name", default="")
    ap.add_argument("--test-classes", default=""); ap.add_argument("--test-task", default=""); ap.add_argument("--test-cmd", default="")
    ap.add_argument("--base-package", default=""); ap.add_argument("--db-url", default=""); ap.add_argument("--db-user", default=""); ap.add_argument("--db-password", default="")
    ap.add_argument("--wiremock-url", default=""); ap.add_argument("--batch-parallelism", type=int, default=None); ap.add_argument("--run-id", default="")
    ap.add_argument("--no-coverage", action="store_true"); ap.add_argument("--include-tags", default="")
    ap.add_argument("--launch", action="store_true", help="배치 1회 실행: --launch -- <args>"); ap.add_argument("--server-dir", default=""); ap.add_argument("--test-timeout", type=int, default=1800)
    ap.add_argument("--jvm-prop", action="append", default=[], metavar="KEY=VALUE", help="비 Boot 실행에 -DKEY=VALUE 를 JAVA_TOOL_OPTIONS 로 추가 (허용 문자 검사)")
    ap.add_argument("--skip-package", action="store_true", help="compose build 전 패키징 단계(빌드 어댑터)를 생략 (jar 가 이미 최신일 때)")
    ap.add_argument("--probe-forms", action="store_true", help="pre-step: 비 Boot(F2) 진입점 설정 주입 실효 프로브 → .bbtg/artifacts/test-env/forms-probe.json (exit 0/1/3/4/130)")
    ap.add_argument("--db-admin-user", default="root", help="--probe-forms 프로브 스키마·계정, 1회 실행형 F9 테스트 스키마 생성용 관리자 (기본 root)")
    ap.add_argument("--db-admin-password", default="", help="관리자 비밀번호 (기본 compose db 의 MYSQL_ROOT_PASSWORD) — 테스트 JVM 에는 env 로만 넘긴다")
    build_cli.add_build_args(ap)                                       # 4d §10.1: --build·--module·--java-release·--tool-java-home …
    ap.add_argument("launch_args", nargs="*")
    a = ap.parse_args()
    opts = build_cli.build_options(a)
    project_dir = Path(a.project_dir).resolve()
    if a.run_id and not valid_run_id(a.run_id):
        print("❌ --run-id 는 영숫자 1~10자여야 합니다 (받은 값: %r). tid = T<runId><nonce 4><seq 4> 이고 생성 테스트가 "
              "'P'+tid 를 업무 키(예: PARTNER_ID varchar(20))로 쓰므로 runId 가 10자를 넘으면 키 길이를 초과합니다" % a.run_id)
        sys.exit(EXIT_PRECHECK)
    run_id = a.run_id or secrets.token_hex(3)
    project_name = normalize_project_name(a.project_name or ("bbtg-" + project_dir.name))
    compose_path = project_dir / a.docker_compose
    errs = precheck_compose(compose_path)                  # docker compose config 기반 (docker 미가용도 EXIT_PRECHECK)
    if errs:
        for e in errs: print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    cdir = compose_dir(a.docker_compose, project_dir)
    if a.probe_forms:                                      # RUN_ID 전체 라벨 정리(시그널·atexit)를 걸기 전에 분기 — 프로브는 자기 bbtg.probe=<schema> 자원만 정리한다 (#7)
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("rbj_probe_forms", Path(__file__).resolve().parent / "probe_forms.py")
        probe_forms = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(probe_forms)
        sys.exit(probe_forms.main_from_cli(a, project_dir, compose_cmd(a.docker_compose, project_name), cdir, run_id))
    late_cleanup = []                                                                     # 1회 실행형 스키마 DROP 은 설정을 안 뒤에 더한다 (한 번만 등록, T12 #7)
    install_signal_cleanup(run_id, extra_cleanup=lambda: (sweep_overlays(cdir, run_id), [f() for f in late_cleanup]))   # 시그널 경로: 컨테이너 정리 뒤 overlay 도 (#1)
    atexit.register(lambda: sweep_overlays(cdir, run_id))                                # 어떤 종료 경로에서도 마지막 안전망 (멱등)
    base = compose_cmd(a.docker_compose, project_name)
    run_dir = prepare_run_dir(project_dir / ".bbtg/artifacts/batch-runs" / run_id, a.launch)
    if a.launch:
        if any(one_shot(m) for m in nonboot_maps(project_dir)):   # 1회 실행형은 테스트별 스키마가 있어야 주입할 수 있다 — 원래 설정으로 뜨지 않게 거부 (F-1, T12 #5)
            print("❌ 1회 실행형 F9 batch-map 이 있는 프로젝트는 --launch 로 실행하지 않습니다 — 생성 테스트(BatchLauncher.launchPlainMain)로만 실행하세요"
                  " (테스트별 스키마·WireMock /t/<tid>/ 재정의가 필요)")
            sys.exit(EXIT_PRECHECK)
        lenv, extra = {}, []
        if is_nonboot(project_dir):                                    # 비 Boot(F2): 테스트 경로와 같은 사전 검사·주입 — 원래 설정(원래 DB·외부 URL)으로 뜨지 않게 (F-1)
            lcfg = forms_config(project_dir, cdir, run_id, a.jvm_prop)
            lerrs = forms_precheck(project_dir, compose_path, executor_build.build_id(project_dir, opts)) + lcfg["errors"]
            if lerrs:
                for e in lerrs:
                    print("❌ %s" % e)
                sys.exit(EXIT_PRECHECK)
            ltid = "T%s%s" % (run_id, LAUNCH_TID_SEQ)
            lenv = {"JAVA_TOOL_OPTIONS": launch_tool_options(lcfg["jvm"], ltid)}
            extra = ["-e", "JAVA_TOOL_OPTIONS"]                         # 이름만 — 값(테스트 DB 비밀번호 포함)은 env 로 (E-20)
            try:
                lov = write_launch_overlay(cdir, ltid, lcfg["files"])
            except (OSError, ValueError) as exc:
                sweep_overlays(cdir, run_id)
                print("❌ overlay 준비 실패: %s" % redact_text(str(exc)))
                sys.exit(EXIT_PRECHECK)
            if lov is not None:
                extra += ["-v", "%s:/bbtg-overlay:ro" % lov]
        cmd = base + ["run", "--rm", "--name", "bbtg-%s-launch" % run_id, "--label", "bbtg.run=" + run_id] + extra + ["batch"] + a.launch_args
        t0 = datetime.now(timezone.utc).isoformat()
        try:
            rc, out, err, timed_out, _leaked = run_test_process(cmd, project_dir, a.test_timeout, run_id, env=lenv or None)
        finally:
            sweep_overlays(cdir, run_id)                                 # overlay 에는 테스트 DB 비밀번호가 있다 — 모든 종료 경로에서 지운다
        tail = tail_lines(out, LAUNCH_TAIL_LINES)
        write_run_record(run_dir, "launch", a.launch_args, -1 if timed_out else rc, t0, datetime.now(timezone.utc).isoformat(), tail, 0, "bbtg-%s-launch" % run_id)
        print(redact_text(tail))
        if err.strip():
            print(redact_text(tail_lines(err, 40)), file=sys.stderr)
        if timed_out:
            print("❌ 배치 실행 타임아웃 (%ds) — 프로세스 그룹 종료·컨테이너 정리 후 실패" % a.test_timeout)
            sys.exit(EXIT_TESTS)
        sys.exit(rc)
    try:                                                                # 4d §10.1: classify → layout → module → 도구 JDK (사유면 EXIT_PRECHECK)
        ctx = executor_build.resolve(project_dir, opts, load_runtime(project_dir), run_id, packaging_planned=not a.skip_package)
    except executor_build.BuildPrecheck as exc:
        print("❌ %s" % exc); sys.exit(EXIT_PRECHECK)
    for w in ctx.warnings:
        print("⚠️  %s" % w)
    build = ctx.build
    if not a.no_coverage:
        jmsg = jacoco_precheck(ctx.java_release)                         # R-14: JaCoCo < 0.8.11 × Java 21+
        if jmsg:
            print("❌ %s" % jmsg); sys.exit(EXIT_PRECHECK)
    if not a.skip_package:
        try:
            ctx.package_step()                                          # 패키징 사유(gradle 없음·Boot×Ant 등)는 비용 큰 단계 전에
        except executor_build.BuildPrecheck as exc:
            print("❌ %s" % exc); sys.exit(EXIT_PRECHECK)
    server_dir = ctx.server_dir(a.server_dir); server_dir.mkdir(parents=True, exist_ok=True)
    jacoco_opts = ""
    if not a.no_coverage:
        ver = find_jacoco_common_version(); agent = find_jacoco_jar("org.jacoco.agent", ver); cli = find_jacoco_jar("org.jacoco.cli", ver)
        if not (agent and cli):
            print("❌ JaCoCo agent/cli JAR 을 찾을 수 없습니다 (server-coverage 와 동일한 안내 참조)"); sys.exit(EXIT_PRECHECK)
        agent_dir = cdir / "jacoco-agent"; agent_dir.mkdir(exist_ok=True)
        if not (agent_dir / "jacocoagent.jar").exists():
            shutil.copy2(agent, agent_dir / "jacocoagent.jar")
        out_dir = cdir / "jacoco-output"; out_dir.mkdir(exist_ok=True)
        for old in run_exec_files(out_dir, run_id): old.unlink()          # 이 run-id 의 잔재만 (다른 실행의 exec 는 건드리지 않는다)
        jacoco_opts = "-javaagent:/jacoco/jacocoagent.jar=destfile=/jacoco-output/batch-${TID}.exec,append=false,includes=%s.*" % a.base_package
    # 비용이 큰 단계(compose up/package/build) 전에 검증 — Gradle --include-tags 거부, 테스트 선택 오류는 여기서 fail-fast
    scan = load_test_assets_scan(project_dir)
    invocation = resolve_test_invocation(project_dir, a.test_classes, scan, test_task=a.test_task, test_cmd=a.test_cmd)
    invocation["errors"] = list(invocation["errors"]) + unsupported_test_errors(          # 4c: unsupported 1회 실행형 F9 테스트도 막는다 (Task 3 이월)
        project_dir, a.test_classes, pred=lambda m: m.get("kind") == "batch_job" or one_shot(m),
        test_root=ctx.module.root(project_dir) / ctx.module.test_source_root) \
        + stale_support_classes(project_dir, ctx.module.root(project_dir) / ctx.module.test_source_root)   # T12-d (4d Task 23: 모듈 테스트 루트 — Ant/Eclipse bbtg-test/java)
    if invocation["errors"]:
        for e in invocation["errors"]:
            print("❌ %s" % e)
        sys.exit(EXIT_PRECHECK)
    props = build_sys_props("", a.db_url, a.db_user, a.db_password, a.wiremock_url, {}, password_env=True) + parallelism_props(a.batch_parallelism) \
        + build_batch_sys_props(run_id, executor_build.compose_for_tests(ctx, a.docker_compose), project_name, jacoco_opts, a.no_coverage) \
        + ["-Dtest.batch.run-dir=%s" % (project_dir / ".bbtg/artifacts/batch-runs" / run_id), "-Dtest.batch.jacoco-output-dir=%s" % (cdir / "jacoco-output")] \
        + tag_props(a.include_tags, build)
    ferrs = forms_precheck(project_dir, compose_path, build)           # --probe-forms 분기는 이보다 앞(install_signal_cleanup 보다도 앞)에서 끝난다(Task 12, #7)
    os_present = any(one_shot(m) for m in nonboot_maps(project_dir))
    admin_password = (a.db_admin_password or literal(service_env(compose_config(compose_path), "db").get("MYSQL_ROOT_PASSWORD")) or "") if os_present else ""
    fprops, fenv, ferrs2 = forms_sys_props(project_dir, cdir, run_id, a.jvm_prop, (admin_password,) if os_present else ())
    ocfg = oneshot_config(project_dir, cdir, run_id, a.db_url, a.db_user, a.db_password, a.db_admin_user, admin_password)   # 4c 1회 실행형 F9 (spec §8.1)
    ferrs += ferrs2 + ocfg["errors"]
    if ferrs:
        for e in ferrs:
            print("❌ %s" % redact_text(e))
        sys.exit(EXIT_PRECHECK)
    props += fprops + [p for p in ocfg["props"] if p not in fprops]
    props += ctx.resource_props()                                       # 4d Task 15: -Dbbtg.resource.roots (모듈 "." 은 src/main/resources)
    fenv = {**fenv, **ocfg["env"], **secret_env(a.db_password)}   # 앱 DB 비밀번호는 -D 대신 env BBTG_DB_PASSWORD 로만 (T12-e)
    oschema = ocfg["schema"]
    if oschema:                                                   # 시그널 경로: 컨테이너·overlay 정리 뒤 레지스트리 스키마 DROP (run-scheduled-job 과 같은 순서)
        _drop = lambda: drop_registered_schemas(mysql_command(base, a.db_admin_user, admin_password, oschema["dialect"]), oschema["registry"], project_dir)
        late_cleanup.append(_drop)
    run_step(base + ["up", "-d"], project_dir, "인프라 기동(compose up)")                         # 인프라 (profiles 밖의 batch 는 뜨지 않음)
    if not a.skip_package:                                                                       # Dockerfile 이 COPY 할 jar 를 먼저 만든다 (E2E 스크래치에는 target/ 이 없다)
        executor_build.package_or_exit(ctx)                              # adapter.package(runtime 패키징 의도) + 비 Boot runtime.json 갱신, 실패 exit 2
    stale = probe_stale(project_dir) if probe_required(nonboot_maps(project_dir)) else ""        # 실제로 돌 jar(패키징 뒤)가 프로브한 jar 인지 compose build 전에 다시 확인 (#2, S-I5) — forms_precheck 와 같은 범위 조건 (final-fix I-4)
    if stale:
        print("❌ %s" % stale)
        sys.exit(EXIT_PRECHECK)
    run_step(base + ["build", "batch"], project_dir, "batch 이미지 빌드")
    try:
        step = ctx.test_step(a.test_classes, invocation, props, fenv)
    except executor_build.BuildPrecheck as exc:
        print("❌ %s" % exc); sys.exit(EXIT_PRECHECK)
    print("  테스트 실행: %s" % (" ".join(redact_sys_props(step.argv)) if step.argv is not None else step.label))
    rc, out, err, timed_out, leaked_on_timeout = executor_build.run_test(          # 비밀이 든 값은 env 로 (E-20)
        step, lambda argv: run_test_process(argv, project_dir, a.test_timeout, run_id, env={**(step.env or {}), **fenv} or None),
        timeout=a.test_timeout, run_id=run_id)                          # call 단계(Ant·Eclipse junit_runner)도 --test-timeout
    print(redact_text(out[-6000:])); print(redact_text(err[-2000:]), file=sys.stderr)
    if timed_out:
        print("❌ 테스트 타임아웃 (%ds) — 프로세스 그룹 종료, bbtg.run=%s 컨테이너 %d개 정리" % (a.test_timeout, run_id, len(leaked_on_timeout)))
        found, failed = sweep_overlays(cdir, run_id)                                       # 정리 먼저, 그다음 보고 (#1)
        if found or failed:
            print("⚠️  overlay 디렉터리 %s 정리 (지우지 못한 것: %s) — 프로세스 그룹 kill 로 removeOverlay 가 돌지 못했습니다" % (found, failed))
        if oschema:
            dropped = _drop()
            print("⚠️  레지스트리 테스트 스키마 %d개 DROP (실패 %s)" % (len(dropped["dropped"]), dropped["failed"] + dropped["rejected"]))
        sys.exit(EXIT_TESTS)
    ran, failures, errors, skipped = ctx.test_counts(out + err, invocation)   # 4-튜플 (coverage_tools 계약, 4d 모듈 인지)
    summary = summarize_runs(run_dir) if any(run_dir.glob("*.json")) else {"runs": 0}
    print("  배치 실행 %d회, summary=%s" % (summary.get("runs", 0), json.dumps(summary)))
    exit_code = EXIT_OK
    if ran is None:
        print("❌ 테스트 결과를 파싱할 수 없습니다 (surefire 요약/Gradle XML 없음) — 실행 로그를 확인하세요"); exit_code = EXIT_TESTS
    elif ran == 0:
        print("❌ 실행 건수 0 — 공허한 green 방지: 테스트가 선택되지 않았습니다 (클래스명/태스크 확인)"); exit_code = EXIT_TESTS
    elif rc != 0 or failures + errors:
        print("❌ 테스트 실패 (failures=%d errors=%d / %d)" % (failures, errors, ran)); exit_code = EXIT_TESTS
    if not a.no_coverage and exit_code == EXIT_OK:
        merged = merge_exec(run_exec_files(cdir / "jacoco-output", run_id), server_dir / "server-coverage.exec", cli)
        if merged == 0:
            print("❌ 배치 미실행 — 머지할 exec 가 없습니다 (테스트가 BatchLauncher 를 거치지 않았거나 JAVA_TOOL_OPTIONS 주입 실패)"); exit_code = EXIT_TESTS
        else:
            summary_cov = ctx.report(server_dir, cli, a.base_package)
            if summary_cov:
                print_summary(summary_cov, a.base_package)
            else:
                print("❌ 커버리지 리포트 생성 실패 (classes 디렉터리 없음 또는 jacoco report 오류) — 커버리지 게이트를 통과로 보지 않습니다"); exit_code = EXIT_TESTS
    ov_left, ov_failed = sweep_overlays(cdir, run_id)                                          # 정리 먼저(잔존 overlay 에는 테스트 DB 비밀번호가 있다), 그다음 보고
    rec_left = record_leaks(run_dir)
    if ov_left or rec_left:
        probe_left = [x for x in ov_left if Path(x).name.startswith("PROBE-")]                # 프로브 소유 — 지우지 않고 보고만 한다 (F15)
        tid_left = [x for x in ov_left if x not in probe_left]
        print("❌ 누수 검출: overlay 디렉터리 %s(정리함, 지우지 못한 것 %s), 프로브 overlay %s(보고만 함(지우지 않음) — run-batch-job --probe-forms 소유, 확인 뒤 직접 지우세요), leak 기록 %s"
              " — 테스트의 finally/@AfterEach 에서 BatchLauncher.removeOverlay 를 확인하세요" % (tid_left, ov_failed, probe_left, rec_left))
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
    leaked = leak_check(run_id)
    schemas, schema_err = schema_leaks(base, project_dir, run_id, oschema, a.db_admin_user, admin_password) if oschema else ([], None)
    if schemas:                                                   # 1회 실행형 F9 테스트 스키마 (REQ-595a) — 삭제하지 않고 보고만
        print("❌ 스키마 누수 검출 (이 run 의 잔존 스키마 %d개 — 삭제하지 않음, TestSchema.close()/drop() 경로를 확인하세요):" % len(schemas))
        for s in schemas:
            print("     %s" % s)
    if schema_err:
        print("❌ 스키마 누수 검사 실패 — 누수 0 으로 보지 않습니다: %s" % redact_text(schema_err))
    if schemas or schema_err:
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
    if leaked:
        print("❌ 누수 검출: bbtg.run=%s 컨테이너 %d개 잔존 → 정리함. 테스트의 타임아웃/정리 경로를 확인하세요" % (run_id, len(leaked)))
        exit_code = EXIT_LEAK if exit_code == EXIT_OK else exit_code
    elif not (schemas or schema_err):                            # 스키마 누수가 있으면 '누수 0' 이라고 말하지 않는다
        print("  ✅ 누수 0 (label=bbtg.run=%s%s)" % (run_id, (", 스키마 %s*" % schema_prefix(oschema["base"], run_id)) if oschema else ""))
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
