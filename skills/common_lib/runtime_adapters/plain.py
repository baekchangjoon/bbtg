"""Spring 없는 순수 Java 런타임 — 4a 는 분류(REQ-501c)만 쓴다. F5·F8·F9 는 4b·4c 가 이 어댑터에 붙인다."""
from __future__ import annotations

from common_lib.runtime_adapters.base import Evidence, NonBootAdapter


class PlainJava17Adapter(NonBootAdapter):
    id = "plain_java17"
    runtime = "plain"

    def matches(self, project):
        spring = "org.springframework" in project.build_text or any("org.springframework" in t for t in project.classes.values())
        if project.mains and not spring:
            return Evidence(10, ("main %s, Spring 의존성 없음" % project.mains[0].fqn,))
        return None
