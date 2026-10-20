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
from common_lib.coverage_tools import detect_build_system  # noqa: E402
from common_lib.entry_point import EntryPoint  # noqa: E402
from common_lib.runtime_adapters import registry  # noqa: E402
from common_lib.runtime_adapters.base import AmbiguousMain, match_brace, scan_project  # noqa: E402
from common_lib.runtime_adapters.spring import import_closure  # noqa: E402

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
_XML_STEP = re.compile(r"<(?:batch:)?step\s+[^>]*\bid\s*=\s*\"([^\"]+)\"[^>]*>(.*?)</(?:batch:)?step\s*>", re.S)
_XML_TASKLET_REF = re.compile(r"<(?:batch:)?tasklet\s+[^>]*\bref\s*=\s*\"([^\"]+)\"")
_XML_CHUNK = re.compile(r"<(?:batch:)?chunk\s+([^>]*?)/?>")
_XML_ATTR = re.compile(r"([\w-]+)\s*=\s*\"([^\"]*)\"")
_XML_BEAN = re.compile(r"<bean\s+([^>]*)>")
_XML_PARAM = re.compile(r"#\{jobParameters\['([^']+)'\]\}")
_BEAN_ANN = r"@Bean\s*\(([^)]*)\)\s*(?:@\w+(?:\([^)]*\))?\s*)*(?:public\s+|protected\s+)?[\w<>.,\s]+?\s+%s\s*\("
_BEAN_NAME = re.compile(r"\"([^\"]+)\"")
_EXIT_MAP = re.compile(r"System\s*\.\s*exit\s*\(\s*\w+\s*\.\s*getStatus\s*\(\s*\)\s*==\s*BatchStatus\s*\.\s*COMPLETED\s*\?\s*0\s*:\s*1\s*\)")
_ADD_PARAM = re.compile(r"\.\s*add(?:String|Long|Double|Date|LocalDate|LocalDateTime|JobParameter)\s*\(")
_TABLE_PREFIX = re.compile(r"setTablePrefix\s*\(|table-prefix\s*=")
_STARTERS = re.compile(r"\b(?:%s)\b" % "|".join(re.escape(s) for s in _SIG["unsupported_starters"]))
_CLJR_EXIT = {"COMPLETED": 0, "FAILED": 1, "JOB_NOT_PROVIDED": 2, "NO_SUCH_JOB": 2, "default": 1}
_LIST_KEYS = ("kind", "name", "bean_method", "source_file", "launch", "overrides", "probe", "generation", "generation_reasons")


def xml_jobs(project) -> dict:
    out = {}
    for rel, text in sorted(project.xml.items()):
        for m in _XML_JOB.finditer(text):
            out.setdefault(m.group(3), {"xml": rel, "body": m.group(4), "text": text})
    return out


def xml_rows(project) -> list:
    res = Path(project.root) / "src" / "main" / "resources"
    return [{"kind": "batch_job", "name": jid, "xml": info["xml"], "source_file": str(res / info["xml"])} for jid, info in sorted(xml_jobs(project).items())]


def _forwards_args(body: str) -> bool:
    """main 이 args 를 도는 for 루프 안에서 JobParametersBuilder.addX 를 부르면 k=v 를 전달한다고 본다 (spec §6.2)."""
    for m in re.finditer(r"\bfor\s*\(", body):
        close = match_brace(body, m.end() - 1)
        if not re.search(r"\bargs\b", body[m.end():close]):
            continue
        brace = body.find("{", close)
        if brace >= 0 and _ADD_PARAM.search(body[brace:match_brace(body, brace) + 1]):
            return True
    return False


def _config_and_bean_name(project, job: dict):
    src = Path(job["source_file"]).resolve()
    cfg = next((fqn for fqn, f in project.files.items() if Path(f).resolve() == src), None)
    m = re.search(_BEAN_ANN % re.escape(job.get("bean_method") or "__none__"), project.classes.get(cfg, "") if cfg else "")
    name = _BEAN_NAME.search(m.group(1)) if m else None
    return cfg, (name.group(1) if name else (job.get("bean_method") or job["name"]))


def _xml_beans(text: str) -> dict:
    beans = {}
    for m in _XML_BEAN.finditer(text):
        attrs = dict(_XML_ATTR.findall(m.group(1)))
        if attrs.get("id") and attrs.get("class"):
            beans[attrs["id"]] = attrs["class"]
    return beans


