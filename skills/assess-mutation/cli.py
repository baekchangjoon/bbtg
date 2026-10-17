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

import junit_reports  # noqa: E402
import target_select  # noqa: E402
from mutators import (  # noqa: E402
    ALL_OPERATORS,
    ASSERTION_CLASS_LABELS,
    DEFAULT_OPERATORS,
    HIGH_RISK_WEIGHT,
    MIN_DENOMINATOR,
    OPERATOR_WEIGHTS,
    OPT_IN_OPERATORS,
    Mutant,
    MutationTargetNotFound,
    apply_mutant,
    generate_mutants,
    sampling_report,
    select_mutants,
    survival_hint,
)

DEFAULT_ARTIFACT_DIR = ".bbtg/artifacts/mutation"
BACKUP_DIRNAME = ".backup"
LOG_DIRNAME = "logs"
BASELINE_DIRNAME = "baseline"

STATUS_KILLED = "KILLED"
STATUS_SURVIVED = "SURVIVED"
STATUS_INVALID = "INVALID"     # 컴파일 실패 — 분모 제외
STATUS_ERROR = "ERROR"         # SUT 기동 실패 — 분모 제외
STATUS_NOT_RUN = "NOT_RUN"     # 계획에 있었으나 실행되지 않음 — 분모 제외 + PASS 차단

# 분모에서 빠지는 상태. 빠졌다는 사실과 사유를 반드시 산출물에 남긴다(A1/A4).
NON_DENOMINATOR_STATUSES = (STATUS_INVALID, STATUS_ERROR, STATUS_NOT_RUN)

EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_UNDETERMINED = 2

# 실행 로그 보존 시 남기는 마지막 줄 수 (A4: 근본 원인 미기록 방지)
LOG_TAIL_LINES = 200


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
        candidates, engine, operator_coverage = generate_mutants(target, args.method, operators)
    except MutationTargetNotFound as e:
        print("❌ {}".format(e))
        sys.exit(EXIT_UNDETERMINED)
    exclude = [e.strip() for e in (args.exclude or "").split(",") if e.strip()]
    selected = select_mutants(candidates, args.max_mutants, exclude)

    # A6: 후보를 만들지 못한 연산자를 침묵하지 않는다. 침묵하면 "100%"가
    # "모든 결함 유형에 대한 검출력이 검증됨"으로 오독된다.
    requested_ops = list(operators) if operators else list(DEFAULT_OPERATORS)
    uncovered = [
        {"operator": op,
         "assertion_class": operator_coverage[op]["assertion_class"],
         "weight": operator_coverage[op]["weight"],
         "reason": operator_coverage[op]["reason"]}
        for op in requested_ops if not operator_coverage[op]["candidates"]
    ]

    class_name = target.stem
    plan = {
        "target_file": str(target),
        "class": class_name,
        "method": args.method or "(전체)",
        "engine": engine,
        # 바이트 오프셋은 이 내용에 대해서만 유효하다. run 이 재사용할 때 대조한다.
        "source_sha256": hashlib.sha256(target.read_bytes()).hexdigest(),
        "generated_at": time.time(),
        "requested_operators": requested_ops,
        "candidates_total": len(candidates),
        "selected_total": len(selected),
        "max_mutants": args.max_mutants,
        "excluded": exclude,
        "operator_coverage": operator_coverage,
        "uncovered_operators": uncovered,
        "sampling": sampling_report(candidates, selected, args.max_mutants, exclude),
        "mutants": [m.to_dict() for m in selected],
        "note": ("이 표본은 고위험 뮤턴트로 의도적으로 편향되어 있다. "
                 "산출 지표는 전수 mutation score가 아니라 표본 검출률이다. "
                 "uncovered_operators 에 있는 연산자는 이 표본으로 전혀 검증되지 않았다."),
    }
    return plan


def artifact_stem(class_name: str, method: str) -> str:
    return "{}_{}".format(class_name, method.replace("(", "").replace(")", ""))


