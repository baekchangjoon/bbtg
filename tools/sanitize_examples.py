#!/usr/bin/env python3
"""examples/ 산출물 위생 처리 — 로컬 절대경로·classpath 덤프 제거 (멱등).

독푸딩 파이프라인이 남긴 예제 산출물(XML·JSON·로그·md)에는 실행 환경의
절대경로가 그대로 남는다. 이 스크립트는 examples/ 하위 텍스트 파일에서
아래 치환을 수행한다 (적용 순서대로):

  (c) classpath 덤프(콜론으로 이어진 .jar 경로 목록, `-classpath`/`-cp` 인자 포함)
      → `<classpath elided>` (.xml 파일에서는 well-formedness 를 위해
      `&lt;classpath elided&gt;` 로 이스케이프)
  (b) 스크래치 절대경로(`/private/tmp/claude-*/.../scratchpad`, pipeline-run 프리픽스)
      → `${WORK_DIR}`
  (a) `/Users/<user>` 홈 프리픽스 → `${HOME}`

DB 자격증명(order_user/order_pass 등 픽스처 공개값)은 치환 대상이 아니다.

멱등성: 치환 결과(`${HOME}`, `${WORK_DIR}`, `<classpath elided>`)는 어떤 패턴과도
다시 매치되지 않으므로 재실행해도 변화가 없다.

사용법:
    python3 tools/sanitize_examples.py            # 치환 적용 (기본: examples/)
    python3 tools/sanitize_examples.py --check    # dry-run — 잔존 시 exit 1 (CI 게이트)
    python3 tools/sanitize_examples.py --root <dir>

Exit code:
    0  치환 완료 (기본 모드) / 잔존 없음 (--check)
    1  --check 모드에서 치환 대상 잔존 발견
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

# 텍스트로 취급하지 않는 확장자 (그 외에는 UTF-8 디코딩 성공 여부로 판별)
_BINARY_SUFFIXES = {
    ".exec", ".jar", ".class", ".zip", ".gz", ".tar", ".png", ".jpg", ".jpeg",
    ".gif", ".ico", ".pdf", ".woff", ".woff2", ".eot", ".ttf",
}

# (c) classpath 덤프 — `-classpath`/`-cp` 인자, 또는 콜론으로 이어진 절대경로 3개
# 이상의 목록(.jar 포함). XML 속성값·로그 어디에 있든 목록 자체만 치환한다.
_CLASSPATH_FLAG = re.compile(
    r'(-(?:classpath|cp)[=\s]+)/[^\s:"\'<>]+(?::/[^\s:"\'<>]+)+:?')
_CLASSPATH_LIST = re.compile(r'/[^\s:"\'<>]+(?::/[^\s:"\'<>]+){2,}:?')

# (b) 스크래치 절대경로 — Claude Code 스크래치패드 루트(`.../scratchpad`)까지를
# `${WORK_DIR}` 로 접는다 (그 아래 pipeline-run/... 상대 구조는 보존).
_SCRATCHPAD_ROOT = re.compile(
    r'(?:/private)?/tmp/claude-[^/\s"\'<>:]+/[^/\s"\'<>:]+/[^/\s"\'<>:]+/scratchpad')
# scratchpad 세그먼트가 없는 잔여 스크래치 경로(방어적 폴백)
_SCRATCH_FALLBACK = re.compile(r'(?:/private)?/tmp/claude-[^\s"\'<>:]+')

# (a) 홈 디렉토리 프리픽스
_HOME_PREFIX = re.compile(r'/Users/[A-Za-z0-9._-]+')

# --check 잔존 판정 패턴 (치환 규칙과 동일한 대상)
_RESIDUE_PATTERNS = [
    ("home-path", _HOME_PREFIX),
    ("scratch-path", re.compile(r'(?:/private)?/tmp/claude-')),
    ("classpath-dump", _CLASSPATH_LIST),
]


def sanitize_text(text: str, is_xml: bool = False) -> tuple:
    """치환된 텍스트와 규칙별 치환 건수 dict 를 반환한다.

    XML 파일에서는 `<classpath elided>` 의 `<`/`>` 가 속성값 안에서 well-formedness 를
    깨뜨리므로 `&lt;`/`&gt;` 로 이스케이프한다.
    """
    counts = {"classpath": 0, "workdir": 0, "home": 0}
    elided = "&lt;classpath elided&gt;" if is_xml else "<classpath elided>"

    text, n = _CLASSPATH_FLAG.subn(r"\1" + elided, text)
    counts["classpath"] += n

    def _elide_jar_list(match):
        if ".jar" not in match.group(0):
            return match.group(0)
        counts["classpath"] += 1
        return elided

    text = _CLASSPATH_LIST.sub(_elide_jar_list, text)

    text, n = _SCRATCHPAD_ROOT.subn("${WORK_DIR}", text)
    counts["workdir"] += n
    text, n = _SCRATCH_FALLBACK.subn("${WORK_DIR}", text)
    counts["workdir"] += n

    text, n = _HOME_PREFIX.subn("${HOME}", text)
    counts["home"] += n
    return text, counts


def _iter_text_files(root: Path):
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() in _BINARY_SUFFIXES:
            continue
        try:
            yield path, path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue


def check(root: Path) -> int:
    residues = []
    for path, text in _iter_text_files(root):
        for label, pattern in _RESIDUE_PATTERNS:
            hits = [m for m in pattern.finditer(text)
                    if label != "classpath-dump" or ".jar" in m.group(0)]
            if hits:
                residues.append((path, label, len(hits)))
    if residues:
        print("❌ 치환 대상 잔존:")
        for path, label, n in residues:
            print(f"  {path}: {label} × {n}")
        return 1
    print("✅ 잔존 없음 — examples/ 산출물이 위생 상태입니다")
    return 0


def apply(root: Path) -> int:
    total = {"classpath": 0, "workdir": 0, "home": 0}
    changed_files = 0
    for path, text in _iter_text_files(root):
        sanitized, counts = sanitize_text(text, is_xml=path.suffix.lower() == ".xml")
        if sanitized != text:
            path.write_text(sanitized, encoding="utf-8")
            changed_files += 1
            for k, v in counts.items():
                total[k] += v
            print(f"  치환: {path} "
                  f"(classpath {counts['classpath']}, workdir {counts['workdir']}, "
                  f"home {counts['home']})")
    print(f"\n완료: 파일 {changed_files}개, "
          f"classpath {total['classpath']}건, WORK_DIR {total['workdir']}건, "
          f"HOME {total['home']}건 치환")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="examples/ 산출물의 로컬 절대경로·classpath 덤프를 치환 (멱등)")
    default_root = Path(__file__).resolve().parent.parent / "examples"
    parser.add_argument("--root", default=str(default_root),
                        help="처리 대상 루트 디렉토리 (기본: examples/)")
    parser.add_argument("--check", action="store_true",
                        help="dry-run — 치환 없이 잔존만 검사하고, 잔존 시 exit 1 (CI 게이트)")
    args = parser.parse_args()

    root = Path(args.root)
    if not root.is_dir():
        print(f"❌ 디렉토리가 아닙니다: {root}")
        return 1
    return check(root) if args.check else apply(root)


if __name__ == "__main__":
    sys.exit(main())
