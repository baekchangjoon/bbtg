"""형태 레지스트리 (spec §5) — 형태별 kind·수명·런타임·탐지 신호 리터럴과 미지원 사유 접두.

4b·4c 가 형태를 추가할 때 고칠 곳은 FORMS 한 곳이다(REQ-580b). 탐지기·실행기는 신호 리터럴을 여기서만 읽는다(형태 lint).
batch-map 에는 runtime·runtime_evidence·form·lifecycle 만 쓴다(family 는 레지스트리 속성 — 기존 판정 골든을 바꾸지 않는다).
"""
from __future__ import annotations

import ast
import re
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
    "exit_not_provided": "JOB_NOT_PROVIDED",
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
_F3_SIGNALS = {
    "factory_beans": ("SchedulerFactoryBean", "JobDetailFactoryBean", "CronTriggerFactoryBean", "SimpleTriggerFactoryBean"),
    "quartz_pkg": "org.springframework.scheduling.quartz",
}
_F5_SIGNALS = {
    "factory": "StdSchedulerFactory",
    "builders": ("JobBuilder", "TriggerBuilder", "CronScheduleBuilder", "SimpleScheduleBuilder"),
}
_EXEC_SIGNALS = {
    "executors": ("newScheduledThreadPool", "newSingleThreadScheduledExecutor"),
    "stpe_types": ("ScheduledExecutorService", "ScheduledThreadPoolExecutor"),
    "stpe_methods": ("schedule", "scheduleAtFixedRate", "scheduleWithFixedDelay"),
    "timer_type": "Timer",
    "timer_methods": ("schedule", "scheduleAtFixedRate"),
    "task_scheduler_types": ("TaskScheduler", "ThreadPoolTaskScheduler"),
    "configurer": "SchedulingConfigurer",
    "registrar_methods": ("addCronTask", "addFixedRateTask", "addFixedDelayTask", "addTriggerTask"),
}
FORMS = {
    "F1": Form("batch_job", "terminating", "batch", ("boot",)),
    "F1r": Form("runner", "terminating", "batch", ("boot",)),
    "F2": Form("batch_job", "terminating", "batch", ("spring",), _F2_SIGNALS),
    "F4": Form("quartz_job", "resident", "scheduled", ("boot",)),
    "F6a": Form("resident_loop", "resident", "scheduled", ("boot",), _F6A_SIGNALS),
    "F6b": Form("scheduled_method", "resident", "scheduled", ("boot",)),
    "F6c": Form("scheduled_method", "resident", "scheduled", ("boot",)),
    # 4b (spec §5.4): 비 Boot Quartz(F3 spring·F5 plain), Timer·Executor(F7 Boot·F8 plain). (kind, runtime) 쌍이 유일하므로 form_of 는 그대로다.
    "F3": Form("quartz_job", "resident", "scheduled", ("spring",), _F3_SIGNALS),
    "F5": Form("quartz_job", "resident", "scheduled", ("plain",), _F5_SIGNALS),
    "F7": Form("executor_task", "resident", "scheduled", ("boot",), _EXEC_SIGNALS),
    "F8": Form("executor_task", "resident", "scheduled", ("plain",), _EXEC_SIGNALS),
    # 4c 가 F9 를 추가한다.
}
EXT_KINDS = ("message_listener", "db_job")
ALL_KINDS = tuple(sorted({f.kind for f in FORMS.values()}))
RESIDENT_KINDS = tuple(sorted({f.kind for f in FORMS.values() if f.lifecycle == "resident"}))
LIST_BASE_KINDS = ("batch_job", "runner", "scheduled_method", "quartz_job")        # inspect-batch --list kinds 요약의 고정 키(그 밖은 개수 > 0 일 때만)
NONBOOT_RUNTIMES = ("spring", "plain")
TERMINATING_NONBOOT_KINDS = tuple(sorted({f.kind for f in FORMS.values()
                                          if f.lifecycle == "terminating" and set(f.runtimes) & set(NONBOOT_RUNTIMES)}))


def kinds_of(family: str) -> tuple:
    """그 family 의 FORMS kind 집합(정렬·중복 제거)."""
    return tuple(sorted({f.kind for f in FORMS.values() if f.family == family}))


def is_nonboot(entry: dict) -> bool:
    return entry.get("runtime") in NONBOOT_RUNTIMES


_METHOD_KEY_SUFFIX = "_methods"
_METHOD_KEYS = ("executors",)                    # Executors.newScheduledThreadPool( 처럼 호출로만 의미가 있는 키


def token_regex(token: str) -> str:
    """식별자 경계 정규식 — 형태 lint(runtime_adapters.lint)와 게이트가 같은 경계를 쓴다."""
    return r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(token)


def _is_method_key(key: str) -> bool:
    return key.endswith(_METHOD_KEY_SUFFIX) or key in _METHOD_KEYS


def signal_patterns(runtime: str, lifecycle=None) -> list:
    """그 runtime(·lifecycle) 형태들의 신호 정규식. 메서드 키는 `.name(` 호출, 그 밖은 식별자 경계.
    짧은 소문자 토큰("job")은 신호로 쓰기엔 너무 흔해 뺀다 — 6자 이상이거나 대문자로 시작하는 식별자(Timer)만."""
    pats = set()
    for f in FORMS.values():
        if runtime not in f.runtimes or (lifecycle is not None and f.lifecycle != lifecycle):
            continue
        for key, v in f.signals.items():
            for x in (v if isinstance(v, (tuple, list)) else [v]):
                if not isinstance(x, str):
                    continue
                if _is_method_key(key) and x.isidentifier():
                    pats.add(r"\.\s*%s\s*\(" % re.escape(x))
                elif len(x) >= 6 or (x[:1].isupper() and x.isidentifier()):
                    pats.add(token_regex(x))
    return [re.compile(p) for p in sorted(pats)]


