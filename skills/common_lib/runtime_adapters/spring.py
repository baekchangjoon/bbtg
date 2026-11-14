"""Boot 없이 Spring 컨텍스트를 직접 띄우는 런타임 (Spring Framework 6) — F2 의 main 해석과 classpath 전략."""
from __future__ import annotations

import re

from common_lib import forms
from common_lib.runtime_adapters import versions
from common_lib.runtime_adapters.base import AmbiguousMain, Evidence, MainInfo, NonBootAdapter, match_brace
from common_lib.runtime_adapters.patterns import GENERIC_CONTEXT, NONBOOT_CTX_NEW as _CTX_NEW   # 비 Boot 컨텍스트 생성 정본 (spec §3.5)

_ANNOTATION_STYLE_CONTEXTS = ("AnnotationConfigApplicationContext", GENERIC_CONTEXT)   # 클래스 등록형(register/refresh) — XML 위치를 받지 않는다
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


LAST_REASON = versions.SPRING_VERSION_REASON   # 비 Boot 컨텍스트 증거가 있는데 Spring5·6 어댑터가 모두 None 일 때 registry 가 reason 으로 낸다


def _has(project, artifact: str) -> bool:
    return artifact in project.dependencies or artifact in project.build_text


def _spring_gate(project) -> tuple:
    """(메이저, 명시 여부). 명시 = 의존·속성·BOM·jar 이름 증거. Boot 관리 버전은 명시 증거가 없을 때만 추정한다 —
    Boot 3 → Spring 6, Boot 2 → Spring 5 (Boot 부모가 Spring 버전을 정한다)."""
    major = versions.spring_major(project.build_text, project.dependencies, project.jar_names)
    if major is not None:
        return major, True
    boot, source = versions.boot_major(project.build_text, project.dependencies, project.boot_major_flag)
    if boot is not None and source != "user_flag":
        return boot + 3, False
    return None, False


class Spring6Adapter(NonBootAdapter):
    id = "spring6"
    runtime = "spring"
    major = 6

    def _evidence(self, project) -> tuple:
        reasons, score = [], 0
        for m in project.mains:
            c = _CTX_NEW.search(m.body)
            if c:
                reasons.append("main %s → new %s" % (m.fqn, c.group(1)))
                score = max(score, 10)
        if xml_job_ids(project) and _has(project, "spring-batch-core"):
            reasons.append("XML Job + spring-batch-core (CommandLineJobRunner)")
            score = max(score, 8)
        return reasons, score

    def matches(self, project):
        major, explicit = _spring_gate(project)
        if major is not None and major != self.major:
            return None
        reasons, score = self._evidence(project)
        if major == self.major and explicit and (_has(project, "spring-context") or _has(project, "spring-batch-core")):
            reasons.append("spring-context %d.x" % self.major)
            score = max(score, 1)
        if major is None:
            return None            # 버전 불명 — registry 가 LAST_REASON 을 낸다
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

    def resident_main(self, project, entry):
        """F3 상주 진입점의 main (spec §5.5): 컨텍스트(AnnotationConfig·ClassPathXml·GenericXml·Generic)를 만드는 main 중 그 컨텍스트가
        대상 SchedulerFactoryBean 을 정의한 설정 클래스(entry["config_class"]) 또는 XML(entry["xml"])에 닿는 것.
        CommandLineJobRunner 를 부르는 main 은 종료형 배치 런처이므로 뺀다. 둘 이상이면 AmbiguousMain, 없으면 None."""
        target_cls, target_xml = entry.get("config_class"), _norm_xml(entry.get("xml"))
        if not target_cls and not target_xml:
            return None
        runner = forms.signal("F2", "launcher_simple")
        cands = []
        for m in project.mains:
            ctx = _CTX_NEW.search(m.body)
            if not ctx or re.search(r"\b%s\b" % re.escape(runner), m.body):
                continue
            classes, xmls = resident_closure(project, m)
            if (target_cls and target_cls in classes) or (target_xml and target_xml in xmls):
                style = "annotation_context" if ctx.group(1) in _ANNOTATION_STYLE_CONTEXTS else "xml_context"
                cands.append(MainInfo(m.fqn, style, ""))
        if len(cands) > 1:
            raise AmbiguousMain([c.main for c in cands])
        return cands[0] if cands else None


