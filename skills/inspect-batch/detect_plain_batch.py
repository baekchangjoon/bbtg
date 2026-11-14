#!/usr/bin/env python3
"""F2 — Boot 없이 Spring 컨텍스트를 직접 띄우는 Spring Batch 진입점 탐지 (spec §6.2).

JavaConfig Job 은 1차 detect.analyze_job 으로 스텝·테이블을 분석하고, 실행 main·인자 형식·종료 코드·설정 주입 수단을 덧붙인다.
XML Job 은 <step>/<tasklet ref>/<chunk> 의 빈 참조를 <bean id class> 로 풀어 같은 모양의 batch-map 을 만든다.
형태 리터럴(XML 태그·런처·미지원 시작 API)은 common_lib.forms 의 F2 신호에서만 읽는다(형태 lint).
"""
from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common_lib import config_sources, forms  # noqa: E402
from common_lib.build_adapters import registry as build_registry  # noqa: E402
from common_lib.entry_point import EntryPoint  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import AmbiguousMain, match_brace, scan_project  # noqa: E402
from common_lib.runtime_adapters.spring import context_closure, import_closure, job_getbean_calls  # noqa: E402

LAST_WARNINGS: list = []

_detect = sys.modules.get("ib_detect")          # cli.py 가 먼저 로드한다; 단독 import 시 아래에서 로드
if _detect is None:
    _spec = importlib.util.spec_from_file_location("ib_detect", Path(__file__).with_name("detect.py"))
    _detect = importlib.util.module_from_spec(_spec)
    sys.modules["ib_detect"] = _detect
    _spec.loader.exec_module(_detect)

_SIG = forms.FORMS["F2"].signals
_TAGS = "|".join(re.escape(t) for t in _SIG["xml_job_tags"])
_XML_JOB = re.compile(r"<(%s)\s+([^>]*?\bid\s*=\s*\"([^\"]+)\"[^>]*)>(.*?)</\1\s*>" % _TAGS, re.S)
_XML_STEP = re.compile(r"<((?:\w+:)?step)\s+[^>]*\bid\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</\1\s*>", re.S)   # 접두 무관(batch:·기본 네임스페이스)
_XML_TASKLET_REF = re.compile(r"<(?:\w+:)?tasklet\s+[^>]*\bref\s*=\s*\"([^\"]+)\"")
_XML_CHUNK = re.compile(r"<(?:\w+:)?chunk\s+([^>]*?)/?>")
_XML_ATTR = re.compile(r"([\w-]+)\s*=\s*\"([^\"]*)\"")
_XML_BEAN = re.compile(r"<(?:\w+:)?bean\s+([^>]*)>")            # <bean>·<beans:bean> (batch 기본 네임스페이스 스타일)
_XML_PARAM = re.compile(r"#\{jobParameters\['([^']+)'\]\}")
_BEAN_ANN = r"@Bean\s*\(([^)]*)\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+|protected\s+)?[\w<>.,\s]+?\s+%s\s*\("
_BEAN_NAME = re.compile(r"\"([^\"]+)\"")
_EXIT_MAP = re.compile(r"System\s*\.\s*exit\s*\(\s*\w+\s*\.\s*getStatus\s*\(\s*\)\s*==\s*BatchStatus\s*\.\s*COMPLETED\s*\?\s*0\s*:\s*1\s*\)")
_CONVERT_ARGS = re.compile(r"\.\s*getJobParameters\s*\(")   # JobParametersConverter.getJobParameters(…args…) 관용구
_ADD_PARAM = re.compile(r"\.\s*add(?:String|Long|Double|Date|LocalDate|LocalDateTime|JobParameter)\s*\(")
_TABLE_PREFIX = re.compile(r"setTablePrefix\s*\(|table-prefix\s*=")
_STARTERS = re.compile(r"\b(?:%s)\b" % "|".join(re.escape(s) for s in _SIG["unsupported_starters"]))
_CLJR_EXIT = {"COMPLETED": 0, "FAILED": 1, _SIG["exit_not_provided"]: 2, "NO_SUCH_JOB": 2, "default": 1}
_LIST_KEYS = ("kind", "name", "bean_method", "source_file", "launch", "overrides", "probe", "generation", "generation_reasons")


def xml_jobs(project) -> dict:
    out = {}
    for rel, text in sorted(project.xml.items()):
        for m in _XML_JOB.finditer(text):
            out.setdefault(m.group(3), {"xml": rel, "body": m.group(4), "text": text})
    return out


def _resource_file(project, rel: str) -> Path:
    """classpath 상대 XML → 파일 경로. 레이아웃으로 스캔한 Project 는 그 리소스 루트들, 아니면 src/main/resources (4d §5.6)."""
    finder = getattr(project, "resource_path", None)
    return finder(rel) if callable(finder) else Path(project.root) / "src" / "main" / "resources" / rel


