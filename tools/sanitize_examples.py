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
  (d) 임시 디렉터리 경로(`/private/tmp/...`, macOS `/var/folders/...` java.io.tmpdir)
      → `${TMPDIR}`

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

# (d) 임시 디렉터리 — (b) 이후에 적용하므로 스크래치패드 경로는 이미 `${WORK_DIR}` 이다.
_TMP_PATH = re.compile(r'(?:/private/tmp|/var/folders)/[^\s"\'<>:]*')

# 컨테이너 이미지 안의 경로 — bbtg 레시피(비 Boot batch entrypoint `-cp /bbtg-overlay:/app/app.jar:/app/lib/*` 등)가
# 렌더링하는 고정 경로다. 모든 항목이 이 루트 아래면 로컬 classpath 덤프가 아니다(치환하면 레시피가 깨진다).
_CONTAINER_ROOTS = ("/app/", "/bbtg-overlay", "/bbtg/", "/jacoco/", "/jacoco-output/")


def _is_container_only(listing: str) -> bool:
    items = [x for x in listing.split(":") if x]
    return bool(items) and all(x.startswith(_CONTAINER_ROOTS) or x in ("/bbtg", "/jacoco") for x in items)


def _jar_only(match: re.Match) -> bool:
    """`_elide_jar_list` 와 동일한 조건 — .jar 가 포함되고 컨테이너 내부 경로만으로 이뤄지지 않은 목록만 잔존으로 본다."""
    return ".jar" in match.group(0) and not _is_container_only(match.group(0))


# --check 잔존 판정 패턴 (치환 규칙과 반드시 동일한 집합이어야 한다 —
# apply 가 치환하는 2경로 `-cp a.jar:b.jar` 를 check 의 3경로 이상 _CLASSPATH_LIST 만으로는
# 놓치는 apply/check 불일치가 실측됐다). 각 항목: (라벨, 패턴, 매치 필터 또는 None).
_RESIDUE_PATTERNS = [
    ("home-path", _HOME_PREFIX, None),
    ("scratch-path", re.compile(r'(?:/private)?/tmp/claude-'), None),
    ("tmp-path", _TMP_PATH, None),
    # apply 의 _CLASSPATH_FLAG 는 2경로부터 무조건 치환하므로 check 도 동일하게 본다
    ("classpath-flag", _CLASSPATH_FLAG, lambda m: not _is_container_only(m.group(0)[len(m.group(1)):])),
    # apply 의 _elide_jar_list 는 .jar 포함 목록만 치환하므로 check 도 같은 필터를 쓴다
    ("classpath-dump", _CLASSPATH_LIST, _jar_only),
]


def sanitize_text(text: str, is_xml: bool = False) -> tuple:
    """치환된 텍스트와 규칙별 치환 건수 dict 를 반환한다.

    XML 파일에서는 `<classpath elided>` 의 `<`/`>` 가 속성값 안에서 well-formedness 를
    깨뜨리므로 `&lt;`/`&gt;` 로 이스케이프한다.
    """
    counts = {"classpath": 0, "workdir": 0, "home": 0, "tmp": 0}
    elided = "&lt;classpath elided&gt;" if is_xml else "<classpath elided>"

    def _elide_flag(match):
        if _is_container_only(match.group(0)[len(match.group(1)):]):
            return match.group(0)
        counts["classpath"] += 1
        return match.group(1) + elided

    text = _CLASSPATH_FLAG.sub(_elide_flag, text)

    def _elide_jar_list(match):
        if not _jar_only(match):
            return match.group(0)
        counts["classpath"] += 1
        return elided

    text = _CLASSPATH_LIST.sub(_elide_jar_list, text)

    text, n = _SCRATCHPAD_ROOT.subn("${WORK_DIR}", text)
    counts["workdir"] += n
    text, n = _SCRATCH_FALLBACK.subn("${WORK_DIR}", text)
    counts["workdir"] += n

    text, n = _TMP_PATH.subn("${TMPDIR}", text)
    counts["tmp"] += n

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
        for label, pattern, match_filter in _RESIDUE_PATTERNS:
            hits = [m for m in pattern.finditer(text)
                    if match_filter is None or match_filter(m)]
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
    total = {"classpath": 0, "workdir": 0, "home": 0, "tmp": 0}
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
                  f"home {counts['home']}, tmp {counts['tmp']})")
    print(f"\n완료: 파일 {changed_files}개, "
          f"classpath {total['classpath']}건, WORK_DIR {total['workdir']}건, "
          f"HOME {total['home']}건, TMPDIR {total['tmp']}건 치환")
    return 0