_XML_CTX_ARGS = re.compile(r"\bnew\s+(?:ClassPathXmlApplicationContext|GenericXmlApplicationContext)\s*\(")
_STR_LIT = re.compile(r"\"([^\"]*)\"")
_COMPONENT_SCAN = re.compile(r"@ComponentScan\b\s*(\(([^)]*)\))?")
_IMPORT_RESOURCE = re.compile(r"@ImportResource\s*\(([^)]*)\)")
_XML_IMPORT = re.compile(r"<import\s+[^>]*\bresource\s*=\s*\"([^\"]+)\"")
_XML_SCAN = re.compile(r"<context:component-scan\s+[^>]*\bbase-package\s*=\s*\"([^\"]+)\"")
_XML_BEAN_CLASS = re.compile(r"<bean\s+[^>]*\bclass\s*=\s*\"([\w.$]+)\"")


def _norm_xml(loc):
    if not loc:
        return None
    loc = loc.strip()
    for prefix in ("classpath*:", "classpath:"):
        if loc.startswith(prefix):
            loc = loc[len(prefix):]
            break
    return loc.lstrip("/")


def _xml_rel(base_rel, loc):
    """XML <import resource> 위치 → classpath 상대 경로. classpath: 접두가 없으면 그 XML 파일 기준 상대 경로다."""
    raw = loc.strip()
    if raw.startswith("classpath"):
        return _norm_xml(raw)
    parent = base_rel.rsplit("/", 1)[0] + "/" if "/" in base_rel else ""
    return _norm_xml(parent + raw)


def _in_packages(project, pkgs) -> set:
    return {f for f in project.classes for p in pkgs if p and (f == p or f.startswith(p + "."))}


def resident_closure(project, main) -> tuple:
    """main 이 띄우는 컨텍스트가 닿는 (설정 클래스 FQN 집합, classpath XML 집합) — @Import·@ComponentScan·@ImportResource·
    XML <import>·<context:component-scan>·<bean class> 를 따라간다(spec §5.5)."""
    todo_cls, todo_xml, pkgs = [], [], []
    for m in _CTX_ARGS.finditer(main.body):
        args = main.body[m.end():match_brace(main.body, m.end() - 1)]
        todo_cls += [project.resolve(n, main.fqn) for n in _CLASS_LIT.findall(args)]
        pkgs += [s for s in _STR_LIT.findall(args) if re.fullmatch(r"[\w.]+", s) and not s.endswith(".xml")]
    for m in _XML_CTX_ARGS.finditer(main.body):
        args = main.body[m.end():match_brace(main.body, m.end() - 1)]
        todo_xml += [_norm_xml(s) for s in _STR_LIT.findall(args) if s.strip().endswith(".xml")]
    todo_cls += sorted(_in_packages(project, pkgs))
    classes, xmls = set(), set()
    while todo_cls or todo_xml:
        if todo_cls:
            cur = todo_cls.pop()
            if not cur or cur in classes or cur not in project.classes:
                continue
            classes.add(cur)
            text = project.classes[cur]
            for grp in _IMPORT_ANN.findall(text):
                todo_cls += [project.resolve(n, cur) for n in _CLASS_LIT.findall(grp)]
            for scan in _COMPONENT_SCAN.finditer(text):
                scan_pkgs = _STR_LIT.findall(scan.group(2) or "") or [cur.rsplit(".", 1)[0] if "." in cur else ""]
                todo_cls += sorted(_in_packages(project, scan_pkgs))
            for grp in _IMPORT_RESOURCE.findall(text):
                todo_xml += [_norm_xml(s) for s in _STR_LIT.findall(grp)]
            continue
        rel = todo_xml.pop()
        if not rel or rel in xmls:
            continue
        xmls.add(rel)
        text = project.xml.get(rel, "")
        todo_xml += [_xml_rel(rel, loc) for loc in _XML_IMPORT.findall(text)]
        todo_cls += sorted(_in_packages(project, [p.strip() for grp in _XML_SCAN.findall(text) for p in grp.split(",")]))
        todo_cls += [c for c in _XML_BEAN_CLASS.findall(text) if c in project.classes]
    return classes, xmls


class Spring5Adapter(Spring6Adapter):
    """Spring Framework 5 — Spring 6 와 같은 증거를 모으되 메이저 5(관문)일 때만 선택된다. 탐지는 javax.annotation 도 forms 가 이미 잡는다."""
    id = "spring5"
    runtime = "spring"
    major = 5