def build_id(root, opts=None):
    """빌드 id (4d P-8: build_adapters.registry.classify — HTTP 파이프라인의 빌드 판정 함수는 쓰지 않는다) — 빌드 파일이 없으면 None(범위 축을 보지 않는다)."""
    return build_registry.classify(Path(root), getattr(opts, "build", None), opts)["build"]


def xml_rows(project) -> list:
    return [{"kind": "batch_job", "name": jid, "xml": info["xml"], "source_file": str(_resource_file(project, info["xml"]))}
            for jid, info in sorted(xml_jobs(project).items())]


def _loop_body(body: str, close: int) -> str:
    """for (...) 헤더 뒤의 본문 — 중괄호 블록이면 그 블록, 아니면 다음 `;` 까지의 한 문장."""
    i = close + 1
    while i < len(body) and body[i].isspace():
        i += 1
    if i < len(body) and body[i] == "{":
        return body[i:match_brace(body, i) + 1]
    end = body.find(";", i)
    return body[i:(end + 1) if end >= 0 else len(body)]


def _forwards_args(body: str) -> bool:
    """main 이 args 를 도는 for 루프 안에서 JobParametersBuilder.addX 를 부르거나, args 를 JobParametersConverter.getJobParameters
    에 넘기면 k=v 를 전달한다고 본다 (spec §6.2). 정적 판정이 틀리면 §9.3 프로브가 잡는다."""
    for m in re.finditer(r"\bfor\s*\(", body):
        close = match_brace(body, m.end() - 1)
        if re.search(r"\bargs\b", body[m.end():close]) and _ADD_PARAM.search(_loop_body(body, close)):
            return True
    for m in _CONVERT_ARGS.finditer(body):
        if re.search(r"\bargs\b", body[m.end():match_brace(body, m.end() - 1)]):
            return True
    return False


def _config_and_bean_name(project, job: dict):
    src = Path(job["source_file"]).resolve()
    cfg = next((fqn for fqn, f in project.files.items() if Path(f).resolve() == src), None)
    m = re.search(_BEAN_ANN % re.escape(job.get("bean_method") or "__none__"), project.classes.get(cfg, "") if cfg else "")
    name = _BEAN_NAME.search(m.group(1)) if m else None
    return cfg, (name.group(1) if name else (job.get("bean_method") or job["name"]))


def _xml_beans(project, own: str) -> dict:
    """{bean id: class} — Job 이 있는 XML 을 먼저, 그다음 프로젝트의 다른 XML(<import resource> 대상 포함)을 본다. 같은 id 는 먼저 본 것이 이긴다."""
    beans = {}
    for rel in [own] + sorted(r for r in project.xml if r != own):
        for m in _XML_BEAN.finditer(project.xml.get(rel, "")):
            attrs = dict(_XML_ATTR.findall(m.group(1)))
            if attrs.get("id") and attrs.get("class"):
                beans.setdefault(attrs["id"], attrs["class"])
    return beans