def _analyze_xml_job(name: str, info: dict, project, src_root: Path) -> dict:
    S = _detect._safety()
    beans = _xml_beans(info["text"])
    steps, tables_access, issues, axes = [], {}, [], []

    def axis(pname, typ, evidence):
        if not any(a["name"] == pname for a in axes):
            axes.append({"axis": "job_parameter", "name": pname, "java_type": typ or "", "evidence": evidence})

    for sid, sbody in _XML_STEP.findall(info["body"]):
        step = {"name": sid, "type": "tasklet", "chunk_size": None}
        chunk, ref = _XML_CHUNK.search(sbody), _XML_TASKLET_REF.search(sbody)
        if chunk:
            attrs = dict(_XML_ATTR.findall(chunk.group(1)))
            step["type"] = "chunk"
            step["chunk_size"] = int(attrs["commit-interval"]) if attrs.get("commit-interval", "").isdigit() else None
            for role in ("reader", "processor", "writer"):
                cls = beans.get(attrs.get(role, ""), "")
                if not cls:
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
            src = _detect._user_class_source(cls, src_root)
            step["tasklet"] = {"class": cls, "start_method": "execute", "bean_method": None, "source": "",
                               "source_tables": _detect._source_tables(src, src_root) if src else []}
            for t in step["tasklet"]["source_tables"]:
                tables_access[t] = "read_write"
            for typ, pname in _detect._JOBPARAM_CTX.findall(src or ""):
                axis(pname, typ, "%s getJobParameters().get" % cls)
            issues.append("Step %s: 사용자 Tasklet %s — 테이블 접근을 정적으로 판정하지 않음" % (sid, cls or "?"))
        else:
            issues.append("Step %s: tasklet/chunk 를 해석하지 못함" % sid)
        steps.append(step)
    for pname in _XML_PARAM.findall(info["text"]):
        axis(pname, "", "%s SpEL" % info["xml"])
    if not steps:
        issues.append("Job %s 에서 Step 을 하나도 해석하지 못함" % name)
    ep = EntryPoint(kind="batch_job", name=name, source_file=str(Path(project.root) / "src" / "main" / "resources" / info["xml"]))
    job = {"kind": "batch_job", "name": name, "bean_method": None, "source_file": ep.source_file, "file_stem": ep.file_stem(), "pascal_name": ep.pascal_name(),
           "spring_batch_version": _detect._batch_version(project.build_text),
           "launch": {"property": None, "parameters_contract": {"validator": None, "required": [], "optional": [], "rejects_unknown": False}, "identity_param": None},
           "steps": steps, "parallel_hint": False, "input_axes": axes, "parallel_safety": {},
           "external_isolation": {"mode": "pending", "url_properties": [], "source": None}, "exit_code": {}, "warnings": []}
    job["parallel_safety"] = S.judge_parallel_safety(job, tables_access, issues)
    job["launch"]["identity_param"] = S.choose_identity_param(job)
    return job


def _classpath(root) -> dict:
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


def analyze_plain_job(name: str, src_root: Path, parser, build: str, root, rt: dict) -> dict:
    """F2 진입점 batch-map (spec §6.1·§6.2). 없는 Job 이면 detect.JobNotFound (cli 가 exit 1)."""
    LAST_WARNINGS.clear()
    project = scan_project(root)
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
    job["exit_code"] = {"generator": "none", "note": "main 이 종료 코드를 BatchStatus 에 매핑하지 않음 — 비0 exit 를 기대하지 않는다"}
    job["classpath"] = _classpath(root)
    for reason in forms.scope_reasons(detect_build_system(Path(root)), None):   # G-I1: 4a 의 classpath 수집·패키징은 Maven 전용 (문구 정본 forms, #15)
        forms.add_reason(job, reason)
    try:
        main = adapter.entry_main(project, entry)
    except AmbiguousMain as exc:
        forms.add_reason(job, "runtime_unknown: %s" % exc)
        return job
    if main is None:
        starters = sorted(m.fqn for m in project.mains if _STARTERS.search(m.body))
        why = ("launched only via %s (%s)" % ("/".join(_SIG["unsupported_starters"]), ", ".join(starters))) if starters else "no main launches job %s" % name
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
                                    "JOB_NOT_PROVIDED·NO_SUCH_JOB 의 2 는 매퍼 문서값이며 실측(5.1)에서 없는 Job 이름은 exit 1 이다 — exit 2 를 단언하지 않는다"}
    elif main_src is not None and _EXIT_MAP.search(main_src.body):
        job["exit_code"] = {"generator": "System.exit", "mapping": {"COMPLETED": 0, "otherwise": 1}, "note": "main 의 System.exit(status == COMPLETED ? 0 : 1)"}
    if main.style != "command_line_job_runner" and (main_src is None or not _forwards_args(main_src.body)):
        forms.add_reason(job, "trigger_unavailable: main does not forward key=value args to JobParameters (%s)" % main.main)
    index = config_sources.scan(project)
    ovs = config_sources.overrides(index, config_sources.keys_used(texts), adapter, origins)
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
