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
from typing import Dict, List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mutators import (  # noqa: E402
    ALL_OPERATORS,
    HIGH_RISK_WEIGHT,
    OPERATOR_WEIGHTS,
    Mutant,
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
# 백업 / 복원 (안전 계약)
# ─────────────────────────────────────────────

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
        entries = {}
        if self.manifest_path.exists():
            try:
                entries = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                entries = {}
        entries[str(self.target)] = {
            "backup": str(self.backup_path),
            "sha256": self.sha,
            "pid": os.getpid(),
            "ts": time.time(),
        }
        self.manifest_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False),
                                      encoding="utf-8")

    def _on_signal(self, signum, frame):
        print("\n⚠️  시그널 {} 수신 — 소스를 복원하고 종료합니다.".format(signum))
        self.restore()
        sys.exit(130)

    def apply(self, mutant: Mutant):
        # 변형 직전 재검증: 외부(IDE 포매터, 다른 프로세스)가 파일을 바꿨다면
        # 백업과 현재 내용이 달라 복원이 사용자 변경을 덮어쓴다.
        current = hashlib.sha256(self.target.read_bytes()).hexdigest()
        if current != self.sha:
            raise RuntimeError(
                "대상 파일이 run 도중 외부에서 변경되었습니다: {}\n"
                "   안전을 위해 중단합니다. 백업: {}".format(self.target, self.backup_path))
        self.target.write_bytes(apply_mutant(self.original, mutant))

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
            try:
                entries = json.loads(self.manifest_path.read_text(encoding="utf-8"))
                entries.pop(str(self.target), None)
                if entries:
                    self.manifest_path.write_text(
                        json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
                else:
                    self.manifest_path.unlink()
                    self.backup_path.unlink()
            except (OSError, ValueError):
                pass
        try:
            self.lock_path.unlink()
        except OSError:
            pass
        return ok


def restore_from_backup(backup_dir: Path) -> int:
    """crash 후 강제 복원. 복원한 파일 수 반환."""
    manifest = backup_dir / "manifest.json"
    if not manifest.exists():
        print("복원할 항목이 없습니다: {}".format(manifest))
        return 0
    entries = json.loads(manifest.read_text(encoding="utf-8"))
    count = 0
    for target, info in list(entries.items()):
        backup = Path(info["backup"])
        if not backup.exists():
            # 구버전 매니페스트가 상대 경로를 기록했을 수 있다 — 파일명으로 재탐색
            fallback = backup_dir / backup.name
            if fallback.exists():
                backup = fallback
            else:
                print("⚠️  백업 파일 없음: {}".format(backup))
                continue
        data = backup.read_bytes()
        if hashlib.sha256(data).hexdigest() != info["sha256"]:
            print("⚠️  백업 무결성 실패, 건너뜀: {}".format(backup))
            continue
        Path(target).write_bytes(data)
        print("✅ 복원: {}".format(target))
        backup.unlink()
        entries.pop(target)
        count += 1
    if entries:
        manifest.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        manifest.unlink()

    # 크래시로 남은 잠금 파일 정리
    for lock in backup_dir.glob("*.lock"):
        try:
            lock.unlink()
        except OSError:
            pass

    if count:
        print("⚠️  소스는 복원되었지만 빌드 산출물(.class)과 실행 중인 SUT에는 "
              "뮤턴트 바이트코드가 남아 있을 수 있습니다.")
        print("   원본 소스로 재빌드·재기동한 뒤 사용하세요.")
    return count


# ─────────────────────────────────────────────
# 커맨드 실행
# ─────────────────────────────────────────────

def run_cmd(cmd: str, cwd: Path, timeout: int, env_extra: Optional[Dict] = None):
    """(returncode, output) 반환. 타임아웃은 returncode 124."""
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
    """None = git 판단 불가."""
    r = subprocess.run(["git", "status", "--porcelain", "--", str(target)],
                       cwd=str(work_dir), capture_output=True, text=True)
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

    candidates, engine = generate_mutants(target, args.method, operators)
    exclude = [e.strip() for e in (args.exclude or "").split(",") if e.strip()]
    selected = select_mutants(candidates, args.max_mutants, exclude)

    class_name = target.stem
    plan = {
        "target_file": str(target),
        "class": class_name,
        "method": args.method or "(전체)",
        "engine": engine,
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

            try:
                guard.apply(m)
            except RuntimeError as e:
                print("\n❌ {}".format(e))
                exit_code = EXIT_UNDETERMINED
                break
            env_extra = {
                "BBTG_MUTANT_ID": m.id,
                "BBTG_MUTANT_OPERATOR": m.operator,
                "BBTG_TARGET_FILE": str(target),
            }

            status = None
            detail = ""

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
                        # 타임아웃은 결함 검출의 증거가 아니다(무한루프 뮤턴트/인프라 지연 구분 불가)
                        status = STATUS_ERROR
                        detail = "스위트 타임아웃({}초) — KILLED로 세지 않고 분모에서 제외".format(
                            args.timeout)
                    elif rc != 0:
                        if args.kill_pattern and not re.search(args.kill_pattern, out):
                            status = STATUS_ERROR
                            detail = ("스위트 RED(rc={})이지만 --kill-pattern 미일치 — "
                                      "단언 실패가 아닌 인프라 실패로 보고 분모에서 제외".format(rc))
                        else:
                            status = STATUS_KILLED
                            detail = "스위트 RED (rc={}) — 결함이 검출됨".format(rc)
                    else:
                        status = STATUS_SURVIVED
                        detail = "스위트 GREEN — 결함이 검출되지 않음"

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

        # ── 최종 원복 재기동: SUT를 원본 코드 상태로 되돌린다
        print("\n[최종 원복] 원본 소스로 재빌드·재기동")
        rc, out = run_cmd(args.build_cmd, work_dir, args.timeout)
        if rc == 0:
            rc, out = run_cmd(args.restart_cmd, work_dir, args.timeout)
        if rc != 0:
            print("  ⚠️  원복 재기동 실패 (rc={}) — SUT 상태를 수동 확인하세요.".format(rc))
        else:
            print("  ✅ SUT가 원본 코드로 복귀했습니다.")

    finally:
        if not guard.release():
            print("❌ 소스 복원에 실패했습니다. 즉시 확인이 필요합니다.")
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
        n = restore_from_backup(Path(args.artifact_dir) / BACKUP_DIRNAME)
        sys.exit(EXIT_PASS if n >= 0 else EXIT_UNDETERMINED)

    sys.exit(cmd_run(args))


if __name__ == "__main__":
    main()