def _selftest() -> int:
    """apply/check 패턴 동일성 검증 — 특히 2경로 `-cp a.jar:b.jar` 케이스.

    과거에는 apply(_CLASSPATH_FLAG: 2경로부터 치환)와 check(_CLASSPATH_LIST: 3경로
    이상만 잔존 판정)가 어긋나 2경로 잔존을 놓쳤다(GPT 실측). 여기서 고정한다.
    """
    import tempfile

    failures = []

    def expect(name: str, cond: bool) -> None:
        print(f"  {'PASS' if cond else 'FAIL'}  {name}")
        if not cond:
            failures.append(name)

    # 1) 2경로 -cp 플래그: apply 가 치환한다
    two_path = "java -cp /opt/libs/a.jar:/opt/libs/b.jar Main"
    sanitized, counts = sanitize_text(two_path)
    expect("apply: 2경로 -cp 치환", "<classpath elided>" in sanitized
           and "/opt/libs" not in sanitized)
    expect("apply: 2경로 -cp 카운트 1", counts["classpath"] == 1)

    # 2) 같은 2경로 잔존을 check 도 탐지한다 (apply/check 동일 패턴 집합)
    with tempfile.TemporaryDirectory() as td:
        target = Path(td) / "run.log"
        target.write_text(two_path, encoding="utf-8")
        expect("check: 2경로 -cp 잔존 탐지 (exit 1)", check(Path(td)) == 1)
        target.write_text(sanitized, encoding="utf-8")
        expect("check: 치환 결과는 잔존 아님 (멱등, exit 0)", check(Path(td)) == 0)

    # 3) 플래그 없는 3경로 .jar 목록 — 기존 동작 유지
    jar_list = "loaded: /x/a.jar:/x/b.jar:/x/c.jar"
    sanitized3, counts3 = sanitize_text(jar_list)
    expect("apply: 3경로 .jar 목록 치환", "<classpath elided>" in sanitized3)
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "run.log").write_text(jar_list, encoding="utf-8")
        expect("check: 3경로 .jar 목록 잔존 탐지", check(Path(td)) == 1)

    # 4) .jar 없는 콜론 경로 목록(PATH 덤프 류)은 목록 규칙의 잔존이 아니다
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "run.log").write_text("PATH=/bin:/sbin:/etc/opt", encoding="utf-8")
        expect("check: .jar 없는 경로 목록은 잔존 아님", check(Path(td)) == 0)

    # 5) 임시 디렉터리 경로 치환 + 멱등
    tmp_text = 'tmpdir=/var/folders/1p/abc/T/ and /private/tmp/x/y'
    sanitized5, counts5 = sanitize_text(tmp_text)
    expect("apply: 임시 디렉터리 경로 치환",
           "/var/folders" not in sanitized5 and "/private/tmp" not in sanitized5
           and counts5["tmp"] == 2)
    expect("apply: 임시 디렉터리 치환 멱등", sanitize_text(sanitized5)[0] == sanitized5)

    # 6) 컨테이너 내부 classpath(비 Boot batch 레시피 entrypoint)는 로컬 덤프가 아니다 — 치환·잔존 모두 아님
    container_cp = 'entrypoint: ["java", "-cp", "/bbtg-overlay:/app/app.jar:/app/lib/*"]'
    expect("apply: 컨테이너 내부 classpath 는 보존", sanitize_text(container_cp)[0] == container_cp)
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "docker-compose.yml").write_text(container_cp, encoding="utf-8")
        expect("check: 컨테이너 내부 classpath 는 잔존 아님", check(Path(td)) == 0)
        (Path(td) / "docker-compose.yml").write_text('"/app/app.jar:/opt/m2/x.jar:/app/lib/*"', encoding="utf-8")
        expect("check: 호스트 경로가 섞인 목록은 잔존", check(Path(td)) == 1)

    # 7) -cp 플래그 형태(셸 형식 ENTRYPOINT)의 컨테이너 내부 classpath 도 보존, 호스트 경로가 섞이면 치환·잔존
    flag_cp = "ENTRYPOINT java -cp /app/app.jar:/app/lib/* com.example.Main"
    expect("apply: -cp 컨테이너 내부 classpath 는 보존", sanitize_text(flag_cp)[0] == flag_cp)
    mixed_flag = "java -cp /app/app.jar:/opt/m2/x.jar Main"
    expect("apply: -cp 에 호스트 경로가 섞이면 치환", "<classpath elided>" in sanitize_text(mixed_flag)[0])
    with tempfile.TemporaryDirectory() as td:
        (Path(td) / "Dockerfile").write_text(flag_cp, encoding="utf-8")
        expect("check: -cp 컨테이너 내부 classpath 는 잔존 아님", check(Path(td)) == 0)
        (Path(td) / "Dockerfile").write_text(mixed_flag, encoding="utf-8")
        expect("check: -cp 호스트 경로 혼합은 잔존", check(Path(td)) == 1)

    print(f"\nsanitize_examples selftest: "
          f"{'FAIL' if failures else 'PASS'} ({len(failures)} failures)")
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(
        description="examples/ 산출물의 로컬 절대경로·classpath 덤프를 치환 (멱등)")
    default_root = Path(__file__).resolve().parent.parent / "examples"
    parser.add_argument("--root", default=str(default_root),
                        help="처리 대상 루트 디렉토리 (기본: examples/)")
    parser.add_argument("--check", action="store_true",
                        help="dry-run — 치환 없이 잔존만 검사하고, 잔존 시 exit 1 (CI 게이트)")
    parser.add_argument("--selftest", action="store_true",
                        help="apply/check 패턴 동일성 자체 검증 (2경로 -cp 케이스 포함)")
    args = parser.parse_args()

    if args.selftest:
        return _selftest()

    root = Path(args.root)
    if not root.is_dir():
        print(f"❌ 디렉토리가 아닙니다: {root}")
        return 1
    return check(root) if args.check else apply(root)


if __name__ == "__main__":
    sys.exit(main())
