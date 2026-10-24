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
    role: str            # reader | processor | writer | tasklet | runner | handler | scheduled | quartz | listener | dbjob | resident
                         # (4c cron_main: 상주형 resident, 1회 실행형 runner — 기존 어휘 재사용)


@dataclass
class EntryPoint:
    kind: str            # http | batch_job | runner | scheduled_method | quartz_job | message_listener | db_job | resident_loop | executor_task | cron_main
    name: str
    source_file: str
    start_methods: list = field(default_factory=list)
    inputs: list = field(default_factory=list)
    extra: dict = field(default_factory=dict)

    def file_stem(self) -> str:
        stored = self.extra.get("file_stem") if isinstance(self.extra, dict) else None
        if stored:
            return stored                                   # inspect-batch 가 저장한 값 우선 (scheduled '#'·quartz '.' 이름은 파생 규칙과 다름)
        return re.sub(r"[^A-Za-z0-9_.-]", "_", self.name)

    def pascal_name(self) -> str:
        stored = self.extra.get("pascal_name") if isinstance(self.extra, dict) else None
        if stored:
            return stored
        parts = [p for p in re.split(r"[^A-Za-z0-9]+", self.name) if p]
        return "".join(p[0].upper() + p[1:] for p in parts)


def kebab(text: str) -> str:
    """camelCase·약어·구분자 → kebab-case (`HTTPPoller-run` → `http-poller-run`, `my_group-job` → `my-group-job`).
    스케줄 진입점 file_stem 의 단일 정의 — inspect-batch 가 저장하고 derive-test-data 가 --entry 로 유도한다."""
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1-\2", text)
    return re.sub(r"[^A-Za-z0-9]+", "-", text).strip("-").lower()


def scheduled_file_stem(class_name: str, method: str) -> str:
    """@Scheduled 진입점 file_stem: <단순 클래스명>-<메서드> 의 kebab (FQN 이면 마지막 세그먼트만)."""
    return kebab("%s-%s" % (class_name.rsplit(".", 1)[-1], method))


def quartz_file_stem(group: str, name: str) -> str:
    """Quartz JobDetail file_stem: <group>-<name> 의 kebab."""
    return kebab("%s-%s" % (group, name))


def dbjob_file_stem(lib: str, name: str) -> str:
    """JobRunr recurring / db-scheduler task 진입점 file_stem: <lib>-<id> 의 kebab."""
    return kebab("%s-%s" % (lib, name))


def dbjob_pascal_name(lib: str, name: str) -> str:
    """DB 저장 잡 진입점 pascal_name(테스트 클래스 `<pascal_name>DbJobBlackBoxTest`)의 단일 정의. 원본 `<lib>-<id>` 를 비영숫자로 나눠
    조각마다 첫 글자만 대문자로 바꾼다(`dbscheduler-SEND_MAIL` → `DbschedulerSENDMAIL`). inspect-batch 가 batch-map 에 저장하고
    scan-test-assets 가 `--entry dbjob <lib>:<id>` 질의에 같은 함수로 유도한다."""
    return "".join(p[0].upper() + p[1:] for p in re.split(r"[^A-Za-z0-9]+", "%s-%s" % (lib, name)) if p)


def listener_file_stem(class_name: str, method: str) -> str:
    """@KafkaListener/@RabbitListener 진입점 file_stem: <단순 클래스명>-<메서드> 의 kebab."""
    return kebab("%s-%s" % (class_name.rsplit(".", 1)[-1], method))


# 4b 선택자 (spec §11.1): executor 정본 이름 `<RegistrarFQN>#<method>@<k>`, 비 Boot Quartz `<SCHED_NAME>/<group>.<name>`
EXECUTOR_SELECTOR_RE = re.compile(r"^[\w.$]+#\w+@\d+$")
QUARTZ_SCHED_SELECTOR_RE = re.compile(r"^[\w.$-]+/[\w-]+\.[\w.$-]+$")
# 4c 선택자 (spec §3.3): F9 정본 이름 `<main FQN>#<job method>@<k>` — EXECUTOR_SELECTOR_RE 와 같은 형식
CRON_SELECTOR_RE = re.compile(r"^[\w.$]+#\w+@\d+$")
CRON_SELECTOR_ERROR = '--entry 형식: "cron <main FQN>#<method>@<k>" (예: cron com.example.cu.ReportMain#settle@1)'


def find_batch_map(batch_map_dir, name: str):
    """진입점 이름(선택자) → (batch-map 경로, 내용) | None.

    파일 이름은 inspect-batch 가 저장한 file_stem 이므로 다시 만들지 않는다(spec §11.1 재조합 금지):
    index.json 의 같은 이름 행 file_stem 을 먼저 보고, 없으면 디렉터리의 batch-map 들에서 name 이 같은 것을 찾는다."""
    d = Path(batch_map_dir)
    if not d.is_dir():
        return None

    def _read(path):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("name") == name else None

    try:
        rows = json.loads((d / "index.json").read_text(encoding="utf-8")).get("entry_points") or []
    except (OSError, ValueError, AttributeError):
        rows = []
    for row in rows:
        stem = row.get("file_stem") if isinstance(row, dict) and row.get("name") == name else None
        data = _read(d / (stem + ".json")) if stem else None
        if data is not None:
            return d / (stem + ".json"), data
    for path in sorted(d.glob("*.json")):
        data = _read(path) if path.name != "index.json" else None
        if data is not None:
            return path, data
    return None


def _is_user_class(fqn: str) -> bool:
    return bool(fqn) and not fqn.startswith(FRAMEWORK_PREFIXES)


def load_batch_map(path) -> EntryPoint:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    kind = data.get("kind", "batch_job")
    starts = []
    if kind == "runner":
        r = data.get("runner", {})
        starts.append(StartMethod(r.get("class", ""), r.get("start_method", "run"), "runner"))
    elif kind == "scheduled_method":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "scheduled"))
    elif kind == "message_listener":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "listener"))
    elif kind == "db_job":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "dbjob"))
    elif kind == "resident_loop":
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "resident"))
            if sm.get("loop_method") and sm["loop_method"] != sm["method"]:
                starts.append(StartMethod(sm["class"], sm["loop_method"], "resident"))
    elif kind == "executor_task":                        # 4b F7·F8 (spec §5.4): 등록된 Runnable 본문, 없으면 등록 사이트 메서드
        task = data.get("task") or {}
        run = task.get("runnable") or {}
        site = task.get("site") or data.get("site") or {}
        cls, method = run.get("class") or site.get("class"), run.get("method") or site.get("method")
        if cls and method:
            starts.append(StartMethod(cls, method, "resident"))
    elif kind == "cron_main":                            # 4c F9 (spec §3.3): 작업 메서드, 상주형 resident / 1회 실행형 runner
        sm = data.get("start_method") or {}
        if sm.get("class") and sm.get("method"):
            starts.append(StartMethod(sm["class"], sm["method"], "runner" if data.get("lifecycle") == "terminating" else "resident"))
    elif kind == "quartz_job":
        sm = data.get("start_method") or {}
        qz = data.get("quartz") or {}
        cls = sm.get("class") or qz.get("job_class", "")
        method = sm.get("method") or ("executeInternal" if qz.get("job_class_kind") == "QuartzJobBean" else "execute")
        if cls:
            starts.append(StartMethod(cls, method, "quartz"))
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