def _analyze_xml_job(name: str, info: dict, project, src_root: Path) -> dict:
    S = _detect._safety()
    beans = _xml_beans(project, info["xml"])
    steps, tables_access, issues, axes, unresolved = [], {}, [], [], []

    def axis(pname, typ, evidence):
        if not any(a["name"] == pname for a in axes):
            axes.append({"axis": "job_parameter", "name": pname, "java_type": typ or "", "evidence": evidence})

    for _tag, sid, sbody in _XML_STEP.findall(info["body"]):
        step = {"name": sid, "type": "tasklet", "chunk_size": None}
        chunk, ref = _XML_CHUNK.search(sbody), _XML_TASKLET_REF.search(sbody)
        if chunk:
            attrs = dict(_XML_ATTR.findall(chunk.group(1)))
            step["type"] = "chunk"
            step["chunk_size"] = int(attrs["commit-interval"]) if attrs.get("commit-interval", "").isdigit() else None
            for role in ("reader", "processor", "writer"):
                cls = beans.get(attrs.get(role, ""), "")
                if not cls:
                    if attrs.get(role):
                        unresolved.append("%s %s=%s" % (sid, role, attrs[role]))
                    continue
                src = _detect._user_class_source(cls, src_root)
                step[role] = {"class": cls, "start_method": _detect._START_METHOD[role] if src else None, "bean_method": None,
                              "source_tables": _detect._source_tables(src, src_root) if src else []}
                for t in step[role]["source_tables"]:
                    tables_access[t] = "read_write"
                for typ, pname in _detect._JOBPARAM_CTX.findall(src or ""):
                    axis(pname, typ, "%s getJobParameters().get" % cls)
            issues.append("Step %s: XML chunk — 테이블 접근을 정적으로 판정하지 않음" % sid)
        elif ref:
            cls = beans.get(ref.group(1), "")
            if not cls:
                unresolved.append("%s tasklet ref=%s" % (sid, ref.group(1)))
            src = _detect._user_class_source(cls, src_root) if cls else None
            step["tasklet"] = {"class": cls, "start_method": "execute", "bean_method": None, "source": "",
                               "source_tables": _detect._source_tables(src, src_root) if src else []}
            for t in step["tasklet"]["source_tables"]:
                tables_access[t] = "read_write"
            for typ, pname in _detect._JOBPARAM_CTX.findall(src or ""):
                axis(pname, typ, "%s getJobParameters().get" % cls)
            issues.append("Step %s: 사용자 Tasklet %s — 테이블 접근을 정적으로 판정하지 않음" % (sid, cls or "?"))
        else:
            issues.append("Step %s: tasklet/chunk 를 해석하지 못함" % sid)
            unresolved.append("%s (no tasklet ref / chunk)" % sid)
        steps.append(step)
    for pname in _XML_PARAM.findall(info["text"]):
        axis(pname, "", "%s SpEL" % info["xml"])
    if not steps:
        issues.append("Job %s 에서 Step 을 하나도 해석하지 못함" % name)
    ep = EntryPoint(kind="batch_job", name=name, source_file=str(_resource_file(project, info["xml"])))
    job = {"kind": "batch_job", "name": name, "bean_method": None, "source_file": ep.source_file, "file_stem": ep.file_stem(), "pascal_name": ep.pascal_name(),
           "spring_batch_version": _detect._batch_version(project.build_text),
           "launch": {"property": None, "parameters_contract": {"validator": None, "required": [], "optional": [], "rejects_unknown": False}, "identity_param": None},
           "steps": steps, "parallel_hint": False, "input_axes": axes, "parallel_safety": {},
           "external_isolation": {"mode": "pending", "url_properties": [], "source": None}, "exit_code": {}, "warnings": []}
    job["parallel_safety"] = S.judge_parallel_safety(job, tables_access, issues)
    job["launch"]["identity_param"] = S.choose_identity_param(job)
    if unresolved:                     # fail closed: 스텝 클래스를 모르면 테이블·focal 을 정할 수 없다
        forms.add_reason(job, "trigger_unavailable: step bean class not resolved (%s)" % ", ".join(unresolved))
    return job


def _classpath(root) -> dict:
    """runtime.json 의 classpath 정보 스냅샷(정보용). 정본은 runtime.json 이다 — run-batch-job·--probe-forms 는 그 파일을 직접 읽는다.
    보통 순서(inspect → prepare-test-env)에서는 아직 runtime.json 이 없어 네 키가 null 이다."""
    p = Path(root) / ".bbtg" / "artifacts" / "test-env" / "runtime.json"
    try:
        data = json.loads(p.read_text(encoding="utf-8")) if p.is_file() else {}
    except (OSError, ValueError):
        data = {}
    return {k: data.get(k) for k in ("strategy", "jar", "lib_dir", "checks")}


def _dialect(index: dict, ovs: list, origins) -> str:
    """db_url 역할 값의 JDBC 방언 (없으면 None)."""
    for o in ovs:
        if o.get("role") == "db_url":
            m = re.match(r"jdbc:(\w+):", (config_sources.resolve(index, o["key"], origins) or {}).get("value") or "")
            if m:
                return m.group(1)
    return None


def list_row(job: dict) -> dict:
    row = {k: job[k] for k in _LIST_KEYS if job.get(k) is not None}
    if "launch" in row:
        row["launch"] = {"runtime_main": job["launch"]["runtime_main"]} if job["launch"].get("runtime_main") else {}
    return row


