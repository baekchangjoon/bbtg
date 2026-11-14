"""Spring 없는 순수 Java 런타임 — 4a 는 분류(REQ-501c)만 쓴다. 4b 는 F5·F8 상주형 main 선택(resident_main)을 붙인다. F9 는 4c."""
from __future__ import annotations

import re

from common_lib.runtime_adapters.base import AmbiguousMain, Evidence, MainInfo, NonBootAdapter


def entry_site(entry: dict) -> dict:
    """상주 진입점의 등록 위치 {class, method} — F8 task.site, 그 밖 site, F5 quartz.site 순."""
    return (entry.get("task") or {}).get("site") or entry.get("site") or (entry.get("quartz") or {}).get("site") or {}


class PlainJavaAdapter(NonBootAdapter):
    id = "plain_java17"
    runtime = "plain"

    def matches(self, project):
        spring = "org.springframework" in project.build_text or any("org.springframework" in t for t in project.classes.values())
        if project.mains and not spring:
            return Evidence(10, ("main %s, Spring 의존성 없음" % project.mains[0].fqn,))
        return None

    def resident_main(self, project, entry):
        """F5·F8 상주 진입점의 main (spec §5.5): 대상 사이트(또는 scheduleJob)를 포함하는 메서드가 main 이면 그 클래스,
        아니면 그 메서드를 직접 부르는 main(1단계). 다른 클래스의 main 은 사이트 클래스 이름을 참조할 때만 호출로 본다.
        둘 이상이면 AmbiguousMain, 없으면 None."""
        site = entry_site(entry)
        cls, method = site.get("class"), site.get("method")
        if not cls or not method:
            return None
        if method == "main" and any(m.fqn == cls for m in project.mains):
            return MainInfo(cls, "plain", "")
        simple = cls.rsplit(".", 1)[-1]
        call = re.compile(r"(?<![\w.])(?:[\w.]+\s*\.\s*|new\s+[\w.]+\s*\([^()]*\)\s*\.\s*)?%s\s*\(" % re.escape(method))
        cands = []
        for m in project.mains:
            if not call.search(m.body):
                continue
            if m.fqn == cls or re.search(r"\b%s\b" % re.escape(simple), m.body):
                cands.append(MainInfo(m.fqn, "plain", ""))
        if len(cands) > 1:
            raise AmbiguousMain([c.main for c in cands])
        return cands[0] if cands else None


PlainJava17Adapter = PlainJavaAdapter   # 별칭 유지 (R-13: id "plain_java17" 도 골든·runtime.json 호환을 위해 그대로)