def write_plan_artifacts(plan: Dict, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = artifact_stem(plan["class"], plan["method"])
    path = out_dir / "{}.plan.json".format(stem)
    path.write_text(json.dumps(plan, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def print_operator_coverage(plan: Dict):
    """A6: 시도했지만 후보를 못 만든 연산자를 반드시 노출한다."""
    uncovered = plan.get("uncovered_operators") or []
    sampling = plan.get("sampling") or {}
    by_class = sampling.get("by_assertion_class") or {}
    if by_class:
        print("  단언 종류별 표본 분포:")
        for cls, info in sorted(by_class.items()):
            print("    - {:<28} 후보 {:>3} → 표본 {:>2} ({}%)".format(
                info["label"], info["candidates"], info["selected"], info["share_pct"]))
        print("    최다 연산자 점유율: {}% (연산자별 상한 {}개)".format(
            sampling.get("max_single_operator_share_pct", 0),
            sampling.get("per_operator_cap", 0)))
    if sampling.get("unsampled_operators"):
        print("  ⚠️  후보는 있으나 표본에 뽑히지 않은 연산자: {}".format(
            ", ".join(sampling["unsampled_operators"])))
    if uncovered:
        print("  ⚠️  후보를 만들지 못한 연산자 {}종 — 이 결함 유형은 이번 게이트로 "
              "전혀 검증되지 않았습니다:".format(len(uncovered)))
        for entry in uncovered:
            print("    - {:<20} {}".format(entry["operator"], entry["reason"]))
    if sampling.get("shortfall"):
        print("  ⚠️  표본이 요청보다 {}개 적습니다 (연산자별 상한으로 편중을 막은 결과).".format(
            sampling["shortfall"]))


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
    print("  " + "─" * 68)
    print_operator_coverage(plan)
    print("=" * 72)


# ─────────────────────────────────────────────
# run
# ─────────────────────────────────────────────

def _result_row(m: Mutant, status: str, detail: str, elapsed: float,
                extra: Optional[Dict] = None) -> Dict:
    """뮤턴트 하나의 결과 행.

    plan 의 id 와 fingerprint 를 **그대로** 옮긴다. 결과에서 ID를 다시 매기면
    (실측: plan M02 → result M01) 미실행 뮤턴트의 흔적이 지워진다.
    """
    row = {
        "id": m.id,
        "fingerprint": m.fingerprint,
        "operator": m.operator,
        "assertion_class": m.assertion_class,
        "line": m.line,
        "weight": m.weight,
        "description": m.description,
        "status": status,
        "detail": detail,
        "elapsed_sec": round(elapsed, 1),
        "hint": survival_hint(m.operator) if status == STATUS_SURVIVED else "",
    }
    if extra:
        row.update(extra)
    return row


def _save_log(log_dir: Path, mutant_id: str, attempt: int, text: str) -> str:
    """실패 로그를 보존한다 (A4: 근본 원인 미기록 방지). 경로 문자열을 반환."""
    try:
        log_dir.mkdir(parents=True, exist_ok=True)
        path = log_dir / "{}-attempt{}.log".format(mutant_id, attempt)
        lines = (text or "").strip().split("\n")
        path.write_text("\n".join(lines[-LOG_TAIL_LINES:]) + "\n", encoding="utf-8")
        return str(path)
    except OSError:
        return ""


def _classify_test_result(rc: int, out: str, kill_re, evidence: Dict,
                          timeout: int) -> Tuple[str, str]:
    """스위트 실행 결과를 KILLED/SURVIVED/ERROR 로 분류한다.

    A3: rc != 0 만으로 KILLED 를 주장하지 않는다. JUnit 리포트를 찾았다면 실제로
    테스트 단언/에러가 있었는지 확인하고, 없으면 인프라 실패로 보고 ERROR 처리한다.
    """
    if rc == 124:
        # 타임아웃은 결함 검출의 증거가 아니다 (무한루프 뮤턴트/인프라 지연 구분 불가)
        return STATUS_ERROR, "스위트 타임아웃({}초) — KILLED로 세지 않고 분모에서 제외".format(timeout)
    if rc == 0:
        return STATUS_SURVIVED, "스위트 GREEN — 결함이 검출되지 않음"
    if kill_re is not None and not kill_re.search(out):
        return STATUS_ERROR, ("스위트 RED(rc={})이지만 --kill-pattern 미일치 — "
                              "단언 실패가 아닌 인프라 실패로 보고 분모에서 제외".format(rc))
    if evidence.get("source") == "junit-report":
        if not junit_reports.has_test_level_failure(evidence):
            return STATUS_ERROR, (
                "스위트 RED(rc={})이지만 JUnit 리포트에 실패한 테스트가 없습니다 "
                "(tests={}, failures=0, errors=0) — 컴파일/인프라 실패로 보고 분모에서 "
                "제외".format(rc, evidence.get("tests", 0)))
        names = ", ".join("{}#{}".format(f["class"].rsplit(".", 1)[-1], f["test"])
                          for f in evidence.get("failing_tests", [])[:3])
        return STATUS_KILLED, "스위트 RED (rc={}) — 실패 테스트: {}".format(rc, names or "?")
    return STATUS_KILLED, ("스위트 RED (rc={}) — 결함이 검출됨 "
                           "(근거: 종료코드만, JUnit 리포트 없음)".format(rc))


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
        plan["plan_source"] = str(Path(args.plan).resolve())
        if args.max_mutants and args.max_mutants < len(plan["mutants"]):
            # 잘라낸 뮤턴트를 조용히 버리지 않는다. NOT_RUN 으로 결과에 남긴다(A1).
            plan["truncated_mutants"] = plan["mutants"][args.max_mutants:]
            plan["mutants"] = plan["mutants"][:args.max_mutants]
            plan["selected_total"] = len(plan["mutants"])
    else:
        if not args.file:
            print("❌ --plan 또는 --file 중 하나가 필요합니다.")
            return EXIT_UNDETERMINED
        plan = build_plan(args)
        plan["plan_source"] = "run 내부 생성"

    target = Path(plan["target_file"])
    mutants = [Mutant.from_dict(d) for d in plan["mutants"]]
    truncated = [Mutant.from_dict(d) for d in plan.get("truncated_mutants", [])]

    out_dir = Path(args.artifact_dir)
    if not out_dir.is_absolute():
        out_dir = work_dir / out_dir
    stem = artifact_stem(plan["class"], plan["method"])

    # A1: run 이 자체 생성한 plan 을 디스크에 남기지 않으면, 다른 파라미터로 만들어진
    # 오래된 plan.json 과 result.json 이 나란히 놓여 "8개 계획 / 3개 실행"처럼 보인다.
    # 실제로 실행할 plan 을 항상 기록해 두 산출물이 같은 표본을 가리키게 한다.
    plan_path = write_plan_artifacts(plan, out_dir)

    # A2: 어떤 커맨드로 돌렸는지 기록하지 않으면 KILLED 의 귀속을 사후에 검증할 수 없다.
    test_scope = junit_reports.classify_test_cmd(args.test_cmd)
    commands = {
        "test_cmd": args.test_cmd,
        "build_cmd": args.build_cmd,
        "restart_cmd": args.restart_cmd,
        "reset_state_cmd": args.reset_state_cmd or "",
        "kill_pattern": args.kill_pattern or "",
        "work_dir": str(work_dir),
        "timeout_sec": args.timeout,
        "error_retries": args.error_retries,
        "test_scope": test_scope,
    }

    print("=" * 72)
    print("  Mutation Gate — {}.{}".format(plan["class"], plan["method"]))
    print("=" * 72)
    print("  대상 파일:  {}".format(target))
    print("  뮤턴트:     {}개 (후보 {}개 중)".format(len(mutants), plan["candidates_total"]))
    print("  임계값:     {:.0f}%".format(args.threshold))
    print("  계획 산출물: {}".format(plan_path))
    print("  test-cmd:   {}".format(args.test_cmd))
    if test_scope["scope"] == "unrestricted":
        print("  ⚠️  {}".format(test_scope["warning"]))
        print("     예) --test-cmd './mvnw -q test -Dtest=OrderApiBlackBoxIT'")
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
    aborted_reason = ""        # 루프를 중도 종료한 사유 (NOT_RUN 기록에 쓴다)
    log_dir = out_dir / LOG_DIRNAME / stem
    report_globs = ([g.strip() for g in args.report_glob.split(",") if g.strip()]
                    if args.report_glob else None)
    parse_reports = not args.no_report_parse
    baseline_info: Dict = {
        "skipped": bool(args.skip_baseline),
        "test_cmd": args.test_cmd,
        "runs": max(1, args.baseline_runs),
    }

    def collect_evidence(since_ts: float) -> Dict:
        """이번 실행이 만든 JUnit 리포트에서 KILLED 근거를 모은다 (A3)."""
        if not parse_reports:
            return {"source": "disabled"}
        summary = junit_reports.collect(work_dir, report_globs, since_ts)
        if not summary.get("parsed_files"):
            return {"source": "none", "files": summary.get("files", [])}
        summary["source"] = "junit-report"
        return summary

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
                baseline_started = time.time()
                rc, out = run_cmd(args.test_cmd, work_dir, args.timeout)
                if rc != 0:
                    print("  ❌ 베이스라인 스위트가 RED입니다 ({}회차, rc={}).".format(i + 1, rc))
                    print("     RED/flaky 상태에서는 뮤턴트가 KILLED로 오분류되어 스코어가 부풀려집니다.")
                    baseline_info["red_log"] = _save_log(log_dir, "baseline", i + 1, out)
                    print(_tail(out))
                    return EXIT_UNDETERMINED
            print("  ✅ 베이스라인 GREEN ({}회 연속)".format(max(1, args.baseline_runs)))

            # A9: 뮤턴트 루프는 같은 리포트 경로를 N회 덮어쓴다. 여기서 보존하지 않으면
            # 저장소에 남는 유일한 실행 기록이 마지막 뮤턴트의 RED 리포트가 되어
            # "시작 시점에 GREEN 이었다"는 증거가 사라진다 (order-service 실측).
            if parse_reports:
                paths = junit_reports.discover_reports(work_dir, report_globs, baseline_started)
                summary = junit_reports.parse_reports(paths)
                preserved = junit_reports.preserve(
                    paths, work_dir, out_dir / BASELINE_DIRNAME / stem)
                baseline_info.update({
                    "green": True,
                    "report_summary": {k: summary[k] for k in
                                       ("parsed_files", "tests", "failures", "errors", "skipped")},
                    "suites": summary["suites"],
                    "preserved_reports": preserved,
                    "preserved_dir": str(out_dir / BASELINE_DIRNAME / stem),
                })
                if preserved:
                    print("  📁 베이스라인 리포트 {}건 보존: {}".format(
                        len(preserved), out_dir / BASELINE_DIRNAME / stem))
                    print("     (tests={} failures={} errors={})".format(
                        summary["tests"], summary["failures"], summary["errors"]))
                else:
                    print("  ⚠️  JUnit 리포트를 찾지 못했습니다 — KILLED 판정 근거가 "
                          "종료코드뿐이 됩니다. --report-glob 로 경로를 지정하세요.")
            else:
                baseline_info["green"] = True
        else:
            print("\n⚠️  --skip-baseline: 시작 시점 GREEN 증거가 없습니다. "
                  "이 실행의 KILLED 는 뮤턴트 때문이 아닐 수 있습니다.")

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
                aborted_reason = "외부 변경 감지로 run 을 중단함"
                exit_code = EXIT_UNDETERMINED
                break
            except StaleMutantError as e:
                # 이 뮤턴트만 신뢰할 수 없다. 나머지는 계속 진행한다.
                print("       ⚠️  {}".format(e))
                results.append(_result_row(
                    m, STATUS_ERROR,
                    "plan stale — 바이트 범위 불일치, 분모에서 제외", 0.0,
                    {"attempts": 0, "excluded_reason": "plan 의 바이트 범위가 현재 소스와 불일치"}))
                continue

            env_extra = {
                "BBTG_MUTANT_ID": m.id,
                "BBTG_MUTANT_OPERATOR": m.operator,
                "BBTG_TARGET_FILE": str(target),
            }

            status = None
            detail = ""
            attempts: List[Dict] = []
            evidence: Dict = {"source": "none"}
            out = ""

            # A4: ERROR(기동/상태초기화/타임아웃)는 최소 1회 재시도한다. 재시도 없이
            # 분모에서 빼면 "실패가 잦은 뮤턴트일수록 조용히 사라지는" 구조가 된다.
            max_attempts = max(1, args.error_retries + 1)
            for attempt in range(1, max_attempts + 1):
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
                            test_started = time.time()
                            rc, out = run_cmd(args.test_cmd, work_dir, args.timeout, env_extra)
                            evidence = collect_evidence(test_started)
                            status, detail = _classify_test_result(
                                rc, out, kill_re, evidence, args.timeout)
                except Exception as e:  # noqa: BLE001 - 뮤턴트 단위로 격리한다
                    status = STATUS_ERROR
                    detail = "뮤턴트 처리 중 오류: {} — 분모에서 제외".format(e)

                attempt_row = {"attempt": attempt, "status": status, "detail": detail}
                if status in (STATUS_INVALID, STATUS_ERROR):
                    attempt_row["log"] = _save_log(log_dir, m.id, attempt, out)
                attempts.append(attempt_row)

                if status != STATUS_ERROR or attempt >= max_attempts:
                    break
                print("       ⚠️  {} — 재시도 {}/{}".format(detail, attempt, max_attempts - 1))

            guard.restore()
            elapsed = time.time() - t0

            if status == STATUS_ERROR:
                consecutive_errors += 1
            else:
                consecutive_errors = 0

            icon = {"KILLED": "✅", "SURVIVED": "❌", "INVALID": "⚪", "ERROR": "⚠️"}[status]
            print("       {} {} — {} ({:.0f}초, 시도 {}회)".format(
                icon, status, detail, elapsed, len(attempts)))
            if status in (STATUS_INVALID, STATUS_ERROR):
                print(_tail(out, 6))
                if attempts and attempts[-1].get("log"):
                    print("       로그 보존: {}".format(attempts[-1]["log"]))

            extra = {
                "attempts": len(attempts),
                "attempt_log": attempts,
                "kill_evidence": {
                    "source": evidence.get("source", "none"),
                    "tests": evidence.get("tests", 0),
                    "failures": evidence.get("failures", 0),
                    "errors": evidence.get("errors", 0),
                    "failing_tests": evidence.get("failing_tests", []),
                    "report_files": evidence.get("files", [])[:20],
                },
            }
            if status in NON_DENOMINATOR_STATUSES:
                extra["excluded_reason"] = detail
            results.append(_result_row(m, status, detail, elapsed, extra))

            if consecutive_errors >= 3:
                print("\n❌ SUT 기동 실패가 3회 연속 발생했습니다. 환경 문제로 보고 중단합니다.")
                aborted_reason = "SUT 기동 실패 3회 연속 — 환경 문제로 루프 중단"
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

    # ── A1: 계획에 있었지만 실행하지 못한 뮤턴트를 사유와 함께 결과에 남긴다.
    # 이것을 빼면 분모가 조용히 8 → 3 으로 줄고 "100%"가 산출된다(order-service 실측).
    if interrupted and not aborted_reason:
        aborted_reason = "중단 시그널(SIGINT/SIGTERM)로 루프 종료"
    executed_ids = {r["id"] for r in results}
    for m in mutants:
        if m.id in executed_ids:
            continue
        reason = aborted_reason or "루프가 완주하지 못해 실행되지 않음"
        results.append(_result_row(
            m, STATUS_NOT_RUN, "미실행 — {}".format(reason), 0.0,
            {"attempts": 0, "excluded_reason": reason}))
    for m in truncated:
        reason = "--max-mutants {} 로 계획에서 잘림".format(args.max_mutants)
        results.append(_result_row(
            m, STATUS_NOT_RUN, "미실행 — {}".format(reason), 0.0,
            {"attempts": 0, "excluded_reason": reason}))

    total_elapsed = time.time() - started
    run_completed = not (interrupted or abandoned or not restored_ok or not recovery_ok)
    report = summarize(plan, results, args.threshold, total_elapsed,
                       high_risk_blocks=not args.allow_high_risk_survivors,
                       commands=commands, baseline=baseline_info,
                       allow_partial=args.allow_partial,
                       run_completed=run_completed,
                       aborted_reason=aborted_reason)
    # 중단·복원 실패 경로에서도 산출물은 남긴다. 여기서 침묵하면 "무슨 일이
    # 있었는지 어디에도 없는" 상태(A1의 본질)가 그대로 재현된다.
    write_run_artifacts(report, out_dir)
    print_report(report)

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

    if exit_code != EXIT_PASS:
        return exit_code
    return report["exit_code"]


def summarize(plan: Dict, results: List[Dict], threshold: float, elapsed: float,
              high_risk_blocks: bool = True,
              commands: Optional[Dict] = None,
              baseline: Optional[Dict] = None,
              allow_partial: bool = False,
              run_completed: bool = True,
              aborted_reason: str = "") -> Dict:
    killed = [r for r in results if r["status"] == STATUS_KILLED]
    survived = [r for r in results if r["status"] == STATUS_SURVIVED]
    invalid = [r for r in results if r["status"] == STATUS_INVALID]
    errored = [r for r in results if r["status"] == STATUS_ERROR]
    not_run = [r for r in results if r["status"] == STATUS_NOT_RUN]

    denom = len(killed) + len(survived)
    score = (len(killed) / denom * 100) if denom else 0.0

    planned = int(plan.get("selected_total") or 0) + len(plan.get("truncated_mutants", []))
    planned = max(planned, len(results))
    executed = len(results) - len(not_run)

    # A1: 분모에서 빠진 뮤턴트를 사유와 함께 전부 나열한다. 분모 축소를 표기하지
    # 않으면 "3/3 = 100%" 가 "8개 전부 잡았다"로 읽힌다.
    excluded = [
        {"id": r["id"], "fingerprint": r.get("fingerprint", ""),
         "operator": r["operator"], "weight": r.get("weight", 0),
         "status": r["status"],
         "reason": r.get("excluded_reason") or r.get("detail", "")}
        for r in results if r["status"] in NON_DENOMINATOR_STATUSES
    ]
    # 판정되지 못한 최고위험 뮤턴트 — 생존했는지 아닌지 **모른다**는 사실이 핵심이다.
    high_risk_unmeasured = [e for e in excluded if e["weight"] >= HIGH_RISK_WEIGHT]

    # 비율만으로 판정하지 않는다. 편향 표본이므로 비율의 신뢰구간은 매우 넓다.
    # 최고 위험도(REMOVE_CALL / RETURN_TRUE / SWITCH_COLLAPSE) 뮤턴트가 하나라도
    # 살아남으면 비율과 무관하게 FAIL로 본다 — 감사에서 실제 사고가 된 유형이다.
    high_risk_survivors = [r for r in survived if r.get("weight", 0) >= HIGH_RISK_WEIGHT]

    undetermined_reason = ""
    if not run_completed:
        verdict, exit_code = "UNDETERMINED", EXIT_UNDETERMINED
        undetermined_reason = aborted_reason or "run 이 완주하지 못함"
    elif denom < MIN_DENOMINATOR:
        verdict, exit_code = "UNDETERMINED", EXIT_UNDETERMINED
        undetermined_reason = "유효 뮤턴트가 {}개 미만 (분모 {})".format(MIN_DENOMINATOR, denom)
    elif not_run and not allow_partial:
        # A1의 핵심 수정: 실행하지 못한 뮤턴트가 있으면 PASS 를 줄 수 없다.
        # 그 뮤턴트가 생존했는지 아닌지를 모르기 때문이다.
        verdict, exit_code = "UNDETERMINED", EXIT_UNDETERMINED
        undetermined_reason = (
            "계획된 뮤턴트 {}개 중 {}개가 실행되지 않았습니다 (미판정). "
            "분모가 {} 로 축소되어 산출된 {}% 는 게이트 신호로 쓸 수 없습니다. "
            "재실행하거나, 사유를 확인한 뒤 --allow-partial 로 명시적으로 감수하세요.".format(
                planned, len(not_run), denom, round(score, 1)))
    elif high_risk_blocks and high_risk_survivors:
        verdict, exit_code = "FAIL", EXIT_FAIL
    elif score >= threshold:
        verdict, exit_code = "PASS", EXIT_PASS
    else:
        verdict, exit_code = "FAIL", EXIT_FAIL

    denominator_note = (
        "분모 {} = KILLED {} + SURVIVED {}. 계획 {}개 중 INVALID {} / ERROR {} / "
        "NOT_RUN {} 건이 분모에서 제외됨 (excluded_from_denominator 참조).".format(
            denom, len(killed), len(survived), planned,
            len(invalid), len(errored), len(not_run)))

    per_mutant = (elapsed / executed) if executed else 0.0
    return {
        "high_risk_survivors": [r["id"] for r in high_risk_survivors],
        "high_risk_blocks": high_risk_blocks,
        "high_risk_unmeasured": high_risk_unmeasured,
        "class": plan["class"],
        "method": plan["method"],
        "target_file": plan["target_file"],
        "engine": plan["engine"],
        # A2: 어떤 커맨드로 나온 숫자인지 없으면 사후 감사가 불가능하다.
        "commands": commands or {},
        "baseline": baseline or {},
        "plan_source": plan.get("plan_source", ""),
        "plan_sha256": plan.get("source_sha256", ""),
        "requested_operators": plan.get("requested_operators", []),
        "operator_coverage": plan.get("operator_coverage", {}),
        "uncovered_operators": plan.get("uncovered_operators", []),
        "sampling": plan.get("sampling", {}),
        "threshold": threshold,
        "sample_mutation_score": round(score, 1),
        "verdict": verdict,
        "mutants_executed": executed,   # REQ-035 수용기준 필드 (= plan_coverage.executed)
        "exit_code": exit_code,
        "run_completed": run_completed,
        "undetermined_reason": undetermined_reason,
        "aborted_reason": aborted_reason,
        "allow_partial": allow_partial,
        "plan_coverage": {
            "planned": planned,
            "executed": executed,
            "not_run": len(not_run),
            "executed_pct": round(executed / planned * 100, 1) if planned else 0.0,
        },
        "denominator_note": denominator_note,
        "excluded_from_denominator": excluded,
        "counts": {
            "killed": len(killed), "survived": len(survived),
            "invalid": len(invalid), "error": len(errored),
            "not_run": len(not_run),
            "denominator": denom, "total": len(results), "planned": planned,
        },
        "elapsed_sec": round(elapsed, 1),
        "elapsed_per_mutant_sec": round(per_mutant, 1),
        "results": results,
        "caveat": ("이 값은 전수 mutation score가 아니라 고위험 뮤턴트 표본의 검출률이다. "
                   "다른 도구·프로젝트의 mutation score와 절대값 비교를 하지 말 것. "
                   "uncovered_operators 에 있는 결함 유형은 전혀 검증되지 않았다."),
    }


def write_run_artifacts(report: Dict, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = artifact_stem(report["class"], report["method"])
    (out_dir / "{}.result.json".format(stem)).write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    c = report["counts"]
    cov = report.get("plan_coverage", {})
    cmds = report.get("commands", {})
    scope = (cmds.get("test_scope") or {})
    baseline = report.get("baseline", {})

    lines = [
        "# 뮤테이션 검증 리포트 — {}.{}".format(report["class"], report["method"]),
        "",
        "- 대상 파일: `{}`".format(report["target_file"]),
        "- 샘플 뮤테이션 스코어: **{}%** (임계값 {:.0f}%) → **{}**".format(
            report["sample_mutation_score"], report["threshold"], report["verdict"]),
        "- KILLED {} / SURVIVED {} / INVALID {} / ERROR {} / NOT_RUN {} (분모 {}, 계획 {})".format(
            c["killed"], c["survived"], c["invalid"], c["error"],
            c.get("not_run", 0), c["denominator"], c.get("planned", c["total"])),
        "- 계획 대비 실행률: {}/{} ({}%)".format(
            cov.get("executed", 0), cov.get("planned", 0), cov.get("executed_pct", 0)),
        "- 소요: {}초 (뮤턴트당 평균 {}초)".format(
            report["elapsed_sec"], report["elapsed_per_mutant_sec"]),
        ("- ⛔ 최고 위험 뮤턴트 생존: {} (비율과 무관하게 FAIL)".format(
            ", ".join(report["high_risk_survivors"]))
         if report["high_risk_survivors"] else "- 최고 위험 뮤턴트 생존: 없음"),
        "",
        "> {}".format(report["denominator_note"]),
        "",
        "> {}".format(report["caveat"]),
        "",
        "## 실행 조건 (재현·귀속 근거)",
        "",
        "| 항목 | 값 |",
        "|------|-----|",
        "| `--test-cmd` | `{}` |".format(cmds.get("test_cmd", "(미기록)")),
        "| test-cmd 범위 | {} {} |".format(
            scope.get("scope", "?"),
            "(선택자: {})".format(", ".join(scope.get("selectors", [])))
            if scope.get("selectors") else ""),
        "| `--build-cmd` | `{}` |".format(cmds.get("build_cmd", "(미기록)")),
        "| `--restart-cmd` | `{}` |".format(cmds.get("restart_cmd", "(미기록)")),
        "| `--reset-state-cmd` | `{}` |".format(cmds.get("reset_state_cmd") or "(없음)"),
        "| `--kill-pattern` | `{}` |".format(cmds.get("kill_pattern") or "(없음)"),
        "| work-dir | `{}` |".format(cmds.get("work_dir", "")),
        "| plan 출처 | `{}` |".format(report.get("plan_source", "")),
        "",
    ]
    if scope.get("scope") == "unrestricted":
        lines += [
            "> ⚠️ **귀속 주의**: {} 기존 테스트가 함께 실행되었다면 KILLED 는 신규 "
            "테스트의 성과가 아닐 수 있습니다. 대상 테스트만 고르는 `-Dtest=`/`--tests` 를 "
            "쓰고 다시 측정하세요.".format(scope.get("warning", "")),
            "",
        ]

    lines += ["## 베이스라인 (게이트 시작 시점 증거)", ""]
    if baseline.get("skipped"):
        lines += ["- ⚠️ `--skip-baseline` 으로 건너뜀 — 시작 시점 GREEN 증거가 없습니다.", ""]
    else:
        summary = baseline.get("report_summary") or {}
        lines += [
            "- 상태: **GREEN** ({}회 연속)".format(baseline.get("runs", 1)),
            "- 리포트: tests={} failures={} errors={} skipped={}".format(
                summary.get("tests", "?"), summary.get("failures", "?"),
                summary.get("errors", "?"), summary.get("skipped", "?")),
            "- 보존 위치: `{}` ({}건)".format(
                baseline.get("preserved_dir", "(없음)"),
                len(baseline.get("preserved_reports", []))),
            "",
        ]

    if report.get("uncovered_operators"):
        lines += [
            "## 후보를 만들지 못한 연산자 (이번 게이트로 **검증되지 않은** 결함 유형)",
            "",
            "| 연산자 | 단언 종류 | 가중치 | 사유 |",
            "|--------|-----------|--------|------|",
        ]
        for entry in report["uncovered_operators"]:
            lines.append("| {} | {} | {} | {} |".format(
                entry["operator"],
                ASSERTION_CLASS_LABELS.get(entry["assertion_class"], entry["assertion_class"]),
                entry["weight"], entry["reason"]))
        lines.append("")

    if report.get("excluded_from_denominator"):
        lines += [
            "## 분모에서 제외된 뮤턴트 (미판정)",
            "",
            "| ID | 연산자 | 가중치 | 상태 | 사유 |",
            "|----|--------|--------|------|------|",
        ]
        for entry in report["excluded_from_denominator"]:
            lines.append("| {} | {} | {} | {} | {} |".format(
                entry["id"], entry["operator"], entry["weight"],
                entry["status"], entry["reason"]))
        lines.append("")
        if report.get("high_risk_unmeasured"):
            lines += [
                "> ⛔ 위 중 최고 위험 뮤턴트 {}건({})이 **판정되지 않았습니다**. "
                "생존 여부를 모르는 상태이므로 이 결과를 통과로 읽으면 안 됩니다.".format(
                    len(report["high_risk_unmeasured"]),
                    ", ".join(e["id"] for e in report["high_risk_unmeasured"])),
                "",
            ]

    lines += [
        "## 뮤턴트별 결과",
        "",
        "| ID | 지문 | 연산자 | 라인 | 상태 | 죽인 테스트 | 변형 내용 |",
        "|----|------|--------|------|------|-------------|-----------|",
    ]
    for r in report["results"]:
        ev = r.get("kill_evidence") or {}
        killers = ", ".join("{}#{}".format(f["class"].rsplit(".", 1)[-1], f["test"])
                            for f in ev.get("failing_tests", [])[:3]) or "-"
        lines.append("| {} | `{}` | {} | {} | {} | {} | {} |".format(
            r["id"], r.get("fingerprint", ""), r["operator"], r["line"], r["status"],
            killers, r["description"]))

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
    print("  KILLED {}  SURVIVED {}  INVALID {}  ERROR {}  NOT_RUN {}  (분모 {} / 계획 {})".format(
        c["killed"], c["survived"], c["invalid"], c["error"], c.get("not_run", 0),
        c["denominator"], c.get("planned", c["total"])))
    print("  소요 {}초 (뮤턴트당 평균 {}초)".format(
        report["elapsed_sec"], report["elapsed_per_mutant_sec"]))
    # 기계 판독용 키=값 (산출물 .result.json 과 같은 키) — E2E·CI 가 표 문구에 의존하지 않도록
    print("  verdict: {}  mutants_executed: {}".format(
        report["verdict"], report.get("mutants_executed", (report.get("plan_coverage") or {}).get("executed", 0))))
    print("  test-cmd: {}".format((report.get("commands") or {}).get("test_cmd", "(미기록)")))
    scope = ((report.get("commands") or {}).get("test_scope") or {})
    if scope.get("scope") == "unrestricted":
        print("  ⚠️  test-cmd 가 스위트 전체를 실행합니다 — KILLED 를 신규 테스트의 성과로 "
              "귀속할 수 없습니다.")
    if c.get("not_run"):
        print("  ⛔ 미실행 뮤턴트 {}건 — 분모가 {} → {} 로 축소되었습니다.".format(
            c["not_run"], c.get("planned", c["total"]), c["denominator"]))
        for r in report["results"]:
            if r["status"] == STATUS_NOT_RUN:
                print("     · {} {} (L{}) — {}".format(
                    r["id"], r["operator"], r["line"], r.get("excluded_reason", "")))
    if report["verdict"] == "UNDETERMINED":
        print("  판정 불가: {}".format(
            report.get("undetermined_reason") or "표본이 너무 작습니다."))
    if report.get("high_risk_unmeasured"):
        print("  ⛔ 최고 위험 뮤턴트 {}건이 판정되지 않았습니다: {}".format(
            len(report["high_risk_unmeasured"]),
            ", ".join("{}({})".format(e["id"], e["status"])
                      for e in report["high_risk_unmeasured"])))
    if report["high_risk_survivors"]:
        print("  ⛔ 최고 위험 뮤턴트 생존: {} — 비율과 무관하게 FAIL".format(
            ", ".join(report["high_risk_survivors"])))
    if report.get("uncovered_operators"):
        print("  ⚠️  후보 0건 연산자 {}종 — 이 결함 유형은 검증되지 않았습니다: {}".format(
            len(report["uncovered_operators"]),
            ", ".join(e["operator"] for e in report["uncovered_operators"])))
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
# targets — 대상 클래스 선정 (A7)
# ─────────────────────────────────────────────

def _split_paths(raw: str) -> List[Path]:
    return [Path(p.strip()) for p in (raw or "").split(",") if p.strip()]


def cmd_targets(args) -> int:
    auth = _split_paths(args.auth_artifact)
    deps = _split_paths(args.dependency_map)
    if not auth:
        auth = sorted(Path(".bbtg/artifacts/inspect-auth").glob("*.json"))
    if not deps:
        deps = sorted(Path(".bbtg/artifacts/dependency-map").glob("*.md"))

    src_root = Path(args.src_root) if args.src_root else None
    if src_root is None:
        for guess in ("src/main/java", "app/src/main/java"):
            if Path(guess).exists():
                src_root = Path(guess)
                break

    controller = Path(args.controller_file) if args.controller_file else None
    result = target_select.select_targets(controller, src_root, auth, deps)

    out_dir = Path(args.artifact_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = controller.stem if controller else "targets"
    path = out_dir / "{}.targets.json".format(stem)
    path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return EXIT_PASS

    print()
    print("=" * 72)
    print("  Mutation Targets")
    print("=" * 72)
    print("  inspect-auth 산출물:    {}개".format(len(auth)))
    print("  dependency-map 산출물:  {}개".format(len(deps)))
    print("  소스 루트:              {}".format(src_root or "(미지정)"))
    print("  " + "─" * 68)
    if not result["targets"]:
        print("  ⚠️  대상 클래스를 찾지 못했습니다. dependency-map / inspect-auth 를 먼저 "
              "실행하거나 --src-root 를 지정하세요.")
    for t in result["targets"]:
        mark = "⛔ 필수" if t["tier"].startswith("T0") else "  권장"
        print("  {} [{}] {}".format(mark, t["tier"], t["class"]))
        print("        파일:     {}".format(t["file"]))
        print("        근거:     {}".format("; ".join(t["reasons"])))
        print("        연산자:   {}".format(",".join(t["operators"])))
    if result["unresolved"]:
        print("  " + "─" * 68)
        print("  ⚠️  파일 경로를 찾지 못한 클래스 (수동 확인 필요):")
        for t in result["unresolved"]:
            print("     · [{}] {} — {}".format(t["tier"], t["class"], "; ".join(t["reasons"])))
    print("=" * 72)
    print("  {}".format(result["note"]))
    print("  산출물: {}".format(path))
    print("=" * 72)
    return EXIT_PASS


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
    p_run.add_argument("--error-retries", type=int, default=1,
                       help="ERROR(기동 실패·상태초기화 실패·타임아웃) 시 재시도 횟수 (기본: 1). "
                            "재시도 없이 분모에서 빼면 실패가 잦은 뮤턴트일수록 조용히 사라진다")
    p_run.add_argument("--report-glob", default="",
                       help="JUnit XML 리포트 glob (쉼표 구분). 미지정 시 surefire/failsafe/"
                            "gradle 표준 경로를 탐색한다. KILLED 판정의 근거(실패 테스트명)와 "
                            "베이스라인 보존에 쓰인다")
    p_run.add_argument("--no-report-parse", action="store_true",
                       help="JUnit 리포트 파싱 생략 (KILLED 근거가 종료코드뿐이 됨)")
    p_run.add_argument("--allow-partial", action="store_true",
                       help="계획된 뮤턴트 중 일부가 실행되지 않아도 비율만으로 판정 "
                            "(기본은 UNDETERMINED — 미실행 뮤턴트의 생존 여부를 모르기 때문)")

    p_restore = sub.add_parser("restore", help="크래시 후 소스 강제 복원")
    p_restore.add_argument("--artifact-dir", default=DEFAULT_ARTIFACT_DIR,
                           help="산출물 디렉토리 (기본: {})".format(DEFAULT_ARTIFACT_DIR))

    p_targets = sub.add_parser(
        "targets",
        help="dependency-map / inspect-auth 산출물로 뮤테이션 대상 클래스를 선정")
    p_targets.add_argument("--controller-file", default=None,
                           help="요청 진입점 컨트롤러 (T2 대상으로 포함)")
    p_targets.add_argument("--src-root", default=None,
                           help="Java 소스 루트 (클래스명 → 파일 경로 해석에 사용)")
    p_targets.add_argument("--auth-artifact", default="",
                           help="inspect-auth JSON 경로 (쉼표 구분). 미지정 시 "
                                ".bbtg/artifacts/inspect-auth/*.json 자동 탐색")
    p_targets.add_argument("--dependency-map", default="",
                           help="dependency-map 마크다운 경로 (쉼표 구분). 미지정 시 "
                                ".bbtg/artifacts/dependency-map/*.md 자동 탐색")
    p_targets.add_argument("--artifact-dir", default=DEFAULT_ARTIFACT_DIR,
                           help="산출물 디렉토리 (기본: {})".format(DEFAULT_ARTIFACT_DIR))
    p_targets.add_argument("--json", action="store_true", help="JSON만 stdout으로 출력")

    args = parser.parse_args()

    if args.command == "targets":
        sys.exit(cmd_targets(args))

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