def analyze_plain_job(name: str, src_root: Path, parser, build: str, root, rt: dict, project=None, opts=None) -> dict:
    """F2 진입점 batch-map (spec §6.1·§6.2). 없는 Job 이면 detect.JobNotFound (cli 가 exit 1).
    project: 레이아웃으로 스캔한 Project(모듈 소스·리소스 루트, 4d §5.6) — None 이면 scan_project(root)(src/main/*). opts: BuildOptions(--build)."""
    LAST_WARNINGS.clear()
    project = project if project is not None else scan_project(root)
    adapter = (registry.by_runtime(rt.get("runtime") or "spring") or registry.by_runtime("spring"))()
    xmls = xml_jobs(project)
    if name in xmls:
        job = _analyze_xml_job(name, xmls[name], project, src_root)
        entry = {"name": name, "job_arg": name, "xml": xmls[name]["xml"]}
        origins, texts = {"xml:" + xmls[name]["xml"]}, [xmls[name]["text"]]
    else:
        job = _detect.analyze_job(name, src_root, parser, build)
        job["launch"]["property"] = None
        cfg, job_arg = _config_and_bean_name(project, job)
        entry = {"name": name, "job_arg": job_arg, "config_class": cfg}
        closure = import_closure(project, cfg) if cfg else set()
        origins = {str(project.files[c]) for c in closure}
        texts = [project.classes[c] for c in sorted(closure)]
    job["launch"]["job_parameters"] = sorted({a["name"] for a in job.get("input_axes", []) if a.get("axis") == "job_parameter"})
    job.setdefault("generation", "supported")
    job.setdefault("generation_reasons", [])
    job["probe"] = {"required": True, "verified": None}
    job["exit_code"] = {"generator": "none", "note": "main 의 종료 코드 매핑을 정적으로 확인하지 못함 — 비0 exit 를 기대하지 않는다"}
    job["classpath"] = _classpath(root)
    for reason in forms.scope_reasons(build_id(root, opts), None):   # G-I1: 지원 빌드 밖이면 사유 (4d: Maven·Gradle·Ant·Eclipse — 문구 정본 forms, #15)
        forms.add_reason(job, reason)
    try:
        main = adapter.entry_main(project, entry)
    except AmbiguousMain as exc:
        forms.add_reason(job, "runtime_unknown: %s" % exc)
        return job
    if main is None:
        starters = sorted(m.fqn for m in project.mains if _STARTERS.search(m.body))
        cond = sorted(m.fqn for m in project.mains if entry.get("config_class") in context_closure(project, m) and job_getbean_calls(m.body) > 1)
        if starters:
            why = "launched only via %s (%s)" % ("/".join(_SIG["unsupported_starters"]), ", ".join(starters))
        elif cond:
            why = "main selects the job conditionally (%s)" % ", ".join(cond)
        else:
            why = "no main launches job %s" % name
        forms.add_reason(job, "form_unknown: " + why)
        return job
    job["launch"]["runtime_main"] = main.to_json()
    main_src = next((m for m in project.mains if m.fqn == main.main), None)
    if main_src is not None:
        origins.add(str(main_src.path))
        texts.append(project.classes.get(main.main, ""))
    if main.style == "command_line_job_runner":
        job["exit_code"] = {"generator": _SIG["launcher_simple"], "mapping": dict(_CLJR_EXIT),
                            "note": "SimpleJvmExitCodeMapper (spring-batch-core 5.1) — exit 1 이 FAILED 인지 기동 실패인지는 상관 행 유무로 가른다. "
                                    "%s·NO_SUCH_JOB 의 2 는 매퍼 문서값이며 실측(5.1)에서 없는 Job 이름은 exit 1 이다 — exit 2 를 단언하지 않는다" % _SIG["exit_not_provided"]}
    elif main_src is not None and _EXIT_MAP.search(main_src.body):
        job["exit_code"] = {"generator": "System.exit", "mapping": {"COMPLETED": 0, "otherwise": 1}, "note": "main 의 System.exit(status == COMPLETED ? 0 : 1)"}
    if main.style != "command_line_job_runner" and (main_src is None or not _forwards_args(main_src.body)):
        forms.add_reason(job, "trigger_unavailable: main does not forward key=value args to JobParameters (%s)" % main.main)
    # F2 실행기(run-batch-job·--probe-forms)는 env 주입을 하지 않는다 → System.getenv 를 출처로 보지 않는다(4a 판정 유지, fail closed)
    index = config_sources.scan(project, sysenv=False)
    ovs = config_sources.overrides(index, config_sources.keys_used(texts, sysenv=False), adapter, origins)
    job["overrides"] = ovs
    for reason in config_sources.entry_reasons(index, origins, ovs):
        forms.add_reason(job, reason)
    for reason in forms.scope_reasons(None, _dialect(index, ovs, origins)):   # G-I2: 프로브·메타 DDL 이 MySQL 계열 전용
        forms.add_reason(job, reason)
    urls = [o["key"] for o in ovs if o["role"] == "base_url"]
    if urls:
        job["external_isolation"] = {"mode": "url_prefix", "url_properties": urls, "source": "config_sources"}
    if any(_TABLE_PREFIX.search(t or "") for t in texts):
        job["warnings"].append("Spring Batch 메타 테이블 접두 변경(tablePrefix)은 지원하지 않는다 — 기본 BATCH_ 테이블로 판정한다")
    return job
