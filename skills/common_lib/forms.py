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
    signal_runtimes: tuple = ()        # 신호(게이트·lint)를 내는 runtime — 비면 runtimes 와 같다 (4d Task 20: F9 신호는 plain 만)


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
# 4c (spec §3.1): F9 는 라이브러리 토큰만 신호로 둔다 — hand_rolled·one_shot 은 흔한 시각 API·main 이라 신호가 아니다(탐지 결과로 판정).
_F9_SIGNALS = {
    "cronutils_execution_time": "com.cronutils.model.time.ExecutionTime",
    "cron4j_scheduler": "it.sauronsoftware.cron4j.Scheduler",
}
# 신호가 아닌 F9 인식기 입력(Task 7): 그 앱이 plain 이면 지원하지 않는 크론 토큰. signals 에 두지 않아 게이트·lint 에 쓰이지 않는다.
F9_UNKNOWN_TOKENS = {"spring_cron_expression": "org.springframework.scheduling.support.CronExpression"}
PER_ENTRY = "per_entry"            # 엔트리마다 탐지기가 lifecycle(resident·terminating)을 기록하는 form 의 레지스트리 lifecycle
ENTRY_LIFECYCLES = ("resident", "terminating")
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
    # 4c (spec §3.1): plain Java main 크론(cron-utils·cron4j·hand_rolled·one_shot). 상주형·1회 실행형이 엔트리마다 갈린다.
    # 4d Task 20 fix 1(Ruling, spec §12.1 legacy-eclipse "F9(one_shot)"): spring 비 Boot 앱은 one_shot 만 F9 (F9_SPRING_SCHEDULERS).
    # 크론 라이브러리 신호는 plain 에만 둔다(signal_runtimes) — spring 게이트·골든 불변.
    "F9": Form("cron_main", PER_ENTRY, "scheduled", ("plain", "spring"), _F9_SIGNALS, ("plain",)),
}
F9_SPRING_SCHEDULERS = ("one_shot",)    # spring 런타임에서 F9 로 받는 cron_main scheduler (그 밖은 unknown, 4c REQ-502c 의 spring_cron_expression 포함)
EXT_KINDS = ("message_listener", "db_job")
ALL_KINDS = tuple(sorted({f.kind for f in FORMS.values()}))
# 하위 호환 상수(값 불변, spec §3.1): lifecycle 필터라 per_entry 인 cron_main 은 들어가지 않는다. 라우팅은 is_resident·is_terminating_nonboot 술어로.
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


def _registry_lifecycle(entry: dict):
    """엔트리에 lifecycle 이 없을 때(annotate 전 행 — inspect-batch --list 의 apply_blocking, Review Focus 2) 레지스트리 lifecycle.
    runtime 으로 form 이 정해지면 그 form 의 값, 아니면 그 kind 의 form 들이 모두 같은 non-per_entry lifecycle 일 때 그 값. per_entry·모름은 None."""
    code = form_of(entry, entry.get("runtime")) if entry.get("runtime") else "unknown"
    if code in FORMS:
        lifecycle = FORMS[code].lifecycle
    else:
        lifecycles = {f.lifecycle for f in FORMS.values() if f.kind == entry.get("kind")}
        lifecycle = lifecycles.pop() if len(lifecycles) == 1 else None
    return None if lifecycle == PER_ENTRY else lifecycle


def _lifecycle(entry: dict):
    """라우팅 술어의 lifecycle — entry["lifecycle"] 이 있으면 그것, 없으면 레지스트리. 3a/3b(ext) 진입점은 None:
    annotate 가 ext 에 lifecycle=resident 를 적지만 F 형태 실행기(run-batch-job·run-scheduled-job)의 대상이 아니다(옛 kind 상수 판정과 같게)."""
    if entry.get("kind") in EXT_KINDS:
        return None
    return entry["lifecycle"] if entry.get("lifecycle") else _registry_lifecycle(entry)


def _nonboot_capable(kind) -> bool:
    """그 kind 에 비 Boot 런타임 form 이 있는가 — Boot 전용 kind(runner)가 plain 에서 form_unknown 이 된 행을 비 Boot 대상으로 보지 않는다."""
    return any(f.kind == kind and set(f.runtimes) & set(NONBOOT_RUNTIMES) for f in FORMS.values())


def is_resident(entry: dict) -> bool:
    """상주형 진입점(spec §3.1). 기존 form 은 lifecycle 이 고정이라 `kind in RESIDENT_KINDS` 와 같고, F9 는 엔트리 lifecycle 을 따른다."""
    return _lifecycle(entry) == "resident"


def is_terminating_nonboot(entry: dict) -> bool:
    """종료형 비 Boot 진입점(spec §3.1) — 4a F2·4c F9 1회 실행형. 기존 form 에서는 `kind in TERMINATING_NONBOOT_KINDS and is_nonboot` 와 같다."""
    return _lifecycle(entry) == "terminating" and is_nonboot(entry) and _nonboot_capable(entry.get("kind"))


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
    for f in FORMS.values():                 # per_entry form(F9)은 lifecycle 필터를 양쪽(resident·terminating) 모두 통과한다 (spec §3.1)
        if runtime not in (f.signal_runtimes or f.runtimes) or (lifecycle is not None and f.lifecycle not in (lifecycle, PER_ENTRY)):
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


