"""Boot 없이 Spring 컨텍스트를 직접 띄우는 런타임 (Spring Framework 6) — F2 의 main 해석과 classpath 전략."""
from __future__ import annotations

import re

from common_lib import forms
from common_lib.runtime_adapters.base import AmbiguousMain, Evidence, MainInfo, NonBootAdapter, match_brace

_CTX_NEW = re.compile(r"\bnew\s+(AnnotationConfigApplicationContext|ClassPathXmlApplicationContext|GenericXmlApplicationContext)\s*\(")
_CTX_ARGS = re.compile(r"\bnew\s+AnnotationConfigApplicationContext\s*\(|\.\s*register\s*\(")
_CLASS_LIT = re.compile(r"([\w.]+)\s*\.\s*class\b")
_IMPORT_ANN = re.compile(r"@Import\s*\(\s*(?:value\s*=\s*)?\{?([^)}]*)\}?\s*\)")
_JOB_CLASS = r"(?:[\w.]+\.)?Job\s*\.\s*class"                     # Job.class 또는 FQN …core.Job.class
_GETBEAN_LIT = re.compile(r"getBean\s*\(\s*\"([^\"]+)\"\s*,\s*%s\s*\)" % _JOB_CLASS)
_GETBEAN_ARG0 = re.compile(r"getBean\s*\(\s*args\s*\[\s*0\s*\]\s*,\s*%s\s*\)" % _JOB_CLASS)
_GETBEAN_ANY = re.compile(r"getBean\s*\([^;]*?,\s*%s\s*\)" % _JOB_CLASS)   # 첫 인자 종류와 무관한 getBean(…, Job.class) 호출


def job_getbean_calls(body: str) -> int:
    """main 본문의 getBean(…, Job.class) 호출 수 — 1 이 아니면 그 main 은 Job 을 정적으로 정하지 않는다."""
    return len(_GETBEAN_ANY.findall(body))


def xml_job_ids(project) -> dict:
    """{job id: classpath 상대 XML 경로} — 태그는 forms 레지스트리의 F2 신호."""
    tags = "|".join(re.escape(t) for t in forms.signal("F2", "xml_job_tags"))
    rx = re.compile(r"<(?:%s)\s+[^>]*\bid\s*=\s*\"([^\"]+)\"" % tags)
    out = {}
    for rel, text in sorted(project.xml.items()):
        for jid in rx.findall(text):
            out.setdefault(jid, rel)
    return out


def import_closure(project, fqn) -> set:
    """설정 클래스 + @Import 로 따라간 설정 클래스 FQN 집합."""
    todo, seen = [fqn], set()
    while todo:
        cur = todo.pop()
        if not cur or cur in seen or cur not in project.classes:
            continue
        seen.add(cur)
        for grp in _IMPORT_ANN.findall(project.classes[cur]):
            todo += [project.resolve(n, cur) for n in _CLASS_LIT.findall(grp)]
    return seen


def context_closure(project, main) -> set:
    """main 이 컨텍스트에 등록하는 설정 클래스(생성자·register 인자)와 그 @Import 폐포."""
    out = set()
    for m in _CTX_ARGS.finditer(main.body):
        args = main.body[m.end():match_brace(main.body, m.end() - 1)]
        for name in _CLASS_LIT.findall(args):
            out |= import_closure(project, project.resolve(name, main.fqn))
    return out


def _spring6_dep(build: str) -> bool:
    if "spring-context" not in build and "spring-batch-core" not in build:
        return False
    return bool(re.search(r"<spring(?:-framework)?\.version>\s*6\.", build) or re.search(r"spring-context</artifactId>\s*<version>\s*6\.", build))


class Spring6Adapter(NonBootAdapter):
    id = "spring6"
    runtime = "spring"

    def matches(self, project):
        reasons, score = [], 0
        for m in project.mains:
            c = _CTX_NEW.search(m.body)
            if c:
                reasons.append("main %s → new %s" % (m.fqn, c.group(1)))
                score = max(score, 10)
        if xml_job_ids(project) and "spring-batch-core" in project.build_text:
            reasons.append("XML Job + spring-batch-core (CommandLineJobRunner)")
            score = max(score, 8)
        if _spring6_dep(project.build_text):
            reasons.append("spring-context 6.x")
            score = max(score, 1)
        return Evidence(score, tuple(reasons)) if score else None

    def entry_main(self, project, entry):
        """F2 진입점의 실행 main (spec §6.2). XML → CommandLineJobRunner. JavaConfig → 그 설정을 컨텍스트에 올리고
        getBean("<이름>"|args[0], Job.class) 로 Job 을 꺼내는 main. 둘 이상이면 AmbiguousMain, 없으면 None.
        getBean(…, Job.class) 호출이 정확히 1개인 main 만 후보다 — 2개 이상이면 조건 분기로 Job 을 고르는 것이므로
        어느 Job 이 실행될지 정적으로 정할 수 없다(spec §6.2 "그 밖 → form_unknown:")."""
        job_arg = entry.get("job_arg") or entry["name"]
        if entry.get("xml"):
            return MainInfo(forms.signal("F2", "launcher_main"), "command_line_job_runner", "<xml> <jobId> k=v...", job_arg, entry["xml"])
        cands = []
        for m in project.mains:
            if entry.get("config_class") not in context_closure(project, m):
                continue
            if job_getbean_calls(m.body) != 1:
                continue
            lits = _GETBEAN_LIT.findall(m.body)
            if job_arg in lits:
                cands.append(MainInfo(m.fqn, "annotation_context", "k=v...", job_arg))
            elif not lits and _GETBEAN_ARG0.search(m.body):
                cands.append(MainInfo(m.fqn, "annotation_context", "<jobName> k=v...", job_arg))
        if len(cands) > 1:
            raise AmbiguousMain([c.main for c in cands])
        return cands[0] if cands else None
