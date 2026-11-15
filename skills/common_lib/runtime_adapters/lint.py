"""런타임·형태 리터럴 lint (spec §4.3, REQ-580b·581a).

- 런타임 lint: Boot 로더·패키징 리터럴과 javax./jakarta. 접두가 런타임 어댑터 모듈 밖(대상 목록)에 없음을 검사한다.
- 형태 lint: forms 레지스트리 신호 리터럴(6자 이상)이 탐지기·실행기 코드에 없음을 검사한다(형태별 사실은 레지스트리 한 곳).
마스킹은 3b dbjob lint 와 같다(.py·.java 주석, .md 는 ```text 펜스). SKILL.md 는 <!-- forms:begin/end --> 사이만 본다.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from common_lib.dbjob_adapters import lint as _dlint

RUNTIME_TARGETS = ["skills/inspect-batch/detect_plain_batch.py", "skills/inspect-batch/detect_resident.py", "skills/inspect-batch/detect_quartz_plain.py", "skills/inspect-batch/detect_executor.py", "skills/inspect-batch/detect_cron_main.py", "skills/common_lib/forms.py",
                   "skills/common_lib/config_sources.py", "skills/common_lib/quartz_props.py", "skills/common_lib/readiness.py", "skills/common_lib/agent_plan.py", "skills/prepare-test-env/render_plain.py", "skills/run-batch-job/probe_forms.py",
                   "skills/common_lib/runtime_adapters/patterns.py", "skills/generate-batch-tests/SKILL.md", "skills/generate-scheduled-tests/SKILL.md"]
FORMS_TARGETS = ["skills/inspect-batch/detect_plain_batch.py", "skills/inspect-batch/detect_resident.py", "skills/inspect-batch/detect_quartz_plain.py", "skills/inspect-batch/detect_executor.py", "skills/inspect-batch/detect_cron_main.py", "skills/run-batch-job/cli.py",
                 "skills/run-batch-job/probe_forms.py", "skills/run-scheduled-job/cli.py", "skills/prepare-test-env/render_plain.py",
                 "skills/generate-batch-tests/templates/BatchLauncher.java", "skills/generate-scheduled-tests/templates/ScheduledLauncher.java",
                 "skills/troubleshoot-failures/cli.py", "skills/plan-tests/cli.py", "skills/prepare-test-env/cli.py",
                 "skills/common_lib/quartz_props.py", "skills/common_lib/readiness.py", "skills/common_lib/agent_plan.py",
                 "skills/common_lib/runtime_adapters/patterns.py"]      # 4c §3.5: 컨텍스트 이름은 F2 신호(contexts)에서 읽는다
SECTION_TARGETS = ("skills/generate-batch-tests/SKILL.md", "skills/generate-scheduled-tests/SKILL.md")
RUNTIME_TOKENS = ("bootJar", "BOOT-INF", "PropertiesLauncher", "JarLauncher", "spring-boot-maven-plugin")
RUNTIME_PREFIXES = ("javax.", "jakarta.")
BEGIN, END = "<!-- forms:begin -->", "<!-- forms:end -->"
# 빌드 lint (4d spec §3.2, Task 16): 빌드 도구 리터럴은 build_adapters/ 밖(배치 파이프라인 .py)에 없어야 한다.
# P-5: RUNTIME_TARGETS ∪ FORMS_TARGETS 중 .py 만 + 명시 목록 — SKILL.md(.md)는 보지 않는다(사용자 안내의 mvn·<module>/target 은 정당).
# skills/common_lib/junit_runner.py (Task 21): 테스트 의존 획득은 build_adapters.maven.copy_artifacts 주입(copier)으로만 — R-29.
BUILD_TOKENS = ("mvn", "mvnw", "gradlew", "dependency:copy-dependencies", "dependency:build-classpath", "copy-dependencies", "build.xml", ".classpath",
                "ANT_HOME", "--init-script")
BUILD_TARGETS = sorted(set([t for t in RUNTIME_TARGETS + FORMS_TARGETS if t.endswith(".py")] + [
    "skills/run-batch-job/cli.py", "skills/run-scheduled-job/cli.py", "skills/run-listener-tests/cli.py", "skills/run-dbjob-tests/cli.py",
    "skills/prepare-test-env/cli.py", "skills/common_lib/runtime_adapters/base.py", "skills/common_lib/startup_probe.py",
    "skills/common_lib/run_resources.py", "skills/common_lib/source_layout.py", "skills/common_lib/toolchain.py", "skills/common_lib/build_cli.py",
    "skills/common_lib/executor_build.py", "skills/common_lib/junit_runner.py"]))


def _target_text(repo, rel) -> Optional[str]:
    p = Path(repo) / rel
    if not p.is_file():
        return None
    text = p.read_text(encoding="utf-8")
    if rel in SECTION_TARGETS:
        if BEGIN not in text or END not in text:
            return None
        out, inside = [], False
        for line in text.splitlines():
            if BEGIN in line:
                inside = True
                out.append("")
            elif END in line:
                inside = False
                out.append("")
            else:
                out.append(line if inside else "")
        text = "\n".join(out) + "\n"
    return _dlint._mask(text, p.suffix)


def missing_targets(repo) -> list:
    return [rel for rel in dict.fromkeys(RUNTIME_TARGETS + FORMS_TARGETS + BUILD_TARGETS) if _target_text(repo, rel) is None]


def _hits(repo, targets, tokens, prefixes=()) -> list:
    from common_lib.forms import token_regex             # 게이트(forms.nonboot_signals_present)와 같은 식별자 경계 — 순환 import 회피로 지연
    out = []
    for rel in targets:
        text = _target_text(repo, rel)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for t in tokens:
                if re.search(token_regex(t), line):
                    out.append((rel, n, t))
            for p in prefixes:
                if re.search(r"(?<![A-Za-z0-9_.])%s[a-z]" % re.escape(p), line):
                    out.append((rel, n, p))
    return out


def scan_runtime(repo) -> list:
    return _hits(repo, RUNTIME_TARGETS, RUNTIME_TOKENS, RUNTIME_PREFIXES)


def forms_tokens() -> list:
    from common_lib import forms                         # 순환 import 회피 — forms 는 이 모듈을 import 하지 않는다
    toks = set()
    for f in forms.FORMS.values():
        for v in f.signals.values():
            for x in (v if isinstance(v, (tuple, list)) else [v]):
                # 소문자 한 단어(F7·F8 "schedule")는 다른 의미로도 흔한 메서드·필드 이름이라(3b capabilities.schedule 등) 형태 사실로 보지 않는다
                if isinstance(x, str) and len(x) >= 6 and not re.fullmatch(r"[a-z]+", x):
                    toks.add(x)
    return sorted(toks)


def scan_forms(repo) -> list:
    return _hits(repo, FORMS_TARGETS, forms_tokens())


def _build_regex(token: str) -> str:
    """`.classpath` 는 파일 이름 리터럴로 본다 — 뒤만 식별자 경계(`.classpath_strategy` 속성 접근은 제외), 나머지는 forms.token_regex."""
    if token == ".classpath":
        return r"\.classpath(?![A-Za-z0-9_])"
    from common_lib.forms import token_regex
    return token_regex(token)


def scan_build(repo) -> list:
    """BUILD_TARGETS(주석 마스킹 뒤) 의 BUILD_TOKENS 히트 [(rel, line, token)] — 비어야 한다 (REQ-599b)."""
    patterns = [(t, re.compile(_build_regex(t))) for t in BUILD_TOKENS]
    out = []
    for rel in BUILD_TARGETS:
        text = _target_text(repo, rel)
        if text is None:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for token, rx in patterns:
                if rx.search(line):
                    out.append((rel, n, token))
    return out
