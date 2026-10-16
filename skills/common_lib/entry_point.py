#!/usr/bin/env python3
"""진입점(EntryPoint) 모델 — http 핸들러 / Spring Batch Job / 단발 Runner 를 한 모델로 표현한다.

dependency-map·plan-tests·find-external-calls 는 "분석을 시작할 메서드 집합"만 필요하므로
이 모델만으로 재사용된다 (spec §3.1).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

# Spring Batch 프레임워크 구현체는 분석 대상이 아니다 — 사용자 코드 시작점만 start_methods 에 넣는다.
FRAMEWORK_PREFIXES = ("org.springframework.", "org.mybatis.spring.batch.", "jakarta.", "java.")


@dataclass
class InputAxis:
    axis: str            # job_parameter | program_arg | input_table | property
    name: str
    java_type: str = ""
    evidence: str = ""


@dataclass
class StartMethod:
    class_fqn: str
    method_name: str
    role: str            # reader | processor | writer | tasklet | runner | handler


@dataclass
class EntryPoint:
    kind: str            # http | batch_job | runner
    name: str
    source_file: str
    start_methods: list = field(default_factory=list)
    inputs: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def file_stem(self) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]", "_", self.name)

    def pascal_name(self) -> str:
        parts = [p for p in re.split(r"[^A-Za-z0-9]+", self.name) if p]
        return "".join(p[0].upper() + p[1:] for p in parts)


def _is_user_class(fqn: str) -> bool:
    return bool(fqn) and not fqn.startswith(FRAMEWORK_PREFIXES)


def load_batch_map(path) -> EntryPoint:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    kind = data.get("kind", "batch_job")
    starts = []
    if kind == "runner":
        r = data.get("runner", {})
        starts.append(StartMethod(r.get("class", ""), r.get("start_method", "run"), "runner"))
    else:
        for step in data.get("steps", []):
            if step.get("type") == "tasklet":
                t = step.get("tasklet", {})
                if _is_user_class(t.get("class", "")):
                    starts.append(StartMethod(t["class"], t.get("start_method") or "execute", "tasklet"))
                continue
            for role in ("reader", "processor", "writer"):
                comp = step.get(role) or {}
                cls = comp.get("class", "")
                if _is_user_class(cls) and comp.get("start_method"):
                    starts.append(StartMethod(cls, comp["start_method"], role))
    inputs = [InputAxis(i.get("axis", ""), i.get("name", ""), i.get("java_type", ""), i.get("evidence", ""))
              for i in data.get("input_axes", [])]
    extra = {k: v for k, v in data.items() if k not in ("kind", "name", "source_file", "input_axes")}
    return EntryPoint(kind=kind, name=data.get("name", ""), source_file=data.get("source_file", ""),
                      start_methods=starts, inputs=inputs, extra=extra)


def entry_point_from_http(controller_class: str, http_method: str, path: str, handler: str,
                          source_file: str) -> EntryPoint:
    return EntryPoint(kind="http", name="%s %s" % (http_method, path), source_file=source_file,
                      start_methods=[StartMethod(controller_class, handler, "handler")],
                      inputs=[], extra={})