def nonboot_signals_present(project: Path, runtime: str, lifecycle=None, source_roots=("src/main/java",),
                            resource_roots=("src/main/resources",)) -> bool:
    """그 runtime(·lifecycle)을 가진 형태의 신호가 소스·리소스 루트(java·xml·properties)에 하나라도 있는가.
    루트는 project 기준 상대 또는 절대(4d: 모듈 레이아웃의 루트 — 기본값은 지금의 src/main/{java,resources}).
    부분 문자열이 아니라 식별자 경계·메서드 호출로 맞추고, Java 주석은 가린다("scheduler" 주석·필드 이름은 신호가 아니다)."""
    patterns = signal_patterns(runtime, lifecycle)
    roots = [d for d in dict.fromkeys(Path(project) / r for r in tuple(source_roots) + tuple(resource_roots)) if d.is_dir()]
    if not patterns or not roots:
        return False
    from common_lib.dbjob_adapters.base import mask_java          # 지연 import — forms 는 import 시점 의존을 늘리지 않는다
    files = sorted({p for d in roots for p in d.rglob("*")})
    for path in files:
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
                         "build_unsupported:", "dialect_unsupported:", "external_url_hardcoded:",   # 4a 범위(Maven·MySQL/MariaDB·base URL 프로퍼티)
                         "java_level_unknown:", "java_level_unsupported:")   # 4d: Java 수준 판정 불가·범위 밖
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
SUPPORTED_BUILDS = ("maven", "gradle", "ant", "eclipse")   # 4d: 빌드 어댑터 4종 (registry.ADAPTERS id 와 같다)
BOOT_BUILDS = ("maven", "gradle")                            # Boot 앱을 패키징할 수 있는 빌드 (spec §4.5)


def scope_reasons(build, dialect, form: str = "F2", runtime=None) -> list:
    """범위 밖 사유 — 문구의 정본(inspect-batch·prepare-test-env·run-batch-job·--probe-forms 공용, #15). None 이면 그 축은 보지 않는다.
    form="F2"(기본)는 4a 문구 그대로(바이트 불변), 그 밖 form(4c F9 1회 실행형 등)은 form 코드를 넣은 문구 (REQ-503).
    4d: 지원 집합은 Maven·Gradle·Ant·Eclipse — "Maven only" 문구는 그 밖의 id 에서만 난다. runtime == "boot" 이고 빌드가 Ant·Eclipse 면
    `build_unsupported: boot app requires maven or gradle (<build>)` (spec §4.5, 문구 정본 build_adapters.reasons)."""
    out = []
    if build is not None and build not in SUPPORTED_BUILDS:
        out.append("build_unsupported: %s build (4a F2 supports Maven only)" % build if form == "F2"
                   else "build_unsupported: %s build (%s supports Maven only)" % (build, form))
    elif runtime == "boot" and build is not None and build not in BOOT_BUILDS:
        from common_lib.build_adapters import reasons as _build_reasons      # 지연 import — forms 는 module top 에서 build_adapters 를 부르지 않는다
        out.append(_build_reasons.reason(_build_reasons.BOOT_REQUIRES_MAVEN_OR_GRADLE, build))
    if dialect is not None and dialect not in SUPPORTED_DIALECTS:
        out.append("dialect_unsupported: %s (4a F2 probe supports MySQL/MariaDB only)" % dialect if form == "F2"
                   else "dialect_unsupported: %s (%s supports MySQL/MariaDB only)" % (dialect, form))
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
    if kind == "cron_main":
        scheduler = entry.get("scheduler")
        if scheduler == "spring_cron_expression" or (runtime == "spring" and scheduler not in F9_SPRING_SCHEDULERS):
            return "unknown"                       # 4c REQ-502c CronExpression 루프 · spring 앱의 cron4j/cron-utils/hand_rolled 는 F9 아님
    return next((c for c, f in FORMS.items() if f.kind == kind and runtime in f.runtimes), "unknown")


def annotate(entry: dict, rt: dict) -> dict:
    """runtime·runtime_evidence·form·lifecycle 을 기록한다(REQ-501·502). 판정 필드는 바꾸지 않는다(REQ-594)."""
    runtime = rt.get("runtime")
    entry["runtime"] = runtime or "unknown"
    entry["runtime_evidence"] = {"adapter": rt.get("adapter"), "score": rt.get("score", 0), "reasons": list(rt.get("reasons") or [])}
    form = form_of(entry, runtime)
    entry["form"] = form
    per_entry_kind = any(f.kind == entry.get("kind") and f.lifecycle == PER_ENTRY for f in FORMS.values())
    if per_entry_kind and entry.get("lifecycle") in ENTRY_LIFECYCLES:
        pass                           # per_entry(F9): 탐지기가 기록한 엔트리 lifecycle 을 그대로 둔다 (form 미정이어도 — 그 경우 아래 form_unknown 사유)
    elif per_entry_kind:
        add_reason(entry, "form_unknown: cron_main entry without lifecycle")    # fail closed (spec §3.1)
        entry["lifecycle"] = "unknown"
    elif form in FORMS:
        entry["lifecycle"] = FORMS[form].lifecycle
    else:                              # form 미정: 기존 kind 상수 판정(per_entry kind 는 위에서 처리했으므로 kind 만으로 충분)
        entry["lifecycle"] = "resident" if form == "ext" or entry.get("kind") in RESIDENT_KINDS else "terminating"
    if form == "ext":                  # 3a/3b 진입점의 판정은 바꾸지 않는다(REQ-594) — runtime 미정이어도 사유를 붙이지 않는다
        return entry
    if rt.get("reason"):
        add_reason(entry, rt["reason"])
    elif form == "unknown":
        if not any(r.startswith("form_unknown:") for r in entry.get("generation_reasons") or []):   # 탐지기가 이미 구체 사유를 달았으면 일반 사유를 더하지 않는다(REQ-502c)
            add_reason(entry, "form_unknown: kind %s is not supported on runtime %s" % (entry.get("kind"), runtime))
    return entry
