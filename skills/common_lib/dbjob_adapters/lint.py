"""어댑터 격리 lint(REQ-303, spec §4.5).

판정기·실행기·DbJobEnv·지시서 본문에 어댑터의 테이블 이름, prop_keys 값, 상태 값, trigger_kinds 값, inject_runner(주입 러너 클래스 이름)가
나오면 위반이다.
마스킹: .py·.java 는 주석, .md 는 ```text 펜스 블록(예시)만 지운다. 아직 없는 대상 파일은 건너뛴다(L5).
"""
from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

TARGETS = ["skills/inspect-batch/dbjob_judge.py", "skills/inspect-batch/detect_dbjob.py", "skills/run-dbjob-tests/cli.py",
           "skills/generate-dbjob-tests/templates/DbJobEnv.java", "skills/generate-dbjob-tests/SKILL.md"]


def forbidden_tokens(adapter_classes):
    toks = set()
    for cls in adapter_classes:
        a = cls()
        m = a.meta({})
        toks |= set(m["tables"].values()) | set(m["states"].values()) | set(a.prop_keys.values()) | set(a.trigger_kinds)
        if a.inject_runner:                              # 구체 주입 러너 클래스 이름 — 실행기·DbJobEnv 는 어댑터 inject_runner 로만 얻는다
            toks.add(a.inject_runner)
    return {t for t in toks if len(t) >= 4}              # 'DONE' 같은 짧은 일반어 오탐 방지 하한


def missing_targets(repo):
    return [rel for rel in TARGETS if not (Path(repo) / rel).is_file()]


def _mask_py(text: str) -> str:
    lines = text.splitlines(keepends=True)
    try:
        toks = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return text                                      # 토큰화 실패 → 마스킹 없이 검사(보수)
    for tok in toks:
        if tok.type == tokenize.COMMENT:
            (row, col), (_, ecol) = tok.start, tok.end
            line = lines[row - 1]
            lines[row - 1] = line[:col] + " " * (ecol - col) + line[ecol:]
    return "".join(lines)


def _mask_java_comments(text: str) -> str:
    from common_lib.dbjob_adapters.base import mask_java
    return mask_java(text, strings=False)


def _mask_md(text: str) -> str:
    out, fenced = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.strip()
        if not fenced and re.match(r"^```text\s*$", stripped):
            fenced = True
            out.append(line)
            continue
        if fenced:
            if stripped.startswith("```"):
                fenced = False
                out.append(line)
            else:
                out.append("\n" if line.endswith("\n") else "")
            continue
        out.append(line)
    return "".join(out)


def _mask(text: str, suffix: str) -> str:
    if suffix == ".py":
        return _mask_py(text)
    if suffix == ".java":
        return _mask_java_comments(text)
    if suffix == ".md":
        return _mask_md(text)
    return text


def scan(repo, adapter_classes):
    repo = Path(repo)
    hits, toks = [], sorted(forbidden_tokens(adapter_classes))
    for rel in TARGETS:
        p = repo / rel
        if not p.is_file():
            continue
        text = _mask(p.read_text(encoding="utf-8"), p.suffix)
        for n, line in enumerate(text.splitlines(), 1):
            for t in toks:
                if re.search(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(t), line):
                    hits.append((rel, n, t))
    return hits
