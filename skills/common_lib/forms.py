"""형태 레지스트리 (spec §5) — 형태별 kind·수명·런타임·탐지 신호 리터럴과 미지원 사유 접두.

4b·4c 가 형태를 추가할 때 고칠 곳은 FORMS 한 곳이다(REQ-580b). 탐지기·실행기는 신호 리터럴을 여기서만 읽는다(형태 lint).
batch-map 에는 runtime·runtime_evidence·form·lifecycle 만 쓴다(family 는 레지스트리 속성 — 기존 판정 골든을 바꾸지 않는다).
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class Form:
    kind: str
    lifecycle: str
    family: str
    runtimes: tuple
    signals: dict = field(default_factory=dict)


_F2_SIGNALS = {
    "enable": ("@EnableBatchProcessing", "DefaultBatchConfiguration"),
    "contexts": ("AnnotationConfigApplicationContext", "ClassPathXmlApplicationContext", "GenericXmlApplicationContext"),
    "launcher_main": "org.springframework.batch.core.launch.support.CommandLineJobRunner",
    "launcher_simple": "CommandLineJobRunner",
    "unsupported_starters": ("JobOperator", "JobRegistry"),
    "xml_job_tags": ("batch:job", "job"),
}
_F6A_SIGNALS = {
    "post_construct": "PostConstruct",
    "runners": ("ApplicationRunner", "CommandLineRunner"),
    "ready_event": "ApplicationReadyEvent",
    "event_listener": "EventListener",
    "app_listener": "ApplicationListener",
    "pre_destroy": "PreDestroy",
    "order": "Order",
}
FORMS = {
    "F1": Form("batch_job", "terminating", "batch", ("boot",)),
    "F1r": Form("runner", "terminating", "batch", ("boot",)),
    "F2": Form("batch_job", "terminating", "batch", ("spring",), _F2_SIGNALS),
    "F4": Form("quartz_job", "resident", "scheduled", ("boot",)),
    "F6a": Form("resident_loop", "resident", "scheduled", ("boot",), _F6A_SIGNALS),
    "F6b": Form("scheduled_method", "resident", "scheduled", ("boot",)),
    "F6c": Form("scheduled_method", "resident", "scheduled", ("boot",)),
    # 4b·4c 가 F3·F5·F7·F8·F9 를 추가한다.
}
EXT_KINDS = ("message_listener", "db_job")
RESIDENT_KINDS = ("scheduled_method", "quartz_job", "resident_loop")


def signal(code: str, key: str):
    return FORMS[code].signals[key]