def nonboot_signals_present(project: Path, runtime: str, lifecycle=None) -> bool:
    """그 runtime(·lifecycle)을 가진 형태의 신호가 src/main/**(java·xml·properties)에 하나라도 있는가.
    부분 문자열이 아니라 식별자 경계·메서드 호출로 맞추고, Java 주석은 가린다("scheduler" 주석·필드 이름은 신호가 아니다)."""
    patterns = signal_patterns(runtime, lifecycle)
    root = Path(project) / "src" / "main"
    if not patterns or not root.is_dir():
        return False
    from common_lib.dbjob_adapters.base import mask_java          # 지연 import — forms 는 import 시점 의존을 늘리지 않는다
    for path in sorted(root.rglob("*")):
        if path.suffix not in (".java", ".xml", ".properties") or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if path.suffix == ".java":
            text = mask_java(text, strings=False)
        elif path.suffix == ".xml":
            text = re.sub(r"<!--.*?-->", " ", text, flags=re.S)
        if any(p.search(text) for p in patterns):
            return True
    return False


def signal(code: str, key: str):
    return FORMS[code].signals[key]


REASON_PREFIXES_FORMS = ("runtime_unknown:", "form_unknown:", "config_source_dynamic:", "override_unverified:",
                         "trigger_unavailable:", "jdbc_url_hardcoded:", "quartz_sched_ambiguous:", "readiness_unknown:",
                         "build_unsupported:", "dialect_unsupported:", "external_url_hardcoded:")   # 마지막 3개: 4a 범위(Maven·MySQL/MariaDB·base URL 프로퍼티)
_DBJOB_JUDGE = Path(__file__).resolve().parent.parent / "inspect-batch" / "dbjob_judge.py"


def dbjob_prefixes() -> tuple:
    """3b dbjob_judge.REASON_PREFIXES — 모듈을 import 하지 않고 소스의 튜플 리터럴을 읽는다(부작용·순환 없음)."""
    tree = ast.parse(_DBJOB_JUDGE.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "REASON_PREFIXES" for t in node.targets):
            return tuple(ast.literal_eval(node.value))
    raise RuntimeError("dbjob_judge.REASON_PREFIXES 를 찾지 못함")


def all_prefixes() -> tuple:
    return REASON_PREFIXES_FORMS + dbjob_prefixes()


def check_reason(reason: str) -> str:
    if not isinstance(reason, str) or not reason.startswith(all_prefixes()):
        raise ValueError("닫힌 집합 밖의 사유 접두: %r" % (reason,))
    return reason


def add_reason(entry: dict, reason: str) -> dict:
    check_reason(reason)
    reasons = entry.setdefault("generation_reasons", [])
    if reason not in reasons:
        reasons.append(reason)
    entry["generation"] = "unsupported"
    return entry


SUPPORTED_DIALECTS = ("mysql", "mariadb")             # 4a F2 프로브·실행 범위 (spec E-7)
SUPPORTED_BUILDS = ("maven",)


def scope_reasons(build, dialect) -> list:
    """4a 범위 밖 사유 — 문구의 정본(inspect-batch·prepare-test-env·run-batch-job·--probe-forms 공용, #15). None 이면 그 축은 보지 않는다."""
    out = []
    if build is not None and build not in SUPPORTED_BUILDS:
        out.append("build_unsupported: %s build (4a F2 supports Maven only)" % build)
    if dialect is not None and dialect not in SUPPORTED_DIALECTS:
        out.append("dialect_unsupported: %s (4a F2 probe supports MySQL/MariaDB only)" % dialect)
    return out


def form_of(entry: dict, runtime) -> str:
    kind = entry.get("kind")
    if kind in EXT_KINDS:
        return "ext"
    if runtime is None:
        return "unknown"
    if kind == "scheduled_method":
        tk = entry.get("trigger_kind") or (entry.get("trigger") or {}).get("kind")
        code = {"scheduled.externalized": "F6b", "scheduled.hardcoded": "F6c"}.get(tk)   # trigger 없음·그 밖의 값은 조용히 F6c 로 보내지 않는다
        return code if code and runtime in FORMS[code].runtimes else "unknown"
    return next((c for c, f in FORMS.items() if f.kind == kind and runtime in f.runtimes), "unknown")


def annotate(entry: dict, rt: dict) -> dict:
    """runtime·runtime_evidence·form·lifecycle 을 기록한다(REQ-501·502). 판정 필드는 바꾸지 않는다(REQ-594)."""
    runtime = rt.get("runtime")
    entry["runtime"] = runtime or "unknown"
    entry["runtime_evidence"] = {"adapter": rt.get("adapter"), "score": rt.get("score", 0), "reasons": list(rt.get("reasons") or [])}
    form = form_of(entry, runtime)
    entry["form"] = form
    if form in FORMS:
        entry["lifecycle"] = FORMS[form].lifecycle
    else:
        entry["lifecycle"] = "resident" if form == "ext" or entry.get("kind") in RESIDENT_KINDS else "terminating"
    if form == "ext":                  # 3a/3b 진입점의 판정은 바꾸지 않는다(REQ-594) — runtime 미정이어도 사유를 붙이지 않는다
        return entry
    if rt.get("reason"):
        add_reason(entry, rt["reason"])
    elif form == "unknown":
        add_reason(entry, "form_unknown: kind %s is not supported on runtime %s" % (entry.get("kind"), runtime))
    return entry
