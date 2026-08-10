#!/usr/bin/env python3
"""
assess-mutation: 샘플 뮤테이션 기반 테스트 충분성 게이트

커버리지 게이트("테스트가 이 코드를 실행했는가")가 통과한 뒤,
"코드를 망가뜨리면 테스트가 실제로 실패하는가"를 검증한다.

서브커맨드:
  plan     뮤턴트 후보 생성 · 랭킹 · 샘플링 (정적, SUT 기동 없음)
  run      뮤턴트 주입 → 빌드 → SUT 재기동 → 블랙박스 스위트 실행 → KILLED/SURVIVED 판정
  restore  비정상 종료로 변형된 채 남은 소스를 백업에서 강제 복원

설계 근거: docs/design/mutation-score-gate.md
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mutators import (  # noqa: E402
    ALL_OPERATORS,
    HIGH_RISK_WEIGHT,
    OPERATOR_WEIGHTS,
    Mutant,
    MutationTargetNotFound,
    apply_mutant,
    generate_mutants,
    select_mutants,
    survival_hint,
)

DEFAULT_ARTIFACT_DIR = ".bbtg/artifacts/mutation"
BACKUP_DIRNAME = ".backup"

STATUS_KILLED = "KILLED"
STATUS_SURVIVED = "SURVIVED"
STATUS_INVALID = "INVALID"     # 컴파일 실패 — 분모 제외
STATUS_ERROR = "ERROR"         # SUT 기동 실패 — 분모 제외

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_UNDETERMINED = 2


# ─────────────────────────────────────────────
# manifest 원자적 갱신
# ─────────────────────────────────────────────

class ManifestLock:
    """manifest.json read-modify-write 구간을 감싸는 전역 잠금.

    대상별 잠금만으로는 부족하다 — 서로 다른 파일을 대상으로 하는 두 run이
    같은 manifest.json을 동시에 갱신하면 한쪽 엔트리가 유실되고, 크래시 후
    그 대상은 자동 복원이 불가능해진다.
    """

    def __init__(self, backup_dir: Path, timeout: float = 30.0):
        self.path = backup_dir / ".manifest.lock"
        self.timeout = timeout
        self._fd = None

    def __enter__(self):
        deadline = time.time() + self.timeout
        while True:
            try:
                self._fd = os.open(str(self.path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                return self
            except FileExistsError:
                if time.time() > deadline:
                    # 크래시로 남은 잠금으로 보고 회수한다(경고 후 진행)
                    print("⚠️  manifest 잠금 대기 시간 초과 — 잔존 잠금으로 보고 회수합니다.")
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    deadline = time.time() + self.timeout
                time.sleep(0.05)

    def __exit__(self, *exc):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        try:
            self.path.unlink()
        except OSError:
            pass
        return False


def _read_manifest(manifest_path: Path) -> Dict:
    if not manifest_path.exists():
        return {}
    try:
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {}


def _write_manifest_atomic(manifest_path: Path, entries: Dict):
    """임시파일 + rename 으로 원자적으로 쓴다. 중간에 죽어도 부분 파일이 남지 않는다."""
    if not entries:
        try:
            manifest_path.unlink()
        except OSError:
            pass
        return
    tmp = manifest_path.with_suffix(".json.tmp{}".format(os.getpid()))
    tmp.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(str(tmp), str(manifest_path))


# ─────────────────────────────────────────────
# 백업 / 복원 (안전 계약)
# ─────────────────────────────────────────────

class ExternalChangeDetected(Exception):
    """run 도중 대상 파일이 외부에서 변경됨 — 복원하면 그 변경을 지우게 된다."""


class StaleMutantError(Exception):
    """뮤턴트의 바이트 범위가 현재 소스와 맞지 않음 (오래된 plan)."""


class SourceGuard:
    """대상 소스 파일의 원본을 디스크에 백업하고, 모든 종료 경로에서 복원한다.

    복원 경로 3중화: try/finally + SIGINT/SIGTERM 핸들러 + atexit.
    복원은 항상 **백업 파일에서** 수행한다 (git checkout 금지 — 사용자의
    미커밋 변경을 덮어쓸 수 있다).
    """

    def __init__(self, target: Path, backup_dir: Path):
        self.target = target.resolve()
        # 백업 경로는 반드시 절대 경로로 기록한다. 상대 경로로 남기면 다른 cwd에서
        # 실행된 restore가 백업을 찾지 못해 복원에 실패한다.
        backup_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir = backup_dir.resolve()
        self.original = self.target.read_bytes()
        self.sha = hashlib.sha256(self.original).hexdigest()

        # 파일 경로 해시를 파일명에 포함 — 동시 실행/다중 파일에서 충돌 방지
        path_key = hashlib.sha256(str(self.target).encode("utf-8")).hexdigest()[:12]
        self.backup_path = self.backup_dir / "{}__{}.bak".format(self.target.name, path_key)
        self.manifest_path = self.backup_dir / "manifest.json"
        self.lock_path = self.backup_dir / "{}__{}.lock".format(self.target.name, path_key)

        # 대상 파일별 배타 잠금 — 두 개의 run이 같은 파일을 동시에 변형하면
        # 서로의 백업을 덮어써 원본을 잃는다.
        try:
            fd = os.open(str(self.lock_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise RuntimeError(
                "다른 run이 같은 파일을 점유 중입니다: {}\n"
                "   이전 실행이 비정상 종료했다면 'cli.py restore' 후 잠금 파일을 삭제하세요.".format(
                    self.lock_path))
        os.write(fd, str(os.getpid()).encode("utf-8"))
        os.close(fd)

        self.backup_path.write_bytes(self.original)
        self._write_manifest()
        self._armed = True

        atexit.register(self.restore)
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                signal.signal(sig, self._on_signal)
            except (ValueError, OSError):  # 메인 스레드가 아닌 경우 등
                pass

    def _write_manifest(self):
        with ManifestLock(self.backup_dir):
            entries = _read_manifest(self.manifest_path)
            entries[str(self.target)] = {
                "backup": str(self.backup_path),
                "lock": str(self.lock_path),
                "sha256": self.sha,
                "pid": os.getpid(),
                "ts": time.time(),
            }
            _write_manifest_atomic(self.manifest_path, entries)

    def _on_signal(self, signum, frame):
        print("\n⚠️  시그널 {} 수신 — 소스를 복원하고 종료합니다.".format(signum))
        self.restore()
        sys.exit(130)

    def apply(self, mutant: Mutant):
        # 변형 직전 재검증: 외부(IDE 포매터, 다른 프로세스)가 파일을 바꿨다면
        # 백업과 현재 내용이 달라 복원이 사용자 변경을 덮어쓴다.
        current = hashlib.sha256(self.target.read_bytes()).hexdigest()
        if current != self.sha:
            raise ExternalChangeDetected(
                "대상 파일이 run 도중 외부에서 변경되었습니다: {}\n"
                "   안전을 위해 중단합니다. 백업: {}".format(self.target, self.backup_path))

        # 뮤턴트의 바이트 범위가 실제로 기대한 원문을 가리키는지 확인한다.
        # plan 을 재사용하는 경로에서 오프셋이 밀리면 주석 한가운데를 변형하고도
        # 조용히 KILLED/SURVIVED 를 보고하게 된다.
        actual = self.original[mutant.start_byte:mutant.end_byte].decode("utf-8", errors="replace")
        if mutant.original and actual != mutant.original:
            raise StaleMutantError(
                "뮤턴트 {} 의 바이트 범위가 현재 소스와 일치하지 않습니다 (plan stale).\n"
                "   기대: {!r}\n   실제: {!r}".format(
                    mutant.id, mutant.original[:60], actual[:60]))

        self.target.write_bytes(apply_mutant(self.original, mutant))

    def abandon(self):
        """복원하지 않고 손을 뗀다 (외부 변경 감지 시).

        이 경우 restore() 는 __init__ 시점 스냅샷으로 덮어쓰므로, 오히려 사용자가
        방금 만든 외부 변경을 지운다. 파일은 현재 상태 그대로 두고, 백업과 manifest는
        수동 복구를 위해 남긴다.
        """
        self._armed = False
        try:
            self.lock_path.unlink()
        except OSError:
            pass

    def restore(self) -> bool:
        """원본 복원 + sha256 재검증. 불일치 시 False."""
        if not self._armed:
            return True
        try:
            self.target.write_bytes(self.original)
        except OSError as e:
            print("❌ 소스 복원 실패: {} ({})".format(self.target, e))
            return False
        actual = hashlib.sha256(self.target.read_bytes()).hexdigest()
        if actual != self.sha:
            print("❌ 복원 검증 실패 — sha256 불일치: {}".format(self.target))
            print("   백업 파일에서 수동 복원: {}".format(self.backup_path))
            return False
        return True

    def release(self) -> bool:
        """정상 종료 시 복원 + 백업 엔트리 정리. 복원 성공 여부를 반환한다."""
        if not self._armed:
            return True
        ok = self.restore()
        self._armed = False
        if ok:
            with ManifestLock(self.backup_dir):
                entries = _read_manifest(self.manifest_path)
                entries.pop(str(self.target), None)
                _write_manifest_atomic(self.manifest_path, entries)
            # 백업 삭제는 manifest에 다른 항목이 남았는지와 무관하다.
            # (다른 대상의 엔트리 때문에 이 백업이 디스크에 영구 잔존하면 안 된다)
            try:
                self.backup_path.unlink()
            except OSError:
                pass
        else:
            # 복원 실패 — 백업과 잠금을 모두 남겨 수동/자동 복구가 가능하게 한다
            print("   백업을 보존합니다: {}".format(self.backup_path))
            return False
        try:
            self.lock_path.unlink()
        except OSError:
            pass
        return ok


def _entry_lock_path(backup_dir: Path, target: str, info: Dict) -> Path:
    """엔트리에 대응하는 잠금 파일 경로. 구버전 매니페스트는 경로에서 재계산한다."""
    if info.get("lock"):
        return Path(info["lock"])
    path_key = hashlib.sha256(target.encode("utf-8")).hexdigest()[:12]
    return backup_dir / "{}__{}.lock".format(Path(target).name, path_key)


def restore_from_backup(backup_dir: Path) -> Tuple[int, int]:
    """crash 후 강제 복원.

    Returns:
        (복원 성공 수, 복원 실패 수). 실패가 있으면 호출자는 **비영 종료**해야 한다 —
        복원되지 않은 대상은 변형된 소스가 그대로 남아 있다는 뜻이다.
    """
    manifest = backup_dir / "manifest.json"
    if not manifest.exists():
        print("복원할 항목이 없습니다: {}".format(manifest))
        return 0, 0

    with ManifestLock(backup_dir):
        entries = _read_manifest(manifest)
        restored, failed = 0, 0
        restored_locks = []

        for target, info in list(entries.items()):
            lock_path = _entry_lock_path(backup_dir, target, info)
            backup = Path(info["backup"])
            if not backup.exists():
                # 구버전 매니페스트가 상대 경로를 기록했을 수 있다 — 파일명으로 재탐색
                fallback = backup_dir / backup.name
                if fallback.exists():
                    backup = fallback
                else:
                    print("❌ 백업 파일 없음 — 복원 불가: {}".format(target))
                    print("   백업 경로: {}".format(info["backup"]))
                    failed += 1
                    continue
            data = backup.read_bytes()
            if hashlib.sha256(data).hexdigest() != info["sha256"]:
                print("❌ 백업 무결성 실패 — 복원 불가: {}".format(target))
                failed += 1
                continue
            try:
                Path(target).write_bytes(data)
            except OSError as e:
                print("❌ 복원 쓰기 실패: {} ({})".format(target, e))
                failed += 1
                continue
            print("✅ 복원: {}".format(target))
            backup.unlink()
            entries.pop(target)
            restored_locks.append(lock_path)
            restored += 1

        _write_manifest_atomic(manifest, entries)

    # 잠금은 **복원에 성공한 대상만** 해제한다. 복원하지 못한 대상의 잠금을 지우면
    # 변형된 소스를 가진 파일에 다른 run이 진입해 백업을 덮어쓸 수 있다.
    for lock in restored_locks:
        try:
            lock.unlink()
        except OSError:
            pass

    if restored:
        print("⚠️  소스는 복원되었지만 빌드 산출물(.class)과 실행 중인 SUT에는 "
              "뮤턴트 바이트코드가 남아 있을 수 있습니다.")
        print("   원본 소스로 재빌드·재기동한 뒤 사용하세요.")
    if failed:
        print("\n❌ 복원하지 못한 대상 {}건 — 해당 소스는 변형된 상태로 남아 있습니다.".format(failed))
        print("   잠금 파일을 유지했습니다. 수동 확인이 필요합니다.")
    return restored, failed


# ─────────────────────────────────────────────
# 커맨드 실행
# ─────────────────────────────────────────────

def run_cmd(cmd: str, cwd: Path, timeout: int, env_extra: Optional[Dict] = None):
    """(returncode, output) 반환. 타임아웃은 returncode 124.

    신뢰 경계: cmd 는 **운영자가 CLI 인자로 직접 준 커맨드 문자열**이다
    (`--build-cmd` / `--restart-cmd` / `--test-cmd` / `--reset-state-cmd`).
    파이프·리다이렉션·`&&` 조합이 필수라 shell 실행이 요구사항이며, 이는 기존
    `server-coverage` 스킬의 `--start-cmd`(bash -c)와 동일한 계약이다.
    외부 입력(소스 파일 내용, 뮤턴트)이 이 문자열에 들어가는 경로는 없다.
    """
    env = os.environ.copy()
    if env_extra:
        env.update({k: str(v) for k, v in env_extra.items()})
    try:
        r = subprocess.run(cmd, shell=True, cwd=str(cwd), env=env,
                           capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired:
        return 124, "TIMEOUT after {}s".format(timeout)


def _tail(text: str, n: int = 12) -> str:
    lines = [l for l in text.strip().split("\n") if l.strip()]
    return "\n".join("      " + l for l in lines[-n:])


def _reset_failed(args, work_dir: Path, env_extra: Dict) -> bool:
    """뮤턴트마다 DB·WireMock journal 등 공유 상태를 초기화한다.

    초기화하지 않으면 N번째 뮤턴트의 판정이 뮤턴트가 아니라 이전 실행의
    잔여 상태(WireMock request journal 누적, 테스트 데이터 ID 충돌) 때문에
    뒤집힐 수 있다. run-tests 스킬이 이미 경고한 것과 같은 오염이다.
    """
    rc, out = run_cmd(args.reset_state_cmd, work_dir, args.timeout, env_extra)
    if rc != 0:
        print("       ⚠️  상태 초기화 실패 (rc={})".format(rc))
        print(_tail(out, 5))
        return True
    return False


def _git_is_dirty(target: Path, work_dir: Path) -> Optional[bool]:
    """None = git 판단 불가 (git 미설치, 저장소 아님 등)."""
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--", str(target)],
                           cwd=str(work_dir), capture_output=True, text=True)
    except (FileNotFoundError, OSError):
        # git이 설치되지 않은 환경 — 여기서 크래시하면 게이트를 아예 못 쓴다
        return None
    if r.returncode != 0:
        return None
    return bool(r.stdout.strip())


# ─────────────────────────────────────────────
# plan
# ─────────────────────────────────────────────

def build_plan(args) -> Dict:
    target = Path(args.file).resolve()
    if not target.exists():
        print("❌ 대상 파일 없음: {}".format(target))
        sys.exit(EXIT_UNDETERMINED)

    operators = None
    if args.operators:
        operators = tuple(o.strip().upper() for o in args.operators.split(",") if o.strip())
        unknown = [o for o in operators if o not in OPERATOR_WEIGHTS]
        if unknown:
            print("❌ 알 수 없는 연산자: {}".format(", ".join(unknown)))
            print("   사용 가능: {}".format(", ".join(ALL_OPERATORS)))
            sys.exit(EXIT_UNDETERMINED)

    try:
        candidates, engine = generate_mutants(target, args.method, operators)
    except MutationTargetNotFound as e:
        print("❌ {}".format(e))
        sys.exit(EXIT_UNDETERMINED)
    exclude = [e.strip() for e in (args.exclude or "").split(",") if e.strip()]
    selected = select_mutants(candidates, args.max_mutants, exclude)

    class_name = target.stem
    plan = {
        "target_file": str(target),
        "class": class_name,
        "method": args.method or "(전체)",
        "engine": engine,
        # 바이트 오프셋은 이 내용에 대해서만 유효하다. run 이 재사용할 때 대조한다.
        "source_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "candidates_total": len(candidates),
        "selected_total": len(selected),
        "max_mutants": args.max_mutants,
        "excluded": exclude,
        "mutants": [m.to_dict() for m in selected],
        "note": ("이 표본은 고위험 뮤턴트로 의도적으로 편향되어 있다. "
                 "산출 지표는 전수 mutation score가 아니라 표본 검출률이다."),
    }
    return plan


def write_plan_artifacts(plan: Dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = "{}_{}".format(plan["class"], plan["method"].replace("(", "").replace(")", ""))
    path = out_dir / "{}.plan.json".format(stem)
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def print_plan(plan: Dict):
    print()
    print("=" * 72)
    print("  Mutation Plan — {}.{}".format(plan["class"], plan["method"]))
    print("=" * 72)
    print("  엔진: {}   후보: {}개   선정: {}개 (max {})".format(
        plan["engine"], plan["candidates_total"], plan["selected_total"], plan["max_mutants"]))
    if plan["engine"] == "regex-fallback":
        print("  ⚠️  tree-sitter 미설치 — 축소된 연산자 집합만 생성했습니다.")
    print("  " + "─" * 68)
    for m in plan["mutants"]:
        print("  {}  {:<18} L{:<5} {}".format(m["id"], m["operator"], m["line"], m["description"]))
    print("=" * 72)


# ─────────────────────────────────────────────
# run
# ─────────────────────────────────────────────

def cmd_run(args) -> int:
    work_dir = Path(args.work_dir).resolve()

    if args.plan:
        plan = json.loads(Path(args.plan).read_text(encoding="utf-8"))
        # 뮤턴트는 바이트 오프셋으로 주입된다. plan 생성 이후 소스가 한 글자라도
        # 바뀌면 오프셋이 밀려 **엉뚱한 위치**를 변형하고, 그 결과가 대상 메서드의
        # KILLED/SURVIVED 로 보고된다. 조용한 오답을 막기 위해 거부한다.
        plan_target = Path(plan["target_file"])
        if not plan_target.exists():
            print("❌ plan 의 대상 파일이 없습니다: {}".format(plan_target))
            return EXIT_UNDETERMINED
        current_sha = hashlib.sha256(plan_target.read_bytes()).hexdigest()
        plan_sha = plan.get("source_sha256")
        if not plan_sha:
            print("❌ plan 에 source_sha256 이 없습니다(구버전 산출물).")
            print("   오래된 바이트 오프셋이 엉뚱한 위치를 변형할 수 있으므로 거부합니다.")
            print("   plan 을 다시 생성하세요.")
            return EXIT_UNDETERMINED
        if plan_sha != current_sha:
            print("❌ plan 생성 이후 소스가 변경되었습니다: {}".format(plan_target))
            print("   plan sha256:    {}".format(plan_sha))
            print("   현재 sha256:    {}".format(current_sha))
            print("   바이트 오프셋이 어긋나 잘못된 위치를 변형하게 됩니다. plan 을 다시 생성하세요.")
            return EXIT_UNDETERMINED
        if args.max_mutants and args.max_mutants < len(plan["mutants"]):
            plan["mutants"] = plan["mutants"][:args.max_mutants]
            plan["selected_total"] = len(plan["mutants"])
    else:
        if not args.file:
            print("❌ --plan 또는 --file 중 하나가 필요합니다.")
            return EXIT_UNDETERMINED
        plan = build_plan(args)

    target = Path(plan["target_file"])
    mutants = [Mutant.from_dict(d) for d in plan["mutants"]]

    print("=" * 72)
    print("  Mutation Gate — {}.{}".format(plan["class"], plan["method"]))
    print("=" * 72)
    print("  대상 파일:  {}".format(target))
    print("  뮤턴트:     {}개 (후보 {}개 중)".format(len(mutants), plan["candidates_total"]))
    print("  임계값:     {:.0f}%".format(args.threshold))
    print("=" * 72)

    if not mutants:
        print("\n⚠️  생성된 뮤턴트가 없습니다. 대상 메서드가 너무 단순하거나 이름이 틀렸을 수 있습니다.")
        return EXIT_UNDETERMINED

    # 안전 계약 4: git clean 확인
    if not args.allow_dirty:
        dirty = _git_is_dirty(target, work_dir)
        if dirty is True:
            print("\n❌ 대상 파일에 커밋되지 않은 변경이 있습니다: {}".format(target))
            print("   뮤턴트 주입 중 크래시하면 사용자의 미커밋 변경과 섞입니다.")
            print("   커밋/스태시 후 재실행하거나 --allow-dirty 로 진행하세요.")
            return EXIT_UNDETERMINED
        if dirty is None:
            print("  ⚠️  git 상태 확인 불가 (git 저장소가 아님) — 백업만으로 보호합니다.")

    backup_dir = Path(args.artifact_dir) / BACKUP_DIRNAME
    if not backup_dir.is_absolute():
        backup_dir = work_dir / backup_dir
    try:
        guard = SourceGuard(target, backup_dir)
    except RuntimeError as e:
        print("\n❌ {}".format(e))
        return EXIT_UNDETERMINED
    print("  백업:       {}".format(guard.backup_path))

    results: List[Dict] = []
    started = time.time()
    consecutive_errors = 0
    exit_code = EXIT_PASS
    mutation_applied = False   # 뮤턴트를 한 번이라도 주입했는가 (원복 재기동 필요 여부)
    interrupted = False
    restored_ok = True
    recovery_ok = True
    abandoned = False          # 외부 변경 감지로 복원을 포기했는가

    # --kill-pattern 은 여기서 컴파일해 **빠르게 실패**시킨다. 루프 중간에
    # re.error 가 터지면 이미 수 분을 들인 뮤턴트 결과가 산출물 없이 사라진다.
    kill_re = None
    if args.kill_pattern:
        try:
            kill_re = re.compile(args.kill_pattern)
        except re.error as e:
            print("\n❌ --kill-pattern 정규식이 올바르지 않습니다: {}".format(e))
            print("   패턴: {}".format(args.kill_pattern))
            guard.release()
            return EXIT_UNDETERMINED

    try:
        # ── 베이스라인: 뮤턴트 없이 스위트가 GREEN인지 확인
        if not args.skip_baseline:
            print("\n[베이스라인] 원본 소스로 스위트 실행 ({}회)".format(args.baseline_runs))
            rc, out = run_cmd(args.build_cmd, work_dir, args.timeout)
            if rc != 0:
                print("  ❌ 베이스라인 빌드 실패 (rc={})".format(rc))
                print(_tail(out))
                return EXIT_UNDETERMINED
            rc, out = run_cmd(args.restart_cmd, work_dir, args.timeout)
            if rc != 0:
                print("  ❌ 베이스라인 SUT 기동 실패 (rc={})".format(rc))
                print(_tail(out))
                return EXIT_UNDETERMINED
            # 반복 실행으로 flaky 스위트를 걸러낸다. flaky 스위트는 뮤턴트를
            # 죽이지 않았는데도 KILLED로 오분류시켜 스코어를 부풀린다.
            for i in range(max(1, args.baseline_runs)):
                if args.reset_state_cmd:
                    rc, out = run_cmd(args.reset_state_cmd, work_dir, args.timeout)
                    if rc != 0:
                        print("  ❌ 베이스라인 상태 초기화 실패 (rc={})".format(rc))
                        print(_tail(out))
                        return EXIT_UNDETERMINED
                rc, out = run_cmd(args.test_cmd, work_dir, args.timeout)
                if rc != 0:
                    print("  ❌ 베이스라인 스위트가 RED입니다 ({}회차, rc={}).".format(i + 1, rc))
                    print("     RED/flaky 상태에서는 뮤턴트가 KILLED로 오분류되어 스코어가 부풀려집니다.")
                    print(_tail(out))
                    return EXIT_UNDETERMINED
            print("  ✅ 베이스라인 GREEN ({}회 연속)".format(max(1, args.baseline_runs)))

        # ── 뮤턴트 루프
        for idx, m in enumerate(mutants, start=1):
            t0 = time.time()
            print("\n[{}/{}] {} {} (L{})".format(idx, len(mutants), m.id, m.operator, m.line))
            print("       {}".format(m.description))

            out = ""
            try:
                guard.apply(m)
                mutation_applied = True
            except ExternalChangeDetected as e:
                # 외부 변경을 감지했다. 여기서 restore 하면 사용자가 방금 만든 변경을
                # 덮어쓴다 — 파일을 현재 상태 그대로 두고 중단한다.
                print("\n❌ {}".format(e))
                print("   ⚠️  외부 변경을 보존하기 위해 복원하지 않고, 원복 재기동도 건너뜁니다.")
                print("   백업은 남겨 둡니다. 필요하면 'cli.py restore' 로 백업 시점으로 되돌리세요")
                print("   (그 경우 외부 변경 사항은 삭제됩니다).")
                guard.abandon()
                abandoned = True
                exit_code = EXIT_UNDETERMINED
                break
            except StaleMutantError as e:
                # 이 뮤턴트만 신뢰할 수 없다. 나머지는 계속 진행한다.
                print("       ⚠️  {}".format(e))
                results.append({
                    "id": m.id, "operator": m.operator, "line": m.line, "weight": m.weight,
                    "description": m.description, "status": STATUS_ERROR,
                    "detail": "plan stale — 바이트 범위 불일치, 분모에서 제외",
                    "elapsed_sec": 0.0, "hint": "",
                })
                continue

            env_extra = {
                "BBTG_MUTANT_ID": m.id,
                "BBTG_MUTANT_OPERATOR": m.operator,
                "BBTG_TARGET_FILE": str(target),
            }

            status = None
            detail = ""

            # 뮤턴트 1개의 처리 실패가 전체 run(수 분치 결과)을 날려서는 안 된다.
            # 예외는 이 뮤턴트만 ERROR로 기록하고 루프를 계속한다.
            try:
                rc, out = run_cmd(args.build_cmd, work_dir, args.timeout, env_extra)
                if rc != 0:
                    status = STATUS_INVALID
                    detail = "빌드 실패 (rc={}) — 컴파일 불가 뮤턴트, 분모에서 제외".format(rc)
                else:
                    rc, out = run_cmd(args.restart_cmd, work_dir, args.timeout, env_extra)
                    if rc != 0:
                        status = STATUS_ERROR
                        detail = "SUT 기동 실패 (rc={}) — 분모에서 제외".format(rc)
                    elif args.reset_state_cmd and _reset_failed(args, work_dir, env_extra):
                        status = STATUS_ERROR
                        detail = "상태 초기화 실패 — 분모에서 제외"
                    else:
                        rc, out = run_cmd(args.test_cmd, work_dir, args.timeout, env_extra)
                        if rc == 124:
                            # 타임아웃은 결함 검출의 증거가 아니다
                            # (무한루프 뮤턴트/인프라 지연 구분 불가)
                            status = STATUS_ERROR
                            detail = "스위트 타임아웃({}초) — KILLED로 세지 않고 분모에서 제외".format(
                                args.timeout)
                        elif rc != 0:
                            if kill_re is not None and not kill_re.search(out):
                                status = STATUS_ERROR
                                detail = ("스위트 RED(rc={})이지만 --kill-pattern 미일치 — "
                                          "단언 실패가 아닌 인프라 실패로 보고 분모에서 제외".format(rc))
                            else:
                                status = STATUS_KILLED
                                detail = "스위트 RED (rc={}) — 결함이 검출됨".format(rc)
                        else:
                            status = STATUS_SURVIVED
                            detail = "스위트 GREEN — 결함이 검출되지 않음"
            except Exception as e:  # noqa: BLE001 - 뮤턴트 단위로 격리한다
                status = STATUS_ERROR
                detail = "뮤턴트 처리 중 오류: {} — 분모에서 제외".format(e)

            guard.restore()
            elapsed = time.time() - t0

            if status == STATUS_ERROR:
                consecutive_errors += 1
            else:
                consecutive_errors = 0

            icon = {"KILLED": "✅", "SURVIVED": "❌", "INVALID": "⚪", "ERROR": "⚠️"}[status]
            print("       {} {} — {} ({:.0f}초)".format(icon, status, detail, elapsed))
            if status in (STATUS_INVALID, STATUS_ERROR):
                print(_tail(out, 6))

            results.append({
                "id": m.id, "operator": m.operator, "line": m.line,
                "weight": m.weight,
                "description": m.description, "status": status,
                "detail": detail, "elapsed_sec": round(elapsed, 1),
                "hint": survival_hint(m.operator) if status == STATUS_SURVIVED else "",
            })

            if consecutive_errors >= 3:
                print("\n❌ SUT 기동 실패가 3회 연속 발생했습니다. 환경 문제로 보고 중단합니다.")
                exit_code = EXIT_UNDETERMINED
                break

    except KeyboardInterrupt:
        print("\n⚠️  중단 요청 — 원본을 복원하고 종료합니다.")
        interrupted = True
    except SystemExit:
        # SourceGuard 의 시그널 핸들러가 발생시키는 경로. 여기서 잡아야
        # 아래 finally 의 원복 재기동이 실제로 수행된다.
        print("\n⚠️  종료 시그널 — 원본을 복원하고 SUT를 되돌립니다.")
        interrupted = True
    except Exception as e:  # noqa: BLE001 - 어떤 예외든 원복은 반드시 수행해야 한다
        print("\n❌ 실행 중 오류: {}".format(e))
        exit_code = EXIT_UNDETERMINED
    finally:
        # 원본 소스 복원 + SUT 원복 재기동은 **모든 종료 경로**(정상/예외/타임아웃/
        # SIGINT/SIGTERM)에서 수행되어야 한다. 정상 경로에만 두면 중단 시 변형된
        # 바이트코드가 SUT에 그대로 남는다.
        if abandoned:
            # 외부 변경 보존 경로 — 복원도, 원복 재기동도 하지 않는다.
            # (현재 파일 내용은 사용자의 것이지 뮤턴트가 아니다)
            restored_ok = True
            recovery_ok = True
        else:
            restored_ok = guard.release()
            if not restored_ok:
                print("❌ 소스 복원에 실패했습니다. 즉시 확인이 필요합니다.")

        if mutation_applied and restored_ok and not abandoned:
            print("\n[최종 원복] 원본 소스로 재빌드·재기동")
            rc, out = run_cmd(args.build_cmd, work_dir, args.timeout)
            if rc == 0:
                rc, out = run_cmd(args.restart_cmd, work_dir, args.timeout)
            if rc != 0:
                recovery_ok = False
                print("  ❌ 원복 재기동 실패 (rc={}) — SUT에 뮤턴트 바이트코드가 "
                      "남아 있을 수 있습니다.".format(rc))
                print(_tail(out, 8))
            else:
                print("  ✅ SUT가 원본 코드로 복귀했습니다.")

    # 복원·원복에 실패했다면 게이트 결과와 무관하게 PASS를 반환하지 않는다.
    # 작업 환경이 오염된 상태를 "통과"로 보고하는 것이 가장 위험한 실패다.
    if not restored_ok:
        print("\n❌ 원본 소스 복원 실패 — 게이트 결과를 신뢰할 수 없습니다.")
        print("   'cli.py restore' 로 복원한 뒤 재실행하세요.")
        return EXIT_UNDETERMINED
    if not recovery_ok:
        print("\n❌ 원본 재빌드·재기동 실패 — 작업 환경이 오염된 상태입니다.")
        print("   원본 소스로 직접 재빌드·재기동한 뒤 재실행하세요.")
        return EXIT_UNDETERMINED
    if abandoned:
        print("\n❌ 외부 변경 감지로 중단했습니다. 게이트 판정을 완료하지 못했습니다.")
        return EXIT_UNDETERMINED
    if interrupted:
        print("\n⚠️  중단되어 게이트 판정을 완료하지 못했습니다 (원본은 복원됨).")
        return EXIT_UNDETERMINED

    total_elapsed = time.time() - started
    report = summarize(plan, results, args.threshold, total_elapsed,
                       high_risk_blocks=not args.allow_high_risk_survivors)

    out_dir = Path(args.artifact_dir)
    if not out_dir.is_absolute():
        out_dir = work_dir / out_dir
    write_run_artifacts(report, out_dir)
    print_report(report)

    if exit_code != EXIT_PASS:
        return exit_code
    return report["exit_code"]


def summarize(plan: Dict, results: List[Dict], threshold: float, elapsed: float,
              high_risk_blocks: bool = True) -> Dict:
    killed = [r for r in results if r["status"] == STATUS_KILLED]
    survived = [r for r in results if r["status"] == STATUS_SURVIVED]
    invalid = [r for r in results if r["status"] == STATUS_INVALID]
    errored = [r for r in results if r["status"] == STATUS_ERROR]

    denom = len(killed) + len(survived)
    score = (len(killed) / denom * 100) if denom else 0.0

    # 비율만으로 판정하지 않는다. 편향 표본이므로 비율의 신뢰구간은 매우 넓다.
    # 최고 위험도(REMOVE_CALL / RETURN_TRUE / SWITCH_COLLAPSE) 뮤턴트가 하나라도
    # 살아남으면 비율과 무관하게 FAIL로 본다 — 감사에서 실제 사고가 된 유형이다.
    high_risk_survivors = [r for r in survived if r.get("weight", 0) >= HIGH_RISK_WEIGHT]

    if denom < 3:
        verdict = "UNDETERMINED"
        exit_code = EXIT_UNDETERMINED
    elif high_risk_blocks and high_risk_survivors:
        verdict = "FAIL"
        exit_code = EXIT_FAIL
    elif score >= threshold:
        verdict = "PASS"
        exit_code = EXIT_PASS
    else:
        verdict = "FAIL"
        exit_code = EXIT_FAIL

    per_mutant = (elapsed / len(results)) if results else 0.0
    return {
        "high_risk_survivors": [r["id"] for r in high_risk_survivors],
        "high_risk_blocks": high_risk_blocks,
        "class": plan["class"],
        "method": plan["method"],
        "target_file": plan["target_file"],
        "engine": plan["engine"],
        "threshold": threshold,
        "sample_mutation_score": round(score, 1),
        "verdict": verdict,
        "exit_code": exit_code,
        "counts": {
            "killed": len(killed), "survived": len(survived),
            "invalid": len(invalid), "error": len(errored),
            "denominator": denom, "total": len(results),
        },
        "elapsed_sec": round(elapsed, 1),
        "elapsed_per_mutant_sec": round(per_mutant, 1),
        "results": results,
        "caveat": ("이 값은 전수 mutation score가 아니라 고위험 뮤턴트 표본의 검출률이다. "
                   "다른 도구·프로젝트의 mutation score와 절대값 비교를 하지 말 것."),
    }


def write_run_artifacts(report: Dict, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = "{}_{}".format(report["class"], report["method"].replace("(", "").replace(")", ""))
    (out_dir / "{}.result.json".format(stem)).write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    lines = [
        "# 뮤테이션 검증 리포트 — {}.{}".format(report["class"], report["method"]),
        "",
        "- 대상 파일: `{}`".format(report["target_file"]),
        "- 샘플 뮤테이션 스코어: **{}%** (임계값 {:.0f}%) → **{}**".format(
            report["sample_mutation_score"], report["threshold"], report["verdict"]),
        "- KILLED {} / SURVIVED {} / INVALID {} / ERROR {} (분모 {})".format(
            report["counts"]["killed"], report["counts"]["survived"],
            report["counts"]["invalid"], report["counts"]["error"],
            report["counts"]["denominator"]),
        "- 소요: {}초 (뮤턴트당 평균 {}초)".format(
            report["elapsed_sec"], report["elapsed_per_mutant_sec"]),
        ("- ⛔ 최고 위험 뮤턴트 생존: {} (비율과 무관하게 FAIL)".format(
            ", ".join(report["high_risk_survivors"]))
         if report["high_risk_survivors"] else "- 최고 위험 뮤턴트 생존: 없음"),
        "",
        "> {}".format(report["caveat"]),
        "",
        "## 뮤턴트별 결과",
        "",
        "| ID | 연산자 | 라인 | 상태 | 변형 내용 |",
        "|----|--------|------|------|-----------|",
    ]
    for r in report["results"]:
        lines.append("| {} | {} | {} | {} | {} |".format(
            r["id"], r["operator"], r["line"], r["status"], r["description"]))

    survived = [r for r in report["results"] if r["status"] == STATUS_SURVIVED]
    if survived:
        lines += ["", "## 살아남은 뮤턴트 — 보강해야 할 단언", ""]
        for r in survived:
            lines += [
                "### {} `{}` (L{})".format(r["id"], r["operator"], r["line"]),
                "",
                "- 변형: {}".format(r["description"]),
                "- 보강 힌트: {}".format(r["hint"]),
                "",
            ]
    else:
        lines += ["", "## 살아남은 뮤턴트", "", "없음. 표본 내 모든 결함이 검출되었다.", ""]

    (out_dir / "{}.md".format(stem)).write_text("\n".join(lines) + "\n", encoding="utf-8")


def print_report(report: Dict):
    c = report["counts"]
    icon = {"PASS": "✅", "FAIL": "❌", "UNDETERMINED": "⚠️"}[report["verdict"]]
    print()
    print("=" * 72)
    print("  Mutation Gate Result — {}.{}".format(report["class"], report["method"]))
    print("=" * 72)
    print("  샘플 뮤테이션 스코어: {}%  (임계값 {:.0f}%)  {} {}".format(
        report["sample_mutation_score"], report["threshold"], icon, report["verdict"]))
    print("  KILLED {}  SURVIVED {}  INVALID {}  ERROR {}  (분모 {})".format(
        c["killed"], c["survived"], c["invalid"], c["error"], c["denominator"]))
    print("  소요 {}초 (뮤턴트당 평균 {}초)".format(
        report["elapsed_sec"], report["elapsed_per_mutant_sec"]))
    if report["verdict"] == "UNDETERMINED":
        print("  판정 불가: 유효 뮤턴트가 3개 미만입니다. 게이트 신호로 쓰기에 표본이 너무 작습니다.")
    if report["high_risk_survivors"]:
        print("  ⛔ 최고 위험 뮤턴트 생존: {} — 비율과 무관하게 FAIL".format(
            ", ".join(report["high_risk_survivors"])))
    survived = [r for r in report["results"] if r["status"] == STATUS_SURVIVED]
    if survived:
        print("  " + "─" * 68)
        print("  살아남은 뮤턴트 — 다음 단언이 누락되어 있습니다:")
        for r in survived:
            print("   ❌ {} {} (L{}) {}".format(r["id"], r["operator"], r["line"], r["description"]))
            print("      → {}".format(r["hint"]))
    print("=" * 72)
    print("  ⚠️  {}".format(report["caveat"]))
    print("=" * 72)


# ─────────────────────────────────────────────
# main
# ─────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="샘플 뮤테이션 기반 테스트 충분성 게이트")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_plan_args(p):
        p.add_argument("--file", help="대상 Java 소스 파일")
        p.add_argument("--method", default=None, help="대상 메서드명 (미지정 시 파일 전체)")
        p.add_argument("--max-mutants", type=int, default=8, help="샘플 뮤턴트 수 (기본: 8)")
        p.add_argument("--operators", default=None,
                       help="사용할 연산자 (쉼표 구분). 기본: 전체. 사용 가능: "
                            + ",".join(ALL_OPERATORS))
        p.add_argument("--exclude", default="",
                       help="제외할 연산자 또는 'OPERATOR:line' (쉼표 구분). 등가 뮤턴트 제외용")
        p.add_argument("--artifact-dir", default=DEFAULT_ARTIFACT_DIR,
                       help="산출물 디렉토리 (기본: {})".format(DEFAULT_ARTIFACT_DIR))

    p_plan = sub.add_parser("plan", help="뮤턴트 후보 생성 (정적)")
    add_plan_args(p_plan)
    p_plan.add_argument("--json", action="store_true", help="JSON만 stdout으로 출력")

    p_run = sub.add_parser("run", help="뮤턴트 주입 → 빌드 → 재기동 → 스위트 실행")
    add_plan_args(p_run)
    p_run.add_argument("--plan", default=None, help="plan 산출물 JSON (미지정 시 --file로 즉석 생성)")
    p_run.add_argument("--build-cmd", required=True, help="변형된 소스를 컴파일하는 커맨드")
    p_run.add_argument("--restart-cmd", required=True, help="SUT 재기동 + health 대기 커맨드")
    p_run.add_argument("--test-cmd", required=True,
                       help="블랙박스 스위트 실행 커맨드 (종료코드 != 0 이면 KILLED)")
    p_run.add_argument("--reset-state-cmd", default="",
                       help="뮤턴트마다 공유 상태를 초기화하는 커맨드 "
                            "(WireMock journal 삭제, 테스트 데이터 정리 등). "
                            "미지정 시 상태 오염 위험을 사용자가 감수하는 것으로 본다")
    p_run.add_argument("--kill-pattern", default="",
                       help="KILLED로 인정하기 위해 테스트 출력에 반드시 나타나야 하는 정규식 "
                            "(예: 'AssertionError|Tests run:.*Failures: [1-9]'). "
                            "미일치 시 인프라 실패로 보고 ERROR 처리")
    p_run.add_argument("--threshold", type=float, default=80.0, help="게이트 임계값 %% (기본: 80)")
    p_run.add_argument("--timeout", type=int, default=900, help="커맨드별 타임아웃(초, 기본: 900)")
    p_run.add_argument("--work-dir", default=".", help="커맨드 실행 디렉토리 (기본: 현재 디렉토리)")
    p_run.add_argument("--baseline-runs", type=int, default=1,
                       help="베이스라인 스위트 반복 실행 횟수 (flaky 탐지, 기본: 1)")
    p_run.add_argument("--allow-high-risk-survivors", action="store_true",
                       help="최고 위험 뮤턴트(REMOVE_CALL/RETURN_TRUE/SWITCH_COLLAPSE)가 "
                            "생존해도 비율만으로 판정 (비권장)")
    p_run.add_argument("--skip-baseline", action="store_true",
                       help="베이스라인 GREEN 확인 생략 (비권장)")
    p_run.add_argument("--allow-dirty", action="store_true",
                       help="대상 파일이 git dirty여도 진행")

    p_restore = sub.add_parser("restore", help="크래시 후 소스 강제 복원")
    p_restore.add_argument("--artifact-dir", default=DEFAULT_ARTIFACT_DIR,
                           help="산출물 디렉토리 (기본: {})".format(DEFAULT_ARTIFACT_DIR))

    args = parser.parse_args()

    if args.command == "plan":
        plan = build_plan(args)
        path = write_plan_artifacts(plan, Path(args.artifact_dir))
        if args.json:
            print(json.dumps(plan, indent=2, ensure_ascii=False))
        else:
            print_plan(plan)
            print("  산출물: {}".format(path))
        sys.exit(EXIT_PASS if plan["mutants"] else EXIT_UNDETERMINED)

    if args.command == "restore":
        _restored, failed = restore_from_backup(Path(args.artifact_dir) / BACKUP_DIRNAME)
        sys.exit(EXIT_UNDETERMINED if failed else EXIT_PASS)

    sys.exit(cmd_run(args))


if __name__ == "__main__":
    main()
